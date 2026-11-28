"""Leitura de relatos vagos.

No produto, esta etapa é do modelo de linguagem do agente (o cliente MCP): é ele quem entende
"tá travado faz uma semana". Aqui, um léxico transparente produz a mesma saída estruturada,
para a demo e os testes rodarem sem chave de API paga.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Protocol

from klastro.domain.enums import FlowArea
from klastro.domain.models import SymptomInterpretation


class SymptomInterpreter(Protocol):
    """Transforma texto livre em sinais estruturados."""

    def interpret(self, text: str) -> SymptomInterpretation:
        """Identifica fluxo, travamento, urgência e menções a prazo, valor e atualização."""
        ...

    def extract_terms(self, text: str) -> tuple[str, ...]:
        """Extrai termos normalizados para busca de guias."""
        ...


_FLOW_KEYWORDS: Final[Mapping[FlowArea, tuple[str, ...]]] = MappingProxyType(
    {
        FlowArea.WITHDRAWAL: ("saque", "sacar", "saldo", "retirar", "tirar meu dinheiro", "transferir"),
        FlowArea.COUPON: ("cupom", "cupons", "desconto"),
        FlowArea.SAMPLES: ("amostra", "amostras"),
        FlowArea.LINK_2YOU: ("2you", "link na bio", "meu link"),
        FlowArea.SIGNUP_AFFILIATION: (
            "afiliei", "afiliacao", "afiliar", "afiliada", "afiliado", "cadastro", "cadastrei", "marca",
            "aprovacao", "aprovar",
        ),
        FlowArea.CHECKOUT: ("checkout", "carrinho"),
    }
)
_FLOW_PRIORITY: Final = (
    FlowArea.WITHDRAWAL,
    FlowArea.COUPON,
    FlowArea.SAMPLES,
    FlowArea.LINK_2YOU,
    FlowArea.SIGNUP_AFFILIATION,
    FlowArea.CHECKOUT,
)
_STUCK_PATTERNS: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"travad[oa]", r"\btravou\b", r"sem retorno", r"nenhum retorno", r"nao tive( nenhum)? retorno",
        r"nao anda", r"\bparad[oa]\b", r"\bsumiu\b", r"nao aparece", r"continua pendente", r"ainda pendente",
        r"nao consigo", r"nao deixa", r"ninguem( me)? respond", r"nenhuma marca( me)? respond", r"sem resposta",
    )
)
_URGENCY_PATTERNS: Final = tuple(
    re.compile(pattern) for pattern in (r"urgente", r"urgencia", r"clientes? (estao |esta )?pedindo")
)
_APP_UPDATE_PATTERNS: Final = tuple(
    re.compile(pattern) for pattern in (r"atualizei", r"atualizacao", r"app novo", r"nova versao")
)
_DAYS: Final = re.compile(r"\b(\d{1,3})\s*dias?\b")
_WEEK: Final = re.compile(r"\buma semana\b")
_AMOUNT: Final = re.compile(r"r\$\s*(\d{1,7}(?:[.,]\d{2})?)")
_TOKEN: Final = re.compile(r"[a-z0-9]{3,}")


def normalize(text: str) -> str:
    """Minúsculas e sem acentos."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _contains(normalized: str, keyword: str) -> bool:
    return re.search(rf"\b{re.escape(keyword)}\b", normalized) is not None


class LexicalSymptomInterpreter:
    """Interpretação determinística por léxico (substitui a etapa de LLM na demo)."""

    def interpret(self, text: str) -> SymptomInterpretation:
        """Identifica fluxo, travamento, urgência e menções a prazo, valor e atualização."""
        normalized = normalize(text)
        flow, flow_terms = self._detect_flow(normalized)
        return SymptomInterpretation(
            flow_area=flow,
            stuck_signal=any(pattern.search(normalized) for pattern in _STUCK_PATTERNS),
            urgency="high" if any(pattern.search(normalized) for pattern in _URGENCY_PATTERNS) else "normal",
            mentions_app_update=any(pattern.search(normalized) for pattern in _APP_UPDATE_PATTERNS),
            mentioned_days=self._detect_days(normalized),
            mentioned_amount=self._detect_amount(normalized),
            matched_terms=flow_terms,
        )

    def extract_terms(self, text: str) -> tuple[str, ...]:
        """Extrai termos normalizados (3+ caracteres), sem repetição."""
        return tuple(dict.fromkeys(_TOKEN.findall(normalize(text))))

    @staticmethod
    def _detect_flow(normalized: str) -> tuple[FlowArea, tuple[str, ...]]:
        best_flow: FlowArea = FlowArea.OTHER
        best_terms: tuple[str, ...] = ()
        for flow in _FLOW_PRIORITY:
            terms = tuple(keyword for keyword in _FLOW_KEYWORDS[flow] if _contains(normalized, keyword))
            if len(terms) > len(best_terms):
                best_flow, best_terms = flow, terms
        return best_flow, best_terms

    @staticmethod
    def _detect_days(normalized: str) -> int | None:
        match = _DAYS.search(normalized)
        if match:
            return int(match.group(1))
        return 7 if _WEEK.search(normalized) else None

    @staticmethod
    def _detect_amount(normalized: str) -> Decimal | None:
        match = _AMOUNT.search(normalized)
        if not match:
            return None
        return Decimal(match.group(1).replace(",", ".")).quantize(Decimal("0.01"))
