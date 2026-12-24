"""Per-process capability runtime composition built on apcore 0.35."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from apcore_kit.core import (
    APCore,
    APCoreOptions,
    ApprovalHandler,
    Context,
    ErrorCodeRegistry,
    Executor,
    ExecutorSettings,
    OutcomeObserver,
    Registry,
)

from .errors import build_error_code_registry
from .outcomes import invocation
from .plugin import FeatureHost, FeaturePlugin, HumanRenderer
from .plugins import BUILTIN_PLUGINS


@dataclass
class ReachReelRuntime:
    """In-process governed capability runtime owned by one CLI or Studio process."""

    client: APCore
    registry: Registry
    executor: Executor
    error_codes: ErrorCodeRegistry
    renderers: dict[str, HumanRenderer]
    loaded_plugins: tuple[str, ...]

    def call(
        self,
        capability_id: str,
        inputs: dict[str, Any],
        *,
        context: Context[Any] | None = None,
    ) -> dict[str, Any]:
        """Dispatch a registered capability through the governed executor."""
        with invocation(capability_id) as call:
            if context is None:
                context = Context.create(data={"run_id": call.run.run_id, "origin": call.run.origin})
            result = self.executor.call(capability_id, inputs, context=context)
            call.returned(capability_id, result)
            return result

    def close(self) -> None:
        """Shut down the executor's internal sync bridge cleanly."""
        self.executor.close()


def create_runtime(
    *,
    plugins: Sequence[FeaturePlugin] = BUILTIN_PLUGINS,
    include_internal: bool = False,
    approval_handler: ApprovalHandler | None = None,
    outcome_observers: tuple[OutcomeObserver, ...] = (),
) -> ReachReelRuntime:
    """Assemble a fresh zero-timeout ReachReel runtime and register feature plugins."""
    registry = Registry()
    error_codes = build_error_code_registry()
    host = FeatureHost(
        registry=registry,
        error_codes=error_codes,
        include_internal=include_internal,
    )
    loaded: list[str] = []
    seen_ids: set[str] = set()
    for plugin in plugins:
        if plugin.id in seen_ids:
            raise ValueError(f"Duplicate feature plugin id: {plugin.id}")
        seen_ids.add(plugin.id)
        plugin.register(host)
        loaded.append(plugin.id)

    client = APCore.local(
        APCoreOptions(
            registry=registry,
            settings=ExecutorSettings(
                default_timeout_ms=0,
                global_timeout_ms=0,
            ),
            approval_handler=approval_handler,
            outcome_observers=outcome_observers,
        )
    )
    return ReachReelRuntime(
        client=client,
        registry=registry,
        executor=client.executor,
        error_codes=error_codes,
        renderers=host.renderers,
        loaded_plugins=tuple(loaded),
    )
