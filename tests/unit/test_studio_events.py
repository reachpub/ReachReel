"""Durable Studio event sequencing, replay and subscriber backpressure."""
from __future__ import annotations

import fcntl
import json
import multiprocessing
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.server.events import (
    EventJournal,
    EventReader,
    Subscription,
    stream_id,
    task_snapshot,
)
from reachreel.server.runner import JobRunner, _QueuedRun


def _append_events(workdir: Path, count: int) -> None:
    journal = EventJournal()
    for _ in range(count):
        journal.append(workdir, {"type": "log"})


class EventJournalTests(unittest.TestCase):
    def setUp(self):
        self.workdir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.workdir / "events.jsonl"
        self.runner = JobRunner()
        self.addCleanup(self.runner.stop)

    def test_task_snapshot_bounds_log_reads_and_excludes_raw_errors(self):
        journal = EventJournal()
        journal.append(self.workdir, {"type": "log", "msg": "x" * 70000})
        journal.append(self.workdir, {"type": "stage_start", "run_id": "a", "stage": "script", "scope": "review"})
        self.assertEqual(task_snapshot(self.workdir)["outcome"], "interrupted")
        journal.append(self.workdir, {"type": "job_end", "status": "failed", "run_id": "a", "error": "private"})
        with self.file.open("ab") as stream:
            stream.write(b'{"type":')
        task = task_snapshot(self.workdir)
        self.assertEqual(task["stage"], "script")
        self.assertEqual(task["outcome"], "failed")
        self.assertNotIn("private", str(task))
        self.assertNotIn("msg", task)

    def test_queued_cancellation_is_bound_to_run_and_skips_canceled_positions(self):
        started = threading.Event()
        release = threading.Event()

        def block(*args):
            started.set()
            release.wait(5)
            return 0, [], {}

        with patch.object(self.runner, "_run_stage", side_effect=block):
            try:
                for name in ("a", "b", "c"):
                    path = self.workdir / name
                    path.mkdir()
                    self.runner.enqueue(name, path, ["vlm"], run_id="current")
                    self.assertTrue(started.wait(2))
                self.assertEqual(self.runner.queue_info("c"), {"position": 2})
                self.assertFalse(self.runner.cancel("b", expected_run="old"))
                self.assertTrue(self.runner.cancel("b", expected_run="current"))
                self.assertTrue(self.runner.queue_info("b")["canceling"])
                self.assertEqual(self.runner.queue_info("c"), {"position": 1})
            finally:
                self.runner.cancel("c")
                release.set()
                self.runner.stop()
        self.assertEqual(task_snapshot(self.workdir / "b")["scope"], "analysis")

    def test_new_journal_is_owner_read_write_only(self):
        old_umask = os.umask(0o022)
        try:
            EventJournal().append(self.workdir, {"type": "job_start"})
        finally:
            os.umask(old_umask)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)

    def test_same_prefix_truncate_and_regrow_resyncs_live_and_reconnecting_readers(self):
        journal = EventJournal()
        journal.append(self.workdir, {"type": "job_start"})
        first = self.file.read_bytes()
        journal.append(self.workdir, {"type": "log", "msg": "short"})
        live = EventReader(0)
        self.assertEqual(len(list(live.poll(self.workdir))), 2)
        reconnect = EventReader(2, stream_id(self.workdir))
        original_size = self.file.stat().st_size
        self.file.write_bytes(first)
        EventJournal().append(self.workdir, {"type": "job_end", "status": "canceled", "exit_code": 0})
        self.assertGreater(self.file.stat().st_size, original_size)
        for reader in (live, reconnect):
            with self.subTest(reader=reader):
                self.assertEqual(list(reader.poll(self.workdir)), [{"type": "resync"}])
        self.assertEqual(list(EventReader(0).poll(self.workdir))[-1]["type"], "job_end")

    def test_reconnect_anchor_accepts_normal_growth_and_rejects_same_size_rewrite(self):
        journal = EventJournal()
        journal.append(self.workdir, {"type": "job_start"})
        journal.append(self.workdir, {"type": "log", "msg": "early"})
        reader = EventReader(2, stream_id(self.workdir))
        appended = journal.append(self.workdir, {"type": "log", "msg": "later"})
        self.assertEqual(list(reader.poll(self.workdir)), [appended])
        self.assertEqual(list(reader.poll(self.workdir)), [])
        self.file.write_bytes(self.file.read_bytes().replace(b"later", b"other"))
        self.assertEqual(list(reader.poll(self.workdir)), [{"type": "resync"}])

    def test_standalone_writer_waits_for_a_slow_writer_without_losing_its_event(self):
        with self.file.open("ab") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            release = threading.Timer(0.15, fcntl.flock, (held, fcntl.LOCK_UN))
            release.start()
            try:
                event = EventJournal().append(self.workdir, {"type": "log"})
                self.assertEqual(event["seq"], 1)
            finally:
                release.join()

    def test_one_scan_per_run_and_resume_after_damaged_tail(self):
        self.file.write_bytes(b'{"seq":7}\nmalformed\n{"seq":5}\n{"seq":9')
        for n in range(2):
            item = _QueuedRun("demo", self.workdir, ["qa"])
            with self.runner._lock, patch.object(
                item.journal, "_recover", wraps=item.journal._recover,
            ) as recover:
                for i in range(300):
                    self.runner._emit_locked(item, "log", msg=str(i))
                self.runner._emit_locked(item, "job_end", status="done")
                self.assertEqual(recover.call_count, 1)
            rows = self.runner.read_events(self.workdir, since=7 + n * 301)
            self.assertEqual([r["seq"] for r in rows], list(range(8 + n * 301, 309 + n * 301)))

    def test_external_append_replacement_truncation_and_failure(self):
        journal = EventJournal()
        self.file.write_text('{"seq":10}', encoding="utf-8")
        self.assertEqual(journal.append(self.workdir, {})["seq"], 11)
        self.assertEqual([r["seq"] for r in self.runner.read_events(self.workdir)], [10, 11])
        _append_events(self.workdir, 2)
        self.assertEqual(journal.append(self.workdir, {})["seq"], 14)
        self.file.rename(self.workdir / "old")
        self.file.write_text('{"seq":70}\n', encoding="utf-8")
        self.assertEqual(journal.append(self.workdir, {})["seq"], 71)
        self.file.write_bytes(b"")
        self.assertEqual(journal.append(self.workdir, {})["seq"], 72)
        with patch("reachreel.server.events.os.write", side_effect=OSError("full disk")), self.assertRaises(OSError):
            journal.append(self.workdir, {"msg": "lost"})
        with patch.object(journal, "_recover", wraps=journal._recover) as recover:
            self.assertEqual(journal.append(self.workdir, {})["seq"], 73)
            recover.assert_called_once()

    def test_terminal_append_retry_recovers_short_and_ambiguous_writes(self):
        item = _QueuedRun("demo", self.workdir, ["qa"])
        write = os.write
        for mode in ("full", "partial", "committed"):
            attempts = []

            def unreliable(fd, row, *, mode=mode, attempts=attempts):
                attempts.append(row)
                if len(attempts) == 1:
                    if mode == "partial":
                        return write(fd, row[:10])
                    if mode == "committed":
                        write(fd, row)
                    raise OSError("disk error")
                return write(fd, row)

            with self.runner._lock, patch("reachreel.server.events.os.write", side_effect=unreliable):
                self.runner._emit_locked(item, "job_end", status=mode)
            rows = self.runner.read_events(self.workdir)
            self.assertEqual(sum(row.get("status") == mode for row in rows), 1)

    def test_permanent_terminal_failure_requests_resync_without_cursor(self):
        item = _QueuedRun("demo", self.workdir, ["qa"])
        item.journal.append(self.workdir, {"type": "stage_end"})
        stream = self.runner.subscribe("demo", self.workdir)
        self.addCleanup(stream.close)
        self.assertEqual(next(stream)["seq"], 1)
        with self.runner._lock, patch.object(item.journal, "append", side_effect=OSError("disk full")) as append:
            self.runner._emit_locked(item, "job_end", status="done")
        self.assertEqual(next(stream, None), {"type": "resync"})
        self.assertEqual(append.call_count, 2)
        self.assertEqual(len(self.runner.read_events(self.workdir)), 1)

    def test_live_replay_includes_interleaved_writers_and_detects_reset(self):
        item = _QueuedRun("demo", self.workdir, ["qa"])
        item.journal.append(self.workdir, {"type": "job_start"})
        stream = self.runner.subscribe("demo", self.workdir)
        self.addCleanup(stream.close)
        self.assertEqual(next(stream)["seq"], 1)
        EventJournal().append(self.workdir, {"type": "job_start", "run_id": "other"})
        with self.runner._lock:
            self.runner._emit_locked(item, "log")
        self.assertEqual(next(stream)["seq"], 2)
        self.assertEqual(next(stream)["seq"], 3)
        with patch.object(Subscription, "receive", return_value={"type": "heartbeat"}):
            EventJournal().append(self.workdir, {"type": "log"})
            self.assertEqual(next(stream)["seq"], 4)
            self.assertEqual(next(stream)["type"], "heartbeat")
            self.file.write_bytes(b"")
            EventJournal().append(self.workdir, {"type": "job_start"})
            self.assertEqual(next(stream)["type"], "resync")
            reconnect = self.runner.subscribe("demo", self.workdir, since=4)
            self.addCleanup(reconnect.close)
            self.assertEqual(next(reconnect)["type"], "resync")

    def test_reopen_after_concurrent_first_create(self):
        original = os.open

        def race(name, flags, **kwargs):
            if name == "events.jsonl" and flags & os.O_CREAT:
                self.file.write_bytes(b'{"seq":20}\n')
                raise FileNotFoundError(name)
            return original(name, flags, **kwargs)

        with patch("reachreel.server.events.os.open", side_effect=race):
            event = EventJournal().append(self.workdir, {"type": "log"})
        self.assertEqual(event["seq"], 21)

    def test_cross_process_writers_share_a_sequence(self):
        ctx = multiprocessing.get_context("spawn")
        processes = [ctx.Process(target=_append_events, args=(self.workdir, 50)) for _ in range(2)]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=12)
        for process in processes:
            self.assertEqual(process.exitcode, 0)
        rows = [json.loads(row) for row in self.file.read_text().splitlines()]
        self.assertEqual([r["seq"] for r in rows], list(range(1, 101)))

    def test_recent_events_keep_active_progress_without_superseded_counts(self):
        item = _QueuedRun("demo", self.workdir, ["qa"])
        with self.runner._lock:
            self.runner._emit_locked(item, "progress", stage="qa", done=2)
            for i in range(10):
                self.runner._emit_locked(item, "log", msg=str(i))
            tail = self.runner.recent_events(self.workdir, limit=3)
            self.assertEqual([r["seq"] for r in tail], [1, 10, 11])
            self.runner._emit_locked(item, "stage_end", stage="qa", ok=True)
            self.assertEqual([r["seq"] for r in self.runner.recent_events(self.workdir, limit=3)], [10, 11, 12])

    def test_foreign_tail_before_first_counter_keeps_active_stage(self):
        current = _QueuedRun("demo", self.workdir, ["qa"])
        foreign = _QueuedRun("demo", self.workdir, ["mix"])
        with self.runner._lock:
            self.runner._emit_locked(current, "stage_start", stage="qa")
            for i in range(100):
                self.runner._emit_locked(foreign, "log", msg=str(i))
            tail = self.runner.recent_events(self.workdir, run_id=current.run_id)
            self.assertEqual([tail[0]["type"], tail[0]["stage"], tail[-1]["seq"]], ["stage_start", "qa", 101])
            self.runner._emit_locked(current, "stage_end", stage="qa", ok=True)
            tail = self.runner.recent_events(self.workdir, run_id=current.run_id)
            self.assertEqual(tail[0]["type"], "log")

    def test_foreign_run_cannot_evict_current_progress(self):
        current = _QueuedRun("demo", self.workdir, ["qa"])
        foreign = _QueuedRun("demo", self.workdir, ["mix"])
        with self.runner._lock:
            self.runner._emit_locked(current, "progress", stage="qa", done=4)
            self.runner._emit_locked(foreign, "job_start")
            for i in range(100):
                self.runner._emit_locked(foreign, "progress", stage="mix", done=i)
        tail = self.runner.recent_events(self.workdir, run_id=current.run_id)
        self.assertEqual(len(tail), 80)
        self.assertEqual(tail[0]["run_id"], current.run_id)
        self.assertEqual(tail[0]["done"], 4)
        self.assertEqual(tail[-1]["seq"], 102)

    def test_overflow_evicts_progress_then_disconnects_for_terminal_replay(self):
        stream = Subscription(capacity=2)
        stream.offer({"type": "progress"})
        stream.offer({"type": "log"})
        stream.offer({"type": "stage_end"})
        self.assertEqual(stream.receive()["type"], "log")
        stream.offer({"type": "job_start"})
        stream.offer({"type": "progress"})
        self.assertEqual(stream.receive()["type"], "stage_end")
        stream.offer({"type": "log"})
        stream.offer({"type": "job_end"})
        self.assertIsNone(stream.receive())
