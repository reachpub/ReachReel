"""Configuration for the local video narration pipeline."""
from __future__ import annotations

import json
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
    resolve_subtitle_language,
)
from ..prompts import load_prompt
from ..prompts import normalize_language as normalize_content_language
from ..prompts import text as prompt_text
from .paths import data_root as default_data_root

# Path settings whose relative values are anchored on the data root.
_BGM_PATH_SETTINGS = ("bgm_dir", "bgm_file")
_PATH_SETTINGS = ("workspace", *_BGM_PATH_SETTINGS, "tts_ref_audio")

DEFAULT_QWEN3_CUSTOM_VOICE_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit"
DEFAULT_QWEN3_BASE_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
DEFAULT_QWEN3_VOICE_DESIGN_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-6bit"
DEFAULT_INDEXTTS_MODEL = "mlx-community/IndexTTS-1.5"
CUT_COMPLETIONS = ("auto", "blade_clear", "piece_separated")
VOICE_POLISH_PRESETS = ("raw", "crisp", "crisp_magnetic", "ultra_clear")
AMBIENT_CLEAN_MODES = ("off", "auto", "on")


@dataclass
class Settings:
    # Language
    ui_language: str = "en"  # en | zh-CN
    content_language: str = "zh"  # zh | en

    # Model / service
    ollama_url: str = "http://localhost:11434"
    vision_model: str = "qwen3-vl:8b-instruct"
    llm_model: str = "qwen3:30b-instruct"
    vision_workers: int = 2
    vision_frames_per_shot: int = 3
    long_video_overview: bool = False
    vision_max_width: int = 768
    # Mean absolute difference (0-255) between 16x16 grayscale thumbnails below
    # which a frame counts as a duplicate of the previous kept one. 0 disables it.
    vision_frame_dedup: float = 4.0
    cut_completion: str = "auto"
    llm_temperature: float = 0.6

    # Scene detection
    shot_sensitivity: float = 0.32
    min_scene_seconds: float = 1.2
    max_scene_seconds: float = 8.0
    max_scenes: int = 160

    # Script
    style_preset: str = "oral"  # oral | casual | literary | documentary | commentary | citywalk | travel_vlog | street_doc
    style: str = ""  # custom style override; empty = resolved from style_preset
    speech_tone: str = ""  # "" (from style preset) | casual | balanced | formal
    script_oral_polish: bool = True
    brief: str = ""
    speech_chars_per_second: float = 0.0  # 0 = language default (3.9 zh, 14.5 en)
    narration_density: float = 0.62
    min_gap_seconds: float = 0.28
    start_offset: float = 0.7
    tail_padding: float = 0.8
    max_speedup: float = 1.32

    # TTS
    tts_engine: str = "kokoro"  # kokoro | qwen3 | indextts | say
    # BCP 47 tag for the voiceover language; empty follows content_language.
    # Engine codes (Kokoro a/b/z, Whisper zh/en) never appear here.
    tts_language: str = ""
    kokoro_model: str = "mlx-community/Kokoro-82M-4bit"
    qwen3_model: str = ""  # empty = auto (CustomVoice-6bit or Base-bf16 when tts_ref_audio is set)
    indextts_model: str = DEFAULT_INDEXTTS_MODEL
    voice_profile: str = ""  # named local voice profile under data_root/voices/<name>
    voice: str = ""  # empty = language/engine default; kokoro supports comma blending
    tts_speed: float = 1.0
    tts_instruct: str = ""  # emotion/delivery instruction (Qwen3 CustomVoice / VoiceDesign)
    tts_ref_audio: str = ""  # reference audio path for Qwen3 Base / IndexTTS voice cloning
    tts_ref_text: str = ""  # exact transcript of tts_ref_audio
    tts_temperature: float = 0.0  # 0 = model default
    tts_top_p: float = 0.0  # 0 = model default
    tts_top_k: int = 0  # 0 = model default
    tts_repetition_penalty: float = 0.0  # 0 = model default
    tts_seed: int = -1  # >= 0 fixes the RNG seed
    tts_chunk_pause_seconds: float = 0.12  # pause in seconds between split chunks within one segment
    tts_pitch: float = 0.0  # pitch shift in semitones
    tts_volume: float = 1.0  # pre-mix narration gain multiplier
    voice_polish: str = "raw"  # raw | crisp | crisp_magnetic | ultra_clear
    say_voice: str = ""  # empty = language default (Tingting, Samantha, Daniel)

    # ASR / subtitles
    subtitle_model: str = "mlx-community/whisper-large-v3-turbo"
    # Whisper hint; empty follows the primary subtag of content_language.
    subtitle_language: str = ""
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
    ambient_clean: str = "off"  # off | auto | on
    loudness: float = -14.0
    peak_ceiling: float = -1.5
    accurate_loudness: bool = True
    bgm_fade_seconds: float = 2.0

    # Render
    output_height: int = 0  # 0 = keep source height
    output_fps: float = 0.0  # 0 = keep source fps
    # Video quality level: high | balanced | small. Higher levels keep more detail.
    quality: str = "high"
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

    # Paths. Relative values resolve against data_root, so the code checkout
    # never holds settings, background music, work directories or renders.
    # Empty data_root = ~/reach-workspace/reachreel, a normal folder the user
    # can browse; settings themselves live in the platform config directory.
    data_root: str = ""
    workspace: str = "output"
    workspace_configured: bool = field(default=False, init=False, repr=False)
    bgm_root_resolved: Path | None = field(default=None, repr=False)
    bgm_selection_overridden: bool = field(default=False, init=False, repr=False)

    @classmethod
    def load(
        cls,
        path: Path | None = None,
        overrides: dict[str, Any] | None = None,
        *,
        inherited: dict[str, Any] | None = None,
    ) -> Settings:
        """Load defaults, saved job settings, explicit config, environment, and CLI in order."""
        return cls.from_config_values(cls.config_values(path), overrides, inherited=inherited)

    @classmethod
    def config_values(cls, path: Path | None) -> dict[str, Any]:
        """Resolve table aliases once for both precedence and explicit field ownership."""
        data: dict[str, Any] = {}
        if path and path.exists():
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        valid = {f.name for f in fields(cls) if f.init}
        configured: dict[str, Any] = {}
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
                    attr = _TTS_TABLE_ALIASES.get(sub_key, sub_key)
                    if attr in valid and sub_value is not None:
                        configured[attr] = sub_value
            elif key in valid and value is not None:
                configured[key] = value
        return configured

    @classmethod
    def from_config_values(
        cls, configured: dict[str, Any], overrides: dict[str, Any] | None = None,
        *, inherited: dict[str, Any] | None = None,
    ) -> Settings:
        """Apply a parsed configuration without reopening the file."""
        settings = cls()
        valid = {f.name for f in fields(cls) if f.init}
        settings.workspace_configured = "workspace" in configured
        for key, value in (inherited or {}).items():
            if key == "ollama_url":
                value = public_ollama_url(value)
            if key not in valid or value is None:
                continue
            # Saved music and reference-voice paths are production inputs. Older
            # relative values lack the original working directory, so only inherit
            # absolute paths.
            if key not in _PATH_SETTINGS or (
                key in (*_BGM_PATH_SETTINGS, "tts_ref_audio") and Path(str(value)).is_absolute()
            ):
                setattr(settings, key, value)
        settings.content_language = normalize_content_language(settings.content_language)
        cli = {
            key: value for key, value in (overrides or {}).items()
            if key in valid and value is not None
        }
        env_values = cls.environment_values()
        for layer in (configured, env_values, cli):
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
            if (
                "style_preset" in layer
                and "speech_tone" not in layer
                and normalize_style_preset(layer["style_preset"])
                != normalize_style_preset(settings.style_preset)
            ):
                settings.speech_tone = ""
            if layer.keys() & _BGM_PATH_SETTINGS:
                settings.bgm_selection_overridden = True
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
        settings.speech_tone = normalize_speech_tone(settings.speech_tone)
        # Apply coordinated outdoor/travel style bundle defaults for fields not explicitly set.
        # On continuation, switching style_preset explicitly allows the new preset's bundle
        # defaults to replace inherited snapshot values; resuming the same preset preserves them.
        explicit_keys: set[str] = set()
        for layer in (configured, env_values, cli):
            explicit_keys.update(layer.keys())
        inherited_preset = (
            normalize_style_preset(inherited.get("style_preset"))
            if inherited
            else None
        )
        style_preset_changed = (
            "style_preset" in explicit_keys
            and inherited_preset is not None
            and settings.style_preset != inherited_preset
        )
        bundle = STYLE_BUNDLE_DEFAULTS.get(settings.style_preset)
        if bundle:
            for bundle_key, bundle_val in bundle.items():
                if bundle_key in explicit_keys:
                    continue
                if inherited and bundle_key in inherited and not style_preset_changed:
                    continue
                setattr(settings, bundle_key, bundle_val)
        settings.quality = normalize_quality(settings.quality)
        settings.tts_engine = str(settings.tts_engine or "kokoro").strip().lower()
        settings.voice_polish = normalize_voice_polish(settings.voice_polish)
        settings.ambient_clean = normalize_ambient_clean(settings.ambient_clean)
        settings.subtitle_preset = normalize_subtitle_preset(settings.subtitle_preset)
        settings.subtitle_render = normalize_subtitle_render(settings.subtitle_render)
        settings.tts_language = normalize_tag(settings.tts_language) or str(
            settings.tts_language or ""
        ).strip()
        cls._resolve_paths(settings, configured, overrides=cli)
        settings.bgm_root_resolved = Path(settings.bgm_dir).expanduser()
        return settings

    @staticmethod
    def _resolve_paths(
        settings: Settings,
        configured: dict[str, Any],
        *,
        overrides: dict[str, Any],
    ) -> None:
        """Anchor relative paths on the data root, not on the code checkout.

        Config-file values and defaults are relative to ``data_root`` so the
        checkout stays code-only. A value a caller supplied explicitly (a CLI
        option or an environment variable) already means what that person wrote:
        relative to the current directory.
        """
        explicit_root = str(overrides.get("data_root") or configured.get("data_root") or "").strip()
        root = Path(explicit_root).expanduser() if explicit_root else default_data_root()
        root = root if root.is_absolute() else (Path.cwd() / root)
        settings.data_root = str(root)
        called_out = set(overrides) | set(Settings.environment_values())
        for key in _PATH_SETTINGS:
            value = str(getattr(settings, key) or "").strip()
            if not value or (key in called_out and key not in _BGM_PATH_SETTINGS):
                continue
            path = Path(value).expanduser()
            base = Path.cwd() if key in called_out else root
            setattr(settings, key, str(path if path.is_absolute() else base / path))

    @staticmethod
    def environment_values() -> dict[str, Any]:
        """Return the settings currently overridden by environment variables."""
        mapping = {
            "REACHREEL_LANG": "ui_language",
            "REACHREEL_CONTENT_LANGUAGE": "content_language",
            "REACHREEL_STYLE_PRESET": "style_preset",
            "REACHREEL_OLLAMA_URL": "ollama_url",
            "REACHREEL_VISION_MODEL": "vision_model",
            "REACHREEL_LLM_MODEL": "llm_model",
            "REACHREEL_VOICE": "voice",
            "REACHREEL_BGM_DIR": "bgm_dir",
            "REACHREEL_WHISPER_MODEL": "subtitle_model",
            "REACHREEL_TTS_ENGINE": "tts_engine",
            "REACHREEL_QWEN3_MODEL": "qwen3_model",
            "REACHREEL_INDEXTTS_MODEL": "indextts_model",
            "REACHREEL_VOICE_PROFILE": "voice_profile",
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

    def resolved_speech_tone(self) -> str:
        explicit = normalize_speech_tone(self.speech_tone)
        if explicit:
            return explicit
        bundle = STYLE_BUNDLE_DEFAULTS.get(self.resolved_style_preset())
        if bundle and bundle.get("speech_tone"):
            return str(bundle["speech_tone"])
        if self.resolved_style_preset() in {"literary", "documentary"}:
            return "formal"
        if self.resolved_style_preset() in {"casual", "oral", "citywalk", "travel_vlog"}:
            return "casual"
        return "balanced"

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
        parts = [] if value == key or not value.strip() else [value.strip()]
        tone = self.resolved_speech_tone()
        tone_key = f"speech_tone.{tone}"
        tone_value = prompt_text(self.content_language, tone_key)
        if tone_value != tone_key and tone_value.strip():
            parts.append(tone_value.strip())
        return "\n".join(parts)

    def resolved_qwen3_model(self) -> str:
        explicit = (self.qwen3_model or "").strip()
        if explicit:
            return explicit
        if (self.tts_ref_audio or "").strip():
            return DEFAULT_QWEN3_BASE_MODEL
        return DEFAULT_QWEN3_CUSTOM_VOICE_MODEL

    def resolved_indextts_model(self) -> str:
        explicit = (self.indextts_model or "").strip()
        return explicit or DEFAULT_INDEXTTS_MODEL

    def resolved_voice(self) -> str:
        explicit = (self.voice or "").strip()
        if explicit:
            return explicit
        profile = self._voice_profile()
        if self.tts_engine == "indextts":
            return ""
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

    def resolved_subtitle_language(self) -> str:
        return resolve_subtitle_language(self.subtitle_language, self.content_language)

    def resolved_quality(self) -> str:
        return normalize_quality(self.quality)

    def resolved_crf(self) -> int:
        """Encoder constant rate factor for the selected quality level."""
        return QUALITY_PRESETS[self.resolved_quality()]


STYLE_PRESETS = (
    "oral",
    "casual",
    "literary",
    "documentary",
    "commentary",
    "citywalk",
    "travel_vlog",
    "street_doc",
)

SPEECH_TONES = ("casual", "balanced", "formal")

# Coordinated defaults for outdoor street and travel style presets.
STYLE_BUNDLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "citywalk": {
        "speech_tone": "casual",
        "narration_density": 0.50,
        "voice_polish": "crisp",
        "ambient_clean": "auto",
    },
    "travel_vlog": {
        "speech_tone": "casual",
        "narration_density": 0.68,
        "voice_polish": "crisp",
        "ambient_clean": "on",
    },
    "street_doc": {
        "speech_tone": "balanced",
        "narration_density": 0.55,
        "voice_polish": "crisp_magnetic",
        "ambient_clean": "auto",
    },
}

