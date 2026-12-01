"""Measure a local, persistent picture change on the tracked workpiece."""
from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import pairwise
from math import isfinite

import cv2
import numpy as np

from .motion import Box, RgbFrame, _flow_points, pixels


@dataclass(frozen=True)
class SurfaceFrame:
    frame: RgbFrame
    workpiece: Box
    tool: Box
    point: tuple[int, int]


@dataclass(frozen=True)
class SurfaceChange:
    radius_px: int
    changed_pixels: int
    compared_pixels: int
    changed_fraction: float
    surrounding_fraction: float
    alignment_offsets: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class _Surface:
    image: np.ndarray
    visible: np.ndarray
    point: np.ndarray
    size: float
    points: np.ndarray
    descriptors: np.ndarray | None


def _surface_pixels(frame: SurfaceFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    image = pixels(frame.frame)
    height, width = image.shape[:2]
    scale = np.asarray((width, height) * 2) / 1000
    left, top, right, bottom = np.rint(np.asarray(frame.workpiece) * scale).astype(int)
    visible = np.zeros((height, width), np.uint8)
    visible[top:bottom, left:right] = 255
    tool = np.rint(np.asarray(frame.tool) * scale).astype(int) + (-4, -4, 4, 4)
    x0, y0, x1, y1 = np.clip(tool, 0, (width, height) * 2)
    visible[y0:y1, x0:x1] = 0
    point = np.rint(np.asarray(frame.point) * scale[:2]).astype(int)
    size = float(min(right - left, bottom - top))
    return image, visible, point, size


def _prepare(frame: SurfaceFrame, sift: cv2.SIFT) -> _Surface:
    image, visible, point, size = _surface_pixels(frame)
    landmarks = visible.copy()
    cv2.circle(landmarks, tuple(point), max(8, round(.09 * size)), 0, -1)
    locations, descriptors = sift.detectAndCompute(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), landmarks)
    return _Surface(image, visible, point, size, np.float32([location.pt for location in locations]), descriptors)


def _aligned(first: _Surface, reference: _Surface) -> tuple[np.ndarray, np.ndarray] | None:
    if first.descriptors is None or reference.descriptors is None:
        return None
    if min(len(first.descriptors), len(reference.descriptors)) < 10:
        return None
    matcher = cv2.BFMatcher()

    def nearest(source: np.ndarray, destination: np.ndarray) -> dict[int, int]:
        return {best.queryIdx: best.trainIdx for best, second in matcher.knnMatch(source, destination, k=2)
                if best.distance < .76 * second.distance}

    forward = nearest(first.descriptors, reference.descriptors)
    reverse = nearest(reference.descriptors, first.descriptors)
    matched = [(source, target) for source, target in forward.items() if reverse.get(target) == source]
    if len(matched) < 10:
        return None
    indices, targets = zip(*matched, strict=True)
    candidates = reference.points[list(targets)]
    local = np.linalg.norm(candidates - reference.point, axis=1) <= .60 * reference.size
    candidates = candidates[local]
    if len(candidates) < 10:
        return None
    transform, inliers = cv2.estimateAffine2D(first.points[list(indices)][local], candidates, method=cv2.RANSAC,
                                              ransacReprojThreshold=1.75)
    if transform is None or inliers is None:
        return None
    supported = candidates[inliers.ravel().astype(bool)]
    if len(supported) < max(10, .55 * len(candidates)):
        return None
    major, minor = np.linalg.svd(transform[:, :2], compute_uv=False)
    if not .68 <= minor <= major <= 1.45 or major > 1.25 * minor or np.linalg.det(transform[:, :2]) <= 0:
        return None
    hull = cv2.convexHull(supported)
    if cv2.pointPolygonTest(hull, tuple(map(float, reference.point)), True) < -.04 * reference.size:
        return None
    return _warp_surface(first, reference, transform)


def _warp_surface(
    first: _Surface, reference: _Surface, transform: np.ndarray,
) -> tuple[np.ndarray, np.ndarray] | None:
    dimensions = reference.image.shape[1::-1]
    warped = cv2.warpAffine(first.image, transform, dimensions)
    visible = cv2.warpAffine(first.visible, transform, dimensions)
    return (warped, visible) if _nearby_texture_agrees(warped, visible, reference) else None


def _nearby_texture_agrees(warped: np.ndarray, visible: np.ndarray, reference: _Surface) -> bool:
    before, after = (cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) for image in (warped, reference.image))
    valid = (visible == 255) & (reference.visible == 255)
    height, width = after.shape
    x, y = reference.point
    half = max(4, round(.025 * reference.size))
    radius = round(.275 * reference.size)
    use = 0
    matched = []
    for row in range(max(half, y - radius), min(y + radius + 1, height - half), 2 * half):
        for col in range(max(half, x - radius), min(x + radius + 1, width - half), 2 * half):
            if not .13 * reference.size <= np.hypot(row - y, col - x) <= radius:
                continue
            tile = np.s_[row - half:row + half, col - half:col + half]
            if not valid[tile].all() or min(before[tile].std(), after[tile].std()) < 2.5:
                continue
            use += 1
            if cv2.matchTemplate(before[tile], after[tile], cv2.TM_CCOEFF_NORMED)[0, 0] >= .73:
                matched.append((row, col))
    return len(matched) >= max(6, .60 * use) and bool(np.min(np.ptp(matched, axis=0)) >= 4 * half)


