"""Export a translated subtitle file from an existing job's SRT."""
from __future__ import annotations

import re
from pathlib import Path

from ..core.config import Settings
from ..core.util import atomic_write_json, sha1_file
from ..engines.vlm import OllamaClient, OllamaError
from ..generation.subtitle_translation import translate_cues
from ..i18n import t
from ..media.subtitles import validate_srt, write_srt
from .context import (
    ContextError,
    read_manifest_for_update,
    resolve_config_path,
    validate_job_paths,
    workdir_write_lock,
)

_LANGUAGE_TAG = re.compile(
    r"(?P<language>[a-z]{2,8})(?:-(?P<script>[a-z]{4}))?(?:-(?P<region>[a-z]{2}|[0-9]{3}))?",
    re.ASCII | re.IGNORECASE,
)


def normalize_target_tag(value: str) -> str:
    match = _LANGUAGE_TAG.fullmatch(value.strip())
    if not match:
        raise ValueError(t("subtitle_translation.invalid_language", language=value))
    language, script, region = match.groups()
    return "-".join(part for part in (language.lower(), script and script.title(), region and region.upper()) if part)


def export_translated_subtitles(
    workdir: str | Path, target_language: str, *, config_path: str | Path | None = None,
) -> Path:
    tag = normalize_target_tag(target_language)
    workdir = Path(workdir).expanduser().resolve()
    source = workdir / "subtitles.srt"
    output = workdir / f"subtitles.{tag}.srt"
    with workdir_write_lock(workdir):
        validate_job_paths(workdir, source.name, output.name)
        manifest = read_manifest_for_update(workdir)
        if manifest is None or not source.is_file():
            raise ContextError("REEL_MISSING_STAGE_INPUT", t("subtitle_translation.missing_source", workdir=workdir))
        try:
            cues, _ = validate_srt(source)
        except ValueError as exc:
            raise ValueError(t("subtitle_translation.invalid_source", path=source)) from exc
        source_key = sha1_file(source)
        # Read the Ollama endpoint from trusted local configuration, independent of the job snapshot.
        settings = Settings.load(resolve_config_path(config_path, use_installed=True))
        client = OllamaClient(settings.ollama_url, settings.llm_model)
        try:
            translated = translate_cues(cues, tag, client)
        except OllamaError as exc:
            raise ContextError("REEL_PREREQUISITE_MISSING", t("subtitle_translation.ollama_failed")) from exc
        if not source.is_file() or sha1_file(source) != source_key:
            raise RuntimeError(t("subtitle_translation.source_changed"))
        write_srt(translated, output)
        exports = manifest.get("subtitle_translations")
        if not isinstance(exports, dict):
            exports = {}
        exports[tag] = {"file": output.name, "source_key": source_key, "model": settings.llm_model}
        manifest["subtitle_translations"] = exports
        atomic_write_json(workdir / "manifest.json", manifest)
    return output