# x264 constant rate factor per quality level: a lower value keeps more detail.
QUALITY_PRESETS = {"high": 18, "balanced": 23, "small": 28}


def normalize_quality(value: str | None, *, strict: bool = False) -> str:
    """Normalize a video quality level; unknown values default to ``high`` unless strict."""
    level = str(value or "").strip().lower()
    aliases = {
        "best": "high", "hd": "high", "original": "high",
        "medium": "balanced", "normal": "balanced", "web": "balanced",
        "low": "small", "compact": "small", "tiny": "small",
    }
    level = aliases.get(level, level)
    if strict and level not in QUALITY_PRESETS:
        raise ValueError("Unknown video quality")
    return level if level in QUALITY_PRESETS else "high"


def normalize_speech_tone(value: str | None) -> str:
    """Normalize speech register override; empty means inherit from style preset."""
    tone = str(value or "").strip().lower()
    aliases = {
        "spoken": "casual",
        "colloquial": "casual",
        "chat": "casual",
        "natural": "balanced",
        "default": "balanced",
        "written": "formal",
        "literary": "formal",
    }
    tone = aliases.get(tone, tone)
    return tone if tone in SPEECH_TONES else ""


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
        "city-walk": "citywalk",
        "city_walk": "citywalk",
        "travel-vlog": "travel_vlog",
        "street-doc": "street_doc",
        "street": "street_doc",
    }
    preset = aliases.get(preset, preset)
    return preset if preset in STYLE_PRESETS else "oral"


