"""Pure, apcore-free application service for editing, importing, undo, and auditioning."""
from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.cache import tts_cache_dir
from ..domain.cuts import parse_ranges, parse_timestamp
from ..domain.models import load_narration_segments
from ..i18n import t
from .context import ContextError, resolve_workdir_context
from .diagnostics import _read_dict_json, workdir_status
from .orchestrator import Pipeline
from .production_service import subtitle_engine


def parse_segment_audio(raw_items: list[str]) -> list[tuple[int, Path]]:
    """Parse repeatable ``ID=PATH`` per-segment audio override specifications."""
    parsed: list[tuple[int, Path]] = []
    for item in raw_items:
        if "=" not in item:
            raise ContextError("REEL_INVALID_ARGUMENT", t("error.import_segment_audio_format", value=item))
        raw_id, raw_path = item.split("=", 1)
        id_part = raw_id.strip()
        path_part = raw_path.strip()
        if not id_part.isdigit() or not path_part:
            raise ContextError("REEL_INVALID_ARGUMENT", t("error.import_segment_audio_format", value=item))
        parsed.append((int(id_part), Path(path_part).expanduser()))
    return parsed


def apply_pending_stages(
    workdir: Path,
    *,
    config_path: str | Path | None = None,
    subtitle_timing: str | None = None,
    skip_video_check: bool = False,
    fail_on_warning: bool = False,
) -> tuple[dict[str, Any], int]:
    """Run pending or stale stages after saving an edit or import without overwriting edits."""
    status = workdir_status(workdir)
    pending = list(status.get("pending_stages") or [])
    if skip_video_check:
        pending = [stage for stage in pending if stage != "qa"]
    if not pending:
        return {
            "executed": [],
            "stages_executed": [],
            "output": status["artifacts"].get("output"),
            "exit_code": 0,
        }, 0

    needs_source = any(stage in {"probe", "profile", "vlm", "mix", "render"} for stage in pending)
    wd, video, settings, manifest = resolve_workdir_context(
        workdir,
        config_path=config_path,
        require_source=needs_source,
    )
    pipeline = Pipeline(video, settings, workdir=wd, resume=True, force=False, create_dir=True)
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    asr_engine = subtitle_engine(subtitle_timing, manifest)
    with contextlib.redirect_stdout(sys.stderr):
        out = pipeline.run(
            asr_engine=asr_engine,
            burn=settings.burn_subtitles,
            qa=not skip_video_check,
            qa_strict=fail_on_warning,
            only=pending,
            print_qa=False,
            force_selected=False,
        )
    summary = pipeline.run_summary(out, qa_strict=fail_on_warning)
    return summary, int(summary["exit_code"])


def edit_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Edit narration segments, delivery overrides, or video cuts in a job."""
    preview_only = bool(inputs.get("preview_only"))
    update_video = bool(inputs.get("update_video")) and not preview_only
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False, create_dir=False)
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    raw_start = inputs.get("segment_start")
    start_val: float | str | None = None
    if raw_start is not None:
        start_val = "auto" if str(raw_start).strip().lower() == "auto" else parse_timestamp(str(raw_start))
    cut_ranges = parse_ranges(inputs["remove_ranges"]) if inputs.get("remove_ranges") else None
    keep_ranges = parse_ranges(inputs["keep_ranges"]) if inputs.get("keep_ranges") else None
    sug_path = inputs.get("cut_suggestions_path")
    cut_preview = json.loads(Path(sug_path).read_text(encoding="utf-8")) if sug_path else None
    result = pipeline.tune(
        segment_id=inputs.get("segment_id"),
        text=inputs.get("text"),
        voice=inputs.get("voice"),
        instruct=inputs.get("voice_instructions"),
        speed=inputs.get("voice_speed"),
        start=start_val,
        gain_db=inputs.get("voice_volume_db"),
        enabled=inputs.get("enabled"),
        clear_audio_override=bool(inputs.get("use_generated_voiceover")),
        cut_ranges=cut_ranges,
        keep_ranges=keep_ranges,
        reset_cuts=bool(inputs.get("reset_cuts")),
        trim_black=bool(inputs.get("trim_black_edges")),
        cut_preview=cut_preview,
        accepted_cut_ids=inputs.get("accept_cuts") or None,
        undo=False,
        dry_run=preview_only,
    )
    if update_video:
        run_result, exit_code = apply_pending_stages(
            workdir,
            config_path=inputs.get("config_path"),
            subtitle_timing=inputs.get("subtitle_timing"),
            skip_video_check=bool(inputs.get("skip_video_check")),
            fail_on_warning=bool(inputs.get("fail_on_warning")),
        )
        result["apply"] = run_result
        result["exit_code"] = exit_code
        result["ok"] = exit_code == 0
    else:
        result.setdefault("ok", True)
    return result


def suggest_cuts_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Analyze a job and propose read-only cut suggestions."""
    workdir, video, settings, _ = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False, create_dir=False)
    preview = pipeline.suggest_cuts()
    return {"ok": True, **preview}


