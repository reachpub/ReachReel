"""Pure, apcore-free diagnostics and workdir status reporting."""
from __future__ import annotations

import json
import os
import shlex
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..core.config import Settings, public_ollama_url
from ..core.util import (
    ffmpeg_bin,
    ffmpeg_full,
    find_ffmpeg,
    find_ffprobe,
    host_platform,
    pad_display,
    platform_supported,
    read_json,
    sha1_text,
)
from ..domain.cuts import load_cuts
from ..domain.models import NarrationSegment
from ..domain.models import load_narration_segments as _load_segments
from ..i18n import t
from .context import job_video, validate_job_paths
from .job_settings import editable_changes
from .stage_inputs import (
    STAGE_COMMANDS,
    STAGE_ORDER,
    StageInputs,
    affected_stages,
    is_empty_timeline,
    narration_status_text,
    script_narration_status,
    stage_label,
    stage_name,
)

STATUS_ARTIFACT_FILES = (
    "profile.json", "script.json", "timeline.json", "qa.json", "cuts.json", "subtitles.srt",
)


def _data_key(value: Any) -> str:
    return sha1_text(json.dumps(value, ensure_ascii=False, sort_keys=True))


def _read_dict_json(path: Path) -> dict[str, Any]:
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def _timeline_is_ready(data: Any, segments: list[NarrationSegment], *, narration_omitted: bool) -> bool:
    if segments:
        return any(segment.audio_path for segment in segments) or not any(segment.enabled for segment in segments)
    return narration_omitted and is_empty_timeline(data)


def _qa_summary(value: Any) -> dict[str, Any] | None:
    """Accept both historical nested summaries and direct manifest snapshots."""
    if not isinstance(value, dict):
        return None
    summary = value.get("summary", value)
    if not isinstance(summary, dict) or any(
        type(summary.get(key)) is not int or summary[key] < 0 for key in ("pass", "warn", "fail")
    ):
        return None
    status = "fail" if summary["fail"] else "warn" if summary["warn"] else "pass"
    if value.get("status", status) != status or summary.get("status", status) != status:
        return None
    strict = summary.get("strict", False)
    if type(strict) is not bool:
        return None
    expected = int(status == "fail" or (strict and status == "warn"))
    code = summary.get("exit_code", expected)
    if type(code) is not int or code != expected:
        return None
    return summary


def qa_report_summary(report: dict[str, Any]) -> dict[str, Any] | None:
    """Require the published counters and individual check results to agree."""
    summary = _qa_summary(report.get("summary"))
    checks = report.get("checks")
    if summary is None or summary is not report["summary"] or not isinstance(checks, list) or not checks:
        return None
    counts = dict.fromkeys(("pass", "warn", "fail"), 0)
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get("id"), str) or not check["id"]
                or not isinstance(check.get("message"), str) or not isinstance(check.get("details", {}), dict)
                or not isinstance(check.get("status"), str) or check["status"] not in counts):
            return None
        counts[check["status"]] += 1
    return summary if all(summary[key] == count for key, count in counts.items()) else None


def _thresholds_match(report: dict[str, Any], manifest: dict[str, Any], overrides: dict[str, Any]) -> bool:
    from .qa import QAThresholds

    saved = manifest.get("settings_snapshot")
    values = {**(saved if isinstance(saved, dict) else {}), **overrides}
    expected = QAThresholds.from_settings(values)
    recorded = report.get("thresholds")
    # Older reports without threshold metadata can only attest to the default policy.
    if recorded is None or recorded == {}:
        return expected == QAThresholds()
    return recorded == asdict(expected)


