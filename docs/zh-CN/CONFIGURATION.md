[English](../en/CONFIGURATION.md) | **简体中文**

# 配置参考

本文列出 `config.toml` 的全部字段、默认值、环境变量和优先级。使用流程见 [USER_GUIDE.md](USER_GUIDE.md)。

---

## 1. 加载方式

```bash
cp config.example.toml config.toml
reachreel run video.mp4 --config config.toml
```

通过 `--config` 显式加载 `config.toml`。省略时，新任务使用内置默认值，已有任务还会沿用工作目录中保存的设置。

<a name="precedence"></a>

### 优先级

从低到高：

1. 内置默认值。
2. 工作目录中保存的设置（如有）。
3. `--config` 指定文件中显式设置的字段。
4. 环境变量（`REACHREEL_*`）。
5. 命令行参数。

工作目录快照会保存 Ollama 的主机、端口及代理路径。如需 URL 中的用户信息、查询参数或片段，运行时须通过显式配置重新提供。

### 路径解析

- `config.toml` 里的 `bgm_dir`、`bgm_file`、`work_root` 如果是相对路径，会相对于 **config 文件所在目录** 解析。
- 命令行传入的路径相对于 **当前工作目录**。
- `~` 会展开为用户目录。

对于 `run`、`analyze` 和 `scan`，显式设置 `work_root`（包括 `work_root = "output"`）会指定父目录并跳过默认路径确认。用 `--work-root DIR` 覆盖父目录，用 `--out DIR` 指定精确目录。迁移时用 `--work-root DIR` 替换旧版指向父目录的 `--out DIR`。`--workdir DIR` 仍是新版 `--out DIR` 的弃用别名。

---

## 2. 最小配置示例

```toml
ui_language = "en"
content_language = "zh"
ollama_url = "http://localhost:11434"
vlm_model = "qwen3-vl:8b-instruct"
llm_model = "qwen3:30b-instruct"
voice = "zf_xiaoxiao"
bgm_dir = "inputs/bgm"
output_height = 1080
output_fps = 30
```

### 语言设置

| 字段 | 默认 | 说明 |
|---|---|---|
| `ui_language` | `en` | CLI / 界面语言：`en` 或 `zh-CN`；`--lang` 优先 |
| `content_language` | `zh` | 成片语言：旁白与字幕；`zh` 或 `en`；决定 `prompts/<lang>/` 与 CLI `--content-language` |

`ui_language` 与 `content_language` 完全独立：界面可以用中文，成片用英文，反之亦然。

---

## 3. 模型与服务

| 字段 | 默认 | 说明 |
|---|---|---|
| `ollama_url` | `http://localhost:11434` | Ollama 地址 |
| `vlm_model` | `qwen3-vl:8b-instruct` | 画面理解模型；低内存可换 `qwen3-vl:4b-instruct` |
| `llm_model` | `qwen3:30b-instruct` | 写稿模型；可换 `qwen3.5:9b`、`qwen3:8b` |
| `vlm_workers` | `2` | VLM 并发数；越大越快，但更吃内存 |
| `vlm_frames_per_scene` | `3` | 每个镜头抽几张关键帧 |
| `cut_completion` | `"auto"` | 已核实切割的完成条件。可在 `analyze` 或 `run` 中用 `--cut-completion` 显式指定 `blade_clear` 或 `piece_separated`。 |
| `vlm_max_width` | `768` | 抽帧长边像素；越小越快、越省内存 |
| `vlm_frame_dedup` | `4.0` | 抽帧后与上一张保留帧的 16×16 灰度差异低于该值就丢弃，可减少送进 VLM 的重复帧；`0` 表示关闭、全部发送 |
| `llm_temperature` | `0.6` | 写稿温度；越低越稳，越高越发散 |

### 试用较短的 Ollama 上下文

如果 `ollama ps` 显示视觉模型分配了很长的上下文，先用相同权重、画面尺寸和抽样方式对照较短的上下文。可从已安装的模型创建本机别名。任务运行期间可以注册别名，使用别名前先等当前模型任务结束。请求不同的上下文会触发模型重载，也可能争用内存。

