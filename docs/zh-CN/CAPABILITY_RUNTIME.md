[English](../en/CAPABILITY_RUNTIME.md) | **简体中文**

# 能力运行时

本文规定如何渐进迁移：用 Python `apcore` 作为 ReachReel 的能力运行时，切换后默认使用 `apcore-surfaces[cli]` 作为 CLI 适配层。内容包括交付契约、组件边界、兼容性测试、迁移与回滚。本文是拟议设计，不代表已安装版本的行为。

相关文档：[开发文档](DEVELOPMENT.md)、[桌面版与多前端架构](DESKTOP_ARCHITECTURE.md)、[视频分析与裁剪](VIDEO_ANALYSIS_AND_CUTTING.md)、[路线图](ROADMAP.md)。

## 1. 范围与交付契约

第一阶段仍要让创作者将自己的素材在本地完成分析、审校旁白、修改和交付。架构上的变化是 CLI 和 Studio 调用同一组有类型的应用操作，而不是重写媒体处理。桌面端仍是制作环境；手机客户端和远程 Studio 都不是前置条件。

| ID | 要求 | 验收测试 | 门槛 |
|---|---|---|---|
| R1 | 每个迁移后的操作在 Python `apcore` 中只注册一次；普通公开命令使用 `apcore-surfaces[cli]`。 | 通过安装后的 `reachreel status <workdir>` 恰好调用一次已注册的能力；用相同输入直接调用也得到同一报告。最终执行路径无 `argparse` 反射，也不解析并转发旧 argv。 | M1、M5 |
| R2 | 保持现有 CLI（含 `reachreel` 和 `python -m reachreel`）与 Studio HTTP 和事件契约。 | 对照测试覆盖可接受的 argv、面向人的输出与 JSON、退出码及 Studio API 响应；两套语言包继续可用。 | M1–M5 |
| R3 | 保持工作目录、单写入方、证据修订标识和阶段复用。 | 打开迁移前的任务，无需迁移或额外模型调用。修改旁白后续跑，确认未重做分析。过期的裁剪选择仍按原规则拒绝。 | M2–M5 |
| R4 | 区分调用预检与 ReachReel 的业务预览。 | 预览执行相同的读取并报告相同计划或修改差异；不调用模型，不写入任务、设置或缓存状态；错误和退出行为不变。无效输入不得变成成功的空预览。 | M3 |
| R5 | 保持本地执行和用户确认。不新增默认监听器、外发请求、特权工具入口或后台下载。 | 已准备好环境的受支持 Mac 断网后能完成冒烟测试。验证原有路径确认与 Studio 授权；拒绝不产生副作用。 | M0–M5 |
| R6 | 迁移期间保持 Studio 队列、进度、取消与故障隔离。 | 取消排队任务不启 worker；取消运行中任务会停止阶段 worker 及其子进程；重启后已完成产物可复用，中断产物不标记为有效。 | M4 |
| R7 | 从正常发布制品交付集成后的 CLI。 | 全新 macOS 环境无需相邻源码仓或 editable 安装即可安装 wheel 和依赖；通过已安装的两个入口运行帮助与冒烟流程。 | M0、M5 |

**非目标：** 重做 TypeScript/Bun 或 Python sidecar、插件发现、新任务数据库、新 manifest 或缓存格式、新证据规则、库存或生成素材、影视长片流程、新 provider、新剪辑导出格式、自动发布、局域网开放，以及启用 MCP/A2A。未来工作流可以复用应用操作，本轮不预先添加字段或注册表。改动限于本机应用内部，不新增网络 API，不改变客户端的传输契约。

后续的[扩展与分发设计](EXTENSIONS_AND_DISTRIBUTION.md)定义包信任、更新及 provider 和分析扩展点。其验证工作可以与 M0–M5 并行，不把下载器或外部代码加载器列为默认切换的前置条件。

## 2. 架构与组件归属

```text
Human / automation CLI             Studio HTTP + serial JobRunner
apcore_surfaces.cli + host glue    existing routes + isolated worker
                 \                    /
               Python apcore registry + executor
                 typed capability adapters
                            |
                Pipeline and application operations
                            |
         generation/ engines/ media/ domain/ -> core/
                   workdir + artifacts on disk
```

