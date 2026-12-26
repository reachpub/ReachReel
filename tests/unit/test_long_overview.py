"""Long-form overview dispatch, cache boundaries and command projection."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import click

from reachreel.cli.root import build_cli
from reachreel.core.config import Settings
from reachreel.domain.models import Scene, VideoInfo
from reachreel.engines.vlm import analyze_scenes, settings_key
from reachreel.pipeline.orchestrator import Pipeline


class OverviewTests(unittest.TestCase):
    def test_window_sampling_cannot_create_motion_evidence(self):
        scene = Scene(1, 0, 45, frames=list("abcde"))
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=[]) as frames, patch(
            "reachreel.engines.vlm.OllamaClient.chat",
            return_value=json.dumps({"summary": "A dial.", "details": ["Two terminals."],
                                     "timed_actions": [{"text": "Invalid"}]}),
        ) as model:
            flags = analyze_scenes([scene], base_url="http://localhost", model="local", analysis_mode="overview")
        self.assertFalse(flags)
        self.assertEqual(frames.call_args.args[0], ["a", "c", "e"])
        model.assert_called_once()
        self.assertEqual(scene.summary, "A dial.")
        self.assertEqual(scene.details, ["Two terminals."])
        self.assertFalse(scene.timed_actions)
        self.assertFalse(scene.entities)

    def test_cache_distinguishes_modes_and_instructions(self):
        params = {"content_language": "en", "model": "local", "max_width": 384, "frame_dedup": 1}
        keys = {settings_key(**params, context="Focus on wiring", analysis_mode=mode)
                for mode in ("action", "travel", "overview")}
        self.assertEqual(len(keys), 3)
        self.assertNotIn(settings_key(**params, context="New", analysis_mode="overview"), keys)

    def test_overview_only_when_requested_for_long_material(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]
        ) as analyze:
            video = Path(tmp) / "clip.mp4"
            video.touch()
            for enabled, duration, expected in [(False, 900, "action"), (True, 599, "action"), (True, 600, "overview")]:
                settings = Settings(long_video_overview=enabled, cache_enabled=False)
                pipeline = Pipeline(video, settings, workdir=Path(tmp) / "job")
                pipeline._info = VideoInfo(str(video), duration, 320, 240, 25, False)
                pipeline._scenes = [Scene(1, 0, duration)]
                pipeline.understand()
                self.assertEqual(analyze.call_args.kwargs["analysis_mode"], expected)
                self.assertEqual(analyze.call_args.kwargs["entity_analysis"], expected == "action")

    def test_option_reaches_cli_and_runtime(self):
        cli, runtime = build_cli()
        self.addCleanup(runtime.close)
        ctx = click.Context(cli)
        for name in ("analyze", "make", "script"):
            command = cli.get_command(ctx, name)
            for flag, value in (("--long-video-overview", True), ("--no-long-video-overview", False)):
                parsed = command.make_context(name, ["clip.mp4", flag])
                self.assertIs(parsed.params["long_video_overview"], value)
        with tempfile.TemporaryDirectory() as tmp, patch.object(Pipeline, "stage_analyze", autospec=True,
                                                               return_value=1.0) as analyze:
            video = Path(tmp) / "clip.mp4"
            video.touch()
            runtime.call("reel.stage.analyze", {"source": str(video), "workspace": tmp, "long_video_overview": True})
            self.assertTrue(analyze.call_args.args[0].settings.long_video_overview)
