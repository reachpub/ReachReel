"""Single-worker subprocess job runner and JSONL event log for the studio server."""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..capabilities.worker_events import EVENT_FD_ENV, EVENT_PROTOCOL
from ..i18n import t
from ..pipeline.orchestrator import STAGE_ORDER
from ..pipeline.studio_tools_service import check_destinations, project_revision
from .events import Event, EventJournal, EventReader, Subscription, iter_events, task_snapshot
from .worker_stream import worker_output

STAGE_DOWNSTREAM: dict[str, tuple[str, ...]] = {
    "probe": ("profile", "vlm", "script", "tts", "subtitles", "mix", "render", "qa"),
    "profile": ("vlm", "script", "tts", "subtitles", "mix", "render", "qa"),
    "vlm": ("script", "tts", "subtitles", "mix", "render", "qa"),
    "script": (),  # Let user review script before running downstream unless explicitly requested.
    "tts": ("subtitles", "mix", "render", "qa"),
    "subtitles": ("render", "qa"),
    "mix": ("render", "qa"),
    "render": ("qa",),
    "qa": (),
}


STAGE_CAPABILITIES: dict[str, str] = {
    "cuts": "reel.internal.studio_cuts",
    "scene_evidence": "reel.job.evidence",
    "cut_evidence": "reel.internal.studio_cuts",
    "cut_apply": "reel.internal.studio_cuts",
    "post": "reel.delivery.prepare_post",
    "licenses": "reel.job.licenses",
    "voice_design": "reel.voice_profile.create",
    "model_download": "reel.internal.model_download",
    "catalog_scan": "reel.internal.catalog_scan",
    "catalog_prepare": "reel.internal.catalog_prepare",
    "vlm": "reel.stage.analyze",
    "script": "reel.stage.script",
    "tts": "reel.stage.voiceover",
    "subtitles": "reel.stage.subtitle",
    "translate": "reel.stage.translate_subtitles",
    "mix": "reel.stage.mix",
    "render": "reel.stage.render",
    "qa": "reel.stage.check_video",
}


def expand_stage_dependencies(
    requested: list[str],
    *,
    include_qa: bool = True,
) -> list[str]:
    """Expand requested stages with required downstream dependencies in canonical order."""
    expanded: set[str] = set()
    for stage in requested:
        if stage not in STAGE_ORDER:
            raise ValueError(f"Unknown stage: {stage}")
        expanded.add(stage)
        expanded.update(STAGE_DOWNSTREAM.get(stage, ()))
    if not include_qa:
        expanded.discard("qa")
    return [stage for stage in STAGE_ORDER if stage in expanded]


@dataclass
class _QueuedRun:
    job_id: str
    workdir: Path
    stages: list[str]
    asr_engine: str = "mlx-whisper"
    no_qa: bool = False
    qa_strict: bool = False
    config_path: Path | None = None
    catalog_inputs: dict[str, Any] = field(default_factory=dict)
    tool_inputs: dict[str, Any] = field(default_factory=dict)
    expected_revision: str = ""
    resume_revision: str = ""
    stage_options: list[dict[str, Any]] = field(default_factory=list)
    extra_args: list[str] = field(default_factory=list)
    run_id: str = field(default_factory=lambda: uuid4().hex)
    journal: EventJournal = field(default_factory=EventJournal, repr=False, compare=False)


