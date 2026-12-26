"""Verify saved stage inputs from both the orchestrator and standalone QA."""
from __future__ import annotations

import json
import shlex
from collections.abc import Iterable
from pathlib import Path, PureWindowsPath
from typing import Any

from ..core.cache import video_key
from ..core.util import media_filename, read_json, sha1_file, sha1_text
from ..domain.models import load_narration_segments
from ..i18n import t

STAGE_ARTIFACTS = {
    "probe": "manifest.json",
    "profile": "profile.json",
    "vlm": "scenes.json",
    "script": "script.json",
    "tts": "timeline.json",
    "subtitles": "subtitles.srt",
    "mix": "mix.wav",
    "qa": "qa.json",
}

STAGE_COMMANDS = {"vlm": "analyze", "tts": "voiceover", "subtitles": "subtitle", "qa": "check-video"}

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


def affected_stages(changed: Iterable[str]) -> list[str]:
    pending = set(changed)
    downstream = {stage for name in pending for stage in _DOWNSTREAM_STAGES[name]}
    return [stage for stage in STAGE_ORDER if stage in pending or stage in downstream]


def continuation_stages(
    status: dict[str, Any], changes: Iterable[str] = (), *, qa: bool = True, strict: bool = False,
) -> list[str]:
    """Plan a continuation from disk, explicit changes and the requested QA policy."""
    pending = affected_stages(set(status["pending_stages"]).union(changes))
    if not qa:
        return [stage for stage in pending if stage != "qa"]
    verdict = (status.get("qa") or {}).get("status")
    if "qa" not in pending and (verdict == "fail" or (strict and verdict == "warn")):
        pending.append("qa")
    return pending


def production_stages(status: dict[str, Any], start: str) -> list[str]:
    """Continue a saved script through QA without authorizing analysis or a rewrite."""
    starts = {"tts": ("tts",), "subtitles": ("subtitles",), "mix": ("mix",),
              "subtitles+mix": ("subtitles", "mix"), "render": ("render",)}
    if not isinstance(start, str) or start not in starts:
        raise ValueError(t("studio_create.chat_invalid"))
    stages = continuation_stages(status, starts[start])
    if not set(stages) <= {"tts", "subtitles", "mix", "render", "qa"}:
        raise ValueError(t("studio_create.task_changed"))
    return stages


def stage_name(stage: str) -> str:
    """Return the stage name shown in human-readable CLI output."""
    return STAGE_COMMANDS.get(stage, stage)


def stage_label(stage: str) -> str:
    """Localized stage label for dry-run output and progress logs."""
    return t(f"stage.{stage}")

LEGACY_RENDER_NAME = "final.mp4"

NARRATION_STAGES = ("vlm", "tts")
RENDER_STAGES = (*NARRATION_STAGES, "subtitles", "mix")
NARRATION_OMITTED = "no_grounded_narration"
NARRATION_SILENT = "planned_silence"

_INPUT_FILES = {
    # The script wording depends on the whole-video analysis (and optional travel-mode
    # audio_profile.json / travel_arc.json when present), never the other way round.
    "script": ("profile.json", "audio_profile.json", "travel_arc.json"),
    "tts": ("script.json", "scenes.json", "cuts.json"),
    "subtitles": ("narration.wav", "timeline.json"),
    "mix": ("narration.wav", "timeline.json", "cuts.json", "audio_profile.json", "travel_arc.json"),
    "render": ("mix.wav", "subtitles.srt", "timeline.json", "cuts.json"),
}
_SOURCE_STAGES = {"profile", "vlm", "tts", "mix", "render"}
_CUTS_STAGES = {"tts", "mix", "render"}


def script_narration_status(data: Any) -> str | None:
    if not isinstance(data, dict) or data.get("segments") != []:
        return None
    generation = data.get("generation")
    if isinstance(generation, dict) and generation.get("segments_key") == sha1_text("[]"):
        status = generation.get("status")
        if status in (NARRATION_OMITTED, NARRATION_SILENT):
            return status
    return None


def script_omits_narration(data: Any) -> bool:
    return script_narration_status(data) is not None


def narration_status_text(status: str) -> str:
    return t("status.narration_silent" if status == NARRATION_SILENT else "status.narration_omitted")


def is_empty_timeline(data: Any) -> bool:
    return isinstance(data, dict) and data.get("segments") == [] and data.get("total_chars") == 0


def render_destination(workdir: Path, source: Path) -> Path:
    return workdir / media_filename(source.stem, suffix="_narrated.mp4")


def resolve_rendered_output(workdir: Path, manifest: dict[str, Any], source: Path | None = None) -> Path:
    """Locate the recorded render inside the current directory even after relocation."""
    recorded = manifest.get("output")
    if isinstance(recorded, str):
        name = PureWindowsPath(recorded).name
        if name.lower().endswith(".mp4"):
            return workdir / name
    video = manifest.get("video")
    if source is None and isinstance(video, dict):
        raw_source = video.get("path")
        if isinstance(raw_source, str) and raw_source:
            source = Path(PureWindowsPath(raw_source).name)
    legacy = workdir / LEGACY_RENDER_NAME
    if source is None:
        return legacy
    destination = render_destination(workdir, source)
    return legacy if not destination.is_file() and legacy.is_file() else destination


