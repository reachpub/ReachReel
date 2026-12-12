"""Orchestrate footage indexing and review independently of the narration pipeline.

A catalog has its own disk artifacts and cache lifecycle across multiple sources.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import shlex
import shutil
import sys
from base64 import b64encode
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from html import escape
from itertools import groupby
from math import isfinite
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter
from urllib.parse import quote

import cv2

from ..core.cache import video_key
from ..core.config import Settings, public_ollama_url
from ..core.progress import count_progress, path_progress, progress
from ..core.util import atomic_write_json, ffmpeg_bin, ffprobe_bin, run, sha1_file, sha1_text
from ..domain.catalog import (
    CATALOG_SCHEMA_VERSION,
    QUALITY_TIERS,
    Catalog,
    CatalogItem,
    CatalogSource,
    Keyframe,
    PickOptions,
    SelectionEntry,
    SelectionResult,
    SemanticSummary,
    UserCuration,
    defect_flags,
    rank_candidates,
    rank_duplicate_groups,
)
from ..engines.vlm import (
    CATALOG_SKIM_VERSION,
    OllamaClient,
    OllamaEndpointError,
    OllamaError,
    rerank_catalog,
    skim_clip,
)
from ..i18n import current_language, t
from ..media.edit_export import CatalogEditClip, write_catalog_edit_bundle
from ..media.inspect import ANALYZER_VERSION, LIVE_PHOTO_MAX_SECONDS, inspect_clip, probe_clip
from ..media.scene_changes import SCENE_CHANGE_VERSION
from ..media.scenes import detect_scenes

LOG = logging.getLogger("reachreel.catalog")
VIDEO_SUFFIXES = {".3gp", ".avi", ".m2ts", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mts",
                  ".ts", ".webm", ".wmv"}
IMAGE_SUFFIXES = {".avif", ".bmp", ".cr2", ".dng", ".gif", ".heic", ".heif", ".jpeg", ".jpg",
                  ".nef", ".png", ".raf", ".raw", ".tif", ".tiff", ".webp"}
LIVE_PHOTO_SUFFIXES = {".dng", ".heic", ".heif", ".jpeg", ".jpg"}
_SELECTION_NAME = re.compile(r"\w[\w.-]{0,79}\Z")
_RERANK_LIMIT = 24

_REVIEW_SCRIPT = """
for (const section of document.querySelectorAll("[data-command]")) {
    const checks = [...section.querySelectorAll("[data-keep-clip]")];
    const button = section.querySelector("button");
    const output = section.querySelector("textarea");
    const status = section.querySelector("[role=status]");
    const update = () => {
        const kept = checks.filter(check => check.checked).map(check => check.value);
        button.disabled = !kept.length;
        output.value = kept.length ? section.dataset.command + " " + kept.join(",") : "";
        status.textContent = "";
    };
    for (const check of checks) check.addEventListener("change", update);
    button.addEventListener("click", async () => {
        try {
            await navigator.clipboard.writeText(output.value);
            status.textContent = button.dataset.copied;
        } catch {
            output.focus();
            output.select();
            status.textContent = button.dataset.selected;
        }
    });
    update();
}
"""


def _relative(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (not path.parts or path.is_absolute() or PureWindowsPath(value).drive
            or "\\" in value or "\0" in value or ".." in path.parts):
        raise ValueError(f"Unsafe relative path: {value!r}")
    return path


def _catalog_path(root: Path, relative: str) -> Path:
    path = root / _relative(relative)
    if path.resolve() != path:
        raise ValueError(f"Catalog path passes through a symbolic link: {relative}")
    return path


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as file:
            temp = Path(file.name)
            file.write(data)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _selection_key(item: CatalogItem | SelectionEntry) -> tuple[str, str, float | None, float | None]:
    if isinstance(item, CatalogItem):
        return item.source.relative_path, item.video_key, *item.span
    return item.relative_path, item.video_key, item.start_sec, item.end_sec


def selection_clip_id(entry: SelectionEntry) -> str:
    return sha1_text(json.dumps(_selection_key(entry)))


def _validate_bounds(relative: str, start: float | None, end: float | None) -> None:
    if ((start is None) != (end is None)
            or (start is not None and (not isfinite(start) or not isfinite(end) or not 0 <= start < end))):
        raise ValueError(f"Invalid source bounds for {relative}.")


def _scan_status(
    label: str, done: int, total: int, failed: int = 0, path: Path | str | None = None,
) -> str:
    message = count_progress(label, done, total)
    if failed:
        message = t("progress.failed", message=message, failed=failed)
    return path_progress(message, path) if path is not None else message


@dataclass
class Inventory:
    videos: list[Path]
    live_stems: set[tuple[Path, str]]
    images_skipped: int = 0
    other_files_skipped: int = 0
    unsafe_paths_skipped: int = 0
    discovery_seconds: float = 0.0

    def summary(self) -> str:
        return t("catalog.discovery", videos=len(self.videos), images=self.images_skipped)


class SourceRelinker:
    """Resolve saved catalog identities within one explicitly selected source tree."""

    def __init__(self, root: Path, catalog_dir: Path) -> None:
        self.root = root
        self.catalog_dir = catalog_dir
        self._candidates: list[Path] | None = None
        self._fingerprints: dict[Path, str] = {}

    def _matches(self, path: Path, fingerprint: str, size: int | None) -> bool:
        try:
            if not path.is_relative_to(self.root) or not path.is_file() or path.resolve() != path:
                return False
            if size is not None and path.stat().st_size != size:
                return False
            if path not in self._fingerprints:
                self._fingerprints[path] = video_key(path)
            return self._fingerprints[path] == fingerprint
        except OSError:
            return False

    def resolve(self, relative: str, fingerprint: str, *, size: int | None = None) -> Path:
        if not self.root.is_dir():
            raise FileNotFoundError(t("catalog.source_offline", path=self.root))
        candidate = self.root / _relative(relative)
        try:
            path = candidate.resolve()
        except (OSError, RuntimeError):
            path = None
        if path is not None and self._matches(path, fingerprint, size):
            return path
        if self._candidates is None:
            self._candidates = CatalogPipeline.discover(self.root, self.catalog_dir, skip_jobs=True).videos
        for candidate in self._candidates:
            if self._matches(candidate, fingerprint, size):
                return candidate
        raise FileNotFoundError(t("catalog.relink_failed", relative=relative, root=self.root))


class CatalogPipeline:
    def __init__(self, directory: Path, settings: Settings) -> None:
        self.directory = directory.expanduser().resolve()
        self.settings = settings

    @contextmanager
    def _write_lock(self) -> Iterator[None]:
        path = _catalog_path(self.directory, ".reachreel.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"The catalog is being updated: {self.directory}") from exc
            yield

    @staticmethod
    def discover(source: Path, destination: Path, *, skip_jobs: bool = True) -> Inventory:
        started = perf_counter()
        if not source.is_dir():
            raise ValueError(f"Source directory does not exist: {source}")
        if source == destination:
            raise ValueError("The catalog directory must differ from the source directory.")
        inventory = Inventory([], set())

        def unreadable(error: OSError) -> None:
            LOG.warning("Could not read a source directory: %s", error)
            inventory.unsafe_paths_skipped += 1

        with progress(t("progress.scan_discovery"), path=source):
            for parent, directories, names in os.walk(source, onerror=unreadable):
                base = Path(parent)
                safe_dirs = []
                for name in sorted(directories):
                    path = base / name
                    if name.startswith(".") or path == destination:
                        continue
                    if path.is_symlink() or not path.resolve().is_relative_to(source):
                        inventory.unsafe_paths_skipped += 1
                        continue
                    if skip_jobs and ((path / "batch.json").is_file() or (
                        (path / "manifest.json").is_file() and (path / "scenes.json").is_file()
                    )):
                        continue
                    safe_dirs.append(name)
                directories[:] = safe_dirs
                for name in sorted(names):
                    if name.startswith("."):
                        continue
                    path = base / name
                    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(source):
                        inventory.unsafe_paths_skipped += 1
                        continue
                    try:
                        _relative(path.relative_to(source).as_posix())
                    except ValueError:
                        inventory.unsafe_paths_skipped += 1
                        continue
                    suffix = path.suffix.lower()
                    if suffix in VIDEO_SUFFIXES:
                        inventory.videos.append(path)
                    elif suffix in IMAGE_SUFFIXES:
                        inventory.images_skipped += 1
                        if suffix in LIVE_PHOTO_SUFFIXES:
                            inventory.live_stems.add((path.parent, path.stem.casefold()))
                    else:
                        inventory.other_files_skipped += 1
        inventory.videos.sort()
        inventory.discovery_seconds = perf_counter() - started
        return inventory

    def load(self) -> Catalog:
        path = _catalog_path(self.directory, "catalog.json")
        try:
            catalog = Catalog.from_dict(json.loads(path.read_text(encoding="utf-8")))
            for item in catalog.items:
                _relative(item.source.relative_path)
                _validate_bounds(item.source.relative_path, *item.span)
                for frame in item.keyframes:
                    self._thumbnail_path(frame)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid catalog at {path}: {exc}") from exc
        return catalog

    def _thumbnail_path(self, frame: Keyframe) -> Path:
        relative = _relative(frame.path)
        if relative.parts[0] != "thumbs" or relative.suffix.lower() != ".jpg" or not isfinite(frame.time_sec):
            raise ValueError(f"Invalid thumbnail path: {frame.path}")
        return _catalog_path(self.directory, frame.path)

    def _tier0_settings(self, split_seconds: float | None) -> str:
        tools = [run([binary, "-version"], timeout=10).stdout.partition("\n")[0]
                 for binary in (ffmpeg_bin(), ffprobe_bin())]
        split = (split_seconds, self.settings.shot_sensitivity, SCENE_CHANGE_VERSION) if split_seconds else None
        return sha1_text(json.dumps([ANALYZER_VERSION, split, cv2.__version__, *tools]))

    def _inspect_source(
        self, path: Path, source: CatalogSource, key: str, split_seconds: float | None,
        settings_key: str, paired: bool,
    ) -> list[CatalogItem]:
        info, captured_at = probe_clip(path)
        duration = info.duration
        spans = [(0.0, duration)]
        if split_seconds and duration > split_seconds:
            scenes = detect_scenes(path, duration, threshold=self.settings.shot_sensitivity,
                                   max_len=max(split_seconds, duration / 160))
            spans = [(scene.start, scene.end) for scene in scenes]
        results = []
        for index, (start, end) in enumerate(spans):
            inspection = inspect_clip(path, info, start, end)
            thumbnails = []
            for number, (time, jpeg) in enumerate(inspection.thumbnails, 1):
                prefix = f"{settings_key}_" + (f"s{index + 1:03d}_" if len(spans) > 1 else "")
                relative = f"thumbs/{key}/{prefix}{number:02d}_{time:.3f}s.jpg"
                frame = Keyframe(time, relative)
                _atomic_bytes(self._thumbnail_path(frame), jpeg)
                thumbnails.append(frame)
            technical = inspection.technical
            technical.cache_key = settings_key
            if paired and duration <= LIVE_PHOTO_MAX_SECONDS:
                technical.flags.append("live_photo_companion")
            metadata = replace(
                source, captured_at=captured_at, start_sec=start if len(spans) > 1 else None,
                end_sec=end if len(spans) > 1 else None,
            )
            results.append(CatalogItem(key, metadata, technical, thumbnails))
        return results

    def _semantic_key(self, item: CatalogItem) -> str:
        files = [sha1_file(self._thumbnail_path(frame)) for frame in item.keyframes]
        settings = self.settings
        return sha1_text(json.dumps([
            item.video_key, item.span, CATALOG_SKIM_VERSION, settings.vision_model,
            settings.content_language, public_ollama_url(settings.ollama_url), files,
        ]))

    def scan(
        self, source: Path, *, tier0_only: bool = False, include_live_photos: bool = False,
        split_seconds: float | None = None, force: bool = False, inventory: Inventory | None = None,
    ) -> Catalog:
        source = source.expanduser().resolve()
        if source == self.directory:
            raise ValueError("The catalog directory must differ from the source directory.")
        inventory = inventory or self.discover(source, self.directory)
        with self._write_lock():
            return self._scan(source, inventory, tier0_only=tier0_only, include_live_photos=include_live_photos,
                              split_seconds=split_seconds, force=force)

    def _scan(
        self, source: Path, inventory: Inventory, *, tier0_only: bool, include_live_photos: bool,
        split_seconds: float | None, force: bool,
    ) -> Catalog:
        started = perf_counter()
        catalog_path = _catalog_path(self.directory, "catalog.json")
        _catalog_path(self.directory, "review.html")
        original_revision = sha1_file(catalog_path) if catalog_path.is_file() else None
        old = self.load() if catalog_path.exists() else None
        if old and old.source_root != str(source):
            raise ValueError("The destination already indexes a different source. Choose a different --workspace.")
        now = datetime.now(UTC).isoformat(timespec="seconds")
        tier0_settings = self._tier0_settings(split_seconds)
        previous: dict[tuple[str, str], list[CatalogItem]] = defaultdict(list)
        curation: dict[tuple[str, tuple[float | None, float | None]], UserCuration] = {}
        semantics: dict[str, SemanticSummary] = {}
        for item in old.items if old else []:
            if not item.tier0_technical.cache_key:
                item.tier0_technical.cache_key = old.tier0_settings
            previous[item.video_key, item.source.relative_path].append(item)
            curation[item.source.relative_path, item.span] = item.user_curation
            if summary := item.tier1_semantic:
                semantics[summary.cache_key] = summary

        summary = {
            "videos": len(inventory.videos), "images_skipped": inventory.images_skipped,
            "other_files_skipped": inventory.other_files_skipped, "unsafe_paths_skipped": inventory.unsafe_paths_skipped,
            "live_photo_companions": 0, "failed": 0, "tier1_failures": 0,
            "tier0_cache_hits": 0, "tier1_cache_hits": 0,
        }
        video_elapsed: dict[str, float] = defaultdict(float)

        @contextmanager
        def time_video(relative_path: str) -> Iterator[None]:
            start = perf_counter()
            try:
                yield
            finally:
                video_elapsed[relative_path] += perf_counter() - start

        items = []
        observed: dict[str, list[CatalogItem]] = {}
        # Serial probing/decoding keeps external storage I/O bounded.
        identities: Counter[str] = Counter()
        sources = []
        total = len(inventory.videos)
        fingerprints = t("progress.scan_fingerprints")
        with progress(_scan_status(fingerprints, 0, total)) as report:
            for done, path in enumerate(inventory.videos):
                report(_scan_status(fingerprints, done, total, summary["failed"], path.relative_to(source)))
                relative = path.relative_to(source).as_posix()
                with time_video(relative):
                    try:
                        if path.is_symlink() or not path.resolve(strict=True).is_relative_to(source):
                            raise ValueError("Source path escapes the catalog source directory.")
                        identity = video_key(path)
                        stat = path.stat()
                    except (OSError, ValueError) as exc:
                        summary["failed"] += 1
                        LOG.warning("Could not read %s: %s", relative, exc)
                        items.extend(item for (_, old_path), rows in previous.items() if old_path == relative for item in rows)
                        continue
                    identities[identity] += 1
                    sources.append((path, identity, CatalogSource(path.name, relative, stat.st_size, stat.st_mtime_ns)))
            if total:
                report(_scan_status(fingerprints, total, total, summary["failed"]))

        by_key: dict[str, list[list[CatalogItem]]] = defaultdict(list)
        for key, rows in previous.items():
            by_key[key[0]].append(rows)

        live_count = 0
        technical_label = t("progress.scan_technical")
        unreadable = summary["failed"]
        with progress(_scan_status(technical_label, unreadable, total, unreadable)) as report:
            for done, (path, key, metadata) in enumerate(sources, start=unreadable):
                report(_scan_status(technical_label, done, total, summary["failed"], metadata.relative_path))
                relative = metadata.relative_path
                with time_video(relative):
                    paired = (path.parent, path.stem.casefold()) in inventory.live_stems
                    matches = by_key.get(key, [])
                    saved = previous.get((key, relative)) or (matches[0] if matches else [])
                    renamed = (len(matches) == 1 and identities[key] == 1 and
                               matches[0][0].source.relative_path != relative)
                    reusable = observed.get(key)
                    if (reusable is None and not force and saved
                            and all(item.tier0_technical.analyzer_version == ANALYZER_VERSION and item.keyframes
                                    and item.tier0_technical.cache_key == tier0_settings
                                    and all(self._thumbnail_path(frame).is_file() for frame in item.keyframes)
                                    for item in saved)):
                        reusable = saved
                    try:
                        if reusable is None:
                            rows = self._inspect_source(path, metadata, key, split_seconds, tier0_settings, paired)
                            observed[key] = rows
                        else:
                            summary["tier0_cache_hits"] += 1
                            rows = reusable
                    except (OSError, RuntimeError, ValueError) as exc:
                        summary["failed"] += 1
                        LOG.warning("Could not inspect %s: %s", relative, exc)
                        rows = saved
                    if not rows:
                        continue
                    full_duration = rows[-1].source.end_sec or rows[0].tier0_technical.duration
                    live = paired and full_duration <= LIVE_PHOTO_MAX_SECONDS
                    live_count += int(live)
                    saved_spans = {item.span: item for item in saved}
                    for row in rows:
                        new_source = replace(metadata, captured_at=row.source.captured_at,
                                             start_sec=row.source.start_sec, end_sec=row.source.end_sec)
                        technical = replace(row.tier0_technical, flags=["live_photo_companion"] if live else [])
                        technical.flags = defect_flags(technical)
                        prior = saved_spans.get(row.span)
                        if prior is not None and (renamed or prior.source.relative_path == relative):
                            edits = prior.user_curation
                        else:
                            edits = curation.get((relative, row.span), UserCuration())
                        items.append(replace(row, source=new_source, tier0_technical=technical, user_curation=edits,
                                             tier1_semantic=prior.tier1_semantic if prior else None))
            if sources:
                report(_scan_status(technical_label, total, total, summary["failed"]))

        with progress(t("progress.scan_duplicates"), path=source):
            rank_duplicate_groups(items)
        if not tier0_only:
            client = OllamaClient(self.settings.ollama_url, self.settings.vision_model, timeout=60)
            attempted: dict[str, SemanticSummary] = {}
            unavailable = False
            semantic = t("progress.scan_semantic")
            total = len({item.source.relative_path for item in items})
            failed_videos = 0
            with progress(_scan_status(semantic, 0, total)) as report:
                groups = groupby(items, key=lambda item: item.source.relative_path)
                for done, (relative, clips) in enumerate(groups):
                    report(_scan_status(semantic, done, total, failed_videos, relative))
                    prior_failures = summary["tier1_failures"]
                    with time_video(relative):
                        for item in clips:
                            flags = set(item.tier0_technical.flags)
                            if flags & {"too_short", "black_or_covered"} or ("live_photo_companion" in flags and not include_live_photos):
                                continue
                            if not all(self._thumbnail_path(frame).is_file() for frame in item.keyframes):
                                summary["tier1_failures"] += 1
                                continue
                            key = self._semantic_key(item)
                            prior = semantics.get(key)
                            cached = attempted.get(key) or (prior if not force else None)
                            item.tier1_semantic = cached or prior
                            if cached is not None:
                                summary["tier1_cache_hits"] += 1
                                continue
                            if unavailable:
                                summary["tier1_failures"] += 1
                                continue
                            try:
                                skim = skim_clip(client, [self._thumbnail_path(frame) for frame in item.keyframes],
                                                 language=self.settings.content_language)
                            except (OllamaError, ValueError, OSError) as exc:
                                summary["tier1_failures"] += 1
                                unavailable = isinstance(exc, OllamaEndpointError)
                                LOG.warning("Catalog skim unavailable for %s (%s).",
                                            item.source.relative_path, type(exc).__name__)
                                continue
                            skim.cache_key = key
                            attempted[key] = item.tier1_semantic = skim
                    failed_videos += int(summary["tier1_failures"] > prior_failures)
                if total:
                    report(_scan_status(semantic, total, total, failed_videos))
        summary["live_photo_companions"] = live_count
        summary["items"] = len(items)
        summary["tier1_indexed"] = sum(item.tier1_semantic is not None for item in items)
        volume = next((ancestor for ancestor in (source, *source.parents) if ancestor.is_mount()), source.anchor)
        catalog = Catalog(
            CATALOG_SCHEMA_VERSION, old.created_at if old else now, now, str(source), str(volume),
            summary, items, tier0_settings, include_live_photos,
        )
        current_revision = sha1_file(catalog_path) if catalog_path.is_file() else None
        if current_revision != original_revision:
            raise RuntimeError("The catalog changed during the scan. Rerun it to keep the latest curation.")
        catalog.summary["video_elapsed_seconds"] = {
            path: round(seconds, 6) for path, seconds in video_elapsed.items()
        }
        catalog.summary["elapsed_seconds"] = round(inventory.discovery_seconds + (perf_counter() - started), 6)
        with progress(t("progress.scan_saving"), path=self.directory):
            atomic_write_json(catalog_path, asdict(catalog))
            self.write_review(catalog)
        LOG.info("%s", path_progress(t("progress.scan_done"), self.directory))
        return catalog

    def pick(
        self, options: PickOptions, *, name: str, source_root: Path | None = None,
        symlink_to: Path | None = None, copy_to: Path | None = None,
        export_edit: Path | None = None, video_format: str = "mp4",
    ) -> dict:
        self._selection_path(name)
        if not _catalog_path(self.directory, "catalog.json").is_file():
            raise FileNotFoundError(f"No catalog.json in {self.directory}. Run reachreel scan first.")
        with self._write_lock():
            return self._pick(options, name=name, source_root=source_root, symlink_to=symlink_to,
                              copy_to=copy_to, export_edit=export_edit, video_format=video_format)

    def _pick(
        self, options: PickOptions, *, name: str, source_root: Path | None,
        symlink_to: Path | None, copy_to: Path | None, export_edit: Path | None, video_format: str,
    ) -> dict:
        catalog = self.load()
        selection_path = self._selection_path(name)
        _catalog_path(self.directory, "review.html")
        selection, picked = self._build_selection(catalog, options, name)
        handoff = {}
        if symlink_to is not None or copy_to is not None or export_edit is not None:
            handoff = self._handoff(
                catalog, picked, source_root, symlink_to, copy_to, export_edit, video_format
            )
        atomic_write_json(selection_path, asdict(selection))
        review = self.write_review(catalog)
        return {"ok": True, "output": str(selection_path), "review": str(review),
                "count": len(selection.items), "reranked": selection.filters["reranked"], "handoff": handoff}

    def preview_pick(
        self, options: PickOptions, *, name: str, source_root: Path,
    ) -> tuple[Path, list[SelectionEntry]] | None:
        """Apply pick filters to the saved scan without writing a selection or calling a model."""
        if not _catalog_path(self.directory, "catalog.json").is_file():
            return None
        catalog = self.load()
        if Path(catalog.source_root).resolve() != source_root:
            return None
        selection, _ = self._build_selection(catalog, replace(options, rerank=False), name)
        return self._selection_path(name), selection.items

    def _build_selection(
        self, catalog: Catalog, options: PickOptions, name: str,
    ) -> tuple[SelectionResult, list[CatalogItem]]:
        ranked, reranked = self._pick_ranked(catalog, options)
        ranked = ranked[:options.top]
        selection = SelectionResult(
            schema_version=CATALOG_SCHEMA_VERSION, name=name,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
            filters={**asdict(options), "reranked": reranked},
            items=[SelectionEntry(item.video_key, item.source.relative_path, item.title, reason, *item.span)
                   for item, reason in ranked],
        )
        return selection, [item for item, _ in ranked]

    def _pick_ranked(self, catalog: Catalog, options: PickOptions) -> tuple[list[tuple[CatalogItem, str]], bool]:
        candidates = rank_candidates(catalog, options)
        ranked = [
            (item, t("catalog.match_theme", theme=options.theme) if score else
             item.tier1_semantic.aesthetic_note if item.tier1_semantic and item.tier1_semantic.aesthetic_note
             else t("catalog.match_filters"))
            for item, score in candidates
        ]
        if not options.rerank or not ranked:
            return ranked, False
        shortlist = ranked[:_RERANK_LIMIT]
        client = OllamaClient(self.settings.ollama_url, self.settings.llm_model, timeout=60)
        try:
            scores = rerank_catalog(client, [item for item, _ in shortlist], theme=options.theme,
                                    language=self.settings.content_language)
        except (OllamaError, ValueError) as exc:
            LOG.warning("Catalog reranking unavailable (%s); using the original filters.", type(exc).__name__)
            return [(item, reason) for (item, reason), (_, score) in zip(ranked, candidates, strict=True)
                    if not options.theme or score], False
        indices = sorted(scores, key=lambda index: (-scores[index][0], index))
        refined = [(shortlist[index - 1][0], scores[index][1]) for index in indices
                   if not options.theme or scores[index][0] > 0]
        remainder = [entry for entry, (_, score) in zip(ranked[_RERANK_LIMIT:], candidates[_RERANK_LIMIT:], strict=True)
                     if not options.theme or score]
        return refined + remainder, True

    def _handoff_target(self, destination: Path, source_root: Path) -> Path:
        destination = destination.expanduser()
        if destination.is_symlink():
            raise ValueError(f"Handoff destination is a symbolic link: {destination}")
        destination = destination.resolve()
        if (source_root.is_relative_to(destination) or destination.is_relative_to(source_root)
                or self.directory.is_relative_to(destination)):
            raise ValueError(f"Handoff destination overlaps the source or catalog root: {destination}")
        if destination.is_relative_to(self.directory):
            relative = destination.relative_to(self.directory)
            if relative.parts[0] in {"thumbs", "selections", "catalog.json", "review.html", ".reachreel.lock"}:
                raise ValueError(f"Handoff destination overlaps a catalog artifact: {destination}")
        if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
            raise FileExistsError(f"Handoff destination must be a new or empty directory: {destination}")
        return destination

    def _relink(self, root: Path, selected: list[CatalogItem]) -> dict[str, Path]:
        linked = {}
        relinker = SourceRelinker(root, self.directory)
        for item in selected:
            relative = item.source.relative_path
            if relative in linked:
                continue
            linked[relative] = relinker.resolve(relative, item.video_key, size=item.source.size_bytes)
        return linked

    def _handoff(
        self, catalog: Catalog, selected: list[CatalogItem], source_root: Path | None,
        symlink_to: Path | None, copy_to: Path | None, export_edit: Path | None, video_format: str,
    ) -> dict[str, str]:
        if not selected:
            raise ValueError("There are no selected clips to hand off.")
        root = (source_root or Path(catalog.source_root)).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Source directory is offline: {root}. Pass --source-root to relink it.")
        folder = self._handoff_target(symlink_to or copy_to, root) if symlink_to or copy_to else None
        edit = self._handoff_target(export_edit, root) if export_edit is not None else None
        if folder and edit and (folder.is_relative_to(edit) or edit.is_relative_to(folder)):
            raise ValueError("Folder handoff and editing bundle destinations must not overlap.")
        linked = self._relink(root, selected)
        targets = {"symlink_to" if symlink_to is not None else "copy_to": folder, "export_edit": edit}
        with ExitStack() as resources:
            staged: list[tuple[Path, Path, bool]] = []
            for kind, destination in targets.items():
                if destination is None:
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                temp = resources.enter_context(TemporaryDirectory(
                    dir=destination.parent, prefix=".reachreel-handoff-"
                ))
                staging = Path(temp) / "bundle"
                staging.mkdir()
                staged.append((staging, destination, destination.is_dir()))
                if kind == "export_edit":
                    clips = [
                        CatalogEditClip(linked[item.source.relative_path], *item.span, source_name=item.source.filename)
                        for item in selected
                    ]
                    write_catalog_edit_bundle(staging, destination=destination, clips=clips,
                                              settings=self.settings, video_format=video_format)
                    continue
                for relative, path in linked.items():
                    target = staging / _relative(relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.exists() or target.is_symlink():
                        raise FileExistsError(f"Conflicting handoff filename: {relative}")
                    if symlink_to is not None:
                        target.symlink_to(path)
                    else:
                        shutil.copy2(path, target)
            published = []
            try:
                for staging, destination, existed in staged:
                    staging.rename(destination)
                    published.append((staging, destination, existed))
            except OSError:
                for staging, destination, existed in reversed(published):
                    destination.rename(staging)
                    if existed:
                        destination.mkdir()
                raise
        return {kind: str(destination) for kind, destination in targets.items() if destination is not None}

    def _selection_path(self, name: str) -> Path:
        if not _SELECTION_NAME.fullmatch(name):
            raise ValueError("Selection names must use letters, digits, underscores, dots, or hyphens.")
        return _catalog_path(self.directory, f"selections/{name}.json")

    def load_selection(self, name: str) -> SelectionResult:
        path = self._selection_path(name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["schema_version"] != CATALOG_SCHEMA_VERSION or data["name"] != name:
                raise ValueError("Selection name or version does not match.")
            entries = [SelectionEntry(**entry) for entry in data["items"]]
            keys = set()
            for entry in entries:
                _relative(entry.relative_path)
                _validate_bounds(entry.relative_path, entry.start_sec, entry.end_sec)
                key = _selection_key(entry)
                if not isinstance(entry.video_key, str) or not entry.video_key or key in keys:
                    raise ValueError(f"Invalid or repeated selection entry: {entry.relative_path}.")
                keys.add(key)
            return SelectionResult(**{**data, "items": entries})
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid selection at {path}: {exc}") from exc

    def _selection_views(self) -> list[SelectionResult]:
        directory = _catalog_path(self.directory, "selections")
        views = []
        for path in sorted(directory.glob("*.json")):
            if not _SELECTION_NAME.fullmatch(path.stem):
                continue
            try:
                views.append(self.load_selection(path.stem))
            except (OSError, ValueError):
                LOG.warning("Could not read the saved selection %s.", path.name)
        return views

    def write_review(self, catalog: Catalog) -> Path:
        groups = Counter(item.tier0_technical.duplicate_group for item in catalog.items)
        ordered = sorted(catalog.items, key=lambda item: (
            item.tier0_technical.duplicate_group or "~", item.tier0_technical.group_rank or 0,
            item.source.relative_path, item.source.start_sec or 0,
        ))
        source_root = Path(catalog.source_root).resolve()
        cards = {_selection_key(item): self._review_card(item, groups[item.tier0_technical.duplicate_group],
                                                        source_root)
                 for item in ordered}
        sections = []
        links = []
        for index, view in enumerate(self._selection_views(), 1):
            section_id, label = f"selection-{index}", escape(view.name)
            links.append(f'<li><a href="#{section_id}">{label}</a></li>')
            picked = []
            for item in view.items:
                card = cards.get(_selection_key(item))
                if card is None:
                    card = f'<article><h2>{escape(item.title)}</h2><p>{escape(item.relative_path)}</p></article>'
                reason = escape(item.selection_reason)
                checkbox = (f'<label><input type="checkbox" checked data-keep-clip value="{selection_clip_id(item)}">'
                            f'{escape(t("catalog.review_keep"))}</label>')
                picked.append(card.removesuffix("</article>") + f'<p class="muted">{reason}</p>{checkbox}</article>')
            count = escape(t("catalog.selection_count", count=len(picked)))
            controls = ""
            command_attr = ""
            if picked:
                args = [sys.executable, "-m", "reachreel", "make", str(self._selection_path(view.name))]
                if self.directory.parent.name == "catalogs":
                    args.extend(("--workspace", str(self.directory.parent.parent)))
                command = shlex.join([*args, "--keep-clips"])
                command_attr = f' data-command="{escape(command)}"'
                controls = (
                    f'<div class="review-controls"><p>{escape(t("catalog.review_hint"))}</p>'
                    f'<button type="button" data-copied="{escape(t("catalog.review_copied"))}" '
                    f'data-selected="{escape(t("catalog.review_selected"))}">{escape(t("catalog.review_copy"))}</button>'
                    f'<textarea readonly rows="3" aria-label="{escape(t("catalog.review_command"))}"></textarea>'
                    '<p role="status"></p></div>'
                )
            sections.append(f'<section id="{section_id}"{command_attr}><h2>{label} · {count}</h2>{controls}'
                            f'<div class="gallery">{"".join(picked)}</div></section>')
        title = escape(t("catalog.review_title"))
        source = escape(catalog.source_root)
        script_hash = b64encode(sha256(_REVIEW_SCRIPT.encode("utf-8")).digest()).decode("ascii")
        document = f"""<!doctype html>
