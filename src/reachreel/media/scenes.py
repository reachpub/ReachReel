"""Media probing and scene detection."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from fractions import Fraction
from itertools import pairwise
from math import ceil, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.util import atomic_write_json, ffmpeg_bin, run
from ..domain.cuts import CutList
from ..domain.models import (
    PictureChange,
    Scene,
    VideoInfo,
    action_source_range,
    gradual_picture_range,
)
from .scene_changes import scan_picture_changes, stationary_runs

LOG = logging.getLogger("reachreel.media.scenes")


def display_dimensions(
    coded_width: int,
    coded_height: int,
    rotation: float,
) -> tuple[int, int]:
    """Swap dimensions when 90°/270° rotation metadata is present."""
    if abs(rotation) % 180 == 90:
        return coded_height, coded_width
    return coded_width, coded_height


def probe_video(path: Path, *, metadata: dict | None = None) -> VideoInfo:
    from ..core.util import ffprobe_json

    data = ffprobe_json(path) if metadata is None else metadata
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video:
        raise RuntimeError(f"No video stream in file: {path}")
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    if duration <= 0:
        raise RuntimeError(f"Cannot read video duration: {path}")
    fps_text = video.get("avg_frame_rate") or video.get("r_frame_rate") or "30/1"
    try:
        num, den = fps_text.split("/")
        fps = float(num) / float(den) if float(den) else 30.0
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    rotation = 0.0
    for side_data in video.get("side_data_list", []) or []:
        if "rotation" in side_data:
            try:
                rotation = float(side_data["rotation"])
            except (TypeError, ValueError):
                rotation = 0.0
            break
    visible_width = int(video.get("width") or 0)
    visible_height = int(video.get("height") or 0)
    width, height = display_dimensions(visible_width, visible_height, rotation)
    return VideoInfo(
        path=str(path),
        duration=duration,
        width=width,
        height=height,
        fps=round(fps, 3),
        has_audio=audio is not None,
        audio_channels=int(audio.get("channels") or 0) if audio else 0,
        audio_sample_rate=int(audio.get("sample_rate") or 0) if audio else 0,
        rotation=rotation,
        coded_width=int(video.get("coded_width") or visible_width),
        coded_height=int(video.get("coded_height") or visible_height),
    )


def detect_black_intervals(
    path: Path,
    *,
    min_seconds: float = 0.5,
    pixel_threshold: float = 0.10,
    check: bool = True,
) -> list[tuple[float, float]]:
    """Find black intervals in the source video timeline."""
    proc = run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-vf",
            f"blackdetect=d={min_seconds:.2f}:pix_th={pixel_threshold:.3f}",
            "-an",
            "-f",
            "null",
            "-",
        ],
        check=check,
        timeout=900,
    )
    intervals: list[tuple[float, float]] = []
    for match in re.finditer(
        r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)",
        proc.stderr or "",
    ):
        intervals.append((float(match.group(1)), float(match.group(2))))
    return intervals


def detect_stationary_edge(
    path: Path, start: float, end: float, *, leading: bool, tolerance: float,
) -> tuple[float, float] | None:
    """Return a stationary run containing the first or last decoded frame of a scan."""
    spans = stationary_runs(path, start, end, tolerance=tolerance, edge="start" if leading else "end")
    return spans[0] if spans else None


def detect_stationary_intervals(
    path: Path, start: float, end: float, *, tolerance: float,
) -> list[tuple[float, float]]:
    """Return measured stationary runs inside a bounded source window."""
    return stationary_runs(path, start, end, tolerance=tolerance)


def _split_long(start: float, end: float, max_len: float) -> Iterable[tuple[float, float]]:
    length = end - start
    if length <= max_len:
        yield (start, end)
        return
    count = max(1, int(length // max_len) + (1 if length % max_len else 0))
    step = length / count
    for i in range(count):
        yield (start + i * step, min(end, start + (i + 1) * step))


def _overlaps_gradual_change(change: PictureChange, start: float, end: float) -> bool:
    interval = gradual_picture_range(change)
    return interval is not None and interval[0] < end and interval[1] > start


def detect_scenes(
    path: Path,
    duration: float,
    *,
    threshold: float = 0.32,
    min_len: float = 1.2,
    max_len: float = 8.0,
    max_scenes: int = 160,
) -> list[Scene]:
    duration = round(duration, 3)
    changes = scan_picture_changes(path, threshold, duration)
    cuts = {item["time"] for item in changes if item["kind"] == "picture_change"}
    blends = sum(gradual_picture_range(change) is not None for change in changes)
    LOG.info("Detected %d abrupt changes and %d gradual transitions; suppressed %d transients",
             len(cuts), blends, len(changes) - len(cuts) - blends)
    window_cuts = {time for time in cuts if 0.2 < time < duration - 0.2}
    boundaries = [0.0, *sorted(window_cuts), duration]
    raw: list[tuple[float, float]] = []
    for start, end in ((boundaries[i], boundaries[i + 1]) for i in range(len(boundaries) - 1)):
        if end > start:
            raw.extend(_split_long(start, end, max_len))

    # Merge very short scenes into their neighbour when that does not create an over-long scene.
    merged: list[tuple[float, float]] = []
    for start, end in raw:
        if merged and (end - start) < min_len:
            prev_start, _prev_end = merged[-1]
            if end - prev_start <= max_len * 1.4:
                merged[-1] = (prev_start, end)
                continue
        merged.append((start, end))

    # Final safety: if the detector exploded, group uniformly.
    if len(merged) > max_scenes:
        group = len(merged) / max_scenes
        compact: list[tuple[float, float]] = []
        for i in range(max_scenes):
            chunk = merged[int(i * group): int((i + 1) * group)]
            if chunk:
                compact.append((chunk[0][0], chunk[-1][1]))
        merged = compact

    scenes = []
    for start, end in merged or [(0.0, duration)]:
        start, end = round(start, 3), round(end, 3)
        scenes.append(Scene(
            id=len(scenes) + 1, start=start, end=end,
            source_start_kind=("source_start" if start == 0 else "picture_change"
                               if start in window_cuts else "analysis_window"),
            source_end_kind=("source_end" if end == duration else "picture_change"
                             if end in window_cuts else "analysis_window"),
            picture_changes=[item for item in changes if start <= item["time"] < end
                             or _overlaps_gradual_change(item, start, end)],
        ))
    LOG.info("Built %d scenes", len(scenes))
    return scenes


def _grab_frame(video: Path, time_s: float, out: Path, width: int) -> float | None:
    proc = run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "info",
            "-copyts",
            "-start_at_zero",
            "-ss",
            f"{max(0.0, time_s):.6f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({width},iw)':-2,showinfo",
            "-fps_mode",
            "passthrough",
            "-q:v",
            "3",
            "-y",
            str(out),
        ],
        check=False,
        timeout=60,
    )
    if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
        timestamp = re.search(r"showinfo[^\n]+\bn:\s*0\b[^\n]+\bpts_time:([-+\d.eE]+)", proc.stderr)
        if timestamp is not None:
            return round(float(timestamp.group(1)), 3)
    return None


def select_representative_frames(
    signatures: Sequence[bytes],
    *,
    threshold: float = 4.0,
) -> list[int]:
    """Return the indices of frames that are not near-duplicates.

    Signatures are small grayscale thumbnails (see ``_frame_signature``). The
    first frame is always kept; a later frame is kept only when its mean
    absolute pixel difference from the last kept frame reaches ``threshold``.
    A static long shot therefore collapses to one frame, while a pan keeps
    several. ``threshold <= 0`` disables the filter and keeps everything.
    """
    if not signatures:
        return []
    if threshold <= 0:
        return list(range(len(signatures)))
    kept = [0]
    for index in range(1, len(signatures)):
        previous = signatures[kept[-1]]
        current = signatures[index]
        if len(previous) != len(current) or not previous:
            kept.append(index)
            continue
        difference = sum(
            abs(left - right) for left, right in zip(previous, current, strict=True)
        ) / len(previous)
        if difference >= threshold:
            kept.append(index)
    return kept


def sample_source_frames(
    video: Path, scene: Scene, timestamps: list[float], *, width: int,
) -> list[tuple[float, bytes]]:
    """Decode nearby requests in one pass and index pictures by their source PTS."""
    requests = sorted({round(max(0.0, time) * 1_000_000)
                       for time in timestamps if isfinite(time) and time < scene.end})
    samples: dict[float, bytes] = {}
    with TemporaryDirectory(prefix="reachreel-action-frames-") as directory:
        root = Path(directory)
        first = 0
        while first < len(requests):
            last = first + 1
            while (last < min(len(requests), first + 128)
                   and requests[last] - requests[first] <= 8_000_000
                   and requests[last] - requests[last - 1] <= 1_000_000):
                last += 1
            group = requests[first:last]
            pending = group
            if len(group) > 1:
                batch = root / f"batch_{first}"
                batch.mkdir()
                stop = min(scene.end, group[-1] / 1_000_000 + 1)
                result = _sample_frame_batch(video, group, batch, width, stop)
                if result is not None:
                    frames, reached = result
                    samples.update(frames)
                    # A sparse VFR tail can extend past the bounded batch. Seek
                    # individually only for requests the batch did not reach.
                    pending = group[bisect_right(group, reached):] if stop < scene.end else []
            for index, requested in enumerate(pending, first):
                out = root / f"frame_{index}.jpg"
                timestamp = _grab_frame(video, requested / 1_000_000, out, width)
                if timestamp is not None:
                    samples[timestamp] = out.read_bytes()
            first = last
    return sorted((time, picture) for time, picture in samples.items() if scene.start <= time < scene.end)


def sample_cover_candidates(
    video: Path, spans: list[tuple[float, float]],
) -> list[tuple[float, bytes]]:
    """Return the best still from each sampled shot, ordered by image quality."""
    import cv2
    import numpy as np

    count = min(12, len(spans))
    sampled_spans = [spans[index * len(spans) // count] for index in range(count)]
    candidates: list[tuple[float, float, bytes]] = []
    for start, end in sampled_spans:
        span = Scene(id=0, start=start, end=end)
        fractions = (0.25, 0.5, 0.75) if count <= 4 else (0.5,)
        requests = [start + fraction * span.duration for fraction in fractions]
        frames = sample_source_frames(video, span, requests, width=1280)
        if not frames:
            frames = sample_source_frames(video, span, [start], width=1280)
        best: tuple[float, float, bytes] | None = None
        for timestamp, jpeg in frames:
            gray = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if gray is None:
                continue
            height, width = gray.shape
            scale = 320 / max(height, width)
            if scale < 1:
                gray = cv2.resize(gray, (max(1, round(width * scale)), max(1, round(height * scale))),
                                  interpolation=cv2.INTER_AREA)
            visible = float(np.mean((gray > 20) & (gray < 240)))
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            score = (1 + sharpness) * visible
            if best is None or score > best[0]:
                best = (score, timestamp, jpeg)
        if best is not None:
            candidates.append(best)
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [(timestamp, jpeg) for _, timestamp, jpeg in candidates]


def _sample_frame_batch(
    video: Path, requests: list[int], directory: Path, width: int, stop: float,
) -> tuple[list[tuple[float, bytes]], int] | None:
    """Select the first decoded frame at or beyond each requested source PTS."""
    start = requests[0] / 1_000_000
    # Match the accurate seek's half-up rounding. The tiny bias keeps exact
    # half ticks from landing below the tie in the floating-point evaluator.
    boundaries = [f"floor({target}/(1000000*TB)*1.000000000000001+0.5)" for target in requests]
    crossings = [f"gte(pts,{tick})*(isnan(prev_pts)+lt(prev_pts,{tick}))" for tick in boundaries]
    # FFmpeg's expression evaluator limits nesting, including left-associative sums.
    terms = "+".join(f"({'+'.join(crossings[i:i + 16])})" for i in range(0, len(crossings), 16))
    selection = f"select='gt({terms},0)',scale='min({width},iw)':-2,showinfo=checksum=0"
    try:
        proc = run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-xerror",
            "-copyts", "-start_at_zero", "-ss", f"{start:.6f}", "-t", f"{stop - start:.6f}", "-i", video,
            "-an", "-sn", "-dn", "-vf", selection, "-fps_mode", "passthrough", "-q:v", "3",
            directory / "%06d.jpg",
        ], check=False, timeout=60)
    except RuntimeError as exc:
        LOG.debug("Could not batch source frames near %.3f s: %s", start, exc)
        return None
    if proc.returncode:
        return None
    log_frames = re.findall(
        r"showinfo[^\n]+\bn:\s*\d+\s+pts:\s*(-?\d+)\s+pts_time:([-+\d.eE]+)", proc.stderr,
    )
    ticks = [int(pts) for pts, _ in log_frames]
    pictures = sorted(directory.glob("*.jpg"))
    if len(pictures) != len(log_frames) or any(left >= right for left, right in pairwise(ticks)):
        return None
    if not ticks:
        return [], -1
    clocks = set(re.findall(r"showinfo[^\n]+config in time_base:\s*(\d+/\d+)", proc.stderr))
    if len(clocks) != 1:
        return None
    usec_per_tick = Fraction(clocks.pop()) * 1_000_000
    reached = ceil((Fraction(ticks[-1]) + Fraction(1, 2)) * usec_per_tick) - 1
    frames = [(round(float(time), 3), path.read_bytes()) for (_, time), path in zip(log_frames, pictures, strict=True)]
    return frames, reached


def _source_frame_pts(video: Path, start: float, *, duration: float | None = None) -> tuple[int, ...]:
    """Decode source-relative presentation times in microseconds."""
    limit = ["-t", f"{duration:.6f}"] if duration is not None else []
    first_only = ["-frames:v", "1"] if duration is None else []
    try:
        result = run([
            ffmpeg_bin(), "-hide_banner", "-nostats", "-nostdin", "-loglevel", "info", "-xerror",
            "-copyts", "-start_at_zero", "-ss", f"{max(0.0, start):.6f}", *limit,
            "-i", video, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", "settb=AVTB,showinfo=checksum=0",
            *first_only, "-fps_mode", "passthrough", "-f", "null", "-",
        ], timeout=30)
    except RuntimeError as exc:
        LOG.debug("Could not measure frames near source time %.3f: %s", start, exc)
        return ()
    return tuple(int(value) for value in re.findall(r"showinfo[^\n]+\bn:\s*\d+\s+pts:\s*(-?\d+)", result.stderr))


def witness_frame_pts(video: Path, time: float) -> tuple[int, ...]:
    """Decode the native frame timestamps that round to a saved witness time."""
    return tuple(pts for pts in _source_frame_pts(video, time - .002, duration=.080) if round(pts / 1_000_000, 3) == time)


def first_source_frame_pts(video: Path, start: float) -> int | None:
    """Return the first native frame at or after the requested cut time."""
    return next((pts for pts in _source_frame_pts(video, start) if pts >= round(start * 1_000_000)), None)


def project_source_scenes(video: Path, cuts: CutList, scenes: list[Scene]) -> tuple[list[Scene], set[int]]:
    """Project saved evidence using exact PTS at the cut edges it touches."""
    witnesses = set()
    for scene in scenes:
        for fact in scene.retained_frame_facts:
            witnesses.update((fact["start"], fact["end"]))
        for action in scene.timed_actions:
            witnesses.update(action_source_range(action))
            for bracket in action.get("refinement", {}).values():
                witnesses.update((bracket["before"], bracket["after"]))
        for track in scene.visibility_tracks:
            for pair in scene.visibility_returns(track):
                witnesses.update(pair)
            if arrival := track.get("frame_return"):
                witnesses.add(arrival["exit_anchor"])
    boundaries = {value for clip in cuts.clips for value in (clip.start, clip.end)}
    measured = {value: witness_frame_pts(video, value) for value in sorted(boundaries & witnesses)}
    return cuts.project_scenes(scenes, boundary_frame_pts=measured)


def crop_frame(data: bytes, box: tuple[int, int, int, int]) -> bytes | None:
    """Crop a JPEG using edges normalized to 0–1000 and scale the region for review."""
    left, top, right, bottom = box
    if not (0 <= left < right <= 1000 and 0 <= top < bottom <= 1000):
        return None
    x, y = f"floor(iw*{left}/2000)*2", f"floor(ih*{top}/2000)*2"
    width, height = f"floor(iw*{right}/2000)*2-{x}", f"floor(ih*{bottom}/2000)*2-{y}"
    scale = "scale='if(gte(iw,ih),480,-2)':'if(gte(iw,ih),-2,480)'"
    with TemporaryDirectory(prefix="reachreel-focus-") as directory:
        source, target = (Path(directory) / name for name in ("source.jpg", "focus.jpg"))
        source.write_bytes(data)
        result = run(
            [ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
             "-i", str(source), "-vf", f"crop={width}:{height}:{x}:{y},{scale}",
             "-frames:v", "1", "-threads", "1", "-q:v", "3", str(target)],
            check=False, timeout=15,
        )
        if result.returncode == 0 and target.is_file():
            return target.read_bytes()
        LOG.debug("Could not crop review frame: %s", result.stderr[-500:])
        return None


def decode_rgb_frame(data: bytes) -> tuple[int, int, bytes] | None:
    """Decode one sampled JPEG to packed RGB while preserving its aspect ratio."""
    with TemporaryDirectory(prefix="reachreel-rgb-") as directory:
        source, target = (Path(directory) / name for name in ("source.jpg", "frame.ppm"))
        source.write_bytes(data)
        result = run(
            [ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
             "-i", str(source), "-frames:v", "1", "-threads", "1", "-c:v", "ppm", str(target)],
            check=False, timeout=15,
        )
        if result.returncode != 0 or not target.is_file():
            LOG.debug("Could not decode RGB evidence: %s", result.stderr[-500:])
            return None
        header, separator, pixels = target.read_bytes().partition(b"\n255\n")
    fields = header.split()
    if not separator or len(fields) != 3 or fields[0] != b"P6" or not all(field.isdigit() for field in fields[1:]):
        return None
    width, height = (int(field) for field in fields[1:])
    if len(pixels) != width * height * 3:
        return None
    return width, height, pixels


def _frame_signature(path: Path, size: int = 16) -> bytes | None:
    """Downscale a JPEG to a ``size``x``size`` grayscale thumbnail."""
    proc = subprocess.run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-vf",
            f"scale={size}:{size},format=gray",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-",
        ],
        check=False,
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0 or len(proc.stdout) != size * size:
        return None
    return proc.stdout


def _drop_duplicate_frames(scene: Scene, threshold: float) -> int:
    """Delete near-duplicate frames from one scene; return how many were dropped."""
    frames = [Path(p) for p in scene.frames]
    if len(frames) < 2:
        return 0
    signatures = [_frame_signature(frame) for frame in frames]
    if any(signature is None for signature in signatures):
        # Without a signature we cannot judge, so keep the frames.
        return 0
    kept = select_representative_frames(
        [signature for signature in signatures if signature is not None],
        threshold=threshold,
    )
    if len(kept) == len(frames):
        return 0
    dropped = 0
    for index, frame in enumerate(frames):
        if index in kept:
            continue
        frame.unlink(missing_ok=True)
        dropped += 1
    scene.frames = [str(frames[index]) for index in kept]
    scene.frame_times = [scene.frame_times[index] for index in kept]
    return dropped


def extract_frames(
    video: Path,
    scenes: list[Scene],
    frames_dir: Path,
    *,
    per_scene: int = 3,
    width: int = 768,
    workers: int = 4,
    dedup: float = 4.0,
) -> None:
    frames_dir.mkdir(parents=True, exist_ok=True)
    jobs: list[tuple[Scene, float, Path]] = []
    groups: list[tuple[Scene, list[Scene]]] = []
    for scene in scenes:
        spans = scene.shot_spans
        partitioned = spans != [(scene.start, scene.end)]
        shots = [Scene(scene.id, start, end) for start, end in spans]
        groups.append((scene, shots))
        idx = 0
        for shot in shots:
            minimum = 2 if partitioned and shot.duration >= .20 else 1
            count = max(1, min(per_scene, max(minimum, int(shot.duration // 1.0) + 1)))
            if count == 1:
                times = [shot.start if shot.duration < .15 else (shot.start + shot.end) / 2]
            else:
                pad = min(0.25, shot.duration * 0.1)
                lo, hi = shot.start + pad, shot.end - pad
                times = [lo + (hi - lo) * i / (count - 1) for i in range(count)]
            for time_s in times:
                out = frames_dir / f"scene_{scene.id:04d}_{idx:02d}.jpg"
                jobs.append((shot, time_s, out))
                idx += 1

    LOG.info("Extracting %d keyframes...", len(jobs))
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(_grab_frame, video, time_s, out, width): (shot, out)
            for shot, time_s, out in jobs
        }
        for future in as_completed(futures):
            shot, out = futures[future]
            try:
                time_s = future.result()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("Frame extraction failed %s: %s", out.name, exc)
                time_s = None
            if time_s is None or not shot.start <= time_s < shot.end:
                LOG.debug("Frame extraction failed: %s", out)
                continue
            shot.frames.append(str(out))
            shot.frame_times.append(time_s)

    dropped = 0
    for scene, shots in groups:
        scene.frames, scene.frame_times = [], []
        for shot in shots:
            ordered = sorted(zip(shot.frame_times, shot.frames, strict=True))
            shot.frames = [path for _, path in ordered]
            shot.frame_times = [time_s for time_s, _ in ordered]
            if dedup > 0:
                dropped += _drop_duplicate_frames(shot, dedup)
            scene.frames.extend(shot.frames)
            scene.frame_times.extend(shot.frame_times)
    if dropped:
        LOG.info("Dropped %d near-duplicate frames (dedup threshold %.1f)", dropped, dedup)


def save_scenes(
    path: Path, info: VideoInfo, scenes: list[Scene], *, inputs_key: str | None = None
) -> None:
    data = {"video": asdict(info), "scenes": [s.to_dict() for s in scenes]}
    if inputs_key is not None:
        data["inputs_key"] = inputs_key
    atomic_write_json(path, data)


def load_scenes(path: Path) -> tuple[VideoInfo, list[Scene]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    info = VideoInfo(**data["video"])
    scenes = []
    for item in data["scenes"]:
        item = dict(item)
        item.pop("duration", None)
        scenes.append(Scene(**item))
    # Older artifacts stored a gradual transition only in the window containing its midpoint.
    transitions = {(change["kind"], interval): change
                   for scene in scenes for change in scene.picture_changes
                   if (interval := gradual_picture_range(change)) is not None}
    for scene in scenes:
        missing = [change for change in transitions.values() if _overlaps_gradual_change(change, scene.start, scene.end)
                   and change not in scene.picture_changes]
        if missing:
            scene.picture_changes = sorted([*scene.picture_changes, *missing], key=lambda change: change["time"])
    return info, scenes
