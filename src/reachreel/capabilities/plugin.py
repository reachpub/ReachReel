"""Thin FeaturePlugin protocol and FeatureHost built on apcore-kit primitives."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from apcore_kit.core import ErrorCodeRegistry, Registry

# Renderers may print directly, return text, or override the business exit code.
HumanRenderer = Callable[[dict[str, Any]], int | str | None]


@dataclass
class FeatureHost:
    """Registration host passed to every built-in FeaturePlugin."""

    registry: Registry
    error_codes: ErrorCodeRegistry
    renderers: dict[str, HumanRenderer] = field(default_factory=dict)
    include_internal: bool = False

    def register_module(
        self,
        module_id: str,
        module: Any,
        *,
        renderer: HumanRenderer | None = None,
    ) -> None:
        """Register an apcore module and optional TTY human renderer."""
        self.registry.register(module_id, module)
        if renderer is not None:
            self.renderers[module_id] = renderer


class FeaturePlugin(Protocol):
    """Protocol implemented by every self-contained ReachReel feature plugin."""

    id: str
    version: str

    def register(self, host: FeatureHost) -> None: ...
