"""Pixel evidence for the onset of a visible knife pass.

The VLM boundary review cannot measure an edge-to-contour gap. Keep that
measurement here, independent of the source decoder and semantic review.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import combinations, pairwise
from math import isfinite

import cv2
import numpy as np

from ..domain.models import ActionBoundary
from .motion import Box, RgbFrame, _local_background
from .motion import MotionTrack as _MotionTrack
from .motion import pixels as _pixels
from .motion import project as _project

_CLEAR_DEPTH = -0.065


@dataclass(frozen=True)
class CutEntry:
    before: float
    after: float
    workpiece_before: Box
    workpiece_after: Box
    knife_before: Box
    knife_after: Box
    camera_motion: float
    relative_motion: float
    aligned_images: tuple[bytes, bytes]
    contact: ActionBoundary | None = None


@dataclass(frozen=True)
class CutPassWindow:
    entry: tuple[float, float] | None
    first: float
    peak: float
    last: float
    exit: tuple[float, float] | None


@dataclass(frozen=True)
class MeasuredCutPass:
    window: CutPassWindow
    motion: CutEntry


@dataclass(frozen=True)
class CutMotionWindow:
    start: float
    end: float
    peak: float
    score: float


def cut_motion_windows(
    frames: list[tuple[float, RgbFrame]], workpiece: Box, *, covered: tuple[tuple[float, float], ...] = (),
) -> list[CutMotionWindow]:
    """Find short local motion bursts for reseeding, independently of blade contact."""
    if len(frames) < 5:
        return []
    width, height, _ = frames[0][1]
    if any(frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for _, frame in frames):
        return []
    food = np.asarray(workpiece) * [width, height, width, height] / 1000
    size = food[2:] - food[:2]
    if min(size) < 20:
        return []
    left, top = np.maximum(np.floor(food[:2] - .5 * size), 0).astype(int)
    right, bottom = np.minimum(np.ceil(food[2:] + .5 * size), (width, height)).astype(int)
    area = (right - left) * (bottom - top)
    if not 0 < area < width * height:
        return []

    samples = [(time, cv2.cvtColor(_pixels(frame), cv2.COLOR_RGB2GRAY)) for time, frame in frames]
    scores = []
    for (start, previous), (end, current) in pairwise(samples):
        if not 0 < end - start <= .085:
            continue
        camera = _local_background(previous, current, food, size)
        if camera is None:
            continue
        aligned = cv2.warpAffine(previous, camera, (width, height), borderMode=cv2.BORDER_REPLICATE)
        residual = np.minimum(cv2.absdiff(aligned, current), 32)
        local = float(residual[top:bottom, left:right].sum())
        surrounding = (float(residual.sum()) - local) / (residual.size - area)
        scores.append((start, end, (local / area - surrounding) * .040 / (end - start)))
    if len(scores) < 4:
        return []
    strengths = np.asarray([score for _, _, score in scores])
    median = float(np.median(strengths))
    threshold = max(3.0, median + 1.4826 * float(np.median(abs(strengths - median))))
    runs: list[list[tuple[float, float, float]]] = []
    for start, end, score in scores:
        if score < threshold:
            continue
        if not runs or start - runs[-1][-1][1] > .085:
            runs.append([])
        runs[-1].append((start, end, score))
    candidates = []
    for run in runs:
        start, end = run[0][0], run[-1][1]
        if len(run) < 3 or any(start < right and left < end for left, right in covered):
            continue
        _, peak, strength = max(run, key=lambda row: row[2])
        candidates.append(CutMotionWindow(start, end, peak, round(strength, 2)))
    strongest: list[CutMotionWindow] = []
    for window in sorted(candidates, key=lambda item: -item.score):
        if all(abs(item.peak - window.peak) >= .45 for item in strongest):
            strongest.append(window)
            if len(strongest) == 3:
                break
    return sorted(strongest, key=lambda item: item.start)


def cut_pass_windows(
    samples: list[tuple[float, float | None]], *, starts_at_scene: bool = True,
) -> list[CutPassWindow]:
    """Split penetrations only at a measured clear interval on the same track."""
    windows: list[CutPassWindow] = []
    entry = None
    first = peak = last = None
    peak_depth = 0.0
    clear = False
    prior = None
    for index, (time, depth) in enumerate(samples):
        continuous = prior is not None and 0 < time - prior[0] <= 0.085
        observed = depth is not None and isfinite(depth)
        next_time, next_depth = samples[index + 1] if index + 1 < len(samples) else (time, None)
        separated = depth is not None and isfinite(depth) and depth <= _CLEAR_DEPTH and (
            (clear and continuous) or (
                next_depth is not None and isfinite(next_depth) and next_depth <= _CLEAR_DEPTH
                and 0 < next_time - time <= 0.085
            )
        )
        if (not observed and first is not None and continuous and prior is not None and prior[1] >= 0
                and next_depth is not None and isfinite(next_depth) and next_depth >= 0
                and 0 < next_time - prior[0] <= 0.085):
            continue
        if first is not None and (not observed or not continuous or separated):
            if peak is not None and last is not None and peak_depth >= 0.16:
                boundary = (last, time) if separated and continuous else None
                windows.append(CutPassWindow(entry, first, peak, last, boundary))
            first = peak = last = None
            clear = False
        if not observed or depth is None:
            prior = None
            clear = False
            continue
        if not continuous:
            clear = False
        if separated:
            clear = True
        elif first is None and depth >= 0 and (
            (clear and continuous and prior is not None and prior[1] < 0)
            or (index == 0 and starts_at_scene)
        ):
            entry = (prior[0], time) if index and prior is not None else None
            first = time if entry is None else entry[0]
            peak, peak_depth = time, depth
            clear = False
        if first is not None:
            last = time
            if depth > peak_depth:
                peak, peak_depth = time, depth
        prior = (time, depth)
    if first is not None and peak is not None and last is not None and peak_depth >= 0.16:
        windows.append(CutPassWindow(entry, first, peak, last, None))
    return windows


def _corners(box: np.ndarray) -> np.ndarray:
    x, y, right, bottom = box
    return np.array([[x, y], [x, bottom], [right, y], [right, bottom]])


def _screen_box(points: np.ndarray, width: int, height: int) -> Box:
    limits = np.r_[points.min(axis=0), points.max(axis=0)]
    x, y, right, bottom = np.clip(np.rint(limits * 1000 / [width, height, width, height]), 0, 1000).astype(int)
    return int(x), int(y), int(right), int(bottom)


def _background_alignment(
    frames: list[tuple[float, RgbFrame]], region: tuple[int, int, int, int],
) -> dict[float, np.ndarray] | None:
    _, reference = frames[0]
    width, height, _ = reference
    gray = cv2.cvtColor(_pixels(reference), cv2.COLOR_RGB2GRAY)
    mask = np.full(gray.shape, 255, np.uint8)
    left, top, right, bottom = region
    mask[top:bottom, left:right] = 0
    features = cv2.goodFeaturesToTrack(gray, 150, 0.014, 5, mask=mask)
    if features is None:
        return None
    points = features.reshape(-1, 2)
    center = np.array([width, height]) / 2
    alignment = {frames[0][0]: np.eye(2, 3)}
    for time, frame in frames[1:]:
        track = _MotionTrack(points, points.copy())
        other = cv2.cvtColor(_pixels(frame), cv2.COLOR_RGB2GRAY)
        fitted = track.advance(gray, other, minimum=12)
        if fitted is None:
            return None
        displacement = float(np.linalg.norm(_project(fitted, center) - center))
        if displacement > min(width, height) * 0.04 or np.linalg.norm(fitted[:, :2] - np.eye(2)) > 0.035:
            return None
        alignment[time] = fitted
    return alignment


def _workpiece_distance(reference: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray | None:
    left, top, right, bottom = box
    mask = np.zeros(reference.shape[:2], np.uint8)
    try:
        cv2.grabCut(reference, mask, (left, top, right - left, bottom - top),
                    np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_RECT)
    except cv2.error:
        return None
    contours, _ = cv2.findContours(mask & 1, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 0.25 * (right - left) * (bottom - top):
        return None
    mask.fill(0)
    cv2.drawContours(mask, [contour], -1, 1, -1)
    return cv2.distanceTransform(mask, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - mask, cv2.DIST_L2, 5)


def _blade_component(
    image: np.ndarray, reference: np.ndarray, distance: np.ndarray, center: np.ndarray,
    direction: np.ndarray, scale: float,
) -> tuple[float, np.ndarray] | None:
    reference_range = np.ptp(reference, axis=2)
    change = reference_range - np.ptp(image, axis=2)
    # Find the changing, less chromatic metal surface. Persistent seams and
    # reflections in the background do not belong to the moving tool.
    foreground = (change > np.maximum(7, 0.12 * reference_range)) & (
        np.max(abs(image - reference), axis=2) > 7
    )
    foreground = cv2.morphologyEx(foreground.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(foreground)
    for label in np.argsort(stats[1:, cv2.CC_STAT_AREA])[::-1] + 1:
        _, _, width, height, area = stats[label]
        if area < max(24, 0.004 * scale ** 2):
            break
        if min(width, height) < 8:
            continue
        y, x = np.nonzero(labels == label)
        points = np.column_stack((x, y))
        values, axes = np.linalg.eigh(np.cov(points.T))
        if values[1] < 1.9 * values[0] or abs(axes[:, 1] @ direction) < 0.91:
            continue
        advance = (points - center) @ direction
        if np.count_nonzero(advance < -0.65 * scale) < 24:
            continue
        depth = float(np.percentile(distance[y, x], 99.7)) / scale
        if depth <= _CLEAR_DEPTH:
            shaft = axes[:, 1] * np.sign(axes[:, 1] @ direction)
            extension = _blade_tip_extension(labels, label, points, shaft, scale)
            if extension is not None:
                x, y = extension.T
                depth = max(depth, float(np.percentile(distance[y, x], 99.7)) / scale)
                points = np.concatenate((points, extension))
                advance = (points - center) @ direction
        return depth, points[advance >= advance.max() - 1.15 * scale]
    return None


def _blade_tip_extension(
    labels: np.ndarray, shaft_label: int, shaft_points: np.ndarray, axis: np.ndarray, scale: float,
) -> np.ndarray | None:
    """Recover a visible collinear tip split from the shaft by weak contrast."""
    normal = np.array([-axis[1], axis[0]])
    projected = shaft_points @ axis
    front = projected.max()
    side = np.median(shaft_points[projected >= front - 0.16 * scale] @ normal)
    y, x = np.nonzero((labels != 0) & (labels != shaft_label))
    points = np.column_stack((x, y))
    along = points @ axis
    across = abs(points @ normal - side)
    corridor = (along >= front - 0.04 * scale) & (across <= max(2, 0.045 * scale))
    for label in np.unique(labels[y[corridor], x[corridor]]):
        fragment = labels[y, x] == label
        support = fragment & corridor
        if np.count_nonzero(support) < max(12, 0.20 * scale) or np.mean(corridor[fragment]) < 0.72:
            continue
        reach = along[support] - front
        if reach.min() <= 0.14 * scale and reach.max() >= 0.08 * scale and np.ptp(reach) >= 0.10 * scale:
            return points[support]
    return None


def _fixed_workpiece(
    first: np.ndarray, later: np.ndarray, distance: np.ndarray, blade: np.ndarray, scale: float, *,
    shape_limit: float = 0.04,
) -> np.ndarray | None:
    reference = cv2.cvtColor(first, cv2.COLOR_RGB2GRAY)
    target = cv2.cvtColor(later, cv2.COLOR_RGB2GRAY)
    mask = np.asarray(distance > 0, dtype=np.uint8)
    x, y = np.maximum(blade.min(axis=0) - 5, 0)
    right, bottom = blade.max(axis=0) + 6
    mask[y:bottom, x:right] = 0
    features = cv2.goodFeaturesToTrack(reference, 70, 0.015, 3, mask=mask)
    if features is None:
        return None
    points = features.reshape(-1, 2)
    transform = _MotionTrack(points, points.copy()).advance(reference, target, minimum=8)
    if transform is None or np.linalg.norm(transform[:, :2] - np.eye(2)) > shape_limit:
        return None
    center = points.mean(axis=0)
    if np.linalg.norm(_project(transform, center) - center) >= 0.05 * scale:
        return None
    return transform


def measure_cut_passes(
    frames: list[tuple[float, RgbFrame]], workpiece: Box, knife: Box, edge: tuple[int, int], *,
    starts_at_scene: bool,
) -> list[MeasuredCutPass]:
    """Measure successive blade approaches and clearances around a stable workpiece."""
    if len(frames) < 8:
        return []
    width, height, _ = frames[0][1]
    if width <= 0 or height <= 0 or any(
        frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for _, frame in frames
    ):
        return []
    normalized = np.array([width, height, width, height]) / 1000
    food = np.asarray(workpiece) * normalized
    blade = np.asarray(knife) * normalized
    sizes = food[2:] - food[:2]
    scale = float(sizes.min())
    center = (food[:2] + food[2:]) / 2
    direction = np.asarray(edge) * normalized[:2] - (blade[:2] + blade[2:]) / 2
    length = np.linalg.norm(direction)
    if scale < 24 or length < 0.16 * scale:
        return []
    direction /= length
    reach = np.array([0.44, 1.10]) * sizes
    margin = np.array([0.15, 0.20]) * sizes
    low = np.maximum(np.floor(food[:2] - np.where(direction >= 0, reach, margin)), 0).astype(int)
    high = np.minimum(np.ceil(food[2:] + np.where(direction < 0, reach, margin)), (width, height)).astype(int)
    left, top = map(int, low)
    right, bottom = map(int, high)
    alignment = _background_alignment(frames, (left, top, right, bottom))
    if alignment is None:
        return []
    box = tuple(map(int, np.rint(food - np.tile(low, 2))))
    cropped = {
        time: cv2.warpAffine(_pixels(frame), alignment[time], (width, height),
                             flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                             borderMode=cv2.BORDER_REPLICATE)[top:bottom, left:right]
        for time, frame in frames
    }
    reference = np.median(np.stack(list(cropped.values())), axis=0).astype(np.uint8)
    distance = _workpiece_distance(reference, box)
    if distance is None:
        return []
    baseline = reference.astype(np.float32)
    positions = {
        time: _blade_component(image.astype(np.float32), baseline, distance, center - low, direction, scale)
        for time, image in cropped.items()
    }
    windows = cut_pass_windows(
        [(time, position[0] if position else None) for time, position in positions.items()],
        starts_at_scene=starts_at_scene,
    )
    passes = []
    for window in windows:
        before, strongest = positions[window.first], positions[window.peak]
        if before is None or strongest is None or window.peak <= window.first:
            continue
        proof_time, peak = next(
            (time, position) for time, position in positions.items()
            if window.first < time <= window.peak and position is not None and position[0] >= 0.82 * strongest[0]
        )
        advance = (peak[0] - before[0]) * scale
        movement = _fixed_workpiece(cropped[window.first], cropped[proof_time], distance, before[1], scale)
        if advance < max(4, 0.08 * scale) or movement is None:
            continue
        images = []
        for time in (window.first, proof_time):
            crop = cropped[time]
            resized = cv2.resize(crop, (448, round(448 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_CUBIC)
            ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(resized, cv2.COLOR_RGB2BGR))
            if not ok:
                break
            images.append(encoded.tobytes())
        if len(images) == 2:
            first_fit, peak_fit = alignment[window.first], alignment[proof_time]
            frame_center = np.array([width, height]) / 2
            camera = float(np.linalg.norm(_project(peak_fit, frame_center) - _project(first_fit, frame_center)))
            passes.append(MeasuredCutPass(window, CutEntry(
                window.first, proof_time,
                _screen_box(_project(first_fit, _corners(food)), width, height),
                _screen_box(_project(peak_fit, _project(movement, _corners(food) - low) + low), width, height),
                _screen_box(_project(first_fit, before[1] + low), width, height),
                _screen_box(_project(peak_fit, peak[1] + low), width, height),
                camera, advance, (images[0], images[1]),
            )))
    return passes


def _contact_support(
    image: np.ndarray, reference: np.ndarray, contour: np.ndarray, tip: np.ndarray, axis: np.ndarray, size: float,
) -> tuple[float, float] | None:
    """Measure replacement of visible workpiece pixels by the tracked blade surface."""
    y, x = np.ogrid[:image.shape[0], :image.shape[1]]
    dx, dy = x - tip[0], y - tip[1]
    along = dx * axis[0] + dy * axis[1]
    across = -dx * axis[1] + dy * axis[0]
    shaft = (-.55 * size < along) & (along < -.25 * size) & (abs(across) < .055 * size)
    if np.count_nonzero(shaft) < 6:
        return None
    lab = cv2.cvtColor(image, cv2.COLOR_RGB2LAB).astype(np.float32)
    blade = np.median(lab[shaft], axis=0)
    inside = (contour > .012 * size) & (abs(along) < .28 * size) & (abs(across) < .115 * size)
    stable = (contour > .08 * size) & (dx ** 2 + dy ** 2 > (.40 * size) ** 2)
    if np.count_nonzero(stable) < .08 * size ** 2:
        return None
    delta = lab - reference
    if np.median(np.linalg.norm(delta[stable], axis=1)) > 9:
        return None
    former = np.linalg.norm(reference[inside] - blade, axis=1)
    now = np.linalg.norm(lab[inside] - blade, axis=1)
    # A darkening alone can be a shadow. Require a color change toward the
    # blade's observed appearance and support inside the earlier contour.
    changed = (former - now > 13) & (np.linalg.norm(delta[inside, 1:], axis=1) > 5)
    if not np.any(changed):
        return 0.0, 0.0
    return float(np.count_nonzero(changed) / size ** 2), float(contour[inside][changed].max() / size)


def _locally_registered_food(
    frames: list[tuple[float, RgbFrame]], poses: dict[float, tuple[np.ndarray, np.ndarray]],
    before_index: int, food: np.ndarray, edge: np.ndarray,
) -> dict[float, tuple[np.ndarray, np.ndarray]]:
    """Register the workpiece on its far side using a consensus of local patches."""
    before, frame = frames[before_index]
    width, height, _ = frame
    pose, knife = poses[before]
    corners = _project(pose, _corners(food))
    minimum, maximum = corners.min(axis=0), corners.max(axis=0)
    size = float(min(maximum - minimum))
    center = (minimum + maximum) / 2
    away = center - _project(knife, edge)
    distance = np.linalg.norm(away)
    corrected = {before: (pose, knife)}
    if size < 32 or distance < .20 * size:
        return corrected
    away /= distance
    y, x = np.ogrid[:height, :width]
    margin = .12 * size
    left, top = minimum + margin
    right, bottom = maximum - margin
    mask = ((x >= left) & (x <= right) & (y >= top) & (y <= bottom)
            & ((x - center[0]) * away[0] + (y - center[1]) * away[1] > margin))
    base = cv2.cvtColor(_pixels(frame), cv2.COLOR_RGB2GRAY)
    points = cv2.goodFeaturesToTrack(base, 40, .015, max(3, .06 * size), mask=np.uint8(mask) * 255)
    if points is None:
        return corrected
    half = max(4, round(.08 * size))
    search = max(5, round(.16 * size))
    radius = half + search
    patches = []
    for px, py in np.rint(points.reshape(-1, 2)).astype(int):
        if radius <= px < width - radius and radius <= py < height - radius:
            template = base[py - half:py + half + 1, px - half:px + half + 1]
            if template.std() >= 3:
                patches.append((px, py, template))
    minimum_matches = max(4, len(patches) // 2 + 1)
    if len(patches) < minimum_matches:
        return corrected
    for time, candidate in frames:
        if time == before:
            continue
        image = cv2.cvtColor(_pixels(candidate), cv2.COLOR_RGB2GRAY)
        shifts = []
        for px, py, template in patches:
            region = image[py - radius:py + radius + 1, px - radius:px + radius + 1]
            _, score, _, match = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
            if score > .83:
                shifts.append((match[0] - search, match[1] - search))
        if len(shifts) < minimum_matches:
            continue
        positions = np.asarray(shifts)
        median = np.median(positions, axis=0)
        inliers = np.linalg.norm(positions - median, axis=1) <= 2
        if np.count_nonzero(inliers) >= minimum_matches:
            translated = pose.copy()
            translated[:, 2] += np.median(positions[inliers], axis=0)
            corrected[time] = translated, poses[time][1]
    return corrected


def _contact_boundary(
    times: list[float], measured: list[dict[float, tuple[float, float, float]]],
) -> ActionBoundary | None:
    before = times[0]
    if any(before not in support or support[before][0] > .003 for support in measured):
        return None
    clear = before
    possible_contact = False
    for after, following in pairwise(times[1:]):
        if not 0 < after - clear <= .085 or not 0 < following - after <= .085:
            break
        if any(after not in support or following not in support for support in measured):
            return None
        observations = [(support[after], support[following]) for support in measured]
        separated = [area <= .003 and gap <= _CLEAR_DEPTH for (area, _, gap), _ in observations]
        entered = [area >= .006 and depth >= .04 for (area, depth, _), _ in observations]
        if any(separated) and (possible_contact or any(entered)):
            return None
        if all(separated):
            clear = after
            continue
        if all(entered) and all(later_area >= area + .003 and later_depth > depth
               for (area, depth, _), (later_area, later_depth, _) in observations):
            return {
                "before": clear, "after": after,
                "evidence": "In two registered reference views, the tracked blade replaces a visible part of the "
                            "workpiece outline and the interruption grows in the following source frame.",
            }
        # A weak reference can leave the first touching frame inside the
        # bracket. A later measured separation would make that entry ambiguous.
        possible_contact |= any(entered)
    return None


def _tracked_contact(
    frames: list[tuple[float, RgbFrame]], poses: dict[float, tuple[np.ndarray, np.ndarray]],
    before_index: int, food: np.ndarray, tool: np.ndarray, edge: np.ndarray,
) -> ActionBoundary | None:
    before = frames[before_index][0]
    size = float(min(food[2:] - food[:2]))
    axis = edge - (tool[:2] + tool[2:]) / 2
    if size < 32 or np.linalg.norm(axis) < .16 * size:
        return None
    center = (food[:2] + food[2:]) / 2
    before_pose, _ = poses[before]
    before_corners = _project(before_pose, _corners(food))
    contact_frames = [(time, frame) for time, frame in frames[before_index:] if time - before <= .17]
    if len(contact_frames) < 3:
        return None
    measured: list[dict[float, tuple[float, float, float]]] = []
    for time, frame in frames[before_index - 1:before_index + 1]:
        if time not in poses:
            return None
        width, height, _ = frame
        food_pose, _ = poses[time]
        corners = before_corners + _project(food_pose, center) - _project(before_pose, center)
        minimum, maximum = corners.min(axis=0), corners.max(axis=0)
        left, top = np.maximum(np.floor(minimum - .65 * size), 0).astype(int)
        right, bottom = np.minimum(np.ceil(maximum + .65 * size), (width, height)).astype(int)
        origin = np.array([left, top])
        bounds = tuple(map(int, np.rint(np.clip(np.r_[minimum, maximum], [0, 0, 0, 0], [width, height, width, height]))))
        reference = _pixels(frame)
        contour = _workpiece_distance(reference, bounds)
        if contour is None:
            return None
        contour = contour[top:bottom, left:right]
        reference_lab = cv2.cvtColor(reference[top:bottom, left:right], cv2.COLOR_RGB2LAB).astype(np.float32)
        support = {}
        for timestamp, candidate in contact_frames:
            if timestamp not in poses:
                break
            workpiece, knife = poses[timestamp]
            aligned = food_pose @ np.vstack((cv2.invertAffineTransform(workpiece), (0., 0., 1.)))
            aligned[:, 2] -= origin
            tip = _project(aligned, _project(knife, edge))
            if not (0 <= tip[0] < contour.shape[1] - 1 and 0 <= tip[1] < contour.shape[0] - 1):
                break
            direction = aligned[:, :2] @ knife[:, :2] @ axis
            image = cv2.warpAffine(_pixels(candidate), aligned, (right - left, bottom - top),
                                   borderMode=cv2.BORDER_REPLICATE)
            indication = _contact_support(image, reference_lab, contour, tip, direction / np.linalg.norm(direction), size)
            if indication is not None:
                gap = cv2.getRectSubPix(contour, (1, 1), tuple(tip))[0, 0] / size
                support[timestamp] = (*indication, float(gap))
        measured.append(support)

    return _contact_boundary([time for time, _ in contact_frames], measured)


def _blade_edge_anchors(
    frame: RgbFrame, workpiece: Box, knife: Box,
) -> tuple[tuple[int, int], ...]:
    """Find two points inside the supported blade strip where it enters the workpiece box."""
    width, height, _ = frame
    scale = np.array([width, height, width, height]) / 1000
    food, tool = np.asarray(workpiece) * scale, np.asarray(knife) * scale
    size = float(min(food[2:] - food[:2]))
    forward = (food[:2] + food[2:] - tool[:2] - tool[2:]) / 2
    reach = np.linalg.norm(forward)
    if size < 32 or reach < .20 * size:
        return ()
    forward /= reach
    overlap_start = np.maximum(food[:2], tool[:2]) + 1
    overlap_end = np.minimum(food[2:], tool[2:]) - 1
    if np.any(overlap_start >= overlap_end):
        return ()
    left, top, right, bottom = np.rint(tool).astype(int)
    gray = cv2.cvtColor(_pixels(frame)[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
    detected, *_ = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(gray)
    if detected is None:
        return ()

    edges = []
    for endpoints in detected.reshape(-1, 2, 2) + [left, top]:
        displacement = endpoints[1] - endpoints[0]
        length = np.linalg.norm(displacement)
        along = displacement @ forward
        if length >= max(10., .22 * size) and abs(along) >= .90 * length:
            polarity = np.sign(along)
            edges.append((endpoints, displacement * polarity / length, polarity))

    strips = []
    for (first, first_axis, first_side), (second, second_axis, second_side) in combinations(edges, 2):
        if first_side == second_side or first_axis @ second_axis < .98:
            continue
        axis = first_axis + second_axis
        axis /= np.linalg.norm(axis)
        normal = np.array([-axis[1], axis[0]])
        lower = max(min(first @ axis), min(second @ axis))
        upper = min(max(first @ axis), max(second @ axis))
        length = upper - lower
        centers = [np.mean(edge @ normal) for edge in (first, second)]
        thickness = abs(centers[0] - centers[1])
        if length < .14 * size or not .065 * size < thickness < .32 * size:
            continue
        # The two borders must overlap along the blade. Beyond that overlap
        # allow only a short continuation of the supported strip.
        centers_on_blade = np.arange(lower, upper + .20 * size, .5)[:, None] * axis + normal * np.mean(centers)
        intersects = np.all((centers_on_blade > overlap_start) & (centers_on_blade < overlap_end), axis=1)
        if not np.any(intersects):
            continue
        contact = centers_on_blade[np.argmax(intersects)]
        inset = contact + axis * min(.055 * size, .24 * thickness)
        if np.all(inset < overlap_end):
            strips.append((length, thickness, contact, inset))
    if not strips:
        return ()
    length, thickness, contact, inset = max(strips, key=lambda strip: strip[0])
    if any(other_length >= .80 * length and np.linalg.norm(other - contact) > .5 * thickness
           for other_length, _, other, _ in strips):
        return ()
    return tuple(tuple(map(int, point)) for point in np.rint(np.vstack((contact, inset)) / scale[:2]))


def measure_cut_entry(
    frames: list[tuple[float, RgbFrame]], workpiece: Box, knife: Box, cutting_edge: tuple[int, int],
    *, ongoing_since: float | None = None,
) -> CutEntry | None:
    """Measure entry on the supplied track and corroborate a revised blade point when needed."""
    entry = _measure_cut_entry(frames, workpiece, knife, cutting_edge, ongoing_since=ongoing_since)
    if entry is None or entry.contact is not None or ongoing_since is not None:
        return entry
    anchors = _blade_edge_anchors(frames[-1][1], workpiece, knife)
    if len(anchors) != 2 or anchors[0] == anchors[1]:
        return entry
    first, second = (_measure_cut_entry(frames, workpiece, knife, edge) for edge in anchors)
    if first is None or second is None or first.contact is None or second.contact is None:
        return entry
    begin = min(first.contact["before"], second.contact["before"])
    end = max(first.contact["after"], second.contact["after"])
    shared = min(first.contact["after"], second.contact["after"]) - max(first.contact["before"], second.contact["before"])
    if shared <= 0 or end - begin > .085:
        return entry
    earlier = min((first, second), key=lambda candidate: candidate.before)
    return replace(earlier, contact={
        "before": begin,
        "after": end,
        "evidence": "Two points on the same visible blade strip corroborate entry against the registered workpiece "
                    "outlines, with continued intrusion in the following source frames.",
    })


def _measure_cut_entry(
    frames: list[tuple[float, RgbFrame]], workpiece: Box, knife: Box, cutting_edge: tuple[int, int],
    *, ongoing_since: float | None = None,
) -> CutEntry | None:
    """Look back from a visible cutting-edge seed without reseeding either object."""
    if len(frames) < 3:
        return None
    after, seed = frames[-1]
    width, height, _ = seed
    scale = np.array([width, height, width, height]) / 1000
    food, tool = np.asarray(workpiece) * scale, np.asarray(knife) * scale
    edge = np.asarray(cutting_edge) * scale[:2]
    sizes = np.vstack([food[2:] - food[:2], tool[2:] - tool[:2]])
    common = np.maximum(0, np.minimum(food[2:], tool[2:]) - np.maximum(food[:2], tool[:2]))
    if sizes.min() < 12 or common.prod() > 0.60 * np.min(sizes.prod(axis=1)):
        return None
    if np.any(edge < tool[:2]) or np.any(edge > tool[2:]):
        return None
    if np.any(edge < food[:2]) or np.any(edge > food[2:]):
        return None
    if any(frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for _, frame in frames):
        return None
    reference = _pixels(seed)
    gray = cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY)

    def mask(box: np.ndarray) -> np.ndarray:
        x, y, right, bottom = np.rint(box).astype(int)
        mask = np.zeros(gray.shape, dtype=np.uint8)
        mask[y:bottom, x:right] = 255
        return mask

    food_mask, tool_mask = mask(food), mask(tool)
    padding = np.ones((max(9, height // 5), max(9, width // 5)), np.uint8)
    background = cv2.bitwise_not(cv2.dilate(food_mask | tool_mask, padding))
    tracks = []
    for region in (background, food_mask & ~tool_mask, tool_mask & ~food_mask):
        points = cv2.goodFeaturesToTrack(gray, 50, 0.015, 3, mask=region)
        if points is None:
            return None
        p = points.reshape(-1, 2)
        tracks.append(_MotionTrack(p, p.copy()))

    previous = gray
    latest_time = after
    peak_motion = 0.0
    poses = {after: (np.eye(2, 3), np.eye(2, 3))}
    for index in range(len(frames) - 2, -1, -1):
        before, frame = frames[index]
        if not 0 < latest_time - before <= 0.085:
            return None
        image = _pixels(frame)
        current = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        camera, food_move, tool_move = (
            track.advance(previous, current, minimum=minimum)
            for track, minimum in zip(tracks, (10, 6, 6), strict=True)
        )
        if any(matrix is None for matrix in (camera, food_move, tool_move)):
            return None
        poses[before] = food_move, tool_move
        previous, latest_time = current, before
        if not 0.10 <= after - before <= 0.52:
            continue
        if not 0.88 <= np.linalg.norm(camera[0, :2]) <= 1.14:
            return None
        undo_camera = cv2.invertAffineTransform(camera)
        stable_edge = _project(undo_camera, _project(tool_move, edge))
        stable_food = undo_camera @ np.vstack((food_move, (0, 0, 1)))
        relative_edge = _project(cv2.invertAffineTransform(stable_food), stable_edge)
        clearance = max(*(food[:2] - relative_edge), *(relative_edge - food[2:]))
        travel = float(np.linalg.norm(relative_edge - edge))
        peak_motion = max(peak_motion, travel)
        if ongoing_since is None:
            if clearance < max(2.5, 0.04 * sizes[0].min()) or travel < max(6, 0.10 * sizes[0].min()):
                continue
        elif (before != frames[0][0] or not 0 <= before - ongoing_since <= 0.045 or clearance > 2.5
              or travel < max(5, 0.04 * sizes[0].min()) or peak_motion < max(8, 0.10 * sizes[0].min())):
            continue
        food_before = _project(food_move, _corners(food))
        tool_before = _project(tool_move, _corners(tool))
        stable_parts = _project(undo_camera, np.vstack((food_before, tool_before)))
        area = np.vstack((stable_parts, _corners(food), _corners(tool)))
        x, y = np.maximum(np.floor(area.min(axis=0)).astype(int) - 26, 0)
        right, bottom = np.minimum(np.ceil(area.max(axis=0)).astype(int) + 26, [width, height])
        stabilized = cv2.warpAffine(image, undo_camera, (width, height), borderMode=cv2.BORDER_REPLICATE)
        images = []
        for rgb in (stabilized, reference):
            crop = rgb[y:bottom, x:right]
            crop = cv2.resize(crop, (448, round(448 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_CUBIC)
            ok, data = cv2.imencode(".jpg", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))
            if not ok:
                return None
            images.append(data.tobytes())
        image_center = np.array([width, height]) / 2
        motion = float(np.linalg.norm(_project(camera, image_center) - image_center))
        contact = None
        if ongoing_since is None and index > 0:
            prior, prior_frame = frames[index - 1]
            if 0 < before - prior <= .085:
                prior_gray = cv2.cvtColor(_pixels(prior_frame), cv2.COLOR_RGB2GRAY)
                prior_food, prior_tool = (track.advance(current, prior_gray, minimum=6) for track in tracks[1:])
                if prior_food is not None and prior_tool is not None:
                    poses[prior] = prior_food, prior_tool
                    contact = _tracked_contact(frames, poses, index, food, tool, edge)
                    if contact is None:
                        local = [(time, frame) for time, frame in frames[index - 1:] if time - before <= .17]
                        corrected = _locally_registered_food(local, poses, 1, food, edge)
                        contact = _tracked_contact(local, corrected, 1, food, tool, edge)
        return CutEntry(
            before, after, _screen_box(food_before, width, height), workpiece,
            _screen_box(tool_before, width, height), knife, motion, travel, (images[0], images[1]), contact,
        )
    return None


@dataclass(frozen=True)
class BladePosition:
    normal_degrees: float
    gap: float  # Projected separation in units of the tracked workpiece radius.
    edge_box: Box | None = None
    radius: float = 0.0


def measure_blade_position(
    frame: RgbFrame, box: tuple[int, int, int, int],
) -> BladePosition | None:
    """Measure a straight, contrasting blade next to a red or orange workpiece."""
    width, height, pixels = frame
    if width <= 0 or height <= 0 or len(pixels) != width * height * 3:
        return None
    left, top, right, bottom = box
    x0, x1 = left * width / 1000, right * width / 1000
    y0, y1 = top * height / 1000, bottom * height / 1000
    radius = min(x1 - x0, y1 - y0) / 2
    if radius < 20:
        return None
    ox, oy = (x0 + x1) / 2, (y0 + y1) / 2
    red, green, blue = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3).astype(np.int16).transpose(2, 0, 1)
    chroma = red - green
    y, x = np.ogrid[:height, :width]
    core = (abs(x - ox) < 0.8 * radius) & (abs(y - oy) < 0.8 * radius)
    if not np.any(core) or (contrast := np.median(chroma[core])) < 45:
        return None
    # Bound the color mask to the tracked neighborhood. The upper projection
    # percentile below discards isolated pixels without requiring a round fruit.
    contour = (
        ((x - ox) ** 2 + (y - oy) ** 2 < (1.25 * radius) ** 2)
        & (chroma > 0.76 * contrast) & (red > 100) & (blue < 0.75 * green)
    )
    vy, vx = np.nonzero(contour)
    if len(vx) < radius ** 2:
        return None
    cx, cy = np.median(vx), np.median(vy)

    angles = np.arange(0, 360, 3)[:, None, None]
    nx, ny = np.cos(np.deg2rad(angles)), np.sin(np.deg2rad(angles))
    offsets = np.arange(0.12, 2.4, 0.035)[None, :, None]
    along_edge = np.arange(-1.8, 1.81, 0.055)[None, None, :]

    def along_line(image: np.ndarray, shift: float) -> np.ndarray:
        sx = np.rint(cx + radius * ((offsets + shift) * nx - along_edge * ny)).astype(int)
        sy = np.rint(cy + radius * ((offsets + shift) * ny + along_edge * nx)).astype(int)
        valid = (sx >= 0) & (sx < width) & (sy >= 0) & (sy < height)
        return np.where(valid, image[np.clip(sy, 0, height - 1), np.clip(sx, 0, width - 1)], 0)

    # Match the dark edge, the colored face beside it, and the less saturated
    # background beyond the face. A single strong image edge is insufficient.
    edge = along_line(green, 0)
    outside_edge = along_line(green, 0.08)
    face = along_line(chroma, 0.12)
    background = along_line(chroma, 0.28)
    support = (outside_edge - edge > 8) & (face - background > 10) & (background > 11) & (face > 43)
    counts = np.count_nonzero(support, axis=2)
    i, j = np.unravel_index(np.argmax(counts), counts.shape)
    if counts[i, j] * 0.055 < 1.45:
        return None
    tangent = along_edge[0, 0, support[i, j]]
    nearest = float(np.min(abs(tangent)))
    if nearest > 0.42:
        return None
    projection = ((vx - cx) * nx[i, 0, 0] + (vy - cy) * ny[i, 0, 0]) / radius
    contour_reach = float(np.percentile(projection, 99))
    edge_reach = float(np.hypot(offsets[0, j, 0], nearest))
    normal = np.array([nx[i, 0, 0], ny[i, 0, 0]])
    along = np.array([-normal[1], normal[0]])
    samples = (np.array([cx, cy]) + radius * (offsets[0, j, 0] * normal + tangent[:, None] * along))
    edge_box = _screen_box(np.vstack((samples - 2, samples + 2)), width, height)
    return BladePosition(float(angles[i, 0, 0]), edge_reach - contour_reach, edge_box, radius)


def _outline_projection(
    luminance: np.ndarray, center: np.ndarray, radius: float, normal: np.ndarray,
) -> float | None:
    """Locate coherent outward edge steps on parallel rays toward the blade."""
    height, width = luminance.shape
    tangent = np.array([-normal[1], normal[0]])
    along = np.arange(-1.2, 1.21, 0.1)[:, None, None] * tangent
    depth = np.arange(0.52, 1.90, 0.025)
    grid = center + radius * (along + depth[None, :, None] * normal)

    def sample(shift: float) -> np.ndarray:
        x, y = np.rint(grid + shift * radius * normal).astype(int).transpose(2, 0, 1)
        return luminance[np.clip(y, 0, height - 1), np.clip(x, 0, width - 1)]

    delta = (sample(0.05) + sample(0.10) - sample(-0.05) - sample(-0.10)) / 2
    strongest = np.argmax(delta, axis=1)
    keep = (strongest > 0) & (strongest < len(depth) - 1) & (delta[np.arange(len(strongest)), strongest] > 34)
    if np.count_nonzero(keep) < 6:
        return None
    return float(np.percentile(depth[strongest[keep]], 80))


def measure_contour_blade_position(
    frame: RgbFrame, reference: RgbFrame, box: tuple[int, int, int, int],
) -> BladePosition | None:
    """Estimate the blade against a short-lived, hue-independent workpiece outline."""
    width, height, pixels = frame
    prior_width, prior_height, prior_pixels = reference
    if (width, height) != (prior_width, prior_height) or width <= 0 or height <= 0:
        return None
    if len(pixels) != width * height * 3 or len(prior_pixels) != len(pixels):
        return None
    left, top, right, bottom = box
    x0, x1 = left * width / 1000, right * width / 1000
    y0, y1 = top * height / 1000, bottom * height / 1000
    radius = min(x1 - x0, y1 - y0) / 2
    if radius < 20:
        return None
    center = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    x_start, x_end = max(0, int(center[0] - 4.5 * radius)), min(width, int(center[0] + 4.5 * radius))
    y_start, y_end = max(0, int(center[1] - 1.7 * radius)), min(height, int(center[1] + 1.7 * radius))
    shape = (height, width, 3)
    prior = np.frombuffer(prior_pixels, dtype=np.uint8).reshape(shape)
    current = np.frombuffer(pixels, dtype=np.uint8).reshape(shape)[y_start:y_end, x_start:x_end]
    previous = prior[y_start:y_end, x_start:x_end]
    peak = current.max(axis=2).astype(np.int16)
    chroma = peak - current.min(axis=2)
    old_chroma = previous.max(axis=2) - previous.min(axis=2)
    ys, xs = np.nonzero((chroma > 125) & (chroma > 0.70 * peak) & (chroma - old_chroma > 12))
    if len(xs) < radius * 4:
        return None
    points = np.column_stack((xs + x_start, ys + y_start)) - center
    variances, axes = np.linalg.eigh(np.cov(points.T))
    if variances[1] < 5 * variances[0]:
        return None
    normal = axes[:, 0]
    if points.mean(axis=0) @ normal < 0:
        normal = -normal
    # A blade lying entirely to one side has no supported segment at the workpiece.
    if np.min(abs(points @ axes[:, 1])) > 0.8 * radius:
        return None
    outline = _outline_projection(prior.mean(axis=2), center, radius, normal)
    if outline is None:
        return None
    # Use the far side of the blade face. Projected overlap by its leading edge
    # alone can be caused by a blade tilted toward the camera during approach.
    edge = float(np.percentile(points @ normal, 95)) / radius
    return BladePosition(
        float(np.rad2deg(np.arctan2(normal[1], normal[0]))), edge - outline,
        _screen_box(points + center, width, height), radius,
    )


def verify_contour_entry(
    early: tuple[float, RgbFrame, Box, BladePosition], late: tuple[float, RgbFrame, Box, BladePosition],
) -> CutEntry | None:
    """Check camera and workpiece continuity for a measured contour crossing."""
    before, first, food_before, blade_before = early
    after, second, food_after, blade_after = late
    if blade_before.edge_box is None or blade_after.edge_box is None or first[:2] != second[:2]:
        return None
    width, height, _ = first
    scale = np.array([width, height, width, height]) / 1000
    fb, fa = np.asarray(food_before) * scale, np.asarray(food_after) * scale
    kb, ka = np.asarray(blade_before.edge_box) * scale, np.asarray(blade_after.edge_box) * scale
    regions = np.vstack((fb, fa, kb, ka))
    low = np.maximum(np.floor(regions[:, :2].min(axis=0) - 20).astype(int), 0)
    high = np.minimum(np.ceil(regions[:, 2:].max(axis=0) + 20).astype(int), (width, height))
    x, y, right, bottom = map(int, np.r_[low, high])
    alignment = _background_alignment([(before, first), (after, second)], (x, y, right, bottom))
    if alignment is None:
        return None
    fit = alignment[after]
    previous = _pixels(first)[y:bottom, x:right]
    current = cv2.warpAffine(_pixels(second), fit, (width, height),
                             flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)[y:bottom, x:right]
    focus = tuple(map(int, np.rint(fb - np.tile(low, 2))))
    fx, fy, fr, fb = focus
    silhouette = np.zeros(previous.shape[:2], np.uint8)
    silhouette[fy:fb, fx:fr] = 1
    blade_points = np.rint(_corners(kb) - low).astype(int)
    fixed = _fixed_workpiece(previous, current, silhouette, blade_points, blade_before.radius * 2,
                             shape_limit=0.07)
    if fixed is None:
        # A largely smooth workpiece can lack corners even when its visible
        # surface remains in place. Compare only pixels away from the blade.
        keep = silhouette.astype(bool)
        lx, ly = np.maximum(blade_points.min(axis=0) - 5, 0)
        hx, hy = blade_points.max(axis=0) + 6
        keep[ly:hy, lx:hx] = False
        if np.count_nonzero(keep) < 0.30 * (fr - fx) * (fb - fy):
            return None
        difference = np.max(abs(previous[keep].astype(np.int16) - current[keep]), axis=1)
        if np.mean(difference < 20) < 0.65:
            return None
    images = []
    for crop in (previous, current):
        image = cv2.resize(crop, (448, round(448 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_CUBIC)
        ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        if not ok:
            return None
        images.append(encoded.tobytes())
    center = np.array([width, height]) / 2
    camera_motion = float(np.linalg.norm(_project(fit, center) - center))
    travel = blade_before.gap * blade_before.radius - blade_after.gap * blade_after.radius
    return CutEntry(before, after, food_before, food_after, blade_before.edge_box, blade_after.edge_box,
                    camera_motion, travel, (images[0], images[1]))


def first_contact(
    samples: list[tuple[float, BladePosition | None]], *, max_span: float = 0.085,
) -> ActionBoundary | None:
    """Bracket a contact candidate with visible separation and continued entry."""
    for index, ((before, clear), (contact, tangent)) in enumerate(pairwise(samples)):
        if clear is None or tangent is None or not before < contact < before + max_span:
            continue
        turn = abs((clear.normal_degrees - tangent.normal_degrees + 180) % 360 - 180)
        if turn > 18 or clear.gap < 0.12 or not -0.16 <= tangent.gap <= 0.09:
            continue
        previous_time, previous = contact, tangent
        for after, crossing in samples[index + 2:index + 4]:
            if crossing is None or not previous_time < after <= before + max_span:
                break
            turn = abs((previous.normal_degrees - crossing.normal_degrees + 180) % 360 - 180)
            if turn > 18 or crossing.gap >= previous.gap:
                break
            if crossing.gap <= min(-0.20, tangent.gap - 0.08):
                return {
                    "before": before,
                    "after": after,
                    "evidence": (
                        f"Measured blade-to-contour gaps (workpiece radii): separated {clear.gap:+.2f}, "
                        f"contact candidate {tangent.gap:+.2f} at {contact:.3f}s, "
                        f"continued entry {crossing.gap:+.2f}."
                    ),
                }
            previous_time, previous = after, crossing
    return None


@dataclass(frozen=True)
class _PiecePosition:
    center: tuple[float, float]
    gap: float
    area: int


def _visible_piece(
    image: np.ndarray, baseline: np.ndarray, center: np.ndarray, radius: float,
) -> _PiecePosition | None:
    """Find a new compact cut face beyond the blade with board visible beside it."""
    y, x = np.ogrid[:image.shape[0], :image.shape[1]]
    dx, dy = x - center[0], y - center[1]
    high, low = image.max(axis=2), image.min(axis=2)
    chroma = high - low
    blade = (chroma > 145) & (chroma > 0.70 * high) & (abs(dx) < 3.2 * radius) & (abs(dy) < 1.7 * radius)
    ys, xs = np.nonzero(blade)
    if len(xs) < 4 * radius:
        return None
    points = np.column_stack((xs, ys)) - center
    variances, axes = np.linalg.eigh(np.cov(points.T))
    if variances[1] < 5 * variances[0]:
        return None
    normal, tangent = axes[:, 0], axes[:, 1]
    if points.mean(axis=0) @ normal < 0:
        normal = -normal
    edge = np.percentile(points @ normal, 95)
    away = dx * normal[0] + dy * normal[1] - edge
    along = dx * tangent[0] + dy * tangent[1]
    old_high, old_low = baseline.max(axis=2), baseline.min(axis=2)
    face = (
        (away > 1) & (away < radius) & (abs(along - points.mean(axis=0) @ tangent) < 1.05 * radius)
        & (low - old_low > 22) & (old_high - old_low - chroma > 22)
    )
    ys, xs = np.nonzero(face)
    area = len(xs)
    if area < 0.08 * radius ** 2 or area < 0.25 * (np.ptp(xs) + 1) * (np.ptp(ys) + 1):
        return None
    gap = float(np.percentile(away[face], 10))
    if gap < 0.10 * radius:
        return None
    left, right = np.percentile(along[face], (10, 90))
    band = (away > 1) & (away < gap - 1) & (along >= left) & (along <= right)
    if np.count_nonzero(band) < 0.03 * radius ** 2:
        return None
    # Compare channel ratios so the blade's shadow can darken the board
    # without making the visible gap look like an attached part of the slice.
    colors = image[band] / np.maximum(high[band, None], 1)
    old_colors = baseline[band] / np.maximum(old_high[band, None], 1)
    if np.mean(np.max(abs(colors - old_colors), axis=1) < 0.14) < 0.15:
        return None
    return _PiecePosition((float(xs.mean() - center[0]), float(ys.mean() - center[1])), gap, area)


def first_piece_separation(
    frames: list[tuple[float, RgbFrame, tuple[int, int, int, int]]],
) -> ActionBoundary | None:
    """Confirm the earliest visible gap with motion of the same piece in the next frame."""
    if len(frames) < 3:
        return None
    width, height, initial = frames[0][1]
    if width <= 0 or height <= 0 or len(initial) != width * height * 3:
        return None
    shape = (height, width, 3)
    baseline = np.frombuffer(initial, dtype=np.uint8).reshape(shape).astype(np.int16)
    observations = []
    for pts, (w, h, pixels), (left, top, right, bottom) in frames:
        if (w, h) != (width, height) or len(pixels) != len(initial):
            return None
        x0, x1, y0, y1 = left * w / 1000, right * w / 1000, top * h / 1000, bottom * h / 1000
        radius = min(x1 - x0, y1 - y0) / 2
        if radius < 20:
            return None
        center = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
        image = np.frombuffer(pixels, dtype=np.uint8).reshape(shape).astype(np.int16)
        position = _visible_piece(image, baseline, center, radius)
        observations.append((pts, position, image, center, radius))
    for before, first, following in zip(observations, observations[1:], observations[2:]):
        time, piece, image, center, radius = first
        later, moved, comparison, _, _ = following
        if before[1] is not None or piece is None or moved is None:
            continue
        if not (0 < time - before[0] <= 0.05 and 0 < later - time <= 0.05):
            continue
        travel = float(np.linalg.norm(np.subtract(moved.center, piece.center)))
        if not (0.10 * radius <= travel <= 0.65 * radius and 0.3 <= moved.area / piece.area <= 3):
            continue
        x, y = map(int, center)
        margin = max(1, int(0.35 * radius))
        core = (slice(max(0, y - margin), y + margin), slice(max(0, x - margin), x + margin))
        if np.mean(abs(image[core] - comparison[core])) <= 12:
            return {
                "before": before[0],
                "after": time,
                "evidence": (
                    f"Visible board gap at the first separate cut face ({piece.gap:.1f}px). "
                    f"The same piece moves {travel:.1f}px relative to the held workpiece by {later:.3f}s."
                ),
            }
    return None
