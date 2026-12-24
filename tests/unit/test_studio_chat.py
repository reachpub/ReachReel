"""Studio assistant suggestions never authorize edits, paths or model endpoints."""
from __future__ import annotations

import json
import unittest
from html.parser import HTMLParser
from unittest.mock import patch

from apcore_kit.core import ModuleError

from reachreel.core.config import Settings
from reachreel.core.util import atomic_write_json, read_json
from reachreel.engines.vlm import OllamaError
from reachreel.server.app import STATIC_DIR

from . import test_studio_server as studio


class StudioChatTest(unittest.TestCase):
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req

    def setUp(self):
        studio.StudioServerTest.setUp(self)
        self.model = self.enterContext(patch("reachreel.engines.vlm.OllamaClient.chat"))
        self.settings = Settings()
        self.enterContext(patch(
            "reachreel.pipeline.studio_chat_service.load_settings", return_value=(self.settings, None),
        ))
        self.script = self.workdir / "script.json"
        self.path = "/api/jobs/demo_job/"

    def ask(self, message="Make it shorter", **kwargs):
        code, _, raw = self._req("POST", self.path + "chat", body={"message": message, **kwargs}, token=self.token)
        return code, json.loads(raw)

    def test_conversation_previews_only_and_commits_once(self):
        original = self.script.read_bytes()
        self.model.return_value = json.dumps({
            "reply": "Try a shorter ending.", "lines": [{"id": 2, "text": "Goodbye."}], "settings": {},
        })
        code, result = self.ask(history=["user: Shorten the ending"], ui_language="zh-CN")
        self.assertEqual(code, 200, result)
        self.assertEqual(original, self.script.read_bytes())
        self.assertFalse((self.workdir / ".history").exists())
        context = json.loads(self.model.call_args.args[0][1]["content"])
        self.assertEqual(context["history"], ["user: Shorten the ending"])
        self.assertEqual(context["lines"], [{"id": 2, "text": "Hello ending."}])
        self.assertNotIn(str(self.workdir), str(context))
        plan = result["proposal"]
        self.assertEqual(plan["before"], {"2": "Hello ending."})
        self.assertIn("tts", result["stages"])
        body = {"before": plan["before"], "after": plan["after"]}
        path = self.path + "revise-narration"
        code, _, raw = self._req("POST", path, body=body, token=self.token)
        self.assertEqual(code, 200, raw)
        self.assertEqual(json.loads(raw)["job"]["segments"][1]["text"], "Goodbye.")
        code, _, _ = self._req("POST", path, body=body, token=self.token)
        self.assertEqual(code, 400)
        self.assertEqual(len(list((self.workdir / ".history").glob("*.json"))), 1)

    def test_refine_preview_against_draft_and_commit_against_disk(self):
        self.model.return_value = json.dumps({
            "reply": "", "lines": [], "settings": {"subtitle_size": 62, "ambient_volume": 0.1},
        })
        draft = self.ask("Bigger and quieter")[1]["proposal"]
        self.model.return_value = json.dumps({"reply": "", "lines": [], "settings": {"subtitle_size": 66}})
        code, result = self.ask("Four pixels more", draft=draft)
        self.assertEqual(code, 200, result)
        context = json.loads(self.model.call_args.args[0][1]["content"])
        self.assertEqual(context["editable_settings"]["subtitle_size"], 62)
        plan = result["proposal"]
        self.assertEqual(plan["after"], {"subtitle_size": 66, "ambient_volume": 0.1})
        self.assertEqual(plan["before"], draft["before"])
        self.assertEqual(plan["expected"], draft["expected"])
        code, _, _ = self._req("PUT", self.path + "settings", token=self.token,
                               body={**plan["after"], "_expected": plan["expected"]})
        self.assertEqual(code, 200)
        self.model.reset_mock()
        self.assertEqual(self.ask(draft=draft)[0], 400)
        self.assertEqual(self.ask(draft={**draft, "after": {"output_path": "bad"}})[0], 400)
        self.model.assert_not_called()

    def test_refine_narration_revert_and_preserve_review_boundary(self):
        draft = {"kind": "lines", "before": {"2": "Hello ending."}, "after": {"2": "Last scene."}}
        self.model.return_value = json.dumps({"reply": "", "lines": [{"id": 2, "text": "End."}], "settings": {}})
        result = self.state.runtime.call("reel.internal.suggest_edit", {
            "workdir": str(self.workdir), "draft": draft, "message": "Shorter still",
        })
        self.assertEqual(result["proposal"]["before"], draft["before"])
        self.assertEqual(result["proposal"]["after"], {"2": "End."})
        self.assertEqual(json.loads(self.model.call_args.args[0][1]["content"])["lines"][0]["text"], "Last scene.")
        self.model.return_value = json.dumps({"reply": "", "lines": [], "settings": {"subtitle_size": 62}})
        self.assertEqual(self.ask(draft=draft)[0], 400)
        self.model.return_value = json.dumps({
            "reply": "", "lines": [{"id": 2, "text": "Hello ending."}], "settings": {},
        })
        self.assertTrue(self.ask(draft=draft)[1]["reset_draft"])
        self.assertFalse((self.workdir / ".history").exists())
        self.model.return_value = json.dumps({"action": "tasks", "reply": "", "lines": [], "settings": {}})
        self.assertEqual(self.ask("Show failed jobs")[1]["action"], "tasks")

    def test_multiple_lines_require_matching_originals_and_support_undo(self):
        script = read_json(self.script)
        script["segments"][0].pop("audio_override")
        atomic_write_json(self.script, script)
        inputs = {
            "workdir": str(self.workdir), "before": {"1": "Hello opening.", "2": "Stale."},
            "after": {"1": "Morning.", "2": "Evening."},
        }
        with self.assertRaises(ModuleError):
            self.state.runtime.call("reel.internal.revise_narration", inputs)
        self.assertEqual(read_json(self.script), script)
        inputs["before"]["2"] = "Hello ending."
        self.state.runtime.call("reel.internal.revise_narration", inputs)
        self.assertEqual([s["text"] for s in read_json(self.script)["segments"]], ["Morning.", "Evening."])
        self.state.runtime.call("reel.job.undo", {"workdir": str(self.workdir)})
        self.assertEqual(read_json(self.script), script)

    def test_multiple_controls_preview_only_the_actual_changes(self):
        self.model.return_value = json.dumps({
            "reply": "", "lines": [{"id": 2, "text": "Hello ending."}],
            "settings": {"ambient_volume": 0.1, "subtitle_size": 62, "subtitle_margin_v": 36},
        })
        code, result = self.ask("Set original sound to 10% and subtitle size to 62")
        self.assertEqual(code, 200, result)
        self.assertEqual(result["proposal"]["after"], {"ambient_volume": 0.1, "subtitle_size": 62})
        controls = self.model.call_args.kwargs["response_schema"]["properties"]["settings"]
        self.assertEqual(set(controls["properties"]), set(controls["required"]))

    def test_settings_plan_does_not_change_or_overwrite_newer_values(self):
        self.model.return_value = '{"reply":"Larger.","lines":[],"settings":{"subtitle_size":73}}'
        original = (self.workdir / "manifest.json").read_bytes()
        result = self.state.runtime.call("reel.internal.suggest_edit", {
            "workdir": str(self.workdir), "message": "Larger subtitles", "ui_language": "en", "history": [],
        })
        self.assertEqual(original, (self.workdir / "manifest.json").read_bytes())
        plan = result["proposal"]
        self.assertEqual(plan["after"], {"subtitle_size": 73})
        self.state.call_capability("reel.internal.update_settings", {
            "workdir": str(self.workdir), "changes": {"subtitle_size": 56},
        })
        code, _, _ = self._req("PUT", self.path + "settings", token=self.token,
                               body={**plan["after"], "_expected": plan["expected"]})
        self.assertEqual(code, 400)
        self.assertEqual(read_json(self.workdir / "manifest.json")["settings_snapshot"]["subtitle_size"], 56)

    def test_no_actions_for_questions_bad_responses_or_untrusted_inputs(self):
        self.model.return_value = '{"reply":"Which line?","lines":[],"settings":{}}'
        code, answer = self.ask()
        self.assertEqual(code, 200, answer)
        self.assertNotIn("proposal", answer)
        original = self.script.read_bytes()
        for change in [
            {"settings": {"output_path": "/tmp/clip"}},
            {"settings": {"subtitle_size": 999}},
            {"settings": {"bgm_volume": True}},
            {"capability_id": "reel.job.make"},
            {"lines": [{"id": 1, "text": "Replaces recorded audio"}]},
            {"lines": [{"id": 2, "text": "Hello ending."}, {"id": 2, "text": "Duplicate."}]},
            {"lines": [{"id": 404, "text": "Missing"}]},
            {"lines": [{"id": 2, "text": ""}]},
            {"lines": [{"id": 2, "text": "New"}], "settings": {"subtitle_size": 45}},
        ]:
            self.model.return_value = json.dumps({"reply": "Test", "lines": [], "settings": {}, **change})
            self.assertEqual(self.ask()[0], 400, change)
        self.assertEqual(original, self.script.read_bytes())
        self.model.side_effect = OllamaError("unavailable")
        self.assertEqual(self.ask()[0], 503)
        self.model.reset_mock()
        self.assertEqual(self.ask(workdir="/tmp")[0], 400)
        self.settings.ollama_url = "https://example.org"
        self.assertEqual(self.ask()[0], 400)
        self.model.assert_not_called()


class StudioTranslationTest(unittest.TestCase):
    def test_switching_languages_cannot_remove_interactive_elements(self):
        class Labels(HTMLParser):
            def __init__(self):
                super().__init__()
                self.translated = None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if self.translated and "id" in attrs:
                    raise AssertionError(f"Replacing {self.translated} text would remove {attrs['id']}")
                if "data-i18n" in attrs:
                    self.translated = tag

            def handle_endtag(self, tag):
                if tag == self.translated:
                    self.translated = None

        Labels().feed((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
