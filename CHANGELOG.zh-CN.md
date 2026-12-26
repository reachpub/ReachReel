[English](CHANGELOG.md) | **简体中文**

# 变更记录

## [Unreleased]

### 新增

- 重构 Studio 音色中心为 3 个标签页：内置音色（按语言、性别、引擎筛选，一键试听、调节语速与 Qwen3 语气/情感指令并设为默认音色）、我的音色与克隆（提供朗读参考稿与应用内麦克风直录、实时音量条、原声回放、保存前克隆效果试听及保存后设为默认）、AI 音色设计。
- 新增 `POST /api/voices/default`（将默认内置音色或克隆档案持久化写入 `config.toml`）与 `POST /api/voices/preview`（支持内置音色、已保存档案及未保存录音草稿的 WAV 试听与缓存），并在 `GET /api/voices` 中返回当前默认音色配置。
- 在 Studio「AI 创作」（单视频与批量出片）页面新增旁白音色与可选视频风格选择器，支持当场试听并通过 `X-ReachReel-Builtin-Voice` 与 `X-ReachReel-Style` 请求头传入任务。
- 在 Studio 编辑工作台的「字幕」面板新增「一键视频风格」预设卡片（轻松 Vlog、抖音快节奏、纪录片旁白、电影文艺、专业解说）与所见即所得实时字幕预览框、风格语气试听，支持一键联动应用字幕外观与旁白语速/语气。
- 在 Studio「只做分析」页面新增待分析队列、逐文件实时扫描进度（`GET /api/catalogs/{id}`）、本地视频预览与取消分析按钮，并支持点击整张素材卡片直接高亮选中或取消。
- 打通 macOS 桌面端本地麦克风录音权限（在 `Info.plist` 中声明 `NSMicrophoneUsageDescription`，并在 `WKUIDelegate` 中仅对本机 `127.0.0.1` 授予麦克风权限）。

### 修复

- 修复 Studio「AI 创作」预览画面闪烁问题（按原始 URL 复用媒体节点并跳过 `blob:` 地址的令牌参数），并在批量视图中准确展示已分析镜头数。
- 修复 Studio「只做分析」因传入 `orientation: "all"` 触发的 `Input validation failed` 错误（改为 `"any"`），补充中文错误提示，修复 AI 创作模式下 macOS 菜单「设置…」与顶栏音色/设置入口无法弹出的问题，并为启动检查页补充关闭按钮与 `Escape` 快捷键。

## [0.13.0] - 2026-12-26

### 修复

- 限制 `cache clean` 与 `cache info` 仅作用于 ReachReel 自有的缓存文件（`vlm/*.json`、`tts/*.wav`），并校验缓存根目录，避免误删共享目录中的无关用户文件。
- 修复 Studio 打开包含旁白的任务时因本地化覆盖 `#seg-gain-val` 导致的初始化崩溃；混音接口改用规范字段 `loudness`；为异步任务切换加防竞态保护；按原片/成片预览模式换算切分坐标；为时间轴增加键盘导航并支持历史与实时日志语言切换。
- 将 Studio 的 `PUT /api/jobs/{id}/settings` 统一接入带工作目录写锁的 `reel.internal.update_settings` 能力（锁冲突返回 409，非法键返回 400）；待跑与严格 QA 调度改用共享 `continuation_stages()`；`JobRunner` 归一化 `profile` 与 `vlm` 阶段并修复子进程启动期间的取消/停机竞态。
- 为导入的单段录音使用内容哈希不可变文件名以保证撤销与指纹准确；部分执行（`--only`）保留后续阶段的待重跑设置标记；续跑继承绝对路径 `tts_ref_audio`；防止时间轴自动加速叠加超过 `max_speedup`；拒绝损坏的 `cuts.json` 与非法 SRT；保留 Markdown 导入中的转义竖线；确保字幕时间分配不丢词且不超行字数上限；静帧检测补全末尾未闭合区间；修复字幕渲染路径中单引号转义；编辑导出按裁剪列表裁剪环境音；混音保留已导入 BGM 的目录署名元数据，禁用 BGM 时导出不再附带旧音轨。
- 共享 VLM 缓存持久化并恢复旅行全片弧线；校验 Ollama 响应信封避免 `IndexError`；拒绝 0 张解码图片的旅行分析并上报 `vlm.no_frames`；修复 `SayEngine` 音色试听；`doctor` 精确匹配显式模型标签；加固带行尾注释表头、`[tts]` 别名和 `ollama_url` 校验的 TOML 配置编辑。
- 修复 `scripts/analyze_benchmark.py` 同相位重复标签的双重计数问题；修复 `install.sh` 安装 `ffmpeg-full` 后检查过期 Homebrew 路径的问题；补齐 `scripts/check_changelog.py` 双向空节检查。

## [0.12.0] - 2026-12-24

### 新增

- 新增通用诊断式旁白审稿闭环（`motion_verified` 证据边界 + `{"issue", "ok"}` 先诊断后判定）与定向重写重试；将润色、过滤与重试门槛统一对齐至 60 秒以上视频；修改 `--video-context` 时直接复用已有画面分析结果；在阶段切换时自动卸载本地 Ollama 模型释放显存，并在 `reachreel doctor` 中为 24 GB / 32 GB Apple Silicon 机型推荐 `qwen3.5:9b`。

- 长片支持全片大纲和逐句双重复核。可在 Studio 设置中开启长视频概览，或使用 `--long-video-overview`。

- 长视频按时间分段写稿并逐句核验。Studio 支持一次对话修改旁白、字幕样式和音量，或从已保存的旁白继续制作到质检。

- 短片观察型旁白首轮即可选用画面证据。成片后可按项目开启连续对话自动保存和出片，手动修改未保存时先预览。

- AI 创作可自动从画面细节恢复未通过检查的旁白，制作中可排队一条追问，完成后交由本机 Ollama 处理。

- AI 创作首页居中显示输入框，添加素材后显示预览，制作进度在对话内更新。切换编辑工作台时保留草稿和播放位置。

- macOS 应用菜单新增设置和新手指南入口。

- 新增 Apple 芯片版 Studio 测试应用与 DMG 构建脚本，支持首次启动检查、模型配置、系统配音和离线合剪。旁白为空时可直接补写。

- Studio 在项目的「素材」面板提供视频和编辑文件导入入口。文件选择使用本地化按钮，单独显示文件名，支持导入前预览校验。

- Studio 为手选和 AI 选片提供横向缩略图条，支持拖动排序、两端裁切、删除中段和撤销。编辑工作台区分视频片段和画面分析，支持时间轴缩放。

- Studio 素材库默认不勾选片段。可直接预览、选片、按播放位置截取并替换相似片段。智能选片展示匹配数量和入选原因。

- Studio 支持导入匹配的选片 JSON、按原片时间裁切、只合剪并保留原声，以及导出原片镜头证据 ZIP。可直接点旁白或字幕打开调整。

- Studio 的 AI 对话和任务共用可调整宽高的右栏。可折叠、最大化或还原分区，查看队列时保留预览和草稿。批次结果支持对话筛选后手动确认。

- Studio 分析时跟随当前镜头的关键帧，可暂停后回到实时，并在进度事件断流后自动恢复。

- Studio 可一次导出 YouTube 分语言 SRT、渲染带可开关原文字幕的 MP4 并质检。未生成旁白时可重新写稿或导入已有稿件。

- Studio 新增首次制作引导与任务中心。可在未保存的建议上继续追问，按项目查看本页对话，检查队列并确认恢复多条失败或中断的任务。

- Studio 可通过本机对话或手动操作管理全局设置、选择模型、确认下载 Ollama 模型、核对共享缓存、预览执行计划和校验公开能力输入，并能从项目导出翻译字幕。

- 使用 `reachreel translate-subtitles` 导出独立的译文 SRT，保留原字幕时间码。

- Studio 支持通过对话单独运行制作阶段、微调字幕、声音与输出、设计和管理音色、对比并确认剪辑建议、质检和准备本机配乐授权清单与发布草稿。两种桌面布局共用手动确认入口。

- Studio 素材库支持快速或语义扫描、重复镜头分组、对话选片和手动排序。预览后可逐条制作、自动合并连续镜头或按顺序合成一条。
- Studio 左侧可切换单片和批量，分别保留当前页面的导入草稿。新增项目搜索、音色入口和可重新检查的本机环境面板。
- Studio 支持从本机导入单条视频并生成成片。可在配音前审阅旁白、查看进度、中断后继续，以及播放或另存 MP4。
- 导入时可描述创作要求。在 Studio 中与本机模型对话，预览旁白、字幕和音量修改，确认后可直接重新生成视频。
- Studio 在电脑上提供原片与成片预览、自动或手动布局、文件夹扫描与批量制作。可用已授权录音创建音色档案，选择配音并逐句微调。
- Studio 支持整个文件夹逐条分析，在写稿前暂停。可搜索摘要、勾选续做，并从历史批次恢复已导入的项目。

### 变更

- Studio 将系统语言移到用户设置，并在当前浏览器中记住选择。

- Studio 收紧右栏分界，并减小工作台面板圆角。

- Studio 的设置和工具使用独立工作区，右栏保留设置对话及任务区。

- Studio 将音色档案、克隆、设计和参考音对比移入音色工作区。

