"""Servidor MCP do Klastro: 4 tools somente-leitura e 1 resource de políticas, via stdio.

No SDK oficial `mcp` 2.x, a antiga classe `FastMCP` passou a se chamar `MCPServer`; a API de
decoradores (`@tool`, `@resource`) e o transporte stdio são os mesmos.

Execução: `python -m klastro.mcp_server.server` (stdio) ou com `--transport streamable-http`.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from typing import Annotated, Final, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from klastro import __version__
from klastro.data.seed_data import REFERENCE_NOW
from klastro.domain.clock import FixedClock
from klastro.domain.enums import FlowArea
from klastro.domain.errors import AccessDeniedError, InvalidQueryError, NotFoundError, PiiLeakError
from klastro.domain.models import BrandSla, CreatorState, PolicySearchResult, ReleaseEventsReport
from klastro.domain.tool_names import (
    POLICY_RESOURCE_URI,
    TOOL_ACCOUNT_STATE,
    TOOL_BRAND_SLA,
    TOOL_POLICY_SEARCH,
    TOOL_RELEASE_EVENTS,
)
from klastro.repositories.mock_repository import InMemoryKlastroRepository
from klastro.security.audit import build_default_audit_logger
from klastro.security.masking import mask_text
from klastro.services.query_service import KlastroQueryService
from klastro.services.symptom_interpreter import LexicalSymptomInterpreter

T = TypeVar("T")

READ_ONLY: Final = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

INSTRUCTIONS: Final = (
    "Klastro é um servidor MCP interno e somente-leitura do Atendimento ao Creator e do QA da YouShop. "
    "Antes de responder a um relato vago, reconstrua a linha do tempo da conta: "
    "1) get_creator_account_state; 2) get_app_release_and_events com a versão do app da conta; "
    "3) get_brand_affiliation_sla para cada marca da conta; 4) search_policies_and_clusters com o relato e o fluxo. "
    "Leia o resource youshop://policies/current para as regras vigentes. "
    "Classifique em exatamente um desfecho: RULE_OR_UX_FRICTION, EXTERNAL_BRAND_DEPENDENCY ou "
    "SILENT_REGRESSION_SUSPECT. Só proponha dossiê para QA com dupla confirmação: relato de travamento e "
    "inconsistência de estado, ou cluster de 3 ou mais creators distintos na mesma versão sem regra ou marca que "
    "explique o sintoma. Nunca invente fatos fora do retorno das tools. Dados pessoais já chegam mascarados: "
    "nunca tente reconstruí-los. Este servidor não altera dados, não aprova afiliações e não movimenta dinheiro."
)

CreatorId = Annotated[str, Field(description="ID interno do creator, por exemplo crt-1001.", min_length=3, max_length=40)]
RequesterRole = Annotated[
    str, Field(description="Papel de quem consulta: support_agent ou qa_engineer.", min_length=1, max_length=40)
]
AppVersion = Annotated[str, Field(description="Versão do app, por exemplo 0.19.5.", min_length=5, max_length=20)]
BrandId = Annotated[str, Field(description="ID da marca parceira, por exemplo brand-x.", min_length=3, max_length=40)]
SymptomQuery = Annotated[
    str, Field(description="Relato do creator, do jeito que chegou ao atendimento.", min_length=3, max_length=500)
]
FlowAreaParam = Annotated[FlowArea, Field(description="Fluxo do app citado no relato.")]


def build_default_service() -> KlastroQueryService:
    """Serviço com a base simulada, auditoria em arquivo e data de referência fixa."""
    return KlastroQueryService(
        repository=InMemoryKlastroRepository.from_seed(),
        audit=build_default_audit_logger(),
        clock=FixedClock(REFERENCE_NOW),
        interpreter=LexicalSymptomInterpreter(),
    )


def _guarded(operation: Callable[[], T]) -> T:
    """Converte erros de domínio em `ToolError` com mensagem segura, sem dado pessoal."""
    try:
        return operation()
    except AccessDeniedError as error:
        raise ToolError(f"Acesso negado: {error}") from None
    except (NotFoundError, InvalidQueryError) as error:
        raise ToolError(mask_text(str(error))) from None
    except PiiLeakError:
        raise ToolError("Resposta bloqueada: a proteção de PII encontrou dado sensível em claro.") from None
    except Exception:
        raise ToolError("Erro interno ao consultar o Klastro.") from None


def build_server(service: KlastroQueryService | None = None) -> MCPServer:
    """Cria o servidor MCP e registra as 4 tools e o resource."""
    queries = service or build_default_service()
    server = MCPServer(
        name="klastro",
        title="Klastro",
        description="Diagnóstico somente-leitura de travamentos silenciosos de creators.",
        instructions=INSTRUCTIONS,
        version=__version__,
    )

    @server.tool(name=TOOL_ACCOUNT_STATE, title="Estado real da conta do creator", annotations=READ_ONLY)
    def get_creator_account_state(creator_id: CreatorId, requester_role: RequesterRole) -> CreatorState:
        """Estado da conta: cadastro, KYC, saldo, afiliações e há quantos dias estão pendentes, cupons, links 2YOU,
        versão do app e verificações de consistência. PII sempre mascarado; dados financeiros só para support_agent.
        """
        return _guarded(lambda: queries.get_creator_account_state(creator_id, requester_role))

    @server.tool(name=TOOL_RELEASE_EVENTS, title="Changelog da versão e eventos da conta", annotations=READ_ONLY)
    def get_app_release_and_events(
        creator_id: CreatorId, app_version: AppVersion, requester_role: RequesterRole
    ) -> ReleaseEventsReport:
        """Changelog da versão do app e eventos recentes da conta, destacando estados inconsistentes
        que responderam sem erro (HTTP 200) e o risco da versão para essa conta.
        """
        return _guarded(lambda: queries.get_app_release_and_events(creator_id, app_version, requester_role))

    @server.tool(name=TOOL_BRAND_SLA, title="SLA de aprovação da marca parceira", annotations=READ_ONLY)
    def get_brand_affiliation_sla(brand_id: BrandId, requester_role: RequesterRole) -> BrandSla:
        """SLA médio de aprovação, taxa de resposta, fila atual e limite de cupom da marca.
        Serve para separar falha da YouShop de marca lenta.
        """
        return _guarded(lambda: queries.get_brand_affiliation_sla(brand_id, requester_role))

    @server.tool(name=TOOL_POLICY_SEARCH, title="Políticas oficiais e clusters de relatos", annotations=READ_ONLY)
    def search_policies_and_clusters(
        symptom_query: SymptomQuery, flow_area: FlowAreaParam, requester_role: RequesterRole
    ) -> PolicySearchResult:
        """Regras e guias oficiais do fluxo e relatos vagos parecidos dos últimos 14 dias, agrupados por versão
        do app com a contagem de creators distintos (limiar de cluster: 3).
        """
        return _guarded(lambda: queries.search_policies_and_clusters(symptom_query, flow_area, requester_role))

    @server.resource(
        POLICY_RESOURCE_URI,
        name="youshop-policies-current",
        title="Políticas vigentes da YouShop",
        description="Saque, cupom, amostras, regras e guias oficiais, cada um com a sua fonte.",
        mime_type="application/json",
    )
    def current_policies() -> str:
        """Documento estruturado de políticas vigentes."""
        return queries.get_policy_document().model_dump_json(indent=2)

    return server


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Opções de linha de comando do servidor."""
    parser = argparse.ArgumentParser(prog="klastro-mcp", description="Servidor MCP somente-leitura do Klastro.")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio",
                        help="stdio (padrão, para Claude Desktop e MCP Inspector) ou streamable-http (uso local).")
    parser.add_argument("--host", default="127.0.0.1", help="Endereço do transporte HTTP.")
    parser.add_argument("--port", type=int, default=8000, help="Porta do transporte HTTP.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Sobe o servidor. Em stdio, o stdout é reservado ao protocolo MCP."""
    options = parse_args(argv)
    server = build_server()
    try:
        if options.transport == "streamable-http":
            server.run("streamable-http", host=options.host, port=options.port)
        else:
            server.run("stdio")
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
