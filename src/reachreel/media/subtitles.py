"""Subtitles: mlx-whisper word timing, with a deterministic fallback from the TTS timeline."""
from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core.config import Settings, normalize_subtitle_render
from ..core.util import atomic_write_text, find_ffmpeg, local_hf_model, srt_timestamp
from ..domain.models import Cue, NarrationSegment, QualityFlag
from ..languages import resolve_subtitle_language

LOG = logging.getLogger("reachreel.media.subtitles")

SRT_TIMECODE_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")
PUNCT_BREAK_RE = re.compile(r"[。！？；，、,.!?;：:]")
ENDING_PUNCT = "。！？.!?"
CLAUSE_PUNCT = "，、,;；：:"

# Bottom margin and side margins in output pixels for common platforms.
SUBTITLE_PRESETS: dict[str, dict[str, int]] = {
    "douyin": {"margin_v": 280, "margin_left": 80, "margin_right": 80},
    "reels": {"margin_v": 260, "margin_left": 90, "margin_right": 90},
    "shorts": {"margin_v": 320, "margin_left": 80, "margin_right": 80},
    "landscape": {"margin_v": 40, "margin_left": 60, "margin_right": 60},
}


def subtitle_margins(settings: Settings) -> tuple[int, int, int]:
    """Return (bottom, left, right) margins; a platform preset wins over manual values."""
    preset = SUBTITLE_PRESETS.get((settings.subtitle_preset or "").strip().lower())
    if preset:
        return preset["margin_v"], preset["margin_left"], preset["margin_right"]
    return (
        max(0, int(settings.subtitle_margin_v)),
        max(0, int(settings.subtitle_margin_left)),
        max(0, int(settings.subtitle_margin_right)),
    )


def _clean(text: str) -> str:
    """Collapse whitespace; drop it only for CJK-dominant text."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if re.search(r"[\u4e00-\u9fff]", text):
        return text.replace(" ", "")
    return text


def _merge_orphans(chunks: list[str], max_chars: int | None = None) -> list[str]:
    cleaned: list[str] = []
    for chunk in chunks:
        chunk = chunk.strip()
        if (
            len(chunk) == 1
            and cleaned
            and (max_chars is None or len(cleaned[-1]) + len(chunk) <= max_chars)
        ):
            cleaned[-1] += chunk
        elif chunk:
            cleaned.append(chunk)
    return cleaned


def _wrap_clause_words(text: str, max_chars: int) -> list[str]:
    """Wrap one whitespace-separated clause without breaking words.

    When a clause needs two lines and greedy packing leaves a tiny trailing
    orphan, rebalance near the midpoint while respecting ``max_chars``.
    """
    words = [word for word in text.split(" ") if word]
    if not words:
        return []
    chunks: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(word) > max_chars:
            chunks.append(word[:max_chars])
            word = word[max_chars:]
        current = word
    if current:
        chunks.append(current)

    # Rebalance a 2-line wrap when greedy packing leaves a lonely short tail.
    if (
        len(chunks) == 2
        and all(len(word) <= max_chars for word in words)
        and (len(chunks[1]) < max(8, max_chars // 4) or " " not in chunks[1])
    ):
        best: tuple[int, str, str] | None = None
        for cut in range(1, len(words)):
            left = " ".join(words[:cut])
            right = " ".join(words[cut:])
            if len(left) <= max_chars and len(right) <= max_chars:
                diff = abs(len(left) - len(right))
                if best is None or diff < best[0]:
                    best = (diff, left, right)
        if best is not None:
            return [best[1], best[2]]
    return chunks


def _split_words(text: str, max_chars: int) -> list[str]:
    """Split whitespace-separated text along sentence/clause breaks and words."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    units: list[str] = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            units.append(sentence)
        else:
            clauses = [c.strip() for c in re.split(r"(?<=[;,—:])\s+", sentence) if c.strip()]
            units.extend(clauses)

    lines: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current} {unit}" if current else unit
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        if len(unit) <= max_chars:
            current = unit
        else:
            lines.extend(_wrap_clause_words(unit, max_chars))
    if current:
        lines.append(current)
    return lines