- Studio 的制作工具改用左侧面板，素材库预览移到素材网格上方。查看参数或挑选素材时仍可操作 AI 和任务。

- Studio 默认打开「AI 创作」，可切换到「专业工作台」使用素材、微调和时间轴。两种模式都在右侧集中显示对话、进度和成片操作，切换保留草稿。
- `inspect list` 现在显示完整分组命令名，例如 `voice-profile create`。`inspect describe` 和 `inspect validate` 也接受带引号的完整名称。移除根帮助中不可用的选项提示，修正手动拼接参数示例。

- 删除本地音色档案前需要确认。脚本请显式传入 `--yes`，环境变量自动审批不能授权删除。
- CLI 与 Studio worker 共用业务退出码规则。通过运行标识关联 Studio 操作及阶段事件，支持按需诊断。
- Studio 显示本次运行的阶段计数，断线后自动续传事件。旧版 worker 仍可传输日志。

### 修复

- Studio 制作进程沿用桌面宿主的字节码设置，避免在应用目录写入缓存导致 macOS 签名失效。
- Studio 将声音克隆和音色详情的错误分别显示在对应的表单中。
- CI 现在会安装项目声明的轻量运行依赖，字幕翻译测试可以正常运行。
- 在字幕翻译提示词中写明目标语言全称。识别出语言不符时，报错并保留已有的 SRT 文件。
- Studio 切换项目时清除旧项目的试听、文件选择和导出结果。修复名称含网址特殊字符时的媒体链接，并支持在浏览器禁用存储时连接。
- 删除默认音色后仍可管理音色库和独立检查成片。仅存储路径变化时避免重复分析，重试拼接时保留已损坏的任务清单。
- 续跑保留手工导入的字幕和旁白，单独渲染沿用已有混音的响度目标，修改 QA 阈值后重新检查成片。
- Studio 拖动片段、切换任务失败或延迟保存时，草稿仍对应原任务和片段。事件日志截断后重新写入时自动同步。删除前若确认的档案目录被替换，保留新档案。
- Studio 保存设置和独立 QA 与流水线共用写锁。正确保留零边距、关闭的选项和混音响度，设置非法时不再部分写入。
- 批量续跑和 Studio 复用产物前先处理显式设置变更。首次检查与预览使用恢复后的原片信息。隐藏不一致的 QA 报告，按请求重检失败或严格模式下有警告的任务。
- Studio 保存时保留其他草稿，拒绝同字段冲突，阶段开始事件丢失后恢复进度计数。确认的音色档案目录发生变化时停止删除，跟踪输出中断时保留业务结果。
- 修复 worker 启动前、阶段之间和服务关闭期间的取消竞态。防止符号链接将任务发现、导出或音色档案删除重定向到其他位置。
- 同一次运行复用事件序号缓存，恢复残缺尾行并让多个 Studio 进程串行写入。避免慢客户端和 worker 突发输出阻塞后续运行。
- 拒绝使用过期任务快照写入和非法画质设置。首次保存设置时保留场景文件中的视频引用，任务元数据损坏时保留原有 QA 报告。
- 关闭 Studio 时等待 worker 退出，合并待执行的分析阶段，并在事件并发写入或日志替换后恢复进度。
- 流式删除音色档案要求显式确认。统一确认失败的退出码，隐藏未知能力名称，执行中断时记录退出码 130。
- 批量续跑沿用各任务保存的设置。Studio 标明受配置控制的字段，自动重连时保留草稿并更新成片预览。
- 修复不完整任务的视频引用丢失问题。QA 报告和任务摘要不一致时重新执行检查。
- 事件日志被占用时仍可取消和关闭。隔离其他进程的进度，统一输入校验和取消退出码，保留输出中断前的业务结果。
- Studio 入队失败时清理本次导入。项目列表只在 QA 报告仍有效时显示检查失败。
- 新建 Studio 事件日志时仅授予所有者读写权限，并拒绝通过符号链接指向任务目录外的元数据。

## [0.11.0] - 2026-12-22

### 新增

- 新增 `indextts` TTS 引擎支持（`mlx-community/IndexTTS-1.5`）及本地音色档案插件 `voice-profile`（`reachreel voice-profile create|list|show|delete`），数据存储在 `data_root/voices/<name>/`。
- 新增 `voice_polish` 人声清晰度预设（`raw`、`crisp`、`crisp_magnetic`、`ultra_clear`）、`ambient_clean` 户外风噪高通模式（`off`、`auto`、`on`），以及侧链压低前的自适应旁白响度归一化（`loudnorm=I=-16:TP=-1.5:LRA=9`）。
- 新增户外/旅行风格预设包（`citywalk`、`travel_vlog`、`street_doc`）、`--speech-tone` 口语度参数（`casual`、`balanced`、`formal`）、基于 `manifest.json` 或文件名的情绪匹配选曲 `pick_bgm(..., mood_hint=...)`，以及高潮时段环境音自动抬升。
- 新增轻量级旅行 VLM 分析分支（`vlm_travel`、`vlm_travel_arc`）、原片音频曲线分析（`media/audio_profile.py`）和相位相关亮度/运动实测（`media/visual_metrics.py`），约束画面亮暗与动静描述。
- 新增自底向上镜头策展字段（`shot_role`、`worth_speaking`、`highlight`、`skip_reason`）、带 `[scene_id=X, Y.Ys]` 标签的逐镜弧线抽帧、`_fit_segments()` 最高分镜头优先锁定、单拍证据隔离，以及润色阶段 `must_reflect` 具体景物词锚点。
- 将能力运行时、CLI 与 Studio 服务端迁移至 `apcore 0.35.0` 和 `apcore-kit[cli] 0.3.1`，采用静态 `FeaturePlugin` 插件注册（`diagnostics`、`stages`、`production`、`catalog`、`delivery`、`editing`）。
- 抽取无 `apcore` 依赖的共享应用服务层（`pipeline/context.py`、`pipeline/diagnostics.py`、`pipeline/production_service.py`、`pipeline/edit_service.py`、`pipeline/delivery_service.py`），供 CLI 与 Studio 共用。
- 新增原生能力自省命令（`reachreel inspect list|describe|validate`）、独立只读预览/建议命令（`plan`、`batch-plan`、`suggest-cuts`）以及顶层 `undo` 命令。
- 在 `ErrorCodeRegistry` 中注册 ReachReel 领域错误码（`REEL_*`），统一 CLI 退出码与 Studio HTTP 状态码映射。

### 变更

- 与 `apcore-kit[cli]` 对齐的 **CLI 破坏性变更**：
  - 将 `--json` 替换为 `--format json|table|yaml|jsonl`（并支持 `--fields` 字段筛选）。
  - 将 `contract --json` 替换为 `reachreel inspect list|describe|validate`。
  - 将 `make`/`run` 的业务预览 `--dry-run` 拆分为 `plan`/`batch-plan`，将 `edit`/`import`/`undo` 的预览改为 `--preview-only`（`cache clean --preview`），保留 `--dry-run` 用于 `apcore` 预检验证。
  - 将 `export` 与 `pick` 的 `--format mp4|mov` 重命名为 `--video-format mp4|mov`，将 `licenses` 与 `voices` 的 `--output-file` 重命名为 `--output-path`，布尔开关统一为正向 `--bgm/--no-bgm`、`--enabled/--no-enabled` 与 `--speech/--no-speech`。
  - 将全局选项（`--ui-language`、`--config`、`--verbose`、`--quiet`、`--cache-dir`、`--no-cache`）收敛到顶层 `reachreel` Click 根命令。
- 将 Studio HTTP 路由统一接入 `ReachReelRuntime`，传递显式 `config_path`，并保持 `python -m reachreel.capabilities.worker` 子进程隔离执行。

### 修复

- `IndexTTSEngine` 改为按句独立合成，并为 `Qwen3TTSEngine` 与 `IndexTTSEngine` 增加异常时长重试保护，避免中文漏句或含糊吞字。
- 多句旁白时长超过 `max_seconds` 时按句拆分字幕；`place_segments()` 在镜头即将溢出时适度收紧单段语速，避免跨镜头多米诺滞后。
- 润色阶段保留 `original.instruct`；为 `indextts` 中文脚本设置 `3.1` 字/秒默认语速；旅行风格通过 `travel_editorial` 放行自然改写；修复 `Settings._resolve_paths()` 忽略 `overrides["data_root"]` 的问题。
- 约束口语润色提示词，禁止拆出只有一两个字的碎句或把具体景物洗成空话。
- 修复 Studio 取消任务时按整个进程组存活状态判定，并在子进程忽略 `SIGTERM` 时升级为 `SIGKILL`。
- 修复 `edit --update-video` 与 `import --update-video` 保留刚保存的编辑文案（`force_selected=False`）及已有 `subtitle_engine` 设置。
- 为 `run` 的素材索引与批次输出补齐工作区边界校验，并在 JSON 输出期间隔离第三方库对标准输出的污染。

## [0.10.1] - 2026-12-12

### 新增

- 安装器可通过 `REACHREEL_FFMPEG_URL` 指定 FFmpeg 下载来源；文件是否可用仍由固定的 SHA-256 决定。
- ReachReel 的默认查找路径现在会包含安装器放置的 FFmpeg。

### 变更

