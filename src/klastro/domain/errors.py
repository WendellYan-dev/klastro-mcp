"""Exceções do domínio. As mensagens nunca carregam dado pessoal."""

from __future__ import annotations


class KlastroError(Exception):
    """Erro base do Klastro."""


class AccessDeniedError(KlastroError):
    """O papel informado não tem permissão para a operação."""


class NotFoundError(KlastroError):
    """O registro consultado não existe na base."""


class InvalidQueryError(KlastroError):
    """A consulta recebida não atende ao contrato da tool."""


class PiiLeakError(KlastroError):
    """Uma saída pública tentou carregar dado pessoal em claro."""
