"""Localized TTY human renderers for the production feature plugin."""
from __future__ import annotations

import json
from typing import Any


def render_make_result(result: dict[str, Any]) -> int:
    print(result.get("output") or json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("exit_code", 0 if result.get("ok", True) else 1))


def render_batch_result(result: dict[str, Any]) -> int:
    if report := result.get("report"):
        print(report)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else 1


def render_plan_result(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else 1
