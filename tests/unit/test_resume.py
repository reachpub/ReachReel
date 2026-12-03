from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.main import _workdir_context, build_parser
from reachreel.core.config import Settings
from reachreel.core.util import atomic_write_json, read_json
from reachreel.domain.cuts import build_remove_cuts, save_cuts
from reachreel.domain.models import NarrationSegment, Scene, VideoInfo
from reachreel.i18n import t
from reachreel.pipeline.orchestrator import Pipeline


class GeneratedScriptTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        video = root / "source.mp4"
        video.write_bytes(b"test video")
        self.pipeline = Pipeline(video, Settings(cache_enabled=False), workdir=root / "job")
        self.pipeline._info = VideoInfo(str(video), 10.0, 160, 90, 24.0, False)
        self.pipeline._scenes = [Scene(1, 0.0, 4.0, summary="The subject opens a door.")]
        self.generate = self.enterContext(patch("reachreel.pipeline.orchestrator.generate_script"))
        self.generate.return_value = [NarrationSegment(1, [1], "Original script.")]

    def test_generated_script_is_reused_and_regenerated_with_changed_inputs(self):
        self.pipeline.write_script()
        self.pipeline.write_script()
        self.assertEqual(self.generate.call_count, 1)
        self.pipeline.settings.brief = "New background information."
        self.pipeline.settings.style_preset = "literary"
        self.pipeline.write_script()
        self.assertEqual(self.generate.call_count, 2)
        self.assertEqual(self.generate.call_args.kwargs["style_preset"], "literary")
        self.pipeline._scenes[0].summary = "The subject closes a door."
        self.pipeline.write_script()
        self.assertEqual(self.generate.call_count, 3)

    def test_manual_edits_survive_resume_until_explicit_regeneration(self):
        self.pipeline.write_script()
        saved = read_json(self.pipeline.script_path)
        saved["segments"][0]["text"] = "Edited script."
        atomic_write_json(self.pipeline.script_path, saved)
        self.pipeline.settings.brief = "New background information."
        self.pipeline.write_script()
        self.assertEqual(self.generate.call_count, 1)
        self.assertEqual(self.pipeline._segments[0].text, "Edited script.")
        self.pipeline.write_script(reuse=False)
        self.assertEqual(self.generate.call_count, 2)

    def test_language_change_preserves_edited_script_and_prompts_for_regeneration(self):
        self.pipeline.write_script()
        edited = read_json(self.pipeline.script_path)
        edited["segments"][0]["text"] = "Manually edited script."
        atomic_write_json(self.pipeline.script_path, edited)
        self.pipeline.settings.content_language = "en"
        with self.assertRaisesRegex(RuntimeError, "reachreel script.*--content-language en"):
            self.pipeline.write_script()
        self.pipeline._segments = None
        with self.assertRaisesRegex(RuntimeError, "reachreel script.*--content-language en"):
            self.pipeline.load_script()
        self.assertEqual(read_json(self.pipeline.script_path), edited)
        self.assertEqual(self.generate.call_count, 1)

    def test_review_shows_evidence_and_measured_overflow(self):
        self.pipeline._segments = [
            NarrationSegment(1, [1], "Grounded segment.", audio_path="voice.wav", end=6.0,
                             start=1.0, duration=5.0),
            NarrationSegment(2, [2], "Segment without evidence."),
        ]
        preview = self.pipeline.write_script_md().read_text(encoding="utf-8")
        self.assertIn("The subject opens a door.", preview)
        self.assertIn(t("script_md.missing_evidence"), preview)
        self.pipeline.write_review()
        review = (self.pipeline.workdir / "review.md").read_text(encoding="utf-8")
        self.assertIn(t("review.shot_overflow", id=1, seconds=2.0), review)

    def test_script_review_keeps_source_times_after_cuts(self):
        self.pipeline._scenes = [Scene(
            1, 4.0, 8.0, summary="A doorway.", actions=["The subject opens a door."],
            timed_actions=[{
                "text": "The subject opens a door.", "start": 5.0, "end": 6.5,
                "from_frame": 1, "to_frame": 2,
            }],
        )]
        self.pipeline._segments = [
            NarrationSegment(1, [1], "The door opens.", audio_path="voice.wav", start=2.0, end=7.0),
        ]
        save_cuts(self.pipeline.cuts_path, build_remove_cuts([(0, 2)], 10))
        preview = self.pipeline.write_script_md().read_text(encoding="utf-8")
        self.assertIn("| 1 | 1 | 2.0 |", preview)
        self.assertIn("4.000-8.000", preview)
        self.assertIn("5.000-6.500", preview)
        self.pipeline.write_review()
        final = (self.pipeline.workdir / "review.md").read_text(encoding="utf-8")
        self.assertIn("4.000-8.000", final)
        self.assertIn(t("review.shot_overflow", id=1, seconds=1.0), final)

    def test_script_review_labels_a_legacy_action_with_a_visibility_gap(self):
        action = {"text": "The walker crosses the path.", "start": 5.0, "end": 6.5,
                  "from_frame": 1, "to_frame": 2, "subject": "walker"}
        self.pipeline._scenes = [Scene(
            1, 4.0, 8.0, summary="A path.", actions=[action["text"]], timed_actions=[action],
            visibility={"target": "walker", "anchor_frame": 1, "observations": [
                {"frame": 1, "time": 5.0, "state": "visible"},
                {"frame": 2, "time": 6.5, "state": "occluded"},
            ]},
        )]
        save_cuts(self.pipeline.cuts_path, build_remove_cuts([(0, 2)], 10))
        projected, = self.pipeline.effective_scenes()
        self.assertEqual(projected.actions, [])
        self.assertEqual(projected.timed_actions, [action])
        preview = self.pipeline.write_script_md().read_text(encoding="utf-8")
        self.assertIn(t("script_md.action_review_only", time=6.5, state="occluded"), preview)
        self.assertIn(action["text"], preview)

    def test_script_and_delivery_review_show_kept_cut_witnesses_in_source_time(self):
        line = "The knife cuts into the held food."
        action = {
            "text": line, "start": 5.0, "end": 6.5, "from_frame": 1, "to_frame": 2,
            "onset": "blade_contact", "cut_evidence": {"before": 4.9, "after": 5.2},
        }
        self.pipeline._scenes = [Scene(1, 4.0, 8.0, actions=[line], timed_actions=[action])]
        self.pipeline._segments = [NarrationSegment(1, [1], line, start=2.0, end=3.9)]
        save_cuts(self.pipeline.cuts_path, build_remove_cuts([(0, 2)], 10))
        preview = self.pipeline.write_script_md().read_text(encoding="utf-8")
        source_range = t("script_md.cut_witness", scene=1, start=4.9, end=6.5)
        self.assertIn(source_range, preview)
        self.pipeline.write_review()
        review = self.pipeline.workdir / "review.md"
        self.assertIn(source_range, review.read_text(encoding="utf-8"))

        save_cuts(self.pipeline.cuts_path, build_remove_cuts([(0, 5)], 10))
        preview = self.pipeline.write_script_md().read_text(encoding="utf-8")
        self.assertIn(t("script_md.cut_witness_removed"), preview)
        self.pipeline.write_review()
        self.assertIn(t("script_md.cut_witness_removed"), review.read_text(encoding="utf-8"))

    def test_script_excludes_failed_scene_analysis_from_evidence(self):
        self.pipeline._scenes.append(Scene(2, 4.0, 8.0, summary="Unverified model response."))
        atomic_write_json(self.pipeline.manifest_path, {
            "quality_flags": [{"code": "vlm.unparsed", "params": {"scene": 2}}],
        })
        self.pipeline.write_script()
        self.assertEqual([scene.id for scene in self.generate.call_args.args[0]], [1])