def measure_workpiece_change(before: SurfaceFrame, changed: SurfaceFrame, retained: SurfaceFrame) -> SurfaceChange | None:
    """Require a localized difference to be visible in two independently aligned frames."""
    result = _measure_at_point(before, changed, retained)
    if result is not None:
        return result
    # A contact point has finite precision. Recheck small opposing offsets
    # together so a lone nearby change cannot substitute for the named point.
    x, y = changed.point
    left, top, right, bottom = changed.workpiece
    width, height, _ = changed.frame
    for offsets in (((-8, 0), (8, 0)), ((0, -8), (0, 8))):
        if any(not (left <= x + dx <= right and top <= y + dy <= bottom) for dx, dy in offsets):
            continue
        candidates = [_measure_at_point(before, replace(changed, point=(x + dx, y + dy)), retained)
                      for dx, dy in offsets]
        first, second = candidates
        if first is None or second is None:
            continue
        required = max(abs(dx) * width + abs(dy) * height for dx, dy in offsets) / 1000
        if min(first.radius_px, second.radius_px) >= required:
            conservative = min((first, second), key=lambda item: item.changed_fraction - item.surrounding_fraction)
            return replace(conservative, alignment_offsets=offsets)
    return None


def _surface_step(
    prior: tuple[np.ndarray, np.ndarray, float], current: tuple[np.ndarray, np.ndarray, float],
    *, anchor: np.ndarray | None = None,
) -> np.ndarray | None:
    old, old_mask, size = prior
    new, new_mask, _ = current
    corners = cv2.goodFeaturesToTrack(old, 160, .012, 4, mask=old_mask)
    if corners is None or len(corners) < 15 or (flow := _flow_points(old, new, corners)) is None:
        return None
    tracked, valid = flow
    indices = np.flatnonzero(valid & np.isfinite(tracked).all(axis=1))
    x, y = np.rint(tracked[indices]).astype(int).T
    height, width = new.shape
    inside = (0 <= x) & (x < width) & (0 <= y) & (y < height)
    indices = indices[inside]
    indices = indices[new_mask[y[inside], x[inside]] == 255]
    if len(indices) < 15:
        return None
    origin = corners.reshape(-1, 2)[indices]
    transform, mask = cv2.estimateAffinePartial2D(origin, tracked[indices], method=cv2.RANSAC,
                                                  ransacReprojThreshold=1.5)
    if transform is None or mask is None or not .80 <= np.linalg.norm(transform[0, :2]) <= 1.25:
        return None
    fitted = origin[mask.ravel().astype(bool)]
    if len(fitted) < max(12, .60 * len(origin)) or min(np.ptp(fitted, axis=0)) < .28 * size:
        return None
    if anchor is not None and cv2.pointPolygonTest(cv2.convexHull(fitted), tuple(map(float, anchor)), False) < 0:
        return None
    return np.vstack((transform, [0., 0., 1.]))


def _registered_contact_point(contact: SurfaceFrame, witness: SurfaceFrame) -> tuple[int, int] | None:
    width, height, _ = witness.frame
    if contact.frame[:2] != (width, height):
        return None
    old, old_mask, anchor, old_size = _surface_pixels(contact)
    new, new_mask, _, new_size = _surface_pixels(witness)
    transform = _surface_step((cv2.cvtColor(old, cv2.COLOR_RGB2GRAY), old_mask, old_size),
                              (cv2.cvtColor(new, cv2.COLOR_RGB2GRAY), new_mask, new_size), anchor=anchor)
    if transform is None:
        return None
    position = transform[:2] @ np.r_[anchor, 1]
    x, y = (round(value * 1000 / scale) for value, scale in zip(position, (width, height), strict=True))
    left, top, right, bottom = witness.workpiece
    return (x, y) if left <= x <= right and top <= y <= bottom else None


def workpiece_contact_visibility(contact: SurfaceFrame, witness: SurfaceFrame) -> float:
    """Estimate visible area to decide whether another witness is worth reviewing."""
    point = _registered_contact_point(contact, witness) or contact.point
    _, mask, (x, y), size = _surface_pixels(replace(witness, point=point))
    rows, cols = np.ogrid[:mask.shape[0], :mask.shape[1]]
    disk = (rows - y) ** 2 + (cols - x) ** 2 <= max(1, .065 * size) ** 2
    return float(np.count_nonzero(mask[disk]) / max(1, np.count_nonzero(disk)))


