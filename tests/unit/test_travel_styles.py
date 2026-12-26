"""Unit tests for outdoor street/travel style presets and speech_tone register control."""
from __future__ import annotations

import unittest

from reachreel.core.config import (
    STYLE_PRESETS,
    Settings,
    normalize_speech_tone,
    normalize_style_preset,
)
from reachreel.domain.models import Scene
from reachreel.engines.vlm import analyze_scene_travel, analyze_scenes, settings_key
from reachreel.pipeline.production_service import production_overrides


class TravelStyleBundlesTest(unittest.TestCase):
    def test_presets_and_aliases(self) -> None:
        for preset in ("citywalk", "travel_vlog", "street_doc"):
            self.assertIn(preset, STYLE_PRESETS)
        self.assertEqual(normalize_style_preset("city-walk"), "citywalk")
        self.assertEqual(normalize_style_preset("travel-vlog"), "travel_vlog")
        self.assertEqual(normalize_style_preset("street-doc"), "street_doc")
        self.assertEqual(normalize_style_preset("street"), "street_doc")
        self.assertEqual(normalize_speech_tone("spoken"), "casual")
        self.assertEqual(normalize_speech_tone("written"), "formal")
        self.assertEqual(normalize_speech_tone("unknown"), "")

    def test_bundle_defaults_apply_and_explicit_overrides_win(self) -> None:
        citywalk = Settings.load(overrides={"style_preset": "citywalk"})
        self.assertEqual(citywalk.resolved_speech_tone(), "casual")
        self.assertAlmostEqual(citywalk.narration_density, 0.50)
        self.assertEqual(citywalk.voice_polish, "crisp")
        self.assertEqual(citywalk.ambient_clean, "auto")

        vlog = Settings.load(overrides={"style_preset": "travel_vlog"})
        self.assertEqual(vlog.resolved_speech_tone(), "casual")
        self.assertAlmostEqual(vlog.narration_density, 0.68)
        self.assertEqual(vlog.voice_polish, "crisp")
        self.assertEqual(vlog.ambient_clean, "on")

        street_doc = Settings.load(overrides={"style_preset": "street_doc"})
        self.assertEqual(street_doc.resolved_speech_tone(), "balanced")
        self.assertAlmostEqual(street_doc.narration_density, 0.55)
        self.assertEqual(street_doc.voice_polish, "crisp_magnetic")
        self.assertEqual(street_doc.ambient_clean, "auto")

        overridden = Settings.load(
            overrides={
                "style_preset": "citywalk",
                "speech_tone": "formal",
                "voice_polish": "ultra_clear",
                "ambient_clean": "on",
            }
        )
        self.assertEqual(overridden.resolved_speech_tone(), "formal")
        self.assertEqual(overridden.voice_polish, "ultra_clear")
        self.assertEqual(overridden.ambient_clean, "on")

    def test_style_guidance_includes_speech_tone_in_both_languages(self) -> None:
        for lang in ("zh", "en"):
            with self.subTest(lang=lang):
                s_casual = Settings.load(
                    overrides={"content_language": lang, "style_preset": "citywalk"}
                )
                g_casual = s_casual.resolved_style_guidance()
                self.assertTrue(g_casual)
                self.assertIn("casual", g_casual)

                s_formal = Settings.load(
                    overrides={
                        "content_language": lang,
                        "style_preset": "street_doc",
                        "speech_tone": "formal",
                    }
                )
                g_formal = s_formal.resolved_style_guidance()
                self.assertIn("formal", g_formal)

    def test_production_overrides_maps_speech_tone(self) -> None:
        mapped = production_overrides(
            {"narration_preset": "travel_vlog", "speech_tone": "casual"}
        )
        self.assertEqual(mapped["style_preset"], "travel_vlog")
        self.assertEqual(mapped["speech_tone"], "casual")

    def test_bundle_defaults_apply_on_continuation_preset_switch(self) -> None:
        from reachreel.core.config import settings_to_dict

        oral_snapshot = settings_to_dict(Settings.load(overrides={"style_preset": "oral"}))
        switched = Settings.load(
            overrides={"style_preset": "citywalk"},
            inherited=oral_snapshot,
        )
        self.assertEqual(switched.resolved_speech_tone(), "casual")
        self.assertAlmostEqual(switched.narration_density, 0.50)
        self.assertEqual(switched.voice_polish, "crisp")
        self.assertEqual(switched.ambient_clean, "auto")

        # Explicit override on continuation still wins over the new bundle.
        switched_override = Settings.load(
            overrides={"style_preset": "citywalk", "ambient_clean": "off"},
            inherited=oral_snapshot,
        )
        self.assertEqual(switched_override.ambient_clean, "off")
        self.assertEqual(switched_override.voice_polish, "crisp")

        # Resuming the same preset preserves previously saved tweaks.
        saved_citywalk = settings_to_dict(
            Settings.load(
                overrides={"style_preset": "citywalk", "voice_polish": "raw", "narration_density": 0.44}
            )
        )
        resumed = Settings.load(overrides={}, inherited=saved_citywalk)
        self.assertEqual(resumed.voice_polish, "raw")
        self.assertAlmostEqual(resumed.narration_density, 0.44)

        # Switching from travel bundle back to documentary resets speech_tone cleanly.
        switched_doc = Settings.load(
            overrides={"style_preset": "documentary"},
            inherited=saved_citywalk,
        )
        self.assertEqual(switched_doc.resolved_speech_tone(), "formal")

    def test_settings_changed_stages_for_travel_switch_and_speech_tone(self) -> None:
        import tempfile
        from pathlib import Path

        from reachreel.core.config import settings_to_dict
        from reachreel.pipeline.orchestrator import Pipeline, settings_changed_stages

        oral = Settings.load(overrides={"style_preset": "oral"})
        manifest = {"settings_snapshot": settings_to_dict(oral)}

        # Switching action -> travel triggers both vlm and script.
        citywalk = Settings.load(overrides={"style_preset": "citywalk"}, inherited=manifest["settings_snapshot"])
        changed = settings_changed_stages(citywalk, manifest, {"style_preset"})
        self.assertEqual(changed, {"vlm", "script"})

        # Switching within action presets only triggers script.
        commentary = Settings.load(overrides={"style_preset": "commentary"}, inherited=manifest["settings_snapshot"])
        self.assertEqual(settings_changed_stages(commentary, manifest, {"style_preset"}), {"script"})

        # Changing speech_tone only triggers script, never vlm.
        toned = Settings.load(overrides={"speech_tone": "formal"}, inherited=manifest["settings_snapshot"])
        self.assertEqual(settings_changed_stages(toned, manifest, {"speech_tone"}), {"script"})

        # Switching within travel presets does not trigger vlm.
        cw_manifest = {"settings_snapshot": settings_to_dict(citywalk)}
        vlog = Settings.load(overrides={"style_preset": "travel_vlog"}, inherited=cw_manifest["settings_snapshot"])
        self.assertEqual(settings_changed_stages(vlog, cw_manifest, {"style_preset"}), {"script"})

        # _analysis_settings_changed detects action <-> travel mode change.
        with tempfile.TemporaryDirectory() as tmp:
            import json

            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake")
            oral_pipe = Pipeline(video, oral, workdir=Path(tmp) / "job")
            oral_key = oral_pipe._analysis_settings_key()
            oral_pipe.manifest_path.write_text(
                json.dumps({"analysis_settings_key": oral_key, "settings_snapshot": settings_to_dict(oral)}),
                encoding="utf-8",
            )
            self.assertFalse(oral_pipe._analysis_settings_changed())
            cw_pipe = Pipeline(video, citywalk, workdir=Path(tmp) / "job")
            self.assertTrue(cw_pipe._analysis_settings_changed())


