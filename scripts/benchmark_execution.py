"""Measure the cost of optional Core observation without models or user media.

Run `python scripts/benchmark_execution.py` from a development checkout.
The cold sample includes interpreter startup, the status CLI and process exit.
Warm samples exercise the registered pick capability. The disk workload ranks
a generated catalog and writes real selection and review files. The inline
workload stubs the service to stress large results independently of disk I/O.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Any, Literal
from unittest.mock import patch

from reachreel import __version__
from reachreel.capabilities import create_runtime
from reachreel.capabilities.outcomes import ExecutionObserver
from reachreel.core.util import atomic_write_json, atomic_write_text, run
from reachreel.domain.catalog import (
    CATALOG_SCHEMA_VERSION,
    Catalog,
    CatalogItem,
    CatalogSource,
    SelectionEntry,
    TechnicalMetrics,
)
from reachreel.pipeline.catalog import CatalogPipeline

_COLD_STATUS = """
import sys
from contextlib import closing
from reachreel.capabilities import create_runtime
from reachreel.capabilities.outcomes import ExecutionObserver
from reachreel.cli.root import build_cli

observers = (ExecutionObserver(),) if sys.argv[1] == "on" else ()
with closing(create_runtime(outcome_observers=observers)) as runtime:
    cli, _ = build_cli(runtime)
    cli.main(args=["--ui-language", "en", "status", sys.argv[2], "--format", "json"],
             prog_name="reachreel", standalone_mode=False)
"""


def paired_measurements(
    sample: Callable[[bool], float], *, pairs: int, budget: float, unit: Literal["ms", "percent"],
) -> dict[str, Any]:
    """Warm each arm once. Compare each measurement with its adjacent control."""
    sample(False)
    sample(True)
    off: list[float] = []
    on: list[float] = []
    for index in range(pairs):
        for enabled in ((False, True) if index % 2 == 0 else (True, False)):
            (on if enabled else off).append(sample(enabled))
    delta = median(b - a for a, b in zip(off, on, strict=True))
    percent = median(100 * (b - a) / a for a, b in zip(off, on, strict=True))
    return {
        "off_ms": round(median(off), 4),
        "on_ms": round(median(on), 4),
        "paired_delta_ms": round(delta, 4),
        "paired_delta_percent": round(percent, 4),
        "budget": budget,
        "budget_unit": unit,
        "within_budget": (delta if unit == "ms" else percent) <= budget,
    }


def benchmark_startup(workdir: Path, pairs: int) -> dict[str, Any]:
    def sample(enabled: bool) -> float:
        command = [sys.executable, "-c", _COLD_STATUS, "on" if enabled else "off", workdir]
        start = perf_counter_ns()
        proc = run(command, timeout=60, env={"PYTHONHASHSEED": "0"})
        elapsed = perf_counter_ns() - start
        if json.loads(proc.stdout)["workdir"] != str(workdir):
            raise RuntimeError("Cold status did not report the benchmark directory.")
        return elapsed / 1e6

    return paired_measurements(sample, pairs=pairs, budget=10, unit="ms")


def _write_catalog(workdir: Path, records: int) -> None:
    metrics = TechnicalMetrics(
        analyzer_version=1, duration=12.5, width=1920, height=1080, coded_width=1920, coded_height=1080,
        rotation=0, fps=30, has_audio=True, sharpness=100, shake=0, exposure_mean=128,
        clipped_highlight_ratio=0, black_ratio=0, static_ratio=0, speech_present=False, visual_signature="",
    )
    items = []
    for index in range(records):
        name = f"{index:08d}.mp4"
        items.append(CatalogItem(f"clip-{index:08d}", CatalogSource(name, name, 1000, 0), metrics, []))
    stamp = "2026-01-01T00:00:00+00:00"
    catalog = Catalog(CATALOG_SCHEMA_VERSION, stamp, stamp, str(workdir), "", {"count": records}, items)
    atomic_write_json(workdir / "catalog.json", asdict(catalog))


def _inline_result(records: int) -> dict[str, Any]:
    items = [
        asdict(SelectionEntry(
            video_key=f"clip-{index:08d}", relative_path=f"footage/{index:08d}.mp4",
            title=f"Clip {index}", selection_reason="Technical quality and orientation",
            start_sec=0.0, end_sec=12.5,
        ))
        for index in range(records)
    ]
    return {"ok": True, "count": records, "items": items}


def benchmark_catalog(workdir: Path, pairs: int, records: int, *, disk: bool = False) -> dict[str, Any]:
    config = workdir / "benchmark.toml"
    atomic_write_text(config, f"data_root = {json.dumps(str(workdir))}\n")
    inputs = {"catalog_dir": str(workdir), "config_path": str(config)}
    with ExitStack() as stack:
        if disk:
            _write_catalog(workdir, records)
            inputs["preset"] = "all"
        else:
            payload = _inline_result(records)
            stack.enter_context(patch.object(CatalogPipeline, "pick", new=lambda *_args, **_kwargs: payload))
        off = stack.enter_context(closing(create_runtime()))
        on = stack.enter_context(closing(create_runtime(outcome_observers=(ExecutionObserver(),))))
        if disk:
            payload = off.call("reel.catalog.pick", inputs)
            if payload["count"] != records or not Path(payload["review"]).is_file():
                raise RuntimeError("Catalog selection or review is incomplete.")
        size = len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))

        def sample(enabled: bool) -> float:
            runtime = on if enabled else off
            start = perf_counter_ns()
            result = runtime.call("reel.catalog.pick", inputs)
            elapsed = perf_counter_ns() - start
            if result != payload:
                raise RuntimeError("Catalog dispatch changed the benchmark payload.")
            return elapsed / 1e6

        timings = paired_measurements(sample, pairs=pairs, budget=5, unit="percent")
    return {"records": records, "result_bytes": size, **timings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=30, help="Measured pairs per workload (default 30).")
    parser.add_argument("--records", type=int, default=5000, help="Catalog entries (default 5000).")
    parser.add_argument("--workload", choices=("all", "startup", "inline", "disk"), default="all")
    args = parser.parse_args()
    if args.pairs < 1 or args.records < 1:
        parser.error("--pairs and --records must be positive integers")
    with tempfile.TemporaryDirectory(prefix="reachreel-benchmark-") as temporary:
        workdir = Path(temporary).resolve()
        report = {
            "python": platform.python_version(),
            "reachreel": __version__,
            "apcore": version("apcore"),
            "apcore_kit": version("apcore-kit"),
            "pairs": args.pairs,
        }
        if args.workload in ("all", "startup"):
            report["cold_status"] = benchmark_startup(workdir, args.pairs)
        if args.workload in ("all", "inline"):
            report["synthetic_catalog_pick"] = benchmark_catalog(workdir, args.pairs, args.records)
        if args.workload in ("all", "disk"):
            report["disk_catalog_pick"] = benchmark_catalog(workdir, args.pairs, args.records, disk=True)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
