"""Local VLM scene understanding through Ollama's OpenAI-compatible API."""
from __future__ import annotations

import base64
import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import partial
from http.client import HTTPException
from itertools import groupby, pairwise, zip_longest
from pathlib import Path
from socket import gaierror
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import cv2
import numpy as np

from ..core.progress import count_progress, scene_focus_sink
from ..core.util import atomic_write_json, read_json, sha1_file, sha1_text
from ..domain.catalog import QUALITY_TIERS, CatalogItem, SemanticSummary
from ..domain.models import (
    ActionBoundary,
    ActionPhaseEvidence,
    EntityContactObservation,
    EntityContinuity,
    EntityEventCandidate,
    EntityLocalization,
    EntityParticipant,
    EntityWorkpieceChange,
    FrameEdge,
    FrameExitEvidence,
    FrameFact,
    FrameReturnEvidence,
    MotionEvidence,
    QualityFlag,
    Scene,
    SceneEntity,
    ShortTrackObservation,
    ShotVisibility,
    SubjectVisibility,
    TimedAction,
    VisibilityObservation,
    action_source_range,
    action_visibility_gap,
    visibility_return_witnesses,
)
from ..i18n import t
from ..prompts import (
    SUPPORT_EVIDENCE,
    SUPPORTED_LANGUAGES,
    asserts_cut,
    asserts_lift,
    asserts_placement,
    asserts_supported_release,
    asserts_target_motion,
    asserts_target_return,
    asserts_unbroken_visibility,
    asserts_visual_count,
    load_prompt,
    text,
)
from .blade_geometry import (
    BladePosition,
    CutEntry,
    CutMotionWindow,
    cut_motion_windows,
    first_contact,
    first_piece_separation,
    measure_blade_position,
    measure_contour_blade_position,
    measure_cut_entry,
    measure_cut_passes,
    verify_contour_entry,
)
from .motion import (
    RgbFrame,
    earlier_frame_return_identity,
    matches_frame_return_anchor,
    measure_camera_only_motion,
    measure_frame_exit,
    measure_frame_return,
    measure_subject_motion,
    outgoing_frame_edge,
    track_entity_box,
)
from .placement import measure_lift, measure_placement, measure_supported_release
from .workpiece import (
    SurfaceChange,
    SurfaceFrame,
    measure_contact_anchored_workpiece_change,
    measure_tracked_workpiece_change,
    measure_workpiece_change,
    workpiece_contact_visibility,
)

LOG = logging.getLogger("reachreel.engines.vlm")

PROMPT_VERSION = "vf-vlm-136"
CATALOG_SKIM_VERSION = "catalog_skim_v2"
FrameSampler = Callable[[Scene, list[float]], list[tuple[float, bytes]]]
Box = tuple[int, int, int, int]
PlacementAnchors = tuple[tuple[float, Box], tuple[float, Box]]
FrameCropper = Callable[[bytes, Box], bytes | None]
RgbFrameDecoder = Callable[[bytes], RgbFrame | None]

_VISIBILITY_SCHEMA = {
    "type": "object",
    "properties": {
        "checks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "frame": {"type": "integer"}, "anchor_frame": {"type": "integer"},
                "state": {"enum": ["occluded", "same_subject"]},
                "evidence": {"type": "string"}, "occluder": {"type": "string"},
            },
            "required": ["frame", "anchor_frame", "state", "evidence"],
            "additionalProperties": False,
        }},
    },
    "required": ["checks"],
    "additionalProperties": False,
}
_OCCLUSION_FIELDS = {
    "position_basis": {"enum": ["fixed_landmark", "entry_behind_blocker", "unknown"]},
    "occluder": {"type": "string"},
    "evidence": {"type": "string"},
}
_LOCAL_VISIBILITY_SCHEMA = {
    "type": "object",
    "properties": {
        "identity": {"enum": ["same_subject", "not_recognized", "unknown"]},
        **_OCCLUSION_FIELDS,
    },
    "required": ["identity", *_OCCLUSION_FIELDS],
    "additionalProperties": False,
}
_BLOCKER_SCHEMA = {
    "type": "object",
    "properties": {"state": {"enum": ["same_subject", "occluded", "unknown"]}, **_OCCLUSION_FIELDS},
    "required": ["state", *_OCCLUSION_FIELDS],
    "additionalProperties": False,
}
_SHORT_TRACK_SCHEMA = {
    "type": "object",
    "properties": {
        "identity": {"enum": ["same_subject", "hidden", "unknown"]},
        "box": {"type": "array", "items": {"type": "integer"}},
        "occluder": {"type": "string"}, "evidence": {"type": "string"},
    },
    "required": ["identity", "box", "occluder", "evidence"],
    "additionalProperties": False,
}
_TRACK_BLOCKER_SCHEMA = {
    "type": "object",
    "properties": {
        "relation": {"enum": ["covers", "open", "unknown"]},
        "box": _SHORT_TRACK_SCHEMA["properties"]["box"],
        "occluder": {"type": "string"}, "evidence": {"type": "string"},
    },
    "required": ["relation", "box", "occluder", "evidence"],
    "additionalProperties": False,
}
_ACTION_PHASES = ("before", "active", "complete", "later")
_BOUNDARY_SCHEMA = {
    "type": "object",
    "properties": {
        "phases": {"type": "array", "items": {"enum": [*_ACTION_PHASES, "unknown"]}},
        "end_evidence": {"type": "string"},
    },
    "required": ["phases", "end_evidence"],
    "additionalProperties": False,
}
_ONSET_SCHEMA = {
    "type": "object",
    "properties": {"before": {"type": "integer"}, "after": {"type": "integer"}, "evidence": {"type": "string"}},
    "required": ["before", "after", "evidence"],
    "additionalProperties": False,
}
_BLADE_STATES_SCHEMA = {
    "type": "object",
    "properties": {
        "states": {"type": "array", "items": {"enum": ["clear", "in_contact", "unknown"]}},
        "evidence": {"type": "string"},
    },
    "required": ["states", "evidence"],
    "additionalProperties": False,
}
_PIECE_DETAIL_SCHEMA = {
    "type": "object",
    "properties": {
        "states": {"type": "array", "items": {"enum": ["attached", "uncertain", "detached"]}},
        "gap_frame": {"type": "integer"},
        "motion_frame": {"type": "integer"},
        "evidence": {"type": "string"},
    },
    "required": ["states", "gap_frame", "motion_frame", "evidence"],
    "additionalProperties": False,
}
_PIECE_RELEASE_SCHEMA = {
    "type": "object",
    "properties": {
        "state": {"enum": ["attached", "detached", "uncertain"]},
        "evidence": {"type": "string"},
    },
    "required": ["state", "evidence"],
    "additionalProperties": False,
}
_CUT_SEED_SCHEMA = {
    "type": "object",
    "properties": {
        "workpiece_box": {"type": "array", "items": {"type": "integer"}},
        "blade_box": {"type": "array", "items": {"type": "integer"}},
        "edge_point": {"type": "array", "items": {"type": "integer"}},
        "interaction": {"enum": ["cutting", "holding", "no_contact", "uncertain"]},
        "evidence": {"type": "string"},
    },
    "required": ["workpiece_box", "blade_box", "edge_point", "interaction", "evidence"],
    "additionalProperties": False,
}
_CUT_ENTRY_SCHEMA = {
    "type": "object",
    "properties": {
        "same_workpiece": {"type": "boolean"}, "same_knife": {"type": "boolean"},
        "transition": {"enum": ["entry", "ongoing", "approach", "withdrawal", "no_contact", "unknown"]},
        "evidence": {"type": "string"},
    },
    "required": ["same_workpiece", "same_knife", "transition", "evidence"],
    "additionalProperties": False,
}


class OllamaError(RuntimeError):
    pass


class OllamaEndpointError(OllamaError):
    """The configured Ollama endpoint or model cannot be reached or used."""


