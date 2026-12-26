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
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..pipeline.orchestrator import STAGE_ORDER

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
    "profile": "reel.stage.analyze",
    "vlm": "reel.stage.analyze",
    "script": "reel.stage.script",
    "tts": "reel.stage.voiceover",
    "subtitles": "reel.stage.subtitle",
    "mix": "reel.stage.mix",
    "render": "reel.stage.render",
    "qa": "reel.stage.check_video",
}


def _normalize_studio_stages(stages: list[str]) -> list[str]:
    """Collapse ``profile`` and ``vlm`` into one ``vlm`` analysis capability run."""
    normalized: list[str] = []
    seen_analyze = False
    for stage in stages:
        if stage == "probe":
            continue
        if stage in {"profile", "vlm"}:
            if not seen_analyze:
                normalized.append("vlm")
                seen_analyze = True
            continue
        if stage not in normalized:
            normalized.append(stage)
    return normalized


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
    extra_args: list[str] = field(default_factory=list)


class JobRunner:
    """Serialize stage reruns on one background worker using child CLI processes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: queue.Queue[_QueuedRun | None] = queue.Queue()
        self._pending_ids: list[str] = []
        self._active_job_id: str | None = None
        self._active_proc: subprocess.Popen[str] | None = None
        self._canceled_jobs: set[str] = set()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = {}
        self._seq_by_path: dict[Path, int] = {}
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

    def _terminate_proc(self, proc: subprocess.Popen[str] | None, *, grace_seconds: float = 5.0) -> None:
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
        with self._lock:
            self._stopped = True
            if self._active_job_id is not None:
                self._canceled_jobs.add(self._active_job_id)
            for jid in self._pending_ids:
                self._canceled_jobs.add(jid)
            proc = self._active_proc
        self._terminate_proc(proc)
        self._queue.put(None)

    def status_summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "busy": self._active_job_id is not None,
                "active_job": self._active_job_id,
                "queue_length": len(self._pending_ids),
                "queued_jobs": list(self._pending_ids),
            }

    def job_state(self, job_id: str) -> str:
        with self._lock:
            if self._active_job_id == job_id:
                return "running"
            if job_id in self._pending_ids:
                return "queued"
            return "idle"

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
    ) -> dict[str, Any]:
        """Queue a stage run for ``job_id`` if not already active/queued."""
        normalized_stages = _normalize_studio_stages(list(stages))
        if not normalized_stages:
            return {
                "queued": False,
                "job_id": job_id,
                "stages": [],
                "state": self.job_state(job_id),
            }
        item = _QueuedRun(
            job_id=job_id,
            workdir=workdir.resolve(),
            stages=normalized_stages,
            asr_engine=asr_engine,
            no_qa=no_qa,
            qa_strict=qa_strict,
            config_path=config_path,
        )
        with self._lock:
            if self._stopped:
                raise RuntimeError("Job runner has been stopped.")
            if self._active_job_id == job_id or job_id in self._pending_ids:
                raise RuntimeError(f"Job {job_id} is already running or queued.")
            self._canceled_jobs.discard(job_id)
            self._pending_ids.append(job_id)
        self._emit(
            workdir,
            job_id,
            {"type": "job_queued", "job": job_id, "stages": list(normalized_stages)},
        )
        self._queue.put(item)
        return {
            "queued": True,
            "job_id": job_id,
            "stages": list(normalized_stages),
            "state": self.job_state(job_id),
        }

    def cancel(self, job_id: str) -> bool:
        proc: subprocess.Popen[str] | None = None
        canceled = False
        with self._lock:
            self._canceled_jobs.add(job_id)
            if self._active_job_id == job_id:
                proc = self._active_proc
                canceled = True
            elif job_id in self._pending_ids:
                canceled = True
        if proc is not None:
            self._terminate_proc(proc)
        return canceled

    def read_events(self, workdir: Path, *, since: int = 0) -> list[dict[str, Any]]:
        path = workdir / "events.jsonl"
        if not path.is_file():
            return []
        events: list[dict[str, Any]] = []
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and int(item.get("seq") or 0) > since:
                    events.append(item)
        except OSError:
            return []
        return events

    def subscribe(self, job_id: str, workdir: Path, *, since: int = 0) -> Iterator[dict[str, Any]]:
        """Yield historical events after ``since`` and then live events until closed."""
        sub_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.setdefault(job_id, []).append(sub_q)
        try:
            last_seq = since
            for event in self.read_events(workdir, since=since):
                last_seq = max(last_seq, int(event.get("seq") or 0))
                yield event
            while not self._stopped:
                try:
                    event = sub_q.get(timeout=10.0)
                except queue.Empty:
                    yield {"type": "heartbeat", "t": round(time.time(), 3)}
                    continue
                seq = int(event.get("seq") or 0)
                if seq <= last_seq:
                    continue
                last_seq = seq
                yield event
        finally:
            with self._lock:
                subs = self._subscribers.get(job_id)
                if subs and sub_q in subs:
                    subs.remove(sub_q)

    def _next_seq(self, path: Path) -> int:
        resolved = path.resolve()
        cached = self._seq_by_path.get(resolved)
        if cached is not None:
            next_val = cached + 1
            self._seq_by_path[resolved] = next_val
            return next_val
        if not path.is_file():
            self._seq_by_path[resolved] = 1
            return 1
        last_seq = 0
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    last_seq = max(last_seq, int(data.get("seq") or 0))
                except ValueError:
                    continue
        except OSError:
            self._seq_by_path[resolved] = 1
            return 1
        next_val = last_seq + 1
        self._seq_by_path[resolved] = next_val
        return next_val

    def _emit(self, workdir: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        events_path = workdir / "events.jsonl"
        with self._lock:
            seq = self._next_seq(events_path)
            event = {"seq": seq, "t": round(time.time(), 3), **payload}
            try:
                events_path.parent.mkdir(parents=True, exist_ok=True)
                with events_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event, ensure_ascii=False) + "\n")
            except OSError:
                pass
            subs = list(self._subscribers.get(job_id, ()))
        for sub_q in subs:
            try:
                sub_q.put_nowait(event)
            except queue.Full:
                pass
        return event

    def _build_stage_command(self, item: _QueuedRun, stage: str) -> list[str]:
        if stage not in STAGE_CAPABILITIES:
            raise ValueError(f"Unsupported stage for studio execution: {stage}")
        return [sys.executable, "-m", "reachreel.capabilities.worker"]

    def _build_stage_request(self, item: _QueuedRun, stage: str) -> dict[str, Any]:
        capability_id = STAGE_CAPABILITIES.get(stage)
        if capability_id is None:
            raise ValueError(f"Unsupported stage for studio execution: {stage}")
        inputs: dict[str, Any] = {}
        if stage in {"profile", "vlm"}:
            inputs["source"] = str(item.workdir)
        else:
            inputs["workdir"] = str(item.workdir)
        if item.config_path is not None:
            inputs["config_path"] = str(item.config_path)
        if stage == "subtitles":
            inputs["subtitle_timing"] = "segments" if item.asr_engine == "none" else "speech"
        if stage == "qa" and item.qa_strict:
            inputs["fail_on_warning"] = True
        host_context: dict[str, Any] = {"ui_language": "en"}
        if item.config_path is not None:
            host_context["config_path"] = str(item.config_path)
        return {
            "capability_id": capability_id,
            "inputs": inputs,
            "host_context": host_context,
        }

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            canceled_before_start = False
            stopped_before_start = False
            with self._lock:
                if item.job_id in self._pending_ids:
                    self._pending_ids.remove(item.job_id)
                if self._stopped:
                    self._canceled_jobs.discard(item.job_id)
                    stopped_before_start = True
                elif item.job_id in self._canceled_jobs:
                    self._canceled_jobs.discard(item.job_id)
                    canceled_before_start = True
                else:
                    self._active_job_id = item.job_id
            if stopped_before_start:
                return
            if canceled_before_start:
                self._emit(
                    item.workdir,
                    item.job_id,
                    {"type": "job_end", "job": item.job_id, "status": "canceled"},
                )
                continue

            started = time.time()
            self._emit(
                item.workdir,
                item.job_id,
                {"type": "job_start", "job": item.job_id, "stages": item.stages},
            )
            status = "done"
            error_msg: str | None = None
            exit_code = 0

            for stage in _normalize_studio_stages(item.stages):
                with self._lock:
                    if self._stopped or item.job_id in self._canceled_jobs:
                        status = "canceled"
                        break
                stage_start = time.time()
                self._emit(
                    item.workdir,
                    item.job_id,
                    {"type": "stage_start", "job": item.job_id, "stage": stage},
                )
                try:
                    cmd = self._build_stage_command(item, stage)
                    req_payload = json.dumps(self._build_stage_request(item, stage), ensure_ascii=False)
                    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                        start_new_session=True,
                    )
                    if proc.stdin is not None:
                        with suppress(BrokenPipeError, OSError):
                            proc.stdin.write(req_payload)
                            proc.stdin.close()
                    abort_after_spawn = False
                    with self._lock:
                        if self._stopped or item.job_id in self._canceled_jobs:
                            abort_after_spawn = True
                        else:
                            self._active_proc = proc
                    if abort_after_spawn:
                        self._terminate_proc(proc)
                        rc = proc.poll() if proc.poll() is not None else 1
                        tail = []
                    else:
                        tail = []
                        assert proc.stdout is not None
                        for raw_line in proc.stdout:
                            line = raw_line.rstrip()
                            if not line:
                                continue
                            tail.append(line)
                            if len(tail) > 20:
                                tail.pop(0)
                            self._emit(
                                item.workdir,
                                item.job_id,
                                {
                                    "type": "log",
                                    "job": item.job_id,
                                    "stage": stage,
                                    "msg": line,
                                },
                            )
                        rc = proc.wait()
                except Exception as exc:  # noqa: BLE001 - isolate worker exceptions
                    rc = 1
                    tail = [str(exc)]
                finally:
                    with self._lock:
                        self._active_proc = None

                elapsed = round(time.time() - stage_start, 2)
                with self._lock:
                    canceled = item.job_id in self._canceled_jobs
                if canceled:
                    status = "canceled"
                    self._emit(
                        item.workdir,
                        item.job_id,
                        {
                            "type": "stage_end",
                            "job": item.job_id,
                            "stage": stage,
                            "ok": False,
                            "elapsed": elapsed,
                        },
                    )
                    break
                ok = rc == 0
                self._emit(
                    item.workdir,
                    item.job_id,
                    {
                        "type": "stage_end",
                        "job": item.job_id,
                        "stage": stage,
                        "ok": ok,
                        "elapsed": elapsed,
                        "exit_code": rc,
                    },
                )
                if not ok:
                    status = "failed"
                    exit_code = rc
                    error_msg = "\n".join(tail[-5:]) if tail else f"Stage {stage} exited with {rc}"
                    break

            with self._lock:
                self._active_job_id = None
                self._active_proc = None
                self._canceled_jobs.discard(item.job_id)

            self._emit(
                item.workdir,
                item.job_id,
                {
                    "type": "job_end",
                    "job": item.job_id,
                    "status": status,
                    "exit_code": exit_code,
                    "error": error_msg,
                    "elapsed": round(time.time() - started, 2),
                },
            )
