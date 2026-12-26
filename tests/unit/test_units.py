import hashlib
import itertools
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from reachreel.core.cache import (
    cache_root,
    cache_stats,
    clean_cache,
    format_bytes,
    video_key,
)
from reachreel.core.config import Settings
from reachreel.core.util import platform_supported, srt_timestamp
from reachreel.domain.cuts import build_keep_cuts
from reachreel.domain.models import (
    Cue,
    NarrationSegment,
    QualityFlag,
    Scene,
    VideoInfo,
    merge_quality_flags,
)
from reachreel.domain.timeline import place_segments
from reachreel.engines.tts import (
    KokoroEngine,
    Qwen3TTSEngine,
    _split_for_tts,
    _synthesize_with_retries,
    _tts_audio_filter_chain,
    make_engine,
    synthesize_segments,
    tts_cache_key,
    validate_ref_audio,
)
from reachreel.engines.vlm import (
    OllamaClient,
    OllamaError,
    _blade_transition,
    _refine_action,
    _refine_occlusion,
    _review_piece_separation,
    analyze_scene,
    analyze_scenes,
)
from reachreel.engines.vlm import settings_key as vlm_settings_key
from reachreel.generation.script import (
    _clean_text,
    _extract_json_array,
    _normalise_segments,
    generate_script,
)
from reachreel.i18n import current_language, set_language
from reachreel.media.audio import (
    _bgm_filter,
    _loudnorm_filter,
    _parse_loudnorm_json,
    bgm_license_markdown,
    bgm_metadata,
    load_bgm_catalog,
    mix_filter_graph,
)
from reachreel.media.render import (
    output_dimensions,
    subtitle_track_language,
    unscaled_source_warning,
)
from reachreel.media.scenes import display_dimensions, extract_frames, select_representative_frames
from reachreel.media.subtitles import (
    SUBTITLE_PRESETS,
    _cue_texts,
    _split_text,
    ass_timestamp,
    build_subtitles,
    cues_from_timeline,
    read_srt,
    subtitle_margins,
    write_ass,
)
from reachreel.pipeline.orchestrator import Pipeline


