"""Production feature plugin (make, plan, run, batch-plan)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import BatchPlanModule, MakeModule, PlanModule, PrepareVideoModule, RunModule
from .renderers import render_batch_result, render_make_result, render_plan_result


class ProductionPlugin:
    id = "reachreel.production"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.job.make", MakeModule(), renderer=render_make_result)
        host.register_module("reel.job.plan", PlanModule(), renderer=render_plan_result)
        host.register_module("reel.batch.run", RunModule(), renderer=render_batch_result)
        host.register_module("reel.batch.plan", BatchPlanModule(), renderer=render_plan_result)
        if host.include_internal:
            host.register_module("reel.internal.prepare_video", PrepareVideoModule())


plugin = ProductionPlugin()
