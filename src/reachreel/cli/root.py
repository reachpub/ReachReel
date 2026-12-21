"""Native Click CLI root built on apcore_kit.cli.GroupedModuleGroup."""
from __future__ import annotations

import csv
import io
import json
import sys
from typing import Any

import click
from apcore_kit.cli import (
    CliApprovalHandler,
    ExposureFilter,
    format_exec_result,
)
from apcore_kit.cli.cli import GroupedModuleGroup, collect_input, format_preflight_result
from apcore_kit.cli.display_helpers import get_cli_display_fields
from apcore_kit.cli.exit_codes import exit_code_for_error
from apcore_kit.cli.output import format_module_detail, resolve_format
from apcore_kit.cli.validate import preflight_exit_code

from .. import __version__
from ..capabilities import ReachReelRuntime, create_runtime
from ..capabilities.errors import EXIT_CODES
from ..core.config import read_config_file
from ..core.util import setup_logging
from ..i18n import negotiate_language, set_language, t
from ..pipeline.context import ContextError, HostContext, resolve_config_path, use_host_context
from .local_commands import register_local_commands

_STRIPPED_KIT_OPTIONS = frozenset({"sandbox", "approval_token"})
_EXPOSURE_FILTER = ExposureFilter(mode="exclude", exclude=["reel.internal.*"])


def _result_exit_code(result: Any) -> int:
    """Compute a consistent CLI exit code across TTY and machine-readable outputs."""
    if not isinstance(result, dict):
        return 0
    top_exit = result.get("exit_code")
    if isinstance(top_exit, int) and top_exit != 0:
        return top_exit
    summary = result.get("summary")
    if isinstance(summary, dict) and isinstance(summary.get("exit_code"), int) and summary["exit_code"] != 0:
        return summary["exit_code"]
    if result.get("ok") is False:
        return 1
    return 0


class ReachReelGroup(GroupedModuleGroup):
    """Click group that projects registered FeaturePlugin modules natively."""

    def __init__(self, runtime: ReachReelRuntime, **kwargs: Any) -> None:
        self._runtime = runtime
        super().__init__(
            registry=runtime.registry,
            executor=runtime.executor,
            host_config=False,
            print_result=False,
            exposure_filter=_EXPOSURE_FILTER,
            on_result=self._on_result,
            exit_codes=EXIT_CODES,
            **kwargs,
        )

    def invoke(self, ctx: click.Context) -> Any:
        verbose = bool(ctx.params.get("verbose", False))
        quiet = bool(ctx.params.get("quiet", False))
        if verbose and quiet:
            raise click.UsageError(t("error.verbosity_conflict"), ctx=ctx)
        lang = ctx.params.get("language")
        ui_language = ctx.params.get("ui_language") or lang
        content_language = ctx.params.get("content_language") or lang
        voice_language = ctx.params.get("voice_language")
        if voice_language is None and lang is not None:
            voice_language = ""
        host = HostContext(
            config_path=ctx.params.get("config_path"),
            cache_dir=ctx.params.get("cache_dir"),
            no_cache=bool(ctx.params.get("no_cache", False)),
            ui_language=ui_language,
            content_language=content_language,
            voice_language=voice_language,
            verbose=verbose,
            quiet=quiet,
        )
        ctx.obj = host
        if host.ui_language:
            set_language(negotiate_language(explicit=host.ui_language))
        setup_logging(verbose=host.verbose, quiet=host.quiet)
        with use_host_context(host):
            return super().invoke(ctx)

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        cmd = super().get_command(ctx, cmd_name)
        if cmd is not None and cmd_name not in self.commands:
            params: list[click.Parameter] = []
            for param in cmd.params:
                if param.name in _STRIPPED_KIT_OPTIONS:
                    continue
                if isinstance(param, click.Option) and param.name == "config_path" and "--config" not in param.opts:
                    param.opts = [*param.opts, "--config"]
                if (
                    isinstance(param, click.Option)
                    and param.name == "format"
                    and isinstance(param.type, click.Choice)
                    and "text" not in param.type.choices
                ):
                    param.type = click.Choice(["text", *param.type.choices])
                params.append(param)
            cmd.params = params
        return cmd

    def _on_result(self, result: Any, module_id: str) -> None:
        ctx = click.get_current_context(silent=True)
        explicit_format = ctx.params.get("format") if ctx is not None else None
        fields = ctx.params.get("fields") if ctx is not None else None
        if (explicit_format is None and not fields) or explicit_format == "text":
            renderer = self._runtime.renderers.get(module_id)
            if renderer is not None and isinstance(result, dict):
                rc = renderer(result)
                exit_code = rc if isinstance(rc, int) and rc != 0 else _result_exit_code(result)
                if exit_code:
                    raise SystemExit(exit_code)
                return
        target_format = "json" if explicit_format in (None, "text") else explicit_format
        format_exec_result(result, target_format, fields=fields)
        exit_code = _result_exit_code(result)
        if exit_code:
            raise SystemExit(exit_code)


