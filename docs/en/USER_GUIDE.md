**English** | [简体中文](../zh-CN/USER_GUIDE.md)

# ReachReel User Guide

This is the complete user-facing operating manual. For development and architecture notes see [DEVELOPMENT.md](DEVELOPMENT.md); for every configuration key see [CONFIGURATION.md](CONFIGURATION.md).

---

## 1. What it does

Give it a local video and it automatically:

1. splits the video into scenes and extracts keyframes for each scene;
2. uses a local vision model (`qwen3-vl`) to look at the footage and describe location, people, actions, details, and mood;
3. uses a local LLM (`qwen3`) to write narration in Chinese or English in chronological order;
4. uses local TTS (Kokoro-82M / MLX) to voice each segment;
5. anchors the narration to the corresponding scenes, speeding it up overall when necessary;
6. uses `mlx-whisper` to detect speech boundaries and generate SRT subtitles;
7. uses FFmpeg to mix background music, original audio, and narration, lowering the other tracks while the narrator speaks;
8. uses `ffmpeg-full` to output an H.264/AAC MP4 with subtitles on the picture by default.

Everything runs locally; no cloud API is required. The first run needs to download the Kokoro and Whisper models.

After installation, run `reachreel studio --open` once to [make your first video in the browser](#open-studio).

### What it is not for

- Word-by-word karaoke subtitles or simultaneous bilingual captions on the picture.
- HDR / 10-bit / high-bitrate 4K masters;
- Smart vertical reframing (automatically cropping a landscape subject to 9:16);
- Multiple camera angles, transitions, animated text, or intro/outro templates;
- Automatic folder watching or direct publishing.

---

## 2. System requirements

| Item | Requirement |
|---|---|
| Machine | Apple Silicon Mac (M1 / M2 / M3 / M4) |
| OS | macOS 14+ (Sonoma or later) on Apple silicon; CI validates macOS 15 |
| Python | 3.11 – 3.12 (3.10 is unsupported because `mlx-audio` requires 3.11+; do not use 3.13, the Kokoro dependency chain is not fully compatible yet) |
| Memory | 16 GB works; 32 GB is more comfortable; 64 GB allows more shots to be analyzed at once |
| Disk | Ollama models use about 9 GB for the light pack or 24 GB for the standard pack. Allow extra space for voice, subtitle, and video files. |
| External tools | `ffmpeg`, `ffmpeg-full`, `ffprobe`, `ollama` |
| Network | Needed for the initial model download; offline afterwards |

Intel Macs are **not supported**. `mlx-audio` / `mlx-whisper` publish no x86_64 macOS wheels, and a Rosetta/x86 build of the same pipeline is both slower and lower quality (draft models, fewer frames, no Kokoro). `reachreel doctor` fails the `Platform` check on any host that is not macOS on Apple silicon; if you only want to check tool wiring on such a machine, expect that one `!!` row and ignore the rest of the report.

---

<a name="manual-installation"></a>

## 3. Installation

On a Mac with Apple silicon, run the installer from any folder. It installs FFmpeg, Python, Ollama and the selected models itself.

```bash
curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash
```

The installer uses PyPI and creates a dedicated environment under `~/.local/share/reachreel`. Run `~/.local/share/reachreel/.venv/bin/reachreel` from any folder. If you accept the link and have `~/.local/bin` on your `PATH`, you can run `reachreel` directly, as shown below. The installer preserves any existing command at that link path.

Replace the final `bash` with `bash -s -- --help` to list the options. Use `--dry-run` to preview, `--tts-en` to add English voices, and `--models standard|light|skip` to choose the Ollama download tier. Use `--data-dir DIR` to set the initial data directory. During production, `make --workspace DIR` selects the workspace for new jobs. Run the installer again to update ReachReel in the managed environment and keep your existing settings. To carry over settings from an early source installation, follow the [migration steps below](#upgrade-legacy-installation).

To install and configure the dependencies yourself, follow the manual steps below.

### 3.1 Install the system tools

```bash
brew install ffmpeg ffmpeg-full ollama
```

Check:

```bash
ffmpeg -version
/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg -hide_banner -filters | grep subtitles
```

The second command should list `subtitles`. If it does not, `ffmpeg-full` is not installed correctly.

> The regular `ffmpeg` has no libass and cannot burn hard subtitles. ReachReel automatically prefers
> `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg`; you can also point to it with the `FFMPEG_FULL` environment variable.

### 3.2 Create the Python environment

Choose either method to create and activate an isolated Python environment.

```bash
python3.12 -m venv "$HOME/.local/share/reachreel-manual"
source "$HOME/.local/share/reachreel-manual/bin/activate"
python -m pip install reachreel
```

If you use `uv`:

```bash
uv venv --python 3.12 "$HOME/.local/share/reachreel-manual"
source "$HOME/.local/share/reachreel-manual/bin/activate"
uv pip install --python "$VIRTUAL_ENV/bin/python" reachreel
```

For English Kokoro voices, install the `tts-en` extra in the active environment and download the spaCy English tagger.

```bash
python -m pip install 'reachreel[tts-en]'
python -m spacy download en_core_web_sm
```

With a uv environment, use `uv pip install 'reachreel[tts-en]'` for the package installation.

Run `reachreel config init` to create a settings file, or add `--data-dir DIR` to choose a data directory. See [Configuration](CONFIGURATION.md#config-loading) for the settings and media locations.

### 3.3 Prepare the Ollama models

```bash
ollama serve          # if it is not already running in the background
ollama pull qwen3-vl:8b-instruct
ollama pull qwen3:30b-instruct
```

Low memory, or want it faster:

```bash
ollama pull qwen3-vl:4b-instruct
ollama pull qwen3.5:9b
```

Then specify them on the command line:

```bash
reachreel make video.mp4 \
  --vision-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b
```

### 3.4 Self-check

```bash
reachreel doctor
```

Once everything shows `OK`, you are ready to start. An empty BGM directory only shows `--` and does not affect the run.

<a name="upgrade-legacy-installation"></a>

### 3.5 Back up and continue an older job

The official 0.7.0 release already uses the platform settings file and `data_root`. If you installed that release, keep the current settings and start with the backup and preview below.

1. Keep the old installation available. Copy the configuration, the entire job directory, the source video, and any custom music. Keep a pre-upgrade backup and put your working copies elsewhere. The job may store an absolute source path. Check that this path is readable and that the job and output paths point into your working copy.
2. If you are upgrading a checkout with a local `config.toml`, such as `b4a071f`, follow the [configuration mapping table](CONFIGURATION.md#migrate-legacy-config). Check paths and production settings using `config list` and `doctor`.
3. Run `status` and preview the working copy. A job without `profile.json` needs whole-video analysis, and the preview lists subsequent pending stages. Save a separate copy of any hand-edited `script.json` before continuing. Stop and keep both copies if the paths, music, or planned stages differ from your expectations, or if the edited script changes during the run.

```bash
reachreel status "/path/to/job-copy" --format json
reachreel plan "/path/to/job-copy" --config "/path/to/converted.toml" --format json
reachreel make "/path/to/job-copy" --config "/path/to/converted.toml" --format json
```

Use the checked settings copy for early source installations or when the saved music has moved. A job with a valid saved absolute music path can continue with plain `reachreel make`. Check the preview to confirm which track will be used. After the run, check the music, edited script, output location, and `qa.json`. To roll back, use the old installation with a copy of the pre-upgrade backup. Check that it can still read the source and music and pass the backed-up settings explicitly when continuing.

---

## 4. Preparing your media

### 4.1 Video format

Common formats that FFmpeg can read are supported: `.mp4` `.mov` `.mkv` `.webm` `.m4v`, and so on.

Recommendations:

- Resolution: 1080p is the fastest; for 4K, downscale to 1080p on output.
- Frame rate: anything from 24–60 fps works; output keeps the source frame rate by default, and specifying 30 explicitly is recommended.
- Duration: the MVP works best with 1–10 minute clips; longer clips significantly increase analysis time.
- Audio track: ambient audio is preferred; the pipeline also runs without an audio track.
- Rotation: iPhone portrait videos carry rotation metadata. The program outputs the frame as auto-rotated by FFmpeg, and the logs/`manifest` record the display resolution.

### 4.2 Landscape / portrait

```bash
# 4K landscape -> 1080p30
reachreel make video.mp4 --height 1080 --fps 30

# Portrait -> 1080x1920
reachreel make video.mp4 --height 1920 --fps 30
```

`--height` sets the output height; the width is calculated automatically to preserve the aspect ratio.

### 4.3 Shooting tips

- Clear cuts or movement between scenes make it easier for the analysis to write something distinct.
- Continuous single-take footage is split into chunks according to `max_scene_seconds` (default 8s), and the narration may end up describing similar shots repeatedly.
- If the footage involves place names, relationships between people, or background context for the activity, put them in `--video-context`; this significantly reduces fabrication.

---

## 5. Preparing BGM

ReachReel keeps settings and media outside the code folder:

| What | Default |
|---|---|
| Music, jobs, videos | `~/reach-workspace/reachreel/` |
| Settings file | `~/Library/Application Support/reachreel/config.toml` (Linux: `~/.config/reachreel/config.toml`) |

The media folder is a normal visible folder: `~/reach-workspace/reachreel/inputs/bgm/` holds music and `~/reach-workspace/reachreel/output/` holds job directories and finished videos. `~/reach-workspace` is the shared container for every Reach product; each product owns one child folder, so tools never look at each other's files. `reachreel doctor` prints both paths, and `reachreel --help` prints the settings path. Set `data_root` in the settings file to use another volume for music and new jobs. Copy existing media there yourself if needed.

Put music in `~/reach-workspace/reachreel/inputs/bgm/`:

```text
~/reach-workspace/reachreel/inputs/bgm/
  calm-morning.mp3
  mountain-air.mp3
  river-walk.wav
```

Supported formats: `.mp3` `.wav` `.m4a` `.aac` `.flac` `.ogg` `.opus`.

- A track is chosen at random by default;
- it loops automatically to the video length;
- it is ducked automatically whenever narration is present;
- ambient audio is also ducked slightly, but keeps its sense of place.

To pick a specific track:

```bash
reachreel make video.mp4 --background-music ~/reach-workspace/reachreel/inputs/bgm/calm-morning.mp3
```

To make a video without background music, run this command.

```bash
reachreel make video.mp4 --no-bgm
```

Use `--background-music-dir` to choose a folder of tracks. See the [background music guide](BGM.md) for volume and fade-out settings.

Recommended sources: Pixabay Music, Free Music Archive (CC0), YouTube Audio Library, and CC0 audio from the Internet Archive. Verify the license of each track before publishing.

---

<a name="first-full-run"></a>

## 6. Your first full run

Replace the example path with the path to your video. ReachReel automatically loads settings saved by the installer. To use a different settings file, see the [configuration reference](CONFIGURATION.md#config-loading).

```bash
reachreel make "$HOME/Movies/Trip.mp4"
```

The command prints the path to the finished video, for example `~/reach-workspace/reachreel/output/Trip_12ab34cd56ef7890/Trip_narrated.mp4`. Add options when you want to supply background or change how the narration sounds.

```bash
reachreel make "$HOME/Movies/Trip.mp4" \
  --video-context "A dawn hike from Yubeng village to the ice lake" \
  --narration-style "Quiet and restrained, like talking to yourself on a solo hike"
```

### Character-focused narration

- Use `--video-context` to tell ReachReel **what it should know about the video**. Include the location, who the people are, and what they did or said. For a character-focused video, give concrete actions, recurring habits, or decisions that show the person's traits or expertise. ReachReel uses this context to analyze the footage and write the script.
- Use `--narration-style` to tell ReachReel **how to narrate the video**. Specify the perspective, tone, and traits to highlight. For example, ask for third-person narration that shows the subject's expertise through their actions. A custom `--narration-style` overrides `--narration-preset`.

This example shows a barista's attention to detail through how he adjusts an espresso shot. `--review-script` stops after writing the script so you can check `script.md` before voiceover.

```bash
reachreel make video.mp4 --workspace output/barista --content-language en --review-script \
  --video-context 'The subject is Ajie, a barista. The first shot ran faster than expected. He checked the timer, set the grinder one step finer, and pulled another shot with the same amount of coffee.' \
  --narration-style 'Use a conversational third-person voice. Show how methodically Ajie works by describing the change he makes to the grind and what he keeps the same.'
```

The narration could read, “The first shot ran fast. Ajie checked the timer and set the grinder one step finer. For the next shot, he kept the amount of coffee the same.”

<a name="choose-languages"></a>

### Choose the video language

Use `--language en` for English or `--language zh` for Chinese. The interface and content switch together, and the voiceover follows the content language. English voiceover uses American English by default.

```bash
reachreel make video.mp4 --language en
```

Use `--ui-language` on the root `reachreel` command for the interface, `--content-language` for the script and subtitles, or `--voice-language` for the voiceover. Here are a Chinese interface with an English video, and an English video with a British voiceover.

```bash
reachreel --ui-language zh make video.mp4 --language en
reachreel make video.mp4 --language en --voice-language en-GB
```

Run `reachreel doctor --language en` to check the English voiceover dependencies. [Languages and voices](LANGUAGES.md)

<a name="choose-voice"></a>

### Listen to voices and pick one

ReachReel picks a default voice for the selected voiceover language. To choose a different one, list the available voices, listen to a sample, then use the same name with `--voice`.

```bash
reachreel voices
reachreel voices --preview zf_xiaoxiao
reachreel make video.mp4 --language zh --voice zf_xiaoxiao
```

Use `voices --gender female` or `voices --gender male` to narrow the list. In a folder run, pass `--voice-gender female` or `--voice-gender male` to select a compatible built-in voice. Once you find one you like, pass its exact name with `--voice` for consistent casting across videos.

```bash
reachreel voices --voice-engine kokoro --gender male
reachreel run "$HOME/Movies/videos" --language zh --voice-engine kokoro \
  --voice-gender male --voice-style conversational
```

To keep the sample as a WAV file, add `--output-path`. Add `--no-play` to save it without automatically playing it.

```bash
reachreel voices --preview zf_xiaoxiao --output-path voice-sample.wav --no-play
```

Kokoro is the default voice engine. For Qwen3 voices such as `Serena`, choose `--voice-engine qwen3`. Pick a voice that matches both the engine and the voiceover language.

```bash
reachreel voices --voice-engine qwen3
reachreel make video.mp4 --language zh --voice-engine qwen3 --voice Serena
```

The `say` engine uses the built-in macOS speech tool for testing. To clone a voice from an authorized recording or design a new host voice from text, see [Clone voices and manage voice profiles](#voice-profiles). For model selection and sampling options, see the [voiceover configuration](CONFIGURATION.md#6-tts).

<a name="voice-profiles"></a>

### Clone voices and manage voice profiles

ReachReel lets you save reusable local voice profiles under `data_root/voices/<name>/` (`~/reach-workspace/reachreel/voices/` by default) in two ways:

1. **Clone from an authorized recording**: pass a 5–18 s clean speech clip with `--audio-path`. ReachReel trims outer silence and applies clarity and loudness mastering. Add `--transcribe` to transcribe the reference clip locally with `mlx-whisper` (used by Qwen3 Base cloning).
2. **Design a new host voice from text**: pass a description with `--design` to generate a new reference voice via Qwen3-TTS VoiceDesign.

```bash
# Create a cloned voice profile from audio (defaults to the indextts engine)
reachreel voice-profile create my-host --audio-path /path/to/clean_voice.wav --transcribe

# Design a new host voice from a text description
reachreel voice-profile create travel-host --design "Warm, clear Mandarin male narrator in his 30s, natural storytelling pace"

# List, inspect, and delete saved local voice profiles
reachreel voice-profile list
reachreel voice-profile show my-host
reachreel voice-profile delete my-host
```

Pass `--voice-profile my-host` to `make` or `voiceover` to reuse the saved voice along with its default engine and polish preset. `reachreel voices` lists and previews built-in voices (`kokoro` and `qwen3`) only; use `reachreel voice-profile list` for cloned or designed profiles.

In ReachReel Studio, open **Voices** to browse and audition built-in male/female voices, set your default narration voice, record a 5–18 s sample directly from your microphone using the built-in reading prompts, preview the cloned result before saving, or pick your narration voice and video style directly on the AI Create and Workbench screens (with live subtitle style preview in Workbench).

> Only use reference recordings that you own or have explicit permission to clone.

<a name="adjust-voiceover"></a>

### Change how the narration sounds

Preview a slower voice, apply the same speed to a job with a saved script, then finish the video.

```bash
reachreel voices --preview zf_xiaoxiao --voice-speed 0.9
reachreel voiceover output/my-job --voice-speed 0.9
reachreel make output/my-job
```

`--voice-speed` sets the base speech rate. `1.0` is normal, `0.9` is slower, and `1.1` is faster. `--max-speedup` limits the automatic acceleration ReachReel can apply when the narration is too long to fit the video.

With Qwen3 CustomVoice, use `--voice-instructions` to describe how the script should sound when read. Use `--narration-style` when writing the script to choose its wording and point of view.

On `run`, `--voice-style` offers `conversational` for casual speech, `calm` for gentle and measured delivery, `documentary` for a steady narration, and `energetic` for a livelier reading. Kokoro chooses a stock speaker with matching tone hints. An explicit `--voice` keeps that speaker. Qwen3 CustomVoice also receives delivery instructions for the preset, which `--voice-instructions` can override. `--voice-speed` controls how fast the text is read.

```bash
reachreel voiceover output/my-job --voice-engine qwen3 --voice-instructions "Calm and conversational, like telling a friend a story"
reachreel make output/my-job
```

For pitch, volume, or fine-grained sampling and reference audio options, see [advanced voiceover settings](CONFIGURATION.md#advanced-voiceover).

Use `--voice-polish` to pick a narration clarity and EQ polish preset: `raw` (default, unprocessed), `crisp`, `crisp_magnetic`, or `ultra_clear`. For outdoor or travel footage, use `--ambient-clean` to control wind-noise cleanup on the original audio: `off` (default), `auto`, or `on`.

### What happens during the run

1. `Probe video`: ffprobe reads duration, resolution, frame rate, and audio tracks.
2. `Understand the whole video`: a few frames from across the video decide the genre, the viewer, and the narration approach, saved in `profile.json`.
3. `Detect scenes`: FFmpeg scene scores find hard cuts; long takes are split into chunks and fragmented shots are merged.
4. `Extract keyframes`: 1–3 frames per scene, 768 px on the long edge.
5. `Read each shot`: Ollama is called scene by scene and returns structured visual descriptions.
6. `Write script`: the local LLM reads the video profile and the scene table and writes JSON narration segments.
7. `Voiceover`: Kokoro synthesizes each segment and caches it in `tts/`.
8. `Narration placement`: narration is anchored to scene starts; when it runs long, atempo speeds it up overall.
9. `Subtitles`: Whisper detects speech boundaries; script text + timestamps produce the SRT.
10. `Mix`: sidechain ducking for BGM / ambient / narration, with loudness normalized to -14 LUFS.
11. `Render`: burn subtitles, H.264, AAC, faststart.

### Time estimates

Measured on an M4 Pro / 64 GB with `qwen3-vl:8b` and 2 workers:

| Footage | Scenes | Analysis | Script | TTS | Subtitles | Render | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| 82s portrait 1080p | 12 | ~3 min | ~10s | ~5s | ~5s | ~30s | ~4 min |
| 93s landscape 4K | 12 | ~4 min | ~10s | ~5s | ~5s | ~50s | ~5 min |

Add model download time for the first run.

---

## 7. Command reference

### 7.1 `reachreel make`

Produce narrated videos or continue an existing job. The selected action depends on the input path.

```text
reachreel make <source> [options]
```

| Option | Default | Description |
|---|---|---|
| `<source>` | Required | A video file, source video folder, saved selection, or existing job folder |
| `--workspace DIR` | Configured root or `output` | Create a named job directory under this root |
| `-y`, `--yes` | Off | Skip confirmation for the default output directory |
| `--config FILE` | Installation settings for a new job | Choose a TOML file with settings for this run |
| `--source-root DIR` | Source root saved in selection | New location of the original footage for a saved selection (saved selection only) |
| `--keep-clips IDS` | All selected entries | Clip IDs checked on the review page to produce (saved selection only) |
| `--language LANG` | Unset | Set the interface, narration, subtitles, and voiceover together with `zh` or `en` |
| `--ui-language LANG` | Language preference or system language | Set the interface separately with `zh`, `zh-CN`, or `en` |
| `--content-language LANG` | `zh` | Set the script and subtitles separately with `zh` or `en` |
| `--voice-language TAG` | Follows content language when no voiceover language is set | Set the voiceover separately, for example `zh-CN`, `en-US`, or `en-GB` |
| `--background-music FILE` | Random | Use this audio file as background music |
| `--background-music-dir DIR` | `~/reach-workspace/reachreel/inputs/bgm` | Choose background music from this folder |
| `--background-music-fade-out SECONDS` | `2.0` | Fade out the background music over the final seconds |
| `--no-bgm` | Off | Leave background music out of the video |
| `--voice NAME` | Follows language and voice engine | Choose who reads the narration. List built-in voices with `reachreel voices` and preview with `reachreel voices --preview NAME`; use `--voice-profile` for saved local profiles |
| `--voice-profile NAME` | Empty | Named local voice profile stored under `data_root/voices/<name>/` |
| `--voice-engine ENGINE` | `kokoro` | Choose how to generate voiceover: `kokoro`, `qwen3`, `indextts` (zero-shot voice cloning), or `say` (macOS testing) |
| `--indextts-model NAME` | `mlx-community/IndexTTS-1.5` | IndexTTS MLX model for zero-shot voice cloning |
| `--voice-polish PRESET` | `raw` | Narration clarity and EQ polish preset: `raw`, `crisp`, `crisp_magnetic`, or `ultra_clear` |
| `--voice-speed X` | `1.0` | Base speech rate. Use a lower value to slow down or a higher value to speed up |
| `--voice-instructions TEXT` | Empty | Describe how Qwen3 should read the script. With VoiceDesign, describe the voice to create |
| `--ambient-clean MODE` | `off` | Outdoor wind-noise cleanup for original ambient audio: `off`, `auto`, or `on` |
| `--vision-model NAME` | `qwen3-vl:8b-instruct` | Model that watches the footage |
| `--llm-model NAME` | `qwen3:30b-instruct` | Script-writing model |
| `--subtitle-model NAME` | `mlx-community/whisper-large-v3-turbo` | Speech recognition model used to time the subtitles |
| `--vision-workers N` | `2` | How many shots are analyzed at the same time |
| `--vision-frames N` | `3` | How many pictures are looked at per shot |
| `--vision-dedup X` | `4.0` | Skip pictures that look nearly identical to the previous one (`0` looks at every picture) |
| `--shot-sensitivity X` | `0.32` | How eagerly the video is split into shots; a lower value cuts more often |
| `--narration-style TEXT` | Built-in | How to narrate the video, including perspective, tone, and focus |
| `--narration-preset NAME` | `oral` | Ready-made style: `oral`, `casual`, `literary`, `documentary`, `commentary`, or travel/street presets `citywalk`, `travel_vlog`, `street_doc` |
| `--speech-tone TONE` | Follows preset | Speech register override: `casual` (short spoken phrasing), `balanced` (natural flow), or `formal` (structured written prose) |
| `--video-context TEXT` | Empty | What to know about the video, including location, people, and what they did or said (applies to every clip in a batch) |
| `--prepare-post` | Off | Prepare a cover, title options, and a description after the selected stages (single video or job folder only) |
| `--narration-amount X` | `0.62` | Choose how much narration to write. A smaller value gives less narration. Range 0.2–1.0 |
| `--max-speedup X` | `1.32` | Maximum speedup allowed when narration runs too long |
| `--subtitle-timing MODE` | `speech` | `speech` matches subtitles to the spoken narration. `segments` uses the saved voiceover timings |
| `--height N` | Source resolution | Output height |
| `--fps N` | Source frame rate | Output frame rate |
| `--quality LEVEL` | `high` | Finished video quality: `high` keeps the most detail, `balanced` saves space, `small` gives the smallest file |
| `--subtitle-size N` | `48` | Subtitle font size (output pixels) |
| `--subtitle-chars-per-line N` | Follows language (`18` zh / `42` en) | Maximum characters per line |
| `--subtitle-preset NAME` | Empty | `douyin` / `reels` / `shorts` / `landscape` safe-area preset; overrides the margins |
| `--subtitle-mode MODE` | `always-on` | `always-on` puts subtitles on the video. `selectable` lets viewers turn them on or off in the player |
| `--subtitle-style STYLE` | `outline` | Choose white text with a black `outline`, white text on a translucent black `background`, or `plain` white text |
| `--subtitle-outline X` | `0` | Stroke width in output pixels (`outline` mode); `0` = auto (about 6% of the font size) |
| `--subtitle-background-padding X` | `0` | Text padding in output pixels (`background` style); `0` = auto (about 6.7 px at 1920 height) |
| `--subtitle-margin-bottom N` | `36` | Bottom safe margin (output pixels) |
| `--subtitle-margin-left N` | `50` | Left safe margin (output pixels) |
| `--subtitle-margin-right N` | `50` | Right safe margin (output pixels) |
| `--skip-video-check` | Off | Skip the finished video check |
| `--fail-on-warning` | Off | Return exit code 1 if the video check reports a warning |
| `--only STAGES` | All | Run only the specified stages, comma-separated, e.g. `analyze,script` (single video or job folder only) |
| `plan` / `batch-plan` | — | Dedicated read-only preview commands: print the stages and cache status without calling models or writing files |
| `--review-script` | Off | Stop after the script stage and write `script.md` for review (single video or job folder only) |
| `--format json` | `text` | Print a machine-readable JSON plan (`plan` / `batch-plan`) or execution summary (including `workdir`, artifacts, QA report, and `next_command`) to stdout |
| `--rebuild` | Off | Regenerate the selected stages and bypass work directory and shared cache reads (single video or job folder only) |
| `--redo-scenes-and-script` | Off | Detect scenes and write the script again. Cached analysis and voiceover can still be reused (single video or job folder only) |
| `--verbose` | Off | Debug logging |
| `-q`, `--quiet` | Off | Hide routine progress logs and keep warnings, errors, and results |

`--ui-language` works with every command. For other language options, check the command's `--help`. Supported language options work before or after the subcommand. `--cache-dir DIR` and `--no-cache` control the shared cache.

[Mixing and background music](BGM.md) · [Advanced voiceover settings](CONFIGURATION.md#advanced-voiceover)

A video file makes one finished video. A folder makes one video per source file. A saved selection makes one video per selected clip, keeping its selected bounds. An existing job folder continues that job. The installation workspace determines where new jobs are saved. Use `--workspace DIR` to choose another location for this invocation.

Option scope:

- **Single video or existing job folder only**: `--only`, `--review-script`, `--prepare-post`, `--rebuild`, and `--redo-scenes-and-script`. Passing these with a folder or saved selection returns an error. To review or rerun stages for one clip from a batch, point `reachreel make` at its job directory under `<batch_dir>/jobs/`.
- **Saved selection only**: `--source-root` and `--keep-clips`.
- **Whole-batch options**: language, script/style, voiceover, subtitles, background music/mix, vision analysis, video output, and video-check options apply to every clip when `<source>` is a folder or saved selection. Options such as `--video-context` and `--background-music FILE` are best used on a batch only when all clips share the same context or music track.

Repeating `make` with the same original and production settings reuses the job. Pass the existing job folder directly after editing the script or to continue a job made earlier. `make` runs only the missing or stale stages. In the examples below, `output/xxx` stands for an existing job folder.

While a command runs, progress appears on stderr. `scan` shows the current relative video path, the number of files processed out of the phase total, and the number of failed files when there are failures. File identification and technical inspection count discovered videos. Content analysis counts videos with catalog entries, even when a video is split into several clips. While grouping duplicate videos, `scan` shows the phase and elapsed time. Single-video jobs show the source path and stage. Analysis and voiceover show scene and segment counts, including reused results. Analysis counts partial scenes separately from failed scenes. Rendering reports input preparation and validation before showing the encoded percentage. It reaches 100% once the finished video is saved. During a long step with no status changes, the CLI repeats the current status and elapsed time about every 15 seconds. `--quiet` and `--format json` hide routine progress.

**Migrating old commands.** `make`, `analyze`, and `scan` removed `--out`. `make` and `analyze` also removed the deprecated `--workdir` alias. For a new job, pass its parent with `--workspace` and read `workdir` from the actual command’s `--format json` result. To rerun, pass the existing directory from the old `--out` or `--workdir` as the positional argument.

Common patterns:

```bash
# First confirm which stages would run
reachreel plan output/xxx --only analyze,script

# Redo the analysis and the script only, without re-voicing
reachreel make output/xxx --only analyze,script

# Redo subtitles and the final render only
reachreel make output/xxx --only subtitle,mix,render

# Generate the script, review script.md, then continue in one command
reachreel make video.mp4 --workspace output --review-script --format json
# Use the returned workdir in place of output/xxx after editing script.json.
reachreel make output/xxx

# Make a 1080p English video at 30 frames per second
reachreel make video.mp4 --language en --height 1080 --fps 30
```

`--only` accepts one name per stage: `probe`, `analyze`, `script`, `voiceover`, `subtitle`, `mix`, `render`, and `check-video`. `analyze` covers the whole analysis, so the video is understood as a whole before each shot is read. The selected stages run in pipeline order. A missing input produces a command for the prerequisite stage. Other stage names are rejected so a typo cannot silently skip work.

`make --only` prints the artifact from the last selected stage. For example, `make --only analyze,script` prints `script.json`, and `reachreel voiceover <workdir>` can resume from that work directory. Scripts that consume a movie path from stdout should use a run that ends at `render`.

### 7.2 `reachreel analyze`

Understands the footage in two passes. First it watches a few frames from across the whole video and records what kind of video this is, who it is for, and how it should be narrated in `profile.json`. Then it detects scenes, extracts frames, and reads each shot, writing `scenes.json`. It prints `scenes.json` and saves a work directory that `reachreel script <workdir>` can resume.

```bash
reachreel analyze video.mp4 --workspace output
```

The whole-video pass is what keeps narration from turning into a shot-by-shot description. It decides the genre, the intended viewer, the mood, and the narration approach: step-by-step action, observation, story, explanation, or no narration at all. `script.json` records the answer under `video_profile`, and every narration line follows it. If the judgement is wrong, edit `profile.json` and run `reachreel make <workdir> --only script` again; the script is rewritten because the profile changed. Pass `--video-context "..."` to give the model background it cannot see.

The work directory's `manifest.json` saves the latest successful analysis time in `analysis_elapsed_seconds`, covering both passes. With `--format json`, the command also returns that value as `elapsed_seconds` and the saved whole-video analysis path as `profile`. It includes time spent checking or reusing cached results. Generating `--suggest-cuts` suggestions is a separate step.

Use the directory containing `scenes.json` and a scene ID to export the original frames behind the analysis. Replace `output/analysis` with the directory reported by `analyze`.

```bash
reachreel evidence output/analysis --scene 1 --format json
```

Open the images listed in the JSON report and use the original timecodes to find the same moments in the source video. Compare the pictures with the action description before using it in a script or a cut. Exporting evidence reuses the saved analysis without calling a model. [Scene analysis and evidence fields](VIDEO_ANALYSIS_AND_CUTTING.md#scene-evidence-fields)

Good for:

- checking whether the model actually understands the footage;
- checking what kind of video it is and how the narration will talk (`profile.json`);
- reusing the analysis results and writing the script later;
- Adjust scene detection with `--shot-sensitivity`. To supply background and redo the analysis from the CLI, use `reachreel make output/my-job --only analyze --video-context "Background information"`.

<a name="agent-workflow"></a>

#### Calling analysis from an agent

```bash
reachreel inspect list --format json
reachreel inspect describe reel.job.edit --format json
reachreel inspect describe "voice-profile create" --format json
```

The first command lists public capabilities and their full command paths. The next two look up input and output schemas, annotations and tags by ID or quoted group command. Use `reachreel inspect validate <capability_id> --input request.json` to validate a request before execution.

Generate the script before saving a cut preview so its revision is part of the selection check. Use IDs from `cut_suggestions` to preview or accept a selection. The `suggest-cuts` and `edit --preview-only` steps leave the work directory untouched. Accepting a selection saves it. With no selected IDs, continue directly to `make`. Check the process exit code and the QA result at `summary.exit_code`.

#### Install the agent workflow

The [ReachReel skill](https://github.com/reachpub/ReachReel/blob/main/skills/reachreel/SKILL.md) covers environment checks, script review, resuming jobs, and quality checks. When connecting an agent, first check that it can run `reachreel doctor --format json`. From the repository root, link the skill for the tool you use.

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

Re-renders from an existing work directory without rerunning analysis or voiceover.

```bash
reachreel render output/ski_20261121_203000
```

To change subtitles, size, or encoding, add the options you need.

```bash
reachreel render output/ski_20261121_203000 --subtitle-mode selectable
reachreel render output/ski_20261121_203000 --subtitle-mode always-on --subtitle-style background
reachreel render output/ski_20261121_203000 --subtitle-size 52 --subtitle-margin-bottom 220
reachreel render output/ski_20261121_203000 --height 1080 --fps 30
reachreel render output/ski_20261121_203000 --quality balanced
```

Render uses the job's saved settings by default. `--subtitle-mode` controls whether viewers can turn subtitles off in the player. `--subtitle-style` controls how always-on subtitles look. Use `render` to apply changes to an existing video.

If you replaced the original video, run `analyze` again. If the script or scene timing changed after voiceover, run `reachreel voiceover <workdir>` again. Render and export identify stale subtitles or mixes and give the command to refresh them. You can still edit `subtitles.srt` and render it directly. Successful renders replace the movie and clear its previous QA summary. Failed encodes preserve the previous movie and its report.

### 7.4 `reachreel doctor`

Checks the environment:

```bash
reachreel doctor
reachreel doctor --format json
```

`--format json` prints a machine-readable report: `{"ok": true, "checks": [{"id", "label", "value", "status", "required", "ok"}]}`.

Checks:

- Python version;
- `ffmpeg` / `ffprobe`;
- `ffmpeg-full` and the `subtitles` / `sidechaincompress` / `loudnorm` / `blackdetect` / `freezedetect` filters;
- `mlx_audio` / `mlx_whisper` / `misaki`;
- whether Ollama is reachable and the models are pulled;
- the BGM directory (optional).

Exit code 0 means all required items passed. Pass `--voice-engine` (for example `indextts` or `qwen3`) to validate dependencies for a specific TTS engine.

### 7.4a `reachreel voice-profile`

**Before deleting a profile**, run `reachreel voice-profile show my-host` to check its name. Deletion removes the entire saved profile directory, including its reference audio. Check the directory displayed on stderr. The default is no. If the directory changes during confirmation, deletion stops. To check the request without deleting, run `reachreel voice-profile delete my-host --dry-run`. If another profile change is in progress, wait for it to finish. If a folder was preserved at a reported path, check both folders before trying again.

Scripts, redirection of either stdout or stderr, and machine-readable formats including `--stream` and `--strict-stream` require explicit consent on that command, for example `reachreel voice-profile delete my-host --yes --format json`. `APCORE_CLI_AUTO_APPROVE=1` cannot approve a deletion. The prompt times out after 60 seconds by default. Set `--approval-timeout` in seconds to override `APCORE_CLI_APPROVAL_TIMEOUT`. A refusal or timeout leaves the profile intact.

Manage reusable local voice profiles stored under `data_root/voices/<name>/` (created from reference audio or text design).

```bash
reachreel voice-profile list
reachreel voice-profile show my-host
reachreel voice-profile create my-host --audio-path /path/to/clean_voice.wav --transcribe
reachreel voice-profile create travel-host --design "Warm Mandarin male narrator"
reachreel voice-profile delete my-host
```

Common `create` options (specify exactly one of `--audio-path` or `--design`):

| Option | Default | Description |
|---|---|---|
| `<name>` | Required | Profile identifier (lowercase letters, digits, `-`, or `_`) |
| `--audio-path FILE` | Empty | Path to an authorized reference recording (5–18 s clean speech) |
| `--design TEXT` | Empty | Text description for Qwen3-TTS VoiceDesign to generate a new voice |
| `--sample-text TEXT` | Empty | Optional sentence spoken when generating a sample from `--design` |
| `--voice-engine ENGINE` | `indextts` | Default TTS engine bound to this profile (`indextts` or `qwen3`) |
| `--model NAME` | Empty | Optional model identifier override |
| `--reference-text TEXT` | Empty | Exact transcript of the reference audio (used by Qwen3 Base) |
| `--transcribe` | Off | Automatically transcribe the reference audio with local `mlx-whisper` |
| `--content-language LANG` | `zh` | Primary spoken language (`zh` or `en`) |
| `--voice-polish PRESET` | `crisp` | Default clarity and EQ polish preset (`raw`, `crisp`, `crisp_magnetic`, `ultra_clear`) |
| `--speed X` / `--pitch X` | `1.0` / `0.0` | Default speech speed multiplier and pitch shift in semitones |
| `--temperature X` / `--top-k N` | `0.62` / `25` | Default sampling parameters |
| `--trim-silence` / `--no-trim-silence` | On | Trim outer silence from the reference audio during import |
| `--master` / `--no-master` | On | Apply de-mud, clarity EQ, and loudness mastering to the reference clip |
| `--notes TEXT` | Empty | Optional note describing this voice |
| `--overwrite` | Off | Replace an existing voice profile with the same name |

### 7.4b `reachreel config`

Read and change the settings file without hunting for it. Settings live in the platform configuration directory (`reachreel config path` prints it), media lives in `~/reach-workspace/reachreel`.

```bash
reachreel config path                      # where the settings file is
reachreel config list                      # every key and the value in effect
reachreel config get quality               # one value
reachreel config set quality balanced      # write one value
reachreel config set freeze_min_seconds 4  # [qa] keys land in the [qa] table
reachreel config unset quality             # remove it, back to the default
reachreel config edit                      # open the file in $EDITOR
reachreel config init --data-dir ~/reels   # create it (same starter install.sh writes)
```

`config set` checks the key and the value before writing, keeps your comments and every other key intact, and prints the value that is actually in effect. `config list --format json` and `config get --format json` are there for scripts.

### 7.5 Stage commands

A full run is slow; when you change the script, subtitles, or BGM, redo only the corresponding stage:

```bash
# Rewrite the script from the existing scenes.json
reachreel script output/xxx

# Re-voice and recompute the narration timeline only
reachreel voiceover output/xxx

# Redo subtitles using the spoken narration
reachreel subtitle output/xxx

# Use the saved voiceover timings instead
reachreel subtitle output/xxx --subtitle-timing segments

# Redo mixing only. An automatic pick can be reused from the same directory.
reachreel mix output/xxx
reachreel mix output/xxx --no-bgm
reachreel mix output/xxx --background-music inputs/bgm/another.mp3

# Re-render only
reachreel render output/xxx

# Run quality checks only
reachreel check-video output/xxx
```

Stage commands start from the settings saved in `manifest.json`. Explicit `--config` keys, environment variables, and command-line options can override those settings in that order. [Configuration precedence](CONFIGURATION.md#precedence)

`reachreel script` refreshes the analysis when its frame-analysis settings change. With `make --only`, include `analyze,script` to apply those changes. Passing a new `--background-music-dir` selects from that directory again. An explicit `--background-music` still takes precedence.

<a name="check-video"></a>

### 7.6 Check a finished video

Use `reachreel check-video` with your job folder to check the picture, sound, and subtitles of a finished video. Use the folder printed by `make`.

```bash
reachreel check-video output/my-job
reachreel check-video output/my-job --fail-on-warning
reachreel check-video output/my-job --format json
reachreel check-video output/my-job --config config.toml
```

Checks:

- whether the final video exists and has video/audio streams;
- whether the final duration matches the source video and the audio/video stream durations;
- integrated loudness, true peak; `astats` full-scale sample / Flat factor clipping check;
- black frames and frozen frames (compared against the source, so static long takes no longer produce false positives);
- subtitle count, characters per line, line count, timing, overlap, and boundaries;
- actual rendered pixel margins/overflow for hard subtitles (`bbox` measurement, not OCR);
- sentence-level text/timing deviation between narration and subtitles;
- narration speed and narration end position;
- whether the BGM file exists;
- whether the hard/soft subtitle mode matches.

`check-video` uses the job's saved thresholds. To override them, set values in the `[qa]` table of a file and pass it with `--config FILE`. Unspecified thresholds keep their saved values. You can check the finished video even if its voice profile has been deleted. The report records the thresholds used. [Configuration reference](CONFIGURATION.md#10-qa-thresholds)

Exit codes:

- `0`: passed, or only warnings;
- `1`: at least one `fail` item;
- `--fail-on-warning`: returns `1` even when there are only warnings.

Look for the full report in `qa.json` inside the job folder. `make` checks the video by default. Add `--skip-video-check` to skip the check for this run. For `edit` and `import`, these options apply when you use `--update-video`. When only the check thresholds change, rerun `make` with the updated configuration. It rechecks the existing video without rendering it again.

QA checks that the existing movie matches its recorded inputs. After refreshing the narration, subtitles, or mix, follow the reported stage commands and render again before requesting a new QA result.

The hard-subtitle pixel overflow check renders the subtitle layer on a 1080p black background using the SRT timings (2–4 fps), which usually adds a few seconds. If you do not need it, set `skip_subtitle_pixels = true` in `[qa]`.

### 7.7 `reachreel licenses`

Export the BGM license list for a work directory:

```bash
reachreel licenses output/xxx
reachreel licenses output/xxx --output-path /tmp/licenses.md
```

The command reads `bgm_metadata` from `manifest.json` (populated from `inputs/bgm/manifest.json` during `mix`) and writes `licenses.md`. If the work directory was mixed before the catalog existed, run `reachreel mix output/xxx` again first.

### 7.8 `reachreel cache`

The shared cache lives in the platform cache directory (`~/Library/Caches/reachreel` on macOS) and lets a different work directory reuse the frame analysis and TTS audio for the same footage/text. If the legacy `~/.cache/reachreel` exists and the new directory does not, the legacy directory is used.

```bash
reachreel cache info
reachreel cache clean --preview
reachreel cache clean --yes
```

`cache info` prints the location, file count, and size. `cache clean` refuses to delete without `--yes`; `--preview` only reports what would be removed.

Disable the shared cache for one run with the global flag before the subcommand:

```bash
reachreel --no-cache run video.mp4 --workspace output
reachreel --cache-dir /tmp/rr-cache run video.mp4
```

### 7.9 `reachreel status`

Inspect an existing work directory to see which stages are `ok`, `stale` (inputs changed since the artifact was built), or `missing`, whether `script.json` was manually edited, the latest QA status, and the next command to run:

```bash
reachreel status output/xxx
reachreel status output/xxx --format json
```

`--format json` emits a machine-readable report containing `complete`, `video`, `settings`, `script_edited`, `stages`, `artifacts`, `quality_flags`, `qa`, `next_stage`, and `next_command`. This is useful for scripting and AI coding agents resuming or troubleshooting an existing job.

---

<a name="scan-and-pick"></a>

### 7.10 `reachreel scan`

```text
reachreel scan <source-video-folder> [--basic]
```

Use `scan` to review a directory of original footage before choosing clips for editing.

```bash
reachreel scan ~/Footage/Trip --basic
reachreel scan ~/Footage/Trip --workspace ~/Editing --content-language en
```

Open `review.html` in the catalog directory to play available originals and compare timed thumbnails, defect flags, repeated takes, and semantic summaries. Saved thumbnails remain available offline. Video playback requires the original file and a browser that supports its format. ReachReel reads the original media without modifying it, skips photos, and marks short videos paired with a same-stem photo as Live Photo companions.

| Option | Behavior |
|---|---|
| `--workspace DIR` | Store the catalog in `DIR/catalogs/<source_name>/`. The built-in root is `<CWD>/output` |
| `--basic` | Run a basic scan for blur, black screens, duplicate clips, and speech activity |
| `--include-live-photos` | Include Live Photo companions in the semantic pass when they meet its minimum picture requirements |
| `--long-clip-split-seconds N` | Optionally index scenes inside clips longer than `N` seconds. The default is one entry per video |
| `--content-language zh\|en`, `--vision-model MODEL` | Choose the semantic description language and Ollama model |
| `--refresh` | Refresh cached analysis while preserving `user_curation` in `catalog.json` |
| `-q`, `--format json` | Hide routine logs or return paths, counts, and timings as JSON |

Open the catalog's `catalog.json` to see the latest scan timings in seconds. In `summary`, `video_elapsed_seconds` lists the time spent on each source video by its relative path, and `elapsed_seconds` gives the batch total. The total includes directory discovery and shared scan work. It ends before ReachReel saves `catalog.json` and `review.html` and excludes time spent waiting for confirmation. Each rescan records the actual time for that run, including cache lookups.

Read `catalog_dir` from the `--format json` result in scan scripts. Existing custom catalogs still work with `pick`. To rescan and preserve curation, move the whole catalog into `DIR/catalogs/<source_name>/` and rescan with `scan --workspace DIR`.

For a catalog stored with your footage, use `reachreel scan ./Trip --workspace ./Trip`. It creates `./Trip/catalogs/Trip/`. To migrate from `--in-place` and keep your curation, move the existing `./Trip/.reachreel/` directory to `./Trip/catalogs/Trip/` before rescanning.

`--basic` works without a vision model. A regular scan also asks the local vision model for a content summary and tags for each eligible clip or scene that has no cached result. A request timeout or temporary server error leaves that clip's technical results available and scanning continues with later clips. `catalog.json` stores sampled black and stationary intervals on the source clock. The speech indicator estimates speech-like activity in sampled audio. Reuse the same catalog directory to retain cached results after a filename change.

### 7.11 `reachreel pick`

Query a saved catalog even after disconnecting the source drive. Open the `review.html` path printed by `pick` to see each saved selection and the reasons beside its thumbnails. Use `--name` to keep multiple selections. For scripts, `--format json` returns the saved selection path in `output`.

```bash
reachreel pick ~/Editing/catalogs/Trip --theme "sunset seaside" --best-per-group --top 12 --name sunset
reachreel pick ~/Editing/catalogs/Trip --theme "sunset seaside" --export-for-editing ~/Editing/bundle
reachreel pick ~/Editing/catalogs/Trip --preset all --name delivery --source-root /Volumes/TravelSSD/Trip \
  --handoff-mode copy --handoff-dir ~/Editing/shortlist --export-for-editing ~/Editing/bundle --video-format mov
```

| Option | Behavior |
|---|---|
| `--theme TEXT` | Match catalog text and paths. English terms match whole words, and Chinese queries can omit spaces |
| `--preset broll\|vlog\|all` | Apply stricter technical screening for B-roll by default, tolerate more handheld or static shots for vlogs, or skip the preset thresholds with `all` |
| `--quality pick\|keep\|all` | Restrict to an exact recommendation tier or keep all tiers, including unclassified items |
| `--exclude-flags FLAGS` | Exclude specified flags such as `blurry,severe_shake,too_short` |
| `--best-per-group`, `--top N` | Choose the highest-ranked eligible take per repeated-take group and cap the final count |
| `--orientation vertical\|horizontal`, `--no-people` | Match display orientation or require a saved summary that found no people |
| `--speech`, `--no-speech` | Filter by the saved speech estimate. Unknown values match neither flag |
| `--rerank` | Rank up to 24 candidates using saved metadata. With `--best-per-group`, shortlist one take per group before ranking. If the model is unavailable, use the regular filters |

Human `user_curation` takes priority over the model recommendation, and a human rejection excludes the item. Live Photo companions stay out unless the catalog was scanned with `--include-live-photos`.

`--handoff-mode symlink --handoff-dir DIR` links originals. `--handoff-mode copy --handoff-dir DIR` copies them. Both preserve relative paths and hand off each original once when multiple segments are selected. Pass `--source-root DIR` after remounting the footage. ReachReel checks the content fingerprint, including when it needs to locate a renamed file under that root.

`--export-for-editing DIR` encodes each selected clip or segment, preserves source sound when present, and strips location metadata. Its `timeline.xml` is for Premiere Pro and DaVinci Resolve, and `timeline.fcpxml` is for Final Cut Pro. You can import the individual files under `clips/` into Jianying or CapCut. Names such as `0001_Dunes.mp4` combine selection order with the original source name recorded in the catalog. The default format is MP4 (H.264/AAC). MOV uses ProRes 422 and PCM. Each handoff destination must be a new or empty directory outside the source tree. Use a plain `pick` to browse without opening or decoding any source video.

<a name="batch-production"></a>

### 7.12 Batch production

From any folder, choose the example that matches what you have on hand, a folder of videos or a selection saved by `pick`.

#### Your videos are in one folder

Replace `$HOME/Movies/videos` with the folder that holds your original videos.

```bash
reachreel make "$HOME/Movies/videos"
```

If your originals are already in another folder, type `reachreel make` in Terminal, press Space once, and drag that folder from Finder into Terminal. ReachReel automatically uses the settings saved during installation. Use `reachreel plan` to preview which videos will be processed.

#### Pick, review, then produce

For a `videos` folder and the default workspace, scan the footage and pick one take from each group of duplicates.

```bash
reachreel scan "$HOME/Movies/videos" --basic
reachreel pick "$HOME/reach-workspace/reachreel/output/catalogs/videos" --best-per-group
```

If you chose a different workspace, pass the catalog folder inside that workspace to `pick`. Open the `review.html` path it prints. Uncheck any clips you want to leave out, click **Copy production command**, and run the command in Terminal. ReachReel processes the checked clips in selection order and keeps each selected range.

The production command carries your choices. The original videos and saved selection stay on disk. If ReachReel cannot find the original for a checked clip, it reports that clip as failed and continues with the others. To review exported copies in Finder, use `pick --handoff-mode copy --handoff-dir shortlist`, move unwanted copies out of `shortlist`, then run `reachreel make shortlist`. Use the browser review to keep ranges selected from a longer original.

#### Find your finished videos

Each clip gets its own MP4. Open `batch.html` in a browser to see a poster from the job's saved frames when available and play the finished video. The page also shows suggested video approaches and wording, available script and quality reports, omitted narration, errors, and join previews. The command prints its path alongside the video paths and `batch.json`, which contains the machine-readable results. By default, these files are under `output/batches/`.

#### Other options and rework

- When you pass a folder, ReachReel also searches its subfolders and skips symbolic links and existing ReachReel job folders. If the drive for a saved selection moved, add `--source-root /Volumes/TravelSSD/Trip` to relink the originals by fingerprint.
- Use `--config FILE` to choose another settings file, or set options for the whole batch with flags such as `--content-language en`, `--voice`, `--subtitle-mode selectable`, and `--no-bgm`. Run `reachreel make --help` for all options. Use `--workspace DIR` to choose the workspace for this run.
- Production options such as `--video-context` or `--background-music FILE` apply to every clip in the batch. Single-job workflow flags (`--only`, `--review-script`, `--prepare-post`, `--rebuild`, and `--redo-scenes-and-script`) cannot be used on a folder or saved selection; to review the script or rerun stages for one clip, run `reachreel make` on its individual job directory under `<batch_dir>/jobs/`.
- The batch report lists each job's `workdir`, finished MP4 path in `output`, quality-check summary, and any error. If the automatic evidence check leaves a clip without a narration, the report marks it `no_grounded_narration`. The MP4s are stored in their separate job folders under `jobs/`. You can open them together with `reachreel studio --workspace <batch_dir>/jobs --open`.
- If a clip fails, the batch continues with the other clips and returns exit code 1. Use the report to locate the job and fix its input or settings, then rerun the same batch command. Current results are reused and missing or outdated stages are picked up from each job. Changing shared production settings creates separate jobs and keeps the earlier results on disk. Use `--fail-on-warning` to treat quality warnings as failures, or `--format json` for the report on stdout.

<a name="automatic-production"></a>

### 7.13 `reachreel run`

Use this when you want ReachReel to scan a folder, pick the best eligible take from each duplicate group, and produce those clips automatically using your saved settings.

```text
reachreel run <source-video-folder> [--basic] [--theme TEXT] [--preset PRESET] [--top N]
```

```bash
reachreel run "$HOME/Movies/videos"
```

`run` accepts a source video folder. Use `reachreel make` for a single video or to continue an existing job. Use `reachreel batch-plan` to preview the steps. Whole-video analysis recommends a video approach and wording style, explains the choice, and suggests how to share space between the voiceover and the footage. The recommendation appears in `batch.html` and guides automatic drafting. Pass `--video-context` to supply factual background or your own impressions. Use `--narration-style` to override the wording and perspective, and `--narration-amount` to adjust how much is said. For voice, subtitles, music, and analysis settings, use `--config FILE`.

The automatic wording style guides drafting. Use `--narration-style` to change the writing and `--voice-style` to change how the voice delivers it.

| Wording style | When it fits |
| --- | --- |
| Restrained observation | Landscape, light, weather, or street life with room for the footage |
| Friend-to-friend conversation | Casual travel and everyday vlog footage |
| Storytelling | A visit or event with a clear thread across the footage |
| Restrained lyricism | A scenic clip where specific details carry the mood |
| Documentary | People, places, or events that call for a measured account |
| Plain-language explanation | A viewer question the available evidence can answer |
| Dry humor | A visible playful contrast or an explicit request from the creator |
| Formal news copy | A reportable event with verified facts |
| Play-by-play | Consequential moments in a competition |
| Step-by-step instruction | A technique or procedure the audience can follow |

ReachReel can leave a clip without added narration when the picture and original sound carry it, or when a grounded line cannot fit.

#### Make one video from related clips

Preview automatic joining, then run it with the same workspace.

```bash
reachreel batch-plan "$HOME/Movies/videos" --auto-join
reachreel run "$HOME/Movies/videos" --auto-join
```

`--auto-join` groups two or three selected takes when their recording times are close and their catalog descriptions point to the same subject. Clips with insufficient evidence get their own videos. Joining uses each selected source range. If the folder has a saved scan, the preview displays the group, order, source ranges and expected duration. Without a saved scan, it shows the steps that will run.

To choose the clips yourself, repeat `--join-clips FILE[:START-END]` in the order you want. Use paths relative to the footage folder. Add both a start and an end to keep only part of a file. Times accept seconds or `MM:SS` / `HH:MM:SS`. The following command keeps all of the street-corner clip and seconds 2.5 to 9 of the cable-car clip. Use `reachreel batch-plan` to preview that edit.

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4" \
  --join-clips "cable car turn.mp4:2.5-9"
```

Each narrated group gets one analysis, one script, and one finished video. Open the printed `batch.html` for playback and editorial suggestions. In a joined job, `manifest.json` records the original files, their kept ranges, and where each range appears in the joined video. You can continue a joined job with `reachreel make <workdir>` or use the [existing editing controls](#edit-job) on that job.

#### Preview the joins and keep the original sound

Add `--preview-joins` to save playable excerpts of the picture and original sound at each join. When a short silent edge is detected, the report can suggest an earlier exit or a later entry. For suitable clips it also saves a separate proposed detail shot. Compare the preview options before changing the edit.

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4" --join-clips "cable car turn.mp4" \
  --join-audio-fade 0.1 --preview-joins
```

Use `--edit-only` to save the edited MP4 with original sound. This skips script, voiceover, subtitles, and music. Manual joining with this option needs only the original files and FFmpeg. Use `--join-audio-fade SECONDS` to overlap original sound on both sides of a join. The range is 0 to 1 second and the default is 0. Picture cuts stay at their selected frame. If the preview suggests changing a silent edge, pass the new bounds with `--join-clips`.

Apply a detail shot explicitly with `--join-details` JSON on a manual join. Join numbering starts at 1. `x` and `y` are the focus point in the output canvas from 0 to 1. `zoom` must be above 1 and at most 3, and `duration` up to 3 seconds at the start of the next retained clip.

```bash
reachreel run "$HOME/Movies/videos" \
  --join-clips "street corner.mp4:1.1-10.8" --join-clips "cable car turn.mp4:0.2-9.033" \
  --edit-only --join-audio-fade 0.1 \
  --join-details '[{"join":1,"x":0.74,"y":0.71,"zoom":1.714,"seconds":0.933}]'
```

#### Editing options at a glance

| What you want to do | Command and options |
|---|---|
| Let ReachReel group related clips | `batch-plan SOURCE --auto-join` previews the groups when a saved scan is available. Run `run SOURCE --auto-join` to make the videos. |
| Choose the source files, order, and in/out points | `run SOURCE --join-clips FILE[:START-END] ...`. Repeat `--join-clips` for each range. Choose either `--join-clips` or `--auto-join` for a run. |
| Play or smooth a join | `run --preview-joins` saves short review clips. `--join-audio-fade` overlaps the original sound. `--join-details` applies a chosen detail shot at a manual join. |
| Export the edit with just original sound | `run --edit-only` returns an MP4. |
| Keep or remove parts of an existing job | `edit WORKDIR --keep-ranges RANGES`, `--remove-ranges RANGES`, or `--trim-black-edges`. Use `--reset-cuts` to restore the full job source. |
| Find and check possible cuts | `suggest-cuts WORKDIR --format json` lists suggestions. Use `evidence WORKDIR --mode cut --cut-suggestions-path FILE --cut-id ID` to watch the before and after, then use the same file with `edit --cut-suggestions-path FILE --accept-cuts ID` to save a selected cut. |
| Preview, apply, or undo an edit | `edit --preview-only` shows the proposed changes. `--update-video` renders the saved edit. `undo WORKDIR` restores the previous edit snapshot. |
| Adjust wording or original sound | Use `--narration-style`, `--narration-amount`, and `--video-context` at drafting time. On an existing job, use `mix --original-audio-volume` and `--no-bgm` as needed, then use `make` to update the video. |
| Refine a join in an editor | `export WORKDIR` prepares an [editing bundle](#editor-export) for further work. |

Joining uses picture cuts. Automatic groups use the same picture orientation. In a manual edit, the assembled source takes its canvas from the first clip and fits other clips proportionally with padding as needed. `batch-plan` shows the edit plan. On a joined job, `edit` ranges use the assembled source's time before any further cuts. Use `manifest.json` to look up the corresponding time in an individual original.

## 8. Output directory

```text
output/<video-name>_<job-id>/
├── video_narrated.mp4 # final cut
├── edit/              # optional editing bundle (reachreel export)
├── subtitles.srt      # subtitles (soft-subtitle compatible)
├── subtitles.ass      # hard-subtitle layout (PlayRes = output resolution)
├── script.json        # editable narration segments
├── script.md          # optional script review with scene evidence
├── profile.json       # whole-video analysis: genre, viewer, narration approach
├── scenes.json        # scenes + frame analysis
├── vlm_cache.json     # frame-analysis resume cache
├── timeline.json      # narration placement
├── narration.wav      # narration-only track, 48k
├── mix.wav            # narration + ambient + BGM
├── bgm_loop.wav       # BGM after looping
├── manifest.json      # settings, statistics, render_settings
├── review.md          # script/placement review
├── qa.json            # QA results
├── licenses.md        # BGM license list (reachreel licenses)
├── frames/            # extracted keyframes
└── tts/               # per-segment voiceover wav
```

ReachReel names the rendered video `<source_stem>_narrated.mp4`. For example, `video.mov` renders to `video_narrated.mp4`. Scripts can read `output` in `manifest.json` or `artifacts.output` from `status --format json`. Existing jobs can still read `final.mp4`. When you render them again, the manifest points to the new filename.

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

`audio_path`, `duration`, `start`, and `end` are filled in by the program; you only need to edit `text` and `scene_ids`.

### `manifest.json`

Records:

- video information;
- the models, voice, and BGM used for this run;
- `no_bgm` (whether the job explicitly disables BGM);
- scene count, narration segment count, and character count;
- the narration timeline;
- `render_settings` (reused by the `render` command);
- `qa` (summary of the most recent QA run).

---

## 9. Tuning recipes

### 9.1 More like a travel vlog (less narration, more ambient sound)

```bash
reachreel make video.mp4 --language en --narration-amount 0.4 --narration-style "Keep it casual, like a chat with a friend while walking."
```

### 9.2 More like a documentary (denser, steadier narration)

```bash
reachreel make video.mp4 --language en --narration-amount 0.75 --narration-style "Describe what we see in a steady, matter-of-fact tone."
```

### 9.3 Fast turnaround from 4K footage

```bash
reachreel make 4k.mp4 --height 1080 --fps 30 --vision-workers 2
```

### 9.4 Vertical short video

```bash
reachreel make portrait.mov --height 1920 --fps 30 --subtitle-size 56 --subtitle-chars-per-line 14
```

### 9.5 Low-memory machines

```bash
reachreel make video.mp4 \
  --vision-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b \
  --vision-workers 1 \
  --vision-frames 2
```

### 9.6 Make a video without background music

```bash
reachreel make video.mp4 --no-bgm
```

The work directory remembers this choice for `make` and `edit --update-video`. Run `reachreel mix output/xxx --background-music track.wav` or import a BGM track to enable music again.

### 9.7 Subtitles only, no voiceover

There is currently no dedicated "subtitles only" command. You can:

```bash
reachreel analyze video.mp4 --workspace output
```

and then write an SRT yourself based on `scenes.json`, or run a pass with `subtitle_text="asr"`. A `--subtitle-only` option will be added later.

### 9.8 The file is too large

```bash
reachreel render output/xxx --quality balanced
```

The higher the CRF, the smaller the file and the lower the quality. The default is 18; 20–23 is recommended.

---

## 10. Manual review and rework

### 10.1 Change the script

Use `--review-script` to get a `script.md` preview. The start and end columns estimate where the narration plays in the output. The evidence column lists scene facts with original timestamps. A separate review section lists the action candidates and their source ranges. After a cut, it shows candidates whose evidence interval fits inside a single kept clip. The script generator uses actions with independent evidence and can reword them after a second check against the original action fact. Other generated clauses must match the wording of a fact from the linked scenes or the background you supplied with `--video-context`. Edit the narration text in this file.

```text
output/xxx/script.json
```

Save your `text` edits and pass the existing work directory to `make`.

```bash
reachreel make output/xxx
```

The program will:

- reuse `scenes.json` / the frame-analysis cache;
- read your edited `script.json`;
- re-run TTS on the new text;
- redo the timeline, subtitles, mixing, and rendering.

After rendering, `review.md` shows the measured output narration times next to their original scene timecodes.

When a short edit leaves too little time for a full scene description, ReachReel can use a shorter fact that stands on its own. It can also shorten one existing observation and independently check that the shorter wording retains its meaning. If no supported line fits the available time, `reachreel script --format json` and `reachreel status --format json` report `narration_status: no_grounded_narration`. Use `reachreel make` to render that edit without voiceover or narration subtitles. Original audio and any selected music still follow the usual mix settings.

You can also do it step by step instead of running the whole pipeline at once:

```bash
reachreel voiceover   output/xxx  # re-voice the new script
reachreel subtitle    output/xxx  # redo subtitles
reachreel mix         output/xxx  # redo mixing
reachreel render      output/xxx  # re-render
reachreel check-video output/xxx  # quality checks
reachreel licenses    output/xxx  # export the BGM license list
reachreel cache info             # shared cache location and size
```

Normal resume preserves manually edited scripts. It regenerates tracked, unedited scripts when writing inputs such as `--video-context` or `--narration-preset` change. To replace a draft deliberately, run `reachreel script <workdir>` or select the `script` stage explicitly with `make --only`. Both `--rebuild` and `--redo-scenes-and-script` can also replace the script when that stage runs.

When the requested content language differs from a tracked, manually edited script, resume stops before replacing that script or sending it to the new voice. Use `reachreel script <workdir> --content-language en` to deliberately switch to a newly generated English script. If an older job has a fixed voiceover language saved, use `reachreel make <workdir> --voice-language ""` after regenerating the script to make the voiceover follow it again.

If the job is already up to date, run `reachreel voiceover <workdir> --voice-language ""` first to regenerate the voiceover, then run `reachreel make <workdir>` to update the video.

After voiceover, open `review.md` to find segments whose measured duration exceeds the time available in their linked scenes. Shorten those lines and rerun TTS before checking the new render.

### 10.2 Change subtitles only

Edit `output/xxx/subtitles.srt`, then:

```bash
reachreel render output/xxx
```

`render` uses the existing `mix.wav` and the edited SRT. It regenerates `subtitles.ass` for burned-in subtitles or updates the subtitle track in soft-subtitle mode.

<a id="export-translated-subtitles"></a>

#### Export subtitles in another language

Run these commands on a job that already has `subtitles.srt`. If the SRT is missing, run `reachreel subtitle "/path/to/job"` first.

```bash
reachreel translate-subtitles "/path/to/job" --target-language en
reachreel translate-subtitles "/path/to/job" --target-language ja
reachreel render "/path/to/job" --subtitle-mode selectable
```

Each translation uses the configured Ollama language model and saves a UTF-8 file such as `subtitles.en.srt` or `subtitles.ja.srt` in the job directory. It keeps the original cue timings. Use one command per target language. A language tag can contain a language and optionally a script and region, such as `zh-Hant-TW`. The original-language file is `subtitles.srt`.

The render command updates the MP4 with a selectable original-language subtitle track and leaves the picture free of burned-in subtitles. In YouTube Studio, upload the MP4 once and add each SRT under its corresponding language. For a video with burned-in original-language subtitles, render with `--subtitle-mode always-on`.

If the translation comes back in a different language, the command exits with an error and leaves any existing SRT for that language in place. Rerun the command to replace an incorrect export from an earlier version. If the error persists, check the target tag or choose a different installed Ollama model with `llm_model` in your [configuration](CONFIGURATION.md).

Only languages supported by the local detector can be exported. The check targets the main language and can be uncertain on very short text. Review regional spelling and script variants yourself.

Review the translations before uploading. After editing or regenerating the original SRT, rerun the translation commands to replace the exported files for those languages. The job manifest records each export's filename, source file fingerprint, and model under `subtitle_translations`.

### 10.3 Redo everything

```bash
reachreel make output/xxx --rebuild
```

This re-extracts frames, re-runs the analysis, rewrites the script, re-voices, and re-renders. Analysis and TTS bypass cache reads in both the work directory and the shared cache.

### 10.4 Detect scenes and write the script again

```bash
reachreel make output/xxx --redo-scenes-and-script
```

This re-detects scenes and rewrites the script, but the frame-analysis cache and the TTS cache can still hit.

### 10.5 Change the background music and original audio levels

Lower the background music and bring up the original audio. `mix` saves the new levels and `make` updates the finished video.

```bash
reachreel mix output/xxx --background-music-volume 0.15 --original-audio-volume 0.22
reachreel make output/xxx
```

[More background music and mix options](BGM.md)

<a name="editor-export"></a>

### 10.6 Export to an editor

Run `export` once the original video, `narration.wav`, and `subtitles.srt` are available. It uses the existing work directory and runs locally with FFmpeg.

```bash
reachreel export output/my-job
```

Open `output/my-job/edit` to find the editing bundle. By default, the editing timeline uses the full `narration.wav` as a single clip.

To move narration segments individually in an editor that imports XML timelines, add `--split-narration`. Use `--output-dir` to save this version in a separate directory.

```bash
reachreel export output/my-job --split-narration --output-dir output/my-job-split
```

The timeline places each available segment as a separate clip backed by a WAV file in `segments/`. When no segment audio is available, the timeline uses the full narration. Both exports include `narration.wav`. To bring edited segment positions back to ReachReel, export the XML from your editor and use `reachreel import --timeline`.

| Editor | Import |
|---|---|
| Premiere Pro, DaVinci Resolve | `timeline.xml` (Final Cut Pro 7 XML) |
| Final Cut Pro | `timeline.fcpxml` (FCPXML 1.9) via File → Import → XML |
| Jianying / CapCut desktop | Import `video.mp4` as media and `subtitles.srt` through the caption menu. To use independent narration, mute the movie audio and align `narration.wav` to the start. |

The XML timelines use the movie's picture and place the narration separately. Import `subtitles.srt` to edit captions. If the bundle includes `mix.wav`, use it in place of the narration track to hear the existing narration, ambient sound, and BGM mix. Share the whole directory. If its path changes, relink the video and narration files from the new directory.

Use these options when the editor needs MOV or a specific frame rate, or when you want to replace an existing bundle.

```bash
reachreel export output/my-job --video-format mov --output-dir output/my-job-prores
reachreel export output/my-job --fps 30 --output-dir output/my-job-30fps
reachreel export output/my-job --overwrite
```

MP4 uses H.264 with AAC. MOV uses ProRes 422 with PCM audio. Both keep ReachReel subtitles out of the picture and use a constant frame rate, honoring the work directory's output height and frame rate settings when available. The movie includes the existing full mix when available and uses narration audio otherwise. Supported frame rates are whole numbers and the standard fractional rates 23.976, 29.97, 59.94, and 119.88 fps.

Before handing off a bundle, verify the import in the receiving editor. Check clip length, frame rate, narration and caption alignment, and media relinking after moving the bundle.

<a name="edit-job"></a>

### 10.7 Edit narration or cut the source video

`reachreel edit` saves changes to an existing job. Add `--update-video` to update the finished video in the same command, or run `reachreel make` after making several changes. Use `--preview-only` to preview an edit before saving it.

Editing narration **does not rerun the whole pipeline**: ReachReel only reruns `tts` → `subtitles` → `mix` → `render` → `qa`, skipping video analysis and script generation. Voiceover is cached per segment, so unchanged lines reuse their existing audio and only edited lines are synthesized again. If you prefer editing in a browser and auditioning a single line before rendering, run `reachreel studio --open` (see [10.9 Make a video in Studio](#open-studio)).

In these examples, `output/my-job` is the path to an existing job. If you run the command from inside `output`, use `my-job` as the path.

`edit` and `import` use the job's saved narration and voice languages by default. Set `--ui-language` to change the terminal messages. With `--update-video`, use `--cache-dir` to choose a shared cache folder or `--no-cache` to skip the shared cache.

To change a line, find its segment ID in `script.md` or `script.json` and pass it with `--segment-id`.

```bash
reachreel edit output/my-job --segment-id 3 --text "We follow the river." --update-video
```

To remove the first two seconds, give `--remove-ranges` the interval on the **source video**. `--keep-ranges` selects just the intervals you want to retain. ReachReel saves these choices in the job's `cuts.json`.

```bash
reachreel edit output/my-job --remove-ranges "0-2" --preview-only
reachreel edit output/my-job --remove-ranges "0-2" --update-video
```

#### Skip or restore a narration segment

Use the segment ID with `--no-enabled` to leave a line out of the voiceover and subtitles. To put the line back, use `--enabled` with the same ID.

```bash
reachreel edit output/my-job --segment-id 6 --no-enabled --update-video
reachreel edit output/my-job --segment-id 6 --enabled --update-video
```

If you imported a recording for one segment, use `--use-generated-voiceover` to switch that segment back to generated speech. ReachReel uses the segment's text and voice settings.

```bash
reachreel edit output/my-job --segment-id 3 --use-generated-voiceover --update-video
```

#### More editing options

`--segment-start` sets where the narration segment begins in the **finished video**. Use `auto` to restore automatic placement. `--voice-volume-db` adjusts that segment in decibels. `--voice-speed` and `--voice-instructions` also apply to the selected segment.

```bash
# Change the voice, speed, start time, and volume in an American English Kokoro job
reachreel edit output/my-job \
  --segment-id 3 \
  --voice af_bella --voice-speed 1.05 --segment-start 14.5 --voice-volume-db 1.5 \
  --update-video

# Restore automatic timing for segment 3
reachreel edit output/my-job --segment-id 3 --segment-start auto --update-video

# Keep two source ranges, or restore the full source video
reachreel edit output/my-job --keep-ranges 2.0-34.5,41.0-88.0 --update-video
reachreel edit output/my-job --reset-cuts --update-video

# Undo the previous fine-tuning edit (restores script.json and cuts.json from .history/)
reachreel undo output/my-job --update-video
```

#### Trim black from the start or end

```bash
reachreel edit output/my-job --trim-black-edges --preview-only
reachreel edit output/my-job --trim-black-edges --update-video
```

`--trim-black-edges` detects black spans of at least 0.5 seconds at the start or end of the source. It keeps detected fades and trims the remaining black padding at the edges. It works after probing and preserves existing cuts and interior footage. Add `--format json` to the preview to get the source time ranges and reasons in `cut_suggestions`. Saving the edit writes the resulting keep ranges to `cuts.json`.

#### Review and accept cut suggestions

`reachreel suggest-cuts` proposes removals for quiet, still intervals before, after, or between confirmed actions. Save the suggestions as JSON, preview the cut you want, then accept it and update the video. Replace `head` with an ID from your suggestions file.

```bash
reachreel suggest-cuts output/my-job --format json > cut-suggestions.json
reachreel edit output/my-job --cut-suggestions-path cut-suggestions.json --accept-cuts head --preview-only
reachreel edit output/my-job --cut-suggestions-path cut-suggestions.json --accept-cuts head --update-video
```

To watch the original span and the proposed join before accepting, export the comparison clips using the same suggestions file and ID.

```bash
reachreel evidence output/my-job --mode cut --cut-suggestions-path cut-suggestions.json --cut-id head --format json
```

For a new video, `reachreel analyze input.mp4 --workspace output --suggest-cuts --format json` includes suggestions in the analysis result. Use the returned `workdir` in place of `output/my-job` in the commands above.

Play both comparison clips before accepting a suggestion. They include the original audio so you can check that the proposed join keeps the action and sound you want. Repeat `--accept-cuts` with a different ID to select another cut from the same suggestions file. If the preview reports a narration timing conflict, regenerate or import the affected voiceover and preview again. Generate fresh suggestions after modifying the script or cuts, or after accepting a suggestion.

After rendering an accepted edit, export the actual picture and mix around its joins and trimmed edges:

```bash
reachreel evidence output/my-job --mode rendered_cuts --format json
```

Play the excerpts listed in the report to check the joins in the finished video. Run `reachreel check-video output/my-job` to check the complete render. [Cut suggestion and evidence fields](VIDEO_ANALYSIS_AND_CUTTING.md#cut-evidence-fields)

Use `reachreel make output/my-job --subtitle-size 52 --background-music-volume 0.14` to adjust the subtitle layout and background music for the whole video.

<a name="import-edits"></a>

### 10.8 Import subtitles, audio, or an editing timeline

`reachreel import` saves files edited elsewhere to a job. Add `--update-video` to use the imported changes in the finished video. Here is how to import a corrected SRT file and update the video. Changing `--subtitle-preset` keeps the imported SRT text. A full narration import also satisfies any pending voiceover for the current script.

```bash
reachreel import output/my-job --subtitles-path edited.srt --update-video
```

To bring back an edited timeline, export it from the editing software as `.xml` (Premiere Pro or DaVinci Resolve) or `.fcpxml` (Final Cut Pro). Preview what will be imported first.

```bash
reachreel import output/my-job --timeline-path edited.fcpxml --preview-only
reachreel import output/my-job --timeline-path edited.fcpxml --update-video
```

Timeline imports extract hard cuts from the primary video track into `cuts.json`, map moved or deleted segment clips back to `start_override` and `enabled` in `script.json`, and warn explicitly when unsupported NLE transitions or speed ramps are detected.

#### Replace narration audio

Use `--narration-audio-path` for a full recording or `--segment-audio ID=FILE` for one segment. Find the segment ID in `script.md` or `script.json`. Repeat `--segment-audio` to replace several segments.

```bash
reachreel import output/my-job --narration-audio-path voiceover.wav --update-video
reachreel import output/my-job --segment-audio "3=recordings/line 3.wav" --update-video
```

#### Reuse a cut list from the same source video

Use `--cut-list-path` with a copy of a ReachReel `cuts.json` file. It lists the parts of the original video to keep. Preview the import first, then save it to the job and update the video.

```bash
reachreel import output/my-job --cut-list-path saved-cuts.json --preview-only
reachreel import output/my-job --cut-list-path saved-cuts.json --update-video
```

#### Import a script or background music

```bash
reachreel import output/my-job --script-path script.md --update-video
reachreel import output/my-job --background-music-path new-bgm.mp3 --update-video
```

<a name="open-studio"></a>

### 10.9 Make a video in Studio

**macOS test build.** Open the DMG on an Apple Silicon Mac running macOS 14 or later. Drag ReachReel to Applications and open it. If Ollama is missing, use **Open or download Ollama** and open the installed app. Return to Studio and select **Check again**. Download missing models, or switch to the lightweight profile first. Select **Use system voice** to avoid downloading a separate voice model. Choose **Choose video** to begin. To work without Ollama, select **Join clips only**, choose videos, confirm the scan and review the order before exporting.

Keep the desktop app open while it works. If the model leaves the script empty, choose **Write narration**, enter a line and save it. Choose **Continue production** to create speech and captions. Use **Save a copy** to choose a destination.

**Browser version.** After installation, start the local service and leave Terminal open.

```bash
reachreel studio --open
```

1. If a project is open, choose **New** in AI Create or **Single** in the editor. Drop one video onto the composer or click **Choose video**. Studio accepts MP4, MOV, M4V, MKV and WebM up to 8 GiB. Allow space for a copy of the source, working files and the finished video.
2. Leave the brief blank to write from the footage. For more direction, try “Describe the scenery along the way in a relaxed tone.” Keep the configured language or open **Options** in AI Create and use **Language and voice** to choose Chinese or English for the video. An explicit language set by `--config` or the environment takes precedence. Changing the interface language does not change the video.
3. Choose **Generate video** for automatic production. To check the script first, select **Review the script before voiceover** and choose **Write narration**. Select a line below the video, click **Ask AI to edit**, then add your request and send it. To proceed without changes, click **Confirm and generate video** in the AI panel.
4. Follow progress and checks in the AI panel. Play the MP4, click **Show in folder** on macOS or **Save a copy**. For a warning or failed check, click **View report**.

During production, type one change and choose **Send when done**. Keep this project and tab open. You can unqueue the request. Studio sends it to local Ollama after this run succeeds and keeps the draft on failure. By default, review the suggestion and confirm to update the video.

For videos of a minute or longer, specify the number of passages, audience, sequence and exclusions together. Try “Explain the pendulum experiment to beginners in five passages. Introduce the apparatus, describe the observations and end on the formula. Do not guess measurements.” Studio plans up to 16 passages and may use fewer if evidence or time is limited.

For a first narration of a video lasting at least ten minutes, search Settings for **Long video overview** or ask “Enable long video overview” in the settings conversation. Review and save, then import the video. Travel styles retain their own analysis. For accurate action timing, turn overview off and analyze again. Check instrument readings, units and foreign captions in teaching footage.

Once the video is ready, try “Shorten the opening, set subtitles to 56 pixels, lower original audio to 20% and render again.” Review the combined changes and steps before applying them. Or ask “Use the saved narration to regenerate voiceover through final output and QA.” Enable **Automatically apply chat edits and run production steps in this project** to reduce confirmations. Use **Save a copy** first to keep the previous version. Review suggestions when manual changes are pending. Switching projects or reloading clears the option.

While Studio analyzes the picture, the monitor follows the current scene's keyframe. Choose another scene or open Source preview to pause following. Select **Back to live** to follow the current scene again. If the live connection stalls, Studio reloads the latest progress automatically.

After import, closing the tab leaves the job running while the service stays open. After cancellation or interruption, reopen the project from the list and choose **Continue production**. Check the error details first if a stage failed. Each import creates a separate project under the workspace (default `~/reach-workspace/reachreel/output/`). Keep its `source/` copy for future edits.

#### Desktop preview and layout

**AI Create** opens by default. Start with your idea in the center. Press Enter to choose a video, then Enter again to start a single video. Shift+Enter adds a line. **Add** also accepts multiple videos or a folder. The preview appears on the right after selection. During review, select a line below the preview to edit with AI. After production, open **Narration** to see these lines. Choose **Projects** on the left to search previous work by filename, project ID or status.

- **Switch tasks.** Choose **New** or **More → Batch** in AI Create. The editor uses **Single** and **Batch**. Each keeps its videos, brief, language, voice and review choice separately. Click **Back to project** at the top to resume editing and chat. Save edits before reloading. Reloading clears unsubmitted drafts and selections.
- **Change the voice.** In AI Create, open **More → Voices** to browse local profiles or create one from an authorized recording. Choose a profile before importing. It applies only to the videos you are about to import. Existing projects keep their narration.
- **Check this computer.** In AI Create, open **More → System** and address unmet requirements first. Follow the hints, then click **Check again**.

Choose **Editing workspace** at the top for a familiar editing layout. With a project open, switch between **Media** and **Adjust** on the left, preview in the center and select a narration segment on the timeline below. Click **Ask AI to edit** or adjust the narration, subtitles and mix yourself. Save manual edits before asking AI to change the same field. Switching modes pauses playback and keeps your position, selection, conversation, suggestions and drafts. The browser remembers your mode for this Studio address.

Use Studio on the computer running the service. It listens on `127.0.0.1` by default. Preview your selection, then switch between **Source Video** and **Final Output** after production. If the browser cannot play a codec, you can still try production. During import or in **AI Create**, open the media panel. The **Layout** menu offers **Auto**, **Side by side** and **Stacked**. Side by side places the media browser beside the preview. Stacked puts it below. Auto stacks them for landscape footage in narrower windows. AI Create keeps the conversation beside the preview. The editor keeps AI on the right. The browser remembers your choice.

#### Scan a folder and make several videos

1. Open **More → Batch** in AI Create or **Batch** in the editor and choose **Scan folder** or **Select videos**. The browser lists supported videos in the folder and its subfolders, skipping hidden files and files outside the size limit.
2. Click file names to preview, select clips and set the brief, language, voice and review preference before import. Each project keeps a local copy. Keep the tab open during import. Stopping import leaves accepted projects in the queue.
3. **Produce directly** with **Generate videos**. With review enabled, choose **Write scripts** and approve the scripts individually.
4. **Analyze first** with **Analyze only**. Each video pauses before writing. Open **Batch results** for thumbnails, duration, scene counts and partial scene summaries. Search by name or summary. Changing the query clears your selections. Select analyzed clips and choose **Produce selected**. Writing starts with the original settings and review preference.
5. Click a status to open a project, check progress, cancel, review, chat with AI or save the MP4. After a reload, use **Batch** → **Past batches** to reopen imported projects. Select any unsubmitted files again.

Batch produces one video per clip. Open **Library** for duplicate grouping, theme selection or joining.

#### Select and join footage in Library

1. In AI Create, open **Add → Library** or **More → Library**. Select **Choose folder** or **Choose videos** and review the list. Confirming the scan copies every listed video to the local workspace. Allow room for copies, projects and renders. Keep the tab open during import. To index originals in place, use `scan`, `pick` and `run`.
2. Ask “Analyze this folder, pick three distinct landscape beach clips, join them into one compilation and let me review the script.” Check the proposed controls, then click **Confirm scan**. Content, quality and duplicates are analyzed by default. **Quick scan** checks quality and duplicates without a vision model. You can choose settings manually when chat is unavailable.
3. A regular scan opens the full library with no clips selected. Click a thumbnail to preview it. Check the clip or click **Add to selection** in the preview. Click again to remove it. The strip below shows the selection, order and total duration. Drag thumbnails to reorder clips or replace a selected take with a similar one.
4. Ask AI to pick clips or choose **Smart selection**. Review the match count and reasons on selected cards. Theme matching uses titles, filenames and semantic tags. **More filters** includes an optional limit for smart selection. Running it again replaces the picks, order and trims. Use **Undo edit** to restore them. **One video per clip** creates separate projects. **Join continuous takes** groups by capture time, orientation and shared subject. Clips without enough evidence remain independent. Choose **One compilation in order** to guarantee a single output.
5. Open **Narration direction** to choose a voice and brief. Review clip numbers, groups, order, estimated duration and output count. Click **Confirm and produce**. With script review enabled, each project pauses after writing. Open a project under **Latest production** to continue, review or save the MP4. **Stop this run** keeps completed work.
6. Use **Open a saved library** to recover the index and latest jobs. Unsubmitted selections, order and chat stay in this page only. **Rescan** reads workspace copies. Choose the folder again for new videos. Reselect a failed group before preparation completes, or open an existing project to resume.

Click a thumbnail in the bottom strip to preview a pick. Drag its left or right handle to trim. To remove a section, choose **Cut out a section**, mark the start and end in the preview, then choose **Remove section**. Both sides become separate clips in one compilation. Drag them independently. **Undo edit** reverses one change at a time in this tab.

Pause the preview at each boundary and select **Start here** and **End here**. You can also enter exact times. Select **Keep this range** and check the estimated duration. **Import selection JSON** reads a file from pick after scanning the same footage. Fingerprints and ranges must match uniquely.

Choose one compilation and select **Join with original audio only**, or ask AI to join the current selection without narration. Confirm and download the MP4 from Library or the project.

#### Clone and fine-tune a voice

Open **Language and voice**. Choose a saved **Narrator** or click **Clone voice**. Select 5–18 seconds of clear speech in a browser-readable recording up to 24 MiB. Listen and confirm your permission. Name the profile, select IndexTTS or Qwen3 Base, set the recording language, speed and pitch. Qwen3 requires the exact transcript. Choose **Save and select** to create the local profile. Existing names cannot be overwritten. Narration requires the corresponding speech model.

During review or after production, in **AI Create**, expand **Narration** and choose **Fine-tune voice**, select a line, adjust speed, gain or voice instructions, then save and audition it. Support for voice instructions depends on the engine.

#### Preview plans, choose models and manage local settings

Open **Settings** on the left, even before creating a project. Ask AI to “Set default quality to balanced,” “Show cache usage” or “Show the inputs for make.” You can also select a tab manually. Chat opens a panel or fills a draft for review.

| Task | What to do |
|---|---|
| Preview production | Select a video in Single or check several files in Batch. Open **Settings → Production plan → Preview plan**. Preview analysis only or select a saved project to see what would rerun. New files are temporarily copied to the local service one at a time, then removed. Preview creates no project and runs no production model. Preview join groups in Library. |
| Adjust machine defaults | In **Global settings**, search by name or key and review the effective value, source and file location. Edit several fields, then choose **Review changes** to confirm. Drafts last only on this page. Use **Remove override** to clear a file setting. Create a starter file if none exists. |
| Choose a model | In **Models**, choose vision or writing and chat, select an installed Ollama model and save. To download, enter its name and confirm the network and storage requirements. Select it separately after download. Voice engines, speech and recognition identifiers can be adjusted manually. |
| Review cache | Check shared vision and voiceover paths, file counts and sizes. Verify the location and size before permanent removal. Only recognized shared files are removed. Project and unrelated files stay intact. The next run may take longer. |
| Check advanced inputs | In **Inspect**, find a public command, expand the schemas, edit the JSON example and choose **Validate without running**. Passing preflight does not guarantee that local files or models are available. |
| YouTube captions | After voiceover and mixing, ask for “Separate English and Japanese YouTube captions” or open **Production tools → YouTube captions**. Confirm `en, ja` and download the MP4, original SRT and both translations. Reuse current captions by default. Regeneration overwrites manual edits. Enter up to eight targets or leave blank to skip translation. Use Render to change the subtitle mode alone. |
| Export translated subtitles | Generate captions first. Ask the project assistant to “Translate the captions into Japanese” or choose **Production tools → Translate captions** and enter a language tag such as `ja`. Run the step and click the file to download a separate SRT. Original captions and timings stay intact. Repeating the same language replaces its translation. Translate again when the source changes. |

Saving and cache cleanup require an idle queue. When Studio starts without an explicit configuration, existing projects retain saved production settings. Paths, service addresses and environment overrides are read-only in the panel. On macOS, use **Open in text editor** to edit the bound file. Reopen settings after external edits and restart Studio for startup options. Model downloads require network access. Ollama may retain partial files after cancellation.

#### Run one step, check the result and prepare a post

Open one project, including a project from a batch. Ask AI to “Regenerate captions using segment timing” or “Prepare titles, a description and a cover.” Review the options in the left **Produce** panel and click **Run this step only**. Both layouts also offer **Production tools** in the header. Save any manual edits first. Other projects stay unchanged.

In Library, select a thumbnail to preview it above the grid while picking clips. Closing the preview preserves your selection.

- **Production.** Analysis includes probing and profiling. Writing accepts a brief, replaces the script and may refresh analysis. Choose a voice profile and speed for voiceover. Segment timing replaces captions without speech recognition. Mix, render and QA also run independently. Return to the project to continue the remaining stages.
- **Fine adjustments.** Try “Set the height to 720 pixels and the frame rate to 25.” Or adjust line length, outline and margins, source ducking, music fades, loudness and quality manually. Render after saving to update the video.
- **Voices.** Ask for “A calm, relaxed guide voice” or open **Voices → Design a voice**. Design requires local Qwen3 VoiceDesign. Enter a name, optional sample text, narration model, speed and pitch. Open **Listen and manage** to audition a saved reference. Choose **Pin for comparison**, then open another profile. Choose the profile in Voiceover when you return to the project. To permanently remove a local profile and reference, retype the exact name. Select a replacement before redoing narration in projects that use it.
- **Review cuts.** Generate suggestions and compare a section before and after the proposed cut. Select and confirm the cuts to apply. You can undo edits. The original stays intact. Request fresh suggestions if the source, analysis, cuts or script change.
- **Delivery.** Review individual QA results. Strict mode treats warnings as failures. Download recorded sources and license information from **Music credits**. **Prepare post** generates titles, a description and a cover locally. Choose a title, edit the text, then download the text and cover separately. Manual edits apply only to the downloaded file. Studio does not publish.

#### Edit by talking to ReachReel

At import, describe the video in up to 500 characters, for example “This was a weekend trip. Tell the story in the first person and keep it light.” Studio saves this guidance with the project for script writing.

Send messages to **ReachReel AI** whenever the project is idle, including just after analysis. You can draft the next request while a job runs and send it when the job stops. Ask a question like “Which sentence could I cut from the opening?” or request a change.

- “Make the first line sound like a conversation with a friend.” After reading the suggestion, try “Even shorter.”
- “Set the subtitle size to 62 pixels and the original sound to 10%.” You can also ask to move subtitles up or lower the music.

Compare **Current** and **Proposed** for each change. Choose **Save changes** to keep editing, **Apply and generate video** to save and update the video, or **Discard suggestion** to keep the original. Request narration and settings in separate messages. A suggestion can change several controls or rewrite up to 20 lines. Disabled lines and lines with recorded audio are excluded.

Chat requires local Ollama and the writing model. Before saving, try “Four pixels larger” and check both size and volume. Failed follow-ups keep the last preview. Choose **Previous version** to go back up to five revisions without changing the saved project. Switching projects remembers recent messages in this tab and drops unconfirmed proposals. Reloading clears chat. Each message can contain up to 1,000 characters. Use **Adjust** for precise control, if the model is unavailable or if editable narration exceeds 16,000 characters.

Open **Settings** from the left navigation. Ask about settings, models and cache in the right sidebar, where Tasks stays available. Close Settings to return to the previous workspace.

Choose Simplified Chinese or English under **Settings → User preferences → System language**. The change applies immediately and is remembered in this browser. Set the content language in the project or importer.

Select a narration segment to open its controls. Click the preview caption or **Subtitles** to edit text and size. For evidence images, choose a source scene under **Production tools → Scene evidence**, confirm and download the ZIP.

#### Getting started and resuming tasks

In an empty workspace choose **Choose a video and review narration first**. Add a brief, generate narration and approve it when ready. Reopen **Quick start** at any time.

**Tasks.** In AI Create, follow the current step in the conversation. Select **Tasks** on the left for the full queue. In the editing workspace, select **Tasks** in the right sidebar. Click a heading to collapse or expand it. Use the icon at its right to maximize or restore. Drag the left edge for width or the horizontal divider for height. Double-click a divider to reset it, or focus it and use the arrow keys. The browser remembers your layout.

**Select from batch results.** Ask “Select two videos with Niagara in the filename.” Check the count, choose **Select matches**, adjust the selection and confirm production. Only analyzed projects match by filename, current relative path or scene summary. Use Library for quality filters, duplicate detection or compilation.

1. Ask the project assistant “Show failed jobs” or open **Tasks**. Search by filename to see the current step, elapsed time and queue position. Choose **Open** to inspect a project. Select analyzed footage or approve a draft before continuing.
2. Read the details of a failure. For model issues choose **Check setup**. If speech recognition fails, **Use segment timing** aligns captions with narration segments.
3. Select stopped jobs and choose **Resume selected**. Check filenames and stopping points before confirming. Analysis-only jobs still stop before writing. Review jobs pause before voiceover. An error on one item leaves others queued. For a standalone tool, reopen its project and check the options before retrying.

**No narration** can mean the draft failed the evidence check or the plan called for silence. Choose **Rewrite narration**, review the brief and run the writing step. Leave the brief blank to reuse the current one. New context may restart analysis. You can also choose **Import script** to preview and import a matching `script.json`, or **Continue without narration**. After rewriting a finished video, continue production to update the output and QA.

#### Editing an existing job

Studio saves only the subtitle or mix fields you changed. Other forms keep their drafts. If someone changed the same field, copy your edits before refreshing the job and reapplying them. A subtitle bottom margin of 0 and zero audio levels are valid. Enter a number in every numeric field. If another process is updating the job, wait for it to finish before saving or checking the video. If Studio reports that a change was saved but the refresh failed, reload the job before making another edit.

Cancel also works while a stage is starting. Wait for the canceled state before running the job again. Completed stages remain on disk.

Run `reachreel studio --open` to open your jobs in a browser. If the panel asks for a session token, copy it from Terminal. Studio listens on `127.0.0.1` by default.

```bash
reachreel studio --open
reachreel studio output/my-job --open
```

The browser panel shares the exact same `Pipeline` methods and work directory files as the CLI, providing:
- Final output / source video playback toggle with live subtitle overlay preview;
- Open **Media** in the editing workspace or **Projects** in AI Create. **Import video** opens a new single-video preview. **Import edits** opens the current project’s file picker. Select the type and file, then check **Preview validation** before importing.
- Use **Fit**, **−** and **+** to change the time scale. **Video clips** shows the kept ranges. Split or delete them to update `cuts.json`. Click **Analysis** thumbnails to seek within the footage. Drag narration to lock its start time (`start_override`);
- Inspector tabs for per-segment text/voice/speed/instruction/gain editing, instant single-segment audition and custom audio upload, SRT cue & global style editing, mix sliders, file/NLE XML import (with dry-run preview), and NLE bundle export;
- One-click undo (`.history/`) and minimal downstream stage rerun with live SSE logs and QA results.

Studio shows the current stage and its progress during a rerun. For example, **Voiceover · 3 / 12** means three segments have been processed. When the total is unknown, only the completed count appears. After a connection drop, the panel resumes from its last event. Wait for the final status and check the QA report even if the counter has reached the total.

Automatic reconnection keeps unsaved edits and refreshes the preview when the finished video changes. Save edits before switching jobs or refreshing manually. Batch reruns use each job’s saved mix and subtitle settings unless you explicitly override them. Studio hides outdated or inconsistent QA reports until you run the check again. Fields set explicitly with `--config` appear read-only in Studio. To edit them here, remove those entries from the configuration file and reload the job. Dragging another segment leaves your draft on its original segment. If a job fails to load, the editor stays on the previous job.

---

## 11. Pre-publish checklist

<a name="prepare-post"></a>

### Prepare a cover, titles, and description

Use `reachreel prepare-post` once ReachReel has analyzed the footage. It saves a cover, suggested titles, and a draft description locally. Add `--prepare-post` to `make` to generate these files while making a new video.

```bash
reachreel prepare-post output/my-job
reachreel prepare-post output/my-job --content-language en --format json
reachreel make video.mp4 --workspace output --prepare-post
```

The package lives under `publish/<draft-id>/` inside the work directory. `cover.jpg` is a still sampled from the source ranges kept by the saved cuts, or from the full source if there are no cuts. ReachReel ranks sample frames for sharpness and exposure, then uses saved scene evidence to pick one that represents the subject of the draft. `metadata.json` records the cover's source timestamp and scene ID when available. It also includes two or three title options and an editable description drafted from the saved scene evidence and `--video-context` using the configured Ollama text model. Review the copy and cover before publishing.

`prepare-post` uses the saved analysis and can run before rendering. Each successful invocation creates a new draft and records its paths and source, analysis, and cut fingerprints in `manifest.json` under `publishing_package`. Generate a new draft after changing the cuts. The command prints the metadata path, and `--format json` reports both file paths. For `make --prepare-post --format json`, those paths appear under `publishing_package`.

### Check the finished video before publishing

```bash
reachreel check-video output/my-job --fail-on-warning
```

For cuts kept in source order with source frame timing preserved, look for `cut_frame_timing` in `qa.json`. It reports the first and last frame times and frame counts for every kept clip. Strict QA fails on a timing mismatch or an unreadable video frame clock.

When timing passes, `cut_frame_content` compares each kept clip's first, middle, and last pictures with the corresponding source frames. Use a mismatch's source and output timestamps to inspect the cut and rerender it. Localized overlays are tolerated. A failed comparison or unavailable images fail strict QA.

For an edit with joins and only original sound, `cut_audio_alignment` compares short audio windows around each join. The report shows the clip, its side of the join, and the measured offset. A positive offset means the sound is late. Strict QA fails if a measured offset exceeds 15 milliseconds in either direction or if none of the windows can be matched reliably. When all sampled windows are quiet in both the source and the output, QA reports the quiet windows without assigning an offset.

If a cut touches a saved evidence timestamp, ReachReel checks the actual source frame before deciding whether the citation survives. For an existing edit with enabled cited narration, `narration_cut_evidence` reports the affected segments and source intervals. If it fails, adjust the cut or the narration and run `reachreel make` again.

For a line with timed evidence, automatic placement follows the cited occurrence. Check `narration_evidence_timing` for the eligible output windows and for lines that start outside those windows or run past the edit. A start locked with `edit --segment-start` is preserved.

Then confirm by hand:

- [ ] `script.json` contains no invented place names, people, or numbers;
- [ ] the narration has no obvious meta-commentary such as “in the frame” or “in the shot”;
- [ ] subtitles stay inside the safe area and are not cropped;
- [ ] subtitle line breaks are natural, with no half sentence pushed into the next segment;
- [ ] the narration does not drown out important information in the ambient audio;
- [ ] the BGM does not compete with the voice, and the ending is not cut off abruptly;
- [ ] the final video has no excessively long black frames or silence at the start or end;
- [ ] for portrait video, check subtitle placement on a phone;
- [ ] BGM licensing has been confirmed.

---

## 12. FAQ

### 12.1 `ffmpeg has no 'subtitles' filter`

```bash
brew install ffmpeg-full
```

Or specify the path:

```bash
export FFMPEG_FULL=/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg
```

### 12.2 `No module named 'misaki'`

```bash
pip install "misaki[zh]"
```

### 12.3 Ollama connection fails

```bash
ollama serve
curl http://localhost:11434/api/tags
```

Make sure the model names match `--vision-model` / `--llm-model`.

### 12.4 The frame analysis is slow / out of memory

```bash
reachreel make video.mp4 --vision-workers 1 --vision-frames 2
```

Or switch to the 4B model.

### 12.5 Narration is too long / too short

- Too long: `--narration-amount 0.45`, or edit `script.json` and delete sentences;
- Too short: `--narration-amount 0.75`;
- Speech is too fast: lower `--max-speedup`, or shorten the script.

### 12.6 Subtitles are too large / too small / overflow the frame

```bash
# Portrait 1080x1920
reachreel make video.mp4 --subtitle-size 56 --subtitle-chars-per-line 14

# Landscape 1920x1080
reachreel make video.mp4 --subtitle-size 46 --subtitle-chars-per-line 18
```

`--subtitle-size` sets the subtitle size in output pixels. For portrait video, start at 52–64 pixels. For landscape video, try 42–52 pixels. Choose a platform preset or set the margins directly to leave room for player controls.

```bash
reachreel render output/my-job --subtitle-preset douyin
reachreel render output/my-job --subtitle-margin-bottom 220 --subtitle-margin-left 60 --subtitle-margin-right 60
```

If the job already uses a preset, it takes priority over explicit margins. [Subtitle settings](CONFIGURATION.md#subtitle-look)

QA's `subtitle_overflow_pixels` renders the actual `subtitles.ass` used by hard subtitles (falling back to the SRT for old work directories) and measures the left/right/bottom margins with pixel bounding boxes. For a narrow video rendered before automatic wrapping, run `reachreel render "/path/to/job"` and then run `check-video` again. If the new render still reports overflow, reduce the font size or characters per line, or adjust the safe margins.

### 12.7 Subtitles contain typos

By default subtitle text comes from the script, not ASR, so there are usually no typos. If you switch to:

```toml
subtitle_text = "asr"
```

the text will be Whisper's transcription directly, which may contain homophone errors; change it back to `script` to fix that.

### 12.8 The video is portrait, but the output is landscape

Check whether the source video has rotation metadata:

```bash
ffprobe -v error -select_streams v:0 -show_entries stream=width,height:stream_side_data=rotation -of json video.mp4
```

The program outputs the frame as auto-rotated by FFmpeg. For portrait video, use `--height 1920`.

### 12.9 No audio track

It still runs; the program skips ambient audio and mixes only narration + BGM. `doctor` / `manifest` will show `has_audio=false`.

### 12.10 The cache is not reused on rerun

Confirm that:

- you passed the original job directory;
- you did not add `--rebuild`;
- the script/models/voice did not change (a change triggers a new TTS or analysis run).

### 12.11 QA reports a `peak_ceiling` warning

This means the final video's true peak is slightly above the target ceiling (default `-1.5 dBTP`). You can:

```toml
peak_ceiling = -2.0
```

Then rerun `mix` + `render`. For personal publishing, -1.0 dBTP is usually acceptable too, but leaving a little headroom before platform transcoding is safer.

### 12.12 QA reports `freeze_frames`

QA compares motion in the same time range of the source video: if the source is itself a static long take, it is classified as a "static long take" and skipped, so there is no more false positive. Only a genuine freeze (the source has motion, the final video does not) produces a warning/failure.

If you still want to adjust the thresholds:

```toml
[qa]
freeze_noise = 0.0005     # lower is stricter
freeze_min_seconds = 3.0  # how long a still must last before detection starts
freeze_fail_seconds = 8.0 # how long before it becomes a failure
```

---

## 13. Copyright and privacy

- Video, audio, subtitles, and models are all processed on your machine; the only network access is Hugging Face when downloading models.
- Ollama listens only on local `11434` by default; do not expose it to the public internet.
- Use CC0 or clearly commercial-use-licensed tracks for BGM; see [BGM](BGM.md) for formats, selection, and licensing notes.
- Code is Apache-2.0 licensed; third-party models and BGM follow their own licenses.
