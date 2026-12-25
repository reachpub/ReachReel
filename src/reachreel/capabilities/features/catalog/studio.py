"""Private Studio projections of the catalog application service."""
from __future__ import annotations

from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample
from pydantic import ValidationError

from ....i18n import t
from ...errors import translate_exception
from ...plugin import FeatureHost
from .schemas import (
    CatalogChatInput,
    CatalogIntent,
    CatalogOutput,
    CatalogPlanInput,
    CatalogPrepareInput,
    CatalogScanInput,
)


class _CatalogModule:
    output_schema = CatalogOutput
    native_inputs = True
    tags: ClassVar[list[str]] = ["plugin:catalog", "internal", "local"]

    def __init__(self, operation: str, schema: type, description: str, example: dict):
        self.operation = operation
        self.input_schema = schema
        self.description = description
        readonly = operation in {"plan", "chat"}
        self.annotations = ModuleAnnotations(
            readonly=readonly, destructive=False, idempotent=operation == "plan",
            open_world=False, discoverable=False,
        )
        self.metadata = {"display": {"cli": {"group": "", "alias": "catalog-" + operation}}}
        self.examples = [ModuleExample(title=description, inputs=example, output={"ok": True})]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from ....pipeline import studio_catalog_service as service

        try:
            values = self.input_schema.model_validate(inputs).model_dump()
            if self.operation == "chat":
                schema = CatalogIntent.model_json_schema()
                schema["required"] = list(schema["properties"])
                try:
                    raw = service.chat(schema, **values)
                    if not isinstance(raw, dict) or set(raw) != set(schema["required"]):
                        raise ValueError
                    intent = CatalogIntent.model_validate(raw, strict=True)
                except (ValidationError, ValueError) as exc:
                    raise ValueError(t("studio_create.chat_invalid")) from exc
                controls = intent.model_dump(exclude={"action", "reply"})
                if intent.action != "ask":
                    controls.update(service.explicit_choices(values["message"]))
                action = intent.action
                if action != "ask" and service.wants_edit_only(values["message"]):
                    action = "edit_only"
                if action == "edit_only":
                    controls = {**values["controls"], "mode": "join", "review": False}
                if action == "scan" and values["indexed"] and not service.wants_rescan(values["message"]):
                    action = "pick"
                    controls["basic"] = values["controls"]["basic"]
                return {"ok": True, "action": action, "reply": intent.reply, "controls": controls}
            actions = {"scan": service.scan, "plan": service.plan, "prepare": service.prepare}
            return actions[self.operation](**values)
        except Exception as exc:
            raise translate_exception(exc) from exc


def register_studio(host: FeatureHost) -> None:
    location = {"workdir": "/workspace/.catalog-" + "a" * 32}
    modules = [
        ("scan", CatalogScanInput, "Analyze an imported collection.", location),
        ("plan", CatalogPlanInput, "Preview library picks and grouping.", {**location, "controls": {}}),
        ("prepare", CatalogPrepareInput, "Prepare a confirmed group for narration.", {
            "workdir": "/workspace/studio-example", "collection": "a" * 32, "revision": "b" * 40,
            "selection": [0], "controls": {}, "batch_id": "c" * 32,
        }),
        ("chat", CatalogChatInput, "Suggest reviewable library controls.", {
            "message": "Pick three clips", "history": [], "controls": {}, "indexed": True,
            "selected": 0, "ui_language": "en",
        }),
    ]
    for name, schema, description, example in modules:
        host.register_module("reel.internal.catalog_" + name, _CatalogModule(name, schema, description, example))
