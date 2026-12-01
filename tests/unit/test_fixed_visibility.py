"""Fixed-landmark visibility follows source pixels and confirmed blockers."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from reachreel.domain.cuts import CutClip, CutList
from reachreel.domain.models import NarrationSegment, Scene, visibility_return_witnesses
from reachreel.engines import vlm
from reachreel.generation.script import (
    _facts_for_scene,
    _fallback_segments,
    _grounded_segments,
    _scene_table,
    narration_witness_ranges,
)


class FixedVisibilityTests(unittest.TestCase):
    def test_anchor_box_in_saved_visibility_uses_the_initial_frame_coordinates(self):
        first = [70, 120, 310, 940]
        later = [490, 120, 675, 920]
        tracker = {"target": "person in dark outerwear", "anchor_frame": 1, "anchor_box": first,
                   "observations": [{"frame": 2, "state": "visible", "box": later}]}
        review = {"identity": "same_subject", "evidence": "The same jacket remains visible."}
        with patch.object(vlm, "_local_image", side_effect=lambda image, *_: image), patch.object(
            vlm, "_review_local_visibility", return_value=review,
        ):
            track = vlm._subject_visibility(
                vlm.OllamaClient("http://localhost", "fake"), tracker, {1: (.28, "first"), 2: (1., "next")},
                [], "en", lambda *_: None,
            )
        self.assertEqual(track.get("anchor_box"), tuple(first))
        self.assertEqual(track["observations"][1]["state"], "visible")

    def test_lower_crop_boundary_is_not_used_as_measured_vertical_motion(self):
        prior = (2.72, (633, 100, 844, 900))
        clipped = (2.96, (659, 500, 802, 1000))
        expected = (694, 500, 837, 1000)
        self.assertEqual(vlm._project_track(prior, clipped, 3.28, continued=False, trailing=1), expected)
        self.assertIsNone(vlm._project_track(prior, clipped, 3.28, continued=False))

    def test_moving_occlusion_onset_checks_dense_frames_against_the_same_blocker(self):
        refine = vlm._earlier_moving_occlusion
        scene = Scene(1, 0., 4.)
        visible = [(2.72, (633, 93, 843, 900)), (2.96, (661, 496, 806, 908))]
        first = {"time": 3.28, "state": "occluded", "blocker_box": (735, 0, 1000, 1000),
                 "occluder": "person in red overalls", "evidence": "The foreground covers the path."}
        blocker = {"relation": "covers", "box": [732, 0, 1000, 1000],
                   "occluder": first["occluder"], "evidence": first["evidence"]}
        client = vlm.OllamaClient("http://localhost", "fake")

        def sample(_scene, _requests):
            return [(3.20, b"first"), (3.24, b"second")]

        with patch.object(vlm, "_review_track_blocker", return_value=blocker):
            earlier = refine(client, scene, "coat", first, visible, 1, "recent-frame", 3.12,
                             sample_frames=sample, crop_frame=lambda *_: None, language="en")
        self.assertEqual([row["time"] for row in earlier], [3.20, 3.24])
        with patch.object(vlm, "_review_track_blocker", side_effect=[
            blocker, {**blocker, "occluder": "different pedestrian"},
        ]):
            earlier = refine(client, scene, "coat", first, visible, 1, "recent-frame", 3.12,
                             sample_frames=sample, crop_frame=lambda *_: None, language="en")
        self.assertEqual([row["time"] for row in earlier], [3.24])

    def test_tracking_recovery_alone_does_not_match_a_physical_return_in_prose(self):
        for language, subject, returned in (("en", "knife", "The knife reappears."),
                                             ("zh", "刀", "刀重新出现。")):
            with self.subTest(language=language):
                visibility = {"target": subject, "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": .2, "state": "visible"},
                    {"frame": 2, "time": 1.0, "state": "tracking_lost"},
                    {"frame": 3, "time": 2.0, "state": "reappeared", "evidence": "Identity recovered."},
                ]}
                scene = Scene(1, 0, 4, summary=returned, visibility=visibility)
                self.assertNotIn(returned, _facts_for_scene(scene, subjects=False))
                self.assertEqual(vlm._visibility_description(visibility, language)[1], [])
                self.assertEqual(visibility["observations"][-1]["state"], "reappeared")
                client = vlm.OllamaClient("http://localhost", "fake")
                with patch.object(client, "chat") as chat:
                    self.assertEqual(
                        _grounded_segments(client, [NarrationSegment(1, [1], returned)], {1: scene}, returned, language), [],
                    )
                chat.assert_not_called()

    def test_returns_use_time_order_and_do_not_reuse_a_finished_or_conflicting_occlusion(self):
        visibility = {"target": "sign", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": 0.0, "state": "visible"},
            {"frame": 2, "time": 3.0, "state": "reappeared"},
            {"frame": 3, "time": 4.0, "state": "occluded"},
            {"frame": 4, "time": 5.0, "state": "reappeared"},
        ], "short_track": [
            {"time": 1.0, "state": "occluded"}, {"time": 1.5, "state": "tracking_lost"},
            {"time": 2.0, "state": "visible"}, {"time": 2.5, "state": "tracking_lost"},
            {"time": 4.0, "state": "visible"},
        ]}
        self.assertEqual(visibility_return_witnesses(visibility), [(1.0, 2.0)])

    def test_narration_requires_both_visibility_witnesses_in_one_shot(self):
        prior = {"target": "sign", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .5, "state": "visible"}, {"frame": 2, "time": 1.0, "state": "occluded"},
        ]}
        later = {"target": "sign", "anchor_frame": 3, "observations": [
            {"frame": 3, "time": 2.5, "state": "visible"}, {"frame": 4, "time": 3.0, "state": "reappeared"},
        ]}
        returned = "The sign reappears."
        scene = Scene(1, 0, 4, summary=returned, shot_visibility=[
            {"start": 0, "end": 2, "visibility": prior}, {"start": 2, "end": 4, "visibility": later},
        ])
        self.assertNotIn(returned, _facts_for_scene(scene, subjects=False))
        later["short_track"] = [{"time": 2.75, "state": "occluded"}]
        self.assertIn(returned, _facts_for_scene(scene, subjects=False))

    def test_script_cites_visibility_pairs_and_keeps_only_retained_occurrences(self):
        text = "The sign reappears."
        scene = Scene(1, 0, 7, summary=text, details=["The sign is red."], visibility={
            "target": "sign", "anchor_frame": 1, "observations": [
                {"frame": 1, "time": .2, "state": "visible"},
                {"frame": 2, "time": 1., "state": "occluded"},
                {"frame": 3, "time": 2., "state": "reappeared"},
                {"frame": 4, "time": 4., "state": "occluded"},
                {"frame": 5, "time": 5., "state": "reappeared"},
            ],
        })
        segment, _ = _fallback_segments([scene], "en")
        rows = segment.action_evidence["witnesses"]
        self.assertEqual([(row["kind"], row["start"], row["end"]) for row in rows], [
            ("visibility_return", 1., 2.), ("visibility_return", 4., 5.),
        ])
        retained, _ = CutList([CutClip(1, 2.5, 7.)], 7.).project_scenes([scene])
        ranges = narration_witness_ranges(segment, {1: retained[0]})["the sign reappears"]
        self.assertEqual({(source.start, source.end) for source in ranges}, {(4., 5.)})
        segment.action_evidence["witnesses"] = rows[:1]
        self.assertFalse(narration_witness_ranges(segment, {1: retained[0]}).get("the sign reappears"))

        split, _ = CutList([CutClip(1, 0., 1.4), CutClip(2, 1.6, 5.)], 7.).project_scenes([scene])
        self.assertEqual(_facts_for_scene(split[0], subjects=False), ["The sign is red."])
        self.assertNotIn("kept_source_spans", split[0].to_dict())

    def test_dense_gap_blocks_refinement_but_reappearance_can_start_a_later_action(self):
        visibility = {"target": "walker", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": 1.0, "state": "visible"},
            {"frame": 2, "time": 2.0, "state": "visible"},
            {"frame": 3, "time": 3.0, "state": "reappeared"},
            {"frame": 4, "time": 4.0, "state": "visible"},
        ], "short_track": [{"time": 1.5, "state": "occluded"}]}
        coarse = {"actions": [
            {"from_frame": 1, "to_frame": 2, "subject": "walker", "text": "The walker crosses the path."},
            {"from_frame": 3, "to_frame": 4, "subject": "walker", "text": "The walker raises a hand."},
        ]}
        with tempfile.TemporaryDirectory() as tmp:
            frames = [Path(tmp) / f"{number}.jpg" for number in range(1, 5)]
            for number, frame in enumerate(frames):
                frame.write_bytes(bytes([number]))
            scene = Scene(1, 0, 5, frames=list(map(str, frames)), frame_times=[1, 2, 3, 4])
            client = vlm.OllamaClient("http://localhost", "fake")
            with (
                patch.object(client, "chat", return_value=json.dumps(coarse)),
                patch.object(vlm, "_subject_visibility", return_value=visibility),
                patch.object(vlm, "_refine_action") as refine,
            ):
                result = vlm.analyze_scene(client, scene, content_language="en", sample_frames=lambda *_: [])
        self.assertEqual(refine.call_args.args[2]["text"], coarse["actions"][1]["text"])
        self.assertEqual(result["actions"], [coarse["actions"][1]["text"]])
        self.assertEqual(result["timed_actions"][0]["visibility_gap"], {"time": 1.5, "state": "occluded"})
        self.assertNotIn("visibility_gap", result["timed_actions"][1])

    def test_analyze_uses_verified_visibility_for_published_scene_facts(self):
        examples = (
            ("en", "red sign", "The sign remains continuously visible.", "It stays visible throughout.",
             "A cyclist passes nearby.", "The red sign is blocked from view.", "The red sign reappears."),
            ("zh", "红色标志", "红色标志全程清晰可见。", "它一直可见。", "一辆自行车经过。",
             "红色标志被挡住。", "红色标志重新出现。"),
        )
        for language, target, summary, claim, other, occlusion, returned in examples:
            with self.subTest(language=language), tempfile.TemporaryDirectory() as tmp:
                frame = Path(tmp) / "frame.jpg"
                frame.write_bytes(b"jpeg")
                scene = Scene(1, 0, 6, frames=[str(frame)], frame_times=[.5])
                visibility = {"target": target, "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": .5, "state": "visible"},
                ], "short_track": [
                    {"time": 1.5, "state": "occluded", "evidence": "A passerby covers the target."},
                    {"time": 2.7, "state": "reappeared", "evidence": "The same target is visible again."},
                ]}
                coarse = {"summary": summary, "details": [claim, other], "narration_hint": claim}
                client = vlm.OllamaClient("http://localhost", "fake")
                with (
                    patch.object(client, "chat", return_value=json.dumps(coarse)),
                    patch.object(vlm, "_subject_visibility", return_value=visibility),
                ):
                    result = vlm.analyze_scene(client, scene, content_language=language)
                self.assertEqual(result["summary"], occlusion)
                self.assertEqual(result["details"], [other, returned])
                self.assertEqual(result["narration_hint"], "")
                self.assertEqual(result["visibility"], visibility)

    def test_old_scene_facts_and_brief_cannot_override_a_visibility_gap(self):
        claim = "The sign never leaves view."
        detail = "The sign is red."
        scene = Scene(1, 0, 6, summary=claim, details=[detail], hint=claim, visibility={
            "target": "red sign", "anchor_frame": 1, "observations": [
                {"frame": 1, "time": .5, "state": "visible"},
                {"frame": 2, "time": 2.0, "state": "tracking_lost"},
            ],
        })
        self.assertNotIn(claim, _scene_table([scene], "en"))
        self.assertEqual(_facts_for_scene(scene, subjects=False), [detail])
        client = vlm.OllamaClient("http://localhost", "fake")
        response = json.dumps([{"id": 1, "evidence": [claim]}, {"id": 2, "evidence": [detail]}])
        with patch.object(client, "chat", return_value=response):
            accepted = _grounded_segments(
                client, [NarrationSegment(1, [1], claim), NarrationSegment(2, [1], detail)], {1: scene}, claim, "en",
            )
        self.assertEqual([segment.text for segment in accepted], [detail])

    def test_fixed_landmark_appearance_requires_stable_background(self):
        rng = np.random.default_rng(42)
        base = rng.integers(40, 230, (160, 240, 3), dtype=np.uint8)
        covered = base.copy()
        covered[44:64, 96:120] = (35, 62, 94)
        changed_scene = rng.integers(40, 230, base.shape, dtype=np.uint8)

        def frame(image):
            return 240, 160, image.tobytes()

        box = (400, 275, 500, 400)
        score = vlm._fixed_landmark_score
        self.assertGreater(score(frame(base), frame(base), box), .80)
        self.assertLess(score(frame(base), frame(covered), box), .40)
        self.assertIsNone(score(frame(base), frame(changed_scene), box))

    def test_separated_background_patches_can_survive_crowded_frames(self):
        rng = np.random.default_rng(173)
        anchor = rng.integers(35, 230, (180, 240, 3), dtype=np.uint8)
        crowded = rng.integers(35, 230, anchor.shape, dtype=np.uint8)
        crowded[:30, :30] = anchor[:30, :30]
        crowded[:30, -30:] = anchor[:30, -30:]
        crowded[-30:, -30:] = anchor[-30:, -30:]
        crowded[54:81, 96:120] = anchor[54:81, 96:120]
        box = (400, 300, 500, 450)
        first = (240, 180, anchor.tobytes())
        self.assertGreater(vlm._fixed_landmark_score(first, (240, 180, crowded.tobytes()), box), .81)
        crowded[54:81, 96:120] = 72
        self.assertLess(vlm._fixed_landmark_score(first, (240, 180, crowded.tobytes()), box), .40)

    def test_tiny_fragment_does_not_replace_the_projected_subject(self):
        times = (1.28, 1.52, 1.68, 1.84, 2.0)

        def capture(_, requested):
            return [(time, b"sample") for time in times]

        def matched(box):
            return {"identity": "same_subject", "box": box, "evidence": "Matching garment."}

        def hidden(box):
            return {
                "identity": "hidden", "box": box, "occluder": "near pedestrian",
                "evidence": "A near pedestrian crosses the tracked path.",
            }

        for blocker, expected in (
            ([210, 0, 760, 998], "occluded"), ([20, 0, 180, 998], "tracking_lost"),
        ):
            with self.subTest(blocker=blocker):
                views = {1: (.8, vlm._jpeg_data_uri(b"anchor")), 2: (2.0, vlm._jpeg_data_uri(b"end"))}
                tracking = {"anchor_box": [450, 20, 640, 995]}
                visibility = {"target": "walker", "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": .8, "state": "visible"},
                    {"frame": 2, "time": 2.0, "state": "tracking_lost"},
                ]}
                reviews = [
                    matched([410, 20, 600, 995]), matched([365, 30, 540, 995]),
                    hidden([440, 0, 990, 998]), hidden(blocker), hidden(blocker),
                ]
                retries = [matched([429, 852, 486, 1000]), {"identity": "unknown"}]
                with (
                    patch.object(vlm, "_review_images", side_effect=reviews),
                    patch.object(vlm, "_review_track_crop", side_effect=retries),
                    patch.object(vlm, "_review_track_blocker", return_value={"relation": "open"}),
                ):
                    vlm._refine_occlusion(
                        vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 2.25),
                        visibility, views, capture, "en", tracking=tracking, crop_frame=lambda raw, _: raw,
                    )
                track = visibility["short_track"]
                self.assertEqual(track[2]["state"], "tracking_lost")
                self.assertEqual(track[3]["state"], expected)
                self.assertEqual(visibility["observations"][-1]["state"], expected)
                if expected == "occluded":
                    self.assertEqual(track[3]["predicted_box"], (295, 30, 470, 995))

    def test_a_flatter_support_does_not_seed_a_lost_subject_track(self):
        reference = [300, 360, 675, 670]
        times = (1.04, 1.28, 1.44, 1.60, 1.76, 1.92, 2.08)
        for name, box, expected in (
            ("empty support", [270, 584, 750, 790], "tracking_lost"),
            ("same shape at a different scale", [325, 398, 629, 648], "visible"),
        ):
            with self.subTest(name=name):
                visibility = {"target": "held object", "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": .28, "state": "visible"},
                    {"frame": 2, "time": 2., "state": "tracking_lost"},
                ]}
                images = {1: (.28, vlm._jpeg_data_uri(b"anchor")), 2: (2., vlm._jpeg_data_uri(b"end"))}
                reviews = [{"identity": "same_subject", "box": [x + index for x in box],
                            "evidence": "A similar surface remains visible."} for index in range(len(times) + 1)]
                with patch.object(vlm, "_review_images", side_effect=reviews):
                    vlm._refine_occlusion(
                        vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 2.25), visibility, images,
                        lambda *_: [(time, b"sample") for time in times], "en", tracking={"anchor_box": reference},
                        crop_frame=lambda raw, _: raw,
                    )
                self.assertTrue(visibility["short_track"])
                self.assertEqual({row["state"] for row in visibility["short_track"]}, {expected})

    def test_source_frame_scan_overrides_false_visibility_and_records_tail_return(self):
        box = [400, 300, 500, 420]
        visibility = {"target": "street marker", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .25, "state": "visible"},
            {"frame": 2, "time": .80, "state": "visible"},
        ]}
        tracking = {"anchor_box": box, "observations": [{"frame": 2, "state": "visible", "box": box}]}
        evidence = {1: (.25, vlm._jpeg_data_uri(b".25")), 2: (.80, vlm._jpeg_data_uri(b".80"))}

        def capture(_, times):
            return [(time, str(time).encode()) for time in times]

        def measure(reference, current, focus):
            time = float(current[2])
            return .1 if .60 <= time < 1.1 else .99

        blocker = {"relation": "covers", "box": [390, 270, 515, 460],
                   "occluder": "passerby", "evidence": "The passerby physically covers the marker."}
        with (
            patch.object(vlm, "_fixed_landmark_score", side_effect=measure),
            patch.object(vlm, "_review_landmark_blocker", return_value=blocker),
        ):
            handled = vlm._refine_fixed_landmark(
                vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 1.4), visibility, evidence, capture,
                "en", tracking=tracking, crop_frame=lambda image, _: image, decode_rgb=lambda raw: (1, 1, raw),
            )
        self.assertTrue(handled)
        self.assertEqual(visibility["observations"][1]["state"], "occluded")
        returned = [item for item in visibility["short_track"] if item["state"] == "reappeared"]
        self.assertEqual(len(returned), 1)
        self.assertGreaterEqual(returned[0]["time"], 1.1)
