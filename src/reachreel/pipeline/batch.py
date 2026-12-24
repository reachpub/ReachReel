"""Produce jobs from a footage folder, catalog selection, or ordered edit."""
from __future__ import annotations

import fcntl
import json
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..core.cache import video_key
from ..core.config import Settings, settings_to_dict
from ..core.progress import count_progress, path_progress, progress
from ..core.util import LOG, atomic_write_json, media_filename, sha1_text
from ..domain.catalog import CatalogItem, SelectionEntry, continuous_takes
from ..domain.cuts import parse_timestamp
from ..i18n import t
from ..media.assembly import (
    ASSEMBLY_VERSION,
    AssemblyPlan,
    JoinDetail,
    SourceClip,
    assemble_sources,
    assembly_tool_key,
    plan_assembly,
    render_join_previews,
)
from ..media.scenes import probe_video
from .batch_review import job_editorial, write_batch_html
from .catalog import VIDEO_SUFFIXES, CatalogPipeline, SourceRelinker, _relative, selection_clip_id
from .context import read_job_manifest
from .job_settings import batch_job_settings, editable_changes
from .orchestrator import MANIFEST_SCHEMA_VERSION, STAGE_ORDER, Pipeline, workdir_status
from .stage_inputs import (
    NARRATION_OMITTED,
    StageInputs,
    affected_stages,
    continuation_stages,
    narration_status_text,
)

_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class BatchOptions:
    asr_engine: str
    bgm_file: Path | None
    no_bgm: bool
    qa: bool
    qa_strict: bool
    edit_only: bool = False
    preview_joins: bool = False
    join_audio_fade: float = 0.0
    join_details: tuple[JoinDetail, ...] = ()

    def recipe(self, settings: Settings) -> str:
        snapshot = settings_to_dict(settings)
        for key in ("workspace", "ui_language", "cache_dir", "cache_enabled"):
            snapshot.pop(key, None)
        recipe = [snapshot, self.asr_engine, self.no_bgm]
        if self.edit_only or self.preview_joins or self.join_audio_fade or self.join_details:
            recipe.append({
                "edit_only": self.edit_only, "preview_joins": self.preview_joins,
                "join_audio_fade": self.join_audio_fade, "join_details": [asdict(detail) for detail in self.join_details],
            })
        return sha1_text(json.dumps(recipe, sort_keys=True))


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
    joined: _JoinedEdit | None = None
    join_previews: list[dict[str, Any]] | None = None
    editorial: dict[str, str] | None = None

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
            **({"source_sequence": self.joined.to_dict()} if self.joined else {}),
            **({"join_previews": self.join_previews} if self.join_previews is not None else {}),
            **({"editorial": self.editorial} if self.editorial else {}),
        }


@dataclass(frozen=True)
class _JoinedEdit:
    members: tuple[_Item, ...]
    revisions: tuple[int, ...]
    reason: str
    plan: AssemblyPlan | None
    key: str

    def to_dict(self) -> dict[str, Any]:
        ranges = self.plan.ranges() if self.plan else [
            {"path": str(member.video), "start_sec": member.entry.start_sec, "end_sec": member.entry.end_sec}
            for member in self.members
        ]
        return {
            "version": ASSEMBLY_VERSION,
            "inputs_key": self.key,
            "reason": self.reason,
            "fps": self.plan.fps if self.plan else None,
            "duration_sec": self.plan.duration if self.plan else None,
            "joins": self.plan.joins() if self.plan else [],
            "clips": [
                {**bounds, "relative_path": member.entry.relative_path, "video_key": member.entry.video_key}
                for member, bounds in zip(self.members, ranges, strict=True)
            ],
        }


