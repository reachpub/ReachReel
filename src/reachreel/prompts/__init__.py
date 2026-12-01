"""Language-specific prompt packs.

Prompts are content, not code. The Chinese pipeline loads ``prompts/zh``;
English output loads ``prompts/en``. The selected pack follows
``Settings.content_language``.
"""
from __future__ import annotations

import re
import tomllib
from functools import lru_cache
from importlib import resources

DEFAULT_LANGUAGE = "zh"
SUPPORTED_LANGUAGES = ("zh", "en")


def normalize_language(language: str | None) -> str:
    """Return a supported prompt language, falling back to Chinese."""
    value = (language or "").strip().lower()
    if value in SUPPORTED_LANGUAGES:
        return value
    return DEFAULT_LANGUAGE


def load_prompt(language: str | None, name: str) -> str:
    """Load ``prompts/<language>/<name>.txt`` and fall back to Chinese."""
    requested = normalize_language(language)
    candidates = [requested]
    if DEFAULT_LANGUAGE not in candidates:
        candidates.append(DEFAULT_LANGUAGE)
    for candidate in candidates:
        path = resources.files(__package__) / candidate / f"{name}.txt"
        if path.is_file():
            return path.read_text(encoding="utf-8").strip() + "\n"
    raise FileNotFoundError(f"prompt pack not found: {name}.txt")


@lru_cache(maxsize=8)
def _claim_patterns(name: str) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(line, re.IGNORECASE)
        for language in SUPPORTED_LANGUAGES
        for line in load_prompt(language, name).splitlines()
        if line.strip()
    )


def asserts_cut(value: str) -> bool:
    """Recognize a new cutting claim in any supported output language."""
    return any(pattern.search(value) for pattern in _claim_patterns("cut_claims"))


def asserts_placement(value: str) -> bool:
    """Recognize a proposal to place an object on a support."""
    return any(pattern.search(value) for pattern in _claim_patterns("placement_claims"))


def asserts_placement_transition(value: str) -> bool:
    """Recognize a placement event asserted in a narration claim."""
    return any(pattern.search(value) for pattern in _claim_patterns("placement_transition_claims"))


def asserts_lift(value: str) -> bool:
    """Recognize taking an object off its support."""
    return any(pattern.search(value) for pattern in _claim_patterns("lift_claims"))


def asserts_supported_release(value: str) -> bool:
    """Recognize narration describing a hand releasing its hold on an object."""
    return any(pattern.search(value) for pattern in _claim_patterns("supported_release_claims"))


SUPPORT_EVIDENCE = (
    (asserts_lift, "lift_evidence"),
    (asserts_placement_transition, "placement_evidence"),
    (asserts_supported_release, "supported_release_evidence"),
)


def asserts_unbroken_visibility(value: str) -> bool:
    """Recognize prose asserting that a subject stayed visible throughout a window."""
    return any(pattern.search(value) for pattern in _claim_patterns("unbroken_visibility_claims"))


@lru_cache(maxsize=128)
def _target_claim_patterns(name: str, target: str) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(line.replace("<subject>", re.escape(target)), re.IGNORECASE)
        for language in SUPPORTED_LANGUAGES for line in load_prompt(language, name).splitlines()
        if line.strip()
    )


def _asserts_target_claim(value: str, target: str, name: str) -> bool:
    target = re.sub(r"^(?:a|an|the)\s+", "", target.casefold().strip())
    return bool(target) and any(pattern.search(value) for pattern in _target_claim_patterns(name, target))


def asserts_target_motion(value: str, target: str) -> bool:
    """Recognize prose that attributes translation to the named subject."""
    return _asserts_target_claim(value, target, "target_motion_claims")


def asserts_visual_count(value: str) -> bool:
    """Recognize an explicit quantity in freeform scene descriptions."""
    return any(pattern.search(value) for pattern in _claim_patterns("visual_count_claims"))


def asserts_target_return(value: str, target: str) -> bool:
    """Recognize prose describing a physical return to view for the named subject."""
    return _asserts_target_claim(value, target, "target_return_claims")


@lru_cache(maxsize=8)
def load_content(language: str | None, name: str = "messages") -> dict[str, str]:
    """Load the language-specific content catalog (fallbacks, labels, prompts)."""
    requested = normalize_language(language)
    catalog = _read_content(DEFAULT_LANGUAGE, name)
    if requested != DEFAULT_LANGUAGE:
        catalog.update(_read_content(requested, name))
    return catalog


def text(language: str | None, key: str, /, **params: object) -> str:
    """Render a content-catalog string for the selected content language."""
    template = load_content(language).get(key, key)
    try:
        return template.format(**params)
    except (KeyError, ValueError):
        return template


def _read_content(language: str, name: str) -> dict[str, str]:
    path = resources.files(__package__) / language / f"{name}.toml"
    if not path.is_file():
        return {}
    return _flatten(tomllib.loads(path.read_text(encoding="utf-8")))


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            result.update(_flatten(value, full))
        else:
            result[full] = str(value)
    return result
