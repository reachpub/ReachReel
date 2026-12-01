"""Opt-in fixtures for scene detection and audio-track probing.

Both tests only need FFmpeg: they build tiny clips with known cut points and
known audio layouts, then assert what ``detect_scenes`` / ``probe_video``
report. No Ollama, Whisper, Kokoro, or ``say``.

    REACHREEL_INTEGRATION=1 python -m unittest tests.integration.test_scenes -v
"""
from __future__ import annotations

import itertools
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from reachreel.core.config import Settings
from reachreel.core.util import ffmpeg_bin, ffprobe_json, find_ffmpeg, find_ffprobe, run
from reachreel.domain.models import Scene
from reachreel.media.render import output_dimensions
from reachreel.media.scene_changes import _registered_tail
from reachreel.media.scenes import (
    _grab_frame,
    crop_frame,
    detect_scenes,
    detect_stationary_edge,
    detect_stationary_intervals,
    extract_frames,
    load_scenes,
    probe_video,
    sample_source_frames,
    save_scenes,
)

ENABLED = os.environ.get("REACHREEL_INTEGRATION") == "1"

COLOR_CUTS = (2.0, 4.0)
CLIP_SECONDS = 6.0
# Hard cuts between solid colors are unambiguous; allow FFmpeg's keyframe
# rounding to move the reported timestamp.
CUT_TOLERANCE = 0.3


def _build_color_clip(path: Path) -> None:
    """Three 2-second solid-color segments, so the cuts are known exactly."""
    graph = (
        "color=c=red:s=320x180:r=24:d=2[a];"
        "color=c=blue:s=320x180:r=24:d=2[b];"
        "color=c=white:s=320x180:r=24:d=2[c];"
        "[a][b][c]concat=n=3:v=1:a=0[v]"
    )
    run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )


@unittest.skipUnless(
    ENABLED, "set REACHREEL_INTEGRATION=1 to run the scene detection fixtures"
)
@unittest.skipUnless(
    find_ffmpeg() and find_ffprobe(),
    "ffmpeg and ffprobe are required",
)
class SceneDetectionTest(unittest.TestCase):
    def test_camera_registered_tail_preserves_small_independent_motion_at_the_border(self) -> None:
        source = np.random.default_rng(4).integers(89, 151, (180, 320, 3), dtype=np.uint8)
        cv2.rectangle(source, (104, 104), (176, 152), (153, 149, 164), -1)
        cv2.circle(source, (212, 43), 22, (98, 85, 106), -1)
        source[:, :18] = source[:, -18:] = 120
        source[80:100] = 120
        reference = cv2.GaussianBlur(source, (7, 7), 1.25)
        times = [round(index * .04, 3) for index in range(51)]

        def pictures(disturbed: bool, *, shared_motion: bool = True) -> np.ndarray:
            frames = []
            for index in range(len(times)):
                image = reference.copy()
                if disturbed and 18 <= index <= 38:
                    image[120:127, 3 + (index % 6):10 + (index % 6)] = (24, 230, 24)
                near = round(index * .18)
                far = round(index * .10) if shared_motion else 0
                for start, end, shift in ((0, 90, far), (90, 180, near)):
                    transform = np.float32(((1, 0, shift), (0, 1, 0)))
                    image[start:end] = cv2.warpAffine(image[start:end], transform, (320, 90),
                                                      borderMode=cv2.BORDER_REPLICATE)
                frames.append(image)
            return np.asarray(frames)

        hold = _registered_tail(times, pictures(False), tolerance=.05)
        self.assertIsNotNone(hold)
        self.assertEqual(hold.interval, (0, 2))
        self.assertGreaterEqual(hold.camera_motion_px, 5)
        self.assertIsNone(_registered_tail(times, pictures(True), tolerance=.05))
        self.assertIsNone(_registered_tail(times, pictures(False, shared_motion=False), tolerance=.05))

    def test_stationarity_accepts_light_noise_and_rejects_small_moving_detail(self) -> None:
        noisy = self.tmp / "stationary-noise.mp4"
        disturbed_tail = self.tmp / "stationary-noise-tail-motion.mp4"
        moving = self.tmp / "stationary-small-object.mp4"
        drifting = self.tmp / "stationary-camera-drift.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=3",
            "-vf", "trim=end_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=71,noise=alls=8:allf=t+u",
            "-c:v", "libx264", "-crf", "0", noisy,
        ], timeout=30)
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=480x180:rate=24:duration=3",
            "-vf", "trim=end_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=71,crop=320:180:x='32+2*t':y=0",
            "-c:v", "libx264", "-crf", "0", drifting,
        ], timeout=30)
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=gray:s=320x180:r=24:d=3",
            "-f", "lavfi", "-i", "color=white:s=6x6:r=24:d=3",
            "-filter_complex", "[0:v][1:v]overlay=x='70+6*t':y=72", "-c:v", "libx264", "-crf", "0", moving,
        ], timeout=30)
        holds = detect_stationary_intervals(noisy, 0, 3, tolerance=.05)
        self.assertTrue(any(end - start >= 2.8 for start, end in holds), holds)
        self.assertEqual(detect_stationary_edge(noisy, 0, 3, leading=True, tolerance=.05), holds[0])
        self.assertEqual(detect_stationary_edge(noisy, 0, 3, leading=False, tolerance=.05), holds[-1])
        run([
            ffmpeg_bin(), "-v", "error", "-i", noisy,
            "-vf", "drawbox=x=40:y=40:w=12:h=12:c=white:t=fill:enable='gte(t,2.958)'",
            "-c:v", "libx264", "-crf", "0", disturbed_tail,
        ], timeout=30)
        self.assertIsNone(detect_stationary_edge(disturbed_tail, 0, 3, leading=False, tolerance=.10))
        self.assertEqual(detect_stationary_intervals(moving, 0, 3, tolerance=.05), [])
        pans = detect_stationary_intervals(drifting, 0, 3, tolerance=.05)
        self.assertTrue(all(end - start < 1.75 for start, end in pans), pans)

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="reachreel-scenes-"))
        cls.video = cls.tmp / "切点 三色.mp4"
        _build_color_clip(cls.video)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_detects_known_cut_points(self):
        scenes = detect_scenes(self.video, CLIP_SECONDS)
        self.assertEqual(len(scenes), 3, [f"{s.start}-{s.end}" for s in scenes])

        self.assertAlmostEqual(scenes[0].start, 0.0, places=3)
        self.assertAlmostEqual(scenes[-1].end, CLIP_SECONDS, places=1)
        for scene, expected in zip(scenes[1:], COLOR_CUTS, strict=True):
            self.assertLessEqual(
                abs(scene.start - expected),
                CUT_TOLERANCE,
                f"cut reported at {scene.start}, expected about {expected}",
            )

        # Scenes must tile the source with no gaps or overlaps.
        for previous, current in itertools.pairwise(scenes):
            self.assertAlmostEqual(previous.end, current.start, places=3)
        self.assertEqual([scene.id for scene in scenes], [1, 2, 3])
        self.assertEqual([scene.source_start_kind for scene in scenes], ["source_start", "picture_change", "picture_change"])
        self.assertEqual([scene.source_end_kind for scene in scenes], ["picture_change", "picture_change", "source_end"])

    def test_visibility_crop_keeps_the_target_aspect_ratio(self):
        scene = Scene(1, 0.0, 1.0)
        _, original = sample_source_frames(self.video, scene, [0.3], width=320)[0]
        cropped = crop_frame(original, (750, 750, 1000, 1000))
        self.assertIsNotNone(cropped)
        self.assertNotEqual(cropped, original)
        pixels = self.tmp / "crop.jpg"
        pixels.write_bytes(cropped)
        region = ffprobe_json(pixels)["streams"][0]
        self.assertAlmostEqual(320 / 180, region["width"] / region["height"], delta=0.05)
        self.assertGreater(region["width"], 80)

    def test_min_len_merges_short_scenes(self):
        for settings in ({"min_len": 3.0}, {"max_scenes": 1}):
            with self.subTest(settings=settings):
                scenes = detect_scenes(self.video, CLIP_SECONDS, **settings)
                self.assertEqual(len(scenes), 1)
                self.assertAlmostEqual(scenes[0].start, 0.0, places=3)
                self.assertAlmostEqual(scenes[0].end, CLIP_SECONDS, places=1)
                self.assertEqual([item["time"] for item in scenes[0].picture_changes], [2.0, 4.0])
                artifact = self.tmp / "grouped-scene.json"
                save_scenes(artifact, probe_video(self.video), scenes)
                self.assertEqual(load_scenes(artifact)[1], scenes)

    def test_max_len_splits_long_scenes(self):
        scenes = detect_scenes(self.video, CLIP_SECONDS, max_len=1.0)
        self.assertGreaterEqual(len(scenes), 6)
        for previous, current in itertools.pairwise(scenes):
            self.assertAlmostEqual(previous.end, current.start, places=3)
        self.assertAlmostEqual(scenes[-1].end, CLIP_SECONDS, places=1)
        self.assertEqual([scene.start for scene in scenes if scene.source_start_kind == "analysis_window"], [1.0, 3.0, 5.0])

    def test_one_frame_flash_is_recorded_without_splitting_an_unchanged_view(self):
        flash = self.tmp / "flash.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=4",
            "-vf", "drawbox=x=0:y=0:w=iw:h=ih:c=white:t=fill:enable='eq(n,48)'",
            "-c:v", "libx264", str(flash),
        ], timeout=30)
        scenes = detect_scenes(flash, 4)
        scene, = scenes
        self.assertEqual((scene.start, scene.end), (0.0, 4.0))
        self.assertTrue(scene.picture_changes)
        self.assertTrue(all(item["kind"] == "flash" for item in scene.picture_changes))

    def test_fast_pan_and_a_jump_edit_from_the_same_view_are_distinguished(self):
        panorama = self.tmp / "panorama.png"
        tiles = np.random.default_rng(251).choice([16, 235], (90, 1600)).astype(np.uint8)
        self.assertTrue(cv2.imwrite(str(panorama), tiles.repeat(2, 0).repeat(2, 1)))
        for name, position, expected in (
            ("continuous", "max(n-24,0)*28", "continuous_camera_motion"),
            ("jump", "if(gte(n,48),28,0)", "picture_change"),
        ):
            with self.subTest(name=name):
                path = self.tmp / f"{name}.mp4"
                run([
                    ffmpeg_bin(), "-v", "error", "-loop", "1", "-framerate", "24", "-i", str(panorama),
                    "-t", "4", "-vf", f"crop=320:180:x='{position}':y=0", "-c:v", "libx264", "-crf", "12",
                    "-pix_fmt", "yuv420p", str(path),
                ], timeout=30)
                scenes = detect_scenes(path, 4)
                change, = [event for scene in scenes for event in scene.picture_changes]
                self.assertEqual(change["kind"], expected)
                self.assertEqual(len(scenes), 1 if name == "continuous" else 2)

        flashed = self.tmp / "moving flash.mp4"
        softened = self.tmp / "softened.png"
        self.assertTrue(cv2.imwrite(str(softened), cv2.GaussianBlur(cv2.imread(str(panorama)), (0, 0), 2)))
        run([
            ffmpeg_bin(), "-v", "error", "-loop", "1", "-framerate", "24", "-i", str(softened), "-t", "4",
            "-vf", "crop=320:180:x='n*2':y=0,drawbox=x=0:y=0:w=iw:h=ih:c=white:t=fill:enable='eq(n,48)'",
            "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(flashed),
        ], timeout=30)
        scene, = detect_scenes(flashed, 4)
        event, = scene.picture_changes
        self.assertEqual(event["kind"], "flash")

    def test_a_two_frame_insert_remains_visible_to_review_without_leaving_a_window_gap(self):
        path = self.tmp / "short insert.mp4"
        graph = (
            "color=c=red:s=320x180:r=24:d=1[a];color=c=blue:s=320x180:r=24:d=0.083[b];"
            "color=c=white:s=320x180:r=24:d=2[c];[a][b][c]concat=n=3:v=1:a=0[v]"
        )
        run([ffmpeg_bin(), "-v", "error", "-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", str(path)],
            timeout=30)
        duration = probe_video(path).duration
        scenes = detect_scenes(path, duration)
        self.assertEqual(scenes[0].start, 0.0)
        self.assertEqual(scenes[-1].end, round(duration, 3))
        self.assertTrue(all(left.end == right.start for left, right in itertools.pairwise(scenes)))
        self.assertEqual([event["time"] for scene in scenes for event in scene.picture_changes], [1.0, 1.083])

    def test_low_score_cross_dissolve_records_its_source_interval(self):
        path = self.tmp / "dissolve.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=24:d=3",
            "-f", "lavfi", "-i", "color=blue:s=320x180:r=24:d=3",
            "-filter_complex", "xfade=duration=0.75:offset=1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ], timeout=30)
        scene, = detect_scenes(path, probe_video(path).duration)
        transition, = scene.picture_changes
        self.assertEqual(transition["kind"], "dissolve")
        self.assertAlmostEqual(transition["start"], 1.5, delta=.05)
        self.assertAlmostEqual(transition["end"], 2.25, delta=.05)

        extract_frames(path, [scene], self.tmp / "dissolve-frames")
        self.assertTrue(any(time < transition["start"] for time in scene.frame_times))
        self.assertTrue(any(time >= transition["end"] for time in scene.frame_times))
        self.assertFalse(any(transition["start"] <= time < transition["end"] for time in scene.frame_times))

        windows = detect_scenes(path, 4.0, min_len=.01, max_len=2.1)
        left, right = windows[:2]
        self.assertEqual(left.picture_changes, [transition])
        self.assertEqual(right.picture_changes, [transition])
        self.assertEqual(left.shot_spans, [(0.0, transition["start"])])
        self.assertEqual(right.shot_spans[0][0], transition["end"])

        right.picture_changes.clear()
        saved = self.tmp / "legacy-dissolve.json"
        save_scenes(saved, probe_video(path), windows)
        _, restored = load_scenes(saved)
        self.assertEqual(restored[1].picture_changes, [transition])

    def test_merged_hard_cut_keeps_identical_representatives_in_both_shots(self):
        scene = Scene(1, 0, 1.9, picture_changes=[{"time": .8, "kind": "picture_change"}])
        extract_frames(self.video, [scene], self.tmp / "hard-cut-frames", dedup=4.0)
        self.assertEqual(len(scene.frame_times), 2)
        outgoing, incoming = scene.frame_times
        self.assertLess(outgoing, .8)
        self.assertGreaterEqual(incoming, .8)

    def test_smooth_exposure_ramp_of_one_view_is_not_a_dissolve(self):
        path = self.tmp / "exposure.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "smptebars=s=320x180:r=24:d=3",
            "-filter_complex", "split[a][b];[b]eq=brightness=0.18[c];[a][c]xfade=duration=0.75:offset=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ], timeout=30)
        scene, = detect_scenes(path, probe_video(path).duration)
        self.assertEqual(scene.picture_changes, [])

    def test_fades_at_source_edges_keep_their_native_intervals(self):
        path = self.tmp / "fades at source edges.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "smptebars=s=320x180:r=24:d=3.042",
            "-vf", "fade=t=in:st=0:d=0.75,fade=t=out:st=2.25:d=0.75",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ], timeout=30)
        scene, = detect_scenes(path, probe_video(path).duration)
        self.assertEqual(len(scene.picture_changes), 2, scene.picture_changes)
        fade_in, fade_out = scene.picture_changes
        self.assertEqual((fade_in["kind"], fade_out["kind"]), ("fade_from_black", "fade_to_black"))
        for boundary, expected in ((fade_in["start"], 0), (fade_in["end"], .75),
                                   (fade_out["start"], 2.25), (fade_out["end"], 3.0)):
            self.assertAlmostEqual(boundary, expected, delta=.06)
        extract_frames(path, [scene], self.tmp / "fade-frames")
        self.assertTrue(any(fade_in["end"] <= time < fade_out["start"] for time in scene.frame_times))
        for event in (fade_in, fade_out):
            self.assertFalse(any(event["start"] <= time < event["end"] for time in scene.frame_times))


