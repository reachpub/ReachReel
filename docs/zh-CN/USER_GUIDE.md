[English](../en/USER_GUIDE.md) | **简体中文**

# ReachReel 使用手册

本文是面向使用者的完整操作说明。开发/架构说明见 [DEVELOPMENT.md](DEVELOPMENT.md)，所有配置项见 [CONFIGURATION.md](CONFIGURATION.md)。

---

## 1. 它能做什么

输入一段本地视频，自动完成：

1. 按镜头切分视频，抽取每个镜头的关键帧；
2. 用本地的看画面模型（`qwen3-vl`）理解画面，描述地点、人物、动作、细节、情绪；
3. 用本地 LLM（`qwen3`）按时间顺序写中文或英文旁白；
4. 用本地 TTS（Kokoro-82M / MLX）逐段配音；
5. 把旁白锚定到对应镜头，必要时整体加速；
6. 用 `mlx-whisper` 检测语音边界，生成 SRT 字幕；
7. 用 FFmpeg 混合背景音乐、原声和旁白，并在旁白播放时压低背景音乐和原声；
8. 用 `ffmpeg-full` 输出 H.264/AAC MP4，默认把字幕显示在画面上。

全程本地，不需要云 API。第一次运行需要下载 Kokoro 和 Whisper 模型。

