"""Local studio HTTP server for interactive ReachReel fine-tuning."""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import wave
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any, Literal
from urllib.parse import parse_qs, quote, unquote, urlparse

from apcore_kit.core import ModuleError
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from .. import __version__
from ..capabilities import create_runtime
from ..capabilities.errors import HTTP_STATUS_CODES, make_module_error, translate_exception
from ..capabilities.outcomes import execution_run
from ..core.config import STYLE_PRESETS, Settings
from ..core.util import host_platform, read_json, sha1_text
from ..domain.cuts import load_cuts
from ..domain.models import Cue, Scene
from ..engines.tts import (
    KOKORO_EN_GB_VOICES,
    KOKORO_EN_US_VOICES,
    KOKORO_ZH_VOICES,
    QWEN3_EN_VOICES,
    QWEN3_ZH_VOICES,
    voice_metadata,
)
from ..i18n import request_language, supported_languages, t, translated_section
from ..media.audio import AUDIO_EXTS
from ..media.edit_export import NARRATION_MODES
from ..media.scenes import load_scenes, project_source_scenes
from ..media.subtitles import read_srt, write_srt
from ..pipeline.context import (
    STUDIO_VIDEO_TYPES,
    ContextError,
    HostContext,
    job_video,
    load_settings,
    saved_job_settings,
    studio_source,
    use_host_context,
    validate_job_paths,
)
from ..pipeline.diagnostics import STATUS_ARTIFACT_FILES, qa_report_summary
from ..pipeline.job_settings import EDITABLE_SETTING_NAMES, studio_overrides
from ..pipeline.orchestrator import EDIT_FORMATS, _load_segments, review_stages
from ..pipeline.production_service import configured_video_language, validate_video_header
from ..pipeline.stage_inputs import (
    LEGACY_RENDER_NAME,
    continuation_stages,
    production_stages,
    resolve_rendered_output,
)
from ..pipeline.studio_system_service import configuration as system_configuration
from ..pipeline.studio_system_service import save_configuration as save_system_configuration
from ..pipeline.studio_tools_service import project_results, project_revision, translated_files
from .catalog import abandon_upload, accept_file, get_catalog, post_catalog
from .events import MAX_EVENT_SEQ, stream_id, task_snapshot
from .project_tools import StudioApproval, queue_tool, scene_bundle, voice_get, voice_post
from .runner import JobRunner, expand_stage_dependencies
from .system_tools import system_request

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_VIDEO_BYTES = 8 * 1024**3
MAX_JSON_BODY_BYTES = 128 * 1024 * 1024  # 128 MB cap for uploaded audio/XML payloads.

_PREVIEW_ROOT_FILES = {
    LEGACY_RENDER_NAME,
    "narration.wav",
    "mix.wav",
    "subtitles.srt",
    "subtitles.ass",
    "bgm_loop.wav",
}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _safe_upload_name(raw: str) -> str:
    """Sanitize an uploaded filename into a single safe path segment."""
    base = Path((raw or "").replace("\\", "/")).name
    if base in {"", ".", ".."}:
        return "upload.bin"
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", base).strip(".")
    if not cleaned or cleaned in {".", ".."}:
        return "upload.bin"
    return cleaned


def _read_dict(path: Path) -> dict[str, Any]:
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def _job_url(job_id: str, route: str) -> str:
    return f"/api/jobs/{quote(job_id, safe='')}/{quote(route)}"


def _is_allowed_preview_path(workdir: Path, relpath: str) -> Path | None:
    cleaned = relpath.strip().lstrip("/")
    if not cleaned or "\\" in cleaned:
        return None
    parts = Path(cleaned).parts
    if not parts or any(part in {"..", "."} for part in parts):
        return None
    if cleaned.startswith("subtitles.") and cleaned.endswith(".srt") and cleaned != "subtitles.srt":
        return (workdir / cleaned if cleaned in translated_files(workdir, _read_dict(workdir / "manifest.json"))
                else None)
    allowed = (
        (len(parts) == 1 and parts[0] in _PREVIEW_ROOT_FILES)
        or (len(parts) == 2 and parts[0] == "tts" and Path(parts[1]).suffix.lower() == ".wav")
        or (len(parts) == 2 and parts[0] == "imports" and Path(parts[1]).suffix.lower() in AUDIO_EXTS)
        or (len(parts) == 2 and parts[0] == "frames" and Path(parts[1]).suffix.lower() in _IMAGE_EXTS)
    )
    if re.fullmatch(r"publish/[a-zA-Z0-9_-]+/cover[.]jpg|evidence/cut-[a-f0-9]{12}/(before|after)[.]mp4", cleaned):
        candidate = workdir / cleaned
        return candidate if candidate.resolve() == candidate and candidate.is_file() else None
    if not allowed:
        return None
    resolved_workdir = workdir.resolve()
    if cleaned == LEGACY_RENDER_NAME:
        manifest = _read_dict(resolved_workdir / "manifest.json")
        candidate = resolve_rendered_output(resolved_workdir, manifest).resolve()
    else:
        candidate = (resolved_workdir / cleaned).resolve()
    if not candidate.is_relative_to(resolved_workdir) or not candidate.is_file():
        return None
    return candidate


def _write_token_file(token: str) -> Path | None:
    try:
        token_dir = Path.home() / ".reachreel"
        token_dir.mkdir(parents=True, exist_ok=True)
        token_path = token_dir / "token"
        token_path.write_text(token + "\n", encoding="utf-8")
        os.chmod(token_path, 0o600)
        return token_path
    except OSError:
        return None


