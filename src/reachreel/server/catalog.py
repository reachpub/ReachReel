"""Local Studio collection endpoints. HTTP accepts managed IDs and bounded choices only."""
from __future__ import annotations

import json
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

from ..capabilities.errors import make_module_error
from ..core.util import atomic_write_json, read_json, sha1_text
from ..i18n import t
from ..pipeline.context import validate_job_paths
from ..pipeline.orchestrator import review_stages
from ..pipeline.stage_inputs import STAGE_ORDER
from ..pipeline.studio_catalog_service import collection_path, preview_file, thumbnail


def _progress(state: Any, path: Path) -> dict:
    status, _, stage = state.runner.run_snapshot(path.name)
    if status == "idle":
        events = state.runner.recent_events(path, limit=1)
        if events:
            status = events[-1].get("status", "interrupted")
    return {"id": path.name, "status": status, "stage": stage, "ready": (path / "manifest.json").is_file()}


def _jobs(state: Any, wd: Path, meta: dict) -> list[dict]:
    jobs = []
    for i, name in enumerate(meta.get("jobs", [])):
        if not isinstance(name, str) or not re.fullmatch("studio-[a-z0-9_-]+", name):
            continue
        target = wd.parent / name
        if state._allowed_job(target):
            status = _progress(state, target)
            groups = meta.get("groups", [])
            if i < len(groups):
                status.update(selection=groups[i], revision=meta.get("revision"))
                ranges = meta.get("group_trims", [])
                if i < len(ranges):
                    status["trims"] = ranges[i]
            if status["ready"] and status["status"] == "done":
                imported = read_json(target / "manifest.json", {}).get("studio_import", {})
                status["edit_only"] = (isinstance(imported, dict) and imported.get("edit_only") is True
                                       and imported.get("collection") == wd.name.removeprefix(".catalog-"))
            jobs.append(status)
    return jobs


def _scan_progress(state: Any, path: Path) -> dict:
    info = _progress(state, path)
    source_dir = path / "source"
    files: list[str] = []
    if source_dir.is_dir():
        for entry in sorted(source_dir.glob("*/*")):
            if entry.is_file() and not entry.name.startswith("."):
                files.append(entry.name)
    done = 0
    total = len(files)
    current = ""
    message = ""
    elapsed = 0
    events = state.runner.recent_events(path, limit=80)
    for ev in reversed(events):
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if not message and kind == "log" and isinstance(ev.get("msg"), str):
            msg = ev["msg"].strip()
            if msg:
                message = msg
                m_elapsed = re.search(r"(\d+)s elapsed", msg)
                if m_elapsed and not elapsed:
                    elapsed = int(m_elapsed.group(1))
        if not current:
            text = str(ev.get("msg") or "")
            for name in files:
                if name in text:
                    current = name
                    break
        if kind == "progress" and ev.get("total"):
            ev_total = int(ev.get("total") or 0)
            ev_done = int(ev.get("done") or 0)
            if ev_total > 0:
                total = ev_total
                done = min(ev_total, max(0, ev_done))
                if not current and isinstance(ev.get("label"), str):
                    for name in files:
                        if name in ev["label"]:
                            current = name
                            break
                break
    info.update(
        {
            "files": files,
            "done": done,
            "total": total,
            "current": current,
            "message": message,
            "elapsed": elapsed,
        }
    )
    return info


def get_catalog(state: Any, path: str) -> dict | Path:
    if path == "/api/catalogs":
        collections = []
        for wd in state.work_root.glob(".catalog-*"):
            try:
                key = wd.name.removeprefix(".catalog-")
                meta = read_json(collection_path(state.work_root, key) / "collection.json", {})
                if isinstance(meta, dict) and meta.get("sealed"):
                    collections.append((wd.stat().st_mtime_ns, {"id": key, "name": meta["name"]}))
            except (OSError, KeyError, ValueError, RuntimeError):
                continue
        return {"ok": True, "collections": [item for _, item in sorted(collections, key=lambda pair: -pair[0])]}
    image = re.fullmatch(r"/api/catalogs/([a-f0-9]{32})/preview/(thumbs/.+)", path)
    if image:
        return thumbnail(collection_path(state.work_root, image[1]), image[2])
    match = re.fullmatch(r"/api/catalogs/([a-f0-9]{32})(?:/preview/([a-f0-9]{40})/([0-9]{1,8})/video)?", path)
    if not match:
        raise ValueError(t("studio_create.cat_missing"))
    wd = collection_path(state.work_root, match[1])
    if match[2]:
        return preview_file(wd, match[2], int(match[3]))
    meta = read_json(wd / "collection.json")
    return {"ok": True, "scan": _scan_progress(state, wd), "indexed": (wd / "index/catalog.json").is_file(),
            "basic": meta.get("basic"), "jobs": _jobs(state, wd, meta)}


def _produce(state: Any, wd: Path, meta: dict, plan: dict, body: dict) -> dict:
    if not plan["groups"] or any(item["status"] in {"queued", "running"} for item in _jobs(state, wd, meta)):
        raise ValueError(t("studio_create.cat_busy"))
    batch = secrets.token_hex(16)
    jobs: list[str] = []
    stages = [stage for stage in STAGE_ORDER if stage not in {"probe", "profile"}]
    if body.get("edit_only"):
        stages = []
    elif body["controls"].get("review"):
        stages = review_stages(stages)
    group_trims = []
    for group, positions in zip(plan["groups"], plan["group_positions"], strict=True):
        slots = {position: local for local, position in enumerate(positions)}
        ranges = []
        for trim in body.get("trims", []):
            position = trim.get("position")
            if position is None and trim["index"] in group:
                ranges.append(trim)
            elif position in slots:
                ranges.append({**trim, "position": slots[position]})
        group_trims.append(ranges)
        with state.importing_job() as project:
            state.runner.enqueue(
                project.name, project, ["catalog_prepare", *stages], config_path=state.config_path,
                catalog_inputs={"collection": wd.name.removeprefix(".catalog-"), "revision": plan["revision"],
                                "selection": group, "controls": body["controls"], "batch_id": batch,
                                "voice_profile": body.get("voice_profile"), "edit_only": body.get("edit_only", False),
                                "trims": ranges},
            )
            jobs.append(project.name)
        atomic_write_json(wd / "collection.json", {
            **meta, "jobs": jobs, "groups": plan["groups"], "group_trims": group_trims, "revision": plan["revision"],
        })
    return {"ok": True, "jobs": jobs, "batch": batch}