安装后运行一次 `reachreel studio --open`，即可[在浏览器里制作第一条视频](#open-studio)。

### 不适合的场景

- 需要逐字卡拉 OK 字幕或画面内同时显示双语字幕。
- 需要 HDR / 10-bit / 4K 高码率母版；
- 需要竖屏智能重构图（把横屏人物自动裁成 9:16）；
- 需要多机位、转场、花字、片头片尾模板；
- 需要监听文件夹自动制作，或直接发布到平台。

---

## 2. 系统要求

| 项目 | 要求 |
|---|---|
| 机器 | Apple Silicon Mac（M1 / M2 / M3 / M4） |
| 系统 | macOS 14+（Sonoma 及以上），Apple Silicon；CI 验证 macOS 15 |
| Python | 3.11 – 3.12（不支持 3.10，`mlx-audio` 要求 3.11+；也不要用 3.13，Kokoro 依赖链未完全适配） |
| 内存 | 16 GB 可跑；32 GB 更稳；64 GB 可同时分析更多镜头 |
| 磁盘 | Ollama 轻量模型约占 9 GB，标准模型约占 24 GB。另需为配音、字幕模型及视频文件留空间。 |
| 外部工具 | `ffmpeg`、`ffmpeg-full`、`ffprobe`、`ollama` |
| 网络 | 第一次下载模型需要；之后可离线 |

**不支持 Intel Mac**。`mlx-audio` / `mlx-whisper` 没有 x86_64 macOS 轮子，用 Rosetta 或 x86 版跑同一条流水线既慢、质量也差（只能用更小的模型、更少的抽帧、没有 Kokoro）。`reachreel doctor` 会在任何非「Apple Silicon macOS」的主机上让 `平台` 这一项失败；如果只是想在某台机器上验证工具链接线，忽略那一行 `!!`、看其余检查即可。

---

<a name="manual-installation"></a>

## 3. 安装

在 Apple 芯片 Mac 上，从任意目录运行安装器。FFmpeg、Python、Ollama 和所选模型均由安装器自动安装。

```bash
curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash
```

安装器从 PyPI 安装 ReachReel，并在 `~/.local/share/reachreel` 下创建独立环境。在任意目录运行 `~/.local/share/reachreel/.venv/bin/reachreel`。如果安装时选择创建命令链接，且 `~/.local/bin` 已加入 `PATH`，即可像下方示例一样直接运行 `reachreel`。链接路径上已有的命令会保留。

把命令末尾的 `bash` 换成 `bash -s -- --help` 即可查看选项。用 `--dry-run` 预览安装，用 `--tts-en` 安装英文配音包，用 `--models standard|light|skip` 选择 Ollama 模型下载档位。用 `--data-dir DIR` 设置首次安装的数据目录。制作时用 `make --workspace DIR` 指定新任务的工作区。再次运行安装器可以更新独立环境中的 ReachReel，并保留已有设置。如需迁移早期源码安装的设置，请参阅[下方迁移流程](#upgrade-legacy-installation)。

如果希望自行安装和配置依赖，可按以下步骤手动操作。

### 3.1 安装系统工具

```bash
brew install ffmpeg ffmpeg-full ollama
```

检查：

```bash
ffmpeg -version
/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg -hide_banner -filters | grep subtitles
```

第二条命令应该能看到 `subtitles`。如果没有，说明 `ffmpeg-full` 没装好。

> 普通 `ffmpeg` 没有 libass，不能烧硬字幕。本项目会自动优先找
> `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg`，也可以用环境变量 `FFMPEG_FULL` 指定。

### 3.2 创建 Python 环境

任选下方一种方式创建并激活独立的 Python 环境。

```bash
python3.12 -m venv "$HOME/.local/share/reachreel-manual"
source "$HOME/.local/share/reachreel-manual/bin/activate"
python -m pip install reachreel
```

如果你用 `uv`：

```bash
uv venv --python 3.12 "$HOME/.local/share/reachreel-manual"
source "$HOME/.local/share/reachreel-manual/bin/activate"
uv pip install --python "$VIRTUAL_ENV/bin/python" reachreel
```

如需使用 Kokoro 英文配音，请在已激活的环境中安装 `tts-en` 扩展，并下载 spaCy 英文词性模型。

```bash
python -m pip install 'reachreel[tts-en]'
python -m spacy download en_core_web_sm
```

如果使用 uv 环境，套件安装改用 `uv pip install 'reachreel[tts-en]'`。

运行 `reachreel config init` 创建设置文件，也可加 `--data-dir DIR` 选择数据目录。设置文件和素材的位置见[配置参考](CONFIGURATION.md#config-loading)。

### 3.3 准备 Ollama 模型

```bash
ollama serve          # 如果还没在后台运行
ollama pull qwen3-vl:8b-instruct
ollama pull qwen3:30b-instruct
```

低内存或想更快：

```bash
ollama pull qwen3-vl:4b-instruct
ollama pull qwen3.5:9b
```

然后在命令里指定：

```bash
reachreel make video.mp4 \
  --vision-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b
```

### 3.4 自检

```bash
reachreel doctor
```

全部 `OK` 即可开始。BGM 目录为空只会显示 `--`，不影响运行。

<a name="upgrade-legacy-installation"></a>

### 3.5 备份并继续旧任务

正式发布的 0.7.0 已使用系统配置目录和 `data_root`。如果已在使用正式版，保留现有设置，直接从下面的备份和预览步骤开始。

1. 保留原来的安装环境。复制配置文件、整个任务目录、原片和自定义背景音乐，再保存一份升级前的备份。将工作副本放在其他位置。任务内保存的原片路径可能是绝对路径。预览时核对该路径，确保原片仍可读取，并确认任务和输出都指向工作副本。
2. 如果是从 `b4a071f` 等仍使用源码目录内 `config.toml` 的安装升级，按[配置迁移表](CONFIGURATION.md#migrate-legacy-config)转换配置副本，用 `config list` 和 `doctor` 核对路径和制作设置。
3. 对工作副本运行 `status` 和预览。没有 `profile.json` 的任务会补跑全片分析，预览会显示后续待执行阶段。继续前另存手工编辑过的 `script.json`。如果预览显示路径、配乐或阶段与预期不符，或者续跑后人工稿有变化，先停下来保留两个副本。

```bash
reachreel status "/path/to/job-copy" --format json
reachreel plan "/path/to/job-copy" --config "/path/to/converted.toml" --format json
reachreel make "/path/to/job-copy" --config "/path/to/converted.toml" --format json
```

从早期源码安装升级，或已移动原有配乐时，请显式传入核对过的配置副本。如果任务已保存仍可读取的配乐绝对路径，直接运行 `reachreel make` 即可续跑。请在预览中确认将使用的配乐。成片后核对配乐、人工稿和输出位置，再检查 `qa.json`。如需恢复，使用原来的安装环境和升级前备份，确认备份所用的原片和音乐仍可读取，再显式传入备份配置，从备份的副本继续。

---

## 4. 素材准备

### 4.1 视频格式

支持 FFmpeg 能读的常见格式：`.mp4` `.mov` `.mkv` `.webm` `.m4v` 等。

建议：

- 分辨率：1080p 最省时间；4K 建议输出时降到 1080p。
- 帧率：24–60 fps 都可；输出默认保持原帧率，建议显式指定 30。
- 时长：MVP 最适合 1–10 分钟；更长会显著增加分析耗时。
- 音轨：有环境声最好；没有音轨也能跑。
- 旋转：iPhone 竖屏视频带旋转元数据，程序会按 FFmpeg 自动旋转后的画面输出，日志/`manifest` 里记录的是显示分辨率。

### 4.2 横屏 / 竖屏

```bash
# 4K 横屏 → 1080p30
reachreel make video.mp4 --height 1080 --fps 30

# 竖屏 → 1080x1920
reachreel make video.mp4 --height 1920 --fps 30
```

`--height` 指输出高度，宽度按比例自动计算。

### 4.3 拍摄建议

- 镜头之间有明确切换或运动，分析更容易写出差异。
- 一镜到底的素材会被按 `max_scene_seconds`（默认 8s）切块，旁白可能重复描述相似画面。
- 如果画面里有地名、人物关系、活动背景，写在 `--video-context` 里，能显著减少胡编。

---

## 5. BGM 准备

ReachReel 的设置和素材都不放在代码目录里：

| 内容 | 默认位置 |
|---|---|
| 音乐、任务、成片 | `~/reach-workspace/reachreel/` |
| 设置文件 | `~/Library/Application Support/reachreel/config.toml`（Linux 为 `~/.config/reachreel/config.toml`） |

素材目录是一个普通可见目录：`~/reach-workspace/reachreel/inputs/bgm/` 放音乐，`~/reach-workspace/reachreel/output/` 放任务目录和成片，Finder 里能直接打开。`~/reach-workspace` 是 Reach 各产品共用的容器，每个产品只占一个子目录，所以工具之间不会互相扫到对方的文件。`reachreel doctor` 会打印这两个路径，`reachreel --help` 会打印设置文件路径。想在移动硬盘查找配乐和保存新任务，就改设置文件里的 `data_root`。已有素材可按需手动复制。

把音乐放进 `~/reach-workspace/reachreel/inputs/bgm/`：

```text
~/reach-workspace/reachreel/inputs/bgm/
  calm-morning.mp3
  mountain-air.mp3
  river-walk.wav
```

支持 `.mp3` `.wav` `.m4a` `.aac` `.flac` `.ogg` `.opus`。

- 默认随机选一首；
- 自动循环到视频长度；
- 旁白出现时自动压低；
- 原声也会轻微压低，但保留环境感。

指定某一首：

```bash
reachreel make video.mp4 --background-music "$HOME/reach-workspace/reachreel/inputs/bgm/calm-morning.mp3"
```

不加背景音乐时，运行下面的命令。

```bash
reachreel make video.mp4 --no-bgm
```

用 `--background-music-dir` 指定选曲目录。关于音量和结尾淡出，见[背景音乐指南](BGM.md)。

推荐来源：Pixabay Music、Free Music Archive (CC0)、YouTube Audio Library、Internet Archive 的 CC0 音频。正式发布前逐首确认授权。

---

<a name="first-full-run"></a>

## 6. 第一次完整运行

用你的视频路径替换示例。ReachReel 会自动读取安装器保存的设置。如需更换配置文件，见[配置参考](CONFIGURATION.md#config-loading)。

```bash
reachreel make "$HOME/Movies/Trip.mp4"
```

完成后，终端会打印成片路径。例如 `~/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890/Trip_narrated.mp4`。如果想补充背景或调整旁白口吻，再按需要加参数。

```bash
reachreel make "$HOME/Movies/Trip.mp4" \
  --video-context "清晨从雨崩村出发，徒步去冰湖" \
  --narration-style "安静、克制，像独自徒步时的自言自语"
```

<a name="character-focused-narration"></a>

### 人物解说

- 用 `--video-context` 告诉 ReachReel **需要知道哪些背景**。可以写拍摄地点、人物身份，以及他们做了什么、说了什么。写人物解说时，补充能体现性格、习惯或专业知识的具体动作、反复出现的行为或判断。画面分析和旁白生成都会参考这些信息。
- 用 `--narration-style` 告诉 ReachReel **要怎么讲**。可以指定叙述视角、口吻和想突出的特征，比如用第三人称通过人物的动作体现他的专业知识。填写 `--narration-style` 会覆盖 `--narration-preset`。

下面的例子通过咖啡师调整萃取的过程，体现他做事细致。加上 `--review-script`，生成脚本后会暂停，可以先在 `script.md` 里看旁白，再配音。

```bash
reachreel make video.mp4 --workspace output/barista --content-language zh --review-script \
  --video-context '主角是咖啡师阿杰。第一杯萃取得比预期快。他看了眼计时器，把研磨调细一格，用同样的粉量再试一杯。' \
  --narration-style '用自然口语做第三人称解说。讲清阿杰怎么调整研磨、哪些条件保持原样，通过这些细节体现他做事细致。'
```

旁白可以写成「第一杯出得快了。阿杰看了眼计时器，把研磨调细一格。下一杯，他还用原来的粉量。」

<a name="choose-languages"></a>

### 选择视频语言

做英文视频用 `--language en`，做中文视频用 `--language zh`。界面和成片语言会一起切换，配音跟随成片语言。英文配音默认用美式英语。

```bash
reachreel make video.mp4 --language en
```

在根命令 `reachreel` 上使用 `--ui-language` 单独设置界面，用 `--content-language` 单独设置旁白稿和字幕，用 `--voice-language` 单独设置配音。下面两条命令分别演示用中文界面做英文视频，以及用英式英语配音。

```bash
reachreel --ui-language zh make video.mp4 --language en
reachreel make video.mp4 --language en --voice-language en-GB
```

可以先运行 `reachreel doctor --language en` 检查英文配音所需的依赖。[语言与音色](LANGUAGES.md)

<a name="choose-voice"></a>

### 试听并选择音色

ReachReel 会按配音语言选择默认音色。想换声音时，先列出可用音色，再试听，最后把选中的音色名填到 `--voice`。

```bash
reachreel voices
reachreel voices --preview zf_xiaoxiao
reachreel make video.mp4 --language zh --voice zf_xiaoxiao
```

用 `voices --gender female` 只列女声，用 `voices --gender male` 只列男声。用 `run` 批量制作时，`--voice-gender female` 或 `--voice-gender male` 会在当前配音语言和引擎里选一个兼容的内置音色。试听后有喜欢的音色，可以用 `--voice` 固定名称，让多条视频保持同一个声音。

```bash
reachreel voices --voice-engine kokoro --gender male
reachreel run "$HOME/Movies/videos" --language zh --voice-engine kokoro \
  --voice-gender male --voice-style conversational
```

加上 `--output-path` 可把试听音频保存为 WAV 文件。再加 `--no-play`，保存后就不会自动播放。

```bash
reachreel voices --preview zf_xiaoxiao --output-path voice-sample.wav --no-play
```

默认用 Kokoro 生成配音。想用 `Serena` 等 Qwen3 音色，选 `--voice-engine qwen3`。音色需要和引擎、配音语言都匹配。

```bash
reachreel voices --voice-engine qwen3
reachreel make video.mp4 --language zh --voice-engine qwen3 --voice Serena
```

`say` 使用 macOS 自带的朗读工具，适合测试。如果要用自己的参考录音克隆声音或用文字设计新音色，见下一节[克隆声音与音色档案](#voice-profiles)。模型选择和采样参数见[配音配置](CONFIGURATION.md#6-tts)。

<a name="voice-profiles"></a>

### 克隆声音与音色档案

ReachReel 支持将本地音色保存为可复用的音色档案，存放在 `data_root/voices/<name>/`（默认 `~/reach-workspace/reachreel/voices/`），支持两种创建方式：

1. **从授权录音克隆**：传入 5–18 秒干净人声参考音频（`--audio-path`），自动裁剪首尾静音并做清晰度/响度母带处理。配合 `--transcribe` 可用本地 `mlx-whisper` 自动转写参考文本（Qwen3 Base 克隆会使用）。
2. **用文字设计新音色**：通过 Qwen3-TTS VoiceDesign（`--design`）生成全新的主播参考音色并保存为档案。

```bash
# 从参考录音创建音色档案（默认绑定 indextts 零样本克隆引擎）
reachreel voice-profile create my-host --audio-path /path/to/clean_voice.wav --transcribe

# 用文字描述设计新音色
reachreel voice-profile create travel-host --design "Warm, clear Mandarin male narrator in his 30s, natural storytelling pace"

# 查看、检查和删除本地音色档案
reachreel voice-profile list
reachreel voice-profile show my-host
reachreel voice-profile delete my-host
```

创建好后，在制作或重配音时传入 `--voice-profile my-host` 即可沿用该音色及其默认引擎与清晰度预设。`reachreel voices` 只浏览/试听内置音色（`kokoro`、`qwen3`）；本地克隆或设计的音色请用 `reachreel voice-profile list` 查看。

在 ReachReel Studio 桌面端中，点击顶部 **「音色」** 即可一站式浏览试听内置男女声、设置默认旁白音色、对照内置朗读参考稿直接用麦克风录制 5–18 秒样本并试听克隆效果后保存；在「AI 创作」导入视频时可直接选择旁白音色与视频风格，在「编辑工作台」的字幕页可通过一键视频风格卡片与实时字幕预览框所见即所得地调整字幕和旁白语气。

> 请仅使用自己拥有或已获明确授权的参考录音。

<a name="adjust-voiceover"></a>

### 调整配音语速和口吻

先试听慢一点的声音，再把同样的语速用到已有旁白稿的任务上，最后继续出片。

```bash
reachreel voices --preview zf_xiaoxiao --voice-speed 0.9
reachreel voiceover output/my-job --voice-speed 0.9
reachreel make output/my-job
```

`--voice-speed` 设置基础语速。`1.0` 是正常语速，`0.9` 慢一点，`1.1` 快一点。`--max-speedup` 限制旁白太长、需要塞进视频时的自动加速幅度。

使用 Qwen3 CustomVoice 时，用 `--voice-instructions` 描述稿子应该怎么念。写稿时想调整用词和叙述视角，用 `--narration-style`。

用 `run --voice-style` 选择听感。可选 `conversational`（像聊天）、`calm`（温和舒缓）、`documentary`（清楚稳重）、`energetic`（轻快有活力）。Kokoro 按音色特征选择一个内置声音，明确指定 `--voice` 时沿用这个音色。用 Qwen3 CustomVoice 时，预设也会传入相应的朗读指令，可以用 `--voice-instructions` 覆盖。`--voice-speed` 控制读多快。

```bash
reachreel voiceover output/my-job --voice-engine qwen3 --voice-instructions "Calm and conversational, like telling a friend a story"
reachreel make output/my-job
```

要调音高、音量，或微调采样与参考音频参数，见[进阶配音设置](CONFIGURATION.md#advanced-voiceover)。

用 `--voice-polish` 选择配音清晰度与 EQ 后期预设：可选 `raw`（不做处理，默认）、`crisp`、`crisp_magnetic`、`ultra_clear`。处理户外或旅行实拍原声时，可用 `--ambient-clean` 控制风噪清理：`off`（默认）、`auto` 或 `on`。

### 运行过程会发生什么

1. `读取视频`：ffprobe 读取时长、分辨率、帧率、音轨。
2. `检测镜头`：FFmpeg scene 分数找硬切点，长镜头切块，碎镜头合并。
3. `抽取关键帧`：每个镜头 1–3 张，长边 768px。
4. `看懂整条片子`：从全片抽几张图，判断类型、观众和旁白做法，写入 `profile.json`。
5. `看懂每个镜头`：逐镜头调用 Ollama，输出结构化画面描述。
5. `写解说`：本地 LLM 读画面表，写 JSON 分段旁白。
6. `配音`：Kokoro 逐段合成，缓存到 `tts/`。
7. `旁白落点`：按场景起点锚定；超长时整体 atempo 加速。
8. `字幕`：Whisper 检测语音边界，原稿文字 + 时间戳生成 SRT。
9. `混音`：BGM / 原声 / 旁白侧链闪避，响度归一到 -14 LUFS。
10. `渲染`：烧字幕、H.264、AAC、faststart。

### 时间预估

以 M4 Pro / 64 GB、`qwen3-vl:8b`、2 并发为例：

| 素材 | 镜头数 | 分析 | 写稿 | TTS | 字幕 | 渲染 | 总计 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 82s 竖屏 1080p | 12 | ~3 min | ~10s | ~5s | ~5s | ~30s | ~4 min |
| 93s 横屏 4K | 12 | ~4 min | ~10s | ~5s | ~5s | ~50s | ~5 min |

第一次运行还要加模型下载时间。

---

## 7. 命令参考

### 7.1 `reachreel make`

制作解说视频，或继续已有任务。ReachReel 会按输入路径判断要做什么。

```text
reachreel make <source> [options]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `<source>` | 必填 | 原片文件、源视频文件夹、已保存的选片文件或已有任务目录 |
| `--workspace DIR` | 配置值或 `output` | 在此父目录下创建自动命名的工作目录 |
| `-y`、`--yes` | 关 | 跳过默认输出目录的确认 |
| `--config FILE` | 新任务使用安装设置 | 为本次运行指定 TOML 配置文件 |
| `--source-root DIR` | 选片记录的原路径 | 为已保存的选片结果指定原片的新位置（仅选片文件） |
| `--keep-clips IDS` | 全部入选条目 | 只制作审片页勾选的片段编号（仅选片文件） |
| `--language LANG` | 未设 | 用 `zh` 或 `en` 一起设置界面、旁白、字幕和配音 |
| `--ui-language LANG` | 语言设置或系统语言 | 用 `zh`、`zh-CN` 或 `en` 单独设置界面 |
| `--content-language LANG` | `zh` | 用 `zh` 或 `en` 单独设置旁白稿和字幕 |
| `--voice-language TAG` | 没有配音语言设置时跟随成片语言 | 单独设置配音，例如 `zh-CN`、`en-US` 或 `en-GB` |
| `--background-music FILE` | 随机 | 使用指定音频文件作为背景音乐 |
| `--background-music-dir DIR` | `~/reach-workspace/reachreel/inputs/bgm` | 从指定目录选择背景音乐 |
| `--background-music-fade-out SECONDS` | `2.0` | 背景音乐在结尾逐渐减小的秒数 |
| `--no-bgm` | 关 | 成片不加背景音乐 |
| `--voice NAME` | 跟随配音语言和引擎 | 选谁来念旁白。内置音色用 `reachreel voices` 列出、`reachreel voices --preview NAME` 试听；本地克隆或设计的音色用 `--voice-profile` |
| `--voice-profile NAME` | 空 | 使用保存在 `data_root/voices/<name>/` 的本地音色档案 |
| `--voice-engine ENGINE` | `kokoro` | 选择配音方式：`kokoro`、`qwen3`、`indextts`（零样本声音克隆）或 `say`（macOS 测试） |
| `--indextts-model NAME` | `mlx-community/IndexTTS-1.5` | IndexTTS MLX 零样本声音克隆模型 |
| `--voice-polish PRESET` | `raw` | 配音清晰度与 EQ 后期预设：`raw`、`crisp`、`crisp_magnetic`、`ultra_clear` |
| `--voice-speed X` | `1.0` | 基础语速。数值小一点读得更慢，大一点读得更快 |
| `--voice-instructions TEXT` | 空 | 描述希望 Qwen3 怎么念。使用 VoiceDesign 时可描述想生成的音色 |
| `--ambient-clean MODE` | `off` | 户外原声去风噪模式：`off`、`auto` 或 `on` |
| `--vision-model NAME` | `qwen3-vl:8b-instruct` | 用哪个模型看画面 |
| `--llm-model NAME` | `qwen3:30b-instruct` | 写稿模型 |
| `--subtitle-model NAME` | `mlx-community/whisper-large-v3-turbo` | 生成字幕时间轴用的语音识别模型 |
| `--vision-workers N` | `2` | 同时分析几个镜头 |
| `--vision-frames N` | `3` | 每个镜头看几张图 |
| `--vision-dedup X` | `4.0` | 和上一张太相像的图直接跳过（`0` 表示每张都看） |
| `--shot-sensitivity X` | `0.32` | 镜头切分灵敏度；调小切得更碎，调大切得更少 |
| `--narration-style TEXT` | 内置 | 旁白怎么讲，包括叙述视角、口吻和重点 |
| `--narration-preset NAME` | `oral` | 预设旁白口吻：`oral`、`casual`、`literary`、`documentary`、`commentary`，以及旅行/街拍预设 `citywalk`、`travel_vlog`、`street_doc` |
| `--speech-tone TONE` | 跟随预设 | 口语化档位覆盖：`casual`（强口语短句）、`balanced`（自然口播）或 `formal`（书面解说） |
| `--video-context TEXT` | 空 | 视频背景，包括拍摄地、人物以及他们做过或说过的事（批量模式下会套用到整批每条视频） |
| `--prepare-post` | 关 | 选定阶段结束后准备封面、备选标题和简介（仅单视频或已有任务目录） |
| `--narration-amount X` | `0.62` | 调整旁白多少。范围 0.2–1.0，值越小旁白越少 |
| `--max-speedup X` | `1.32` | 旁白过长时允许的最大加速 |
| `--subtitle-timing MODE` | `speech` | `speech` 按配音的实际说话时间对齐字幕，`segments` 使用已有的配音分段时间 |
| `--height N` | 原分辨率 | 输出高度 |
| `--fps N` | 原帧率 | 输出帧率 |
| `--quality LEVEL` | `high` | 成片画质：`high` 最清楚，`balanced` 体积和画质平衡，`small` 文件最小 |
| `--subtitle-size N` | `48` | 字幕字号（输出像素） |
| `--subtitle-chars-per-line N` | 跟随语言（中文 `18` / 英文 `42`） | 每行最多字数 |
| `--subtitle-preset NAME` | 空 | `douyin` / `reels` / `shorts` / `landscape` 安全区预设，覆盖边距 |
| `--subtitle-mode MODE` | `always-on` | `always-on` 将字幕固定在画面上，`selectable` 让观众在播放器里开关 |
| `--subtitle-style STYLE` | `outline` | `outline` 为白字黑描边，`background` 为白字半透明黑底，`plain` 为纯白字 |
| `--subtitle-outline X` | `0` | 描边宽度（输出像素，`outline` 模式），`0` 表示自动，约字号的 6% |
| `--subtitle-background-padding X` | `0` | 文字四周内边距（输出像素，`background` 样式），`0` 表示自动，1920 高时约 6.7 px |
| `--subtitle-margin-bottom N` | `36` | 底部安全边距（输出像素） |
| `--subtitle-margin-left N` | `50` | 左侧安全边距（输出像素） |
| `--subtitle-margin-right N` | `50` | 右侧安全边距（输出像素） |
| `--skip-video-check` | 关 | 跳过成片检查 |
| `--fail-on-warning` | 关 | 成片检查出现警告时也返回退出码 1 |
| `--only STAGES` | 全部 | 只运行指定阶段，逗号分隔，如 `analyze,script`（仅单视频或已有任务目录） |
| `plan` / `batch-plan` | — | 专用只读预览命令：打印将要运行的阶段和缓存状态，不调用模型、不写文件 |
| `--review-script` | 关 | 跑到脚本阶段停下，输出 `script.md` 供人工确认（仅单视频或已有任务目录） |
| `--format json` | `text` | 向标准输出打印机器可读的 JSON 计划（`plan` / `batch-plan`）或执行摘要（含 `workdir`、产物路径、QA 报告与 `next_command`） |
| `--rebuild` | 关 | 重新生成选中的阶段，跳过工作目录缓存和共享缓存的读取（仅单视频或已有任务目录） |
| `--redo-scenes-and-script` | 关 | 重新划分镜头、重新写稿，可复用画面分析和配音缓存（仅单视频或已有任务目录） |
| `--verbose` | 关 | 调试日志 |
| `-q`、`--quiet` | 关 | 隐藏常规进度日志，保留警告、错误和结果 |

各命令都支持 `--ui-language`。其他语言参数是否可用，请查看对应命令的 `--help`。受支持的语言参数可以放在子命令前或后。`--cache-dir DIR` 和 `--no-cache` 控制共享缓存。

[背景音乐和混音](BGM.md) · [进阶配音设置](CONFIGURATION.md#advanced-voiceover)

传入原片文件就制作一条成片。传入源视频文件夹就逐条制作其中的视频。传入选片文件就按入选区间制作。传入已有任务目录就继续该任务。新任务保存在安装时选好的工作区，也可用 `--workspace DIR` 指定本次保存位置。

参数适用范围：

- **仅限单视频或已有任务目录**：`--only`、`--review-script`、`--prepare-post`、`--rebuild`、`--redo-scenes-and-script`。传给文件夹或选片文件时会直接报错。需要单独重跑或审稿时，请指向 `<batch_dir>/jobs/` 下的具体任务目录。
- **仅限已保存的选片文件**：`--source-root`、`--keep-clips`。
- **整批生效**：语言、文案与风格、配音、字幕、背景音乐与混音、画面分析、成片输出以及 QA 参数在传入文件夹或选片文件时都会应用到整批每一条视频。其中 `--video-context` 和 `--background-music FILE` 适合同一场拍摄或希望共用同一首配乐的批次；素材主题各不相同时建议留空。

用同一个原片和相同制作设置重跑 `make` 时，会复用同一个任务。改完旁白或想继续已有任务时，也可直接传入任务目录。`make` 只补做缺失或已过期的步骤。下面的 `output/xxx` 代表已有任务目录。

命令运行时，进度显示在标准错误流（stderr）。`scan` 显示当前视频的相对路径、该阶段的已处理数和总数，有失败时另外显示失败数。文件识别和技术分析按发现的视频计数，内容分析按已有索引条目的原视频计数，拆成多个片段也只算一个原视频。对重复视频分组时，`scan` 显示当前阶段和已用时间。单视频任务显示原片路径和当前阶段，分析和配音按镜头与片段更新计数，复用的结果也计入进度。部分完成的镜头和失败的镜头分别计数。合成先显示输入准备和检查状态，开始编码后显示百分比，成片保存后才显示 100%。长时间没有状态变化时，终端约每 15 秒重复显示当前状态和已用时间。`--quiet` 和 `--format json` 隐藏常规进度。

**迁移旧命令。** `make`、`analyze` 和 `scan` 已移除 `--out`，`make` 和 `analyze` 也移除了旧别名 `--workdir`。新建任务时，用 `--workspace` 指定父目录，从实际执行的 `--format json` 返回中读取 `workdir`。重跑时，把旧命令中 `--out` 或 `--workdir` 指向的已有目录作为位置参数。

常用：

```bash
# 先确认会跑哪些阶段
reachreel plan output/xxx --only analyze,script

# 只重做分析 + 文案，不重新配音
reachreel make output/xxx --only analyze,script

# 只重做字幕和成片
reachreel make output/xxx --only subtitle,mix,render

# 先出脚本，人工确认 script.md 后一键续跑
reachreel make video.mp4 --workspace output --review-script --format json
# 在返回的 workdir 里编辑 script.json，然后用该目录替换下方的 output/xxx
reachreel make output/xxx

# 制作 1080p、每秒 30 帧的英文成片
reachreel make video.mp4 --language en --height 1080 --fps 30
```

`--only` 每个阶段只认一个名字：`probe`、`analyze`、`script`、`voiceover`、`subtitle`、`mix`、`render`、`check-video`。`analyze` 覆盖整个分析过程：先看懂整条片子，再逐个镜头分析。选中的阶段按流水线顺序执行。缺少中间文件时会给出补跑前置阶段的命令。其他写法会直接报错，避免拼错后悄悄跳过步骤。

`make --only` 回显最后一个所选阶段的产物路径。例如，`make --only analyze,script` 回显 `script.json`，随后可用 `reachreel voiceover <workdir>` 接续。依赖命令回显成片路径的脚本应让 `render` 成为最后一个阶段。

### 7.2 `reachreel analyze`

分析分两遍。第一遍从整条片子里抽几张图，判断它是什么类型、给谁看、该用什么方式配旁白，结果写进 `profile.json`。第二遍做镜头检测、抽帧，并逐个镜头分析画面，写出 `scenes.json`。命令回显 `scenes.json`，并保存可由 `reachreel script <workdir>` 接续的工作目录。

```bash
reachreel analyze video.mp4 --workspace output
```

工作目录下的 `manifest.json` 会在 `analysis_elapsed_seconds` 中保存最近一次成功分析的耗时（含两遍分析），单位为秒。加上 `--format json` 也会返回相同的 `elapsed_seconds`，并在 `profile` 中给出整片分析结果的路径。耗时包含检查和复用缓存的时间，`--suggest-cuts` 生成裁剪建议是单独的一步。

用 `scenes.json` 所在的工作目录和文件里的镜头编号，导出分析所依据的原片帧。把下面的 `output/analysis` 换成实际目录。

```bash
reachreel evidence output/analysis --scene 1 --format json
```

打开 JSON 报告列出的图片，按标记的时间码回看原片。写稿或裁剪前，可以把动作描述与原片帧对照核实。导出证据会复用已保存的分析结果，无需调用模型。[镜头分析和证据字段](VIDEO_ANALYSIS_AND_CUTTING.md#scene-evidence-fields)

适合：

- 先看看模型是否看懂画面；
- 先看整条片子是什么类型、旁白会怎么讲（`profile.json`）；
- 复用分析结果，之后再写稿；
- 用 `--shot-sensitivity` 调镜头检测。要用 CLI 补充背景并重做分析，可运行 `reachreel make output/my-job --only analyze --video-context "背景信息"`。

整片这一遍决定的是旁白做法：动作解说、观察式旁白、讲故事、知识讲解，还是干脆不配旁白。`script.json` 会把结论记在 `video_profile` 里，每条旁白都照着它写。如果判断不对，改完 `profile.json` 再运行 `reachreel make <workdir> --only script`，脚本会重新生成。模型看不到的背景可以用 `--video-context "..."` 补上。


<a name="agent-workflow"></a>

#### 让 Agent 调用分析流程

```bash
reachreel inspect list --format json
reachreel inspect describe reel.job.edit --format json
reachreel inspect describe "voice-profile create" --format json
```

第一条命令列出公开能力及完整命令名。后两条命令分别用能力 ID 和带引号的分组命令名查询输入输出结构、注解和标签。可用 `reachreel inspect validate <capability_id> --input request.json` 在执行前校验输入。

先生成旁白脚本，再保存裁剪预览，使脚本版本进入采纳校验。从 `cut_suggestions` 选择 ID 后可试采纳或正式采纳。`suggest-cuts` 与 `edit --preview-only` 均不改动工作目录，正式采纳才会保存裁剪。没有选中的 ID 时直接执行 `make`。检查进程退出码与 QA 的 `summary.exit_code`。

#### 安装 Agent 工作流

仓库的 [ReachReel Skill](https://github.com/reachpub/ReachReel/blob/main/skills/reachreel/SKILL.md) 包含环境检查、审稿、续跑和质量检查的用法。需要让 Agent 直接调用时，先确认它能在终端运行 `reachreel doctor --format json`，并从仓库根目录为所用工具建立链接。

Codex

```bash
mkdir -p ~/.codex/skills
ln -s "$(pwd)/skills/reachreel" ~/.codex/skills/reachreel
```

Claude Code

```bash
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skills/reachreel" ~/.claude/skills/reachreel
```

### 7.3 `reachreel render`

用已有工作目录重新渲染，不重跑画面分析和配音。

```bash
reachreel render output/ski_20261121_203000
```

要改字幕、视频尺寸或编码质量，按需要加上参数。

```bash
reachreel render output/ski_20261121_203000 --subtitle-mode selectable
reachreel render output/ski_20261121_203000 --subtitle-mode always-on --subtitle-style background
reachreel render output/ski_20261121_203000 --subtitle-size 52 --subtitle-margin-bottom 220
reachreel render output/ski_20261121_203000 --height 1080 --fps 30
reachreel render output/ski_20261121_203000 --quality balanced
```

默认沿用任务保存的设置。`--subtitle-mode` 决定观众能否在播放器里关闭字幕。`--subtitle-style` 决定固定在画面上的字幕长什么样。用 `render` 把改动应用到已经生成的成片。

替换原片后先重跑 `analyze`。配音后修改文案或镜头时间点，需重跑 `reachreel voiceover <workdir>`。渲染和导出会检查字幕、混音是否过时，并提示补跑命令。仍可直接编辑 `subtitles.srt` 后重新渲染。渲染成功后会替换成片并清除旧 QA 摘要。编码失败时会保留上一版成片及其报告。

### 7.4 `reachreel doctor`

检查环境：

```bash
reachreel doctor
reachreel doctor --format json
```

`--format json` 输出机器可读报告：`{"ok": true, "checks": [{"id", "label", "value", "status", "required", "ok"}]}`。

检查项：

- Python 版本；
- `ffmpeg` / `ffprobe`；
- `ffmpeg-full` 和 `subtitles` / `sidechaincompress` / `loudnorm` / `blackdetect` / `freezedetect` 滤镜；
- `mlx_audio` / `mlx_whisper` / `misaki`；
- Ollama 是否可达，模型是否已 pull；
- BGM 目录（可选）。

退出码 0 表示必需项都通过。可用 `--voice-engine`（如 `indextts`、`qwen3`）检查指定配音引擎的依赖。

### 7.4a `reachreel voice-profile`

**删除档案前**，用 `reachreel voice-profile show my-host` 核对名称。删除会移除整个已保存的档案目录，包括其中的参考音频。请核对终端在 stderr 显示的目录，默认不删除。如果确认期间目录发生变化，删除会停止。要先检查请求，可运行 `reachreel voice-profile delete my-host --dry-run`。如有其他档案正在保存或删除，请等待其完成。若提示文件夹已保留，请先核对提示路径和原路径中的档案再重试。

在脚本中、单独重定向标准输出或标准错误时，以及使用机器可读输出（含 `--stream` 和 `--strict-stream`）时，必须在本次命令中显式同意，例如 `reachreel voice-profile delete my-host --yes --format json`。`APCORE_CLI_AUTO_APPROVE=1` 不能自动批准删除。提示默认等待 60 秒，`--approval-timeout` 以秒为单位，优先于 `APCORE_CLI_APPROVAL_TIMEOUT`。拒绝或超时都会保留档案。

管理保存在 `data_root/voices/<name>/` 的本地可复用音色档案（克隆或文字设计）。

```bash
reachreel voice-profile list
reachreel voice-profile show my-host
reachreel voice-profile create my-host --audio-path /path/to/clean_voice.wav --transcribe
reachreel voice-profile create travel-host --design "Warm Mandarin male narrator"
reachreel voice-profile delete my-host
```

`create` 常用参数（`--audio-path` 与 `--design` 必须二选一）：

| 参数 | 默认 | 说明 |
|---|---|---|
| `<name>` | 必填 | 档案名（小写字母、数字、`-` 或 `_`） |
| `--audio-path FILE` | 空 | 授权参考录音路径（5–18 秒干净人声） |
| `--design TEXT` | 空 | Qwen3-TTS VoiceDesign 文字描述，用于生成新音色 |
| `--sample-text TEXT` | 空 | 使用 `--design` 生成参考样本时朗读的句子 |
| `--voice-engine ENGINE` | `indextts` | 绑定到档案的默认引擎（`indextts` 或 `qwen3`） |
| `--model NAME` | 空 | 可选的模型覆盖 |
| `--reference-text TEXT` | 空 | 参考录音的准确文本（Qwen3 Base 克隆使用） |
| `--transcribe` | 关 | 使用本地 `mlx-whisper` 自动转写参考录音 |
| `--content-language LANG` | `zh` | 音色主要语言（`zh` 或 `en`） |
| `--voice-polish PRESET` | `crisp` | 默认清晰度与 EQ 预设（`raw`、`crisp`、`crisp_magnetic`、`ultra_clear`） |
| `--speed X` / `--pitch X` | `1.0` / `0.0` | 默认语速倍率与音高偏移（半音） |
| `--temperature X` / `--top-k N` | `0.62` / `25` | 默认采样参数 |
| `--trim-silence` / `--no-trim-silence` | 开 | 导入参考录音时是否裁剪首尾静音 |
| `--master` / `--no-master` | 开 | 导入时是否对参考音频做去浑浊、清晰度 EQ 和响度母带处理 |
| `--notes TEXT` | 空 | 可选备注 |
| `--overwrite` | 关 | 覆盖同名的已有音色档案 |

### 7.4b `reachreel config`

不用去翻设置文件，直接用命令读写。设置文件在系统配置目录（`reachreel config path` 会打印位置），素材在 `~/reach-workspace/reachreel`。

```bash
reachreel config path                      # 设置文件在哪
reachreel config list                      # 所有配置项 + 当前实际生效的值
reachreel config get quality               # 读一项
reachreel config set quality balanced      # 改一项（写入设置文件）
reachreel config set freeze_min_seconds 4  # qa 的项会写进 [qa] 表
reachreel config unset quality             # 删掉，恢复默认
reachreel config edit                      # 用 $EDITOR 打开
reachreel config init --data-dir ~/reels   # 生成设置文件（与 install.sh 相同）
```

`config set` 会先检查配置项名称和取值，写入时保留你的注释和其他配置项，并打印真正生效的值。脚本可用 `config list --format json` 和 `config get --format json`。

### 7.5 阶段级命令

完整跑一遍很慢；改文案、改字幕、换 BGM 时只重做对应阶段：

```bash
# 根据已有的 scenes.json 重新生成文案
reachreel script output/xxx

# 只重新配音 + 重算旁白时间轴
reachreel voiceover output/xxx

# 按实际说话时间重做字幕
reachreel subtitle output/xxx

# 使用已有的配音分段时间来做字幕
reachreel subtitle output/xxx --subtitle-timing segments

# 只重做混音。同一 BGM 目录可复用自动选曲结果。
reachreel mix output/xxx
reachreel mix output/xxx --no-bgm
reachreel mix output/xxx --background-music inputs/bgm/another.mp3

# 只重新渲染
reachreel render output/xxx

# 只跑质量检查
reachreel check-video output/xxx
```

阶段命令以 `manifest.json` 中保存的设置为基础，依次应用 `--config` 中显式设置的字段、环境变量和命令行参数。[配置优先级](CONFIGURATION.md#precedence)

`reachreel script` 会在画面分析设置改变时重新分析镜头。使用 `make --only` 时，需要包含 `analyze,script` 才能应用这些变化。传入新的 `--background-music-dir` 会从该目录重新选曲，显式传入的 `--background-music` 仍优先。

<a name="check-video"></a>

### 7.6 检查成片

把 `make` 打印的任务目录传给 `reachreel check-video`，即可检查成片的画面、声音和字幕。

```bash
reachreel check-video output/my-job
reachreel check-video output/my-job --fail-on-warning
reachreel check-video output/my-job --format json
reachreel check-video output/my-job --config config.toml
```

检查项：

- 成片是否存在、是否有视频/音频流；
- 成片时长与源视频、音视频时长是否一致；
- 综合响度、真峰值；`astats` 满幅样本/Flat factor 削波检查；
- 黑帧、冻结画面（会对比源片，静态长镜头不再误报）；
- 字幕条数、每行字数、行数、时间、重叠、边界；
- 硬字幕实际渲染后的像素边距/超框（`bbox` 测光，非 OCR）；
- 旁白与字幕逐句文本/时间偏差；
- 旁白速度、旁白结束位置；
- BGM 文件是否存在；
- 硬字幕/软字幕模式是否匹配。

`check-video` 使用任务保存的阈值。如需覆盖，在配置文件的 `[qa]` 表中设置阈值，再用 `--config FILE` 指定该文件。未指定的阈值沿用任务保存的值。即使原音色档案已删除，也可以独立检查成片。报告会记录本次使用的阈值。[配置参考](CONFIGURATION.md#10-qa-thresholds)

退出码：

- `0`：通过，或只有警告；
- `1`：有 `fail` 项；
- `--fail-on-warning`：有警告也返回 `1`。

完整报告保存在任务目录的 `qa.json` 里。`make` 默认会检查成片，可用 `--skip-video-check` 跳过本次检查。在 `edit` 和 `import` 中，这些检查参数随 `--update-video` 生效。如果只修改了检查阈值，请使用新配置重新运行 `make`。它会复查现有成片，无需重新渲染。

QA 会校验成片与记录的输入是否一致。更新旁白、字幕或混音后，请按提示补跑对应阶段，再渲染成片并执行 QA。

硬字幕的像素超框检查会按 SRT 时长在 1080p 黑底上渲染一遍字幕层（2–4 fps），通常多花几秒；不需要时可在 `[qa]` 里设 `skip_subtitle_pixels = true`。

### 7.7 `reachreel licenses`

导出工作目录用到的 BGM 授权清单：

```bash
reachreel licenses output/xxx
reachreel licenses output/xxx --output-path /tmp/licenses.md
```

命令从 `manifest.json` 读取 `bgm_metadata`（在 `mix` 阶段由 `inputs/bgm/manifest.json` 写入），并输出 `licenses.md`。如果工作目录是在目录文件出现之前混的音，先重新运行 `reachreel mix output/xxx`。

### 7.8 `reachreel cache`

共享缓存默认在平台缓存目录（macOS 为 `~/Library/Caches/reachreel`），同一素材/同一段文本换工作目录时可以复用画面分析和 TTS 音频。如果旧的 `~/.cache/reachreel` 存在且新目录不存在，则继续使用旧目录。

```bash
reachreel cache info
reachreel cache clean --preview
reachreel cache clean --yes
```

`cache info` 显示位置、文件数和大小；`cache clean` 不加 `--yes` 不会删除，加 `--preview` 只预览。

单次运行关闭共享缓存（全局参数放在子命令前面）：

```bash
reachreel --no-cache run video.mp4 --workspace output
reachreel --cache-dir /tmp/rr-cache run video.mp4
```

### 7.9 `reachreel status`

检查已有工作目录的各阶段状态（`ok` 已完成、`stale` 输入已变需重跑、`missing` 缺失）、`script.json` 是否被手动编辑、最新 QA 状态，以及下一步可执行命令：

```bash
reachreel status output/xxx
reachreel status output/xxx --format json
```

加 `--format json` 会输出机器可读的结构化报告（包含 `complete`、`video`、`settings`、`script_edited`、`stages`、`artifacts`、`quality_flags`、`qa`、`next_stage` 与 `next_command`），适合脚本集成或让 Codex 等 AI Agent 接续与排查已有任务。

---

<a name="scan-and-pick"></a>

### 7.10 `reachreel scan`

```text
reachreel scan <source-video-folder> [--basic]
```

剪辑前用 `scan` 为原始素材目录建索引。

```bash
reachreel scan ~/Footage/Trip --basic
reachreel scan ~/Footage/Trip --workspace ~/Editing --content-language en
```

打开索引目录中的 `review.html`，即可播放可用的原片，按时间核对缩略图、画质标记、重复镜头和语义速览。已有缩略图离线也能查看。播放时需要能访问原片，且浏览器支持该视频格式。ReachReel 只读原片，自动跳过照片，并把与照片同名的短视频标为实况伴生视频。

| 参数 | 行为 |
|---|---|
| `--workspace DIR` | 将索引写入 `DIR/catalogs/<source_name>/`。内置父目录为 `<CWD>/output` |
| `--basic` | 只做基础扫描，检查模糊、黑屏和重复镜头，并估计是否有人声 |
| `--include-live-photos` | 将满足基础画面要求的实况伴生视频纳入语义速览 |
| `--long-clip-split-seconds N` | 对超过 `N` 秒的视频按场景建索引。默认每个视频对应一条记录 |
| `--content-language zh\|en`、`--vision-model MODEL` | 设置语义描述语言和 Ollama 模型 |
| `--refresh` | 刷新分析缓存，保留 `catalog.json` 中的 `user_curation` |
| `-q`、`--format json` | 分别隐藏常规日志和以 JSON 返回路径、计数及耗时 |

打开索引目录中的 `catalog.json`，可在 `summary` 里查看本次扫描的耗时，单位为秒。`video_elapsed_seconds` 按相对路径记录每个原视频的处理耗时，`elapsed_seconds` 记录整批总耗时。总耗时包含查找素材和整批共用的处理，计时截至写入 `catalog.json` 和 `review.html` 之前，并扣除等待确认的时间。每次复扫都记录当次的实际耗时，包含检查缓存的用时。

扫描脚本可从 `--format json` 返回中读取 `catalog_dir`。旧版自定义目录可以继续传给 `pick`。如果要复扫并保留已有标注，请先把整个索引目录移到 `DIR/catalogs/<source_name>/`，再用 `scan --workspace DIR`。

要把索引和素材放在一起，用 `reachreel scan ./Trip --workspace ./Trip`，索引会写到 `./Trip/catalogs/Trip/`。从旧版 `--in-place` 迁移时，先把原来的 `./Trip/.reachreel/` 整体移到 `./Trip/catalogs/Trip/`，再复扫即可保留已有标注。

`--basic` 无需视觉模型。普通扫描还会给符合条件的视频或场景生成内容摘要和标签，已有结果时直接复用。单条速览请求超时或服务暂时出错时，该条的技术体检结果仍然可用，扫描会继续处理后续素材。`catalog.json` 按原片时间记录抽样发现的黑场和静止区间。语音指标估算采样音频中是否存在类似语音的活动。素材改名后，使用同一索引目录即可复用结果。

### 7.11 `reachreel pick`

断开素材盘后也可查询已保存的索引。打开 `pick` 打印的 `review.html`，可查看每组选片的缩略图和入选理由。用 `--name` 保存多组选片。脚本可加 `--format json`，从返回的 `output` 读取选片文件路径。

```bash
reachreel pick ~/Editing/catalogs/Trip --theme "sunset seaside" --best-per-group --top 12 --name sunset
reachreel pick ~/Editing/catalogs/Trip --theme "sunset seaside" --export-for-editing ~/Editing/bundle
reachreel pick ~/Editing/catalogs/Trip --preset all --name delivery --source-root /Volumes/TravelSSD/Trip \
  --handoff-mode copy --handoff-dir ~/Editing/shortlist --export-for-editing ~/Editing/bundle --video-format mov
```

| 参数 | 行为 |
|---|---|
| `--theme TEXT` | 匹配索引文本与素材路径。英文按完整单词匹配，中文查询可省略空格 |
| `--preset broll\|vlog\|all` | 默认 `broll` 对空镜的画质要求更严，`vlog` 容许更多手持和静止镜头，`all` 跳过预设阈值 |
| `--quality pick\|keep\|all` | 精确匹配推荐档位，或保留所有档位和未分档素材 |
| `--exclude-flags FLAGS` | 排除指定画质标记，如 `blurry,severe_shake,too_short` |
| `--best-per-group`、`--top N` | 每组保留符合条件的最佳镜头，并限制最终选片数量 |
| `--orientation vertical\|horizontal`、`--no-people` | 按显示方向筛选，或仅保留语义速览确认无人的素材 |
| `--speech`、`--no-speech` | 按索引中的语音活动估计筛选。未知值不会入选这两类 |
| `--rerank` | 用本地语言模型精排最多 24 条候选。与 `--best-per-group` 同用时，先按组各取一个镜头。模型不可用时继续使用常规筛选 |

人工 `user_curation` 优先于模型推荐。人工标记为排除的片段不会入选。扫描时传入 `--include-live-photos` 后，实况伴生视频才会进入默认候选。

`--handoff-mode symlink --handoff-dir DIR` 为原片创建软链接，`--handoff-mode copy --handoff-dir DIR` 复制原片。两种方式均保留相对路径，同一原片有多段入选时也只交接一次。素材盘重新挂载后，传入 `--source-root DIR` 重连。ReachReel 会核对内容指纹，也可在该目录下定位已改名的原片。

`--export-for-editing DIR` 将入选视频或分段编码为统一规格，有原声时保留，并清除位置元数据。`timeline.xml` 可用于 Premiere Pro 和 DaVinci Resolve，`timeline.fcpxml` 可用于 Final Cut Pro；剪映或 CapCut 可直接导入 `clips/` 下的素材文件。文件名按选片顺序生成，例如 `0001_Dunes.mp4`，其中 `Dunes` 来自索引记录的原片文件名。默认 MP4 使用 H.264/AAC，MOV 使用 ProRes 422 和 PCM。交接目录须为源素材树之外的新目录或空目录。只运行挑片时，全程无需打开或解码原片。

<a name="batch-production"></a>

### 7.12 批量制作

在任意目录均可运行下方命令。根据你手头的视频文件夹或 `pick` 保存的选片文件选择用法。

#### 视频已放进同一个文件夹

把 `$HOME/Movies/videos` 换成存放原片的文件夹。

```bash
reachreel make "$HOME/Movies/videos"
```

如果原片已经放在别的文件夹，在终端输入 `reachreel make`，按一次空格，再从访达把那个文件夹拖进终端。ReachReel 会自动读取安装时保存的设置。用 `reachreel plan` 可以先预览会处理哪些视频。

#### 先挑片，再审片和制作

以 `videos` 文件夹和默认工作区为例。先扫描素材，再从每组重复镜头中挑一条。

```bash
reachreel scan "$HOME/Movies/videos" --basic
reachreel pick "$HOME/reach-workspace/reachreel/output/catalogs/videos" --best-per-group
```

如果你选了别的工作区，把该工作区下的索引目录传给 `pick`。打开终端打印的 `review.html`，取消勾选不想制作的片段，点 **复制制作命令**，再粘贴到终端运行。ReachReel 会按入选顺序制作勾选的片段，并保留各自的原片区间。

复制的命令包含这次勾选结果，原片和原选片文件继续保留。勾选的原片找不到时，ReachReel 会报告这条失败，并继续处理其他条目。如果想在访达里审片，可以用 `pick --handoff-mode copy --handoff-dir shortlist` 复制入选原片，把不合适的副本移出 `shortlist`，再运行 `reachreel make shortlist`。要保留长视频中的入选区间，请使用网页审片。

#### 找到成片

每条素材各生成一个 MP4。在浏览器打开 `batch.html` 可以逐条播放成片，有已保存的任务帧时也会显示封面。页面还可查看视频方向、文案口吻和选择理由，打开已有的旁白稿与成片检查，并标出未加旁白、错误和可播放的接点预览。命令会打印网页、成片和机器可读报告 `batch.json` 的路径，默认都在 `output/batches/` 下。

#### 其他选项和返工

- 传入文件夹时，ReachReel 也会查找子文件夹里的视频，并跳过软链接和已有的 ReachReel 任务目录。选片所用的素材盘换了挂载位置时，加 `--source-root /Volumes/TravelSSD/Trip`，按内容指纹重新定位原片。
- 用 `--config FILE` 指定另一份配置，也可用 `--content-language en`、`--voice`、`--subtitle-mode selectable` 或 `--no-bgm` 调整整批设置。用 `reachreel make --help` 查看全部选项，用 `--workspace DIR` 选择本次的工作区。
- 传入 `--video-context` 或 `--background-music FILE` 等整批制作参数时，会应用到该批次里的每一条视频。单任务流程控制参数（`--only`、`--review-script`、`--prepare-post`、`--rebuild`、`--redo-scenes-and-script`）不能直接用于整个文件夹或选片文件；如需对其中某一条单独审稿或重跑阶段，请直接把 `<batch_dir>/jobs/` 下对应的任务目录传给 `reachreel make`。
- 批次报告逐条列出任务目录 `workdir`、成片路径 `output`、质检摘要及错误信息。若画面证据不足以生成旁白，该片段会标为 `no_grounded_narration`。MP4 保存在 `jobs/` 下各自的任务目录，可用 `reachreel studio --workspace <batch_dir>/jobs --open` 集中查看。
- 某条失败后，批次继续制作其他条目，并以退出码 1 结束。根据报告定位任务，修好素材或任务设置后重跑同一条命令。当前有效的结果会复用，缺失或过期的阶段会按任务续跑。修改整批制作设置会创建另一组任务，已有结果仍保留在磁盘上。用 `--fail-on-warning` 将质检警告判为失败，或加 `--format json` 将报告输出到 stdout。

<a name="automatic-production"></a>

### 7.13 `reachreel run`

想让 ReachReel 一步完成扫描、挑片和制作时，用 `run`。它会从每组重复镜头里选出符合条件的最佳一条，并按已保存的设置自动逐条出片。

```text
reachreel run <source-video-folder> [--basic] [--theme TEXT] [--preset PRESET] [--top N]
```

```bash
reachreel run "$HOME/Movies/videos"
```

`run` 接受源视频文件夹。制作单个视频或继续已有任务请用 `reachreel make`。用 `reachreel batch-plan` 预览执行步骤。整片分析会建议视频方向和文案口吻，给出理由，并建议怎样给画面、原声与旁白留空间。自动写稿按这个方向走，结果可在 `batch.html` 查看。用 `--video-context` 提供真实背景或你本人的感受，用 `--narration-style` 覆盖措辞和叙述视角，用 `--narration-amount` 调整旁白量。配音、字幕、配乐与画面分析可通过 `--config FILE` 配置。

自动选择的文案口吻用于指导写稿。你可以用 `--narration-style` 改写法，用 `--voice-style` 调整配音的朗读听感。

| 文案口吻 | 适用场景 |
| --- | --- |
| 克制观察 | 风景、光线、天气或街头日常，适合给画面留空间 |
| 朋友聊天 | 轻松的旅行记录和日常随拍 |
| 讲故事 | 一次到访或一个事件，镜头之间有清楚的主线 |
| 克制文艺 | 几处具体细节就能带出氛围的风景片 |
| 纪实口吻 | 需要平实交代的人物、地点或事件 |
| 通俗讲解 | 现有依据足以回答观众可能提出的问题 |
| 冷幽默 | 画面本身有趣味反差，或博主明确想要逗趣 |
| 正式新闻稿 | 有明确报道价值、事实可核实的事件 |
| 现场评述 | 竞技中会改变局面或结果的关键时刻 |
| 步骤指引 | 观众可以按步骤学做的技巧或流程 |

当画面和原声已经足够，或者时长内放不下有依据的旁白时，ReachReel 可以直接输出无新增旁白的成片。

#### 把相关素材剪成一条视频

先预览自动合剪，再使用同一个工作区制作。

```bash
reachreel batch-plan "$HOME/Movies/videos" --auto-join
reachreel run "$HOME/Movies/videos" --auto-join
```

`--auto-join` 会把拍摄时间接近、素材索引显示主体一致的两三条入选镜头合剪。依据不足的素材各自出片。合剪沿用每条素材入选的范围。工作区已有这批素材的扫描结果时，预览会显示分组、顺序、原片范围和预计时长。尚未扫描时，预览显示将要执行的步骤。

想自己选素材，就按成片顺序重复填写 `--join-clips FILE[:START-END]`。文件路径相对于素材文件夹。只保留文件中的一段时，在冒号后填写起止时间，支持秒数、`MM:SS` 或 `HH:MM:SS`。下面的命令保留街角镜头的全段，再接上缆车转弯镜头的第 2.5 至第 9 秒。用 `reachreel batch-plan` 可以先预览。

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4" \
  --join-clips "cable car turn.mp4:2.5-9"
```

每个配旁白的合剪组分析一次，写一份旁白，输出一条成片。打开打印出的 `batch.html` 就能播放并查看风格建议。合剪任务的 `manifest.json` 记录各原片、保留范围及拼接后的对应时间。可以用 `reachreel make <workdir>` 继续合剪任务，也可以在该任务上使用现有的裁剪命令。

#### 播放接点预览，保留原声出片

加上 `--preview-joins` 导出各接点两侧带原声的可播放片段。测到接点前后有一小段静音时，报告可能给出前段提前结束或后段延迟开始的时间。适合的接点还会单独输出一个特写版本，先看对照再决定怎么剪。

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4" --join-clips "cable car turn.mp4" \
  --join-audio-fade 0.1 --preview-joins
```

用 `--edit-only` 直接出保留原声的 MP4，跳过旁白、配音、字幕和配乐。手动指定片段时只需要原片和 FFmpeg。用 `--join-audio-fade SECONDS` 让接点两边的原声短暂交叠，范围为 0–1 秒，默认 0，画面剪点仍在选定帧上。预览建议调整静音边缘时，修改对应 `--join-clips` 的起止时间。

手动合剪时，用 `--join-details` JSON 明确采用一段特写。接点从 1 编号，`x` 和 `y` 是成片画布上 0–1 的中心位置，`zoom` 大于 1 且最多 3，`duration` 最多 3 秒，从后段保留区间的开头算起。

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4:1.1-10.8" --join-clips "cable car turn.mp4:0.2-9.033" \
  --edit-only --join-audio-fade 0.1 \
  --join-details '[{"join":1,"x":0.74,"y":0.71,"zoom":1.714,"seconds":0.933}]'
```

#### 剪辑参数速查

| 你想做什么 | 用哪个命令和参数 |
|---|---|
| 自动将相关镜头分组 | `batch-plan SOURCE --auto-join` 在已有扫描结果时显示分组。确认后运行 `run SOURCE --auto-join` 即可制作。 |
| 自己指定原片、顺序和入点出点 | `run SOURCE --join-clips FILE[:START-END] ...`。每段重复填一次 `--join-clips`。同一次运行在 `--join-clips` 和 `--auto-join` 中选一个。 |
| 播放接点或让接点更自然 | `run --preview-joins` 导出短片，`--join-audio-fade` 让原声交叠，`--join-details` 采纳手动合剪的特写。 |
| 只剪辑、保留原声 | `run --edit-only` 直接出 MP4。 |
| 保留或删去已有任务的部分画面 | `edit WORKDIR --keep-ranges RANGES`、`--remove-ranges RANGES` 或 `--trim-black-edges`。用 `--reset-cuts` 恢复到任务的完整输入。 |
| 查找并核对可剪的地方 | `suggest-cuts WORKDIR --format json` 列出建议。用 `evidence WORKDIR --mode cut --cut-suggestions-path FILE --cut-id ID` 看裁剪前后，再将同一文件交给 `edit --cut-suggestions-path FILE --accept-cuts ID` 保存所选建议。 |
| 预览、出片或撤销 | `edit --preview-only` 检查会改什么，`--update-video` 保存并更新成片，`undo WORKDIR` 恢复上一次编辑快照。 |
| 调整措辞或原声 | 写稿时用 `--narration-style`、`--narration-amount` 和 `--video-context`。已有任务可用 `mix --original-audio-volume` 调原声、用 `--no-bgm` 关闭配乐，再用 `make` 更新成片。 |
| 在剪辑软件精修接点 | 用 `export WORKDIR` 生成[剪辑素材包](#editor-export)，交给编辑软件继续处理。 |

合剪画面使用硬切。自动合剪只把同一画面方向的素材归为一组。手动合剪以第一段素材确定画布，其余素材按比例适配，必要时留边。`batch-plan` 显示剪辑计划。对合剪任务使用 `edit` 时，裁剪范围按尚未进一步裁剪的拼接源计时。通过 `manifest.json` 可以查到对应的各原片时间。

## 8. 输出目录

```text
output/<视频名>_<任务编号>/
├── video_narrated.mp4 # 成片
├── edit/              # 可选的剪辑素材包（reachreel export）
├── subtitles.srt      # 字幕（软字幕/兼容）
├── subtitles.ass      # 硬字幕布局（PlayRes = 输出分辨率）
├── script.json        # 分段解说词（可编辑）
├── script.md          # 可选的审稿预览，包含镜头证据
├── profile.json       # 整片分析：类型、观众、旁白做法
├── scenes.json        # 镜头 + 画面分析
├── vlm_cache.json     # 画面分析断点缓存
├── timeline.json      # 旁白落点
├── narration.wav      # 纯旁白轨 48k
├── mix.wav            # 旁白 + 原声 + BGM
├── bgm_loop.wav       # 循环后的 BGM
├── manifest.json      # 参数、统计、render_settings
├── review.md          # 文案/落点速览
├── qa.json            # 质量检查结果
├── licenses.md        # BGM 授权清单（reachreel licenses）
├── frames/            # 抽出的关键帧
└── tts/               # 每段配音 wav
```

成片自动使用 `<源文件名>_narrated.mp4`，例如 `video.mov` 生成 `video_narrated.mp4`。脚本应读取 `manifest.json` 的 `output`，或从 `status --format json` 读取 `artifacts.output`。旧任务可继续读取 `final.mp4`，重新渲染后任务记录会指向新文件名。

### `script.json`

```json
{
  "segments": [
    {
      "id": 1,
      "scene_ids": [1, 2],
      "text": "第一段旁白。",
      "audio_path": "",
      "duration": 0.0,
      "start": 0.0,
      "end": 0.0,
      "tts_speed": 1.0
    }
  ]
}
```

`audio_path`、`duration`、`start`、`end` 由程序回填；你只需要改 `text` 和 `scene_ids`。

### `manifest.json`

记录：

- 视频信息；
- 本次模型、音色、BGM；
- `no_bgm`（此任务是否明确禁用 BGM）；
- 场景数、旁白段数、字数；
- 旁白时间轴；
- `render_settings`（`render` 命令会复用）；
- `qa`（最近一次 QA 汇总）。

---

## 9. 调参配方

### 9.1 更像旅行 Vlog（少旁白、多环境声）

```bash
reachreel make video.mp4 --language zh --narration-amount 0.4 --narration-style "轻松、口语化，像和朋友边走边聊"
```

### 9.2 更像纪录片（旁白更满、更稳）

```bash
reachreel make video.mp4 --language zh --narration-amount 0.75 --narration-style "克制、客观、有画面感，不煽情"
```

### 9.3 4K 素材快速出片

```bash
reachreel make 4k.mp4 --height 1080 --fps 30 --vision-workers 2
```

### 9.4 竖屏短视频

```bash
reachreel make portrait.mov --height 1920 --fps 30 --subtitle-size 56 --subtitle-chars-per-line 14
```

### 9.5 低内存机器

```bash
reachreel make video.mp4 \
  --vision-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b \
  --vision-workers 1 \
  --vision-frames 2
```

### 9.6 不加背景音乐

```bash
reachreel make video.mp4 --no-bgm
```

工作目录会为 `make` 和 `edit --update-video` 保留这项设置。需要重新添加音乐时，运行 `reachreel mix output/xxx --background-music track.wav` 或导入一条 BGM。

### 9.7 只要字幕，不要配音

目前没有单独的“只出字幕”命令；可以：

```bash
reachreel analyze video.mp4 --workspace output
```

然后基于 `scenes.json` 自己写 SRT，或用 `subtitle_text="asr"` 跑一遍。后续会加 `--subtitle-only`。

### 9.8 文件太大

```bash
reachreel render output/xxx --quality balanced
```

CRF 越大文件越小、画质越低。默认 18，建议 20–23。

---

## 10. 人工校对与返工

### 10.1 改文案

加上 `--review-script` 会生成 `script.md`。开始和结束列显示预计成片旁白时间，证据列显示镜头事实的原片时间码。报告另有待核对动作及原片区间，裁剪后只显示完整证据区间落在同一个保留片段内的候选。自动写稿使用有独立证据的动作，改写须再次核对动作原文。其他自动生成的旁白分句需匹配关联镜头或 `--video-context` 所提供的背景事实。需要调整时，编辑下面的文件。

```text
output/xxx/script.json
```

修改 `text` 并保存，然后把已有工作目录传给 `make`。

```bash
reachreel make output/xxx
```

程序会：

- 复用 `scenes.json` / 画面分析缓存；
- 读取你改过的 `script.json`；
- 按新文本重新 TTS；
- 重做时间轴、字幕、混音、渲染。

渲染完成后，`review.md` 并排显示实测的成片旁白时间和原片镜头时间码。

裁剪后时长不足以容纳完整的画面描述时，ReachReel 可以采用能独立成句的较短事实，也可以从一条现有观察提炼短句，再独立核查短句是否保留原意。若可用时长内没有合适的有据句子，`reachreel script --format json` 和 `reachreel status --format json` 会返回 `narration_status: no_grounded_narration`。使用 `reachreel make` 可以渲染无旁白和旁白字幕的版本。原声和已选配乐仍按正常的混音设置处理。

也可以分步做，避免一次跑完整条：

```bash
reachreel voiceover   output/xxx  # 按新文案重新配音
reachreel subtitle    output/xxx  # 重做字幕
reachreel mix         output/xxx  # 重做混音
reachreel render      output/xxx  # 重新渲染
reachreel check-video output/xxx  # 质量检查
reachreel licenses    output/xxx  # 导出 BGM 授权清单
reachreel cache info             # 共享缓存位置和大小
```

正常续跑会保留人工修改过的文案。`--video-context`、`--narration-preset` 等写稿输入改变时，带生成记录且未被编辑的文案会重新生成。需要主动替换草稿时，执行 `reachreel script <workdir>`，或在 `make --only` 中显式选择 `script`。执行写稿阶段时，`--rebuild` 和 `--redo-scenes-and-script` 也可能替换已有文案。

如果请求的内容语言与带生成记录的人工改稿不同，续跑会在替换稿件或配音前停下。要切到新生成的英文文案，可显式执行 `reachreel script <workdir> --content-language en`。如果旧任务保存了固定的配音语言，重新生成稿件后，用 `reachreel make <workdir> --voice-language ""` 让配音重新跟随旁白稿的语言。

如果任务已是最新，先运行 `reachreel voiceover <workdir> --voice-language ""` 重新生成配音，再运行 `reachreel make <workdir>` 更新成片。

配音后可在 `review.md` 中查看实测时长超出关联镜头可用时间的段落。缩短对应句子，再重做配音并检查新的成片。

### 10.2 只改字幕

编辑 `output/xxx/subtitles.srt`，然后：

```bash
reachreel render output/xxx
```

`render` 使用现有的 `mix.wav` 和编辑后的 SRT。硬字幕模式会重新生成 `subtitles.ass`，软字幕模式会更新字幕轨。

<a id="export-translated-subtitles"></a>

#### 导出其他语言的独立字幕

在已经生成 `subtitles.srt` 的任务上运行下面的命令。如果缺少字幕文件，先运行 `reachreel subtitle "/path/to/job"`。

```bash
reachreel translate-subtitles "/path/to/job" --target-language en
reachreel translate-subtitles "/path/to/job" --target-language ja
reachreel render "/path/to/job" --subtitle-mode selectable
```

每次翻译使用配置的 Ollama 语言模型，在任务目录下保存一份 UTF-8 字幕文件，例如 `subtitles.en.srt` 或 `subtitles.ja.srt`。译文沿用原字幕的时间码。每种目标语言运行一次命令。语言标签可以包含语言、可选的文字体系和地区，例如 `zh-Hant-TW`。原文字幕保存在 `subtitles.srt`。

渲染命令会更新 MP4，画面上不会烧录字幕，原文字幕以可开关的轨道内嵌。在 YouTube Studio 中上传一次 MP4，再按语言分别添加 SRT。如果需要烧录原文字幕，渲染时使用 `--subtitle-mode always-on`。

如果模型返回了其他语言，命令会报错退出，并保留这个语言标签下已有的 SRT。要替换旧版本导出的错语言文件，请重新运行翻译命令。如果反复报错，请核对目标语言标签，或在[配置](CONFIGURATION.md)中把 `llm_model` 改为另一个已安装的 Ollama 模型。

可导出的语言以本机识别器支持的范围为准。校验针对主要语言，极短的字幕可能难以判断。请自行检查地区用词和文字体系是否符合要求。

上传前请检查译文。修改或重新生成原文 SRT 后，重新运行翻译命令即可覆盖对应语言的导出文件。任务清单在 `subtitle_translations` 下记录每份译文的文件名、原文文件指纹和模型。

### 10.3 全部重做

```bash
reachreel make output/xxx --rebuild
```

会重新抽帧、分析画面、写稿、配音和渲染。画面分析和 TTS 都会跳过工作目录及共享缓存的读取。

### 10.4 重新划分镜头和写稿

```bash
reachreel make output/xxx --redo-scenes-and-script
```

重新检测镜头并写稿。已有的画面分析和配音符合本次设置时可以复用。

### 10.5 调整背景音乐和原声音量

想压低背景音乐、让原声更明显，可以先用 `mix` 保存新的音量，再用 `make` 更新成片。

```bash
reachreel mix output/xxx --background-music-volume 0.15 --original-audio-volume 0.22
reachreel make output/xxx
```

[更多背景音乐与混音参数](BGM.md)

<a name="editor-export"></a>

### 10.6 导出到剪辑软件

原片、`narration.wav` 和 `subtitles.srt` 就绪后即可导出。`export` 读取现有工作目录，通过 FFmpeg 在本地生成素材包。

```bash
reachreel export output/my-job
```

剪辑素材包在 `output/my-job/edit`。默认在剪辑时间线上放入完整的 `narration.wav`，作为一条音频片段。

如果想在支持 XML 时间线的剪辑软件里单独拖动每段旁白，加上 `--split-narration`。用 `--output-dir` 把这个版本另存到新目录。

```bash
reachreel export output/my-job --split-narration --output-dir output/my-job-split
```

每个可用的旁白分段都会作为独立片段放在时间线上，对应的 WAV 文件在 `segments/` 里。没有可用分段时，时间线会使用整条旁白。两种导出方式都包含完整的 `narration.wav`。要把调整后的位置带回 ReachReel，可从剪辑软件导出 XML，再用 `reachreel import --timeline` 导回。

| 剪辑软件 | 导入方式 |
|---|---|
| Premiere Pro、DaVinci Resolve | 导入 `timeline.xml`（Final Cut Pro 7 XML） |
| Final Cut Pro | 通过「文件 → 导入 → XML」导入 `timeline.fcpxml`（FCPXML 1.9） |
| 剪映 / CapCut 桌面版 | 导入 `video.mp4`，再通过字幕菜单导入 `subtitles.srt`。如需独立编辑旁白，将视频静音，再把 `narration.wav` 对齐到时间线起点。 |

XML 时间线使用视频画面，并把旁白单独放置。导入 `subtitles.srt` 即可编辑字幕。如果素材包内有 `mix.wav`，可用它替换旁白轨，听到已有的旁白、原声与 BGM 混音。交付时请传整个目录。如果移动了目录，在剪辑软件中重新链接新目录下的视频和旁白文件。

剪辑软件需要 MOV、特定帧率，或需要替换已有素材包时，按需选择下面的命令。

```bash
reachreel export output/my-job --video-format mov --output-dir output/my-job-prores
reachreel export output/my-job --fps 30 --output-dir output/my-job-30fps
reachreel export output/my-job --overwrite
```

MP4 使用 H.264 和 AAC，MOV 使用 ProRes 422 和 PCM。两种视频均不压制 ReachReel 字幕，并按工作目录的设置处理输出高度和帧率，生成恒定帧率视频。已有完整混音时，视频带完整混音。尚未混音时，视频带旁白。导出支持整数帧率及标准分数帧率 23.976、29.97、59.94 和 119.88 fps。

交付前在接收方使用的剪辑软件中验证导入。核对片段时长、帧率、旁白和字幕的对齐，以及移动素材包后能否重新链接素材。

<a name="edit-job"></a>

### 10.7 改旁白或裁剪原片

`reachreel edit` 默认把修改保存到已有任务。想在同一条命令里更新成片，加上 `--update-video`。也可以先保存几项修改，再用 `reachreel make` 一起出片。想先看看会改什么，加上 `--preview-only`。

修改文案时**不用从头重跑**：ReachReel 只会重跑 `tts` → `subtitles` → `mix` → `render` → `qa`，不会重新分析画面或写稿。配音按段缓存，没改过的段落会直接复用已有音频，只重新合成改动的那一段。如果你想在浏览器里点选修改、先试听单段配音再出片，也可以直接运行 `reachreel studio --open`（见 [10.9 在 Studio 里制作视频](#open-studio)）。

`edit` 和 `import` 默认使用任务已保存的旁白和配音语言。用 `--ui-language` 切换终端提示的语言。加了 `--update-video` 时，可用 `--cache-dir` 指定共享缓存目录，或用 `--no-cache` 跳过共享缓存。

示例中的 `output/my-job` 是已有任务的目录路径。如果已经在 `output` 目录里，可以把路径写成 `my-job`。

改一句旁白时，先在 `script.md` 或 `script.json` 里找到段落编号，再用 `--segment-id` 选中这一段。

```bash
reachreel edit output/my-job --segment-id 3 --text "我们沿着河往前走。" --update-video
```

要裁掉开头两秒，在 `--remove-ranges` 里填**原片**的时间区间。想只保留指定区间，用 `--keep-ranges`。裁剪记录保存在任务的 `cuts.json` 里。

```bash
reachreel edit output/my-job --remove-ranges "0-2" --preview-only
reachreel edit output/my-job --remove-ranges "0-2" --update-video
```

#### 跳过或恢复一段旁白

用段落编号搭配 `--no-enabled`，就可以在配音和字幕里跳过它。想加回来时，对同一编号使用 `--enabled`。

```bash
reachreel edit output/my-job --segment-id 6 --no-enabled --update-video
reachreel edit output/my-job --segment-id 6 --enabled --update-video
```

如果为某一段导入过录音，可以用 `--use-generated-voiceover` 切回自动配音。ReachReel 会按这一段的文案和音色设置生成配音。

```bash
reachreel edit output/my-job --segment-id 3 --use-generated-voiceover --update-video
```

#### 更多编辑用法

`--segment-start` 设置这一段旁白在**成片**里的起点，填 `auto` 恢复自动定位。`--voice-volume-db` 以分贝调整单段音量。`--voice-speed` 和 `--voice-instructions` 也只作用于所选段落。

```bash
# 在使用 Kokoro 中文配音的任务中调整一段的音色、语速、起点和音量
reachreel edit output/my-job \
  --segment-id 3 \
  --voice zf_xiaoni --voice-speed 1.05 --segment-start 14.5 --voice-volume-db 1.5 \
  --update-video

# 恢复第 3 段的自动落点
reachreel edit output/my-job --segment-id 3 --segment-start auto --update-video

# 保留原片中的两个区间，或恢复完整原片
reachreel edit output/my-job --keep-ranges 2.0-34.5,41.0-88.0 --update-video
reachreel edit output/my-job --reset-cuts --update-video

# 撤销上一次微调（从 .history/ 恢复 script.json 与 cuts.json）
reachreel undo output/my-job --update-video
```

#### 裁掉原片首尾黑场

```bash
reachreel edit output/my-job --trim-black-edges --preview-only
reachreel edit output/my-job --trim-black-edges --update-video
```

`--trim-black-edges` 检测原片首尾持续至少 0.5 秒的黑场，保留检测到的淡入淡出，裁掉其余首尾黑场。探测媒体后即可使用，已有的裁剪和原片中段会保留。预览时加上 `--format json`，可在 `cut_suggestions` 中查看原片时间范围与原因。保存修改时，保留范围写入 `cuts.json`。

#### 检查并采纳裁剪建议

`reachreel suggest-cuts` 会为已确认动作前后或动作之间的静音静止段生成裁剪建议。先保存建议，再预览选中的裁剪，最后采纳并更新成片。把示例里的 `head` 换成建议文件中列出的编号。

```bash
reachreel suggest-cuts output/my-job --format json > cut-suggestions.json
reachreel edit output/my-job --cut-suggestions-path cut-suggestions.json --accept-cuts head --preview-only
reachreel edit output/my-job --cut-suggestions-path cut-suggestions.json --accept-cuts head --update-video
```

想在采纳前看原片和裁后的接点，可以用同一份建议文件和编号导出对照片段。

```bash
reachreel evidence output/my-job --mode cut --cut-suggestions-path cut-suggestions.json --cut-id head --format json
```

处理新视频时，`reachreel analyze input.mp4 --workspace output --suggest-cuts --format json` 会把建议一起放进分析结果。将上面命令里的 `output/my-job` 换成返回的 `workdir`。

采纳前先播放两段对照片段。对照保留了原声，可以检查接点是否保留了你需要的动作和声音。要从同一份建议文件选择多条裁剪，可以重复传入 `--accept-cuts`，每次使用不同编号。如果预览提示旁白时间冲突，先重新生成或导入受影响段落的配音，再次预览。修改稿件或裁剪范围后，或者采纳一条建议后，需重新生成建议。

采纳裁剪并渲染后，可以从成片导出剪接点和片头片尾裁剪处的实际画面及混音：

```bash
reachreel evidence output/my-job --mode rendered_cuts --format json
```

打开报告列出的视频片段，核对成片接点的画面与声音。用 `reachreel check-video output/my-job` 检查完整成片。[裁剪建议和证据字段](VIDEO_ANALYSIS_AND_CUTTING.md#cut-evidence-fields)

要调整整个视频的字幕样式和背景音乐音量，可以用 `reachreel make output/my-job --subtitle-size 52 --background-music-volume 0.14`。

<a name="import-edits"></a>

### 10.8 导回字幕、音频或剪辑时间线

`reachreel import` 默认把外部改好的文件保存到任务。想把导入结果用到成片里，加上 `--update-video`。下面的命令会导回修好的 SRT 字幕并更新成片。更改 `--subtitle-preset` 会保留导入的 SRT 文本。导入整段旁白也会完成当前文稿待执行的配音步骤。

```bash
reachreel import output/my-job --subtitles-path edited.srt --update-video
```

要把改好的时间线导回来，先从剪辑软件导出 `.xml`（Premiere Pro、达芬奇）或 `.fcpxml`（Final Cut Pro），再预览哪些修改会被导入。

```bash
reachreel import output/my-job --timeline-path edited.fcpxml --preview-only
reachreel import output/my-job --timeline-path edited.fcpxml --update-video
```

导入 XML/FCPXML 时，主视频轨的硬切会写入 `cuts.json`，按段导出的旁白切片位置与删减会同步到 `script.json` 的 `start_override` / `enabled`，检测到不支持的转场或变速特效时会明确发出警告。

#### 替换旁白录音

用 `--narration-audio-path` 替换整条录音，或用 `--segment-audio ID=FILE` 替换其中一段。段落编号见 `script.md` 或 `script.json`。需要替换多段时，可以重复指定 `--segment-audio`。

```bash
reachreel import output/my-job --narration-audio-path voiceover.wav --update-video
reachreel import output/my-job --segment-audio "3=recordings/line 3.wav" --update-video
```

#### 复用同一个原片的裁剪清单

用 `--cut-list-path` 导入 ReachReel 的 `cuts.json` 文件副本，其中记录了要保留的原片片段。可以先预览，再将裁剪保存到任务并更新成片。

```bash
reachreel import output/my-job --cut-list-path saved-cuts.json --preview-only
reachreel import output/my-job --cut-list-path saved-cuts.json --update-video
```

#### 导入旁白稿或背景音乐

```bash
reachreel import output/my-job --script-path script.md --update-video
reachreel import output/my-job --background-music-path new-bgm.mp3 --update-video
```

<a name="open-studio"></a>

### 10.9 在 Studio 里制作视频

**macOS 测试版。** 在运行 macOS 14 或更高版本的 Apple 芯片 Mac 上打开 DMG，把 ReachReel 拖到「应用程序」并打开。缺少 Ollama 时点「打开或下载 Ollama」，安装并打开后回到 Studio 点「重新检查」。下载缺少的模型，也可以先切换到轻量组合。点「使用系统配音」可省去单独下载配音模型。点「选择视频」开始制作。没有 Ollama 时，可以点「只合剪视频」，选择素材、确认扫描、检查顺序后导出。

制作期间请保持桌面应用打开。如果模型没有生成旁白，点「自己写旁白」，输入一句话并保存，再点「继续制作」生成配音和字幕。点「另存为」选择保存位置。

**浏览器版。** 安装完成后，运行下面的命令启动本机服务，制作期间保持终端打开。

```bash
reachreel studio --open
```

1. 如果已打开项目，在 AI 创作点「新建」，在编辑工作台点「单片」。把一条原片拖到输入框或点「选择视频」。支持 MP4、MOV、M4V、MKV 和 WebM，单个文件最大 8 GiB。请为原片副本、中间文件和成片预留空间。
2. 留空即可根据画面自动写稿。想突出某个细节，可以加一句要求，例如「用轻松的语气介绍沿途的风景」。成片语言可沿用当前设置，或在 AI 创作点「创作选项」，通过「语言与配音」选择中文或英语。通过 `--config` 或环境变量明确指定的成片语言优先。切换界面语言不会改变成片语言。
3. 点「生成视频」即可自动制作。想先审稿，可以勾选「配音前先让我看看旁白」，再点「生成旁白稿」。审稿时选中视频下方的一段旁白，点「让 AI 改这段」，补充要求后发送。也可直接点 AI 面板中的「确认并生成视频」。
4. 在 AI 面板查看制作进度和检查结果。完成后可播放 MP4，在 macOS 上点「在文件夹中显示」，或点「另存为」。有警告或检查未通过时，点「查看报告」。

制作时可以输入一条修改要求，点「完成后发送」，也可以撤回。保持当前项目和页面打开。本次制作成功后，Studio 会自动把这条要求发给本机 Ollama。失败时保留输入内容。默认先看建议，再确认更新成片。

一分钟以上的视频可以把段数、观众、讲述顺序和不希望出现的内容一起告诉 AI。例如「用五段给初学者讲单摆实验。先介绍装置，再讲观察，最后回到公式。不要猜测测量数值」。最多规划 16 段，镜头证据不足或时间不够时会少说。

如果视频至少十分钟，想先做一版整体解说，可在「设置」中搜索「长视频概览」，或在设置对话框输入「开启长视频概览」，核对后保存，再导入素材。旅行类风格沿用专用分析。需要核对某一步动作的准确时间时，关闭概览并重新分析。教学视频请重点复核仪表、单位和外文图示。

已有成片后，可以说「把第一句缩短，字幕调到 56 像素，原声音量调到 20%，重新出片」。先看改动和需要重跑的步骤，确认后统一应用。也可以说「用现有旁白重新配音，一直做到出片和质检」。勾选「本项目自动应用对话修改并执行出片步骤」可减少逐次确认。想保留上一版，请先点「另存为」。有未保存的手动修改时，先核对建议。切换项目或刷新页面后需要重新勾选。

画面分析时，预览默认跟随当前镜头的关键帧。选看别的镜头或打开「原片预览」会暂停跟随，点「回到实时」即可继续。若进度连接停滞，Studio 会自动同步最新进度。

导入完成后，只要服务仍在运行，关闭浏览器标签页也会继续制作。取消或中断后，从列表重新打开项目，点「继续制作」。如果某一步失败，先查看错误详情。每次导入都会在工作区（默认 `~/reach-workspace/reachreel/output/`）新建独立项目，请保留其中的 `source/` 原片副本，方便日后编辑。

#### 在电脑上预览和切换布局

默认进入「AI 创作」。先在中央输入想法，按回车选视频。选好单条视频后，再按回车开始制作。Shift+Enter 换行。「添加」也可以选择多条视频或文件夹。添加素材后右侧显示预览。审稿时，选中预览下方的一段就能请 AI 修改。出片后点「分段旁白」可以重新展开。点左侧「项目」，按文件名、项目编号或状态搜索历史项目。

- **临时切换任务**。在 AI 创作点「新建」或「更多 → 批量」，编辑工作台可直接点「单片」或「批量」。两边分别记住所选视频、创作要求、语言、音色和是否先审稿。点顶部「返回项目」可继续当前项目的编辑和对话。刷新页面会清除未提交的草稿和选片，请先保存编辑。
- **换个声音**。在 AI 创作点「更多 → 音色」查看本机档案或用已获授权的录音创建音色。在导入前选择音色，只对当前准备导入的视频生效。已有项目的配音保持不变。
- **检查本机环境**。在 AI 创作点「更多 → 环境」，优先处理标为「需处理」的项目。根据提示修复后点「重新检查」。

习惯用时间轴时，点顶部「编辑工作台」。打开项目后，左侧可切换「素材」和「调整」，中间预览，下方时间轴可选中旁白段。点「让 AI 改这段」，或自己调整旁白、字幕和混音。请先保存手动修改，再让 AI 修改同一项。切换模式时视频会暂停，播放位置、选中段落、对话、待确认建议和草稿都会保留。浏览器会为当前 Studio 地址记住模式。

Studio 在运行服务的电脑上使用，默认地址为 `127.0.0.1`。选片后即可预览，出片后可在「原片预览」和「成片预览」之间切换。部分视频编码可能无法在浏览器中播放，仍可尝试制作。导入时或在「AI 创作」中展开素材区，预览区右上角的「布局」提供「自动」「左右」「上下」。「左右」将素材区放在预览左边，「上下」将素材区放到预览下方。自动布局会在窗口较窄、素材为横屏时上下排列。AI 创作在预览左侧保留对话，编辑工作台在右栏保留对话。浏览器会记住手动选择。

#### 扫描文件夹和批量制作

1. 在 AI 创作点「更多 → 批量」，在编辑工作台点「批量」，选择「扫描文件夹」或「多选视频」。扫描只列出目录和子目录中的可用视频，跳过隐藏文件和大小不符合要求的文件。
2. 点文件名预览并勾选素材。先设置创作要求、语言、音色和是否审稿。每条导入的视频会在本机项目中保存一份副本。导入结束前请保持页面打开。停止导入后，已入队的项目继续处理。
3. **直接出片**时点「批量生成视频」。如果勾选了先审稿，点「批量生成旁白稿」，再逐条审阅确认。
4. **先分析再选片**时点「仅分析画面」。模型逐条分析，停在写稿前。打开「批次结果」，查看缩略图、时长、镜头数和部分镜头摘要。可按文件名或摘要搜索，切换搜索词会清空勾选。勾选已分析的视频，点「继续制作所选」。沿用导入时的设置和审稿要求，直接从写稿开始。
5. 点状态打开对应项目，查看进度、取消、审稿、与 AI 对话或保存 MP4。刷新后可从「批量」→「历史批次」重新打开已导入的项目。未导入的文件需重新选择。

「批量」每条视频单独出片。要去重、按主题选片或拼接，请打开「素材库」。

#### 素材库选片和合剪

1. 在 AI 创作点「添加 → 素材库」或从左侧「更多」打开素材库。再点「选择文件夹」或「选择多条视频」。先看导入清单。确认扫描后，每条列出的视频都会复制到本机工作区。请留出副本、项目和成片所需的空间，导入结束前保持页面打开。想直接在原目录建索引、避免复制素材，可用 `scan`、`pick` 和 `run`。
2. 在右侧输入“分析这个文件夹，去重后挑三条海边的横屏视频，按顺序合成一条，先审稿”。AI 会填写筛选和制作条件。检查后点「确认扫描」。默认分析内容、画质和重复镜头。仅需画质检测和去重时选择「快速扫描」，无需视觉模型。模型不可用时，可手动选择条件。
3. 普通扫描后会展示全部素材，初始没有勾选。点缩略图预览，勾选片段或点「加入已选」，再次点击可取消。下方显示已选数量、顺序和合计时长。拖动缩略图调整顺序，也可用相似片段替换已选片段。
4. 让 AI 选片或点「智能选片」，查看符合条件的数量和卡片上的入选原因。主题匹配使用标题、文件名和语义标签。需要限制智能选片数量时，展开「更多筛选条件」。重新智能选片会替换勾选、顺序和裁切范围，可点「撤销编辑」还原。「逐条制作」会为每条创建独立项目。「自动合并连续镜头」依据拍摄时间、画面方向和共同主题分组，证据不足的镜头单独出片。要确保只输出一条，请选「按顺序合成一条」。
5. 展开「旁白创作要求」设置文案方向和音色。检查下方的素材编号、分组顺序、预计时长和成片数量，点「确认并制作」。选择先审稿时，每个项目停在旁白稿。点「最近制作」的项目继续审稿、查看进度或保存 MP4。需要停止时点「停止本次任务」，已完成项目会保留。
6. 从「打开历史素材库」恢复索引和最近的制作任务。未提交的选择、排序和聊天只在当前页保留。「重新扫描」读取工作区副本，原文件夹有新视频时请重新选择。准备阶段失败可重新选择该组，已建项目可直接打开续做。

点底部缩略图预览已选片段。拖动左右手柄裁切。要删掉中间一段，点「删除中间一段」，在预览中标出起止位置，再点「删除这段」。前后两段会自动接成一条，可以分别拖动调整。点「撤销编辑」逐步还原本页的操作。

在预览中暂停到要保留的起止位置，分别点「从这里开始」和「到这里结束」。也可以直接输入时间。点「保留这段」并核对合剪时长。也可点「导入选片 JSON」读取 pick 生成的选片文件。先扫描相同素材，视频指纹和时间范围必须唯一匹配。

只需要合剪时，选择「按顺序合成一条」并勾选「只合剪，保留原声」，或告诉 AI “把已选素材合成一条，不要旁白”。确认后可在素材库或项目下载合剪视频。

#### 克隆音色和微调配音

展开「语言与配音」，在「旁白音色」选择已有档案，或点「克隆音色」。选择 5–18 秒、最大 24 MiB、浏览器可解码的清晰人声，试听并确认你有权使用。输入音色名称，选择 IndexTTS 或 Qwen3 Base、录音语言、语速和音调。Qwen3 需要准确的录音原文。点「保存并使用」创建本机档案。已有同名档案会保留。生成旁白时需要相应的语音模型。

审稿或出片后，在「AI 创作」中展开「分段旁白」，点「声音微调」进入段落编辑，选择要改的句子，调整语速、音量或声音指令，保存后试听。声音指令的支持情况取决于配音引擎。

#### 预览计划、设置模型和管理本机

在左侧点「设置」，即使还没有项目也能使用。可以先对 AI 说“把默认画质设为均衡”“查看缓存占用了多少空间”或“查看 make 的参数”。也可以直接选择对应标签。对话只会定位功能或填写草稿。

| 任务 | 操作与结果 |
|---|---|
| 看制作计划 | 在「单片」选视频，或在「批量」勾选多条，再点「设置」→「执行计划」→「预览计划」。可只看分析步骤，也可改选一个已保存的项目看续做计划。新视频逐个临时复制到本机服务，读完后移除副本。预览不创建项目、不调用制作模型。合剪分组请在「素材库」预览。 |
| 调整本机默认值 | 在「全局设置」按名称或键名搜索，查看生效值、来源和配置文件位置。修改一项或多项，点「确认更改」核对后保存。未保存的草稿仅在当前页面保留。使用「移除配置项，恢复默认」清除文件覆盖。没有文件时可以创建初始配置。 |
| 选择模型 | 在「模型管理」选择画面分析或写稿与对话模型，再选已安装的 Ollama 模型并保存。下载时输入模型名，核对网络和磁盘需求后确认。下载完成后需另行选用。配音引擎、语音或字幕模型标识可手动修改。 |
| 核对缓存 | 查看画面分析和配音的共享缓存位置、文件数及大小。清理前核对路径和用量，确认后无法撤销。只清理已识别的共享缓存，保留项目内文件和其他文件。清理后首次制作可能变慢。 |
| 检查高级参数 | 在「能力检查」中查找公开命令，展开输入输出定义，修改示例 JSON 后点「仅校验，不执行」。预检通过后仍需核实本机文件和模型是否可用。 |
| YouTube 字幕分离 | 配音、混音完成后，告诉 AI “帮我做 YouTube 字幕分离，导出英语和日语”，或点「制作工具」→「YouTube 字幕分离」。核对 `en, ja` 后确认，下载 MP4、原文 SRT 和两份译文。默认沿用有效原文。勾选重新对齐会覆盖手动编辑。可填最多 8 种语言，留空不翻译。仅需切换字幕方式时用「合成视频」。 |
| 导出翻译字幕 | 先生成字幕，在项目对话中说“把字幕翻译成日语”，或点「制作工具」→「翻译字幕」，输入目标语言代码如 `ja` 后运行。点击文件名下载独立 SRT。原字幕和时间码保留。相同语言再次导出会替换译文，原字幕变化后需重新翻译。 |

制作队列空闲时才能保存配置或清理缓存。未显式指定配置文件启动时，已有项目沿用保存的制作设置。路径、服务地址和环境变量覆盖在面板只读。macOS 可点「用文本编辑器打开」编辑当前配置。外部修改后请重新打开设置，启动时读取的选项需重启 Studio。模型下载需联网，取消后 Ollama 可能保留已下载的部分文件。

#### 只运行一步、检查结果与发布准备

打开单片或批量中的一个项目，告诉 AI “按段落重新生成字幕”或“帮我准备标题、简介和封面”。在左侧「制作」面板核对操作与参数，点「只运行这一步」。也可在任一布局点顶部「制作工具」，手动选择步骤。若有未保存的微调，请先保存。当前项目以外的其他视频不受影响。

在素材库点击缩略图可在网格上方预览，边看边勾选。关闭预览保留已选素材。

- **制作**。画面分析包含视频检查和整体分析。写稿可补充创作要求，会替换当前稿件，必要时更新分析。配音可选档案并调整语速。按段落生成字幕无需语音识别，会替换当前字幕。混音、合成视频和成片质检也能独立运行。需要更新其余步骤时，回到项目继续制作。
- **微调**。试试“把高度改为 720 像素、帧率改为 25”。也可打开微调，调整字幕行长、描边、边距，修改旁白时的原声衰减、配乐淡入淡出和响度，或选择画质。保存参数后再合成，才会更新成片。
- **音色**。说“设计一个沉稳、语速舒缓的讲解音色”，或点「音色」→「设计新音色」。文字设计需要本机 Qwen3 VoiceDesign。填写名称，可选试读内容，再选配音模型、语速和音调。建档后点「试听与管理」。点「固定以便对比」保留一条参考音，再打开另一个档案。回到项目后可在配音步骤选用。删除会永久移除本机档案和参考录音，需要输入完整名称确认。仍引用该档案的项目重新配音前需换用其他音色。
- **剪辑建议**。生成建议后可为某一段生成前后对比，勾选要接受的片段并确认。应用会更新项目剪辑，保留原片，可撤销。原片、画面分析、剪辑或旁白有变化时请重新生成建议。
- **交付**。成片质检会列出检查项，严格模式将警告视为失败。「配乐授权」可下载已记录的来源和授权信息。「发布准备」在本机生成候选标题、简介和封面。先选标题并编辑文字，再分别下载文本和封面。手动文字只保存在下载的文件中。Studio 不会代发。

#### 用对话改稿和调整成片

导入时可以写下创作要求（最多 500 字），例如“这是一次周末旅行，请用第一人称讲，语气轻松”。这段话会随项目保存，供写稿时参考。

项目空闲时就能在 ReachReel AI 发送消息，包括只完成分析的项目。制作期间可以先输入下一条要求，待任务结束后再发送。可以先问“开头哪句话可以删减？”，也可以直接提出修改。

- “把第一句改得像跟朋友聊天。”看过建议后，可以接着说“再短一点”。
- “字幕改成 62 像素，原声音量调到 10%。”也可以让字幕上移，或调低背景音乐。

核对「当前」和「建议」里的每一项。点「只保存修改」可以继续调整，点「应用并生成视频」会保存并更新成片。点「放弃建议」会保留原稿。每次请分别提出旁白改写或参数调整。同一次可改多项参数，或最多改写 20 段旁白。已停用或使用自录音频的段落不会改写。

对话需要本机运行 Ollama 并安装写稿模型。建议还没保存时，可以接着说“字号再大 4 像素”，再核对字号和音量。追问失败仍保留上一版。点「回到上一版」最多可退回五次，不会改动已保存的项目。切换项目会保留本页最近的对话记录，丢弃未确认的建议。刷新会清空对话。每条消息最多 1,000 字。可改写旁白合计超过 16,000 字、模型不可用或需要精确控制时，请使用「调整」。

打开左侧「设置」进入设置工作区。右栏可用自然语言查设置、模型和缓存，也能继续管理任务。关闭设置后可以返回原工作区。

在「设置 → 用户设置 → 系统语言」可切换简体中文或 English。选择立即生效，并记在当前浏览器中。成片语言仍在项目或导入时设置。

点旁白段落打开对应调整页。点预览字幕或「字幕」按钮可修改文字和字号。要导出证据图，在「制作工具 → 镜头证据」中选择原片镜头，确认后下载 ZIP。

#### 第一次制作与恢复任务

首次进入空工作区，点「选一段视频，先看旁白」。选片后写下要求，生成旁白。满意后再确认出片。顶部「新手指南」可随时打开。

**查看任务**。AI 创作在对话区显示当前阶段，点左侧「任务」展开队列。编辑工作台在右栏点「任务」。点标题折叠或展开，点右端图标最大化或还原。拖动右栏左边缘调整宽度，拖动两个标题之间的横向分隔线调整高度。双击分隔线恢复默认尺寸。键盘选中分隔线后用方向键调整。浏览器会记住布局。

**从批次结果选片**。在对话框输入“按文件名选两条 Niagara 视频”。查看匹配数后点「勾选匹配项」，检查并修改勾选，再点「继续制作所选」。只匹配已分析项目的文件名、当前相对路径和镜头摘要。需要按画质、重复镜头或合剪方式选片时请用「素材库」。

1. 对项目助手说“查看失败的任务”，或点「任务」。搜索文件名，查看当前阶段、已用时间和排队位置。点「打开」检查具体项目。已分析和待审旁白的项目要先确认再继续。
2. 失败时先看详情。模型异常可以「检查环境」。字幕识别失败时可勾选「字幕改用段落对齐」。这样字幕按旁白段落显示。
3. 勾选可恢复的项目，点「恢复所选」，核对文件和停点后确认。只分析的项目仍停在写稿前。原本需要审稿的任务生成旁白后暂停。其他项目的错误不影响已入队的任务。单独运行的制作工具需打开项目核对参数后重试。

**未生成旁白**可能是因为没有句子通过画面证据检查，或旁白方案选择了留白。点「重新写稿」，检查要求后只运行写稿步骤。留空沿用原要求，改变背景说明可能触发重新分析。也可点「导入已有稿件」，选择同一视频的 `script.json`，预览后导入。只想保留原声可点「不加旁白继续」。已出片的项目如需加旁白，写出新稿后请继续制作并重新质检。

#### 编辑已有项目

Studio 只保存你改动过的字幕或混音字段，其他表单的草稿会保留。若提示同一字段已被改动，请先复制草稿，再刷新任务并重新编辑。字幕下边距和音量都可以设为 0，数字输入框不能留空。如果另一个进程正在更新任务，请等它结束后再保存或检查视频。若 Studio 提示更改已保存但刷新失败，请先重新加载任务再继续编辑。

阶段启动期间也可以取消。等任务显示已取消后再重新运行，已完成阶段的产物会保留在磁盘上。

运行 `reachreel studio --open`，即可在浏览器里打开任务。如果面板要求输入会话令牌，从终端复制即可。Studio 默认监听本机地址 `127.0.0.1`。

```bash
reachreel studio --open
reachreel studio output/my-job --open
```

面板底层与 CLI 共享同一套 `Pipeline` 与工作目录文件，支持：
- 成片 / 原片切换播放 + 实时字幕样式叠加预览；
- 在编辑工作台点「素材」，或在 AI 创作点「项目」。「导入素材」打开新的单片预览。「导入编辑文件」用于当前项目。选择类型和文件后，点「预览校验」查看待更新步骤，再点「立即导入」。
- 用「全片」「−」「+」调整时间轴比例。「视频片段」显示保留的画面，可切分或删除（`cuts.json`）。点「画面分析」缩略图跳转到对应位置。拖动旁白段锁定开始时间（`start_override`）；
- 检视器中编辑单段文案/音色/语速/语气/增益、单段即时试听与上传替换音频、编辑 SRT 字幕与全局样式、调节混音滑杆、导入外部文件或 NLE XML/FCPXML、导出 NLE 素材包；
- 一键撤销（`.history/`）与仅重跑受影响的下游阶段（通过 SSE 实时查看日志与 QA 报告）。

重跑时，Studio 显示当前阶段和进度。例如，**配音 · 3 / 12** 表示 12 段中已处理 3 段。总量未知时只显示已完成数量。断线重连后，面板会从上次收到的事件继续更新。即使计数已到总量，也请等待最终状态并查看 QA 报告。

自动重连会保留未保存的修改，成片更新后会重新加载预览。切换任务或手动刷新前请先保存。批量续跑沿用各任务保存的混音和字幕设置，显式指定的值优先。Studio 会隐藏过期或内容矛盾的 QA 报告，请重新执行检查。通过 `--config` 明确指定的字段在 Studio 中只读。如需在面板中编辑，请先从配置文件移除对应项，再重新加载任务。拖动其他片段时，草稿仍属于原片段。新任务加载失败时，编辑器停留在原任务。

---

## 11. 质量检查清单

<a name="prepare-post"></a>

### 准备封面、标题和简介

素材分析完成后，运行 `reachreel prepare-post`，即可在本地保存封面、备选标题和简介草稿。在 `make` 命令中加上 `--prepare-post`，也可以在制作新视频时一并生成。

```bash
reachreel prepare-post output/my-job
reachreel prepare-post output/my-job --content-language en --format json
reachreel make video.mp4 --workspace output --prepare-post
```

素材包保存在工作目录下的 `publish/<draft-id>/`。有裁剪清单时，`cover.jpg` 从保留的原片区间抽取，否则从整段原片抽取。ReachReel 按清晰度和曝光对候选帧排序，再根据保存的镜头证据选择体现文案主体的封面。`metadata.json` 记录所选封面帧的原片时间和可用的镜头 ID。该文件还包括两个或三个备选标题和一段可编辑的简介，由配置的 Ollama 文本模型根据保存的镜头证据和 `--video-context` 撰写。发布前请检查封面和文案。

`prepare-post` 复用保存的分析结果，可在渲染前运行。每次成功运行都会生成一份新草稿，并在 `manifest.json` 的 `publishing_package` 中记录文件路径及原片、分析和裁剪的指纹。修改裁剪后应重新生成草稿。命令输出元数据文件路径，使用 `--format json` 时会返回两个文件的路径。运行 `make --prepare-post --format json` 时，这些路径位于 `publishing_package` 下。

### 发布前检查成片

```bash
reachreel check-video output/my-job --fail-on-warning
```

如果按原片顺序裁剪且沿用原片帧时序，可在 `qa.json` 查看 `cut_frame_timing`，逐段核对首尾帧时间和帧数。帧时序不符或无法读取时，严格 QA 会返回失败。

时序通过后，`cut_frame_content` 将每个保留片段的首帧、中间帧和尾帧与对应原片画面比较。发现画面不符时，可用报告中的原片和成片时间戳检查裁剪并重新渲染。检查可容忍局部叠加元素。画面不符或无法读取时，严格 QA 会返回失败。

成片存在剪接点且只有原声时，`cut_audio_alignment` 对比每处剪接点附近的短音频。报告标明片段、所在的剪接点一侧和实测偏移。正偏移表示声音滞后。偏移绝对值超过 15 毫秒，或所有区间都无法可靠匹配时，严格 QA 会返回失败。如果原片和成片的所有抽查区间都很安静，QA 会报告安静区间，偏移留空。

裁剪边缘与保存的证据时间重合时，ReachReel 会查原片实际帧时间，再判断引用是否保留。对于已经保存、且仍启用引用旁白的剪辑，`narration_cut_evidence` 会报告受影响的旁白段落和原片区间。若检查失败，调整裁剪或旁白后重新运行 `reachreel make`。

旁白有时间证据时，自动落点跟随对应的那一次动作。`narration_evidence_timing` 会报告可用的成片区间，并指出起点错过该区间或在成片结束时尚未播完的旁白。通过 `edit --segment-start` 手动锁定的起点会保留。

再人工确认：

- [ ] `script.json` 里没有编造的地名、人物、数字；
- [ ] 旁白没有明显的“画面中”“镜头里”等元话语；
- [ ] 字幕没有超出安全区、没有被裁切；
- [ ] 字幕断句自然，没有半句话被拆到下一段；
- [ ] 旁白没有压过原声里的关键信息；
- [ ] BGM 不抢人声，片尾没有突然截断；
- [ ] 成片首尾没有黑帧/静音过长；
- [ ] 竖屏视频在手机上检查字幕位置；
- [ ] BGM 授权已确认。

---

## 12. 常见问题

### 12.1 `ffmpeg has no 'subtitles' filter`

```bash
brew install ffmpeg-full
```

或指定：

```bash
export FFMPEG_FULL=/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg
```

### 12.2 `No module named 'misaki'`

```bash
pip install "misaki[zh]"
```

### 12.3 Ollama 连接失败

```bash
ollama serve
curl http://localhost:11434/api/tags
```

确认模型名和 `--vision-model` / `--llm-model` 一致。

### 12.4 画面分析很慢 / 内存不够

```bash
reachreel make video.mp4 --vision-workers 1 --vision-frames 2
```

或换 4B 模型。

### 12.5 旁白太长 / 太短

- 太长：`--narration-amount 0.45`，或编辑 `script.json` 删句；
- 太短：`--narration-amount 0.75`；
- 语速太快：降低 `--max-speedup`，或减少文案。

### 12.6 字幕太大 / 太小 / 超出画面

```bash
# 竖屏 1080x1920
reachreel make video.mp4 --subtitle-size 56 --subtitle-chars-per-line 14

# 横屏 1920x1080
reachreel make video.mp4 --subtitle-size 46 --subtitle-chars-per-line 18
```

`--subtitle-size` 以成片像素为单位。竖屏可以先试 52–64 像素，横屏可试 42–52 像素。要给播放按钮等界面元素留空间，可以套用平台预设，也可以直接指定边距。

```bash
reachreel render output/my-job --subtitle-preset douyin
reachreel render output/my-job --subtitle-margin-bottom 220 --subtitle-margin-left 60 --subtitle-margin-right 60
```

任务已启用平台预设时，优先使用预设的边距。[字幕设置](CONFIGURATION.md#subtitle-look)

QA 的 `subtitle_overflow_pixels` 会直接渲染硬字幕使用的 `subtitles.ass`（旧工作目录回退 SRT），用像素包围盒测量左右/底部边距；如果窄幅成片是在自动换行功能加入前导出的，请运行 `reachreel render "/path/to/job"` 重新渲染，再运行 `check-video` 复查。如果仍报超框，可减小字号或每行字数，或调整安全边距。

### 12.7 字幕有错字

默认字幕文字来自解说原稿，不是 ASR，所以通常不会错。若你切了：

```toml
subtitle_text = "asr"
```

就会直接用 Whisper 转写文字，可能出现同音错字；改回 `script` 即可。

### 12.8 视频是竖屏，但输出变成横屏

检查原视频是否带旋转元数据：

```bash
ffprobe -v error -select_streams v:0 -show_entries stream=width,height:stream_side_data=rotation -of json video.mp4
```

程序会按 FFmpeg 自动旋转后的画面输出。竖屏请用 `--height 1920`。

### 12.9 没有音轨

可以跑，程序会跳过原声，只混旁白 + BGM。`doctor` / `manifest` 会显示 `has_audio=false`。

### 12.10 重跑时没有复用缓存

确认：

- 传入了原任务的工作目录；
- 没有加 `--rebuild`；
- 文案/模型/音色没变（变了会重新配音或重新分析）。

### 12.11 QA 报 `peak_ceiling` 警告

说明成片真峰值略高于目标上限（默认 `-1.5 dBTP`）。可以：

```toml
peak_ceiling = -2.0
```

然后重跑 `mix` + `render`。如果只是个人发布，-1.0 dBTP 通常也能接受，但平台转码前留一点余量更稳。

### 12.12 QA 报 `freeze_frames`

QA 会对比源片同一时间段的运动量：如果源片本身也是静止长镜头，会判为“静态长镜头”并跳过，不再误报。真正冻结（源片有运动、成片不动）才会警告/失败。

仍想调整阈值时：

```toml
[qa]
freeze_noise = 0.0005     # 越小越严格
freeze_min_seconds = 3.0  # 多长的静止才开始检测
freeze_fail_seconds = 8.0 # 超过多久判失败
```

---

## 13. 版权与隐私

- 视频、音频、字幕、模型都只在本机处理；只有下载模型时会访问 Hugging Face。
- Ollama 默认只监听本机 `11434`；不要暴露到公网。
- BGM 请使用 CC0 / 明确允许商用的曲目；格式、选择与授权说明见 [BGM](BGM.md)。
- 代码 Apache-2.0；第三方模型和 BGM 各自遵循自己的许可。
