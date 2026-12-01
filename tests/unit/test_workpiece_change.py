"""Exercise localized changes on a registered workpiece surface."""
from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

import cv2
import numpy as np

from reachreel.engines import workpiece
from reachreel.engines.workpiece import SurfaceChange, SurfaceFrame, measure_workpiece_change


class WorkpieceChangeTests(unittest.TestCase):
    def test_tracked_change_requires_a_complete_surface_bridge(self):
        width, height = 240, 176
        noise = np.random.default_rng(47).integers(62, 190, (height, width), dtype=np.uint8)
        before = cv2.cvtColor(cv2.GaussianBlur(noise, (3, 3), .6), cv2.COLOR_GRAY2RGB)
        marked = before.copy()
        cv2.line(marked, (113, 87), (127, 87), (24, 24, 24), 3)
        cv2.line(marked, (120, 80), (120, 94), (24, 24, 24), 3)

        def picture(index, rgb):
            shifted = cv2.warpAffine(rgb, np.float32([[1, 0, index * 2], [0, 1, index]]), (width, height))
            return width, height, shifted.tobytes()

        times = [round(index * .08, 3) for index in range(10)]
        samples = [(time, picture(index, before if index < 5 else marked)) for index, time in enumerate(times)]
        witnesses = tuple((times[i], SurfaceFrame(samples[i][1], (110, 90, 900, 920), (420, 160, 480, 320),
                                                   (round((120 + 2 * i) * 1000 / width),
                                                    round((87 + i) * 1000 / height)))) for i in (0, 5, 9))
        result = workpiece.measure_tracked_workpiece_change(witnesses, samples)
        self.assertIsNotNone(result)
        self.assertGreater(result.changed_fraction, result.surrounding_fraction)
        self.assertIsNone(workpiece.measure_tracked_workpiece_change(witnesses, [*samples[:2], *samples[5:]]))

        transient = [(time, picture(index, before if index != 5 else marked)) for index, time in enumerate(times)]
        overwritten = (*witnesses[:2], (times[9], replace(witnesses[-1][1], frame=transient[-1][1])))
        self.assertIsNone(workpiece.measure_tracked_workpiece_change(overwritten, transient))

    def test_nearby_alignment_requires_support_on_both_sides_of_the_contact_point(self):
        frame = SurfaceFrame((320, 180, b""), (80, 120, 900, 800), (400, 150, 500, 400), (500, 400))
        candidate = SurfaceChange(12, 20, 100, .20, .03)
        with patch.object(workpiece, "_measure_at_point", side_effect=[None, candidate, candidate]) as measure:
            found = measure_workpiece_change(frame, frame, frame)
        self.assertEqual(found.alignment_offsets, ((-8, 0), (8, 0)))
        self.assertEqual([call.args[1].point for call in measure.call_args_list], [(500, 400), (492, 400), (508, 400)])

        with patch.object(workpiece, "_measure_at_point", side_effect=[None, candidate, None, None, None]):
            self.assertIsNone(measure_workpiece_change(frame, frame, frame))

    def test_local_change_survives_camera_motion_but_not_a_transient_patch(self):
        height, width = 180, 220
        texture = np.random.default_rng(31).integers(70, 180, (height, width), dtype=np.uint8)
        texture = cv2.GaussianBlur(texture, (3, 3), .65)
        original = cv2.cvtColor(texture, cv2.COLOR_GRAY2RGB)
        marked = original.copy()
        cv2.line(marked, (103, 90), (117, 90), (30, 30, 30), 3)
        cv2.line(marked, (110, 83), (110, 97), (30, 30, 30), 3)

        def frame(pixels, x=0, y=0, brightness=0):
            pixels = cv2.warpAffine(pixels, np.float32([[1, 0, x], [0, 1, y]]), (width, height))
            pixels = cv2.add(pixels, (brightness,) * 4)
            return SurfaceFrame(
                (width, height, pixels.tobytes()), (80, 100, 920, 900), (460, 200, 520, 360),
                (round((110 + x) * 1000 / width), round((90 + y) * 1000 / height)),
            )

        before, after = frame(original), frame(marked, 3, -2, 10)
        changed = measure_workpiece_change(before, after, frame(marked, 5, 1, 15))
        self.assertIsNotNone(changed)
        self.assertGreater(changed.changed_fraction, changed.surrounding_fraction)
        self.assertIsNone(measure_workpiece_change(before, after, frame(original, 5, 1, 15)))
        self.assertIsNone(measure_workpiece_change(before, frame(original, 3, -2, 10), frame(original, 5, 1, 15)))