由同一个组装入口按明确列出的内置能力，为**每个进程**创建注册表和执行器。CLI 和 Studio worker 共用组装方式，不共享跨进程单例。注册和 `--help` 不得加载模型、创建文件或扫描第三方模块。只暴露应该公开的 CLI 别名；嵌入模式禁用通用 `apcli` 命令组。仅供 Studio 或内部支持使用的操作，不因注册而自动公开。

使用薄的 ReachReel Click 根命令，通过公开的 `apcore_surfaces.cli.build_module_command` 从注册表描述生成标准命令，由共享执行器分派。只挂载允许列表里的别名。用上游支持的结果、错误钩子及宿主命令处理例外。不整套挂载 `create_cli()`：即使设 `apcli=False`，它仍会加入调用者身份声明等根选项。`create_cli(app=..., apcli=False)` 用于验证上游接口，不作为生产根入口。默认走命令生成，不再另做一套仅面向自动化的 CLI。不继承 Surface 私有实现，也不维护分叉。`core/`、`domain/`、`media/`、`engines/`、`generation/` 和流水线实现本身不依赖 `apcore`。逐帧、逐字幕条目和逐段循环不经过执行器。

| 位置 | 归属与改动理由 |
|---|---|
| `src/reachreel/capabilities/`（新增） | 管理注册表组装、有类型的输入与结果、不依赖传输层的错误映射以及适配器。需要这个边界，因为现有 `Pipeline` 是执行入口，不是可调用的能力契约。适配器应薄，按操作族组织，不为每条命令新建文件。 |
| `src/reachreel/pipeline/orchestrator.py` | 迁移期间保留 `Pipeline` 门面。仅在需要时迁出职责完整的实现；保持现有阶段顺序、工作目录加锁、状态与缓存协调。不在流水线内部注册能力，也不让 `make` 递归分派各阶段。 |
| `src/reachreel/pipeline/` | 先抽出报告逻辑（`workdir_status`、诊断报告）；之后由迁移中的调用方推动抽取编辑、裁剪和阶段实现。纯决策逻辑接收显式输入，不传整个 `Pipeline`。`stage_inputs.py`、`batch.py`、`catalog.py`、`qa.py` 和 `narration_timing.py` 保留既有职责。 |
| `src/reachreel/cli/` | 负责 CLI 命名、语言选择、输出与兼容解析。已迁移的业务行为从 `main.py` 移出。保留 `contract.py` 的 v1 投影，直至其实现不再依赖旧解析器；argv 契约不是原始 JSON Schema。 |
| `src/reachreel/server/` | 保留 HTTP 传输、认证、路径检查、队列与事件。在现有 worker 边界内迁移阶段分派。不更换 HTTP 服务器，不把桌面打包作为本轮前置。 |

### 操作清单

下列 ID 是拟议内部名称。先冻结公开的命令别名，不承诺对外开放所有内部 ID。`reel.job.make` 继续调用现有流水线处理单任务，并将批量操作交给现有批处理。不新增第二套阶段调度器。

| 组别 | 能力 ID 或命名族 | CLI 投影与实现边界 |
|---|---|---|
| 诊断 | `reel.diagnostics.doctor`、`reel.job.status` | `doctor`、`status`；复用诊断和工作目录报告；M1。 |
| 制作 | `reel.job.make`、`reel.batch.run`；`reel.stage.analyze`、`.script`、`.voiceover`、`.subtitle`、`.mix`、`.render`、`.check_video` | `make`、`run`、各阶段命令和 `check-video`；复用现有阶段方法与 `Pipeline.run`。`probe` 仍是内部阶段和 `make --only` 的选项，不新增顶级命令。`analyze` 仍覆盖整片概况和逐镜头分析。 |
| 素材整理与交付 | `reel.catalog.scan`、`.pick`；`reel.delivery.prepare_post`、`.export`；`reel.job.evidence`、`.licenses` | `scan`、`pick`、`prepare-post`、`export`、`evidence`、`licenses`；复用素材索引、选片、发布包和证据导出。`evidence` 可以写文件，不能标记为只读。 |
| 编辑与预览 | `reel.job.edit`、`.import_artifacts`、`.preview_make`、`.preview_run`、`.preview_edit`、`.preview_import` | 保留 `edit`、`import`、对应的 dry run 及现有裁剪审校或应用检查；四种预览 ID 都在已有选项背后，不对外新增命令。 |
| 本机工具 | 纯报告确实有第二个调用方时再迁移 | `contract`、`studio`、`config`（含 `config edit`）、`cache` 和 `voices` 可保留为宿主 Click 命令。播放、打开浏览器或编辑器、清理缓存不能因此变成远程可调用操作。 |

