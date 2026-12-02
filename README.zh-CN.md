[English](README.md) | **简体中文**

# ReachReel

**把一段原始素材，直接在你的 Mac 上做成带旁白、字幕、配音与混音的成片。**

放进一段原始视频，按需补充几句背景信息（`--brief`）和背景音乐，ReachReel 就会自动看懂每个镜头、写出时间对齐的旁白、录制自然人声配音、对齐双语字幕、在人声出现时自动压低背景音乐，并在输出前跑一遍质量检查——**无需云端 API，没有按分钟计费，素材全程不离开本地**。

> **在线文档**：[English Docs](https://reachpub.github.io/ReachReel/) · [简体中文文档](https://reachpub.github.io/ReachReel/zh-CN/)  
> **端到端实测**：室内滑雪竖屏（82s，`1080x1920`）与尼亚加拉瀑布横屏（93s，`1080p`，中文与英文版本）均已完整跑通，20 项 QA 检查全部通过。

---

## 适合谁用

- **视频创作者 / Vlog 博主**：把相机或手机里的原始素材快速变成可直接发布的口播成片（抖音、小红书、Reels、Shorts、B 站、YouTube），告别对着空白文档写稿和反复对轨。
- **视频剪辑师**：分阶段制作旁白粗剪，配音前可以审稿，后续可单独重做字幕、混音或渲染。
- **开发者**：一条清晰、可断点复用、本地优先的 Python 流水线（`probe -> vlm -> script -> tts -> subtitles -> mix -> render -> qa`），基于 FFmpeg、Ollama、Kokoro-82M (MLX) 与 `mlx-whisper` 构建。

---

## 核心体验

### 看片与写稿
- **按镜头理解画面**：逐镜头识别地点、人物主体、动作、细节与氛围，按时间顺序写出贴合画面的旁白，而不是空泛套话。
- **旁白与节奏**：用 `--brief` 补充背景事实和人物行为，用 `--style` 指定叙述视角、口吻和重点，用 `--density` 调节旁白疏密。[人物解说示例](docs/zh-CN/USER_GUIDE.md#character-focused-narration)
- **配音前先审稿**：加上 `--review-script` 会暂停供审校。阅读 `script.md`，把修改写入 `script.json`，再执行 `reachreel resume <workdir>` 一键完成后续阶段。

### 语音配音（中文与英文）
- **中英双语本地配音**：基于 Apple Silicon 的 Kokoro-82M (MLX)，支持普通话（`zh-CN`）、美式英语（`en-US`）与英式英语（`en-GB`），首次下载模型后可完全离线运行。
- **界面与成片语言独立**：可以用英文或中文界面（`--lang`）操作，同时独立产出中文或英文旁白与字幕（`--content-language zh|en`）。

### 字幕与构图
- **对齐语音边界、不出错字**：使用 `mlx-whisper` 检测语音起止时间，字幕文字取自审定原稿，避免语音识别同音错字。
- **平台安全区预设**：内置 `douyin`、`reels`、`shorts`、`landscape` 安全边距预设，默认白字黑描边（支持 `outline` / `box` / `none`），也支持 `--no-burn` 输出软字幕轨。
- **横竖屏与旋转兼容**：正确处理手机竖拍旋转元数据，支持 `1080x1920` 竖屏与 `1080p` 横屏输出。

### 混音与发布前 QA
- **自动闪避与响度达标**：旁白出现时自动压低 BGM 与环境原声，综合响度归一到 `-14 LUFS`，结尾自动淡出音乐，并支持用 `reachreel licenses` 导出 BGM 授权清单。
- **20 项发布前 QA 闸门**：自动检查音画时长同步、响度、削波、黑帧/冻结帧、字幕像素超框与旁白字幕对齐情况。
- **按阶段精确返工**：改一句文案或调一次字幕字号，只需重跑受影响的阶段（`script`、`tts`、`subtitle`、`mix`、`render`、`qa`）。

---

## 快速开始

### 一键自动安装与初始化（推荐）

在 Apple Silicon Mac 上运行交互式安装脚本（自动检测芯片与内存、安装 `ffmpeg-full`、配置 Python 3.12 与 `.venv`、带实时进度下载推荐 Ollama 模型、生成 `config.toml` 与 `inputs/bgm/` 并执行 `reachreel doctor`）：

```bash
./install.sh
# 或按推荐配置静默安装：
./install.sh --yes
```

### 手动安装

#### 1. 环境

- Apple Silicon Mac（M1 及以上）
- Python 3.11 – 3.12
- Homebrew
- 建议 32 GB 内存以上；16 GB 也能跑，可把 `vlm_workers` 设为 1

```bash
brew install ffmpeg-full

python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .

# 可选：英文配音（无 torch 的 G2P 依赖）
pip install -e '.[tts-en]'
python -m spacy download en_core_web_sm
```

> Homebrew 的普通 `ffmpeg` 没有 `libass`，无法烧录硬字幕。
> ReachReel 会自动探测 `/opt/homebrew/opt/ffmpeg-full/bin/` 中的 `ffmpeg` 与 `ffprobe`。

### 2. 本地模型

```bash
ollama pull qwen3-vl:8b-instruct
ollama pull qwen3:30b-instruct     # 也可以换 qwen3.5:9b / qwen3:8b
```

### 3. 自检

```bash
reachreel doctor
```

### 4. 放 BGM（可选）

把 CC0 / 无版权音乐放进 `inputs/bgm/`：

```text
inputs/bgm/
  morning-light.mp3
  mountain-air.wav
```

### 5. 跑

```bash
# 中文旁白 + 字幕（默认）
reachreel run /path/to/video.mp4 \
  --brief "拍摄于云南雨崩，清晨从雨崩村出发，途经冰湖" \
  --style "安静、克制，像独自徒步时的自言自语"

# 英文旁白 + 配音 + 字幕（默认美式英语；加 --tts-language en-GB 切英式英语）
reachreel run /path/to/video.mp4 \
  --content-language en --height 1080 --fps 30 \
  --brief "Niagara Falls boat tour and misty viewpoints"
```

输出在 `output/<视频名>_<时间戳>/`，核心文件：

```text
final.mp4        # 可直接发布的成片
subtitles.srt    # 字幕（兼容软字幕）
subtitles.ass    # 硬字幕布局（按真实输出像素坐标）
script.json      # 分段解说词（可直接编辑）
script.md        # 可选的审稿预览，包含镜头证据
scenes.json      # 镜头切分 + 画面分析
timeline.json    # 旁白时间轴落点
narration.wav    # 纯旁白音轨
mix.wav          # 旁白 + 原声 + BGM 混音
manifest.json    # 参数快照、质量标记与统计
review.md        # 文案与时间轴速览
qa.json          # 20 项质量检查结果
licenses.md      # BGM 授权清单
```

质量检查与精确返工：

```bash
reachreel qa output/<视频名>_<时间戳>
reachreel licenses output/<视频名>_<时间戳>

# 先看计划，再只重跑 VLM + 文案
reachreel run video.mp4 --out output/<video-name>_<timestamp> --only vlm,script --dry-run
reachreel run video.mp4 --out output/<video-name>_<timestamp> --only vlm,script
```

一键导出剪辑素材包，包含干净画面的 H.264 MP4 或 ProRes 422 MOV、独立 WAV 和 SRT，以及供 Premiere Pro、DaVinci Resolve 和 Final Cut Pro 导入的时间线 XML。剪映和 CapCut 可分别导入素材。详见[使用手册](docs/zh-CN/USER_GUIDE.md)。

```bash
reachreel export output/my-job
reachreel export output/my-job --format mov --out output/my-job-prores
```

---

## 给 AI Harness 使用（Codex、Claude Code 等）

仓库自带面向 AI Agent 的 Skill 包（[`skills/reachreel/`](skills/reachreel/SKILL.md)，遵循通用的 `SKILL.md` 规范），并配套了机器可读的 `--json` CLI 接口（`doctor --json`、`voices --json`、`status <workdir> --json`、`run ... --dry-run --json`、`run ... --json`、`qa <workdir> --json`）。

1. 确保 `reachreel` 已在 `PATH` 中可全局调用（例如通过 `uv tool install .` 或在已激活环境中安装），且 `reachreel doctor --json` 检查通过。
2. 将 `skills/reachreel` 复制或软链接到对应 AI harness 的 skills 目录：

```bash
# OpenAI Codex（用户级；也可在工作区内链接到 .agents/skills/reachreel）
mkdir -p ~/.codex/skills
ln -s "$(pwd)/skills/reachreel" ~/.codex/skills/reachreel

# Claude Code
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skills/reachreel" ~/.claude/skills/reachreel
```

启用后，Agent 可以自动完成环境预检、用 `reachreel status <workdir> --json` 接续已有任务、通过 `--review-script` 暂停并精修 `script.json` 后跳过 VLM 续跑下游阶段，以及根据 `qa --json` 结果针对性修复返工。

---

## 文档

| 文档 | 内容 |
|---|---|
| [在线文档站](https://reachpub.github.io/ReachReel/zh-CN/) | 可检索的中英双语网页文档（默认英文，`/zh-CN/` 为简体中文） |
| [文档索引](docs/README.md) | 仓库文档导航与双语维护规则 |
| [使用手册](docs/zh-CN/USER_GUIDE.md) | 安装、素材准备、命令、输出、调参、返工、常见问题 |
| [配置参考](docs/zh-CN/CONFIGURATION.md) | 所有 `config.toml` 字段、默认值、环境变量、优先级 |
| [BGM](docs/zh-CN/BGM.md) | 格式、选择、本地目录策略、授权说明 |
| [语言与音色规范](docs/zh-CN/LANGUAGES.md) | BCP 47 标签、语言维度与已支持配音音色 |
| [开发文档](docs/zh-CN/DEVELOPMENT.md) | 架构、模块、数据格式、算法、扩展点、测试 |
| [桌面版与多前端架构](docs/zh-CN/DESKTOP_ARCHITECTURE.md) | 本地服务契约、任务模型、事件协议、引擎抽象、跨平台与打包 |
| [多语言与本地化](docs/zh-CN/LOCALIZATION.md) | 代码英文、界面 i18n、文档中英方案、成片语言 |
| [术语表](docs/GLOSSARY.md) | 中英术语对照，翻译与写作必读 |
| [路线图](docs/zh-CN/ROADMAP.md) | 还需要完善什么，按优先级列出 |
| [变更记录](CHANGELOG.zh-CN.md) | 版本变化与已修复问题 |

---

## 面向开发者

在仓库根目录安装项目和开发工具。用 `uv run` 在项目虚拟环境中执行 CLI。

```bash
uv sync --python 3.12 --extra dev
uv run reachreel --help
uv run reachreel doctor
```

安装 FFmpeg 后，把 `./footage` 换成本机的视频素材目录，即可试跑整理和挑片流程，无需加载模型。

```bash
uv run reachreel scan ./footage --out ./output/demo-catalog --tier0-only
uv run reachreel pick ./output/demo-catalog --preset all --top 5
```

先查看共享缓存占用，再预览清理范围。确认后用 `uv run reachreel cache clean --yes` 清除缓存。

```bash
uv run reachreel cache info
uv run reachreel cache clean --dry-run
```

提交改动前运行代码检查和测试。

```bash
uv run ruff check src/reachreel tests scripts
uv run python -m unittest discover -s tests -v
```

打包和发布版本的步骤见[发布指南](docs/zh-CN/DEVELOPMENT.md#发布)。

```text
视频 → FFmpeg 镜头检测 → Ollama qwen3-vl 画面理解
     → 本地 LLM 生成旁白 → Kokoro-82M (MLX) 配音
     → mlx-whisper 语音边界 → BGM 闪避混音 → FFmpeg 渲染 → QA 闸门
```

```text
reachreel/
├── src/reachreel/
│   ├── cli/            # 命令行入口与子命令
│   ├── core/           # 配置、子进程/JSON 工具、共享缓存
│   ├── domain/         # 领域模型、旁白时间轴
│   ├── engines/        # VLM / TTS 引擎适配
│   ├── generation/     # 解说词生成
│   ├── i18n/           # 界面语言协商与语言包加载
│   ├── locales/        # en.toml、zh-CN.toml 界面文案
│   ├── media/          # 镜头、字幕、混音、渲染
│   ├── pipeline/       # 流水线编排、缓存、QA
│   └── prompts/        # 按语言拆分的提示词包（zh/、en/）
├── inputs/             # 本地输入（被 Git 忽略）：bgm/、fonts/、models/
├── skills/             # 面向 Codex、Claude Code 等的 Agent Skills 包（skills/reachreel/）
├── docs/               # 双语文档（docs/en/、docs/zh-CN/）
├── tests/              # 单元测试与集成测试
├── config.example.toml
├── mkdocs.yml
└── pyproject.toml
```

---

## 当前限制

- 只支持 **Apple Silicon macOS**；TTS 与 Whisper 依赖 MLX。
- VLM 逐镜头抽关键帧理解画面，**不是分析完整视频流**，极快的镜头内动作可能描述不全。
- 解说由本地 LLM 生成，**可能过度解读画面**；正式发布前建议过一遍 `script.json`。
- 字幕按句/行对齐 Whisper 语音边界，暂不支持逐字卡拉 OK 时间轴。
- BGM 目前从 `inputs/bgm/` 随机选曲，暂不按情绪自动匹配。
- 发布成片使用 H.264/AAC，剪辑导出也提供 ProRes 422。HDR 工作流、硬件编码和竖屏智能重构图有待实现。
- 桌面图形界面、批量文件夹监听与剪映/B站/YouTube 发布集成见[路线图](docs/zh-CN/ROADMAP.md)。

---

## 许可

代码基于 Apache-2.0 许可开源。BGM 请自行确认授权；格式、选择与授权说明见 [BGM](docs/zh-CN/BGM.md)。
