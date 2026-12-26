"""Regressions for Studio run correlation and cancellation during process startup."""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from reachreel.server.runner import JobRunner


class RunnerGovernanceTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workdir = Path(tmp.name)
        self.runner = JobRunner()
        self.addCleanup(self._shutdown)

    def _child(self) -> Mock:
        proc = Mock(pid=99999999)
        read_fd, write_fd = os.pipe()
        proc.stdin = os.fdopen(write_fd, "wb")
        proc.request = self.enterContext(os.fdopen(read_fd, "rb"))
        read_fd, write_fd = os.pipe()
        os.write(write_fd, b"worker log\n")
        os.close(write_fd)
        proc.stdout = os.fdopen(read_fd, "rb")
        proc.poll.return_value = None
        proc.wait.return_value = 0
        return proc

    def _shutdown(self) -> None:
        self.runner.stop()
        self.runner._worker.join(timeout=3)
        self.assertFalse(self.runner._worker.is_alive())

    def _completed(self, job_id: str = "demo") -> list[dict]:
        deadline = time.monotonic() + 3
        while self.runner.job_state(job_id) != "idle" and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(self.runner.job_state(job_id), "idle")
        return [event for event in self.runner.read_events(self.workdir) if event["job"] == job_id]

    def test_busy_event_file_does_not_block_cancellation_or_shutdown(self) -> None:
        for action in ("cancel", "stop"):
            with self.subTest(action=action):
                self._check_busy_event_file(action)

    def _check_busy_event_file(self, action: str) -> None:
        locked, terminated, released = (threading.Event() for _ in range(3))
        proc = self._child()
        held = self.enterContext((self.workdir / "events.jsonl").open("ab"))
        flock = fcntl.flock
        blocked, drained = threading.Event(), threading.Event()

        def observe_lock(fd, flags):
            if fd != held.fileno() and blocked.is_set():
                locked.set()
            flock(fd, flags)

        def output(*args):
            flock(held, fcntl.LOCK_EX)
            blocked.set()
            for _ in range(40):
                yield "log", {"msg": "busy"}
            drained.set()
            released.wait(3)

        with (
            patch("fcntl.flock", side_effect=observe_lock),
            patch("reachreel.server.runner.subprocess.Popen", return_value=proc),
            patch("reachreel.server.runner.worker_output", side_effect=output),
            patch.object(self.runner, "_terminate_proc", side_effect=lambda *args: terminated.set()),
        ):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            self.assertTrue(locked.wait(3))
            request = threading.Thread(
                target=self.runner.stop if action == "stop" else lambda: self.runner.cancel("demo"),
            )
            request.start()
            try:
                self.assertTrue(terminated.wait(1))
                self.assertTrue(drained.wait(1))
            finally:
                flock(held, fcntl.LOCK_UN)
                released.set()
                request.join(3)
            self.assertEqual(self._completed()[-1]["status"], "canceled")

    def test_all_worker_requests_and_events_share_the_submitting_run_id(self) -> None:
        workers = [self._child(), self._child()]
        run_id = "a" * 32
        with patch("reachreel.server.runner.subprocess.Popen", side_effect=workers):
            response = self.runner.enqueue("demo", self.workdir, ["mix", "render"], run_id=run_id)
            self.assertEqual(set(response), {"queued", "job_id", "stages", "state"})
            events = self._completed()
        self.assertEqual({event["run_id"] for event in events}, {run_id})
        self.assertEqual(events[-1]["status"], "done")
        for worker in workers:
            request = json.load(worker.request)
            self.assertEqual(request["host_context"]["run_id"], run_id)
            self.assertNotIn("run_id", request["inputs"])
            self.assertTrue(worker.stdout.closed)

    def test_cancel_during_spawn_stops_child_before_input_and_allows_rerun(self) -> None:
        entered, release = threading.Event(), threading.Event()
        first, second = self._child(), self._child()

        def spawn(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                release.wait(timeout=3)
                return first
            return second

        with (
            patch("reachreel.server.runner.subprocess.Popen", side_effect=spawn) as popen,
            patch.object(self.runner, "_terminate_proc") as terminate,
        ):
            self.assertFalse(self.runner.cancel("demo"))
            self.assertNotIn("demo", self.runner._canceled_jobs)
            self.runner.enqueue("demo", self.workdir, ["mix", "render"])
            try:
                self.assertTrue(entered.wait(timeout=3))
                self.assertTrue(self.runner.cancel("demo"))
                self.assertTrue(self.runner.cancel("demo"))
            finally:
                release.set()
            events = self._completed()
            terminate.assert_called_once_with(first)
            self.assertTrue(first.stdin.closed)
            self.assertEqual(first.request.read(), b"")
            self.assertTrue(first.stdout.closed)
            first.wait.assert_called()
            self.assertEqual([e["type"] for e in events], [
                "job_queued", "job_start", "stage_start", "stage_end", "job_end",
            ])
            self.assertEqual(events[-1]["status"], "canceled")
            self.assertFalse(events[-2]["ok"])
            self.assertFalse(self.runner.cancel("demo"))
            self.runner.enqueue("demo", self.workdir, ["qa"])
            all_events = self._completed()
            self.assertEqual(popen.call_count, 2)
            self.assertTrue(popen.call_args.kwargs["start_new_session"])
            self.assertEqual(all_events[len(events)]["type"], "job_queued")
            self.assertEqual(all_events[-1]["status"], "done")
            self.assertNotEqual(events[-1]["run_id"], all_events[-1]["run_id"])

    def test_cancel_before_spawn_and_while_queued_skips_both_children(self) -> None:
        entered, release = threading.Event(), threading.Event()
        build_request = self.runner._build_stage_request

        def pause(*args):
            entered.set()
            release.wait(timeout=3)
            return build_request(*args)

        with (
            patch.object(self.runner, "_build_stage_request", side_effect=pause),
            patch("reachreel.server.runner.subprocess.Popen") as popen,
        ):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            try:
                self.assertTrue(entered.wait(timeout=3))
                self.runner.enqueue("queued", self.workdir, ["qa"])
                self.assertTrue(self.runner.cancel("queued"))
                self.assertTrue(self.runner.cancel("demo"))
            finally:
                release.set()
            self.assertEqual(self._completed()[-1]["status"], "canceled")
            queued = self._completed("queued")
            self.assertEqual([e["type"] for e in queued], ["job_queued", "job_end"])
            self.assertEqual(queued[-1]["status"], "canceled")
            popen.assert_not_called()

    def test_stop_during_spawn_cancels_queue_and_rejects_further_runs(self) -> None:
        entered, release = threading.Event(), threading.Event()
        proc = self._child()

        def spawn(*args, **kwargs):
            entered.set()
            release.wait(timeout=3)
            return proc

        with (
            patch("reachreel.server.runner.subprocess.Popen", side_effect=spawn) as popen,
            patch.object(self.runner, "_terminate_proc") as terminate,
        ):
            self.runner.enqueue("demo", self.workdir, ["render"])
            try:
                self.assertTrue(entered.wait(timeout=3))
                self.runner.enqueue("queued", self.workdir, ["qa"])
                stop = threading.Thread(target=self.runner.stop)
                stop.start()
                stop.join(timeout=0.1)
                self.assertTrue(stop.is_alive())
            finally:
                release.set()
                stop.join(timeout=3)
            self.assertFalse(self.runner._worker.is_alive())
            self.assertEqual(self._completed()[-1]["status"], "canceled")
            self.assertEqual(self._completed("queued")[-1]["status"], "canceled")
            terminate.assert_called_once_with(proc)
            popen.assert_called_once()
            self.assertTrue(proc.stdin.closed)
            self.assertEqual(proc.request.read(), b"")
            with self.assertRaises(RuntimeError):
                self.runner.enqueue("demo", self.workdir, ["qa"])

    def test_analysis_stages_share_one_worker(self) -> None:
        for stages in (["probe"], ["profile"], ["probe", "profile", "vlm", "script"]):
            with self.subTest(stages=stages), patch.object(self.runner, "_run_stage", return_value=(0, [], {})) as run:
                expected = ["vlm"] + (["script"] if "script" in stages else [])
                queued = self.runner.enqueue("demo", self.workdir, stages)
                self._completed()
                self.assertEqual(queued["stages"], expected)
                self.assertEqual([call.args[1] for call in run.call_args_list], expected)

    def test_changed_workdir_cannot_redirect_worker_or_event_log(self) -> None:
        job, outside = self.workdir / "job", self.workdir / "outside"
        job.mkdir()
        outside.mkdir()
        build = self.runner._build_stage_request

        def swap(*args):
            job.rename(self.workdir / "old")
            job.symlink_to(outside, target_is_directory=True)
            return build(*args)

        with (
            patch.object(self.runner, "_build_stage_request", side_effect=swap),
            patch("reachreel.server.runner.subprocess.Popen") as popen,
        ):
            self.runner.enqueue("demo", job, ["qa"])
            self._completed()
            popen.assert_not_called()
            self.assertFalse((outside / "events.jsonl").exists())

    def test_event_file_symlink_is_neither_read_nor_written(self) -> None:
        target = self.workdir / "another-file"
        original = '{"seq":2}\n'
        target.write_text(original, encoding="utf-8")
        (self.workdir / "events.jsonl").symlink_to(target)
        with patch("reachreel.server.runner.subprocess.Popen", return_value=self._child()):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            self.assertEqual(self._completed(), [])
        self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_cancel_is_idempotent_and_waits_for_group_cleanup_before_rerun(self) -> None:
        waiting, exited, terminating, release = (threading.Event() for _ in range(4))
        proc = self._child()

        def wait():
            waiting.set()
            exited.wait(timeout=3)
            return 0

        def terminate_group(*args):
            terminating.set()
            exited.set()
            release.wait(timeout=3)

        proc.wait.side_effect = wait
        with (
            patch("reachreel.server.runner.subprocess.Popen", return_value=proc),
            patch.object(self.runner, "_terminate_proc", side_effect=terminate_group) as terminate,
        ):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            self.assertTrue(waiting.wait(timeout=3))
            cancel = threading.Thread(target=self.runner.cancel, args=("demo",))
            cancel.start()
            try:
                self.assertTrue(terminating.wait(timeout=3))
                self.assertTrue(self.runner.cancel("demo"))
                with self.assertRaises(RuntimeError):
                    self.runner.enqueue("demo", self.workdir, ["qa"])
                stop = threading.Thread(target=self.runner.stop)
                stop.start()
                stop.join(timeout=0.1)
                self.assertTrue(stop.is_alive())
            finally:
                release.set()
                cancel.join(timeout=3)
                stop.join(timeout=3)
            self.assertFalse(self.runner._worker.is_alive())
            events = self._completed()
            terminate.assert_called_once_with(proc)
            self.assertEqual(events[-1]["status"], "canceled")
            self.assertEqual(sum(e["type"] == "job_end" for e in events), 1)
            self.assertEqual(sum(e["type"] == "stage_end" for e in events), 1)
