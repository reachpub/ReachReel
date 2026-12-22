"""Local voice profile management for cloning, designed hosts, and built-in presets."""
from __future__ import annotations

import json
import logging
import re
import shutil
import wave
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..core.config import (
    DEFAULT_INDEXTTS_MODEL,
    DEFAULT_QWEN3_BASE_MODEL,
    DEFAULT_QWEN3_VOICE_DESIGN_MODEL,
    Settings,
    normalize_voice_polish,
)
from ..core.paths import data_root as default_data_root
from ..core.util import atomic_write_json, ffmpeg_bin, run
from ..media.audio import reference_master_filter

LOG = logging.getLogger("reachreel.pipeline.voice_profiles")

PROFILE_FILE = "profile.json"
REFERENCE_FILE = "reference.wav"
SUPPORTED_ENGINES = ("indextts", "qwen3", "kokoro", "say")
_PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


def validate_profile_name(name: str) -> str:
    """Validate and normalize a safe local voice profile identifier."""
    normalized = (name or "").strip().lower()
    if not _PROFILE_NAME_RE.match(normalized):
        raise ValueError(
            f"Invalid voice profile name {name!r}: use 1-48 lowercase letters, digits, '-' or '_'."
        )
    return normalized


def voices_root(data_root: str | Path | None = None) -> Path:
    """Return the local directory that stores named voice profiles."""
    if data_root:
        return Path(data_root).expanduser().resolve() / "voices"
    return default_data_root().resolve() / "voices"


def profile_dir(name: str, data_root: str | Path | None = None) -> Path:
    """Return the directory for one validated voice profile inside ``voices_root``."""
    safe_name = validate_profile_name(name)
    root = voices_root(data_root)
    candidate = (root / safe_name).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"Voice profile path escapes voices root: {name!r}")
    return candidate


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as fh:
        frames = fh.getnframes()
        rate = fh.getframerate()
        return round(frames / float(rate), 3) if rate > 0 else 0.0


