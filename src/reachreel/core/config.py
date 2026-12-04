"""Configuration for the local video narration pipeline."""
from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..i18n import normalize_language
from ..languages import (
    PROFILES,
    LanguageProfile,
    normalize_tag,
    profile_for,
    require_voice_match,
    resolve_asr_language,
)
from ..prompts import load_prompt
from ..prompts import normalize_language as normalize_content_language
from ..prompts import text as prompt_text

DEFAULT_QWEN3_CUSTOM_VOICE_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit"
DEFAULT_QWEN3_BASE_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
CUT_COMPLETIONS = ("auto", "blade_clear", "piece_separated")


@dataclass
class Settings:
    # Language
    ui_language: str = "en"  # en | zh-CN
    content_language: str = "zh"  # zh | en

    # Model / service
    ollama_url: str = "http://localhost:11434"
    vlm_model: str = "qwen3-vl:8b-instruct"
    llm_model: str = "qwen3:30b-instruct"
    vlm_workers: int = 2
    vlm_frames_per_scene: int = 3
    vlm_max_width: int = 768
    # Mean absolute difference (0-255) between 16x16 grayscale thumbnails below
    # which a frame counts as a duplicate of the previous kept one. 0 disables it.
    vlm_frame_dedup: float = 4.0
    cut_completion: str = "auto"
    llm_temperature: float = 0.6

    # Scene detection
    scene_threshold: float = 0.32
    min_scene_seconds: float = 1.2
    max_scene_seconds: float = 8.0
    max_scenes: int = 160

    # Script
    style_preset: str = "oral"  # oral | casual | literary | documentary | commentary
    style: str = ""  # custom style override; empty = resolved from style_preset
    script_oral_polish: bool = True
    brief: str = ""
    speech_chars_per_second: float = 0.0  # 0 = language default (3.9 zh, 14.5 en)
    narration_density: float = 0.62
    min_gap_seconds: float = 0.28
    start_offset: float = 0.7
    tail_padding: float = 0.8
    max_speedup: float = 1.32

    # TTS
    tts_engine: str = "kokoro"  # kokoro | qwen3 | say
    # BCP 47 tag for the voiceover language; empty follows content_language.
    # Engine codes (Kokoro a/b/z, Whisper zh/en) never appear here.
    tts_language: str = ""
    kokoro_model: str = "mlx-community/Kokoro-82M-4bit"
    qwen3_model: str = ""  # empty = auto (CustomVoice-6bit or Base-bf16 when tts_ref_audio is set)
    voice: str = ""  # empty = language/engine default; kokoro supports comma blending
    tts_speed: float = 1.0
    tts_instruct: str = ""  # emotion/delivery instruction (Qwen3 CustomVoice / VoiceDesign)
    tts_ref_audio: str = ""  # reference audio path for Qwen3 Base voice cloning
    tts_ref_text: str = ""  # exact transcript of tts_ref_audio
    tts_temperature: float = 0.0  # 0 = model default
    tts_top_p: float = 0.0  # 0 = model default
    tts_top_k: int = 0  # 0 = model default
    tts_repetition_penalty: float = 0.0  # 0 = model default
    tts_seed: int = -1  # >= 0 fixes the RNG seed
    tts_chunk_pause_seconds: float = 0.12  # pause in seconds between split chunks within one segment
    tts_pitch: float = 0.0  # pitch shift in semitones
    tts_volume: float = 1.0  # pre-mix narration gain multiplier
    say_voice: str = ""  # empty = language default (Tingting, Samantha, Daniel)

    # ASR / subtitles
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"
    # Whisper hint; empty follows the primary subtag of content_language.
    asr_language: str = ""
    subtitle_text: str = "script"  # script | asr
    subtitle_max_chars: int = 0  # 0 = language default (18 zh, 42 en)
    subtitle_max_lines: int = 2
    subtitle_max_seconds: float = 6.0
    subtitle_font: str = ""  # empty = language default (PingFang SC, Helvetica Neue)
    subtitle_size: int = 48  # output pixels (ASS PlayRes = output resolution)
    # outline: white text + black outline (covers little of the frame)
    # box: white text on a translucent black box (older behaviour)
    # none: plain white text, no stroke and no shadow (bright footage may wash it out)
    subtitle_render: str = "outline"
    subtitle_outline: float = 0.0  # outline thickness in output pixels; 0 = auto
    subtitle_box_padding: float = 0.0  # box mode padding in output pixels; 0 = auto
    subtitle_preset: str = ""  # "" | douyin | reels | shorts | landscape
    subtitle_margin_v: int = 36
    subtitle_margin_left: int = 50
    subtitle_margin_right: int = 50

    # Audio
    bgm_dir: str = "inputs/bgm"
    bgm_file: str = ""
    bgm_volume: float = 0.20
    bgm_duck_db: float = -16.0
    ambient_volume: float = 0.16
    ambient_duck_db: float = -10.0
    target_lufs: float = -14.0
    true_peak: float = -1.5
    two_pass_loudnorm: bool = True
    bgm_fade_seconds: float = 2.0

    # Render
    output_height: int = 0  # 0 = keep source height
    output_fps: float = 0.0  # 0 = keep source fps
    crf: int = 18
    preset: str = "medium"
    audio_bitrate: str = "192k"
    burn_subtitles: bool = True

    # QA thresholds. Config keys use a [qa] table, e.g. qa.freeze_min_seconds = 3.
    qa_duration_warn_seconds: float = 0.5
    qa_duration_fail_seconds: float = 2.0
    qa_av_sync_warn_seconds: float = 0.2
    qa_av_sync_fail_seconds: float = 0.8
    qa_lufs_warn_delta: float = 2.0
    qa_lufs_fail_delta: float = 4.0
    qa_true_peak_tolerance_db: float = 0.6
    qa_true_peak_ceiling_db: float = 0.0
    qa_black_min_seconds: float = 0.5
    qa_black_pixel_threshold: float = 0.10
    qa_black_longest_fail_seconds: float = 3.0
    qa_black_total_fail_seconds: float = 5.0
    qa_freeze_noise: float = 0.0005
    qa_freeze_min_seconds: float = 3.0
    qa_freeze_fail_seconds: float = 8.0
    qa_freeze_motion_threshold: float = 0.02
    qa_freeze_sample_seconds: float = 20.0
    qa_clip_peak_db: float = -0.1
    qa_clip_sample_ratio: float = 0.0005
    qa_clip_flat_factor: float = 0.5
    qa_subtitle_char_warn_extra: int = 4
    qa_subtitle_char_fail_extra: int = 10
    qa_subtitle_safe_tolerance_px: float = 6.0
    qa_subtitle_overflow_tolerance_px: float = 20.0
    qa_narration_subtitle_tolerance_seconds: float = 0.9
    qa_narration_subtitle_fail_ratio: float = 0.5
    qa_skip_subtitle_pixels: bool = False

    # Cache
    cache_enabled: bool = True
    cache_dir: str = ""  # empty = platform cache dir (macOS: ~/Library/Caches/reachreel)

    # Paths
    workspace: str = "output"
    workspace_configured: bool = field(default=False, init=False, repr=False)
    bgm_root_resolved: Path | None = field(default=None, repr=False)

    @classmethod
    def load(
        cls,
        path: Path | None = None,
        overrides: dict[str, Any] | None = None,
        *,
        inherited: dict[str, Any] | None = None,
    ) -> Settings:
        """Load defaults, saved job settings, explicit config, environment, and CLI in order."""
        data: dict[str, Any] = {}
        base: Path | None = None
        if path and path.exists():
            with path.open("rb") as fh:
                data = tomllib.load(fh)
            if "workspace" not in data and "work_root" in data:
                data["workspace"] = data["work_root"]
            base = path.parent
            for key in ("bgm_dir", "bgm_file", "workspace", "tts_ref_audio"):
                if data.get(key):
                    value = Path(str(data[key])).expanduser()
                    if not value.is_absolute():
                        value = base / value
                    data[key] = str(value)
        settings = cls()
        valid = {f.name for f in fields(cls) if f.name != "workspace_configured"}
        configured: dict[str, Any] = {}
        tts_aliases = {
            "engine": "tts_engine",
            "language": "tts_language",
            "voice": "voice",
            "kokoro_model": "kokoro_model",
            "qwen3_model": "qwen3_model",
            "say_voice": "say_voice",
            "speed": "tts_speed",
            "instruct": "tts_instruct",
            "ref_audio": "tts_ref_audio",
            "ref_text": "tts_ref_text",
            "temperature": "tts_temperature",
            "top_p": "tts_top_p",
            "top_k": "tts_top_k",
            "repetition_penalty": "tts_repetition_penalty",
            "seed": "tts_seed",
            "chunk_pause": "tts_chunk_pause_seconds",
            "chunk_pause_seconds": "tts_chunk_pause_seconds",
            "pitch": "tts_pitch",
            "volume": "tts_volume",
        }
        for key, value in data.items():
            if key == "qa" and isinstance(value, dict):
                # [qa] table: freeze_min_seconds -> qa_freeze_min_seconds
                for sub_key, sub_value in value.items():
                    attr = f"qa_{sub_key}"
                    if attr in valid and sub_value is not None:
                        configured[attr] = sub_value
            elif key == "tts" and isinstance(value, dict):
                # Optional [tts] table alias: speed -> tts_speed, etc.
                for sub_key, sub_value in value.items():
                    attr = tts_aliases.get(sub_key, sub_key)
                    if attr in valid and sub_value is not None:
                        if attr == "tts_ref_audio" and sub_value and base is not None:
                            ref_path = Path(str(sub_value)).expanduser()
                            if not ref_path.is_absolute():
                                ref_path = base / ref_path
                            sub_value = str(ref_path)
                        configured[attr] = sub_value
            elif key in valid and value is not None:
                configured[key] = value
        settings.workspace_configured = "workspace" in configured
        for key, value in (inherited or {}).items():
            if key == "ollama_url":
                value = public_ollama_url(value)
            if key in valid and value is not None:
                setattr(settings, key, value)
        settings.content_language = normalize_content_language(settings.content_language)
        cli = {
            key: value for key, value in (overrides or {}).items()
            if key in valid and value is not None
        }
        for layer in (configured, cls.environment_values(), cli):
            # A new selector resets its dependent override from lower-priority layers.
            current_engine = str(settings.tts_engine or "kokoro").strip().lower()
            engine = str(layer.get("tts_engine", current_engine) or "kokoro").strip().lower()
            current_voice_profile = settings._voice_profile()
            if "voice" not in layer and (
                engine != current_engine or (engine == "qwen3" and layer.get("tts_ref_audio"))
            ):
                settings.voice = ""
            if "style_preset" in layer and "style" not in layer:
                settings.style = ""
            if "bgm_dir" in layer and "bgm_file" not in layer:
                settings.bgm_file = ""
            for key, value in layer.items():
                if key == "content_language":
                    value = normalize_content_language(value)
                setattr(settings, key, value)
            if (
                engine == "kokoro" and settings.voice and "voice" not in layer
                and ("content_language" in layer or "tts_language" in layer)
            ):
                profile = settings._voice_profile()
                if profile != current_voice_profile:
                    try:
                        require_voice_match(profile, settings.voice)
                    except ValueError:
                        settings.voice = ""
        settings.ui_language = normalize_language(settings.ui_language)
        if settings.cut_completion not in CUT_COMPLETIONS:
            raise ValueError("cut_completion must be auto, blade_clear, or piece_separated")
        settings.style_preset = normalize_style_preset(settings.style_preset)
        settings.tts_engine = str(settings.tts_engine or "kokoro").strip().lower()
        settings.subtitle_preset = normalize_subtitle_preset(settings.subtitle_preset)
        settings.subtitle_render = normalize_subtitle_render(settings.subtitle_render)
        settings.tts_language = normalize_tag(settings.tts_language) or str(
            settings.tts_language or ""
        ).strip()
        settings.bgm_root_resolved = Path(settings.bgm_dir).expanduser()
        return settings

    @staticmethod
    def environment_values() -> dict[str, Any]:
        """Return the settings currently overridden by environment variables."""
        mapping = {
            "REACHREEL_LANG": "ui_language",
            "REACHREEL_CONTENT_LANGUAGE": "content_language",
            "REACHREEL_STYLE_PRESET": "style_preset",
            "REACHREEL_OLLAMA_URL": "ollama_url",
            "REACHREEL_VLM_MODEL": "vlm_model",
            "REACHREEL_LLM_MODEL": "llm_model",
            "REACHREEL_VOICE": "voice",
            "REACHREEL_BGM_DIR": "bgm_dir",
            "REACHREEL_WHISPER_MODEL": "whisper_model",
            "REACHREEL_TTS_ENGINE": "tts_engine",
            "REACHREEL_QWEN3_MODEL": "qwen3_model",
            "REACHREEL_CACHE_DIR": "cache_dir",
        }
        values: dict[str, Any] = {
            attr: value for env_name, attr in mapping.items() if (value := os.environ.get(env_name))
        }
        cache_flag = os.environ.get("REACHREEL_CACHE")
        if cache_flag and cache_flag.strip().lower() in {"0", "false", "no", "off"}:
            values["cache_enabled"] = False
        return values

    def resolved_bgm_dir(self) -> Path:
        return Path(self.bgm_dir).expanduser()

    def qa_values(self) -> dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)
                if item.name.startswith("qa_")}

    def content_profile(self) -> LanguageProfile:
        return profile_for(self.content_language) or PROFILES["zh-CN"]

    def _voice_profile(self) -> LanguageProfile:
        if self.tts_language:
            profile = profile_for(self.tts_language)
            if profile is not None:
                return profile
        return self.content_profile()

    def resolved_speech_chars_per_second(self) -> float:
        if self.speech_chars_per_second > 0:
            return float(self.speech_chars_per_second)
        return self.content_profile().speech_chars_per_second

    def resolved_style_preset(self) -> str:
        return normalize_style_preset(self.style_preset)

    def resolved_style(self) -> str:
        explicit = (self.style or "").strip()
        if explicit:
            return explicit
        preset = self.resolved_style_preset()
        key = f"styles.{preset}"
        value = prompt_text(self.content_language, key)
        if value != key and value.strip():
            return value.strip()
        return load_prompt(self.content_language, "style").strip()

    def resolved_style_guidance(self) -> str:
        if (self.style or "").strip():
            key = "style_guidance.custom"
        else:
            key = f"style_guidance.{self.resolved_style_preset()}"
        value = prompt_text(self.content_language, key)
        return "" if value == key else value.strip()

    def resolved_qwen3_model(self) -> str:
        explicit = (self.qwen3_model or "").strip()
        if explicit:
            return explicit
        if (self.tts_ref_audio or "").strip():
            return DEFAULT_QWEN3_BASE_MODEL
        return DEFAULT_QWEN3_CUSTOM_VOICE_MODEL

    def resolved_voice(self) -> str:
        explicit = (self.voice or "").strip()
        if explicit:
            return explicit
        profile = self._voice_profile()
        if self.tts_engine == "qwen3":
            if (self.tts_ref_audio or "").strip():
                return ""
            return profile.default_qwen3_voice or PROFILES["zh-CN"].default_qwen3_voice
        return profile.default_voice or PROFILES["zh-CN"].default_voice

    def resolved_say_voice(self) -> str:
        explicit = (self.say_voice or "").strip()
        if explicit:
            return explicit
        return self._voice_profile().default_say_voice or PROFILES["zh-CN"].default_say_voice

    def resolved_subtitle_max_chars(self) -> int:
        if self.subtitle_max_chars > 0:
            return int(self.subtitle_max_chars)
        return self.content_profile().subtitle_max_chars

    def resolved_subtitle_font(self) -> str:
        explicit = (self.subtitle_font or "").strip()
        if explicit:
            return explicit
        return self.content_profile().font_hint

    def resolved_asr_language(self) -> str:
        return resolve_asr_language(self.asr_language, self.content_language)


