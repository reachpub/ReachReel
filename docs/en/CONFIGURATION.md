**English** | [简体中文](../zh-CN/CONFIGURATION.md)

# Configuration Reference

This document lists every `config.toml` field, default value, environment variable, and precedence rule. For the usage workflow see [USER_GUIDE.md](USER_GUIDE.md).

---

<a name="config-loading"></a>

## 1. How configuration is loaded

Settings live in the platform configuration directory, never in the code checkout:

| File | macOS | Linux |
|---|---|---|
| `config.toml` | `~/Library/Application Support/reachreel/config.toml` | `~/.config/reachreel/config.toml` |

The installer creates that file. New jobs load it automatically, even when you invoke ReachReel from another folder. `reachreel doctor` prints the exact path on your machine. `uv tool install` and other wheel installs use built-in defaults until the file exists or you pass `--config FILE`.

Media lives in a visible folder so you can browse the videos you made:

| Folder | Default |
|---|---|
| `data_root` | `~/reach-workspace/reachreel` |
| music | `~/reach-workspace/reachreel/inputs/bgm/` |
| job directories and finished videos | `~/reach-workspace/reachreel/output/` |

Set `data_root` to choose where ReachReel looks for music and saves new jobs. To put existing media there too, copy it yourself. Use the installer prompt or `--data-dir DIR` to set the directory during installation. A settings file stays in the platform configuration directory because it is edited rarely; `reachreel --help` and `reachreel doctor` both print its path.

ReachReel uses `~/reach-workspace/reachreel` as its default data directory, not the parent `~/reach-workspace`. Use the ReachReel-specific directory when locating jobs and assets.

Existing jobs reuse the production settings saved in their work directories, including absolute background music paths. Use `--config FILE` to point an existing job at a different music folder or track, or to choose settings for a new job.

```bash
reachreel make video.mp4 --config alternate.toml
```

### Changing settings from the CLI

You never have to find the file:

```bash
reachreel config path                      # where the settings file lives
reachreel config list                      # every key and the value in effect
reachreel config get quality               # one value
reachreel config set quality balanced      # change one value (writes the file)
reachreel config set freeze_min_seconds 4  # [qa] keys are written into [qa]
reachreel config unset quality             # back to the default
reachreel config edit                      # open it in $EDITOR
reachreel config init --data-dir ~/reels   # create it (same starter install.sh writes)
```

`config set` validates the key name and the value, keeps comments and every other key, and prints the value that is actually in effect. `config list --format json` and `config get --format json` support scripts. `data_root`, `workspace`, `bgm_dir`, `bgm_file` and `tts_ref_audio` are paths, so `config list` shows them resolved.

### Precedence

From lowest to highest:

1. Built-in defaults.
2. The installation's `config.toml` for new jobs started without `--config`. For existing jobs, the settings saved in the work directory.
3. Keys explicitly set in the file passed with `--config`.
4. Environment variables (`REACHREEL_*`).
5. Command-line options.

The work directory snapshot saves the Ollama host, port, and proxy path. URL user information, query parameters, and fragments must be supplied again through explicit runtime configuration if needed.

### Path resolution

- Defaults and values in `config.toml` resolve relative to **`data_root`**. A bare `data_root` (or leaving it out) means the platform data folder above.
- Paths passed on the command line or through environment variables resolve relative to the **current working directory**, because that is what the person typing them expects.
- `~` expands to your home directory.
- A relative `data_root` in `config.toml` resolves relative to the current working directory.

For `make`, `analyze`, `scan`, and `run`, setting `workspace` in the loaded configuration selects the output parent and skips the default output confirmation. Override it for one invocation with `--workspace DIR`.

<a name="migrate-legacy-config"></a>

### Convert settings from an early source installation