class JobRunner:
    """Serialize stage reruns on one background worker using child CLI processes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: queue.Queue[_QueuedRun | None] = queue.Queue()
        self._pending_ids: list[str] = []
        self._run_ids: dict[str, str] = {}
        self._active_job_id: str | None = None
        self._active_stage: str | None = None
        self._stage_started = 0.0
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._canceled_jobs: set[str] = set()
        self._termination_done = threading.Event()
        self._termination_done.set()
        self._subscribers: dict[str, set[Subscription]] = {}
        self._stopped = False
        self._worker = threading.Thread(
            target=self._loop,
            name="reachreel-studio-worker",
            daemon=True,
        )
        self._worker.start()

    @staticmethod
    def _pgroup_alive(pgid: int) -> bool:
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _terminate_proc(self, proc: subprocess.Popen[bytes] | None, *, grace_seconds: float = 5.0) -> None:
        if proc is None:
            return
        pgid = proc.pid
        if proc.poll() is not None and not self._pgroup_alive(pgid):
            return
        with suppress(OSError, ProcessLookupError):
            os.killpg(pgid, signal.SIGTERM)
        with suppress(OSError):
            proc.terminate()
        deadline = time.monotonic() + max(0.0, grace_seconds)
        while time.monotonic() < deadline:
            if proc.poll() is not None and not self._pgroup_alive(pgid):
                return
            time.sleep(0.05)
        if proc.poll() is None or self._pgroup_alive(pgid):
            with suppress(OSError, ProcessLookupError):
                os.killpg(pgid, signal.SIGKILL)
            with suppress(OSError):
                proc.kill()
            with suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2.0)

    def stop(self) -> None:
        proc = None
        with self._lock:
            if not self._stopped:
                self._stopped = True
                for subscribers in self._subscribers.values():
                    for subscriber in subscribers:
                        subscriber.close()
                self._canceled_jobs.update(self._pending_ids)
                if self._active_job_id:
                    proc = self._cancel_locked(self._active_job_id)
                self._queue.put(None)
        if proc is not None:
            self._terminate_active(proc)
        # The worker joins any concurrent cancel owner before committing job_end.
        if threading.current_thread() is not self._worker:
            self._worker.join()

    @contextmanager
    def maintenance(self) -> Iterator[None]:
        """Serialize short host writes with enqueue and reject writes during production."""
        with self._lock:
            if self._active_job_id or self._pending_ids or self._stopped:
                raise ValueError(t("studio_create.sys_busy"))
            yield

    def status_summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "busy": self._active_job_id is not None,
                "active_job": self._active_job_id,
                "queue_length": len(self._pending_ids),
                "queued_jobs": list(self._pending_ids),
            }

    def job_state(self, job_id: str) -> str:
        return self.job_snapshot(job_id)[0]

    def job_snapshot(self, job_id: str) -> tuple[str, str | None]:
        state, run_id, _ = self.run_snapshot(job_id)
        return state, run_id

    def run_snapshot(self, job_id: str) -> tuple[str, str | None, str | None]:
        """Read the local stage even when the journal could not record its start."""
        with self._lock:
            run_id = self._run_ids.get(job_id)
            if self._active_job_id == job_id:
                return "running", run_id, self._active_stage
            return ("queued", run_id, None) if run_id else ("idle", None, None)

    def queue_info(self, job_id: str) -> dict[str, Any]:
        """Expose position and cancellation without leaking other project IDs."""
        with self._lock:
            info: dict[str, Any] = {}
            if self._active_job_id == job_id and self._active_stage and self._stage_started:
                info["elapsed"] = int(time.monotonic() - self._stage_started)
            if job_id in self._canceled_jobs:
                info["canceling"] = True
            elif job_id in self._pending_ids:
                position = self._pending_ids.index(job_id)
                info["position"] = 1 + sum(j not in self._canceled_jobs for j in self._pending_ids[:position])
            return info

    def enqueue(
        self,
        job_id: str,
        workdir: Path,
        stages: list[str],
        *,
        asr_engine: str = "mlx-whisper",
        no_qa: bool = False,
        qa_strict: bool = False,
        config_path: Path | None = None,
        run_id: str | None = None,
        catalog_inputs: dict[str, Any] | None = None,
        tool_inputs: dict[str, Any] | None = None,
        expected_revision: str = "",
        resume_run: str = "",
        resume_revision: str = "",
        stage_options: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Queue a stage run for ``job_id`` if not already active/queued."""
        if not stages:
            return {
                "queued": False,
                "job_id": job_id,
                "stages": [],
                "state": self.job_state(job_id),
            }
        if workdir.is_symlink():
            raise RuntimeError(t("error.studio_path_escape"))
        # The analyze capability probes the video and builds the profile and scenes together.
        if "probe" in stages or "profile" in stages:
            stages = ["vlm", *(s for s in stages if s not in {"probe", "profile", "vlm"})]
        if stage_options is not None and len(stage_options) != len(stages):
            raise ValueError(t("studio_create.tool_invalid"))
        item = _QueuedRun(
            job_id=job_id,
            workdir=workdir.resolve(),
            stages=list(stages),
            asr_engine=asr_engine,
            no_qa=no_qa,
            qa_strict=qa_strict,
            config_path=config_path,
            run_id=run_id or uuid4().hex,
            catalog_inputs=catalog_inputs or {},
            tool_inputs=tool_inputs or {},
            expected_revision=expected_revision,
            resume_revision=resume_revision,
            stage_options=stage_options or [],
        )
        with self._lock:
            if self._stopped:
                raise RuntimeError(t("error.studio_runner_stopped"))
            if self._active_job_id == job_id or job_id in self._pending_ids:
                raise RuntimeError(t("error.studio_job_busy", job_id=job_id))
            if resume_run and task_snapshot(item.workdir).get("run_id") != resume_run:
                raise RuntimeError(t("studio_create.task_changed"))
            self._pending_ids.append(job_id)
            self._run_ids[job_id] = item.run_id
            self._emit_locked(item, "job_queued", stages=item.stages)
            self._queue.put(item)
        return {
            "queued": True,
            "job_id": job_id,
            "stages": list(stages),
            "state": self.job_state(job_id),
        }

    def cancel(self, job_id: str, *, expected_run: str | None = None) -> bool:
        with self._lock:
            if expected_run is not None and expected_run != self._run_ids.get(job_id):
                return False
            if self._active_job_id != job_id and job_id not in self._pending_ids:
                return False
            proc = self._cancel_locked(job_id)
        if proc is not None:
            self._terminate_active(proc)
        return True

    def _cancel_locked(self, job_id: str) -> subprocess.Popen[bytes] | None:
        """Only the first cancellation of a registered child owns its termination."""
        if job_id in self._canceled_jobs:
            return None
        self._canceled_jobs.add(job_id)
        if job_id == self._active_job_id and self._active_proc is not None:
            self._termination_done.clear()
            return self._active_proc
        return None

    def _terminate_active(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            self._terminate_proc(proc)
        finally:
            self._termination_done.set()

    def read_events(self, workdir: Path, *, since: int = 0) -> list[Event]:
        return list(iter_events(workdir, since))

    def recent_events(self, workdir: Path, *, limit: int = 80, run_id: str | None = None) -> list[Event]:
        """Keep the active stage or its latest counter across long, interleaved log tails."""
        if limit <= 0:
            return []
        tail: deque[Event] = deque(maxlen=limit)
        progress = focus = None
        for event in iter_events(workdir):
            tail.append(event)
            if run_id and event.get("run_id") != run_id:
                continue
            kind = event.get("type")
            if kind in {"stage_start", "stage_end", "job_queued", "job_start", "job_end"}:
                progress = event if kind == "stage_start" else None
                focus = None
            elif kind == "progress":
                progress = event
            elif kind == "scene_focus":
                focus = event
        # Keep the newest count and focus even if either is older than the log tail.
        if limit > 2 and focus and progress:
            protected = {focus["seq"], progress["seq"]}
            combined = [event for event in tail if event["seq"] not in protected]
            return sorted([*combined[-(limit - 2):], focus, progress], key=lambda event: event["seq"])
        snapshot = progress or focus
        if snapshot and limit > 1 and snapshot["seq"] < tail[0]["seq"]:
            tail[0] = snapshot
        return list(tail)

    def subscribe(self, job_id: str, workdir: Path, *, since: int = 0, generation: str = "") -> Iterator[Event]:
        """Subscribe before replay so events published during catch-up are never missed."""
        subscriber = Subscription()
        with self._lock:
            self._subscribers.setdefault(job_id, set()).add(subscriber)
        try:
            reader = EventReader(since, generation)
            notification = None
            while True:
                # The queue is a wakeup. Disk also contains other Studio processes' events.
                for event in reader.poll(workdir):
                    yield event
                    if event.get("type") == "resync":
                        return
                if self._stopped:
                    break
                if notification and notification["type"] == "heartbeat":
                    yield notification
                notification = subscriber.receive()
                if notification is None:
                    break
                if notification["type"] == "resync":
                    yield notification
                    break
        finally:
            with self._lock:
                subscribers = self._subscribers[job_id]
                subscribers.discard(subscriber)
                if not subscribers:
                    del self._subscribers[job_id]

    def _emit_locked(self, item: _QueuedRun, kind: str, **details: Any) -> None:
        """Assign a sequence and publish under the same lock as the state change."""
        if kind in {"job_queued", "job_start", "stage_start", "progress", "stage_end", "job_end"}:
            # Persist only the stopping point, never tool inputs or commands.
            scope = "manual"
            if not (item.expected_revision or item.tool_inputs or item.stage_options or item.catalog_inputs
                    or item.no_qa or item.qa_strict):
                if item.stages == ["vlm"]:
                    scope = "analysis"
                elif item.stages and item.stages[-1] in {"script", "qa"}:
                    scope = "review" if item.stages[-1] == "script" else "production"
            details.update(scope=scope, asr=item.asr_engine)
        subscribers = self._subscribers.get(item.job_id, ())
        try:
            event = item.journal.publish(item.workdir, {
                "type": kind, "job": item.job_id, "run_id": item.run_id, **details,
            })
        except OSError:
            # Do not invent a replayable ID for a failed write.
            for subscriber in subscribers:
                subscriber.offer({"type": "resync"})
            return
        for subscriber in subscribers:
            subscriber.offer(event)

    def _build_stage_command(self, item: _QueuedRun, stage: str) -> list[str]:
        if stage not in STAGE_CAPABILITIES:
            raise ValueError(f"Unsupported stage for studio execution: {stage}")
        # The desktop host uses -B to keep the signed bundle read-only across runs.
        flags = ["-B"] if sys.dont_write_bytecode else []
        return [sys.executable, *flags, "-m", "reachreel.capabilities.worker"]

    def _build_stage_request(self, item: _QueuedRun, stage: str) -> dict[str, Any]:
        capability_id = STAGE_CAPABILITIES.get(stage)
        if capability_id is None:
            raise ValueError(f"Unsupported stage for studio execution: {stage}")
        inputs: dict[str, Any] = dict(item.tool_inputs)
        if stage == "vlm":
            inputs["source"] = str(item.workdir)
        elif stage not in {"voice_design", "model_download"}:
            inputs["workdir"] = str(item.workdir)
        if stage in {"catalog_scan", "catalog_prepare"}:
            inputs = {**item.catalog_inputs, "workdir": str(item.workdir)}
        elif item.config_path is not None and stage not in {"licenses", "scene_evidence"}:
            inputs["config_path"] = str(item.config_path)
        if stage == "subtitles":
            inputs["subtitle_timing"] = "segments" if item.asr_engine == "none" else "speech"
        if stage == "qa" and item.qa_strict:
            inputs["fail_on_warning"] = True
        host_context: dict[str, Any] = {"ui_language": "en", "run_id": item.run_id}
        if item.config_path is not None:
            host_context["config_path"] = str(item.config_path)
        return {
            "capability_id": capability_id,
            "inputs": inputs,
            "host_context": host_context,
        }

    def _run_stage(self, item: _QueuedRun, stage: str) -> tuple[int, list[str], dict[str, Any]]:
        if item.resume_revision and project_revision(item.workdir) != item.resume_revision:
            raise ValueError(t("studio_create.task_changed"))
        if item.expected_revision:
            check_destinations(item.workdir, stage)
            if project_revision(item.workdir) != item.expected_revision:
                raise ValueError(t("studio_create.tool_changed"))
        cmd = self._build_stage_command(item, stage)
        request = self._build_stage_request(item, stage)
        if item.workdir.resolve(strict=True) != item.workdir:
            raise RuntimeError(t("error.studio_path_escape"))
        with self._lock:
            if self._stopped or item.job_id in self._canceled_jobs:
                return 0, [], {}
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        env.pop(EVENT_FD_ENV, None)
        with ExitStack() as readers:
            with ExitStack() as writers:
                try:
                    read_fd, write_fd = os.pipe()
                except OSError:
                    read_fd = None
                    pass_fds = ()
                else:
                    readers.callback(os.close, read_fd)
                    writers.callback(os.close, write_fd)
                    env[EVENT_FD_ENV] = str(write_fd)
                    request["event_protocol"] = EVENT_PROTOCOL
                    pass_fds = (write_fd,)
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    env=env, pass_fds=pass_fds, start_new_session=True,
                )
            return self._collect_stage(item, stage, proc, request, read_fd)

    def _collect_stage(
        self, item: _QueuedRun, stage: str, proc: subprocess.Popen[bytes],
        request: dict[str, Any], read_fd: int | None,
    ) -> tuple[int, list[str], dict[str, Any]]:
        try:
            with self._lock:
                self._active_proc = proc
                canceled = self._stopped or item.job_id in self._canceled_jobs
            if canceled:
                self._terminate_proc(proc)
                return proc.wait(), [], {}
            if item.workdir.resolve(strict=True) != item.workdir:
                raise RuntimeError(t("error.studio_path_escape"))
            payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
            tail: deque[str] = deque(maxlen=5)
            result = {}
            for kind, fields in worker_output(proc, read_fd, payload):
                if kind == "scene_focus" and stage != "vlm":
                    continue
                if kind == "result":
                    result = fields
                    continue
                if kind == "log":
                    tail.append(fields["msg"])
                with self._lock:
                    self._emit_locked(item, kind, stage=stage, **fields)
            code = proc.wait()
            with self._lock:
                self._active_proc = None
                canceled = item.job_id in self._canceled_jobs
            if not canceled and self._pgroup_alive(proc.pid):
                # A crashed leader can leave media processes running even after EOF.
                self._terminate_proc(proc)
            if result.pop("exit_code", None) != code:
                result.clear()
            return code, list(tail), result
        except Exception:
            self._terminate_proc(proc)
            raise
        finally:
            with self._lock:
                self._active_proc = None
            # A dead leader can leave a TERM-resistant descendant in its group.
            self._termination_done.wait()
            for stream in (proc.stdin, proc.stdout):
                if stream is not None and not stream.closed:
                    with suppress(OSError):
                        stream.close()

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            with self._lock:
                self._pending_ids.remove(item.job_id)
                if self._stopped or item.job_id in self._canceled_jobs:
                    self._emit_locked(item, "job_end", status="canceled")
                    self._canceled_jobs.discard(item.job_id)
                    self._run_ids.pop(item.job_id, None)
                    continue
                self._active_job_id = item.job_id
                self._emit_locked(item, "job_start", stages=item.stages)

            started = time.monotonic()
            error_msg: str | None = None
            exit_code = 0
            for index, stage in enumerate(item.stages):
                if index:
                    item.resume_revision = ""
                if item.stage_options:
                    item.tool_inputs = item.stage_options[index]
                with self._lock:
                    if item.job_id in self._canceled_jobs:
                        break
                    self._active_stage = stage
                    self._stage_started = time.monotonic()
                    self._emit_locked(item, "stage_start", stage=stage)
                stage_start = time.monotonic()
                try:
                    rc, tail, metadata = self._run_stage(item, stage)
                except Exception as exc:  # noqa: BLE001 - isolate worker exceptions
                    rc, tail, metadata = 1, [str(exc)], {}

                with self._lock:
                    canceled = item.job_id in self._canceled_jobs
                    self._active_stage = None
                    self._emit_locked(
                        item, "stage_end", stage=stage, ok=not canceled and rc == 0,
                        elapsed=round(time.monotonic() - stage_start, 2),
                        **({} if canceled else {"exit_code": rc, **metadata}),
                    )
                if canceled:
                    break
                if rc:
                    exit_code = rc
                    error_msg = "\n".join(tail) if tail else f"Stage {stage} exited with {rc}"
                    break

            # The job ID remains reserved through terminal publication. A new
            # run cannot inherit the previous cancellation or overtake job_end.
            with self._lock:
                status = "failed" if exit_code else "done"
                if item.job_id in self._canceled_jobs:
                    status, exit_code, error_msg = "canceled", 0, None
                self._emit_locked(
                    item, "job_end", status=status, exit_code=exit_code, error=error_msg, stage=stage,
                    elapsed=round(time.monotonic() - started, 2),
                )
                self._active_job_id = None
                self._canceled_jobs.discard(item.job_id)
                self._run_ids.pop(item.job_id, None)
