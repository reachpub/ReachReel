from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from reachreel.core.config import Settings
from reachreel.core.progress import progress
from reachreel.domain.models import NarrationSegment, Scene
from reachreel.i18n import current_language, set_language
from reachreel.pipeline.orchestrator import Pipeline


class LiveProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(set_language, current_language())
        set_language("en")
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = root / "source.mp4"
        self.source.touch()
        self.pipeline = Pipeline(self.source, Settings(cache_enabled=False), workdir=root / "job")

    def test_heartbeat_interval_is_measured_from_the_last_update(self) -> None:
        repeated = Event()
        reports: list[float] = []

        class Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                if "current file" in record.getMessage():
                    reports.append(monotonic())
                    if len(reports) == 2:
                        repeated.set()

        with self.assertLogs("reachreel.progress"):
            logger = logging.getLogger("reachreel.progress")
            logger.addHandler(capture := Capture())
            self.addCleanup(logger.removeHandler, capture)
            with patch("reachreel.core.progress._HEARTBEAT_SECONDS", 0.25), progress("start") as report:
                sleep(0.06)
                report("current file")
                self.assertTrue(repeated.wait(timeout=2))
        self.assertLess(reports[1] - reports[0], 0.36)

    def test_boundary_review_keeps_the_active_progress_status(self) -> None:
        self.pipeline._scenes = [Scene(1, 0, 1), Scene(2, 1, 2)]

        def review_span(*args: object) -> None:
            sleep(0.10)

        with (
            self.assertLogs("reachreel") as logs,
            patch("reachreel.core.progress._HEARTBEAT_SECONDS", 0.02),
            patch.object(self.pipeline, "prepare_scenes"),
            patch.object(self.pipeline, "prepare_profile"),
            patch.object(self.pipeline, "load_video"),
            patch.object(self.pipeline, "write_manifest"),
            patch("reachreel.pipeline.orchestrator.save_scenes"),
            patch("reachreel.engines.vlm.analyze_scene", return_value={"summary": "A scene"}),
            patch("reachreel.engines.vlm._entity_boundary_span", side_effect=review_span),
        ):
            self.pipeline.stage_analyze()
        self.assertGreaterEqual(sum("Review scene boundaries" in line for line in logs.output), 2)

    def test_voiceover_keeps_reporting_the_active_segment(self) -> None:
        self.pipeline._segments = [NarrationSegment(id=3, scene_ids=[1], text="Read this line.")]

        def synthesize(_engine, _segment, destination: Path, **_kwargs) -> float:
            sleep(0.10)
            destination.touch()
            return 1.0

        with (
            self.assertLogs("reachreel") as logs,
            patch("reachreel.core.progress._HEARTBEAT_SECONDS", 0.02),
            patch.object(self.pipeline, "load_script"),
            patch.object(self.pipeline, "load_scenes_data"),
            patch.object(self.pipeline, "make_timeline"),
            patch.object(self.pipeline, "write_manifest"),
            patch.object(self.pipeline, "write_review"),
            patch("reachreel.engines.tts.make_engine", return_value=object()),
            patch("reachreel.engines.tts._synthesize_with_retries", side_effect=synthesize),
        ):
            self.pipeline.stage_tts()
        self.assertGreaterEqual(sum("generating segment 3" in line for line in logs.output), 2)

    def test_render_reports_status_before_capturing_inputs(self) -> None:
        with self.assertLogs("reachreel") as logs:
            def capture(stage: str) -> dict[str, str]:
                self.assertEqual(stage, "render")
                self.assertIn(f"Prepare render · {self.source}", "\n".join(logs.output))
                return {}

            with (
                patch.object(self.pipeline.stage_inputs, "capture", side_effect=capture),
                patch.object(self.pipeline, "render_final"),
                patch.object(self.pipeline, "write_manifest"),
                patch.object(self.pipeline, "write_review"),
            ):
                self.pipeline.run(only="render")
