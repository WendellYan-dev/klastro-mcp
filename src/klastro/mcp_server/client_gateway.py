"""Cliente MCP real: implementa o `ToolGateway` chamando o servidor Klastro por uma sessão MCP."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from mcp import types
from pydantic import BaseModel

from klastro.domain.enums import FlowArea
from klastro.domain.errors import KlastroError
from klastro.domain.models import BrandSla, CreatorState, PolicyDocument, PolicySearchResult, ReleaseEventsReport
from klastro.domain.tool_names import (
    POLICY_RESOURCE_URI,
    TOOL_ACCOUNT_STATE,
    TOOL_BRAND_SLA,
    TOOL_POLICY_SEARCH,
    TOOL_RELEASE_EVENTS,
)

ModelT = TypeVar("ModelT", bound=BaseModel)


class McpSession(Protocol):
    """O que o gateway precisa de uma sessão MCP (`ClientSession` ou `Client`)."""

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> types.CallToolResult:
        """Chama uma tool."""
        ...

    async def read_resource(self, uri: str) -> types.ReadResourceResult:
        """Lê um resource."""
        ...


class ToolCallError(KlastroError):
    """O servidor MCP devolveu erro para a chamada."""

    def __init__(self, tool: str, message: str) -> None:
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


@dataclass(frozen=True, slots=True)
class ToolCallTrace:
    """Registro de uma chamada MCP, para exibição e auditoria do cliente."""

    name: str
    arguments: tuple[tuple[str, str], ...]
    ok: bool
    duration_ms: float
    result: BaseModel | None
    error: str | None


class McpToolGateway:
    """Chama as tools pelo protocolo MCP e valida cada resposta contra o contrato Pydantic."""

    def __init__(self, session: McpSession) -> None:
        self._session = session
        self.traces: list[ToolCallTrace] = []
        self.raw_payloads: list[str] = []

    def clear_traces(self) -> None:
        """Começa um novo caso sem perder os payloads brutos (usados na varredura de PII)."""
        self.traces.clear()

    async def get_creator_account_state(self, creator_id: str, requester_role: str) -> CreatorState:
        """Tool 1."""
        arguments = {"creator_id": creator_id, "requester_role": requester_role}
        return await self._call(TOOL_ACCOUNT_STATE, arguments, CreatorState)

    async def get_app_release_and_events(
        self, creator_id: str, app_version: str, requester_role: str
    ) -> ReleaseEventsReport:
        """Tool 2."""
        arguments = {"creator_id": creator_id, "app_version": app_version, "requester_role": requester_role}
        return await self._call(TOOL_RELEASE_EVENTS, arguments, ReleaseEventsReport)

    async def get_brand_affiliation_sla(self, brand_id: str, requester_role: str) -> BrandSla:
        """Tool 3."""
        arguments = {"brand_id": brand_id, "requester_role": requester_role}
        return await self._call(TOOL_BRAND_SLA, arguments, BrandSla)

    async def search_policies_and_clusters(
        self, symptom_query: str, flow_area: FlowArea, requester_role: str
    ) -> PolicySearchResult:
        """Tool 4."""
        arguments = {"symptom_query": symptom_query, "flow_area": flow_area.value, "requester_role": requester_role}
        return await self._call(TOOL_POLICY_SEARCH, arguments, PolicySearchResult)

    async def read_policy_document(self) -> PolicyDocument:
        """Resource de políticas."""
        started = time.perf_counter()
        result = await self._session.read_resource(POLICY_RESOURCE_URI)
        text = _resource_text(result)
        self.raw_payloads.append(text)
        document = PolicyDocument.model_validate_json(text)
        self.traces.append(
            ToolCallTrace(POLICY_RESOURCE_URI, (), True, _elapsed_ms(started), document, None)
        )
        return document

    async def _call(self, tool: str, arguments: dict[str, str], model: type[ModelT]) -> ModelT:
        started = time.perf_counter()
        result = await self._session.call_tool(tool, arguments)
        elapsed = _elapsed_ms(started)
        text = _content_text(result)
        self.raw_payloads.append(text)
        shown = tuple(arguments.items())
        if result.is_error:
            self.traces.append(ToolCallTrace(tool, shown, False, elapsed, None, text))
            raise ToolCallError(tool, text)
        payload = json.dumps(result.structured_content) if result.structured_content is not None else text
        parsed = model.model_validate_json(payload)
        self.traces.append(ToolCallTrace(tool, shown, True, elapsed, parsed, None))
        return parsed


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _content_text(result: types.CallToolResult) -> str:
    return "\n".join(block.text for block in result.content if isinstance(block, types.TextContent))


def _resource_text(result: types.ReadResourceResult) -> str:
    for content in result.contents:
        if isinstance(content, types.TextResourceContents):
            return content.text
    raise ToolCallError(POLICY_RESOURCE_URI, "O resource não devolveu texto.")
