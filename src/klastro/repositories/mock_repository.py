"""Repositório somente-leitura.

As interfaces são pequenas (uma por fonte de dados) e não existe nenhum método de escrita.
Para trocar a base simulada por PostgreSQL, basta outra classe que implemente `KlastroReadRepository`.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol

from klastro.data.seed_data import SeedDataset, load_seed_dataset
from klastro.domain.models import AppEvent, AppRelease, PolicyDocument
from klastro.domain.records import BrandRecord, CreatorRecord, SupportReportRecord


class CreatorReader(Protocol):
    """Lê contas de creators."""

    def get_creator(self, creator_id: str) -> CreatorRecord | None:
        """Busca um creator pelo ID interno."""
        ...


class ReleaseReader(Protocol):
    """Lê versões do app e eventos técnicos."""

    def get_release(self, version: str) -> AppRelease | None:
        """Busca uma versão publicada."""
        ...

    def list_events(self, creator_id: str) -> tuple[AppEvent, ...]:
        """Lista os eventos de uma conta em ordem cronológica."""
        ...


class BrandReader(Protocol):
    """Lê marcas parceiras."""

    def get_brand(self, brand_id: str) -> BrandRecord | None:
        """Busca uma marca pelo ID."""
        ...

    def list_brands(self) -> tuple[BrandRecord, ...]:
        """Lista todas as marcas."""
        ...


class PolicyReader(Protocol):
    """Lê as políticas vigentes."""

    def get_policy_document(self) -> PolicyDocument:
        """Devolve o documento de políticas atual."""
        ...


class SupportReportReader(Protocol):
    """Lê relatos recebidos pelo Atendimento."""

    def list_support_reports(self) -> tuple[SupportReportRecord, ...]:
        """Lista os relatos em ordem cronológica."""
        ...


class KlastroReadRepository(CreatorReader, ReleaseReader, BrandReader, PolicyReader, SupportReportReader, Protocol):
    """Tudo o que o Klastro lê. Nada aqui escreve."""


class InMemoryKlastroRepository:
    """Implementação em memória, carregada a partir da base simulada."""

    def __init__(self, dataset: SeedDataset) -> None:
        self._creators: Mapping[str, CreatorRecord] = MappingProxyType({c.creator_id: c for c in dataset.creators})
        self._brands: Mapping[str, BrandRecord] = MappingProxyType({b.brand_id: b for b in dataset.brands})
        self._releases: Mapping[str, AppRelease] = MappingProxyType({r.version: r for r in dataset.releases})
        self._events = tuple(sorted(dataset.events, key=lambda event: event.occurred_at))
        self._reports = tuple(sorted(dataset.reports, key=lambda report: report.reported_at))
        self._policies = dataset.policies

    @classmethod
    def from_seed(cls) -> InMemoryKlastroRepository:
        """Cria o repositório com a base simulada padrão."""
        return cls(load_seed_dataset())

    def get_creator(self, creator_id: str) -> CreatorRecord | None:
        """Busca um creator pelo ID interno."""
        return self._creators.get(creator_id)

    def get_release(self, version: str) -> AppRelease | None:
        """Busca uma versão publicada."""
        return self._releases.get(version)

    def list_events(self, creator_id: str) -> tuple[AppEvent, ...]:
        """Lista os eventos de uma conta em ordem cronológica."""
        return tuple(event for event in self._events if event.creator_id == creator_id)

    def get_brand(self, brand_id: str) -> BrandRecord | None:
        """Busca uma marca pelo ID."""
        return self._brands.get(brand_id)

    def list_brands(self) -> tuple[BrandRecord, ...]:
        """Lista todas as marcas."""
        return tuple(self._brands.values())

    def get_policy_document(self) -> PolicyDocument:
        """Devolve o documento de políticas atual."""
        return self._policies

    def list_support_reports(self) -> tuple[SupportReportRecord, ...]:
        """Lista os relatos em ordem cronológica."""
        return self._reports
