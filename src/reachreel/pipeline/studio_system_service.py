"""Local Studio administration. Only the host selects filesystem roots and services."""
from __future__ import annotations

import json
import math
import re
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import SplitResult, urlsplit

from ..core.cache import cache_root, format_bytes
from ..core.config import (
    Settings,
    parse_setting_value,
    remove_config_setting,
    setting_choices,
    settings_fields,
    settings_to_dict,
    starter_config,
    write_config_setting,
)
from ..core.paths import config_path as default_config_path
from ..core.util import atomic_write_text, sha1_text
from ..i18n import t
from ..prompts import load_prompt
from .context import ContextError, load_settings
from .job_settings import EDITABLE_SETTINGS, validate_setting

_HOST_FIELDS = frozenset({
    "workspace", "data_root", "cache_dir", "ollama_url", "tts_ref_audio", "bgm_dir", "bgm_file",
})
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,95})?(?::[A-Za-z0-9_.-]{1,64})?")
SYSTEM_SECTIONS = ("config", "models", "cache", "plan", "inspect")
_BOUNDS = {
    "vision_workers": (1, 32), "vision_frames_per_shot": (1, 64), "vision_max_width": (64, 8192),
    "tts_speed": (0.5, 2), "tts_pitch": (-12, 12), "narration_density": (0, 1),
    "subtitle_max_lines": (1, 12), "max_scenes": (1, 100000), "tts_top_p": (0, 1),
    "max_speedup": (1, 5), "min_scene_seconds": (0.01, 86400), "max_scene_seconds": (0.01, 86400),
}


def _revision(path: Path) -> str:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(t("studio_create.sys_invalid"))
    return sha1_text(str(path) + "\n" + path.read_text(encoding="utf-8")) if path.exists() else "missing"


def configuration(explicit: Path | None) -> dict:
    path = explicit or default_config_path()
    revision = _revision(path)
    base = settings_to_dict(Settings.load(path))
    try:
        values = settings_to_dict(load_settings(config_path=path if path.is_file() else None)[0])
    except ContextError:
        # A deleted profile must not block removing its name from the configuration.
        values = base
    configured = Settings.config_values(path)
    environment = Settings.environment_values()
    fields = []
    for key, default in settings_fields().items():
        owner = "env" if key in environment else "file" if key in configured else "default"
        if values.get(key) != base.get(key):
            owner = "profile"
        fields.append({
            "key": key, "value": values.get(key), "default": default, "owner": owner,
            "locked": key in _HOST_FIELDS or key in environment or owner == "profile",
            "choices": ([""] if key in ("speech_tone", "subtitle_preset") else []) + list(setting_choices(key)),
            "bounds": _BOUNDS.get(key) or EDITABLE_SETTINGS.get(key, (0, 0, None))[2],
        })
    return {"path": str(path), "revision": revision, "fields": fields, "explicit": explicit is not None}


def _parse(key: str, text: str) -> Any:
    if len(text) > 2000 or "\x00" in text:
        raise ValueError
    if key in ("speech_tone", "subtitle_preset") and not text:
        return ""
    value = parse_setting_value(key, text)
    if key in EDITABLE_SETTINGS:
        return validate_setting(key, value)
    if key.endswith("_model") and (value or key != "qwen3_model") and not _MODEL_NAME.fullmatch(value):
        raise ValueError
    if key == "voice_profile" and value and not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", value):
        raise ValueError
    if key == "subtitle_text" and value not in ("asr", "script"):
        raise ValueError
    if key == "audio_bitrate" and not re.fullmatch(r"[1-9][0-9]{0,5}[kKmM]?", value):
        raise ValueError
    if key == "preset" and value not in (
        "ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow",
    ):
        raise ValueError
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or abs(value) > 2**31:
            raise ValueError
        if key in _BOUNDS:
            low, high = _BOUNDS[key]
            if not low <= value <= high:
                raise ValueError
    return value


def save_configuration(explicit: Path | None, revision: str, changes: dict[str, str | None], init: bool) -> dict:
    """Edit a private candidate, verify all affected keys, then replace the active file once."""
    path = explicit or default_config_path()
    if _revision(path) != revision or (init and path.exists()):
        raise ValueError(t("studio_create.sys_changed"))
    if bool(changes) == init or changes.keys() - settings_fields().keys():
        raise ValueError(t("studio_create.sys_invalid"))
    if changes.keys() & (_HOST_FIELDS | Settings.environment_values().keys()):
        raise ValueError(t("studio_create.sys_locked"))
    with TemporaryDirectory() as tmp:
        candidate = Path(tmp) / "config.toml"
        original = path.read_text(encoding="utf-8") if path.is_file() else ""
        candidate.write_text(starter_config() if init else original, encoding="utf-8")
        expected = Settings.config_values(candidate)
        for key, text in changes.items():
            if text is None:
                remove_config_setting(candidate, key)
                expected.pop(key, None)
            else:
                try:
                    value = _parse(key, text)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(t("studio_settings.invalid", field=key)) from exc
                write_config_setting(candidate, key, value)
                expected[key] = value
        if expected != Settings.config_values(candidate):
            raise ValueError(t("studio_create.sys_alias"))
        settings, _ = load_settings(config_path=candidate)
        if settings.min_scene_seconds > settings.max_scene_seconds:
            raise ValueError(t("studio_create.sys_invalid"))
        if _revision(path) != revision:
            raise ValueError(t("studio_create.sys_changed"))
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, candidate.read_text(encoding="utf-8"))
    return configuration(explicit)


