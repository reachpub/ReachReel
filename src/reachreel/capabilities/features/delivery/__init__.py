"""Delivery feature plugin (prepare-post, export, evidence, licenses)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import EvidenceModule, ExportModule, LicensesModule, PreparePostModule
from .renderers import render_evidence, render_export, render_licenses, render_prepare_post


class DeliveryPlugin:
    id = "reachreel.delivery"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.delivery.prepare_post", PreparePostModule(), renderer=render_prepare_post)
        host.register_module("reel.delivery.export", ExportModule(), renderer=render_export)
        host.register_module("reel.job.evidence", EvidenceModule(), renderer=render_evidence)
        host.register_module("reel.job.licenses", LicensesModule(), renderer=render_licenses)


plugin = DeliveryPlugin()
