"""Pixel tracks shared by general subject motion and blade geometry."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, pairwise
from math import ceil

import cv2
import numpy as np

from ..domain.models import FrameArrival, FrameEdge, FrameExitEvidence, MotionEvidence

RgbFrame = tuple[int, int, bytes]
Box = tuple[int, int, int, int]


def pixels(frame: RgbFrame) -> np.ndarray:
    width, height, data = frame
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def project(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    return points @ matrix[:, :2].T + matrix[:, 2]


def _flow_points(old: np.ndarray, new: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    points = points.reshape(-1, 1, 2)
    options = {"winSize": (19, 19), "maxLevel": 3}
    following, status, _ = cv2.calcOpticalFlowPyrLK(old, new, points, None, **options)
    if following is None:
        return None
    reverse, back_status, _ = cv2.calcOpticalFlowPyrLK(new, old, following, None, **options)
    if reverse is None:
        return None
    keep = (status.ravel() != 0) & (back_status.ravel() != 0)
    keep &= np.linalg.norm((points - reverse).reshape(-1, 2), axis=1) < 1.5
    return following.reshape(-1, 2), keep


@dataclass
class MotionTrack:
    reference: np.ndarray
    points: np.ndarray

    def advance(
        self, old: np.ndarray, new: np.ndarray, *, minimum: int, minimum_fraction: float = 0.30,
    ) -> np.ndarray | None:
        if len(self.points) < minimum or (flow := _flow_points(old, new, self.points)) is None:
            return None
        following, keep = flow
        self.points = following[keep]
        self.reference = self.reference[keep]
        return _fit_similarity(
            self.reference, self.points, minimum=minimum, minimum_fraction=minimum_fraction,
        )


def _fit_similarity(
    reference: np.ndarray, observed: np.ndarray, *, minimum: int, minimum_fraction: float = 0.50,
) -> np.ndarray | None:
    if len(reference) < minimum:
        return None
    matrix, inliers = cv2.estimateAffinePartial2D(
        reference, observed, method=cv2.RANSAC, ransacReprojThreshold=2.0,
    )
    if matrix is None or inliers.sum() < max(minimum, minimum_fraction * len(reference)):
        return None
    if not 0.68 <= np.linalg.norm(matrix[0, :2]) <= 1.45:
        return None
    return matrix


def track_entity_box(frames: list[RgbFrame], box: Box) -> Box | None:
    """Carry a localized box through consecutive pictures using its own features."""
    if len(frames) < 4 or not _valid_edge_frames(frames):
        return None
    gray = [cv2.cvtColor(pixels(frame), cv2.COLOR_RGB2GRAY) for frame in frames]
    height, width = gray[0].shape
    scale = np.asarray((width, height)) / 1000
    corners = np.float32(((box[0], box[1]), (box[0], box[3]), (box[2], box[1]), (box[2], box[3]))) * scale
    low, high = corners.min(axis=0), corners.max(axis=0)
    size = high - low
    if min(size) < 12:
        return None
    x0, y0, x1, y1 = np.rint(np.r_[low, high]).astype(int)
    mask = np.zeros_like(gray[0])
    mask[y0:y1, x0:x1] = 255
    seeds = cv2.goodFeaturesToTrack(gray[0], 60, .018, 4, mask=mask)
    if seeds is None:
        return None
    origin = current = seeds.reshape(-1, 2)
    for previous, picture in pairwise(gray):
        if len(current) < 6 or (flow := _flow_points(previous, picture, current)) is None:
            return None
        current, valid = flow
        origin, current = origin[valid], current[valid]
    if len(current) < 6:
        return None
    matrix, mask = cv2.estimateAffinePartial2D(origin, current, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if matrix is None or mask is None or not .68 <= np.linalg.norm(matrix[0, :2]) <= 1.45:
        return None
    supported = origin[mask.ravel().astype(bool)]
    if len(supported) < max(6, .65 * len(origin)) or np.any(np.ptp(supported, axis=0) < .35 * size):
        return None
    projected = project(matrix, corners) / scale
    x0, y0, x1, y1 = np.clip(np.rint(np.r_[projected.min(axis=0), projected.max(axis=0)]), 0, 1000)
    return (int(x0), int(y0), int(x1), int(y1)) if x0 < x1 and y0 < y1 else None


def _background_consensus(
    reference: np.ndarray, observed: np.ndarray, center: np.ndarray, size: np.ndarray,
) -> np.ndarray | None:
    pooled = _fit_similarity(reference, observed, minimum=12)
    quadrants = (reference[:, 0] > center[0]).astype(int) + 2 * (reference[:, 1] > center[1])
    regions = []
    for quadrant in range(4):
        inside = quadrants == quadrant
        if (matrix := _fit_similarity(reference[inside], observed[inside], minimum=6)) is not None:
            regions.append((quadrant, matrix))
    if pooled is not None and len(regions) < 4:
        return pooled

    # Compare the estimated motion where the subject lies, so distant
    # correspondences cannot settle the choice through extrapolation alone.
    probes = center + np.array(((0, 0), (.25, 0), (-.25, 0), (0, .25), (0, -.25))) * size

    def agrees(first: np.ndarray, second: np.ndarray) -> bool:
        return bool(np.max(np.linalg.norm(project(first, probes) - project(second, probes), axis=1)) <= 3)

    candidates = []
    for (first_region, first), (second_region, second) in combinations(regions, 2):
        if not agrees(first, second):
            continue
        selected = (quadrants == first_region) | (quadrants == second_region)
        combined = _fit_similarity(reference[selected], observed[selected], minimum=12)
        if combined is not None and agrees(combined, first) and agrees(combined, second):
            candidates.append(combined)
    if not candidates or any(not agrees(candidates[0], matrix) for matrix in candidates[1:]):
        return None
    if pooled is not None and sum(agrees(pooled, matrix) for _, matrix in regions) >= 2 and agrees(pooled, candidates[0]):
        return pooled
    return candidates[0]


def _local_background(old: np.ndarray, new: np.ndarray, box: np.ndarray, size: np.ndarray) -> np.ndarray | None:
    height, width = old.shape
    limit = (width, height, width, height)
    outer = box + np.r_[-0.85 * size, 0.85 * size]
    inner = box + (-8, -8, 8, 8)
    left, top, right, bottom = np.clip(np.rint(outer), 0, limit).astype(int)
    x0, y0, x1, y1 = np.clip(np.rint(inner), 0, limit).astype(int)
    mask = np.zeros(old.shape, np.uint8)
    mask[top:bottom, left:right] = 255
    mask[y0:y1, x0:x1] = 0
    points = cv2.goodFeaturesToTrack(old, 160, 0.01, 4, mask=mask)
    if points is None or len(points) < 12:
        return None
    reference = points.reshape(-1, 2)
    flow = _flow_points(old, new, reference)
    if flow is None:
        return None
    following, keep = flow
    center = (box[:2] + box[2:]) / 2
    return _background_consensus(reference[keep], following[keep], center, size)


def _same_patch(old: np.ndarray, new: np.ndarray, before: np.ndarray, after: np.ndarray) -> bool:
    first = cv2.getRectSubPix(old, (9, 9), tuple(map(float, before)))
    second = cv2.getRectSubPix(new, (9, 9), tuple(map(float, after)))
    return float(cv2.matchTemplate(second, first, cv2.TM_CCOEFF_NORMED)[0, 0]) >= 0.55


def outgoing_frame_edge(previous: Box, current: Box) -> FrameEdge | None:
    """Identify a retreating clipped footprint on the dominant motion axis."""
    left, top, right, bottom = current
    previous_left, previous_top, previous_right, previous_bottom = previous
    dx = (left + right - previous_left - previous_right) / 2
    dy = (top + bottom - previous_top - previous_bottom) / 2
    candidates: tuple[tuple[FrameEdge, float, float, float, float], ...] = (
        ("left", left, -dx, abs(dy), previous_right - right),
        ("right", 1000 - right, dx, abs(dy), left - previous_left),
        ("top", top, -dy, abs(dx), previous_bottom - bottom),
        ("bottom", 1000 - bottom, dy, abs(dx), top - previous_top),
    )
    for edge, distance, outward, sideways, retreat in candidates:
        if distance <= 24 and outward >= max(16, .75 * sideways) and retreat >= 40:
            return edge
    return None


def _edge_components(patch: np.ndarray, background: np.ndarray) -> tuple[int, int]:
    changed = np.uint8(cv2.absdiff(patch, background).max(axis=2) >= 28)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(changed)
    indices = np.unique(labels[:2])
    foreground = indices[indices != 0]
    if not len(foreground):
        return 0, 0
    label = foreground[np.argmax(stats[foreground, cv2.CC_STAT_AREA])]
    return int(stats[label, cv2.CC_STAT_AREA]), int(stats[label, cv2.CC_STAT_TOP] + stats[label, cv2.CC_STAT_HEIGHT])


def _strip_exits(strip: list[np.ndarray]) -> list[int]:
    """Find outward shrink followed by three frames of restored edge background."""
    minimum = max(60, round(.16 * np.prod(strip[0].shape[:2])))
    changes = []
    for stop in range(7, len(strip) - 2):
        background = np.median(strip[stop:stop + 3], axis=0).astype(np.uint8)
        if any(_edge_components(frame, background)[0] > 10 for frame in strip[stop:stop + 3]):
            continue
        early = [_edge_components(frame, background) for frame in strip[:3]]
        late = [_edge_components(frame, background) for frame in strip[stop - 2:stop]]
        if min(area for area, _ in early[:2]) < minimum or min(area for area, _ in late) < 15:
            continue
        if (max(depth for _, depth in late) <= .43 * max(depth for _, depth in early)
                and max(area for area, _ in late) <= .48 * max(area for area, _ in early)):
            changes.append(stop)
    return changes


def _edge_first(frame: np.ndarray, edge: FrameEdge) -> np.ndarray:
    if edge == "bottom":
        return frame[::-1]
    if edge == "left":
        return frame.transpose((1, 0, 2))
    if edge == "right":
        return frame[:, ::-1].transpose((1, 0, 2))
    return frame


def _edge_first_box(box: Box, edge: FrameEdge) -> Box:
    left, top, right, bottom = box
    if edge == "bottom":
        return left, 1000 - bottom, right, 1000 - top
    if edge == "left":
        return top, left, bottom, right
    if edge == "right":
        return top, 1000 - right, bottom, 1000 - left
    return box


def _valid_edge_frames(frames: list[RgbFrame]) -> bool:
    width, height, _ = frames[0]
    return width > 0 and height > 0 and all(
        frame[:2] == (width, height) and len(frame[2]) == width * height * 3 for frame in frames
    )


def measure_frame_exit(
    frames: list[tuple[float, RgbFrame]], anchor_box: Box, edge: FrameEdge,
) -> FrameExitEvidence | None:
    """Measure a known subject's exit using independent strips at a physical frame edge."""
    if len(frames) < 10 or any(not 0 < right[0] - left[0] <= .085 for left, right in pairwise(frames)):
        return None
    if not _valid_edge_frames([frame for _, frame in frames]):
        return None
    height, width = _edge_first(pixels(frames[0][1]), edge).shape[:2]
    first, near, last, depth = np.rint(
        np.array(_edge_first_box(anchor_box, edge)) * [width, height, width, height] / 1000
    ).astype(int)
    if depth - near < 20 or last - first < 24 or near > min(.05 * min(width, height), .22 * (depth - near)):
        return None
    images = [_edge_first(cv2.GaussianBlur(pixels(frame), (5, 5), 1), edge) for _, frame in frames]
    strip_width = max(24, round(.32 * (last - first)))
    offsets = set(np.linspace(first, last - strip_width, 6).round().astype(int))
    votes: dict[int, set[int]] = {}
    for offset in offsets:
        strip = [image[:depth + 4, offset:offset + strip_width] for image in images]
        for index in _strip_exits(strip):
            votes.setdefault(index, set()).add(offset)
    clusters = [
        (len(set().union(*(voters for other, voters in votes.items() if 0 <= frames[index][0] - frames[other][0] <= .085))),
         index) for index in votes
    ]
    support, index = max(clusters, default=(0, 0))
    if support < 2 or any(count == support and abs(frames[other][0] - frames[index][0]) > .085
                          for count, other in clusters):
        return None
    return {"edge": edge, "anchor": frames[0][0], "anchor_box": anchor_box,
            "before": frames[index - 1][0], "after": frames[index][0], "clear_at": frames[index + 2][0],
            "supporting_strips": support}


