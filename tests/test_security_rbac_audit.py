"""RBAC por papel e auditoria em JSON de toda invocação, inclusive as negadas e as que falharam."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest

from klastro.domain.enums import FlowArea, Permission, UserRole
from klastro.domain.errors import AccessDeniedError, InvalidQueryError, NotFoundError, PiiLeakError
from klastro.domain.tool_names import (
    POLICY_RESOURCE_URI,
    TOOL_ACCOUNT_STATE,
    TOOL_BRAND_SLA,
    TOOL_POLICY_SEARCH,
    TOOL_RELEASE_EVENTS,
)
from klastro.security.audit import (
    AuditLogger,
    InMemoryAuditSink,
    StderrSink,
    build_default_audit_logger,
    open_file_sink,
)
from klastro.security.masking import find_pii
from klastro.security.rbac import ROLE_PERMISSIONS, authorize, has_permission, is_known_role, parse_role
from klastro.data.seed_data import REFERENCE_NOW
from klastro.domain.clock import FixedClock
from klastro.repositories.mock_repository import InMemoryKlastroRepository
from klastro.services.query_service import KlastroQueryService
from klastro.services.symptom_interpreter import LexicalSymptomInterpreter

ToolCall = Callable[[KlastroQueryService, str], object]

TOOL_CALLS: dict[str, ToolCall] = {
    TOOL_ACCOUNT_STATE: lambda service, role: service.get_creator_account_state("crt-1001", role),
    TOOL_RELEASE_EVENTS: lambda service, role: service.get_app_release_and_events("crt-1001", "0.19.5", role),
    TOOL_BRAND_SLA: lambda service, role: service.get_brand_affiliation_sla("brand-x", role),
    TOOL_POLICY_SEARCH: lambda service, role: service.search_policies_and_clusters(
        "não consigo sacar", FlowArea.WITHDRAWAL, role
    ),
}

INVALID_ROLES = ["", "admin", "marketing", "Support_Agent", " support_agent", "qa_engineer ", "support_agent;--"]


@pytest.mark.parametrize("role", list(UserRole))
def test_parse_role_accepts_only_exact_values(role: UserRole) -> None:
    assert parse_role(role.value) is role
    assert is_known_role(role.value)


@pytest.mark.parametrize("raw_role", INVALID_ROLES)
def test_parse_role_denies_any_variation(raw_role: str) -> None:
    assert not is_known_role(raw_role)
    with pytest.raises(AccessDeniedError, match="Papel não autorizado"):
        parse_role(raw_role)


def test_permission_matrix_follows_least_privilege() -> None:
    assert ROLE_PERMISSIONS[UserRole.SUPPORT_AGENT] == frozenset(Permission)
    assert not has_permission(UserRole.QA_ENGINEER, Permission.READ_FINANCIAL_DATA)
    for permission in set(Permission) - {Permission.READ_FINANCIAL_DATA}:
        assert has_permission(UserRole.QA_ENGINEER, permission)


def test_authorize_denies_missing_permission() -> None:
    with pytest.raises(AccessDeniedError, match="read_financial_data"):
        authorize(UserRole.QA_ENGINEER.value, Permission.READ_FINANCIAL_DATA)


@pytest.mark.parametrize("tool", list(TOOL_CALLS))
@pytest.mark.parametrize("raw_role", ["marketing", "SUPPORT_AGENT", ""])
def test_every_tool_denies_unknown_role_and_audits_it(
    query_service: KlastroQueryService, audit_sink: InMemoryAuditSink, tool: str, raw_role: str
) -> None:
    with pytest.raises(AccessDeniedError):
        TOOL_CALLS[tool](query_service, raw_role)
    (event,) = audit_sink.events()
    assert (event.tool, event.decision, event.outcome) == (tool, "denied", "denied")
    assert event.role == "unauthorized_role"


@pytest.mark.parametrize("tool", list(TOOL_CALLS))
@pytest.mark.parametrize("role", list(UserRole))
def test_every_tool_allows_known_roles(
    query_service: KlastroQueryService, audit_sink: InMemoryAuditSink, tool: str, role: UserRole
) -> None:
    TOOL_CALLS[tool](query_service, role.value)
    (event,) = audit_sink.events()
    assert (event.tool, event.role, event.decision, event.outcome) == (tool, role.value, "allowed", "ok")


def test_qa_engineer_never_sees_financial_data(query_service: KlastroQueryService) -> None:
    state = query_service.get_creator_account_state("crt-3001", UserRole.QA_ENGINEER.value)
    assert state.financial_data_visible is False
    assert state.available_balance is None
    assert state.bank_account is None
    assert state.withdrawal_attempts == ()
    assert state.pix_key_masked == "oculto para este papel"


def test_support_agent_sees_balance_with_masked_bank_data(query_service: KlastroQueryService) -> None:
    state = query_service.get_creator_account_state("crt-3001", UserRole.SUPPORT_AGENT.value)
    assert state.financial_data_visible is True
    assert state.available_balance == Decimal("15.00")
    assert state.bank_account is not None
    assert state.bank_account.agency == "****"
    assert state.bank_account.account.endswith("-6") and "12345" not in state.bank_account.account
    assert len(state.withdrawal_attempts) == 3


def test_audit_line_has_the_required_fields(query_service: KlastroQueryService, audit_sink: InMemoryAuditSink) -> None:
    query_service.get_creator_account_state("crt-1001", UserRole.SUPPORT_AGENT.value)
    line = json.loads(audit_sink.lines[0])
    assert {"timestamp", "request_id", "event", "tool", "role", "creator_id", "decision", "outcome"} <= set(line)
    assert line["event"] == "mcp_tool_invocation"
    assert line["creator_id"] == "crt-1001"
    assert line["pii_masked"] is True


def test_creator_id_is_only_filled_for_creator_tools(
    query_service: KlastroQueryService, audit_sink: InMemoryAuditSink
) -> None:
    for tool in TOOL_CALLS.values():
        tool(query_service, UserRole.SUPPORT_AGENT.value)
    creator_ids = {event.tool: event.creator_id for event in audit_sink.events()}
    assert creator_ids == {
        TOOL_ACCOUNT_STATE: "crt-1001",
        TOOL_RELEASE_EVENTS: "crt-1001",
        TOOL_BRAND_SLA: None,
        TOOL_POLICY_SEARCH: None,
    }


def test_failures_are_audited_with_their_outcome(
    query_service: KlastroQueryService, audit_sink: InMemoryAuditSink
) -> None:
    with pytest.raises(NotFoundError):
        query_service.get_creator_account_state("crt-9999", UserRole.SUPPORT_AGENT.value)
    with pytest.raises(InvalidQueryError):
        query_service.get_app_release_and_events("crt-1001", "versão nova", UserRole.QA_ENGINEER.value)
    with pytest.raises(InvalidQueryError):
        query_service.search_policies_and_clusters("cupom", "FLUXO_INEXISTENTE", UserRole.SUPPORT_AGENT.value)
    assert [event.outcome for event in audit_sink.events()] == ["not_found", "invalid_input", "invalid_input"]


def test_resource_read_is_audited(query_service: KlastroQueryService, audit_sink: InMemoryAuditSink) -> None:
    query_service.get_policy_document()
    (event,) = audit_sink.events()
    assert (event.event, event.tool, event.role, event.subject_type) == (
        "mcp_resource_read", POLICY_RESOURCE_URI, "none", "resource",
    )


def test_audit_masks_pii_sent_as_identifier(query_service: KlastroQueryService, audit_sink: InMemoryAuditSink) -> None:
    with pytest.raises(NotFoundError):
        query_service.get_creator_account_state("ana.ribeiro@exemplo.com", UserRole.SUPPORT_AGENT.value)
    assert "ana.ribeiro@exemplo.com" not in audit_sink.lines[0]
    assert find_pii(json.loads(audit_sink.lines[0])) == ()


def test_unexpected_error_is_audited_without_its_message() -> None:
    sink = InMemoryAuditSink()
    with pytest.raises(RuntimeError), AuditLogger([sink]).track(
        tool=TOOL_ACCOUNT_STATE, raw_role="support_agent", subject_type="creator", subject_id="crt-1001"
    ):
        raise RuntimeError("falha ao ler o cpf 529.982.247-25")
    (event,) = sink.events()
    assert (event.outcome, event.detail) == ("error", "Erro interno.")
    assert "529.982.247-25" not in sink.lines[0]


def test_pii_guard_blocks_and_audits() -> None:
    sink = InMemoryAuditSink()
    with pytest.raises(PiiLeakError), AuditLogger([sink]).track(
        tool=TOOL_ACCOUNT_STATE, raw_role="qa_engineer", subject_type="creator", subject_id="crt-1001"
    ):
        raise PiiLeakError("CreatorState: email em $.notes")
    (event,) = sink.events()
    assert event.outcome == "blocked_pii"


def test_default_logger_writes_json_lines_to_the_configured_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "logs" / "audit.jsonl"
    monkeypatch.setenv("KLASTRO_AUDIT_LOG", str(target))
    monkeypatch.delenv("KLASTRO_AUDIT_STDERR", raising=False)
    logger = build_default_audit_logger()
    for creator_id in ("crt-1001", "crt-2001"):
        with logger.track(tool=TOOL_ACCOUNT_STATE, raw_role="support_agent", subject_type="creator",
                          subject_id=creator_id):
            pass
    lines = target.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["creator_id"] for line in lines] == ["crt-1001", "crt-2001"]


def test_stderr_sink_never_touches_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    StderrSink().write('{"event":"mcp_tool_invocation"}')
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "mcp_tool_invocation" in captured.err


def test_audit_falls_back_to_temp_dir_when_folder_is_not_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "arquivo-no-lugar-da-pasta"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    sink = open_file_sink(blocker / "audit.jsonl")
    assert sink.path == tmp_path / "tmp" / "klastro" / "audit.jsonl"
    assert "gravando em" in capsys.readouterr().err


class _BrokenSink:
    def write(self, line: str) -> None:
        raise OSError("disco cheio")


def test_no_audit_trail_means_no_data(repository: InMemoryKlastroRepository) -> None:
    service = KlastroQueryService(
        repository, AuditLogger([_BrokenSink()]), FixedClock(REFERENCE_NOW), LexicalSymptomInterpreter()
    )
    with pytest.raises(OSError):
        service.get_creator_account_state("crt-1001", UserRole.SUPPORT_AGENT.value)