@unittest.skipUnless(
    ENABLED, "set REACHREEL_INTEGRATION=1 to run the audio-layout fixtures"
)
@unittest.skipUnless(
    find_ffmpeg() and find_ffprobe(),
    "ffmpeg and ffprobe are required",
)
class AudioLayoutProbeTest(unittest.TestCase):
    """Real footage arrives without audio, as mono, and as 5.1 surround."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="reachreel-audio-"))
        video = ["-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=1"]
        common = [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            *video,
        ]
        encode = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-t", "1"]

        cls.no_audio = cls.tmp / "no audio.mp4"
        run([*common, *encode, str(cls.no_audio)])

        cls.mono = cls.tmp / "mono.mp4"
        run(
            [
                *common,
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-ac",
                "1",
                *encode,
                "-c:a",
                "aac",
                str(cls.mono),
            ]
        )

        cls.surround = cls.tmp / "surround.mp4"
        run(
            [
                *common,
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-af",
                "aformat=channel_layouts=5.1",
                "-ac",
                "6",
                *encode,
                "-c:a",
                "aac",
                str(cls.surround),
            ]
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_clip_without_audio_track(self):
        info = probe_video(self.no_audio)
        self.assertFalse(info.has_audio)
        self.assertEqual(info.audio_channels, 0)
        self.assertEqual((info.width, info.height), (160, 90))

    def test_mono_clip_is_probed(self):
        info = probe_video(self.mono)
        self.assertTrue(info.has_audio)
        self.assertEqual(info.audio_channels, 1)

    def test_surround_clip_is_probed(self):
        info = probe_video(self.surround)
        self.assertTrue(info.has_audio)
        self.assertEqual(info.audio_channels, 6)


@unittest.skipUnless(
    ENABLED, "set REACHREEL_INTEGRATION=1 to run the keyframe dedup fixtures"
)
@unittest.skipUnless(
    find_ffmpeg() and find_ffprobe(),
    "ffmpeg and ffprobe are required",
)
class FrameDedupTest(unittest.TestCase):
    """Static shots must not send near-identical frames to the VLM."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="reachreel-dedup-"))
        encode = [
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
        ]
        cls.static = cls.tmp / "static.mp4"
        run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=320x180:r=24:d=6",
                *encode,
                str(cls.static),
            ]
        )
        cls.moving = cls.tmp / "moving.mp4"
        run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=24:duration=6",
                *encode,
                str(cls.moving),
            ]
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _extract(self, video: Path, name: str, **kwargs) -> list[str]:
        scene = Scene(id=1, start=0.0, end=6.0)
        frames_dir = self.tmp / name
        extract_frames(video, [scene], frames_dir, per_scene=3, **kwargs)
        for frame in scene.frames:
            self.assertTrue(Path(frame).is_file(), frame)
        on_disk = sorted(path.name for path in frames_dir.glob("*.jpg"))
        self.assertEqual(on_disk, sorted(Path(frame).name for frame in scene.frames))
        return scene.frames

    def test_static_shot_keeps_one_frame(self):
        self.assertEqual(len(self._extract(self.static, "static", dedup=4.0)), 1)

    def test_moving_shot_keeps_several_frames(self):
        self.assertGreater(len(self._extract(self.moving, "moving", dedup=4.0)), 1)

    def test_dedup_zero_keeps_every_frame(self):
        self.assertEqual(len(self._extract(self.static, "static-raw", dedup=0.0)), 3)

    def test_frame_times_are_decoded_timestamps_relative_to_source_start(self):
        shifted = self.tmp / "shifted.mp4"
        run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error",
            "-i", str(self.moving), "-c", "copy", "-output_ts_offset", "5", str(shifted),
        ])
        scene = Scene(id=1, start=0.1, end=5.9)
        extract_frames(shifted, [scene], self.tmp / "shifted-frames", per_scene=3, dedup=0.0)
        self.assertEqual(scene.frame_times, [0.375, 3.0, 5.667])

    def test_local_samples_use_actual_pts_and_keep_coarse_evidence(self):
        scene = Scene(1, 0.2, 2.0, frames=["original.jpg"], frame_times=[1.0])
        samples = sample_source_frames(self.moving, scene, [0.35, 0.36, 1.01, 2.05], width=160)
        self.assertEqual([timestamp for timestamp, _ in samples], [0.375, 1.042])
        self.assertTrue(all(image.startswith(b"\xff\xd8") for _, image in samples))
        self.assertEqual(scene.frames, ["original.jpg"])
        self.assertEqual(scene.frame_times, [1.0])

    def test_dense_samples_share_a_decode_and_keep_the_requested_vfr_pictures(self):
        shifted = self.tmp / "sample-offset-vfr.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30000/1001:duration=3",
            "-vf", "select='not(mod(n,3))+not(mod(n,7))'", "-fps_mode", "passthrough",
            "-c:v", "libx264", "-output_ts_offset", "3", shifted,
        ], timeout=30)
        scene = Scene(1, 0.34, 1.902)
        requested = [1.9016, 0.35, 0.355, 0.51, 1.001, 1.235, 1.90, 1.001, .421221, 1.70]
        individual = {}
        for index, time in enumerate(requested):
            path = self.tmp / f"sample-reference-{index}.jpg"
            pts = _grab_frame(shifted, time, path, 160)
            if pts is not None and scene.start <= pts < scene.end:
                individual[pts] = path.read_bytes()
        self.assertGreater(len(individual), 4)
        dense = requested + [.35 + index / 100_000 for index in range(110)]
        with patch("reachreel.media.scenes.run", wraps=run) as commands:
            batched = sample_source_frames(shifted, scene, dense, width=160)
        self.assertEqual([pts for pts, _ in batched], sorted(individual))
        for pts, image in batched:
            expected = cv2.imdecode(np.frombuffer(individual[pts], dtype=np.uint8), cv2.IMREAD_COLOR)
            actual = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
            np.testing.assert_array_equal(actual, expected, err_msg=f"Source picture at {pts:.3f}s")
        self.assertEqual(commands.call_count, 1)

    def test_dense_samples_follow_accurate_seek_on_a_coarse_stream_clock(self):
        coarse = self.tmp / "coarse-clock.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=2",
            "-c:v", "libx264", "-video_track_timescale", "30", "-output_ts_offset", "3", coarse,
        ], timeout=30)
        requested = [.067, .133, .568, .969, 1.05]
        individual = {}
        for index, time in enumerate(requested):
            path = self.tmp / f"coarse-reference-{index}.jpg"
            pts = _grab_frame(coarse, time, path, 160)
            self.assertIsNotNone(pts)
            individual[pts] = path.read_bytes()
        with patch("reachreel.media.scenes.run", wraps=run) as commands:
            batched = sample_source_frames(coarse, Scene(1, 0.0, 2.0), requested, width=160)
        self.assertEqual([pts for pts, _ in batched], sorted(individual))
        for pts, image in batched:
            expected = cv2.imdecode(np.frombuffer(individual[pts], dtype=np.uint8), cv2.IMREAD_COLOR)
            actual = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
            np.testing.assert_array_equal(actual, expected)
        self.assertEqual(commands.call_count, 1)

    def test_bounded_batch_still_finds_frames_after_a_long_vfr_gap(self):
        sparse = self.tmp / "sparse-sampling.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3",
            "-vf", "select='eq(n,0)+eq(n,4)+gte(n,66)'", "-fps_mode", "passthrough", "-c:v", "libx264", sparse,
        ], timeout=30)
        with patch("reachreel.media.scenes.run", wraps=run) as commands:
            result = sample_source_frames(sparse, Scene(1, 0.0, 3.0), [.04, .17, .30], width=160)
        self.assertEqual([time for time, _ in result], [.133, 2.2])
        self.assertEqual(commands.call_count, 3)

    def test_millisecond_contact_scan_recovers_all_high_rate_vfr_pictures(self):
        fast = self.tmp / "contact-120fps.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=120:duration=1",
            "-vf", "select='not(eq(mod(n,7),3))'", "-fps_mode", "passthrough",
            "-c:v", "libx264", "-video_track_timescale", "12000", fast,
        ], timeout=30)
        requested = [(tick - .49) / 1000 for tick in range(200, 501)]
        with patch("reachreel.media.scenes.run", wraps=run) as commands:
            frames = sample_source_frames(fast, Scene(1, 0, 1), requested, width=160)
        saved = [pts for pts, _ in frames if .2 <= pts <= .5]
        expected = [round(index / 120, 3) for index in range(24, 61) if index % 7 != 3]
        self.assertEqual(saved, expected)
        self.assertEqual(commands.call_count, 3)


