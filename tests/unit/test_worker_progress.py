"""Typed progress, publication ordering and the optional worker event pipe."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from reachreel.capabilities.worker import run_request
from reachreel.capabilities.worker_events import EVENT_FD_ENV, EVENT_PROTOCOL, MAX_FRAME_BYTES
from reachreel.core.config import Settings
from reachreel.core.progress import (
    checkpoint_progress,
    count_progress,
    emit_progress,
    use_progress_sink,
)
from reachreel.media.render import _encode
from reachreel.pipeline.orchestrator import Pipeline


class TypedProgressTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.video = self.root / "source.mp4"
        self.video.touch()
        self.pipeline = Pipeline(self.video, Settings(cache_enabled=False), workdir=self.root / "job")
        self.events: list[tuple[int, int | None]] = []
        self.enterContext(use_progress_sink(lambda done, total: self.events.append((done, total))))

    def test_nested_scope_and_quiet_counts(self) -> None:
        with self.assertNoLogs("reachreel.progress", level="WARNING"):
            count_progress("Scenes", 2, 5)
            with use_progress_sink(None):
                count_progress("Silent", 3, 5)
            emit_progress(4)
            for bad, total in ((-1, 2), (2, 1), (True, 2), (1, True), (1.5, 2), (0, 0)):
                emit_progress(bad, total)
        self.assertEqual(self.events, [(2, 5), (4, None)])

    def test_quiet_render_polls_from_the_watcher_thread(self) -> None:
        ready = Event()

        def encode(cmd, **kwargs):
            path = cmd[cmd.index("-progress") + 1].removeprefix("file:")
            Path(path).write_text("out_time_us=1250000\n", encoding="utf-8")
            self.assertTrue(ready.wait(2))

        def receive(done, total):
            self.events.append((done, total))
            if done == 25:
                ready.set()

        with (
            self.assertNoLogs("reachreel", level="WARNING"),
            use_progress_sink(receive),
            patch("reachreel.media.render.run", side_effect=encode),
            patch("reachreel.core.progress._POLL_SECONDS", 0.01),
        ):
            _encode(["ffmpeg"], self.root / "encoding.txt", duration=5)
        self.assertEqual(self.events, [(0, 100), (25, 100)])

    def test_unknown_total_does_not_acquire_a_synthetic_total_at_publication(self) -> None:
        with checkpoint_progress():
            emit_progress(11)
        self.assertEqual(self.events, [(11, None)])

    def test_sink_failure_cannot_abort_work(self) -> None:
        def offline(done, total):
            raise BrokenPipeError

        with use_progress_sink(offline), checkpoint_progress():
            emit_progress(2, 3)
            emit_progress(3, 3)

    def test_counts_complete_only_after_successful_checkpoint(self) -> None:
        published = False

        def analyze(**kwargs):
            count_progress("Cached scenes", 2, 3)
            count_progress("Scenes", 3, 3)

        def save(**kwargs):
            self.assertEqual(self.events[-1], (2, 3))
            if not published:
                raise OSError("publication failed")

        with (
            patch.object(self.pipeline, "prepare_scenes"),
            patch.object(self.pipeline, "prepare_profile"),
            patch.object(self.pipeline, "understand", side_effect=analyze),
            patch.object(self.pipeline, "write_manifest", side_effect=save),
        ):
            with self.assertRaises(OSError):
                self.pipeline.stage_analyze()
            self.assertEqual(self.events, [(2, 3)])
            published = True
            self.pipeline.stage_analyze()
        self.assertEqual(self.events, [(2, 3), (2, 3), (3, 3)])


class WorkerEventsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(logging.getLogger().setLevel, logging.getLogger().level)
        self.request = {
            "event_protocol": EVENT_PROTOCOL,
            "capability_id": "reel.job.status",
            "inputs": {"workdir": str(self.root)},
        }

    def run_with_pipe(self) -> tuple[int, list[dict]]:
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as stream, patch.dict(os.environ, {EVENT_FD_ENV: str(writer)}):
            os.set_inheritable(writer, True)
            code = run_request(self.request)
            with self.assertRaises(OSError):
                os.fstat(writer)
            lines = stream.readlines()
        self.assertTrue(all(len(line) <= MAX_FRAME_BYTES and line.endswith(b"\n") for line in lines))
        return code, [json.loads(line) for line in lines]

    def test_result_contains_only_registered_code(self) -> None:
        self.request["inputs"]["workdir"] = str(self.root / "missing")
        code, frames = self.run_with_pipe()
        self.assertEqual(code, 2)
        self.assertEqual(frames, [{"v": 1, "kind": "result", "exit_code": 2, "error_code": "REEL_WORKDIR_NOT_FOUND"}])

    def test_qa_publishes_before_reporting_a_business_failure(self) -> None:
        self.request["capability_id"] = "reel.stage.check_video"
        code, frames = self.run_with_pipe()
        self.assertTrue((self.root / "qa.json").is_file())
        self.assertEqual(code, 1)
        self.assertEqual(frames, [
            {"v": 1, "kind": "progress", "done": 1, "total": 1},
            {"v": 1, "kind": "result", "exit_code": 1},
        ])

    def test_coalescing_and_descriptor_ownership(self) -> None:
        reader, writer = os.pipe()

        def burst(*args, **kwargs):
            self.assertFalse(os.get_inheritable(writer))
            self.assertNotIn(EVENT_FD_ENV, os.environ)
            for index in range(1000):
                count_progress("private text", index, 1000)
            return {"ok": True}

        with (
            os.fdopen(reader, "rb") as stream,
            patch.dict(os.environ, {EVENT_FD_ENV: str(writer)}),
            patch("reachreel.capabilities.worker_events.Timer"),
            patch("reachreel.capabilities.runtime.ReachReelRuntime.call", side_effect=burst),
        ):
            os.set_inheritable(writer, True)
            self.assertEqual(run_request(self.request), 0)
            with self.assertRaises(OSError):
                os.fstat(writer)
            frames = [json.loads(line) for line in stream]
        self.assertEqual(frames, [
            {"v": 1, "kind": "progress", "done": 0, "total": 1000},
            {"v": 1, "kind": "result", "exit_code": 0},
        ])

    def test_delayed_frame_carries_latest_count_and_omits_unknown_total(self) -> None:
        def burst(*args, **kwargs):
            emit_progress(0)
            emit_progress(1)
            emit_progress(2)
            timer.assert_called_once()
            delay, flush = timer.call_args.args
            self.assertEqual(delay, 0.25)
            flush()
            return {"ok": True}

        with (
            patch("reachreel.capabilities.worker_events.monotonic", return_value=42),
            patch("reachreel.capabilities.worker_events.Timer") as timer,
            patch("reachreel.capabilities.runtime.ReachReelRuntime.call", side_effect=burst),
        ):
            code, frames = self.run_with_pipe()
        self.assertEqual(code, 0)
        self.assertEqual(frames, [
            {"v": 1, "kind": "progress", "done": 0},
            {"v": 1, "kind": "progress", "done": 2},
            {"v": 1, "kind": "result", "exit_code": 0},
        ])

    def test_closed_or_full_pipe_does_not_change_the_result(self) -> None:
        for closed in (True, False):
            reader, writer = os.pipe()
            if closed:
                os.close(reader)
            else:
                self.addCleanup(os.close, reader)
                os.set_blocking(writer, False)
                with self.assertRaises(BlockingIOError):
                    while True:
                        os.write(writer, b"x" * 4096)
            with patch.dict(os.environ, {EVENT_FD_ENV: str(writer)}):
                self.assertEqual(run_request(self.request), 0)
            with self.assertRaises(OSError):
                os.fstat(writer)

    def test_legacy_and_invalid_protocol_do_not_write_to_untrusted_descriptors(self) -> None:
        for version in (None, True, 2):
            self.request["event_protocol"] = version
            self.assertEqual(self.run_with_pipe(), (0, []))
        self.request["event_protocol"] = EVENT_PROTOCOL
        with tempfile.TemporaryFile() as file:
            for version in (None, True, 2, 1):
                with patch.dict(os.environ, {EVENT_FD_ENV: str(file.fileno())}):
                    self.assertEqual(run_request({**self.request, "event_protocol": version}), 0)
                self.assertEqual(file.tell(), 0)
        for invalid in ("1", "2", "-1", "9999999999999999999", "bad"):
            with patch.dict(os.environ, {EVENT_FD_ENV: invalid}):
                self.assertEqual(run_request(self.request), 0)
