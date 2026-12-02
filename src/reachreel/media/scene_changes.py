"""Check transient picture changes using native frame neighbors before windowing."""
from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from math import floor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import cv2
import numpy as np

from ..core.util import ffmpeg_bin, run
from ..domain.models import PictureChange

SCENE_CHANGE_VERSION = 4


def _read_rgb_frames(raw: Path, log: str) -> tuple[list[float], np.ndarray] | None:
    if not raw.is_file():
        return None
    rows = re.findall(r"showinfo[^\n]+\bn:\s*\d+[^\n]+\bpts_time:([-+\d.eE]+)[^\n]+\bs:(\d+)x(\d+)", log)
    shapes = {(int(width), int(height)) for _, width, height in rows}
    if len(shapes) != 1:
        return None
    width, height = shapes.pop()
    times = [float(pts) for pts, _, _ in rows]
    if raw.stat().st_size != len(rows) * width * height * 3 or any(b <= a for a, b in pairwise(times)):
        return None
    return times, np.memmap(raw, dtype=np.uint8, mode="r", shape=(len(rows), height, width, 3))


def _rgb_frames(
    path: Path, start: float, end: float, *, width: int, sample_rate: float | None = None,
) -> tuple[list[float], np.ndarray] | None:
    if sample_rate is None:
        filters = f"scale='min({width},iw)':-2:flags=area"
    else:
        filters = (
            f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{1 / sample_rate:.6f})',"
            f"scale='min({width},iw)':'min({width},ih)':"
            "force_original_aspect_ratio=decrease:flags=area"
        )
    with TemporaryDirectory(prefix="reachreel-scene-change-") as directory:
        precision = 6 if sample_rate is not None else 3
        raw = Path(directory) / "rgb.raw"
        proc = run([
            ffmpeg_bin(), "-hide_banner", "-nostats", "-nostdin", "-copyts", "-start_at_zero",
            "-ss", f"{start:.{precision}f}", "-t", f"{end - start:.{precision}f}", "-i", str(path),
            "-map", "0:V:0", "-an", "-vf", f"{filters},format=rgb24,showinfo=checksum=0",
            "-fps_mode", "passthrough", "-f", "rawvideo", str(raw),
        ], check=False, timeout=30)
        return _read_rgb_frames(raw, proc.stderr) if proc.returncode == 0 else None


def _stationary_pair(first: np.ndarray, second: np.ndarray, grid: tuple[int, int]) -> bool:
    # A small moving detail can vanish in a full-frame average.
    residual = cv2.absdiff(first, second).max(axis=2)
    if residual.max() > 22 or residual.mean() > 1.5:
        return False
    cells = cv2.resize(residual.astype(np.float32), grid, interpolation=cv2.INTER_AREA)
    return bool(cells.max() <= 4)


def stationary_runs(
    path: Path, start: float, end: float, *, tolerance: float, edge: Literal["start", "end"] | None = None,
) -> list[tuple[float, float]]:
    """Measure quiet picture runs on the native frame clock after suppressing light image noise."""
    sample = _rgb_frames(path, start, end, width=320)
    if sample is None:
        return []
    times, frames = sample
    if len(times) < 2 or times[0] > start + tolerance or times[-1] < end - tolerance:
        return []
    return stationary_spans(times, frames, start, end, max_gap=max(.125, 2 * tolerance), edge=edge)


def sample_picture_window(
    path: Path, start: float, end: float, *, width: int, sample_rate: float,
) -> tuple[list[float], np.ndarray] | None:
    """Sample source-timed RGB pictures without retaining every native frame."""
    return _rgb_frames(path, start, end, width=width, sample_rate=sample_rate)


