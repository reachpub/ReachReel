"""Final render: burn subtitles, mux mixed audio, encode H.264."""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.config import Settings
from ..core.progress import emit_progress, has_progress_sink, path_progress, progress
from ..core.util import ffmpeg_bin, ffmpeg_full, run
from ..domain.cuts import CutList
from ..domain.models import Cue
from ..i18n import t
from .subtitles import read_srt, subtitle_margins, write_ass

LOG = logging.getLogger("reachreel.media.render")


def _escape_filter_path(path: Path) -> str:
    text = str(path.resolve()).replace("\\", "/")
    text = text.replace(":", "\\:").replace("'", "'\\\\\\''")
    return text


@lru_cache(maxsize=4)
def _supports_unicode_wrap(ffmpeg: str) -> bool:
    result = run([ffmpeg, "-hide_banner", "-h", "filter=subtitles"], check=False, timeout=10)
    return result.returncode == 0 and any(
        line.lstrip().startswith("wrap_unicode ") for line in result.stdout.splitlines()
    )


def generated_subtitle_filter(path: Path, ffmpeg: str) -> str:
    """Use Unicode break opportunities for generated ASS when FFmpeg supports them."""
    expression = f"subtitles=filename='{_escape_filter_path(path)}'"
    # FFmpeg enables Unicode wrapping by default for SRT, but not for native ASS.
    return f"{expression}:wrap_unicode=1" if _supports_unicode_wrap(ffmpeg) else expression


def _fit_generated_subtitles(
    path: Path, srt: Path, *, width: int, height: int, settings: Settings, ffmpeg: str,
) -> None:
    cues = read_srt(srt)
    _, left, right = subtitle_margins(settings)
    safe_width = width - left - right
    if not cues or safe_width <= 0:
        write_ass(cues, path, width=width, height=height, settings=settings)
        return

    # Give every distinct cue its own frame so brief and overlapping cues are
    # measured independently, at the same pixel size and font as the render.
    index_by_text = {text: i for i, text in enumerate(dict.fromkeys(cue.text for cue in cues))}
    samples = list(index_by_text)
    probe = path.with_name("subtitle-layout-probe.ass")
    scales: dict[int, int] = {}

    def overwide(indices: list[int]) -> list[int]:
        write_ass(
            [Cue(i, i + 1, samples[index]) for i, index in enumerate(indices)],
            probe, width=width, height=height, settings=settings,
            horizontal_scales={i: scales[index] for i, index in enumerate(indices) if index in scales},
        )
        vf = f"{generated_subtitle_filter(probe, ffmpeg)},bbox=min_val=20,metadata=print"
        result = run([
            ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-f", "lavfi",
            "-i", f"color=black:s={width}x{height}:r=1,format=yuv444p", "-vf", vf,
            "-frames:v", str(len(indices)), "-an", "-f", "null", "-",
        ], timeout=120)
        boxes = re.findall(
            r"frame:\s*\d+\s+pts:\s*(\d+)\s+pts_time:[^\n]*\n"
            r"[^\n]*lavfi\.bbox\.x1=(\d+)\n[^\n]*lavfi\.bbox\.x2=(\d+)",
            result.stderr,
        )
        return [
            indices[frame] for frame, x1, x2 in (map(int, box) for box in boxes)
            if x2 - x1 + 1 > safe_width or (left > 1 and x1 <= 1) or (right > 1 and x2 >= width - 2)
        ]

    overflow = overwide(list(range(len(samples))))
    # Unicode wrapping can leave Latin words and runs of punctuation unbroken.
    # Offer emergency breaks only on cues that failed normal layout.
    if overflow and _supports_unicode_wrap(ffmpeg):
        for index in overflow:
            samples[index] = re.sub(r"(?<=[!-~\uff01-\uff5e])(?=[!-~\uff01-\uff5e])", "\u200b", samples[index])
        overflow = overwide(overflow)

    # Some runs still cannot be broken, including on builds without Unicode
    # wrapping. Narrow just those cues horizontally and measure again.
    for scale in (75, 50, 25, 12, 6, 3, 1):
        if not overflow:
            break
        scales.update(dict.fromkeys(overflow, scale))
        overflow = overwide(overflow)

    cue_indices = [index_by_text[cue.text] for cue in cues]
    write_ass(
        [replace(cue, text=samples[index]) for cue, index in zip(cues, cue_indices)],
        path, width=width, height=height, settings=settings,
        horizontal_scales={
            i: scales[index] for i, index in enumerate(cue_indices) if index in scales
        },
    )


