"""Os 4 cenários do briefing, a regra anti-ruído do QA e a garantia de 0 dado inventado."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from klastro.data.seed_data import REFERENCE_NOW, SCENARIOS, DemoScenario, SeedDataset, load_seed_dataset
from klastro.domain.clock import FixedClock
from klastro.domain.enums import DiagnosisCategory, FlowArea, RouteTarget
from klastro.domain.models import CaseFile, DiagnosisResult
from klastro.domain.records import SupportReportRecord
from klastro.repositories.mock_repository import InMemoryKlastroRepository
from klastro.security.audit import AuditLogger, InMemoryAuditSink
from klastro.security.masking import find_pii
from klastro.services.case_assembler import CaseAssembler, LocalToolGateway
from klastro.services.diagnosis_service import DiagnosisService, QaGate
from klastro.services.formatting import format_brl, format_date
from klastro.services.query_service import KlastroQueryService
from klastro.services.symptom_interpreter import LexicalSymptomInterpreter

Diagnose = Callable[[DemoScenario], tuple[CaseFile, DiagnosisResult]]

MONEY = re.compile(r"R\$ \d{1,3}(?:\.\d{3})*,\d{2}")
DATE = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")
URL = re.compile(r"https://[^\s,]+")
PERCENT_OR_TERM = re.compile(r"(\d+)%|D\+(\d+)")


def scenario(number: int) -> DemoScenario:
    """Cenário do briefing pelo número."""
    return next(item for item in SCENARIOS if item.number == number)


def _walk(node: object) -> Iterator[object]:
    if isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)
    else:
        yield node


def tool_facts(case: CaseFile) -> tuple[set[str], set[str], set[str], set[int]]:
    """Valores, datas, URLs e números que vieram das tools (o único material permitido nas respostas)."""
    leaves = list(_walk(json.loads(case.model_dump_json())))
    texts = [leaf for leaf in leaves if isinstance(leaf, str)]
    money = {format_brl(Decimal(text)) for text in texts if re.fullmatch(r"\d+\.\d{2}", text)}
    dates = {format_date(datetime_from(text)) for text in texts if re.match(r"\d{4}-\d{2}-\d{2}", text)}
    urls = {text for text in texts if text.startswith("https://")}
    numbers = {leaf for leaf in leaves if isinstance(leaf, int) and not isinstance(leaf, bool)}
    return money, dates, urls, numbers


def datetime_from(text: str) -> date | datetime:
    """Converte a data ISO das tools no mesmo tipo usado pelas respostas."""
    return datetime.fromisoformat(text) if "T" in text else date.fromisoformat(text)


def build_case_with(dataset: SeedDataset, creator_id: str, report_text: str) -> CaseFile:
    """Monta o caso pelas tools sobre uma base alterada pelo teste."""
    interpreter = LexicalSymptomInterpreter()
    service = KlastroQueryService(
        InMemoryKlastroRepository(dataset), AuditLogger([InMemoryAuditSink()]), FixedClock(REFERENCE_NOW), interpreter
    )
    assembler = CaseAssembler(LocalToolGateway(service), interpreter)
    return asyncio.run(assembler.assemble(creator_id=creator_id, report_text=report_text, received_at=REFERENCE_NOW))


def with_extra_reports(*reports: tuple[str, str, int, str]) -> SeedDataset:
    """Base do seed com relatos extras na v0.19.4: (id, creator, dias atrás, texto)."""
    dataset = load_seed_dataset()
    extra = tuple(
        SupportReportRecord(report_id=report_id, creator_id=creator_id, app_version="0.19.4",
                            reported_at=REFERENCE_NOW - timedelta(days=days_ago), text=text)
        for report_id, creator_id, days_ago, text in reports
    )
    return dataclasses.replace(dataset, reports=dataset.reports + extra)


@pytest.mark.parametrize("item", SCENARIOS, ids=lambda item: f"cenario_{item.number}")
def test_each_scenario_lands_on_its_expected_outcome(diagnose_scenario: Diagnose, item: DemoScenario) -> None:
    _, result = diagnose_scenario(item)
    assert result.category is item.expected_category
    assert result.qa_alert is item.expected_qa_alert
    assert (result.qa_dossier is not None) is item.expected_qa_alert
    assert result.confirmation.qa_dossier_allowed is item.expected_qa_alert
    assert RouteTarget.SUPPORT in result.routes


@pytest.mark.parametrize("item", SCENARIOS, ids=lambda item: f"cenario_{item.number}")
def test_replies_only_use_facts_returned_by_the_tools(diagnose_scenario: Diagnose, item: DemoScenario) -> None:
    case, result = diagnose_scenario(item)
    money, dates, urls, numbers = tool_facts(case)
    text = f"{result.headline} {result.agent_reply}"
    assert set(MONEY.findall(text)) <= money
    assert set(DATE.findall(text)) <= dates
    assert {url.rstrip(".") for url in URL.findall(text)} <= urls
    assert {int(a or b) for a, b in PERCENT_OR_TERM.findall(text)} <= numbers
    assert result.evidence, "todo desfecho precisa de evidência"
    assert {evidence.source for evidence in result.evidence} <= set(result.tools_used)


@pytest.mark.parametrize("item", SCENARIOS, ids=lambda item: f"cenario_{item.number}")
def test_results_and_case_files_carry_no_pii(diagnose_scenario: Diagnose, item: DemoScenario) -> None:
    case, result = diagnose_scenario(item)
    assert find_pii(json.loads(case.model_dump_json())) == ()
    assert find_pii(json.loads(result.model_dump_json())) == ()


def test_scenario_1_opens_a_reproducible_qa_dossier(diagnose_scenario: Diagnose) -> None:
    _, result = diagnose_scenario(scenario(1))
    dossier = result.qa_dossier
    assert dossier is not None
    assert result.routes == (RouteTarget.SUPPORT, RouteTarget.QA)
    assert (dossier.app_version, dossier.release_date.isoformat(), dossier.priority) == ("0.19.5", "2026-11-17", "ALTA")
    assert "Novo fluxo de cadastro" in dossier.release_changelog
    assert dossier.flow_area is FlowArea.SIGNUP_AFFILIATION
    assert dossier.http_status_observed == (200,)
    assert any(item.startswith("SIGNUP_PROFILE_INCOMPLETE_SILENT_STATE · HTTP 200") for item in dossier.inconsistent_state)
    assert "PENDING_SYNC_AFTER_SIGNUP" in dossier.stuck_step
    assert dossier.reproduction_steps[0] == "Atualizar o app para a versão 0.19.5."
    assert {report.creator_id for report in dossier.correlated_reports} == {"crt-1002", "crt-1003", "crt-1004"}
    assert dossier.confirmation.state_inconsistency is True
    assert dossier.confirmation.cluster_distinct_creators == 4
    assert "j***@e***.com" in json.dumps([r.excerpt for r in dossier.correlated_reports], ensure_ascii=False)
    assert "Você não fez nada de errado" in result.agent_reply and dossier.dossier_id in result.agent_reply


def test_scenario_2_answers_the_urgent_coupon_question(diagnose_scenario: Diagnose) -> None:
    case, result = diagnose_scenario(scenario(2))
    assert result.routes == (RouteTarget.SUPPORT, RouteTarget.PRODUCT)
    assert result.support_priority == "ALTA"
    assert case.interpretation.stuck_signal is False
    assert "até 15% de desconto" in result.agent_reply
    assert "ajuda.youshop.co/guides/awVUFCzY4Oyx4CRUKE06" in result.agent_reply
    assert result.ux_debt is not None and result.ux_debt.needs_ai is False
    assert result.brand_signal is None and result.qa_dossier is None


def test_scenario_3_explains_the_withdrawal_rule_and_logs_ui_debt(diagnose_scenario: Diagnose) -> None:
    _, result = diagnose_scenario(scenario(3))
    for fact in ("R$ 15,00", "R$ 20,00", "R$ 3,67", "R$ 10.000,00", "D+30", "D+2"):
        assert fact in result.agent_reply
    assert result.ux_debt is not None
    assert result.ux_debt.needs_ai is False
    assert "não precisa de IA" in result.ux_debt.recommendation
    assert result.ux_debt.affected_creators_signal == 3
    assert result.confirmation.cluster_distinct_creators >= result.confirmation.cluster_threshold
    assert result.confirmation.explained_by_rule is True
    assert result.qa_alert is False


def test_scenario_4_points_to_the_slow_brand_and_commercial(diagnose_scenario: Diagnose) -> None:
    _, result = diagnose_scenario(scenario(4))
    assert result.routes == (RouteTarget.SUPPORT, RouteTarget.COMMERCIAL)
    assert result.brand_signal is not None
    assert (result.brand_signal.brand_id, result.brand_signal.avg_approval_days) == ("brand-x", Decimal("6.0"))
    assert "6,0 dias" in result.agent_reply and "23/11/2026" in result.agent_reply
    assert "está tudo certo com o seu cadastro" in result.agent_reply
    assert result.confirmation.explained_by_brand is True and result.qa_alert is False


GATE_TABLE = [
    pytest.param(True, True, 0, False, False, True, id="travamento_e_inconsistencia"),
    pytest.param(True, False, 3, False, False, True, id="travamento_e_cluster_no_limiar"),
    pytest.param(True, False, 2, False, False, False, id="cluster_abaixo_do_limiar"),
    pytest.param(False, True, 5, False, False, False, id="duvida_sem_travamento"),
    pytest.param(True, False, 3, True, False, False, id="cluster_explicado_por_regra"),
    pytest.param(True, False, 9, False, True, False, id="cluster_explicado_por_marca"),
    pytest.param(False, False, 0, False, False, False, id="nenhum_sinal"),
]


@pytest.mark.parametrize(("stuck", "inconsistent", "cluster", "by_rule", "by_brand", "allowed"), GATE_TABLE)
def test_qa_gate_requires_double_confirmation(
    stuck: bool, inconsistent: bool, cluster: int, by_rule: bool, by_brand: bool, allowed: bool
) -> None:
    decision = QaGate().evaluate(
        stuck_report=stuck, state_inconsistent=inconsistent, cluster_size=cluster, threshold=3,
        explained_by_rule=by_rule, explained_by_brand=by_brand, app_version="0.19.5",
    )
    assert decision.qa_dossier_allowed is allowed
    assert decision.reasons


@pytest.mark.parametrize(("cluster", "allowed"), [(4, False), (5, True)])
def test_qa_gate_respects_the_configured_threshold(cluster: int, allowed: bool) -> None:
    decision = QaGate().evaluate(
        stuck_report=True, state_inconsistent=False, cluster_size=cluster, threshold=5,
        explained_by_rule=False, explained_by_brand=False, app_version="0.19.4",
    )
    assert decision.qa_dossier_allowed is allowed


def test_blocked_gate_explains_why_in_plain_language() -> None:
    decision = QaGate().evaluate(
        stuck_report=True, state_inconsistent=False, cluster_size=2, threshold=3,
        explained_by_rule=False, explained_by_brand=False, app_version="0.19.4",
    )
    assert "Cluster abaixo do limiar (2 de 3 creators distintos)." in decision.reasons


def test_stuck_report_below_threshold_stays_with_support() -> None:
    case = build_case_with(load_seed_dataset(), "crt-5001", "Minha afiliação na Aurora está travada há 2 dias")
    result = DiagnosisService().diagnose(case)
    assert result.category is DiagnosisCategory.RULE_OR_UX_FRICTION
    assert result.routes == (RouteTarget.SUPPORT,)
    assert result.qa_alert is False
    assert result.confirmation.cluster_distinct_creators == 2


def test_third_distinct_creator_on_the_same_version_opens_qa() -> None:
    dataset = with_extra_reports(("rpt-900", "crt-5002", 1, "pedi afiliação e travou, ninguém responde"))
    case = build_case_with(dataset, "crt-5001", "Minha afiliação na Aurora está travada há 2 dias")
    result = DiagnosisService().diagnose(case)
    assert result.category is DiagnosisCategory.SILENT_REGRESSION_SUSPECT
    assert result.qa_dossier is not None
    assert result.confirmation.state_inconsistency is False
    assert result.confirmation.cluster_distinct_creators == 3
    assert "encontrei uma falha do nosso lado" not in result.agent_reply
    assert "3 creators distintos com o mesmo sintoma" in result.headline


def test_repeated_reports_from_one_creator_do_not_inflate_the_cluster() -> None:
    dataset = with_extra_reports(
        ("rpt-901", "crt-5001", 1, "minha afiliação continua travada"),
        ("rpt-902", "crt-5001", 1, "travou de novo a afiliação"),
        ("rpt-903", "crt-5001", 0, "afiliação travada, alguém?"),
    )
    case = build_case_with(dataset, "crt-5001", "Minha afiliação na Aurora está travada há 2 dias")
    result = DiagnosisService().diagnose(case)
    assert result.confirmation.cluster_distinct_creators == 2
    assert result.qa_alert is False


def test_reports_outside_the_window_do_not_count() -> None:
    dataset = with_extra_reports(("rpt-904", "crt-5002", 20, "pedi afiliação e travou, ninguém responde"))
    case = build_case_with(dataset, "crt-5001", "Minha afiliação na Aurora está travada há 2 dias")
    result = DiagnosisService().diagnose(case)
    assert result.confirmation.cluster_distinct_creators == 2
    assert result.qa_alert is False


def test_question_from_an_inconsistent_account_asks_before_alerting_qa(build_case: Callable[[str, str], CaseFile]) -> None:
    case = build_case("crt-1002", "como faço para criar um cupom?")
    result = DiagnosisService().diagnose(case)
    assert case.interpretation.stuck_signal is False
    assert result.qa_alert is False
    assert "confirmar com o creator antes de acionar QA" in result.headline
    assert "não encontrei erro" not in result.agent_reply


def test_case_and_dossier_ids_are_sequential(build_case: Callable[[str, str], CaseFile]) -> None:
    service = DiagnosisService()
    results = [service.diagnose(build_case(item.creator_id, item.report_text)) for item in SCENARIOS]
    assert [result.case_id for result in results] == ["KLS-0001", "KLS-0002", "KLS-0003", "KLS-0004"]
    assert [result.qa_dossier.dossier_id for result in results if result.qa_dossier] == ["QA-0001"]


@pytest.mark.parametrize(
    ("text", "flow", "stuck", "urgency"),
    [
        ("Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno",
         FlowArea.SIGNUP_AFFILIATION, True, "normal"),
        ("Comecei agora, meus clientes estão pedindo cupom e não sei criar, preciso urgente",
         FlowArea.COUPON, False, "high"),
        ("Tentei sacar meus R$ 15 várias vezes e não consigo, estou confusa", FlowArea.WITHDRAWAL, True, "normal"),
        ("Pedi afiliação na marca X faz 5 dias e continua pendente", FlowArea.SIGNUP_AFFILIATION, True, "normal"),
        ("não sei onde fica meu link 2you", FlowArea.LINK_2YOU, False, "normal"),
        ("quantas amostras posso pedir?", FlowArea.SAMPLES, False, "normal"),
    ],
)
def test_interpreter_reads_vague_reports(text: str, flow: FlowArea, stuck: bool, urgency: str) -> None:
    reading = LexicalSymptomInterpreter().interpret(text)
    assert (reading.flow_area, reading.stuck_signal, reading.urgency) == (flow, stuck, urgency)


def test_interpreter_extracts_days_amount_and_app_update() -> None:
    interpreter = LexicalSymptomInterpreter()
    first = interpreter.interpret("Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno")
    vague = interpreter.interpret("tá travado faz uma semana, atualizei o app e meu cadastro não anda")
    money = interpreter.interpret("Tentei sacar meus R$ 15 várias vezes e não consigo")
    assert (first.mentioned_days, first.mentions_app_update) == (7, True)
    assert (vague.mentioned_days, vague.stuck_signal) == (7, True)
    assert money.mentioned_amount == Decimal("15")