def _return_box(
    detected: tuple, described: np.ndarray, mask: np.ndarray, gray: np.ndarray, sift: cv2.SIFT,
    bounds: np.ndarray,
) -> tuple[np.ndarray, int] | None:
    features, descriptors = sift.detectAndCompute(gray, mask)
    if descriptors is None or len(descriptors) < 2:
        return None
    candidates = cv2.BFMatcher().knnMatch(described, descriptors, k=2)
    matches = [a for a, b in candidates if a.distance < .75 * b.distance]
    if len(matches) < 6:
        return None
    initial = np.float32([detected[match.queryIdx].pt for match in matches])
    current = np.float32([features[match.trainIdx].pt for match in matches])
    matrix, status = cv2.estimateAffinePartial2D(initial, current, method=cv2.RANSAC, ransacReprojThreshold=3)
    if matrix is None or status is None:
        return None
    inliers, = np.where(status.ravel())
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if (len({matches[index].trainIdx for index in inliers}) < 6 or len(inliers) < .55 * len(matches)
            or not .65 <= np.linalg.norm(matrix[0, :2]) <= 1.45):
        return None
    hull = cv2.convexHull(initial[inliers])
    if cv2.contourArea(hull) < .055 * height * width:
        return None
    corners = project(matrix, np.float32([[left, top], [left, bottom], [right, top], [right, bottom]]))
    low, high = corners.min(axis=0), corners.max(axis=0)
    if low[1] > .22 * height or high[1] < .55 * height:
        return None
    return np.r_[low, high], len(inliers)


