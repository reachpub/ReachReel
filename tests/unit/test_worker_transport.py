"""Exercise both Studio pipes and process exit with actual subprocesses."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.server.runner import JobRunner
from reachreel.server.worker_stream import MAX_LOG_BYTES, _Lines

_SETUP = """
import json, os, sys, threading
request = json.load(sys.stdin)
assert request["event_protocol"] == 1
fd = int(os.environ["REACHREEL_EVENT_FD"])
def send(**kw):
    os.write(fd, (json.dumps(dict(v=1, **kw)) + "\\n").encode())
"""


class WorkerTransportTests(unittest.TestCase):
    def setUp(self):
        self.workdir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runner = JobRunner()
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.runner.stop()
        self.runner._worker.join(timeout=7)
        self.assertFalse(self.runner._worker.is_alive())

    def wait(self):
        deadline = time.monotonic() + 12
        while self.runner.job_state("demo") != "idle":
            self.assertLess(time.monotonic(), deadline, "Worker did not finish")
            time.sleep(0.01)
        return self.runner.read_events(self.workdir)

    def launch(self, script):
        with patch.object(self.runner, "_build_stage_command", return_value=[sys.executable, "-c", script]):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            return self.wait()

    def test_saturated_pipes_long_lines_slow_client_and_replay(self):
        script = _SETUP + r"""
def logs():
    os.write(1, b"x" * 524288 + b"\n")
    os.write(2, b"\xff\n" + b"line\n" * 500)
    os.write(1, b"partial")
thread = threading.Thread(target=logs)
thread.start()
os.write(fd, b"z" * 524288 + b'{"v":1,"kind":"progress","done":4}\n')
send(kind="progress", done=5, run_id="spoof", stage="render", seq=10000, secret="private")
send(kind="result", exit_code=1, error_code="REEL_STAGE_FAILED", trace_id="b"*32)
os.write(fd, b'{"v":1,"kind":"progress","done":6}')
thread.join()
sys.exit(1)
"""
        (self.workdir / "events.jsonl").write_text('{"seq":1,"type":"log"}\n', encoding="utf-8")
        stream = self.runner.subscribe("demo", self.workdir)
        self.addCleanup(stream.close)
        cursor = next(stream)["seq"]
        events = self.launch(script)
        self.assertIsNone(next(stream, None))
        replay = self.runner.subscribe("demo", self.workdir, since=cursor)
        self.addCleanup(replay.close)
        self.assertEqual([next(replay) for _ in events[1:]], events[1:])
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        progress, = [e for e in events if e["type"] == "progress"]
        self.assertEqual(progress["run_id"], events[-1]["run_id"])
        self.assertEqual((progress["stage"], progress["done"]), ("qa", 5))
        self.assertFalse({"secret", "total"} & progress.keys())
        logs = [e["msg"] for e in events[1:] if e["type"] == "log"]
        self.assertEqual(logs, ["x" * MAX_LOG_BYTES, "\ufffd", *(["line"] * 500), "partial"])
        self.assertEqual(events[-2]["error_code"], "REEL_STAGE_FAILED")
        self.assertEqual(events[-2]["trace_id"], "b" * 32)
        self.assertEqual(events[-1]["status"], "failed")

    def test_bad_frames_and_conflicting_result_do_not_override_exit(self):
        events = self.launch(_SETUP + r"""
os.write(fd, b"invalid\n[]\n")
os.write(fd, b'{"v":true,"kind":"progress","done":3}\n{"v":2,"kind":"progress","done":4}\n')
for done in (-1, True, "1", [], 1.2):
    send(kind="progress", done=done)
for total in (0, True, 1, None):
    send(kind="progress", done=2, total=total)
send(kind="job_end", status="done")
send(kind="result", error_code=[], exit_code=1)
send(kind="result", error_code="UNREGISTERED", exit_code=1)
send(kind="result", trace_id="a"*32, exit_code=0)
sys.exit(1)
""")
        self.assertEqual([e["type"] for e in events], [
            "job_queued", "job_start", "stage_start", "stage_end", "job_end",
        ])
        self.assertFalse({"error_code", "trace_id"} & events[-2].keys())
        self.assertEqual(events[-1]["status"], "failed")

    def test_frame_limit_includes_delimiter_and_buffers_are_bounded(self):
        frame = json.dumps({"v": 1, "kind": "progress", "done": 4}).encode()
        lines = _Lines(control=True)
        for _ in range(100):
            self.assertEqual(list(lines.feed(b"x" * 65536)), [])
            self.assertLessEqual(len(lines.buffer), 4095)
        self.assertEqual(list(lines.feed(b"\n" + frame.ljust(4096) + b"\n")), [])
        self.assertEqual(list(lines.feed(frame.ljust(4095) + b"\n")), [("progress", {"done": 4})])

    def test_worker_can_log_before_reading_a_large_request(self):
        script = """
