"""Localized TTY human renderers for the stages feature plugin."""
from __future__ import annotations

from typing import Any


def render_stage_output(result: dict[str, Any]) -> int:
    output = result.get("output") or result.get("workdir") or ""
    if result.get("stage") == "render" and "burned_subtitles" in result:
        print(f"{output} (burned={result['burned_subtitles']})")
    else:
        print(output)
    return 0


def render_check_video(result: dict[str, Any]) -> int:
    from reachreel.pipeline.qa import QAReport, print_report

    if "checks" in result and "summary" in result:
        print_report(QAReport.from_dict(result))
    else:
        print(result.get("output") or result.get("workdir") or "")
    summary = result.get("summary") or {}
    return int(summary.get("exit_code", 0 if result.get("ok", True) else 1))