<html lang="{current_language()}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; media-src file:;
style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'">
<title>{title}</title><style>
body{{background:#16191d;color:#eceff4;font:16px/1.45 system-ui,sans-serif;max-width:1440px;margin:2rem auto;padding:0 1.25rem}}
h1,h2,p{{overflow-wrap:anywhere}} h2{{font-size:1.2rem;margin:.2rem 0}} a{{color:#b4d8ff}}
.gallery{{display:grid;gap:1rem;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr))}}
article{{border:1px solid #505a66;border-radius:.65rem;padding:1rem;background:#222830}}
figure{{margin:.2rem 0}} figcaption,.muted{{color:#bec9d7;font-size:.9rem}}
.frames{{display:grid;gap:.35rem;grid-template-columns:repeat(3,minmax(0,1fr))}}
img{{width:100%;height:110px;object-fit:contain;background:#101319}}
video{{display:block;width:100%;max-height:360px;aspect-ratio:16/9;object-fit:contain;background:#101319;border-radius:.35rem}}
.playback{{margin:.6rem 0}}
.badge{{display:inline-block;background:#37475a;border-radius:.25rem;padding:.15rem .35rem;margin:0 .25rem .25rem 0}}
section{{margin-bottom:2rem}} .review-controls{{margin-bottom:1rem}} button{{font:inherit;padding:.35rem .65rem}}
textarea{{display:block;width:100%;box-sizing:border-box;margin-top:.5rem}}
</style></head><body><header><h1>{title}</h1><p>{source}</p></header>
<nav><ul>{''.join(links)}</ul></nav>
<main>{''.join(sections)}<section><h2>{escape(t("catalog.all_clips"))}</h2>
<div class="gallery">{''.join(cards.values())}</div></section></main><script>{_REVIEW_SCRIPT}</script></body></html>"""
        path = _catalog_path(self.directory, "review.html")
        _atomic_bytes(path, document.encode("utf-8"))
        return path

    def _review_card(self, item: CatalogItem, group_size: int, source_root: Path) -> str:
        metrics = item.tier0_technical
        semantic = item.tier1_semantic
        title, relative = escape(item.title), escape(item.source.relative_path)
        images = []
        for frame in item.keyframes:
            self._thumbnail_path(frame)
            url = quote(frame.path, safe="/")
            images.append(f'<figure><a href="{url}"><img loading="lazy" src="{url}" alt="{title}"></a>'
                          f"<figcaption>{frame.time_sec:.2f}s</figcaption></figure>")
        tags = [t(f"catalog.{flag}") for flag in metrics.flags]
        if metrics.duplicate_group:
            tags.append(t("catalog.group_rank", group=metrics.duplicate_group, rank=metrics.group_rank, total=group_size))
        if semantic:
            tags.append(t(f"catalog.tier_{semantic.quality_tier}"))
        if decision := item.user_curation.decision:
            label = t(f"catalog.tier_{decision}") if decision in QUALITY_TIERS else decision
            tags.append(t("catalog.curation_decision", decision=label))
        badges = "".join(f'<span class="badge">{escape(tag)}</span>' for tag in [*tags, *item.tags])
        description = escape(semantic.description if semantic else "")
        note = escape(item.user_curation.note or (semantic.aesthetic_note if semantic else ""))
        bounds = "" if item.source.start_sec is None else f" · {item.source.start_sec:.2f}–{item.source.end_sec:.2f}s"
        facts = t("catalog.metrics", duration=f"{metrics.duration:.2f}", width=metrics.width, height=metrics.height,
                  sharpness=metrics.sharpness, shake=metrics.shake)
        playback = ""
        try:
            source = _catalog_path(source_root, item.source.relative_path)
            if source.is_file():
                uri = source.as_uri()
                if item.source.start_sec is not None:
                    uri += f"#t={item.source.start_sec},{item.source.end_sec}"
                label = escape(t("catalog.review_play", title=item.title))
                frame = item.keyframes[len(item.keyframes) // 2] if item.keyframes else None
                poster = f' poster="{quote(frame.path, safe="/")}"' if frame else ""
                playback = (f'<div class="playback"><video controls preload="none" playsinline{poster} '
                            f'aria-label="{label}" src="{escape(uri)}"></video>'
                            f'<a href="{escape(uri)}">{escape(t("catalog.review_open_source"))}</a></div>')
        except (OSError, RuntimeError, ValueError):
            pass
        return (f'<article><h2>{title}</h2><p class="muted">{relative}{bounds}</p>{playback}'
                f'<div class="frames">{"".join(images)}</div><p class="muted">{escape(facts)}</p>'
                f'<div>{badges}</div><p>{description}</p><p>{note}</p></article>')
