"""Per-run correlation and per-dispatch business outcomes for the three hosts."""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any
from uuid import uuid4

from .errors import EXIT_CODES

_LOG = logging.getLogger("reachreel.execution")
MODULE_ID_ERRORS = frozenset({"MODULE_NOT_FOUND", "INVALID_MODULE_ID"})


def result_exit_code(result: Any) -> int:
    """Evaluate the complete result before rendering, ignoring boolean exit codes."""
    if not isinstance(result, dict):
        return 0
    summary = result.get("summary")
    for item in (result, summary):
        code = item.get("exit_code") if isinstance(item, dict) else None
        if isinstance(code, int) and not isinstance(code, bool) and code:
            return code
    return 1 if result.get("ok") is False else 0


# Match Kit's wire codes without importing Click into the worker.
_CORE_EXITS = {
    "MODULE_LOAD_ERROR": 44, "MODULE_DISABLED": 44,
    "DEPENDENCY_NOT_FOUND": 44, "DEPENDENCY_VERSION_MISMATCH": 44,
    "SCHEMA_VALIDATION_ERROR": 45,
    "APPROVAL_DENIED": 46, "APPROVAL_TIMEOUT": 46, "APPROVAL_PENDING": 46,
    "CONFIG_NOT_FOUND": 47, "CONFIG_INVALID": 47,
    "SCHEMA_CIRCULAR_REF": 48,
    "CONFIG_BIND_ERROR": 65, "CONFIG_MOUNT_ERROR": 66,
    "ERROR_FORMATTER_DUPLICATE": 70,
    "CONFIG_NAMESPACE_RESERVED": 78, "CONFIG_NAMESPACE_DUPLICATE": 78,
    "CONFIG_ENV_PREFIX_CONFLICT": 78, "CONFIG_ENV_MAP_CONFLICT": 78,
    "EXECUTION_CANCELLED": 130,
}


def error_exit_code(code: str | None) -> int:
    """Preserve the worker's invalid-command exit for an unknown capability."""
    if code in MODULE_ID_ERRORS:
        return 2
    return EXIT_CODES.get(code or "", _CORE_EXITS.get(code or "", 1))


@dataclass(frozen=True)
class ExecutionRun:
    origin: str
    run_id: str = field(default_factory=lambda: uuid4().hex)


@dataclass
class Invocation:
    run: ExecutionRun
    module_id: str | None = None
    exit_code: int | None = None
    error_code: str | None = None
    trace_pending: bool = False
    output_failed: bool = False
    output_exit_code: int | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def returned(self, module_id: str, result: Any) -> None:
        self.module_id = module_id
        self.exit_code = result_exit_code(result)

    def failed(self, module_id: str, code: str | None, exit_code: int) -> None:
        if self.exit_code is not None:
            # A formatter can raise after the operation has already committed.
            self.output_failed = True
            return
        self.module_id = module_id
        self.error_code = code
        self.exit_code = exit_code

    def log(self, elapsed_ms: float) -> None:
        if self.module_id is None or not _LOG.isEnabledFor(logging.DEBUG):
            return
        record = {
            **self.diagnostics,
            "run_id": self.run.run_id,
            "origin": self.run.origin,
            "module_id": "unknown" if self.error_code in MODULE_ID_ERRORS else self.module_id,
            "elapsed_ms": round(elapsed_ms, 3),
            "exit_code": self.exit_code,
            "verdict": "error" if self.error_code else "failed" if self.exit_code else "ok",
        }
        if self.output_exit_code is not None:
            record["business_exit_code"] = self.exit_code
            record["exit_code"] = self.output_exit_code
        if self.error_code and re.fullmatch(r"[A-Z][A-Z0-9_]{0,95}", self.error_code):
            record["error_code"] = self.error_code
        if self.output_failed:
            record["output_failed"] = True
        _LOG.debug("%s", json.dumps(record, separators=(",", ":")))


_RUN: ContextVar[ExecutionRun | None] = ContextVar("execution_run", default=None)
_CALL: ContextVar[Invocation] = ContextVar("invocation")


@contextmanager
def execution_run(origin: str, run_id: str | None = None) -> Iterator[ExecutionRun]:
    """Bind one host operation, including all calls made while serving an HTTP request."""
    run = ExecutionRun(origin, run_id) if run_id else ExecutionRun(origin)
    token = _RUN.set(run)
    try:
        yield run
    finally:
        _RUN.reset(token)


def current_call() -> Invocation:
    return _CALL.get()


@contextmanager
def invocation(module_id: str | None = None) -> Iterator[Invocation]:
    """Push a fresh capture and log once on unwind, including Click's SystemExit."""
    parent = _CALL.get(None)
    run = _RUN.get() or (parent.run if parent else ExecutionRun("python"))
    call = Invocation(run, module_id)
    token = _CALL.set(call)
    started = perf_counter()
    try:
        yield call
    except (KeyboardInterrupt, SystemExit) as exc:
        code = 130 if isinstance(exc, KeyboardInterrupt) else exc.code
        exit_code = code if type(code) is int else int(code is not None)
        if call.trace_pending:
            call.output_failed = True
            call.output_exit_code = exit_code
        elif call.module_id is not None and call.exit_code is None:
            call.exit_code = exit_code
        raise
    except Exception as exc:
        if call.module_id is not None and call.exit_code is None:
            code = getattr(exc, "code", None)
            code = code if isinstance(code, str) else None
            call.failed(call.module_id, code, error_exit_code(code))
        raise
    finally:
        _CALL.reset(token)
        call.log((perf_counter() - started) * 1000)


class ExecutionObserver:
    """Opt-in Core settlement details. Never retain arguments, results or messages."""

    def observe(self, snapshot: dict[str, Any]) -> None:
        call = _CALL.get(None)
        if call is None:
            return
        for key in ("trace_id", "attempt_id", "execution_state", "module_outcome", "error_code"):
            value = snapshot.get(key)
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", value):
                call.diagnostics[key] = value
        duration = snapshot.get("duration_ms")
        if isinstance(duration, (int, float)):
            call.diagnostics["duration_ms"] = duration
