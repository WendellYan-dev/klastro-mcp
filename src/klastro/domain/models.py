"""Contratos públicos (Pydantic v2) das tools, do resource e do diagnóstico.

Todo modelo daqui herda de `PiiSafeModel`: se algum campo carregar CPF, e-mail, telefone,
chave Pix ou dado bancário em claro, a criação do objeto falha com `PiiLeakError`.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from klastro.domain.enums import (
    AccountStatus,
    AffiliationStatus,
    DiagnosisCategory,
    FlowArea,
    KycStatus,
    ReleaseRiskLevel,
    RouteTarget,
    SlaStatus,
)
from klastro.security.masking import ensure_no_pii


class PiiSafeModel(BaseModel):
    """Base imutável e estrita que recusa PII em claro em qualquer campo."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    @model_validator(mode="after")
    def _reject_raw_pii(self) -> Self:
        ensure_no_pii(self.model_dump(mode="json"), origin=type(self).__name__)
        return self


class MaskedBankAccount(PiiSafeModel):
    """Conta bancária com agência e número mascarados."""

    bank_code: str
    bank_name: str
    agency: str
    account: str
    account_type: str


class AffiliationView(PiiSafeModel):
    """Afiliação como o atendente enxerga."""

    brand_id: str
    brand_name: str
    status: AffiliationStatus
    requested_at: datetime
    days_pending: int | None
    forwarded_to_brand: bool


class CouponView(PiiSafeModel):
    """Cupom criado pelo creator."""

    code: str
    brand_id: str
    discount_pct: int


class Link2YouView(PiiSafeModel):
    """Link 2YOU do creator."""

    slug: str
    active: bool


class WithdrawalAttemptView(PiiSafeModel):
    """Tentativa de saque registrada."""

    attempted_at: datetime
    amount: Decimal
    outcome: str


class IntegrityCheck(PiiSafeModel):
    """Prova de estado: compara o que o app mostrou com o que o backend gravou."""

    check_id: str
    description: str
    passed: bool
    kind: Literal["consistency", "readiness"]
    detail: str


class CreatorState(PiiSafeModel):
    """Saída de `get_creator_account_state`: estado real da conta, com PII mascarado."""

    creator_id: str
    display_name: str
    cpf_masked: str
    email_masked: str
    pix_key_masked: str
    bank_account: MaskedBankAccount | None
    financial_data_visible: bool
    available_balance: Decimal | None
    account_status: AccountStatus
    kyc_status: KycStatus
    app_version: str
    signup_completed_in_app: bool
    backend_profile_synced: bool
    affiliations: tuple[AffiliationView, ...]
    coupons: tuple[CouponView, ...]
    links_2you: tuple[Link2YouView, ...]
    samples_requested: int
    withdrawal_attempts: tuple[WithdrawalAttemptView, ...]
    integrity_checks: tuple[IntegrityCheck, ...]
    state_inconsistent: bool
    as_of: datetime


class AppRelease(PiiSafeModel):
    """Versão publicada do app, com a fonte do changelog."""

    version: str
    released_on: date
    changelog: tuple[str, ...]
    flows_touched: tuple[FlowArea, ...]
    source: str


class AppEvent(PiiSafeModel):
    """Evento técnico da conta. `inconsistent_state` marca falhas silenciosas."""

    event_id: str
    creator_id: str
    occurred_at: datetime
    app_version: str
    flow_area: FlowArea
    event_type: str
    http_status: int
    inconsistent_state: bool
    description: str


class ReleaseEventsReport(PiiSafeModel):
    """Saída de `get_app_release_and_events`."""

    creator_id: str
    app_version: str
    release: AppRelease
    release_risk_level: ReleaseRiskLevel
    events: tuple[AppEvent, ...]
    silent_inconsistencies: int
    inconsistent_state_detected: bool
    window_days: int
    as_of: datetime


class BrandSla(PiiSafeModel):
    """Saída de `get_brand_affiliation_sla`."""

    brand_id: str
    brand_name: str
    avg_approval_days: Decimal
    sla_target_days: int
    response_rate_pct: int
    pending_queue: int
    max_coupon_discount_pct: int
    status: SlaStatus
    measured_window_days: int
    as_of: datetime


class HelpGuide(PiiSafeModel):
    """Guia oficial da Central de Ajuda."""

    guide_id: str
    title: str
    url: str
    flow_area: FlowArea
    keywords: tuple[str, ...]


class PolicyRule(PiiSafeModel):
    """Regra vigente, com a fonte de onde foi tirada."""

    policy_id: str
    flow_area: FlowArea
    title: str
    statement: str
    source: str


class WithdrawalPolicy(PiiSafeModel):
    """Regras numéricas de saque."""

    minimum_amount: Decimal
    fee_amount: Decimal
    fee_exempt_from: Decimal
    release_days_card: int
    release_days_pix: int
    release_days_boleto: int
    guarantee_reserve_pct: Decimal
    payout_rules: tuple[str, ...]
    guide_url: str
    sources: tuple[str, ...]


