"""Present rendered jobs from the batch checkpoint.

Catalog review previews input footage. A batch review links produced media,
saved frames, edit previews, and reports within the batch directory.
"""
from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..core.util import atomic_write_text, read_json
from ..domain.profile import VideoProfile
from ..i18n import current_language, t
from .stage_inputs import narration_status_text

_FIELDS = ("editing_approach", "language_style", "reason", "focus", "audio_approach", "style_override")
_CODE_FIELDS = {"editing_approach", "language_style", "audio_approach"}


def editorial_rows(plan: dict[str, Any]) -> list[tuple[str, str]]:
    rows = []
    for field in _FIELDS:
        value = plan.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        if field in _CODE_FIELDS:
            key = f"editorial.{field}.{value}"
            label = t(key)
            if label != key:
                rows.append((t(f"editorial.label_{field}"), label))
        else:
            rows.append((t(f"editorial.label_{field}"), value))
    return rows


def _local_file(root: Path, path: Path) -> bool:
    try:
        return path.is_relative_to(root) and path.is_file() and path.resolve() == path
    except (OSError, RuntimeError):
        return False


def job_editorial(root: Path, workdir: Path) -> dict[str, str]:
    for filename in ("script.json", "profile.json"):
        path = workdir / filename
        if not _local_file(root, path):
            continue
        try:
            saved = read_json(path, {})
        except (OSError, ValueError):
            continue
        if not isinstance(saved, dict):
            continue
        if isinstance(plan := saved.get("narration_plan"), dict):
            fields = {key: plan[key] for key in _FIELDS if isinstance(plan.get(key), str) and plan[key]}
            if fields.get("editing_approach") or fields.get("style_override"):
                return fields
        if profile := VideoProfile.from_dict(saved.get("video_profile") or saved.get("profile")):
            return {
                "editing_approach": profile.recommended_editing,
                "language_style": profile.recommended_language,
                "reason": profile.editorial_reason or profile.intent,
                "focus": profile.editorial_focus or profile.subject,
            }
    return {}


def _url(root: Path, value: str | None) -> str:
    if not value:
        return ""
    path = Path(value)
    return quote(path.relative_to(root).as_posix()) if _local_file(root, path) else ""


def _video(root: Path, path: str | None, label: str, *, poster: str = "") -> str:
    if url := _url(root, path):
        poster_attr = f' poster="{escape(poster)}"' if poster else ""
        return (
            f'<video controls preload="none" playsinline{poster_attr} '
            f'aria-label="{escape(label)}" src="{escape(url)}"></video>'
            f'<a class="video-link" href="{escape(url)}">{escape(label)}</a>'
        )
    return ""


