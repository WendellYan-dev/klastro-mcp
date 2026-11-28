"""Contratos Pydantic e retorno das 4 tools e do resource, chamados pelo protocolo MCP de verdade."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar

import pytest
from mcp import types
from mcp.client import Client, ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel, ValidationError

from klastro.data.seed_data import load_seed_dataset
from klastro.domain import models, records
from klastro.domain.enums import AccountStatus, FlowArea, ReleaseRiskLevel, SlaStatus, UserRole
from klastro.domain.models import (
    BrandSla,
    CreatorState,
    PiiSafeModel,
    PolicyDocument,
    PolicySearchResult,
    ReleaseEventsReport,
)
from klastro.domain.tool_names import ALL_TOOLS, POLICY_RESOURCE_URI
from klastro.mcp_server.server import build_server
from klastro.repositories.mock_repository import InMemoryKlastroRepository
from klastro.security.audit import InMemoryAuditSink
from klastro.security.masking import find_pii
from klastro.services.query_service import KlastroQueryService

T = TypeVar("T")
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
SUPPORT = UserRole.SUPPORT_AGENT.value
QA = UserRole.QA_ENGINEER.value


def with_client(service: KlastroQueryService, scenario: Callable[[Client], Awaitable[T]]) -> T:
    """Abre uma sessão MCP em memória com o servidor real e executa o cenário."""

    async def _run() -> T:
        async with Client(build_server(service)) as client:
            return await scenario(client)

    return asyncio.run(_run())


def call_tool(service: KlastroQueryService, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    """Chama uma tool pelo protocolo MCP."""
    return with_client(service, lambda client: client.call_tool(name, arguments))


def parse(result: types.CallToolResult, model: type[BaseModel]) -> Any:
    """Valida o `structured_content` contra o contrato Pydantic da tool."""
    assert result.is_error is False, result.content
    return model.model_validate_json(json.dumps(result.structured_content))


def error_text(result: types.CallToolResult) -> str:
    """Mensagem de erro devolvida ao cliente MCP."""
    assert result.is_error is True
    return "\n".join(block.text for block in result.content if isinstance(block, types.TextContent))


def public_models() -> list[type[PiiSafeModel]]:
    """Todos os contratos públicos expostos pelas tools."""
    return [
        item for item in vars(models).values()
        if inspect.isclass(item) and issubclass(item, PiiSafeModel) and item is not PiiSafeModel
    ]


@pytest.mark.parametrize("model", public_models(), ids=lambda model: model.__name__)
def test_public_contracts_are_strict_frozen_and_closed(model: type[PiiSafeModel]) -> None:
    config = model.model_config
    assert (config.get("strict"), config.get("frozen"), config.get("extra")) == (True, True, "forbid")


@pytest.mark.parametrize(
    "model",
    [item for item in vars(records).values() if inspect.isclass(item) and issubclass(item, records.InternalRecord)],
    ids=lambda model: model.__name__,
)
def test_internal_records_are_strict_and_frozen(model: type[BaseModel]) -> None:
    config = model.model_config
    assert (config.get("strict"), config.get("frozen"), config.get("extra")) == (True, True, "forbid")


def test_contract_rejects_extra_fields_loose_types_and_mutation(query_service: KlastroQueryService) -> None:
    sla = query_service.get_brand_affiliation_sla("brand-x", SUPPORT)
    payload = sla.model_dump(mode="json")
    with pytest.raises(ValidationError):
        BrandSla.model_validate_json(json.dumps({**payload, "approved_by_klastro": True}))
    with pytest.raises(ValidationError):
        BrandSla.model_validate_json(json.dumps({**payload, "pending_queue": "112"}))
    with pytest.raises(ValidationError):
        sla.pending_queue = 0  # type: ignore[misc]
    assert BrandSla.model_validate_json(sla.model_dump_json()) == sla


def test_server_exposes_exactly_four_read_only_tools(query_service: KlastroQueryService) -> None:
    listed = with_client(query_service, lambda client: client.list_tools())
    assert tuple(tool.name for tool in listed.tools) == ALL_TOOLS
    for tool in listed.tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False
        assert "requester_role" in tool.input_schema["required"]
        assert tool.output_schema is not None


def test_published_schemas_match_the_pydantic_contracts(query_service: KlastroQueryService) -> None:
    listed = with_client(query_service, lambda client: client.list_tools())
    expected: tuple[type[BaseModel], ...] = (CreatorState, ReleaseEventsReport, BrandSla, PolicySearchResult)
    for tool, model in zip(listed.tools, expected, strict=True):
        assert tool.output_schema is not None
        assert set(tool.output_schema["properties"]) == set(model.model_fields)
    flow_schema = listed.tools[3].input_schema["$defs"]["FlowArea"]
    assert flow_schema["enum"] == [flow.value for flow in FlowArea]


def test_server_exposes_only_the_policy_resource_and_no_prompts(query_service: KlastroQueryService) -> None:
    async def scenario(client: Client) -> tuple[types.ListResourcesResult, types.ListPromptsResult]:
        return await client.list_resources(), await client.list_prompts()

    resources, prompts = with_client(query_service, scenario)
    assert [(str(item.uri), item.mime_type) for item in resources.resources] == [
        (POLICY_RESOURCE_URI, "application/json")
    ]
    assert prompts.prompts == []


def test_read_paths_are_the_only_public_operations() -> None:
    repository_api = {name for name in dir(InMemoryKlastroRepository) if not name.startswith("_")}
    service_api = {name for name in dir(KlastroQueryService) if not name.startswith("_")}
    assert all(name.startswith(("get_", "list_", "from_seed")) for name in repository_api)
    assert all(name.startswith(("get_", "search_", "settings")) for name in service_api)


def test_account_state_tool_reveals_the_silent_state(query_service: KlastroQueryService) -> None:
    state: CreatorState = parse(
        call_tool(query_service, "get_creator_account_state", {"creator_id": "crt-1001", "requester_role": SUPPORT}),
        CreatorState,
    )
    assert state.account_status is AccountStatus.PENDING_SYNC_AFTER_SIGNUP
    assert state.signup_completed_in_app is True and state.backend_profile_synced is False
    assert state.state_inconsistent is True
    assert state.app_version == "0.19.5"
    (affiliation,) = state.affiliations
    assert (affiliation.brand_id, affiliation.days_pending, affiliation.forwarded_to_brand) == ("brand-aurora", 7, False)
    assert (state.display_name, state.cpf_masked, state.email_masked) == ("Ana R.", "***.***.***-25", "a***@e***.com")


def test_release_tool_returns_changelog_and_silent_http_200_events(query_service: KlastroQueryService) -> None:
    report: ReleaseEventsReport = parse(
        call_tool(
            query_service,
            "get_app_release_and_events",
            {"creator_id": "crt-1001", "app_version": "v0.19.5", "requester_role": QA},
        ),
        ReleaseEventsReport,
    )
    assert report.release.version == "0.19.5"
    assert report.release.released_on.isoformat() == "2026-11-17"
    assert set(report.release.changelog) == {"Tela de abandono de carrinho", "Novo fluxo de cadastro",
                                             "Novo visual na tela de saque"}
    silent = [event for event in report.events if event.inconsistent_state]
    assert {event.event_type for event in silent} == {"SIGNUP_PROFILE_INCOMPLETE_SILENT_STATE",
                                                      "AFFILIATION_NOT_IN_BRAND_QUEUE"}
    assert all(event.http_status == 200 for event in silent)
    assert report.inconsistent_state_detected is True
    assert report.release_risk_level is ReleaseRiskLevel.HIGH


def test_brand_tool_separates_slow_brand_from_healthy_brand(query_service: KlastroQueryService) -> None:
    slow: BrandSla = parse(
        call_tool(query_service, "get_brand_affiliation_sla", {"brand_id": "brand-x", "requester_role": SUPPORT}),
        BrandSla,
    )
    healthy: BrandSla = parse(
        call_tool(query_service, "get_brand_affiliation_sla", {"brand_id": "brand-lumiere", "requester_role": QA}),
        BrandSla,
    )
    assert (slow.status, slow.avg_approval_days, slow.sla_target_days) == (SlaStatus.DEGRADED, Decimal("6.0"), 2)
    assert (slow.response_rate_pct, slow.pending_queue) == (38, 112)
    assert (healthy.status, healthy.max_coupon_discount_pct) == (SlaStatus.HEALTHY, 15)


def test_policy_search_tool_groups_distinct_creators_by_version(query_service: KlastroQueryService) -> None:
    result: PolicySearchResult = parse(
        call_tool(
            query_service,
            "search_policies_and_clusters",
            {"symptom_query": "tá travado desde a atualização", "flow_area": "SIGNUP_AFFILIATION",
             "requester_role": QA},
        ),
        PolicySearchResult,
    )
    clusters = {cluster.app_version: cluster for cluster in result.clusters}
    assert (clusters["0.19.5"].distinct_creators, clusters["0.19.5"].report_count) == (4, 5)
    assert clusters["0.19.5"].meets_threshold is True
    assert (clusters["0.19.4"].distinct_creators, clusters["0.19.4"].meets_threshold) == (2, False)
    assert "rpt-013" not in {report.report_id for cluster in result.clusters for report in cluster.reports}
    assert result.cluster_threshold == 3


def test_policy_search_tool_returns_official_withdrawal_rules(query_service: KlastroQueryService) -> None:
    result: PolicySearchResult = parse(
        call_tool(
            query_service,
            "search_policies_and_clusters",
            {"symptom_query": "não consigo sacar", "flow_area": "WITHDRAWAL", "requester_role": SUPPORT},
        ),
        PolicySearchResult,
    )
    assert result.guides[0].url.endswith("/guides/IQ2WaPblIMMUqNhDSKdY")
    assert {"saque-minimo", "saque-taxa", "saque-liberacao"} <= {rule.policy_id for rule in result.rules}
    assert [(c.app_version, c.distinct_creators, c.meets_threshold) for c in result.clusters] == [("0.19.5", 3, True)]


def test_policy_resource_carries_the_current_rules(query_service: KlastroQueryService) -> None:
    async def scenario(client: Client) -> types.ReadResourceResult:
        return await client.read_resource(POLICY_RESOURCE_URI)

    (content,) = with_client(query_service, scenario).contents
    assert isinstance(content, types.TextResourceContents)
    document = PolicyDocument.model_validate_json(content.text)
    withdrawal = document.withdrawal
    assert (withdrawal.minimum_amount, withdrawal.fee_amount, withdrawal.fee_exempt_from) == (
        Decimal("20.00"), Decimal("3.67"), Decimal("10000.00"),
    )
    assert (withdrawal.release_days_card, withdrawal.release_days_pix, withdrawal.release_days_boleto) == (30, 2, 2)
    assert document.samples.max_samples == 5
    assert document.coupon.guide_url.endswith("/guides/awVUFCzY4Oyx4CRUKE06")


def test_tool_errors_are_safe_and_never_echo_pii(query_service: KlastroQueryService) -> None:
    denied = call_tool(query_service, "get_creator_account_state", {"creator_id": "crt-1001", "requester_role": "cto"})
    missing = call_tool(
        query_service, "get_creator_account_state", {"creator_id": "529.982.247-25", "requester_role": SUPPORT}
    )
    bad_version = call_tool(
        query_service,
        "get_app_release_and_events",
        {"creator_id": "crt-1001", "app_version": "ana@exemplo.com", "requester_role": SUPPORT},
    )
    assert "Acesso negado" in error_text(denied)
    assert "Creator não encontrado" in error_text(missing) and "529.982.247-25" not in error_text(missing)
    assert "Versão do app inválida" in error_text(bad_version) and "ana@exemplo.com" not in error_text(bad_version)


@pytest.mark.parametrize(
    "arguments",
    [
        {"symptom_query": "cupom", "flow_area": "PAGAMENTO", "requester_role": SUPPORT},
        {"symptom_query": "cupom", "flow_area": "COUPON"},
        {"symptom_query": "x" * 501, "flow_area": "COUPON", "requester_role": SUPPORT},
    ],
    ids=["flow_fora_do_enum", "sem_papel", "relato_longo_demais"],
)
def test_sdk_rejects_arguments_outside_the_input_contract(
    query_service: KlastroQueryService, arguments: dict[str, Any]
) -> None:
    assert call_tool(query_service, "search_policies_and_clusters", arguments).is_error is True


def test_wire_payloads_never_carry_pii(query_service: KlastroQueryService) -> None:
    dataset = load_seed_dataset()

    async def scenario(client: Client) -> list[types.CallToolResult]:
        results = []
        for creator in dataset.creators:
            for role in (SUPPORT, QA):
                results.append(await client.call_tool(
                    "get_creator_account_state", {"creator_id": creator.creator_id, "requester_role": role}))
                results.append(await client.call_tool(
                    "get_app_release_and_events",
                    {"creator_id": creator.creator_id, "app_version": creator.app_version, "requester_role": role}))
        return results

    results = with_client(query_service, scenario)
    raw_values = [value for c in dataset.creators for value in (c.cpf, c.email, c.phone, c.pix_key)]
    for result in results:
        text = error_text(result) if result.is_error else json.dumps(result.structured_content, ensure_ascii=False)
        assert find_pii(result.structured_content) == ()
        assert not [value for value in raw_values if value in text]


def test_every_mcp_call_is_audited(query_service: KlastroQueryService, audit_sink: InMemoryAuditSink) -> None:
    async def scenario(client: Client) -> None:
        await client.call_tool("get_creator_account_state", {"creator_id": "crt-2001", "requester_role": SUPPORT})
        await client.call_tool("get_brand_affiliation_sla", {"brand_id": "brand-lumiere", "requester_role": "intruso"})
        await client.read_resource(POLICY_RESOURCE_URI)

    with_client(query_service, scenario)
    assert [(e.tool, e.outcome) for e in audit_sink.events()] == [
        ("get_creator_account_state", "ok"),
        ("get_brand_affiliation_sla", "denied"),
        (POLICY_RESOURCE_URI, "ok"),
    ]


@pytest.mark.integration
def test_server_module_runs_over_stdio(tmp_path: Path) -> None:
    audit_file = tmp_path / "audit.jsonl"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "klastro.mcp_server.server"],
        env={"PYTHONPATH": os.pathsep.join(filter(None, [str(SRC_DIR), os.environ.get("PYTHONPATH")])),
             "KLASTRO_AUDIT_LOG": str(audit_file)},
    )

    async def scenario() -> tuple[str, CreatorState]:
        with (tmp_path / "server.log").open("w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read, write), ClientSession(read, write) as session:
                initialized = await session.initialize()
                result = await session.call_tool(
                    "get_creator_account_state", {"creator_id": "crt-4001", "requester_role": QA}
                )
                return initialized.server_info.name, parse(result, CreatorState)

    server_name, state = asyncio.run(asyncio.wait_for(scenario(), timeout=60))
    assert server_name == "klastro"
    assert state.creator_id == "crt-4001" and state.available_balance is None
    (line,) = audit_file.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["creator_id"] == "crt-4001"
