"""Bounded requests from project tools and voice management."""
from __future__ import annotations

import io
import json
import re
import secrets
import zipfile
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from apcore_kit.core import ApprovalRequest, ApprovalResult, Context, InMemoryApprovalHandler
from pydantic import BaseModel, ConfigDict, Field

from ..core.util import read_json, sha1_text
from ..i18n import t
from ..pipeline.context import HostContext, load_settings, use_host_context, voice_library_data_root
from ..pipeline.studio_tools_service import (
    PROJECT_ACTIONS,
    check_destinations,
    project_revision,
    scene_evidence_indices,
)
from ..pipeline.voice_profiles import REFERENCE_FILE, deletion_target

_NAME = r"^[a-z0-9][a-z0-9_-]{0,47}$"


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    action: str
    revision: str
    direction: str = Field(default="", max_length=500)
    profile: str | None = Field(default=None, pattern=_NAME)
    speed: float | None = Field(default=None, ge=0.5, le=2)
    refresh: bool = False
    strict: bool = False
    timing: Literal["speech", "segments"] = "speech"
    subtitle_mode: Literal["always-on", "selectable"] | None = None
    targets: list[str] = Field(default_factory=list, max_length=8)
    regenerate: bool = False
    selection: list[str] = Field(default_factory=list, max_length=100)
    cut_revision: str = ""
    scene: int | None = Field(default=None, ge=1, le=999999999)


def queue_tool(state: Any, wd: Path, raw: dict, run_id: str) -> dict:
    request = ToolRequest.model_validate(raw)
    action = request.action
    if action not in (*PROJECT_ACTIONS, "cut_evidence", "cut_apply", "youtube"):
        raise ValueError(t("studio_create.tool_invalid"))
    check_destinations(wd, action)
    if request.revision != project_revision(wd):
        raise ValueError(t("studio_create.tool_changed"))
    options: dict = {}
    if action == "youtube":
        from ..pipeline.studio_system_service import local_endpoint
        from ..pipeline.subtitle_translation_service import normalize_target_tag

        targets = list(dict.fromkeys(normalize_target_tag(tag) for tag in request.targets))
        if targets:
            local_endpoint(state.config_path)
        status = state.call_capability("reel.job.status", {"workdir": str(wd)})
        pending = status["pending_stages"]
        if (status.get("narration_status") or any(s in pending for s in ("probe", "profile", "vlm", "script", "tts", "mix"))
                or not request.regenerate and ("subtitles" in pending or not (wd / "subtitles.srt").is_file())):
            raise ValueError(t("studio_create.youtube_needs"))
        steps = [("subtitles", {})] if request.regenerate else []
        steps.extend(("translate", {"target_language": tag}) for tag in targets)
        steps.extend([("render", {"subtitle_mode": "selectable"}), ("qa", {})])
        return state.runner.enqueue(
            wd.name, wd, [s for s, _ in steps], config_path=state.config_path, run_id=run_id,
            stage_options=[options for _, options in steps], resume_revision=request.revision,
            asr_engine="none" if request.timing == "segments" else "mlx-whisper",
        )
    if action == "scene_evidence":
        if request.scene is None:
            raise ValueError(t("studio_create.tool_invalid"))
        options = {"mode": "scene", "scene": request.scene}
    elif action == "render" and request.subtitle_mode:
        options["subtitle_mode"] = request.subtitle_mode
    elif action == "vlm":
        options["refresh"] = request.refresh
    elif action in {"script", "post"}:
        if request.direction.strip():
            options["video_context"] = request.direction.strip()
        if action == "post":
            settings, _ = load_settings(config_path=state.config_path)
            endpoint = urlsplit(settings.ollama_url)
            if endpoint.scheme not in {"http", "https"} or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError(t("studio_create.chat_local"))
            options["ollama_url"] = settings.ollama_url
    elif action == "translate":
        from ..pipeline.studio_system_service import local_endpoint
        from ..pipeline.subtitle_translation_service import normalize_target_tag

        local_endpoint(state.config_path)
        options["target_language"] = normalize_target_tag(request.direction)
    elif action == "tts":
        if request.profile:
            state.call_capability("reel.voice_profile.show", {"name": request.profile})
            options["voice_profile"] = request.profile
        if request.speed is not None:
            options["voice_speed"] = request.speed
    elif action in {"cuts", "cut_evidence", "cut_apply"}:
        if action != "cuts" and (not request.selection or not request.cut_revision):
            raise ValueError(t("studio_create.tool_invalid"))
        options = {"operation": "suggest" if action == "cuts" else action.removeprefix("cut_"),
                   "selection": request.selection, "revision": request.cut_revision}
    return state.runner.enqueue(
        wd.name, wd, [action], config_path=state.config_path, run_id=run_id,
        tool_inputs=options, expected_revision=request.revision, qa_strict=request.strict,
        asr_engine="none" if request.timing == "segments" else "mlx-whisper",
    )