class WorkdirSettingsTest(unittest.TestCase):
    def test_explicit_config_and_environment_override_only_inherited_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "source.mp4"
            video.write_bytes(b"test video")
            atomic_write_json(root / "manifest.json", {
                "video": {"path": str(video)},
                "settings_snapshot": {
                    "bgm_volume": 0.20, "ambient_volume": 0.42, "llm_model": "previous",
                    "voice": "zf_xiaoxiao", "tts_engine": "kokoro", "style": "Previous style",
                },
            })
            cfg = root / "config.toml"
            cfg.write_text('bgm_volume = 0.15\nllm_model = "config"\nstyle_preset = "literary"\n'
                           '[tts]\nengine = "QWEN3"\n', encoding="utf-8")
            parser = build_parser()
            args = parser.parse_args(["voiceover", str(root), "--config", str(cfg)])
            with patch.dict(os.environ, {"REACHREEL_LLM_MODEL": "environment"}, clear=True):
                _, settings, _ = _workdir_context(root, args, parser)
            self.assertEqual(settings.bgm_volume, 0.15)
            self.assertEqual(settings.ambient_volume, 0.42)
            self.assertEqual(settings.llm_model, "environment")
            self.assertEqual(settings.tts_engine, "qwen3")
            self.assertEqual(settings.resolved_voice(), "Serena")
            self.assertEqual(settings.style_preset, "literary")
            self.assertEqual(settings.style, "")