class CouponPolicy(PiiSafeModel):
    """Regras de cupom para creators."""

    requires_approved_affiliation: bool
    max_discount_defined_by_brand: bool
    guide_url: str
    source: str


class SamplePolicy(PiiSafeModel):
    """Regras de amostras."""

    max_samples: int
    guide_url: str
    source: str


class PolicyDocument(PiiSafeModel):
    """Conteúdo do resource `youshop://policies/current`."""

    version: str
    effective_as_of: date
    withdrawal: WithdrawalPolicy
    coupon: CouponPolicy
    samples: SamplePolicy
    rules: tuple[PolicyRule, ...]
    guides: tuple[HelpGuide, ...]


class ClusterReport(PiiSafeModel):
    """Relato vago de outro creator, já mascarado."""

    report_id: str
    creator_id: str
    app_version: str
    reported_at: datetime
    excerpt: str
    stuck_signal: bool


class SilentCluster(PiiSafeModel):
    """Relatos parecidos no mesmo fluxo e na mesma versão do app."""

    flow_area: FlowArea
    app_version: str
    distinct_creators: int
    report_count: int
    meets_threshold: bool
    first_reported_at: datetime
    last_reported_at: datetime
    reports: tuple[ClusterReport, ...]


class PolicySearchResult(PiiSafeModel):
    """Saída de `search_policies_and_clusters`."""

    flow_area: FlowArea
    matched_terms: tuple[str, ...]
    rules: tuple[PolicyRule, ...]
    guides: tuple[HelpGuide, ...]
    clusters: tuple[SilentCluster, ...]
    cluster_threshold: int
    window_days: int
    as_of: datetime


class SymptomInterpretation(PiiSafeModel):
    """Leitura estruturada de um relato vago."""

    flow_area: FlowArea
    stuck_signal: bool
    urgency: Literal["normal", "high"]
    mentions_app_update: bool
    mentioned_days: int | None
    mentioned_amount: Decimal | None
    matched_terms: tuple[str, ...]


class CreatorReport(PiiSafeModel):
    """Relato que abriu o caso, já mascarado."""

    creator_id: str
    text: str
    received_at: datetime


class Evidence(PiiSafeModel):
    """Fato usado no diagnóstico e a tool que o devolveu."""

    source: str
    fact: str


class CaseFile(PiiSafeModel):
    """Tudo o que as tools e o resource devolveram sobre um caso."""

    report: CreatorReport
    interpretation: SymptomInterpretation
    state: CreatorState
    release_events: ReleaseEventsReport
    brand_slas: tuple[BrandSla, ...]
    policy_search: PolicySearchResult
    policies: PolicyDocument


class DoubleConfirmation(PiiSafeModel):
    """Resultado da regra anti-ruído que decide se o QA é acionado."""

    stuck_report: bool
    state_inconsistency: bool
    cluster_distinct_creators: int
    cluster_threshold: int
    explained_by_rule: bool
    explained_by_brand: bool
    qa_dossier_allowed: bool
    reasons: tuple[str, ...]


class QaDossier(PiiSafeModel):
    """Dossiê técnico reproduzível entregue ao QA."""

    dossier_id: str
    title: str
    priority: Literal["ALTA", "MEDIA"]
    creator_id: str
    app_version: str
    release_date: date
    release_changelog: tuple[str, ...]
    flow_area: FlowArea
    stuck_step: str
    inconsistent_state: tuple[str, ...]
    http_status_observed: tuple[int, ...]
    reproduction_steps: tuple[str, ...]
    correlated_reports: tuple[ClusterReport, ...]
    confirmation: DoubleConfirmation
    evidence: tuple[Evidence, ...]


class UxDebt(PiiSafeModel):
    """Registro de dívida de UX ou UI para Produto."""

    title: str
    recommendation: str
    needs_ai: bool
    affected_creators_signal: int
    evidence: tuple[Evidence, ...]


class BrandSignal(PiiSafeModel):
    """Alerta para Comercial e Relacionamento com a marca."""

    brand_id: str
    brand_name: str
    message: str
    avg_approval_days: Decimal
    sla_target_days: int
    pending_queue: int


class DiagnosisResult(PiiSafeModel):
    """Resultado final: exatamente um desfecho, resposta pronta e encaminhamentos."""

    case_id: str
    creator_id: str
    category: DiagnosisCategory
    support_priority: Literal["ALTA", "NORMAL"]
    headline: str
    agent_reply: str
    routes: tuple[RouteTarget, ...]
    qa_alert: bool
    confirmation: DoubleConfirmation
    qa_dossier: QaDossier | None
    ux_debt: UxDebt | None
    brand_signal: BrandSignal | None
    evidence: tuple[Evidence, ...]
    tools_used: tuple[str, ...]
