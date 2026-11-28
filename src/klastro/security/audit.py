"""Auditoria estruturada: uma linha JSON por invocação MCP, sem dado pessoal."""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from klastro.domain.clock import Clock, SystemClock
from klastro.domain.errors import AccessDeniedError, InvalidQueryError, NotFoundError, PiiLeakError
from klastro.security.masking import mask_text
from klastro.security.rbac import is_known_role

AuditOutcome = Literal["ok", "denied", "not_found", "invalid_input", "blocked_pii", "error"]
SubjectType = Literal["creator", "brand", "query", "resource"]
AuditEventName = Literal["mcp_tool_invocation", "mcp_resource_read"]

DEFAULT_AUDIT_PATH = Path("logs") / "audit.jsonl"
_MAX_FIELD_LENGTH = 200


class AuditEvent(BaseModel):
    """Linha de auditoria."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timestamp: datetime
    request_id: str
    event: AuditEventName
    tool: str
    role: str
    creator_id: str | None
    subject_type: SubjectType
    subject_id: str | None
    decision: Literal["allowed", "denied"]
    outcome: AuditOutcome
    duration_ms: float
    pii_masked: bool
    detail: str | None


class AuditSink(Protocol):
    """Destino das linhas de auditoria."""

    def write(self, line: str) -> None:
        """Grava uma linha JSON."""
        ...


class JsonlFileSink:
    """Grava em arquivo JSON Lines (um evento por linha)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)

    @property
    def path(self) -> Path:
        """Caminho do arquivo de auditoria."""
        return self._path

    def write(self, line: str) -> None:
        """Acrescenta a linha ao arquivo."""
        with self._lock, self._path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class StderrSink:
    """Escreve no stderr. Nunca no stdout, que é o canal do protocolo MCP via stdio."""

    def write(self, line: str) -> None:
        """Escreve a linha no stderr."""
        print(line, file=sys.stderr, flush=True)


class InMemoryAuditSink:
    """Guarda as linhas em memória, para testes."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def write(self, line: str) -> None:
        """Guarda a linha."""
        self.lines.append(line)

    def events(self) -> tuple[AuditEvent, ...]:
        """Devolve as linhas já convertidas em eventos."""
        return tuple(AuditEvent.model_validate_json(line) for line in self.lines)


@dataclass
class AuditScope:
    """Resultado de uma invocação em andamento, preenchido pelo `AuditLogger`."""

    decision: Literal["allowed", "denied"] = "allowed"
    outcome: AuditOutcome = "ok"
    detail: str | None = None


def _sanitize(value: str | None) -> str | None:
    if value is None:
        return None
    return mask_text(value)[:_MAX_FIELD_LENGTH]


def _sanitize_role(raw_role: str | None) -> str:
    if raw_role is None:
        return "none"
    return raw_role if is_known_role(raw_role) else "unauthorized_role"


class AuditLogger:
    """Registra toda invocação, inclusive as negadas e as que falharam."""

    def __init__(self, sinks: Sequence[AuditSink], clock: Clock | None = None) -> None:
        self._sinks = tuple(sinks)
        self._clock: Clock = clock or SystemClock()

    @contextmanager
    def track(
        self,
        *,
        tool: str,
        raw_role: str | None,
        subject_type: SubjectType,
        subject_id: str | None,
        event: AuditEventName = "mcp_tool_invocation",
    ) -> Iterator[AuditScope]:
        """Mede a invocação e grava o desfecho, mesmo quando a operação lança exceção."""
        scope = AuditScope()
        started = time.perf_counter()
        try:
            yield scope
        except AccessDeniedError as error:
            scope.decision, scope.outcome, scope.detail = "denied", "denied", str(error)
            raise
        except NotFoundError as error:
            scope.outcome, scope.detail = "not_found", str(error)
            raise
        except InvalidQueryError as error:
            scope.outcome, scope.detail = "invalid_input", str(error)
            raise
        except PiiLeakError:
            scope.outcome, scope.detail = "blocked_pii", "Saída bloqueada pela proteção de PII."
            raise
        except Exception:
            scope.outcome, scope.detail = "error", "Erro interno."
            raise
        finally:
            self._emit(
                AuditEvent(
                    timestamp=self._clock.now(),
                    request_id=secrets.token_urlsafe(9),
                    event=event,
                    tool=tool,
                    role=_sanitize_role(raw_role),
                    creator_id=_sanitize(subject_id) if subject_type == "creator" else None,
                    subject_type=subject_type,
                    subject_id=_sanitize(subject_id),
                    decision=scope.decision,
                    outcome=scope.outcome,
                    duration_ms=round((time.perf_counter() - started) * 1000, 2),
                    pii_masked=True,
                    detail=_sanitize(scope.detail),
                )
            )

    def _emit(self, event: AuditEvent) -> None:
        line = event.model_dump_json()
        for sink in self._sinks:
            sink.write(line)


def open_file_sink(path: Path) -> JsonlFileSink:
    """Abre o arquivo de auditoria; sem permissão na pasta, usa a pasta temporária e avisa no stderr."""
    try:
        return JsonlFileSink(path)
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "klastro" / "audit.jsonl"
        print(f"Auditoria sem permissão em {path}; gravando em {fallback}.", file=sys.stderr, flush=True)
        return JsonlFileSink(fallback)


def build_default_audit_logger() -> AuditLogger:
    """Monta o logger a partir do ambiente: `KLASTRO_AUDIT_LOG` e `KLASTRO_AUDIT_STDERR=1`."""
    path = Path(os.environ.get("KLASTRO_AUDIT_LOG", str(DEFAULT_AUDIT_PATH)))
    sinks: list[AuditSink] = [open_file_sink(path)]
    if os.environ.get("KLASTRO_AUDIT_STDERR") == "1":
        sinks.append(StderrSink())
    return AuditLogger(sinks)
