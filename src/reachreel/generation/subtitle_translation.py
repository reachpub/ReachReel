"""Translate subtitle text while preserving its authored cue boundaries."""
from __future__ import annotations

import json
from dataclasses import replace
from functools import lru_cache
from unicodedata import name

from babel import Locale, UnknownLocaleError
from py3langid.langid import MODEL_FILE, LanguageIdentifier

from ..domain.models import Cue
from ..engines.vlm import OllamaClient
from ..i18n import t
from ..prompts import load_prompt

_BATCH_SIZE = 24
_TRACK_CONFIDENCE = 0.75
_CUE_CONFIDENCE = 0.95


@lru_cache(maxsize=1)
def _language_identifier() -> LanguageIdentifier:
    return LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)


def _language_name(tag: str) -> str:
    english = Locale("en")
    try:
        return Locale.parse(tag, sep="-").get_display_name(english)
    except (ValueError, UnknownLocaleError):
        return english.languages.get(tag.split("-", 1)[0], "")


def _validate_language(cues: list[Cue], tag: str, expected: str, language_name: str) -> None:
    identifier = _language_identifier()
    text = " ".join(cue.text for cue in cues)
    detected, confidence = identifier.classify(text)
    letters = [char for char in text if char.isalpha()]
    # Short English lines can be hard to classify, but Latin letters alone cannot form Japanese text.
    latin_only = bool(letters) and all(name(char, "").startswith("LATIN ") for char in letters)
    if expected == "ja" and latin_only:
        raise RuntimeError(t("subtitle_translation.japanese_script_missing", language=language_name, tag=tag))
    if detected != expected and confidence >= _TRACK_CONFIDENCE:
        raise RuntimeError(t("subtitle_translation.wrong_language", language=language_name, tag=tag, detected=detected))
    # Allow isolated names and short interjections when language identification is uncertain.
    for index, cue in enumerate(cues, start=1):
        detected, confidence = identifier.classify(cue.text)
        if detected != expected and confidence >= _CUE_CONFIDENCE:
            raise RuntimeError(t(
                "subtitle_translation.wrong_cue_language", language=language_name, tag=tag, detected=detected, cue=index,
            ))


def translate_cues(cues: list[Cue], target_language: str, client: OllamaClient) -> list[Cue]:
    expected = target_language.split("-", 1)[0]
    language_name = _language_name(target_language)
    if not language_name or expected not in _language_identifier().labels:
        raise ValueError(t("subtitle_translation.unsupported_language", tag=target_language))
    prompt = load_prompt("en", "subtitle_translation").format(language=language_name, tag=target_language)
    request = load_prompt("en", "subtitle_translation_request").format(language=language_name, tag=target_language)
    translated: list[Cue] = []
    for start in range(0, len(cues), _BATCH_SIZE):
        batch = cues[start:start + _BATCH_SIZE]
        source = {str(index): cue.text for index, cue in enumerate(batch, start=start + 1)}
        raw = client.chat(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": request + json.dumps(source, ensure_ascii=False)},
            ],
            temperature=0.1,
            max_tokens=4096,
            response_schema={
                "type": "object",
                "properties": {key: {"type": "string"} for key in source},
                "required": list(source),
                "additionalProperties": False,
            },
        )
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise RuntimeError(t("subtitle_translation.invalid_response")) from exc
        if not isinstance(result, dict) or result.keys() != source.keys() or any(
            not isinstance(value, str) or not value.strip() or "-->" in value or "\x00" in value
            for value in result.values()
        ):
            raise RuntimeError(t("subtitle_translation.invalid_response"))
        translated.extend(
            replace(cue, text=" ".join(result[key].split()))
            for key, cue in zip(source, batch, strict=True)
        )
    _validate_language(translated, target_language, expected, language_name)
    return translated