def stationary_spans(
    times: list[float], frames: np.ndarray, start: float, end: float, *,
    max_gap: float, edge: Literal["start", "end"] | None = None,
) -> list[tuple[float, float]]:
    if len(times) < 2:
        return []
    height, width = frames.shape[1:3]
    grid = (24, max(1, round(24 * height / width)))
    first = 0
    reference = previous = cv2.GaussianBlur(frames[0], (7, 7), 2)
    spans = []
    for index in range(1, len(times)):
        current = cv2.GaussianBlur(frames[index], (7, 7), 2)
        if (times[index] - times[index - 1] > max_gap
                or not _stationary_pair(previous, current, grid)
                or (reference is not previous and not _stationary_pair(reference, current, grid))):
            if times[index - 1] - times[first] >= 1 and (edge is None or (edge == "start" and first == 0)):
                spans.append((max(start, times[first]), min(end, times[index - 1])))
            first, reference = index, current
        previous = current
    if times[-1] - times[first] >= 1 and (edge != "start" or first == 0):
        spans.append((max(start, times[first]), min(end, times[-1])))
    return spans


@dataclass(frozen=True)
class RegisteredTail:
    interval: tuple[float, float]
    camera_motion_px: float
    sampled_frames: int
    layers: int


def _registration_points(gray: np.ndarray) -> np.ndarray:
    height, width = gray.shape
    points = []
    for top in range(6, height - 6, 27):
        for left in range(6, width - 6, 35):
            mask = np.zeros_like(gray)
            mask[top:min(height - 6, top + 27), left:min(width - 6, left + 35)] = 255
            if (features := cv2.goodFeaturesToTrack(gray, 15, .012, 4, mask=mask)) is not None:
                points.extend(features)
    return np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)


def _camera_layers(anchor: np.ndarray, current: np.ndarray, points: np.ndarray) -> list[np.ndarray]:
    options = {"winSize": (19, 19), "maxLevel": 3, "criteria": (3, 26, .016)}
    moved, forward, _ = cv2.calcOpticalFlowPyrLK(anchor, current, points, None, **options)
    if moved is None:
        return []
    returned, backward, _ = cv2.calcOpticalFlowPyrLK(current, anchor, moved, None, **options)
    if returned is None:
        return []
    valid = forward.ravel().astype(bool) & backward.ravel().astype(bool)
    valid &= np.linalg.norm(points[:, 0] - returned[:, 0], axis=1) < .7
    before, after = points[valid, 0], moved[valid, 0]
    height, width = anchor.shape
    corners = np.float32(((0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)))
    layers = []
    for _ in range(2):
        if len(before) < 12:
            break
        matrix, inliers = cv2.estimateAffinePartial2D(before, after, method=cv2.RANSAC,
                                                       ransacReprojThreshold=.9, maxIters=1000)
        if matrix is None or inliers is None:
            break
        selected = inliers.ravel().astype(bool)
        spread = np.ptp(before[selected], axis=0) if selected.any() else (0, 0)
        motion = corners @ matrix[:, :2].T + matrix[:, 2] - corners
        if (selected.sum() >= 12 and spread[0] >= .27 * width and spread[1] >= .22 * height
                and np.linalg.norm(motion, axis=1).max() <= .071 * min(width, height)):
            layers.append(matrix)
        before, after = before[~selected], after[~selected]
    return layers


def _registered_pixels_agree(
    reference: np.ndarray, current: np.ndarray, layers: list[np.ndarray], grid: tuple[int, int],
    *, limits: tuple[float, float, float],
) -> bool:
    residuals, blocks = [], []
    for matrix in layers:
        aligned = cv2.warpAffine(current, matrix, reference.shape[1::-1], flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                 borderMode=cv2.BORDER_REPLICATE)
        residual = cv2.absdiff(reference, aligned).max(axis=2)
        residuals.append(residual)
        # A tile uses one shared transform. It cannot assemble itself from
        # unrelated poses even when individual pixel values happen to match.
        blocks.append(cv2.resize(residual.astype(np.float32), grid, interpolation=cv2.INTER_AREA))
    pixel = np.minimum.reduce(residuals)
    average, peak, local = limits
    return bool(pixel.mean() <= average and pixel.max() <= peak and np.minimum.reduce(blocks).max() <= local)