def scene_bundle(wd: Path, scene: int) -> bytes:
    """Package only the current report and its listed JPEGs with portable filenames."""
    index = scene_evidence_indices(wd, read_json(wd / "manifest.json", {}))[scene]
    if index.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Evidence index too large.")
    report = read_json(index)
    if report["scene_id"] != scene or report["index"] != str(index):
        raise ValueError("Unexpected scene report.")
    report.pop("source", None)
    report["index"] = "index.json"
    output = io.BytesIO()
    size = 0
    with zipfile.ZipFile(output, "w") as archive:
        for item in report["items"]:
            if not item["image"]:
                continue
            image = Path(item["image"])
            if (image.parent != index.parent or not re.fullmatch(r"[0-9]+-[a-zA-Z0-9_-]+[.]jpg", image.name)
                    or image.resolve() != image or not image.is_file()):
                raise ValueError("Unexpected evidence image.")
            size += image.stat().st_size
            if size > 64 * 1024 * 1024:
                raise ValueError("Evidence bundle too large.")
            archive.write(image, image.name)
            item["image"] = image.name
        archive.writestr("index.json", json.dumps(report, ensure_ascii=False, indent=2))
    return output.getvalue()


class VoiceDesign(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    name: str = Field(pattern=_NAME)
    design: str = Field(min_length=1, max_length=500)
    sample_text: str = Field(default="", max_length=500)
    voice_engine: Literal["qwen3", "indextts"] = "qwen3"
    content_language: Literal["zh", "en"] = "zh"
    speed: float = Field(default=1, ge=0.5, le=2)
    pitch: float = Field(default=0, ge=-12, le=12)


class StudioApproval(InMemoryApprovalHandler):
    """Consent is scoped to a single checked directory and this direct invocation."""

    async def request_approval(self, request: ApprovalRequest) -> ApprovalResult:
        name = request.context.data.pop("studio.confirmed_profile", None)
        target = request.context.data.get("reachreel.delete_target")
        if (request.module_id == "reel.voice_profile.delete" and request.caller_id is None
                and request.context.call_chain == [request.module_id] and target
                and name == request.arguments.get("name") == target[0].name):
            return ApprovalResult("approved", approved_by="studio")
        return ApprovalResult("rejected")


def _profile(state: Any, name: str) -> tuple:
    if not re.fullmatch(_NAME, name):
        raise ValueError(t("studio_create.voice_invalid"))
    target = deletion_target(name, voice_library_data_root(state.config_path))
    folder = target[0]
    if not target[2] or any((folder / file).is_symlink() for file in ("profile.json", REFERENCE_FILE)):
        raise ValueError(t("studio_create.voice_invalid"))
    return target


def voice_get(state: Any, path: str) -> dict | Path:
    match = re.fullmatch(r"/api/voice-profiles/tasks/([a-f0-9]{32})", path)
    if match:
        wd = state.work_root / (".voice-" + match[1])
        if wd.resolve() != wd or not wd.is_dir():
            raise ValueError(t("studio_create.voice_invalid"))
        status = state.runner.job_state(wd.name)
        if status == "idle":
            events = state.runner.recent_events(wd, limit=1)
            status = events[-1].get("status", "failed") if events else "failed"
        return {"ok": True, "status": status}
    match = re.fullmatch(r"/api/voice-profiles/([^/]+)(/preview/reference.wav)?", path)
    if not match:
        raise ValueError(t("studio_create.voice_invalid"))
    target = _profile(state, match[1])
    audio = target[0] / REFERENCE_FILE
    if match[2]:
        if audio.resolve() != audio or not audio.is_file():
            raise ValueError(t("studio_create.voice_invalid"))
        return audio
    data = state.call_capability("reel.voice_profile.show", {"name": match[1]})["profile"]
    fields = ("engine", "source", "content_language", "instruct", "speed", "pitch", "duration", "voice_polish")
    return {"ok": True, "revision": sha1_text(repr(target)), "audio": audio.is_file(),
            "profile": {k: data.get(k) for k in fields}}


def voice_post(state: Any, path: str, body: dict) -> dict:
    if path == "/api/voice-profiles/design":
        values = VoiceDesign.model_validate(body)
        if not values.design.strip():
            raise ValueError(t("studio_create.voice_invalid"))
        key = secrets.token_hex(16)
        wd = state.work_root / (".voice-" + key)
        if wd.resolve() != wd:
            raise ValueError(t("error.studio_path_escape"))
        wd.mkdir(mode=0o700, parents=True)
        state.runner.enqueue(wd.name, wd, ["voice_design"], config_path=state.config_path,
                             tool_inputs=values.model_dump())
        return {"ok": True, "task": key}
    task = re.fullmatch(r"/api/voice-profiles/tasks/([a-f0-9]{32})/cancel", path)
    if task and not body:
        return {"ok": True, "canceled": state.runner.cancel(".voice-" + task[1])}
    match = re.fullmatch("/api/voice-profiles/([^/]+)/delete", path)
    if not match or set(body) != {"confirm_name", "revision"} or body["confirm_name"] != match[1]:
        raise ValueError(t("studio_create.voice_invalid"))
    target = _profile(state, match[1])
    if body["revision"] != sha1_text(repr(target)):
        raise ValueError(t("voice_profile.target_changed"))
    context = Context.create(data={"studio.confirmed_profile": match[1], "reachreel.delete_target": target})
    with use_host_context(HostContext(config_path=str(state.config_path) if state.config_path else None)):
        return state.runtime.call("reel.voice_profile.delete", {"name": match[1]}, context=context)
