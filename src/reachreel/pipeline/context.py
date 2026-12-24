"""Pure, apcore-free application context, settings loading, and path validation."""
from __future__ import annotations

import fcntl
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.config import Settings, public_ollama_url
from ..core.paths import config_path as default_config_path
from ..core.util import read_json
from ..i18n import normalize_language, t

MANIFEST_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class HostContext:
    """Process-local host defaults propagated from CLI root options or Studio worker."""

    config_path: str | None = None
    cache_dir: str | None = None
    no_cache: bool = False
    ui_language: str | None = None
    content_language: str | None = None
    voice_language: str | None = None
    verbose: bool = False
    quiet: bool = False
    yes: bool = False


_DEFAULT_HOST_CONTEXT = HostContext()
_HOST_CONTEXT: ContextVar[HostContext | None] = ContextVar("reachreel_host_context", default=None)


def current_host_context() -> HostContext:
    """Return the active host context for the current execution flow."""
    ctx = _HOST_CONTEXT.get()
    return ctx if ctx is not None else _DEFAULT_HOST_CONTEXT


@contextmanager
def use_host_context(ctx: HostContext) -> Iterator[HostContext]:
    """Temporarily bind ``ctx`` as the active host context."""
    token = _HOST_CONTEXT.set(ctx)
    try:
        yield ctx
    finally:
        _HOST_CONTEXT.reset(token)


