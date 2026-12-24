"""apcore Module implementations for the production feature plugin."""
from __future__ import annotations

from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import translate_exception
from .schemas import MakeInput, PrepareVideoInput, ProductionOutput, RunInput


class PrepareVideoModule:
    input_schema = PrepareVideoInput
    output_schema = ProductionOutput
    native_inputs = True
    description = "Validate a local Studio import and prepare its first production run."
    annotations = ModuleAnnotations(
        readonly=False, destructive=False, idempotent=False, open_world=False, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:production", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "prepare-video"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Prepare a video for Studio",
            inputs={"workdir": "/path/to/job", "filename": "Trip.mp4"},
            output={"ok": True, "stages": ["profile", "vlm", "script"]},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import prepare_video

        try:
            return prepare_video(**inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class MakeModule:
    input_schema = MakeInput
    output_schema = ProductionOutput
    native_inputs = True
    description = "Run the narration pipeline for a video, saved job, selection JSON, or folder."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:production", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "make"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Produce narrated video", inputs={"source": "/path/to/video.mp4"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import run_make

        try:
            return run_make(inputs, preview_only=False)
        except Exception as exc:
            raise translate_exception(exc) from exc


class PlanModule:
    input_schema = MakeInput
    output_schema = ProductionOutput
    native_inputs = True
    description = "Preview the execution plan for make without calling models or writing files."
    annotations = ModuleAnnotations(readonly=True, destructive=False, idempotent=True, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:production", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "plan"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Preview make plan", inputs={"source": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import run_make

        try:
            return run_make(inputs, preview_only=True)
        except Exception as exc:
            raise translate_exception(exc) from exc


class RunModule:
    input_schema = RunInput
    output_schema = ProductionOutput
    native_inputs = True
    description = "Scan, select, optionally join, and narrate a folder of source footage."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:production", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "run"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Process footage folder", inputs={"source_dir": "/path/to/footage"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import run_batch

        try:
            return run_batch(inputs, preview_only=False)
        except Exception as exc:
            raise translate_exception(exc) from exc


class BatchPlanModule:
    input_schema = RunInput
    output_schema = ProductionOutput
    native_inputs = True
    description = "Preview the batch/join plan for run without calling models or writing files."
    annotations = ModuleAnnotations(readonly=True, destructive=False, idempotent=True, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:production", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "batch-plan"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Preview batch plan", inputs={"source_dir": "/path/to/footage"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import run_batch

        try:
            return run_batch(inputs, preview_only=True)
        except Exception as exc:
            raise translate_exception(exc) from exc
