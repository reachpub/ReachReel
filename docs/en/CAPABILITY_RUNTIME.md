**English** | [简体中文](../zh-CN/CAPABILITY_RUNTIME.md)

# Capability runtime

This specification defines ReachReel's clean-slate, plugin-modular architecture built on Python `apcore` (`0.35.0`) and `apcore-kit[cli]` (`0.3.1`, which re-exports `apcore` under `apcore_kit.core`). Because ReachReel is still in early development, this design drops legacy `argparse` compatibility baggage in favor of a capability-first plugin model: each feature domain is a self-contained `FeaturePlugin` registering typed `apcore` modules, `apcore_kit.cli` natively projects them into the CLI via `GroupedModuleGroup` and `ExposureFilter`, and ReachReel Studio shares the exact same runtime.

Related docs: [Development](DEVELOPMENT.md), [Desktop and multi-frontend architecture](DESKTOP_ARCHITECTURE.md), [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md), [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md), [Roadmap](ROADMAP.md).

[Unified execution governance](#execution-governance) covers results, consistent writes, confirmation, cancellation and progress replay.

## 1. Architectural principles and boundaries

ReachReel's core value is a fully local, resumable video narration factory (`workdir` + `manifest.json` + stage artifacts + QA gate). The refactoring replaces the monolithic `argparse` CLI (`cli/main.py`, ~2.2k LOC) and oversized orchestrator (`pipeline/orchestrator.py`, ~3.8k LOC) with a modular plugin-based capability runtime while keeping the proven Python media/ML core (`engines/`, `media/`, `generation/`, `domain/`) intact.

### 1.1 Why Python `apcore 0.35.0` + `apcore-kit 0.3.1`

- **Native Python fit:** ReachReel's media and ML pipeline (`mlx-audio`, `mlx-whisper`, `misaki[zh]`, `opencv-python-headless`, `numpy`, FFmpeg, Ollama) is written in Python, so adopting the Python `apcore` / `apcore-kit` runtime keeps all lower layers intact with zero sidecar or IPC overhead.
- **Single Kit dependency with Core re-export:** `apcore-kit==0.3.1` declares `apcore>=0.35.0,<0.36` and re-exports every public Core module under `apcore_kit.core` with exact object identity (`apcore_kit.core.Registry is apcore.Registry`). ReachReel declares `apcore-kit[cli]>=0.3.1,<0.4` in `pyproject.toml` and imports Core from `apcore_kit.core` and CLI helpers from `apcore_kit.cli`.
- **Governed 11-step pipeline without legacy middleware:** `apcore 0.35.0` replaces editable middleware chains with typed extension points (`Normalizer`, `AdmissionGuard`, `ResourceFactory`, `UnitOfWorkFactory`, `OutcomeObserver`), two-phase `Authorizer`, `ErrorCodeRegistry`, and structured `InvocationOutcome`.
- **Plugin-first extensibility backed by Kit primitives:** instead of maintaining dual CLIs, reflecting `argparse` internals in `contract.py`, or editing central CLI files for every new feature, each feature domain lives in an isolated plugin package whose `apcore` modules automatically gain CLI projection (`GroupedModuleGroup` + `build_module_command`), `--format json|table|yaml|jsonl`, `--fields`, `--input`, `--trace`, `--dry-run` preflight, and machine-readable discovery (`inspect list|describe|validate`).
- **Seamless path to future extensions and surfaces:** clean, schema-first plugins make optional future `apcore_kit.mcp` / `apcore_kit.a2a` exposure a ~20-line adapter, and connect directly to `apcore_kit.packs` and `apcore_kit.toolkit.BindingLoader` for [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md).

### 1.2 Two-tier plugin model (and why explicit registration beats directory scanning)

ReachReel separates extensibility into two clean tiers so contributors always know where new code belongs:

| Plugin tier | What it extends | Implementation mechanism | Goes through `apcore Executor`? |
|---|---|---|---|
| **Tier A: Feature Plugins (`capabilities/features/*`)** | User-facing commands, workflows, and Studio operations (`diagnostics`, `stages`, `production`, `catalog`, `delivery`, `editing`, and future features like `cover` or `highlights`) | Thin `FeaturePlugin` protocol registering typed `apcore` modules, error codes, and TTY renderers into `FeatureHost` | **Yes** (coarse-grained operations) |
| **Tier B: Engine / Strategy Providers (`engines/`, `media/`)** | Pluggable low-level implementations (new TTS engines like IndexTTS2/Piper, VLM/LLM adapters, action analyzers, NLE exporters) | Pure Python `Protocol` + explicit `ProviderRegistry` with **zero `apcore` imports** | **No** (never route per-frame or per-segment loops through `Executor`) |

**Explicit static plugin registry over runtime directory scanning:** while `apcore_kit.toolkit` provides `ConventionScanner` and `DefaultDiscoverer`, both execute every `.py` file under a directory at startup via `importlib.exec_module`, risking slow `--help` cold starts, accidental heavy ML imports, and opaque static analysis. Built-in plugins are instead listed explicitly in `capabilities/plugins.py` (`BUILTIN_PLUGINS`), keeping startup fast, deterministic, and 100% checkable by `ruff`, `mypy`, and `apdev check-imports`.

### 1.3 Invariants we keep vs. legacy baggage we drop

| Keep (product & systems invariants) | Drop (early-stage baggage) |
|---|---|
| Disk is the source of truth: `workdir` + `manifest.json` + stage artifacts + atomic writes (`atomic_write_json`) | Dual CLI mode (`REACHREEL_CAPABILITY_CLI` toggle) and keeping `argparse` alive in parallel |
| Single-writer `fcntl.flock` lock around workdir mutations (`_serialize_workdir_write`) | `argparse` reflection in `cli/contract.py` (replaced by native `apcore` Registry/Schema discovery) |
| Studio OS process isolation (`JobRunner` subprocess + `SIGTERM`→`SIGKILL` process-group cancel) | Colliding legacy flag names (`--format mp4\|mov`, `--output-file`, dual pre/post global flag placement, `-s`/`-u` shims) |
| Offline local-first execution; zero unintended `~/.apcore-cli/` config/audit files (`host_config=False`) | Legacy re-export shims in `orchestrator.py` and monolithic 2,200-line `cli/main.py` |
| Bilingual UI (`i18n.t()`) + English-only Python source (`apdev check-chars`, `apdev check-imports`) | Overloading `--dry-run` for both `apcore` preflight and ReachReel business planning |
| Zero Core execution timeout (`default_timeout_ms=0, global_timeout_ms=0`) so 20-minute ML/FFmpeg stages never abort at 30 s / 60 s | Editing central CLI/worker routers every time a new feature is added |

**Non-goals:** rewriting `engines/`/`media/`/`generation/`/`domain/`, introducing `apcore.yaml` to replace `core/config.py` (TOML), scanning arbitrary third-party `.py` files at startup, replacing Studio's isolated subprocess worker with in-process `AsyncTaskManager`, adding a job database, or enabling MCP/A2A listeners by default.

## 2. Target architecture and package layout

```text
CLI (Click root + GroupedModuleGroup)      Studio (HTTP/SSE + serial JobRunner)
  - Auto-projected plugin commands           - Synchronous routes -> runtime.call()
  - ExposureFilter hides reel.internal.*     - Long stages -> isolated worker subprocess
  - inspect (list/describe/validate)
  - Local utilities (studio/config/cache/voices)
                     \                                  /
          src/reachreel/capabilities/ (per-process composition + FeatureHost)
          apcore_kit.core: Registry + governed Executor + APCore + ErrorCodeRegistry
          BUILTIN_PLUGINS -> capabilities/features/{diagnostics,stages,production,...}/
                                      |
          src/reachreel/pipeline/ (clean, apcore-free application services)
          context.py · diagnostics.py · edit_service.py · production_service.py
          delivery_service.py · orchestrator.py · batch.py · catalog.py · qa.py
                                      |
          generation/ · engines/ · media/ · domain/  ->  core/
                          workdir + artifacts on disk
```

### 2.1 One-way dependency direction

Update `AGENTS.md` (verified in CI by `apdev check-imports`) to:

```text
{cli, server} -> capabilities -> pipeline -> {generation, engines, media, domain} -> core
```

- `core/`, `domain/`, `media/`, `engines/`, `generation/`, and `pipeline/` **never import `apcore`, `apcore_kit`, or `click`**.
- `capabilities/` imports `apcore_kit.core` and `pipeline/` (plus shared types from `core/` / `domain/`); never imports `cli/` or `server/`.
- Feature plugins under `capabilities/features/<name>/` **must not import one another**; shared helpers live in `capabilities/schemas.py`, `capabilities/errors.py`, or `pipeline/`.
- **No recursive stage dispatch:** `reel.job.make` delegates to `Pipeline.run` / `BatchPipeline.run` directly so workdir locking, manifest loads, and cache resolution remain single-pass.

### 2.2 Target directory structure

```text
src/reachreel/
  capabilities/
    __init__.py            # Public exports: ReachReelRuntime, create_runtime, FeatureHost, FeaturePlugin
    plugin.py              # Thin FeaturePlugin protocol & FeatureHost (~40 LOC)
    plugins.py             # Explicit static BUILTIN_PLUGINS tuple (1-line entry per feature)
    runtime.py             # Per-process Registry + governed Executor + APCoreOptions (0 timeout)
    errors.py              # REEL_* ErrorCodeRegistry + DomainError -> ModuleError translation
    schemas.py             # Shared Pydantic v2 base models (ConfigDict(extra="forbid")) & mixins
    worker.py              # Isolated subprocess entry point for Studio JobRunner
    features/              # Self-contained built-in Feature Plugins
      diagnostics/         # Minimal reference plugin (status, doctor)
        __init__.py        # Exports `plugin: FeaturePlugin`
        schemas.py         # Pydantic v2 input/output models
        modules.py         # apcore Module classes (lazy imports into pipeline/)
        renderers.py       # Localized TTY human renderers & optional exit-code hooks
      stages/              # analyze, script, voiceover, subtitle, mix, render, check-video
      production/          # make, plan, run, batch-plan
      catalog/             # scan, pick
      delivery/            # prepare-post, export, evidence, licenses
      editing/             # edit, suggest-cuts, import, undo, internal.audition_segment
  pipeline/
    context.py             # Settings overrides, manifest snapshot inheritance, path/escape validation
    diagnostics.py         # workdir_status, doctor_report (moved cleanly out of orchestrator.py)
    edit_service.py        # Shared edit / suggest_cuts / import / undo / audition / apply-pending
    production_service.py  # Single-job continue/make, batch orchestration, business plan previews
    delivery_service.py    # Publishing package, edit export, evidence, licenses
    orchestrator.py        # Focused Pipeline stage runner & fcntl.flock single-writer coordinator
    batch.py / catalog.py / qa.py / stage_inputs.py / narration_timing.py
  cli/
    main.py                # Entry point: pre-scan --config/--ui-language -> Click root -> runtime.close()
    root.py                # Clean Click root backed by GroupedModuleGroup + ExposureFilter + inspect group
    local_commands.py      # Host-only local utilities: studio, config, cache, voices
  server/
    app.py                 # HTTP/SSE + auth + preview allowlist; business routes -> runtime.call()
    runner.py              # Single-worker serial queue spawning `python -m reachreel.capabilities.worker`
```

## 3. Integrating `FeaturePlugin` with `apcore 0.35.0` + `apcore-kit 0.3.1`

Verified directly against local `apcore 0.35.0` (`core/python/v0.35.0`) and `apcore-kit 0.3.1` (`kit/python/v0.3.1`).

### 3.1 Responsibility split: `apcore-kit` vs. `FeaturePlugin`

`apcore-kit` owns all generic plugin infrastructure; ReachReel's `FeaturePlugin` wrapper adds only the three product-specific concerns Kit does not own (localized TTY renderers, custom QA exit codes, and atomic per-feature registration):

| Concern | Owned by `apcore-kit 0.3.1` | Owned by ReachReel `FeaturePlugin` |
|---|---|---|
| **Module registration & metadata** | `apcore_kit.core.Registry`, `Module`, `ModuleAnnotations`, `ModuleExample`, `metadata["display"]` | Each plugin implements `schemas.py` + `modules.py` and registers into `host.registry` |
| **CLI projection & command grouping** | `GroupedModuleGroup` + `build_module_command(..., host_config=False, print_result=False)` reads `display.cli.group` & `display.cli.alias` | Zero edits to `cli/root.py`: set `group=""` for a top-level command (`reachreel status`) or `group="cover"` for a nested group (`reachreel cover generate`) |
| **Visibility & internal isolation** | `ExposureFilter(mode="exclude", exclude=["reel.internal.*"])` omits internal modules from `--help` and shell completion | Studio-only capabilities use `reel.internal.*` IDs and `discoverable=False` |
| **Confirmation** | Core enforces `requires_approval=True` and `destructive=True`. Kit supplies `-y/--yes`. | The CLI host confirms profile deletion as described in §7.4. |
| **Discovery & introspection** | `apcore_kit.cli.discovery` (`list`, `describe`, `validate`) + tag filtering | Tag every module with `plugin:<name>` so `reachreel inspect list --tag plugin:delivery` works automatically |
| **Structured errors & guidance** | `ErrorCodeRegistry`, `ModuleError(suggestion=..., ai_guidance=..., retryable=...)`, `apcore_kit.cli.module_errors` | Plugins register `REEL_<DOMAIN>_*` codes into `host.error_codes` |
| **Cross-plugin observability** | Step 11 `OutcomeObserver` | `create_runtime()` defaults to no observers. See §7 for optional diagnostics and early rejections. |
| **Localized TTY output & QA exit code** | `on_result` hook on `GroupedModuleGroup` / `build_module_command` | Plugin registers optional `HumanRenderer` into `host.renderers`; explicit `--format json\|table\|yaml` delegates straight to `format_exec_result()` |
| **Future signed packs & external plugins** | `apcore_kit.packs.PackManager` + `apcore_kit.toolkit.BindingLoader(trusted_package_prefixes=...)` + `DisplayResolver` | Static `BUILTIN_PLUGINS` today; E1+ feeds verified packs/bindings into the exact same `Registry` |
| **Future MCP / A2A exposure** | `apcore_kit.mcp` / `apcore_kit.a2a` consume the exact same `Registry` + `Executor` | Zero plugin rewrites; `display.mcp` and `ai_guidance` work out of the box |

### 3.2 Plugin host contract (`capabilities/plugin.py`) and runtime factory (`capabilities/runtime.py`)

Core's `ExecutorSettings` defaults to `default_timeout_ms=30_000` (30 s) and `global_timeout_ms=60_000` (60 s). Because `apcore_kit.app.create_app()` in `0.3.1` does not accept a direct `settings: ExecutorSettings` argument without loading a YAML `Config` (which requires `PyYAML`), ReachReel builds its governed runtime directly through `APCore.local(APCoreOptions(...))` from `apcore_kit.core`:

```python
# src/reachreel/capabilities/plugin.py
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from apcore_kit.core import ErrorCodeRegistry, Registry

# Renderers may print directly, return text, or override the business exit code.
HumanRenderer = Callable[[dict[str, Any]], int | str | None]


@dataclass
class FeatureHost:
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
        self.registry.register(module_id, module)
        if renderer is not None:
            self.renderers[module_id] = renderer


class FeaturePlugin(Protocol):
    id: str       # e.g. "reachreel.diagnostics"
    version: str  # e.g. "1.0.0"

    def register(self, host: FeatureHost) -> None: ...
```

```python
# src/reachreel/capabilities/runtime.py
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
        with invocation(capability_id) as call:
            if context is None:
                context = Context.create(data={"run_id": call.run.run_id, "origin": call.run.origin})
            result = self.executor.call(capability_id, inputs, context=context)
            call.returned(capability_id, result)
            return result

    def close(self) -> None:
        self.executor.close()


def create_runtime(
    *,
    plugins: Sequence[FeaturePlugin] = BUILTIN_PLUGINS,
    include_internal: bool = False,
    approval_handler: ApprovalHandler | None = None,
    outcome_observers: tuple[OutcomeObserver, ...] = (),
) -> ReachReelRuntime:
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
```

Key SDK details locked by source inspection:

1. **`apcore_kit.core.module` vs. `apcore_kit.core.decorator`:** in `apcore 0.35.0`, `apcore_kit.core.module` is the submodule (`Module`, `ModuleAnnotations`), not the `@module` decorator function (fixed in `apcore-kit 0.3.1`). Plugin modules should either implement the `Module` protocol class (`native_inputs = True`, Pydantic `input_schema`/`output_schema`, `description`, `annotations`, `tags`, `metadata`, `examples`, `execute(inputs, context)`) or use `from apcore_kit.core.decorator import module`.
2. **Lazy heavy imports:** `plugin.register(host)` registers lightweight descriptors only; `engines/`, `media/`, `mlx-*`, and `cv2` are imported lazily inside `execute()` so `--help`, `status`, and `inspect` stay fast and model-free.
3. **Zero implicit disk I/O:** `APCore.local(...)` sets `local_zero_config=True` and `audit_disabled=True`, performing zero ACL probing, zero `apcore.yaml` reads, and zero `~/.apcore-cli/` writes.
4. **Deterministic teardown:** CLI `main()`, Studio `serve_studio()`, and `worker.py` always call `runtime.close()` in `finally:` to cleanly close Core's `_SyncBridge` event loop thread.

### 3.3 Kit layer adoption matrix

| `apcore-kit 0.3.1` layer | Usage | Notes |
|---|---|---|
| `apcore_kit.core` | **Core runtime** | `Registry`, `Executor`, `APCore`, `APCoreOptions`, `ExecutorSettings`, `Module`, `ModuleAnnotations`, `ModuleExample`, `ModuleError`, `ErrorCodeRegistry`, `Context`, `CancelToken`, `ProgressReporter`, `OutcomeObserver`. |
| `apcore_kit.cli` | **CLI surface** | `GroupedModuleGroup`, `build_module_command`, `CliApprovalHandler`, `ExposureFilter`, `ModuleErrorContext`, `register_list_command`, `register_describe_command`, `register_validate_command`, `format_exec_result`. Always pass `host_config=False`. |
| `apcore_kit.ops` | **Optional observer** | Optional `LoggingObserver` / `MetricsObserver` via `outcome_observers` (no middleware). |
| `apcore_kit.config` | **Not used** | Product configuration stays in `core/config.py` (TOML + `REACHREEL_*` env + `manifest.settings_snapshot`). |
| `apcore_kit.runtime` | **Not used** | Studio retains OS subprocess isolation (`JobRunner`), not in-process `AsyncTaskManager`. |
| `apcore_kit.packs` | **Future (E1)** | Reserved for [EXTENSIONS_AND_DISTRIBUTION.md](EXTENSIONS_AND_DISTRIBUTION.md) signed prompt/workflow packs. |
| `apcore_kit.toolkit` | **Future (E2)** | `BindingLoader(trusted_package_prefixes=...)` + `DisplayResolver` for optional external binding packs. |
| `apcore_kit.mcp` / `a2a` | **Optional extra (post-Phase 4)** | Can be exposed as opt-in `reachreel[mcp]` from the exact same `Registry` + `Executor`. |

## 4. Capability catalog, CLI design, and plugin authoring standards

### 4.1 Clean CLI conventions aligned with `apcore_kit.cli`

Dropping legacy `argparse` baggage eliminates every schema/CLI conflict up front:

| Area | Clean 0.35 / Kit 0.3 convention | Why it is better |
|---|---|---|
| **Output formatting** | Native `apcore_kit.cli` `--format text\|json\|table\|yaml\|jsonl` + `--fields` (plugin `HumanRenderer` is the default `text` output across TTY and pipes; explicit `--format json` or `--fields` outputs structured data) | Consistent machine output across every plugin; zero ad-hoc `--json` branches. |
| **Container format flag** | `--video-format mp4\|mov` (on `export` and `pick`) | Eliminates collision with Kit's reserved `--format`; both commands are 100% natively generated. |
| **Output file path flag** | `--output-path` (field `output_path: str \| None` on `licenses`) | Avoids `schema_parser.py`'s `*_file` → `click.Path(exists=True)` rule that rejects non-existent destination files. |
| **Approval / confirmation** | `ReachReelApprovalHandler` extends `CliApprovalHandler` | Reserve `yes` for Kit's `-y/--yes` option. See §7.4. |
| **Business previews vs. preflight** | Dedicated `plan`, `batch-plan`, and `suggest-cuts` commands (`readonly=True`); reserve `--dry-run` for `apcore` preflight (`Executor.validate()`) | Crystal-clear separation between schema/governance preflight and ReachReel's probe/cache execution plan. |
| **Boolean toggles** | Positive-named Pydantic `bool \| None` fields (`--bgm/--no-bgm`, `--oral-polish/--no-oral-polish`, `--speech/--no-speech`, `--enabled/--no-enabled`) | Matches `schema_to_click_options` native `--flag/--no-flag` pairs with zero double-negatives. |
| **Repeatable & structured inputs** | Repeated scalar arrays (`--join-clips "clip.mp4:0-5"`, `--segment-audio "1=/path/a.wav"`) and JSON/`@file` objects (`--join-details`) | Natively parsed by `apcore_kit.cli.schema_parser` (`multiple=True`, `VALUE\|JSON`, `JSON\|@FILE`). |
| **Global options** | Root Click group options: `reachreel [--language zh\|en] [--ui-language en\|zh\|zh-CN] [--content-language zh\|en] [--voice-language TAG] [--config FILE] [--verbose \| -q] [--cache-dir DIR] [--no-cache] <command> ...` | Standard Click model; eliminates 200 lines of dual-position flag hacks. |
| **Machine discovery** | `reachreel inspect list\|describe\|validate` backed by `apcore_kit.cli.discovery` + `SchemaExporter` | Replaces 169-line `argparse` reflection in `cli/contract.py` with canonical JSON Schema, tags, and examples. |

### 4.2 Root CLI assembly (`cli/root.py`)

We do **not** mount `create_cli()` wholesale because even with `host_config=False, apcli=False`, `create_cli()` adds unauthenticated ACL assertion flags (`--identity-id`, `--identity-type`, `--role`, `--all-options`, `--log-level`) to root `--help`. Instead, `cli/root.py` subclasses `apcore_kit.cli.cli.GroupedModuleGroup` as `ReachReelGroup`:

1. Pre-scans `--config` and `--ui-language` before instantiating commands so all descriptions and help strings render via `i18n.t()`.
2. Passes `registry=runtime.registry`, `executor=runtime.executor`, `host_config=False`, `print_result=False`, `exposure_filter=ExposureFilter(mode="exclude", exclude=["reel.internal.*"])`, plus `on_result` / `on_error` / `exit_codes` hooks directly to `GroupedModuleGroup`. Kit 0.3.1 omits `on_error` and `exit_codes` on nested commands. On first group access, the host uses `build_module_command` for its exposed members with the same hooks and option filtering. Keep a regression test for denial and missing-profile exits.
3. In `get_command()`, strips only `--sandbox` and `--approval-token` (inapplicable to local ReachReel) while retaining `--format`, `--fields`, `--input`, `--yes`, `--dry-run`, and `--trace`.
4. Stores global options in `HostContext` on `click.Context.obj` and binds a `ContextVar` via `use_host_context`. Kit constructs its own Core context. Keep undeclared keys out of `extra_input`.
5. In `on_result(result, module_id)`: when `--format` is omitted (without `--fields`) or set to `text` and `module_id` has a registered `HumanRenderer`, invokes the plugin renderer (honoring any returned exit code such as QA `summary.exit_code`); otherwise delegates to `apcore_kit.cli.format_exec_result()`.
6. Registers `inspect` (`list`, `describe`, `validate`) and the 4 local-OS host commands (`studio`, `config`, `cache`, `voices`) on the same root group.

**Result:** adding a new feature plugin to `BUILTIN_PLUGINS` requires **zero changes** to `cli/root.py` or `capabilities/worker.py`.

### 4.3 Built-in feature plugin catalog

All capability input models inherit `ReachReelInput(BaseModel)` with `model_config = ConfigDict(extra="forbid")`. Path fields are `str` (or `str | None`) at the schema boundary and validated by `pipeline/context.py`.

| Plugin (`capabilities/features/`) | CLI command (`display.cli`) | Capability ID | `ModuleAnnotations` | Positionals (`x-cli-positional`) & key I/O |
|---|---|---|---|---|
| `diagnostics` (`reachreel.diagnostics`) | `status` | `reel.job.status` | `readonly=True, idempotent=True, open_world=False` | `1: workdir`. Returns stage states, artifacts, staleness, pending stages, next step. |
| | `doctor` | `reel.diagnostics.doctor` | `readonly=True, idempotent=True, open_world=True` | Optional `voice`, `voice_engine`, `qwen3_model`, `voice_reference_audio`. Returns availability matrix. |
| `stages` (`reachreel.stages`) | `analyze` | `reel.stage.analyze` | `readonly=False, open_world=True` | `1: source` (video or workdir); `workspace`, `refresh`, `suggest_cuts`, vision & language overrides. |
| | `script` | `reel.stage.script` | `readonly=False, open_world=True` | `1: workdir`; `llm_model`, `narration_preset`, `narration_style`, `oral_polish`, `video_context`, `narration_amount`, vision overrides. |
| | `voiceover` | `reel.stage.voiceover` | `readonly=False, open_world=False` | `1: workdir`; `voice`, `voice_engine`, `voice_speed`, `voice_instructions`, advanced TTS options. |
| | `subtitle` | `reel.stage.subtitle` | `readonly=False, open_world=False` | `1: workdir`; `subtitle_timing` (`speech\|segments`), `subtitle_model`, layout & style options. |
| | `translate-subtitles` | `reel.stage.translate_subtitles` | `readonly=False, open_world=True` | `workdir`, `target_language`. Write a separate SRT with original timings. |
| | `mix` | `reel.stage.mix` | `readonly=False, open_world=False` | `1: workdir`; `bgm` (`bool \| None`), `background_music`, `background_music_dir`, ducking & loudness options. |
| | `render` | `reel.stage.render` | `readonly=False, open_world=False` | `1: workdir`; `subtitle_mode` (`always-on\|selectable`), `height`, `fps`, `quality`, subtitle layout options. |
| | `check-video` | `reel.stage.check_video` | `readonly=False, idempotent=True, open_world=False` | `1: workdir`; `fail_on_warning`. Writes `qa.json` & attaches to manifest; renderer returns `summary.exit_code`. |
| `production` (`reachreel.production`) | `make` | `reel.job.make` | `readonly=False, open_world=True` | `1: source` (video / saved job / selection JSON / footage folder); `workspace`, `only`, `review_script`, `prepare_post`, `rebuild`, `redo_scenes_and_script`, `skip_video_check`, `fail_on_warning`, stage overrides. |
| | `plan` | `reel.job.plan` | `readonly=True, idempotent=True, open_world=False` | `1: source`; computes execution plan without calling models or writing disk. |
| | `run` | `reel.batch.run` | `readonly=False, open_world=True` | `1: source_dir`; `workspace`, `basic`, `theme`, `preset`, `top`, `auto_join`, `join_clips: list[str]`, `join_details: list[JoinDetailInput]`, `edit_only`, `preview_joins`, `join_audio_fade`, script/voice options. |
| | `batch-plan` | `reel.batch.plan` | `readonly=True, idempotent=True, open_world=False` | `1: source_dir`; preview-only batch/join plan with zero writes. |
| `catalog` (`reachreel.catalog`) | `scan` | `reel.catalog.scan` | `readonly=False, open_world=True` | `1: source_dir`; `workspace`, `basic`, `include_live_photos`, `long_clip_split_seconds`, `vision_model`, `refresh`. |
| | `pick` | `reel.catalog.pick` | `readonly=False, open_world=True` | `1: catalog_dir`; `theme`, `preset`, `quality`, `exclude_flags: list[str]`, `best_per_group`, `orientation`, `no_people`, `speech: bool \| None`, `top`, `rerank`, `name`, `source_root`, `handoff_mode` (`none\|symlink\|copy`), `handoff_dir`, `export_for_editing`, `video_format` (`mp4\|mov`). |
| `delivery` (`reachreel.delivery`) | `prepare-post` | `reel.delivery.prepare_post` | `readonly=False, open_world=True` | `1: workdir`; `ollama_url`, `llm_model`, `video_context`. |
| | `export` | `reel.delivery.export` | `readonly=False, open_world=False` | `1: workdir`; `video_format` (`mp4\|mov`), `split_narration`, `fps`, `output_dir`, `overwrite`. |
| | `evidence` | `reel.job.evidence` | `readonly=False, open_world=False` | `1: workdir`; `mode` (`scene\|cut\|rendered_cuts`), `scene`, `cut_suggestions_path`, `cut_id`. Writes evidence frames/index (not `readonly`). |
| | `licenses` | `reel.job.licenses` | `readonly=False, open_world=False` | `1: workdir`; `output_path: str \| None`. Writes `licenses.md`. |
| `editing` (`reachreel.editing`) | `edit` | `reel.job.edit` | `readonly=False, open_world=False` | `1: workdir`; `segment_id`, `text`, `voice`, `voice_instructions`, `voice_speed`, `segment_start`, `voice_volume_db`, `enabled: bool \| None`, `use_generated_voiceover`, `remove_ranges`, `keep_ranges`, `reset_cuts`, `trim_black_edges`, `cut_suggestions_path`, `accept_cuts: list[str]`, `update_video`, `preview_only: bool = False`. |
| | `suggest-cuts` | `reel.job.suggest_cuts` | `readonly=True, open_world=False` | `1: workdir`. Read-only cut suggestion report (`cut_suggestions`, `cut_preview_version`, `seconds_saved`, `narration_timing`). |
| | `import` | `reel.job.import_artifacts` | `readonly=False, open_world=False` | `1: workdir`; `script_path`, `subtitles_path`, `narration_audio_path`, `segment_audio: list[str]`, `background_music_path`, `cut_list_path`, `timeline_path`, `update_video`, `preview_only: bool = False`. |
| | `undo` | `reel.job.undo` | `readonly=False, open_world=False` | `1: workdir`; `update_video`, `subtitle_timing`, `skip_video_check`, `fail_on_warning`, `preview_only: bool = False`. Shared by CLI `reachreel undo <workdir>` and Studio `POST /api/jobs/{id}/undo`. |
| | *(hidden via `ExposureFilter`)* | `reel.internal.audition_segment` | `readonly=False, open_world=False, discoverable=False` | `workdir`, `segment_id`, `force`. Used by Studio `POST /api/jobs/{id}/segments/{seg_id}/audition`. |
| `voice_profiles` | `voice-profile delete` | `reel.voice_profile.delete` | `destructive=True, requires_approval=True` | `1: name`. Delete one local voice profile after confirmation. |
| **Local host utilities** | `studio`, `config`, `cache`, `voices`, `inspect` | *(host Click commands)* | — | Local server launch, `$EDITOR` editing, local cache cleanup, `afplay` voice audition, and `apcore` discovery (`list`/`describe`/`validate`). |

### 4.4 Contributor guide & automated plugin conformance gate

To add a new feature (for example `cover`), a contributor follows four repeatable steps without editing `cli/root.py`, `cli/main.py`, or `capabilities/worker.py`:

1. Place pure, `apcore`-free business logic in `src/reachreel/pipeline/<feature>_service.py` (or a new engine provider in `engines/`).
2. Create `src/reachreel/capabilities/features/<feature>/` containing `__init__.py` (exporting `plugin: FeaturePlugin`), `schemas.py`, `modules.py`, and optional `renderers.py`.
3. Add the plugin to `BUILTIN_PLUGINS` in `src/reachreel/capabilities/plugins.py` (1 line).
4. Add unit tests for the service and capability; the shared CI conformance suite (`tests/unit/test_plugin_conformance.py`) automatically enforces all five contracts on every registered plugin:
   - **Naming & uniqueness:** unique `plugin.id`, capability IDs matching `reel.<domain>.<action>` (or `reel.internal.<action>`), and non-colliding CLI `display.cli` `(group, alias)` pairs.
   - **Schema hygiene:** every input model sets `ConfigDict(extra="forbid")`, uses none of Kit's 15 reserved CLI property names (`format`, `yes`, `dry_run`, `input`, `fields`, `trace`, `stream`, `sandbox`, `strategy`, `all_options`, `large_input`, `max_input_bytes`, `max-input-bytes`, `approval_timeout`, `approval_token`), and never names an output-destination field `*_file`.
   - **Metadata completeness:** non-empty `description`, explicit `ModuleAnnotations`, `tags` containing `plugin:<name>`, and at least one `ModuleExample`.
   - **Cold-start purity:** calling `create_runtime()` must not import heavy ML/media modules (`mlx_audio`, `mlx_whisper`, `cv2`, `misaki`).
   - **Acyclic layers:** `apdev check-imports` passes with zero cross-plugin cycles and zero upward imports from `pipeline/` or lower layers.

### 4.5 Domain error taxonomy (`capabilities/errors.py`)

Register ReachReel error codes in `ErrorCodeRegistry` so every failure carries a machine code, localized human message, `suggestion`, `ai_guidance`, `retryable`, and `user_fixable`. Both `apcore_kit.cli.module_errors` and `server/app.py` consume the exact same codes:

| Error code | Meaning | Retryable | CLI exit code | Studio HTTP status |
|---|---|---|---|---|
| `REEL_INVALID_ARGUMENT` | Invalid timestamp/range, `--only` value, or conflicting options | `False` | `2` | `400` |
| `REEL_CONFIG_MISSING` | Explicit `--config` path does not exist | `False` | `2` | `400` |
| `REEL_WORKDIR_NOT_FOUND` | Workdir missing or lacks `manifest.json`/`scenes.json` source record | `False` | `2` | `404` |
| `REEL_SOURCE_NOT_FOUND` | Source video or footage folder missing | `False` | `2` | `404` |
| `REEL_INPUT_NOT_FOUND` | Referenced input file (such as voice reference audio) missing | `False` | `2` | `404` |
| `REEL_VOICE_PROFILE_NOT_FOUND` | Named local voice profile does not exist | `False` | `2` | `404` |
| `REEL_PATH_ESCAPE` | Symlink escape or traversal outside authorized root/workdir | `False` | `2` | `400` |
| `REEL_OUTPUT_UNWRITABLE` | Destination directory or parent is not writable | `False` | `2` | `400` |
| `REEL_WORKDIR_BUSY` | Another writer holds `fcntl.flock` on workdir | `True` | `1` | `409` |
| `REEL_STALE_CUT_REVISION` | Accepted cut preview no longer matches current workdir revisions | `False` | `1` | `409` |
| `REEL_VOICE_PROFILE_EXISTS` | Voice profile already exists and `--overwrite` was not specified | `False` | `1` | `409` |
| `REEL_MISSING_STAGE_INPUT` | Upstream artifact missing; `suggestion` carries next runnable command | `False` | `1` | `400` |
| `REEL_PREREQUISITE_MISSING` | Ollama unreachable, model missing, or FFmpeg/engine unavailable | `True` | `1` | `503` |
| `REEL_STAGE_FAILED` | FFmpeg/VLM/TTS/render execution error (includes sanitized stderr tail) | `False` | `1` | `500` |

## 5. Studio HTTP and isolated worker architecture

### 5.1 Route wiring (`server/app.py`)

Each `StudioState` owns one `ReachReelRuntime(include_internal=True)` (closed in `serve_studio()` `finally:`). Keep `ThreadingHTTPServer`, token authentication, static UI serving, `_is_allowed_preview_path`, Range streaming, and SSE replay intact, while eliminating duplicate `Pipeline` wiring:

- `GET /api/doctor` → `runtime.call("reel.diagnostics.doctor", ...)`
- `GET /api/jobs` & `GET /api/jobs/{id}` → `runtime.call("reel.job.status", {"workdir": ...})`
- `PATCH /api/jobs/{id}/segments/{seg_id}` → `runtime.call("reel.job.edit", ...)`
- `POST /api/jobs/{id}/undo` → `runtime.call("reel.job.undo", ...)`
- `POST /api/jobs/{id}/import` → `runtime.call("reel.job.import_artifacts", ...)`
- `POST /api/jobs/{id}/export` → `runtime.call("reel.delivery.export", ...)`
- `POST /api/jobs/{id}/segments/{seg_id}/audition` → `runtime.call("reel.internal.audition_segment", ...)`
- `POST /api/jobs/{id}/stages` → `runner.enqueue(...)` → isolated capability worker
- `POST /api/jobs/{id}/cancel` → `runner.cancel(job_id)`

HTTP routes never accept arbitrary `capability_id` values or unrestricted paths from the browser; `StudioState.resolve_job(job_id)` remains the sole authorization boundary.

### 5.2 Isolated capability worker (`capabilities/worker.py` + `server/runner.py`)

`JobRunner` keeps its single-worker serial queue and OS subprocess boundary (required for MLX/Ollama/FFmpeg memory and crash isolation):

1. `JobRunner` maps each stage (`vlm`→`reel.stage.analyze`, `script`→`reel.stage.script`, `tts`→`reel.stage.voiceover`, `subtitles`→`reel.stage.subtitle`, `mix`→`reel.stage.mix`, `render`→`reel.stage.render`, `qa`→`reel.stage.check_video`) to `[sys.executable, "-m", "reachreel.capabilities.worker"]`.
2. `JobRunner` sends one JSON request payload over `stdin` and closes `stdin`:
   ```json
   {
     "capability_id": "reel.stage.voiceover",
     "inputs": {"workdir": "/abs/path/to/job"},
     "host_context": {"config_path": "/abs/path/config.toml", "ui_language": "en"}
   }
   ```
3. `worker.py` configures logging, creates `create_runtime(include_internal=True)`, binds `HostContext`, executes `runtime.call(capability_id, inputs)` and calls `runtime.close()` in `finally`. Runner currently treats merged stdout/stderr as logs and uses process exit status, preserving nonzero QA exits. See §7 for the proposed structured progress and result protocol.
4. On cancellation, `JobRunner._terminate_proc()` sends `os.killpg(proc.pid, signal.SIGTERM)`, waits up to 5 s, and escalates to `os.killpg(proc.pid, signal.SIGKILL)` so no orphaned FFmpeg or MLX worker continues mutating the workdir.
5. Existing `events.jsonl` event stream (`job_queued`, `job_start`, `stage_start`, `log`, `stage_end`, `job_end`, `heartbeat`) and state invariants (`queued -> running -> done | failed | canceled`, `queued -> canceled`) remain unchanged.

## 6. Implementation roadmap (4 clean phases)

No parallel dual CLI, no legacy `argparse` compatibility layer, and no prompt/model/QA threshold changes during the refactor. Each phase lands as a clean, testable PR:

| Phase | Scope and concrete deliverables | Files added / updated | Verification gate |
|---|---|---|---|
| **Phase 1: Core runtime, plugin host & service extraction** | 1. Add `apcore-kit[cli]>=0.3.1,<0.4` to `pyproject.toml` (`uv.lock` pinned to `apcore==0.35.0`, `apcore-kit==0.3.1`) and to `.github/workflows/ci.yml` lightweight test deps.<br>2. Extract `argparse`-free application services from `orchestrator.py` and `cli/main.py`: `pipeline/context.py`, `pipeline/diagnostics.py`, `pipeline/edit_service.py`, `pipeline/production_service.py`, `pipeline/delivery_service.py`.<br>3. Create `capabilities/{__init__,plugin,plugins,runtime,errors,schemas}.py` and the reference plugin `capabilities/features/diagnostics/{__init__,schemas,modules,renderers}.py` with `ExecutorSettings(default_timeout_ms=0, global_timeout_ms=0)`.<br>4. Add `tests/unit/test_plugin_conformance.py` and `tests/unit/test_capabilities_runtime.py` (covering zero-timeout >35 s simulated stage, cold-start purity, and clean `runtime.close()`). | `pyproject.toml` · `uv.lock` · `.github/workflows/ci.yml`<br>`src/reachreel/pipeline/{context,diagnostics,edit_service,production_service,delivery_service,orchestrator}.py`<br>`src/reachreel/capabilities/{__init__,plugin,plugins,runtime,errors,schemas}.py`<br>`src/reachreel/capabilities/features/diagnostics/`<br>`tests/unit/test_{capabilities_runtime,plugin_conformance}.py` | `ruff`, `unittest`, `apdev check-chars`, `apdev check-imports` green; plugin conformance passes; direct `runtime.call("reel.job.status", ...)` & `reel.diagnostics.doctor` pass in `en` & `zh-CN`; zero-timeout test passes. |
| **Phase 2: All feature plugins & native Click CLI cutover** | 1. Implement the remaining 5 feature plugins under `capabilities/features/{stages,production,catalog,delivery,editing}/` and register them in `BUILTIN_PLUGINS`.<br>2. Build `cli/{root,local_commands}.py` backed by `GroupedModuleGroup` + `ExposureFilter` + `CliApprovalHandler` + `inspect` (`list`/`describe`/`validate`) + local utilities (`studio`, `config`, `cache`, `voices`).<br>3. Replace `cli/main.py` and delete `argparse` + `cli/contract.py` cleanly.<br>4. Update CLI unit & model-free integration tests (`say` + `segments` + FFmpeg) to the clean CLI surface; verify `--format json`, `--fields`, `--input`, `plan`, `suggest-cuts`, `undo`, `check-video --fail-on-warning`, and negative path/symlink/lock cases. | `src/reachreel/capabilities/features/{stages,production,catalog,delivery,editing}/`<br>`src/reachreel/cli/{main,root,local_commands}.py`<br>*(delete `src/reachreel/cli/contract.py`)*<br>`tests/unit/` · `tests/integration/` | Full unit, conformance, and FFmpeg integration suites pass; `reachreel` and `python -m reachreel` both work; zero `argparse` imports in `src/reachreel/`; cold-start `--help` / `status` benchmarked (< 100 ms target overhead). |
| **Phase 3: Studio HTTP & isolated worker cutover** | 1. Implement `capabilities/worker.py` (JSON stdin request, unbuffered progress logging, clean `runtime.close()`).<br>2. Switch `server/runner.py` to spawn `python -m reachreel.capabilities.worker` with bounded `SIGTERM` → `SIGKILL` process-group cancel.<br>3. Migrate all `server/app.py` routes to `ReachReelRuntime(include_internal=True)` and unified `REEL_*` → HTTP status mapping.<br>4. Expand `tests/unit/test_studio_server.py` to cover real subprocess queued/active cancel, duplicate enqueue, `flock` contention, and restart recovery. | `src/reachreel/capabilities/worker.py`<br>`src/reachreel/server/{app,runner}.py`<br>`tests/unit/test_studio_server.py` | Studio HTTP/SSE contracts pass; CLI and Studio produce identical disk artifacts for equivalent stage runs; cancellation leaves no orphan writer. |
| **Phase 4: Cleanup, docs sync, packaging & release smoke** | 1. Update `AGENTS.md` dependency direction rule and plugin contribution guidelines.<br>2. Update bilingual `USER_GUIDE.md`, `DEVELOPMENT.md`, `ROADMAP.md`, `README*.md`, and `CHANGELOG*.md` for the clean CLI flags (`--format json`, `--video-format`, `--output-path`, `plan`, `suggest-cuts`, `undo`, `inspect`).<br>3. Run `uv build` and install the wheel in clean Python 3.11 & 3.12 venvs outside the repo.<br>4. Run offline Apple Silicon real-footage smoke (portrait Chinese + landscape English: analyze → review → 1-line edit → resume → QA) and verify `apcore_kit.mcp` schema export compatibility (smoke only, not enabled by default). | `AGENTS.md`<br>`README*.md` · `CHANGELOG*.md`<br>`docs/{en,zh-CN}/{USER_GUIDE,DEVELOPMENT,ROADMAP,CAPABILITY_RUNTIME}.md` | All CI gates (`ruff`, `unittest`, `check_config_docs`, `check_changelog`, `apdev check-chars`, `apdev check-imports`, `uv build`) pass; clean wheel install & offline smoke green. |

### 6.1 Standard verification commands

Run on every PR:

```bash
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
python3 scripts/check_config_docs.py
python3 scripts/check_changelog.py
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports
```

Verify the `apcore==0.35.0` + `apcore-kit[cli]==0.3.1` runtime pair cleanly in Phase 1 (using local wheels during development or PyPI before release):

```bash
probe_dir=$(mktemp -d)
for py in 3.11 3.12; do
  uv venv --python "$py" "$probe_dir/venv-$py"
  uv --no-config pip install --python "$probe_dir/venv-$py/bin/python" \
    'apcore==0.35.0' 'apcore-kit[cli]==0.3.1'
  "$probe_dir/venv-$py/bin/python" -c '
from apcore_kit.core import APCore, APCoreOptions, ExecutorSettings, ModuleAnnotations, Registry
from apcore_kit.core.decorator import module
from apcore_kit.cli import build_module_command, CliApprovalHandler, ExposureFilter, ModuleErrorContext
from apcore_kit.cli.cli import GroupedModuleGroup
client = APCore.local(APCoreOptions(
    registry=Registry(),
    settings=ExecutorSettings(default_timeout_ms=0, global_timeout_ms=0),
))
client.executor.close()
print("probe ok")
'
done
```

<a id="execution-governance"></a>

## 7. Phase two unified execution governance

The CLI and worker share business exit codes, write locks and execution context. Studio HTTP settings, queue cancellation and event replay remain design targets.

Acceptance requires the same QA verdict across CLI and Studio, settings that survive a save and reload, and no lost checkpoints under concurrent writes. Canceling a run must stop its processes. After reconnecting, a creator can distinguish successive runs of one job and resume from the last valid artifacts.

**Scope.** The result, write protection and cancellation paths work with both structured and log-only workers. The stage order, public capability IDs and disk-based recovery remain unchanged.

### 7.1 Ownership and trust

**Skip product ACLs for this release.** The local CLI, Studio and its workers act for the same OS user. `APCore.local` already supports a single principal without a custom `Authorizer` or audit sink. Keep local defaults. There is no role matrix, identity store, ACL file or audit database to maintain. Reconsider this decision before accepting requests from distinct users, remote delegates or untrusted extensions with different file or action permissions.

- Keep Studio on loopback by default. Retain token and Origin checks, fixed routes, upload limits, preview allowlists and `resolve_job`. In `discover_jobs`, resolve each candidate and verify containment under `work_root` before reading job markers. Allow an explicitly pinned directory by exact canonical match. Studio and workdir status reject metadata symlinks whose targets are outside the job directory. Recheck the target before writing. The browser cannot select a capability ID, arbitrary path, host configuration or approval flag. `ExposureFilter` and `discoverable=False` control discovery only.
- Use `apcore_kit.core` for registry, schema validation, execution, approval and outcome observation. Keep explicit plugins, both executor timeouts at zero, bounded external commands and `runtime.close()` at host shutdown. Keep `apcore_kit.cli` for projection with `host_config=False` and `print_result=False`.
- Make one executor call per capability. `make` and batch orchestration call application services directly. Instrument stage boundaries in `Pipeline._run_stages` and the separate QA path, including cache hits, without recursively dispatching or relocking. Engines and per-frame, per-segment and per-cue loops stay framework-free.
- `AdmissionGuard.acquire(view)` receives module, caller, attempt, partition, generation and remaining time without inputs or workdir. Reserve it for measured in-process contention. Keep prerequisite checks in `Pipeline` and services, stale checks in `StageInputs.first_stale`, and cross-process exclusion in OS locks. A `Normalizer` can perform pure input normalization before validation. Neither it nor a `UnitOfWorkFactory` should own media I/O, retries or rollback of FFmpeg writes.

### 7.2 One call scope across three entry paths

| Entry and dispatch | Integration point | Completion owner |
|---|---|---|
| `cli/root.py` → `GroupedModuleGroup` → `runtime.executor` | Wrap `ReachReelGroup.invoke` in the host scope. Kit creates its own Core context. Wrapping `runtime.call` alone misses these commands. | `on_result`, `on_error` and the outer Click boundary |
| `server/app.py` → `StudioState.call_capability` → `runtime.call` | Bind the trusted configuration per request. Share the request ID across multiple calls such as job details. | The runtime records each capability result. HTTP maps it to the existing response. |
| `server/runner.py` → `capabilities/worker.py` → `runtime.call` | Store a run ID on `_QueuedRun` and pass it in `host_context` to every fresh stage process. | Worker reports the capability result. Runner owns stage and job state. |

1. Use `capabilities/outcomes.py` to generate `run_id=uuid4().hex` once per CLI invocation, HTTP operation or standalone Python call. An accepted queue item owns one run ID for all workers. Reuse the submitting HTTP operation's ID when it enqueues the run. A rerun gets a new ID and keeps `job_id`. Capture Core `trace_id` and `attempt_id` only when available. Exclude correlation IDs from browser inputs, cache keys, manifests and settings snapshots.
2. Retain immutable `HostContext` and `use_host_context` in `pipeline/context.py` for configuration, cache and languages. Bind a fresh per-call capture with a `ContextVar` token and reset in `finally`. Pass callbacks explicitly to manually created threads. For Studio, worker and direct Python calls, create `Context.create(data={"run_id": run_id, "origin": origin})` when no context is supplied. Preserve supplied contexts. Use the host scope for CLI correlation. Avoid undeclared schema fields, private Kit hooks and serialized Core objects.
3. Give each `runtime.call` its own result container, including nested calls. For example, `reel.job.edit` followed by `job_detail()` → `reel.job.status` shares one run ID and yields two independent verdicts. Finalize and restore the previous scope even on exceptions. A failed refresh must never replay a completed write.
4. Keep the synchronous `runtime.call` dictionary/exception contract. An async `invoke` would return an `InvocationOutcome`. Never dispatch again to retrieve it. Exclude help, Click parsing, local utilities, `inspect validate` and `--dry-run` from execution counts. Keep `plan` and `suggest-cuts` as business previews.

### 7.3 One business verdict with optional Core diagnostics

CLI and worker share the pure `result_exit_code(result)` in `capabilities/outcomes.py`. Compute it on the full result before rendering or `--fields` selection. Prioritize a nonzero integer `exit_code`, then a nonzero integer `summary.exit_code`, then `ok is False` → 1, otherwise 0. Exclude booleans from every integer check, including the human renderer return value. For example, `{"exit_code":true,"summary":{"exit_code":3}}` must yield 3. Retain genuine nonzero renderer overrides during migration and verify parity with JSON and worker results.

| Probe on the pinned SDK | Core observation | Product behavior |
|---|---|---|
| `check-video` on an empty temporary workdir | `module_outcome="ok"` | The report has `ok=false`, `summary.exit_code=1`. Return the report, exit 1 and fail the queued stage. |
| Module raises a domain error during execution | Error snapshot available | Translate `ModuleError` once via §4.5. Preserve suggestions and retry metadata. |
| Missing module, missing required field or denied approval | No snapshot in these probes | Record the rejection at the host. Use Kit's existing error formatting once. |
| Worker terminated before returning | Snapshot may be absent | Runner resolves cancellation or abnormal exit from the child process. |

**Consumers and defaults**

| Data | Consumer and lifetime |
|---|---|
| Business verdict, process exit and domain error | Always compute once. CLI and worker use the exit code. Studio preserves its HTTP envelopes and maps domain errors via §4.5. |
| Run and stage state | Runner owns the existing `events.jsonl` stream and SSE replay. Add `run_id` to its events. Never append a second terminal event from an observer. |
| Core details | Opt in per runtime. The host emits one structured `DEBUG` record per dispatch to the `reachreel.execution` logger. CLI `--verbose` sends it to stderr. Ordinary Studio and worker runs keep diagnostics off. |

The default is `outcome_observers=()`. CLI `--verbose` logs host fields. Python callers can supply `create_runtime(outcome_observers=(ExecutionObserver(),))` with `ExecutionObserver` from `reachreel.capabilities.outcomes` and enable `DEBUG` logging for Core details. The observer only copies selected snapshot fields into the current invocation.

At the host boundary, record `run_id`, `origin`, `module_id`, verdict, exit or error code and elapsed time. When available, copy only `trace_id`, `attempt_id`, `execution_state`, `module_outcome`, `duration_ms` and `error_code` from the Step 11 snapshot. Measure total host time separately from Core execution time. Discard inputs, outputs, free text, paths, prompts and credentials even if marked redacted. Keep observers free of disk and network I/O. A disabled or failing observer must leave behavior unchanged. No extra log files or audit store.

Kit calls `on_error(ModuleErrorContext)` before printing. Capture the error and return normally. Finalize once, even when `on_result` raises `SystemExit`. Track output failures separately from successful writes. Never retry a write based solely on `retryable`.

Kit can exit on interruption before its error callback. The CLI executor adapter records the module at actual dispatch and forwards preflight unchanged. An interrupted execution records 130 once and propagates the interruption. Worker approval denial and timeout exit 46. Invalid or missing modules exit 2 in the worker, with `unknown` in the diagnostic record in place of the supplied identifier.

CLI and worker map `SCHEMA_VALIDATION_ERROR` to 45 and `EXECUTION_CANCELLED` to 130. Capture the full result of `call_with_trace` before Kit prints `--trace`. When Ctrl-C interrupts trace output, rendering or formatting after a result, keep the business verdict and `business_exit_code`, record `output_failed=true` and `exit_code=130` once, and propagate the interrupt.

**Already implemented.** `REEL_ERROR_SPECS` drives the application registry and CLI/HTTP mappings. `REEL_VOICE_PROFILE_NOT_FOUND` and `REEL_INPUT_NOT_FOUND` already map to 2/404, and `REEL_VOICE_PROFILE_EXISTS` to 1/409. Retain `test_all_emitted_error_codes_are_registered` for literal `REEL_*` codes and the mapping assertions in `test_voice_profiles.py`. Preserve SDK codes such as `APPROVAL_DENIED`. `APCoreOptions` has no application error-registry parameter.

### 7.4 Confirmation and consistent writes

**Deletion.** `reel.voice_profile.delete` declares `destructive=True` and `requires_approval=True`. Unattended denial returns 46, `--yes` permits one execution and `--dry-run` reports the approval requirement without writing. Direct callers must explicitly supply a handler. Studio and worker do not offer interactive approval. Deletion rejects symlinks at the voice directory or profile. The CLI shows the resolved directory in the prompt. The invocation carries its path, device, inode and change time. Recheck these before removal and stop if the configuration redirects the operation or the directory changed. Creation, replacement and deletion take the same nonblocking lock on the voices directory. Move the entry into a private directory on the same filesystem, then verify the device and inode again before recursive removal. On a mismatch or removal error, restore surviving files or report their retained location if the name is occupied.

**CLI confirmation contract.** Kit 0.3.1 honors `APCORE_CLI_AUTO_APPROVE=1` with `host_config=False` and can write its TTY prompt to stdout. The `ApprovalHandler` adapter lives in `cli/approval.py`. Keep Core's approval gate and return a typed `ApprovalResult`. Use the following order for deletion.

1. Reject a missing or mismatched command context, nested request or unidentifiable target. Match the top-level invocation to the request module and use the validated profile name from the request. Never inherit approval from another command.
2. Approve an explicit `-y/--yes` only when Click reports `ParameterSource.COMMANDLINE` for `yes`. Ignore ambient auto-approval for deletion. Without explicit consent, reject noninteractive input, redirected output and machine formats including `--fields`, `--stream` and `--strict-stream`. Never read confirmation from a JSON input stream.
3. For an interactive text command, localize the target and deletion consequence via `t()` and use `click.confirm(..., default=False, err=True)`. Avoid process-wide `redirect_stdout`. Preserve `--approval-timeout`, then `APCORE_CLI_APPROVAL_TIMEOUT`, then 60 seconds, bounded to 1–3600 seconds. Restore timers and signal handlers in `finally`. Return `timeout` on expiry and `rejected` on refusal, EOF or interruption. Fail closed if a bounded prompt is unavailable.
4. Keep conditional creation and export under explicit overwrite checks. Built-in policy rules match module metadata. Limit Studio's automatic export overwrite to the managed destination. No new approval prompt for ordinary creation, previews or rerenders.

**One lock owner per write.** Extract the nonblocking directory `flock` from `pipeline/orchestrator.py` into a shared application context manager. Keep `_serialize_workdir_write` as a caller. A second open of the same directory can conflict with this process's own lock. Public write services acquire once, reread under the lock, call an internal helper that assumes ownership, then release in `finally`. Apply this rule to editing, settings and QA. Never call a locking entry point from a locked helper. Read-only previews remain free of writes.

1. Move `PUT /api/jobs/{id}/settings` from direct manifest writes to `reel.internal.update_settings` in the editing plugin. Preserve the flat HTTP body and `{ok, updated, job}` response. Resolve the workdir server-side and pass `{workdir, changes}` to a hidden, non-readonly module. Filter to the existing allowlist, reject empty patches, validate ranges, finite numbers and strict booleans. Test the change from coercing strings such as `"false"`.
2. In `pipeline/edit_service.py`, lock, reread the manifest, update `settings_snapshot` and synchronize overlapping `render_settings` fields only for legacy jobs, stamp `artifact_inputs[stage].studio_settings_rev` only for affected stages, and publish once via `atomic_write_json`. Release before refreshing job details. Invalid input returns 400. Contention returns `REEL_WORKDIR_BUSY` / 409 with no write.
3. Move standalone `CheckVideoModule` settings resolution, report generation and `attach_to_manifest` into a locked service. Reuse the inner operation from already-locked `Pipeline.run`. Publish the report before its manifest reference. File replacements are atomic individually. After interruption validate disk state and rerun pending work.
4. Settings and QA validate locked manifests, reject corrupt files and strip legacy endpoint credentials.

A pipeline built from a job context carries the manifest used to resolve its settings. After acquiring the directory lock, compare that snapshot with disk before any stage writes. On a mismatch return `REEL_WORKDIR_BUSY` and ask the caller to reload. Refresh the snapshot under the lock after each successful operation. For jobs with only `scenes.json`, preserve the validated video reference when saving settings. Reject unknown `quality` values. Both QA entry points validate the manifest structure before replacing `qa.json`.

For a batch continuation with the same source, copy the batch settings per job and inherit its editable fields. Explicit overrides still win.

For partial manifests, recover a missing video reference from validated `scenes.json` during settings, import and QA writes. Compare the report summary with the flat or nested manifest summary. Missing, malformed or inconsistent summaries leave QA pending even when `qa.json` exists.

Use `continuation_stages` for job, edit, and batch runs. Plan explicit editable changes before deciding to reuse an item. A failed QA check or a warning under strict mode requires a new check unless skipped. Standalone rendering preserves the last mix settings. Explicit `make --only` options for future stages are saved with pending markers. Importing subtitles or a complete narration satisfies only `subtitles` or `tts` respectively. Respect each editable field’s owning stage before applying prefix rules. Changing `subtitle_preset` only affects rendering and its dependents. Record the last mix target in `mix_loudness` so a render alone cannot attribute a deferred target to existing audio.

QA checks the consistency of checks, counts, verdict and exit code. A threshold change alone schedules QA once.

### 7.5 Progress, cancellation and recovery

Extend `core/progress.py` with an optional synchronous sink. Emit typed counts at their origin independently of INFO logging. Retain human logs and heartbeats. Mark completion after checkpoint publication. `Context.report_progress` is async. Future async modules can use `with_progress_reporter` and await the callback. Avoid creating an event loop per update in synchronous media code.

Negotiate `event_protocol=1` in the trusted worker request. On supported POSIX hosts, inherit a dedicated pipe using `pass_fds`. Pass its write descriptor number in a Runner-controlled environment variable. Close unused descriptors immediately and drain concurrently with merged stdout/stderr logs. Legacy workers or absent negotiation keep log-only behavior. Never parse tool output as control messages.

```json
{"v":1,"kind":"progress","done":12,"total":40}
```

```json
{"v":1,"kind":"result","exit_code":1,"error_code":"REEL_STAGE_FAILED"}
```

- Use UTF-8 JSON lines up to 4 KiB. Require integer `done >= 0`, optional positive `total >= done`, and allow optional trace ID and registered error code on results. Drop malformed, oversized and unknown frames. Coalesce progress to four updates per second per worker. Use bounded nonblocking writes so a slow client cannot stall rendering.
- Runner supplies job, run, stage, time and sequence. Add optional `run_id` and structured progress to SSE while preserving existing events and `since` replay. Seed `seq` once from the last valid record per active stream under the runner lock. Avoid rescanning `events.jsonl` on each update. Handle a truncated tail before appending. Keep logs out of the control path.
- In `server/app.py`, emit an SSE `id` for sequenced events and resume after the larger valid cursor from `Last-Event-ID` and `since`. In `server/static/app.js`, subscribe to `progress` in `connectEvents`, deduplicate by `seq` and update counters for the current `run_id` only. Drop progress first on subscriber overflow. Disconnect if a terminal event cannot be delivered so the client can replay it.
- Check cancellation before spawn and again when installing `_active_proc`. Terminate the process group with `SIGTERM`, escalate after five seconds to `SIGKILL`, reap and close readers. Accepted cancellation wins over a racing success. Otherwise process exit is authoritative even with a missing or contradictory result frame. Emit one `stage_end` per started stage and one `job_end` per run while the runner lives. On restart reload the manifest and artifacts, recompute pending stages and assign a new run ID.

### 7.6 Delivery order and release gates

| Slice | Files and acceptance criteria |
|---|---|
| 1 · P0 · Outcomes and context | `capabilities/{runtime,outcomes,errors,worker}.py`, `cli/root.py`, `server/app.py`. Interleave distinct configurations, inject observer failure and test direct calls, Click, HTTP and worker. Compare strict QA, batch failures, schema errors, JSON and field selection. Assert one verdict and no leaked data. |
| 2 · P0 · Writes and confirmation | Editing, stages and voice-profile plugins, pipeline services, Studio routes and CLI handler. Hold a real cross-process lock during settings and QA. Test invalid patches, symlink escape, pinned jobs, approval denial, environment bypass, explicit confirmation and preflight with temporary profiles. |
| 3 · P1 · Structured progress | `core/progress.py`, orchestrator, worker and `server/runner.py`. Ship readers before writers. Test old workers, malformed frames, cancellation during spawn, TERM-resistant children, reconnect by sequence and a successful subsequent run. |
| 4 · P1 · Release checks | Run repository gates and generated-media resume tests on Python 3.11 and 3.12. Compare cache keys, artifacts and manifests. Benchmark 30 paired cold starts and large catalog calls with observation on/off. Proposed median overhead budgets are 10 ms for startup and 5% for large results because Core copies snapshots per observer. |

Extend `test_capabilities_runtime.py`, `test_plugin_conformance.py`, `test_cli_json_status.py`, `test_voice_profiles.py`, `test_studio_server.py` and `test_live_progress.py` under `tests/unit/`. Exercise generated-media recovery in `tests/integration/test_resume.py`.

Deliver slices independently. Update both languages of user docs, locale catalogs and changelogs with behavior changes. Disable optional telemetry by removing the observer tuple and omit protocol negotiation to revert to log-only workers. Keep write locks and confirmation in place. No new service, dependency, configuration file or manifest migration is required.
