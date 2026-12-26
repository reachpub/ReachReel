"""Drain human logs and optional worker frames without trusting stdout as a control channel."""
from __future__ import annotations

import json
import os
import re
import selectors
import subprocess
import time
from collections.abc import Iterator
from typing import Any

from ..capabilities.errors import EXIT_CODES
from ..capabilities.worker_events import EVENT_PROTOCOL, MAX_FRAME_BYTES

MAX_LOG_BYTES = 16 * 1024
_MAX_COUNT = 2**53 - 1  # Exact integers in the browser.
Message = tuple[str, dict[str, Any]]


def _frame(line: bytearray) -> Message | None:
    try:
        data = json.loads(line.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != EVENT_PROTOCOL:
        return None
    if data.get("kind") == "progress":
        done = data.get("done")
        if type(done) is not int or not 0 <= done <= _MAX_COUNT:
            return None
        counts = {"done": done}
        if "total" in data:
            total = data["total"]
            if type(total) is not int or not max(done, 1) <= total <= _MAX_COUNT:
                return None
            counts["total"] = total
        return "progress", counts
    if data.get("kind") == "scene_focus":
        scene_id = data.get("scene_id")
        if type(scene_id) is int and 0 <= scene_id <= _MAX_COUNT:
            return "scene_focus", {"scene_id": scene_id}
        return None
    if data.get("kind") == "result":
        code = data.get("exit_code")
        if type(code) is not int or not 0 <= code <= 255:
            return None
        result = {"exit_code": code}
        if "error_code" in data:
            error = data["error_code"]
            if not isinstance(error, str) or error not in EXIT_CODES:
                return None
            result["error_code"] = error
        if "trace_id" in data:
            trace = data["trace_id"]
            if not isinstance(trace, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", trace):
                return None
            result["trace_id"] = trace
        return "result", result
    return None


class _Lines:
    """Discard excess bytes through the next newline, even across reads."""

    def __init__(self, *, control: bool) -> None:
        self.control = control
        self.limit = MAX_FRAME_BYTES - 1 if control else MAX_LOG_BYTES
        self.buffer = bytearray()
        self.overflow = False

    def feed(self, chunk: bytes) -> Iterator[Message]:
        start = 0
        while True:
            end = chunk.find(b"\n", start)
            stop = end if end >= 0 else len(chunk)
            room = self.limit - len(self.buffer)
            self.buffer.extend(chunk[start:min(start + room, stop)])
            self.overflow |= stop - start > room
            if end < 0 and chunk:
                return
            if self.control:
                if end >= 0 and not self.overflow and (frame := _frame(self.buffer)):
                    yield frame
            else:
                line = self.buffer.decode("utf-8", errors="replace").rstrip()
                if line:
                    yield "log", {"msg": line}
            self.buffer.clear()
            self.overflow = False
            if end < 0:
                return
            start = end + 1


def worker_output(
    proc: subprocess.Popen[bytes], event_fd: int | None, request: bytes,
) -> Iterator[Message]:
    """Multiplex both pipes. A descendant may retain a writer after a worker crash."""
    assert proc.stdout is not None and proc.stdin is not None
    with selectors.DefaultSelector() as selector:
        remaining = memoryview(request)
        stdin = proc.stdin.fileno()
        os.set_blocking(stdin, False)
        selector.register(stdin, selectors.EVENT_WRITE)
        stdout = proc.stdout.fileno()
        os.set_blocking(stdout, False)
        selector.register(stdout, selectors.EVENT_READ, _Lines(control=False))
        if event_fd is not None:
            os.set_blocking(event_fd, False)
            selector.register(event_fd, selectors.EVENT_READ, _Lines(control=True))
        deadline = None
        while selector.get_map():
            if deadline is None and proc.poll() is not None:
                deadline = time.monotonic() + 1.0
            if deadline is not None and time.monotonic() >= deadline:
                break
            for key, _ in selector.select(timeout=0.1):
                if key.fd == stdin:
                    try:
                        remaining = remaining[os.write(stdin, remaining):]
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        remaining = remaining[:0]
                    if not remaining:
                        selector.unregister(stdin)
                        proc.stdin.close()
                    continue
                try:
                    chunk = os.read(key.fd, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    if key.fd != event_fd:
                        raise
                    chunk = b""
                if not chunk:
                    selector.unregister(key.fd)
                yield from key.data.feed(chunk)