class _FakeVLMClient:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    def chat(self, messages: list[dict], **kwargs) -> str:
        assert isinstance(messages, list) and messages[0]["role"] == "user"
        self.calls += 1
        return self.reply


class TravelVlmBranchTest(unittest.TestCase):
    def test_settings_key_separates_travel_and_action(self) -> None:
        common = {
            "content_language": "zh",
            "model": "qwen3-vl:8b-instruct",
            "max_width": 768,
            "frame_dedup": 4.0,
            "context": "",
        }
        action_key = settings_key(**common, analysis_mode="action")
        travel_key = settings_key(**common, analysis_mode="travel")
        self.assertNotEqual(action_key, travel_key)

    def test_analyze_scene_travel_single_call_no_tracking(self) -> None:
        scene = Scene(id=1, start=0.0, end=5.0, frames=["/tmp/f1.jpg", "/tmp/f2.jpg"])
        client = _FakeVLMClient(
            '{"summary":"雾里的金门大桥","place":"金门大桥","subjects":["大桥","雾气"],'
            '"details":["灰白雾气包裹桥塔","车流缓慢前行"],"mood":"朦胧安静",'
            '"narration_hint":"适合留白听环境声"}'
        )
        from unittest.mock import patch

        fake_encoded = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]
        with patch("reachreel.engines.vlm._encode_frames_content", return_value=fake_encoded):
            result = analyze_scene_travel(client, scene, content_language="zh")  # type: ignore[arg-type]
        self.assertEqual(client.calls, 1)
        self.assertEqual(result["summary"], "雾里的金门大桥")
        self.assertEqual(result["place"], "金门大桥")
        self.assertEqual(result["actions"], [])
        self.assertEqual(result["timed_actions"], [])
        self.assertEqual(result["entities"], [])
        self.assertIn("留白", result["narration_hint"])

    def test_analyze_scenes_travel_skips_boundary_review(self) -> None:
        from unittest.mock import patch

        scenes = [
            Scene(id=1, start=0.0, end=4.0, frames=["/tmp/a.jpg"]),
            Scene(id=2, start=4.0, end=8.0, frames=["/tmp/b.jpg"]),
        ]
        fake_client = _FakeVLMClient(
            '{"summary":"街角阳光","place":"老街","subjects":["电车"],'
            '"details":["逆光"],"mood":"轻松","narration_hint":"看光线"}'
        )
        fake_encoded = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]
        with (
            patch("reachreel.engines.vlm.OllamaClient", return_value=fake_client),
            patch("reachreel.engines.vlm._encode_frames_content", return_value=fake_encoded),
            patch("reachreel.engines.vlm._review_placement_boundary") as mock_review,
        ):
            flags = analyze_scenes(
                scenes,
                base_url="http://localhost:11434",
                model="qwen3-vl:8b-instruct",
                workers=1,
                content_language="zh",
                analysis_mode="travel",
                sample_frames=lambda *args, **kwargs: [],
                crop_frame=lambda *args, **kwargs: None,
                decode_rgb=lambda *args, **kwargs: None,
            )
        self.assertEqual(flags, [])
        self.assertEqual(fake_client.calls, 2)
        mock_review.assert_not_called()
        self.assertEqual(scenes[0].summary, "街角阳光")
        self.assertEqual(scenes[1].mood, "轻松")


if __name__ == "__main__":
    unittest.main()
