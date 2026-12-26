"""Verify long-form drafting against local evidence without a model server."""
from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from reachreel.domain.models import NarrationSegment, Scene
from reachreel.domain.profile import VideoProfile
from reachreel.engines.vlm import OllamaError
from reachreel.generation.script import _grounded_segments, generate_script
from reachreel.generation.story import _groups, plan_story


class StoryTest(unittest.TestCase):
    def setUp(self):
        self.scenes = [Scene(i, (i - 1) * 12, i * 12, summary=f"Observation {i}.") for i in range(1, 13)]
        self.profile = VideoProfile(genre="scenery", narration_strategy="observe")
        self.client = Mock()

    def generate(self, brief="Four short passages."):
        return generate_script(self.scenes, duration=144, client=self.client, style="", brief=brief,
                               profile=self.profile, content_language="en", cps=14)

    def test_directed_timeline_is_bounded_and_uses_local_citations(self):
        self.client.chat.side_effect = [
            '{"count":4,"direction":"Show a change","avoid":"names"}',
            '{}',
            json.dumps({str(i): {"pick": f"{(i - 1) * 3 + 1}:1", "spoken": ""} for i in range(1, 5)}),
            '{}',
        ]
        result = self.generate()
        self.assertEqual([s.scene_ids for s in result], [[1], [4], [7], [10]])
        self.assertEqual([s.id for s in result], [1, 2, 3, 4])
        payload = json.loads(self.client.chat.call_args_list[2].args[0][1]["content"])
        self.assertEqual(payload["direction"], "Show a change")
        self.assertEqual(payload["avoid"], "names")
        self.assertNotIn("10:1", payload["windows"]["1"])

    def test_bad_window_retries_and_unsupported_rewrite_keeps_only_its_source(self):
        self.client.chat.side_effect = [
            '{"count":3,"direction":"","avoid":""}',
            '{}',
            json.dumps({str(i): {"pick": "1:1", "spoken": ""} for i in range(1, 4)}),
            json.dumps({"1": {"pick": "1:1", "spoken": "Unverified claim."},
                        "2": {"pick": "skip", "spoken": "Ignored."},
                        "3": {"pick": "12:1", "spoken": "Last observation."}}),
        ]
        with patch("reachreel.generation.script._grounded_segments", side_effect=lambda _, rows, *a, **k: rows[-1:]):
            result = self.generate()
        self.assertEqual([s.text for s in result], ["Observation 1.", "Last observation."])
        self.assertEqual(self.client.chat.call_count, 4)

    def test_silence_is_not_a_recovery_failure(self):
        self.client.chat.return_value = '{"count":0,"direction":"","avoid":""}'
        self.assertEqual(self.generate("Keep it silent."), [])
        self.client.chat.assert_called_once()

    def test_repeated_failures_do_not_fabricate_facts(self):
        self.client.chat.side_effect = OllamaError("offline")
        result = plan_story(self.client, {str(s.id): NarrationSegment(s.id, [s.id], s.summary) for s in self.scenes},
                            {s.id: s for s in self.scenes}, language="en", brief="", focus="", style="",
                            duration=144, budget=260, suggested=4)
        self.assertIsNone(result)
        self.assertEqual(self.client.chat.call_count, 3)

    def test_uneven_scene_windows_do_not_reuse_scenes(self):
        self.scenes[-1].end = 400
        groups = _groups({str(s.id): NarrationSegment(s.id, [s.id], s.summary) for s in self.scenes},
                         {s.id: s for s in self.scenes}, 6)
        self.assertEqual(len(groups), 6)
        keys = [int(key) for group in groups for key in group]
        self.assertEqual(keys, sorted(set(keys)))
        self.assertEqual(keys[-1], 12)
        self.assertTrue(all(1 <= len(group) <= 4 for group in groups))

    def test_multiple_windows_carry_context_without_losing_the_ending(self):
        def select(messages, **kwargs):
            data = json.loads(messages[1]["content"])
            if "facts" in data:
                return '{}'
            if "windows" not in data:
                return '{"count":12,"direction":"","avoid":""}'
            if "previous" not in data:
                return '{}'
            self.assertLessEqual(len(data["windows"]), 6)
            return json.dumps({key: {"pick": next(iter(values)), "spoken": ""}
                               for key, values in data["windows"].items()})
        self.client.chat.side_effect = select
        result = self.generate("Use twelve passages")
        self.assertEqual(len(result), 12)
        self.assertEqual(result[-1].scene_ids, [12])
        payload = json.loads(self.client.chat.call_args_list[3].args[0][1]["content"])
        self.assertEqual(payload["previous"], ["Observation 4.", "Observation 5.", "Observation 6."])

    def test_closing_reservation_and_repeated_retry(self):
        catalog = {str(i): NarrationSegment(i, [i], "The finishing flag.") for i in (1, 2, 3)}
        catalog["extra"] = NarrationSegment(2, [2], "The runner turns.")
        reply = json.dumps({str(i): {"pick": key, "spoken": ""} for i, key in enumerate(["1", "extra", "3"], 1)})
        self.client.chat.side_effect = ['{"count":3,"direction":"","avoid":"","closing":"flag"}', '{}', reply, reply]
        result = plan_story(self.client, catalog, {s.id: s for s in self.scenes}, language="en",
                            brief="End with the flag", focus="", style="", duration=144, budget=260, suggested=3)
        self.assertEqual([line.evidence_id for line in result], ["extra", "3"])
        payload = json.loads(self.client.chat.call_args.args[0][1]["content"])
        self.assertEqual(payload["windows"]["2"], {"extra": "The runner turns."})
        self.assertEqual(payload["repeated"], ["The finishing flag."])

    def test_explicit_subject_filters_distractions_only_where_available(self):
        catalog = {str(i): NarrationSegment(i, [i], f"Object {i}.") for i in (1, 2, 3)}
        catalog["topic"] = NarrationSegment(2, [2], "A pendulum swings.")
        reply = json.dumps({str(i): {"pick": key, "spoken": ""} for i, key in enumerate(["1", "topic", "3"], 1)})
        self.client.chat.side_effect = ['{"count":3,"direction":"","avoid":"","subject":"pendulum"}', '{}', reply]
        result = plan_story(self.client, catalog, {s.id: s for s in self.scenes}, language="en",
                            brief="Explain the pendulum", focus="", style="", duration=144, budget=260, suggested=3)
        self.assertEqual(len(result), 3)
        payload = json.loads(self.client.chat.call_args.args[0][1]["content"])
        self.assertEqual(payload["windows"]["2"], {"topic": "A pendulum swings."})

    def test_whole_story_connects_drafts_and_rejects_cross_window_anchors(self):
        catalog = {str(i): NarrationSegment(i, [i], f"Reading {i}.") for i in range(1, 13)}
        scenes = {s.id: s for s in self.scenes}
        for wrong in (False, True):
            calls = []

            def choose(messages, calls=calls, wrong=wrong, **kwargs):
                data = json.loads(messages[1]["content"])
                calls.append(data)
                if len(calls) == 1:
                    return json.dumps({i: {"anchor": "1" if wrong else i, "purpose": "Observe"}
                                       for i in data["windows"]})
                return json.dumps({i: {"pick": i, "spoken": f"Look at {i}."} for i in data["windows"]})

            self.client.chat.side_effect = choose
            result = plan_story(self.client, catalog, scenes, language="en", brief="", focus="readings",
                                style="", duration=900, budget=1200, suggested=12)
            self.assertEqual(len(result), 12)
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[2]["previous_spoken"], ["Look at 5.", "Look at 6."])
            if wrong:
                self.assertNotIn("outline", calls[1])
            else:
                self.assertEqual(calls[1]["outline"], calls[2]["outline"])
                self.assertEqual(calls[1]["outline"]["12"]["anchor"], "12")

    def review(self, source, spoken):
        scene = Scene(1, 0, 30, summary=source)
        return _grounded_segments(self.client, [NarrationSegment(7, [1], spoken)], {1: scene}, "",
                                  "en", contextual=True, story_sources={7: source})

    def test_spoken_line_needs_two_independent_positive_reviews(self):
        source = "A copper coil sits beside the lamp."
        spoken = "Notice the copper coil beside the lamp."
        self.client.chat.side_effect = ['{"1":true}', '[{"id":1,"supported":true}]']
        self.assertEqual(self.review(source, spoken)[0].text, spoken)
        self.client.chat.side_effect = ['{"1":true}', '[{"id":1,"supported":false}]']
        self.assertEqual(self.review(source, spoken), [])
        self.client.chat.side_effect = ['{"1":"true"}', OllamaError("offline")]
        self.assertEqual(self.review(source, spoken), [])
        self.assertEqual(self.review(source, spoken), [])

    def test_technical_claims_reject_changed_direction_polarity_and_units(self):
        for changed in ("right", "negative", "3 V", "2 A", "-2 V"):
            source = "The positive terminal on the left reads 2 V."
            original = {"right": "left", "negative": "positive"}.get(changed, "2 V")
            self.assertEqual(self.review(source, source.replace(original, changed)), [])
        self.client.chat.assert_not_called()

    def test_decimal_comma_needs_review_and_grouped_numbers_stay_distinct(self):
        self.client.chat.side_effect = ['{"1":true}', '[{"id":1,"supported":true}]']
        self.assertTrue(self.review("Reading: 3,14 V.", "Reading: 3.14 V."))
        self.assertEqual(self.review("Reading: 3,140 V.", "Reading: 3.140 V."), [])

    def test_rejected_wording_cannot_restore_a_speculative_conclusion(self):
        self.scenes[0].summary = "The dial moves, suggesting a short circuit."
        self.client.chat.side_effect = [
            '{"count":1,"direction":"","avoid":""}',
            '{"1":{"pick":"1:1","spoken":"The dial moves, suggesting a short circuit."}}',
            '{"1":"The dial moves, suggesting a short circuit."}',
        ]
        self.assertEqual(self.generate("One observation.")[0].text, "The dial moves.")

    def test_filter_roles_and_generic_titles_before_matching_the_opening(self):
        catalog = {"1": NarrationSegment(1, [1], "No visible apparatus."),
                   "a": NarrationSegment(1, [1], "Look at the coil."),
                   "2": NarrationSegment(2, [2], "Soldiers cross the square."),
                   "3": NarrationSegment(3, [3], "The flag moves.")}
        self.client.chat.side_effect = [
            '{"count":3,"direction":"","avoid":"identities","opening":"apparatus"}',
            ('{"1":{"anchor":"a","purpose":"Open"},"2":{"anchor":"skip","purpose":"Rest"},'
            '"3":{"anchor":"3","purpose":"Close"}}'),
            '{"1":{"pick":"a","spoken":""},"2":{"pick":"skip","spoken":""},"3":{"pick":"3","spoken":""}}',
        ]
        result = plan_story(self.client, catalog, {s.id: s for s in self.scenes}, language="en",
                            brief="Start on the apparatus. No identities.", focus="", style="",
                            duration=600, budget=1200, suggested=3)
        self.assertEqual([item.evidence_id for item in result], ["a", "3"])
        self.assertEqual(json.loads(self.client.chat.call_args.args[0][1]["content"])["windows"]["2"], {})

    def test_rewrite_cannot_introduce_absolute_conditions(self):
        self.assertFalse(self.review("The needle moves.", "The needle always moves."))
        self.assertFalse(self.review("The dial moves during rotation.", "The dial moves only during rotation."))
        source = "\u65cb\u8f6c\u65f6"
        spoken = "\u53ea\u6709" + source
        self.assertFalse(_grounded_segments(
            self.client, [NarrationSegment(1, [1], spoken)], {1: Scene(1, 0, 30, summary=source)},
            "", "zh", contextual=True, story_sources={1: source + "\u3002"},
        ))
        self.client.chat.assert_not_called()

    def test_copied_long_draft_earns_one_reviewed_editorial_pass(self):
        for s in self.scenes:
            s.start *= 2
            s.end *= 2
        self.client.chat.side_effect = [
            '{"count":6,"direction":"","avoid":""}',
            '{}',
            json.dumps({str(i): {"pick": f"{2*i}:1", "spoken": ""} for i in range(1, 7)}),
            json.dumps({str(i): f"Notice observation {2*i}." for i in range(1, 7)}),
            json.dumps({str(i): i == 1 for i in range(1, 7)}),
            '[{"id":1,"supported":true}]',
        ]
        result = generate_script(self.scenes, duration=288, client=self.client, style="", brief="Six lines.",
                                 profile=self.profile, content_language="en", cps=14)
        self.assertEqual(result[0].text, "Notice observation 2.")
        self.assertEqual(result[1].text, "Observation 4.")
        self.assertEqual(len(result), 6)
        self.assertEqual(self.client.chat.call_count, 6)

    def test_rewrite_cannot_add_vehicle_state_or_a_pose(self):
        self.assertFalse(self.review("A car on the road.", "A parked car on the road."))
        self.assertFalse(self.review("People in the car.", "People sitting in the car."))
        self.client.chat.assert_not_called()

    def test_rejected_rewrite_gets_one_targeted_retry_with_feedback(self):
        for s in self.scenes:
            s.start *= 2
            s.end *= 2
        self.client.chat.side_effect = [
            '{"count":6,"direction":"","avoid":""}',
            '{}',
            json.dumps({str(i): {"pick": f"{2*i}:1", "spoken": f"Only observation {2*i}." if i == 1 else ""}
                        for i in range(1, 7)}),
            json.dumps({str(i): f"Only observation {2*i}." if i == 1 else f"Look at observation {2*i}."
                        for i in range(1, 7)}),
            json.dumps({str(i): True for i in range(2, 7)}),
            json.dumps([{"id": i - 1, "supported": True} for i in range(2, 7)]),
            json.dumps({"1": "Notice observation 2."}),
            '{"1":true}',
            '[{"id":1,"supported":true}]',
        ]
        result = generate_script(self.scenes, duration=288, client=self.client, style="", brief="Six lines.",
                                 profile=self.profile, content_language="en", cps=14)
        self.assertEqual(result[0].text, "Notice observation 2.")
        self.assertEqual(result[1].text, "Look at observation 4.")
        retry_payload = json.loads(self.client.chat.call_args_list[6].args[0][1]["content"])
        self.assertEqual(retry_payload["feedback"], {"1": "new_guard_term(only)"})

    def test_diagnostic_review_passes_motion_scope_and_retries_actionable_issue(self):
        for s in self.scenes:
            s.start *= 2
            s.end *= 2
        self.client.chat.side_effect = [
            '{"count":6,"direction":"","avoid":""}',
            '{}',
            json.dumps({str(i): {"pick": f"{2*i}:1", "spoken": f"Clouds drifting {2*i}." if i == 1 else ""}
                        for i in range(1, 7)}),
            json.dumps({str(i): f"Clouds drifting {2*i}." if i == 1 else f"Look at observation {2*i}."
                        for i in range(1, 7)}),
            json.dumps({
                "1": {"issue": "unverified motion", "ok": False},
                **{str(i): {"issue": "", "ok": True} for i in range(2, 7)},
            }),
            json.dumps([{"id": i - 1, "supported": True} for i in range(2, 7)]),
            json.dumps({"1": "Notice observation 2."}),
            '{"1":{"issue":"","ok":true}}',
            '[{"id":1,"supported":true}]',
        ]
        result = generate_script(self.scenes, duration=288, client=self.client, style="", brief="Six lines.",
                                 profile=self.profile, content_language="en", cps=14)
        self.assertEqual(result[0].text, "Notice observation 2.")
        review_payload = json.loads(self.client.chat.call_args_list[4].args[0][1]["content"])
        self.assertIs(review_payload["1"]["motion_verified"], False)
        self.assertNotIn("previous_spoken", review_payload["1"])
        self.assertEqual(review_payload["2"]["previous_spoken"], "Clouds drifting 2.")
        retry_payload = json.loads(self.client.chat.call_args_list[6].args[0][1]["content"])
        self.assertEqual(retry_payload["feedback"], {"1": "review_issue(unverified motion)"})

    def test_memory_tier_recommendations(self):
        from reachreel.pipeline.diagnostics import recommended_models_for_memory

        self.assertFalse(recommended_models_for_memory(8)["supported"])
        self.assertEqual(recommended_models_for_memory(8)["tier"], "insufficient")
        self.assertTrue(recommended_models_for_memory(16)["supported"])
        self.assertEqual(recommended_models_for_memory(16)["tier"], "compact")
        self.assertEqual(recommended_models_for_memory(16)["vision_model"], "qwen3-vl:4b-instruct")
        self.assertEqual(recommended_models_for_memory(16)["vision_workers"], 1)
        self.assertEqual(recommended_models_for_memory(24)["tier"], "medium")
        self.assertEqual(recommended_models_for_memory(24)["llm_model"], "qwen3.5:9b")
        self.assertEqual(recommended_models_for_memory(24)["vision_workers"], 1)
        self.assertEqual(recommended_models_for_memory(32)["llm_model"], "qwen3.5:9b")
        self.assertEqual(recommended_models_for_memory(32)["vision_workers"], 1)
        self.assertEqual(recommended_models_for_memory(64)["tier"], "high")
        self.assertEqual(recommended_models_for_memory(64)["llm_model"], "qwen3:30b-instruct")
        self.assertEqual(recommended_models_for_memory(64)["vision_workers"], 2)

    def test_empty_verification_array_retries_once(self):
        source = "A copper coil sits beside the lamp."
        spoken = "Notice the copper coil beside the lamp."
        self.client.chat.side_effect = ['{"1":true}', '[]', '[{"id":1,"supported":true}]']
        self.assertEqual(self.review(source, spoken)[0].text, spoken)
        self.assertEqual(self.client.chat.call_count, 3)

    def test_short_clip_runs_story_filter_and_outline(self):
        short_scenes = [
            Scene(1, 0.0, 8.0, summary="No visible apparatus."),
            Scene(2, 8.0, 16.0, summary="A tall plume erupts from the geyser vent."),
            Scene(3, 16.0, 24.0, summary="Visitors walk along the wooden boardwalk."),
        ]
        catalog = {
            "1:n": NarrationSegment(1, [1], "No visible apparatus."),
            "1:a": NarrationSegment(1, [1], "Clear water pools across the mineral terrace."),
            "2:a": NarrationSegment(2, [2], "A tall plume erupts from the geyser vent."),
            "3:a": NarrationSegment(3, [3], "Visitors walk along the wooden boardwalk."),
        }
        self.client.chat.side_effect = [
            (
                '{"1":{"anchor":"1:a","purpose":"Open"},"2":{"anchor":"2:a","purpose":"Peak"},'
                '"3":{"anchor":"3:a","purpose":"Close"}}'
            ),
            (
                '{"1":{"pick":"1:a","spoken":"Clear water gathers on the terrace."},'
                '"2":{"pick":"2:a","spoken":"Then a tall plume erupts from the vent."},'
                '"3":{"pick":"3:a","spoken":"Visitors watch from the wooden boardwalk."}}'
            ),
        ]
        result = plan_story(
            self.client, catalog, {s.id: s for s in short_scenes},
            language="en", brief="", focus="", style="", duration=24.0, budget=180, suggested=3,
        )
        self.assertEqual([item.evidence_id for item in result], ["1:a", "2:a", "3:a"])
        draft_payload = json.loads(self.client.chat.call_args_list[1].args[0][1]["content"])
        self.assertNotIn("1:n", draft_payload["windows"]["1"])
        self.assertIn("outline", draft_payload)

    def test_two_segment_clip_polishes_when_one_line_is_copied(self):
        short_scenes = [
            Scene(1, 0.0, 8.0, summary="Geyser steam rises above the basin."),
            Scene(2, 8.0, 16.0, summary="Visitors walk along the wooden boardwalk."),
            Scene(3, 16.0, 24.0, summary="Clear water pools around the rim."),
        ]
        self.client.chat.side_effect = [
            '{"count":2,"direction":"","avoid":""}',
            (
                '{"1":{"pick":"1:1","spoken":"Steam rises above the basin."},'
                '"2":{"pick":"2:1","spoken":""}}'
            ),
            '{"1":"Steam rises above the basin.","2":"Ahead, visitors stroll along the wooden boardwalk."}',
            '{"1":true,"2":true}',
            '[{"id":1,"supported":true},{"id":2,"supported":true}]',
        ]
        result = generate_script(
            short_scenes, duration=24.0, client=self.client, style="", brief="Short travel clip.",
            profile=self.profile, content_language="en", cps=14,
        )
        self.assertEqual(
            [s.text for s in result],
            ["Steam rises above the basin.", "Ahead, visitors stroll along the wooden boardwalk."],
        )

    def test_director_brief_flows_into_draft_and_polish_and_review_uses_context_check(self):
        scenes = [
            Scene(1, 0.0, 8.0, summary="Fiery sunset clouds glow over the dark ocean."),
            Scene(2, 8.0, 16.0, summary="Deep orange light reflects across the water."),
            Scene(3, 16.0, 24.0, summary="No identifiable person or object."),
        ]
        outline_reply = json.dumps({
            "thesis": "A striking ocean sunset filled with glowing clouds.",
            "mood": "warm and awestruck",
            "chapters": [{
                "title": "Glowing horizon",
                "abstract": "Focus on the vivid sunset clouds and water reflection.",
                "mood": "awestruck",
                "start_window": "1",
                "end_window": "2",
            }],
            "drop_windows": ["3"],
            "windows": {
                "1": {"anchor": "1:1", "purpose": "Open on the glowing sunset clouds"},
                "2": {"anchor": "2:1", "purpose": "Show the orange reflection on the ocean"},
                "3": {"anchor": "skip", "purpose": "Skip empty filler frame"},
            },
        })
        self.client.chat.side_effect = [
            '{"count":3,"direction":"","avoid":""}',
            outline_reply,
            json.dumps({
                "1": {"pick": "1:1", "spoken": ""},
                "2": {"pick": "2:1", "spoken": ""},
                "3": {"pick": "skip", "spoken": ""},
            }),
            json.dumps({
                "1": "What a sunset sky glowing over the dark sea!",
                "2": "That deep orange light mirrors across the water.",
            }),
            '{"1":{"issue":"","ok":true},"2":{"issue":"","ok":true}}',
            '[{"id":1,"supported":true},{"id":2,"supported":true}]',
        ]
        result = generate_script(
            scenes, duration=24.0, client=self.client, style="", brief="Sunset over the sea.",
            profile=VideoProfile(genre="scenery", subject="sunset clouds over the ocean", narration_strategy="observe"),
            content_language="en", cps=14,
        )
        self.assertEqual(len(result), 2)
        draft_payload = json.loads(self.client.chat.call_args_list[2].args[0][1]["content"])
        self.assertEqual(draft_payload["story_brief"]["thesis"], "A striking ocean sunset filled with glowing clouds.")
        self.assertEqual(draft_payload["story_brief"]["drop_windows"], ["3"])
        polish_payload = json.loads(self.client.chat.call_args_list[3].args[0][1]["content"])
        self.assertEqual(polish_payload["story_brief"]["chapters"][0]["title"], "Glowing horizon")
        # Confirm _review_story_wording uses contextual paraphrase check, not strict action check.
        verify_prompt = self.client.chat.call_args_list[5].args[0][0]["content"]
        self.assertNotIn("action paraphrase", verify_prompt)

    def test_deep_action_phases_defaults_off_and_respects_env(self):
        from reachreel.engines.vlm import _deep_action_phases_enabled

        with patch.dict("os.environ", {}, clear=False):
            self.assertFalse(_deep_action_phases_enabled())
        with patch.dict("os.environ", {"REACHREEL_DEEP_ACTION_PHASES": "1"}, clear=False):
            self.assertTrue(_deep_action_phases_enabled())
