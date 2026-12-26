[English](../en/ROADMAP.md) | **简体中文**

# 路线图

本文回答两个问题：

1. 现在这个版本已经能做什么；
2. 后面还需要补什么，按什么优先级。

> 桌面面板、跨平台与引擎抽象的完整设计见 [桌面版与多前端架构](DESKTOP_ARCHITECTURE.md)。本文只记录优先级与验收标准。
> 代码英文、界面 i18n 与成片多语言的策略见 [多语言与本地化](LOCALIZATION.md)。

---

## 0. 当前状态

当前优先目标是让用户在 [Studio](DESKTOP_ARCHITECTURE.md) 里独立完成第一条视频。CLI 保留自动化入口，两个客户端共用[能力运行时](CAPABILITY_RUNTIME.md)。

已经能稳定跑通：

- 本地镜头检测 + 抽帧；
- Ollama VLM 逐镜头画面理解；
- 本地 LLM 写中文和英文旁白；
- Kokoro 和 Qwen3-TTS 中文、英文配音；
- mlx-whisper 语音边界 + 原稿字幕；
- BGM / 原声 / 旁白侧链闪避；
- 硬字幕 / 软字幕；
- 横屏 1080p、竖屏 1080×1920；
- 缓存复用、manifest、基础 doctor、单元测试；
- 阶段级命令：`script` / `voiceover` / `subtitle` / `mix` / `render` / `check-video`；
- QA 闸门：流/时长/响度/真峰值/削波/黑帧/冻结帧（静态长镜头已调优）/字幕像素超框/旁白与字幕逐句偏差/旁白速度；阈值可配置。

已在两条真实素材上验证：

- 82s 室内滑雪竖屏；
- 93s 尼亚加拉瀑布横屏 4K 输入 → 1080p 输出。

---

## 0.1 最近完成

- **P0-2 阶段级命令（已完成）**。`make --only analyze,script` 保存工作目录并回显 `script.json`，随后可用独立的 `voiceover` 命令接续。显式配置字段和命令行参数可以覆盖保存的设置。
- **P0-5 QA 闸门（已完成）**：`reachreel check-video`，输出 `qa.json`；`make` 默认自动执行；`--fail-on-warning` 警告也失败。新增字幕像素超框、旁白/字幕逐句偏差、`astats` 削波检查、`[qa]` 阈值配置、静态长镜头冻结误报调优。
- **字幕布局（已完成）**：硬字幕改为 `subtitles.ass`，`PlayRes` 等于输出分辨率，`subtitle_size` / 边距按真实像素；竖屏超框问题已修复。
- **P0-1 旋转元数据（已完成）**：显示/编码宽高分离，并补齐旋转测试。
- **P0-3 重试与 quality flags（已完成）**：VLM/LLM/TTS/Whisper 重试或回退，降级写入 `manifest.quality_flags`。
- **P0-8 BGM 元数据（已完成）**：`inputs/bgm/manifest.json`、`manifest.bgm_metadata`、`reachreel licenses`。
- **P0-4 字幕安全区（已完成）**：平台预设、标点/单词断句、按停顿加权的时间分配、硬性行数/字数约束。
- **P0-7 跨工作目录缓存（已完成）**。VLM 在续跑时重试失败的镜头，`make --rebuild` / `analyze --refresh` 跳过本地及共享缓存的读取。TTS 按内容缓存成功合成的音频。
- **P0-9 macOS 部分（已完成）**：UTF-8 子进程、`platformdirs` 缓存、`doctor --format json`、中文/空格路径集成 smoke。
- **P1-3 人工确认闸门（已完成）**：`--review-script` 生成 `script.md` 并在 TTS 前停下。
- **P1-4 音频（已完成）**：两遍 `loudnorm`（失败回退单遍）和 BGM 结尾淡出。
- 旋转/竖屏显示分辨率修正。
- `render` 复用 `manifest.render_settings`。

---

## P0：正确性与可用性（下一步优先）

这些不解决，功能越多越容易出问题。

### P0-11 Studio 多场景创作与 CLI 功能覆盖（进行中）

