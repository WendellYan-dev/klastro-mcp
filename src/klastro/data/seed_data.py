"""Base simulada do Klastro.

Pessoas, CPFs, e-mails, chaves Pix e contas são fictícios. São reais e verificados em 28/11/2026:
o changelog da versão 0.19.5 (Google Play), as regras de saque (Guia do app YouShop Creators e
resposta oficial no Reclame Aqui), o limite de amostras e os links da Central de Ajuda.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Final

from klastro.domain.enums import (
    AccountStatus,
    AffiliationStatus,
    DiagnosisCategory,
    FlowArea,
    KycStatus,
)
from klastro.domain.models import (
    AppEvent,
    AppRelease,
    CouponPolicy,
    HelpGuide,
    PolicyDocument,
    PolicyRule,
    SamplePolicy,
    WithdrawalPolicy,
)
from klastro.domain.records import (
    AffiliationRecord,
    BankAccountRecord,
    BrandRecord,
    CouponRecord,
    CreatorRecord,
    Link2YouRecord,
    SupportReportRecord,
    WithdrawalAttemptRecord,
)

BRT: Final = timezone(timedelta(hours=-3), "BRT")
REFERENCE_NOW: Final = datetime(2026, 11, 28, 12, 0, tzinfo=BRT)

URL_GUIDE_COUPON: Final = "https://ajuda.youshop.co/guides/awVUFCzY4Oyx4CRUKE06"
URL_GUIDE_COUPON_AFFILIATES: Final = "https://ajuda.youshop.co/guides/fd3cc8e3-b731-46a9-8be5-e41bfa6981a1"
URL_GUIDE_CREATORS_APP: Final = "https://ajuda.youshop.co/guides/IQ2WaPblIMMUqNhDSKdY"
URL_GUIDE_AFFILIATE_FIRST_STEPS: Final = "https://ajuda.youshop.co/guides/jZxX6NOHJygei3yw0bq4"
URL_GUIDE_SHOWCASE_AFFILIATION: Final = "https://ajuda.youshop.co/guides/309ea73c-9682-49f9-9b94-8f9eba38eae6"
URL_GUIDE_VALIDATE_ACCOUNT: Final = "https://ajuda.youshop.co/guides/iSLiPl8Mx8wLKVI46BzV"
URL_GUIDE_SAMPLES: Final = "https://ajuda.youshop.co/guides/1f8dc0a7-058c-40b5-a83a-e1da83c8af4a"
URL_GUIDE_2YOU: Final = "https://ajuda.youshop.co/guides/f3a08b1c-15a6-4fe4-b23d-35bbabafe6b6"
URL_RECLAME_AQUI_WITHDRAWAL: Final = (
    "https://www.reclameaqui.com.br/youshop-tecnologia-servicos-e-pagamentos/"
    "nao-consigo-sacar-r-1500-que-tenho-disponivel-na-plataforma_vgDDS2a3_3_PfXz-/"
)
URL_RECLAME_AQUI_SAMPLES: Final = (
    "https://www.reclameaqui.com.br/youshop-tecnologia-servicos-e-pagamentos/"
    "duvidas-sobre-amostra_T121FBjJjfImfLxF/"
)

SOURCE_PLAY_STORE: Final = "Google Play: YouShop App (org.youshop.mobile.app), atualizado em 17/11/2026"
SOURCE_CREATORS_GUIDE: Final = "Guia do app YouShop Creators, seção Vendas e Saques (Central de Ajuda)"
SOURCE_RA_WITHDRAWAL: Final = "Resposta oficial da YouShop no Reclame Aqui em 08/10/2026"
SOURCE_RA_SAMPLES: Final = "Resposta oficial da YouShop no Reclame Aqui em 06/10/2026"
SOURCE_COUPON_GUIDE: Final = "Guia Como criar cupom de desconto (Central de Ajuda)"
SOURCE_SHOWCASE_GUIDE: Final = "Guia Como se afiliar a uma marca da vitrine (Central de Ajuda)"
SOURCE_SIMULATED: Final = "Base simulada do Klastro"


@dataclass(frozen=True, slots=True)
class DemoScenario:
    """Cenário obrigatório do briefing, com o caso público que o inspirou."""

    number: int
    title: str
    creator_id: str
    report_text: str
    received_at: datetime
    expected_category: DiagnosisCategory
    expected_qa_alert: bool
    inspired_by: str


@dataclass(frozen=True, slots=True)
class SeedDataset:
    """Tudo o que o repositório em memória carrega."""

    creators: tuple[CreatorRecord, ...]
    brands: tuple[BrandRecord, ...]
    releases: tuple[AppRelease, ...]
    events: tuple[AppEvent, ...]
    reports: tuple[SupportReportRecord, ...]
    policies: PolicyDocument


def _at(day: int, hour: int, minute: int = 0, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=BRT)


def _bank(code: str, name: str, agency: str, account: str) -> BankAccountRecord:
    return BankAccountRecord(
        bank_code=code, bank_name=name, agency=agency, account_number=account, account_type="CORRENTE"
    )


def _blocked_withdrawal(day: int, hour: int, minute: int, amount: str) -> WithdrawalAttemptRecord:
    return WithdrawalAttemptRecord(
        attempted_at=_at(day, hour, minute), amount=Decimal(amount), outcome="BLOCKED_BELOW_MINIMUM"
    )


def build_brands() -> tuple[BrandRecord, ...]:
    """Marcas parceiras fictícias. A Marca X está com SLA degradado."""
    return (
        BrandRecord(
            brand_id="brand-aurora", brand_name="Aurora Cosméticos", avg_approval_days=Decimal("1.2"),
            sla_target_days=2, response_rate_pct=97, pending_queue=6, max_coupon_discount_pct=10,
            measured_window_days=30,
        ),
        BrandRecord(
            brand_id="brand-lumiere", brand_name="Lumière Cosméticos", avg_approval_days=Decimal("1.8"),
            sla_target_days=2, response_rate_pct=95, pending_queue=4, max_coupon_discount_pct=15,
            measured_window_days=30,
        ),
        BrandRecord(
            brand_id="brand-vitta", brand_name="Vitta Suplementos", avg_approval_days=Decimal("1.5"),
            sla_target_days=2, response_rate_pct=92, pending_queue=9, max_coupon_discount_pct=12,
            measured_window_days=30,
        ),
        BrandRecord(
            brand_id="brand-x", brand_name="Marca X", avg_approval_days=Decimal("6.0"),
            sla_target_days=2, response_rate_pct=38, pending_queue=112, max_coupon_discount_pct=10,
            measured_window_days=30,
        ),
    )


def build_releases() -> tuple[AppRelease, ...]:
    """A 0.19.5 é real (Google Play). A 0.19.4 existe só como grupo de controle."""
    return (
        AppRelease(
            version="0.19.5",
            released_on=date(2026, 11, 17),
            changelog=("Tela de abandono de carrinho", "Novo fluxo de cadastro", "Novo visual na tela de saque"),
            flows_touched=(FlowArea.CHECKOUT, FlowArea.SIGNUP_AFFILIATION, FlowArea.WITHDRAWAL),
            source=SOURCE_PLAY_STORE,
        ),
        AppRelease(
            version="0.19.4",
            released_on=date(2026, 10, 30),
            changelog=("Versão anterior, usada como grupo de controle",),
            flows_touched=(),
            source=SOURCE_SIMULATED,
        ),
    )


def _silent_signup_creator(
    creator_id: str, name: str, cpf: str, email: str, phone: str, pix_key: str, brand_id: str, requested: datetime
) -> CreatorRecord:
    return CreatorRecord(
        creator_id=creator_id, legal_name=name, cpf=cpf, email=email, phone=phone, pix_key=pix_key,
        bank_account=None, account_status=AccountStatus.PENDING_SYNC_AFTER_SIGNUP, kyc_status=KycStatus.PENDING,
        app_version="0.19.5", signup_completed_in_app=True, backend_profile_synced=False,
        available_balance=Decimal("0.00"),
        affiliations=(
            AffiliationRecord(
                brand_id=brand_id, status=AffiliationStatus.PENDING, requested_at=requested, forwarded_to_brand=False
            ),
        ),
        coupons=(), links_2you=(), samples_requested=0, withdrawal_attempts=(),
    )


def _healthy_creator(
    creator_id: str,
    name: str,
    cpf: str,
    email: str,
    *,
    app_version: str,
    balance: str,
    affiliations: tuple[AffiliationRecord, ...],
    bank: BankAccountRecord | None = None,
    pix_key: str | None = None,
    coupons: tuple[CouponRecord, ...] = (),
    links: tuple[Link2YouRecord, ...] = (),
    samples: int = 0,
    withdrawals: tuple[WithdrawalAttemptRecord, ...] = (),
) -> CreatorRecord:
    return CreatorRecord(
        creator_id=creator_id, legal_name=name, cpf=cpf, email=email, phone="+5548990001111",
        pix_key=pix_key or email, bank_account=bank, account_status=AccountStatus.ACTIVE,
        kyc_status=KycStatus.APPROVED, app_version=app_version, signup_completed_in_app=True,
        backend_profile_synced=True, available_balance=Decimal(balance), affiliations=affiliations,
        coupons=coupons, links_2you=links, samples_requested=samples, withdrawal_attempts=withdrawals,
    )


def _approved(brand_id: str, requested: datetime, decided: datetime) -> AffiliationRecord:
    return AffiliationRecord(
        brand_id=brand_id, status=AffiliationStatus.APPROVED, requested_at=requested, decided_at=decided,
        forwarded_to_brand=True,
    )


def _queued(brand_id: str, requested: datetime) -> AffiliationRecord:
    return AffiliationRecord(
        brand_id=brand_id, status=AffiliationStatus.PENDING, requested_at=requested, forwarded_to_brand=True
    )


def build_creators() -> tuple[CreatorRecord, ...]:
    """Creators fictícios: os 4 cenários, o cluster da 0.19.5 e casos de controle."""
    return (
        _silent_signup_creator(
            "crt-1001", "Ana Paula Ribeiro", "529.982.247-25", "ana.ribeiro@exemplo.com", "+5548991234567",
            "7d3f1c2a-9b4e-4f6a-8c1d-2e5b9a0f3c71", "brand-aurora", _at(21, 9, 15),
        ),
        _silent_signup_creator(
            "crt-1002", "Bruno Teixeira", "318.426.071-20", "bruno.teixeira@exemplo.com", "+5511987654321",
            "31842607120", "brand-vitta", _at(20, 9, 15),
        ),
        _silent_signup_creator(
            "crt-1003", "Carla Nogueira", "742.195.360-43", "carla.nogueira@exemplo.com", "+5531988776655",
            "carla.nogueira@exemplo.com", "brand-lumiere", _at(22, 9, 15),
        ),
        _silent_signup_creator(
            "crt-1004", "Joana Prado", "604.813.275-17", "joana.prado@exemplo.com", "+5541996543210",
            "+5541996543210", "brand-aurora", _at(23, 9, 15),
        ),
        _healthy_creator(
            "crt-2001", "Camila Duarte", "215.634.908-89", "camila.duarte@exemplo.com",
            app_version="0.19.5", balance="86.40", pix_key="+5521998765432",
            bank=_bank("341", "Itaú Unibanco", "1234", "56789-0"),
            affiliations=(_approved("brand-lumiere", _at(23, 14, 0), _at(24, 16, 30)),),
            links=(Link2YouRecord(slug="camiladuarte", active=True),), samples=1,
        ),
        _healthy_creator(
            "crt-3001", "Débora Lima", "863.270.514-80", "debora.lima@exemplo.com",
            app_version="0.19.5", balance="15.00", pix_key="3b9e2f41-6c7d-4a8b-9e0f-1a2b3c4d5e6f",
            bank=_bank("001", "Banco do Brasil", "3456", "12345-6"),
            affiliations=(_approved("brand-vitta", _at(2, 10, 0), _at(3, 9, 0)),),
            withdrawals=(
                _blocked_withdrawal(26, 10, 2, "15.00"),
                _blocked_withdrawal(26, 10, 5, "15.00"),
                _blocked_withdrawal(26, 10, 11, "15.00"),
            ),
        ),
        _healthy_creator(
            "crt-3002", "Felipe Rocha", "407.951.632-07", "felipe.rocha@exemplo.com",
            app_version="0.19.5", balance="12.00", bank=_bank("260", "Nu Pagamentos", "0001", "9876543-1"),
            affiliations=(_approved("brand-vitta", _at(5, 9, 0), _at(6, 10, 0)),),
            withdrawals=(_blocked_withdrawal(25, 15, 40, "12.00"),),
        ),
        _healthy_creator(
            "crt-3003", "Gabriela Souza", "158.364.729-55", "gabriela.souza@exemplo.com",
            app_version="0.19.5", balance="18.50", bank=_bank("077", "Banco Inter", "0001", "1122334-5"),
            affiliations=(_approved("brand-lumiere", _at(8, 9, 0), _at(9, 9, 0)),),
            withdrawals=(_blocked_withdrawal(26, 13, 0, "18.50"),),
        ),
        _healthy_creator(
            "crt-4001", "Eduardo Nunes", "936.042.815-98", "eduardo.nunes@exemplo.com",
            app_version="0.19.4", balance="240.00", bank=_bank("237", "Bradesco", "0456", "78901-2"),
            affiliations=(
                _approved("brand-aurora", _at(10, 9, 0), _at(11, 10, 0)),
                _queued("brand-x", _at(23, 10, 0)),
            ),
        ),
        _healthy_creator(
            "crt-5001", "Heitor Campos", "270.583.146-08", "heitor.campos@exemplo.com",
            app_version="0.19.4", balance="0.00", affiliations=(_queued("brand-aurora", _at(26, 14, 0)),),
        ),
        _healthy_creator(
            "crt-5002", "Isabela Freitas", "681.247.093-78", "isabela.freitas@exemplo.com",
            app_version="0.19.4", balance="32.00",
            affiliations=(_approved("brand-lumiere", _at(12, 9, 0), _at(13, 9, 0)),),
        ),
    )


def _event(
    event_id: str,
    creator_id: str,
    occurred_at: datetime,
    version: str,
    flow: FlowArea,
    event_type: str,
    http_status: int,
    description: str,
    *,
    inconsistent: bool = False,
) -> AppEvent:
    return AppEvent(
        event_id=event_id, creator_id=creator_id, occurred_at=occurred_at, app_version=version, flow_area=flow,
        event_type=event_type, http_status=http_status, inconsistent_state=inconsistent, description=description,
    )


def _silent_signup_events(prefix: str, creator_id: str, day: int, brand_name: str) -> tuple[AppEvent, ...]:
    flow = FlowArea.SIGNUP_AFFILIATION
    return (
        _event(f"{prefix}-1", creator_id, _at(day - 1, 18, 2), "0.19.5", FlowArea.OTHER, "APP_UPDATED", 200,
               "App atualizado para a versão 0.19.5."),
        _event(f"{prefix}-2", creator_id, _at(day, 9, 12), "0.19.5", flow, "SIGNUP_COMPLETED_IN_APP", 200,
               "O app exibiu o cadastro como concluído no novo fluxo."),
        _event(f"{prefix}-3", creator_id, _at(day, 9, 12), "0.19.5", flow, "SIGNUP_PROFILE_INCOMPLETE_SILENT_STATE",
               200, "O backend manteve o perfil em PENDING_SYNC_AFTER_SIGNUP e respondeu sem erro.",
               inconsistent=True),
        _event(f"{prefix}-4", creator_id, _at(day, 9, 15), "0.19.5", flow, "AFFILIATION_REQUESTED", 200,
               f"Pedido de afiliação à {brand_name} registrado no app."),
        _event(f"{prefix}-5", creator_id, _at(day, 9, 15), "0.19.5", flow, "AFFILIATION_NOT_IN_BRAND_QUEUE", 200,
               "O pedido não entrou na fila da marca porque o perfil não sincronizou.", inconsistent=True),
    )


def build_events() -> tuple[AppEvent, ...]:
    """Eventos técnicos. Os inconsistentes respondem HTTP 200: nenhum monitor de erro dispara."""
    withdrawal = FlowArea.WITHDRAWAL
    affiliation = FlowArea.SIGNUP_AFFILIATION
    blocked = "WITHDRAWAL_BLOCKED_BELOW_MINIMUM"
    return (
        *_silent_signup_events("evt-1001", "crt-1001", 21, "Aurora Cosméticos"),
        *_silent_signup_events("evt-1002", "crt-1002", 20, "Vitta Suplementos"),
        *_silent_signup_events("evt-1003", "crt-1003", 22, "Lumière Cosméticos"),
        *_silent_signup_events("evt-1004", "crt-1004", 23, "Aurora Cosméticos"),
        _event("evt-2001-1", "crt-2001", _at(24, 16, 30), "0.19.5", affiliation, "AFFILIATION_APPROVED", 200,
               "Lumière Cosméticos aprovou a afiliação."),
        _event("evt-2001-2", "crt-2001", _at(24, 17, 0), "0.19.5", FlowArea.LINK_2YOU, "LINK_2YOU_CREATED", 200,
               "Link 2YOU criado."),
        _event("evt-3001-1", "crt-3001", _at(26, 10, 2), "0.19.5", withdrawal, blocked, 422,
               "Saque de R$ 15,00 recusado pela regra de valor mínimo de R$ 20,00."),
        _event("evt-3001-2", "crt-3001", _at(26, 10, 5), "0.19.5", withdrawal, blocked, 422,
               "Saque de R$ 15,00 recusado pela regra de valor mínimo de R$ 20,00."),
        _event("evt-3001-3", "crt-3001", _at(26, 10, 11), "0.19.5", withdrawal, blocked, 422,
               "Saque de R$ 15,00 recusado pela regra de valor mínimo de R$ 20,00."),
        _event("evt-3002-1", "crt-3002", _at(25, 15, 40), "0.19.5", withdrawal, blocked, 422,
               "Saque de R$ 12,00 recusado pela regra de valor mínimo de R$ 20,00."),
        _event("evt-3003-1", "crt-3003", _at(26, 13, 0), "0.19.5", withdrawal, blocked, 422,
               "Saque de R$ 18,50 recusado pela regra de valor mínimo de R$ 20,00."),
        _event("evt-4001-1", "crt-4001", _at(23, 10, 0), "0.19.4", affiliation, "AFFILIATION_REQUESTED", 200,
               "Pedido de afiliação à Marca X registrado no app."),
        _event("evt-4001-2", "crt-4001", _at(23, 10, 0), "0.19.4", affiliation, "AFFILIATION_IN_BRAND_QUEUE", 200,
               "Pedido entregue à fila da Marca X."),
        _event("evt-5001-1", "crt-5001", _at(26, 14, 0), "0.19.4", affiliation, "AFFILIATION_IN_BRAND_QUEUE", 200,
               "Pedido entregue à fila da Aurora Cosméticos."),
    )


def _report(report_id: str, creator_id: str, version: str, reported_at: datetime, text: str) -> SupportReportRecord:
    return SupportReportRecord(
        report_id=report_id, creator_id=creator_id, app_version=version, reported_at=reported_at, text=text
    )


def build_support_reports() -> tuple[SupportReportRecord, ...]:
    """Relatos vagos recebidos pelo Atendimento, alguns com PII digitada pelo próprio creator."""
    return (
        _report("rpt-001", "crt-1002", "0.19.5", _at(25, 14, 30),
                "tá travado faz uma semana, atualizei o app e meu cadastro não anda"),
        _report("rpt-002", "crt-1003", "0.19.5", _at(26, 19, 45),
                "depois da atualização meu pedido de afiliação sumiu, não aparece nada pra mim"),
        _report("rpt-003", "crt-1004", "0.19.5", _at(27, 11, 20),
                "fiz o cadastro no app novo e nenhuma marca me respondeu ainda. "
                "meu email é joana.prado@exemplo.com e meu cpf 604.813.275-17"),
        _report("rpt-004", "crt-1002", "0.19.5", _at(27, 8, 10), "meu cadastro continua travado, alguém me ajuda?"),
        _report("rpt-005", "crt-1001", "0.19.5", _at(28, 10, 5),
                "Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno"),
        _report("rpt-006", "crt-2001", "0.19.5", _at(28, 8, 40),
                "Comecei agora, meus clientes estão pedindo cupom e não sei criar, preciso urgente"),
        _report("rpt-007", "crt-3002", "0.19.5", _at(25, 16, 0),
                "o botão de saque não deixa eu tirar meu dinheiro, tenho R$ 12"),
        _report("rpt-008", "crt-3003", "0.19.5", _at(26, 13, 10),
                "não entendi a taxa nem o valor mínimo pra sacar na tela nova"),
        _report("rpt-009", "crt-3001", "0.19.5", _at(27, 9, 0),
                "Tentei sacar meus R$ 15 várias vezes e não consigo, estou confusa"),
        _report("rpt-010", "crt-4001", "0.19.4", _at(28, 9, 30),
                "Pedi afiliação na marca X faz 5 dias e continua pendente"),
        _report("rpt-011", "crt-5001", "0.19.4", _at(27, 15, 20),
                "minha afiliação tá travada há dias, não sei o que fazer"),
        _report("rpt-012", "crt-5002", "0.19.4", _at(22, 10, 0), "não sei onde fica meu link 2you"),
        _report("rpt-013", "crt-5001", "0.19.4", _at(5, 9, 0), "meu cadastro travou logo no começo"),
    )


def _guides() -> tuple[HelpGuide, ...]:
    affiliation = FlowArea.SIGNUP_AFFILIATION
    return (
        HelpGuide(guide_id="guia-cupom", title="Como criar cupom de desconto", url=URL_GUIDE_COUPON,
                  flow_area=FlowArea.COUPON, keywords=("cupom", "desconto", "cupons", "criar")),
        HelpGuide(guide_id="guia-cupom-afiliados", title="Cupom de Afiliados", url=URL_GUIDE_COUPON_AFFILIATES,
                  flow_area=FlowArea.COUPON, keywords=("cupom", "afiliados", "desconto")),
        HelpGuide(guide_id="guia-app-creators", title="Guia do app YouShop Creators (Vendas e Saques)",
                  url=URL_GUIDE_CREATORS_APP, flow_area=FlowArea.WITHDRAWAL,
                  keywords=("saque", "sacar", "saldo", "taxa", "minimo", "dinheiro")),
        HelpGuide(guide_id="guia-afiliacao-vitrine", title="Como se afiliar a uma marca da vitrine",
                  url=URL_GUIDE_SHOWCASE_AFFILIATION, flow_area=affiliation,
                  keywords=("afiliacao", "afiliei", "marca", "vitrine", "pendente", "aprovacao")),
        HelpGuide(guide_id="guia-primeiros-passos", title="Primeiros passos para se afiliar a um produto",
                  url=URL_GUIDE_AFFILIATE_FIRST_STEPS, flow_area=affiliation,
                  keywords=("afiliar", "afiliacao", "produto", "comecei")),
        HelpGuide(guide_id="guia-validar-conta", title="Como validar sua conta na YouShop",
                  url=URL_GUIDE_VALIDATE_ACCOUNT, flow_area=affiliation,
                  keywords=("cadastro", "conta", "validar", "atualizei")),
        HelpGuide(guide_id="guia-amostras", title="Como solicitar e acompanhar uma amostra", url=URL_GUIDE_SAMPLES,
                  flow_area=FlowArea.SAMPLES, keywords=("amostra", "amostras")),
        HelpGuide(guide_id="guia-link-2you", title="Como criar meu link 2YOU", url=URL_GUIDE_2YOU,
                  flow_area=FlowArea.LINK_2YOU, keywords=("2you", "link", "bio")),
    )


def _rules() -> tuple[PolicyRule, ...]:
    withdrawal = FlowArea.WITHDRAWAL
    return (
        PolicyRule(policy_id="saque-minimo", flow_area=withdrawal, title="Valor mínimo de saque",
                   statement="O valor mínimo para saque é R$ 20,00.", source=SOURCE_CREATORS_GUIDE),
        PolicyRule(policy_id="saque-taxa", flow_area=withdrawal, title="Taxa de saque",
                   statement="Saques abaixo de R$ 10.000,00 pagam taxa de R$ 3,67; a partir desse valor, "
                             "o saque é gratuito.",
                   source=SOURCE_CREATORS_GUIDE),
        PolicyRule(policy_id="saque-liberacao", flow_area=withdrawal, title="Liberação das vendas",
                   statement="Vendas no cartão ficam disponíveis em D+30; no Pix ou boleto, em D+2.",
                   source=SOURCE_RA_WITHDRAWAL),
        PolicyRule(policy_id="saque-pagamento", flow_area=withdrawal, title="Prazo de pagamento do saque",
                   statement="Saque pedido até 12h é pago em até 1 dia útil; depois das 12h, no próximo dia útil. "
                             "A compensação leva até 3 dias úteis.",
                   source=SOURCE_CREATORS_GUIDE),
        PolicyRule(policy_id="reserva-garantia", flow_area=withdrawal, title="Reserva de garantia",
                   statement="A YouShop retém 1% do valor das vendas como reserva de garantia contra fraudes.",
                   source=SOURCE_CREATORS_GUIDE),
        PolicyRule(policy_id="cupom-limite", flow_area=FlowArea.COUPON, title="Limite de desconto",
                   statement="O desconto do cupom não pode passar do limite máximo definido pela marca.",
                   source=SOURCE_COUPON_GUIDE),
        PolicyRule(policy_id="cupom-aprovacao", flow_area=FlowArea.COUPON, title="Cupom exige aprovação",
                   statement="Só é possível criar cupom para marcas que já aprovaram a afiliação.",
                   source=SOURCE_COUPON_GUIDE),
        PolicyRule(policy_id="afiliacao-aprovacao", flow_area=FlowArea.SIGNUP_AFFILIATION,
                   title="Quem aprova a afiliação",
                   statement="O pedido fica pendente até o produtor da marca aprovar ou rejeitar. "
                             "O status aparece em Afiliações.",
                   source=SOURCE_SHOWCASE_GUIDE),
        PolicyRule(policy_id="amostras-limite", flow_area=FlowArea.SAMPLES, title="Limite de amostras",
                   statement="Cada creator pode pedir até 5 amostras; o prazo de entrega varia por região.",
                   source=SOURCE_RA_SAMPLES),
    )


def build_policy_document() -> PolicyDocument:
    """Políticas vigentes, com a fonte de cada valor."""
    return PolicyDocument(
        version="2026-11-28",
        effective_as_of=date(2026, 11, 28),
        withdrawal=WithdrawalPolicy(
            minimum_amount=Decimal("20.00"),
            fee_amount=Decimal("3.67"),
            fee_exempt_from=Decimal("10000.00"),
            release_days_card=30,
            release_days_pix=2,
            release_days_boleto=2,
            guarantee_reserve_pct=Decimal("1"),
            payout_rules=(
                "Saque pedido até 12h: pagamento em até 1 dia útil.",
                "Saque pedido depois das 12h: pagamento no próximo dia útil.",
                "Compensação em até 3 dias úteis.",
            ),
            guide_url=URL_GUIDE_CREATORS_APP,
            sources=(URL_GUIDE_CREATORS_APP, URL_RECLAME_AQUI_WITHDRAWAL),
        ),
        coupon=CouponPolicy(
            requires_approved_affiliation=True,
            max_discount_defined_by_brand=True,
            guide_url=URL_GUIDE_COUPON,
            source=SOURCE_COUPON_GUIDE,
        ),
        samples=SamplePolicy(max_samples=5, guide_url=URL_GUIDE_SAMPLES, source=URL_RECLAME_AQUI_SAMPLES),
        rules=_rules(),
        guides=_guides(),
    )


SCENARIOS: Final[tuple[DemoScenario, ...]] = (
    DemoScenario(
        number=1,
        title="Bug silencioso pós-release",
        creator_id="crt-1001",
        report_text="Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno",
        received_at=_at(28, 10, 5),
        expected_category=DiagnosisCategory.SILENT_REGRESSION_SUSPECT,
        expected_qa_alert=True,
        inspired_by="Reclame Aqui, 06/11/2026: afiliação sem retorno por 7 dias; "
                    "a YouShop confirmou instabilidade na criação do cadastro.",
    ),
    DemoScenario(
        number=2,
        title="Venda em risco: cupom urgente",
        creator_id="crt-2001",
        report_text="Comecei agora, meus clientes estão pedindo cupom e não sei criar, preciso urgente",
        received_at=_at(28, 8, 40),
        expected_category=DiagnosisCategory.RULE_OR_UX_FRICTION,
        expected_qa_alert=False,
        inspired_by="Reclame Aqui, 14/10/2026: creator nova, clientes pedindo cupom e atendimento sem retorno.",
    ),
    DemoScenario(
        number=3,
        title="Saque de R$ 15 abaixo do mínimo",
        creator_id="crt-3001",
        report_text="Tentei sacar meus R$ 15 várias vezes e não consigo, estou confusa",
        received_at=_at(27, 9, 0),
        expected_category=DiagnosisCategory.RULE_OR_UX_FRICTION,
        expected_qa_alert=False,
        inspired_by="Reclame Aqui, 07/10/2026: só no canal público a creator soube do mínimo de R$ 20,00.",
    ),
    DemoScenario(
        number=4,
        title="Marca parceira lenta na aprovação",
        creator_id="crt-4001",
        report_text="Pedi afiliação na marca X faz 5 dias e continua pendente",
        received_at=_at(28, 9, 30),
        expected_category=DiagnosisCategory.EXTERNAL_BRAND_DEPENDENCY,
        expected_qa_alert=False,
        inspired_by="Reclame Aqui, 29/10 e 05/11/2026: atrito com marca parceira depois da aprovação e na vitrine.",
    ),
)


def load_seed_dataset() -> SeedDataset:
    """Monta a base completa."""
    return SeedDataset(
        creators=build_creators(),
        brands=build_brands(),
        releases=build_releases(),
        events=build_events(),
        reports=build_support_reports(),
        policies=build_policy_document(),
    )
