"""Compose labeled review images from saved scene witnesses.

The scene decoder supplies bare frames, while review needs paired images and
an explicit record of witnesses that could not be recovered.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import Any, NotRequired, TypedDict

import cv2
import numpy as np

from ..core.util import ffmpeg_bin, ffprobe_json, run
from ..domain.cuts import CutList, build_keep_cuts
from ..domain.models import (
    EntityContactObservation,
    EntityLocalization,
    Scene,
    VideoInfo,
    confirmed_action_phase,
    frame_return_evidence_end,
)
from .audio import source_audio_cut_filters
from .render import video_cut_filter_graph
from .scenes import first_source_frame_pts, sample_source_frames


class EntityBox(TypedDict):
    id: str
    label: str
    kind: str
    box: tuple[int, int, int, int]
    role: NotRequired[str]
    localization: NotRequired[EntityLocalization]


@dataclass(frozen=True)
class WitnessGroup:
    kind: str
    times: tuple[float, ...]
    details: dict[str, Any] = field(default_factory=dict)
    entity_boxes: dict[float, list[EntityBox]] = field(default_factory=dict)
    contact_points: dict[float, list[EntityContactObservation]] = field(default_factory=dict)


def _entity_groups(scene: Scene, previous_scene: Scene | None) -> Iterator[WitnessGroup]:
    boxes: dict[float, list[EntityBox]] = defaultdict(list)
    entities_by_id = {entity["id"]: entity for entity in scene.entities}
    for entity in scene.entities:
        for observation in entity["observations"]:
            entry: EntityBox = {
                "id": entity["id"], "label": entity["label"], "kind": entity["kind"], "box": observation["box"],
            }
            if localization := observation.get("localization"):
                entry.update(box=localization["box"], localization=localization)
            boxes[observation["time"]].append(entry)
    for start, end in scene.shot_spans:
        observed = {time: boxes[time] for time in sorted(boxes) if start <= time < end}
        if observed:
            yield WitnessGroup("entity_observations", tuple(observed), entity_boxes=observed)
    for entity in scene.entities:
        if link := entity.get("continued_from"):
            before, after = link["before"], link["after"]
            earlier: EntityBox = {"id": link["entity_id"], "label": entity["label"], "kind": entity["kind"],
                                  "box": link["before_box"]}
            later = [item for item in boxes[after] if item["id"] == entity["id"]]
            if later:
                yield WitnessGroup("entity_continuity", (before, after), {**link, "current_entity_id": entity["id"]},
                                   {before: [earlier], after: later})
    for event in scene.entity_event_candidates:
        start, end = event["start"], event["end"]
        roles = {participant["entity_id"]: participant["role"] for participant in event["participants"]}
        participants = {
            time: [{**box, "role": roles[box["id"]]} for box in at_time if box["id"] in roles]
            for time, at_time in boxes.items() if start <= time <= end
        }
        observed = {time: items for time, items in participants.items() if items}
        if observed:
            times = tuple(sorted({start, end, *observed}))
            contacts: dict[float, list[EntityContactObservation]] = defaultdict(list)
            for witness in event.get("contact_observations", []):
                contacts[witness["time"]].append(witness)
            yield WitnessGroup("entity_event_review", times, {**event, "action_status": "review_only"},
                               observed, contacts)
        if previous_scene is None:
            continue
        for proof in event.get("workpiece_changes", []):
            affected, tool = proof["affected_id"], proof["tool_id"]
            if roles.get(affected) != "affected" or roles.get(tool) != "tool":
                continue
            material = entities_by_id.get(affected)
            baseline = proof.get("baseline_observation")
            if (material is None or baseline is None
                    or not scene.has_cross_window_workpiece_baseline(proof, material, previous_scene)):
                continue
            before, changed, retained = (proof[field] for field in ("before", "changed_at", "retained_at"))
            current = {time: [box for box in participants.get(time, []) if box["id"] in (affected, tool)]
                       for time in (changed, retained)}
            if any({box["id"] for box in at_time} != {affected, tool} for at_time in current.values()):
                continue
            earlier: EntityBox = {"id": baseline["entity_id"], "box": baseline["box"], "label": material["label"],
                                  "kind": material["kind"], "role": "affected"}
            yield WitnessGroup("workpiece_change", (before, changed, retained),
                               {**proof, "action_status": "review_only", "analysis_window": scene.start},
                               {before: [earlier], **current})


def _groups(scene: Scene, *, previous_scene: Scene | None = None) -> Iterator[WitnessGroup]:
    for fact in scene.retained_frame_facts:
        start, end = fact["start"], fact["end"]
        details = {"text": fact["text"]}
        if (middle := fact.get("middle")) is not None and start < middle < end and (kind := fact.get("kind")):
            yield WitnessGroup("frame_fact", (start, middle, end), {**details, "fact_kind": kind})
        else:
            yield WitnessGroup("frame_fact", (start, end), details)
    confirmed = scene.confirmed_actions
    for index, action in enumerate(scene.timed_actions, start=1):
        details = {
            "action_index": index,
            "action_status": "confirmed" if action in confirmed else "review_only",
            "text": action["text"],
        }
        if "start_censor" in action:
            details["start_censor"] = action["start_censor"]
        if review := action.get("cut_review"):
            yield WitnessGroup("cut_review", (action["start"], review["peak"], action["end"]), details)
            continue
        measured = False
        for boundary in ("start", "end"):
            if bracket := action.get("refinement", {}).get(boundary):
                measured = True
                yield WitnessGroup(f"action_{boundary}", (bracket["before"], bracket["after"]),
                                   {**details, "evidence": bracket["evidence"]})
        for field_name in ("cut_evidence", "motion_evidence"):
            if pair := action.get(field_name):
                measured = True
                yield WitnessGroup(field_name, (pair["before"], pair["after"]), details)
        if placement := action.get("placement_evidence"):
            measured = True
            if not action.get("refinement", {}).get("start"):
                yield WitnessGroup("placement_motion", (action["start"], action["end"]), details)
            if contact := placement.get("contact"):
                yield WitnessGroup("placement_contact", (contact["before"], contact["after"]),
                                   {**details, "support": placement["support"], "evidence": contact["evidence"]})
            yield WitnessGroup("placement_rest", (action["end"], placement["rest_confirmed_at"]), details)
        if lift := action.get("lift_evidence"):
            measured = True
            yield WitnessGroup("lift_evidence", (lift["supported_at"], action["end"]),
                               {**details, "support": lift["support"]})
        if release := action.get("supported_release_evidence"):
            measured = True
            opening = release["visible_opening"]
            times = (release["held_at"], release["tracked_from"], opening["before"], opening["after"], release["clear_at"])
            yield WitnessGroup("supported_release", tuple(dict.fromkeys(times)), {**details, **release})
        if phase := confirmed_action_phase(action):
            measured = True
            yield WitnessGroup("phase_evidence", (phase["before"], phase["active"], phase["after"]),
                               {**details, **phase})
        if not measured:
            yield WitnessGroup("action_review", (action["start"], action["end"]), details)

    for track in scene.visibility_tracks:
        details = {"target": track["target"]}
        if motion := track.get("camera_only_motion"):
            yield WitnessGroup("camera_only_motion", (motion["before"], motion["after"]), details)
        if exit_proof := track.get("frame_exit"):
            yield WitnessGroup("frame_exit", tuple(exit_proof[name] for name in ("anchor", "before", "after", "clear_at")),
                               {**details, **exit_proof})
        return_proof = track.get("frame_return")
        if return_proof:
            return_end = frame_return_evidence_end(return_proof)
            times = tuple(return_proof[name] for name in (
                "exit_anchor", "exit_clear_at", "clear_before", "before", "after", "verified_at",
                "identity_anchor_at", "track_anchor_at",
            ) if name in return_proof)
            yield WitnessGroup("frame_return", tuple(dict.fromkeys(times)), {**details, **return_proof})
        for start, end in scene.visibility_returns(track):
            if return_proof is None or (start, end) != (return_proof["before"], return_end):
                yield WitnessGroup("visibility_return", (start, end), details)
        previous = None
        for observation in sorted((*track["observations"], *track.get("short_track", [])), key=lambda row: row["time"]):
            state = observation["state"]
            if state != previous and state in {"occluded", "tracking_lost", "reappeared"}:
                yield WitnessGroup(state, (observation["time"],), {
                    **details, **{key: observation[key] for key in ("evidence", "occluder") if key in observation},
                })
            previous = state
    yield from _entity_groups(scene, previous_scene)


def _draw_entity_boxes(pixels: np.ndarray, boxes: list[EntityBox]) -> np.ndarray:
    height, width = pixels.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    role_colors = {
        "actor": (255, 204, 86), "tool": (72, 222, 255), "affected": (106, 245, 133),
        "blocker": (152, 128, 255), "reference": (255, 165, 188),
    }
    palette = (*role_colors.values(), (178, 238, 203), (235, 210, 154), (208, 191, 255))
    columns = 2 if width >= 300 else 1
    rows = (len(boxes) + columns - 1) // columns
    canvas = cv2.copyMakeBorder(pixels, 0, 8 + 19 * rows, 0, 0, cv2.BORDER_CONSTANT, value=(18, 18, 18))
    for index, entry in enumerate(boxes):
        bounds = np.asarray(entry["box"]) * (width - 1, height - 1, width - 1, height - 1) / 1000
        left, top, right, bottom = np.rint(bounds).astype(int).tolist()
        role = entry.get("role", "")
        label = entry["id"].rsplit(":", 1)[-1]
        color = role_colors.get(role, palette[(int(label) - 1 if label.isdecimal() else index) % len(palette)])
        cv2.rectangle(canvas, (left, top), (right, bottom), (18, 18, 18), 4)
        cv2.rectangle(canvas, (left, top), (right, bottom), color, 2)
        text_width = cv2.getTextSize(label, font, .47, 1)[0][0]
        x = min(left, max(0, width - text_width - 8))
        y = top - 3 if top >= 20 else min(height - 4, top + 16)
        cv2.rectangle(canvas, (x, max(0, y - 14)), (x + text_width + 7, y + 4), (18, 18, 18), -1)
        cv2.putText(canvas, label, (x + 3, y), font, .47, color, 1, cv2.LINE_AA)
        column_width = width // columns
        legend_label = entry["label"] if entry["label"].isascii() else entry["kind"]
        legend = " ".join(part for part in (label, role, legend_label) if part)
        while legend and cv2.getTextSize(legend, font, .44, 1)[0][0] > column_width - 14:
            legend = legend[:-1]
        cv2.putText(canvas, legend, (8 + index % columns * column_width, height + 18 + 19 * (index // columns)),
                    font, .44, color, 1, cv2.LINE_AA)
    return canvas


def export_scene_evidence(
    video: Path, scene: Scene, directory: Path, *, previous_scene: Scene | None = None,
) -> list[dict[str, Any]]:
    """Export one image per available witness group and report unmatched times."""
    groups = list(_groups(scene, previous_scene=previous_scene))
    # An action that begins in this window can have its verified rest witness
    # in the next window of the same shot.
    across_boundary = {
        index for index, action in enumerate(scene.timed_actions, start=1)
        if action.get("placement_evidence", {}).get("analysis_window") == scene.end
    }
    times = {time for group in groups for time in group.times if isfinite(time) and (
        scene.start <= time < scene.end
        or (group.details.get("action_index") in across_boundary and time >= scene.end)
    )}
    last_witness = max(times, default=scene.start)
    # Give FFmpeg room to emit the last selected frame and its reordered
    # packets. Only the requested, matching source timestamps are exported.
    scoped = Scene(scene.id, scene.start, last_witness + 1) if last_witness >= scene.end else scene
    # A recorded millisecond can be rounded upward from the frame's native PTS.
    requested = [time - .000501 for time in sorted(times)]
    decoded = dict(sample_source_frames(video, scoped, requested, width=640))
    previous = {group.details[name] for group in groups if group.kind == "frame_return"
                for name in ("exit_anchor", "exit_clear_at")
                if isfinite(group.details[name]) and 0 <= group.details[name] < scene.start}
    previous.update(group.times[0] for group in groups if group.kind in {"entity_continuity", "workpiece_change"}
                    and isfinite(group.times[0]) and 0 <= group.times[0] < scene.start)
    if previous:
        scope = Scene(scene.id, min(previous), scene.start)
        decoded.update(sample_source_frames(video, scope, [time - .000501 for time in sorted(previous)], width=640))
    items = []
    for index, group in enumerate(groups, start=1):
        frames = []
        tiles = []
        for time in dict.fromkeys(group.times):
            data = decoded.get(time)
            pixels = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR) if data else None
            frames.append({"requested_seconds": time, "decoded_seconds": time if pixels is not None else None,
                           "status": "available" if pixels is not None else "unavailable"})
            if boxes := group.entity_boxes.get(time):
                frames[-1]["entities"] = boxes
            if points := group.contact_points.get(time):
                frames[-1]["contact_points"] = points
            if pixels is not None:
                height, width = pixels.shape[:2]
                if boxes:
                    pixels = _draw_entity_boxes(pixels, boxes)
                for witness in points or []:
                    x, y = witness["point"]
                    location = (round(x * (width - 1) / 1000), round(y * (height - 1) / 1000))
                    cv2.drawMarker(pixels, location, (22, 22, 22), cv2.MARKER_CROSS, 17, 4, cv2.LINE_AA)
                    cv2.drawMarker(pixels, location, (250, 250, 250), cv2.MARKER_CROSS, 15, 2, cv2.LINE_AA)
                tile = cv2.copyMakeBorder(pixels, 30, 2, 2, 2, cv2.BORDER_CONSTANT)
                cv2.putText(tile, f"{time:.3f} s  {group.kind}", (8, 21),
                            cv2.FONT_HERSHEY_SIMPLEX, .55, (255, 255, 255), 1, cv2.LINE_AA)
                tiles.append(tile)
        image = None
        if tiles and len(tiles) == len(frames):
            height = max(tile.shape[0] for tile in tiles)
            canvas = cv2.hconcat([cv2.copyMakeBorder(tile, 0, height - tile.shape[0], 0, 0, cv2.BORDER_CONSTANT)
                                  for tile in tiles])
            image = f"{index:03d}-{group.kind}.jpg"
            if not cv2.imwrite(str(directory / image), canvas):
                raise OSError(f"Could not write evidence image: {image}")
        items.append({"kind": group.kind, **group.details, "image": image, "frames": frames})
    return items


def render_cut_review(video: Path, info: VideoInfo, cuts: CutList, output: Path) -> dict[str, Any]:
    """Encode a bounded source-only excerpt with the delivery cut clocks."""
    ranges = [(clip.start, clip.end) for clip in cuts.clips]
    for start, end in ranges:
        first = first_source_frame_pts(video, start)
        if first is None or first >= round(end * 1_000_000):
            raise ValueError(f"No decoded frame in cut review context {start:.3f}-{end:.3f}s.")
    offset = max(0, round(ranges[0][0] - 1.0, 3))
    relative = build_keep_cuts([(start - offset, end - offset) for start, end in ranges], info.duration - offset)
    filters = [video_cut_filter_graph(relative, ["scale=w='min(2*trunc(iw/2),640)':h=-2"])]
    audio_options = ["-an"]
    if info.has_audio:
        filters.extend(source_audio_cut_filters(relative))
        audio_options = ["-map", "[amb_src]", "-c:a", "aac", "-b:a", "160k"]
    run([
        ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror", "-ss", f"{offset:.3f}",
        "-t", f"{ranges[-1][1] - offset + .1:.3f}", "-i", video,
        "-filter_complex", ";".join(filters), "-map", "[vout]", *audio_options,
        "-fps_mode:v", "passthrough", "-enc_time_base:v", "1:90000", "-c:v", "libx264",
        "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", output,
    ], timeout=90)
    probe = ffprobe_json(output)
    stream_types = {stream.get("codec_type") for stream in probe.get("streams", [])}
    if "video" not in stream_types or (info.has_audio and "audio" not in stream_types):
        raise RuntimeError("Cut review could not encode all source streams.")
    return {
        "kept_source_ranges": [list(span) for span in ranges],
        "planned_duration": cuts.edited_duration,
        "duration": float(probe["format"]["duration"]),
        "join_time": round(cuts.clips[0].duration, 3) if len(cuts.clips) == 2 else None,
    }


def export_rendered_cut_evidence(final: Path, cuts: CutList | None, directory: Path) -> list[dict[str, Any]]:
    """Extract the delivered picture and mix around the planned edit boundaries."""
    if cuts is None:
        return []
    clips = cuts.clips
    first, last = clips[0], clips[-1]
    edges = []
    if first.start > 0:
        edges.append(("head", 0.0, None, first))
    cursor = 0.0
    for left, right in pairwise(clips):
        cursor = round(cursor + left.duration, 3)
        edges.append(("join", cursor, left, right))
    if last.end < cuts.source_duration:
        edges.append(("tail", cuts.edited_duration, last, None))

    items = []
    for index, (kind, at, before, after) in enumerate(edges, start=1):
        start = round(at - min(1, before.duration), 3) if before else at
        end = round(at + min(1, after.duration), 3) if after else at
        name = f"{index:03d}-{kind}.mp4"
        path = directory / name
        run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror",
            "-ss", f"{start:.3f}", "-i", final, "-t", f"{end - start:.3f}",
            "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-fps_mode:v", "passthrough",
            "-enc_time_base:v", "1:90000", "-vf", "scale=w='min(2*trunc(iw/2),720)':h=-2",
            "-c:v", "libx264", "-preset", "fast",
            "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", path,
        ], timeout=90)
        probe = ffprobe_json(path)
        stream_types = {stream.get("codec_type") for stream in probe.get("streams", [])}
        if "video" not in stream_types:
            raise RuntimeError(f"Rendered cut review has no video near output time {at:.3f}s.")
        items.append({
            "kind": kind, "output_time": at, "output_range": [start, end],
            "before_source_range": [before.start, before.end] if before else None,
            "after_source_range": [after.start, after.end] if after else None,
            "path": name, "duration": float(probe["format"]["duration"]), "has_audio": "audio" in stream_types,
        })
    return items