- 安装器不再要求预装 Homebrew：由 uv 管理 Python 3.12，Ollama 改用官方安装器；缺少 Homebrew 或 Homebrew 无法提供 `ffmpeg-full` 时，改用经过校验的 FFmpeg 构建（先 GitHub，再镜像）。
- 下载模型前检查 macOS 14 及以上版本与可用磁盘空间；下载中断会重试，结束时列出仍需执行 `ollama pull` 的模型。
- 当已有的 `reachreel` 命令指向其他安装时给出提示，并说明本次安装所用的可执行文件。
- `doctor` 的 FFmpeg 提示改为重新运行安装器，不再提示 Homebrew。

## [0.10.0] - 2026-12-12

### 新增

- `run` 支持自动合剪相关镜头，也支持按创作者指定的顺序合剪文件与区间。可先预览剪法，并由合剪时间回查原片。
- 导出可播放的接点对照和保留原声的成片，可按需在剪点交叠原声、指定局部特写。
- 在 `run` 中直接选择内置音色和朗读风格，支持按男声或女声筛选音色列表。
- 从整片分析推荐视频方向和文案口吻，在 `batch.html` 中播放批量成片并查看这些建议。
- 可在素材审片页直接播放原片，批次预览会使用已保存的任务帧作为封面。

### 修复

- 编辑导出的音频精确结束在画面最后一帧，导出的影片在任何帧率和 FFmpeg 构建下都保持时间轴时长。
- 起稿、压缩与回退遵循整片选定的解说方式，为风景和旅行视频留出空间，并在审稿时显示旁白方案。

## [0.9.0] - 2026-12-11

### 变更

- 旁白起稿可按证据 ID 选用完整场景事实。

### 修复

- 压缩重新选中完整场景事实时，只要能与已有动作证据一同排入预算和时窗，就保留该事实。
- 保留复句开头，防止把不同时间发生的动作误判为重复背景后删掉。
- 缩短旁白时保留完整的原稿分句及其所属场景，并在日志中记录逐段拒绝及回退原因。
- 旁白审稿同时返回有效和无效引文时，保留有效引文继续核查。
- 旁白审稿漏引时，可补齐关联场景中逐字匹配的完整带时窗事实。

## [0.8.0] - 2026-12-10

### 变更

- 从 PyPI 将已发布的最新版 ReachReel 安装到独立环境。安装器和命令可在任意目录运行。再次安装时保留已有设置和命令链接。

### 修复

- `mlx-whisper` 字幕对齐在转写期间会自动将 ReachReel 解析到的 FFmpeg 目录（例如 Homebrew keg-only 的 `ffmpeg-full`）加入 `PATH`，避免在 `PATH` 未包含 `ffmpeg` 的 macOS 环境下回退到 TTS 时间轴。

- `make` 续跑并重做混音时保留任务已保存的自定义背景音乐。预览会显示保留的配乐，仍可通过显式配置更换曲目。只保存了所选曲目的旧任务也能继续使用该曲目。

- 窄幅视频中的硬字幕会在左右安全区内换行，中文也适用。独立字幕文件及其时间点保持原样。

- 窄幅视频中的硬字幕包含过长的单词或标识符时，也会将整段文字保留在左右安全区内。

## [0.7.0] - 2026-12-04

### 新增

- 用 `reachreel make` 把已保存的选片或素材文件夹逐条做成解说成片。保留入选的原片区间，可预览任务、重试失败或未完成的任务，并复用已完成的成片。
- 制作前可在离线审片页勾选或排除入选片段。
- 用 `reachreel config` 直接读写设置，不必打开文件：`path`、`list`、`get`、`set`、`unset`、`edit`、`init`。`set` 会校验名称和取值，保留注释与其他配置项，并打印真正生效的值。
- 写稿前先看懂整条片子。`reachreel analyze` 会从全片抽帧，把类型、目标观众、语气和旁白做法写进 `profile.json`：动作解说、观察式旁白、讲故事、知识讲解，或者干脆不配旁白。每条旁白都按这份分析写，不再一个镜头接一个镜头地念。
- `analyze` 和 `make --dry-run` 把整片分析作为独立阶段显示，`script.json` 在 `video_profile` 里记录本次依据的分析结果。

### 变更

- 新建任务时自动读取安装时保存的设置，从其他文件夹调用 ReachReel 时也可以直接使用这些设置。
- 对已有成片运行 `make` 时应用新指定的制作设置，包括环境变量覆盖。显式指定的配置文件不存在时直接提示。
- 安装器提示选择数据目录，并给出可直接运行的入门命令。
- 判定为观察式的素材只要求少量旁白，把时间留给画面；判定为无声的素材不写旁白，只保留原声。
- 观察式和讲故事类旁白改为结构化核查（无依据的切割、拿放动作、与画面描述冲突的说法），不再逐句比对事实，自然的句子不会被打回成镜头描述。
- 设置和素材不再放在代码仓库里。`config.toml` 移到系统配置目录（macOS 为 `~/Library/Application Support/reachreel/config.toml`，Linux 为 `~/.config/reachreel/config.toml`），背景音乐、任务目录和成片移到新的 `data_root`，默认是 `~/reach-workspace/reachreel`。`~/reach-workspace` 是 Reach 各产品共用的容器，每个产品只占一个与命令同名的子目录，这样按 workspace 枚举文件的工具不会扫到另一个产品的产物。`reachreel doctor` 会打印这两个路径。代码目录旁的 `config.toml` 不再读取。
- 安装器的 `--workspace PATH` 改为 `--data-dir PATH`，用于设置 `data_root`。
- `config.toml` 中的默认值和相对路径（`workspace`、`bgm_dir`、`bgm_file`、`tts_ref_audio`）改为按 `data_root` 解析，不再按配置文件所在目录解析。命令行参数和环境变量里的路径仍按当前目录解析。

### 修复

- `reachreel status` 和 `make --dry-run` 把“整片分析没有可用答案”的记录视为该阶段已完成：视觉模型不可用时，任务会从下一个真正待办的阶段继续，而不是卡在 `profile` 上。

### 破坏性变更