SUBTITLE_PRESETS = ("", "douyin", "reels", "shorts", "landscape")


def normalize_voice_polish(value: str | None) -> str:
    """Normalize a narration voice polish preset; unknown or empty values mean ``raw``."""
    preset = str(value or "").strip().lower()
    aliases = {
        "none": "raw",
        "off": "raw",
        "podcast": "crisp",
        "clear": "crisp",
        "magnetic": "crisp_magnetic",
        "warm": "crisp_magnetic",
        "outdoor": "ultra_clear",
    }
    preset = aliases.get(preset, preset)
    return preset if preset in VOICE_POLISH_PRESETS else "raw"


def normalize_ambient_clean(value: str | None) -> str:
    """Normalize outdoor ambient audio cleanup mode; unknown values mean ``off``."""
    mode = str(value or "").strip().lower()
    aliases = {"true": "on", "yes": "on", "1": "on", "false": "off", "no": "off", "0": "off"}
    mode = aliases.get(mode, mode)
    return mode if mode in AMBIENT_CLEAN_MODES else "off"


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
    data.pop("bgm_selection_overridden", None)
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


# ---------------------------------------------------------------------------
# Reading and writing the settings file from the CLI
# ---------------------------------------------------------------------------

# Keys that live in a TOML table instead of the top level.
_TABLE_FIELDS = {"qa_": "qa"}

