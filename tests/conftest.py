"""Fixtures compartilhadas: serviço com auditoria em memória e montagem de casos pelas tools."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from klastro.data.seed_data import REFERENCE_NOW, DemoScenario
from klastro.domain.clock import FixedClock
from klastro.domain.models import CaseFile, DiagnosisResult
from klastro.repositories.mock_repository import InMemoryKlastroRepository
from klastro.security.audit import AuditLogger, InMemoryAuditSink
from klastro.services.case_assembler import CaseAssembler, LocalToolGateway
from klastro.services.diagnosis_service import DiagnosisService
from klastro.services.query_service import KlastroQueryService
from klastro.services.symptom_interpreter import LexicalSymptomInterpreter

CaseBuilder = Callable[[str, str], CaseFile]


@pytest.fixture
def audit_sink() -> InMemoryAuditSink:
    """Auditoria em memória."""
    return InMemoryAuditSink()


@pytest.fixture
def repository() -> InMemoryKlastroRepository:
    """Repositório com a base simulada."""
    return InMemoryKlastroRepository.from_seed()


@pytest.fixture
def query_service(repository: InMemoryKlastroRepository, audit_sink: InMemoryAuditSink) -> KlastroQueryService:
    """Serviço de consultas com data de referência fixa."""
    return KlastroQueryService(
        repository=repository,
        audit=AuditLogger([audit_sink]),
        clock=FixedClock(REFERENCE_NOW),
        interpreter=LexicalSymptomInterpreter(),
    )


@pytest.fixture
def build_case(query_service: KlastroQueryService) -> CaseBuilder:
    """Monta um caso chamando as tools, como o agente faria."""
    assembler = CaseAssembler(LocalToolGateway(query_service), LexicalSymptomInterpreter())

    def _build(creator_id: str, report_text: str) -> CaseFile:
        return asyncio.run(
            assembler.assemble(creator_id=creator_id, report_text=report_text, received_at=REFERENCE_NOW)
        )

    return _build


@pytest.fixture
def diagnose_scenario(build_case: CaseBuilder) -> Callable[[DemoScenario], tuple[CaseFile, DiagnosisResult]]:
    """Monta e diagnostica um cenário do briefing."""
    service = DiagnosisService()

    def _run(scenario: DemoScenario) -> tuple[CaseFile, DiagnosisResult]:
        case = build_case(scenario.creator_id, scenario.report_text)
        return case, service.diagnose(case)

    return _run