def output_dimensions(width: int, height: int, settings: Settings) -> tuple[int, int]:
    """Resolve the rendered frame size, matching `scale=-2:<height>`."""
    if settings.output_height <= 0 or height <= 0:
        return width, height
    out_height = int(settings.output_height)
    out_width = max(2, round(width * out_height / height))
    if out_width % 2:
        out_width += 1
    return out_width, out_height


def subtitle_style(settings: Settings) -> str:
    """Legacy SRT force_style.

    Kept for QA on workdirs rendered before ASS layout existed. New renders use
    `subtitles.ass`, where `subtitle_size` and margins are real output pixels.
    """
    from .subtitles import subtitle_border

    margin_v, margin_l, margin_r = subtitle_margins(settings)
    border_style, outline, shadow = subtitle_border(settings, None)
    return (
        f"FontName={settings.resolved_subtitle_font()},"
        f"FontSize={settings.subtitle_size},"
        "PrimaryColour=&H00FFFFFF,"
        "BackColour=&H80000000,"
        "OutlineColour=&H00000000,"
        f"BorderStyle={border_style},"
        f"Outline={outline},"
        f"Shadow={shadow},"
        "Alignment=2,"
        f"MarginV={margin_v},"
        f"MarginL={margin_l},"
        f"MarginR={margin_r},"
        "WrapStyle=2"
    )


def subtitle_track_language(settings: Settings) -> str:
    """ISO 639-2 code written to soft-subtitle track metadata."""
    return settings.content_profile().iso639_2 or "und"


def unscaled_source_warning(info, settings: Settings) -> str | None:
    """Warn when a large source is rendered at its original size.

    ``output_height = 0`` keeps the source resolution, which is fine for 1080p
    footage but produces a huge file and comparatively tiny subtitles for 4K
    input. Returning the message keeps the rule testable without FFmpeg.
    """
    if settings.output_height:
        return None
    if min(int(info.width or 0), int(info.height or 0)) <= 1080:
        return None
    return (
        f"Source is {info.width}x{info.height} and output_height is 0, so the output "
        f"stays at source resolution: the file will be large and {settings.subtitle_size}px "
        "subtitles look small on a 4K frame. Pass --height 1080 to downscale."
    )


def video_cut_filter_graph(cuts: CutList, post_filters: list[str] | None = None) -> str:
    """Build an FFmpeg ``filter_complex`` graph applying hard cuts to ``[0:v]`` -> ``[vout]``."""
    tail = [item for item in (post_filters or []) if item]
    if cuts.in_source_order:
        selection = []
        clock = []
        cursor = 0
        for clip in cuts.clips:
            start, end = round(clip.start * 1_000_000), round(clip.end * 1_000_000)
            selection.append(f"gte(pts,{start})*lt(pts,{end})")
            # Present the first retained frame at the join and map later frames
            # from their original PTS. A video-only concat estimates the join
            # from frame spacing, which drifts away from the audio edit clock.
            clip_time = f"if(isnan(PREV_INPTS)+lt(PREV_INPTS,{start}),{cursor},PTS+({cursor - start}))"
            clock.append(f"if(gte(PTS,{start})*lt(PTS,{end}),{clip_time},0)")
            cursor += end - start
        chain = ",".join(["settb=AVTB", f"select='{'+'.join(selection)}'", f"setpts='{'+'.join(clock)}'", *tail])
        return f"[0:v]{chain}[vout]"

    count = len(cuts.clips)
    splits = "".join(f"[v_s{idx}]" for idx in range(count))
    parts = [f"[0:v]settb=AVTB,split={count}{splits}"]
    concat_inputs: list[str] = []
    for idx, clip in enumerate(cuts.clips):
        parts.append(
            f"[v_s{idx}]trim=start={clip.start:.3f}:end={clip.end:.3f},"
            f"setpts=PTS-STARTPTS[v_c{idx}]"
        )
        concat_inputs.append(f"[v_c{idx}]")
    if tail:
        parts.append(f"{''.join(concat_inputs)}concat=n={count}:v=1:a=0[v_cat]")
        parts.append(f"[v_cat]{','.join(tail)}[vout]")
    else:
        parts.append(f"{''.join(concat_inputs)}concat=n={count}:v=1:a=0[vout]")
    return ";".join(parts)


