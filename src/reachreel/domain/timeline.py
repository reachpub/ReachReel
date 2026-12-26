"""Place narration segments on the video timeline and build the narration track."""
from __future__ import annotations

import logging
import wave
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.config import Settings
from ..core.util import atomic_write_json, clamp, ffmpeg_bin, run, sha1_file
from .models import NarrationSegment, QualityFlag, Scene

LOG = logging.getLogger("reachreel.domain.timeline")


def common_timing_windows(groups: list[list[tuple[float, float]]]) -> list[tuple[float, float]]:
    """Find playback intervals shared by every group of possible occurrences."""
    if not groups:
        return []
    common = groups[0]
    for group in groups[1:]:
        common = sorted({
            (max(left, other_left), min(right, other_right))
            for left, right in common for other_left, other_right in group
            if max(left, other_left) <= min(right, other_right)
        })
        if not common:
            break
    return common


def _scene_starts(scenes: list[Scene]) -> dict[int, float]:
    return {scene.id: scene.start for scene in scenes}


def _place(
    segments: list[NarrationSegment],
    starts: dict[int, float],
    *,
    gap: float,
    start_offset: float,
    evidence_windows: Mapping[int, list[tuple[float, float]]],
    flags: list[QualityFlag] | None = None,
) -> None:
    cursor = start_offset
    prev_end: float | None = None
    for segment in segments:
        if not segment.enabled:
            segment.start = 0.0
            segment.end = 0.0
            continue
        if segment.start_override is not None:
            segment.start = round(max(0.0, float(segment.start_override)), 3)
            segment.end = round(segment.start + segment.duration, 3)
            if prev_end is not None and segment.start < prev_end - 0.01:
                LOG.warning(
                    "Locked segment %d starts at %.2fs before previous segment ends at %.2fs",
                    segment.id,
                    segment.start,
                    prev_end,
                )
                if flags is not None:
                    flags.append(
                        QualityFlag(
                            code="timeline.segment_overlap",
                            params={
                                "id": segment.id,
                                "start": segment.start,
                                "previous_end": prev_end,
                            },
                            severity="warning",
                        )
                    )
            prev_end = max(prev_end or 0.0, segment.end)
            cursor = max(cursor, segment.end + gap)
            continue
        windows = evidence_windows.get(segment.id)
        if windows:
            anchor = next((left for left, right in windows if cursor <= right), windows[-1][0])
        else:
            anchor = min((starts.get(sid, start_offset) for sid in segment.scene_ids), default=start_offset)
        segment.start = round(max(anchor, cursor), 3)
        segment.end = round(segment.start + segment.duration, 3)
        prev_end = max(prev_end or 0.0, segment.end)
        cursor = segment.end + gap


def _apply_atempo(segment: NarrationSegment, factor: float) -> None:
    if factor <= 1.001 or not segment.audio_path:
        return
    src = Path(segment.audio_path)
    dst = src.with_name(f"{src.stem}_fit{factor:.5f}_{sha1_file(src)[:16]}.wav")
    if not dst.exists():
        with TemporaryDirectory(dir=dst.parent, prefix=".atempo-") as directory:
            output = Path(directory) / dst.name
            run(
                [
                    ffmpeg_bin(),
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(src),
                    "-filter:a",
                    f"atempo={factor:.5f}",
                    "-ar",
                    "48000",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(output),
                ],
                timeout=120,
            )
            output.replace(dst)
    segment.audio_path = str(dst)
    segment.duration = _wav_duration(dst)
    segment.tts_speed = round(segment.tts_speed * factor, 4)


