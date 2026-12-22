"""Pydantic v2 schemas for the voice_profiles feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import ConfigOptionMixin, ReachReelOutput


class VoiceProfileListInput(ConfigOptionMixin):
    """List saved local voice profiles under data_root/voices."""


class VoiceProfileShowInput(ConfigOptionMixin):
    name: str = Field(
        description="Name of the saved voice profile.",
        json_schema_extra={"x-cli-positional": 1},
    )


class VoiceProfileCreateInput(ConfigOptionMixin):
    name: str = Field(
        description="Profile identifier (lowercase letters, digits, '-' or '_').",
        json_schema_extra={"x-cli-positional": 1},
    )
    audio_path: str | None = Field(
        default=None,
        description="Path to an authorized reference recording (5-18s clean speech).",
    )
    design: str | None = Field(
        default=None,
        description="Text description for Qwen3-TTS VoiceDesign to create a new studio host voice.",
    )
    sample_text: str | None = Field(
        default=None,
        description="Optional sentence spoken when creating a profile from --design.",
    )
    voice_engine: Literal["indextts", "qwen3"] = Field(
        default="indextts",
        description="Default TTS engine bound to this profile.",
    )
    model: str | None = Field(
        default=None,
        description="Optional model identifier override for the chosen engine.",
    )
    reference_text: str | None = Field(
        default=None,
        description="Exact transcript of the reference audio (used by Qwen3 Base).",
    )
    transcribe: bool = Field(
        default=False,
        description="Automatically transcribe reference audio with local mlx-whisper.",
    )
    content_language: Literal["zh", "en"] = Field(
        default="zh",
        description="Primary spoken language for this voice profile.",
    )
    voice_polish: Literal["raw", "crisp", "crisp_magnetic", "ultra_clear"] = Field(
        default="crisp",
        description="Default narration clarity/EQ polish preset for this profile.",
    )
    speed: float = Field(default=1.0, description="Default speech speed multiplier.")
    pitch: float = Field(default=0.0, description="Default pitch shift in semitones.")
    temperature: float = Field(default=0.62, description="Default sampling temperature.")
    top_k: int = Field(default=25, description="Default sampling top-k.")
    trim_silence: bool = Field(
        default=True,
        description="Trim outer silence from the reference audio during import.",
    )
    master: bool = Field(
        default=True,
        description="Apply de-mud, clarity EQ, and loudness mastering to the reference clip.",
    )
    notes: str = Field(default="", description="Optional note describing this voice.")
    overwrite: bool = Field(
        default=False,
        description="Replace an existing voice profile with the same name.",
    )


class VoiceProfileDeleteInput(ConfigOptionMixin):
    name: str = Field(
        description="Name of the saved voice profile to remove.",
        json_schema_extra={"x-cli-positional": 1},
    )


class VoiceProfileOutput(ReachReelOutput):
    ok: bool = True


class VoiceProfileListOutput(ReachReelOutput):
    ok: bool = True
    voices_dir: str
    profiles: list[dict] = Field(default_factory=list)