def _connected_entry_box(mask: np.ndarray, target: np.ndarray) -> np.ndarray | None:
    """Locate the edge-connected foreground around an independently matched pose."""
    height, width = mask.shape
    left, _, right, bottom = target
    margin = .35 * (right - left)
    start, stop = max(0, round(left - margin)), min(width, round(right + margin))
    depth = min(height, round(bottom + .12 * bottom))
    if stop - start < 24 or depth < 20:
        return None
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask[:depth, start:stop])
    touching = np.unique(labels[:2])
    touching = touching[touching != 0]
    if not len(touching):
        return None
    x, y, w, h, _ = stats[touching[np.argmax(stats[touching, cv2.CC_STAT_AREA])]]
    overlap = min(start + x + w, right) - max(start + x, left)
    if overlap < .40 * (right - left) or h < .48 * bottom:
        return None
    return np.array([start + x, y, start + x + w, y + h])


def measure_frame_return(
    anchor: RgbFrame, cleared: list[RgbFrame], frames: list[tuple[float, RgbFrame]], anchor_box: Box, edge: FrameEdge,
) -> FrameArrival | None:
    """Require inward edge motion and geometrically matching foreground at multiple later PTS."""
    if len(cleared) < 3 or len(frames) < 12 or not _valid_edge_frames([anchor, *cleared, *(f for _, f in frames)]):
        return None
    original = _edge_first(pixels(anchor), edge)
    height, width = original.shape[:2]
    dims = np.array([width, height, width, height])
    bounds = np.rint(np.array(_edge_first_box(anchor_box, edge)) * dims / 1000).astype(int)
    left, top, right, bottom = bounds
    if right - left < 24 or bottom - top < 20:
        return None
    empty = np.median([_edge_first(pixels(frame), edge) for frame in cleared], axis=0).astype(np.uint8)
    strip_depth = min(height, round(1.45 * (bottom - top) + top + 10))
    # Fit only changes that leave background behind in the old and new view.
    reference = cv2.absdiff(original, empty).max(axis=2) >= 30
    mask = np.zeros((height, width), np.uint8)
    mask[top:bottom, left:right] = reference[top:bottom, left:right]
    sift = cv2.SIFT_create(contrastThreshold=.025)
    points, descriptors = sift.detectAndCompute(cv2.cvtColor(original, cv2.COLOR_RGB2GRAY), mask)
    if descriptors is None or len(points) < 6:
        return None
    background = np.median([_edge_first(pixels(frame), edge)[:strip_depth] for _, frame in frames[:5]],
                           axis=0).astype(np.uint8)
    poses = []
    for index, (time, frame) in enumerate(frames[9:], start=9):
        picture = _edge_first(pixels(frame), edge)
        active = np.uint8(cv2.absdiff(picture[:strip_depth], background).max(axis=2) >= 30)
        if not np.any(active[:2]):
            continue
        result = _return_box(points, descriptors, active, cv2.cvtColor(picture[:strip_depth], cv2.COLOR_RGB2GRAY),
                             sift, bounds)
        if result is None:
            continue
        target, support = result
        seed = _connected_entry_box(active, target)
        if seed is not None:
            poses.append((index, time, target, support, seed))
    if len(poses) < 2:
        return None

    def normalized(box: np.ndarray) -> Box:
        x0, y0, x1, y1 = np.clip(np.rint(box * 1000 / dims), 0, 1000).astype(int).tolist()
        # The right edge uses a transpose after reflection. Reverse that ordering.
        if edge == "right":
            return 1000 - y1, x0, 1000 - y0, x1
        return _edge_first_box((x0, y0, x1, y1), edge)

    votes: dict[tuple[float, float], list[tuple[FrameExitEvidence, float, np.ndarray, int]]] = {}
    for index, time, target, support, seed in poses:
        reversed_frames = [(-pts, frame) for pts, frame in reversed(frames[:index + 1])]
        crossing = measure_frame_exit(reversed_frames, normalized(seed), edge)
        if crossing is not None:
            bracket = -crossing["after"], -crossing["before"]
            votes.setdefault(bracket, []).append((crossing, time, target, support))
    supported = [(bracket, items) for bracket, items in sorted(votes.items()) if len(items) >= 2]
    if not supported or supported[-1][0][0] - supported[0][0][1] > .001:
        return None
    (before, after), items = supported[0]
    crossing, time, target, support = max(items, key=lambda item: item[3])
    return {"clear_before": -crossing["clear_at"], "before": before, "after": after,
            "verified_at": time, "verified_box": normalized(target), "supporting_strips": crossing["supporting_strips"],
            "matched_features": support}


