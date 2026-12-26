"""Studio's append-only event history and bounded live subscriptions."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

from ..i18n import t

Event = dict[str, Any]
MAX_EVENT_SEQ = 2**53 - 1  # JavaScript Number.MAX_SAFE_INTEGER


@contextmanager
def _open_events(workdir: Path, *, append: bool = False) -> Iterator[BinaryIO]:
    """Anchor the file at the job directory, even if a symlink replaces its name."""
    directory = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if append and workdir.resolve(strict=True) != workdir:
            raise OSError(t("error.studio_path_escape"))

        def opener(name: str, flags: int) -> int:
            flags |= os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                return os.open(name, flags, mode=0o600, dir_fd=directory)
            except FileNotFoundError:
                # Concurrent first creates can return ENOENT on macOS. Reopen
                # the winner's file under the same pinned directory.
                if not append:
                    raise
                return os.open(name, flags & ~os.O_CREAT, mode=0o600, dir_fd=directory)

        with open("events.jsonl", "a+b" if append else "rb", opener=opener) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError(t("error.studio_path_escape"))
            yield stream
    finally:
        os.close(directory)


def _records(stream: BinaryIO) -> Iterator[Event]:
    for line in stream:
        try:
            row = json.loads(line.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and type(row.get("seq")) is int and 0 < row["seq"] <= MAX_EVENT_SEQ:
            yield row


def task_snapshot(workdir: Path) -> Event:
    """Read a bounded journal suffix for the queue, without exposing log text."""
    try:
        with _open_events(workdir) as stream:
            start = max(0, os.fstat(stream.fileno()).st_size - 65536)
            data = BytesIO(os.pread(stream.fileno(), 65536, start))
            if start:
                data.readline()
    except OSError:
        return {}
    snapshot: Event = {}
    for event in _records(data):
        if not event.get("run_id") or event.get("type") == "log":
            continue
        if event["run_id"] != snapshot.get("run_id"):
            snapshot = {"run_id": event["run_id"]}
        if "scope" in event:
            snapshot.update(scope=event["scope"], asr=event.get("asr"))
        if event.get("stage"):
            snapshot["stage"] = event["stage"]
        snapshot["outcome"] = event.get("status") if event.get("type") == "job_end" else "interrupted"
    return snapshot


def iter_events(workdir: Path, since: int = 0) -> Iterator[Event]:
    """Stream a fixed prefix so a fast producer cannot prevent switching to live events."""
    try:
        with _open_events(workdir) as stream:
            end = os.fstat(stream.fileno()).st_size
            for event in _records(stream):
                if event["seq"] > since:
                    yield event
                if stream.tell() >= end:
                    break
    except OSError:
        return


def _version(stream: BinaryIO) -> tuple[int, ...]:
    info = os.fstat(stream.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _stream_id(stream: BinaryIO) -> str:
    info = os.fstat(stream.fileno())
    first = stream.readline(4096).rstrip(b"\n")
    if not first:
        return ""
    return hashlib.blake2s(f"{info.st_dev}:{info.st_ino}:".encode() + first, digest_size=12).hexdigest()


def _anchor(stream: BinaryIO, offset: int) -> str:
    """Sample a bounded suffix of the prefix already seen, without moving the reader."""
    size = min(256, offset)
    data = os.pread(stream.fileno(), size, offset - size)
    return hashlib.blake2s(data, digest_size=12).hexdigest()


def stream_id(workdir: Path) -> str:
    """Keep a reconnect checkpoint that stays valid across normal appends."""
    try:
        with _open_events(workdir) as stream:
            end = os.fstat(stream.fileno()).st_size
            prefix = _stream_id(stream)
            return f"{prefix}.{end}.{_anchor(stream, end)}" if prefix else ""
    except OSError:
        return ""


class EventReader:
    """Read only newly appended bytes on a live notification or heartbeat."""

    def __init__(self, since: int, generation: str = "") -> None:
        prefix, _, checkpoint = generation.partition(".")
        size, _, self.anchor = checkpoint.partition(".")
        self.generation = prefix
        self.anchor_offset = int(size) if size.isascii() and size.isdigit() and len(size) <= 19 else 0
        self.since = since
        self.offset = 0

    def poll(self, workdir: Path) -> Iterator[Event]:
        try:
            with _open_events(workdir) as stream:
                end = os.fstat(stream.fileno()).st_size
                generation = _stream_id(stream)
                if (
                    (self.generation and generation != self.generation)
                    or end < max(self.offset, self.anchor_offset)
                    or (self.anchor and self.anchor != _anchor(stream, self.anchor_offset))
                ):
                    yield {"type": "resync"}
                    return
                self.generation = generation
                if end == self.offset and self.offset:
                    return
                stream.seek(self.offset)
                highest = self.since if self.offset else 0
                for event in _records(stream):
                    highest = max(highest, event["seq"])
                    if event["seq"] > self.since:
                        self.since = event["seq"]
                        yield event
                    if stream.tell() >= end:
                        break
                if highest < self.since:
                    yield {"type": "resync"}
                    return
                self.offset = stream.tell()
                # A concurrent short append can still become a complete record.
                if self.offset:
                    stream.seek(self.offset - 1)
                    if stream.read(1) != b"\n":
                        self.offset = 0
                if self.offset:
                    self.anchor_offset = self.offset
                    self.anchor = _anchor(stream, self.offset)
        except OSError:
            if self.since:
                yield {"type": "resync"}


class EventJournal:
    """One run's cursor. Writers share a lock on the event file, separate from media writes."""

    def __init__(self) -> None:
        self._version: tuple[int, ...] | None = None
        self._seq = 0
        self._attempt: Event | None = None
        self._contended = False

    def _recover(self, stream: BinaryIO) -> bytes:
        stream.seek(0)
        self._seq = max(self._seq, max((event["seq"] for event in _records(stream)), default=0))
        # Preserve an unterminated valid record and isolate a partial record.
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                return b"\n"
        return b""

    def _lock_for_publish(self, fd: int, kind: str) -> None:
        # Runner holds its state lock here. Bound the delay for cancellation
        # and keep draining worker pipes during a burst under contention.
        skip_wait = self._contended and kind in {"log", "progress"}
        deadline = time.monotonic() + (0 if skip_wait else 0.05)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._contended = False
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self._contended = True
                    raise TimeoutError("Studio event journal is busy") from None
                time.sleep(0.002)

    def append(self, workdir: Path, fields: Event, *, bounded: bool = False) -> Event:
        """Standalone writers wait their turn. Runner must use publish under its state lock."""
        previous, self._version = self._version, None
        with _open_events(workdir, append=True) as stream:
            fd = stream.fileno()
            if bounded:
                self._lock_for_publish(fd, fields["type"])
            else:
                fcntl.flock(fd, fcntl.LOCK_EX)
            prefix = b"" if previous == _version(stream) else self._recover(stream)
            event = {**fields, "seq": self._seq + 1, "t": round(time.time(), 3)}
            row = prefix + json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"
            self._attempt = event
            if os.write(fd, row) != len(row):
                raise OSError("Incomplete Studio event append")
            self._seq = event["seq"]
            self._version = _version(stream)
            self._attempt = None
            return event

    def publish(self, workdir: Path, fields: Event) -> Event:
        """Retry a terminal write once, checking for an already committed record first."""
        self._attempt = None
        try:
            return self.append(workdir, fields, bounded=True)
        except OSError:
            if fields["type"] not in {"stage_end", "job_end"}:
                raise
            attempted = self._attempt
            if attempted and attempted in iter_events(workdir, attempted["seq"] - 1):
                self._seq = attempted["seq"]
                self._version = None
                return attempted
            return self.append(workdir, fields, bounded=True)


class Subscription:
    """Keep slow SSE readers out of the publisher's critical path."""

    def __init__(self, capacity: int = 256) -> None:
        self._capacity = capacity
        self._pending: deque[Event] = deque()
        self._ready = threading.Condition()
        self._closed = False

    def offer(self, event: Event) -> None:
        with self._ready:
            if self._closed:
                return
            if len(self._pending) >= self._capacity:
                if event["type"] == "progress":
                    return
                for index, queued in enumerate(self._pending):
                    if queued["type"] == "progress":
                        del self._pending[index]
                        break
                else:
                    # No expendable frame remains. Resume from the last delivered SSE id.
                    self.close()
                    return
            self._pending.append(event)
            self._ready.notify()

    def close(self) -> None:
        with self._ready:
            self._closed = True
            self._pending.clear()
            self._ready.notify()

    def receive(self) -> Event | None:
        with self._ready:
            if not self._ready.wait_for(lambda: self._pending or self._closed, timeout=10):
                return {"type": "heartbeat", "t": round(time.time(), 3)}
            return None if self._closed else self._pending.popleft()
