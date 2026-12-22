"""Lightweight source-audio profiling: loudness curve, ambient peak window, and speech cues."""
from __future__ import annotations

import array
import logging
import math
import subprocess
from pathlib import Path
from typing import Any

from ..core.util import ffmpeg_bin

LOG = logging.getLogger("reachreel.media.audio_profile")

AUDIO_PROFILE_VERSION = 1
_SAMPLE_RATE = 8000
_MIN_DYNAMIC_DB = 2.5
_MIN_PEAK_SECONDS = 3.0
_MAX_PEAK_SECONDS = 5.0


def extract_rms_curve(video: Path, *, window_seconds: float = 1.0) -> list[float]:
    """Return per-window RMS levels in dBFS using pure-stdlib decoding via FFmpeg."""
    if not video.is_file():
        return []
    cmd = [
        ffmpeg_bin(),
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(_SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.warning("Could not read source audio loudness curve for %s: %s", video, exc)
        return []
    if proc.returncode != 0 or not proc.stdout:
        return []
    raw = proc.stdout
    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return []
    samples = array.array("h")
    samples.frombytes(raw[:usable])
    chunk = max(1, round(_SAMPLE_RATE * window_seconds))
    curve: list[float] = []
    for start in range(0, len(samples), chunk):
        window = samples[start : start + chunk]
        if len(window) < chunk // 4:
            continue
        mean_sq = sum(float(v) * float(v) for v in window) / len(window)
        rms = math.sqrt(mean_sq) / 32768.0
        dbfs = 20.0 * math.log10(max(rms, 1e-5))
        curve.append(round(dbfs, 2))
    return curve


def detect_energy_trend(curve: list[float]) -> str:
    """Classify the overall source-audio energy shape across the clip."""
    if len(curve) < 4:
        return "steady"
    span = max(curve) - min(curve)
    if span < _MIN_DYNAMIC_DB:
        return "steady"
    third = max(1, len(curve) // 3)
    first = sum(curve[:third]) / third
    middle = sum(curve[third : len(curve) - third]) / max(1, len(curve) - 2 * third)
    last = sum(curve[-third:]) / third
    if last - first >= 2.0 and last >= middle - 0.5:
        return "rising"
    if first - last >= 2.0 and first >= middle - 0.5:
        return "falling"
    if middle - max(first, last) >= 1.5:
        return "peak_middle"
    return "steady"


def find_peak_window(
    curve: list[float],
    *,
    duration: float,
    window_seconds: float = 1.0,
) -> list[float] | None:
    """Find the most energetic 3-5 s sustained ambient window, excluding tiny edges."""
    if len(curve) < 6 or duration < 10.0:
        return None
    dynamic_range = max(curve) - min(curve)
    if dynamic_range < _MIN_DYNAMIC_DB:
        return None
    win_len = max(
        round(_MIN_PEAK_SECONDS / window_seconds),
        min(round(_MAX_PEAK_SECONDS / window_seconds), max(3, len(curve) // 5)),
    )
    if win_len >= len(curve) - 1:
        return None
    best_avg = -1000.0
    best_start = -1
    for start in range(1, len(curve) - win_len):
        avg = sum(curve[start : start + win_len]) / win_len
        if avg > best_avg:
            best_avg = avg
            best_start = start
    if best_start < 0:
        return None
    start_sec = round(best_start * window_seconds, 1)
    end_sec = round(min(duration - 0.5, (best_start + win_len) * window_seconds), 1)
    if end_sec - start_sec < 2.0:
        return None
    return [start_sec, end_sec]


def transcribe_source_speech(
    video: Path,
    *,
    language: str = "zh",
    max_no_speech_prob: float = 0.55,
) -> list[dict[str, Any]]:
    """Extract only confident on-camera spoken lines/reactions via local mlx-whisper."""
    try:
        import mlx_whisper
    except ImportError:
        return []
    lang = (language or "zh").strip().lower().split("-", 1)[0]
    try:
        result = mlx_whisper.transcribe(
            str(video),
            path_or_hf_repo="mlx-community/whisper-large-v3-turbo",
            language=lang,
        )
    except Exception as exc:  # noqa: BLE001 - optional best-effort source-speech hint
        LOG.debug("Source speech probe skipped for %s: %s", video, exc)
        return []
    lines: list[dict[str, Any]] = []
    for seg in result.get("segments") or []:
        no_speech = float(seg.get("no_speech_prob") or 0.0)
        avg_logprob = float(seg.get("avg_logprob") or -10.0)
        text = str(seg.get("text") or "").strip()
        if not text or len(text) < 2:
            continue
        if no_speech > max_no_speech_prob or avg_logprob < -1.1:
            continue
        lines.append(
            {
                "start": round(float(seg.get("start") or 0.0), 1),
                "end": round(float(seg.get("end") or 0.0), 1),
                "text": text,
            }
        )
    return lines[:8]


def analyze_source_audio(
    video: Path,
    *,
    duration: float,
    language: str = "zh",
    has_audio: bool = True,
    transcribe_speech: bool = True,
) -> dict[str, Any]:
    """Compute a lightweight source-audio profile for travel/street storytelling."""
    if not has_audio or duration <= 0.5:
        return {
            "has_audio": False,
            "avg_dbfs": None,
            "dynamic_range_db": 0.0,
            "energy_trend": "none",
            "peak_window": None,
            "speech_lines": [],
            "curve_1s": [],
        }
    curve = extract_rms_curve(video, window_seconds=1.0)
    if not curve:
        return {
            "has_audio": False,
            "avg_dbfs": None,
            "dynamic_range_db": 0.0,
            "energy_trend": "none",
            "peak_window": None,
            "speech_lines": [],
            "curve_1s": [],
        }
    avg_dbfs = round(sum(curve) / len(curve), 2)
    dynamic_range = round(max(curve) - min(curve), 2)
    trend = detect_energy_trend(curve)
    peak_window = find_peak_window(curve, duration=duration, window_seconds=1.0)
    # Only probe speech with Whisper when the clip isn't dead silence.
    speech_lines: list[dict[str, Any]] = []
    if transcribe_speech and avg_dbfs > -42.0 and duration <= 120.0:
        speech_lines = transcribe_source_speech(video, language=language)
    return {
        "has_audio": True,
        "avg_dbfs": avg_dbfs,
        "dynamic_range_db": dynamic_range,
        "energy_trend": trend,
        "peak_window": peak_window,
        "speech_lines": speech_lines,
        "curve_1s": curve[:120],
    }


def format_audio_context(profile: dict[str, Any] | None, language: str = "zh") -> str:
    """Format a compact prompt hint from ``analyze_source_audio()``."""
    from ..prompts import text as prompt_text

    if not profile or not profile.get("has_audio"):
        return ""
    parts: list[str] = []
    trend = str(profile.get("energy_trend") or "steady")
    trend_label = prompt_text(language, f"audio_context.trend_{trend}")
    if trend_label != f"audio_context.trend_{trend}":
        parts.append(trend_label)
    peak = profile.get("peak_window")
    if isinstance(peak, (list, tuple)) and len(peak) == 2:
        parts.append(
            prompt_text(
                language,
                "audio_context.peak_window",
                start=float(peak[0]),
                end=float(peak[1]),
            )
        )
    speech_lines = profile.get("speech_lines") or []
    if speech_lines:
        snippets = "; ".join(
            f"{item['start']:.1f}-{item['end']:.1f}s: {item['text']}"
            for item in speech_lines[:4]
        )
        parts.append(
            prompt_text(language, "audio_context.speech_lines", lines=snippets)
        )
    if not parts:
        return ""
    return prompt_text(language, "audio_context.header") + "\n".join(f"- {p}" for p in parts) + "\n"
