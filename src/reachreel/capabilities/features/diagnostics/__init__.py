"""Diagnostics feature plugin (reference implementation: status and doctor)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import DoctorModule, ModelDownloadModule, StatusModule, SystemChatModule
from .renderers import render_doctor, render_status


class DiagnosticsPlugin:
    id = "reachreel.diagnostics"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        if host.include_internal:
            host.register_module("reel.internal.system_chat", SystemChatModule())
            host.register_module("reel.internal.model_download", ModelDownloadModule())
        host.register_module("reel.job.status", StatusModule(), renderer=render_status)
        host.register_module("reel.diagnostics.doctor", DoctorModule(), renderer=render_doctor)


plugin = DiagnosticsPlugin()