def _fine_picture_detail(frame: np.ndarray) -> np.ndarray:
    fine = cv2.GaussianBlur(frame, (3, 3), .8).astype(np.float32)
    return fine - cv2.GaussianBlur(frame, (9, 9), 2.3).astype(np.float32)


def _shared_camera_direction(shifts: list[np.ndarray]) -> bool:
    if len(shifts) < 2:
        return True
    lengths = [float(np.linalg.norm(shift)) for shift in shifts]
    # Near the reference there may be too little translation to compare
    # directions. At a useful baseline both planes must move together.
    return max(lengths) < 3 or (
        min(lengths) >= .30 * max(lengths) and float(shifts[0] @ shifts[1]) >= .80 * lengths[0] * lengths[1]
    )


def _registered_tail(times: list[float], frames: np.ndarray, *, tolerance: float) -> RegisteredTail | None:
    if len(times) < 8 or min(frames.shape[1:3]) < 64:
        return None
    height, width = frames.shape[1:3]
    grid = (24, max(1, round(24 * height / width)))
    anchor = cv2.cvtColor(frames[-1], cv2.COLOR_RGB2GRAY)
    points = _registration_points(anchor)
    if len(points) < 12:
        return None
    reference = cv2.GaussianBlur(frames[-1], (7, 7), 2)
    detail = _fine_picture_detail(frames[-1])
    center = np.array((width / 2, height / 2))
    previous = np.zeros(2)
    first, camera_motion, max_layers = len(times) - 1, 0.0, 1
    for index in range(len(times) - 2, -1, -1):
        if not 0 < times[index + 1] - times[index] <= max(.125, 2 * tolerance):
            break
        frame = frames[index]
        layers = _camera_layers(anchor, cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY), points)
        if not layers:
            break
        shifts = [matrix[:, :2] @ center + matrix[:, 2] - center for matrix in layers]
        if not _shared_camera_direction(shifts):
            break
        shift = shifts[0]
        if np.linalg.norm(shift - previous) > max(1.5, .014 * min(width, height)):
            break
        inverse = [cv2.invertAffineTransform(matrix) for matrix in layers]
        current = cv2.GaussianBlur(frame, (7, 7), 2)
        color_limits = (1.5, 30., 10.)
        if (not _registered_pixels_agree(reference, current, layers, grid, limits=color_limits)
                or not _registered_pixels_agree(current, reference, inverse, grid, limits=color_limits)):
            break
        current_detail = _fine_picture_detail(frame)
        detail_limits = (1.0, 36., 8.)
        if (not _registered_pixels_agree(detail, current_detail, layers, grid, limits=detail_limits)
                or not _registered_pixels_agree(current_detail, detail, inverse, grid, limits=detail_limits)):
            break
        first, previous = index, shift
        camera_motion = max(camera_motion, float(np.linalg.norm(shift)))
        max_layers = max(max_layers, len(layers))
    if times[-1] - times[first] < 1.25 or camera_motion < 2:
        return None
    return RegisteredTail((times[first], times[-1]), round(camera_motion, 2), len(times) - first, max_layers)


def registered_stationary_tail(path: Path, start: float, end: float, *, tolerance: float) -> RegisteredTail | None:
    """Check a tail after a verified settled action using nearby camera planes."""
    sample = _rgb_frames(path, start, end, width=320)
    if sample is None:
        return None
    times, frames = sample
    if len(times) < 8 or times[0] > start + tolerance or times[-1] < end - tolerance:
        return None
    try:
        return _registered_tail(times, frames, tolerance=tolerance)
    except cv2.error:
        return None


def _local_frames(path: Path, time: float) -> tuple[list[float], np.ndarray] | None:
    return _rgb_frames(path, max(0.0, time - .20), time + .22, width=320)


