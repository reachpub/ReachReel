"""Shared domain models."""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, NotRequired, TypedDict


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    audio_channels: int = 0
    audio_sample_rate: int = 0
    rotation: float = 0.0
    # Encoded (pre-rotation) frame size. ``width``/``height`` are display pixels.
    coded_width: int = 0
    coded_height: int = 0

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 16 / 9


@dataclass
class QualityFlag:
    """Structured degradation notice stored in manifest.json.

    ``code`` and ``params`` are the language-neutral contract; the CLI and the
    future panel render a localized message from them.
    """

    code: str
    params: dict[str, Any] = field(default_factory=dict)
    severity: str = "warning"  # warning | error

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def merge_quality_flags(
    *groups: Iterable[QualityFlag | dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Merge flag groups, preserving first-seen order and dropping duplicates."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in groups:
        for flag in group or []:
            if isinstance(flag, QualityFlag):
                item = flag.to_dict()
            elif isinstance(flag, dict):
                item = dict(flag)
            else:
                continue
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged


class ActionBoundary(TypedDict):
    before: float
    after: float
    evidence: str


class CutEvidence(TypedDict):
    """Observed entry on the source clock with both objects independently tracked."""

    before: float
    after: float
    workpiece_before: tuple[int, int, int, int]
    workpiece_after: tuple[int, int, int, int]
    knife_before: tuple[int, int, int, int]
    knife_after: tuple[int, int, int, int]
    camera_motion_px: float
    relative_motion_px: float
    evidence: str


class ActionVisibilityGap(TypedDict):
    time: float
    state: Literal["tracking_lost", "occluded", "reappeared"]


class MotionEvidence(TypedDict):
    before: float
    after: float
    box_before: tuple[int, int, int, int]
    box_after: tuple[int, int, int, int]
    raw_motion_px: float
    camera_motion_px: float
    relative_motion_px: float
    samples: int
    evidence: NotRequired[str]


class PlacementEvidence(TypedDict):
    support: str
    rest_confirmed_at: float
    analysis_window: NotRequired[float]
    contact: NotRequired[ActionBoundary]


class LiftEvidence(TypedDict):
    support: str
    supported_at: float


class SupportedReleaseEvidence(TypedDict):
    support: str
    held_at: float
    tracked_from: float
    clear_at: float
    clearance_evidence: str
    visible_opening: ActionBoundary
    object_box: tuple[int, int, int, int]
    grip_box: tuple[int, int, int, int]


class CutMotionReview(TypedDict):
    peak: float
    residual: float


class ActionPhaseEvidence(TypedDict):
    """Three independently reviewed states on the source clock."""

    before: float
    active: float
    after: float
    context_end: float
    observations: tuple[str, str, str]
    identity: str
    relation: NotRequired[dict[str, str]]
    wording_status: NotRequired[Literal["verified", "withheld"]]


class TimedAction(TypedDict):
    """A candidate change bounded by two sampled source frames."""

    text: str
    start: float
    end: float
    from_frame: int
    to_frame: int
    subject: NotRequired[str]
    onset: NotRequired[Literal["blade_contact"]]
    start_censor: NotRequired[Literal["left"]]
    completion: NotRequired[Literal["blade_clear", "piece_separated"]]
    cut_evidence: NotRequired[CutEvidence]
    motion_evidence: NotRequired[MotionEvidence]
    placement_evidence: NotRequired[PlacementEvidence]
    lift_evidence: NotRequired[LiftEvidence]
    supported_release_evidence: NotRequired[SupportedReleaseEvidence]
    phase_evidence: NotRequired[ActionPhaseEvidence]
    cut_review: NotRequired[CutMotionReview]
    refinement: NotRequired[dict[str, ActionBoundary]]
    visibility_gap: NotRequired[ActionVisibilityGap]


def action_source_range(action: TimedAction) -> tuple[float, float]:
    """Cover the observed action and the frames that substantiate it."""
    samples = [action["start"], action["end"]]
    if cut := action.get("cut_evidence"):
        samples.extend((cut["before"], cut["after"]))
    if motion := action.get("motion_evidence"):
        samples.extend((motion["before"], motion["after"]))
    if placement := action.get("placement_evidence"):
        samples.append(placement["rest_confirmed_at"])
        if contact := placement.get("contact"):
            samples.extend((contact["before"], contact["after"]))
    if lift := action.get("lift_evidence"):
        samples.append(lift["supported_at"])
    if release := action.get("supported_release_evidence"):
        opening = release["visible_opening"]
        samples.extend((release["held_at"], opening["before"], opening["after"], release["clear_at"]))
    if phase := confirmed_action_phase(action):
        samples.extend((phase["before"], phase["after"]))
    return min(samples), max(samples)


def confirmed_action_phase(action: TimedAction) -> ActionPhaseEvidence | None:
    phase = action.get("phase_evidence")
    if phase and (
        0 <= phase["before"] < phase["active"] == action["start"] < phase["after"] == action["end"]
        <= phase["context_end"] < float("inf")
        and len(phase["observations"]) == 3 and all(value.strip() for value in phase["observations"])
        and phase["identity"].strip()
    ):
        return phase
    return None


class VisibilityObservation(TypedDict):
    frame: int
    time: float
    state: Literal["visible", "tracking_lost", "occluded", "reappeared"]
    evidence: NotRequired[str]
    occluder: NotRequired[str]


class ShortTrackObservation(TypedDict):
    time: float
    state: Literal["visible", "tracking_lost", "occluded", "reappeared"]
    box: NotRequired[tuple[int, int, int, int]]
    predicted_box: NotRequired[tuple[int, int, int, int]]
    blocker_box: NotRequired[tuple[int, int, int, int]]
    occluder: NotRequired[str]
    evidence: NotRequired[str]


FrameEdge = Literal["left", "right", "top", "bottom"]


class FrameExitEvidence(TypedDict):
    edge: FrameEdge
    anchor: float
    anchor_box: tuple[int, int, int, int]
    before: float
    after: float
    clear_at: float
    supporting_strips: int


class FrameArrival(TypedDict):
    clear_before: float
    before: float
    after: float
    verified_at: float
    verified_box: tuple[int, int, int, int]
    supporting_strips: int
    matched_features: int


class FrameReturnEvidence(FrameArrival):
    edge: FrameEdge
    exit_scene: int
    exit_anchor: float
    exit_clear_at: float
    evidence: str
    identity_anchor_at: NotRequired[float]
    track_anchor_at: NotRequired[float]


def frame_return_evidence_end(proof: FrameReturnEvidence) -> float:
    """Return the last source frame needed to support a confirmed reentry."""
    return max(proof["verified_at"], proof.get("identity_anchor_at", 0.0), proof.get("track_anchor_at", 0.0))


class SubjectVisibility(TypedDict):
    target: str
    anchor_frame: int
    anchor_box: NotRequired[tuple[int, int, int, int]]
    observations: list[VisibilityObservation]
    short_track: NotRequired[list[ShortTrackObservation]]
    camera_only_motion: NotRequired[MotionEvidence]
    frame_exit: NotRequired[FrameExitEvidence]
    frame_return: NotRequired[FrameReturnEvidence]


def visibility_return_witnesses(visibility: SubjectVisibility) -> list[tuple[float, float]]:
    """Pair confirmed absence or occlusion with a verified sighting."""
    states_by_time: dict[float, set[str]] = {}
    for row in (*visibility["observations"], *visibility.get("short_track", [])):
        states_by_time.setdefault(row["time"], set()).add(row["state"])
    witnesses = []
    occluded_at = None
    for timestamp, states in sorted(states_by_time.items()):
        seen = bool(states & {"visible", "reappeared"})
        if "occluded" in states:
            if not seen:
                occluded_at = timestamp
        elif seen and occluded_at is not None:
            witnesses.append((occluded_at, timestamp))
            occluded_at = None
    if frame_return := visibility.get("frame_return"):
        witnesses.append((frame_return["before"], frame_return_evidence_end(frame_return)))
    return sorted(set(witnesses))


def action_visibility_gap(action: TimedAction, visibility: SubjectVisibility | None) -> ActionVisibilityGap | None:
    """Return the earliest sampled loss of continuity in a linked source action."""
    if "visibility_gap" in action:
        return action["visibility_gap"]
    if visibility is None or action.get("subject") != visibility["target"]:
        return None
    start, end = action["start"], action["end"]
    if phase := confirmed_action_phase(action):
        start = phase["before"]
    gaps: list[ActionVisibilityGap] = []
    if (exit_proof := visibility.get("frame_exit")) and start <= exit_proof["after"] <= end:
        gaps.append({"time": exit_proof["after"], "state": "tracking_lost"})
    if (frame_return := visibility.get("frame_return")) and (
        start < frame_return["verified_at"] and frame_return["clear_before"] <= end
    ):
        gaps.append({"time": max(start, frame_return["clear_before"]), "state": "tracking_lost"})
    for row in (*visibility["observations"], *visibility.get("short_track", [])):
        time, state = row["time"], row["state"]
        if (start <= time <= end and state in ("tracking_lost", "occluded")) or (
            start < time <= end and state == "reappeared"
        ):
            gaps.append({"time": time, "state": state})
    return min(gaps, key=lambda gap: gap["time"], default=None)


class PictureChange(TypedDict):
    """A scored abrupt change or a measured gradual source interval."""

    time: float
    score: NotRequired[float]
    kind: Literal["picture_change", "flash", "continuous_camera_motion", "dissolve",
                  "fade_from_black", "fade_to_black"]
    start: NotRequired[float]
    end: NotRequired[float]
    fit_error: NotRequired[float]


class ShotVisibility(TypedDict):
    start: float
    end: float
    visibility: SubjectVisibility


def gradual_picture_range(change: PictureChange) -> tuple[float, float] | None:
    if change["kind"] in {"dissolve", "fade_from_black", "fade_to_black"}:
        start, end = change.get("start"), change.get("end")
        if start is not None and end is not None and start < end:
            return start, end
    return None


def _picture_barriers(changes: list[PictureChange]) -> list[tuple[float, float]]:
    barriers = []
    for change in changes:
        if change["kind"] == "picture_change":
            barriers.append((change["time"], change["time"]))
        elif interval := gradual_picture_range(change):
            barriers.append(interval)
    return sorted(barriers)


class FrameFact(TypedDict):
    """A visible state supported by two decoded source frames."""

    text: str
    start: float
    end: float
    kind: NotRequired[Literal["key_pose"]]
    middle: NotRequired[float]


class EntityLocalization(TypedDict):
    box: tuple[int, int, int, int]
    coarse_box: tuple[int, int, int, int]
    method: Literal["whole_frame", "whole_frame_and_crop"]
    crop_box: NotRequired[tuple[int, int, int, int]]


class EntityObservation(TypedDict):
    time: float
    box: tuple[int, int, int, int]
    localization: NotRequired[EntityLocalization]


class EntityContinuity(TypedDict):
    entity_id: str
    before: float
    after: float
    before_box: tuple[int, int, int, int]
    tracked_box: tuple[int, int, int, int]
    evidence: str


class SceneEntity(TypedDict):
    id: str
    label: str
    kind: str
    observations: list[EntityObservation]
    continued_from: NotRequired[EntityContinuity]


class EntityParticipant(TypedDict):
    entity_id: str
    role: str


class EntityContactObservation(TypedDict):
    time: float
    tool_id: str
    affected_id: str
    point: tuple[int, int]


class EntityWorkpieceBaseline(TypedDict):
    entity_id: str
    box: tuple[int, int, int, int]


class EntityWorkpieceChange(TypedDict):
    tool_id: str
    affected_id: str
    before: float
    changed_at: float
    retained_at: float
    point: tuple[int, int]
    radius_px: int
    changed_pixels: int
    compared_pixels: int
    changed_fraction: float
    surrounding_fraction: float
    alignment_offsets: NotRequired[tuple[tuple[int, int], ...]]
    registration: NotRequired[Literal["surface_sequence", "contact_anchor"]]
    contact_at: NotRequired[float]
    baseline_observation: NotRequired[EntityWorkpieceBaseline]


class EntityEventCandidate(TypedDict):
    text: str
    start: float
    end: float
    participants: list[EntityParticipant]
    contact_observations: NotRequired[list[EntityContactObservation]]
    workpiece_changes: NotRequired[list[EntityWorkpieceChange]]


@dataclass
class Scene:
    id: int
    start: float
    end: float
    frames: list[str] = field(default_factory=list)
    summary: str = ""
    details: list[str] = field(default_factory=list)
    mood: str = ""
    place: str = ""
    hint: str = ""
    subjects: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    frame_times: list[float] = field(default_factory=list)
    timed_actions: list[TimedAction] = field(default_factory=list)
    visibility: SubjectVisibility | None = None
    source_start_kind: Literal["source_start", "picture_change", "analysis_window"] | None = None
    source_end_kind: Literal["source_end", "picture_change", "analysis_window"] | None = None
    picture_changes: list[PictureChange] = field(default_factory=list)
    shot_visibility: list[ShotVisibility] = field(default_factory=list)
    kept_source_spans: list[tuple[float, float]] | None = field(default=None, repr=False, compare=False)
    frame_facts: list[FrameFact] = field(default_factory=list)
    entities: list[SceneEntity] = field(default_factory=list)
    entity_event_candidates: list[EntityEventCandidate] = field(default_factory=list)
    shot_role: str = ""
    worth_speaking: int | None = None
    highlight: str = ""
    skip_reason: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def shot_spans(self) -> list[tuple[float, float]]:
        """Return half-open source ranges for frame extraction and analysis."""
        spans = []
        cursor = self.start
        for start, end in _picture_barriers(self.picture_changes):
            if cursor < start < self.end:
                spans.append((cursor, start))
            if start < self.end:
                cursor = max(cursor, end)
        if cursor < self.end:
            spans.append((cursor, self.end))
        return spans

    def has_cross_window_workpiece_baseline(
        self, proof: EntityWorkpieceChange, entity: SceneEntity, previous: Scene,
    ) -> bool:
        """Check the earlier material identity and one continuous shot across the two windows."""
        baseline = proof.get("baseline_observation")
        link = entity.get("continued_from")
        if (self.source_start_kind != "analysis_window" or previous.source_end_kind != "analysis_window"
                or previous.end != self.start or proof.get("registration") != "surface_sequence"
                or baseline is None or link is None or baseline["entity_id"] != link["entity_id"]):
            return False
        before, changed, retained = proof["before"], proof["changed_at"], proof["retained_at"]
        return (
            0 <= before <= link["before"] < self.start <= link["after"] <= changed < retained
            and retained - before <= 8
            and any(start == self.start and retained < end for start, end in self.shot_spans)
            and any(start <= before and end == previous.end for start, end in previous.shot_spans)
            and any(item["id"] == link["entity_id"] for item in previous.entities)
        )

    def action_crosses_picture_change(self, action: TimedAction) -> bool:
        """Check source witnesses even when this window has been projected onto an edit."""
        first, last = action_source_range(action)
        for bracket in action.get("refinement", {}).values():
            first, last = min(first, bracket["before"]), max(last, bracket["after"])
        return self._crosses_picture_change(first, last)

    def _crosses_picture_change(self, first: float, last: float) -> bool:
        return any(first < end and start <= last for start, end in _picture_barriers(self.picture_changes))

    @property
    def visibility_tracks(self) -> list[SubjectVisibility]:
        return [*([self.visibility] if self.visibility is not None else []),
                *(shot["visibility"] for shot in self.shot_visibility)]

    def visibility_returns(self, track: SubjectVisibility) -> list[tuple[float, float]]:
        """Resolve original return pairs inside one retained source clip and shot."""
        return [(start, end) for start, end in visibility_return_witnesses(track)
                if not self._crosses_picture_change(start, end) and (
                    self.kept_source_spans is None
                    or any(left <= start < end < right for left, right in self.kept_source_spans)
                )]

    @property
    def retained_frame_facts(self) -> list[FrameFact]:
        """Return observations whose two witnesses share one kept source clip."""
        return [fact for fact in self.frame_facts
                if 0 <= fact["start"] < fact["end"] < float("inf")
                and not self._crosses_picture_change(fact["start"], fact["end"])
                and (self.kept_source_spans is None or any(
                    left <= fact["start"] < fact["end"] < right for left, right in self.kept_source_spans
                ))]

    @property
    def interrupted_action_texts(self) -> set[str]:
        interrupted, intact = set(), set()
        for action in self.timed_actions:
            if not action["text"]:
                continue
            texts = interrupted if self.action_crosses_picture_change(action) else intact
            texts.add(action["text"])
        return interrupted - intact

    @property
    def untimed_actions(self) -> list[str]:
        candidates = {action["text"] for action in self.timed_actions if action["text"]}
        return [action for action in self.actions if action not in candidates]

    @property
    def confirmed_actions(self) -> list[TimedAction]:
        """Actions supported by independent evidence within the same visible shot."""
        return [
            action for action in self.timed_actions
            if "cut_review" not in action and not self.action_crosses_picture_change(action)
            and action_visibility_gap(action, self.visibility) is None and (
                (action.get("onset") == "blade_contact" and action.get("cut_evidence"))
                or action.get("motion_evidence") or action.get("placement_evidence") or action.get("lift_evidence")
                or action.get("supported_release_evidence") or confirmed_action_phase(action)
            )
        ]

    @property
    def confirmed_cut_actions(self) -> list[TimedAction]:
        return [
            action for action in self.confirmed_actions
            if action.get("onset") == "blade_contact" and action.get("cut_evidence")
        ]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("kept_source_spans")
        data["duration"] = round(self.duration, 3)
        if not self.frame_times:
            data.pop("frame_times")
        if not self.timed_actions:
            data.pop("timed_actions")
        if not self.entities:
            data.pop("entities")
        if not self.entity_event_candidates:
            data.pop("entity_event_candidates")
        if self.visibility is None:
            data.pop("visibility")
        if self.source_start_kind is None:
            data.pop("source_start_kind")
        if self.source_end_kind is None:
            data.pop("source_end_kind")
        if not self.picture_changes:
            data.pop("picture_changes")
        if not self.shot_visibility:
            data.pop("shot_visibility")
        if not self.frame_facts:
            data.pop("frame_facts")
        if not self.shot_role:
            data.pop("shot_role")
        if self.worth_speaking is None:
            data.pop("worth_speaking")
        if not self.highlight:
            data.pop("highlight")
        if not self.skip_reason:
            data.pop("skip_reason")
        return data


class NarrationActionWitness(TypedDict):
    claim: str
    scene_id: int
    fact: str
    start: float
    end: float
    relation: NotRequired[Literal["paraphrase"]]
    kind: NotRequired[Literal["visibility_return", "frame_fact"]]


class NarrationActionEvidence(TypedDict):
    narration: str
    witnesses: list[NarrationActionWitness]


@dataclass
class NarrationSegment:
    id: int
    scene_ids: list[int]
    text: str
    audio_path: str = ""
    duration: float = 0.0
    start: float = 0.0
    end: float = 0.0
    tts_speed: float = 1.0
    instruct: str = ""
    voice: str = ""
    speed: float = 0.0
    start_override: float | None = None
    gain_db: float = 0.0
    audio_override: str = ""
    enabled: bool = True
    action_evidence: NarrationActionEvidence | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if not self.instruct:
            data.pop("instruct", None)
        if not self.voice:
            data.pop("voice", None)
        if self.speed <= 0:
            data.pop("speed", None)
        if self.start_override is None:
            data.pop("start_override", None)
        if abs(self.gain_db) < 1e-6:
            data.pop("gain_db", None)
        if not self.audio_override:
            data.pop("audio_override", None)
        if self.enabled:
            data.pop("enabled", None)
        if self.action_evidence is None or self.action_evidence["narration"] != self.text:
            data.pop("action_evidence", None)
        return data


def _load_action_evidence(value: Any, narration: str) -> NarrationActionEvidence | None:
    if not isinstance(value, dict) or value.get("narration") != narration:
        return None
    rows = value.get("witnesses")
    if not isinstance(rows, list):
        return None
    witnesses: list[NarrationActionWitness] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        claim, fact, scene_id = row.get("claim"), row.get("fact"), row.get("scene_id")
        start, end = row.get("start"), row.get("end")
        if not isinstance(claim, str) or not claim.strip() or not isinstance(fact, str) or not fact.strip():
            continue
        if type(scene_id) is not int or type(start) not in (int, float) or type(end) not in (int, float):
            continue
        if not 0 <= start <= end < float("inf"):
            continue
        witness: NarrationActionWitness = {"claim": claim, "fact": fact, "scene_id": scene_id, "start": start, "end": end}
        if row.get("relation") == "paraphrase":
            witness["relation"] = "paraphrase"
        if (kind := row.get("kind")) in ("visibility_return", "frame_fact"):
            witness["kind"] = kind
        witnesses.append(witness)
    return {"narration": narration, "witnesses": witnesses} if witnesses else None


def load_narration_segments(data: dict[str, Any]) -> list[NarrationSegment]:
    """Read saved segments and accept citations tied to their exact text."""
    result = []
    items = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            raw_start_override = item.get("start_override")
            start_override = (
                float(raw_start_override)
                if raw_start_override is not None and raw_start_override != ""
                else None
            )
            narration = str(item["text"])
            result.append(
                NarrationSegment(
                    id=int(item["id"]),
                    scene_ids=[int(x) for x in item.get("scene_ids", [])],
                    text=narration,
                    audio_path=str(item.get("audio_path") or ""),
                    duration=float(item.get("duration") or 0),
                    start=float(item.get("start") or 0),
                    end=float(item.get("end") or 0),
                    tts_speed=float(item.get("tts_speed") or 1.0),
                    instruct=str(item.get("instruct") or "").strip(),
                    voice=str(item.get("voice") or "").strip(),
                    speed=float(item.get("speed") or 0.0),
                    start_override=start_override,
                    gain_db=float(item.get("gain_db") or 0.0),
                    audio_override=str(item.get("audio_override") or "").strip(),
                    enabled=bool(item.get("enabled", True)),
                    action_evidence=_load_action_evidence(item.get("action_evidence"), narration),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return result

@dataclass
class Cue:
    start: float
    end: float
    text: str