_ENUM_CHOICES: dict[str, tuple[str, ...]] = {}


def _enum_choices() -> dict[str, tuple[str, ...]]:
    if not _ENUM_CHOICES:
        _ENUM_CHOICES.update({
            "ui_language": ("en", "zh-CN"),
            "content_language": ("zh", "en"),
            "tts_engine": ("kokoro", "qwen3", "indextts", "say"),
            "voice_polish": tuple(VOICE_POLISH_PRESETS),
            "ambient_clean": tuple(AMBIENT_CLEAN_MODES),
            "style_preset": tuple(STYLE_PRESETS),
            "speech_tone": tuple(SPEECH_TONES),
            "quality": tuple(QUALITY_PRESETS),
            "subtitle_preset": tuple(name for name in SUBTITLE_PRESETS if name),
            "subtitle_render": tuple(SUBTITLE_RENDER_MODES),
            "cut_completion": tuple(CUT_COMPLETIONS),
        })
    return _ENUM_CHOICES


def setting_choices(name: str) -> tuple[str, ...]:
    """Return the same choices for a settings form and the CLI parser."""
    return _enum_choices().get(name, ())


def settings_fields() -> dict[str, Any]:
    """Return ``{field: default}`` for the user-settable settings."""
    return {
        item.name: item.default
        for item in fields(Settings)
        if item.name not in {"workspace_configured", "bgm_root_resolved", "bgm_selection_overridden"}
    }


