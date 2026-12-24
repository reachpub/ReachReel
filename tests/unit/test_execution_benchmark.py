"""Deterministic checks for the execution benchmark, independent of machine speed."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.benchmark_execution import benchmark_catalog, paired_measurements


class ExecutionBenchmarkTest(unittest.TestCase):
    def test_warmup_is_excluded_and_timing_order_alternates(self):
        order = []
        elapsed = iter([100, 900, 10, 12, 25, 20])

        def sample(observe):
            order.append(observe)
            return next(elapsed)

        result = paired_measurements(sample, pairs=2, budget=5, unit="percent")
        self.assertEqual(order, [False, True, False, True, True, False])
        self.assertEqual(result["off_ms"], 15)
        self.assertEqual(result["on_ms"], 18.5)
        self.assertEqual(result["paired_delta_ms"], 3.5)
        self.assertEqual(result["paired_delta_percent"], 22.5)
        self.assertFalse(result["within_budget"])

    def test_real_catalog_dispatch_calls_observer_only_in_enabled_arm(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.benchmark_execution.ExecutionObserver.observe") as observe,
        ):
            result = benchmark_catalog(Path(tmp), pairs=2, records=20)
            self.assertEqual(result["records"], 20)
            self.assertGreater(result["result_bytes"], 2000)
            self.assertEqual(observe.call_count, 3)
            for call in observe.call_args_list:
                self.assertEqual(call.args[0]["module_id"], "reel.catalog.pick")

    def test_disk_workload_publishes_the_selection_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp).resolve()
            result = benchmark_catalog(workdir, pairs=1, records=20, disk=True)
            self.assertEqual(result["records"], 20)
            selection = workdir / "selections" / "selection.json"
            self.assertEqual(len(json.loads(selection.read_text(encoding="utf-8"))["items"]), 20)
            self.assertTrue((workdir / "review.html").is_file())
