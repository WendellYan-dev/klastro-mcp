"""Consultas somente-leitura que atendem às 4 tools e ao resource MCP.

Cada consulta segue a mesma ordem: auditoria aberta → RBAC → leitura → mascaramento → contrato Pydantic.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

from klastro.domain.clock import Clock
from klastro.domain.enums import AffiliationStatus, FlowArea, KycStatus, Permission, ReleaseRiskLevel, SlaStatus
from klastro.domain.errors import InvalidQueryError, NotFoundError
from klastro.domain.models import (
    AffiliationView,
    AppEvent,
    AppRelease,
    BrandSla,
    ClusterReport,
    CouponView,
    CreatorState,
    HelpGuide,
    IntegrityCheck,
    Link2YouView,
    MaskedBankAccount,
    PolicyDocument,
    PolicySearchResult,
    ReleaseEventsReport,
    SilentCluster,
    SymptomInterpretation,
    WithdrawalAttemptView,
)
from klastro.domain.records import AffiliationRecord, BankAccountRecord, BrandRecord, CreatorRecord, SupportReportRecord
from klastro.domain.tool_names import (
    POLICY_RESOURCE_URI,
    TOOL_ACCOUNT_STATE,
    TOOL_BRAND_SLA,
    TOOL_POLICY_SEARCH,
    TOOL_RELEASE_EVENTS,
)
from klastro.repositories.mock_repository import KlastroReadRepository
from klastro.security.audit import AuditLogger
from klastro.security.masking import (
    mask_account_number,
    mask_agency,
    mask_cpf,
    mask_email,
    mask_name,
    mask_pix_key,
    mask_text,
)
from klastro.security.rbac import authorize, has_permission
from klastro.services.symptom_interpreter import SymptomInterpreter

_CRITICAL_FLOWS: Final = frozenset({FlowArea.SIGNUP_AFFILIATION, FlowArea.WITHDRAWAL, FlowArea.CHECKOUT})
_VERSION: Final = re.compile(r"^\d+\.\d+\.\d+$")
_HIDDEN: Final = "oculto para este papel"


@dataclass(frozen=True, slots=True)
class QuerySettings:
    """Parâmetros das consultas."""

    cluster_threshold: int = 3
    cluster_window_days: int = 14
    event_window_days: int = 30
    brand_sla_tolerance: Decimal = Decimal("1.5")
    brand_min_response_rate_pct: int = 70
    excerpt_length: int = 160


class KlastroQueryService:
    """Fachada somente-leitura usada pelo servidor MCP."""

    def __init__(
        self,
        repository: KlastroReadRepository,
        audit: AuditLogger,
        clock: Clock,
        interpreter: SymptomInterpreter,
        settings: QuerySettings | None = None,
    ) -> None:
        self._repository = repository
        self._audit = audit
        self._clock = clock
        self._interpreter = interpreter
        self._settings = settings or QuerySettings()

    @property
    def settings(self) -> QuerySettings:
        """Parâmetros em uso."""
        return self._settings

    def get_creator_account_state(self, creator_id: str, requester_role: str) -> CreatorState:
        """Estado real da conta, com PII mascarado e dados financeiros só para quem pode ver."""
        with self._audit.track(
            tool=TOOL_ACCOUNT_STATE, raw_role=requester_role, subject_type="creator", subject_id=creator_id
        ):
            role = authorize(requester_role, Permission.READ_ACCOUNT_STATE)
            record = self._require_creator(creator_id)
            show_financial = has_permission(role, Permission.READ_FINANCIAL_DATA)
            return build_creator_state(record, self._brand_names(), self._clock.now(), show_financial=show_financial)

    def get_app_release_and_events(self, creator_id: str, app_version: str, requester_role: str) -> ReleaseEventsReport:
        """Changelog da versão e eventos recentes da conta, com destaque para falhas silenciosas."""
        with self._audit.track(
            tool=TOOL_RELEASE_EVENTS, raw_role=requester_role, subject_type="creator", subject_id=creator_id
        ):
            authorize(requester_role, Permission.READ_RELEASE_EVENTS)
            self._require_creator(creator_id)
            release = self._require_release(app_version)
            now = self._clock.now()
            window_start = now - timedelta(days=self._settings.event_window_days)
            events = tuple(e for e in self._repository.list_events(creator_id) if e.occurred_at >= window_start)
            silent = tuple(e for e in events if e.inconsistent_state and e.http_status < 500)
            return ReleaseEventsReport(
                creator_id=creator_id,
                app_version=release.version,
                release=release,
                release_risk_level=release_risk(release, events),
                events=events,
                silent_inconsistencies=len(silent),
                inconsistent_state_detected=bool(silent),
                window_days=self._settings.event_window_days,
                as_of=now,
            )

    def get_brand_affiliation_sla(self, brand_id: str, requester_role: str) -> BrandSla:
        """SLA de aprovação da marca, para separar falha da YouShop de marca lenta."""
        with self._audit.track(tool=TOOL_BRAND_SLA, raw_role=requester_role, subject_type="brand", subject_id=brand_id):
            authorize(requester_role, Permission.READ_BRAND_SLA)
            record = self._repository.get_brand(brand_id)
            if record is None:
                raise NotFoundError("Marca não encontrada.")
            return build_brand_sla(record, self._settings, self._clock.now())

    def search_policies_and_clusters(
        self, symptom_query: str, flow_area: FlowArea | str, requester_role: str
    ) -> PolicySearchResult:
        """Políticas e guias do fluxo, mais relatos parecidos agrupados por versão do app."""
        with self._audit.track(
            tool=TOOL_POLICY_SEARCH, raw_role=requester_role, subject_type="query", subject_id=str(flow_area)
        ):
            authorize(requester_role, Permission.SEARCH_POLICIES)
            flow = _parse_flow(flow_area)
            query = mask_text(symptom_query.strip())
            if len(query) < 3:
                raise InvalidQueryError("O relato precisa ter ao menos 3 caracteres.")
            document = self._repository.get_policy_document()
            terms = set(self._interpreter.extract_terms(query))
            guides = rank_guides(document.guides, flow, terms)
            vocabulary = {keyword for guide in guides for keyword in guide.keywords}
            return PolicySearchResult(
                flow_area=flow,
                matched_terms=tuple(sorted(terms & vocabulary)),
                rules=tuple(rule for rule in document.rules if rule.flow_area is flow),
                guides=guides,
                clusters=self._clusters_for(flow),
                cluster_threshold=self._settings.cluster_threshold,
                window_days=self._settings.cluster_window_days,
                as_of=self._clock.now(),
            )

    def get_policy_document(self) -> PolicyDocument:
        """Conteúdo do resource de políticas. Políticas são públicas e não exigem papel."""
        with self._audit.track(
            tool=POLICY_RESOURCE_URI,
            raw_role=None,
            subject_type="resource",
            subject_id=POLICY_RESOURCE_URI,
            event="mcp_resource_read",
        ):
            return self._repository.get_policy_document()

    def _require_creator(self, creator_id: str) -> CreatorRecord:
        record = self._repository.get_creator(creator_id)
        if record is None:
            raise NotFoundError("Creator não encontrado.")
        return record

    def _require_release(self, app_version: str) -> AppRelease:
        version = app_version.strip().removeprefix("v")
        if not _VERSION.fullmatch(version):
            raise InvalidQueryError("Versão do app inválida. Use o formato 0.19.5.")
        release = self._repository.get_release(version)
        if release is None:
            raise NotFoundError(f"Versão {version} não encontrada.")
        return release

    def _brand_names(self) -> Mapping[str, str]:
        return {brand.brand_id: brand.brand_name for brand in self._repository.list_brands()}

    def _clusters_for(self, flow_area: FlowArea) -> tuple[SilentCluster, ...]:
        now = self._clock.now()
        window_start = now - timedelta(days=self._settings.cluster_window_days)
        grouped: dict[str, list[tuple[SupportReportRecord, SymptomInterpretation]]] = defaultdict(list)
        for report in self._repository.list_support_reports():
            if not window_start <= report.reported_at <= now:
                continue
            reading = self._interpreter.interpret(mask_text(report.text))
            if reading.flow_area is flow_area:
                grouped[report.app_version].append((report, reading))
        clusters = [build_cluster(flow_area, version, items, self._settings) for version, items in grouped.items()]
        return tuple(sorted(clusters, key=lambda c: (c.distinct_creators, _version_key(c.app_version)), reverse=True))


def build_creator_state(
    record: CreatorRecord, brand_names: Mapping[str, str], now: datetime, *, show_financial: bool
) -> CreatorState:
    """Converte o registro interno no contrato público, aplicando máscara campo a campo."""
    checks = integrity_checks(record, brand_names)
    return CreatorState(
        creator_id=record.creator_id,
        display_name=mask_name(record.legal_name),
        cpf_masked=mask_cpf(record.cpf),
        email_masked=mask_email(record.email),
        pix_key_masked=mask_pix_key(record.pix_key) if show_financial else _HIDDEN,
        bank_account=_mask_bank(record.bank_account) if show_financial and record.bank_account else None,
        financial_data_visible=show_financial,
        available_balance=record.available_balance if show_financial else None,
        account_status=record.account_status,
        kyc_status=record.kyc_status,
        app_version=record.app_version,
        signup_completed_in_app=record.signup_completed_in_app,
        backend_profile_synced=record.backend_profile_synced,
        affiliations=tuple(_affiliation_view(item, brand_names, now) for item in record.affiliations),
        coupons=tuple(
            CouponView(code=coupon.code, brand_id=coupon.brand_id, discount_pct=coupon.discount_pct)
            for coupon in record.coupons
        ),
        links_2you=tuple(Link2YouView(slug=link.slug, active=link.active) for link in record.links_2you),
        samples_requested=record.samples_requested,
        withdrawal_attempts=tuple(
            WithdrawalAttemptView(attempted_at=attempt.attempted_at, amount=attempt.amount, outcome=attempt.outcome)
            for attempt in record.withdrawal_attempts
        )
        if show_financial
        else (),
        integrity_checks=checks,
        state_inconsistent=any(not check.passed and check.kind == "consistency" for check in checks),
        as_of=now,
    )


def integrity_checks(record: CreatorRecord, brand_names: Mapping[str, str]) -> tuple[IntegrityCheck, ...]:
    """Prova de estado: confronta o que o app mostrou com o que o backend gravou."""
    pending = [item for item in record.affiliations if item.status is AffiliationStatus.PENDING]
    outside_queue = [brand_names.get(item.brand_id, item.brand_id) for item in pending if not item.forwarded_to_brand]
    app_side = "concluído" if record.signup_completed_in_app else "não concluído"
    backend_side = "sincronizado" if record.backend_profile_synced else record.account_status.value
    if outside_queue:
        queue_detail = "Fora da fila: " + ", ".join(outside_queue)
    elif pending:
        queue_detail = f"{len(pending)} pedido(s) pendente(s), todos na fila da marca"
    else:
        queue_detail = "Nenhum pedido pendente"
    return (
        IntegrityCheck(
            check_id="signup_sync",
            description="Cadastro concluído no app e sincronizado no backend",
            passed=record.backend_profile_synced or not record.signup_completed_in_app,
            kind="consistency",
            detail=f"App: {app_side} · Backend: {backend_side}",
        ),
        IntegrityCheck(
            check_id="affiliation_queue",
            description="Pedidos de afiliação pendentes estão na fila da marca",
            passed=not outside_queue,
            kind="consistency",
            detail=queue_detail,
        ),
        IntegrityCheck(
            check_id="kyc",
            description="Validação de identidade aprovada",
            passed=record.kyc_status is KycStatus.APPROVED,
            kind="readiness",
            detail=f"KYC: {record.kyc_status.value}",
        ),
        IntegrityCheck(
            check_id="bank_account",
            description="Conta bancária cadastrada para saque",
            passed=record.bank_account is not None,
            kind="readiness",
            detail="Cadastrada" if record.bank_account else "Não cadastrada",
        ),
    )


def release_risk(release: AppRelease, events: Sequence[AppEvent]) -> ReleaseRiskLevel:
    """Alto se a versão mexeu num fluxo crítico e a conta tem falha silenciosa nesse fluxo."""
    silent_in_changed_flow = any(
        event.inconsistent_state and event.app_version == release.version and event.flow_area in release.flows_touched
        for event in events
    )
    if silent_in_changed_flow:
        return ReleaseRiskLevel.HIGH
    if _CRITICAL_FLOWS.intersection(release.flows_touched):
        return ReleaseRiskLevel.MEDIUM
    return ReleaseRiskLevel.LOW


def build_brand_sla(record: BrandRecord, settings: QuerySettings, now: datetime) -> BrandSla:
    """Calcula a saúde do SLA da marca a partir das métricas brutas."""
    too_slow = record.avg_approval_days > record.sla_target_days * settings.brand_sla_tolerance
    too_quiet = record.response_rate_pct < settings.brand_min_response_rate_pct
    return BrandSla(
        brand_id=record.brand_id,
        brand_name=record.brand_name,
        avg_approval_days=record.avg_approval_days,
        sla_target_days=record.sla_target_days,
        response_rate_pct=record.response_rate_pct,
        pending_queue=record.pending_queue,
        max_coupon_discount_pct=record.max_coupon_discount_pct,
        status=SlaStatus.DEGRADED if too_slow or too_quiet else SlaStatus.HEALTHY,
        measured_window_days=record.measured_window_days,
        as_of=now,
    )


def rank_guides(guides: Sequence[HelpGuide], flow_area: FlowArea, terms: set[str]) -> tuple[HelpGuide, ...]:
    """Guias do fluxo, ordenados pela quantidade de termos do relato que aparecem nas palavras-chave."""
    in_flow = [guide for guide in guides if guide.flow_area is flow_area]
    return tuple(sorted(in_flow, key=lambda guide: len(terms.intersection(guide.keywords)), reverse=True))


def build_cluster(
    flow_area: FlowArea,
    version: str,
    items: Sequence[tuple[SupportReportRecord, SymptomInterpretation]],
    settings: QuerySettings,
) -> SilentCluster:
    """Agrupa relatos do mesmo fluxo e versão. Conta creators distintos, não relatos."""
    creators = {report.creator_id for report, _ in items}
    moments = [report.reported_at for report, _ in items]
    return SilentCluster(
        flow_area=flow_area,
        app_version=version,
        distinct_creators=len(creators),
        report_count=len(items),
        meets_threshold=len(creators) >= settings.cluster_threshold,
        first_reported_at=min(moments),
        last_reported_at=max(moments),
        reports=tuple(
            ClusterReport(
                report_id=report.report_id,
                creator_id=report.creator_id,
                app_version=report.app_version,
                reported_at=report.reported_at,
                excerpt=_excerpt(mask_text(report.text), settings.excerpt_length),
                stuck_signal=reading.stuck_signal,
            )
            for report, reading in items
        ),
    )


def _affiliation_view(item: AffiliationRecord, brand_names: Mapping[str, str], now: datetime) -> AffiliationView:
    days_pending = None
    if item.status is AffiliationStatus.PENDING:
        days_pending = (now.date() - item.requested_at.astimezone(now.tzinfo).date()).days
    return AffiliationView(
        brand_id=item.brand_id,
        brand_name=brand_names.get(item.brand_id, item.brand_id),
        status=item.status,
        requested_at=item.requested_at,
        days_pending=days_pending,
        forwarded_to_brand=item.forwarded_to_brand,
    )


def _mask_bank(account: BankAccountRecord) -> MaskedBankAccount:
    return MaskedBankAccount(
        bank_code=account.bank_code,
        bank_name=account.bank_name,
        agency=mask_agency(account.agency),
        account=mask_account_number(account.account_number),
        account_type=account.account_type,
    )


def _parse_flow(flow_area: FlowArea | str) -> FlowArea:
    try:
        return FlowArea(flow_area)
    except ValueError as error:
        raise InvalidQueryError("Fluxo inválido.") from error


def _excerpt(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())
