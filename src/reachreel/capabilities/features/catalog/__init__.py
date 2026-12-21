"""Catalog feature plugin (scan and pick)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import PickModule, ScanModule
from .renderers import render_pick, render_scan


class CatalogPlugin:
    id = "reachreel.catalog"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.catalog.scan", ScanModule(), renderer=render_scan)
        host.register_module("reel.catalog.pick", PickModule(), renderer=render_pick)


plugin = CatalogPlugin()