class UnitTests(unittest.TestCase):
    def test_platform_supported_requires_apple_silicon(self):
        self.assertTrue(platform_supported("Darwin", "arm64"))
        self.assertTrue(platform_supported("Darwin", "aarch64"))
        self.assertTrue(platform_supported("darwin", "ARM64"))
        self.assertFalse(platform_supported("Darwin", "x86_64"))
        self.assertFalse(platform_supported("Linux", "aarch64"))
        self.assertFalse(platform_supported("Windows", "AMD64"))

    def test_srt_timestamp(self):
        self.assertEqual(srt_timestamp(0), "00:00:00,000")
        self.assertEqual(srt_timestamp(3661.234), "01:01:01,234")

    def test_split_text(self):
        text = "清晨的雾气还没散去，山脊像一条沉睡的龙。我们沿着小路往上走，脚下的碎石发出细碎的响声。"
        pieces = _split_text(text, 18)
        self.assertTrue(all(len(piece) <= 22 for piece in pieces))
        self.assertEqual("".join(pieces), text)

    def test_extract_json_array(self):
        raw = '```json\n[{"scene_ids":[1],"text":"你好。"}]\n```'
        self.assertEqual(len(_extract_json_array(raw)), 1)

    def test_select_representative_frames(self):
        def flat(value: int) -> bytes:
            return bytes([value] * 256)
        self.assertEqual(select_representative_frames([]), [])
        self.assertEqual(select_representative_frames([flat(0)]), [0])
        # A static shot collapses to its first frame.
        self.assertEqual(select_representative_frames([flat(0), flat(0), flat(1)]), [0])
        # A gradual shift accumulates against the last kept frame: 3 < 4, 6 >= 4.
        self.assertEqual(
            select_representative_frames([flat(0), flat(3), flat(6), flat(9)]),
            [0, 2],
        )
        # threshold 0 disables the filter.
        self.assertEqual(
            select_representative_frames([flat(0), flat(0)], threshold=0.0),
            [0, 1],
        )
        # Mismatched or empty signatures are treated as distinct, not dropped.
        self.assertEqual(
            select_representative_frames([b"\x00" * 4, b"\x00" * 9, b""]),
            [0, 1, 2],
        )

    def test_unscaled_source_warning(self):
        settings = Settings()
        four_k = VideoInfo(
            path="4k.mov", duration=90.0, width=3840, height=2160, fps=60.0, has_audio=True
        )
        portrait = VideoInfo(
            path="p.mp4", duration=80.0, width=1080, height=1920, fps=30.0, has_audio=True
        )
        # 4K with output_height = 0 stays 4K: warn once, with the fix in the text.
        message = unscaled_source_warning(four_k, settings)
        self.assertIsNotNone(message)
        self.assertIn("3840x2160", message)
        self.assertIn("--height 1080", message)
        # Choosing an output height silences it.
        settings.output_height = 1080
        self.assertIsNone(unscaled_source_warning(four_k, settings))
        # 1080p portrait has a height above 1080 but no wasted pixels.
        settings.output_height = 0
        self.assertIsNone(unscaled_source_warning(portrait, settings))

    def test_place_segments(self):
        scenes = [Scene(id=1, start=0, end=4), Scene(id=2, start=4, end=8), Scene(id=3, start=8, end=12)]
        segments = [
            NarrationSegment(id=1, scene_ids=[1], text="第一段。", duration=1.5),
            NarrationSegment(id=2, scene_ids=[2], text="第二段。", duration=1.5),
        ]
        settings = Settings()
        place_segments(segments, scenes, 12.0, settings)
        self.assertGreaterEqual(segments[0].start, 0.7)
        self.assertGreater(segments[1].start, segments[0].end)
        self.assertLessEqual(segments[-1].end, 12.0)

    def test_place_segments_empty_list(self):
        self.assertEqual(place_segments([], [], 10.0, Settings()), [])

    def test_place_segments_without_scenes_keeps_order(self):
        segments = [
            NarrationSegment(id=1, scene_ids=[1], text="a", duration=1.0),
            NarrationSegment(id=2, scene_ids=[2], text="b", duration=1.0),
        ]
        settings = Settings()
        place_segments(segments, [], 10.0, settings)
        self.assertAlmostEqual(segments[0].start, settings.start_offset, places=3)
        for previous, current in itertools.pairwise(segments):
            self.assertGreaterEqual(
                current.start, previous.end + settings.min_gap_seconds - 0.001
            )
        self.assertLessEqual(segments[-1].end, 10.0)

    def test_place_segments_unknown_scene_id_falls_back_to_start_offset(self):
        scenes = [Scene(id=1, start=0.0, end=4.0)]
        segments = [NarrationSegment(id=1, scene_ids=[99], text="x", duration=1.0)]
        settings = Settings()
        place_segments(segments, scenes, 10.0, settings)
        self.assertAlmostEqual(segments[0].start, settings.start_offset, places=3)

    def test_place_segments_overlong_narration_is_reported_not_raised(self):
        # Narration far longer than the clip and no audio attached, so no
        # atempo can shorten it: the stage must survive and keep the order.
        segments = [
            NarrationSegment(id=i, scene_ids=[1], text="x", duration=8.0) for i in (1, 2, 3)
        ]
        settings = Settings()
        with self.assertLogs("reachreel.domain.timeline", level="WARNING"):
            result = place_segments(segments, [Scene(id=1, start=0, end=4)], 5.0, settings)
        self.assertIs(result, segments)
        self.assertEqual([segment.id for segment in segments], [1, 2, 3])
        for previous, current in itertools.pairwise(segments):
            self.assertGreater(current.start, previous.start)
        self.assertGreater(segments[-1].end, 5.0)

    def test_place_segments_shorter_than_tail_padding(self):
        segments = [NarrationSegment(id=1, scene_ids=[1], text="x", duration=0.5)]
        settings = Settings()
        place_segments(segments, [Scene(id=1, start=0.0, end=0.3)], 0.4, settings)
        self.assertAlmostEqual(segments[0].start, settings.start_offset, places=3)
        self.assertAlmostEqual(segments[0].end, 1.2, places=3)

    def test_place_segments_fits_without_speedup(self):
        segments = [NarrationSegment(id=1, scene_ids=[1], text="x", duration=2.0)]
        settings = Settings()
        place_segments(segments, [Scene(id=1, start=0.0, end=9.0)], 10.0, settings)
        self.assertEqual(segments[0].duration, 2.0)
        self.assertEqual(segments[0].tts_speed, 1.0)

    def test_cues_do_not_drop_text(self):
        text = "第一次滑，小脸绷得像块冰。蓝黄小身影在紫色灯光下，像只试探雪地的企鹅。"
        cues = _cue_texts(text, 18, 2)
        self.assertGreaterEqual(len(cues), 2)
        self.assertEqual("".join(cue.replace("\n", "") for cue in cues), text)

    def test_cues_from_timeline(self):
        segments = [NarrationSegment(id=1, scene_ids=[1], text="第一句。第二句。", start=1.0, end=4.0, duration=3.0)]
        cues = cues_from_timeline(segments, max_chars=18, max_lines=2)
        self.assertEqual(len(cues), 1)
        self.assertAlmostEqual(cues[0].start, 1.0, places=2)

    def test_ass_timestamp(self):
        self.assertEqual(ass_timestamp(0), "0:00:00.00")
        self.assertEqual(ass_timestamp(3661.234), "1:01:01.23")

    def test_output_dimensions(self):
        settings = Settings()
        self.assertEqual(output_dimensions(1080, 1920, settings), (1080, 1920))
        settings.output_height = 1080
        self.assertEqual(output_dimensions(1080, 1920, settings), (608, 1080))
        settings.output_height = 720
        self.assertEqual(output_dimensions(1920, 1080, settings), (1280, 720))

    def test_write_ass_defaults_to_white_text_with_black_outline(self):
        settings = Settings()
        settings.subtitle_size = 50
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        style = next(line for line in text.splitlines() if line.startswith("Style:"))
        fields = style.split(",")
        self.assertEqual(fields[3], "&H00FFFFFF")  # white fill
        self.assertEqual(fields[5], "&H00000000")  # black outline colour
        self.assertEqual(fields[15], "1")  # BorderStyle=1 -> outline, no box
        self.assertEqual(fields[16], "3.0")  # 50 * 0.06
        self.assertEqual(fields[17], "2")  # soft shadow

    def test_write_ass_box_mode_keeps_the_old_look(self):
        settings = Settings()
        settings.subtitle_render = "box"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        fields = next(line for line in text.splitlines() if line.startswith("Style:")).split(",")
        self.assertEqual(fields[15], "3")  # BorderStyle=3 -> opaque box
        self.assertEqual(fields[16], "6.7")  # padding scales with 1920 height
        self.assertEqual(fields[17], "0")

    def test_write_ass_outline_override_and_normalization(self):
        settings = Settings()
        settings.subtitle_outline = 5.0
        settings.subtitle_render = "stroke"  # alias for outline
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1920, height=1080, settings=settings)
            text = path.read_text(encoding="utf-8")
        fields = next(line for line in text.splitlines() if line.startswith("Style:")).split(",")
        self.assertEqual(fields[15], "1")
        self.assertEqual(fields[16], "5.0")

    def test_write_ass_none_mode_is_plain_text(self):
        settings = Settings()
        settings.subtitle_render = "none"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        fields = next(line for line in text.splitlines() if line.startswith("Style:")).split(",")
        self.assertEqual(fields[15], "1")  # BorderStyle=1 (no box)
        self.assertEqual(fields[16], "0.0")  # no stroke
        self.assertEqual(fields[17], "0")  # no shadow

    def test_write_ass_box_padding_override(self):
        settings = Settings()
        settings.subtitle_render = "box"
        settings.subtitle_box_padding = 3.0
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        fields = next(line for line in text.splitlines() if line.startswith("Style:")).split(",")
        self.assertEqual(fields[15], "3")
        self.assertEqual(fields[16], "3.0")  # explicit padding wins over height/288

    def test_write_ass_uses_output_pixels(self):
        settings = Settings()
        settings.subtitle_size = 52
        settings.subtitle_margin_v = 60
        cues = [Cue(0.0, 2.5, "第一句。\n第二句。")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass(cues, path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        self.assertIn("PlayResX: 1080", text)
        self.assertIn("PlayResY: 1920", text)
        self.assertIn("Default,PingFang SC,52,", text)
        self.assertIn(",2,50,50,60,1", text)
        self.assertIn("Dialogue: 0,0:00:00.00,0:00:02.50,", text)
        self.assertIn(r"第一句。\N第二句。", text)

    def test_read_srt_roundtrip(self):
        content = "1\n00:00:01,000 --> 00:00:03,500\n第一行\n第二行\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.srt"
            path.write_text(content, encoding="utf-8")
            cues = read_srt(path)
        self.assertEqual(len(cues), 1)
        self.assertAlmostEqual(cues[0].start, 1.0)
        self.assertAlmostEqual(cues[0].end, 3.5)
        self.assertEqual(cues[0].text, "第一行\n第二行")

    def test_display_dimensions_rotation(self):
        self.assertEqual(display_dimensions(1920, 1080, 0), (1920, 1080))
        self.assertEqual(display_dimensions(1920, 1080, 180), (1920, 1080))
        self.assertEqual(display_dimensions(1920, 1080, 90), (1080, 1920))
        self.assertEqual(display_dimensions(1920, 1080, -90), (1080, 1920))
        self.assertEqual(display_dimensions(1920, 1080, 270), (1080, 1920))
        self.assertEqual(display_dimensions(1080, 1080, 90), (1080, 1080))

    def test_video_info_accepts_legacy_scenes_json(self):
        info = VideoInfo(
            path="clip.mp4",
            duration=1.0,
            width=1920,
            height=1080,
            fps=24.0,
            has_audio=False,
        )
        self.assertEqual((info.coded_width, info.coded_height), (0, 0))

    def test_merge_quality_flags_deduplicates(self):
        flags = merge_quality_flags(
            [
                {"code": "vlm.scene_failed", "params": {"scene": 1}, "severity": "warning"},
                "corrupt",
            ],
            [
                QualityFlag("vlm.scene_failed", {"scene": 1}),
                QualityFlag("tts.segment_failed", {"id": 2}, "error"),
            ],
        )
        self.assertEqual(len(flags), 2)
        self.assertEqual(flags[1]["code"], "tts.segment_failed")

    def test_bgm_catalog_and_license_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "manifest.json").write_text(
                json.dumps(
                    {
                        "tracks": [
                            {
                                "file": "calm.mp3",
                                "title": "Calm",
                                "author": "A",
                                "source": "https://example.test/calm",
                                "license": "CC0-1.0",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            catalog = load_bgm_catalog(directory)
            self.assertEqual(catalog["calm.mp3"]["license"], "CC0-1.0")
            metadata = bgm_metadata(directory / "calm.mp3")
            self.assertEqual(metadata["title"], "Calm")
            set_language("en")
            report = bgm_license_markdown([metadata])
            self.assertIn("Media licenses", report)
            self.assertIn("Calm", report)
            self.assertIn("CC0-1.0", report)
            self.assertIn("No BGM metadata", bgm_license_markdown([]))

    def test_tts_retries_before_success(self):
        class FlakyEngine:
            def __init__(self):
                self.calls = 0

            def synthesize(self, text, out, *, speed=1.0):
                self.calls += 1
                if self.calls < 3:
                    raise RuntimeError("boom")
                out.write_bytes(b"0" * 2048)
                return 1.0

        engine = FlakyEngine()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "reachreel.engines.tts.time.sleep"
        ) as sleep:
            duration = _synthesize_with_retries(
                engine,
                NarrationSegment(id=1, scene_ids=[1], text="hello"),
                Path(tmp) / "seg.wav",
                speed=1.0,
                retries=2,
            )
        self.assertEqual(duration, 1.0)
        self.assertEqual(engine.calls, 3)
        sleep.assert_called()

    def test_tts_isolates_failed_segment(self):
        self.addCleanup(set_language, current_language())
        set_language("en")

        class SelectiveEngine:
            def synthesize(self, text, out, *, speed=1.0):
                if text == "bad":
                    raise RuntimeError("boom")
                out.write_bytes(b"0" * 2048)
                return 1.0

        segments = [
            NarrationSegment(id=1, scene_ids=[1], text="bad"),
            NarrationSegment(id=2, scene_ids=[1], text="good"),
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("reachreel.engines.tts.make_engine", return_value=SelectiveEngine()),
            self.assertLogs("reachreel.engines.tts", level="INFO") as logs,
        ):
            flags = synthesize_segments(
                segments,
                Path(tmp),
                Settings(tts_engine="say"),
                retries=0,
            )
        self.assertEqual(segments[0].audio_path, "")
        self.assertTrue(segments[1].audio_path)
        self.assertEqual([flag.code for flag in flags], ["tts.segment_failed"])
        self.assertEqual(flags[0].params["id"], 1)
        self.assertIn("Prepare voiceover segments 2/2 (100%) · failed 1", "\n".join(logs.output))

    def test_tts_all_segments_failing_raises(self):
        class FailingEngine:
            def synthesize(self, text, out, *, speed=1.0):
                raise RuntimeError("boom")

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("reachreel.engines.tts.make_engine", return_value=FailingEngine()),
            self.assertRaises(RuntimeError),
        ):
            synthesize_segments(
                [NarrationSegment(id=1, scene_ids=[1], text="a")],
                Path(tmp),
                Settings(tts_engine="say"),
                retries=0,
            )

    def test_shared_cache_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            (root / "vlm").mkdir(parents=True)
            (root / "vlm" / "a.json").write_text("{}", encoding="utf-8")
            (root / "tts").mkdir()
            (root / "tts" / "b.wav").write_bytes(b"x" * 100)
            self.assertEqual(cache_stats(root), {"files": 2, "bytes": 102})
            self.assertEqual(clean_cache(root), {"files": 2, "bytes": 102})
            self.assertFalse(root.exists())
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1536), "1.5 KiB")

    def test_cache_root_prefers_platform_dir_and_legacy_fallback(self):
        self.assertEqual(cache_root("~/custom-cache").name, "custom-cache")
        with tempfile.TemporaryDirectory() as tmp:
            new = Path(tmp) / "new"
            legacy = Path(tmp) / "legacy"
            with patch(
                "reachreel.core.cache.default_cache_root", return_value=new
            ), patch("reachreel.core.cache.legacy_cache_root", return_value=legacy):
                legacy.mkdir()
                self.assertEqual(cache_root(None), legacy)
                new.mkdir()
                self.assertEqual(cache_root(None), new)

    def test_video_key_is_stable_and_content_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.mp4"
            second = Path(tmp) / "b.mp4"
            first.write_bytes(b"a" * 3_000_000)
            second.write_bytes(b"b" * 3_000_000)
            self.assertEqual(video_key(first), video_key(first))
            self.assertNotEqual(video_key(first), video_key(second))
            self.assertEqual(len(video_key(first)), 20)

    def test_vlm_prompt_identifies_source_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / "frame.jpg"
            frame.write_bytes(b"frame")
            scene = Scene(1, 12.25, 18.5, frames=[str(frame)])
            with patch.object(OllamaClient, "chat", return_value='{"summary":"Snow slope."}') as chat:
                analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en")
        prompt = chat.call_args.args[0][0]["content"][-1]["text"]
        self.assertIn("12.250–18.500s", prompt)

    def test_vlm_keeps_only_actions_citing_ordered_timestamped_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = [root / f"{i}.jpg" for i in range(4)]
            for frame, payload in zip(frames[1:], (b"first", b"second", b"second"), strict=True):
                frame.write_bytes(payload)
            scene = Scene(1, 10.0, 16.0, frames=list(map(str, frames)), frame_times=[10.3, 12.0, 14.8, 15.8])
            raw = json.dumps({"summary": "A skier.", "actions": [
                {"text": "The skier bends their knees.", "from_frame": 2, "to_frame": 3},
                {"text": "Missing", "from_frame": 1, "to_frame": 2},
                {"text": "Reversed", "from_frame": 3, "to_frame": 2},
                {"text": "Same frame", "from_frame": 2, "to_frame": 2},
                {"text": "Same visual evidence", "from_frame": 3, "to_frame": 4},
                {"text": "Out of range", "from_frame": 2, "to_frame": 5},
            ]})
            with patch.object(OllamaClient, "chat", return_value=raw) as chat:
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene)
        messages = chat.call_args.args[0][0]["content"]
        self.assertIn("12.000s", messages[0]["text"])
        self.assertEqual(result["actions"], ["The skier bends their knees."])
        self.assertEqual(result["timed_actions"], [{
            "text": "The skier bends their knees.", "start": 12.0, "end": 14.8,
            "from_frame": 2, "to_frame": 3,
        }])

    def test_vlm_requires_visual_confirmation_of_occlusion_and_reappearance(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in range(5)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 6.0, frames=list(map(str, frames)), frame_times=[1, 2, 3, 4, 5])
            coarse = json.dumps({"summary": "A skier.", "tracking": {
                "target": "skier in blue", "anchor_frame": 1, "observations": [
                    {"frame": 2, "state": "unknown"},
                    {"frame": 3, "state": "occluded"},
                    {"frame": 4, "state": "visible"},
                    {"frame": 5, "state": "visible"},
                ],
            }})
            review = "```json\n" + json.dumps([
                {"frame": 3, "state": "occluded", "anchor_frame": 1,
                 "occluder": "pillared railing", "evidence": "The blue sleeve ends against the railing."},
                {"frame": 4, "state": "same_subject", "anchor_frame": 1, "evidence": ""},
                {"frame": 5, "state": "same_subject", "anchor_frame": 1,
                 "evidence": "The same blue sleeve with a white elbow patch clears the railing."},
            ]) + "\n```"
            with patch.object(OllamaClient, "chat", side_effect=[coarse, review]) as chat:
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en")
        self.assertEqual(
            [item["state"] for item in result.get("visibility", {}).get("observations", [])],
            ["visible", "tracking_lost", "occluded", "tracking_lost", "reappeared"],
        )
        self.assertEqual(chat.call_count, 2)

    def test_vlm_refines_only_a_continuously_visible_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in (1, 2, 3)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 4.0, frames=list(map(str, frames)), frame_times=[1, 2, 3])
            coarse = json.dumps({
                "summary": "A user sets down a cup.",
                "tracking": {"target": "cup", "anchor_frame": 1, "observations": [
                    {"frame": 2, "state": "visible"}, {"frame": 3, "state": "visible"},
                ]},
                "actions": [{"from_frame": 1, "to_frame": 3, "subject": "cup", "text": "The cup touches the table."}],
            })
            confirmed = json.dumps({"checks": [
                {"frame": 2, "anchor_frame": 1, "state": "same_subject", "evidence": "Same blue ring on the cup."},
                {"frame": 3, "anchor_frame": 1, "state": "same_subject", "evidence": "Same blue ring on the cup."},
            ]})
            refined = {
                "phases": ["before", "before", *["active"] * 7, "complete", "later", "later", "later"],
                "end_evidence": "The cup comes to rest on the table.",
            }
            onset = json.dumps({"before": 3, "after": 4, "evidence": "The cup actually begins lowering."})
            with patch.object(OllamaClient, "chat", side_effect=[coarse, confirmed, json.dumps(refined), onset]):
                def sample(_scene, times):
                    self.assertEqual(len(times), 13)
                    self.assertEqual((times[0], times[-1]), (0.8, 3.2))
                    return [(time, bytes([index])) for index, time in enumerate(times, start=1)]

                result = analyze_scene(
                    OllamaClient("http://localhost", "fake"), scene, content_language="en", sample_frames=sample,
                )
            invalid = {**refined, "phases": ["before", "active", "later", *["active"] * 6, "complete", *["later"] * 3]}
            with patch.object(OllamaClient, "chat", side_effect=[coarse, confirmed, json.dumps(invalid)]):
                incomplete = analyze_scene(
                    OllamaClient("http://localhost", "fake"), scene, content_language="en", sample_frames=sample,
                )
            interrupted = {**refined, "phases": [*refined["phases"][:4], "unknown", *refined["phases"][5:]]}
            with patch.object(OllamaClient, "chat", side_effect=[coarse, confirmed, json.dumps(interrupted), onset]):
                obscured = analyze_scene(
                    OllamaClient("http://localhost", "fake"), scene, content_language="en", sample_frames=sample,
                )
        self.assertEqual(
            result["timed_actions"][0].get("refinement"),
            {"start": {"before": 1.2, "after": 1.4, "evidence": "The cup actually begins lowering."},
             "end": {"before": 2.4, "after": 2.6, "evidence": "The cup comes to rest on the table."}},
        )
        self.assertNotIn("refinement", incomplete["timed_actions"][0])
        self.assertEqual(set(obscured["timed_actions"][0]["refinement"]), {"start"})

    def test_vlm_can_refine_the_visible_end_of_an_ongoing_non_cut_action(self):
        scene = Scene(1, 0.0, 1.0)
        frames = [(0.0, b"zero"), (0.2, b"one"), (0.4, b"two"), (0.6, b"three")]
        for phases, expected in (
            (["active", "active", "complete", "later"], {"end": {
                "before": .2, "after": .4, "evidence": "The skier stabilizes after the turn.",
            }}),
            (["active", "unknown", "active", "complete"], {}),
        ):
            with self.subTest(phases=phases):
                action = {"subject": "skier", "text": "The skier completes a turn.",
                          "start": .2, "end": .6, "from_frame": 1, "to_frame": 2}
                phase_review = {"phases": phases, "end_evidence": "The skier stabilizes after the turn."}
                with patch("reachreel.engines.vlm._review_images", return_value=phase_review) as review:
                    _refine_action(OllamaClient("http://localhost", "fake"), scene, action, lambda *_: frames, "en")
                self.assertEqual(action.get("refinement", {}), expected)
                self.assertNotIn("blade", review.call_args.args[2])
                self.assertNotIn("slice", review.call_args.args[2])
                review.assert_called_once()

    def test_vlm_follows_the_subject_and_uses_blade_clearance_for_completion(self):
        scene = Scene(1, 0.5, 2.5)
        action = {"text": "The knife passes through the held fruit.", "subject": "fruit", "completion": "blade_clear",
                  "start": 1.0, "end": 2.0, "from_frame": 1, "to_frame": 2}
        boxes = {}
        sample_times = [(0.9, 1.1, 1.3, 1.5, 1.7, 1.9, 2.1),
                        (0.6, 0.66, 0.72, 0.78, 0.84, 0.9, 0.96, 1.02, 1.1),
                        (1.7, 1.75, 1.8, 1.85, 1.9)]
        calls = []

        def sample(_scene, times):
            calls.append(times)
            return [(pts, str(pts).encode()) for pts in sample_times[len(calls) - 1]]

        def crop(image, box):
            boxes[float(image)] = box
            return image

        phase = {"phases": ["before", "active", "active", "complete", "complete", "later", "before"],
                 "end_evidence": "The fruit looks split."}
        onset = {"before": 1, "after": 2, "evidence": "The blade contacts the fruit."}
        near_start = {"states": ["clear"] * 4 + ["in_contact"] * 5, "evidence": "The blade first enters the fruit."}
        tail = {"states": ["in_contact", "in_contact", "in_contact", "clear", "clear"], "evidence": "Blade clears."}
        fine = {"states": ["in_contact", "in_contact", "clear", "clear", "clear"], "evidence": "Blade exits the cut."}
        with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, [phase, onset, near_start, tail, fine])):
            _refine_action(OllamaClient("http://localhost", "fake"), scene, action, sample, "en",
                           positions=[(0.9, (150, 350, 290, 650)), (2.1, (610, 350, 750, 650))], crop_frame=crop)
        self.assertGreater(boxes[2.1][0], boxes[0.9][0] + 300)
        self.assertEqual(len(calls), 3)
        self.assertLess(calls[1][0], 0.9)
        self.assertEqual(calls[2], [1.7, 1.75, 1.8, 1.85, 1.9])
        self.assertEqual(action["refinement"]["start"],
                         {"before": 0.78, "after": 0.84, "evidence": "The blade first enters the fruit."})
        self.assertEqual(action["refinement"]["end"], {"before": 1.75, "after": 1.8, "evidence": "Blade exits the cut."})

    def test_vlm_blade_clearance_requires_continuity_from_the_first_contact(self):
        samples = [(1.0, "one"), (1.1, "two"), (1.2, "three"), (1.3, "four")]
        for states in (["in_contact", "unknown", "in_contact", "clear"], ["clear", "in_contact", "in_contact", "clear"]):
            with (
                self.subTest(states=states),
                patch.object(OllamaClient, "chat", return_value=json.dumps({"states": states, "evidence": "Blade exits."})),
            ):
                self.assertIsNone(_blade_transition(OllamaClient("http://localhost", "fake"), samples, "review", max_gap=0.2))

    def test_first_piece_separation_uses_adjacent_frames_in_the_post_contact_window(self):
        scene = Scene(1, 0, 4)
        client = OllamaClient("http://localhost", "fake")
        action = {"subject": "potato"}
        contact = {"before": 0.7, "after": 0.8, "evidence": "Blade crosses the outer edge."}
        requests = []

        def sample(_scene, times):
            requests.extend(times)
            return [(0.8, b"blade"), (1.4, b"attached"), (1.49, b"detached"), (1.6, b"later")]

        with patch("reachreel.engines.vlm._review_images", return_value={
            "before": 2, "after": 3, "evidence": "The new slice lies apart on the board.",
        }):
            end = _review_piece_separation(client, scene, action, contact, sample, [], None, None, "en")
        self.assertEqual((end["before"], end["after"]), (1.4, 1.49))
        self.assertEqual(requests[0], contact["after"])
        self.assertLess(requests[-1], 1.65)
        with patch("reachreel.engines.vlm._review_images", return_value={
            "before": 2, "after": 4, "evidence": "A later piece is visible.",
        }):
            self.assertIsNone(_review_piece_separation(client, scene, action, contact, sample, [], None, None, "en"))

    def test_dense_separation_refines_a_late_coarse_pair_using_gap_and_motion(self):
        scene = Scene(1, 0, 4)
        client = OllamaClient("http://localhost", "fake")
        detail = [(1.418, b"attached"), (1.460, b"blur"), (1.502, b"gap"), (1.543, b"turn"), (1.585, b"rest")]
        coarse = [(0.834, b"contact"), (1.418, b"attached"), (1.502, b"gap"), (1.585, b"rest")]
        coarse_reply = {"before": 3, "after": 4, "evidence": "The first piece is free in the fourth frame."}
        fine_reply = {
            "states": ["attached", "uncertain", "detached", "detached", "detached"],
            "gap_frame": 3, "motion_frame": 3,
            "evidence": "The end piece moves away from the held body and exposes a separate outline.",
        }
        with (
            patch("reachreel.engines.vlm._review_images", side_effect=[coarse_reply, fine_reply]),
            patch("reachreel.engines.vlm._action_samples", side_effect=[coarse, detail]) as samples,
        ):
            end = _review_piece_separation(
                client, scene, {"subject": "potato"}, {"after": 0.834}, lambda _, __: [], [], None, None, "en",
            )
        self.assertEqual((end["before"], end["after"]), (1.460, 1.502))
        self.assertLess(samples.call_args_list[1].args[1][0], coarse[2][0])
        with (
            patch("reachreel.engines.vlm._review_images", side_effect=[coarse_reply, {**fine_reply, "motion_frame": 0}]),
            patch("reachreel.engines.vlm._action_samples", side_effect=[coarse, detail]),
        ):
            end = _review_piece_separation(
                client, scene, {"subject": "potato"}, {"after": 0.834}, lambda _, __: [], [], None, None, "en",
            )
        self.assertEqual((end["before"], end["after"]), (1.502, 1.585))

    def test_vlm_crop_rechecks_coarse_conflicts_and_requires_a_located_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in range(1, 5)]
            for index, frame in enumerate(frames, start=1):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 5.0, frames=list(map(str, frames)), frame_times=[1, 2, 3, 4])
            coarse = {"tracking": {"target": "red sign", "anchor_frame": 1,
                       "anchor_box": [100, 200, 145, 250], "observations": [
                           {"frame": 2, "state": "visible"}, {"frame": 3, "state": "unknown"},
                           {"frame": 4, "state": "unknown"},
                       ]}}
            checks = [
                {"identity": "not_recognized", "evidence": "The target cannot be seen"},
                {"state": "occluded", "occluder": "blue coat", "position_basis": "fixed_landmark",
                 "evidence": "Coat in front of the wall seam beneath the sign"},
                {"identity": "unknown", "occluder": "another coat",
                 "evidence": "Someone is nearby"},
                {"identity": "same_subject", "occluder": "blue coat", "position_basis": "fixed_landmark",
                 "evidence": "Same red disc at the wall seam, partly covered"},
            ]
            with (
                patch.object(OllamaClient, "chat", side_effect=map(json.dumps, [coarse, *checks])) as chat,
                patch("reachreel.media.scenes.crop_frame", side_effect=lambda _, box: (
                    b"detail" if box[2] - box[0] < 300 else b"crop"
                )) as crop,
            ):
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, crop_frame=crop)
        self.assertEqual([row["state"] for row in result["visibility"]["observations"]],
                         ["visible", "occluded", "tracking_lost", "reappeared"])
        self.assertEqual(crop.call_count, 8)
        for call, encoded in zip(chat.call_args_list[1:], ("ZGV0YWls", "Y3JvcA==", "ZGV0YWls", "ZGV0YWls"), strict=True):
            content = call.args[0][0]["content"]
            self.assertEqual(sum(row.get("image_url", {}).get("url", "").endswith(encoded) for row in content), 2)

    def test_vlm_skips_boundary_sampling_for_action_across_a_terminal_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in (1, 2, 3)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 4.0, frames=list(map(str, frames)), frame_times=[1, 2, 3])
            coarse = json.dumps({
                "summary": "A cup is on a table.",
                "tracking": {"target": "cup", "anchor_frame": 1, "observations": [
                    {"frame": 2, "state": "visible"}, {"frame": 3, "state": "unknown"},
                ]},
                "actions": [{"from_frame": 1, "to_frame": 3, "subject": "cup", "text": "The cup moves."}],
            })
            verified = '{"checks":[{"frame":2,"anchor_frame":1,"state":"same_subject","evidence":"Same blue ring on the cup."}]}'
            with (
                patch.object(OllamaClient, "chat", side_effect=[coarse, verified]) as chat,
                patch("reachreel.media.scenes.sample_source_frames") as sample,
            ):
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, sample_frames=sample)
        self.assertEqual(result["visibility"]["observations"][-1]["state"], "tracking_lost")
        self.assertNotIn("refinement", result["timed_actions"][0])
        self.assertEqual(result["timed_actions"][0]["visibility_gap"], {"time": 3, "state": "tracking_lost"})
        self.assertEqual(result["actions"], [])
        sample.assert_not_called()
        self.assertEqual(chat.call_count, 2)

    def test_vlm_densifies_first_loss_and_requires_blocker_overlap_with_the_short_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in range(3)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 4.0, frames=list(map(str, frames)), frame_times=[1.0, 2.0, 3.0])
            coarse = {"tracking": {"target": "walker", "anchor_frame": 1, "anchor_box": [100, 220, 260, 640],
                                   "observations": [{"frame": 2, "state": "unknown"}, {"frame": 3, "state": "unknown"}]}}
            unknown = {"identity": "unknown"}
            reviews = [coarse, unknown, unknown]
            contacts = [
                {"identity": "same_subject", "box": [150, 160, 310, 640], "evidence": "Same yellow sleeve"},
                {"identity": "same_subject", "box": [210, 220, 370, 640], "evidence": "Same yellow sleeve"},
                {"identity": "unknown"},
                {"identity": "hidden", "box": [270, 180, 620, 700], "occluder": "passerby",
                 "evidence": "The passerby covers the walking path."},
            ]
            contacts.append(contacts[-1].copy())
            def sample(_scene, times):
                if times[0] > 1.84:
                    self.assertGreaterEqual(times[0], 1.915)
                    self.assertLess(times[-1], 2.0)
                    return []
                self.assertLess(times[0], 1.3)
                self.assertGreater(times[-1], 2.0)
                self.assertIn(2.0, times)
                self.assertLessEqual(len(times), 7)
                return [(1.52, b"before"), (1.68, b"next"), (1.84, b"uncertain"),
                        (2.0, b"blocked"), (2.16, b"still blocked")]

            retries = [unknown, {"relation": "open"}, unknown]
            with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, [*reviews, *contacts, *retries])) as chat:
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en",
                                       sample_frames=sample, crop_frame=lambda data, _: data)
            contacts[-2]["box"] = contacts[-1]["box"] = [700, 180, 980, 700]
            with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, [*reviews, *contacts, *retries, unknown])):
                unrelated = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en",
                                          sample_frames=sample, crop_frame=lambda data, _: data)
            with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, [*reviews, *([contacts[0]] * 5)])):
                repeated = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en",
                                          sample_frames=sample, crop_frame=lambda data, _: data)
        self.assertEqual([r["state"] for r in result["visibility"]["observations"]],
                         ["visible", "occluded", "tracking_lost"])
        track = result["visibility"]["short_track"]
        self.assertEqual([r["time"] for r in track], [1.52, 1.68, 1.84, 2.0, 2.16])
        self.assertEqual(track[2]["state"], "tracking_lost")
        self.assertEqual(track[3]["predicted_box"], (330, 220, 490, 640))
        self.assertEqual(track[-1]["predicted_box"], (390, 220, 550, 640))
        self.assertEqual(unrelated["visibility"]["observations"][1]["state"], "tracking_lost")
        self.assertEqual(unrelated["visibility"]["short_track"][-1]["state"], "tracking_lost")
        self.assertEqual({row["state"] for row in repeated["visibility"]["short_track"]}, {"tracking_lost"})
        for call in chat.call_args_list[-5:]:
            self.assertEqual(sum(row["type"] == "image_url" for row in call.args[0][0]["content"]), 2)

    def test_vlm_reanchors_a_missing_position_and_checks_a_separate_blocker_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in range(2)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 2.1, frames=list(map(str, frames)), frame_times=[1.0, 2.0])
            coarse = {"tracking": {"target": "walker", "anchor_frame": 1, "anchor_box": [100, 220, 260, 640],
                                   "observations": [{"frame": 2, "state": "unknown"}]}}
            unknown = {"identity": "unknown", "box": [110, 120, 170, 300]}
            replies = [coarse, unknown,
                       {"identity": "same_subject", "box": [350, 100, 450, 800], "evidence": "Same dark trousers"},
                       {"identity": "hidden", "box": [440, 0, 950, 1000], "occluder": "foreground coat",
                        "evidence": "A foreground coat may hide the person."}, unknown, unknown,
                       {"identity": "same_subject", "box": [441, 200, 735, 800], "evidence": "Same shoe and trouser leg"},
                       unknown,
                       {"relation": "open"},
                       {"relation": "covers", "box": [150, 0, 920, 1000], "occluder": "foreground coat",
                        "evidence": "The coat covers the predicted side of the walkway."}]

            def sample(_scene, _times):
                return [(1.52, b"before"), (1.68, b"move"), (1.84, b"uncertain"), (2.0, b"blocked")]

            with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, replies)):
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en",
                                       sample_frames=sample, crop_frame=lambda data, _: data)
        self.assertEqual(result["visibility"]["short_track"][1]["box"], (380, 200, 480, 800))
        self.assertEqual(result["visibility"]["observations"][-1]["state"], "occluded")

    def test_vlm_recovers_the_visible_trailing_fragment_from_an_oversized_box(self):
        scene = Scene(1, 0.0, 2.25)
        visibility = {"target": "walker", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": 0.8, "state": "visible"}, {"frame": 2, "time": 2.16, "state": "tracking_lost"},
        ]}
        evidence = {1: (0.8, "data:image/jpeg;base64,YQ=="), 2: (2.16, "data:image/jpeg;base64,Yg==")}
        unknown = {"identity": "unknown"}
        replies = [
            {"identity": "same_subject", "box": [600, 150, 760, 900], "evidence": "Same dark garment."},
            {"identity": "same_subject", "box": [620, 150, 810, 900], "evidence": "Same dark trousers."},
            unknown,
            {"identity": "hidden", "box": [690, 0, 1000, 1000], "occluder": "red coat", "evidence": "Coat in front."},
            {"identity": "hidden", "box": [900, 0, 1000, 1000], "occluder": "red coat", "evidence": "Coat in front."},
            {"identity": "same_subject", "box": [200, 0, 998, 820], "occluder": "red coat", "evidence": "Trailing shoe."},
            {"relation": "covers", "box": [565, 0, 999, 1000], "occluder": "red coat", "evidence": "Separate red coat."},
            unknown,
            {"relation": "covers", "box": [205, 550, 995, 960], "occluder": "red coat", "evidence": "Lower garment fills the path."},
        ]
        def sample(_scene, _times):
            return [(1.28, b"start"), (1.52, b"step"), (1.68, b"trailing"), (2.0, b"block"), (2.16, b"covered")]

        with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, replies)):
            _refine_occlusion(OllamaClient("http://localhost", "fake"), scene, visibility, evidence, sample, "en",
                              tracking={}, crop_frame=lambda data, _: data)

        fragment = visibility["short_track"][2]
        self.assertEqual(fragment["state"], "visible")
        self.assertEqual(fragment["box"], (649, 525, 802, 914))
        self.assertEqual(visibility["short_track"][3]["predicted_box"], (707, 553, 860, 942))
        self.assertEqual(visibility["observations"][-1]["state"], "occluded")

    def test_vlm_marks_conflicting_visibility_evidence_as_lost(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in (1, 2)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 4.0, frames=list(map(str, frames)), frame_times=[1, 2])
            coarse = json.dumps({
                "summary": "A pedestrian crosses.",
                "tracking": {"target": "pedestrian", "anchor_frame": 1, "observations": [
                    {"frame": 2, "state": "visible"},
                ]},
                "actions": [{"from_frame": 1, "to_frame": 2, "subject": "pedestrian", "text": "The pedestrian walks."}],
            })
            verified = '{"checks":[{"frame":2,"anchor_frame":1,"state":"occluded","occluder":"bus","evidence":"The bus covers the marked sidewalk position."}]}'
            with (
                patch.object(OllamaClient, "chat", side_effect=[coarse, verified]),
                patch("reachreel.media.scenes.sample_source_frames", return_value=[]) as sample,
            ):
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, sample_frames=sample)
        self.assertEqual(result["visibility"]["observations"][-1]["state"], "tracking_lost")
        sample.assert_not_called()

    def test_vlm_verifies_visible_observations_even_without_action_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{index}.jpg" for index in (1, 2)]
            for index, frame in enumerate(frames):
                frame.write_bytes(bytes([index]))
            scene = Scene(1, 0.0, 4.0, frames=list(map(str, frames)), frame_times=[1, 2])
            coarse = '{"summary":"A sign.","tracking":{"target":"red sign","anchor_frame":1,"observations":[{"frame":2,"state":"visible"}]}}'
            with patch.object(OllamaClient, "chat", side_effect=[coarse, '{"checks":[]}']):
                result = analyze_scene(OllamaClient("http://localhost", "fake"), scene)
        self.assertEqual(result["visibility"]["observations"][-1]["state"], "tracking_lost")

    def test_extract_frames_keeps_decoded_times_aligned_after_dedup(self):
        def grab(_video, time, path, _width):
            path.write_bytes(b"jpeg")
            return round(time + 0.025, 3)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scene = Scene(1, 0.0, 6.0)
            signatures = iter([bytes([0]), bytes([0]), bytes([100])])
            with (
                patch("reachreel.media.scenes._grab_frame", side_effect=grab),
                patch("reachreel.media.scenes._frame_signature", side_effect=signatures),
            ):
                extract_frames(root / "source.mp4", [scene], root / "frames")
        self.assertEqual(scene.frame_times, [0.275, 5.775])
        self.assertEqual([Path(frame).name for frame in scene.frames], ["scene_0001_00.jpg", "scene_0001_02.jpg"])

    def test_vlm_shared_cache_reuse(self):
        self.addCleanup(set_language, current_language())
        set_language("en")
        scene_settings = {
            "base_url": "http://127.0.0.1:1",
            "content_language": "zh",
            "model": "qwen3-vl:8b-instruct",
            "max_width": 768,
            "frame_dedup": 0.0,
            "context": "",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frame = root / "frame.jpg"
            frame.write_bytes(b"frame")
            source = Scene(id=1, start=0.0, end=2.0, frames=[str(frame)])
            scenes = [Scene(id=1, start=0.0, end=2.0, frames=[str(frame)])]
            with (
                patch("reachreel.engines.vlm.analyze_scene", return_value={"summary": "cached summary"}) as analyze,
                self.assertLogs("reachreel.engines.vlm", level="INFO") as logs,
            ):
                analyze_scenes([source], shared_cache_path=root / "shared.json", **scene_settings)
                flags = analyze_scenes(
                    scenes,
                    cache_path=root / "vlm_cache.json",
                    shared_cache_path=root / "shared.json",
                    **scene_settings,
                )
                analyze.assert_called_once()
        self.assertEqual(scenes[0].summary, "cached summary")
        self.assertEqual(flags, [])
        self.assertIn("Analyze scenes 1/1 (100%) · reused 1", "\n".join(logs.output))

    def test_vlm_progress_distinguishes_partial_scenes_from_failures(self):
        self.addCleanup(set_language, current_language())
        set_language("en")
        scenes = [Scene(1, 0, 1), Scene(2, 1, 2)]

        def analyze(_client, scene, **kwargs):
            if scene.id == 2:
                raise RuntimeError("Analysis failed")
            return {"summary": "A usable scene", "quality": {
                "code": "vlm.partial_shots", "params": {"scene": 1, "shots": 1}, "severity": "warning",
            }}

        with (
            self.assertLogs("reachreel.engines.vlm", level="INFO") as logs,
            patch("reachreel.engines.vlm.analyze_scene", side_effect=analyze),
        ):
            analyze_scenes(scenes, base_url="http://127.0.0.1:1", model="fake", content_language="en")
        self.assertEqual(scenes[0].summary, "A usable scene")
        self.assertIn("Analyze scenes 2/2 (100%) · failed 1 · partial 1", "\n".join(logs.output))

    def test_vlm_settings_key_includes_frame_selection_and_local_sampling(self):
        base = {
            "content_language": "zh",
            "model": "qwen3-vl:8b-instruct",
            "max_width": 768,
            "context": "ski trip",
        }
        self.assertEqual(
            vlm_settings_key(frame_dedup=4.0, **base),
            vlm_settings_key(frame_dedup=4.0, **base),
        )
        # A different duplicate-frame threshold changes which frames are sent,
        # so it must invalidate the VLM cache.
        self.assertNotEqual(
            vlm_settings_key(frame_dedup=0.0, **base),
            vlm_settings_key(frame_dedup=4.0, **base),
        )
        self.assertNotEqual(
            vlm_settings_key(frame_dedup=4.0, local_sampling=False, **base),
            vlm_settings_key(frame_dedup=4.0, local_sampling=True, **base),
        )

    def test_tts_shared_cache_reuse(self):
        settings = Settings(tts_engine="say", voice="Tingting", kokoro_model="m")
        text = "hello"
        key = hashlib.sha1(
            f"say|m|Tingting|1.0000|{text}".encode()
        ).hexdigest()[:16]

        class NeverEngine:
            def synthesize(self, text, out, *, speed=1.0):
                raise AssertionError("shared cache should avoid synthesis")

        segment = NarrationSegment(id=1, scene_ids=[1], text=text)
        with tempfile.TemporaryDirectory() as tmp:
            shared_dir = Path(tmp) / "shared"
            shared_dir.mkdir()
            with wave.open(str(shared_dir / f"{key}.wav"), "wb") as pcm:
                pcm.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                pcm.writeframes(b"\x00\x00" * 72000)
            with patch(
                "reachreel.engines.tts.make_engine", return_value=NeverEngine()
            ):
                flags = synthesize_segments(
                    [segment],
                    Path(tmp) / "tts",
                    settings,
                    shared_dir=shared_dir,
                )
            self.assertTrue(Path(segment.audio_path).exists())
        self.assertEqual(segment.duration, 1.5)
        self.assertEqual(flags, [])

    def test_subtitle_presets_and_margins(self):
        settings = Settings()
        self.assertEqual(subtitle_margins(settings), (36, 50, 50))
        self.assertEqual(
            set(SUBTITLE_PRESETS), {"douyin", "reels", "shorts", "landscape"}
        )
        for name, preset in SUBTITLE_PRESETS.items():
            settings.subtitle_preset = name
            self.assertEqual(
                subtitle_margins(settings),
                (preset["margin_v"], preset["margin_left"], preset["margin_right"]),
            )
        settings.subtitle_preset = "bogus"
        self.assertEqual(subtitle_margins(settings), (36, 50, 50))

    def test_split_text_keeps_english_words(self):
        text = "The wind crosses the valley and the light fades."
        pieces = _split_text(text, 18)
        self.assertTrue(pieces)
        self.assertTrue(all(len(piece) <= 18 for piece in pieces))
        self.assertEqual(" ".join(pieces).split(), text.split())

    def test_split_text_english_prefers_sentences_and_balances_lines(self):
        text = "Mist drifts over the gorge. Sunlight breaks across the stone wall."
        pieces = _split_text(text, 42)
        self.assertEqual(
            pieces,
            ["Mist drifts over the gorge.", "Sunlight breaks across the stone wall."],
        )
        # Single-letter words like "a" or "I" must never be glued without a space.
        short_word_text = "Morning light climbs above a ridge as I walk."
        short_pieces = _split_text(short_word_text, 28)
        self.assertTrue(all(len(piece) <= 28 for piece in short_pieces))
        self.assertEqual(" ".join(short_pieces).split(), short_word_text.split())

    def test_split_for_tts_preserves_english_words(self):
        paragraph = (
            "Morning mist lifts from the river as sunlight breaks over the canyon walls. "
            "At the edge of the gorge, the water drops with a steady roar that you feel "
            "before you hear. Mist drifts across the stone railing and catches the late "
            "afternoon light before the wind carries it downstream."
        )
        chunks = _split_for_tts(paragraph, primary_language="en")
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(all(len(chunk) <= 250 for chunk in chunks))
        self.assertEqual(" ".join(chunks).split(), paragraph.split())

    def test_write_ass_english_uses_latin_font_hint(self):
        settings = Settings(content_language="en")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "en.ass"
            write_ass([Cue(0.0, 2.0, "Hello world.")], path, width=1920, height=1080, settings=settings)
            text = path.read_text(encoding="utf-8")
        self.assertIn("Default,Helvetica Neue,48,", text)

    def test_subtitle_track_language_follows_content_language(self):
        self.assertEqual(subtitle_track_language(Settings(content_language="zh")), "chi")
        self.assertEqual(subtitle_track_language(Settings(content_language="en")), "eng")

    def test_clean_text_english_preserves_closing_quotes(self):
        self.assertEqual(_clean_text('He said, "Hold on."', "en"), 'He said, "Hold on."')
        self.assertEqual(_clean_text("Mist rises over the water", "en"), "Mist rises over the water.")

    def test_chinese_script_preserves_spaces_in_english_names(self):
        raw = [{"scene_ids": [1], "text": "远处 有 Fun Slope 拱门"}]
        segments = _normalise_segments(raw, [Scene(1, 0, 10)], "zh")
        self.assertEqual(_clean_text(segments[0].text, "zh"), "远处有Fun Slope拱门。")

    def test_kokoro_validates_voice_before_segment_retries(self):
        settings = Settings(content_language="en", voice="zf_xiaoxiao")
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError) as ctx:
            synthesize_segments(
                [NarrationSegment(id=1, scene_ids=[1], text="Hello.")],
                Path(tmp),
                settings,
                retries=2,
            )
        self.assertIn("zf_xiaoxiao", str(ctx.exception))

    def test_kokoro_reports_missing_english_g2p_dependencies(self):
        engine = KokoroEngine(Settings(content_language="en"))
        profile = engine.language()
        with patch(
            "reachreel.engines.tts.check_tts_dependencies",
            return_value=(False, "missing en_core_web_sm"),
        ), self.assertRaises(RuntimeError) as ctx:
            engine._ensure_g2p(profile)
        self.assertIn("en_core_web_sm", str(ctx.exception))

    def test_cue_timing_favours_sentence_pauses(self):
        segments = [
            NarrationSegment(
                id=1,
                scene_ids=[1],
                text="短。很长的第二句话。",
                start=0.0,
                end=4.0,
                duration=4.0,
            )
        ]
        cues = cues_from_timeline(segments, max_chars=8, max_lines=1)
        self.assertEqual(len(cues), 2)
        self.assertLess(cues[0].end - cues[0].start, cues[1].end - cues[1].start)

    def test_write_ass_uses_preset_margins(self):
        settings = Settings()
        settings.subtitle_preset = "douyin"
        settings.subtitle_size = 52
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ass"
            write_ass([Cue(0.0, 1.0, "x")], path, width=1080, height=1920, settings=settings)
            text = path.read_text(encoding="utf-8")
        self.assertIn(",2,80,80,280,1", text)

    def test_loudnorm_helpers(self):
        settings = Settings()
        single = _loudnorm_filter(settings)
        self.assertIn("loudnorm=I=-14.0", single)
        self.assertNotIn("linear=true", single)
        measured = {
            "input_i": "-20.1",
            "input_tp": "-3.2",
            "input_lra": "5.1",
            "input_thresh": "-30.2",
            "target_offset": "0.1",
        }
        two = _loudnorm_filter(settings, measured)
        self.assertIn("measured_I=-20.1", two)
        self.assertIn("linear=true", two)
        stderr = json.dumps(measured)
        self.assertEqual(_parse_loudnorm_json(stderr)["input_i"], "-20.1")
        self.assertIsNone(_parse_loudnorm_json('{"input_i": "-inf"}'))
        self.assertIsNone(_parse_loudnorm_json("no json"))

    def test_mix_filter_graph_narration_only(self):
        settings = Settings()
        graph = mix_filter_graph(
            duration=10.0, has_ambient=False, has_bgm=False, settings=settings
        )
        self.assertEqual(len(graph), 2)
        self.assertIn("channel_layouts=stereo[nar]", graph[0])
        self.assertEqual(graph[-1], "[nar]anull[premix]")
        self.assertNotIn("sidechaincompress", ";".join(graph))

    def test_mix_filter_graph_ambient_only(self):
        settings = Settings()
        graph = mix_filter_graph(
            duration=10.0, has_ambient=True, has_bgm=False, settings=settings
        )
        joined = ";".join(graph)
        self.assertIn("asplit=2[nar][sc_amb]", joined)
        self.assertIn("volume=0.160[amb]", joined)
        self.assertIn("[amb][sc_amb]sidechaincompress=", joined)
        self.assertNotIn("sc_bgm", joined)
        self.assertIn("[nar][amb_duck]amix=inputs=2:duration=longest:normalize=0[premix]", joined)

    def test_mix_filter_graph_bgm_only(self):
        settings = Settings()
        settings.bgm_volume = 0.2
        graph = mix_filter_graph(
            duration=10.0, has_ambient=False, has_bgm=True, settings=settings
        )
        joined = ";".join(graph)
        self.assertIn("asplit=2[nar][sc_bgm]", joined)
        self.assertIn("volume=0.200", joined)
        self.assertIn("[2:a]aformat=", joined)
        self.assertNotIn("sc_amb", joined)
        self.assertIn("[nar][bgm_duck]amix=inputs=2", joined)

    def test_mix_filter_graph_ambient_and_bgm(self):
        settings = Settings()
        settings.ambient_duck_db = -18.0
        settings.bgm_duck_db = -24.0
        graph = mix_filter_graph(
            duration=10.0, has_ambient=True, has_bgm=True, settings=settings
        )
        joined = ";".join(graph)
        self.assertIn("asplit=3[nar][sc_amb][sc_bgm]", joined)
        self.assertIn("ratio=9.0", joined)  # ambient 18 dB / 2 db-per-ratio
        self.assertIn("ratio=12.0", joined)  # bgm 24 dB / 2 db-per-ratio
        self.assertIn("amix=inputs=3:duration=longest:normalize=0[premix]", joined)
        self.assertTrue(graph[-1].endswith("[premix]"))

    def test_mix_filter_graph_skips_zero_volume_ambient(self):
        settings = Settings()
        settings.ambient_volume = 0.0
        graph = mix_filter_graph(
            duration=10.0, has_ambient=True, has_bgm=False, settings=settings
        )
        self.assertNotIn("sidechaincompress", ";".join(graph))
        self.assertEqual(graph[-1], "[nar]anull[premix]")

    def test_mix_filter_graph_clamps_duck_ratios(self):
        settings = Settings()
        settings.ambient_duck_db = -1.0  # below the 2.0 floor
        settings.bgm_duck_db = -400.0  # above the 20.0 ceiling
        joined = ";".join(
            mix_filter_graph(duration=5.0, has_ambient=True, has_bgm=True, settings=settings)
        )
        self.assertIn("ratio=2.0", joined)
        self.assertIn("ratio=20.0", joined)

    def test_bgm_fade_filter(self):
        settings = Settings()
        settings.bgm_fade_seconds = 2.0
        self.assertIn("afade=t=out:st=8.000:d=2.000", _bgm_filter(settings, 10.0))
        settings.bgm_fade_seconds = 0.0
        self.assertNotIn("afade", _bgm_filter(settings, 10.0))

    def test_write_script_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "work"
            pipeline = Pipeline(Path(tmp) / "clip.mp4", Settings(), workdir=workdir)
            pipeline._info = VideoInfo(
                path=str(Path(tmp) / "clip.mp4"),
                duration=60.0,
                width=1920,
                height=1080,
                fps=30.0,
                has_audio=True,
            )
            pipeline._scenes = [Scene(id=1, start=0.0, end=10.0), Scene(id=2, start=10.0, end=20.0)]
            pipeline._segments = [
                NarrationSegment(id=1, scene_ids=[1], text="第一段。"),
                NarrationSegment(id=2, scene_ids=[2], text="第二段。"),
            ]
            path = pipeline.write_script_md()
            text = path.read_text(encoding="utf-8")
        self.assertIn("第一段。", text)
        self.assertIn("第二段。", text)
        self.assertIn("| 1 | 1 |", text)

    def test_asr_fallback_records_quality_flag(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "reachreel.media.subtitles.transcribe_with_mlx_whisper",
            return_value=None,
        ):
            flags = []
            cues = build_subtitles(
                Path(tmp) / "missing.wav",
                [
                    NarrationSegment(
                        id=1,
                        scene_ids=[1],
                        text="第一句。",
                        duration=1.0,
                        start=0.0,
                        end=1.0,
                    )
                ],
                Path(tmp) / "sub.srt",
                Settings(),
                flags=flags,
            )
        self.assertTrue(cues)
        self.assertEqual([flag.code for flag in flags], ["asr.fallback"])

    def test_mlx_whisper_exposes_resolved_ffmpeg_dir_on_path(self):
        from types import SimpleNamespace

        from reachreel.media.subtitles import transcribe_with_mlx_whisper

        seen_paths: list[str] = []

        def fake_generate(audio_path, **kwargs):
            seen_paths.append(os.environ.get("PATH", ""))
            return SimpleNamespace(text="", segments=[], language="zh")

        fake_utils = SimpleNamespace(
            load_model=lambda model_id: SimpleNamespace(_processor=object(), generate=fake_generate)
        )
        fake_stt = SimpleNamespace(utils=fake_utils)
        fake_audio = SimpleNamespace(stt=fake_stt)
        fake_ffmpeg = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
        with (
            patch.dict(
                "sys.modules",
                {
                    "mlx_audio": fake_audio,
                    "mlx_audio.stt": fake_stt,
                    "mlx_audio.stt.utils": fake_utils,
                },
            ),
            patch.dict("os.environ", {"PATH": "/usr/bin:/bin"}, clear=False),
            patch("reachreel.media.subtitles.find_ffmpeg", return_value=fake_ffmpeg),
            patch("reachreel.media.subtitles.local_hf_model", side_effect=lambda m: m),
        ):
            result = transcribe_with_mlx_whisper(
                Path("/tmp/narration.wav"),
                model="mlx-community/whisper-large-v3-turbo",
                language="zh",
            )
            restored_path = os.environ.get("PATH", "")

        self.assertEqual(result, {"text": "", "segments": [], "language": "zh"})
        self.assertEqual(len(seen_paths), 1)
        self.assertEqual(seen_paths[0].split(os.pathsep)[0], "/opt/homebrew/opt/ffmpeg-full/bin")
        self.assertEqual(restored_path, "/usr/bin:/bin")

    def test_style_presets_custom_override_and_oral_polish(self):
        self.assertEqual(Settings.load(overrides={"style_preset": "spoken"}).style_preset, "oral")
        self.assertEqual(Settings.load(overrides={"style_preset": "written"}).style_preset, "literary")
        self.assertEqual(Settings.load(overrides={"style_preset": "unknown"}).style_preset, "oral")

        custom = Settings(style_preset="oral", style="东北老铁唠嗑风格")
        self.assertEqual(custom.resolved_style(), "东北老铁唠嗑风格")
        self.assertIn("指定风格", custom.resolved_style_guidance())

        scenes = [Scene(
            id=1, start=0.0, end=8.0, summary="孩童于雪中滑行",
            actions=["小朋友在雪地里滑过去了"],
        )]

        class FakeClient:
            def __init__(self):
                self.prompts: list[str] = []

            def chat(self, messages, **_kwargs):
                self.prompts.append(messages[0]["content"])
                if "scene_facts" in self.prompts[-1]:
                    return '[{"id":1,"evidence":["孩童于雪中滑行","小朋友在雪地里滑过去了"]}]'
                if len(self.prompts) == 1:
                    return '[{"scene_ids":[1],"text":"孩童于雪中滑行。"}]'
                return '[{"scene_ids":[1],"text":"小朋友在雪地里滑过去了。"}]'

        # Default oral preset runs the spoken polish pass.
        oral_client = FakeClient()
        segs = generate_script(
            scenes,
            duration=15.0,
            client=oral_client,
            style="",
            style_preset="oral",
            oral_polish=True,
        )
        self.assertEqual(len(oral_client.prompts), 3)
        self.assertIn("口语", oral_client.prompts[0])
        self.assertEqual(segs[0].text, "小朋友在雪地里滑过去了。")

        # Literary preset skips the oral polish pass.
        lit_client = FakeClient()
        segs_lit = generate_script(
            scenes,
            duration=15.0,
            client=lit_client,
            style="",
            style_preset="literary",
            oral_polish=True,
        )
        self.assertEqual(len(lit_client.prompts), 2)
        self.assertEqual(segs_lit[0].text, "孩童于雪中滑行。")

        # Custom style also skips automatic oral rewriting.
        custom_client = FakeClient()
        generate_script(
            scenes,
            duration=15.0,
            client=custom_client,
            style="文言游记",
            style_preset="oral",
            oral_polish=True,
        )
        self.assertEqual(len(custom_client.prompts), 2)
        self.assertIn("文言游记", custom_client.prompts[0])

    def test_normalise_segments_preserves_optional_tts_overrides(self):
        scenes = [Scene(id=1, start=0.0, end=5.0)]
        segments = _normalise_segments(
            [
                {
                    "scene_ids": [1],
                    "text": "这一下太刺激了！",
                    "voice": "Vivian",
                    "instruct": "语气兴奋一点",
                    "speed": 1.1,
                }
            ],
            scenes,
            "zh",
        )
        self.assertEqual(segments[0].voice, "Vivian")
        self.assertEqual(segments[0].instruct, "语气兴奋一点")
        self.assertAlmostEqual(segments[0].speed, 1.1)

    def test_script_rejects_oversized_polish_and_checks_the_kept_draft(self):
        scenes = [Scene(1, 0, 12, summary="A skier crosses the slope.")]
        draft = [{"scene_ids": [1], "text": "A skier crosses the slope."}]
        long_rewrite = [{"scene_ids": [1], "text": "Birds fly through the forest. " * 20}]
        with patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=[
            json.dumps(draft), json.dumps(long_rewrite),
            '[{"id": 1, "evidence": ["A skier crosses the slope."]}]',
        ]) as chat:
            segments = generate_script(
                scenes, duration=12, client=OllamaClient("http://localhost", "fake"),
                style="", cps=10, content_language="en",
            )
        self.assertEqual([segment.text for segment in segments], [draft[0]["text"]])
        self.assertIn(scenes[0].summary, chat.call_args.args[0][0]["content"])
        self.assertNotIn("Birds fly", chat.call_args.args[0][0]["content"])
        self.assertEqual(chat.call_count, 3)

    def test_unsupported_polish_preserves_the_grounded_original_and_its_action_citation(self):
        original = "The blade is set down and comes to rest."
        polished = "The blade is slammed down and stays still."
        scene = Scene(1, 0, 12, timed_actions=[{
            "text": original, "start": 2., "end": 3., "from_frame": 1, "to_frame": 2,
            "placement_evidence": {"support": "board", "rest_confirmed_at": 3.4},
        }])
        replies = [
            [{"scene_ids": [1], "text": original}],
            [{"scene_ids": [1], "text": polished}],
            [{"id": 1, "paraphrases": [{"claim": polished, "fact": original}]}],
            [{"id": 1, "supported": False}],
            [{"id": 1, "evidence": [original]}],
        ]
        with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, replies)) as chat:
            segment, = generate_script([scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                                       style="", cps=10, content_language="en")
        self.assertEqual(segment.text, original)
        witness, = segment.action_evidence["witnesses"]
        self.assertEqual((witness["start"], witness["end"]), (2., 3.4))
        self.assertEqual(chat.call_count, 5)

    def test_generated_narration_splits_sentences_with_distinct_action_windows(self):
        for language, first, second, separator, cps in (
            ("en", "The cup is set down.", "The hand moves again.", " ", 12),
            ("zh", "杯子被放到桌上。", "手随后移开。", "", 4),
        ):
            for onset in (2.8, 7.):
                with self.subTest(language=language, onset=onset):
                    scene = Scene(1, 0, 12, timed_actions=[
                        {"text": first, "start": 2., "end": 3., "from_frame": 1, "to_frame": 2,
                         "placement_evidence": {"support": "table", "rest_confirmed_at": 3.4}},
                        {"text": second, "start": onset, "end": onset + 1, "from_frame": 3, "to_frame": 4,
                         "motion_evidence": {"before": onset, "after": onset + 1}},
                    ])
                    draft = first + separator + second
                    replies = [
                        [{"scene_ids": [1], "text": draft}],
                        [{"id": 1, "evidence": [first, second]}],
                    ]
                    with patch.object(OllamaClient, "chat", side_effect=map(json.dumps, replies)):
                        segments = generate_script(
                            [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                            style="", oral_polish=False, cps=cps, content_language=language,
                        )
                    if onset == 7:
                        self.assertEqual([(segment.id, segment.text) for segment in segments], [(1, first), (2, second)])
                        self.assertEqual([segment.action_evidence["witnesses"][0]["start"] for segment in segments], [2., 7.])
                    else:
                        self.assertEqual([segment.text for segment in segments], [draft])

    def test_script_replaces_unsupported_or_unanchored_draft_with_scene_summary(self):
        scenes = [Scene(7, 0, 12, summary="A skier crosses the slope.")]
        raw = '[{"scene_ids":[7],"text":"Birds fly."},{"scene_ids":[99],"text":"It is snowing."}]'
        with patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=[
            raw, '[{"id": 1, "evidence": ["Birds fly."]}]',
            '[]',
        ]) as chat:
            segments = generate_script(
                scenes, duration=12, client=OllamaClient("http://localhost", "fake"),
                style="Plain", cps=10, content_language="en",
            )
        self.assertNotIn("It is snowing", chat.call_args_list[1].args[0][0]["content"])
        self.assertEqual([(item.scene_ids, item.text) for item in segments], [([7], scenes[0].summary)])

    def test_script_drops_a_new_claim_even_if_model_approves_the_line(self):
        scene = Scene(1, 0, 12, summary="A skier crosses the slope.")
        mixed = '[{"scene_ids":[1],"text":"A skier crosses the slope. Their skis sparkle."}]'
        approved = '[{"id":1,"evidence":["A skier crosses the slope."]}]'
        with patch.object(OllamaClient, "chat", side_effect=[mixed, approved, '[]']):
            segments = generate_script(
                [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                style="Plain", cps=10, content_language="en",
            )
        self.assertEqual([segment.text for segment in segments], [scene.summary])

    def test_script_does_not_treat_an_action_candidate_as_a_fact(self):
        candidate = "The skier starts moving."
        scene = Scene(
            1, 0, 12, summary="A skier is on the slope.", actions=[candidate],
            timed_actions=[{"text": candidate, "start": 2.0, "end": 5.0, "from_frame": 1, "to_frame": 2}],
        )
        draft = json.dumps([{"scene_ids": [1], "text": candidate}])
        approved = json.dumps([{"id": 1, "evidence": [candidate]}])
        with patch.object(OllamaClient, "chat", side_effect=[draft, approved, '[]']) as chat:
            segments = generate_script(
                [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                style="Plain", cps=10, content_language="en",
            )
        self.assertNotIn(candidate, chat.call_args_list[0].args[0][0]["content"])
        self.assertEqual([segment.text for segment in segments], [scene.summary])

    def test_script_records_confirmed_action_ranges_for_grounded_and_fallback_lines(self):
        fact = "The tool comes to rest on the board."
        candidate = "The cook reaches for another tool."
        scene = Scene(
            1, 0, 12, summary="A board is visible.", actions=[fact, candidate], timed_actions=[
                {"text": fact, "start": 4.0, "end": 5.0, "from_frame": 1, "to_frame": 2,
                 "placement_evidence": {"support": "board", "rest_confirmed_at": 5.2}},
                {"text": candidate, "start": 7.0, "end": 8.0, "from_frame": 2, "to_frame": 3},
            ],
        )
        draft = json.dumps([{"scene_ids": [1], "text": fact}])
        approved = json.dumps([{"id": 1, "evidence": [fact]}])
        selected = json.dumps([{"scene_id": 1, "fact": 2}])
        for responses in ([draft, approved], [draft, "[]", selected]):
            with (
                self.subTest(responses=responses),
                patch.object(OllamaClient, "chat", side_effect=responses) as chat,
            ):
                segment, = generate_script(
                    [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                    style="Plain", cps=10, content_language="en",
                )
                self.assertIn(fact, chat.call_args_list[0].args[0][0]["content"])
                self.assertNotIn(candidate, chat.call_args_list[0].args[0][0]["content"])
                self.assertEqual(segment.to_dict()["action_evidence"], {
                    "narration": fact,
                    "witnesses": [{"claim": fact.rstrip(".").lower(), "scene_id": 1,
                                   "fact": fact, "start": 4.0, "end": 5.2}],
                })

    def test_analyze_rechecks_a_frame_fact_without_showing_other_times_to_the_reviewer(self):
        fact = "Three ink crosses are visible."
        overview = {"summary": "A hand marks a wooden strip.", "details": [fact],
                    "frame_facts": [{"text": fact, "from_frame": 1, "to_frame": 2}]}
        accepted = {"supported": True, "evidence": "Three separated ink crosses."}
        with tempfile.TemporaryDirectory() as directory:
            files = [Path(directory) / f"{index}.jpg" for index in range(2)]
            for index, path in enumerate(files):
                path.write_bytes(bytes([index]))
            scene = Scene(1, 0, 9, frames=list(map(str, files)), frame_times=[5., 8.])
            for reviews, expected in (
                ([{"supported": False, "evidence": "Two marks are visible."}], []),
                ([accepted, accepted], [{"text": fact, "start": 5., "end": 8.}]),
            ):
                with self.subTest(reviews=reviews), patch.object(
                    OllamaClient, "chat", side_effect=map(json.dumps, [overview, *reviews]),
                ) as chat:
                    result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language="en")
                self.assertNotIn(fact, result["details"])
                self.assertEqual(result["frame_facts"], expected)
                self.assertEqual(chat.call_count, len(reviews) + 1)
                for call in chat.call_args_list[1:]:
                    images = [item for item in call.args[0][0]["content"] if item["type"] == "image_url"]
                    self.assertEqual(len(images), 1)

    def test_coarse_scene_prose_cannot_bypass_frame_fact_review_for_precise_counts(self):
        for language, count, stable in (
            ("en", "The wooden plank has three visible 'X' marks.", "A green ruler lies behind the plank."),
            ("zh", "\u6728\u677f\u4e0a\u6709\u4e09\u4e2a\u53c9\u53f7\u3002",
             "\u6728\u677f\u540e\u9762\u6709\u4e00\u628a\u7eff\u8272\u5c3a\u5b50\u3002"),
        ):
            overview = {"summary": count, "details": [count, stable], "narration_hint": count, "subjects": [count]}
            with self.subTest(language=language), tempfile.TemporaryDirectory() as directory:
                frame = Path(directory) / "shot.jpg"
                frame.write_bytes(b"frame")
                scene = Scene(1, 0, 5, frames=[str(frame)], frame_times=[1.])
                with patch.object(OllamaClient, "chat", return_value=json.dumps(overview)):
                    result = analyze_scene(OllamaClient("http://localhost", "fake"), scene, content_language=language)
            self.assertEqual(result["summary"], "")
            self.assertEqual(result["details"], [stable])
            self.assertEqual(result["subjects"], [])
            self.assertEqual(result["narration_hint"], "")

    def test_scene_fact_citation_anchors_speech_and_is_lost_when_either_witness_is_cut(self):
        from reachreel.domain.models import load_narration_segments
        from reachreel.generation.script import (
            _fallback_segments,
            _fit_segments,
            lost_narration_claims,
            narration_witness_ranges,
        )

        claim = "The stamp is visible on the envelope."
        scene = Scene(1, 0, 9)
        scene.frame_facts = [{"text": claim, "start": 5., "end": 8.}]
        segment, = _fallback_segments([scene], "en")
        segment, = load_narration_segments({"segments": [segment.to_dict()]})
        citation, = narration_witness_ranges(segment, {1: scene})[claim[:-1].lower()]
        self.assertEqual((citation.kind, citation.playback_start, citation.end), ("frame_fact", 5., 8.))
        fit = {"duration": 9, "cps": 14.5, "target_chars": 100, "start_offset": .7,
               "tail_padding": .8, "min_gap_seconds": .28}
        self.assertEqual(_fit_segments([segment], {1: scene}, **fit), [segment])
        self.assertEqual(_fit_segments([segment], {1: scene}, **{**fit, "cps": 10}), [])
        for keep, loses_fact in (([(4.5, 8.5)], False), ([(5.5, 8.5)], True), ([(4.5, 8.)], True),
                                 ([(4.5, 6.), (7., 8.5)], True)):
            projected, _ = build_keep_cuts(keep, 9).project_scenes([scene])
            retained = {item.id: item for item in projected}
            with self.subTest(keep=keep):
                self.assertEqual(bool(lost_narration_claims(segment, {1: scene}, retained)), loses_fact)
                self.assertEqual(bool(_fallback_segments(projected, "en")), not loses_fact)

    def test_script_recovers_with_selected_scene_facts_without_freeform_text(self):
        scenes = [
            Scene(4, 0, 8, summary="A skier crosses the slope.", details=["Purple light falls on the snow"]),
            Scene(8, 8, 16, summary="A skier holds two poles.", details=["A fence lines the slope"]),
        ]
        draft = '[{"scene_ids":[4],"text":"A bird lands."}]'
        selections = '[{"scene_id":4,"fact":2,"text":"Fake"},{"scene_id":8,"fact":1},{"scene_id":8,"fact":2}]'
        with patch.object(OllamaClient, "chat", side_effect=[draft, '[]', '[]', selections]):
            segments = generate_script(
                scenes, duration=16, client=OllamaClient("http://localhost", "fake"),
                style="Plain", cps=10, content_language="en",
            )
        self.assertEqual(
            [(segment.scene_ids, segment.text) for segment in segments],
            [([4], "Purple light falls on the snow."), ([8], scenes[1].summary)],
        )

    def test_default_narration_prioritizes_a_confirmed_short_action_over_an_approved_static_line(self):
        summary = "滑手穿着蓝色上衣。"
        claim = "滑手腾空后落回滑板。"
        scene = Scene(1, 0, 6.6, summary=summary, timed_actions=[{
            "text": claim, "subject": "滑手", "start": 2.536, "end": 2.67, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": 2.203, "active": 2.536, "after": 2.67, "context_end": 5.67,
                               "observations": ["rolling", "airborne", "rolling again"], "identity": "blue shirt"},
        }])
        draft = json.dumps([{"scene_ids": [1], "text": summary}])
        grounding = json.dumps([{"id": 1, "evidence": [summary]}])
        for brief, expected in (("", claim), ("介绍滑手的衣着", summary)):
            with self.subTest(brief=brief), patch.object(OllamaClient, "chat", side_effect=[draft, grounding]):
                segment, = generate_script(
                    [scene], duration=6.6, client=OllamaClient("http://localhost", "fake"),
                    brief=brief, style="Plain",
                )
                self.assertEqual(segment.text, expected)
                if not brief:
                    self.assertEqual(segment.action_evidence["witnesses"][0]["end"], 2.67)

    def test_script_skips_the_model_when_even_the_minimum_line_cannot_fit(self):
        scene = Scene(1, 0, 2.3, summary="A player prepares a shot.")
        with patch.object(OllamaClient, "chat", side_effect=OllamaError("writer unavailable")) as writer:
            segments = generate_script(
                [scene], duration=2.3, client=OllamaClient("http://localhost", "fake"), style="",
                content_language="en",
            )
        self.assertEqual(segments, [])
        writer.assert_not_called()

    def test_script_uses_only_fitting_verified_lines_when_the_writer_fails(self):
        claim = "跳起，落地滑行。"
        confirmed = Scene(1, 0, 6.6, summary="滑手穿着蓝色上衣。", timed_actions=[{
            "text": claim, "subject": "滑手", "start": 2.536, "end": 2.67, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": 2.203, "active": 2.536, "after": 2.67, "context_end": 5.67,
                               "observations": ["rolling", "airborne", "rolling again"], "identity": "blue shirt"},
        }])
        client = OllamaClient("http://localhost", "fake")
        failure = OllamaError("writer unavailable")
        with patch.object(client, "chat", side_effect=failure) as writer:
            segment, = generate_script([confirmed], duration=6.6, client=client, style="")
        self.assertEqual((segment.id, segment.text), (1, claim))
        self.assertEqual({(row["start"], row["end"]) for row in segment.action_evidence["witnesses"]},
                         {(2.203, 2.67)})
        writer.assert_called_once()
        self.assertEqual(writer.call_args.kwargs["retries"], 1)

        unverified = Scene(1, 0, 6.6, summary=confirmed.summary)
        for scene, brief, style, duration in (
            (confirmed, "介绍滑手的衣着", "", 6.6),
            (confirmed, "", "Literary", 6.6),
            (unverified, "", "", 6.6),
            (confirmed, "", "", 4.6),
        ):
            with (
                self.subTest(brief=brief, style=style, duration=duration),
                patch.object(client, "chat", side_effect=failure),
                self.assertRaises(OllamaError),
            ):
                generate_script([scene], duration=duration, client=client, style=style, brief=brief)

    def test_default_narration_completes_a_partial_short_action_when_the_result_fits(self):
        claim = "跳起，落地滑行。"
        partial = "跳起。"
        draft = json.dumps([{"scene_ids": [1], "text": partial}])
        grounding = json.dumps([{"id": 1, "evidence": [claim]}])
        for brief, context_end, expected in (("", 5.67, claim), ("", 3.8, partial), ("讲起跳", 5.67, partial)):
            scene = Scene(1, 0, 6.6, timed_actions=[{
                "text": claim, "subject": "滑手", "start": 2.536, "end": 2.67, "from_frame": 1, "to_frame": 2,
                "phase_evidence": {"before": 2.203, "active": 2.536, "after": 2.67, "context_end": context_end,
                                   "observations": ["rolling", "airborne", "rolling again"], "identity": "blue shirt"},
            }])
            with (self.subTest(brief=brief, context_end=context_end),
                  patch.object(OllamaClient, "chat", side_effect=[draft, grounding])):
                segment, = generate_script(
                    [scene], duration=6.6, client=OllamaClient("http://localhost", "fake"),
                    brief=brief, style="Plain", cps=5.,
                )
                self.assertEqual(segment.text, expected)
                self.assertEqual({row["claim"] for row in segment.action_evidence["witnesses"]},
                                 {"跳起", "落地滑行"} if expected == claim else {"跳起"})

    def test_script_fallback_prefers_a_citable_action_over_a_later_static_view(self):
        fact = "The tumbler is set down on the tray."
        scenes = [
            Scene(1, 0, 4.5, summary="A hand lowers a tumbler.", timed_actions=[{
                "text": fact, "start": .467, "end": 2.033, "from_frame": 1, "to_frame": 2, "subject": "tumbler",
                "placement_evidence": {"support": "tray", "rest_confirmed_at": 4.467},
            }]),
            Scene(2, 4.5, 9.0, summary="The tumbler sits on the tray."),
        ]
        draft = '[{"scene_ids":[1],"text":"The hand reaches for a bottle."}]'
        selection = '[{"scene_id":2,"fact":1}]'
        with patch.object(OllamaClient, "chat", side_effect=[draft, '[]', selection]):
            segment, = generate_script(
                scenes, duration=9, client=OllamaClient("http://localhost", "fake"),
                style="Plain", cps=14.5, content_language="en",
            )
        self.assertEqual(segment.text, fact)
        self.assertIsNotNone(segment.action_evidence)
        self.assertEqual(segment.action_evidence["witnesses"][0]["end"], 4.467)

    def test_repeated_short_action_narration_binds_each_line_to_one_occurrence(self):
        fact = "She jumps, then lands."
        occurrences = ((.5, 1., 1.5, 6.), (6., 6.5, 7., 11.))
        scene = Scene(1, 0, 12, timed_actions=[{
            "text": fact, "start": active, "end": after, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": before, "active": active, "after": after, "context_end": context_end,
                               "observations": ("Approach.", "Airborne.", "Back on the ground."),
                               "identity": "Same athlete."},
        } for before, active, after, context_end in occurrences])
        for drafts, density, expected in (
            (1, 1., [{(.5, 1.5)}, {(6., 7.)}]),
            (2, 1., [{(.5, 1.5)}, {(6., 7.)}]),
            (1, .2, [{(.5, 1.5)}]),
        ):
            draft = json.dumps([{"scene_ids": [1], "text": fact}] * drafts)
            approved = json.dumps([{"id": index + 1, "evidence": [fact]} for index in range(drafts)])
            with self.subTest(drafts=drafts, density=density), patch.object(
                OllamaClient, "chat", side_effect=[draft, approved],
            ):
                segments = generate_script(
                    [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                    style="Plain", cps=18, density=density, content_language="en",
                )
                self.assertEqual([segment.text for segment in segments], [fact] * len(expected))
                self.assertEqual([
                    {(row["start"], row["end"]) for row in segment.action_evidence["witnesses"]} for segment in segments
                ], expected)

        with patch.object(OllamaClient, "chat", side_effect=OllamaError("writer unavailable")):
            recovered = generate_script(
                [scene], duration=12, client=OllamaClient("http://localhost", "fake"),
                style="", cps=18, density=1., content_language="en",
            )
        self.assertEqual([
            {(row["start"], row["end"]) for row in segment.action_evidence["witnesses"]} for segment in recovered
        ], [{(.5, 1.5)}, {(6., 7.)}])

    def test_script_fallback_reserves_space_for_a_later_action_over_an_earlier_state(self):
        opening = "The tray is red."
        action = "The cup is set down."
        scenes = [
            Scene(1, 0, 5, frame_facts=[{"text": opening, "start": .7, "end": 4.}]),
            Scene(2, 5, 10, timed_actions=[{
                "text": action, "start": 5.8, "end": 8.2, "from_frame": 1, "to_frame": 2,
                "placement_evidence": {"support": "tray", "rest_confirmed_at": 8.5},
            }]),
        ]
        with patch.object(OllamaClient, "chat", return_value="[]"):
            line, = generate_script(scenes, duration=10, client=OllamaClient("http://localhost", "fake"),
                                    style="Plain", cps=10, density=.24, content_language="en")
            both = generate_script(scenes, duration=10, client=OllamaClient("http://localhost", "fake"),
                                   style="Plain", cps=10, density=.6, content_language="en")
        self.assertEqual(line.text, action)
        self.assertEqual(line.action_evidence["witnesses"][0]["start"], 5.8)
        self.assertEqual([segment.text for segment in both], [opening, action])

    def test_script_requires_source_evidence_for_a_pickup_claim(self):
        claim = "The cup is lifted clear of its support."
        draft = json.dumps([{"scene_ids": [1], "text": claim}])
        approved = json.dumps([{"id": 1, "evidence": [claim]}])
        for proof in ({}, {"lift_evidence": {"support": "tray", "supported_at": .5}}):
            scene = Scene(1, 0.0, 7.0, summary=claim, details=["A tray is visible."], timed_actions=[{
                "text": claim, "start": .9, "end": 1.2, "from_frame": 1, "to_frame": 2, **proof,
            }])
            with self.subTest(proof=proof), patch.object(OllamaClient, "chat", side_effect=[draft, approved, "[]"]):
                segment, = generate_script(
                    [scene], duration=7, client=OllamaClient("http://localhost", "fake"),
                    style="Plain", cps=14.5, content_language="en", brief=claim,
                )
            if proof:
                self.assertEqual(segment.text, claim)
                self.assertEqual(segment.action_evidence["witnesses"][0]["start"], .5)
            else:
                self.assertEqual(segment.text, "A tray is visible.")

    def test_supported_pickup_and_placement_narration_wait_for_the_visible_result(self):
        from reachreel.generation.script import narration_witness_ranges

        for claim, proof, expected in (
            ("The cup is lifted clear of its support.", {"lift_evidence": {"support": "tray", "supported_at": 1.}},
             (1., 2.4, 2.4)),
            ("The cup is set down and comes to rest.",
             {"placement_evidence": {"support": "tray", "rest_confirmed_at": 2.8}}, (1.5, 2.4, 2.8)),
        ):
            action = {"text": claim, "start": 1.5, "end": 2.4, "from_frame": 1, "to_frame": 2, **proof}
            scene = Scene(1, 0, 5, timed_actions=[action])
            with self.subTest(claim=claim):
                source, = next(iter(narration_witness_ranges(NarrationSegment(1, [1], claim), {1: scene}).values()))
                self.assertEqual((source.start, source.playback_start, source.playback_end), expected)

    def test_short_script_uses_a_complete_supported_clause_at_default_pace(self):
        for duration, language, fact, expected in (
            (3.12, "en", "The sign is red and circular, located on the sidewalk near a storefront.",
             "The sign is red and circular."),
            (3.12, "zh", "标志是红色的。它旁边是一家商店的玻璃门。", "标志是红色的。"),
        ):
            with self.subTest(language=language), patch.object(OllamaClient, "chat", return_value="[]"):
                segments = generate_script(
                    [Scene(1, 0, duration, summary=fact)], duration=duration,
                    client=OllamaClient("http://localhost", "fake"), style="Plain", content_language=language,
                    cps=14.5 if language == "en" else 3.9, density=1, start_offset=.1, tail_padding=.1,
                )
                self.assertEqual([segment.text for segment in segments], [expected])

    def test_short_script_omits_narration_when_only_a_qualified_statement_fits(self):
        facts = ["The sign is fully visible, but only in the reflection of the storefront window.",
                 "The sign is visible. It actually appears only in the reflection of a storefront window."]
        for fact in facts:
            scene = Scene(1, 0, 2.4, summary=fact)
            with self.subTest(fact=fact), patch.object(OllamaClient, "chat", return_value="[]"):
                self.assertEqual(generate_script(
                    [scene], duration=2.4, client=OllamaClient("http://localhost", "fake"), style="Plain",
                    content_language="en", cps=14.5, density=1, start_offset=.1, tail_padding=.1,
                ), [])

    def test_short_script_compacts_a_long_scene_fact_only_after_independent_verification(self):
        fact = "Pedestrians walk along a busy city sidewalk next to an old building."
        scene = Scene(1, 0, 4.48, summary=fact)
        candidate = "Pedestrians walk."
        for supported in (True, False):
            proposals = json.dumps([{"scene_id": 1, "fact": 1, "text": candidate}])
            reviewed = json.dumps([{"id": 1, "supported": supported}])
            with self.subTest(supported=supported), patch.object(
                OllamaClient, "chat", side_effect=["[]", proposals, reviewed],
            ) as chat:
                segments = generate_script([scene], duration=scene.end, client=OllamaClient("http://localhost", "fake"),
                                           style="Plain", content_language="en", cps=14.5)
            self.assertEqual([segment.text for segment in segments], [candidate] if supported else [])
            self.assertIn('"max_chars": 40', chat.call_args_list[1].args[0][0]["content"])
            schema = chat.call_args_list[1].kwargs["response_schema"]
            fields = schema["properties"]["segments"]["items"]["properties"]
            self.assertEqual(fields["text"]["maxLength"], 40)
            self.assertIn(fact, chat.call_args_list[2].args[0][0]["content"])

    def test_short_script_rejects_over_budget_or_unlisted_compact_proposals(self):
        fact = "Pedestrians walk along a busy city sidewalk next to an old building."
        replies = json.dumps([
            {"scene_id": 1, "fact": 1, "text": fact},
            {"scene_id": 1, "fact": 2, "text": "Pedestrians walk."},
            {"scene_id": 1, "fact": 1, "text": "Three pedestrians walk."},
        ])
        with patch.object(OllamaClient, "chat", side_effect=["[]", replies]) as chat:
            segments = generate_script([Scene(1, 0, 4.48, summary=fact)], duration=4.48,
                                       client=OllamaClient("http://localhost", "fake"),
                                       style="Plain", content_language="en", cps=14.5)
        self.assertEqual(segments, [])
        self.assertEqual(chat.call_count, 2)

    def test_short_script_preserves_scope_even_if_the_model_approves_its_omission(self):
        fact = "A sign is visible only as a reflection in a storefront window."
        short = json.dumps([{"scene_id": 1, "fact": 1, "text": "A sign is visible."}])
        approved = '[{"id":1,"supported":true}]'
        with patch.object(OllamaClient, "chat", side_effect=["[]", short, approved]) as chat:
            segments = generate_script([Scene(1, 0, 3.2, summary=fact)], duration=3.2,
                                       client=OllamaClient("http://localhost", "fake"),
                                       style="Plain", content_language="en", cps=14.5)
        self.assertEqual(segments, [])
        self.assertEqual(chat.call_count, 1)

    def test_short_fallback_does_not_reserve_a_phrase_for_a_scene_where_it_cannot_fit(self):
        scenes = [
            Scene(1, 0, 1.1, summary="The sign is red and circular, located on the sidewalk near a storefront."),
            Scene(2, 1.1, 4.0, summary="The sign is red and circular."),
        ]
        with patch.object(OllamaClient, "chat", return_value="[]"):
            segment, = generate_script(scenes, duration=4, client=OllamaClient("http://localhost", "fake"),
                                       style="Plain", content_language="en", cps=14.5, density=1,
                                       start_offset=.1, tail_padding=.1)
        self.assertEqual((segment.scene_ids, segment.text), ([2], scenes[1].summary))

    def test_tts_table_in_config_and_ref_audio_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            ref = Path(tmp) / "voices" / "me.wav"
            ref.parent.mkdir(parents=True)
            ref.write_bytes(b"RIFF" + b"\x00" * 40)
            cfg.write_text(
                f'data_root = "{Path(tmp)}"\n'
                '[tts]\n'
                'engine = "qwen3"\n'
                "speed = 0.92\n"
                'instruct = "轻松聊天感"\n'
                'ref_audio = "voices/me.wav"\n'
                'ref_text = "你好，这是我的声音。"\n'
                "temperature = 0.75\n"
                "top_p = 0.9\n"
                "top_k = 40\n"
                "repetition_penalty = 1.1\n"
                "seed = 42\n"
                "chunk_pause = 0.2\n"
                "pitch = -1.5\n"
                "volume = 1.15\n",
                encoding="utf-8",
            )
            clean_env = {k: v for k, v in os.environ.items() if not k.startswith("REACHREEL_")}
            with patch.dict(os.environ, clean_env, clear=True):
                settings = Settings.load(cfg)
        self.assertEqual(settings.tts_engine, "qwen3")
        self.assertAlmostEqual(settings.tts_speed, 0.92)
        self.assertEqual(settings.tts_instruct, "轻松聊天感")
        self.assertEqual(Path(settings.tts_ref_audio).resolve(), ref.resolve())
        self.assertEqual(settings.tts_ref_text, "你好，这是我的声音。")
        self.assertAlmostEqual(settings.tts_temperature, 0.75)
        self.assertAlmostEqual(settings.tts_top_p, 0.9)
        self.assertEqual(settings.tts_top_k, 40)
        self.assertAlmostEqual(settings.tts_repetition_penalty, 1.1)
        self.assertEqual(settings.tts_seed, 42)
        self.assertAlmostEqual(settings.tts_chunk_pause_seconds, 0.2)
        self.assertAlmostEqual(settings.tts_pitch, -1.5)
        self.assertAlmostEqual(settings.tts_volume, 1.15)
        self.assertIn("Base", settings.resolved_qwen3_model())
        self.assertEqual(settings.resolved_voice(), "")

    def test_tts_audio_filter_chain_and_cache_key(self):
        self.assertIsNone(_tts_audio_filter_chain())
        chain = _tts_audio_filter_chain(speed=1.1, pitch=-2.0, volume=1.2)
        self.assertIn("aresample=24000", chain)
        self.assertIn("asetrate=", chain)
        self.assertIn("atempo=", chain)
        self.assertIn("volume=1.2000", chain)

        base = Settings(tts_engine="qwen3", tts_instruct="自然放松")
        k1 = tts_cache_key(base, "你好", speed=1.0, voice="Serena", instruct="自然放松")
        k2 = tts_cache_key(base, "你好", speed=1.0, voice="Serena", instruct="特别兴奋")
        base_pitch = Settings(tts_engine="qwen3", tts_instruct="自然放松", tts_pitch=-1.0)
        k3 = tts_cache_key(base_pitch, "你好", speed=1.0, voice="Serena", instruct="自然放松")
        self.assertNotEqual(k1, k2)
        self.assertNotEqual(k1, k3)

    def test_qwen3_engine_routing_and_validation(self):
        self.assertIsInstance(make_engine(Settings(tts_engine="qwen3")), Qwen3TTSEngine)

        with self.assertRaises(ValueError):
            validate_ref_audio("bad\x00path.wav")
        with self.assertRaises(FileNotFoundError):
            validate_ref_audio("/nonexistent/sample.wav")
        with tempfile.TemporaryDirectory() as tmp:
            bad_ext = Path(tmp) / "note.txt"
            bad_ext.write_text("hi", encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_ref_audio(str(bad_ext))

        # Mocked model generation for custom_voice, voice_design, and base cloning.
        import types

        import numpy as np

        calls: list[tuple[str, dict]] = []

        class FakeConfig:
            def __init__(self, model_type):
                self.tts_model_type = model_type

        class FakeModel:
            def __init__(self, model_type):
                self.config = FakeConfig(model_type)
                self.supported_speakers = ["Serena", "Vivian", "Ryan"]

            def generate(self, text, **kwargs):
                calls.append((text, kwargs))
                yield types.SimpleNamespace(
                    audio=np.zeros(2400, dtype=np.float32),
                    sample_rate=24000,
                )

        with tempfile.TemporaryDirectory() as tmp, patch(
            "reachreel.engines.tts.check_tts_dependencies", return_value=(True, "")
        ):
            out = Path(tmp) / "out.wav"
            settings = Settings(
                tts_engine="qwen3",
                voice="Serena",
                tts_instruct="像朋友聊天",
                tts_temperature=0.7,
                tts_top_p=0.95,
                tts_top_k=30,
                tts_repetition_penalty=1.05,
            )
            engine = Qwen3TTSEngine(settings)
            engine._model = FakeModel("custom_voice")
            with patch("reachreel.engines.tts._finalize_tts_wav", return_value=0.5):
                dur = engine.synthesize("测试一下。", out, speed=1.05)
            self.assertEqual(dur, 0.5)
            self.assertEqual(calls[-1][1]["voice"], "Serena")
            self.assertEqual(calls[-1][1]["instruct"], "像朋友聊天")
            self.assertEqual(calls[-1][1]["lang_code"], "Chinese")
            self.assertAlmostEqual(calls[-1][1]["temperature"], 0.7)

            # VoiceDesign requires instruct.
            engine._model = FakeModel("voice_design")
            with self.assertRaisesRegex(RuntimeError, "VoiceDesign model requires tts_instruct"):
                engine.synthesize("测试。", out, instruct="")

            # Base cloning requires ref_audio.
            engine._model = FakeModel("base")
            with self.assertRaisesRegex(RuntimeError, r"Base model requires tts_ref_audio \(--voice-reference-audio\)"):
                engine.synthesize("测试。", out)

            ref_wav = Path(tmp) / "ref.wav"
            ref_wav.write_bytes(b"RIFF" + b"\x00" * 40)
            engine.settings.tts_ref_audio = str(ref_wav)
            engine.settings.tts_ref_text = "参考文本"
            with patch("reachreel.engines.tts._finalize_tts_wav", return_value=0.5):
                engine.synthesize("克隆测试。", out)
            self.assertEqual(calls[-1][1]["ref_audio"], str(ref_wav.resolve()))
            self.assertEqual(calls[-1][1]["ref_text"], "参考文本")
            self.assertNotIn("voice", calls[-1][1])

    def test_synthesize_segments_forwards_per_segment_overrides(self):
        recorded: list[tuple[str, float, str | None, str | None]] = []

        class OverrideEngine:
            supports_segment_overrides = True

            def synthesize(self, text, out, *, speed=1.0, voice=None, instruct=None):
                recorded.append((text, speed, voice, instruct))
                out.write_bytes(b"0" * 2048)
                return 1.2

        segments = [
            NarrationSegment(
                id=1,
                scene_ids=[1],
                text="第一段",
                voice="Vivian",
                instruct="开心一点",
                speed=1.15,
            )
        ]
        with tempfile.TemporaryDirectory() as tmp, patch(
            "reachreel.engines.tts.make_engine", return_value=OverrideEngine()
        ):
            flags = synthesize_segments(
                segments,
                Path(tmp),
                Settings(tts_engine="qwen3", voice="Serena"),
                retries=0,
            )
        self.assertEqual(flags, [])
        self.assertEqual(recorded, [("第一段", 1.15, "Vivian", "开心一点")])

    def test_cli_parses_style_and_tts_options_and_voices_command(self):
        import io
        from contextlib import redirect_stdout

        import click

        from reachreel.cli.root import build_cli, main

        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            make_cmd = cli.get_command(ctx, "make")
            self.assertIsNotNone(make_cmd)
            sub = make_cmd.make_context(
                "make",
                [
                    "clip.mp4",
                    "--narration-preset",
                    "casual",
                    "--narration-style",
                    "朋友聊天",
                    "--no-oral-polish",
                    "--voice-engine",
                    "qwen3",
                    "--voice",
                    "Serena",
                    "--voice-speed",
                    "0.95",
                    "--voice-instructions",
                    "自然放松",
                ],
            )
            self.assertEqual(sub.params["narration_preset"], "casual")
            self.assertEqual(sub.params["narration_style"], "朋友聊天")
            self.assertFalse(sub.params["oral_polish"])
            self.assertEqual(sub.params["voice_engine"], "qwen3")
            self.assertEqual(sub.params["voice"], "Serena")
            self.assertAlmostEqual(sub.params["voice_speed"], 0.95)
            self.assertEqual(sub.params["voice_instructions"], "自然放松")

            script_cmd = cli.get_command(ctx, "script")
            self.assertIsNotNone(script_cmd)
            sub_on = script_cmd.make_context("script", ["work", "--oral-polish"])
            self.assertTrue(sub_on.params["oral_polish"])
        finally:
            runtime.close()

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["voices", "--format", "json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertIn("oral", payload["style_presets"])
        self.assertIn("Serena", payload["voices"]["qwen3"]["zh-CN"])
        self.assertIn("zf_xiaoxiao", payload["voices"]["kokoro"]["zh-CN"])

    def test_segment_to_dict_omits_unset_overrides_and_workdir_context_resets_stale_fields(self):
        from reachreel.pipeline.context import resolve_workdir_context

        plain = NarrationSegment(id=1, scene_ids=[1], text="hi").to_dict()
        self.assertNotIn("speed", plain)
        self.assertNotIn("voice", plain)
        self.assertNotIn("instruct", plain)
        custom = NarrationSegment(
            id=1, scene_ids=[1], text="hi", voice="Vivian", instruct="warm", speed=1.1
        ).to_dict()
        self.assertEqual(custom["voice"], "Vivian")
        self.assertEqual(custom["instruct"], "warm")
        self.assertAlmostEqual(custom["speed"], 1.1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"0")
            workdir = root / "work"
            workdir.mkdir()
            (workdir / "manifest.json").write_text(
                json.dumps(
                    {
                        "video": {"path": str(video)},
                        "settings": {"tts_engine": "kokoro", "voice": "zf_xiaoxiao"},
                        "settings_snapshot": {
                            "tts_engine": "kokoro",
                            "voice": "zf_xiaoxiao",
                            "style": "旧的默认散文风格",
                        },
                    }
                ),
                encoding="utf-8",
            )
            # Switching engine to qwen3 without voice clears stale Kokoro voice.
            _, _, tts_settings, _ = resolve_workdir_context(workdir, overrides={"tts_engine": "qwen3"})
            self.assertEqual(tts_settings.tts_engine, "qwen3")
            self.assertEqual(tts_settings.voice, "")
            self.assertEqual(tts_settings.resolved_voice(), "Serena")

            # Passing style_preset without style clears stale custom style from manifest.
            _, _, script_settings, _ = resolve_workdir_context(workdir, overrides={"style_preset": "oral"})
            self.assertEqual(script_settings.style_preset, "oral")
            self.assertEqual(script_settings.style, "")


if __name__ == "__main__":
    unittest.main()
