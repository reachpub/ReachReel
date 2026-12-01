"""Regression tests for geometry-based first blade contact."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import cv2
import numpy as np

from reachreel.engines import blade_geometry
from reachreel.engines.blade_geometry import (
    BladePosition,
    first_contact,
    measure_blade_position,
    measure_contour_blade_position,
)


class BladeGeometryTests(unittest.TestCase):
    def test_cut_reanchoring_requires_agreement_between_two_blade_points(self):
        box = (200, 200, 600, 600)
        frames = [(0., (1, 1, b"\x00" * 3))]
        coarse = blade_geometry.CutEntry(.24, .40, box, box, box, box, 0., 10., (b"", b""))
        earlier = blade_geometry.CutEntry(
            .08, .40, box, box, box, box, 0., 17., (b"", b""),
            {"before": .08, "after": .12, "evidence": "First blade point."},
        )
        later = blade_geometry.CutEntry(
            .10, .40, box, box, box, box, 0., 16., (b"", b""),
            {"before": .10, "after": .16, "evidence": "Second blade point."},
        )
        separated = blade_geometry.CutEntry(
            .12, .40, box, box, box, box, 0., 15., (b"", b""),
            {"before": .12, "after": .20, "evidence": "Different onset."},
        )
        with patch.object(blade_geometry, "_blade_edge_anchors", return_value=((250, 250), (255, 255))):
            with patch.object(blade_geometry, "_measure_cut_entry", side_effect=[coarse, earlier, later]):
                recovered = blade_geometry.measure_cut_entry(frames, box, box, (200, 200))
            self.assertEqual((recovered.contact["before"], recovered.contact["after"]), (.08, .16))
            with patch.object(blade_geometry, "_measure_cut_entry", side_effect=[coarse, earlier, separated]):
                self.assertIs(blade_geometry.measure_cut_entry(frames, box, box, (200, 200)), coarse)

    def test_blade_anchors_follow_a_supported_strip_into_the_workpiece(self):
        width, height = 320, 200
        image = np.full((height, width, 3), 170, np.uint8)
        image[105:185, 159:246] = (212, 195, 162)
        tool = (205, 145, 685, 790)
        workpiece = (496, 525, 769, 925)
        without_blade = (width, height, image.tobytes())
        cv2.fillConvexPoly(image, np.array([[68, 38], [81, 26], [211, 138], [200, 151]]), (76, 80, 92))
        frame = (width, height, image.tobytes())
        anchors = blade_geometry._blade_edge_anchors(frame, workpiece, tool)
        self.assertEqual(len(anchors), 2)
        self.assertNotEqual(*anchors)
        for x, y in anchors:
            self.assertGreater(x, workpiece[0])
            self.assertGreater(y, workpiece[1])
            self.assertLess(np.max(image[round(y * height / 1000), round(x * width / 1000)]), 100)
        self.assertFalse(blade_geometry._blade_edge_anchors(without_blade, workpiece, tool))

    def test_contact_can_move_past_an_early_clear_view_only_with_a_measured_gap(self):
        boundary = getattr(blade_geometry, "_contact_boundary", None)
        self.assertIsNotNone(boundary)
        times = [1.60, 1.64, 1.68, 1.72, 1.76]
        support = {
            1.60: (0., 0., -.11),
            1.64: (0., 0., -.08),
            1.68: (.004, .08, -.04),
            1.72: (.012, .16, -.02),
            1.76: (.026, .21, 0.),
        }
        contact = boundary(times, [support, support])
        self.assertEqual((contact["before"], contact["after"]), (1.64, 1.72))
        no_gap = {**support, 1.64: (0., 0., -.04)}
        self.assertIsNone(boundary(times, [support, no_gap]))
        missing = {time: measure for time, measure in support.items() if time != 1.68}
        self.assertIsNone(boundary(times, [support, missing]))
        early_contact = {**support, 1.68: (.007, .08, -.04)}
        contact = boundary(times, [support, early_contact])
        self.assertEqual((contact["before"], contact["after"]), (1.64, 1.72))
        conflicting_clear = {**support, 1.68: (0., 0., -.08)}
        self.assertIsNone(boundary(times, [conflicting_clear, early_contact]))

    def test_local_workpiece_registration_anchors_away_from_the_blade(self):
        refine = getattr(blade_geometry, "_locally_registered_food", None)
        self.assertIsNotNone(refine)
        rng = np.random.default_rng(588)
        height, width = 170, 240
        texture = rng.integers(125, 218, (85, 86, 1), dtype=np.uint8)
        matrix = np.eye(2, 3)
        frames = []
        poses = {}
        for index, (x, y) in enumerate([(104, 52), (105, 51), (107, 49), (108, 48)]):
            image = np.full((height, width, 3), 65, dtype=np.uint8)
            image[y:y + 85, x:x + 86] = texture
            if index >= 2:
                image[y + 8:y + 66, 78:x + 28] = (85, 93, 105)
            time = round(index * .04, 3)
            food_pose = matrix.copy()
            if index >= 2:
                food_pose[:, 2] = (9, 7)
            frames.append((time, (width, height, image.tobytes())))
            poses[time] = food_pose, matrix

        result = refine(frames, poses, 1, np.array([105, 51, 191, 136]), np.array([92, 93]))
        for time, expected in ((0., [-1, 1]), (.08, [2, -2]), (.12, [3, -3])):
            np.testing.assert_allclose(result[time][0][:, 2], expected, atol=1)
        vanished = np.full((height, width, 3), 65, dtype=np.uint8)
        frames[2] = (.08, (width, height, vanished.tobytes()))
        result = refine(frames, poses, 1, np.array([105, 51, 191, 136]), np.array([92, 93]))
        self.assertNotIn(.08, result)

    def test_short_entry_locates_the_first_sustained_outline_interruption(self):
        width, height = 240, 180
        rng = np.random.default_rng(331)
        texture = rng.integers(-16, 17, (height, width, 1), dtype=np.int16)
        board = np.uint8(np.array([155, 102, 95]) + texture)
        food = np.uint8(np.array([207, 183, 141]) + texture[68:132, 135:200])
        blade = np.uint8(np.array([82, 95, 125]) + texture[76:104, 49:129])

        def recording(advance, *, shadow=False):
            frames = []
            for index, shift in enumerate(advance):
                image = board.copy()
                image[68:132, 135:200] = food
                if shadow and index >= 3:
                    image[76:104, 135:155] = np.uint8(food[8:36, :20].astype(float) * .80)
                left = 49 + shift
                image[76:104, left:left + blade.shape[1]] = blade
                image = np.roll(image, index - 10, axis=1)
                frames.append((round(index * .04, 3), (width, height, image.tobytes())))
            return frames

        def measure(shifts, **options):
            final_tip = 128 + shifts[-1]
            return blade_geometry.measure_cut_entry(
                recording(shifts, **options), (563, 378, 834, 733),
                (round((final_tip - 79) * 1000 / width), 422, round((final_tip + 1) * 1000 / width), 578),
                (round(final_tip * 1000 / width), 489),
            )

        confirmed = measure([0, 0, 3, 6, 9, 12, 15, 18, 21, 24, 28])
        self.assertIsNotNone(confirmed)
        self.assertIsNotNone(confirmed.contact)
        self.assertLessEqual(confirmed.contact["before"], .16)
        self.assertGreaterEqual(confirmed.contact["after"], .16)
        self.assertLessEqual(confirmed.contact["after"] - confirmed.contact["before"], .085)
        stalled = measure([0, 0, 3, 6, 9, 9, 9, 9, 9, 10, 14])
        self.assertIsNotNone(stalled)
        self.assertIsNone(stalled.contact)
        self.assertIsNone(measure([3] * 11, shadow=True))

    def test_shadow_darkening_alone_is_not_outline_replacement(self):
        reference = np.full((110, 160, 3), 150, dtype=np.uint8)
        reference[40:91, 60:121] = 195
        mask = np.zeros(reference.shape[:2], np.uint8)
        mask[40:91, 60:121] = 1
        contour = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        original = cv2.cvtColor(reference, cv2.COLOR_RGB2LAB).astype(np.float32)
        tip = np.array([63, 64])
        axis = np.array([1, 0])
        shadow = reference.copy()
        shadow[60:69, 28:50] = 80
        shadow[60:69, 60:69] = 103
        self.assertEqual(blade_geometry._contact_support(shadow, original, contour, tip, axis, 50), (0., 0.))
        blade = reference.copy()
        blade[60:69, 28:69] = (80, 100, 132)
        area, depth = blade_geometry._contact_support(blade, original, contour, tip, axis, 50)
        self.assertGreater(area, .006)
        self.assertGreater(depth, .04)

    def test_local_motion_proposes_two_separate_windows_under_camera_travel(self):
        rng = np.random.default_rng(41)
        board = cv2.GaussianBlur(rng.integers(105, 240, (180, 240), dtype=np.uint8), (5, 5), 0)
        tool = rng.integers(10, 90, (33, 64), dtype=np.uint8)
        size = (240, 180)
        positions = [65] * 5 + [73, 81, 89, 97, 105] + [105] * 9 + [97, 89, 81, 73, 65] + [65] * 4

        def recording(shifts):
            frames = []
            for index, y in enumerate(shifts):
                sample = board.copy()
                sample[y:y + 33, 72:136] = tool
                transform = np.array([[1, 0, index / 3], [0, 1, index / 2]], dtype=np.float32)
                image = cv2.warpAffine(sample, transform, size, borderMode=cv2.BORDER_REFLECT_101)
                frames.append((round(index * .04, 3), (*size, np.repeat(image[:, :, None], 3, axis=2).tobytes())))
            return frames

        box = (310, 350, 610, 690)
        windows = blade_geometry.cut_motion_windows(recording(positions), box)
        self.assertEqual(len(windows), 2)
        self.assertTrue(.2 <= windows[0].peak <= .36)
        self.assertTrue(.76 <= windows[1].peak <= .92)
        self.assertEqual(blade_geometry.cut_motion_windows(recording(positions), box, covered=((.1, .45),)),
                         windows[1:])
        self.assertEqual(blade_geometry.cut_motion_windows(recording([65] * len(positions)), box), [])

    def test_piece_release_requires_a_visible_gap_and_independent_motion(self):
        measure = getattr(blade_geometry, "first_piece_separation", None)
        self.assertIsNotNone(measure)
        y, x = np.ogrid[:200, :240]
        board = np.full((200, 240, 3), (175, 135, 65), dtype=np.uint8)
        board[(x - 112) ** 2 + (y - 95) ** 2 <= 38 ** 2] = (116, 90, 33)
        board[38:151, 150:156] = (40, 40, 210)
        box = (308, 285, 624, 665)

        def frame(time, center=None):
            image = board.copy()
            if center is not None:
                image[(x - center[0]) ** 2 + (y - center[1]) ** 2 <= 12 ** 2] = (185, 155, 117)
            return time, (240, 200, image.tobytes()), box

        before = [frame(1.0), frame(1.042)]
        boundary = measure([*before, frame(1.083, (175, 94)), frame(1.125, (182, 98))])
        self.assertEqual((boundary["before"], boundary["after"]), (1.042, 1.083))
        self.assertIsNone(measure([*before, frame(1.083, (175, 94)), frame(1.125, (175, 94))]))
        self.assertIsNone(measure([*before, frame(1.083, (166, 94)), frame(1.125, (166, 101))]))

    def test_luminance_outline_measures_a_gray_workpiece_with_a_blue_blade(self):
        y, x = np.ogrid[:200, :240]
        fruit = (x - 116) ** 2 + (y - 95) ** 2 <= 40 ** 2
        reference = np.full((200, 240, 3), 170, dtype=np.uint8)
        reference[fruit] = 82
        frame = (240, 200, reference.tobytes())
        values = []
        for edge in (174, 146, 130):
            current = reference.copy()
            current[31:160, edge:edge + 8] = (40, 40, 210)
            position = measure_contour_blade_position((240, 200, current.tobytes()), frame, (317, 275, 650, 675))
            self.assertIsNotNone(position)
            self.assertEqual(position.edge_box[0], round(edge * 1000 / 240))
            values.append(position.gap)
        self.assertGreater(values[0], 0.12)
        self.assertLess(abs(values[1]), 0.16)
        self.assertLess(values[2], -0.20)

    def test_contour_entry_can_progress_across_one_additional_frame(self):
        observations = [(0.709, BladePosition(64, 0.22)), (0.751, BladePosition(62, 0.07)),
                        (0.792, BladePosition(54, -0.18)), (0.834, BladePosition(47, -0.28))]
        self.assertIsNone(first_contact(observations))
        boundary = first_contact(observations, max_span=0.13)
        self.assertEqual((boundary["before"], boundary["after"]), (0.709, 0.834))

    def test_measures_projected_edge_relative_to_the_workpiece(self):
        y, x = np.ogrid[:200, :240]
        fruit = (x - 116) ** 2 + (y - 95) ** 2 <= 40 ** 2
        box = (317, 275, 650, 675)
        positions = []
        for x_edge in (182, 153, 142):
            image = np.full((200, 240, 3), (175, 135, 65), dtype=np.uint8)
            image[fruit] = (205, 76, 31)
            image[31:160, x_edge:x_edge + 3] = (117, 46, 24)
            image[31:160, x_edge + 3:x_edge + 8] = (191, 96, 37)
            positions.append(measure_blade_position((240, 200, image.tobytes()), box))
        clear, tangent, crossing = positions
        self.assertIsNotNone(clear)
        self.assertIsNotNone(tangent)
        self.assertIsNotNone(crossing)
        self.assertGreater(clear.gap, 0.12)
        self.assertLess(abs(tangent.gap), 0.16)
        self.assertLess(crossing.gap, -0.20)
        self.assertIsNotNone(first_contact(list(zip((1.041, 1.083, 1.125), positions, strict=True))))

    def test_brackets_contact_between_visible_separation_and_continued_entry(self):
        clear = BladePosition(42, 0.32)
        tangent = BladePosition(39, -0.12)
        entering = BladePosition(36, -0.29)
        samples = [(2.502, clear), (2.544, tangent), (2.586, entering)]
        boundary = first_contact(samples)
        self.assertEqual((boundary["before"], boundary["after"]), (2.502, 2.586))
        self.assertIn("2.544", boundary["evidence"])
        for uncertain in (
            [(2.502, clear), (2.544, None), (2.586, entering)],
            [(2.502, clear), (2.544, tangent), (2.586, clear)],
            [(2.502, clear), (2.544, tangent), (2.586, BladePosition(90, -0.30))],
            [(2.502, clear), (2.544, tangent), (2.627, entering)],
            [(2.502, clear), (2.544, tangent), (2.586, BladePosition(39, -0.13))],
        ):
            with self.subTest(samples=uncertain):
                self.assertIsNone(first_contact(uncertain))
