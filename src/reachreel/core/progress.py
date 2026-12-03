"""Report live work through logging, including long steps without measurable units."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Lock, Thread
from time import perf_counter

from ..i18n import t

LOG = logging.getLogger("reachreel.progress")
_HEARTBEAT_SECONDS = 15.0
_POLL_SECONDS = 0.5
_PATH_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def count_progress(label: str, done: int, total: int) -> str:
    percent = 100 * done // total if total else 100
    return t("progress.count", label=label, done=done, total=total, percent=percent)


def path_progress(label: str, path: Path | str) -> str:
    display = _PATH_CONTROLS.sub(lambda match: ascii(match.group())[1:-1], str(path))
    return t("progress.source", label=label, path=display)


@contextmanager
def progress(
    message: str, *, path: Path | str | None = None, completion: str | None = None,
    poll: Callable[[], str | None] | None = None,
) -> Iterator[Callable[[str], None]]:
    """Log changes and repeat the latest status during a long wait."""
    if not LOG.isEnabledFor(logging.INFO):
        yield lambda _: None
        return

    started = last_report = perf_counter()
    lock = Lock()

    def emit(now: float) -> None:
        nonlocal last_report
        last_report = now
        LOG.info("%s", t("progress.elapsed", message=message, seconds=int(now - started)))

    def update(status: str) -> None:
        nonlocal message
        with lock:
            message = path_progress(status, path) if path is not None else status
            emit(perf_counter())

    stopped = Event()

    def watch() -> None:
        wait_seconds = _POLL_SECONDS if poll is not None else _HEARTBEAT_SECONDS
        while not stopped.wait(wait_seconds):
            if poll is not None and (status := poll()) is not None:
                update(status)
                continue
            with lock:
                now = perf_counter()
                if now - last_report >= _HEARTBEAT_SECONDS:
                    emit(now)
                if poll is None:
                    wait_seconds = _HEARTBEAT_SECONDS - (now - last_report)

    update(message)
    watcher = Thread(target=watch, name="reachreel-progress", daemon=True)
    watcher.start()
    try:
        yield update
    finally:
        stopped.set()
        watcher.join()
    if completion is not None:
        LOG.info("%s", t("progress.finished", label=completion, seconds=perf_counter() - started))
