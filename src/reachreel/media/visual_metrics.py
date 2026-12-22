"""Objective OpenCV visual metrics (brightness trend & compensated motion) for VLM grounding."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _align_translation(prev: np.ndarray, curr: np.ndarray) -> np.ndarray:
    """Shift ``curr`` to cancel global camera pan/sway before measuring residual motion."""
    try:
        (dx, dy), response = cv2.phaseCorrelate(prev.astype(np.float32), curr.astype(np.float32))
    except cv2.error:
        return curr
    if response < 0.15 or abs(dx) > prev.shape[1] * 0.25 or abs(dy) > prev.shape[0] * 0.25:
        return curr
    h, w = curr.shape[:2]
    matrix = np.array([[1.0, 0.0, -dx], [0.0, 1.0, -dy]], dtype=np.float32)
    return cv2.warpAffine(curr, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)


def analyze_keyframe_metrics(frame_paths: list[str | Path]) -> dict[str, Any]:
    """Measure real brightness progression and camera-compensated scene motion across keyframes."""
    lumas: list[float] = []
    residual_diffs: list[float] = []
    raw_diffs: list[float] = []
    prev_gray: np.ndarray | None = None

    for raw_path in frame_paths:
        img = cv2.imread(str(raw_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        small = cv2.resize(img, (256, 144), interpolation=cv2.INTER_AREA)
        lumas.append(float(np.mean(small)))
        if prev_gray is not None:
            raw_diffs.append(float(np.mean(np.abs(small.astype(np.float32) - prev_gray.astype(np.float32)))))
            # Compare upper two-thirds (sky/architecture/subject) after global translation alignment.
            aligned = _align_translation(prev_gray, small)
            crop_h = max(1, (small.shape[0] * 2) // 3)
            # Ignore a small border affected by warpAffine replicate padding.
            margin_x, margin_y = 16, 10
            p_roi = prev_gray[margin_y:crop_h, margin_x : small.shape[1] - margin_x]
            a_roi = aligned[margin_y:crop_h, margin_x : small.shape[1] - margin_x]
            residual_diffs.append(float(np.mean(np.abs(a_roi.astype(np.float32) - p_roi.astype(np.float32)))))
        prev_gray = small

    if len(lumas) < 2:
        return {
            "frames_measured": len(lumas),
            "luma_trend": "steady",
            "luma_delta_pct": 0.0,
            "motion_level": "unknown",
            "raw_diff": 0.0,
            "residual_diff": 0.0,
            "camera_sway_only": False,
        }

    first_luma = max(1.0, sum(lumas[: max(1, len(lumas) // 3)]) / max(1, len(lumas) // 3))
    last_luma = sum(lumas[-max(1, len(lumas) // 3) :]) / max(1, len(lumas) // 3)
    luma_delta_pct = round(((last_luma - first_luma) / 255.0) * 100.0, 2)
    if luma_delta_pct >= 5.0:
        luma_trend = "brightening"
    elif luma_delta_pct <= -5.0:
        luma_trend = "darkening"
    else:
        luma_trend = "steady"

    avg_raw = round(sum(raw_diffs) / len(raw_diffs), 2) if raw_diffs else 0.0
    avg_res = round(sum(residual_diffs) / len(residual_diffs), 2) if residual_diffs else 0.0
    camera_sway_only = avg_raw >= 6.0 and avg_res < 6.0

    if avg_res < 6.0:
        motion_level = "nearly_static"
    elif avg_res < 15.0:
        motion_level = "gentle"
    else:
        motion_level = "dynamic"

    return {
        "frames_measured": len(lumas),
        "luma_trend": luma_trend,
        "luma_delta_pct": luma_delta_pct,
        "motion_level": motion_level,
        "raw_diff": avg_raw,
        "residual_diff": avg_res,
        "camera_sway_only": camera_sway_only,
    }


def format_visual_metrics(metrics: dict[str, Any] | None, language: str = "zh") -> str:
    """Format objective frame metrics into a short factual prompt constraint for the VLM."""
    from ..prompts import text as prompt_text

    if not metrics or int(metrics.get("frames_measured") or 0) < 2:
        return ""
    lines: list[str] = []
    luma_trend = str(metrics.get("luma_trend") or "steady")
    delta = float(metrics.get("luma_delta_pct") or 0.0)
    lines.append(prompt_text(language, f"visual_metrics.luma_{luma_trend}", delta=delta))
    motion = str(metrics.get("motion_level") or "unknown")
    if motion != "unknown":
        lines.append(prompt_text(language, f"visual_metrics.motion_{motion}"))
    if metrics.get("camera_sway_only"):
        lines.append(prompt_text(language, "visual_metrics.camera_sway_only"))
    return (
        prompt_text(language, "visual_metrics.header")
        + "\n".join(f"- {line}" for line in lines)
        + "\n"
    )