- 用 `make` 制作单个原片、素材文件夹或已保存的选片，也可继续已有任务。它替代 `batch`、`resume` 和原来处理单条视频的 `run`。新版 `run <source-video-folder>` 会一步完成扫描、挑片和制作。重新运行 `pick` 可更新已有审片页上的制作命令。
- 命令行用 `--workspace` 取代 `--work-root`。配置和新任务快照使用 `workspace`。
- `import --update-video` 的 JSON 响应中，`apply` 取代 `resume`，与 `edit --update-video` 一致。
- `pick` 在终端打印审片页路径。脚本可用 `pick --json`，从 `output` 读取已保存的选片文件路径。
- 移除 `work_root` 配置别名，只读取 `workspace`。
- `--only` 每个阶段只接受一个面向用户的名字：`probe`、`analyze`、`script`、`voiceover`、`subtitle`、`mix`、`render`、`check-video`、`all`。`analyze` 覆盖整个分析过程（新的整片分析加逐镜头分析）。别名 `vlm`、`subtitles`、`qa`、`scenes` 会直接报错，避免拼错后悄悄跳过步骤；内部阶段名只供内部调用使用。
- 画面分析相关参数改名：`--vlm-model` 改为 `--vision-model`，`--vlm-workers` 改为 `--vision-workers`，`--vlm-frames` 改为 `--vision-frames`，`--vlm-dedup` 改为 `--vision-dedup`，`--scene-threshold` 改为 `--shot-sensitivity`。配置键同步调整：`vlm_model` 改为 `vision_model`，`vlm_workers` 改为 `vision_workers`，`vlm_frames_per_scene` 改为 `vision_frames_per_shot`，`vlm_frame_dedup` 改为 `vision_frame_dedup`，`vlm_max_width` 改为 `vision_max_width`，`scene_threshold` 改为 `shot_sensitivity`，环境变量 `REACHREEL_VLM_MODEL` 改为 `REACHREEL_VISION_MODEL`。
- 其余行话改成大白话：`--crf` 改为 `--quality`（`high`、`balanced`、`small`），`--target-lufs` 改为 `--loudness`，`--whisper-model` 改为 `--subtitle-model`，`--asr-language` 改为 `--subtitle-language`。配置键同步调整：`crf` 改为 `quality`，`target_lufs` 改为 `loudness`，`true_peak` 改为 `peak_ceiling`，`two_pass_loudnorm` 改为 `accurate_loudness`，`whisper_model` 改为 `subtitle_model`，`asr_language` 改为 `subtitle_language`。已有 `config.toml` 请改成新键；无法识别的键会被忽略。
- 从使用仓库内配置的早期源码安装升级时，先备份配置和任务，再按[配置迁移表](docs/zh-CN/CONFIGURATION.md#migrate-legacy-config)转换配置副本。

## [0.6.0] - 2026-12-03

### 新增

- 文件夹扫描和单视频任务在终端实时显示进度，包括当前文件路径、镜头与配音片段计数、重复视频分组、合成准备状态和 FFmpeg 编码百分比。
- `scan` 将本次每个原视频和整批扫描的耗时写入 `catalog.json`，并通过 `--json` 返回。
- `analyze` 将最近一次分析耗时写入 `manifest.json`，后续阶段更新清单时会保留该值，也可通过 `--json` 获取。
- 用 `reachreel pick` 按主题、画质和重复镜头条件离线挑片，可选用本地模型精排。按名称保存选片结果，重连入选原片以便复制、建立软链接，或导出已剥离位置元数据的 MP4 和 MOV 剪辑包。
- 用 `reachreel scan` 为混合素材目录建索引。技术体检无需视觉模型，也可追加本地语义速览。复扫可复用缓存并保留人工标注，离线审片页可通过缩略图对比重复镜头。
- `run`、`analyze` 和 `scan` 共用交互式输出目录确认。用 `-y/--yes` 跳过确认，用全局 `-q/--quiet` 隐藏常规进度。
- 导出已保存的跨分析窗工件对照及其原片基线，并在评分时核查两窗间的工件身份。
- 工件配准失败时，在同一镜头内改用固定间隔补采一次。
- 工件选帧时标记实际比较区域，首选画面的目标区域遮挡较多时复核备选帧。
- 代表帧不足以确认工件表面变化时，在接触候选前后补采有限数量的局部画面。
- 将工具的候选接触位置配准到后续露出工件的画面，测量持续变化，不要求每张证据帧都显示接触。
- 短动作复核区间重叠时，对原片时间、裁图和参与者指令均相同的明确接触判断进行复用。
- 拿起和放置的旁白从可见结果开始播放，裁剪校验仍保留较早的证据。
- 记录短动作候选未通过复核的原因，以及确认动作的原片证据时间。
- 同样措辞的重复短动作分别绑定旁白证据和播放时间。
- 为多人镜头拟写短动作措辞时，明确写作请求针对哪名已跟踪的参与者。
- 短动作候选重复指向已确认区间时，查找有独立画面证据的下一次动作。
- 用可见下移及背景对齐后的物体运动找到跨窗放置候选，再独立核查支撑关系和物体身份。
- 多人镜头中，按候选轮流复核各个合格参与者的关键动作。
- 记录动作提议和证据复核耗时。同一镜头分析中，完全相同的复核请求可复用已返回的结构化结果。
- 拿起动作的精确离开边界需要相邻的原片解码帧。原片帧复核不确定时，保留已有的拿起动作及宽证据区间。
- 连最短旁白都排不下时跳过写稿请求。默认写稿的首次请求失败时，可沿用有独立原片引用且时长合适的句子。
- 镜头没有单一跟踪主体时，为最多两名有原片位置观测的参与者复核关键动作。
- 每组画面最多复核两个独立的关键动作候选。重复动作各自通过复核后，分别保留对应的原片证据帧。
- 短动作先单独核查接触或分离，不传入候选的位置关系，再用有依据的阶段复核起始帧和结果帧。
- 动作复核提示词或措辞有变更时刷新实体分析缓存。
- 短动作复核以固定区域保留主体和附近的相关物体，加密短时间窗的原片抽样，并对照可见关系核验每条描述。
- 复核结果和初始状态不同的短动作，在三张原片帧中始终比较同一对可见部位。变化若持续，连续两张帧都须看见新状态。
- 分别复核同一主体短动作的三个可见阶段，导出原片证据帧，并按可见结果和后续画面安排旁白。
- 按单独标记的原片画面确定短动作阶段。在播报窗口允许时，默认初稿优先讲已确认的关键动作。
- 把短动作和结果措辞分别对照对应的原片帧复核，再合成已确认的旁白。
- 旁白回退时若无法同时保留动态事实和静态观察，优先安排已确认的关键动作和主体重现。
- 从连续可见的已跟踪人物中提取简短的动作姿态，独立复核区间两端及中间帧，并提供给旁白。
- 建议裁掉静止区间时，保留同一对参与者多次出现候选接触的原片区间。
- 按原片时间记录不同人和物的位置框，并保存带明确参与角色的待复核交互。
- 在保存的原片帧上导出带编号的实体框和候选角色。同类条目在多次观测中的位置框和原片时间完全一致时合并。
- 按可见外观单帧复核较小的候选工具。位置框差异较大时，要求附近裁图提供交叉核对，并在报告中保留原框。
- 记录候选工具接触所对应的工具、被操作物、原片帧和靠近两个框的位置，并在候选证据图中标出。
- 在表面配准后测量持续存在的局部变化，并在候选证据中保留三张对应的原片帧。
- 三帧直接配准无法测出变化时，可在限定范围内用相邻原片帧做连续表面配准。
- 表面配准在名义接触点失败时，复核两侧的小偏移。为被操作物变化增加原片证据、局部区域、参与者归属和反例的严格基准。
- 同一连续镜头的相邻分析窗内，分布在主体多个部位的特征轨迹、唯一匹配框和局部身份复核一致时连接参与者，并导出两张原片证据帧。
- 完整画面事实都放不进旁白时，从较长事实提炼一句短旁白，并独立核查含义及镜头时长限制。
- 为变化中的画面状态保存两张原片证据帧。旁白按实测区间安排播放，裁剪预览重新核对证据是否保留。
- 记录实测的黑场淡入和淡出区间，包括位于原片首尾的淡入淡出，并在裁剪建议中保护这些过渡。
- 识别主体越过画面边缘的离场区间，导出原片证据，并在裁剪预览中保护离场过程。
- 最后一次定位因主体局部出画而改变估计方向时，按前一组连续位置复核实际出画边缘。
- 核实同一主体跨相邻分析窗口重新进入画面的时间，分别导出入画和身份确认帧。
- 可用时保存可见性轨迹的初始主体框，支持可见性基准按主体在原片帧中的位置核对身份。
- 相邻分析窗用不同名称描述主体时，可用连续原片轨迹确认后一窗主体就是已验证的重现对象。导出证据和复核裁剪时保留这张参考帧。
- 通过 `reachreel prepare-post` 或 `run --prepare-post` 从保留的画面选取封面，并生成备选标题和可编辑的简介。
- 从成片画面和混音中导出剪接点及片头片尾裁剪处的可播放片段，附上对应的原片和成片时间。
- 导出动作证据时标记已确认或待复核，包括有细化时间戳但动作描述仍未确认的分组。
- 采纳裁剪建议前预测旁白落点，拦截会引入或加重旁白时间冲突的选择。
- 支持预览并采纳同一镜头内已确认动作之间的静音静止段，可跨越分析分窗。
- 保留短促原声和受保护画面事件及其上下文，单独建议静止段中符合条件的其余部分。
- 确认物体已经得到支撑时手离开的动作，分别导出可见抓握变化和稍后确认手已离开的原片证据。
- 放稳后的片尾可通过相机配准核查轻微构图漂移，保护局部细节，并在裁剪预览中记录配准证据。
- 渲染沿用原片帧时序时，在 QA 中逐段核验按原片顺序裁剪的解码帧时序。
- QA 对照裁后成片和原片保留帧，逐帧核查剪接点附近的画面，并报告局部差异。
- 成片只有原声时，QA 测量剪接点附近的原声偏移，并报告无法解码或无法唯一匹配的区间。
- 提供机器可读的 CLI 契约，方便 Agent 查询命令并执行分析、裁剪复核和交付流程。
- 为原片画面变化、主体可见性、切割、受支撑物体交互和可剪窗口提供严格基准验收。
- 在补偿镜头移动后的局部运动峰值重新定位刀具，接触仍待确认时可导出复核帧。
- 刀刃连续挡住此前可见的食材轮廓时，用跟踪到的原片帧细化已确认切割的起点。食材配准不稳时，用局部纹理重新核对，并用可见的平行边缘恢复刀刃定位点。
- 用 `reachreel evidence` 导出已保存动作边界和可见性的原片证据图，图上标注时间码。
- 自动旁白改写已确认的带时间动作时，通过复核后保留原片引用。
- 测量低于硬切阈值的叠化，并在裁剪预览中保护完整的原片过渡区间。
- 记录画面变化候选和分析窗口边界的来源，合并分窗时保留原片变化时间戳。
- 重新核对版本和原片证据后，支持采纳保存预览中的指定裁剪建议。
- 用 `--suggest-cuts` 预览已确认动作前后的静音静止段，查看保留区间、裁剪依据和预计节省时长。
- 用 `reachreel evidence` 为已保存的裁剪建议导出裁前、裁后片段和接点时间。
- 保存自动旁白引用的已确认动作及其原片区间，并在裁剪预览和审校时重新核对。
- 从未通过校验的切割提议中独立复核放下动作，用局部跟踪和较宽的复核裁图记录首次持续停稳的姿态。
- 即使粗分析把手标为动作执行者，也能独立核查被跟踪物体的普通放下动作。
- 用邻近帧的实测配准补齐放下和拿起时的短间断。用物体上部稳定的纹理追溯更早的下放，物体框左右夹入干扰时可缩窄后复核。
- 在同一镜头内跨相邻分析窗确认放置，导出和裁剪复核均保留原片的运动与停稳证据。
- 确认放置动作的直接支撑物，并在相邻原片帧提供证据时独立导出首次接触区间。
- 根据逐帧状态定位放下时的接触，并按原片时间在区间内重抽帧以补齐高帧率画面。
- 核实物体被拿离可见支撑面并导出离面证据，自动旁白仅在有这类证据时描述拿起。
- 镜头没有动作候选时，使用像素轨迹和局部背景拟合恢复带时间的主体移动动作。
- 使用 `reachreel edit --trim-black-edges` 预览或裁掉原片首尾黑场。JSON 输出建议的原片时段和原因。
- `script.md` 和 `review.md` 同时显示原片镜头时间码与成片旁白时间。
- `scenes.json` 记录解码得到的原片帧时间和每个动作的两张证据帧，`script.md` 显示对应的原片区间。
- 在主体局部裁图中复核跟丢、确认遮挡和同一主体重现。在采样帧支持主体连续可见时，沿同一次动作加密抽帧来核查起止边界。
- 在首个可见性不确定的间隔内加密抽帧，记录原片时间上的短时轨迹。遮挡物覆盖移动主体的预测位置时才确认遮挡。
- 动作复核裁框随已确认的主体位置移动，对过刀动作单独核查刀刃退出。沿短时轨迹复核缺失位置和前景遮挡物框。
- 前景框能解释主体框过宽时，保留仍可见的后侧部分。加密抽取过刀起点附近的原片帧，复核刀刃首次接触。
- 复核过刀起点时，优先测量刀刃与操作物轮廓的局部几何关系。
- 使用基于亮度的操作物轮廓独立复核刀刃接触和第一片分离。可用 `--cut-completion` 选择终点核查方式。
- 用 `reachreel studio --open` 打开本地浏览器剪辑面板。支持移动旁白片段、切分或删除裁剪片段、跳转镜头、实时预览字幕、单段试听和音频替换，以及撤销操作。
- 用 `reachreel edit` 修改单段旁白的文本、音色、表达方式、播放时间或增益，也可将非破坏性裁剪保存到 `cuts.json`。用 `--undo` 恢复上一次保存的快照。`reachreel resume` 支持覆盖字幕布局。
- 用 `reachreel import` 导入编辑后的脚本、字幕、配音音频、替换背景音乐、裁剪清单或 FCP7 XML 和 FCPXML 时间线。用 `reachreel export --split-narration` 按段导出旁白。
- 新增交互式自动安装与初始化脚本 `install.sh`，包含 `ReachReel` ASCII 字符图形、步骤进度条、动态加载指示、按本机内存推荐 Ollama 模型档位、自动生成初始 `config.toml` 并执行 `reachreel doctor` 自检。
- 新增 `reachreel resume <workdir>` 一键续跑命令，无需重复输入源视频路径即可自动补跑所有缺失或过期阶段；`status` 同步输出 `pending_stages` 与 `resume_command`。
- 增强 `reachreel voices`，展示各内置音色的性别与风格特征，并新增 `--preview <音色名>` 一键生成并试听样音。
- `reachreel export` 导出独立的 `bgm.wav` 与 `ambient.wav` 音轨，在 `timeline.xml` 和 `timeline.fcpxml` 中加入多音轨和镜头切点标记，并支持 `--overwrite` 和 `--json`。
- `reachreel run --help` 按任务分组。扩展 JSON 输出，并在相关命令中提供合成画质、配音最大加速倍率和混音选项。
- 新增 `reachreel status <workdir> [--json]` 命令，检查已有工作目录的各阶段状态（`ok` / `stale` / `missing`）、脚本是否手动修改、现有产物路径、QA 状态、`quality_flags` 以及下一步可执行命令。
- 为 `reachreel run` 新增 `--json` 选项，支持以纯 JSON 输出执行计划（`--dry-run --json`）或执行摘要（含 `workdir`、产物清单、QA 报告与 `next_command`），避免人类可读的 QA 表格混入标准输出。
- 新增位于 `skills/reachreel/` 的 Agent Skill 包（`SKILL.md` 及 `references/`），便于在 OpenAI Codex、Claude Code 等支持 Agent Skills 规范的 AI harness 中调用 ReachReel。

### 变更

- CLI 破坏性变更。将 `export --out` 改为 `export --output-dir`。在 `voices --preview` 和 `licenses` 中，将 `--out` 改为 `--output-file`。将 `pick --export-edit` 改为 `pick --export-for-editing`。
- CLI 破坏性变更。将 `--bgm`、`--bgm-dir`、`--bgm-fade` 和 `--no-bgm` 分别改为 `--background-music`、`--background-music-dir`、`--background-music-fade-out` 和 `--no-background-music`。混音时，将 `--bgm-volume`、`--bgm-duck-db`、`--ambient-volume` 和 `--ambient-duck-db` 分别改为 `--background-music-volume`、`--background-music-reduction`、`--original-audio-volume` 和 `--original-audio-reduction`。原有数值可以直接沿用。
- CLI 破坏性变更。在 `run`、`resume`、`edit` 和 `import` 中，将 `--no-qa` 改为 `--skip-video-check`。
- CLI 破坏性变更。将 `edit --disable` 改为 `edit --skip-segment`，将 `--enable` 改为 `--restore-segment`，将 `--clear-audio-override` 改为 `--use-generated-voiceover`，用于把该段导入的录音切回自动配音。复用 `cuts.json` 时，将 `import --cuts` 改为 `import --cut-list`。
- CLI 破坏性变更。用 `reachreel check-video` 检查成片，用 `reachreel studio --open` 打开剪辑面板，用 `reachreel prepare-post` 生成封面、备选标题和简介，分别取代 `qa`、`serve` 和 `package`。将 `run --package` 改为 `run --prepare-post`，将 `qa --strict` 和其他命令的 `--qa-strict` 统一改用 `--fail-on-warning`。旧命令和参数已移除。
- `edit` 和 `import` 默认使用任务已保存的旁白与配音语言。请移除这两条命令中的 `--language`、`--content-language` 和 `--voice-language`，用 `--ui-language` 切换终端提示语言。更新成片时，两条命令都会应用 `--cache-dir` 和 `--no-cache`。
- CLI 破坏性变更。`edit` 和 `evidence` 中的 `--cut-preview` 改为 `--cut-suggestions-file`。`edit --trim-black` 改为 `edit --trim-black-edges`，`import --segment-audio` 改为 `import --narration-segment-audio`。
- CLI 破坏性变更。用 `reachreel edit` 取代 `reachreel tune`。原来的 `--segment`、`--start`、`--speed`、`--instruct` 和 `--gain-db`，分别改用 `--narration-segment`、`--segment-start`、`--voice-speed`、`--voice-instructions` 和 `--voice-volume-db`。用 `--remove-ranges` 和 `--keep-ranges` 取代 `--cut` 和 `--keep`。
- CLI 破坏性变更。原来用 `tune --apply` 或 `import --resume` 出片的命令，现在分别用 `edit --update-video` 和 `import --update-video`。两条命令默认把修改保存到任务，加上 `--update-video` 才生成更新后的成片。用 `import --narration-audio` 取代 `import --narration`。
- CLI 破坏性变更。将 `--tts-pitch`、`--tts-volume` 改为 `--voice-pitch`、`--voice-volume`。将 `--tts-ref-audio`、`--tts-ref-text` 改为 `--voice-reference-audio`、`--voice-reference-text`。
- CLI 破坏性变更。用 `reachreel voiceover` 取代 `reachreel tts`。`run --only` 的阶段列表用 `voiceover` 取代 `tts` 或 `timeline`。用 `--voice-speed` 取代 `--tts-speed`，用 `--voice-instructions` 取代 `--tts-instruct`。
- CLI 破坏性变更。用 `--voice-engine` 取代 `--tts`。导出剪辑素材时，用 `--split-narration` 取代 `--narration-mode segments`，把旁白放成可独立移动的片段。旧命令中的 `--narration-mode track` 直接省略，默认使用整条旁白。
- CLI 破坏性变更。用 `--language zh` 或 `--language en` 一起设置界面和成片语言，配音跟随成片语言。将 `--lang` 改为 `--ui-language`，将 `--tts-language` 改为 `--voice-language`。安装脚本中的 `--lang` 和 `--content-lang` 分别改为 `--ui-language` 和 `--content-language`。
- 阶段命令的帮助只列出该命令实际使用的参数。配音参数改用 `run` 或 `voiceover`，字幕识别参数改用 `run` 或 `subtitle`。用 `--ui-language` 切换 `status` 等工具命令的终端提示语言。
- 用 `run --only check-video` 检查成片。终端阶段列表使用 `voiceover`、`check-video` 等命令名。用 `edit -s` 选中旁白段落，用 `edit -u` 或 `import -u` 更新成片。
- 切换配音语言时，若低优先级设置中的 Kokoro 音色不兼容，会改用匹配的默认音色。Studio 支持 `background` 和 `plain` 字幕样式。
- CLI 破坏性变更。用 `--video-context`、`--narration-style`、`--narration-preset`、`--narration-amount` 分别取代 `--brief`、`--style`、`--style-preset`、`--density`。
- CLI 破坏性变更。用 `--subtitle-timing speech` 或 `--subtitle-timing segments` 分别取代 `--asr mlx-whisper` 和 `--asr none`。用 `--subtitle-chars-per-line`、`--subtitle-margin-bottom`、`--subtitle-background-padding` 分别取代 `--subtitle-chars`、`--subtitle-margin-v`、`--subtitle-box-padding`。
- CLI 破坏性变更。用 `run --rebuild`、`analyze --refresh`、`scan --refresh` 取代各命令的 `--force`。用 `run --redo-scenes-and-script` 取代 `run --no-resume`。
- 字幕 CLI 破坏性变更。用 `--subtitle-mode selectable` 取代 `--no-burn`，让观众在播放器里开关字幕。选择 `always-on` 可将字幕固定在画面上。用 `--subtitle-style` 取代 `--subtitle-render`，原来的 `box` 和 `none` 分别改为 `background` 和 `plain`。
- CLI 破坏性变更。用 `scan --basic` 取代 `scan --tier0-only`，执行基础扫描。用 `export --overwrite` 取代 `export --force`，替换已有剪辑素材包。
- 成片自动命名为 `<源文件名>_narrated.mp4`，批量导出的剪辑素材自动命名为 `<序号>_<源文件名>.<格式>`。从任务或剪辑素材包的清单读取实际路径。已有任务可继续读取 `final.mp4`。
- `run`、`analyze` 和 `scan` 的破坏性变更。新建任务或索引时，用 `--work-root` 指定父目录，由命令自动命名子目录。重跑任务时，把已有工作目录直接传给 `run` 或 `analyze`。移除这三个命令的 `--out` 和 `run`、`analyze` 的旧别名 `--workdir`。脚本可从 `--json` 返回中读取 `workdir` 或 `catalog_dir`。
- `scan --in-place` 的破坏性变更。用 `--work-root` 在素材盘上的 `catalogs/<source_name>/` 保存索引。复扫前将旧版 `.reachreel/` 索引移到该路径即可保留已有标注。

### 修复

- 素材扫描遇到临时 VLM 错误后继续，保持目录命令的 JSON 输出可解析，保留精确缩略图时间和可选人工标注。主题筛选与精排使用相同字段，按需在精排前选出每组代表镜头，交接产物写到源素材树之外。
- 默认旁白只讲到短动作的一部分时，若播报窗口足够，补上已核实的结果。
- 跟踪和参与者对同一人物的称呼不一致时，按同一原片帧中的唯一匹配人物框关联姿态复核。
- 在指定工具和被操作物的位置框交叠处复核候选接触。局部图仍无法判断深度时，接触保持待核。
- 已经独立核实的下半身可见部分被画面下边缘截断时，继续使用水平轨迹复核遮挡。
- 自动裁剪建议在写稿前也会保护已观察状态的原片证据帧。
- 最终画面描述里的拿起、放下和松手须有对应的结构化证据。
- 用连续前景轨迹细化同一主体入画后的身份确认，在证据导出和裁剪中保留较晚的身份锚点。
- 复核移动主体确认遮挡前的原片帧，要求同一遮挡物提供更早起点的证据。
- 旁白描述放下物体时要求独立的放置证据。仍可描述静置在支撑面上的物体。
- Ollama 明确拒绝请求（包括模型未安装）时直接报告错误，避免重复发送同一请求。
- 裁剪首尾黑场前核对阈值附近的原片帧，保留淡入淡出。
- 短时可见性轨迹重新起步时，核对候选框与先前已确认主体的形状比例，防止用留下的扁平支撑物替代已跟丢的主体。
- 同一分窗确认一刀后，继续复核证据尚未覆盖的刀具运动区间，包括粗扫发现的候选帧。
- 生成静止片头或片尾的裁剪建议时，保护跟踪缺口和已核实的重现帧。
- 在 `analyze --json` 和 manifest 记录已耗尽重试的画面复核。保留已有证据，再次分析时重试，并跳过受影响窗口的裁剪建议。
- Ollama 断线或响应中途截断时重试。可选边界复核最终失败时，仍保留该镜头里已经确认的证据。
- 合并相近的原片抽帧请求，保留独立寻帧得到的证据画面与时间戳。
- 已确认的放置动作缺少精确起点时，仍可导出首次确认运动的证据帧。
- 自动旁白未通过证据复核时优先采用已确认的带时间事实，保留动作引用。
- 分别定位引用不同动作的独立旁白句，为每句保留证据，并在严格 QA 中标出证据区间不相交的段落。
- 片中停顿检测可容忍轻微画面噪声，同时保护小范围运动和缓慢镜头移动。
- 首尾裁剪沿用抗噪静止检测，并跨相邻分析窗口保护已确认的动作证据。
- 让有据旁白从实际引用的那一次动作开始。裁剪后重新计算落点，QA 会报告错过证据区间的旁白。
- 采纳裁剪前按原始帧时间戳核对已取整的动作和可见性证据。严格 QA 可发现旧裁剪导致旁白引用失去原片证据的问题。
- 裁剪停用全部旁白并留下空的软字幕文件时，仍可渲染视频和音频。
- 镜头分析和旁白会对不带冠词的用刀表述，以及更多明确的切丁、切碎描述核查切割证据。
- 变帧率素材按原片顺序裁剪时，拼接点按计划时间落位，并保留原声音轨的空档。
- 旁白时长紧张时采用更短的有据画面事实。没有合适句子的裁剪可续跑至严格 QA，且在没有其他音源时保留数字静音。
- 遮挡帧和重现帧仍在同一个保留片段时，裁剪才保留对应的重现旁白。
- 镜头事实和旁白描述主体重现前，先核实遮挡，再核实同一主体可见。
- 摘要和旁白采用无时间证据的主体移动表述前，复核画面位移是否随镜头产生。
- 在未确认的切割候选之后复核仍在进行的放下动作，并按原片帧核查其中的跟丢观察。
- 在合并窗口内分别分析各个镜头，并检查每个动作的证据是否跨越已检测到的硬切或叠化。
- 用相邻帧复核短闪光和连续横摇，同时保留独立跳切和短插入。
- 响度归一化偏移最后音频块时间戳时，混音和成片仍保持计划裁剪时长。
- 裁剪停用所有旁白段落后，仍可完成字幕生成、成片渲染和 QA 检查。
- 裁剪移除某个匹配的切割表述的全部已确认动作证据时，停用该句旁白，并在裁剪预览中返回受影响的原片区间。
- 按普通动作自身的可见结果复核边界，并支持单独核查已经开始的动作终点。
- 在不同局部区域交叉核对背景运动，恢复画面同时存在多种运动时的主体轨迹。
- 将跨越主体可见性中断的动作区间标记为仅供复核，并从普通动作列表中移除。
- 仅能看到一小部分主体时，短时轨迹继续使用此前可比较的主体框做位置预测。
- 用复核后的可见性轨迹校正镜头描述和自动旁白，反映跟丢、遮挡和重现。
- 复核最后一个代表样本之后的原片帧，确认固定目标何时重现。
- 确认首帧已在进行的切割并核查之后的切片分离，省略不可见的切入时间。
- 确认切入后分别核查并保存退刀和切片分离边界。
- 刀身反光变弱时沿刀身复核可见刀尖，每刀独立确认持续空隙后才标记退刀。
- 分离同一镜头中的连续过刀，逐刀记录可见的切入和退刀边界。
- 结构化结果、摘要和生成旁白仅报告经稳像复核、确认同一刀刃切入同一食材的切割。
- 镜头摘要超出可用旁白时长时，回退到较短且完整的画面事实。
- 逐帧核查可见间隙和相对主体的独立移动，定位第一片切片的分离时刻。
- 排除将撤刀或跟踪刀具关联成切割动作的候选。
- 对照镜头事实复核自动生成的旁白，拒绝超出关联镜头预计朗读时长的改写。
- 微调成片或续跑时沿用任务中明确指定的 `--no-background-music`。
- 将第三方模型日志与 JSON 输出分开。指定阶段的任务在合成并检查视频后，通过 `output` 返回成片路径。
- 统一 `ffmpeg` 与 `ffprobe` 探测逻辑（`ffmpeg_bin()` / `ffprobe_bin()`），自动复用 Homebrew keg-only 的 `ffmpeg-full/bin`，并在 `reachreel doctor` 中增加可执行修复提示与中英文列宽对齐。
- 工作目录移动或重命名后，`reachreel check-video` 可在当前工作目录中查找清单里原本用绝对路径引用的文件。源视频移走后，`script`、`voiceover` 和 `subtitle` 可使用已保存的元数据继续运行。
- 支持将 `--ui-language`、`--verbose`、`--cache-dir` 和 `--no-cache` 等全局选项放在子命令前后，离线运行时优先加载本地缓存的 Hugging Face 模型，为 `licenses` 和 `check-video` 检查工作目录，并移除 `--review-script` 估算阶段容易引起误解的加速日志。

## [0.5.0] - 2026-11-27

### 新增

- 审稿预览展示关联镜头证据，并标出缺少证据的段落。配音后的审校结果会标出实测时长超出镜头预算的段落。
- `reachreel export` 一键生成剪辑素材包，支持 H.264 MP4 或 ProRes 422 MOV，并附带独立旁白、SRT 字幕、可选的混音，以及供 Premiere Pro、DaVinci Resolve 和 Final Cut Pro 导入的 XML 时间线。
- 新增说话风格预设 `style_preset` / `--style-preset`（`oral`、`casual`、`literary`、`documentary`、`commentary`，默认 `oral` 真人口语）、自定义风格覆盖 `style` / `--style`，以及口语润色开关 `script_oral_polish` / `--oral-polish` / `--no-oral-polish`，配合更具体口语化的 VLM 看片提示词（`vf-vlm-3`）减少字幕与台词的书面腔。
- 基于 `mlx-audio` 接入 `Qwen3TTSEngine`（`tts_engine = "qwen3"` / `--tts qwen3`），支持 `CustomVoice` 预设音色（`Serena`、`Vivian`、`Uncle_Fu`、`Dylan`、`Eric`、`Ryan`、`Aiden`）加自然语言 `tts_instruct` 控制、`VoiceDesign` 音色设计，以及 `Base` 模型零样本声音克隆（`tts_ref_audio` / `tts_ref_text`）。
- 支持完整的声音与声学参数配置：支持配置文件 `[tts]` 表或顶级 `tts_*` 键、CLI 参数（`--qwen3-model`、`--tts-speed`、`--tts-instruct`、`--tts-ref-audio`、`--tts-ref-text`、`--tts-temperature`、`--tts-top-p`、`--tts-top-k`、`--tts-repetition-penalty`、`--tts-seed`、`--tts-chunk-pause`、`--tts-pitch`、`--tts-volume`）、`script.json` 片段级 `voice`/`instruct`/`speed` 覆盖，以及 Kokoro 逗号混音与 `reachreel voices` 命令。

### 修复

- 分阶段运行会保存工作目录，回显最后一个所选阶段的产物。`analyze` 也会留下可接续的工作目录。阶段命令会报告缺少或过时的前置产物，并提示生成方法。
- 显式配置、环境变量和命令行参数优先于工作目录中保存的设置。写稿输入改变时，正常续跑会重新生成带生成记录且未被编辑的草稿，并保留已编辑的草稿。
- VLM 在续跑时重试失败镜头。`--force` 会跳过 VLM 和 TTS 的工作目录缓存与共享缓存读取。
- 两种渲染命令走同一条流水线，并默认保留保存的字幕模式。
- 成片输入变化后，QA 会拒绝旧成片。渲染和导出会检查原片与镜头时间轴是否变化。编码失败时会保留上一版成片和 QA 结果。
- Ollama URL 写入清单前会移除凭据、查询参数和片段。
- 更换 BGM 目录后，重做混音会重新选曲。独立写稿会用变更后的 VLM 设置重新分析镜头。
- TTS 缓存以原子方式发布 WAV，缓存音频损坏或截断时会重新合成。
- 剪辑导出转换帧率时会保留画面时长。不支持的帧率会报错，并提示通过 `export --fps` 覆盖。

## [0.4.0] - 2026-11-23

### 新增

- 支持英文旁白、英文配音与英文字幕（`en-US` 与 `en-GB` 在 `src/reachreel/languages.py` 中升级为 `supported`）。运行 `reachreel run video.mp4 --content-language en`（或 `--tts-language en-GB`）时会自动解析整套英文配置：口播估算语速（`14.5` 字符/秒）、默认 Kokoro 音色（`af_heart` / `bf_emma`）、默认 macOS `say` 音色（`Samantha` / `Daniel`）、Whisper `en` 提示、字幕行宽（`42` 字符）、拉丁字体（`Helvetica Neue`）以及软字幕轨元数据（`language=eng`）。
- 在 `pyproject.toml` 新增无 torch 的可选依赖 `tts-en`（`spacy`、`num2words`、`espeakng-loader`、`phonemizer-fork`），与 `mlx-audio` 非 transformer 的 `KokoroPipeline`（`trf=False` + `en_core_web_sm` + `EspeakFallback`）一致；同时提供中文语言组 `tts-zh`。
- `_split_for_tts` 适配英文切段（按句末/从句标点与空格切分，单段上限 250 字符，不再在 70 字符处腰斩单词），`media/subtitles.py` 支持按英文句读切分与双行均衡换行。
- `reachreel doctor` 支持 `--content-language`、`--tts-language`、`--voice` 与 `--tts`，会校验音色与语言是否一致，并按目标语言检查 G2P 依赖（含 `en_core_web_sm`）及给出可执行安装命令。
- 按 `docs/zh-CN/LANGUAGES.md` 第 6 节完成 `en-US` 与 `en-GB` 验证：Whisper 回环 CER 为 0.00%（`af_heart`、`am_michael`、`bf_emma`）和 0.51%（`bm_george`），尼亚加拉瀑布 1080p 英文全流程实跑 QA 20/20 通过（`pass=20 warn=0 fail=0`）。
- 新增中英双语 MkDocs Material 文档站（`mkdocs.yml`、`scripts/mkdocs_hooks.py`、`pyproject.toml` 中的 `docs` extra），默认英文在站点根路径、简体中文在 `/zh-CN/`，并通过 `.github/workflows/docs.yml` 在构建时从 `README.md` / `README.zh-CN.md` 复制生成 `index.md`、以严格模式构建并部署到 GitHub Pages。
- `[tool.apdev] pypi_repository = "reachreel"` 让 `apdev release` 使用 `~/.pypirc` 的 `[reachreel]` 段：本项目走自己的 PyPI 账号，其他仓库继续用默认段。需要 `apdev >= 0.2.6`；DEVELOPMENT 里写清了优先级、首次上传决定归属，以及 `TWINE_REPOSITORY` 兜底方式。

### 变更

- `speech_chars_per_second`、`voice`、`say_voice`、`subtitle_max_chars` 与 `subtitle_font` 在 `Settings` 和 `config.example.toml` 中的默认值改为 `0` / 空字符串，表示「跟随解析后的语言档案」（中文默认仍解析为 `3.9`、`zf_xiaoxiao`、`Tingting`、`18`、`PingFang SC`，显式配置始终优先）。
- PyPI 元数据的作者更新为 `reachpub`，文档链接指向双语文档站。
- `dev` extra 将最低依赖版本提高到 `apdev[dev]>=0.2.8`。

### 修复

- CLI 从已安装包的元数据读取版本号。

## [0.3.0] - 2026-11-22

### 新增

- 新增 `src/reachreel/languages.py`：按 `docs/en/LANGUAGES.md` 建立的唯一语言档案登记表，把 BCP 47 标签映射到各语言的默认值（语速、字幕行字数、字体、引擎代码、依赖 extra）。Kokoro 的 `a`/`b`/`z` 等引擎代码只存在于这里。
- 新增 `tts_language`（BCP 47，`--tts-language`）与音色/语言护栏：不支持的语言标签、或音色语言与解析结果不一致时直接报错并列出已验证标签，而不是产出一段「能过 QA 但语言错了」的配音。`reachreel doctor` 会打印解析后的 `content` / `tts` / `asr` 三个维度与引擎代码。
- `doctor` 报告解析后的 TTS 语言，并把计划中的语言标为缺失。
- `docs/en/LANGUAGES.md` 与中文版定义了语言与音色规范：只使用 BCP 47 标签、四个独立的语言维度、唯一的语言档案登记表、引擎能力契约、按语言的依赖 extra，以及声明某语言「支持」前必须通过的验证门槛。目前只有 `zh-CN` 配音通过该门槛。
- `render` 在 `output_height = 0` 且素材短边大于 1080 时给出警告：这种跑法会静默保持 4K，文件明显变大，字幕在画面上也偏小。该问题由 Niagara 4K 素材的完整实跑发现。
- VLM 阶段的代表帧去重：每帧降采样成 16×16 灰度缩略图，与上一张保留帧区别过小就丢弃。新增配置 `vlm_frame_dedup`（默认 `4.0`，`0` 关闭）与 `--vlm-dedup`；静态长镜头现在只送 1 张而不是 3 张，阈值也计入 VLM 缓存 key。
- CI 把「Python 源码无 CJK」检查拆成独立步骤，违规时直接给出文件与行号，而不是埋在完整测试输出里。
- 新增提交信息校验：`scripts/check_commit_messages.py` 通过 `commit-message` pre-commit hook 与 CI 两条路径执行，检查 push 或 PR 新增的每个提交。
- 新增 `.pre-commit-config.yaml`，把 CI 的约定检查镜像到本地（`apdev check-imports`、`apdev check-chars`、`ruff`、提交信息），用 `pre-commit install` 安装；旧的 `.githooks` 目录已移除，用过它的 clone 需要执行一次 `git config --unset core.hooksPath`。
- 新增 `scripts/check_changelog.py`，在 CI 中校验 `CHANGELOG.md` 与 `CHANGELOG.zh-CN.md` 的结构一致性：版本标题、章节顺序、标题所用语言。某章节在一侧为空会失败；每章节条目数只作提示（一条长英文条目可以合法地拆成两条中文），`--strict` 才升级为错误。它当场发现了 0.1.0 里未翻译的 `### Added` / `### Known limitations`，现已改为中文。
- 开发工具改为 `apdev`（`apdev[dev]>=0.2.5`，APCore 系列共用工具包），通过 `dev` extra 与 `[tool.apdev]` 接入。`apdev check-chars` 配 `scripts/apdev_charset.json` 取代原来的 CJK 扫描：放行全角标点、汉字仍然非法；`apdev check-imports` 守护依赖方向无环。
- 新增 `scripts/check_config_docs.py`：每个 `Settings` 字段都必须出现在 `config.example.toml` 并在两份 `CONFIGURATION.md` 中有文档；未知键报错，默认值漂移只警告（`--strict` 才失败）。它第一次运行就发现 18 个 `[qa]` 阈值在 `config.example.toml` 里缺失，现已补齐。
- `ci.yml` 拆成 `checks`（`ubuntu-latest`：提交信息、变更记录一致性、Python 源码无 CJK）与 macOS `test` 两个 job：提交信息写错会在几秒内失败，而不是等 macOS runner 分配；单元测试矩阵也不再重复跑这些检查。
- 混音 filter graph 单元测试：`mix_filter_graph()` 抽成纯函数构造侧链图，覆盖仅旁白、仅环境音、仅 BGM、双路侧链、环境音音量为 0、压低比上下限。
- `tests/integration/test_scenes.py`：只依赖 FFmpeg 的 fixture，三色片段带 2s / 4s 已知切点用于 `detect_scenes`，另有无音轨 / 单声道 / 5.1 片段断言 `probe_video` 的声道数，以及 90° / 180° / 270° 片段断言编码尺寸与显示尺寸。
- `tests/integration/test_timeline.py`：覆盖真实 WAV 上的旁白 `atempo` 适配，以及本来就能放下的时间轴不被改动。
- `tests/integration/test_smoke.py::OnlyReuseTest`：用产物哈希断言 `run --only tts`、`--only mix,render`、`--only qa` 都不会重跑前面的阶段。
- 时间轴边界单元测试：空列表、无场景、未知场景 id、旁白超长告警、以及片段短于 `tail_padding` 的情况。

- 补打 `v0.1.0`（`b8a60ae`）与 `v0.2.0`（`c9c3652`）两个 tag，并各建一个 GitHub release，附上从对应提交构建的 wheel 与 sdist。两者都标注为 retroactive，因为当时既没打 tag 也没对外发布过。
- `pyproject.toml` 补齐 PyPI 页面所需元数据：`Project-URL`（主页、仓库、文档、变更记录、Issues）、11 条 Trove 分类、关键词与作者。`twine check` 对 wheel 与 sdist 均通过；许可证按 PEP 639 渲染（`License-Expression: Apache-2.0` 与 `License-File: LICENSE`/`NOTICE`），构建元数据版本为 2.5。

### 变更

- `asr_language` 默认改为空，含义是「跟随 `content_language` 的主语言子标签」；中文内容仍解析为 `zh`，所以对已验证的链路没有行为变化。
- 硬字幕默认改为白字 + 黑描边 + 轻微阴影（`BorderStyle=1`，`subtitle_render = "outline"`），不再使用遮住大片画面的半透明黑底色块。描边宽度约为 `subtitle_size` 的 6%，可用 `subtitle_outline` / `--subtitle-outline` 覆盖。
- `subtitle_render = "box"`（或 `--subtitle-render box`）可恢复旧观感，其内边距现在可用 `subtitle_box_padding` / `--subtitle-box-padding` 调整；`subtitle_render = "none"` 输出纯白字、无描边无阴影。已在 `render_settings` 中记录过的旧工作目录沿用原模式。
- 支持平台收窄为 Apple Silicon 上的 macOS 14+；不支持 Intel macOS，CI 固定使用当前 arm64 标签。
- `reachreel doctor` 增加主机架构检查：非 Apple Silicon 机器上的 `平台` 一项会直接判失败，而不是默默跑出很慢的结果。
- 最低 Python 版本提高到 3.11（`mlx-audio` 的硬性要求），并移除 `tomli` 回退；Python 3.10 已无法安装本包。

### 修复

- CI 改用 `macos-15`：`macos-14` 标签已下线，排队任务会报错 “The configuration 'macos-14-arm64-us-xl' is not supported”。
- `render --crf` 之前只是被解析、从未生效；现在和 `--height` / `--fps` 一样写入 `Settings.crf`，并有测试断言 manifest 的 `render_settings` 会被复用、同时 CLI 参数优先。
- `dev` extra 里其实没有列 `pre-commit`，但 `.pre-commit-config.yaml` 和文档都告诉贡献者 `uv pip install -e '.[dev]'` 会带上它。现已重新加入（`pre-commit>=3.5`）。

## [0.2.0] - 2026-11-22

### 新增

- CI 工作流（`.github/workflows/ci.yml`）：在 macOS 上对 Python 3.10 和 3.12 运行 Ruff、单元测试和 `uv build`。
- 可选的集成 smoke 测试（`tests/integration/test_smoke.py`）：通过真实 CLI 用 macOS `say` 覆盖 `tts -> subtitle -> mix -> render -> qa`。
- 为 Python 3.10 增加 `tomli` 回退，用于读取 TOML 语言目录和配置。
- `manifest.json` 新增 `quality_flags`，记录不中断流程的降级（VLM 场景失败、TTS 段失败、ASR 回退、QA 警告）。
- TTS 单段重试与失败隔离；单段失败会跳过，全部失败才明确报错中断。
- VLM 和 Whisper 调用增加退避重试。
- 可选的 `inputs/bgm/manifest.json` 曲目目录；`manifest.json` 记录 `bgm_metadata`，`reachreel licenses <workdir>` 导出 `licenses.md`。
- `VideoInfo` 在显示宽高之外新增 `coded_width` / `coded_height`。
- 可选的平台缓存目录共享缓存：VLM 按视频指纹复用、TTS 按内容复用，并提供 `reachreel cache info` / `cache clean`。
- 全局 `--cache-dir` / `--no-cache` 参数。
- `subtitle_preset` 平台安全区（`douyin` / `reels` / `shorts` / `landscape`）。
- `reachreel doctor --json`，输出机器可读的环境检查结果。
- 集成 smoke 改为在中文/空格路径下运行，混入 BGM，并烧录字幕。
- `run --review-script` 在脚本阶段停下并输出 `script.md` 供人工确认。
- 两遍 `loudnorm`（`two_pass_loudnorm`，失败回退单遍）与 BGM 结尾淡出（`bgm_fade_seconds` / `--bgm-fade`）。
- 字幕切分不再拆断英文单词；时间分配在句末/逗号后加入停顿加成。

### 变更

- 项目许可证由 MIT 改为 Apache-2.0；补充完整许可证文本和 `NOTICE` 文件。
- 对带旋转的素材，`--height` 在文档和日志中统一为显示高度。
- 每行字数和行数成为硬约束；QA 文本比对会忽略空白差异。
- 混音默认先测量再线性归一，会多一次纯音频处理。
- 共享缓存默认改用平台缓存目录（macOS 为 `~/Library/Caches/reachreel`，通过 `platformdirs`）；新目录不存在时继续复用旧 `~/.cache/reachreel`。

### 修复

- `docs/en/DEVELOPMENT.md` 和 `docs/zh-CN/DEVELOPMENT.md` 的测试路径已改为与 `tests/unit/` 目录一致。
- 复用 `scenes.json` 时不再保留过期的视频元数据；旋转和编码尺寸会用最新探测结果刷新。

### 验证

- `output/ski`（1080x1920，82s）：复用已有缓存完整跑一遍，墙钟 41s；QA 20/20 通过。
- `output/niagara`（1920x1080，93s）：复用已有缓存完整跑一遍，墙钟 56s；QA 20/20 通过。
- `--review-script` 在 ski 工作目录生成 `script.md`，未重跑 VLM 或 TTS。

## [0.1.0] - 2026-11-22

### 新增

- 本地视频解说流水线：
  - FFmpeg 镜头检测、抽帧；
  - Ollama `qwen3-vl` 画面理解；
  - Ollama `qwen3` 写旁白，按语言加载 prompt pack；
  - Kokoro-82M / MLX 中文配音，保留 macOS `say` 兜底；
  - `mlx-whisper` 语音边界 + 原稿字幕，输出 SRT/ASS；
  - BGM / 原声 / 旁白侧链闪避；
  - `ffmpeg-full` + libass 硬字幕；
  - H.264/AAC 成片。
- CLI：`run`、`analyze`、`script`、`tts`、`subtitle`、`mix`、`render`、`qa`、`doctor`。
- 场景、VLM、脚本、TTS 缓存可恢复；`manifest.json` 记录设置、产物与 QA。
- QA 闸门：流、时长、响度/真峰值、削波、黑帧/冻结帧、字幕布局/超框、旁白对齐。
- 双语 CLI/UI：`--lang en|zh-CN` 与 `REACHREEL_LANG`。
- 成片语言独立：`--content-language zh|en` 与 `REACHREEL_CONTENT_LANGUAGE`。
- 语言 prompt 包位于 `src/reachreel/prompts/{zh,en}`。
- 本地输入根目录 `inputs/`（被 Git 忽略）：`inputs/bgm/` 放背景音乐；`inputs/fonts/` 与 `inputs/models/` 为未来预留。
- 双语文档：`README.md` / `README.zh-CN.md`，以及 `docs/en/` 与 `docs/zh-CN/`。
- `src/` 包结构：`cli`、`core`、`domain`、`engines`、`generation`、`i18n`、`locales`、`media`、`pipeline`、`prompts`。

### 已知限制

- 仅支持 Apple Silicon macOS；TTS 依赖 MLX。
- VLM 逐镜头看关键帧，不是完整视频理解。
- 字幕是段级/行级时间戳，不是逐字卡拉 OK。
- BGM 随机选择，不按情绪匹配。
- 尚无 GUI、批量队列与发布集成。