def _flash_return(times: list[float], frames: np.ndarray, index: int) -> float | None:
    before = frames[index - 1]
    reference = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY).astype(np.int16)
    for following in range(index, len(frames)):
        if times[following] - times[index] > .18:
            break
        frame = frames[following]
        delta = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY).astype(np.int16) - reference
        if np.mean(delta >= 36) >= .72:
            continue
        if following == index:
            break
        difference = abs(frame.astype(np.int16) - before).max(axis=2)
        if np.mean(difference) <= 7 and np.mean(difference > 24) <= .08:
            return times[following]
        gap = times[following] - times[index - 1]
        shift = _registered_shift(before, frame, gap)
        if shift is not None and np.linalg.norm(shift) * gap <= .05 * min(before.shape[:2]):
            return times[following]
        break
    return None


def _registered_shift(before: np.ndarray, after: np.ndarray, seconds: float) -> np.ndarray | None:
    if not 0 < seconds <= .125:
        return None
    old_gray = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY).astype(np.float32)
    new_gray = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY).astype(np.float32)
    (dx, dy), response = cv2.phaseCorrelate(old_gray, new_gray)
    if response < .3 or not np.isfinite((dx, dy)).all():
        return None
    height, width = old_gray.shape
    x, y = round(dx), round(dy)
    left, right = max(0, -x), min(width, width - x)
    top, bottom = max(0, -y), min(height, height - y)
    if min(right - left, bottom - top) <= 0 or (right - left) * (bottom - top) < .58 * width * height:
        return None
    old = before[top:bottom, left:right].astype(np.int16)
    new = after[top + y:bottom + y, left + x:right + x].astype(np.int16)
    delta = abs(old - new).max(axis=2)
    if np.std(old_gray[top:bottom, left:right]) < 14 or np.mean(delta) > 12 or np.mean(delta > 28) > .16:
        return None
    return np.array((dx, dy)) / seconds


def _continuous_camera_motion(times: list[float], frames: np.ndarray, index: int) -> bool:
    change = _registered_shift(frames[index - 1], frames[index], times[index] - times[index - 1])
    if change is None:
        return False
    speed = np.linalg.norm(change)
    if speed * (times[index] - times[index - 1]) < 4:
        return False
    for pair in ((index - 2, index - 1), (index + 1, index + 2)):
        if not 1 <= pair[0] < pair[1] < len(frames):
            continue
        motions = [_registered_shift(frames[i - 1], frames[i], times[i] - times[i - 1]) for i in pair]
        if all(
            motion is not None and .50 * speed <= np.linalg.norm(motion) <= 1.9 * speed
            and np.dot(change, motion) >= .90 * speed * np.linalg.norm(motion)
            for motion in motions
        ):
            return True
    return False


def review_picture_changes(path: Path, changes: list[PictureChange]) -> None:
    """Suppress only visible exposure pulses and corroborated continuous translation."""
    flash_end = -1.0
    for change in changes:
        time = change["time"]
        if time <= flash_end + .001:
            change["kind"] = "flash"
            continue
        try:
            adjacent = _local_frames(path, time)
        except (OSError, RuntimeError):
            continue
        if adjacent is None:
            continue
        times, frames = adjacent
        index = next((i for i, pts in enumerate(times) if abs(pts - time) <= .001), 0)
        if not index or times[index] - times[index - 1] > .125:
            continue
        returned = _flash_return(times, frames, index)
        if returned is not None:
            change["kind"] = "flash"
            flash_end = returned
        elif _continuous_camera_motion(times, frames, index):
            change["kind"] = "continuous_camera_motion"


def _transition_seeds(times: list[float], frames: np.ndarray) -> Iterator[tuple[float, float]]:
    """Propose runs of multi-frame RGB change in the same direction."""
    start = None
    previous = None
    for index in range(1, len(times)):
        delta = (frames[index].astype(np.float32) - frames[index - 1]).ravel()
        norm = np.linalg.norm(delta)
        moving = (norm, delta) if np.mean(abs(delta)) >= 1.2 and times[index] - times[index - 1] <= .16 else None
        if (previous is not None and moving is not None
                and np.dot(previous[1], delta) >= .36 * previous[0] * norm):
            if start is None:
                start = index - 2
        elif start is not None:
            if index - 1 - start >= 4 and .30 <= times[index - 1] - times[start] <= 2.1:
                yield times[start], times[index - 1]
            start = None
        previous = moving
    if start is not None and len(times) - 1 - start >= 4 and .30 <= times[-1] - times[start] <= 2.1:
        yield times[start], times[-1]