def measure_contact_anchored_workpiece_change(
    contact: SurfaceFrame, before: SurfaceFrame, changed: SurfaceFrame, retained: SurfaceFrame,
) -> tuple[SurfaceChange, tuple[int, int]] | None:
    """Follow the contact locus to an exposed comparison frame before measuring persistence."""
    point = _registered_contact_point(contact, changed)
    if point is None:
        return None
    change = measure_workpiece_change(before, replace(changed, point=point), retained)
    return (change, point) if change is not None else None


def measure_tracked_workpiece_change(
    witnesses: tuple[tuple[float, SurfaceFrame], tuple[float, SurfaceFrame], tuple[float, SurfaceFrame]],
    samples: list[tuple[float, RgbFrame]],
) -> SurfaceChange | None:
    """Register neighboring pictures to compare three independently localized views."""
    (start, before), (middle, changed), (end, retained) = witnesses
    if not (all(map(isfinite, (start, middle, end))) and start < middle < end):
        return None
    by_time = {time: frame for time, frame in samples if start < time < end}
    by_time.update((time, frame.frame) for time, frame in witnesses)
    times = sorted(by_time)
    if (not (any(start < time < middle for time in times) and any(middle < time < end for time in times))
            or any(b - a > .201 for a, b in pairwise(times))):
        return None
    width, height, _ = changed.frame
    if any(frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for frame in by_time.values()):
        return None

    # Interpolated boxes only exclude foreground while fitting intervening
    # transforms. Pixel changes use the original boxes on the three witnesses.
    def surface(time: float) -> tuple[np.ndarray, np.ndarray, float]:
        if time <= middle:
            low, high, ratio = before, changed, (time - start) / (middle - start)
        else:
            low, high, ratio = changed, retained, (time - middle) / (end - middle)

        def blend(a: Box, b: Box) -> Box:
            left, top, right, bottom = (round(x + ratio * (y - x)) for x, y in zip(a, b, strict=True))
            return left, top, right, bottom

        frame = SurfaceFrame(by_time[time], blend(low.workpiece, high.workpiece), blend(low.tool, high.tool),
                             changed.point)
        image, visible, _, size = _surface_pixels(frame)
        return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), visible, size

    transform = np.eye(3)
    baseline = None
    previous = surface(start)
    for time in times[1:]:
        current = surface(time)
        if (step := _surface_step(previous, current)) is None:
            return None
        transform = step @ transform
        previous = current
        if time == middle:
            baseline = transform
    if baseline is None:
        return None
    reverse = baseline @ np.linalg.inv(transform)
    if any(not .68 <= np.linalg.norm(mapping[0, :2]) <= 1.45 for mapping in (baseline, reverse)):
        return None
    return _measure_at_point(before, changed, retained, transforms=(baseline[:2], reverse[:2]))


def _measure_at_point(
    before: SurfaceFrame, changed: SurfaceFrame, retained: SurfaceFrame, *,
    transforms: tuple[np.ndarray, np.ndarray] | None = None,
) -> SurfaceChange | None:
    width, height, _ = changed.frame
    frames = (before, changed, retained)
    if any(frame.frame[:2] != (width, height) or len(frame.frame[2]) != width * height * 3 for frame in frames):
        return None
    sift = cv2.SIFT_create(contrastThreshold=.016)
    earlier, reference, later = (_prepare(frame, sift) for frame in frames)
    if reference.size < 48:
        return None
    if transforms is None:
        first, last = _aligned(earlier, reference), _aligned(later, reference)
    else:
        first, last = (_warp_surface(frame, reference, transform)
                       for frame, transform in zip((earlier, later), transforms, strict=True))
    if first is None or last is None:
        return None
    y, x = np.ogrid[:height, :width]
    distance = np.hypot(x - reference.point[0], y - reference.point[1])
    valid = (first[1] == 255) & (last[1] == 255) & (reference.visible == 255)
    outer = (distance > .14 * reference.size) & (distance <= .37 * reference.size) & valid
    if np.count_nonzero(outer) < 60:
        return None
    initial, current, final = (cv2.cvtColor(frame, cv2.COLOR_RGB2LAB).astype(np.float32)
                               for frame in (first[0], reference.image, last[0]))

    def corrected(delta: np.ndarray) -> np.ndarray:
        return np.linalg.norm(delta - np.median(delta[outer], axis=0), axis=2)

    stable = np.minimum(corrected(current - initial), corrected(final - initial))
    drift = corrected(final - current)
    difference = stable > max(14, np.quantile(stable[outer], .90) + 5)
    persistent = difference & (drift < max(11, np.quantile(drift[outer], .90) + 3))
    surrounding = float(persistent[outer].mean())
    for fraction in (.06, .10, .14):
        radius = round(fraction * reference.size)
        patch = (distance <= radius) & valid
        supported = int(np.count_nonzero(patch))
        if supported < 35:
            continue
        count = int(np.count_nonzero(persistent & patch))
        proportion = count / supported
        if count >= 14 and proportion >= max(.08, surrounding + .05):
            return SurfaceChange(radius, count, supported, round(proportion, 4), round(surrounding, 4))
    return None
