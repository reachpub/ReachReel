"""Shared field rules and precedence for Studio changes and batch continuation."""
from __future__ import annotations

import math
from collections.abc import Mapping
from copy import copy
from pathlib import Path
from typing import Any

from ..core.config import Settings, normalize_quality, normalize_subtitle_render
from ..i18n import t
from .context import effective_overrides, resolve_config_path, saved_job_settings

# Each field owns a stage and an optional inclusive interval. Validate a patch
# before opening its job so a partially valid form can never publish a revision.
EDITABLE_SETTINGS: dict[str, tuple[type, str, tuple[float, float] | None]] = {
    "subtitle_size": (int, "render", (12, 200)),
    "subtitle_max_chars": (int, "subtitles", (0, 120)),
    "subtitle_preset": (str, "render", None),
    "subtitle_render": (str, "render", None),
    "subtitle_outline": (float, "render", (0, 50)),
    "subtitle_box_padding": (float, "render", (0, 50)),
    "subtitle_margin_v": (int, "render", (0, 800)),
    "subtitle_margin_left": (int, "render", (0, 800)),
    "subtitle_margin_right": (int, "render", (0, 800)),
    "burn_subtitles": (bool, "render", None),
    "bgm_volume": (float, "mix", (0, 2)),
    "bgm_duck_db": (float, "mix", (-48, 0)),
    "bgm_fade_seconds": (float, "mix", (0, 30)),
    "ambient_volume": (float, "mix", (0, 2)),
    "ambient_duck_db": (float, "mix", (-48, 0)),
    "loudness": (float, "mix", (-36, -3)),
    "output_height": (int, "render", (0, 4320)),
    "output_fps": (float, "render", (0, 120)),
    "quality": (str, "render", None),
}
EDITABLE_SETTING_NAMES = frozenset(EDITABLE_SETTINGS)


def previous_mix_loudness(manifest: Mapping[str, Any]) -> float:
    """Recover the last mix target when upgrading a checkpoint without mix_loudness."""
    saved = saved_job_settings(manifest)
    if "mix" in manifest.get("pending_settings_stages", ()):
        # The latest snapshot already describes the deferred mix.
        saved = manifest.get("render_settings", {})
    return saved.get("loudness", Settings.loudness)


def validate_setting(key: str, value: Any) -> Any:
    expected, _, bounds = EDITABLE_SETTINGS[key]
    if type(value) is not expected and not (expected is float and type(value) is int):
        raise ValueError(t("studio_settings.invalid", field=key))
    if bounds is not None:
        low, high = bounds
        if not low <= value <= high or not math.isfinite(value):
            raise ValueError(t("studio_settings.range", field=key, low=low, high=high))
        return expected(value)
    if key == "subtitle_preset":
        value = value.strip().lower()
        if value not in {"", "douyin", "reels", "shorts", "landscape"}:
            raise ValueError(t("studio_settings.invalid", field=key))
    if key in {"subtitle_render", "quality"}:
        normalize = normalize_quality if key == "quality" else normalize_subtitle_render
        try:
            return normalize(value, strict=True)
        except ValueError as exc:
            raise ValueError(t("studio_settings.invalid", field=key)) from exc
    return value


def explicit_job_fields(
    config_path: str | Path | None = None, overrides: Mapping[str, Any] | None = None,
) -> set[str]:
    """Only explicitly selected files supersede existing jobs' saved values."""
    path = resolve_config_path(config_path, use_installed=False)
    names = set(Settings.config_values(path))
    names.update(Settings.environment_values())
    names.update(effective_overrides(overrides))
    return names.intersection(EDITABLE_SETTING_NAMES)


def studio_overrides(config_path: str | Path | None = None) -> dict[str, Any]:
    """Show and enforce the same configured values used by stage workers."""
    return studio_status_settings(config_path)[0]


def qa_overrides(config: Mapping[str, Any]) -> dict[str, Any]:
    """Select only explicitly configured thresholds for an existing job."""
    return {key: value for key, value in config.items() if key.startswith("qa_")}


def studio_status_settings(config_path: str | Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read one configuration for editable fields and explicit QA threshold overrides."""
    config = Settings.config_values(resolve_config_path(config_path))
    names = (config.keys() | Settings.environment_values().keys()) & EDITABLE_SETTING_NAMES
    qa = qa_overrides(config)
    if not names:
        return {}, qa
    settings = Settings.from_config_values(config)
    return {name: getattr(settings, name) for name in names}, qa


def editable_changes(manifest: Mapping[str, Any], values: Mapping[str, Any]) -> set[str]:
    """Compare explicit values with the settings that produced the existing artifacts."""
    if not values:
        return set()
    saved = saved_job_settings(manifest)
    defaults = Settings()
    return {
        EDITABLE_SETTINGS[key][1] for key, value in values.items()
        if value != saved.get(key, getattr(defaults, key))
    }


def batch_job_settings(base: Settings, manifest: dict[str, Any], explicit_fields: set[str]) -> Settings:
    """Overlay this job's editable fields without mutating other clips or the batch recipe."""
    settings = copy(base)
    saved = saved_job_settings(manifest)
    for key in EDITABLE_SETTING_NAMES.intersection(saved).difference(explicit_fields):
        if saved[key] is not None:
            setattr(settings, key, saved[key])
    return settings