class ContextError(RuntimeError):
    """Typed application error raised for invalid paths, configs, or workdirs."""

    def __init__(self, code: str, message: str, *, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.suggestion = suggestion


class WorkdirBusyError(ContextError):
    """Raised when another writer currently holds the workdir flock."""

    def __init__(self, message: str) -> None:
        super().__init__("REEL_WORKDIR_BUSY", message)


@contextmanager
def workdir_write_lock(workdir: Path) -> Iterator[None]:
    """Hold the cross-process writer lock once around a complete checkpoint update."""
    try:
        descriptor = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ContextError("REEL_WORKDIR_NOT_FOUND", t("error.workdir_not_found", workdir=workdir)) from exc
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WorkdirBusyError(t("error.workdir_busy", workdir=workdir)) from exc
        yield
    finally:
        os.close(descriptor)


class StaleCutRevisionError(ValueError):
    """Raised when an accepted cut preview no longer matches disk revisions."""

    code = "REEL_STALE_CUT_REVISION"


def default_config() -> Path | None:
    """Return the user config file in the platform config directory if readable."""
    path = default_config_path()
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def resolve_config_path(explicit: str | Path | None, *, use_installed: bool = False) -> Path | None:
    """Resolve an explicit or host-bound config path, optionally falling back to installed."""
    chosen = explicit if explicit is not None else current_host_context().config_path
    if chosen:
        path = Path(chosen).expanduser()
        if not path.is_file():
            raise ContextError("REEL_CONFIG_MISSING", t("error.config_missing", path=path))
        return path
    return default_config() if use_installed else None


def language_overrides(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve ``--language``, ``--content-language``, and ``--voice-language`` into Settings keys."""
    lang = inputs.get("language")
    content_lang = inputs.get("content_language") if inputs.get("content_language") is not None else lang
    voice_lang = inputs.get("voice_language")
    if voice_lang is None and lang is not None:
        voice_lang = ""
    result: dict[str, Any] = {}
    if lang is not None and current_host_context().ui_language is None:
        result["ui_language"] = normalize_language(lang)
    if content_lang is not None:
        result["content_language"] = content_lang
    if voice_lang is not None:
        result["tts_language"] = voice_lang
    return result


def effective_overrides(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Merge explicit overrides with host-level cache and language options without mutating input."""
    clean = {k: v for k, v in (overrides or {}).items() if v is not None}
    host = current_host_context()
    if host.cache_dir is not None and "cache_dir" not in clean:
        clean["cache_dir"] = host.cache_dir
    if host.no_cache and "cache_enabled" not in clean:
        clean["cache_enabled"] = False
    if host.ui_language is not None and "ui_language" not in clean:
        clean["ui_language"] = normalize_language(host.ui_language)
    if host.content_language is not None and "content_language" not in clean:
        clean["content_language"] = host.content_language
    if host.voice_language is not None and "tts_language" not in clean:
        clean["tts_language"] = host.voice_language
    return clean


def load_settings(
    *,
    config_path: str | Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    inherited: Mapping[str, Any] | None = None,
    use_installed: bool = True,
) -> tuple[Settings, Path | None]:
    """Load Settings honoring config > env > overrides precedence."""
    resolved = resolve_config_path(config_path, use_installed=use_installed)
    clean_overrides = effective_overrides(overrides)
    settings = Settings.load(
        resolved,
        clean_overrides or None,
        inherited=dict(inherited) if inherited else None,
    )
    if settings.voice_profile.strip():
        from .voice_profiles import resolve_profile_overrides

        # Resuming skips installed production defaults, but the voice library
        # still lives under the trusted local data root, never a manifest path.
        library_root = settings.data_root
        if resolved is None and not use_installed and "data_root" not in clean_overrides:
            library_root = Settings.config_values(default_config()).get("data_root") or library_root
        try:
            profile_overrides = resolve_profile_overrides(
                settings.voice_profile.strip(),
                library_root,
            )
        except (FileNotFoundError, ValueError) as exc:
            raise ContextError("REEL_VOICE_PROFILE_NOT_FOUND", str(exc)) from exc
        merged = {**profile_overrides, **clean_overrides}
        settings = Settings.load(
            resolved,
            merged or None,
            inherited=dict(inherited) if inherited else None,
        )
    return settings, resolved


def voice_library_data_root(config_path: str | Path | None = None) -> str:
    """Keep the library manageable even when the configured narrator was removed."""
    settings, _ = load_settings(config_path=config_path, overrides={"voice_profile": ""})
    return settings.data_root


STUDIO_VIDEO_TYPES = frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv"})


def studio_source(workdir: Path, filename: str) -> Path:
    """Restrict a browser import to one ordinary file inside the fresh project."""
    if (
        not filename or filename.startswith(".") or any(c in filename for c in ("/", "\\", ":", "\x00"))
        or not filename.isprintable() or len(filename.encode("utf-8")) > 255
        or Path(filename).suffix.lower() not in STUDIO_VIDEO_TYPES
    ):
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_create.invalid_video"))
    source = workdir / "source" / filename
    if source.resolve() != source or not workdir.is_absolute():
        raise ContextError("REEL_PATH_ESCAPE", t("error.studio_path_escape"))
    return source


def validate_job_paths(workdir: Path, *additional_names: str) -> None:
    """Check core job metadata and any additional paths the caller uses."""
    resolved_root = workdir.resolve()
    for name in ("manifest.json", "scenes.json", *additional_names):
        path = resolved_root / name
        if not path.resolve().is_relative_to(resolved_root):
            raise ContextError("REEL_PATH_ESCAPE", t("output.escape", path=path, root=resolved_root))


def read_job_manifest(workdir: Path) -> dict[str, Any] | None:
    """Read a comparable snapshot, distinguishing a missing file from corrupt metadata."""
    validate_job_paths(workdir)
    path = workdir / "manifest.json"
    if not path.exists() and not path.is_symlink():
        return None
    data = read_json(path)
    if not isinstance(data, dict):
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_settings.invalid_manifest"))
    for key in ("settings", "settings_snapshot", "render_settings", "artifact_inputs", "video"):
        if not isinstance(data.get(key, {}), dict):
            raise ContextError("REEL_INVALID_ARGUMENT", t("studio_settings.invalid_manifest"))
    for key, kind in (("pending_settings_stages", str), ("quality_flags", dict)):
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(item, kind) for item in items):
            raise ContextError("REEL_INVALID_ARGUMENT", t("studio_settings.invalid_manifest"))
    return data


def job_video(workdir: Path, manifest: Mapping[str, Any], scenes: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Prefer a usable manifest reference, falling back to the validated scenes file."""
    validate_job_paths(workdir)
    for source in (manifest, scenes):
        if source is None:
            source = read_json(workdir / "scenes.json")
        video = source.get("video") if isinstance(source, dict) else None
        path = video.get("path") if isinstance(video, dict) else None
        if isinstance(path, str) and path.strip() and "\x00" not in path:
            if "studio_import" in manifest:
                try:
                    if studio_source(workdir, Path(path).name) != Path(path):
                        return {}
                except (ContextError, OSError, RuntimeError):
                    return {}
            return video
    return {}


def read_manifest_for_update(workdir: Path, *, initialize: bool = False) -> dict[str, Any] | None:
    """Read a locked job without republishing legacy credentials."""
    data = read_job_manifest(workdir)
    if data is None and not initialize:
        return None
    data = data or {}
    video = job_video(workdir, data)
    if video:
        data["video"] = video
    elif initialize or (workdir / "scenes.json").exists():
        raise ContextError("REEL_INVALID_ARGUMENT", t("studio_settings.invalid_manifest"))
    snapshot = data.get("settings_snapshot")
    if isinstance(snapshot, dict) and "ollama_url" in snapshot:
        endpoint = public_ollama_url(snapshot.pop("ollama_url"))
        if endpoint is not None:
            snapshot["ollama_url"] = endpoint
    return data


def check_output_writable(path: Path) -> None:
    """Verify the target directory (or its nearest existing parent) is writable."""
    parent = path.parent
    while not parent.exists():
        parent = parent.parent
    if (
        not parent.is_dir()
        or not os.access(parent, os.W_OK | os.X_OK)
        or (path.exists() and (not path.is_dir() or not os.access(path, os.W_OK | os.X_OK)))
    ):
        raise ContextError("REEL_OUTPUT_UNWRITABLE", t("output.unwritable", path=path))


def resolve_output_dir(
    settings: Settings,
    default_subdir: str | Path,
    *,
    preview_only: bool = False,
) -> Path:
    """Resolve and boundary-check an output directory under ``settings.workspace``."""
    root = Path(settings.workspace).expanduser().resolve()
    output = (root / default_subdir).resolve()
    if not output.is_relative_to(root):
        raise ContextError("REEL_PATH_ESCAPE", t("output.escape", path=output, root=root))
    if not preview_only:
        check_output_writable(output)
    return output


def saved_job_settings(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Read legacy render defaults and modern snapshot values in stage precedence order."""
    old_settings = manifest.get("settings") or {}
    snapshot = manifest.get("settings_snapshot") or {}
    render_settings = manifest.get("render_settings") or {}
    modern = manifest.get("schema_version") == MANIFEST_SCHEMA_VERSION
    saved = {**render_settings, **snapshot} if modern else {**snapshot, **render_settings}
    inherited: dict[str, Any] = {
        **{
            key: old_settings.get(key)
            for key in ("vision_model", "llm_model", "tts_engine", "voice", "subtitle_model")
        },
        **saved,
    }
    for key in ("subtitle_font", "subtitle_max_chars"):
        if key in snapshot and not snapshot[key]:
            inherited[key] = snapshot[key]
    return inherited


def resolve_workdir_context(
    workdir: str | Path,
    *,
    config_path: str | Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    require_source: bool = True,
) -> tuple[Path, Path, Settings, dict[str, Any]]:
    """Resolve workdir, source video, inherited Settings, and manifest dictionary."""
    wd = Path(workdir).expanduser().resolve()
    if not wd.is_dir():
        raise ContextError("REEL_WORKDIR_NOT_FOUND", t("error.workdir_not_found", workdir=wd))
    manifest = read_job_manifest(wd) or {}
    video_raw = job_video(wd, manifest).get("path", "").strip()
    video = Path(video_raw) if video_raw else Path()
    if not video_raw or (require_source and not video.is_file()):
        raise ContextError("REEL_WORKDIR_NOT_FOUND", t("error.workdir_no_video", workdir=wd))

    settings, _ = load_settings(
        config_path=config_path,
        overrides=overrides,
        inherited=saved_job_settings(manifest),
        use_installed=False,
    )
    return wd, video, settings, manifest


def default_workdir_name(video: Path) -> str:
    """Build a timestamped default workdir name when no stable recipe key applies."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{video.stem}_{stamp}"


def resolve_source_context(
    source_raw: str | Path,
    *,
    config_path: str | Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    workspace_override: str | None = None,
    name_fn: Callable[[Path, Settings], str] | None = None,
    preview_only: bool = False,
    require_source: bool = True,
) -> tuple[Path, Path, Settings, dict[str, Any]]:
    """Resolve a video file or existing job directory with boundary and source checks."""
    source = Path(source_raw).expanduser().resolve()
    existing_job = source.is_dir()
    if existing_job:
        if workspace_override is not None:
            raise ContextError("REEL_INVALID_ARGUMENT", t("output.work_root_existing_job"))
        workdir = source
        if not preview_only:
            check_output_writable(workdir)
        settings = None
    else:
        if not source.is_file():
            raise ContextError("REEL_SOURCE_NOT_FOUND", t("error.video_not_found", video=source))
        settings, _ = load_settings(config_path=config_path, overrides=overrides, use_installed=True)
        directory = name_fn(source, settings) if name_fn is not None else default_workdir_name(source)
        workdir = resolve_output_dir(settings, Path(directory), preview_only=preview_only)

    validate_job_paths(workdir)
    if existing_job or any((workdir / name).is_file() for name in ("manifest.json", "scenes.json")):
        wd, video, inherited_settings, manifest = resolve_workdir_context(
            workdir,
            config_path=config_path,
            overrides=overrides,
            require_source=require_source,
        )
        if not existing_job and video.resolve() != source:
            raise ContextError("REEL_INVALID_ARGUMENT", t("error.workdir_other_video", video=video, current=source))
        return wd, video, inherited_settings, manifest

    assert settings is not None
    return workdir, source, settings, {}
