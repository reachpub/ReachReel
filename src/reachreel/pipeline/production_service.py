"""Pure, apcore-free application service for production workflows (make, plan, run, batch-plan)."""
from __future__ import annotations

import contextlib
import json
import re
import sys
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

from ..core.cache import video_key
from ..core.config import Settings
from ..core.util import find_ffprobe, media_filename, sha1_text
from ..domain.catalog import PickOptions
from ..i18n import t
from .batch import BatchOptions, BatchPipeline
from .catalog import VIDEO_SUFFIXES, CatalogPipeline
from .context import (
    ContextError,
    effective_overrides,
    language_overrides,
    load_settings,
    resolve_config_path,
    resolve_output_dir,
    resolve_source_context,
    resolve_workdir_context,
    studio_source,
    validate_job_paths,
)
from .diagnostics import workdir_status
from .job_settings import explicit_job_fields
from .orchestrator import (
    STAGE_ORDER,
    Pipeline,
    affected_stages,
    parse_only,
    review_stages,
    settings_changed_stages,
)
from .stage_inputs import continuation_stages

SUBTITLE_TIMING_ENGINES: dict[str, str] = {"speech": "mlx-whisper", "segments": "none"}

_VIDEO_EXT_PATTERN = "|".join(re.escape(ext.lstrip(".")) for ext in sorted(VIDEO_SUFFIXES))
_JOIN_CLIP_COLON_RE = re.compile(
    rf"^(?P<path>.+?\.(?:{_VIDEO_EXT_PATTERN})):(?P<range>.+)$",
    re.IGNORECASE,
)


def subtitle_engine(subtitle_timing: str | None, manifest: Mapping[str, Any] | None = None) -> str:
    """Resolve ASR/subtitle engine honoring explicit timing flag or saved manifest engine."""
    if subtitle_timing:
        return SUBTITLE_TIMING_ENGINES[subtitle_timing]
    return str((manifest or {}).get("subtitle_engine") or "mlx-whisper")


