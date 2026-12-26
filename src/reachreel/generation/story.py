"""Plan a chronological narration over a bounded set of cited scene observations."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..domain.models import NarrationSegment, Scene
from ..engines.vlm import OllamaClient, OllamaError
from ..prompts import load_prompt

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class StoryLine:
    evidence_id: str
    spoken: str


def _groups(
    catalog: dict[str, NarrationSegment], scenes: dict[int, Scene], count: int,
) -> list[dict[str, str]]:
    """Divide by playback time, reserving at least one distinct scene per beat."""
    grouped: dict[int, dict[str, str]] = {}
    for key, segment in catalog.items():
        grouped.setdefault(segment.scene_ids[0], {})[key] = segment.text
    ordered = sorted(grouped, key=lambda sid: scenes[sid].start)
    count = min(count, len(ordered))
    start, end = scenes[ordered[0]].start, scenes[ordered[-1]].end
    groups = []
    left = 0
    for n in range(1, count + 1):
        boundary = start + (end - start) * n / count
        right = left + 1
        while right < len(ordered) - (count - n) and (n == count or scenes[ordered[right]].end <= boundary):
            right += 1
        ids = ordered[left:right]
        if len(ids) > 4:
            ids = [ids[round(i * (len(ids) - 1) / 3)] for i in range(4)]
        group = {}
        for sid in ids:
            keys = sorted(
                grouped[sid],
                key=lambda key: (not catalog[key].action_evidence, len(catalog[key].text.strip()) < 10),
            )
            unique = {}
            for key in keys:
                unique.setdefault(grouped[sid][key], key)
            group.update({key: grouped[sid][key] for key in list(unique.values())[:6]})
        groups.append(group)
        left = right
    return groups


def _similar(left: str, right: str) -> bool:
    matcher = SequenceMatcher(None, left, right)
    return (re.findall(r"\d+", left) == re.findall(r"\d+", right)
            and (matcher.ratio() >= 0.86 or matcher.find_longest_match().size >= max(10, 0.72 * max(len(left), len(right)))))


def _repeats_adjacent(left: str, right: str) -> bool:
    """Detect consecutive observations describing the same static landmark/framing."""
    if _similar(left, right):
        return True
    if min(len(left), len(right)) < 18 or re.findall(r"\d+", left) != re.findall(r"\d+", right):
        return False
    matcher = SequenceMatcher(None, left, right)
    if re.search(r"[\u3400-\u9fff]", left + right):
        return matcher.ratio() >= 0.38 and matcher.find_longest_match().size >= 4
    return matcher.ratio() >= 0.55 and matcher.find_longest_match().size >= 10


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _outline(
    client: OllamaClient, language: str, context: dict, groups: list[dict[str, str]],
) -> tuple[dict[str, dict[str, str]], dict]:
    """Build a bounded 3-level director brief (thesis, chapters, passage anchors).

    Accepts either the structured ARC-Chapter-style envelope
    ``{thesis, mood, chapters, drop_windows, windows}`` or a legacy flat
    ``{window_id: {anchor, purpose}}`` mapping for backward compatibility.
    """
    windows = {str(i): {k: v[:120] for k, v in group.items()} for i, group in enumerate(groups, 1)}
    # Retain coverage of every passage even when the catalog is dense.
    if sum(len(v.encode()) for group in windows.values() for v in group.values()) > 18000:
        windows = {i: {k: group[k][:60] for k in list(group)[:5]} for i, group in windows.items()}
    window_schema = _object({i: _object({
        "anchor": {"type": "string", "enum": [*group, "skip"]},
        "purpose": {"type": "string", "maxLength": 100},
    }) for i, group in windows.items()})
    chapter_schema = _object({
        "title": {"type": "string", "maxLength": 60},
        "abstract": {"type": "string", "maxLength": 160},
        "mood": {"type": "string", "maxLength": 60},
        "start_window": {"type": "string", "enum": list(windows)},
        "end_window": {"type": "string", "enum": list(windows)},
    })
    schema = _object({
        "thesis": {"type": "string", "maxLength": 200},
        "mood": {"type": "string", "maxLength": 80},
        "chapters": {"type": "array", "items": chapter_schema, "maxItems": 4},
        "drop_windows": {"type": "array", "items": {"type": "string", "enum": list(windows)}},
        "windows": window_schema,
    })
    try:
        raw = client.chat([
            {"role": "system", "content": load_prompt(language, "story_outline")},
            {"role": "user", "content": json.dumps({**context, "windows": windows}, ensure_ascii=False)},
        ], temperature=0, max_tokens=2800, response_schema=schema, retries=1)
        result = json.loads(raw)
        if not isinstance(result, dict):
            return {}, {}
        brief: dict = {}
        raw_windows = result
        if isinstance(result.get("windows"), dict):
            raw_windows = result["windows"]
            thesis = str(result.get("thesis") or "").strip()[:200]
            mood = str(result.get("mood") or "").strip()[:80]
            chapters = []
            for ch in result.get("chapters") or []:
                if (isinstance(ch, dict) and isinstance(ch.get("title"), str)
                        and isinstance(ch.get("abstract"), str)
                        and ch.get("start_window") in windows
                        and ch.get("end_window") in windows):
                    chapters.append({
                        "title": ch["title"].strip()[:60],
                        "abstract": ch["abstract"].strip()[:160],
                        "mood": str(ch.get("mood") or "").strip()[:60],
                        "start_window": ch["start_window"],
                        "end_window": ch["end_window"],
                    })
            drop_windows = [
                w for w in (result.get("drop_windows") or [])
                if isinstance(w, str) and w in windows
            ]
            if thesis:
                brief["thesis"] = thesis
            if mood:
                brief["mood"] = mood
            if chapters:
                brief["chapters"] = chapters
            if drop_windows:
                brief["drop_windows"] = list(dict.fromkeys(drop_windows))
        if raw_windows.keys() != windows.keys():
            return {}, {}
        plan = {}
        for i, options in windows.items():
            entry = raw_windows[i]
            if not isinstance(entry, dict) or not isinstance(entry.get("purpose"), str):
                return {}, {}
            anchor = entry.get("anchor")
            if not isinstance(anchor, str) or anchor not in [*options, "skip"]:
                return {}, {}
            plan[i] = {"anchor": anchor, "purpose": entry["purpose"][:100]}
        return plan, brief
    except (OllamaError, ValueError, RecursionError):
        LOG.warning("Whole-story planning unavailable, continuing with local windows")
        return {}, {}


def polish_story(
    client: OllamaClient, language: str, brief: str, lines: list[NarrationSegment], *,
    feedback: dict[int, str] | None = None,
    profile_hint: dict[str, str] | None = None,
    story_brief: dict | None = None,
    max_chars: dict[int, int] | None = None,
) -> dict[int, str]:
    """Request one editorial pass when the writer copied most of the observations."""
    facts = {str(s.id): s.text for s in lines if not s.action_evidence}
    if not facts:
        return {}
    payload: dict = {"brief": brief, "facts": facts}
    if story_brief:
        payload["story_brief"] = story_brief
    if max_chars:
        payload["max_chars"] = {str(k): int(v) for k, v in max_chars.items() if str(k) in facts and v > 0}
    if profile_hint:
        payload["profile"] = {k: v for k, v in profile_hint.items() if isinstance(v, str) and v.strip()}
    if feedback:
        payload["feedback"] = {str(k): v for k, v in feedback.items() if str(k) in facts}
    try:
        raw = client.chat([
            {"role": "system", "content": load_prompt(language, "story_polish")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ], temperature=0.35, retries=1, max_tokens=2400,
            response_schema=_object({i: {"type": "string", "maxLength": 500} for i in facts}))
        data = json.loads(raw)
        if not isinstance(data, dict) or data.keys() != facts.keys():
            LOG.warning("Story polish returned unexpected keys; expected %s", sorted(facts))
            return {}
        return {int(i): v.strip() for i, v in data.items() if isinstance(v, str) and 0 < len(v.strip()) <= 500}
    except (ValueError, OllamaError, RecursionError) as exc:
        LOG.warning("Story polish call failed: %s", exc)
        return {}


def plan_story(
    client: OllamaClient, catalog: dict[str, NarrationSegment], scenes: dict[int, Scene], *,
    language: str, brief: str, focus: str, style: str, duration: float, budget: int, suggested: int,
    story_brief_out: dict | None = None,
) -> list[StoryLine] | None:
    """Return None on unusable model output, keeping explicit silence distinct."""
    available = len({s.scene_ids[0] for s in catalog.values()})
    if available < 3:
        return None
    default = min(available, 36, max(3, suggested))
    context = {"brief": brief, "focus": focus, "style": style, "seconds": round(duration, 1),
               "budget": budget, "default_count": default}
    count = default
    if brief.strip():
        try:
            raw = client.chat([
                {"role": "system", "content": load_prompt(language, "story_intent")},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ], temperature=0, max_tokens=600, retries=2, response_schema=_object({
                "count": {"type": "integer", "minimum": 0, "maximum": 36},
                "subject": {"type": "string"}, "opening": {"type": "string"}, "closing": {"type": "string"},
                "direction": {"type": "string"}, "avoid": {"type": "string"},
            }))
            parsed = json.loads(raw)
            if (not isinstance(parsed, dict) or type(parsed.get("count")) is not int
                    or not 0 <= parsed["count"] <= 36
                    or not all(isinstance(parsed.get(k), str) for k in ("direction", "avoid"))):
                return None
            if not parsed["count"]:
                return []
            count = min(available, parsed["count"])
            context.update({k: parsed[k][:500] for k in ("direction", "avoid")})
            for key in ("opening", "closing", "subject"):
                term = parsed.get(key)
                if isinstance(term, str) and 2 <= len(term.strip()) <= 40 and term.casefold() in brief.casefold():
                    context[key] = term.strip().casefold()
        except (OllamaError, ValueError, RecursionError):
            return None
    groups = _groups(catalog, scenes, count)
    noise, identity_request, roles = map(re.compile, load_prompt(language, "story_filter").splitlines())
    avoid_roles = identity_request.search(context.get("avoid", ""))
    for i, group in enumerate(groups):
        # Filter before topic matching so a negated mention cannot win the opening.
        allowed = {k: v for k, v in group.items() if not (avoid_roles and roles.search(v))}
        preferred = {k: v for k, v in allowed.items() if not noise.search(v)}
        substantive = {k: v for k, v in (preferred or allowed).items() if len(v.strip()) >= 10}
        groups[i] = substantive or preferred or allowed
    for index, key in ((0, "opening"), (-1, "closing")):
        if key in context and count > 1:
            matches = {k: v for k, v in groups[index].items() if context[key] in v.casefold()}
            if matches:
                groups[index] = matches
                if key == "closing":
                    for i in range(1, count - 1):
                        alternatives = {k: v for k, v in groups[i].items() if context[key] not in v.casefold()}
                        if alternatives:
                            groups[i] = alternatives
    if "subject" in context:
        for i, group in enumerate(groups):
            topical = {k: v for k, v in group.items() if context["subject"] in v.casefold()}
            if topical and (not i or any(not any(_similar(v, prior) for prior in groups[i - 1].values())
                                         for v in topical.values())):
                groups[i] = topical
    if count >= 3:
        outline, story_brief = _outline(client, language, {**context, "count": count}, groups)
        if outline:
            context["outline"] = outline
            LOG.info("Narration outline linked %d passages", len(outline))
        if story_brief:
            context["story_brief"] = story_brief
            if story_brief_out is not None:
                story_brief_out.update(story_brief)
            LOG.info("Director brief thesis=%r chapters=%d drop=%s",
                     story_brief.get("thesis", ""), len(story_brief.get("chapters", [])),
                     story_brief.get("drop_windows", []))
    completed = 0
    LOG.info("Narration story plan: %d beats across %d eligible scenes", count, available)
    lines: list[StoryLine] = []
    # Carry the last accepted sources forward without growing the prompt with the video.
    for offset in range(0, count, 6):
        windows = {str(i + 1): groups[i] for i in range(offset, min(count, offset + 6))}
        payload = {**context, "count": count, "windows": windows,
                   "previous_spoken": [line.spoken[:240] for line in lines[-2:]],
                   "previous": [catalog[line.evidence_id].text for line in lines[-3:]]}
        schema = _object({key: _object({
            "pick": {"type": "string", "enum": [*options, "skip"]}, "spoken": {"type": "string"},
        }) for key, options in windows.items()})
        backup = None
        for attempt in range(2):
            try:
                raw = client.chat([
                    {"role": "system", "content": load_prompt(language, "story_draft")},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ], temperature=0.1, max_tokens=1600 * (attempt + 1), retries=1, response_schema=schema)
                data = json.loads(raw)
                if not isinstance(data, dict) or set(data) != set(windows):
                    continue
                if all(isinstance(data[k], dict) and isinstance(data[k].get("spoken"), str)
                       and data[k].get("pick") in [*options, "skip"] for k, options in windows.items()):
                    chosen = [StoryLine(data[k]["pick"], data[k]["spoken"].strip())
                              for k in windows if data[k]["pick"] != "skip"]
                    repeated = []
                    previous = [catalog[line.evidence_id].text for line in lines]
                    for line in chosen:
                        fact = catalog[line.evidence_id].text
                        adjacent = bool(previous) and _repeats_adjacent(previous[-1], fact)
                        if adjacent or any(_similar(earlier, fact) for earlier in previous):
                            repeated.append(fact)
                        previous.append(fact)
                    if repeated and not attempt:
                        backup = chosen
                        payload["repeated"] = repeated
                        continue
                    completed += 1
                    lines.extend(chosen)
                    break
            except (OllamaError, ValueError, RecursionError):
                continue
        else:
            if backup:
                completed += 1
                lines.extend(backup)
            else:
                LOG.warning("Narration story window unavailable at beat %d", offset + 1)
    if not completed:
        return None
    # Give the requested closing priority when even the second selection repeats a fact.
    unique: list[StoryLine] = []
    for line in lines:
        fact = catalog[line.evidence_id].text
        duplicate = next((item for item in unique if _similar(catalog[item.evidence_id].text, fact)), None)
        if duplicate:
            if "closing" not in context or line.evidence_id not in groups[-1]:
                continue
            unique.remove(duplicate)
        unique.append(line)
    return unique
