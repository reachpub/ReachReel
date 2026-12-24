"""Pydantic v2 schemas for the stages feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import (
    AdvancedVoiceOptionMixin,
    AudioMixOptionMixin,
    ConfigOptionMixin,
    LanguageOptionMixin,
    ReachReelOutput,
    ScriptOptionMixin,
    SubtitleLayoutMixin,
    VisionOptionMixin,
)


class AnalyzeInput(ConfigOptionMixin, LanguageOptionMixin, VisionOptionMixin):
    source: str = Field(
        description="Source video file or existing work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    workspace: str | None = Field(default=None, description="Output workspace root for new jobs.")
    refresh: bool = Field(default=False, description="Bypass local and shared analysis caches.")
    cut_completion: Literal["auto", "blade_clear", "piece_separated"] | None = Field(
        default=None, description="Action cut completion mode.",
    )
    suggest_cuts: bool = Field(default=False, description="Generate cut suggestions after analysis.")


class ScriptInput(ConfigOptionMixin, LanguageOptionMixin, ScriptOptionMixin, VisionOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )


class VoiceoverInput(ConfigOptionMixin, LanguageOptionMixin, AdvancedVoiceOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )


class SubtitleInput(ConfigOptionMixin, LanguageOptionMixin, SubtitleLayoutMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Timing source: speech (Whisper) or segments (TTS bounds).",
    )
    subtitle_model: str | None = Field(default=None, description="Whisper model identifier.")


class TranslateSubtitlesInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    target_language: str = Field(description="Language tag for the exported subtitles.")


class MixInput(ConfigOptionMixin, AudioMixOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )


class RenderInput(ConfigOptionMixin, SubtitleLayoutMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    subtitle_mode: Literal["always-on", "selectable"] | None = Field(
        default=None, description="Burned-in (always-on) or soft track (selectable) subtitles.",
    )
    height: int | None = Field(default=None, description="Target display height in pixels.")
    fps: float | None = Field(default=None, description="Target output frame rate.")
    quality: Literal["high", "balanced", "small"] | None = Field(
        default=None, description="Video encoding quality preset.",
    )


class CheckVideoInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")


class StageOutput(ReachReelOutput):
    ok: bool
    workdir: str