当前 42 条命令包括启动 Studio 的命令，其余 41 条均有对应的图形操作，部分高级参数仍需 CLI。默认用 AI 创作，也可随时切换编辑工作台继续对话和手动调整。逐项进度见[功能对照与交互设计](DESKTOP_ARCHITECTURE.md#13-cli-与-studio-功能对照)。

1. **已落地的基础工作流**。单片导入、可选审稿、本机对话改稿和调整字幕与音量、取消与续做、预览与保存 MP4。文件夹可逐条分析、筛选摘要、勾选出片、恢复历史批次。单片与批量草稿分开，提供项目搜索、音色选择与授权录音建档、环境检查与重查。
2. **素材库选片与合剪已接入 Studio**。可在两种布局中选择文件夹、扫描本机副本、识别重复镜头、按主题和质量筛选。用本机对话调整筛选和制作方案，手动改选、排序、预览分组后确认逐条制作、连续镜头合并或合成一条。下一步验证大素材库性能、提升多轮指令准确率并完善故障引导。新手测试目标为十人至少八人独立完成，环境就绪后一分钟内发起制作。
3. **第三阶段已接入主要制作和交付操作**。两种布局共用项目对话与「制作工具」。可单独分析、写稿、配音、对齐字幕、混音、渲染和质检，微调字幕、声音与输出。可设计和管理音色，对比并确认剪辑建议，下载配乐授权清单、封面与发布文案。后续补齐逐帧证据和交接选项，在真实项目验证多轮修改、不同语音模型和出片质量。
4. **第四阶段已接入设置和高级工具**。工作区对话与手动面板共用全局设置、模型选择、Ollama 下载、缓存预览与清理、单片和批量执行计划、公开能力查询与输入校验。项目支持翻译并下载独立 SRT。后续验证大模型下载中断恢复、更多平台的编辑器交接及桌面壳服务管理。
5. **第五阶段已接入对话追问、首次引导与任务恢复**。未保存的建议可以继续改，切换视频后可找回本页的对话。任务中心集中查看排队、待审与异常项目，可确认恢复多条制作，保留选片和审稿停点。支持 YouTube 字幕分离。实拍验收中，17 秒摆锤和 18.43 秒焊接素材的画面分析分别用时约 17 分 50 秒和 29 分 11 秒。摆锤旁白需手动导入，焊接旁白有重复。下一步改进空稿恢复、旁白质量与分析耗时，用更多题材检验追问准确率、长队列响应和中断恢复，并邀请新手独立完成任务。
6. **后续探索无原片创作**。评估可选的文生视频和图生视频服务。先试生成一个镜头，确认后再生成整组，复用现有合剪、配音和质检。当前未提供生成入口，不自研视频生成模型。

**工作台布局**

后续功能统一遵循[页面布局与操作规范](DESKTOP_ARCHITECTURE.md#studio-ui-rules)，新增入口、弹窗例外和验收证据纳入代码评审。

- **P0 已实现**。AI 创作以输入框起步，添加素材后展示预览，制作进度进入对话区，任务列表按需展开。编辑工作台保留可调节右栏。切换时保留播放位置、选择、待确认建议、草稿和运行中的任务。下一步验证新手首片完成率，改善模型未返回可用旁白时的恢复体验。
- **P1 进行中**。13 个制作步骤已接入左侧「制作」面板，可转到对应微调页。「素材」面板提供导入新视频和导入当前项目编辑文件的入口，文件选择使用本地化控件。素材库默认展示全部片段。手选和 AI 选片共用底部缩略图条，支持拖动排序、两端裁切、删除中段和撤销。编辑工作台区分画面分析和视频片段，支持时间轴缩放。智能选片展示匹配数量和入选原因。音色档案、克隆、设计和双参考试听已整合。已接入选片 JSON、精确切点、无旁白合剪及原片镜头证据导出。后续完善模型重排和剪辑交接。
- **P2 进行中**。全局设置、模型、缓存、执行计划和能力检查使用独立工作区，设置对话和状态放在右栏。桌面版已提供启动检查，后续完善浏览器版诊断和引导。

**AI 创作验收**。风景、焊接、物理实验三条短片的最终留空测试均首轮通过并出片，各通过 20 项质检。复用历史镜头证据的写稿对照从 0/3 提升到 2/3。已验证按项目开启多轮自动编辑和断线重试。新增整片旅行和单摆实验验收，分别保留 6 段和 5 段。已验证对话连续出片及一次修改旁白和字幕字号。全片大纲、长片概览与改写双重复核已接入。10 分钟教学片和 15 分钟纪实片分别保留 10 段和 12 段。下一步验证 20 至 30 分钟原片，改进解说密度、跨段衔接与实验细节核实。见[浏览器验收](DESKTOP_ARCHITECTURE.md#p0-浏览器验收)。

**macOS 桌面测试版。** Apple 芯片版 DMG 包含原生窗口、Python 和 FFmpeg。首次启动可检查本机模型、下载缺少的模型、选择轻量组合、使用系统配音或直接合剪。在 macOS 15.8.3 上用安装后的应用处理 17 秒 Niagara 实拍素材。首次生成的旁白为空，第二版在界面补写旁白后完成配音和字幕，20 项质检全部通过，另存的 MP4 与项目成片逐字节一致。另在 Ollama 不可达时完成本地合剪。下一步验证无预装模型的干净设备、下载恢复、新手独立操作、发布签名和公证。

### P0-1 旋转/竖屏元数据（已完成）

- `probe_video` 记录 `coded_width`/`coded_height` 和交换后的显示 `width`/`height`；`manifest.json` 同时保存两者。
- `--height` 在文档和日志中统一为显示高度。
- 测试覆盖 0°/90°/180°/270°/-90° 和方形画面。

**验收**：竖屏 iPhone 素材日志显示 1080×1920，输出 1080×1920，`manifest` 一致。已通过。

### P0-2 阶段级命令（已完成）

```bash
reachreel script      output/xxx
reachreel voiceover   output/xxx
reachreel subtitle    output/xxx
reachreel mix         output/xxx
reachreel render      output/xxx
reachreel check-video output/xxx

reachreel make output/xxx --only analyze,script
reachreel plan output/xxx --only analyze,script
```

`--only` 接受 `probe`、`analyze`、`script`、`voiceover`、`subtitle`、`mix`、`render` 和 `check-video`。`analyze` 覆盖整个分析过程：整片分析加逐镜头分析。选中的阶段按流水线顺序执行，缺少输入时会提示补跑命令。`plan` 只读取探测信息和缓存状态，不调用模型或写入文件。

**验收**：改文案不必重跑 VLM；改字幕不必重跑 TTS；每步可单独重试。已通过。

### P0-3 错误处理与重试（已完成）

- Ollama VLM/LLM 调用带退避重试；`quality_flags` 记录 `vlm.scene_failed`、`vlm.no_frames`、`vlm.unparsed`。
- TTS 每段重试并隔离失败（`tts.segment_failed`）；只有全部段失败才中断该阶段。
- Whisper 重试一次，仍失败则回退到 TTS 时间轴（`asr.fallback`）。
- FFmpeg 失败时保留完整命令和 stderr 尾部。

**验收**：断网/Ollama 挂掉/模型不存在时，报错能直接指出“哪一步、哪个文件、怎么修”。已通过。

### P0-4 字幕安全区与断句（已完成）

- `subtitle_preset` 支持 `douyin` / `reels` / `shorts` / `landscape`；预设同时作用于 ASS 输出和 QA，并覆盖手动边距。
- 中文优先按标点切分；空格语言按整词打包，不再把单词拆开。
- 字幕时长按“字数 + 句末/逗号停顿加成”加权。
- `subtitle_max_chars` 和 `subtitle_max_lines` 是硬约束。
- 旧工作目录字幕样式迁移说明在 CONFIGURATION 中。

**验收**：随机抽 20 条字幕，无丢字、无超框、无半句断开。已由单元测试和集成 smoke 覆盖。

### P0-5 QA 闸门（已完成）

已实现：

- 成片/流/时长/音视频同步；
- 综合响度、真峰值；
- `astats` 峰值 / 满幅样本占比 / Flat factor 削波检查；
- 黑帧、冻结帧；冻结帧会对比源片运动量，静态长镜头不再误报；
- 字幕条数、每行字数、行数、时间、重叠、边界、单条时长；
- 字幕实际渲染超框检测：按真实 libass 样式渲染到黑底，用 `bbox` 测像素边距；
- 旁白与字幕逐句文本/时间偏差；
- 旁白速度、旁白结束位置；
- BGM 文件、硬/软字幕模式；
- 输出 `qa.json`；`make` 默认执行；`check-video --fail-on-warning` 警告也失败；
- 阈值通过 `[qa]` 配置；`check-video --config` 可覆盖；`qa.json` 记录实际阈值。

**验收**：好片返回 0，坏片能定位到具体检查项；阈值调参不再改代码。

### P0-6 测试与 CI（已完成）

- 场景检测 fixture：`tests/integration/test_scenes.py` 用三色片段造出 2s / 4s 的已知切点，断言切点边界、`min_len` 合并和 `max_len` 切分；
- 字幕不丢字 property test；
- 时间轴边界测试：空列表、无场景、未知场景 id、旁白超长只告警不抛异常、片段短于 `tail_padding`、以及不需要加速的情况；真实 `atempo` 改名与时长缩短由 `tests/integration/test_timeline.py` 覆盖；
- 混音 filter graph 单元测试：`mix_filter_graph()` 抽成纯字符串拼接，覆盖仅旁白、仅环境音、仅 BGM、双路侧链、环境音音量为 0、压低比上下限；
- `render` 复用 manifest 设置：覆盖 `_workdir_context` 的合并顺序，并断言 CLI 参数仍然优先；
- 阶段命令 smoke test：smoke 链路在中文/空格路径上分步跑 `voiceover` / `subtitle` / `mix` / `render` / `check-video` / `licenses`；
- QA SRT 解析/退出码测试，以及 QA 阈值、astats 解析、字幕边距、逐句对齐、`--only` 解析测试；
- `make --only` 复用测试（`tests/integration/test_smoke.py::OnlyReuseTest`）对比只运行 `voiceover`、`mix,render` 或 `check-video` 前后的 `scenes.json`、`narration.wav` 和 `subtitles.srt` 哈希。
- 无音轨 / 单声道 / 5.1 的探测层（`probe_video` 报 0 / 1 / 6 声道）与旋转端到端（用 `-display_rotation` 写入 90° / 180° / 270°，断言编码尺寸与显示尺寸）；
- GitHub Actions 在 macOS 上执行 lint、单元测试和无需模型的集成测试，覆盖续跑、镜头、时间轴和剪辑导出。

**验收**。PR 检查包括 lint、单元测试及选定的媒体集成测试。本地设置 `REACHREEL_INTEGRATION=1` 可执行完整集成测试。

### P0-7 缓存键与跨工作目录复用（已完成）

- VLM 共享缓存用视频指纹、分析设置和镜头帧内容识别可复用的结果。
- TTS 音频按文本和生效的合成设置复用。
- 可选共享根目录默认使用平台缓存目录，可用 `cache_dir` 覆盖。
- 工作目录缓存仍是主要可见产物，共享缓存会合并进去。
- `reachreel cache info` / `cache clean --yes` 用于查看和清理。

### P0-8 BGM 元数据（已完成）

- `inputs/bgm/manifest.json` 保存曲名、作者、来源 URL、许可证、时长和情绪标签。
- `mix` 把匹配记录写入 `manifest.json` 的 `bgm_metadata`。
- `reachreel licenses <workdir>` 生成发布前复核用的 `licenses.md`。

### P0-9 跨平台正确性（macOS 部分已完成；Windows 待做）

详见 [DESKTOP_ARCHITECTURE.md §9](DESKTOP_ARCHITECTURE.md)。

macOS 已完成：

- `util.run` 子进程使用 UTF-8 + replacement；
- 共享缓存改用 `platformdirs`（`~/Library/Caches/reachreel`），并兼容旧目录；
- `doctor --format json` 输出可用性矩阵；
- 集成 smoke 在中文/空格路径下跑通并烧录字幕。

Windows/桌面端待做：

- 桌面安装包（`.app` / `.exe`）中的工作区定位；
- 拆 extras（`accel-mlx` / `cpu` / `gui`）；
- 内置子集化中文字体 + `fontsdir`；
- FFmpeg 探测优先使用应用自带二进制；
- 用跨平台 TTS/ASR 替换 MLX（P2-1）。

**验收**：非 ASCII 文件名与含空格路径在三个平台都能跑到 `<source_stem>_narrated.mp4`。macOS 已通过；Windows 等 P2-1。

### P0-10 代码语言与字符串外置

详见 [LOCALIZATION.md](LOCALIZATION.md)。

- 代码注释/日志/CLI/错误已英文化；Python 源码 0 CJK，中文仅在 `prompts/` 与 `locales/`，可开 CI 的 CJK lint；
- `i18n.py` + `locales/{en,zh-CN}.toml`；用户可见字符串外置为 `t()`；
- 事件/错误改为「code + params + 当前语言 msg」，使 CLI 与面板语言可不同；
- 文档双语已落地：README、CHANGELOG、用户文档、工程文档全部中英两份；用户文档中文权威，工程文档英文权威。

详见 [LOCALIZATION.md §4](LOCALIZATION.md)（分流表 / 迁移步骤 / banner / 同步规则 / CI / 工作量）。

**验收**：`--ui-language en` 与 `--ui-language zh-CN` 下 `doctor` / 错误提示 / 面板文案各自正确；两份 catalog key 一致。

---

## P1：质量提升（决定成片好不好看）

### P1-8 macOS 桌面分发

优先在 Apple 芯片 Mac 上用 Tauri 复用 Studio。用干净系统验证签名公证安装包、模型体积和空间提示、断点续装、后台制作与升级保留项目。随后整合文件夹制作、预设和模型管理，再扩展到 Windows。

### P1-1 TTS 升级

- 已完成 Qwen3-TTS 接入，包含 `CustomVoice`、`VoiceDesign`，以及使用授权参考音频克隆声音的选项。
- 已完成 `script.json` 逐段 `voice`、`instruct` 和 `speed` 控制。
- 接入 IndexTTS2 和 Ming-3.0 TTS。
- 音色试听/选择；
- 多音字/专有名词发音词典；
- 句尾停顿更自然；

**目标**：中文自然度明显超过 Kokoro，达到可直接用于成片的自然度。

### P1-2 VLM 看片升级

[视频分析与裁剪开发文档](VIDEO_ANALYSIS_AND_CUTTING.md)记录现有实现、候选审校规则和验收顺序。

- 已完成：代表帧去重——VLM 调用前丢弃近似关键帧，静态长镜头从 3 张降到 1 张；
- 不是均匀抽帧，而是按“画面变化/运动强度”选代表帧；
- 镜头内动作识别（起跳、转身、水流方向）；
- 去重：相似镜头合并描述；
- 支持视频片段输入（Qwen3-VL video / 其他本地视频模型）；
- 画面主体跟踪，减少“游客”“孩子”这种泛称。

**目标**：12 个场景的摘要不再千篇一律，能写出具体动作和空间关系。

### P1-3 写稿质量

**初版已实施。** 用整片分析确定个人博主素材的讲法、重点、字数预算和回退方式。之后以真实素材审片完善原声用法，并加入可复用的叙述者人设。验收见[视频分析与裁剪开发文档](VIDEO_ANALYSIS_AND_CUTTING.md)。

- 已完成配音前审校。`--review-script` 生成的 `script.md` 展示关联镜头的证据，并标出缺少证据的段落。
- 已完成旁白风格预设，包括 `oral`、`casual`、`literary`、`documentary` 和 `commentary`。
- 已完成时长提示。`review.md` 标出实测配音时长超出关联镜头预算的段落。
- 将文案中的事实陈述与具体镜头证据或 `brief` 中的事实逐条核对。
- 专有名词白名单（来自 `brief`）；
- 开头 3 秒 Hook；
- 用 TTS 实测时长改进初稿的字数预算；
- 开头 3 秒 Hook 的质量指标。

### P1-4 音频质量

- 已完成：两遍 `loudnorm`（先测量再线性归一，失败回退单遍）；
- 已完成：BGM 按 `bgm_fade_seconds` 结尾淡出；
- BGM 结构感知闪避（前奏/副歌不同深度）；
- 原声降噪/去风噪；
- Demucs 分离人声/环境声，避免原片说话与旁白打架；
- 可选“只保留环境声，去掉原片人声”。

### P1-5 字幕升级

- 已完成：竖屏/横屏安全区预设（`subtitle_preset`）；
- 已完成：默认改为白字 + 黑描边（`subtitle_render = "outline"`、`subtitle_outline`），旧的半透明底色块可选 `background`（可配 `subtitle_box_padding`），另提供纯白字 `plain`；
- 逐字/逐词高亮（卡拉 OK）；
- 双语字幕；
- 字幕模板：底部条、顶部标题、人物名牌；
- 竖屏安全区预设（抖音/Reels/Shorts）；
- SRT/ASS 双输出；
- 字幕编辑器（本地 Web）。

### P1-6 渲染升级

- `h264_videotoolbox` / `hevc_videotoolbox` 硬件编码；
- 4K / 10-bit / HDR（需要 tone mapping）；
- 竖屏智能重构图（人脸/主体跟踪）；
- 片头/片尾/标题卡/进度条；
- 转场（淡入淡出、交叉溶解）；
- 已完成。使用 `reachreel prepare-post` 从保留的原片画面导出封面。
- 多平台母版预设（抖音/小红书/B站/YouTube）。

### P1-7 批量、素材整理与项目管理

三级漏斗素材初筛与挑片（`scan` / `pick`）与 `catalog.json` 数据模型见 [素材整理与挑片](MEDIA_CATALOG_AND_SELECTION.md)，全局 CLI 输出目录与交互确认约定见 [开发文档 §5.12](DEVELOPMENT.md)。

- `reachreel scan <dir>` 与 `reachreel pick <catalog_dir>`（Tier 0 极速体检、重复镜头分组、Tier 1 轻量语义索引、主题挑片与剪辑/成片交接）；
- 已实现 `reachreel make`。从已保存的选片或素材文件夹逐条制作解说成片，显示进度和失败原因，复用已完成任务并续跑未完成阶段；
- 已实现。`run` 可按创作者指定的文件和区间合剪，也可显式开启自动分组，将相关镜头剪成一条视频。见[视频分析与裁剪开发文档](VIDEO_ANALYSIS_AND_CUTTING.md)。
- 监听文件夹，自动处理新素材；
- 项目文件（`project.json`）保存素材、文案、样式、BGM；
- 后台任务队列和剩余时间预估。

---

## P2：平台与产品化

### P2-1 跨平台

- Windows / Linux；
- CUDA / ROCm / CPU 后端；
- 非 Apple TTS：Piper、Kokoro ONNX；
- 非 Apple VLM：Ollama 跨平台即可，但要测试。

### P2-3 其他分发渠道

macOS 安装包完成后评估 pipx、Homebrew 和 Docker。

### P2-4 扩展与可信分发

见[扩展与分发](EXTENSIONS_AND_DISTRIBUTION.md)。先用本地制作流程验证有版本的分析扩展点。签名包可先在本机验证；远程目录和自动更新是后期里程碑，不是核心发布的前置条件。可选模型端点与已安装 CLI 适配器单独试点，先做文本，不依赖更新器或扩展目录。第三方可执行包与私密项目保护有独立的发布门槛。

### P2-5 交付和剪辑交接

- 导出到剪映/CapCut 草稿；
- 已完成。通过 `reachreel prepare-post` 或 `make --prepare-post` 生成备选标题和简介。
- 生成标签，并用精选静帧制作图集。

`reachreel export` 已提供剪辑素材包，包含 Premiere Pro / DaVinci Resolve XML 与 FCPXML 时间线，以及可在剪映和 CapCut 中分别导入的素材和字幕。

---

## 不建议现在做

这些会显著增加复杂度，但当前收益低：

- 本地音乐生成模型（速度慢、质量不稳定，BGM 用 CC0 更稳）；
- 口型同步 / 数字人；
- 完整非线编辑时间线；
- 自研视频生成模型。

---

## 版本里程碑建议

### v0.2 — 可交付（已发布 0.2.0）

- P0-1 ~ P0-4；
- 阶段级命令；
- 字幕安全区；
- 基础 QA；
- 测试补齐。

### v0.3 — 好看

- TTS 升级；
- VLM 代表帧/去重；
- 写稿风格预设 + 人工审核；
- 两遍 loudnorm；
- 字幕模板；
- 竖屏预设。

### v0.4 — 好用

- 监听目录；
- Studio 项目浏览；
- 项目文件；
- 模型管理；
- 跨平台初步支持。

### v1.0 — 可分发

- 插件化 provider；
- Homebrew/DMG/pipx；
- 完整文档 + 示例素材；
- 稳定的 QA/回归测试；
- 明确的许可证/素材合规流程。

---

## 贡献优先级

如果你想参与，最欢迎的方向：

1. **测试**：场景检测、字幕、时间轴、混音的回归测试；
2. **字幕**：断句、安全区、逐字高亮；
3. **TTS provider**：IndexTTS2 / Piper；
4. **VLM 代表帧**：运动/变化检测选帧；
5. **QA**：黑帧、冻结、削波、超框；
6. **文档**：更多真实素材的调参案例。

提交前请先跑：

```bash
uvx ruff check src/reachreel tests
python -m unittest discover -s tests -v
reachreel doctor
```