def master_reference_audio(
    src: Path,
    dst: Path,
    *,
    trim_silence: bool = True,
    max_seconds: float = 18.0,
) -> float:
    """Trim outer silence and master a reference recording to 24 kHz mono PCM16 WAV."""
    source = src.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Reference audio not found: {source}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    filters: list[str] = []
    if trim_silence:
        # Remove leading silence, reverse to trim trailing silence, then reverse back.
        filters.append(
            "silenceremove=start_periods=1:start_duration=0.08:start_threshold=-38dB,"
            "areverse,"
            "silenceremove=start_periods=1:start_duration=0.08:start_threshold=-38dB,"
            "areverse"
        )
    filters.append(reference_master_filter())
    with TemporaryDirectory(prefix=".voice-master-", dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        cmd = [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-vn",
            "-af",
            ",".join(filters),
            "-t",
            f"{max(3.0, float(max_seconds)):.2f}",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-c:a",
            "pcm_s16le",
            str(staged),
        ]
        run(cmd, timeout=180)
        duration = _wav_duration(staged)
        if duration < 1.0:
            raise ValueError(f"Mastered reference audio is too short ({duration:.2f}s): {source}")
        staged.replace(dst)
    return duration


def transcribe_reference_audio(wav_path: Path, *, language: str = "zh") -> str:
    """Transcribe a short reference clip with local mlx-whisper."""
    import mlx_whisper

    lang = (language or "zh").strip().lower().split("-", 1)[0]
    result = mlx_whisper.transcribe(
        str(wav_path),
        path_or_hf_repo="mlx-community/whisper-large-v3-turbo",
        language=lang,
    )
    return str(result.get("text") or "").strip()


def list_profiles(data_root: str | Path | None = None) -> list[dict[str, Any]]:
    """List all valid local voice profiles under ``data_root/voices``."""
    root = voices_root(data_root)
    if not root.is_dir():
        return []
    profiles: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        meta_path = entry / PROFILE_FILE
        if not meta_path.is_file():
            continue
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            LOG.warning("Skipping unreadable voice profile %s: %s", entry.name, exc)
            continue
        if isinstance(data, dict):
            data.setdefault("name", entry.name)
            profiles.append(data)
    return profiles


def load_profile(name: str, data_root: str | Path | None = None) -> dict[str, Any]:
    """Load one named voice profile and attach its resolved reference audio path."""
    directory = profile_dir(name, data_root)
    meta_path = directory / PROFILE_FILE
    if not meta_path.is_file():
        raise FileNotFoundError(f"Voice profile not found: {name}")
    data = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Voice profile metadata is invalid: {meta_path}")
    data["name"] = data.get("name") or directory.name
    ref_file = str(data.get("ref_audio") or "").strip()
    if ref_file:
        ref_path = (directory / ref_file).resolve()
        if not ref_path.is_relative_to(directory):
            raise ValueError(f"Voice profile ref_audio escapes profile directory: {ref_file!r}")
        data["ref_audio_path"] = str(ref_path)
    return data


def delete_profile(name: str, data_root: str | Path | None = None) -> bool:
    """Delete a named voice profile directory. Returns False if it did not exist."""
    directory = profile_dir(name, data_root)
    if not directory.exists():
        return False
    shutil.rmtree(directory)
    return True


def create_profile_from_audio(
    name: str,
    audio_path: str | Path,
    *,
    data_root: str | Path | None = None,
    engine: str = "indextts",
    model: str = "",
    ref_text: str = "",
    transcribe: bool = False,
    content_language: str = "zh",
    voice_polish: str = "crisp",
    speed: float = 1.0,
    pitch: float = 0.0,
    temperature: float = 0.62,
    top_k: int = 25,
    trim_silence: bool = True,
    master: bool = True,
    notes: str = "",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create a reusable local voice profile from an authorized reference recording."""
    safe_name = validate_profile_name(name)
    eng = (engine or "indextts").strip().lower()
    if eng not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported engine for voice profile: {eng!r}")
    directory = profile_dir(safe_name, data_root)
    if directory.exists() and not overwrite:
        raise FileExistsError(f"Voice profile already exists: {safe_name} (pass overwrite=True to replace)")
    source = Path(audio_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Reference audio not found: {source}")

    directory.mkdir(parents=True, exist_ok=True)
    ref_dst = directory / REFERENCE_FILE
    if master:
        duration = master_reference_audio(source, ref_dst, trim_silence=trim_silence)
    else:
        with TemporaryDirectory(prefix=".voice-copy-", dir=directory) as tmp:
            staged = Path(tmp) / REFERENCE_FILE
            run(
                [
                    ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                    "-i", str(source), "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
                    str(staged),
                ],
                timeout=120,
            )
            duration = _wav_duration(staged)
            staged.replace(ref_dst)

    resolved_ref_text = (ref_text or "").strip()
    if not resolved_ref_text and (transcribe or eng == "qwen3"):
        try:
            resolved_ref_text = transcribe_reference_audio(ref_dst, language=content_language)
        except Exception as exc:  # noqa: BLE001 - optional ASR dependency/runtime
            LOG.warning("Could not transcribe reference audio for %s: %s", safe_name, exc)

    resolved_model = (model or "").strip()
    if not resolved_model:
        if eng == "indextts":
            resolved_model = DEFAULT_INDEXTTS_MODEL
        elif eng == "qwen3":
            resolved_model = DEFAULT_QWEN3_BASE_MODEL

    record: dict[str, Any] = {
        "schema_version": 1,
        "name": safe_name,
        "source": "audio",
        "engine": eng,
        "model": resolved_model,
        "voice": "",
        "instruct": "",
        "ref_audio": REFERENCE_FILE,
        "ref_text": resolved_ref_text,
        "duration": duration,
        "content_language": content_language,
        "voice_polish": normalize_voice_polish(voice_polish),
        "speed": float(speed),
        "pitch": float(pitch),
        "temperature": float(temperature),
        "top_k": int(top_k),
        "mastered": bool(master),
        "notes": (notes or "").strip(),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    atomic_write_json(directory / PROFILE_FILE, record)
    record["ref_audio_path"] = str(ref_dst)
    return record


def create_profile_from_design(
    name: str,
    description: str,
    *,
    data_root: str | Path | None = None,
    sample_text: str = "",
    design_model: str = DEFAULT_QWEN3_VOICE_DESIGN_MODEL,
    engine: str = "indextts",
    content_language: str = "zh",
    voice_polish: str = "crisp",
    speed: float = 1.0,
    pitch: float = 0.0,
    temperature: float = 0.65,
    top_k: int = 25,
    seed: int = 42,
    notes: str = "",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Design a studio-clean host voice from text and freeze it as a local reference clip."""
    from ..engines.tts import Qwen3TTSEngine

    safe_name = validate_profile_name(name)
    desc = (description or "").strip()
    if not desc:
        raise ValueError("Voice design description must not be empty.")
    directory = profile_dir(safe_name, data_root)
    if directory.exists() and not overwrite:
        raise FileExistsError(f"Voice profile already exists: {safe_name} (pass overwrite=True to replace)")

    text = (sample_text or "").strip()
    if not text:
        from ..prompts import text as prompt_text

        key = "voice_profile.design_sample"
        candidate = prompt_text(content_language, key)
        if candidate and candidate != key:
            text = candidate.strip()
        else:
            text = (
                "Walking slowly through a quiet street like this is honestly my favorite part of "
                "any trip. You catch the light, the sounds, and the real rhythm of the city."
            )

    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".voice-design-", dir=directory) as tmp:
        raw_wav = Path(tmp) / "designed_raw.wav"
        design_settings = Settings(
            content_language=content_language,
            tts_engine="qwen3",
            qwen3_model=(design_model or DEFAULT_QWEN3_VOICE_DESIGN_MODEL).strip(),
            tts_instruct=desc,
            tts_seed=int(seed),
        )
        synthesizer = Qwen3TTSEngine(design_settings)
        synthesizer.synthesize(text, raw_wav, instruct=desc)
        ref_dst = directory / REFERENCE_FILE
        duration = master_reference_audio(raw_wav, ref_dst, trim_silence=True)

    eng = (engine or "indextts").strip().lower()
    if eng not in {"indextts", "qwen3"}:
        eng = "indextts"
    resolved_model = DEFAULT_INDEXTTS_MODEL if eng == "indextts" else DEFAULT_QWEN3_BASE_MODEL

    record: dict[str, Any] = {
        "schema_version": 1,
        "name": safe_name,
        "source": "design",
        "engine": eng,
        "model": resolved_model,
        "design_model": (design_model or DEFAULT_QWEN3_VOICE_DESIGN_MODEL).strip(),
        "voice": "",
        "instruct": desc,
        "ref_audio": REFERENCE_FILE,
        "ref_text": text,
        "duration": duration,
        "content_language": content_language,
        "voice_polish": normalize_voice_polish(voice_polish),
        "speed": float(speed),
        "pitch": float(pitch),
        "temperature": float(temperature),
        "top_k": int(top_k),
        "mastered": True,
        "notes": (notes or "").strip(),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    atomic_write_json(directory / PROFILE_FILE, record)
    record["ref_audio_path"] = str(ref_dst)
    return record


def resolve_profile_overrides(
    name: str,
    data_root: str | Path | None = None,
) -> dict[str, Any]:
    """Translate a saved voice profile into Settings override keys."""
    data = load_profile(name, data_root)
    engine = str(data.get("engine") or "indextts").strip().lower()
    overrides: dict[str, Any] = {
        "voice_profile": str(data["name"]),
        "tts_engine": engine,
    }
    model = str(data.get("model") or "").strip()
    if model:
        if engine == "indextts":
            overrides["indextts_model"] = model
        elif engine == "qwen3":
            overrides["qwen3_model"] = model
    if data.get("voice"):
        overrides["voice"] = str(data["voice"])
    if data.get("ref_audio_path"):
        overrides["tts_ref_audio"] = str(data["ref_audio_path"])
    if data.get("ref_text"):
        overrides["tts_ref_text"] = str(data["ref_text"])
    if data.get("instruct") and engine == "qwen3" and data.get("source") != "design":
        overrides["tts_instruct"] = str(data["instruct"])
    if data.get("voice_polish"):
        overrides["voice_polish"] = normalize_voice_polish(str(data["voice_polish"]))
    if data.get("speed") is not None:
        overrides["tts_speed"] = float(data["speed"])
    if data.get("pitch") is not None:
        overrides["tts_pitch"] = float(data["pitch"])
    if data.get("temperature") is not None:
        overrides["tts_temperature"] = float(data["temperature"])
    if data.get("top_k") is not None:
        overrides["tts_top_k"] = int(data["top_k"])
    return overrides
