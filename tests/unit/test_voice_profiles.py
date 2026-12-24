"""Unit tests for IndexTTS engine, voice polish DSP, and local voice profiles."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from apcore_kit.core import InMemoryApprovalHandler

from reachreel.capabilities import create_runtime
from reachreel.core.config import (
    DEFAULT_INDEXTTS_MODEL,
    Settings,
    normalize_ambient_clean,
    normalize_voice_polish,
)
from reachreel.engines.tts import IndexTTSEngine, make_engine, tts_cache_key
from reachreel.media.audio import (
    ambient_clean_filter,
    mix_filter_graph,
    reference_master_filter,
    voice_polish_filter,
)
from reachreel.pipeline.context import load_settings
from reachreel.pipeline.production_service import production_overrides
from reachreel.pipeline.voice_profiles import (
    create_profile_from_audio,
    delete_profile,
    list_profiles,
    load_profile,
    resolve_profile_overrides,
    validate_profile_name,
)


def _generate_test_wav(path: Path, duration: float = 2.0) -> None:
    from reachreel.core.util import ffmpeg_bin

    ffmpeg = shutil.which(ffmpeg_bin()) or ffmpeg_bin()
    if not Path(ffmpeg).is_file():
        raise unittest.SkipTest("ffmpeg not available")
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
    )


class VoicePolishAndAmbientCleanTest(unittest.TestCase):
    def test_normalizers(self) -> None:
        self.assertEqual(normalize_voice_polish("podcast"), "crisp")
        self.assertEqual(normalize_voice_polish("magnetic"), "crisp_magnetic")
        self.assertEqual(normalize_voice_polish("outdoor"), "ultra_clear")
        self.assertEqual(normalize_voice_polish("unknown"), "raw")
        self.assertEqual(normalize_ambient_clean("true"), "on")
        self.assertEqual(normalize_ambient_clean("auto"), "auto")
        self.assertEqual(normalize_ambient_clean("unknown"), "off")

    def test_filter_strings_and_mix_graph(self) -> None:
        self.assertEqual(voice_polish_filter("raw"), "")
        self.assertIn("equalizer=f=2800", voice_polish_filter("crisp"))
        self.assertIn("equalizer=f=135", voice_polish_filter("crisp_magnetic"))
        self.assertIn("equalizer=f=2600", voice_polish_filter("ultra_clear"))
        self.assertEqual(ambient_clean_filter("off"), "")
        self.assertEqual(ambient_clean_filter("auto"), "highpass=f=75")
        self.assertEqual(ambient_clean_filter("on"), "highpass=f=100")
        self.assertIn("afftdn", reference_master_filter())

        settings = Settings(voice_polish="crisp", ambient_clean="on", ambient_volume=0.2)
        graph = ";".join(
            mix_filter_graph(duration=10.0, has_ambient=True, has_bgm=False, settings=settings)
        )
        self.assertIn("equalizer=f=2800", graph)
        self.assertIn("highpass=f=100", graph)


class IndexTTSEngineTest(unittest.TestCase):
    def test_make_engine_and_cache_key(self) -> None:
        settings = Settings(tts_engine="indextts", content_language="zh")
        engine = make_engine(settings)
        self.assertIsInstance(engine, IndexTTSEngine)
        self.assertEqual(settings.resolved_indextts_model(), DEFAULT_INDEXTTS_MODEL)
        self.assertEqual(engine.language().tag, "zh-CN")

        key_a = tts_cache_key(settings, "你好世界", speed=1.0, voice="")
        settings_b = Settings(
            tts_engine="indextts",
            content_language="zh",
            indextts_model="mlx-community/IndexTTS",
        )
        key_b = tts_cache_key(settings_b, "你好世界", speed=1.0, voice="")
        self.assertNotEqual(key_a, key_b)

    def test_indextts_splits_sentences_individually(self) -> None:
        from reachreel.engines.tts import _split_sentences_for_indextts

        text = "越往上。街道慢慢松开。高楼从远处冒出来。整座城忽然就亮了。"
        chunks = _split_sentences_for_indextts(text, limit=80, primary_language="zh")
        self.assertEqual(
            chunks,
            ["越往上。", "街道慢慢松开。", "高楼从远处冒出来。", "整座城忽然就亮了。"],
        )

    def test_missing_ref_audio_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(tts_engine="indextts", content_language="zh")
            engine = IndexTTSEngine(settings)
            with self.assertRaisesRegex(RuntimeError, "tts_ref_audio"):
                engine.synthesize("你好", Path(tmp) / "out.wav")


class VoiceProfileServiceTest(unittest.TestCase):
    def test_validate_name_rejects_traversal(self) -> None:
        self.assertEqual(validate_profile_name("My-Host_01"), "my-host_01")
        for bad in ("", "../evil", "a/b", ".hidden", "name with space"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                validate_profile_name(bad)

    def test_create_list_load_resolve_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            src = Path(tmp) / "sample.wav"
            _generate_test_wav(src, duration=2.0)

            created = create_profile_from_audio(
                "tercel-vlog",
                src,
                data_root=root,
                engine="indextts",
                voice_polish="crisp_magnetic",
                speed=1.05,
                pitch=-0.3,
                master=False,
                trim_silence=False,
                notes="Outdoor vlog host",
            )
            self.assertEqual(created["name"], "tercel-vlog")
            self.assertTrue(Path(created["ref_audio_path"]).is_file())

            profiles = list_profiles(root)
            self.assertEqual([p["name"] for p in profiles], ["tercel-vlog"])

            loaded = load_profile("tercel-vlog", root)
            self.assertEqual(loaded["voice_polish"], "crisp_magnetic")

            resolved = resolve_profile_overrides("tercel-vlog", root)
            self.assertEqual(resolved["tts_engine"], "indextts")
            self.assertEqual(resolved["voice_polish"], "crisp_magnetic")
            self.assertEqual(resolved["tts_speed"], 1.05)

            # load_settings automatically merges voice_profile and lets explicit overrides win.
            settings, _ = load_settings(
                overrides={"data_root": str(root), "voice_profile": "tercel-vlog", "voice_polish": "ultra_clear"},
                use_installed=False,
            )
            self.assertEqual(settings.tts_engine, "indextts")
            self.assertEqual(settings.voice_polish, "ultra_clear")
            self.assertEqual(settings.tts_ref_audio, created["ref_audio_path"])

            self.assertTrue(delete_profile("tercel-vlog", root))
            self.assertFalse(delete_profile("tercel-vlog", root))
            self.assertEqual(list_profiles(root), [])

    def test_production_overrides_mapping(self) -> None:
        mapped = production_overrides(
            {
                "voice_profile": "tercel-vlog",
                "voice_engine": "indextts",
                "indextts_model": "mlx-community/IndexTTS-1.5",
                "voice_polish": "crisp",
                "ambient_clean": "on",
            }
        )
        self.assertEqual(mapped["voice_profile"], "tercel-vlog")
        self.assertEqual(mapped["tts_engine"], "indextts")
        self.assertEqual(mapped["indextts_model"], "mlx-community/IndexTTS-1.5")
        self.assertEqual(mapped["voice_polish"], "crisp")
        self.assertEqual(mapped["ambient_clean"], "on")


class VoiceProfileCapabilityTest(unittest.TestCase):
    def test_runtime_list_and_create_and_delete(self) -> None:
        runtime = create_runtime(
            include_internal=True,
            approval_handler=InMemoryApprovalHandler(default_decision="approved"),
        )
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "config.toml"
                cfg.write_text(f'data_root = "{tmp}"\n', encoding="utf-8")
                src = Path(tmp) / "ref.wav"
                _generate_test_wav(src, duration=2.0)

                listed = runtime.call("reel.voice_profile.list", {"config_path": str(cfg)})
                self.assertTrue(listed["ok"])
                self.assertEqual(listed["profiles"], [])

                created = runtime.call(
                    "reel.voice_profile.create",
                    {
                        "name": "cap-test",
                        "audio_path": str(src),
                        "config_path": str(cfg),
                        "master": False,
                        "trim_silence": False,
                    },
                )
                self.assertTrue(created["ok"])
                self.assertEqual(created["profile"]["name"], "cap-test")

                shown = runtime.call(
                    "reel.voice_profile.show",
                    {"name": "cap-test", "config_path": str(cfg)},
                )
                self.assertEqual(shown["profile"]["engine"], "indextts")

                deleted = runtime.call(
                    "reel.voice_profile.delete",
                    {"name": "cap-test", "config_path": str(cfg)},
                )
                self.assertTrue(deleted["deleted"])

                # Verify registered error codes and status/exit mappings.
                from apcore_kit.core import ModuleError

                from reachreel.capabilities.errors import EXIT_CODES, HTTP_STATUS_CODES

                self.assertEqual(EXIT_CODES["REEL_VOICE_PROFILE_NOT_FOUND"], 2)
                self.assertEqual(HTTP_STATUS_CODES["REEL_VOICE_PROFILE_NOT_FOUND"], 404)
                self.assertEqual(EXIT_CODES["REEL_INPUT_NOT_FOUND"], 2)
                self.assertEqual(HTTP_STATUS_CODES["REEL_INPUT_NOT_FOUND"], 404)
                self.assertEqual(EXIT_CODES["REEL_VOICE_PROFILE_EXISTS"], 1)
                self.assertEqual(HTTP_STATUS_CODES["REEL_VOICE_PROFILE_EXISTS"], 409)

                with self.assertRaises(ModuleError) as ctx:
                    runtime.call("reel.voice_profile.show", {"name": "cap-test", "config_path": str(cfg)})
                self.assertEqual(ctx.exception.code, "REEL_VOICE_PROFILE_NOT_FOUND")

                with self.assertRaises(ModuleError) as ctx:
                    runtime.call(
                        "reel.voice_profile.create",
                        {
                            "name": "missing-ref",
                            "audio_path": str(Path(tmp) / "nope.wav"),
                            "config_path": str(cfg),
                        },
                    )
                self.assertEqual(ctx.exception.code, "REEL_INPUT_NOT_FOUND")

                runtime.call(
                    "reel.voice_profile.create",
                    {
                        "name": "dup-test",
                        "audio_path": str(src),
                        "config_path": str(cfg),
                        "master": False,
                        "trim_silence": False,
                    },
                )
                with self.assertRaises(ModuleError) as ctx:
                    runtime.call(
                        "reel.voice_profile.create",
                        {
                            "name": "dup-test",
                            "audio_path": str(src),
                            "config_path": str(cfg),
                            "master": False,
                            "trim_silence": False,
                        },
                    )
                self.assertEqual(ctx.exception.code, "REEL_VOICE_PROFILE_EXISTS")
        finally:
            runtime.close()


if __name__ == "__main__":
    unittest.main()
