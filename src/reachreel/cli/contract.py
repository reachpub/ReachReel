"""Describe parser inputs and the analysis-to-delivery workflow for CLI clients."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .. import __version__


def _commands(parser: argparse.ArgumentParser, prefix: str = "") -> dict[str, argparse.ArgumentParser]:
    commands = {}
    for argument in parser._actions:
        if isinstance(argument, argparse._SubParsersAction):
            for name, child in argument.choices.items():
                path = f"{prefix} {name}" if prefix else name
                commands[path] = child
                commands.update(_commands(child, path))
    return commands


def _description(parser: argparse.ArgumentParser, *, expanded: bool) -> dict[str, Any]:
    # argparse has no public enumeration API. Keep its inspection here so
    # changes to flag spelling or nargs are reflected by the same parser.
    visible = [arg for arg in parser._actions if not isinstance(arg, argparse._SubParsersAction)
               and arg.help != argparse.SUPPRESS]
    description: dict[str, Any] = {
        "json_flag": "--json" if any("--json" in arg.option_strings for arg in visible) else None,
    }
    for arg in parser._actions:
        if isinstance(arg, argparse._SubParsersAction):
            description["subcommands"] = list(arg.choices)
            description["subcommand_required"] = arg.required
    if expanded:
        arguments = []
        for arg in visible:
            count = 1 if arg.nargs is None else arg.nargs
            item = {"name": arg.dest, "flags": arg.option_strings, "required": arg.required, "value_count": count}
            if count:
                item["value_type"] = {Path: "path", int: "integer", float: "number"}.get(arg.type, "string")
            if arg.choices is not None:
                item["choices"] = list(arg.choices)
            if isinstance(arg, (argparse._AppendAction, argparse._ExtendAction, argparse._CountAction)):
                item["repeatable"] = True
            arguments.append(item)
        description["arguments"] = arguments
        description["exclusive_groups"] = [
            {"arguments": [arg.dest for arg in group._group_actions if arg in visible], "required": group.required}
            for group in parser._mutually_exclusive_groups
        ]
    return description


def describe_cli(parser: argparse.ArgumentParser, command: str | None = None) -> dict[str, Any]:
    commands = _commands(parser)
    if command is not None:
        commands = {command: commands[command]}
    report = {
        "schema_version": 1,
        "reachreel_version": __version__,
        "executable": parser.prog,
        "commands": {name: _description(child, expanded=command is not None) for name, child in commands.items()},
    }
    if command is None:
        report["global_arguments"] = _description(parser, expanded=True)["arguments"]
        report["workflows"] = {"analyze_and_deliver": _analysis_workflow()}
    return report


def _analysis_workflow() -> dict[str, Any]:
    selection = ["edit", "<workdir>", "--cut-suggestions-file", "<preview_file>", "--accept-cut", "<cut_id>"]
    return {
        "sequence": [
            "analyze", "evidence", "script", "measure_narration", "suggest_cuts",
            "review_cut", "preview_selection", "accept_selection", "resume", "qa", "review_rendered_cuts",
        ],
        "steps": {
            "analyze": {
                "argv": ["analyze", "<video>", "--work-root", "<work_root>", "--json"],
                "writes_workdir": True,
                "workdir_field": "workdir",
                "json_fields": ["workdir", "output", "quality_flags"],
            },
            "evidence": {
                "argv": ["evidence", "<workdir>", "--scene", "<scene_id>", "--json"],
                "optional": True,
                "writes_workdir": True,
                "json_fields": ["scene_id", "index", "items"],
            },
            "script": {
                "argv": ["script", "<workdir>", "--json"],
                "writes_workdir": True,
                "json_fields": ["workdir", "output"],
                "optional_json_fields": ["narration_status"],
            },
            "measure_narration": {
                "argv": ["voiceover", "<workdir>", "--json"],
                "optional": True,
                "writes_workdir": True,
                "json_fields": ["workdir", "output"],
            },
            "suggest_cuts": {
                "argv": ["edit", "<workdir>", "--suggest-cuts", "--json"],
                "writes_workdir": False,
                "save_stdout_as": "<preview_file>",
                "json_fields": ["dry_run", "cut_suggestions", "cut_preview_version", "seconds_saved", "narration_timing"],
            },
            "review_cut": {
                "argv": [
                    "evidence", "<workdir>", "--cut-suggestions-file", "<preview_file>", "--cut-id", "<cut_id>", "--json",
                ],
                "optional": True,
                "selection_required": True,
                "writes_workdir": True,
                "json_fields": ["cut_id", "index", "removed_source_range", "source_audio", "before", "after"],
            },
            "preview_selection": {
                "argv": [*selection, "--dry-run", "--json"],
                "selection_required": True,
                "writes_workdir": False,
                "json_fields": ["dry_run", "accepted_cut_ids", "cuts", "can_apply", "narration_timing"],
            },
            "accept_selection": {
                "argv": [*selection, "--json"],
                "selection_required": True,
                "writes_workdir": True,
                "json_fields": ["accepted_cut_ids", "cuts", "next_stage", "can_apply", "narration_timing"],
            },
            "resume": {
                "argv": ["resume", "<workdir>", "--subtitle-timing", "segments", "--skip-video-check", "--json"],
                "writes_workdir": True,
                "json_fields": ["output", "stages_executed"],
            },
            "qa": {
                "argv": ["check-video", "<workdir>", "--fail-on-warning", "--json"],
                "writes_workdir": True,
                "json_fields": ["output", "summary", "checks"],
                "exit_code_field": "summary.exit_code",
            },
            "review_rendered_cuts": {
                "argv": ["evidence", "<workdir>", "--rendered-cuts", "--json"],
                "optional": True,
                "writes_workdir": True,
                "json_fields": ["rendered", "render_revision", "index", "items"],
            },
        },
        "selection": {
            "id_field": "cut_suggestions[].id",
            "revision_fields": ["source_revision", "analysis_revision", "cuts_revision", "script_revision"],
            "approval_field": "can_apply",
            "timing_status_field": "narration_timing.status",
        },
        "scene_id": {"from_step": "analyze", "artifact_field": "output", "path_in_artifact": "scenes[].id"},
        "evidence": {
            "time_axis": "analyzed_source_seconds",
            "action_status_field": "items[].action_status",
            "action_status_values": ["confirmed", "review_only"],
            "review_field": "scenes[].timed_actions[].cut_review",
            "review_evidence_kind": "cut_review",
            "entity_observations_kind": "entity_observations",
            "entity_event_evidence_kind": "entity_event_review",
            "entity_box_field": "items[].frames[].entities",
            "entity_contact_point_field": "items[].frames[].contact_points",
            "entity_workpiece_change_field": "items[].workpiece_changes",
            "cross_window_workpiece_evidence_kind": "workpiece_change",
            "review_usable_as_cut_anchor": False,
            "review_usable_as_narration_fact": False,
        },
    }