```sh
cat > /tmp/reachreel-vision-32k.Modelfile <<'EOF'
FROM qwen3-vl:8b-instruct
PARAMETER num_ctx 32768
EOF
ollama create reachreel-qwen3-vl:8b-32k -f /tmp/reachreel-vision-32k.Modelfile
reachreel --no-cache analyze input.mp4 --out output/context-32k --vlm-model reachreel-qwen3-vl:8b-32k --suggest-cuts --json
```

分析期间通过 `ollama ps` 核对实际上下文和模型内存。在独立工作目录用原模型做对照，比较人工标注的动作、主体归属、无依据的断言和裁剪结果。下一次运行省略模型覆盖参数，就会恢复使用配置中的模型。 [Ollama Modelfile 参考](https://docs.ollama.com/modelfile)

---

## 4. 镜头检测

| 字段 | 默认 | 说明 |
|---|---|---|
| `scene_threshold` | `0.32` | FFmpeg scene 分数阈值；越低越敏感，切得越碎 |
| `min_scene_seconds` | `1.2` | 短于此值的场景会尝试合并 |
| `max_scene_seconds` | `8.0` | 长镜头会切成不超过这个长度的块 |
| `max_scenes` | `160` | 场景数上限；超过会均匀合并 |

调参建议：

- 一镜到底 / 慢摇：降低 `scene_threshold` 到 `0.22–0.26`，或增大 `max_scene_seconds`。
- 快切 / 运动镜头：提高 `scene_threshold` 到 `0.38–0.45`，避免碎镜头。
- VLM 太慢：增大 `max_scene_seconds`（减少场景数）、减少 `vlm_frames_per_scene`。`vlm_frame_dedup` 已能把静态长镜头压缩成 1 张；慢摇镜头如果仍然送出近似帧，可以调高它。

---

## 5. 解说词

| 字段 | 默认 | 说明 |
|---|---|---|
| `style_preset` | `oral` | 说话风格预设：`oral`（真人口语聊天感）、`casual`（轻松随拍 Vlog）、`literary`（克制书面散文）、`documentary`（沉稳纪录片）、`commentary`（节奏解说口播） |
| `style` | 空 | 自定义旁白风格描述；非空时覆盖 `style_preset` |
| `script_oral_polish` | `true` | 使用口语预设（`oral`、`casual`、`commentary`）且未填自定义 `style` 时，自动跑一遍口语化润色 |
| `brief` | 空 | 拍摄地、人物、活动等背景；强烈建议填写 |
| `speech_chars_per_second` | `0.0` | 口播速度估算，用于算目标字数；`0` 跟随成片语言（`zh-CN` 为 `3.9`，`en` 为 `14.5`） |
| `narration_density` | `0.62` | 旁白密度 0.2–1.0；0.4 更 Vlog，0.75 更像纪录片 |
| `min_gap_seconds` | `0.28` | 旁白段之间的最小间隔 |
| `start_offset` | `0.7` | 第一段旁白最早开始时间 |
| `tail_padding` | `0.8` | 片尾预留时间 |
| `max_speedup` | `1.32` | 旁白总长超出时允许的最大 atempo 加速 |

### 目标字数怎么算

```text
target_chars ≈ duration × speech_chars_per_second × narration_density
```

例如 90 秒、3.9 字/秒、0.5 密度 → 约 175 字。LLM 会被要求接近这个值；偏少会触发扩写，偏多会触发压缩。

---

## 6. TTS

| 字段 | 默认 | 说明 |
|---|---|---|
| `tts_engine` | `kokoro` | `kokoro`、`qwen3`（基于 MLX 的 Qwen3-TTS，支持情绪指令、音色设计、零样本克隆）或 `say`（macOS 调试用） |
| `tts_language` | `""` | 配音语言，BCP 47 标签（`zh-CN`、`en-US`、`en-GB` 等）。留空跟随 `content_language`。引擎内部代码不外露；音色语言与它不一致会直接报错，详见 [LANGUAGES.md](LANGUAGES.md)。`kokoro` 与 `qwen3` 均支持 `zh-CN`、`en-US`、`en-GB` |
| `kokoro_model` | `mlx-community/Kokoro-82M-4bit` | Kokoro MLX 模型 |
| `qwen3_model` | `""` | Qwen3-TTS MLX 模型；留空自动选择 `mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit`（配置了 `tts_ref_audio` 时自动选 `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16`） |
| `voice` | `""` | 音色名；留空跟随解析后的语言与引擎（`kokoro` 默认 `zf_xiaoxiao`/`af_heart`/`bf_emma`；`qwen3` 默认 `Serena`/`Ryan`）。Kokoro 支持逗号混音，例如 `zf_xiaoxiao,zf_xiaoni` |
| `tts_speed` | `1.0` | 基础语速；`1.0` 正常，`>1` 更快 |
| `tts_instruct` | `""` | Qwen3 `CustomVoice` 情绪/口吻指令，或 `VoiceDesign` 音色描述 |
| `tts_ref_audio` | `""` | Qwen3 `Base` 声音克隆用的 5–10 秒参考干声路径 |
| `tts_ref_text` | `""` | `tts_ref_audio` 对应的准确文本，用于高保真克隆 |
| `tts_temperature` | `0.0` | 生成式 TTS 采样温度（`0` 使用模型默认值） |
| `tts_top_p` | `0.0` | 生成式 TTS 核采样 `top_p`（`0` 使用模型默认值） |
| `tts_top_k` | `0` | 生成式 TTS top-k 采样（`0` 使用模型默认值） |
| `tts_repetition_penalty` | `0.0` | 生成式 TTS 重复惩罚（`0` 使用模型默认值） |
| `tts_seed` | `-1` | 固定随机种子（`>= 0` 可复现；`-1` 为随机） |
| `tts_chunk_pause_seconds` | `0.12` | 单段长文本切分后子句之间的静音停顿（秒） |
| `tts_pitch` | `0.0` | 音高微调（半音，例如 `-1.5` 到 `+1.5`；`0` 关闭） |
| `tts_volume` | `1.0` | 进混音前的人声增益倍率（`1.0` 为原始音量） |
| `say_voice` | `""` | `say` 引擎的音色；留空跟随解析后的语言（`Tingting`、`Samantha`、`Daniel`） |

Qwen3-TTS 内置音色（`CustomVoice`）：

| 音色 | 语言/风格 |
|---|---|
| `Serena` / `Vivian` | 中文（默认 `Serena`），温润 / 明亮女声 |
| `Uncle_Fu` | 中文，沉稳男声 |
| `Dylan` / `Eric` | 中文，北京话 / 四川话 |
| `Ryan` / `Aiden` | 英文（默认 `Ryan`），男声 |

也支持在 `config.toml` 里用 `[tts]` 表写法（如 `engine = "qwen3"`、`speed = 0.95`、`instruct = "..."`、`ref_audio = "..."`），或者在 `script.json` 的单个片段中覆盖 `voice`、`instruct`、`speed` 后单独执行 `reachreel tts <workdir>`。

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

---

## 7. 字幕

| 字段 | 默认 | 说明 |
|---|---|---|
| `whisper_model` | `mlx-community/whisper-large-v3-turbo` | mlx-whisper 模型 |
| `asr_language` | `""` | Whisper 识别提示；留空跟随 `content_language` 的主语言子标签 |
| `subtitle_text` | `script` | `script`：原稿文字 + Whisper 时间戳；`asr`：直接用 Whisper 文字 |
| `subtitle_max_chars` | `0` | 每行最多字数；`0` 跟随成片语言（`zh-CN` 为 `18`，`en` 为 `42`） |
| `subtitle_max_lines` | `2` | 每条字幕最多行数 |
| `subtitle_max_seconds` | `6.0` | 单条字幕最长显示时间 |
| `subtitle_font` | `""` | 字体；留空跟随成片语言（`zh-CN` 为 `PingFang SC`，`en` 为 `Helvetica Neue`） |
| `subtitle_size` | `48` | 字幕字号（输出像素） |
| `subtitle_preset` | `""` | 平台安全区预设：`douyin` / `reels` / `shorts` / `landscape` |
| `subtitle_render` | `outline` | `outline`：白字 + 黑描边 + 轻微阴影，只盖住笔画边缘；`box`：半透明黑底色块（旧行为，遮挡更多画面）；`none`：纯白字，无描边无阴影（亮画面容易被吃掉） |
| `subtitle_outline` | `0.0` | 描边宽度（输出像素），仅 `outline` 模式；`0` 表示自动，约为 `subtitle_size` 的 6% |
| `subtitle_box_padding` | `0.0` | 文字四周内边距（输出像素），仅 `box` 模式；`0` 表示自动，1920 高时约 6.7 px |
| `subtitle_margin_v` | `36` | 底部安全边距（输出像素） |
| `subtitle_margin_left` | `50` | 左侧安全边距（输出像素） |
| `subtitle_margin_right` | `50` | 右侧安全边距（输出像素） |

硬字幕会生成 `subtitles.ass`，其中 `PlayResX/Y` 等于输出分辨率，所以上面的字号和边距就是成片里的真实像素，不再受 libass 默认 384×288 缩放影响。软字幕仍然使用 `subtitles.srt`。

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

### 字幕样式

默认就是主流平台的做法：白色字、黑色描边、轻微阴影，没有底色块，对画面遮挡最少：

```toml
subtitle_render = "outline"   # outline | box | none
subtitle_outline = 0.0        # 0 表示自动，约为 subtitle_size 的 6%（outline 模式）
subtitle_box_padding = 0.0    # 0 表示自动，1920 高时约 6.7 px（box 模式）
```

`subtitle_render = "box"` 恢复旧的半透明黑底色块，内边距随输出高度缩放（1920 高时约 6.7 px），可用 `subtitle_box_padding` 固定。`subtitle_render = "none"` 是纯白字：只有字幕所在区域整体偏暗时才建议使用。已有工作目录会沿用保存的设置。想复现旧观感时，在 `render` 上传 `--subtitle-render box`：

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

## 8. BGM 与混音

| 字段 | 默认 | 说明 |
|---|---|---|
| `bgm_dir` | `inputs/bgm` | BGM 目录（本地，Git 忽略；不存在时自动创建） |
| `bgm_file` | 空 | 指定 BGM；为空则从目录随机选 |
| `bgm_volume` | `0.20` | BGM 基础音量（线性） |
| `bgm_duck_db` | `-16.0` | BGM 闪避深度；绝对值越大压得越狠 |
| `ambient_volume` | `0.16` | 原声环境音基础音量 |
| `ambient_duck_db` | `-10.0` | 原声闪避深度 |
| `target_lufs` | `-14.0` | 成品响度目标 |
| `true_peak` | `-1.5` | 真峰值上限 dBTP |
| `two_pass_loudnorm` | `true` | 先测量混音，再线性归一 |
| `bgm_fade_seconds` | `2.0` | BGM 结尾淡出秒数；`0` 关闭 |

`bgm_duck_db` / `ambient_duck_db` 会换算成 `sidechaincompress` 的 ratio（约 `abs(db)/2`，限制在 2–20）。不是精确的 dB 衰减，而是“压多狠”的近似控制。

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

| 字段 | 默认 | 说明 |
|---|---|---|
| `output_height` | `0` | 输出高度；0 = 保持源高度。为 0 且素材短边超过 1080 时，`render` 会打印警告：成品保持源分辨率、字幕在 4K 画面上偏小；4K 素材建议传 `--height 1080` |
| `output_fps` | `0` | 输出帧率；0 = 保持源帧率 |
| `crf` | `18` | x264 CRF；越大文件越小 |
| `preset` | `medium` | x264 preset：`veryfast` / `fast` / `medium` / `slow` |
| `audio_bitrate` | `192k` | AAC 码率 |
| `burn_subtitles` | `true` | 是否烧硬字幕 |
| `work_root` | `output` | 默认工作目录根 |
| `cache_enabled` | `true` | 跨工作目录复用 VLM 分析结果和 TTS 音频 |
| `cache_dir` | `""` | 共享缓存根目录；空表示平台缓存目录（macOS 为 `~/Library/Caches/reachreel`，旧 `~/.cache/reachreel` 存在时优先复用） |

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
crf = 20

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

QA 阈值可以在配置文件里用 `[qa]` 表覆盖。`reachreel run`、`reachreel qa --config` 都会读取；`qa.json` 里会记录本次实际使用的阈值。

```toml
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
skip_subtitle_pixels = false
```

| 字段 | 默认 | 说明 |
|---|---|---|
| `duration_warn_seconds` / `duration_fail_seconds` | `0.5` / `2.0` | 成片与源视频时长差 |
| `av_sync_warn_seconds` / `av_sync_fail_seconds` | `0.2` / `0.8` | 音视频流时长差 |
| `lufs_warn_delta` / `lufs_fail_delta` | `2.0` / `4.0` | 综合响度与目标值偏差 |
| `true_peak_tolerance_db` / `true_peak_ceiling_db` | `0.6` / `0.0` | 真峰值容差；超过 ceiling 直接失败 |
| `black_min_seconds` | `0.5` | 黑帧最短检测时长 |
| `black_pixel_threshold` | `0.10` | `blackdetect` 的像素阈值 |
| `black_longest_fail_seconds` / `black_total_fail_seconds` | `3.0` / `5.0` | 黑帧最长/累计失败阈值 |
| `freeze_noise` | `0.0005` | `freezedetect` 噪声容差，越小越严格 |
| `freeze_min_seconds` | `3.0` | 冻结画面最短检测时长 |
| `freeze_fail_seconds` | `8.0` | 超过该时长判失败 |
| `freeze_motion_threshold` | `0.02` | 区分“冻结”与“静态长镜头”的运动量阈值 |
| `freeze_sample_seconds` | `20.0` | 每段冻结最多抽样多少秒 |
| `clip_peak_db` | `-0.1` | astats 判定满幅的峰值门槛 |
| `clip_sample_ratio` | `0.0005` | 满幅样本占比达到该值判为削波 |
| `clip_flat_factor` | `0.5` | astats Flat factor 警告门槛 |
| `subtitle_char_warn_extra` / `subtitle_char_fail_extra` | `4` / `10` | 每行超出 `subtitle_max_chars` 多少字 |
| `subtitle_safe_tolerance_px` / `subtitle_overflow_tolerance_px` | `6` / `20` | 实测字幕边距容差/失败阈值（像素） |
| `narration_subtitle_tolerance_seconds` | `0.9` | 旁白与字幕的逐句时间偏差容差 |
| `narration_subtitle_fail_ratio` | `0.5` | 偏差句数占比超过该值判失败 |
| `skip_subtitle_pixels` | `false` | 关闭实际渲染像素超框检测 |

---

## 11. 环境变量

| 环境变量 | 对应字段 |
|---|---|
| `REACHREEL_LANG` | `ui_language` |
| `REACHREEL_CONTENT_LANGUAGE` | `content_language` |
| `REACHREEL_OLLAMA_URL` | `ollama_url` |
| `REACHREEL_VLM_MODEL` | `vlm_model` |
| `REACHREEL_LLM_MODEL` | `llm_model` |
| `REACHREEL_VOICE` | `voice` |
| `REACHREEL_BGM_DIR` | `bgm_dir` |
| `REACHREEL_WHISPER_MODEL` | `whisper_model` |
| `REACHREEL_TTS_ENGINE` | `tts_engine` |
| `REACHREEL_CACHE_DIR` | `cache_dir` |
| `REACHREEL_CACHE` | 设为 `0` / `false` 关闭共享缓存（`cache_enabled`） |
| `FFMPEG_FULL` | 指定带 libass 的 ffmpeg 路径 |

示例：

```bash
export REACHREEL_OLLAMA_URL=http://127.0.0.1:11434
export REACHREEL_VLM_MODEL=qwen3-vl:4b-instruct
reachreel run video.mp4
```

---

## 12. 完整示例

```toml
# 语言
ui_language = "en"
content_language = "zh"

# 模型
ollama_url = "http://localhost:11434"
vlm_model = "qwen3-vl:8b-instruct"
llm_model = "qwen3:30b-instruct"
vlm_workers = 2
vlm_frames_per_scene = 3
cut_completion = "auto"
vlm_max_width = 768
vlm_frame_dedup = 4.0
llm_temperature = 0.6

# 镜头
scene_threshold = 0.32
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
whisper_model = "mlx-community/whisper-large-v3-turbo"
asr_language = ""            # 留空跟随 content_language
subtitle_text = "script"
subtitle_max_chars = 18
subtitle_max_lines = 2
subtitle_max_seconds = 6.0
subtitle_font = "PingFang SC"
subtitle_size = 48
subtitle_render = "outline"  # outline | box | none
subtitle_outline = 0.0       # 0 = auto（outline 模式）
subtitle_box_padding = 0.0   # 0 = auto（box 模式）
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
target_lufs = -14.0
true_peak = -1.5
two_pass_loudnorm = true
bgm_fade_seconds = 2.0

# 渲染
output_height = 1080
output_fps = 30
crf = 20
preset = "medium"
audio_bitrate = "192k"
burn_subtitles = true
work_root = "output"
cache_enabled = true
cache_dir = ""

# QA（可选覆盖）
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
```
