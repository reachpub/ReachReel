"""Unit tests for Studio voice center default/preview endpoints and style/voice job headers."""
from __future__ import annotations

import base64
import json
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from tests.unit.test_studio_creation import StudioImportTest


def _fake_wav(path: Path) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(24000)
        clip.writeframes(b"\x00\x00" * 2400)
    return 0.1


class StudioVoiceAndStyleTest(StudioImportTest):
    def test_voices_payload_and_default_voice_persistence(self) -> None:
        config = self.work_root / "config.toml"
        config.write_text("", encoding="utf-8")
        self.state.config_path = config

        code, _, raw = self._req("GET", "/api/voices", token=self.token)
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertIn("default", data)
        self.assertIn("engine", data["default"])

        # Integer JSON values for speed (e.g. 1) must be accepted by strict Pydantic float field.
        code, _, raw = self._req(
            "POST",
            "/api/voices/default",
            body={
                "kind": "builtin",
                "engine": "qwen3",
                "voice": "Serena",
                "speed": 1,
                "instruct": "warm and conversational",
            },
            token=self.token,
        )
        self.assertEqual(code, 200, raw)
        updated = json.loads(raw)
        self.assertEqual(updated["default"]["engine"], "qwen3")
        self.assertEqual(updated["default"]["voice"], "Serena")
        self.assertEqual(updated["default"]["voice_profile"], "")
        self.assertEqual(updated["default"]["tts_instruct"], "warm and conversational")

        # Reject invalid default payloads.
        code, _, _ = self._req(
            "POST",
            "/api/voices/default",
            body={"kind": "builtin", "engine": "kokoro", "voice": ""},
            token=self.token,
        )
        self.assertEqual(code, 400)

        # Reject nonexistent voice profile.
        code, _, _ = self._req(
            "POST",
            "/api/voices/default",
            body={"kind": "profile", "voice_profile": "does-not-exist"},
            token=self.token,
        )
        self.assertIn(code, (400, 404))

    def test_voice_preview_builtin_and_clone_draft(self) -> None:
        def fake_preview(voice, settings, *, text=None, out_wav, explicit_engine=False):
            return _fake_wav(out_wav)

        with patch("reachreel.engines.tts.preview_voice", side_effect=fake_preview) as mock_preview:
            code, headers, raw = self._req(
                "POST",
                "/api/voices/preview",
                body={
                    "kind": "builtin",
                    "engine": "kokoro",
                    "voice": "zf_xiaoxiao",
                    "speed": 1,
                    "content_language": "zh",
                },
                token=self.token,
            )
            self.assertEqual(code, 200)
            self.assertEqual(headers.get("Content-Type"), "audio/wav")
            self.assertTrue(raw.startswith(b"RIFF"))
            self.assertEqual(mock_preview.call_count, 1)

            # Second identical preview should be served from cache.
            code, _, _ = self._req(
                "POST",
                "/api/voices/preview",
                body={
                    "kind": "builtin",
                    "engine": "kokoro",
                    "voice": "zf_xiaoxiao",
                    "speed": 1,
                    "content_language": "zh",
                },
                token=self.token,
            )
            self.assertEqual(code, 200)
            self.assertEqual(mock_preview.call_count, 1)

        # Clone draft with too-short PCM must fail with 400.
        short_pcm = base64.b64encode(b"\x00\x00" * 1000).decode("ascii")
        code, _, _ = self._req(
            "POST",
            "/api/voices/preview",
            body={
                "kind": "clone_draft",
                "engine": "qwen3",
                "content_language": "zh",
                "pcm": short_pcm,
                "reference_text": "hello world",
            },
            token=self.token,
        )
        self.assertEqual(code, 400)

        # Valid 5-second PCM clone draft returns audio/wav.
        valid_pcm = base64.b64encode(b"\x00\x00" * (24000 * 5)).decode("ascii")

        class _FakeEngine:
            def synthesize(self, text, out_wav, **kwargs):
                return _fake_wav(out_wav)

        with patch("reachreel.engines.tts.make_engine", return_value=_FakeEngine()):
            code, headers, raw = self._req(
                "POST",
                "/api/voices/preview",
                body={
                    "kind": "clone_draft",
                    "engine": "qwen3",
                    "content_language": "zh",
                    "pcm": valid_pcm,
                    "reference_text": "sample reference transcript",
                    "speed": 1,
                    "pitch": 0,
                },
                token=self.token,
            )
            self.assertEqual(code, 200)
            self.assertEqual(headers.get("Content-Type"), "audio/wav")
            self.assertTrue(raw.startswith(b"RIFF"))

    def test_upload_accepts_builtin_voice_and_style_headers(self) -> None:
        self.assertEqual(
            self.upload(headers={"X-ReachReel-Builtin-Voice": "invalid:../bad"})[0], 400,
        )
        self.assertEqual(
            self.upload(headers={"X-ReachReel-Style": "not_a_real_style"})[0], 400,
        )
        code, result = self.upload(
            "filename=Coast.mp4",
            headers={
                "X-ReachReel-Builtin-Voice": "qwen3:Serena",
                "X-ReachReel-Style": "documentary",
            },
        )
        self.assertEqual(code, 202, result)
        directory = self.state.work_root / result["job_id"]
        settings = json.loads((directory / "manifest.json").read_bytes())["settings_snapshot"]
        self.assertEqual(settings["tts_engine"], "qwen3")
        self.assertEqual(settings["voice"], "Serena")
        self.assertEqual(settings["voice_profile"], "")
        self.assertEqual(settings["style_preset"], "documentary")


if __name__ == "__main__":
    unittest.main()
