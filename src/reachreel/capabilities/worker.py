"""Isolated subprocess worker entry point for Studio JobRunner."""
from __future__ import annotations

import json
import re
import sys
from typing import Any

from apcore_kit.core import ModuleError

from ..core.util import setup_logging
from ..i18n import negotiate_language, set_language, t
from ..pipeline.context import HostContext, use_host_context
from .outcomes import MODULE_ID_ERRORS, error_exit_code, execution_run, result_exit_code
from .runtime import create_runtime
from .worker_events import worker_events


def run_request(payload: dict[str, Any]) -> int:
    """Send advisory result metadata while keeping the process exit authoritative."""
    version = payload.get("event_protocol") if isinstance(payload, dict) else None
    with worker_events(version) as events:
        error_code = None
        try:
            code = _execute_request(payload)
        except ModuleError as exc:
            error_code = exc.code
            message = t("error.unknown_capability") if error_code in MODULE_ID_ERRORS else str(exc)
            sys.stderr.write(f"{message}\n")
            code = error_exit_code(error_code)
        except Exception as exc:  # noqa: BLE001 - worker boundary reports clean exit code
            sys.stderr.write(f"{exc}\n")
            code = 1
        if events is not None:
            events.result(code, error_code)
        return code


def _execute_request(payload: dict[str, Any]) -> int:
    """Execute one validated capability request inside a fresh runtime."""
    if not isinstance(payload, dict):
        sys.stderr.write("Worker request must be a JSON object.\n")
        return 2
    capability_id = payload.get("capability_id")
    inputs = payload.get("inputs")
    host_context = payload.get("host_context", {})
    if not isinstance(capability_id, str) or not capability_id.strip():
        sys.stderr.write("Worker request requires a non-empty 'capability_id'.\n")
        return 2
    if not isinstance(inputs, dict):
        sys.stderr.write("Worker request requires an object 'inputs'.\n")
        return 2
    if not isinstance(host_context, dict):
        sys.stderr.write("Worker request 'host_context' must be an object.\n")
        return 2

    run_id = host_context.get("run_id")
    if run_id is not None and (not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id)):
        sys.stderr.write("Invalid worker run ID.\n")
        return 2
    ui_lang = host_context.get("ui_language")
    if isinstance(ui_lang, str) and ui_lang:
        set_language(negotiate_language(explicit=ui_lang))
    setup_logging(verbose=False, quiet=False)

    cfg = host_context.get("config_path")
    cache_dir = host_context.get("cache_dir")
    host = HostContext(
        config_path=cfg if isinstance(cfg, str) and cfg else None,
        cache_dir=cache_dir if isinstance(cache_dir, str) and cache_dir else None,
        no_cache=bool(host_context.get("no_cache", False)),
        ui_language=ui_lang if isinstance(ui_lang, str) and ui_lang else None,
    )

    runtime = create_runtime(include_internal=True)
    try:
        with use_host_context(host), execution_run("worker", run_id):
            result = runtime.call(capability_id, inputs)
    finally:
        runtime.close()

    return result_exit_code(result)


def main() -> int:
    """Read one JSON capability request from stdin and execute it."""
    raw = sys.stdin.read()
    if not raw.strip():
        sys.stderr.write("Worker received empty request on stdin.\n")
        return 2
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"Invalid worker JSON request: {exc}\n")
        return 2
    return run_request(payload)


if __name__ == "__main__":
    raise SystemExit(main())
