"""Motor de diagnóstico: classifica o caso em exatamente um desfecho.

Regras de ouro aplicadas aqui:
- 0 dado inventado: todo valor nas respostas vem de um `CaseFile` montado só com retornos das tools.
- Anti-ruído: QA só é acionado com dupla confirmação (relato de travamento + inconsistência de
  estado ou cluster de creators distintos na mesma versão) e sem regra ou marca que explique o sintoma.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal

from klastro.domain.enums import AffiliationStatus, DiagnosisCategory, FlowArea, RouteTarget, SlaStatus
from klastro.domain.models import (
    AffiliationView,
    AppEvent,
    BrandSignal,
    BrandSla,
    CaseFile,
    DiagnosisResult,
    DoubleConfirmation,
    Evidence,
    HelpGuide,
    IntegrityCheck,
    QaDossier,
    SilentCluster,
    UxDebt,
)
from klastro.domain.tool_names import (
    POLICY_RESOURCE_URI,
    TOOL_ACCOUNT_STATE,
    TOOL_BRAND_SLA,
    TOOL_POLICY_SEARCH,
    TOOL_RELEASE_EVENTS,
)
from klastro.services.formatting import format_brl, format_date, format_datetime, format_decimal, join_names
from klastro.services.symptom_interpreter import normalize

RuleKind = Literal["withdrawal_minimum", "coupon_how_to", "coupon_needs_approval", "samples", "link_2you"]

_STEP_TEMPLATES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "APP_UPDATED": "Atualizar o app para a versão {version}.",
        "SIGNUP_COMPLETED_IN_APP": "Concluir o novo fluxo de cadastro no app.",
        "SIGNUP_PROFILE_INCOMPLETE_SILENT_STATE": (
            "Conferir o perfil no backend: esperado sincronizado; observado {account_status} com HTTP {http_status}."
        ),
        "AFFILIATION_REQUESTED": "Pedir afiliação a uma marca da vitrine.",
        "AFFILIATION_NOT_IN_BRAND_QUEUE": (
            "Conferir a fila da marca: esperado pedido presente; observado pedido ausente (HTTP {http_status})."
        ),
    }
)


@dataclass(frozen=True, slots=True)
class RuleFinding:
    """Regra vigente que explica o sintoma com a conta íntegra."""

    kind: RuleKind
    facts: tuple[Evidence, ...]
    guide_url: str
    brand: BrandSla | None = None


@dataclass(frozen=True, slots=True)
class BrandFinding:
    """Pedido na fila de uma marca com SLA degradado."""

    affiliation: AffiliationView
    sla: BrandSla
    facts: tuple[Evidence, ...]


def first_name(case: CaseFile) -> str:
    """Primeiro nome do creator, para a saudação."""
    return case.state.display_name.split(" ")[0] or "tudo bem"


def relevant_cluster(case: CaseFile) -> SilentCluster | None:
    """Cluster do mesmo fluxo e da mesma versão do app do creator."""
    for cluster in case.policy_search.clusters:
        if cluster.app_version == case.state.app_version and cluster.flow_area is case.interpretation.flow_area:
            return cluster
    return None


def state_inconsistency(case: CaseFile) -> bool:
    """Inconsistência de estado vista pela conta ou pelos eventos da versão."""
    return case.state.state_inconsistent or case.release_events.inconsistent_state_detected


def find_guide(case: CaseFile, flow_area: FlowArea, fallback_url: str) -> str:
    """URL do guia mais relevante devolvido pela busca, ou o guia da política."""
    guides: Sequence[HelpGuide] = [guide for guide in case.policy_search.guides if guide.flow_area is flow_area]
    return guides[0].url if guides else fallback_url


def sla_for(case: CaseFile, brand_id: str) -> BrandSla | None:
    """SLA da marca devolvido pela tool 3."""
    return next((sla for sla in case.brand_slas if sla.brand_id == brand_id), None)


def failed_consistency_checks(case: CaseFile) -> tuple[IntegrityCheck, ...]:
    """Verificações de consistência que falharam."""
    return tuple(c for c in case.state.integrity_checks if c.kind == "consistency" and not c.passed)


class QaGate:
    """Regra anti-ruído: decide se o caso merece um dossiê para QA."""

    def evaluate(
        self,
        *,
        stuck_report: bool,
        state_inconsistent: bool,
        cluster_size: int,
        threshold: int,
        explained_by_rule: bool,
        explained_by_brand: bool,
        app_version: str,
    ) -> DoubleConfirmation:
        """Aplica a dupla confirmação e explica a decisão em linguagem simples."""
        cluster_ok = cluster_size >= threshold
        explained = explained_by_rule or explained_by_brand
        allowed = stuck_report and (state_inconsistent or (cluster_ok and not explained))
        if allowed:
            reasons = ["Relato descreve travamento."]
            if state_inconsistent:
                reasons.append("Inconsistência de estado confirmada pelas tools.")
            if cluster_ok:
                reasons.append(
                    f"{cluster_size} creators distintos com o mesmo sintoma na v{app_version} (limiar {threshold})."
                )
        else:
            reasons = self._block_reasons(
                stuck_report, state_inconsistent, cluster_size, threshold, explained_by_rule, explained_by_brand
            )
        return DoubleConfirmation(
            stuck_report=stuck_report,
            state_inconsistency=state_inconsistent,
            cluster_distinct_creators=cluster_size,
            cluster_threshold=threshold,
            explained_by_rule=explained_by_rule,
            explained_by_brand=explained_by_brand,
            qa_dossier_allowed=allowed,
            reasons=tuple(reasons),
        )

    @staticmethod
    def _block_reasons(
        stuck_report: bool,
        state_inconsistent: bool,
        cluster_size: int,
        threshold: int,
        explained_by_rule: bool,
        explained_by_brand: bool,
    ) -> list[str]:
        reasons: list[str] = []
        if not stuck_report:
            reasons.append("O relato é uma dúvida, não descreve travamento.")
        if explained_by_rule:
            reasons.append("Uma regra vigente explica o sintoma e a conta está íntegra.")
        if explained_by_brand:
            reasons.append("O pedido está na fila da marca, que está com SLA degradado.")
        if not state_inconsistent:
            reasons.append("Nenhuma inconsistência de estado na conta.")
        if cluster_size >= threshold and (explained_by_rule or explained_by_brand):
            reasons.append(f"Há {cluster_size} creators com o mesmo sintoma, mas a causa já está explicada.")
        elif cluster_size < threshold:
            reasons.append(f"Cluster abaixo do limiar ({cluster_size} de {threshold} creators distintos).")
        return reasons


class RuleExplainer:
    """Procura uma regra vigente que explique o relato sem haver falha na conta."""

    def explain(self, case: CaseFile) -> RuleFinding | None:
        """Devolve a regra que explica o sintoma, ou None."""
        if state_inconsistency(case):
            return None
        handlers: Mapping[FlowArea, Callable[[CaseFile], RuleFinding | None]] = {
            FlowArea.WITHDRAWAL: self._withdrawal,
            FlowArea.COUPON: self._coupon,
            FlowArea.SAMPLES: self._samples,
            FlowArea.LINK_2YOU: self._link_2you,
        }
        handler = handlers.get(case.interpretation.flow_area)
        return handler(case) if handler else None

    @staticmethod
    def _withdrawal(case: CaseFile) -> RuleFinding | None:
        policy = case.policies.withdrawal
        balance = case.state.available_balance
        if balance is None or balance >= policy.minimum_amount:
            return None
        blocked = [a for a in case.state.withdrawal_attempts if a.outcome == "BLOCKED_BELOW_MINIMUM"]
        facts = [Evidence(source=TOOL_ACCOUNT_STATE, fact=f"Saldo disponível: {format_brl(balance)}.")]
        if blocked:
            facts.append(Evidence(source=TOOL_ACCOUNT_STATE,
                                  fact=f"{len(blocked)} tentativa(s) de saque recusada(s) pela regra de mínimo."))
        facts += [
            Evidence(source=POLICY_RESOURCE_URI, fact=f"Valor mínimo para saque: {format_brl(policy.minimum_amount)}."),
            Evidence(source=POLICY_RESOURCE_URI,
                     fact=f"Taxa de {format_brl(policy.fee_amount)} para saques abaixo de "
                          f"{format_brl(policy.fee_exempt_from)}."),
            Evidence(source=POLICY_RESOURCE_URI,
                     fact=f"Liberação das vendas: D+{policy.release_days_card} no cartão e "
                          f"D+{policy.release_days_pix} no Pix ou boleto."),
        ]
        guide = find_guide(case, FlowArea.WITHDRAWAL, policy.guide_url)
        return RuleFinding(kind="withdrawal_minimum", facts=tuple(facts), guide_url=guide)

    @staticmethod
    def _coupon(case: CaseFile) -> RuleFinding | None:
        guide = find_guide(case, FlowArea.COUPON, case.policies.coupon.guide_url)
        approved = [a for a in case.state.affiliations if a.status is AffiliationStatus.APPROVED]
        if not approved:
            facts = (Evidence(source=TOOL_ACCOUNT_STATE, fact="Nenhuma marca aprovou a afiliação ainda."),
                     Evidence(source=POLICY_RESOURCE_URI, fact="Cupom só pode ser criado depois da aprovação."))
            return RuleFinding(kind="coupon_needs_approval", facts=facts, guide_url=guide)
        coupon_brands = {coupon.brand_id for coupon in case.state.coupons}
        target = next((a for a in approved if a.brand_id not in coupon_brands), approved[0])
        sla = sla_for(case, target.brand_id)
        facts_list = [
            Evidence(source=TOOL_ACCOUNT_STATE,
                     fact=f"Conta {case.state.account_status.value} e KYC {case.state.kyc_status.value}."),
            Evidence(source=TOOL_ACCOUNT_STATE, fact=f"Afiliação aprovada: {target.brand_name}."),
            Evidence(source=TOOL_ACCOUNT_STATE,
                     fact="Nenhum cupom criado para essa marca." if target.brand_id not in coupon_brands
                     else "Já existe cupom para essa marca."),
        ]
        if sla:
            facts_list.append(Evidence(source=TOOL_BRAND_SLA,
                                       fact=f"{sla.brand_name} permite até {sla.max_coupon_discount_pct}% de desconto."))
        facts_list.append(Evidence(source=TOOL_POLICY_SEARCH, fact=f"Guia oficial: {guide}"))
        return RuleFinding(kind="coupon_how_to", facts=tuple(facts_list), guide_url=guide, brand=sla)

    @staticmethod
    def _samples(case: CaseFile) -> RuleFinding:
        policy = case.policies.samples
        facts = (
            Evidence(source=TOOL_ACCOUNT_STATE, fact=f"Amostras pedidas: {case.state.samples_requested}."),
            Evidence(source=POLICY_RESOURCE_URI, fact=f"Limite por creator: {policy.max_samples} amostras."),
        )
        return RuleFinding(kind="samples", facts=facts, guide_url=find_guide(case, FlowArea.SAMPLES, policy.guide_url))

    @staticmethod
    def _link_2you(case: CaseFile) -> RuleFinding | None:
        guides = [guide for guide in case.policy_search.guides if guide.flow_area is FlowArea.LINK_2YOU]
        if not guides:
            return None
        facts = (Evidence(source=TOOL_POLICY_SEARCH, fact=f"Guia oficial: {guides[0].title}."),)
        return RuleFinding(kind="link_2you", facts=facts, guide_url=guides[0].url)


class BrandDependencyDetector:
    """Separa marca lenta de falha da YouShop."""

    def detect(self, case: CaseFile) -> BrandFinding | None:
        """Pedido pendente, entregue à marca, e marca com SLA degradado."""
        if state_inconsistency(case):
            return None
        for affiliation in case.state.affiliations:
            if affiliation.status is not AffiliationStatus.PENDING or not affiliation.forwarded_to_brand:
                continue
            sla = sla_for(case, affiliation.brand_id)
            if sla is not None and sla.status is SlaStatus.DEGRADED:
                return BrandFinding(affiliation=affiliation, sla=sla, facts=self._facts(affiliation, sla))
        return None

    @staticmethod
    def _facts(affiliation: AffiliationView, sla: BrandSla) -> tuple[Evidence, ...]:
        return (
            Evidence(source=TOOL_ACCOUNT_STATE, fact="Verificações de consistência da conta: todas aprovadas."),
            Evidence(source=TOOL_ACCOUNT_STATE,
                     fact=f"Pedido à {sla.brand_name} enviado em {format_date(affiliation.requested_at)} e na fila "
                          f"da marca há {affiliation.days_pending} dia(s)."),
            Evidence(source=TOOL_BRAND_SLA,
                     fact=f"{sla.brand_name}: média de {format_decimal(sla.avg_approval_days)} dias para aprovar "
                          f"(meta de {sla.sla_target_days}), {sla.response_rate_pct}% de resposta e "
                          f"{sla.pending_queue} pedidos na fila."),
        )


class ReplyComposer:
    """Escreve as respostas prontas para o atendente, só com dados do caso."""

    def regression(self, case: CaseFile, dossier_id: str) -> str:
        """Resposta transparente para falha da YouShop."""
        failed = {check.check_id for check in failed_consistency_checks(case)}
        version = case.state.app_version
        stuck_brands = [a.brand_name for a in case.state.affiliations
                        if a.status is AffiliationStatus.PENDING and not a.forwarded_to_brand]
        problems: list[str] = []
        if "signup_sync" in failed:
            problems.append(f"depois da atualização para a versão {version}, seu perfil não terminou de sincronizar")
        if "affiliation_queue" in failed and stuck_brands:
            problems.append(f"o pedido de afiliação à {join_names(stuck_brands)} não chegou à marca")
        if problems:
            finding = (f"Conferi seu cadastro e encontrei uma falha do nosso lado: {' e '.join(problems)}. "
                       "Você não fez nada de errado.")
        else:
            finding = f"Conferi seu cadastro e vi que outros creators relataram o mesmo problema na versão {version}."
        return (
            f"Olá, {first_name(case)}! {finding} Já abrimos um chamado técnico ({dossier_id}) "
            "com o time de QA e vamos te atualizar por aqui."
        )

    def rule(self, case: CaseFile, finding: RuleFinding) -> str:
        """Resposta para dúvida de regra ou de uso."""
        name = first_name(case)
        if finding.kind == "withdrawal_minimum":
            policy = case.policies.withdrawal
            balance = case.state.available_balance
            balance_text = format_brl(balance) if balance is not None else "abaixo do mínimo"
            minimum = format_brl(policy.minimum_amount)
            return (
                f"Olá, {name}! Seu saldo disponível é {balance_text} e o valor mínimo para saque é {minimum}, "
                f"por isso o app não conclui o pedido. Não é erro na sua conta: quando o saldo chegar a {minimum}, "
                f"o saque libera. Saques abaixo de {format_brl(policy.fee_exempt_from)} têm taxa de "
                f"{format_brl(policy.fee_amount)}, e as vendas ficam disponíveis em D+{policy.release_days_card} "
                f"no cartão e em D+{policy.release_days_pix} no Pix ou boleto. Passo a passo: {finding.guide_url}"
            )
        if finding.kind == "coupon_how_to" and finding.brand is not None:
            brand = finding.brand.brand_name
            return (
                f"Olá, {name}! Sua conta está ativa e a {brand} já aprovou sua afiliação, então você já pode criar "
                f"seu cupom. No app, toque em “Meus cupons”, escolha a {brand} e defina o nome e o desconto. "
                f"A {brand} permite até {finding.brand.max_coupon_discount_pct}% de desconto. "
                f"Passo a passo: {finding.guide_url}"
            )
        if finding.kind == "coupon_needs_approval":
            return (
                f"Olá, {name}! O cupom só pode ser criado depois que a marca aprova sua afiliação, e isso ainda "
                f"não aconteceu. Você acompanha o status em Afiliações. Passo a passo: {finding.guide_url}"
            )
        if finding.kind == "samples":
            return (
                f"Olá, {name}! Cada creator pode pedir até {case.policies.samples.max_samples} amostras, e cada "
                f"pedido fica em análise até a marca avaliar. Passo a passo: {finding.guide_url}"
            )
        return f"Olá, {name}! Separei o passo a passo oficial para você: {finding.guide_url}"

    def brand(self, case: CaseFile, finding: BrandFinding) -> str:
        """Resposta para quando a decisão está com a marca parceira."""
        brand = finding.sla.brand_name
        return (
            f"Olá, {first_name(case)}! Conferi sua conta e está tudo certo com o seu cadastro. Seu pedido de "
            f"afiliação à {brand} foi enviado em {format_date(finding.affiliation.requested_at)} e está na fila "
            f"da marca. Quem aprova é a {brand}, que hoje leva em média "
            f"{format_decimal(finding.sla.avg_approval_days)} dias para responder. Já avisamos o time comercial "
            "para acompanhar com a marca."
        )

    def inconclusive(self, case: CaseFile) -> str:
        """Resposta quando nada explica o relato e não há base para acionar QA."""
        name = first_name(case)
        if state_inconsistency(case):
            return (
                f"Olá, {name}! Antes de te orientar, quero confirmar uma coisa: você conseguiu concluir o cadastro "
                "e acompanhar seus pedidos de afiliação normalmente? Se algo travou, me conta em qual tela parou."
            )
        return (
            f"Olá, {name}! Conferi sua conta e não encontrei erro nem regra que explique o que "
            "aconteceu. Pode me contar em qual tela parou e o que aparece nela? Assim consigo te ajudar mais rápido."
        )


class DossierBuilder:
    """Monta o dossiê técnico reproduzível para QA."""

    def build(
        self, case: CaseFile, cluster: SilentCluster | None, confirmation: DoubleConfirmation, dossier_id: str
    ) -> QaDossier:
        """Junta versão, passo travado, estado inconsistente e relatos correlacionados."""
        release = case.release_events.release
        failed = failed_consistency_checks(case)
        inconsistent = [event for event in case.release_events.events if event.inconsistent_state]
        correlated = tuple(r for r in cluster.reports if r.creator_id != case.state.creator_id) if cluster else ()
        pending_days = [a.days_pending or 0 for a in case.state.affiliations]
        high = (cluster is not None and cluster.meets_threshold) or max(pending_days, default=0) >= 3
        return QaDossier(
            dossier_id=dossier_id,
            title=f"Regressão silenciosa suspeita · {case.interpretation.flow_area.label} · v{release.version}",
            priority="ALTA" if high else "MEDIA",
            creator_id=case.state.creator_id,
            app_version=release.version,
            release_date=release.released_on,
            release_changelog=release.changelog,
            flow_area=case.interpretation.flow_area,
            stuck_step="; ".join(f"{check.description} ({check.detail})" for check in failed)
            or "Sem passo identificado na conta; ver relatos correlacionados.",
            inconsistent_state=tuple(
                f"{event.event_type} · HTTP {event.http_status} · {format_datetime(event.occurred_at)}"
                for event in inconsistent
            ),
            http_status_observed=tuple(sorted({event.http_status for event in inconsistent})),
            reproduction_steps=self._steps(case, case.release_events.events),
            correlated_reports=correlated,
            confirmation=confirmation,
            evidence=regression_evidence(case, cluster),
        )

    @staticmethod
    def _steps(case: CaseFile, events: Sequence[AppEvent]) -> tuple[str, ...]:
        steps = [
            _STEP_TEMPLATES[event.event_type].format(
                version=event.app_version,
                account_status=case.state.account_status.value,
                http_status=event.http_status,
            )
            for event in events
            if event.event_type in _STEP_TEMPLATES
        ]
        return tuple(dict.fromkeys(steps))


def regression_evidence(case: CaseFile, cluster: SilentCluster | None) -> tuple[Evidence, ...]:
    """Fatos que sustentam a suspeita de regressão."""
    release = case.release_events.release
    facts = [Evidence(source=TOOL_ACCOUNT_STATE, fact=f"Status da conta: {case.state.account_status.value}.")]
    facts += [Evidence(source=TOOL_ACCOUNT_STATE, fact=f"Falhou: {c.description} ({c.detail}).")
              for c in failed_consistency_checks(case)]
    facts.append(Evidence(source=TOOL_RELEASE_EVENTS,
                          fact=f"v{release.version} publicada em {format_date(release.released_on)}: "
                               f"{join_names(list(release.changelog))}."))
    facts += [Evidence(source=TOOL_RELEASE_EVENTS,
                       fact=f"{e.event_type} com HTTP {e.http_status} em {format_datetime(e.occurred_at)}.")
              for e in case.release_events.events if e.inconsistent_state]
    if cluster is not None:
        facts.append(Evidence(source=TOOL_POLICY_SEARCH,
                              fact=f"{cluster.distinct_creators} creators distintos e {cluster.report_count} relatos "
                                   f"parecidos na v{cluster.app_version} (limiar {case.policy_search.cluster_threshold})."))
    return tuple(facts)


@dataclass
class _Sequence:
    prefix: str
    counter: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    def next(self) -> str:
        return f"{self.prefix}-{next(self.counter):04d}"


class DiagnosisService:
    """Orquestra as regras e devolve exatamente um desfecho por caso."""

    def __init__(
        self,
        *,
        gate: QaGate | None = None,
        rules: RuleExplainer | None = None,
        brands: BrandDependencyDetector | None = None,
        composer: ReplyComposer | None = None,
        dossiers: DossierBuilder | None = None,
    ) -> None:
        self._gate = gate or QaGate()
        self._rules = rules or RuleExplainer()
        self._brands = brands or BrandDependencyDetector()
        self._composer = composer or ReplyComposer()
        self._dossiers = dossiers or DossierBuilder()
        self._case_ids = _Sequence("KLS")
        self._dossier_ids = _Sequence("QA")

    def diagnose(self, case: CaseFile) -> DiagnosisResult:
        """Classifica o caso, escreve a resposta e encaminha para os times certos."""
        cluster = relevant_cluster(case)
        rule = self._rules.explain(case)
        brand = self._brands.detect(case)
        confirmation = self._gate.evaluate(
            stuck_report=case.interpretation.stuck_signal,
            state_inconsistent=state_inconsistency(case),
            cluster_size=cluster.distinct_creators if cluster else 0,
            threshold=case.policy_search.cluster_threshold,
            explained_by_rule=rule is not None,
            explained_by_brand=brand is not None,
            app_version=case.state.app_version,
        )
        case_id = self._case_ids.next()
        if confirmation.qa_dossier_allowed:
            return self._regression(case, case_id, cluster, confirmation)
        if rule is not None:
            return self._rule(case, case_id, rule, cluster, confirmation)
        if brand is not None:
            return self._brand(case, case_id, brand, confirmation)
        return self._inconclusive(case, case_id, confirmation)

    def _regression(
        self, case: CaseFile, case_id: str, cluster: SilentCluster | None, confirmation: DoubleConfirmation
    ) -> DiagnosisResult:
        dossier = self._dossiers.build(case, cluster, confirmation, self._dossier_ids.next())
        signals: list[str] = []
        if confirmation.state_inconsistency:
            signals.append("estado inconsistente confirmado")
        if cluster is not None and cluster.meets_threshold:
            signals.append(f"{cluster.distinct_creators} creators distintos com o mesmo sintoma")
        return _result(
            case, case_id, DiagnosisCategory.SILENT_REGRESSION_SUSPECT,
            headline=f"Regressão silenciosa suspeita na v{case.state.app_version}: {' e '.join(signals)}.",
            reply=self._composer.regression(case, dossier.dossier_id),
            routes=(RouteTarget.SUPPORT, RouteTarget.QA),
            confirmation=confirmation,
            evidence=dossier.evidence,
            qa_dossier=dossier,
        )

    def _rule(
        self,
        case: CaseFile,
        case_id: str,
        finding: RuleFinding,
        cluster: SilentCluster | None,
        confirmation: DoubleConfirmation,
    ) -> DiagnosisResult:
        evidence = list(finding.facts)
        if cluster is not None and cluster.distinct_creators > 1:
            evidence.append(Evidence(source=TOOL_POLICY_SEARCH,
                                     fact=f"{cluster.distinct_creators} creators relataram o mesmo na "
                                          f"v{cluster.app_version}: sinal para priorizar a melhoria."))
        return _result(
            case, case_id, DiagnosisCategory.RULE_OR_UX_FRICTION,
            headline=_rule_headline(case, finding),
            reply=self._composer.rule(case, finding),
            routes=(RouteTarget.SUPPORT, RouteTarget.PRODUCT),
            confirmation=confirmation,
            evidence=tuple(evidence),
            ux_debt=_ux_debt(case, finding, cluster, tuple(evidence)),
        )

    def _brand(
        self, case: CaseFile, case_id: str, finding: BrandFinding, confirmation: DoubleConfirmation
    ) -> DiagnosisResult:
        sla = finding.sla
        signal = BrandSignal(
            brand_id=sla.brand_id,
            brand_name=sla.brand_name,
            message=f"{sla.brand_name}: média de {format_decimal(sla.avg_approval_days)} dias para aprovar "
                    f"afiliações (meta de {sla.sla_target_days} dias), {sla.response_rate_pct}% de resposta e "
                    f"{sla.pending_queue} pedidos na fila.",
            avg_approval_days=sla.avg_approval_days,
            sla_target_days=sla.sla_target_days,
            pending_queue=sla.pending_queue,
        )
        return _result(
            case, case_id, DiagnosisCategory.EXTERNAL_BRAND_DEPENDENCY,
            headline=f"Dependência da marca: pedido na fila da {sla.brand_name}, com SLA degradado "
                     f"({format_decimal(sla.avg_approval_days)} dias em média). Conta íntegra.",
            reply=self._composer.brand(case, finding),
            routes=(RouteTarget.SUPPORT, RouteTarget.COMMERCIAL),
            confirmation=confirmation,
            evidence=finding.facts,
            brand_signal=signal,
        )

    def _inconclusive(self, case: CaseFile, case_id: str, confirmation: DoubleConfirmation) -> DiagnosisResult:
        cluster_fact = Evidence(
            source=TOOL_POLICY_SEARCH,
            fact=f"Cluster na versão do creator: {confirmation.cluster_distinct_creators} de "
                 f"{confirmation.cluster_threshold} creators distintos.",
        )
        if state_inconsistency(case):
            headline = ("Conta com inconsistência de estado, mas o relato não descreve travamento: "
                        "confirmar com o creator antes de acionar QA.")
            evidence = (*regression_evidence(case, None), cluster_fact)
        else:
            headline = "Sem evidência de falha: orientar o creator e pedir detalhes da tela."
            evidence = (
                Evidence(source=TOOL_ACCOUNT_STATE, fact="Verificações de consistência da conta: todas aprovadas."),
                cluster_fact,
            )
        return _result(
            case, case_id, DiagnosisCategory.RULE_OR_UX_FRICTION,
            headline=headline,
            reply=self._composer.inconclusive(case),
            routes=(RouteTarget.SUPPORT,),
            confirmation=confirmation,
            evidence=evidence,
        )


def _rule_headline(case: CaseFile, finding: RuleFinding) -> str:
    if finding.kind == "withdrawal_minimum" and case.state.available_balance is not None:
        return (f"Regra de saque: saldo de {format_brl(case.state.available_balance)} abaixo do mínimo de "
                f"{format_brl(case.policies.withdrawal.minimum_amount)}. Conta íntegra.")
    if finding.kind == "coupon_how_to" and finding.brand is not None:
        return f"Dúvida de uso: conta íntegra, afiliação aprovada na {finding.brand.brand_name} e nenhum cupom criado."
    return f"Dúvida de regra ou de uso em {case.interpretation.flow_area.label}. Conta íntegra."


def _ux_debt(
    case: CaseFile, finding: RuleFinding, cluster: SilentCluster | None, evidence: tuple[Evidence, ...]
) -> UxDebt:
    affected = cluster.distinct_creators if cluster else 1
    if finding.kind == "withdrawal_minimum":
        policy = case.policies.withdrawal
        changed = [item for item in case.release_events.release.changelog if "saque" in normalize(item)]
        context = f" A v{case.state.app_version} trouxe “{changed[0]}”." if changed else ""
        return UxDebt(
            title="A tela de saque não mostra o mínimo nem a taxa",
            recommendation=f"Mostrar na tela de saque o mínimo de {format_brl(policy.minimum_amount)}, a taxa de "
                           f"{format_brl(policy.fee_amount)} e quanto falta para sacar. É ajuste de interface e não "
                           f"precisa de IA.{context}",
            needs_ai=False, affected_creators_signal=affected, evidence=evidence,
        )
    if finding.kind in ("coupon_how_to", "coupon_needs_approval"):
        return UxDebt(
            title="Creator aprovado não encontra onde criar o cupom",
            recommendation="Mostrar o atalho “Meus cupons” logo depois da aprovação na marca, já com o limite de "
                           "desconto da marca.",
            needs_ai=False, affected_creators_signal=affected, evidence=evidence,
        )
    return UxDebt(
        title=f"Passo a passo de {case.interpretation.flow_area.label} difícil de achar no app",
        recommendation="Levar o guia oficial para dentro da tela do fluxo.",
        needs_ai=False, affected_creators_signal=affected, evidence=evidence,
    )


def _result(
    case: CaseFile,
    case_id: str,
    category: DiagnosisCategory,
    *,
    headline: str,
    reply: str,
    routes: tuple[RouteTarget, ...],
    confirmation: DoubleConfirmation,
    evidence: tuple[Evidence, ...],
    qa_dossier: QaDossier | None = None,
    ux_debt: UxDebt | None = None,
    brand_signal: BrandSignal | None = None,
) -> DiagnosisResult:
    tools = [TOOL_ACCOUNT_STATE, TOOL_RELEASE_EVENTS]
    if case.brand_slas:
        tools.append(TOOL_BRAND_SLA)
    tools += [TOOL_POLICY_SEARCH, POLICY_RESOURCE_URI]
    urgent = case.interpretation.urgency == "high" or category is DiagnosisCategory.SILENT_REGRESSION_SUSPECT
    return DiagnosisResult(
        case_id=case_id,
        creator_id=case.state.creator_id,
        category=category,
        support_priority="ALTA" if urgent else "NORMAL",
        headline=headline,
        agent_reply=reply,
        routes=routes,
        qa_alert=RouteTarget.QA in routes,
        confirmation=confirmation,
        qa_dossier=qa_dossier,
        ux_debt=ux_debt,
        brand_signal=brand_signal,
        evidence=evidence,
        tools_used=tuple(tools),
    )
