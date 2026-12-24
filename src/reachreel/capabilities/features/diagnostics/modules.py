"""apcore Module implementations for the diagnostics feature plugin."""
from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import make_module_error, translate_exception
from .schemas import (
    DoctorInput,
    DoctorOutput,
    ModelDownloadInput,
    StatusInput,
    StatusOutput,
    SystemChatInput,
)


class StatusModule:
    """Inspect a work directory's stages, artifacts, staleness, and next step."""

    input_schema = StatusInput
    output_schema = StatusOutput
    native_inputs = True
    description = "Inspect a work directory's stages, artifacts, staleness, and next step."
    annotations = ModuleAnnotations(
        readonly=True,
        destructive=False,
        idempotent=True,
        open_world=False,
    )
    tags: ClassVar[list[str]] = ["plugin:diagnostics", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {
            "cli": {"group": "", "alias": "status"},
        }
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Inspect a job work directory",
            inputs={"workdir": "/path/to/job"},
            output={"workdir": "/path/to/job", "complete": False},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.i18n import t
        from reachreel.pipeline.diagnostics import workdir_status
        from reachreel.pipeline.job_settings import studio_status_settings

        workdir = Path(inputs["workdir"]).expanduser().resolve()
        if not workdir.is_dir():
            raise make_module_error(
                "REEL_WORKDIR_NOT_FOUND",
                t("error.workdir_not_found", workdir=workdir),
                suggestion="Pass an existing ReachReel job work directory.",
            )
        try:
            configured, qa_settings = studio_status_settings()
            return workdir_status(workdir, configured=configured, qa_settings=qa_settings)
        except (OSError, RuntimeError, ValueError) as exc:
            raise translate_exception(exc) from exc


class DoctorModule:
    """Collect the local environment and model availability matrix."""

    input_schema = DoctorInput
    output_schema = DoctorOutput
    native_inputs = True
    description = "Check FFmpeg, local ML libraries, voice settings, and Ollama availability."
    annotations = ModuleAnnotations(
        readonly=True,
        destructive=False,
        idempotent=True,
        open_world=True,
    )
    tags: ClassVar[list[str]] = ["plugin:diagnostics", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {
            "cli": {"group": "", "alias": "doctor"},
        }
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Check local environment",
            inputs={},
            output={"ok": True, "checks": []},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.context import ContextError, language_overrides, load_settings
        from reachreel.pipeline.diagnostics import doctor_report

        overrides = {
            **language_overrides(inputs),
            "voice": inputs.get("voice"),
            "tts_engine": inputs.get("voice_engine"),
            "qwen3_model": inputs.get("qwen3_model"),
            "tts_ref_audio": inputs.get("voice_reference_audio"),
        }
        try:
            settings, resolved_config = load_settings(
                config_path=inputs.get("config_path"),
                overrides=overrides,
                use_installed=True,
            )
        except ContextError as exc:
            raise make_module_error(exc.code, str(exc), suggestion=exc.suggestion) from exc
        report = doctor_report(settings)
        report["paths"] = {
            "config": str(resolved_config) if resolved_config else "",
            "data_root": settings.data_root or str(Path(settings.workspace).expanduser().parent),
        }
        return report

class SystemChatModule:
    description = "Propose a Studio settings or maintenance panel without applying changes."
    input_schema = SystemChatInput
    output_schema = DoctorOutput
    native_inputs = True
    annotations = ModuleAnnotations(readonly=True, destructive=False, idempotent=False,
                                    open_world=True, discoverable=False)
    tags: ClassVar[list[str]] = ["plugin:diagnostics", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "system-chat"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Show cache usage", inputs={"message": "Check cache", "section": "config", "language": "en"},
                      output={"ok": True, "section": "cache", "direction": ""})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.studio_system_service import system_suggestion

        try:
            return system_suggestion(**inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class ModelDownloadModule:
    description = "Download one explicitly selected model via local Ollama."
    input_schema = ModelDownloadInput
    output_schema = DoctorOutput
    native_inputs = True
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=True,
                                    open_world=True, discoverable=False)
    tags: ClassVar[list[str]] = ["plugin:diagnostics", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "model-download"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Install a writing model", inputs={"name": "qwen3:8b"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.studio_system_service import ollama_models

        try:
            return ollama_models(Path(inputs["config_path"]) if inputs.get("config_path") else None,
                                 download=inputs["name"])
        except Exception as exc:
            raise translate_exception(exc) from exc
