"""Narration script generation with a local LLM."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from ..core.util import clamp
from ..domain.models import NarrationSegment, Scene
from ..engines.vlm import OllamaClient
from ..prompts import load_prompt, text

LOG = logging.getLogger("reachreel.generation.script")


def _scene_table(scenes: list[Scene], content_language: str = "zh") -> str:
    english = content_language == "en"
    lines = []
    separator = "; " if english else "；"
    list_separator = ", " if english else "、"
    for scene in scenes:
        details = separator.join(scene.details[:4])
        subjects = list_separator.join(scene.subjects[:4])
        actions = list_separator.join(scene.actions[:3])
        parts = [
            f"{scene.id}. {scene.start:.1f}-{scene.end:.1f}s",
            text(
                content_language,
                "script.table.place",
                value=scene.place or text(content_language, "vlm.unknown"),
            ),
            text(
                content_language,
                "script.table.description",
                value=scene.summary or text(content_language, "script.table.none"),
            ),
        ]
        if subjects:
            parts.append(text(content_language, "script.table.subjects", value=subjects))
        if actions:
            parts.append(text(content_language, "script.table.actions", value=actions))
        if details:
            parts.append(text(content_language, "script.table.details", value=details))
        if scene.mood:
            parts.append(text(content_language, "script.table.mood", value=scene.mood))
        if scene.hint:
            parts.append(text(content_language, "script.table.angle", value=scene.hint))
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict) and isinstance(value.get("segments"), list):
            return [item for item in value["segments"] if isinstance(item, dict)]
    except ValueError:
        pass
    match = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if match:
        try:
            value = json.loads(match.group(0))
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        except ValueError:
            pass
    return []


def _normalise_segments(
    raw_segments: list[dict[str, Any]],
    scenes: list[Scene],
    content_language: str = "zh",
) -> list[NarrationSegment]:
    valid_ids = {scene.id for scene in scenes}
    result: list[NarrationSegment] = []
    for item in raw_segments:
        text = _normalise_spacing(str(item.get("text") or ""), content_language)
        if not text:
            continue
        scene_ids_raw = item.get("scene_ids") or item.get("scenes") or []
        if isinstance(scene_ids_raw, (int, str)):
            scene_ids_raw = [scene_ids_raw]
        if not isinstance(scene_ids_raw, list):
            continue
        scene_ids: list[int] = []
        for value in scene_ids_raw:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number in valid_ids and number not in scene_ids:
                scene_ids.append(number)
        if not scene_ids:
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
                id=len(result) + 1,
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
    """Use only observed scene summaries and omit repeated descriptions."""
    seen: set[str] = set()
    segments = []
    for scene in scenes:
        summary = _clean_text(scene.summary.strip(), content_language)
        if summary and summary not in seen:
            segments.append(NarrationSegment(len(segments) + 1, [scene.id], summary))
            seen.add(summary)
    return segments


def _fit_segments(
    segments: list[NarrationSegment], scenes: dict[int, Scene], *,
    duration: float, cps: float, target_chars: int,
    start_offset: float, tail_padding: float, min_gap_seconds: float,
) -> list[NarrationSegment]:
    """Keep whole segments that fit their linked scene windows at normal speaking speed."""
    anchored = [
        (min(scenes[sid].start for sid in segment.scene_ids), segment)
        for segment in segments
    ]
    fitted = []
    cursor = start_offset
    remaining = target_chars
    for anchor, segment in sorted(anchored, key=lambda item: item[0]):
        start = max(anchor, cursor)
        end = min(duration - tail_padding, max(scenes[sid].end for sid in segment.scene_ids))
        count = len(segment.text)
        spoken = max(1.0, count / max(0.1, cps))
        if count <= remaining and start + spoken <= end + 0.001:
            fitted.append(segment)
            cursor = start + spoken + min_gap_seconds
            remaining -= count
    return fitted


def _scene_facts(scene_ids: list[int], scenes: dict[int, Scene]) -> list[str]:
    facts = []
    for sid in scene_ids:
        scene = scenes[sid]
        facts.extend((scene.summary, *scene.actions, *scene.details, *scene.subjects))
    return list(dict.fromkeys(fact for fact in facts if fact))


def _clauses(*values: str) -> set[str]:
    return {
        " ".join(part.casefold().split())
        for value in values
        for raw in re.split(r"[。！？；，!?;,]|\.\s+", value)
        if (part := raw.strip(". \t\n"))
    }


def _grounded_segments(
    client: OllamaClient, segments: list[NarrationSegment], scenes: dict[int, Scene],
    brief: str, language: str,
) -> list[NarrationSegment]:
    evidence = {}
    payload = []
    for index, segment in enumerate(segments, start=1):
        sources = _scene_facts(segment.scene_ids, scenes)
        evidence[index] = set(sources)
        payload.append({"id": index, "text": segment.text, "scene_facts": sources})
    if not payload:
        return []
    prompt = text(language, "script.grounding_instruction", brief=brief) + json.dumps(
        payload, ensure_ascii=False,
    )
    try:
        raw = client.chat(
            [{"role": "user", "content": prompt}], temperature=0.0,
            max_tokens=max(1000, sum(len(segment.text) for segment in segments) * 3),
        )
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Narration evidence check failed: %s", exc)
        return []
    accepted = set()
    for row in _extract_json_array(raw):
        index, quotes = row.get("id"), row.get("evidence")
        if type(index) is not int or index not in evidence or not isinstance(quotes, list) or not quotes:
            continue
        if all(
            isinstance(quote, str) and bool(quote) and (
                quote in evidence[index] or (len(quote.strip()) >= 4 and quote in brief)
            ) for quote in quotes
        ) and _clauses(segments[index - 1].text) <= _clauses(*quotes):
            accepted.add(index)
    return [segment for index, segment in enumerate(segments, start=1) if index in accepted]


def _select_scene_facts(
    client: OllamaClient, scenes: list[Scene], target_chars: int, min_segments: int, language: str,
) -> list[NarrationSegment]:
    facts_by_scene = {
        scene.id: list(dict.fromkeys(
            fact for fact in (scene.summary, *scene.actions, *scene.details) if fact.strip()
        ))
        for scene in scenes
    }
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
        LOG.warning("Narration fact selection failed: %s", exc)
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
            segments.append(NarrationSegment(len(segments) + 1, [scene_id], selected))
            used_scenes.add(scene_id)
            seen.add(selected)
    return segments


def _condense_prompt(
    segments: list[NarrationSegment],
    target_chars: int,
    content_language: str = "zh",
) -> str:
    payload = [{"scene_ids": s.scene_ids, "text": s.text} for s in segments]
    return (
        text(
            content_language,
            "script.condense_instruction",
            target_chars=target_chars,
        )
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + text(content_language, "script.condense_ending")
    )


def _polish_prompt(
    segments: list[NarrationSegment],
    style: str,
    target_chars: int,
    content_language: str = "zh",
) -> str:
    payload = [{"scene_ids": s.scene_ids, "text": s.text} for s in segments]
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
    label: str,
) -> list[NarrationSegment] | None:
    """Ask the LLM to revise an existing draft, returning None on error or empty parse."""
    try:
        raw = client.chat(
            [{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception as exc:  # noqa: BLE001
        LOG.warning("%s failed; keeping the previous script: %s", label, exc)
        return None
    revised = _normalise_segments(_extract_json_array(raw), scenes, content_language)
    for segment in revised:
        segment.text = _clean_text(segment.text, content_language)
    return revised or None


def generate_script(
    scenes: list[Scene],
    *,
    duration: float,
    client: OllamaClient,
    style: str,
    style_preset: str = "oral",
    style_guidance: str = "",
    oral_polish: bool = True,
    brief: str = "",
    cps: float = 3.9,
    density: float = 0.62,
    temperature: float = 0.6,
    content_language: str = "zh",
    start_offset: float = 0.7,
    tail_padding: float = 0.8,
    min_gap_seconds: float = 0.28,
) -> list[NarrationSegment]:
    target_chars = max(12, int(duration * cps * clamp(density, 0.2, 1.0)))
    min_segments = max(1, min(10, round(duration / 14)))
    custom_style = bool(style.strip())
    if custom_style:
        resolved_style = style.strip()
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
    context = (
        text(content_language, "script.context_label", context=brief)
        if brief
        else ""
    )
    prompt = load_prompt(content_language, "script").format(
        context=context,
        table=_scene_table(scenes, content_language),
        target_chars=target_chars,
        cps=cps,
        duration=duration,
        min_segments=min_segments,
        style=resolved_style,
        style_guidance=style_guidance,
    )
    LOG.info(
        "Writing narration with the local LLM (%s, target about %d characters); first request may take a moment while the model loads...",
        getattr(client, "model", "ollama"),
        target_chars,
    )
    raw = client.chat(
        [{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max(1200, target_chars * 3),
    )
    by_id = {scene.id: scene for scene in scenes}

    def fit(segments: list[NarrationSegment]) -> list[NarrationSegment]:
        return _fit_segments(
            segments, by_id, duration=duration, cps=cps, target_chars=target_chars,
            start_offset=start_offset, tail_padding=tail_padding, min_gap_seconds=min_gap_seconds,
        )

    draft = _normalise_segments(_extract_json_array(raw), scenes, content_language)
    for segment in draft:
        segment.text = _clean_text(segment.text, content_language)
    segments = fit(draft)
    if len(segments) < len(draft):
        total_chars = sum(len(segment.text) for segment in draft)
        LOG.info(
            "Draft does not fit the scene or overall budget (%d characters, cap %d); requesting shorter lines...",
            total_chars, target_chars,
        )
        condensed = _rewrite_segments(
            client,
            _condense_prompt(draft, target_chars, content_language),
            temperature=0.3,
            max_tokens=max(1000, target_chars * 3),
            scenes=scenes,
            content_language=content_language,
            label="Compression",
        )
        fitted = fit(condensed) if condensed else []
        if len(fitted) >= max(1, len(segments)):
            segments = fitted

    if (
        oral_polish
        and segments
        and not custom_style
        and style_preset in {"oral", "casual", "commentary"}
    ):
        LOG.info("Polishing script for natural spoken delivery (%s)...", style_preset)
        polished = _rewrite_segments(
            client,
            _polish_prompt(segments, resolved_style, target_chars, content_language),
            temperature=0.45,
            max_tokens=max(1200, target_chars * 3),
            scenes=scenes,
            content_language=content_language,
            label="Oral polish",
        )
        if (
            polished
            and [segment.scene_ids for segment in polished] == [segment.scene_ids for segment in segments]
            and len(fit(polished)) == len(polished)
            and all(
                _clauses(segment.text) <= _clauses(*_scene_facts(segment.scene_ids, by_id))
                for segment in polished
            )
        ):
            segments = polished

    checked = _grounded_segments(client, segments, by_id, brief, content_language)
    if len(checked) != len(segments):
        LOG.warning("Narration evidence check retained %d of %d segments", len(checked), len(segments))
    segments = checked
    if not segments:
        LOG.warning("No generated narration passed review; selecting existing scene facts")
        segments = fit(_select_scene_facts(client, scenes, target_chars, min_segments, content_language))
    if not segments:
        LOG.warning("No selected facts fit; trying observed scene summaries")
        segments = fit(_fallback_segments(scenes, content_language))
    if not segments:
        raise RuntimeError("No grounded narration fits the video. Review the scene analysis, increase the available time, or import a script.")

    for index, segment in enumerate(segments, start=1):
        segment.id = index
    LOG.info(
        "Narration complete: %d segments, %d characters (target %d)",
        len(segments),
        sum(len(s.text) for s in segments),
        target_chars,
    )
    return segments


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
