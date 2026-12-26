"""Shared Pydantic v2 base models and option mixins for capability inputs."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReachReelInput(BaseModel):
    """Base model for all capability inputs: rejects unknown fields."""

    model_config = ConfigDict(extra="forbid")


class ReachReelOutput(BaseModel):
    """Base model for structured capability outputs."""

    model_config = ConfigDict(extra="allow")


class ConfigOptionMixin(ReachReelInput):
    """Common optional config path field."""

    config_path: str | None = Field(
        default=None,
        description="Optional path to a ReachReel TOML configuration file.",
    )


class LanguageOptionMixin(ReachReelInput):
    """Common language, content language, and voice language override fields."""

    language: Literal["zh", "en"] | None = Field(
        default=None,
        description="Set UI and content language (zh or en) and make voiceover follow content language.",
    )
    content_language: Literal["zh", "en"] | None = Field(
        default=None,
        description="Content language for analysis, script, and subtitles (zh or en).",
    )
    voice_language: str | None = Field(
        default=None,
        description="BCP 47 language tag for narration voice synthesis.",
    )


class VisionOptionMixin(ReachReelInput):
    """Common vision model override fields."""

    ollama_url: str | None = Field(default=None, description="Ollama API endpoint URL.")
    vision_model: str | None = Field(default=None, description="Vision-language model name.")
    vision_workers: int | None = Field(default=None, description="Concurrent vision workers.")
    vision_frames: int | None = Field(default=None, description="Keyframes analyzed per shot.")
    long_video_overview: bool | None = Field(
        default=None, description="Sample long videos for narration without detailed action timing.",
    )
    vision_dedup: float | None = Field(default=None, description="Keyframe deduplication threshold.")
    shot_sensitivity: float | None = Field(default=None, description="Shot cut detection sensitivity.")


class ScriptOptionMixin(ReachReelInput):
    """Common narration script override fields."""

    llm_model: str | None = Field(default=None, description="Text LLM model name.")
    narration_preset: str | None = Field(default=None, description="Narration style preset.")
    narration_style: str | None = Field(default=None, description="Custom narration style guidance.")
    speech_tone: Literal["casual", "balanced", "formal"] | None = Field(
        default=None,
        description="Speech register override (casual spoken, balanced, or formal written).",
    )
    oral_polish: bool | None = Field(default=None, description="Enable spoken-style polish pass.")
    video_context: str | None = Field(default=None, description="Creator brief / context for the video.")
    narration_amount: float | None = Field(default=None, description="Target narration density multiplier.")


class VoiceOptionMixin(ReachReelInput):
    """Common voice synthesis override fields."""

    voice: str | None = Field(default=None, description="Voice or speaker identifier.")
    voice_profile: str | None = Field(
        default=None, description="Named local voice profile under data_root/voices.",
    )
    voice_engine: Literal["kokoro", "qwen3", "indextts", "say"] | None = Field(
        default=None, description="TTS synthesis engine.",
    )
    voice_speed: float | None = Field(default=None, description="Speech speed multiplier.")
    voice_instructions: str | None = Field(default=None, description="Voice style instructions (Qwen3).")
    voice_polish: Literal["raw", "crisp", "crisp_magnetic", "ultra_clear"] | None = Field(
        default=None, description="Narration clarity and EQ polish preset.",
    )


class AdvancedVoiceOptionMixin(VoiceOptionMixin):
    """Extended voice synthesis, cloning, and TTS sampling override fields."""

    max_speedup: float | None = Field(default=None, description="Maximum narration speedup factor.")
    voice_pitch: float | None = Field(default=None, description="Pitch shift in semitones.")
    voice_volume: float | None = Field(default=None, description="Voice volume multiplier.")
    qwen3_model: str | None = Field(default=None, description="Qwen3-TTS model identifier.")
    indextts_model: str | None = Field(default=None, description="IndexTTS model identifier.")
    voice_reference_audio: str | None = Field(default=None, description="Reference audio path for cloning.")
    voice_reference_text: str | None = Field(default=None, description="Transcript for reference audio.")
    tts_temperature: float | None = Field(
        default=None, description="TTS sampling temperature (0 uses model default).",
    )
    tts_top_p: float | None = Field(
        default=None, description="TTS nucleus sampling top-p (0 uses model default).",
    )
    tts_top_k: int | None = Field(
        default=None, description="TTS top-k sampling limit (0 uses model default).",
    )
    tts_repetition_penalty: float | None = Field(
        default=None, description="TTS repetition penalty (0 uses model default).",
    )
    tts_seed: int | None = Field(
        default=None, description="Fixed RNG seed for TTS synthesis (-1 for random).",
    )
    tts_chunk_pause: float | None = Field(
        default=None, description="Pause in seconds between split TTS chunks.",
    )


class AudioMixOptionMixin(ReachReelInput):
    """Common background music, ambient ducking, and loudness override fields."""

    bgm: bool | None = Field(default=None, description="Include background music (--bgm/--no-bgm).")
    background_music: str | None = Field(default=None, description="Explicit background music track path.")
    background_music_dir: str | None = Field(default=None, description="Background music directory.")
    background_music_fade_out: float | None = Field(default=None, description="BGM fade-out seconds.")
    background_music_volume: float | None = Field(default=None, description="BGM volume multiplier.")
    background_music_reduction: float | None = Field(default=None, description="BGM ducking reduction in dB.")
    original_audio_volume: float | None = Field(default=None, description="Original audio volume multiplier.")
    original_audio_reduction: float | None = Field(default=None, description="Original audio ducking in dB.")
    ambient_clean: Literal["off", "auto", "on"] | None = Field(
        default=None, description="Outdoor wind-noise cleanup for original ambient audio.",
    )
    loudness: float | None = Field(default=None, description="Target integrated loudness in LUFS.")


class SubtitleLayoutMixin(ReachReelInput):
    """Common subtitle layout and appearance override fields."""

    subtitle_size: int | None = Field(default=None, description="Subtitle font size in pixels.")
    subtitle_chars_per_line: int | None = Field(default=None, description="Max characters per line.")
    subtitle_preset: Literal["douyin", "reels", "shorts", "landscape"] | None = Field(
        default=None, description="Platform safe-area preset.",
    )
    subtitle_style: Literal["outline", "background", "plain"] | None = Field(
        default=None, description="Subtitle rendering look.",
    )
    subtitle_outline: float | None = Field(default=None, description="Outline thickness in pixels.")
    subtitle_background_padding: float | None = Field(
        default=None, description="Background box padding in pixels.",
    )
    subtitle_margin_bottom: int | None = Field(default=None, description="Bottom margin in pixels.")
    subtitle_margin_left: int | None = Field(default=None, description="Left margin in pixels.")
    subtitle_margin_right: int | None = Field(default=None, description="Right margin in pixels.")
