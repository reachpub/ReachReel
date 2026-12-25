[English](../en/CONFIGURATION.md) | **简体中文**

# 配置参考

本文列出 `config.toml` 的全部字段、默认值、环境变量和优先级。使用流程见 [USER_GUIDE.md](USER_GUIDE.md)。

---

<a name="config-loading"></a>

## 1. 加载方式

配置文件放在操作系统的配置目录里，**不在代码仓库中**：

| 文件 | macOS | Linux |
|---|---|---|
| `config.toml` | `~/Library/Application Support/reachreel/config.toml` | `~/.config/reachreel/config.toml` |

安装器会生成这个文件。新任务会自动读取它，在其他目录调用 ReachReel 时也一样。`reachreel doctor` 会打印本机的确切路径。通过 wheel 安装（包括 `uv tool install`）时，文件存在前使用内置默认值，也可用 `--config FILE` 指定配置文件。

素材放在一个可见的目录里，方便你自己翻看成片：

| 目录 | 默认位置 |
|---|---|
| `data_root` | `~/reach-workspace/reachreel` |
| 背景音乐 | `~/reach-workspace/reachreel/inputs/bgm/` |
| 任务目录与成片 | `~/reach-workspace/reachreel/output/` |

用 `data_root` 指定查找背景音乐和保存新任务的位置。要把已有素材放到新目录，请手动复制。安装时可在提示中选择目录，也可用 `--data-dir DIR` 指定。设置文件放在系统配置目录（很少改），`reachreel --help` 和 `reachreel doctor` 都会打印它的路径。

ReachReel 的默认数据目录是 `~/reach-workspace/reachreel`，不是上一级的 `~/reach-workspace`。查找任务和素材时，请使用 ReachReel 专用目录。

已有任务沿用工作目录里保存的制作设置，包括背景音乐的绝对路径。用 `--config FILE` 可为已有任务指定其他音乐目录或曲目，也可为新任务选用配置文件。

```bash
reachreel make video.mp4 --config alternate.toml
```

### 用命令读写设置

不用去找文件：

```bash
reachreel config path                      # 设置文件在哪
reachreel config list                      # 所有配置项 + 当前生效的值
reachreel config get quality               # 读一项
reachreel config set quality balanced      # 改一项（写入设置文件）
reachreel config set freeze_min_seconds 4  # qa 的项写进 [qa] 表
reachreel config unset quality             # 删除，恢复默认
reachreel config edit                      # 用 $EDITOR 打开
reachreel config init --data-dir ~/reels   # 生成设置文件（与 install.sh 相同）
```

`config set` 会先校验配置项名称和取值，写入时保留注释和其他配置项，并打印真正生效的值。脚本可用 `config list --format json` 和 `config get --format json`。`data_root`、`workspace`、`bgm_dir`、`bgm_file`、`tts_ref_audio` 是路径，`config list` 会显示解析后的绝对路径。

<a name="precedence"></a>

### 优先级

从低到高：

1. 内置默认值。
2. 新任务省略 `--config` 时，读取平台配置目录下的 `config.toml`。已有任务读取工作目录里保存的设置。
3. `--config` 指定文件中显式设置的字段。
4. 环境变量（`REACHREEL_*`）。
5. 命令行参数。

工作目录快照会保存 Ollama 的主机、端口及代理路径。如需 URL 中的用户信息、查询参数或片段，运行时须通过显式配置重新提供。

### 路径解析

- 默认值和 `config.toml` 里的相对路径，都相对于 **`data_root`** 解析。`data_root` 留空或不写就表示上面的平台数据目录。
- 命令行参数和环境变量里的相对路径，相对于 **当前工作目录** 解析——写命令的人预期就是这样。
- `~` 会展开为用户目录。
- `config.toml` 里的 `data_root` 如果是相对路径，相对于当前工作目录解析。

对于 `make`、`analyze`、`scan` 和 `run`，已读取的配置文件中的 `workspace` 会指定输出父目录，并跳过默认路径确认。`--workspace DIR` 可在本次调用中覆盖该设置。

<a name="migrate-legacy-config"></a>

### 转换早期源码安装的配置

