"""Produce a batch of independent jobs from a footage folder or catalog selection."""
from __future__ import annotations

import fcntl
import json
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.cache import video_key
from ..core.config import Settings, settings_to_dict
from ..core.progress import count_progress, path_progress
from ..core.util import LOG, atomic_write_json, media_filename, read_json, sha1_text
from ..domain.catalog import SelectionEntry
from ..i18n import t
from .catalog import CatalogPipeline, SourceRelinker, selection_clip_id
from .orchestrator import STAGE_ORDER, Pipeline, workdir_status

_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class BatchOptions:
    asr_engine: str
    bgm_file: Path | None
    no_bgm: bool
    qa: bool
    qa_strict: bool

    def recipe(self, settings: Settings) -> str:
        snapshot = settings_to_dict(settings)
        for key in ("workspace", "ui_language", "cache_dir", "cache_enabled"):
            snapshot.pop(key, None)
        return sha1_text(json.dumps([snapshot, self.asr_engine, self.no_bgm], sort_keys=True))


@dataclass
class _Item:
    entry: SelectionEntry
    video: Path | None
    workdir: Path
    status: str = "pending"
    error: str | None = None
    output: str | None = None
    qa: dict[str, Any] | None = None
    narration_status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.entry.relative_path,
            "video": str(self.video) if self.video is not None else None,
            "start_sec": self.entry.start_sec,
            "end_sec": self.entry.end_sec,
            "workdir": str(self.workdir),
            "status": self.status,
            "output": self.output,
            "qa": self.qa,
            "error": self.error,
            **({"narration_status": self.narration_status} if self.narration_status else {}),
        }


