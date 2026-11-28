"""Mascaramento e detecção de PII: CPF, CNPJ, e-mail, telefone, chave Pix e dados bancários.

Funções puras, sem I/O. O domínio usa `ensure_no_pii` para recusar saídas com dado em claro.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, TypeAlias

from klastro.domain.errors import PiiLeakError

JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]

_EVP: Final = re.compile(
    r"(?<![\w/.-])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![\w-])"
)
_EMAIL: Final = re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE: Final = re.compile(
    r"\+55\s?\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}(?!\d)"
    r"|\(\d{2}\)\s?9?\d{4}[-\s]?\d{4}(?!\d)"
    r"|(?<![\d-])9\d{4}-\d{4}(?!\d)"
)
_CNPJ: Final = re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)|(?<![\d.])\d{14}(?![\d.])")
_CPF: Final = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)|(?<![\d.])\d{11}(?![\d.])")
_AGENCY: Final = re.compile(r"(?i)\b(ag[êe]ncia|ag\.)(\s*:?\s*)\d{4}(?:-\d)?(?!\d)")
_ACCOUNT: Final = re.compile(r"(?i)\b(conta(?:\s+corrente)?|c/c)(\s*:?\s*)\d{4,12}(?:-[\dxX])?(?!\d)")

_DETECTORS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("chave_pix_aleatoria", _EVP),
    ("email", _EMAIL),
    ("telefone", _PHONE),
    ("cnpj", _CNPJ),
    ("cpf", _CPF),
    ("agencia_bancaria", _AGENCY),
    ("conta_bancaria", _ACCOUNT),
)


@dataclass(frozen=True, slots=True)
class PiiFinding:
    """Ocorrência de PII encontrada. Guarda o tipo e o caminho, nunca o valor."""

    kind: str
    path: str


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _redact_keeping_last(value: str, visible: int) -> str:
    clean = value.strip()
    if len(clean) <= visible:
        return "*" * len(clean)
    return "*" * (len(clean) - visible) + clean[-visible:]


def mask_cpf(value: str) -> str:
    """Mantém só os dois dígitos verificadores: ***.***.***-25."""
    digits = _digits(value)
    if len(digits) != 11:
        return "*" * 11
    return f"***.***.***-{digits[-2:]}"


def mask_cnpj(value: str) -> str:
    """Mantém só os dois últimos dígitos do CNPJ."""
    digits = _digits(value)
    if len(digits) != 14:
        return "*" * 14
    return f"**.***.***/****-{digits[-2:]}"


def mask_email(value: str) -> str:
    """Mantém a primeira letra do usuário e do domínio: a***@e***.com."""
    local, separator, domain = value.strip().partition("@")
    host, dot, suffix = domain.partition(".")
    if not separator or not local or not host or not dot:
        return "***@***"
    return f"{local[0]}***@{host[0]}***.{suffix}"


def mask_phone(value: str) -> str:
    """Mantém só os quatro últimos dígitos: (**) *****-4567."""
    digits = _digits(value)
    if len(digits) < 8:
        return "*" * len(digits)
    prefix = "+55 " if value.strip().startswith("+55") else ""
    return f"{prefix}(**) *****-{digits[-4:]}"


def mask_evp(value: str) -> str:
    """Mascara chave Pix aleatória mantendo os quatro últimos caracteres."""
    return f"********-****-****-****-********{value.strip()[-4:]}"


def mask_pix_key(value: str) -> str:
    """Identifica o tipo da chave Pix e aplica a máscara adequada."""
    candidate = value.strip()
    if _EMAIL.fullmatch(candidate):
        return mask_email(candidate)
    if _EVP.fullmatch(candidate):
        return mask_evp(candidate)
    digits = _digits(candidate)
    if candidate.startswith("+") or len(digits) in (12, 13):
        return mask_phone(candidate)
    if len(digits) == 11:
        return mask_cpf(candidate)
    if len(digits) == 14:
        return mask_cnpj(candidate)
    return _redact_keeping_last(candidate, 2)


def mask_agency(value: str) -> str:
    """Agência bancária nunca aparece."""
    return "*" * max(len(_digits(value)), 4)


def mask_account_number(value: str) -> str:
    """Mantém só o dígito final da conta: *****-2."""
    clean = value.strip()
    if "-" in clean:
        body, _, check = clean.rpartition("-")
        return f"{'*' * len(_digits(body))}-{check}"
    return _redact_keeping_last(clean, 1)


def mask_name(full_name: str) -> str:
    """Reduz o nome a primeiro nome e inicial do sobrenome: Ana R."""
    parts = full_name.split()
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0]}."


def mask_text(text: str) -> str:
    """Remove PII de texto livre, como relatos digitados pelo creator."""
    masked = _EVP.sub(lambda match: mask_evp(match.group(0)), text)
    masked = _EMAIL.sub(lambda match: mask_email(match.group(0)), masked)
    masked = _PHONE.sub(lambda match: mask_phone(match.group(0)), masked)
    masked = _CNPJ.sub(lambda match: mask_cnpj(match.group(0)), masked)
    masked = _CPF.sub(lambda match: mask_cpf(match.group(0)), masked)
    masked = _AGENCY.sub(lambda match: f"{match.group(1)}{match.group(2)}****", masked)
    return _ACCOUNT.sub(lambda match: f"{match.group(1)}{match.group(2)}*****", masked)


_KEY_MASKERS: Final[Mapping[str, Callable[[str], str]]] = MappingProxyType(
    {
        "cpf": mask_cpf,
        "cnpj": mask_cnpj,
        "email": mask_email,
        "phone": mask_phone,
        "pix_key": mask_pix_key,
        "agency": mask_agency,
        "account_number": mask_account_number,
        "legal_name": mask_name,
    }
)


def mask_pii(value: JsonValue, *, key: str | None = None) -> JsonValue:
    """Mascara uma estrutura JSON inteira: por nome de campo e por padrão de texto."""
    if isinstance(value, str):
        masker = _KEY_MASKERS.get(key or "")
        return masker(value) if masker else mask_text(value)
    if isinstance(value, dict):
        return {item_key: mask_pii(item, key=item_key) for item_key, item in value.items()}
    if isinstance(value, list):
        return [mask_pii(item, key=key) for item in value]
    return value


def find_pii(value: object, path: str = "$") -> tuple[PiiFinding, ...]:
    """Procura PII em claro em qualquer estrutura (texto, dicionário ou lista)."""
    if isinstance(value, str):
        return tuple(PiiFinding(kind, path) for kind, pattern in _DETECTORS if pattern.search(value))
    if isinstance(value, Mapping):
        return tuple(
            finding for item_key, item in value.items() for finding in find_pii(item, f"{path}.{item_key}")
        )
    if isinstance(value, list | tuple):
        return tuple(finding for index, item in enumerate(value) for finding in find_pii(item, f"{path}[{index}]"))
    return ()


def ensure_no_pii(value: object, *, origin: str) -> None:
    """Interrompe a operação se houver PII em claro. A mensagem não repete o dado."""
    findings = find_pii(value)
    if findings:
        kinds = ", ".join(sorted({finding.kind for finding in findings}))
        raise PiiLeakError(f"{origin}: dado sensível em claro ({kinds}) em {findings[0].path}.")