def _distinct_views(left: np.ndarray, right: np.ndarray) -> bool:
    """Require spatial or chromatic evidence of two views rather than one brightness ramp."""
    gray = [cv2.cvtColor(np.ascontiguousarray(frame, dtype=np.float32), cv2.COLOR_RGB2GRAY).ravel()
            for frame in (left, right)]
    contrast = [float(np.std(frame)) for frame in gray]
    if min(contrast) >= 9:
        old, new = (frame - np.mean(frame) for frame in gray)
        return abs(np.dot(old, new)) < .92 * np.linalg.norm(old) * np.linalg.norm(new)
    if max(contrast) >= 9:
        return False
    colors = [frame.mean(axis=(0, 1)) / max(frame.mean(), 1) for frame in (left, right)]
    return min(np.ptp(color) for color in colors) > .30 and np.linalg.norm(colors[0] - colors[1]) > .50


def _fit_gradual_transition(
    times: list[float], frames: np.ndarray, seed_start: float, seed_end: float, duration: float,
) -> PictureChange | None:
    """Fit a dissolve between two views or a fade with an observed black endpoint."""
    if len(times) < 6:
        return None
    pts = np.asarray(times)
    rgb = frames.astype(np.float32)
    pixels = rgb.reshape(len(pts), -1)
    black = (np.median(pixels, axis=1) <= 8) & (np.percentile(pixels, 99, axis=1) <= 16)
    source_start = times[0] <= .001
    source_end = duration - times[-1] <= max(.05, 1.5 * float(np.median(np.diff(pts))))
    left_options = [i for i, t in enumerate(times) if abs(t - seed_start) <= .13 and (i >= 2 or source_start)]
    right_options = [i for i, t in enumerate(times) if abs(t - seed_end) <= .13 and (i + 2 < len(pts) or source_end)]
    best: PictureChange | None = None
    best_score = float("inf")
    for left in left_options:
        for right in right_options:
            start, end = pts[left], pts[right]
            if not .30 <= end - start <= 2.1 or right - left < 5:
                continue
            delta = pixels[right] - pixels[left]
            if black[left] and not black[right] and right + 2 < len(pts):
                kind = "fade_from_black"
            elif black[right] and not black[left] and left >= 2:
                kind = "fade_to_black"
            elif (left >= 2 and right + 2 < len(pts) and np.mean(abs(delta)) >= 22
                  and _distinct_views(rgb[left], rgb[right])):
                kind = "dissolve"
            else:
                continue
            energy = float(np.dot(delta, delta))
            if kind != "dissolve" and energy < 12 ** 2 * delta.size:
                continue
            neighborhood = slice(max(0, left - 2), right + 3)
            target = pixels[neighborhood] - pixels[left]
            weights = np.einsum("ij,j->i", target, delta) / energy
            estimate = np.clip((pts[neighborhood] - start) / (end - start), 0, 1)
            profile = float(np.sqrt(np.mean((weights - estimate) ** 2)))
            mid = (weights > .10) & (weights < .90)
            if profile > .085 or np.count_nonzero(mid) < 4 or np.any(np.diff(weights) < -.09):
                continue
            residual = np.einsum("ij,ij->i", target[mid], target[mid]) / energy - weights[mid] ** 2
            error = float(np.sqrt(np.median(np.maximum(0, residual))))
            if error > .33:
                continue
            score = profile + .25 * error
            if score < best_score:
                best_score = score
                center = left + int(np.argmin(abs(pts[left:right + 1] - (start + end) / 2)))
                best = {"kind": kind, "time": round(float(pts[center]), 3), "start": round(float(start), 3),
                        "end": round(float(end), 3), "fit_error": round(error, 4)}
    return best