def place_segments(
    segments: list[NarrationSegment],
    scenes: list[Scene],
    video_duration: float,
    settings: Settings,
    *,
    estimate_only: bool = False,
    flags: list[QualityFlag] | None = None,
    evidence_windows: Mapping[int, list[tuple[float, float]]] | None = None,
) -> list[NarrationSegment]:
    if not segments:
        return []
    active = [segment for segment in segments if segment.enabled]
    if not active:
        for segment in segments:
            segment.start = 0.0
            segment.end = 0.0
        return segments
    starts = _scene_starts(scenes)
    ends = {scene.id: scene.end for scene in scenes}
    windows = evidence_windows or {}
    _place(
        segments,
        starts,
        gap=settings.min_gap_seconds,
        start_offset=settings.start_offset,
        evidence_windows=windows,
        flags=None,
    )
    # Prevent a single long segment from spilling past its scene and pushing the next segment late.
    applied_factors: dict[int, float] = {segment.id: 1.0 for segment in active}
    tightened = False
    for idx, segment in enumerate(active[:-1]):
        if segment.start_override is not None or segment.audio_override or not segment.scene_ids:
            continue
        scene_end = max((ends.get(sid, 0.0) for sid in segment.scene_ids), default=0.0)
        next_seg = active[idx + 1]
        if next_seg.start_override is not None or not next_seg.scene_ids:
            continue
        next_anchor = min((starts.get(sid, 0.0) for sid in next_seg.scene_ids), default=0.0)
        if scene_end <= segment.start + 0.5 or next_anchor <= segment.start + 0.5:
            continue
        if segment.end > scene_end + 0.35 and segment.end + settings.min_gap_seconds > next_anchor:
            target_dur = max(1.0, min(scene_end, next_anchor - settings.min_gap_seconds) - segment.start)
            seg_factor = clamp(segment.duration / target_dur, 1.0, min(settings.max_speedup, 1.25))
            if seg_factor > 1.02:
                if estimate_only:
                    segment.duration = round(segment.duration / seg_factor, 3)
                else:
                    LOG.info(
                        "Segment %d exceeds its scene window by %.2fs; applying %.2fx fit to stay synced",
                        segment.id,
                        segment.end - scene_end,
                        seg_factor,
                    )
                    _apply_atempo(segment, seg_factor)
                applied_factors[segment.id] = seg_factor
                tightened = True
    if tightened:
        _place(
            segments,
            starts,
            gap=settings.min_gap_seconds,
            start_offset=settings.start_offset,
            evidence_windows=windows,
            flags=None,
        )
    available = max(1.0, video_duration - settings.tail_padding - settings.start_offset)
    max_end = max(segment.end for segment in active)
    needed = max_end - settings.start_offset
    factor = max(1.0, needed / available)
    scalable = [
        segment
        for segment in active
        if segment.start_override is None and not segment.audio_override
    ]
    if factor > 1.02 and scalable:
        factor = clamp(factor, 1.0, settings.max_speedup)
        if estimate_only:
            for segment in scalable:
                headroom = max(1.0, settings.max_speedup / applied_factors.get(segment.id, 1.0))
                seg_extra = min(factor, headroom)
                if seg_extra > 1.02:
                    segment.duration = round(segment.duration / seg_extra, 3)
                    applied_factors[segment.id] = applied_factors.get(segment.id, 1.0) * seg_extra
        else:
            LOG.info(
                "Narration exceeds the target by %.0f%%; applying %.2fx speed-up to fit the video",
                (factor - 1) * 100,
                factor,
            )
            for segment in scalable:
                headroom = max(1.0, settings.max_speedup / applied_factors.get(segment.id, 1.0))
                seg_extra = min(factor, headroom)
                if seg_extra > 1.02:
                    _apply_atempo(segment, seg_extra)
                    applied_factors[segment.id] = applied_factors.get(segment.id, 1.0) * seg_extra
        _place(
            segments,
            starts,
            gap=settings.min_gap_seconds,
            start_offset=settings.start_offset,
            evidence_windows=windows,
            flags=flags,
        )
    elif flags is not None:
        # Collect overlap warnings on the final placement pass.
        _place(
            segments,
            starts,
            gap=settings.min_gap_seconds,
            start_offset=settings.start_offset,
            evidence_windows=windows,
            flags=flags,
        )
    if not estimate_only:
        final_end = max(segment.end for segment in active)
        if final_end > video_duration:
            LOG.warning(
                "Narration ends at %.1fs, %.1fs after the video; shorten the script or raise --max-speedup",
                final_end,
                final_end - video_duration,
            )
        for segment in active:
            LOG.info(
                "  segment %d: %5.1f-%5.1fs  %s",
                segment.id,
                segment.start,
                segment.end,
                segment.text[:34],
            )
    return segments


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as fh:
        return fh.getnframes() / float(fh.getframerate())


def _read_wav(path: Path) -> tuple[list[int], int, int]:
    with wave.open(str(path), "rb") as fh:
        channels = fh.getnchannels()
        width = fh.getsampwidth()
        rate = fh.getframerate()
        frames = fh.readframes(fh.getnframes())
    if width != 2:
        raise RuntimeError(f"Only 16-bit WAV is supported: {path}")
    import array

    samples = array.array("h")
    samples.frombytes(frames)
    return samples.tolist(), channels, rate


def build_narration_track(
    segments: list[NarrationSegment],
    duration: float,
    out_wav: Path,
    *,
    sample_rate: int = 48000,
) -> None:
    import numpy as np

    total = int((duration + 0.5) * sample_rate)
    track = np.zeros(total, dtype=np.float32)
    for segment in segments:
        if not segment.enabled or not segment.audio_path:
            continue
        samples, channels, rate = _read_wav(Path(segment.audio_path))
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        if channels > 1:
            audio = audio.reshape(-1, channels).mean(axis=1)
        if rate != sample_rate:
            # Linear resample; all TTS output is already 48k, this is a safety net.
            new_len = int(len(audio) * sample_rate / rate)
            audio = np.interp(
                np.linspace(0, len(audio) - 1, new_len),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)
        if abs(segment.gain_db) > 1e-6:
            gain_linear = float(10.0 ** (clamp(segment.gain_db, -24.0, 12.0) / 20.0))
            audio = audio * gain_linear
        start = int(segment.start * sample_rate)
        if start >= total:
            continue
        audio = audio[: max(0, total - start)]
        fade = min(int(0.012 * sample_rate), len(audio) // 2)
        if fade > 1:
            audio[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            audio[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        track[start:start + len(audio)] += audio

    peak = float(np.max(np.abs(track))) if track.size else 0.0
    if peak > 0.98:
        track *= 0.98 / peak
    pcm = (np.clip(track, -1.0, 1.0) * 32767.0).astype("<i2")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(sample_rate)
        fh.writeframes(pcm.tobytes())
    LOG.info("Wrote narration track %s (%.1fs)", out_wav.name, duration)


def save_timeline(path: Path, segments: list[NarrationSegment]) -> None:
    atomic_write_json(
        path,
        {
            "segments": [segment.to_dict() for segment in segments],
            "total_chars": sum(len(segment.text) for segment in segments if segment.enabled),
        },
    )
