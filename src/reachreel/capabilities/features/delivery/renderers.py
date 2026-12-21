"""Localized TTY human renderers for the delivery feature plugin."""
from __future__ import annotations

from typing import Any


def render_prepare_post(result: dict[str, Any]) -> int:
    print(result.get("metadata") or "")
    return 0


def render_export(result: dict[str, Any]) -> int:
    print(result.get("output") or "")
    return 0


def render_evidence(result: dict[str, Any]) -> int:
    print(result.get("index") or "")
    return 0


def render_licenses(result: dict[str, Any]) -> int:
    print(result.get("output") or "")
    return 0
