"""Editing, import, undo and Studio-only job operations."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import (
    AuditionSegmentModule,
    EditModule,
    ImportArtifactsModule,
    ReviseNarrationModule,
    StudioCutsModule,
    SuggestCutsModule,
    SuggestEditModule,
    UndoModule,
    UpdateSettingsModule,
)
from .renderers import render_edit, render_import, render_suggest_cuts, render_undo


class EditingPlugin:
    id = "reachreel.editing"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.job.edit", EditModule(), renderer=render_edit)
        host.register_module("reel.job.suggest_cuts", SuggestCutsModule(), renderer=render_suggest_cuts)
        host.register_module("reel.job.import_artifacts", ImportArtifactsModule(), renderer=render_import)
        host.register_module("reel.job.undo", UndoModule(), renderer=render_undo)
        if host.include_internal:
            host.register_module("reel.internal.studio_cuts", StudioCutsModule())
            host.register_module("reel.internal.suggest_edit", SuggestEditModule())
            host.register_module("reel.internal.revise_narration", ReviseNarrationModule())
            host.register_module("reel.internal.audition_segment", AuditionSegmentModule())
            host.register_module("reel.internal.update_settings", UpdateSettingsModule())


plugin = EditingPlugin()
