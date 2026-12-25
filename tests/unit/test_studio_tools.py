"""Project tools, local assistant intents and voice profile approval in Studio."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from apcore_kit.core import ModuleError

from reachreel.core.util import atomic_write_json, read_json
from reachreel.server.runner import _QueuedRun

from . import test_studio_server as studio


class StudioToolsTest(unittest.TestCase):
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req
    url = "/api/jobs/demo_job"
    profiles = "/api/voice-profiles"

    def setUp(self):
        studio.StudioServerTest.setUp(self)
        self.config = self.work_root / "studio.toml"
        self.config.write_text(f'data_root = "{self.work_root}"\n', encoding="utf-8")
        self.state.config_path = self.config
        self.queue = self.enterContext(patch.object(self.state.runner, "enqueue", return_value={"queued": True}))
        self.folder = self.work_root / "voices" / "host"
        self.folder.mkdir(parents=True)
        atomic_write_json(self.folder / "profile.json", {"name": "host", "engine": "qwen3", "ref_audio": "reference.wav"})
        studio._write_wav(self.folder / "reference.wav")

    def request(self, path, body=None, success=True):
        code, _, raw = self._req("POST" if body is not None else "GET", path, body=body, token=self.token)
        if success:
            self.assertIn(code, (200, 202), raw)
        else:
            self.assertGreaterEqual(code, 400, raw)
        return json.loads(raw)

    def test_explicit_tasks_queue_one_worker_without_expanding_stages(self):
        revision = self.request(self.url)["tools"]["revision"]
        for action in ("vlm", "script", "tts", "subtitles", "mix", "render", "qa", "post", "licenses", "cuts"):
            with self.subTest(action=action):
                body = {"action": action, "revision": revision}
                if action == "tts":
                    body.update(profile="host", speed=1.15)
                self.request(self.url + "/tools", body)
                self.assertEqual(self.queue.call_args.args[2], [action])
                item = _QueuedRun(*self.queue.call_args.args, **self.queue.call_args.kwargs)
                request = self.state.runner._build_stage_request(item, action)
                if action == "tts":
                    self.assertEqual(request["inputs"]["voice_profile"], "host")
                    self.assertEqual(request["inputs"]["voice_speed"], 1.15)
                if action == "licenses":
                    self.assertEqual(request["inputs"], {"workdir": str(self.workdir)})

    def test_production_chain_is_scoped_and_revision_bound(self):
        proposal = {"action": "produce", "direction": "tts", "lines": [], "settings": {}, "reply": ""}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(proposal)) as model:
            message = {"message": "Redo narration through final QA"}
            self.request(self.url + "/chat", message, False)
            self.queue.assert_not_called()
            atomic_write_json(self.workdir / "profile.json", {"status": "unavailable"})
            answer = self.request(self.url + "/chat", message)
            self.queue.assert_not_called()
            self.assertEqual(answer["stages"], ["tts", "subtitles", "mix", "render", "qa"])
            model.return_value = json.dumps({**proposal, "direction": "tts, subtitles,mix,render,qa"})
            self.assertEqual(self.request(self.url + "/chat", message), answer)
            for bad in ("tts,render,qa", "render,mix,qa", "tts,delete,qa"):
                model.return_value = json.dumps({**proposal, "direction": bad})
                self.request(self.url + "/chat", message, False)
            self.queue.assert_not_called()
            request = {"stages": "produce", "start": "tts", "revision": answer["proposal"]["revision"]}
            self.request(self.url + "/stages", request)
            self.assertEqual(self.queue.call_args.args[2], answer["stages"])
            self.assertEqual(self.queue.call_args.kwargs["resume_revision"], request["revision"])
            for invalid in ({"start": "script"}, {"start": "vlm"}, {"start": "post"},
                            {"no_qa": True}, {"revision": "obsolete"}, {"start": ["tts"]}):
                self.request(self.url + "/stages", {**request, **invalid}, False)
            self.assertEqual(self.queue.call_count, 1)
            model.return_value = json.dumps({**proposal, "direction": "delete"})
            self.request(self.url + "/chat", {"message": "Bad task"}, False)

    def test_scene_evidence_uses_the_fixed_delivery_capability(self):
        revision = self.request(self.url)["tools"]["revision"]
        body = {"action": "scene_evidence", "revision": revision, "scene": 1}
        self.request(self.url + "/tools", body)
        self.assertEqual(self.queue.call_args.args[2], ["scene_evidence"])
        self.assertEqual(self.queue.call_args.kwargs["tool_inputs"], {"mode": "scene", "scene": 1})
        for invalid in ({"scene": 0}, {"scene": True}, {"scene": None}, {"output_path": "../file"}):
            self.request(self.url + "/tools", {**body, **invalid}, False)
        self.assertEqual(self.queue.call_count, 1)

    def test_youtube_chat_and_render_mode_require_explicit_tool_confirmation(self):
        proposal = {"reply": "", "lines": [], "settings": {}, "action": "youtube", "direction": "en,ja"}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(proposal)) as model:
            answer = self.request(self.url + "/chat", {"message": "Separate YouTube captions"})
            self.assertEqual(answer["action"], "youtube")
            self.assertEqual(answer["direction"], "en,ja")
            options = {"subtitle_mode": "selectable"}
            model.return_value = json.dumps({**proposal, "action": "render", "direction": "", "options": options})
            answer = self.request(self.url + "/chat", {"message": "Render with a selectable track"})
            self.assertEqual(answer["options"], options)
            self.queue.assert_not_called()
            body = {"action": "render", "revision": answer["revision"]}
            self.request(self.url + "/tools", {**body, "subtitle_mode": "invalid"}, False)
            self.request(self.url + "/tools", {**body, **options})
            self.assertEqual(self.queue.call_args.kwargs["tool_inputs"], options)

    def test_unknown_stale_or_unbounded_actions_never_queue(self):
        body = {"action": "render", "revision": self.request(self.url)["tools"]["revision"]}
        for patch_data in ({"action": "catalog_prepare"}, {"action": "voice_design"}, {"output_path": "../file"},
                           {"profile": "../host"}, {"strict": 1}, {"action": "cut_apply"}, {"speed": 50}):
            self.request(self.url + "/tools", {**body, **patch_data}, False)
        atomic_write_json(self.workdir / "script.json", {"segments": []})
        self.request(self.url + "/tools", body, False)
        self.queue.assert_not_called()

    def test_assistant_proposes_without_starting_and_rejects_arbitrary_actions(self):
        proposal = {"reply": "", "lines": [], "settings": {}, "action": "post", "direction": "Weekend trip"}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(proposal)) as model:
            answer = self.request(self.url + "/chat", {"message": "Prepare the post"})
            self.assertEqual(answer["action"], "post")
            self.assertEqual(answer["revision"], self.request(self.url)["tools"]["revision"])
            speech = {**proposal, "action": "tts", "options": {"profile": "host", "speed": 1.2}}
            model.return_value = json.dumps(speech)
            answer = self.request(self.url + "/chat", {"message": "Read with host at 1.2x"})
            self.assertEqual(answer["options"], speech["options"])
            model.return_value = json.dumps({**speech, "options": {"speed": 1.2, "timing": "speech"}})
            answer = self.request(self.url + "/chat", {"message": "Read at 1.2x"})
            self.assertEqual(answer["options"], {"speed": 1.2})
            for options in ({"profile": "../host"}, {"speed": True}, {"speed": 3}, {"strict": True}):
                model.return_value = json.dumps({**speech, "options": options})
                self.request(self.url + "/chat", {"message": "Read"}, False)
            model.return_value = json.dumps({**proposal, "action": "reel.voice_profile.delete"})
            self.request(self.url + "/chat", {"message": "Delete"}, False)
            model.return_value = json.dumps({**proposal, "action": "edit", "settings": {
                "output_height": 720, "output_fps": 25, "ambient_duck_db": -8, "subtitle_max_chars": 22,
            }})
            answer = self.request(self.url + "/chat", {"message": "Adjust output"})
            self.assertEqual(answer["proposal"]["after"]["output_height"], 720)
        self.queue.assert_not_called()

    def test_voice_details_preview_and_bound_deletion(self):
        path = self.profiles + "/host"
        detail = self.request(path)
        self.assertEqual(detail["profile"]["engine"], "qwen3")
        self.assertNotIn(str(self.work_root), json.dumps(detail))
        code, _, wav = self._req("GET", path + "/preview/reference.wav", token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(wav.startswith(b"RIFF"))
        with self.assertRaises(ModuleError):
            self.state.call_capability("reel.voice_profile.delete", {"name": "host"})
        body = {"confirm_name": "host", "revision": detail["revision"]}
        self.request(path + "/delete", {**body, "confirm_name": "other"}, False)
        self.folder.rename(self.folder.with_name("preserved"))
        self.folder.mkdir()
        atomic_write_json(self.folder / "profile.json", {"name": "host"})
        self.request(path + "/delete", body, False)
        self.assertTrue(self.folder.is_dir())
        body["revision"] = self.request(path)["revision"]
        self.assertTrue(self.request(path + "/delete", body)["deleted"])
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.folder.with_name("preserved").is_dir())

    def test_design_is_isolated_and_cannot_overwrite(self):
        path = self.profiles + "/design"
        body = {"name": "travel", "design": "Warm and conversational", "content_language": "en"}
        for extra in ({"overwrite": True}, {"model": "/tmp/other"}, {"name": "../../other"}, {"speed": 20}):
            self.request(path, {**body, **extra}, False)
        self.queue.assert_not_called()
        self.request(path, body)
        item = _QueuedRun(*self.queue.call_args.args, **self.queue.call_args.kwargs)
        request = self.state.runner._build_stage_request(item, "voice_design")
        self.assertEqual(request["capability_id"], "reel.voice_profile.create")
        self.assertNotIn("workdir", request["inputs"])
        self.assertNotIn("overwrite", request["inputs"])

    def test_escaped_publication_outputs_are_not_served(self):
        path = self.workdir / "publish"
        path.symlink_to(self.work_root)
        manifest = read_json(self.workdir / "manifest.json")
        manifest["publishing_package"] = {"metadata": str(self.work_root / "data/metadata.json")}
        atomic_write_json(self.workdir / "manifest.json", manifest)
        detail = self.request(self.url)
        self.assertNotIn("post", detail["tools"])
        self.request(self.url + "/tools", {"action": "post", "revision": detail["tools"]["revision"]}, False)
        self.queue.assert_not_called()
