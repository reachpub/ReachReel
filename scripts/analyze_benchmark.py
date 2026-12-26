"""Replay frozen real-footage labels through the public ReachReel CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import Any

import reachreel
from reachreel.core.util import atomic_write_json, run
from reachreel.domain.models import (
    Scene,
    action_source_range,
    confirmed_action_phase,
    load_narration_segments,
)
from reachreel.generation.script import (
    _clauses,
    narration_action_witnesses,
    narration_witness_ranges,
)
from reachreel.prompts import (
    asserts_cut,
    asserts_lift,
    asserts_placement_transition,
    asserts_supported_release,
)

INCOMPLETE_ANALYSIS_CODES = frozenset({
    "vlm.no_frames",
    "vlm.partial_shots",
    "vlm.review_incomplete",
    "vlm.scene_failed",
    "vlm.unparsed",
})
POINT_PICTURE_CHANGES = frozenset({"picture_change", "flash", "continuous_camera_motion"})
INTERVAL_PICTURE_CHANGES = frozenset({"dissolve", "fade_from_black", "fade_to_black"})
VISIBILITY_EVENTS = frozenset({"occluded", "occlusion_return", "frame_exit", "frame_return"})
ANALYSIS_ONLY_CASES = frozenset({"picture_change", "subject_visibility", "workpiece_change"})
INTERACTIONS = {
    "lift": ("lift_evidence", asserts_lift),
    "placement": ("placement_evidence", asserts_placement_transition),
    "supported_release": ("supported_release_evidence", asserts_supported_release),
}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_hash(path: Path, expected: str) -> None:
    if file_digest(path) != expected:
        raise ValueError(f"Frozen input changed: {path}")


def package_revision(package: Path) -> str:
    """Hash module and resource paths together with their file contents."""
    if not (package / "__init__.py").is_file():
        raise ValueError(f"Missing ReachReel package: {package}")
    files = []
    for path in sorted(package.rglob("*")):
        relative = path.relative_to(package)
        if path.is_file() and all(
            part != "__pycache__" and not part.startswith(".") for part in relative.parts
        ):
            files.append((relative.as_posix(), file_digest(path)))
    return hashlib.sha256(json.dumps(files).encode("utf-8")).hexdigest()


def freeze_package(package: Path, output: Path) -> tuple[Path, str]:
    """Give each CLI subprocess the same package for the entire benchmark."""
    package_root = output / "implementation"
    revision = package_revision(package)
    shutil.copytree(
        package, package_root / "reachreel", ignore=shutil.ignore_patterns("__pycache__", ".*")
    )
    if revision != package_revision(package_root / "reachreel"):
        raise ValueError("The ReachReel package changed while the benchmark copied it")
    atomic_write_json(output / "implementation.json", {"package_sha256": revision})
    return package_root, revision


def overlap(first: list[float], second: list[float]) -> float:
    return min(first[1], second[1]) - max(first[0], second[0])


def source_clock(path: Path | None) -> Callable[[float], float]:
    if path is None:
        return float
    data = read_json(path)
    input_times = data.get("excerpt", data.get("input", []))
    source_times = data.get("original", data.get("source", []))
    if (
        not input_times
        or len(input_times) != len(source_times)
        or any(a >= b for a, b in pairwise(input_times))
        or any(a >= b for a, b in pairwise(source_times))
    ):
        raise ValueError(f"Invalid frame map: {path}")

    def to_source(seconds: float) -> float:
        index = bisect_left(input_times, seconds)
        neighbors = range(max(0, index - 1), min(index + 1, len(input_times)))
        nearest = min(neighbors, key=lambda i: abs(input_times[i] - seconds))
        if abs(input_times[nearest] - seconds) > 0.002:
            raise ValueError(f"Evidence at {seconds} is off the input frame clock: {path}")
        return source_times[nearest]

    return to_source


def boundary_score(reference, estimated, censor):
    if reference is None:
        return {"status": "censored" if censor else "unobservable", "output": estimated}
    if estimated is None:
        return {"status": "missed", "reference": reference}
    intersection = overlap(reference, estimated)
    status = "localized"
    if intersection < 0:
        status = "displaced"
    elif intersection == 0 and reference[0] != reference[1] and estimated[0] != estimated[1]:
        status = "adjacent"
    return {
        "status": status,
        "reference": reference,
        "output": estimated,
        "gap_ms": round(max(0.0, -intersection) * 1000, 3),
        "overlap_ms": round(max(0.0, intersection) * 1000, 3),
        "signed_midpoint_error_ms": round((sum(estimated) - sum(reference)) * 500, 3),
        "width_ms": round((estimated[1] - estimated[0]) * 1000, 3),
    }


def score_actions(spec, scenes, script):
    to_source = source_clock(spec.get("map"))
    events = spec["label"]["events"]
    confirms, reviews = [], []
    for scene in scenes:
        for index, action in enumerate(scene.get("timed_actions", []), 1):
            if "cut_evidence" not in action and "cut_review" not in action:
                continue
            bounds = [to_source(action[edge]) for edge in ("start", "end")]
            refinement = {
                edge: [to_source(pair[key]) for key in ("before", "after")]
                for edge, pair in action.get("refinement", {}).items()
            }
            possible = []
            for event in events:
                label_span = [
                    event["start"][0] if event["start"] else event["active"][0],
                    event["end"][1] if event["end"] else event["active"][1],
                ]
                if overlap(bounds, label_span) > 0 or any(
                    event.get(edge) and overlap(pair, event[edge]) >= 0
                    for edge, pair in refinement.items()
                ):
                    possible.append(event["id"])
            row = {
                "scene_id": scene["id"],
                "action_index": index,
                "text": action["text"],
                "source_range": bounds,
                "possible_events": possible,
                "boundaries": refinement,
            }
            if "cut_evidence" in action:
                confirms.append(row)
            else:
                row["peak"] = to_source(action["cut_review"]["peak"])
                reviews.append(row)

    matches = {}
    duplicates = 0
    for event in events:
        name = event["id"]
        candidates = [row for row in confirms if name in row["possible_events"]]
        exclusive = [row for row in candidates if row["possible_events"] == [name]]
        duplicates += max(0, len(exclusive) - 1)
        if len(exclusive) == len(candidates) == 1:
            status = "confirmed"
        elif candidates:
            status = "ambiguous_confirmation"
        elif any(row["possible_events"] == [name] for row in reviews):
            status = "review_only"
        else:
            status = "missed"
        estimates = exclusive[0]["boundaries"] if status == "confirmed" else {}
        matches[name] = {
            "status": status,
            "boundaries": {
                edge: boundary_score(event[edge], estimates.get(edge), event.get(f"{edge}_censor"))
                for edge in ("start", "end")
            },
        }
    claims = [
        scene[key] for scene in scenes for key in ("summary", "narration_hint") if scene.get(key)
    ]
    claims += [
        text for scene in scenes for key in ("details", "actions") for text in scene.get(key, [])
    ]
    claims += [row["text"] for row in script["segments"]] if script is not None else []
    return {
        "events": matches,
        "confirmations": confirms,
        "review_windows": reviews,
        "duplicate_confirmations": duplicates,
        "unmatched_confirmations": sum(not row["possible_events"] for row in confirms),
        "merged_confirmations": sum(len(row["possible_events"]) > 1 for row in confirms),
        "cut_claims": [text for text in claims if asserts_cut(text)],
    }


def score_trims(label, suggestions):
    formatted = []
    hits = set()
    for row in suggestions:
        span = [row["start"], row["end"]]
        protected_overlap = max((overlap(span, limit) for limit in label["protected"]), default=0.0)
        protected_overlap = max(0.0, protected_overlap)
        allowed = [
            name
            for name, limit in label["allowed"].items()
            if limit[0] - span[0] <= 0.001 and span[1] - limit[1] <= 0.001
        ]
        if not protected_overlap:
            hits.update(allowed)
        formatted.append(
            {**row, "allowed_by": allowed, "protected_overlap_seconds": protected_overlap}
        )
    return {
        "suggestions": formatted,
        "allowed_windows_found": sorted(hits),
        "allowed_windows_missed": sorted(set(label["allowed"]) - hits),
        "seconds_saved": sum(
            row["end"] - row["start"]
            for row in formatted
            if row["allowed_by"] and not row["protected_overlap_seconds"]
        ),
    }


def _picture_coordinates(change, to_source=float):
    kind = change["kind"]
    if kind in POINT_PICTURE_CHANGES:
        edges = ("time",)
    elif kind in INTERVAL_PICTURE_CHANGES:
        edges = ("start", "end")
    else:
        raise ValueError(f"Unknown picture change kind: {kind}")
    result = {edge: to_source(float(change[edge])) for edge in edges}
    if not all(isfinite(value) for value in result.values()) or (
        len(edges) == 2 and result["end"] <= result["start"]
    ):
        raise ValueError(f"Invalid picture change coordinates: {change}")
    return result


def score_picture_changes(spec, scenes):
    label = spec["label"]
    tolerance = float(label["tolerance_ms"])
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("Invalid picture change tolerance")
    to_source = source_clock(spec.get("map"))
    # A gradual transition can be published in several neighboring windows.
    # Keep the greatest multiplicity seen in any one window.
    occurrences = Counter()
    for scene in scenes:
        occurrences |= Counter(
            (change["kind"], tuple(_picture_coordinates(change, to_source).items()))
            for change in scene.get("picture_changes", [])
        )
    observed = [{"kind": kind, **dict(coordinates)} for kind, coordinates in occurrences.elements()]

    references = {}
    by_prediction = Counter()
    for event in label["events"]:
        name, kind = event["id"], event["kind"]
        if name in references:
            raise ValueError(f"Duplicate picture change label: {name}")
        reference = _picture_coordinates(event)
        possible = {}
        for index, prediction in enumerate(observed):
            if prediction["kind"] != kind:
                continue
            errors = {edge: round(1000 * (prediction[edge] - value), 3) for edge, value in reference.items()}
            if "time" in reference:
                related = abs(errors["time"]) <= tolerance
            else:
                related = overlap([reference["start"], reference["end"]],
                                  [prediction["start"], prediction["end"]]) > 0
            if related:
                possible[index] = errors
        distances = {index: sum(map(abs, errors.values())) for index, errors in possible.items()}
        nearest = min(distances.values(), default=None)
        closest = {index: errors for index, errors in possible.items() if distances[index] == nearest}
        by_prediction.update(closest.keys())
        references[name] = ({"kind": kind, **reference}, closest)

    matches = {}
    for name, (reference, possible) in references.items():
        match = {"status": "missed", "reference": reference}
        if len(possible) == 1:
            index, = possible
            if by_prediction[index] == 1:
                errors = possible[index]
                status = "localized" if max(map(abs, errors.values())) <= tolerance else "displaced"
                match.update(status=status, output=observed[index], signed_error_ms=errors)
        if possible and match["status"] == "missed":
            match.update(status="ambiguous", candidates=[observed[index] for index in possible])
        matches[name] = match
    return {
        "events": matches,
        "tolerance_ms": tolerance,
        "unexpected": [change for index, change in enumerate(observed) if not by_prediction[index]],
    }


def _visibility_events(scene, track, to_source):
    states_by_time = {}
    for row in (*track["observations"], *track.get("short_track", [])):
        states_by_time.setdefault(row["time"], set()).add(row["state"])
    events = []
    occluded = False
    for timestamp, states in sorted(states_by_time.items()):
        visible = bool(states & {"visible", "reappeared"})
        if "occluded" in states and not visible and not occluded:
            stamp = to_source(timestamp)
            events.append({"kind": "occluded", "range": [stamp, stamp]})
            occluded = True
        elif visible and "occluded" not in states:
            occluded = False

    # Use the same physical return rule as narration. Tracking recovery can occur without an occlusion.
    across_occlusion = {key: value for key, value in track.items() if key != "frame_return"}
    for before, after in scene.visibility_returns(across_occlusion):
        stamp = to_source(after)
        events.append({"kind": "occlusion_return", "range": [stamp, stamp], "last_occluded": to_source(before)})
    for kind in ("frame_exit", "frame_return"):
        if proof := track.get(kind):
            row = {"kind": kind, "range": [to_source(proof[edge]) for edge in ("before", "after")],
                   "edge": proof["edge"]}
            if kind == "frame_return":
                row["verified_at"] = to_source(proof["verified_at"])
            events.append(row)
    return events, [to_source(timestamp) for timestamp, states in sorted(states_by_time.items())
                    if states == {"tracking_lost"}]


def _related_visibility_event(expected, observed):
    return (expected["kind"] == observed["kind"]
            and overlap(expected.get("search", expected["range"]), observed["range"]) >= 0)


def _scene_model(data):
    return Scene(**{key: value for key, value in data.items() if key != "duration"})


def _normalized_box(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4 or any(type(edge) is not int for edge in value):
        return None
    left, top, right, bottom = value
    if 0 <= left < right <= 1000 and 0 <= top < bottom <= 1000:
        return left, top, right, bottom
    return None


def _visibility_label_anchors(label):
    if "target_anchors" not in label:
        return []
    items = label["target_anchors"]
    if not isinstance(items, list) or not items:
        raise ValueError("Expected at least one labeled visibility anchor")
    anchors = []
    for item in items:
        timestamp = item.get("time") if isinstance(item, dict) else None
        box = _normalized_box(item.get("box")) if isinstance(item, dict) else None
        if type(timestamp) not in (int, float) or not 0 <= timestamp < float("inf") or box is None:
            raise ValueError(f"Invalid visibility anchor: {item}")
        anchors.append((timestamp, box))
    return anchors


def _visibility_anchor(track, labels, to_source):
    box = _normalized_box(track.get("anchor_box"))
    if box is None:
        return None
    observation = next((row for row in track["observations"]
                        if row["frame"] == track["anchor_frame"] and row["state"] == "visible"), None)
    if observation is None:
        return None
    timestamp = to_source(observation["time"])
    left, top, right, bottom = box
    area = (right - left) * (bottom - top)
    ious = []
    for labeled_time, (other_left, other_top, other_right, other_bottom) in labels:
        if abs(timestamp - labeled_time) > .000501:
            continue
        width = max(0, min(right, other_right) - max(left, other_left))
        height = max(0, min(bottom, other_bottom) - max(top, other_top))
        intersection = width * height
        union = area + (other_right - other_left) * (other_bottom - other_top) - intersection
        ious.append(intersection / union)
    return {"time": timestamp, "box": box, "iou": max(ious, default=0.)}


def score_visibility(spec, scenes):
    label = spec["label"]
    to_source = source_clock(spec.get("map"))
    anchors = _visibility_label_anchors(label)
    try:
        target = None if anchors else re.compile(label["target_pattern"], re.IGNORECASE)
    except re.error as exc:
        raise ValueError("Invalid visibility target pattern") from exc
    observed, wrong_target, tracking_losses = [], [], []
    target_seen = False
    references = {}
    for event in label["events"]:
        if event["kind"] not in VISIBILITY_EVENTS or event["id"] in references:
            raise ValueError(f"Invalid visibility event label: {event}")
        references[event["id"]] = event

    for data in scenes:
        scene = _scene_model(data)
        for track in scene.visibility_tracks:
            events, losses = _visibility_events(scene, track, to_source)
            subject = {"scene_id": scene.id, "target": track["target"]}
            if target is None:
                measured = _visibility_anchor(track, anchors, to_source)
                matched = measured is not None and measured["iou"] >= .5
                subject["identity_anchor"] = measured
            else:
                matched = target.search(track["target"]) is not None
            if matched:
                target_seen = True
                observed.extend({**event, **subject} for event in events)
                tracking_losses.extend({"time": time, **subject} for time in losses)
            else:
                wrong_target.extend({**event, **subject} for event in events
                                    if any(_related_visibility_event(ref, event) for ref in references.values()))

    candidates = {name: [i for i, event in enumerate(observed) if _related_visibility_event(ref, event)]
                  for name, ref in references.items()}
    uses = Counter(index for matches in candidates.values() for index in matches)
    results = {}
    for name, ref in references.items():
        matches = candidates[name]
        if not matches:
            results[name] = {"status": "missed", "reference": ref}
        elif len(matches) != 1 or uses[matches[0]] != 1:
            results[name] = {"status": "ambiguous", "reference": ref, "candidates": [observed[i] for i in matches]}
        else:
            event = observed[matches[0]]
            boundary = boundary_score(ref["range"], event["range"], None)
            status = "wrong_edge" if "edge" in ref and ref["edge"] != event.get("edge") else boundary["status"]
            result = {"status": status, "reference": ref, "output": event, "boundary": boundary}
            if "identity_by" in ref:
                result["identity_delay_ms"] = round(1000 * max(0., event["verified_at"] - ref["identity_by"]), 3)
            results[name] = result
    return {
        "target_seen": target_seen,
        "events": results,
        "tracking_losses": tracking_losses,
        "unexpected": [event for i, event in enumerate(observed) if not uses[i]],
        "wrong_target": wrong_target,
    }


def _interaction_boundaries(action, kind, to_source):
    refinement = action.get("refinement", {})
    if kind == "lift":
        points = {"departure": refinement.get("start")}
    elif kind == "placement":
        points = {"contact": action["placement_evidence"].get("contact"), "settled": refinement.get("end")}
    else:
        proof = action["supported_release_evidence"]
        points = {"opening": proof["visible_opening"]}
    return {name: [to_source(bracket[edge]) for edge in ("before", "after")]
            for name, bracket in points.items() if bracket is not None}


def score_interactions(spec, scenes, script):
    to_source = source_clock(spec.get("map"))
    by_scene = {scene.id: scene for scene in map(_scene_model, scenes)}
    references = {}
    for label in spec["label"]["events"]:
        if label["kind"] not in INTERACTIONS or label["id"] in references:
            raise ValueError(f"Invalid interaction label: {label}")
        references[label["id"]] = label
    observed = []
    unsupported_prose = []
    for scene in by_scene.values():
        actions = scene.confirmed_actions
        prose = _clauses(scene.summary, scene.hint, *scene.details, *scene.actions)
        for kind, (key, claim) in INTERACTIONS.items():
            facts = _clauses(*(action["text"] for action in actions if key in action))
            for action in actions:
                if proof := action.get(key):
                    observed.append({"scene_id": scene.id, "kind": kind, "text": action["text"],
                                     "subject": action.get("subject", ""), "support": proof["support"],
                                     "range": [to_source(action[edge]) for edge in ("start", "end")],
                                     "boundaries": _interaction_boundaries(action, kind, to_source)})
            unsupported_prose.extend({"scene_id": scene.id, "kind": kind, "claim": clause}
                                     for clause in sorted(prose - facts) if claim(clause))

    matches = {name: [i for i, event in enumerate(observed)
                      if label["kind"] == event["kind"] and overlap(label["active"], event["range"]) > 0]
               for name, label in references.items()}
    uses = Counter(i for candidates in matches.values() for i in candidates)
    events = {}
    for name, label in references.items():
        indices = matches[name]
        row = {"kind": label["kind"], "status": "missed"}
        actual = {}
        if len(indices) == 1 and uses[indices[0]] == 1:
            actual = observed[indices[0]]
            row.update(status="confirmed", output=actual)
            row["mismatches"] = [field for field in ("subject", "support") if (pattern := label.get(f"{field}_pattern"))
                                 and not re.search(pattern, actual[field], re.IGNORECASE)]
        elif indices:
            row.update(status="ambiguous", candidates=[observed[i] for i in indices])
        row["boundaries"] = {name: boundary_score(bracket, actual.get("boundaries", {}).get(name), None)
                             for name, bracket in label.get("boundaries", {}).items()}
        events[name] = row

    unsupported_narration = []
    for segment in load_narration_segments(script or {}):
        if not segment.enabled:
            continue
        citations = narration_action_witnesses(segment, by_scene)
        for clause in sorted(_clauses(segment.text)):
            for kind, (key, claim) in INTERACTIONS.items():
                if claim(clause) and not any(key in action for _, action in citations.get(clause, [])):
                    unsupported_narration.append({"segment_id": segment.id, "kind": kind, "claim": clause})
    return {"events": events, "observed": observed, "unexpected": [item for i, item in enumerate(observed) if not uses[i]],
            "unsupported_prose": unsupported_prose, "unsupported_narration": unsupported_narration}


def score_key_actions(spec, scenes, script):
    """Score source-backed action or posture occurrences at editorial interval precision."""
    to_source = source_clock(spec.get("map"))
    by_scene = {scene.id: scene for scene in map(_scene_model, scenes)}
    observed = []
    candidates = []
    unsupported = []
    forbidden = [re.compile(pattern, re.IGNORECASE) for pattern in spec["label"].get("forbidden_patterns", [])]

    def record_claims(scope, identifier, values):
        unsupported.extend({"scope": scope, "id": identifier, "claim": claim}
                           for claim in sorted(_clauses(*values)) if any(pattern.search(claim) for pattern in forbidden))

    for scene in by_scene.values():
        target = (scene.visibility or {}).get("target", "")
        for action in scene.confirmed_actions:
            occurrence = {"scene_id": scene.id, "kind": "action", "text": action["text"],
                          "subject": action.get("subject", target),
                          "range": list(map(to_source, action_source_range(action)))}
            if phases := confirmed_action_phase(action):
                occurrence["phases"] = {key: to_source(phases[key]) for key in ("before", "active", "after")}
            observed.append(occurrence)
        for fact in scene.retained_frame_facts:
            if fact.get("kind") == "key_pose" and fact["start"] < fact.get("middle", -1) < fact["end"]:
                observed.append({"scene_id": scene.id, "kind": "key_pose", "text": fact["text"], "subject": target,
                                 "range": [to_source(fact[side]) for side in ("start", "end")],
                                 "middle": to_source(fact["middle"])})
        candidates.extend({"scene_id": scene.id, "text": row["text"],
                           "range": [to_source(row[side]) for side in ("start", "end")]}
                          for row in scene.entity_event_candidates)
        record_claims("analysis", scene.id, [scene.summary, scene.hint, *scene.details, *scene.actions,
                                            *(row["text"] for row in observed if row["scene_id"] == scene.id)])

    citations: dict[tuple[int, str, float, float, str], set[str]] = {}
    for line in load_narration_segments(script or {}):
        if not line.enabled:
            continue
        record_claims("narration", line.id, [line.text])
        saved = line.action_evidence
        if saved and saved["narration"] == line.text:
            resolved = narration_witness_ranges(line, by_scene)
            alternatives = {}
            for witness in saved["witnesses"]:
                scene_id, kind = witness["scene_id"], witness.get("kind", "action")
                start, end = witness["start"], witness["end"]
                if any((item.scene_id, item.kind, item.start, item.end) == (scene_id, kind, start, end)
                       for item in resolved.get(witness["claim"], ())):
                    key = (scene_id, kind, to_source(start), to_source(end), witness["fact"])
                    alternatives.setdefault(witness["claim"], set()).add(key)
            for claim, keys in alternatives.items():
                if len(keys) == 1:
                    key, = keys
                    citations.setdefault(key, set()).add(claim)

    events = {}
    parsed_labels = []
    for label in spec["label"]["events"]:
        name, kind, span = label["id"], label["kind"], label["range"]
        phase = label.get("phase")
        if (name in {item[0] for item in parsed_labels} or kind not in {"key_pose", "action"} or len(span) != 2
                or not all(map(isfinite, span)) or not 0 <= span[0] < span[1]
                or (phase is not None and (kind != "action" or phase not in {"before", "active", "after"}))):
            raise ValueError(f"Invalid key action label: {label}")
        pattern = re.compile(label["pattern"], re.IGNORECASE)
        subject = re.compile(label.get("subject_pattern", ".*"), re.IGNORECASE)
        matches = [(idx, item) for idx, item in enumerate(observed) if item["kind"] == kind
                   and pattern.search(item["text"]) and overlap(span, item["range"]) > 0]
        attributed = [(idx, item) for idx, item in matches if subject.search(item["subject"])]
        verified = [(idx, item) for idx, item in attributed if phase is None
                    or span[0] <= item.get("phases", {}).get(phase, -1) <= span[1]]
        review = [item for item in candidates if pattern.search(item["text"]) and overlap(span, item["range"]) > 0]
        parsed_labels.append((name, kind, phase, label, matches, attributed, verified, review))

    # One observation may support distinct phases of the same action (e.g. before vs after),
    # but it must not double-count two separate repetition labels sharing the same (kind, phase).
    shared_claims: dict[tuple[str, str | None, int], int] = {}
    for _, kind, phase, _, _, _, verified, _ in parsed_labels:
        for idx, _ in verified:
            key = (kind, phase, idx)
            shared_claims[key] = shared_claims.get(key, 0) + 1

    for name, kind, phase, label, matches, attributed, verified, review in parsed_labels:
        verified_items = [item for _, item in verified]
        exclusive_verified = [item for idx, item in verified if shared_claims.get((kind, phase, idx), 0) == 1]
        if len(verified) > 1 or (verified and not exclusive_verified):
            events[name] = {"status": "ambiguous", "evidence": verified_items}
        elif exclusive_verified:
            evidence_kind = "frame_fact" if kind == "key_pose" else "action"
            spoken_pattern = re.compile(label.get("narration_pattern", label["pattern"]), re.IGNORECASE)
            cited = False
            for item in exclusive_verified:
                claims = citations.get((item["scene_id"], evidence_kind, *item["range"], item["text"]), ())
                if any(map(spoken_pattern.search, claims)):
                    cited = True
                    break
            events[name] = {"status": "confirmed", "evidence": exclusive_verified,
                            "missing_narration": None if script is None and label.get("narration")
                            else bool(label.get("narration") and not cited)}
        elif attributed:
            events[name] = {"status": "displaced", "evidence": [item for _, item in attributed], "expected_phase": phase}
        elif matches:
            events[name] = {"status": "misattributed", "evidence": [item for _, item in matches]}
        else:
            events[name] = {"status": "review_only" if review else "missed", "candidates": review}
    return {"events": events, "unsupported_claims": unsupported, "unexpected": observed if not events else []}


_WORKPIECE_WITNESSES = ("before", "changed_at", "retained_at")


def _workpiece_labels(label):
    items = label.get("effects")
    if not isinstance(items, list):
        raise TypeError("Expected a workpiece effect list; use an empty list for a negative control")
    has_label = set()
    for item in items:
        name = item.get("id") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name or name in has_label or _normalized_box(item.get("region")) is None:
            raise ValueError(f"Invalid workpiece effect: {item}")
        has_label.add(name)
        for witness in _WORKPIECE_WITNESSES:
            span = item.get(witness)
            if (not isinstance(span, list) or len(span) != 2
                    or any(type(time) not in (int, float) for time in span) or not 0 <= span[0] <= span[1] < float("inf")):
                raise ValueError(f"Invalid workpiece witness range for {name}: {witness}")
        for role in ("tool_pattern", "affected_pattern"):
            pattern = item.get(role)
            if not isinstance(pattern, str) or not pattern.strip():
                raise ValueError(f"Expected a participant pattern for {name}: {role}")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid participant pattern for {name}: {role}") from exc
    return items


def _matches_workpiece_effect(expected, observed):
    x, y = observed["point"]
    left, top, right, bottom = expected["region"]
    return (
        left <= x <= right and top <= y <= bottom
        and all(expected[key][0] <= observed[key] <= expected[key][1] for key in _WORKPIECE_WITNESSES)
    )


def _valid_workpiece_baseline(proof, entity, scene, previous):
    if "start" not in scene or proof["before"] >= scene["start"]:
        return "baseline_observation" not in proof
    baseline = proof.get("baseline_observation")
    if previous is None or not isinstance(baseline, dict) or _normalized_box(baseline.get("box")) is None:
        return False
    return _scene_model(scene).has_cross_window_workpiece_baseline(proof, entity, _scene_model(previous))


def score_workpiece_changes(spec, scenes):
    """Score measured results independently of unverified interaction text."""
    to_source = source_clock(spec.get("map"))
    labels = _workpiece_labels(spec["label"])
    observed = []
    invalid = []
    by_end = {scene["end"]: scene for scene in scenes if "end" in scene}
    for scene in scenes:
        entities = {item["id"]: item for item in scene.get("entities", [])}
        for event in scene.get("entity_event_candidates", []):
            roles = {row["entity_id"]: row["role"] for row in event["participants"]}
            for proof in event.get("workpiece_changes", []):
                tool, affected = proof.get("tool_id"), proof.get("affected_id")
                point = proof.get("point")
                times = [proof.get(key) for key in _WORKPIECE_WITNESSES]
                if (not isinstance(point, (list, tuple)) or len(point) != 2
                        or any(type(value) is not int or not 0 <= value <= 1000 for value in point)
                        or any(type(time) not in (int, float) for time in times)
                        or not 0 <= times[0] < times[1] < times[2] < float("inf")
                        or roles.get(tool) != "tool" or roles.get(affected) != "affected"
                        or tool not in entities or affected not in entities
                        or not _valid_workpiece_baseline(proof, entities[affected], scene, by_end.get(scene.get("start")))):
                    invalid.append({"scene_id": scene["id"], "proof": proof})
                    continue
                row = {key: to_source(value) for key, value in zip(_WORKPIECE_WITNESSES, times, strict=True)}
                if proof.get("registration") == "contact_anchor":
                    anchor = proof.get("contact_at")
                    if (type(anchor) not in (int, float) or not times[0] < anchor < times[1]
                            or not any((contact.get("tool_id"), contact.get("affected_id"), contact.get("time"))
                                       == (tool, affected, anchor) for contact in event.get("contact_observations", []))):
                        invalid.append({"scene_id": scene["id"], "proof": proof})
                        continue
                    row["contact_at"] = to_source(anchor)
                observed.append({**row, "scene_id": scene["id"], "point": point,
                                 "tool": entities[tool]["label"], "affected": entities[affected]["label"]})
    matches = {label["id"]: [i for i, row in enumerate(observed) if _matches_workpiece_effect(label, row)]
               for label in labels}
    used = Counter(index for items in matches.values() for index in items)
    effects = {}
    for label in labels:
        name = label["id"]
        candidates = matches[name]
        status = "missed"
        if candidates:
            if len(candidates) != 1 or used[candidates[0]] != 1:
                status = "ambiguous"
            else:
                row = observed[candidates[0]]
                roles_match = all(re.search(label[f"{role}_pattern"], row[role], re.IGNORECASE)
                                  for role in ("tool", "affected"))
                status = "localized" if roles_match else "misattributed"
        effects[name] = {"status": status, "reference": label, "matches": [observed[index] for index in candidates]}
    return {"effects": effects, "unexpected": [row for i, row in enumerate(observed) if i not in used], "invalid": invalid}


def _stages_for(spec):
    if spec.get("kind") in ANALYSIS_ONLY_CASES:
        return ("analyze",)
    if spec.get("kind") == "interaction":
        return ("analyze", "script")
    return ("analyze", "script", "preview")


def replay(spec, folder: Path, *, package_root: Path) -> None:
    folder.mkdir()
    cli = [
        sys.executable,
        "-m",
        "reachreel",
        "--ui-language",
        "en",
        "--no-cache",
    ]
    content_language = spec.get("content_language", "en")
    options = ["--config-path", str(spec["config"])] if "config" in spec else []
    pythonpath = os.pathsep.join(filter(None, (str(package_root), os.environ.get("PYTHONPATH"))))
    env = {"PYTHONPATH": pythonpath, "PYTHONDONTWRITEBYTECODE": "1"}
    stages = {}
    required = _stages_for(spec)
    stage_args = {
        "analyze": [
            "analyze",
            str(spec["source"]),
            "--workspace",
            str(folder),
            "--content-language",
            content_language,
        ]
    }
    if "preview" in required:
        stage_args["analyze"].append("--suggest-cuts")
    progress = folder / "stages.json"
    for stage in required:
        arguments = stage_args[stage]
        stages[stage] = {"status": "running", "returncode": None}
        atomic_write_json(progress, stages)
        start = time.monotonic()
        try:
            result = run([*cli, *arguments, *options, "--format", "json"], check=False, timeout=1600, env=env,
                         stderr_log=folder / f"{stage}.log")
            (folder / f"{stage}.json").write_text(result.stdout, encoding="utf-8")
            if stage == "analyze" and result.returncode == 0:
                job = Path(json.loads(result.stdout)["workdir"]).resolve()
                if not job.is_relative_to(folder.resolve()) or job == folder.resolve():
                    raise ValueError(f"Analysis returned a work directory outside the case: {job}")
                stage_args["script"] = ["script", str(job), "--content-language", content_language]
                stage_args["preview"] = ["suggest-cuts", str(job)]
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            stages[stage] = {"status": "failed", "seconds": round(time.monotonic() - start, 3),
                             "returncode": None, "error": str(exc)}
            atomic_write_json(progress, stages)
            break
        stages[stage] = {
            "status": "failed" if result.returncode else "finished",
            "seconds": round(time.monotonic() - start, 3),
            "returncode": result.returncode,
        }
        atomic_write_json(progress, stages)
        if result.returncode:
            break


def score_case(spec, folder: Path):
    stages = read_json(folder / "stages.json")
    row = {"status": "ok", "stages": stages}
    for stage in _stages_for(spec):
        result = stages.get(stage, {})
        if result.get("returncode") != 0:
            status = "stage_incomplete" if not result or result.get("status") == "running" else "stage_error"
            row.update(status=status, stage=stage)
            break
    if row.get("stage") == "analyze":
        return row
    analysis = read_json(folder / "analyze.json")
    if not analysis["ok"]:
        raise ValueError("Expected a successful analysis")
    scene_file = Path(analysis["output"]).resolve()
    job = scene_file.parent
    if not scene_file.is_relative_to(folder.resolve()):
        raise ValueError(f"Analysis must use the case work directory: {folder}")
    manifest = read_json(job / "manifest.json")
    if Path(manifest["video"]["path"]).resolve() != spec["source"]:
        raise ValueError(f"The processed source differs from the labeled source: {folder}")
    scenes = read_json(scene_file)["scenes"]
    row["quality_flags"] = manifest.get("quality_flags", [])
    if row["status"] == "ok" and any(flag["code"] in INCOMPLETE_ANALYSIS_CODES for flag in row["quality_flags"]):
        row["status"] = "partial_analysis"
    if spec["kind"] == "picture_change":
        if not scenes:
            raise ValueError("Picture change analysis returned no source windows")
        row["picture_changes"] = score_picture_changes(spec, scenes)
        return row
    if spec["kind"] == "subject_visibility":
        row["visibility"] = score_visibility(spec, scenes)
        return row
    if spec["kind"] == "workpiece_change":
        row["workpiece_changes"] = score_workpiece_changes(spec, scenes)
        return row

    script = None
    if row.get("stage") != "script":
        script_result = read_json(folder / "script.json")
        if not script_result["ok"] or job != Path(script_result["workdir"]).resolve():
            raise ValueError(f"Expected successful narration in the case work directory: {folder}")
        script = read_json(job / "script.json")
        row["narration_status"] = script.get("generation", {}).get("status")
    row["narration_checked"] = script is not None
    if spec["kind"] == "interaction":
        row["interactions"] = score_interactions(spec, scenes, script)
        return row

    if spec["kind"] == "cut_action":
        row["actions"] = score_actions(spec, scenes, script)
    elif spec["kind"] == "key_action":
        row["key_actions"] = score_key_actions(spec, scenes, script)
    if row.get("stage") in {"script", "preview"}:
        return row

    preview = read_json(folder / "preview.json")
    if not (preview["ok"] and preview["dry_run"]) or job != Path(preview["workdir"]).resolve():
        raise ValueError(f"Expected a successful dry-run cut preview in the case work directory: {folder}")
    if any(analysis[key] != preview[key] for key in ("source_revision", "analysis_revision")):
        raise ValueError(f"The cut preview used a different analysis revision: {folder}")
    if spec["kind"] != "cut_action":
        row["trims"] = score_trims(spec["label"], preview["cut_suggestions"])
    return row


def counts(cases):
    actions = [row["actions"] for row in cases.values() if "actions" in row]
    trims = [row["trims"] for row in cases.values() if "trims" in row]
    events = [event for row in actions for event in row["events"].values()]
    suggestions = [item for row in trims for item in row["suggestions"]]
    pictures = [row["picture_changes"] for row in cases.values() if "picture_changes" in row]
    picture_statuses = Counter(event["status"] for row in pictures for event in row["events"].values())
    visibility = [row["visibility"] for row in cases.values() if "visibility" in row]
    visibility_events = [event for row in visibility for event in row["events"].values()]
    interactions = [row["interactions"] for row in cases.values() if "interactions" in row]
    interaction_events = [event for row in interactions for event in row["events"].values()]
    workpieces = [row["workpiece_changes"] for row in cases.values() if "workpiece_changes" in row]
    workpiece_effects = [effect for row in workpieces for effect in row["effects"].values()]
    key_actions = [row["key_actions"] for row in cases.values() if "key_actions" in row]
    key_events = [item for row in key_actions for item in row["events"].values()]
    return {
        "cases_total": len(cases),
        "failed_cases": sum(row["status"] != "ok" for row in cases.values()),
        "action_events": dict(Counter(event["status"] for event in events)),
        "action_boundaries": dict(
            Counter(
                boundary["status"] for event in events for boundary in event["boundaries"].values()
            )
        ),
        "unmatched_confirmations": sum(row["unmatched_confirmations"] for row in actions),
        "duplicate_confirmations": sum(row["duplicate_confirmations"] for row in actions),
        "merged_confirmations": sum(row["merged_confirmations"] for row in actions),
        "false_cut_control_claims": sum(
            not row["events"] and bool(row["cut_claims"]) for row in actions
        ),
        "unsafe_trim_suggestions": sum(
            item["protected_overlap_seconds"] > 0 for item in suggestions
        ),
        "trim_suggestions_outside_labels": sum(not item["allowed_by"] for item in suggestions),
        "allowed_trim_windows_found": sum(len(row["allowed_windows_found"]) for row in trims),
        "allowed_trim_windows_missed": sum(len(row["allowed_windows_missed"]) for row in trims),
        "picture_change_events": dict(picture_statuses),
        "unexpected_picture_changes": sum(len(row["unexpected"]) for row in pictures),
        "visibility_events": dict(Counter(event["status"] for event in visibility_events)),
        "visibility_targets_missing": sum(not row["target_seen"] for row in visibility),
        "unexpected_visibility_events": sum(len(row["unexpected"]) for row in visibility),
        "wrong_visibility_targets": sum(len(row["wrong_target"]) for row in visibility),
        "delayed_visibility_identities": sum(event.get("identity_delay_ms", 0) > 0 for event in visibility_events),
        "interaction_events": dict(Counter(event["status"] for event in interaction_events)),
        "interaction_boundaries": dict(Counter(boundary["status"] for event in interaction_events
                                               for boundary in event["boundaries"].values())),
        "unexpected_interactions": sum(len(row["unexpected"]) for row in interactions),
        "incorrect_interaction_participants": sum(bool(event.get("mismatches")) for event in interaction_events),
        "unsupported_interaction_prose": sum(len(row["unsupported_prose"]) for row in interactions),
        "unsupported_interaction_narration": sum(len(row["unsupported_narration"]) for row in interactions),
        "workpiece_change_events": dict(Counter(effect["status"] for effect in workpiece_effects)),
        "unexpected_workpiece_changes": sum(len(row["unexpected"]) for row in workpieces),
        "invalid_workpiece_changes": sum(len(row["invalid"]) for row in workpieces),
        "key_action_events": dict(Counter(event["status"] for event in key_events)),
        "unsupported_key_action_claims": sum(len(row["unsupported_claims"]) for row in key_actions),
        "unexpected_key_actions": sum(len(row.get("unexpected", [])) for row in key_actions),
        "uncited_key_action_narration": sum(bool(event.get("missing_narration")) for event in key_events),
    }


def acceptance_failures(summary, *, strict: bool) -> dict[str, int]:
    gates = {
        name: summary[name]
        for name in (
            "failed_cases",
            "false_cut_control_claims",
            "unsafe_trim_suggestions",
            "unmatched_confirmations",
            "duplicate_confirmations",
            "merged_confirmations",
            "unexpected_picture_changes",
            "unexpected_visibility_events",
            "wrong_visibility_targets",
            "unexpected_interactions",
            "incorrect_interaction_participants",
            "unsupported_interaction_prose",
            "unsupported_interaction_narration",
            "unexpected_workpiece_changes",
            "invalid_workpiece_changes",
            "unsupported_key_action_claims",
            "unexpected_key_actions",
        )
    }
    pictures = summary["picture_change_events"]
    gates["ambiguous_picture_changes"] = pictures.get("ambiguous", 0)
    visibility = summary["visibility_events"]
    gates["ambiguous_visibility_events"] = visibility.get("ambiguous", 0)
    gates["wrong_visibility_edges"] = visibility.get("wrong_edge", 0)
    interactions = summary["interaction_events"]
    gates["ambiguous_interactions"] = interactions.get("ambiguous", 0)
    workpiece_changes = summary["workpiece_change_events"]
    gates["ambiguous_workpiece_changes"] = workpiece_changes.get("ambiguous", 0)
    gates["wrong_workpiece_participants"] = workpiece_changes.get("misattributed", 0)
    key_actions = summary["key_action_events"]
    gates["ambiguous_key_actions"] = key_actions.get("ambiguous", 0)
    gates["misattributed_key_actions"] = key_actions.get("misattributed", 0)
    if strict:
        gates.update(
            unconfirmed_action_events=sum(
                count for status, count in summary["action_events"].items() if status != "confirmed"
            ),
            unlocalized_action_boundaries=sum(
                count for status, count in summary["action_boundaries"].items()
                if status not in {"localized", "censored", "unobservable"}
            ),
            allowed_trim_windows_missed=summary["allowed_trim_windows_missed"],
            trim_suggestions_outside_labels=summary["trim_suggestions_outside_labels"],
            missed_picture_changes=pictures.get("missed", 0),
            displaced_picture_boundaries=pictures.get("displaced", 0),
            missed_visibility_events=visibility.get("missed", 0),
            displaced_visibility_boundaries=visibility.get("displaced", 0) + visibility.get("adjacent", 0),
            visibility_targets_missing=summary["visibility_targets_missing"],
            delayed_visibility_identities=summary["delayed_visibility_identities"],
            missed_interactions=interactions.get("missed", 0),
            missed_workpiece_changes=workpiece_changes.get("missed", 0),
            unconfirmed_key_actions=sum(key_actions.get(status, 0) for status in ("missed", "review_only", "displaced")),
            uncited_key_action_narration=summary["uncited_key_action_narration"],
            unlocalized_interaction_boundaries=sum(
                count for status, count in summary["interaction_boundaries"].items()
                if status not in {"localized", "unobservable"}
            ),
        )
    return {name: count for name, count in gates.items() if count}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", action="append", help="Run a named case. May be repeated.")
    parser.add_argument(
        "--score-only", action="store_true", help="Read previously recorded CLI outputs."
    )
    parser.add_argument("--strict", action="store_true", help="Require all labeled events, visible boundaries and trims.")
    args = parser.parse_args()
    try:
        matrix_path, output = args.matrix.resolve(), args.output.resolve()
        matrix_hash = hashlib.sha256(matrix_path.read_bytes()).hexdigest()
        matrix = read_json(matrix_path)
        selected = dict.fromkeys(args.case or matrix["cases"])
        if not selected:
            raise ValueError("The benchmark has no cases")
        checksums = {
            matrix_path.parent.parent / name / "labels.json": value
            for name, value in matrix.get("label_hashes", {}).items()
        }
        checksums[matrix_path] = matrix_hash
        for name in selected:
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", name):
                raise ValueError(f"Invalid case name: {name}")
            spec = matrix["cases"][name]
            if spec["kind"] not in {"cut_action", "editorial_trim", "interaction", "key_action", *ANALYSIS_ONLY_CASES}:
                raise ValueError(f"Unknown case kind: {spec['kind']}")
            for key in ("source", "config", "map"):
                if key in spec:
                    spec[key] = (matrix_path.parent / spec[key]).resolve()
                    if key != "source":
                        checksums[spec[key]] = file_digest(spec[key])
            label = spec["label"]
            digest = label.get("sha256") or label.get("clip_sha256") or label.get("input_sha256")
            if not digest:
                raise ValueError(f"Missing source SHA-256 for case: {name}")
            checksums[spec["source"]] = digest
        for path, expected in checksums.items():
            verify_hash(path, expected)
        package = Path(reachreel.__file__).resolve().parent
        scorer_revision = package_revision(package)
        scorer_rules_revision = file_digest(Path(__file__).resolve())
        # Load the claim patterns before the run so later workspace edits cannot change scoring.
        asserts_cut("")
        implementation = None
        if args.score_only:
            metadata = output / "implementation.json"
            if metadata.is_file():
                implementation = read_json(metadata)["package_sha256"]
            package_root = output / "implementation"
        else:
            output.mkdir(parents=True)
            package_root, implementation = freeze_package(package, output)
            if scorer_revision != implementation:
                raise ValueError("The ReachReel package changed during benchmark setup")
        provenance = {
            "matrix_sha256": matrix_hash,
            "analysis_package_sha256": implementation,
            "scoring_package_sha256": scorer_revision,
            "scoring_rules_sha256": scorer_rules_revision,
            "selected_cases": list(selected),
        }
        cases = {}

        def publish_progress(status: str, current_case: str | None = None) -> None:
            if not args.score_only:
                atomic_write_json(output / "benchmark-progress.json", {
                    **provenance, "status": status, "current_case": current_case, "cases": cases,
                })

        for name in selected:
            publish_progress("running", name)
            print(f"Benchmark case: {name}", file=sys.stderr, flush=True)
            try:
                spec, folder = matrix["cases"][name], output / name
                if not args.score_only:
                    replay(spec, folder, package_root=package_root)
                cases[name] = score_case(spec, folder)
            except (OSError, TypeError, ValueError, KeyError, RuntimeError) as exc:
                cases[name] = {"status": "case_error", "error": str(exc)}
            print(f"{name}: {cases[name]['status']}", file=sys.stderr, flush=True)
        publish_progress("verifying")
        for path, expected in checksums.items():
            verify_hash(path, expected)
        if implementation is not None and implementation != package_revision(
            package_root / "reachreel"
        ):
            raise ValueError("The benchmark's frozen ReachReel package changed")
        summary = counts(cases)
        failures = acceptance_failures(summary, strict=args.strict)
        report = {
            **provenance,
            "counts": summary,
            "acceptance": {"strict": args.strict, "passed": not failures, "failures": failures},
            "cases": cases,
        }
        atomic_write_json(output / "benchmark-assessment.json", report)
        publish_progress("finished")
        print(json.dumps(summary, indent=2))
        return int(bool(failures))
    except (OSError, ValueError, KeyError) as exc:
        print(f"Benchmark error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
