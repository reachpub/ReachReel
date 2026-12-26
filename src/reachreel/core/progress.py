"""Report live work through logging, including long steps without measurable units."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Event, Lock, Thread
from time import perf_counter

from ..i18n import t

LOG = logging.getLogger("reachreel.progress")
_HEARTBEAT_SECONDS = 15.0
_POLL_SECONDS = 0.5
_PATH_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
ProgressSink = Callable[[int, int | None], None]
_SINK: ContextVar[ProgressSink | None] = ContextVar("progress_sink", default=None)


SceneFocusSink = Callable[[int], None]
_SCENE_FOCUS: ContextVar[SceneFocusSink | None] = ContextVar("scene_focus", default=None)


@contextmanager
def use_scene_focus_sink(sink: SceneFocusSink) -> Iterator[None]:
    token = _SCENE_FOCUS.set(sink)
    try:
        yield
    finally:
        _SCENE_FOCUS.reset(token)


def scene_focus_sink() -> SceneFocusSink | None:
    """Capture the invocation sink before dispatching scene analysis to threads."""
    sink = _SCENE_FOCUS.get()
    if sink is None:
        return None

    def publish(scene_id: int) -> None:
        try:
            sink(scene_id)
        except Exception:  # noqa: BLE001 - preview updates are advisory
            LOG.debug("Scene focus sink unavailable")

    return publish


@contextmanager
def use_progress_sink(sink: ProgressSink | None) -> Iterator[None]:
    """Scope typed progress to the current invocation, independently of logging."""
    token = _SINK.set(sink)
    try:
        yield
    finally:
        _SINK.reset(token)


def has_progress_sink() -> bool:
    return _SINK.get() is not None


def emit_progress(done: int, total: int | None = None) -> None:
    """Send counts only. A missing total indicates an indeterminate amount of work."""
    sink = _SINK.get()
    if sink is None or type(done) is not int or done < 0:
        return
    if total is not None and (type(total) is not int or total < 1 or done > total):
        return
    try:
        sink(done, total)
    except Exception:  # noqa: BLE001 - advisory reporting must never interrupt media work
        LOG.debug("Progress sink unavailable")


@contextmanager
def checkpoint_progress() -> Iterator[None]:
    """Hold the last unit until all stage outputs and their checkpoint are published."""
    sink = _SINK.get()
    if sink is None:
        yield
        return
    units: int | None = 1

    def update(done: int, total: int | None) -> None:
        nonlocal units
        units = total
        if done != total:
            sink(done, total)

    with use_progress_sink(update):
        yield
    if units is not None:
        emit_progress(units, units)


def count_progress(label: str, done: int, total: int) -> str:
    emit_progress(done, total)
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
    sink = _SINK.get()
    if not LOG.isEnabledFor(logging.INFO) and (sink is None or poll is None):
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
        with use_progress_sink(sink):
            poll_until_stopped()

    def poll_until_stopped() -> None:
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