## 3. 数据、执行与权限

- **输入与设置：** 能力边界用 Pydantic 模型；先完成既有选项归一化，再拒绝未知字段。传输层路径使用字符串；复用 ReachReel 的路径解析、校验和目的地授权，不把 Pydantic 类型当权限检查。保留 `make` 对视频文件、已有任务、已保存选片结果和素材文件夹的分流。设置文件、环境变量、任务快照和显式覆盖的优先级不变；未传值不能变成显式默认值。不从 `apcore.yaml` 加载产品设置。
- **结果：** 能力返回有类型、可序列化为 JSON 的报告或产物引用，不打印也不调用 `sys.exit`。适配层映射到既有逐命令 JSON 和退出码，包含报告合法但 QA 退出码非零的情况。优先复用原报告字段和路径。传标识或路径而非媒体二进制；`ArtifactRef` 是可选项，不替代现有 manifest 字段。不为已发布命令引入统一 JSON 外壳。
- **持久化：** 保持现有 `manifest.json`、原片标识、阶段 ID、文件名、缓存键、修订标识与原子写入。进程内存可缓存状态或调度 worker，但不记录哪个阶段已完成。框架版本只有影响媒体输出时才进入媒体缓存键。继续检查输入是否存在、有效，并给出原有的下一条可执行命令。只读操作不能仅为校验而获取写锁。
- **执行时限：** 查阅的 Core 默认单次调用 30 秒、整棵调用树 60 秒。迁移期间，把嵌入执行器的 `executor.default_timeout` 和 `executor.global_timeout` 明确设为 `0`，保留模型与子进程已有的时限，以及 Studio 的进程监控或取消机制。不允许返回超时并释放任务锁、同时留下仍在写入的执行者。M2 要证明模拟超过 SDK 默认时限的阶段能完成，且真实命令超时时仍失败并释放锁。
- **进度与取消：** 复用 `core/progress.py`、现有子进程生命周期和 Studio 事件流。需要接入 apcore 进度时只在能力边界转译，不新建第二份持久化事件记录。`CancelToken` 是协作式取消，不等于终止进程；保留有时限的终止与升级机制，在考虑进程内执行前验证模型和 FFmpeg 的隔离。worker 请求只含一个经校验的操作、任务或工作目录引用及安全的覆盖项；结果、错误和进度通过结构化通道返回。不为适配上游协议改变公开 HTTP 或 NDJSON 格式。

| 调用方 | 允许范围 | 拒绝行为 |
|---|---|---|
| 本机 CLI | 现有公开操作，遵守已实现的输入和目的地检查与用户确认。 | 保留当前错误与退出码；路径或确认被拒绝时不写入。`-y` 保持其目的地确认含义，不是绕过全局治理的开关。 |
| Studio | 原有通过认证的操作；任务 ID 在授权根目录内解析；保留上传、路径和预览限制。 | 保持原 HTTP 错误状态和响应字段；不入队，不返回私有产物路径。不能从浏览器接受任意能力 ID 或文件路径。 |
| MCP/A2A 或其他远程调用方 | 本轮无。 | 安装默认包不会开放端点或工具。 |

| 条件 | 边界行为 |
|---|---|
| argv 无效、字段未知、缺少工作目录或目的地被拒绝 | 保持现有的逐命令错误和退出行为；CLI 负责用法与本地化，应用层负责任务与路径检查。 |
| 缺先决条件、模型或 FFmpeg 失败 | 保持当前可操作的诊断、有时限的等待、脱敏的 stderr 尾部与降级策略。不在旧后端重试失败的写操作。 |
| 裁剪修订过期、写锁被占用或任务取消 | 保留编辑、裁剪和锁语义；不自动重应用，不发成功终态事件。 |
| QA 警告或失败 | 保持报告和 `--fail-on-warning` 退出行为；不能因输出了合法的序列化结果就认定成功。 |
| 运行时不可导入或不兼容 | 候选安装或冒烟门槛失败。不能偷偷找相邻源码仓，也不能另起一次兜底执行掩盖问题。 |

Studio 状态不变量：`queued → running → done | failed | canceled`，或 `queued → canceled`。重复入队仍拒绝；执行结束后取消不改写终态。每次重试读取当前磁盘产物，不依赖内存中的 worker 结果。沿用外部状态名称和事件字段；上面的符号不是新的传输契约。

## 4. CLI 兼容与上游集成

| 契约 | 实现与验证 |
|---|---|
| 入口与位置参数 | 用 `metadata["display"]["cli"]["alias"]` 和 `x-cli-positional` 表达 `status <workdir>` 等标量位置参数。刻画测试覆盖现有选项位置、`--`、带空格或非 ASCII 字符的路径以及根命令和子命令帮助。不增加未记录的 v1 机器调用语法。 |
| 全局选项与 i18n | 创建命令描述前选择界面语言，与成片和配音语言独立。通过 ReachReel 语言包设置帮助、用法、错误和下一条命令提示。保持原覆盖优先级和根命令、子命令的选项位置。宿主专用参数通过调用上下文传递；`extra_input` 在 Schema 校验前合并，不能注入未声明的字段。 |
| `--json` | 保持原有 stdout JSON 结构、stderr 进度分离及退出码。适用时用 `on_result` / `on_error`；钩子之外的解析错误单独验证。不用 `--format json` 代替 `--json`。 |
| Surface 通用选项 | 隐藏不等于禁用。挂载生成的 Click 命令时用经测试的允许列表：只保留原有公开参数（含所需位置参数）及 ReachReel 显式添加的参数；通过 Click 的命令参数列表移除非契约选项。发布版 CLI 不继承 `--sandbox`、`--strategy`、`--input`、`--trace`、`--approval-token` 或通用 `--dry-run`。验证拒绝的选项不会调用能力。 |
| `--format mp4\|mov` 和 `-y / --yes` | Surface 保留 `format` 和 `yes`。能力用不冲突的字段（如 `video_format`），受影响的 argv 由薄 Click 宿主命令处理。保留原检查、提示和跳过确认的语义。不把 `--yes` 当作批准无关操作。 |
| `make/run/edit/import --dry-run` | 宿主命令分派给专用预览能力，复用实际执行使用的计划计算器。Surface 当前调用 `Executor.validate()`；Core 已会调用存在的 `Module.preview()`，但 Surface 的调用预检渲染器不输出 `predicted_changes` 或 ReachReel 的预览 JSON，且 Core 预览失败仅作提示。通用调用预检不是兼容实现。 |
| `contract --json` | 保持 Schema 版本、工作流 argv 示例和命令详情。删除 argparse 前，用生成命令的元数据加上对宿主例外及工作流顺序的显式描述来投影。与冻结的 v1 fixture 对照；如需新增机器 Schema，另行交付。 |

首轮迁移不依赖上游 API 改动。同一兼容问题反复出现时，再向 Surface 提议公开定制能力，例如重绑内置选项或让宿主渲染调用预检结果，并在上游补 fixture、验证默认行为。发布后的 wheel 通过同一套兼容测试后，才替换宿主兼容层。不能为了用生成选项而削弱路径或确认检查。

## 5. 执行顺序与发布门槛

至少按下表每行提交一个可独立审查的 PR。PR 描述记录旧路径、新路径、实际运行的命令和产物或契约对照。真实素材质量回归优先于框架接入。框架迁移 PR 不改提示词、模型、QA 阈值或渲染预设。

| PR / 依赖 | 工作内容与改动位置 | 合并或停止条件 |
|---|---|---|
| **M0 — 基线与依赖验证**，无 | 固定基线提交，在 `tests/fixtures/` 对当前根命令和各命令契约留样，包含 `contract --json`；仅归一化已记录的易变字段。按缺口补 `tests/unit/test_cli_json_status.py`、`test_studio_server.py`、`test_cut_confirmation.py`、`test_resume.py` 和 FFmpeg 冒烟测试。在受支持的 Mac 留存旧工作目录产物、首次运行及续跑行为。检查 `../../apstack/apcore/python` 和 `../../apstack/apcore-surfaces/python` 中的候选组合；用隔离环境验证导入、位置参数、别名、钩子和正常退出。 | 基线通过；记录 wheel 版本、源码修订、Python 支持范围和公共包索引解析结果。可用本地源码 wheel 验证，但不能作为默认安装来源。API 或兼容验证失败，先解决再选定生产版本。 |
| **M1 — 只读端到端切片**，M0 | 从 `pipeline/orchestrator.py` 抽出 `status` 和诊断报告逻辑，保持现有调用方可用。增加注册表和有类型的能力适配器；在候选嵌入 CLI 挂载生成的 `status`、`doctor`。诊断参数与检查保留。在 CI 候选环境安装已验证的组合，不为用户启用候选路径；无模型的 CI 任务使用 `--no-deps`，必须显式安装该组合。从另一当前目录运行子进程，对照直接调用、候选 CLI 和已发布 CLI，覆盖中英文界面和注入的探测故障。 | 两条命令均满足 R1、R2，包括输出、退出行为和启动或导入开销。不必切换默认入口。缺失的工作目录不被创建。 |
| **M2 — 阶段迁移与磁盘行为对照**，M1 | 在现有阶段方法上增加制作阶段适配器。有测试证明边界后再迁出阶段实现；复用 `Pipeline.run`、路径工具、`stage_inputs.py` 和 QA。先迁阶段命令，再让 `make` 和 `run` 使用同一组应用服务，覆盖已保存配置和批量重试。 | 分别在独立的 fixture 副本执行新旧实现，manifest、修订标识、文案、时间对齐、字幕与 QA 检查等价。改一行旁白后，缓存键与实际重跑的阶段符合基线。旧任务无变化却被重做时不得推进。 |
| **M3 — 全命令覆盖与 CLI 兼容**，M2 | 迁移素材整理、交付、证据与编辑命令；实现格式与确认、四种业务预览、v1 契约的兼容适配层。剩余本机工具挂载到同一个 Click 根命令。M5 前新旧 CLI 在测试中可显式选择，但不是错误兜底。 | 每组命令满足 R2–R5，含拒绝过期裁剪、拒绝确认、缺失输入与无写入预览。每个旧命令都有对应生成命令或记录在案的薄宿主命令。 |
| **M4 — Studio 集成**，worker 冒烟依赖 M2，完整切换依赖 M3 | `server/runner.py` 在隔离 worker 中调用已注册能力；`server/app.py` 中已有 CLI 对应的操作改用同一应用操作。保留 worker 并发度、事件回放、认证与响应。验证实时进度和取消，worker 退出时关闭运行时。 | 用真实子进程冒烟测试验证 R6：排队取消、执行中取消、重复入队、锁争用、重启后重试。CLI 和 Studio 对等价阶段序列产出相同的任务产物状态。未证明进度或取消等价，不得移除 worker 隔离。 |
| **M5 — 默认切换与收尾**，M3 + M4 | 将通过安装验证的 `apcore` 与 `apcore-surfaces[cli]` 组合纳入默认运行时依赖，更新 `uv.lock`，保留可执行命令，并同步切换 `python -m reachreel`。只在对照验收后删除旧解析分派路径和临时选项。更新 `AGENTS.md` 的依赖方向规则，同步受影响的双语工程和用户文档；用户可见变更更新两份 changelog。 | 在受支持的 Apple Silicon 和 Python 组合上，从依赖可由公共包索引解析的 wheel 通过 R1–R7。不留旧解析器、重复分派、隐藏依赖或数据迁移。由维护者审查证据批准，不以减少代码行数验收。 |

评审顺序：M0、M1 是首批执行工单。只读切片不需要先完成 M2 的拆分。M4 可基于稳定的 M2 阶段契约启动，但只有通过 M3、M4 的验收才能交付。可选 `apcore-surfaces[mcp]`、A2A 和新工作流放到 M5 之后单独立项。

### 验证命令与证据

每个实现 PR 运行仓库质量门槛：

```bash
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
python3 scripts/check_config_docs.py
python3 scripts/check_changelog.py
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports
```

M0、M5 分开验证本地源码组合与发布制品组合。方案查阅的相邻源码声明了 `apcore==0.34.1` 和 `apcore-surfaces==0.1.0`，后者锁定对应 Core 版本。起草时已在隔离的 Python 3.12.16 环境从 PyPI 安装这组版本（含 `cli` extra），并成功导入两个公开 CLI 构建接口。独立样例模块也验证了别名解析、含空格路径作为位置参数、结果钩子，以及过滤后拒绝通用 `--dry-run`。这仅验证适配方式可行，不代表 ReachReel 已集成，也不是强制发布版本。用 `uv venv --python 3.12` 建新环境，运行 `uv pip install` 验证选定组合（含 `cli` extra），再运行 `uv build`，用干净环境安装 wheel 及依赖。在发布支持的各个 Python 版本上重复验证。记录依赖解析日志，确认 wheel 包含 `reachreel` 且不引用相对源码路径。从仓库外的干净环境调用两个入口。

从仓库根目录开始 M0，先收集契约并验证公共包索引（如需评审其他组合，替换候选版本）：

```bash
probe_dir=$(mktemp -d)
.venv/bin/reachreel --ui-language en contract --json > "$probe_dir/contract-en.json"
.venv/bin/reachreel --ui-language zh-CN contract --json > "$probe_dir/contract-zh-CN.json"
uv venv --python 3.12 "$probe_dir/venv"
uv --no-config pip install --python "$probe_dir/venv/bin/python" --index-url https://pypi.org/simple \
  'apcore==0.34.1' 'apcore-surfaces[cli]==0.1.0'
"$probe_dir/venv/bin/python" -c 'from apcore import APCore; from apcore_surfaces.cli import build_module_command, create_cli'
```

还要收集各命令的独立契约：根 `contract --json` 不会枚举每条命令的完整参数。在同一台机器上，每个构建分别用十个全新进程测量 `--help` 和 `status`，不加载模型；记录中位数和最大值，中位数增加超过 100 ms 时要在 M5 前排查。媒体集成沿用 CI 中通过 `REACHREEL_INTEGRATION=1` 启用的测试，并在其中补齐所需对照测试。

最小验证矩阵：

- **确定性 CI：** 生成 fixture，使用 `say`、按段落计时的字幕和 FFmpeg；用 CLI / Studio 契约测试，无需运行真实模型。对照退出码、JSON 字段与值、归一化后的 SRT、原片和证据修订标识、缓存输入及 QA 检查结果。媒体结果比对流、时序和检查，不比对字节。不得归一化掉语义变化。
- **受支持 Apple Silicon 发布冒烟：** 对竖屏中文、横屏英文素材运行全本地分析、审校旁白、单行修改、续跑和成片 QA。断网前准备好模型。记录模型与工具版本、冷启动和续跑耗时、执行阶段和 QA 结果。使用各 fixture 的基线设置，不通过放宽阈值做验收。不把依赖模型的测试放入默认 CI。
- **负面用例：** 非 ASCII 或含空格路径、符号链接越界、错误工作目录、拒绝目的地确认、过期裁剪预览、缺少模型或 FFmpeg（注入）、并发写入、取消任务及 QA 过期或失败。对负面路径和预览路径记录前后的目录树，证明没有未经授权的写入。临时测试媒体不进入仓库内的数据默认位置。

### 切换与回滚

迁移期间保留已验证的旧构建，新旧流程在不同工作目录副本上对照。开放发布前双向验证：候选版续跑旧任务，然后上一构建仍能读取由候选版续跑过的任务。兼容、依赖、取消或隐私门槛失败时，停止切换或发布回滚代码和依赖的版本；不暗加 Schema 迁移来解围。用户重装上一构建无需删除任务或缓存。开始执行后绝不自动回退重试。

本地审校和续跑流程通过发布冒烟，并且两个入口共用能力组装后，才算完成里程碑。之后的素材来源、长片分析和交付扩展，按用户需求证据排序，而不是按能注册多少模块排序。
