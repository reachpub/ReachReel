"""Cut confirmation requires independent relative motion and continuous identity."""
from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import cv2
import numpy as np

from reachreel.domain.cuts import CutClip, CutList
from reachreel.domain.models import NarrationSegment, Scene
from reachreel.engines import blade_geometry, vlm
from reachreel.engines.vlm import OllamaClient, analyze_scene
from reachreel.generation.script import (
    _fallback_segments,
    _fit_segments,
    _grounded_segments,
    _scene_facts,
    narration_action_witnesses,
)
from reachreel.pipeline.orchestrator import _load_segments
from reachreel.prompts import asserts_cut


class CutConfirmationTests(unittest.TestCase):
    def test_outline_measurement_becomes_a_boundary_only_after_cut_confirmation(self):
        food = (530, 440, 710, 720)
        blade = (360, 300, 640, 600)
        contact = {"before": 1.04, "after": 1.12, "evidence": "The interruption grows."}
        entry = blade_geometry.CutEntry(1.0, 1.24, food, food, blade, blade, 5, 25,
                                        (b"before", b"after"), contact)
        client = OllamaClient("http://localhost", "fake")
        scene = Scene(1, 0, 3)
        verdict = {"same_workpiece": True, "same_knife": True, "transition": "entry",
                   "evidence": "The blade advances into the same workpiece."}
        with patch.object(vlm, "_review_images", return_value=verdict):
            confirmed = vlm._review_cut_motion(client, scene, entry, 1, 2, "en", "vlm_cut_entry")
        self.assertEqual(confirmed["refinement"]["start"], contact)
        with patch.object(vlm, "_review_images", return_value={**verdict, "same_workpiece": False}):
            self.assertIsNone(vlm._review_cut_motion(client, scene, entry, 1, 2, "en", "vlm_cut_entry"))

    def test_model_does_not_repeat_a_request_for_a_missing_model(self):
        error = HTTPError("http://localhost/v1/chat/completions", 404, "Not Found", None,
                          io.BytesIO(b'{"error":{"message":"model not found"}}'))
        client = OllamaClient("http://localhost", "missing")
        with (
            patch.object(vlm.urllib.request, "urlopen", side_effect=error) as request,
            patch.object(vlm.time, "sleep") as sleep,
            self.assertRaisesRegex(vlm.OllamaError, "HTTP 404.*model not found"),
        ):
            client.chat([{"role": "user", "content": "Review these frames."}])
        request.assert_called_once()
        sleep.assert_not_called()

    def test_model_retries_a_closed_connection_and_truncated_response(self):
        response = io.BytesIO(b'{"choices":[{"message":{"content":"verified"}}]}')
        client = OllamaClient("http://localhost", "fake")
        with (
            patch.object(vlm.urllib.request, "urlopen",
                         side_effect=[RemoteDisconnected("closed"), IncompleteRead(b"partial"), response]) as opener,
            patch.object(vlm.time, "sleep"),
        ):
            result = client.chat([{"role": "user", "content": "Review these frames."}])
        self.assertEqual(result, "verified")
        self.assertEqual(opener.call_count, 3)

    def test_exhausted_separation_review_keeps_a_verified_ongoing_cut(self):
        box = (200, 300, 500, 600)
        fact = "The knife cuts into the held food."
        coarse = {"summary": fact, "actions": [{"from_frame": 1, "to_frame": 2, "text": fact}]}
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(coarse)}}]}).encode())
        verified = {
            "text": fact, "subject": "held workpiece", "start": 0.0, "end": .25, "from_frame": 1, "to_frame": 2,
            "start_censor": "left", "cut_evidence": {"before": 0.0, "after": .25, "workpiece_before": box,
                                                     "workpiece_after": box, "evidence": "Verified ongoing cut."},
        }
        client = OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            frame = Path(temporary) / "frame.jpg"
            frame.write_bytes(b"picture")
            scene = Scene(1, 0, 4, frames=[str(frame)] * 2, frame_times=[0.25, 3.75])
            with (
                patch.object(vlm.urllib.request, "urlopen", side_effect=[response, *[RemoteDisconnected("closed")] * 3]),
                patch.object(vlm.time, "sleep"),
                patch.object(vlm, "_confirm_cut", return_value=verified),
            ):
                result = analyze_scene(
                    client, scene, content_language="en", cut_completion="piece_separated",
                    sample_frames=lambda _, times: [(time, b"evidence") for time in times], decode_rgb=lambda _: None,
                )
        self.assertEqual(result["summary"], fact)
        action, = result["timed_actions"]
        self.assertEqual(action["start_censor"], "left")
        self.assertEqual(action["cut_evidence"]["after"], .25)
        self.assertNotIn("end", action.get("refinement", {}))
        self.assertEqual(result["review_failures"], 1)
        self.assertFalse(vlm._successful_result(result))

    def test_paraphrased_action_keeps_its_source_citation_through_reload_and_cut(self):
        fact = "The orange knife blade is set down and comes to rest."
        action = {"text": fact, "start": 2.628, "end": 3.337, "from_frame": 1, "to_frame": 2,
                  "placement_evidence": {"support": "board", "rest_confirmed_at": 3.462}}
        scene = Scene(1, 0, 6, actions=[fact], timed_actions=[action])
        segments = [NarrationSegment(1, [1], "The orange blade is put down and stays still."),
                    NarrationSegment(2, [1], "The cook slams down the blade.")]
        proposals = json.dumps([
            {"id": segment.id, "evidence": fact, "paraphrases": [{"claim": segment.text, "fact": fact}]}
            for segment in segments
        ])
        client = OllamaClient("http://localhost", "fake")
        verdicts = '[{"id":1,"supported":false},{"id":2,"supported":true}]'
        with patch.object(client, "chat", side_effect=[proposals, verdicts]) as chat:
            accepted, = _grounded_segments(client, segments, {1: scene}, "", "en")
        self.assertEqual(accepted.id, 1)
        self.assertEqual(chat.call_count, 2)
        self.assertIn('"claim": "The orange blade', chat.call_args_list[1].args[0][0]["content"])
        loaded, = _load_segments({"segments": [accepted.to_dict()]})
        claim = "the orange blade is put down and stays still"
        self.assertEqual(loaded.action_evidence["witnesses"], [{
            "claim": claim, "scene_id": 1, "fact": fact, "start": 2.628, "end": 3.462, "relation": "paraphrase",
        }])
        self.assertEqual(narration_action_witnesses(loaded, {1: scene}), {claim: [(1, action)]})
        retained, _ = CutList([CutClip(1, 0, 3.44), CutClip(2, 3.5, 6)], 6).project_scenes([scene])
        self.assertEqual(narration_action_witnesses(loaded, {1: retained[0]}), {claim: []})

    def test_paraphrased_cut_needs_a_confirmed_cut_in_the_linked_scene(self):
        fact = "The knife cuts into the held food."
        text = "The blade cuts into the food being held."
        confirmed = {"text": fact, "start": 2.0, "end": 2.4, "from_frame": 1, "to_frame": 2,
                     "onset": "blade_contact", "cut_evidence": {"before": 2.0, "after": 2.4}}
        placement = {"text": "The knife is set down.", "start": 5., "end": 5.2, "from_frame": 1, "to_frame": 2,
                     "placement_evidence": {"support": "board", "rest_confirmed_at": 5.3}}
        scenes = {1: Scene(1, 0, 5, timed_actions=[confirmed]), 2: Scene(2, 5, 9, timed_actions=[placement])}
        segments = [NarrationSegment(1, [1], text), NarrationSegment(2, [2], text)]
        replies = json.dumps([{"id": seg.id, "paraphrases": [{"claim": text, "fact": fact}]} for seg in segments])
        client = OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", side_effect=[replies, '[{"id":1,"supported":true}]']) as chat:
            accepted, = _grounded_segments(client, segments, scenes, text, "en")
        self.assertEqual(accepted.id, 1)
        self.assertNotIn('"id": 2', chat.call_args_list[0].args[0][0]["content"])
        self.assertEqual(list(narration_action_witnesses(accepted, scenes).values()), [[(1, confirmed)]])

    def test_merged_window_analyzes_each_shot_and_uses_parent_frame_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{i}.jpg" for i in range(9)]
            for i, frame in enumerate(frames):
                frame.write_bytes(bytes([i]))
            scene = Scene(
                1, 0, 5, frames=list(map(str, frames)),
                frame_times=[.2, .8, 1.2, 1.6, 2.2, 2.6, 3.4, 4.1, 4.7],
                picture_changes=[
                    {"time": 1.0, "kind": "picture_change"},
                    {"time": 2.4, "kind": "dissolve", "start": 2.0, "end": 3.0},
                    {"time": 4.2, "kind": "flash"},
                ],
            )
            client = OllamaClient("http://localhost", "fake")
            views = [("The hand raises a cup.", "cup"), ("The hand opens a book.", "book"),
                     ("The hand lifts a towel.", "towel")]
            replies = [json.dumps({
                "summary": label,
                "actions": [{"from_frame": 1, "to_frame": 2, "text": label, "subject": target}],
            }) for label, target in views]

            def confirm_motion(_client, shot, action, sampler, _language, **_options):
                samples = sampler(shot, [action["start"], action["end"]])
                action["motion_evidence"] = {"before": samples[0][0], "after": samples[1][0]}

            def sample(shot, times):
                self.assertTrue(all(shot.start <= time < shot.end for time in times))
                return [(time, b"evidence") for time in times]

            with (
                patch.object(client, "chat", side_effect=replies) as chat,
                patch.object(vlm, "_subject_visibility", side_effect=[{
                    "target": target, "anchor_frame": 1, "observations": [
                        {"frame": i, "time": time, "state": "visible"} for i, time in enumerate(times, start=1)
                    ],
                } for (_, target), times in zip(views, ((.2, .8), (1.2, 1.6), (3.4, 4.1)), strict=True)]),
                patch.object(vlm, "_refine_action", side_effect=confirm_motion) as refine,
            ):
                result = analyze_scene(client, scene, content_language="en", sample_frames=sample)

        self.assertEqual(chat.call_count, 3)
        self.assertEqual(result["summary"], views[2][0])
        self.assertEqual(result["details"], [views[0][0], views[1][0]])
        self.assertEqual([(call.args[1].start, call.args[1].end) for call in refine.call_args_list],
                         [(0, 1), (1, 2), (3, 5)])
        labels_by_shot = [[row["text"] for row in call.args[0][0]["content"] if row["type"] == "text"][:-1]
                          for call in chat.call_args_list]
        self.assertEqual(labels_by_shot, [
            ["Frame 1 (0.200s)", "Frame 2 (0.800s)"],
            ["Frame 1 (1.200s)", "Frame 2 (1.600s)"],
            ["Frame 1 (3.400s)", "Frame 2 (4.100s)", "Frame 3 (4.700s)"],
        ])
        self.assertEqual([(item["from_frame"], item["to_frame"]) for item in result["timed_actions"]],
                         [(1, 2), (3, 4), (7, 8)])
        self.assertNotIn("visibility", result)
        self.assertEqual([(item["start"], item["end"], item["visibility"]["anchor_frame"],
                           item["visibility"]["observations"][1]["frame"]) for item in result["shot_visibility"]],
                         [(0, 1, 1, 2), (1, 2, 3, 4), (3, 5, 7, 8)])
        vlm._apply(scene, result)
        self.assertEqual([action["text"] for action in scene.confirmed_actions], [label for label, _ in views])

    def test_saved_action_witness_cannot_cross_an_edit_including_its_refinement(self):
        first = {"text": "The hand lifts the cup.", "start": .2, "end": .8, "from_frame": 1, "to_frame": 2,
                 "motion_evidence": {"before": .2, "after": .8}}
        crossing = {**first, "text": "The hand lowers the cup.",
                    "refinement": {"end": {"before": .9, "after": 1.0, "evidence": "Changes."}}}
        second = {**first, "start": 1.0, "end": 1.6, "motion_evidence": {"before": 1.0, "after": 1.6}}
        blend = {**first, "start": 2.0, "end": 2.8, "motion_evidence": {"before": 2.0, "after": 2.8}}
        scene = Scene(1, 0, 4, timed_actions=[first, crossing, second, blend], picture_changes=[
            {"time": .5, "kind": "continuous_camera_motion"}, {"time": 1.0, "kind": "picture_change"},
            {"time": 2.5, "kind": "dissolve", "start": 2.2, "end": 2.8},
        ])
        scene.summary = crossing["text"]
        self.assertEqual(scene.confirmed_actions, [first, second])
        self.assertNotIn(scene.summary, _scene_facts([1], {1: scene}))

    def test_unavailable_shot_does_not_replace_other_shot_facts(self):
        scene = Scene(1, 0, 2, picture_changes=[{"time": 1.0, "kind": "picture_change"}])
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / "incoming.jpg"
            frame.write_bytes(b"frame")
            scene.frames, scene.frame_times = [str(frame)], [1.4]
            client = OllamaClient("http://localhost", "fake")
            with patch.object(client, "chat", return_value='{"summary": "A cup rests on the table."}'):
                result = analyze_scene(client, scene, content_language="en")
        self.assertEqual(result["summary"], "A cup rests on the table.")
        self.assertEqual(result["quality"]["code"], "vlm.partial_shots")
        self.assertEqual(result["quality"]["params"]["shots"], [{"start": 0, "end": 1, "code": "vlm.no_frames"}])
        self.assertFalse(vlm._successful_result(result))

    def test_scene_keeps_an_ongoing_cut_with_a_censored_start_and_independent_completion(self):
        box = (200, 310, 540, 660)
        entry = blade_geometry.CutEntry(0.0, .25, box, box, box, box, .3, 15, (b"before", b"after"))
        coarse = {
            "summary": "The cook cuts the held food.",
            "actions": [{"from_frame": 1, "to_frame": 3, "text": "The cook cuts the held food."}],
        }
        seed = {"workpiece_box": list(box), "blade_box": list(box), "edge_point": [400, 500],
                "interaction": "cutting"}
        review = {"same_workpiece": True, "same_knife": True, "transition": "ongoing",
                  "evidence": "The blade saws through the same held food in both pictures."}
        end = {"before": 5.71, "after": 5.75, "evidence": "A slice moves away from the held food."}
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.jpg" for i in range(3)]
            for i, path in enumerate(paths):
                path.write_bytes(bytes([i]))
            scene = Scene(1, 0, 7, frames=list(map(str, paths)), frame_times=[.25, 2.5, 6.75])
            client = OllamaClient("http://localhost", "fake")
            with (
                patch.object(client, "chat", side_effect=map(json.dumps, (coarse, seed, seed, review))),
                patch("reachreel.engines.vlm.measure_cut_entry", side_effect=[None, entry]),
                patch("reachreel.engines.vlm._review_piece_separation", return_value=end) as check,
            ):
                result = analyze_scene(client, scene, content_language="en", cut_completion="piece_separated",
                                       sample_frames=lambda _, __: [], decode_rgb=lambda _: (1, 1, b"rgb"))
        action, = result["timed_actions"]
        self.assertEqual(action["start_censor"], "left")
        self.assertEqual(action["refinement"], {"end": end})
        self.assertEqual(action["end"], 5.75)
        check.assert_called_once()

    def test_ongoing_cut_requires_an_edge_already_in_the_workpiece_at_the_first_frame(self):
        rng = np.random.default_rng(209)
        board = rng.integers(45, 235, (160, 240), dtype=np.uint8)
        blade = rng.integers(45, 235, (38, 60), dtype=np.uint8)
        food = rng.integers(45, 235, (43, 50), dtype=np.uint8)

        def frames(relative_shift):
            output = []
            for index in range(7):
                gray = board.copy()
                gray[77:120, 140:190] = food
                left = 96 - round((6 - index) * relative_shift / 6)
                gray[45:83, left:left + 60] = blade
                gray = np.roll(gray, shift=index - 6, axis=1)
                rgb = np.repeat(gray[..., None], 3, axis=2)
                output.append((index * .04, (240, 160, rgb.tobytes())))
            return output

        food_box = (583, 481, 792, 750)
        blade_box = (400, 281, 650, 519)
        tip = (638, 506)
        moving = frames(9)
        self.assertIsNone(blade_geometry.measure_cut_entry(moving, food_box, blade_box, tip))
        ongoing = blade_geometry.measure_cut_entry(moving, food_box, blade_box, tip, ongoing_since=0.0)
        self.assertIsNotNone(ongoing)
        self.assertEqual(ongoing.before, 0.0)
        self.assertIsNone(blade_geometry.measure_cut_entry(frames(0), food_box, blade_box, tip, ongoing_since=0.0))

    def test_left_censored_separation_search_reaches_late_frames_but_stops_at_the_next_cut(self):
        scene = Scene(1, 0, 7)
        action = {"subject": "held workpiece", "start_censor": "left"}
        contact = {"before": 0.0, "after": .25, "evidence": "Verified ongoing cut."}
        requests = []

        def sample(_, times):
            requests.append(times)
            return [(t, f"frame {t}".encode()) for t in times]

        def review(client, views, prompt, schema):
            times = requests[-1]
            if schema is vlm._PIECE_RELEASE_SCHEMA:
                payload = views[1]["image_url"]["url"].split(",", 1)[1]
                timestamp = float(base64.b64decode(payload).decode().split()[1])
                return {"state": "detached" if timestamp >= 5.9 else "attached",
                        "evidence": "The raised slice is separately supported."}
            index = next(i for i, t in enumerate(times, 1) if t >= 5.6)
            states = ["attached" if t < 5.6 else "detached" for t in times]
            if index >= 3:
                states[index - 2] = "uncertain"
            return {"states": states, "gap_frame": index, "motion_frame": index,
                    "evidence": "A slice moves free of the held food."}

        with patch.object(vlm, "_review_images", side_effect=review):
            boundary = vlm._review_piece_separation(
                OllamaClient("http://localhost", "fake"), scene, action, contact,
                sample, [], None, None, "en", latest=6.6,
            )
        self.assertGreater(requests[0][-1], 6.0)
        self.assertTrue(all(t < 6.6 for batch in requests for t in batch))
        self.assertLess(boundary["before"], 5.9)
        self.assertGreaterEqual(boundary["after"], 5.9)

    def test_a_sparse_release_window_covers_both_the_gap_and_the_motion_witness(self):
        response = {"states": ["attached", "attached", "detached", "detached"],
                    "gap_frame": 3, "motion_frame": 4}
        self.assertEqual(vlm._ongoing_piece_indices(response, 4), (2, 4))

    def test_fallback_clearance_keeps_verified_entry_and_cannot_borrow_the_next_cut(self):
        source = {1: (.25, ""), 2: (1.0, ""), 3: (2., ""), 4: (3., "")}
        box = (200, 300, 500, 600)
        start = {"before": .6, "after": .68, "evidence": "Verified penetration."}
        initial = {
            "text": "The knife cuts into the held food.", "subject": "held workpiece",
            "start": .6, "end": .68, "from_frame": 1, "to_frame": 2,
            "completion": "blade_clear", "refinement": {"start": start},
            "cut_evidence": {"before": .6, "after": .68, "workpiece_after": box, "evidence": "Verified."},
        }
        for end, accepted in ((1.4, True), (2.2, False)):
            with self.subTest(end=end):
                action = {**initial, "refinement": {"start": start}}
                actions = [action, {"start": 2.0}]

                def reply(_, __, candidate, *args, boundary=end, **kwargs):
                    candidate["refinement"] = {
                        "end": {"before": boundary - .04, "after": boundary, "evidence": "Visible gap."},
                    }

                with patch.object(vlm, "_refine_action", side_effect=reply):
                    vlm._complete_confirmed_cuts(
                        OllamaClient("http://localhost", "fake"), Scene(1, 0, 4), actions, source,
                        [(.6, box), (1.9, box)], lambda *_: [], None, lambda _: None, "en",
                    )
                self.assertEqual(action["refinement"]["start"], start)
                self.assertEqual("end" in action["refinement"], accepted)

    def test_piece_completion_uses_the_verified_entry_and_records_the_later_boundary(self):
        box = (200, 310, 540, 660)
        entry = blade_geometry.CutEntry(.7, .84, box, box, box, box, .3, 22, (b"before", b"after"))
        coarse = {
            "summary": "The cook cuts the held food.",
            "actions": [{"from_frame": 1, "to_frame": 3, "text": "The cook cuts the held food.",
                         "completion": "piece_separated"}],
        }
        seed = {"workpiece_box": list(box), "blade_box": list(box), "edge_point": [400, 500],
                "interaction": "cutting"}
        review = {"same_workpiece": True, "same_knife": True, "transition": "entry",
                  "evidence": "The knife advances into the held food."}
        separation = {"before": 1.46, "after": 1.502, "evidence": "A gap opens and the piece moves independently."}
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.jpg" for i in range(3)]
            for i, path in enumerate(paths):
                path.write_bytes(bytes([i]))
            scene = Scene(1, 0, 3, frames=list(map(str, paths)), frame_times=[.25, 1.21, 2.085])
            client = OllamaClient("http://localhost", "fake")
            with (
                patch.object(client, "chat", side_effect=map(json.dumps, (coarse, seed, review))),
                patch("reachreel.engines.vlm.measure_cut_entry", return_value=entry),
                patch("reachreel.engines.vlm._review_piece_separation", return_value=separation) as check,
                patch("reachreel.engines.vlm._scan_cut_passes", return_value=[]) as clearance,
            ):
                result = analyze_scene(client, scene, content_language="en", cut_completion="auto",
                                       sample_frames=lambda _, __: [], decode_rgb=lambda _: (1, 1, b"rgb"))
        clearance.assert_not_called()
        action, = result["timed_actions"]
        self.assertEqual(check.call_args.args[3]["after"], .84)
        self.assertEqual(action["refinement"]["end"], separation)
        self.assertEqual(action["end"], 1.502)
        self.assertEqual(action["to_frame"], 3)

    def test_separates_reentry_only_after_observed_clearance(self):
        depths = [0.01, .21, .30, .02, -.02, -.09, -.14, -.11, -.03, .03, .28, .27, .03, -.09, -.14]
        samples = [(round(index * .04, 2), depth) for index, depth in enumerate(depths)]
        passes = blade_geometry.cut_pass_windows(samples)
        self.assertEqual(
            [(stroke.entry, stroke.peak, stroke.exit) for stroke in passes],
            [(None, .08, (.16, .20)), ((.32, .36), .40, (.48, .52))],
        )
        obscured = [(time, None if 0.20 <= time <= 0.32 else depth) for time, depth in samples]
        passes = blade_geometry.cut_pass_windows(obscured)
        self.assertEqual([(stroke.entry, stroke.exit) for stroke in passes], [(None, None)])
        isolated = [(time, None if time == .04 else depth) for time, depth in samples]
        passes = blade_geometry.cut_pass_windows(isolated)
        self.assertEqual(len(passes), 2)
        self.assertEqual(passes[0].exit, (.16, .20))

    def test_one_apparent_gap_does_not_split_a_continuing_stroke(self):
        depths = [.04, .25, .30, -.09, .10, .30, .20, -.09, -.14]
        samples = [(round(index * .04, 2), depth) for index, depth in enumerate(depths)]
        passes = blade_geometry.cut_pass_windows(samples)
        self.assertEqual([(stroke.entry, stroke.exit) for stroke in passes], [(None, (.24, .28))])

    def test_each_pass_requires_its_own_sustained_clearance(self):
        depths = [.04, .25, .30, -.09, -.14, -.12, .02, .30, .25, -.36, -.02, -.22, -.35]
        samples = [(round(index * .04, 2), depth) for index, depth in enumerate(depths)]
        passes = blade_geometry.cut_pass_windows(samples)
        self.assertEqual(
            [(stroke.entry, stroke.exit) for stroke in passes],
            [(None, (.08, .12)), ((.20, .24), (.40, .44))],
        )

    def test_faint_gap_in_blade_appearance_does_not_hide_its_distal_edge(self):
        shape = (150, 150)
        reference = np.full((*shape, 3), (170, 65, 110), np.float32)
        food = np.zeros(shape, np.uint8)
        food[91:136, 91:136] = 1
        distance = cv2.distanceTransform(food, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - food, cv2.DIST_L2, 5)
        axis = np.array([.5, .5]) ** .5
        sample = reference.copy()
        cv2.line(sample, (12, 12), (68, 68), (90, 85, 85), 6)
        cv2.line(sample, (77, 77), (95, 95), (109, 100, 101), 2)
        cv2.line(sample, (93, 32), (132, 71), (90, 85, 85), 2)
        depth, _ = blade_geometry._blade_component(sample, reference, distance, np.array([114, 114]), axis, 70)
        self.assertGreater(depth, -0.065)
        sample = reference.copy()
        cv2.line(sample, (12, 12), (68, 68), (90, 85, 85), 6)
        cv2.line(sample, (93, 32), (132, 71), (90, 85, 85), 2)
        depth, _ = blade_geometry._blade_component(sample, reference, distance, np.array([114, 114]), axis, 70)
        self.assertLess(depth, -0.065)

    def test_one_coarse_cut_writes_two_actions_with_independent_boundaries(self):
        box = (200, 300, 500, 600)

        def measured(window, before, after):
            return blade_geometry.MeasuredCutPass(
                window, blade_geometry.CutEntry(before, after, box, box, box, box, 0, 20, (b"before", b"after")),
            )

        passes = [
            measured(blade_geometry.CutPassWindow(None, 0.0, .5, .95, (.95, 1.0)), 0, .5),
            measured(blade_geometry.CutPassWindow((1.2, 1.25), 1.2, 1.6, 2.19, (2.19, 2.23)), 1.2, 1.6),
        ]
        coarse = {
            "summary": "The person cuts the food.",
            "actions": [{"from_frame": 1, "to_frame": 3, "text": "The person cuts the food."}],
        }
        seed = {"workpiece_box": list(box), "blade_box": list(box), "edge_point": [200, 300],
                "interaction": "cutting"}
        review = {"same_workpiece": True, "same_knife": True, "transition": "entry",
                  "evidence": "The blade penetrates the held food."}
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.jpg" for i in range(3)]
            for i, path in enumerate(paths):
                path.write_bytes(bytes([i]))
            scene = Scene(1, 0, 2.6, frames=list(map(str, paths)), frame_times=[.25, 1.3, 2.4])
            client = OllamaClient("http://localhost", "fake")
            with (
                patch.object(client, "chat", return_value=json.dumps(coarse)),
                patch("reachreel.engines.vlm._review_images", side_effect=[seed, review, review]),
                patch("reachreel.engines.vlm.measure_cut_passes", return_value=passes),
            ):
                result = analyze_scene(client, scene, content_language="en", cut_completion="blade_clear",
                                       sample_frames=lambda _, __: [], decode_rgb=lambda _: None)
        first, second = result["timed_actions"]
        self.assertEqual(first["start_censor"], "left")
        self.assertNotIn("start", first["refinement"])
        self.assertEqual(first["refinement"]["end"]["after"], 1.0)
        self.assertEqual(second["refinement"]["start"]["after"], 1.25)
        self.assertEqual(second["refinement"]["end"]["after"], 2.23)
        self.assertLess(first["end"], second["start"])

    def test_dense_cut_does_not_disable_an_uncovered_coarse_anchor(self):
        box = (200, 300, 500, 600)
        description = "The blade cuts the held food."
        coarse = {"summary": description, "actions": [
            {"text": description, "from_frame": 1, "to_frame": 2},
            {"text": description, "from_frame": 4, "to_frame": 5},
        ]}

        def verified(first, last, start, end):
            return {"text": description, "subject": "held food", "start": start, "end": end,
                    "from_frame": first, "to_frame": last, "onset": "blade_contact",
                    "cut_evidence": {"before": start, "after": end, "workpiece_before": box,
                                     "workpiece_after": box, "evidence": description}}

        first = verified(1, 2, .2, .85)
        later = verified(3, 4, 1.95, 2.20)
        client = OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            frames = [Path(temporary) / f"{index}.jpg" for index in range(5)]
            for index, path in enumerate(frames):
                path.write_bytes(bytes([index]))
            scene = Scene(1, 0, 3, frames=list(map(str, frames)), frame_times=[.2, .5, 1.35, 2.20, 2.5])
            with (
                patch.object(client, "chat", return_value=json.dumps(coarse)),
                patch.object(vlm, "_scan_cut_passes", return_value=[first]),
                patch.object(vlm, "_confirm_cut", return_value=later) as local_review,
            ):
                result = analyze_scene(client, scene, content_language="en", cut_completion="blade_clear",
                                       sample_frames=lambda *_: [], decode_rgb=lambda _: None)
        self.assertEqual(result["timed_actions"], [first, later])
        local_review.assert_called_once()
        self.assertEqual(local_review.call_args.args[3], 4)

    def test_a_measured_pass_does_not_disable_reseeding_elsewhere_in_the_same_window(self):
        box = (200, 300, 500, 600)
        scene = Scene(1, 0, 3)
        evidence = {1: (.2, "first"), 2: (1.4, "middle"), 3: (2.7, "last")}
        source = {"start": .2, "end": 2.7, "from_frame": 1, "to_frame": 3}
        motion = blade_geometry.CutEntry(.3, .5, box, box, box, box, 0, 20, (b"before", b"after"))
        measured = blade_geometry.MeasuredCutPass(
            blade_geometry.CutPassWindow((.3, .34), .3, .5, .95, (.95, 1.0)), motion,
        )
        covered = blade_geometry.CutMotionWindow(.42, .61, .5, 16.)
        separate = blade_geometry.CutMotionWindow(1.8, 2.17, 2., 9.)
        accepted = {"start": .3, "end": .5, "cut_evidence": {}}
        client = OllamaClient("http://localhost", "fake")

        def retain(_, __, ___, window, *args):
            return {"start": window.start, "end": window.end, "cut_review": {"peak": window.peak}}

        for move in (None, accepted):
            with (
                self.subTest(first_accepted=move is not None),
                patch.object(vlm, "_cut_seed", return_value=(box, box, (400, 500), True)),
                patch.object(vlm, "measure_cut_passes", return_value=[measured]),
                patch.object(vlm, "cut_motion_windows", return_value=[covered, separate]),
                patch.object(vlm, "_review_cut_motion", return_value=move),
                patch.object(vlm, "_reseed_cut_window", side_effect=retain) as reseed,
            ):
                result = vlm._scan_cut_passes(client, scene, evidence, [source], "en",
                                              lambda *_: [(window.peak, b"image") for window in (covered, separate)],
                                              lambda _: (1, 1, b"rgb"))
            self.assertIn(retain(None, None, None, separate), result)
            self.assertEqual([call.args[3] for call in reseed.call_args_list],
                             [covered, separate] if move is None else [separate])

    def test_cut_claims_distinguish_an_event_from_an_existing_slice(self):
        claims = (
            "The person uses a knife to cut the scallop.",
            "A hand uses a knife to dice cucumber on a wooden cutting board.",
            "A hand uses a knife to chop green cucumber strips on a wooden cutting board.",
            "The cook diced the cucumber.",
            "\u5200\u5203\u5207\u5165\u624b\u6276\u7684\u98df\u6750\u3002",
            "\u753b\u9762\u4e2d\u7684\u4eba\u628a\u9ec4\u74dc\u5207\u4e01\u3002",
        )
        for claim in claims:
            with self.subTest(claim=claim):
                self.assertTrue(asserts_cut(claim))
        descriptions = (
            "A slice of bread rests on the cutting board.",
            "Diced cucumber pieces stick to a knife above the board.",
            "A knife is held over already chopped pieces.",
            "\u5207\u597d\u7684\u9762\u5305\u653e\u5728\u7827\u677f\u4e0a\u3002",
        )
        for description in descriptions:
            with self.subTest(description=description):
                self.assertFalse(asserts_cut(description))

    def test_single_image_cannot_confirm_a_new_cut_in_an_articleless_claim(self):
        claim = "A hand uses a knife to chop green cucumber strips on a wooden cutting board."
        client = OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "frame.jpg"
            image.write_bytes(b"sample")
            scene = Scene(1, 0, .333, frames=[str(image)], frame_times=[.167])
            with patch.object(client, "chat", return_value=json.dumps({"summary": claim, "narration_hint": claim})):
                result = analyze_scene(client, scene, content_language="en")
        self.assertEqual(result["summary"], "A work surface is visible.")
        self.assertEqual(result["narration_hint"], "")
        self.assertEqual(result["timed_actions"], [])

    def test_reseed_without_contact_retains_a_review_without_narration_facts(self):
        review = {"text": "Review local tool motion.", "start": .333, "end": .567, "from_frame": 1, "to_frame": 2,
                  "cut_review": {"peak": .533, "residual": 8.0}}
        claims = {"summary": "The cook cuts the cucumber.", "actions": [
            {"text": "The cook cuts the cucumber.", "from_frame": 1, "to_frame": 3},
        ]}
        client = OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            frames = [Path(temporary) / f"{index}.jpg" for index in range(3)]
            for index, path in enumerate(frames):
                path.write_bytes(bytes([index]))
            scene = Scene(1, 0, 4, frames=list(map(str, frames)), frame_times=[.25, 2., 3.75])
            with (
                patch.object(client, "chat", return_value=json.dumps(claims)),
                patch.object(vlm, "_scan_cut_passes", return_value=[review]),
                patch.object(vlm, "_confirm_cut", return_value=None),
                patch.object(vlm, "_confirm_contour_cut", return_value=None),
            ):
                result = analyze_scene(client, scene, content_language="en", sample_frames=lambda *_: [],
                                       decode_rgb=lambda _: None)
        self.assertEqual(result["timed_actions"], [review])
        self.assertEqual(result["actions"], [])
        self.assertFalse(asserts_cut(result["summary"]))
        scene.timed_actions = result["timed_actions"]
        kept, _ = CutList([CutClip(1, .25, 1.)], 4.).project_scenes([scene])
        self.assertEqual(kept[0].timed_actions, [review])
        self.assertEqual(kept[0].actions, [])
        self.assertEqual(kept[0].confirmed_actions, [])
        self.assertNotIn(review["text"], _scene_facts([1], {1: kept[0]}))

    def test_analysis_requires_motion_entry_and_both_identities(self):
        box = (300, 400, 500, 600)
        entry = blade_geometry.CutEntry(1.8, 2.0, box, box, box, box, 1.0, 10.0, (b"before", b"after"))
        claims = {
            "summary": "The knife is cutting the food.",
            "narration_hint": "The knife cuts the food.",
            "details": ["The cook uses the knife to cut the food.", "A cutting board is visible."],
            "actions": [{"from_frame": 1, "to_frame": 2, "text": "The cook uses the knife to cut the food."}],
        }
        seed = {
            "workpiece_box": list(box), "blade_box": list(box), "edge_point": [400, 500],
            "interaction": "cutting", "evidence": "The blade is within the food.",
        }
        client = OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{i}.jpg" for i in range(2)]
            for i, frame in enumerate(frames):
                frame.write_bytes(bytes([i]))
            for motion, workpiece, knife, transition, confirmed in (
                (None, True, True, "entry", False),
                (entry, True, True, "approach", False),
                (entry, True, True, "withdrawal", False),
                (entry, False, True, "entry", False),
                (entry, True, False, "entry", False),
                (entry, True, True, "entry", True),
            ):
                with self.subTest(motion=motion is not None, workpiece=workpiece, knife=knife, transition=transition):
                    review = {
                        "same_workpiece": workpiece, "same_knife": knife,
                        "transition": transition, "evidence": "The blade enters the held food.",
                    }
                    scene = Scene(1, 0, 4, frames=list(map(str, frames)), frame_times=[1.0, 2.0])
                    with (
                        patch.object(client, "chat", side_effect=map(json.dumps, (claims, seed, review))) as chat,
                        patch("reachreel.engines.vlm.measure_cut_entry", return_value=motion),
                    ):
                        result = analyze_scene(
                            client, scene, content_language="en", sample_frames=lambda _, __: [],
                            decode_rgb=lambda _: (1, 1, b"rgb"), cut_completion="piece_separated",
                        )
                    self.assertEqual(chat.call_count, 3 if motion is not None else 2)
                    self.assertEqual(bool(result["timed_actions"]), confirmed)
                    self.assertEqual(asserts_cut(result["summary"]), confirmed)
                    self.assertEqual(result["details"], ["A cutting board is visible."])
                    self.assertEqual(result["narration_hint"], "")
                    if confirmed:
                        action = result["timed_actions"][0]
                        self.assertEqual(action["onset"], "blade_contact")
                        self.assertEqual(action["completion"], "piece_separated")
                        self.assertNotIn("refinement", action)
                        self.assertEqual(action["cut_evidence"]["workpiece_after"], box)
                        self.assertEqual(result["visibility"]["anchor_frame"], 2)
                        scene.summary = claims["summary"]
                        scene.timed_actions = [action]
                        unsupported = "The cook uses the knife to cut the tomato."
                        facts = _scene_facts([1], {1: scene})
                        self.assertEqual(facts, [action["text"]])
                        with patch.object(client, "chat", return_value=json.dumps([
                            {"id": 1, "evidence": [unsupported]},
                            {"id": 2, "evidence": [action["text"]]},
                        ])):
                            narrated = _grounded_segments(
                                client, [NarrationSegment(1, [1], unsupported), NarrationSegment(2, [1], action["text"])],
                                {1: scene}, unsupported, "en",
                            )
                        self.assertEqual([segment.text for segment in narrated], [action["text"]])

    def test_unconfirmed_cut_cannot_become_a_narration_fact_even_in_the_brief(self):
        assertion = "A hand uses a knife to chop green cucumber strips on a wooden cutting board."
        scene = Scene(1, 0, 4, summary=assertion, details=["The food rests on a cutting board."])
        facts = _scene_facts([1], {1: scene})
        self.assertNotIn(assertion, facts)
        self.assertIn("The food rests on a cutting board.", facts)
        self.assertTrue(all(segment.text != assertion for segment in _fallback_segments([scene], "en")))
        with patch.object(OllamaClient, "chat", return_value=json.dumps([{"id": 1, "evidence": [assertion]}])):
            result = _grounded_segments(
                OllamaClient("http://localhost", "fake"), [NarrationSegment(1, [1], assertion)],
                {1: scene}, assertion, "en",
            )
        self.assertEqual(result, [])

    def test_short_fallback_keeps_one_observed_fact_that_fits(self):
        scene = Scene(
            1, 0, 5, summary="A person wearing a pink jacket prepares a loaf of bread on a kitchen counter.",
            details=["The knife cuts the bread.", "The loaf has a braided top.", "A plate is visible."],
        )
        fitted = _fit_segments(
            _fallback_segments([scene], "en"), {1: scene}, duration=5, cps=12, target_chars=70,
            start_offset=0, tail_padding=0, min_gap_seconds=0, one_per_scene=True,
        )
        self.assertEqual([segment.text for segment in fitted], ["The loaf has a braided top."])

    def test_camera_travel_does_not_turn_a_resting_knife_into_a_cut(self):
        track = blade_geometry.measure_cut_entry
        rng = np.random.default_rng(142)
        texture = rng.integers(45, 235, (160, 240), dtype=np.uint8)
        blade = rng.integers(45, 235, (38, 50), dtype=np.uint8)
        food = rng.integers(45, 235, (43, 50), dtype=np.uint8)

        def record(moving):
            frames = []
            for i in range(7):
                gray = texture.copy()
                gray[77:120, 140:190] = food
                left = 96 - (6 - i) * 4 if moving else 96
                gray[45:83, left:left + 50] = blade
                gray = np.roll(gray, shift=i - 6, axis=1)
                rgb = np.repeat(gray[..., None], 3, axis=2)
                frames.append((i * 0.04, (240, 160, rgb.tobytes())))
            return frames

        food_box = (583, 481, 792, 750)
        blade_box = (400, 281, 608, 519)
        edge = (604, 506)
        self.assertIsNone(track(record(False), food_box, blade_box, edge))
        self.assertIsNotNone(track(record(True), food_box, blade_box, edge))
        self.assertIsNone(track(record(True), food_box, (379, 270, 821, 787), edge))