def import_artifacts_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Import edited scripts, subtitles, audio tracks, cuts, or timeline into a job."""
    preview_only = bool(inputs.get("preview_only"))
    update_video = bool(inputs.get("update_video")) and not preview_only
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False, create_dir=False)
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    seg_audio = parse_segment_audio(list(inputs.get("segment_audio") or []))
    result = pipeline.import_artifacts(
        script_file=Path(inputs["script_path"]).expanduser() if inputs.get("script_path") else None,
        subtitles_file=Path(inputs["subtitles_path"]).expanduser() if inputs.get("subtitles_path") else None,
        narration_file=Path(inputs["narration_audio_path"]).expanduser() if inputs.get("narration_audio_path") else None,
        segment_audio=seg_audio or None,
        bgm_file=Path(inputs["background_music_path"]).expanduser() if inputs.get("background_music_path") else None,
        cuts_file=Path(inputs["cut_list_path"]).expanduser() if inputs.get("cut_list_path") else None,
        timeline_file=Path(inputs["timeline_path"]).expanduser() if inputs.get("timeline_path") else None,
        dry_run=preview_only,
    )
    if update_video:
        run_result, exit_code = apply_pending_stages(
            workdir,
            config_path=inputs.get("config_path"),
            subtitle_timing=inputs.get("subtitle_timing"),
            skip_video_check=bool(inputs.get("skip_video_check")),
            fail_on_warning=bool(inputs.get("fail_on_warning")),
        )
        result["apply"] = run_result
        result["exit_code"] = exit_code
        result["ok"] = exit_code == 0
    else:
        result.setdefault("ok", True)
    return result


def undo_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Undo the most recent edit or import snapshot for a job."""
    preview_only = bool(inputs.get("preview_only"))
    update_video = bool(inputs.get("update_video")) and not preview_only
    workdir, video, settings, _ = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False, create_dir=False)
    result = pipeline.undo_last_edit(dry_run=preview_only)
    if update_video:
        run_result, exit_code = apply_pending_stages(
            workdir,
            config_path=inputs.get("config_path"),
            subtitle_timing=inputs.get("subtitle_timing"),
            skip_video_check=bool(inputs.get("skip_video_check")),
            fail_on_warning=bool(inputs.get("fail_on_warning")),
        )
        result["apply"] = run_result
        result["exit_code"] = exit_code
        result["ok"] = exit_code == 0
    else:
        result.setdefault("ok", True)
    return result


def audition_segment_job(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Synthesize a single enabled narration segment for Studio audition."""
    from ..engines.tts import synthesize_segments

    seg_id = int(inputs["segment_id"])
    workdir, video, settings, _ = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False, create_dir=False)
    segments = load_narration_segments(_read_dict_json(workdir / "script.json"))
    found = next(((idx, seg) for idx, seg in enumerate(segments, start=1) if seg.id == seg_id), None)
    if found is None:
        raise ContextError("REEL_INVALID_ARGUMENT", f"Segment {seg_id} not found.")
    seg_index, target = found
    if not target.enabled:
        raise ContextError("REEL_INVALID_ARGUMENT", f"Segment {seg_id} is disabled; enable it before auditioning.")
    shared_dir = tts_cache_dir(pipeline.shared_cache_root) if pipeline.shared_cache_root is not None else None
    with contextlib.redirect_stdout(sys.stderr):
        synthesize_segments(
            [target],
            pipeline.tts_dir,
            pipeline.settings,
            speed=pipeline.settings.tts_speed,
            force=bool(inputs.get("force")),
            shared_dir=shared_dir,
            workdir=workdir,
            start_index=seg_index,
        )
    audio_path = Path(target.audio_path).resolve()
    if not audio_path.is_file() or not audio_path.is_relative_to(workdir.resolve()):
        raise ContextError("REEL_STAGE_FAILED", "Segment synthesis produced no readable audio file.")
    rel = audio_path.relative_to(workdir.resolve()).as_posix()
    return {
        "ok": True,
        "segment_id": seg_id,
        "duration": round(target.duration, 3),
        "relative_audio_path": rel,
    }
