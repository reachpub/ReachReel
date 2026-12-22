"""Human-readable CLI renderers for voice_profiles capabilities."""
from __future__ import annotations

from typing import Any

from reachreel.i18n import t


def render_voice_profile_list(result: dict[str, Any]) -> str:
    profiles = result.get("profiles") or []
    voices_dir = result.get("voices_dir") or ""
    if not profiles:
        return t("voice_profile.empty", path=voices_dir)
    lines = [t("voice_profile.list_header", path=voices_dir)]
    for item in profiles:
        name = item.get("name") or ""
        source = item.get("source") or "audio"
        engine = item.get("engine") or "indextts"
        polish = item.get("voice_polish") or "raw"
        dur = item.get("duration")
        dur_str = f"{float(dur):.1f}s" if isinstance(dur, (int, float)) else "-"
        lines.append(f"  {name:<20} {source:<8} {engine:<10} {polish:<15} {dur_str}")
    return "\n".join(lines)


def render_voice_profile_show(result: dict[str, Any]) -> str:
    p = result.get("profile") or {}
    lines = [
        f"{p.get('name', '')} ({p.get('source', '')})",
        f"  engine:       {p.get('engine', '')}",
        f"  model:        {p.get('model', '')}",
        f"  voice_polish: {p.get('voice_polish', 'raw')}",
        f"  duration:     {p.get('duration', 0)}s",
        f"  ref_audio:    {p.get('ref_audio_path', p.get('ref_audio', ''))}",
    ]
    if p.get("ref_text"):
        lines.append(f"  ref_text:     {p.get('ref_text')}")
    if p.get("instruct"):
        lines.append(f"  instruct:     {p.get('instruct')}")
    return "\n".join(lines)


def render_voice_profile_create(result: dict[str, Any]) -> str:
    p = result.get("profile") or {}
    return t(
        "voice_profile.created",
        name=p.get("name", ""),
        engine=p.get("engine", ""),
        polish=p.get("voice_polish", "raw"),
        path=p.get("ref_audio_path", ""),
    )


def render_voice_profile_delete(result: dict[str, Any]) -> str:
    return t("voice_profile.deleted", name=result.get("name", ""))
