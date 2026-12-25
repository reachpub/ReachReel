"""HTTP and runtime tests for read-only proposals and host-bound maintenance."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from reachreel.core.config import Settings
from reachreel.core.util import atomic_write_json, read_json, sha1_file
from reachreel.server.runner import _QueuedRun

from . import test_studio_server as studio


class SystemToolsTest(unittest.TestCase):
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req

    def setUp(self):
        studio.StudioServerTest.setUp(self)
        self.cache = self.work_root / "shared"
        self.config = self.work_root / "active.toml"
        self.config.write_text(f'# Keep this comment\ncache_dir = "{self.cache}"\n', encoding="utf-8")
        self.state.config_path = self.config

    def call(self, action, body=None, *, success=True):
        code, _, raw = self._req("POST", "/api/system/" + action, body=body or {}, token=self.token)
        if success:
            self.assertEqual(code, 200, raw[:300])
        else:
            self.assertGreaterEqual(code, 400, raw[:300])
        return json.loads(raw)

    def test_desktop_setup_checks_exact_models_and_does_not_change_settings(self):
        self.call("setup", success=False)
        self.state.desktop = True
        before = self.config.read_bytes()
        checks = [{"id": "ollama", "ok": True, "required": True}]
        with patch.object(self.state, "call_capability", return_value={"checks": checks}), patch(
            "reachreel.server.system_tools.ollama_models",
            return_value={"models": [{"name": "qwen3-vl:4b-instruct"}, {"name": "qwen3:30b-instruct"}]},
        ):
            setup = self.call("setup")
            self.assertEqual([model["ready"] for model in setup["models"]], [False, True])
            self.assertTrue(setup["can_use_system_voice"])
            self.assertEqual(self.config.read_bytes(), before)
            self.call("setup", {"name": "unexpected"}, success=False)
        checks[0]["ok"] = False
        with patch.object(self.state, "call_capability", return_value={"checks": checks}):
            self.assertFalse(self.call("setup")["online"])
        self.assertEqual(self.config.read_bytes(), before)

    def test_draft_settings_are_atomic_scoped_and_check_saved_version(self):
        code, _, _ = self._req("POST", "/api/system/config", body={})
        self.assertEqual(code, 401)
        data = self.call("config")
        before = self.config.read_bytes()
        base = {"confirm": "save", "revision": data["revision"]}
        for changes in ({"quality": "small", "output_height": "-1"}, {"max_scenes": "0"},
                        {"cache_dir": "/tmp"}, {"workspace": "/tmp"}, {"ollama_url": "http://example.org"},
                        {"llm_model": "../../private"}, {"subtitle_outline": "nan"}, {"unknown": "0"}):
            self.call("save", {**base, "changes": changes}, success=False)
            self.assertEqual(before, self.config.read_bytes())
        fields = {"ui_language": "zh-CN", "output_fps": "25", "quality": "balanced", "qa_freeze_min_seconds": "5"}
        result = self.call("save", {**base, "changes": fields})
        self.assertIn("# Keep this comment", self.config.read_text())
        self.assertEqual(Settings.load(self.config).output_fps, 25)
        self.assertEqual(Settings.load(self.config).ui_language, "zh-CN")
        self.assertEqual(Settings.load(self.config).qa_freeze_min_seconds, 5)
        self.call("save", {**base, "changes": {"quality": None}}, success=False)
        self.call("save", {**base, "revision": result["revision"], "changes": {"quality": None}})
        self.assertNotIn("quality", Settings.config_values(self.config))

    def test_init_does_not_overwrite_and_never_uses_a_browser_path(self):
        self.state.config_path = None
        target = self.work_root / "local" / "config.toml"
        with patch("reachreel.pipeline.studio_system_service.default_config_path", return_value=target):
            self.assertEqual(self.call("config")["revision"], "missing")
            body = {"confirm": "save", "init": True, "revision": "missing"}
            self.call("save", {**body, "config_path": "/tmp/elsewhere"}, success=False)
            result = self.call("save", body)
            self.assertTrue(target.is_file())
            self.call("save", {**body, "revision": result["revision"]}, success=False)

    def test_external_editor_is_fixed_and_busy_queue_blocks_maintenance(self):
        with patch("reachreel.server.system_tools.sys.platform", "darwin"), patch("reachreel.server.system_tools.run") as run:
            self.call("editor", {"confirm": "editor", "path": "other.toml"}, success=False)
            run.assert_not_called()
            self.call("editor", {"confirm": "editor"})
            run.assert_called_once_with(["/usr/bin/open", "-t", self.config], timeout=10)
        change = {"revision": self.call("config")["revision"], "confirm": "save", "changes": {"quality": "small"}}
        with patch.object(self.state.runner, "_pending_ids", ["another-job"]):
            self.call("save", change, success=False)
            self.call("clean", {"revision": self.call("cache")["revision"], "confirm": "clean"}, success=False)
        self.assertNotIn("quality", Settings.config_values(self.config))

    def test_cache_cleanup_rejects_changes_and_preserves_unrelated_files(self):
        media = self.cache / "tts"
        media.mkdir(parents=True)
        clip = media / ("a" * 16 + ".wav")
        other = media / "other.wav"
        other.write_bytes(b"other")
        clip.write_bytes(b"preview")
        alias = media / ("b" * 16 + ".wav")
        alias.symlink_to(other)
        result = self.call("cache")
        self.assertEqual(result["files"], 1)
        self.call("clean", {"revision": result["revision"]}, success=False)
        clip.write_bytes(b"changed cache")
        self.call("clean", {"revision": result["revision"], "confirm": "clean"}, success=False)
        self.assertTrue(clip.is_file())
        self.call("clean", {"revision": self.call("cache")["revision"], "confirm": "clean"})
        self.assertFalse(clip.exists())
        self.assertEqual(other.read_bytes(), b"other")
        self.assertTrue(alias.is_symlink())
        (self.cache / "vlm").symlink_to(self.workdir)
        self.call("cache", success=False)

    def test_public_preflight_cannot_execute_or_inspect_internal_modules(self):
        commands = self.call("inspect")["commands"]
        self.assertIn("translate-subtitles", [item["command"] for item in commands])
        with patch.object(self.state.runtime, "call", side_effect=AssertionError("Unexpected execution")):
            for command in commands:
                self.assertFalse(command["id"].startswith("reel.internal."))
                name = {"command": command["command"]}
                details = self.call("describe", name)
                example = details["examples"][0]
                result = self.call("validate", {**name, "inputs": example})
                self.assertTrue(result["validation"]["valid"], name)
            self.assertFalse(self.call("validate", {"command": "make", "inputs": {}})["validation"]["valid"])
            self.call("describe", {"command": "reel.internal.prepare_video"}, success=False)
            self.call("validate", {"command": "reel.job.make", "inputs": {}}, success=False)
            self.call("plan", {"job": "../demo_job"}, success=False)

    def test_overview_settings_chat_requests_direct_output_and_waits_for_confirmation(self):
        original = self.config.read_bytes()
        with patch("reachreel.engines.vlm.OllamaClient") as model:
            model.return_value.chat.return_value = '{"section":"config","direction":"long_video_overview=true"}'
            answer = self.call("chat", {"section": "config", "message": "Enable long video overview"})
            self.assertTrue(model.call_args.kwargs["direct_answer"])
            self.assertEqual(answer["direction"], "long_video_overview=true")
            self.assertEqual(self.config.read_bytes(), original)

    def test_assistant_only_proposes_and_model_download_requires_explicit_confirmation(self):
        original = self.config.read_bytes()
        with patch("reachreel.engines.vlm.OllamaClient.chat") as chat, patch.object(self.state.runner, "enqueue") as enqueue:
            chat.return_value = '{"section":"config","direction":"quality=small"}'
            answer = self.call("chat", {"section": "config", "message": "Use small by default"})
            self.assertEqual(answer["direction"], "quality=small")
            self.assertEqual(self.config.read_bytes(), original)
            chat.return_value = '{"section":"clean","confirm":"clean"}'
            self.call("chat", {"section": "config", "message": "Clear cache"}, success=False)
            self.call("download", {"name": "qwen3:8b"}, success=False)
            self.call("download", {"name": "../../local", "confirm": "download"}, success=False)
            enqueue.assert_not_called()
            self.call("download", {"name": "qwen3:8b", "confirm": "download"})
            item = _QueuedRun(*enqueue.call_args.args, **enqueue.call_args.kwargs)
            request = self.state.runner._build_stage_request(item, "model_download")
            self.assertEqual(request["capability_id"], "reel.internal.model_download")
            self.assertNotIn("workdir", request["inputs"])
            with patch("reachreel.pipeline.studio_system_service.HTTPConnection") as http:
                response = http.return_value.getresponse.return_value
                response.status = 200
                response.read.return_value = b'{"status":"success"}'
                self.assertTrue(self.state.call_capability(request["capability_id"], request["inputs"])["ok"])
                self.assertEqual(http.return_value.request.call_args.args[:2], ("POST", "/api/pull"))
        self.config.write_text('ollama_url = "https://user:secret@example.org"', encoding="utf-8")
        self.call("models", success=False)
        self.assertNotIn("secret", json.dumps(self.call("config")))

    def test_translation_download_checks_current_captions(self):
        source = self.workdir / "subtitles.srt"
        translation = self.workdir / "subtitles.ja.srt"
        translation.write_text("Translated", encoding="utf-8")
        manifest = self.workdir / "manifest.json"
        data = read_json(manifest)
        data["subtitle_translations"] = {"ja": {"file": translation.name, "source_key": sha1_file(source)}}
        atomic_write_json(manifest, data)
        route = "/api/jobs/demo_job/preview/" + translation.name
        self.assertEqual(self._req("GET", route, token=self.token)[0], 200)
        source.write_text("Changed", encoding="utf-8")
        self.assertGreaterEqual(self._req("GET", route, token=self.token)[0], 400)