def _preferred_cut(text: str, max_chars: int) -> int:
    """Prefer a punctuation or word boundary inside the character limit."""
    window = text[:max_chars]
    match = None
    for match in PUNCT_BREAK_RE.finditer(window):
        pass
    if match is not None and match.end() > max_chars // 2:
        return match.end()
    space = window.rfind(" ")
    if space > max_chars // 2:
        return space + 1
    return max_chars


def _split_text(text: str, max_chars: int) -> list[str]:
    """Split text into subtitle-sized pieces, preferring punctuation and words."""
    text = _clean(text)
    if not text:
        return []
    max_chars = max(1, int(max_chars))
    if " " in text:
        return _split_words(text, max_chars)
    pieces = re.split(r"(?<=[。！？；，、,.!?;])", text)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not piece:
            continue
        if len(current) + len(piece) <= max_chars:
            current += piece
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(piece) > max_chars:
            cut = _preferred_cut(piece, max_chars)
            chunks.append(piece[:cut])
            piece = piece[cut:]
        current = piece
    if current:
        chunks.append(current)
    return _merge_orphans(chunks, max_chars=max_chars)


def _piece_weight(piece: str) -> float:
    """Approximate pause length from the trailing punctuation."""
    text = piece.replace("\n", "").strip()
    weight = float(max(1, len(text)))
    if text and text[-1] in ENDING_PUNCT:
        weight += 2.0
    elif text and text[-1] in CLAUSE_PUNCT:
        weight += 0.8
    return weight


def _cue_texts(text: str, max_chars: int, max_lines: int) -> list[str]:
    """Wrap text into subtitle cues without ever dropping characters."""
    lines = _split_text(text, max_chars)
    if not lines:
        return []
    cues = []
    for index in range(0, len(lines), max_lines):
        cues.append("\n".join(lines[index:index + max_lines]))
    return cues


def _sentence_cue_texts(text: str, max_chars: int, max_lines: int) -> list[str]:
    """Split text into sentence-scoped cues so long segments never bunch onto one screen."""
    cleaned = _clean(text)
    if not cleaned:
        return []
    if " " in cleaned:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    else:
        sentences = [s for s in re.split(r"(?<=[。！？])", cleaned) if s]
    cues: list[str] = []
    for sentence in sentences:
        cues.extend(_cue_texts(sentence, max_chars, max_lines))
    return cues


def cues_from_timeline(
    segments: list[NarrationSegment],
    *,
    max_chars: int = 18,
    max_lines: int = 2,
    max_seconds: float = 6.0,
    speech_windows: list[tuple[float, float]] | None = None,
) -> list[Cue]:
    cues: list[Cue] = []
    for index, segment in enumerate(segments):
        window_start, window_end = (
            speech_windows[index] if speech_windows and index < len(speech_windows) else (segment.start, segment.end)
        )
        window_start = max(segment.start, window_start)
        window_end = min(segment.end, window_end)
        if window_end - window_start < 0.4:
            window_start, window_end = segment.start, segment.end
        pieces = _cue_texts(segment.text, max_chars, max_lines)
        if not pieces:
            continue
        window_duration = window_end - window_start
        if window_duration > max_seconds * len(pieces):
            sentence_pieces = _sentence_cue_texts(segment.text, max_chars, max_lines)
            if len(sentence_pieces) > len(pieces):
                pieces = sentence_pieces
        weights = [_piece_weight(piece) for piece in pieces]
        total_weight = sum(weights) or 1.0
        n_pieces = len(pieces)
        min_piece = min(0.8, window_duration / n_pieces)
        cursor = window_start
        for piece_index, (piece, weight) in enumerate(zip(pieces, weights, strict=True)):
            share = weight / total_weight
            raw_len = window_duration * share
            if piece_index == n_pieces - 1:
                end = window_end
            else:
                remaining_after = n_pieces - 1 - piece_index
                max_allowed = max(min_piece, (window_end - cursor) - remaining_after * min_piece)
                length = (
                    max(min_piece, min(max_seconds, raw_len))
                    if window_duration <= max_seconds * n_pieces
                    else max(min_piece, raw_len)
                )
                end = min(window_end, cursor + min(length, max_allowed))
            cues.append(Cue(start=cursor, end=end, text=piece))
            cursor = end
        if cues:
            cues[-1].end = max(cues[-1].end, min(window_end, cues[-1].start + min_piece))
    return _dedupe(cues)


