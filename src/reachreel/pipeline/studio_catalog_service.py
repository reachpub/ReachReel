"""Managed Studio footage, deterministic picks and materialization of confirmed groups."""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..core.cache import video_key
from ..core.util import atomic_write_json, read_json, sha1_file
from ..domain.catalog import CatalogItem, PickOptions, continuous_takes, rank_candidates
from ..i18n import t
from ..prompts import load_prompt
from .context import ContextError, load_settings, studio_source, validate_job_paths


def collection_path(root: Path, key: str) -> Path:
    wd = root / (".catalog-" + key)
    if not re.fullmatch("[a-f0-9]{32}", key) or wd.resolve() != wd or not wd.is_dir():
        raise ValueError(t("studio_create.cat_missing"))
    validate_job_paths(wd, "source", "index", "index/catalog.json", "events.jsonl", "collection.json")
    for name in ("source", "index", "index/catalog.json", "events.jsonl", "collection.json"):
        if (wd / name).is_symlink():
            raise ValueError(t("error.studio_path_escape"))
    return wd


def _collection(workdir: str) -> Path:
    wd = Path(workdir)
    if collection_path(wd.parent, wd.name.removeprefix(".catalog-")) != wd:
        raise ValueError(t("error.studio_path_escape"))
    return wd


def _local(settings: Any) -> None:
    url = urlsplit(settings.ollama_url)
    if url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(t("studio_create.chat_local"))


def scan(workdir: str, basic: bool) -> dict:
    from .catalog import CatalogPipeline

    wd = _collection(workdir)
    settings, _ = load_settings()
    if not basic:
        _local(settings)
    catalog = CatalogPipeline(wd / "index", settings).scan(wd / "source", tier0_only=basic)
    if not catalog.items:
        raise ValueError(t("studio_create.cat_empty"))
    return {"ok": True, "summary": catalog.summary}


def _load(wd: Path, revision: str | None):
    from .catalog import CatalogPipeline

    index = wd / "index"
    path = index / "catalog.json"
    digest = sha1_file(path)
    if revision is not None and revision != digest:
        raise ValueError(t("studio_create.cat_stale"))
    catalog = CatalogPipeline(index, load_settings()[0]).load()
    if catalog.source_root != str(wd / "source") or sha1_file(path) != digest:
        raise ValueError(t("studio_create.cat_stale"))
    return catalog, digest


def _source(wd: Path, item: CatalogItem) -> Path:
    parts = Path(item.source.relative_path).parts
    if len(parts) != 2 or not re.fullmatch(r"[0-9]{1,8}", parts[0]):
        raise ValueError(t("error.studio_path_escape"))
    path = wd / "source" / parts[0] / studio_source(wd, parts[1]).name
    if path.resolve() != path or not path.is_file():
        raise ValueError(t("error.studio_path_escape"))
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (item.source.size_bytes, item.source.mtime_ns):
        raise ValueError(t("studio_create.cat_stale"))
    return path


def _selection(items: list[CatalogItem], selection: list[int]) -> list[CatalogItem]:
    if len(set(selection)) != len(selection) or any(i < 0 or i >= len(items) for i in selection):
        raise ValueError(t("studio_create.cat_stale"))
    return [items[i] for i in selection]


def _trimmed(items: list[CatalogItem], selection: list[int], trims: list[dict]) -> list[CatalogItem]:
    # Legacy trims identify a unique source. Split clips also identify their slot in the edit.
    if any(index < 0 or index >= len(items) for index in selection):
        raise ValueError(t("studio_create.cat_stale"))
    picked = [items[index] for index in selection]
    positions = {}
    for position, index in enumerate(selection):
        positions.setdefault(index, []).append(position)
    by_position = {}
    for trim in trims:
        index = trim["index"]
        position = trim.get("position")
        if position is None and len(positions.get(index, [])) == 1:
            position = positions[index][0]
        if (position is None or position >= len(selection) or selection[position] != index
                or position in by_position):
            raise ValueError(t("studio_create.cat_stale"))
        by_position[position] = trim
    for slots in positions.values():
        if len(slots) < 2:
            continue
        if any(slot not in by_position for slot in slots):
            raise ValueError(t("studio_create.cat_stale"))
        ranges = sorted((by_position[slot]["start"], by_position[slot]["end"]) for slot in slots)
        if any(left[1] > right[0] for left, right in pairwise(ranges)):
            raise ValueError(t("studio_create.cat_trim_invalid"))
    for position, trim in by_position.items():
        item = picked[position]
        start, end = trim["start"], trim["end"]
        lower = item.source.start_sec or 0
        upper = item.source.end_sec or item.tier0_technical.duration
        if not lower <= start < end <= upper:
            raise ValueError(t("studio_create.cat_trim_invalid"))
        picked[position] = replace(
            item, source=replace(item.source, start_sec=start, end_sec=end),
            tier0_technical=replace(item.tier0_technical, duration=end - start),
        )
    return picked