def resolve_config_key(name: str) -> str:
    """Accept ``freeze_min_seconds`` as well as ``qa_freeze_min_seconds``."""
    key = name.strip()
    available = settings_fields()
    if key in available:
        return key
    prefixed = f"qa_{key}"
    if prefixed in available:
        return prefixed
    raise ValueError(key)


def field_table(field_name: str) -> str:
    """The TOML table a field is written to, or ``""`` for the top level."""
    for prefix, table in _TABLE_FIELDS.items():
        if field_name.startswith(prefix):
            return table
    return ""


def field_key(field_name: str) -> str:
    """The key inside its table, e.g. ``freeze_min_seconds`` for ``qa_*``."""
    table = field_table(field_name)
    return field_name[len("qa_"):] if table else field_name


def parse_setting_value(name: str, raw: str) -> Any:
    """Convert text from the command line into a typed, validated value."""
    field_name = resolve_config_key(name)
    default = settings_fields()[field_name]
    text = raw.strip()
    choices = _enum_choices().get(field_name)
    if choices is not None:
        for option in choices:
            if option.lower() == text.lower():
                return option
        raise ValueError(", ".join(choices))
    if isinstance(default, bool):
        lowered = text.lower()
        if lowered in {"true", "yes", "on", "1"}:
            return True
        if lowered in {"false", "no", "off", "0"}:
            return False
        raise ValueError("true or false")
    if isinstance(default, int):
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError("an integer") from exc
    if isinstance(default, float):
        try:
            return float(text)
        except ValueError as exc:
            raise ValueError("a number") from exc
    if field_name == "ollama_url":
        if public_ollama_url(text) is None:
            raise ValueError("a valid http:// or https:// URL")
        return text
    return text


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def read_config_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        return tomllib.load(handle)