class StudioState:
    """Shared state for the local studio HTTP server."""

    def __init__(
        self,
        *,
        work_root: Path,
        pinned_workdir: Path | None = None,
        config_path: Path | None = None,
        token: str | None = None,
        default_lang: str = "zh-CN",
        desktop: bool = False,
    ) -> None:
        self.work_root = work_root.expanduser().resolve()
        self.pinned_workdir = pinned_workdir.expanduser().resolve() if pinned_workdir else None
        self.config_path = config_path.expanduser().resolve() if config_path else None
        self.token = token or secrets.token_urlsafe(24)
        self.default_lang = default_lang
        self.desktop = desktop
        self.fixed_language = configured_video_language(self.config_path)
        self.create_labels = {lang: translated_section("studio_create", lang) for lang in supported_languages()}
        self.runner = JobRunner()
        self.runtime = create_runtime(include_internal=True, approval_handler=StudioApproval())
        self.catalog_lock = threading.Lock()
        self.pending_catalogs: set[str] = set()
        self._chat_lock = threading.Lock()
        self._import_lock = threading.Lock()
        self._importing: set[Path] = set()

    def close(self) -> None:
        self.runner.stop()
        with self.catalog_lock:
            for key in list(self.pending_catalogs):
                abandon_upload(self, key)
        self.runtime.close()

    def _allowed_job(self, path: Path) -> bool:
        """Check the canonical directory and the files used by Studio."""
        try:
            if path.resolve(strict=True) != path or not path.is_dir():
                return False
            if path != self.pinned_workdir and self.work_root not in path.parents:
                return False
            validate_job_paths(path, *STATUS_ARTIFACT_FILES, "events.jsonl", "frames", ".history")
            return True
        except (OSError, RuntimeError):
            return False

    @contextmanager
    def importing_job(self) -> Iterator[Path]:
        """Keep a fresh import out of discovery while upload and queue admission run."""
        workdir = Path(mkdtemp(dir=self.work_root, prefix="studio-"))
        with self._import_lock:
            self._importing.add(workdir)
        try:
            yield workdir
        except Exception:
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        finally:
            with self._import_lock:
                self._importing.remove(workdir)

    def discover_jobs(self) -> dict[str, Path]:
        jobs: dict[str, Path] = {}
        if self.pinned_workdir is not None and self._allowed_job(self.pinned_workdir):
            jobs[self.pinned_workdir.name] = self.pinned_workdir
        if self.work_root.is_dir():
            candidates: list[tuple[float, Path]] = []
            for entry in self.work_root.iterdir():
                if entry.name.startswith("."):
                    continue
                try:
                    path = entry.resolve(strict=True)
                    if path.name.startswith(".") or not self._allowed_job(path):
                        continue
                    if any((path / marker).is_file() for marker in ("manifest.json", "scenes.json")):
                        with self._import_lock:
                            if path in self._importing:
                                continue
                        candidates.append((path.stat().st_mtime, path))
                except (OSError, RuntimeError):
                    continue
            candidates.sort(key=lambda item: item[0], reverse=True)
            for _, path in candidates:
                jobs.setdefault(path.name, path)
        return jobs

    def resolve_job(self, job_id: str) -> Path | None:
        if not job_id or "/" in job_id or "\\" in job_id or job_id in {".", ".."}:
            return None
        return self.discover_jobs().get(job_id)

    def call_capability(self, capability_id: str, inputs: dict[str, Any]) -> dict[str, Any]:
        """Invoke a registered capability with Studio's bound config_path."""
        if "workdir" in inputs:
            workdir = Path(inputs["workdir"])
            if not self._allowed_job(workdir):
                raise make_module_error("REEL_PATH_ESCAPE", t("error.studio_path_escape"))
            if (
                capability_id == "reel.delivery.export" and inputs.get("overwrite")
                and (inputs.get("output_dir") or (workdir / "edit").is_symlink())
            ):
                raise make_module_error("REEL_PATH_ESCAPE", t("error.studio_path_escape"))
        host = HostContext(
            config_path=str(self.config_path) if self.config_path is not None else None,
        )
        with use_host_context(host):
            return self.runtime.call(capability_id, inputs)

    @staticmethod
    def task_info(workdir: Path, status: dict[str, Any], runtime_state: str) -> dict[str, Any]:
        if runtime_state != "idle":
            return {}
        task = task_snapshot(workdir)
        if (task.get("outcome") in ("failed", "canceled", "interrupted")
                and task.get("scope") in ("analysis", "review", "production")
                and status["video"].get("exists") and status["pending_stages"]):
            pending = status["pending_stages"]
            if task["scope"] == "analysis" and pending[0] not in ("probe", "profile", "vlm"):
                return task
            if task["scope"] == "review" and "script" not in pending:
                return task
            task["revision"] = project_revision(workdir)
        return task

    def job_card(self, job_id: str, workdir: Path) -> dict[str, Any]:
        status = self.call_capability("reel.job.status", {"workdir": str(workdir)})
        imported = _read_dict(workdir / "manifest.json").get("studio_import")
        batch = {}
        if isinstance(imported, dict) and re.fullmatch(r"[a-f0-9]{32}", str(imported.get("batch_id", ""))):
            batch = {"batch_id": imported["batch_id"], "review_script": imported.get("review_script") is True,
                     "edit_only": imported.get("edit_only") is True}
            if not any(stage in status["pending_stages"] for stage in ("probe", "profile", "vlm")):
                scenes = _read_dict(workdir / "scenes.json").get("scenes")
                if isinstance(scenes, list):
                    batch["scene_count"] = len(scenes)
                    batch["scene_summary"] = " ".join(
                        scene["summary"][:180] for scene in scenes[:3]
                        if isinstance(scene, dict) and isinstance(scene.get("summary"), str)
                    )[:360]
        thumb = None
        frames_dir = workdir / "frames"
        if frames_dir.is_dir():
            first_frame = next(
                (p for p in sorted(frames_dir.iterdir()) if p.suffix.lower() in _IMAGE_EXTS),
                None,
            )
            if first_frame is not None:
                thumb = _job_url(job_id, f"preview/frames/{first_frame.name}")
        runtime_state, run_id, active_stage = self.runner.run_snapshot(job_id)
        return {
            "id": job_id,
            "workdir": str(workdir),
            "task": self.task_info(workdir, status, runtime_state),
            "active_stage": active_stage,
            "active_run_id": run_id,
            "queue": self.runner.queue_info(job_id),
            "complete": status["complete"],
            "narration_status": status.get("narration_status"),
            "video": status["video"],
            "cuts": status["cuts"],
            "qa": status["qa"],
            "pending_stages": status["pending_stages"],
            "runtime_state": runtime_state,
            "thumbnail": thumb,
            **batch,
            "has_final": "output" in status["artifacts"],
        }

    def job_detail(self, job_id: str, workdir: Path) -> dict[str, Any]:
        # Leave events arriving during the artifact reads for SSE replay.
        generation = stream_id(workdir)
        _, run_id = self.runner.job_snapshot(job_id)
        events = self.runner.recent_events(workdir, limit=80, run_id=run_id)
        runtime_state, run_id, active_stage = self.runner.run_snapshot(job_id)
        status = self.call_capability("reel.job.status", {"workdir": str(workdir)})
        manifest = _read_dict(workdir / "manifest.json")
        script_data = _read_dict(workdir / "script.json")
        timeline_data = _read_dict(workdir / "timeline.json")
        qa_status = status.get("qa")
        qa_data = _read_dict(workdir / "qa.json")
        if not qa_status or qa_status["stale"] or qa_report_summary(qa_data) != qa_status["summary"]:
            qa_data = None

        cuts_obj = None
        try:
            cuts_obj = load_cuts(workdir / "cuts.json")
        except (ValueError, TypeError):
            cuts_obj = None

        scenes_out: list[dict[str, Any]] = []
        analysis_frames: list[dict[str, Any]] = []
        evidence_scenes: list[dict[str, Any]] = []

        def frame_urls(scene: Scene) -> list[str]:
            urls = []
            for raw in scene.frames:
                fp = (workdir / raw).resolve()
                if fp.is_file() and fp.is_relative_to(workdir.resolve()):
                    rel = fp.relative_to(workdir.resolve()).as_posix()
                    urls.append(_job_url(job_id, f"preview/{rel}"))
            return urls
        if (workdir / "scenes.json").is_file():
            try:
                info, raw_scenes = load_scenes(workdir / "scenes.json")
                evidence_scenes = [{"id": scene.id, "start": scene.start} for scene in raw_scenes]
                if active_stage == "vlm":
                    analysis_frames = [
                        {
                            "id": scene.id,
                            "start": scene.start,
                            "end": scene.end,
                            "summary": scene.summary,
                            "url": urls[0],
                        }
                        for scene in raw_scenes if (urls := frame_urls(scene))
                    ]
                active_scenes = raw_scenes
                if cuts_obj is not None:
                    source = Path(source_path).resolve() if (source_path := status["video"]["path"]) else None
                    if source is not None and source == Path(info.path).resolve():
                        active_scenes, _ = project_source_scenes(source, cuts_obj, raw_scenes)
                    else:
                        active_scenes, _ = cuts_obj.project_scenes(raw_scenes)
                for scene in active_scenes:
                    entry = scene.to_dict()
                    entry["frame_urls"] = frame_urls(scene)
                    scenes_out.append(entry)
            except (OSError, ValueError, KeyError, TypeError):
                pass

        # Merge script segments with latest timeline placement unless TTS is stale relative to script.json.
        script_segs = _load_segments(script_data)
        pending_stages = status.get("pending_stages") or []
        tl_by_id = {} if "tts" in pending_stages else {seg.id: seg for seg in _load_segments(timeline_data)}
        scene_starts = {entry["id"]: entry["start"] for entry in scenes_out}
        merged_segments: list[dict[str, Any]] = []
        for seg in script_segs:
            tl = tl_by_id.get(seg.id)
            if tl is not None:
                start = tl.start
                end = tl.end
                duration = tl.duration
                tts_speed = tl.tts_speed
            else:
                start = seg.start
                if start == 0.0:
                    if seg.start_override is not None:
                        start = seg.start_override
                    elif seg.scene_ids and seg.scene_ids[0] in scene_starts:
                        start = scene_starts[seg.scene_ids[0]]
                end = seg.end
                duration = seg.duration
                tts_speed = seg.tts_speed
            item = {
                "id": seg.id,
                "scene_ids": list(seg.scene_ids),
                "text": seg.text,
                "voice": seg.voice,
                "instruct": seg.instruct,
                "speed": seg.speed,
                "start_override": seg.start_override,
                "gain_db": seg.gain_db,
                "audio_override": seg.audio_override,
                "enabled": seg.enabled,
                "start": start,
                "end": end,
                "duration": duration,
                "tts_speed": tts_speed,
                "audio_url": None,
            }
            audio_raw = (tl.audio_path if tl is not None and tl.audio_path else seg.audio_path) or ""
            if not audio_raw and seg.audio_override:
                audio_raw = seg.audio_override
            if audio_raw:
                audio_path = Path(audio_raw)
                if not audio_path.is_absolute():
                    audio_path = (workdir / audio_path).resolve()
                else:
                    audio_path = audio_path.resolve()
                if audio_path.is_file() and audio_path.is_relative_to(workdir.resolve()):
                    rel = audio_path.relative_to(workdir.resolve()).as_posix()
                    item["audio_url"] = _job_url(job_id, f"preview/{rel}")
            merged_segments.append(item)

        cues = [asdict(cue) for cue in read_srt(workdir / "subtitles.srt")]

        history_dir = workdir / ".history"
        history_count = (
            sum(1 for _ in history_dir.glob("*.json")) if history_dir.is_dir() else 0
        )

        configured = studio_overrides(self.config_path)
        merged_settings = {**saved_job_settings(manifest), **configured}
        has_final = "output" in status["artifacts"]
        final_revision = None
        if has_final:
            try:
                target = _is_allowed_preview_path(workdir, LEGACY_RENDER_NAME)
                if target:
                    info = target.stat()
                    final_revision = f"{info.st_dev}-{info.st_ino}-{info.st_size}-{info.st_mtime_ns}"
            except OSError:
                # A render may be replaced between status and preview reads.
                pass

        return {
            "id": job_id,
            "workdir": str(workdir),
            "edit_only": isinstance(manifest.get("studio_import"), dict) and manifest["studio_import"].get("edit_only") is True,
            "status": status,
            "tools": project_results(workdir, manifest),
            "task": self.task_info(workdir, status, runtime_state),
            "runtime_state": runtime_state,
            "active_run_id": run_id,
            "queue": self.runner.queue_info(job_id),
            "active_stage": active_stage,
            "event_stream_id": generation,
            "video": status["video"],
            "has_final": has_final,
            "final_revision": final_revision,
            "has_source": bool(status["video"].get("exists")),
            "final_url": _job_url(job_id, f"preview/{LEGACY_RENDER_NAME}") if has_final else None,
            "source_url": _job_url(job_id, "source-video") if status["video"].get("exists") else None,
            "narration_url": _job_url(job_id, "preview/narration.wav")
            if (workdir / "narration.wav").is_file()
            else None,
            "scenes": scenes_out,
            "analysis_frames": analysis_frames,
            "evidence_scenes": evidence_scenes,
            "segments": merged_segments,
            "cuts": cuts_obj.to_dict() if cuts_obj is not None else None,
            "subtitles": cues,
            "settings": merged_settings,
            "configured_settings": sorted(configured),
            "qa": qa_data,
            "history_count": history_count,
            "events": events,
        }