def cues_from_asr(
    result: dict[str, Any],
    *,
    max_chars: int = 18,
    max_lines: int = 2,
    max_seconds: float = 6.0,
) -> list[Cue]:
    cues: list[Cue] = []
    for segment in result.get("segments", []) or []:
        text = _clean(str(segment.get("text") or ""))
        if not text:
            continue
        start = float(segment.get("start") or 0.0)
        end = float(segment.get("end") or start + 1.0)
        duration = max(0.4, end - start)
        pieces = _cue_texts(text, max_chars, max_lines)
        if not pieces:
            continue
        weights = [_piece_weight(piece) for piece in pieces]
        total_weight = sum(weights) or 1.0
        n_pieces = len(pieces)
        min_piece = min(0.6, duration / n_pieces)
        cursor = start
        for piece_index, (piece, weight) in enumerate(zip(pieces, weights, strict=True)):
            share = weight / total_weight
            if piece_index == n_pieces - 1:
                piece_end = end
            else:
                remaining_after = n_pieces - 1 - piece_index
                max_allowed = max(min_piece, (end - cursor) - remaining_after * min_piece)
                length = max(min_piece, min(max_seconds, duration * share))
                piece_end = min(end, cursor + min(length, max_allowed))
            cues.append(Cue(start=cursor, end=piece_end, text=piece))
            cursor = piece_end
    return _dedupe(cues)


def _dedupe(cues: list[Cue]) -> list[Cue]:
    result: list[Cue] = []
    for cue in cues:
        if cue.end <= cue.start:
            continue
        if result and cue.start < result[-1].end:
            result[-1].end = max(result[-1].end, cue.start)
        result.append(cue)
    return result


def write_srt(cues: list[Cue], path: Path) -> None:
    lines: list[str] = []
    for index, cue in enumerate(cues, start=1):
        lines.append(str(index))
        lines.append(f"{srt_timestamp(cue.start)} --> {srt_timestamp(cue.end)}")
        lines.append(cue.text)
        lines.append("")
    atomic_write_text(path, "\n".join(lines))


def _srt_seconds(text: str) -> float:
    match = SRT_TIMECODE_RE.search(text)
    if not match:
        return 0.0
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def read_srt(path: Path) -> list[Cue]:
    """Minimal SRT reader used to build ASS from an existing subtitle file."""
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig", errors="replace").strip()
    if not text:
        return []
    cues: list[Cue] = []
    for block in re.split(r"\r?\n\s*\r?\n", text):
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        start_text, _, end_text = lines[timing_index].partition("-->")
        content = lines[timing_index + 1:]
        if not content:
            continue
        cues.append(
            Cue(
                start=_srt_seconds(start_text),
                end=_srt_seconds(end_text),
                text="\n".join(content),
            )
        )
    return cues