def render(
    *,
    video: Path,
    audio: Path,
    subtitles: Path,
    out: Path,
    settings: Settings,
    burn: bool = True,
    cuts: CutList | None = None,
) -> bool:
    """Publish the render only after encoding succeeds."""
    LOG.info("%s", path_progress(t("stage.render"), video.resolve()))
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".reachreel-render-") as directory:
        staging = Path(directory)
        movie = staging / out.name
        generated_ass = staging / "subtitles.ass"
        burned = _render(
            video=video, audio=audio, subtitles=subtitles, out=movie, settings=settings,
            burn=burn, generated_ass=generated_ass, cuts=cuts,
        )
        LOG.info("%s", path_progress(t("progress.render_saving"), out))
        if generated_ass.is_file():
            generated_ass.replace(subtitles.with_suffix(".ass"))
        movie.replace(out)
    LOG.info("%s", path_progress(t("progress.render_done"), out))
    return burned


def _render(
    *,
    video: Path,
    audio: Path,
    subtitles: Path,
    out: Path,
    settings: Settings,
    burn: bool,
    generated_ass: Path,
    cuts: CutList | None = None,
) -> bool:
    from ..core.util import ffprobe_duration

    if not video.exists():
        raise RuntimeError(f"Source video not found: {video}")
    duration = ffprobe_duration(audio)
    ffmpeg = ffmpeg_full() if burn else ffmpeg_bin()
    burned = bool(burn and ffmpeg and "subtitles" in _filters(ffmpeg))
    if burn and not burned:
        LOG.warning(
            "This ffmpeg build has no subtitles filter, so hard subtitles cannot be burned in. "
            "Install: brew install ffmpeg-full"
        )

    from .scenes import probe_video

    info = probe_video(video)
    warning = unscaled_source_warning(info, settings)
    if warning:
        LOG.warning(warning)

    # Keep the adjusted VFR timestamps through the encoder. An explicit fps
    # filter still produces the requested constant-rate output.
    clock_args = ["-fps_mode:v", "passthrough", "-enc_time_base:v", "1:90000"] if (
        cuts is not None and cuts.clips and cuts.in_source_order and not settings.output_fps
    ) else []

    if burned:
        out_width, out_height = output_dimensions(info.width, info.height, settings)
        if settings.subtitle_size < 24:
            LOG.warning(
                "subtitle_size=%d is interpreted as output pixels and may be too small; try 40-60",
                settings.subtitle_size,
            )
        if subtitles.suffix.lower() == ".srt":
            # Always rebuild the ASS overlay so CLI overrides (e.g. --subtitle-size)
            # take effect even when an old ASS file exists.
            _fit_generated_subtitles(
                generated_ass,
                subtitles,
                width=out_width,
                height=out_height,
                settings=settings,
                ffmpeg=ffmpeg,
            )
            ass_path = generated_ass
            subtitle_filter = generated_subtitle_filter(ass_path, ffmpeg)
        else:
            ass_path = subtitles
            subtitle_filter = f"subtitles=filename='{_escape_filter_path(ass_path)}'"
        LOG.info("Hard subtitle layout: %s (%dx%d)", ass_path.name, out_width, out_height)
        vf_parts: list[str] = []
        if settings.output_height:
            vf_parts.append(f"scale=-2:{settings.output_height}:flags=lanczos")
        if settings.output_fps:
            vf_parts.append(f"fps={settings.output_fps:g}")
        vf_parts.append(subtitle_filter)
        if cuts is not None and cuts.clips:
            filter_args = ["-filter_complex", video_cut_filter_graph(cuts, vf_parts)]
            video_map = "[vout]"
        else:
            filter_args = ["-vf", ",".join(vf_parts)]
            video_map = "0:v:0"
        cmd = [
            str(ffmpeg or ffmpeg_bin()),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video),
            "-i",
            str(audio),
            *filter_args,
            "-map",
            video_map,
            "-map",
            "1:a:0",
            *clock_args,
            "-c:v",
            "libx264",
            "-crf",
            str(settings.resolved_crf()),
            "-preset",
            settings.preset,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            settings.audio_bitrate,
            "-t",
            f"{duration:.3f}",
            "-movflags",
            "+faststart",
            str(out),
        ]
    else:
        # Soft-subtitle fallback: keep the SRT next to the movie.
        subtitle_input = []
        subtitle_args = []
        if subtitles.suffix.lower() != ".srt" or subtitles.read_text(encoding="utf-8-sig", errors="replace").strip():
            subtitle_input = ["-i", str(subtitles)]
            subtitle_args = ["-map", "2:s:0", "-c:s", "mov_text", "-metadata:s:s:0",
                             f"language={subtitle_track_language(settings)}"]
        vf_parts = []
        if settings.output_height:
            vf_parts.append(f"scale=-2:{settings.output_height}:flags=lanczos")
        if settings.output_fps:
            vf_parts.append(f"fps={settings.output_fps:g}")
        if cuts is not None and cuts.clips:
            filter_args = ["-filter_complex", video_cut_filter_graph(cuts, vf_parts)]
            video_map = "[vout]"
        else:
            filter_args = ["-vf", ",".join(vf_parts)] if vf_parts else []
            video_map = "0:v:0"
        cmd = [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video),
            "-i",
            str(audio),
            *subtitle_input,
            *filter_args,
            "-map",
            video_map,
            "-map",
            "1:a:0",
            *subtitle_args,
            *clock_args,
            "-c:v",
            "libx264",
            "-crf",
            str(settings.resolved_crf()),
            "-preset",
            settings.preset,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            settings.audio_bitrate,
            "-t",
            f"{duration:.3f}",
            "-movflags",
            "+faststart",
            str(out),
        ]

    _encode(cmd, out.parent / "ffmpeg-progress.txt", duration)
    return burned


