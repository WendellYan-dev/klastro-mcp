"""RBAC: só `support_agent` e `qa_engineer` leem dados, cada um com o mínimo necessário."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from klastro.domain.enums import Permission, UserRole
from klastro.domain.errors import AccessDeniedError

ROLE_PERMISSIONS: Final[Mapping[UserRole, frozenset[Permission]]] = MappingProxyType(
    {
        UserRole.SUPPORT_AGENT: frozenset(Permission),
        UserRole.QA_ENGINEER: frozenset(Permission) - {Permission.READ_FINANCIAL_DATA},
    }
)


def is_known_role(raw_role: str) -> bool:
    """Diz se o texto é exatamente um dos papéis aceitos."""
    return any(raw_role == role.value for role in UserRole)


def parse_role(raw_role: str) -> UserRole:
    """Converte o papel informado. Qualquer variação (maiúsculas, espaços) é negada."""
    for role in UserRole:
        if raw_role == role.value:
            return role
    raise AccessDeniedError("Papel não autorizado. Use support_agent ou qa_engineer.")


def has_permission(role: UserRole, permission: Permission) -> bool:
    """Consulta a matriz de permissões."""
    return permission in ROLE_PERMISSIONS[role]


def authorize(raw_role: str, permission: Permission) -> UserRole:
    """Valida papel e permissão antes de qualquer leitura."""
    role = parse_role(raw_role)
    if not has_permission(role, permission):
        raise AccessDeniedError(f"O papel {role.value} não tem a permissão {permission.value}.")
    return role