STYLE_PRESETS = ("oral", "casual", "literary", "documentary", "commentary")


def normalize_style_preset(value: str | None) -> str:
    """Normalize a narration style preset; unknown or empty values mean ``oral``."""
    preset = str(value or "").strip().lower()
    aliases = {
        "spoken": "oral",
        "colloquial": "oral",
        "vlog": "oral",
        "conversational": "oral",
        "written": "literary",
        "prose": "literary",
        "poetic": "literary",
        "doc": "documentary",
    }
    preset = aliases.get(preset, preset)
    return preset if preset in STYLE_PRESETS else "oral"


SUBTITLE_PRESETS = ("", "douyin", "reels", "shorts", "landscape")


def normalize_subtitle_preset(value: str | None) -> str:
    """Normalize a platform preset name; unknown values fall back to manual margins."""
    preset = str(value or "").strip().lower()
    return preset if preset in SUBTITLE_PRESETS else ""


SUBTITLE_RENDER_MODES = ("outline", "box", "none")


def normalize_subtitle_render(value: str | None, *, strict: bool = False) -> str:
    """Normalize subtitle render aliases to the modes used by the renderer."""
    mode = str(value or "").strip().lower()
    if mode in {"stroke", "border", "outlined"}:
        mode = "outline"
    if mode in {"background", "block", "opaque_box"}:
        mode = "box"
    if mode in {"plain", "bare", "no_outline", "no-outline"}:
        mode = "none"
    if mode in SUBTITLE_RENDER_MODES:
        return mode
    if strict:
        raise ValueError(f"Unsupported subtitle_render: {mode!r}")
    return "outline"


def public_ollama_url(value: object) -> str | None:
    """Return a usable HTTP(S) endpoint without URL credentials or parameters."""
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.port == 0:
            return None
    except ValueError:
        return None
    authority = url.netloc.rsplit("@", 1)[-1]
    return urlunsplit((url.scheme, authority, url.path, "", ""))


def settings_to_dict(settings: Settings) -> dict[str, Any]:
    """JSON-serializable snapshot used by manifest.json and stage commands."""
    data = asdict(settings)
    data.pop("bgm_root_resolved", None)
    data.pop("workspace_configured", None)
    endpoint = public_ollama_url(settings.ollama_url)
    if endpoint is None:
        data.pop("ollama_url")
    else:
        data["ollama_url"] = endpoint
    data["bgm_dir"] = str(settings.bgm_dir)
    data["bgm_file"] = str(settings.bgm_file)
    data["workspace"] = str(settings.workspace)
    return data