def _parse_srt_timestamp_strict(text: str) -> float:
    match = re.fullmatch(r"\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*", text)
    if not match:
        raise ValueError(f"Invalid SRT timestamp: {text.strip()!r}")
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"Out-of-range SRT timestamp: {text.strip()!r}")
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def validate_srt(path: Path) -> tuple[list[Cue], list[str]]:
    """Parse and validate an external SRT subtitle file before importing it.

    Returns ``(cues, warnings)`` and raises ``ValueError`` if the file has no
    valid cues or contains malformed cue blocks or timestamps.
    """
    if not path.is_file():
        raise ValueError(f"Subtitle file not found: {path}")
    raw = path.read_text(encoding="utf-8-sig", errors="replace").strip()
    if not raw:
        raise ValueError(f"Subtitle file is empty: {path}")
    blocks = [b for b in re.split(r"\r?\n\s*\r?\n", raw) if b.strip()]
    if not blocks:
        raise ValueError(f"No valid SRT cues found in: {path}")
    cues: list[Cue] = []
    for idx, block in enumerate(blocks, start=1):
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            raise ValueError(f"Malformed SRT cue #{idx} in {path.name}: incomplete cue block.")
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            raise ValueError(f"Malformed SRT cue #{idx} in {path.name}: missing '-->' timing line.")
        if timing_index > 1 or (timing_index == 1 and not lines[0].strip().isdigit()):
            raise ValueError(f"Malformed SRT cue #{idx} in {path.name}: invalid cue header.")
        start_text, _, end_text = lines[timing_index].partition("-->")
        # Strip optional WebVTT/SRT positioning settings after the end timestamp.
        end_token = end_text.strip().split(None, 1)[0] if end_text.strip() else ""
        try:
            start_sec = _parse_srt_timestamp_strict(start_text)
            end_sec = _parse_srt_timestamp_strict(end_token)
        except ValueError as exc:
            raise ValueError(f"Invalid cue #{idx} in {path.name}: {exc}") from exc
        content = lines[timing_index + 1:]
        if not content:
            raise ValueError(f"Malformed SRT cue #{idx} in {path.name}: empty subtitle text.")
        if end_sec <= start_sec:
            raise ValueError(
                f"Invalid cue #{idx} in {path.name}: end ({end_sec:.3f}s) <= start ({start_sec:.3f}s)"
            )
        cues.append(Cue(start=start_sec, end=end_sec, text="\n".join(content)))
    warnings: list[str] = []
    overlaps = 0
    for idx in range(1, len(cues)):
        if cues[idx].start < cues[idx - 1].end - 0.01:
            overlaps += 1
    if overlaps:
        warnings.append(f"Imported SRT has {overlaps} overlapping cue(s).")
    return cues, warnings


def ass_timestamp(seconds: float) -> str:
    """ASS uses `H:MM:SS.cc` (centiseconds), not SRT milliseconds."""
    total = max(0, round(seconds * 100))
    hours, rem = divmod(total, 360000)
    minutes, rem = divmod(rem, 6000)
    whole, centis = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{whole:02d}.{centis:02d}"


def _ass_escape(text: str) -> str:
    # Keep braces from being interpreted as override blocks; `\N` is a hard line break.
    text = text.replace("\\", "\\\\")
    text = text.replace("{", "\\{").replace("}", "\\}")
    return text.replace("\n", "\\N")


def subtitle_border(settings: Settings, height: int | None) -> tuple[int, float, int]:
    """Return ``(BorderStyle, Outline, Shadow)`` for a subtitle style.

    ``outline`` (the default) draws white text with a black stroke and a soft
    shadow: it covers only the glyph edges, so the footage stays visible.
    ``box`` keeps the older translucent-black box, whose padding scales with the
    output height (``None`` for the legacy SRT path, which has no pixel context)
    unless ``subtitle_box_padding`` is set.
    ``none`` draws plain white text: no stroke, no shadow.
    """
    mode = normalize_subtitle_render(getattr(settings, "subtitle_render", "outline"))
    if mode == "box":
        configured_padding = float(getattr(settings, "subtitle_box_padding", 0.0) or 0.0)
        if configured_padding > 0:
            return 3, round(configured_padding, 1), 0
        return 3, max(1.0, round(height / 288.0, 1)) if height else 1.0, 0
    if mode == "none":
        return 1, 0.0, 0
    size = max(1, int(settings.subtitle_size))
    configured = float(getattr(settings, "subtitle_outline", 0.0) or 0.0)
    outline = configured if configured > 0 else max(1.5, round(size * 0.06, 1))
    shadow = max(1, round(size * 0.04))
    return 1, round(outline, 1), shadow


