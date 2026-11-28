"""Formatação em português do Brasil para respostas ao atendente."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal


def format_brl(value: Decimal) -> str:
    """Formata valor em reais: R$ 10.000,00."""
    text = f"{value.quantize(Decimal('0.01')):,.2f}"
    return "R$ " + text.replace(",", "_").replace(".", ",").replace("_", ".")


def format_decimal(value: Decimal, places: int = 1) -> str:
    """Formata número com vírgula decimal: 6,0."""
    return f"{value:.{places}f}".replace(".", ",")


def format_date(value: date | datetime) -> str:
    """Formata data: 17/11/2026."""
    return value.strftime("%d/%m/%Y")


def format_datetime(value: datetime) -> str:
    """Formata data e hora: 21/11/2026 09:12."""
    return value.strftime("%d/%m/%Y %H:%M")


def join_names(names: Sequence[str]) -> str:
    """Junta nomes com vírgula e "e": A, B e C."""
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} e {names[-1]}"