class _VoiceRecording(BaseModel):
    """The browser decodes a short local clip to mono 24 kHz signed PCM."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    authorized: StrictBool
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    pcm: str = Field(max_length=1_152_000)
    voice_engine: Literal["indextts", "qwen3"]
    content_language: Literal["zh", "en"]
    reference_text: str = Field(default="", max_length=500)
    speed: float = Field(default=1.0, ge=0.7, le=1.5)
    pitch: float = Field(default=0, ge=-4, le=4)
    voice_polish: Literal["raw", "crisp", "crisp_magnetic", "ultra_clear"] = "crisp"


class VoiceDefaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    kind: Literal["builtin", "profile"]
    voice_profile: str = Field(default="", max_length=64)
    engine: Literal["kokoro", "qwen3", "say"] | None = None
    voice: str = Field(default="", max_length=120)
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    instruct: str | None = Field(default=None, max_length=300)


class VoicePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    kind: Literal["builtin", "profile", "clone_draft"]
    voice: str = Field(default="", max_length=120)
    engine: Literal["kokoro", "qwen3", "indextts", "say"] | None = None
    voice_profile: str = Field(default="", max_length=64)
    text: str = Field(default="", max_length=240)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch: float = Field(default=0.0, ge=-12.0, le=12.0)
    instruct: str = Field(default="", max_length=300)
    content_language: Literal["zh", "en"] = "zh"
    pcm: str = Field(default="", max_length=1_152_000)
    reference_text: str = Field(default="", max_length=500)
    voice_polish: Literal["raw", "crisp", "crisp_magnetic", "ultra_clear"] = "crisp"


def _voices_payload(state: StudioState | None = None) -> dict[str, Any]:
    voices = {
        "kokoro": {
            "zh-CN": KOKORO_ZH_VOICES,
            "en-US": KOKORO_EN_US_VOICES,
            "en-GB": KOKORO_EN_GB_VOICES,
        },
        "qwen3": {
            "zh-CN": QWEN3_ZH_VOICES,
            "en-US": QWEN3_EN_VOICES,
            "en-GB": QWEN3_EN_VOICES,
        },
    }
    details = {
        name: voice_metadata(name)
        for groups in voices.values()
        for names in groups.values()
        for name in names
    }
    payload: dict[str, Any] = {
        "style_presets": list(STYLE_PRESETS),
        "voices": voices,
        "details": details,
    }
    if state is not None:
        try:
            settings, _ = load_settings(config_path=state.config_path)
            payload["default"] = {
                "engine": settings.tts_engine,
                "voice": settings.resolved_voice(),
                "voice_profile": settings.voice_profile or "",
                "tts_speed": settings.tts_speed,
                "tts_instruct": settings.tts_instruct or "",
                "say_voice": settings.resolved_say_voice(),
            }
        except (OSError, ValueError, RuntimeError):
            payload["default"] = {
                "engine": "kokoro",
                "voice": "zf_xiaoxiao",
                "voice_profile": "",
                "tts_speed": 1.0,
                "tts_instruct": "",
                "say_voice": "Tingting",
            }
    return payload


def _event_cursor(value: str | None) -> int:
    """Keep query and EventSource reconnect cursors in the same exact integer range."""
    if not value or len(value) > 16 or not value.isascii() or not value.isdecimal():
        return 0
    cursor = int(value)
    return cursor if cursor <= MAX_EVENT_SEQ else 0


def _make_handler(state: StudioState) -> type[BaseHTTPRequestHandler]:
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_one_request(self) -> None:
            with execution_run("studio") as run:
                self.run_id = run.run_id
                try:
                    super().handle_one_request()
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True

        def log_message(self, format: str, *args: Any) -> None:
            # Keep server stdout/stderr clean unless debugging.
            return

        # ---------- response helpers ----------

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(
            self,
            status: int,
            code: str,
            message: str,
            *,
            suggestion: str | None = None,
            retryable: bool | None = None,
        ) -> None:
            error_obj: dict[str, Any] = {"code": code, "message": message}
            if suggestion:
                error_obj["suggestion"] = suggestion
            if retryable is not None:
                error_obj["retryable"] = retryable
            self._send_json(status, {"ok": False, "error": error_obj})

        def _send_updated_job(self, job_id: str, workdir: Path, result: dict[str, Any]) -> None:
            """A failed refresh after a committed write must not invite a second write."""
            try:
                detail = state.job_detail(job_id, workdir)
            except (ModuleError, OSError, RuntimeError, ValueError, TypeError, KeyError):
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, "job_refresh_failed",
                    t("error.studio_refresh_failed"), retryable=False,
                )
                return
            self._send_json(HTTPStatus.OK, {**result, "job": detail})

        def _send_module_error(self, exc: ModuleError, fallback_code: str) -> None:
            code = exc.code or fallback_code
            status = HTTP_STATUS_CODES.get(code, int(HTTPStatus.BAD_REQUEST))
            self._send_error_json(
                status,
                code,
                exc.message or str(exc),
                suggestion=exc.suggestion,
                retryable=exc.retryable,
            )

        def _read_json_body(self, *, limit: int = MAX_JSON_BODY_BYTES) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return {}
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header.") from exc
            if length < 0 or length > limit:
                self.close_connection = True
                raise ValueError("Request body too large.")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValueError(f"Invalid JSON body: {exc}") from exc
            if not isinstance(parsed, dict):
                raise TypeError("JSON request body must be an object.")
            return parsed

        def _serve_file(self, path: Path, *, allow_range: bool = True) -> None:
            if not path.is_file():
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "File not found")
                return
            size = path.stat().st_size
            ctype, _ = mimetypes.guess_type(path.name)
            if not ctype:
                ctype = "application/octet-stream"
            elif ctype.startswith("text/") or ctype == "application/javascript":
                ctype = f"{ctype}; charset=utf-8"

            range_header = self.headers.get("Range") if allow_range else None
            start = 0
            end = size - 1
            status = HTTPStatus.OK

            if range_header and size > 0:
                match = _RANGE_RE.match(range_header.strip())
                if match:
                    s_str, e_str = match.group(1), match.group(2)
                    if s_str:
                        start = int(s_str)
                        end = int(e_str) if e_str else size - 1
                    elif e_str:
                        suffix = int(e_str)
                        start = max(0, size - suffix)
                        end = size - 1
                    if start >= size or end < start:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    end = min(end, size - 1)
                    status = HTTPStatus.PARTIAL_CONTENT

            length = max(0, end - start + 1) if size > 0 else 0
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.end_headers()

            if length == 0:
                return
            try:
                with path.open("rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return

        # ---------- security checks ----------

        def _check_origin(self) -> bool:
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site == "cross-site":
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            parsed_origin = urlparse(origin)
            host_header = (self.headers.get("Host") or "").strip()
            if not host_header:
                return True
            allowed_hosts = {host_header}
            if ":" in host_header:
                host_part, port_part = host_header.rsplit(":", 1)
                if host_part in {"127.0.0.1", "localhost"}:
                    allowed_hosts.add(f"127.0.0.1:{port_part}")
                    allowed_hosts.add(f"localhost:{port_part}")
            return parsed_origin.netloc in allowed_hosts

        def _check_auth(self, query: dict[str, list[str]], *, allow_query_token: bool = False) -> bool:
            if not self._check_origin():
                self._send_error_json(
                    HTTPStatus.FORBIDDEN, "cross_origin", "Cross-origin requests are forbidden."
                )
                return False
            header_tok = (self.headers.get("X-ReachReel-Token") or "").strip()
            if header_tok and secrets.compare_digest(header_tok, state.token):
                return True
            if allow_query_token:
                q_tok = (query.get("token") or [""])[0].strip()
                if q_tok and secrets.compare_digest(q_tok, state.token):
                    return True
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED, "unauthorized", "Missing or invalid X-ReachReel-Token."
            )
            return False

        # ---------- routing ----------

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)

            # Static UI shell
            if path in {"/", "/index.html"}:
                self._serve_file(STATIC_DIR / "index.html", allow_range=False)
                return
            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                if not rel or ".." in rel or "/" in rel or "\\" in rel:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", "Asset not found")
                    return
                self._serve_file(STATIC_DIR / rel, allow_range=False)
                return

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "version": __version__,
                        "platform": host_platform(),
                        "default_lang": state.default_lang,
                        "desktop": state.desktop,
                        "work_root": str(state.work_root),
                        "pinned_job": state.pinned_workdir.name if state.pinned_workdir else None,
                        **state.runner.status_summary(),
                    },
                )
                return

            allow_q = "/preview/" in path or path.endswith(("/source-video", "/events"))
            if not self._check_auth(query, allow_query_token=allow_q):
                return

            if path == "/api/catalogs" or path.startswith("/api/catalogs/"):
                self._catalog_request(path, query, post=False)
                return

            if path == "/api/doctor":
                try:
                    language = query.get("ui_language", [state.default_lang])[0]
                    with request_language(language):
                        self._send_json(HTTPStatus.OK, state.call_capability("reel.diagnostics.doctor", {}))
                except ModuleError as exc:
                    self._send_module_error(exc, "doctor_failed")
                return

            if path == "/api/voices/default":
                self._set_default_voice()
                return
            if path == "/api/voices/preview":
                self._preview_voice()
                return
            if path.startswith("/api/voice-profiles/"):
                self._voice_request(path, post=False)
                return
            if path == "/api/voice-profiles":
                try:
                    profiles = state.call_capability("reel.voice_profile.list", {})["profiles"]
                except ModuleError as exc:
                    self._send_module_error(exc, "profiles_failed")
                    return
                self._send_json(200, {"ok": True, "profiles": [
                    {"name": item["name"], "engine": item.get("engine")}
                    for item in profiles if isinstance(item.get("name"), str)
                    and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", item["name"])
                ]})
                return

            if path == "/api/voices":
                self._send_json(HTTPStatus.OK, _voices_payload(state))
                return

            if path == "/api/jobs":
                jobs = state.discover_jobs()
                try:
                    cards = [state.job_card(jid, wd) for jid, wd in jobs.items()]
                except ModuleError as exc:
                    self._send_module_error(exc, "job_list_failed")
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "pinned_job": state.pinned_workdir.name if state.pinned_workdir else None,
                        "jobs": cards,
                        "import_options": {
                            "translations": state.create_labels,
                            "fixed_language": state.fixed_language,
                            "extensions": sorted(STUDIO_VIDEO_TYPES),
                            "max_bytes": MAX_VIDEO_BYTES,
                        },
                    },
                )
                return

            # Job-scoped GET routes
            parts = [p for p in path.split("/") if p]
            if len(parts) >= 3 and parts[0] == "api" and parts[1] == "jobs":
                job_id = parts[2]
                workdir = state.resolve_job(job_id)
                if workdir is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "job_not_found", f"Unknown job: {job_id}")
                    return

                if len(parts) == 3:
                    try:
                        detail = state.job_detail(job_id, workdir)
                    except (ModuleError, OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
                        self._send_module_error(translate_exception(exc), "job_detail_failed")
                        return
                    self._send_json(HTTPStatus.OK, detail)
                    return

                sub = parts[3]
                if sub == "cuts" and len(parts) == 4:
                    cuts_obj = load_cuts(workdir / "cuts.json")
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "cuts": cuts_obj.to_dict() if cuts_obj else None},
                    )
                    return

                if sub == "subtitles" and len(parts) == 4:
                    cues = [asdict(cue) for cue in read_srt(workdir / "subtitles.srt")]
                    self._send_json(HTTPStatus.OK, {"ok": True, "cues": cues})
                    return

                if sub == "events" and len(parts) == 4:
                    since = max(
                        _event_cursor((query.get("since") or ["0"])[0]),
                        _event_cursor(self.headers.get("Last-Event-ID")),
                    )
                    generation = (query.get("generation") or [""])[0]
                    self._stream_events(job_id, workdir, since=since, generation=generation)
                    return

                if sub == "source-video" and len(parts) == 4:
                    manifest = _read_dict(workdir / "manifest.json")
                    src = str(job_video(workdir, manifest).get("path") or "")
                    src_path = Path(src) if src else Path()
                    if not src or not src_path.is_file():
                        self._send_error_json(
                            HTTPStatus.NOT_FOUND, "source_missing", "Source video not found."
                        )
                        return
                    self._serve_file(src_path, allow_range=True)
                    return

                if sub == "preview" and len(parts) >= 5:
                    rel = "/".join(parts[4:])
                    match = re.fullmatch(r"scene-([1-9][0-9]{0,8})[.]zip", rel)
                    if match:
                        try:
                            data = scene_bundle(workdir, int(match[1]))
                        except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
                            self._send_error_json(HTTPStatus.NOT_FOUND, "preview_not_found", "Evidence unavailable.")
                            return
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/zip")
                        self.send_header("Content-Disposition", f'attachment; filename="{rel}"')
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    target = _is_allowed_preview_path(workdir, rel)
                    if target is None:
                        self._send_error_json(
                            HTTPStatus.NOT_FOUND, "preview_not_found", f"Preview not available: {rel}"
                        )
                        return
                    self._serve_file(target, allow_range=True)
                    return

            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route: {path}")

        def _stream_events(self, job_id: str, workdir: Path, *, since: int, generation: str) -> None:
            # EOF tells EventSource to reconnect after a slow subscriber is dropped.
            self.close_connection = True
            self.connection.settimeout(15)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                options = {"generation": generation} if generation else {}
                for event in state.runner.subscribe(job_id, workdir, since=since, **options):
                    kind = event.get("type", "message")
                    if not isinstance(kind, str) or not re.fullmatch(r"[a-z_]+", kind):
                        continue
                    if kind in {"job_queued", "job_start", "heartbeat"}:
                        _, active_run_id, active_stage = state.runner.run_snapshot(job_id)
                        event = {**event, "active_run_id": active_run_id}
                        if kind == "heartbeat":
                            event["active_stage"] = active_stage
                            event["queue"] = state.runner.queue_info(job_id)
                    seq = event.get("seq")
                    event_id = f"id: {seq}\n" if type(seq) is int and 0 < seq <= MAX_EVENT_SEQ else ""
                    data = json.dumps(event, ensure_ascii=False)
                    chunk = f"{event_id}event: {kind}\ndata: {data}\n\n"
                    self.wfile.write(chunk.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            if not self._check_auth(query):
                return

            parts = [p for p in path.split("/") if p]
            # PATCH /api/jobs/{id}/segments/{seg_id}
            if len(parts) == 5 and parts[0] == "api" and parts[1] == "jobs" and parts[3] == "segments":
                job_id = parts[2]
                workdir = state.resolve_job(job_id)
                if workdir is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "job_not_found", f"Unknown job: {job_id}")
                    return
                if not parts[4].isdigit():
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_segment", "Invalid segment ID.")
                    return
                seg_id = int(parts[4])
                try:
                    body = self._read_json_body()
                    edit_inputs: dict[str, Any] = {
                        "workdir": str(workdir),
                        "segment_id": seg_id,
                    }
                    if "text" in body and body["text"] is not None:
                        edit_inputs["text"] = body["text"]
                    if "voice" in body and body["voice"] is not None:
                        edit_inputs["voice"] = body["voice"]
                    if "instruct" in body and body["instruct"] is not None:
                        edit_inputs["voice_instructions"] = body["instruct"]
                    if "speed" in body and body["speed"] is not None:
                        edit_inputs["voice_speed"] = float(body["speed"])
                    if "start_override" in body:
                        raw_start = body["start_override"]
                        edit_inputs["segment_start"] = (
                            "auto"
                            if raw_start is None or (isinstance(raw_start, str) and raw_start.strip().lower() in {"", "auto"})
                            else str(raw_start)
                        )
                    if "gain_db" in body and body["gain_db"] is not None:
                        edit_inputs["voice_volume_db"] = float(body["gain_db"])
                    if "enabled" in body and body["enabled"] is not None:
                        edit_inputs["enabled"] = bool(body["enabled"])
                    if body.get("clear_audio_override"):
                        edit_inputs["use_generated_voiceover"] = True
                    res = state.call_capability("reel.job.edit", edit_inputs)
                except ModuleError as exc:
                    self._send_module_error(exc, "tune_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "tune_failed", str(exc))
                    return
                self._send_updated_job(job_id, workdir, res)
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route: {path}")

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            if not self._check_auth(query):
                return

            parts = [p for p in path.split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "jobs":
                job_id, sub = parts[2], parts[3]
                workdir = state.resolve_job(job_id)
                if workdir is None:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "job_not_found", f"Unknown job: {job_id}")
                    return
                try:
                    body = self._read_json_body()
                except (TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_json", str(exc))
                    return

                if sub == "cuts":
                    try:
                        cut_inputs: dict[str, Any] = {"workdir": str(workdir)}
                        if body.get("reset"):
                            cut_inputs["reset_cuts"] = True
                        elif "cut_ranges" in body and isinstance(body["cut_ranges"], str):
                            cut_inputs["remove_ranges"] = body["cut_ranges"]
                        elif "clips" in body and isinstance(body["clips"], list):
                            ranges = [f"{float(c['start'])}-{float(c['end'])}" for c in body["clips"]]
                            cut_inputs["keep_ranges"] = ",".join(ranges)
                        else:
                            raise ValueError("Provide 'clips', 'cut_ranges', or 'reset: true'.")
                        res = state.call_capability("reel.job.edit", cut_inputs)
                    except ModuleError as exc:
                        self._send_module_error(exc, "cuts_failed")
                        return
                    except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "cuts_failed", str(exc))
                        return
                    self._send_updated_job(job_id, workdir, res)
                    return

                if sub == "subtitles":
                    try:
                        raw_cues = body.get("cues")
                        if not isinstance(raw_cues, list) or not raw_cues:
                            raise ValueError("Subtitles payload must contain a non-empty 'cues' list.")
                        cues = [
                            Cue(
                                start=float(item["start"]),
                                end=float(item["end"]),
                                text=str(item["text"]),
                            )
                            for item in raw_cues
                        ]
                        with TemporaryDirectory(prefix=".reachreel-srt-") as tmp:
                            staged = Path(tmp) / "edited.srt"
                            write_srt(cues, staged)
                            res = state.call_capability(
                                "reel.job.import_artifacts",
                                {"workdir": str(workdir), "subtitles_path": str(staged)},
                            )
                    except ModuleError as exc:
                        self._send_module_error(exc, "subtitles_failed")
                        return
                    except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "subtitles_failed", str(exc))
                        return
                    self._send_updated_job(job_id, workdir, res)
                    return

                if sub == "settings":
                    changes = {key: value for key, value in body.items() if key in EDITABLE_SETTING_NAMES}
                    if "target_lufs" in body:
                        if "loudness" in changes and changes["loudness"] != body["target_lufs"]:
                            self._send_error_json(
                                HTTPStatus.BAD_REQUEST, "REEL_INVALID_ARGUMENT", t("studio_settings.conflict"),
                            )
                            return
                        changes["loudness"] = body["target_lufs"]
                    try:
                        res = state.call_capability(
                            "reel.internal.update_settings",
                            {"workdir": str(workdir), "changes": changes, "expected": body.get("_expected")},
                        )
                    except ModuleError as exc:
                        self._send_module_error(exc, "settings_failed")
                        return
                    self._send_updated_job(job_id, workdir, res)
                    return

            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route: {path}")

        def _set_default_voice(self) -> None:
            try:
                req = VoiceDefaultRequest.model_validate(self._read_json_body(limit=16384))
            except (ValidationError, ValueError):
                self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))
                return
            try:
                cfg = system_configuration(state.config_path)
                changes: dict[str, str | None] = {}
                if req.kind == "profile":
                    name = req.voice_profile.strip()
                    if not name or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", name):
                        raise ValueError(t("studio_create.voice_invalid"))
                    state.call_capability("reel.voice_profile.show", {"name": name})
                    changes["voice_profile"] = name
                else:
                    engine = req.engine or "kokoro"
                    voice = req.voice.strip()
                    if not voice:
                        raise ValueError(t("studio_create.voice_invalid"))
                    changes["voice_profile"] = None
                    changes["tts_engine"] = engine
                    if engine == "say":
                        changes["say_voice"] = voice
                    else:
                        changes["voice"] = voice
                    if req.speed is not None:
                        changes["tts_speed"] = f"{req.speed:.2f}"
                    if req.instruct is not None:
                        changes["tts_instruct"] = req.instruct.strip() or None
                save_system_configuration(state.config_path, cfg["revision"], changes, False)
            except ModuleError as exc:
                self._send_module_error(exc, "voice_failed")
                return
            except ValueError as exc:
                self._send_error_json(400, "voice_invalid", str(exc))
                return
            except (OSError, RuntimeError) as exc:
                self._send_error_json(500, "voice_failed", str(exc))
                return
            self._send_json(200, {"ok": True, **_voices_payload(state)})

        def _preview_voice(self) -> None:
            from ..engines.tts import make_engine, preview_voice
            from ..prompts import text as prompt_text

            try:
                req = VoicePreviewRequest.model_validate(self._read_json_body(limit=2 * 1024 * 1024))
            except (ValidationError, ValueError):
                self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))
                return
            sample_zh = prompt_text("zh", "script.fallback_intro")
            sample_en = prompt_text("en", "script.fallback_intro")
            if not sample_en or sample_en == "script.fallback_intro":
                sample_en = "Hello, this is a ReachReel narration voice preview."
            if not sample_zh or sample_zh == "script.fallback_intro":
                sample_zh = sample_en
            cache_dir = state.work_root / ".voice-previews"
            cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                if req.kind == "builtin":
                    voice = req.voice.strip()
                    if not voice:
                        raise ValueError(t("studio_create.voice_invalid"))
                    settings, _ = load_settings(config_path=state.config_path)
                    if req.engine:
                        settings.tts_engine = req.engine
                    settings.tts_speed = req.speed
                    settings.tts_instruct = req.instruct.strip()
                    settings.content_language = req.content_language
                    sample_text = req.text.strip() or (sample_en if req.content_language == "en" else sample_zh)
                    key = sha1_text(json.dumps([
                        "builtin", voice, settings.tts_engine, sample_text,
                        round(req.speed, 2), settings.tts_instruct, req.content_language,
                    ]))
                    out_wav = cache_dir / f"{key}.wav"
                    if not out_wav.is_file():
                        preview_voice(
                            voice, settings, text=sample_text, out_wav=out_wav,
                            explicit_engine=bool(req.engine),
                        )
                    audio_bytes = out_wav.read_bytes()
                elif req.kind == "profile":
                    name = req.voice_profile.strip()
                    if not name or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", name):
                        raise ValueError(t("studio_create.voice_invalid"))
                    settings, _ = load_settings(
                        config_path=state.config_path,
                        overrides={"voice_profile": name, "tts_speed": req.speed},
                    )
                    lang = (settings.content_language or "zh").split("-", 1)[0].lower()
                    sample_text = req.text.strip() or (sample_en if lang == "en" else sample_zh)
                    key = sha1_text(json.dumps([
                        "profile", name, sample_text, round(req.speed, 2),
                        settings.tts_engine, settings.tts_ref_audio, settings.tts_ref_text,
                    ]))
                    out_wav = cache_dir / f"{key}.wav"
                    if not out_wav.is_file():
                        engine = make_engine(settings)
                        if hasattr(engine, "language"):
                            engine.language()
                        engine.synthesize(sample_text, out_wav, speed=settings.tts_speed)
                    audio_bytes = out_wav.read_bytes()
                else:
                    raw = base64.b64decode(req.pcm, validate=True)
                    if len(raw) % 2 or not 240_000 <= len(raw) <= 864_000:
                        raise ValueError(t("studio_create.voice_invalid"))
                    if req.engine == "qwen3" and not req.reference_text.strip():
                        raise ValueError(t("studio_create.voice_invalid"))
                    sample_text = req.text.strip() or (sample_en if req.content_language == "en" else sample_zh)
                    with TemporaryDirectory(prefix="studio-voice-preview-") as tmp:
                        ref_wav = Path(tmp) / "ref.wav"
                        with wave.open(str(ref_wav), "wb") as clip:
                            clip.setnchannels(1)
                            clip.setsampwidth(2)
                            clip.setframerate(24000)
                            clip.writeframes(raw)
                        settings = Settings(
                            content_language=req.content_language,
                            tts_engine=req.engine or "qwen3",
                            tts_ref_audio=str(ref_wav),
                            tts_ref_text=req.reference_text.strip(),
                            tts_speed=req.speed,
                            tts_pitch=req.pitch,
                            voice_polish=req.voice_polish,
                        )
                        out_wav = Path(tmp) / "preview.wav"
                        engine = make_engine(settings)
                        if hasattr(engine, "language"):
                            engine.language()
                        engine.synthesize(sample_text, out_wav, speed=settings.tts_speed)
                        audio_bytes = out_wav.read_bytes()
            except ValueError as exc:
                self._send_error_json(400, "voice_invalid", str(exc))
                return
            except (OSError, RuntimeError) as exc:
                self._send_error_json(500, "voice_failed", str(exc))
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(audio_bytes)

        def _create_voice(self) -> None:
            """Only the server chooses a temporary file, never a client path or an overwrite."""
            self.close_connection = True
            self.connection.settimeout(60)
            try:
                if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
                    raise ValueError
                request = _VoiceRecording.model_validate(self._read_json_body(limit=1_200_000))
                if not request.authorized or (request.voice_engine == "qwen3" and not request.reference_text.strip()):
                    raise ValueError
                pcm = base64.b64decode(request.pcm, validate=True)
                if not 5 * 48000 <= len(pcm) <= 18 * 48000 or len(pcm) % 2:
                    raise ValueError
                with TemporaryDirectory(prefix="studio-voice-") as tmp:
                    audio = Path(tmp) / "reference.wav"
                    with wave.open(str(audio), "wb") as recording:
                        recording.setparams((1, 2, 24000, 0, "NONE", ""))
                        recording.writeframes(pcm)
                    state.call_capability("reel.voice_profile.create", {
                        **request.model_dump(exclude={"pcm", "authorized"}), "audio_path": str(audio),
                    })
            except (TypeError, ValueError, RecursionError):
                self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))
                return
            except ModuleError as exc:
                exists = exc.code == "REEL_VOICE_PROFILE_EXISTS"
                key = "voice_exists" if exists else "voice_failed"
                self._send_error_json(409 if exists else 400, key, t("studio_create." + key))
                return
            except OSError:
                self._send_error_json(500, "voice_failed", t("studio_create.voice_failed"))
                return
            self._send_json(200, {"ok": True, "name": request.name, "engine": request.voice_engine})

        def _voice_request(self, path: str, *, post: bool) -> None:
            try:
                result = voice_post(state, path, self._read_json_body(limit=16384)) if post else voice_get(state, path)
                if isinstance(result, Path):
                    self._serve_file(result)
                else:
                    self._send_json(200, result)
            except ModuleError as exc:
                self._send_module_error(exc, "voice_failed")
            except (OSError, ValueError, TypeError, RuntimeError):
                self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))

        def _catalog_request(self, path: str, query: dict, *, post: bool) -> None:
            try:
                with request_language(query.get("ui_language", [state.default_lang])[0]):
                    if post:
                        result = post_catalog(state, path, self._read_json_body(limit=65536))
                    else:
                        result = get_catalog(state, path)
                    if isinstance(result, Path):
                        self._serve_file(result)
                    else:
                        self._send_json(200, result)
            except ModuleError as exc:
                self._send_module_error(exc, "catalog_failed")
            except (RuntimeError, ValueError, TypeError, KeyError) as exc:
                self._send_error_json(400, "catalog_failed", str(exc))
            except OSError:
                self._send_error_json(400, "catalog_failed", t("studio_create.cat_missing"))

        def _system_request(self, action: str, language: str) -> None:
            with request_language(language):
                try:
                    body = self._read_json_body(limit=65536)
                    result = system_request(state, action, body, language)
                    self._send_json(200, {"ok": True, **result})
                except ModuleError as exc:
                    self._send_module_error(exc, "sys_invalid")
                except (ValidationError, TypeError, KeyError, AttributeError, RecursionError, OSError, OverflowError):
                    self._send_error_json(400, "invalid_request", t("studio_create.sys_invalid"))
                except (ValueError, RuntimeError) as exc:
                    self._send_error_json(409, "system_request", str(exc))

        def _create_job(self, query: dict[str, list[str]], collection: str | None = None, *, plan: bool = False) -> None:
            """Receive one raw browser File. Never parse a client path or a worker request."""
            # An early rejection can leave unread bytes on this HTTP/1.1 connection.
            self.close_connection = True
            self.connection.settimeout(60)
            raw_size = self.headers.get_all("Content-Length", [])
            if (len(raw_size) != 1 or not re.fullmatch(r"[0-9]{1,19}", raw_size[0])
                    or "Transfer-Encoding" in self.headers or int(raw_size[0]) == 0):
                self._send_error_json(400, "invalid_size", t("studio_create.invalid_size"))
                return
            size = int(raw_size[0])
            if size > MAX_VIDEO_BYTES:
                self._send_error_json(413, "invalid_size", t("studio_create.invalid_size"))
                return
            folder = query.pop("folder", ["0"])[0] if collection else ""
            language = query.get("language", [None])[0]
            review = query.get("review", ["0"])[0]
            analysis = query.get("analysis", ["0"])[0]
            batch_id = query.get("batch", [None])[0]
            if (query.keys() - {"filename", "language", "review", "analysis", "batch"}
                    or any(len(v) != 1 for v in query.values()) or analysis not in {"0", "1"}
                    or (batch_id is not None and not re.fullmatch(r"[0-9a-f]{32}", batch_id))
                    or language not in {None, "en", "zh"} or review not in {"0", "1"}
                    or self.headers.get_content_type() not in {"application/octet-stream", "video/mp4",
                                                               "video/quicktime", "video/webm", "video/x-matroska"}):
                self._send_error_json(400, "invalid_video", t("studio_create.invalid_video"))
                return
            if language and state.fixed_language:
                self._send_error_json(400, "language_locked", t("studio_create.language_locked"))
                return
            profile = self.headers.get("X-ReachReel-Voice")
            if profile is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", profile):
                self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))
                return
            builtin_voice_hdr = (self.headers.get("X-ReachReel-Builtin-Voice") or "").strip()
            voice_engine_override: str | None = None
            voice_override: str | None = None
            if builtin_voice_hdr and not profile:
                if not re.fullmatch(r"(kokoro|qwen3|say):[A-Za-z0-9_., -]{1,100}", builtin_voice_hdr):
                    self._send_error_json(400, "voice_invalid", t("studio_create.voice_invalid"))
                    return
                voice_engine_override, voice_override = builtin_voice_hdr.split(":", 1)
            style_hdr = (self.headers.get("X-ReachReel-Style") or "").strip()
            narration_preset_override: str | None = None
            if style_hdr:
                if style_hdr not in STYLE_PRESETS:
                    self._send_error_json(400, "invalid_style", t("studio_create.invalid_video"))
                    return
                narration_preset_override = style_hdr
            brief = unquote(self.headers.get("X-ReachReel-Brief", "")).strip()
            if len(brief) > 500 or "\x00" in brief:
                self._send_error_json(400, "invalid_brief", t("studio_create.invalid_brief"))
                return
            filename = query.get("filename", [""])[0]
            try:
                root = state.work_root
                if root.resolve() != root:
                    raise ValueError(t("error.studio_path_escape"))
                root.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(root).free < size:
                    self._send_error_json(507, "no_space", t("studio_create.no_space"))
                    return
                context = (TemporaryDirectory(dir=root, prefix=".preview-file-")
                           if collection or plan else state.importing_job())
                with context as directory:
                    wd = Path(directory)
                    source = studio_source(wd, filename)
                    source.parent.mkdir(mode=0o700)
                    with source.open("xb") as output:
                        remaining = size
                        while remaining:
                            chunk = self.rfile.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise ValueError(t("studio_create.interrupted"))
                            output.write(chunk)
                            remaining -= len(chunk)
                    if plan:
                        validate_video_header(source)
                        options = {
                            "source": str(source), "content_language": language, "voice_profile": profile,
                            "video_context": brief or None, "review_script": review == "1" and analysis != "1",
                            "only": "probe,analyze" if analysis == "1" else None, "workspace": str(wd),
                        }
                        result = state.call_capability("reel.job.plan", options)
                        result["video"]["path"] = filename
                        result.pop("workdir", None)
                    elif collection:
                        accept_file(state, collection, folder, source)
                        self._send_json(201, {"ok": True})
                        return
                    else:
                        prepared = state.call_capability("reel.internal.prepare_video", {
                            "workdir": str(wd), "filename": filename, "content_language": language,
                            "review_script": review == "1", "video_context": brief or None, "voice_profile": profile,
                            "voice_engine": voice_engine_override, "voice": voice_override,
                            "narration_preset": narration_preset_override,
                            "analysis_only": analysis == "1", "batch_id": batch_id,
                            "no_bgm": state.desktop,
                        })
                        info = state.runner.enqueue(
                            wd.name, wd, prepared["stages"], config_path=state.config_path, run_id=self.run_id,
                            asr_engine="none" if state.desktop else "mlx-whisper",
                        )
                if plan:
                    self._send_json(200, result)
                    return
            except ModuleError as exc:
                self._send_module_error(exc, "import_failed")
                return
            except ContextError as exc:
                self._send_module_error(translate_exception(exc), "import_failed")
                return
            except (RuntimeError, ValueError) as exc:
                self._send_error_json(400, "import_failed", str(exc))
                return
            except OSError:
                self._send_error_json(500, "interrupted", t("studio_create.interrupted"))
                return
            self._send_json(202, {"ok": True, **info, "events_url": _job_url(wd.name, "events")})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            if not self._check_auth(query):
                self.close_connection = True
                return
            if path == "/api/system/preview":
                parameters = parse_qs(parsed.query, keep_blank_values=True)
                with request_language(parameters.pop("ui_language", [state.default_lang])[0]):
                    self._create_job(parameters, plan=True)
                return
            if path.startswith("/api/system/"):
                self._system_request(path.removeprefix("/api/system/"), query.get("ui_language", [state.default_lang])[0])
                return
            upload = re.fullmatch("/api/catalogs/([a-f0-9]{32})/files", path)
            if upload:
                self._create_job(parse_qs(parsed.query, keep_blank_values=True), upload[1])
                return
            if path == "/api/catalogs" or path.startswith("/api/catalogs/"):
                self._catalog_request(path, query, post=True)
                return
            if path == "/api/voices/default":
                self._set_default_voice()
                return
            if path == "/api/voices/preview":
                self._preview_voice()
                return
            if path.startswith("/api/voice-profiles/"):
                self._voice_request(path, post=True)
                return
            if path == "/api/voice-profiles":
                self._create_voice()
                return
            if path == "/api/jobs":
                self._create_job(parse_qs(parsed.query, keep_blank_values=True))
                return

            parts = [p for p in path.split("/") if p]
            if len(parts) < 4 or parts[0] != "api" or parts[1] != "jobs":
                self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route: {path}")
                return

            job_id = parts[2]
            workdir = state.resolve_job(job_id)
            if workdir is None:
                self._send_error_json(HTTPStatus.NOT_FOUND, "job_not_found", f"Unknown job: {job_id}")
                return

            try:
                if len(parts) == 4 and parts[3] == "tools":
                    try:
                        info = queue_tool(state, workdir, self._read_json_body(limit=16384), self.run_id)
                    except ModuleError as exc:
                        self._send_module_error(exc, "tool_invalid")
                    except (OSError, RuntimeError, ValueError, TypeError) as exc:
                        self._send_error_json(409, "tool_invalid", t("studio_create.tool_invalid") if
                                              isinstance(exc, ValidationError) else str(exc))
                    else:
                        self._send_json(202, {"ok": True, **info})
                    return
                chat = len(parts) == 4 and parts[3] in {"chat", "revise-narration"}
                body = self._read_json_body(limit=128 * 1024 if chat else MAX_JSON_BODY_BYTES)
            except (TypeError, ValueError) as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_json", str(exc))
                return

            if chat:
                preview = parts[3] == "chat"
                allowed = {"message", "history", "ui_language", "draft"} if preview else {"before", "after", "changes", "expected"}
                if not body.keys() <= allowed:
                    self._send_error_json(400, "invalid_chat", t("studio_create.chat_invalid"))
                    return
                if state.runner.job_state(job_id) != "idle" or not state._chat_lock.acquire(blocking=False):
                    self._send_error_json(409, "chat_busy", t("studio_create.chat_busy"))
                    return
                try:
                    capability = "reel.internal.suggest_edit" if preview else "reel.internal.revise_narration"
                    language = body.get("ui_language")
                    with request_language(language if isinstance(language, str) else state.default_lang):
                        result = state.call_capability(capability, {"workdir": str(workdir), **body})
                except ModuleError as exc:
                    self._send_module_error(exc, "chat_failed")
                    return
                finally:
                    state._chat_lock.release()
                if preview:
                    self._send_json(200, result)
                else:
                    self._send_updated_job(job_id, workdir, result)
                return

            # POST /api/jobs/{id}/segments/{seg_id}/audition
            if len(parts) == 6 and parts[3] == "segments" and parts[5] == "audition":
                if not parts[4].isdigit():
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid_segment", "Invalid segment ID.")
                    return
                seg_id = int(parts[4])
                try:
                    res = state.call_capability(
                        "reel.internal.audition_segment",
                        {
                            "workdir": str(workdir),
                            "segment_id": seg_id,
                            "force": bool(body.get("force", False)),
                        },
                    )
                    rel = res["relative_audio_path"]
                except ModuleError as exc:
                    self._send_module_error(exc, "audition_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "audition_failed", str(exc))
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "segment_id": seg_id,
                        "duration": res["duration"],
                        "audio_url": _job_url(job_id, f"preview/{rel}"),
                    },
                )
                return

            sub = parts[3]
            if len(parts) == 4 and sub == "undo":
                try:
                    res = state.call_capability(
                        "reel.job.undo",
                        {"workdir": str(workdir), "preview_only": bool(body.get("dry_run", False))},
                    )
                except ModuleError as exc:
                    self._send_module_error(exc, "undo_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "undo_failed", str(exc))
                    return
                self._send_updated_job(job_id, workdir, res)
                return

            if len(parts) == 4 and sub == "import":
                try:
                    kind = str(body.get("kind") or "").strip().lower()
                    filename = _safe_upload_name(str(body.get("filename") or "upload.bin"))
                    b64 = str(body.get("content_base64") or "")
                    dry_run = bool(body.get("dry_run", False))
                    if not kind or not b64:
                        raise ValueError("Import requires 'kind' and 'content_base64'.")
                    raw_bytes = base64.b64decode(b64, validate=True)
                    with TemporaryDirectory(prefix=".reachreel-upload-") as tmp:
                        tmp_root = Path(tmp).resolve()
                        staged = (tmp_root / filename).resolve()
                        if not staged.is_relative_to(tmp_root):
                            raise ValueError("Invalid upload filename.")
                        staged.write_bytes(raw_bytes)
                        import_inputs: dict[str, Any] = {
                            "workdir": str(workdir),
                            "preview_only": dry_run,
                        }
                        if kind == "script":
                            import_inputs["script_path"] = str(staged)
                        elif kind == "subtitles":
                            import_inputs["subtitles_path"] = str(staged)
                        elif kind == "narration":
                            import_inputs["narration_audio_path"] = str(staged)
                        elif kind == "segment_audio":
                            seg_id = int(body["segment_id"])
                            import_inputs["segment_audio"] = [f"{seg_id}={staged}"]
                        elif kind == "bgm":
                            import_inputs["background_music_path"] = str(staged)
                        elif kind == "cuts":
                            import_inputs["cut_list_path"] = str(staged)
                        elif kind == "timeline":
                            import_inputs["timeline_path"] = str(staged)
                        else:
                            raise ValueError(f"Unsupported import kind: {kind}")
                        res = state.call_capability("reel.job.import_artifacts", import_inputs)
                except ModuleError as exc:
                    self._send_module_error(exc, "import_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "import_failed", str(exc))
                    return
                self._send_updated_job(job_id, workdir, res)
                return

            if len(parts) == 4 and sub == "export":
                try:
                    fmt = str(body.get("format") or "mp4").strip().lower()
                    mode = str(body.get("narration_mode") or "segments").strip().lower()
                    if fmt not in EDIT_FORMATS:
                        raise ValueError(f"Unsupported format: {fmt}")
                    if mode not in NARRATION_MODES:
                        raise ValueError(f"Unsupported narration_mode: {mode}")
                    res = state.call_capability(
                        "reel.delivery.export",
                        {
                            "workdir": str(workdir),
                            "video_format": fmt,
                            "split_narration": mode == "segments",
                            "overwrite": True,
                        },
                    )
                    dest = res["output"]
                except ModuleError as exc:
                    self._send_module_error(exc, "export_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "export_failed", str(exc))
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "output": str(dest),
                        "format": fmt,
                        "narration_mode": mode,
                    },
                )
                return

            if len(parts) == 4 and sub == "stages":
                try:
                    raw_stages = body.get("stages")
                    no_qa = body.get("no_qa", False)
                    qa_strict = body.get("qa_strict", False)
                    for key, flag in (("no_qa", no_qa), ("qa_strict", qa_strict)):
                        if type(flag) is not bool:
                            self._send_error_json(400, "REEL_INVALID_ARGUMENT", t("studio_settings.invalid", field=key))
                            return
                    asr_engine = str(body.get("asr") or "mlx-whisper").strip()
                    if asr_engine not in {"mlx-whisper", "none"}:
                        raise ValueError(f"Unsupported ASR mode: {asr_engine}")
                    if raw_stages is None or raw_stages in ("pending", "after_analysis", "resume"):
                        status = state.call_capability("reel.job.status", {"workdir": str(workdir)})
                        stages = continuation_stages(status, qa=not no_qa, strict=qa_strict)
                        if raw_stages == "resume":
                            task = state.task_info(workdir, status, state.runner.job_state(job_id))
                            if (not task.get("revision") or body.get("revision") != task["revision"]
                                    or body.get("run_id") != task["run_id"] or no_qa or qa_strict):
                                self._send_error_json(409, "task_changed", t("studio_create.task_changed"))
                                return
                            if task["scope"] == "analysis":
                                stages = ["vlm"]
                            elif task["scope"] == "review":
                                stages = review_stages(stages)
                            if "asr" not in body and task.get("asr") == "none":
                                asr_engine = "none"
                        if raw_stages == "after_analysis" and stages[:1] != ["script"]:
                            self._send_error_json(409, "batch_changed", t("studio_create.batch_changed"))
                            return
                        if "script" in stages:
                            imported = _read_dict(workdir / "manifest.json").get("studio_import")
                            if isinstance(imported, dict) and imported.get("review_script") is True:
                                stages = review_stages(stages)
                    elif raw_stages == "produce":
                        if (set(body) - {"stages", "start", "revision", "asr"}
                                or body.get("revision") != project_revision(workdir)):
                            self._send_error_json(409, "task_changed", t("studio_create.task_changed"))
                            return
                        status = state.call_capability("reel.job.status", {"workdir": str(workdir)})
                        stages = production_stages(status, body.get("start", ""))
                    elif isinstance(raw_stages, list):
                        stages = expand_stage_dependencies(
                            [str(s) for s in raw_stages],
                            include_qa=not no_qa,
                        )
                    else:
                        raise TypeError("'stages' must be a list of stage names or 'pending'.")
                    if not state._allowed_job(workdir):
                        raise make_module_error("REEL_PATH_ESCAPE", t("error.studio_path_escape"))
                    run_info = state.runner.enqueue(
                        job_id,
                        workdir,
                        stages,
                        run_id=self.run_id,
                        asr_engine=asr_engine,
                        resume_run=task["run_id"] if raw_stages == "resume" else "",
                        resume_revision=(task["revision"] if raw_stages == "resume"
                                         else body["revision"] if raw_stages == "produce" else ""),
                        no_qa=no_qa,
                        qa_strict=qa_strict,
                        config_path=state.config_path,
                    )
                except ModuleError as exc:
                    self._send_module_error(exc, "stages_failed")
                    return
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "stages_failed", str(exc))
                    return
                self._send_json(
                    HTTPStatus.ACCEPTED if run_info["queued"] else HTTPStatus.OK,
                    {
                        "ok": True,
                        **run_info,
                        "events_url": _job_url(job_id, "events"),
                    },
                )
                return

            if len(parts) == 4 and sub == "cancel":
                canceled = state.runner.cancel(job_id, expected_run=body.get("run_id"))
                self._send_json(HTTPStatus.OK, {"ok": True, "canceled": canceled})
                return

            if len(parts) == 4 and sub == "reveal":
                if shutil.which("open"):
                    import subprocess

                    target = _is_allowed_preview_path(workdir, LEGACY_RENDER_NAME) or workdir
                    subprocess.Popen(["open", "-R", str(target)])
                self._send_json(HTTPStatus.OK, {"ok": True, "workdir": str(workdir)})
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route: {path}")

    return StudioHandler


def create_server(
    *,
    work_root: Path,
    pinned_workdir: Path | None = None,
    config_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8760,
    token: str | None = None,
    default_lang: str = "zh-CN",
    write_token_file: bool = True,
    desktop: bool = False,
) -> tuple[ThreadingHTTPServer, StudioState]:
    """Create a configured ReachReel Studio HTTP server without blocking."""
    state = StudioState(
        work_root=work_root,
        pinned_workdir=pinned_workdir,
        config_path=config_path,
        token=token,
        default_lang=default_lang,
        desktop=desktop,
    )
    if write_token_file:
        _write_token_file(state.token)
    handler = _make_handler(state)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd, state


def serve_studio(
    *,
    work_root: Path,
    pinned_workdir: Path | None = None,
    config_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8760,
    open_browser: bool = False,
    default_lang: str = "zh-CN",
) -> int:
    """Start the local studio server and block until interrupted."""
    httpd, state = create_server(
        work_root=work_root,
        pinned_workdir=pinned_workdir,
        config_path=config_path,
        host=host,
        port=port,
        default_lang=default_lang,
        write_token_file=True,
    )
    actual_port = httpd.server_address[1]
    url = f"http://{host}:{actual_port}/#token={state.token}"
    print(f"ReachReel Studio running at http://{host}:{actual_port}/")
    print(f"Open with auth token: {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping ReachReel Studio...")
    finally:
        state.close()
        httpd.server_close()
    return 0
