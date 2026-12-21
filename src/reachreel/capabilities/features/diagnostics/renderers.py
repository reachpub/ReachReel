"""Localized TTY human renderers for the diagnostics feature plugin."""
from __future__ import annotations

from typing import Any


def render_status(report: dict[str, Any]) -> int:
    from reachreel.pipeline.diagnostics import format_status

    print(format_status(report))
    return 0


def render_doctor(report: dict[str, Any]) -> int:
    from reachreel.pipeline.diagnostics import format_doctor

    print(format_doctor(report))
    return 0 if report.get("ok") else 1
