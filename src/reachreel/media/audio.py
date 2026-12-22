"""BGM selection and final audio mix with side-chain ducking."""
from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path
from typing import Any

from ..core.config import Settings
from ..core.util import ffmpeg_bin, run
from ..domain.cuts import CutList
from ..i18n import t

LOG = logging.getLogger("reachreel.media.audio")

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
BGM_CATALOG = "manifest.json"


def silent_source_intervals(path: Path, start: float, end: float) -> list[tuple[float, float]]:
    """Measure silence on the first source audio stream using source timestamps."""
    proc = run(
        [ffmpeg_bin(), "-hide_banner", "-nostats", "-nostdin", "-copyts", "-start_at_zero",
         "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(path),
         "-map", "0:a:0", "-vn", "-af", "silencedetect=n=-50dB:d=0.1", "-f", "null", "-"],
        check=False, timeout=60,
    )
    if proc.returncode != 0:
        return []
    first = None
    intervals = []
    for kind, timestamp in re.findall(r"silence_(start|end):\s*([-+\d.eE]+)", proc.stderr):
        time = float(timestamp)
        if kind == "start":
            first = time
        elif first is not None:
            left, right = max(start, first), min(end, time)
            if left < right:
                intervals.append((left, right))
            first = None
    return intervals


def has_silent_interval(path: Path, start: float, end: float) -> bool:
    """Require measured silence across the entire proposed source removal."""
    return any(left <= start + .002 and right >= end - .002
               for left, right in silent_source_intervals(path, start, end))


def load_bgm_catalog(directory: Path) -> dict[str, dict[str, Any]]:
    """Load optional per-track metadata from ``<bgm_dir>/manifest.json``."""
    path = directory / BGM_CATALOG
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LOG.warning("Could not read the BGM catalog %s: %s", path, exc)
        return {}
    tracks = data.get("tracks") if isinstance(data, dict) else None
    if not isinstance(tracks, list):
        return {}
    catalog: dict[str, dict[str, Any]] = {}
    for item in tracks:
        if not isinstance(item, dict):
            continue
        name = str(item.get("file") or "").strip()
        if name:
            catalog[name] = dict(item)
    return catalog


def bgm_metadata(path: Path) -> dict[str, Any]:
    """Return catalog metadata for one track, falling back to the file name."""
    path = path.expanduser().resolve()
    entry = dict(load_bgm_catalog(path.parent).get(path.name, {}))
    entry.setdefault("file", path.name)
    return entry


def bgm_license_markdown(entries: list[dict[str, Any]]) -> str:
    """Render a Markdown license table for the tracks used by a project."""
    header = [
        t("licenses.file"),
        t("licenses.title"),
        t("licenses.author"),
        t("licenses.source"),
        t("licenses.license"),
    ]
    lines = [f"# {t('licenses.heading')}", "", "| " + " | ".join(header) + " |"]
    lines.append("|" + "---|" * len(header))
    if not entries:
        lines += ["", t("licenses.no_metadata")]
        return "\n".join(lines) + "\n"
    for entry in entries:
        cells = [str(entry.get(key) or t("licenses.unknown")) for key in ("file", "title", "author", "source", "license")]
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
    return "\n".join(lines) + "\n"


def _style_mood_keywords(hint: str) -> tuple[str, ...]:
    key = (hint or "").strip().lower()
    mapping: dict[str, tuple[str, ...]] = {
        "citywalk": ("calm", "relaxed", "chill", "ambient", "acoustic", "lofi", "gentle", "soft"),
        "street_doc": ("ambient", "calm", "cinematic", "soft", "quiet", "warm", "minimal", "atmospheric"),
        "documentary": ("ambient", "cinematic", "calm", "minimal", "dramatic", "atmospheric"),
        "literary": ("ambient", "calm", "soft", "piano", "quiet", "gentle", "atmospheric"),
        "travel_vlog": ("upbeat", "warm", "travel", "happy", "bright", "indie", "energetic", "acoustic"),
        "commentary": ("upbeat", "energetic", "bright", "modern", "corporate"),
    }
    return mapping.get(key, tuple(part for part in re.split(r"[\s,;/]+", key) if part))