_TTS_TABLE_ALIASES: dict[str, str] = {
    "engine": "tts_engine",
    "language": "tts_language",
    "voice": "voice",
    "kokoro_model": "kokoro_model",
    "qwen3_model": "qwen3_model",
    "indextts_model": "indextts_model",
    "voice_profile": "voice_profile",
    "voice_polish": "voice_polish",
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


def _tts_alias_keys(field_name: str) -> tuple[str, ...]:
    """Return all ``[tts]`` table keys that map to ``field_name``."""
    keys = [alias for alias, target in _TTS_TABLE_ALIASES.items() if target == field_name]
    if field_name not in keys and field_name in _TTS_TABLE_ALIASES.values():
        keys.append(field_name)
    return tuple(keys)


def _is_table_header(line: str, table: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("["):
        return False
    code = stripped.split("#", 1)[0].strip()
    return code == f"[{table}]"


def _is_any_table_header(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped.startswith("["):
        return False
    code = stripped.split("#", 1)[0].strip()
    return code.startswith("[") and code.endswith("]")


def _line_key(line: str) -> str:
    stripped = line.lstrip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return ""
    return stripped.split("=", 1)[0].strip()


def _drop_empty_table(lines: list[str], table: str) -> None:
    start, end = _section_span(lines, table)
    if start >= 0 and not any(_line_key(line) for line in lines[start + 1:end]):
        del lines[start:end]
        while lines and not lines[-1].strip():
            lines.pop()


def _remove_tts_aliases(lines: list[str], field_name: str) -> bool:
    alias_keys = set(_tts_alias_keys(field_name))
    if not alias_keys:
        return False
    start, end = _section_span(lines, "tts")
    if start < 0:
        return False
    removed = False
    for index in range(end - 1, start, -1):
        if _line_key(lines[index]) in alias_keys:
            del lines[index]
            removed = True
    if removed:
        _drop_empty_table(lines, "tts")
    return removed


def _atomic_write_toml(path: Path, lines: list[str]) -> None:
    from .util import atomic_write_text

    rendered = "\n".join(lines).rstrip("\n") + "\n" if lines else ""
    if rendered:
        tomllib.loads(rendered)
    atomic_write_text(path, rendered)


def _section_span(lines: list[str], table: str) -> tuple[int, int]:
    """Return the ``[start, end)`` line span of a table's body."""
    for index, line in enumerate(lines):
        if _is_table_header(line, table):
            end = len(lines)
            for offset in range(index + 1, len(lines)):
                if _is_any_table_header(lines[offset]):
                    end = offset
                    break
            return index, end
    return -1, -1


def write_config_setting(path: Path, field_name: str, value: Any) -> None:
    """Set one key, keeping the rest of the file (including comments) intact."""
    table = field_table(field_name)
    key = field_key(field_name)
    new_line = f"{key} = {toml_value(value)}"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = text.splitlines()
    if table:
        start, end = _section_span(lines, table)
        if start < 0:
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend([f"[{table}]", new_line])
        else:
            for index in range(start + 1, end):
                if _line_key(lines[index]) == key:
                    lines[index] = new_line
                    break
            else:
                lines.insert(end, new_line)
    else:
        _remove_tts_aliases(lines, field_name)
        first_section = next(
            (index for index, line in enumerate(lines) if _is_any_table_header(line)), len(lines)
        )
        for index in range(first_section):
            if _line_key(lines[index]) == key:
                lines[index] = new_line
                break
        else:
            lines.insert(first_section, new_line)
    _atomic_write_toml(path, lines)


def remove_config_setting(path: Path, field_name: str) -> bool:
    """Drop one key from the file; returns whether anything was removed."""
    if not path.is_file():
        return False
    table = field_table(field_name)
    key = field_key(field_name)
    lines = path.read_text(encoding="utf-8").splitlines()
    removed = False
    if table:
        start, end = _section_span(lines, table)
        if start >= 0:
            for index in range(end - 1, start, -1):
                if _line_key(lines[index]) == key:
                    del lines[index]
                    removed = True
            if removed:
                _drop_empty_table(lines, table)
    else:
        removed = _remove_tts_aliases(lines, field_name)
        first_section = next(
            (index for index, line in enumerate(lines) if _is_any_table_header(line)), len(lines)
        )
        for index in range(first_section - 1, -1, -1):
            if _line_key(lines[index]) == key:
                del lines[index]
                removed = True
    if removed:
        _atomic_write_toml(path, lines)
    return removed


def starter_config(
    *,
    data_root: str = "",
    ui_language: str = "en",
    content_language: str = "zh",
    vision_model: str = "qwen3-vl:8b-instruct",
    llm_model: str = "qwen3:30b-instruct",
    vision_workers: int = 2,
) -> str:
    """A commented settings file with the values the installer would choose."""
    root = data_root or ""
    return f"""# ReachReel settings. Edit with `reachreel config set KEY VALUE` or by hand.
#
# data_root holds background music (inputs/bgm) and jobs/renders (output).
# Empty = ~/reach-workspace/reachreel (a normal folder you can browse).
data_root = {toml_value(root)}

ui_language = {toml_value(ui_language)}
content_language = {toml_value(content_language)}

vision_model = {toml_value(vision_model)}
llm_model = {toml_value(llm_model)}
vision_workers = {toml_value(vision_workers)}

bgm_dir = "inputs/bgm"
workspace = "output"
"""
