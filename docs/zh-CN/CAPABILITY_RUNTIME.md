[English](../en/CAPABILITY_RUNTIME.md) | **简体中文**

# 能力运行时

本文定义 ReachReel 基于 Python `apcore`（`0.35.0`）与 `apcore-kit[cli]`（`0.3.1`，通过 `apcore_kit.core` 重新导出 `apcore`）的全新插件模块化架构规范。由于项目仍处于早期开发阶段，本方案不背负历史 `argparse` 兼容包袱，直接采用能力优先的插件模型：每个功能域是一个自包含的 `FeaturePlugin`，向运行时注册带类型的 `apcore` 模块，由 `apcore_kit.cli` 通过 `GroupedModuleGroup` 与 `ExposureFilter` 原生投影为 CLI，并由 ReachReel Studio 共享同一运行时。

相关文档：[开发文档](DEVELOPMENT.md)、[桌面版与多前端架构](DESKTOP_ARCHITECTURE.md)、[扩展与分发设计](EXTENSIONS_AND_DISTRIBUTION.md)、[视频分析与裁剪](VIDEO_ANALYSIS_AND_CUTTING.md)、[路线图](ROADMAP.md)。

[统一执行治理](#execution-governance)涵盖调用结果、写入一致性、操作确认、取消及进度回放。

## 1. 架构原则与边界

ReachReel 的核心价值是全本地、可续跑的视频旁白制作工厂（`workdir` + `manifest.json` + 阶段中间产物 + QA 闸门）。本次重构将庞大的单体 `argparse` CLI（`cli/main.py`，约 2.2k 行）与过载的编排器（`pipeline/orchestrator.py`，约 3.8k 行）替换为插件模块化的能力运行时，同时完整保留已经验证的 Python 媒体与 ML 核心层（`engines/`、`media/`、`generation/`、`domain/`）。

### 1.1 为什么选择 Python `apcore 0.35.0` + `apcore-kit 0.3.1`

- **原生契合 Python 媒体与 ML 栈：** ReachReel 的媒体处理与本地模型流水线（`mlx-audio`、`mlx-whisper`、`misaki[zh]`、`opencv-python-headless`、`numpy`、FFmpeg、Ollama）均为 Python 实现，直接接入 Python `apcore` / `apcore-kit` 可完整保留下层能力，无需额外 sidecar 或跨进程通信开销。
- **单依赖接入并共享 Core：** `apcore-kit==0.3.1` 声明依赖 `apcore>=0.35.0,<0.36`，并通过 `apcore_kit.core` 完整转导出所有公开 Core 模块且保持对象恒等（`apcore_kit.core.Registry is apcore.Registry`）。ReachReel 在 `pyproject.toml` 中声明 `apcore-kit[cli]>=0.3.1,<0.4`，统一经 `apcore_kit.core` 导入 Core、经 `apcore_kit.cli` 导入 CLI 适配层。
- **固定 11 步治理执行链（无旧中间件包袱）：** `apcore 0.35.0` 移除了可编辑洋葱中间件链，改用强类型扩展点（`Normalizer`、`AdmissionGuard`、`ResourceFactory`、`UnitOfWorkFactory`、`OutcomeObserver`）、两阶段 `Authorizer`、`ErrorCodeRegistry` 与结构化 `InvocationOutcome`。
- **基于 Kit 原语的插件优先扩展：** 不再维护双 CLI，不再在 `contract.py` 反射 `argparse` 内部结构，也不必每加一个特性就修改中央 CLI 文件；每个功能域落在独立插件包中，其注册的 `apcore` 模块自动获得 CLI 投影（`GroupedModuleGroup` + `build_module_command`）、`--format json|table|yaml|jsonl`、`--fields`、`--input`、`--trace`、`--dry-run` 调用预检以及机器可读发现命令（`inspect list|describe|validate`）。
- **平滑衔接未来扩展与多入口：** 基于干净、Schema 优先的插件注册表，后续如需提供可选的 `apcore_kit.mcp` / `apcore_kit.a2a` 入口只需约 20 行薄适配，并可直接对接 `apcore_kit.packs` 与 `apcore_kit.toolkit.BindingLoader` 实现[扩展与分发设计](EXTENSIONS_AND_DISTRIBUTION.md)。

### 1.2 两层插件模型（以及为什么采用显式清单而非目录盲扫）

ReachReel 将可扩展性清晰划分为两层，确保新开发者一眼就能定位代码归属：

| 插件层次 | 扩展什么 | 实现机制 | 是否经过 `apcore Executor` |
|---|---|---|---|
| **A 层：特性插件（`capabilities/features/*`）** | 面向用户的命令、工作流与 Studio 操作（`diagnostics`、`stages`、`production`、`catalog`、`delivery`、`editing`，以及未来新增的 `cover`、`highlights` 等） | 轻量 `FeaturePlugin` 协议，向 `FeatureHost` 注册带类型的 `apcore` 模块、错误码与 TTY 渲染器 | **是**（粗粒度应用操作） |
| **B 层：引擎 / 策略插件（`engines/`、`media/`）** | 可替换的底层实现（新 TTS 引擎如 IndexTTS2/Piper、VLM/LLM 适配器、动作分析器、剪辑工程导出器） | 纯 Python `Protocol` + 显式 `ProviderRegistry`，**零 `apcore` 依赖** | **否**（逐帧、逐段循环绝不经过 `Executor`） |

**以显式静态插件清单替代启动期目录扫描：** `apcore_kit.toolkit` 虽然提供 `ConventionScanner` 和 `DefaultDiscoverer`，但二者会在启动时通过 `importlib.exec_module` 执行目录下全部 `.py` 文件，容易拖慢 `--help` 冷启动、误触发重型 ML 库导入，且不利于静态分析。内置插件改为在 `capabilities/plugins.py` 的 `BUILTIN_PLUGINS` 中显式列举，兼顾快速启动、确定性行为，以及 `ruff`、`mypy`、`apdev check-imports` 100% 静态可校验。

### 1.3 坚持的核心不变量 vs. 主动卸下的历史包袱

| 坚持保留（产品与系统不变量） | 主动卸下（早期阶段历史包袱） |
|---|---|
| 磁盘即真值：`workdir` + `manifest.json` + 阶段中间产物 + 原子写入（`atomic_write_json`） | 双 CLI 并存开关（`REACHREEL_CAPABILITY_CLI`）及长期保留旧 `argparse` 解析路径 |
| 工作目录单写入方 `fcntl.flock` 写锁（`_serialize_workdir_write`） | `cli/contract.py` 中的 `argparse` 私有属性反射（改用 `apcore` 原生 Registry / Schema 发现） |
| Studio 操作系统级进程隔离（`JobRunner` 子进程 + `SIGTERM`→`SIGKILL` 进程组终止） | 与 Kit 冲突的旧参数名（`--format mp4\|mov`、`--output-file`、命令前后双位置全局参数、`-s`/`-u` 兼容壳） |
| 全本地离线执行；禁止隐式读写 `~/.apcore-cli/` 配置或审计文件（`host_config=False`） | `orchestrator.py` 中的旧符号转发壳与 2,200 行单体 `cli/main.py` |
| 中英双语界面（`i18n.t()`）+ 纯英文 Python 源码（`apdev check-chars`、`apdev check-imports`） | 让 `--dry-run` 同时承担 `apcore` 调用预检与 ReachReel 业务计划预览两重含义 |
| Core 零超时配置（`default_timeout_ms=0, global_timeout_ms=0`），确保 20 分钟的 ML / FFmpeg 阶段不被 30s / 60s 默认超时掐断 | 每加一个新特性就要改动中央 CLI 与 worker 路由表 |

**非目标：** 重写 `engines/`/`media/`/`generation/`/`domain/`、引入 `apcore.yaml` 替代 `core/config.py`（TOML）、启动时盲扫任意第三方 `.py` 文件、用进程内 `AsyncTaskManager` 替代 Studio 的隔离子进程 `JobRunner`、引入新任务数据库，或默认开启 MCP / A2A 网络监听。

## 2. 目标架构与包目录结构

```text
CLI（Click 根命令 + GroupedModuleGroup）      Studio（HTTP/SSE + 单 worker 串行 JobRunner）
  - 插件能力自动投影为命令                     - 同步路由 -> runtime.call()
  - ExposureFilter 自动隐藏 reel.internal.*   - 长耗时阶段 -> 隔离 worker 子进程
  - inspect（list/describe/validate）
  - 本机工具（studio/config/cache/voices）
                     \                                  /
          src/reachreel/capabilities/（每进程组合装配 + FeatureHost）
          apcore_kit.core：Registry + 治理 Executor + APCore + ErrorCodeRegistry
          BUILTIN_PLUGINS -> capabilities/features/{diagnostics,stages,production,...}/
                                      |
          src/reachreel/pipeline/（清晰且零 apcore 依赖的应用服务层）
          context.py · diagnostics.py · edit_service.py · production_service.py
          delivery_service.py · orchestrator.py · batch.py · catalog.py · qa.py
                                      |
          generation/ · engines/ · media/ · domain/  ->  core/
                            磁盘上的 workdir 与中间产物
```

### 2.1 单向依赖方向

同步更新 `AGENTS.md`（由 CI 中的 `apdev check-imports` 强制校验）：

```text
{cli, server} -> capabilities -> pipeline -> {generation, engines, media, domain} -> core
```

- `core/`、`domain/`、`media/`、`engines/`、`generation/` 和 `pipeline/` **严禁导入 `apcore`、`apcore_kit` 或 `click`**。
- `capabilities/` 仅依赖 `apcore_kit.core` 与 `pipeline/`（以及 `core/` / `domain/` 的共享类型），绝不反向导入 `cli/` 或 `server/`。
- `capabilities/features/<name>/` 下的各特性插件**禁止互相导入**；共享模型、错误码与业务编排分别沉淀到 `capabilities/schemas.py`、`capabilities/errors.py` 或 `pipeline/`。
- **禁止阶段递归分派：** `reel.job.make` 直接委托给既有的 `Pipeline.run` / `BatchPipeline.run` 状态机，确保单次加锁、单次 manifest 读取与一致的缓存键。

### 2.2 目标代码布局

```text
src/reachreel/
  capabilities/
    __init__.py            # 公开导出：ReachReelRuntime、create_runtime、FeatureHost、FeaturePlugin
    plugin.py              # 薄 FeaturePlugin 协议与 FeatureHost（约 40 行）
    plugins.py             # 显式静态清单 BUILTIN_PLUGINS（每新增一个特性仅加 1 行）
    runtime.py             # 每进程装配 Registry + 治理 Executor + APCoreOptions（零超时）
    errors.py              # REEL_* ErrorCodeRegistry + DomainError -> ModuleError 转换
    schemas.py             # 共享 Pydantic v2 基类（ConfigDict(extra="forbid")）与混入字段
    worker.py              # Studio JobRunner 调用的隔离子进程入口
    features/              # 自包含的内置特性插件目录
      diagnostics/         # 最小教科书范本插件（status、doctor）
        __init__.py        # 导出 `plugin: FeaturePlugin`
        schemas.py         # Pydantic v2 输入输出模型
        modules.py         # apcore Module 类实现（惰性导入 pipeline/）
        renderers.py       # 双语 TTY 人类可读渲染器及可选退出码钩子
      stages/              # analyze、script、voiceover、subtitle、mix、render、check-video
      production/          # make、plan、run、batch-plan
      catalog/             # scan、pick
      delivery/            # prepare-post、export、evidence、licenses
      editing/             # edit、suggest-cuts、import、undo、internal.audition_segment
  pipeline/
    context.py             # 设置覆盖、manifest 快照继承、路径解析与越界校验
    diagnostics.py         # workdir_status、doctor_report（从 orchestrator.py 彻底迁出）
    edit_service.py        # 统一的 edit / suggest_cuts / import / undo / audition / 待办续跑编排
    production_service.py  # 单任务续跑与制作、批量制作、业务计划预览
    delivery_service.py    # 发布包、剪辑工程导出、证据包、音乐授权说明
    orchestrator.py        # 聚焦于 Pipeline 阶段执行与 fcntl.flock 单写协调
    batch.py / catalog.py / qa.py / stage_inputs.py / narration_timing.py
  cli/
    main.py                # 入口：前置扫描 --config/--ui-language -> Click 根命令 -> runtime.close()
    root.py                # 基于 GroupedModuleGroup + ExposureFilter + inspect 命令组的干净 Click 根命令
    local_commands.py      # 仅限本机执行的宿主工具：studio、config、cache、voices
  server/
    app.py                 # 保留 HTTP/SSE、鉴权与预览白名单；业务路由统一调 runtime.call()
    runner.py              # 单 worker 串行队列，拉起 `python -m reachreel.capabilities.worker`
```

## 3. `FeaturePlugin` 与 `apcore 0.35.0` + `apcore-kit 0.3.1` 的融合设计

以下合约均已对照本地 `apcore 0.35.0`（`core/python/v0.35.0`）与 `apcore-kit 0.3.1`（`kit/python/v0.3.1`）源码核实。

### 3.1 职责边界：`apcore-kit` 负责什么 vs. `FeaturePlugin` 负责什么

`apcore-kit` 承担所有通用插件基础设施；ReachReel 的 `FeaturePlugin` 仅补充 Kit 不掌握的三项产品级逻辑（双语 TTY 渲染器、自定义 QA 退出码、按特性原子注册单元）：

| 能力维度 | 由 `apcore-kit 0.3.1` 原生提供 | 由 ReachReel `FeaturePlugin` 提供 |
|---|---|---|
| **模块注册与元数据** | `apcore_kit.core.Registry`、`Module`、`ModuleAnnotations`、`ModuleExample`、`metadata["display"]` | 每个插件实现 `schemas.py` + `modules.py`，在 `register(host)` 中写入 `host.registry` |
| **CLI 投影与命令分组** | `GroupedModuleGroup` + `build_module_command(..., host_config=False, print_result=False)` 自动读取 `display.cli.group` 与 `display.cli.alias` | 零改动 `cli/root.py`：`group=""` 挂为顶层命令（如 `reachreel status`），`group="cover"` 自动生成嵌套命令组（`reachreel cover generate`） |
| **可见性与内部隔离** | `ExposureFilter(mode="exclude", exclude=["reel.internal.*"])` 自动从 `--help` 与补全中隐藏内部能力 | Studio 专属能力统一归入 `reel.internal.*` 且标记 `discoverable=False` |
| **交互确认** | Core 检查 `requires_approval=True`、`destructive=True`，Kit 提供 `-y/--yes`。 | CLI 宿主按第 7.4 节确认音色档案删除操作。 |
| **发现与自文档** | `apcore_kit.cli.discovery`（`list`、`describe`、`validate`）+ 标签过滤 | 为每个能力打上 `plugin:<name>` 标签，自动支持 `reachreel inspect list --tag plugin:delivery` |
| **结构化错误与引导** | `ErrorCodeRegistry`、`ModuleError(suggestion=..., ai_guidance=..., retryable=...)`、`apcore_kit.cli.module_errors` | 插件向 `host.error_codes` 注册 `REEL_<DOMAIN>_*` 领域错误码 |
| **跨插件可观测性** | 第 11 步 `OutcomeObserver` | `create_runtime()` 默认未挂载观察器。第 7 节说明可选诊断和执行前拒绝的处理。 |
| **双语 TTY 输出与 QA 退出码** | `GroupedModuleGroup` / `build_module_command` 的 `on_result` 钩子 | 插件向 `host.renderers` 注册可选 `HumanRenderer`；显式指定 `--format json\|table\|yaml` 时直接走 `format_exec_result()` |
| **未来签名包与外部插件** | `apcore_kit.packs.PackManager` + `apcore_kit.toolkit.BindingLoader(trusted_package_prefixes=...)` + `DisplayResolver` | 现阶段使用静态 `BUILTIN_PLUGINS`；未来 E1+ 将已校验的数据包/绑定接入同一个 `Registry` |
| **未来 MCP / A2A 暴露** | `apcore_kit.mcp` / `apcore_kit.a2a` 直接消费同一个 `Registry` + `Executor` | 无需重写插件，`display.mcp` 与 `ai_guidance` 开箱即用 |

### 3.2 插件宿主契约（`capabilities/plugin.py`）与运行时工厂（`capabilities/runtime.py`）

Core 的 `ExecutorSettings` 默认单次超时 `default_timeout_ms=30_000`（30 秒）、调用树全局超时 `global_timeout_ms=60_000`（60 秒）。在 `apcore-kit 0.3.1` 中，`apcore_kit.app.create_app()` 不提供无 YAML `Config` 时的 `settings: ExecutorSettings` 直传参数（加载 `Config` 会引入 `PyYAML`）。因此 ReachReel 统一通过 `apcore_kit.core` 中的 `APCore.local(APCoreOptions(...))` 直接装配每进程运行时：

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
    id: str       # 例如 "reachreel.diagnostics"
    version: str  # 例如 "1.0.0"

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

源码核实的 4 项实现要点：

1. **区分 `apcore_kit.core.module` 与 `apcore_kit.core.decorator`：** 在 `apcore 0.35.0` 中，`apcore_kit.core.module` 是子模块（包含 `Module` 和 `ModuleAnnotations`），**不是** `@module` 装饰器函数（`apcore-kit 0.3.1` 已修正上游调用）。插件模块推荐实现 `Module` 协议类（设置 `native_inputs = True`、Pydantic `input_schema`/`output_schema`、`description`、`annotations`、`tags`、`metadata`、`examples`、`execute(inputs, context)`），或使用 `from apcore_kit.core.decorator import module`。
2. **重依赖延迟导入：** `plugin.register(host)` 仅注册轻量级描述符；`engines/`、`media/`、`mlx-*`、`cv2` 一律在 `execute()` 内按需导入，确保 `--help`、`status` 和 `inspect` 冷启动快且不加载模型。
3. **零隐式磁盘副作用：** `APCore.local(...)` 自动设置 `local_zero_config=True` 与 `audit_disabled=True`，不扫描 ACL、不读 `apcore.yaml`、不写 `~/.apcore-cli/`。
4. **显式资源回收：** CLI `main()`、Studio `serve_studio()` 以及 `worker.py` 均在 `finally:` 中调用 `runtime.close()`，确保安全关闭 Core 内部 `_SyncBridge` 事件循环线程。

### 3.3 `apcore-kit 0.3.1` 分层选用矩阵

| `apcore-kit 0.3.1` 子层 | 选用策略 | 说明 |
|---|---|---|
| `apcore_kit.core` | **核心采用** | `Registry`、`Executor`、`APCore`、`APCoreOptions`、`ExecutorSettings`、`Module`、`ModuleAnnotations`、`ModuleExample`、`ModuleError`、`ErrorCodeRegistry`、`Context`、`CancelToken`、`ProgressReporter`、`OutcomeObserver`。 |
| `apcore_kit.cli` | **CLI 适配层** | `GroupedModuleGroup`、`build_module_command`、`CliApprovalHandler`、`ExposureFilter`、`ModuleErrorContext`、`register_list_command`、`register_describe_command`、`register_validate_command`、`format_exec_result`。一律传 `host_config=False`。 |
| `apcore_kit.ops` | **可选观测器** | 后续可通过 `outcome_observers` 挂载 `LoggingObserver` / `MetricsObserver`（无旧中间件）。 |
| `apcore_kit.config` | **不采用** | 产品设置继续由 `core/config.py`（TOML + `REACHREEL_*` 环境变量 + `manifest.settings_snapshot`）管理。 |
| `apcore_kit.runtime` | **不采用** | Studio 必须保留操作系统子进程隔离（`JobRunner`），不改用进程内 `AsyncTaskManager`。 |
| `apcore_kit.packs` | **留待后续（E1）** | 对应[扩展与分发设计](EXTENSIONS_AND_DISTRIBUTION.md)的签名提示词/工作流数据包。 |
| `apcore_kit.toolkit` | **留待后续（E2）** | `BindingLoader(trusted_package_prefixes=...)` + `DisplayResolver` 用于未来可选外部绑定包。 |
| `apcore_kit.mcp` / `a2a` | **Phase 4 后可选 extra** | 可直接基于同一个 `Registry` + `Executor` 提供可选 `reachreel[mcp]`。 |

## 4. 能力目录、CLI 设计与插件开发规范

### 4.1 与 `apcore_kit.cli` 原生对齐的 CLI 约定

卸下旧 `argparse` 兼容包袱后，所有命名冲突与语法割裂可在设计期一次性清零：

| 设计点 | 面向 0.35 / Kit 0.3 的干净约定 | 带来的收益 |
|---|---|---|
| **输出格式** | 统一采用 `apcore_kit.cli` 原生 `--format text\|json\|table\|yaml\|jsonl` 与 `--fields`（省略 `--format` 且未传 `--fields` 或显式 `--format text` 时统一走插件 `HumanRenderer`；显式 `--format json` 等输出机器格式） | 全插件机器输出一致，省去 24 处手写 `--json` 分支。 |
| **视频封装格式选项** | `export` 与 `pick` 改用 `--video-format mp4\|mov` | 彻底消除与 Kit 保留字 `--format` 的冲突，两条命令 100% 原生生成。 |
| **输出文件路径选项** | `licenses` 改用 `--output-path`（字段 `output_path: str \| None`） | 避开 `schema_parser.py` 将 `*_file` 自动映射为 `click.Path(exists=True)` 导致无法创建新文件的陷阱。 |
| **确认与审批** | `ReachReelApprovalHandler` 继承 `CliApprovalHandler` | 将 `yes` 保留给 Kit 的 `-y/--yes` 选项，见第 7.4 节。 |
| **业务预览 vs. 调用预检** | 独立提供 `plan`、`batch-plan` 与 `suggest-cuts`（`readonly=True`）；`--dry-run` 专用于 `apcore` 原生调用预检（`Executor.validate()`） | 彻底区分“Schema/权限预检”与“读取视频/缓存计算业务执行计划”。 |
| **布尔开关** | 统一使用正向命名的 Pydantic `bool \| None` 字段（`--bgm/--no-bgm`、`--oral-polish/--no-oral-polish`、`--speech/--no-speech`、`--enabled/--no-enabled`） | 原生契合 `schema_to_click_options` 自动生成的 `--flag/--no-flag` 开关对，无双重否定。 |
| **可重复与结构化参数** | 使用可重复标量数组（`--join-clips "clip.mp4:0-5"`、`--segment-audio "1=/path/a.wav"`）及 JSON/`@file` 对象（`--join-details`） | 由 `apcore_kit.cli.schema_parser` 原生解析（`multiple=True`、`VALUE\|JSON`、`JSON\|@FILE`）。 |
| **全局选项位置** | 统一放在 Click 根命令：`reachreel [--language zh\|en] [--ui-language en\|zh\|zh-CN] [--content-language zh\|en] [--voice-language TAG] [--config FILE] [--verbose \| -q] [--cache-dir DIR] [--no-cache] <command> ...` | 标准 Click 习惯，删除约 200 行前后双位置选项拼接代码。 |
| **机器契约发现** | 提供 `reachreel inspect list\|describe\|validate`，由 `apcore_kit.cli.discovery` + `SchemaExporter` 驱动 | 彻底删除 169 行反射 `argparse` 的 `cli/contract.py`，直接输出标准 JSON Schema、标签与示例。 |

### 4.2 Click 根命令装配（`cli/root.py`）

不直接整套挂载 `create_cli()`，因为源码核实即使传 `host_config=False, apcli=False`，`create_cli()` 仍会在根 `--help` 挂载 `--identity-id`、`--identity-type`、`--role`、`--all-options`、`--log-level` 等非创作者选项。`cli/root.py` 改为继承 `apcore_kit.cli.cli.GroupedModuleGroup` 定义 `ReachReelGroup`：

1. 在构建命令树前先扫描 `--config` 与 `--ui-language` 完成界面语言协商，保证所有 `--help` 文案与描述按 `i18n.t()` 渲染。
2. 直接将 `registry=runtime.registry`、`executor=runtime.executor`、`host_config=False`、`print_result=False`、`exposure_filter=ExposureFilter(mode="exclude", exclude=["reel.internal.*"])` 以及 `on_result` / `on_error` / `exit_codes` 钩子传给 `GroupedModuleGroup`。 Kit 0.3.1 的子命令未继承 `on_error` 和 `exit_codes`。首次访问分组时，宿主通过 `build_module_command` 为已公开的成员绑定相同的钩子和选项过滤规则。保留拒绝确认和档案不存在时的退出码回归测试。
3. 在 `get_command()` 中仅过滤掉对本地 ReachReel 无意义的 `--sandbox` 与 `--approval-token`，保留 `--format`、`--fields`、`--input`、`--yes`、`--dry-run` 和 `--trace`。
4. 根命令将全局选项存入 `HostContext`（挂载于 `click.Context.obj`），通过 `use_host_context` 绑定到 `ContextVar`。Kit 自行构造 Core 上下文，不经 `extra_input` 注入 Schema 未声明字段。
5. 在 `on_result(result, module_id)` 中：省略 `--format`（且未传 `--fields`）或显式 `--format text` 且插件注册了 `HumanRenderer` 时调用插件渲染器（尊重其返回的自定义退出码，如 QA `summary.exit_code`）；其余情况直接交给 `apcore_kit.cli.format_exec_result()`。
6. 在同一根命令下挂载 `inspect`（`list`/`describe`/`validate`）与 4 个本机宿主工具（`studio`、`config`、`cache`、`voices`）。

**最终效果：** 向 `BUILTIN_PLUGINS` 新增任何特性插件时，**无需改动 `cli/root.py` 或 `capabilities/worker.py` 一行代码**。

### 4.3 内置特性插件注册清单

所有能力输入模型均继承 `ReachReelInput(BaseModel)`，声明 `model_config = ConfigDict(extra="forbid")`。所有路径参数在边界均为 `str`（或 `str | None`），由 `pipeline/context.py` 负责路径解析与越界校验。

| 特性插件（`capabilities/features/`） | CLI 命令（`display.cli`） | 能力 ID | `ModuleAnnotations` | 位置参数（`x-cli-positional`）与核心输入输出 |
|---|---|---|---|---|
| `diagnostics`（`reachreel.diagnostics`） | `status` | `reel.job.status` | `readonly=True, idempotent=True, open_world=False` | `1: workdir`。返回各阶段状态、中间产物、过期状态、待执行阶段与下一步提示。 |
| | `doctor` | `reel.diagnostics.doctor` | `readonly=True, idempotent=True, open_world=True` | 可选 `voice`、`voice_engine`、`qwen3_model`、`voice_reference_audio`。返回环境可用性矩阵。 |
| `stages`（`reachreel.stages`） | `analyze` | `reel.stage.analyze` | `readonly=False, open_world=True` | `1: source`（原片或已有 workdir）；`workspace`、`refresh`、`suggest_cuts` 及视觉/语言覆盖项。 |
| | `script` | `reel.stage.script` | `readonly=False, open_world=True` | `1: workdir`；`llm_model`、`narration_preset`、`narration_style`、`oral_polish`、`video_context`、`narration_amount` 及视觉覆盖项。 |
| | `voiceover` | `reel.stage.voiceover` | `readonly=False, open_world=False` | `1: workdir`；`voice`、`voice_engine`、`voice_speed`、`voice_instructions` 及高级 TTS 参数。 |
| | `subtitle` | `reel.stage.subtitle` | `readonly=False, open_world=False` | `1: workdir`；`subtitle_timing`（`speech\|segments`）、`subtitle_model`、样式与边距参数。 |
| | `translate-subtitles` | `reel.stage.translate_subtitles` | `readonly=False, open_world=True` | `workdir`、`target_language`。保留时间码并写独立 SRT。 |
| | `mix` | `reel.stage.mix` | `readonly=False, open_world=False` | `1: workdir`；`bgm`（`bool \| None`）、`background_music`、`background_music_dir`、闪避与响度参数。 |
| | `render` | `reel.stage.render` | `readonly=False, open_world=False` | `1: workdir`；`subtitle_mode`（`always-on\|selectable`）、`height`、`fps`、`quality` 及字幕布局参数。 |
| | `check-video` | `reel.stage.check_video` | `readonly=False, idempotent=True, open_world=False` | `1: workdir`；`fail_on_warning`。写入 `qa.json` 并关联 manifest；渲染器返回 `summary.exit_code`。 |
| `production`（`reachreel.production`） | `make` | `reel.job.make` | `readonly=False, open_world=True` | `1: source`（单视频 / 已有任务 / 选片结果 JSON / 素材文件夹）；`workspace`、`only`、`review_script`、`prepare_post`、`rebuild`、`redo_scenes_and_script`、`skip_video_check`、`fail_on_warning` 及阶段覆盖项。 |
| | 仅 Studio | `reel.internal.prepare_video` | `readonly=False, discoverable=False` | 校验托管原片，读取视频信息，保存新任务的初始清单。 |
| | `plan` | `reel.job.plan` | `readonly=True, idempotent=True, open_world=False` | `1: source`；复用 `make` 计划计算器，不调模型、不写磁盘。 |
| | `run` | `reel.batch.run` | `readonly=False, open_world=True` | `1: source_dir`；`workspace`、`basic`、`theme`、`preset`、`top`、`auto_join`、`join_clips: list[str]`、`join_details: list[JoinDetailInput]`、`edit_only`、`preview_joins`、`join_audio_fade` 及文案/配音选项。 |
| | `batch-plan` | `reel.batch.plan` | `readonly=True, idempotent=True, open_world=False` | `1: source_dir`；批量与拼接计划只读预览，零写入。 |
| `catalog`（`reachreel.catalog`） | `scan` | `reel.catalog.scan` | `readonly=False, open_world=True` | `1: source_dir`；`workspace`、`basic`、`include_live_photos`、`long_clip_split_seconds`、`vision_model`、`refresh`。 |
| | `pick` | `reel.catalog.pick` | `readonly=False, open_world=True` | `1: catalog_dir`；`theme`、`preset`、`quality`、`exclude_flags: list[str]`、`best_per_group`、`orientation`、`no_people`、`speech: bool \| None`、`top`、`rerank`、`name`、`source_root`、`handoff_mode`（`none\|symlink\|copy`）、`handoff_dir`、`export_for_editing`、`video_format`（`mp4\|mov`）。 |
| `delivery`（`reachreel.delivery`） | `prepare-post` | `reel.delivery.prepare_post` | `readonly=False, open_world=True` | `1: workdir`；`ollama_url`、`llm_model`、`video_context`。 |
| | `export` | `reel.delivery.export` | `readonly=False, open_world=False` | `1: workdir`；`video_format`（`mp4\|mov`）、`split_narration`、`fps`、`output_dir`、`overwrite`。 |
| | `evidence` | `reel.job.evidence` | `readonly=False, open_world=False` | `1: workdir`；`mode`（`scene\|cut\|rendered_cuts`）、`scene`、`cut_suggestions_path`、`cut_id`。会写出证据图片与索引，不能标记 `readonly=True`。 |
| | `licenses` | `reel.job.licenses` | `readonly=False, open_world=False` | `1: workdir`；`output_path: str \| None`。写入 `licenses.md`。 |
| `editing`（`reachreel.editing`） | `edit` | `reel.job.edit` | `readonly=False, open_world=False` | `1: workdir`；`segment_id`、`text`、`voice`、`voice_instructions`、`voice_speed`、`segment_start`、`voice_volume_db`、`enabled: bool \| None`、`use_generated_voiceover`、`remove_ranges`、`keep_ranges`、`reset_cuts`、`trim_black_edges`、`cut_suggestions_path`、`accept_cuts: list[str]`、`update_video`、`preview_only: bool = False`。 |
| | `suggest-cuts` | `reel.job.suggest_cuts` | `readonly=True, open_world=False` | `1: workdir`。只读裁剪建议报告（`cut_suggestions`、`cut_preview_version`、`seconds_saved`、`narration_timing`）。 |
| | `import` | `reel.job.import_artifacts` | `readonly=False, open_world=False` | `1: workdir`；`script_path`、`subtitles_path`、`narration_audio_path`、`segment_audio: list[str]`、`background_music_path`、`cut_list_path`、`timeline_path`、`update_video`、`preview_only: bool = False`。 |
| | `undo` | `reel.job.undo` | `readonly=False, open_world=False` | `1: workdir`；`update_video`、`subtitle_timing`、`skip_video_check`、`fail_on_warning`、`preview_only: bool = False`。CLI `reachreel undo <workdir>` 与 Studio `POST /api/jobs/{id}/undo` 共享。 |
| | *（经 `ExposureFilter` 隐藏）* | `reel.internal.audition_segment` | `readonly=False, open_world=False, discoverable=False` | `workdir`、`segment_id`、`force`。供 Studio `POST /api/jobs/{id}/segments/{seg_id}/audition` 调用。 |
| | 仅 Studio | `reel.internal.update_settings` | `readonly=False, discoverable=False` | `workdir`、`changes`。保存校验后的字幕和混音设置。 |
| | 仅 Studio | `reel.internal.suggest_edit` | `readonly=True, discoverable=False` | 根据项目、消息和最近对话提供本机模型建议。 |
| | 仅 Studio | `reel.internal.revise_narration` | `readonly=False, discoverable=False` | 校验 `before` 并一次保存已确认的 `after` 旁白。 |
| `voice_profiles` | `voice-profile delete` | `reel.voice_profile.delete` | `destructive=True, requires_approval=True` | `1: name`。确认后删除一个本地音色档案。 |
| **本机宿主工具** | `studio`、`config`、`cache`、`voices`、`inspect` | *（宿主 Click 命令）* | — | 启动本地服务、调用 `$EDITOR` 编辑配置、清理本地缓存、`afplay` 音色试听以及 `apcore` 发现（`list`/`describe`/`validate`）。 |

### 4.4 新开发者扩展指南与自动化插件契约门槛

新增一项功能（例如 `cover` 封面生成）只需固定 4 步，**不触碰 `cli/root.py`、`cli/main.py` 或 `capabilities/worker.py`**：

1. 在 `src/reachreel/pipeline/<feature>_service.py` 编写不依赖 `apcore` 的纯业务逻辑（或向 `engines/` 注册新策略 provider）。
2. 新建 `src/reachreel/capabilities/features/<feature>/`，包含 `__init__.py`（导出 `plugin: FeaturePlugin`）、`schemas.py`、`modules.py` 与可选 `renderers.py`。
3. 在 `src/reachreel/capabilities/plugins.py` 的 `BUILTIN_PLUGINS` 中新增 1 行注册。
4. 补充对应服务与能力单测；共享 CI 契约测试（`tests/unit/test_plugin_conformance.py`）会自动校验全部已注册插件是否满足以下 5 条规范：
   - **命名与唯一性：** `plugin.id` 唯一；能力 ID 符合 `reel.<domain>.<action>`（或 `reel.internal.<action>`）；CLI `display.cli` 的 `(group, alias)` 组合无冲突。
   - **Schema 洁净度：** 输入模型强制 `ConfigDict(extra="forbid")`，禁止使用 Kit 的 15 个保留属性名（`format`、`yes`、`dry_run`、`input`、`fields`、`trace`、`stream`、`sandbox`、`strategy`、`all_options`、`large_input`、`max_input_bytes`、`max-input-bytes`、`approval_timeout`、`approval_token`），禁止输出目标字段以 `*_file` 命名。
   - **元数据完整性：** 非空 `description`、显式 `ModuleAnnotations`、`tags` 包含 `plugin:<name>`，以及至少 1 条 `ModuleExample`。
   - **冷启动纯洁性：** 执行 `create_runtime()` 后，`sys.modules` 不得包含重型 ML/媒体库（`mlx_audio`、`mlx_whisper`、`cv2`、`misaki`）。
   - **分层无环：** `apdev check-imports` 通过，插件间零互相依赖、下层零反向导入。

### 4.5 统一领域错误码体系（`capabilities/errors.py`）

通过 `ErrorCodeRegistry` 注册 ReachReel 领域错误码，每条错误同时携带机器错误码、本地化文案、`suggestion`、`ai_guidance`、`retryable` 与 `user_fixable`，由 `apcore_kit.cli.module_errors` 与 `server/app.py` 统一消费：

| 错误码 | 触发场景 | 可重试 | CLI 退出码 | Studio HTTP 状态码 |
|---|---|---|---|---|
| `REEL_INVALID_ARGUMENT` | 时间戳/区间格式错误、无效 `--only` 或互斥参数冲突 | `False` | `2` | `400` |
| `REEL_CONFIG_MISSING` | 显式传入的 `--config` 文件不存在 | `False` | `2` | `400` |
| `REEL_WORKDIR_NOT_FOUND` | workdir 不存在或缺少 `manifest.json`/`scenes.json` 视频来源记录 | `False` | `2` | `404` |
| `REEL_SOURCE_NOT_FOUND` | 原片视频或素材目录不存在 | `False` | `2` | `404` |
| `REEL_INPUT_NOT_FOUND` | 引用的输入文件（如人声参考音频）不存在 | `False` | `2` | `404` |
| `REEL_VOICE_PROFILE_NOT_FOUND` | 指定的本地音色档案不存在 | `False` | `2` | `404` |
| `REEL_PATH_ESCAPE` | 符号链接越界或路径穿越超出授权根目录 / workdir | `False` | `2` | `400` |
| `REEL_OUTPUT_UNWRITABLE` | 输出目录或其父目录不可写 | `False` | `2` | `400` |
| `REEL_WORKDIR_BUSY` | 其他写入方持有 workdir 的 `fcntl.flock` 写锁 | `True` | `1` | `409` |
| `REEL_STALE_CUT_REVISION` | 接受的裁剪预览修订号与当前 workdir 不一致 | `False` | `1` | `409` |
| `REEL_VOICE_PROFILE_EXISTS` | 音色档案已存在且未指定 `--overwrite` | `False` | `1` | `409` |
| `REEL_MISSING_STAGE_INPUT` | 缺少上游阶段中间产物；`suggestion` 给出下一条可执行命令 | `False` | `1` | `400` |
| `REEL_PREREQUISITE_MISSING` | Ollama 不可达、缺少模型或 FFmpeg / 引擎不可用 | `True` | `1` | `503` |
| `REEL_STAGE_FAILED` | FFmpeg / VLM / TTS / 渲染执行失败（保留脱敏 stderr 尾部） | `False` | `1` | `500` |

## 5. Studio HTTP 与隔离 worker 架构

### 5.1 路由迁移（`server/app.py`）

每个 `StudioState` 持有一个 `ReachReelRuntime(include_internal=True)`（在 `serve_studio()` 的 `finally:` 中关闭）。保留 `ThreadingHTTPServer`、Token 认证、静态页面、`_is_allowed_preview_path`、Range 视频流及 SSE 事件回放，消除重复的 `Pipeline` 组装代码：

- `GET /api/doctor` → `runtime.call("reel.diagnostics.doctor", ...)`
- `GET /api/jobs` 与 `GET /api/jobs/{id}` → `runtime.call("reel.job.status", {"workdir": ...})`
- `PATCH /api/jobs/{id}/segments/{seg_id}` → `runtime.call("reel.job.edit", ...)`
- `POST /api/catalogs/{id}/scan` 和 `/produce` 分别排队执行 `reel.internal.catalog_scan` 与每个输出的 `reel.internal.catalog_prepare`。由服务端生成工作目录和受限参数，随后沿用项目阶段。两项队列操作均不接受外部阶段名。
- `POST /api/catalogs/chat` 和 `/api/catalogs/{id}/plan` 分别调用只读的 `reel.internal.catalog_chat`、`reel.internal.catalog_plan`。模型只建议参数，用户确认后才提交制作。
- `POST /api/jobs` → `reel.internal.prepare_video` → 串行阶段子进程。工作目录和文件名由服务端提供。导入限制见 [Studio](DESKTOP_ARCHITECTURE.md)。
- `GET /api/voice-profiles` → `reel.voice_profile.list`
- `POST /api/voice-profiles` → `reel.voice_profile.create`
- `POST /api/system/chat` 调用只读的 `reel.internal.system_chat`。`preview` 和 `plan` 使用 `reel.job.plan`，`validate` 仅调用公开能力的 `executor.validate`。确认下载后由隔离工作进程调用 `reel.internal.model_download`。配置和缓存沿用本机工具的核心服务。
- `POST /api/jobs/{id}/tools` 按服务端动作表将单个阶段、授权清单、发布准备或隐藏能力 `reel.internal.studio_cuts` 交给串行工作进程。剪辑操作只接受已保存建议的版本和编号。
- `POST /api/voice-profiles/design` 排队执行 `reel.voice_profile.create`。查询详情调用 `reel.voice_profile.show`，删除时先验证名称和目标版本，再为单次 `reel.voice_profile.delete` 签发确认。
- `POST /api/jobs/{id}/chat` → `reel.internal.suggest_edit`
- `POST /api/jobs/{id}/revise-narration` → `reel.internal.revise_narration`
- `PUT /api/jobs/{id}/settings` → `runtime.call("reel.internal.update_settings", ...)`
- `POST /api/jobs/{id}/undo` → `runtime.call("reel.job.undo", ...)`
- `POST /api/jobs/{id}/import` → `runtime.call("reel.job.import_artifacts", ...)`
- `POST /api/jobs/{id}/export` → `runtime.call("reel.delivery.export", ...)`
- `POST /api/jobs/{id}/segments/{seg_id}/audition` → `runtime.call("reel.internal.audition_segment", ...)`
- `POST /api/jobs/{id}/stages` → `runner.enqueue(...)` → 隔离能力 worker
- `POST /api/jobs/{id}/cancel` → `runner.cancel(job_id)`

`StudioState.resolve_job(job_id)` 解析允许访问的目录。Studio 在分派前再次校验，只允许自动覆盖 `<workdir>/edit`。路由拒绝任意路径和浏览器指定的 `capability_id`。

### 5.2 隔离能力 worker（`capabilities/worker.py` + `server/runner.py`）

`JobRunner` 保留单 worker 串行队列与操作系统子进程隔离（满足 MLX / Ollama / FFmpeg 内存与崩溃隔离的物理需求）：

1. `JobRunner` 将各阶段（`vlm`→`reel.stage.analyze`、`script`→`reel.stage.script`、`tts`→`reel.stage.voiceover`、`subtitles`→`reel.stage.subtitle`、`mix`→`reel.stage.mix`、`render`→`reel.stage.render`、`qa`→`reel.stage.check_video`）映射为 `[sys.executable, "-m", "reachreel.capabilities.worker"]`。
2. `JobRunner` 向子进程 `stdin` 写入单条 JSON 请求并关闭 `stdin`：
   ```json
   {
     "capability_id": "reel.stage.voiceover",
     "inputs": {"workdir": "/abs/path/to/job"},
     "event_protocol": 1,
     "host_context": {"config_path": "/abs/path/config.toml", "ui_language": "en", "run_id": "2b1adbbc421248178289cf4e85341bcd"}
   }
   ```
3. `worker.py` 配置日志，创建 `create_runtime(include_internal=True)`，绑定 `HostContext`，执行 `runtime.call(capability_id, inputs)`，并在 `finally` 中调用 `runtime.close()`。Runner 将合并的 stdout/stderr 作为日志，通过专用管道接收可选的进度和结果元数据（见第 7.5.3 节）。判定结果时保留 QA 的非零进程退出码。
4. 取消时，`JobRunner._terminate_proc()` 向进程组发送 `os.killpg(proc.pid, signal.SIGTERM)`，等待有界宽限期（如 5 秒）后升级为 `os.killpg(proc.pid, signal.SIGKILL)`，杜绝孤儿 FFmpeg 或模型进程继续写入 workdir。
5. Runner 将 `job_queued`、`job_start`、`stage_start`、`log`、`progress`、`stage_end` 和 `job_end` 写入 `events.jsonl`。实时 `heartbeat` 不占序号。状态转换仍为 `queued -> running -> done | failed | canceled` 和 `queued -> canceled`。

## 6. 实施路线图（4 个精简阶段）

不保留双 CLI、不写 `argparse` 兼容层，重构期间不改提示词、模型或 QA 阈值。按 4 个独立可审查 PR 推进：

| 阶段 | 范围与具体交付物 | 新增 / 改动文件 | 验收门槛 |
|---|---|---|---|
| **Phase 1：核心运行时、插件宿主与应用服务拆分** | 1. 在 `pyproject.toml` 加入 `apcore-kit[cli]>=0.3.1,<0.4`（`uv.lock` 锁定 `apcore==0.35.0`、`apcore-kit==0.3.1`），同步补充 `.github/workflows/ci.yml` 轻量依赖安装步。<br>2. 从 `orchestrator.py` 与 `cli/main.py` 拆出不依赖 `argparse` 的应用服务：`pipeline/context.py`、`pipeline/diagnostics.py`、`pipeline/edit_service.py`、`pipeline/production_service.py`、`pipeline/delivery_service.py`。<br>3. 新增 `capabilities/{__init__,plugin,plugins,runtime,errors,schemas}.py` 及教科书参考插件 `capabilities/features/diagnostics/{__init__,schemas,modules,renderers}.py`，配置 `ExecutorSettings(default_timeout_ms=0, global_timeout_ms=0)`。<br>4. 新增 `tests/unit/test_plugin_conformance.py` 与 `tests/unit/test_capabilities_runtime.py`（覆盖超 35 秒零超时模拟阶段、冷启动纯洁性与 `runtime.close()`）。 | `pyproject.toml` · `uv.lock` · `.github/workflows/ci.yml`<br>`src/reachreel/pipeline/{context,diagnostics,edit_service,production_service,delivery_service,orchestrator}.py`<br>`src/reachreel/capabilities/{__init__,plugin,plugins,runtime,errors,schemas}.py`<br>`src/reachreel/capabilities/features/diagnostics/`<br>`tests/unit/test_{capabilities_runtime,plugin_conformance}.py` | `ruff`、`unittest`、`apdev check-chars`、`apdev check-imports` 全绿；插件契约测试通过；中英文直调 `reel.job.status` / `reel.diagnostics.doctor` 通过；零超时测试通过。 |
| **Phase 2：全量特性插件与原生 Click CLI 切换** | 1. 在 `capabilities/features/{stages,production,catalog,delivery,editing}/` 实现剩余 5 个特性插件并在 `BUILTIN_PLUGINS` 注册。<br>2. 实现 `cli/{root,local_commands}.py`，基于 `GroupedModuleGroup` + `ExposureFilter` + `CliApprovalHandler` + `inspect`（`list`/`describe`/`validate`）与本机工具（`studio`、`config`、`cache`、`voices`）。<br>3. 替换 `cli/main.py`，彻底移除 `argparse` 与 `cli/contract.py`。<br>4. 更新 CLI 单测与无模型集成测试（`say` + `segments` + FFmpeg），覆盖 `--format json`、`--fields`、`--input`、`plan`、`suggest-cuts`、`undo`、`check-video --fail-on-warning` 及路径/符号链接/锁负面用例。 | `src/reachreel/capabilities/features/{stages,production,catalog,delivery,editing}/`<br>`src/reachreel/cli/{main,root,local_commands}.py`<br>*（删除 `src/reachreel/cli/contract.py`）*<br>`tests/unit/` · `tests/integration/` | 全量单测、插件契约与 FFmpeg 集成测试通过；`reachreel` 与 `python -m reachreel` 双入口正常；`src/reachreel/` 内零 `argparse` 导入；实测 `--help`/`status` 冷启动开销（目标增幅 < 100 ms）。 |
| **Phase 3：Studio HTTP 与隔离 worker 切换** | 1. 实现 `capabilities/worker.py`（stdin JSON 请求、无缓冲进度日志、退出时 `runtime.close()`）。<br>2. 改造 `server/runner.py` 拉起 `python -m reachreel.capabilities.worker`，并实现有界 `SIGTERM` → `SIGKILL` 进程组取消。<br>3. 将 `server/app.py` 全部业务路由切换到 `ReachReelRuntime(include_internal=True)` 与统一 `REEL_*` → HTTP 状态码映射。<br>4. 扩展 `tests/unit/test_studio_server.py`，用真实子进程验证排队取消、运行中取消、重复入队、`flock` 争用与重启续跑。 | `src/reachreel/capabilities/worker.py`<br>`src/reachreel/server/{app,runner}.py`<br>`tests/unit/test_studio_server.py` | Studio HTTP/SSE 契约通过；CLI 与 Studio 执行等价阶段产出一致磁盘状态；取消后无孤儿写入进程。 |
| **Phase 4：收尾、文档同步、打包与实机冒烟** | 1. 更新 `AGENTS.md` 依赖方向规则与插件开发规范。<br>2. 同步更新双语 `USER_GUIDE.md`、`DEVELOPMENT.md`、`ROADMAP.md`、`README*.md` 与 `CHANGELOG*.md`，反映干净的新 CLI 约定（`--format json`、`--video-format`、`--output-path`、`plan`、`suggest-cuts`、`undo`、`inspect`）。<br>3. 运行 `uv build`，在仓库外干净的 Python 3.11 / 3.12 环境中安装 wheel 验证。<br>4. 在 Apple Silicon 上完成真实素材断网冒烟（竖屏中文 + 横屏英文：分析 → 审校 → 改一句 → 续跑 → QA），并验证 `apcore_kit.mcp` Schema 导出兼容性（仅冒烟，不默认启用）。 | `AGENTS.md`<br>`README*.md` · `CHANGELOG*.md`<br>`docs/{en,zh-CN}/{USER_GUIDE,DEVELOPMENT,ROADMAP,CAPABILITY_RUNTIME}.md` | 所有仓库门槛（`ruff`、`unittest`、`check_config_docs`、`check_changelog`、`apdev check-chars`、`apdev check-imports`、`uv build`）全绿；干净 wheel 安装与离线冒烟通过。 |

### 6.1 标准验证命令

每个 PR 运行仓库质量门槛：

```bash
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
python3 scripts/check_config_docs.py
python3 scripts/check_changelog.py
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports
```

在 Phase 1 启动时验证 `apcore==0.35.0` + `apcore-kit[cli]==0.3.1` 组合（开发期可用本地 wheel，发布前须经 PyPI 验证）：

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

## 7. 第二阶段统一执行治理

**当前代码已实现第 0 至 4 批及评审后的第 5a 至 5f 批、第 6a 至 6f 批、第 7a 至 7f 批和第 8a 至 8f 批修复。** 性能限制见第 7.6 节。验证环境为 Python 3.11 和 3.12、`apcore==0.35.0` 和 `apcore-kit[cli]==0.3.1`。7 个插件注册 28 个公开能力，Studio 专用能力见第 4.3 节。

验收时，CLI 与 Studio 对同一份 QA 报告应给出相同结论。设置保存后重新加载应保持原值，并发写入不能丢失检查点。取消运行应终止相关进程。重连后，创作者能区分同一任务的多次运行，并从最近一次有效产物继续。

**范围。** 统一结果、写入保护与取消修复兼容结构化进度和纯日志两种 worker。现有阶段顺序、公开能力 ID 和基于磁盘的恢复机制保持不变。

### 7.1 职责和信任边界

**本期不做产品级 ACL。** 本机 CLI、Studio 和 worker 都代表同一个操作系统用户。`APCore.local` 已支持单一主体，保留默认行为即可。无需维护自定义 `Authorizer`、角色矩阵、身份库、ACL 文件或审计数据库。将来若允许多位用户共享任务、远程委托调用或引入不受信任的扩展，且各方对文件或操作的权限不同，应在开放入口前重新评估。

- Studio 默认监听回环地址。保留 Token 和 Origin 校验、固定路由、上传限制、预览白名单及 `resolve_job`。`discover_jobs` 先解析候选目录的真实路径，确认位于 `work_root` 内，再读取任务标记文件。允许用户显式固定的目录按规范路径精确匹配。Studio 和工作目录状态检查均拒绝指向任务目录外的元数据符号链接。写入前重新校验目标。浏览器不能指定能力 ID、任意路径、宿主配置或审批标记。`ExposureFilter` 和 `discoverable=False` 仅控制可发现性。
- `apcore_kit.core` 负责注册、Schema 校验、执行、确认和结果观察。保留显式插件清单、执行器两项零超时、外部命令有界超时和宿主退出时的 `runtime.close()`。继续使用 `apcore_kit.cli` 投影命令，设置 `host_config=False`、`print_result=False`。
- 每次能力调用只进入一次执行器。`make` 和批量编排直接调用应用服务。在 `Pipeline._run_stages` 和独立的 QA 路径记录阶段边界与缓存命中，避免递归分派和重复加锁。引擎及逐帧、逐段、逐条字幕的循环保持无框架依赖。
- `AdmissionGuard.acquire(view)` 能看到模块、调用方、尝试标识、分区、代次和剩余时间，拿不到输入或工作目录。只有测到进程内资源争用时再考虑引入。前置文件继续由 `Pipeline` 和应用服务检查，`StageInputs.first_stale` 检查上游是否过期，跨进程互斥交给操作系统文件锁。`Normalizer` 可在校验前做纯输入规范化。媒体 I/O、重试及 FFmpeg 写入恢复均留在应用层，不交给它或 `UnitOfWorkFactory`。

### 7.2 三条入口共用调用上下文

| 入口与调用链 | 接入点 | 谁判定结束 |
|---|---|---|
| `cli/root.py` → `GroupedModuleGroup` → `runtime.executor` | 在 `ReachReelGroup.invoke` 外层绑定宿主上下文。Kit 自行创建 Core 上下文，仅包装 `runtime.call` 会漏掉这些命令。 | `on_result`、`on_error` 和 Click 外层异常处理 |
| `server/app.py` → `StudioState.call_capability` → `runtime.call` | 按请求绑定可信配置。任务详情等一次请求内的多次调用共用请求标识。 | 运行时记录每次能力调用的结果，HTTP 层映射为原有响应。 |
| `server/runner.py` → `capabilities/worker.py` → `runtime.call` | 在 `_QueuedRun` 保存运行标识，经 `host_context` 传给各阶段新建的子进程。 | worker 报告能力结果，Runner 管理阶段与任务状态。 |

1. 通过 `capabilities/outcomes.py` 为每次 CLI 调用、HTTP 操作或独立 Python 调用生成一次 `run_id=uuid4().hex`。同一队列项的所有 worker 共用一个运行标识。由 HTTP 请求入队时沿用该请求的运行标识。重跑生成新标识，保留 `job_id`。Core 的 `trace_id` 和 `attempt_id` 有值才记录。关联标识不从浏览器输入读取，也不写入缓存键、manifest 或设置快照。
2. 保留 `pipeline/context.py` 中不可变的 `HostContext` 和 `use_host_context`，继续承载配置、缓存和语言。每次调用用 `ContextVar` 绑定独立的结果容器，在 `finally` 中用 token 恢复。手工创建的线程显式传递回调。Studio、worker 和 Python 直接调用在未提供上下文时创建 `Context.create(data={"run_id": run_id, "origin": origin})`，保留调用方已有的上下文。CLI 通过宿主上下文关联。禁止注入 Schema 未声明的字段、依赖 Kit 私有钩子或跨进程序列化 Core 对象。
3. 每次 `runtime.call` 单独创建结果容器，嵌套调用也遵循这一规则。例如 `reel.job.edit` 后通过 `job_detail()` 调用 `reel.job.status`，两次调用共用运行标识，各自判定结果。出现异常也要结束本次记录并恢复上层上下文。刷新失败不能重放已完成的写操作。
4. 保持同步 `runtime.call` 返回字典或抛异常的契约。异步 `invoke` 可返回 `InvocationOutcome`，禁止为取得它再次执行。帮助、Click 解析、本机工具、`inspect validate` 和 `--dry-run` 不计入执行次数。`plan` 和 `suggest-cuts` 继续提供业务预览。

### 7.3 统一业务结果，按需附加 Core 诊断

CLI 和 worker 共用 `capabilities/outcomes.py` 中的纯函数 `result_exit_code(result)`，在渲染或 `--fields` 裁剪前读取完整结果。依次采用非零整数 `exit_code`、非零整数 `summary.exit_code`、`ok is False` 时的 1，其余为 0。所有整数判断都要排除布尔值，包括人类可读渲染器的返回值。例如 `{"exit_code":true,"summary":{"exit_code":3}}` 应返回 3。迁移期间保留渲染器的有效非零退出码覆盖逻辑，验证其与 JSON 输出和 worker 结果一致。

| 固定版本 SDK 的验证场景 | Core 观察结果 | 产品行为 |
|---|---|---|
| 对空临时工作目录执行 `check-video` | `module_outcome="ok"` | 报告中 `ok=false`、`summary.exit_code=1`。返回报告，进程退出 1，队列阶段失败。 |
| 模块执行中抛出领域错误 | 可收到错误快照 | 按第 4.5 节映射一次 `ModuleError`，保留建议及重试信息。 |
| 找不到模块、缺少必填字段或确认被拒绝 | 本次验证均未收到快照 | 宿主记录拒绝原因，沿用 Kit 错误格式，仅输出一次。 |
| worker 返回前被终止 | 可能缺少快照 | Runner 根据取消标记和子进程退出情况判定。 |

**数据用途与默认行为**

| 数据 | 消费者与生命周期 |
|---|---|
| 业务结论、进程退出码和领域错误 | 始终只判定一次。CLI 和 worker 使用退出码。Studio 保持 HTTP 响应结构，按第 4.5 节映射领域错误。 |
| 运行与阶段状态 | Runner 维护现有 `events.jsonl` 事件流及 SSE 回放，事件增加 `run_id`。观察器不得重复写入终态。 |
| Core 详情 | 按运行时显式启用。宿主每次分派向 `reachreel.execution` 日志器输出一条结构化 `DEBUG` 记录。CLI 的 `--verbose` 将记录写入 stderr。Studio 和 worker 普通运行默认关闭诊断。 |

默认使用 `outcome_observers=()`。CLI 的 `--verbose` 记录宿主字段。Python 调用方可从 `reachreel.capabilities.outcomes` 导入 `ExecutionObserver`，通过 `create_runtime(outcome_observers=(ExecutionObserver(),))` 注入并开启 `DEBUG` 日志查看 Core 详情。观察器只将选定的快照字段复制到当前调用。

宿主记录 `run_id`、`origin`、`module_id`、业务结论、退出码或错误码和总耗时。若第 11 步提供快照，只补充 `trace_id`、`attempt_id`、`execution_state`、`module_outcome`、`duration_ms` 和 `error_code`。宿主总耗时与 Core 执行耗时分别计量。即使标记为已脱敏，也丢弃输入、输出、自由文本、路径、提示词和凭据。观察器不做磁盘或网络 I/O。关闭观察器或观察器异常都不能改变业务行为。不新增日志文件或审计库。

Kit 在打印错误前调用 `on_error(ModuleErrorContext)`。钩子记录错误后正常返回。即使 `on_result` 抛出 `SystemExit` 也只结束一次记录。输出失败与已成功的写操作分开记录。禁止仅凭 `retryable` 自动重放写操作。

Kit 可能在错误回调前因中断退出。CLI 执行器适配层在实际分派时记录模块，预检直接透传。执行被中断时只记录一次退出码 130，并继续向外传递中断。worker 遇到确认被拒或超时时退出码为 46。模块标识非法或模块不存在时，worker 返回 2，诊断记录用 `unknown` 代替传入的标识。

CLI 与 worker 对 `SCHEMA_VALIDATION_ERROR` 返回 45，对 `EXECUTION_CANCELLED` 返回 130。在 Kit 打印 `--trace` 前记录 `call_with_trace` 的完整业务结果。业务返回后，若 Ctrl-C 中断跟踪输出、渲染或格式化，保留业务结论和 `business_exit_code`，在同一条记录中写入 `output_failed=true` 和 `exit_code=130`，继续传递中断。

**已实现。** `REEL_ERROR_SPECS` 统一生成应用错误注册表及 CLI、HTTP 映射。`REEL_VOICE_PROFILE_NOT_FOUND` 和 `REEL_INPUT_NOT_FOUND` 已对应退出码 2、HTTP 404，`REEL_VOICE_PROFILE_EXISTS` 已对应退出码 1、HTTP 409。保留 `test_all_emitted_error_codes_are_registered` 对 `REEL_*` 字面量的检查和 `test_voice_profiles.py` 中的映射断言。保留 `APPROVAL_DENIED` 等 SDK 错误码。`APCoreOptions` 没有接收应用错误注册表的参数。

### 7.4 操作确认与写入一致性

**删除操作。** `reel.voice_profile.delete` 声明 `destructive=True` 和 `requires_approval=True`。非交互拒绝时返回 46，`--yes` 允许执行一次，`--dry-run` 提示需要确认且零写入。直接调用需显式提供确认处理器。Studio 和 worker 不提供交互式确认。音色目录或档案本身为符号链接时拒绝删除。CLI 确认提示显示解析后的目录。本次调用记录路径、设备号、索引节点号和状态变更时间，删除前再次核对。配置指向别处或目录发生变化时停止删除。创建、覆盖和删除共用音色目录上的非阻塞锁。先将目标原子移入同一文件系统的私有目录，再次核对设备号和索引节点号后才递归删除。若不匹配或删除出错，则将剩余文件恢复原位，原位置已被占用时报告保留位置。

**CLI 确认契约。** 即使设置 `host_config=False`，Kit 0.3.1 仍接受 `APCORE_CLI_AUTO_APPROVE=1`，TTY 提示也可能进入 stdout。`cli/approval.py` 提供 `ApprovalHandler` 适配器，保留 Core 审批流程，返回类型明确的 `ApprovalResult`。删除操作依次按以下规则处理。

1. 无命令上下文、命令不匹配、嵌套调用或目标无法确定时拒绝。核对顶层命令与请求模块，使用请求中已校验的音色档案名。禁止沿用其他命令的确认。
2. 只有 Click 对 `yes` 返回 `ParameterSource.COMMANDLINE` 时，才接受显式 `-y/--yes`。删除操作忽略环境变量自动放行。没有显式同意时，拒绝非交互输入、输出重定向和包含 `--fields`、`--stream` 和 `--strict-stream` 在内的机器可读输出。不得从 JSON 输入流读取确认。
3. 交互式文本命令通过 `t()` 展示目标和删除后果，使用 `click.confirm(..., default=False, err=True)`。避免进程级 `redirect_stdout`。超时依次取 `--approval-timeout`、`APCORE_CLI_APPROVAL_TIMEOUT`、默认 60 秒，限制在 1–3600 秒。通过 `finally` 恢复计时器和信号处理器。超时返回 `timeout`，拒绝、输入结束或中断返回 `rejected`。无法保证提示超时时拒绝执行。
4. 条件性创建和导出沿用显式覆盖检查。内置策略规则按模块元数据匹配。Studio 自动覆盖仅限其管理的导出目标。普通创建、预览和重新渲染不新增确认。

**一次写操作只由一处持锁。** 将 `pipeline/orchestrator.py` 的非阻塞目录 `flock` 提取为应用层共享上下文管理器，原 `_serialize_workdir_write` 装饰器改为调用它。同一进程重新打开目录加锁也可能与自身持有的锁冲突。公开写服务只加一次锁，在锁内重读数据，调用假定已持锁的内部函数，在 `finally` 中释放锁。编辑、设置和 QA 均遵循此规则。持锁的内部函数禁止回调加锁入口。只读预览保持零写入。

1. 将 `PUT /api/jobs/{id}/settings` 迁入 editing 插件的 `reel.internal.update_settings`。保持扁平 HTTP 请求体和 `{ok, updated, job}` 响应。服务端解析工作目录。隐藏模块接收 `{workdir, changes}`，声明 `readonly=False` 和 `discoverable=False`。字段白名单、范围及所属阶段归应用服务维护。HTTP 适配层沿用未知字段过滤，过滤后为空则拒绝。直接调用能力时拒绝未声明字段。写入前校验整个补丁，要求原生布尔值、有限数值以及指定字段的整数类型。拒绝 `"false"`、数字字符串、`null` 和数值字段中的布尔值。
2. 在 `pipeline/edit_service.py` 中先加锁，再重读 manifest，更新 `settings_snapshot`，仅为旧版任务同步 `render_settings` 中的重叠字段，只为受影响阶段更新 `artifact_inputs[stage].studio_settings_rev`，通过 `atomic_write_json` 一次发布。释放锁后刷新任务详情。非法输入返回 400。锁冲突返回 `REEL_WORKDIR_BUSY` / 409，零写入。
3. 将独立 `CheckVideoModule` 的设置解析、报告生成和 `attach_to_manifest` 移入带锁服务。已持锁的 `Pipeline.run` 直接复用内部操作。先发布报告，再写 manifest 引用。原子替换只保证单文件一致，中断后需检查磁盘状态并重跑未完成工作。
4. 设置和 QA 在锁内通过 `read_manifest_for_update` 读取 manifest。拒绝损坏的文件，清理旧配置中端点携带的凭据。Studio 写入成功后若刷新任务失败，返回 `job_refresh_failed` 和 `retryable=false`，提示用户重新加载。

从任务上下文创建的流水线保留解析设置时所用的 manifest。取得目录锁后，在阶段写入前与磁盘内容核对。不一致时返回 `REEL_WORKDIR_BUSY`，提示重新加载。每次操作成功后在锁内刷新快照。只有 `scenes.json` 的任务保存设置时保留校验过的视频引用。拒绝未知的 `quality` 值。两个 QA 入口都在替换 `qa.json` 之前校验 manifest 结构。

同源批量续跑时，为每个任务复制批次设置并继承该任务已保存的可编辑字段。显式覆盖值仍然优先。Studio 显示生效值，用 `configured_settings` 标记受配置控制的字段。表单提交时跳过这些字段，若请求与配置冲突则整次拒绝。

已有 manifest 缺少视频引用时，保存设置、导入和写入 QA 都从校验过的 `scenes.json` 恢复引用。将报告摘要与 manifest 中扁平或嵌套的摘要比对。任一摘要缺失、格式错误或内容不一致时，即使 `qa.json` 存在，也把 QA 列为待执行阶段。

任务续跑、编辑后续跑、批处理和 Studio 执行待办阶段共用 `continuation_stages`。判断是否复用产物前，先计算显式修改的可编辑设置影响哪些阶段。除非跳过检查，QA 失败或严格模式下存在警告时均需重检。单独渲染保留上次混音的设置。`make --only` 显式指定的后续阶段选项与待执行标记一起保存。导入字幕或整段旁白分别只清除 `subtitles` 或 `tts` 自身的待办。优先按可编辑字段所属阶段判断，再应用前缀规则。更改 `subtitle_preset` 仅影响渲染及其下游。用 `mix_loudness` 记录最近一次混音使用的目标响度，单独渲染不能把尚未执行的目标当作已有音频的设置。

首次 QA 和原片预览就使用恢复后的视频引用。检查项列表必须非空，计数、结论和退出码须与摘要一致。Studio 隐藏已过期的报告。展示结论前，先将已知的上游失效传递到下游。将 `qa.json` 中的阈值与当前生效值比较。未记录阈值的旧报告仅适用于默认值。只改阈值时仅重检一次。规划和返回 `next_stage` 时采用相同的生效阈值。阶段接口的 `no_qa` 和 `qa_strict` 只接受 JSON 布尔值。

Studio 只提交改动过的可编辑字段。可选的 `_expected` 映射记录各字段的原值，以 `expected` 传入模块，在写锁内核对后再统一保存。原有扁平请求体仍然可用。自动同步时刷新未修改的字段，保存后保留其他草稿并丢弃较早发起的读取结果。草稿绑定已加载的任务和片段。成功读取详情后才切换任务。按请求发起顺序核对响应，保留后来发起的终态刷新，较早的写请求迟到时重新读取磁盘。

**Studio 设置往返测试。** 覆盖实际表单请求体、PUT 响应、重新读取的任务详情和落盘的 manifest。前端 `server/static/app.js` 与服务改动一同交付。

| 字段 | 原有行为 | 当前行为 |
|---|---|---|
| `loudness` | 表单读写 `target_lufs`。服务端会忽略该键，同时接受其他混音字段。 | 前端统一读写 `loudness`。迁移期仅在 HTTP 边界兼容旧字段名，两种值冲突时拒绝。只保存一个规范键。验证 −18 LUFS 重新加载后仍有效，且影响混音阶段。 |
| `subtitle_margin_v` | 表单通过真假值判断把 0 替换为 36。 | 保存和重载都保留 0。单独校验空值。只有渲染阶段的修订标识变化。 |
| `burn_subtitles` 和混音电平 | 表单使用复选框状态和数值解析，非法数字可能被序列化为 JSON `null`。 | 保留 `false` 和 0。提交前和服务端均拒绝非法或非有限数值。单个字段非法时整个 manifest 保持不变。 |

### 7.5 Runner 取消、进度与恢复

#### 7.5.1 独立于事件协议的取消修复（P0）

已复现的竞态中，启动期间 `cancel()` 返回假，子进程没有收到终止请求，任务最终却报告 `canceled`。受理取消和决定终态必须在同一把 Runner 锁下完成。取消标记只属于当前队列项或活跃运行，不能影响同一任务的下一次运行。

| 收到取消时的状态 | API 响应与操作 |
|---|---|
| 排队中 | 返回 `canceled=true`，跳过启动，移出队列时只发一次取消状态的 `job_end`。 |
| 正在启动或处于阶段之间 | 即使 `_active_proc` 为空也返回 `canceled=true`。启动前检查一次，在锁内登记子进程时、发送 stdin 前再检查一次。取消已受理时终止刚登记的子进程。 |
| 运行中 | 返回 `canceled=true`。锁内取得进程引用，锁外终止。对同一次取消中的运行重复请求保持幂等。 |
| 空闲或已决定终态 | 返回 `canceled=false`，不残留取消标记。 |

保留 `start_new_session=True`。向进程组发送 `SIGTERM`，5 秒后仍存活则升级到 `SIGKILL`，回收子进程并关闭相关流。`stop()` 期间也执行启动检查，开始关闭后禁止再拉起排队任务。提交终态时再检查已受理的取消。其余情况以进程退出状态为准，即使结果帧缺失或矛盾。Runner 存活期间，每个已启动阶段只发一次 `stage_end`，每次运行只发一次 `job_end`。旧运行的终态事件发布后才接受重跑。重启后根据 manifest 和产物重算待执行阶段。

关闭时在 Runner 锁外等待并发取消、进程清理和终态发布完成。Studio 对同时请求的 `probe`、`profile` 和 `vlm` 只启动一次 `reel.stage.analyze` worker。

#### 7.5.2 事件序号与回放（P1）

Runner 统一提供任务、运行、阶段、时间和序号。`server/events.py` 为每次运行创建一个 `EventJournal`。新建 `events.jsonl` 时使用 `0600` 权限。首次追加时扫描日志，恢复最大的有效 `seq`，并在写入前隔离缺少换行的尾行。Runner 锁保证发布顺序，事件文件上的 `flock` 使多个进程串行写入。设备、inode、大小、修改时间或状态变更时间变化时重新扫描。追加失败后缓存失效。截断文件不会降低当前运行的序号。下次运行从磁盘恢复。订阅端先注册再回放，按 `since` 游标读取后续记录并对实时事件去重。

收到实时通知或心跳时，订阅端增量读取磁盘，按序补齐其他 Studio 进程交错写入的事件。任务详情提供 `active_run_id` 和 `event_stream_id`。SSE 重连时以后者作为 `generation`。日志被替换、截断或游标超过已有记录时，服务端发送不带序号的 `resync`。客户端重新加载任务详情和游标，同时保留请求期间先到达的更新事件。重连和实时轮询都校验已读偏移前最多 256 字节。即使文件首行未变且截断后迅速增长到原偏移之外，也能发现已读尾部发生变化。

终态追加失败后先核对记录是否已落盘，最多重试一次。仍失败时触发 `resync`，不分配虚构序号。即使终态无法写入，重连和心跳检查也会让界面与 Runner 状态重新对齐。持续的存储故障可能造成历史记录缺失。

独立追加事件的写入方等待文件锁。Runner 在持有状态锁时发布事件，每次获取文件锁最多等待 50 毫秒。任务详情与心跳都携带 `active_stage`，即使 `stage_start` 丢失也能恢复后续计数。超时后，日志和进度只尝试立即取锁，直至恢复写入。其他进程持锁时仍可取消任务或关闭服务。

最近 80 条事件中保留当前阶段的开始事件或最新计数。实时排队和启动事件携带本地 `active_run_id`，空闲时明确传 `null`。自动同步时保留未保存的表单，通过 `final_revision` 识别相同 URL 下已替换的成片。这些传输字段不进入 manifest 或媒体缓存键。

#### 7.5.3 worker 进度传输（P1）

`core/progress.py` 通过 `use_progress_sink` 在当前调用内绑定同步回调。镜头数、配音段数和 FFmpeg 编码百分比的上报独立于 INFO 日志开关。保留日志和心跳。`checkpoint_progress` 在阶段产物与检查点发布成功后才上报最后一个单位。`Context.report_progress` 是异步方法。将来的异步模块可用 `with_progress_reporter` 绑定回调并等待执行。同步媒体处理避免每次更新都创建事件循环。

Runner 在可信请求中通过 `event_protocol=1` 协商协议。通过 `pass_fds` 传递 POSIX 管道，只给 worker 设置 `REACHREEL_EVENT_FD`。`capabilities/worker_events.py` 移除该变量，禁止媒体子进程继承写端，并以原子、非阻塞方式发送事件帧。旧 worker、未协商或管道不可用时仍可只用日志运行。

`server/worker_stream.py` 使用 `selectors` 非阻塞写入请求，并发读取事件管道和合并后的 stdout/stderr。按 UTF-8 解码并替换非法字节，每行日志最多保留 16 KiB，日志一律不解析为事件帧。worker 退出后最多再读取一秒，然后清理进程组。仅当结果帧与进程退出码相符时，才将 `error_code` 或 `trace_id` 附加到 `stage_end`。已受理的取消优先于进程退出码。

```json
{"v":1,"kind":"progress","done":12,"total":40}
```

```json
{"v":1,"kind":"result","exit_code":1,"error_code":"REEL_STAGE_FAILED"}
```

- 使用 UTF-8 JSON 行，每行最多 4 KiB。要求整数 `done >= 0`，可选正整数 `total >= done`，结果可附带追踪标识和已注册错误码。丢弃非法、超长和未知帧。每个 worker 将进度合并到每秒最多 4 次。采用有界非阻塞写入，避免慢客户端拖住渲染。
- SSE 携带可选 `run_id` 和 `progress`。总量未知时只显示已完成数量。计数即使达到 100% 也仅供参考，终态由 Runner 统一发布。
- `server/app.py` 为带序号的事件输出 SSE `id`，重连从合法 `Last-Event-ID` 与 `since` 中较大的序号之后开始。`server/static/app.js` 的 `connectEvents` 增加 `progress` 监听，按 `seq` 去重，仅更新当前 `run_id` 对应的阶段计数。订阅队列满时先舍弃进度，无法投递终态时断开连接，让客户端重连回放。

worker 也可发送仅供界面参考的 `scene_focus` 事件，内容为原片镜头编号。编号为零时清除当前镜头。Runner 在运行任务的快照中保留最新镜头和进度。Studio 通过既有需要认证的关键帧链接显示画面。任务运行期间，浏览器定期核对任务快照，事件流停止时自动重连。
- 每个实时订阅最多缓存 256 条事件。测试覆盖双管道满载、订阅端停读、高频输出期间取消、worker 崩溃后子进程仍持有写端以及再次运行。

### 7.6 交付顺序与发布门槛

| 批次 | 改动和验收条件 |
|---|---|
| 0 · 基线 | 第 4.5 与 7.3 节已对齐。保留原有错误码测试。已重命名 `engines/vlm.py` 中两个时间戳循环变量，消除 Ruff 0.17.8 的 `F402`。CI 使用 0.17.6。 |
| 1 · P0 · 结果与上下文 | `capabilities/{runtime,outcomes,worker}.py`、`cli/root.py`、`server/app.py`。交错运行不同配置，覆盖编辑后查状态、嵌套异常和刷新失败。验证每次分派只有一个业务结论、JSON 无杂项、布尔值处理、严格 QA、批处理错误、字段裁剪，以及关闭观察器或观察器失败时行为一致。 |
| 2 · P0 · 写入与确认 | editing、stages 和音色档案插件、流水线服务、Studio 表单与路由、CLI 适配器。另一进程持有真实锁时验证设置和 QA。覆盖同进程嵌套路径、符号链接越界、固定目录及第 7.4 节全部往返测试。用临时音色档案验证 TTY、输出重定向、超时、环境变量绕过、显式同意和预检。 |
| 2a · P0 · 取消 | `server/runner.py` 和取消路由。让模拟的 `Popen` 在返回前暂停，验证取消被受理、进程终止、阶段和运行各自只有一次终态、随即可以重跑。覆盖关闭服务和真实忽略 TERM 的进程组。在新管道前交付。 |
| 2b · P1 · 序号缓存 | 统计连续追加大量日志、重新打开文件和尾行残缺时的扫描次数。验证回放序号单调递增且不逐事件全量扫描。此项可独立交付。 |
| 3 · P1 · 结构化进度 | `core/progress.py`、编排器、worker、Runner 和 Studio SSE 客户端。先发布读取端，再发布发送端。覆盖旧 worker、双管道同时满载、非法帧、慢读取端及按序号重连。 |
| 4 · P1 · 发布验证 | 在 Python 3.11 和 3.12 上运行仓库检查和生成媒体的断点恢复测试。比较缓存键、产物和 manifest。Core 为每个观察器深拷贝快照。使用相同输入，关闭和开启观察器各做 30 组配对冷启动和大素材库调用。记录中位数增量，建议预算为启动 10 ms、大结果调用 5%。保持观察器按需启用，超出预算时先定位原因再扩大覆盖。 |
| 5a · 并发写入 | 在解析上下文与获取写锁之间插入设置更新。保留新快照与修订标识，重试成功。 |
| 5b · 元数据 | 保存只有场景文件的任务，整体拒绝非法画质设置。元数据损坏时保留原 QA 报告和任务文件。 |
| 5c · worker 生命周期 | 关闭时等候启动和并发取消完成，待处理的分析只执行一次。 |
| 5d · 事件恢复 | 验证追加中断、并发写入、日志替换、过期游标及当前进度的恢复。 |
| 5e · 宿主行为 | 流式模式拒绝隐式确认，对齐 worker 退出码，隐藏非法标识并记录中断。 |
| 5f · 回归验收 | 覆盖仅有警告的 QA、从真实 Studio 表单处理函数到混音阶段的调用，以及伪终端分别重定向标准输出和标准错误。重新执行发布验证。 |
| 6a · 设置 | 逐项恢复批量任务，通过 Studio 表单和混音器核对显式配置。 |
| 6b · 恢复 | 覆盖不完整的 manifest、损坏的报告，以及写完报告但未更新 manifest 时的中断。 |
| 6c · 取消 | 日志突发时占用事件锁，在阶段之间通过 HTTP 取消。验证关闭及立即重跑。 |
| 6d · Studio 刷新 | 重连时保留旁白、字幕、样式和混音草稿。即使遗漏终态事件也能重载替换后的成片。 |
| 6e · 回放与执行结果 | 区分本地和其他进程的运行，首次计数前恢复阶段，验证取消未受理、worker 退出码和输出中断。 |
| 6f · 验收 | 在两个 Python 版本上重新执行仓库检查、生成媒体验证及配对性能测试。 |
| 7a · 续跑 | 批量复用和 Studio 派发前比较显式字段。区分用户请求的设置与最近完成的混音和渲染设置。 |
| 7b · QA 与预览 | 测试首次检查和原片预览恢复、报告损坏、严格模式警告、失败和跳过检查。 |
| 7c · Studio 保存 | 覆盖逐字段编辑、冲突写入、其他表单草稿以及 PUT 成功后迟到的 GET。 |
| 7d · 确认 | 在确认过程中改换数据目录或替换档案目录，两种情况都应停止删除。 |
| 7e · 事件与结果 | 覆盖写入方长时间持锁、开始事件丢失后的阶段恢复和删除后跟踪输出中断。 |
| 7f · 验收 | 固定输入测试隔离环境设置。双版本运行默认套件、离线生成媒体恢复、仓库检查和配对性能测试。 |
| 8a · 产物复用 | 延后设置及修改样式后核对导入的 SRT 字节和旁白哈希。重新混音前区分请求的响度与上次混音目标。 |
| 8b · QA | 传递上游失效，按生效阈值重检，拒绝非布尔阶段开关。 |
| 8c · Studio | 拖动其他片段，模拟任务切换失败、保存和终态刷新乱序。核对写入对象和显示值。 |
| 8d · 档案删除 | 最后一次确认校验后替换目录。保留意外出现的档案，验证两种创建方式的锁冲突。 |
| 8e · 事件回放 | 保持首行不变，原地改写尾部。检查实时轮询、重连和正常追加。 |
| 8f · 验收 | 两个解释器分别重跑默认与离线套件、仓库检查和配对性能测试。 |

专项测试位于 `tests/unit/`，包括 `test_execution_governance.py`、`test_settings_governance.py`、`test_voice_profile_approval.py`、`test_studio_server.py` 和 `test_runner_governance.py`。事件和性能测试见 `test_studio_events.py`、`test_worker_progress.py`、`test_worker_transport.py`、`test_studio_progress.py` 和 `test_execution_benchmark.py`。保留插件契约、CLI 及持久化测试。用 `tests/integration/test_resume.py` 验证生成媒体的恢复路径。

**macOS arm64 验证结果。** 两个 Python 版本各通过 773 项默认测试。启用 `REACHREEL_INTEGRATION=1` 后，两版均通过默认跳过的全部 91 项测试，其中包括 43 项生成媒体恢复测试。另补跑的 42 项 Studio 与音色档案测试也在双版本通过，覆盖离线验收启动后新增的用例。批量测试模拟模型分析和文案生成，实际执行混音与渲染。编辑单个任务后续跑，该任务保留 −18 LUFS 和零字幕底边距，同批另一任务的 manifest 逐字节未变。关闭和开启诊断与进度回调分别续跑后，阶段输入、产物哈希和 `manifest.json` 的原始字节均保持一致。两次续跑均未重新分析或合成配音。

在两个环境中分别运行 `python scripts/benchmark_execution.py --pairs 30 --records 5000`。每种模式各预热一次，每对测量交替切换先后顺序。冷启动包含新建解释器到 CLI 进程退出的全过程。两种素材库测试均在预热的运行时调用 `reel.catalog.pick`。`disk` 用真实选片服务对生成的 5,000 条记录排序，写入选片结果与 HTML 审阅页，返回 286 字节的摘要。`inline` 压力测试用模拟服务内联返回全部 5,000 条记录（JSON 共 873,924 字节）。增量取每对测量差值或变化百分比的中位数，与两列耗时的中位数分别计算。

| Python | `status` 关闭 / 开启（ms） | 配对增量（ms） | 选片关闭 / 开启（ms） | 配对增幅 | 内联关闭 / 开启（ms） | 配对增幅 |
|---|---:|---:|---:|---:|---:|---:|
| 3.11.18 | 207.61 / 206.78 | +0.43 | 246.72 / 248.87 | −1.75% | 129.88 / 144.67 | +11.62% |
| 3.12.16 | 214.97 / 217.66 | +0.53 | 256.72 / 260.73 | +2.11% | 129.74 / 143.85 | +10.91% |

冷启动增量在 10 ms 预算内，实际选片增幅在 5% 预算内。负增量视为测量波动。两版 Python 的内联大结果开销均超过 5% 预算，分别增加 14.95 ms 和 14.14 ms。此前单独测量 `apcore/governed.py` 中两次额外深拷贝（脱敏输出和分发给观察器的快照），在 3.11 和 3.12 上合计分别耗时 15.59 ms 和 13.97 ms。观察器回调本身约 0.01 ms。保留默认设置 `outcome_observers=()`，扩大观察范围前重新测量。

各批次可独立交付。行为变化随实现同步更新双语用户文档、语言目录和变更日志。回滚诊断时恢复空观察器元组。回滚进度时停止协商并保留日志读取。序号恢复失败时退回磁盘扫描。保留取消修复、路径校验、写锁和删除确认。无需新增服务、依赖、配置文件或迁移 manifest。