def abandon_upload(state: Any, key: str) -> None:
    """Release temporary copies owned by this server, never an indexed collection."""
    if key not in state.pending_catalogs:
        return
    wd = state.work_root / (".catalog-" + key)
    if wd.resolve() == wd and read_json(wd / "collection.json", {}).get("sealed") is not True:
        shutil.rmtree(wd, ignore_errors=True)
    state.pending_catalogs.discard(key)


def post_catalog(state: Any, path: str, body: dict) -> dict:
    if path == "/api/catalogs/chat":
        if not state._chat_lock.acquire(blocking=False):
            raise make_module_error("REEL_INVALID_ARGUMENT", t("studio_create.chat_busy"))
        try:
            return state.call_capability("reel.internal.catalog_chat", body)
        finally:
            state._chat_lock.release()
    with state.catalog_lock:
        if path == "/api/catalogs":
            name = body.get("name")
            if set(body) != {"name"} or not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 255:
                raise ValueError(t("studio_create.cat_missing"))
            key = secrets.token_hex(16)
            wd = state.work_root / (".catalog-" + key)
            if wd.resolve() != wd:
                raise ValueError(t("error.studio_path_escape"))
            wd.mkdir(parents=True, mode=0o700)
            (wd / "source").mkdir(mode=0o700)
            atomic_write_json(wd / "collection.json", {"name": name})
            state.pending_catalogs.add(key)
            return {"ok": True, "id": key}
        match = re.fullmatch(r"/api/catalogs/([a-f0-9]{32})/(scan|plan|produce|cancel)", path)
        if not match:
            raise ValueError(t("studio_create.cat_missing"))
        wd = collection_path(state.work_root, match[1])
        meta = read_json(wd / "collection.json")
        if match[2] == "cancel" and not body:
            if match[1] in state.pending_catalogs:
                abandon_upload(state, match[1])
                return {"ok": True}
            state.runner.cancel(wd.name)
            for job in _jobs(state, wd, meta):
                if job["status"] in {"running", "queued"}:
                    state.runner.cancel(job["id"])
            return {"ok": True}
        if state.runner.job_state(wd.name) != "idle":
            raise ValueError(t("studio_create.cat_busy"))
        if match[2] == "scan" and set(body) == {"basic"} and type(body["basic"]) is bool:
            if any(job["status"] in {"running", "queued"} for job in _jobs(state, wd, meta)):
                raise ValueError(t("studio_create.cat_busy"))
            if not any((wd / "source").glob("*/*")):
                raise ValueError(t("studio_create.cat_empty"))
            atomic_write_json(wd / "collection.json", {**meta, "sealed": True, **body})
            state.pending_catalogs.discard(match[1])
            state.runner.enqueue(wd.name, wd, ["catalog_scan"], config_path=state.config_path, catalog_inputs=body)
            return {"ok": True}
        if not isinstance(body.get("controls"), dict):
            raise TypeError(t("studio_create.cat_stale"))
        if match[2] not in {"plan", "produce"} or set(body) - {
            "revision", "selection", "controls", "include_items", "confirmation", "voice_profile", "trims", "edit_only",
        }:
            raise ValueError(t("studio_create.cat_stale"))
        voice = body.get("voice_profile")
        if voice is not None and (not isinstance(voice, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", voice)):
            raise ValueError(t("studio_create.voice_invalid"))
        selection = body.get("selection")
        if selection is not None:
            browsing = match[2] == "plan" and body.get("include_items") is True and selection == []
            if (not isinstance(selection, list) or any(type(n) is not int for n in selection)
                    or not (body.get("revision") or browsing)):
                raise ValueError(t("studio_create.cat_stale"))
        args = {key: body[key] for key in ("controls", "selection", "revision", "include_items", "trims", "edit_only") if key in body}
        plan = state.call_capability("reel.internal.catalog_plan", {**args, "workdir": str(wd)})
        confirmed = [match[1], plan["revision"], plan["selection"], plan["groups"], body["controls"], voice, body.get("trims", []), body.get("edit_only", False)]
        key = sha1_text(json.dumps(confirmed, sort_keys=True))
        if match[2] == "plan":
            return {**plan, "confirmation": key}
        if selection is None or body.get("confirmation") != key:
            raise ValueError(t("studio_create.cat_stale"))
        return _produce(state, wd, meta, plan, body)


def accept_file(state: Any, key: str, folder: str, source: Path) -> None:
    from ..pipeline.production_service import validate_video_header

    validate_video_header(source)
    with state.catalog_lock:
        wd = collection_path(state.work_root, key)
        if key not in state.pending_catalogs or not re.fullmatch("[0-9]{1,8}", folder):
            raise ValueError(t("studio_create.cat_stale"))
        dest = wd / "source" / folder / source.name
        validate_job_paths(wd, str(dest.relative_to(wd)))
        if dest.resolve() != dest or dest.exists():
            raise ValueError(t("studio_create.cat_stale"))
        dest.parent.mkdir(mode=0o700, exist_ok=True)
        source.rename(dest)
