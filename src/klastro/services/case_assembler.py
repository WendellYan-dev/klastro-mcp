"""Monta o dossiê de um caso chamando as tools, sem saber se elas são locais ou remotas (MCP)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from klastro.domain.enums import FlowArea, UserRole
from klastro.domain.models import (
    BrandSla,
    CaseFile,
    CreatorReport,
    CreatorState,
    PolicyDocument,
    PolicySearchResult,
    ReleaseEventsReport,
)
from klastro.security.masking import mask_text
from klastro.services.query_service import KlastroQueryService
from klastro.services.symptom_interpreter import SymptomInterpreter


class ToolGateway(Protocol):
    """As 4 tools e o resource, vistos pelo agente."""

    async def get_creator_account_state(self, creator_id: str, requester_role: str) -> CreatorState:
        """Tool 1."""
        ...

    async def get_app_release_and_events(
        self, creator_id: str, app_version: str, requester_role: str
    ) -> ReleaseEventsReport:
        """Tool 2."""
        ...

    async def get_brand_affiliation_sla(self, brand_id: str, requester_role: str) -> BrandSla:
        """Tool 3."""
        ...

    async def search_policies_and_clusters(
        self, symptom_query: str, flow_area: FlowArea, requester_role: str
    ) -> PolicySearchResult:
        """Tool 4."""
        ...

    async def read_policy_document(self) -> PolicyDocument:
        """Resource de políticas."""
        ...


class LocalToolGateway:
    """Chama o serviço de consultas no mesmo processo (testes e uso embarcado)."""

    def __init__(self, service: KlastroQueryService) -> None:
        self._service = service

    async def get_creator_account_state(self, creator_id: str, requester_role: str) -> CreatorState:
        """Tool 1."""
        return self._service.get_creator_account_state(creator_id, requester_role)

    async def get_app_release_and_events(
        self, creator_id: str, app_version: str, requester_role: str
    ) -> ReleaseEventsReport:
        """Tool 2."""
        return self._service.get_app_release_and_events(creator_id, app_version, requester_role)

    async def get_brand_affiliation_sla(self, brand_id: str, requester_role: str) -> BrandSla:
        """Tool 3."""
        return self._service.get_brand_affiliation_sla(brand_id, requester_role)

    async def search_policies_and_clusters(
        self, symptom_query: str, flow_area: FlowArea, requester_role: str
    ) -> PolicySearchResult:
        """Tool 4."""
        return self._service.search_policies_and_clusters(symptom_query, flow_area, requester_role)

    async def read_policy_document(self) -> PolicyDocument:
        """Resource de políticas."""
        return self._service.get_policy_document()


class CaseAssembler:
    """Reconstrói a linha do tempo da conta com as tools, na ordem que um atendente seguiria."""

    def __init__(
        self,
        gateway: ToolGateway,
        interpreter: SymptomInterpreter,
        requester_role: str = UserRole.SUPPORT_AGENT.value,
    ) -> None:
        self._gateway = gateway
        self._interpreter = interpreter
        self._role = requester_role

    async def assemble(self, *, creator_id: str, report_text: str, received_at: datetime) -> CaseFile:
        """Lê o relato, chama as 4 tools e o resource e devolve tudo num `CaseFile`."""
        safe_text = mask_text(report_text)
        interpretation = self._interpreter.interpret(safe_text)
        state = await self._gateway.get_creator_account_state(creator_id, self._role)
        release_events = await self._gateway.get_app_release_and_events(creator_id, state.app_version, self._role)
        brand_ids = tuple(dict.fromkeys(affiliation.brand_id for affiliation in state.affiliations))
        brand_slas = tuple([await self._gateway.get_brand_affiliation_sla(brand, self._role) for brand in brand_ids])
        policy_search = await self._gateway.search_policies_and_clusters(
            safe_text, interpretation.flow_area, self._role
        )
        policies = await self._gateway.read_policy_document()
        return CaseFile(
            report=CreatorReport(creator_id=creator_id, text=safe_text, received_at=received_at),
            interpretation=interpretation,
            state=state,
            release_events=release_events,
            brand_slas=brand_slas,
            policy_search=policy_search,
            policies=policies,
        )