import json, os, sys
os.write(2, b"l" * 524288)
assert len(json.load(sys.stdin)["padding"]) == 524288
"""
        with patch.object(self.runner, "_build_stage_request", return_value={"padding": "r" * 524288}):
            events = self.launch(script)
        self.assertEqual(len(events[-3]["msg"]), MAX_LOG_BYTES)
        self.assertEqual(events[-1]["status"], "done")

    def test_crashed_worker_does_not_leave_an_inherited_writer(self):
        script = _SETUP + """
import subprocess
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
print(os.getpid(), flush=True)
os._exit(3)
"""
        events = self.launch(script)
        self.assertEqual(events[-1]["exit_code"], 3)
        self.assertFalse(self.runner._pgroup_alive(int(events[-3]["msg"])))

    def test_unavailable_event_pipe_falls_back_to_logs(self):
        pipe = os.pipe
        attempted = False

        def unavailable():
            nonlocal attempted
            if not attempted:
                attempted = True
                raise OSError("No event pipe")
            return pipe()

        with patch("reachreel.server.runner.os.pipe", side_effect=unavailable):
            events = self.launch("""
import json, os, sys
assert "event_protocol" not in json.load(sys.stdin)
assert "REACHREEL_EVENT_FD" not in os.environ
print("legacy")
""")
        self.assertEqual(events[-3]["msg"], "legacy")
        self.assertEqual(events[-1]["status"], "done")

    def test_old_worker_json_stdout_is_only_a_log(self):
        events = self.launch('print(\'{"v":1,"kind":"progress","done":99}\')')
        self.assertEqual(events[-3]["type"], "log")
        self.assertFalse(any(e["type"] == "progress" for e in events))
        self.assertEqual(events[-1]["status"], "done")

    def test_real_qa_completion_count_is_not_success(self):
        self.runner.enqueue("demo", self.workdir, ["qa"])
        events = self.wait()
        count, = [e for e in events if e["type"] == "progress"]
        self.assertEqual((count["done"], count["total"]), (1, 1))
        self.assertEqual(events[-1]["status"], "failed")
        self.assertEqual(events[-1]["exit_code"], 1)

    def test_stop_waits_for_concurrent_cancellation_of_a_term_resistant_worker(self):
        script = _SETUP + """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("ready", flush=True)
time.sleep(30)
"""
        terminate = self.runner._terminate_proc
        with (
            patch.object(self.runner, "_build_stage_command", return_value=[sys.executable, "-c", script]),
            patch.object(self.runner, "_terminate_proc", side_effect=lambda p: terminate(p, grace_seconds=0.3)),
        ):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            deadline = time.monotonic() + 5
            while not any(e.get("msg") == "ready" for e in self.runner.read_events(self.workdir)):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)
            proc = self.runner._active_proc
            cancel = threading.Thread(target=self.runner.cancel, args=("demo",))
            cancel.start()
            while self.runner._termination_done.is_set():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)
            self.runner.stop()
            self.assertFalse(self.runner._worker.is_alive())
            self.assertFalse(self.runner._pgroup_alive(proc.pid))
            self.assertTrue(proc.stdout.closed)
            cancel.join(timeout=2)
            self.assertFalse(cancel.is_alive())
        events = self.runner.read_events(self.workdir)
        self.assertEqual([e["status"] for e in events if e["type"] == "job_end"], ["canceled"])

    def test_cancel_during_burst_then_rerun(self):
        script = _SETUP + r"""
send(kind="progress", done=2, total=3)
while True:
    os.write(fd, b"z" * 65536)
    os.write(1, b"x" * 65536 + b"\n")
"""
        with patch.object(self.runner, "_build_stage_command", return_value=[sys.executable, "-c", script]):
            self.runner.enqueue("demo", self.workdir, ["qa"])
            deadline = time.monotonic() + 5
            while not any(e["type"] == "progress" for e in self.runner.read_events(self.workdir)):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)
            proc = self.runner._active_proc
            self.assertTrue(self.runner.cancel("demo"))
            events = self.wait()
        self.assertIsNotNone(proc.poll())
        self.assertTrue(proc.stdout.closed)
        self.assertFalse(self.runner._pgroup_alive(proc.pid))
        self.assertEqual(events[-1]["status"], "canceled")
        events = self.launch("print('new run')")
        self.assertEqual([e["status"] for e in events if e["type"] == "job_end"], ["canceled", "done"])