def production_overrides(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Translate capability input fields into Settings override keys."""
    mapping = {
        "ollama_url": "ollama_url",
        "vision_model": "vision_model",
        "vision_workers": "vision_workers",
        "vision_frames": "vision_frames_per_shot",
        "long_video_overview": "long_video_overview",
        "vision_dedup": "vision_frame_dedup",
        "shot_sensitivity": "shot_sensitivity",
        "cut_completion": "cut_completion",
        "llm_model": "llm_model",
        "narration_preset": "style_preset",
        "narration_style": "style",
        "speech_tone": "speech_tone",
        "oral_polish": "script_oral_polish",
        "video_context": "brief",
        "narration_amount": "narration_density",
        "voice": "voice",
        "voice_profile": "voice_profile",
        "voice_engine": "tts_engine",
        "voice_speed": "tts_speed",
        "voice_instructions": "tts_instruct",
        "voice_polish": "voice_polish",
        "max_speedup": "max_speedup",
        "voice_pitch": "tts_pitch",
        "voice_volume": "tts_volume",
        "qwen3_model": "qwen3_model",
        "indextts_model": "indextts_model",
        "voice_reference_audio": "tts_ref_audio",
        "voice_reference_text": "tts_ref_text",
        "tts_temperature": "tts_temperature",
        "tts_top_p": "tts_top_p",
        "tts_top_k": "tts_top_k",
        "tts_repetition_penalty": "tts_repetition_penalty",
        "tts_seed": "tts_seed",
        "tts_chunk_pause": "tts_chunk_pause_seconds",
        "subtitle_model": "subtitle_model",
        "subtitle_size": "subtitle_size",
        "subtitle_chars_per_line": "subtitle_max_chars",
        "subtitle_preset": "subtitle_preset",
        "subtitle_style": "subtitle_render",
        "subtitle_outline": "subtitle_outline",
        "subtitle_background_padding": "subtitle_box_padding",
        "subtitle_margin_bottom": "subtitle_margin_v",
        "subtitle_margin_left": "subtitle_margin_left",
        "subtitle_margin_right": "subtitle_margin_right",
        "background_music": "bgm_file",
        "background_music_dir": "bgm_dir",
        "background_music_fade_out": "bgm_fade_seconds",
        "background_music_volume": "bgm_volume",
        "background_music_reduction": "bgm_duck_db",
        "original_audio_volume": "ambient_volume",
        "original_audio_reduction": "ambient_duck_db",
        "ambient_clean": "ambient_clean",
        "loudness": "loudness",
        "height": "output_height",
        "fps": "output_fps",
        "quality": "quality",
        "workspace": "workspace",
    }
    overrides = language_overrides(inputs)
    overrides.update(
        {dest: inputs[src] for src, dest in mapping.items() if inputs.get(src) is not None}
    )
    if inputs.get("subtitle_mode") in {"always-on", "selectable"}:
        overrides["burn_subtitles"] = inputs["subtitle_mode"] == "always-on"
    return overrides


def make_job_name(
    video: Path,
    settings: Settings,
    *,
    subtitle_timing: str | None = None,
    no_bgm: bool = False,
) -> str:
    """Compute a deterministic workdir name from video identity and production recipe."""
    options = BatchOptions(subtitle_engine(subtitle_timing), None, no_bgm, True, False)
    key = sha1_text(json.dumps([str(video), video_key(video), options.recipe(settings)]))
    return media_filename(video.stem, suffix=f"_{key}")


def parse_join_clip_spec(spec: str) -> list[str]:
    """Parse a manual join clip spec such as ``clip.mp4``, ``clip.mp4:0-5``, or ``clip.mp4 0 5``."""
    raw = spec.strip()
    if not raw:
        raise ContextError("REEL_INVALID_ARGUMENT", t("batch.join_clip_fields"))
    match = _JOIN_CLIP_COLON_RE.match(raw)
    if match:
        clip_path = match.group("path").strip()
        range_part = match.group("range").strip()
        if "-" not in range_part:
            raise ContextError("REEL_INVALID_ARGUMENT", t("batch.join_clip_fields"))
        start_raw, end_raw = range_part.split("-", 1)
        start_raw = start_raw.strip()
        end_raw = end_raw.strip()
        if not start_raw or not end_raw:
            raise ContextError("REEL_INVALID_ARGUMENT", t("batch.join_clip_fields"))
        return [clip_path, start_raw, end_raw]
    parts = raw.split()
    if len(parts) == 3 and Path(parts[0]).suffix.lower() in VIDEO_SUFFIXES:
        return parts
    return [raw]


def choose_run_voice(inputs: Mapping[str, Any], settings: Settings) -> dict[str, Any]:
    """Resolve automatic voice selection for ``run`` / ``batch-plan`` without loading TTS models."""
    from ..engines.tts import select_builtin_voice, voice_metadata
    from ..prompts import text as prompt_text

    gender = inputs.get("voice_gender")
    style = inputs.get("voice_style")
    voice = inputs.get("voice")
    voice_engine = inputs.get("voice_engine")
    voice_instructions = inputs.get("voice_instructions")
    voice_speed = inputs.get("voice_speed")
    if not any((gender, style, voice, voice_engine, voice_instructions, voice_speed)):
        return {}
    if voice and gender and voice_metadata(voice)["gender"] != gender:
        raise ContextError("REEL_INVALID_ARGUMENT", t("cli.voice_gender_conflict", voice=voice))
    if (gender or style) and not voice:
        settings.voice = select_builtin_voice(settings, gender=gender, style=style)
    if style and settings.tts_engine == "qwen3" and not voice_instructions:
        settings.tts_instruct = prompt_text(settings.content_language, f"voice_delivery.{style}")
    name = settings.voice or (
        settings.resolved_say_voice() if settings.tts_engine == "say" else settings.resolved_voice()
    )
    return {
        "voiceover": {
            "engine": settings.tts_engine,
            "voice": name,
            "style": style,
            "gender": voice_metadata(name)["gender"],
        }
    }


def _compute_continuation(
    workdir: Path,
    settings: Settings,
    manifest: dict[str, Any],
    *,
    overrides: Mapping[str, Any],
    config_path: str | Path | None,
    subtitle_timing: str | None,
    no_bgm: bool,
    skip_video_check: bool,
    fail_on_warning: bool,
) -> tuple[dict[str, Any], list[str], set[str]]:
    """Shared stage-decision logic for continuing an existing job in both ``plan`` and ``make``."""
    report = workdir_status(workdir, qa_settings=settings.qa_values())
    resolved_cfg = resolve_config_path(config_path, use_installed=False)
    explicit_fields: set[str] | None = None
    if resolved_cfg is None:
        explicit_fields = set(Settings.environment_values())
        explicit_fields.update(effective_overrides(overrides).keys())
    changed_stages = settings_changed_stages(settings, manifest, explicit_fields)
    # Standalone checks record their thresholds in qa.json without rewriting the job recipe.
    changed_stages.discard("qa")
    if no_bgm and not manifest.get("no_bgm"):
        changed_stages.add("mix")
    if subtitle_timing and subtitle_engine(subtitle_timing) != (manifest.get("subtitle_engine") or "mlx-whisper"):
        changed_stages.add("subtitles")
    pending = continuation_stages(report, changed_stages, qa=not skip_video_check, strict=fail_on_warning)
    return report, pending, changed_stages


def _continue_job(
    workdir: Path,
    inputs: Mapping[str, Any],
    *,
    overrides: Mapping[str, Any],
    preview_only: bool,
) -> dict[str, Any]:
    """Continue or preview an existing job using the shared continuation planner."""
    wd, video, settings, manifest = resolve_workdir_context(
        workdir,
        config_path=inputs.get("config_path"),
        overrides=overrides,
        require_source=False,
    )
    timing = inputs.get("subtitle_timing")
    asr_engine = subtitle_engine(timing, manifest)
    bgm_file = Path(inputs["background_music"]).expanduser() if inputs.get("background_music") else None
    no_bgm = inputs.get("bgm") is False
    skip_qa = bool(inputs.get("skip_video_check"))
    qa_strict = bool(inputs.get("fail_on_warning"))

    report, pending, changed_stages = _compute_continuation(
        wd,
        settings,
        manifest,
        overrides=overrides,
        config_path=inputs.get("config_path"),
        subtitle_timing=timing,
        no_bgm=no_bgm,
        skip_video_check=skip_qa,
        fail_on_warning=qa_strict,
    )
    if not pending:
        if preview_only:
            pipeline = Pipeline(video, settings, workdir=wd, resume=True, force=False, create_dir=False)
            bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
            if bgm_source:
                pipeline.bgm_source = Path(bgm_source)
            with contextlib.redirect_stdout(sys.stderr):
                plan = pipeline.dry_run_plan(
                    [],
                    qa=not skip_qa,
                    qa_strict=qa_strict,
                    burn=settings.burn_subtitles,
                    explicit=False,
                    review=False,
                    asr_engine=asr_engine,
                    bgm_file=bgm_file,
                    no_bgm=no_bgm,
                )
            return {"ok": True, **plan}
        return {
            "ok": True,
            "exit_code": 0,
            "complete": True,
            "dry_run": False,
            "workdir": str(wd),
            "output": report["artifacts"].get("output"),
            "stages_executed": [],
            "next_stage": None,
            "next_command": None,
        }

    if any(stage in {"probe", "profile", "vlm", "mix", "render"} for stage in pending) and not video.is_file():
        raise ContextError("REEL_WORKDIR_NOT_FOUND", t("error.workdir_no_video", workdir=wd))

    pipeline = Pipeline(
        video,
        settings,
        workdir=wd,
        resume=True,
        force=False,
        expected_manifest=manifest,
        create_dir=not preview_only,
    )
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)

    if preview_only:
        with contextlib.redirect_stdout(sys.stderr):
            plan = pipeline.dry_run_plan(
                pending,
                qa=not skip_qa,
                qa_strict=qa_strict,
                burn=settings.burn_subtitles,
                explicit=False,
                review=False,
                asr_engine=asr_engine,
                bgm_file=bgm_file,
                no_bgm=no_bgm,
            )
        return {"ok": True, **plan}

    invalidated = tuple(stage for stage in affected_stages(changed_stages) if stage in pending)
    with contextlib.redirect_stdout(sys.stderr):
        out = pipeline.run(
            asr_engine=asr_engine,
            bgm_file=bgm_file,
            no_bgm=no_bgm,
            burn=settings.burn_subtitles,
            qa=not skip_qa,
            qa_strict=qa_strict,
            only=pending,
            dry_run=False,
            print_qa=False,
            force_selected=False,
            invalidate_settings_stages=invalidated,
        )
    return pipeline.run_summary(out, qa_strict=qa_strict)


def configured_video_language(config_path: Path | None) -> str | None:
    """An explicit language layer will also apply to each independent stage worker."""
    fields = Settings.config_values(config_path) if config_path else {}
    fields.update(Settings.environment_values())
    return fields.get("content_language")


def validate_video_header(source: Path) -> None:
    # Restrict imports to local containers, excluding playlists even if renamed.
    with source.open("rb") as stream:
        header = stream.read(12)
    if source.suffix.lower() in {".webm", ".mkv"}:
        valid = header.startswith(bytes.fromhex("1a45dfa3"))
    else:
        valid = header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
    if not valid:
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.invalid_video"))


def prepare_video(
    workdir: str, filename: str, content_language: str | None = None, review_script: bool = False,
    video_context: str | None = None, voice_profile: str | None = None,
    voice_engine: str | None = None, voice: str | None = None,
    narration_preset: str | None = None,
    analysis_only: bool = False, batch_id: str | None = None, no_bgm: bool = False, *, queued: bool = False,
) -> dict[str, Any]:
    """Checkpoint a single trusted upload before the serial worker takes ownership."""
    wd = Path(workdir)
    source = studio_source(wd, filename)
    validate_job_paths(wd)
    allowed = {"source", "events.jsonl"} if queued else {"source"}
    if not source.is_file() or any(child.name not in allowed for child in wd.iterdir()):
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.invalid_video"))
    validate_video_header(source)
    if content_language and configured_video_language(resolve_config_path(None)):
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.language_locked"))
    if voice_profile:
        # Explicit configuration also applies on every resumed stage.
        config = Settings.config_values(resolve_config_path(None))
        fixed = Settings.environment_values().get("voice_profile", config.get("voice_profile"))
        if fixed is not None and fixed != voice_profile:
            raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.voice_locked"))
    raw_overrides: dict[str, Any] = {
        "voice_profile": voice_profile,
        "narration_preset": narration_preset,
        "language": content_language, "workspace": str(wd.parent), "video_context": video_context,
    }
    if not voice_profile and (voice_engine or voice):
        raw_overrides["voice_profile"] = ""
        if voice_engine:
            raw_overrides["voice_engine"] = voice_engine
        if voice:
            raw_overrides["voice"] = voice
    overrides = production_overrides(raw_overrides)
    if not voice_profile and voice_engine == "say" and voice:
        overrides["say_voice"] = voice
    settings, _ = load_settings(overrides=overrides)
    pipeline = Pipeline(
        source, settings, workdir=wd, expected_manifest={}, imported_video_review=review_script,
        imported_batch_id=batch_id,
    )
    try:
        pipeline.load_video()
    except (RuntimeError, ValueError) as exc:
        if not find_ffprobe():
            raise ContextError("REEL_PREREQUISITE_MISSING", t("studio_create.missing_probe")) from exc
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.invalid_video")) from exc
    pipeline.run(only="probe", qa=False, no_bgm=no_bgm)
    if analysis_only:
        return {"ok": True, "stages": parse_only("analyze")}
    stages = [stage for stage in STAGE_ORDER if stage != "probe"]
    return {"ok": True, "stages": review_stages(stages) if review_script else stages}


def run_make(inputs: Mapping[str, Any], *, preview_only: bool) -> dict[str, Any]:
    """Execute or plan ``make`` for a single video, existing job, selection JSON, or folder."""
    source = Path(inputs["source"]).expanduser().resolve()
    is_job = source.is_dir() and any((source / name).is_file() for name in ("manifest.json", "scenes.json"))
    is_batch = (source.is_dir() and not is_job) or source.suffix.lower() == ".json"
    overrides = production_overrides(inputs)
    timing = inputs.get("subtitle_timing")
    bgm_file = Path(inputs["background_music"]).expanduser() if inputs.get("background_music") else None
    no_bgm = inputs.get("bgm") is False

    explicit_stages = any((
        inputs.get("only"),
        inputs.get("review_script"),
        inputs.get("prepare_post"),
        inputs.get("rebuild"),
        inputs.get("redo_scenes_and_script"),
    ))

    if is_batch:
        if explicit_stages:
            raise ContextError("REEL_INVALID_ARGUMENT", t("cli.make_one_options"))
        if source.is_dir() and ((source / "catalog.json").is_file() or (source / "batch.json").is_file()):
            raise ContextError("REEL_INVALID_ARGUMENT", t("cli.make_artifact_folder", path=source))
        settings, _ = load_settings(config_path=inputs.get("config_path"), overrides=overrides, use_installed=True)
        batch = BatchPipeline(
            source,
            settings,
            source_root=Path(inputs["source_root"]).expanduser() if inputs.get("source_root") else None,
            keep_clips=inputs.get("keep_clips"),
            explicit_fields=explicit_job_fields(inputs.get("config_path"), overrides),
        )
        out_dir = resolve_output_dir(settings, batch.directory_name, preview_only=preview_only)
        opts = BatchOptions(
            asr_engine=subtitle_engine(timing),
            bgm_file=bgm_file,
            no_bgm=no_bgm,
            qa=not inputs.get("skip_video_check"),
            qa_strict=bool(inputs.get("fail_on_warning")),
        )
        with contextlib.redirect_stdout(sys.stderr):
            return batch.run(out_dir, opts, dry_run=preview_only)

    if inputs.get("source_root") is not None or inputs.get("keep_clips") is not None:
        raise ContextError("REEL_INVALID_ARGUMENT", t("cli.make_selection_options"))

    if is_job and not explicit_stages:
        if inputs.get("workspace") is not None:
            raise ContextError("REEL_INVALID_ARGUMENT", t("output.work_root_existing_job"))
        validate_job_paths(source)
        return _continue_job(source, inputs, overrides=overrides, preview_only=preview_only)

    try:
        only = parse_only(inputs.get("only"))
    except ValueError as exc:
        raise ContextError("REEL_INVALID_ARGUMENT", str(exc)) from exc
    if inputs.get("review_script") and only is not None and "script" not in only:
        raise ContextError("REEL_INVALID_ARGUMENT", t("error.review_script_needs_script"))

    job_namer = partial(make_job_name, subtitle_timing=timing, no_bgm=no_bgm)
    workdir, video, settings, manifest = resolve_source_context(
        source,
        config_path=inputs.get("config_path"),
        overrides=overrides,
        workspace_override=inputs.get("workspace"),
        name_fn=job_namer,
        preview_only=preview_only,
        require_source=not is_job,
    )
    if manifest and not explicit_stages:
        return _continue_job(workdir, inputs, overrides=overrides, preview_only=preview_only)

    pipeline = Pipeline(
        video,
        settings,
        workdir=workdir,
        resume=not inputs.get("redo_scenes_and_script"),
        force=bool(inputs.get("rebuild")),
        expected_manifest=manifest,
        create_dir=not preview_only,
    )
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    asr_engine = subtitle_engine(timing, manifest)

    if preview_only:
        selected = review_stages(only or list(STAGE_ORDER)) if inputs.get("review_script") else only
        with contextlib.redirect_stdout(sys.stderr):
            plan = pipeline.dry_run_plan(
                selected,
                qa=not inputs.get("skip_video_check"),
                qa_strict=bool(inputs.get("fail_on_warning")),
                burn=settings.burn_subtitles,
                explicit=only is not None,
                review=bool(inputs.get("review_script")),
                asr_engine=asr_engine,
                bgm_file=bgm_file,
                no_bgm=no_bgm,
                package=bool(inputs.get("prepare_post")),
            )
        return {"ok": True, **plan}

    # Explicit make requests can set options for later stages, e.g. --only probe --voice-speed 1.5.
    changes: set[str] = set()
    if manifest and (only or inputs.get("review_script")):
        resolved_cfg = resolve_config_path(inputs.get("config_path"), use_installed=False)
        explicit_fields: set[str] | None = None
        if resolved_cfg is None:
            explicit_fields = set(Settings.environment_values())
            explicit_fields.update(effective_overrides(overrides).keys())
        changes = settings_changed_stages(settings, manifest, explicit_fields)
        changes.discard("qa")
        if no_bgm and not manifest.get("no_bgm"):
            changes.add("mix")
        if timing and subtitle_engine(timing) != (manifest.get("subtitle_engine") or "mlx-whisper"):
            changes.add("subtitles")
    with contextlib.redirect_stdout(sys.stderr):
        out = pipeline.run(
            asr_engine=asr_engine,
            bgm_file=bgm_file,
            no_bgm=no_bgm,
            burn=settings.burn_subtitles,
            invalidate_settings_stages=tuple(affected_stages(changes)),
            qa=not inputs.get("skip_video_check"),
            qa_strict=bool(inputs.get("fail_on_warning")),
            only=only,
            dry_run=False,
            review_script=bool(inputs.get("review_script")),
            package=bool(inputs.get("prepare_post")),
            print_qa=False,
        )
    return pipeline.run_summary(
        out,
        review_script=bool(inputs.get("review_script")),
        qa_strict=bool(inputs.get("fail_on_warning")),
    )


def run_batch(inputs: Mapping[str, Any], *, preview_only: bool) -> dict[str, Any]:
    """Execute or plan automatic folder production (``run`` / ``batch-plan``)."""
    from ..media.assembly import JoinDetail

    source = Path(inputs["source_dir"]).expanduser().resolve()
    if not source.is_dir() or any(
        (source / name).is_file() for name in ("manifest.json", "scenes.json", "catalog.json", "batch.json")
    ):
        code = "REEL_SOURCE_NOT_FOUND" if not source.exists() else "REEL_INVALID_ARGUMENT"
        raise ContextError(code, t("cli.run_source", path=source))

    top = inputs.get("top")
    if top is not None and top < 1:
        raise ContextError("REEL_INVALID_ARGUMENT", t("catalog.invalid_top"))

    raw_join_clips = inputs.get("join_clips") or []
    manual = [parse_join_clip_spec(spec) for spec in raw_join_clips] or None
    auto_join = bool(inputs.get("auto_join"))
    if manual and auto_join:
        raise ContextError("REEL_INVALID_ARGUMENT", t("cli.join_pick_options"))
    if manual and (
        inputs.get("basic")
        or (inputs.get("theme") or "").strip()
        or top is not None
        or inputs.get("preset", "broll") != "broll"
    ):
        raise ContextError("REEL_INVALID_ARGUMENT", t("cli.join_pick_options"))

    edit_only = bool(inputs.get("edit_only"))
    preview_joins = bool(inputs.get("preview_joins"))
    if edit_only and preview_joins:
        raise ContextError("REEL_INVALID_ARGUMENT", "Cannot combine --edit-only and --preview-joins.")
    join_fade = float(inputs.get("join_audio_fade") or 0.0)
    if (preview_joins or join_fade) and not (auto_join or manual):
        raise ContextError("REEL_INVALID_ARGUMENT", t("cli.join_mode_required"))
    if not 0.0 <= join_fade <= 1.0:
        raise ContextError("REEL_INVALID_ARGUMENT", t("batch.join_fade_bounds"))

    raw_details = inputs.get("join_details") or []
    details: tuple[JoinDetail, ...] = ()
    if raw_details:
        if not manual:
            raise ContextError("REEL_INVALID_ARGUMENT", t("cli.join_detail_manual"))
        details = tuple(
            JoinDetail(
                int(item["join"] if isinstance(item, Mapping) else item.join),
                float(item["x"] if isinstance(item, Mapping) else item.x),
                float(item["y"] if isinstance(item, Mapping) else item.y),
                float(item["zoom"] if isinstance(item, Mapping) else item.zoom),
                float(item["seconds"] if isinstance(item, Mapping) else item.seconds),
            )
            for item in raw_details
        )
        for detail in details:
            detail.validate(len(manual))
        if len({detail.join for detail in details}) != len(details):
            raise ContextError("REEL_INVALID_ARGUMENT", t("cli.join_detail_repeat"))

    overrides = production_overrides(inputs)
    settings, _ = load_settings(config_path=inputs.get("config_path"), overrides=overrides, use_installed=True)
    artifacts: dict[str, Any] = {}
    if not (edit_only or preview_joins):
        artifacts.update(choose_run_voice(inputs, settings))

    selection_source = source
    preview_selection = None
    if not manual:
        name = source.name or "root"
        catalog_dir = resolve_output_dir(settings, Path("catalogs") / name, preview_only=preview_only)
        catalog = CatalogPipeline(catalog_dir, settings)
        pick = PickOptions(
            theme=str(inputs.get("theme") or "").strip(),
            preset=str(inputs.get("preset") or "broll"),
            best_per_group=True,
            top=top,
        )
        selection_name = "automatic"
        production = "preview_joins" if preview_joins else "edit_only" if edit_only else "make"
        actions = ["scan", "pick", *(["join"] if auto_join else []), production]
        cached = (
            catalog.preview_pick(pick, name=selection_name, source_root=source)
            if (preview_only and auto_join)
            else None
        )
        if preview_only and cached is None:
            plan: dict[str, Any] = {
                "ok": True,
                "dry_run": True,
                "source": str(source),
                "catalog_dir": str(catalog_dir),
                "actions": actions,
                **artifacts,
            }
            if auto_join:
                plan["grouping_status"] = "scan_required"
            return plan
        if cached is not None:
            selection_source, preview_selection = cached
            artifacts.update(catalog_dir=str(catalog_dir), actions=actions, grouping_status="cached_preview")
        else:
            with contextlib.redirect_stdout(sys.stderr):
                catalog.scan(
                    source,
                    tier0_only=bool(inputs.get("basic"))
                    or (edit_only and not auto_join and not str(inputs.get("theme") or "").strip()),
                )
                selection = catalog.pick(pick, name=selection_name)
            if not selection["count"]:
                raise ContextError("REEL_STAGE_FAILED", t("cli.run_empty", review=selection["review"]))
            artifacts.update(
                catalog_dir=str(catalog_dir),
                selection=selection["output"],
                review=selection["review"],
            )
            selection_source = Path(selection["output"])

    batch = BatchPipeline(
        selection_source,
        settings,
        auto_join=auto_join,
        join_clips=manual,
        preview_selection=preview_selection,
        explicit_fields=explicit_job_fields(inputs.get("config_path"), overrides),
    )
    directory = batch.directory_name
    if edit_only or preview_joins:
        directory = directory.with_name(directory.name + ("-previews" if preview_joins else "-edit-only"))
    out_dir = resolve_output_dir(settings, directory, preview_only=preview_only)
    opts = BatchOptions(
        asr_engine=subtitle_engine(inputs.get("subtitle_timing")),
        bgm_file=None,
        no_bgm=False,
        qa=not inputs.get("skip_video_check"),
        qa_strict=bool(inputs.get("fail_on_warning")),
        edit_only=edit_only,
        preview_joins=preview_joins,
        join_audio_fade=join_fade,
        join_details=details,
    )
    with contextlib.redirect_stdout(sys.stderr):
        result = batch.run(out_dir, opts, dry_run=preview_only)
    return {**artifacts, **result}