def _resolve_inspect_module_id(registry: Any, identifier: str) -> str | None:
    """Resolve either a canonical module ID or a CLI command alias to its canonical module ID."""
    if registry.get_definition(identifier) is not None:
        return identifier
    for module_id in registry.list():
        mdef = registry.get_definition(module_id)
        if mdef is None:
            continue
        cli_alias, _, _ = get_cli_display_fields(mdef)
        if cli_alias == identifier:
            return module_id
    return None


def _build_inspect_group(runtime: ReachReelRuntime) -> click.Group:
    group = click.Group("inspect", help="Inspect registered ReachReel capabilities and schemas.")
    registry = runtime.registry
    executor = runtime.executor

    @group.command("list", help="List registered ReachReel capabilities with canonical IDs and CLI commands.")
    @click.option("--tag", multiple=True, help="Filter capabilities by tag (AND logic). Repeatable.")
    @click.option("--search", "-s", default=None, help="Filter by substring match on ID, command, or description.")
    @click.option(
        "--annotation",
        "-a",
        multiple=True,
        type=click.Choice(["destructive", "requires-approval", "readonly", "streaming", "cacheable", "idempotent", "paginated"]),
        help="Filter by annotation flag (AND logic). Repeatable.",
    )
    @click.option(
        "--exposure",
        type=click.Choice(["exposed", "hidden", "all"]),
        default="exposed",
        help="Filter by exposure status. Default: exposed.",
    )
    @click.option("--reverse", is_flag=True, default=False, help="Reverse sort order.")
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["table", "json", "csv", "yaml", "jsonl"]),
        default=None,
        help="Output format. Default: table (TTY) or json (non-TTY).",
    )
    def list_cmd(
        tag: tuple[str, ...],
        search: str | None,
        annotation: tuple[str, ...],
        exposure: str,
        reverse: bool,
        output_format: str | None,
    ) -> None:
        modules = []
        for mid in registry.list():
            mdef = registry.get_definition(mid)
            if mdef is not None:
                modules.append(mdef)
        if tag:
            filter_tags = set(tag)
            modules = [m for m in modules if filter_tags.issubset(set(getattr(m, "tags", [])))]
        if search:
            query = search.lower()
            modules = [
                m
                for m in modules
                if query in (getattr(m, "module_id", "") or "").lower()
                or query in (get_cli_display_fields(m)[0] or "").lower()
                or query in (getattr(m, "description", "") or "").lower()
            ]
        if annotation:
            ann_map = {"requires-approval": "requires_approval"}
            for flag in annotation:
                attr = ann_map.get(flag, flag)
                modules = [m for m in modules if getattr(getattr(m, "annotations", None), attr, False) is True]
        if exposure == "exposed":
            modules = [m for m in modules if _EXPOSURE_FILTER.is_exposed(getattr(m, "module_id", ""))]
        elif exposure == "hidden":
            modules = [m for m in modules if not _EXPOSURE_FILTER.is_exposed(getattr(m, "module_id", ""))]
        modules.sort(key=lambda m: getattr(m, "module_id", ""), reverse=reverse)

        rows: list[dict[str, Any]] = []
        for m in modules:
            canonical_id = getattr(m, "module_id", "") or ""
            command_name, desc, tags_val = get_cli_display_fields(m)
            entry: dict[str, Any] = {
                "id": canonical_id,
                "command": command_name,
                "description": desc,
                "tags": tags_val,
            }
            if exposure == "all":
                entry["exposed"] = _EXPOSURE_FILTER.is_exposed(canonical_id)
            rows.append(entry)

        fmt = resolve_format(output_format)
        if fmt == "json":
            click.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        elif fmt == "csv":
            if rows:
                buf = io.StringIO()
                writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                for row in rows:
                    writer.writerow({k: (",".join(v) if isinstance(v, list) else v) for k, v in row.items()})
                click.echo(buf.getvalue().rstrip())
        elif fmt == "jsonl":
            if rows:
                click.echo("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        elif fmt == "yaml":
            try:
                import yaml

                click.echo(yaml.dump(rows, default_flow_style=False, allow_unicode=True).rstrip())
            except ImportError:
                click.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            if not rows:
                click.echo("No modules found.")
                return
            id_w = max(len("ID"), *(len(r["id"]) for r in rows))
            cmd_w = max(len("Command"), *(len(r["command"]) for r in rows))
            click.echo(f"{'ID':<{id_w}}  {'Command':<{cmd_w}}  Description")
            for r in rows:
                click.echo(f"{r['id']:<{id_w}}  {r['command']:<{cmd_w}}  {r['description']}")

    @group.command("describe", help="Show metadata, schema, and annotations for a capability ID or CLI command.")
    @click.argument("module_id")
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["table", "json", "csv", "yaml", "jsonl", "markdown", "skill"]),
        default=None,
        help="Output format. Default: table (TTY) or json (non-TTY).",
    )
    def describe_cmd(module_id: str, output_format: str | None) -> None:
        resolved = _resolve_inspect_module_id(registry, module_id)
        if resolved is None:
            click.echo(f"Error: Module '{module_id}' not found.", err=True)
            raise SystemExit(44)
        mdef = registry.get_definition(resolved)
        assert mdef is not None
        format_module_detail(mdef, resolve_format(output_format))

    @group.command("validate", help="Run preflight validation for a capability ID or CLI command.")
    @click.argument("module_id")
    @click.option("--input", "stdin_input", default=None, help="JSON input file or '-' for stdin.")
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["table", "json"]),
        default=None,
        help="Output format.",
    )
    def validate_cmd(module_id: str, stdin_input: str | None, output_format: str | None) -> None:
        resolved = _resolve_inspect_module_id(registry, module_id)
        if resolved is None:
            click.echo(f"Error: Module '{module_id}' not found.", err=True)
            raise SystemExit(44)
        merged = collect_input(stdin_input, {}, False) if stdin_input else {}
        try:
            preflight = executor.validate(resolved, merged)
            format_preflight_result(preflight, output_format)
        except Exception as exc:
            code = exit_code_for_error(exc)
            click.echo(f"Error: {exc}", err=True)
            raise SystemExit(code) from exc
        code = preflight_exit_code(preflight)
        if code:
            raise SystemExit(code)

    _ = (list_cmd, describe_cmd, validate_cmd)
    return group


