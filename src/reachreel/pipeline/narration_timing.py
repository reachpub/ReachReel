"""Map verified narration witnesses onto playback for placement and QA."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..core.config import Settings
from ..domain.cuts import CutList
from ..domain.models import NarrationSegment, Scene
from ..domain.timeline import common_timing_windows, place_segments
from ..generation.script import NarrationSourceRange, narration_clause_sources
from ..media.scenes import first_source_frame_pts, project_source_scenes, witness_frame_pts


def narration_clause_windows(
    video: Path, segments: list[NarrationSegment], scenes: list[Scene], cuts: CutList | None,
) -> dict[int, dict[str, list[tuple[float, float]]]]:
    """Return eligible output times for each verified clause of each line."""
    by_scene = {scene.id: scene for scene in scenes}
    source_ordered = cuts is None or cuts.in_source_order
    witnesses: dict[float, tuple[int, ...]] = {}
    first_frames: dict[float, int | None] = {}

    def native_pts(time: float) -> tuple[int, ...]:
        if time not in witnesses:
            witnesses[time] = witness_frame_pts(video, time) or (round(time * 1_000_000),)
        return witnesses[time]

    def output_ranges(source: NarrationSourceRange) -> list[tuple[float, float]]:
        if cuts is None:
            return [(source.playback_start, source.playback_end)]
        left_pts, right_pts = native_pts(source.start), native_pts(source.end)
        playback_pts = native_pts(source.playback_start)
        result = []
        cursor = 0
        for clip in cuts.clips:
            start, end = round(clip.start * 1_000_000), round(clip.end * 1_000_000)
            if start <= min(left_pts) <= max(right_pts) < end:
                if clip.start not in first_frames:
                    first_frames[clip.start] = first_source_frame_pts(video, clip.start)
                first = first_frames[clip.start]
                # Source-order playback puts the first retained frame on the
                # exact join. Concatenated clips reset their local frame clock.
                origin = first if not source_ordered and first is not None else start
                low = max(playback_pts) if source.kind == "visibility_return" or source.context_end is not None else min(playback_pts)
                high = min(end, max(native_pts(source.playback_end))) if source.context_end is not None else max(right_pts)
                result.append((
                    round((cursor + (0 if low == first else low - origin)) / 1_000_000, 3),
                    round((cursor + (0 if high == first else high - origin)) / 1_000_000, 3),
                ))
            cursor += end - start
        return result

    result = {}
    for segment in segments:
        if not segment.enabled:
            continue
        clauses = {
            claim: windows for claim, sources in narration_clause_sources(segment, by_scene).items()
            if (windows := sorted({window for source in sources for window in output_ranges(source)}))
        }
        if clauses:
            result[segment.id] = clauses
    return result


def placement_windows(
    by_segment: dict[int, dict[str, list[tuple[float, float]]]],
) -> dict[int, list[tuple[float, float]]]:
    """Use a shared occurrence when possible, otherwise retain the first clause's anchor."""
    return {
        segment_id: common_timing_windows(list(clauses.values())) or next(iter(clauses.values()))
        for segment_id, clauses in by_segment.items()
    }


def disjoint_clause_windows(
    by_segment: dict[int, dict[str, list[tuple[float, float]]]],
) -> dict[int, dict[str, list[tuple[float, float]]]]:
    """Return lines whose verified clauses have no shared playback interval."""
    return {
        segment_id: clauses for segment_id, clauses in by_segment.items()
        if len(clauses) > 1 and not common_timing_windows(list(clauses.values()))
    }


def narration_windows(
    video: Path, segments: list[NarrationSegment], scenes: list[Scene], cuts: CutList | None,
) -> dict[int, list[tuple[float, float]]]:
    return placement_windows(narration_clause_windows(video, segments, scenes, cuts))


def forecast_narration_issues(
    video: Path, segments: list[NarrationSegment], scenes: list[Scene], cuts: CutList | None,
    source_duration: float, settings: Settings,
) -> dict[tuple[int, str], dict[str, Any]]:
    """Run the timeline planner against measured speech and report timing conflicts."""
    retained = project_source_scenes(video, cuts, scenes)[0] if cuts is not None else scenes
    duration = cuts.edited_duration if cuts is not None else source_duration
    by_clause = narration_clause_windows(video, segments, retained, cuts)
    windows = placement_windows(by_clause)
    placed = place_segments(
        [replace(segment) for segment in segments], retained or scenes, duration, settings,
        estimate_only=True, evidence_windows=windows,
    )
    issues = {
        (segment_id, "disjoint_clause_windows"): {"segment_id": segment_id, "clause_windows": clauses}
        for segment_id, clauses in disjoint_clause_windows(by_clause).items()
    }
    previous_end = 0.0
    for segment in sorted((item for item in placed if item.enabled), key=lambda item: item.start):
        row = {"segment_id": segment.id, "start": segment.start, "end": segment.end}
        if segment.end > duration:
            issues[(segment.id, "tail_overrun")] = {**row, "edit_end": duration, "seconds": segment.end - duration}
        if allowed := windows.get(segment.id):
            delta = min(max(left - segment.start, segment.start - right, 0) for left, right in allowed)
            if delta > 0:
                issues[(segment.id, "outside_evidence_window")] = {**row, "windows": allowed, "seconds": delta}
        if segment.start < previous_end:
            issues[(segment.id, "overlap")] = {**row, "previous_end": previous_end, "seconds": previous_end - segment.start}
        previous_end = max(previous_end, segment.end)
    return issues
