"""Explicit static registry of built-in ReachReel feature plugins."""
from __future__ import annotations

from .features.catalog import plugin as catalog_plugin
from .features.delivery import plugin as delivery_plugin
from .features.diagnostics import plugin as diagnostics_plugin
from .features.editing import plugin as editing_plugin
from .features.production import plugin as production_plugin
from .features.stages import plugin as stages_plugin
from .features.voice_profiles import plugin as voice_profiles_plugin
from .plugin import FeaturePlugin

BUILTIN_PLUGINS: tuple[FeaturePlugin, ...] = (
    diagnostics_plugin,
    stages_plugin,
    production_plugin,
    catalog_plugin,
    delivery_plugin,
    editing_plugin,
    voice_profiles_plugin,
)
