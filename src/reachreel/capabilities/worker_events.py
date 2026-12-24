"""Optional, nonblocking worker-to-Runner progress and result frames."""
from __future__ import annotations

import fcntl
import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from select import PIPE_BUF
from threading import Lock, Timer
from time import monotonic

from ..core.progress import use_progress_sink, use_scene_focus_sink
from .errors import EXIT_CODES

EVENT_PROTOCOL = 1
EVENT_FD_ENV = "REACHREEL_EVENT_FD"
MAX_FRAME_BYTES = 4096
_INTERVAL = 0.25


def _take_writer() -> int | None:
    """Accept only a writable pipe supplied by the spawning process."""
    value = os.environ.pop(EVENT_FD_ENV, "")
    if not value.isascii() or not value.isdecimal() or len(value) > 9:
        return None
    fd = int(value)
    if fd < 3:
        return None
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            return None
        if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_WRONLY:
            return None
    except OSError:
        return None
    try:
        os.set_inheritable(fd, False)
        os.set_blocking(fd, False)
    except OSError:
        with suppress(OSError):
            os.close(fd)
        return None
    return fd


class WorkerEvents:
    """Keep one pending count during a burst. A full or lost pipe never delays a stage."""

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._lock = Lock()
        self._next_send = 0.0
        self._pending: tuple[int, int | None] | None = None
        self._timer: Timer | None = None

    def _write(self, kind: str, **fields: int | str) -> None:
        frame = {"v": EVENT_PROTOCOL, "kind": kind, **fields}
        with suppress(OSError, ValueError):
            line = (json.dumps(frame, separators=(",", ":")) + "\n").encode("utf-8")
            # One atomic nonblocking write or no bytes at all.
            if len(line) <= min(MAX_FRAME_BYTES, PIPE_BUF):
                os.write(self._fd, line)

    def progress(self, done: int, total: int | None) -> None:
        with self._lock:
            if self._fd < 0:
                return
            self._pending = done, total
            if self._timer is None:
                delay = self._next_send - monotonic()
                if delay <= 0:
                    self._send_pending()
                else:
                    self._timer = Timer(delay, self._flush)
                    self._timer.daemon = True
                    self._timer.start()

    def _flush(self) -> None:
        with self._lock:
            self._timer = None
            self._send_pending()

    def _send_pending(self) -> None:
        if self._pending is not None:
            done, total = self._pending
            self._pending = None
            fields = {"done": done}
            if total is not None:
                fields["total"] = total
            self._write("progress", **fields)
            self._next_send = monotonic() + _INTERVAL

    def scene_focus(self, scene_id: int) -> None:
        with self._lock:
            if self._fd >= 0:
                self._write("scene_focus", scene_id=scene_id)

    def result(self, exit_code: int, error_code: str | None) -> None:
        with self._lock:
            self._pending = None
            if error_code and error_code in EXIT_CODES:
                self._write("result", exit_code=exit_code, error_code=error_code)
            else:
                self._write("result", exit_code=exit_code)

    def close(self) -> None:
        with self._lock:
            self._pending = None
            if self._timer is not None:
                self._timer.cancel()
            with suppress(OSError):
                os.close(self._fd)
            self._fd = -1


@contextmanager
def worker_events(version: object) -> Iterator[WorkerEvents | None]:
    """Bind a fresh event sink only when the parent explicitly opted in."""
    fd = _take_writer()
    if fd is None:
        yield None
        return
    if type(version) is not int or version != EVENT_PROTOCOL:
        with suppress(OSError):
            os.close(fd)
        yield None
        return
    events = WorkerEvents(fd)
    try:
        with use_progress_sink(events.progress), use_scene_focus_sink(events.scene_focus):
            yield events
    finally:
        events.close()
