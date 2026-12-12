"""Command line interface."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

from .. import __version__
from ..core.config import CUT_COMPLETIONS, QUALITY_PRESETS, STYLE_PRESETS, Settings
from ..core.paths import config_path as default_config_path
from ..core.progress import path_progress, progress
from ..core.util import LOG, media_filename, pad_display, read_json, setup_logging, sha1_text
from ..domain.catalog import DEFECT_FLAGS, PRESETS, PickOptions
from ..domain.cuts import parse_ranges, parse_timestamp
from ..engines.tts import VOICE_DELIVERY_STYLES
from ..i18n import current_language, negotiate_language, set_language, supported_languages, t
from ..pipeline.orchestrator import (
    EDIT_FORMATS,
    MANIFEST_SCHEMA_VERSION,
    STAGE_ORDER,
    Pipeline,
    affected_stages,
    doctor,
    print_status,
    review_stages,
    settings_changed_stages,
    stage_name,
    workdir_status,
)
from .contract import describe_cli

_SUBTITLE_MODES = {"always-on": True, "selectable": False}
_SUBTITLE_TIMING_ENGINES = {"speech": "mlx-whisper", "segments": "none"}
_CONTENT_LANGUAGES = ("zh", "en")
_VOICE_LANGUAGE_COMMANDS = {"run", "make", "voiceover", "doctor", "voices"}
_CONTENT_LANGUAGE_COMMANDS = _VOICE_LANGUAGE_COMMANDS | {
    "analyze", "script", "subtitle", "scan", "pick", "prepare-post",
}
_SUBCOMMAND_PARSER = partial(argparse.ArgumentParser, allow_abbrev=False)


def _scan_option(argv: list[str], name: str) -> str | None:
    """Find the last ``--name value`` or ``--name=value`` before argparse runs."""
    end = argv.index("--") if "--" in argv else len(argv)
    for index in range(end - 1, -1, -1):
        argument = argv[index]
        if argument == name and index + 1 < end:
            return argv[index + 1]
        if argument.startswith(f"{name}="):
            return argument.split("=", 1)[1]
    return None


@contextlib.contextmanager
def _guard_json_stdout(enabled: bool) -> Iterator[None]:
    """Keep stdout pure JSON by routing third-party prints to stderr."""
    if not enabled:
        yield
        return
    with contextlib.redirect_stdout(sys.stderr):
        yield


def _emit_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _print_cut_suggestions(result: dict[str, Any]) -> None:
    suggestions = result["cut_suggestions"]
    print(t("tune.suggest_count", count=len(suggestions), seconds=result["seconds_saved"]))
    for proposal in suggestions:
        description = t(f"tune.{proposal['reason']}", start=proposal["start"], end=proposal["end"])
        print(f"  - [{proposal['id']}] {description}")
    for warning in result.get("warnings", []):
        print(f"  {warning}")


def _overrides(args: argparse.Namespace) -> dict:
    workspace = getattr(args, "workspace", None)
    language = getattr(args, "language", None)
    return {
        "ui_language": getattr(args, "ui_language", language),
        "content_language": getattr(args, "content_language", language),
        "ollama_url": getattr(args, "ollama_url", None),
        "vision_model": getattr(args, "vision_model", None),
        "llm_model": getattr(args, "llm_model", None),
        "vision_workers": getattr(args, "vision_workers", None),
        "vision_frames_per_shot": getattr(args, "vision_frames", None),
        "vision_frame_dedup": getattr(args, "vision_dedup", None),
        "cut_completion": getattr(args, "cut_completion", None),
        "shot_sensitivity": getattr(args, "shot_sensitivity", None),
        "voice": getattr(args, "voice", None),
        "tts_engine": getattr(args, "voice_engine", None),
        "tts_language": getattr(args, "voice_language", "" if language is not None else None),
        "qwen3_model": getattr(args, "qwen3_model", None),
        "tts_speed": getattr(args, "voice_speed", None),
        "tts_instruct": getattr(args, "voice_instructions", None),
        "tts_ref_audio": getattr(args, "voice_reference_audio", None),
        "tts_ref_text": getattr(args, "voice_reference_text", None),
        "tts_temperature": getattr(args, "tts_temperature", None),
        "tts_top_p": getattr(args, "tts_top_p", None),
        "tts_top_k": getattr(args, "tts_top_k", None),
        "tts_repetition_penalty": getattr(args, "tts_repetition_penalty", None),
        "tts_seed": getattr(args, "tts_seed", None),
        "tts_chunk_pause_seconds": getattr(args, "tts_chunk_pause", None),
        "tts_pitch": getattr(args, "voice_pitch", None),
        "tts_volume": getattr(args, "voice_volume", None),
        "subtitle_model": getattr(args, "subtitle_model", None),
        "style_preset": getattr(args, "narration_preset", None),
        "style": getattr(args, "narration_style", None),
        "script_oral_polish": getattr(args, "oral_polish", None),
        "brief": getattr(args, "video_context", None),
        "narration_density": getattr(args, "narration_amount", None),
        "max_speedup": getattr(args, "max_speedup", None),
        "output_height": getattr(args, "height", None),
        "output_fps": getattr(args, "fps", None),
        "quality": getattr(args, "quality", None),
        "subtitle_size": getattr(args, "subtitle_size", None),
        "subtitle_max_chars": getattr(args, "subtitle_chars_per_line", None),
        "subtitle_preset": getattr(args, "subtitle_preset", None),
        "subtitle_render": getattr(args, "subtitle_style", None),
        "subtitle_outline": getattr(args, "subtitle_outline", None),
        "subtitle_box_padding": getattr(args, "subtitle_background_padding", None),
        "subtitle_margin_v": getattr(args, "subtitle_margin_bottom", None),
        "subtitle_margin_left": getattr(args, "subtitle_margin_left", None),
        "subtitle_margin_right": getattr(args, "subtitle_margin_right", None),
        "bgm_file": getattr(args, "background_music", None),
        "bgm_dir": getattr(args, "background_music_dir", None),
        "bgm_fade_seconds": getattr(args, "background_music_fade_out", None),
        "bgm_volume": getattr(args, "background_music_volume", None),
        "bgm_duck_db": getattr(args, "background_music_reduction", None),
        "ambient_volume": getattr(args, "original_audio_volume", None),
        "ambient_duck_db": getattr(args, "original_audio_reduction", None),
        "loudness": getattr(args, "loudness", None),
        "workspace": str(workspace) if workspace is not None else None,
        "burn_subtitles": _SUBTITLE_MODES.get(getattr(args, "subtitle_mode", None)),
        "cache_dir": getattr(args, "cache_dir", None),
        "cache_enabled": False if getattr(args, "no_cache", None) else None,
    }


def _default_config() -> Path | None:
    """The user configuration in the platform config directory, never the checkout."""
    path = default_config_path()
    return path if path.is_file() else None


def _config_path(args: argparse.Namespace, *, use_installed: bool = False) -> Path | None:
    if explicit := getattr(args, "config", None):
        return Path(explicit).expanduser()
    return _default_config() if use_installed else None


def _settings(args: argparse.Namespace) -> Settings:
    return Settings.load(_config_path(args, use_installed=True), _overrides(args))


def _workdir_context(
    workdir: Path,
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    *,
    require_source: bool = True,
) -> tuple[Path, Settings, dict]:
    workdir = workdir.resolve()
    manifest = read_json(workdir / "manifest.json", {}) or {}
    source = manifest
    if not manifest:
        # Older analysis-only jobs saved their source in scenes.json.
        source = read_json(workdir / "scenes.json", {}) or {}
    video_raw = str(source.get("video", {}).get("path", "") or "").strip()
    video = Path(video_raw) if video_raw else Path()
    if not video_raw or (require_source and not video.is_file()):
        parser.error(t("error.workdir_no_video", workdir=workdir))

    config = _config_path(args)
    old_settings = manifest.get("settings") or {}
    snapshot = manifest.get("settings_snapshot") or {}
    render_settings = manifest.get("render_settings") or {}
    modern = manifest.get("schema_version") == MANIFEST_SCHEMA_VERSION
    saved = {**render_settings, **snapshot} if modern else {**snapshot, **render_settings}
    inherited = {
        **{key: old_settings.get(key) for key in (
            "vision_model", "llm_model", "tts_engine", "voice", "subtitle_model"
        )},
        **saved,
    }
    # The render record stores resolved defaults for QA. Keep automatic values
    # automatic when a new language is selected.
    for key in ("subtitle_font", "subtitle_max_chars"):
        if key in snapshot and not snapshot[key]:
            inherited[key] = snapshot[key]
    settings = Settings.load(config, _overrides(args), inherited=inherited)
    return video, settings, manifest


def _check_output_writable(path: Path, parser: argparse.ArgumentParser) -> None:
    parent = path.parent
    while not parent.exists():
        parent = parent.parent
    if (not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK)
            or (path.exists() and (not path.is_dir() or not os.access(path, os.W_OK | os.X_OK)))):
        parser.error(t("output.unwritable", path=path))


def _resolve_output_dir(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    settings: Settings,
    source: Path,
    default_subdir: Path,
    *,
    preview: Callable[[Path], str] | None = None,
) -> Path:
    """Resolve and authorize an entry command destination without creating it."""
    fallback = args.workspace is None and not settings.workspace_configured
    root = Path(settings.workspace).expanduser().resolve()
    output = (root / default_subdir).resolve()
    if not output.is_relative_to(root):
        parser.error(t("output.escape", path=output, root=root))
    if getattr(args, "dry_run", False):
        return output

    _check_output_writable(output, parser)
    if fallback:
        source_dir = source if source.is_dir() else source.parent
        inside_source = output.is_relative_to(source_dir)
        if inside_source and not args.json:
            print(t("output.inside_source"), file=sys.stderr)
        automated = os.environ.get("CI", "").lower() not in {"", "0", "false"} or bool(
            os.environ.get("CODEX_SANDBOX")
        )
        if not (automated or args.json or args.yes) and sys.stdin.isatty():
            print(t("output.source", source=source), file=sys.stderr)
            if preview is not None:
                print(preview(output), file=sys.stderr)
            print(t("output.destination", path=output), file=sys.stderr)
            print(t("output.confirm", choices="[y/N]" if inside_source else "[Y/n]"),
                  file=sys.stderr, end=" ", flush=True)
            try:
                answer = input().strip().lower()
            except EOFError:
                answer = "no"
            if answer not in {"y", "yes"} and (answer or inside_source):
                parser.exit(1, t("output.cancelled") + "\n")
        elif not args.json:
            LOG.info(t("output.destination", path=output))
    return output


def _check_job_paths(workdir: Path, parser: argparse.ArgumentParser) -> None:
    inputs = [workdir / name for name in ("manifest.json", "scenes.json")]
    if any(not path.resolve().is_relative_to(workdir) for path in inputs):
        parser.error(t("output.escape", path=workdir, root=workdir))


def _source_context(
    args: argparse.Namespace, parser: argparse.ArgumentParser, *,
    name: Callable[[Path, Settings], str] | None = None,
) -> tuple[Path, Path, Settings, dict]:
    source = args.video.expanduser().resolve()
    existing_job = source.is_dir()
    if existing_job:
        if args.workspace is not None:
            parser.error(t("output.work_root_existing_job"))
        workdir = source
        if not getattr(args, "dry_run", False):
            _check_output_writable(workdir, parser)
    else:
        if not source.is_file():
            parser.error(t("error.video_not_found", video=source))
        settings = _settings(args)
        directory = name(source, settings) if name else Pipeline.default_workdir_name(source)
        workdir = _resolve_output_dir(args, parser, settings, source, Path(directory))
    _check_job_paths(workdir, parser)
    if existing_job or any((workdir / name).is_file() for name in ("manifest.json", "scenes.json")):
        video, settings, manifest = _workdir_context(workdir, args, parser)
        if not existing_job and video.resolve() != source:
            parser.error(t("error.workdir_other_video", video=video, current=source))
        return video, workdir, settings, manifest
    return source, workdir, settings, {}


def _add_output_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--workspace", type=Path, help=t("cli.output_work_root"))
    p.add_argument("-y", "--yes", action="store_true", help=t("cli.yes"))


def _add_global_flags(p: Any, command: str = "", *, editing: bool = False) -> None:
    """Allow global flags after subcommands without overriding pre-subcommand values."""
    _add_logging_flags(p, default=argparse.SUPPRESS)
    _add_language_flags(
        p,
        content=command in _CONTENT_LANGUAGE_COMMANDS,
        voice=command in _VOICE_LANGUAGE_COMMANDS,
    )
    p.add_argument(
        "--cache-dir", default=argparse.SUPPRESS, help=t("cli.edit_cache_dir" if editing else "cli.cache_dir")
    )
    p.add_argument(
        "--no-cache",
        action="store_true",
        default=argparse.SUPPRESS,
        help=t("cli.edit_no_cache" if editing else "cli.no_cache"),
    )


def _add_ui_language_flag(p: Any) -> None:
    p.add_argument(
        "--ui-language",
        choices=("zh", *supported_languages()),
        default=argparse.SUPPRESS,
        help=t("cli.ui_language"),
    )


def _add_language_flags(p: Any, *, content: bool, voice: bool, show_job_options: bool = True) -> None:
    def option_help(key: str) -> str:
        return t(key) if show_job_options else argparse.SUPPRESS

    if voice:
        p.add_argument(
            "--language", choices=_CONTENT_LANGUAGES, default=argparse.SUPPRESS,
            help=option_help("cli.language"),
        )
    _add_ui_language_flag(p)
    if content:
        p.add_argument(
            "--content-language",
            choices=_CONTENT_LANGUAGES,
            default=argparse.SUPPRESS,
            help=option_help("cli.content_language"),
        )
    if voice:
        p.add_argument("--voice-language", default=argparse.SUPPRESS, help=option_help("cli.voice_language"))


def _add_logging_flags(p: argparse.ArgumentParser, *, default: bool | str) -> None:
    verbosity = p.add_mutually_exclusive_group()
    verbosity.add_argument("--verbose", action="store_true", default=default, help=t("cli.verbose"))
    verbosity.add_argument("-q", "--quiet", action="store_true", default=default, help=t("cli.quiet"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reachreel",
        allow_abbrev=False,
        description=t("cli.description"),
        epilog=t("cli.quickstart") + "\n" + t("cli.settings_path", path=default_config_path()),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"reachreel {__version__}")
    _add_logging_flags(parser, default=False)
    # Accept job-language options before the subcommand, but list them only
    # in the help and machine-readable contract of commands that support them.
    _add_language_flags(parser, content=True, voice=True, show_job_options=False)
    parser.add_argument("--cache-dir", default=None, help=t("cli.cache_dir"))
    parser.add_argument("--no-cache", action="store_true", default=None, help=t("cli.no_cache"))

    sub = parser.add_subparsers(dest="command", required=True, parser_class=_SUBCOMMAND_PARSER)

    def add_voice_options(target: Any) -> None:
        target.add_argument("--voice", default=None, help=t("cli.voice"))
        target.add_argument(
            "--voice-engine", choices=("kokoro", "qwen3", "say"), help=t("cli.voice_engine"),
        )

    def add_vision_options(target: Any) -> None:
        target.add_argument("--vision-model", default=None, help=t("cli.vision_model"))
        target.add_argument("--vision-workers", type=int, default=None, help=t("cli.vision_workers"))
        target.add_argument("--vision-frames", type=int, default=None, help=t("cli.vision_frames"))
        target.add_argument("--vision-dedup", type=float, default=None, help=t("cli.vision_dedup"))
        target.add_argument("--shot-sensitivity", type=float, default=None, help=t("cli.shot_sensitivity"))

    def add_voice_delivery_options(target: Any) -> None:
        target.add_argument("--voice-speed", type=float, help=t("cli.voice_speed"))
        target.add_argument("--voice-instructions", help=t("cli.voice_instructions"))

    def add_advanced_voice_options(target: Any) -> None:
        target.add_argument("--max-speedup", type=float, help=t("cli.max_speedup"))
        target.add_argument("--voice-pitch", type=float, metavar="SEMITONES", help=t("cli.voice_pitch"))
        target.add_argument("--voice-volume", type=float, metavar="MULTIPLIER", help=t("cli.voice_volume"))
        target.add_argument("--qwen3-model", default=None, help=t("cli.qwen3_model"))
        target.add_argument("--voice-reference-audio", metavar="FILE", help=t("cli.voice_reference_audio"))
        target.add_argument("--voice-reference-text", metavar="TEXT", help=t("cli.voice_reference_text"))
        target.add_argument("--tts-temperature", type=float, default=None, help=t("cli.tts_temperature"))
        target.add_argument("--tts-top-p", type=float, default=None, help=t("cli.tts_top_p"))
        target.add_argument("--tts-top-k", type=int, default=None, help=t("cli.tts_top_k"))
        target.add_argument(
            "--tts-repetition-penalty",
            type=float,
            default=None,
            help=t("cli.tts_repetition_penalty"),
        )
        target.add_argument("--tts-seed", type=int, default=None, help=t("cli.tts_seed"))
        target.add_argument("--tts-chunk-pause", type=float, default=None, help=t("cli.tts_chunk_pause"))

    def add_script_options(target: Any) -> None:
        target.add_argument("--llm-model", default=None, help=t("cli.llm_model"))
        target.add_argument(
            "--narration-preset",
            choices=list(STYLE_PRESETS),
            default=None,
            help=t("cli.narration_preset"),
        )
        target.add_argument("--narration-style", default=None, help=t("cli.narration_style"))
        target.add_argument(
            "--oral-polish",
            action=argparse.BooleanOptionalAction,
            default=None,
            help=t("cli.oral_polish"),
        )
        target.add_argument("--video-context", default=None, help=t("cli.video_context"))
        target.add_argument("--narration-amount", type=float, default=None, help=t("cli.narration_amount"))

    def add_subtitle_mode(target: Any) -> None:
        target.add_argument("--subtitle-mode", choices=tuple(_SUBTITLE_MODES), help=t("cli.subtitle_mode"))

    def add_subtitle_style(target: Any) -> None:
        target.add_argument(
            "--subtitle-style", choices=("outline", "background", "plain"), help=t("cli.subtitle_style"),
        )

    def add_subtitle_layout_options(target: Any) -> None:
        target.add_argument("--subtitle-size", type=int, default=None, help=t("cli.subtitle_size"))
        target.add_argument("--subtitle-chars-per-line", type=int, default=None, help=t("cli.subtitle_chars_per_line"))
        target.add_argument(
            "--subtitle-preset",
            choices=["douyin", "reels", "shorts", "landscape"],
            default=None,
            help=t("cli.subtitle_preset"),
        )
        add_subtitle_style(target)
        target.add_argument("--subtitle-outline", type=float, default=None, help=t("cli.subtitle_outline"))
        target.add_argument(
            "--subtitle-background-padding",
            type=float,
            default=None,
            help=t("cli.subtitle_background_padding"),
        )
        target.add_argument("--subtitle-margin-bottom", type=int, default=None, help=t("cli.subtitle_margin_bottom"))
        target.add_argument(
            "--subtitle-margin-left",
            type=int,
            default=None,
            help=t("cli.subtitle_margin_left"),
        )
        target.add_argument(
            "--subtitle-margin-right",
            type=int,
            default=None,
            help=t("cli.subtitle_margin_right"),
        )

    def add_subtitle_timing(target: Any) -> None:
        target.add_argument(
            "--subtitle-timing",
            choices=tuple(_SUBTITLE_TIMING_ENGINES),
            default="speech",
            help=t("cli.subtitle_timing"),
        )

    def add_subtitle_options(target: Any) -> None:
        add_subtitle_timing(target)
        target.add_argument("--subtitle-model", default=None, help=t("cli.subtitle_model"))
        add_subtitle_layout_options(target)

    def add_audio_options(target: Any) -> None:
        target.add_argument("--background-music", metavar="FILE", help=t("cli.background_music"))
        target.add_argument("--background-music-dir", metavar="DIR", help=t("cli.background_music_dir"))
        target.add_argument(
            "--background-music-fade-out", type=float, metavar="SECONDS", help=t("cli.background_music_fade_out")
        )
        target.add_argument("--no-background-music", action="store_true", help=t("cli.no_background_music"))
        target.add_argument(
            "--background-music-volume", type=float, metavar="MULTIPLIER", help=t("cli.background_music_volume")
        )
        target.add_argument(
            "--background-music-reduction", type=float, metavar="DB", help=t("cli.background_music_reduction")
        )
        target.add_argument(
            "--original-audio-volume", type=float, metavar="MULTIPLIER", help=t("cli.original_audio_volume")
        )
        target.add_argument(
            "--original-audio-reduction", type=float, metavar="DB", help=t("cli.original_audio_reduction")
        )
        target.add_argument("--loudness", type=float, default=None, help=t("cli.loudness"))

    # ---- make ----
    make = sub.add_parser("make", help=t("cli.make"), description=t("cli.make_description"))
    make.add_argument("video", type=Path, metavar="SOURCE", help=t("cli.make_source"))

    make_general = make.add_argument_group(t("cli.group_general"))
    make_general.add_argument("--config", help=t("cli.config"))
    _add_output_flags(make_general)
    _add_global_flags(make_general, "make")

    make_selection = make.add_argument_group(t("cli.group_selection"), description=t("cli.group_selection_desc"))
    make_selection.add_argument("--source-root", type=Path, help=t("batch.source_root"))
    make_selection.add_argument("--keep-clips", metavar="IDS", help=t("batch.keep_clips"))

    make_script = make.add_argument_group(t("cli.group_script"))
    add_script_options(make_script)

    make_tts = make.add_argument_group(t("cli.group_tts"))
    add_voice_options(make_tts)
    add_voice_delivery_options(make_tts)

    make_sub = make.add_argument_group(t("cli.group_subtitles"))
    add_subtitle_mode(make_sub)
    add_subtitle_options(make_sub)

    make_bgm = make.add_argument_group(t("cli.group_audio"))
    add_audio_options(make_bgm)

    make_vision = make.add_argument_group(t("cli.group_vision"))
    make_vision.add_argument("--ollama-url", default=None, help=t("cli.ollama_url"))
    add_vision_options(make_vision)
    make_vision.add_argument("--cut-completion", choices=CUT_COMPLETIONS, help=t("cli.cut_completion"))

    make_video = make.add_argument_group(t("cli.group_video"))
    make_video.add_argument("--height", type=int, default=None, help=t("cli.height"))
    make_video.add_argument("--fps", type=float, default=None, help=t("cli.fps"))
    make_video.add_argument("--quality", choices=QUALITY_PRESETS, default=None, help=t("cli.video_quality"))

    make_exec = make.add_argument_group(t("cli.group_execution"))
    make_exec.add_argument("--dry-run", action="store_true", help=t("cli.dry_run"))
    make_exec.add_argument("--skip-video-check", action="store_true", help=t("cli.skip_video_check"))
    make_exec.add_argument("--fail-on-warning", action="store_true", help=t("cli.fail_on_warning"))
    make_exec.add_argument("--json", action="store_true", help=t("cli.json"))

    make_single = make.add_argument_group(t("cli.group_single_job"), description=t("cli.group_single_job_desc"))
    make_single.add_argument("--review-script", action="store_true", help=t("cli.review_script"))
    make_single.add_argument("--prepare-post", action="store_true", help=t("cli.prepare_post_flag"))
    make_single.add_argument("--only", default=None, help=t("cli.only"))
    make_single.add_argument("--rebuild", action="store_true", help=t("cli.rebuild"))
    make_single.add_argument("--redo-scenes-and-script", action="store_true", help=t("cli.redo_scenes_and_script"))
    add_advanced_voice_options(make.add_argument_group(t("cli.group_voice_advanced")))

    make.set_defaults(subtitle_timing=None)

    # ---- run ----
    auto = sub.add_parser("run", help=t("cli.run"), description=t("cli.run_description"))
    auto.add_argument("video", type=Path, metavar="SOURCE_VIDEO_FOLDER", help=t("catalog.source_dir"))
    auto.add_argument("--config", help=t("cli.config"))
    _add_output_flags(auto)
    _add_global_flags(auto, "run")
    auto.add_argument("--basic", action="store_true", help=t("catalog.basic_scan"))
    auto.add_argument("--theme", default="", help=t("catalog.theme"))
    auto.add_argument("--preset", choices=PRESETS, default="broll", help=t("catalog.preset"))
    auto.add_argument("--top", type=int, help=t("catalog.top"))
    join_mode = auto.add_mutually_exclusive_group()
    join_mode.add_argument("--auto-join", action="store_true", help=t("cli.auto_join"))
    join_mode.add_argument("--join-clip", action="append", nargs="+", metavar="CLIP", help=t("cli.join_clip"))
    edit_mode = auto.add_mutually_exclusive_group()
    edit_mode.add_argument("--edit-only", action="store_true", help=t("cli.edit_only"))
    edit_mode.add_argument("--preview-joins", action="store_true", help=t("cli.preview_joins"))
    auto.add_argument("--join-audio-fade", type=float, default=0.0, metavar="SECONDS", help=t("cli.join_audio_fade"))
    auto.add_argument("--join-detail", action="append", nargs=5, metavar=("JOIN", "X", "Y", "ZOOM", "SECONDS"),
                      help=t("cli.join_detail"))
    add_script_options(auto.add_argument_group(t("cli.group_script")))
    run_voice = auto.add_argument_group(t("cli.group_voice"))
    add_voice_options(run_voice)
    add_voice_delivery_options(run_voice)
    run_voice.add_argument("--voice-gender", choices=("female", "male"), help=t("cli.voice_gender"))
    run_voice.add_argument("--voice-style", choices=tuple(VOICE_DELIVERY_STYLES), help=t("cli.voice_style"))
    auto.add_argument("--dry-run", action="store_true", help=t("cli.dry_run"))
    auto.add_argument("--skip-video-check", action="store_true", help=t("cli.skip_video_check"))
    auto.add_argument("--fail-on-warning", action="store_true", help=t("cli.fail_on_warning"))
    auto.add_argument("--json", action="store_true", help=t("cli.json"))

    # ---- analyze ----
    analyze = sub.add_parser("analyze", help=t("cli.analyze"))
    analyze.add_argument("--config", help=t("cli.config"))
    analyze.add_argument("--ollama-url", help=t("cli.ollama_url"))
    add_vision_options(analyze)
    analyze.add_argument("video", type=Path, metavar="VIDEO_OR_WORKDIR", help=t("cli.video_or_workdir"))
    _add_output_flags(analyze)
    analyze.add_argument("--refresh", action="store_true", help=t("cli.analysis_refresh"))
    analyze.add_argument("--cut-completion", choices=CUT_COMPLETIONS, help=t("cli.cut_completion"))
    analyze.add_argument("--suggest-cuts", action="store_true", help=t("cli.suggest_cuts"))
    analyze.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(analyze, "analyze")

    scan = sub.add_parser("scan", help=t("catalog.scan"))
    scan.add_argument("source_dir", type=Path, help=t("catalog.source_dir"))
    scan.add_argument("--config", help=t("cli.config"))
    _add_output_flags(scan)
    scan.add_argument("--basic", action="store_true", help=t("catalog.basic_scan"))
    scan.add_argument("--include-live-photos", action="store_true", help=t("catalog.include_live_photos"))
    scan.add_argument("--long-clip-split-seconds", type=float, help=t("catalog.split_seconds"))
    scan.add_argument("--vision-model", help=t("cli.vision_model"))
    scan.add_argument("--refresh", action="store_true", help=t("catalog.refresh"))
    scan.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(scan, "scan")

    pick = sub.add_parser("pick", help=t("catalog.pick"))
    pick.add_argument("catalog_dir", type=Path, help=t("catalog.catalog_dir"))
    pick.add_argument("--config", help=t("cli.config"))
    pick.add_argument("--theme", default="", help=t("catalog.theme"))
    pick.add_argument("--preset", choices=PRESETS, default="broll", help=t("catalog.preset"))
    pick.add_argument("--quality", choices=("pick", "keep", "all"), default="all", help=t("catalog.quality"))
    pick.add_argument("--exclude-flags", default="", help=t("catalog.exclude_flags"))
    pick.add_argument("--best-per-group", action="store_true", help=t("catalog.best_per_group"))
    pick.add_argument("--orientation", choices=("vertical", "horizontal"), help=t("catalog.orientation"))
    pick.add_argument("--no-people", action="store_true", help=t("catalog.no_people"))
    speech = pick.add_mutually_exclusive_group()
    speech.add_argument("--has-speech", dest="speech", action="store_true", default=None, help=t("catalog.has_speech"))
    speech.add_argument("--no-speech", dest="speech", action="store_false", help=t("catalog.no_speech"))
    pick.add_argument("--top", type=int, help=t("catalog.top"))
    pick.add_argument("--rerank", action="store_true", help=t("catalog.rerank"))
    pick.add_argument("--name", default="selection", help=t("catalog.selection_name"))
    pick.add_argument("--source-root", type=Path, help=t("catalog.source_root"))
    handoff = pick.add_mutually_exclusive_group()
    handoff.add_argument("--symlink-to", type=Path, help=t("catalog.symlink_to"))
    handoff.add_argument("--copy-to", type=Path, help=t("catalog.copy_to"))
    pick.add_argument("--export-for-editing", type=Path, metavar="DIR", help=t("catalog.export_for_editing"))
    pick.add_argument("--format", choices=EDIT_FORMATS, help=t("catalog.export_format"))
    pick.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(pick, "pick")

    package = sub.add_parser("prepare-post", help=t("cli.prepare_post"))
    package.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    package.add_argument("--config", help=t("cli.config"))
    package.add_argument("--ollama-url", help=t("cli.ollama_url"))
    package.add_argument("--llm-model", help=t("cli.llm_model"))
    package.add_argument("--video-context", help=t("cli.video_context"))
    package.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(package, "prepare-post")

    evidence = sub.add_parser("evidence", help=t("cli.evidence"))
    evidence.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    evidence_kind = evidence.add_mutually_exclusive_group(required=True)
    evidence_kind.add_argument("--scene", type=int, help=t("cli.evidence_scene"))
    evidence_kind.add_argument("--cut-suggestions-file", type=Path, metavar="FILE", help=t("cli.cut_suggestions_file"))
    evidence_kind.add_argument("--rendered-cuts", action="store_true", help=t("cli.evidence_rendered_cuts"))
    evidence.add_argument("--cut-id", metavar="SUGGESTION_ID", help=t("cli.evidence_cut_id"))
    evidence.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(evidence)

    contract = sub.add_parser("contract", help=t("cli.contract"))
    contract.add_argument("--command", dest="command_name", metavar="NAME", help=t("cli.contract_command"))
    contract.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(contract)

    # ---- script ----
    script = sub.add_parser("script", help=t("cli.script"))
    script.add_argument("--config", help=t("cli.config"))
    script.add_argument("--ollama-url", help=t("cli.ollama_url"))
    add_script_options(script)
    script.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    script.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(script, "script")
    add_vision_options(script.add_argument_group(t("cli.group_vision")))

    # ---- voiceover ----
    voiceover = sub.add_parser("voiceover", help=t("cli.voiceover"), description=t("cli.voiceover"))
    voiceover.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    voiceover.add_argument("--config", help=t("cli.config"))
    add_voice_options(voiceover)
    add_voice_delivery_options(voiceover)
    voiceover.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(voiceover, "voiceover")
    voiceover_advanced = voiceover.add_argument_group(t("cli.group_voice_advanced"))
    add_advanced_voice_options(voiceover_advanced)

    # ---- subtitle ----
    subtitle = sub.add_parser("subtitle", help=t("cli.subtitle"))
    subtitle.add_argument("--config", help=t("cli.config"))
    add_subtitle_options(subtitle)
    subtitle.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    subtitle.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(subtitle, "subtitle")

    # ---- mix ----
    mix = sub.add_parser("mix", help=t("cli.mix"))
    mix.add_argument("--config", default=None, help=t("cli.config"))
    add_audio_options(mix)
    mix.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    mix.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(mix)

    # ---- render ----
    render = sub.add_parser("render", help=t("cli.render"))
    render.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    render.add_argument("--config", default=None, help=t("cli.config"))
    add_subtitle_mode(render)
    render.add_argument("--height", type=int, default=None, help=t("cli.render_height"))
    render.add_argument("--fps", type=float, default=None, help=t("cli.render_fps"))
    render.add_argument("--quality", choices=QUALITY_PRESETS, default=None, help=t("cli.video_quality"))
    render.add_argument("--subtitle-size", type=int, default=None, help=t("cli.render_subtitle_size"))
    render.add_argument(
        "--subtitle-preset",
        choices=["douyin", "reels", "shorts", "landscape"],
        default=None,
        help=t("cli.subtitle_preset"),
    )
    add_subtitle_style(render)
    render.add_argument("--subtitle-outline", type=float, default=None, help=t("cli.subtitle_outline"))
    render.add_argument(
        "--subtitle-background-padding",
        type=float,
        default=None,
        help=t("cli.subtitle_background_padding"),
    )
    render.add_argument("--subtitle-margin-bottom", type=int, default=None, help=t("cli.subtitle_margin_bottom"))
    render.add_argument("--subtitle-margin-left", type=int, default=None, help=t("cli.render_margin_left"))
    render.add_argument("--subtitle-margin-right", type=int, default=None, help=t("cli.render_margin_right"))
    render.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(render)

    # ---- export ----
    export = sub.add_parser("export", help=t("cli.export"))
    export.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    export.add_argument("--format", choices=EDIT_FORMATS, default="mp4", help=t("cli.export_format"))
    export.add_argument("--split-narration", action="store_true", help=t("cli.export_split_narration"))
    export.add_argument("--fps", type=float, help=t("cli.export_fps"))
    export.add_argument("--output-dir", type=Path, metavar="DIR", help=t("cli.export_output_dir"))
    export.add_argument("--overwrite", action="store_true", help=t("cli.export_overwrite"))
    export.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(export)

    # ---- import ----
    imp = sub.add_parser("import", help=t("cli.import_cmd"), description=t("cli.import_cmd"))
    imp.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    imp.add_argument("--config", default=None, help=t("cli.config"))
    imp.add_argument("--script", type=Path, default=None, help=t("cli.import_script"))
    imp.add_argument("--subtitles", type=Path, default=None, help=t("cli.import_subtitles"))
    imp.add_argument("--narration-audio", type=Path, metavar="FILE", help=t("cli.import_narration"))
    imp.add_argument(
        "--narration-segment-audio",
        action="append",
        default=[],
        metavar="ID=FILE",
        help=t("cli.import_segment_audio"),
    )
    imp.add_argument("--background-music", type=Path, metavar="FILE", help=t("cli.import_background_music"))
    imp.add_argument("--cut-list", type=Path, metavar="FILE", help=t("cli.import_cut_list"))
    imp.add_argument("--timeline", type=Path, default=None, help=t("cli.import_timeline"))
    imp.add_argument("-u", "--update-video", action="store_true", help=t("cli.update_video"))
    add_subtitle_timing(imp)
    imp.add_argument("--skip-video-check", action="store_true", help=t("cli.skip_video_check"))
    imp.add_argument("--fail-on-warning", action="store_true", help=t("cli.fail_on_warning"))
    imp.add_argument("--dry-run", action="store_true", help=t("cli.preview_edit"))
    imp.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(imp, editing=True)

    # ---- edit ----
    edit = sub.add_parser("edit", help=t("cli.edit"), description=t("cli.edit"))
    edit.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    edit.add_argument("--config", default=None, help=t("cli.config"))

    edit_seg = edit.add_argument_group(t("cli.tune_group_segment"))
    edit_seg.add_argument("-s", "--narration-segment", type=int, metavar="ID", help=t("cli.tune_segment"))
    edit_seg.add_argument("--text", default=None, help=t("cli.tune_text"))
    edit_seg.add_argument("--voice", default=None, help=t("cli.tune_voice"))
    edit_seg.add_argument("--voice-instructions", metavar="TEXT", help=t("cli.tune_instruct"))
    edit_seg.add_argument("--voice-speed", type=float, metavar="MULTIPLIER", help=t("cli.tune_speed"))
    edit_seg.add_argument("--segment-start", metavar="TIME", help=t("cli.tune_start"))
    edit_seg.add_argument("--voice-volume-db", type=float, metavar="DB", help=t("cli.tune_gain_db"))
    edit_seg_state = edit_seg.add_mutually_exclusive_group()
    edit_seg_state.add_argument("--skip-segment", action="store_true", help=t("cli.skip_segment"))
    edit_seg_state.add_argument("--restore-segment", action="store_true", help=t("cli.restore_segment"))
    edit_seg.add_argument("--use-generated-voiceover", action="store_true", help=t("cli.use_generated_voiceover"))

    edit_cuts = edit.add_argument_group(t("cli.tune_group_cuts"))
    edit_cuts.add_argument("--remove-ranges", metavar="RANGES", help=t("cli.tune_cut"))
    edit_cuts.add_argument("--keep-ranges", metavar="RANGES", help=t("cli.tune_keep"))
    edit_cuts.add_argument("--reset-cuts", action="store_true", help=t("cli.tune_reset_cuts"))
    edit_cuts.add_argument("--trim-black-edges", action="store_true", help=t("cli.tune_trim_black"))
    edit_cuts.add_argument("--suggest-cuts", action="store_true", help=t("cli.suggest_cuts"))
    edit_cuts.add_argument("--cut-suggestions-file", type=Path, metavar="FILE", help=t("cli.cut_suggestions_file"))
    edit_cuts.add_argument("--accept-cut", action="append", metavar="SUGGESTION_ID", help=t("cli.accept_cut"))

    edit_exec = edit.add_argument_group(t("cli.tune_group_exec"))
    edit_exec.add_argument("--undo", action="store_true", help=t("cli.tune_undo"))
    edit_exec.add_argument("-u", "--update-video", action="store_true", help=t("cli.update_video"))
    add_subtitle_timing(edit_exec)
    edit_exec.add_argument("--skip-video-check", action="store_true", help=t("cli.skip_video_check"))
    edit_exec.add_argument("--fail-on-warning", action="store_true", help=t("cli.fail_on_warning"))
    edit_exec.add_argument("--dry-run", action="store_true", help=t("cli.preview_edit"))
    edit_exec.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(edit_exec, editing=True)

    # ---- studio ----
    srv = sub.add_parser("studio", help=t("cli.studio"))
    srv.add_argument("workdir", nargs="?", type=Path, default=None, help=t("cli.serve_workdir"))
    srv.add_argument("--workspace", type=Path, default=None, help=t("cli.serve_work_root"))
    srv.add_argument("--host", default="127.0.0.1", help=t("cli.serve_host"))
    srv.add_argument("--port", type=int, default=8760, help=t("cli.serve_port"))
    srv.add_argument("--open", action="store_true", help=t("cli.serve_open"))
    srv.add_argument("--config", default=None, help=t("cli.config"))
    _add_global_flags(srv)

    # ---- check-video ----
    qa = sub.add_parser("check-video", help=t("cli.check_video"))
    qa.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    qa.add_argument("--config", default=None, help=t("cli.qa_config"))
    qa.add_argument("--fail-on-warning", action="store_true", help=t("cli.fail_on_warning"))
    qa.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(qa)

    # ---- status ----
    st = sub.add_parser("status", help=t("cli.status"))
    st.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    st.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(st)

    # ---- doctor ----
    doc = sub.add_parser("doctor", help=t("cli.doctor"))
    doc.add_argument("--config", default=None, help=t("cli.config"))
    add_voice_options(doc)
    doc.add_argument("--qwen3-model", default=None, help=t("cli.qwen3_model"))
    doc.add_argument("--voice-reference-audio", metavar="FILE", help=t("cli.voice_reference_audio"))
    doc.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(doc, "doctor")

    # ---- voices ----
    voices = sub.add_parser("voices", help=t("cli.voices"))
    voices.add_argument(
        "--voice-engine",
        choices=["kokoro", "qwen3", "all"],
        default="all",
        help=t("cli.voices_engine_filter"),
    )
    voices.add_argument("--preview", default=None, metavar="VOICE", help=t("cli.voices_preview"))
    voices.add_argument("--gender", choices=("female", "male"), help=t("cli.voices_gender_filter"))
    voices.add_argument("--text", default=None, help=t("cli.voices_text"))
    voices.add_argument("--output-file", type=Path, metavar="FILE", help=t("cli.voices_output_file"))
    voices.add_argument("--no-play", action="store_true", help=t("cli.voices_no_play"))
    voices.add_argument("--config", default=None, help=t("cli.config"))
    add_voice_delivery_options(voices)
    voices.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(voices, "voices")

    # ---- licenses ----
    licenses = sub.add_parser("licenses", help=t("cli.licenses"))
    licenses.add_argument("workdir", type=Path, help=t("cli.workdir_pos"))
    licenses.add_argument("--output-file", type=Path, metavar="FILE", help=t("cli.licenses_output_file"))
    licenses.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(licenses)

    # ---- cache ----
    cfg = sub.add_parser("config", help=t("cli.config_cmd"), description=t("cli.config_cmd"))
    cfg_sub = cfg.add_subparsers(dest="config_command", required=True, parser_class=_SUBCOMMAND_PARSER)
    cfg_path = cfg_sub.add_parser("path", help=t("cli.config_path_cmd"))
    cfg_path.add_argument("--config", default=None, help=t("cli.config"))
    cfg_path.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cfg_path)
    cfg_list = cfg_sub.add_parser("list", help=t("cli.config_list_cmd"))
    cfg_list.add_argument("--config", default=None, help=t("cli.config"))
    cfg_list.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cfg_list)
    cfg_get = cfg_sub.add_parser("get", help=t("cli.config_get_cmd"))
    cfg_get.add_argument("key", metavar="KEY", help=t("cli.config_key"))
    cfg_get.add_argument("--config", default=None, help=t("cli.config"))
    cfg_get.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cfg_get)
    for name, help_key in (("set", "cli.config_set_cmd"), ("unset", "cli.config_unset_cmd")):
        cfg_write = cfg_sub.add_parser(name, help=t(help_key))
        cfg_write.add_argument("key", metavar="KEY", help=t("cli.config_key"))
        if name == "set":
            cfg_write.add_argument("value", metavar="VALUE", help=t("cli.config_value"))
        cfg_write.add_argument("--config", default=None, help=t("cli.config"))
        cfg_write.add_argument("--json", action="store_true", help=t("cli.json"))
        _add_global_flags(cfg_write)
    cfg_init = cfg_sub.add_parser("init", help=t("cli.config_init_cmd"))
    cfg_init.add_argument("--config", default=None, help=t("cli.config"))
    cfg_init.add_argument("--data-dir", type=Path, metavar="DIR", help=t("cli.data_dir"))
    cfg_init.add_argument("--force", action="store_true", help=t("cli.config_init_force"))
    cfg_init.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cfg_init)
    cfg_edit = cfg_sub.add_parser("edit", help=t("cli.config_edit_cmd"))
    cfg_edit.add_argument("--config", default=None, help=t("cli.config"))
    _add_global_flags(cfg_edit)

    cache = sub.add_parser("cache", help=t("cli.cache"))
    cache_sub = cache.add_subparsers(dest="cache_command", required=True, parser_class=_SUBCOMMAND_PARSER)
    cache_info = cache_sub.add_parser("info", help=t("cli.cache_info"))
    cache_info.add_argument("--config", default=None, help=t("cli.config"))
    cache_info.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cache_info)
    cache_clean = cache_sub.add_parser("clean", help=t("cli.cache_clean"))
    cache_clean.add_argument("--config", default=None, help=t("cli.config"))
    cache_clean.add_argument("-y", "--yes", action="store_true", help=t("cli.cache_clean_yes"))
    cache_clean.add_argument("--dry-run", action="store_true", help=t("cli.cache_clean_dry"))
    cache_clean.add_argument("--json", action="store_true", help=t("cli.json"))
    _add_global_flags(cache_clean)

    return parser


def _parse_segment_audio_args(raw_items: list[str]) -> list[tuple[int, Path]]:
    parsed: list[tuple[int, Path]] = []
    for raw in raw_items:
        if "=" not in raw:
            raise ValueError(t("error.import_segment_audio_format", value=raw))
        id_part, path_part = raw.split("=", 1)
        id_part = id_part.strip()
        path_part = path_part.strip()
        if not id_part.isdigit() or not path_part:
            raise ValueError(t("error.import_segment_audio_format", value=raw))
        parsed.append((int(id_part), Path(path_part)))
    return parsed


def _edit_settings_args(args: argparse.Namespace) -> argparse.Namespace:
    """Keep per-segment voice options out of the job-wide settings."""
    return argparse.Namespace(
        config=args.config,
        cache_dir=getattr(args, "cache_dir", None),
        no_cache=getattr(args, "no_cache", None),
    )


def _apply_pending_stages(
    workdir: Path,
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> tuple[dict[str, Any], int]:
    """Run pending or stale stages after saving an edit or import with ``--update-video``."""
    report = workdir_status(workdir)
    pending = list(report.get("pending_stages") or [])
    if args.skip_video_check:
        pending = [stage for stage in pending if stage != "qa"]
    if not pending:
        return {
            "executed": [],
            "output": report["artifacts"].get("output"),
            "exit_code": 0,
        }, 0
    needs_source = any(stage in {"probe", "profile", "vlm", "mix", "render"} for stage in pending)
    video, settings, manifest = _workdir_context(
        workdir, _edit_settings_args(args), parser, require_source=needs_source
    )
    pipeline = Pipeline(
        video,
        settings,
        workdir=workdir,
        resume=True,
        force=False,
        create_dir=True,
    )
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    with _guard_json_stdout(args.json):
        out = pipeline.run(
            asr_engine=_SUBTITLE_TIMING_ENGINES[args.subtitle_timing],
            burn=settings.burn_subtitles,
            qa=not args.skip_video_check,
            qa_strict=args.fail_on_warning,
            only=pending,
            print_qa=not args.json,
            force_selected=False,
        )
    summary = pipeline.run_summary(out, qa_strict=args.fail_on_warning)
    return summary, int(summary["exit_code"])


def _subtitle_engine(args: argparse.Namespace, manifest: dict | None = None) -> str:
    if getattr(args, "subtitle_timing", None):
        return _SUBTITLE_TIMING_ENGINES[args.subtitle_timing]
    return (manifest or {}).get("subtitle_engine") or "mlx-whisper"


def _choose_run_voice(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    from ..engines.tts import select_builtin_voice, voice_metadata
    from ..prompts import text as prompt_text

    gender, style = args.voice_gender, args.voice_style
    if not any((gender, style, args.voice, args.voice_engine, args.voice_instructions, args.voice_speed)):
        return {}
    if args.voice and gender and voice_metadata(args.voice)["gender"] != gender:
        raise ValueError(t("cli.voice_gender_conflict", voice=args.voice))
    if (gender or style) and not args.voice:
        settings.voice = select_builtin_voice(settings, gender=gender, style=style)
    if style and settings.tts_engine == "qwen3" and not args.voice_instructions:
        settings.tts_instruct = prompt_text(settings.content_language, f"voice_delivery.{style}")
    name = settings.voice or (settings.resolved_say_voice() if settings.tts_engine == "say" else settings.resolved_voice())
    return {"voiceover": {"engine": settings.tts_engine, "voice": name,
                          "style": style, "gender": voice_metadata(name)["gender"]}}


def _make_many(args: argparse.Namespace, parser: argparse.ArgumentParser, *, automatic: bool = False) -> int:
    from ..media.assembly import JoinDetail
    from ..pipeline.batch import BatchOptions, BatchPipeline
    from ..pipeline.batch_review import editorial_rows
    from ..pipeline.catalog import CatalogPipeline

    if not automatic and any((args.only, args.review_script, args.prepare_post,
                              args.rebuild, args.redo_scenes_and_script)):
        parser.error(t("cli.make_one_options"))

    source = args.video.expanduser()
    try:
        with _guard_json_stdout(args.json and not (automatic and args.dry_run)):
            settings = _settings(args)
            artifacts = {}
            preview_selection = None
            manual = getattr(args, "join_clip", None)
            auto_join = getattr(args, "auto_join", False)
            edit_only = getattr(args, "edit_only", False)
            preview_joins = getattr(args, "preview_joins", False)
            join_fade = getattr(args, "join_audio_fade", 0.0)
            details = ()
            if automatic:
                source = source.resolve()
                if not source.is_dir() or any((source / name).is_file() for name in (
                    "manifest.json", "scenes.json", "catalog.json", "batch.json",
                )):
                    raise ValueError(t("cli.run_source", path=source))
                if args.top is not None and args.top < 1:
                    raise ValueError(t("catalog.invalid_top"))
                if manual and (args.basic or args.theme or args.top is not None or args.preset != "broll"):
                    raise ValueError(t("cli.join_pick_options"))
                if (preview_joins or join_fade) and not (auto_join or manual):
                    raise ValueError(t("cli.join_mode_required"))
                if not 0 <= join_fade <= 1:
                    raise ValueError(t("batch.join_fade_bounds"))
                if args.join_detail:
                    if not manual:
                        raise ValueError(t("cli.join_detail_manual"))
                    details = tuple(JoinDetail(int(index), *map(float, values))
                                    for index, *values in args.join_detail)
                    for detail in details:
                        detail.validate(len(manual))
                    if len({detail.join for detail in details}) != len(details):
                        raise ValueError(t("cli.join_detail_repeat"))
                if not (edit_only or preview_joins):
                    artifacts.update(_choose_run_voice(args, settings))
            if automatic and not manual:
                name = source.name or "root"
                catalog_dir = _resolve_output_dir(
                    args, parser, settings, source, Path("catalogs") / name,
                )
                catalog = CatalogPipeline(catalog_dir, settings)
                pick = PickOptions(theme=args.theme.strip(), preset=args.preset, best_per_group=True, top=args.top)
                selection_name = "automatic"
                production = "preview_joins" if preview_joins else "edit_only" if edit_only else "make"
                actions = ["scan", "pick", *(["join"] if auto_join else []), production]
                if args.dry_run:
                    cached = catalog.preview_pick(pick, name=selection_name, source_root=source) if auto_join else None
                else:
                    cached = None
                if args.dry_run and cached is None:
                    plan = {"ok": True, "dry_run": True, "source": str(source),
                            "catalog_dir": str(catalog_dir), "actions": actions, **artifacts}
                    if auto_join:
                        plan["grouping_status"] = "scan_required"
                    if args.json:
                        _emit_json(plan)
                    else:
                        key = "cli.run_join_preview" if auto_join else "cli.run_preview"
                        print(t(key, source=source, catalog=catalog_dir))
                    return 0
                if cached is not None:
                    source, preview_selection = cached
                    artifacts.update(catalog_dir=str(catalog_dir), actions=actions, grouping_status="cached_preview")
                else:
                    catalog.scan(source, tier0_only=args.basic or (edit_only and not auto_join and not args.theme))
                    selection = catalog.pick(pick, name=selection_name)
                    if not selection["count"]:
                        raise ValueError(t("cli.run_empty", review=selection["review"]))
                    artifacts.update(catalog_dir=str(catalog_dir), selection=selection["output"],
                                     review=selection["review"])
                    source = Path(selection["output"])
                args = argparse.Namespace(**{**vars(args), "yes": True})
            elif source.is_dir() and ((source / "catalog.json").is_file() or (source / "batch.json").is_file()):
                raise ValueError(t("cli.make_artifact_folder", path=source))

            batch = BatchPipeline(
                source, settings, source_root=getattr(args, "source_root", None),
                keep_clips=getattr(args, "keep_clips", None), auto_join=auto_join, join_clips=manual,
                preview_selection=preview_selection,
            )
            directory = batch.directory_name
            if edit_only or preview_joins:
                directory = directory.with_name(directory.name + ("-previews" if preview_joins else "-edit-only"))
            output = _resolve_output_dir(args, parser, settings, batch.source_root, directory)
            music = getattr(args, "background_music", None)
            options = BatchOptions(
                asr_engine=_subtitle_engine(args),
                bgm_file=Path(music).expanduser() if music else None,
                no_bgm=getattr(args, "no_background_music", False),
                qa=not args.skip_video_check,
                qa_strict=args.fail_on_warning,
                edit_only=edit_only,
                preview_joins=preview_joins,
                join_audio_fade=join_fade,
                join_details=details,
            )
            result = {**batch.run(output, options, dry_run=args.dry_run), **artifacts}
    except (OSError, RuntimeError, ValueError) as exc:
        if args.json:
            _emit_json({"ok": False, "error": str(exc)})
            return 1
        parser.exit(1, f"{parser.prog}: {exc}\n")
    if args.json:
        _emit_json(result)
    elif args.dry_run:
        print(t("batch.preview", path=result["batch_dir"], count=len(result["items"])))
        for item in result["items"]:
            print(f"  {path_progress(item['error'] or item['workdir'], item['relative_path'])}")
            sequence = item.get("source_sequence")
            if sequence and sequence["duration_sec"] is not None:
                reason = t(f"batch.join_{sequence['reason']}")
                print(f"    {t('batch.join_preview', reason=reason, duration=sequence['duration_sec'])}")
                for clip in sequence["clips"]:
                    print(f"      {t('batch.join_preview_clip', **clip)}")
            for label, value in editorial_rows(item.get("editorial") or {}):
                print(f"    {label} · {value}")
    else:
        print(t("batch.summary", **result["counts"]), file=sys.stderr)
        if preview_joins and not result["items"]:
            print(t("batch.no_join_previews"), file=sys.stderr)
        for item in result["items"]:
            if item["output"]:
                print(item["output"])
            for preview in item.get("join_previews", ()):
                print(preview["path"])
                if alternative := preview.get("detail_preview"):
                    print(t("batch.detail_preview", path=alternative["path"]))
                suggestion = preview["audio_trim_suggestion"]
                if "left_end_sec" in suggestion:
                    print(t("batch.suggest_left_end", id=preview["id"], time=suggestion["left_end_sec"]))
                if "right_start_sec" in suggestion:
                    print(t("batch.suggest_right_start", id=preview["id"], time=suggestion["right_start_sec"]))
        print(result["batch_html"])
        print(result["report"])
    return 0 if result["ok"] else 1


def _continue_job(args: argparse.Namespace, parser: argparse.ArgumentParser, workdir: Path) -> int:
    if not workdir.is_dir():
        parser.error(t("error.workdir_not_found", workdir=workdir))
    report = workdir_status(workdir)
    video, settings, manifest = _workdir_context(workdir, args, parser, require_source=False)
    explicit_fields = None
    if _config_path(args) is None:
        explicit_fields = set(Settings.environment_values())
        explicit_fields.update(key for key, value in _overrides(args).items() if value is not None)
    changed_stages = settings_changed_stages(settings, manifest, explicit_fields)
    if args.no_background_music and not manifest.get("no_bgm"):
        changed_stages.add("mix")
    if args.subtitle_timing and _subtitle_engine(args) != (manifest.get("subtitle_engine") or "mlx-whisper"):
        changed_stages.add("subtitles")
    pending = affected_stages(set(report["pending_stages"]) | changed_stages)
    if args.skip_video_check:
        pending = [stage for stage in pending if stage != "qa"]
    elif (qa := report.get("qa")) and "qa" not in pending and (
        qa["status"] == "fail" or (args.fail_on_warning and qa["status"] == "warn")
    ):
        pending.append("qa")
    if not pending:
        if args.json:
            _emit_json(
                {
                    "ok": True,
                    "exit_code": 0,
                    "complete": True,
                    "dry_run": args.dry_run,
                    "workdir": str(workdir),
                    "output": report["artifacts"].get("output"),
                    "stages_executed": [],
                    "next_stage": None,
                    "next_command": None,
                }
            )
        else:
            print(t("resume.already_complete", workdir=workdir), file=sys.stderr)
            if output := report["artifacts"].get("output"):
                print(output)
        return 0
    if any(stage in {"probe", "profile", "vlm", "mix", "render"} for stage in pending) and not video.is_file():
        parser.error(t("error.workdir_no_video", workdir=workdir))
    pipeline = Pipeline(
        video,
        settings,
        workdir=workdir,
        resume=True,
        force=False,
        create_dir=not args.dry_run,
    )
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    bgm_arg = Path(args.background_music).expanduser() if args.background_music else None
    try:
        if args.dry_run and args.json:
            with _guard_json_stdout(True):
                plan = pipeline.dry_run_plan(
                    pending,
                    qa=not args.skip_video_check,
                    qa_strict=args.fail_on_warning,
                    burn=settings.burn_subtitles,
                    explicit=False,
                    review=False,
                    asr_engine=_subtitle_engine(args, manifest),
                    bgm_file=bgm_arg,
                    no_bgm=args.no_background_music,
                )
            _emit_json(plan)
            return 0
        with _guard_json_stdout(args.json):
            pipeline.run(
                asr_engine=_subtitle_engine(args, manifest),
                bgm_file=bgm_arg,
                no_bgm=args.no_background_music,
                burn=settings.burn_subtitles,
                qa=not args.skip_video_check,
                qa_strict=args.fail_on_warning,
                only=pending,
                dry_run=args.dry_run,
                print_qa=not args.json,
                force_selected=False,
                invalidate_settings_stages=tuple(
                    stage for stage in affected_stages(changed_stages) if stage in pending
                ),
            )
    except (OSError, RuntimeError, ValueError) as exc:
        if args.json:
            _emit_json(
                {
                    "ok": False,
                    "exit_code": 1,
                    "workdir": str(pipeline.workdir),
                    "video": str(pipeline.video),
                    "error": str(exc),
                }
            )
            return 1
        parser.exit(1, f"{parser.prog}: {exc}\n")
    if args.dry_run:
        return 0
    output = pipeline.output_path
    if args.json:
        summary = pipeline.run_summary(output, qa_strict=args.fail_on_warning)
        _emit_json(summary)
        return int(summary["exit_code"])
    print(output)
    if pipeline.qa_report is not None:
        return pipeline.qa_report.exit_code(strict=args.fail_on_warning)
    return 0


def _make_job_name(video: Path, settings: Settings, args: argparse.Namespace) -> str:
    from ..core.cache import video_key
    from ..pipeline.batch import BatchOptions

    options = BatchOptions(_subtitle_engine(args), None, args.no_background_music, True, False)
    key = sha1_text(json.dumps([str(video), video_key(video), options.recipe(settings)]))
    return media_filename(video.stem, suffix=f"_{key}")


def _make_one(args: argparse.Namespace, parser: argparse.ArgumentParser, *, job: bool) -> int:
    from ..pipeline.orchestrator import parse_only

    if args.source_root is not None or args.keep_clips is not None:
        parser.error(t("cli.make_selection_options"))
    explicit_stages = any((args.only, args.review_script, args.prepare_post, args.rebuild, args.redo_scenes_and_script))
    if job and not explicit_stages:
        if args.workspace is not None:
            parser.error(t("output.work_root_existing_job"))
        workdir = args.video.expanduser().resolve()
        _check_job_paths(workdir, parser)
        return _continue_job(args, parser, workdir)

    try:
        only = parse_only(args.only)
    except ValueError as exc:
        parser.error(str(exc))
    if args.review_script and only is not None and "script" not in only:
        parser.error(t("error.review_script_needs_script"))
    try:
        video, workdir, settings, manifest = _source_context(args, parser, name=partial(_make_job_name, args=args))
    except (OSError, RuntimeError, ValueError) as exc:
        if args.json:
            _emit_json({"ok": False, "exit_code": 1, "error": str(exc)})
            return 1
        parser.exit(1, f"{parser.prog}: {exc}\n")
    if manifest and not explicit_stages:
        return _continue_job(args, parser, workdir)
    pipeline = Pipeline(
        video,
        settings,
        workdir=workdir,
        resume=not args.redo_scenes_and_script,
        force=args.rebuild,
        create_dir=not args.dry_run,
    )
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    bgm_arg = Path(args.background_music).expanduser() if args.background_music else None
    if args.dry_run and args.json:
        selected = (
            review_stages(only or list(STAGE_ORDER))
            if args.review_script
            else only
        )
        try:
            with _guard_json_stdout(True):
                plan = pipeline.dry_run_plan(
                    selected,
                    qa=not args.skip_video_check,
                    qa_strict=args.fail_on_warning,
                    burn=settings.burn_subtitles,
                    explicit=only is not None,
                    review=args.review_script,
                    asr_engine=_subtitle_engine(args, manifest),
                    bgm_file=bgm_arg,
                    no_bgm=args.no_background_music,
                    package=args.prepare_post,
                )
        except RuntimeError as exc:
            _emit_json(
                {
                    "ok": False,
                    "exit_code": 1,
                    "dry_run": True,
                    "workdir": str(pipeline.workdir),
                    "video": str(pipeline.video),
                    "error": str(exc),
                }
            )
            return 1
        _emit_json(plan)
        return 0
    try:
        with _guard_json_stdout(args.json):
            out = pipeline.run(
                asr_engine=_subtitle_engine(args, manifest),
                bgm_file=bgm_arg,
                no_bgm=args.no_background_music,
                burn=settings.burn_subtitles,
                qa=not args.skip_video_check,
                qa_strict=args.fail_on_warning,
                only=only,
                dry_run=args.dry_run,
                review_script=args.review_script,
                package=args.prepare_post,
                print_qa=not args.json,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        if args.json:
            _emit_json(
                {
                    "ok": False,
                    "exit_code": 1,
                    "dry_run": False,
                    "workdir": str(pipeline.workdir),
                    "video": str(pipeline.video),
                    "error": str(exc),
                }
            )
            return 1
        parser.exit(1, f"{parser.prog}: {exc}\n")
    if args.dry_run:
        return 0
    if args.json:
        summary = pipeline.run_summary(
            out,
            review_script=args.review_script,
            qa_strict=args.fail_on_warning,
        )
        _emit_json(summary)
        return int(summary["exit_code"])
    print(out)
    if pipeline.qa_report is not None:
        return pipeline.qa_report.exit_code(strict=args.fail_on_warning)
    return 0

def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    explicit = _scan_option(argv, "--config")
    config_path = Path(explicit).expanduser() if explicit else _default_config()
    config_language = None
    if config_path:
        try:
            config_language = Settings.load(config_path).ui_language
        except Exception:  # noqa: BLE001 - config errors are reported later
            config_language = None
    set_language(
        negotiate_language(
            explicit=_scan_option(argv, "--ui-language") or _scan_option(argv, "--language"),
            config_language=config_language,
        )
    )
    parser = build_parser()
    if not argv:
        parser.print_help()
        return 2
    args = parser.parse_args(argv)
    # `config init` and `config set` are how a settings file comes into being,
    # so they must accept a path that does not exist yet.
    creates_config = args.command == "config" and getattr(args, "config_command", "") in {"init", "set", "edit"}
    if (
        (provided_config := _config_path(args)) is not None
        and not provided_config.is_file()
        and not creates_config
    ):
        message = t("error.config_missing", path=provided_config)
        if getattr(args, "json", False):
            _emit_json({"ok": False, "exit_code": 1, "error": message})
            return 1
        parser.error(message)
    if args.verbose and args.quiet:
        parser.error(t("error.verbosity_conflict"))
    for option, commands in (
        ("language", _VOICE_LANGUAGE_COMMANDS),
        ("content-language", _CONTENT_LANGUAGE_COMMANDS),
        ("voice-language", _VOICE_LANGUAGE_COMMANDS),
    ):
        if args.command not in commands and hasattr(args, option.replace("-", "_")):
            parser.error(t("error.command_language", command=args.command, option=f"--{option}"))
    if args.command == "contract":
        try:
            report = describe_cli(parser, args.command_name)
        except KeyError as exc:
            parser.error(t("error.contract_command", name=exc.args[0]))
        if args.json:
            _emit_json(report)
        else:
            print(t("cli.contract_json_hint"))
            print("\n".join(report["commands"]))
        return 0
    setup_logging(args.verbose, quiet=args.quiet or getattr(args, "json", False))

    if args.command == "doctor":
        settings = _settings(args)
        return doctor(
            settings, as_json=args.json, config_path=_config_path(args, use_installed=True)
        )

    if args.command == "voices":
        if args.output_file is not None and not args.preview:
            parser.error(t("error.voices_output_requires_preview"))
        from ..engines.tts import (
            KOKORO_EN_GB_VOICES,
            KOKORO_EN_US_VOICES,
            KOKORO_ZH_VOICES,
            QWEN3_EN_VOICES,
            QWEN3_ZH_VOICES,
            preview_voice,
            voice_metadata,
        )

        if args.preview:
            engine_override = None if args.voice_engine == "all" else args.voice_engine
            settings = Settings.load(
                _config_path(args, use_installed=True),
                {
                    **_overrides(args),
                    "tts_engine": engine_override,
                },
            )
            safe_voice = re.sub(r"[^A-Za-z0-9_.-]+", "_", args.preview).strip("._") or "voice"
            out_wav = (
                args.output_file.expanduser().resolve()
                if args.output_file
                else Path(tempfile.gettempdir()) / f"reachreel_preview_{safe_voice}.wav"
            )
            try:
                with _guard_json_stdout(args.json):
                    duration = preview_voice(
                        args.preview,
                        settings,
                        text=args.text,
                        out_wav=out_wav,
                        explicit_engine=engine_override is not None,
                    )
            except (RuntimeError, ValueError, OSError) as exc:
                if args.json:
                    _emit_json({"ok": False, "voice": args.preview, "error": str(exc)})
                    return 1
                parser.exit(1, f"{parser.prog}: {exc}\n")
            played = False
            if not args.no_play and not args.json and shutil.which("afplay"):
                subprocess.run(["afplay", str(out_wav)], check=False)
                played = True
            if args.json:
                _emit_json(
                    {
                        "ok": True,
                        "voice": args.preview,
                        "output": str(out_wav),
                        "duration": round(duration, 2),
                        "played": played,
                    }
                )
            else:
                print(t("voices.preview_done", voice=args.preview, path=out_wav, seconds=duration))
            return 0

        payload: dict[str, Any] = {
            "style_presets": list(STYLE_PRESETS),
            "voices": {
                "kokoro": {
                    "zh-CN": KOKORO_ZH_VOICES,
                    "en-US": KOKORO_EN_US_VOICES,
                    "en-GB": KOKORO_EN_GB_VOICES,
                },
                "qwen3": {
                    "zh-CN": QWEN3_ZH_VOICES,
                    "en-US": QWEN3_EN_VOICES,
                    "en-GB": QWEN3_EN_VOICES,
                },
            },
        }
        if args.voice_engine != "all":
            payload["voices"] = {args.voice_engine: payload["voices"][args.voice_engine]}
        if args.gender:
            payload["voices"] = {
                engine: {tag: [name for name in names if voice_metadata(name)["gender"] == args.gender]
                         for tag, names in groups.items()}
                for engine, groups in payload["voices"].items()
            }
        details = {
            name: voice_metadata(name)
            for groups in payload["voices"].values()
            for names in groups.values()
            for name in names
        }
        payload["details"] = details
        if args.json:
            _emit_json(payload)
            return 0
        print(t("voices.style_presets", presets=", ".join(payload["style_presets"])))
        for engine_name, groups in payload["voices"].items():
            print(f"\n[{engine_name}]")
            for tag, names in groups.items():
                print(f"  {tag}:")
                for name in names:
                    meta = details.get(name, {})
                    gender = meta.get("gender", "")
                    tone = meta.get("tone", "")
                    note = f"({gender}, {tone})" if gender and tone else ""
                    print(f"    {name:<16} {note}".rstrip())
        print("\n" + t("voices.preview_hint"))
        return 0

    if args.command == "status":
        workdir = args.workdir.expanduser().resolve()
        if not workdir.is_dir():
            parser.error(t("error.workdir_not_found", workdir=workdir))
        try:
            report = workdir_status(workdir)
        except RuntimeError as exc:
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(report)
        else:
            print_status(report)
        return 0

    if args.command == "make":
        source = args.video.expanduser().resolve()
        job = source.is_dir() and any((source / name).is_file() for name in ("manifest.json", "scenes.json"))
        if (source.is_dir() and not job) or source.suffix.lower() == ".json":
            return _make_many(args, parser)
        return _make_one(args, parser, job=job)

    if args.command == "run":
        return _make_many(args, parser, automatic=True)

    if args.command == "analyze":
        video, workdir, settings, _ = _source_context(args, parser)
        pipeline = Pipeline(video, settings, workdir=workdir, force=args.refresh)
        suggestions = {}
        try:
            with _guard_json_stdout(args.json):
                elapsed_seconds = pipeline.stage_analyze()
                if args.suggest_cuts:
                    with progress(t("progress.cut_suggestions"), path=pipeline.video):
                        suggestions = pipeline.suggest_cuts()
        except (OSError, RuntimeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "workdir": str(pipeline.workdir), "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(
                {
                    "ok": True,
                    "stage": "analyze",
                    "workdir": str(pipeline.workdir),
                    "profile": str(pipeline.profile_path),
                    "output": str(pipeline.scenes_path),
                    "elapsed_seconds": elapsed_seconds,
                    "quality_flags": [flag.to_dict() for flag in pipeline.quality_flags],
                    **suggestions,
                }
            )
        else:
            print(pipeline.scenes_path)
            if suggestions:
                _print_cut_suggestions(suggestions)
        return 0

    if args.command == "scan":
        from math import isfinite

        source = args.source_dir.expanduser().resolve()
        if not source.is_dir():
            parser.error(t("catalog.source_missing", path=source))
        split_seconds = args.long_clip_split_seconds
        if split_seconds is not None and (not isfinite(split_seconds) or split_seconds <= 0):
            parser.error(t("catalog.invalid_split"))
        inventory = None

        def preview(destination: Path) -> str:
            nonlocal inventory
            inventory = CatalogPipeline.discover(source, destination)
            return inventory.summary()

        try:
            with _guard_json_stdout(args.json):
                from ..pipeline.catalog import CatalogPipeline

                settings = _settings(args)
                output = _resolve_output_dir(
                    args, parser, settings, source, Path("catalogs") / (source.name or "root"),
                    preview=preview,
                )
                catalog = CatalogPipeline(output, settings).scan(
                    source, tier0_only=args.basic, include_live_photos=args.include_live_photos,
                    split_seconds=split_seconds, force=args.refresh, inventory=inventory,
                )
        except (OSError, RuntimeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        review = output / "review.html"
        if args.json:
            _emit_json({"ok": True, "catalog_dir": str(output), "catalog": str(output / "catalog.json"),
                        "output": str(review), "summary": catalog.summary})
        else:
            print(t("catalog.discovery", videos=catalog.summary["videos"], images=catalog.summary["images_skipped"]),
                  file=sys.stderr)
            print(review)
        return 0

    if args.command == "pick":
        flags = tuple(flag.strip() for flag in args.exclude_flags.split(",") if flag.strip())
        unknown = set(flags) - set(DEFECT_FLAGS)
        if unknown:
            parser.error(t("catalog.unknown_flags", flags=", ".join(sorted(unknown))))
        if args.top is not None and args.top < 1:
            parser.error(t("catalog.invalid_top"))
        if args.format is not None and args.export_for_editing is None:
            parser.error(t("catalog.format_requires_export"))
        options = PickOptions(
            theme=args.theme.strip(), preset=args.preset, quality=args.quality, exclude_flags=flags,
            best_per_group=args.best_per_group, orientation=args.orientation, no_people=args.no_people,
            has_speech=args.speech, top=args.top, rerank=args.rerank,
        )
        try:
            with _guard_json_stdout(args.json):
                from ..pipeline.catalog import CatalogPipeline

                result = CatalogPipeline(args.catalog_dir, _settings(args)).pick(
                    options, name=args.name, source_root=args.source_root, symlink_to=args.symlink_to,
                    copy_to=args.copy_to, export_edit=args.export_for_editing, video_format=args.format or "mp4",
                )
        except (OSError, RuntimeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(result)
        else:
            print(result["review"])
            for path in result["handoff"].values():
                print(path)
        return 0

    if args.command == "prepare-post":
        workdir = args.workdir.expanduser().resolve()
        if any(not (workdir / name).resolve().is_relative_to(workdir)
               for name in ("manifest.json", "scenes.json")):
            parser.error(t("error.package_path"))
        video, settings, _ = _workdir_context(workdir, args, parser)
        pipeline = Pipeline(video, settings, workdir=workdir, create_dir=False)
        try:
            with _guard_json_stdout(args.json):
                report = pipeline.export_publishing_package()
        except (OSError, RuntimeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "workdir": str(workdir), "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(report)
        else:
            print(report["metadata"])
        return 0

    if args.command == "evidence":
        video, settings, _ = _workdir_context(args.workdir, args, parser)
        pipeline = Pipeline(video, settings, workdir=args.workdir, create_dir=False)
        try:
            if (args.cut_suggestions_file is None) != (args.cut_id is None):
                raise ValueError(t("error.evidence_cut_args"))
            if args.cut_suggestions_file is not None:
                preview = json.loads(args.cut_suggestions_file.read_text(encoding="utf-8"))
                report = pipeline.export_cut_review(preview, args.cut_id)
            elif args.rendered_cuts:
                report = pipeline.export_rendered_cut_review()
            else:
                report = pipeline.export_evidence(args.scene)
        except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            if args.json:
                _emit_json({"ok": False, "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(report)
        else:
            print(report["index"])
        return 0

    if args.command in {"script", "voiceover", "subtitle", "mix", "render"}:
        stage = "tts" if args.command == "voiceover" else args.command
        require_source = args.command in {"mix", "render"}
        video, settings, manifest = _workdir_context(
            args.workdir, args, parser, require_source=require_source
        )
        pipeline = Pipeline(video, settings, workdir=args.workdir, resume=True, force=False)
        bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
        pipeline.bgm_source = Path(bgm_source) if bgm_source else None

        try:
            with _guard_json_stdout(args.json):
                if args.command == "script":
                    pipeline.stage_script(
                        refresh_analysis=any(
                            getattr(args, option) is not None
                            for option in (
                                "ollama_url", "vision_model", "vision_workers", "vision_frames",
                                "vision_dedup", "shot_sensitivity",
                            )
                        )
                    )
                    out_path = pipeline.script_path
                elif args.command == "voiceover":
                    pipeline.stage_tts()
                    out_path = pipeline.timeline_path
                elif args.command == "subtitle":
                    pipeline.stage_subtitle(asr_engine=_SUBTITLE_TIMING_ENGINES[args.subtitle_timing])
                    out_path = pipeline.subtitles_path
                elif args.command == "mix":
                    pipeline.stage_mix(
                        bgm_file=Path(args.background_music).expanduser() if args.background_music else None,
                        no_bgm=args.no_background_music,
                    )
                    out_path = pipeline.mix_path
                else:
                    out_path = pipeline.run(only="render", burn=settings.burn_subtitles)
        except RuntimeError as exc:
            if args.json:
                _emit_json(
                    {
                        "ok": False,
                        "stage": stage,
                        "workdir": str(pipeline.workdir),
                        "error": str(exc),
                    }
                )
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            payload = {
                "ok": True,
                "stage": stage,
                "workdir": str(pipeline.workdir),
                "output": str(out_path),
            }
            if args.command == "render":
                payload["burned_subtitles"] = pipeline.burned_subtitles
            if args.command == "script" and pipeline.narration_status is not None:
                payload["narration_status"] = pipeline.narration_status
            _emit_json(payload)
        elif args.command == "render":
            print(f"{out_path} (burned={pipeline.burned_subtitles})")
        else:
            print(out_path)
        return 0

    if args.command == "export":
        workdir = args.workdir.expanduser().resolve()
        if not (workdir / "manifest.json").resolve().is_relative_to(workdir):
            parser.error(t("error.export_artifact_escape", name="manifest.json"))
        video, settings, _ = _workdir_context(workdir, args, parser)
        pipeline = Pipeline(video, settings, workdir=workdir, create_dir=False)
        narration_mode = "segments" if args.split_narration else "track"
        try:
            with (
                _guard_json_stdout(args.json),
                progress(t("progress.export"), path=pipeline.video),
            ):
                out = pipeline.export_edit(
                    destination=args.output_dir,
                    video_format=args.format,
                    narration_mode=narration_mode,
                    overwrite=args.overwrite,
                )
        except (OSError, RuntimeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "workdir": str(workdir), "error": str(exc)})
                return 1
            parser.error(str(exc))
        if args.json:
            _emit_json(
                {
                    "ok": True,
                    "workdir": str(workdir),
                    "output": str(out),
                    "format": args.format,
                    "narration_mode": narration_mode,
                }
            )
        else:
            print(out)
        return 0

    if args.command == "import":
        workdir = args.workdir.expanduser().resolve()
        update_video = args.update_video and not args.dry_run
        if not workdir.is_dir():
            parser.error(t("error.workdir_not_found", workdir=workdir))
        video, settings, manifest = _workdir_context(
            workdir, _edit_settings_args(args), parser, require_source=False
        )
        pipeline = Pipeline(
            video, settings, workdir=workdir, resume=True, force=False, create_dir=False
        )
        bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
        if bgm_source:
            pipeline.bgm_source = Path(bgm_source)
        try:
            seg_audio = _parse_segment_audio_args(args.narration_segment_audio)
            label = t("progress.import_preview" if args.dry_run else "progress.import_artifacts")
            with _guard_json_stdout(args.json), progress(label, path=pipeline.video):
                result = pipeline.import_artifacts(
                    script_file=args.script,
                    subtitles_file=args.subtitles,
                    narration_file=args.narration_audio,
                    segment_audio=seg_audio,
                    bgm_file=args.background_music,
                    cuts_file=args.cut_list,
                    timeline_file=args.timeline,
                    dry_run=args.dry_run,
                )
            exit_code = 0
            if update_video:
                run_result, exit_code = _apply_pending_stages(workdir, args, parser)
                result["apply"] = run_result
                result["exit_code"] = exit_code
                result["ok"] = exit_code == 0
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "workdir": str(workdir), "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(result)
            return exit_code
        if args.dry_run:
            print(t("import_cmd.dry_run_done", workdir=workdir, count=len(result["imported"])))
        else:
            print(t("import_cmd.done", workdir=workdir, count=len(result["imported"])))
        for warn in result.get("warnings") or []:
            print(f"  warning: {warn}")
        if result.get("affected_stages") and not update_video:
            print(t("import_cmd.affected", stages=", ".join(map(stage_name, result["affected_stages"]))))
            if not args.dry_run and result.get("resume_command"):
                print(t("import_cmd.next_hint", command=result["resume_command"]))
        elif update_video and result.get("apply", {}).get("output"):
            print(result["apply"]["output"])
        return exit_code

    if args.command == "edit":
        workdir = args.workdir.expanduser().resolve()
        update_video = args.update_video and not args.dry_run
        if not workdir.is_dir():
            parser.error(t("error.workdir_not_found", workdir=workdir))
        video, settings, manifest = _workdir_context(
            workdir, _edit_settings_args(args), parser, require_source=False
        )
        pipeline = Pipeline(
            video, settings, workdir=workdir, resume=True, force=False, create_dir=False
        )
        bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
        if bgm_source:
            pipeline.bgm_source = Path(bgm_source)
        try:
            if args.suggest_cuts:
                if any(value is not None for value in (
                    args.narration_segment, args.text, args.voice, args.voice_instructions,
                    args.voice_speed, args.segment_start, args.voice_volume_db, args.cut_suggestions_file, args.accept_cut,
                )) or any((
                    args.skip_segment, args.restore_segment, args.use_generated_voiceover, args.remove_ranges,
                    args.keep_ranges, args.trim_black_edges, args.undo, args.reset_cuts, args.update_video,
                )):
                    raise ValueError(t("error.suggest_cuts_preview_only"))
                with (
                    _guard_json_stdout(args.json),
                    progress(t("progress.cut_suggestions"), path=pipeline.video),
                ):
                    preview = pipeline.suggest_cuts()
                if args.json:
                    _emit_json(preview)
                else:
                    _print_cut_suggestions(preview)
                return 0
            start_val: float | str | None = None
            if args.segment_start is not None:
                start_val = (
                    "auto"
                    if args.segment_start.strip().lower() == "auto"
                    else parse_timestamp(args.segment_start)
                )
            enabled_val: bool | None = (
                True if args.restore_segment else False if args.skip_segment else None
            )
            cut_ranges = parse_ranges(args.remove_ranges) if args.remove_ranges else None
            keep_ranges = parse_ranges(args.keep_ranges) if args.keep_ranges else None
            suggestions_file = args.cut_suggestions_file
            cut_preview = json.loads(suggestions_file.read_text(encoding="utf-8")) if suggestions_file else None
            label = t("progress.edit_preview" if args.dry_run else "progress.edit")
            with _guard_json_stdout(args.json), progress(label, path=pipeline.video):
                result = pipeline.tune(
                    segment_id=args.narration_segment,
                    text=args.text,
                    voice=args.voice,
                    instruct=args.voice_instructions,
                    speed=args.voice_speed,
                    start=start_val,
                    gain_db=args.voice_volume_db,
                    enabled=enabled_val,
                    clear_audio_override=args.use_generated_voiceover,
                    cut_ranges=cut_ranges,
                    keep_ranges=keep_ranges,
                    reset_cuts=args.reset_cuts,
                    trim_black=args.trim_black_edges,
                    cut_preview=cut_preview,
                    accepted_cut_ids=args.accept_cut,
                    undo=args.undo,
                    dry_run=args.dry_run,
                )
            exit_code = 0
            if update_video:
                run_result, exit_code = _apply_pending_stages(workdir, args, parser)
                result["apply"] = run_result
                result["exit_code"] = exit_code
                result["ok"] = exit_code == 0
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            if args.json:
                _emit_json({"ok": False, "workdir": str(workdir), "error": str(exc)})
                return 1
            parser.exit(1, f"{parser.prog}: {exc}\n")
        if args.json:
            _emit_json(result)
            return exit_code
        if args.dry_run:
            changes = result.get("restored" if args.undo else "changes", [])
            print(t("tune.dry_run_done", workdir=workdir, count=len(changes)))
        elif args.undo:
            print(t("tune.undone", snapshot=result.get("snapshot", ""), workdir=workdir))
        else:
            print(t("tune.done", workdir=workdir, count=len(result.get("changes") or [])))
        for item in result.get("changes") or []:
            print(f"  - {item}")
        for warn in result.get("warnings") or []:
            print(f"  warning: {warn}")
        if result.get("affected_stages") and not update_video:
            print(t("tune.affected", stages=", ".join(map(stage_name, result["affected_stages"]))))
            if not args.dry_run and result.get("resume_command"):
                print(t("tune.next_hint", command=result["resume_command"]))
        elif update_video and result.get("apply", {}).get("output"):
            print(result["apply"]["output"])
        return exit_code

    if args.command == "studio":
        from ..server import serve_studio

        settings = _settings(args)
        pinned = args.workdir.expanduser().resolve() if args.workdir else None
        if pinned is not None and not pinned.is_dir():
            parser.error(t("error.workdir_not_found", workdir=pinned))
        if args.workspace is not None:
            work_root = args.workspace.expanduser().resolve()
        elif pinned is not None:
            work_root = pinned.parent
        else:
            work_root = Path(settings.workspace).expanduser().resolve()
        return serve_studio(
            work_root=work_root,
            pinned_workdir=pinned,
            config_path=_config_path(args),
            host=args.host,
            port=args.port,
            open_browser=args.open,
            default_lang=current_language(),
        )

    if args.command == "config":
        from ..core.config import (
            parse_setting_value,
            remove_config_setting,
            resolve_config_key,
            settings_to_dict,
            starter_config,
            write_config_setting,
        )

        target = _config_path(args) or default_config_path()
        action = args.config_command
        if action == "path":
            if args.json:
                _emit_json({"path": str(target), "exists": target.is_file()})
            else:
                print(target)
            return 0
        if action == "list":
            settings = _settings(args)
            values = settings_to_dict(settings)
            if args.json:
                _emit_json({"path": str(target), "exists": target.is_file(), "settings": values})
            else:
                print(t("config.file", path=target))
                for key in sorted(values):
                    print(f"{pad_display(key, 26)} {values[key]}")
            return 0
        if action == "get":
            try:
                key = resolve_config_key(args.key)
            except ValueError:
                parser.error(t("config.unknown_key", key=args.key))
            value = settings_to_dict(_settings(args))[key]
            if args.json:
                _emit_json({"path": str(target), "key": key, "value": value})
            else:
                print(value)
            return 0
        if action == "set":
            try:
                key = resolve_config_key(args.key)
                value = parse_setting_value(key, args.value)
            except ValueError as exc:
                parser.error(t("config.invalid_value", key=args.key, expected=str(exc)))
            write_config_setting(target, key, value)
            # Re-read through the loader so normalization and anchoring apply.
            effective = settings_to_dict(Settings.load(target, None))[key]
            if args.json:
                _emit_json({"path": str(target), "key": key, "value": effective})
            else:
                print(t("config.saved", key=key, value=effective, path=target))
            return 0
        if action == "unset":
            try:
                key = resolve_config_key(args.key)
            except ValueError:
                parser.error(t("config.unknown_key", key=args.key))
            removed = remove_config_setting(target, key)
            effective = settings_to_dict(Settings.load(target, None))[key]
            if args.json:
                _emit_json({"path": str(target), "key": key, "value": effective, "removed": removed})
            else:
                print(t("config.removed" if removed else "config.absent", key=key, value=effective, path=target))
            return 0
        if action == "init":
            if target.is_file() and not args.force:
                if args.json:
                    _emit_json({"path": str(target), "created": False, "reason": "exists"})
                else:
                    print(t("config.exists", path=target))
                return 0
            defaults = Settings()
            data_root = str(args.data_dir.expanduser()) if args.data_dir else ""
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                starter_config(
                    data_root=data_root,
                    ui_language=defaults.ui_language,
                    content_language=defaults.content_language,
                    vision_model=defaults.vision_model,
                    llm_model=defaults.llm_model,
                    vision_workers=defaults.vision_workers,
                ),
                encoding="utf-8",
            )
            if args.json:
                _emit_json({"path": str(target), "created": True})
            else:
                print(t("config.created", path=target))
            return 0
        if action == "edit":
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                target.write_text(starter_config(), encoding="utf-8")
            editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
            try:
                subprocess.run([*shlex.split(editor), str(target)], check=False)
            except OSError as exc:
                parser.error(t("config.editor_failed", editor=editor, message=exc))
            return 0
        return 1

    if args.command == "cache":
        from ..core.cache import cache_root, cache_stats, clean_cache, format_bytes

        settings = _settings(args)
        root = cache_root(settings.cache_dir)
        stats = cache_stats(root)
        if args.cache_command == "info":
            if args.json:
                _emit_json({"dir": str(root), "files": stats["files"], "bytes": stats["bytes"]})
            else:
                print(
                    t(
                        "cache.info",
                        dir=root,
                        files=stats["files"],
                        size=format_bytes(stats["bytes"]),
                    )
                )
            return 0
        if not args.yes and not args.dry_run:
            parser.error(t("cache.confirm", dir=root))
        if args.dry_run:
            if args.json:
                _emit_json(
                    {
                        "dry_run": True,
                        "dir": str(root),
                        "files": stats["files"],
                        "bytes": stats["bytes"],
                    }
                )
            else:
                print(
                    t(
                        "cache.dry_run",
                        dir=root,
                        files=stats["files"],
                        size=format_bytes(stats["bytes"]),
                    )
                )
            return 0
        clean_cache(root)
        if args.json:
            _emit_json(
                {
                    "dry_run": False,
                    "cleaned": True,
                    "dir": str(root),
                    "files": stats["files"],
                    "bytes": stats["bytes"],
                }
            )
        else:
            print(
                t(
                    "cache.cleaned",
                    dir=root,
                    files=stats["files"],
                    size=format_bytes(stats["bytes"]),
                )
            )
        return 0

    if args.command == "licenses":
        from ..media.audio import bgm_license_markdown

        workdir = args.workdir.expanduser().resolve()
        if not workdir.is_dir():
            parser.error(t("error.workdir_not_found", workdir=workdir))
        manifest = read_json(workdir / "manifest.json", {}) or {}
        metadata = manifest.get("bgm_metadata")
        entries = [metadata] if isinstance(metadata, dict) and metadata else []
        out = args.output_file.expanduser() if args.output_file else workdir / "licenses.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(bgm_license_markdown(entries), encoding="utf-8")
        if args.json:
            _emit_json({"ok": True, "workdir": str(workdir), "output": str(out), "tracks": entries})
        else:
            print(out)
        return 0

    if args.command == "check-video":
        from ..pipeline.qa import attach_to_manifest, print_report, run_qa

        workdir = args.workdir.expanduser().resolve()
        if not workdir.is_dir():
            parser.error(t("error.workdir_not_found", workdir=workdir))
        overrides = None
        if config := _config_path(args):
            manifest = read_json(workdir / "manifest.json", {}) or {}
            overrides = Settings.load(
                config, inherited=manifest.get("settings_snapshot")
            ).qa_values()
        with _guard_json_stdout(args.json):
            report = run_qa(workdir, strict=args.fail_on_warning, settings_override=overrides)
            attach_to_manifest(workdir, report)
        if args.json:
            _emit_json(report.to_dict())
        else:
            print_report(report)
        return report.exit_code(strict=args.fail_on_warning)

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