def cache_inventory(explicit: Path | None, *, clean_revision: str | None = None) -> dict:
    """Keep unrelated files and directories, even in a shared or misconfigured cache root."""
    settings = Settings.load(explicit or default_config_path())
    root = cache_root(settings.cache_dir).absolute()
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise ValueError(t("studio_create.sys_invalid"))
    entries: list[tuple[Path, int, int, int, int]] = []
    groups = []
    for group, pattern in (("vlm", r"[a-f0-9]{20}\.json"), ("tts", r"[a-f0-9]{16}\.wav")):
        folder = root / group
        if folder.is_symlink():
            raise ValueError(t("studio_create.sys_invalid"))
        count = total = 0
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if not re.fullmatch(pattern, path.name) or path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                if stat.st_nlink != 1:
                    continue
                entries.append((path, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size))
                count += 1
                total += stat.st_size
        groups.append({"group": group, "files": count, "bytes": total, "size": format_bytes(total)})
    revision = sha1_text(str(root) + repr(entries))
    if clean_revision is not None:
        if clean_revision != revision:
            raise ValueError(t("studio_create.sys_changed"))
        for path, dev, ino, mtime, size in entries:
            stat = path.lstat()
            if path.resolve() != path or (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size) != (dev, ino, mtime, size):
                raise ValueError(t("studio_create.sys_changed"))
            path.unlink()
        return cache_inventory(explicit)
    return {"path": str(root), "enabled": settings.cache_enabled, "revision": revision, "groups": groups,
            "files": len(entries), "size": format_bytes(sum(g["bytes"] for g in groups))}


def local_endpoint(explicit: Path | None) -> SplitResult:
    url = urlsplit(Settings.load(explicit or default_config_path()).ollama_url)
    if (url.hostname not in ("127.0.0.1", "localhost", "::1") or url.scheme not in ("http", "https")
            or url.username is not None or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError(t("studio_create.chat_local"))
    return url


def ollama_models(explicit: Path | None, *, download: str | None = None) -> dict:
    """Use only the trusted loopback service. Never follow HTTP redirects."""
    url = local_endpoint(explicit)
    client = (HTTPConnection if url.scheme == "http" else HTTPSConnection)(
        url.hostname, url.port, timeout=1800 if download else 4,
    )
    try:
        if download is not None:
            if not _MODEL_NAME.fullmatch(download):
                raise ValueError
            client.request("POST", "/api/pull", json.dumps({"model": download, "stream": False}),
                           {"Content-Type": "application/json"})
        else:
            client.request("GET", "/api/tags")
        response = client.getresponse()
        if response.status != 200:
            raise ValueError
        data = json.loads(response.read(2_000_000))
        if download is not None:
            if data.get("status") != "success":
                raise ValueError
            return {"ok": True}
        return {"models": [
            {"name": m["name"], "size": format_bytes(int(m.get("size", 0)))}
            for m in data["models"] if _MODEL_NAME.fullmatch(m.get("name", ""))
        ]}
    except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(t("studio_create.sys_model_error")) from exc
    finally:
        client.close()


def system_suggestion(message: str, section: str, language: str, focus: str = "") -> dict:
    """Classify local maintenance requests without sending settings, paths or project data."""
    from ..engines.vlm import OllamaClient, OllamaError

    if not message.strip() or section not in SYSTEM_SECTIONS:
        raise ValueError(t("studio_create.sys_invalid"))
    trusted, _ = load_settings(overrides={"voice_profile": ""})
    endpoint = urlsplit(trusted.ollama_url)
    if (endpoint.scheme not in {"http", "https"} or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}
            or endpoint.username is not None or endpoint.query or endpoint.fragment):
        raise ValueError(t("studio_create.chat_local"))
    schema = {
        "type": "object", "required": ["section", "direction"], "additionalProperties": False,
        "properties": {"section": {"type": "string", "enum": list(SYSTEM_SECTIONS)},
                       "direction": {"type": "string", "maxLength": 500}},
    }
    content = {"request": message, "section": section, "selected_setting": focus if focus in settings_fields() else "",
               "settings": sorted(settings_fields().keys() - _HOST_FIELDS)}
    try:
        raw = OllamaClient(trusted.ollama_url, trusted.llm_model, timeout=60, direct_answer=True).chat([
            {"role": "system", "content": load_prompt(language.split("-")[0], "system_chat")},
            {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
        ], response_schema=schema, temperature=0.1, retries=2, max_tokens=420)
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {"section", "direction"}
                or data["section"] not in SYSTEM_SECTIONS or not isinstance(data["direction"], str)
                or len(data["direction"]) > 500):
            raise ValueError
        return {"ok": True, **data}
    except (ValueError, TypeError, KeyError, OllamaError, OSError) as exc:
        raise ValueError(t("studio_create.chat_invalid")) from exc
