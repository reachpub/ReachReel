"""apcore Module implementations for the delivery feature plugin."""
from __future__ import annotations

from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import translate_exception
from .schemas import DeliveryOutput, EvidenceInput, ExportInput, LicensesInput, PreparePostInput


class PreparePostModule:
    input_schema = PreparePostInput
    output_schema = DeliveryOutput
    native_inputs = True
    description = "Draft publishing title options, description, and cover still from a job."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:delivery", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "prepare-post"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Prepare post package", inputs={"workdir": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.delivery_service import prepare_post_job

        try:
            return prepare_post_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class ExportModule:
    input_schema = ExportInput
    output_schema = DeliveryOutput
    native_inputs = True
    description = "Export an NLE editing handoff bundle (XML/FCPXML + media + subtitles)."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:delivery", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "export"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Export edit bundle", inputs={"workdir": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.delivery_service import export_edit_job

        try:
            return export_edit_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class EvidenceModule:
    input_schema = EvidenceInput
    output_schema = DeliveryOutput
    native_inputs = True
    description = "Export visual evidence frames and index for scenes, proposed cuts, or rendered cuts."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:delivery", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "evidence"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Export scene evidence", inputs={"workdir": "/path/to/job", "mode": "scene", "scene": 1}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.delivery_service import export_evidence_job

        try:
            return export_evidence_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc


class LicensesModule:
    input_schema = LicensesInput
    output_schema = DeliveryOutput
    native_inputs = True
    description = "Write a markdown summary of background music license metadata for a job."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=True, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:delivery", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "licenses"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Write BGM licenses", inputs={"workdir": "/path/to/job"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.delivery_service import write_licenses_job

        try:
            return write_licenses_job(inputs)
        except Exception as exc:
            raise translate_exception(exc) from exc