def _card(root: Path, item: dict[str, Any]) -> str:
    name, status = item["relative_path"], item["status"]
    workdir = Path(item["workdir"])
    poster = ""
    output = item.get("output")
    frames = workdir / "frames"
    if output and frames.is_relative_to(root) and frames.is_dir() and frames.resolve() == frames:
        candidates = sorted(frames.glob("scene_*.jpg"))
        candidates.sort(key=lambda frame: frame.name != "scene_0001_01.jpg")
        poster = next((url for frame in candidates if (url := _url(root, str(frame)))), "")
    media = _video(root, output, t("batch_html.open_movie"), poster=poster)
    links = []
    for filename, label in (("script.md", "script"), ("manifest.json", "manifest"), ("qa.json", "qa")):
        if href := _url(root, str(workdir / filename)):
            links.append(f'<a href="{escape(href)}">{escape(t(f"batch_html.{label}"))}</a>')
    rows = "".join(f"<dt>{escape(key)}</dt><dd>{escape(value)}</dd>"
                   for key, value in editorial_rows(item.get("editorial") or {}))
    sequence = item.get("source_sequence") or {}
    if sequence.get("clips"):
        clips = "".join(
            f'<li>{escape(str(clip["relative_path"]))} <span>{clip["start_sec"]:.2f}–{clip["end_sec"]:.2f} s</span></li>'
            if clip.get("start_sec") is not None and clip.get("end_sec") is not None
            else f'<li>{escape(str(clip["relative_path"]))}</li>'
            for clip in sequence["clips"]
        )
        rows += f'<dt>{escape(t("batch_html.sources"))}</dt><dd><ol>{clips}</ol></dd>'
    previews = []
    for join in item.get("join_previews") or []:
        previews.append(_video(root, join.get("path"), t("batch_html.join", number=join["id"])))
        if detail := join.get("detail_preview"):
            previews.append(_video(root, detail.get("path"), t("batch_html.detail", number=join["id"])))
        trim = join.get("audio_trim_suggestion") or {}
        if "left_end_sec" in trim:
            previews.append("<p>" + escape(t("batch.suggest_left_end", id=join["id"], time=trim["left_end_sec"])) + "</p>")
        if "right_start_sec" in trim:
            previews.append("<p>" + escape(t("batch.suggest_right_start", id=join["id"], time=trim["right_start_sec"])) + "</p>")
    details = f"<dl>{rows}</dl>" if rows else ""
    error = f'<p class="error">{escape(item["error"])}</p>' if item.get("error") else ""
    narration = item.get("narration_status")
    note = f'<p class="note">{escape(narration_status_text(narration))}</p>' if narration else ""
    nav = '<nav>' + "".join(links) + '</nav>' if links else ""
    return (f'<article><header><h2>{escape(name)}</h2>'
            f'<span class="state {escape(status)}">{escape(t(f"batch_html.state_{status}"))}</span></header>'
            f'{media}{"".join(previews)}{error}{note}{details}{nav}</article>')


def write_batch_html(path: Path, summary: dict[str, Any]) -> None:
    title = escape(t("batch_html.title"))
    counts = "".join(
        f'<span class="state {key}">{escape(t(f"batch_html.state_{key}"))} <strong>{number}</strong></span>'
        for key, number in summary["counts"].items()
    )
    cards = "".join(_card(path.parent, item) for item in summary["items"])
    source = escape(Path(summary["source_root"]).name)
    html = f"""<!doctype html>
<html lang="{escape(current_language())}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · {source}</title>
<style>
:root {{ color-scheme: light dark; color: #e8ebef; background: #15171c; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 16px/1.6 system-ui, sans-serif; }}
main {{ width: min(1120px, 100%); margin: 0 auto; padding: 28px clamp(12px, 4vw, 44px) 60px; }}
h1 {{ margin: 0; font-size: clamp(27px, 4vw, 44px); line-height: 1.2; }}
.subtitle {{ color: #b1bbc9; margin: 4px 0 14px; }}
.summary, nav {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
article {{ background: #232630; border: 1px solid #404754; border-radius: 12px; padding: clamp(14px, 3vw, 25px); }}
article header {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; align-items: center; }}
h2 {{ font-size: 1.1rem; margin: 0; overflow-wrap: anywhere; }}
.cards {{ display: grid; gap: 16px; margin-top: 24px; }}
.state {{ background: #343945; padding: 3px 9px; border-radius: 5px; font-size: .85rem; }}
.complete, .reused {{ background: #234638; color: #c5f0d9; }}
.failed, .error {{ background: #592d33; color: #ffd3d6; }}
.error {{ padding: 8px 12px; border-radius: 5px; overflow-wrap: anywhere; }}
video {{ display: block; width: 100%; max-height: 68vh; margin-top: 14px; background: #0c0d11; border-radius: 7px; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 4px 18px; margin-bottom: 12px; }}
dt {{ color: #b8c3d4; }} dd {{ margin: 0; overflow-wrap: anywhere; }}
ol {{ padding-left: 18px; margin: 0; }} li span, .note {{ color: #b1bbc9; }}
a {{ color: #a5dcff; }} .video-link {{ display: inline-block; margin-top: 4px; }}
@media (max-width: 550px) {{ dl {{ grid-template-columns: 1fr; }} dd {{ margin-bottom: 6px; }} }}
</style>
</head>
<body><main>
<h1>{title}</h1>
<p class="subtitle">{source}</p>
<div class="summary">{counts} <a href="batch.json">JSON</a></div>
<section class="cards">{cards}</section>
</main></body></html>
"""
    atomic_write_text(path, html)
