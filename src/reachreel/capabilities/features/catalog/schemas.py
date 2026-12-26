"""Pydantic v2 schemas for the catalog feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import ConfigOptionMixin, LanguageOptionMixin, ReachReelInput, ReachReelOutput


class ScanInput(ConfigOptionMixin, LanguageOptionMixin):
    source_dir: str = Field(
        description="Folder of raw video footage to index.",
        json_schema_extra={"x-cli-positional": 1},
    )
    workspace: str | None = Field(default=None, description="Output workspace root.")
    basic: bool = Field(default=False, description="Run Tier 0 technical scan only.")
    include_live_photos: bool = Field(default=False, description="Include Live Photo companion clips.")
    long_clip_split_seconds: float | None = Field(
        default=None, description="Split threshold in seconds for long clips.",
    )
    vision_model: str | None = Field(default=None, description="Vision-language model name.")
    refresh: bool = Field(default=False, description="Force rescan ignoring cached entries.")


class PickInput(ConfigOptionMixin, LanguageOptionMixin):
    catalog_dir: str = Field(
        description="Path to an existing catalog directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    theme: str = Field(default="", description="Optional theme query for semantic selection.")
    preset: str = Field(default="broll", description="Selection preset.")
    quality: Literal["pick", "keep", "all"] = Field(default="all", description="Minimum quality tier.")
    exclude_flags: list[str] = Field(default_factory=list, description="Defect flags to exclude.")
    best_per_group: bool = Field(default=False, description="Keep only the best clip per duplicate group.")
    orientation: Literal["vertical", "horizontal"] | None = Field(
        default=None, description="Filter by orientation.",
    )
    no_people: bool = Field(default=False, description="Exclude clips with people detected.")
    speech: bool | None = Field(default=None, description="Filter by speech presence (--speech/--no-speech).")
    top: int | None = Field(default=None, description="Maximum number of clips to pick.")
    rerank: bool = Field(default=False, description="Rerank candidates with the LLM.")
    name: str = Field(default="selection", description="Selection file name.")
    source_root: str | None = Field(default=None, description="Source root for relative paths.")
    handoff_mode: Literal["none", "symlink", "copy"] = Field(
        default="none", description="Optional file handoff mode.",
    )
    handoff_dir: str | None = Field(default=None, description="Destination directory for symlink/copy handoff.")
    export_for_editing: str | None = Field(default=None, description="Export selected clips for NLE editing.")
    video_format: Literal["mp4", "mov"] = Field(
        default="mp4", description="Container format for edit export.",
    )


class CatalogOutput(ReachReelOutput):
    ok: bool


class CatalogControls(ReachReelInput):
    theme: str = Field(default="", max_length=150)
    preset: Literal["all", "broll", "vlog"] = "all"
    quality: Literal["all", "pick", "keep"] = "all"
    orientation: Literal["any", "horizontal", "vertical"] = "any"
    speech: Literal["any", "yes", "no"] = "any"
    no_people: bool = False
    dedup: bool = True
    limit: int = Field(default=0, ge=0, le=500)
    mode: Literal["separate", "auto", "join"] = "separate"
    basic: bool = False
    review: bool = False
    brief: str = Field(default="", max_length=500)


class CatalogIntent(CatalogControls):
    action: Literal["scan", "pick", "produce", "adjust", "ask", "edit_only"]
    reply: str = Field(min_length=1, max_length=1200)


class CatalogChatInput(ReachReelInput):
    message: str = Field(min_length=1, max_length=1000)
    history: list[str] = Field(default_factory=list, max_length=6)
    controls: CatalogControls
    selected: int = Field(ge=0, le=500)
    indexed: bool
    ui_language: Literal["en", "zh-CN"]


class CatalogScanInput(ReachReelInput):
    workdir: str
    basic: bool = False


class ClipTrim(ReachReelInput):
    index: int = Field(ge=0, strict=True)
    position: int | None = Field(default=None, ge=0, lt=500, strict=True)
    start: float = Field(ge=0, allow_inf_nan=False, strict=True)
    end: float = Field(gt=0, allow_inf_nan=False, strict=True)


class CatalogPlanInput(ReachReelInput):
    workdir: str
    controls: CatalogControls
    selection: list[int] | None = Field(default=None, max_length=500)
    revision: str | None = None
    include_items: bool = False
    trims: list[ClipTrim] = Field(default_factory=list, max_length=500)
    edit_only: bool = Field(default=False, strict=True)


class CatalogPrepareInput(ReachReelInput):
    workdir: str
    collection: str = Field(pattern=r"^[a-f0-9]{32}$")
    revision: str
    selection: list[int] = Field(min_length=1, max_length=500)
    controls: CatalogControls
    trims: list[ClipTrim] = Field(default_factory=list, max_length=500)
    edit_only: bool = Field(default=False, strict=True)
    batch_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    voice_profile: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
