from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from reachreel.domain.models import NarrationSegment, Scene
from reachreel.engines.vlm import OllamaClient
from reachreel.generation.script import _grounded_segments, generate_script


class NarrationCompressionTests(unittest.TestCase):
    def test_compression_uses_original_clauses_and_scene_links(self):
        first, second = "The torch moves.", "The frame is visible."
        scenes = [Scene(2, 0, 5, summary=first), Scene(3, 5, 10, summary=second)]
        draft = [
            {"scene_ids": [2], "text": first + " A very long unrelated line follows.", "speed": 1.1},
            {"scene_ids": [3], "text": second},
        ]
        with (
            patch.object(OllamaClient, "chat", side_effect=[
                json.dumps(draft),
                json.dumps([{"id": 1, "clauses": [1]}, {
                    "id": 2, "clauses": [1], "scene_ids": [2], "text": "The welding stops.",
                }]),
                json.dumps([{"id": 1, "evidence": [first]}]),
            ]) as chat,
            self.assertLogs("reachreel.generation.script", "INFO") as logs,
        ):
            line, = generate_script(
                scenes, duration=10, client=OllamaClient("http://localhost", "fake"),
                style="Plain", oral_polish=False, cps=4, density=0.5, content_language="en",
            )
        self.assertEqual((line.text, line.scene_ids, line.speed), (first, [2], 1.1))
        self.assertIn(first, chat.call_args.args[0][0]["content"])
        self.assertNotIn("The welding stops.", chat.call_args.args[0][0]["content"])
        self.assertIn("stage=draft_fit segment_id=1 scene_ids=2 reason=budget", "\n".join(logs.output))
        self.assertIn("stage=compression segment_id=2 scene_ids=3 reason=invalid_selection", "\n".join(logs.output))
        self.assertNotIn("stage=fallback", "\n".join(logs.output))

    def test_empty_chat_does_not_promote_reasoning_to_draft(self):
        client = OllamaClient("http://localhost", "fake")
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"choices": [{
            "finish_reason": "length",
            "message": {"content": "", "reasoning_content": '[{"scene_ids":[1],"text":"Thinking."}]'},
        }]}).encode()
        with patch("urllib.request.urlopen", return_value=response):
            self.assertEqual(client.chat([]), "")
            self.assertEqual(client.last_finish_reason, "length")

    def test_draft_diagnostics_keep_row_ids_and_hide_response_text(self):
        source = "The torch moves."
        raw = json.dumps([42, {"scene_ids": [99], "text": "Private draft text."},
                          {"scene_ids": [2], "text": source}])
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(client, "chat", side_effect=[raw, '[{"id":1,"evidence":["Bogus quote."]}]', "[]"]),
            self.assertLogs("reachreel.generation.script", "WARNING") as captured,
        ):
            generate_script([Scene(2, 0, 10, summary=source)], duration=10, client=client,
                            style="Plain", oral_polish=False, cps=4, content_language="en")
        logs = "\n".join(captured.output)
        self.assertIn("stage=draft segment_id=1 scene_ids=- reason=invalid_segment", logs)
        self.assertIn("stage=draft segment_id=2 scene_ids=- reason=invalid_scene_ids", logs)
        self.assertIn("stage=draft_review segment_id=3 scene_ids=2 reason=invalid_reference", logs)
        self.assertIn("stage=fallback reason=review_rejected", logs)
        self.assertNotIn("Private draft text.", logs)
        self.assertNotIn("Bogus quote.", logs)

    def test_thinking_block_cannot_supply_draft_when_answer_is_empty(self):
        client = OllamaClient("http://localhost", "fake")
        raw = '<think>[{"scene_ids":[2],"text":"The torch moves."}]</think>'
        with (
            patch.object(client, "chat", side_effect=[raw, "[]"]) as chat,
            self.assertLogs("reachreel.generation.script", "WARNING") as captured,
        ):
            generate_script([Scene(2, 0, 10, summary="The torch moves.")], duration=10,
                            client=client, style="Plain", oral_polish=False, cps=4, content_language="en")
        self.assertIn("stage=draft segment_id=- scene_ids=- reason=empty_body", "\n".join(captured.output))
        self.assertNotIn("scene_facts", chat.call_args.args[0][0]["content"])

    def test_distinct_rejections_for_unsupported_action_and_uncovered_clause(self):
        scene = Scene(2, 0, 10, summary="The torch moves.")
        segments = [
            NarrationSegment(3, [2], "The worker cuts through the metal."),
            NarrationSegment(4, [2], "The torch moves. The worker drinks water."),
        ]
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(client, "chat", return_value='[{"id":2,"evidence":["The torch moves."]}]') as chat,
            self.assertLogs("reachreel.generation.script", "WARNING") as captured,
        ):
            self.assertEqual(_grounded_segments(client, segments, {2: scene}, "", "en"), [])
        logs = "\n".join(captured.output)
        self.assertIn("segment_id=3 scene_ids=2 reason=missing_cut_evidence", logs)
        self.assertIn("segment_id=4 scene_ids=2 reason=uncovered_clause", logs)
        self.assertNotIn("cuts through", chat.call_args.args[0][0]["content"])