class BatchPipeline:
    def __init__(
        self, source: Path, settings: Settings, *, source_root: Path | None = None,
        keep_clips: str | None = None, auto_join: bool = False,
        join_clips: list[list[str]] | None = None, preview_selection: list[SelectionEntry] | None = None,
        explicit_fields: set[str] | None = None,
    ) -> None:
        source = source.expanduser()
        self.settings = settings
        self.explicit_fields = set(explicit_fields or ())
        self.catalog_dir: Path | None = None
        self.selection: list[SelectionEntry] | None = None
        self._sizes: dict[tuple[str, str], int] = {}
        self._catalog_entries: dict[str, CatalogItem] = {}
        self._manual_inputs: list[tuple[SelectionEntry, Path]] = []
        self.auto_join = auto_join
        self.source = source.resolve()
        if self.source.is_dir():
            if source_root is not None:
                raise ValueError(t("batch.source_root_selection"))
            if keep_clips is not None:
                raise ValueError(t("batch.keep_clips_selection"))
            self.source_root = self.source
            if join_clips:
                self._manual_inputs = self._manual_join_inputs(join_clips)
            elif auto_join:
                raise ValueError(t("batch.auto_join_selection"))
        elif (source.suffix == ".json" and self.source.parent.name == "selections"
              and not source.is_symlink() and not source.parent.is_symlink()):
            self.catalog_dir = self.source.parent.parent
            catalog = CatalogPipeline(self.catalog_dir, settings)
            self.selection = (preview_selection if preview_selection is not None
                              else catalog.load_selection(self.source.stem).items)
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
            if auto_join:
                self._catalog_entries = {selection_clip_id(
                    SelectionEntry(item.video_key, item.source.relative_path, "", "", *item.span)
                ): item for item in inventory.items}
            self.source_root = (source_root or Path(inventory.source_root)).expanduser().resolve()
        else:
            raise ValueError(t("batch.input_invalid", path=source))

    @property
    def directory_name(self) -> Path:
        name = self.source.stem if self.selection is not None else self.source.name
        if self.catalog_dir is not None:
            name = f"{self.catalog_dir.name}-{name}"
        identity = str(self.source)
        if self._manual_inputs:
            name += "-edit"
            identity = json.dumps([identity, [selection_clip_id(entry) for entry, _ in self._manual_inputs]])
        elif self.auto_join:
            name += "-joined"
            identity += "/auto-join"
        suffix = f"_{sha1_text(identity)}"
        return Path("batches") / media_filename(name.lstrip("."), suffix=suffix)

    def _manual_join_inputs(self, clips: list[list[str]]) -> list[tuple[SelectionEntry, Path]]:
        if len(clips) < 2:
            raise ValueError(t("batch.join_needs_clips"))
        selected = []
        for fields in clips:
            if len(fields) not in {1, 3}:
                raise ValueError(t("batch.join_clip_fields"))
            relative = _relative(fields[0])
            path = self.source_root / relative
            if path.suffix.lower() not in VIDEO_SUFFIXES or path.resolve() != path or not path.is_file():
                raise ValueError(t("batch.join_bad_path", path=relative))
            start, end = map(parse_timestamp, fields[1:]) if len(fields) == 3 else (None, None)
            entry = SelectionEntry(video_key(path), relative.as_posix(), path.stem, "", start, end)
            selected.append((entry, path))
        return selected

    def _inputs(self, directory: Path) -> Iterator[tuple[SelectionEntry, Path | None, str | None]]:
        if self._manual_inputs:
            for entry, path in self._manual_inputs:
                yield entry, path, None
            return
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
        if self._manual_inputs:
            groups = [tuple(range(len(items)))]
            reason = "manual"
        elif self.auto_join:
            groups = continuous_takes([
                self._catalog_entries.get(selection_clip_id(item.entry)) if item.video else None for item in items
            ])
            reason = "capture_and_subject"
        else:
            groups, reason = [], "manual"
        if options.preview_joins and not groups:
            return []
        if options.edit_only:
            grouped = {index for group in groups for index in group}
            groups.extend((index,) for index, item in enumerate(items) if index not in grouped and item.error is None)
        if not groups:
            return items
        tool_key = assembly_tool_key()
        replacements = {
            min(group): self._joined_item(tuple(items[index] for index in group), directory, recipe, tool_key,
                                          reason if len(group) > 1 else "single", options)
            for group in groups
        }
        if options.preview_joins:
            return [item for _, item in sorted(replacements.items())]
        grouped = {index for group in groups for index in group}
        return [replacements.get(index, item) for index, item in enumerate(items)
                if index in replacements or index not in grouped]

    def _joined_item(
        self, members: tuple[_Item, ...], directory: Path, recipe: str, tool_key: str, reason: str,
        options: BatchOptions,
    ) -> _Item:
        revisions = []
        specs = []
        plan = None
        error = None
        try:
            for item in members:
                self._check_source(item)
                assert item.video is not None
                revisions.append(item.video.stat().st_mtime_ns)
                specs.append(SourceClip(item.video, item.entry.start_sec, item.entry.end_sec))
            plan = plan_assembly(specs, audio_fade=options.join_audio_fade if len(specs) > 1 else 0,
                                 details=options.join_details if len(specs) > 1 else ())
        except (OSError, RuntimeError, ValueError) as exc:
            error = str(exc)
        key = sha1_text(json.dumps([
            ASSEMBLY_VERSION, tool_key, recipe, revisions,
            [selection_clip_id(member.entry) for member in members],
            [str(member.video) for member in members],
        ]))
        first = members[0].entry
        stem = Path(first.relative_path).stem
        label = "joined" if len(members) > 1 else "edited"
        workdir = directory / "jobs" / media_filename(stem, suffix=f"_{label}_{key}")
        video = workdir / media_filename(stem, suffix=f"_{label}.mp4")
        joined = _JoinedEdit(members, tuple(revisions), reason, plan, key)
        entry = SelectionEntry(key, first.relative_path, first.title, "")
        return _Item(entry, video, workdir, status="failed" if error else "pending", error=error, joined=joined)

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
            if any((directory / name).is_symlink() for name in ("batch.json", "batch.html", "jobs")):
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
        if item.joined:
            for member, revision in zip(item.joined.members, item.joined.revisions, strict=True):
                self._check_source(member)
                assert member.video is not None
                if member.video.stat().st_mtime_ns != revision:
                    raise RuntimeError(t("batch.source_changed", path=member.video))
            return
        assert item.video is not None
        if (item.video.resolve() != item.video or not item.video.is_relative_to(self.source_root)
                or video_key(item.video) != item.entry.video_key):
            raise RuntimeError(t("batch.source_changed", path=item.video))

    def _prepare_join(self, item: _Item, *, edit_only: bool, report_path: Path) -> bool:
        assert item.joined and item.joined.plan and item.video
        item.workdir.mkdir(parents=True, exist_ok=True)
        destination = item.video
        manifest_path = item.workdir / "manifest.json"
        if destination.is_symlink() or manifest_path.is_symlink():
            raise ValueError(t("batch.unsafe_output", path=item.workdir))
        descriptor = os.open(item.workdir, os.O_RDONLY)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(t("error.workdir_busy", workdir=item.workdir)) from exc
            manifest = read_job_manifest(item.workdir) or {}
            recorded_video = manifest.get("video") or {}
            if recorded_video and (not isinstance(recorded_video, dict) or recorded_video.get("path") != str(destination)):
                raise ValueError(t("batch.unsafe_output", path=item.workdir))
            saved = manifest.get("source_sequence")
            stage_inputs = StageInputs(item.workdir, destination)
            source_key = stage_inputs.source_key()
            if (isinstance(saved, dict) and saved.get("inputs_key") == item.joined.key
                    and source_key is not None and saved.get("output_key") == source_key):
                return False
            with progress(t("batch.join_preparing"), path=destination):
                assemble_sources(item.joined.plan, destination)
            self._check_source(item)
            manifest["source_sequence"] = {
                **item.joined.to_dict(), "output_key": stage_inputs.source_key(),
            }
            if edit_only:
                manifest.update(schema_version=MANIFEST_SCHEMA_VERSION, video=asdict(probe_video(destination)),
                                workdir=str(item.workdir), output=str(destination), batch_report=str(report_path),
                                batch_html=str(report_path.with_suffix(".html")),
                                edit_only=True)
            atomic_write_json(manifest_path, manifest)
            return True
        finally:
            os.close(descriptor)

    def _preview_joins(self, item: _Item) -> None:
        assert item.joined and item.joined.plan
        directory = item.workdir / "join-previews"
        if directory.is_symlink():
            raise ValueError(t("batch.unsafe_output", path=directory))
        directory.mkdir(parents=True, exist_ok=True)
        previews = render_join_previews(item.joined.plan, directory)
        self._check_source(item)
        for preview in previews:
            preview["path"] = str(directory / preview["path"])
            if detail := preview.get("detail_preview"):
                detail["path"] = str(directory / detail["path"])
        item.join_previews = previews
        item.status = "complete"

    def _produce(self, item: _Item, options: BatchOptions, report_path: Path) -> None:
        assert item.video is not None
        workdir = item.workdir
        if workdir.is_symlink() or any(
            path.is_symlink() and not path.resolve().is_relative_to(workdir) for path in workdir.rglob("*")
        ):
            raise ValueError(t("batch.unsafe_output", path=workdir))
        self._check_source(item)
        if options.preview_joins:
            self._preview_joins(item)
            return
        if item.joined:
            prepared = self._prepare_join(item, edit_only=options.edit_only, report_path=report_path)
            if options.edit_only:
                item.output = str(item.video)
                item.status = "complete" if prepared else "reused"
                return
        manifest = read_job_manifest(workdir) or {}
        status = workdir_status(workdir, qa_settings=self.settings.qa_values())
        same_source = status["video"]["path"] == str(item.video)
        settings = batch_job_settings(self.settings, manifest, self.explicit_fields) if same_source else self.settings
        changes = editable_changes(manifest, {k: getattr(settings, k) for k in self.explicit_fields}) if same_source else set()
        pending = continuation_stages(
            status, changes if same_source else STAGE_ORDER, qa=options.qa, strict=options.qa_strict,
        )

        if pending:
            pipeline = Pipeline(
                item.video, settings, workdir=workdir, batch_report=report_path, expected_manifest=manifest,
            )
            if bgm_source := manifest.get("bgm_source"):
                pipeline.bgm_source = Path(bgm_source)
            start, end = item.entry.start_sec, item.entry.end_sec
            pipeline.run(
                asr_engine=options.asr_engine,
                bgm_file=options.bgm_file,
                no_bgm=options.no_bgm,
                burn=settings.burn_subtitles,
                qa=options.qa,
                qa_strict=options.qa_strict,
                only=pending if same_source else None,
                invalidate_settings_stages=tuple(affected_stages(changes)),
                print_qa=False,
                force_selected=False,
                initial_keep_range=(start, end) if start is not None and end is not None else None,
            )
            self._check_source(item)
            status = workdir_status(workdir, qa_settings=self.settings.qa_values())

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
        html_path = directory / "batch.html"
        for item in items:
            if item.error is None:
                item.editorial = job_editorial(directory, item.workdir)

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
                "batch_html": str(html_path),
                "counts": {status: counts[status] for status in ("pending", "complete", "reused", "failed")},
                "items": [item.to_dict() for item in items],
            }

        if dry_run:
            return summary()

        def checkpoint() -> dict[str, Any]:
            data = summary()
            atomic_write_json(report_path, data)
            write_batch_html(html_path, data)
            return data

        with self._locked_output(directory):
            checkpoint()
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
                    item.editorial = job_editorial(directory, item.workdir)
                if item.error is not None:
                    failed += 1
                    label = path_progress(t("batch.failed"), item.entry.relative_path)
                    LOG.error("%s: %s", label, item.error)
                elif item.narration_status:
                    level = LOG.warning if item.narration_status == NARRATION_OMITTED else LOG.info
                    level("%s", path_progress(narration_status_text(item.narration_status), item.entry.relative_path))
                checkpoint()
        return summary()
