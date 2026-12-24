"""Localized TTY human renderers for the editing feature plugin."""
from __future__ import annotations

import json
from typing import Any

from ...outcomes import result_exit_code


def render_edit(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)


def render_suggest_cuts(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)


def render_import(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)


def render_undo(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result_exit_code(result)
