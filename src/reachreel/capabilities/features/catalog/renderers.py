"""Localized TTY human renderers for the catalog feature plugin."""
from __future__ import annotations

from typing import Any


def render_scan(result: dict[str, Any]) -> int:
    print(result.get("output") or result.get("catalog_dir") or "")
    return 0


def render_pick(result: dict[str, Any]) -> int:
    if review := result.get("review"):
        print(review)
    for path in (result.get("handoff") or {}).values():
        print(path)
    return 0