Use this table if your installation reads `config.toml` from the checkout, as revision `b4a071f` did. The official 0.7.0 wheel already uses the current names and platform configuration directory. See [Back up and continue an older job](USER_GUIDE.md#upgrade-legacy-installation) for the full procedure.

1. Copy the old `config.toml` to `converted.toml` and edit the copy. Set an absolute `data_root` for ReachReel media. In the old file, a relative `workspace`, `bgm_dir`, `bgm_file`, or `tts_ref_audio` was resolved against the old config file's directory. Convert each to an absolute path first, then point it at the backed-up test copy where appropriate. A new relative value resolves against `data_root`.
2. Apply the mappings below. Remove the old keys from the copy. If the old file sets both `workspace` and `work_root`, preserve the effective `workspace`. Check any launch scripts and exported environment variables for the old names too.
3. Run the following commands from a directory outside both checkouts. Use absolute paths to your copies. Compare the resolved paths and model, language, audio, and quality settings with the old job and your intended mappings. Loading a file can succeed while ignoring unknown keys.

```bash
reachreel config list --config "/path/to/converted.toml" --format json
reachreel doctor --config "/path/to/converted.toml" --format json
```

| Where | Old name | Current name |
|---|---|---|
| Installer | `--workspace DIR` | `--data-dir DIR` |
| Production | `--workspace DIR` | `--workspace DIR` |
| Config | `work_root` | `workspace` |
| Config | `vlm_model` | `vision_model` |
| Config | `vlm_workers` | `vision_workers` |
| Config | `vlm_frames_per_scene` | `vision_frames_per_shot` |
| Config | `vlm_frame_dedup` | `vision_frame_dedup` |
| Config | `vlm_max_width` | `vision_max_width` |
| Config | `scene_threshold` | `shot_sensitivity` |
| Config | `crf` | `quality` |
| Config | `target_lufs` | `loudness` |
| Config | `true_peak` | `peak_ceiling` |
| Config | `two_pass_loudnorm` | `accurate_loudness` |
| Config | `whisper_model` | `subtitle_model` |
| Config | `asr_language` | `subtitle_language` |
| Environment | `REACHREEL_VLM_MODEL` | `REACHREEL_VISION_MODEL` |
| CLI | `--vlm-model` / `--vlm-workers` / `--vlm-frames` / `--vlm-dedup` | `--vision-model` / `--vision-workers` / `--vision-frames` / `--vision-dedup` |
| CLI | `--scene-threshold` | `--shot-sensitivity` |
| CLI | `--crf` / `--target-lufs` | `--quality` / `--loudness` |
| CLI | `--whisper-model` / `--asr-language` | `--subtitle-model` / `--subtitle-language` |
| CLI | `--only vlm` / `--only scenes` | `--only analyze` |
| CLI | `--only subtitles` / `--only qa` | `--only subtitle` / `--only check-video` |

`quality` accepts three presets. For old CRFs of 18, 23, and 28, choose `high`, `balanced`, and `small`, respectively. Other numbers have no exact preset. Choose a preset and inspect the new render. Old CLI options and old `--only` aliases are rejected.

---

## 2. Minimal configuration example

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

### Language settings

| Field | Default | Description | CLI option |
|---|---|---|---|
| `ui_language` | `en` | Interface language (`en` or `zh-CN`), overridden by `--ui-language` | `--ui-language` |
| `content_language` | `zh` | Narration and subtitle text (`zh` or `en`), overridden by `--content-language`; selects `prompts/<lang>/` | `--content-language` |

On `make` and other commands that offer it, `--language` sets the interface and content language and makes voiceover follow the content language. `--ui-language`, `--content-language`, and `--voice-language` can override their own settings. For example, `--language en --ui-language zh` uses a Chinese interface for an English video. Pass `--voice-language ""` to clear a saved or configured voiceover language. When the effective voiceover language changes, an incompatible Kokoro voice from an earlier settings layer gives way to the default voice for that language.

---

## 3. Models and services

| Field | Default | Description | CLI option |
|---|---|---|---|
| `ollama_url` | `http://localhost:11434` | Ollama URL | `--ollama-url` |
| `vision_model` | `qwen3-vl:8b-instruct` | Model that watches the footage; use `qwen3-vl:4b-instruct` on low memory | `--vision-model` |
| `llm_model` | `qwen3:30b-instruct` | Script-writing model; `qwen3.5:9b` and `qwen3:8b` are alternatives | `--llm-model` |
| `vision_workers` | `2` | How many shots are analyzed at the same time; higher is faster but uses more memory | `--vision-workers` |
| `vision_frames_per_shot` | `3` | How many pictures are looked at per shot | `--vision-frames` |
| `long_video_overview` | `false` | For videos of at least ten minutes with a non-travel style, sample up to three images per window for narration. Disable for detailed action timing, tracking or cut evidence. | `--long-video-overview` |
| `cut_completion` | `"auto"` | Completion criterion for a verified cut. Set `blade_clear` or `piece_separated` with `--cut-completion` on `analyze` or `make` to specify the check explicitly. | `--cut-completion` |
| `vision_max_width` | `768` | Long-edge pixel size of extracted frames; smaller is faster and uses less memory | — |
| `vision_frame_dedup` | `4.0` | Pictures whose 16x16 grayscale difference from the previous kept one is below this are dropped before the model call; `0` sends every picture | `--vision-dedup` |
| `llm_temperature` | `0.6` | Script-writing temperature; lower is steadier, higher is more varied | — |

### Trial a smaller Ollama context

If `ollama ps` reports a large context for the vision model, first test a shorter context with the same model weights, frame size, and sampling. Create a local alias from an installed model. The alias can be registered while jobs are active. Wait until the current model workloads finish before using the alias, because requests for a different context can reload the runner and contend for memory.

```sh
cat > /tmp/reachreel-vision-32k.Modelfile <<'EOF'
FROM qwen3-vl:8b-instruct
PARAMETER num_ctx 32768
EOF
ollama create reachreel-qwen3-vl:8b-32k -f /tmp/reachreel-vision-32k.Modelfile
reachreel --no-cache analyze input.mp4 --workspace output/context-32k --vision-model reachreel-qwen3-vl:8b-32k --suggest-cuts --format json
```

Verify the effective context and model memory with `ollama ps` during analysis. Compare labeled occurrences, subject attribution, unsupported claims, and cuts against a separate work directory using the base model. Omit the model override on the next job to use the configured model again. [Ollama Modelfile reference](https://docs.ollama.com/modelfile)

---

## 4. Scene detection

| Field | Default | Description | CLI option |
|---|---|---|---|
| `shot_sensitivity` | `0.32` | FFmpeg scene score threshold; lower is more sensitive and cuts into smaller pieces | `--shot-sensitivity` |
| `min_scene_seconds` | `1.2` | Scenes shorter than this are candidates for merging | — |
| `max_scene_seconds` | `8.0` | Long takes are split into chunks no longer than this | — |
| `max_scenes` | `160` | Maximum number of scenes; excess scenes are merged evenly | — |

Tuning suggestions:

- Continuous single take / slow pan: lower `shot_sensitivity` to `0.22–0.26`, or increase `max_scene_seconds`.
- Fast cuts / action footage: raise `shot_sensitivity` to `0.38–0.45` to avoid fragmented scenes.
- The analysis is too slow: increase `max_scene_seconds` (fewer scenes) and reduce `vision_frames_per_shot`. `vision_frame_dedup` already collapses static shots to a single frame; raise it when a slow pan still sends near-identical frames.

---

## 5. Narration script

| Field | Default | Description | CLI option |
|---|---|---|---|
| `style_preset` | `oral` | Speaking style preset: `oral`, `casual`, `literary`, `documentary`, `commentary`, `citywalk` (street walk with breathing room), `travel_vlog` (hook-first travel creator), `street_doc` (warm street documentary) | `--narration-preset` |
| `speech_tone` | `""` | Speech register override: `casual` (short spoken phrasing), `balanced` (natural flow), or `formal` (structured written prose); empty inherits from `style_preset` | `--speech-tone` |
| `style` | Empty | Custom narration style prompt; when non-empty, overrides `style_preset` | `--narration-style` |
| `script_oral_polish` | `true` | Run a spoken-delivery polish pass when using a spoken preset (`oral`, `casual`, `commentary`) without a custom `style` | `--oral-polish`, `--no-oral-polish` |
| `brief` | Empty | Background such as shooting location, people, and activities; strongly recommended | `--video-context` |
| `speech_chars_per_second` | `0.0` | Speech-rate estimate for the target character count; `0` follows the content language (`3.9` for `zh-CN`, `14.5` for `en`) | — |
| `narration_density` | `0.62` | Narration density 0.2–1.0; 0.4 is more vlog-like, 0.75 is more documentary-like | `--narration-amount` |
| `min_gap_seconds` | `0.28` | Minimum gap between narration segments | — |
| `start_offset` | `0.7` | Earliest start time for the first narration segment | — |
| `tail_padding` | `0.8` | Time reserved at the end of the video | — |
| `max_speedup` | `1.32` | Maximum atempo speedup allowed when total narration runs long | `--max-speedup` |

### How the target character count is calculated

```text
target_chars ≈ duration × speech_chars_per_second × narration_density
```

For example, 90 seconds at 3.9 characters/second and 0.5 density → about 175 characters. The LLM is asked to approach this value; coming in low triggers expansion, and coming in high triggers compression.

---

## 6. TTS

[Listen to a voice](USER_GUIDE.md#choose-voice) or [adjust the voiceover in an existing job](USER_GUIDE.md#adjust-voiceover).

| Field | Default | Description | CLI option |
|---|---|---|---|
| `tts_engine` | `kokoro` | `kokoro`, `qwen3` (expressive CustomVoice / VoiceDesign / Base cloning via MLX), `indextts` (clear zero-shot cloning via MLX), or `say` (macOS debug fallback) | `--voice-engine` |
| `tts_language` | `""` | Voiceover language as a BCP 47 tag (`zh-CN`, `en-US`, `en-GB`, ...). Empty follows `content_language`. Engine codes stay internal, and a voice whose language disagrees is rejected; see [LANGUAGES.md](LANGUAGES.md). `zh-CN`, `en-US`, and `en-GB` are validated for `kokoro` and `qwen3` | `--voice-language` |
| `kokoro_model` | `mlx-community/Kokoro-82M-4bit` | Kokoro MLX model | — |
| `qwen3_model` | `""` | Qwen3-TTS MLX model; empty auto-selects `mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit` (or `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16` when `tts_ref_audio` is set) | `--qwen3-model` |
| `indextts_model` | `mlx-community/IndexTTS-1.5` | IndexTTS MLX model for zero-shot voice cloning | `--indextts-model` |
| `voice_profile` | `""` | Named reusable local voice profile stored under `data_root/voices/<name>` | `--voice-profile` |
| `voice_polish` | `raw` | Narration clarity and EQ polish preset: `raw`, `crisp`, `crisp_magnetic`, or `ultra_clear` | `--voice-polish` |
| `voice` | `""` | Voice name; empty follows the resolved language and engine (`zf_xiaoxiao`/`af_heart`/`bf_emma` for `kokoro`; `Serena`/`Ryan` for `qwen3`). Kokoro also accepts comma-separated voice blending such as `zf_xiaoxiao,zf_xiaoni` | `--voice` |
| `tts_speed` | `1.0` | Base speech rate; `1.0` is normal, `>1` is faster | `--voice-speed` |
| `tts_instruct` | `""` | Natural-language emotion/delivery instruction for Qwen3 `CustomVoice`, or voice description for `VoiceDesign` | `--voice-instructions` |
| `tts_ref_audio` | `""` | 5–10 s reference audio path for Qwen3 `Base` zero-shot voice cloning | `--voice-reference-audio` |
| `tts_ref_text` | `""` | Exact transcript of `tts_ref_audio` for higher-fidelity cloning | `--voice-reference-text` |
| `tts_temperature` | `0.0` | Sampling temperature for generative TTS (`0` uses model default) | `--tts-temperature` |
| `tts_top_p` | `0.0` | Nucleus sampling `top_p` (`0` uses model default) | `--tts-top-p` |
| `tts_top_k` | `0` | Top-k sampling (`0` uses model default) | `--tts-top-k` |
| `tts_repetition_penalty` | `0.0` | Repetition penalty (`0` uses model default) | `--tts-repetition-penalty` |
| `tts_seed` | `-1` | Fixed RNG seed (`>= 0` for reproducible synthesis; `-1` is random) | `--tts-seed` |
| `tts_chunk_pause_seconds` | `0.12` | Silence pause in seconds between split sub-chunks within one segment | `--tts-chunk-pause` |
| `tts_pitch` | `0.0` | Pitch shift in semitones (e.g. `-1.5` to `+1.5`; `0` disables) | `--voice-pitch` |
| `tts_volume` | `1.0` | Pre-mix narration gain multiplier (`1.0` = unity) | `--voice-volume` |
| `say_voice` | `""` | Voice for the `say` engine; empty follows the resolved language (`Tingting`, `Samantha`, `Daniel`) | — |

Qwen3-TTS voices (`CustomVoice`):

| Voice | Language / style |
|---|---|
| `Serena` / `Vivian` | Chinese (default `Serena`), warm / bright female |
| `Uncle_Fu` | Chinese, mature male |
| `Dylan` / `Eric` | Chinese, Beijing / Sichuan dialect |
| `Ryan` / `Aiden` | English (default `Ryan`), male |

You can also place a `[tts]` table in `config.toml` (for example `engine = "qwen3"`, `speed = 0.95`, `instruct = "..."`, `ref_audio = "..."`), or override `voice`, `instruct`, and `speed` on individual items inside `script.json` before running `reachreel voiceover <workdir>`.

Kokoro Chinese voices (`zh-CN`):

| Voice | Gender / style |
|---|---|
| `zf_xiaoxiao` | Female, default, clear |
| `zf_xiaobei` | Female, lighter |
| `zf_xiaoni` | Female, more lively |
| `zf_xiaoyi` | Female, gentler |
| `zm_yunjian` | Male, steadier |
| `zm_yunxi` | Male, younger |
| `zm_yunxia` | Male, milder |
| `zm_yunyang` | Male, brighter |

Kokoro English voices (requires `uv pip install 'reachreel[tts-en]'` and `python -m spacy download en_core_web_sm`):

| Voice | Accent / gender |
|---|---|
| `af_heart` | `en-US`, female, default |
| `af_bella` / `af_sarah` / `af_nova` | `en-US`, female |
| `am_michael` / `am_adam` / `am_liam` | `en-US`, male |
| `bf_emma` | `en-GB`, female, default |
| `bf_alice` / `bf_isabella` / `bf_lily` | `en-GB`, female |
| `bm_george` / `bm_daniel` / `bm_lewis` | `en-GB`, male |

> `say` is only for quickly validating the pipeline when Kokoro is not installed properly; it is not recommended as a production voice.

<a name="advanced-voiceover"></a>

### Advanced voiceover settings

Use these options with `make` or `voiceover` to override the corresponding configuration fields for one command.

| Option | Configuration field | What it does |
|---|---|---|
| `--voice-pitch SEMITONES` | `tts_pitch` | Shifts pitch in semitones. Negative values lower the voice and positive values raise it. The default is `0.0`. |
| `--voice-volume MULTIPLIER` | `tts_volume` | Changes the voiceover volume before mixing. `1.0` is the original level. |
| `--voice-reference-audio FILE` | `tts_ref_audio` | Supplies a voice sample to Qwen3 Base. A clear 5–10 second recording works best. |
| `--voice-reference-text TEXT` | `tts_ref_text` | Supplies the exact words spoken in the reference recording. |

To make the voice lower and slightly louder in an existing job, regenerate the voiceover and then resume the video.

```bash
reachreel voiceover output/my-job --voice-pitch -1.5 --voice-volume 1.15
reachreel make output/my-job
```

To use a recording as a voice sample, check the file with `doctor`, then give Qwen3 the recording and the words spoken in it. Replace the example path and text with your own.

```bash
reachreel doctor --language en --voice-engine qwen3 --voice-reference-audio "./voice-sample.wav"
reachreel make video.mp4 --language en --voice-engine qwen3 \
  --voice-reference-audio "./voice-sample.wav" \
  --voice-reference-text "This is my reference recording."
```

Sampling options such as `--tts-temperature`, `--tts-top-p`, `--tts-top-k`, `--tts-repetition-penalty`, and `--tts-seed` appear under **Advanced voiceover settings** in `make --help` and `voiceover --help`.

---

## 7. Subtitles

| Field | Default | Description | CLI option |
|---|---|---|---|
| `subtitle_model` | `mlx-community/whisper-large-v3-turbo` | mlx-whisper model | `--subtitle-model` |
| `subtitle_language` | `""` | Whisper recognition hint; empty follows the primary subtag of `content_language` | — |
| `subtitle_text` | `script` | `script`: script text + Whisper timestamps; `asr`: use Whisper text directly | — |
| `subtitle_max_chars` | `0` | Maximum characters per line; `0` follows the content language (`18` for `zh-CN`, `42` for `en`) | `--subtitle-chars-per-line` |
| `subtitle_max_lines` | `2` | Maximum lines per subtitle cue | — |
| `subtitle_max_seconds` | `6.0` | Maximum display time for a single subtitle cue | — |
| `subtitle_font` | `""` | Font; empty follows the content language (`PingFang SC` for `zh-CN`, `Helvetica Neue` for `en`) | — |
| `subtitle_size` | `48` | Subtitle font size (output pixels) | `--subtitle-size` |
| `subtitle_preset` | `""` | Platform safe-area preset: `douyin` / `reels` / `shorts` / `landscape` | `--subtitle-preset` |
| `subtitle_render` | `outline` | Subtitle appearance. Use `outline` for white text with a black stroke, `background` for a translucent black background, or `plain` for plain white text | `--subtitle-style` |
| `subtitle_outline` | `0.0` | Stroke thickness in output pixels, `outline` mode only; `0` means auto (about 6% of `subtitle_size`) | `--subtitle-outline` |
| `subtitle_box_padding` | `0.0` | Padding around the text in output pixels, `background` style only; `0` means auto (about 6.7 px at 1920 height) | `--subtitle-background-padding` |
| `subtitle_margin_v` | `36` | Bottom safe margin (output pixels) | `--subtitle-margin-bottom` |
| `subtitle_margin_left` | `50` | Left safe margin (output pixels) | `--subtitle-margin-left` |
| `subtitle_margin_right` | `50` | Right safe margin (output pixels) | `--subtitle-margin-right` |

`--subtitle-timing` chooses how subtitles are timed for the current command.

Hard subtitles generate `subtitles.ass`, where `PlayResX/Y` equals the output resolution. The font size and margins above are therefore real pixels in the final video and are no longer affected by libass's default 384×288 scaling. On narrow frames, FFmpeg wraps long hard-subtitle lines at the side margins. Chinese wrapping in the generated ASS requires a build with libass Unicode line breaking, such as current Homebrew `ffmpeg-full`. The separate `subtitles.srt` and cue times stay the same.

When normal wrapping leaves a cue too wide, ReachReel tries additional breaks in long words, identifiers, and runs of punctuation. If that still leaves the cue too wide, it narrows the glyphs horizontally for that cue.

Platform presets set the three margins and take precedence over `subtitle_margin_*`:

```toml
subtitle_preset = "douyin"   # douyin | reels | shorts | landscape
```

| Preset | Bottom | Left | Right |
|---|---|---|---|
| `douyin` | 280 | 80 | 80 |
| `reels` | 260 | 90 | 90 |
| `shorts` | 320 | 80 | 80 |
| `landscape` | 40 | 60 | 60 |

Leave `subtitle_preset = ""` to tune `subtitle_margin_*` manually.

<a name="subtitle-look"></a>

### Subtitle look

The default is the style most platforms use: white fill, black stroke, a soft shadow, and no background block, so the footage stays visible:

```toml
subtitle_render = "outline"   # outline | background | plain
subtitle_outline = 0.0        # 0 = auto, about 6% of subtitle_size (outline mode)
subtitle_box_padding = 0.0    # 0 = auto, about 6.7 px at 1920 height (background style)
```

`subtitle_render = "background"` puts text on a translucent black background. Its default padding scales with the output height (about 6.7 px at 1920), and `subtitle_box_padding` sets it explicitly. `subtitle_render = "plain"` draws plain white text. To change the look for a render, use `reachreel render output/my-job --subtitle-style background`.

Portrait recommendations:

```toml
subtitle_size = 56
subtitle_max_chars = 14
subtitle_margin_v = 220
subtitle_margin_left = 60
subtitle_margin_right = 60
```

Landscape recommendations:

```toml
subtitle_size = 46
subtitle_max_chars = 18
subtitle_margin_v = 60
```

Older work directories contain `subtitle_size` values (for example 16/18) written in the old relative units; after upgrading, pass explicit pixel values and re-render, for example:

```bash
reachreel render output/xxx --subtitle-size 52
```

---

<a name="audio-mixing"></a>

## 8. BGM and mixing

| Field | Default | Description | CLI option |
|---|---|---|---|
| `bgm_dir` | `inputs/bgm` | BGM directory (local, Git-ignored, created automatically) | `--background-music-dir` |
| `bgm_file` | Empty | Specific BGM; when empty, a track is chosen at random from the directory | `--background-music` |
| `bgm_volume` | `0.20` | Base BGM volume (linear) | `--background-music-volume` |
| `bgm_duck_db` | `-16.0` | BGM ducking depth; a larger absolute value ducks harder | `--background-music-reduction` |
| `ambient_volume` | `0.16` | Base ambient audio volume | `--original-audio-volume` |
| `ambient_duck_db` | `-10.0` | Ambient ducking depth | `--original-audio-reduction` |
| `ambient_clean` | `off` | Outdoor wind-noise cleanup for original ambient audio: `off`, `auto`, or `on` | `--ambient-clean` |
| `loudness` | `-14.0` | Target loudness for the final mix | `--loudness` |
| `peak_ceiling` | `-1.5` | True-peak ceiling in dBTP | — |
| `accurate_loudness` | `true` | Measure the mix first, then linear-normalize | — |
| `bgm_fade_seconds` | `2.0` | Fade the BGM out over the final N seconds; `0` disables | `--background-music-fade-out` |

Both reduction settings use dB values to choose a compression ratio, approximately `abs(db)/2`, within 2–20. Try a value from `-48` to `0`. For example, `-20` lowers the sound more than `-10` during narration. Values closer to zero give lighter compression.

If the BGM is too dominant:

```toml
bgm_volume = 0.14
bgm_duck_db = -20.0
```

If the ambient sound is too weak:

```toml
ambient_volume = 0.24
ambient_duck_db = -8.0
```

---

## 9. Rendering

| Field | Default | Description | CLI option |
|---|---|---|---|
| `output_height` | `0` | Output height; 0 = keep the source height. With 0 and a source whose short side is above 1080, `render` logs a warning: the file stays at source resolution and the subtitle size looks small on a 4K frame. Pass `--height 1080` for 4K footage | `--height` |
| `output_fps` | `0` | Output frame rate; 0 = keep the source frame rate | `--fps` |
| `quality` | `high` | Video quality level. `high` keeps the most detail, `balanced` saves space, `small` gives the smallest file. Each level maps to an x264 CRF internally | `--quality` |
| `preset` | `medium` | x264 preset: `veryfast` / `fast` / `medium` / `slow` | — |
| `audio_bitrate` | `192k` | AAC bitrate | — |
| `burn_subtitles` | `true` | `true` puts subtitles on the video. `false` lets viewers turn them on or off. The corresponding CLI values are `--subtitle-mode always-on` and `--subtitle-mode selectable` | `--subtitle-mode` |
| `workspace` | `output` | Folder under `data_root` for catalogs, job folders, and finished videos | `--workspace` |
| `cache_enabled` | `true` | Reuse the frame analysis and TTS audio across work directories | `--no-cache` |
| `cache_dir` | `""` | Shared cache root; empty means the platform cache dir (`~/Library/Caches/reachreel` on macOS, legacy `~/.cache/reachreel` reused if present) | `--cache-dir` |

The shared cache reuses successful analysis results for matching video, frames, and analysis settings. It reuses complete TTS WAV files for matching text and synthesis settings. Invalid or truncated WAV files are ignored. Disable the shared cache with `cache_enabled = false`, `REACHREEL_CACHE=0`, or the global `--no-cache` flag.

```bash
reachreel cache info
reachreel cache clean --yes
```

Common settings:

```toml
# 4K landscape
output_height = 1080
output_fps = 30
quality = "balanced"

# Portrait
output_height = 1920
output_fps = 30
subtitle_size = 56
subtitle_max_chars = 14
subtitle_margin_v = 220
```

---

## 10. QA thresholds

QA thresholds can be overridden in the config file with the `[qa]` table. Both `reachreel make` and `reachreel check-video --config` read it; `qa.json` records the thresholds actually used for that run.

```toml
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
skip_subtitle_pixels = false
```

| Field | Default | Description | CLI option |
|---|---|---|---|
| `duration_warn_seconds` / `duration_fail_seconds` | `0.5` / `2.0` | Duration difference between the final video and the source video | — |
| `av_sync_warn_seconds` / `av_sync_fail_seconds` | `0.2` / `0.8` | Duration difference between the audio and video streams | — |
| `lufs_warn_delta` / `lufs_fail_delta` | `2.0` / `4.0` | Deviation of integrated loudness from the target | — |
| `true_peak_tolerance_db` / `true_peak_ceiling_db` | `0.6` / `0.0` | True-peak tolerance; exceeding the ceiling fails immediately | — |
| `black_min_seconds` | `0.5` | Minimum duration for black-frame detection | — |
| `black_pixel_threshold` | `0.10` | Pixel threshold for `blackdetect` | — |
| `black_longest_fail_seconds` / `black_total_fail_seconds` | `3.0` / `5.0` | Longest / cumulative black-frame failure thresholds | — |
| `freeze_noise` | `0.0005` | `freezedetect` noise tolerance; lower is stricter | — |
| `freeze_min_seconds` | `3.0` | Minimum duration for frozen-frame detection | — |
| `freeze_fail_seconds` | `8.0` | Durations above this fail | — |
| `freeze_motion_threshold` | `0.02` | Motion threshold separating “frozen” from “static long take” | — |
| `freeze_sample_seconds` | `20.0` | Maximum seconds sampled per freeze segment | — |
| `clip_peak_db` | `-0.1` | Peak threshold at which `astats` considers a sample full-scale | — |
| `clip_sample_ratio` | `0.0005` | Full-scale sample ratio that counts as clipping | — |
| `clip_flat_factor` | `0.5` | `astats` Flat factor warning threshold | — |
| `subtitle_char_warn_extra` / `subtitle_char_fail_extra` | `4` / `10` | How many characters per line may exceed `subtitle_max_chars` | — |
| `subtitle_safe_tolerance_px` / `subtitle_overflow_tolerance_px` | `6` / `20` | Measured subtitle margin tolerance / failure threshold (pixels) | — |
| `narration_subtitle_tolerance_seconds` | `0.9` | Per-sentence timing deviation tolerance between narration and subtitles | — |
| `narration_subtitle_fail_ratio` | `0.5` | Fraction of deviating sentences above which QA fails | — |
| `skip_subtitle_pixels` | `false` | Disable the actual rendered pixel overflow check | — |

---

## 11. Environment variables

| Environment variable | Corresponding field |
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
| `REACHREEL_CACHE` | Set to `0` / `false` to disable the shared cache (`cache_enabled`) |
| `FFMPEG_FULL` | Path to an ffmpeg build with libass |

Example:

```bash
export REACHREEL_OLLAMA_URL=http://127.0.0.1:11434
export REACHREEL_VISION_MODEL=qwen3-vl:4b-instruct
reachreel make video.mp4
```

---

## 12. Full example

```toml
# Language
ui_language = "en"
content_language = "zh"

# Models
ollama_url = "http://localhost:11434"
vision_model = "qwen3-vl:8b-instruct"
llm_model = "qwen3:30b-instruct"
vision_workers = 2
vision_frames_per_shot = 3
cut_completion = "auto"
vision_max_width = 768
vision_frame_dedup = 4.0
llm_temperature = 0.6

# Scenes
shot_sensitivity = 0.32
min_scene_seconds = 1.2
max_scene_seconds = 8.0
max_scenes = 160

# Script
style = ""  # empty = prompts/<lang>/style.txt
brief = "拍摄于云南雨崩，清晨从雨崩村出发，途经冰湖。"
speech_chars_per_second = 3.9  # about 14.5 for English
narration_density = 0.55
min_gap_seconds = 0.28
start_offset = 0.7
tail_padding = 0.8
max_speedup = 1.32

# TTS
tts_engine = "kokoro"
tts_language = "zh-CN"      # BCP 47; empty follows content_language
kokoro_model = "mlx-community/Kokoro-82M-4bit"
voice = "zf_xiaoxiao"
tts_speed = 1.0
say_voice = "Tingting"

# Subtitles
subtitle_model = "mlx-community/whisper-large-v3-turbo"
subtitle_language = ""            # empty follows content_language
subtitle_text = "script"
subtitle_max_chars = 18
subtitle_max_lines = 2
subtitle_max_seconds = 6.0
subtitle_font = "PingFang SC"
subtitle_size = 48
subtitle_render = "outline"  # outline | background | plain
subtitle_outline = 0.0       # 0 = auto (outline mode)
subtitle_box_padding = 0.0   # 0 = auto (background style)
subtitle_preset = ""
subtitle_margin_v = 60
subtitle_margin_left = 50
subtitle_margin_right = 50

# BGM / mixing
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

# Rendering
output_height = 1080
output_fps = 30
quality = "balanced"
preset = "medium"
audio_bitrate = "192k"
burn_subtitles = true
workspace = "output"
cache_enabled = true
cache_dir = ""

# QA (optional overrides)
[qa]
freeze_min_seconds = 3.0
freeze_fail_seconds = 8.0
clip_peak_db = -0.1
```
