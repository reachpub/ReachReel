"""Pipeline orchestration."""
from __future__ import annotations

import fcntl
import json
import math
import os
import shlex
import shutil
import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext, suppress
from dataclasses import asdict, replace
from datetime import datetime
from functools import partial, wraps
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any, TypeVar

from ..core.cache import cache_root, tts_cache_dir, video_key, vlm_cache_path
from ..core.config import Settings, public_ollama_url, settings_to_dict
from ..core.progress import progress
from ..core.util import (
    LOG,
    atomic_write_json,
    ffmpeg_bin,
    ffmpeg_full,
    find_ffmpeg,
    find_ffprobe,
    host_platform,
    pad_display,
    platform_supported,
    read_json,
    sha1_file,
    sha1_text,
)
from ..domain.cuts import (
    MIN_CLIP_SECONDS,
    CutList,
    build_keep_cuts,
    build_remove_cuts,
    load_cuts,
    save_cuts,
)
from ..domain.models import (
    NarrationSegment,
    QualityFlag,
    Scene,
    TimedAction,
    VideoInfo,
    action_source_range,
    action_visibility_gap,
    frame_return_evidence_end,
    gradual_picture_range,
    merge_quality_flags,
)
from ..domain.models import load_narration_segments as _load_segments
from ..domain.profile import VideoProfile
from ..domain.timeline import build_narration_track, place_segments, save_timeline
from ..engines.profile import (
    PROFILE_VERSION,
    analyze_profile,
    profile_frame_count,
    profile_timestamps,
)
from ..engines.tts import cached_segment_durations, synthesize_segments
from ..engines.vlm import OllamaClient, analyze_scenes
from ..generation.script import (
    generate_publishing_copy,
    generate_script,
    lost_narration_claims,
    narration_witness_ranges,
    resolve_narration_plan,
    scene_claim_conflicts,
)
from ..i18n import t
from ..media.audio import (
    AUDIO_EXTS,
    bgm_metadata,
    has_silent_interval,
    mix_audio,
    normalize_audio_wav,
    pick_bgm,
    prepare_bgm_loop,
    silent_source_intervals,
)
from ..media.edit_export import NARRATION_MODES
from ..media.evidence import export_rendered_cut_evidence, export_scene_evidence, render_cut_review
from ..media.render import output_dimensions, render
from ..media.scene_changes import (
    SCENE_CHANGE_VERSION,
    preserve_edge_fade,
    registered_stationary_tail,
)
from ..media.scenes import (
    crop_frame,
    decode_rgb_frame,
    detect_black_intervals,
    detect_scenes,
    detect_stationary_edge,
    detect_stationary_intervals,
    extract_frames,
    load_scenes,
    probe_video,
    project_source_scenes,
    sample_cover_candidates,
    sample_source_frames,
    save_scenes,
)
from ..media.subtitles import build_subtitles, validate_srt, write_ass, write_srt
from ..prompts import SUPPORTED_LANGUAGES, load_content, load_prompt
from .batch_review import editorial_rows
from .narration_timing import forecast_narration_issues, narration_windows
from .stage_inputs import (
    NARRATION_OMITTED,
    NARRATION_SILENT,
    NARRATION_STAGES,
    RENDER_STAGES,
    STAGE_COMMANDS,
    StageInputs,
    is_empty_timeline,
    narration_status_text,
    render_destination,
    script_narration_status,
    script_omits_narration,
)

STAGE_ORDER = ["probe", "profile", "vlm", "script", "tts", "subtitles", "mix", "render", "qa"]
_DOWNSTREAM_STAGES = {
    "probe": ("profile", "vlm", "script", "tts", "subtitles", "mix", "render", "qa"),
    "profile": ("vlm", "script", "tts", "subtitles", "mix", "render", "qa"),
    "vlm": ("script", "tts", "subtitles", "mix", "render", "qa"),
    "script": ("tts", "subtitles", "mix", "render", "qa"),
    "tts": ("subtitles", "mix", "render", "qa"),
    "subtitles": ("render", "qa"),
    "mix": ("render", "qa"),
    "render": ("qa",),
    "qa": (),
}


EDIT_FORMATS = ("mp4", "mov")
MANIFEST_SCHEMA_VERSION = 2
MAX_HISTORY_SNAPSHOTS = 20
CUT_PREVIEW_VERSION = 1
_CutPreviewInputs = tuple[VideoInfo, list[Scene], CutList, list[NarrationSegment], dict[str, str]]

_Result = TypeVar("_Result")


def affected_stages(changed: Iterable[str]) -> list[str]:
    pending = set(changed)
    downstream = {stage for name in pending for stage in _DOWNSTREAM_STAGES[name]}
    return [stage for stage in STAGE_ORDER if stage in pending or stage in downstream]


def settings_changed_stages(
    settings: Settings, manifest: dict[str, Any], fields: set[str] | None,
) -> set[str]:
    """Find stages affected by production settings explicitly changed for a saved job."""
    baseline = settings_to_dict(Settings())
    previous = manifest.get("settings") or {}
    if "burned_subtitles" in previous:
        baseline["burn_subtitles"] = previous["burned_subtitles"]
    baseline.update(previous)
    baseline.update(manifest.get("render_settings") or {})
    baseline.update(manifest.get("settings_snapshot") or {})
    requested = settings_to_dict(settings)
    fields = requested.keys() if fields is None else fields
    changed = {key for key in fields if requested.get(key) != baseline.get(key)}
    changed.difference_update(("ui_language", "workspace", "cache_dir", "cache_enabled"))
    groups = (
        ("render", ("output_", "subtitle_margin_", "subtitle_box_"),
         {"burn_subtitles", "quality", "preset", "audio_bitrate", "subtitle_font", "subtitle_size",
          "subtitle_outline", "subtitle_render"}),
        ("subtitles", ("subtitle_",), {"subtitle_model"}),
        ("mix", ("bgm_", "ambient_"), {"loudness", "peak_ceiling", "accurate_loudness"}),
        ("tts", ("tts_",), {"voice", "say_voice", "kokoro_model", "qwen3_model"}),
        ("script", ("llm_", "style", "script_"), {"narration_density", "speech_chars_per_second",
         "start_offset", "tail_padding", "min_gap_seconds", "max_speedup"}),
        ("profile", ("vision_",), {"brief", "content_language"}),
        ("qa", ("qa_",), set()),
    )
    return {
        next((stage for stage, prefixes, keys in groups if key in keys or key.startswith(prefixes)), "vlm")
        for key in changed
    }


def _serialize_workdir_write(method: Callable[..., _Result]) -> Callable[..., _Result]:
    """Prevent concurrent CLI/Studio writers from replacing the same job checkpoint."""
    @wraps(method)
    def locked(self: Pipeline, *args: Any, **kwargs: Any) -> _Result:
        # Undo goes through its own locked entry point.
        if kwargs.get("dry_run") or kwargs.get("undo"):
            return method(self, *args, **kwargs)
        descriptor = os.open(self.workdir, os.O_RDONLY)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(t("error.workdir_busy", workdir=self.workdir)) from exc
            return method(self, *args, **kwargs)
        finally:
            os.close(descriptor)

    return locked

_ANALYSIS_OPTIONS = (
    "vision_model", "content_language", "brief", "shot_sensitivity", "min_scene_seconds",
    "max_scene_seconds", "max_scenes", "vision_frames_per_shot", "vision_max_width", "vision_frame_dedup",
    "cut_completion",
)

# User-facing names for `make --only`. One name per stage or stage group: the
# product words people already use in the CLI, never the internal module words.
# `analyze` covers both analysis stages so a user who wants to redo the analysis
# does not have to know that reading the whole video and reading every shot are
# two separate steps.
STAGE_ALIASES: dict[str, tuple[str, ...]] = {
    "probe": ("probe",),
    "analyze": ("profile", "vlm"),
    "script": ("script",),
    STAGE_COMMANDS["tts"]: ("tts",),
    STAGE_COMMANDS["subtitles"]: ("subtitles",),
    "mix": ("mix",),
    "render": ("render",),
    STAGE_COMMANDS["qa"]: ("qa",),
}


def stage_name(stage: str) -> str:
    """Return the stage name shown in human-readable CLI output."""
    return STAGE_COMMANDS.get(stage, stage)


def stage_label(stage: str) -> str:
    """Localized stage label for dry-run output and progress logs."""
    return t(f"stage.{stage}")


def review_stages(stages: list[str]) -> list[str]:
    """Truncate a stage list at ``script`` for the human review gate."""
    if "script" not in stages:
        raise ValueError(t("error.review_script_needs_script"))
    return stages[: stages.index("script") + 1]


def parse_only(
    value: str | list[str] | tuple[str, ...] | None, *, allow_internal: bool = False,
) -> list[str] | None:
    """Parse `--only analyze,script` into canonical stages, preserving pipeline order."""
    if value is None:
        return None
    if isinstance(value, str):
        items = [item.strip() for item in value.split(",")]
    else:
        items = [str(item).strip() for item in value]
    items = [item for item in items if item]
    if not items:
        return None
    aliases = dict(STAGE_ALIASES)
    if allow_internal:
        # Internal callers (batch reports, resume paths) pass real stage ids.
        aliases.update({stage: (stage,) for stage in STAGE_ORDER})
    chosen: set[str] = set()
    for item in items:
        if item == "all":
            chosen.update(STAGE_ORDER)
            continue
        stages = aliases.get(item.lower())
        if stages is None:
            supported = ", ".join(sorted(aliases))
            raise ValueError(t("error.unknown_stage", item=item, available=supported))
        chosen.update(stages)
    return [stage for stage in STAGE_ORDER if stage in chosen]


