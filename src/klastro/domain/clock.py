"""Relógio injetável, para datas determinísticas na demo e nos testes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Fonte de tempo usada pelos serviços."""

    def now(self) -> datetime:
        """Retorna o instante atual, sempre com fuso horário."""
        ...


class SystemClock:
    """Relógio real, em UTC."""

    def now(self) -> datetime:
        """Retorna o instante atual em UTC."""
        return datetime.now(UTC)


class FixedClock:
    """Relógio parado em um instante conhecido."""

    def __init__(self, instant: datetime) -> None:
        if instant.tzinfo is None:
            raise ValueError("FixedClock exige datetime com fuso horário.")
        self._instant = instant

    def now(self) -> datetime:
        """Retorna sempre o mesmo instante."""
        return self._instant
