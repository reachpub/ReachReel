"""Localized TTY human renderers for the editing feature plugin."""
from __future__ import annotations

import json
from typing import Any


def render_edit(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("exit_code", 0 if result.get("ok", True) else 1))


def render_suggest_cuts(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def render_import(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("exit_code", 0 if result.get("ok", True) else 1))


def render_undo(result: dict[str, Any]) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("exit_code", 0 if result.get("ok", True) else 1))