class BatchPipeline:
    def __init__(
        self, source: Path, settings: Settings, *, source_root: Path | None = None,
        keep_clips: str | None = None,
    ) -> None:
        source = source.expanduser()
        self.settings = settings
        self.catalog_dir: Path | None = None
        self.selection: list[SelectionEntry] | None = None
        self._sizes: dict[tuple[str, str], int] = {}
        self.source = source.resolve()
        if self.source.is_dir():
            if source_root is not None:
                raise ValueError(t("batch.source_root_selection"))
            if keep_clips is not None:
                raise ValueError(t("batch.keep_clips_selection"))
            self.source_root = self.source
        elif (source.suffix == ".json" and self.source.parent.name == "selections"
              and not source.is_symlink() and not source.parent.is_symlink()):
            self.catalog_dir = self.source.parent.parent
            catalog = CatalogPipeline(self.catalog_dir, settings)
            self.selection = catalog.load_selection(self.source.stem).items
            if keep_clips is not None:
                available = {selection_clip_id(entry): entry for entry in self.selection}
                kept = set(keep_clips.split(","))
                if not kept <= available.keys():
                    raise ValueError(t("batch.keep_clips_stale"))
                self.selection = [entry for key, entry in available.items() if key in kept]
            inventory = catalog.load()
            self._sizes = {
                (item.source.relative_path, item.video_key): item.source.size_bytes for item in inventory.items
            }
            self.source_root = (source_root or Path(inventory.source_root)).expanduser().resolve()
        else:
            raise ValueError(t("batch.input_invalid", path=source))

    @property
    def directory_name(self) -> Path:
        name = self.source.stem if self.selection is not None else self.source.name
        if self.catalog_dir is not None:
            name = f"{self.catalog_dir.name}-{name}"
        suffix = f"_{sha1_text(str(self.source))}"
        return Path("batches") / media_filename(name.lstrip("."), suffix=suffix)

    def _inputs(self, directory: Path) -> Iterator[tuple[SelectionEntry, Path | None, str | None]]:
        if self.selection is not None:
            assert self.catalog_dir is not None
            relinker = SourceRelinker(self.source_root, self.catalog_dir)
            for entry in self.selection:
                try:
                    size = self._sizes.get((entry.relative_path, entry.video_key))
                    path = relinker.resolve(entry.relative_path, entry.video_key, size=size)
                except (OSError, ValueError) as exc:
                    yield entry, None, str(exc)
                else:
                    yield entry, path, None
            return

        work_root = directory.parent.parent
        excluded = directory.parent
        if work_root != self.source_root and work_root.is_relative_to(self.source_root):
            excluded = work_root
        for path in CatalogPipeline.discover(self.source_root, excluded, skip_jobs=True).videos:
            relative = path.relative_to(self.source_root).as_posix()
            try:
                fingerprint = video_key(path)
            except OSError as exc:
                yield SelectionEntry("", relative, path.name, ""), None, str(exc)
            else:
                yield SelectionEntry(fingerprint, relative, path.name, ""), path, None

    def _items(self, directory: Path, options: BatchOptions) -> list[_Item]:
        recipe = options.recipe(self.settings)
        items = []
        for entry, path, error in self._inputs(directory):
            key = sha1_text(json.dumps(
                [entry.relative_path, entry.video_key, entry.start_sec, entry.end_sec, recipe]
            ))
            name = media_filename(Path(entry.relative_path).stem, suffix=f"_{key}")
            items.append(_Item(entry, path, directory / "jobs" / name,
                               status="failed" if error is not None else "pending", error=error))
        if not items:
            raise ValueError(t("batch.empty", path=self.source))
        return items

    @contextmanager
    def _locked_output(self, directory: Path) -> Iterator[None]:
        directory.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(t("batch.busy", path=directory)) from exc

            report_path = directory / "batch.json"
            if report_path.is_symlink() or (directory / "jobs").is_symlink():
                raise ValueError(t("batch.unsafe_output", path=directory))
            if report_path.exists():
                old = json.loads(report_path.read_text(encoding="utf-8"))
                if (not isinstance(old, dict) or old.get("schema_version") != _SCHEMA_VERSION
                        or old.get("source") != str(self.source)):
                    raise ValueError(t("batch.other_source", path=directory))
            elif any(directory.iterdir()):
                raise ValueError(t("batch.other_source", path=directory))
            yield
        finally:
            os.close(descriptor)

    def _check_source(self, item: _Item) -> None:
        assert item.video is not None
        if (item.video.resolve() != item.video or not item.video.is_relative_to(self.source_root)
                or video_key(item.video) != item.entry.video_key):
            raise RuntimeError(t("batch.source_changed", path=item.video))

    def _produce(self, item: _Item, options: BatchOptions, report_path: Path) -> None:
        assert item.video is not None
        workdir = item.workdir
        if workdir.is_symlink() or any(
            path.is_symlink() and not path.resolve().is_relative_to(workdir) for path in workdir.rglob("*")
        ):
            raise ValueError(t("batch.unsafe_output", path=workdir))
        self._check_source(item)
        status = workdir_status(workdir)
        same_source = status["video"]["path"] == str(item.video)
        pending = list(status["pending_stages"]) if same_source else list(STAGE_ORDER)
        if not options.qa:
            pending = [stage for stage in pending if stage != "qa"]
        elif (qa := status["qa"]) and (
            qa["status"] == "fail" or (options.qa_strict and qa["status"] == "warn")
        ) and "qa" not in pending:
            pending.append("qa")

        if pending:
            pipeline = Pipeline(item.video, self.settings, workdir=workdir, batch_report=report_path)
            manifest = read_json(pipeline.manifest_path, {})
            if isinstance(manifest, dict) and (bgm_source := manifest.get("bgm_source")):
                pipeline.bgm_source = Path(bgm_source)
            start, end = item.entry.start_sec, item.entry.end_sec
            pipeline.run(
                asr_engine=options.asr_engine,
                bgm_file=options.bgm_file,
                no_bgm=options.no_bgm,
                burn=self.settings.burn_subtitles,
                qa=options.qa,
                qa_strict=options.qa_strict,
                only=pending if same_source else None,
                print_qa=False,
                force_selected=False,
                initial_keep_range=(start, end) if start is not None and end is not None else None,
            )
            self._check_source(item)
            status = workdir_status(workdir)

        item.output = status["artifacts"].get("output")
        item.qa = status["qa"] if options.qa else None
        item.narration_status = status.get("narration_status")
        if item.qa and (item.qa["status"] == "fail" or (options.qa_strict and item.qa["status"] == "warn")):
            raise RuntimeError(t("batch.qa_failed", path=workdir / "qa.json"))
        remaining = [stage for stage in status["pending_stages"] if options.qa or stage != "qa"]
        if remaining or not item.output or (options.qa and not item.qa):
            raise RuntimeError(t("batch.incomplete", path=workdir))
        item.status = "complete" if pending else "reused"

    def run(self, directory: Path, options: BatchOptions, *, dry_run: bool) -> dict[str, Any]:
        items = self._items(directory, options)
        report_path = directory / "batch.json"

        def summary() -> dict[str, Any]:
            counts = Counter(item.status for item in items)
            return {
                "schema_version": _SCHEMA_VERSION,
                "ok": not counts["failed"] and (dry_run or not counts["pending"]),
                "dry_run": dry_run,
                "source": str(self.source),
                "source_root": str(self.source_root),
                "batch_dir": str(directory),
                "report": str(report_path),
                "counts": {status: counts[status] for status in ("pending", "complete", "reused", "failed")},
                "items": [item.to_dict() for item in items],
            }

        if dry_run:
            return summary()

        with self._locked_output(directory):
            atomic_write_json(report_path, summary())
            failed = 0
            for index, item in enumerate(items):
                if item.error is None:
                    label = count_progress(t("batch.progress"), index, len(items))
                    if failed:
                        label = t("progress.failed", message=label, failed=failed)
                    LOG.info("%s", path_progress(label, item.entry.relative_path))
                    try:
                        self._produce(item, options, report_path)
                    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
                        item.error = str(exc)
                        item.status = "failed"
                if item.error is not None:
                    failed += 1
                    label = path_progress(t("batch.failed"), item.entry.relative_path)
                    LOG.error("%s: %s", label, item.error)
                elif item.narration_status:
                    LOG.warning("%s", path_progress(t("status.narration_omitted"), item.entry.relative_path))
                atomic_write_json(report_path, summary())
        return summary()
