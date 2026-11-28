"""Registros internos da base. Contêm PII em claro e nunca saem do repositório sem mascaramento."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from klastro.domain.enums import AccountStatus, AffiliationStatus, KycStatus


class InternalRecord(BaseModel):
    """Base imutável e estrita dos registros internos."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")


class BankAccountRecord(InternalRecord):
    """Conta bancária cadastrada para saque."""

    bank_code: str
    bank_name: str
    agency: str
    account_number: str
    account_type: Literal["CORRENTE", "PAGAMENTO", "POUPANCA"]


class AffiliationRecord(InternalRecord):
    """Pedido de afiliação do creator a uma marca."""

    brand_id: str
    status: AffiliationStatus
    requested_at: datetime
    decided_at: datetime | None = None
    forwarded_to_brand: bool


class CouponRecord(InternalRecord):
    """Cupom criado pelo creator para uma marca."""

    code: str
    brand_id: str
    discount_pct: int


class Link2YouRecord(InternalRecord):
    """Link na bio 2YOU do creator."""

    slug: str
    active: bool


class WithdrawalAttemptRecord(InternalRecord):
    """Tentativa de saque e o resultado aplicado pelo backend."""

    attempted_at: datetime
    amount: Decimal
    outcome: Literal["BLOCKED_BELOW_MINIMUM", "PAID", "FAILED"]


class CreatorRecord(InternalRecord):
    """Conta completa do creator, com dados pessoais em claro."""

    creator_id: str
    legal_name: str
    cpf: str
    email: str
    phone: str
    pix_key: str
    bank_account: BankAccountRecord | None
    account_status: AccountStatus
    kyc_status: KycStatus
    app_version: str
    signup_completed_in_app: bool
    backend_profile_synced: bool
    available_balance: Decimal
    affiliations: tuple[AffiliationRecord, ...]
    coupons: tuple[CouponRecord, ...]
    links_2you: tuple[Link2YouRecord, ...]
    samples_requested: int
    withdrawal_attempts: tuple[WithdrawalAttemptRecord, ...]


class BrandRecord(InternalRecord):
    """Métricas brutas de uma marca parceira."""

    brand_id: str
    brand_name: str
    avg_approval_days: Decimal
    sla_target_days: int
    response_rate_pct: int
    pending_queue: int
    max_coupon_discount_pct: int
    measured_window_days: int


class SupportReportRecord(InternalRecord):
    """Relato recebido pelo Atendimento. O texto pode conter PII digitada pelo creator."""

    report_id: str
    creator_id: str
    app_version: str
    reported_at: datetime
    text: str
