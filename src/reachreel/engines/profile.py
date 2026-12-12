"""Whole-video understanding: ask the vision model what kind of video this is.

:mod:`reachreel.engines.vlm` reads several frames of one shot to prove what
happens inside it, and every artefact it produces is scoped to that shot. The
script stage needs one answer that no single shot carries: the genre, the
intended viewer, the mood, and therefore whether this footage wants a narrator
at all. That question needs frames from the whole source and its own prompt, so
it lives here rather than being bolted onto the shot pipeline.

Frames arrive as ``(timestamp, jpeg)`` pairs so this adapter stays independent
of the media modules that decode them.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from ..core.util import LOG
from ..domain.profile import (
    EDITING_APPROACHES,
    GENRES,
    LANGUAGE_STYLES,
    NARRATION_STRATEGIES,
    VideoProfile,
)
from ..prompts import load_prompt, text
from .vlm import OllamaClient, OllamaError

# Bump when the prompt or the answer schema changes so saved profiles expire.
PROFILE_VERSION = 3

MAX_PROFILE_ANSWER_TOKENS = 800
MIN_PROFILE_FRAMES = 6
MAX_PROFILE_FRAMES = 12


def analyze_profile(
    client: OllamaClient,
    frames: list[tuple[float, bytes]],
    *,
    duration: float,
    language: str,
    brief: str = "",
) -> VideoProfile | None:
    """Ask the vision model what this whole video is and how it should be narrated.

    Returns ``None`` when no usable answer comes back, so the caller keeps the
    scene-by-scene behaviour instead of failing the run.
    """
    if not frames:
        return None
    schema = {
        "type": "object",
        "properties": {
            "genre": {"enum": list(GENRES)},
            "subject": {"type": "string"},
            "viewer": {"type": "string"},
            "intent": {"type": "string"},
            "tone": {"type": "string"},
            "narration_strategy": {"enum": list(NARRATION_STRATEGIES)},
            "avoid": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
            "summary": {"type": "string"},
            "editorial_focus": {"type": "string"},
            "editing_approach": {"enum": list(EDITING_APPROACHES)},
            "language_style": {"enum": list(LANGUAGE_STYLES)},
            "editorial_reason": {"type": "string"},
        },
    }
    schema.update(required=list(schema["properties"]), additionalProperties=False)
    content: list[dict[str, Any]] = [
        {"type": "image_url", "image_url": {"url": _jpeg_data_uri(jpeg)}} for _, jpeg in frames
    ]
    content.append(
        {
            "type": "text",
            "text": load_prompt(language, "profile").format(
                count=len(frames),
                duration=duration,
                context=text(language, "vlm.context_label", context=brief) if brief.strip() else "",
            ),
        }
    )
    try:
        raw = client.chat(
            [{"role": "user", "content": content}],
            temperature=0.0,
            max_tokens=MAX_PROFILE_ANSWER_TOKENS,
            retries=1,
            response_schema=schema,
        )
    except OllamaError as exc:
        LOG.warning("Whole-video analysis was unavailable: %s", exc)
        return None
    profile = VideoProfile.from_dict(_json_object(raw))
    if profile is None:
        LOG.warning("Whole-video analysis returned no usable answer; narrating scene by scene")
    return profile


def profile_frame_count(duration: float) -> int:
    """Sample a handful of frames across the whole video."""
    return max(MIN_PROFILE_FRAMES, min(MAX_PROFILE_FRAMES, round(duration / 6) or MIN_PROFILE_FRAMES))


def profile_timestamps(duration: float, count: int) -> list[float]:
    """Evenly spaced sample times, kept off both ends of the source."""
    if duration <= 0 or count <= 0:
        return []
    margin = min(0.5, duration * 0.02)
    span = max(0.0, duration - 2 * margin)
    return [round(margin + span * (index + 0.5) / count, 3) for index in range(count)]


def _jpeg_data_uri(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def _json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0]
    try:
        value = json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            return {}
        try:
            value = json.loads(cleaned[start:end + 1])
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}
