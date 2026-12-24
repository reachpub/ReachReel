"""Pure, apcore-free application service for delivery workflows (prepare-post, export, evidence, licenses)."""
from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.util import read_json
from .context import ContextError, language_overrides, resolve_workdir_context
from .orchestrator import Pipeline


def prepare_post_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Draft publishing title options, description, and cover still from a job."""
    overrides = {
        **language_overrides(inputs),
        **{
            k: v
            for k, v in {
                "ollama_url": inputs.get("ollama_url"),
                "llm_model": inputs.get("llm_model"),
                "brief": inputs.get("video_context"),
            }.items()
            if v is not None
        },
    }
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        overrides=overrides,
        require_source=True,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, create_dir=False)
    with contextlib.redirect_stdout(sys.stderr):
        report = pipeline.export_publishing_package()
    return {"ok": True, **report}


def export_edit_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Export an NLE editing handoff bundle (XML/FCPXML + media + subtitles)."""
    overrides = {"output_fps": inputs["fps"]} if inputs.get("fps") is not None else None
    video_format = inputs.get("video_format") or "mp4"
    narration_mode = "segments" if inputs.get("split_narration") else "track"
    dest = Path(inputs["output_dir"]).expanduser() if inputs.get("output_dir") else None
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        overrides=overrides,
        require_source=True,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, create_dir=False)
    with contextlib.redirect_stdout(sys.stderr):
        out = pipeline.export_edit(
            destination=dest,
            video_format=video_format,
            narration_mode=narration_mode,
            overwrite=bool(inputs.get("overwrite")),
        )
    return {
        "ok": True,
        "workdir": str(workdir),
        "output": str(out),
        "video_format": video_format,
        "narration_mode": narration_mode,
    }


def export_evidence_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Export visual evidence frames and index for scenes, proposed cuts, or rendered cuts."""
    mode = inputs.get("mode") or "scene"
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=True,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, create_dir=False)
    with contextlib.redirect_stdout(sys.stderr):
        if mode == "cut":
            if not inputs.get("cut_suggestions_path") or not inputs.get("cut_id"):
                raise ContextError("REEL_INVALID_ARGUMENT", "mode=cut requires cut_suggestions_path and cut_id.")
            preview = json.loads(Path(inputs["cut_suggestions_path"]).read_text(encoding="utf-8"))
            report = pipeline.export_cut_review(preview, inputs["cut_id"])
        elif mode == "rendered_cuts":
            report = pipeline.export_rendered_cut_review()
        else:
            if inputs.get("scene") is None:
                raise ContextError("REEL_INVALID_ARGUMENT", "mode=scene requires scene id.")
            report = pipeline.export_evidence(int(inputs["scene"]))
    return {"ok": True, **report}


def write_licenses_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Write a markdown summary of background music license metadata for a job."""
    from ..media.audio import bgm_license_markdown

    workdir = Path(inputs["workdir"]).expanduser().resolve()
    if not workdir.is_dir():
        raise ContextError("REEL_WORKDIR_NOT_FOUND", f"Work directory not found: {workdir}")
    manifest = read_json(workdir / "manifest.json", {}) or {}
    metadata = manifest.get("bgm_metadata")
    entries = [metadata] if isinstance(metadata, dict) and metadata else []
    out = Path(inputs["output_path"]).expanduser() if inputs.get("output_path") else workdir / "licenses.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bgm_license_markdown(entries), encoding="utf-8")
    return {"ok": True, "workdir": str(workdir), "output": str(out), "tracks": entries}