def _edge_patch_shift(
    old: np.ndarray, new: np.ndarray, old_active: np.ndarray, new_active: np.ndarray, box: np.ndarray, size: int,
) -> np.ndarray | None:
    height, width = old_active.shape
    x0, y0, x1, y1 = box
    radius = max(9, round(.07 * max(x1 - x0, y1 - y0)))
    votes = []
    for y in range(max(0, y0), min(height, y1) - size + 1, size // 2):
        for x in range(max(0, x0), min(width, x1) - size + 1, size // 2):
            patch = old[y:y + size, x:x + size]
            if old_active[y:y + size, x:x + size].mean() < .70 or patch.std(axis=(0, 1)).mean() < 6:
                continue
            left, right = max(0, x - radius), min(width, x + size + radius)
            top, bottom = max(0, y - radius), min(height, y + size + radius)
            _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(
                new[top:bottom, left:right], patch, cv2.TM_CCOEFF_NORMED,
            ))
            nx, ny = left + dx, top + dy
            if score < .82 or ny - y > 2 or new_active[ny:ny + size, nx:nx + size].mean() < .65:
                continue
            _, back, _, (bx, by) = cv2.minMaxLoc(cv2.matchTemplate(
                old[top:bottom, left:right], new[ny:ny + size, nx:nx + size], cv2.TM_CCOEFF_NORMED,
            ))
            if back >= .82 and (left + bx - x) ** 2 + (top + by - y) ** 2 <= 4:
                votes.append((x, y, nx - x, ny - y))
    if len(votes) < 4:
        return None
    array = np.asarray(votes)
    shifts = array[:, 2:]
    neighbors = np.linalg.norm(shifts[:, None] - shifts[None, :], axis=2) <= 3
    support = array[neighbors[int(np.argmax(neighbors.sum(axis=1)))]]
    if len(support) < max(4, .55 * len(votes)) or np.ptp(support[:, 0]) < size or np.ptp(support[:, 1]) < size / 2:
        return None
    return np.rint(np.median(support[:, 2:], axis=0)).astype(int)


def earlier_frame_return_identity(
    frames: list[tuple[float, RgbFrame]], arrival: FrameArrival, edge: FrameEdge,
) -> list[tuple[float, Box]]:
    """Follow a verified edge pose backward through consecutive foreground patches."""
    return _track_edge_pose(
        frames, edge, clear_through=arrival["before"], start=arrival["after"],
        anchor_time=arrival["verified_at"], anchor_box=arrival["verified_box"], minimum_retraction=.15,
    )


def matches_frame_return_anchor(
    frames: list[tuple[float, RgbFrame]], arrival: FrameArrival, edge: FrameEdge, *, time: float, box: Box,
) -> bool:
    """Link the later analysis target to the measured return in the same source frame."""
    verified_at, verified_box = arrival["verified_at"], arrival["verified_box"]
    if not 0 <= time - verified_at <= .651:
        return False
    if time > verified_at:
        track = _track_edge_pose(
            frames, edge, clear_through=arrival["before"], start=verified_at, anchor_time=time, anchor_box=box,
        )
        matched = next((position for timestamp, position in track if timestamp == verified_at), None)
        if matched is None:
            return False
        box = matched
    left, top = max(box[0], verified_box[0]), max(box[1], verified_box[1])
    right, bottom = min(box[2], verified_box[2]), min(box[3], verified_box[3])
    intersection = max(0, right - left) * max(0, bottom - top)
    total_area = (box[2] - box[0]) * (box[3] - box[1]) + (
        verified_box[2] - verified_box[0]
    ) * (verified_box[3] - verified_box[1])
    return intersection > 0 and 3 * intersection >= total_area


def _track_edge_pose(
    frames: list[tuple[float, RgbFrame]], edge: FrameEdge, *, clear_through: float, start: float,
    anchor_time: float, anchor_box: Box, minimum_retraction: float | None = None,
) -> list[tuple[float, Box]]:
    cleared = [frame for time, frame in frames if time <= clear_through][:5]
    tail = [(time, frame) for time, frame in frames
            if max(start, anchor_time - .651) <= time <= anchor_time]
    if len(cleared) < 3 or len(tail) < 2 or tail[-1][0] != anchor_time:
        return []
    if not _valid_edge_frames([*cleared, *(frame for _, frame in tail)]):
        return []
    background = np.median([_edge_first(pixels(frame), edge) for frame in cleared], axis=0).astype(np.uint8)
    height, width = background.shape[:2]
    dims = np.array([width, height, width, height])
    box = np.rint(np.array(_edge_first_box(anchor_box, edge)) * dims / 1000).astype(int)
    box_width, box_depth = box[2] - box[0], box[3] - box[1]
    size = max(12, min(32, round(.13 * min(box_width, box_depth))))
    if box_width < 2 * size or box_depth < 2 * size:
        return []
    results = []
    initial_depth = box[3]
    old_time, old_frame = tail[-1]
    old = _edge_first(pixels(old_frame), edge)
    old_active = cv2.absdiff(old, background).max(axis=2) >= 30
    for time, frame in reversed(tail[:-1]):
        if not 0 < old_time - time <= .085:
            break
        new = _edge_first(pixels(frame), edge)
        new_active = cv2.absdiff(new, background).max(axis=2) >= 30
        shift = _edge_patch_shift(old, new, old_active, new_active, box, size)
        if shift is None:
            break
        box += np.tile(shift, 2)
        clipped = np.clip(box, 0, dims)
        if clipped[3] - clipped[1] < max(2 * size, .25 * box_depth):
            break
        if minimum_retraction is None or initial_depth - box[3] >= minimum_retraction * box_depth:
            x0, y0, x1, y1 = np.rint(clipped * 1000 / dims).astype(int).tolist()
            mapped = (1000 - y1, x0, 1000 - y0, x1) if edge == "right" else _edge_first_box((x0, y0, x1, y1), edge)
            results.append((time, mapped))
        old_time, old, old_active = time, new, new_active
    return list(reversed(results))


def measure_subject_motion(frames: list[tuple[float, RgbFrame]], box: Box) -> MotionEvidence | None:
    """Measure net motion against nearby background across an uninterrupted track."""
    return _measure_motion(frames, box, camera_only=False)


def measure_camera_only_motion(frames: list[tuple[float, RgbFrame]], box: Box) -> MotionEvidence | None:
    """Verify that screen displacement persists with negligible relative movement."""
    return _measure_motion(frames, box, camera_only=True)


def _measure_motion(frames: list[tuple[float, RgbFrame]], box: Box, *, camera_only: bool) -> MotionEvidence | None:
    if len(frames) < 4 or any(not 0 < right[0] - left[0] <= 0.22 for left, right in pairwise(frames)):
        return None
    width, height, _ = frames[0][1]
    if min(width, height) < 32 or any(
        frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for _, frame in frames
    ):
        return None
    bounds = np.array((width, height, width, height))
    original = np.asarray(box) * bounds / 1000
    size = original[2:] - original[:2]
    if min(size) < 20:
        return None
    frames_gray = [cv2.cvtColor(pixels(frame), cv2.COLOR_RGB2GRAY) for _, frame in frames]
    margin = np.minimum(0.10 * size, 8)
    left, top, right, bottom = np.rint(original + np.r_[margin, -margin]).astype(int)
    mask = np.zeros((height, width), np.uint8)
    mask[top:bottom, left:right] = 255
    features = cv2.goodFeaturesToTrack(frames_gray[0], 80, 0.01, 4, mask=mask)
    if features is None or len(features) < 12:
        return None
    reference = features.reshape(-1, 2)
    points = reference.copy()
    min_points = max(12, ceil(0.45 * len(points))) if camera_only else max(8, ceil(0.22 * len(points)))
    transform = np.eye(3)
    region = original.copy()
    displacements = []
    for old, new in pairwise(frames_gray):
        step = _local_background(old, new, region, size)
        if step is None:
            break
        flow = _flow_points(old, new, points)
        if flow is None:
            return None
        following, keep = flow
        keep[keep] = [
            _same_patch(old, new, before, after)
            for before, after in zip(points[keep], following[keep], strict=True)
        ]
        reference, points = reference[keep], following[keep]
        if len(points) < min_points:
            return None
        transform = np.vstack((step, (0, 0, 1))) @ transform
        camera_positions = project(transform[:2], reference)
        shifts = points - camera_positions
        relative = np.median(shifts, axis=0)
        distance = float(np.linalg.norm(relative))
        camera_distance = float(np.linalg.norm(np.median(camera_positions - reference, axis=0)))
        if camera_only and np.quantile(np.linalg.norm(shifts, axis=1), .75) > max(2.5, .25 * camera_distance):
            return None
        displacements.append(relative)
        raw = np.median(points - reference, axis=0)
        region = original + np.tile(raw, 2)
    samples = len(displacements) + 1
    before, after = frames[0][0], frames[samples - 1][0]
    if samples < 4 or after - before < 0.30:
        return None
    if camera_only:
        if samples != len(frames) or camera_distance < max(6, .018 * min(width, height)):
            return None
    else:
        threshold = max(0.04 * min(width, height), 0.15 * min(size))
        if distance < threshold or float(displacements[-2] @ relative) < threshold ** 2:
            return None
        tolerance = max(7.0, 0.18 * min(size), 0.30 * distance)
        if np.mean(np.linalg.norm(shifts - relative, axis=1) <= tolerance) < 0.55:
            return None
    clipped = np.clip(region, 0, bounds)
    if np.prod(clipped[2:] - clipped[:2]) < 0.60 * np.prod(size):
        return None
    [left, top, right, bottom] = np.rint(clipped * 1000 / bounds).astype(int).tolist()
    return {
        "before": before, "after": after, "box_before": box,
        "box_after": (left, top, right, bottom), "samples": samples,
        "raw_motion_px": round(float(np.linalg.norm(raw)), 2),
        "camera_motion_px": round(camera_distance, 2),
        "relative_motion_px": round(distance, 2),
    }