class Pipeline:
    @staticmethod
    def default_workdir_name(video: Path) -> str:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{video.stem}_{stamp}"

    def __init__(
        self,
        video: Path,
        settings: Settings,
        *,
        workdir: Path | None = None,
        resume: bool = True,
        force: bool = False,
        create_dir: bool = True,
        batch_report: Path | None = None,
    ) -> None:
        self.video = video.resolve()
        self.settings = settings
        self.force = force
        self.resume = resume
        self.batch_report = batch_report
        if workdir is None:
            workdir = Path(settings.workspace) / self.default_workdir_name(self.video)
        self.workdir = workdir.resolve()
        if create_dir:
            self.workdir.mkdir(parents=True, exist_ok=True)
        self.frames_dir = self.workdir / "frames"
        self.tts_dir = self.workdir / "tts"
        self.scenes_path = self.workdir / "scenes.json"
        self.profile_path = self.workdir / "profile.json"
        self.vlm_cache_path = self.workdir / "vlm_cache.json"
        self.script_path = self.workdir / "script.json"
        self.script_md_path = self.workdir / "script.md"
        self.timeline_path = self.workdir / "timeline.json"
        self.narration_path = self.workdir / "narration.wav"
        self.subtitles_path = self.workdir / "subtitles.srt"
        self.ass_path = self.workdir / "subtitles.ass"
        self.bgm_path = self.workdir / "bgm_loop.wav"
        self.mix_path = self.workdir / "mix.wav"
        self.edit_export_path = self.workdir / "edit"
        self.cuts_path = self.workdir / "cuts.json"
        self.imports_dir = self.workdir / "imports"
        self.history_dir = self.workdir / ".history"
        self.manifest_path = self.workdir / "manifest.json"
        self._info: VideoInfo | None = None
        self._scenes: list[Scene] | None = None
        self._profile: VideoProfile | None = None
        self._profile_loaded = False
        self._scene_inputs_key: str | None = None
        self._segments: list[NarrationSegment] | None = None
        self.stage_inputs = StageInputs(self.workdir, self.video)
        self._render_destination = render_destination(self.workdir, self.video)
        self.bgm_source: Path | None = None
        self.bgm_metadata: dict[str, Any] | None = None
        self.bgm_disabled = False
        self._no_bgm: bool | None = None
        self.qa_report = None
        self._subtitle_engine: str | None = None
        self.publishing_package: dict[str, Any] | None = None
        self.burned_subtitles: bool | None = None
        self.quality_flags: list[QualityFlag] = []
        # Stages re-executed in this process; their old quality flags are dropped.
        self.refreshed_stages: set[str] = set()
        self.executed_stages: list[str] = []
        self._invalidated_settings_stages: tuple[str, ...] = ()
        self.shared_cache_root = (
            cache_root(self.settings.cache_dir) if self.settings.cache_enabled else None
        )
        self._video_key: str | None = None

    @property
    def output_path(self) -> Path:
        return self.stage_inputs.artifact_path("render")

    # ---------- stages ----------

    def load_video(self) -> VideoInfo:
        if self._info is not None:
            return self._info
        if not self.video.is_file():
            saved = (
                (read_json(self.manifest_path, {}) or {}).get("video")
                or (read_json(self.scenes_path, {}) or {}).get("video")
            )
            if isinstance(saved, dict) and saved.get("duration"):
                self._info = VideoInfo(
                    path=str(saved.get("path") or self.video),
                    duration=float(saved["duration"]),
                    width=int(saved.get("width") or 0),
                    height=int(saved.get("height") or 0),
                    fps=float(saved.get("fps") or 0.0),
                    has_audio=bool(saved.get("has_audio", False)),
                    audio_channels=int(saved.get("audio_channels") or 0),
                    audio_sample_rate=int(saved.get("audio_sample_rate") or 0),
                    rotation=float(saved.get("rotation") or 0.0),
                    coded_width=int(saved.get("coded_width") or 0),
                    coded_height=int(saved.get("coded_height") or 0),
                )
                return self._info
        LOG.info("Reading video: %s", self.video.name)
        self._info = probe_video(self.video)
        LOG.info(
            "  %dx%d  %.1f fps  %.1fs  %s",
            self._info.width,
            self._info.height,
            self._info.fps,
            self._info.duration,
            "audio present" if self._info.has_audio else "no audio",
        )
        return self._info

    def prepare_scenes(self) -> None:
        info = self.load_video()
        settings = self.settings
        self._scene_inputs_key = _data_key((
            SCENE_CHANGE_VERSION,
            self.video_cache_key(), self.video.stat().st_mtime_ns, info.duration,
            settings.shot_sensitivity, settings.min_scene_seconds, settings.max_scene_seconds,
            settings.max_scenes, settings.vision_frames_per_shot, settings.vision_max_width,
            settings.vision_frame_dedup,
        ))
        if self.scenes_path.exists() and self.resume and not self.force:
            cached = read_json(self.scenes_path, {}) or {}
            if isinstance(cached, dict) and cached.get("inputs_key") == self._scene_inputs_key:
                with suppress(OSError, ValueError, KeyError, TypeError):
                    cached_info, cached_scenes = load_scenes(self.scenes_path)
                    if Path(cached_info.path).resolve() == self.video and cached_scenes and all(
                        (scene.frames or not scene.shot_spans) and len(scene.frame_times) == len(scene.frames)
                        and all(Path(frame).is_file() for frame in scene.frames)
                        for scene in cached_scenes
                    ):
                        if cached_info != info:
                            save_scenes(
                                self.scenes_path, info, cached_scenes, inputs_key=self._scene_inputs_key
                            )
                        self._scenes = cached_scenes
                        LOG.info("Reusing scene analysis (%d scenes)", len(cached_scenes))
                        return
        LOG.info("Detecting scenes...")
        scenes = detect_scenes(
            self.video,
            info.duration,
            threshold=self.settings.shot_sensitivity,
            min_len=self.settings.min_scene_seconds,
            max_len=self.settings.max_scene_seconds,
            max_scenes=self.settings.max_scenes,
        )
        if self.frames_dir.exists() and self.force:
            shutil.rmtree(self.frames_dir)
        extract_frames(
            self.video,
            scenes,
            self.frames_dir,
            per_scene=self.settings.vision_frames_per_shot,
            width=self.settings.vision_max_width,
            dedup=self.settings.vision_frame_dedup,
        )
        save_scenes(self.scenes_path, info, scenes, inputs_key=self._scene_inputs_key)
        self._scenes = scenes

    def video_cache_key(self) -> str:
        if self._video_key is None:
            self._video_key = video_key(self.video)
        return self._video_key

    def profile_inputs_key(self) -> str:
        """Fingerprint of everything that can change the whole-video analysis."""
        settings = self.settings
        return _data_key((
            PROFILE_VERSION,
            self.video_cache_key(),
            self.video.stat().st_mtime_ns if self.video.is_file() else 0,
            round(self.load_video().duration, 3),
            public_ollama_url(settings.ollama_url),
            settings.vision_model,
            settings.vision_max_width,
            settings.content_language,
            settings.brief,
        ))

    def prepare_profile(self, *, force: bool | None = None) -> VideoProfile | None:
        """Understand the whole video before its shots are analyzed one by one.

        The result decides the genre and the narration approach for every later
        stage, so a saved answer is reused until the source, the model, or the
        wording settings change. An unavailable answer is remembered too: the
        script stage then behaves as it did before whole-video analysis existed.
        """
        info = self.load_video()
        settings = self.settings
        force = self.force if force is None else force
        inputs_key = self.profile_inputs_key()
        if not force and self.resume and self.profile_path.is_file():
            saved = _read_dict_json(self.profile_path)
            if saved.get("inputs_key") == inputs_key:
                if saved.get("status") == "unavailable":
                    LOG.info("Reusing the saved whole-video analysis (no usable answer)")
                    self._profile, self._profile_loaded = None, True
                    return None
                profile = VideoProfile.from_dict(saved.get("profile"))
                if profile is not None:
                    LOG.info(
                        "Reusing the whole-video analysis: %s, narration approach %s",
                        profile.genre, profile.narration_strategy,
                    )
                    self._profile, self._profile_loaded = profile, True
                    return profile
        count = profile_frame_count(info.duration)
        frames = sample_source_frames(
            self.video,
            Scene(id=0, start=0.0, end=info.duration),
            profile_timestamps(info.duration, count),
            width=settings.vision_max_width,
        )
        LOG.info("Understanding the whole video (%d frames across %.1fs)", len(frames), info.duration)
        profile = analyze_profile(
            OllamaClient(settings.ollama_url, settings.vision_model),
            frames,
            duration=info.duration,
            language=settings.content_language,
            brief=settings.brief,
        )
        record: dict[str, Any] = {
            "schema_version": 1,
            "inputs_key": inputs_key,
            "video": asdict(info),
        }
        if profile is None:
            record["status"] = "unavailable"
        else:
            record["profile"] = profile.to_dict()
            LOG.info(
                "Video profile: %s · %s · narration approach %s (%s)",
                profile.genre, profile.subject or "unknown",
                profile.narration_strategy, profile.tone or "unknown",
            )
        atomic_write_json(self.profile_path, record)
        self._profile, self._profile_loaded = profile, True
        return profile

    def load_profile(self) -> VideoProfile | None:
        """Return the saved whole-video analysis, or ``None`` when there is none."""
        if self._profile_loaded:
            return self._profile
        self._profile_loaded = True
        saved = _read_dict_json(self.profile_path)
        self._profile = VideoProfile.from_dict(saved.get("profile"))
        return self._profile

    def understand(self, *, force: bool | None = None, report: Callable[[str], None] | None = None) -> None:
        assert self._scenes is not None
        self.refreshed_stages.add("vlm")
        force = self.force if force is None else force
        if force:
            self.vlm_cache_path.unlink(missing_ok=True)
        shared_cache_path = (
            vlm_cache_path(self.shared_cache_root, self.video_cache_key())
            if self.shared_cache_root is not None
            else None
        )
        self.quality_flags.extend(
            analyze_scenes(
                self._scenes,
                base_url=self.settings.ollama_url,
                model=self.settings.vision_model,
                workers=self.settings.vision_workers,
                cache_path=self.vlm_cache_path,
                shared_cache_path=shared_cache_path,
                max_width=self.settings.vision_max_width,
                force=force,
                context=self.settings.brief,
                content_language=self.settings.content_language,
                frame_dedup=self.settings.vision_frame_dedup,
                sample_frames=partial(sample_source_frames, self.video, width=self.settings.vision_max_width),
                crop_frame=crop_frame,
                decode_rgb=decode_rgb_frame,
                cut_completion=self.settings.cut_completion,
                entity_analysis=True,
                refinement_source=f"{self.video_cache_key()}:{self.video.stat().st_mtime_ns}",
                report=report,
            )
        )
        info = self.load_video()
        save_scenes(self.scenes_path, info, self._scenes, inputs_key=self._scene_inputs_key)

    def _saved_video_info(self) -> VideoInfo:
        """Return saved video metadata from manifest/scenes without running ffprobe if available."""
        if self._info is not None:
            return self._info
        saved = (
            (_read_dict_json(self.manifest_path)).get("video")
            or (_read_dict_json(self.scenes_path)).get("video")
        )
        if isinstance(saved, dict) and float(saved.get("duration") or 0.0) > 0:
            self._info = VideoInfo(
                path=str(saved.get("path") or self.video),
                duration=float(saved["duration"]),
                width=int(saved.get("width") or 0),
                height=int(saved.get("height") or 0),
                fps=float(saved.get("fps") or 0.0),
                has_audio=bool(saved.get("has_audio", False)),
                audio_channels=int(saved.get("audio_channels") or 0),
                audio_sample_rate=int(saved.get("audio_sample_rate") or 0),
                rotation=float(saved.get("rotation") or 0.0),
                coded_width=int(saved.get("coded_width") or 0),
                coded_height=int(saved.get("coded_height") or 0),
            )
            return self._info
        return self.load_video()

    def load_cuts(self) -> CutList | None:
        return load_cuts(self.cuts_path)

    def effective_duration(self) -> float:
        cuts = self.load_cuts()
        if cuts is not None:
            return cuts.edited_duration
        return self.load_video().duration

    @property
    def narration_status(self) -> str | None:
        if self._segments != []:
            return None
        return script_narration_status(_read_dict_json(self.script_path)) or NARRATION_OMITTED

    def effective_scenes(self) -> list[Scene]:
        assert self._scenes is not None
        cuts = self.load_cuts()
        if cuts is None:
            return self._scenes
        projected, _ = project_source_scenes(self.video, cuts, self._scenes)
        return projected or self._scenes

    def _degraded_scene_ids(self, *, require_complete_reviews: bool = False) -> set[int]:
        manifest = _read_dict_json(self.manifest_path)
        usable = {"vlm.partial_shots"}
        if not require_complete_reviews:
            usable.add("vlm.review_incomplete")
        return {
            flag.get("params", {}).get("scene")
            for flag in manifest.get("quality_flags") or []
            if str(flag.get("code", "")).startswith("vlm.") and flag.get("code") not in usable
        }

    def write_script(self, *, reuse: bool = True) -> None:
        assert self._scenes is not None
        settings = self.settings
        language = settings.content_language
        degraded = self._degraded_scene_ids()
        active_scenes = [scene for scene in self.effective_scenes() if scene.id not in degraded]
        duration = self.effective_duration()
        profile = self.load_profile()
        cps = settings.resolved_speech_chars_per_second()
        plan = resolve_narration_plan(
            profile, duration=duration, cps=cps, density=settings.narration_density,
            start_offset=settings.start_offset, tail_padding=settings.tail_padding,
            style=settings.style, style_preset=settings.resolved_style_preset(), has_audio=self.load_video().has_audio,
        )
        options = {
            "duration": duration,
            "style": settings.style,
            "style_preset": settings.resolved_style_preset(),
            "style_guidance": settings.resolved_style_guidance(),
            "oral_polish": settings.script_oral_polish,
            "brief": settings.brief,
            "profile": profile,
            "cps": cps,
            "density": settings.narration_density,
            "start_offset": settings.start_offset,
            "tail_padding": settings.tail_padding,
            "min_gap_seconds": settings.min_gap_seconds,
            "temperature": settings.llm_temperature,
            "content_language": language,
        }
        # The profile object is passed to the writer, but the fingerprint needs its data.
        options_key = {**options, "profile": profile.to_dict() if profile is not None else None,
                       "plan": asdict(plan)}
        inputs_key = _data_key((
            "whole-video-profile-25",
            options_key, settings.ollama_url, settings.llm_model,
            load_prompt(language, "script"), load_content(language), load_prompt(language, "profile"),
            load_prompt(language, "short_scene_fact"), load_prompt(language, "short_fact_scope"),
            [load_prompt(lang, name) for lang in SUPPORTED_LANGUAGES
             for name in ("cut_claims", "lift_claims", "placement_transition_claims", "supported_release_claims",
                          "unbroken_visibility_claims",
                          "target_motion_claims", "target_return_claims")],
            [{key: value for key, value in scene.to_dict().items() if key not in {"frames", "frame_times"}}
             for scene in active_scenes],
            [scene.kept_source_spans for scene in active_scenes],
        ))
        if reuse and self.script_path.exists() and self.resume and not self.force:
            data = read_json(self.script_path, {})
            if not isinstance(data, dict):
                data = {}
            segments = _load_segments(data)
            cached_language = data.get("content_language", "zh")
            generation = data.get("generation")
            if not isinstance(generation, dict):
                generation = {}
            edited = bool(generation) and generation.get("segments_key") != _data_key(
                [segment.to_dict() for segment in segments]
            )
            if segments and edited and cached_language != language:
                raise self._script_language_mismatch(cached_language)
            if (segments or script_omits_narration(data)) and cached_language == language and (
                edited or not generation or generation.get("inputs_key") == inputs_key
            ):
                self._segments = segments
                LOG.info(
                    "Reusing %s narration script (%d segments)",
                    "edited" if edited else "existing", len(segments),
                )
                return
            if segments:
                LOG.info("Narration inputs changed; regenerating script")
        if not active_scenes:
            raise RuntimeError("No usable scene analysis. Rerun visual analysis or import a script.")
        client = OllamaClient(settings.ollama_url, settings.llm_model)
        segments = generate_script(active_scenes, client=client, plan=plan, **options)
        serialized = [segment.to_dict() for segment in segments]
        narrated = {sid for segment in segments for sid in segment.scene_ids}
        omission = NARRATION_SILENT if plan.strategy == "silent" else NARRATION_OMITTED
        atomic_write_json(
            self.script_path,
            {
                "content_language": language,
                "style_preset": settings.resolved_style_preset(),
                "style": settings.resolved_style(),
                **({"video_profile": profile.to_dict()} if profile is not None else {}),
                "narration_plan": {
                    **asdict(plan),
                    "narrated_scene_ids": sorted(narrated),
                    "unvoiced_scene_ids": [scene.id for scene in active_scenes if scene.id not in narrated],
                },
                "segments": serialized,
                "generation": {
                    "inputs_key": inputs_key, "segments_key": _data_key(serialized),
                    **({"status": omission} if not segments else {}),
                },
            },
        )
        self._segments = segments
        if not segments:
            LOG.info(narration_status_text(omission))

    def make_voice(self, *, report: Callable[[str], None] | None = None) -> None:
        assert self._segments is not None
        self.refreshed_stages.add("tts")
        if not self._segments:
            return
        self.quality_flags.extend(
            synthesize_segments(
                self._segments,
                self.tts_dir,
                self.settings,
                speed=self.settings.tts_speed,
                force=self.force,
                shared_dir=(
                    tts_cache_dir(self.shared_cache_root)
                    if self.shared_cache_root is not None
                    else None
                ),
                workdir=self.workdir,
                report=report,
            )
        )

    def make_timeline(self) -> None:
        assert self._segments is not None
        assert self._scenes is not None
        duration = self.effective_duration()
        scenes = self.effective_scenes()
        place_segments(
            self._segments,
            scenes,
            duration,
            self.settings,
            flags=self.quality_flags,
            evidence_windows=narration_windows(self.video, self._segments, scenes, self.load_cuts()),
        )
        build_narration_track(
            self._segments,
            duration,
            self.narration_path,
        )
        save_timeline(self.timeline_path, self._segments)

    def make_subtitles(self, *, asr_engine: str = "mlx-whisper") -> None:
        assert self._segments is not None
        self.refreshed_stages.add("subtitles")
        cues = build_subtitles(
            self.narration_path,
            self._segments,
            self.subtitles_path,
            self.settings,
            asr_engine=asr_engine,
            flags=self.quality_flags,
        )
        info = self.load_video()
        out_width, out_height = output_dimensions(info.width, info.height, self.settings)
        write_ass(
            cues,
            self.ass_path,
            width=out_width,
            height=out_height,
            settings=self.settings,
        )

    def _reusable_bgm(self) -> Path | None:
        saved = self.bgm_source
        if saved is None or not saved.is_absolute() or not saved.is_file():
            return None
        resolved = saved.resolve()
        if not self.settings.bgm_selection_overridden and resolved.is_relative_to(self.workdir):
            return saved
        if self.settings.bgm_file:
            return None
        if resolved.parent == self.settings.resolved_bgm_dir().resolve():
            return saved
        if self.settings.bgm_selection_overridden:
            return None
        # Some older jobs recorded the chosen track without saving a music folder.
        # Only reuse the original source here, since settings.bgm can name a mix
        # artifact from another copy of the job.
        if (resolved.parent == saved.parent.resolve()
                and _read_dict_json(self.manifest_path).get("bgm_source") == str(saved)):
            return saved
        return None

    def make_mix(self, *, bgm_file: Path | None, no_bgm: bool) -> None:
        assert self._segments is not None
        info = self.load_video()
        cuts = self.load_cuts()
        duration = cuts.edited_duration if cuts is not None else info.duration
        bgm_wav = None
        directory = self.settings.resolved_bgm_dir()
        chosen = None
        if not no_bgm:
            if bgm_file is not None:
                # An explicit request must name an existing file; only a saved
                # setting is allowed to disappear silently.
                candidate = bgm_file.expanduser()
                if not candidate.is_file():
                    raise ValueError(f"Background music not found: {candidate}")
                chosen = candidate.absolute()
            else:
                chosen = self._reusable_bgm() or pick_bgm(self.settings)
        self.bgm_disabled = chosen is None
        self.bgm_source = chosen
        self.bgm_metadata = bgm_metadata(chosen) if chosen else None
        if chosen:
            if chosen.resolve() != self.bgm_path.resolve():
                prepare_bgm_loop(chosen, duration, self.bgm_path)
            bgm_wav = self.bgm_path
        elif not no_bgm:
            LOG.warning("No BGM found. Put CC0 music in %s to enable automatic mixing.", directory)
        mix_audio(
            video=self.video,
            narration_wav=self.narration_path,
            bgm_wav=bgm_wav,
            out_wav=self.mix_path,
            duration=duration,
            has_ambient=info.has_audio,
            settings=self.settings,
            has_narration=any(segment.enabled for segment in self._segments),
            cuts=cuts,
        )

    def _resolve_no_bgm(self, no_bgm: bool, bgm_file: Path | None) -> bool:
        return no_bgm or (
            bgm_file is None and _read_dict_json(self.manifest_path).get("no_bgm") is True
        )

    def render_final(self, *, burn: bool) -> bool:
        with progress(t("progress.render_validating"), path=self.video):
            self._require_render_inputs()
            cuts = self.load_cuts()
        self.burned_subtitles = render(
            video=self.video,
            audio=self.mix_path,
            subtitles=self.subtitles_path,
            out=self._render_destination,
            settings=self.settings,
            burn=burn,
            cuts=cuts,
        )
        return self.burned_subtitles

    def export_edit(
        self,
        *,
        destination: Path | None = None,
        video_format: str = "mp4",
        narration_mode: str = "track",
        overwrite: bool = False,
    ) -> Path:
        """Build an editing bundle using the source and existing stage artifacts."""
        from ..media.edit_export import write_edit_bundle

        if video_format not in EDIT_FORMATS:
            raise ValueError(f"Unsupported edit video format: {video_format}")
        if narration_mode not in NARRATION_MODES:
            raise ValueError(f"Unsupported narration mode: {narration_mode}")
        for path, command in (
            (self.narration_path, STAGE_COMMANDS["tts"]),
            (self.subtitles_path, "subtitle"),
            (self.mix_path, None),
        ):
            if not path.resolve().is_relative_to(self.workdir):
                raise ValueError(t("error.export_artifact_escape", name=path.name))
            if command and not path.is_file():
                raise ValueError(t("error.export_missing", name=path.name, command=command))
        stages = RENDER_STAGES if self.mix_path.is_file() else (*NARRATION_STAGES, "subtitles")
        self._require_current(stages)
        destination = destination.expanduser() if destination is not None else self.edit_export_path
        destination = destination.parent.resolve() / destination.name
        if self.workdir.resolve().is_relative_to(destination.resolve(strict=False)):
            raise ValueError(t("error.export_contains_workdir", path=destination))
        scenes_payload = read_json(self.scenes_path, {}) or {}
        scenes_list = (
            scenes_payload.get("scenes")
            if isinstance(scenes_payload, dict) and isinstance(scenes_payload.get("scenes"), list)
            else None
        )
        timeline_segments: list[NarrationSegment] | None = None
        if narration_mode == "segments" and self.timeline_path.is_file():
            timeline_segments = _load_segments(read_json(self.timeline_path, {}) or {})
        write_edit_bundle(
            destination,
            source=self.load_video(),
            narration=self.narration_path,
            subtitles=self.subtitles_path,
            mix=self.mix_path if self.mix_path.is_file() else None,
            settings=self.settings,
            video_format=video_format,
            bgm=self.bgm_path if self.bgm_path.is_file() else None,
            scenes=scenes_list,
            cuts=self.load_cuts(),
            segments=timeline_segments,
            narration_mode=narration_mode,
            overwrite=overwrite,
        )
        return destination

    # ---------- fine-tuning & import (shared by CLI and future UI) ----------

    def _save_history_snapshot(self, action: str) -> Path:
        """Save a lightweight JSON snapshot of editable job state before mutation."""
        self.history_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_action = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in action) or "edit"
        snap_path = self.history_dir / f"{stamp}_{safe_action}.json"
        payload = {
            "action": action,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "script": read_json(self.script_path, None) if self.script_path.is_file() else None,
            "cuts": read_json(self.cuts_path, None) if self.cuts_path.is_file() else None,
        }
        atomic_write_json(snap_path, payload)
        snapshots = sorted(self.history_dir.glob("*.json"))
        for old in snapshots[:-MAX_HISTORY_SNAPSHOTS]:
            with suppress(OSError):
                old.unlink()
        return snap_path

    @_serialize_workdir_write
    def undo_last_edit(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Restore the most recent ``.history/`` snapshot of ``script.json`` and ``cuts.json``."""
        snapshots = sorted(self.history_dir.glob("*.json")) if self.history_dir.is_dir() else []
        if not snapshots:
            raise ValueError(t("error.undo_empty", workdir=self.workdir))
        latest = snapshots[-1]
        snap = read_json(latest, {}) or {}
        if not isinstance(snap, dict):
            raise TypeError(f"Corrupted history snapshot: {latest.name}")
        restored: list[str] = []
        if not dry_run:
            if snap.get("script") is not None:
                atomic_write_json(self.script_path, snap["script"])
                restored.append("script.json")
            if snap.get("cuts") is not None:
                atomic_write_json(self.cuts_path, snap["cuts"])
                restored.append("cuts.json")
            elif self.cuts_path.is_file():
                self.cuts_path.unlink()
                restored.append("cuts.json (removed)")
            latest.unlink(missing_ok=True)
            self._sync_manifest_cuts()
        else:
            if snap.get("script") is not None:
                restored.append("script.json")
            if snap.get("cuts") is not None:
                restored.append("cuts.json")
            elif self.cuts_path.is_file():
                restored.append("cuts.json (removed)")
        status = workdir_status(self.workdir)
        return {
            "ok": True,
            "dry_run": dry_run,
            "action": "undo",
            "snapshot": latest.name,
            "undone_action": snap.get("action"),
            "restored": restored,
            "workdir": str(self.workdir),
            "affected_stages": status["pending_stages"],
            "next_stage": status["next_stage"],
            "next_command": status["next_command"],
            "resume_command": status["resume_command"],
        }

    def _write_script_data(
        self,
        segments: list[NarrationSegment],
        base_data: dict[str, Any] | None = None,
    ) -> None:
        existing = base_data if isinstance(base_data, dict) else _read_dict_json(self.script_path)
        payload = dict(existing)
        payload.setdefault("content_language", self.settings.content_language)
        payload["segments"] = [segment.to_dict() for segment in segments]
        atomic_write_json(self.script_path, payload)
        self._segments = segments

    def _sync_manifest_cuts(self) -> None:
        if not self.manifest_path.is_file():
            return
        manifest = _read_dict_json(self.manifest_path)
        cuts = self.load_cuts()
        manifest["cuts"] = cuts.to_dict() if cuts is not None else None
        files = manifest.get("files")
        if isinstance(files, dict):
            if cuts is not None:
                files["cuts"] = str(self.cuts_path)
            else:
                files.pop("cuts", None)
        atomic_write_json(self.manifest_path, manifest)

    def _record_import_audit(self, entries: list[dict[str, Any]]) -> None:
        if not entries:
            return
        manifest = _read_dict_json(self.manifest_path)
        history = manifest.get("imports")
        if not isinstance(history, list):
            history = []
        now = datetime.now().isoformat(timespec="seconds")
        for entry in entries:
            history.append({"imported_at": now, **entry})
        manifest["imports"] = history[-30:]
        atomic_write_json(self.manifest_path, manifest)

    def _check_cut_narration(
        self,
        cuts: CutList | None,
        segments: list[NarrationSegment],
        warnings: list[str],
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Disable enabled segments that lose their linked scenes or a source witness."""
        if cuts is None or not self.scenes_path.is_file() or not segments:
            return False, []
        try:
            info, raw_scenes = load_scenes(self.scenes_path)
        except (OSError, ValueError, KeyError, TypeError):
            return False, []
        if Path(info.path).resolve() != self.video:
            return False, []
        projected, dropped_scenes = project_source_scenes(self.video, cuts, raw_scenes)
        degraded = self._degraded_scene_ids()
        original = {scene.id: scene for scene in raw_scenes if scene.id not in degraded}
        retained = {scene.id: scene for scene in projected if scene.id not in degraded}
        dropped_segments: list[int] = []
        lost_evidence: list[dict[str, Any]] = []
        for segment in segments:
            if not segment.enabled or not segment.scene_ids:
                continue
            if claims := lost_narration_claims(segment, original, retained):
                segment.enabled = False
                lost_evidence.append({"segment_id": segment.id, "claims": claims})
            elif all(scene_id in dropped_scenes for scene_id in segment.scene_ids):
                segment.enabled = False
                dropped_segments.append(segment.id)
        if dropped_segments:
            warnings.append(t("tune.cut_narration_scenes", ids=", ".join(map(str, dropped_segments))))
        if lost_evidence:
            warnings.append(t("tune.cut_narration_evidence", ids=", ".join(str(row["segment_id"]) for row in lost_evidence)))
        return bool(dropped_segments or lost_evidence), lost_evidence

    @_serialize_workdir_write
    def import_artifacts(
        self,
        *,
        script_file: Path | None = None,
        subtitles_file: Path | None = None,
        narration_file: Path | None = None,
        segment_audio: list[tuple[int, Path]] | None = None,
        bgm_file: Path | None = None,
        cuts_file: Path | None = None,
        timeline_file: Path | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Validate and import external artifacts or NLE XML timelines into the workdir."""
        from ..media.edit_import import parse_timeline_xml

        segment_audio = list(segment_audio or [])
        if not any(
            (script_file, subtitles_file, narration_file, segment_audio, bgm_file, cuts_file, timeline_file)
        ):
            raise ValueError(t("error.import_nothing"))

        info = self._saved_video_info()
        existing_script_data = _read_dict_json(self.script_path)
        segments = _load_segments(existing_script_data)

        warnings: list[str] = []
        imported_items: list[dict[str, Any]] = []
        script_mutated = False
        cuts_to_write: CutList | None = None
        cuts_remove = False
        parsed_cues = None

        # 1. Validate all inputs before writing anything.
        if script_file is not None:
            src_script = script_file.expanduser().resolve()
            if not src_script.is_file():
                raise ValueError(f"Script file not found: {src_script}")
            if src_script.suffix.lower() == ".md":
                if not segments:
                    raise ValueError(
                        "Cannot import a script.md table before script.json exists in the workdir."
                    )
                updated_texts = _parse_script_md_updates(src_script)
                if not updated_texts:
                    raise ValueError(f"No valid segment rows found in {src_script.name}")
                by_id = {seg.id: seg for seg in segments}
                unknown = sorted(sid for sid in updated_texts if sid not in by_id)
                for sid in unknown:
                    warnings.append(f"Ignored unknown segment {sid} in {src_script.name}.")
                updated_count = 0
                for sid, new_text in updated_texts.items():
                    if sid in by_id and by_id[sid].text != new_text:
                        by_id[sid].text = new_text
                        by_id[sid].action_evidence = None
                        updated_count += 1
                script_mutated = True
                imported_items.append(
                    {"kind": "script", "source": src_script.name, "segments_updated": updated_count}
                )
            else:
                raw_script = read_json(src_script, None)
                if not isinstance(raw_script, dict):
                    raise ValueError(f"Script file must be a JSON object: {src_script}")
                new_segments = _load_segments(raw_script)
                if not new_segments:
                    raise ValueError(f"Script JSON has no valid 'segments' entries: {src_script}")
                segments = new_segments
                existing_script_data = {**existing_script_data, **raw_script}
                script_mutated = True
                imported_items.append(
                    {"kind": "script", "source": src_script.name, "segments": len(segments)}
                )

        if subtitles_file is not None:
            src_srt = subtitles_file.expanduser().resolve()
            parsed_cues, srt_warnings = validate_srt(src_srt)
            warnings.extend(srt_warnings)
            imported_items.append(
                {"kind": "subtitles", "source": src_srt.name, "cues": len(parsed_cues)}
            )

        if narration_file is not None:
            src_nar = narration_file.expanduser().resolve()
            if not src_nar.is_file():
                raise ValueError(f"Narration audio file not found: {src_nar}")
            imported_items.append({"kind": "narration", "source": src_nar.name})

        if segment_audio:
            if not segments:
                raise ValueError("Cannot import per-segment audio before script.json exists.")
            by_id = {seg.id: seg for seg in segments}
            for seg_id, path in segment_audio:
                resolved = path.expanduser().resolve()
                if seg_id not in by_id:
                    raise ValueError(f"Segment {seg_id} does not exist in script.json.")
                if not resolved.is_file():
                    raise ValueError(f"Segment {seg_id} audio file not found: {resolved}")
                imported_items.append(
                    {"kind": "segment_audio", "segment_id": seg_id, "source": resolved.name}
                )

        if bgm_file is not None:
            src_bgm = bgm_file.expanduser().resolve()
            if not src_bgm.is_file():
                raise ValueError(f"BGM file not found: {src_bgm}")
            if src_bgm.suffix.lower() not in AUDIO_EXTS:
                raise ValueError(
                    f"Unsupported BGM extension {src_bgm.suffix!r} (supported: {', '.join(sorted(AUDIO_EXTS))})"
                )
            imported_items.append({"kind": "bgm", "source": src_bgm.name})

        if cuts_file is not None:
            src_cuts = cuts_file.expanduser().resolve()
            if not src_cuts.is_file():
                raise ValueError(f"Cuts file not found: {src_cuts}")
            raw_cuts = read_json(src_cuts, None)
            if not isinstance(raw_cuts, dict):
                raise ValueError(f"Cuts file must be a JSON object: {src_cuts}")
            if not raw_cuts.get("source_duration") and info.duration > 0:
                raw_cuts = {**raw_cuts, "source_duration": info.duration}
            cuts_to_write = CutList.from_dict(raw_cuts)
            cuts_to_write.validate(info.duration if info.duration > 0 else None)
            imported_items.append(
                {
                    "kind": "cuts",
                    "source": src_cuts.name,
                    "clips": len(cuts_to_write.clips),
                    "edited_duration": cuts_to_write.edited_duration,
                }
            )

        timeline_plan = None
        if timeline_file is not None:
            src_xml = timeline_file.expanduser().resolve()
            timeline_plan = parse_timeline_xml(
                src_xml,
                source_duration=info.duration,
                existing_segments=segments,
            )
            warnings.extend(timeline_plan.warnings)
            if timeline_plan.cuts_changed and timeline_plan.cuts is not None:
                cuts_to_write = timeline_plan.cuts
            elif self.cuts_path.is_file() and timeline_plan.cuts is None:
                cuts_remove = True
            if segments:
                by_id = {seg.id: seg for seg in segments}
                for seg_id, start_s in timeline_plan.segment_starts.items():
                    if seg_id in by_id:
                        by_id[seg_id].start_override = start_s
                        by_id[seg_id].enabled = True
                        script_mutated = True
                for seg_id, gain_db in timeline_plan.segment_gains.items():
                    if seg_id in by_id:
                        by_id[seg_id].gain_db = gain_db
                        script_mutated = True
                for seg_id in timeline_plan.disabled_segment_ids:
                    if seg_id in by_id:
                        by_id[seg_id].enabled = False
                        script_mutated = True
            imported_items.append(
                {
                    "kind": "timeline",
                    "format": timeline_plan.source_format,
                    "source": src_xml.name,
                    "cuts_changed": timeline_plan.cuts_changed,
                    "segments_updated": len(timeline_plan.matched_segment_ids),
                    "segments_disabled": len(timeline_plan.disabled_segment_ids),
                }
            )

        if segment_audio:
            audio_ids = {segment_id for segment_id, _ in segment_audio}
            for segment in segments:
                if segment.id in audio_ids:
                    segment.enabled = True
            script_mutated = True
        cut_disabled, lost_evidence = self._check_cut_narration(cuts_to_write, segments, warnings)
        script_mutated |= cut_disabled

        # Predict affected stages for dry_run.
        predicted_stages = _predict_import_stages(
            has_script=script_mutated,
            has_segment_audio=bool(segment_audio),
            has_narration=narration_file is not None,
            has_subtitles=subtitles_file is not None,
            has_bgm=bgm_file is not None,
            has_cuts=(cuts_to_write is not None or cuts_remove),
        )

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "workdir": str(self.workdir),
                "imported": imported_items,
                "warnings": warnings,
                "narration_evidence_lost": lost_evidence,
                "affected_stages": predicted_stages,
                "timeline": timeline_plan.to_dict() if timeline_plan is not None else None,
            }

        # 2. Persist changes atomically.
        if script_mutated or cuts_to_write is not None or cuts_remove or segment_audio:
            self._save_history_snapshot("import")

        if segment_audio:
            self.imports_dir.mkdir(parents=True, exist_ok=True)
            by_id = {seg.id: seg for seg in segments}
            for seg_id, path in segment_audio:
                dst_wav = self.imports_dir / f"seg_{seg_id:03d}.wav"
                duration = normalize_audio_wav(path.expanduser().resolve(), dst_wav, channels=1, sample_rate=48000)
                by_id[seg_id].audio_override = f"imports/{dst_wav.name}"
                by_id[seg_id].duration = duration

        if script_mutated:
            self._write_script_data(segments, existing_script_data)

        if cuts_to_write is not None:
            save_cuts(self.cuts_path, cuts_to_write)
            self._sync_manifest_cuts()
        elif cuts_remove and self.cuts_path.is_file():
            self.cuts_path.unlink()
            self._sync_manifest_cuts()

        if narration_file is not None:
            nar_duration = normalize_audio_wav(
                narration_file.expanduser().resolve(),
                self.narration_path,
                channels=1,
                sample_rate=48000,
            )
            if not self.timeline_path.is_file():
                active = [seg for seg in segments if seg.enabled]
                if active:
                    total_chars = max(1, sum(max(1, len(seg.text)) for seg in active))
                    cursor = 0.0
                    fallback_segs: list[NarrationSegment] = []
                    for seg in active:
                        share = nar_duration * (max(1, len(seg.text)) / total_chars)
                        seg_end = round(min(nar_duration, cursor + share), 3)
                        fallback_segs.append(
                            replace(
                                seg,
                                audio_path=str(self.narration_path),
                                start=round(cursor, 3),
                                end=seg_end,
                                duration=round(max(0.0, seg_end - cursor), 3),
                            )
                        )
                        cursor = seg_end
                else:
                    fallback_segs = [
                        NarrationSegment(
                            id=1,
                            scene_ids=[],
                            text="",
                            audio_path=str(self.narration_path),
                            duration=nar_duration,
                            start=0.0,
                            end=nar_duration,
                        )
                    ]
                save_timeline(self.timeline_path, fallback_segs)
            # Mark TTS checkpoint up-to-date so resume does not overwrite imported narration.wav,
            # while subtitles/mix/render detect the new narration.wav hash as stale.
            manifest = _read_dict_json(self.manifest_path)
            manifest["narration_source"] = "imported"
            artifact_inputs = manifest.get("artifact_inputs")
            if not isinstance(artifact_inputs, dict):
                artifact_inputs = {}
            artifact_inputs["tts"] = self.stage_inputs.capture("tts")
            manifest["artifact_inputs"] = artifact_inputs
            atomic_write_json(self.manifest_path, manifest)

        if parsed_cues is not None:
            write_srt(parsed_cues, self.subtitles_path)
            # Keep subtitles stage current so resume does not overwrite imported subtitles.srt.
            manifest = _read_dict_json(self.manifest_path)
            artifact_inputs = manifest.get("artifact_inputs")
            if not isinstance(artifact_inputs, dict):
                artifact_inputs = {}
            artifact_inputs["subtitles"] = self.stage_inputs.capture("subtitles")
            manifest["artifact_inputs"] = artifact_inputs
            atomic_write_json(self.manifest_path, manifest)

        if bgm_file is not None:
            self.imports_dir.mkdir(parents=True, exist_ok=True)
            src_bgm = bgm_file.expanduser().resolve()
            safe_stem = "".join(ch if ch.isalnum() or ch in {"_", "-", "."} else "_" for ch in src_bgm.name)
            dst_bgm = self.imports_dir / f"bgm_{safe_stem}"
            shutil.copyfile(src_bgm, dst_bgm)
            self.bgm_source = dst_bgm
            self.bgm_metadata = bgm_metadata(src_bgm)
            manifest = _read_dict_json(self.manifest_path)
            manifest["bgm_source"] = str(dst_bgm)
            manifest["bgm_metadata"] = self.bgm_metadata
            manifest["no_bgm"] = False
            artifact_inputs = manifest.get("artifact_inputs")
            if not isinstance(artifact_inputs, dict):
                artifact_inputs = {}
            # Mark mix stale without deleting existing mix.wav.
            artifact_inputs["mix"] = {
                **(artifact_inputs.get("mix") or {}),
                "bgm_import": _data_key(str(dst_bgm) + str(dst_bgm.stat().st_mtime_ns)),
            }
            manifest["artifact_inputs"] = artifact_inputs
            atomic_write_json(self.manifest_path, manifest)

        self._record_import_audit(imported_items)
        status = workdir_status(self.workdir)
        return {
            "ok": True,
            "dry_run": False,
            "workdir": str(self.workdir),
            "imported": imported_items,
            "warnings": warnings,
            "narration_evidence_lost": lost_evidence,
            "affected_stages": status["pending_stages"],
            "next_stage": status["next_stage"],
            "next_command": status["next_command"],
            "resume_command": status["resume_command"],
            "timeline": timeline_plan.to_dict() if timeline_plan is not None else None,
        }

    def _trim_black_edges(self, info: VideoInfo) -> tuple[CutList | None, list[dict[str, Any]]]:
        if not self.video.is_file():
            raise RuntimeError(t("error.tune_trim_source", path=self.video))
        duration = round(info.duration, 3)
        edge_tolerance = max(0.05, 1.0 / info.fps) if info.fps > 0 else 0.05
        black = detect_black_intervals(self.video)
        head = max((end for start, end in black if start <= edge_tolerance), default=0.0)
        tail = min((start for start, end in black if end >= duration - edge_tolerance), default=duration)
        head, tail = round(head, 3), round(tail, 3)
        if not black or (head <= 0 and tail >= duration):
            return None, []
        if tail - head < MIN_CLIP_SECONDS:
            raise ValueError(t("error.tune_trim_all_black"))
        if head > 0:
            head = round(preserve_edge_fade(self.video, head, duration, leading=True), 3)
            if head < 0.5:
                head = 0.0
        if tail < duration:
            tail = round(preserve_edge_fade(self.video, tail, duration, leading=False), 3)
            if round(duration - tail, 3) < 0.5:
                tail = duration
        if head <= 0 and tail >= duration:
            return None, []
        cuts = self.load_cuts() or build_keep_cuts([(0.0, duration)], duration)
        kept = []
        suggestions = []
        for clip in cuts.clips:
            start, end = max(clip.start, head), min(clip.end, tail)
            if clip.start < min(clip.end, head):
                suggestions.append({"start": clip.start, "end": min(clip.end, head), "reason": "leading_black"})
            if max(clip.start, tail) < clip.end:
                suggestions.append({"start": max(clip.start, tail), "end": clip.end, "reason": "trailing_black"})
            if end - start >= MIN_CLIP_SECONDS:
                kept.append(replace(clip, start=start, end=end))
            elif end > start:
                raise ValueError(t("error.tune_trim_short_clip", id=clip.id))
        if not suggestions:
            return None, []
        result = CutList(kept, duration)
        result.validate(duration)
        return result, suggestions

    def _cut_preview_inputs(self) -> _CutPreviewInputs:
        source_revision = self.stage_inputs.source_key()
        if not source_revision or not self.scenes_path.is_file():
            raise self._missing_input(self.scenes_path, "analyze", str(self.workdir))
        self._require_current(("vlm",))
        info, scenes = load_scenes(self.scenes_path)
        if Path(info.path).resolve() != self.video:
            raise self._missing_input(self.scenes_path, "analyze", str(self.workdir))
        duration = round(info.duration, 3)
        saved_cuts = self.load_cuts()
        cuts = saved_cuts or build_keep_cuts([(0.0, duration)], duration)
        script = _read_dict_json(self.script_path)
        revisions = {
            "source_revision": source_revision,
            "analysis_revision": sha1_text(self.scenes_path.read_text(encoding="utf-8")),
            "cuts_revision": _data_key(saved_cuts.to_dict() if saved_cuts is not None else None),
            "script_revision": _data_key(script),
        }
        return info, scenes, cuts, _load_segments(script), revisions

    def suggest_cuts(self) -> dict[str, Any]:
        """Preview removals of quiet stationary holds around confirmed source actions."""
        return self._suggest_cuts(*self._cut_preview_inputs())

    def _suggest_cuts(
        self, info: VideoInfo, scenes: list[Scene], cuts: CutList, segments: list[NarrationSegment],
        revisions: dict[str, str], *, forecast_timing: bool = True,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": True, "dry_run": True, "workdir": str(self.workdir), "cut_suggestions": [],
            "cut_preview_version": CUT_PREVIEW_VERSION, **revisions, "proposed_cuts": None, "seconds_saved": 0.0,
            "narration_timing": {"status": "not_applicable", "conflicts": [], "unmeasured_segment_ids": []},
        }
        if not cuts.in_source_order:
            result["warnings"] = [t("tune.suggest_source_order")]
            return result
        contexts = _pause_contexts(scenes, self._degraded_scene_ids(require_complete_reviews=True))
        planned, suggestions = cuts, []
        tolerance = min(0.10, max(0.05, 1.0 / info.fps)) if info.fps > 0 else 0.05
        for index, leading in ((0, True), (-1, False)):
            clip = planned.clips[index]
            edge = clip.start if leading else clip.end
            context = next((windows for windows in contexts if (
                windows[0].start <= edge < windows[-1].end if leading else windows[0].start < edge <= windows[-1].end
            )), None)
            if context is None:
                continue
            windows = [scene for scene in context if scene.start < clip.end and scene.end > clip.start]
            edge_scene = windows[0] if leading else windows[-1]
            single_clip = replace(cuts, clips=[clip])
            kept_scenes, _ = project_source_scenes(self.video, single_clip, windows)
            confirmed = [action for scene in kept_scenes for action in scene.confirmed_actions]
            if not confirmed:
                continue
            action_ranges = [_protected_action_span(action) for scene in windows for action in scene.timed_actions]
            protected = [(left, right) for left, right in action_ranges if left < clip.end and right >= clip.start]
            action_start = min(left for left, _ in protected)
            action_end = max(right for _, right in protected)
            picture_ranges = {(change["time"], change["time"]) for window in windows for change in window.picture_changes
                              if change["kind"] == "picture_change" and clip.start <= change["time"] < clip.end}
            picture_ranges.update(
                interval for window in scenes for change in window.picture_changes
                if (interval := gradual_picture_range(change)) is not None
                and interval[0] < min(clip.end, windows[-1].end) and interval[1] > max(clip.start, windows[0].start)
            )
            visibility_ranges = {span for window in windows for span in _uncertain_visibility_spans(window)
                                 if span[0] < clip.end and span[1] >= clip.start}
            frame_fact_ranges = _frame_fact_spans(kept_scenes)
            interaction_ranges = {
                (left, right) for left, right in _interaction_review_spans(windows)
                if left < clip.end and clip.start <= right
            }
            protected_ranges = picture_ranges | visibility_ranges | frame_fact_ranges | interaction_ranges
            protected_ranges.add((action_start, action_end))
            first = min(left for left, _ in protected_ranges)
            last = max(right for _, right in protected_ranges)
            low, high = (edge, min(clip.end, first - .5, edge + 8.0)) if leading else (
                max(clip.start, last + .5, edge - 8.0), edge
            )
            if high - low < 1.5:
                continue
            hold = detect_stationary_edge(self.video, low, high, leading=leading, tolerance=tolerance)
            registration = None
            if hold is None and not leading and any(
                _protected_action_span(action)[1] == action_end
                and any(key in action for key in ("placement_evidence", "supported_release_evidence"))
                for action in confirmed
            ):
                registration = registered_stationary_tail(self.video, low, high, tolerance=tolerance)
                if registration is not None:
                    hold = registration.interval
            if hold is None:
                continue
            start, end = (edge, math.floor((hold[1] - .5) * 1000 + 1e-6) / 1000) if leading else (
                math.ceil((hold[0] + .5) * 1000 - 1e-6) / 1000, edge
            )
            if round(end - start, 3) < .75:
                continue
            if info.has_audio and not has_silent_interval(self.video, start, end):
                shortened = _edge_silence_removal(self.video, hold, start, end, leading=leading)
                if shortened is None:
                    continue
                start, end = shortened
            if round(end - start, 3) < .75:
                continue
            proposed = _remove_preview_interval(planned, start, end)
            disabled, _ = self._check_cut_narration(proposed, [replace(segment) for segment in segments], [])
            if disabled:
                continue
            planned = proposed
            affected = {window.id for window in windows if window.start < end and window.end > start}
            suggestions.append({
                "id": "head" if leading else "tail",
                "start": start, "end": end, "seconds_saved": round(end - start, 3),
                "reason": "stationary_leadin" if leading else "stationary_tail",
                "evidence": {
                    "scene_id": edge_scene.id, "stationary_interval": [round(time, 3) for time in hold],
                    "protected_action": [action_start, action_end],
                    **({"protected_picture_changes": [list(span) for span in sorted(picture_ranges)]} if picture_ranges else {}),
                    **({"protected_visibility": [list(span) for span in sorted(visibility_ranges)]} if visibility_ranges else {}),
                    **({"protected_frame_facts": [list(span) for span in sorted(frame_fact_ranges)]} if frame_fact_ranges else {}),
                    **({"protected_interaction_reviews": [list(span) for span in sorted(interaction_ranges)]}
                       if interaction_ranges else {}),
                    **({"camera_registration": {
                        "camera_motion_px": registration.camera_motion_px, "sampled_frames": registration.sampled_frames,
                        "layers": registration.layers,
                    }} if registration is not None else {}),
                    "audio": "silent_below_minus_50_db" if info.has_audio else "no_audio_stream",
                },
                "narration_segment_ids": [segment.id for segment in segments if segment.enabled and affected.intersection(segment.scene_ids)],
            })
        planned, pauses = self._suggest_stationary_pauses(info, contexts, planned, segments, tolerance)
        suggestions.extend(pauses)
        if suggestions:
            result.update(cut_suggestions=suggestions, proposed_cuts=planned.to_dict(),
                          seconds_saved=round(cuts.edited_duration - planned.edited_duration, 3))
        if forecast_timing and suggestions:
            timing = self._cut_narration_timing(info, scenes, planned, segments)
            result["narration_timing"] = timing
            if notice := _cut_timing_notice(timing):
                result.setdefault("warnings", []).append(notice)
        return result

    def _cut_narration_timing(
        self, info: VideoInfo, scenes: list[Scene], cuts: CutList | None, segments: list[NarrationSegment],
    ) -> dict[str, Any]:
        active = [segment for segment in segments if segment.enabled]
        if cuts is None or not active:
            return {"status": "not_applicable", "conflicts": [], "unmeasured_segment_ids": []}
        durations = cached_segment_durations(
            segments, self.workdir, self.tts_dir, self.settings,
            shared_dir=tts_cache_dir(self.shared_cache_root) if self.shared_cache_root is not None else None,
        )
        missing = [segment.id for segment in active if segment.id not in durations]
        # Locked starts remain predictable even if another line has no audio.
        spoken = [
            replace(segment, duration=durations[segment.id]) for segment in active
            if segment.id in durations and (not missing or segment.start_override is not None)
        ]
        if not spoken:
            return {"status": "unmeasured", "conflicts": [], "unmeasured_segment_ids": missing}
        baseline = forecast_narration_issues(
            self.video, spoken, scenes, self.load_cuts(), info.duration, self.settings,
        )
        proposed = forecast_narration_issues(self.video, spoken, scenes, cuts, info.duration, self.settings)
        # The estimate-only planner approximates the duration of speed-adjusted speech.
        tolerance = .05 if any(segment.start_override is None and not segment.audio_override for segment in spoken) else .002
        conflicts = []
        for key, issue in proposed.items():
            kind = key[1]
            if "seconds" not in issue:
                if key not in baseline:
                    conflicts.append({**issue, "kind": kind})
                continue
            limit = max(tolerance, 1 / self.settings.output_fps) if (
                kind == "outside_evidence_window" and self.settings.output_fps > 0
            ) else tolerance
            if issue["seconds"] > baseline.get(key, {}).get("seconds", 0) + limit:
                conflicts.append({**issue, "kind": kind, "seconds": round(issue["seconds"], 3)})
        status = "conflict" if conflicts else "unmeasured" if missing else "checked"
        return {"status": status, "conflicts": conflicts, "unmeasured_segment_ids": missing}

    def _suggest_stationary_pauses(
        self, info: VideoInfo, contexts: list[list[Scene]], planned: CutList, segments: list[NarrationSegment],
        tolerance: float,
    ) -> tuple[CutList, list[dict[str, Any]]]:
        suggestions = []
        for windows in contexts:
            anchors = sorted(
                ((_protected_action_span(action), scene.id, action)
                 for scene in windows for action in scene.confirmed_actions),
                key=lambda item: item[0],
            )
            if len(anchors) < 2:
                continue
            changes = []
            for change in (change for scene in windows for change in scene.picture_changes):
                interval = gradual_picture_range(change)
                separates_shots = interval is not None or change["kind"] == "picture_change"
                changes.append((interval or (change["time"], change["time"]), separates_shots))
            protected = [_protected_action_span(action) for scene in windows for action in scene.timed_actions]
            protected.extend(span for scene in windows for span in _uncertain_visibility_spans(scene))
            protected.extend(span for span, _ in changes)
            interaction_ranges = _interaction_review_spans(windows)
            for (before, before_id, previous), (after, after_id, following) in pairwise(anchors):
                low, high = before[1], min(after[0], before[1] + 8.0)
                if high - low < 1.75:
                    continue
                if any(separates_shots and start <= after[1] and before[0] < end
                       for (start, end), separates_shots in changes):
                    continue
                clip = next((clip for clip in planned.clips if clip.start <= before[0] and after[1] <= clip.end), None)
                if clip is None:
                    continue
                choice = [scene for scene in windows if scene.start <= after[1] and scene.end > before[0]]
                kept, _ = project_source_scenes(self.video, replace(planned, clips=[clip]), choice)
                confirmed = {item.id: item.confirmed_actions for item in kept}
                if previous not in confirmed.get(before_id, ()) or following not in confirmed.get(after_id, ()):
                    continue
                scene_ids = [scene.id for scene in choice]
                protected_in_gap = sorted({
                    (start, end) for start, end in (*protected, *_frame_fact_spans(kept), *interaction_ranges)
                    if start < high and low < end
                })
                holds = detect_stationary_intervals(self.video, low, high, tolerance=tolerance)
                for hold, (start, end) in (
                    (stationary, interval) for stationary in holds for interval in _quiet_pause_removals(
                        stationary, protected_in_gap, audio_source=self.video if info.has_audio else None,
                    )
                ):
                    proposed = _remove_preview_interval(planned, start, end)
                    disabled, _ = self._check_cut_narration(proposed, [replace(segment) for segment in segments], [])
                    if disabled:
                        continue
                    planned = proposed
                    suggestions.append({
                        "id": f"pause-{round(start * 1000)}-{round(end * 1000)}", "start": start, "end": end,
                        "reason": "stationary_pause", "seconds_saved": round(end - start, 3),
                        "evidence": {
                            "scene_id": before_id, "scene_ids": scene_ids,
                            "stationary_interval": [round(time, 3) for time in hold],
                            "protected_actions": [list(before), list(after)],
                            **({"protected_in_pause": [list(span) for span in protected_in_gap]}
                               if protected_in_gap else {}),
                            "audio": "silent_below_minus_50_db" if info.has_audio else "no_audio_stream",
                        },
                        "narration_segment_ids": [
                            segment.id for segment in segments
                            if segment.enabled and any(scene_id in segment.scene_ids for scene_id in scene_ids)
                        ],
                    })
        return planned, suggestions

    def _resolve_cut_preview(
        self, preview: dict[str, Any], accepted_ids: list[str], inputs: _CutPreviewInputs,
    ) -> tuple[CutList, list[dict[str, Any]], float]:
        if not isinstance(preview, dict) or type(preview.get("cut_preview_version")) is not int or (
            preview["cut_preview_version"] != CUT_PREVIEW_VERSION
        ):
            raise ValueError(t("error.cut_preview_format"))
        saved = preview.get("cut_suggestions")
        if not isinstance(saved, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in saved
        ):
            raise ValueError(t("error.cut_preview_format"))
        by_id = {row["id"]: row for row in saved}
        if len(by_id) != len(saved) or len(set(accepted_ids)) != len(accepted_ids):
            raise ValueError(t("error.cut_preview_duplicate"))
        for cut_id in accepted_ids:
            if cut_id not in by_id:
                raise ValueError(t("error.cut_preview_unknown", id=cut_id))
        _require_cut_preview_revisions(preview, inputs[-1])
        current = self._suggest_cuts(*inputs, forecast_timing=False)
        valid = {row["id"]: row for row in current["cut_suggestions"]}
        selected = []
        cuts = inputs[2]
        for cut_id in accepted_ids:
            row = valid.get(cut_id)
            if row is None or row != by_id[cut_id]:
                raise ValueError(t("error.cut_preview_mismatch", id=cut_id))
            selected.append(row)
        planned = cuts
        for row in sorted(selected, key=lambda item: item["start"]):
            planned = _remove_preview_interval(planned, row["start"], row["end"])
        return planned, selected, round(cuts.edited_duration - planned.edited_duration, 3)

    @_serialize_workdir_write
    def tune(
        self,
        *,
        segment_id: int | None = None,
        text: str | None = None,
        voice: str | None = None,
        instruct: str | None = None,
        speed: float | None = None,
        start: float | str | None = None,
        gain_db: float | None = None,
        enabled: bool | None = None,
        clear_audio_override: bool = False,
        cut_ranges: list[tuple[float, float]] | None = None,
        keep_ranges: list[tuple[float, float]] | None = None,
        reset_cuts: bool = False,
        trim_black: bool = False,
        cut_preview: dict[str, Any] | None = None,
        accepted_cut_ids: list[str] | None = None,
        undo: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Apply structured local fine-tuning edits (per-segment or Cut List)."""
        has_seg_edit = any(
            value is not None
            for value in (text, voice, instruct, speed, start, gain_db, enabled)
        ) or clear_audio_override
        has_approval = cut_preview is not None or accepted_cut_ids is not None
        if has_approval and (cut_preview is None or not accepted_cut_ids or has_seg_edit or segment_id is not None
                             or any((cut_ranges, keep_ranges, reset_cuts, trim_black, undo))):
            raise ValueError(t("error.cut_preview_approval"))
        if undo:
            return self.undo_last_edit(dry_run=dry_run)
        has_cut_edit = bool(cut_ranges or keep_ranges or reset_cuts or has_approval)
        if not has_seg_edit and not has_cut_edit and not trim_black:
            raise ValueError(t("error.tune_nothing"))
        if has_seg_edit and segment_id is None:
            raise ValueError(t("error.tune_needs_segment"))
        if sum(bool(x) for x in (cut_ranges, keep_ranges, reset_cuts, trim_black)) > 1:
            raise ValueError(t("error.tune_cuts_conflict"))

        info = self._saved_video_info()
        existing_script_data = _read_dict_json(self.script_path)
        segments = _load_segments(existing_script_data)
        changes: list[str] = []
        warnings: list[str] = []
        script_mutated = False

        if has_seg_edit:
            assert segment_id is not None
            if not segments:
                raise self._missing_input(self.script_path, "script", str(self.workdir))
            target = next((seg for seg in segments if seg.id == segment_id), None)
            if target is None:
                available = ", ".join(str(seg.id) for seg in segments)
                raise ValueError(
                    f"Segment {segment_id} not found in script.json (available: {available})."
                )
            if text is not None:
                cleaned = text.strip()
                if not cleaned:
                    raise ValueError("Segment --text cannot be empty.")
                if target.text != cleaned:
                    target.action_evidence = None
                target.text = cleaned
                changes.append(f"segment {segment_id}: updated text")
            if voice is not None:
                target.voice = "" if voice.strip().lower() in {"default", "auto"} else voice.strip()
                changes.append(f"segment {segment_id}: voice={target.voice or 'default'}")
            if instruct is not None:
                target.instruct = "" if instruct.strip().lower() == "none" else instruct.strip()
                changes.append(f"segment {segment_id}: instruct={target.instruct or 'default'}")
            if speed is not None:
                if speed < 0 or (speed > 0 and not (0.5 <= speed <= 2.0)):
                    raise ValueError("Segment --voice-speed must be 0 (default) or between 0.5 and 2.0.")
                target.speed = round(float(speed), 3)
                changes.append(f"segment {segment_id}: speed={target.speed or 'default'}")
            if start is not None:
                if isinstance(start, str) and start.strip().lower() == "auto":
                    target.start_override = None
                    changes.append(f"segment {segment_id}: start=auto")
                else:
                    start_val = float(start)
                    if start_val < 0:
                        raise ValueError("Segment --segment-start must be >= 0 or 'auto'.")
                    target.start_override = round(start_val, 3)
                    changes.append(f"segment {segment_id}: start_override={target.start_override:.3f}s")
            if gain_db is not None:
                if not (-24.0 <= gain_db <= 12.0):
                    raise ValueError("Segment --voice-volume-db must be between -24.0 and +12.0 dB.")
                target.gain_db = round(float(gain_db), 2)
                changes.append(f"segment {segment_id}: gain_db={target.gain_db:+.2f}dB")
            if enabled is not None:
                target.enabled = bool(enabled)
                changes.append(f"segment {segment_id}: enabled={target.enabled}")
            if clear_audio_override:
                target.audio_override = ""
                changes.append(f"segment {segment_id}: cleared audio_override")
            script_mutated = True

        new_cuts: CutList | None = None
        cut_result = {}
        if cut_preview is not None and accepted_cut_ids:
            new_cuts, selected, seconds = self._resolve_cut_preview(cut_preview, accepted_cut_ids, self._cut_preview_inputs())
            cut_result.update(cuts=new_cuts.to_dict(), accepted_cut_ids=accepted_cut_ids, seconds_saved=seconds)
            changes.extend(t(f"tune.{row['reason']}", start=row["start"], end=row["end"]) for row in selected)
        elif trim_black:
            new_cuts, suggestions = self._trim_black_edges(info)
            cut_result["cut_suggestions"] = suggestions
            if new_cuts is not None:
                has_cut_edit = True
                cut_result["cuts"] = new_cuts.to_dict()
                changes.extend(
                    t(f"tune.{item['reason']}", start=item["start"], end=item["end"])
                    for item in suggestions
                )
        elif cut_ranges:
            new_cuts = build_remove_cuts(cut_ranges, info.duration)
            changes.append(
                f"cuts: removed {len(cut_ranges)} range(s), kept {len(new_cuts.clips)} clip(s) "
                f"({new_cuts.edited_duration:.2f}s / {info.duration:.2f}s)"
            )
        elif keep_ranges:
            new_cuts = build_keep_cuts(keep_ranges, info.duration)
            changes.append(
                f"cuts: kept {len(new_cuts.clips)} clip(s) "
                f"({new_cuts.edited_duration:.2f}s / {info.duration:.2f}s)"
            )
        elif reset_cuts:
            changes.append("cuts: reset to full source video")

        cut_disabled, lost_evidence = self._check_cut_narration(new_cuts, segments, warnings)
        script_mutated |= cut_disabled
        cut_result["narration_evidence_lost"] = lost_evidence
        if cut_preview is not None:
            current_info, current_scenes, _, _, revisions = self._cut_preview_inputs()
            _require_cut_preview_revisions(cut_preview, revisions)
            if cut_disabled:
                raise ValueError(t("error.cut_preview_narration"))
            timing = self._cut_narration_timing(current_info, current_scenes, new_cuts, segments)
            can_apply = timing["status"] != "conflict"
            cut_result.update(can_apply=can_apply, narration_timing=timing)
            if notice := _cut_timing_notice(timing):
                if not can_apply and not dry_run:
                    raise ValueError(notice)
                warnings.append(notice)

        if dry_run:
            predicted = _predict_import_stages(
                has_script=script_mutated,
                has_segment_audio=False,
                has_narration=False,
                has_subtitles=False,
                has_bgm=False,
                has_cuts=has_cut_edit,
            )
            return {
                "ok": True,
                "dry_run": True,
                "workdir": str(self.workdir),
                "changes": changes,
                "warnings": warnings,
                "affected_stages": predicted,
                **cut_result,
            }

        if has_cut_edit or script_mutated:
            self._save_history_snapshot("tune")
        if script_mutated:
            self._write_script_data(segments, existing_script_data)
        if new_cuts is not None:
            save_cuts(self.cuts_path, new_cuts)
            self._sync_manifest_cuts()
        elif reset_cuts and self.cuts_path.is_file():
            self.cuts_path.unlink()
            self._sync_manifest_cuts()

        status = workdir_status(self.workdir)
        return {
            "ok": True,
            "dry_run": False,
            "workdir": str(self.workdir),
            "changes": changes,
            "warnings": warnings,
            "affected_stages": status["pending_stages"],
            "next_stage": status["next_stage"],
            "next_command": status["next_command"],
            "resume_command": status["resume_command"],
            **cut_result,
        }

    # ---------- stage commands ----------

    def _missing_input(self, path: Path, *next_args: str) -> RuntimeError:
        if not self.manifest_path.is_file() and not self.scenes_path.is_file():
            command = "analyze" if next_args[0] == "analyze" else "make"
            next_args = (command, str(self.video), "--workspace", str(self.workdir.parent))
        return RuntimeError(t(
            "error.missing_stage_input",
            name=path.name,
            command=shlex.join(("reachreel", *next_args)),
        ))

    def _script_language_mismatch(self, original: str) -> RuntimeError:
        language = self.settings.content_language
        return RuntimeError(t(
            "error.saved_script_language",
            original=original,
            requested=language,
            command=shlex.join((
                "reachreel", "script", str(self.workdir), "--content-language", language,
            )),
        ))

    def load_scenes_data(self) -> None:
        self._require_current(("vlm",))
        if self._scenes is not None:
            return
        try:
            info, scenes = load_scenes(self.scenes_path)
            if not scenes or Path(info.path).resolve() != self.video:
                raise ValueError("Scene analysis does not match the current video")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise self._missing_input(
                self.scenes_path, "analyze", str(self.workdir)
            ) from exc
        self._info = info
        self._scenes = scenes

    def load_script(self) -> None:
        if self._segments is not None:
            return
        data = read_json(self.script_path, {})
        segments = _load_segments(data)
        if not segments and not script_omits_narration(data):
            raise self._missing_input(self.script_path, "script", str(self.workdir))
        language = data.get("content_language")
        if language and language != self.settings.content_language:
            raise self._script_language_mismatch(language)
        self._segments = segments

    def _load_narration_inputs(self) -> None:
        self._require_current(NARRATION_STAGES)
        self.load_timeline()
        if not self.narration_path.is_file():
            raise self._missing_input(self.narration_path, STAGE_COMMANDS["tts"], str(self.workdir))

    def load_timeline(self) -> None:
        data = read_json(self.timeline_path, {})
        segments = _load_segments(data)
        if _timeline_is_ready(data, segments, narration_omitted=(
            not segments and script_omits_narration(_read_dict_json(self.script_path))
        )):
            self._segments = segments
            return
        raise self._missing_input(self.timeline_path, STAGE_COMMANDS["tts"], str(self.workdir))

    @_serialize_workdir_write
    def stage_analyze(self) -> float:
        started = time.time()
        label = stage_label("vlm")
        with progress(label, path=self.video, completion=label) as report:
            analysis_started = perf_counter()
            profile_inputs = self.stage_inputs.capture("profile")
            self.prepare_profile()
            self.refreshed_stages.add("profile")
            inputs = self.stage_inputs.capture("vlm")
            self.prepare_scenes()
            self.understand(report=report)
            elapsed_seconds = round(perf_counter() - analysis_started, 6)
            self.write_manifest(
                started=started, burned=None, announce=False,
                artifact_inputs={"profile": profile_inputs, "vlm": inputs},
                analysis_elapsed_seconds=elapsed_seconds,
            )
        return elapsed_seconds

    @_serialize_workdir_write
    def export_evidence(self, scene_id: int) -> dict[str, Any]:
        source_revision = self.stage_inputs.source_key()
        if source_revision is None or not self.scenes_path.is_file():
            raise self._missing_input(self.scenes_path, "analyze", str(self.workdir))
        self._require_current(("vlm",))
        analysis_revision = sha1_text(self.scenes_path.read_text(encoding="utf-8"))
        info, scenes = load_scenes(self.scenes_path)
        if Path(info.path).resolve() != self.video:
            raise ValueError(t("error.workdir_other_video", video=info.path, current=self.video))
        scene_index = next((index for index, scene in enumerate(scenes) if scene.id == scene_id), None)
        if scene_index is None:
            raise ValueError(t("error.evidence_scene", scene=scene_id))
        scene = scenes[scene_index]
        previous = scenes[scene_index - 1] if scene_index > 0 else None
        revision = _data_key((5, source_revision, analysis_revision))[:12]
        directory = self.workdir / "evidence" / f"scene-{scene_id:04d}-{revision}"
        if not all(path.resolve().is_relative_to(self.workdir)
                   for path in (directory, self.manifest_path, self.scenes_path)):
            raise ValueError(t("error.evidence_path"))
        with TemporaryDirectory(dir=self.workdir, prefix=".evidence-") as temporary:
            staging = Path(temporary)
            items = export_scene_evidence(self.video, scene, staging, previous_scene=previous)
            if (self.stage_inputs.source_key() != source_revision
                    or sha1_text(self.scenes_path.read_text(encoding="utf-8")) != analysis_revision):
                raise RuntimeError(t("error.evidence_changed"))
            directory.mkdir(parents=True, exist_ok=True)
            for item in items:
                if name := item["image"]:
                    path = directory / name
                    (staging / name).replace(path)
                    item["image"] = str(path)
        index = directory / "index.json"
        entry = {"index": str(index), "source_revision": source_revision, "analysis_revision": analysis_revision}
        report = {"ok": True, "schema_version": 1, "source": str(self.video), "scene_id": scene_id, **entry, "items": items}
        atomic_write_json(index, report)
        manifest = _read_dict_json(self.manifest_path) or {"video": asdict(info), "workdir": str(self.workdir)}
        entries = manifest.get("analysis_evidence") or {}
        manifest["analysis_evidence"] = {**entries, str(scene_id): entry}
        atomic_write_json(self.manifest_path, manifest)
        return report

    @_serialize_workdir_write
    def export_cut_review(self, preview: dict[str, Any], cut_id: str) -> dict[str, Any]:
        """Export the source excerpt and the simulated edit for one verified suggestion."""
        inputs = self._cut_preview_inputs()
        info, _, cuts, _, revisions = inputs
        _, selected, _ = self._resolve_cut_preview(preview, [cut_id], inputs)
        row, = selected
        start, end = row["start"], row["end"]
        clip = next(clip for clip in cuts.clips if clip.start <= start < end <= clip.end)
        before = build_keep_cuts([(max(clip.start, start - 1), min(clip.end, end + 1))], info.duration)
        after = _remove_preview_interval(before, start, end)
        revision = _data_key((1, revisions, row))[:12]
        directory = self.workdir / "evidence" / f"cut-{revision}"
        index = directory / "index.json"
        destinations = (index, directory / "before.mp4", directory / "after.mp4")
        if not all(path.resolve().is_relative_to(self.workdir)
                   for path in (*destinations, self.manifest_path, self.scenes_path)):
            raise ValueError(t("error.evidence_path"))
        report: dict[str, Any] = {
            "ok": True, "schema_version": 1, "cut_id": cut_id, "source": str(self.video), **revisions,
            "index": str(index), "removed_source_range": [start, end], "source_audio": info.has_audio,
        }
        with TemporaryDirectory(dir=self.workdir, prefix=".cut-review-") as temporary:
            staging = Path(temporary) / "bundle"
            staging.mkdir()
            for label, local_cuts in (("before", before), ("after", after)):
                name = f"{label}.mp4"
                details = render_cut_review(self.video, info, local_cuts, staging / name)
                report[label] = {**details, "path": str(directory / name)}
            _require_cut_preview_revisions(preview, self._cut_preview_inputs()[-1])
            atomic_write_json(staging / index.name, report)
            directory.parent.mkdir(parents=True, exist_ok=True)
            if directory.is_dir():
                for target in (*destinations[1:], index):
                    (staging / target.name).replace(target)
            else:
                staging.replace(directory)
        manifest = _read_dict_json(self.manifest_path) or {"video": asdict(info), "workdir": str(self.workdir)}
        entries = manifest.get("cut_review_evidence") or {}
        entry = {"index": str(index), "cut_id": cut_id, **revisions}
        manifest["cut_review_evidence"] = {**entries, revision: entry}
        atomic_write_json(self.manifest_path, manifest)
        return report

    @_serialize_workdir_write
    def export_rendered_cut_review(self) -> dict[str, Any]:
        """Export playable excerpts from the rendered file bound to the saved cuts."""
        if not self.manifest_path.resolve().is_relative_to(self.workdir):
            raise ValueError(t("error.evidence_path"))
        manifest = _read_dict_json(self.manifest_path)
        output = self.stage_inputs.artifact_path("render", manifest)
        if not output.is_file():
            raise self._missing_input(output, "render", str(self.workdir))
        self._require_current(("render", *RENDER_STAGES))
        render_inputs = (manifest.get("artifact_inputs") or {}).get("render") or {}
        rendered_key = self.stage_inputs.rendered_key(output)
        if not rendered_key or render_inputs.get("output") != rendered_key or "cuts.json" not in render_inputs:
            raise RuntimeError(self.stage_inputs.stale_message("render"))
        cuts = self.load_cuts()
        revision = _data_key((1, rendered_key, render_inputs["cuts.json"]))[:12]
        directory = self.workdir / "evidence" / f"rendered-cuts-{revision}"
        index = directory / "index.json"
        entry = {"index": str(index), "render_revision": rendered_key}
        if not index.resolve().is_relative_to(self.workdir):
            raise ValueError(t("error.evidence_path"))
        with TemporaryDirectory(dir=self.workdir, prefix=".rendered-cuts-") as temporary:
            staging = Path(temporary) / "bundle"
            staging.mkdir()
            items = export_rendered_cut_evidence(output, cuts, staging)
            destinations = [directory / item["path"] for item in items]
            if not all(path.resolve().is_relative_to(self.workdir) for path in destinations):
                raise ValueError(t("error.evidence_path"))
            for item, target in zip(items, destinations, strict=True):
                item["path"] = str(target)
            report = {"ok": True, "schema_version": 1, "rendered": str(output), **entry, "items": items}
            self._require_current(("render", *RENDER_STAGES))
            if self.stage_inputs.rendered_key() != rendered_key:
                raise RuntimeError(self.stage_inputs.stale_message("render"))
            atomic_write_json(staging / index.name, report)
            directory.parent.mkdir(parents=True, exist_ok=True)
            if directory.is_dir():
                for target in (*destinations, index):
                    (staging / target.name).replace(target)
            else:
                staging.replace(directory)
        manifest = _read_dict_json(self.manifest_path)
        manifest["rendered_cut_evidence"] = entry
        atomic_write_json(self.manifest_path, manifest)
        return report

    @_serialize_workdir_write
    def export_publishing_package(self) -> dict[str, Any]:
        return self._export_publishing_package()

    def _export_publishing_package(self) -> dict[str, Any]:
        root = self.workdir / "publish"
        if any(not path.resolve().is_relative_to(self.workdir)
               for path in (self.manifest_path, self.scenes_path, self.cuts_path, root)):
            raise RuntimeError(t("error.package_path"))

        def revisions() -> dict[str, str | None]:
            return {
                "source": self.stage_inputs.source_key(),
                "analysis": sha1_file(self.scenes_path) if self.scenes_path.is_file() else None,
                "cuts": sha1_file(self.cuts_path) if self.cuts_path.is_file() else None,
            }

        inputs = revisions()
        self._require_current(("vlm",))
        try:
            info, scenes = load_scenes(self.scenes_path)
            if not inputs["source"] or not scenes or Path(info.path).resolve() != self.video:
                raise ValueError("Scene analysis does not match the source")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise self._missing_input(
                self.scenes_path, "analyze", str(self.workdir)
            ) from exc
        try:
            cuts = self.load_cuts()
            if cuts is not None:
                cuts.validate(info.duration)
            elif self.cuts_path.exists():
                raise ValueError("The cut list could not be read")
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(t("error.package_cuts", path=self.cuts_path)) from exc

        kept = [(clip.start, clip.end) for clip in cuts.clips] if cuts else [(0.0, info.duration)]
        shots = [span for scene in scenes for span in scene.shot_spans]
        spans = [(max(start, left), min(end, right)) for start, end in kept for left, right in shots
                 if max(start, left) < min(end, right)]
        candidates = sample_cover_candidates(self.video, spans or kept)
        if not candidates and spans and spans != kept:
            candidates = sample_cover_candidates(self.video, kept)
        if not candidates:
            raise RuntimeError(t("error.package_cover"))

        visible_scenes = project_source_scenes(self.video, cuts, scenes)[0] if cuts else scenes
        degraded = self._degraded_scene_ids()
        settings = self.settings
        cover_scenes = [next((scene.id for scene in scenes if scene.start <= timestamp < scene.end), None)
                        for timestamp, _ in candidates]
        titles, description, cover_index = generate_publishing_copy(
            [scene for scene in visible_scenes if scene.id not in degraded],
            cover_scenes=cover_scenes,
            client=OllamaClient(settings.ollama_url, settings.llm_model),
            brief=settings.brief,
            content_language=settings.content_language,
        )
        source_time, jpeg = candidates[cover_index]
        with TemporaryDirectory(dir=self.workdir, prefix=".publish-") as temporary:
            staging = Path(temporary) / "package"
            staging.mkdir()
            (staging / "cover.jpg").write_bytes(jpeg)
            atomic_write_json(staging / "metadata.json", {
                "schema_version": 1,
                "content_language": settings.content_language,
                "titles": titles,
                "description": description,
                "cover": {"path": "cover.jpg", "source_time": source_time,
                          "scene_id": cover_scenes[cover_index]},
                "inputs": inputs,
            })
            if inputs != revisions():
                raise RuntimeError(t("error.package_inputs_changed"))
            root.mkdir(exist_ok=True)
            directory = root / Path(temporary).name.removeprefix(".publish-")
            staging.rename(directory)
        manifest = _read_dict_json(self.manifest_path)
        if not manifest:
            manifest = {"video": asdict(info), "workdir": str(self.workdir)}
        report = {
            "ok": True,
            "metadata": str(directory / "metadata.json"),
            "cover": str(directory / "cover.jpg"),
            "inputs": inputs,
        }
        manifest["publishing_package"] = report
        atomic_write_json(self.manifest_path, manifest)
        return report

    def stage_script(self, *, refresh_analysis: bool = False) -> None:
        if refresh_analysis or self._analysis_settings_changed():
            self.stage_analyze()
        self.run(only="script")

    def _analysis_settings_changed(self) -> bool:
        manifest = read_json(self.manifest_path, {}) or {}
        recorded = manifest.get("analysis_settings_key")
        if recorded:
            return recorded != self._analysis_settings_key()
        saved = {**(manifest.get("settings") or {}), **(manifest.get("settings_snapshot") or {})}
        return any(key in saved and saved[key] != getattr(self.settings, key)
                   for key in _ANALYSIS_OPTIONS)

    def _analysis_settings_key(self) -> str:
        return _data_key((
            public_ollama_url(self.settings.ollama_url),
            [getattr(self.settings, key) for key in _ANALYSIS_OPTIONS],
        ))

    def stage_tts(self) -> None:
        self.run(only="tts")
        LOG.info(
            "Next: reachreel subtitle %s && reachreel mix %s && reachreel render %s",
            self.workdir,
            self.workdir,
            self.workdir,
        )

    def stage_subtitle(self, *, asr_engine: str = "mlx-whisper") -> None:
        self.run(only="subtitles", asr_engine=asr_engine)
        LOG.info("Next: reachreel render %s", self.workdir)

    def stage_mix(self, *, bgm_file: Path | None = None, no_bgm: bool = False) -> None:
        self.run(only="mix", bgm_file=bgm_file, no_bgm=no_bgm)
        LOG.info("Next: reachreel render %s", self.workdir)

    # ---------- full run ----------

    def load_existing_timeline(self) -> None:
        """Load timeline data without rebuilding it (used by render-only runs)."""
        if self._segments is not None:
            return
        data = read_json(self.timeline_path, {}) or {}
        segments = _load_segments(data)
        if segments or _timeline_is_ready(
            data, segments, narration_omitted=script_omits_narration(_read_dict_json(self.script_path)),
        ):
            self._segments = segments

    def _require_render_inputs(self) -> None:
        self._require_current(NARRATION_STAGES)
        for path, command in ((self.subtitles_path, "subtitle"), (self.mix_path, "mix")):
            if not path.is_file():
                raise self._missing_input(path, command, str(self.workdir))
        self._require_current(("subtitles", "mix"))
        self.load_existing_timeline()

    def _require_current(self, stages: tuple[str, ...]) -> None:
        manifest = read_json(self.manifest_path, {}) or {}
        if stale := self.stage_inputs.first_stale(manifest, stages):
            raise RuntimeError(self.stage_inputs.stale_message(stale))

    def _run_stages(
        self,
        stages: list[str],
        *,
        started: float,
        asr_engine: str,
        bgm_file: Path | None,
        no_bgm: bool,
        burn: bool,
        explicit: bool,
        force_selected: bool = True,
    ) -> None:
        force_stage = self.force or (explicit and force_selected)
        for stage in stages:
            label = stage_label(stage)
            # The renderer reports its own encoding and publication progress.
            scope = nullcontext() if stage == "render" else progress(label, path=self.video, completion=label)
            with scope as report:
                analysis_started = perf_counter() if stage == "vlm" else None
                if stage == "render":
                    with progress(t("progress.render_preparing"), path=self.video):
                        inputs = self.stage_inputs.capture(stage)
                else:
                    inputs = self.stage_inputs.capture(stage)
                if stage == "probe":
                    self.load_video()
                elif stage == "profile":
                    self.prepare_profile(force=force_stage)
                elif stage == "vlm":
                    self.prepare_scenes()
                    self.understand(force=force_stage, report=report)
                elif stage == "script":
                    self.load_scenes_data()
                    if self._analysis_settings_changed():
                        raise RuntimeError(t("error.analysis_options_changed", command=shlex.join((
                            "reachreel", "make", str(self.workdir),
                            "--only", "analyze,script",
                        ))))
                    self.write_script(reuse=not force_stage)
                elif stage == "tts":
                    self.load_script()
                    self.load_scenes_data()
                    self.make_voice(report=report)
                    if report is not None:
                        report(t("progress.voiceover_timeline"))
                    self.make_timeline()
                elif stage == "subtitles":
                    self._load_narration_inputs()
                    self.make_subtitles(asr_engine=asr_engine)
                elif stage == "mix":
                    self._load_narration_inputs()
                    self.make_mix(bgm_file=bgm_file, no_bgm=no_bgm)
                elif stage == "render":
                    self.render_final(burn=burn)
                    if output_key := self.stage_inputs.rendered_key(self._render_destination):
                        inputs["output"] = output_key
                    if self.burned_subtitles and (ass_key := self.stage_inputs.rendered_subtitles_key()):
                        inputs["subtitles.ass"] = ass_key
                self.refreshed_stages.add(stage)
                self.write_manifest(
                    started=started,
                    burned=self.burned_subtitles,
                    announce=False,
                    artifact_inputs={stage: inputs} if inputs else None,
                    analysis_elapsed_seconds=(round(perf_counter() - analysis_started, 6)
                                              if analysis_started is not None else None),
                )

    @_serialize_workdir_write
    def run(
        self,
        *,
        asr_engine: str = "mlx-whisper",
        bgm_file: Path | None = None,
        no_bgm: bool = False,
        burn: bool = True,
        qa: bool = True,
        qa_strict: bool = False,
        only: str | list[str] | tuple[str, ...] | None = None,
        dry_run: bool = False,
        review_script: bool = False,
        package: bool = False,
        print_qa: bool = True,
        force_selected: bool = True,
        invalidate_settings_stages: tuple[str, ...] = (),
        initial_keep_range: tuple[float, float] | None = None,
    ) -> Path:
        selected = parse_only(only, allow_internal=True)
        stages = selected or list(STAGE_ORDER)
        if review_script:
            stages = review_stages(stages)
        if dry_run:
            self.print_dry_run(
                stages if (review_script or selected is not None) else None,
                qa=qa,
                qa_strict=qa_strict,
                burn=burn,
                explicit=(selected is not None) and force_selected,
                review=review_script,
                asr_engine=asr_engine,
                bgm_file=bgm_file,
                no_bgm=no_bgm,
                package=package,
            )
            return self.output_path

        started = time.time()
        self._invalidated_settings_stages = invalidate_settings_stages
        if review_script or "subtitles" in stages or not self.manifest_path.exists():
            self._subtitle_engine = asr_engine
        if initial_keep_range is not None and not (self.manifest_path.exists() or self.cuts_path.exists()):
            cuts = build_keep_cuts([initial_keep_range], self.load_video().duration)
            save_cuts(self.cuts_path, cuts)
        effective_no_bgm = self._resolve_no_bgm(no_bgm, bgm_file)
        self._no_bgm = effective_no_bgm
        self.publishing_package = None
        explicit = selected is not None
        non_qa_stages = [stage for stage in stages if stage != "qa"]
        self.executed_stages = []
        self._run_stages(
            non_qa_stages,
            started=started,
            asr_engine=asr_engine,
            bgm_file=bgm_file,
            no_bgm=effective_no_bgm,
            burn=burn,
            explicit=explicit,
            force_selected=force_selected,
        )
        self.executed_stages.extend(non_qa_stages)

        if "script" in stages and (review_script or explicit):
            self.write_script_md()
            LOG.info("Script review ready: %s", self.script_md_path)
            LOG.info("Edit %s, then continue with %s", self.script_path, shlex.join(("reachreel", "make", str(self.workdir))))
        if any(stage in stages for stage in ("tts", "subtitles", "mix", "render")):
            self.write_review()

        if (explicit and "qa" in stages) or (not explicit and qa and not review_script):
            from .qa import attach_to_manifest, print_report, run_qa

            with progress(stage_label("qa"), path=self.video):
                self.qa_report = run_qa(
                    self.workdir, strict=qa_strict, settings_override=self.settings.qa_values()
                )
                self.executed_stages.append("qa")
                if print_qa:
                    print_report(self.qa_report)
                attach_to_manifest(self.workdir, self.qa_report)
        if package:
            self.publishing_package = self._export_publishing_package()
            LOG.info("Publishing package ready: %s", self.publishing_package["metadata"])
        if explicit or review_script:
            if "render" in stages and not review_script:
                return self.output_path
            return self.stage_inputs.artifact_path(stages[-1])
        LOG.info("Done: %s (%.1fs)", self.output_path, time.time() - started)
        return self.output_path

    def dry_run_plan(
        self,
        selected: list[str] | None,
        *,
        qa: bool = True,
        qa_strict: bool = False,
        burn: bool = True,
        explicit: bool | None = None,
        review: bool = False,
        asr_engine: str = "mlx-whisper",
        bgm_file: Path | None = None,
        no_bgm: bool = False,
        package: bool = False,
    ) -> dict[str, Any]:
        """Build a structured execution plan without calling models or writing files."""
        info = self.load_video()
        if explicit is None:
            explicit = selected is not None
        if selected is not None:
            stages = list(selected)
        else:
            stages = list(STAGE_ORDER) if qa else [s for s in STAGE_ORDER if s != "qa"]
        settings = self.settings
        voice = (
            f"clone:{Path(settings.tts_ref_audio).name}"
            if settings.tts_engine == "qwen3" and settings.tts_ref_audio.strip()
            else (settings.resolved_voice() or "custom")
        )
        mode = "review_script" if review else ("selected" if explicit else "full")
        stage_entries = []
        for stage in STAGE_ORDER:
            if stage in stages:
                stage_entries.append(
                    {
                        "stage": stage,
                        "action": "run",
                        "label": stage_label(stage),
                        "note": self._stage_note(stage, explicit, asr_engine=asr_engine),
                    }
                )
            else:
                stage_entries.append(
                    {
                        "stage": stage,
                        "action": "skip",
                        "label": stage_label(stage),
                        "note": "",
                    }
                )
        return {
            "dry_run": True,
            "mode": mode,
            "video": {
                "path": str(self.video),
                "width": info.width,
                "height": info.height,
                "fps": info.fps,
                "duration": info.duration,
                "has_audio": info.has_audio,
            },
            "workdir": str(self.workdir),
            "workdir_exists": self.workdir.exists(),
            "language": {
                "content": settings.content_language,
                "tts": settings.tts_language or None,
                "asr": settings.resolved_subtitle_language(),
            },
            "style": {
                "preset": settings.resolved_style_preset(),
                "custom": bool(settings.style.strip()),
                "brief": bool(settings.brief.strip()),
            },
            "models": {
                "vlm": settings.vision_model,
                "llm": settings.llm_model,
                "tts": settings.tts_engine,
                "voice": voice,
                "asr": asr_engine,
            },
            "subtitles": {
                "preset": settings.subtitle_preset or None,
                "size": settings.subtitle_size,
                "render": settings.subtitle_render,
                "burn": burn,
            },
            "bgm": {
                "enabled": not self._resolve_no_bgm(no_bgm, bgm_file),
                "file": str(bgm_file or self._reusable_bgm() or settings.bgm_file) or None,
                "dir": str(settings.resolved_bgm_dir()),
            },
            "cache": {
                "enabled": self.shared_cache_root is not None,
                "dir": str(self.shared_cache_root) if self.shared_cache_root else None,
            },
            "render": {
                "height": settings.output_height,
                "fps": settings.output_fps,
                "burn_subtitles": burn,
            },
            "qa": {
                "enabled": qa if not explicit else ("qa" in stages),
                "strict": qa_strict,
            },
            "stages": stage_entries,
            **({"publishing_package": True} if package else {}),
        }

    def print_dry_run(
        self,
        selected: list[str] | None,
        *,
        qa: bool = True,
        qa_strict: bool = False,
        burn: bool = True,
        explicit: bool | None = None,
        review: bool = False,
        asr_engine: str = "mlx-whisper",
        bgm_file: Path | None = None,
        no_bgm: bool = False,
        package: bool = False,
    ) -> None:
        """Describe what `run` would do without touching models or writing files."""
        plan = self.dry_run_plan(
            selected,
            qa=qa,
            qa_strict=qa_strict,
            burn=burn,
            explicit=explicit,
            review=review,
            asr_engine=asr_engine,
            bgm_file=bgm_file,
            no_bgm=no_bgm,
            package=package,
        )
        video = plan["video"]
        models = plan["models"]
        render_info = plan["render"]
        run_stages = [entry["stage"] for entry in plan["stages"] if entry["action"] == "run"]
        lines = [
            t("dry_run.title"),
            "=" * 60,
            t("dry_run.video", value=video["path"]),
            t(
                "dry_run.video_meta",
                width=video["width"],
                height=video["height"],
                fps=video["fps"],
                duration=video["duration"],
                audio=t("common.audio_present")
                if video["has_audio"]
                else t("common.audio_missing"),
            ),
            t("dry_run.workdir", value=plan["workdir"])
            + ("" if plan["workdir_exists"] else t("dry_run.workdir_new")),
            (
                t("dry_run.mode_review", stages=", ".join(run_stages))
                if plan["mode"] == "review_script"
                else t("dry_run.mode_selected", stages=", ".join(run_stages))
                if plan["mode"] == "selected"
                else t("dry_run.mode_full")
            ),
            t(
                "dry_run.models",
                vlm=models["vlm"],
                llm=models["llm"],
                tts=models["tts"],
                voice=models["voice"],
            ),
            t(
                "dry_run.render",
                height=render_info["height"] or t("common.source"),
                fps=render_info["fps"] or t("common.source"),
                subtitle_mode=t(
                    "dry_run.subtitle_always_on" if render_info["burn_subtitles"] else "dry_run.subtitle_selectable"
                ),
            ),
            t("dry_run.qa", state=t("common.on") if plan["qa"]["enabled"] else t("common.off"))
            + (t("common.strict") if plan["qa"]["enabled"] and plan["qa"]["strict"] else ""),
            "",
            t("dry_run.stages"),
        ]
        for entry in plan["stages"]:
            stage = entry["stage"]
            name = stage_name(stage)
            if entry["action"] == "skip":
                lines.append(f"  [skip] {name:<11} {entry['label']}")
            else:
                lines.append(f"  [run ] {name:<11} {entry['label']}  {entry['note']}")
        if package:
            lines.append(t("dry_run.package"))
        lines += [
            "",
            t("dry_run.dry_only"),
        ]
        print("\n".join(lines))

    def run_summary(
        self,
        output: Path,
        *,
        review_script: bool = False,
        qa_strict: bool = False,
    ) -> dict[str, Any]:
        """Build a machine-readable summary for a completed ``run`` invocation."""
        status = workdir_status(self.workdir)
        exit_code = (
            self.qa_report.exit_code(strict=qa_strict)
            if self.qa_report is not None
            else 0
        )
        qa_payload = None
        if self.qa_report is not None:
            qa_payload = {
                **self.qa_report.to_dict(),
                "exit_code": exit_code,
            }
        last_artifact = (
            str(self.stage_inputs.artifact_path(self.executed_stages[-1]))
            if self.executed_stages
            else str(output)
        )
        return {
            "ok": exit_code == 0,
            "exit_code": exit_code,
            "dry_run": False,
            "workdir": str(self.workdir),
            "video": str(self.video),
            "output": str(output),
            "last_artifact": last_artifact,
            "stages_executed": list(self.executed_stages),
            "review_script": review_script,
            "burned_subtitles": self.burned_subtitles,
            "artifacts": status["artifacts"],
            "quality_flags": status["quality_flags"],
            **({"narration_status": status["narration_status"]} if "narration_status" in status else {}),
            "qa": qa_payload,
            **({"publishing_package": self.publishing_package} if self.publishing_package else {}),
            "next_stage": status["next_stage"],
            "next_command": status["next_command"],
            "resume_command": status["resume_command"],
        }

    def _stage_note(
        self,
        stage: str,
        explicit: bool,
        *,
        asr_engine: str = "mlx-whisper",
    ) -> str:
        def exists(name: str) -> bool:
            return (self.workdir / name).exists()

        if stage == "probe":
            data = read_json(self.scenes_path, {}) or {}
            count = len(data.get("scenes", []) or [])
            return (
                t("stage_note.probe_reuse", count=count)
                if count
                else t("stage_note.probe_new")
            )
        if stage == "profile":
            saved = _read_dict_json(self.profile_path)
            profile = VideoProfile.from_dict(saved.get("profile"))
            if profile is None:
                return t("stage_note.profile_new")
            return t(
                "stage_note.profile_reuse",
                genre=profile.genre,
                strategy=profile.narration_strategy,
            )
        if stage == "vlm":
            data = read_json(self.scenes_path, {}) or {}
            count = len(data.get("scenes", []) or [])
            cache = read_json(self.vlm_cache_path, {}) or {}
            cached = len(cache.get("scenes", {}) or {})
            prefix = (
                t("stage_note.vlm_prefix", count=count)
                if count
                else t("stage_note.vlm_required")
            )
            if explicit:
                return t("stage_note.vlm_force", prefix=prefix)
            return t("stage_note.vlm_cache", prefix=prefix, cached=cached)
        if stage == "script":
            if explicit:
                return t("stage_note.script_rewrite")
            if not exists("script.json"):
                return t("stage_note.script_new")
            saved_profile = (read_json(self.script_path, {}) or {}).get("video_profile")
            if not self.profile_path.is_file():
                # The upcoming whole-video pass changes what the script is built from.
                return t("stage_note.script_profile_changed")
            current = self.load_profile()
            if (current.to_dict() if current is not None else None) != saved_profile:
                return t("stage_note.script_profile_changed")
            return t("stage_note.script_reuse")
        if stage == "tts":
            audio_count = 0
            if self.tts_dir.exists():
                audio_count = sum(1 for _ in self.tts_dir.glob("*.wav"))
            return t("stage_note.tts", count=audio_count)
        if stage == "subtitles":
            if asr_engine == "none":
                return t("stage_note.subtitles_timeline")
            return t("stage_note.subtitles")
        if stage == "mix":
            return t("stage_note.mix")
        if stage == "render":
            key = "stage_note.render_hard" if self.settings.burn_subtitles else "stage_note.render_soft"
            return t(key, name=self._render_destination.name)
        if stage == "qa":
            return t("stage_note.qa")
        return ""

    def write_script_md(self) -> Path:
        """Write a human-readable script preview with estimated placement."""
        duration = self.effective_duration()
        segments = self._segments or []
        scenes = self.effective_scenes() if self._scenes is not None else []
        cps = max(0.1, self.settings.resolved_speech_chars_per_second())
        estimates = [
            replace(
                segment,
                audio_path="",
                duration=max(1.0, len(segment.text) / cps),
                start=0.0,
                end=0.0,
            )
            for segment in segments
        ]
        if scenes:
            place_segments(
                estimates, scenes, duration, self.settings, estimate_only=True,
                evidence_windows=narration_windows(self.video, estimates, scenes, self.load_cuts()),
            )
        plan = _read_dict_json(self.script_path).get("narration_plan")
        plan_lines = []
        if isinstance(plan, dict) and plan.get("strategy"):
            strategy = str(plan["strategy"])
            plan_lines.append(t("script_md.approach", value=t(f"script_md.strategy_{strategy}")))
            plan_lines.extend(f"- **{label}** {value}" for label, value in editorial_rows(plan))
            if type(budget := plan.get("target_chars")) is int:
                plan_lines.append(t("script_md.budget", count=budget))
        lines = [
            f"# {t('script_md.title', name=self.video.stem)}",
            "",
            t("script_md.video", path=self.video),
            t("script_md.language", language=self.settings.content_language),
            t("script_md.scenes", count=len(scenes)),
            t("script_md.segments", count=len(segments)),
            *plan_lines,
            *([narration_status_text(omission)] if (omission := self.narration_status) else []),
            t("script_md.characters", count=sum(len(s.text) for s in segments if s.enabled)),
            t(
                "script_md.estimated",
                seconds=sum(s.duration for s in estimates if s.enabled),
                video_seconds=duration,
            ),
            "",
            t("script_md.section"),
            "",
            t("script_md.table_header"),
            "|---|---|---|---|---|---|",
        ]
        degraded = self._degraded_scene_ids()
        by_id = {scene.id: scene for scene in scenes}
        source_by_id = {scene.id: scene for scene in self._scenes or []}
        original = {sid: scene for sid, scene in source_by_id.items() if sid not in degraded}
        retained = {sid: scene for sid, scene in by_id.items() if sid not in degraded}
        for segment in estimates:
            scene_ids = ", ".join(str(scene_id) for scene_id in segment.scene_ids)
            evidence = []
            for scene_id in segment.scene_ids:
                scene = by_id.get(scene_id)
                summary = ""
                if scene is not None and scene_id not in degraded:
                    summary = " ".join(
                        part for part in (scene.summary, *scene.untimed_actions, *scene.details, *scene.subjects)
                        if part and not scene_claim_conflicts(scene, part)
                    )
                source = source_by_id.get(scene_id)
                source_range = t("script_md.source_range", start=source.start, end=source.end) if source else ""
                evidence.append(f"{scene_id}{source_range}: {summary or t('script_md.missing_evidence')}")
            evidence.extend(_witness_labels(segment, original, retained))
            lines.append(
                f"| {segment.id} | {scene_ids} | {segment.start:.1f} | "
                f"{segment.end:.1f} | {_markdown_cell(segment.text)} | "
                f"{_markdown_cell(' / '.join(evidence) or t('script_md.missing_evidence'))} |"
            )
        action_candidates = []
        for scene in scenes:
            if scene.id in degraded:
                continue
            for action in scene.timed_actions:
                line = t(
                    "script_md.action_candidate", scene=scene.id, start=action["start"], end=action["end"],
                    first=action["from_frame"], last=action["to_frame"], text=_markdown_cell(action["text"]),
                )
                if gap := action_visibility_gap(action, scene.visibility):
                    line += " " + t("script_md.action_review_only", time=gap["time"], state=gap["state"])
                action_candidates.append(line)
        if action_candidates:
            lines += ["", t("script_md.actions_section"), "", *action_candidates]
        if self.settings.brief.strip():
            lines += ["", t("script_md.brief", brief=_markdown_cell(self.settings.brief))]
        lines += [
            "",
            t("script_md.section_edit"),
            "",
            t("script_md.edit_hint", workdir=self.workdir),
            "",
        ]
        self.script_md_path.write_text("\n".join(lines), encoding="utf-8")
        return self.script_md_path

    def write_review(self) -> None:
        info = self.load_video()
        segments = self._segments or []
        scenes = self._scenes
        if scenes is None:
            with suppress(OSError, ValueError, KeyError, TypeError):
                cached_info, cached_scenes = load_scenes(self.scenes_path)
                if Path(cached_info.path).resolve() == self.video:
                    scenes = cached_scenes
        source_scenes = {scene.id: scene for scene in scenes or []}
        cuts = self.load_cuts()
        projected = project_source_scenes(self.video, cuts, scenes)[0] if cuts is not None and scenes else scenes
        degraded = self._degraded_scene_ids()
        original = {sid: scene for sid, scene in source_scenes.items() if sid not in degraded}
        retained = {scene.id: scene for scene in projected or [] if scene.id not in degraded}
        lines = [
            f"# {self.video.stem}",
            "",
            t(
                "review.output",
                name=self.output_path.name,
                width=info.width,
                height=info.height,
                duration=cuts.edited_duration if cuts is not None else info.duration,
            ),
            t("review.subtitles"),
            t(
                "review.narration",
                segments=len(segments),
                characters=sum(len(s.text) for s in segments),
            ),
            *([narration_status_text(omission)] if (omission := self.narration_status) else []),
            t("review.bgm", path=self.bgm_path)
            if self.bgm_source and self.bgm_path.exists()
            else t("review.bgm_none"),
            "",
            t("review.section_narration"),
            "",
            t("review.table_header"),
            "|---|---|---|---|",
        ]
        for segment in segments:
            witnesses = _witness_labels(segment, original, retained)
            ranges = ", ".join(witnesses) if witnesses else ", ".join(
                f"{source_scenes[sid].start:.3f}-{source_scenes[sid].end:.3f}s"
                for sid in segment.scene_ids if sid in source_scenes
            )
            lines.append(
                f"| {segment.id} | {segment.start:.1f}-{segment.end:.1f}s | "
                f"{_markdown_cell(segment.text)} | {_markdown_cell(ranges)} |"
            )
        shot_ends = {scene.id: scene.end for scene in projected or []}
        overflow = []
        for segment in segments:
            ends = [shot_ends[scene_id] for scene_id in segment.scene_ids if scene_id in shot_ends]
            if segment.audio_path and ends and segment.end - max(ends) > 0.05:
                overflow.append(t("review.shot_overflow", id=segment.id, seconds=segment.end - max(ends)))
        if overflow:
            lines += ["", t("review.section_shot_budget"), "", *overflow]
        lines += [
            "",
            t("review.section_edit"),
            "",
            t("review.edit_hint"),
            "",
        ]
        (self.workdir / "review.md").write_text("\n".join(lines), encoding="utf-8")

    def write_manifest(
        self,
        *,
        started: float,
        burned: bool | None,
        announce: bool = True,
        artifact_inputs: dict[str, dict[str, str]] | None = None,
        analysis_elapsed_seconds: float | None = None,
    ) -> None:
        info = self.load_video()
        segments = self._segments or []
        existing = read_json(self.manifest_path, {}) or {}
        previous = existing.get("settings") or {}
        invalidated = set(self.refreshed_stages)
        if invalidated - {"probe"}:
            invalidated.add("qa")
        if burned is None:
            burned = bool(previous.get("burned_subtitles", False))
        kept_flags = [
            flag
            for flag in (existing.get("quality_flags") or [])
            if isinstance(flag, dict)
            and _flag_stage(str(flag.get("code") or "")) not in invalidated
        ]
        cuts = self.load_cuts()
        active_segments = [s for s in segments if s.enabled]
        render_inputs = (artifact_inputs or {}).get("render")
        output = self.stage_inputs.artifact_path("render", existing) if render_inputs is None else self._render_destination
        data = {
            **existing,
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "video": asdict(info),
            "workdir": str(self.workdir),
            "output": str(output),
            **({"batch_report": str(self.batch_report), "batch_html": str(self.batch_report.with_suffix(".html"))}
               if self.batch_report is not None else {}),
            "cuts": cuts.to_dict() if cuts is not None else None,
            "settings": {
                "vision_model": self.settings.vision_model,
                "llm_model": self.settings.llm_model,
                "tts_engine": self.settings.tts_engine,
                "voice": self.settings.resolved_voice(),
                "subtitle_model": self.settings.subtitle_model,
                "bgm": (
                    str(self.bgm_path) if self.bgm_source and self.bgm_path.exists()
                    else None if self.bgm_disabled else previous.get("bgm")
                ),
                "burned_subtitles": burned,
            },
            "settings_snapshot": settings_to_dict(self.settings),
            **({"subtitle_engine": self._subtitle_engine} if self._subtitle_engine else {}),
            "bgm_source": (
                str(self.bgm_source) if self.bgm_source
                else None if self.bgm_disabled else existing.get("bgm_source")
            ),
            "cache": {
                "enabled": self.shared_cache_root is not None,
                "dir": str(self.shared_cache_root) if self.shared_cache_root else None,
                "video_key": self.video_cache_key() if self.shared_cache_root else None,
            },
            "bgm_metadata": self.bgm_metadata
            or (existing.get("bgm_metadata") if not self.bgm_disabled else None),
            "quality_flags": merge_quality_flags(kept_flags, self.quality_flags),
            "scenes": len(self._scenes) if self._scenes is not None else existing.get("scenes", 0),
            "narration_segments": len(active_segments),
            "narration_chars": sum(len(s.text) for s in active_segments),
            "narration_seconds": round(sum(s.duration for s in active_segments), 2),
            "timeline": [
                {
                    "id": s.id,
                    "start": s.start,
                    "end": s.end,
                    "chars": len(s.text),
                }
                for s in active_segments
            ],
            "elapsed_seconds": round(time.time() - started, 1),
            "artifact_inputs": {
                **(existing.get("artifact_inputs") or {}),
                **(artifact_inputs or {}),
            },
            "files": {
                "script": str(self.script_path),
                "subtitles": str(self.subtitles_path),
                "ass": str(self.ass_path),
                "narration": str(self.narration_path),
                "mix": str(self.mix_path),
                "edit_export": str(self.edit_export_path),
                **({"cuts": str(self.cuts_path)} if cuts is not None else {}),
            },
        }
        pending_settings = set(existing.get("pending_settings_stages") or ()) | set(self._invalidated_settings_stages)
        if pending_settings := pending_settings - self.refreshed_stages:
            data["pending_settings_stages"] = [stage for stage in STAGE_ORDER if stage in pending_settings]
        else:
            data.pop("pending_settings_stages", None)
        if artifact_inputs and "vlm" in artifact_inputs:
            data["analysis_settings_key"] = self._analysis_settings_key()
            if exports := existing.get("analysis_evidence"):
                analysis_revision = sha1_text(self.scenes_path.read_text(encoding="utf-8"))
                source_revision = artifact_inputs["vlm"].get("source")
                data["analysis_evidence"] = {
                    key: entry for key, entry in exports.items()
                    if entry.get("analysis_revision") == analysis_revision and entry.get("source_revision") == source_revision
                }
        if self._no_bgm is not None:
            data["no_bgm"] = self._no_bgm
        if render_inputs is not None:
            if (data.get("rendered_cut_evidence") or {}).get("render_revision") != render_inputs.get("output"):
                data.pop("rendered_cut_evidence", None)
            settings = self.settings
            data["render_settings"] = {
                "output_height": settings.output_height,
                "output_fps": settings.output_fps,
                "quality": settings.resolved_quality(),
                "preset": settings.preset,
                "audio_bitrate": settings.audio_bitrate,
                "subtitle_font": settings.resolved_subtitle_font(),
                "subtitle_size": settings.subtitle_size,
                "subtitle_preset": settings.subtitle_preset,
                "subtitle_margin_v": settings.subtitle_margin_v,
                "subtitle_margin_left": settings.subtitle_margin_left,
                "subtitle_margin_right": settings.subtitle_margin_right,
                "subtitle_render": settings.subtitle_render,
                "subtitle_outline": settings.subtitle_outline,
                "subtitle_box_padding": settings.subtitle_box_padding,
                "subtitle_max_chars": settings.resolved_subtitle_max_chars(),
                "subtitle_max_lines": settings.subtitle_max_lines,
                "subtitle_max_seconds": settings.subtitle_max_seconds,
                "subtitle_size_unit": "px",
                "subtitle_layout": "ass",
                "burn_subtitles": settings.burn_subtitles,
                "content_language": settings.content_language,
                "subtitle_text": settings.subtitle_text,
                "max_speedup": settings.max_speedup,
                "loudness": settings.loudness,
            }
        if self._segments is None:
            for key in ("narration_segments", "narration_chars", "narration_seconds", "timeline"):
                if key in existing:
                    data[key] = existing[key]
        if "qa" in invalidated:
            data.pop("qa", None)
        if analysis_elapsed_seconds is not None:
            data["analysis_elapsed_seconds"] = analysis_elapsed_seconds
        atomic_write_json(self.manifest_path, data)
        if announce:
            LOG.info("Done: %s (%.1fs)", self.output_path, time.time() - started)


def _protected_action_span(action: TimedAction) -> tuple[float, float]:
    first, last = action_source_range(action)
    for bracket in action.get("refinement", {}).values():
        first, last = min(first, bracket["before"]), max(last, bracket["after"])
    return first, last


def _frame_fact_spans(scenes: list[Scene]) -> set[tuple[float, float]]:
    return {(fact["start"], fact["end"]) for scene in scenes for fact in scene.retained_frame_facts}


def _interaction_review_spans(scenes: list[Scene]) -> set[tuple[float, float]]:
    """Keep repeat observations available for editorial review without confirming the action."""
    spans: set[tuple[float, float]] = set()
    for scene in scenes:
        observations = {item["id"]: {row["time"] for row in item["observations"]} for item in scene.entities}
        for event in scene.entity_event_candidates:
            roles = {part["entity_id"]: part["role"] for part in event["participants"]}
            times_by_pair: dict[tuple[str, str], set[float]] = {}
            for row in event.get("contact_observations", []):
                tool, affected, time = row["tool_id"], row["affected_id"], row["time"]
                if (roles.get(tool) == "tool" and roles.get(affected) == "affected"
                        and event["start"] <= time <= event["end"] and time in observations.get(tool, ())
                        and time in observations.get(affected, ())):
                    times_by_pair.setdefault((tool, affected), set()).add(time)
            for low, high in scene.shot_spans:
                for times in times_by_pair.values():
                    retained = [time for time in times if low <= time < high]
                    if len(retained) >= 2:
                        spans.add((min(retained), max(retained)))
    return spans


def _edge_silence_removal(
    video: Path, hold: tuple[float, float], start: float, end: float, *, leading: bool,
) -> tuple[float, float] | None:
    first, last = (start, hold[1]) if leading else (hold[0], end)
    for left, right in silent_source_intervals(video, first, last):
        if leading and left <= start + .002:
            return start, min(end, math.floor((right - .5) * 1000 + 1e-6) / 1000)
        if not leading and right >= end - .002:
            return max(start, math.ceil((left + .5) * 1000 - 1e-6) / 1000), end
    return None


def _quiet_pause_removals(
    hold: tuple[float, float], protected: list[tuple[float, float]], *, audio_source: Path | None,
) -> list[tuple[float, float]]:
    """Find removable portions that keep context around picture and sound evidence."""
    first, last = hold
    low, high = first + .5, last - .5
    picture = []
    for left, right in protected:
        if left - .5 >= high:
            break
        if left - .5 > low:
            picture.append((low, left - .5))
        low = max(low, right + .5)
    if low < high:
        picture.append((low, high))
    if not any(end - start >= .749999 for start, end in picture):
        return []
    sound = [(first, last)] if audio_source is None else silent_source_intervals(audio_source, first, last)
    removals = []
    for silent_start, silent_end in sound:
        silence_low = silent_start + .5 if silent_start - first > .002 else silent_start
        silence_high = silent_end - .5 if last - silent_end > .002 else silent_end
        for start, end in picture:
            left = math.ceil(max(start, silence_low) * 1000 - 1e-6)
            right = math.floor(min(end, silence_high) * 1000 + 1e-6)
            if right - left >= 750:
                removals.append((left / 1000, right / 1000))
    return removals


def _pause_contexts(scenes: list[Scene], degraded: set[int]) -> list[list[Scene]]:
    """Join adjacent usable analysis windows across sampling splits."""
    contexts: list[list[Scene]] = []
    for scene in sorted(scenes, key=lambda item: item.start):
        if scene.id in degraded:
            continue
        if contexts:
            previous = contexts[-1][-1]
            if (previous.end == scene.start
                    and previous.source_end_kind == scene.source_start_kind == "analysis_window"):
                contexts[-1].append(scene)
                continue
        contexts.append([scene])
    return contexts


def _uncertain_visibility_spans(scene: Scene) -> list[tuple[float, float]]:
    spans = []
    for track in scene.visibility_tracks:
        states: dict[float, set[str]] = {}
        if exit_proof := track.get("frame_exit"):
            states[exit_proof["before"]] = {"tracking_lost"}
        if arrival := track.get("frame_return"):
            spans.append((scene.start, frame_return_evidence_end(arrival)))
        for observation in (*track["observations"], *track.get("short_track", [])):
            states.setdefault(observation["time"], set()).add(observation["state"])
        first = None
        for timestamp, labels in sorted(states.items()):
            if labels & {"occluded", "tracking_lost"}:
                first = timestamp if first is None else first
            elif first is not None:
                spans.append((first, timestamp))
                first = None
            elif "reappeared" in labels:
                spans.append((timestamp, timestamp))
        if first is not None:
            spans.append((first, scene.end))
    return spans


def _remove_preview_interval(cuts: CutList, start: float, end: float) -> CutList:
    """Subtract a measured interval from one kept clip, preserving labels."""
    for index, clip in enumerate(cuts.clips):
        if clip.start <= start < end <= clip.end:
            kept = []
            if clip.start < start:
                kept.append(replace(clip, end=start))
            if end < clip.end:
                clip_id = max(item.id for item in cuts.clips) + 1 if kept else clip.id
                kept.append(replace(clip, id=clip_id, start=end))
            proposed = replace(cuts, clips=[*cuts.clips[:index], *kept, *cuts.clips[index + 1:]])
            proposed.validate()
            return proposed
    raise ValueError(t("error.cut_preview_format"))


def _require_cut_preview_revisions(preview: dict[str, Any], current: dict[str, str]) -> None:
    changed = [key for key, value in current.items() if preview.get(key) != value]
    if changed:
        raise ValueError(t("error.cut_preview_stale", revisions=", ".join(changed)))


def _cut_timing_notice(timing: dict[str, Any]) -> str:
    if timing["status"] == "conflict":
        ids = sorted({item["segment_id"] for item in timing["conflicts"]})
        return t("tune.cut_timing_conflict", ids=", ".join(map(str, ids)))
    if timing["status"] == "unmeasured":
        return t("tune.cut_timing_unmeasured", ids=", ".join(map(str, timing["unmeasured_segment_ids"])))
    return ""


def _data_key(value: Any) -> str:
    return sha1_text(json.dumps(value, ensure_ascii=False, sort_keys=True))


def _markdown_cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("|", "\\|")


def _flag_stage(code: str) -> str:
    """Map a quality-flag code to the stage that owns it."""
    prefix = code.split(".", 1)[0]
    return {
        "vlm": "vlm",
        "tts": "tts",
        "timeline": "tts",
        "asr": "subtitles",
        "qa": "qa",
    }.get(prefix, "")


def _witness_labels(segment: NarrationSegment, original: dict[int, Scene], retained: dict[int, Scene]) -> list[str]:
    before = narration_witness_ranges(segment, original)
    if not any(before.values()):
        return []
    after = narration_witness_ranges(segment, retained)
    ranges = sorted({source for occurrences in after.values() for source in occurrences})
    keys = {"action": "cut_witness", "visibility_return": "return_witness", "frame_fact": "frame_fact_witness"}
    labels = [t(f"script_md.{keys[source.kind]}",
                scene=source.scene_id, start=source.start, end=source.end) for source in ranges]
    missing_kinds = {source.kind for claim, occurrences in before.items() if not after.get(claim)
                     for source in occurrences}
    labels.extend(t(f"script_md.{key}_removed") for kind, key in keys.items() if kind in missing_kinds)
    return labels


def _parse_script_md_updates(path: Path) -> dict[int, str]:
    """Extract ``segment_id -> text`` rows from a ``script.md`` review table."""
    updates: dict[int, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped[1:-1].split("|")]
        if len(cells) < 5:
            continue
        if not cells[0].isdigit():
            continue
        seg_id = int(cells[0])
        text = cells[4].replace("\\|", "|").strip()
        if text:
            updates[seg_id] = text
    return updates


def _predict_import_stages(
    *,
    has_script: bool,
    has_segment_audio: bool,
    has_narration: bool,
    has_subtitles: bool,
    has_bgm: bool,
    has_cuts: bool,
) -> list[str]:
    affected: set[str] = set()
    if has_script or has_segment_audio or has_cuts:
        affected.update(("tts", "subtitles", "mix", "render", "qa"))
    if has_narration:
        affected.update(("subtitles", "mix", "render", "qa"))
    if has_bgm:
        affected.update(("mix", "render", "qa"))
    if has_subtitles:
        affected.update(("render", "qa"))
    return [stage for stage in STAGE_ORDER if stage in affected]


def _read_dict_json(path: Path) -> dict[str, Any]:
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def _timeline_is_ready(data: Any, segments: list[NarrationSegment], *, narration_omitted: bool) -> bool:
    if segments:
        return any(segment.audio_path for segment in segments) or not any(segment.enabled for segment in segments)
    return narration_omitted and is_empty_timeline(data)


def workdir_status(workdir: Path) -> dict[str, Any]:
    """Inspect a work directory's stages, artifacts, staleness, and next step."""
    workdir = workdir.expanduser().resolve()
    manifest = _read_dict_json(workdir / "manifest.json")
    scenes_data = _read_dict_json(workdir / "scenes.json")
    profile_data = _read_dict_json(workdir / "profile.json")
    script_data = _read_dict_json(workdir / "script.json")
    timeline_data = _read_dict_json(workdir / "timeline.json")
    qa_data = _read_dict_json(workdir / "qa.json")

    raw_video = manifest.get("video") or scenes_data.get("video") or {}
    video_info = raw_video if isinstance(raw_video, dict) else {}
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

    pending_settings = manifest.get("pending_settings_stages") or ()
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
            status = "ok" if exists else "missing"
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
            elif not isinstance(manifest.get("qa"), dict) or stage_statuses.get("render") != "ok":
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

    qa_info: dict[str, Any] | None = None
    qa_summary = qa_data.get("summary")
    if (workdir / "qa.json").is_file() and isinstance(qa_summary, dict):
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

    pending_stages = affected_stages(stage for stage in STAGE_ORDER if stage_statuses[stage] != "ok")
    resume_command = (
        shlex.join(("reachreel", "make", str(workdir)))
        if pending_stages and stage_statuses["probe"] == "ok"
        else None
    )

    artifact_candidates = {
        "manifest": workdir / "manifest.json",
        "profile": workdir / "profile.json",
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


def print_status(report: dict[str, Any]) -> None:
    """Print a human-readable summary of ``workdir_status``."""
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
    print("\n".join(lines))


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
        hint="brew install ffmpeg-full",
    )
    ffprobe_path = find_ffprobe()
    add(
        "ffprobe",
        "ffprobe",
        ffprobe_path or t("doctor.missing"),
        bool(ffprobe_path),
        hint="brew install ffmpeg-full",
    )
    full = ffmpeg_full()
    add(
        "ffmpeg_full",
        t("doctor.ffmpeg_full"),
        full or t("doctor.ffmpeg_full_missing"),
        bool(full),
        hint="brew install ffmpeg-full",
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
                hint="brew install ffmpeg-full",
            )
    except Exception as exc:  # noqa: BLE001
        add("filter_check", t("doctor.filter_check"), str(exc), False)

    for module in ("mlx_audio", "mlx_whisper"):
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
            present = any(
                name == model or name.startswith(model.split(":")[0] + ":") for name in names
            )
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
    print(t("doctor.title") + "\n" + "=" * 60)
    print(f"{pad_display(t('doctor.config_label'), 26)} {config_path or t('doctor.config_missing')}")
    print(f"{pad_display(t('doctor.data_label'), 26)} {report['paths']['data_root']}")
    for check in report["checks"]:
        if check["ok"]:
            mark = "OK "
        elif check["required"]:
            mark = "!! "
        else:
            mark = "-- "
        print(f"{mark}{pad_display(check['label'], 26)} {check['value']}")
        if not check["ok"] and check.get("hint"):
            print(f"   {' ' * 26} -> {check['hint']}")
    print("=" * 60)
    print(t("doctor.ready") if report["ok"] else t("doctor.fix"))
    return 0 if report["ok"] else 1