def _detect_gradual_transitions(
    path: Path, duration: float, changes: list[PictureChange], coarse: tuple[list[float], np.ndarray],
) -> list[PictureChange]:
    transitions = []
    for start, end in _transition_seeds(*coarse):
        if any(start - .13 <= change["time"] <= end + .13 for change in changes):
            continue
        native = _rgb_frames(path, max(0, start - .24), min(duration, end + .25), width=96)
        if native is not None and (event := _fit_gradual_transition(*native, start, end, duration)) is not None:
            transitions.append(event)
    return transitions


def preserve_edge_fade(path: Path, boundary: float, duration: float, *, leading: bool) -> float:
    """Keep a measured fade when a black-frame threshold crosses its dark portion."""
    low, high = max(0.0, boundary - 2.35), min(duration, boundary + 2.35)
    sample = _rgb_frames(path, low, high, width=96)
    if sample is None:
        return boundary
    times, frames = sample
    selected = []
    for index, time in enumerate(times):
        if not selected or time - times[selected[-1]] >= .075:
            selected.append(index)
    kind = "fade_from_black" if leading else "fade_to_black"
    sparse_times = [times[index] for index in selected]
    for start, end in _transition_seeds(sparse_times, frames[selected]):
        if not start - .13 <= boundary <= end + .13:
            continue
        change = _fit_gradual_transition(times, frames, start, end, duration)
        if change is None or change["kind"] != kind:
            continue
        # Keep a neighboring native frame on the black side of the fitted boundary.
        edge = change["start"] if leading else change["end"]
        index = bisect_left(times, edge - .0005)
        witness = max(0, index - 1) if leading else index + 2
        if witness >= len(times):
            return duration
        # The saved millisecond cut must stay on or before the selected frame PTS.
        cut = floor(times[witness] * 1000 + 1e-6) / 1000
        return min(boundary, cut) if leading else max(boundary, cut)
    return boundary


def scan_picture_changes(path: Path, threshold: float, duration: float) -> list[PictureChange]:
    """Share the full decode between abrupt-change scores and sparse gradual-change samples."""
    graph = (
        f"[0:v:0]split=2[score][frames];[score]select='gt(scene,{threshold})',"
        "metadata=print:key=lavfi.scene_score,nullsink;"
        "[frames]select='isnan(prev_selected_t)+gte(t-prev_selected_t,0.075)',"
        "scale='min(48,iw)':-2:flags=area,format=rgb24,showinfo=checksum=0[coarse]"
    )
    with TemporaryDirectory(prefix="reachreel-picture-scan-") as directory:
        raw = Path(directory) / "rgb.raw"
        proc = run([
            ffmpeg_bin(), "-hide_banner", "-nostats", "-nostdin", "-copyts", "-start_at_zero",
            "-i", str(path), "-filter_complex", graph,
            "-map", "[coarse]", "-an", "-fps_mode", "passthrough", "-f", "rawvideo", str(raw),
        ], timeout=900)
        coarse = _read_rgb_frames(raw, proc.stderr)
    metadata = "\n".join(line for line in proc.stderr.splitlines() if "Parsed_metadata_" in line)
    scored: dict[float, float] = {}
    for pts, score in re.findall(r"pts_time:([-+\d.eE]+)\s*\n[^\n]*lavfi\.scene_score=([\d.]+)", metadata):
        time = round(float(pts), 3)
        if 0 < time < round(duration, 3):
            scored[time] = max(scored.get(time, 0.0), float(score))
    changes: list[PictureChange] = [
        {"time": time, "score": score, "kind": "picture_change"} for time, score in sorted(scored.items())
    ]
    review_picture_changes(path, changes)
    if coarse is not None:
        changes.extend(_detect_gradual_transitions(path, duration, changes, coarse))
    return sorted(changes, key=lambda change: change["time"])
