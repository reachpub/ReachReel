from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

from reachreel.domain.models import NarrationSegment, Scene
from reachreel.domain.profile import VideoProfile
from reachreel.engines.vlm import OllamaClient
from reachreel.generation.script import _grounded_segments, generate_script


class NarrationCompressionTests(unittest.TestCase):
    def test_compression_keeps_a_reselected_experiment_fact_within_budget(self):
        board = "黑板上有单摆公式和计算结果"
        stopwatch = "老师右手扶着一个圆形秒表。"
        pose = "手臂前伸持钟"
        experiment = "老师在课堂上用钟表计时摆锤的摆动。"
        scenes = [
            Scene(1, 0., 5.667, summary="老师在黑板前讲解单摆周期公式，指着秒表。",
                  frame_facts=[{"text": "右臂前伸指钟", "start": .28, "end": 1.56}], details=[board]),
            Scene(2, 5.667, 11.333, summary="老师在黑板前讲解单摆周期，手扶着秒表。",
                  frame_facts=[{"text": "手臂前伸按秒表", "start": 6.36, "end": 7.68}],
                  details=["老师戴绿色帽子和黑T恤，站在黑板前。", "黑板上有单摆周期公式和计算结果。", stopwatch]),
            Scene(3, 11.333, 17., summary=experiment,
                  frame_facts=[{"text": pose, "start": 11.6, "end": 14.2}]),
        ]
        client = OllamaClient("http://localhost", "fake")
        replies = [
            '[{"evidence_id":"1:3"},{"evidence_id":"2:5"},{"evidence_id":"3:1"},{"evidence_id":"3:2"}]',
            '[{"id":4,"clauses":[1]}]',
        ]
        profile = VideoProfile(subject="测量单摆的周期", narration_strategy="describe_action")
        with patch.object(client, "chat", side_effect=replies) as chat:
            result = generate_script(scenes, duration=17., client=client, style="", profile=profile)
        self.assertEqual([(line.scene_ids, line.text) for line in result],
                         [([1], board + "。"), ([3], experiment)])
        self.assertLessEqual(sum(len(line.text) for line in result), 41)
        self.assertEqual(chat.call_count, 2)

        # If the competing pose has an independently confirmed action in the same
        # window, keep it instead of displacing that witness to add a summary.
        confirmed = {"text": pose, "start": 11.6, "end": 14.2, "from_frame": 1, "to_frame": 2,
                     "motion_evidence": {"before": 11.6, "after": 14.2}}
        competing_scenes = [*scenes[:2], replace(scenes[2], timed_actions=[confirmed])]
        with patch.object(client, "chat", side_effect=replies):
            protected = generate_script(competing_scenes, duration=17., client=client, style="", profile=profile)
        self.assertEqual([line.text for line in protected], [board + "。", stopwatch, pose + "。"])
        self.assertIn({"claim": pose, "scene_id": 3, "fact": pose, "start": 11.6, "end": 14.2},
                      protected[-1].action_evidence["witnesses"])

    def test_untimed_background_opening_is_preserved_with_the_new_observation(self):
        opening = "工人在车间里焊接金属框架。"
        recurring = "焊工在车间焊接金属框架，火花四溅。"
        scenes = [Scene(1, 0., 6., summary=opening), Scene(2, 6., 12., summary=recurring)]
        client = OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", return_value='[{"evidence_id":"1:1"},{"evidence_id":"2:1"}]') as chat:
            result = generate_script(scenes, duration=12, client=client, style="", cps=10)
        self.assertEqual([(line.scene_ids, line.text) for line in result],
                         [([1], opening), ([2], recurring)])
        self.assertEqual(chat.call_count, 1)

    def test_identical_motion_lines_can_describe_different_cycles_without_timed_witnesses(self):
        fact = "The pendulum passes the midpoint."
        scenes = [Scene(number, start, start + 6., summary=fact)
                  for number, start in enumerate((0., 6., 12., 18.), start=1)]
        scenes[-1].frame_facts = [
            {"text": fact, "start": 19., "end": 23., "middle": 21., "kind": "key_pose"},
        ]
        client = OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", return_value=json.dumps([
            {"evidence_id": f"{scene.id}:1"} for scene in scenes
        ])) as chat:
            result = generate_script(scenes, duration=24., client=client, style="", cps=12,
                                     content_language="en")
        self.assertEqual([line.scene_ids for line in result], [[1], [2], [3], [4]])
        self.assertEqual(chat.call_count, 1)

    def test_similar_lines_with_different_directions_are_preserved(self):
        scenes = [
            Scene(1, 0., 6., summary="The workers carry the frame toward the gate."),
            Scene(2, 6., 12., summary="The workers carry the frame away from the gate."),
        ]
        client = OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", return_value='[{"evidence_id":"1:1"},{"evidence_id":"2:1"}]') as chat:
            result = generate_script(scenes, duration=12., client=client, style="", cps=15, density=.9,
                                     content_language="en")
        self.assertEqual([line.text for line in result], [scene.summary for scene in scenes])
        self.assertEqual(chat.call_count, 1)

    def test_captured_model_misclassification_cannot_drop_a_pendulum_crossing(self):
        crossing = "摆锤经过中线。"
        compound = "摆锤经过中线，继续向右摆动。"
        facts = (crossing, crossing, crossing, compound)
        scenes = [Scene(i, (i - 1) * 3., i * 3., summary=fact) for i, fact in enumerate(facts, start=1)]
        client = OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", side_effect=[
            json.dumps([{"evidence_id": f"{scene.id}:1"} for scene in scenes]),
            '[{"id": 4, "kind": "repeated_context"}]',
        ]) as chat:
            result = generate_script(scenes, duration=12, client=client, style="", cps=15, density=.9)
        self.assertEqual([(line.scene_ids, line.text) for line in result],
                         [([scene.id], scene.summary) for scene in scenes])
        self.assertEqual(chat.call_count, 1)

    def test_drafting_can_select_an_exact_fact_by_id_without_rewriting_it(self):
        fact = "The worker leans forward."
        scene = Scene(2, 0, 12, frame_facts=[
            {"text": fact, "start": 3., "end": 7., "middle": 5., "kind": "key_pose"},
        ])
        client = OllamaClient("http://localhost", "fake")
        response = json.dumps([
            {"evidence_id": "2:1", "text": "The worker cuts through the metal."},
            {"evidence_id": "9:1"},
            {"evidence_id": "2:1"},
        ])
        with (
            patch.object(client, "chat", return_value=response) as chat,
            self.assertLogs("reachreel.generation.script", "INFO") as logged,
        ):
            lines = generate_script([scene], duration=12, client=client, style="", cps=10, content_language="en")
        self.assertEqual([(line.scene_ids, line.text) for line in lines], [([2], fact)])
        self.assertEqual(chat.call_count, 1)
        self.assertIn('"evidence_id": "2:1"', chat.call_args.args[0][0]["content"])
        witness, = lines[0].action_evidence["witnesses"]
        self.assertEqual((witness["scene_id"], witness["start"], witness["end"]), (2, 3., 7.))
        logs = "\n".join(logged.output)
        self.assertIn("reason=invalid_evidence_selection", logs)
        self.assertIn("reason=invalid_evidence_id", logs)
        self.assertIn("result=direct_evidence", logs)
        self.assertNotIn("stage=fallback", logs)

    def test_compression_can_omit_an_evidence_selection_but_cannot_trim_its_fact(self):
        first = "The frame is visible. A torch is nearby."
        second = "The worker leans forward."
        scenes = [Scene(1, 0., 10., summary=first), Scene(2, 10., 20., summary=second)]
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(client, "chat", side_effect=[
                '[{"evidence_id":"1:1"},{"evidence_id":"2:1"}]',
                '[{"id":1,"clauses":[2]},{"id":2,"clauses":[1]}]',
            ]) as chat,
            self.assertLogs("reachreel.generation.script", "WARNING") as logged,
        ):
            lines = generate_script(scenes, duration=20, client=client, style="", cps=10, density=.25,
                                    content_language="en")
        self.assertEqual([(line.scene_ids, line.text) for line in lines], [([2], second)])
        self.assertEqual(chat.call_count, 2)
        self.assertIn("stage=compression segment_id=1 scene_ids=1 reason=invalid_selection",
                      "\n".join(logged.output))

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


    def test_captured_welding_script_recovers_the_unquoted_exact_fact(self):
        fixture = Path(__file__).parents[1] / "fixtures" / "welding_missing_citation.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        scenes = [Scene(**scene) for scene in data["scenes"]]
        profile = VideoProfile(narration_strategy="describe_action")
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(client, "chat", side_effect=data["replies"]) as chat,
            self.assertLogs("reachreel.generation.script", "INFO") as logged,
        ):
            lines = generate_script(scenes, duration=scenes[-1].end, client=client, profile=profile, style="")
        fact = scenes[2].frame_facts[0]
        self.assertEqual([line.text for line in lines], [fact["text"] + "。"])
        line, = lines
        self.assertEqual(line.text, fact["text"] + "。")
        self.assertEqual(line.scene_ids, [2, 3])
        self.assertEqual(line.action_evidence["witnesses"], [{
            "claim": fact["text"], "scene_id": 3, "fact": fact["text"],
            "start": 8.9, "end": 11.1, "kind": "frame_fact",
        }])
        self.assertEqual(chat.call_count, 5)
        logs = "\n".join(logged.output)
        self.assertIn("stage=compression_review segment_id=2 scene_ids=2,3 result=local_exact_citations", logs)
        self.assertNotIn("stage=fallback", logs)

    def test_local_evidence_respects_full_text_scene_window_and_review(self):
        fact = {"text": "The worker leans forward.", "start": 3., "end": 7.,
                "middle": 5., "kind": "key_pose"}
        exact = Scene(2, 0, 10, summary="A torch is visible.", frame_facts=[fact])
        withheld = {
            "text": fact["text"], "start": 3., "end": 4., "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": 2.5, "active": 3., "after": 4., "context_end": 5.,
                               "observations": ["Before", "Active", "After"], "identity": "Same worker",
                               "wording_status": "withheld"},
        }
        cases = [
            ("substring", exact, "The worker leans.", [2], ["A torch is visible."]),
            ("longer_fact", replace(exact, frame_facts=[dict(fact, text=fact["text"] + " A torch is visible.")]),
             fact["text"], [2], ["A torch is visible."]),
            ("different_scene", exact, fact["text"], [1], []),
            ("zero_window", replace(exact, frame_facts=[dict(fact, end=3.)]), fact["text"], [2], []),
            ("outside_scene", replace(exact, frame_facts=[dict(fact, end=12.)]), fact["text"], [2], []),
            ("trimmed_window", replace(exact, kept_source_spans=[(0., 6.)]), fact["text"], [2], []),
            ("withheld", replace(exact, frame_facts=[], timed_actions=[withheld]), fact["text"], [2], []),
            ("unsupported_mixed", exact, fact["text"] + " The worker drinks water.", [2], []),
            ("invented_quote", exact, "The worker drinks water.", [2], ["A fabricated quote."]),
        ]
        client = OllamaClient("http://localhost", "fake")
        for label, scene, content, ids, quotes in cases:
            with self.subTest(label=label), patch.object(client, "chat", return_value=json.dumps([
                {"id": 1, "evidence": quotes},
            ])) as chat:
                result = _grounded_segments(client, [NarrationSegment(1, ids, content)],
                                            {1: Scene(1, 0, 10), 2: scene}, "", "en")
                self.assertEqual(result, [])
                self.assertEqual(chat.call_count, 1)

    def test_invalid_quotes_are_isolated_from_complete_support(self):
        fact = "The worker leans forward."
        scene = Scene(2, 0, 10, summary="A torch is visible.", frame_facts=[
            {"text": fact, "start": 3., "end": 7., "middle": 5., "kind": "key_pose"},
        ])
        other = Scene(1, 0, 10, summary="A helmet is visible.")
        cases = [
            ("valid_quote", "A torch is visible.", ["fabricated", "A torch is visible."], True),
            ("local_fact", fact, ["fabricated", "A helmet is visible."], True),
            ("unsupported_mixed", fact + " The worker drinks water.", [fact, "The worker drinks water."], False),
            ("all_invalid", "The worker drinks water.", ["The worker drinks water."], False),
        ]
        client = OllamaClient("http://localhost", "fake")
        for case, claim, quotes, expected in cases:
            with (
                self.subTest(case=case),
                patch.object(client, "chat", return_value=json.dumps([{"id": 1, "evidence": quotes}])),
                self.assertLogs("reachreel.generation.script", "WARNING") as captured,
            ):
                result = _grounded_segments(client, [NarrationSegment(8, [2], claim)],
                                            {1: other, 2: scene}, "", "en")
                self.assertEqual(bool(result), expected)
                logs = "\n".join(captured.output)
                self.assertIn("reason=invalid_reference quote_index=", logs)
                self.assertNotIn("fabricated", logs)
                if case == "local_fact":
                    self.assertEqual(result[0].action_evidence["witnesses"], [{
                        "claim": fact.rstrip(".").casefold(), "scene_id": 2,
                        "fact": fact, "start": 3., "end": 7., "kind": "frame_fact",
                    }])

    def test_captured_welding_self_quotes_leave_uncovered_lines_rejected(self):
        fixture = Path(__file__).parents[1] / "fixtures" / "welding_invalid_citations.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        scenes = [Scene(**scene) for scene in data["scenes"]]
        profile = VideoProfile(narration_strategy="describe_action")
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(client, "chat", side_effect=data["replies"]) as chat,
            self.assertLogs("reachreel.generation.script", "INFO") as captured,
        ):
            result = generate_script(scenes, duration=scenes[-1].end, client=client, profile=profile, style="")
        self.assertEqual(chat.call_count, 5)
        self.assertEqual([(line.scene_ids, line.text) for line in result],
                         [([scene.id], scene.frame_facts[0]["text"] + "。") for scene in scenes[1:3]])
        logs = "\n".join(captured.output)
        for segment_id, scene_id in ((1, 1), (3, 3), (4, 4)):
            context = f"stage=compression_review segment_id={segment_id} scene_ids={scene_id}"
            self.assertIn(f"Narration ignored citation {context} reason=invalid_reference quote_index=1", logs)
            self.assertIn(f"Narration rejected {context} reason=uncovered_clause", logs)
        self.assertIn("stage=fallback result=timed_facts", logs)

    def test_local_exact_clause_still_requires_verification_for_a_mixed_paraphrase(self):
        fact = "The orange knife blade is set down and comes to rest."
        claim = "The orange blade is put down and stays still."
        exact = "The torch is visible."
        scene = Scene(2, 0, 10, frame_facts=[
            {"text": exact, "start": 1., "end": 6., "middle": 3., "kind": "key_pose"},
        ], timed_actions=[
            {"text": fact, "start": 2., "end": 3., "from_frame": 1, "to_frame": 2,
             "placement_evidence": {"support": "board", "rest_confirmed_at": 3.4}},
        ])
        client = OllamaClient("http://localhost", "fake")
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed), patch.object(client, "chat", side_effect=[
                json.dumps([{"id": 1, "paraphrases": [{"claim": claim, "fact": fact}]}]),
                json.dumps([{"id": 1, "supported": confirmed}]),
            ]) as chat:
                draft = NarrationSegment(1, [2], f"{exact} {claim}")
                result = _grounded_segments(client, [draft], {2: scene}, "", "en")
                self.assertEqual(chat.call_count, 2)
                self.assertEqual(bool(result), confirmed)
                if confirmed:
                    self.assertEqual([(item["fact"], item.get("relation"))
                                      for item in draft.action_evidence["witnesses"]],
                                     [(exact, None), (fact, "paraphrase")])