def _encode(cmd: list[str], progress_path: Path, duration: float) -> None:
    if not duration > 0 or (not LOG.isEnabledFor(logging.INFO) and not has_progress_sink()):
        run(cmd, timeout=3600)
        return

    # FFmpeg writes to a private file so the normal subprocess timeout and error handling apply.
    progress_path.touch()
    with progress_path.open(encoding="utf-8", errors="replace") as stream:
        percent = 0
        emit_progress(percent, 100)
        pending = ""

        def poll() -> str | None:
            nonlocal pending, percent
            data, _, pending = (pending + stream.read()).rpartition("\n")
            latest = percent
            for line in data.splitlines():
                key, _, value = line.partition("=")
                if key == "out_time_us" and value.isdecimal():
                    latest = max(latest, min(99, int(100 * int(value) / (duration * 1_000_000))))
            if latest == percent:
                return None
            percent = latest
            emit_progress(percent, 100)
            return t("progress.encoding", percent=percent)

        cmd = [cmd[0], "-nostats", "-progress", f"file:{progress_path}", *cmd[1:]]
        with progress(t("progress.encoding", percent=percent), poll=poll):
            run(cmd, timeout=3600)


def _filters(ffmpeg: str) -> set[str]:
    from ..core.util import ffmpeg_filters

    return ffmpeg_filters(ffmpeg)