def _card(index: int, item: CatalogItem) -> dict:
    tech, sem = item.tier0_technical, item.tier1_semantic
    return {
        "id": index, "video_key": item.video_key, "name": item.source.filename, "title": item.title, "tags": item.tags,
        "start": item.source.start_sec, "end": item.source.end_sec,
        "duration": tech.duration, "fps": tech.fps, "width": tech.width, "height": tech.height, "flags": tech.flags,
        "group": tech.duplicate_group, "rank": tech.group_rank,
        "thumbnail": item.keyframes[0].path if item.keyframes else None,
        "keyframes": [{"time": frame.time_sec, "path": frame.path} for frame in item.keyframes],
        "quality": sem.quality_tier if sem else None, "description": sem.description if sem else "",
    }


def preview_file(wd: Path, revision: str, index: int) -> Path:
    catalog, _ = _load(wd, revision)
    item = _selection(catalog.items, [index])[0]
    return _source(wd, item)


def thumbnail(wd: Path, relative: str) -> Path:
    """Serve only generated JPEGs without loading the entire index per card."""
    if not re.fullmatch(r"thumbs/[a-f0-9]{20}/[a-f0-9]{16}_(?:s[0-9]+_)?[0-9]+_[0-9.]+s[.]jpg", relative):
        raise ValueError(t("studio_create.cat_missing"))
    path = wd / "index" / relative
    if path.resolve() != path or not path.is_file():
        raise ValueError(t("studio_create.cat_missing"))
    return path


def plan(workdir: str, controls: dict, selection: list[int] | None = None,
         revision: str | None = None, include_items: bool = False,
         trims: list[dict] | None = None, edit_only: bool = False) -> dict:
    wd = _collection(workdir)
    catalog, digest = _load(wd, revision)
    items = catalog.items
    ranking = None
    if selection is None:
        options = PickOptions(
            theme=controls["theme"], preset=controls["preset"], quality=controls["quality"],
            best_per_group=controls["dedup"], no_people=controls["no_people"],
            orientation=None if controls["orientation"] == "any" else controls["orientation"],
            has_speech={"any": None, "yes": True, "no": False}[controls["speech"]],
        )
        indices = {id(item): i for i, item in enumerate(items)}
        ranked = rank_candidates(catalog, options)
        selection = [indices[id(item)] for item, _ in ranked[:controls["limit"] or 500]]
        reasons = {}
        for item, score in ranked[:len(selection)]:
            technical = item.tier0_technical
            criteria = [
                key for key, applies in (
                    ("theme", score > 0),
                    ("preset", options.preset != "all"),
                    ("group", options.best_per_group and bool(technical.duplicate_group)),
                    ("quality", options.quality != "all"),
                    ("orientation", bool(options.orientation)),
                    ("speech", options.has_speech is not None),
                    ("people", options.no_people),
                ) if applies
            ]
            if len(ranked) > len(selection):
                criteria.append("ranked")
            if not criteria:
                criteria.append("distinct" if options.best_per_group else "all")
            reasons[str(indices[id(item)])] = criteria
        ranking = {"matches": len(ranked), "reasons": reasons}
    if edit_only and controls["mode"] != "join":
        raise ValueError(t("studio_create.cat_stale"))
    picked = _trimmed(items, selection, trims or [])
    for item in picked:
        _source(wd, item)
    mode = controls["mode"]
    groups = continuous_takes(picked) if mode == "auto" else []
    if mode == "join" and picked:
        groups = [tuple(range(len(picked)))]
    used = {i for group in groups for i in group}
    groups.extend((i,) for i in range(len(picked)) if i not in used)
    groups.sort(key=min)
    outputs = [[selection[i] for i in group] for group in groups]
    durations = [item.tier0_technical.duration for item in picked]
    result = {"ok": True, "revision": digest, "selection": selection, "groups": outputs,
              "group_positions": groups, "clip_durations": durations,
              "durations": {str(i): duration for i, duration in zip(selection, durations, strict=True)}}
    if ranking is not None:
        result["ranking"] = ranking
    if include_items:
        result.update(items=[_card(i, item) for i, item in enumerate(items)], summary=catalog.summary)
    return result


