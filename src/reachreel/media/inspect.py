"""Lightweight footage inspection using bounded, source-timed sample windows.

Deep scene analysis operates on whole shots and has a different accuracy and
runtime budget from catalog triage.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from ..core.util import ffmpeg_bin, ffprobe_json, run
from ..domain.catalog import TechnicalMetrics
from ..domain.models import VideoInfo
from .scene_changes import sample_picture_window, stationary_spans
from .scenes import probe_video, select_representative_frames

ANALYZER_VERSION = 3
LIVE_PHOTO_MAX_SECONDS = 3.5


@dataclass
class Inspection:
    technical: TechnicalMetrics
    thumbnails: list[tuple[float, bytes]]


def probe_clip(path: Path) -> tuple[VideoInfo, str | None]:
    data = ffprobe_json(path)
    info = probe_video(path, metadata=data)
    for section in [data.get("format", {}), *data.get("streams", [])]:
        tags = {key.casefold(): value for key, value in section.get("tags", {}).items()}
        for key in ("com.apple.quicktime.creationdate", "creation_time", "date"):
            try:
                return info, datetime.fromisoformat(str(tags.get(key))).isoformat()
            except ValueError:
                continue
    return info, None


def _sample_windows(start: float, end: float) -> list[tuple[float, float]]:
    if end - start <= 5:
        return [(start, end)]
    return [(position, position + 1.5) for position in
            (start, (start + end - 1.5) / 2, end - 1.5)]


def _black_spans(
    times: list[float], black: list[bool], end: float, max_gap: float,
) -> list[tuple[float, float]]:
    spans = []
    start = None
    for index, time in enumerate(times):
        if start is not None and (not black[index] or time - times[index - 1] > max_gap):
            stop = time if time - times[index - 1] <= max_gap else times[index - 1]
            spans.append((start, stop))
            start = None
        if black[index] and start is None:
            start = time
    if start is not None:
        spans.append((start, min(end, times[-1] + max_gap / 2)))
    return [(start, stop) for start, stop in spans if stop > start]


def _shake(gray: list[np.ndarray]) -> list[float]:
    """Estimate high-frequency camera displacement, discounting smooth pans."""
    small = [
        cv2.resize(frame, (160, 120), interpolation=cv2.INTER_AREA).astype(np.float32) for frame in gray
    ]
    window = cv2.createHanningWindow((160, 120), cv2.CV_32F)
    shifts: list[tuple[float, float] | None] = []
    for left, right in pairwise(small):
        (dx, dy), confidence = cv2.phaseCorrelate(left.copy(), right.copy(), window)
        reliable = confidence > 0.35 and abs(dx) < 32 and abs(dy) < 24
        shifts.append((dx / 160, dy / 120) if reliable else None)
    return [float(np.linalg.norm(np.subtract(a, b))) for a, b in pairwise(shifts)
            if a is not None and b is not None]


def _voiced_audio(path: Path, start: float, end: float) -> bool | None:
    """Estimate speech-like activity without ASR using harmonic energy changes."""
    with TemporaryDirectory(prefix="reachreel-catalog-audio-") as temp:
        raw = Path(temp) / "audio.pcm"
        proc = run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error",
            "-ss", str(start), "-t", str(end - start), "-i", path, "-map", "0:a:0",
            "-ac", "1", "-ar", "8000", "-f", "s16le", raw,
        ], timeout=30, check=False)
        if proc.returncode or not raw.is_file():
            return None
        samples = np.fromfile(raw, dtype="<i2").astype(np.float32) / 32768
    frame = 320
    blocks = samples[:len(samples) // frame * frame].reshape(-1, frame)
    if not len(blocks):
        return None
    pitches: list[int] = []
    levels = np.sqrt(np.mean(blocks * blocks, axis=1))
    for block in blocks[levels >= 0.007]:
        centered = block - np.mean(block)
        power = np.abs(np.fft.rfft(centered * np.hanning(frame))) ** 2
        if power[8:121].sum() < 0.30 * power.sum():
            continue
        correlation = np.correlate(centered, centered, mode="full")[frame - 1:]
        lag = int(correlation[18:98].argmax()) + 18
        if correlation[lag] > 0.55 * correlation[0]:
            pitches.append(lag)
    return len(pitches) >= 4 and (np.std(pitches) > 1.2 or np.ptp(levels) > 0.02)


def inspect_clip(path: Path, info: VideoInfo, start: float, end: float) -> Inspection:
    """Summarize bounded samples and return up to three source-timed JPEGs."""
    windows = _sample_windows(start, end)
    measured_windows = []
    candidates: list[tuple[float, np.ndarray]] = []
    black_intervals: list[tuple[float, float]] = []
    static_intervals: list[tuple[float, float]] = []
    sharpness, exposure, highlights, shake = [], [], [], []
    black_count = 0
    speech: bool | None = False
    for left, right in windows:
        sample = sample_picture_window(path, left, right, width=640, sample_rate=8)
        if sample is None:
            continue
        source_times, pictures = sample
        first = bisect_left(source_times, left)
        stop = bisect_left(source_times, right, lo=first)
        times, pictures = source_times[first:stop], pictures[first:stop]
        if not times:
            continue
        measured_windows.append((left, right))
        gray = [cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY) for picture in pictures]
        black = [bool(np.mean(frame <= 26) >= 0.95) for frame in gray]
        black_count += sum(black)
        black_intervals.extend(_black_spans(times, black, right, max_gap=0.30))
        # Use a smaller measurement grid while the retained JPEGs stay full size.
        reduced = np.stack([cv2.resize(picture, (160, 120), interpolation=cv2.INTER_AREA)
                            for picture in pictures])
        spans = stationary_spans(times, reduced, left, right, max_gap=0.30)
        static_intervals.extend((first, min(right, last + 0.125)) for first, last in spans)
        shake.extend(_shake(gray))
        for frame in gray:
            height, width = frame.shape
            scale = min(1, 320 / max(height, width))
            detail = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                                interpolation=cv2.INTER_AREA)
            sharpness.append(float(cv2.Laplacian(detail, cv2.CV_32F).var()))
            exposure.append(float(np.mean(detail)) / 255)
            highlights.append(float(np.mean(detail >= 250)))
        positions = (0.2, 0.5, 0.8) if len(windows) == 1 else (0.5,)
        for fraction in positions:
            index = min(len(times) - 1, round((len(times) - 1) * fraction))
            candidates.append((times[index], pictures[index]))
        if info.has_audio and speech is not True:
            voiced = _voiced_audio(path, left, right)
            speech = True if voiced else None if voiced is None else speech
    if not candidates:
        raise RuntimeError(f"Could not decode catalog samples from {path.name}.")
    signatures = [
        cv2.resize(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), (16, 16),
                   interpolation=cv2.INTER_AREA).tobytes() for _, picture in candidates
    ]
    thumbnails = []
    for index in select_representative_frames(signatures):
        time, picture = candidates[index]
        ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(picture, cv2.COLOR_RGB2BGR),
                               [cv2.IMWRITE_JPEG_QUALITY, 82])
        if ok:
            thumbnails.append((time, jpeg.tobytes()))
    if not thumbnails:
        raise RuntimeError(f"Could not encode thumbnails for {path.name}.")
    middle = candidates[len(candidates) // 2][1]
    signature = cv2.resize(middle, (8, 8), interpolation=cv2.INTER_AREA).tobytes().hex()
    measured = sum(right - left for left, right in measured_windows)
    metrics = TechnicalMetrics(
        analyzer_version=ANALYZER_VERSION, duration=round(end - start, 6),
        width=info.width, height=info.height, coded_width=info.coded_width,
        coded_height=info.coded_height, rotation=info.rotation, fps=info.fps, has_audio=info.has_audio,
        sharpness=round(float(np.median(sharpness)), 3),
        shake=round(float(np.percentile(shake, 75)), 6) if shake else 0.0,
        exposure_mean=round(float(np.mean(exposure)), 5),
        clipped_highlight_ratio=round(float(np.mean(highlights)), 5),
        black_ratio=round(black_count / len(exposure), 5),
        static_ratio=round(min(1.0, sum(last - first for first, last in static_intervals) / measured), 5),
        speech_present=speech, visual_signature=signature, black_intervals=black_intervals,
        static_intervals=static_intervals, sample_windows=measured_windows,
    )
    return Inspection(metrics, thumbnails)
