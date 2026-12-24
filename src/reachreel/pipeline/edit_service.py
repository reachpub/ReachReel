"""Pure, apcore-free application service for editing, importing, undo, and auditioning."""
from __future__ import annotations

import contextlib
import json
import secrets
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.cache import tts_cache_dir
from ..core.util import atomic_write_json
from ..domain.cuts import parse_ranges, parse_timestamp
from ..domain.models import load_narration_segments
from ..i18n import t
from .context import (
    MANIFEST_SCHEMA_VERSION,
    ContextError,
    read_manifest_for_update,
    resolve_workdir_context,
    saved_job_settings,
    workdir_write_lock,
)
from .diagnostics import _read_dict_json, workdir_status
from .job_settings import (
    EDITABLE_SETTING_NAMES,
    EDITABLE_SETTINGS,
    editable_changes,
    previous_mix_loudness,
    studio_overrides,
    validate_setting,
)
from .orchestrator import Pipeline
from .production_service import subtitle_engine
from .stage_inputs import affected_stages, continuation_stages


def update_settings(
    workdir: Path, changes: Mapping[str, Any], *, expected: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a strict settings patch and invalidate the affected stage inputs."""
    if not changes or not changes.keys() <= EDITABLE_SETTING_NAMES:
        raise ValueError(t("studio_settings.unsupported"))
    updated = {key: validate_setting(key, value) for key, value in changes.items()}
    configured = studio_overrides()
    for key in updated.keys() & configured.keys():
        if updated[key] != configured[key]:
            raise ValueError(t("studio_settings.configured", field=key))
    with workdir_write_lock(workdir):
        path = workdir / "manifest.json"
        manifest = read_manifest_for_update(workdir, initialize=True)
        assert manifest is not None
        if expected is not None:
            current = saved_job_settings(manifest)
            if expected.keys() != updated.keys() or any(current.get(k) != v for k, v in expected.items()):
                raise ValueError(t("studio_settings.changed"))
        snapshot = manifest.setdefault("settings_snapshot", {})
        render = manifest.get("render_settings", {})
        inputs = manifest.setdefault("artifact_inputs", {})
        stages = {EDITABLE_SETTINGS[key][1] for key in updated}
        if not all(isinstance(item, dict) for item in (snapshot, render, inputs)) or any(
            not isinstance(inputs.get(stage, {}), dict) for stage in stages
        ):
            raise ValueError(t("studio_settings.invalid_manifest"))
        if "loudness" in updated and "mix_loudness" not in manifest and (workdir / "mix.wav").is_file():
            manifest["mix_loudness"] = previous_mix_loudness(manifest)
        snapshot.update(updated)
        # Legacy readers prefer render_settings over a partial snapshot.
        if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
            render.update({key: value for key, value in updated.items() if key in render})
        revision = secrets.token_hex(6)
        for stage in stages:
            inputs.setdefault(stage, {})["studio_settings_rev"] = revision
        atomic_write_json(path, manifest)
    return {"ok": True, "updated": updated}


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
    wd, video, settings, manifest = resolve_workdir_context(
        workdir, config_path=config_path, require_source=False,
    )
    status = workdir_status(wd, qa_settings=settings.qa_values())
    changed = editable_changes(manifest, studio_overrides(config_path))
    pending = continuation_stages(status, changed, qa=not skip_video_check, strict=fail_on_warning)
    if not pending:
        return {
            "executed": [],
            "stages_executed": [],
            "output": status["artifacts"].get("output"),
            "exit_code": 0,
        }, 0

    needs_source = any(stage in {"probe", "profile", "vlm", "mix", "render"} for stage in pending)
    if needs_source and not video.is_file():
        raise ContextError("REEL_WORKDIR_NOT_FOUND", t("error.workdir_no_video", workdir=wd))
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=wd, resume=True, force=False, create_dir=True)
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
            invalidate_settings_stages=tuple(affected_stages(changed)),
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
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, resume=True, force=False, create_dir=False)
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
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, resume=True, force=False, create_dir=False)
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
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, resume=True, force=False, create_dir=False)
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
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, resume=True, force=False, create_dir=False)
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
    with workdir_write_lock(Path(inputs["workdir"]).expanduser().resolve()):
        return _audition_segment_locked(inputs)


def _audition_segment_locked(inputs: Mapping[str, Any]) -> dict[str, Any]:
    from ..engines.tts import synthesize_segments

    seg_id = int(inputs["segment_id"])
    workdir, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"],
        config_path=inputs.get("config_path"),
        require_source=False,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=workdir, resume=True, force=False, create_dir=False)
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


def studio_cuts(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the verified proposal in the job, never accept a browser path or cut coordinates."""
    wd, video, settings, manifest = resolve_workdir_context(
        inputs["workdir"], config_path=inputs.get("config_path"), require_source=True,
    )
    pipeline = Pipeline(video, settings, expected_manifest=manifest, workdir=wd, resume=True, create_dir=False)
    operation = inputs["operation"]
    if operation == "suggest":
        return pipeline.save_cut_preview()
    saved = manifest.get("studio_cut_preview") or {}
    preview = saved.get("preview")
    ids = inputs.get("selection") or []
    if not preview or not ids or not saved.get("revision") or inputs.get("revision") != saved["revision"]:
        raise ValueError(t("studio_create.tool_changed"))
    if operation == "evidence" and len(ids) == 1:
        return pipeline.export_cut_review(preview, ids[0])
    if operation != "apply":
        raise ValueError(t("studio_create.tool_changed"))
    return {**pipeline.tune(cut_preview=preview, accepted_cut_ids=ids), "ok": True}
