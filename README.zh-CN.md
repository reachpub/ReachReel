[English](README.md) | **简体中文**

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-wordmark-dark.svg">
    <img alt="ReachReel" src="https://raw.githubusercontent.com/reachpub/ReachReel/main/docs/assets/logo-wordmark.svg" width="320">
  </picture>
</h1>

把一段原始视频做成带旁白、配音和字幕的成片。ReachReel 在你的 Mac 上看片、写稿、配音和混音，视频在本机处理。

## 1. 安装

需要配备 Apple 芯片的 Mac，并已安装 [Homebrew](https://brew.sh/)。打开「终端」，运行：

```bash
curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash
```

安装器从 PyPI 下载 ReachReel，并设置 FFmpeg 和 Ollama。安装时选择成片语言、模型档位和数据目录。要做英文成片，请选装英文配音包。ReachReel 安装在 `~/.local/share/reachreel/.venv/bin/reachreel`，在任意目录都可以运行。

设置保存在 `~/Library/Application Support/reachreel/config.toml`。默认数据目录是 `~/reach-workspace/reachreel`，背景音乐放入其中的 `inputs/bgm/`，成片在 `output/`。详见[安装选项和手动安装](docs/zh-CN/USER_GUIDE.md#manual-installation)，或参阅[继续旧版本的任务](docs/zh-CN/USER_GUIDE.md#upgrade-legacy-installation)。

## 2. 做出第一条视频

在任意目录运行下面的命令。把示例视频路径换成你的原片路径，并保留双引号。如果 `~/.local/bin` 已加入 `PATH`，且安装时选择创建命令链接，也可以直接运行 `reachreel`。

```bash
REACHREEL_BIN="$HOME/.local/share/reachreel/.venv/bin/reachreel"
"$REACHREEL_BIN" doctor
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4"
```

这一条命令会生成旁白、配音和字幕，再把它们和原片合成视频。出现路径确认时，确认原片和输出位置后输入 `y`。

## 3. 找到成片

命令结束时会打印成片路径。以 `Trip.mp4` 为例，默认成片路径如下。

```text
$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890/Trip_narrated.mp4
```

用终端实际显示的任务目录。目录中的 `subtitles.srt` 是独立字幕，`script.json` 保存旁白稿。下面的命令检查成片，有警告时返回非零退出码，检查结果保存在 `qa.json`。

```bash
"$REACHREEL_BIN" check-video "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890" --fail-on-warning --json
```

## 按需要继续

### 选择视频语言

做英文视频用 `--language en`，做中文视频用 `--language zh`。界面、旁白、字幕和配音会一起切换。要做英文成片，可在安装时选装英文配音包。

```bash
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4" --language en
```

想用中文界面做英文成片，再加 `--ui-language zh`。配音口音和英文配音环境的检查方法见[语言选项](docs/zh-CN/USER_GUIDE.md#choose-languages)。

### 先看旁白稿，再制作视频

```bash
"$REACHREEL_BIN" make "$HOME/Movies/Trip.mp4" --review-script
```

打开这个任务目录中的 `script.md` 看旁白。要改文字，在 `script.json` 里改对应的 `text`。然后把下方路径换成刚生成的任务目录，继续配音和出片。

```bash
"$REACHREEL_BIN" make "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890"
```

### 让观众在播放器里开关字幕

用已有任务重新生成成片。把示例目录换成你的任务目录。

```bash
"$REACHREEL_BIN" render "$HOME/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890" --subtitle-mode selectable
```

## 再查这些用法

| 想做什么 | 去哪里看 |
|---|---|
| 补充视频背景、改旁白口吻或调整字幕 | [使用指南](docs/zh-CN/USER_GUIDE.md#first-full-run) |
| 试听和选择音色 | [选择音色](docs/zh-CN/USER_GUIDE.md#choose-voice) |
| 调整配音的语速或口吻 | [调整配音](docs/zh-CN/USER_GUIDE.md#adjust-voiceover) |
| 从许多素材里挑片 | [扫描素材和挑片](docs/zh-CN/USER_GUIDE.md#scan-and-pick) |
| 自动挑片、审片，再逐条制作解说视频 | [审片与批量制作](docs/zh-CN/USER_GUIDE.md#batch-production) |
| 一步完成扫描、挑片和制作 | [从素材文件夹自动出片](docs/zh-CN/USER_GUIDE.md#automatic-production) |
| 交给 Premiere Pro、达芬奇、Final Cut Pro、剪映或 CapCut | [导出剪辑素材包](docs/zh-CN/USER_GUIDE.md#editor-export) |
| 改旁白、裁片或导回剪辑结果 | [修改任务](docs/zh-CN/USER_GUIDE.md#edit-job) · [导回修改](docs/zh-CN/USER_GUIDE.md#import-edits) |
| 在浏览器里查看或修改任务 | [打开剪辑面板](docs/zh-CN/USER_GUIDE.md#open-studio) |
| 检查成片或准备发布 | [检查成片](docs/zh-CN/USER_GUIDE.md#check-video) · [准备封面和文案](docs/zh-CN/USER_GUIDE.md#prepare-post) |
| 换配音语言、添加音乐或保存默认设置 | [语言和音色](docs/zh-CN/LANGUAGES.md) · [背景音乐](docs/zh-CN/BGM.md) · [配置参考](docs/zh-CN/CONFIGURATION.md) |
| 用脚本或 AI Agent 自动处理任务 | [自动化和 Agent](docs/zh-CN/USER_GUIDE.md#agent-workflow) |
| 了解架构、运行测试或参与开发 | [开发指南](docs/zh-CN/DEVELOPMENT.md) · [文档索引](docs/README.md) |

也可以浏览[中文在线文档](https://reachpub.github.io/ReachReel/zh-CN/)或[英文在线文档](https://reachpub.github.io/ReachReel/)。

## 许可

ReachReel 使用 Apache-2.0 许可。背景音乐的使用条件见[背景音乐指南](docs/zh-CN/BGM.md)。
