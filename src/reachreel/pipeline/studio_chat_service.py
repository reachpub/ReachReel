"""Read-only local conversation and bounded narration revisions for Studio."""
from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from ..core.util import read_json
from ..domain.models import load_narration_segments
from ..i18n import t
from ..prompts import load_prompt
from .context import ContextError, load_settings, resolve_workdir_context, saved_job_settings
from .diagnostics import workdir_status
from .job_settings import EDITABLE_SETTINGS, studio_status_settings, validate_setting
from .orchestrator import Pipeline
from .stage_inputs import continuation_stages, production_stages
from .studio_system_service import SYSTEM_SECTIONS
from .studio_tools_service import PROJECT_ACTIONS, project_revision

LOG = logging.getLogger(__name__)
_FIELDS = tuple(key for key, (_, _, bounds) in EDITABLE_SETTINGS.items() if bounds)
_ACTIONS = ("edit", "produce", "tasks", "youtube", *PROJECT_ACTIONS, *SYSTEM_SECTIONS, "voices", "voice_design", "report")
_RESPONSE = {
    "type": "object", "additionalProperties": False,
    "required": ["action", "direction", "reply", "lines", "settings"],
    "properties": {
        "action": {"type": "string", "enum": list(_ACTIONS)},
        "direction": {"type": "string", "maxLength": 500},
        "options": {"type": "object", "additionalProperties": False, "properties": {
            "speed": {"type": "number", "minimum": 0.5, "maximum": 2},
            "profile": {"type": "string", "maxLength": 48},
            "timing": {"type": "string", "enum": ["segments", "speech"]},
            "subtitle_mode": {"type": "string", "enum": ["selectable", "always-on"]},
            "strict": {"type": "boolean"},
            "refresh": {"type": "boolean"},
        }},
        "reply": {"type": "string"},
        "lines": {"type": "array", "maxItems": 20, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "text"],
            "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
        }},
        "settings": {"type": "object", "additionalProperties": False, "properties": {
            key: {"type": "integer" if EDITABLE_SETTINGS[key][0] is int else "number",
                  "minimum": EDITABLE_SETTINGS[key][2][0], "maximum": EDITABLE_SETTINGS[key][2][1]}
            for key in _FIELDS
        }},
    },
}


def _response_schema(values: dict[str, Any]) -> dict[str, Any]:
    """Require a value for every editable control so partial suggestions are less likely."""
    properties = _RESPONSE["properties"]
    controls = properties["settings"]["properties"]
    settings = {
        "type": "object", "additionalProperties": False, "required": list(values),
        "properties": {key: controls[key] for key in values},
    }
    return {**_RESPONSE, "properties": {**properties, "settings": settings}}