如果当前安装从源码目录读取 `config.toml`，例如修订版 `b4a071f`，请按下表转换。正式发布的 0.7.0 wheel 已使用当前的参数名和系统配置目录。完整流程见[备份并继续旧任务](USER_GUIDE.md#upgrade-legacy-installation)。

1. 把旧的 `config.toml` 复制为 `converted.toml`，只编辑副本。为 ReachReel 素材设置绝对路径 `data_root`。旧配置中的相对路径 `workspace`、`bgm_dir`、`bgm_file`、`tts_ref_audio` 都以旧配置文件所在目录为基准。先换算成绝对路径，再按需要指向验收用的备份副本。新配置中的相对值以 `data_root` 为基准。
2. 按下表改名，并从副本中删除旧键。如果旧文件同时设置了 `workspace` 和 `work_root`，保留实际生效的 `workspace`。也检查调用脚本和已导出的环境变量。
3. 从两个源码目录之外运行下面的命令，并使用配置副本的绝对路径。将解析后的路径、模型、语言、音频和画质设置与旧任务及预期映射逐项核对。配置文件可以成功加载，同时忽略未知键。

```bash
reachreel config list --config "/path/to/converted.toml" --format json
reachreel doctor --config "/path/to/converted.toml" --format json
```

| 用途 | 旧名称 | 当前名称 |
|---|---|---|
| 安装器 | `--workspace DIR` | `--data-dir DIR` |
| 制作命令 | `--workspace DIR` | `--workspace DIR` |
| 配置 | `work_root` | `workspace` |
| 配置 | `vlm_model` | `vision_model` |
| 配置 | `vlm_workers` | `vision_workers` |
| 配置 | `vlm_frames_per_scene` | `vision_frames_per_shot` |
| 配置 | `vlm_frame_dedup` | `vision_frame_dedup` |
| 配置 | `vlm_max_width` | `vision_max_width` |
| 配置 | `scene_threshold` | `shot_sensitivity` |
| 配置 | `crf` | `quality` |
| 配置 | `target_lufs` | `loudness` |
| 配置 | `true_peak` | `peak_ceiling` |
| 配置 | `two_pass_loudnorm` | `accurate_loudness` |
| 配置 | `whisper_model` | `subtitle_model` |
| 配置 | `asr_language` | `subtitle_language` |
| 环境变量 | `REACHREEL_VLM_MODEL` | `REACHREEL_VISION_MODEL` |
| 命令行 | `--vlm-model` / `--vlm-workers` / `--vlm-frames` / `--vlm-dedup` | `--vision-model` / `--vision-workers` / `--vision-frames` / `--vision-dedup` |
| 命令行 | `--scene-threshold` | `--shot-sensitivity` |
| 命令行 | `--crf` / `--target-lufs` | `--quality` / `--loudness` |
| 命令行 | `--whisper-model` / `--asr-language` | `--subtitle-model` / `--subtitle-language` |
| 命令行 | `--only vlm` / `--only scenes` | `--only analyze` |
| 命令行 | `--only subtitles` / `--only qa` | `--only subtitle` / `--only check-video` |

`quality` 只接受三个档位。旧 CRF 为 18、23、28 时，分别选择 `high`、`balanced`、`small`。其他数字没有等值档位，请选定一个档位后检查成片。旧命令行选项和旧 `--only` 别名会报错。

---

## 2. 最小配置示例

```toml
ui_language = "en"
content_language = "zh"
ollama_url = "http://localhost:11434"
vision_model = "qwen3-vl:8b-instruct"
llm_model = "qwen3:30b-instruct"
bgm_dir = "inputs/bgm"
output_height = 1080
output_fps = 30
```

### 语言设置

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `ui_language` | `en` | 界面语言（`en` 或 `zh-CN`），可用 `--ui-language` 覆盖 | `--ui-language` |
| `content_language` | `zh` | 旁白稿和字幕的语言（`zh` 或 `en`），可用 `--content-language` 覆盖；决定使用哪个 `prompts/<lang>/` | `--content-language` |

`make` 及其他提供 `--language` 的命令会用它设置界面和成片语言，并让配音跟随成片语言。`--ui-language`、`--content-language` 和 `--voice-language` 可以分别覆盖对应设置。例如，`--language en --ui-language zh` 会用中文界面做英文视频。用 `--voice-language ""` 清除已保存或已配置的配音语言。配音语言实际改变时，如果低优先级设置中的 Kokoro 音色不兼容，就改用新语言的默认音色。

---

## 3. 模型与服务

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `ollama_url` | `http://localhost:11434` | Ollama 地址 | `--ollama-url` |
| `vision_model` | `qwen3-vl:8b-instruct` | 用哪个模型看画面；低内存可换 `qwen3-vl:4b-instruct` | `--vision-model` |
| `llm_model` | `qwen3:30b-instruct` | 写稿模型；可换 `qwen3.5:9b`、`qwen3:8b` | `--llm-model` |
| `vision_workers` | `2` | 同时分析几个镜头；越大越快，但更吃内存 | `--vision-workers` |
| `vision_frames_per_shot` | `3` | 每个镜头看几张图 | `--vision-frames` |
| `long_video_overview` | `false` | 对十分钟及以上、非旅行风格的视频，每个窗口最多选三张图提炼旁白素材。需要动作时间、跟踪或剪切证据时关闭。 | `--long-video-overview` |
| `cut_completion` | `"auto"` | 已核实切割的完成条件。可在 `analyze` 或 `make` 中用 `--cut-completion` 显式指定 `blade_clear` 或 `piece_separated`。 | `--cut-completion` |
| `vision_max_width` | `768` | 抽帧长边像素；越小越快、越省内存 | — |
| `vision_frame_dedup` | `4.0` | 与上一张保留图相比 16×16 灰度差异低于该值就丢弃，减少送进模型的重复图片；`0` 表示全部发送 | `--vision-dedup` |
| `llm_temperature` | `0.6` | 写稿温度；越低越稳，越高越发散 | — |

### 试用较短的 Ollama 上下文

如果 `ollama ps` 显示视觉模型分配了很长的上下文，先用相同权重、画面尺寸和抽样方式对照较短的上下文。可从已安装的模型创建本机别名。任务运行期间可以注册别名，使用别名前先等当前模型任务结束。请求不同的上下文会触发模型重载，也可能争用内存。

```sh
cat > /tmp/reachreel-vision-32k.Modelfile <<'EOF'
FROM qwen3-vl:8b-instruct
PARAMETER num_ctx 32768
EOF
ollama create reachreel-qwen3-vl:8b-32k -f /tmp/reachreel-vision-32k.Modelfile
reachreel --no-cache analyze input.mp4 --workspace output/context-32k --vision-model reachreel-qwen3-vl:8b-32k --suggest-cuts --format json
```

分析期间通过 `ollama ps` 核对实际上下文和模型内存。在独立工作目录用原模型做对照，比较人工标注的动作、主体归属、无依据的断言和裁剪结果。下一次运行省略模型覆盖参数，就会恢复使用配置中的模型。 [Ollama Modelfile 参考](https://docs.ollama.com/modelfile)

---

## 4. 镜头检测

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `shot_sensitivity` | `0.32` | FFmpeg scene 分数阈值；越低越敏感，切得越碎 | `--shot-sensitivity` |
| `min_scene_seconds` | `1.2` | 短于此值的场景会尝试合并 | — |
| `max_scene_seconds` | `8.0` | 长镜头会切成不超过这个长度的块 | — |
| `max_scenes` | `160` | 场景数上限；超过会均匀合并 | — |

调参建议：

- 一镜到底 / 慢摇：降低 `shot_sensitivity` 到 `0.22–0.26`，或增大 `max_scene_seconds`。
- 快切 / 运动镜头：提高 `shot_sensitivity` 到 `0.38–0.45`，避免碎镜头。
- VLM 太慢：增大 `max_scene_seconds`（减少场景数）、减少 `vision_frames_per_shot`。`vision_frame_dedup` 已能把静态长镜头压缩成 1 张；慢摇镜头如果仍然送出近似帧，可以调高它。

---

## 5. 解说词

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `style_preset` | `oral` | 说话风格预设：`oral`、`casual`、`literary`、`documentary`、`commentary`、`citywalk`（城市漫步多留白）、`travel_vlog`（旅游博主实拍）、`street_doc`（人文街拍微纪录） | `--narration-preset` |
| `speech_tone` | `""` | 口语化档位覆盖：`casual`（强口语短句）、`balanced`（自然口播）或 `formal`（书面解说）；留空则跟随 `style_preset` | `--speech-tone` |
| `style` | 空 | 自定义旁白风格描述；非空时覆盖 `style_preset` | `--narration-style` |
| `script_oral_polish` | `true` | 使用口语预设（`oral`、`casual`、`commentary`）且未填自定义 `style` 时，自动跑一遍口语化润色 | `--oral-polish`, `--no-oral-polish` |
| `brief` | 空 | 拍摄地、人物、活动等背景；强烈建议填写 | `--video-context` |
| `speech_chars_per_second` | `0.0` | 口播速度估算，用于算目标字数；`0` 跟随成片语言（`zh-CN` 为 `3.9`，`en` 为 `14.5`） | — |
| `narration_density` | `0.62` | 旁白密度 0.2–1.0；0.4 更 Vlog，0.75 更像纪录片 | `--narration-amount` |
| `min_gap_seconds` | `0.28` | 旁白段之间的最小间隔 | — |
| `start_offset` | `0.7` | 第一段旁白最早开始时间 | — |
| `tail_padding` | `0.8` | 片尾预留时间 | — |
| `max_speedup` | `1.32` | 旁白总长超出时允许的最大 atempo 加速 | `--max-speedup` |

### 目标字数怎么算

```text
target_chars ≈ duration × speech_chars_per_second × narration_density
```

例如 90 秒、3.9 字/秒、0.5 密度 → 约 175 字。LLM 会被要求接近这个值；偏少会触发扩写，偏多会触发压缩。

---

## 6. TTS

可以先[试听音色](USER_GUIDE.md#choose-voice)，也可以[调整已有任务的配音](USER_GUIDE.md#adjust-voiceover)。

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `tts_engine` | `kokoro` | `kokoro`、`qwen3`（基于 MLX 的 Qwen3-TTS，支持情绪指令、音色设计、零样本克隆）、`indextts`（基于 MLX 的清晰零样本克隆）或 `say`（macOS 调试用） | `--voice-engine` |
| `tts_language` | `""` | 配音语言，BCP 47 标签（`zh-CN`、`en-US`、`en-GB` 等）。留空跟随 `content_language`。引擎内部代码不外露；音色语言与它不一致会直接报错，详见 [LANGUAGES.md](LANGUAGES.md)。`kokoro` 与 `qwen3` 均支持 `zh-CN`、`en-US`、`en-GB` | `--voice-language` |
| `kokoro_model` | `mlx-community/Kokoro-82M-4bit` | Kokoro MLX 模型 | — |
| `qwen3_model` | `""` | Qwen3-TTS MLX 模型；留空自动选择 `mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit`（配置了 `tts_ref_audio` 时自动选 `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16`） | `--qwen3-model` |
| `indextts_model` | `mlx-community/IndexTTS-1.5` | IndexTTS MLX 零样本声音克隆模型 | `--indextts-model` |
| `voice_profile` | `""` | 保存在 `data_root/voices/<name>` 下的本地命名音色档案 | `--voice-profile` |
| `voice_polish` | `raw` | 配音清晰度与 EQ 后期预设：`raw`、`crisp`、`crisp_magnetic` 或 `ultra_clear` | `--voice-polish` |
| `voice` | `""` | 音色名；留空跟随解析后的语言与引擎（`kokoro` 默认 `zf_xiaoxiao`/`af_heart`/`bf_emma`；`qwen3` 默认 `Serena`/`Ryan`）。Kokoro 支持逗号混音，例如 `zf_xiaoxiao,zf_xiaoni` | `--voice` |
| `tts_speed` | `1.0` | 基础语速；`1.0` 正常，`>1` 更快 | `--voice-speed` |
| `tts_instruct` | `""` | Qwen3 `CustomVoice` 情绪/口吻指令，或 `VoiceDesign` 音色描述 | `--voice-instructions` |
| `tts_ref_audio` | `""` | Qwen3 `Base` 声音克隆用的 5–10 秒参考干声路径 | `--voice-reference-audio` |
| `tts_ref_text` | `""` | `tts_ref_audio` 对应的准确文本，用于高保真克隆 | `--voice-reference-text` |
| `tts_temperature` | `0.0` | 生成式 TTS 采样温度（`0` 使用模型默认值） | `--tts-temperature` |
| `tts_top_p` | `0.0` | 生成式 TTS 核采样 `top_p`（`0` 使用模型默认值） | `--tts-top-p` |
| `tts_top_k` | `0` | 生成式 TTS top-k 采样（`0` 使用模型默认值） | `--tts-top-k` |
| `tts_repetition_penalty` | `0.0` | 生成式 TTS 重复惩罚（`0` 使用模型默认值） | `--tts-repetition-penalty` |
| `tts_seed` | `-1` | 固定随机种子（`>= 0` 可复现；`-1` 为随机） | `--tts-seed` |
| `tts_chunk_pause_seconds` | `0.12` | 单段长文本切分后子句之间的静音停顿（秒） | `--tts-chunk-pause` |
| `tts_pitch` | `0.0` | 音高微调（半音，例如 `-1.5` 到 `+1.5`；`0` 关闭） | `--voice-pitch` |
| `tts_volume` | `1.0` | 进混音前的人声增益倍率（`1.0` 为原始音量） | `--voice-volume` |
| `say_voice` | `""` | `say` 引擎的音色；留空跟随解析后的语言（`Tingting`、`Samantha`、`Daniel`） | — |

Qwen3-TTS 内置音色（`CustomVoice`）：

| 音色 | 语言/风格 |
|---|---|
| `Serena` / `Vivian` | 中文（默认 `Serena`），温润 / 明亮女声 |
| `Uncle_Fu` | 中文，沉稳男声 |
| `Dylan` / `Eric` | 中文，北京话 / 四川话 |
| `Ryan` / `Aiden` | 英文（默认 `Ryan`），男声 |

也支持在 `config.toml` 里用 `[tts]` 表写法（如 `engine = "qwen3"`、`speed = 0.95`、`instruct = "..."`、`ref_audio = "..."`），或者在 `script.json` 的单个片段中覆盖 `voice`、`instruct`、`speed` 后单独执行 `reachreel voiceover <workdir>`。

Kokoro 中文音色（`zh-CN`）：

| 音色 | 性别/风格 |
|---|---|
| `zf_xiaoxiao` | 女声，默认，清晰 |
| `zf_xiaobei` | 女声，偏轻 |
| `zf_xiaoni` | 女声，偏活泼 |
| `zf_xiaoyi` | 女声，偏温柔 |
| `zm_yunjian` | 男声，偏沉稳 |
| `zm_yunxi` | 男声，偏年轻 |
| `zm_yunxia` | 男声，偏温和 |
| `zm_yunyang` | 男声，偏明亮 |

Kokoro 英文音色（需安装 `uv pip install 'reachreel[tts-en]'` 并执行一次 `python -m spacy download en_core_web_sm`）：

| 音色 | 口音/性别 |
|---|---|
| `af_heart` | `en-US`，女声，默认 |
| `af_bella` / `af_sarah` / `af_nova` | `en-US`，女声 |
| `am_michael` / `am_adam` / `am_liam` | `en-US`，男声 |
| `bf_emma` | `en-GB`，女声，默认 |
| `bf_alice` / `bf_isabella` / `bf_lily` | `en-GB`，女声 |
| `bm_george` / `bm_daniel` / `bm_lewis` | `en-GB`，男声 |

> `say` 只用于没有装好 Kokoro 时快速验证流程，不建议作为成品音色。

<a name="advanced-voiceover"></a>

### 进阶配音设置

在 `make` 或 `voiceover` 中使用这些参数，可以为本次命令覆盖对应的配置字段。

| 参数 | 配置字段 | 作用 |
|---|---|---|
| `--voice-pitch SEMITONES` | `tts_pitch` | 按半音调整音高。负数压低声音，正数提高声音，默认 `0.0`。 |
| `--voice-volume MULTIPLIER` | `tts_volume` | 调整混音前的配音音量。`1.0` 是原音量。 |
| `--voice-reference-audio FILE` | `tts_ref_audio` | 给 Qwen3 Base 提供参考音色的录音，建议选 5–10 秒清晰人声。 |
| `--voice-reference-text TEXT` | `tts_ref_text` | 填写参考录音里实际说的话。 |

想把已有任务的声音调低一点、调响一点，先重新配音，再继续出片。

```bash
reachreel voiceover output/my-job --voice-pitch -1.5 --voice-volume 1.15
reachreel make output/my-job
```

想用一段录音作为参考音色，先用 `doctor` 检查文件，再把录音和录音中所说的话交给 Qwen3。把示例路径和文字换成你自己的。

```bash
reachreel doctor --language en --voice-engine qwen3 --voice-reference-audio "./voice-sample.wav"
reachreel make video.mp4 --language en --voice-engine qwen3 \
  --voice-reference-audio "./voice-sample.wav" \
  --voice-reference-text "This is my reference recording."
```

`--tts-temperature`、`--tts-top-p`、`--tts-top-k`、`--tts-repetition-penalty` 和 `--tts-seed` 等采样选项，可以在 `make --help` 和 `voiceover --help` 的**进阶配音设置**中查看。

---

## 7. 字幕

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `subtitle_model` | `mlx-community/whisper-large-v3-turbo` | mlx-whisper 模型 | `--subtitle-model` |
| `subtitle_language` | `""` | Whisper 识别提示；留空跟随 `content_language` 的主语言子标签 | — |
| `subtitle_text` | `script` | `script`：原稿文字 + Whisper 时间戳；`asr`：直接用 Whisper 文字 | — |
| `subtitle_max_chars` | `0` | 每行最多字数；`0` 跟随成片语言（`zh-CN` 为 `18`，`en` 为 `42`） | `--subtitle-chars-per-line` |
| `subtitle_max_lines` | `2` | 每条字幕最多行数 | — |
| `subtitle_max_seconds` | `6.0` | 单条字幕最长显示时间 | — |
| `subtitle_font` | `""` | 字体；留空跟随成片语言（`zh-CN` 为 `PingFang SC`，`en` 为 `Helvetica Neue`） | — |
| `subtitle_size` | `48` | 字幕字号（输出像素） | `--subtitle-size` |
| `subtitle_preset` | `""` | 平台安全区预设：`douyin` / `reels` / `shorts` / `landscape` | `--subtitle-preset` |
| `subtitle_render` | `outline` | 字幕外观。`outline` 为白字黑描边，`background` 为白字半透明黑底，`plain` 为纯白字 | `--subtitle-style` |
| `subtitle_outline` | `0.0` | 描边宽度（输出像素），仅 `outline` 模式；`0` 表示自动，约为 `subtitle_size` 的 6% | `--subtitle-outline` |
| `subtitle_box_padding` | `0.0` | 文字四周内边距（输出像素），仅 `background` 样式；`0` 表示自动，1920 高时约 6.7 px | `--subtitle-background-padding` |
| `subtitle_margin_v` | `36` | 底部安全边距（输出像素） | `--subtitle-margin-bottom` |
| `subtitle_margin_left` | `50` | 左侧安全边距（输出像素） | `--subtitle-margin-left` |
| `subtitle_margin_right` | `50` | 右侧安全边距（输出像素） | `--subtitle-margin-right` |

`--subtitle-timing` 决定本次命令如何确定字幕时间。

硬字幕会生成 `subtitles.ass`，其中 `PlayResX/Y` 等于输出分辨率，所以上面的字号和边距就是成片里的真实像素，不再受 libass 默认 384×288 缩放影响。窄幅画面上的过长硬字幕会按左右安全边距换行。生成的 ASS 要支持自动换行中文，需要带 libass Unicode 换行功能的 FFmpeg，例如当前 Homebrew 的 `ffmpeg-full`。独立的 `subtitles.srt` 文件和字幕时间点保持原样。

如果常规换行后字幕仍然过宽，ReachReel 会尝试在过长的单词、标识符或连续标点内部换行。如果仍然过宽，则只将该条字幕的字形横向压窄。

平台预设会设置三个边距，并优先于 `subtitle_margin_*`：

```toml
subtitle_preset = "douyin"   # douyin | reels | shorts | landscape
```

| 预设 | 底部 | 左 | 右 |
|---|---|---|---|
| `douyin` | 280 | 80 | 80 |
| `reels` | 260 | 90 | 90 |
| `shorts` | 320 | 80 | 80 |
| `landscape` | 40 | 60 | 60 |

保持 `subtitle_preset = ""` 即可手动调 `subtitle_margin_*`。

<a name="subtitle-look"></a>

### 字幕样式

默认就是主流平台的做法：白色字、黑色描边、轻微阴影，没有底色块，对画面遮挡最少：

```toml
subtitle_render = "outline"   # outline | background | plain
subtitle_outline = 0.0        # 0 表示自动，约为 subtitle_size 的 6%（outline 模式）
subtitle_box_padding = 0.0    # 0 表示自动，1920 高时约 6.7 px（background 样式）
```

`subtitle_render = "background"` 给字幕加半透明黑底。默认内边距随输出高度缩放（1920 高时约 6.7 px），也可用 `subtitle_box_padding` 设置。`subtitle_render = "plain"` 使用纯白字。要在渲染时调整外观，用 `reachreel render output/my-job --subtitle-style background`。

竖屏建议：

```toml
subtitle_size = 56
subtitle_max_chars = 14
subtitle_margin_v = 220
subtitle_margin_left = 60
subtitle_margin_right = 60
```

横屏建议：

```toml
subtitle_size = 46
subtitle_max_chars = 18
subtitle_margin_v = 60
```

旧工作目录里的 `subtitle_size`（例如 16/18）是按旧相对单位写的；升级后请显式传新像素值重渲染，例如：

```bash
reachreel render output/xxx --subtitle-size 52
```

---

<a name="audio-mixing"></a>

## 8. BGM 与混音

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `bgm_dir` | `inputs/bgm` | BGM 目录（本地，Git 忽略；不存在时自动创建） | `--background-music-dir` |
| `bgm_file` | 空 | 指定 BGM；为空则从目录随机选 | `--background-music` |
| `bgm_volume` | `0.20` | BGM 基础音量（线性） | `--background-music-volume` |
| `bgm_duck_db` | `-16.0` | BGM 闪避深度；绝对值越大压得越狠 | `--background-music-reduction` |
| `ambient_volume` | `0.16` | 原声环境音基础音量 | `--original-audio-volume` |
| `ambient_duck_db` | `-10.0` | 原声闪避深度 | `--original-audio-reduction` |
| `ambient_clean` | `off` | 户外原声去风噪模式：`off`、`auto` 或 `on` | `--ambient-clean` |
| `loudness` | `-14.0` | 成品响度目标 | `--loudness` |
| `peak_ceiling` | `-1.5` | 真峰值上限 dBTP | — |
| `accurate_loudness` | `true` | 先测量混音，再线性归一 | — |
| `bgm_fade_seconds` | `2.0` | BGM 结尾淡出秒数；`0` 关闭 | `--background-music-fade-out` |

这两个压低参数用 dB 值换算压缩比，约为 `abs(db)/2`，压缩比限制在 2–20。可在 `-48` 到 `0` 之间尝试。例如，旁白播放时 `-20` 比 `-10` 压得更低。数值越接近零，压缩越轻。

如果 BGM 太抢：

```toml
bgm_volume = 0.14
bgm_duck_db = -20.0
```

如果环境声太弱：

```toml
ambient_volume = 0.24
ambient_duck_db = -8.0
```

---

## 9. 渲染

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `output_height` | `0` | 输出高度；0 = 保持源高度。为 0 且素材短边超过 1080 时，`render` 会打印警告：成品保持源分辨率、字幕在 4K 画面上偏小；4K 素材建议传 `--height 1080` | `--height` |
| `output_fps` | `0` | 输出帧率；0 = 保持源帧率 | `--fps` |
| `quality` | `high` | 成片画质：`high` 最清楚，`balanced` 体积和画质平衡，`small` 文件最小。内部各自对应一个 x264 CRF | `--quality` |
| `preset` | `medium` | x264 preset：`veryfast` / `fast` / `medium` / `slow` | — |
| `audio_bitrate` | `192k` | AAC 码率 | — |
| `burn_subtitles` | `true` | `true` 把字幕固定在画面上，`false` 让观众在播放器里开关。CLI 对应 `--subtitle-mode always-on` 和 `--subtitle-mode selectable` | `--subtitle-mode` |
| `workspace` | `output` | `data_root` 下的默认工作目录根 | `--workspace` |
| `cache_enabled` | `true` | 跨工作目录复用 VLM 分析结果和 TTS 音频 | `--no-cache` |
| `cache_dir` | `""` | 共享缓存根目录；空表示平台缓存目录（macOS 为 `~/Library/Caches/reachreel`，旧 `~/.cache/reachreel` 存在时优先复用） | `--cache-dir` |

视频、关键帧和分析设置一致时，共享缓存可复用成功的 VLM 结果。文本和合成设置一致时可复用完整的 TTS WAV，损坏或截断的 WAV 会被跳过。用 `cache_enabled = false`、`REACHREEL_CACHE=0` 或全局 `--no-cache` 可关闭共享缓存。

```bash
reachreel cache info
reachreel cache clean --yes
```

常用：

```toml
# 4K 横屏
output_height = 1080
output_fps = 30
quality = "balanced"

# 竖屏
output_height = 1920
output_fps = 30
subtitle_size = 56
subtitle_max_chars = 14
subtitle_margin_v = 220
```

---

<a name="10-qa-thresholds"></a>

## 10. QA 阈值

QA 阈值可以在配置文件里用 `[qa]` 表覆盖。`reachreel make`、`reachreel check-video --config` 都会读取；`qa.json` 里会记录本次实际使用的阈值。

```toml
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
skip_subtitle_pixels = false
```

| 字段 | 默认 | 说明 | CLI 参数 |
|---|---|---|---|
| `duration_warn_seconds` / `duration_fail_seconds` | `0.5` / `2.0` | 成片与源视频时长差 | — |
| `av_sync_warn_seconds` / `av_sync_fail_seconds` | `0.2` / `0.8` | 音视频流时长差 | — |
| `lufs_warn_delta` / `lufs_fail_delta` | `2.0` / `4.0` | 综合响度与目标值偏差 | — |
| `true_peak_tolerance_db` / `true_peak_ceiling_db` | `0.6` / `0.0` | 真峰值容差；超过 ceiling 直接失败 | — |
| `black_min_seconds` | `0.5` | 黑帧最短检测时长 | — |
| `black_pixel_threshold` | `0.10` | `blackdetect` 的像素阈值 | — |
| `black_longest_fail_seconds` / `black_total_fail_seconds` | `3.0` / `5.0` | 黑帧最长/累计失败阈值 | — |
| `freeze_noise` | `0.0005` | `freezedetect` 噪声容差，越小越严格 | — |
| `freeze_min_seconds` | `3.0` | 冻结画面最短检测时长 | — |
| `freeze_fail_seconds` | `8.0` | 超过该时长判失败 | — |
| `freeze_motion_threshold` | `0.02` | 区分“冻结”与“静态长镜头”的运动量阈值 | — |
| `freeze_sample_seconds` | `20.0` | 每段冻结最多抽样多少秒 | — |
| `clip_peak_db` | `-0.1` | astats 判定满幅的峰值门槛 | — |
| `clip_sample_ratio` | `0.0005` | 满幅样本占比达到该值判为削波 | — |
| `clip_flat_factor` | `0.5` | astats Flat factor 警告门槛 | — |
| `subtitle_char_warn_extra` / `subtitle_char_fail_extra` | `4` / `10` | 每行超出 `subtitle_max_chars` 多少字 | — |
| `subtitle_safe_tolerance_px` / `subtitle_overflow_tolerance_px` | `6` / `20` | 实测字幕边距容差/失败阈值（像素） | — |
| `narration_subtitle_tolerance_seconds` | `0.9` | 旁白与字幕的逐句时间偏差容差 | — |
| `narration_subtitle_fail_ratio` | `0.5` | 偏差句数占比超过该值判失败 | — |
| `skip_subtitle_pixels` | `false` | 关闭实际渲染像素超框检测 | — |

---

## 11. 环境变量

| 环境变量 | 对应字段 |
|---|---|
| `REACHREEL_LANG` | `ui_language` |
| `REACHREEL_CONTENT_LANGUAGE` | `content_language` |
| `REACHREEL_OLLAMA_URL` | `ollama_url` |
| `REACHREEL_VISION_MODEL` | `vision_model` |
| `REACHREEL_LLM_MODEL` | `llm_model` |
| `REACHREEL_VOICE` | `voice` |
| `REACHREEL_BGM_DIR` | `bgm_dir` |
| `REACHREEL_WHISPER_MODEL` | `subtitle_model` |
| `REACHREEL_TTS_ENGINE` | `tts_engine` |
| `REACHREEL_CACHE_DIR` | `cache_dir` |
| `REACHREEL_CACHE` | 设为 `0` / `false` 关闭共享缓存（`cache_enabled`） |
| `FFMPEG_FULL` | 指定带 libass 的 ffmpeg 路径 |

示例：

```bash
export REACHREEL_OLLAMA_URL=http://127.0.0.1:11434
export REACHREEL_VISION_MODEL=qwen3-vl:4b-instruct
reachreel make video.mp4
```

---

## 12. 完整示例

```toml
# 语言
ui_language = "en"
content_language = "zh"

# 模型
ollama_url = "http://localhost:11434"
vision_model = "qwen3-vl:8b-instruct"
llm_model = "qwen3:30b-instruct"
vision_workers = 2
vision_frames_per_shot = 3
cut_completion = "auto"
vision_max_width = 768
vision_frame_dedup = 4.0
llm_temperature = 0.6

# 镜头
shot_sensitivity = 0.32
min_scene_seconds = 1.2
max_scene_seconds = 8.0
max_scenes = 160

# 文案
style = ""  # 留空 = prompts/<lang>/style.txt
brief = "拍摄于云南雨崩，清晨从雨崩村出发，途经冰湖。"
speech_chars_per_second = 3.9  # 英文建议约 14.5
narration_density = 0.55
min_gap_seconds = 0.28
start_offset = 0.7
tail_padding = 0.8
max_speedup = 1.32

# TTS
tts_engine = "kokoro"
tts_language = "zh-CN"      # BCP 47；留空跟随 content_language
kokoro_model = "mlx-community/Kokoro-82M-4bit"
voice = "zf_xiaoxiao"
tts_speed = 1.0
say_voice = "Tingting"

# 字幕
subtitle_model = "mlx-community/whisper-large-v3-turbo"
subtitle_language = ""            # 留空跟随 content_language
subtitle_text = "script"
subtitle_max_chars = 18
subtitle_max_lines = 2
subtitle_max_seconds = 6.0
subtitle_font = "PingFang SC"
subtitle_size = 48
subtitle_render = "outline"  # outline | background | plain
subtitle_outline = 0.0       # 0 = auto（outline 模式）
subtitle_box_padding = 0.0   # 0 = auto（background 样式）
subtitle_preset = ""
subtitle_margin_v = 60
subtitle_margin_left = 50
subtitle_margin_right = 50

# BGM / 混音
bgm_dir = "inputs/bgm"
bgm_file = ""
bgm_volume = 0.20
bgm_duck_db = -16.0
ambient_volume = 0.16
ambient_duck_db = -10.0
loudness = -14.0
peak_ceiling = -1.5
accurate_loudness = true
bgm_fade_seconds = 2.0

# 渲染
output_height = 1080
output_fps = 30
quality = "balanced"
preset = "medium"
audio_bitrate = "192k"
burn_subtitles = true
workspace = "output"
cache_enabled = true
cache_dir = ""

# QA（可选覆盖）
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
```