def workdir_status(
    workdir: Path, *, configured: dict[str, Any] | None = None, qa_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect a work directory's stages, artifacts, staleness, and next step."""
    workdir = workdir.expanduser().resolve()
    validate_job_paths(workdir, *STATUS_ARTIFACT_FILES)
    manifest = _read_dict_json(workdir / "manifest.json")
    scenes_data = _read_dict_json(workdir / "scenes.json")
    profile_data = _read_dict_json(workdir / "profile.json")
    script_data = _read_dict_json(workdir / "script.json")
    timeline_data = _read_dict_json(workdir / "timeline.json")
    qa_data = _read_dict_json(workdir / "qa.json")
    qa_summary = qa_report_summary(qa_data)

    video_info = job_video(workdir, manifest, scenes_data)
    video_path_str = str(video_info.get("path") or "")
    video_path = Path(video_path_str) if video_path_str else None
    source_exists = bool(video_path and video_path.is_file())

    stage_inputs = StageInputs(workdir, video_path)
    output = stage_inputs.artifact_path("render", manifest)
    output_exists = output.is_file() and output.resolve().is_relative_to(workdir)
    artifact_inputs = manifest.get("artifact_inputs")
    if not isinstance(artifact_inputs, dict):
        artifact_inputs = {}

    scenes_path = workdir / "scenes.json"
    scenes_list = scenes_data.get("scenes") if isinstance(scenes_data.get("scenes"), list) else []
    vlm_done = (
        scenes_path.is_file()
        and bool(scenes_list)
        and (
            "vlm" in artifact_inputs
            or (workdir / "vlm_cache.json").is_file()
            or any(isinstance(scene, dict) and scene.get("summary") for scene in scenes_list)
        )
    )

    script_segments = _load_segments(script_data)
    omission = script_narration_status(script_data)
    narration_omitted = omission is not None
    generation = script_data.get("generation")
    script_edited = bool(
        script_segments
        and isinstance(generation, dict)
        and generation
        and generation.get("segments_key")
        != _data_key([segment.to_dict() for segment in script_segments])
    )

    timeline_segments = _load_segments(timeline_data)
    tts_done = (
        (workdir / "timeline.json").is_file()
        and (workdir / "narration.wav").is_file()
        and _timeline_is_ready(timeline_data, timeline_segments, narration_omitted=narration_omitted)
    )

    pending = manifest.get("pending_settings_stages")
    pending_settings = {s for s in pending if isinstance(s, str)} if isinstance(pending, list) else set()
    pending_settings.update(affected_stages(editable_changes(manifest, configured or {})))
    stage_statuses: dict[str, str] = {}
    stage_entries: list[dict[str, Any]] = []
    for stage in STAGE_ORDER:
        artifact_path = output if stage == "render" else stage_inputs.artifact_path(stage)
        if stage == "probe":
            exists = bool(video_path_str)
            status = "ok" if exists else "missing"
            if not artifact_path.is_file() and scenes_path.is_file():
                artifact_path = scenes_path
        elif stage == "profile":
            # A recorded "unavailable" answer still completes the stage: the
            # script then writes from per-shot evidence alone, as it did before
            # whole-video analysis existed.
            exists = bool(profile_data.get("profile")) or profile_data.get("status") == "unavailable"
            if not exists:
                status = "missing"
            elif stage_inputs.first_stale(manifest, ("profile",)) == "profile":
                status = "stale"
            else:
                status = "ok"
        elif stage == "vlm":
            exists = vlm_done
            if not exists:
                status = "missing"
            elif stage_inputs.first_stale(manifest, ("vlm",)) == "vlm":
                status = "stale"
            else:
                status = "ok"
        elif stage == "script":
            exists = bool(script_segments) or narration_omitted
            if not exists:
                status = "missing"
            elif stage_inputs.first_stale(manifest, ("script",)) == "script":
                status = "stale"
            else:
                status = "ok"
        elif stage == "tts":
            exists = tts_done
            if not exists:
                status = "missing"
            elif stage_inputs.first_stale(manifest, ("tts",)) == "tts":
                status = "stale"
            else:
                status = "ok"
        elif stage in {"subtitles", "mix", "render"}:
            exists = output_exists if stage == "render" else artifact_path.is_file()
            if not exists:
                status = "missing"
            elif stage_inputs.first_stale(manifest, (stage,)) == stage:
                status = "stale"
            else:
                status = "ok"
        else:  # qa
            exists = artifact_path.is_file()
            if not exists:
                status = "missing"
            elif (qa_summary is None or _qa_summary(manifest.get("qa")) != qa_summary
                  or not _thresholds_match(qa_data, manifest, qa_settings or {})):
                status = "stale"
            else:
                status = "ok"

        stage_statuses[stage] = "stale" if status == "ok" and stage in pending_settings else status
        stage_entries.append(
            {
                "stage": stage,
                "status": stage_statuses[stage],
                "artifact": str(artifact_path),
                "exists": exists,
            }
        )

    pending_stages = affected_stages(stage for stage in STAGE_ORDER if stage_statuses[stage] != "ok")
    # Missing upstream artifacts need rebuilding, but do not prove that a saved
    # script changed. Only propagate known invalidations to existing artifacts.
    invalidated = affected_stages(stage for stage in STAGE_ORDER if stage_statuses[stage] == "stale")
    for entry in stage_entries:
        stage = entry["stage"]
        if stage in invalidated and entry["status"] == "ok":
            stage_statuses[stage] = entry["status"] = "stale"

    qa_info: dict[str, Any] | None = None
    if qa_summary is not None:
        qa_state = (
            "fail"
            if qa_summary.get("fail", 0) > 0
            else ("warn" if qa_summary.get("warn", 0) > 0 else "pass")
        )
        qa_info = {
            "status": qa_state,
            "summary": qa_summary,
            "stale": stage_statuses["qa"] == "stale",
        }

    next_stage: str | None = None
    next_command: str | None = None
    for stage in STAGE_ORDER:
        if stage_statuses[stage] != "ok":
            next_stage = stage
            if stage == "probe":
                next_command = None
            elif stage in {"profile", "vlm"}:
                if source_exists and video_path is not None:
                    next_command = shlex.join(
                        ("reachreel", "analyze", str(workdir))
                    )
            else:
                command = STAGE_COMMANDS.get(stage, stage)
                next_command = shlex.join(("reachreel", command, str(workdir)))
            break

    resume_command = (
        shlex.join(("reachreel", "make", str(workdir)))
        if pending_stages and stage_statuses["probe"] == "ok"
        else None
    )

    artifact_candidates = {
        "manifest": workdir / "manifest.json",
        "profile": workdir / "profile.json",
        "audio_profile": workdir / "audio_profile.json",
        "travel_arc": workdir / "travel_arc.json",
        "scenes": workdir / "scenes.json",
        "cuts": workdir / "cuts.json",
        "script": workdir / "script.json",
        "script_md": workdir / "script.md",
        "timeline": workdir / "timeline.json",
        "narration": workdir / "narration.wav",
        "subtitles": workdir / "subtitles.srt",
        "ass": workdir / "subtitles.ass",
        "mix": workdir / "mix.wav",
        "qa": workdir / "qa.json",
        "review": workdir / "review.md",
        "edit_export": workdir / "edit",
    }
    artifacts = {
        name: str(path) for name, path in artifact_candidates.items() if path.exists()
    }
    if output_exists:
        artifacts["output"] = str(output)
    cuts_info = None
    with suppress(ValueError, OSError):
        loaded_cuts = load_cuts(workdir / "cuts.json")
        if loaded_cuts is not None:
            cuts_info = loaded_cuts.to_dict()

    settings_block = manifest.get("settings")
    if not isinstance(settings_block, dict):
        settings_block = {}
    snapshot = manifest.get("settings_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = {}
    summary_settings = {
        "content_language": snapshot.get("content_language")
        or script_data.get("content_language"),
        "vision_model": settings_block.get("vision_model"),
        "llm_model": settings_block.get("llm_model"),
        "tts_engine": settings_block.get("tts_engine"),
        "voice": settings_block.get("voice"),
        "subtitle_model": settings_block.get("subtitle_model"),
        "burned_subtitles": settings_block.get("burned_subtitles"),
    }

    flags = manifest.get("quality_flags")
    quality_flags = flags if isinstance(flags, list) else []

    return {
        "workdir": str(workdir),
        "schema_version": manifest.get("schema_version"),
        "complete": all(status == "ok" for status in stage_statuses.values()),
        "video": {
            "path": video_path_str or None,
            "exists": source_exists,
            "duration": video_info.get("duration"),
            "width": video_info.get("width"),
            "height": video_info.get("height"),
            "fps": video_info.get("fps"),
        },
        "settings": summary_settings,
        "cuts": cuts_info,
        "script_edited": script_edited,
        **({"narration_status": omission} if narration_omitted else {}),
        **({"source_sequence": sequence} if isinstance(sequence := manifest.get("source_sequence"), dict) else {}),
        "stages": stage_entries,
        "artifacts": artifacts,
        "quality_flags": quality_flags,
        "qa": qa_info,
        "next_stage": next_stage,
        "next_command": next_command,
        "pending_stages": pending_stages,
        "resume_command": resume_command,
    }


def format_status(report: dict[str, Any]) -> str:
    """Format a human-readable summary of ``workdir_status``."""
    video = report["video"]
    if not video["path"]:
        video_line = t("status.video_unknown")
    elif video["exists"]:
        video_line = t("status.video", value=video["path"])
    else:
        video_line = t("status.video_missing", value=video["path"])

    lines = [
        t("status.title"),
        "=" * 60,
        t("status.workdir", value=report["workdir"]),
        video_line,
        t("status.complete") if report["complete"] else t("status.incomplete"),
    ]
    if report["script_edited"]:
        lines.append(t("status.script_edited"))
    if omission := report.get("narration_status"):
        lines.append(narration_status_text(omission))
    lines += ["", t("status.stages")]
    labels = {
        "ok": t("status.state_ok"),
        "stale": t("status.state_stale"),
        "missing": t("status.state_missing"),
    }
    badge_width = max(5, *(len(lbl) for lbl in labels.values()))
    for entry in report["stages"]:
        stage = entry["stage"]
        name = stage_name(stage)
        mark = pad_display(labels.get(entry["status"], entry["status"]), badge_width)
        lines.append(f"  [{mark}] {name:<11} {stage_label(stage)}")
    lines.append("")
    qa_info = report.get("qa")
    if qa_info is None:
        lines.append(t("status.qa_none"))
    elif qa_info.get("stale"):
        lines.append(t("status.qa_stale", status=qa_info["status"]))
    else:
        summary = qa_info["summary"]
        lines.append(
            t(
                "status.qa",
                status=qa_info["status"],
                pass_count=summary.get("pass", 0),
                warn_count=summary.get("warn", 0),
                fail_count=summary.get("fail", 0),
            )
        )
    if report["quality_flags"]:
        lines.append(t("status.quality_flags", count=len(report["quality_flags"])))
    if report.get("resume_command") and len(report.get("pending_stages") or []) > 1:
        lines.append(t("status.resume_command", command=report["resume_command"]))
    if report["next_command"]:
        lines.append(t("status.next_command", command=report["next_command"]))
    return "\n".join(lines)


def print_status(report: dict[str, Any]) -> None:
    """Print a human-readable summary of ``workdir_status``."""
    print(format_status(report))


def detect_memory_gb() -> int | None:
    """Return total physical memory in GiB when available."""
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return round(pages * page_size / (1024 ** 3))
    except (AttributeError, OSError, ValueError):
        return None
    return None


def recommended_models_for_memory(memory_gb: int | None) -> dict[str, Any]:
    """Recommend local Ollama models and vision concurrency by system RAM tier."""
    if memory_gb is None or memory_gb >= 48:
        return {
            "tier": "high",
            "supported": True,
            "vision_model": "qwen3-vl:8b-instruct",
            "llm_model": "qwen3:30b-instruct",
            "vision_workers": 2,
            "min_disk_gb": 30,
        }
    if memory_gb >= 24:
        return {
            "tier": "medium",
            "supported": True,
            "vision_model": "qwen3-vl:8b-instruct",
            "llm_model": "qwen3.5:9b",
            "vision_workers": 1,
            "min_disk_gb": 20,
        }
    if memory_gb >= 16:
        return {
            "tier": "compact",
            "supported": True,
            "vision_model": "qwen3-vl:4b-instruct",
            "llm_model": "qwen3.5:9b",
            "vision_workers": 1,
            "min_disk_gb": 15,
        }
    return {
        "tier": "insufficient",
        "supported": False,
        "vision_model": "qwen3-vl:4b-instruct",
        "llm_model": "qwen3.5:9b",
        "vision_workers": 1,
        "min_disk_gb": 15,
    }


def doctor_report(settings: Settings) -> dict[str, Any]:
    """Collect the environment availability matrix used by doctor and tools."""
    import importlib.util
    import sys
    import urllib.request

    checks: list[dict[str, Any]] = []
    ok = True

    def add(
        check_id: str,
        label: str,
        value: str,
        good: bool = True,
        *,
        required: bool = True,
        hint: str = "",
    ) -> None:
        nonlocal ok
        if not good and required:
            ok = False
        entry: dict[str, Any] = {
            "id": check_id,
            "label": label,
            "value": value,
            "status": "ok" if good else ("missing" if required else "optional_missing"),
            "required": required,
            "ok": bool(good),
        }
        if hint and not good:
            entry["hint"] = hint
        checks.append(entry)

    add("python", t("doctor.python"), sys.version.split()[0])
    host = host_platform()
    supported_host = platform_supported()
    add(
        "platform",
        t("doctor.platform"),
        t("doctor.platform_ok", host=host)
        if supported_host
        else t("doctor.platform_unsupported", host=host),
        supported_host,
    )
    ffmpeg_path = find_ffmpeg()
    add(
        "ffmpeg",
        "ffmpeg",
        ffmpeg_path or t("doctor.missing"),
        bool(ffmpeg_path),
        hint="rerun install.sh",
    )
    ffprobe_path = find_ffprobe()
    add(
        "ffprobe",
        "ffprobe",
        ffprobe_path or t("doctor.missing"),
        bool(ffprobe_path),
        hint="rerun install.sh",
    )
    full = ffmpeg_full()
    add(
        "ffmpeg_full",
        t("doctor.ffmpeg_full"),
        full or t("doctor.ffmpeg_full_missing"),
        bool(full),
        hint="rerun install.sh",
    )
    try:
        from ..core.util import ffmpeg_filters

        filters = ffmpeg_filters(full or ffmpeg_bin())
        for name in ("subtitles", "sidechaincompress", "loudnorm", "blackdetect", "freezedetect"):
            add(
                f"filter.{name}",
                t("doctor.filter", name=name),
                t("doctor.present") if name in filters else t("doctor.missing"),
                name in filters,
                hint="rerun install.sh",
            )
    except Exception as exc:  # noqa: BLE001
        add("filter_check", t("doctor.filter_check"), str(exc), False)

    for module in ("mlx_audio",):
        found = importlib.util.find_spec(module) is not None
        pkg = module.replace("_", "-")
        add(
            f"module.{module}",
            module,
            t("doctor.installed") if found else t("doctor.missing"),
            found,
            hint=f"pip install {pkg}",
        )
    resolved_asr = settings.resolved_subtitle_language()
    resolved_voice = settings.resolved_voice()
    voice_display = (
        f"clone:{Path(settings.tts_ref_audio).name}"
        if settings.tts_engine == "qwen3" and settings.tts_ref_audio.strip()
        else (resolved_voice or t("doctor.default_value"))
    )
    follows = t("doctor.follows_content")
    for axis, label, value in (
        ("content_language", t("doctor.content_language"), settings.content_language),
        ("tts_language", t("doctor.tts_language"), settings.tts_language or follows),
        (
            "subtitle_language",
            t("doctor.subtitle_language"),
            settings.subtitle_language or f"{resolved_asr} {follows}",
        ),
        ("voice", t("doctor.voice"), voice_display),
    ):
        add(f"language.{axis}", label, str(value), True, required=False)

    profile = None
    try:
        from ..languages import (
            check_tts_dependencies,
            require_voice_match,
            resolve_tts_language,
            supported_tags,
            voice_language,
        )

        profile = resolve_tts_language(
            tts_language=settings.tts_language,
            content_language=settings.content_language,
            voice=resolved_voice,
        )
        code = profile.tts.get(settings.tts_engine)
        detail = f"{profile.tag} -> {settings.tts_engine}"
        detail += f" {code}" if code else " (no code)"
        good = profile.status == "supported"
        if not good:
            detail += " (planned, not validated)"
        elif settings.tts_engine == "kokoro":
            try:
                require_voice_match(profile, resolved_voice)
            except ValueError as exc:
                detail = str(exc)
                good = False
        elif settings.tts_engine == "qwen3" and resolved_voice and voice_language(resolved_voice) is not None:
            detail = f"voice {resolved_voice!r} is a Kokoro voice; choose a Qwen3 speaker or leave voice empty"
            good = False
        add("language.tts", t("doctor.tts_match"), detail, good, hint="reachreel voices")
    except ValueError as exc:
        add(
            "language.tts",
            t("doctor.tts_match"),
            f"{exc} (validated: {', '.join(supported_tags())})",
            False,
        )

    if profile is not None:
        g2p_ok, g2p_detail = check_tts_dependencies(profile, settings.tts_engine)
        dep_label = (
            t("doctor.tts_backend", engine=settings.tts_engine)
            if settings.tts_engine != "kokoro"
            else t("doctor.g2p", tag=profile.tag)
        )
        g2p_hint = (
            "pip install 'reachreel[tts-en]' && python -m spacy download en_core_web_sm"
            if settings.tts_engine == "kokoro" and profile.primary == "en"
            else "pip install 'misaki[zh]'"
            if settings.tts_engine == "kokoro"
            else "pip install 'mlx-audio>=0.6.7'"
        )
        add(
            "module.misaki",
            dep_label,
            g2p_detail,
            g2p_ok,
            hint=g2p_hint,
        )
    else:
        misaki = importlib.util.find_spec("misaki") is not None
        add(
            "module.misaki",
            "misaki",
            t("doctor.installed") if misaki else t("doctor.misaki_missing"),
            misaki,
            hint="pip install 'misaki[zh]'",
        )

    if settings.tts_engine == "qwen3" and settings.tts_ref_audio.strip():
        from ..engines.tts import validate_ref_audio

        audio_label = t("doctor.reference_audio")
        try:
            ref_path = validate_ref_audio(settings.tts_ref_audio)
            add("tts.ref_audio", audio_label, str(ref_path), True)
        except Exception as exc:  # noqa: BLE001
            add("tts.ref_audio", audio_label, str(exc), False)

    endpoint = public_ollama_url(settings.ollama_url) or t("doctor.missing")
    try:
        with urllib.request.urlopen(f"{settings.ollama_url.rstrip('/')}/api/tags", timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [m.get("name", "") for m in data.get("models", [])]
        add("ollama", t("doctor.ollama"), endpoint)
        for model in (settings.vision_model, settings.llm_model):
            if ":" in model:
                present = any(name == model for name in names)
            else:
                present = any(name in {model, f"{model}:latest"} for name in names)
            add(
                f"model.{model}",
                t("doctor.model", name=model),
                t("doctor.present") if present else t("doctor.model_missing"),
                present,
                hint=f"ollama pull {model}",
            )
    except Exception as exc:  # noqa: BLE001
        add(
            "ollama",
            t("doctor.ollama"),
            t(
                "doctor.unreachable", url=endpoint,
                error=str(exc) if endpoint == settings.ollama_url else type(exc).__name__,
            ),
            False,
            hint="ollama serve",
        )

    memory_gb = detect_memory_gb()
    if memory_gb is not None:
        rec = recommended_models_for_memory(memory_gb)
        heavy_llm = any(tag in settings.llm_model.lower() for tag in (":30b", ":32b", ":70b", ":72b"))
        heavy_vlm = any(tag in settings.vision_model.lower() for tag in (":8b", ":30b", ":32b", ":70b", ":72b"))
        fits = bool(rec["supported"]) and not (memory_gb < 48 and heavy_llm) and not (memory_gb < 24 and heavy_vlm)
        if not rec["supported"]:
            detail = t("doctor.memory_insufficient", memory_gb=memory_gb)
        elif fits:
            detail = t("doctor.memory_ok", memory_gb=memory_gb, llm=settings.llm_model)
        else:
            detail = t(
                "doctor.memory_tight",
                memory_gb=memory_gb,
                llm=settings.llm_model,
                recommended=rec["llm_model"],
            )
        add(
            "memory",
            t("doctor.memory"),
            detail,
            fits,
            required=not rec["supported"],
            hint="" if (fits or not rec["supported"]) else f"ollama pull {rec['llm_model']}",
        )

    bgm = settings.resolved_bgm_dir()
    tracks = []
    if bgm.exists():
        from ..media.audio import AUDIO_EXTS

        tracks = [p.name for p in bgm.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    add(
        "bgm",
        t("doctor.bgm_folder"),
        t("doctor.bgm_tracks", path=bgm, count=len(tracks))
        if tracks
        else t("doctor.bgm_empty", path=bgm),
        bool(tracks),
        required=False,
    )
    return {"ok": ok, "checks": checks}


def format_doctor(report: dict[str, Any]) -> str:
    """Format a human-readable summary of ``doctor_report``."""
    paths = report.get("paths") or {}
    lines = [
        t("doctor.title"),
        "=" * 60,
        f"{pad_display(t('doctor.config_label'), 26)} {paths.get('config') or t('doctor.config_missing')}",
        f"{pad_display(t('doctor.data_label'), 26)} {paths.get('data_root', '')}",
    ]
    for check in report["checks"]:
        if check["ok"]:
            mark = "OK "
        elif check["required"]:
            mark = "!! "
        else:
            mark = "-- "
        lines.append(f"{mark}{pad_display(check['label'], 26)} {check['value']}")
        if not check["ok"] and check.get("hint"):
            lines.append(f"   {' ' * 26} -> {check['hint']}")
    lines.append("=" * 60)
    lines.append(t("doctor.ready") if report["ok"] else t("doctor.fix"))
    return "\n".join(lines)


def doctor(
    settings: Settings, *, as_json: bool = False, config_path: Path | None = None,
) -> int:
    """Print a local environment report. Returns 0 when the essentials are present."""
    report = doctor_report(settings)
    report["paths"] = {
        "config": str(config_path) if config_path else "",
        "data_root": settings.data_root or str(Path(settings.workspace).expanduser().parent),
    }
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    print(format_doctor(report))
    return 0 if report["ok"] else 1
