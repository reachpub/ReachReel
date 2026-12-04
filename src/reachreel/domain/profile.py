"""Whole-video profile: what kind of video this is and how it should be narrated.

A profile is shared by the vision adapter that produces it, the orchestrator
that stores it, and the script writer that reads it, so the model lives in
``domain`` with no adapter or media dependency.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

GENRES = ("scenery", "vlog", "craft", "food", "event", "portrait", "city", "wildlife", "other")

# How narration should behave in this video. ``describe_action`` is the
# step-by-step account that suits footage of someone doing something.
NARRATION_STRATEGIES = ("describe_action", "observe", "narrate", "inform", "silent")

# Strategies whose lines describe appearance instead of asserting a timed action.
OBSERVATION_STRATEGIES = ("observe", "narrate")


@dataclass
class VideoProfile:
    """Whole-video context that single-shot analysis cannot provide."""

    genre: str = "other"
    subject: str = ""
    viewer: str = ""
    intent: str = ""
    tone: str = ""
    narration_strategy: str = "describe_action"
    avoid: list[str] = field(default_factory=list)
    summary: str = ""

    @property
    def narrates(self) -> bool:
        return self.narration_strategy != "silent"

    @property
    def observes(self) -> bool:
        return self.narration_strategy in OBSERVATION_STRATEGIES

    def to_dict(self) -> dict[str, Any]:
        return {
            "genre": self.genre,
            "subject": self.subject,
            "viewer": self.viewer,
            "intent": self.intent,
            "tone": self.tone,
            "narration_strategy": self.narration_strategy,
            "avoid": list(self.avoid),
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, value: Any) -> VideoProfile | None:
        """Rebuild a profile from saved JSON, rejecting anything unusable."""
        if not isinstance(value, dict):
            return None
        profile = cls(
            genre=_choice(value.get("genre"), GENRES, "other"),
            subject=_short(value.get("subject")),
            viewer=_short(value.get("viewer")),
            intent=_short(value.get("intent")),
            tone=_short(value.get("tone")),
            narration_strategy=_choice(value.get("narration_strategy"), NARRATION_STRATEGIES,
                                       "describe_action"),
            avoid=[text for item in _list(value.get("avoid")) if (text := _short(item))][:4],
            summary=_short(value.get("summary")),
        )
        return profile if profile.summary or profile.subject else None


def _choice(value: Any, allowed: tuple[str, ...], fallback: str) -> str:
    candidate = str(value or "").strip().lower()
    return candidate if candidate in allowed else fallback


def _short(value: Any) -> str:
    return " ".join(str(value or "").split())[:120]


def _list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        return [value]
    return []
