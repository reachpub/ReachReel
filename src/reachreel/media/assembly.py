"""Prepare one analysis source from an ordered list of independent video files.

Existing cuts and renders operate on one source clock. Assembly creates that
clock before analysis and records the mapping back to the originals.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from itertools import pairwise
from math import ceil, floor, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.util import ffmpeg_bin, ffprobe_bin, ffprobe_json, run, sha1_text
from ..domain.models import VideoInfo
from ..i18n import t
from .scenes import probe_video

ASSEMBLY_VERSION = 2
_SAMPLE_RATE = 48000
_FRAME_RATES = (24, 25, 30, 50, 60)
_EDGE_WINDOW = 0.7
_SILENCE_EVENT = re.compile(r"silence_(start|end):\s*(-?[\d.]+)")


@dataclass(frozen=True)
class SourceClip:
    path: Path
    start: float | None
    end: float | None


@dataclass(frozen=True)
class JoinDetail:
    join: int
    x: float
    y: float
    zoom: float
    seconds: float

    def validate(self, count: int) -> None:
        if not (1 <= self.join < count and 0 <= self.x <= 1 and 0 <= self.y <= 1
                and 1 < self.zoom <= 3 and 0 < self.seconds <= 3):
            raise ValueError(t("batch.join_detail_bounds", count=count - 1))


@dataclass(frozen=True)
class AssemblyClip:
    info: VideoInfo
    start: float
    end: float
    first_frame: int
    end_frame: int


@dataclass(frozen=True)
class AssemblyPlan:
    clips: tuple[AssemblyClip, ...]
    fps: int
    width: int
    height: int
    audio_fade: float = 0.0
    details: tuple[JoinDetail, ...] = ()

    @property
    def duration(self) -> float:
        return self.clips[-1].end_frame / self.fps

    def ranges(self) -> list[dict]:
        return [{
            "path": clip.info.path,
            "start_sec": clip.start,
            "end_sec": clip.end,
            "sequence_start_frame": clip.first_frame,
            "sequence_end_frame": clip.end_frame,
            "sequence_start_sec": clip.first_frame / self.fps,
            "sequence_end_sec": clip.end_frame / self.fps,
        } for clip in self.clips]

    def joins(self) -> list[dict]:
        details = {detail.join: detail for detail in self.details}
        return [{
            "id": index,
            "time_sec": left.end_frame / self.fps,
            "audio_fade_sec": _fade_samples(self, left, right) / _SAMPLE_RATE,
            **({"detail": asdict(details[index])} if index in details else {}),
        } for index, (left, right) in enumerate(pairwise(self.clips), 1)]


def assembly_tool_key() -> str:
    return sha1_text("\n".join(run([binary, "-version"], timeout=15).stdout
                               for binary in (ffmpeg_bin(), ffprobe_bin())))


def plan_assembly(
    clips: list[SourceClip], *, audio_fade: float = 0.0, details: tuple[JoinDetail, ...] = (),
    canvas: tuple[int, int, int] | None = None,
) -> AssemblyPlan:
    if not clips or not 0 <= audio_fade <= 1:
        raise ValueError(t("batch.join_fade_bounds"))
    for detail in details:
        detail.validate(len(clips))
    inspected = []
    for clip in clips:
        metadata = ffprobe_json(clip.path)
        info = probe_video(clip.path, metadata=metadata)
        video = next(row for row in metadata["streams"]
                     if row.get("codec_type") == "video" and not row.get("disposition", {}).get("attached_pic"))
        # Container duration can include a longer audio track.
        duration = info.duration
        if video.get("duration") not in {None, "N/A"}:
            duration = min(duration, float(video["duration"]))
        start = clip.start if clip.start is not None else 0.0
        end = clip.end if clip.end is not None else duration
        if not (isfinite(start) and isfinite(end) and 0 <= start < min(end, duration)
                and end <= duration + 0.001):
            raise ValueError(t("batch.join_range", path=clip.path, duration=duration))
        inspected.append((info, start, min(end, duration)))
    first = inspected[0][0]
    width, height, rate = canvas or (
        max(2, first.width // 2 * 2), max(2, first.height // 2 * 2),
        min(_FRAME_RATES, key=lambda value: abs(value - first.fps)),
    )
    cursor = 0
    ranges = []
    for info, start, end in inspected:
        frames = max(1, ceil((end - start) * rate - 1e-8))
        ranges.append(AssemblyClip(info, start, end, cursor, cursor + frames))
        cursor += frames
    return AssemblyPlan(tuple(ranges), rate, width, height, audio_fade, details)


def _fade_samples(plan: AssemblyPlan, left: AssemblyClip, right: AssemblyClip) -> int:
    if not (left.info.has_audio and right.info.has_audio):
        return 0
    limit = min(left.end_frame - left.first_frame, right.end_frame - right.first_frame)
    return min(round(plan.audio_fade * _SAMPLE_RATE), limit * (_SAMPLE_RATE // plan.fps)) // 2 * 2


def _video_detail(
    index: int, plan: AssemblyPlan, detail: JoinDetail, frames: int,
) -> list[str]:
    width, height = plan.width, plan.height
    crop_w, crop_h = max(2, int(width / detail.zoom) // 2 * 2), max(2, int(height / detail.zoom) // 2 * 2)
    x = min(width - crop_w, max(0, round(detail.x * width - crop_w / 2))) // 2 * 2
    y = min(height - crop_h, max(0, round(detail.y * height - crop_h / 2))) // 2 * 2
    count = min(frames, max(1, round(detail.seconds * plan.fps)))
    crop = f"crop={crop_w}:{crop_h}:{x}:{y},scale={width}:{height}:flags=lanczos,setsar=1"
    if count == frames:
        return [f"[raw{index}]{crop}[v{index}]"]
    return [
        f"[raw{index}]split[close{index}][wide{index}]",
        f"[close{index}]trim=end_frame={count},{crop}[zoom{index}]",
        f"[wide{index}]trim=start_frame={count},setpts=PTS-STARTPTS[rest{index}]",
        f"[zoom{index}][rest{index}]concat=n=2:v=1:a=0,setpts=N/({plan.fps}*TB)[v{index}]",
    ]


def assemble_sources(plan: AssemblyPlan, destination: Path) -> None:
    rate, width, height = plan.fps, plan.width, plan.height
    args = [ffmpeg_bin(), "-hide_banner", "-v", "error", "-nostdin", "-y", "-filter_complex_threads", "1"]
    filters = []
    pads = []
    has_audio = any(clip.info.has_audio for clip in plan.clips)
    fades = [0, *(_fade_samples(plan, a, b) for a, b in pairwise(plan.clips)), 0]
    details = {detail.join: detail for detail in plan.details}
    for index, clip in enumerate(plan.clips):
        duration = clip.end - clip.start
        frames = clip.end_frame - clip.first_frame
        lead, tail = fades[index] // 2, fades[index + 1] // 2
        seek = max(0.0, clip.start - lead / _SAMPLE_RATE)
        picture_offset = clip.start - seek
        args.extend(["-ss", f"{seek:.9f}", "-t", f"{duration + picture_offset + 1:.9f}", "-i", clip.info.path])
        start_pts = f"setpts=PTS-{picture_offset:.9f}/TB," if picture_offset else ""
        label = f"raw{index}" if index in details else f"v{index}"
        filters.append(
            f"[{index}:V:0]trim=start={picture_offset:.9f}:end={picture_offset + duration:.9f},{start_pts}"
            f"fps={rate}:start_time=0:eof_action=pass,"
            f"scale=w='max(2,trunc(min({width},{height}*dar)/2)*2)':"
            f"h='max(2,trunc(min({height},{width}/dar)/2)*2)',setsar=1,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p,"
            f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames},setpts=N/({rate}*TB)[{label}]"
        )
        if index in details:
            filters.extend(_video_detail(index, plan, details[index], frames))
        if clip.info.has_audio:
            audio_end = duration + picture_offset + tail / _SAMPLE_RATE
            source = f"[{index}:a:0]aresample={_SAMPLE_RATE}:async=1:first_pts=0,atrim=duration={audio_end:.9f}"
            if missing := max(0, lead - round(picture_offset * _SAMPLE_RATE)):
                source += f",adelay={missing}S:all=1"
            source += ",apad"
        else:
            source = f"anullsrc=r={_SAMPLE_RATE}:cl=stereo"
        samples = frames * (_SAMPLE_RATE // rate) + lead + tail
        filters.append(
            f"{source},aformat=sample_rates={_SAMPLE_RATE}:channel_layouts=stereo,"
            f"atrim=end_sample={samples},asetpts=N/SR/TB[a{index}]"
        )
        pads.append(f"[v{index}]")
    filters.append(f"{''.join(pads)}concat=n={len(plan.clips)}:v=1:a=0,setpts=N/({rate}*TB)[vout]")
    audio_out = "a0"
    for index, fade in enumerate(fades[1:-1], 1):
        join = f"acrossfade=ns={fade}:c1=tri:c2=tri" if fade else "concat=n=2:v=0:a=1"
        filters.append(f"[{audio_out}][a{index}]{join}[combined{index}]")
        audio_out = f"combined{index}"
    if not has_audio:
        filters.append(f"[{audio_out}]anullsink")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[vout]", "-c:v", "libx264",
                 "-preset", "fast", "-crf", "17", "-r", str(rate), "-movflags", "+faststart"])
    if has_audio:
        args.extend(["-map", f"[{audio_out}]", "-c:a", "aac", "-b:a", "192k"])

    with TemporaryDirectory(dir=destination.parent, prefix=".assembly-") as temporary:
        staged = Path(temporary) / "source.mp4"
        run([*args, staged], timeout=max(120, min(7200, 60 + 6 * plan.duration)))
        metadata = ffprobe_json(staged)
        video = next(row for row in metadata["streams"] if row.get("codec_type") == "video")
        if int(video.get("nb_frames") or 0) != plan.clips[-1].end_frame:
            raise RuntimeError(t("batch.join_duration"))
        if has_audio:
            audio = next(row for row in metadata["streams"] if row.get("codec_type") == "audio")
            if abs(float(audio["duration"]) - plan.duration) >= 1 / rate:
                raise RuntimeError(t("batch.join_duration"))
        staged.replace(destination)


def _quiet_edge(clip: AssemblyClip, *, tail: bool) -> float:
    """Measure a short silent edge, including a gap between picture and audio."""
    if not clip.info.has_audio:
        return 0.0
    window = min(_EDGE_WINDOW, clip.end - clip.start)
    start = clip.end - window if tail else clip.start
    proc = run([
        ffmpeg_bin(), "-nostdin", "-hide_banner", "-v", "info", "-ss", f"{start:.9f}", "-i", clip.info.path,
        "-vn", "-t", f"{window:.9f}", "-af", f"apad=whole_dur={window:.9f},silencedetect=n=-55dB:d=0.04",
        "-f", "null", "-",
    ], timeout=30)
    events = [(kind, float(value)) for kind, value in _SILENCE_EVENT.findall(proc.stderr)]
    for (kind, left), (end_kind, right) in pairwise(events):
        if kind == "start" and end_kind == "end":
            if tail and right >= window - 0.02:
                return max(0, window - left)
            if not tail and left <= 0.02:
                return min(window, right)
    return 0.0


def render_join_previews(plan: AssemblyPlan, directory: Path) -> list[dict]:
    """Render short playable excerpts and optional alternatives before committing to a join."""
    canvas = (plan.width, plan.height, plan.fps)
    previews = []
    for join, (left, right) in zip(plan.joins(), pairwise(plan.clips), strict=True):
        index = join["id"]
        existing = next((detail for detail in plan.details if detail.join == index), None)
        window = [
            SourceClip(Path(left.info.path), max(left.start, left.end - 1.0), left.end),
            SourceClip(Path(right.info.path), right.start, min(right.end, right.start + 1.4)),
        ]
        snippet = plan_assembly(window, audio_fade=plan.audio_fade,
                                details=(replace(existing, join=1),) if existing else (), canvas=canvas)
        path = directory / f"join-{index:02d}.mp4"
        assemble_sources(snippet, path)
        suggestion = {}
        half = plan.audio_fade / 2
        tail, lead = _quiet_edge(left, tail=True), _quiet_edge(right, tail=False)
        if 0.04 <= tail < _EDGE_WINDOW - 0.04:
            end = floor((left.end - tail - half) * plan.fps) / plan.fps
            if end > left.start:
                suggestion["left_end_sec"] = round(end, 3)
        if 0.04 <= lead < _EDGE_WINDOW - 0.04:
            start = ceil((right.start + lead + half) * plan.fps) / plan.fps
            if start < right.end:
                suggestion["right_start_sec"] = round(start, 3)
        detail = None
        if not existing and (left.info.width > left.info.height) == (right.info.width > right.info.height):
            candidate = JoinDetail(1, 0.5, 0.5, 1.45, 0.8)
            alternative = directory / f"join-{index:02d}-detail.mp4"
            assemble_sources(replace(snippet, details=(candidate,)), alternative)
            detail = {"path": alternative.name, "detail": asdict(replace(candidate, join=index))}
        previews.append({
            **join,
            "path": path.name,
            "preview_join_sec": snippet.clips[0].end_frame / plan.fps,
            "audio_trim_suggestion": suggestion,
            **({"detail_preview": detail} if detail else {}),
        })
    return previews