def pick_bgm(settings: Settings, *, mood_hint: str = "") -> Path | None:
    if settings.bgm_file:
        path = Path(settings.bgm_file).expanduser()
        if path.exists():
            return path
        # A saved job can outlive the track it once used. Pick another track from
        # the music folder instead of failing the whole run.
        LOG.warning("Configured background music is gone; picking from the music folder instead: %s", path)
    directory = settings.resolved_bgm_dir()
    directory.mkdir(parents=True, exist_ok=True)
    tracks = sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in AUDIO_EXTS
    )
    if not tracks:
        return None
    hint = (mood_hint or getattr(settings, "style_preset", "") or "").strip()
    keywords = _style_mood_keywords(hint)
    if keywords:
        catalog = load_bgm_catalog(directory)
        matched: list[Path] = []
        for track in tracks:
            entry = catalog.get(track.name) or {}
            mood_val = entry.get("mood") or entry.get("tags") or ""
            haystack = (
                " ".join(str(x) for x in mood_val)
                if isinstance(mood_val, list)
                else str(mood_val)
            )
            haystack = f"{haystack} {track.stem}".lower()
            if any(kw in haystack for kw in keywords):
                matched.append(track)
        if matched:
            chosen = random.choice(matched)
            LOG.info("BGM (mood=%s): %s", hint, chosen.name)
            return chosen
    chosen = random.choice(tracks)
    LOG.info("BGM: %s", chosen.name)
    return chosen


def prepare_bgm_loop(bgm: Path, duration: float, out_wav: Path) -> None:
    run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            str(bgm),
            "-t",
            f"{duration:.3f}",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
    )


def _loudnorm_filter(settings: Settings, measured: dict[str, Any] | None = None) -> str:
    result = f"loudnorm=I={settings.loudness}:TP={settings.peak_ceiling}:LRA=11"
    if measured:
        result += (
            f":measured_I={measured['input_i']}"
            f":measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}"
            f":measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}"
            ":linear=true"
        )
    return result


def _parse_loudnorm_json(stderr: str) -> dict[str, Any] | None:
    for match in re.finditer(r"\{.*?\}", stderr or "", re.DOTALL):
        try:
            data = json.loads(match.group(0))
        except ValueError:
            continue
        if not isinstance(data, dict) or "input_i" not in data:
            continue
        if str(data.get("input_i") or "").strip().lower() in {"-inf", "inf", "nan", ""}:
            return None
        return data
    return None


def _measure_loudness(
    inputs: list[str],
    filters: list[str],
    duration: float,
    settings: Settings,
) -> dict[str, Any] | None:
    probe_filters = filters + [
        f"[premix]{_loudnorm_filter(settings)}:print_format=json[measure]"
    ]
    proc = run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "info",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(probe_filters),
            "-map",
            "[measure]",
            "-t",
            f"{duration:.3f}",
            "-f",
            "null",
            "-",
        ],
        check=False,
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-3:])
        LOG.warning("Two-pass loudness measurement failed; using single-pass: %s", tail)
        return None
    measured = _parse_loudnorm_json(proc.stderr or "")
    if measured is None:
        LOG.warning("Could not parse the loudnorm measurement; using single-pass")
    return measured


def _bgm_filter(settings: Settings, duration: float, input_index: int = 2) -> str:
    fade = max(0.0, min(float(settings.bgm_fade_seconds), duration))
    fade_filter = ""
    if fade > 0.1:
        fade_filter = f",afade=t=out:st={max(0.0, duration - fade):.3f}:d={fade:.3f}"
    return (
        f"[{input_index}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
        f"volume={settings.bgm_volume:.3f}{fade_filter}[bgm]"
    )


def normalize_audio_wav(
    src: Path,
    dst: Path,
    *,
    channels: int = 1,
    sample_rate: int = 48000,
) -> float:
    """Decode any FFmpeg-supported audio file into 16-bit PCM WAV and return its duration."""
    import wave
    from tempfile import TemporaryDirectory

    if not src.is_file():
        raise ValueError(f"Audio file not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".reachreel-audio-", dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src),
                "-vn",
                "-ar",
                str(sample_rate),
                "-ac",
                str(channels),
                "-c:a",
                "pcm_s16le",
                str(staged),
            ],
            timeout=300,
        )
        try:
            with wave.open(str(staged), "rb") as fh:
                frames = fh.getnframes()
                rate = fh.getframerate()
                duration = frames / float(rate) if rate else 0.0
        except (OSError, wave.Error, EOFError) as exc:
            raise ValueError(f"Normalized audio is not a valid WAV file: {src}") from exc
        if duration <= 0.01:
            raise ValueError(f"Imported audio is empty or too short: {src}")
        staged.replace(dst)
    return round(duration, 3)