@unittest.skipUnless(
    ENABLED, "set REACHREEL_INTEGRATION=1 to run the rotation fixtures"
)
@unittest.skipUnless(
    find_ffmpeg() and find_ffprobe(),
    "ffmpeg and ffprobe are required",
)
class RotationProbeTest(unittest.TestCase):
    """Phone clips are coded landscape and rotated by metadata."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="reachreel-rotation-"))
        cls.base = cls.tmp / "base.mp4"
        run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=12:duration=1",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(cls.base),
            ]
        )
        cls.rotated: dict[int, Path] = {}
        for degrees in (90, 180, 270):
            out = cls.tmp / f"rot{degrees}.mp4"
            run(
                [
                    ffmpeg_bin(),
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-display_rotation",
                    str(degrees),
                    "-i",
                    str(cls.base),
                    "-c",
                    "copy",
                    str(out),
                ]
            )
            cls.rotated[degrees] = out

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_unrotated_clip_keeps_dimensions(self):
        info = probe_video(self.base)
        self.assertEqual((info.coded_width, info.coded_height), (320, 180))
        self.assertEqual((info.width, info.height), (320, 180))
        self.assertEqual(info.rotation, 0.0)

    def test_quarter_turns_swap_display_dimensions(self):
        for degrees in (90, 270):
            with self.subTest(degrees=degrees):
                info = probe_video(self.rotated[degrees])
                self.assertEqual((info.coded_width, info.coded_height), (320, 180))
                self.assertEqual((info.width, info.height), (180, 320))
                self.assertNotEqual(info.rotation % 180, 0)

    def test_half_turn_keeps_dimensions(self):
        info = probe_video(self.rotated[180])
        self.assertEqual((info.width, info.height), (320, 180))
        self.assertEqual(info.rotation % 180, 0)

    def test_portrait_output_dimensions_use_display_size(self):
        settings = Settings()
        settings.output_height = 1080
        info = probe_video(self.rotated[90])
        self.assertEqual(
            output_dimensions(info.width, info.height, settings),
            (608, 1080),
        )


if __name__ == "__main__":
    unittest.main()