def build_cli(runtime: ReachReelRuntime | None = None) -> tuple[ReachReelGroup, ReachReelRuntime]:
    """Build the native ReachReel Click root CLI backed by a ReachReelRuntime."""
    rt = runtime if runtime is not None else create_runtime(approval_handler=CliApprovalHandler())
    root = ReachReelGroup(
        rt,
        name="reachreel",
        help="Fully local video narration pipeline.",
    )
    root = click.option(
        "--language",
        type=click.Choice(["zh", "en"]),
        default=None,
        help="Set UI and content language (zh or en) and make voiceover follow content language.",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--ui-language",
        type=click.Choice(["en", "zh-CN", "zh"]),
        default=None,
        help="Interface language (en, zh, or zh-CN).",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--content-language",
        type=click.Choice(["zh", "en"]),
        default=None,
        help="Content language for analysis, script, and subtitles (zh or en).",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--voice-language",
        default=None,
        metavar="TAG",
        help="BCP 47 language tag for narration voice synthesis (e.g. zh-CN, en-US, en-GB).",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--config",
        "config_path",
        default=None,
        metavar="FILE",
        help="Path to a ReachReel TOML configuration file.",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "-v",
        "--verbose",
        is_flag=True,
        default=False,
        help="Enable verbose debug logging.",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "-q",
        "--quiet",
        is_flag=True,
        default=False,
        help="Suppress non-error log output.",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--cache-dir",
        default=None,
        metavar="DIR",
        help="Override the shared local cache directory.",
    )(root)  # type: ignore[assignment]
    root = click.option(
        "--no-cache",
        is_flag=True,
        default=False,
        help="Disable reading and writing the shared local cache.",
    )(root)  # type: ignore[assignment]
    root = click.version_option(version=__version__, prog_name="reachreel")(root)  # type: ignore[assignment]
    root.add_command(_build_inspect_group(rt))
    register_local_commands(root)
    return root, rt


def _scan_option(argv: list[str], name: str) -> str | None:
    """Find the last ``--name value`` or ``--name=value`` before ``--``."""
    end = argv.index("--") if "--" in argv else len(argv)
    for index in range(end - 1, -1, -1):
        argument = argv[index]
        if argument == name and index + 1 < end:
            return argv[index + 1]
        if argument.startswith(f"{name}="):
            return argument.split("=", 1)[1]
    return None


def main(argv: list[str] | None = None) -> int:
    """Run the native ReachReel Click CLI backed by APCore 0.35.0."""
    args = list(sys.argv[1:] if argv is None else argv)
    explicit_ui = _scan_option(args, "--ui-language") or _scan_option(args, "--language")
    explicit_cfg = _scan_option(args, "--config") or _scan_option(args, "--config-path")
    configured_ui: str | None = None
    if explicit_ui is None:
        try:
            cfg_path = resolve_config_path(explicit_cfg, use_installed=True)
            if cfg_path is not None:
                raw_cfg = read_config_file(cfg_path)
                cfg_lang = raw_cfg.get("ui_language")
                if isinstance(cfg_lang, str) and cfg_lang.strip():
                    configured_ui = cfg_lang
        except (ContextError, OSError, ValueError):
            configured_ui = None
    set_language(negotiate_language(explicit=explicit_ui, config_language=configured_ui))
    setup_logging()

    cli, runtime = build_cli()
    try:
        cli.main(args=args, prog_name="reachreel", standalone_mode=False)
        return 0
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return exc.code if isinstance(exc.code, int) else 1
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except click.Abort:
        return 130
    finally:
        runtime.close()
