"""Pydantic v2 schemas for the production feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import (
    AdvancedVoiceOptionMixin,
    AudioMixOptionMixin,
    ConfigOptionMixin,
    LanguageOptionMixin,
    ReachReelInput,
    ReachReelOutput,
    ScriptOptionMixin,
    SubtitleLayoutMixin,
    VisionOptionMixin,
    VoiceOptionMixin,
)


class JoinDetailInput(ReachReelInput):
    join: int = Field(description="1-based join index.")
    x: float = Field(description="Normalized horizontal crop center.")
    y: float = Field(description="Normalized vertical crop center.")
    zoom: float = Field(description="Zoom multiplier.")
    seconds: float = Field(description="Detail clip duration in seconds.")


class PrepareVideoInput(ReachReelInput):
    workdir: str
    filename: str
    content_language: Literal["zh", "en"] | None = None
    review_script: bool = False
    analysis_only: bool = False
    no_bgm: bool = Field(default=False, strict=True)
    batch_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    voice_profile: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    voice_engine: Literal["kokoro", "qwen3", "indextts", "say"] | None = None
    voice: str | None = Field(default=None, max_length=120)
    narration_preset: Literal[
        "oral", "casual", "literary", "documentary", "commentary", "citywalk", "travel_vlog", "street_doc",
    ] | None = None
    video_context: str | None = Field(default=None, max_length=500)


class MakeInput(
    ConfigOptionMixin,
    LanguageOptionMixin,
    VisionOptionMixin,
    ScriptOptionMixin,
    AdvancedVoiceOptionMixin,
    SubtitleLayoutMixin,
    AudioMixOptionMixin,
):
    source: str = Field(
        description="Video file, existing workdir, selection JSON, or footage folder.",
        json_schema_extra={"x-cli-positional": 1},
    )
    workspace: str | None = Field(default=None, description="Output workspace root.")
    only: str | None = Field(default=None, description="Comma-separated stages to execute.")
    review_script: bool = Field(default=False, description="Stop after writing script.md for review.")
    prepare_post: bool = Field(default=False, description="Generate publishing package after render.")
    rebuild: bool = Field(default=False, description="Bypass caches and rebuild selected stages.")
    redo_scenes_and_script: bool = Field(default=False, description="Restart analysis and script.")
    skip_video_check: bool = Field(default=False, description="Skip final QA check.")
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")
    cut_completion: Literal["auto", "blade_clear", "piece_separated"] | None = Field(
        default=None, description="Action cut completion mode.",
    )
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Subtitle timing engine.",
    )
    subtitle_mode: Literal["always-on", "selectable"] | None = Field(
        default=None, description="Subtitle rendering mode.",
    )
    subtitle_model: str | None = Field(default=None, description="Whisper model identifier.")
    height: int | None = Field(default=None, description="Target display height in pixels.")
    fps: float | None = Field(default=None, description="Target output frame rate.")
    quality: Literal["high", "balanced", "small"] | None = Field(
        default=None, description="Video encoding quality preset.",
    )
    source_root: str | None = Field(default=None, description="Source root for selection JSON.")
    keep_clips: str | None = Field(default=None, description="Comma-separated clip IDs to keep.")


class RunInput(ConfigOptionMixin, LanguageOptionMixin, ScriptOptionMixin, VoiceOptionMixin):
    source_dir: str = Field(
        description="Folder of raw source video footage.",
        json_schema_extra={"x-cli-positional": 1},
    )
    workspace: str | None = Field(default=None, description="Output workspace root.")
    basic: bool = Field(default=False, description="Use fast technical scan only.")
    theme: str = Field(default="", description="Optional selection theme filter.")
    preset: str = Field(default="broll", description="Selection preset.")
    top: int | None = Field(default=None, description="Maximum clips to select.")
    auto_join: bool = Field(default=False, description="Automatically group and join related takes.")
    join_clips: list[str] = Field(default_factory=list, description="Explicit clip specs to join.")
    join_details: list[JoinDetailInput] = Field(default_factory=list, description="Join detail zoom specs.")
    edit_only: bool = Field(default=False, description="Build joined edit without narration.")
    preview_joins: bool = Field(default=False, description="Export join previews only.")
    join_audio_fade: float = Field(default=0.0, description="Crossfade seconds between joined clips.")
    voice_gender: Literal["female", "male"] | None = Field(default=None, description="Preferred voice gender.")
    voice_style: str | None = Field(default=None, description="Preferred voice delivery style.")
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Subtitle timing engine.",
    )
    skip_video_check: bool = Field(default=False, description="Skip final QA check.")
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")


class ProductionOutput(ReachReelOutput):
    ok: bool
