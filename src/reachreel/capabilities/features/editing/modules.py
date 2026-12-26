"""apcore Module implementations for the editing feature plugin."""
from __future__ import annotations

from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import translate_exception
from .schemas import (
    AuditionSegmentInput,
    EditingOutput,
    EditInput,
    ImportArtifactsInput,
    SuggestCutsInput,
    UndoInput,
    UpdateSettingsInput,
)


class EditModule:
    input_schema = EditInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Edit narration segments, delivery overrides, or video cuts in a job."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:editing", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "edit"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Edit segment text", inputs={"workdir": "/path/to/job", "segment_id": 1, "text": "Hello"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import edit_job

        try:
            return edit_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class SuggestCutsModule:
    input_schema = SuggestCutsInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Analyze a job and propose read-only cut suggestions."
    annotations = ModuleAnnotations(readonly=True, destructive=False, idempotent=True, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:editing", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "suggest-cuts"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Suggest cuts", inputs={"workdir": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import suggest_cuts_job

        try:
            return suggest_cuts_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class ImportArtifactsModule:
    input_schema = ImportArtifactsInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Import edited scripts, subtitles, audio tracks, cuts, or timeline into a job."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:editing", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "import"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Import edited script", inputs={"workdir": "/path/to/job", "script_path": "/path/to/script.json"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import import_artifacts_job

        try:
            return import_artifacts_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class UndoModule:
    input_schema = UndoInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Undo the most recent edit or import snapshot for a job."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:editing", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "undo"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Undo last edit", inputs={"workdir": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import undo_job

        try:
            return undo_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class AuditionSegmentModule:
    input_schema = AuditionSegmentInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Synthesize a single enabled narration segment for Studio audition."
    annotations = ModuleAnnotations(
        readonly=False, destructive=False, idempotent=False, open_world=False, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "audition-segment"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Audition segment 1", inputs={"workdir": "/path/to/job", "segment_id": 1}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import audition_segment_job

        try:
            return audition_segment_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class UpdateSettingsModule:
    input_schema = UpdateSettingsInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Update editable global settings for a ReachReel job under the workdir write lock."
    annotations = ModuleAnnotations(
        readonly=False, destructive=False, idempotent=True, open_world=False, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "update-settings"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Update job loudness",
            inputs={"workdir": "/path/to/job", "changes": {"loudness": -14.0}},
            output={"ok": True},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import update_settings_job

        try:
            return update_settings_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc
