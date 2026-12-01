"""Regression tests for motion measured separately from camera travel."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from reachreel.domain.cuts import build_keep_cuts
from reachreel.domain.models import NarrationSegment, Scene, action_visibility_gap
from reachreel.engines import motion, vlm
from reachreel.engines.motion import _local_background, measure_subject_motion, project
from reachreel.generation.script import _grounded_segments, _scene_facts, narration_witness_ranges
from reachreel.media.evidence import _groups, export_scene_evidence
from reachreel.pipeline.orchestrator import _uncertain_visibility_spans
from reachreel.prompts import asserts_target_motion


class SubjectMotionTests(unittest.TestCase):
    def test_return_track_stops_when_earlier_foreground_changes_identity(self):
        width, height = 192, 144
        first = np.random.default_rng(21).integers(15, 140, (58, 74, 3), dtype=np.uint8)
        other = np.random.default_rng(61).integers(15, 140, first.shape, dtype=np.uint8)

        def frame(depth, texture):
            content = np.full((height, width, 3), 190, np.uint8)
            if depth:
                content[:depth, 56:130] = texture[-depth:]
            return width, height, content.tobytes()

        times = [(round(index * .04, 3), frame(depth, other if index < 7 else first))
                 for index, depth in enumerate([0] * 5 + [18, 22, 26, 30, 34, 38, 42, 46, 50, 54, 58])]
        proof = {"before": .16, "after": .20, "verified_at": .60, "verified_box": (292, 0, 677, 403)}
        track = motion.earlier_frame_return_identity(times, proof, "top")
        self.assertTrue(track)
        self.assertEqual(track[0][0], .28)
        self.assertTrue(all(time >= .28 for time, _ in track))

    def test_return_anchor_requires_an_uninterrupted_track_to_the_same_box(self):
        width, height = 192, 144
        textures = [np.random.default_rng(seed).integers(15, 140, (58, 74, 3), dtype=np.uint8) for seed in (25, 26)]
        frames = []
        for index, depth in enumerate([0] * 5 + [8, 14, 20, 26, 32, 38, 44, 50, 56, 58]):
            rgb = np.full((height, width, 3), 181, np.uint8)
            if depth:
                rgb[:depth, 14:88] = textures[0][-depth:]
                rgb[:depth, 107:181] = textures[1][-depth:]
            frames.append((round(index * .04, 3), (width, height, rgb.tobytes())))
        arrival = {"before": .16, "after": .20, "verified_at": .36, "verified_box": (73, 0, 458, 222)}
        candidate = (73, 0, 458, 403)
        self.assertTrue(motion.matches_frame_return_anchor(frames, arrival, "top", time=.56, box=candidate))
        self.assertFalse(motion.matches_frame_return_anchor(
            frames, arrival, "top", time=.56, box=(557, 0, 943, 403),
        ))
        self.assertFalse(motion.matches_frame_return_anchor(
            frames, arrival, "top", time=.56, box=(73, 500, 458, 900),
        ))
        sparse = [item for item in frames if item[0] not in (.44, .48)]
        self.assertFalse(motion.matches_frame_return_anchor(sparse, arrival, "top", time=.56, box=candidate))

    def test_earlier_return_can_place_narration_while_preserving_the_later_anchor(self):
        from reachreel.domain.models import NarrationSegment

        departure = {"edge": "top", "exit_scene": 1, "exit_anchor": .5, "exit_clear_at": .9}
        arrival = {**departure, "clear_before": 1.15, "before": 1.2, "after": 1.24,
                   "verified_at": 1.44, "identity_anchor_at": 1.8, "track_anchor_at": 2.0,
                   "verified_box": (200, 0, 500, 400),
                   "supporting_strips": 3, "matched_features": 8, "evidence": "Tracked foreground matches."}
        scene = Scene(1, 0., 3., visibility={"target": "coffee cup", "anchor_frame": 1,
                                            "observations": [], "frame_return": arrival})
        narration = NarrationSegment(1, [1], "The coffee cup reappears.")
        source, = next(iter(narration_witness_ranges(narration, {1: scene}).values()))
        self.assertEqual((source.start, source.playback_start, source.end), (1.2, 1.44, 2.0))
        group, = [group for group in _groups(scene) if group.kind == "frame_return"]
        self.assertIn(1.8, group.times)
        self.assertIn(2.0, group.times)
        retained, _ = build_keep_cuts([(0., 1.9)], 3.).project_scenes([scene])
        self.assertFalse(narration_witness_ranges(narration, {1: retained[0]}))

    def test_frame_return_requires_the_departed_foreground_at_the_edge(self):
        width, height = 192, 144
        background = np.full((height, width, 3), 181, np.uint8)

        def subject(seed):
            texture = np.random.default_rng(seed).integers(12, 151, (58, 74, 3), dtype=np.uint8)
            return cv2.GaussianBlur(texture, (5, 5), .8)

        def frame(texture=None, depth=0):
            rgb = background.copy()
            if texture is not None:
                rgb[:depth, 56:130] = texture[-depth:]
            return width, height, rgb.tobytes()

        anchor_box = (292, 0, 677, 403)
        departed = subject(23)
        clear = [frame()] * 3
        for name, texture, depths in (
            ("matched foreground", departed, [0, 0, 0, 0, 0, 0, 0, 0, 6, 12, 18, 24, 30, 36, 42, 48, 54, 58, 58]),
            ("different foreground", subject(24), [0, 0, 0, 0, 0, 0, 0, 0, 6, 12, 18, 24, 30, 36, 42, 48, 54, 58, 58]),
            ("uncovered in place", departed, [0] * 8 + [58] * 11),
        ):
            with self.subTest(name=name):
                samples = [(round(4 + index * .04, 3), frame(texture, depth) if depth else frame())
                           for index, depth in enumerate(depths)]
                proof = motion.measure_frame_return(frame(departed, 58), clear, samples, anchor_box, "top")
                if name == "matched foreground":
                    self.assertIsNotNone(proof)
                    self.assertEqual((proof["before"], proof["after"]), (4.28, 4.32))
                    self.assertGreater(proof["verified_at"], proof["after"])
                else:
                    self.assertIsNone(proof)

    def test_refines_frame_return_only_across_a_continuous_analysis_split(self):
        proof = {"edge": "top", "anchor": 1.44, "anchor_box": (300, 0, 640, 400), "before": 1.64,
                 "after": 1.68, "clear_at": 1.76, "supporting_strips": 3}
        left = Scene(1, 0, 3, source_end_kind="analysis_window", visibility={
            "target": "cup", "anchor_frame": 1, "frame_exit": proof, "observations": [
                {"frame": 1, "time": 1.44, "state": "visible"},
                {"frame": 2, "time": 2.0, "state": "tracking_lost"},
            ],
        })
        right = Scene(2, 3, 6, source_start_kind="analysis_window", visibility={
            "target": "cup", "anchor_frame": 1, "observations": [{"frame": 1, "time": 5.0, "state": "visible"}],
        })
        self.assertEqual(vlm._frame_return_seed(left, right), (proof, 5.0))
        right.picture_changes = [{"kind": "dissolve", "time": 3.9, "start": 3.8, "end": 4.0}]
        self.assertIsNone(vlm._frame_return_seed(left, right))
        right.picture_changes.clear()
        left.visibility["observations"][-1]["state"] = "occluded"
        self.assertIsNone(vlm._frame_return_seed(left, right))

    def test_differently_named_return_requires_the_later_anchor_box_and_a_matched_track(self):
        departure = {"edge": "top", "anchor": 1.44, "anchor_box": (300, 0, 640, 400), "before": 1.64,
                     "after": 1.68, "clear_at": 1.76, "supporting_strips": 3}
        arrival = {"clear_before": 4.0, "before": 4.08, "after": 4.12, "verified_at": 4.56,
                   "verified_box": (220, 0, 570, 390), "supporting_strips": 3, "matched_features": 9}
        left = Scene(1, 0, 3, source_end_kind="analysis_window", visibility={
            "target": "cup", "anchor_frame": 1, "frame_exit": departure,
            "observations": [{"frame": 1, "time": 1.44, "state": "visible"}],
        })
        right = Scene(2, 3, 6, source_start_kind="analysis_window", visibility={
            "target": "black cup", "anchor_frame": 1,
            "observations": [{"frame": 1, "time": 5.0, "state": "visible"}],
        })
        self.assertIsNone(vlm._frame_return_seed(left, right))
        right.visibility["anchor_box"] = (255, 90, 650, 490)
        seed = vlm._frame_return_seed(left, right)
        self.assertEqual(seed, (departure, 5.0))
        for linked in (False, True):
            with (
                self.subTest(linked=linked),
                patch.object(vlm, "measure_frame_return", return_value=arrival),
                patch.object(vlm, "earlier_frame_return_identity", return_value=[]),
                patch.object(vlm, "matches_frame_return_anchor", return_value=linked) as match,
                patch.object(vlm, "_same_subject_evidence", return_value="The rim matches.") as review,
            ):
                result = vlm._review_frame_return(
                    vlm.OllamaClient("http://localhost", "fake"), left, right, *seed,
                    sample_frames=lambda scene, _: (
                        [(1.44, b"frame")] if scene.id == 1 else [(4.56, b"frame"), (5.0, b"frame")]
                    ),
                    crop_frame=lambda data, _: data, decode_rgb=lambda _: (1, 1, b"RGB"), language="en",
                )
                self.assertEqual(match.call_args.kwargs, {"time": 5.0, "box": right.visibility["anchor_box"]})
                if linked:
                    self.assertEqual(result["track_anchor_at"], 5.0)
                    self.assertEqual(result["verified_at"], 4.56)
                    review.assert_called_once()
                else:
                    self.assertIsNone(result)
                    review.assert_not_called()

    def test_return_survives_the_analysis_cache_and_requires_kept_source_evidence(self):
        departure = {"edge": "top", "anchor": 1.44, "anchor_box": (300, 0, 640, 400), "before": 1.64,
                     "after": 1.68, "clear_at": 1.76, "supporting_strips": 3}
        arrival = {"edge": "top", "exit_scene": 1, "exit_anchor": 1.44, "exit_clear_at": 1.76,
                   "clear_before": 4.0, "before": 4.08, "after": 4.12, "verified_at": 4.56,
                   "verified_box": (220, 0, 570, 390), "supporting_strips": 3, "matched_features": 9,
                   "evidence": "The print and rim match."}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "frame.jpg"
            image.write_bytes(b"frame")

            def pair():
                return [Scene(1, 0, 3, frames=[str(image)], frame_times=[1.44], source_end_kind="analysis_window"),
                        Scene(2, 3, 6, frames=[str(image)], frame_times=[5.0], source_start_kind="analysis_window")]

            def coarse(_, scene, **_options):
                visibility = {"target": "cup", "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": scene.frame_times[0], "state": "visible"},
                ]}
                if scene.id == 1:
                    visibility["frame_exit"] = departure
                return {"visibility": visibility}

            options = {"base_url": "http://localhost", "model": "fake", "workers": 1, "content_language": "en",
                       "sample_frames": lambda *_: [], "crop_frame": lambda *_: None, "decode_rgb": lambda _: None,
                       "cache_path": root / "cache.json"}
            with (patch.object(vlm, "analyze_scene", side_effect=coarse) as analysis,
                  patch.object(vlm, "_review_frame_return", return_value=arrival) as review):
                for windows in (pair(), pair()):
                    self.assertEqual(vlm.analyze_scenes(windows, **options), [])
                    current = windows[1]
                    self.assertEqual(json.dumps(current.visibility["frame_return"], sort_keys=True),
                                     json.dumps(arrival, sort_keys=True))
                    self.assertEqual(current.visibility_returns(current.visibility), [(4.08, 4.56)])
                    action = {"subject": "cup", "text": "The cup moves.", "start": 4.12, "end": 4.52,
                              "from_frame": 1, "to_frame": 1}
                    self.assertEqual(action_visibility_gap(action, current.visibility),
                                     {"time": 4.12, "state": "tracking_lost"})
                    self.assertIsNone(action_visibility_gap({**action, "start": 4.56, "end": 5}, current.visibility))
                    fact = "The cup reappears."
                    self.assertIn(fact, _scene_facts([2], {2: current}))
                    kept, dropped = build_keep_cuts([(0, 6)], 6).project_scenes(windows)
                    self.assertEqual(dropped, set())
                    self.assertIn(fact, _scene_facts([2], {2: kept[1]}))
                    for ranges in ([(1.46, 6)], [(0, 2.5), (3, 6)], [(0, 4.56)]):
                        projected, _ = build_keep_cuts(ranges, 6).project_scenes(windows)
                        self.assertNotIn(fact, _scene_facts([2], {scene.id: scene for scene in projected}))
                self.assertEqual(analysis.call_count, 2)
                review.assert_called_once()

            group, = _groups(current)
            self.assertEqual(group.kind, "frame_return")
            self.assertEqual(group.times, (1.44, 1.76, 4.0, 4.08, 4.12, 4.56))
            valid, encoded = cv2.imencode(".jpg", np.zeros((24, 24, 3), np.uint8))
            self.assertTrue(valid)

            def decode(_, scope, requests, *, width):
                return [(time, encoded.tobytes()) for time in (round(t + .000501, 3) for t in requests)
                        if scope.start <= time < scope.end]

            with patch("reachreel.media.evidence.sample_source_frames", side_effect=decode):
                item, = export_scene_evidence(root / "source.mp4", current, root)
            self.assertTrue((root / item["image"]).is_file())
            self.assertTrue(all(frame["status"] == "available" for frame in item["frames"]))

    def test_frame_exit_requires_outward_shrink_and_sustained_clearance(self):
        width, height = 160, 120
        anchor = (0, 180, 313, 820)
        for name, visible_widths, expected in (
            ("left exit", [50, 46, 41, 35, 29, 23, 17, 9, 0, 0, 0, 0], (.28, .32)),
            ("occluded in place", [50] * 8 + [0] * 4, None),
            ("brief loss", [50, 46, 41, 35, 29, 23, 17, 9, 0, 9, 24, 30], None),
        ):
            with self.subTest(name=name):
                frames = []
                for index, count in enumerate(visible_widths):
                    rgb = np.full((height, width, 3), 180, np.uint8)
                    rgb[22:98, :count] = (35, 51, 83)
                    frames.append((round(index * .04, 3), (width, height, rgb.tobytes())))
                measured = motion.measure_frame_exit(frames, anchor, "left")
                if expected is None:
                    self.assertIsNone(measured)
                else:
                    self.assertEqual((measured["before"], measured["after"]), expected)
                    self.assertEqual((measured["edge"], measured["clear_at"]), ("left", .4))

    def test_exit_edge_uses_the_outgoing_direction(self):
        edge = motion.outgoing_frame_edge
        self.assertEqual(edge((0, 0, 234, 997), (0, 0, 175, 997)), "left")
        self.assertIsNone(edge((408, 0, 600, 997), (363, 67, 540, 997)))
        self.assertIsNone(edge((430, 100, 590, 920), (650, 496, 806, 908)))

    def test_frame_exit_recovers_from_a_clipped_final_subject_box(self):
        first = (0, 0, 380, 997)
        last_full = (0, 0, 313, 997)
        fragment = (0, 498, 172, 999)
        self.assertEqual(motion.outgoing_frame_edge(first, last_full), "left")
        self.assertEqual(motion.outgoing_frame_edge(last_full, fragment), "bottom")
        frames = {}
        for index, visible_width in enumerate([50, 46, 41, 35, 29, 23, 17, 9, 0, 0, 0, 0]):
            pixels = np.full((120, 160, 3), 180, np.uint8)
            pixels[22:98, :visible_width] = (35, 51, 83)
            frames[round(1.44 + index * .04, 3)] = (160, 120, pixels.tobytes())

        def sample(_scene, requests):
            times = [round(time + .00049, 3) for time in requests]
            return [(time, str(time).encode()) for time in times if time in frames]

        for occluded in (False, True):
            with self.subTest(occluded=occluded):
                observations = [
                    {"frame": 1, "time": 1.2, "state": "visible"},
                    {"frame": 2, "time": 1.76, "state": "tracking_lost"},
                ]
                if occluded:
                    observations.append({"frame": 3, "time": 1.80, "state": "occluded"})
                visibility = {"target": "person", "anchor_frame": 1, "observations": observations, "short_track": [
                    {"time": 1.20, "state": "visible", "box": first},
                    {"time": 1.44, "state": "visible", "box": last_full},
                    {"time": 1.60, "state": "visible", "box": fragment},
                ]}
                vlm._refine_frame_exit(
                    vlm.OllamaClient("http://localhost", "fake"), Scene(1, 0, 3), visibility, {}, {},
                    sample, lambda data: frames[float(data)], "en", lift=None, crop_frame=None,
                )
                if occluded:
                    self.assertNotIn("frame_exit", visibility)
                else:
                    measured = visibility["frame_exit"]
                    self.assertEqual((measured["edge"], measured["anchor_box"]), ("left", last_full))
                    self.assertEqual((measured["before"], measured["after"]), (1.72, 1.76))

    def test_analysis_exports_frame_exit_evidence_and_keeps_loss_protection(self):
        first = (0, 15, 234, 950)
        last = (0, 15, 175, 950)
        visibility = {"target": "person", "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .2, "state": "visible"},
            {"frame": 2, "time": 1.8, "state": "tracking_lost"},
        ], "short_track": [
            {"time": 1.2, "state": "visible", "box": first},
            {"time": 1.44, "state": "visible", "box": last},
            {"time": 1.8, "state": "tracking_lost"},
        ]}
        proof = {"edge": "left", "anchor": 1.44, "anchor_box": last, "before": 1.64,
                 "after": 1.68, "clear_at": 1.76, "supporting_strips": 3}
        client = vlm.OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "frame.jpg"
            image.write_bytes(b"picture")
            scene = Scene(1, 0, 3, frames=[str(image), str(image)], frame_times=[.2, 1.8])
            with (
                patch.object(client, "chat", return_value=json.dumps({"summary": "A person walks past."})),
                patch.object(vlm, "_subject_visibility", return_value=visibility),
                patch.object(vlm, "measure_frame_exit", return_value=proof) as measure,
            ):
                result = vlm.analyze_scene(client, scene, sample_frames=lambda *_: [(1.44, b"picture")],
                                           decode_rgb=lambda _: (1, 1, b"RGB"))
        self.assertEqual(measure.call_args.args[1:], (last, "left"))
        self.assertEqual(result["visibility"]["frame_exit"], proof)
        self.assertEqual(result["visibility"]["observations"][-1]["state"], "tracking_lost")
        vlm._apply(scene, result)
        exit_group, = [group for group in _groups(scene) if group.kind == "frame_exit"]
        self.assertEqual(exit_group.times, (1.44, 1.64, 1.68, 1.76))
        self.assertEqual(exit_group.details["edge"], "left")
        action = {"subject": "person", "text": "The person moves.", "start": 1.60, "end": 1.75,
                  "from_frame": 1, "to_frame": 2}
        self.assertEqual(action_visibility_gap(action, scene.visibility), {"time": 1.68, "state": "tracking_lost"})
        self.assertEqual(_uncertain_visibility_spans(scene), [(1.64, 3)])

    def test_camera_proof_sanitizes_summary_details_and_narration(self):
        summary = "切甜薯的刀在砧板上缓慢移动。"
        camera_prose = "镜头向前移动，刀在砧板上。"
        self.assertTrue(asserts_target_motion(summary, "刀"))
        self.assertTrue(asserts_target_motion("The person moves the knife.", "the knife"))
        self.assertFalse(asserts_target_motion(camera_prose, "刀"))
        self.assertFalse(asserts_target_motion("The camera moves past the knife.", "knife"))
        self.assertFalse(asserts_target_motion("The knife does not move.", "knife"))
        self.assertFalse(asserts_target_motion("刀没有移动，镜头在横移。", "刀"))
        target = "刀"
        overview = {"summary": summary, "details": [summary, camera_prose], "narration_hint": summary, "tracking": {
            "target": target, "anchor_frame": 1, "anchor_box": [240, 310, 620, 690],
        }}
        visibility = {"target": target, "anchor_frame": 1, "observations": [
            {"frame": 1, "time": .1, "state": "visible"}, {"frame": 2, "time": 1.2, "state": "tracking_lost"},
        ]}
        measured = {"before": .1, "after": 1.2, "box_before": (240, 310, 620, 690),
                    "box_after": (270, 310, 650, 690), "samples": 11,
                    "camera_motion_px": 21., "raw_motion_px": 22., "relative_motion_px": 1.}
        client = vlm.OllamaClient("http://localhost", "fake")
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{index}.jpg" for index in range(2)]
            for i, path in enumerate(paths):
                path.write_bytes(bytes([i]))
            scene = Scene(1, 0, 2, frames=list(map(str, paths)), frame_times=[.1, 1.2])
            with (
                patch.object(client, "chat", return_value=json.dumps(overview)),
                patch.object(vlm, "_subject_visibility", return_value=visibility),
                patch.object(vlm, "_review_camera_only_motion", return_value=measured),
            ):
                result = vlm.analyze_scene(client, scene, sample_frames=lambda *_: [], decode_rgb=lambda _: None)
        self.assertNotEqual(result["summary"], summary)
        self.assertEqual(result["details"], [camera_prose])
        self.assertEqual(result["narration_hint"], "")
        self.assertEqual(result["visibility"]["camera_only_motion"], measured)
        vlm._apply(scene, result)
        scene.summary = summary
        self.assertNotIn(summary, _scene_facts([1], {1: scene}))
        with patch.object(client, "chat") as chat:
            self.assertEqual(_grounded_segments(client, [NarrationSegment(1, [1], summary)], {1: scene}, summary, "zh"), [])
        chat.assert_not_called()

    def test_distinguishes_camera_only_motion_from_static_unknown_and_real_object_motion(self):
        for camera, subject, hidden, expected in ((3, 0, None, True), (0, 0, None, False),
                                                  (-3, 6, None, False), (3, 0, 4, False)):
            with self.subTest(camera=camera, subject=subject, hidden=hidden):
                frames, box = self._frames(camera=camera, subject=subject, hidden=hidden)
                measured = motion.measure_camera_only_motion(frames, box)
                self.assertEqual(measured is not None, expected)
                if measured:
                    self.assertAlmostEqual(measured["camera_motion_px"], 24, delta=4)
                    self.assertLess(measured["relative_motion_px"], 1)
                    self.assertEqual(measured["after"], frames[-1][0])

    def test_measures_subject_movement_through_opposing_camera_motion(self):
        frames, box = self._frames(camera=-3, subject=6)
        motion = measure_subject_motion(frames, box)
        self.assertIsNotNone(motion)
        self.assertLess(motion["raw_motion_px"], motion["relative_motion_px"])
        self.assertAlmostEqual(motion["relative_motion_px"], 48, delta=4)
        self.assertAlmostEqual(motion["camera_motion_px"], 24, delta=4)
        self.assertEqual((motion["before"], motion["after"]), (0.0, 1.0))

    def test_declines_camera_only_motion_and_lost_subject(self):
        for camera, subject, hidden in ((3, 0, None), (0, 5, 4)):
            with self.subTest(camera=camera, subject=subject, hidden=hidden):
                frames, box = self._frames(camera=camera, subject=subject, hidden=hidden)
                self.assertIsNone(measure_subject_motion(frames, box))

    def test_background_loss_keeps_only_the_measured_prefix(self):
        frames, box = self._frames(camera=-3, subject=6)
        steps = iter(range(len(frames) - 1))

        def background(old, new, region, size):
            return _local_background(old, new, region, size) if next(steps) < 5 else None

        with patch("reachreel.engines.motion._local_background", side_effect=background):
            evidence = measure_subject_motion(frames, box)
        self.assertIsNotNone(evidence)
        self.assertEqual((evidence["before"], evidence["after"], evidence["samples"]), (0, .625, 6))
        self.assertAlmostEqual(evidence["relative_motion_px"], 30, delta=4)

    def test_background_fit_uses_agreement_between_disjoint_regions(self):
        image = np.zeros((256, 320), dtype=np.uint8)
        box = np.array([120, 92, 180, 156])
        size = box[2:] - box[:2]
        center = (box[:2] + box[2:]) / 2
        points_by_region = [
            np.array([(x + dx, y + dy) for dy in (0, 9, 18) for dx in (0, 6, 13, 22)][:count])
            for x, y, count in ((72, 55, 8), (197, 55, 8), (72, 171, 12), (197, 171, 12))
        ]
        points = np.vstack(points_by_region).astype(np.float32)
        for shifts, expected in (
            (((3, -2), (3, -2), (-8, 6), (8, 4)), (3, -2)),
            (((3, -2), (-4, -6), (-8, 6), (8, 4)), None),
            (((3, -2), (3, -2), (-8, 6), (-8, 6)), None),
        ):
            with self.subTest(shifts=shifts):
                observed = np.vstack([group + shift for group, shift in zip(points_by_region, shifts, strict=True)])
                with (
                    patch("reachreel.engines.motion.cv2.goodFeaturesToTrack", return_value=points.reshape(-1, 1, 2)),
                    patch("reachreel.engines.motion._flow_points",
                          return_value=(observed.astype(np.float32), np.ones(len(points), dtype=bool))),
                ):
                    transform = _local_background(image, image, box, size)
                if expected is None:
                    self.assertIsNone(transform)
                else:
                    self.assertIsNotNone(transform)
                    np.testing.assert_allclose(project(transform, center) - center, expected, atol=.2)

    @staticmethod
    def _frames(*, camera, subject, hidden=None):
        rng = np.random.default_rng(781)
        width, height = 320, 256
        background = cv2.GaussianBlur(rng.integers(25, 230, (height, width), dtype=np.uint8), (5, 5), 1)
        foreground = rng.integers(40, 220, (64, 56), dtype=np.uint8)
        frames = []
        for i in range(9):
            image = background.copy()
            if hidden is None or i < hidden:
                left = 110 + i * subject
                image[92:156, left:left + 56] = foreground
            matrix = np.float32([[1, 0, camera * i], [0, 1, 0]])
            moved = cv2.warpAffine(image, matrix, (width, height), borderMode=cv2.BORDER_REFLECT)
            rgb = cv2.cvtColor(moved, cv2.COLOR_GRAY2RGB)
            frames.append((i * .125, (width, height, rgb.tobytes())))
        box = (round(110 * 1000 / width), round(92 * 1000 / height),
               round(166 * 1000 / width), round(156 * 1000 / height))
        return frames, box
