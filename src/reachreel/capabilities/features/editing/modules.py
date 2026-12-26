"""apcore Module implementations for the editing feature plugin."""
from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import translate_exception
from .schemas import (
    AuditionSegmentInput,
    EditingOutput,
    EditInput,
    ImportArtifactsInput,
    ReviseNarrationInput,
    StudioCutsInput,
    SuggestCutsInput,
    SuggestEditInput,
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


class UpdateSettingsModule:
    input_schema = UpdateSettingsInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Save Studio settings and mark the affected stages for a rerun."
    annotations = ModuleAnnotations(
        readonly=False, destructive=False, idempotent=False, open_world=False, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "update-settings"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Set mix loudness",
            inputs={"workdir": "/path/to/job", "changes": {"loudness": -18}},
            output={"ok": True, "updated": {"loudness": -18}},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import update_settings

        try:
            return update_settings(
                Path(inputs["workdir"]).expanduser().resolve(), inputs["changes"], expected=inputs.get("expected"),
            )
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


class SuggestEditModule:
    input_schema = SuggestEditInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Preview an edit with the local text model."
    annotations = ModuleAnnotations(
        readonly=True, destructive=False, idempotent=False, open_world=True, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "suggest-edit"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Preview an edit with the local text model.",
            inputs={"workdir": "/path/to/job", "message": "Make the subtitles larger."},
            output={"ok": True},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.studio_chat_service import suggest_edit

        try:
            return suggest_edit(**inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class ReviseNarrationModule:
    input_schema = ReviseNarrationInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Save approved narration changes together."
    annotations = ModuleAnnotations(
        readonly=False, destructive=False, idempotent=False, open_world=False, discoverable=False,
    )
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "revise-narration"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Save approved narration changes together.",
            inputs={"workdir": "/path/to/job", "before": {"1": "Morning"}, "after": {"1": "Dawn"}},
            output={"ok": True},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.studio_chat_service import revise_narration

        try:
            return revise_narration(**inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class StudioCutsModule:
    input_schema = StudioCutsInput
    output_schema = EditingOutput
    native_inputs = True
    description = "Review source-bound cut suggestions and apply only the selected changes."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False,
                                    open_world=False, discoverable=False)
    tags: ClassVar[list[str]] = ["plugin:editing", "internal", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "studio-cuts"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Review pauses", inputs={"workdir": "/path/to/job", "operation": "suggest"},
                      output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.edit_service import studio_cuts

        try:
            return studio_cuts(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc
