[English](../en/CAPABILITY_RUNTIME.md) | **简体中文**

# 能力运行时

本文定义 ReachReel 基于 Python `apcore`（`0.35.0`）与 `apcore-kit[cli]`（`0.3.1`，通过 `apcore_kit.core` 重新导出 `apcore`）的全新插件模块化架构规范。由于项目仍处于早期开发阶段，本方案不背负历史 `argparse` 兼容包袱，直接采用能力优先的插件模型：每个功能域是一个自包含的 `FeaturePlugin`，向运行时注册带类型的 `apcore` 模块，由 `apcore_kit.cli` 通过 `GroupedModuleGroup` 与 `ExposureFilter` 原生投影为 CLI，并由 ReachReel Studio 共享同一运行时。

相关文档：[开发文档](DEVELOPMENT.md)、[桌面版与多前端架构](DESKTOP_ARCHITECTURE.md)、[扩展与分发设计](EXTENSIONS_AND_DISTRIBUTION.md)、[视频分析与裁剪](VIDEO_ANALYSIS_AND_CUTTING.md)、[路线图](ROADMAP.md)。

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
| **交互确认与审批** | `CliApprovalHandler` + `requires_approval=True` / `destructive=True` 原生处理 `-y/--yes` | 在模块注解声明审批属性，无需手写 `input()` |
| **发现与自文档** | `apcore_kit.cli.discovery`（`list`、`describe`、`validate`）+ 标签过滤 | 为每个能力打上 `plugin:<name>` 标签，自动支持 `reachreel inspect list --tag plugin:delivery` |
| **结构化错误与引导** | `ErrorCodeRegistry`、`ModuleError(suggestion=..., ai_guidance=..., retryable=...)`、`apcore_kit.cli.module_errors` | 插件向 `host.error_codes` 注册 `REEL_<DOMAIN>_*` 领域错误码 |
| **跨插件可观测性** | Step 11 `OutcomeObserver`（`apcore_kit.ops.LoggingObserver`、`MetricsObserver`） | 在 `create_runtime()` 统一挂载，所有插件零样板代码自动获得日志与指标 |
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

# 可选返回自定义退出码（例如 QA summary.exit_code）；返回 None 表示 0。
HumanRenderer = Callable[[dict[str, Any]], int | None]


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
        return self.executor.call(capability_id, inputs, context=context)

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
| **确认与审批** | 统一使用原生 `-y / --yes` 接入 `CliApprovalHandler` + `requires_approval` / `destructive` 注解 | 取代手写 `input()` 确认逻辑，消除保留字 `yes` 冲突。 |
| **业务预览 vs. 调用预检** | 独立提供 `plan`、`batch-plan` 与 `suggest-cuts`（`readonly=True`）；`--dry-run` 专用于 `apcore` 原生调用预检（`Executor.validate()`） | 彻底区分“Schema/权限预检”与“读取视频/缓存计算业务执行计划”。 |
| **布尔开关** | 统一使用正向命名的 Pydantic `bool \| None` 字段（`--bgm/--no-bgm`、`--oral-polish/--no-oral-polish`、`--speech/--no-speech`、`--enabled/--no-enabled`） | 原生契合 `schema_to_click_options` 自动生成的 `--flag/--no-flag` 开关对，无双重否定。 |
| **可重复与结构化参数** | 使用可重复标量数组（`--join-clip "clip.mp4:0-5"`、`--segment-audio "1=/path/a.wav"`）及 JSON/`@file` 对象（`--join-details`） | 由 `apcore_kit.cli.schema_parser` 原生解析（`multiple=True`、`VALUE\|JSON`、`JSON\|@FILE`）。 |
| **全局选项位置** | 统一放在 Click 根命令：`reachreel [--language zh\|en] [--ui-language en\|zh\|zh-CN] [--content-language zh\|en] [--voice-language TAG] [--config FILE] [--verbose \| -q] [--cache-dir DIR] [--no-cache] <command> ...` | 标准 Click 习惯，删除约 200 行前后双位置选项拼接代码。 |
| **机器契约发现** | 提供 `reachreel inspect list\|describe\|validate`，由 `apcore_kit.cli.discovery` + `SchemaExporter` 驱动 | 彻底删除 169 行反射 `argparse` 的 `cli/contract.py`，直接输出标准 JSON Schema、标签与示例。 |

### 4.2 Click 根命令装配（`cli/root.py`）

不直接整套挂载 `create_cli()`，因为源码核实即使传 `host_config=False, apcli=False`，`create_cli()` 仍会在根 `--help` 挂载 `--identity-id`、`--identity-type`、`--role`、`--all-options`、`--log-level` 等非创作者选项。`cli/root.py` 改为继承 `apcore_kit.cli.cli.GroupedModuleGroup` 定义 `ReachReelGroup`：

1. 在构建命令树前先扫描 `--config` 与 `--ui-language` 完成界面语言协商，保证所有 `--help` 文案与描述按 `i18n.t()` 渲染。
2. 直接将 `registry=runtime.registry`、`executor=runtime.executor`、`host_config=False`、`print_result=False`、`exposure_filter=ExposureFilter(mode="exclude", exclude=["reel.internal.*"])` 以及 `on_result` / `on_error` / `exit_codes` 钩子传给 `GroupedModuleGroup`。
3. 在 `get_command()` 中仅过滤掉对本地 ReachReel 无意义的 `--sandbox` 与 `--approval-token`，保留 `--format`、`--fields`、`--input`、`--yes`、`--dry-run` 和 `--trace`。
4. 根命令将全局选项存入 `CliHostContext`（挂载于 `click.Context.obj`），通过 `Context.data` 透传，绝不经 `extra_input` 注入 Schema 未声明字段。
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
| | `mix` | `reel.stage.mix` | `readonly=False, open_world=False` | `1: workdir`；`bgm`（`bool \| None`）、`background_music`、`background_music_dir`、闪避与响度参数。 |
| | `render` | `reel.stage.render` | `readonly=False, open_world=False` | `1: workdir`；`subtitle_mode`（`always-on\|selectable`）、`height`、`fps`、`quality` 及字幕布局参数。 |
| | `check-video` | `reel.stage.check_video` | `readonly=False, idempotent=True, open_world=False` | `1: workdir`；`fail_on_warning`。写入 `qa.json` 并关联 manifest；渲染器返回 `summary.exit_code`。 |
| `production`（`reachreel.production`） | `make` | `reel.job.make` | `readonly=False, open_world=True` | `1: source`（单视频 / 已有任务 / 选片结果 JSON / 素材文件夹）；`workspace`、`only`、`review_script`、`prepare_post`、`rebuild`、`redo_scenes_and_script`、`skip_video_check`、`fail_on_warning` 及阶段覆盖项。 |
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
| `REEL_PATH_ESCAPE` | 符号链接越界或路径穿越超出授权根目录 / workdir | `False` | `2` | `400` |
| `REEL_OUTPUT_UNWRITABLE` | 输出目录或其父目录不可写 | `False` | `2` | `400` |
| `REEL_WORKDIR_BUSY` | 其他写入方持有 workdir 的 `fcntl.flock` 写锁 | `True` | `1` | `409` |
| `REEL_STALE_CUT_REVISION` | 接受的裁剪预览修订号与当前 workdir 不一致 | `False` | `1` | `409` |
| `REEL_MISSING_STAGE_INPUT` | 缺少上游阶段中间产物；`suggestion` 给出下一条可执行命令 | `False` | `1` | `400` |
| `REEL_PREREQUISITE_MISSING` | Ollama 不可达、缺少模型或 FFmpeg / 引擎不可用 | `True` | `1` | `503` |
| `REEL_STAGE_FAILED` | FFmpeg / VLM / TTS / 渲染执行失败（保留脱敏 stderr 尾部） | `False` | `1` | `500` |

## 5. Studio HTTP 与隔离 worker 架构

### 5.1 路由迁移（`server/app.py`）

每个 `StudioState` 持有一个 `ReachReelRuntime(include_internal=True)`（在 `serve_studio()` 的 `finally:` 中关闭）。保留 `ThreadingHTTPServer`、Token 认证、静态页面、`_is_allowed_preview_path`、Range 视频流及 SSE 事件回放，消除重复的 `Pipeline` 组装代码：

- `GET /api/doctor` → `runtime.call("reel.diagnostics.doctor", ...)`
- `GET /api/jobs` 与 `GET /api/jobs/{id}` → `runtime.call("reel.job.status", {"workdir": ...})`
- `PATCH /api/jobs/{id}/segments/{seg_id}` → `runtime.call("reel.job.edit", ...)`
- `POST /api/jobs/{id}/undo` → `runtime.call("reel.job.undo", ...)`
- `POST /api/jobs/{id}/import` → `runtime.call("reel.job.import_artifacts", ...)`
- `POST /api/jobs/{id}/export` → `runtime.call("reel.delivery.export", ...)`
- `POST /api/jobs/{id}/segments/{seg_id}/audition` → `runtime.call("reel.internal.audition_segment", ...)`
- `POST /api/jobs/{id}/stages` → `runner.enqueue(...)` → 隔离能力 worker
- `POST /api/jobs/{id}/cancel` → `runner.cancel(job_id)`

HTTP 路由绝不接受浏览器传入任意 `capability_id` 或未授权文件路径；`StudioState.resolve_job(job_id)` 仍是唯一的任务目录授权边界。

### 5.2 隔离能力 worker（`capabilities/worker.py` + `server/runner.py`）

`JobRunner` 保留单 worker 串行队列与操作系统子进程隔离（满足 MLX / Ollama / FFmpeg 内存与崩溃隔离的物理需求）：

1. `JobRunner` 将各阶段（`vlm`→`reel.stage.analyze`、`script`→`reel.stage.script`、`tts`→`reel.stage.voiceover`、`subtitles`→`reel.stage.subtitle`、`mix`→`reel.stage.mix`、`render`→`reel.stage.render`、`qa`→`reel.stage.check_video`）映射为 `[sys.executable, "-m", "reachreel.capabilities.worker"]`。
2. `JobRunner` 向子进程 `stdin` 写入单条 JSON 请求并关闭 `stdin`：
   ```json
   {
     "capability_id": "reel.stage.voiceover",
     "inputs": {"workdir": "/abs/path/to/job"},
     "host_context": {"config_path": "/abs/path/config.toml", "ui_language": "en"}
   }
   ```
3. `worker.py` 配置无缓冲日志，创建 `create_runtime(include_internal=True)`，将 `ProgressReporter` 桥接到日志流，调用 `runtime.call(capability_id, inputs, context=ctx)`，写出终态结果标记行，调用 `runtime.close()` 并以对应退出码退出（保留 QA `--fail-on-warning` 非零退出码）。任何新加入 `BUILTIN_PLUGINS` 的特性插件均可直接由 `worker.py` 分派，无需改动 `worker.py`。
4. 取消时，`JobRunner._terminate_proc()` 向进程组发送 `os.killpg(proc.pid, signal.SIGTERM)`，等待有界宽限期（如 5 秒）后升级为 `os.killpg(proc.pid, signal.SIGKILL)`，杜绝孤儿 FFmpeg 或模型进程继续写入 workdir。
5. 既有的 `events.jsonl` 事件类型（`job_queued`、`job_start`、`stage_start`、`log`、`stage_end`、`job_end`、`heartbeat`）与状态不变量（`queued -> running -> done | failed | canceled`、`queued -> canceled`）保持不变。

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