def prepare(workdir: str, collection: str, revision: str, selection: list[int], controls: dict,
            batch_id: str, voice_profile: str | None = None, trims: list[dict] | None = None,
            edit_only: bool = False) -> dict:
    from ..media.assembly import ASSEMBLY_VERSION, SourceClip, assemble_sources, plan_assembly
    from .production_service import prepare_video

    dest = Path(workdir)
    if dest.resolve() != dest or not dest.name.startswith("studio-") or (dest / "source").exists():
        raise ValueError(t("error.studio_path_escape"))
    wd = collection_path(dest.parent, collection)
    catalog, _ = _load(wd, revision)
    if edit_only and controls["mode"] != "join":
        raise ValueError(t("studio_create.cat_stale"))
    items = _trimmed(catalog.items, selection, trims or [])
    sources = [_source(wd, item) for item in items]
    if any(video_key(path) != item.video_key for path, item in zip(sources, items, strict=True)):
        raise ValueError(t("studio_create.cat_stale"))
    (dest / "source").mkdir(mode=0o700)
    sequence = None
    if not edit_only and len(items) == 1 and items[0].span == (None, None):
        filename = sources[0].name
        shutil.copyfile(sources[0], studio_source(dest, filename))
    else:
        filename = "compilation.mp4"
        clips = [SourceClip(p, *item.span) for p, item in zip(sources, items, strict=True)]
        assembly = plan_assembly(clips)
        assemble_sources(assembly, studio_source(dest, filename))
        sequence = {
            "version": ASSEMBLY_VERSION, "reason": controls["mode"], "duration_sec": assembly.duration,
            "fps": assembly.fps, "joins": assembly.joins(), "clips": [
                {**clip, "video_key": item.video_key, "relative_path": item.source.relative_path}
                for clip, item in zip(assembly.ranges(), items, strict=True)
            ],
        }
    result = prepare_video(workdir, filename, review_script=controls["review"] and not edit_only,
                           video_context=None if edit_only else controls["brief"] or None,
                           batch_id=batch_id, voice_profile=None if edit_only else voice_profile, queued=True)
    manifest = dest / "manifest.json"
    data = read_json(manifest)
    data["studio_import"].update(collection=collection, catalog_revision=revision, selection=selection)
    if trims:
        data["studio_import"]["trims"] = trims
    if edit_only:
        data["studio_import"]["edit_only"] = True
    if sequence:
        data["source_sequence"] = sequence
    atomic_write_json(manifest, data)
    return result


def wants_rescan(message: str) -> bool:
    return any(re.search(json.loads(load_prompt(lang, "catalog_constraints"))["rescan"], message, re.IGNORECASE)
               for lang in ("en", "zh"))


def wants_edit_only(message: str) -> bool:
    """Keep an explicit request for original audio even when the model only suggests a join."""
    for language in ("en", "zh"):
        rules = json.loads(load_prompt(language, "catalog_constraints"))
        if re.search(rules["edit_only"], message, re.IGNORECASE):
            return True
    return False


def explicit_choices(message: str) -> dict:
    """Preserve unambiguous input constraints even when a small model omits a field."""
    choices = {}
    for language in ("en", "zh"):
        rules = json.loads(load_prompt(language, "catalog_constraints"))
        for field in ("review", "basic"):
            if re.search(rules[field], message, re.IGNORECASE):
                choices[field] = True
        if re.search(rules["ambiguous"], message, re.IGNORECASE):
            return {}

        for field in ("orientation", "mode"):
            values = [value for value, pattern in rules[field].items() if re.search(pattern, message, re.IGNORECASE)]
            if len(values) == 1:
                choices[field] = values[0]
        counts = re.findall(rules["count"], message.lower())
        if len(counts) == 1:
            value = counts[0]
            number = int(value) if value.isascii() and value.isdigit() else (
                rules["numbers"].index(value) + 1 if value in rules["numbers"] else 2
            )
            if number <= 500:
                choices["limit"] = number
    return choices


def chat(schema: dict, **payload: Any) -> dict:
    from ..engines.vlm import OllamaClient, OllamaError

    settings, _ = load_settings()
    _local(settings)
    client = OllamaClient(settings.ollama_url, settings.llm_model, timeout=60)
    language = payload["ui_language"].split("-")[0]
    try:
        payload["explicit_choices"] = explicit_choices(payload["message"])
        raw = client.chat([
            {"role": "system", "content": load_prompt(language, "catalog_chat")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ], temperature=0, retries=1, max_tokens=1200, response_schema=schema)
        return json.loads(raw)
    except (OllamaError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ContextError("REEL_PREREQUISITE_MISSING", t("studio_create.chat_unavailable")) from exc