def _proposal(raw: str, lines: dict[int, str], values: dict[str, Any], *, combined: bool = False) -> tuple[str, dict, dict]:
    """Treat model responses as untrusted suggestions, never executable inputs."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"reply", "lines", "settings"}:
            raise ValueError
        reply, edits, changes = data["reply"], data["lines"], data["settings"]
        if not isinstance(reply, str) or len(reply) > 2000:
            raise ValueError
        if not isinstance(edits, list) or len(edits) > 20 or not isinstance(changes, dict):
            raise ValueError
        if changes.keys() - values.keys():
            raise ValueError
        updates = {k: validate_setting(k, v) for k, v in changes.items()}
        updates = {k: v for k, v in updates.items() if values[k] != v}
        revised = {}
        seen: set[int] = set()
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"id", "text"}:
                raise ValueError
            key, text = edit["id"], edit["text"]
            if type(key) is not int or key not in lines or key in seen:
                raise ValueError
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                raise ValueError
            seen.add(key)
            if text.strip() != lines[key]:
                revised[str(key)] = text.strip()
        # Some models echo saved lines alongside a settings change. Only count real edits.
        if updates and revised and not combined:
            raise ValueError
        if not (reply.strip() or revised or updates):
            return t("studio_create.chat_no_change"), revised, updates
        return reply.strip(), revised, updates
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError(t("studio_create.chat_invalid")) from exc


def _tool_options(action: str, options: Any) -> dict:
    allowed = {"tts": {"profile", "speed"}, "subtitles": {"timing"}, "qa": {"strict"}, "vlm": {"refresh"}}
    allowed["render"] = {"subtitle_mode"}
    if not isinstance(options, dict):
        raise TypeError
    # Some local models echo the default caption mode when changing speech speed.
    if action != "subtitles" and options.get("timing") == "speech":
        options = {key: value for key, value in options.items() if key != "timing"}
    # A script rewrite always regenerates; tolerate an echoed refresh flag.
    if action == "script" and isinstance(options.get("refresh"), bool):
        options = {key: value for key, value in options.items() if key != "refresh"}
    if options.keys() - allowed.get(action, set()):
        raise ValueError
    if "subtitle_mode" in options and options["subtitle_mode"] not in ("selectable", "always-on"):
        raise ValueError
    if "profile" in options and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", options["profile"]):
        raise ValueError
    if "speed" in options and (type(options["speed"]) not in (float, int) or not 0.5 <= options["speed"] <= 2):
        raise ValueError
    if "timing" in options and options["timing"] not in ("segments", "speech"):
        raise ValueError
    if any(type(options[k]) is not bool for k in ("strict", "refresh") if k in options):
        raise ValueError
    return options


def _working_copy(
    draft: dict[str, Any] | None, lines: dict[int, str], values: dict[str, Any], saved: dict[str, Any],
) -> tuple[dict[int, str], dict[str, Any]]:
    """Revalidate a browser preview against disk before using it as context."""
    if draft is None:
        return lines, values
    if draft.get("kind") == "combined" and set(draft) == {"kind", "lines", "settings"}:
        for kind in ("lines", "settings"):
            part = draft[kind]
            if not isinstance(part, dict) or part.get("kind") != kind:
                raise ValueError(t("studio_create.chat_invalid"))
            lines, values = _working_copy(part, lines, values, saved)
        return lines, values
    before, after = draft.get("before"), draft.get("after")
    if (not isinstance(before, dict) or not isinstance(after, dict)
            or not 1 <= len(after) <= 20 or before.keys() != after.keys()):
        raise ValueError(t("studio_create.chat_invalid"))
    if draft.get("kind") == "lines" and set(draft) == {"kind", "before", "after"}:
        originals = {str(k): v for k, v in lines.items()}
        if not all(k in originals and isinstance(v, str) and v.strip() and len(v) <= 500 for k, v in after.items()):
            raise ValueError(t("studio_create.chat_invalid"))
        if any(originals[k] != v for k, v in before.items()):
            raise ValueError(t("studio_create.draft_stale"))
        return {**lines, **{int(k): v.strip() for k, v in after.items()}}, values
    if (draft.get("kind") == "settings" and set(draft) == {"kind", "before", "after", "expected"}
            and after.keys() <= values.keys()):
        if (before != {k: values[k] for k in after}
                or draft["expected"] != {k: saved.get(k) for k in after}):
            raise ValueError(t("studio_create.draft_stale"))
        return lines, {**values, **{k: validate_setting(k, v) for k, v in after.items()}}
    raise ValueError(t("studio_create.chat_invalid"))


def suggest_edit(
    workdir: str, message: str, history: list[str] | None = None, ui_language: str = "en",
    draft: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the configured local text model for a reviewable change to the saved project."""
    from ..engines.vlm import OllamaClient, OllamaError

    history = history or []
    if not message.strip() or len(message) > 1000 or len(history) > 6 or any(len(s) > 2000 for s in history):
        raise ValueError(t("studio_create.chat_invalid"))
    wd, _, settings, manifest = resolve_workdir_context(workdir, require_source=False)
    # Never take the inference endpoint from browser input or a saved project.
    trusted, _ = load_settings()
    url = urlsplit(trusted.ollama_url)
    if url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(t("studio_create.chat_local"))
    revision = project_revision(wd)
    script = wd / "script.json"
    if script.is_symlink():
        raise ValueError(t("error.studio_path_escape"))
    segments = load_narration_segments(read_json(script, {}))
    lines = {s.id: s.text for s in segments if s.enabled and not s.audio_override}
    long_script = sum(len(text) for text in lines.values()) > 16000
    if long_script:
        lines = {}
    fixed, qa_settings = studio_status_settings()
    values = {k: getattr(settings, k) for k in _FIELDS if k not in fixed}
    status = workdir_status(wd, configured=fixed, qa_settings=qa_settings)
    saved = saved_job_settings(manifest)
    working_lines, working_values = _working_copy(draft, lines, values, saved)
    payload = {
        "draft_kind": draft["kind"] if draft else None,
        "original_brief": settings.brief[:500],
        "pending_stages": status["pending_stages"], "qa": status.get("qa"), "long_script": long_script,
        "interface_language": ui_language, "video_language": settings.content_language,
        "lines": [{"id": k, "text": v} for k, v in working_lines.items()],
        "editable_settings": working_values, "history": history, "request": message,
    }
    client = OllamaClient(trusted.ollama_url, trusted.llm_model, timeout=60, direct_answer=True)
    try:
        messages = [
            {"role": "system", "content": load_prompt(ui_language.split("-")[0], "studio_chat")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        schema = _response_schema(values)
        for attempt in range(2):
            raw = client.chat(messages, temperature=0.1, retries=2, max_tokens=1800 * (attempt + 1),
                              response_schema=schema)
            try:
                response = json.loads(raw)
                if not isinstance(response, dict) or not {"reply", "lines", "settings"} <= response.keys():
                    raise ValueError
                if not attempt and response.get("action") in ("produce", "script") and response["lines"]:
                    # Reclassify contradictory intent once. Never apply the rejected edits.
                    conflict_action = response["action"]
                    schema["properties"]["action"] = {"type": "string", "enum": ["edit", conflict_action]}
                    payload["conflict"] = f"{conflict_action} requires empty lines"
                    messages = [messages[0], {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
                    continue
                break
            except (ValueError, RecursionError):
                if attempt:
                    raise ValueError(t("studio_create.chat_invalid")) from None
    except (OllamaError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ContextError("REEL_PREREQUISITE_MISSING", t("studio_create.chat_unavailable")) from exc
    try:
        combined = response.get("action") == "edit"
        action = response.pop("action", "edit")
        direction = response.pop("direction", "")
        if action not in _ACTIONS or not isinstance(direction, str) or len(direction) > 500:
            raise ValueError
        options = _tool_options(action, response.pop("options", {}))
        # Some models put the workflow name in the direction for a render.
        if action in ("render", "translate", "subtitles") and direction.strip().lower() == "youtube":
            action, direction, options = "youtube", "", {}
        # Regenerating with new context is a script rewrite, not an unchanged produce chain.
        if action == "produce" and direction.strip().lower() == "script":
            action, direction, options = "script", message.strip()[:500], {}
        if action != "edit":
            if (set(response) != {"reply", "lines", "settings"} or response["lines"]
                    or not isinstance(response["reply"], str) or not isinstance(response["settings"], dict)
                    or response["settings"].keys() - values.keys()):
                raise ValueError
            if action == "produce":
                if (draft or not segments or options or not direction.strip()
                        or any(values[k] != v for k, v in response["settings"].items())):
                    raise ValueError
                # Accept an echoed canonical chain without treating model text as a stage list.
                chain = tuple(part.strip() for part in direction.split(","))
                start = {
                    ("tts", "subtitles", "mix", "render", "qa"): "tts",
                    ("subtitles", "mix", "render", "qa"): "subtitles+mix",
                    ("subtitles", "render", "qa"): "subtitles",
                    ("mix", "render", "qa"): "mix",
                    ("render", "qa"): "render",
                }.get(chain, direction.strip())
                return {"ok": True, "proposal": {"kind": "produce", "revision": revision, "start": start},
                        "stages": production_stages(status, start)}
            return {"ok": True, "action": action, "direction": direction.strip(),
                    "revision": revision, "options": options}
    except (TypeError, ValueError, RecursionError) as exc:
        LOG.warning("Studio chat response rejected: %s", type(exc).__name__)
        raise ValueError(t("studio_create.chat_invalid")) from exc
    if long_script:
        raise ValueError(t("studio_create.chat_long"))
    reply, revised, changes = _proposal(json.dumps(response), working_lines, working_values, combined=combined)
    result: dict[str, Any] = {"ok": True, "reply": reply}
    if not revised and not changes:
        return result
    if draft:
        if not combined and (draft["kind"] == "lines") != bool(revised):
            raise ValueError(t("studio_create.draft_split"))
        revised = {str(k): v for k, v in working_lines.items() if v != lines[k]} | revised
        changes = {k: v for k, v in working_values.items() if v != values[k]} | changes
        revised = {k: v for k, v in revised.items() if v != lines[int(k)]}
        changes = {k: v for k, v in changes.items() if v != values[k]}
        if len(revised) > 20:
            raise ValueError(t("studio_create.chat_invalid"))
        if not revised and not changes:
            return {**result, "reset_draft": True, "reply": t("studio_create.draft_reset")}
    line_plan = {"kind": "lines", "before": {k: lines[int(k)] for k in revised}, "after": revised}
    setting_plan = {"kind": "settings", "before": {k: values[k] for k in changes}, "after": changes,
                    "expected": {k: saved.get(k) for k in changes}}
    plan = line_plan if revised else setting_plan
    if revised and changes:
        plan = {"kind": "combined", "lines": line_plan, "settings": setting_plan}
    stages = {EDITABLE_SETTINGS[k][1] for k in changes}
    if revised:
        stages.add("tts")
    result["reply"] = t("studio_create.chat_proposed")
    result["proposal"] = plan
    result["stages"] = continuation_stages(status, stages)
    return result


def revise_narration(
    workdir: str, before: dict[str, str], after: dict[str, str], *,
    changes: dict | None = None, expected: dict | None = None,
) -> dict[str, Any]:
    """Commit exactly the approved lines in a single locked script write."""
    if not 1 <= len(after) <= 20 or after.keys() != before.keys() or any(
        not value.strip() or len(value) > 500 for value in after.values()
    ):
        raise ValueError(t("studio_create.chat_invalid"))
    wd, video, settings, manifest = resolve_workdir_context(workdir, require_source=False)
    pipeline = Pipeline(video, settings, workdir=wd, expected_manifest=manifest, create_dir=False)
    if changes and (not changes.keys() <= set(_FIELDS) or expected is None):
        raise ValueError(t("studio_create.chat_invalid"))
    pipeline.revise_narration(before, after, changes=changes, expected=expected)
    return {"ok": True}
