from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from reachreel.capabilities import create_runtime
from reachreel.cli.root import build_cli
from reachreel.core.util import atomic_write_json
from reachreel.domain.models import Cue
from reachreel.i18n import current_language, set_language
from reachreel.media.subtitles import read_srt, write_srt
from reachreel.pipeline.subtitle_translation_service import export_translated_subtitles

_CLIENT = "reachreel.pipeline.subtitle_translation_service.OllamaClient"


class SubtitleTranslationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(set_language, current_language())
        set_language("en")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workdir = Path(temporary.name).resolve()
        self.manifest = self.workdir / "manifest.json"
        self.source = self.workdir / "subtitles.srt"
        self.cues = [Cue(start=i + 0.123, end=i + 0.789, text=f"Caption {i}") for i in range(25)]
        write_srt(self.cues, self.source)
        atomic_write_json(self.manifest, {"video": {"path": str(self.workdir / "source.mp4")}})

    def test_capability_and_cli_export_each_language_with_original_timing(self) -> None:
        runtime = create_runtime()
        self.addCleanup(runtime.close)
        cli, _ = build_cli(runtime)
        source_before = self.source.read_bytes()

        english = "The skier moves smoothly down the snowy slope."
        japanese = "\u30b9\u30ad\u30fc\u30e4\u30fc\u304c\u96ea\u306e\u659c\u9762\u3092\u6ed1\u308a\u964d\u308a\u307e\u3059\u3002"

        def answer(messages: list[dict], **kwargs: object) -> str:
            instruction, payload = messages[-1]["content"].split("\n", 1)
            cues = json.loads(payload)
            target = "Japanese (Japan) (ja-JP)" if "ja-JP" in instruction else "English (en)"
            for content in (messages[0]["content"], instruction):
                self.assertIn(target, content)
            translation = japanese if target.startswith("Japanese") else english
            return json.dumps({key: translation for key in reversed(cues)})

        with patch(_CLIENT) as client:
            client.return_value.chat.side_effect = answer
            via_runtime = runtime.call("reel.stage.translate_subtitles", {
                "workdir": str(self.workdir), "target_language": "en",
            })
            self.assertEqual(via_runtime["output"], str(self.workdir / "subtitles.en.srt"))
            via_cli = CliRunner().invoke(cli, [
                "translate-subtitles", str(self.workdir), "--target-language", "ja-jp",
            ])
            self.assertEqual(via_cli.exit_code, 0, via_cli.output)
            self.assertIn("subtitles.ja-JP.srt", via_cli.output)
            self.assertEqual(client.return_value.chat.call_count, 4)

        self.assertEqual(self.source.read_bytes(), source_before)
        exports = json.loads(self.manifest.read_bytes())["subtitle_translations"]
        self.assertEqual(set(exports), {"en", "ja-JP"})
        for language, record in exports.items():
            cues = read_srt(self.workdir / record["file"])
            self.assertEqual(
                [(round(cue.start, 3), round(cue.end, 3)) for cue in cues],
                [(round(cue.start, 3), round(cue.end, 3)) for cue in self.cues],
            )
            self.assertEqual([cue.text for cue in cues], [english if language == "en" else japanese] * 25)

    def test_failed_second_batch_preserves_existing_export_and_manifest(self) -> None:
        output = self.workdir / "subtitles.en.srt"
        output.write_bytes(b"previous export")
        manifest_before = self.manifest.read_bytes()
        with patch(_CLIENT) as client:
            client.return_value.chat.side_effect = [
                json.dumps({str(i): "Translated text" for i in range(1, 25)}), "{}",
            ]
            with self.assertRaisesRegex(RuntimeError, "valid translation"):
                export_translated_subtitles(self.workdir, "en")
        self.assertEqual(output.read_bytes(), b"previous export")
        self.assertEqual(self.manifest.read_bytes(), manifest_before)

    def test_cli_rejects_english_response_for_japanese_and_preserves_existing_export(self) -> None:
        runtime = create_runtime()
        self.addCleanup(runtime.close)
        cli, _ = build_cli(runtime)
        output = self.workdir / "subtitles.ja.srt"
        output.write_bytes(b"previous export")
        manifest_before = self.manifest.read_bytes()

        def answer(messages: list[dict], **kwargs: object) -> str:
            instruction, payload = messages[-1]["content"].split("\n", 1)
            self.assertIn("Japanese (ja)", instruction)
            return json.dumps({key: "The skier moves smoothly down the snowy slope." for key in json.loads(payload)})

        with patch(_CLIENT) as client:
            client.return_value.chat.side_effect = answer
            result = CliRunner().invoke(cli, [
                "translate-subtitles", str(self.workdir), "--target-language", "ja",
            ])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Expected Japanese (ja)", result.output)
        self.assertEqual(output.read_bytes(), b"previous export")
        self.assertEqual(self.manifest.read_bytes(), manifest_before)

    def test_rejects_an_isolated_wrong_language_cue(self) -> None:
        cues = self.cues[:3]
        write_srt(cues, self.source)
        english = "The skier moves smoothly down the snowy slope."
        french = "Bonjour et bienvenue, nous allons descendre la piste de ski ensemble."
        with patch(_CLIENT) as client:
            client.return_value.chat.return_value = json.dumps({"1": english, "2": french, "3": english})
            with self.assertRaisesRegex(RuntimeError, "cue 2 came back in fr"):
                export_translated_subtitles(self.workdir, "en")
        self.assertFalse((self.workdir / "subtitles.en.srt").exists())

    def test_rejects_invalid_target_before_model_call(self) -> None:
        with patch(_CLIENT) as client, self.assertRaisesRegex(ValueError, "language tag"):
            export_translated_subtitles(self.workdir, "../outside")
        client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
