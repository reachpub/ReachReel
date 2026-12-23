"""Objective OpenCV visual metrics (brightness trend & compensated motion) for VLM grounding."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

_SCALES = (0.75, 0.85, 0.95, 1.0, 1.05, 1.15, 1.25, 1.35)


def _match_upper_roi(prev: np.ndarray, curr: np.ndarray) -> tuple[float, float]:
    """Return ``(best_corr, aligned_diff)`` on the upper two-thirds using multi-scale matching.

    Using the upper ROI ignores moving foreground water/traffic, and testing
    multiple scales distinguishes handheld pan/zoom over a static sky from real
    subject motion (such as drifting clouds or a scene change).
    """
    h, w = prev.shape[:2]
    ch = max(16, (h * 2) // 3)
    p_top = prev[:ch]
    c_top = curr[:ch]
    margin_x = max(8, w // 5)
    margin_y = max(6, ch // 7)
    tpl = p_top[margin_y : ch - margin_y, margin_x : w - margin_x]
    if tpl.size == 0 or tpl.shape[0] < 8 or tpl.shape[1] < 8:
        raw = float(np.mean(np.abs(c_top.astype(np.float32) - p_top.astype(np.float32))))
        return 0.0, raw

    best_corr = -1.0
    best_diff = float(np.mean(np.abs(c_top.astype(np.float32) - p_top.astype(np.float32))))
    for scale in _SCALES:
        tw = max(8, round(tpl.shape[1] * scale))
        th = max(8, round(tpl.shape[0] * scale))
        if tw >= w or th >= ch:
            continue
        scaled = tpl if scale == 1.0 else cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(c_top, scaled, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val > best_corr:
            best_corr = float(max_val)
            tx, ty = max_loc
            patch = c_top[ty : ty + th, tx : tx + tw]
            best_diff = float(np.mean(np.abs(patch.astype(np.float32) - scaled.astype(np.float32))))
    return best_corr, best_diff


def analyze_keyframe_metrics(frame_paths: list[str | Path]) -> dict[str, Any]:
    """Measure real brightness progression and camera-compensated scene motion across keyframes."""
    lumas: list[float] = []
    residual_diffs: list[float] = []
    raw_diffs: list[float] = []
    corrs: list[float] = []
    first_gray: np.ndarray | None = None
    last_gray: np.ndarray | None = None
    prev_gray: np.ndarray | None = None

    for raw_path in frame_paths:
        img = cv2.imread(str(raw_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        small = cv2.resize(img, (256, 144), interpolation=cv2.INTER_AREA)
        lumas.append(float(np.mean(small)))
        if first_gray is None:
            first_gray = small
        last_gray = small
        if prev_gray is not None:
            raw_diffs.append(float(np.mean(np.abs(small.astype(np.float32) - prev_gray.astype(np.float32)))))
            corr, aligned_diff = _match_upper_roi(prev_gray, small)
            corrs.append(corr)
            residual_diffs.append(aligned_diff)
        prev_gray = small

    if len(lumas) < 2 or first_gray is None or last_gray is None:
        return {
            "frames_measured": len(lumas),
            "luma_trend": "steady",
            "luma_delta_pct": 0.0,
            "motion_level": "unknown",
            "raw_diff": 0.0,
            "residual_diff": 0.0,
            "first_last_corr": 0.0,
            "median_corr": 0.0,
            "camera_sway_only": False,
        }

    first_last_corr, _ = _match_upper_roi(first_gray, last_gray)
    first_last_corr = round(first_last_corr, 3)
    sorted_corrs = sorted(corrs)
    median_corr = round(sorted_corrs[len(sorted_corrs) // 2], 3) if sorted_corrs else 0.0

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

    if first_last_corr >= 0.85 or median_corr >= 0.88 or avg_res < 6.0:
        motion_level = "nearly_static"
    elif avg_res < 15.0:
        motion_level = "gentle"
    else:
        motion_level = "dynamic"

    camera_sway_only = motion_level == "nearly_static" and avg_raw >= 6.0

    return {
        "frames_measured": len(lumas),
        "luma_trend": luma_trend,
        "luma_delta_pct": luma_delta_pct,
        "motion_level": motion_level,
        "raw_diff": avg_raw,
        "residual_diff": avg_res,
        "first_last_corr": first_last_corr,
        "median_corr": median_corr,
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
