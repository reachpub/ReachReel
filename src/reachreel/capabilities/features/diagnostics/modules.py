"""apcore Module implementations for the diagnostics feature plugin."""
from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import make_module_error, translate_exception
from .schemas import DoctorInput, DoctorOutput, StatusInput, StatusOutput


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
