"""Narration script generation with a local LLM."""
from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Literal, NamedTuple

from ..core.util import clamp
from ..domain.models import (
    NarrationActionWitness,
    NarrationSegment,
    Scene,
    TimedAction,
    action_source_range,
    confirmed_action_phase,
    frame_return_evidence_end,
)
from ..domain.profile import VideoProfile
from ..domain.timeline import common_timing_windows
from ..engines.vlm import OllamaClient, OllamaError, subject_claim_conflicts
from ..prompts import (
    SUPPORT_EVIDENCE,
    asserts_cut,
    asserts_supported_release,
    asserts_target_return,
    asserts_visual_count,
    load_prompt,
    text,
)

LOG = logging.getLogger("reachreel.generation.script")
_MIN_SPOKEN_SECONDS = 1.0
_FIT_TOLERANCE_SECONDS = .001


@dataclass(frozen=True)
class NarrationPlan:
    strategy: str
    focus: str
    target_chars: int
    suggested_segments: int
    editing_approach: str = ""
    language_style: str = ""
    reason: str = ""
    audio_approach: str = ""
    style_override: str = ""
    version: int = 2

    @property
    def contextual(self) -> bool:
        return self.strategy in {"observe", "narrate", "inform"}


def resolve_narration_plan(
    profile: VideoProfile | None, *, duration: float, cps: float, density: float,
    start_offset: float, tail_padding: float,
    style: str = "", style_preset: str = "oral", has_audio: bool = True,
) -> NarrationPlan:
    strategy = profile.narration_strategy if profile else "describe_action"
    focus = (profile.editorial_focus or profile.intent or profile.subject) if profile else ""
    available = max(0.0, duration - start_offset - tail_padding)
    amount = clamp(density, 0.2, 1.0)
    if duration > 180:
        count = max(1, min(36, round(duration / 25)))
    else:
        count = max(1, min(10, round(duration / 14)))
    if strategy == "observe":
        amount *= 0.8 if duration < 60 else 0.55
        count = max(1, count // 2)
    elif strategy == "narrate":
        amount *= 0.8
    # Leave at least 1 second of breathing room and cap at 80% on short contextual clips.
    if strategy in {"observe", "narrate"} and duration < 60:
        max_spoken = max(0.0, min(available * 0.8, duration - 1.0))
        budget = int(max_spoken * cps)
    elif strategy != "describe_action":
        budget = int(available * cps * amount)
    else:
        budget = int(duration * cps * amount)
    audio = "source_first" if strategy in {"silent", "observe"} else "voice_with_source"
    if not has_audio:
        audio = "picture_only" if strategy == "silent" else "voice_without_source"
    return NarrationPlan(
        strategy, focus, 0 if strategy == "silent" else max(12, budget), 0 if strategy == "silent" else count,
        editing_approach=profile.recommended_editing if profile else "",
        language_style=profile.recommended_language if profile else "",
        reason=(profile.editorial_reason or profile.intent) if profile else "",
        audio_approach=audio,
        style_override=style.strip() or (style_preset if style_preset != "oral" else ""),
    )
_CLAUSE_BOUNDARY = re.compile(r"[。！？；，!?;,]|\.\s+")


def _rejected(
    stage: str, reason: str, segment: NarrationSegment | None = None, *,
    row: int | None = None, finish_reason: str | None = None,
) -> None:
    LOG.warning(
        "Narration rejected stage=%s segment_id=%s scene_ids=%s reason=%s%s",
        stage, segment.id if segment else row if row is not None else "-",
        ",".join(map(str, segment.scene_ids)) if segment else "-", reason,
        f" finish_reason={finish_reason}" if finish_reason else "",
    )


class NarrationSourceRange(NamedTuple):
    scene_id: int
    start: float
    end: float
    kind: Literal["action", "visibility_return", "frame_fact"]
    visible_from: float | None = None
    context_end: float | None = None

    @property
    def playback_start(self) -> float:
        if self.visible_from is not None:
            return self.visible_from
        return self.end if self.kind == "visibility_return" else self.start

    @property
    def playback_end(self) -> float:
        return self.context_end if self.context_end is not None else self.end


def scene_claim_conflicts(scene: Scene, value: str) -> bool:
    if subject_claim_conflicts(value, scene.visibility):
        return True
    if asserts_supported_release(value) and not any(
        action.get("supported_release_evidence") for action in scene.confirmed_actions
    ):
        return True
    referenced: dict[str, bool] = {}
    for track in scene.visibility_tracks:
        target = track["target"].casefold()
        if asserts_target_return(value, target):
            referenced[target] = referenced.get(target, False) or bool(scene.visibility_returns(track))
    return not all(referenced.values())


def _narratable(scene: Scene, value: str) -> bool:
    if not value.strip() or value in scene.interrupted_action_texts or scene_claim_conflicts(scene, value):
        return False
    if scene.frame_facts:
        available = _clauses(*(fact["text"] for fact in scene.retained_frame_facts))
        known = _clauses(*(fact["text"] for fact in scene.frame_facts))
        if (_clauses(value) & known) - available:
            return False
    for matches, proof in SUPPORT_EVIDENCE:
        if matches(value) and not any(
            action["text"] == value and action.get(proof) for action in scene.confirmed_actions
        ):
            return False
    return not asserts_cut(value) or any(action["text"] == value for action in scene.confirmed_cut_actions)


def _observed_actions(scene: Scene) -> list[str]:
    return [
        *_confirmed_action_texts(scene),
        *[action for action in scene.untimed_actions if _narratable(scene, action)],
    ]


def _confirmed_action_texts(scene: Scene) -> list[str]:
    return [action["text"] for action in scene.confirmed_actions if _narratable(scene, action["text"])]


def _scene_table(scenes: list[Scene], content_language: str = "zh") -> str:
    english = content_language == "en"
    lines = []
    separator = "; " if english else "；"
    list_separator = ", " if english else "、"
    for scene in scenes:
        poses = list(dict.fromkeys(fact["text"] for fact in scene.retained_frame_facts
                                   if fact.get("kind") == "key_pose" and _narratable(scene, fact["text"])))
        descriptions = dict.fromkeys([*(fact["text"] for fact in scene.retained_frame_facts
                                        if fact.get("kind") != "key_pose"), *scene.details])
        details = separator.join([value for value in descriptions if _narratable(scene, value)][:4])
        subjects = list_separator.join([value for value in scene.subjects if _narratable(scene, value)][:4])
        timed = list_separator.join(list(dict.fromkeys(_confirmed_action_texts(scene)))[:3])
        actions = list_separator.join([action for action in scene.untimed_actions if _narratable(scene, action)][:3])
        parts = [
            f"{scene.id}. {scene.start:.1f}-{scene.end:.1f}s",
            text(
                content_language,
                "script.table.place",
                value=scene.place if _narratable(scene, scene.place) else text(content_language, "vlm.unknown"),
            ),
            text(
                content_language,
                "script.table.description",
                value=scene.summary if _narratable(scene, scene.summary) else text(content_language, "script.table.none"),
            ),
        ]
        if subjects:
            parts.append(text(content_language, "script.table.subjects", value=subjects))
        if timed:
            parts.append(text(content_language, "script.table.confirmed_actions", value=timed))
        if poses:
            parts.append(text(content_language, "script.table.key_poses", value=separator.join(poses)))
        if actions:
            parts.append(text(content_language, "script.table.actions", value=actions))
        if details:
            parts.append(text(content_language, "script.table.details", value=details))
        if scene.shot_role:
            parts.append(text(content_language, "script.table.shot_role", value=scene.shot_role))
        if scene.worth_speaking is not None:
            parts.append(text(content_language, "script.table.worth_speaking", value=scene.worth_speaking))
        if scene.highlight:
            parts.append(text(content_language, "script.table.highlight", value=scene.highlight))
        if _narratable(scene, scene.mood):
            parts.append(text(content_language, "script.table.mood", value=scene.mood))
        if _narratable(scene, scene.hint):
            parts.append(text(content_language, "script.table.angle", value=scene.hint))
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def curated_travel_scenes(scenes: list[Scene]) -> tuple[list[Scene], bool]:
    """Select worth-speaking beats for bottom-up travel narration.

    Returns ``(eligible_scenes, has_curation)``. When no scene carries
    ``shot_role`` or ``worth_speaking`` metadata (legacy action mode or older
    ``scenes.json``), returns ``(scenes, False)`` unchanged.
    """
    has_curation = any(
        scene.shot_role or scene.worth_speaking is not None for scene in scenes
    )
    if not has_curation:
        return scenes, False
    non_skipped = [
        scene for scene in scenes
        if scene.shot_role not in {"filler", "occluded"}
        and (scene.worth_speaking is None or scene.worth_speaking >= 3)
    ]
    if not non_skipped:
        return [], True
    heroes = [
        scene for scene in non_skipped
        if scene.shot_role == "hero" or (scene.worth_speaking is not None and scene.worth_speaking >= 4)
    ]
    return (heroes if heroes else non_skipped), True


def _profile_block(profile: VideoProfile | None, content_language: str) -> str:
    """Render the whole-video answer as prompt context for the script model."""
    if profile is None:
        return ""
    strategy_name = text(content_language, f"script.strategy_name.{profile.narration_strategy}")
    genre_name = text(content_language, f"script.genre_name.{profile.genre}")
    rows = (
        ("script.profile.genre", profile.genre if genre_name.startswith("script.") else genre_name),
        ("script.profile.subject", profile.subject),
        ("script.profile.viewer", profile.viewer),
        ("script.profile.intent", profile.intent),
        ("script.profile.tone", profile.tone),
        ("script.profile.summary", profile.summary),
        ("script.profile.focus", profile.editorial_focus),
        ("script.profile.reason", profile.editorial_reason),
        ("script.profile.strategy", "" if strategy_name.startswith("script.") else strategy_name),
    )
    lines = [text(content_language, key, value=value) for key, value in rows if value.strip()]
    if profile.avoid:
        separator = ", " if content_language == "en" else "、"
        lines.append(text(content_language, "script.profile.avoid", value=separator.join(profile.avoid)))
    block = text(content_language, "script.profile.header") + "\n".join(lines) + "\n"
    guidance = text(content_language, f"script.strategy.{profile.narration_strategy}")
    if not guidance.startswith("script.strategy.") and guidance.strip():
        block += "\n" + guidance.strip() + "\n"
    return block + "\n"


def _evidence_rule(profile: VideoProfile | None, content_language: str) -> str:
    """Pick the requirement that says what one narration line may claim."""
    if profile is not None:
        key = f"script.evidence_rule.{profile.narration_strategy}"
        value = text(content_language, key)
        if value != key and value.strip():
            return value.strip()
    return text(content_language, "script.evidence_rule.literal").strip()


def _observation_segments(
    segments: list[NarrationSegment], scenes: dict[int, Scene], *, stage: str = "draft_review",
) -> list[NarrationSegment]:
    """Keep segments whose claims do not contradict the footage.

    Observation narration describes how the footage looks instead of asserting
    that a specific timed action happened, so the clause-quote gate would reject
    every atmospheric line. The claims that can still be wrong survive here: a
    cut the scene evidence does not contain, an unsupported handling change, and
    a summary the analysis itself flagged as conflicting.
    """
    kept = []
    for segment in segments:
        ids = [scene_id for scene_id in segment.scene_ids if scene_id in scenes]
        if not ids or any(scene_claim_conflicts(scenes[scene_id], segment.text) for scene_id in ids):
            _rejected(stage, "rule_conflict" if ids else "invalid_scene_ids", segment)
            continue
        actions = [action for scene_id in ids for action in scenes[scene_id].confirmed_actions]
        cut_sources = {action["text"] for scene_id in ids
                       for action in scenes[scene_id].confirmed_cut_actions}
        by_proof = {proof: {action["text"] for action in actions if action.get(proof)}
                    for _, proof in SUPPORT_EVIDENCE}
        if asserts_cut(segment.text) and not cut_sources:
            _rejected(stage, "missing_cut_evidence", segment)
            continue
        if any(check(segment.text) and not by_proof[proof] for check, proof in SUPPORT_EVIDENCE):
            _rejected(stage, "missing_action_evidence", segment)
            continue
        kept.append(segment)
    return kept


def generate_publishing_copy(
    scenes: list[Scene],
    *,
    cover_scenes: list[int | None],
    client: OllamaClient,
    brief: str,
    content_language: str,
) -> tuple[list[str], str, int]:
    evidenced = [scene for scene in scenes if _facts_for_scene(scene, subjects=True)]
    if not evidenced and not brief.strip():
        raise RuntimeError("Publishing copy needs usable scene evidence. Run reachreel analyze or supply --video-context.")
    count = min(18, len(evidenced))
    selected_ids = set(cover_scenes)
    selected_ids.update(evidenced[index * len(evidenced) // count].id for index in range(count))
    selected = [replace(scene, mood="", hint="") for scene in evidenced if scene.id in selected_ids]
    candidates = [{"candidate": number, "scene": scene_id}
                  for number, scene_id in enumerate(cover_scenes, start=1)]
    prompt = load_prompt(content_language, "publishing").format(
        brief=brief.strip(), scenes=_scene_table(selected, content_language),
        candidates=json.dumps(candidates),
    )
    LOG.info("Drafting publishing copy with Ollama (%s)...", client.model)
    raw = client.chat(
        [{"role": "user", "content": prompt}],
        temperature=0.2,
        max_tokens=800,
        response_schema={
            "type": "object",
            "properties": {
                "titles": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3},
                "description": {"type": "string"},
                "cover_candidate": {"type": "integer", "minimum": 1, "maximum": len(candidates)},
            },
            "required": ["titles", "description", "cover_candidate"],
        },
    )
    try:
        draft = json.loads(raw)
        titles = draft["titles"]
        description = draft["description"]
        cover_candidate = draft["cover_candidate"]
        if not (isinstance(titles, list) and 2 <= len(titles) <= 3 and all(
            isinstance(title, str) and title.strip() for title in titles
        ) and isinstance(description, str) and description.strip()
                and type(cover_candidate) is int and 1 <= cover_candidate <= len(candidates)):
            raise ValueError
        titles = [" ".join(title.split()) for title in titles]
        if len({title.casefold() for title in titles}) != len(titles):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(
            "The local LLM did not return valid titles, a description, and a cover choice. "
            "Retry with reachreel prepare-post."
        ) from exc
    return titles, description.strip(), cover_candidate - 1


def _parse_json_array(
    text: str, *, stage: str | None = None, finish_reason: str | None = None,
) -> list[Any]:
    # Some servers include a leading thinking block in the answer body.
    cleaned = re.sub(r"^(?:\s*<think>.*?(?:</think>|$))+", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    if not cleaned:
        if stage is not None:
            _rejected(stage, "empty_body", finish_reason=finish_reason)
        return []
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    rows = None
    try:
        value = json.loads(cleaned)
        if isinstance(value, list):
            rows = value
        elif isinstance(value, dict) and isinstance(value.get("segments"), list):
            rows = value["segments"]
    except ValueError:
        pass
    if rows is None and (match := re.search(r"\[.*\]", cleaned, flags=re.DOTALL)):
        try:
            value = json.loads(match.group(0))
            if isinstance(value, list):
                rows = value
        except ValueError:
            pass
    if stage is not None and not rows:
        _rejected(stage, "invalid_json" if rows is None else "empty_array")
    return rows or []


def _extract_json_array(
    text: str, *, stage: str | None = None, finish_reason: str | None = None,
) -> list[dict[str, Any]]:
    return [item for item in _parse_json_array(text, stage=stage, finish_reason=finish_reason)
            if isinstance(item, dict)]


def _model_segments(
    raw: str, scenes: list[Scene], language: str, *, stage: str, finish_reason: str | None,
    catalog: dict[str, NarrationSegment] | None = None,
    direct: dict[int, NarrationSegment] | None = None,
) -> list[NarrationSegment]:
    # Keep row positions even for malformed items so later diagnostics can refer to the same line.
    rows = _parse_json_array(raw, stage=stage, finish_reason=finish_reason)
    segments = _normalise_segments(rows, scenes, language, stage=stage, catalog=catalog, direct=direct)
    for segment in segments:
        segment.text = _clean_text(segment.text, language)
    return segments


def _normalise_segments(
    raw_segments: list[Any],
    scenes: list[Scene],
    content_language: str = "zh",
    *,
    stage: str = "draft",
    catalog: dict[str, NarrationSegment] | None = None,
    direct: dict[int, NarrationSegment] | None = None,
) -> list[NarrationSegment]:
    valid_ids = {scene.id for scene in scenes}
    result: list[NarrationSegment] = []
    for row, item in enumerate(raw_segments, start=1):
        if catalog is not None and isinstance(item, dict) and "evidence_id" in item:
            evidence_id = item["evidence_id"]
            if item.keys() != {"evidence_id"}:
                _rejected(stage, "invalid_evidence_selection", row=row)
            elif not isinstance(evidence_id, str) or evidence_id not in catalog:
                _rejected(stage, "invalid_evidence_id", row=row)
            else:
                segment = replace(catalog[evidence_id], id=row)
                result.append(segment)
                if direct is not None:
                    direct[row] = segment
                LOG.info("Narration stage=%s segment_id=%d evidence_id=%s result=selected_evidence",
                         stage, row, evidence_id)
            continue
        if not isinstance(item, dict) or not isinstance(item.get("text", ""), str):
            _rejected(stage, "invalid_segment", row=row)
            continue
        text = _normalise_spacing(item.get("text", ""), content_language)
        if not text:
            _rejected(stage, "empty_text", row=row)
            continue
        scene_ids_raw = item.get("scene_ids") or item.get("scenes") or []
        if isinstance(scene_ids_raw, (int, str)):
            scene_ids_raw = [scene_ids_raw]
        if not isinstance(scene_ids_raw, list):
            _rejected(stage, "invalid_scene_ids", row=row)
            continue
        scene_ids: list[int] = []
        for value in scene_ids_raw:
            if type(value) not in (int, str):
                continue
            try:
                number = int(value)
            except ValueError:
                continue
            if number in valid_ids and number not in scene_ids:
                scene_ids.append(number)
        if not scene_ids:
            _rejected(stage, "invalid_scene_ids", row=row)
            continue
        scene_ids.sort()
        instruct = str(item.get("instruct") or "").strip()
        voice = str(item.get("voice") or "").strip()
        try:
            speed = float(item.get("speed") or 0.0)
        except (TypeError, ValueError):
            speed = 0.0
        result.append(
            NarrationSegment(
                id=row,
                scene_ids=scene_ids,
                text=text,
                instruct=instruct,
                voice=voice,
                speed=max(0.0, speed),
            )
        )
    return result


def _fallback_segments(
    scenes: list[Scene],
    content_language: str = "zh",
) -> list[NarrationSegment]:
    """Offer whole observations first, then supported standalone prefixes."""
    segments = []
    patterns = [re.compile(pattern, re.IGNORECASE) for pattern in load_prompt(content_language, "short_scene_fact").splitlines()
                if pattern.strip()]
    for scene in scenes:
        seen: set[str] = set()
        facts = _facts_for_scene(scene, subjects=False)
        whole = [(fact, fact) for fact in facts]
        shorter = [(match["fact"], fact) for fact in facts for pattern in patterns
                   if (match := pattern.match(fact)) and _clauses(match["fact"]) <= _clauses(fact)]
        for candidate, fact in (*whole, *shorter):
            line = _clean_text(candidate.strip(), content_language)
            if _clauses(line) and line not in seen and _narratable(scene, line):
                segment = NarrationSegment(len(segments) + 1, [scene.id], line)
                _record_action_evidence(segment, {scene.id: scene}, {fact})
                segments.append(segment)
                seen.add(line)
    return segments


def _has_timed_observations(scene: Scene) -> bool:
    return bool(scene.frame_facts) or any(map(confirmed_action_phase, scene.timed_actions))


def _has_action_witness(segment: NarrationSegment) -> bool:
    return any(witness.get("kind") != "frame_fact"
               for witness in (segment.action_evidence or {}).get("witnesses", []))


def _phase_occurrence_options(
    segment: NarrationSegment, scenes: dict[int, Scene],
) -> list[tuple[NarrationSegment, tuple[str, int, float, float] | None]]:
    """Keep a repeated short action's source occurrences as exclusive choices for one line."""
    evidence = segment.action_evidence
    if not evidence or evidence["narration"] != segment.text or len(segment.scene_ids) != 1:
        return [(segment, None)]
    scene_id, = segment.scene_ids
    witnesses = evidence["witnesses"]
    facts = {row["fact"] for row in witnesses}
    if len(facts) != 1 or any(row.get("kind") is not None or row["scene_id"] != scene_id for row in witnesses):
        return [(segment, None)]
    fact, = facts
    phases = {action_source_range(action) for action in scenes[scene_id].confirmed_actions
              if action["text"] == fact and confirmed_action_phase(action)}
    choices: dict[tuple[float, float], list[NarrationActionWitness]] = {}
    for row in witnesses:
        choices.setdefault((row["start"], row["end"]), []).append(row)
    claims = _clauses(segment.text)
    if not phases.issuperset(choices) or any(
        {row["claim"] for row in rows} != claims for rows in choices.values()
    ):
        return [(segment, None)]
    return [
        (replace(segment, action_evidence={"narration": segment.text, "witnesses": rows}),
         (segment.text, scene_id, *span))
        for span, rows in choices.items()
    ]


def _short_action_lines(
    segments: list[NarrationSegment], scenes: list[Scene], language: str,
) -> tuple[list[NarrationSegment], list[tuple[NarrationSegment, NarrationSegment]]]:
    cited: dict[tuple[int, str, float, float], dict[int, set[str]]] = {}
    for index, segment in enumerate(segments):
        for row in (segment.action_evidence or {}).get("witnesses", []):
            key = (row["scene_id"], row["fact"], row["start"], row["end"])
            cited.setdefault(key, {}).setdefault(index, set()).add(row["claim"])
    missing = []
    replacements = []
    for scene in scenes:
        for action in scene.confirmed_actions:
            fact = action["text"]
            if not confirmed_action_phase(action) or not _narratable(scene, fact):
                continue
            key = (scene.id, fact, *action_source_range(action))
            references = cited.get(key, {})
            line = NarrationSegment(0, [scene.id], _clean_text(fact, language))
            _record_action_evidence(line, {scene.id: scene}, {fact})
            witnesses = [row for row in (line.action_evidence or {}).get("witnesses", [])
                         if row.get("kind") is None and (row["start"], row["end"]) == key[2:]]
            if not witnesses:
                continue
            line.action_evidence = {"narration": line.text, "witnesses": witnesses}
            if not references:
                missing.append(line)
            elif len(references) == 1:
                (index, claims), = references.items()
                current = segments[index]
                witnesses = (current.action_evidence or {}).get("witnesses", [])
                if (current.scene_ids == [scene.id] and len(witnesses) == len(claims)
                        and claims == _clauses(current.text) and claims < _clauses(line.text)):
                    replacements.append((current, line))
    return missing, replacements


def _fit_segments(
    segments: list[NarrationSegment], scenes: dict[int, Scene], *,
    duration: float, cps: float, target_chars: int,
    start_offset: float, tail_padding: float, min_gap_seconds: float, one_per_scene: bool = False,
    prefer_actions: bool = False, prefer_worth_speaking: bool = False, stage: str | None = None,
) -> list[NarrationSegment]:
    """Keep whole segments that fit their linked scene windows at normal speaking speed."""
    anchored = []
    options = ((index, candidate, occurrence) for index, segment in enumerate(segments)
               for candidate, occurrence in _phase_occurrence_options(segment, scenes))
    for original, segment, occurrence in options:
        linked = [scenes[sid] for sid in segment.scene_ids]
        scene_window = [(min(scene.start for scene in linked), max(scene.end for scene in linked))]
        windows = scene_window
        if all(scene.kept_source_spans is None for scene in linked) and any(map(_has_timed_observations, linked)):
            constraints = [
                sorted({(source.playback_start, source.playback_end) for source in sources
                        if source.kind == "frame_fact" or source.context_end is not None})
                for sources in narration_clause_sources(segment, scenes).values()
            ]
            windows = common_timing_windows([scene_window, *(ranges for ranges in constraints if ranges)])
        if windows:
            anchored.append((windows[0][0], segment, windows, original, occurrence))
    order = sorted(range(len(anchored)), key=lambda index: anchored[index][0])
    rejected = {}

    def fit(indices: Iterable[int]) -> list[int]:
        selected = []
        used_scenes: set[int] = set()
        used_text: set[str] = set()
        used_originals: set[int] = set()
        used_occurrences: set[tuple[str, int, float, float]] = set()
        cursor = start_offset
        remaining = target_chars
        for index in indices:
            _, segment, windows, original, occurrence = anchored[index]
            if original in used_originals or occurrence in used_occurrences or (
                one_per_scene and (used_scenes.intersection(segment.scene_ids) or segment.text in used_text)
            ):
                continue
            count = len(segment.text)
            spoken = max(_MIN_SPOKEN_SECONDS, count / max(0.1, cps))
            start = next((max(left, cursor) for left, right in windows
                          if max(left, cursor) + spoken <= min(right, duration - tail_padding)
                          + _FIT_TOLERANCE_SECONDS), None)
            if count <= remaining and start is not None:
                selected.append(index)
                used_originals.add(original)
                if occurrence is not None:
                    used_occurrences.add(occurrence)
                used_scenes.update(segment.scene_ids)
                used_text.add(segment.text)
                cursor = start + spoken + min_gap_seconds
                remaining -= count
            else:
                rejected[original] = "budget" if count > remaining else "timing_window"
        return selected

    if prefer_actions:
        events = {index for index, (_, segment, _, _, _) in enumerate(anchored) if _has_action_witness(segment)}
        if events:
            selected = set(fit(i for i in order if i in events))
            for index in order:
                if index in events:
                    continue
                if len(fit(i for i in order if i in selected or i == index)) > len(selected):
                    selected.add(index)
            return [anchored[i][1] for i in order if i in selected]
    if prefer_worth_speaking:
        priority_order = sorted(
            order,
            key=lambda index: (
                -max((scenes[sid].worth_speaking or 0) for sid in anchored[index][1].scene_ids),
                anchored[index][0],
                index,
            ),
        )
        # Keep placement strictly chronological so a late high-worth scene never pushes
        # the cursor past earlier valid scenes; worth priority only breaks conflicts.
        selected_set: set[int] = set()
        final_rejected: dict[int, str] = {}
        for index in priority_order:
            rejected.clear()
            fitted = fit(i for i in order if i in selected_set or i == index)
            if len(fitted) > len(selected_set) and index in fitted:
                selected_set = set(fitted)
            else:
                original = anchored[index][3]
                final_rejected[original] = rejected.get(original, "timing_window")
        if stage is not None:
            originals = {anchored[index][3] for index in selected_set}
            for original, segment in enumerate(segments):
                if original not in originals:
                    _rejected(stage, final_rejected.get(original, "timing_window"), segment)
        return [anchored[i][1] for i in order if i in selected_set]
    selected = fit(order)
    if stage is not None:
        originals = {anchored[index][3] for index in selected}
        for original, segment in enumerate(segments):
            if original not in originals:
                _rejected(stage, rejected.get(original, "timing_window"), segment)
    return [anchored[i][1] for i in selected]


def _scene_facts(scene_ids: list[int], scenes: dict[int, Scene], *, subjects: bool = True) -> list[str]:
    facts = (
        value
        for sid in scene_ids
        for value in _facts_for_scene(scenes[sid], subjects=subjects)
    )
    return list(dict.fromkeys(facts))


def _facts_for_scene(scene: Scene, *, subjects: bool) -> list[str]:
    candidates = [scene.summary, *_observed_actions(scene),
                  *(fact["text"] for fact in scene.retained_frame_facts), *scene.details]
    if subjects:
        candidates.extend(scene.subjects)
    return [value for value in candidates if _narratable(scene, value)]


def _draft_evidence_catalog(scenes: list[Scene], language: str) -> dict[str, NarrationSegment]:
    catalog = {}
    for scene in scenes:
        withheld = {action["text"] for action in scene.timed_actions
                    if action.get("phase_evidence", {}).get("wording_status") == "withheld"}
        facts = dict.fromkeys([
            *[fact["text"] for fact in scene.retained_frame_facts if _narratable(scene, fact["text"])],
            *_facts_for_scene(scene, subjects=False),
        ])
        for position, fact in enumerate(facts, start=1):
            if fact in withheld or not _clauses(fact):
                continue
            segment = NarrationSegment(0, [scene.id], _clean_text(fact, language))
            _record_action_evidence(segment, {scene.id: scene}, {fact})
            catalog[f"{scene.id}:{position}"] = segment
    return catalog


def _split_clauses(value: str) -> list[str]:
    return [
        clause for raw in _CLAUSE_BOUNDARY.split(value)
        if (clause := " ".join(raw.strip(". \t\n").split()))
    ]


def _clause_texts(*values: str) -> dict[str, str]:
    return {clause.casefold(): clause for value in values for clause in _split_clauses(value)}


def _clauses(*values: str) -> set[str]:
    return set(_clause_texts(*values))


def cut_claim_witnesses(segment: NarrationSegment, scenes: dict[int, Scene]) -> dict[str, list[tuple[int, TimedAction]]]:
    """Find all confirmed action occurrences supporting each exact cutting clause."""
    witnesses: dict[str, list[tuple[int, TimedAction]]] = {
        clause: [] for clause in sorted(_clauses(segment.text)) if asserts_cut(clause)
    }
    if not witnesses:
        return witnesses
    for scene_id in segment.scene_ids:
        scene = scenes.get(scene_id)
        if scene is None:
            continue
        for action in scene.confirmed_cut_actions:
            if _narratable(scene, action["text"]):
                for clause in _clauses(action["text"]) & witnesses.keys():
                    witnesses[clause].append((scene_id, action))
    return witnesses


def _record_action_evidence(
    segment: NarrationSegment, scenes: dict[int, Scene], quotes: set[str], *,
    paraphrases: set[tuple[str, str]] | None = None,
    local_witnesses: Iterable[NarrationActionWitness] = (),
) -> None:
    claims = _clauses(segment.text)
    witnesses = list(local_witnesses)
    for scene_id in segment.scene_ids:
        scene = scenes[scene_id]
        for action in scene.confirmed_actions:
            fact = action["text"]
            if not _narratable(scene, fact):
                continue
            start, end = action_source_range(action)
            exact = _clauses(fact) & claims if fact in quotes else set()
            rewritten = {claim for claim, source in paraphrases or () if source == fact} - exact
            for claim in sorted(exact | rewritten):
                if asserts_cut(claim) and action not in scene.confirmed_cut_actions:
                    continue
                if any(matches(claim) and not action.get(proof) for matches, proof in SUPPORT_EVIDENCE):
                    continue
                row: NarrationActionWitness = {"claim": claim, "scene_id": scene_id, "fact": fact,
                                               "start": start, "end": end}
                if claim in rewritten:
                    row["relation"] = "paraphrase"
                if row not in witnesses:
                    witnesses.append(row)
        for fact in sorted(quotes):
            if not _narratable(scene, fact):
                continue
            for claim in sorted(_clauses(fact) & claims):
                for source in sorted(_non_action_ranges(claim, scene)):
                    witness: NarrationActionWitness = {
                        "claim": claim, "scene_id": scene_id, "fact": fact,
                        "start": source.start, "end": source.end, "kind": source.kind,
                    }
                    if witness not in witnesses:
                        witnesses.append(witness)
    if witnesses:
        segment.action_evidence = {"narration": segment.text, "witnesses": witnesses}


def _local_exact_witnesses(
    segment: NarrationSegment, scenes: dict[int, Scene], uncovered: set[str],
) -> list[NarrationActionWitness]:
    """Recover omitted whole facts with their own retained source occurrences."""
    if not uncovered:
        return []
    witnesses: list[NarrationActionWitness] = []
    for scene_id in segment.scene_ids:
        scene = scenes[scene_id]
        windows = scene.kept_source_spans if scene.kept_source_spans is not None else scene.shot_spans
        occurrences: list[tuple[str, float, float, str | None]] = [
            (action["text"], *action_source_range(action), None)
            for action in scene.confirmed_actions
            if action.get("phase_evidence", {}).get("wording_status") != "withheld"
        ]
        occurrences.extend(
            (fact["text"], fact["start"], fact["end"], "frame_fact")
            for fact in scene.retained_frame_facts
            if not asserts_cut(fact["text"]) and not any(check(fact["text"]) for check, _ in SUPPORT_EVIDENCE)
        )
        eligible = {
            (fact, start, end, kind) for fact, start, end, kind in occurrences
            if len(clauses := _split_clauses(fact)) == 1 and clauses[0].casefold() in uncovered
            and any(0 <= left <= start < end < right for left, right in windows)
            and _narratable(scene, fact)
        }
        if not eligible:
            continue
        candidate = replace(segment, scene_ids=[scene_id], action_evidence=None)
        _record_action_evidence(candidate, scenes, {fact for fact, _, _, _ in eligible})
        if candidate.action_evidence:
            witnesses.extend(
                row for row in candidate.action_evidence["witnesses"]
                if (row["fact"], row["start"], row["end"], row.get("kind")) in eligible
            )
    return witnesses


def narration_action_witnesses(
    segment: NarrationSegment, scenes: dict[int, Scene],
) -> dict[str, list[tuple[int, TimedAction]]]:
    """Resolve recorded citations against the supplied source or projected scenes."""
    matches = cut_claim_witnesses(segment, scenes)
    claims = _clauses(segment.text)
    for scene_id in segment.scene_ids:
        if (scene := scenes.get(scene_id)) is not None:
            for action in scene.confirmed_actions:
                if confirmed_action_phase(action) or any(action.get(proof) for _, proof in SUPPORT_EVIDENCE):
                    for clause in _clauses(action["text"]) & claims:
                        # Cut clauses already use independently confirmed cuts above.
                        if not asserts_cut(clause) and all(
                            not check(clause) or action.get(proof) for check, proof in SUPPORT_EVIDENCE
                        ):
                            matches.setdefault(clause, []).append((scene_id, action))
    evidence = segment.action_evidence
    if evidence is None or evidence["narration"] != segment.text:
        return matches
    recorded: dict[str, list[tuple[int, TimedAction]]] = {}
    for row in evidence["witnesses"]:
        if row.get("kind") is not None:
            continue
        claim, scene_id = row["claim"], row["scene_id"]
        if claim not in claims or scene_id not in segment.scene_ids:
            continue
        if row.get("relation") != "paraphrase" and claim not in _clauses(row["fact"]):
            continue
        occurrences = recorded.setdefault(claim, [])
        scene = scenes.get(scene_id)
        if scene is None:
            continue
        actions = scene.confirmed_cut_actions if asserts_cut(claim) else scene.confirmed_actions
        for action in actions:
            if (action["text"] == row["fact"] and _narratable(scene, row["fact"])
                    and all(not check(claim) or action.get(proof) for check, proof in SUPPORT_EVIDENCE)
                    and action_source_range(action) == (row["start"], row["end"])):
                hit = (scene_id, action)
                if hit not in occurrences:
                    occurrences.append(hit)
    return {**matches, **recorded}


def _visibility_ranges(claim: str, scene: Scene) -> set[NarrationSourceRange]:
    ranges = set()
    for track in scene.visibility_tracks:
        if not asserts_target_return(claim, track["target"]):
            continue
        arrival = track.get("frame_return")
        for start, end in scene.visibility_returns(track):
            visible_from = None
            if arrival and (start, end) == (arrival["before"], frame_return_evidence_end(arrival)):
                visible_from = arrival["verified_at"]
            ranges.add(NarrationSourceRange(scene.id, start, end, "visibility_return", visible_from))
    return ranges


def _non_action_ranges(claim: str, scene: Scene) -> set[NarrationSourceRange]:
    return _visibility_ranges(claim, scene) | {
        NarrationSourceRange(scene.id, fact["start"], fact["end"], "frame_fact")
        for fact in scene.retained_frame_facts
        if claim in _clauses(fact["text"]) and _narratable(scene, fact["text"])
    }


def narration_witness_ranges(
    segment: NarrationSegment, scenes: dict[int, Scene],
) -> dict[str, set[NarrationSourceRange]]:
    """Resolve action and visibility citations to source clocks for edits and review."""
    def action_range(scene_id: int, action: TimedAction) -> NarrationSourceRange:
        start, end = action_source_range(action)
        if phase := confirmed_action_phase(action):
            return NarrationSourceRange(scene_id, start, end, "action", phase["after"], phase["context_end"])
        if release := action.get("supported_release_evidence"):
            return NarrationSourceRange(scene_id, start, end, "action", release["visible_opening"]["after"])
        if action.get("placement_evidence") or action.get("lift_evidence"):
            return NarrationSourceRange(scene_id, start, end, "action", action["end"])
        return NarrationSourceRange(scene_id, start, end, "action")

    matches = {
        claim: {action_range(scene_id, action) for scene_id, action in occurrences}
        for claim, occurrences in narration_action_witnesses(segment, scenes).items()
    }
    claims = _clauses(segment.text)
    available = {
        claim: {source for scene_id in segment.scene_ids if scene_id in scenes
                for source in _non_action_ranges(claim, scenes[scene_id])}
        for claim in sorted(claims)
    }
    evidence = segment.action_evidence
    if evidence is not None and evidence["narration"] == segment.text:
        recorded: dict[tuple[str, str], set[NarrationSourceRange]] = {}
        for row in evidence["witnesses"]:
            claim = row["claim"]
            kind = row.get("kind")
            if kind is None or claim not in claims or claim not in _clauses(row["fact"]):
                continue
            if row["scene_id"] not in segment.scene_ids:
                continue
            recorded.setdefault((claim, kind), set()).update(
                source for source in available[claim]
                if source.kind == kind and source[:3] == (row["scene_id"], row["start"], row["end"])
            )
        for (claim, kind), sources in recorded.items():
            available[claim] = {source for source in available[claim] if source.kind != kind} | sources
    for claim, ranges in available.items():
        if ranges:
            matches.setdefault(claim, set()).update(ranges)
    return matches


def lost_narration_claims(
    segment: NarrationSegment, original: dict[int, Scene], retained: dict[int, Scene],
) -> list[dict[str, Any]]:
    """Report cited clauses whose last complete source occurrence was removed."""
    before = narration_witness_ranges(segment, original)
    if not any(before.values()):
        return []
    after = narration_witness_ranges(segment, retained)
    return [
        {"claim": claim, "source_ranges": [
            {"scene_id": scene_id, "start": start, "end": end}
            for scene_id, start, end in sorted({source[:3] for source in occurrences})
        ]}
        for claim, occurrences in before.items() if occurrences and not after.get(claim)
    ]


def narration_clause_sources(
    segment: NarrationSegment, scenes: dict[int, Scene],
) -> dict[str, set[NarrationSourceRange]]:
    """Return the surviving occurrences of each verified clause in speech order."""
    ranges = narration_witness_ranges(segment, scenes)
    return {clause: ranges[clause] for clause in _clause_texts(segment.text) if ranges.get(clause)}


def _split_timed_sentences(segment: NarrationSegment, scenes: dict[int, Scene], language: str) -> list[NarrationSegment]:
    evidence = segment.action_evidence
    sources = narration_clause_sources(segment, scenes)
    if evidence is None or len(sources) < 2:
        return [segment]

    groups: list[list[str]] = [[]]
    group_windows: list[list[tuple[float, float]]] = []
    for sentence in re.split(r"(?<=[。！？])(?![”’」』）])\s*|(?<=[.!?])\s+", segment.text):
        sentence = sentence.strip()
        if not sentence:
            continue
        windows = [
            [(source.playback_start, source.playback_end) for source in sources[claim]]
            for claim in _clause_texts(sentence) if claim in sources
        ]
        if group_windows and windows and not common_timing_windows([*group_windows, *windows]):
            groups.append([])
            group_windows = []
        groups[-1].append(sentence)
        group_windows.extend(windows)
    if len(groups) == 1:
        return [segment]

    result = []
    for group in groups:
        narration = _normalise_spacing(" ".join(group), language)
        claims = _clauses(narration)
        witnesses = [row for row in evidence["witnesses"] if row["claim"] in claims]
        scene_ids = (
            sorted({source.scene_id for claim in claims for source in sources[claim]})
            if claims and claims <= sources.keys() else segment.scene_ids
        )
        result.append(replace(
            segment, text=narration, scene_ids=scene_ids,
            action_evidence={"narration": narration, "witnesses": witnesses} if witnesses else None,
        ))
    return result


def _verify_fact_pairs(
    client: OllamaClient, pairs: set[tuple[str, str]], language: str, *, instruction: str,
) -> set[tuple[str, str]]:
    if not pairs:
        return set()
    ordered = sorted(pairs)
    payload = [{"id": index, "claim": claim, "fact": fact} for index, (claim, fact) in enumerate(ordered, start=1)]
    prompt = text(language, instruction) + json.dumps(payload, ensure_ascii=False)
    for attempt in range(2):
        try:
            raw = client.chat([{"role": "user", "content": prompt}], temperature=0.0,
                              max_tokens=max(700, len(ordered) * 22))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Narration fact review failed (%s)", type(exc).__name__)
            return set()
        rows = _extract_json_array(
            raw, stage="verification" if instruction == "script.paraphrase_check" else None,
            finish_reason=getattr(client, "last_finish_reason", None),
        )
        if rows:
            break
        if attempt == 0 and instruction == "script.paraphrase_check":
            LOG.info("Retrying empty narration fact verification response")
    return {ordered[index - 1] for row in rows
            if row.get("supported") is True and type(index := row.get("id")) is int and 1 <= index <= len(ordered)}


def _observed_prefix(value: str, language: str, boundary: re.Pattern[str]) -> str:
    """Drop a trailing inference only at a clear clause boundary."""
    prefix = boundary.split(value, maxsplit=1)[0].strip()
    return _clean_text(prefix, language)


def _review_story_wording(
    client: OllamaClient, segments: list[NarrationSegment], evidence: dict[int, set[str]],
    sources: dict[int, str], language: str, *, scenes: dict[int, Scene] | None = None,
    rejections: dict[int, str] | None = None, previous_by_id: dict[int, str] | None = None,
) -> list[NarrationSegment]:
    """Review each contextual rewrite against its single selected observation twice."""
    protected, states = load_prompt(language, "story_guard").splitlines()
    guard = re.compile(protected, re.IGNORECASE)
    posture = re.compile(states, re.IGNORECASE)
    quantities = re.compile(r"[+\u2212-]?\d+(?:[.,]\d+)?(?:\s*[A-Za-z%°\u03a9\u00b5]+)?")
    boundary = re.compile(load_prompt(language, "story_inference").strip(), re.IGNORECASE)

    def numbers(value: str) -> list[str]:
        # Accept decimal commas in captions, but never reinterpret thousands separators.
        return quantities.findall(re.sub(r"(?<=\d),(?=\d{1,2}(?!\d))", ".", value))

    def reject(reason: str, segment: NarrationSegment | None = None) -> None:
        _rejected("story_review", reason, segment)
        if rejections is not None and segment is not None:
            rejections[segment.id] = reason

    rows = {}
    for index, facts in evidence.items():
        segment = segments[index - 1]
        fact = sources.get(segment.id)
        if not fact or not any(_observed_prefix(raw, language, boundary) == fact for raw in facts):
            reject("source_mismatch", segment)
            continue
        spoken = segment.text
        # Never substitute a new claim requiring a timed witness.
        if asserts_cut(spoken) or any(check(spoken) for check, _ in SUPPORT_EVIDENCE):
            reject("unsupported_cut_or_action", segment)
            continue
        if boundary.search(spoken):
            reject("inference_boundary", segment)
            continue
        if numbers(spoken) != numbers(fact):
            reject(f"number_mismatch({numbers(fact)}!={numbers(spoken)})", segment)
            continue
        new_guards = sorted(set(guard.findall(spoken.casefold())) - set(guard.findall(fact.casefold())))
        if new_guards:
            reject(f"new_guard_term({','.join(new_guards)})", segment)
            continue
        # A shorter sentence can omit incidental poses, but cannot add a new one.
        new_postures = sorted(set(posture.findall(spoken.casefold())) - set(posture.findall(fact.casefold())))
        if new_postures:
            reject(f"new_posture_state({','.join(new_postures)})", segment)
            continue
        motion_verified = bool(
            scenes and any(scenes[sid].confirmed_actions for sid in segment.scene_ids if sid in scenes)
        )
        row: dict[str, Any] = {"fact": fact, "spoken": spoken, "motion_verified": motion_verified}
        if previous_by_id and previous_by_id.get(segment.id):
            row["previous_spoken"] = previous_by_id[segment.id][:200]
        rows[str(index)] = row
    if not rows:
        return []
    try:
        raw = client.chat([
            {"role": "system", "content": load_prompt(language, "story_review")},
            {"role": "user", "content": json.dumps(rows, ensure_ascii=False)},
        ], temperature=0, max_tokens=max(900, len(rows) * 90), response_schema={
            "type": "object",
            "properties": {
                i: {
                    "type": "object",
                    "properties": {
                        "issue": {"type": "string", "maxLength": 80},
                        "ok": {"type": "boolean"},
                    },
                    "required": ["issue", "ok"],
                    "additionalProperties": False,
                }
                for i in rows
            },
            "required": list(rows),
            "additionalProperties": False,
        })
        verdict = json.loads(raw)
        if not isinstance(verdict, dict):
            reject("invalid_review_response")
            return []
    except (ValueError, OllamaError, RecursionError):
        reject("review_call_failed")
        return []
    pairs = {}
    for i, row in rows.items():
        entry = verdict.get(i)
        if entry is True or (isinstance(entry, dict) and entry.get("ok") is True):
            pairs[int(i)] = (row["spoken"], row["fact"])
        elif isinstance(entry, dict) and entry.get("ok") is False and isinstance(entry.get("issue"), str) and entry["issue"].strip():
            reject(f"review_issue({entry['issue'].strip()[:80]})", segments[int(i) - 1])
        else:
            reject(f"review_rejected(verdict={entry!r})", segments[int(i) - 1])
    verified = _verify_fact_pairs(client, set(pairs.values()), language, instruction="script.context_paraphrase_check")
    accepted = []
    for i, pair in pairs.items():
        if pair in verified:
            accepted.append(segments[i - 1])
        else:
            reject("verify_rejected", segments[i - 1])
    return accepted


def _grounded_segments(
    client: OllamaClient, segments: list[NarrationSegment], scenes: dict[int, Scene],
    brief: str, language: str, *, contextual: bool = False, stage: str = "draft_review",
    story_sources: dict[int, str] | None = None, rejections: dict[int, str] | None = None,
    previous_by_id: dict[int, str] | None = None,
) -> list[NarrationSegment]:
    evidence: dict[int, set[str]] = {}
    action_facts: dict[int, set[str]] = {}
    cutting_facts: dict[int, set[str]] = {}
    support_facts: dict[int, dict[str, set[str]]] = {}
    actions_by_scene = {sid: _confirmed_action_texts(scene) for sid, scene in scenes.items()}
    payload = []
    for index, segment in enumerate(segments, start=1):
        if not _clauses(segment.text):
            _rejected(stage, "empty_clauses", segment)
            continue
        if any(scene_claim_conflicts(scenes[sid], segment.text) for sid in segment.scene_ids):
            _rejected(stage, "rule_conflict", segment)
            continue
        cut_sources = {action["text"] for sid in segment.scene_ids for action in scenes[sid].confirmed_cut_actions}
        action_sources = [action for sid in segment.scene_ids for action in scenes[sid].confirmed_actions]
        by_proof = {proof: {action["text"] for action in action_sources if action.get(proof)}
                    for _, proof in SUPPORT_EVIDENCE}
        if asserts_cut(segment.text) and not cut_sources:
            _rejected(stage, "missing_cut_evidence", segment)
            continue
        if any(check(segment.text) and not by_proof[proof] for check, proof in SUPPORT_EVIDENCE):
            _rejected(stage, "missing_action_evidence", segment)
            continue
        sources = _scene_facts(segment.scene_ids, scenes)
        if contextual:
            for sid in segment.scene_ids:
                scene = scenes[sid]
                if _narratable(scene, scene.place) and scene.place not in sources:
                    sources.append(scene.place)
        evidence[index] = set(sources)
        actions = list(dict.fromkeys(action for sid in segment.scene_ids for action in actions_by_scene[sid]))
        action_facts[index], cutting_facts[index] = set(actions), cut_sources
        support_facts[index] = by_proof
        payload.append({"id": index, "text": segment.text, "scene_facts": sources, "confirmed_actions": actions})
    if not payload:
        return []
    if contextual and story_sources is not None:
        return _review_story_wording(
            client, segments, evidence, story_sources, language,
            scenes=scenes, rejections=rejections, previous_by_id=previous_by_id,
        )
    grounding = "script.context_grounding" if contextual else "script.grounding_instruction"
    prompt = text(language, grounding, brief=brief) + json.dumps(
        payload, ensure_ascii=False,
    )
    raw = ""
    rows: list[dict[str, Any]] = []
    for attempt in range(2):
        try:
            raw = client.chat(
                [{"role": "user", "content": prompt}], temperature=0.0,
                max_tokens=max(1000, sum(len(segment.text) for segment in segments) * 3),
            )
        except Exception:  # noqa: BLE001
            for index in evidence:
                _rejected(stage, "request_failed", segments[index - 1])
            return []
        rows = _extract_json_array(raw, stage=stage, finish_reason=getattr(client, "last_finish_reason", None))
        if rows or not raw.strip() or attempt:
            break
        LOG.info("Retrying malformed %s response", stage)
    proposals: dict[int, tuple[set[str], set[tuple[str, str]], list[NarrationActionWitness]]] = {}
    rejections = dict.fromkeys(evidence, "missing_review")
    for row in rows:
        index, quotes, suggested = row.get("id"), row.get("evidence", []), row.get("paraphrases", [])
        if isinstance(quotes, str):
            quotes = [quotes]
        if type(index) is not int or index not in evidence or index in proposals:
            continue
        if not isinstance(quotes, list) or not isinstance(suggested, list):
            rejections[index] = "invalid_review"
            continue
        segment = segments[index - 1]
        valid_quotes: set[str] = set()
        for quote_index, quote in enumerate(quotes, start=1):
            if isinstance(quote, str) and quote and (
                quote in evidence[index] or (len(quote.strip()) >= 4 and quote in brief)
            ):
                valid_quotes.add(quote)
            else:
                LOG.warning(
                    "Narration ignored citation stage=%s segment_id=%d scene_ids=%s "
                    "reason=invalid_reference quote_index=%d",
                    stage, segment.id, ",".join(map(str, segment.scene_ids)), quote_index,
                )
        original_clauses = _clause_texts(segment.text)
        uncovered = original_clauses.keys() - _clauses(*valid_quotes)
        cut_claims = cut_claim_witnesses(segment, scenes)
        uncovered.update(claim for claim, occurrences in cut_claims.items() if not occurrences)
        for check, proof in SUPPORT_EVIDENCE:
            supported_quotes = _clauses(*(valid_quotes & support_facts[index][proof]))
            uncovered.update(claim for claim in original_clauses if check(claim) and claim not in supported_quotes)
        local_witnesses = _local_exact_witnesses(segment, scenes, uncovered)
        uncovered.difference_update(row["claim"] for row in local_witnesses)
        pairs = set()
        for item in suggested:
            if not isinstance(item, dict):
                continue
            claim, fact = item.get("claim"), item.get("fact")
            if not isinstance(claim, str) or not isinstance(fact, str):
                continue
            clauses = _clauses(claim)
            if len(clauses) != 1:
                continue
            clause, = clauses
            candidates = (evidence[index] | action_facts[index]) if contextual else action_facts[index]
            if asserts_cut(clause):
                candidates = action_facts[index] & cutting_facts[index]
            for check, proof in SUPPORT_EVIDENCE:
                if check(clause):
                    candidates = candidates & support_facts[index][proof]
            if clause in uncovered and fact in candidates:
                pairs.add((original_clauses[clause], fact))
        if uncovered <= {claim.casefold() for claim, _ in pairs}:
            proposals[index] = valid_quotes, pairs, local_witnesses
        else:
            rejections[index] = "uncovered_clause"

    verified = _verify_fact_pairs(
        client, {pair for _, pairs, _ in proposals.values() for pair in pairs}, language,
        instruction="script.context_paraphrase_check" if contextual else "script.paraphrase_check",
    )
    accepted = set()
    for index, (quotes, pairs, local_witnesses) in proposals.items():
        segment = segments[index - 1]
        supported = pairs & verified
        if {claim for claim, _ in pairs} <= {claim for claim, _ in supported}:
            _record_action_evidence(segment, scenes, quotes,
                                    paraphrases={(claim.casefold(), fact) for claim, fact in supported},
                                    local_witnesses=local_witnesses)
            if local_witnesses:
                LOG.info("Narration stage=%s segment_id=%d scene_ids=%s result=local_exact_citations",
                         stage, segment.id, ",".join(map(str, segment.scene_ids)))
            accepted.add(index)
        else:
            rejections[index] = "verification_rejected"
    for index in evidence:
        if index not in accepted:
            _rejected(stage, rejections[index], segments[index - 1])
    return [segment for index, segment in enumerate(segments, start=1) if index in accepted]


def _select_scene_facts(
    client: OllamaClient, scenes: list[Scene], target_chars: int, min_segments: int, language: str,
) -> list[NarrationSegment]:
    by_id = {scene.id: scene for scene in scenes}
    facts_by_scene = {scene.id: _scene_facts([scene.id], by_id, subjects=False) for scene in scenes}
    payload = [
        {
            "scene_id": scene.id, "start": scene.start, "end": scene.end,
            "facts": [
                {"fact": index, "text": fact}
                for index, fact in enumerate(facts_by_scene[scene.id], start=1)
            ],
        }
        for scene in scenes if facts_by_scene[scene.id]
    ]
    if not payload:
        return []
    prompt = text(
        language, "script.select_instruction", count=min_segments, target_chars=target_chars,
    ) + json.dumps(payload, ensure_ascii=False)
    try:
        raw = client.chat(
            [{"role": "user", "content": prompt}], temperature=0.0, max_tokens=1200,
        )
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Narration fact selection failed (%s)", type(exc).__name__)
        return []
    segments = []
    used_scenes: set[int] = set()
    seen: set[str] = set()
    for row in _extract_json_array(raw):
        scene_id, fact = row.get("scene_id"), row.get("fact")
        if type(scene_id) is not int or scene_id in used_scenes or type(fact) is not int:
            continue
        candidates = facts_by_scene.get(scene_id, [])
        if not 1 <= fact <= len(candidates):
            continue
        selected = _clean_text(candidates[fact - 1], language)
        if selected and selected not in seen:
            segment = NarrationSegment(len(segments) + 1, [scene_id], selected)
            _record_action_evidence(segment, by_id, {candidates[fact - 1]})
            segments.append(segment)
            used_scenes.add(scene_id)
            seen.add(selected)
    return segments


def _compact_scene_facts(
    client: OllamaClient, scenes: list[Scene], limits: dict[int, int], target_chars: int, language: str,
) -> list[NarrationSegment]:
    """Recover a short line from an ordinary, already observed scene fact."""
    by_id = {scene.id: scene for scene in scenes}
    scope = re.compile(load_prompt(language, "short_fact_scope").strip(), re.IGNORECASE)
    payload = []
    sources: dict[tuple[int, int], str] = {}
    for scene in scenes:
        limit = limits[scene.id]
        if limit <= 0 or len(scene.shot_spans) != 1 or len(scene.kept_source_spans or []) > 1:
            continue
        facts = []
        for fact in dict.fromkeys(_facts_for_scene(scene, subjects=False)):
            line = _clean_text(fact, language)
            if len(line) <= limit or scope.search(fact):
                continue
            segment = NarrationSegment(1, [scene.id], line)
            _record_action_evidence(segment, by_id, {fact})
            if segment.action_evidence is not None:
                continue
            index = len(facts) + 1
            sources[(scene.id, index)] = fact
            facts.append({"fact": index, "text": fact})
        if facts:
            payload.append({"scene_id": scene.id, "max_chars": limit, "facts": facts})
    if not payload:
        return []

    prompt = text(language, "script.compact_instruction", target_chars=target_chars) + json.dumps(
        payload, ensure_ascii=False,
    )
    schema = {
        "type": "object",
        "properties": {"segments": {
            "type": "array", "maxItems": len(payload),
            "items": {
                "type": "object",
                "properties": {
                    "scene_id": {"type": "integer"},
                    "fact": {"type": "integer"},
                    "text": {"type": "string", "minLength": 1, "maxLength": max(row["max_chars"] for row in payload)},
                },
                "required": ["scene_id", "fact", "text"],
                "additionalProperties": False,
            },
        }},
        "required": ["segments"],
        "additionalProperties": False,
    }
    try:
        raw = client.chat([{"role": "user", "content": prompt}], temperature=0.0,
                          max_tokens=max(300, target_chars * 3), response_schema=schema)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Short narration generation failed (%s)", type(exc).__name__)
        return []
    proposals: list[tuple[int, str, str]] = []
    for row in _extract_json_array(raw):
        scene_id, index, claim = row.get("scene_id"), row.get("fact"), row.get("text")
        if type(scene_id) is not int or type(index) is not int or not isinstance(claim, str):
            continue
        fact = sources.get((scene_id, index))
        if fact is None:
            continue
        line = _clean_text(claim, language)
        if (0 < len(line) <= limits[scene_id] and len(_clauses(line)) == 1
                and not asserts_visual_count(line) and _narratable(by_id[scene_id], line)):
            proposals.append((scene_id, line, fact))
    verified = _verify_fact_pairs(
        client, {(line, fact) for _, line, fact in proposals}, language,
        instruction="script.compact_check",
    )
    return [NarrationSegment(index, [scene_id], line)
            for index, (scene_id, line, fact) in enumerate(proposals, 1) if (line, fact) in verified]


def _condense_segments(
    client: OllamaClient, segments: list[NarrationSegment], scenes: dict[int, Scene], *,
    target_chars: int, language: str, fixed_ids: set[int] | None = None, editorial: str = "",
) -> list[NarrationSegment]:
    originals = {segment.id: segment for segment in segments}
    clauses_by_id = {
        segment.id: [segment.text] if fixed_ids and segment.id in fixed_ids else _split_clauses(segment.text)
        for segment in segments
    }
    payload = []
    for segment in segments:
        facts = _clauses(*_scene_facts(segment.scene_ids, scenes))
        payload.append({
            "id": segment.id,
            "scene_ids": segment.scene_ids,
            "clauses": [
                {"index": index, "text": clause, "exact_scene_fact": clause.casefold() in facts}
                for index, clause in enumerate(clauses_by_id[segment.id], 1)
            ],
        })
    prompt = (
        text(language, "script.context_condense" if editorial else "script.condense_instruction",
             target_chars=target_chars)
        + editorial + "\n"
        + json.dumps(payload, ensure_ascii=False)
        + text(language, "script.condense_ending")
    )
    try:
        raw = client.chat([{"role": "user", "content": prompt}], temperature=0.3,
                          max_tokens=max(1000, target_chars * 3))
    except Exception:  # noqa: BLE001
        for segment in segments:
            _rejected("compression", "request_failed", segment)
        return []
    selected = {}
    rejected = dict.fromkeys(originals, "omitted")
    for row in _extract_json_array(
        raw, stage="compression", finish_reason=getattr(client, "last_finish_reason", None),
    ):
        segment_id, indices = row.get("id"), row.get("clauses")
        if type(segment_id) is not int or segment_id not in originals:
            _rejected("compression", "invalid_segment_id")
            continue
        if segment_id in selected:
            continue
        clauses = clauses_by_id[segment_id]
        if (
            row.keys() != {"id", "clauses"} or not isinstance(indices, list) or not indices
            or not all(type(index) is int and 1 <= index <= len(clauses) for index in indices)
            or indices != sorted(set(indices))
        ):
            rejected[segment_id] = "invalid_selection"
            continue
        original = originals[segment_id]
        if len(indices) == len(clauses):
            selected[segment_id] = original
        else:
            separator = ". " if language == "en" else "。"
            line = _clean_text(separator.join(clauses[index - 1] for index in indices), language)
            selected[segment_id] = replace(original, text=line)
    for segment in segments:
        if segment.id not in selected:
            _rejected("compression", rejected[segment.id], segment)
    return [selected[segment.id] for segment in segments if segment.id in selected]


def _polish_prompt(
    segments: list[NarrationSegment],
    style: str,
    target_chars: int,
    content_language: str = "zh",
    *,
    scenes: dict[int, Scene] | None = None,
) -> str:
    payload: list[dict[str, Any]] = []
    for segment in segments:
        row: dict[str, Any] = {"scene_ids": segment.scene_ids, "text": segment.text}
        if scenes:
            anchors: list[str] = []
            for sid in segment.scene_ids:
                scene = scenes.get(sid)
                if not scene:
                    continue
                if scene.highlight:
                    anchors.append(scene.highlight)
                elif scene.subjects:
                    anchors.extend(scene.subjects[:3])
            if anchors:
                row["must_reflect"] = anchors
        payload.append(row)
    return (
        text(
            content_language,
            "script.polish_instruction",
            style=style,
            target_chars=target_chars,
        )
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + text(content_language, "script.polish_ending")
    )


def _rewrite_segments(
    client: OllamaClient,
    prompt: str,
    *,
    temperature: float,
    max_tokens: int,
    scenes: list[Scene],
    content_language: str,
    stage: str,
) -> list[NarrationSegment] | None:
    """Ask the LLM to revise an existing draft, returning None on error or empty parse."""
    try:
        raw = client.chat(
            [{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception:  # noqa: BLE001
        _rejected(stage, "request_failed")
        return None
    revised = _model_segments(
        raw, scenes, content_language, stage=stage, finish_reason=getattr(client, "last_finish_reason", None),
    )
    return revised or None


def _recover_editorial(
    client: OllamaClient, catalog: dict[str, NarrationSegment], scenes: dict[int, Scene],
    plan: NarrationPlan, brief: str, language: str, reason: str,
) -> list[NarrationSegment]:
    """Let the writer select exact, eligible observations without introducing new claims."""
    options = {key: item for key, item in catalog.items() if not item.action_evidence}
    if not options:
        return []
    # Prefer core scene summaries over incidental frame details during recovery.
    summary_options = {
        key: item for key, item in options.items()
        if item.scene_ids and item.scene_ids[0] in scenes
        and _clean_text(item.text, language) == _clean_text(scenes[item.scene_ids[0]].summary, language)
    }
    if summary_options:
        options = summary_options
    # Bound the second pass even on long projects, sampling across the full timeline.
    keys = list(options)
    if len(keys) > 64:
        keys = [keys[round(i * (len(keys) - 1) / 63)] for i in range(64)]
    schema = {"type": "object", "additionalProperties": False, "required": ["pick"],
              "properties": {"pick": {"type": "string", "enum": [*keys, "skip"]}}}
    payload = {"reason": reason, "focus": plan.focus, "brief": brief, "budget": plan.target_chars,
               "observations": {key: options[key].text for key in keys}}
    try:
        raw = client.chat([
            {"role": "system", "content": load_prompt(language, "recover_script")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ], temperature=0, max_tokens=512, retries=1, response_schema=schema)
        data = json.loads(raw)
    except (OllamaError, ValueError, RecursionError):
        LOG.warning("Narration recovery unavailable")
        return []
    if not isinstance(data, dict) or set(data) != {"pick"} or data["pick"] not in keys:
        LOG.warning("Narration recovery found no eligible selection")
        return []
    selected_key = data["pick"]
    selected = [replace(options[selected_key], id=1)]
    if len(options) > 1 and plan.suggested_segments > 1:
        used_scenes = {options[selected_key].scene_ids[0]}
        seen_texts = {_clean_text(options[selected_key].text, language)}
        for item in options.values():
            if len(selected) >= plan.suggested_segments:
                break
            sid = item.scene_ids[0]
            norm = _clean_text(item.text, language)
            if sid in used_scenes or norm in seen_texts:
                continue
            selected.append(replace(item, id=len(selected) + 1))
            used_scenes.add(sid)
            seen_texts.add(norm)
        selected.sort(key=lambda seg: scenes[seg.scene_ids[0]].start if seg.scene_ids[0] in scenes else 0.0)
        for idx, seg in enumerate(selected, start=1):
            seg.id = idx
    return _observation_segments(selected, scenes, stage="recovery_review")


def generate_script(
    scenes: list[Scene],
    *,
    duration: float,
    client: OllamaClient,
    style: str,
    style_preset: str = "oral",
    style_guidance: str = "",
    speech_tone: str = "",
    oral_polish: bool = True,
    brief: str = "",
    audio_context: str = "",
    travel_arc: dict[str, Any] | None = None,
    profile: VideoProfile | None = None,
    cps: float = 3.9,
    density: float = 0.62,
    temperature: float = 0.6,
    content_language: str = "zh",
    start_offset: float = 0.7,
    tail_padding: float = 0.8,
    min_gap_seconds: float = 0.28,
    plan: NarrationPlan | None = None,
) -> list[NarrationSegment]:
    if start_offset + _MIN_SPOKEN_SECONDS > duration - tail_padding + _FIT_TOLERANCE_SECONDS:
        LOG.info("The available timeline is shorter than the minimum narration line")
        return []
    plan = plan or resolve_narration_plan(
        profile, duration=duration, cps=cps, density=density,
        start_offset=start_offset, tail_padding=tail_padding,
        style=style, style_preset=style_preset,
    )
    if plan.strategy == "silent":
        LOG.info("Whole-video narration plan selected silence")
        return []
    target_chars = plan.target_chars
    is_travel_style = style_preset in {"citywalk", "travel_vlog", "street_doc"}
    draft_scenes = scenes
    has_curation = False
    if is_travel_style:
        draft_scenes, has_curation = curated_travel_scenes(scenes)
        if has_curation:
            if not draft_scenes:
                LOG.info("Travel curation found no worth-speaking scenes; leaving video silent")
                return []
            eligible_duration = sum(scene.duration for scene in draft_scenes)
            target_chars = max(12, min(target_chars, int(eligible_duration * cps * 0.85)))
            LOG.info(
                "Travel curation selected %d/%d scenes for narration (ids=%s, budget=%d chars)",
                len(draft_scenes),
                len(scenes),
                ",".join(str(scene.id) for scene in draft_scenes),
                target_chars,
            )
    if not brief.strip() and not any(
        _facts_for_scene(scene, subjects=True) or (plan.contextual and _narratable(scene, scene.place))
        for scene in draft_scenes
    ):
        return []
    min_segments = min(plan.suggested_segments, len(draft_scenes)) if has_curation else plan.suggested_segments
    custom_style = bool(style.strip())
    if custom_style:
        resolved_style = style.strip()
    elif plan.language_style and style_preset == "oral":
        resolved_style = text(content_language, f"script.language_style.{plan.language_style}")
        style_guidance = text(content_language, "script.adaptive_style_guidance")
    else:
        preset_key = f"styles.{style_preset}"
        preset_value = text(content_language, preset_key)
        resolved_style = (
            preset_value.strip()
            if preset_value != preset_key and preset_value.strip()
            else load_prompt(content_language, "style").strip()
        )
    if not style_guidance.strip():
        guidance_key = "style_guidance.custom" if custom_style else f"style_guidance.{style_preset}"
        guidance_value = text(content_language, guidance_key)
        style_guidance = "" if guidance_value == guidance_key else guidance_value.strip()
    context_parts: list[str] = []
    if brief:
        context_parts.append(text(content_language, "script.context_label", context=brief))
    if travel_arc and isinstance(travel_arc, dict):
        arc_lines: list[str] = []
        if has_curation:
            arc_lines.append("- " + text(content_language, "travel_arc.curation_rule"))
        else:
            if travel_arc.get("arc_summary"):
                arc_lines.append("- " + text(content_language, "travel_arc.summary", value=travel_arc["arc_summary"]))
            if travel_arc.get("mood_arc"):
                arc_lines.append("- " + text(content_language, "travel_arc.mood_arc", value=travel_arc["mood_arc"]))
        peak = travel_arc.get("peak_window")
        if isinstance(peak, (list, tuple)) and len(peak) == 2:
            arc_lines.append("- " + text(
                content_language, "travel_arc.peak_window", start=float(peak[0]), end=float(peak[1]),
            ))
        if arc_lines:
            context_parts.append(text(content_language, "travel_arc.header") + "\n".join(arc_lines) + "\n")
    elif has_curation:
        context_parts.append(text(content_language, "travel_arc.header") + "- " + text(content_language, "travel_arc.curation_rule") + "\n")
    if audio_context.strip():
        context_parts.append(audio_context.strip() + "\n")
    context = "".join(context_parts)
    by_id = {scene.id: scene for scene in draft_scenes}

    def fit(segments: list[NarrationSegment], *, one_per_scene: bool = False,
            prefer_actions: bool = False, stage: str | None = None) -> list[NarrationSegment]:
        return _fit_segments(
            segments, by_id, duration=duration, cps=cps, target_chars=target_chars,
            start_offset=start_offset, tail_padding=tail_padding, min_gap_seconds=min_gap_seconds,
            one_per_scene=one_per_scene, prefer_actions=prefer_actions,
            prefer_worth_speaking=has_curation, stage=stage,
        )

    catalog = {key: segment for key, segment in _draft_evidence_catalog(draft_scenes, content_language).items()
               if (plan.strategy != "observe" or not segment.action_evidence) and fit([segment])}
    evidence_rows = []
    for key, segment in catalog.items():
        scene = by_id[segment.scene_ids[0]]
        evidence_rows.append({
            "evidence_id": key, "scene_id": scene.id, "text": segment.text,
            "scene_window": [scene.start, scene.end], "chars": len(segment.text),
            "timed_fact": bool(segment.action_evidence),
        })
    table = json.dumps(evidence_rows, ensure_ascii=False)
    if profile is not None:
        table = _scene_table(draft_scenes, content_language) + "\n" + table
    profile_block = (
        text(content_language, "travel_arc.tone_only", tone=profile.tone)
        if (has_curation and profile is not None and profile.tone.strip())
        else "" if has_curation
        else _profile_block(profile, content_language)
    )
    editorial = text(content_language, f"script.editorial.{plan.strategy}")
    selection = text(content_language, "script.selection.contextual" if plan.contextual else "script.selection.literal",
                     segments=min_segments)
    output_format = text(content_language, "script.output_format.contextual" if plan.contextual
                         else "script.output_format.literal")
    # Bind short, single-line automatic drafts to actual IDs before generation.
    # Keep free writing available for explicit direction and longer stories.
    draft_options = {}
    short_observation = plan.strategy == "observe" and target_chars <= cps * 8
    short_explanation = plan.strategy in {"describe_action", "inform"} and duration <= 20
    if ((short_observation or short_explanation) and min_segments == 1 and 0 < len(catalog) <= 64
            and not brief.strip() and not custom_style and style_preset == "oral"):
        key = {"describe_action": "action", "inform": "inform", "observe": "observation"}[plan.strategy]
        output_format = text(content_language, f"script.output_format.{key}")
        draft_options["response_schema"] = {
            "type": "array", "maxItems": 1,
            "items": {"type": "object", "required": ["evidence_id"], "additionalProperties": False,
                      "properties": {"evidence_id": {"type": "string", "enum": list(catalog)}}},
        }
    prompt = load_prompt(content_language, "script").format(
        context=context, profile=profile_block, editorial=editorial,
        evidence_rule=_evidence_rule(profile, content_language), table=table,
        target_chars=target_chars, cps=cps, duration=duration, selection=selection,
        style=resolved_style, style_guidance=style_guidance, output_format=output_format,
    )

    def _derive_tts_instruct() -> str:
        if profile is None:
            return ""
        genre = (profile.genre or "").lower()
        tone = f"{profile.tone} {profile.language_style}".lower()
        for source in (genre, tone):
            if any(k in source for k in ("sport", "action", "excited", "energetic", "crowd")):
                return "energetic, excited, lively, upbeat"
            if any(k in source for k in ("travel", "scenery", "storytelling", "nature")):
                return "warm, awestruck, natural, conversational"
            if any(k in source for k in ("tutorial", "edu", "tech", "explain")):
                return "clear, calm, confident, friendly"
            if any(k in source for k in ("event", "news", "observational")):
                return "curious, alert, restrained surprise, conversational"
        return "natural, warm, conversational"

    def finish(segments: list[NarrationSegment], *, expand_actions: bool = True) -> list[NarrationSegment]:
        instruct = _derive_tts_instruct()
        if instruct:
            segments = [s if s.instruct else replace(s, instruct=instruct) for s in segments]
        if expand_actions and segments and not plan.contextual and not brief.strip():
            missing, replacements = _short_action_lines(segments, draft_scenes, content_language)
            for original, complete in replacements:
                revised = fit([complete if segment is original else segment for segment in segments])
                if len(revised) == len(segments):
                    segments = revised
            if missing:
                segments = fit([*segments, *missing], prefer_actions=True)
        parts = [part for segment in segments for part in _split_timed_sentences(segment, by_id, content_language)]
        for index, segment in enumerate(parts, start=1):
            segment.id = index
        LOG.info("Narration complete: %d segments, %d characters (target %d)",
                 len(parts), sum(len(segment.text) for segment in parts), target_chars)
        return parts

    if profile is not None and (duration >= 60 or (plan.contextual and len(draft_scenes) >= 3)):
        from .story import plan_story, polish_story

        # Never let rejected wording restore a speculative tail from the vision model.
        story_catalog = catalog
        if plan.contextual:
            boundary = re.compile(load_prompt(content_language, "story_inference").strip(), re.IGNORECASE)
            story_catalog = {
                key: segment if segment.action_evidence else replace(
                    segment, text=_observed_prefix(segment.text, content_language, boundary),
                )
                for key, segment in catalog.items()
            }
        story_brief: dict = {}
        story = plan_story(
            client, story_catalog, by_id, language=content_language, brief=brief,
            focus=f"{profile.subject} | {plan.focus}" if profile is not None and profile.subject.strip() else plan.focus,
            style=resolved_style + "\n" + style_guidance + "\n" + editorial,
            duration=duration, budget=target_chars, suggested=min_segments,
            story_brief_out=story_brief,
        )
        if story is not None:
            originals = [replace(story_catalog[line.evidence_id], id=i) for i, line in enumerate(story, 1)]
            valid = _observation_segments(originals, by_id, stage="story_evidence")
            # Keep verified timing for action witnesses. Check each original paraphrase
            # independently so one unsupported phrase cannot discard the whole story.
            alternate = {}
            editable = [s for s in valid if not s.action_evidence]
            profile_hint = (
                {
                    "subject": profile.subject,
                    "genre": profile.genre,
                    "tone": profile.tone,
                    "intent": profile.intent,
                    "language_style": profile.language_style,
                }
                if profile is not None
                else None
            )
            line_caps = {
                s.id: max(
                    10,
                    int(
                        max(
                            0.0,
                            (by_id[s.scene_ids[-1]].end - by_id[s.scene_ids[0]].start - min_gap_seconds),
                        )
                        * cps
                        * 0.9,
                    ),
                )
                for s in editable
                if s.scene_ids and s.scene_ids[0] in by_id and s.scene_ids[-1] in by_id
            }
            if oral_polish and plan.contextual and editable:
                copied = sum(not story[s.id - 1].spoken or
                             _clean_text(story[s.id - 1].spoken, content_language) == s.text for s in editable)
                if copied >= 2 or (len(editable) <= 2 and copied >= 1):
                    alternate = polish_story(
                        client, content_language, brief, editable,
                        profile_hint=profile_hint, story_brief=story_brief or None, max_chars=line_caps,
                    )
                    LOG.info("Requested whole-story wording for %d copied observations (got %d)",
                             copied, len(alternate))
            rejections: dict[int, str] = {}
            rewritten = []
            for original in valid:
                wording = alternate.get(original.id, story[original.id - 1].spoken)
                if not wording or original.action_evidence or not oral_polish:
                    continue
                wording = _clean_text(wording, content_language)
                candidate = replace(original, text=wording)
                if wording == original.text:
                    continue
                if len(wording) <= 500 and fit([candidate]):
                    rewritten.append(candidate)
                else:
                    cap = line_caps.get(original.id, 0)
                    rejections[original.id] = f"too_long(chars={len(wording)},max={cap})"
                    LOG.warning("Narration polish dropped segment_id=%d reason=budget_or_length chars=%d max=%d",
                                original.id, len(wording), cap)
            story_sources = {s.id: s.text for s in valid}
            word_by_id = {s.id: s.text for s in rewritten}
            previous_by_id = {
                valid[idx].id: word_by_id.get(valid[idx - 1].id, valid[idx - 1].text)
                for idx in range(1, len(valid))
            }
            accepted = _grounded_segments(client, rewritten, by_id, brief, content_language,
                                          contextual=plan.contextual, stage="story_review",
                                          story_sources=story_sources, rejections=rejections,
                                          previous_by_id=previous_by_id)
            retryable_prefixes = (
                "new_guard_term(", "new_posture_state(", "inference_boundary",
                "number_mismatch(", "review_issue(", "too_long(",
            )
            if oral_polish and plan.contextual and rejections:
                orig_by_id = {s.id: s for s in valid}
                retry_sources = [
                    s for s in orig_by_id.values()
                    if s.id in rejections and not s.action_evidence
                    and rejections[s.id].startswith(retryable_prefixes)
                ]
                if retry_sources:
                    retry_words = polish_story(
                        client, content_language, brief, retry_sources,
                        feedback={s.id: rejections[s.id] for s in retry_sources},
                        profile_hint=profile_hint, story_brief=story_brief or None, max_chars=line_caps,
                    )
                    retry_candidates = []
                    for original in retry_sources:
                        wording = retry_words.get(original.id, "")
                        if not wording:
                            continue
                        wording = _clean_text(wording, content_language)
                        candidate = replace(original, text=wording)
                        if wording != original.text and len(wording) <= 500 and fit([candidate]):
                            retry_candidates.append(candidate)
                    if retry_candidates:
                        recovered = _grounded_segments(
                            client, retry_candidates, by_id, brief, content_language,
                            contextual=plan.contextual, stage="story_review_retry",
                            story_sources=story_sources, previous_by_id=previous_by_id,
                        )
                        accepted.extend(recovered)
                        LOG.info("Story polish retry recovered %d of %d rejected paraphrases",
                                 len(recovered), len(retry_candidates))
            LOG.info("Narration story verified %d of %d paraphrases", len(accepted), len(rewritten))
            revised = {s.id: s for s in accepted}
            selected = [revised.get(s.id, s) for s in valid]
            fitted = fit(selected, one_per_scene=True, stage="story_fit")
            exact = fit(valid, one_per_scene=True)
            if len(exact) > len(fitted):
                fitted = exact
            LOG.info("Narration story retained %d of %d selected beats", len(fitted), len(story))
            return finish(fitted, expand_actions=False)

    fallback = None
    verified_fallback = []
    if not plan.contextual and not brief.strip() and not custom_style and style_preset == "oral":
        fallback = _fallback_segments(draft_scenes, content_language)
        verified_fallback = fit([
            segment for segment in fallback if segment.action_evidence
            and _clauses(segment.text) <= narration_witness_ranges(segment, by_id).keys()
        ], one_per_scene=True, prefer_actions=True)
    LOG.info(
        "Writing narration with the local LLM (%s, target about %d characters); first request may take a moment while the model loads...",
        getattr(client, "model", "ollama"),
        target_chars,
    )
    try:
        raw = client.chat(
            [{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max(1200, target_chars * 3),
            retries=1 if verified_fallback else 3, **draft_options,
        )
    except OllamaError:
        if not verified_fallback:
            raise
        _rejected("draft", "request_failed")
        LOG.warning("Narration stage=fallback reason=draft_request_failed source=timed_facts")
        return finish(verified_fallback)

    direct: dict[int, NarrationSegment] = {}
    draft = _model_segments(
        raw, draft_scenes, content_language, stage="draft", finish_reason=getattr(client, "last_finish_reason", None),
        catalog=catalog, direct=direct,
    )
    segments = fit(draft, stage="draft_fit")
    review_stage = "draft_review"
    if len(segments) < len(draft):
        total_chars = sum(len(segment.text) for segment in draft)
        LOG.info(
            "Draft does not fit the scene or overall budget (%d characters, cap %d); requesting shorter lines...",
            total_chars, target_chars,
        )
        condensed = _condense_segments(
            client, draft, by_id, target_chars=target_chars, language=content_language,
            fixed_ids=set(direct), editorial=profile_block + editorial if plan.contextual else "",
        )
        fitted = fit(condensed, stage="compression_fit")
        use_compression = len(fitted) >= max(1, len(segments))
        if not use_compression and not plan.contextual and not brief.strip():
            draft_ids = {segment.id for segment in segments}
            reselected = [segment for segment in fitted if segment.id in direct and segment.id not in draft_ids]
            if reselected:
                protected = [segment for segment in segments if _has_action_witness(segment)]
                revised = fit([*protected, *reselected])
                revised_ids = {segment.id for segment in revised}
                if all(segment.id in revised_ids for segment in protected) and revised_ids - draft_ids:
                    for segment in segments:
                        if segment.id not in revised_ids:
                            trial = fit([*revised, segment])
                            if len(trial) > len(revised):
                                revised = trial
                    for segment in reselected:
                        if segment.id in revised_ids:
                            LOG.info("Narration stage=compression_fit segment_id=%d result=budget_rebalanced",
                                     segment.id)
                    fitted = revised
                    use_compression = True
        if use_compression:
            for segment in fitted:
                LOG.info("Narration stage=compression_fit segment_id=%d scene_ids=%s result=retained",
                         segment.id, ",".join(map(str, segment.scene_ids)))
            segments = fitted
            review_stage = "compression_review"
        else:
            for segment in fitted:
                _rejected("compression_fit", "kept_longer_draft", segment)

    if plan.contextual and draft and not segments:
        draft_text = json.dumps([{"scene_ids": segment.scene_ids, "text": segment.text} for segment in draft],
                                ensure_ascii=False)
        shortened = _rewrite_segments(
            client, text(content_language, "script.context_short_retry", target_chars=target_chars,
                         style=resolved_style) + draft_text,
            temperature=0.3, max_tokens=500, scenes=draft_scenes, content_language=content_language,
            stage="short_retry",
        )
        segments = fit(shortened or [], stage="short_retry_fit")
        if segments:
            direct.clear()
            review_stage = "short_retry_review"

    unpolished = None
    should_polish = (
        oral_polish
        and segments
        and any(segment.id not in direct for segment in segments)
        and not custom_style
        and speech_tone != "formal"
        and (
            speech_tone == "casual"
            or style_preset in {"oral", "casual", "commentary", "citywalk", "travel_vlog", "street_doc"}
        )
    )
    if should_polish:
        LOG.info("Polishing script for natural spoken delivery (%s)...", style_preset)
        polish_target = round(target_chars * 1.2) if (is_travel_style or plan.contextual) else target_chars
        polished = _rewrite_segments(
            client,
            _polish_prompt(segments, resolved_style + "\n" + profile_block + editorial,
                           polish_target, content_language,
                           scenes=by_id if has_curation else None),
            temperature=0.45,
            max_tokens=max(1200, polish_target * 3),
            scenes=draft_scenes,
            content_language=content_language,
            stage="polish",
        )
        if polished:
            if [segment.scene_ids for segment in polished] != [segment.scene_ids for segment in segments]:
                for segment in segments:
                    _rejected("polish", "scene_alignment_changed", segment)
            else:
                for candidate, original in zip(polished, segments, strict=True):
                    candidate.id = original.id
                    if not candidate.instruct and original.instruct:
                        candidate.instruct = original.instruct
                polished = [direct.get(candidate.id, candidate) for candidate in polished]
                elastic_cap = round(target_chars * 1.25) if (is_travel_style or plan.contextual) else target_chars
                polished_fit = _fit_segments(
                    polished, by_id, duration=duration, cps=cps, target_chars=elastic_cap,
                    start_offset=start_offset, tail_padding=tail_padding,
                    min_gap_seconds=min_gap_seconds, prefer_worth_speaking=has_curation,
                    stage="polish_fit",
                )
                if len(polished_fit) == len(polished):
                    unpolished = segments
                    segments = polished

    def review(candidates: list[NarrationSegment], stage: str) -> list[NarrationSegment]:
        selected = [candidate for candidate in candidates if candidate.id in direct]
        accepted = _observation_segments(selected, by_id, stage=stage)
        for candidate in accepted:
            LOG.info("Narration stage=%s segment_id=%d scene_ids=%s result=direct_evidence",
                     stage, candidate.id, ",".join(map(str, candidate.scene_ids)))
        accepted.extend(_grounded_segments(
            client, [candidate for candidate in candidates if candidate.id not in direct],
            by_id, brief, content_language, contextual=plan.contextual, stage=stage,
        ))
        accepted_ids = {candidate.id for candidate in accepted}
        return [candidate for candidate in candidates if candidate.id in accepted_ids]

    fitted_draft = bool(segments)
    if style_preset in {"citywalk", "travel_vlog", "street_doc"} and segments:
        # Travel/street presets encourage natural spoken paraphrasing rather than verbatim quotes.
        for candidate in segments:
            LOG.info(
                "Narration stage=%s segment_id=%d scene_ids=%s result=travel_editorial",
                "polish_review" if unpolished is not None else review_stage,
                candidate.id,
                ",".join(map(str, candidate.scene_ids)),
            )
        checked = list(segments)
    elif plan.strategy == "observe" and duration < 60 and segments:
        # Short observational clips allow natural conversational phrasing while
        # still rejecting rule conflicts and unsupported cut or action claims.
        checked = _observation_segments(
            segments, by_id, stage="polish_review" if unpolished is not None else review_stage,
        )
    else:
        checked = review(segments, "polish_review" if unpolished is not None else review_stage)
        if unpolished is not None and len(checked) < len(segments):
            original = review(unpolished, review_stage)
            if len(original) >= len(checked):
                checked = original
    if len(checked) != len(segments):
        LOG.warning("Narration evidence check retained %d of %d segments", len(checked), len(segments))
    if is_travel_style and segments:
        final_cap = round(target_chars * 1.25)
        segments = _fit_segments(
            checked, by_id, duration=duration, cps=cps, target_chars=final_cap,
            start_offset=start_offset, tail_padding=tail_padding,
            min_gap_seconds=min_gap_seconds, prefer_worth_speaking=has_curation,
            stage="final_fit",
        )
    else:
        segments = fit(checked, stage="final_fit") if plan.contextual or any(map(_has_timed_observations, draft_scenes)) else checked
    if not segments:
        reason = ("no_draft" if not draft else "final_fit_rejected" if checked
                  else "no_fitted_draft" if not fitted_draft
                  else "review_rejected")
        LOG.warning("Narration stage=fallback reason=%s", reason)
        if plan.contextual:
            recovered = fit(_recover_editorial(client, catalog, by_id, plan, brief, content_language, reason),
                            one_per_scene=True, stage="recovery_fit")
            if recovered:
                LOG.info("Narration stage=recovery result=selected_observations count=%d", len(recovered))
                return finish(recovered)
            LOG.info("Leaving the footage without narration because no editorial draft passed review")
            return finish([])
        if fallback is None:
            fallback = _fallback_segments(draft_scenes, content_language)
        segments = fit([segment for segment in fallback if segment.action_evidence], one_per_scene=True,
                       prefer_actions=not brief.strip())
        source = "timed_facts"
        if not segments:
            observed = fit(fallback, one_per_scene=True)
            if observed:
                segments = fit(_select_scene_facts(client, draft_scenes, target_chars, min_segments, content_language)) or observed
                source = "scene_facts"
            else:
                limits = {}
                for scene in draft_scenes:
                    available = min(scene.end, duration - tail_padding) - max(scene.start, start_offset)
                    limits[scene.id] = (min(target_chars, math.floor(available * cps))
                                        if available >= _MIN_SPOKEN_SECONDS else 0)
                segments = fit(_compact_scene_facts(client, draft_scenes, limits, target_chars, content_language),
                               one_per_scene=True)
                source = "compacted_scene_facts" if segments else "omitted"
        LOG.warning("Narration stage=fallback result=%s segments=%d", source, len(segments))
    return finish(segments)


def _normalise_spacing(value: str, language: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    return value if language == "en" else re.sub(r"(?<![A-Za-z0-9]) | (?![A-Za-z0-9])", "", value)


def _clean_text(text: str, content_language: str = "zh") -> str:
    text = _normalise_spacing(text, content_language)
    if content_language == "en":
        if text and not text.endswith((".", "!", "?", '."', '!"', '?"', ".”", "!”", "?”")):
            text += "."
        return text
    text = text.replace("..", "。").replace("，，", "，")
    if text and not text.endswith(("。", "！", "？", "…")):
        text += "。"
    return text
