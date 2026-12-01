"""Measure an object's downward travel and sustained rest."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import cv2
import numpy as np

from .motion import Box, MotionTrack, RgbFrame, _flow_points, _local_background, pixels, project


@dataclass(frozen=True)
class PlacementWindow:
    start: tuple[float, float]
    end: tuple[float, float]
    rest_confirmed_at: float


@dataclass(frozen=True)
class LiftWindow:
    supported_at: float
    departure: tuple[float, float]
    raised_at: float


@dataclass(frozen=True)
class _Pose:
    tip: np.ndarray
    direction: np.ndarray
    width: float


def _pixel_box(box: Box, width: int, height: int) -> tuple[int, int, int, int]:
    coordinates = np.rint(np.asarray(box) * (width, height, width, height) / 1000).astype(int)
    return tuple(coordinates.tolist())


def _learn_color(first: np.ndarray, late: np.ndarray, last: np.ndarray) -> tuple[int, float] | None:
    hsv = cv2.cvtColor(late, cv2.COLOR_RGB2HSV)
    changed = np.max(np.abs(late.astype(float) - first), axis=2) > 28
    persistent = np.max(np.abs(late.astype(float) - last), axis=2) < 22
    selected = changed & persistent & (hsv[:, :, 1] >= 100)
    hues = hsv[:, :, 0][selected].astype(int)
    if len(hues) < 60:
        return None
    peak = np.bincount(hues, minlength=180).argmax()
    close = np.minimum(abs(hues - peak), 180 - abs(hues - peak)) <= 4
    if np.mean(close) < 0.50:
        return None
    saturation = float(np.median(hsv[:, :, 1][selected][close]))
    return int(peak), max(100.0, saturation - 55.0)


def _pose(
    hsv: np.ndarray, color: tuple[int, float], region: tuple[int, int, int, int],
    size: tuple[int, int], direction: np.ndarray | None = None,
) -> _Pose | None:
    hue, saturation = color
    left, top, right, bottom = region
    patch = hsv[top:bottom, left:right]
    difference = abs(patch[:, :, 0].astype(int) - hue)
    mask = (np.minimum(difference, 180 - difference) <= 4) & (patch[:, :, 1] >= saturation)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if count < 2:
        return None
    label = int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) + 1
    if stats[label, cv2.CC_STAT_AREA] < 50:
        return None
    points = np.column_stack(np.nonzero(labels == label))[:, ::-1] + (left, top)
    values, vectors = np.linalg.eigh(np.cov(points.T))
    if values[1] < 2.0 * values[0]:
        return None
    axis = vectors[:, 1]
    longitudinal = points @ axis
    back, front = points[longitudinal.argmin()], points[longitudinal.argmax()]
    if direction is None:
        edge_distances = np.minimum(np.stack((front, back)), np.asarray(size) - np.stack((front, back)))
        keep_front = edge_distances[0].min() >= edge_distances[1].min()
    else:
        keep_front = axis @ direction >= 0
    return _Pose(front if keep_front else back, axis if keep_front else -axis,
                 float(np.ptp(points @ vectors[:, 0])))


def _stable_pose(poses: list[_Pose], width: float) -> bool:
    if min(pose.width for pose in poses) < 0.85 * width:
        return False
    if np.ptp([pose.width for pose in poses]) > 0.10 * width:
        return False
    first = poses[0]
    return all(
        float(np.linalg.norm(first.tip - pose.tip)) <= 0.095 * width
        and first.direction @ pose.direction >= 0.996
        for pose in poses[1:]
    )


def _aligned_images(
    images: list[np.ndarray], box: tuple[int, int, int, int], times: list[float],
) -> list[np.ndarray] | None:
    height, width = images[0].shape[:2]
    gray = [cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) for image in images]
    area = np.asarray(box)
    sizes = area[2:] - area[:2]
    # Work back from the frame that supplied the object box. Each frame must
    # still have a measured transform, even when an adjacent pair cannot fit.
    transforms = [np.eye(3)] * len(images)
    for index in range(len(images) - 2, -1, -1):
        for neighbor in range(index + 1, min(index + 4, len(images))):
            if times[neighbor] - times[index] > .125:
                return None
            before, after = gray[index], gray[neighbor]
            fitted = _local_background(before, after, area, sizes)
            if fitted is None:
                reverse = _local_background(after, before, area, sizes)
                if reverse is None:
                    continue
                fitted = cv2.invertAffineTransform(reverse)
            transforms[index] = transforms[neighbor] @ np.vstack((fitted, (0, 0, 1)))
            break
        else:
            return None
    return [
        cv2.warpAffine(image, transform[:2], (width, height))
        for image, transform in zip(images, transforms, strict=True)
    ]


def _aligned_object_frames(
    frames: list[tuple[float, RgbFrame]], search_box: Box,
) -> tuple[list[float], list[np.ndarray], tuple[int, int, int, int]] | None:
    if len(frames) < 10 or any(not 0 < right[0] - left[0] <= .08 for left, right in pairwise(frames)):
        return None
    width, height, _ = frames[0][1]
    if width < 32 or height < 32 or any(
        frame[:2] != (width, height) or len(frame[2]) != width * height * 3 for _, frame in frames
    ):
        return None
    region = _pixel_box(search_box, width, height)
    times = [pts for pts, _ in frames]
    images = _aligned_images([pixels(frame) for _, frame in frames], region, times)
    if images is None:
        return None
    return times, images, region


def measure_placement(
    frames: list[tuple[float, RgbFrame]], search_box: Box, resting_box: Box,
) -> PlacementWindow | None:
    """Bracket a sustained pose change and rest against the fitted background."""
    fit = _aligned_object_frames(frames, search_box)
    if fit is None:
        return None
    times, images, region = fit
    height, width = images[-1].shape[:2]
    resting = _pixel_box(resting_box, width, height)
    measured = _rotating_placement(times, images, region, resting) or _translating_placement(
        times, images, region, resting,
    )
    if measured is not None:
        return measured
    left, top, right, bottom = resting
    # The guide box can include a hand or stationary pixels at its sides.
    inset = round((right - left) * .05)
    return _translating_placement(times, images, region, (left + inset, top, right - inset, bottom)) if inset else None


def measure_lift(
    frames: list[tuple[float, RgbFrame]], search_box: Box, resting_box: Box,
) -> LiftWindow | None:
    """Track an object from rest into upward motion, stopping before loss."""
    fit = _aligned_object_frames([(-time, data) for time, data in reversed(frames)], search_box)
    if fit is None:
        return None
    times, images, region = fit
    height, width = images[-1].shape[:2]
    resting = _pixel_box(resting_box, width, height)
    descent = _translating_placement(times, images, region, resting, lift=True)
    if descent is None:
        return None
    return LiftWindow(-descent.rest_confirmed_at, (-descent.end[1], -descent.end[0]), -descent.start[0])


def measure_supported_release(
    frames: list[tuple[float, RgbFrame]], object_box: Box, grip_box: Box,
) -> tuple[float, float] | None:
    """Bracket independently visible grip withdrawal while the object stays on its support."""
    if len(frames) < 8 or any(not 0 < right[0] - left[0] <= .08 for left, right in pairwise(frames)):
        return None
    width, height, _ = frames[0][1]
    if any(data[:2] != (width, height) or len(data[2]) != width * height * 3 for _, data in frames):
        return None
    x, y, right, bottom = _pixel_box(object_box, width, height)
    gx, gy, gr, gb = _pixel_box(grip_box, width, height)
    sx, sy = right - x, bottom - y
    if min(sx, sy, gr - gx, gb - gy) < 18:
        return None
    object_center = np.array(((x + right) / 2, (y + bottom) / 2))
    axis = np.array(((gx + gr) / 2, (gy + gb) / 2)) - object_center
    if np.linalg.norm(axis) < .12 * sx:
        return None
    axis /= np.linalg.norm(axis)
    base = np.array((object_center[0], bottom))

    original = cv2.cvtColor(pixels(frames[0][1]), cv2.COLOR_RGB2GRAY)
    support = (max(0, x - round(.62 * sx)), bottom, min(width, right + round(.32 * sx)),
               min(height, bottom + round(.28 * sy)))
    seeds = []
    for index, (left, top, rt, bt) in enumerate(((x, y, right, bottom), support, (gx, gy, gr, gb))):
        mask = np.zeros((height, width), dtype=np.uint8)
        mask[top:bt, left:rt] = 255
        if index == 0:
            mask[max(0, gy - 2):gb + 2, max(0, gx - 2):gr + 2] = 0
        points = cv2.goodFeaturesToTrack(original, 40, .008, 3, mask=mask)
        if points is None or len(points) < 6:
            return None
        seeds.append(points.reshape(-1, 2))
    object_points, surface_points, hand_reference = seeds
    subject = MotionTrack(object_points, object_points.copy())
    surface = MotionTrack(surface_points, surface_points.copy())
    hand = hand_reference.copy()
    ids = np.arange(len(hand))
    last = np.array([], dtype=int)
    previous = original
    for index, (_, frame) in enumerate(frames[1:], start=1):
        picture = cv2.cvtColor(pixels(frame), cv2.COLOR_RGB2GRAY)
        obj = subject.advance(previous, picture, minimum=4, minimum_fraction=.27)
        table = surface.advance(previous, picture, minimum=4, minimum_fraction=.27)
        flowed = _flow_points(previous, picture, hand)
        if obj is None or table is None or flowed is None:
            return None
        if np.linalg.norm(project(obj, base) - project(table, base)) > max(2.5, .05 * sx):
            return None
        following, valid = flowed
        hand, ids = following[valid], ids[valid]
        if len(hand) < 3:
            return None
        away = (hand - project(obj, hand_reference[ids])) @ axis
        moving = ids[away >= max(4, .065 * sx)]
        shared = np.intersect1d(last, moving)
        if index >= 4 and len(shared) >= 3 and np.ptp(hand_reference[shared], axis=0).max() >= .065 * min(sx, sy):
            return frames[index - 2][0], frames[index - 1][0]
        last, previous = moving, picture
    return None


def _rotating_placement(
    times: list[float], images: list[np.ndarray], region: tuple[int, int, int, int], resting: tuple[int, int, int, int],
) -> PlacementWindow | None:
    height, width = images[0].shape[:2]
    left, top, right, bottom = resting
    color = _learn_color(*(images[i][top:bottom, left:right] for i in (0, -3, -1)))
    if color is None:
        return None
    hsv = [cv2.cvtColor(image, cv2.COLOR_RGB2HSV) for image in images]
    final = _pose(hsv[-1], color, region, (width, height))
    if final is None:
        return None
    track = [_pose(image, color, region, (width, height), final.direction) for image in hsv]
    if any(pose is None for pose in track):
        return None
    poses = [pose for pose in track if pose is not None]
    baseline = np.median([pose.tip for pose in poses[:3]], axis=0)
    initial_width = float(np.median([pose.width for pose in poses[:3]]))
    destination = final.tip - baseline
    travel = float(np.linalg.norm(destination))
    if travel < max(8.0, 0.50 * final.width) or final.width < 1.25 * initial_width:
        return None
    phase = [
        (pose.tip - baseline) @ destination >= 0.11 * travel ** 2 and pose.width >= 1.25 * initial_width
        for pose in poses
    ]
    start = next((index for index in range(2, len(phase) - 1) if phase[index] and phase[index + 1]), None)
    if start is None:
        return None
    end = next((index for index in range(start + 2, len(poses) - 3)
                if _stable_pose(poses[index:index + 4], final.width)), None)
    if end is None:
        return None
    return PlacementWindow(
        (times[start - 1], times[start]), (times[end - 1], times[end]), times[end + 3],
    )


def _translating_placement(
    times: list[float], images: list[np.ndarray], region: tuple[int, int, int, int], resting: tuple[int, int, int, int],
    *, lift: bool = False,
) -> PlacementWindow | None:
    """Follow two matching parts of a settled object backwards in the aligned shot."""
    left, top, right, bottom = resting
    width, height = right - left, bottom - top
    scale = min(width, height)
    if scale < 20:
        return None
    margin = round((.25 if lift else .10) * width)
    left, right = left + margin, right - margin
    final = cv2.cvtColor(images[-1], cv2.COLOR_RGB2GRAY)
    x0, y0, x1, y1 = region
    destination = np.array((left, top))
    step_limit = .28 * scale
    agreement = max(4.0, (.14 if lift else .10) * scale)
    searches = [cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY) for image in images[:-1]]

    def track(fractions: tuple[float, float], minimum_match: float) -> np.ndarray | None:
        templates = [final[top:top + round(fraction * height), left:right] for fraction in fractions]
        if any(template.std() < 7 for template in templates):
            return None
        positions = [destination]
        for search in reversed(searches):
            matches = []
            for template in templates:
                _, score, _, match = cv2.minMaxLoc(cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED))
                if score < minimum_match:
                    break
                matches.append(np.array(match) + (x0, y0))
            if (len(matches) != len(templates) or np.linalg.norm(matches[0] - matches[1]) > agreement
                    or np.linalg.norm(matches[0] - positions[-1]) > step_limit):
                break
            positions.append(matches[0])
        return np.asarray(positions[::-1])

    positions = track((.66, .38), .68) if lift else track((1.0, .38), .74)
    if positions is None:
        return None
    first = len(times) - len(positions)
    offsets = destination - positions
    moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > max(2.0, .018 * scale))
    if moving.size == 0:
        return None
    settled = first + int(moving[-1]) + 1
    if (not lift and times[-1] - times[settled] < .24) or times[settled] - times[first] < .22:
        return None
    if offsets[0, 1] < max(6.0, .11 * height):
        return None
    if np.count_nonzero(np.diff(positions[:moving[-1] + 2, 1]) < -2) > len(moving) * .15:
        return None
    # The lower surface can change as the object approaches a support. Use
    # upper patches to extend the lowering, keeping the full patch for rest.
    if not lift and first and (upper := track((.66, .38), .74)) is not None:
        gained = len(upper) - len(positions)
        if gained > 0 and len(positions) >= 3:
            shared = min(5, len(positions))
            aligned = np.linalg.norm(upper[gained:gained + shared] - positions[:shared], axis=1)
            lowering = np.diff(upper[:gained + 1, 1])
            if (np.all(aligned <= agreement) and upper[gained, 1] - upper[0, 1] >= max(3, .04 * height)
                    and np.count_nonzero(lowering < -2) <= len(lowering) * .15):
                first -= gained
    return PlacementWindow((times[first], times[first + 1]), (times[settled - 1], times[settled]), times[-1])