def source_audio_cut_filters(cuts: CutList) -> list[str]:
    """Build FFmpeg audio trim/concat filters mapping ``[0:a]`` to ``[amb_src]``."""
    # Fill source-clock gaps before cutting so a late-starting stream or an
    # early end cannot pull the audible part of a later clip toward the join.
    last = max(clip.end for clip in cuts.clips)
    clock = f"[0:a]aresample=48000:async=1:first_pts=0,apad=whole_dur={last:.3f}[amb_clock]"
    if len(cuts.clips) == 1:
        clip = cuts.clips[0]
        return [
            clock, f"[amb_clock]atrim=start={clip.start:.3f}:end={clip.end:.3f},asetpts=PTS-STARTPTS[amb_src]"
        ]
    count = len(cuts.clips)
    splits = "".join(f"[amb_s{idx}]" for idx in range(count))
    parts = [clock, f"[amb_clock]asplit={count}{splits}"]
    concat_inputs: list[str] = []
    for idx, clip in enumerate(cuts.clips):
        parts.append(
            f"[amb_s{idx}]atrim=start={clip.start:.3f}:end={clip.end:.3f},"
            f"asetpts=PTS-STARTPTS[amb_c{idx}]"
        )
        concat_inputs.append(f"[amb_c{idx}]")
    parts.append(f"{''.join(concat_inputs)}concat=n={count}:v=0:a=1[amb_src]")
    return parts


def voice_polish_filter(preset: str | None) -> str:
    """Return an FFmpeg audio filter chain for narration voice clarity and polish."""
    mode = str(preset or "raw").strip().lower()
    if mode == "crisp":
        return (
            "highpass=f=95,"
            "equalizer=f=280:t=q:w=1.2:g=-3.5,"
            "equalizer=f=2800:t=q:w=1.0:g=3.2,"
            "equalizer=f=4500:t=q:w=1.2:g=2.2,"
            "equalizer=f=7200:t=q:w=1.5:g=-1.2,"
            "acompressor=threshold=-22dB:ratio=3.0:attack=6:release=95:makeup=3.0,"
            "alimiter=limit=0.95"
        )
    if mode == "crisp_magnetic":
        return (
            "highpass=f=80,"
            "equalizer=f=135:t=q:w=1.0:g=2.2,"
            "equalizer=f=300:t=q:w=1.2:g=-3.5,"
            "equalizer=f=3000:t=q:w=1.0:g=3.4,"
            "equalizer=f=4800:t=q:w=1.2:g=1.8,"
            "equalizer=f=7500:t=q:w=1.5:g=-1.2,"
            "acompressor=threshold=-22dB:ratio=2.8:attack=7:release=105:makeup=2.8,"
            "alimiter=limit=0.95"
        )
    if mode == "ultra_clear":
        return (
            "highpass=f=110,"
            "equalizer=f=260:t=q:w=1.1:g=-4.5,"
            "equalizer=f=550:t=q:w=1.2:g=-1.5,"
            "equalizer=f=2600:t=q:w=0.9:g=3.8,"
            "equalizer=f=4600:t=q:w=1.1:g=2.8,"
            "equalizer=f=7800:t=q:w=1.5:g=-1.5,"
            "acompressor=threshold=-24dB:ratio=3.5:attack=4:release=85:makeup=3.8,"
            "alimiter=limit=0.95"
        )
    return ""


def ambient_clean_filter(mode: str | None) -> str:
    """Return an FFmpeg filter chain that trims outdoor wind rumble on ambient audio."""
    normalized = str(mode or "off").strip().lower()
    if normalized == "on":
        return "highpass=f=100"
    if normalized == "auto":
        return "highpass=f=75"
    return ""


def reference_master_filter() -> str:
    """Return an FFmpeg mastering chain for voice cloning reference clips."""
    return (
        "highpass=f=90,"
        "afftdn=nf=-25,"
        "equalizer=f=280:t=q:w=1.2:g=-3.5,"
        "equalizer=f=500:t=q:w=1.2:g=-1.5,"
        "equalizer=f=3000:t=q:w=1.0:g=3.2,"
        "equalizer=f=5200:t=q:w=1.2:g=1.8,"
        "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=100:makeup=2,"
        "loudnorm=I=-16:TP=-1.5:LRA=9"
    )


