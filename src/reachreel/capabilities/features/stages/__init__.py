"""Stages feature plugin (analyze, script, voiceover, subtitle, mix, render, check-video)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import (
    AnalyzeModule,
    CheckVideoModule,
    MixModule,
    RenderModule,
    ScriptModule,
    SubtitleModule,
    TranslateSubtitlesModule,
    VoiceoverModule,
)
from .renderers import render_check_video, render_stage_output


class StagesPlugin:
    id = "reachreel.stages"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.stage.analyze", AnalyzeModule(), renderer=render_stage_output)
        host.register_module("reel.stage.script", ScriptModule(), renderer=render_stage_output)
        host.register_module("reel.stage.voiceover", VoiceoverModule(), renderer=render_stage_output)
        host.register_module("reel.stage.subtitle", SubtitleModule(), renderer=render_stage_output)
        host.register_module(
            "reel.stage.translate_subtitles", TranslateSubtitlesModule(), renderer=render_stage_output,
        )
        host.register_module("reel.stage.mix", MixModule(), renderer=render_stage_output)
        host.register_module("reel.stage.render", RenderModule(), renderer=render_stage_output)
        host.register_module("reel.stage.check_video", CheckVideoModule(), renderer=render_check_video)


plugin = StagesPlugin()
