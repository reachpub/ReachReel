"""Localized TTY human renderers for the production feature plugin."""
from __future__ import annotations

import json
from typing import Any

from ...outcomes import result_exit_code


def render_make_result(result: dict[str, Any]) -> int:
    print(result.get("output") or json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)


def render_batch_result(result: dict[str, Any]) -> int:
    if report := result.get("report"):
        print(report)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)


def render_plan_result(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)
