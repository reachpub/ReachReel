"""Test source-timed entity observations and role candidates."""
from __future__ import annotations

import json
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from reachreel.domain.cuts import CutClip, CutList
from reachreel.domain.models import Scene
from reachreel.engines import motion, vlm
from reachreel.engines.workpiece import SurfaceChange
from reachreel.media.evidence import _groups, export_scene_evidence


class EntityObservationTests(unittest.TestCase):
    def test_phase_review_reuses_only_identical_successful_requests(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        views = [{"type": "image_url", "image_url": {"url": "original-picture"}}]
        schema = {"type": "object", "required": ["supported"], "properties": {"supported": {"type": "boolean"}}}
        with (
            patch.object(client, "chat", side_effect=[
                '{"supported":true}', '{"supported":false}', vlm.OllamaError("temporary failure"),
                '{"supported":true}',
            ]) as chat,
            self.assertLogs(vlm.LOG, level="INFO") as logs,
        ):
            def phase(prompt):
                return vlm._review_images(client, views, prompt, schema, review_stage="Action phase verification")

            self.assertEqual(phase("first claim"), {"supported": True})
            self.assertEqual(phase("first claim"), {"supported": True})
            self.assertEqual(phase("different claim"), {"supported": False})
            self.assertEqual(phase("uncertain claim"), {})
            self.assertEqual(phase("uncertain claim"), {"supported": True})
        self.assertEqual(chat.call_count, 4)
        self.assertEqual(client.review_failures, 1)
        self.assertTrue(any("Reusing identical" in line for line in logs.output))
        self.assertTrue(any("1 image attachment" in line for line in logs.output))
        self.assertTrue(any("failed after" in line for line in logs.output))

    def test_overlapping_contact_reviews_send_only_unresolved_or_new_source_pictures(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        first = {key: (float(number), f"picture-{number}")
                 for number, key in enumerate(vlm._PHASE_FRAME_KEYS, start=1)}
        following = {key: (float(number), f"picture-{number}")
                     for number, key in enumerate(vlm._PHASE_FRAME_KEYS, start=3)}
        requested = []

        def response(_client, views, _prompt, schema, **_kwargs):
            pictures = [row["image_url"]["url"] for row in views if row["type"] == "image_url"]
            requested.append(pictures)
            return {
                key: {"contact": "unknown", "contact_evidence": ""} if picture == "picture-4"
                else {"contact": "touching" if picture == "picture-5" else "separated",
                      "contact_evidence": f"Observed {picture}."}
                for key, picture in zip(schema["required"], pictures, strict=True)
            }

        with patch.object(vlm, "_review_images", side_effect=response), self.assertLogs(vlm.LOG, "INFO") as logs:
            contacts, _ = vlm._phase_contact_observations(client, first, "Check the lead runner's shoe.")
            next_contacts, evidence = vlm._phase_contact_observations(client, following, "Check the lead runner's shoe.")
            vlm._phase_contact_observations(client, following, "Check a different runner or reference.")
            changed = {**following, "H": (3., "reframed-picture-3"), "M": (5.5, "picture-5")}
            vlm._phase_contact_observations(client, changed, "Check the lead runner's shoe.")
        self.assertEqual(contacts[3:5], ["unknown", "touching"])
        self.assertEqual(next_contacts[1:3], ["unknown", "touching"])
        self.assertEqual(evidence[2], "Observed picture-5.")
        self.assertEqual(requested, [
            [f"picture-{index}" for index in range(1, 8)], ["picture-4", "picture-8", "picture-9"],
            [f"picture-{index}" for index in range(3, 10)],
            ["reframed-picture-3", "picture-4", "picture-5"],
        ])
        self.assertTrue(any("Reusing 4" in entry for entry in logs.output))

    def test_action_review_prompts_and_contact_wording_invalidate_cached_analysis(self):
        base = {"content_language": "zh", "model": "test", "max_width": 768,
                "frame_dedup": 4., "context": "", "entity_analysis": True}
        original = vlm.settings_key(**base)
        for attribute, resource in (("load_prompt", "vlm_action_phase_state"),
                                    ("load_prompt", "vlm_action_phase_claim"),
                                    ("load_prompt", "vlm_key_pose_verify"), ("text", "vlm.phase_required_contact")):
            with self.subTest(resource=resource):
                load = getattr(vlm, attribute)

                def changed(language, name, _load=load, _resource=resource, **parameters):
                    value = _load(language, name, **parameters)
                    return f"{value} (modified)" if name == _resource else value

                with patch.object(vlm, attribute, side_effect=changed):
                    self.assertNotEqual(vlm.settings_key(**base), original)

    def test_phase_review_keeps_the_actor_and_related_object_in_one_stable_region(self):
        actor = {"id": "actor", "label": "shooter", "kind": "person", "observations": [
            {"time": .4, "box": (370, 302, 517, 664)}, {"time": 1.4, "box": (415, 257, 562, 652)},
        ]}
        ball = {"id": "tool", "label": "ball", "kind": "object", "observations": [
            {"time": 1.4, "box": (670, 10, 725, 90)},
        ]}
        distraction = {"id": "spectator", "label": "spectator", "kind": "person", "observations": [
            {"time": .4, "box": (15, 30, 280, 945)},
        ]}
        event = {"text": "The shooter raises the ball.", "start": .4, "end": 1.4, "participants": [
            {"entity_id": "actor", "role": "actor"}, {"entity_id": "tool", "role": "tool"},
            {"entity_id": "spectator", "role": "affected"},
        ]}
        visibility = {"target": "shooter", "anchor_frame": 1, "anchor_box": (370, 302, 517, 664), "observations": [
            {"frame": 1, "time": .4, "state": "visible"}, {"frame": 2, "time": 1.4, "state": "visible"},
        ]}
        rows = [(time, b"frame") for time in (.4, .6, .8, 1., 1.2, 1.4)]
        requests = []

        def sample(_scene, timestamps):
            requests.append(timestamps)
            return rows

        with patch.object(vlm, "_action_phase_sheet", return_value="sheet"), patch.object(
            vlm, "_review_images", return_value={"changes": []},
        ), patch.object(vlm, "_local_image", return_value="region") as crop:
            result = vlm._recover_action_phases(vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 2),
                                                [actor, ball, distraction], [event], visibility,
                                                sample, lambda *_: b"region", "en")
        self.assertEqual(result, [])
        timestamps, = requests
        self.assertEqual(len(timestamps), 11)
        regions = {call.args[1] for call in crop.call_args_list}
        self.assertEqual(crop.call_count, len(rows))
        self.assertEqual(len(regions), 1)
        left, top, right, bottom = regions.pop()
        self.assertGreater(left, 15)
        self.assertLessEqual(top, 10)
        self.assertGreaterEqual(right, 725)
        self.assertLess(bottom, 945)

    def test_phase_sheet_does_not_stretch_a_portrait_picture(self):
        portrait = np.full((180, 90, 3), 200, dtype=np.uint8)
        valid, jpg = cv2.imencode(".jpg", portrait)
        self.assertTrue(valid)
        sheet = vlm._action_phase_sheet([(1., vlm._jpeg_data_uri(jpg.tobytes()))])
        decoded = cv2.imdecode(np.frombuffer(vlm.base64.b64decode(sheet.split(",", 1)[1]), dtype=np.uint8),
                               cv2.IMREAD_COLOR)
        self.assertGreater(int(decoded[100, 144, 0]), 180)
        self.assertLess(int(decoded[100, 48, 0]), 10)

    def test_scene_reviews_each_anchored_actor_when_there_is_no_single_tracking_target(self):
        times = (.2, 1.2, 2.2)
        entities = [
            {"id": name, "label": f"{name} runner", "kind": "person",
             "observations": [{"time": time, "box": box} for time in times]}
            for name, box in (("yellow", (320, 220, 470, 670)), ("red", (450, 280, 590, 740)),
                              ("blue", (125, 250, 210, 615)))
        ]
        events = [{"text": "Yellow passes red.", "start": before, "end": after,
                   "participants": [{"entity_id": "yellow", "role": "actor"},
                                    {"entity_id": "red", "role": "affected"}]}
                  for before, after in pairwise(times)]
        jpeg = cv2.imencode(".jpg", np.full((32, 48, 3), 120, dtype=np.uint8))[1].tobytes()
        samples = [(index / 10, jpeg) for index in range(2, 23)]
        client = vlm.OllamaClient("http://localhost", "fake")

        def confirm(_client, _row, batch, target, _language, *, occupied):
            if target == "yellow runner":
                self.assertEqual(occupied, ())
                return None
            self.assertEqual(target, "red runner")
            return ("The red runner clears a hurdle.", batch[1:4],
                    ("Approaches the hurdle.", "Clears the hurdle.", "Runs beyond the hurdle."), "Same bib and lane.")

        with tempfile.TemporaryDirectory() as folder:
            still = Path(folder) / "frame.jpg"
            still.write_bytes(jpeg)
            scene = Scene(1, 0, 2.4, frames=[str(still)] * 3, frame_times=list(times))
            with (
                patch.object(client, "chat", return_value='{"summary":"Runners compete."}'),
                patch.object(vlm, "_review_entities", return_value=(entities, events)),
                patch.object(vlm, "_subject_visibility", return_value=None),
                patch.object(vlm, "_review_images", return_value={"changes": [{"active": 3}]}),
                patch.object(vlm, "_confirm_action_phases", side_effect=confirm) as phase_review,
                patch.dict("os.environ", {"REACHREEL_DEEP_ACTION_PHASES": "1"}),
            ):
                vlm._apply(scene, vlm.analyze_scene(
                    client, scene, entity_analysis=True, content_language="en",
                    sample_frames=lambda _scene, requested: [(time, data) for time, data in samples
                                                             if requested[0] <= time <= requested[-1] + .001],
                ))
        self.assertIsNone(scene.visibility)
        self.assertEqual([call.args[3] for call in phase_review.call_args_list],
                         ["yellow runner", "red runner", "yellow runner", "red runner"])
        self.assertEqual([(action["subject"], action["start"]) for action in scene.confirmed_actions],
                         [("red runner", .4), ("red runner", 1.4)])

    def test_phase_review_checks_two_candidates_in_one_sheet_and_keeps_distinct_occurrences(self):
        box = (200, 210, 550, 750)
        actor = {"id": "skater", "label": "blue skater", "kind": "person",
                 "observations": [{"time": time, "box": box} for time in (.4, 2.4)]}
        event = {"text": "The skater rides.", "start": .4, "end": 2.4,
                 "participants": [{"entity_id": "skater", "role": "actor"}]}
        visibility = {"target": "blue skater", "anchor_frame": 1, "anchor_box": box, "observations": [
            {"frame": 1, "time": .4, "state": "visible"}, {"frame": 2, "time": 2.4, "state": "visible"},
        ]}
        samples = [(round(.4 + index * .2, 2), b"frame") for index in range(11)]
        proposal = [{"active": 3}, {"active": 8}]
        first = ("The skater jumps and lands.", [(.6, "before"), (.8, "jump"), (1., "land")],
                 ("On board.", "In the air.", "On board again."), "Same skater.")
        second = ("The skater jumps and lands.", [(1.6, "before"), (1.8, "jump"), (2., "land")],
                  first[2], first[3])
        first_times, second_times = (tuple(time for time, _ in occurrence[1]) for occurrence in (first, second))
        for confirmations, expected in (
            ((first, second), [first_times, second_times]),
            ((None, second), [second_times]),
        ):
            with (
                self.subTest(expected=expected),
                patch.object(vlm, "_action_phase_sheet", return_value="sheet"),
                patch.object(vlm, "_review_images", return_value={"changes": proposal}) as review,
                patch.object(vlm, "_confirm_action_phases", side_effect=confirmations) as confirm,
            ):
                result = vlm._recover_action_phases(
                    vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 3), [actor], [event], visibility,
                    lambda *_: samples, None, "en",
                )
                self.assertEqual([(row["start"], row["end"]) for row in result],
                                 [times[1:] for times in expected])
                self.assertEqual(review.call_args.args[3]["properties"]["changes"]["maxItems"], 2)
                self.assertEqual([call.args[1] for call in confirm.call_args_list], proposal)
                self.assertEqual(
                    [call.kwargs["occupied"] for call in confirm.call_args_list],
                    [(), (first_times[1:],) if confirmations[0] else ()],
                )
                scene = Scene(1, 0, 3, timed_actions=result, visibility=visibility)
                evidence = [group.times for group in _groups(scene) if group.kind == "phase_evidence"]
                self.assertEqual(evidence, expected)
                kept, _ = CutList([CutClip(1, .7, 3)], 3).project_scenes([scene])
                self.assertEqual([(row["start"], row["end"]) for row in kept[0].confirmed_actions],
                                 [times[1:] for times in expected if times[0] >= .7])

    def test_scene_rebuilds_phases_from_independent_visual_observations(self):
        active_claim = "The skater jumps"
        result_claim = "lands back on the board"
        claim = "The skater jumps, then lands back on the board."
        bounds = (200, 210, 550, 750)
        person = {"id": "skater", "kind": "person", "label": "blue skater",
                  "observations": [{"time": time, "box": bounds} for time in (.4, 2.4)]}
        event = {"text": "The blue skater rolls toward the camera.", "start": .4, "end": 2.4,
                 "participants": [{"entity_id": "skater", "role": "actor"}]}
        visibility = {"target": "blue skater", "anchor_frame": 1, "anchor_box": bounds, "observations": [
            {"frame": 1, "time": .4, "state": "visible"}, {"frame": 2, "time": 2.4, "state": "visible"},
        ]}
        samples = [(time, cv2.imencode(".jpg", np.full((32, 48, 3), 120 + index, dtype=np.uint8))[1].tobytes())
                   for index, time in enumerate((.4, .7, .9, 1.1, 1.3, 2.4))]
        proposal = {"changes": [{"text": "An unverified explanation of the actor's intention while riding the board. " * 2,
                                 "before": 4, "active": 5, "after": 6,
                                 "moving_part": "The skater's wheels", "reference_part": "The pavement",
                                 "initial_state": "Wheels visibly touch the pavement",
                                 "active_state": "All wheels visibly above the pavement",
                                 "result_state": "Wheels visibly touch the pavement"}]}
        observed = ("initial", "initial", "initial", "active", "initial", "initial")
        with tempfile.TemporaryDirectory() as folder:
            still = Path(folder) / "frame.jpg"
            still.write_bytes(samples[0][1])
            for label, states, same_actor, visible_result, expected, verdict in (
                ("same skater", observed, True, True, [claim], "Confirmed short action"),
                ("different skater", observed, False, True, [], "identity review did not confirm continuity"),
                ("continuous rolling", ("initial",) * 6, True, True, [], "no visible state sequence"),
                ("obscured result", (*observed[:4], "unknown", "initial"), True, True, [], "no visible state sequence"),
                ("unconfirmed outcome wording", observed, True, False, [""], "result witness at 1.300 s did not verify"),
            ):
                with self.subTest(label=label):
                    scene = Scene(1, 0, 3, frames=[str(still)] * 2, frame_times=[.4, 2.4])
                    client = vlm.OllamaClient("http://localhost", "fake")
                    def review(
                        _client, frames, prompt, schema, states=states, same_actor=same_actor,
                        visible_result=visible_result, **_kwargs,
                    ):
                        fields = schema["properties"]
                        if "changes" in fields:
                            return proposal
                        if "facts" in fields:
                            return {"facts": []}
                        if "same_subject" in fields:
                            self.assertEqual(len(frames), 3)
                            return {"same_subject": same_actor, "evidence": "Same clothes and board."}
                        if "supported" in fields:
                            self.assertEqual(len(frames), 1)
                            result = result_claim in prompt
                            self.assertIn(result_claim if result else active_claim, prompt)
                            self.assertNotIn(active_claim if result else result_claim, prompt)
                            self.assertEqual(frames[0]["image_url"]["url"], vlm._jpeg_data_uri(samples[4 if result else 3][1]))
                            return {"supported": visible_result or not result, "evidence": "Visible on the selected frame."}
                        if "active_claim" in fields:
                            self.assertIn("blue skater", prompt)
                            if _kwargs.get("review_stage") == "Action phase wording":
                                self.assertNotIn(proposal["changes"][0]["reference_part"], prompt)
                                self.assertNotIn("Visible active picture.", prompt)
                            return {"active_claim": active_claim, "result_claim": result_claim}
                        if "contact" in fields[next(iter(fields))]["properties"]:
                            return {key: {"contact": "unknown", "contact_evidence": ""} for key in fields}
                        self.assertIn(proposal["changes"][0]["reference_part"], prompt)
                        self.assertIn(proposal["changes"][0]["initial_state"], prompt)
                        return {key: {"state": state, "evidence": f"Visible {state} picture."}
                                for key, state in zip(fields, states, strict=True)}

                    with (
                        patch.object(client, "chat", return_value='{"summary":"A skater rolls."}'),
                        patch.object(vlm, "_review_entities", return_value=([person], [event])),
                        patch.object(vlm, "_subject_visibility", return_value=visibility),
                        patch.object(vlm, "_review_images", side_effect=review),
                        patch.object(vlm, "_review_key_action_pose", return_value=[{
                            "text": "Bent knees", "kind": "key_pose", "start": .4, "middle": .9, "end": 2.4,
                        }]),
                        self.assertLogs(vlm.LOG, level="INFO") as logs,
                    ):
                        vlm._apply(scene, vlm.analyze_scene(
                            client, scene, entity_analysis=True, content_language="en",
                            sample_frames=lambda *_: samples,
                        ))
                    self.assertEqual([action["text"] for action in scene.confirmed_actions], expected)
                    self.assertTrue(any(verdict in entry for entry in logs.output), logs.output)
                    self.assertEqual([item["text"] for item in scene.frame_facts], ["Bent knees"])
                    if expected:
                        evidence = scene.confirmed_actions[0]["phase_evidence"]
                        self.assertEqual((evidence["before"], evidence["active"], evidence["after"]), (.9, 1.1, 1.3))

    def test_action_phase_accepts_a_different_visible_result_but_requires_its_own_witness(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        proposal = {"before": 1, "active": 3, "after": 5,
                    "moving_part": "The player's ball", "reference_part": "The player's shooting fingers",
                    "initial_state": "The ball rests against the fingers", "active_state": "The ball is at the raised fingertips",
                    "result_state": "The ball is above the fingertips with clear space between"}
        samples = [(float(index), f"picture-{index}") for index in range(1, 6)]
        states = ("initial", "initial", "active", "result", "result")
        claim = {"active_claim": "The player raises the ball", "result_claim": "releases it overhead"}
        verified = {"supported": True, "evidence": "Visible relationship."}
        identity = {"same_subject": True, "evidence": "Same blue shirt and red shoes."}

        def review_states(observed):
            return {key: {"state": state, "evidence": f"Visible {state}."}
                    for key, state in zip(vlm._PHASE_FRAME_KEYS, observed)}

        with patch.object(vlm, "_review_images", side_effect=[
            {}, review_states(states), identity, claim, verified, verified,
        ]) as review:
            result = vlm._confirm_action_phases(client, proposal, samples, "blue player", "en")
        self.assertIsNotNone(result)
        self.assertEqual([time for time, _ in result[1]], [2., 3., 4.])
        wording = review.call_args_list[3].args[2]
        self.assertIn("blue player", wording)
        self.assertNotIn("Visible initial.", wording)
        self.assertNotIn("Visible active.", wording)
        self.assertNotIn("Visible result.", wording)
        self.assertEqual(review.call_args_list[5].args[1][0]["image_url"]["url"], "picture-4")
        self.assertIn(proposal["result_state"], review.call_args_list[1].args[2])
        self.assertIn("Visible result.", review.call_args_list[5].args[2])
        self.assertIn(proposal["moving_part"], review.call_args_list[5].args[2])

        for observed in ((*states[:3], "unknown", "result"), (*states[:3], "initial", "initial")):
            with self.subTest(observed=observed), patch.object(vlm, "_review_images", return_value=review_states(observed)):
                self.assertIsNone(vlm._confirm_action_phases(client, proposal, samples, "blue player", "en"))

        returned = {**proposal, "result_state": "The ball is back in contact with the fingers"}
        shared = ("initial_and_result", "initial_and_result", "active", "initial_and_result", "initial_and_result")
        with patch.object(vlm, "_review_images", side_effect=[{}, review_states(shared), identity, claim, verified, verified]):
            self.assertIsNotNone(vlm._confirm_action_phases(client, returned, samples, "blue player", "en"))

        persistent = {**proposal, "active_state": proposal["result_state"]}
        lasting = ("initial", "initial", "active", "active", "unknown")
        with patch.object(vlm, "_review_images", side_effect=[{}, review_states(lasting), identity, claim, verified, verified]):
            result = vlm._confirm_action_phases(client, persistent, samples, "blue player", "en")
        self.assertIsNotNone(result)
        self.assertEqual([time for time, _ in result[1]], [2., 3., 4.])

        uncertain = ("initial", "initial", "active", "unknown", "active")
        with patch.object(vlm, "_review_images", return_value=review_states(uncertain)):
            self.assertIsNone(vlm._confirm_action_phases(client, persistent, samples, "blue player", "en"))

    def test_phase_review_recovers_visible_release_when_the_proposed_relation_is_wrong(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        proposal = {"before": 4, "active": 5, "after": 6,
                    "moving_part": "the shooting hand", "reference_part": "the ball",
                    "initial_state": "the hand is below the ball", "active_state": "the hand is above the ball",
                    "result_state": "the hand is above the ball"}
        samples = [(float(index), f"picture-{index}") for index in range(1, 12)]
        contacts = ("unknown", "unknown", "touching", "touching", "touching", "separated", "separated")
        guessed = ("initial", "active", "active", "active", "active", "active", "active")
        observed = {key: {"state": state, "evidence": f"Guessed {state}.", "contact": contact,
                          "contact_evidence": f"Visible {contact}." if contact != "unknown" else ""}
                    for key, contact, state in zip(vlm._PHASE_FRAME_KEYS, contacts, guessed, strict=True)}
        with patch.object(vlm, "_review_images", side_effect=[
            observed,
            {"same_subject": True, "evidence": "Same blue shirt."},
            {"active_claim": "The player releases the ball", "result_claim": "it rises away from the hand"},
            *[{"supported": True, "evidence": "The relation is visible."}] * 3,
        ]) as review:
            result = vlm._confirm_action_phases(client, proposal, samples, "blue player", "en")
        self.assertIsNotNone(result)
        self.assertEqual([time for time, _ in result[1]], [6., 7., 8.])
        self.assertNotIn(proposal["active_state"], review.call_args_list[0].args[2])
        self.assertIn("blue player", review.call_args_list[2].args[2])
        self.assertIn("Visible touching.", review.call_args_list[2].args[2])
        self.assertIn("Visible separated.", review.call_args_list[4].args[2])
        self.assertIn("A clear gap separates the shooting hand from the ball.", review.call_args_list[4].args[2])

        missing = {key: {**row, "state": "unknown", "evidence": ""} for key, row in observed.items()}
        missing["Z"]["contact_evidence"] = ""
        with patch.object(vlm, "_review_images", return_value=missing) as review:
            self.assertIsNone(vlm._confirm_action_phases(client, proposal, samples, "blue player", "en"))
        self.assertEqual(review.call_count, 2)

    def test_contact_witnesses_keep_a_visible_departure_and_return(self):
        self.assertEqual(vlm._phase_contact_spans(["touching", "separated", "touching"]), [(0, 1, 2)])
        self.assertEqual(vlm._phase_contact_spans(["touching", "separated", "touching", "touching"]), [(0, 1, 3)])
        self.assertEqual(vlm._phase_contact_spans(["touching", "separated", "unknown", "touching"]), [])
        self.assertEqual(vlm._phase_contact_spans(["unknown", "separated", "touching", "touching"]), [(1, 2, 3)])

    def test_phase_review_skips_a_confirmed_span_and_keeps_an_independent_occurrence(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        proposal = {"before": 2, "active": 3, "after": 7,
                    "moving_part": "the board", "reference_part": "the pavement",
                    "initial_state": "the board touches the pavement",
                    "active_state": "the board is above the pavement",
                    "result_state": "the board touches the pavement"}
        samples = [(float(index), f"picture-{index}") for index in range(1, 8)]
        states = ("touching", "touching", "separated", "touching", "touching", "separated", "touching")
        observed = {key: {"contact": contact, "contact_evidence": f"Visible {contact}."}
                    for key, contact in zip(vlm._PHASE_FRAME_KEYS, states, strict=True)}
        observed_states = {key: {"state": "active" if contact == "separated" else "initial_and_result",
                                 "evidence": f"Visible {contact}."}
                           for key, contact in zip(vlm._PHASE_FRAME_KEYS, states, strict=True)}
        with patch.object(vlm, "_review_images", side_effect=[
            observed,
            {"same_subject": True, "evidence": "Same skater and board."},
            {"active_claim": "The skater lifts the board", "result_claim": "it returns to the ground"},
            *[{"supported": True, "evidence": "The relation is visible."}] * 3,
        ]) as review:
            result = vlm._confirm_action_phases(client, proposal, samples, "skater", "en", occupied=((3., 4.),))
        self.assertIsNotNone(result)
        self.assertEqual([time for time, _ in result[1]], [5., 6., 7.])
        self.assertEqual(review.call_args_list[3].args[1][0]["image_url"]["url"], "picture-5")
        with patch.object(vlm, "_review_images", side_effect=[observed, observed_states]) as review:
            self.assertIsNone(vlm._confirm_action_phases(
                client, proposal, samples, "skater", "en", occupied=((3., 4.), (6., 7.)),
            ))
        self.assertTrue(all(len(call.args[1]) == 2 * len(samples) for call in review.call_args_list))

    def test_decoupled_phase_confirmation_checks_identity_before_wording_and_keeps_visual_event(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        proposal = {"before": 2, "active": 3, "after": 4,
                    "moving_part": "the wheels", "reference_part": "the ground",
                    "initial_state": "wheels touch the ground",
                    "active_state": "wheels are above the ground",
                    "result_state": "wheels touch the ground"}
        samples = [(float(index), f"picture-{index}") for index in range(1, 8)]
        contacts = ("touching", "touching", "separated", "touching", "touching", "touching", "touching")
        observed = {key: {"contact": contact, "contact_evidence": f"Visible {contact}."}
                    for key, contact in zip(vlm._PHASE_FRAME_KEYS, contacts, strict=True)}
        # 1. Identity failure stops immediately without making any wording or witness-verify calls.
        with patch.object(vlm, "_review_images", side_effect=[
            observed, {"same_subject": False, "evidence": "Different person."},
        ]) as review:
            self.assertIsNone(vlm._confirm_action_phases(client, proposal, samples, "skater", "en"))
        self.assertEqual(review.call_count, 2)

        # 2. Wording failure on both attempts preserves the confirmed visual event with empty text.
        client_ok = vlm.OllamaClient("http://localhost", "fake")
        overlong = {"active_claim": "The skater performs an extraordinarily long over-budget jump",
                    "result_claim": "lands smoothly back down onto the concrete pavement"}
        with patch.object(vlm, "_review_images", side_effect=[
            observed,
            {"same_subject": True, "evidence": "Same skater."},
            overlong,
            overlong,
        ]) as review:
            result = vlm._confirm_action_phases(client_ok, proposal, samples, "skater", "en")
        self.assertIsNotNone(result)
        phrase, witnesses, observations, identity = result
        self.assertEqual(phrase, "")
        self.assertEqual([time for time, _ in witnesses], [2., 3., 5.])
        self.assertEqual(observations, ("Visible touching.", "Visible separated.", "Visible touching."))
        self.assertEqual(identity, "Same skater.")
        self.assertEqual(review.call_count, 4)

        # 3. Grounded concise retry recovers verified wording after an over-length first attempt.
        client_retry = vlm.OllamaClient("http://localhost", "fake")
        with patch.object(vlm, "_review_images", side_effect=[
            observed,
            {"same_subject": True, "evidence": "Same skater."},
            overlong,
            {"active_claim": "The skater jumps", "result_claim": "lands on the board"},
            *[{"supported": True, "evidence": "Verified."}] * 3,
        ]) as review:
            recovered = vlm._confirm_action_phases(client_retry, proposal, samples, "skater", "en")
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered[0], "The skater jumps, then lands on the board.")
        self.assertEqual(review.call_count, 7)

    def test_action_pose_requires_the_tracked_actor_on_each_witness_frame(self):
        scene = Scene(1, 0, 4)
        person = {"id": "skier", "kind": "person", "label": "blue skier",
                  "observations": [{"time": time, "box": (200, 200, 550, 750)} for time in (.4, 3.4)]}
        event = {"text": "The blue skier bends while holding both poles.", "start": .4, "end": 3.4,
                 "participants": [{"entity_id": "skier", "role": "actor"}]}
        visibility = {"target": "blue skier", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .4, "state": "visible"}, {"frame": 2, "time": 3.4, "state": "visible"},
        ]}
        proposal = {"facts": [{"pair": 2, "text": "Knees bent, torso leaning forward."}]}
        accepted = {"supported": True, "evidence": "The skier's two legs are flexed."}
        def sample(_, times):
            return [(round(time, 3), str(time).encode()) for time in times]

        for checks, expected in (([accepted] * 3, [{"text": "Knees bent", "start": .9, "end": 2.4,
                                                   "kind": "key_pose", "middle": 1.4}]),
                                 ([accepted, {"supported": False, "evidence": "A different skier."}], [])):
            with patch.object(vlm, "_review_images", side_effect=[proposal, *checks]) as review:
                result = vlm._review_key_action_pose(vlm.OllamaClient("http://localhost", "fake"), scene,
                                                      [person], [event], visibility, sample, "en")
                self.assertEqual(result, expected)
                if result:
                    scene.frame_facts = result
                    group, = _groups(scene)
                    self.assertEqual(group.times, (.9, 1.4, 2.4))
                    self.assertEqual(group.details["fact_kind"], "key_pose")
                for call in review.call_args_list[1:]:
                    self.assertEqual(len(call.args[1]), 1)
                    self.assertIn("blue skier", call.args[2])
                    self.assertNotIn("torso leaning forward", call.args[2])

        visibility["observations"].insert(1, {"frame": 3, "time": 1.9, "state": "tracking_lost"})
        with patch.object(vlm, "_review_images") as review:
            self.assertEqual(vlm._review_key_action_pose(vlm.OllamaClient("http://localhost", "fake"), scene,
                                                        [person], [event], visibility, sample, "en"), [])
            review.assert_not_called()

        visibility["observations"].pop(1)
        scene.picture_changes = [{"kind": "picture_change", "time": 2.0}]
        with patch.object(vlm, "_review_images") as review:
            self.assertEqual(vlm._review_key_action_pose(vlm.OllamaClient("http://localhost", "fake"), scene,
                                                        [person], [event], visibility, sample, "en"), [])
            review.assert_not_called()

        scene.picture_changes = []
        visibility.update(target="child in a blue jacket", anchor_box=(190, 195, 560, 760))
        spectator = {"id": "spectator", "kind": "person", "label": "other person",
                     "observations": [{"time": .4, "box": (600, 200, 930, 750)}]}
        client = vlm.OllamaClient("http://localhost", "fake")
        with patch.object(vlm, "_review_images", side_effect=[proposal, accepted, accepted, accepted]):
            fact, = vlm._review_key_action_pose(client, scene, [person, spectator], [event], visibility, sample, "en")
            self.assertEqual(fact["text"], "Knees bent")

        spectator["observations"][0]["box"] = (208, 194, 548, 748)
        with patch.object(vlm, "_review_images") as review:
            self.assertEqual(vlm._review_key_action_pose(client, scene, [person, spectator], [event], visibility,
                                                        sample, "en"), [])
            review.assert_not_called()

    def test_entity_track_uses_distributed_features_and_rejects_replacement(self):
        width, height = 192, 144
        textures = [cv2.GaussianBlur(np.random.default_rng(seed).integers(15, 160, (58, 74, 3),
                                                                       dtype=np.uint8), (5, 5), .8)
                    for seed in (1, 2)]

        def frame(index, texture):
            rgb = np.full((height, width, 3), 190, np.uint8)
            rgb[40:98, 44 + 2 * index:118 + 2 * index] = texture
            return width, height, rgb.tobytes()

        box = (229, 278, 615, 681)
        expected = (281, 278, 667, 681)
        frames = [frame(i, textures[0]) for i in range(6)]
        tracked = motion.track_entity_box(frames, box)
        for value, reference in zip(tracked, expected, strict=True):
            self.assertLessEqual(abs(value - reference), 5)
        self.assertIsNone(motion.track_entity_box([*frames[:3], *[frame(i, textures[1]) for i in range(3, 6)]], box))

    def test_adjacent_entity_identity_is_cached_and_stops_at_picture_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "frame.jpg"
            image.write_bytes(b"picture")
            box = (100, 200, 400, 600)

            def windows():
                return [Scene(1, 0, 2, frames=[str(image)], frame_times=[1.8], source_end_kind="analysis_window"),
                        Scene(2, 2, 4, frames=[str(image)], frame_times=[2.2], source_start_kind="analysis_window")]

            def coarse(_, scene, **_options):
                entity_id = f"entity-{scene.id}"
                time = scene.frame_times[0]
                return {"entities": [{"id": entity_id, "label": "plank" if scene.id == 2 else "board", "kind": "object",
                                      "observations": [{"time": time, "box": box}]}],
                        "entity_event_candidates": [{"start": time - .02, "end": time + .02, "text": "Handling wood",
                                                     "participants": [{"entity_id": entity_id, "role": "affected"}]}]}

            def frame_samples(_, times):
                return [(time, b"picture") for time in times]

            options = {"base_url": "http://localhost", "model": "fake", "workers": 1, "content_language": "en",
                       "sample_frames": frame_samples, "crop_frame": lambda data, _: data,
                       "decode_rgb": lambda _: (1, 1, b"RGB"), "cache_path": root / "cache.json", "entity_analysis": True}
            with (patch.object(vlm, "analyze_scene", side_effect=coarse) as analysis,
                  patch.object(vlm, "track_entity_box", return_value=box),
                  patch.object(vlm, "_same_subject_evidence", return_value="The knot and edge match.") as review):
                for pair in (windows(), windows()):
                    vlm.analyze_scenes(pair, **options)
                    link = pair[1].entities[0]["continued_from"]
                    self.assertEqual((link["entity_id"], link["before"], link["after"]), ("entity-1", 1.8, 2.2))
                    group, = [group for group in _groups(pair[1]) if group.kind == "entity_continuity"]
                    self.assertEqual(group.times, (1.8, 2.2))
                self.assertEqual(analysis.call_count, 2)
                review.assert_called_once()
                pair = windows()
                pair[1].picture_changes = [{"kind": "picture_change", "time": 2.08}]
                vlm.analyze_scenes(pair, **options)
                self.assertNotIn("continued_from", pair[1].entities[0])
                review.assert_called_once()

    def test_workpiece_change_keeps_three_frames_of_one_named_pair(self):
        times = (1.28, 1.68, 1.84)
        entities = [
            {"id": name, "observations": [{"time": time, "box": box} for time in times]}
            for name, box in (("tool", (100, 100, 250, 300)), ("wood", (200, 200, 600, 700)))
        ]
        points = [
            {"time": time, "tool_id": "tool", "affected_id": "wood", "point": (220, 270)} for time in times
        ]
        event = {"contact_observations": points}
        with patch.object(vlm, "measure_workpiece_change", return_value=SurfaceChange(12, 30, 220, .1364, .02)):
            vlm._measure_entity_workpiece_changes(
                entities, [event], dict.fromkeys(times, vlm._jpeg_data_uri(b"picture")), lambda _: (1, 1, b"RGB"),
            )
        change, = event["workpiece_changes"]
        self.assertEqual((change["before"], change["changed_at"], change["retained_at"]), times)
        self.assertEqual((change["tool_id"], change["affected_id"], change["point"]), ("tool", "wood", (220, 270)))
        self.assertEqual(change["radius_px"], 12)

        event = {"contact_observations": points}
        scene = Scene(1, 1, 2)
        with (patch.object(vlm, "measure_workpiece_change", return_value=None),
              patch.object(vlm, "measure_tracked_workpiece_change", return_value=SurfaceChange(12, 30, 220, .1364, .02))
              as measure):
            vlm._measure_entity_workpiece_changes(
                entities, [event], dict.fromkeys(times, vlm._jpeg_data_uri(b"picture")), lambda _: (1, 1, b"RGB"),
                scene=scene, sample_frames=lambda scope, stamps: [(time, b"picture") for time in stamps if scope is scene],
            )
        self.assertEqual(event["workpiece_changes"][0]["registration"], "surface_sequence")
        bridge, samples = measure.call_args.args
        self.assertEqual(tuple(time for time, _ in bridge), times)
        self.assertTrue(any(times[0] < time < times[1] for time, _ in samples))
        self.assertTrue(any(times[1] < time < times[2] for time, _ in samples))

    def test_workpiece_sequence_retries_with_fixed_spacing_inside_one_shot(self):
        times = (1.2, 1.72, 2.0)
        boxes = {"tool": (100, 100, 250, 300), "wood": (200, 200, 600, 700)}
        entities = [
            {"id": name, "observations": [{"time": time, "box": box} for time in times]}
            for name, box in boxes.items()
        ]
        event = {"contact_observations": [
            {"time": time, "tool_id": "tool", "affected_id": "wood", "point": (220, 270)} for time in times
        ]}
        scenes = (Scene(1, 1, 3), Scene(1, 1, 3, picture_changes=[{"kind": "picture_change", "time": 1.6}]))
        for scene in scenes:
            with self.subTest(picture_changes=scene.picture_changes):
                candidate = dict(event)
                sample = Mock(side_effect=lambda _scene, requested: [(round(time, 2), b"picture") for time in requested])
                with (patch.object(vlm, "measure_workpiece_change", return_value=None) as direct,
                      patch.object(vlm, "measure_tracked_workpiece_change",
                                   side_effect=(None, SurfaceChange(12, 30, 220, .1364, .02))) as measure):
                    vlm._measure_entity_workpiece_changes(
                        entities, [candidate], dict.fromkeys(times, vlm._jpeg_data_uri(b"picture")),
                        lambda _: (1, 1, b"RGB"), scene=scene, sample_frames=sample,
                    )
                if scene.picture_changes:
                    direct.assert_not_called()
                    measure.assert_not_called()
                    self.assertNotIn("workpiece_changes", candidate)
                else:
                    self.assertEqual(sample.call_count, 2)
                    requested = sample.call_args.args[1]
                    self.assertAlmostEqual(requested[1] - requested[0], .12)
                    self.assertEqual(measure.call_args.args[1][0][0], 1.32)
                    self.assertEqual(candidate["workpiece_changes"][0]["registration"], "surface_sequence")

    def test_workpiece_change_can_use_exposed_frames_after_one_local_contact(self):
        times = (1.28, 1.68, 2.04, 2.5)
        entities = [
            {"id": name, "observations": [{"time": time, "box": box} for time in times]}
            for name, box in (("tool", (100, 100, 250, 300)), ("wood", (200, 200, 600, 700)))
        ]
        contact = {"time": 1.68, "tool_id": "tool", "affected_id": "wood", "point": (220, 270)}
        images = {time: vlm._jpeg_data_uri(str(time).encode()) for time in times}
        result = (SurfaceChange(12, 30, 220, .1364, .02), (226, 274))
        for separated in (False, True):
            scene = Scene(1, 1, 3, picture_changes=[{"kind": "picture_change", "time": 1.8}] if separated else [])
            event = {"start": times[0], "end": times[-1], "contact_observations": [contact]}
            with patch.object(vlm, "measure_contact_anchored_workpiece_change", return_value=result) as measure:
                vlm._measure_entity_workpiece_changes(
                    entities, [event], images, lambda data: (1, 1, data), scene=scene,
                )
            if separated:
                self.assertNotIn("workpiece_changes", event)
                measure.assert_not_called()
            else:
                change, = event["workpiece_changes"]
                self.assertEqual((change["before"], change["contact_at"], change["changed_at"], change["retained_at"]),
                                 times)
                self.assertEqual(change["point"], (226, 274))
                self.assertEqual(change["registration"], "contact_anchor")
                self.assertEqual([view.frame[2] for view in measure.call_args.args],
                                 [b"1.68", b"1.28", b"2.04", b"2.5"])

    def test_evidence_resolves_workpiece_baseline_in_previous_analysis_window(self):
        box = (200, 200, 600, 700)
        link = {"entity_id": "earlier", "before": 1.8, "after": 2.2, "before_box": box,
                "tracked_box": box, "evidence": "Matching grain and corners."}
        current = {"id": "board", "kind": "object", "label": "board", "continued_from": link,
                   "observations": [{"time": time, "box": box} for time in (2.2, 2.8, 3.2)]}
        tool = {"id": "tool", "kind": "object", "label": "pencil",
                "observations": [{"time": time, "box": (100, 100, 250, 300)} for time in (2.8, 3.2)]}
        proof = {"tool_id": "tool", "affected_id": "board", "before": .8, "changed_at": 2.8,
                 "retained_at": 3.2, "registration": "surface_sequence",
                 "baseline_observation": {"entity_id": "earlier", "box": box}, "point": (220, 270),
                 "radius_px": 12, "changed_pixels": 30, "compared_pixels": 220,
                 "changed_fraction": .1364, "surrounding_fraction": .02}
        event = {"start": 2.2, "end": 3.2, "text": "The pencil meets the board.",
                 "participants": [{"entity_id": "tool", "role": "tool"}, {"entity_id": "board", "role": "affected"}],
                 "workpiece_changes": [proof]}
        scene = Scene(2, 2, 4, source_start_kind="analysis_window", entities=[current, tool],
                      entity_event_candidates=[event])
        previous = Scene(1, 0, 2, source_end_kind="analysis_window", entities=[
            {"id": "earlier", "kind": "object", "label": "wood", "observations": [{"time": 1.8, "box": box}]},
        ])

        ok, image = cv2.imencode(".jpg", np.zeros((24, 24, 3), np.uint8))
        self.assertTrue(ok)

        def decode(_, scope, requests, *, width):
            return [(time, image.tobytes()) for time in (round(t + .000501, 3) for t in requests)
                    if scope.start <= time < scope.end]

        with (tempfile.TemporaryDirectory() as directory,
              patch("reachreel.media.evidence.sample_source_frames", side_effect=decode)):
            root = Path(directory)
            result = export_scene_evidence(root / "source.mp4", scene, root, previous_scene=previous)
            item, = (item for item in result if item["kind"] == "workpiece_change")
            self.assertEqual([frame["decoded_seconds"] for frame in item["frames"]], [.8, 2.8, 3.2])
            self.assertEqual(item["frames"][0]["entities"][0]["id"], "earlier")
            self.assertEqual(item["frames"][0]["entities"][0]["box"], box)
            self.assertEqual(item["action_status"], "review_only")
            self.assertTrue((root / item["image"]).is_file())
        self.assertFalse(any(group.kind == "workpiece_change" for group in _groups(scene)))
        previous.picture_changes = [{"kind": "picture_change", "time": 1.9}]
        self.assertFalse(any(group.kind == "workpiece_change" for group in _groups(scene, previous_scene=previous)))
        previous.picture_changes = []
        for picture_change in ([{"kind": "picture_change", "time": 2.1}],
                               [{"kind": "picture_change", "time": 2.6}], []):
            scene.picture_changes = picture_change
            current["continued_from"] = link if picture_change else {**link, "entity_id": "different"}
            self.assertFalse(any(group.kind == "workpiece_change" for group in _groups(scene, previous_scene=previous)))

    def test_workpiece_analysis_acquires_and_retains_local_witnesses_only_when_measured(self):
        times = (1.0, 2.0, 3.0)
        tool_box, board_box = (180, 210, 272, 365), (205, 220, 650, 800)
        images = {time: vlm._jpeg_data_uri(str(time).encode()) for time in times}
        scene = Scene(1, .5, 3.5)
        contact = {"time": 2., "tool_id": "tool", "affected_id": "board", "point": (228, 284)}
        extras = {time: (vlm._jpeg_data_uri(str(time).encode()), tool_box, board_box) for time in (1.7, 2.5)}
        change = (SurfaceChange(12, 30, 220, .1364, .02), (226, 274))

        for found in (False, True):
            entities = [
                {"id": name, "label": name, "observations": [{"time": time, "box": box} for time in times]}
                for name, box in (("tool", tool_box), ("board", board_box))
            ]
            event = {"start": times[0], "end": times[-1], "contact_observations": [contact]}
            with (
                patch.object(vlm, "_acquire_exposed_workpiece_frames", return_value=extras) as acquire,
                patch.object(vlm, "measure_contact_anchored_workpiece_change", return_value=change if found else None),
            ):
                vlm._measure_entity_workpiece_changes(
                    entities, [event], images.copy(), lambda data: (1, 1, data), scene=scene,
                    sample_frames=lambda *_: [], client=vlm.OllamaClient("http://localhost", "fake"),
                    crop_frame=lambda data, _box: data, language="en",
                )
            acquire.assert_called_once()
            self.assertEqual("workpiece_changes" in event, found)
            for entity in entities:
                self.assertEqual([row["time"] for row in entity["observations"]],
                                 [1., 1.7, 2., 2.5, 3.] if found else list(times))
            if found:
                proof, = event["workpiece_changes"]
                self.assertEqual([proof[field] for field in ("before", "contact_at", "changed_at", "retained_at")],
                                 [1.7, 2., 2.5, 3.])

    def test_workpiece_witness_selection_rechecks_a_partly_hidden_choice(self):
        scene = Scene(2, 0, 4)
        target_box = (205, 220, 650, 800)
        tool_box = (180, 210, 272, 365)
        anchor = vlm.SurfaceFrame((10, 10, b"anchor"), target_box, tool_box, (228, 284))
        photos = [(stamp, str(stamp).encode()) for stamp in (1.2, 1.8, 2.2, 2.8)]
        available = {1.8: .25, 1.2: .75, 2.2: .65}
        checked = []

        def locate(_, image, target, language):
            stamp = next(time for time, data in photos if image == vlm._jpeg_data_uri(data))
            checked.append((stamp, target))
            return target_box if target == "wood" else tool_box

        with (
            patch.object(vlm, "_workpiece_witness_view", return_value="preview"),
            patch.object(vlm, "_action_phase_sheet", return_value="sheet"),
            patch.object(vlm, "_review_images", return_value={"before": [2, 1], "after": [1, 2]}),
            patch.object(vlm, "_locate_visible_entity", side_effect=locate),
            patch.object(vlm, "workpiece_contact_visibility", side_effect=lambda _, view: available[float(view.frame[2])]),
        ):
            acquired = vlm._acquire_exposed_workpiece_frames(
                vlm.OllamaClient("http://localhost", "fake"), scene, 1., 2., 3., anchor,
                "pencil", "wood", {}, lambda *_: photos, lambda data, _box: data, "en",
                lambda data: (10, 10, data),
            )
        self.assertEqual(set(acquired), {1.2, 1.8, 2.2})
        self.assertEqual(checked, [
            (1.8, "wood"), (1.8, "pencil"), (1.2, "wood"), (1.2, "pencil"), (2.2, "wood"), (2.2, "pencil"),
        ])

    def test_contact_review_requires_the_named_pair_to_meet_at_the_reported_point(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        image = vlm._jpeg_data_uri(b"picture")
        pencil, board, idle_drill = (200, 435, 350, 575), (285, 345, 550, 885), (660, 0, 975, 590)
        with (
            patch.object(vlm, "_local_image", return_value=image) as crop,
            patch.object(vlm, "_review_images", side_effect=[
                {"state": "contact", "point": [667, 763], "evidence": "The tip meets the board."},
                {"state": "contact", "point": [900, 300], "evidence": "Unrelated overlap."},
                {"state": "uncertain", "point": [667, 763], "evidence": "The tip is hidden."},
            ]) as review,
        ):
            self.assertIsNone(vlm._review_contact_point(
                client, image, "idle drill", "board", idle_drill, board, "en", lambda *_: b"picture",
            ))
            review.assert_not_called()
            self.assertEqual(vlm._review_contact_point(
                client, image, "pencil", "board", pencil, board, "en", lambda *_: b"picture",
            ), (350, 576))
            self.assertEqual(crop.call_args.args[1], (220, 370, 415, 640))
            self.assertIsNone(vlm._review_contact_point(
                client, image, "pencil", "board", pencil, board, "en", lambda *_: b"picture",
            ))
            self.assertIsNone(vlm._review_contact_point(
                client, image, "pencil", "board", pencil, board, "en", lambda *_: b"picture",
            ))

    def test_single_frame_location_does_not_publish_action_prose(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        image = vlm._jpeg_data_uri(b"picture")
        box = (70, 100, 120, 300)
        with patch.object(client, "chat", return_value=json.dumps({
            "found": True, "box": list(box), "evidence": "The drill is spinning.",
        })):
            result = vlm._refine_tool_observation(client, image, "drill bit", box, "en", lambda *_: b"picture")
        self.assertEqual(result, {"box": box, "coarse_box": box, "method": "whole_frame"})

    def test_small_tool_relocation_needs_agreement_when_it_changes_the_source_box(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        before = (287, 530, 425, 670)
        replacement = (199, 437, 356, 575)
        image = vlm._jpeg_data_uri(b"picture")
        returned_crop = "data:image/jpeg;base64,cGljdHVyZQ=="
        with (
            patch.object(vlm, "_local_image", return_value=returned_crop),
            patch.object(vlm, "_locate_visible_entity", side_effect=[replacement, (240, 251, 664, 559)]),
        ):
            result = vlm._refine_tool_observation(client, image, "pencil", before, "en", lambda *_: b"picture")
        self.assertEqual(result["method"], "whole_frame_and_crop")
        self.assertEqual(result["coarse_box"], before)
        self.assertEqual(result["box"], replacement)
        with (
            patch.object(vlm, "_local_image", return_value=returned_crop),
            patch.object(vlm, "_locate_visible_entity", side_effect=[replacement, None]),
        ):
            self.assertIsNone(vlm._refine_tool_observation(client, image, "pencil", before, "en", lambda *_: b"picture"))
        with patch.object(vlm, "_locate_visible_entity", return_value=before) as review:
            result = vlm._refine_tool_observation(client, image, "pencil", before, "en", lambda *_: b"picture")
            self.assertEqual(result["method"], "whole_frame")
            review.assert_called_once()

    def test_scene_keeps_separate_entities_and_only_sourced_role_candidates(self):
        coarse = {"summary": "A person works beside a drill."}
        entities = {
            "entities": [
                {"id": 1, "label": "gloved hand", "kind": "person",
                 "observations": [{"frame": 1, "box": [30, 100, 200, 301]}]},
                {"id": 2, "label": "pencil", "kind": "object",
                 "observations": [{"frame": 1, "box": [102, 190, 277, 361]},
                                  {"frame": 2, "box": [102, 200, 277, 385]}]},
                {"id": 3, "label": "wood", "kind": "object",
                 "observations": [{"frame": 1, "box": [118, 351, 489, 600]},
                                  {"frame": 2, "box": [118, 351, 489, 600]}]},
                {"id": 4, "label": "drill", "kind": "object",
                 "observations": [{"frame": 3, "box": [400, 70, 700, 370]}]},
                {"id": 5, "label": "drill", "kind": "object",
                 "observations": [{"frame": 3, "box": [710, 70, 821, 370]}]},
                {"id": 6, "label": "unknown", "kind": "object",
                 "observations": [{"frame": 4, "box": [700, 70, 730, 370]}]},
                {"id": 7, "label": "pencil touching wood", "kind": "object",
                 "observations": [{"frame": 1, "box": [102, 190, 277, 361]},
                                  {"frame": 2, "box": [102, 200, 277, 385]}]},
            ],
            "events": [
                {"from_frame": 1, "to_frame": 2, "text": "The hand marks the wood with the pencil.",
                 "participants": [{"id": 1, "role": "actor"}, {"id": 7, "role": "tool"}, {"id": 3, "role": "affected"}]},
                {"from_frame": 1, "to_frame": 2, "text": "The drill makes a hole.",
                 "participants": [{"id": 4, "role": "tool"}, {"id": 3, "role": "affected"}]},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            frame = Path(directory) / "frame.jpg"
            frame.write_bytes(b"picture")
            scene = Scene(1, 5., 8., frames=[str(frame)] * 3, frame_times=[5.24, 6.34, 7.48])
            client = vlm.OllamaClient("http://localhost", "fake")
            localization = {"method": "whole_frame", "coarse_box": (102, 190, 277, 361),
                            "box": (109, 190, 280, 356)}
            with (
                patch.object(client, "chat", side_effect=[json.dumps(entities), json.dumps(coarse)]) as chat,
                patch.object(vlm, "_refine_tool_observation", side_effect=(localization, None)) as refine,
                patch.object(vlm, "_review_contact_point", return_value=(260, 354)) as contact,
            ):
                vlm._apply(scene, vlm.analyze_scene(
                    client, scene, entity_analysis=True, crop_frame=lambda *_: b"picture",
                ))
            self.assertIs(chat.call_args_list[0].kwargs["response_schema"], vlm._ENTITY_SCHEMA)
            self.assertEqual([call.args[2] for call in refine.call_args_list], ["pencil", "pencil"])
            contact.assert_called_once()
            self.assertEqual(contact.call_args.args[2:4], ("pencil", "wood"))
        self.assertEqual([entity["label"] for entity in scene.entities], ["gloved hand", "pencil", "wood", "drill", "drill"])
        self.assertNotEqual(scene.entities[3]["id"], scene.entities[4]["id"])
        self.assertEqual([row["time"] for row in scene.entities[1]["observations"]], [5.24, 6.34])
        self.assertEqual(scene.entities[1]["observations"][0]["localization"], localization)
        self.assertNotIn("localization", scene.entities[1]["observations"][1])
        candidate, = scene.entity_event_candidates
        self.assertEqual((candidate["start"], candidate["end"]), (5.24, 6.34))
        tool, = [part["entity_id"] for part in candidate["participants"] if part["role"] == "tool"]
        self.assertEqual(tool, scene.entities[1]["id"])
        self.assertEqual(candidate["contact_observations"], [
            {"time": 5.24, "tool_id": tool, "affected_id": scene.entities[2]["id"], "point": (260, 354)},
        ])
        self.assertEqual(scene.confirmed_actions, [])
        self.assertEqual(scene.actions, [])