def write_ass(
    cues: list[Cue],
    path: Path,
    *,
    width: int,
    height: int,
    settings: Settings,
    horizontal_scales: Mapping[int, int] | None = None,
) -> None:
    """Write an ASS overlay whose PlayRes matches the output pixel resolution.

    `subtitle_size` and the margins are therefore real pixels: libass does not
    apply its default 384x288 scaling. Let libass wrap overwide lines while
    preserving the explicit line breaks and cue timings.
    """
    width = max(2, int(width))
    height = max(2, int(height))
    size = max(1, int(settings.subtitle_size))
    margin_v, margin_l, margin_r = subtitle_margins(settings)
    font = (settings.resolved_subtitle_font() or "Sans").replace(",", " ")
    border_style, outline, shadow = subtitle_border(settings, height)
    header = [
        "[Script Info]",
        "; generated by reachreel",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
            "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,"
            f"&H80000000,0,0,0,0,100,100,0,0,{border_style},{outline},{shadow},2,"
            f"{margin_l},{margin_r},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = []
    for index, cue in enumerate(cues):
        text = _ass_escape(cue.text)
        if horizontal_scales and index in horizontal_scales:
            text = rf"{{\fscx{horizontal_scales[index]}}}" + text
        events.append(
            f"Dialogue: 0,{ass_timestamp(cue.start)},{ass_timestamp(cue.end)},"
            f"Default,,0,0,0,,{text}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header + events) + "\n", encoding="utf-8")


@contextmanager
def _ffmpeg_on_path() -> Iterator[None]:
    """Ensure ReachReel's resolved FFmpeg directory is on PATH for mlx-whisper."""
    binary = find_ffmpeg()
    if not binary:
        yield
        return
    ffmpeg_dir = str(Path(binary).parent)
    previous = os.environ.get("PATH")
    parts = previous.split(os.pathsep) if previous else []
    if ffmpeg_dir in parts:
        yield
        return
    os.environ["PATH"] = f"{ffmpeg_dir}{os.pathsep}{previous}" if previous else ffmpeg_dir
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = previous


def _whisper_processor_repo(model: str) -> str:
    """Map legacy mlx-community Whisper weight repos to matching HF processor repos."""
    name = model.strip().split("/")[-1].lower()
    if name.startswith("whisper-"):
        for suffix in ("-fp16", "-q4", "-4bit", "-8bit", "-mlx", "-asr"):
            name = name.removesuffix(suffix)
        return f"openai/{name}"
    return "openai/whisper-large-v3-turbo"


def transcribe_whisper_audio(
    audio_path: Path,
    *,
    model: str,
    language: str = "zh",
    word_timestamps: bool = False,
    condition_on_previous_text: bool = True,
) -> dict[str, Any]:
    """Transcribe audio with mlx-audio's built-in Whisper backend (no torch/numba)."""
    from mlx_audio.stt.utils import load_model

    resolved_model = local_hf_model(model)
    with _ffmpeg_on_path():
        stt_model = load_model(resolved_model)
        if getattr(stt_model, "_processor", None) is None:
            from transformers import WhisperProcessor

            processor_repo = local_hf_model(_whisper_processor_repo(model))
            stt_model._processor = WhisperProcessor.from_pretrained(processor_repo)
        output = stt_model.generate(
            str(audio_path),
            language=language,
            word_timestamps=word_timestamps,
            condition_on_previous_text=condition_on_previous_text,
            return_timestamps=True,
            verbose=False,
        )
    if isinstance(output, dict):
        return output
    return {
        "text": str(getattr(output, "text", "") or ""),
        "segments": list(getattr(output, "segments", None) or []),
        "language": getattr(output, "language", language),
    }


def transcribe_with_mlx_whisper(
    audio_path: Path,
    *,
    model: str,
    language: str = "zh",
    retries: int = 1,
) -> dict[str, Any] | None:
    try:
        import mlx_audio.stt.utils  # noqa: F401
    except ImportError:
        LOG.warning("mlx-audio STT is not installed; using the TTS timeline for subtitles")
        return None
    LOG.info("Transcribing narration with mlx-audio Whisper (%s)...", model)
    attempts = max(1, retries + 1)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return transcribe_whisper_audio(
                audio_path,
                model=model,
                language=language,
                word_timestamps=True,
                condition_on_previous_text=False,
            )
        except Exception as exc:  # noqa: BLE001 - mlx/ffmpeg failures vary
            last_error = exc
            if attempt < attempts:
                wait = min(2**attempt, 5)
                LOG.warning(
                    "Whisper attempt %d/%d failed; retrying in %ss: %s",
                    attempt,
                    attempts,
                    wait,
                    exc,
                )
                time.sleep(wait)
    LOG.warning(
        "Whisper failed after %d attempts; falling back to the TTS timeline: %s",
        attempts,
        last_error,
    )
    return None


def _speech_windows(
    result: dict[str, Any],
    segments: list[NarrationSegment],
) -> list[tuple[float, float]]:
    """Refine each TTS segment's speech bounds with Whisper's detected speech."""
    whisper_segments = result.get("segments", []) or []
    windows: list[tuple[float, float]] = []
    for segment in segments:
        overlaps = [
            item for item in whisper_segments
            if float(item.get("end") or 0) > segment.start - 0.15
            and float(item.get("start") or 0) < segment.end + 0.15
        ]
        if not overlaps:
            windows.append((segment.start, segment.end))
            continue
        start = max(segment.start, min(float(item["start"]) for item in overlaps))
        end = min(segment.end, max(float(item["end"]) for item in overlaps))
        if end - start < 0.4:
            start, end = segment.start, segment.end
        windows.append((start, end))
    return windows


def build_subtitles(
    narration_wav: Path,
    segments: list[NarrationSegment],
    out_srt: Path,
    settings: Settings,
    *,
    asr_engine: str = "mlx-whisper",
    flags: list[QualityFlag] | None = None,
) -> list[Cue]:
    segments = [segment for segment in segments if segment.enabled]
    max_chars = settings.resolved_subtitle_max_chars()
    result = None
    if segments and asr_engine != "none":
        result = transcribe_with_mlx_whisper(
            narration_wav,
            model=settings.subtitle_model,
            language=resolve_subtitle_language(settings.subtitle_language, settings.content_language),
        )
        if result is None and flags is not None:
            flags.append(
                QualityFlag(
                    code="asr.fallback",
                    params={"engine": asr_engine, "model": settings.subtitle_model},
                    severity="warning",
                )
            )
    if result and settings.subtitle_text == "asr":
        cues = cues_from_asr(
            result,
            max_chars=max_chars,
            max_lines=settings.subtitle_max_lines,
            max_seconds=settings.subtitle_max_seconds,
        )
        if cues:
            LOG.info("Generated %d cues from ASR text", len(cues))
            write_srt(cues, out_srt)
            return cues
        if flags is not None:
            flags.append(
                QualityFlag(
                    code="asr.empty",
                    params={"engine": asr_engine},
                    severity="warning",
                )
            )
    if result:
        windows = _speech_windows(result, segments)
        cues = cues_from_timeline(
            segments,
            max_chars=max_chars,
            max_lines=settings.subtitle_max_lines,
            max_seconds=settings.subtitle_max_seconds,
            speech_windows=windows,
        )
        if cues:
            LOG.info("Generated %d cues from script text and Whisper timestamps", len(cues))
            write_srt(cues, out_srt)
            return cues
    cues = cues_from_timeline(
        segments,
        max_chars=max_chars,
        max_lines=settings.subtitle_max_lines,
        max_seconds=settings.subtitle_max_seconds,
    )
    LOG.info("Generated %d cues from the timeline", len(cues))
    write_srt(cues, out_srt)
    return cues
