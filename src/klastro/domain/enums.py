"""Enumerações do domínio Klastro."""

from __future__ import annotations

from enum import StrEnum


class DiagnosisCategory(StrEnum):
    """Os três desfechos possíveis de um diagnóstico."""

    RULE_OR_UX_FRICTION = "RULE_OR_UX_FRICTION"
    EXTERNAL_BRAND_DEPENDENCY = "EXTERNAL_BRAND_DEPENDENCY"
    SILENT_REGRESSION_SUSPECT = "SILENT_REGRESSION_SUSPECT"


class UserRole(StrEnum):
    """Papéis internos autorizados a consultar o Klastro."""

    SUPPORT_AGENT = "support_agent"
    QA_ENGINEER = "qa_engineer"


class Permission(StrEnum):
    """Permissões verificadas pelo RBAC antes de cada leitura."""

    READ_ACCOUNT_STATE = "read_account_state"
    READ_FINANCIAL_DATA = "read_financial_data"
    READ_RELEASE_EVENTS = "read_release_events"
    READ_BRAND_SLA = "read_brand_sla"
    SEARCH_POLICIES = "search_policies"


class AccountStatus(StrEnum):
    """Status da conta do creator no backend."""

    ACTIVE = "ACTIVE"
    PENDING_SYNC_AFTER_SIGNUP = "PENDING_SYNC_AFTER_SIGNUP"
    PENDING_KYC = "PENDING_KYC"
    SUSPENDED = "SUSPENDED"


class KycStatus(StrEnum):
    """Situação da validação de identidade."""

    APPROVED = "APPROVED"
    PENDING = "PENDING"
    REJECTED = "REJECTED"


class AffiliationStatus(StrEnum):
    """Situação de um pedido de afiliação a uma marca."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReleaseRiskLevel(StrEnum):
    """Risco de uma versão do app para a conta consultada."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class SlaStatus(StrEnum):
    """Saúde do SLA de aprovação de uma marca parceira."""

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"


class RouteTarget(StrEnum):
    """Times que recebem o resultado de um diagnóstico."""

    SUPPORT = "SUPPORT"
    PRODUCT = "PRODUCT"
    COMMERCIAL = "COMMERCIAL"
    QA = "QA"


class FlowArea(StrEnum):
    """Fluxos do app em que um creator pode travar."""

    SIGNUP_AFFILIATION = "SIGNUP_AFFILIATION"
    COUPON = "COUPON"
    WITHDRAWAL = "WITHDRAWAL"
    LINK_2YOU = "LINK_2YOU"
    SAMPLES = "SAMPLES"
    CHECKOUT = "CHECKOUT"
    OTHER = "OTHER"

    @property
    def label(self) -> str:
        """Nome do fluxo em português, para respostas e telas."""
        return _FLOW_LABELS[self]


_FLOW_LABELS: dict[FlowArea, str] = {
    FlowArea.SIGNUP_AFFILIATION: "Cadastro e afiliação",
    FlowArea.COUPON: "Cupom",
    FlowArea.WITHDRAWAL: "Saque",
    FlowArea.LINK_2YOU: "Link 2YOU",
    FlowArea.SAMPLES: "Amostras",
    FlowArea.CHECKOUT: "Checkout e carrinho",
    FlowArea.OTHER: "Outro",
}
