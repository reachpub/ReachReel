"""apcore Module implementations for the catalog feature plugin."""
from __future__ import annotations

import contextlib
import sys
from math import isfinite
from pathlib import Path
from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import make_module_error, translate_exception
from .schemas import CatalogOutput, PickInput, ScanInput


class ScanModule:
    input_schema = ScanInput
    output_schema = CatalogOutput
    native_inputs = True
    description = "Index a folder of raw footage into a searchable media catalog."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:catalog", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "scan"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Scan footage folder", inputs={"source_dir": "/path/to/footage"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.catalog import CatalogPipeline
        from reachreel.pipeline.context import language_overrides, load_settings, resolve_output_dir

        source = Path(inputs["source_dir"]).expanduser().resolve()
        if not source.is_dir():
            raise make_module_error("REEL_SOURCE_NOT_FOUND", f"Source folder not found: {source}")
        split_seconds = inputs.get("long_clip_split_seconds")
        if split_seconds is not None and (not isfinite(split_seconds) or split_seconds <= 0):
            raise make_module_error("REEL_INVALID_ARGUMENT", "long_clip_split_seconds must be positive and finite.")
        overrides = {
            **language_overrides(inputs),
            **{
                k: v
                for k, v in {
                    "workspace": inputs.get("workspace"),
                    "vision_model": inputs.get("vision_model"),
                }.items()
                if v is not None
            },
        }
        try:
            settings, _ = load_settings(config_path=inputs.get("config_path"), overrides=overrides, use_installed=True)
            output = resolve_output_dir(settings, Path("catalogs") / (source.name or "root"), preview_only=False)
            with contextlib.redirect_stdout(sys.stderr):
                catalog = CatalogPipeline(output, settings).scan(
                    source,
                    tier0_only=bool(inputs.get("basic")),
                    include_live_photos=bool(inputs.get("include_live_photos")),
                    split_seconds=split_seconds,
                    force=bool(inputs.get("refresh")),
                )
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "catalog_dir": str(output),
            "catalog": str(output / "catalog.json"),
            "output": str(output / "review.html"),
            "summary": catalog.summary,
        }


class PickModule:
    input_schema = PickInput
    output_schema = CatalogOutput
    native_inputs = True
    description = "Select clips from a media catalog by theme, quality, and constraints."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:catalog", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "pick"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Pick top clips", inputs={"catalog_dir": "/path/to/catalog"}, output={"ok": True})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.domain.catalog import DEFECT_FLAGS, PickOptions
        from reachreel.pipeline.catalog import CatalogPipeline
        from reachreel.pipeline.context import language_overrides, load_settings

        raw_flags = inputs.get("exclude_flags") or []
        if isinstance(raw_flags, str):
            raw_flags = [raw_flags]
        flags = tuple(
            part.strip()
            for item in raw_flags
            for part in str(item).split(",")
            if part.strip()
        )
        unknown = set(flags) - set(DEFECT_FLAGS)
        if unknown:
            raise make_module_error("REEL_INVALID_ARGUMENT", f"Unknown defect flags: {', '.join(sorted(unknown))}")
        top = inputs.get("top")
        if top is not None and top < 1:
            raise make_module_error("REEL_INVALID_ARGUMENT", "top must be >= 1")
        handoff_mode = inputs.get("handoff_mode") or "none"
        handoff_dir_raw = inputs.get("handoff_dir")
        if handoff_mode != "none" and not handoff_dir_raw:
            raise make_module_error(
                "REEL_INVALID_ARGUMENT",
                f"--handoff-dir is required when --handoff-mode is '{handoff_mode}'.",
            )
        if handoff_mode == "none" and handoff_dir_raw:
            raise make_module_error(
                "REEL_INVALID_ARGUMENT",
                "--handoff-dir cannot be used when --handoff-mode is 'none'; set --handoff-mode copy or symlink.",
            )
        handoff_dir = Path(handoff_dir_raw).expanduser() if handoff_dir_raw else None
        symlink_to = handoff_dir if handoff_mode == "symlink" else None
        copy_to = handoff_dir if handoff_mode == "copy" else None
        overrides = language_overrides(inputs)
        try:
            settings, _ = load_settings(config_path=inputs.get("config_path"), overrides=overrides, use_installed=True)
            options = PickOptions(
                theme=inputs.get("theme", "").strip(),
                preset=inputs.get("preset", "broll"),
                quality=inputs.get("quality", "all"),
                exclude_flags=flags,
                best_per_group=bool(inputs.get("best_per_group")),
                orientation=inputs.get("orientation"),
                no_people=bool(inputs.get("no_people")),
                has_speech=inputs.get("speech"),
                top=top,
                rerank=bool(inputs.get("rerank")),
            )
            with contextlib.redirect_stdout(sys.stderr):
                result = CatalogPipeline(Path(inputs["catalog_dir"]), settings).pick(
                    options,
                    name=inputs.get("name", "selection"),
                    source_root=Path(inputs["source_root"]).expanduser() if inputs.get("source_root") else None,
                    symlink_to=symlink_to,
                    copy_to=copy_to,
                    export_edit=Path(inputs["export_for_editing"]).expanduser() if inputs.get("export_for_editing") else None,
                    video_format=inputs.get("video_format") or "mp4",
                )
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {"ok": True, **result}
