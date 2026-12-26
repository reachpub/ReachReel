"""Unit tests for automated travel storytelling: audio profile, arc VLM, and peak swell."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from reachreel.core.config import Settings
from reachreel.domain.models import Scene
from reachreel.engines.vlm import analyze_scenes, analyze_travel_arc
from reachreel.media.audio import mix_filter_graph
from reachreel.media.audio_profile import (
    detect_energy_trend,
    find_peak_window,
    format_audio_context,
)


class _FakeArcClient:
    def __init__(self, reply: dict) -> None:
        self.reply = json.dumps(reply, ensure_ascii=False)
        self.calls = 0

    def chat(self, messages: list[dict], **kwargs) -> str:
        self.calls += 1
        return self.reply


class AudioProfileTest(unittest.TestCase):
    def test_detect_energy_trends(self) -> None:
        self.assertEqual(detect_energy_trend([-30.0, -29.0, -26.0, -24.0, -20.0, -18.0]), "rising")
        self.assertEqual(detect_energy_trend([-18.0, -19.0, -22.0, -25.0, -28.0, -30.0]), "falling")
        self.assertEqual(detect_energy_trend([-30.0, -29.0, -18.0, -17.0, -29.0, -30.0]), "peak_middle")
        self.assertEqual(detect_energy_trend([-22.0, -21.5, -22.2, -21.8, -22.0, -21.6]), "steady")

    def test_find_peak_window(self) -> None:
        curve = [-30.0] * 6 + [-15.0, -14.0, -13.0, -14.5] + [-28.0] * 6
        peak = find_peak_window(curve, duration=16.0)
        self.assertIsNotNone(peak)
        assert peak is not None
        self.assertGreaterEqual(peak[0], 5.0)
        self.assertLessEqual(peak[1], 11.0)

    def test_format_audio_context_bilingual(self) -> None:
        profile = {
            "has_audio": True,
            "energy_trend": "rising",
            "peak_window": [14.0, 18.0],
            "speech_lines": [{"start": 3.0, "end": 5.0, "text": "好大啊"}],
        }
        zh = format_audio_context(profile, "zh")
        self.assertIn("14.0-18.0s", zh)
        self.assertIn("好大啊", zh)
        en = format_audio_context(profile, "en")
        self.assertIn("14.0-18.0s", en)

    def test_long_multi_sentence_segment_splits_per_sentence(self) -> None:
        from reachreel.domain.models import NarrationSegment
        from reachreel.media.subtitles import cues_from_timeline

        seg = NarrationSegment(
            id=2,
            scene_ids=[6, 7, 8],
            text="越往上。街道慢慢松开。高楼从远处冒出来。整座城忽然就亮了。",
            start=35.752,
            end=50.045,
            duration=14.293,
        )
        cues = cues_from_timeline([seg], max_chars=18, max_lines=2, max_seconds=6.0)
        self.assertEqual(len(cues), 4)
        self.assertEqual("".join(c.text.replace("\n", "") for c in cues), seg.text)
        self.assertAlmostEqual(cues[0].start, 35.752, places=2)
        self.assertAlmostEqual(cues[-1].end, 50.045, places=2)

    def test_place_segments_prevents_domino_lag(self) -> None:
        from reachreel.domain.models import NarrationSegment
        from reachreel.domain.timeline import place_segments

        scenes = [
            Scene(id=6, start=35.4, end=42.5),
            Scene(id=7, start=42.5, end=49.6),
        ]
        segments = [
            NarrationSegment(id=1, scene_ids=[6], text="一二三", duration=8.4),
            NarrationSegment(id=2, scene_ids=[7], text="四五六", duration=4.5),
        ]
        place_segments(segments, scenes, 49.6, Settings(min_gap_seconds=0.28), estimate_only=True)
        # Segment 1 is gently tightened so segment 2 starts closer to S7 (42.5s) instead of 44.1s.
        self.assertLess(segments[0].duration, 8.4)
        self.assertLess(segments[1].start, 43.0)

    def test_mix_filter_graph_peak_window_swell(self) -> None:
        settings = Settings(ambient_volume=0.2, ambient_clean="on")
        graph = ";".join(
            mix_filter_graph(
                duration=25.0,
                has_ambient=True,
                has_bgm=False,
                settings=settings,
                peak_window=(12.0, 17.0),
                normalize_narration=True,
            )
        )
        self.assertIn("loudnorm=I=-16:TP=-1.5:LRA=9", graph)
        self.assertIn("between(t,12.00,17.00)", graph)
        self.assertIn("highpass=f=100", graph)


class TravelArcVlmTest(unittest.TestCase):
    def test_analyze_travel_arc_single_call(self) -> None:
        scenes = [
            Scene(id=1, start=0.0, end=8.0, frames=["/tmp/f1.jpg", "/tmp/f2.jpg"]),
            Scene(id=2, start=8.0, end=16.0, frames=["/tmp/f3.jpg", "/tmp/f4.jpg"]),
            Scene(id=3, start=16.0, end=24.0, frames=["/tmp/f5.jpg", "/tmp/f6.jpg"]),
        ]
        reply = {
            "place": "尼亚加拉大瀑布",
            "arc_summary": "从远望全貌一路逼近到水雾扑面的震撼瞬间",
            "mood_arc": "平静 -> 期待 -> 震撼",
            "peak_window": [16.0, 21.0],
            "beats": [
                {"scene_id": 1, "summary": "远看整面水墙", "subjects": ["瀑布"], "details": ["开阔"], "mood": "平静", "narration_hint": "第一眼感叹"},
                {"scene_id": 2, "summary": "船头切开浪花靠近", "subjects": ["浪花"], "details": ["水汽变浓"], "mood": "期待", "narration_hint": "越来越近"},
                {"scene_id": 3, "summary": "水雾扑满镜头", "subjects": ["水雾"], "details": ["强光反光"], "mood": "震撼", "narration_hint": "适合留白听环境声"},
            ],
        }
        client = _FakeArcClient(reply)
        fake_encoded = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=fake_encoded):
            arc, results = analyze_travel_arc(client, scenes, content_language="zh")  # type: ignore[arg-type]
        self.assertEqual(client.calls, 1)
        assert arc is not None and results is not None
        self.assertEqual(arc["mood_arc"], "平静 -> 期待 -> 震撼")
        self.assertEqual(arc["peak_window"], [16.0, 21.0])
        self.assertEqual([r["summary"] for r in results], ["远看整面水墙", "船头切开浪花靠近", "水雾扑满镜头"])

    def test_analyze_scenes_continuous_take_runs_single_arc_call(self) -> None:
        scenes = [
            Scene(id=1, start=0.0, end=8.0, frames=["/tmp/f1.jpg"]),
            Scene(id=2, start=8.0, end=16.0, frames=["/tmp/f2.jpg"]),
        ]
        reply = {
            "place": "旧金山街区",
            "arc_summary": "缆车沿着陡坡缓缓爬升",
            "mood_arc": "松弛 -> 开阔",
            "peak_window": [9.0, 13.0],
            "beats": [
                {"scene_id": 1, "summary": "穿过绿荫街角", "subjects": ["缆车"], "details": ["斜坡"], "mood": "松弛", "narration_hint": "边走边聊"},
                {"scene_id": 2, "summary": "坡顶海湾出现", "subjects": ["海湾"], "details": ["阳光"], "mood": "开阔", "narration_hint": "留白"},
            ],
        }
        fake_client = _FakeArcClient(reply)
        arc_out: dict = {}
        fake_encoded = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]
        with (
            patch("reachreel.engines.vlm.OllamaClient", return_value=fake_client),
            patch("reachreel.engines.vlm._encode_frames_content", return_value=fake_encoded),
        ):
            flags = analyze_scenes(
                scenes,
                base_url="http://localhost:11434",
                model="qwen3-vl:8b-instruct",
                workers=1,
                content_language="zh",
                analysis_mode="travel",
                continuous_take=True,
                travel_arc_out=arc_out,
            )
        self.assertEqual(flags, [])
        self.assertEqual(fake_client.calls, 1)
        self.assertEqual(scenes[0].summary, "穿过绿荫街角")
        self.assertEqual(scenes[1].summary, "坡顶海湾出现")
        self.assertEqual(arc_out["peak_window"], [9.0, 13.0])


class VisualMetricsAndBgmMoodTest(unittest.TestCase):
    def test_analyze_keyframe_metrics_static_and_darkening(self) -> None:
        import tempfile
        from pathlib import Path

        import cv2
        import numpy as np

        from reachreel.media.visual_metrics import analyze_keyframe_metrics, format_visual_metrics

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Static frames (identical scene -> steady brightness, nearly_static)
            base = np.full((144, 256), 120, dtype=np.uint8)
            cv2.rectangle(base, (80, 30), (170, 90), 200, -1)
            paths_static: list[Path] = []
            for idx in range(3):
                p = root / f"s{idx}.jpg"
                cv2.imwrite(str(p), base)
                paths_static.append(p)
            m_static = analyze_keyframe_metrics(paths_static)
            self.assertEqual(m_static["luma_trend"], "steady")
            self.assertEqual(m_static["motion_level"], "nearly_static")
            self.assertIn("几乎静止", format_visual_metrics(m_static, "zh"))
            self.assertIn("nearly static", format_visual_metrics(m_static, "en"))

            # Darkening frames
            paths_dark: list[Path] = []
            for idx, val in enumerate((180, 120, 60)):
                p = root / f"d{idx}.jpg"
                cv2.imwrite(str(p), np.full((144, 256), val, dtype=np.uint8))
                paths_dark.append(p)
            m_dark = analyze_keyframe_metrics(paths_dark)
            self.assertEqual(m_dark["luma_trend"], "darkening")

    def test_pick_bgm_prefers_matching_mood(self) -> None:
        import tempfile
        from pathlib import Path

        from reachreel.media.audio import pick_bgm

        with tempfile.TemporaryDirectory() as tmp:
            bgm_dir = Path(tmp)
            (bgm_dir / "ski-ukulele.mp3").write_bytes(b"a")
            (bgm_dir / "mist-ambient.mp3").write_bytes(b"b")
            (bgm_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "tracks": [
                            {"file": "ski-ukulele.mp3", "mood": "upbeat cheerful"},
                            {"file": "mist-ambient.mp3", "mood": "calm ambient quiet"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            settings = Settings(bgm_dir=str(bgm_dir))
            picked_doc = pick_bgm(settings, mood_hint="street_doc")
            picked_vlog = pick_bgm(settings, mood_hint="travel_vlog")
            self.assertIsNotNone(picked_doc)
            self.assertIsNotNone(picked_vlog)
            assert picked_doc is not None and picked_vlog is not None
            self.assertEqual(picked_doc.name, "mist-ambient.mp3")
            self.assertEqual(picked_vlog.name, "ski-ukulele.mp3")


class TravelCurationAndIsolationTest(unittest.TestCase):
    def test_select_labeled_arc_frames_covers_every_scene(self) -> None:
        from reachreel.engines.vlm import _select_labeled_arc_frames

        scenes_7 = [
            Scene(
                id=i,
                start=(i - 1) * 7.0,
                end=i * 7.0,
                frames=[f"/tmp/s{i}_0.jpg", f"/tmp/s{i}_1.jpg", f"/tmp/s{i}_2.jpg"],
                frame_times=[(i - 1) * 7.0 + 0.5, (i - 1) * 7.0 + 3.5, i * 7.0 - 0.5],
            )
            for i in range(1, 8)
        ]
        labeled = _select_labeled_arc_frames(scenes_7, max_frames=12)
        self.assertEqual([item[0] for item in labeled], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(labeled[0][2], "/tmp/s1_1.jpg")

        scenes_3 = scenes_7[:3]
        labeled_3 = _select_labeled_arc_frames(scenes_3, max_frames=12)
        self.assertEqual([item[0] for item in labeled_3], [1, 1, 2, 2, 3, 3])

    def test_analyze_travel_arc_parses_curation_and_normalizes(self) -> None:
        scenes = [
            Scene(id=1, start=0.0, end=7.0, frames=["/tmp/s1.jpg"]),
            Scene(id=2, start=7.0, end=14.0, frames=["/tmp/s2.jpg"]),
            Scene(id=3, start=14.0, end=21.0, frames=["/tmp/s3.jpg"]),
        ]
        reply = {
            "place": "金门大桥",
            "arc_summary": "雾中红塔开场后切到栏杆与游客",
            "mood_arc": "震撼 -> 平淡",
            "peak_window": [0.5, 5.5],
            "beats": [
                {
                    "scene_id": 1,
                    "shot_role": "HERO",
                    "worth_speaking": 5,
                    "highlight": "红塔顶部没入浓雾",
                    "skip_reason": "",
                    "summary": "大雾盖住红色塔顶",
                    "subjects": ["红塔", "浓雾"],
                    "details": ["雾气厚"],
                    "mood": "冷峻开阔",
                    "narration_hint": "点出塔顶没入浓雾",
                },
                {
                    "scene_id": 2,
                    "shot_role": "occluded",
                    "worth_speaking": 0,
                    "highlight": "",
                    "skip_reason": "前景虚焦栏杆遮挡",
                    "summary": "虚焦红栏杆挡住海面",
                    "subjects": ["栏杆"],
                    "details": ["失焦遮挡"],
                    "mood": "普通",
                    "narration_hint": "适合留白听环境声",
                },
                {
                    "scene_id": 3,
                    "shot_role": "unknown_role",
                    "worth_speaking": 99,
                    "highlight": "街头车辆",
                    "skip_reason": "",
                    "summary": "游客与蓝色货车经过",
                    "subjects": ["游客"],
                    "details": [],
                    "mood": "日常",
                    "narration_hint": "可说可不说",
                },
            ],
        }
        client = _FakeArcClient(reply)
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=[{"type": "image_url", "image_url": {"url": "x"}}]):
            arc, results = analyze_travel_arc(client, scenes, content_language="zh")  # type: ignore[arg-type]
        assert arc is not None and results is not None
        self.assertEqual(arc["curated_scene_ids"], [1, 3])
        self.assertEqual(results[0]["shot_role"], "hero")
        self.assertEqual(results[0]["worth_speaking"], 5)
        self.assertEqual(results[1]["shot_role"], "occluded")
        self.assertEqual(results[1]["worth_speaking"], 0)
        self.assertEqual(results[2]["shot_role"], "")
        self.assertEqual(results[2]["worth_speaking"], 5)

    def test_curated_travel_scenes_filtering_and_legacy_passthrough(self) -> None:
        from reachreel.generation.script import curated_travel_scenes

        legacy = [Scene(id=1, start=0.0, end=5.0, summary="a")]
        selected, has_curation = curated_travel_scenes(legacy)
        self.assertFalse(has_curation)
        self.assertEqual([s.id for s in selected], [1])

        all_filler = [
            Scene(id=1, start=0.0, end=5.0, shot_role="occluded", worth_speaking=0),
            Scene(id=2, start=5.0, end=10.0, shot_role="filler", worth_speaking=1),
        ]
        selected_empty, has_curation_empty = curated_travel_scenes(all_filler)
        self.assertTrue(has_curation_empty)
        self.assertEqual(selected_empty, [])

        mixed = [
            Scene(id=1, start=0.0, end=7.0, shot_role="hero", worth_speaking=5, highlight="雾淹红塔"),
            Scene(id=2, start=7.0, end=14.0, shot_role="transition", worth_speaking=3),
            Scene(id=3, start=14.0, end=21.0, shot_role="occluded", worth_speaking=0),
            Scene(id=4, start=21.0, end=28.0, shot_role="filler", worth_speaking=1),
        ]
        selected_mixed, has_curation_mixed = curated_travel_scenes(mixed)
        self.assertTrue(has_curation_mixed)
        self.assertEqual([s.id for s in selected_mixed], [1])

    def test_generate_script_silent_when_nothing_worth_speaking(self) -> None:
        from reachreel.domain.profile import VideoProfile
        from reachreel.generation.script import generate_script

        class _BoomClient:
            model = "fake"

            def chat(self, *args, **kwargs) -> str:
                raise AssertionError("LLM should not be called when all scenes are filtered out")

        scenes = [
            Scene(id=1, start=0.0, end=7.0, summary="栏杆遮挡", shot_role="occluded", worth_speaking=0),
            Scene(id=2, start=7.0, end=14.0, summary="普通走路", shot_role="filler", worth_speaking=1),
        ]
        profile = VideoProfile(
            genre="travel",
            subject="桥",
            viewer="游客",
            intent="感受氛围",
            tone="平静",
            narration_strategy="observe",
            editorial_focus="桥体结构",
        )
        segments = generate_script(
            scenes,
            duration=14.0,
            client=_BoomClient(),  # type: ignore[arg-type]
            style="",
            style_preset="street_doc",
            profile=profile,
            content_language="zh",
        )
        self.assertEqual(segments, [])

    def test_generate_script_isolates_curated_scenes_and_blocks_cross_talk(self) -> None:
        from reachreel.domain.profile import VideoProfile
        from reachreel.generation.script import generate_script

        captured: list[str] = []

        class _CapturingClient:
            model = "fake"
            last_finish_reason = "stop"

            def chat(self, messages: list[dict], **kwargs) -> str:
                captured.append(messages[0]["content"])
                # Attempt to return both scene 1 (hero) and scene 5 (occluded): scene 5 must be rejected.
                return json.dumps(
                    [
                        {"scene_ids": [1], "text": "浓雾正好盖住红塔顶。"},
                        {"scene_ids": [5], "text": "虚焦栏杆挡着海。"},
                    ],
                    ensure_ascii=False,
                )

        scenes = [
            Scene(
                id=1,
                start=0.0,
                end=7.0,
                place="金门大桥",
                summary="大雾盖住红色塔顶",
                highlight="红塔顶没入浓雾",
                shot_role="hero",
                worth_speaking=5,
            ),
            Scene(
                id=4,
                start=21.0,
                end=28.0,
                place="金门大桥",
                summary="远景恶魔岛轮廓",
                shot_role="transition",
                worth_speaking=2,
            ),
            Scene(
                id=5,
                start=28.0,
                end=35.0,
                place="金门大桥",
                summary="前景锈栏杆遮挡",
                shot_role="occluded",
                worth_speaking=0,
            ),
        ]
        profile = VideoProfile(
            genre="travel",
            subject="雾中穿越金门大桥远眺恶魔岛",
            viewer="游客",
            intent="感受氛围",
            tone="克制平静",
            narration_strategy="observe",
            editorial_focus="重点讲桥体结构细节与远处恶魔岛轮廓",
        )
        segments = generate_script(
            scenes,
            duration=35.0,
            client=_CapturingClient(),  # type: ignore[arg-type]
            style="",
            style_preset="street_doc",
            profile=profile,
            oral_polish=False,
            content_language="zh",
        )
        self.assertTrue(captured)
        prompt_text = captured[0]
        self.assertIn("红塔顶没入浓雾", prompt_text)
        self.assertNotIn("前景锈栏杆遮挡", prompt_text)
        self.assertNotIn("远景恶魔岛轮廓", prompt_text)
        self.assertNotIn("重点讲桥体结构细节与远处恶魔岛轮廓", prompt_text)
        self.assertEqual([s.scene_ids for s in segments], [[1]])

    def test_fit_segments_prefers_highest_worth_speaking(self) -> None:
        from reachreel.domain.models import NarrationSegment
        from reachreel.generation.script import _fit_segments, _polish_prompt

        scenes = {
            3: Scene(id=3, start=14.8, end=22.2, worth_speaking=4, highlight="游客在船上拍照"),
            5: Scene(id=5, start=29.7, end=37.1, worth_speaking=5, highlight="海豚在船边游动"),
        }
        segments = [
            NarrationSegment(id=1, scene_ids=[3], text="船上的游客都在举着手机拍。"),
            NarrationSegment(id=2, scene_ids=[5], text="三只海豚直接贴着船边游过去。"),
        ]
        # Budget only fits one line: highest worth_speaking (scene 5) must win over earlier scene 3.
        kept = _fit_segments(
            segments,
            scenes,
            duration=40.0,
            cps=3.1,
            target_chars=16,
            start_offset=0.7,
            tail_padding=0.8,
            min_gap_seconds=0.28,
            prefer_worth_speaking=True,
        )
        self.assertEqual([s.scene_ids for s in kept], [[5]])

        polish_text = _polish_prompt(kept, "旅游博主", 16, "zh", scenes=scenes)
        self.assertIn("must_reflect", polish_text)
        self.assertIn("海豚在船边游动", polish_text)

    def test_fit_segments_prefers_worth_without_dropping_earlier_valid_scene(self) -> None:
        from reachreel.domain.models import NarrationSegment
        from reachreel.generation.script import _fit_segments

        scenes = {
            3: Scene(id=3, start=14.8, end=22.2, worth_speaking=4, highlight="游客在船上拍照"),
            5: Scene(id=5, start=29.7, end=37.1, worth_speaking=5, highlight="海豚在船边游动"),
        }
        segments = [
            NarrationSegment(id=1, scene_ids=[3], text="船上的游客都在举着手机拍。"),
            NarrationSegment(id=2, scene_ids=[5], text="三只海豚直接贴着船边游过去。"),
        ]
        kept = _fit_segments(
            segments,
            scenes,
            duration=40.0,
            cps=3.1,
            target_chars=40,
            start_offset=0.7,
            tail_padding=0.8,
            min_gap_seconds=0.28,
            prefer_worth_speaking=True,
        )
        self.assertEqual([s.scene_ids for s in kept], [[3], [5]])

    def test_analyze_travel_arc_over_12_scenes_labels_every_scene(self) -> None:
        from reachreel.engines.vlm import _select_labeled_arc_frames

        scenes = [
            Scene(
                id=idx,
                start=float((idx - 1) * 4),
                end=float(idx * 4),
                frames=[f"/tmp/f{idx}_a.jpg", f"/tmp/f{idx}_b.jpg"],
            )
            for idx in range(1, 16)
        ]
        labeled = _select_labeled_arc_frames(scenes, max_frames=12)
        self.assertEqual(len(labeled), 15)
        self.assertEqual({sid for sid, _, _ in labeled}, set(range(1, 16)))

        reply = {
            "place": "老城区",
            "arc_summary": "从早市一路走到河边黄昏",
            "mood_arc": "热闹 -> 舒缓",
            "peak_window": [20.0, 24.0],
            "beats": [
                {
                    "scene_id": idx,
                    "shot_role": "hero" if idx in {1, 15} else "transition",
                    "worth_speaking": 4 if idx in {1, 15} else 1,
                    "summary": f"第{idx}段画面",
                    "subjects": ["街景"],
                    "details": [],
                    "mood": "平实",
                    "narration_hint": "",
                }
                for idx in range(1, 16)
            ],
        }
        client = _FakeArcClient(reply)
        fake_encoded = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=fake_encoded):
            arc, results = analyze_travel_arc(client, scenes, content_language="zh")  # type: ignore[arg-type]
        self.assertEqual(client.calls, 1)
        assert arc is not None and results is not None
        self.assertEqual(len(results), 15)
        self.assertEqual(arc["curated_scene_ids"], [1, 15])

        # Scenes without frames return (None, None) cleanly instead of hallucinating.
        scenes_missing = [*scenes[:2], Scene(id=3, start=8.0, end=12.0, frames=[])]
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=[]):
            arc_m, res_m = analyze_travel_arc(client, scenes_missing, content_language="zh")  # type: ignore[arg-type]
        self.assertIsNone(arc_m)
        self.assertIsNone(res_m)

    def test_generate_script_fallback_ignores_curated_out_scenes(self) -> None:
        from reachreel.generation.script import generate_script

        class _EmptyClient:
            model = "fake-llm"
            last_finish_reason = "stop"

            def chat(self, messages: list[dict], **kwargs) -> str:
                return "[]"

        scenes = [
            Scene(
                id=1,
                start=0.0,
                end=8.0,
                place="码头",
                summary="白雾漫过栈道",
                shot_role="hero",
                worth_speaking=4,
            ),
            Scene(
                id=2,
                start=8.0,
                end=16.0,
                place="码头",
                summary="栏杆挡住镜头",
                shot_role="occluded",
                worth_speaking=0,
            ),
        ]
        segments = generate_script(
            scenes,
            duration=16.0,
            client=_EmptyClient(),  # type: ignore[arg-type]
            style="",
            style_preset="citywalk",
            oral_polish=False,
            content_language="zh",
        )
        self.assertTrue(segments)
        self.assertTrue(all(set(seg.scene_ids) <= {1} for seg in segments))


class TravelCacheAndArtifactTrackingTest(unittest.TestCase):
    def test_cached_understand_preserves_existing_travel_arc(self) -> None:
        import tempfile
        from pathlib import Path

        from reachreel.domain.models import VideoInfo
        from reachreel.pipeline.orchestrator import Pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"fake-video-bytes")
            workdir = root / "job"
            workdir.mkdir()
            settings = Settings.load(overrides={"style_preset": "citywalk"})
            pipe = Pipeline(video, settings, workdir=workdir, resume=True, force=False)
            pipe._info = VideoInfo(
                path=str(video), duration=20.0, width=1280, height=720, fps=30.0, has_audio=True
            )
            pipe._scenes = [Scene(id=1, start=0.0, end=10.0, summary="街景")]
            existing_arc = {
                "place": "老街",
                "arc_summary": "从安静巷口走到热闹广场",
                "mood_arc": "安静 -> 热闹",
                "curated_scene_ids": [1],
            }
            pipe.travel_arc_path.write_text(json.dumps(existing_arc, ensure_ascii=False), encoding="utf-8")
            measured = {
                "has_audio": True,
                "energy_trend": "rising",
                "peak_window": [12.0, 16.0],
                "speech_lines": [],
            }
            with (
                patch.object(pipe, "_load_or_build_audio_profile", return_value=measured),
                patch("reachreel.pipeline.orchestrator.analyze_keyframe_metrics", return_value={}),
                patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]),
            ):
                pipe.understand(force=False)
            saved = json.loads(pipe.travel_arc_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["arc_summary"], existing_arc["arc_summary"])
            self.assertEqual(saved["mood_arc"], existing_arc["mood_arc"])
            self.assertEqual(saved["curated_scene_ids"], [1])
            self.assertEqual(saved["peak_window"], [12.0, 16.0])

    def test_audio_profile_cache_invalidates_on_language_and_mtime_change(self) -> None:
        import os
        import tempfile
        from pathlib import Path

        from reachreel.domain.models import VideoInfo
        from reachreel.pipeline.orchestrator import Pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video-content-1")
            info = VideoInfo(
                path=str(video), duration=15.0, width=1280, height=720, fps=30.0, has_audio=True
            )
            fake_profile = {
                "has_audio": True,
                "energy_trend": "steady",
                "peak_window": [4.0, 8.0],
                "speech_lines": [{"start": 1.0, "end": 2.0, "text": "hello"}],
            }
            with patch(
                "reachreel.pipeline.orchestrator.analyze_source_audio",
                return_value=fake_profile,
            ) as mock_analyze:
                zh_pipe = Pipeline(
                    video,
                    Settings.load(overrides={"content_language": "zh", "style_preset": "citywalk"}),
                    workdir=root / "job",
                    resume=True,
                )
                first = zh_pipe._load_or_build_audio_profile(info)
                self.assertEqual(mock_analyze.call_count, 1)
                self.assertIn("inputs_key", first)

                # Same inputs reuse the cache.
                zh_pipe._load_or_build_audio_profile(info)
                self.assertEqual(mock_analyze.call_count, 1)

                # Language change invalidates the cache.
                en_pipe = Pipeline(
                    video,
                    Settings.load(overrides={"content_language": "en", "style_preset": "citywalk"}),
                    workdir=root / "job",
                    resume=True,
                )
                en_pipe._load_or_build_audio_profile(info)
                self.assertEqual(mock_analyze.call_count, 2)

                # Source mtime change invalidates the cache.
                stat = video.stat()
                os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
                en_pipe._load_or_build_audio_profile(info)
                self.assertEqual(mock_analyze.call_count, 3)

    def test_manifest_and_status_track_travel_artifacts(self) -> None:
        import tempfile
        from pathlib import Path

        from reachreel.domain.models import NarrationSegment, VideoInfo
        from reachreel.pipeline.diagnostics import workdir_status
        from reachreel.pipeline.orchestrator import Pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"fake-video")
            workdir = root / "job"
            workdir.mkdir()
            pipe = Pipeline(video, Settings.load(overrides={"style_preset": "citywalk"}), workdir=workdir)
            pipe._info = VideoInfo(
                path=str(video), duration=12.0, width=1280, height=720, fps=30.0, has_audio=True
            )
            pipe._segments = [NarrationSegment(id=1, scene_ids=[1], text="你好")]
            pipe.audio_profile_path.write_text('{"energy_trend":"steady","inputs_key":"k1"}', encoding="utf-8")
            pipe.travel_arc_path.write_text('{"arc_summary":"demo"}', encoding="utf-8")
            pipe.script_path.write_text(
                json.dumps({"segments": [s.to_dict() for s in pipe._segments]}),
                encoding="utf-8",
            )
            script_inputs = pipe.stage_inputs.capture("script")
            self.assertIn("audio_profile.json", script_inputs)
            self.assertIn("travel_arc.json", script_inputs)
            pipe.write_manifest(started=0.0, burned=False, announce=False, artifact_inputs={"script": script_inputs})
            manifest = json.loads(pipe.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["files"]["audio_profile"], str(pipe.audio_profile_path))
            self.assertEqual(manifest["files"]["travel_arc"], str(pipe.travel_arc_path))

            status_ok = workdir_status(workdir)
            self.assertIn("audio_profile", status_ok["artifacts"])
            self.assertIn("travel_arc", status_ok["artifacts"])
            script_stage = next(s for s in status_ok["stages"] if s["stage"] == "script")
            self.assertEqual(script_stage["status"], "ok")

            # Deleting travel_arc.json makes script stale in status.
            pipe.travel_arc_path.unlink()
            status_stale = workdir_status(workdir)
            script_stage_stale = next(s for s in status_stale["stages"] if s["stage"] == "script")
            self.assertEqual(script_stage_stale["status"], "stale")


if __name__ == "__main__":
    unittest.main()