def _default_num_ctx() -> int:
    """Choose one constant Ollama context size by system RAM to prevent llama-server reloads."""
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            memory_gb = round(pages * page_size / (1024 ** 3))
            if memory_gb >= 48:
                return 32768
            if memory_gb >= 24:
                return 16384
            return 8192
    except (AttributeError, OSError, ValueError):
        pass
    return 16384


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: float = 300.0, *, direct_answer: bool = False) -> None:
        # A thinking model can exhaust a short writing budget before emitting any answer.
        self._local_writer = direct_answer and urllib.parse.urlsplit(base_url).hostname in {
            "127.0.0.1", "localhost", "::1",
        }
        self._num_ctx = _default_num_ctx()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.last_finish_reason: str | None = None
        self.review_failures = 0
        self._phase_review_cache: dict[str, dict[str, Any]] = {}
        self._phase_contact_cache: dict[tuple[str, float, str], tuple[str, str]] = {}

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 700,
        retries: int = 3,
        response_schema: dict[str, Any] | None = None,
    ) -> str:
        self.last_finish_reason = None
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "visual_evidence", "schema": response_schema},
            }
        is_local = urllib.parse.urlsplit(self.base_url).hostname in {"127.0.0.1", "localhost", "::1"}
        text_only = self._local_writer and all(isinstance(row.get("content"), str) for row in messages)
        family = self.model.split(":")[0].lower()
        direct = family == "qwen3.5"
        # Convert local vision requests to native /api/chat so Ollama honors num_ctx
        # instead of reserving a 262K KV cache (~44 GB RAM for qwen3-vl:8b).
        has_images = any(isinstance(row.get("content"), list) for row in messages)
        vision_native = False
        vision_messages: list[dict[str, Any]] | None = None
        image_count = 0
        if is_local and has_images and family in {"qwen3-vl", "qwen3", "qwen3.5"}:
            converted: list[dict[str, Any]] = []
            ok = True
            for row in messages:
                content = row.get("content")
                if isinstance(content, str):
                    converted.append({"role": row["role"], "content": content})
                    continue
                if not isinstance(content, list):
                    ok = False
                    break
                texts: list[str] = []
                images: list[str] = []
                for part in content:
                    if not isinstance(part, dict):
                        ok = False
                        break
                    ptype = part.get("type")
                    if ptype == "text":
                        texts.append(str(part.get("text") or ""))
                    elif ptype == "image_url":
                        url_val = str((part.get("image_url") or {}).get("url") or "")
                        if url_val.startswith("data:") and ";base64," in url_val:
                            images.append(url_val.split(";base64,", 1)[1])
                        else:
                            ok = False
                            break
                    else:
                        ok = False
                        break
                if not ok:
                    break
                image_count += len(images)
                entry: dict[str, Any] = {"role": row["role"], "content": "\n".join(texts)}
                if images:
                    entry["images"] = images
                converted.append(entry)
            if ok and image_count:
                vision_native = True
                vision_messages = converted
        # Always use one constant num_ctx per local Ollama model session so
        # llama-server never kills and reloads weights mid-run when prompt size
        # or image count changes.
        use_fixed_ctx = is_local and family in {"qwen3-vl", "qwen3", "qwen3.5"}
        native = (text_only and (direct or use_fixed_ctx)) or vision_native
        if native:
            options = {"temperature": temperature, "num_predict": max_tokens}
            if use_fixed_ctx:
                options["num_ctx"] = self._num_ctx
            payload = {
                "model": self.model,
                "messages": vision_messages if vision_native and vision_messages is not None else messages,
                "stream": False,
                "options": options,
            }
            if direct and text_only:
                payload["think"] = False
            if response_schema is not None:
                payload["format"] = response_schema
        body = json.dumps(payload).encode("utf-8")
        url = self.base_url + ("/api/chat" if native else "/v1/chat/completions")
        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            request = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer ollama",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8", errors="replace"))
                if not isinstance(data, dict):
                    raise TypeError(f"Malformed Ollama response: expected JSON object, got {type(data).__name__}")
                if native:
                    choice = data
                else:
                    choices = data.get("choices")
                    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                        raise ValueError("Malformed Ollama response: missing or empty 'choices'")
                    choice = choices[0]
                message = choice.get("message")
                if not isinstance(message, dict):
                    raise TypeError("Malformed Ollama response: missing 'message' object")
                content = (message.get("content") or "").strip()
                reason = choice.get("done_reason" if native else "finish_reason")
                if reason in ("stop", "length", "tool_calls", "content_filter", "function_call"):
                    self.last_finish_reason = reason
                return content
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                last_error = OllamaError(f"HTTP {exc.code}: {detail}")
                if exc.code in {401, 403, 404}:
                    raise OllamaEndpointError(f"Ollama call failed: {last_error}") from exc
                # Retrying an invalid request repeats the same error.
                if exc.code in {400, 422}:
                    break
            except (urllib.error.URLError, HTTPException, ConnectionError, TimeoutError,
                    gaierror, KeyError, ValueError, IndexError, TypeError, AttributeError) as exc:
                last_error = exc
            if attempt < retries:
                wait = min(2 ** attempt, 15)
                LOG.warning("VLM call failed (attempt %d); retrying in %ss: %s", attempt, wait, last_error)
                time.sleep(wait)
        reason = last_error.reason if isinstance(last_error, urllib.error.URLError) else last_error
        error_type = OllamaEndpointError if isinstance(reason, (ConnectionRefusedError, gaierror)) else OllamaError
        raise error_type(f"Ollama call failed: {last_error}") from last_error

    def unload(self) -> bool:
        """Best-effort unload of a local Ollama model to free unified memory between stages."""
        if urllib.parse.urlsplit(self.base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
            return False
        body = json.dumps({"model": self.model, "prompt": "", "keep_alive": 0, "stream": False}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": "Bearer ollama"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5.0) as response:
                response.read(256)
            LOG.debug("Unloaded local Ollama model %s", self.model)
            return True
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Skipping Ollama model unload for %s: %s", self.model, exc)
            return False


def _json_from_text(text: str, *, array_field: str = "") -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        if array_field and isinstance(value, list):
            return {array_field: value}
        return value if isinstance(value, dict) else {}
    except ValueError:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            value = json.loads(match.group(0))
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}
    return {}


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _image_data_uri(path: Path) -> str:
    return _jpeg_data_uri(path.read_bytes())


def _jpeg_data_uri(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def skim_clip(client: OllamaClient, thumbnails: list[Path], *, language: str) -> SemanticSummary:
    """Use one structured request to index cached pictures for catalog browsing."""
    if not 1 <= len(thumbnails) <= 3:
        raise ValueError("A catalog skim requires one to three thumbnails.")
    schema = {
        "type": "object",
        "properties": {
            **{key: {"type": "string"} for key in
               ("title", "description", "shot_type", "mood", "aesthetic_note")},
            "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
            "has_people": {"type": ["boolean", "null"]},
            "quality_tier": {"enum": list(QUALITY_TIERS)},
        },
    }
    schema.update(required=list(schema["properties"]), additionalProperties=False)
    images = []
    for path in thumbnails:
        picture = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            raise ValueError("Could not read a catalog thumbnail.")
        height, width = picture.shape[:2]
        scale = min(1.0, 320 / max(height, width))
        if scale < 1:
            picture = cv2.resize(picture, (max(1, round(width * scale)), max(1, round(height * scale))),
                                 interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", picture)
        if not ok:
            raise ValueError("Could not prepare a catalog thumbnail for the model.")
        images.append(_jpeg_data_uri(jpeg.tobytes()))
    content = [{"type": "image_url", "image_url": {"url": url}} for url in images]
    content.append({"type": "text", "text": load_prompt(language, "catalog_skim")})
    result = _json_from_text(client.chat(
        [{"role": "user", "content": content}], temperature=0, max_tokens=240,
        retries=1, response_schema=schema,
    ))
    title = _evidence_text(result.get("title"))
    description = _evidence_text(result.get("description"))
    quality = result.get("quality_tier")
    if not title or not description or quality not in QUALITY_TIERS:
        raise ValueError("The model returned an incomplete catalog skim.")
    return SemanticSummary(
        vision_model=client.model, prompt_version=CATALOG_SKIM_VERSION, content_language=language,
        title=title, description=description, tags=_as_list(result.get("tags"))[:8],
        shot_type=_evidence_text(result.get("shot_type")), mood=_evidence_text(result.get("mood")),
        has_people=result["has_people"] if isinstance(result.get("has_people"), bool) else None,
        aesthetic_note=_evidence_text(result.get("aesthetic_note")), quality_tier=quality,
    )


def rerank_catalog(
    client: OllamaClient, items: list[CatalogItem], *, theme: str, language: str,
) -> dict[int, tuple[int, str]]:
    """Score a bounded shortlist in one request using saved metadata."""
    properties = {
        "id": {"type": "integer"}, "relevance": {"type": "integer", "minimum": 0, "maximum": 5},
        "reason": {"type": "string"},
    }
    schema = {
        "type": "object",
        "properties": {"matches": {"type": "array", "items": {
            "type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False,
        }}},
        "required": ["matches"], "additionalProperties": False,
    }
    records = [{
        "id": index,
        **{key: value[:280] if isinstance(value, str) else [tag[:80] for tag in value[:8]]
           for key, value in item.search_fields().items()},
    } for index, item in enumerate(items, 1)]
    result = _json_from_text(client.chat(
        [{"role": "system", "content": load_prompt(language, "catalog_rerank")},
         {"role": "user", "content": json.dumps({"theme": theme[:400], "items": records}, ensure_ascii=False)}],
        temperature=0, max_tokens=1800, retries=1, response_schema=schema,
    ))
    ranks = {}
    for row in result.get("matches") or []:
        if not isinstance(row, dict):
            continue
        index, score = row.get("id"), row.get("relevance")
        reason = _evidence_text(row.get("reason"))
        if type(index) is int and type(score) is int and 1 <= index <= len(items) and 0 <= score <= 5 and reason:
            ranks.setdefault(index, (score, reason[:300]))
    if len(ranks) != len(items):
        raise ValueError("The model returned an incomplete catalog ranking.")
    return ranks


def _scene_frames(scene: Scene) -> list[tuple[int, Path, float | None]]:
    timestamps = scene.frame_times if len(scene.frame_times) == len(scene.frames) else [None] * len(scene.frames)
    return [
        (index, frame, timestamp)
        for index, (frame, timestamp) in enumerate(zip(map(Path, scene.frames), timestamps, strict=True), start=1)
        if frame.is_file()
    ]


def _timed_actions(
    value: Any, evidence: dict[int, tuple[float, str]], scene: Scene,
) -> list[TimedAction]:
    if not isinstance(value, list):
        return []
    actions: list[TimedAction] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        first, last, description = item.get("from_frame"), item.get("to_frame"), item.get("text")
        if type(first) is not int or type(last) is not int or not isinstance(description, str):
            continue
        if first >= last or first not in evidence or last not in evidence:
            continue
        start, before_image = evidence[first]
        end, after_image = evidence[last]
        description = description.strip()
        if description and before_image != after_image and scene.start <= start < end < scene.end:
            action: TimedAction = {
                "text": description, "start": start, "end": end,
                "from_frame": first, "to_frame": last,
            }
            if isinstance(subject := item.get("subject"), str) and subject.strip():
                action["subject"] = subject.strip()
            if item.get("onset") == "blade_contact":
                action["onset"] = "blade_contact"
            if (completion := item.get("completion")) in ("blade_clear", "piece_separated"):
                action["completion"] = completion
            actions.append(action)
    return sorted(actions, key=lambda action: (action["start"], action["end"]))


def _frame_rows(value: Any) -> dict[int, dict[str, Any]]:
    if not isinstance(value, list):
        return {}
    indexed: dict[int, dict[str, Any]] = {}
    duplicates: set[int] = set()
    for row in value:
        if isinstance(row, dict) and type(frame := row.get("frame")) is int:
            if frame in indexed:
                duplicates.add(frame)
            indexed[frame] = row
    return {number: row for number, row in indexed.items() if number not in duplicates}


def _evidence_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _target_box(value: Any) -> Box | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4 or any(type(edge) is not int for edge in value):
        return None
    left, top, right, bottom = value
    if 0 <= left < right <= 1000 and 0 <= top < bottom <= 1000:
        return left, top, right, bottom
    return None


def _context_box(box: Box, padding: tuple[int, int]) -> Box:
    left, top, right, bottom = box
    x_margin, y_margin = max(padding[0], right - left), max(padding[1], (bottom - top) // 2)
    return max(0, left - x_margin), max(0, top - y_margin), min(1000, right + x_margin), min(1000, bottom + y_margin)


def _local_image(image: str, box: Box, crop_frame: FrameCropper) -> str | None:
    try:
        cropped = crop_frame(base64.b64decode(image.partition(",")[2]), box)
    except (OSError, RuntimeError) as exc:
        LOG.debug("Could not crop review frame: %s", exc)
        return None
    return _jpeg_data_uri(cropped) if cropped else None


def _review_images(
    client: OllamaClient, frames: list[dict[str, Any]], instruction: str,
    schema: dict[str, Any], *, array_field: str = "", max_tokens: int = 900, review_stage: str = "",
) -> dict[str, Any]:
    key = None
    started = None
    if review_stage:
        key = sha1_text(json.dumps((review_stage, frames, instruction, schema, array_field, max_tokens)))
        if key in client._phase_review_cache:
            LOG.info("Reusing identical request for %s", review_stage)
            return client._phase_review_cache[key]
        started = time.monotonic()
        LOG.info("%s: reviewing %d image attachments", review_stage,
                 sum(frame["type"] == "image_url" for frame in frames))
    try:
        raw = client.chat(
            [{"role": "user", "content": [*frames, {"type": "text", "text": instruction}]}],
            temperature=0, max_tokens=max_tokens, response_schema=schema,
        )
        LOG.debug("Visual evidence review: %s", raw[:4000])
        parsed = _json_from_text(raw, array_field=array_field)
        if key is not None and parsed and all(name in parsed for name in schema.get("required", [])):
            client._phase_review_cache[key] = parsed
        if started is not None:
            LOG.info("%s returned %s after %.3f s", review_stage, "a structured reply" if parsed else "no parseable reply",
                     time.monotonic() - started)
        return parsed
    except OllamaError as exc:
        client.review_failures += 1
        if started is not None:
            LOG.info("%s failed after %.3f s", review_stage, time.monotonic() - started)
        LOG.warning("Visual evidence review failed: %s", exc)
        return {}


_ENTITY_KINDS = ("person", "animal", "object", "landmark")
_ENTITY_ROLES = ("actor", "tool", "affected", "blocker", "reference")
_ENTITY_SCHEMA = {
    "type": "object", "required": ["entities", "events"],
    "properties": {
        "entities": {"type": "array", "maxItems": 8, "items": {
            "type": "object", "required": ["id", "label", "kind", "observations"],
            "properties": {
                "id": {"type": "integer"}, "label": {"type": "string"},
                "kind": {"type": "string", "enum": _ENTITY_KINDS},
                "observations": {"type": "array", "maxItems": 3, "items": {
                    "type": "object", "required": ["frame", "box"],
                    "properties": {"frame": {"type": "integer"}, "box": {
                        "type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer"},
                    }},
                }},
            },
        }},
        "events": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "required": ["from_frame", "to_frame", "text", "participants"],
            "properties": {
                "from_frame": {"type": "integer"}, "to_frame": {"type": "integer"}, "text": {"type": "string"},
                "participants": {"type": "array", "maxItems": 5, "items": {
                    "type": "object", "required": ["id", "role"],
                    "properties": {"id": {"type": "integer"}, "role": {"type": "string", "enum": _ENTITY_ROLES}},
                }},
            },
        }},
    },
}


def _entity_events(
    proposed: Any, times: dict[int, float], entities: dict[int, SceneEntity],
) -> list[EntityEventCandidate]:
    events: list[EntityEventCandidate] = []
    for row in proposed[:3] if isinstance(proposed, list) else []:
        if not isinstance(row, dict):
            continue
        first, last = row.get("from_frame"), row.get("to_frame")
        description, roles = _evidence_text(row.get("text")), row.get("participants")
        if (type(first) is not int or type(last) is not int or first not in times or last not in times
                or times[first] >= times[last] or not description or not isinstance(roles, list) or not 2 <= len(roles) <= 5):
            continue
        start, end = times[first], times[last]
        participants: list[EntityParticipant] = []
        for part in roles:
            if not isinstance(part, dict) or type(number := part.get("id")) is not int:
                break
            entity, role = entities.get(number), part.get("role")
            if (entity is None or role not in _ENTITY_ROLES
                    or not any(start <= item["time"] <= end for item in entity["observations"])
                    or any(item["entity_id"] == entity["id"] for item in participants)):
                break
            participants.append({"entity_id": entity["id"], "role": role})
        else:
            events.append({"text": description, "start": start, "end": end, "participants": participants})
    return events


def _review_entities(
    client: OllamaClient, scene: Scene, evidence: dict[int, tuple[float, str]], language: str,
) -> tuple[list[SceneEntity], list[EntityEventCandidate]]:
    samples = sorted(dict(evidence.values()).items())
    if len(samples) > 3:
        samples = [samples[0], samples[len(samples) // 2], samples[-1]]
    times = {number: time for number, (time, _) in enumerate(samples, start=1)}
    review = _review_images(client, _numbered_views(samples), load_prompt(language, "vlm_entities"),
                            _ENTITY_SCHEMA, max_tokens=1500)
    candidates = review.get("entities")
    entities: dict[int, SceneEntity] = {}
    ambiguous: set[int] = set()
    for row in candidates[:8] if isinstance(candidates, list) else []:
        if not isinstance(row, dict) or type(number := row.get("id")) is not int or number < 1:
            continue
        if number in entities:
            ambiguous.add(number)
            continue
        label, kind = _evidence_text(row.get("label")), row.get("kind")
        if not label or kind not in _ENTITY_KINDS:
            continue
        observations = [
            {"time": times[ordinal], "box": box}
            for ordinal, location in sorted(_frame_rows(row.get("observations")).items())
            if ordinal in times and (box := _target_box(location.get("box"))) is not None
        ]
        if observations:
            entities[number] = {
                "id": f"{scene.start:.3f}:{number}", "label": label, "kind": kind, "observations": observations,
            }
    for number in ambiguous:
        del entities[number]
    traces: dict[tuple[str, tuple[tuple[float, Box], ...]], SceneEntity] = {}
    for number, entity in entities.items():
        observations = entity["observations"]
        if len(observations) >= 2:
            trace = (entity["kind"], tuple((row["time"], row["box"]) for row in observations))
            entities[number] = traces.setdefault(trace, entity)
    unique = {entity["id"]: entity for entity in entities.values()}
    return list(unique.values()), _entity_events(review.get("events"), times, entities)


def _locate_visible_entity(
    client: OllamaClient, image: str, target: str, language: str,
) -> Box | None:
    prompt = load_prompt(language, "vlm_locate_entity").format(target=target)
    review = _review_images(client, [{"type": "image_url", "image_url": {"url": image}}], prompt, {
        "type": "object", "required": ["found", "box", "evidence"],
        "properties": {
            "found": {"type": "boolean"}, "box": {"type": "array", "items": {"type": "integer"}},
            "evidence": {"type": "string"},
        },
    }, max_tokens=250)
    # A still-frame review can locate an object but its prose cannot establish motion.
    return _target_box(review.get("box")) if review.get("found") is True and _evidence_text(review.get("evidence")) else None


def _boxes_agree(first: Box, second: Box) -> bool:
    intersection = max(0, min(first[2], second[2]) - max(first[0], second[0])) * max(
        0, min(first[3], second[3]) - max(first[1], second[1])
    )
    total = (first[2] - first[0]) * (first[3] - first[1]) + (second[2] - second[0]) * (second[3] - second[1])
    return 3 * intersection >= total


def _refine_tool_observation(
    client: OllamaClient, image: str, target: str, coarse: Box, language: str, crop_frame: FrameCropper,
) -> EntityLocalization | None:
    box = _locate_visible_entity(client, image, target, language)
    if box is None:
        return None
    result: EntityLocalization = {"box": box, "coarse_box": coarse, "method": "whole_frame"}
    if _boxes_agree(coarse, box):
        return result
    if max(abs((box[axis] + box[axis + 2]) - (coarse[axis] + coarse[axis + 2]))
           for axis in range(2)) > 320:
        return None
    region = (max(0, min(coarse[0], box[0]) - 90), max(0, min(coarse[1], box[1]) - 90),
              min(1000, max(coarse[2], box[2]) + 90), min(1000, max(coarse[3], box[3]) + 90))
    cropped = _local_image(image, region, crop_frame)
    local_box = _locate_visible_entity(client, cropped, target, language) if cropped is not None else None
    if local_box is None:
        return None
    left, top, right, bottom = region
    crop_box: Box = (
        round(left + local_box[0] * (right - left) / 1000),
        round(top + local_box[1] * (bottom - top) / 1000),
        round(left + local_box[2] * (right - left) / 1000),
        round(top + local_box[3] * (bottom - top) / 1000),
    )
    if not _boxes_agree(box, crop_box):
        return None
    result.update(method="whole_frame_and_crop", crop_box=crop_box)
    return result


def _review_small_tools(
    client: OllamaClient, entities: list[SceneEntity], events: list[EntityEventCandidate],
    images: dict[float, str], language: str, crop_frame: FrameCropper,
) -> None:
    requests = 0
    for entity in entities:
        spans = [(event["start"], event["end"]) for event in events if any(
            part["entity_id"] == entity["id"] and part["role"] == "tool" for part in event["participants"]
        )]
        if not spans:
            continue
        for observed in entity["observations"]:
            time, coarse = observed["time"], observed["box"]
            if min(coarse[2] - coarse[0], coarse[3] - coarse[1]) > 180 or not any(
                start <= time <= end for start, end in spans
            ):
                continue
            if requests == 6:
                return
            requests += 1
            if localization := _refine_tool_observation(client, images[time], entity["label"], coarse,
                                                        language, crop_frame):
                observed["localization"] = localization


def _review_contact_point(
    client: OllamaClient, image: str, tool: str, workpiece: str, tool_box: Box, workpiece_box: Box,
    language: str, crop_frame: FrameCropper,
) -> tuple[int, int] | None:
    tolerance = 24
    left, top = max(tool_box[0], workpiece_box[0]), max(tool_box[1], workpiece_box[1])
    right, bottom = min(tool_box[2], workpiece_box[2]), min(tool_box[3], workpiece_box[3])
    if left > right + tolerance or top > bottom + tolerance:
        return None
    # Review the possible interface. A wider view can make an overlap in
    # projection look like contact when the point of contact is indistinct.
    padding = 65
    region = (
        max(0, min(left, right) - padding), max(0, min(top, bottom) - padding),
        min(1000, max(left, right) + padding), min(1000, max(top, bottom) + padding),
    )
    cropped = _local_image(image, region, crop_frame)
    if cropped is None:
        return None
    prompt = load_prompt(language, "vlm_tool_contact").format(tool=tool, workpiece=workpiece)
    review = _review_images(client, [{"type": "image_url", "image_url": {"url": cropped}}], prompt, {
        "type": "object", "required": ["state", "point", "evidence"],
        "properties": {
            "state": {"type": "string", "enum": ["contact", "separate", "uncertain"]},
            "point": {"type": "array", "items": {"type": "integer"}},
            "evidence": {"type": "string"},
        },
    }, max_tokens=260)
    point = review.get("point")
    if (review.get("state") != "contact" or not _evidence_text(review.get("evidence"))
            or not isinstance(point, list) or len(point) != 2
            or any(type(value) is not int or not 0 <= value <= 1000 for value in point)):
        return None
    x = round(region[0] + point[0] * (region[2] - region[0]) / 1000)
    y = round(region[1] + point[1] * (region[3] - region[1]) / 1000)
    if all(box[0] - tolerance <= x <= box[2] + tolerance and box[1] - tolerance <= y <= box[3] + tolerance
           for box in (tool_box, workpiece_box)):
        return x, y
    return None


def _review_entity_contacts(
    client: OllamaClient, entities: list[SceneEntity], events: list[EntityEventCandidate],
    images: dict[float, str], language: str, crop_frame: FrameCropper,
) -> None:
    by_id = {entity["id"]: entity for entity in entities}
    reviewed: dict[tuple[str, str, float], tuple[int, int] | None] = {}
    for event in events:
        tools = [by_id[part["entity_id"]] for part in event["participants"] if part["role"] == "tool"]
        affected = [by_id[part["entity_id"]] for part in event["participants"] if part["role"] == "affected"]
        witnesses: list[EntityContactObservation] = []
        for tool in tools:
            for workpiece in affected:
                positions = {row["time"]: row["box"] for row in workpiece["observations"]}
                for candidate in tool["observations"]:
                    time, location = candidate["time"], candidate.get("localization")
                    if location is None or time not in positions or not event["start"] <= time <= event["end"]:
                        continue
                    key = (tool["id"], workpiece["id"], time)
                    if key not in reviewed and len(reviewed) < 6:
                        reviewed[key] = _review_contact_point(
                            client, images[time], tool["label"], workpiece["label"], location["box"], positions[time],
                            language, crop_frame,
                        )
                    if point := reviewed.get(key):
                        witnesses.append({"time": time, "tool_id": tool["id"], "affected_id": workpiece["id"],
                                          "point": point})
        if witnesses:
            event["contact_observations"] = sorted(witnesses, key=lambda row: row["time"])


def _measure_workpiece_sequence(
    scene: Scene, witnesses: tuple[tuple[float, SurfaceFrame], tuple[float, SurfaceFrame], tuple[float, SurfaceFrame]],
    sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder,
) -> SurfaceChange | None:
    first, last = witnesses[0][0], witnesses[-1][0]
    interval = .12
    steps = math.ceil((last - first) / interval)
    distributed = [round(first + (last - first) * step / steps, 3) for step in range(1, steps)]
    # Keep requests just before their nominal PTS to handle decoder clock rounding.
    fixed = [round(first + interval * step, 3) - .00049 for step in range(1, steps)]
    for requested in (distributed, fixed):
        samples = [(time, frame) for time, jpeg in sample_frames(scene, requested)
                   if first < time < last and (frame := decode_rgb(jpeg)) is not None]
        if change := measure_tracked_workpiece_change(witnesses, samples):
            return change
    return None


def _measure_entity_workpiece_changes(
    entities: list[SceneEntity], events: list[EntityEventCandidate], images: dict[float, str],
    decode_rgb: RgbFrameDecoder, *, scene: Scene | None = None, sample_frames: FrameSampler | None = None,
    client: OllamaClient | None = None, crop_frame: FrameCropper | None = None, language: str = "en",
) -> None:
    by_id = {entity["id"]: entity for entity in entities}
    positions = {
        (entity["id"], row["time"]): row["localization"]["box"] if "localization" in row else row["box"]
        for entity in entities for row in entity["observations"]
    }
    decoded: dict[float, RgbFrame | None] = {}

    def surface(tool: str, affected: str, time: float, point: tuple[int, int]) -> SurfaceFrame | None:
        if time not in images or (tool, time) not in positions or (affected, time) not in positions:
            return None
        if time not in decoded:
            decoded[time] = decode_rgb(base64.b64decode(images[time].partition(",")[2]))
        frame = decoded[time]
        return SurfaceFrame(frame, positions[affected, time], positions[tool, time], point) if frame is not None else None

    tried_sequence = False
    tried_supplement = False
    for event in events:
        grouped: dict[tuple[str, str], list[EntityContactObservation]] = {}
        for observation in event.get("contact_observations", []):
            grouped.setdefault((observation["tool_id"], observation["affected_id"]), []).append(observation)
        changes: list[EntityWorkpieceChange] = []
        for (tool, affected), witnesses in grouped.items():
            change = None
            contact_at = None
            tracked = False
            try:
                frames = [frame for witness in witnesses if (
                    frame := surface(tool, affected, witness["time"], witness["point"])
                ) is not None]
                if len(witnesses) == len(frames) == 3:
                    before, changed, retained = frames
                    first, middle, last = (row["time"] for row in witnesses)
                    point = changed.point
                    if scene is None or any(start <= first < middle < last < end for start, end in scene.shot_spans):
                        change = measure_workpiece_change(before, changed, retained)
                        if (change is None and not tried_sequence and sample_frames is not None and scene is not None
                                and min(middle - first, last - middle) >= .16 and last - first <= 8):
                            tried_sequence = True
                            change = _measure_workpiece_sequence(
                                scene, ((first, before), (middle, changed), (last, retained)), sample_frames, decode_rgb,
                            )
                            tracked = change is not None
                if change is None and scene is not None:
                    event_start, event_end = event.get("start", scene.start), event.get("end", scene.end)
                    available = sorted(time for time in images if event_start <= time <= event_end
                                       and (tool, time) in positions and (affected, time) in positions)
                    pair_surface = partial(surface, tool, affected)
                    result = _measure_exposed_workpiece(scene, available, witnesses, pair_surface)
                    if (result is None and not tried_supplement and sample_frames is not None
                            and client is not None and crop_frame is not None and len(available) >= 3):
                        center = (available[0] + available[-1]) / 2
                        eligible = [row for row in witnesses if available[0] + .4 <= row["time"] <= available[-1] - .4]
                        contact = min(eligible, key=lambda row: abs(row["time"] - center), default=None)
                        anchor = pair_surface(contact["time"], contact["point"]) if contact is not None else None
                        if contact is not None and anchor is not None:
                            tried_supplement = True
                            acquired = _acquire_exposed_workpiece_frames(
                                client, scene, available[0], contact["time"], available[-1], anchor,
                                by_id[tool]["label"], by_id[affected]["label"], images,
                                sample_frames, crop_frame, language, decode_rgb,
                            )
                            result = _measure_supplemented_workpiece(
                                scene, available, contact, pair_surface, acquired, decode_rgb,
                            )
                            if result is not None:
                                used = set(result[0]) & acquired.keys()
                                for pts in sorted(used):
                                    image, tool_box, workpiece_box = acquired[pts]
                                    images[pts] = image
                                    for entity_id, box in ((tool, tool_box), (affected, workpiece_box)):
                                        positions[entity_id, pts] = box
                                        observations = by_id[entity_id]["observations"]
                                        observations.append({"time": pts, "box": box})
                                        observations.sort(key=lambda row: row["time"])
                    if result is not None:
                        (first, contact_at, middle, last), change, point = result
            except (OSError, RuntimeError, cv2.error) as exc:
                LOG.debug("Workpiece surface comparison was unavailable: %s", exc)
                continue
            if change is None:
                continue
            changes.append({
                "tool_id": tool, "affected_id": affected, "before": first, "changed_at": middle,
                "retained_at": last, "point": point, "radius_px": change.radius_px,
                "changed_pixels": change.changed_pixels, "compared_pixels": change.compared_pixels,
                "changed_fraction": change.changed_fraction, "surrounding_fraction": change.surrounding_fraction,
            })
            if change.alignment_offsets:
                changes[-1]["alignment_offsets"] = change.alignment_offsets
            if tracked:
                changes[-1]["registration"] = "surface_sequence"
            if contact_at is not None:
                changes[-1].update(registration="contact_anchor", contact_at=contact_at)
        if changes:
            event["workpiece_changes"] = changes


def _measure_exposed_workpiece(
    scene: Scene, available: list[float], contacts: list[EntityContactObservation],
    surface: Callable[[float, tuple[int, int]], SurfaceFrame | None],
) -> tuple[tuple[float, float, float, float], SurfaceChange, tuple[int, int]] | None:
    """Try exposed endpoints for the same local pair within a continuous shot."""
    if len(available) < 4:
        return None
    center = (available[0] + available[-1]) / 2
    for contact in sorted(contacts, key=lambda row: abs(row["time"] - center))[:2]:
        anchor_time = contact["time"]
        point = contact["point"]
        anchor = surface(anchor_time, point)
        if anchor is None:
            continue
        earlier = [time for time in available if time < anchor_time]
        later = [time for time in available if time >= anchor_time + .16]
        if not earlier or len(later) < 2:
            continue
        last = later[-1]
        for first in earlier[-2:][::-1]:
            if not any(start <= first < last < end for start, end in scene.shot_spans):
                continue
            for middle in [pts for pts in later if last - pts >= .16][:2]:
                before, changed, retained = (surface(pts, point) for pts in (first, middle, last))
                if before is not None and changed is not None and retained is not None and (
                    measured := measure_contact_anchored_workpiece_change(anchor, before, changed, retained)
                ):
                    change, position = measured
                    return (first, anchor_time, middle, last), change, position
    return None


def _acquire_exposed_workpiece_frames(
    client: OllamaClient, scene: Scene, first: float, contact: float, last: float, anchor: SurfaceFrame,
    tool: str, workpiece: str, known: dict[float, str], sample_frames: FrameSampler,
    crop_frame: FrameCropper, language: str, decode_rgb: RgbFrameDecoder,
) -> dict[float, tuple[str, Box, Box]]:
    if (min(contact - first, last - contact) < .4 or not any(
        start <= first < last < end for start, end in scene.shot_spans
    )):
        return {}

    halves = ((first, contact), (contact, last))
    requested = []
    for low, high in halves:
        count = min(11, math.ceil((high - low) / .2))
        requested.extend(round(low + (high - low) * step / count, 3) - .00049 for step in range(1, count))
    decoded = {time: _jpeg_data_uri(jpeg) for time, jpeg in sample_frames(scene, requested) if time not in known}
    x, y = anchor.point
    left, top, right, bottom = anchor.workpiece
    x_pad = max(90, min(220, round((right - left) * .6)))
    y_pad = max(90, min(220, round((bottom - top) * .6)))
    region = (max(0, x - x_pad), max(0, y - y_pad), min(1000, x + x_pad), min(1000, y + y_pad))
    width, height, _ = anchor.frame
    size = min((right - left) * width, (bottom - top) * height)
    radius_x, radius_y = round(.10 * size / width), round(.10 * size / height)
    focus = (x - radius_x, y - radius_y, x + radius_x, y + radius_y)
    groups = []
    attachments: list[dict[str, Any]] = []
    for index, (low, high) in enumerate(halves, 1):
        frames = [(time, crop) for time, image in sorted(decoded.items())
                  if low < time < high and (crop := _workpiece_witness_view(image, region, focus, crop_frame))]
        if not frames or (sheet := _action_phase_sheet(frames)) is None:
            return {}
        groups.append(frames)
        attachments.extend(({"type": "text", "text": f"Group {index}"},
                            {"type": "image_url", "image_url": {"url": sheet}}))
    prompt = load_prompt(language, "vlm_workpiece_witnesses").format(tool=tool, workpiece=workpiece)
    shortlist = {"type": "array", "items": {"type": "integer"}, "maxItems": 2}
    review = _review_images(client, attachments, prompt, {
        "type": "object", "required": ["before", "after"],
        "properties": dict.fromkeys(("before", "after"), shortlist),
    }, max_tokens=100, review_stage="Workpiece witness selection")
    acquired = {}
    for name, frames in zip(("before", "after"), groups, strict=True):
        indexes = review.get(name)
        if not isinstance(indexes, list):
            return {}
        candidates = dict.fromkeys(index for index in indexes[:2] if type(index) is int and 1 <= index <= len(frames))
        count = len(acquired)
        for index in candidates:
            pts = frames[index - 1][0]
            image = decoded[pts]
            affected_box = _locate_visible_entity(client, image, workpiece, language)
            if affected_box is None or not _boxes_agree(anchor.workpiece, affected_box):
                continue
            tool_box = _locate_visible_entity(client, image, tool, language)
            frame = decode_rgb(base64.b64decode(image.partition(",")[2]))
            if tool_box is None or frame is None:
                continue
            acquired[pts] = (image, tool_box, affected_box)
            visibility = workpiece_contact_visibility(anchor, SurfaceFrame(frame, affected_box, tool_box, anchor.point))
            LOG.info("Workpiece %s witness at %.3f s has %.0f%% of the local area available",
                     name, pts, visibility * 100)
            if visibility >= .5:
                break
        if len(acquired) == count:
            return {}
    return acquired


def _workpiece_witness_view(image: str, region: Box, focus: Box, crop_frame: FrameCropper) -> str | None:
    crop = _local_image(image, region, crop_frame)
    if crop is None:
        return None
    pixels = cv2.imdecode(np.frombuffer(base64.b64decode(crop.partition(",")[2]), dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None:
        return None
    height, width = pixels.shape[:2]
    dx, dy = region[2] - region[0], region[3] - region[1]
    left, top, right, bottom = focus
    start = (round((left - region[0]) * width / dx), round((top - region[1]) * height / dy))
    end = (round((right - region[0]) * width / dx), round((bottom - region[1]) * height / dy))
    cv2.rectangle(pixels, start, end, (30, 225, 255), 1)
    valid, encoded = cv2.imencode(".jpg", pixels)
    return _jpeg_data_uri(encoded.tobytes()) if valid else None


def _measure_supplemented_workpiece(
    scene: Scene, available: list[float], contact: EntityContactObservation,
    existing: Callable[[float, tuple[int, int]], SurfaceFrame | None],
    acquired: dict[float, tuple[str, Box, Box]], decode_rgb: RgbFrameDecoder,
) -> tuple[tuple[float, float, float, float], SurfaceChange, tuple[int, int]] | None:
    if len(acquired) < 2:
        return None

    def surface(pts: float, point: tuple[int, int]) -> SurfaceFrame | None:
        if pts not in acquired:
            return existing(pts, point)
        image, tool, workpiece = acquired[pts]
        frame = decode_rgb(base64.b64decode(image.partition(",")[2]))
        return SurfaceFrame(frame, workpiece, tool, point) if frame is not None else None

    return _measure_exposed_workpiece(scene, sorted({*available, *acquired}), [contact], surface)


def _verified_frame_facts(
    client: OllamaClient, candidates: list[dict[str, Any]], scene: Scene,
    evidence: dict[int, tuple[float, str]], language: str, *, target: str = "",
) -> list[FrameFact]:
    schema = {
        "type": "object",
        "properties": {"supported": {"type": "boolean"}, "evidence": {"type": "string"}},
        "required": ["supported", "evidence"],
    }
    facts: list[FrameFact] = []
    for source in _timed_actions(candidates, evidence, scene)[:2]:
        fact = source["text"]
        if (asserts_cut(fact) or any(match(fact) for match, _ in SUPPORT_EVIDENCE)):
            continue
        first, last = source["from_frame"], source["to_frame"]
        if target:
            prompt = load_prompt(language, "vlm_key_pose_verify").format(target=target, fact=fact)
            indexes = dict.fromkeys((first, (first + last) // 2, last))
        else:
            prompt = load_prompt(language, "vlm_frame_fact").format(fact=fact)
            indexes = (first, last)
        for index in indexes:
            review = _review_images(client, [
                {"type": "image_url", "image_url": {"url": evidence[index][1]}},
            ], prompt, schema)
            if review.get("supported") is not True or not _evidence_text(review.get("evidence")):
                break
        else:
            row: FrameFact = {"text": fact, "start": source["start"], "end": source["end"]}
            if target:
                row.update(kind="key_pose", middle=evidence[(first + last) // 2][0])
            if row not in facts:
                facts.append(row)
    return facts


def _tracked_actor(entities: list[SceneEntity], visibility: SubjectVisibility) -> SceneEntity | None:
    target = visibility["target"]
    people = [entity for entity in entities if entity["kind"] == "person"]
    anchor = next((row["time"] for row in visibility["observations"]
                   if row["frame"] == visibility["anchor_frame"] and row["state"] == "visible"), None)
    box = visibility.get("anchor_box")
    if anchor is not None and box is not None:
        # Separate model requests can describe the same actor differently.
        matching = [entity for entity in people if any(
            row["time"] == anchor and _boxes_agree(box, row["box"]) for row in entity["observations"]
        )]
    else:
        matching = [entity for entity in people if entity["label"].casefold() == target.casefold()]
    return matching[0] if len(matching) == 1 and "camera_only_motion" not in visibility else None


def _is_event_actor(event: EntityEventCandidate, actor: SceneEntity) -> bool:
    return {part["entity_id"] for part in event["participants"] if part["role"] == "actor"} == {actor["id"]}


def _review_key_action_pose(
    client: OllamaClient, scene: Scene, entities: list[SceneEntity], events: list[EntityEventCandidate],
    visibility: SubjectVisibility, sample_frames: FrameSampler, language: str,
) -> list[FrameFact]:
    actor = _tracked_actor(entities, visibility)
    if actor is None:
        return []
    target = visibility["target"]
    observations = sorted(visibility["observations"], key=lambda row: row["time"])
    for event in events:
        if not _is_event_actor(event, actor):
            continue
        inside = [row for row in observations if event["start"] <= row["time"] <= event["end"]]
        if len(inside) < 2 or any(row["state"] not in {"visible", "reappeared"} for row in inside):
            continue
        start, end = inside[0]["time"], inside[-1]["time"]
        if end - start < 1.2 or not any(low <= start < end < high for low, high in scene.shot_spans):
            continue
        requests = [round(start + (end - start) * index / 6, 3) - .00049 for index in range(7)]
        try:
            samples = sorted({time: _jpeg_data_uri(data) for time, data in sample_frames(scene, requests)
                              if start <= time <= end}.items())
        except (OSError, RuntimeError) as exc:
            LOG.debug("Could not sample key pose evidence in scene %d: %s", scene.id, exc)
            return []
        evidence = dict(enumerate(samples, start=1))
        step = max(2, len(samples) // 2)
        pairs = [(first, first + step) for first in range(1, len(samples) - step + 1)
                 if 1.2 <= evidence[first + step][0] - evidence[first][0] <= 4.0]
        if not pairs:
            return []
        options = ", ".join(f"{index}: Frame {first}–{last}" for index, (first, last) in enumerate(pairs, 1))
        limit = 8 if language == "zh" else 24
        prompt = load_prompt(language, "vlm_key_pose").format(target=target, cue=event["text"], options=options,
                                                            limit=limit)
        schema = {"type": "object", "required": ["facts"], "properties": {"facts": {
            "type": "array", "maxItems": 2, "items": {"type": "object", "required": ["pair", "text"],
                "properties": {"pair": {"type": "integer", "enum": list(range(1, len(pairs) + 1))},
                               "text": {"type": "string"}}},
        }}}
        review = _review_images(client, _numbered_views(samples), prompt, schema, max_tokens=350)
        proposals: list[dict[str, Any]] = []
        rows = review.get("facts")
        for row in rows[:2] if isinstance(rows, list) else []:
            if (not isinstance(row, dict) or type(index := row.get("pair")) is not int
                    or not 1 <= index <= len(pairs)):
                continue
            # Review a complete clause at its natural boundary. Capping the
            # generated string in the schema can cut a sentence mid-word.
            phrase = re.split(r"[,，;；]", _evidence_text(row.get("text")), maxsplit=1)[0].strip()
            if not 0 < len(phrase) <= limit:
                continue
            first, last = pairs[index - 1]
            proposals.append({"from_frame": first, "to_frame": last, "text": phrase})
        return _verified_frame_facts(client, proposals, scene, evidence, language, target=target)
    return []


def _same_subject_evidence(
    client: OllamaClient, views: list[str | None], target: str, language: str, *, review_stage: str = "",
) -> str:
    if not all(views):
        return ""
    prompt = load_prompt(language, "vlm_motion_identity").format(target=target)
    review = _review_images(client, [{"type": "image_url", "image_url": {"url": view}} for view in views], prompt, {
        "type": "object", "required": ["same_subject", "evidence"],
        "properties": {"same_subject": {"type": "boolean"}, "evidence": {"type": "string"}},
    }, review_stage=review_stage)
    return _evidence_text(review.get("evidence")) if review.get("same_subject") is True else ""


def _review_local_visibility(
    client: OllamaClient, views: list[str], target: str, language: str, *, aligned: bool,
    detail: tuple[str, str] | None,
) -> dict[str, Any]:
    alignment = text(language, "vlm.aligned_crops") if aligned else ""
    identity_views = [{"type": "image_url", "image_url": {"url": image}} for image in (detail or views)]
    prompt = load_prompt(language, "vlm_subject_identity").format(target=target, alignment=alignment)
    check = _review_images(client, identity_views, prompt, _LOCAL_VISIBILITY_SCHEMA)
    if (
        aligned and check.get("identity") == "not_recognized"
        and (detail or check.get("position_basis") not in ("fixed_landmark", "entry_behind_blocker")
             or not _evidence_text(check.get("occluder")))
    ):
        content = [{"type": "image_url", "image_url": {"url": image}} for image in views]
        prompt = load_prompt(language, "vlm_local_visibility").format(target=target, alignment=alignment)
        coverage = _review_images(client, content, prompt, _BLOCKER_SCHEMA)
        if coverage.get("state") == "occluded" and coverage.get("position_basis") == "fixed_landmark":
            return {**coverage, "identity": "not_recognized"}
        if detail:
            return {"identity": "not_recognized"}
    return check


def _subject_visibility(
    client: OllamaClient, value: Any, evidence: dict[int, tuple[float, str]],
    images: list[dict[str, Any]], language: str, crop_frame: FrameCropper | None,
) -> SubjectVisibility | None:
    if not isinstance(value, dict):
        return None
    target = _evidence_text(value.get("target"))
    anchor = value.get("anchor_frame")
    if not target or type(anchor) is not int or anchor not in evidence:
        return None
    coarse = _frame_rows(value.get("observations"))
    numbers = [number for number in sorted(evidence) if number > anchor]
    states = [coarse.get(number, {}).get("state") for number in numbers]
    crops: dict[int, tuple[str, bool]] = {}
    anchor_box = box = _target_box(value.get("anchor_box"))
    region = _context_box(box, (190, 175)) if box else None
    anchor_crop = _local_image(evidence[anchor][1], region, crop_frame) if numbers and region and crop_frame else None
    detail_region = _context_box(box, (35, 45)) if box and box[2] - box[0] <= 200 and box[3] - box[1] <= 250 else None
    anchor_detail = (
        _local_image(evidence[anchor][1], detail_region, crop_frame) if anchor_crop and detail_region and crop_frame else None
    )
    if anchor_crop and region and box and crop_frame:
        for number in numbers:
            box = _target_box(coarse.get(number, {}).get("box")) or box
            focus_region = _context_box(box, (190, 175))
            if focus := _local_image(evidence[number][1], focus_region, crop_frame):
                crops[number] = focus, focus_region == region
    checks = {}
    if any(number not in crops and state in ("visible", "occluded") for number, state in zip(numbers, states, strict=True)):
        instruction = load_prompt(language, "vlm_visibility").format(target=target, anchor=anchor)
        checks = _frame_rows(
            _review_images(client, images, instruction, _VISIBILITY_SCHEMA, array_field="checks").get("checks")
        )
    observations: list[VisibilityObservation] = [
        {"frame": anchor, "time": evidence[anchor][0], "state": "visible"},
    ]
    gap = False
    last_seen = None
    for number, state in zip(numbers, states, strict=True):
        observation: VisibilityObservation = {"frame": number, "time": evidence[number][0], "state": "tracking_lost"}
        focus, aligned = crops.get(number, (None, False))
        if anchor_crop and focus:
            views = [anchor_crop, last_seen, focus] if last_seen and last_seen != anchor_crop else [anchor_crop, focus]
            detail = None
            if (
                aligned and anchor_detail and detail_region and crop_frame
                and (current_detail := _local_image(evidence[number][1], detail_region, crop_frame))
            ):
                detail = anchor_detail, current_detail
            check = _review_local_visibility(client, views, target, language, aligned=aligned, detail=detail)
        else:
            check = checks.get(number, {})
        reason = _evidence_text(check.get("evidence"))
        cited_anchor = check.get("anchor_frame")
        confirmed = bool(reason) and (bool(focus) or (type(cited_anchor) is int and cited_anchor == anchor))
        occluder = _evidence_text(check.get("occluder"))
        positioned = check.get("position_basis") in ("fixed_landmark", "entry_behind_blocker")
        local_identity = check.get("identity") if focus else None
        matched = local_identity == "same_subject" if focus else state == "visible" and check.get("state") == "same_subject"
        blocked = local_identity == "not_recognized" and positioned if focus else (
            crop_frame is None and state == "occluded" and check.get("state") == "occluded"
        )
        if confirmed and matched:
            observation.update(state="reappeared" if gap else "visible", evidence=reason)
            last_seen = focus or last_seen
        elif confirmed and blocked and occluder:
            observation.update(state="occluded", evidence=reason, occluder=occluder)
        gap = observation["state"] in {"tracking_lost", "occluded"}
        observations.append(observation)
    visibility: SubjectVisibility = {"target": target, "anchor_frame": anchor, "observations": observations}
    if anchor_box is not None:
        visibility["anchor_box"] = anchor_box
    return visibility


def visibility_conflicts(value: str, visibility: SubjectVisibility | None) -> bool:
    """Reject continuity claims when verified samples contain a visibility gap."""
    return (
        visibility is not None
        and asserts_unbroken_visibility(value)
        and ("frame_exit" in visibility or "frame_return" in visibility or any(
            row["state"] in {"tracking_lost", "occluded", "reappeared"}
            for row in (*visibility["observations"], *visibility.get("short_track", []))
        ))
    )


def subject_claim_conflicts(value: str, visibility: SubjectVisibility | None) -> bool:
    """Check subject prose against the evidence in this source track."""
    if visibility is None:
        return False
    target = visibility["target"]
    return (
        visibility_conflicts(value, visibility)
        or ("camera_only_motion" in visibility and asserts_target_motion(value, target))
        or (asserts_target_return(value, target) and not visibility_return_witnesses(visibility))
    )


def _visibility_description(visibility: SubjectVisibility, language: str) -> tuple[str, list[str]]:
    target = visibility["target"]
    if language == "en" and target.casefold().startswith(("a ", "an ", "the ")):
        target = target.partition(" ")[2].lstrip()
    states = {
        row["state"] for row in (*visibility["observations"], *visibility.get("short_track", []))
    }
    facts = []
    if "occluded" in states:
        facts.append(text(language, "vlm.visibility_blocked", target=target))
    if visibility_return_witnesses(visibility):
        facts.append(text(language, "vlm.visibility_returned", target=target))
    return text(language, "vlm.visibility_anchor", target=target), facts


def _project_track(
    earlier: tuple[float, Box], later: tuple[float, Box], time: float, *, continued: bool, trailing: int = 0,
) -> Box | None:
    prior_time, prior = earlier
    last_time, last = later
    horizon = 0.50 if continued else 0.36
    if not 0 < last_time - prior_time <= 0.32 or not 0 < time - last_time <= horizon:
        return None
    if trailing:
        edge = 0 if trailing > 0 else 2
        dx = last[edge] - prior[edge]
        if dx * trailing < 0:
            return None
    else:
        dx = (last[0] + last[2] - prior[0] - prior[2]) / 2
    # Keep the bottom edge as the vertical reference when the visible area shrinks.
    # A trailing fragment clipped by the image edge has no measured lower edge.
    dy = 0 if trailing and 1000 in (prior[3], last[3]) else last[3] - prior[3]
    distance = math.hypot(dx, dy)
    if distance < 10 or distance / (last_time - prior_time) > 850:
        return None
    scale = (time - last_time) / (last_time - prior_time)
    left, top, right, bottom = last
    x, y = round(dx * scale), round(dy * scale)
    return _target_box([left + x, top + y, right + x, bottom + y])


def _track_is_covered(target: Box, blocker: Box) -> bool:
    left, top, right, bottom = target
    width = max(0, min(right, blocker[2]) - max(left, blocker[0]))
    height = max(0, min(bottom, blocker[3]) - max(top, blocker[1]))
    return width * height >= 0.55 * (right - left) * (bottom - top)


def _review_track_crop(
    client: OllamaClient, reference: str, image: str, reference_box: Box, region: Box,
    crop_frame: FrameCropper, prompt: str, schema: dict[str, Any],
) -> dict[str, Any]:
    first = _local_image(reference, reference_box, crop_frame)
    second = _local_image(image, region, crop_frame)
    if first is None or second is None:
        return {}
    result = _review_images(client, [
        {"type": "image_url", "image_url": {"url": first}},
        {"type": "image_url", "image_url": {"url": second}},
    ], prompt, schema)
    if box := _target_box(result.get("box")):
        left, top, right, bottom = region
        result["box"] = [round(origin + edge * (bound - origin) / 1000)
                         for origin, bound, edge in zip((left, top) * 2, (right, bottom) * 2, box, strict=True)]
    return result


def _fixed_landmark_score(reference: RgbFrame, candidate: RgbFrame, box: Box) -> float | None:
    """Compare a small anchor at fixed coordinates only when surrounding pixels support that view."""
    width, height, raw = reference
    if min(width, height) < 48 or candidate[:2] != (width, height):
        return None
    if len(raw) != width * height * 3 or len(candidate[2]) != len(raw):
        return None
    first = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
    current = np.frombuffer(candidate[2], dtype=np.uint8).reshape(first.shape)
    x0, y0, x1, y1 = np.rint(np.asarray(box) * np.asarray((width, height, width, height)) / 1000).astype(int)
    short_side = min(x1 - x0, y1 - y0)
    if short_side < 10:
        return None
    stable = []
    # Small patches leave room for foreground motion. Require matches across
    # both axes so a single strip cannot establish the fixed view on its own.
    rows, columns = 6, 8
    for row in range(rows):
        top, bottom = row * height // rows, (row + 1) * height // rows
        for column in range(columns):
            left, right = column * width // columns, (column + 1) * width // columns
            if max(left, x0) < min(right, x1) and max(top, y0) < min(bottom, y1):
                continue
            tile = first[top:bottom, left:right]
            if tile.reshape(-1, 3).std(axis=0).mean() < 9:
                continue
            aligned = current[top:bottom, left:right]
            if cv2.matchTemplate(aligned, tile, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.83:
                stable.append((row, column))
    if len(stable) < 3 or min(len(set(axis)) for axis in zip(*stable, strict=True)) < 2:
        return None
    inset = round(short_side * 0.10)
    template = first[y0 + inset:y1 - inset, x0 + inset:x1 - inset]
    if template.reshape(-1, 3).std(axis=0).mean() < 9:
        return None
    margin = max(1, min(3, short_side // 7))
    region = current[max(0, y0 - margin):min(height, y1 + margin), max(0, x0 - margin):min(width, x1 + margin)]
    return float(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED).max())


def _review_landmark_blocker(
    client: OllamaClient, reference: str, image: str, box: Box, crop_frame: FrameCropper, target: str, language: str,
) -> dict[str, Any]:
    region = _context_box(box, (155, 170))
    left, top, right, bottom = region
    position = [round(1000 * (edge - origin) / extent) for edge, origin, extent in
                zip(box, (left, top) * 2, (right - left, bottom - top) * 2, strict=True)]
    prompt = load_prompt(language, "vlm_landmark_blocker").format(target=target, position=position)
    return _review_track_crop(client, reference, image, box, region, crop_frame, prompt, _TRACK_BLOCKER_SCHEMA)


def _refine_fixed_landmark(
    client: OllamaClient, scene: Scene, visibility: SubjectVisibility,
    evidence: dict[int, tuple[float, str]], sample_frames: FrameSampler, language: str, *,
    tracking: dict[str, Any], crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder,
) -> bool:
    box = _target_box(tracking.get("anchor_box"))
    coarse = _frame_rows(tracking.get("observations"))
    if (box is None or box[2] - box[0] > 200 or box[3] - box[1] > 250
            or not any(_target_box(row.get("box")) == box for row in coarse.values())):
        return False
    anchor, reference_image = evidence[visibility["anchor_frame"]]
    end = scene.end - 0.001
    if end - anchor < 0.20:
        return False
    steps = min(80, math.ceil((end - anchor) / 0.04))
    times = [round(anchor + (end - anchor) * index / steps, 3) for index in range(1, steps + 1)]
    try:
        reference = decode_rgb(base64.b64decode(reference_image.partition(",")[2]))
        if reference is None:
            return False
        images = {pts: _jpeg_data_uri(data) for pts, data in sample_frames(scene, times) if anchor < pts < scene.end}
        images.update({pts: image for pts, image in evidence.values() if pts >= anchor})
        scores = {}
        for pts, image in sorted(images.items()):
            candidate = decode_rgb(base64.b64decode(image.partition(",")[2]))
            if candidate is not None and (score := _fixed_landmark_score(reference, candidate, box)) is not None:
                scores[pts] = score
    except (OSError, RuntimeError, cv2.error) as exc:
        LOG.debug("Fixed landmark samples could not be measured in scene %d: %s", scene.id, exc)
        return False
    visible = {pts for pts, score in scores.items() if score >= 0.81}
    absent = [pts for pts, score in scores.items() if score <= 0.40]
    if len(visible) < 2 or not absent:
        return False
    observations = {row["time"]: row for row in visibility["observations"]}
    checkpoints = sorted({absent[0], absent[-1], *(pts for pts in absent if pts in observations)})
    blockers = {}
    for pts in checkpoints:
        review = _review_landmark_blocker(client, reference_image, images[pts], box, crop_frame,
                                          visibility["target"], language)
        blocker = _target_box(review.get("box"))
        if (review.get("relation") == "covers" and blocker is not None and _track_is_covered(box, blocker)
                and _evidence_text(review.get("occluder")) and _evidence_text(review.get("evidence"))):
            blockers[pts] = blocker, review["occluder"], review["evidence"]
    track: list[ShortTrackObservation] = []
    gap = False
    timeline = list(scores)
    for index, (pts, score) in enumerate(scores.items()):
        item: ShortTrackObservation = {"time": pts, "state": "tracking_lost"}
        if pts in visible:
            next_visible = (
                index + 1 < len(timeline) and 0 < timeline[index + 1] - pts <= 0.13 and timeline[index + 1] in visible
            )
            if not gap or next_visible:
                item.update(state="reappeared" if gap else "visible", box=box,
                            evidence=f"Fixed landmark matches the original source patch ({score:.2f}).")
                gap = False
        elif pts in blockers:
            blocker, name, reason = blockers[pts]
            item.update(state="occluded", predicted_box=box, blocker_box=blocker, occluder=name, evidence=reason)
        gap = item["state"] in ("occluded", "tracking_lost")
        if (row := observations.get(pts)) is not None:
            row["state"] = item["state"]
            for key in ("evidence", "occluder"):
                row.pop(key, None)
                if key in item:
                    row[key] = item[key]
        track.append(item)
    visibility["short_track"] = track
    LOG.info("Verified fixed landmark visibility in scene %d with %d source frames", scene.id, len(track))
    return True


def _track_search_views(box: Box, *, follow_lower: bool) -> tuple[Box, Box]:
    left, top, right, bottom = box
    height = bottom - top
    if follow_lower and height > 1.5 * (right - left):
        reference = (left, top + round(0.51 * height), right, min(1000, bottom + 35))
        search = (max(0, left - 55), top + height // 2, min(1000, right + 175), 1000)
        return reference, search
    return box, _context_box(box, (120, 125))


def _review_track_blocker(
    client: OllamaClient, reference: str, image: str, reference_box: Box, projected: Box,
    crop_frame: FrameCropper, target: str, language: str,
) -> dict[str, Any]:
    left, _, right, _ = projected
    region = (max(0, left - 95), 0, min(1000, right + 175), 1000)
    prompt = load_prompt(language, "vlm_track_blocker").format(target=target)
    return _review_track_crop(client, reference, image, reference_box, region, crop_frame, prompt, _TRACK_BLOCKER_SCHEMA)


def _earlier_moving_occlusion(
    client: OllamaClient, scene: Scene, target: str, first: ShortTrackObservation,
    visible: list[tuple[float, Box]], trailing: int, reference: str, uncertain_at: float, *,
    sample_frames: FrameSampler, crop_frame: FrameCropper, language: str,
) -> list[ShortTrackObservation]:
    """Check up to two nearby native frames before a verified moving occlusion."""
    end = first["time"]
    start_ms = max(math.ceil(1000 * uncertain_at), round(1000 * end) - 85)
    requests = [tick / 1000 for tick in range(start_ms + 1, round(1000 * end))]
    try:
        samples = dict(sample_frames(scene, requests)) if requests else {}
    except (OSError, RuntimeError):
        return []
    frames = sorted((pts for pts in samples if max(uncertain_at, end - .0851) < pts < end), reverse=True)
    earlier = []
    blocker = first["blocker_box"]
    name = first["occluder"]
    for pts in frames[:2]:
        projected = _project_track(visible[-2], visible[-1], pts, continued=False, trailing=trailing)
        if projected is None:
            break
        check = _review_track_blocker(client, reference, _jpeg_data_uri(samples[pts]), visible[-1][1], projected,
                                    crop_frame, target, language)
        box = _target_box(check.get("box"))
        reason = _evidence_text(check.get("evidence"))
        if box is None or check.get("relation") != "covers" or not reason:
            break
        shared = _target_box([max(blocker[0], box[0]), max(blocker[1], box[1]),
                              min(blocker[2], box[2]), min(blocker[3], box[3])])
        if _evidence_text(check.get("occluder")).casefold() != name.casefold() or (
            shared is None or not _track_is_covered(projected, shared)
        ):
            break
        earlier.append(ShortTrackObservation(time=pts, state="occluded", predicted_box=projected,
                                             blocker_box=box, occluder=name, evidence=reason))
        blocker = box
    return list(reversed(earlier))


def _trailing_fragment(subject: Box, foreground: Box, direction: int) -> Box | None:
    left, top, right, bottom = subject
    near_left, near_top, near_right, near_bottom = foreground
    vertical = min(bottom, near_bottom) - max(top, near_top)
    if vertical < 0.55 * (bottom - top):
        return None
    # A foreground box can remove a leading side, while an internal or unrelated box is ambiguous.
    if direction > 0 and near_right >= right - 18 and left < near_left < right:
        return left, top, near_left, bottom
    if direction < 0 and near_left <= left + 18 and left < near_right < right:
        return near_right, top, right, bottom
    return None


def _refine_occlusion(
    client: OllamaClient, scene: Scene, visibility: SubjectVisibility,
    evidence: dict[int, tuple[float, str]], sample_frames: FrameSampler, language: str,
    *, tracking: dict[str, Any], crop_frame: FrameCropper,
) -> None:
    observations = visibility["observations"]
    gap = next(((previous, current) for previous, current in pairwise(observations)
                if previous["state"] in ("visible", "reappeared") and current["state"] == "tracking_lost"), None)
    if gap is None:
        return
    previous, current = gap
    time = current["time"]
    requests = sorted({round(time + offset, 3) for offset in (-0.96, -0.72, -0.48, -0.32, -0.16, 0, 0.16)
                       if previous["time"] < time + offset < scene.end})
    if len(requests) < 3:
        return
    try:
        images = {pts: _jpeg_data_uri(data) for pts, data in sample_frames(scene, requests)
                  if previous["time"] < pts < scene.end and requests[0] - 0.001 <= pts <= requests[-1] + 0.06}
    except (OSError, RuntimeError) as exc:
        LOG.warning("Short track samples could not be decoded for scene %d: %s", scene.id, exc)
        return
    images.setdefault(time, evidence[current["frame"]][1])
    samples = sorted(images.items())
    if len(samples) < 3:
        return
    reference = evidence[previous["frame"]][1]
    coarse = _frame_rows(tracking.get("observations"))
    reference_box = _target_box(coarse.get(previous["frame"], {}).get("box"))
    if reference_box is None and previous["frame"] == visibility["anchor_frame"]:
        reference_box = _target_box(tracking.get("anchor_box"))
    if reference_box is not None:
        reference = _local_image(reference, reference_box, crop_frame) or reference
    prompt = load_prompt(language, "vlm_short_track").format(target=visibility["target"])
    LOG.info("Reviewing a visibility gap with %d local samples in scene %d", len(samples), scene.id)
    checks = [_review_images(client, [
        {"type": "image_url", "image_url": {"url": reference}},
        {"type": "image_url", "image_url": {"url": image}},
    ], prompt, _SHORT_TRACK_SCHEMA) for _, image in samples]
    visible: list[tuple[float, Box]] = []
    track: list[ShortTrackObservation] = []
    last_blocker: tuple[float, Box] | None = None
    missed = False
    locator_reviews = 0
    blocker_reviews = 0
    trailing = 0
    checked_occlusion_onset = False
    for (pts, image), check in zip(samples, checks, strict=True):
        item: ShortTrackObservation = {"time": pts, "state": "tracking_lost"}
        matched_trailing = 0
        identity = check.get("identity")
        located = bool(_target_box(check.get("box")) and _evidence_text(check.get("evidence")) and (
            identity == "same_subject" or (identity == "hidden" and _evidence_text(check.get("occluder")))
        ))
        needs_location = not located or (identity == "hidden" and last_blocker is None)
        if visible and needs_location and locator_reviews < 2 and pts - visible[-1][0] <= 0.321:
            last_time, last_box = visible[-1]
            reference_part, search = _track_search_views(last_box, follow_lower=len(visible) >= 2)
            direction = ""
            travel = 0
            if len(visible) >= 2:
                prior_box = visible[-2][1]
                displacement = last_box[0] + last_box[2] - prior_box[0] - prior_box[2]
                if abs(displacement) >= 16:
                    travel = 1 if displacement > 0 else -1
                    direction = text(language, "vlm.track_right" if travel > 0 else "vlm.track_left")
            instruction = load_prompt(language, "vlm_track_reanchor").format(target=visibility["target"], direction=direction)
            candidate = _review_track_crop(client, images[last_time], image, reference_part, search, crop_frame,
                                           instruction, _SHORT_TRACK_SCHEMA)
            locator_reviews += 1
            box = _target_box(candidate.get("box"))
            width_limit = (last_box[2] - last_box[0]) * (1.35 if reference_part != last_box else 1.50)
            if (candidate.get("identity") == "same_subject" and box and box[2] - box[0] > width_limit
                    and reference_part != last_box and travel and _evidence_text(candidate.get("evidence"))):
                prompt = load_prompt(language, "vlm_track_foreground").format(
                    target=visibility["target"], hint=_evidence_text(candidate.get("occluder")),
                )
                foreground = _review_track_crop(client, images[last_time], image, reference_part, search, crop_frame,
                                                 prompt, _TRACK_BLOCKER_SCHEMA)
                front_box = _target_box(foreground.get("box"))
                front_reason = _evidence_text(foreground.get("evidence"))
                if (front_box and foreground.get("relation") == "covers" and front_reason
                        and _evidence_text(foreground.get("occluder"))):
                    fragment = _trailing_fragment(box, front_box, travel)
                    if fragment and 0.22 * (last_box[2] - last_box[0]) <= fragment[2] - fragment[0] <= width_limit:
                        box = fragment
                        candidate["box"] = list(fragment)
                        candidate["evidence"] = f"{candidate['evidence'].rstrip('. ')}. {front_reason}"
                        item["blocker_box"] = front_box
                        matched_trailing = travel
            if (candidate.get("identity") == "same_subject" and box and _evidence_text(candidate.get("evidence"))
                    and box[2] - box[0] <= width_limit):
                check = candidate
                located = True
        recent_blocker = last_blocker if last_blocker and pts - last_blocker[0] <= 0.201 else None
        if (len(visible) >= 2 and pts >= time - 0.201 and blocker_reviews < 2
                and not (located and check.get("identity") == "same_subject")):
            projected = _project_track(visible[-2], visible[-1], pts, continued=recent_blocker is not None,
                                       trailing=trailing)
            existing = _target_box(check.get("box")) if located else None
            if projected is not None and (existing is None or not _track_is_covered(projected, existing)):
                last_time, last_box = visible[-1]
                blocker = _review_track_blocker(client, images[last_time], image, last_box, projected,
                                                crop_frame, visibility["target"], language)
                blocker_reviews += 1
                if blocker.get("relation") == "covers":
                    check = {**blocker, "identity": "hidden"}
        box = _target_box(check.get("box"))
        reason = _evidence_text(check.get("evidence"))
        occluder = _evidence_text(check.get("occluder"))
        if check.get("identity") == "same_subject" and box and reason:
            # A glimpse can match the identity while shifting the apparent box
            # to another part of the subject. Only a separately located
            # blocker can justify switching the projection to such a fragment.
            prior_height = visible[-1][1][3] - visible[-1][1][1] if visible else 0
            height = box[3] - box[1]
            shape_matches = True
            if not visible and reference_box is not None:
                # A flat support can resemble the missing object's rim. A
                # new seed must keep enough of the last identified shape to
                # establish a projection, even if the camera scale changes.
                reference_width = reference_box[2] - reference_box[0]
                reference_height = reference_box[3] - reference_box[1]
                width = box[2] - box[0]
                shape_matches = 3 * height * reference_width >= 2 * reference_height * width
            if matched_trailing or (shape_matches and 2 * height >= prior_height):
                visible.append((pts, box))
                trailing = matched_trailing
                item.update(state="visible", box=box, evidence=reason)
            else:
                LOG.debug("Ignored a short subject fragment for projection at %.3f s in scene %d", pts, scene.id)
        elif check.get("identity") == "hidden" and box and reason and occluder and len(visible) >= 2:
            predicted = _project_track(visible[-2], visible[-1], pts, continued=False, trailing=trailing)
            if predicted is None and recent_blocker is not None:
                prior = recent_blocker[1]
                shared = _target_box([max(prior[0], box[0]), max(prior[1], box[1]),
                                      min(prior[2], box[2]), min(prior[3], box[3])])
                extended = _project_track(visible[-2], visible[-1], pts, continued=True, trailing=trailing)
                if shared and extended and _track_is_covered(extended, shared):
                    predicted = extended
            if predicted and _track_is_covered(predicted, box):
                item.update(state="occluded", predicted_box=predicted, blocker_box=box, occluder=occluder, evidence=reason)
                if not checked_occlusion_onset and track and track[-1]["state"] == "tracking_lost":
                    checked_occlusion_onset = True
                    track.extend(_earlier_moving_occlusion(
                        client, scene, visibility["target"], item, visible, trailing,
                        images[visible[-1][0]], track[-1]["time"], sample_frames=sample_frames,
                        crop_frame=crop_frame, language=language,
                    ))
                if pts == time:
                    current.update(state="occluded", evidence=reason, occluder=occluder)
        lost = item["state"] == "tracking_lost"
        if lost and missed:
            visible.clear()
        missed = lost
        last_blocker = (pts, item["blocker_box"]) if item["state"] == "occluded" else None
        track.append(item)
    if len({row["box"] for row in track if "box" in row}) < 2:
        track = [{"time": pts, "state": "tracking_lost"} for pts, _ in samples]
    visibility["short_track"] = track


def _refine_frame_exit(
    client: OllamaClient, scene: Scene, visibility: SubjectVisibility, evidence: dict[int, tuple[float, str]],
    tracking: dict[int, dict[str, Any]], sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder,
    language: str, *, lift: TimedAction | None, crop_frame: FrameCropper | None,
) -> None:
    observed = [*visibility["observations"], *visibility.get("short_track", [])]
    lost = min((row["time"] for row in observed if row["state"] == "tracking_lost"), default=None)
    if lost is None:
        return
    located = sorted((row["time"], row["box"]) for row in visibility.get("short_track", [])
                     if row["state"] == "visible" and "box" in row and row["time"] < lost)
    candidates: list[tuple[float, Box | None, FrameEdge]] = []
    # Near a corner a partial box can change the apparent direction. Retain
    # one earlier pair from the same loss episode as an independent pixel check.
    for (previous_time, previous_box), (anchor, box) in reversed(list(pairwise(located[-3:]))):
        if 0 < anchor - previous_time <= .36 and lost - anchor <= .40:
            edge = outgoing_frame_edge(previous_box, box)
            if edge is not None:
                candidates.append((anchor, box, edge))
    if not candidates:
        if lift is None or crop_frame is None or not 0 < lost - lift["end"] <= 1.8:
            return
        candidates.append((lift["end"], None, "top"))
    next_visible = min((row["time"] for row in observed if row["time"] > lost
                        and row["state"] in ("visible", "reappeared")), default=scene.end)
    last_visible = max((row["time"] for row in observed if row["time"] < lost
                        and row["state"] in ("visible", "reappeared")), default=scene.start)
    for anchor, box, edge in candidates:
        high = min(scene.end - .001, anchor + 1.24)
        if any(anchor < row["time"] <= high and row["state"] == "occluded" for row in observed):
            continue
        high = min(high, next_visible - .001)
        requested = [round(anchor + i * .04 - .00049, 6) for i in range(32) if anchor + i * .04 <= high]
        if not requested:
            continue
        try:
            captured = sorted(dict(sample_frames(scene, requested)).items())
            if not captured or abs(captured[0][0] - anchor) > .002:
                continue
            if box is None:
                assert lift is not None and crop_frame is not None
                frame = lift["from_frame"]
                reference_box = _target_box(tracking.get(frame, {}).get("box"))
                if reference_box is None or frame not in evidence:
                    return
                reference = _local_image(evidence[frame][1], reference_box, crop_frame)
                if reference is None:
                    return
                prompt = load_prompt(language, "vlm_short_track").format(target=visibility["target"])
                seed = _review_images(client, _numbered_views([
                    (evidence[frame][0], reference), (anchor, _jpeg_data_uri(captured[0][1])),
                ]), prompt, _SHORT_TRACK_SCHEMA)
                box = _target_box(seed.get("box")) if seed.get("identity") == "same_subject" else None
                if box is None or not _evidence_text(seed.get("evidence")):
                    return
            frames = [(time, frame) for time, image in captured
                      if time <= high and (frame := decode_rgb(image)) is not None]
            measured = measure_frame_exit(frames, box, edge)
        except (OSError, RuntimeError, cv2.error) as exc:
            LOG.debug("Could not measure a frame exit in scene %d: %s", scene.id, exc)
            continue
        if measured is None or measured["after"] <= last_visible:
            continue
        visibility["frame_exit"] = measured
        LOG.info("Measured a %s frame exit in scene %d at %.3f–%.3f s",
                 edge, scene.id, measured["before"], measured["after"])
        return


def _review_camera_only_motion(
    scene: Scene, visibility: SubjectVisibility, evidence: dict[int, tuple[float, str]],
    boxes: dict[int, dict[str, Any]], sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder,
) -> MotionEvidence | None:
    anchor = visibility["anchor_frame"]
    box = _target_box(boxes.get(anchor, {}).get("box"))
    if box is None or anchor not in evidence:
        return None
    before, anchor_image = evidence[anchor]
    after = min(scene.end - .001, before + 1.5, min((pts for pts, _ in evidence.values() if pts > before),
                                                    default=scene.end))
    if after - before < .30:
        return None
    steps = math.ceil((after - before) / .10)
    requested = [round(before + (after - before) * step / steps, 3) for step in range(1, steps + 1)]
    try:
        images = {before: base64.b64decode(anchor_image.partition(",")[2])}
        images.update((pts, data) for pts, data in sample_frames(scene, requested) if before < pts <= after)
        frames = [(pts, decode_rgb(data)) for pts, data in sorted(images.items())]
        if all(frame is not None for _, frame in frames):
            return measure_camera_only_motion([(pts, frame) for pts, frame in frames if frame is not None], box)
    except (OSError, RuntimeError, cv2.error) as exc:
        LOG.debug("Could not measure camera-only motion in scene %d: %s", scene.id, exc)
    return None


def _recover_subject_motion(
    client: OllamaClient, scene: Scene, visibility: SubjectVisibility,
    evidence: dict[int, tuple[float, str]], boxes: dict[int, dict[str, Any]],
    sample_frames: FrameSampler, crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder, language: str,
) -> TimedAction | None:
    for first, last in pairwise(visibility["observations"]):
        before, after = first["time"], last["time"]
        if first["state"] not in ("visible", "reappeared") or last["state"] != "visible" or not 0.30 <= after - before <= 2.0:
            continue
        box = _target_box(boxes.get(first["frame"], {}).get("box"))
        if box is None:
            continue
        target = visibility["target"]
        action: TimedAction = {
            "text": "", "subject": target, "start": before, "end": after,
            "from_frame": first["frame"], "to_frame": last["frame"],
        }
        if action_visibility_gap(action, visibility):
            continue
        steps = math.ceil((after - before) / 0.10)
        requested = [round(before + (after - before) * step / steps, 3) for step in range(1, steps)]
        start_image, end_image = evidence[first["frame"]][1], evidence[last["frame"]][1]
        try:
            images = {before: start_image, after: end_image}
            images.update(
                (pts, _jpeg_data_uri(data)) for pts, data in sample_frames(scene, requested) if before < pts < after
            )
            frames = [(pts, decode_rgb(base64.b64decode(data.partition(",")[2]))) for pts, data in sorted(images.items())]
            if any(frame is None for _, frame in frames):
                return None
            motion = measure_subject_motion([(pts, frame) for pts, frame in frames if frame is not None], box)
        except (OSError, RuntimeError, cv2.error) as exc:
            LOG.debug("Could not measure subject motion in scene %d: %s", scene.id, exc)
            return None
        if motion is None:
            return None
        views = [
            _local_image(start_image, _context_box(motion["box_before"], (85, 95)), crop_frame),
            _local_image(images[motion["after"]], _context_box(motion["box_after"], (85, 95)), crop_frame),
        ]
        reason = _same_subject_evidence(client, views, target, language)
        if not reason:
            return None
        motion["evidence"] = reason
        if language == "en" and target.casefold().startswith(("a ", "an ", "the ")):
            target = target.partition(" ")[2].lstrip()
        action.update(text=text(language, "vlm.confirmed_motion", target=target),
                      end=motion["after"], motion_evidence=motion)
        LOG.info("Confirmed subject motion in scene %d using %.3f–%.3f s", scene.id, before, motion["after"])
        return action
    return None


def _supported_anchor(client: OllamaClient, image: str, target: str, language: str) -> tuple[Box, str] | None:
    seed = _review_images(client, [{"type": "image_url", "image_url": {"url": image}}],
                          load_prompt(language, "vlm_lift_anchor").format(target=target), {
        "type": "object",
        "properties": {"supported": {"type": "boolean"}, "box": {"type": "array", "items": {"type": "integer"}},
                       "support": {"type": "string"}},
        "required": ["supported", "box", "support"],
    })
    box = _target_box(seed.get("box"))
    support = _evidence_text(seed.get("support"))
    unknown = {"", "none", "unknown", text(language, "vlm.unknown").casefold()}
    return (box, support) if seed.get("supported") is True and box is not None and support.casefold() not in unknown else None


def _recover_lift(
    client: OllamaClient, scene: Scene, candidate: TimedAction, visibility: SubjectVisibility,
    evidence: dict[int, tuple[float, str]], coarse: dict[int, dict[str, Any]], sample_frames: FrameSampler,
    crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder, language: str,
) -> TimedAction | None:
    # The coarse end can show only the grasp. Search past it in this uninterrupted shot.
    anchor = next((row for row in reversed(visibility["observations"])
                   if row["state"] == "visible" and row["frame"] in evidence
                   and candidate["from_frame"] <= row["frame"] <= candidate["to_frame"]), None)
    if anchor is None:
        return None
    anchor_time, source = evidence[anchor["frame"]]
    high = min(scene.end - .001, anchor_time + 1.8)
    if high - anchor_time < .4:
        return None
    target = visibility["target"]
    seed = _supported_anchor(client, source, target, language)
    if seed is None:
        return None
    box, support = seed
    alternate = _target_box(coarse.get(anchor["frame"], {}).get("box"))
    steps = math.ceil((high - anchor_time) / .04)
    requested = [round(anchor_time + (high - anchor_time) * index / steps, 3) for index in range(steps + 1)]
    try:
        captured = {pts: data for pts, data in sample_frames(scene, requested) if anchor_time <= pts <= high}
        frames = [(pts, decode_rgb(data)) for pts, data in sorted(captured.items())]
        if any(frame is None for _, frame in frames):
            return None
        decoded = [(pts, frame) for pts, frame in frames if frame is not None]
        fits = []
        for location in dict.fromkeys((box, alternate)):
            if location is None:
                continue
            left, top, right, bottom = location
            width, height = right - left, bottom - top
            region = (max(0, left - round(.7 * width)), max(0, top - round(1.6 * height)),
                      min(1000, right + round(.7 * width)), min(1000, bottom + round(.16 * height)))
            if measured := measure_lift(decoded, region, location):
                fits.append((measured, region, location))
    except (OSError, RuntimeError, cv2.error) as exc:
        LOG.debug("Could not measure pickup in scene %d: %s", scene.id, exc)
        return None
    if not fits:
        return None
    window, search, location = max(fits, key=lambda fit: fit[0].raised_at)
    left, top, right, bottom = location
    low, first_motion = window.departure
    search_frames = [pts for pts in sorted(captured) if first_motion <= pts <= window.raised_at]
    if not search_frames:
        return None
    stride = max(1, math.ceil(len(search_frames) / 5))
    times = sorted({window.supported_at, low, *search_frames[::stride], window.raised_at})
    area = _context_box((search[0], search[1], search[2], bottom), (35, 145))
    prompt = load_prompt(language, "vlm_lift_review").format(target=target, support=support)
    gap = _lift_gap(client, captured, times, area, crop_frame, prompt)
    if gap is None or gap[1] < first_motion:
        return None
    last_contact, first_clear, reason = gap
    width, height = right - left, bottom - top
    tight = (max(0, left - round(.12 * width)), top,
             min(1000, right + round(.12 * width)), min(1000, bottom + round(.38 * height)))
    prompt = load_prompt(language, "vlm_lift_edge").format(target=target, support=support)
    precise = first_clear - last_contact <= .080001
    if not precise:
        close = sorted({window.supported_at, *(pts for pts in search_frames if first_clear - .361 <= pts <= first_clear)})
        if any(pts not in times for pts in close):
            refined = _lift_gap(client, captured, close, tight, crop_frame, prompt)
            if refined is not None and first_motion <= refined[1] <= first_clear and refined[1] - refined[0] <= .080001:
                last_contact, first_clear, reason = refined
                precise = True
    if precise:
        try:
            native = _native_support_frames(partial(sample_frames, scene), last_contact, first_clear)
        except (OSError, RuntimeError) as exc:
            LOG.debug("Could not decode the pickup boundary in scene %d: %s", scene.id, exc)
            native = {}
        native_times = sorted(native)
        precise = len(native_times) == 2
        if 2 < len(native_times) <= 9:
            reference = window.supported_at
            photos = {**native, reference: captured[reference]}
            base = (tight[0], bottom - round(.50 * height), tight[2], tight[3])
            refined = _lift_gap(client, photos, sorted(photos), base, crop_frame, prompt)
            if refined is not None and refined[:2] in pairwise(native_times):
                last_contact, first_clear, reason = refined
                precise = True
    action: TimedAction = {
        "text": text(language, "vlm.confirmed_lift", target=target),
        "subject": target, "start": last_contact if precise else first_motion, "end": window.raised_at,
        "from_frame": anchor["frame"],
        "to_frame": next((index for index, (pts, _) in sorted(evidence.items()) if pts >= window.raised_at),
                         max(evidence)),
        "lift_evidence": {"support": support, "supported_at": window.supported_at},
    }
    if precise:
        action["refinement"] = {"start": {"before": last_contact, "after": first_clear, "evidence": reason}}
    if action_visibility_gap({**action, "start": window.supported_at}, visibility):
        return None
    LOG.info("Confirmed pickup in scene %d by %.3f s", scene.id, first_clear)
    return action


def _lift_gap(
    client: OllamaClient, captured: dict[float, bytes], times: list[float], area: Box,
    crop_frame: FrameCropper, prompt: str,
) -> tuple[float, float, str] | None:
    views = [(pts, _local_image(_jpeg_data_uri(captured[pts]), area, crop_frame)) for pts in times]
    if not all(image for _, image in views):
        return None
    review = _review_images(client, _numbered_views([(pts, image) for pts, image in views if image]), prompt, {
        "type": "object",
        "properties": {"same_object": {"type": "boolean"}, "supported_before": {"type": "boolean"},
                       "contact_frame": {"type": "integer"}, "clear_frame": {"type": "integer"},
                       "evidence": {"type": "string"}},
        "required": ["same_object", "supported_before", "contact_frame", "clear_frame", "evidence"],
    })
    contact, clear = review.get("contact_frame"), review.get("clear_frame")
    reason = _evidence_text(review.get("evidence"))
    if (review.get("same_object") is not True or review.get("supported_before") is not True or not reason
            or type(contact) is not int or type(clear) is not int or not 1 <= contact < clear <= len(times)):
        return None
    return times[contact - 1], times[clear - 1], reason


def _native_support_frames(
    sample_frames: Callable[[list[float]], list[tuple[float, bytes]]], low: float, high: float,
) -> dict[float, bytes]:
    if not 0 < high - low <= .400001:
        return {}
    # A motion review can skip source pictures at higher frame rates. Requests
    # cover the persisted clock without rounding past a matching native PTS.
    requests = [(tick - .49) / 1000 for tick in range(round(low * 1000), round(high * 1000) + 1)]
    decoded = {pts: picture for pts, picture in sample_frames(requests) if low <= pts <= high}
    return decoded if low in decoded and high in decoded else {}


def _review_placement_contact(
    client: OllamaClient, captured: dict[float, bytes], area: Box, crop_frame: FrameCropper, language: str, *,
    target: str, support: str, start: float, settled: float, rest: float,
    sample_frames: Callable[[list[float]], list[tuple[float, bytes]]],
) -> ActionBoundary | None:
    # A visible gap can precede the frame where the motion track begins.
    candidates = sorted(pts for pts in captured if start - .36 <= pts <= settled and pts < rest)
    if len(candidates) < 6 or rest not in captured:
        return None
    witness = _local_image(_jpeg_data_uri(captured[rest]), area, crop_frame)
    if witness is None:
        return None
    reference = [{"type": "text", "text": "REST REFERENCE"}, {"type": "image_url", "image_url": {"url": witness}}]
    prompt = load_prompt(language, "vlm_placement_contact").format(target=target, support=support)

    def classify(times: list[float], pictures: dict[float, bytes]) -> tuple[list[str], str] | None:
        views = [(pts, _local_image(_jpeg_data_uri(pictures[pts]), area, crop_frame)) for pts in times]
        if not all(image for _, image in views):
            return None
        images = [*reference, *_numbered_views([(pts, image) for pts, image in views if image])]
        review = _review_images(client, images, prompt, {
            "type": "object",
            "properties": {
                "same_object_and_support": {"type": "boolean"},
                "states": {"type": "array", "items": {"enum": ["gap", "contact", "unclear"]},
                           "minItems": len(times), "maxItems": len(times)},
                "evidence": {"type": "string"},
            },
            "required": ["same_object_and_support", "states", "evidence"],
        })
        states = review.get("states")
        reason = _evidence_text(review.get("evidence"))
        if (review.get("same_object_and_support") is not True or not reason
                or not isinstance(states, list) or len(states) != len(times)
                or any(state not in ("gap", "contact", "unclear") for state in states)):
            return None
        return states, reason

    def transition(states: list[str]) -> tuple[int, int] | None:
        if "gap" not in states or "contact" not in states:
            return None
        gap = len(states) - states[::-1].index("gap") - 1
        contact = states.index("contact")
        return (gap, contact) if gap < contact else None

    def sparse_times(times: list[float]) -> list[float]:
        stride = math.ceil((len(times) - 1) / 6)
        return sorted({*times[::stride], times[-1]})

    def scan(low: float, high: float) -> tuple[list[float], list[str], str] | None:
        if not (decoded := _native_support_frames(sample_frames, low, high)):
            return None
        dense = sorted(decoded)
        if len(dense) > 10:
            sparse = sparse_times(dense)
            interim = classify(sparse, decoded)
            if interim is None:
                return None
            if set(interim[0]) == {"gap"}:
                # The endpoints were reviewed. This can move the search later,
                # but sparse observations cannot certify a contact pair.
                return sparse, *interim
            narrowed = transition(interim[0])
            if narrowed is None:
                return None
            dense = [pts for pts in dense if sparse[narrowed[0]] <= pts <= sparse[narrowed[1]]]
        if not 2 <= len(dense) <= 10 or (review := classify(dense, decoded)) is None:
            return None
        return dense, *review

    sparse = sparse_times(candidates)
    coarse = classify(sparse, captured)
    bracket = transition(coarse[0]) if coarse is not None else None
    if bracket is None:
        return None
    low, high = bracket
    detailed = scan(sparse[low], sparse[high])
    # All-gap evidence in the full bracket disproves its upper bound. Check
    # the next nearby interval once, without extrapolating into the rest pose.
    if (detailed is not None and detailed[0][0] == sparse[low] and detailed[0][-1] == sparse[high]
            and set(detailed[1]) == {"gap"} and high + 1 < len(sparse)):
        detailed = scan(sparse[high], sparse[high + 1])
    if detailed is None or (refined := transition(detailed[1])) is None:
        return None
    dense, _, reason = detailed
    before, after = refined
    if after != before + 1 or dense[after] < start or dense[after] - dense[before] > .080001:
        return None
    return {"before": dense[before], "after": dense[after], "evidence": reason}


def _recover_placement(
    client: OllamaClient, scene: Scene, visibility: SubjectVisibility, candidates: list[TimedAction],
    boxes: dict[int, dict[str, Any]], sample_frames: FrameSampler, crop_frame: FrameCropper,
    decode_rgb: RgbFrameDecoder, language: str, *, ordinary: bool = False,
    terminal_images: dict[int, str] | None = None, boundary_edge: float | None = None,
) -> TimedAction | None:
    latest = max(candidates, key=lambda action: action["start"])
    target = visibility["target"]
    observed = [*visibility["observations"], *visibility.get("short_track", [])]
    for first, last in pairwise(visibility["observations"]):
        before, after = first["time"], last["time"]
        following = before == latest["end"]
        states = {"visible", "tracking_lost"} if following else {"visible"}
        if first["state"] not in states or last["state"] not in states:
            continue
        if not following and not latest["start"] <= before < after <= latest["end"]:
            continue
        if not 0.40 <= after - before <= (3.25 if ordinary else 1.80):
            continue
        first_box = _target_box(boxes.get(first["frame"], {}).get("box"))
        resting_box = _target_box(boxes.get(last["frame"], {}).get("box"))
        if first_box is None:
            continue
        low = scene.start if boundary_edge is not None else max(scene.start, before - 0.25)
        high = min(scene.end - .001, after + 2.2, low + 4.5) if ordinary else after
        action: TimedAction = {
            "text": "", "subject": target, "start": low, "end": after,
            "from_frame": first["frame"], "to_frame": last["frame"],
        }
        if not following and action_visibility_gap(action, visibility):
            continue
        local = [row for row in observed if low <= row["time"] <= high]
        if any(row["state"] == "occluded" or (row["state"] == "reappeared" and row["time"] > low) for row in local):
            continue
        if ordinary and any(row["state"] == "tracking_lost" for row in local):
            continue
        if (resting_box is None and ordinary and terminal_images
                and (image := terminal_images.get(last["frame"]))
                and (seed := _supported_anchor(client, image, target, language))):
            resting_box, _ = seed
        if resting_box is None:
            continue
        sweep = (
            min(first_box[0], resting_box[0]), min(first_box[1], resting_box[1]),
            max(first_box[2], resting_box[2]), max(first_box[3], resting_box[3]),
        )
        left, top, right, bottom = sweep
        x_margin, y_margin = round((right - left) / 5), round((bottom - top) / 5)
        # Leave nearby background available for registration and exclude unrelated objects.
        search = (max(0, left - x_margin), max(0, top - y_margin),
                  min(1000, right + x_margin), min(1000, bottom + y_margin))
        if boundary_edge is not None:
            x0, y0, x1, y1 = resting_box
            width, height = x1 - x0, y1 - y0
            # Center the registration region on the resting object. The full
            # coarse sweep can include unrelated movement beside the object.
            search = (max(0, x0 - round(.20 * width)), max(0, top - round(.15 * height)),
                      min(1000, x1 + round(.20 * width)), min(1000, y1 + round(.20 * height)))
        steps = math.ceil((high - low) / 0.04)
        uncertain = {row["time"] for row in local if row["state"] == "tracking_lost"}
        requested = {round(low + (high - low) * index / steps, 3) for index in range(steps + 1)} | uncertain
        if boundary_edge is not None:
            requested = {time - .00049 for time in requested}
        try:
            captured = dict(sample_frames(scene, sorted(requested)))
            frames = [(pts, decode_rgb(data)) for pts, data in sorted(captured.items()) if low <= pts <= high]
            if any(frame is None for _, frame in frames):
                continue
            window = measure_placement([(pts, frame) for pts, frame in frames if frame is not None], search, resting_box)
        except (OSError, RuntimeError, cv2.error) as exc:
            LOG.debug("Could not measure placement in scene %d: %s", scene.id, exc)
            continue
        if window is None:
            continue
        if boundary_edge is not None and not window.start[0] < boundary_edge <= window.rest_confirmed_at:
            continue
        rechecked = {pts for pts in uncertain if window.start[0] <= pts <= window.rest_confirmed_at}
        if len(rechecked) > 3 or not rechecked <= captured.keys():
            continue
        milestones = window.start[0], window.end[0], window.end[1], window.rest_confirmed_at
        times = sorted(set(milestones) | rechecked)
        area = _context_box(sweep, (105, 115))
        views = [(pts, _local_image(_jpeg_data_uri(captured[pts]), area, crop_frame)) for pts in times]
        if not all(image for _, image in views):
            continue
        early, lowering, resting, later = (times.index(pts) + 1 for pts in milestones)
        prompt = load_prompt(language, "vlm_placement").format(
            target=target, early=early, lowering=lowering, resting=resting, later=later,
        )
        review = _review_images(
            client, _numbered_views([(pts, image) for pts, image in views if image]), prompt,
            {
                "type": "object",
                "properties": {
                    "same_object": {"type": "boolean"}, "lowering_visible": {"type": "boolean"},
                    "supported_at_rest": {"type": "boolean"}, "support": {"type": "string"},
                    "start_evidence": {"type": "string"}, "end_evidence": {"type": "string"},
                },
                "required": ["same_object", "lowering_visible", "supported_at_rest", "support",
                             "start_evidence", "end_evidence"],
            },
        )
        if not all(review.get(key) is True for key in ("same_object", "lowering_visible", "supported_at_rest")):
            continue
        support, start_reason, end_reason = (_evidence_text(review.get(key)) for key in
                                              ("support", "start_evidence", "end_evidence"))
        if support.casefold() in {"", "unknown", "resting", "none", text(language, "vlm.unknown").casefold()}:
            continue
        if not start_reason or not end_reason:
            continue
        for row in local:
            if row["state"] == "tracking_lost" and row["time"] in rechecked:
                row.update(state="visible", evidence=start_reason if row["time"] < window.end[1] else end_reason)
        action.update(
            text=text(language, "vlm.confirmed_placement", target=target),
            start=window.start[1], end=window.end[1],
            refinement={
                "start": {"before": window.start[0], "after": window.start[1], "evidence": start_reason},
                "end": {"before": window.end[0], "after": window.end[1], "evidence": end_reason},
            },
            placement_evidence={"support": support, "rest_confirmed_at": window.rest_confirmed_at},
        )
        if ordinary:
            action["start"] = window.start[0]
            del action["refinement"]["start"]
        try:
            contact = _review_placement_contact(
                client, captured, area, crop_frame, language, target=target, support=support,
                start=action["start"], settled=action["end"], rest=window.rest_confirmed_at,
                sample_frames=partial(sample_frames, scene),
            )
        except (OSError, RuntimeError, cv2.error) as exc:
            LOG.debug("Could not review placement contact in scene %d: %s", scene.id, exc)
            contact = None
        if contact is not None and action_visibility_gap(
            {**action, "start": contact["before"], "end": contact["after"]}, visibility,
        ) is None:
            action["placement_evidence"]["contact"] = contact
        LOG.info("Confirmed supported placement in scene %d at %.3f–%.3f s", scene.id, action["start"], action["end"])
        return action
    return None


def _recover_supported_release(
    client: OllamaClient, scene: Scene, candidate: TimedAction, visibility: SubjectVisibility,
    evidence: dict[int, tuple[float, str]], coarse: dict[int, dict[str, Any]],
    sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder, language: str, crop_frame: FrameCropper | None,
) -> TimedAction | None:
    first, last = candidate["from_frame"], candidate["to_frame"]
    target = visibility["target"]
    if (first == last or first not in evidence or last not in evidence
            or action_visibility_gap({**candidate, "subject": target}, visibility)):
        return None
    visible = {row["frame"] for row in visibility["observations"] if row["state"] == "visible"}
    if not {first, last} <= visible:
        return None
    start, reference = evidence[first]
    clear, later = evidence[last]
    if not .44 <= clear - start <= 3.25:
        return None
    required = ("same_object", "supported_before_and_after", "touching_first", "separated_last")
    coordinates = {"type": "array", "items": {"type": "integer"}, "maxItems": 4}
    prompt = load_prompt(language, "vlm_supported_release").format(target=target)
    result = _review_images(client, _numbered_views([(start, reference), (clear, later)]), prompt, {
        "type": "object", "properties": {**{key: {"type": "boolean"} for key in required},
                                         "object_box": coordinates, "grip_box": coordinates,
                                         "support": {"type": "string"}, "evidence": {"type": "string"}},
        "required": [*required, "object_box", "grip_box", "support", "evidence"],
    })
    if not all(result.get(key) is True for key in required[:3]):
        return None
    review_box, grip_box = _target_box(result.get("object_box")), _target_box(result.get("grip_box"))
    support, reason = _evidence_text(result.get("support")), _evidence_text(result.get("evidence"))
    if review_box is None or grip_box is None or not reason or support.casefold() in {
        "", "unknown", "none", text(language, "vlm.unknown").casefold(),
    }:
        return None
    if result.get("separated_last") is not True:
        last_box = _target_box(coarse.get(last, {}).get("box")) or review_box
        detail = _local_image(later, _context_box(last_box, (100, 85)), crop_frame) if crop_frame else None
        if detail is None:
            return None
        prompt = load_prompt(language, "vlm_supported_release_clear").format(target=target)
        clearance = _review_images(client, _numbered_views([(clear, detail)]), prompt, {
            "type": "object", "properties": {"clear": {"type": "boolean"}, "evidence": {"type": "string"}},
            "required": ["clear", "evidence"],
        })
        reason = _evidence_text(clearance.get("evidence"))
        if clearance.get("clear") is not True or not reason:
            return None
    requested = [round(start + step * .04 - .00049, 6) for step in range(36) if start + step * .04 <= clear]
    try:
        captured = sorted(dict(sample_frames(scene, requested)).items())
        if not captured or abs(captured[0][0] - start) > .002:
            return None
        frames = [(pts, rgb) for pts, image in captured if pts <= clear and (rgb := decode_rgb(image)) is not None]
        if not frames or frames[0][0] != captured[0][0]:
            return None
        coarse_box = _target_box(coarse.get(first, {}).get("box"))
        confirmed = []
        for offset, (tracked_from, _) in enumerate(frames[:3]):
            # A heavily occluded grip can lose useful point seeds in the
            # first picture. A nearby start still needs a fresh stable prefix.
            if tracked_from - start > .085:
                break
            confirmed = [(interval, box) for box in dict.fromkeys((review_box, coarse_box)) if box is not None
                         and (interval := measure_supported_release(frames[offset:], box, grip_box)) is not None]
            if confirmed:
                break
    except (OSError, RuntimeError, cv2.error) as exc:
        LOG.debug("Could not measure supported release in scene %d: %s", scene.id, exc)
        return None
    if not confirmed:
        return None
    (before, after), object_box = min(confirmed)
    if any(abs(before - interval[0]) > .085 for interval, _ in confirmed):
        return None
    LOG.info("Measured visible grip withdrawal in scene %d at %.3f–%.3f s with the hand clear by %.3f s",
             scene.id, before, after, clear)
    return {
        "text": text(language, "vlm.confirmed_supported_release", target=target), "subject": target,
        "start": before, "end": clear, "from_frame": first, "to_frame": last,
        "supported_release_evidence": {"support": support, "held_at": start, "clear_at": clear,
                                      "tracked_from": tracked_from,
                                      "clearance_evidence": reason,
                                      "visible_opening": {"before": before, "after": after, "evidence":
                                                          "Tracked grip points move away from the supported object."},
                                      "object_box": object_box, "grip_box": grip_box},
    }


def _box_at(positions: list[tuple[float, Box]], timestamp: float) -> Box | None:
    if not positions:
        return None
    if timestamp <= positions[0][0]:
        return positions[0][1] if positions[0][0] - timestamp <= 0.25 else None
    if timestamp >= positions[-1][0]:
        return positions[-1][1] if timestamp - positions[-1][0] <= 0.25 else None
    for (start, left), (end, right) in pairwise(positions):
        if start <= timestamp < end:
            weight = (timestamp - start) / (end - start)
            return _target_box([round(a + (b - a) * weight) for a, b in zip(left, right, strict=True)])
    return None


def _action_samples(
    scene: Scene, requested: list[float], sample_frames: FrameSampler,
    positions: list[tuple[float, Box]], crop_frame: FrameCropper | None, focus: Box | None,
    *, close_crop: bool = False, context_padding: tuple[int, int] | None = (105, 115),
) -> list[tuple[float, str]]:
    try:
        captured = dict(sample_frames(scene, requested))
    except (OSError, RuntimeError) as exc:
        LOG.warning("Action boundary samples could not be decoded for scene %d: %s", scene.id, exc)
        return []
    samples = []
    for timestamp, data in sorted(captured.items()):
        if not scene.start <= timestamp < scene.end:
            continue
        image = _jpeg_data_uri(data)
        box = _box_at(positions, timestamp) if len(positions) > 1 else focus
        if box is not None and crop_frame is not None:
            crop = box
            if close_crop:
                left, top, right, bottom = box
                x_pad, y_pad = (right - left) // 4, (bottom - top) // 5
                crop = (max(0, left - x_pad), max(0, top - y_pad),
                        min(1000, right + x_pad), min(1000, bottom + y_pad))
            elif context_padding is not None:
                crop = _context_box(box, context_padding)
            image = _local_image(image, crop, crop_frame) or image
        samples.append((timestamp, image))
    return samples


def _phase_review_box(actor_boxes: list[Box], companions: list[Box]) -> Box:
    """Frame the same area throughout a short action, with space above and below the actor."""
    x1, y1, x2, y2 = zip(*actor_boxes, strict=True)
    left, top, right, bottom = min(x1), min(y1), max(x2), max(y2)
    width, height = right - left, bottom - top
    sides = max(150, width // 2)
    focus = (max(0, left - sides), max(0, top - max(180, 3 * height // 4)),
             min(1000, right + sides), min(1000, bottom + max(100, height // 4)))
    nearby = [box for box in companions if box[2] - box[0] <= width and box[3] - box[1] <= height
              and box[0] < focus[2] and focus[0] < box[2] and box[1] < focus[3] and focus[1] < box[3]]
    x1, y1, x2, y2 = zip(focus, *nearby, strict=True)
    return min(x1), min(y1), max(x2), max(y2)


def _numbered_views(samples: list[tuple[float, str]]) -> list[dict[str, Any]]:
    content = []
    for index, (_, image) in enumerate(samples, start=1):
        content.extend((
            {"type": "text", "text": f"Frame {index}"},
            {"type": "image_url", "image_url": {"url": image}},
        ))
    return content


_ACTION_WITNESS_PHASES = ("before", "active", "after")
_ACTION_RELATION_FIELDS = ("moving_part", "reference_part", "initial_state", "active_state", "result_state")
_PHASE_BATCH_SIZE = 11
_PHASE_PROPOSALS_PER_BATCH = 2
_PHASE_FRAME_KEYS = ("H", "K", "M", "R", "V", "X", "Z")
_PHASE_STATE_SCHEMA = {
    "type": "object", "required": ["state", "evidence"],
    "properties": {
        "state": {"enum": ["initial", "active", "result", "initial_and_result", "unknown"]},
        "evidence": {"type": "string"},
    },
}
_PHASE_CONTACT_SCHEMA = {
    "type": "object", "required": ["contact", "contact_evidence"],
    "properties": {
        "contact": {"enum": ["touching", "separated", "unknown"]},
        "contact_evidence": {"type": "string"},
    },
}
_PHASE_REVIEW_SCHEMA = {
    "type": "object", "required": ["supported", "evidence"],
    "properties": {"supported": {"type": "boolean"}, "evidence": {"type": "string"}},
}
_PHASE_CLAIM_SCHEMA = {
    "type": "object", "required": ["active_claim", "result_claim"],
    "properties": {"active_claim": {"type": "string"}, "result_claim": {"type": "string"}},
}
_PHASE_PROPOSAL_SCHEMA = {
    "type": "object", "required": ["changes"], "properties": {"changes": {
        "type": "array", "maxItems": _PHASE_PROPOSALS_PER_BATCH, "items": {
            "type": "object", "required": [*_ACTION_RELATION_FIELDS, *_ACTION_WITNESS_PHASES],
            "properties": {**{phase: {"type": "integer"} for phase in _ACTION_WITNESS_PHASES},
                           **{field: {"type": "string"} for field in _ACTION_RELATION_FIELDS}},
        },
    }},
}


def _action_phase_sheet(samples: list[tuple[float, str]]) -> str | None:
    tiles = []
    for index, (_, image) in enumerate(samples, start=1):
        decoded = cv2.imdecode(np.frombuffer(base64.b64decode(image.partition(",")[2]), dtype=np.uint8),
                              cv2.IMREAD_COLOR)
        if decoded is None:
            return None
        height, width = decoded.shape[:2]
        scale = min(288 / width, 180 / height)
        display_width, display_height = max(1, round(width * scale)), max(1, round(height * scale))
        x, y = (288 - display_width) // 2, (180 - display_height) // 2
        tile = np.zeros((180, 288, 3), dtype=np.uint8)
        tile[y:y + display_height, x:x + display_width] = cv2.resize(
            decoded, (display_width, display_height), interpolation=cv2.INTER_AREA,
        )
        cv2.putText(tile, str(index), (9, 25), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 2)
        tiles.append(tile)
    tiles.extend(np.zeros_like(tiles[0]) for _ in range(-len(tiles) % 3))
    sheet = cv2.vconcat([cv2.hconcat(tiles[offset:offset + 3]) for offset in range(0, len(tiles), 3)])
    valid, data = cv2.imencode(".jpg", sheet)
    return _jpeg_data_uri(data.tobytes()) if valid else None


def _phase_contact_spans(contacts: list[str]) -> list[tuple[int, int, int]]:
    spans = []
    returned_runs: set[int] = set()
    for state, run in groupby(range(len(contacts)), key=contacts.__getitem__):
        active = tuple(run)
        prior, following = active[0] - 1, active[-1] + 1
        if state == "unknown" or prior < 0 or contacts[prior] in (state, "unknown"):
            continue
        if following < len(contacts) and contacts[following] == contacts[prior]:
            settled = following + 1 if following + 1 < len(contacts) and contacts[following + 1] == contacts[prior] else following
            spans.append((prior, active[len(active) // 2], settled))
            returned_runs.add(active[-1])
        elif len(active) >= 2 and prior not in returned_runs:
            spans.append((prior, active[0], active[1]))
    return spans


def _phase_state_spans(states: list[str], result_label: str) -> list[tuple[int, int, int]]:
    spans = []
    persistent = result_label == "active"
    starting_labels = ("initial",) if persistent else ("initial", "initial_and_result")
    for state, run in groupby(range(len(states)), key=states.__getitem__):
        active = tuple(run)
        prior, following = active[0] - 1, active[-1] + 1
        if state != "active" or prior < 0 or states[prior] not in starting_labels:
            continue
        if persistent:
            if len(active) >= 2:
                spans.append((prior, active[0], active[1]))
        elif following < len(states) and states[following] in (result_label, "initial_and_result"):
            spans.append((prior, active[len(active) // 2], following))
    return spans


def _phase_named_views(pictures: dict[str, tuple[float, str]]) -> list[dict[str, Any]]:
    return [part for key, (_, image) in pictures.items() for part in (
        {"type": "text", "text": f"Image {key}"}, {"type": "image_url", "image_url": {"url": image}},
    )]


def _phase_contact_observations(
    client: OllamaClient, pictures: dict[str, tuple[float, str]], prompt: str,
) -> tuple[list[str], list[str]]:
    """Reuse concrete contact labels for identical source pictures and participant instructions."""
    instruction = sha1_text(prompt)
    keys = {label: (instruction, timestamp, sha1_text(image)) for label, (timestamp, image) in pictures.items()}
    cache = client._phase_contact_cache
    pending = {label: shot for label, shot in pictures.items() if keys[label] not in cache}
    if reused := len(pictures) - len(pending):
        LOG.info("Reusing %d contact observations for the same source pictures", reused)
    if pending:
        review = _review_images(client, _phase_named_views(pending), prompt, {
            "type": "object", "required": list(pending), "properties": dict.fromkeys(pending, _PHASE_CONTACT_SCHEMA),
        }, max_tokens=600, review_stage="Action phase contact review")
        for label in pending:
            value = review.get(label)
            if isinstance(value, dict):
                contact = value.get("contact")
                proof = _evidence_text(value.get("contact_evidence"))
                if proof and contact in ("touching", "separated"):
                    cache[keys[label]] = (contact, proof)
    observations = [cache.get(key, ("unknown", "")) for key in keys.values()]
    return [contact for contact, _ in observations], [proof for _, proof in observations]


@dataclass(frozen=True)
class _ConfirmedVisualPhase:
    witnesses: list[tuple[float, str]]
    observations: tuple[str, str, str]
    identity: str
    relation: dict[str, str]
    direct_contact: bool
    contacts: tuple[str, str, str] | None = None


def _confirm_visual_action_phase(
    client: OllamaClient, row: dict[str, Any], samples: list[tuple[float, str]], target: str, language: str,
    *, occupied: tuple[tuple[float, float], ...] = (),
) -> _ConfirmedVisualPhase | None:
    """Confirm a structured 3-frame visual event and subject identity without requiring narration prose."""
    indexes = [row.get(phase) for phase in _ACTION_WITNESS_PHASES]
    if not all(type(index) is int for index in indexes) or not 1 <= indexes[0] < indexes[1] < indexes[2] <= len(samples):
        return None
    relation = {field: _evidence_text(row.get(field)) for field in _ACTION_RELATION_FIELDS}
    parts = {relation[field].casefold() for field in ("moving_part", "reference_part")}
    initial_state, active_state, result_state = (
        relation[f"{phase}_state"].casefold() for phase in ("initial", "active", "result")
    )
    if (any(not value or len(value) > 180 for value in relation.values()) or len(parts) != 2
            or initial_state == active_state):
        return None
    result_label = "active" if active_state == result_state else "initial" if initial_state == result_state else "result"

    # The proposal locates a neighborhood. The independently labeled frames
    # establish the sequence, including when the original indexes are wrong.
    radius = len(_PHASE_FRAME_KEYS)
    center = indexes[1] - 1
    first = max(0, min(len(samples) - radius, center - radius // 2))
    local = samples[first:first + radius]

    def uncovered(spans: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
        return [span for span in spans if not any(
            local[span[0]][0] < end and start < local[span[2]][0] for start, end in occupied
        )]

    keys = _PHASE_FRAME_KEYS[:len(local)]
    pictures = dict(zip(keys, local, strict=True))
    prompt = load_prompt(language, "vlm_action_phase_contact").format(target=target, **relation)
    contacts, evidence = _phase_contact_observations(client, pictures, prompt)

    contact_spans = _phase_contact_spans(contacts)
    spans = uncovered(contact_spans)
    direct_contact = bool(spans)
    if not direct_contact:
        prompt = load_prompt(language, "vlm_action_phase_state").format(target=target,
                                                                        result_label=result_label, **relation)
        review = _review_images(client, _phase_named_views(pictures), prompt, {
            "type": "object", "required": list(keys), "properties": dict.fromkeys(keys, _PHASE_STATE_SCHEMA),
        }, max_tokens=700, review_stage="Action phase state review")
        states = []
        evidence = []
        for key in keys:
            value = review.get(key)
            if not isinstance(value, dict):
                value = {}
            proof = _evidence_text(value.get("evidence"))
            evidence.append(proof)
            states.append(value.get("state") if proof else "unknown")
        state_spans = _phase_state_spans(states, result_label)
        spans = uncovered(state_spans)
        if not spans:
            LOG.info("Withheld short action near %.3f s: %s", samples[center][0],
                     "witness spans overlap a confirmed action" if contact_spans or state_spans
                     else "no visible state sequence")
            return None
    before, active, after = min(spans, key=lambda span: abs(first + span[1] - center))
    witnesses = [local[before], local[active], local[after]]
    identity = _same_subject_evidence(client, [image for _, image in witnesses], target, language,
                                      review_stage="Action phase identity review")
    if not identity:
        LOG.info("Withheld short action at %.3f s: identity review did not confirm continuity", local[active][0])
        return None
    LOG.info("Confirmed visual action phase at %.3f, %.3f and %.3f s via %s",
             local[before][0], local[active][0], local[after][0], "contact" if direct_contact else "state")
    return _ConfirmedVisualPhase(
        witnesses=witnesses,
        observations=(evidence[before], evidence[active], evidence[after]),
        identity=identity,
        relation=relation,
        direct_contact=direct_contact,
        contacts=(contacts[before], contacts[active], contacts[after]) if direct_contact else None,
    )


def _draft_action_phase_wording(
    client: OllamaClient, visual: _ConfirmedVisualPhase, target: str, language: str,
) -> tuple[str, tuple[str, str, str]] | None:
    """Draft and independently verify concise narration wording for an already confirmed visual event."""
    witnesses = visual.witnesses
    observations = visual.observations
    relation = visual.relation
    base_prompt = load_prompt(language, "vlm_action_phase_claim").format(target=target)
    if visual.direct_contact:
        base_prompt += text(language, "vlm.phase_contact_witnesses", before=observations[0],
                            active=observations[1], after=observations[2])
    review_prompt = load_prompt(language, "vlm_action_phase_verify")
    contact_claims: dict[int, str] = {}
    if visual.direct_contact and visual.contacts is not None:
        contact_claims = {
            index: text(language, f"vlm.phase_{visual.contacts[index]}", moving_part=relation["moving_part"],
                        reference_part=relation["reference_part"])
            for index in (0, 1, 2)
        }
    rejection_reason: str | None = None
    for attempt in range(2):
        prompt = base_prompt
        stage_name = "Action phase wording"
        if attempt > 0 and rejection_reason is not None:
            prompt += text(
                language, "vlm.phase_wording_retry",
                reason=rejection_reason,
                moving_part=relation["moving_part"],
                reference_part=relation["reference_part"],
                before=observations[0], active=observations[1], after=observations[2],
            )
            stage_name = "Action phase wording retry"
        description = _review_images(client, _numbered_views(witnesses), prompt, _PHASE_CLAIM_SCHEMA, max_tokens=100,
                                     review_stage=stage_name)
        active_claim, result_claim = (
            _evidence_text(description.get(key)).rstrip(" .!?\u3002\uff01\uff1f")
            for key in ("active_claim", "result_claim")
        )
        if not active_claim or not result_claim:
            rejection_reason = "missing action or result wording"
            LOG.info("Withheld short action wording at %.3f s: %s", witnesses[1][0], rejection_reason)
            continue
        phrase = text(language, "vlm.phase_narration", active=active_claim, result=result_claim)
        if (len(phrase) > (24 if language == "zh" else 80) or asserts_cut(phrase)
                or any(check(phrase) for check, _ in SUPPORT_EVIDENCE)):
            if any(check(phrase) for check, _ in SUPPORT_EVIDENCE):
                rejection_reason = "disallowed grip wording"
            else:
                rejection_reason = "wording exceeded its length or evidence scope"
            LOG.info("Withheld short action wording at %.3f s: %s", witnesses[1][0], rejection_reason)
            continue
        verified = []
        checks = [(1, active_claim), (2, result_claim)]
        if visual.direct_contact and contact_claims:
            checks.insert(0, (0, contact_claims[0]))
        failed_reason: str | None = None
        for index, claim in checks:
            timestamp, image = witnesses[index]
            request = [{"type": "image_url", "image_url": {"url": image}}]
            instruction = review_prompt.format(target=target, claim=claim, observed=observations[index],
                                               moving_part=relation["moving_part"],
                                               reference_part=relation["reference_part"])
            if (visual.direct_contact and visual.contacts is not None
                    and index != 0 and (index != 1 or visual.contacts[index] == "separated")):
                instruction += text(language, "vlm.phase_required_contact", observation=contact_claims[index])
            phase = "initial" if index == 0 else "active" if index == 1 else "result"
            review = _review_images(client, request, instruction, _PHASE_REVIEW_SCHEMA, max_tokens=160,
                                    review_stage=f"Action phase {phase} witness")
            reason = _evidence_text(review.get("evidence"))
            if review.get("supported") is not True or not reason:
                failed_reason = f"{phase} witness at {timestamp:.3f} s did not verify the claim"
                LOG.info("Withheld short action wording at %.3f s: %s", witnesses[1][0], failed_reason)
                break
            verified.append(reason)
        if failed_reason is None:
            return phrase, (verified[0] if visual.direct_contact else observations[0], verified[-2], verified[-1])
        rejection_reason = failed_reason
    return None


def _confirm_action_phases(
    client: OllamaClient, row: dict[str, Any], samples: list[tuple[float, str]], target: str, language: str,
    *, occupied: tuple[tuple[float, float], ...] = (),
) -> tuple[str, list[tuple[float, str]], tuple[str, str, str], str] | None:
    visual = _confirm_visual_action_phase(client, row, samples, target, language, occupied=occupied)
    if visual is None:
        return None
    wording = _draft_action_phase_wording(client, visual, target, language)
    if wording is None:
        return "", visual.witnesses, visual.observations, visual.identity
    phrase, verified = wording
    return phrase, visual.witnesses, verified, visual.identity


def _deep_action_phases_enabled() -> bool:
    return os.environ.get("REACHREEL_DEEP_ACTION_PHASES", "").strip().lower() in {"1", "true", "yes", "on"}


def _recover_action_phases(
    client: OllamaClient, scene: Scene, entities: list[SceneEntity], events: list[EntityEventCandidate],
    visibility: SubjectVisibility | None, sample_frames: FrameSampler, crop_frame: FrameCropper | None, language: str,
    *, evidence: dict[int, tuple[float, str]] | None = None,
) -> list[TimedAction]:
    if visibility is not None:
        actor = _tracked_actor(entities, visibility)
        if actor is None:
            return []
        switches = [event for event in events if _is_event_actor(event, actor)]
        reviews = _iter_actor_phase_reviews(client, scene, entities, actor, switches, visibility,
                                            sample_frames, crop_frame, language)
        return sorted((action for action in reviews if action is not None),
                      key=lambda action: (action["start"], action["end"]))

    frames = {time: number for number, (time, _) in (evidence or {}).items()}
    candidates = []
    for actor in entities:
        if actor["kind"] != "person":
            continue
        switches = [event for event in events if any(
            part["entity_id"] == actor["id"] and part["role"] in ("actor", "affected")
            for part in event["participants"]
        )]
        anchors = [(row["time"], frames[row["time"]]) for row in actor["observations"] if row["time"] in frames]
        if switches and len(anchors) >= 2:
            # These sparse boxes select review windows only. The final phase
            # review must verify identity and the observations on source pictures.
            track: SubjectVisibility = {
                "target": actor["label"], "anchor_frame": anchors[0][1],
                "observations": [{"frame": number, "time": time, "state": "visible"} for time, number in anchors],
            }
            candidates.append((actor, switches, track))
            if len(candidates) == 2:
                break
    reviews = [_iter_actor_phase_reviews(client, scene, entities, actor, switches, track,
                                          sample_frames, crop_frame, language)
               for actor, switches, track in candidates]
    actions = (action for round_reviews in zip_longest(*reviews) for action in round_reviews if action is not None)
    return sorted(actions, key=lambda action: (action["start"], action["end"]))


def _iter_actor_phase_reviews(
    client: OllamaClient, scene: Scene, entities: list[SceneEntity], actor: SceneEntity,
    switches: list[EntityEventCandidate], visibility: SubjectVisibility, sample_frames: FrameSampler,
    crop_frame: FrameCropper | None, language: str,
) -> Iterator[TimedAction | None]:
    """Yield after each attempt so a long candidate list cannot delay other participants."""
    positions = sorted((row["time"], row["box"]) for row in actor["observations"])
    anchored = {time for time, _ in positions}
    track = sorted(visibility["observations"], key=lambda row: row["time"])
    windows = [(left, right) for left, right in pairwise(track)
               if left["state"] in ("visible", "reappeared") and right["state"] == "visible"
               and left["time"] in anchored and right["time"] in anchored
               and .6 <= right["time"] - left["time"] <= 4
               and any(event["start"] <= left["time"] < right["time"] <= event["end"] for event in switches)]
    target = visibility["target"]
    if windows:
        LOG.info("Reviewing short action phases in scene %d for participant %s (%s): %d window(s)",
                 scene.id, actor["id"], target, len(windows[:2]))
    actions: list[TimedAction] = []
    for left, right in windows[:2]:
        start, stop = left["time"], right["time"]
        if not any(low <= start < stop < high for low, high in scene.shot_spans):
            continue
        gap: TimedAction = {"text": "", "subject": target, "start": start, "end": stop,
                            "from_frame": left["frame"], "to_frame": right["frame"]}
        if action_visibility_gap(gap, visibility):
            continue
        steps = max(_PHASE_BATCH_SIZE - 1, math.ceil((stop - start) * 6))
        requests = [round(start + (stop - start) * index / steps, 3) - .00049 for index in range(steps + 1)]
        related_ids = {part["entity_id"] for event in switches if event["start"] <= start <= stop <= event["end"]
                       for part in event["participants"] if part["role"] in ("tool", "affected", "reference")}
        companions = [row["box"] for entity in entities
                      if entity["id"] in related_ids and entity["kind"] in ("object", "landmark")
                      for row in entity["observations"] if start <= row["time"] <= stop]
        focus = _phase_review_box([box for time, box in positions if start <= time <= stop], companions)
        samples = [(time, image) for time, image in
                   _action_samples(scene, requests, sample_frames, [], crop_frame, focus, context_padding=None)
                   if start <= time <= stop]
        if samples:
            LOG.info("Sampled %d action phase frames in [%.3f, %.3f] s for participant %s",
                     len(samples), samples[0][0], samples[-1][0], actor["id"])
        context_end = stop
        for following in (entry for entry in track if entry["time"] > stop):
            if following["state"] != "visible" or not any(
                low <= start < following["time"] < high for low, high in scene.shot_spans
            ):
                break
            if action_visibility_gap({**gap, "end": following["time"]}, visibility):
                break
            context_end = following["time"]
        max_batches = 8 if _deep_action_phases_enabled() else 1
        for batch_index, index in enumerate(range(0, max(1, len(samples) - 4), 8)):
            if batch_index >= max_batches:
                break
            batch = samples[index:index + _PHASE_BATCH_SIZE]
            if len(batch) < 5 or (sheet := _action_phase_sheet(batch)) is None:
                continue
            prompt = load_prompt(language, "vlm_action_phase").format(target=target)
            result = _review_images(client, [{"type": "image_url", "image_url": {"url": sheet}}],
                                    prompt, _PHASE_PROPOSAL_SCHEMA, max_tokens=800, review_stage="Action proposal")
            rows = result.get("changes")
            if not isinstance(rows, list) or not rows:
                yield None
                continue
            for row in rows[:_PHASE_PROPOSALS_PER_BATCH]:
                if not isinstance(row, dict) or (
                    confirmed := _confirm_action_phases(
                        client, row, batch, target, language,
                        occupied=tuple((action["start"], action["end"]) for action in actions),
                    )
                ) is None:
                    yield None
                    continue
                phrase, witnesses, observations, identity = confirmed
                before, active, after = (sample[0] for sample in witnesses)
                relation = {field: _evidence_text(row.get(field)) for field in _ACTION_RELATION_FIELDS}
                phase_evidence: ActionPhaseEvidence = {
                    "before": before, "active": active, "after": after,
                    "context_end": min(context_end, after + 3),
                    "observations": observations, "identity": identity,
                    "wording_status": "verified" if phrase else "withheld",
                }
                if all(relation.values()):
                    phase_evidence["relation"] = relation
                action: TimedAction = {
                    **gap, "text": phrase, "start": active, "end": after,
                    "phase_evidence": phase_evidence,
                }
                actions.append(action)
                LOG.info("Confirmed short action in scene %d for participant %s at %.3f, %.3f and %.3f s (wording=%s)",
                         scene.id, actor["id"], before, active, after, phase_evidence["wording_status"])
                yield action


def _cut_seed(
    client: OllamaClient, image: str, language: str, *, reseed: bool = False,
) -> tuple[Box, Box, tuple[int, int], bool] | None:
    prompt = load_prompt(language, "vlm_blade_pass")
    if reseed:
        prompt += load_prompt(language, "vlm_cut_reseed")
    seed = _review_images(
        client, [{"type": "image_url", "image_url": {"url": image}}],
        prompt, _CUT_SEED_SCHEMA,
    )
    workpiece = _target_box(seed.get("workpiece_box"))
    blade = _target_box(seed.get("blade_box"))
    edge = seed.get("edge_point")
    if (workpiece is None or blade is None or not isinstance(edge, list) or len(edge) != 2
            or any(type(value) is not int or not 0 <= value <= 1000 for value in edge)):
        return None
    return workpiece, blade, (edge[0], edge[1]), seed.get("interaction") == "cutting"


def _confirm_cut(
    client: OllamaClient, scene: Scene, evidence: dict[int, tuple[float, str]],
    anchor: int, language: str, sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder,
    *, ongoing: bool = False,
) -> TimedAction | None:
    if anchor not in evidence or (not ongoing and anchor - 1 not in evidence):
        return None
    after, image = evidence[anchor]
    if ongoing and not 0.10 <= after - scene.start <= 0.52:
        return None
    seed = _cut_seed(client, image, language)
    if seed is None or not seed[3]:
        return None
    workpiece, blade, edge, _ = seed
    low = scene.start if ongoing else max(evidence[anchor - 1][0], after - 0.72)
    count = max(1, math.ceil((after - low) / 0.025))
    requested = [round(low + (after - low) * step / count, 3) for step in range(count + 1)]
    try:
        captured = dict(sample_frames(scene, requested))
        captured[after] = base64.b64decode(image.split(",", 1)[1])
        frames = [(pts, frame) for pts, data in sorted(captured.items())
                  if low - 0.04 <= pts <= after and (frame := decode_rgb(data)) is not None]
        entry = measure_cut_entry(frames, workpiece, blade, edge,
                                  ongoing_since=scene.start if ongoing else None)
    except (OSError, RuntimeError) as exc:
        LOG.warning("Cut evidence could not be decoded for scene %d: %s", scene.id, exc)
        return None
    if entry is None:
        return None
    if ongoing:
        action = _review_cut_motion(client, scene, entry, anchor, anchor + 1, language,
                                    "vlm_cut_ongoing", transition="ongoing")
        if action is not None:
            action["start_censor"] = "left"
        return action
    return _review_cut_motion(client, scene, entry, anchor - 1, anchor, language, "vlm_cut_entry")


def _review_cut_motion(
    client: OllamaClient, scene: Scene, entry: CutEntry, first: int, last: int, language: str, prompt: str,
    *, transition: str = "entry",
) -> TimedAction | None:
    views = [(pts, _jpeg_data_uri(data)) for pts, data in
             zip((entry.before, entry.after), entry.aligned_images, strict=True)]
    review = _review_images(
        client, _numbered_views(views), load_prompt(language, prompt), _CUT_ENTRY_SCHEMA,
    )
    reason = _evidence_text(review.get("evidence"))
    if (review.get("same_workpiece") is not True or review.get("same_knife") is not True
            or review.get("transition") != transition or not reason):
        return None
    if transition == "ongoing":
        LOG.info("Confirmed an ongoing cut at the start of scene %d using %.3f–%.3f s",
                 scene.id, entry.before, entry.after)
    else:
        LOG.info("Confirmed camera-stabilized blade entry in scene %d at %.3f–%.3f s",
                 scene.id, entry.before, entry.after)
    action: TimedAction = {
        "text": text(language, "vlm.confirmed_cut"),
        "subject": text(language, "vlm.held_workpiece"),
        "start": entry.before, "end": entry.after, "from_frame": first, "to_frame": last,
        "onset": "blade_contact",
        "cut_evidence": {
            "before": entry.before, "after": entry.after,
            "workpiece_before": entry.workpiece_before, "workpiece_after": entry.workpiece_after,
            "knife_before": entry.knife_before, "knife_after": entry.knife_after,
            "camera_motion_px": round(entry.camera_motion, 2),
            "relative_motion_px": round(entry.relative_motion, 2), "evidence": reason,
        },
    }
    if transition == "entry" and entry.contact is not None:
        action["refinement"] = {"start": entry.contact}
        LOG.info("Measured tracked blade contact in scene %d at %.3f–%.3f s",
                 scene.id, entry.contact["before"], entry.contact["after"])
    return action


def _scan_cut_passes(
    client: OllamaClient, scene: Scene, evidence: dict[int, tuple[float, str]],
    candidates: list[TimedAction], language: str, sample_frames: FrameSampler, decode_rgb: RgbFrameDecoder,
) -> list[TimedAction]:
    """Search overlapping dense windows even if coarse analysis proposes one long action."""
    earliest = min(candidates, key=lambda item: item["start"])
    seed = _cut_seed(client, evidence[earliest["from_frame"]][1], language)
    if seed is None:
        return []
    workpiece, blade, edge, _ = seed
    low = max(scene.start, earliest["start"] - 0.6)
    high = min(scene.end - 0.001, max(action["end"] for action in candidates) + 0.5)
    confirmed: list[TimedAction] = []
    reviews: list[TimedAction] = []
    while low < high:
        stop = min(low + 4.0, high)
        count = max(1, math.ceil((stop - low) / 0.040))
        requested = [round(low + (stop - low) * step / count, 3) for step in range(count + 1)]
        try:
            captured = dict(sample_frames(scene, requested))
            frames = [(pts, rgb) for pts, data in sorted(captured.items())
                      if (rgb := decode_rgb(data)) is not None]
            passes = measure_cut_passes(
                frames, workpiece, blade, edge, starts_at_scene=bool(frames and frames[0][0] - scene.start <= 0.045),
            )
        except (OSError, RuntimeError) as exc:
            LOG.warning("Repeated cut evidence could not be decoded for scene %d: %s", scene.id, exc)
            break
        for stroke in passes:
            window = stroke.window
            end = window.exit[1] if window.exit else window.last
            if confirmed and window.first < confirmed[-1]["end"]:
                # A later overlapping scan can finish the same pass when the
                # earlier scan stopped before the upward clearance.
                previous = confirmed[-1]
                start = previous.get("refinement", {}).get("start")
                if window.exit and start and window.entry == (start["before"], start["after"]):
                    previous["completion"] = "blade_clear"
                    previous["refinement"]["end"] = _clearance_boundary(window.exit)
                    previous["end"] = end
                continue
            first = max((i for i, (pts, _) in evidence.items() if pts <= window.first), default=min(evidence))
            last = min((i for i, (pts, _) in evidence.items() if pts >= end), default=max(evidence))
            action = _review_cut_motion(client, scene, stroke.motion, first, last, language, "vlm_cut_progress")
            if action is None:
                continue
            action["end"] = end
            refinement: dict[str, ActionBoundary] = {}
            if window.entry is None:
                action["start_censor"] = "left"
            else:
                refinement["start"] = {
                    "before": window.entry[0], "after": window.entry[1],
                    "evidence": "The tracked blade crosses the workpiece outline and continues into it.",
                }
            if window.exit is not None:
                refinement["end"] = _clearance_boundary(window.exit)
                action["completion"] = "blade_clear"
            if refinement:
                action["refinement"] = refinement
            confirmed.append(action)
        covered = tuple((action["start"], action["end"]) for action in (*confirmed, *reviews))
        for window in cut_motion_windows(frames, workpiece, covered=covered):
            if any(window.start < prior["end"] and prior["start"] < window.end for prior in (*confirmed, *reviews)):
                continue
            action = _reseed_cut_window(client, scene, evidence, window, captured[window.peak], frames, language)
            if "cut_evidence" in action:
                if not any(action["start"] < prior["end"] and prior["start"] < action["end"] for prior in confirmed):
                    confirmed.append(action)
            else:
                reviews.append(action)
        confirmed.sort(key=lambda action: action["start"])
        if stop == high:
            break
        low = stop - 1.0
    return confirmed + reviews


def _reseed_cut_window(
    client: OllamaClient, scene: Scene, evidence: dict[int, tuple[float, str]], window: CutMotionWindow,
    image: bytes, frames: list[tuple[float, RgbFrame]], language: str,
) -> TimedAction:
    first = max((i for i, (pts, _) in evidence.items() if pts <= window.start), default=min(evidence))
    last = min((i for i, (pts, _) in evidence.items() if pts >= window.end), default=max(evidence))
    seed = _cut_seed(client, _jpeg_data_uri(image), language, reseed=True)
    if seed is not None and seed[3]:
        workpiece, blade, edge, _ = seed
        lower = max(window.start - .25, window.peak - .52)
        neighborhood = [(pts, rgb) for pts, rgb in frames if lower <= pts <= window.peak]
        if entry := measure_cut_entry(neighborhood, workpiece, blade, edge):
            action = _review_cut_motion(client, scene, entry, first, last, language, "vlm_cut_progress")
            if action is not None:
                action["completion"] = "blade_clear"
                return action
    LOG.info("Retained blade-region motion for review in scene %d at %.3f–%.3f s", scene.id, window.start, window.end)
    return {
        "text": text(language, "vlm.cut_motion_review"), "start": window.start, "end": window.end,
        "from_frame": first, "to_frame": last, "cut_review": {"peak": window.peak, "residual": window.score},
    }


def _clearance_boundary(times: tuple[float, float]) -> ActionBoundary:
    return {
        "before": times[0], "after": times[1],
        "evidence": "The tracked blade tip clears the workpiece outline and the visible gap persists.",
    }


def _blade_transition(
    client: OllamaClient, samples: list[tuple[float, str]], prompt: str, *, max_gap: float,
    transition: tuple[str, str] = ("in_contact", "clear"),
) -> ActionBoundary | None:
    if len(samples) < 2:
        return None
    response = _review_images(client, _numbered_views(samples), prompt, _BLADE_STATES_SCHEMA)
    states = response.get("states")
    reason = _evidence_text(response.get("evidence"))
    if not isinstance(states, list) or len(states) != len(samples) or not reason:
        return None
    initial, final = transition
    for (left, right), (before, after) in zip(pairwise(states), pairwise(samples), strict=True):
        if left != initial or right not in transition or not 0 < after[0] - before[0] <= max_gap:
            return None
        if right == final and before[1] != after[1]:
            return {"before": before[0], "after": after[0], "evidence": reason}
    return None


def _bracket_blade_contact(
    scene: Scene, sample_frames: FrameSampler, positions: list[tuple[float, Box]], focus: Box | None,
    decode_rgb: RgbFrameDecoder, low: float, high: float, *, outline: bool = False,
) -> ActionBoundary | None:
    measured = _measure_blade_contact(scene, sample_frames, positions, focus, decode_rgb, low, high, outline=outline)
    return first_contact([(time, position) for time, _, _, position in measured],
                         max_span=0.13 if outline else 0.085)


def _measure_blade_contact(
    scene: Scene, sample_frames: FrameSampler, positions: list[tuple[float, Box]], focus: Box | None,
    decode_rgb: RgbFrameDecoder, low: float, high: float, *, outline: bool,
) -> list[tuple[float, RgbFrame | None, Box | None, BladePosition | None]]:
    if not positions and focus is None:
        return []
    steps = max(1, math.ceil((high - low) / 0.025))
    requested = [round(low + (high - low) * step / steps, 3) for step in range(steps + 1)]
    measured: list[tuple[float, RgbFrame | None, Box | None, BladePosition | None]] = []
    references: list[tuple[float, RgbFrame]] = []
    try:
        for timestamp, jpeg in sorted(dict(sample_frames(scene, requested)).items()):
            if not scene.start <= timestamp < scene.end:
                continue
            box = _box_at(positions, timestamp) or focus
            frame = decode_rgb(jpeg) if box is not None else None
            position = None
            if frame is not None and box is not None:
                if outline:
                    prior = [(time, rgb) for time, rgb in references if 0.10 <= timestamp - time <= 0.22]
                    if prior:
                        _, reference = min(prior, key=lambda row: abs(timestamp - row[0] - 0.148))
                        position = measure_contour_blade_position(frame, reference, box)
                    references.append((timestamp, frame))
                else:
                    position = measure_blade_position(frame, box)
            measured.append((timestamp, frame, box, position))
    except (OSError, RuntimeError) as exc:
        LOG.warning("Blade geometry could not be decoded for scene %d: %s", scene.id, exc)
        return []
    return measured


def _confirm_contour_cut(
    client: OllamaClient, scene: Scene, evidence: dict[int, tuple[float, str]],
    anchor: int, positions: list[tuple[float, Box]], sample_frames: FrameSampler,
    decode_rgb: RgbFrameDecoder, language: str, *, outline: bool,
) -> TimedAction | None:
    if anchor not in evidence or anchor - 1 not in evidence or len(positions) < 2:
        return None
    high = evidence[anchor][0]
    low = max(scene.start, evidence[anchor - 1][0] - 0.3, high - 1.5)
    measured = _measure_blade_contact(scene, sample_frames, positions, None, decode_rgb, low, high, outline=outline)
    contact = first_contact([(time, position) for time, _, _, position in measured],
                            max_span=0.13 if outline else 0.085)
    if contact is None:
        return None
    samples = {time: (time, frame, box, position) for time, frame, box, position in measured
               if frame is not None and box is not None and position is not None}
    entry = verify_contour_entry(samples[contact["before"]], samples[contact["after"]])
    if entry is None:
        return None
    action = _review_cut_motion(client, scene, entry, anchor - 1, anchor, language, "vlm_cut_progress")
    if action is not None:
        action["refinement"] = {"start": contact}
    return action


def _review_piece_separation(
    client: OllamaClient, scene: Scene, action: TimedAction, contact: ActionBoundary,
    sample_frames: FrameSampler, positions: list[tuple[float, Box]], crop_frame: FrameCropper | None,
    focus: Box | None, language: str, *, decode_rgb: RgbFrameDecoder | None = None,
    latest: float | None = None,
) -> ActionBoundary | None:
    low = contact["after"]
    limit = min(scene.end, latest) if latest is not None else scene.end
    if action.get("start_censor") == "left":
        return _review_ongoing_piece_separation(
            client, scene, action["subject"], low, limit, sample_frames, positions, crop_frame, focus, language,
        )
    high = min(limit - 0.001, low + 0.84)
    if high <= low:
        return None
    requested = [round(low + (high - low) * index / 9, 3) for index in range(10)]
    samples = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus, close_crop=True)
    if len(samples) < 2:
        return None
    LOG.info("Reviewing the first piece separation with %d local samples in scene %d", len(samples), scene.id)
    prompt = load_prompt(language, "vlm_piece_separation").format(target=action["subject"])
    result = _review_images(client, _numbered_views(samples), prompt, _ONSET_SCHEMA)
    left, right = result.get("before"), result.get("after")
    reason = _evidence_text(result.get("evidence"))
    if type(left) is not int or type(right) is not int or not (1 <= left < right == left + 1 <= len(samples)) or not reason:
        return None
    before, after = samples[left - 1], samples[right - 1]
    if (before[1] != after[1] and low <= before[0] < after[0] <= high + 0.05
            and after[0] < limit and after[0] - before[0] <= 0.13):
        coarse: ActionBoundary = {"before": before[0], "after": after[0], "evidence": reason}
        start, stop = max(contact["after"], coarse["before"] - 0.13), coarse["after"]
        # The next frame can corroborate motion after the first gap without
        # becoming the reported boundary.
        end = min(limit - 0.001, stop + 0.05)
        steps = math.ceil((end - start) / 0.02)
        requested = [round(start + (end - start) * index / steps, 3) for index in range(steps + 1)]
        if decode_rgb is not None:
            measured = _measure_piece_separation(scene, requested, sample_frames, positions, focus, decode_rgb)
            if measured is not None and measured["after"] <= stop:
                LOG.info("Measured first piece separation in scene %d: %.3f–%.3fs",
                         scene.id, measured["before"], measured["after"])
                return measured
        detail = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus, close_crop=True)
        detail = [(time, image) for time, image in detail if start <= time <= stop]
        return _refine_piece_separation(client, detail, action["subject"], language) or coarse
    return None


def _review_ongoing_piece_separation(
    client: OllamaClient, scene: Scene, target: str, low: float, limit: float,
    sample_frames: FrameSampler, positions: list[tuple[float, Box]], crop_frame: FrameCropper | None,
    focus: Box | None, language: str,
) -> ActionBoundary | None:
    high = limit - 0.11
    if high <= low:
        return None
    requested = [round(low + (high - low) * index / 6, 3) for index in range(7)]
    samples = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus,
                              context_padding=(145, 175))
    samples = [(pts, image) for pts, image in samples if pts < limit]
    if len(samples) < 2:
        return None
    LOG.info("Searching for slice separation after an ongoing cut in scene %d", scene.id)
    prompt = load_prompt(language, "vlm_piece_separation_ongoing").format(target=target)
    result = _review_images(client, _numbered_views(samples), prompt, _PIECE_DETAIL_SCHEMA)
    first, last = _ongoing_piece_indices(result, len(samples))
    if not 0 < first < last:
        return None

    release_prompt = load_prompt(language, "vlm_piece_release").format(target=target)

    def state(sample: tuple[float, str]) -> tuple[str, str]:
        review = _review_images(client, _numbered_views([sample]), release_prompt, _PIECE_RELEASE_SCHEMA)
        verdict, evidence = review.get("state"), _evidence_text(review.get("evidence"))
        if verdict in ("attached", "detached") and evidence:
            return verdict, evidence
        return "uncertain", ""

    before = next((sample[0] for sample in reversed(samples[:first]) if state(sample)[0] == "attached"), None)
    if before is None:
        return None
    after = None
    reason = ""
    for sample in samples[last - 1:]:
        verdict, evidence = state(sample)
        if verdict == "detached":
            after, reason = sample[0], evidence
            break
    if after is None or after <= before:
        return None
    search_low = before
    for _ in range(5):
        if after - search_low <= 0.05:
            break
        requested = [round((search_low + after) / 2, 3)]
        views = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus,
                                context_padding=(145, 175))
        if not views or not search_low < views[0][0] < after:
            break
        time = views[0][0]
        verdict, evidence = state(views[0])
        if verdict == "detached":
            after, reason = time, evidence
        else:
            search_low = time
            if verdict == "attached":
                before = time
    return {"before": before, "after": after, "evidence": reason}


def _ongoing_piece_indices(result: dict[str, Any], count: int) -> tuple[int, int]:
    states, gap, motion = result.get("states"), result.get("gap_frame"), result.get("motion_frame")
    if (not isinstance(states, list) or len(states) != count
            or type(gap) is not int or type(motion) is not int
            or not 2 <= gap <= count or not 1 <= motion <= count or abs(gap - motion) > 1
            or states[gap - 1] != "detached" or "detached" in states[:gap - 1]):
        return 0, 0
    after = max(gap, motion)
    if states[after - 1] != "detached":
        return 0, 0
    before = max((index for index, state in enumerate(states[:gap - 1], start=1) if state == "attached"), default=0)
    return before, after


def _complete_confirmed_cuts(
    client: OllamaClient, scene: Scene, actions: list[TimedAction], evidence: dict[int, tuple[float, str]],
    positions: list[tuple[float, Box]], sample_frames: FrameSampler, crop_frame: FrameCropper | None,
    decode_rgb: RgbFrameDecoder, language: str,
) -> None:
    for index, action in enumerate(actions):
        completion = action.get("completion")
        refined = action.get("refinement", {})
        if completion is None or "end" in refined:
            continue
        proof = action["cut_evidence"]
        contact = refined.get("start") or {
            "before": proof["before"], "after": proof["after"], "evidence": proof["evidence"],
        }
        latest = actions[index + 1]["start"] if index + 1 < len(actions) else scene.end
        focus = proof["workpiece_after"]
        tracked = positions if any(_track_is_covered(focus, box) for _, box in positions) else []
        end = None
        if completion == "piece_separated":
            end = _review_piece_separation(
                client, scene, action, contact, sample_frames, tracked, crop_frame, focus, language,
                decode_rgb=decode_rgb, latest=latest,
            )
        elif "start" in refined and tracked:
            upper = min(latest - 0.21, contact["after"] + 2.3)
            if upper <= contact["after"]:
                continue
            candidate: TimedAction = {**action, "start": contact["before"], "end": upper, "refinement": {}}
            _refine_action(client, scene, candidate, sample_frames, language, focus=focus, positions=tracked,
                           crop_frame=crop_frame, decode_rgb=None)
            end = candidate["refinement"].get("end")
        if end is not None and contact["after"] <= end["before"] < end["after"] < latest:
            refined["end"] = end
            action["refinement"] = refined
            action["end"] = max(action["end"], end["after"])
            action["to_frame"] = min((i for i, (pts, _) in evidence.items() if pts >= action["end"]),
                                     default=max(evidence))


def _measure_piece_separation(
    scene: Scene, requested: list[float], sample_frames: FrameSampler,
    positions: list[tuple[float, Box]], focus: Box | None, decoder: RgbFrameDecoder,
) -> ActionBoundary | None:
    frames = []
    try:
        for timestamp, jpeg in sorted(dict(sample_frames(scene, requested)).items()):
            box = _box_at(positions, timestamp) or focus
            if box is not None and (frame := decoder(jpeg)) is not None:
                frames.append((timestamp, frame, box))
    except (OSError, RuntimeError) as exc:
        LOG.warning("Slice separation samples could not be decoded for scene %d: %s", scene.id, exc)
        return None
    return first_piece_separation(frames)


def _refine_piece_separation(
    client: OllamaClient, samples: list[tuple[float, str]], subject: str, language: str,
) -> ActionBoundary | None:
    if len(samples) < 2:
        return None
    LOG.info("Checking piece separation frame by frame with %d source samples", len(samples))
    prompt = load_prompt(language, "vlm_piece_detail").format(target=subject)
    result = _review_images(client, _numbered_views(samples), prompt, _PIECE_DETAIL_SCHEMA)
    states, gap, motion = result.get("states"), result.get("gap_frame"), result.get("motion_frame")
    reason = _evidence_text(result.get("evidence"))
    if not isinstance(states, list) or len(states) != len(samples) or not reason:
        return None
    if type(gap) is not int or type(motion) is not int or not (2 <= gap <= len(samples) and 2 <= motion <= len(samples)):
        return None
    before, after = samples[gap - 2:gap]
    if abs(gap - motion) > 1 or states[gap - 1] != "detached" or "detached" in states[:gap - 1]:
        return None
    attached = states[gap - 2] == "attached" or (
        gap >= 3 and states[gap - 2] == "uncertain" and states[gap - 3] == "attached"
    )
    if attached and before[1] != after[1] and 0 < after[0] - before[0] <= 0.05:
        return {"before": before[0], "after": after[0], "evidence": reason}
    return None


def _refine_action(
    client: OllamaClient, scene: Scene, action: TimedAction,
    sample_frames: FrameSampler, language: str, *, focus: Box | None = None,
    crop_frame: FrameCropper | None = None, positions: list[tuple[float, Box]] | None = None,
    decode_rgb: RgbFrameDecoder | None = None,
) -> None:
    start, end = action["start"], action["end"]
    first, last = max(scene.start, start - 0.2), min(scene.end - 0.001, end + 0.2)
    steps = min(12, max(3, math.ceil((last - first) / 0.16)))
    requested = sorted({round(first + (last - first) * step / steps, 3) for step in range(steps + 1)})
    positions = sorted(positions or [])
    blade_exit = action.get("completion") == "blade_clear"
    blade_contact = action.get("onset") == "blade_contact" or blade_exit
    contour_start = None
    if decode_rgb is not None and blade_contact and not blade_exit and len(positions) > 1:
        # Coarse linkage supplies a visible entry frame. Search the preceding
        # short interval for the first contact independently of completion.
        low = max(scene.start, positions[0][0] - 0.10, positions[1][0] - 1.20)
        high = min(scene.end - 0.001, positions[1][0])
        contour_start = _bracket_blade_contact(
            scene, sample_frames, positions, focus, decode_rgb, low, high, outline=True,
        )
        if contour_start is not None:
            action["refinement"] = {"start": contour_start}
            LOG.info("Measured contour blade contact in scene %d: %.3f–%.3fs",
                     scene.id, contour_start["before"], contour_start["after"])
            if action.get("completion") == "piece_separated" and (separation := _review_piece_separation(
                client, scene, action, contour_start, sample_frames, positions, crop_frame, focus, language,
                decode_rgb=decode_rgb,
            )):
                action["refinement"]["end"] = separation
            return
    samples = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus)
    if len(samples) < 2:
        return
    content = _numbered_views(samples)
    boundary_prompt = "vlm_boundaries" if blade_contact else "vlm_general_boundaries"
    instruction = load_prompt(language, boundary_prompt).format(
        target=action["subject"], action=action["text"], count=len(samples),
        completion=text(language, "vlm.blade_clear_milestone" if blade_exit else "vlm.slice_milestone"),
    )
    LOG.info("Reviewing action boundaries with %d local samples in scene %d", len(samples), scene.id)
    response = _review_images(client, content, instruction, _BOUNDARY_SCHEMA)
    phases = response.get("phases")
    if not isinstance(phases, list) or len(phases) != len(samples):
        return
    first_cycle = phases[:phases.index("complete") + 1] if blade_contact and "complete" in phases else phases
    sequence = [phase for phase in first_cycle if phase != "unknown"]
    if any(phase not in _ACTION_PHASES for phase in sequence) or sequence != sorted(sequence, key=_ACTION_PHASES.index):
        return
    refined: dict[str, ActionBoundary] = {}
    started = not blade_contact and first_cycle[0] == "active"
    onset = None
    end_hint = None
    for index, (previous, current) in enumerate(pairwise(first_cycle)):
        before, before_image = samples[index]
        after, after_image = samples[index + 1]
        if current == "unknown" or after - before > 0.351:
            started = False
            continue
        if before_image == after_image:
            continue
        if (previous, current) == ("before", "active"):
            onset = index
            started = True
        elif started and (previous, current) == ("active", "complete"):
            end_hint = index + 1
            if (not blade_contact or action.get("completion") == "piece_separated") and (
                reason := _evidence_text(response.get("end_evidence"))
            ):
                refined["end"] = {"before": before, "after": after, "evidence": reason}
    if onset is not None:
        first = onset - 1 if onset > 0 and phases[onset - 1] == "before" else onset
        last = onset + 1
        while last + 1 < min(len(samples), onset + 5) and phases[last + 1] == "active":
            last += 1
        onset_prompt = "vlm_action_onset" if blade_contact else "vlm_general_onset"
        instruction = load_prompt(language, onset_prompt).format(target=action["subject"], action=action["text"])
        review = _review_images(client, content[2 * first:2 * (last + 1)], instruction, _ONSET_SCHEMA)
        left, right = review.get("before"), review.get("after")
        reason = _evidence_text(review.get("evidence"))
        if type(left) is int and type(right) is int and first < left < right <= last + 1 and right == left + 1 and reason:
            before, before_image = samples[left - 1]
            after, after_image = samples[right - 1]
            if after - before <= 0.351 and before_image != after_image:
                refined["start"] = {"before": before, "after": after, "evidence": reason}
    if blade_contact and (start_hint := refined.get("start")):
        low = max(scene.start, start_hint["before"] - 0.32)
        high = start_hint["after"]
        confirmed = None
        if decode_rgb is not None:
            confirmed = _bracket_blade_contact(scene, sample_frames, positions, focus, decode_rgb, low, high)
            if confirmed is not None:
                LOG.info("Measured blade contact in scene %d: %.3f–%.3fs", scene.id, confirmed["before"], confirmed["after"])
        if confirmed is None:
            requested = sorted({round(low + (high - low) * step / 8, 3) for step in range(9)})
            close = _action_samples(scene, requested, sample_frames, positions, crop_frame, focus)
            prompt = load_prompt(language, "vlm_blade_contact").format(target=action["subject"])
            confirmed = _blade_transition(client, close, prompt, max_gap=0.085, transition=("clear", "in_contact"))
        if confirmed is not None:
            refined["start"] = confirmed
    if blade_exit and end_hint is not None and onset is not None:
        prompt = load_prompt(language, "vlm_blade_clearance").format(target=action["subject"])
        candidates = samples[max(onset + 1, end_hint - 1):end_hint + 5]
        if clearance := _blade_transition(client, candidates, prompt, max_gap=0.351):
            low, high = clearance["before"], clearance["after"]
            dense = sorted({round(low + (high - low) * step / 4, 3) for step in range(5)})
            close = _action_samples(scene, dense, sample_frames, positions, crop_frame, focus)
            if confirmed := _blade_transition(client, close, prompt, max_gap=0.085):
                refined["end"] = confirmed
    if refined:
        action["refinement"] = refined


def _encode_frames_content(frame_paths: list[str | Path], max_width: int) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    for path_str in frame_paths:
        picture = cv2.imread(str(path_str))
        if picture is None:
            continue
        height, width = picture.shape[:2]
        scale = min(1.0, float(max_width) / max(height, width))
        if scale < 1.0:
            picture = cv2.resize(
                picture,
                (max(1, round(width * scale)), max(1, round(height * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, jpeg = cv2.imencode(".jpg", picture)
        if ok:
            content.append({"type": "image_url", "image_url": {"url": _jpeg_data_uri(jpeg.tobytes())}})
    return content


_SHOT_ROLES = frozenset({"hero", "transition", "filler", "occluded"})


def _normalize_shot_role(value: Any) -> str:
    role = str(value or "").strip().lower()
    return role if role in _SHOT_ROLES else ""


def _normalize_worth_speaking(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return max(0, min(5, round(value)))
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return max(0, min(5, round(float(raw))))
    except ValueError:
        return None


_MAX_TRAVEL_ARC_SCENES = 24


def _select_labeled_arc_frames(
    scenes: list[Scene], *, max_frames: int = 12,
) -> list[tuple[int, float, str]]:
    """Select chronological frames labeled with (scene_id, timestamp, path).

    Uses up to two frames per scene when ``len(scenes) * 2 <= max_frames``,
    and otherwise selects one dedicated middle frame per scene so every scene
    remains grounded in its own labeled visual evidence.
    """
    candidates = [scene for scene in scenes if scene.frames]
    if not candidates:
        return []
    if len(candidates) == 1:
        scene = candidates[0]
        step = max(1.0, (len(scene.frames) - 1) / float(max(1, min(len(scene.frames), 4) - 1)))
        indices = (
            list(range(len(scene.frames)))
            if len(scene.frames) <= 4
            else [round(i * step) for i in range(4)]
        )
        return [
            (
                scene.id,
                scene.frame_times[idx] if idx < len(scene.frame_times) else scene.start,
                scene.frames[idx],
            )
            for idx in dict.fromkeys(indices)
        ]
    per_scene = 2 if len(candidates) * 2 <= max_frames else 1
    labeled: list[tuple[int, float, str]] = []
    for scene in candidates:
        count = len(scene.frames)
        if per_scene == 2 and count >= 2:
            indices = [0, count - 1]
        else:
            indices = [count // 2]
        for idx in indices:
            ts = (
                scene.frame_times[idx]
                if idx < len(scene.frame_times)
                else (scene.start + scene.end) / 2.0
            )
            labeled.append((scene.id, float(ts), scene.frames[idx]))
    return labeled


def _encode_labeled_frames_content(
    labeled_frames: list[tuple[int, float, str]], max_width: int,
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    for scene_id, ts, path in labeled_frames:
        encoded = _encode_frames_content([path], max_width)
        if encoded:
            content.append({"type": "text", "text": f"[scene_id={scene_id}, {ts:.1f}s]"})
            content.extend(encoded)
    return content


def analyze_travel_arc(
    client: OllamaClient,
    scenes: list[Scene],
    *,
    max_width: int = 768,
    context: str = "",
    audio_context: str = "",
    content_language: str = "zh",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None]:
    """Analyze a continuous outdoor/travel take in one cohesive VLM pass."""
    if not scenes or any(not scene.frames for scene in scenes):
        return None, None
    labeled_frames = _select_labeled_arc_frames(scenes, max_frames=12)
    if not labeled_frames:
        return None, None
    sampled_scene_ids = {scene_id for scene_id, _, _ in labeled_frames}
    if any(scene.id not in sampled_scene_ids for scene in scenes):
        return None, None
    duration = max(scene.end for scene in scenes)
    windows = "\n".join(
        f"- scene_id={scene.id}: {scene.start:.1f}-{scene.end:.1f}s"
        for scene in scenes
    )
    context_block = (
        text(content_language, "vlm.context_label", context=context) if context else ""
    )
    prompt = load_prompt(content_language, "vlm_travel_arc").format(
        n=len(labeled_frames),
        duration=duration,
        context=context_block,
        audio_context=audio_context,
        scene_count=len(scenes),
        scene_windows=windows,
    )
    content = _encode_labeled_frames_content(labeled_frames, max_width)
    encoded_images = sum(1 for item in content if item.get("type") == "image_url")
    if encoded_images == 0:
        return None, None
    encoded_scene_ids = {
        int(match.group(1))
        for item in content
        if item.get("type") == "text"
        and (match := re.match(r"^\[scene_id=(\d+),", str(item.get("text") or "")))
    }
    if any(scene.id not in encoded_scene_ids for scene in scenes):
        return None, None
    content.append({"type": "text", "text": prompt})
    raw = client.chat(
        [{"role": "user", "content": content}],
        temperature=0.25,
        max_tokens=max(1600, len(scenes) * 160),
    )
    data = _json_from_text(raw)
    if not data:
        return None, None
    beats_raw = data.get("beats")
    if not isinstance(beats_raw, list) or not beats_raw:
        return None, None
    by_scene_id: dict[int, dict[str, Any]] = {}
    for idx, beat in enumerate(beats_raw):
        if not isinstance(beat, dict):
            continue
        raw_id = beat.get("scene_id")
        sid = int(raw_id) if isinstance(raw_id, (int, float)) else (scenes[idx].id if idx < len(scenes) else -1)
        by_scene_id[sid] = beat
    place = str(data.get("place") or "").strip() or text(content_language, "vlm.unknown")
    results: list[dict[str, Any]] = []
    curated_ids: list[int] = []
    for scene in scenes:
        beat = by_scene_id.get(scene.id) or {}
        summary = str(beat.get("summary") or "").strip()
        if not summary:
            return None, None
        shot_role = _normalize_shot_role(beat.get("shot_role"))
        worth = _normalize_worth_speaking(beat.get("worth_speaking"))
        highlight = str(beat.get("highlight") or "").strip()
        skip_reason = str(beat.get("skip_reason") or "").strip()
        if shot_role not in {"filler", "occluded"} and worth is not None and worth >= 3:
            curated_ids.append(scene.id)
        results.append(
            {
                "summary": summary,
                "place": place,
                "details": _as_list(beat.get("details")),
                "mood": str(beat.get("mood") or "").strip(),
                "narration_hint": str(beat.get("narration_hint") or "").strip(),
                "subjects": _as_list(beat.get("subjects")),
                "shot_role": shot_role,
                "worth_speaking": worth,
                "highlight": highlight,
                "skip_reason": skip_reason,
                "actions": [],
                "timed_actions": [],
                "frame_facts": [],
                "entities": [],
                "entity_event_candidates": [],
            }
        )
    peak_raw = data.get("peak_window")
    peak_window: list[float] | None = None
    if isinstance(peak_raw, (list, tuple)) and len(peak_raw) == 2:
        try:
            ps, pe = float(peak_raw[0]), float(peak_raw[1])
            if 0.0 <= ps < pe <= duration + 0.5 and pe - ps >= 1.5:
                peak_window = [round(ps, 1), round(min(duration, pe), 1)]
        except (TypeError, ValueError):
            peak_window = None
    arc = {
        "place": place,
        "arc_summary": str(data.get("arc_summary") or "").strip(),
        "mood_arc": str(data.get("mood_arc") or "").strip(),
        "peak_window": peak_window,
        "curated_scene_ids": curated_ids,
    }
    return arc, results


def _overview_scene(
    client: OllamaClient, scene: Scene, *, max_width: int, context: str, content_language: str,
) -> dict[str, Any]:
    """Describe representative images without assigning continuous motion or event timing."""
    if not scene.frames:
        raise ValueError("No overview frames")
    frames = scene.frames
    if len(frames) > 3:
        frames = [frames[0], frames[len(frames) // 2], frames[-1]]
    content = _encode_frames_content(frames, max_width)
    content.append({"type": "text", "text": load_prompt(content_language, "vlm_overview")
                    + json.dumps({"brief": context}, ensure_ascii=False)})
    raw = client.chat([{"role": "user", "content": content}], temperature=0, max_tokens=512,
                      response_schema={"type": "object", "required": ["summary", "details"],
                                       "additionalProperties": False, "properties": {
                                           "summary": {"type": "string"},
                                           "details": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
                                       }})
    data = json.loads(raw)
    if (not isinstance(data, dict) or not isinstance(data.get("summary"), str) or not data["summary"].strip()
            or not isinstance(data.get("details"), list) or not all(isinstance(d, str) for d in data["details"])):
        raise ValueError("Invalid overview response")
    return {"summary": data["summary"].strip()[:300], "details": [d[:300] for d in data["details"][:4]],
            "actions": [], "timed_actions": [], "entities": [], "frame_facts": []}


def analyze_scene_travel(
    client: OllamaClient,
    scene: Scene,
    *,
    max_width: int = 768,
    context: str = "",
    content_language: str = "zh",
) -> dict[str, Any]:
    """Lightweight single-call VLM analysis for outdoor street, scenery, and travel shots."""
    if not scene.frames:
        return {
            "summary": text(content_language, "vlm.no_frames", id=scene.id, start=scene.start, end=scene.end),
            "place": text(content_language, "vlm.unknown"),
            "details": [],
            "mood": "",
            "narration_hint": "",
            "subjects": [],
            "actions": [],
            "timed_actions": [],
            "frame_facts": [],
            "entities": [],
            "entity_event_candidates": [],
            "quality": {
                "code": "vlm.no_frames",
                "params": {"scene": scene.id},
                "severity": "warning",
            },
        }
    context_block = (
        text(content_language, "vlm.context_label", context=context) if context else ""
    )
    prompt = load_prompt(content_language, "vlm_travel").format(
        start=scene.start,
        end=scene.end,
        n=len(scene.frames),
        context=context_block,
    )
    content = _encode_frames_content(scene.frames, max_width)
    if not content:
        return {
            "summary": text(content_language, "vlm.no_frames", id=scene.id, start=scene.start, end=scene.end),
            "place": text(content_language, "vlm.unknown"),
            "details": [],
            "mood": "",
            "narration_hint": "",
            "subjects": [],
            "actions": [],
            "timed_actions": [],
            "frame_facts": [],
            "entities": [],
            "entity_event_candidates": [],
            "quality": {
                "code": "vlm.no_frames",
                "params": {"scene": scene.id},
                "severity": "warning",
            },
        }
    content.append({"type": "text", "text": prompt})
    raw = client.chat(
        [{"role": "user", "content": content}],
        temperature=0.25,
        max_tokens=512,
    )
    data = _json_from_text(raw)
    if not data:
        return {
            "summary": raw.strip()[:120] or text(content_language, "vlm.analysis_failed"),
            "place": text(content_language, "vlm.unknown"),
            "details": [],
            "mood": "",
            "narration_hint": "",
            "subjects": [],
            "actions": [],
            "timed_actions": [],
            "frame_facts": [],
            "entities": [],
            "entity_event_candidates": [],
            "quality": {
                "code": "vlm.unparsed",
                "params": {"scene": scene.id},
                "severity": "warning",
            },
        }
    return {
        "summary": str(data.get("summary") or "").strip(),
        "place": str(data.get("place") or "").strip() or text(content_language, "vlm.unknown"),
        "details": _as_list(data.get("details")),
        "mood": str(data.get("mood") or "").strip(),
        "narration_hint": str(data.get("narration_hint") or "").strip(),
        "subjects": _as_list(data.get("subjects")),
        "shot_role": _normalize_shot_role(data.get("shot_role")),
        "worth_speaking": _normalize_worth_speaking(data.get("worth_speaking")),
        "highlight": str(data.get("highlight") or "").strip(),
        "skip_reason": str(data.get("skip_reason") or "").strip(),
        "actions": [],
        "timed_actions": [],
        "frame_facts": [],
        "entities": [],
        "entity_event_candidates": [],
    }


def analyze_scene(
    client: OllamaClient,
    scene: Scene,
    *,
    max_width: int = 768,
    context: str = "",
    content_language: str = "zh",
    sample_frames: FrameSampler | None = None,
    crop_frame: FrameCropper | None = None,
    decode_rgb: RgbFrameDecoder | None = None,
    cut_completion: str = "auto",
    entity_analysis: bool = False,
) -> dict[str, Any]:
    analyze = partial(
        _analyze_shot, client, context=context, content_language=content_language,
        sample_frames=sample_frames, crop_frame=crop_frame, decode_rgb=decode_rgb, cut_completion=cut_completion,
        entity_analysis=entity_analysis,
    )
    spans = scene.shot_spans
    if spans == [(scene.start, scene.end)]:
        return analyze(scene)

    frames = _scene_frames(scene)
    results = []
    failures = []
    timed_actions = []
    shot_visibility: list[ShotVisibility] = []
    for start, end in spans:
        samples = [(index, path, time) for index, path, time in frames if time is not None and start <= time < end]
        shot = Scene(scene.id, start, end, frames=[str(path) for _, path, _ in samples],
                     frame_times=[time for _, _, time in samples])
        try:
            result = analyze(shot)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Scene %d shot %.3f-%.3f analysis failed: %s", scene.id, start, end, exc)
            result = _scene_failure(shot, exc, content_language)
        results.append((end - start, result))
        if quality := result.get("quality"):
            failures.append({"start": start, "end": end, "code": quality["code"]})
            continue
        frame_numbers = [index for index, _, _ in samples]
        for action in result.get("timed_actions", []):
            if not scene.action_crosses_picture_change(action):
                action["from_frame"] = frame_numbers[action["from_frame"] - 1]
                action["to_frame"] = frame_numbers[action["to_frame"] - 1]
                timed_actions.append(action)
        if visibility := result.get("visibility"):
            visibility["anchor_frame"] = frame_numbers[visibility["anchor_frame"] - 1]
            for observation in visibility["observations"]:
                observation["frame"] = frame_numbers[observation["frame"] - 1]
            shot_visibility.append({"start": start, "end": end, "visibility": visibility})

    if not results:
        return analyze(Scene(scene.id, scene.start, scene.end))
    successful = [(duration, result) for duration, result in results if not result.get("quality")]
    primary = max(successful, key=lambda item: item[0])[1] if successful else results[0][1]
    summary = primary.get("summary", "")
    details = dict.fromkeys(
        value for _, result in successful for value in [result.get("summary"), *result.get("details", [])]
        if value and value != summary
    )
    merged = {name: primary.get(name, "") for name in ("summary", "place", "mood", "narration_hint", "raw")}
    merged.update(
        details=list(details), subjects=list(dict.fromkeys(subject for _, result in successful
                                                           for subject in result.get("subjects", []))),
        actions=[action["text"] for action in timed_actions
                 if action.get("text") and not {"visibility_gap", "cut_review"} & action.keys()],
        timed_actions=timed_actions, shot_visibility=shot_visibility,
        frame_facts=[fact for _, row in successful for fact in row.get("frame_facts", [])],
        entities=[entity for _, row in results for entity in row.get("entities", [])],
        entity_event_candidates=[event for _, row in results for event in row.get("entity_event_candidates", [])],
    )
    if failures:
        merged["quality"] = {
            "code": "vlm.partial_shots", "params": {"scene": scene.id, "shots": failures}, "severity": "warning",
        } if successful else primary["quality"]
    if failed_reviews := sum(result.get("review_failures", 0) for _, result in results):
        merged["review_failures"] = failed_reviews
    return merged


def _analyze_shot(
    client: OllamaClient,
    scene: Scene,
    *,
    context: str,
    content_language: str,
    sample_frames: FrameSampler | None,
    crop_frame: FrameCropper | None,
    decode_rgb: RgbFrameDecoder | None,
    cut_completion: str,
    placement_boundary: bool = False,
    entity_analysis: bool = False,
) -> dict[str, Any]:
    initial_review_failures = client.review_failures
    frames = _scene_frames(scene)
    if not frames:
        return {
            "summary": text(
                content_language,
                "vlm.no_frames",
                id=scene.id,
                start=scene.start,
                end=scene.end,
            ),
            "place": text(content_language, "vlm.unknown"),
            "subjects": [],
            "actions": [],
            "details": [],
            "mood": "",
            "narration_hint": "",
            "quality": {
                "code": "vlm.no_frames",
                "params": {"scene": scene.id},
                "severity": "warning",
            },
        }

    content: list[dict[str, Any]] = []
    evidence: dict[int, tuple[float, str]] = {}
    # The bounded replay uses excerpt labels. Evidence always uses source PTS.
    origin = scene.start if placement_boundary else 0.0
    for index, frame, timestamp in frames:
        label = f"Frame {index}" if timestamp is None else f"Frame {index} ({timestamp - origin:.3f}s)"
        image = _image_data_uri(frame)
        content.append({"type": "text", "text": label})
        content.append({"type": "image_url", "image_url": {"url": image}})
        if timestamp is not None:
            evidence[index] = timestamp, image
    entities, entity_events = (
        _review_entities(client, scene, evidence, content_language) if entity_analysis and evidence else ([], [])
    )
    if entity_events and crop_frame is not None:
        images = dict(evidence.values())
        _review_small_tools(client, entities, entity_events, images, content_language, crop_frame)
        _review_entity_contacts(client, entities, entity_events, images, content_language, crop_frame)
        if decode_rgb is not None:
            _measure_entity_workpiece_changes(entities, entity_events, images, decode_rgb,
                                              scene=scene, sample_frames=sample_frames, client=client,
                                              crop_frame=crop_frame, language=content_language)
    context_line = ""
    if context:
        context_line = text(content_language, "vlm.context_label", context=context)
    instruction = load_prompt(content_language, "vlm").format(
        n=len(frames), context=context_line, start=scene.start - origin, end=scene.end - origin,
    )
    raw = client.chat(
        [{"role": "user", "content": [*content, {"type": "text", "text": instruction}]}],
        temperature=0.0,
        max_tokens=900,
    )
    LOG.debug("Coarse visual analysis: %s", raw[:4000])
    parsed = _json_from_text(raw)
    quality: dict[str, Any] | None = None
    if not parsed:
        parsed = {
            "summary": raw.strip()[:200]
            or text(content_language, "vlm.analysis_failed")
        }
        quality = {
            "code": "vlm.unparsed",
            "params": {"scene": scene.id},
            "severity": "warning",
        }
    timed_actions = _timed_actions(parsed.get("actions"), evidence, scene)
    cut_candidates = [
        action for action in timed_actions
        if "onset" in action or "completion" in action or asserts_cut(action["text"])
    ]
    timed_actions = [action for action in timed_actions if action not in cut_candidates]
    summary = str(parsed.get("summary") or "").strip()
    hint = str(parsed.get("narration_hint") or "").strip()
    mood = str(parsed.get("mood") or "").strip()
    place = str(parsed.get("place") or text(content_language, "vlm.unknown")).strip()
    subjects = [value for value in _as_list(parsed.get("subjects")) if not asserts_cut(value)]
    details = [value for value in _as_list(parsed.get("details")) if not asserts_cut(value)]
    tracking = parsed.get("tracking")
    coarse = _frame_rows(tracking.get("observations")) if isinstance(tracking, dict) else {}
    if isinstance(tracking, dict) and type(anchor := tracking.get("anchor_frame")) is int:
        coarse[anchor] = {"box": tracking.get("anchor_box"), "state": "visible"}
    positions = sorted((evidence[i][0], box) for i, row in coarse.items() if i in evidence
                       and row.get("state") == "visible" and (box := _target_box(row.get("box"))) is not None)
    confirmed_cuts: list[TimedAction] = []
    cut_reviews: list[TimedAction] = []
    by_anchor = {max(2, action["from_frame"]): action for action in reversed(cut_candidates)}
    anchors = sorted(by_anchor) or ([2] if asserts_cut(summary) else [])
    if sample_frames is not None and decode_rgb is not None:
        clearance_candidates = [
            action for action in cut_candidates if cut_completion == "blade_clear"
            or (cut_completion == "auto" and action.get("completion") != "piece_separated")
        ]
        if len(evidence) >= 3 and clearance_candidates:
            scanned = _scan_cut_passes(client, scene, evidence, clearance_candidates, content_language,
                                       sample_frames, decode_rgb)
            confirmed_cuts = [action for action in scanned if "cut_evidence" in action]
            cut_reviews = [action for action in scanned if "cut_review" in action]
        for anchor in anchors:
            completion = by_anchor.get(anchor, {}).get("completion") if cut_completion == "auto" else cut_completion
            if completion != "piece_separated" and anchor in evidence and any(
                start <= evidence[anchor][0] <= end for start, end in map(action_source_range, confirmed_cuts)
            ):
                continue
            confirmed = _confirm_cut(client, scene, evidence, anchor, content_language,
                                     sample_frames, decode_rgb)
            if confirmed is None and anchor in by_anchor:
                confirmed = _confirm_contour_cut(
                    client, scene, evidence, anchor, positions, sample_frames, decode_rgb, content_language,
                    outline=completion != "blade_clear",
                )
                if confirmed is None and by_anchor[anchor]["from_frame"] == min(evidence):
                    confirmed = _confirm_cut(client, scene, evidence, min(evidence), content_language,
                                             sample_frames, decode_rgb, ongoing=True)
            if confirmed is None or any(
                confirmed["start"] < prior["end"] and prior["start"] < confirmed["end"] for prior in confirmed_cuts
            ):
                continue
            if completion == "blade_clear":
                confirmed["completion"] = "blade_clear"
            elif completion == "piece_separated":
                confirmed["completion"] = "piece_separated"
            confirmed_cuts.append(confirmed)
        confirmed_cuts.sort(key=lambda action: (action["start"], action["end"]))
        _complete_confirmed_cuts(client, scene, confirmed_cuts, evidence, positions, sample_frames,
                                 crop_frame, decode_rgb, content_language)
    timed_actions.extend(confirmed_cuts)
    if confirmed_cuts:
        confirmed = confirmed_cuts[0]
        proof = confirmed["cut_evidence"]
        anchor = min(evidence, key=lambda number: abs(evidence[number][0] - proof["after"]))
        summary = confirmed["text"]
        visibility: SubjectVisibility | None = {
            "target": confirmed["subject"], "anchor_frame": anchor,
            "observations": [{"frame": anchor, "time": evidence[anchor][0], "state": "visible"}],
            "short_track": [
                {"time": proof["before"], "state": "visible", "box": proof["workpiece_before"]},
                {"time": proof["after"], "state": "visible", "box": proof["workpiece_after"]},
            ],
        }
    else:
        visibility = _subject_visibility(client, tracking, evidence, content, content_language, crop_frame)
        if asserts_cut(summary):
            summary = text(content_language, "vlm.unconfirmed_cut_view")
    if visibility is not None and not confirmed_cuts and sample_frames is not None:
        if crop_frame is not None and isinstance(tracking, dict) and _target_box(tracking.get("anchor_box")):
            fixed = decode_rgb is not None and _refine_fixed_landmark(
                client, scene, visibility, evidence, sample_frames, content_language,
                tracking=tracking, crop_frame=crop_frame, decode_rgb=decode_rgb,
            )
            if not fixed:
                _refine_occlusion(client, scene, visibility, evidence, sample_frames, content_language,
                                  tracking=tracking, crop_frame=crop_frame)
        visible = {
            row["frame"] for row in visibility["observations"] if row["state"] in {"visible", "reappeared"}
        }
        target = visibility["target"]
        eligible = [
            action for action in timed_actions
            if action.get("subject") == target
            and action_visibility_gap(action, visibility) is None
            and all(frame in visible for frame in range(action["from_frame"], action["to_frame"] + 1))
        ]
        lift = next((action for action in timed_actions if asserts_lift(action["text"])), None)
        picked_up = None
        if lift is not None and crop_frame is not None and decode_rgb is not None:
            picked_up = _recover_lift(
                client, scene, lift, visibility, evidence, coarse, sample_frames, crop_frame, decode_rgb, content_language,
            )
            if picked_up is not None:
                timed_actions.remove(lift)
                timed_actions.append(picked_up)
                if asserts_lift(summary):
                    summary = picked_up["text"]
        if decode_rgb is not None:
            _refine_frame_exit(client, scene, visibility, evidence, coarse, sample_frames, decode_rgb,
                               content_language, lift=picked_up, crop_frame=crop_frame)
        ordinary = next((action for action in timed_actions if asserts_placement(action["text"])), None)
        placement_candidates = [ordinary] if ordinary is not None else cut_candidates if not eligible else []
        placement = None
        if placement_candidates and crop_frame is not None and decode_rgb is not None:
            placement = _recover_placement(
                client, scene, visibility, placement_candidates, coarse, sample_frames, crop_frame, decode_rgb,
                content_language, ordinary=ordinary is not None,
                terminal_images={index: image for index, (_, image) in evidence.items()} if placement_boundary else None,
            )
            if placement is not None:
                if ordinary is not None:
                    timed_actions.remove(ordinary)
                timed_actions.append(placement)
                if asserts_cut(str(parsed.get("summary") or "")):
                    summary = placement["text"]
        release = None
        if placement is None and decode_rgb is not None:
            candidate = next((action for action in timed_actions if asserts_supported_release(action["text"])), ordinary)
            if candidate is not None:
                release = _recover_supported_release(
                    client, scene, candidate, visibility, evidence, coarse, sample_frames, decode_rgb,
                    content_language, crop_frame,
                )
                if release is not None:
                    timed_actions.remove(candidate)
                    timed_actions.append(release)
                    if asserts_placement(summary) or asserts_supported_release(summary):
                        summary = release["text"]
        unconfirmed = [action for action in eligible if action in timed_actions and not asserts_lift(action["text"])]
        if placement is None and release is None and unconfirmed:
            action = unconfirmed[0]
            positions = [(evidence[number][0], box) for number in range(action["from_frame"], action["to_frame"] + 1)
                         if (box := _target_box(coarse.get(number, {}).get("box"))) is not None]
            _refine_action(client, scene, action, sample_frames, content_language,
                           positions=positions, crop_frame=crop_frame, decode_rgb=decode_rgb)
        elif not timed_actions and not cut_candidates and crop_frame is not None and decode_rgb is not None:
            recovered = _recover_subject_motion(
                client, scene, visibility, evidence, coarse, sample_frames, crop_frame, decode_rgb, content_language,
            )
            if recovered is not None:
                timed_actions.append(recovered)
    if visibility is not None:
        anchor_description, visibility_facts = _visibility_description(visibility, content_language)
        if not timed_actions and sample_frames is not None and decode_rgb is not None and any(
            asserts_target_motion(value, visibility["target"]) for value in (summary, hint, *details, *subjects)
        ):
            camera = _review_camera_only_motion(scene, visibility, evidence, coarse, sample_frames, decode_rgb)
            if camera is not None:
                visibility["camera_only_motion"] = camera
                LOG.info("Measured camera-only motion in scene %d at %.3f–%.3f s", scene.id,
                         camera["before"], camera["after"])
        if visibility_conflicts(summary, visibility):
            summary = visibility_facts[0] if visibility_facts else anchor_description
        elif subject_claim_conflicts(summary, visibility):
            summary = anchor_description
        details = list(dict.fromkeys(
            [value for value in details if not subject_claim_conflicts(value, visibility)]
            + [value for value in visibility_facts if value != summary]
        ))
        subjects = [value for value in subjects if not subject_claim_conflicts(value, visibility)]
        timed_actions = [action for action in timed_actions if not subject_claim_conflicts(action["text"], visibility)]
        if subject_claim_conflicts(hint, visibility):
            hint = ""
        for action in timed_actions:
            if gap := action_visibility_gap(action, visibility):
                action["visibility_gap"] = gap
    if not any(action.get("supported_release_evidence") and "visibility_gap" not in action for action in timed_actions):
        if asserts_supported_release(summary):
            summary = _visibility_description(visibility, content_language)[0] if visibility is not None else ""
        details = [line for line in details if not asserts_supported_release(line)]
        if asserts_supported_release(hint):
            hint = ""
    timed_actions.extend(review for review in cut_reviews if not any(
        review["start"] < action["end"] and action["start"] < review["end"] for action in confirmed_cuts
    ))
    timed_actions.sort(key=lambda action: (action["start"], action["end"]))
    proposals = parsed.get("frame_facts")
    candidates = [item for item in proposals if isinstance(item, dict)] if isinstance(proposals, list) else []
    state_claims = {_evidence_text(item.get("text")).casefold().rstrip(".。!?！？") for item in candidates} - {""}

    def needs_frame_evidence(value: str) -> bool:
        return value.casefold().rstrip(".。!?！？") in state_claims or asserts_visual_count(value)

    frame_facts = _verified_frame_facts(client, candidates, scene, evidence, content_language)
    if not timed_actions and sample_frames is not None:
        if not cut_candidates and (visibility is not None or _deep_action_phases_enabled()):
            timed_actions = _recover_action_phases(client, scene, entities, entity_events, visibility,
                                                  sample_frames, crop_frame, content_language, evidence=evidence)
        if not frame_facts and visibility is not None:
            frame_facts = _review_key_action_pose(client, scene, entities, entity_events, visibility,
                                                 sample_frames, content_language)
    result: dict[str, Any] = {
        "summary": "" if needs_frame_evidence(summary) else summary,
        "place": "" if asserts_cut(place) or needs_frame_evidence(place) else place,
        "subjects": [value for value in subjects if not needs_frame_evidence(value)],
        "actions": [action["text"] for action in timed_actions
                    if action.get("text") and not {"visibility_gap", "cut_review"} & action.keys()
                    and (not asserts_supported_release(action["text"]) or action.get("supported_release_evidence"))],
        "timed_actions": timed_actions,
        "frame_facts": [fact for fact in frame_facts if not subject_claim_conflicts(fact["text"], visibility)],
        "details": [value for value in details if not needs_frame_evidence(value)],
        "mood": "" if asserts_cut(mood) or needs_frame_evidence(mood) else mood,
        "narration_hint": "" if asserts_cut(hint) or needs_frame_evidence(hint) else hint,
        "raw": raw[:1000],
    }
    if quality is not None:
        result["quality"] = quality
    if visibility is not None:
        result["visibility"] = visibility
    if entities:
        result["entities"] = entities
    if entity_events:
        result["entity_event_candidates"] = entity_events
    if failed_reviews := client.review_failures - initial_review_failures:
        result["review_failures"] = failed_reviews
    return result


def settings_key(
    *,
    content_language: str,
    model: str,
    max_width: int,
    frame_dedup: float,
    context: str,
    base_url: str = "http://localhost:11434",
    refinement_source: str = "",
    local_crops: bool = False,
    local_sampling: bool = False,
    blade_geometry: bool = False,
    cut_completion: str = "auto",
    entity_analysis: bool = False,
    analysis_mode: str = "action",
) -> str:
    """Fingerprint the endpoint, prompt, and options for VLM analysis."""
    try:
        url = urlsplit(base_url.rstrip("/"))
    except ValueError:
        # Let the request path report a bad endpoint without persisting the raw URL.
        endpoint = ("", sha1_text(base_url), "")
    else:
        endpoint = (url.scheme, url.netloc.rsplit("@", 1)[-1].lower(), url.path)
    if analysis_mode == "overview":
        return sha1_text(json.dumps(["overview-1", endpoint, content_language, model, max_width, frame_dedup,
                                     context, load_prompt(content_language, "vlm_overview")], ensure_ascii=False))
    if analysis_mode == "travel":
        travel_settings = {
            "endpoint": endpoint,
            "language": content_language,
            "model": model,
            "analysis_mode": "travel",
            "travel_prompt": load_prompt(content_language, "vlm_travel"),
            "travel_arc_prompt": load_prompt(content_language, "vlm_travel_arc"),
            "max_width": max_width,
            "frame_dedup": frame_dedup,
            "context": context,
        }
        return sha1_text(json.dumps(travel_settings, sort_keys=True, ensure_ascii=False))
    settings = {
        "endpoint": endpoint,
        "language": content_language,
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "prompt": load_prompt(content_language, "vlm"),
        "frame_fact_prompt": load_prompt(content_language, "vlm_frame_fact"),
        "entity_prompt": load_prompt(content_language, "vlm_entities") if entity_analysis else None,
        "entity_localization_prompt": load_prompt(content_language, "vlm_locate_entity") if entity_analysis else None,
        "entity_contact_prompt": load_prompt(content_language, "vlm_tool_contact") if entity_analysis else None,
        "workpiece_witness_prompt": load_prompt(content_language, "vlm_workpiece_witnesses") if entity_analysis else None,
        "action_review_prompts": [load_prompt(content_language, name) for name in (
            "vlm_key_pose", "vlm_key_pose_verify", "vlm_action_phase", "vlm_action_phase_state",
            "vlm_action_phase_contact", "vlm_action_phase_claim", "vlm_action_phase_verify",
        )] if entity_analysis else None,
        "action_review_wording": [text(content_language, f"vlm.{key}") for key in (
            "phase_narration", "phase_contact_witnesses", "phase_touching", "phase_separated", "phase_required_contact",
        )] if entity_analysis else None,
        "visual_count_claims": [load_prompt(language, "visual_count_claims") for language in SUPPORTED_LANGUAGES],
        "visibility_prompt": load_prompt(content_language, "vlm_visibility"),
        "motion_identity_prompt": load_prompt(content_language, "vlm_motion_identity"),
        "confirmed_motion_text": text(content_language, "vlm.confirmed_motion"),
        "placement_prompt": load_prompt(content_language, "vlm_placement"),
        "lift_anchor_prompt": load_prompt(content_language, "vlm_lift_anchor"),
        "lift_review_prompt": load_prompt(content_language, "vlm_lift_review"),
        "lift_edge_prompt": load_prompt(content_language, "vlm_lift_edge"),
        "lift_claims": [load_prompt(language, "lift_claims") for language in SUPPORTED_LANGUAGES],
        "confirmed_lift_text": text(content_language, "vlm.confirmed_lift"),
        "placement_claims": [load_prompt(language, "placement_claims") for language in SUPPORTED_LANGUAGES],
        "placement_transitions": [load_prompt(language, "placement_transition_claims") for language in SUPPORTED_LANGUAGES],
        "confirmed_placement_text": text(content_language, "vlm.confirmed_placement"),
        "supported_release_prompt": load_prompt(content_language, "vlm_supported_release"),
        "supported_release_clear_prompt": load_prompt(content_language, "vlm_supported_release_clear"),
        "supported_release_claims": [load_prompt(language, "supported_release_claims") for language in SUPPORTED_LANGUAGES],
        "supported_release_text": text(content_language, "vlm.confirmed_supported_release"),
        "local_visibility_prompt": load_prompt(content_language, "vlm_subject_identity"),
        "blocker_prompt": load_prompt(content_language, "vlm_local_visibility"),
        "short_track_prompt": load_prompt(content_language, "vlm_short_track"),
        "landmark_blocker_prompt": load_prompt(content_language, "vlm_landmark_blocker"),
        "track_reanchor_prompt": load_prompt(content_language, "vlm_track_reanchor"),
        "track_blocker_prompt": load_prompt(content_language, "vlm_track_blocker"),
        "track_foreground_prompt": load_prompt(content_language, "vlm_track_foreground"),
        "track_direction": [text(content_language, "vlm.track_left"), text(content_language, "vlm.track_right")],
        "aligned_crops": text(content_language, "vlm.aligned_crops"),
        "boundary_prompt": load_prompt(content_language, "vlm_boundaries"),
        "onset_prompt": load_prompt(content_language, "vlm_action_onset"),
        "general_boundary_prompt": load_prompt(content_language, "vlm_general_boundaries"),
        "general_onset_prompt": load_prompt(content_language, "vlm_general_onset"),
        "blade_clearance_prompt": load_prompt(content_language, "vlm_blade_clearance"),
        "blade_contact_prompt": load_prompt(content_language, "vlm_blade_contact"),
        "blade_pass_prompt": load_prompt(content_language, "vlm_blade_pass"),
        "cut_reseed_prompt": load_prompt(content_language, "vlm_cut_reseed"),
        "cut_motion_review_text": text(content_language, "vlm.cut_motion_review"),
        "cut_entry_prompt": load_prompt(content_language, "vlm_cut_entry"),
        "cut_progress_prompt": load_prompt(content_language, "vlm_cut_progress"),
        "cut_ongoing_prompt": load_prompt(content_language, "vlm_cut_ongoing"),
        "cut_claims": [load_prompt(lang, "cut_claims") for lang in SUPPORTED_LANGUAGES],
        "unbroken_visibility_claims": [load_prompt(lang, "unbroken_visibility_claims") for lang in SUPPORTED_LANGUAGES],
        "target_motion_claims": [load_prompt(lang, "target_motion_claims") for lang in SUPPORTED_LANGUAGES],
        "target_return_claims": [load_prompt(lang, "target_return_claims") for lang in SUPPORTED_LANGUAGES],
        "visibility_descriptions": [text(content_language, key) for key in (
            "vlm.visibility_anchor", "vlm.visibility_blocked", "vlm.visibility_returned",
        )],
        "piece_separation_prompt": load_prompt(content_language, "vlm_piece_separation"),
        "piece_separation_ongoing_prompt": load_prompt(content_language, "vlm_piece_separation_ongoing"),
        "piece_release_prompt": load_prompt(content_language, "vlm_piece_release"),
        "piece_detail_prompt": load_prompt(content_language, "vlm_piece_detail"),
        "blade_clear_milestone": text(content_language, "vlm.blade_clear_milestone"),
        "slice_milestone": text(content_language, "vlm.slice_milestone"),
        "refinement_source": refinement_source,
        "local_crops": local_crops,
        "local_sampling": local_sampling,
        "blade_geometry": blade_geometry,
        "cut_completion": cut_completion,
        "max_width": max_width,
        "frame_dedup": frame_dedup,
        "context": context,
    }
    return sha1_text(json.dumps(settings, sort_keys=True))


def _scene_key(scene: Scene) -> str | None:
    # Frame numbers, timestamps, and bytes affect the request. Paths vary by job.
    try:
        frames = [(index, timestamp, sha1_file(frame)) for index, frame, timestamp in _scene_frames(scene)]
    except OSError:
        return None
    return sha1_text(json.dumps([scene.id, scene.start, scene.end, scene.shot_spans, frames]))


def _successful_result(value: Any) -> bool:
    return isinstance(value, dict) and bool(value) and not (value.get("quality") or value.get("review_failures"))


def _load_scene_cache(path: Path | None, key: str) -> dict[str, dict[str, Any]]:
    cache = read_json(path, {}) if path is not None else {}
    if not isinstance(cache, dict) or cache.get("settings") != key:
        return {}
    scenes = cache.get("scenes")
    if not isinstance(scenes, dict):
        return {}
    return {scene_key: result for scene_key, result in scenes.items() if _successful_result(result)}


def _save_scene_cache(path: Path, key: str, scenes: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(path, {"settings": key, "scenes": scenes})


def _is_analysis_boundary(left: Scene, right: Scene) -> bool:
    return left.end == right.start and left.source_end_kind == right.source_start_kind == "analysis_window"


def _entity_boundary_span(left: Scene, right: Scene) -> tuple[Scene, float, float] | None:
    if not (left.entities and right.entities and left.frame_times and right.frame_times
            and (left.entity_event_candidates or right.entity_event_candidates) and _is_analysis_boundary(left, right)):
        return None
    before, after = max(left.frame_times), min(right.frame_times)
    if not (left.start <= before < left.end <= after < right.end and .08 <= after - before <= .72):
        return None
    end = min(right.end, round(after + .001, 3))
    probe = Scene(right.id, before, end, picture_changes=left.picture_changes + right.picture_changes)
    return (probe, before, after) if probe.shot_spans == [(before, end)] else None


def _review_entity_boundary(
    client: OllamaClient, left: Scene, right: Scene, span: tuple[Scene, float, float], *,
    sample_frames: FrameSampler, crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder, language: str,
) -> dict[str, EntityContinuity]:
    probe, before, after = span
    steps = max(3, math.ceil((after - before) / .04))
    requests = [round(before + index * (after - before) / steps, 3) for index in range(steps + 1)]
    samples = sorted(dict(sample_frames(probe, requests)).items())
    if (len(samples) < 4 or samples[0][0] != before or samples[-1][0] != after
            or any(current - prior > .085 for ((prior, _), (current, _)) in pairwise(samples))):
        return {}
    frames = [decode_rgb(data) for _, data in samples]
    if any(frame is None for frame in frames):
        return {}
    pictures = [frame for frame in frames if frame is not None]

    def positions(scene: Scene, time: float) -> list[tuple[SceneEntity, Box]]:
        return [(entity, row.get("localization", row)["box"]) for entity in scene.entities
                for row in entity["observations"] if row["time"] == time]

    right_positions = positions(right, after)
    candidates: dict[str, list[tuple[SceneEntity, Box, Box, Box, bool]]] = {}
    for entity, box in positions(left, before):
        if (tracked := track_entity_box(pictures, box)) is None:
            continue
        matches = [(item, target) for item, target in right_positions
                   if item["kind"] == entity["kind"] and _boxes_agree(tracked, target)]
        for item, target in matches:
            candidates.setdefault(item["id"], []).append((entity, box, tracked, target, len(matches) == 1))

    participants = {part["entity_id"] for scene in (left, right) for event in scene.entity_event_candidates
                    for part in event["participants"]}
    evidence: dict[str, EntityContinuity] = {}
    reviews = 0
    original, following = (_jpeg_data_uri(samples[index][1]) for index in (0, -1))
    for entity_id, possible in candidates.items():
        if len(possible) != 1:
            continue
        entity, before_box, tracked_box, after_box, unique = possible[0]
        if not unique or (entity["id"] not in participants and entity_id not in participants):
            continue
        if reviews == 4:
            break
        reviews += 1
        views = [_local_image(image, _context_box(box, (18, 18)), crop_frame)
                 for image, box in ((original, before_box), (following, after_box))]
        if reason := _same_subject_evidence(client, views, entity["label"], language):
            evidence[entity_id] = {"entity_id": entity["id"], "before": before, "after": after,
                                   "before_box": before_box, "tracked_box": tracked_box, "evidence": reason}
    return evidence


def _placement_boundary_anchors(
    prior: SubjectVisibility, current: SubjectVisibility, low: float, edge: float, high: float,
) -> PlacementAnchors | None:
    def anchor(track: SubjectVisibility, start: float, stop: float) -> tuple[float, Box] | None:
        box = _target_box(track.get("anchor_box"))
        if box is None:
            return None
        return next(((row["time"], box) for row in track["observations"]
                     if row["frame"] == track["anchor_frame"] and row["state"] == "visible"
                     and start <= row["time"] < stop), None)

    before, after = anchor(prior, low, edge), anchor(current, edge, high)
    if before is None or after is None:
        return None
    first, last = before[1], after[1]
    width = min(first[2] - first[0], last[2] - last[0])
    height = min(first[3] - first[1], last[3] - last[1])
    overlap = min(first[2], last[2]) - max(first[0], last[0])
    downward = (last[1] + last[3] - first[1] - first[3]) / 2
    if overlap >= .5 * width and downward >= .12 * height:
        return before, after
    return None


def _placement_boundary_scene(left: Scene, right: Scene) -> tuple[Scene, PlacementAnchors | None] | None:
    edge = left.end
    if not _is_analysis_boundary(left, right):
        return None
    if left.visibility is None or right.visibility is None:
        return None
    if left.visibility["target"].casefold() != right.visibility["target"].casefold():
        return None
    low, high = max(left.start, round(edge - .88, 3)), min(right.end, round(edge + 1.08, 3))
    if edge - low < .25 or high - edge < .4:
        return None
    if not all(any(low <= row["time"] < high and row["state"] in {"visible", "reappeared"}
                   for row in track["observations"]) for track in (left.visibility, right.visibility)):
        return None
    probe = Scene(left.id, low, high, picture_changes=left.picture_changes + right.picture_changes)
    if probe.shot_spans != [(low, high)]:
        return None
    if any(asserts_placement(value) for scene in (left, right)
           for value in (scene.summary, scene.hint, *scene.actions)):
        return probe, None
    anchors = _placement_boundary_anchors(left.visibility, right.visibility, low, edge, high)
    return (probe, anchors) if anchors is not None else None


def _review_placement_boundary(
    client: OllamaClient, probe: Scene, edge: float, *, context: str, content_language: str,
    sample_frames: FrameSampler, crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder,
    cut_completion: str, anchors: PlacementAnchors | None = None, target: str = "",
) -> dict[str, Any]:
    if anchors is not None:
        observations: list[VisibilityObservation] = [
            {"frame": index, "time": when, "state": "visible"} for index, (when, _) in enumerate(anchors, 1)
        ]
        track: SubjectVisibility = {"target": target, "anchor_frame": 1, "observations": observations}
        candidate: TimedAction = {"text": "", "start": probe.start, "end": probe.end, "from_frame": 1, "to_frame": 2}
        boxes = {index: {"box": box} for index, (_, box) in enumerate(anchors, 1)}
        previous_failures = client.review_failures
        action = _recover_placement(client, probe, track, [candidate], boxes, sample_frames, crop_frame, decode_rgb,
                                    content_language, ordinary=True, boundary_edge=edge)
        return {"placements": [action] if action is not None else [],
                "review_failures": client.review_failures - previous_failures}
    margin = min(.2, probe.duration / 10)
    requested = [round(probe.start + margin, 3), round(probe.end - margin, 3)]
    nearby = [round(time + offset, 3) for time in requested for offset in (0, .025, .050)]
    samples = sorted(dict(sample_frames(probe, nearby)).items())
    frames = []
    for target_pts in requested:
        match = next(((pts, picture) for pts, picture in samples if target_pts <= pts < probe.end), None)
        if match is None:
            return {"placements": []}
        frames.append(match)
    if not probe.start <= frames[0][0] < edge <= frames[1][0] < probe.end:
        return {"placements": []}
    with TemporaryDirectory(prefix="reachreel-placement-boundary-") as directory:
        for index, (pts, picture) in enumerate(frames):
            frame_path = Path(directory) / f"{index}.jpg"
            frame_path.write_bytes(picture)
            probe.frames.append(str(frame_path))
            probe.frame_times.append(pts)
        result = _analyze_shot(client, probe, context=context, content_language=content_language,
                               sample_frames=sample_frames, crop_frame=crop_frame, decode_rgb=decode_rgb,
                               cut_completion=cut_completion, placement_boundary=True)
    if result.get("quality"):
        return result
    _apply(probe, result)
    placement_result = {"placements": [
        action for action in probe.confirmed_actions if (placement := action.get("placement_evidence"))
        and probe.start <= action["start"] < edge <= placement["rest_confirmed_at"] < probe.end
    ]}
    if failed_reviews := result.get("review_failures"):
        placement_result["review_failures"] = failed_reviews
    return placement_result


def _keep_boundary_placements(left: Scene, right: Scene, placements: list[TimedAction]) -> None:
    left_frames = [(number, pts) for number, _, pts in _scene_frames(left) if pts is not None]
    if not left_frames:
        return
    for candidate in placements:
        if any(action.get("placement_evidence") and action["start"] < candidate["end"]
               and candidate["start"] < action["end"] for scene in (left, right)
               for action in scene.confirmed_actions):
            continue
        # The motion begins in the left window. Frame ordinals there identify
        # its local representative; the measured evidence uses source PTS.
        number = min(left_frames, key=lambda frame: abs(frame[1] - candidate["start"]))[0]
        action: TimedAction = {**candidate, "from_frame": number, "to_frame": number,
                               "placement_evidence": {**candidate["placement_evidence"], "analysis_window": left.end}}
        first, last = action_source_range(action)
        proof: TimedAction = {**action, "start": first, "end": last}
        if action_visibility_gap(proof, left.visibility) or action_visibility_gap(proof, right.visibility):
            continue
        left.timed_actions = sorted([*left.timed_actions, action], key=lambda item: (item["start"], item["end"]))
        left.actions = list(dict.fromkeys([*left.actions, action["text"]]))
        LOG.info("Retained placement across analysis windows %d and %d at %.3f s", left.id, right.id, left.end)


def _frame_return_seed(left: Scene, right: Scene) -> tuple[FrameExitEvidence, float] | None:
    if not _is_analysis_boundary(left, right):
        return None
    prior, current = left.visibility, right.visibility
    if prior is None or current is None:
        return None
    if prior["target"].casefold() != current["target"].casefold() and "anchor_box" not in current:
        return None
    departure = prior.get("frame_exit")
    if departure is None or not left.start <= departure["anchor"] < departure["clear_at"] < left.end:
        return None
    if any(row["time"] >= departure["after"] and row["state"] != "tracking_lost"
           for row in (*prior["observations"], *prior.get("short_track", []))):
        return None
    observations = [*current["observations"], *current.get("short_track", [])]
    first = min((row["time"] for row in observations if row["state"] in ("visible", "reappeared")), default=right.end)
    if not right.start + .44 <= first < right.end:
        return None
    if any(row["time"] <= first and row["state"] == "occluded" for row in observations):
        return None
    probe = Scene(right.id, departure["anchor"], right.end, picture_changes=left.picture_changes + right.picture_changes)
    if probe.shot_spans != [(probe.start, probe.end)]:
        return None
    return departure, first


def _review_frame_return(
    client: OllamaClient, left: Scene, right: Scene, departure: FrameExitEvidence, first: float, *,
    sample_frames: FrameSampler, crop_frame: FrameCropper, decode_rgb: RgbFrameDecoder, language: str,
) -> FrameReturnEvidence | None:
    prior, current = left.visibility, right.visibility
    if prior is None or current is None:
        return None
    # The later sighting bounds the search. Its sparse frame is not the return time.
    after, clear_at = departure["after"], departure["clear_at"]
    clear_steps = max(1, math.ceil((clear_at - after) / .02))
    reference_times = [departure["anchor"], *(after + step * (clear_at - after) / clear_steps
                                                for step in range(clear_steps + 1))]
    reference = dict(sample_frames(left, [round(time - .00049, 6) for time in reference_times]))
    original = reference.get(departure["anchor"])
    if original is None or (anchor := decode_rgb(original)) is None:
        return None
    cleared = [rgb for time, data in sorted(reference.items()) if after <= time <= clear_at
               and (rgb := decode_rgb(data)) is not None]
    low = max(right.start, first - 1.76)
    requested = [round(first - step * .04 - .00049, 6) for step in range(44, -1, -1)
                 if first - step * .04 >= low - .0001]
    later = dict(sample_frames(right, requested))
    frames = [(time, rgb) for time, data in sorted(later.items()) if low - .001 <= time <= first
              and (rgb := decode_rgb(data)) is not None]
    arrival = measure_frame_return(anchor, cleared, frames, departure["anchor_box"], departure["edge"])
    if arrival is None:
        return None
    track_anchor_at = None
    if prior["target"].casefold() != current["target"].casefold():
        anchor_box = current.get("anchor_box")
        anchor_time = next((row["time"] for row in current["observations"]
                            if row["frame"] == current["anchor_frame"] and row["state"] == "visible"), None)
        if anchor_box is None or anchor_time is None or not first <= anchor_time < right.end:
            return None
        if anchor_time - arrival["verified_at"] > .651:
            return None
        track_frames = frames
        if anchor_time > first:
            steps = math.ceil((anchor_time - first) / .04)
            requests = [round(anchor_time - step * .04 - .00049, 6) for step in range(steps - 1, -1, -1)]
            extension = sample_frames(right, requests)
            track_frames = [*frames, *((time, rgb) for time, data in sorted(dict(extension).items())
                                       if first < time <= anchor_time and (rgb := decode_rgb(data)) is not None)]
        if not matches_frame_return_anchor(track_frames, arrival, departure["edge"], time=anchor_time, box=anchor_box):
            return None
        track_anchor_at = anchor_time
    reference_view = _local_image(_jpeg_data_uri(original), _context_box(departure["anchor_box"], (35, 35)), crop_frame)

    def review(time: float, box: Box) -> str:
        view = _local_image(_jpeg_data_uri(later[time]), _context_box(box, (35, 35)), crop_frame)
        return _same_subject_evidence(client, [reference_view, view], current["target"], language)

    reason = review(arrival["verified_at"], arrival["verified_box"])
    if not reason:
        return None
    proof: FrameReturnEvidence = {
        **arrival, "edge": departure["edge"], "exit_scene": left.id, "exit_anchor": departure["anchor"],
        "exit_clear_at": clear_at, "evidence": reason,
    }
    if track_anchor_at is not None:
        proof["track_anchor_at"] = track_anchor_at
    candidates = earlier_frame_return_identity(frames, arrival, departure["edge"])
    if candidates:
        earliest = candidates[0]
        fallback = next((row for row in candidates if row[0] - earliest[0] >= .079), candidates[-1])
        for timestamp, box in dict.fromkeys((earliest, fallback)):
            if timestamp != arrival["verified_at"] and (earlier := review(timestamp, box)):
                proof.update(verified_at=timestamp, verified_box=box, identity_anchor_at=arrival["verified_at"], evidence=earlier)
                break
    return proof


def analyze_scenes(
    scenes: list[Scene],
    *,
    base_url: str,
    model: str,
    workers: int = 2,
    cache_path: Path | None = None,
    shared_cache_path: Path | None = None,
    max_width: int = 768,
    force: bool = False,
    context: str = "",
    content_language: str = "zh",
    frame_dedup: float = 0.0,
    sample_frames: FrameSampler | None = None,
    refinement_source: str = "",
    crop_frame: FrameCropper | None = None,
    decode_rgb: RgbFrameDecoder | None = None,
    cut_completion: str = "auto",
    entity_analysis: bool = False,
    analysis_mode: str = "action",
    audio_context: str = "",
    continuous_take: bool = False,
    travel_arc_out: dict[str, Any] | None = None,
    report: Callable[[str], None] | None = None,
) -> list[QualityFlag]:
    if report is None:
        report = partial(LOG.info, "%s")
    is_travel = analysis_mode == "travel"
    settings_key_value = settings_key(
        content_language=content_language,
        model=model,
        max_width=max_width,
        frame_dedup=frame_dedup,
        context=context,
        base_url=base_url,
        refinement_source=refinement_source,
        local_crops=crop_frame is not None,
        local_sampling=sample_frames is not None,
        blade_geometry=decode_rgb is not None,
        cut_completion=cut_completion,
        entity_analysis=entity_analysis and not is_travel,
        analysis_mode=analysis_mode,
    )
    scene_cache = {} if force else _load_scene_cache(cache_path, settings_key_value)
    shared_cache = {} if force else _load_scene_cache(shared_cache_path, settings_key_value)

    results: list[dict[str, Any]] = [{} for _ in scenes]
    pending: list[tuple[int, str | None]] = []
    keys = [_scene_key(scene) for scene in scenes]
    travel_arc_key: str | None = None
    if is_travel and continuous_take and 2 <= len(scenes) <= _MAX_TRAVEL_ARC_SCENES and all(keys):
        travel_arc_key = "travel-arc-v1:" + sha1_text(
            json.dumps(
                {
                    "keys": keys,
                    "analysis_mode": analysis_mode,
                    "audio_context": audio_context,
                },
                sort_keys=True,
                ensure_ascii=False,
            )
        )
    for index, (scene, key) in enumerate(zip(scenes, keys, strict=True)):
        if key is not None and (cached := scene_cache.get(key) or shared_cache.get(key)):
            scene_cache[key] = cached
            results[index] = cached
            _apply(scene, cached)
        else:
            pending.append((index, key))

    if travel_arc_key is not None and not pending:
        cached_arc = scene_cache.get(travel_arc_key) or shared_cache.get(travel_arc_key)
        if isinstance(cached_arc, dict) and cached_arc:
            scene_cache[travel_arc_key] = cached_arc
            if travel_arc_out is not None:
                travel_arc_out.clear()
                travel_arc_out.update(cached_arc)

    label = t("progress.scenes")
    total = len(scenes)
    reused = total - len(pending)
    status = count_progress(label, reused, total)
    if reused:
        status = t("progress.reused", message=status, count=reused)
    report(status)
    if (
        pending
        and is_travel
        and continuous_take
        and 2 <= len(scenes) <= _MAX_TRAVEL_ARC_SCENES
        and len(pending) == len(scenes)
    ):
        LOG.info("Analyzing continuous travel take (%d windows) in a single VLM pass...", len(scenes))
        travel_focus = scene_focus_sink()
        if travel_focus:
            travel_focus(scenes[0].id)
        try:
            arc, arc_results = analyze_travel_arc(
                OllamaClient(base_url, model),
                scenes,
                max_width=max_width,
                context=context,
                audio_context=audio_context,
                content_language=content_language,
            )
        except Exception as exc:  # noqa: BLE001 - fall back to per-scene travel analysis
            LOG.warning("Continuous travel arc analysis unavailable; falling back per-scene: %s", exc)
            arc, arc_results = None, None
        finally:
            if travel_focus:
                travel_focus(0)
        if arc is not None and arc_results is not None and len(arc_results) == len(scenes):
            for idx, (scene, res, key) in enumerate(zip(scenes, arc_results, keys, strict=True)):
                results[idx] = res
                if key is not None:
                    scene_cache[key] = res
                _apply(scene, res)
            if travel_arc_key is not None:
                scene_cache[travel_arc_key] = arc
            if travel_arc_out is not None:
                travel_arc_out.clear()
                travel_arc_out.update(arc)
            if cache_path:
                _save_scene_cache(cache_path, settings_key_value, scene_cache)
            report(count_progress(label, total, total))
            pending = []
    if pending:
        LOG.debug("Analyzing %d scenes with the local VLM (%s)", len(pending), model)
        failed = 0
        partial_scenes = 0
        focus = scene_focus_sink()
        focus_lock = Lock()
        active: dict[int, None] = {}

        def run_scene(index: int) -> dict[str, Any]:
            scene = scenes[index]
            if focus:
                with focus_lock:
                    active[scene.id] = None
                    focus(scene.id)
            client = OllamaClient(base_url, model)
            try:
                if analysis_mode == "overview":
                    return _overview_scene(client, scene, max_width=max_width, context=context,
                                           content_language=content_language)
                if is_travel:
                    return analyze_scene_travel(
                        client, scene, max_width=max_width, context=context, content_language=content_language,
                    )
                return analyze_scene(
                    client, scene, max_width=max_width, context=context, content_language=content_language,
                    sample_frames=sample_frames, crop_frame=crop_frame, decode_rgb=decode_rgb,
                    cut_completion=cut_completion, entity_analysis=entity_analysis,
                )
            finally:
                if focus:
                    with focus_lock:
                        current = next(reversed(active))
                        del active[scene.id]
                        if current == scene.id:
                            focus(next(reversed(active), 0))

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {pool.submit(run_scene, index): (index, key) for index, key in pending}
            for completed, future in enumerate(as_completed(futures), start=1):
                index, key = futures[future]
                scene = scenes[index]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("Scene %d analysis failed: %s", scene.id, exc)
                    result = _scene_failure(scene, exc, content_language)
                results[index] = result
                if key is not None and _successful_result(result):
                    scene_cache[key] = result
                _apply(scene, result)
                if quality := result.get("quality"):
                    if quality.get("code") == "vlm.partial_shots":
                        partial_scenes += 1
                    else:
                        failed += 1
                status = count_progress(label, reused + completed, total)
                if failed:
                    status = t("progress.failed", message=status, failed=failed)
                if partial_scenes:
                    status = t("progress.partial", message=status, count=partial_scenes)
                report(t("progress.scene", message=status, id=scene.id))
                LOG.debug("Scene %d: %s", scene.id, (scene.summary or "no description")[:60])
                if cache_path and completed % 3 == 0:
                    _save_scene_cache(cache_path, settings_key_value, scene_cache)
    boundary_review_failures: dict[int, int] = {}
    if analysis_mode == "action" and sample_frames is not None and crop_frame is not None and decode_rgb is not None:
        if total > 1:
            report(t("progress.scene_review"))
        boundary_client = OllamaClient(base_url, model)
        review_boundary = partial(
            _review_placement_boundary, boundary_client, context=context,
            content_language=content_language, sample_frames=sample_frames, crop_frame=crop_frame,
            decode_rgb=decode_rgb, cut_completion=cut_completion,
        )
        for index, (left, right) in enumerate(pairwise(scenes)):
            if not all(map(_successful_result, results[index:index + 2])):
                continue
            first, last = keys[index:index + 2]
            failed_reviews = 0
            if entity_analysis and (span := _entity_boundary_span(left, right)) is not None:
                key = f"entity-boundary-v1:{first}:{last}" if first and last else None
                boundary = (scene_cache.get(key) or shared_cache.get(key)) if key else None
                if boundary is None:
                    before = boundary_client.review_failures
                    try:
                        links = _review_entity_boundary(
                            boundary_client, left, right, span, sample_frames=sample_frames, crop_frame=crop_frame,
                            decode_rgb=decode_rgb, language=content_language,
                        )
                    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
                        LOG.debug("Entity continuity at %.3f s was unavailable: %s", left.end, exc)
                        boundary = {"review_failures": 1}
                    else:
                        boundary = {"entity_links": links, "review_failures": boundary_client.review_failures - before}
                if key is not None and _successful_result(boundary):
                    scene_cache[key] = boundary
                if links := boundary.get("entity_links"):
                    right.entities = [{**entity, "continued_from": links[entity["id"]]} if entity["id"] in links
                                      else entity for entity in right.entities]
                failed_reviews += boundary.get("review_failures", 0)
            if (seed := _frame_return_seed(left, right)) is not None:
                seed_key = sha1_text(json.dumps((seed, right.visibility["target"]), sort_keys=True))
                key = f"frame-return-v3:{first}:{last}:{seed_key}" if first and last else None
                boundary = (scene_cache.get(key) or shared_cache.get(key)) if key else None
                if boundary is None:
                    before = boundary_client.review_failures
                    try:
                        arrival = _review_frame_return(boundary_client, left, right, *seed,
                                                       sample_frames=sample_frames, crop_frame=crop_frame,
                                                       decode_rgb=decode_rgb, language=content_language)
                    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
                        LOG.debug("Frame return review in scene %d was unavailable: %s", right.id, exc)
                        arrival = None
                        boundary = {"review_failures": 1}
                    else:
                        boundary = {"arrival": arrival, "review_failures": boundary_client.review_failures - before}
                if key is not None and _successful_result(boundary):
                    scene_cache[key] = boundary
                if (arrival := boundary.get("arrival")) is not None and right.visibility is not None:
                    right.visibility = {**right.visibility, "frame_return": arrival}
                    _, facts = _visibility_description(right.visibility, content_language)
                    right.details = list(dict.fromkeys([*right.details, *facts]))
                    LOG.info("Measured a frame return in scene %d at %.3f–%.3f s; identity verified at %.3f s",
                             right.id, arrival["before"], arrival["after"], arrival["verified_at"])
                failed_reviews += boundary.get("review_failures", 0)
            if (placement_input := _placement_boundary_scene(left, right)) is not None:
                probe, anchors = placement_input
                key = f"placement-boundary-v3:{first}:{last}" if first and last else None
                boundary = (scene_cache.get(key) or shared_cache.get(key)) if key else None
                if boundary is None:
                    try:
                        boundary = review_boundary(probe, left.end, anchors=anchors,
                                                   target=(left.visibility or {}).get("target", ""))
                    except OllamaError as exc:
                        LOG.warning("Placement review at %.3f s was unavailable: %s", left.end, exc)
                        boundary = {"review_failures": 1}
                    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
                        LOG.debug("Placement review at %.3f s was unavailable: %s", left.end, exc)
                        boundary = {}
                if _successful_result(boundary) and key is not None:
                    scene_cache[key] = boundary
                _keep_boundary_placements(left, right, boundary.get("placements", []))
                failed_reviews += boundary.get("review_failures", 0)
            if failed_reviews:
                for scene_id in (left.id, right.id):
                    boundary_review_failures[scene_id] = boundary_review_failures.get(scene_id, 0) + failed_reviews

    for scene in scenes:
        _verify_interaction_prose(scene, content_language)

    if cache_path:
        _save_scene_cache(cache_path, settings_key_value, scene_cache)
    if shared_cache_path is not None and scene_cache:
        shared = _load_scene_cache(shared_cache_path, settings_key_value)
        combined = shared | scene_cache if force else scene_cache | shared
        if combined != shared:
            _save_scene_cache(shared_cache_path, settings_key_value, combined)
    return _collect_quality(scenes, results, boundary_review_failures)


def _verify_interaction_prose(scene: Scene, language: str) -> None:
    actions = scene.confirmed_actions
    facts = {key: {action["text"] for action in actions if action.get(key)} for _, key in SUPPORT_EVIDENCE}

    def supported(value: str) -> bool:
        return all(not matches(value) or value in facts[key] for matches, key in SUPPORT_EVIDENCE)

    scene.details = [line for line in scene.details if supported(line)]
    scene.actions = [line for line in scene.actions if supported(line)]
    scene.subjects = [line for line in scene.subjects if supported(line)]
    if not supported(scene.hint):
        scene.hint = ""
    if not supported(scene.summary):
        kinds = {key for matches, key in SUPPORT_EVIDENCE if matches(scene.summary)}
        fallback = scene.details[0] if scene.details else ""
        if not fallback and scene.visibility is not None:
            fallback, _ = _visibility_description(scene.visibility, language)
        scene.summary = next((action["text"] for action in actions
                              if any(action.get(key) for key in kinds) and supported(action["text"])), fallback)


def _scene_failure(scene: Scene, exc: Exception, content_language: str) -> dict[str, Any]:
    return {
        "summary": text(content_language, "vlm.scene_failed", id=scene.id),
        "place": text(content_language, "vlm.unknown"),
        "quality": {
            "code": "vlm.scene_failed",
            "params": {"scene": scene.id, "error": str(exc)[:200]},
            "severity": "warning",
        },
    }


def _collect_quality(
    scenes: list[Scene], results: list[dict[str, Any]], boundary_review_failures: dict[int, int],
) -> list[QualityFlag]:
    flags: list[QualityFlag] = []
    for scene, result in zip(scenes, results, strict=True):
        failed_reviews = result.get("review_failures", 0) + boundary_review_failures.get(scene.id, 0)
        if failed_reviews:
            flags.append(QualityFlag("vlm.review_incomplete", {"scene": scene.id, "count": failed_reviews}))
        quality = result.get("quality")
        if not isinstance(quality, dict) or not quality.get("code"):
            continue
        params = quality.get("params")
        flags.append(
            QualityFlag(
                code=str(quality["code"]),
                params=params if isinstance(params, dict) else {},
                severity=str(quality.get("severity") or "warning"),
            )
        )
    return flags


def _apply(scene: Scene, result: dict[str, Any]) -> None:
    scene.summary = str(result.get("summary") or "")
    scene.place = str(result.get("place") or "")
    scene.details = _as_list(result.get("details"))
    scene.mood = str(result.get("mood") or "")
    scene.hint = str(result.get("narration_hint") or "")
    scene.subjects = _as_list(result.get("subjects"))
    scene.actions = _as_list(result.get("actions"))
    scene.timed_actions = result.get("timed_actions") or []
    scene.frame_facts = result.get("frame_facts") or []
    scene.entities = result.get("entities") or []
    scene.entity_event_candidates = result.get("entity_event_candidates") or []
    scene.visibility = result.get("visibility")
    scene.shot_visibility = result.get("shot_visibility") or []
    scene.shot_role = _normalize_shot_role(result.get("shot_role"))
    scene.worth_speaking = _normalize_worth_speaking(result.get("worth_speaking"))
    scene.highlight = str(result.get("highlight") or "").strip()
    scene.skip_reason = str(result.get("skip_reason") or "").strip()
