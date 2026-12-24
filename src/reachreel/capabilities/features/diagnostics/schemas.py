"""Pydantic v2 schemas for the diagnostics feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import ConfigOptionMixin, LanguageOptionMixin, ReachReelInput, ReachReelOutput


class StatusInput(ReachReelInput):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )


class StatusOutput(ReachReelOutput):
    workdir: str
    complete: bool


class DoctorInput(ConfigOptionMixin, LanguageOptionMixin):
    voice: str | None = Field(
        default=None,
        description="Optional TTS voice override to validate.",
    )
    voice_engine: Literal["kokoro", "qwen3", "indextts", "say"] | None = Field(
        default=None,
        description="Optional TTS engine override to validate.",
    )
    qwen3_model: str | None = Field(
        default=None,
        description="Optional Qwen3-TTS model identifier override.",
    )
    voice_reference_audio: str | None = Field(
        default=None,
        description="Optional reference audio path for Qwen3 voice cloning checks.",
    )


class DoctorOutput(ReachReelOutput):
    ok: bool

class SystemChatInput(ReachReelInput):
    message: str = Field(min_length=1, max_length=1000)
    section: Literal["config", "models", "cache", "plan", "inspect"]
    language: Literal["en", "zh-CN"]
    focus: str = Field(default="", max_length=80)


class ModelDownloadInput(ConfigOptionMixin):
    name: str = Field(min_length=1, max_length=256)
