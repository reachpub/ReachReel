"""Diagnostics feature plugin (reference implementation: status and doctor)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import DoctorModule, StatusModule
from .renderers import render_doctor, render_status


class DiagnosticsPlugin:
    id = "reachreel.diagnostics"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.job.status", StatusModule(), renderer=render_status)
        host.register_module("reel.diagnostics.doctor", DoctorModule(), renderer=render_doctor)


plugin = DiagnosticsPlugin()