def mix_filter_graph(
    *,
    duration: float,
    has_ambient: bool,
    has_bgm: bool,
    settings: Settings,
    cuts: CutList | None = None,
    peak_window: tuple[float, float] | None = None,
    normalize_narration: bool = False,
) -> list[str]:
    """Return the ``filter_complex`` parts that produce ``[premix]``.

    Pure string construction so the ducking graph can be asserted without
    running FFmpeg. ``mix_audio`` normalizes and limits mixes with audible inputs.
    """
    filters: list[str] = []
    use_ambient = bool(has_ambient and settings.ambient_volume > 0)
    use_bgm = bool(has_bgm)
    # Narration to stereo + optional loudness leveling & polish + copies for mix/side-chain.
    nar_steps: list[str] = ["aformat=sample_rates=48000:channel_layouts=stereo"]
    if normalize_narration:
        nar_steps.append("loudnorm=I=-16:TP=-1.5:LRA=9")
    polish = voice_polish_filter(getattr(settings, "voice_polish", "raw"))
    if polish:
        nar_steps.append(polish)
    nar_chain = ",".join(nar_steps)
    sidechain_labels = (["[sc_amb]"] if use_ambient else []) + (["[sc_bgm]"] if use_bgm else [])
    if sidechain_labels:
        split_outputs = "".join(["[nar]"] + sidechain_labels)
        filters.append(
            f"[1:a]{nar_chain},"
            f"asplit={1 + len(sidechain_labels)}{split_outputs}"
        )
    else:
        filters.append(f"[1:a]{nar_chain}[nar]")

    mix_inputs: list[str] = ["[nar]"]
    bgm_ratio = max(2.0, min(20.0, abs(settings.bgm_duck_db) / 2.0))
    ambient_ratio = max(2.0, min(20.0, abs(settings.ambient_duck_db) / 2.0))
    if use_ambient:
        amb_in = "[0:a]"
        if cuts is not None and cuts.clips:
            filters.extend(source_audio_cut_filters(cuts))
            amb_in = "[amb_src]"
        amb_clean = ambient_clean_filter(getattr(settings, "ambient_clean", "off"))
        amb_chain = f",{amb_clean}" if amb_clean else ""
        base_vol = settings.ambient_volume
        if peak_window is not None and len(peak_window) == 2 and peak_window[1] > peak_window[0]:
            p_start, p_end = peak_window
            peak_vol = min(1.0, base_vol * 1.35)
            vol_filter = (
                f"volume='if(between(t,{p_start:.2f},{p_end:.2f}),{peak_vol:.3f},{base_vol:.3f})':eval=frame"
            )
        else:
            vol_filter = f"volume={base_vol:.3f}"
        filters.append(
            f"{amb_in}aformat=sample_rates=48000:channel_layouts=stereo{amb_chain},"
            f"{vol_filter}[amb]"
        )
        filters.append(
            "[amb][sc_amb]sidechaincompress="
            f"threshold=0.02:ratio={ambient_ratio:.1f}:attack=40:release=450:makeup=1[amb_duck]"
        )
        mix_inputs.append("[amb_duck]")

    if use_bgm:
        filters.append(_bgm_filter(settings, duration, 2))
        filters.append(
            "[bgm][sc_bgm]sidechaincompress="
            f"threshold=0.018:ratio={bgm_ratio:.1f}:attack=35:release=420:makeup=1[bgm_duck]"
        )
        mix_inputs.append("[bgm_duck]")

    if len(mix_inputs) == 1:
        filters.append("[nar]anull[premix]")
    else:
        filters.append(
            "".join(mix_inputs)
            + f"amix=inputs={len(mix_inputs)}:duration=longest:normalize=0[premix]"
        )
    return filters


def mix_audio(
    *,
    video: Path,
    narration_wav: Path,
    bgm_wav: Path | None,
    out_wav: Path,
    duration: float,
    has_ambient: bool,
    settings: Settings,
    has_narration: bool = True,
    cuts: CutList | None = None,
    peak_window: tuple[float, float] | None = None,
) -> None:
    inputs = ["-i", str(video), "-i", str(narration_wav)]
    if bgm_wav:
        inputs += ["-i", str(bgm_wav)]

    filters = mix_filter_graph(
        duration=duration,
        has_ambient=has_ambient,
        has_bgm=bgm_wav is not None,
        settings=settings,
        cuts=cuts,
        peak_window=peak_window,
        normalize_narration=has_narration,
    )

    if has_narration or has_ambient or bgm_wav is not None:
        measured = _measure_loudness(inputs, filters, duration, settings) if settings.accurate_loudness else None
        # Loudnorm can jump the final block's timestamp, although the PCM is continuous.
        filters.append(
            f"[premix]{_loudnorm_filter(settings, measured)},"
            "alimiter=limit=0.95:level=false,asetpts=N/SR/TB[aout]"
        )
    else:
        # Preserve digital silence. The loudnorm/limiter chain can corrupt short silent tracks.
        filters.append("[premix]anull[aout]")

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[aout]",
            "-t",
            f"{duration:.3f}",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    LOG.info("Mix complete: %s", out_wav.name)
