"""Whole-video profile: what kind of video this is and how it should be narrated.

A profile is shared by the vision adapter that produces it, the orchestrator
that stores it, and the script writer that reads it, so the model lives in
``domain`` with no adapter or media dependency.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

GENRES = ("travel", "scenery", "city", "vlog", "portrait", "event", "sports", "craft", "food", "wildlife", "other")

# How narration should behave in this video. ``describe_action`` is the
# step-by-step account that suits footage of someone doing something.
NARRATION_STRATEGIES = ("describe_action", "observe", "narrate", "inform", "silent")
EDITING_APPROACHES = (
    "scenic", "travel_story", "urban_observation", "personal_vlog", "documentary",
    "news", "sports", "tutorial", "explanation", "montage",
)
LANGUAGE_STYLES = (
    "observational", "conversational", "storytelling", "lyrical", "documentary",
    "explanatory", "dry_humor", "news", "play_by_play", "instructional",
)
_EDITING_BY_GENRE = {
    "travel": "travel_story", "scenery": "scenic", "city": "urban_observation",
    "vlog": "personal_vlog", "portrait": "documentary", "event": "documentary",
    "sports": "sports", "craft": "tutorial", "food": "tutorial", "wildlife": "documentary",
}
_STYLE_BY_STRATEGY = {
    "observe": "observational", "narrate": "storytelling", "inform": "explanatory",
    "describe_action": "instructional", "silent": "observational",
}

# Strategies that use the setting or story to guide the selection of evidence.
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
    editorial_focus: str = ""
    editing_approach: str = ""
    language_style: str = ""
    editorial_reason: str = ""

    @property
    def narrates(self) -> bool:
        return self.narration_strategy != "silent"

    @property
    def observes(self) -> bool:
        return self.narration_strategy in OBSERVATION_STRATEGIES

    @property
    def recommended_editing(self) -> str:
        if self.editing_approach:
            return self.editing_approach
        return _EDITING_BY_GENRE.get(self.genre, "explanation" if self.narration_strategy == "inform" else "")

    @property
    def recommended_language(self) -> str:
        if self.language_style:
            return self.language_style
        if self.recommended_editing == "sports":
            return "play_by_play"
        return _STYLE_BY_STRATEGY.get(self.narration_strategy, "")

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
            **({"editorial_focus": self.editorial_focus} if self.editorial_focus else {}),
            **({"editing_approach": self.editing_approach} if self.editing_approach else {}),
            **({"language_style": self.language_style} if self.language_style else {}),
            **({"editorial_reason": self.editorial_reason} if self.editorial_reason else {}),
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
            editorial_focus=_short(value.get("editorial_focus")),
            editing_approach=_choice(value.get("editing_approach"), EDITING_APPROACHES, ""),
            language_style=_choice(value.get("language_style"), LANGUAGE_STYLES, ""),
            editorial_reason=_short(value.get("editorial_reason")),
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
