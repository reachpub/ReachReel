"""Isolated subprocess worker entry point for Studio JobRunner."""
from __future__ import annotations

import json
import sys
from typing import Any

from apcore_kit.core import ModuleError

from ..core.util import setup_logging
from ..i18n import negotiate_language, set_language
from ..pipeline.context import HostContext, use_host_context
from .errors import EXIT_CODES
from .runtime import create_runtime


def run_request(payload: dict[str, Any]) -> int:
    """Execute one validated capability request inside a fresh runtime."""
    if not isinstance(payload, dict):
        sys.stderr.write("Worker request must be a JSON object.\n")
        return 2
    capability_id = payload.get("capability_id")
    inputs = payload.get("inputs")
    host_context = payload.get("host_context") or {}
    if not isinstance(capability_id, str) or not capability_id.strip():
        sys.stderr.write("Worker request requires a non-empty 'capability_id'.\n")
        return 2
    if not isinstance(inputs, dict):
        sys.stderr.write("Worker request requires an object 'inputs'.\n")
        return 2
    if not isinstance(host_context, dict):
        sys.stderr.write("Worker request 'host_context' must be an object.\n")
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
        if runtime.registry.get_definition(capability_id) is None:
            sys.stderr.write(f"Unknown capability: {capability_id}\n")
            return 2
        with use_host_context(host):
            result = runtime.call(capability_id, inputs)
    except ModuleError as exc:
        sys.stderr.write(f"{exc}\n")
        return int(EXIT_CODES.get(exc.code or "", 1))
    except Exception as exc:  # noqa: BLE001 - worker boundary reports clean exit code
        sys.stderr.write(f"{exc}\n")
        return 1
    finally:
        runtime.close()

    if isinstance(result, dict):
        top_exit = result.get("exit_code")
        if isinstance(top_exit, int) and top_exit != 0:
            return int(top_exit)
        summary = result.get("summary")
        if isinstance(summary, dict) and isinstance(summary.get("exit_code"), int) and summary["exit_code"] != 0:
            return int(summary["exit_code"])
        if result.get("ok") is False:
            return 1
    return 0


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
