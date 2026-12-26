"""Authenticated Studio host utilities. Public discovery never dispatches an inspected module."""
from __future__ import annotations

import re
import secrets
import shutil
import sys
from dataclasses import asdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.paths import config_path as default_config_path
from ..core.util import platform_supported, run
from ..i18n import t
from ..pipeline.diagnostics import detect_memory_gb, recommended_models_for_memory
from ..pipeline.production_service import configured_video_language
from ..pipeline.studio_system_service import (
    cache_inventory,
    configuration,
    local_endpoint,
    ollama_models,
    save_configuration,
)


class ConfigurationChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str
    changes: dict[str, str | None] = Field(default_factory=dict, max_length=120)
    init: bool = False
    confirm: Literal["save"]


def public_commands(runtime: Any) -> dict:
    """Expose command aliases, not an HTTP capability execution surface."""
    commands = {}
    for module_id in runtime.registry.list():
        definition = runtime.registry.get_definition(module_id)
        if not definition or module_id.startswith("reel.internal.") or not definition.annotations.discoverable:
            continue
        display = definition.metadata["display"]["cli"]
        command = " ".join(filter(None, (display.get("group"), display["alias"])))
        commands[command] = definition
    return commands


def _inspect(state: Any, action: str, body: dict) -> dict:
    commands = public_commands(state.runtime)
    if action == "inspect" and not body:
        return {"commands": [
            {"command": name, "id": item.module_id, "description": item.description, "tags": item.tags,
             "readonly": item.annotations.readonly, "approval": item.annotations.requires_approval}
            for name, item in sorted(commands.items())
        ]}
    name = body.get("command")
    if not isinstance(name, str) or name not in commands:
        raise ValueError(t("studio_create.sys_invalid"))
    definition = commands[name]
    if action == "describe" and set(body) == {"command"}:
        return {"schema": definition.input_schema, "output": definition.output_schema,
                "examples": [example.inputs for example in definition.examples]}
    if action == "validate" and set(body) == {"command", "inputs"} and isinstance(body["inputs"], dict):
        result = state.runtime.executor.validate(definition.module_id, body["inputs"])
        return {"validation": asdict(result)}
    raise ValueError(t("studio_create.sys_invalid"))


def _download(state: Any, action: str, body: dict) -> dict:
    if action == "download" and set(body) == {"name", "confirm"} and body["confirm"] == "download":
        model = body["name"]
        if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:._-]{0,159}", model):
            raise ValueError(t("studio_create.sys_invalid"))
        key = secrets.token_hex(16)
        folder = state.work_root / (".model-" + key)
        if folder.resolve() != folder:
            raise ValueError(t("error.studio_path_escape"))
        folder.mkdir(parents=True, mode=0o700)
        state.runner.enqueue(folder.name, folder, ["model_download"], config_path=state.config_path,
                             tool_inputs={"name": model})
        return {"task": key}
    if action not in {"download-status", "download-cancel"} or set(body) != {"task"}:
        raise ValueError(t("studio_create.sys_invalid"))
    key = body["task"]
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError(t("studio_create.sys_invalid"))
    folder = state.work_root / (".model-" + key)
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError(t("studio_create.sys_invalid"))
    if action == "download-cancel":
        return {"canceled": state.runner.cancel(folder.name)}
    status = state.runner.job_state(folder.name)
    if status == "idle":
        events = state.runner.recent_events(folder, limit=1)
        status = events[-1].get("status", "failed") if events else "failed"
    return {"status": status}


def system_request(state: Any, action: str, body: dict, language: str) -> dict:
    if action in ("inspect", "describe", "validate"):
        return _inspect(state, action, body)
    if action == "config" and not body:
        return {**configuration(state.config_path), "editor": sys.platform == "darwin"}
    if action == "editor" and sys.platform == "darwin" and body == {"confirm": "editor"}:
        target = state.config_path or default_config_path()
        if target.is_symlink() or not target.is_file():
            raise ValueError(t("studio_create.sys_invalid"))
        run(["/usr/bin/open", "-t", target.absolute()], timeout=10)
        return {"opened": True}
    if action == "setup" and not body and state.desktop:
        local_endpoint(state.config_path)
        config = configuration(state.config_path)
        fields = {field["key"]: field for field in config["fields"]}
        values = {key: field["value"] for key, field in fields.items()}
        report = state.call_capability("reel.diagnostics.doctor", {})
        checks = {entry["id"]: entry for entry in report["checks"]}
        online = checks["ollama"]["ok"]
        names = {model["name"] for model in ollama_models(state.config_path)["models"]} if online else set()
        models = [
            {"key": key, "name": values[key], "ready": values[key] in names or values[key] + ":latest" in names}
            for key in ("vision_model", "llm_model")
        ]
        memory_gb = detect_memory_gb()
        recommended = recommended_models_for_memory(memory_gb)
        try:
            disk_free_gb = round(shutil.disk_usage(state.work_root).free / (1024 ** 3), 1)
        except OSError:
            disk_free_gb = None
        return {
            "online": online, "models": models,
            "memory_gb": memory_gb,
            "recommended": recommended,
            "disk_free_gb": disk_free_gb,
            "platform_supported": platform_supported(),
            "can_use_light": not any(fields[key]["locked"] for key in ("vision_model", "llm_model", "vision_workers")),
            "engine": values["tts_engine"], "revision": config["revision"],
            "vision_workers": values["vision_workers"],
            "can_use_system_voice": not (values["voice_profile"] or values["voice"] or fields["tts_engine"]["locked"]),
            "missing": [entry["label"] for key, entry in checks.items()
                        if entry["required"] and not entry["ok"]
                        and key not in {"ollama", "memory"} and not key.startswith("model.")],
        }
    if action == "models" and not body:
        return ollama_models(state.config_path)
    if action.startswith("download"):
        return _download(state, action, body)
    if action == "cache" and not body:
        return cache_inventory(state.config_path)
    if action == "clean" and set(body) == {"revision", "confirm"} and body["confirm"] == "clean":
        if not isinstance(body["revision"], str) or not body["revision"]:
            raise ValueError(t("studio_create.sys_invalid"))
        with state.runner.maintenance():
            return cache_inventory(state.config_path, clean_revision=body["revision"])
    if action == "save":
        change = ConfigurationChange.model_validate(body)
        with state.runner.maintenance():
            result = save_configuration(state.config_path, change.revision, change.changes, change.init)
            state.fixed_language = configured_video_language(state.config_path)
            return {**result, "fixed_language": state.fixed_language}
    if action == "plan" and set(body) == {"job"} and isinstance(body["job"], str):
        folder = state.resolve_job(body["job"])
        if not folder or state.runner.job_state(folder.name) != "idle":
            raise ValueError(t("studio_create.sys_job"))
        return state.call_capability("reel.job.plan", {"source": str(folder)})
    if action == "chat" and set(body) <= {"message", "section", "focus"}:
        if not state._chat_lock.acquire(blocking=False):
            raise ValueError(t("studio_create.chat_busy"))
        try:
            return state.call_capability("reel.internal.system_chat", {**body, "language": language})
        finally:
            state._chat_lock.release()
    raise ValueError(t("studio_create.sys_invalid"))