class StageInputs:
    """Read current fingerprints and compare them with a job checkpoint."""

    def __init__(self, workdir: Path, source: Path | None) -> None:
        self.workdir = workdir
        self.source = source
        self._keys: dict[Path, tuple[tuple[int, int, int, int], str]] = {}

    def source_key(self) -> str | None:
        if self.source is None:
            return None
        return self._key(self.source, media=True)

    def capture(self, stage: str) -> dict[str, str]:
        keys: dict[str, str] = {}
        for name in _INPUT_FILES.get(stage, ()):
            path = self.workdir / name
            key = self._artifact_key(path)
            if name == "cuts.json":
                keys[name] = key or ""
            elif key is not None:
                keys[name] = key
        if stage in _SOURCE_STAGES and (source := self.source_key()) is not None:
            keys["source"] = source
        if stage == "tts" and (timing := self._narration_timing_key()) is not None:
            keys["narration_timing"] = timing
        return keys

    def _narration_timing_key(self) -> str | None:
        segments = load_narration_segments(read_json(self.workdir / "script.json", {}))
        active = [segment for segment in segments if segment.enabled]
        if not active:
            return None
        from ..generation.script import narration_clause_sources
        from ..media.scenes import load_scenes

        try:
            _, scenes = load_scenes(self.workdir / "scenes.json")
            by_scene = {scene.id: scene for scene in scenes}
            occurrences = [
                (
                    segment.id,
                    sorted(next(iter(clauses.values()))) if len(clauses) == 1
                    else [(claim, sorted(ranges)) for claim, ranges in clauses.items()],
                ) for segment in active if (clauses := narration_clause_sources(segment, by_scene))
            ]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return f"1:{sha1_text(json.dumps(occurrences))}" if occurrences else None

    def artifact_path(self, stage: str, manifest: dict[str, Any] | None = None) -> Path:
        if stage != "render":
            return self.workdir / STAGE_ARTIFACTS[stage]
        if manifest is None:
            data = read_json(self.workdir / "manifest.json", {})
            manifest = data if isinstance(data, dict) else {}
        return resolve_rendered_output(self.workdir, manifest, self.source)

    def rendered_key(self, path: Path | None = None) -> str | None:
        return self._artifact_key(path or self.artifact_path("render"), media=True)

    def rendered_subtitles_key(self) -> str | None:
        return self._artifact_key(self.workdir / "subtitles.ass")

    def first_stale(self, manifest: dict[str, Any], stages: tuple[str, ...]) -> str | None:
        recorded = manifest.get("artifact_inputs") or {}
        pending_settings = manifest.get("pending_settings_stages") or ()
        for stage in stages:
            if stage in pending_settings:
                return stage
            saved = recorded.get(stage)
            if not isinstance(saved, dict) or not saved:
                if (stage == "tts" and self._narration_timing_key() is not None) or self._legacy_inputs_changed(
                    manifest, stage
                ):
                    return stage
                continue
            current = self.capture(stage)
            if stage == "render" and "output" in saved:
                current["output"] = self.rendered_key(self.artifact_path(stage, manifest)) or ""
            if stage == "render" and "subtitles.ass" in saved:
                current["subtitles.ass"] = self.rendered_subtitles_key() or ""
            # Older checkpoints record fewer inputs. Check every input they did
            # record and capture the additional fields when the stage runs next.
            if any(current.get(name) != key for name, key in saved.items()):
                return stage
            if stage in _CUTS_STAGES and "cuts.json" not in saved and current.get("cuts.json"):
                return stage
            if stage == "tts" and "narration_timing" in current and "narration_timing" not in saved:
                return stage
        return None

    def _legacy_inputs_changed(self, manifest: dict[str, Any], stage: str) -> bool:
        if stage == "vlm" and self.source is not None and self.source.is_file():
            scenes = self.workdir / STAGE_ARTIFACTS["vlm"]
            if scenes.is_file():
                if self.source.stat().st_mtime_ns > scenes.stat().st_mtime_ns:
                    return True
                previous = (manifest.get("cache") or {}).get("video_key")
                if previous:
                    return (self.source_key() or "").partition(":")[2] != previous
        if stage == "render":
            output = self.artifact_path(stage, manifest)
            if not output.resolve().is_relative_to(self.workdir):
                raise RuntimeError(t("error.stage_input_escape", name=output.name))
            if output.is_file():
                rendered_at = output.stat().st_mtime_ns
                return any(
                    path.is_file() and path.stat().st_mtime_ns > rendered_at
                    for name in _INPUT_FILES["render"]
                    if (path := self.workdir / name).exists()
                )
        return False

    def stale_message(self, stage: str) -> str:
        command = STAGE_COMMANDS.get(stage, stage)
        return t(
            "error.stale_stage_output",
            name=self.artifact_path(stage).name,
            command=shlex.join(("reachreel", command, str(self.workdir))),
        )

    def _artifact_key(self, path: Path, *, media: bool = False) -> str | None:
        if not path.resolve().is_relative_to(self.workdir):
            raise RuntimeError(t("error.stage_input_escape", name=path.name))
        return self._key(path, media=media)

    def _key(self, path: Path, *, media: bool = False) -> str | None:
        if not path.is_file():
            return None
        stat = path.stat()
        signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        cached = self._keys.get(path)
        if cached is not None and cached[0] == signature:
            return cached[1]
        if media:
            key = f"{stat.st_mtime_ns}:{video_key(path)}"
        elif path.name == "scenes.json":
            # Timeline placement depends on the cut boundaries and duration.
            # Rewording a visual description leaves the existing timing valid.
            data = read_json(path)
            try:
                timing = ([s["id"], s["start"], s["end"]] for s in data["scenes"])
                key = sha1_text(json.dumps([data["video"]["duration"], list(timing)]))
            except (KeyError, TypeError):
                key = sha1_file(path)
        else:
            key = sha1_file(path)
        self._keys[path] = (signature, key)
        return key
