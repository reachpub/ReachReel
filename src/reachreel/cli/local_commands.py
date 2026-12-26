"""Local-only host utility commands (studio, config, cache, voices)."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import click

from ..core.config import (
    STYLE_PRESETS,
    Settings,
    parse_setting_value,
    remove_config_setting,
    resolve_config_key,
    settings_to_dict,
    starter_config,
    write_config_setting,
)
from ..core.paths import config_path as default_config_path
from ..core.util import pad_display
from ..i18n import current_language, t
from ..pipeline.context import ContextError, current_host_context, language_overrides, load_settings


def _emit_json(payload: Any) -> None:
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _resolve_config_target(explicit: str | None) -> Path:
    chosen = explicit if explicit is not None else current_host_context().config_path
    return Path(chosen).expanduser() if chosen else default_config_path()


@click.command("studio", help="Start the local ReachReel Studio web UI.")
@click.argument("workdir", required=False, type=click.Path(path_type=Path))
@click.option("--workspace", type=click.Path(path_type=Path), default=None, help="Workspace root directory.")
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind host address.")
@click.option("--port", default=8760, type=int, show_default=True, help="Bind port number.")
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open browser after startup.")
@click.option("--config", "config_path", default=None, help="Optional TOML config file path.")
def studio_command(
    workdir: Path | None,
    workspace: Path | None,
    host: str,
    port: int,
    open_browser: bool,
    config_path: str | None,
) -> None:
    from ..server import serve_studio

    try:
        settings, resolved_cfg = load_settings(config_path=config_path, use_installed=True)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    pinned = workdir.expanduser().resolve() if workdir else None
    if pinned is not None and not pinned.is_dir():
        raise click.ClickException(t("error.workdir_not_found", workdir=pinned))
    if workspace is not None:
        work_root = workspace.expanduser().resolve()
    elif pinned is not None:
        work_root = pinned.parent
    else:
        work_root = Path(settings.workspace).expanduser().resolve()
    explicit_cfg = config_path if config_path is not None else current_host_context().config_path
    rc = serve_studio(
        work_root=work_root,
        pinned_workdir=pinned,
        config_path=resolved_cfg if explicit_cfg else None,
        host=host,
        port=port,
        open_browser=open_browser,
        default_lang=current_language(),
    )
    if rc:
        raise SystemExit(rc)


@click.group("config", help="Inspect or edit ReachReel configuration.")
def config_group() -> None:
    pass


@config_group.command("path", help="Print the active configuration file path.")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_path_cmd(config_path: str | None, output_format: str) -> None:
    target = _resolve_config_target(config_path)
    if output_format == "json":
        _emit_json({"path": str(target), "exists": target.is_file()})
    else:
        click.echo(str(target))


@config_group.command("list", help="List effective configuration values.")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_list_cmd(config_path: str | None, output_format: str) -> None:
    target = _resolve_config_target(config_path)
    try:
        settings, _ = load_settings(config_path=config_path, use_installed=True)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    values = settings_to_dict(settings)
    if output_format == "json":
        _emit_json({"path": str(target), "exists": target.is_file(), "settings": values})
    else:
        click.echo(t("config.file", path=target))
        for key in sorted(values):
            click.echo(f"{pad_display(key, 26)} {values[key]}")


@config_group.command("get", help="Get one effective configuration value.")
@click.argument("key")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_get_cmd(key: str, config_path: str | None, output_format: str) -> None:
    target = _resolve_config_target(config_path)
    try:
        canonical = resolve_config_key(key)
        settings, _ = load_settings(config_path=config_path, use_installed=True)
    except (ValueError, ContextError) as exc:
        raise click.ClickException(str(exc)) from exc
    values = settings_to_dict(settings)
    if canonical not in values:
        raise click.ClickException(
            t("config.invalid_value", key=canonical, expected="a valid http:// or https:// URL")
        )
    value = values[canonical]
    if output_format == "json":
        _emit_json({"path": str(target), "key": canonical, "value": value})
    else:
        click.echo(str(value))


@config_group.command("set", help="Set a configuration value in config.toml.")
@click.argument("key")
@click.argument("value")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_set_cmd(key: str, value: str, config_path: str | None, output_format: str) -> None:
    target = _resolve_config_target(config_path)
    try:
        canonical = resolve_config_key(key)
        parsed = parse_setting_value(canonical, value)
    except ValueError as exc:
        raise click.ClickException(t("config.invalid_value", key=key, expected=str(exc))) from exc
    write_config_setting(target, canonical, parsed)
    values = settings_to_dict(Settings.load(target, None))
    effective = values.get(canonical, parsed)
    if output_format == "json":
        _emit_json({"path": str(target), "key": canonical, "value": effective})
    else:
        click.echo(t("config.saved", key=canonical, value=effective, path=target))


@config_group.command("unset", help="Remove a configuration key from config.toml.")
@click.argument("key")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_unset_cmd(key: str, config_path: str | None, output_format: str) -> None:
    target = _resolve_config_target(config_path)
    try:
        canonical = resolve_config_key(key)
    except ValueError as exc:
        raise click.ClickException(t("config.unknown_key", key=key)) from exc
    removed = remove_config_setting(target, canonical)
    values = settings_to_dict(Settings.load(target, None))
    effective = values.get(canonical, "")
    if output_format == "json":
        _emit_json({"path": str(target), "key": canonical, "value": effective, "removed": removed})
    else:
        click.echo(t("config.removed" if removed else "config.absent", key=canonical, value=effective, path=target))


@config_group.command("init", help="Create a starter config.toml file.")
@click.option("--config", "config_path", default=None)
@click.option("--data-dir", type=click.Path(path_type=Path), default=None)
@click.option("--force", is_flag=True, default=False)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def config_init_cmd(
    config_path: str | None, data_dir: Path | None, force: bool, output_format: str,
) -> None:
    target = _resolve_config_target(config_path)
    if target.is_file() and not force:
        if output_format == "json":
            _emit_json({"path": str(target), "created": False, "reason": "exists"})
        else:
            click.echo(t("config.exists", path=target))
        return
    defaults = Settings()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        starter_config(
            data_root=str(data_dir.expanduser()) if data_dir else "",
            ui_language=defaults.ui_language,
            content_language=defaults.content_language,
            vision_model=defaults.vision_model,
            llm_model=defaults.llm_model,
            vision_workers=defaults.vision_workers,
        ),
        encoding="utf-8",
    )
    if output_format == "json":
        _emit_json({"path": str(target), "created": True})
    else:
        click.echo(t("config.created", path=target))


@config_group.command("edit", help="Open config.toml in $VISUAL / $EDITOR.")
@click.option("--config", "config_path", default=None)
def config_edit_cmd(config_path: str | None) -> None:
    target = _resolve_config_target(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        target.write_text(starter_config(), encoding="utf-8")
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    try:
        subprocess.run([*shlex.split(editor), str(target)], check=False)
    except OSError as exc:
        raise click.ClickException(t("config.editor_failed", editor=editor, message=exc)) from exc


@click.group("cache", help="Inspect or clean the shared local cache.")
def cache_group() -> None:
    pass


@cache_group.command("info", help="Show shared cache location and disk usage.")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def cache_info_cmd(config_path: str | None, output_format: str) -> None:
    from ..core.cache import cache_root, cache_stats, format_bytes

    try:
        settings, _ = load_settings(config_path=config_path, use_installed=True)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    root = cache_root(settings.cache_dir)
    try:
        stats = cache_stats(root)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if output_format == "json":
        _emit_json({"dir": str(root), "files": stats["files"], "bytes": stats["bytes"]})
    else:
        click.echo(t("cache.info", dir=root, files=stats["files"], size=format_bytes(stats["bytes"])))


@cache_group.command("clean", help="Remove files from the shared cache.")
@click.option("--config", "config_path", default=None)
@click.option("-y", "--yes", is_flag=True, default=False, help="Confirm destructive deletion.")
@click.option("--preview", is_flag=True, default=False, help="Show what would be deleted without deleting.")
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def cache_clean_cmd(
    config_path: str | None, yes: bool, preview: bool, output_format: str,
) -> None:
    from ..core.cache import cache_root, cache_stats, clean_cache, format_bytes

    try:
        settings, _ = load_settings(config_path=config_path, use_installed=True)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    root = cache_root(settings.cache_dir)
    try:
        stats = cache_stats(root)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if not yes and not preview:
        raise click.ClickException(t("cache.confirm", dir=root))
    if preview:
        if output_format == "json":
            _emit_json({"dry_run": True, "dir": str(root), "files": stats["files"], "bytes": stats["bytes"]})
        else:
            click.echo(t("cache.dry_run", dir=root, files=stats["files"], size=format_bytes(stats["bytes"])))
        return
    try:
        stats = clean_cache(root)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if output_format == "json":
        _emit_json({"dry_run": False, "cleaned": True, "dir": str(root), "files": stats["files"], "bytes": stats["bytes"]})
    else:
        click.echo(t("cache.cleaned", dir=root, files=stats["files"], size=format_bytes(stats["bytes"])))


@click.command("voices", help="List available voices or preview a voice locally.")
@click.option("--voice-engine", type=click.Choice(["kokoro", "qwen3", "all"]), default="all")
@click.option("--preview", default=None, metavar="VOICE")
@click.option("--gender", type=click.Choice(["female", "male"]), default=None)
@click.option("--text", default=None)
@click.option("--output-path", type=click.Path(path_type=Path), default=None)
@click.option("--no-play", is_flag=True, default=False)
@click.option("--voice-speed", type=float, default=None, help="Speech speed multiplier for preview.")
@click.option("--voice-instructions", default=None, help="Voice style instructions for Qwen3 preview.")
@click.option("--language", type=click.Choice(["zh", "en"]), default=None, help="Set UI and content language.")
@click.option("--content-language", type=click.Choice(["zh", "en"]), default=None, help="Content language.")
@click.option("--voice-language", default=None, metavar="TAG", help="BCP 47 language tag for voiceover.")
@click.option("--config", "config_path", default=None)
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), default="text")
def voices_command(
    voice_engine: str,
    preview: str | None,
    gender: str | None,
    text: str | None,
    output_path: Path | None,
    no_play: bool,
    voice_speed: float | None,
    voice_instructions: str | None,
    language: str | None,
    content_language: str | None,
    voice_language: str | None,
    config_path: str | None,
    output_format: str,
) -> None:
    if output_path is not None and not preview:
        raise click.ClickException(t("error.voices_output_requires_preview"))
    from ..engines.tts import (
        KOKORO_EN_GB_VOICES,
        KOKORO_EN_US_VOICES,
        KOKORO_ZH_VOICES,
        QWEN3_EN_VOICES,
        QWEN3_ZH_VOICES,
        preview_voice,
        voice_metadata,
    )

    if preview:
        engine_override = None if voice_engine == "all" else voice_engine
        overrides: dict[str, Any] = language_overrides({
            "language": language,
            "content_language": content_language,
            "voice_language": voice_language,
        })
        if engine_override is not None:
            overrides["tts_engine"] = engine_override
        if voice_speed is not None:
            overrides["tts_speed"] = voice_speed
        if voice_instructions is not None:
            overrides["tts_instruct"] = voice_instructions
        try:
            settings, _ = load_settings(
                config_path=config_path,
                overrides=overrides or None,
                use_installed=True,
            )
        except ContextError as exc:
            if output_format == "json":
                _emit_json({"ok": False, "voice": preview, "error": str(exc)})
                raise SystemExit(1) from exc
            raise click.ClickException(str(exc)) from exc
        safe_voice = re.sub(r"[^A-Za-z0-9_.-]+", "_", preview).strip("._") or "voice"
        out_wav = (
            output_path.expanduser().resolve()
            if output_path
            else Path(tempfile.gettempdir()) / f"reachreel_preview_{safe_voice}.wav"
        )
        try:
            with contextlib.redirect_stdout(sys.stderr) if output_format == "json" else contextlib.nullcontext():
                duration = preview_voice(
                    preview,
                    settings,
                    text=text,
                    out_wav=out_wav,
                    explicit_engine=engine_override is not None,
                )
        except (RuntimeError, ValueError, OSError) as exc:
            if output_format == "json":
                _emit_json({"ok": False, "voice": preview, "error": str(exc)})
                raise SystemExit(1) from exc
            raise click.ClickException(str(exc)) from exc
        played = False
        if not no_play and output_format != "json" and shutil.which("afplay"):
            subprocess.run(["afplay", str(out_wav)], check=False)
            played = True
        if output_format == "json":
            _emit_json({"ok": True, "voice": preview, "output": str(out_wav), "duration": round(duration, 2), "played": played})
        else:
            click.echo(t("voices.preview_done", voice=preview, path=out_wav, seconds=duration))
        return

    payload: dict[str, Any] = {
        "style_presets": list(STYLE_PRESETS),
        "voices": {
            "kokoro": {"zh-CN": KOKORO_ZH_VOICES, "en-US": KOKORO_EN_US_VOICES, "en-GB": KOKORO_EN_GB_VOICES},
            "qwen3": {"zh-CN": QWEN3_ZH_VOICES, "en-US": QWEN3_EN_VOICES, "en-GB": QWEN3_EN_VOICES},
        },
    }
    if voice_engine != "all":
        payload["voices"] = {voice_engine: payload["voices"][voice_engine]}
    if gender:
        payload["voices"] = {
            engine: {
                tag: [name for name in names if voice_metadata(name)["gender"] == gender]
                for tag, names in groups.items()
            }
            for engine, groups in payload["voices"].items()
        }
    details = {
        name: voice_metadata(name)
        for groups in payload["voices"].values()
        for names in groups.values()
        for name in names
    }
    payload["details"] = details
    if output_format == "json":
        _emit_json(payload)
        return
    click.echo(t("voices.style_presets", presets=", ".join(payload["style_presets"])))
    for engine_name, groups in payload["voices"].items():
        click.echo(f"\n[{engine_name}]")
        for tag, names in groups.items():
            click.echo(f"  {tag}:")
            for name in names:
                meta = details.get(name, {})
                note = f"({meta.get('gender', '')}, {meta.get('tone', '')})" if meta.get("gender") and meta.get("tone") else ""
                click.echo(f"    {name:<16} {note}".rstrip())
    click.echo("\n" + t("voices.preview_hint"))


def register_local_commands(root: click.Group) -> None:
    """Attach local-only host utility commands onto the Click root group."""
    root.add_command(studio_command)
    root.add_command(config_group)
    root.add_command(cache_group)
    root.add_command(voices_command)
