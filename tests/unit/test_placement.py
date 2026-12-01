"""Test evidence for supported placements and rejected interactions."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from reachreel.domain.cuts import build_keep_cuts
from reachreel.domain.models import NarrationSegment, Scene
from reachreel.engines import placement as placement_engine
from reachreel.engines import vlm
from reachreel.engines.placement import LiftWindow, PlacementWindow, measure_lift, measure_placement
from reachreel.generation.script import _grounded_segments, _scene_facts, narration_witness_ranges
from reachreel.media.evidence import _groups, export_scene_evidence
from reachreel.pipeline.narration_timing import narration_clause_windows


class PlacementTests(unittest.TestCase):
    def test_analyze_final_prose_requires_evidence_for_a_specific_interaction(self):
        with tempfile.TemporaryDirectory() as directory:
            raw_frame = Path(directory) / "frame.jpg"
            raw_frame.write_bytes(b"frame")
            scene = Scene(1, 0., 5., frames=[str(raw_frame)], frame_times=[1.])
            unsupported = "The person places the red cup on the tray."
            lifting = "The hand lifts the red cup from the tray."
            confirmed = "The white cup is set down and comes to rest."
            static = "A red cup sits on the tray."
            first = {"text": unsupported, "start": 1.5, "end": 2., "from_frame": 1, "to_frame": 1}
            second = {"text": confirmed, "start": 2.5, "end": 3., "from_frame": 1, "to_frame": 1,
                      "placement_evidence": {"support": "tray", "rest_confirmed_at": 3.2}}
            with patch.object(vlm, "analyze_scene", return_value={
                "summary": unsupported, "details": [lifting, static], "actions": [unsupported, confirmed],
                "narration_hint": lifting, "timed_actions": [first, second],
            }):
                flags = vlm.analyze_scenes([scene], base_url="http://localhost", model="fake", content_language="en")
            self.assertEqual(flags, [])
            self.assertEqual(scene.summary, confirmed)
            self.assertEqual(scene.details, [static])
            self.assertEqual(scene.actions, [confirmed])
            self.assertEqual(scene.hint, "")
            self.assertEqual(scene.timed_actions, [first, second])

    def test_stationary_support_is_narratable_without_placement_motion(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        for language, observation, transition in (
            ("en", "A cup sits on a wooden table.", "A hand places a cup on a wooden table."),
            ("zh", "\u5496\u5561\u676f\u653e\u5728\u6728\u684c\u4e0a\u3002",
             "\u624b\u628a\u5496\u5561\u676f\u653e\u5728\u6728\u684c\u4e0a\u3002"),
        ):
            with self.subTest(language=language):
                scenes = {1: Scene(1, 0., 3., summary=observation, details=[transition])}
                self.assertIn(observation, _scene_facts([1], scenes))
                self.assertNotIn(transition, _scene_facts([1], scenes))
                proposed = [NarrationSegment(1, [1], observation), NarrationSegment(2, [1], transition)]
                with patch.object(client, "chat", return_value=json.dumps([{"id": 1, "evidence": [observation]}])):
                    accepted, = _grounded_segments(client, proposed, scenes, "", language)
                self.assertEqual(accepted.text, observation)

    def test_unverified_placement_cannot_be_grounded_by_a_summary_or_brief(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        for language, claim in (
            ("en", "The person places the coffee cup back on the saucer."),
            ("zh", "人把咖啡杯放回杯碟上。"),
        ):
            with self.subTest(language=language):
                candidate = {"text": claim, "start": 3.32, "end": 6.36, "from_frame": 2, "to_frame": 3}
                scene = Scene(1, 0, 6.6, summary=claim, details=[claim], timed_actions=[candidate])
                scenes = {1: scene}
                self.assertNotIn(claim, _scene_facts([1], scenes))
                with patch.object(client, "chat", return_value=json.dumps([{"id": 1, "evidence": [claim]}])) as chat:
                    self.assertEqual(_grounded_segments(client, [NarrationSegment(1, [1], claim)],
                                                       scenes, claim, language), [])
                chat.assert_not_called()

    def test_placement_paraphrases_and_saved_claims_require_placement_evidence(self):
        fact = "The black coffee cup is set down and comes to rest."
        motion = "The phone moves toward the table."
        claim = "The person places the cup on the saucer."
        action = {"text": fact, "start": 3.04, "end": 4., "from_frame": 1, "to_frame": 2,
                  "placement_evidence": {"support": "saucer", "rest_confirmed_at": 4.24}}
        moving = {"text": motion, "start": 4.72, "end": 5.28, "from_frame": 2, "to_frame": 3,
                  "motion_evidence": {"before": 4.72, "after": 5.28}}
        scenes = {1: Scene(1, 0., 6.6, timed_actions=[action, moving])}
        lines = [NarrationSegment(1, [1], claim), NarrationSegment(2, [1], claim)]
        proposal = json.dumps([
            {"id": 1, "paraphrases": [{"claim": claim, "fact": fact}]},
            {"id": 2, "paraphrases": [{"claim": claim, "fact": motion}]},
        ])
        client = vlm.OllamaClient("http://localhost", "fake")
        with patch.object(client, "chat", side_effect=[proposal, '[{"id":1,"supported":true},{"id":2,"supported":true}]']):
            accepted, = _grounded_segments(client, lines, scenes, "", "en")
        self.assertEqual(accepted.id, 1)
        source, = next(iter(narration_witness_ranges(accepted, scenes).values()))
        self.assertEqual((source.start, source.end), (3.04, 4.24))

        forged = NarrationSegment(3, [1], claim, action_evidence={
            "narration": claim,
            "witnesses": [{"scene_id": 1, "claim": claim.rstrip(".").lower(), "fact": motion,
                           "start": 4.72, "end": 5.28, "relation": "paraphrase"}],
        })
        self.assertFalse(any(narration_witness_ranges(forged, scenes).values()))
        exact = NarrationSegment(4, [1], fact)
        source, = next(iter(narration_witness_ranges(exact, scenes).values()))
        self.assertEqual((source.start, source.end), (3.04, 4.24))
        compound = "The knife cuts the cucumber and then sets the knife down."
        placement_only = Scene(2, 0., 6.6, timed_actions=[{**action, "text": compound}])
        self.assertFalse(any(narration_witness_ranges(NarrationSegment(5, [2], compound),
                                                       {2: placement_only}).values()))

    def test_supported_release_requires_clear_hand_and_motion_proof_for_narration(self):
        visibility = {"target": "cup", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .28, "state": "visible"}, {"frame": 2, "time": 1.80, "state": "visible"},
        ]}
        overview = {"summary": "The hand releases its grip.", "actions": [
            {"subject": "cup", "text": "The hand releases its grip.", "from_frame": 1, "to_frame": 2},
        ]}
        review = {"same_object": True, "supported_before_and_after": True, "touching_first": True,
                  "separated_last": True, "object_box": [300, 310, 520, 890], "grip_box": [250, 330, 348, 850],
                  "support": "table", "evidence": "The hand moves clear while the cup stays on the table."}
        sentence = "The hand lets go of the cup."
        with tempfile.TemporaryDirectory() as directory:
            pictures = [Path(directory) / "first.jpg", Path(directory) / "last.jpg"]
            for index, picture in enumerate(pictures):
                picture.write_bytes(bytes((index,)))
            client = vlm.OllamaClient("http://localhost", "fake")
            for name, terminal, motion in (
                ("confirmed", True, (.8, .84)), ("ambiguous terminal contact", False, (.8, .84)),
                ("model claim without separate motion", True, None),
            ):
                with self.subTest(name=name):
                    scene = Scene(1, 0, 2.8, frames=list(map(str, pictures)), frame_times=[.28, 1.8])
                    with (patch.object(client, "chat", return_value=json.dumps(overview)),
                          patch.object(vlm, "_subject_visibility", return_value=visibility),
                          patch.object(vlm, "_review_images", return_value={**review, "separated_last": terminal}),
                          patch.object(vlm, "measure_supported_release", return_value=motion) as measure):
                        data = vlm.analyze_scene(client, scene, content_language="en",
                                                 sample_frames=lambda _, times: [(round(time + .00049, 3), b"sample")
                                                                                  for time in times],
                                                 decode_rgb=lambda _: (1, 1, b"rgb"))
                    vlm._apply(scene, data)
                    if terminal and motion is not None:
                        action, = scene.confirmed_actions
                        self.assertEqual(action["text"], sentence)
                        group, = _groups(scene)
                        self.assertEqual((group.kind, group.times), ("supported_release", (.28, .8, .84, 1.8)))
                        self.assertIn(sentence, _scene_facts([1], {1: scene}))
                        line = NarrationSegment(1, [1], sentence)
                        source, = next(iter(narration_witness_ranges(line, {1: scene}).values()))
                        self.assertEqual((source.start, source.end), (.28, 1.8))
                        timing = narration_clause_windows(Path("source.mp4"), [line], [scene], None)
                        self.assertEqual(timing[1][sentence.rstrip(".").lower()], [(.84, 1.8)])
                        kept, _ = build_keep_cuts([(.32, 2.8)], 2.8).project_scenes([scene])
                        self.assertFalse(narration_witness_ranges(line, {1: kept[0]}))
                    else:
                        self.assertFalse(scene.confirmed_actions)
                        self.assertNotIn(overview["summary"], _scene_facts([1], {1: scene}))
                        self.assertNotIn(overview["summary"], data["actions"])
                    if not terminal:
                        measure.assert_not_called()

    def test_supported_release_tracks_the_grip_independently_of_object_and_surface(self):
        width, height = 220, 160
        random = np.random.default_rng(67)
        picture = random.integers(30, 150, (height, width, 3), dtype=np.uint8)
        cup = random.integers(140, 250, (79, 56, 3), dtype=np.uint8)
        grip = random.integers(81, 220, (57, 34, 3), dtype=np.uint8)
        object_box = (400, 219, 655, 712)
        grip_box = (314, 331, 468, 687)

        for name, cup_factor, grip_factor, expected in (
            ("withdrawal", 0, 1, (.44, .48)),
            ("held while moving", 1, 1, None),
            ("moving away on the surface", -.8, 1, None),
            ("camera shift while held", 0, 0, None),
        ):
            with self.subTest(name=name):
                frames = []
                for index in range(24):
                    pixels = picture.copy()
                    movement = -min(28, max(0, index - 11) * 7)
                    cup_left = 88 + round(movement * cup_factor)
                    grip_left = 69 + round(movement * grip_factor)
                    pixels[35:114, cup_left:cup_left + 56] = cup
                    pixels[53:110, grip_left:grip_left + 34] = grip
                    pixels = np.roll(pixels, index // 5, axis=1)
                    frames.append((round(index * .04, 3), (width, height, pixels.tobytes())))
                result = placement_engine.measure_supported_release(frames, object_box, grip_box)
                self.assertEqual(result, expected)

    def test_contact_can_cite_a_gap_immediately_before_the_first_tracked_lowering(self):
        captured = {round(index * .04, 3): bytes((index,)) for index in range(31)}
        coarse = {"same_object_and_support": True, "states": ["gap"] * 2 + ["contact"] * 5,
                  "evidence": "A gap closes."}
        dense = {**coarse, "states": ["gap"] * 2 + ["contact"] * 3, "evidence": "The rim meets the tray."}
        client = vlm.OllamaClient("http://localhost", "fake")
        with patch.object(vlm, "_review_images", side_effect=(coarse, dense)):
            result = vlm._review_placement_contact(
                client, captured, (200, 200, 800, 800), lambda data, _: data, "en",
                target="cup", support="tray", start=.24, settled=.96, rest=1.2,
                sample_frames=lambda _: list(captured.items()),
            )
        self.assertEqual(result, {"before": .2, "after": .24, "evidence": dense["evidence"]})
        scene = Scene(1, 0, 2, timed_actions=[{
            "text": "The cup is set down and comes to rest.", "subject": "cup",
            "start": .24, "end": .96, "from_frame": 1, "to_frame": 2,
            "placement_evidence": {"support": "tray", "rest_confirmed_at": 1.2, "contact": result},
        }])
        cropped, _ = build_keep_cuts([(.22, 1.5)], 2).project_scenes([scene])
        self.assertEqual(cropped[0].confirmed_actions, [])

    def test_placement_contact_needs_an_adjacent_visible_pair_before_the_rest_witness(self):
        captured = {round(index * .04, 3): bytes((index,)) for index in range(31)}
        broad = {"same_object_and_support": True, "states": ["gap"] * 2 + ["contact"] * 5,
                 "evidence": "The base meets the tray."}
        supported = {"same_object_and_support": True, "states": ["gap"] * 4 + ["contact"],
                     "evidence": "The visible gap closes."}
        client = vlm.OllamaClient("http://localhost", "fake")
        for response, expected in (
            (supported, {"before": .28, "after": .32, "evidence": supported["evidence"]}),
            ({**supported, "states": ["gap"] * 3 + ["unclear", "contact"]}, None),
            ({**supported, "states": ["unclear"] * 5}, None),
            ({**supported, "states": ["gap"] * 5 + ["contact"]}, None),
            ({**supported, "states": ["gap", "contact", "gap", "contact", "contact"]}, None),
            ({**supported, "same_object_and_support": False}, None),
        ):
            with self.subTest(response=response), patch.object(vlm, "_review_images", side_effect=[broad, response]) as review:
                refined = vlm._review_placement_contact(
                    client, captured, (200, 200, 800, 800), lambda data, _: data, "en",
                    target="cup", support="tray", start=0, settled=.96, rest=1.2,
                    sample_frames=lambda _: list(captured.items()),
                )
                self.assertEqual(refined, expected)
                for call in review.call_args_list:
                    frames = call.args[1]
                    self.assertEqual(frames[0], {"type": "text", "text": "REST REFERENCE"})
                    self.assertEqual(frames[1]["image_url"]["url"], vlm._jpeg_data_uri(captured[1.2]))
                    self.assertIn("Frame 1", frames[2]["text"])

    def test_placement_contact_decodes_intermediate_frames_in_the_proposed_bracket(self):
        captured = {round(index * .04, 3): bytes((index,)) for index in range(31)}
        native = [(time, bytes((index + 50,))) for index, time in enumerate(
            (.16, .177, .194, .211, .228, .245, .262, .279, .296, .313, .32)
        )]
        broad = {"same_object_and_support": True, "states": ["gap"] * 2 + ["contact"] * 5,
                 "evidence": "The base moves down."}
        narrowed = {**broad, "states": ["gap"] * 3 + ["contact"] * 3}
        dense = {**broad, "states": ["gap", "gap", "contact"], "evidence": "The gap closes."}
        client = vlm.OllamaClient("http://localhost", "fake")
        received = []

        def sample(requested):
            received.extend(requested)
            return native

        with patch.object(vlm, "_review_images", side_effect=[broad, narrowed, dense]):
            contact = vlm._review_placement_contact(
                client, captured, (200, 200, 800, 800), lambda data, _: data, "en",
                target="cup", support="tray", start=0, settled=.96, rest=1.2, sample_frames=sample,
            )
        self.assertIn(.245, [round(time, 3) for time in received])
        self.assertEqual(contact, {"before": .245, "after": .262, "evidence": dense["evidence"]})

    def test_placement_contact_rechecks_later_when_the_first_dense_bracket_still_has_a_gap(self):
        captured = {round(index * .04, 3): bytes((index,)) for index in range(31)}
        broad = {"same_object_and_support": True, "states": ["gap"] * 2 + ["contact"] * 5,
                 "evidence": "The base moves down."}
        earlier = {**broad, "states": ["gap"] * 5}
        later = {**broad, "states": ["gap"] * 2 + ["contact"] * 3, "evidence": "The actual surfaces meet."}
        client = vlm.OllamaClient("http://localhost", "fake")
        intermediate = {round(.16 + index * .01, 3): b"native" for index in range(17)}
        for frames, gap_review in (
            (captured, earlier),
            ({**captured, **intermediate}, {**earlier, "states": ["gap"] * 7}),
        ):
            with self.subTest(count=len(frames)), patch.object(vlm, "_review_images", side_effect=[broad, gap_review, later]):
                contact = vlm._review_placement_contact(
                    client, captured, (200, 200, 800, 800), lambda data, _: data, "en",
                    target="cup", support="tray", start=0, settled=.96, rest=1.2,
                    sample_frames=lambda _, frames=frames: list(frames.items()),
                )
            self.assertEqual(contact, {"before": .36, "after": .4, "evidence": later["evidence"]})

    def test_boundary_placement_seeks_a_missed_box_in_the_later_visible_frame(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        scene = Scene(1, 0, 3)
        candidate = {"text": "The hand places the cup on the tray.", "start": .4, "end": 2.0}
        visibility = {"target": "cup", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .4, "state": "visible"}, {"frame": 2, "time": 2.0, "state": "visible"},
        ]}
        boxes = {1: {"box": [100, 150, 300, 350]}}
        samples = [(1, b"a"), (1.04, b"b"), (2.18, b"c"), (2.22, b"d"), (2.56, b"e")]
        supported = {"supported": True, "box": [300, 450, 510, 680], "support": "tray"}
        checked = {"same_object": True, "lowering_visible": True, "supported_at_rest": True, "support": "tray",
                   "start_evidence": "The cup descends.", "end_evidence": "The cup rests on the tray."}
        with (
            patch.object(vlm, "_review_images", side_effect=[supported, checked]) as review,
            patch.object(vlm, "measure_placement", return_value=PlacementWindow((1, 1.04), (2.18, 2.22), 2.56)) as measure,
        ):
            item = vlm._recover_placement(
                client, scene, visibility, [candidate], boxes, lambda *_: samples,
                lambda data, _: data, lambda data: (1, 1, data), "en", ordinary=True,
                terminal_images={2: "later-original-image"},
            )
        self.assertEqual(item["placement_evidence"], {"support": "tray", "rest_confirmed_at": 2.56})
        self.assertEqual(measure.call_args.args[-1], (300, 450, 510, 680))
        self.assertEqual(review.call_args_list[0].args[1][0]["image_url"]["url"], "later-original-image")
        self.assertEqual(review.call_count, 2)

    def test_boundary_placement_can_start_with_downward_motion_and_no_placement_text(self):
        left = Scene(1, 6.6, 13.2, source_end_kind="analysis_window", summary="A dark cup.")
        right = Scene(2, 13.2, 19.8, source_start_kind="analysis_window", summary="A cup beside a newspaper.")
        for scene, when, box in ((left, 12.96, (260, 240, 640, 620)), (right, 13.44, (310, 320, 666, 685))):
            scene.visibility = {"target": "cup", "anchor_frame": 1, "anchor_box": box, "observations": [
                {"frame": 1, "time": when, "state": "visible"},
            ]}
        result = vlm._placement_boundary_scene(left, right)
        self.assertIsNotNone(result)
        probe, anchors = result
        samples = [(time, b"frame") for time in (12.84, 13.80, 13.84, 14.24)]
        motion = PlacementWindow((12.84, 12.88), (13.80, 13.84), 14.24)
        checked = {"same_object": True, "lowering_visible": True, "supported_at_rest": True, "support": "saucer",
                   "start_evidence": "The cup descends.", "end_evidence": "The cup stays on the saucer."}
        client = vlm.OllamaClient("http://localhost", "fake")
        for supported in (True, False):
            with (
                self.subTest(supported=supported),
                patch.object(vlm, "_analyze_shot") as prose,
                patch.object(vlm, "measure_placement", return_value=motion) as measure,
                patch.object(vlm, "_review_images", return_value={**checked, "supported_at_rest": supported}),
                patch.object(vlm, "_review_placement_contact", return_value=None),
            ):
                results = vlm._review_placement_boundary(
                    client, probe, left.end, context="", content_language="en", cut_completion="auto",
                    sample_frames=lambda *_: samples, crop_frame=lambda data, _: data,
                    decode_rgb=lambda data: (1, 1, data), anchors=anchors, target="cup",
                )
                prose.assert_not_called()
                self.assertEqual(measure.call_args.args[1:], ((239, 185, 737, 758), (310, 320, 666, 685)))
                self.assertEqual(len(results["placements"]), int(supported))
                if supported:
                    self.assertEqual(results["placements"][0]["placement_evidence"]["rest_confirmed_at"], 14.24)
        right.visibility["anchor_box"] = left.visibility["anchor_box"]
        self.assertIsNone(vlm._placement_boundary_scene(left, right))

    def test_export_recovers_rest_evidence_beyond_the_owning_window(self):
        scene = Scene(1, 0, 3, timed_actions=[{
            "text": "The cup is set down and comes to rest.", "subject": "cup",
            "start": 2.68, "end": 3.60, "from_frame": 2, "to_frame": 2,
            "placement_evidence": {
                "support": "tray", "rest_confirmed_at": 3.84, "analysis_window": 3,
                "contact": {"before": 2.96, "after": 3.01, "evidence": "The visible gap closes."},
            },
        }])
        ok, picture = cv2.imencode(".jpg", np.zeros((48, 64, 3), dtype=np.uint8))
        self.assertTrue(ok)

        def sample(_, scoped, requests, **_options):
            # The bounded decode needs room to finish the last crossing.
            return [(pts, picture.tobytes()) for time in requests
                    if scoped.start <= (pts := round(time + .000501, 3)) < scoped.end - .02]

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch("reachreel.media.evidence.sample_source_frames", side_effect=sample),
        ):
            directory = Path(temporary)
            evidence = export_scene_evidence(directory / "source.mp4", scene, directory)
            rest = next(item for item in evidence if item["kind"] == "placement_rest")
            self.assertEqual([row["status"] for row in rest["frames"]], ["available", "available"])
            self.assertTrue((directory / rest["image"]).is_file())
            contact = next(item for item in evidence if item["kind"] == "placement_contact")
            self.assertEqual([row["decoded_seconds"] for row in contact["frames"]], [2.96, 3.01])

    def test_analyze_recovers_a_boundary_placement_once_and_preserves_the_rest_witness(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            frames = [root / f"{index}.jpg" for index in range(4)]
            for index, path in enumerate(frames):
                path.write_bytes(bytes((index + 1,)))

            def scenes():
                return [
                    Scene(1, 0, 3, frames=list(map(str, frames[:2])), frame_times=[.25, 2.80],
                          source_end_kind="analysis_window"),
                    Scene(2, 3, 6, frames=list(map(str, frames[2:])), frame_times=[3.24, 5.75],
                          source_start_kind="analysis_window"),
                ]

            def coarse(_, scene, **_settings):
                frame = 2 if scene.id == 1 else 1
                return {
                    "summary": "A hand places a cup on the tray." if scene.id == 1 else "A cup rests on a tray.",
                    "visibility": {"target": "cup", "anchor_frame": frame, "observations": [
                        {"frame": frame, "time": scene.frame_times[frame - 1], "state": "visible"},
                    ]},
                }

            def bridge(_, scene, **_settings):
                self.assertLess(scene.frame_times[0], 3)
                self.assertEqual(scene.frame_times[-1], 3.92)
                self.assertEqual(scene.shot_spans, [(scene.start, scene.end)])
                return {"timed_actions": [{
                    "text": "The cup is set down and comes to rest.", "subject": "cup",
                    "start": 2.68, "end": 3.60, "from_frame": 1, "to_frame": 2,
                    "placement_evidence": {"support": "tray", "rest_confirmed_at": 3.84},
                }]}

            def sample(_, requests):
                clock = {3.884: 3.88, 3.909: 3.92, 3.934: 3.96}
                return [(clock.get(time, time), b"sample") for time in requests]

            settings = {"base_url": "http://localhost", "model": "fake", "workers": 1,
                        "content_language": "en", "sample_frames": sample,
                        "crop_frame": lambda data, _: data, "decode_rgb": lambda data: (1, 1, data),
                        "cache_path": root / "scenes-cache.json", "refinement_source": "test-source"}
            with (
                patch.object(vlm, "analyze_scene", side_effect=coarse) as original,
                patch.object(vlm, "_analyze_shot", side_effect=bridge) as review,
            ):
                cold, warm = scenes(), scenes()
                for windows in (cold, warm):
                    self.assertEqual(vlm.analyze_scenes(windows, **settings), [])
                    action, = windows[0].confirmed_actions
                    self.assertEqual(windows[0].summary, action["text"])
                    self.assertEqual(action["placement_evidence"]["analysis_window"], 3)
                    self.assertEqual((action["from_frame"], action["to_frame"]), (2, 2))
                    self.assertEqual(windows[1].confirmed_actions, [])
                    kept, _ = build_keep_cuts([(0, 4)], 6).project_scenes(windows)
                    self.assertEqual(kept[0].confirmed_actions, [action])
                    cropped, _ = build_keep_cuts([(0, 3.8)], 6).project_scenes(windows)
                    self.assertEqual(cropped[0].confirmed_actions, [])
                self.assertEqual(original.call_count, 2)
                review.assert_called_once()

                for barrier in ("picture_change", "dissolve"):
                    with self.subTest(barrier=barrier):
                        pair = scenes()
                        if barrier == "picture_change":
                            pair[0].source_end_kind = "picture_change"
                        else:
                            pair[1].picture_changes = [{"kind": "dissolve", "time": 3.08,
                                                        "start": 3.02, "end": 3.14}]
                        vlm.analyze_scenes(pair, force=True, **settings)
                        self.assertEqual(pair[0].confirmed_actions, [])
                review.assert_called_once()

                def lost_after_settling(client, scene, **options):
                    result = coarse(client, scene, **options)
                    if scene.id == 2:
                        result["visibility"]["short_track"] = [{"time": 3.76, "state": "tracking_lost"}]
                    return result

                original.side_effect = lost_after_settling
                interrupted = scenes()
                vlm.analyze_scenes(interrupted, force=True, **settings)
                self.assertEqual(interrupted[0].confirmed_actions, [])
                self.assertEqual(review.call_count, 2)

                original.side_effect = coarse
                disconnect = iter((True, False))

                def retry_bridge(client, scene, **options):
                    if next(disconnect):
                        raise vlm.OllamaError("The model disconnected.")
                    return bridge(client, scene, **options)

                review.side_effect = retry_bridge
                unavailable = scenes()
                flags = vlm.analyze_scenes(unavailable, force=True, **settings)
                self.assertEqual([(flag.code, flag.params) for flag in flags], [
                    ("vlm.review_incomplete", {"scene": 1, "count": 1}),
                    ("vlm.review_incomplete", {"scene": 2, "count": 1}),
                ])
                self.assertEqual(unavailable[0].confirmed_actions, [])
                recovered = scenes()
                self.assertEqual(vlm.analyze_scenes(recovered, **settings), [])
                self.assertEqual(len(recovered[0].confirmed_actions), 1)

    def test_placement_retries_with_the_lateral_edges_of_the_seed_excluded(self):
        pictures = [np.zeros((100, 200, 3), dtype=np.uint8)] * 16
        times = [round(index * .04, 3) for index in range(16)]
        window = PlacementWindow((.04, .08), (.28, .32), .6)
        region = (20, 0, 170, 100)
        with (
            patch("reachreel.engines.placement._aligned_object_frames", return_value=(times, pictures, region)),
            patch("reachreel.engines.placement._translating_placement", side_effect=(None, window)) as track,
        ):
            self.assertEqual(measure_placement([], (100, 0, 850, 1000), (300, 350, 700, 800)), window)
        self.assertEqual([call.args[-1] for call in track.call_args_list], [(60, 35, 140, 80), (64, 35, 136, 80)])

    def test_background_registration_uses_a_nearby_witness_without_dropping_frames(self):
        pictures = [np.full((32, 48, 3), value, dtype=np.uint8) for value in range(20, 241, 20)]
        # Both directions to the immediate neighbor are unreliable at frame 1.
        # A measured link to frame 3 can align it when the witness is close enough.
        def fit(before, after, *_):
            start, end = int(before[0, 0]), int(after[0, 0])
            if (end == start + 20 and start != 40) or (start, end) == (40, 80):
                return np.float64([[1, 0, 0], [0, 1, 0]])
            return None

        def measure(times, aligned, *_):
            self.assertEqual(times, [round(index * .04, 3) for index in range(12)])
            for original, registered in zip(pictures, aligned, strict=True):
                np.testing.assert_array_equal(original, registered)
            return PlacementWindow((0, .04), (.16, .2), .44)

        for interval in (.04, .07):
            frames = [(round(index * interval, 3), (48, 32, picture.tobytes()))
                      for index, picture in enumerate(pictures)]
            with (
                self.subTest(interval=interval),
                patch("reachreel.engines.placement._local_background", side_effect=fit),
                patch("reachreel.engines.placement._translating_placement", side_effect=measure) as translation,
            ):
                result = measure_placement(frames, (250, 250, 750, 750), (350, 350, 650, 650))
                if interval == .04:
                    self.assertIsNotNone(result)
                    translation.assert_called_once()
                else:
                    self.assertIsNone(result)
                    translation.assert_not_called()

    def test_lift_review_follows_the_object_past_the_coarse_guess(self):
        coarse = {
            "summary": "A hand picks up a cup from a saucer.",
            "tracking": {"target": "cup", "anchor_frame": 1, "anchor_box": [350, 360, 660, 700],
                         "observations": [{"frame": 2, "state": "visible", "box": [350, 360, 660, 700]}]},
            "actions": [{"from_frame": 1, "to_frame": 2, "subject": "hand", "text": "The hand picks up the cup."}],
        }
        visibility = {"target": "cup", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .24, "state": "visible"},
            {"frame": 2, "time": 3.32, "state": "visible"},
            {"frame": 3, "time": 6.36, "state": "tracking_lost"},
        ]}
        samples = [(3.32, b"supported"), (4.00, b"contact"), (4.04, b"unclear"), (4.20, b"raised")]
        anchor = {"supported": True, "box": [370, 365, 640, 680], "support": "saucer"}
        measured = LiftWindow(supported_at=3.32, departure=(4.0, 4.04), raised_at=4.20)
        client = vlm.OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            paths = [Path(temporary) / f"{index}.jpg" for index in (1, 2, 3)]
            for index, path in enumerate(paths):
                path.write_bytes(bytes([index + 1]))
            scene = Scene(1, 0, 6.6, frames=list(map(str, paths)), frame_times=[.24, 3.32, 6.36])
            for clear_frame in (3, 0):
                review = {"same_object": True, "supported_before": True, "contact_frame": 2, "clear_frame": clear_frame,
                          "evidence": "A gap opens above the saucer."}
                with (
                    patch.object(client, "chat", return_value=json.dumps(coarse)),
                    patch.object(vlm, "_subject_visibility", return_value=visibility),
                    patch.object(vlm, "_refine_fixed_landmark", return_value=False),
                    patch.object(vlm, "_refine_occlusion"),
                    patch.object(vlm, "measure_lift", return_value=measured),
                    patch.object(vlm, "_review_images", side_effect=[anchor, review]),
                ):
                    result = vlm.analyze_scene(client, scene, content_language="en", sample_frames=lambda *_: samples,
                                               crop_frame=lambda data, _: data, decode_rgb=lambda data: (1, 1, data))
                action, = result["timed_actions"]
                if clear_frame:
                    self.assertEqual(action["subject"], "cup")
                    self.assertEqual(action["refinement"]["start"]["after"], 4.04)
                    self.assertEqual(action["lift_evidence"], {"support": "saucer", "supported_at": 3.32})
                else:
                    self.assertNotIn("lift_evidence", action)

    def test_uncertain_close_review_keeps_the_pickup_without_a_verified_boundary(self):
        coarse = {
            "summary": "A hand lifts a cup off the saucer.",
            "tracking": {"target": "cup", "anchor_frame": 1, "anchor_box": [340, 360, 650, 700],
                         "observations": [{"frame": 2, "state": "visible", "box": [340, 360, 650, 700]}]},
            "actions": [{"from_frame": 1, "to_frame": 2, "subject": "hand", "text": "The hand picks up the cup."}],
        }
        visibility = {"target": "cup", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .24, "state": "visible"}, {"frame": 2, "time": 3.32, "state": "visible"},
        ]}
        times = [3.32, 3.8, *[round(3.92 + index * .04, 3) for index in range(11)]]
        samples = [(time, str(time).encode()) for time in times]
        seed = {"supported": True, "box": [340, 360, 650, 700], "support": "saucer"}
        wide = {"same_object": True, "supported_before": True, "contact_frame": 5, "clear_frame": 7, "evidence": "A gap."}
        close = {**wide, "clear_frame": 0}
        skipped_frame = {**wide, "contact_frame": 3, "clear_frame": 5}
        adjacent = {**wide, "contact_frame": 2, "clear_frame": 3, "evidence": "A visible gap opens at the cup base."}
        client = vlm.OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as temporary:
            paths = [Path(temporary) / f"{index}.jpg" for index in (1, 2)]
            for index, path in enumerate(paths):
                path.write_bytes(bytes([index]))
            scene = Scene(1, 0, 6.6, frames=list(map(str, paths)), frame_times=[.24, 3.32])
            for responses, expected in (
                ([close], None),
                ([skipped_frame, close], None),
                ([skipped_frame, adjacent], (4.0, 4.04)),
            ):
                with (
                    self.subTest(responses=responses),
                    patch.object(client, "chat", return_value=json.dumps(coarse)),
                    patch.object(vlm, "_subject_visibility", return_value=visibility),
                    patch.object(vlm, "_refine_fixed_landmark", return_value=False),
                    patch.object(vlm, "_refine_occlusion"),
                    patch.object(vlm, "measure_lift", return_value=LiftWindow(3.32, (3.8, 3.92), 4.32)),
                    patch.object(vlm, "_review_images", side_effect=[seed, wide, *responses]),
                ):
                    result = vlm.analyze_scene(client, scene, content_language="en", sample_frames=lambda *_: samples,
                                               crop_frame=lambda data, _: data, decode_rgb=lambda data: (1, 1, data))
                action, = result["timed_actions"]
                self.assertEqual(action["lift_evidence"], {"support": "saucer", "supported_at": 3.32})
                if expected is None:
                    self.assertNotIn("refinement", action)
                else:
                    proof = action["refinement"]["start"]
                    self.assertEqual((proof["before"], proof["after"]), expected)

    def test_proves_ordinary_placement_when_the_actor_differs_from_the_tracked_object(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        coarse = {
            "summary": "A hand places a tumbler on a tray.",
            "tracking": {"target": "tumbler", "anchor_frame": 1, "anchor_box": [550, 210, 780, 630],
                         "observations": [{"frame": 2, "state": "visible", "box": [300, 400, 530, 820]}]},
            "actions": [{"from_frame": 1, "to_frame": 2, "subject": "hand",
                         "text": "The hand lowers the tumbler and places it on the tray."}],
        }
        samples = [(1.0, b"a"), (1.04, b"b"), (2.18, b"c"), (2.22, b"d"), (2.56, b"e")]
        measured = PlacementWindow((1.0, 1.04), (2.18, 2.22), 2.56)
        with tempfile.TemporaryDirectory() as temporary:
            paths = [Path(temporary) / f"{index}.jpg" for index in (1, 2)]
            for index, path in enumerate(paths):
                path.write_bytes(bytes([index]))
            scene = Scene(1, 0, 3, frames=list(map(str, paths)), frame_times=[1.0, 2.0])
            visibility = {"target": "tumbler", "anchor_frame": 1, "observations": [
                {"frame": 1, "time": 1.0, "state": "visible"}, {"frame": 2, "time": 2.0, "state": "visible"},
            ]}
            for supported in (True, False):
                review = {"same_object": True, "lowering_visible": True, "supported_at_rest": supported,
                          "support": "tray", "start_evidence": "The held cup descends.",
                          "end_evidence": "The cup rests on the tray."}
                with (
                    patch.object(client, "chat", return_value=json.dumps(coarse)),
                    patch.object(vlm, "_subject_visibility", return_value=visibility),
                    patch.object(vlm, "_refine_occlusion"),
                    patch.object(vlm, "_refine_fixed_landmark", return_value=False),
                    patch.object(vlm, "measure_placement", return_value=measured),
                    patch.object(vlm, "_review_images", return_value=review),
                ):
                    result = vlm.analyze_scene(client, scene, content_language="en", sample_frames=lambda *_: samples,
                                               crop_frame=lambda data, _: data, decode_rgb=lambda data: (1, 1, data))
                action, = result["timed_actions"]
                if supported:
                    self.assertEqual(action["subject"], "tumbler")
                    self.assertEqual(action["placement_evidence"], {"support": "tray", "rest_confirmed_at": 2.56})
                    self.assertEqual(action["refinement"]["end"]["after"], 2.22)
                else:
                    self.assertEqual(action["subject"], "hand")
                    self.assertNotIn("placement_evidence", action)

    def test_tracks_a_neutral_object_to_rest_instead_of_camera_motion(self):
        width, height = 320, 220
        rng = np.random.default_rng(831)
        background = cv2.GaussianBlur(rng.integers(60, 155, (height, width), dtype=np.uint8), (5, 5), .8)
        search, box = (275, 165, 760, 825), (375, 430, 560, 795)
        for motion in ("placed", "camera_only", "unsettled"):
            frames = []
            for index in range(24):
                fraction = min(index / (30 if motion == "unsettled" else 12), 1)
                dx, dy = 46 * (1 - fraction), -48 * (1 - fraction)
                gray = background.copy()
                if motion == "camera_only":
                    shift = np.float32([[1, 0, dx], [0, 1, dy]])
                    gray = cv2.warpAffine(background, shift, (width, height), borderMode=cv2.BORDER_REFLECT)
                x, y = round(122 + dx), round(96 + dy)
                cv2.rectangle(gray, (x, y + 6), (x + 55, y + 76), 229, -1)
                cv2.ellipse(gray, (x + 27, y + 6), (27, 6), 0, 0, 360, 175, -1)
                cv2.line(gray, (x + 7, y + 9), (x + 50, y + 9), 92, 2)
                frames.append((round(index * .04, 3), (width, height, cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB).tobytes())))
            with self.subTest(motion=motion):
                window = measure_placement(frames, search, box)
                if motion == "placed":
                    self.assertIsNotNone(window)
                    self.assertGreaterEqual(window.rest_confirmed_at - window.end[1], .24)
                else:
                    self.assertIsNone(window)

    def test_a_stable_upper_patch_recovers_lowering_before_the_surface_changes(self):
        width, height = 320, 220
        rng = np.random.default_rng(142)
        background = cv2.GaussianBlur(rng.integers(50, 175, (height, width), dtype=np.uint8), (5, 5), .8)
        frames = []
        for index in range(36):
            y = 94 - round(63 * (1 - min(index / 20, 1)))
            gray = background.copy()
            cv2.rectangle(gray, (122, y), (179, y + 76), 60 if index < 14 else 224, -1)
            cv2.rectangle(gray, (122, y), (179, y + 53), 195, -1)
            cv2.ellipse(gray, (150, y + 6), (26, 5), 0, 0, 360, 44, -1)
            cv2.rectangle(gray, (127, y + 17), (142, y + 28), 122, -1)
            rgb = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
            frames.append((round(index * .04, 3), (width, height, rgb.tobytes())))
        placement = measure_placement(frames, (285, 95, 690, 835), (382, 427, 562, 777))
        self.assertIsNotNone(placement)
        assert placement is not None
        self.assertLess(placement.start[0], .2)
        self.assertLessEqual(placement.end[0], .8)
        self.assertGreaterEqual(placement.rest_confirmed_at - placement.end[1], .24)

    def test_lift_tracks_upward_from_prior_rest_and_stops_before_loss(self):
        rng = np.random.default_rng(930)
        width, height = 320, 220
        background = cv2.GaussianBlur(rng.integers(60, 155, (height, width), dtype=np.uint8), (5, 5), .8)
        region, box = (275, 65, 760, 825), (375, 455, 560, 810)
        for motion in ("lift", "camera_only", "vanish"):
            with self.subTest(motion=motion):
                frames = []
                for index in range(28):
                    dy = -round(55 * min(max(0, index - 12) / 11, 1))
                    gray = background.copy()
                    if motion == "camera_only":
                        gray = cv2.warpAffine(gray, np.float32([[1, 0, 0], [0, 1, dy]]), (width, height),
                                              borderMode=cv2.BORDER_REFLECT)
                    if motion != "vanish" or index < 12:
                        cv2.rectangle(gray, (122, 108 + dy), (177, 174 + dy), 215, -1)
                        cv2.ellipse(gray, (149, 108 + dy), (27, 6), 0, 0, 360, 61, -1)
                        cv2.line(gray, (128, 111 + dy), (171, 111 + dy), 94, 2)
                    frames.append((round(index * .04, 3), (width, height, cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB).tobytes())))
                window = measure_lift(frames, region, box)
                if motion == "lift":
                    self.assertIsNotNone(window)
                    self.assertLess(window.supported_at, window.departure[0])
                    self.assertLess(window.departure[1], window.raised_at)
                else:
                    self.assertIsNone(window)

    def test_rechecks_the_adjacent_span_with_unresolved_tracking_after_a_rejected_cut(self):
        client = vlm.OllamaClient("http://localhost", "fake")
        scene = Scene(1, 0, 5)
        candidate = {"text": "The cook chops and moves the tool away.", "start": 1.0, "end": 2.0}
        boxes = {number: {"box": [200 + 50 * number, 300, 400 + 50 * number, 600]}
                 for number in (1, 2, 3)}
        samples = [(1.82, b"s1"), (2.0, b"s2"), (2.2, b"s3"), (2.37, b"s4"), (2.51, b"s5")]
        window = PlacementWindow((1.82, 2.0), (2.2, 2.37), 2.51)
        review = {"same_object": True, "lowering_visible": True, "supported_at_rest": True,
                  "support": "board", "start_evidence": "The utensil lowers.",
                  "end_evidence": "The same utensil rests on the board."}
        for state in ("tracking_lost", "occluded", "reappeared"):
            with self.subTest(state=state):
                visibility = {"target": "utensil", "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": 1.0, "state": "visible"},
                    {"frame": 2, "time": 2.0, "state": state},
                    {"frame": 3, "time": 3.0, "state": "tracking_lost"},
                ]}
                with (
                    patch.object(vlm, "measure_placement", return_value=window) as measure,
                    patch.object(vlm, "_review_images", return_value=review) as verify,
                ):
                    action = vlm._recover_placement(
                        client, scene, visibility, [candidate], boxes, lambda *_: samples,
                        lambda data, _: data, lambda data: (1, 1, data), "en",
                    )
                if state == "tracking_lost":
                    self.assertEqual((action["start"], action["end"]), (2.0, 2.37))
                    self.assertEqual(action["placement_evidence"]["rest_confirmed_at"], 2.51)
                    self.assertEqual(visibility["observations"][1]["state"], "visible")
                    self.assertEqual(visibility["observations"][2]["state"], "tracking_lost")
                    measure.assert_called_once()
                    self.assertEqual(verify.call_args.args[1][3]["image_url"]["url"], vlm._jpeg_data_uri(b"s2"))
                else:
                    self.assertIsNone(action)
                    measure.assert_not_called()
                    verify.assert_not_called()

    def test_placement_measurement_uses_the_tracked_area_inside_the_review_crop(self):
        width, height = 320, 220
        rng = np.random.default_rng(741)
        gray = rng.integers(35, 220, (height, width), dtype=np.uint8)
        background = cv2.cvtColor(cv2.GaussianBlur(gray, (5, 5), .8), cv2.COLOR_GRAY2RGB)
        color = (26, 175, 220)
        frames = []
        for index in range(18):
            fraction = 1 if index >= 11 else max(0, (index - 3) / 10)
            image = background.copy()
            pose = ((112 + 52 * fraction, 75 + 56 * fraction), (96, 10 + 17 * fraction), -34)
            cv2.fillConvexPoly(image, cv2.boxPoints(pose).round().astype(np.int32), color)
            cv2.rectangle(image, (255, 12), (300, 141), color, -1)
            frames.append((round(index * .04, 3), image.tobytes()))

        target = "blue utensil"
        scene = Scene(1, 0, 1)
        visibility = {"target": target, "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .12, "state": "visible"},
            {"frame": 2, "time": .68, "state": "visible"},
        ]}
        boxes = {1: {"box": [215, 210, 490, 480]}, 2: {"box": [360, 430, 675, 780]}}
        candidates = [{"text": "The cook finishes and moves the tool.", "start": .12, "end": .68}]
        review = {
            "same_object": True, "lowering_visible": True, "supported_at_rest": True,
            "support": "board", "start_evidence": "The blue tool descends.",
            "end_evidence": "The blue tool rests on the board.",
        }
        reviewed_boxes = []

        def crop(data, box):
            reviewed_boxes.append(box)
            return data

        client = vlm.OllamaClient("http://localhost", "fake")
        with patch.object(vlm, "_review_images", return_value=review):
            action = vlm._recover_placement(
                client, scene, visibility, candidates, boxes, lambda *_: frames, crop,
                lambda data: (width, height, data), "en",
            )

        self.assertIsNotNone(action)
        self.assertEqual(action["refinement"]["end"]["after"], .44)
        self.assertEqual(action["placement_evidence"]["rest_confirmed_at"], .56)
        self.assertEqual(reviewed_boxes[:4], [(0, 0, 1000, 1000)] * 4)

    def test_measures_a_learned_shape_change_and_rejects_unsettled_or_stationary_objects(self):
        rng = np.random.default_rng(781)
        width, height = 320, 220
        gray = cv2.GaussianBlur(rng.integers(35, 220, (height, width), dtype=np.uint8), (5, 5), .8)
        background = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        search = (175, 175, 770, 840)
        resting = (315, 420, 755, 780)
        for sequence, expected in (
            ("resting", True), ("moving", False), ("stationary", False),
        ):
            with self.subTest(sequence=sequence):
                frames = []
                for index in range(18):
                    if sequence == "stationary":
                        fraction = 0
                    else:
                        fraction = np.clip((index - 3) / (8 if sequence == "resting" else 15), 0, 1)
                    image = background.copy()
                    pose = ((112 + 52 * fraction, 75 + 56 * fraction), (96, 10 + 17 * fraction), -34)
                    cv2.fillConvexPoly(image, cv2.boxPoints(pose).round().astype(np.int32), (26, 175, 220))
                    frames.append((round(index * .04, 3), (width, height, image.tobytes())))
                result = measure_placement(frames, search, resting)
                if expected:
                    self.assertIsNotNone(result)
                    self.assertLess(result.start[1], result.end[0])
                    self.assertGreaterEqual(result.rest_confirmed_at - result.end[1], .11)
                else:
                    self.assertIsNone(result)

    def test_rejected_cut_can_recover_only_a_continuously_observed_placement(self):
        target = "orange blade"
        coarse = {
            "summary": "The cook finishes chopping the tomato.",
            "tracking": {
                "target": target, "anchor_frame": 1, "anchor_box": [200, 300, 400, 600],
                "observations": [{"frame": 2, "state": "visible", "box": [300, 360, 520, 700]}],
            },
            "actions": [
                {"from_frame": 1, "to_frame": 2, "subject": "cook",
                 "text": "The cook finishes chopping and moves the knife away."},
            ],
        }
        measured = PlacementWindow((1.2, 1.35), (1.5, 1.65), 1.8)
        for window, same, lowering, supported in (
            (measured, True, True, True),
            (None, True, True, True),
            (measured, False, True, True),
            (measured, True, False, True),
            (measured, True, True, False),
        ):
            with self.subTest(window=window, same=same, lowering=lowering, supported=supported), (
                tempfile.TemporaryDirectory()
            ) as tmp:
                source_frames = [Path(tmp) / f"{index}.jpg" for index in (1, 2)]
                for index, frame in enumerate(source_frames):
                    frame.write_bytes(bytes([index]))
                scene = Scene(1, 0, 3, frames=list(map(str, source_frames)), frame_times=[1, 2])
                visibility = {"target": target, "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": 1.0, "state": "visible"},
                    {"frame": 2, "time": 2.0, "state": "visible"},
                ]}
                samples = [(1.2, b"first"), (1.35, b"second"), (1.5, b"third"),
                           (1.65, b"fourth"), (1.8, b"fifth")]
                review = {
                    "same_object": same, "lowering_visible": lowering, "supported_at_rest": supported,
                    "support": "wooden board",
                    "start_evidence": "The held blade starts descending toward the board.",
                    "end_evidence": "The same blade lies flat on the board.",
                }
                client = vlm.OllamaClient("http://localhost", "fake")
                with (
                    patch.object(client, "chat", return_value=json.dumps(coarse)),
                    patch.object(vlm, "_subject_visibility", return_value=visibility),
                    patch.object(vlm, "_refine_occlusion"),
                    patch.object(vlm, "_confirm_cut", return_value=None),
                    patch.object(vlm, "_confirm_contour_cut", return_value=None),
                    patch.object(vlm, "measure_placement", return_value=window),
                    patch.object(vlm, "_review_images", return_value=review),
                ):
                    result = vlm.analyze_scene(client, scene, content_language="en",
                                               sample_frames=lambda *_, observed=samples: observed,
                                               crop_frame=lambda data, _: data,
                                               decode_rgb=lambda data: (1, 1, data))
                expect = window is not None and same and lowering and supported
                candidates = result["timed_actions"]
                self.assertEqual(len(candidates), int(expect))
                if expect:
                    action, = candidates
                    self.assertEqual(action["subject"], target)
                    self.assertNotIn("cut_evidence", action)
                    self.assertEqual((action["start"], action["end"]), (1.35, 1.65))
                    self.assertEqual(action["placement_evidence"], {
                        "support": "wooden board", "rest_confirmed_at": 1.8,
                    })
                    self.assertEqual((action["refinement"]["start"]["before"], action["refinement"]["end"]["before"]),
                                     (1.2, 1.5))
