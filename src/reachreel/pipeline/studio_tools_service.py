"""Project tools shared by the local assistant, previews and queued operations."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..core.util import read_json, sha1_file, sha1_text
from ..domain.cuts import load_cuts
from ..i18n import t
from .context import job_video, validate_job_paths
from .diagnostics import _data_key
from .stage_inputs import STAGE_ARTIFACTS, StageInputs, resolve_rendered_output

PROJECT_ACTIONS = ("vlm", "script", "tts", "subtitles", "translate", "mix", "render", "qa", "cuts", "post", "licenses", "scene_evidence")


def project_revision(wd: Path) -> str:
    """Bind review to the saved inputs and outputs, excluding progress events."""
    manifest = read_json(wd / "manifest.json", {})
    paths = [wd / name for name in (*STAGE_ARTIFACTS.values(), "cuts.json", "narration.wav")]
    paths.append(resolve_rendered_output(wd, manifest))
    source = job_video(wd, manifest).get("path")
    if source:
        paths.append(Path(source))
    stamps = []
    for path in paths:
        try:
            info = path.stat()
            stamps.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
        except OSError:
            stamps.append(None)
    return sha1_text(json.dumps(stamps))


def check_destinations(wd: Path, action: str) -> None:
    validate_job_paths(wd, "publish", "licenses.md", "evidence")
    for name in ("publish", "licenses.md", "evidence"):
        if (wd / name).is_symlink():
            raise ValueError(t("error.studio_path_escape"))
    if action == "licenses" and (wd / "licenses.md").exists() and (wd / "licenses.md").stat().st_nlink > 1:
        raise ValueError(t("error.studio_path_escape"))


def scene_evidence_indices(wd: Path, manifest: dict) -> dict[int, Path]:
    """Resolve saved scene reports only for the current source and analysis."""
    entries = manifest.get("analysis_evidence")
    if not isinstance(entries, dict) or not entries:
        return {}
    scenes = wd / "scenes.json"
    source = job_video(wd, manifest).get("path")
    if not source or not scenes.is_file() or scenes.resolve() != scenes:
        return {}
    source_key = StageInputs(wd, Path(source)).source_key()
    if not source_key:
        return {}
    analysis = sha1_text(scenes.read_text(encoding="utf-8"))
    result = {}
    for key, entry in entries.items():
        if not re.fullmatch(r"[1-9][0-9]{0,8}", key) or not isinstance(entry, dict):
            continue
        if entry.get("source_revision") != source_key or entry.get("analysis_revision") != analysis:
            continue
        index = Path(str(entry.get("index", "")))
        if (index.parent.parent == wd / "evidence" and index.name == "index.json"
                and re.fullmatch(f"scene-{int(key):04d}-[a-f0-9]{{12}}", index.parent.name)
                and index.resolve() == index and index.is_file()):
            result[int(key)] = index
    return result


def project_results(wd: Path, manifest: dict) -> dict:
    """Read only fixed output locations and hide outdated proposals."""
    result = {"revision": project_revision(wd)}
    try:
        _add_results(result, wd, manifest)
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        # Incomplete optional output must not prevent access to the project.
        result["unavailable"] = True
    return result


def _add_results(result: dict, wd: Path, manifest: dict) -> None:
    result["translations"] = translated_files(wd, manifest)
    result["evidence"] = sorted(scene_evidence_indices(wd, manifest))
    saved = manifest.get("studio_cut_preview")
    post = manifest.get("publishing_package")
    licenses = wd / "licenses.md"
    if licenses.is_file() and licenses.resolve() == licenses and licenses.stat().st_size < 1_000_000:
        result["licenses"] = licenses.read_text(encoding="utf-8", errors="replace")
    if not (post or saved):
        return
    scenes, cuts = wd / "scenes.json", wd / "cuts.json"
    if not scenes.is_file():
        return
    source = job_video(wd, manifest).get("path")
    source_key = StageInputs(wd, Path(source) if source else None).source_key()
    if isinstance(post, dict):
        folder = Path(str(post.get("metadata") or "")).parent.name
        directory = wd / "publish" / folder
        metadata = directory / "metadata.json"
        cover = directory / "cover.jpg"
        if (re.fullmatch("[a-zA-Z0-9_-]+", folder) and metadata.resolve() == metadata
                and cover.resolve() == cover and cover.is_file() and metadata.is_file()):
            data = read_json(metadata, {})
            inputs = {"source": source_key, "analysis": sha1_file(scenes),
                      "cuts": sha1_file(cuts) if cuts.is_file() else None}
            titles = data.get("titles") if isinstance(data, dict) else None
            if (isinstance(titles, list) and titles and all(isinstance(title, str) for title in titles)
                    and data.get("inputs") == inputs):
                result["post"] = {"titles": data["titles"], "description": data.get("description", ""),
                                  "cover": f"publish/{folder}/cover.jpg"}
            else:
                result["post_stale"] = True
    if not isinstance(saved, dict) or not isinstance(saved.get("preview"), dict):
        return
    preview = saved["preview"]
    current = load_cuts(cuts)
    keys = {
        "source_revision": source_key,
        "analysis_revision": sha1_text(scenes.read_text(encoding="utf-8")),
        "cuts_revision": _data_key(current.to_dict() if current else None),
        "script_revision": _data_key(read_json(wd / "script.json", {}) or {}),
    }
    if saved.get("revision") != _data_key(preview) or any(preview.get(k) != v for k, v in keys.items()):
        result["cuts_stale"] = True
        return
    rows = []
    for suggestion in preview.get("cut_suggestions", []):
        row = {k: suggestion.get(k) for k in ("id", "reason", "start", "end", "seconds_saved")}
        revision = _data_key((1, keys, suggestion))[:12]
        directory = wd / "evidence" / f"cut-{revision}"
        if all((directory / name).resolve() == directory / name and (directory / name).is_file()
               for name in ("before.mp4", "after.mp4", "index.json")):
            row["evidence"] = f"evidence/cut-{revision}"
        rows.append(row)
    result["cuts"] = {"revision": saved["revision"], "items": rows, "warnings": preview.get("warnings", [])}


def translated_files(wd: Path, manifest: dict) -> list[str]:
    """Offer only translations bound to the currently saved source captions."""
    source = wd / "subtitles.srt"
    rows = manifest.get("subtitle_translations")
    if not isinstance(rows, dict) or source.resolve() != source or not source.is_file():
        return []
    revision = sha1_file(source)
    files = []
    for tag, entry in rows.items():
        if not re.fullmatch(r"[a-z]{2,8}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?", tag):
            continue
        path = wd / f"subtitles.{tag}.srt"
        if (isinstance(entry, dict) and entry.get("source_key") == revision and entry.get("file") == path.name
                and path.resolve() == path and path.is_file()):
            files.append(path.name)
    return sorted(files)
