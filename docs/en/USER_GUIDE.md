**English** | [简体中文](../zh-CN/USER_GUIDE.md)

# ReachReel User Guide

This is the complete user-facing operating manual. For development and architecture notes see [DEVELOPMENT.md](DEVELOPMENT.md); for every configuration key see [CONFIGURATION.md](CONFIGURATION.md).

---

## 1. What it does

Give it a local video and it automatically:

1. splits the video into scenes and extracts keyframes for each scene;
2. uses a local VLM (`qwen3-vl`) to look at the footage and describe location, people, actions, details, and mood;
3. uses a local LLM (`qwen3`) to write Chinese narration in chronological order;
4. uses local TTS (Kokoro-82M / MLX) to voice each segment;
5. anchors the narration to the corresponding scenes, speeding it up overall when necessary;
6. uses `mlx-whisper` to detect speech boundaries and generate SRT subtitles;
7. uses FFmpeg to mix BGM, ambient audio, and narration with sidechain ducking;
8. uses `ffmpeg-full` to burn the subtitles into the picture and outputs an H.264/AAC MP4.

Everything runs locally; no cloud API is required. The first run needs to download the Kokoro and Whisper models.

### What it is not for

- Word-by-word karaoke subtitles, bilingual subtitles, or subtitle translation;
- HDR / 10-bit / high-bitrate 4K masters;
- Smart vertical reframing (automatically cropping a landscape subject to 9:16);
- Multiple camera angles, transitions, animated text, or intro/outro templates;
- Batch queues, a web UI, or automatic publishing.

These are covered as future work in [ROADMAP.md](ROADMAP.md).

---

## 2. System requirements

| Item | Requirement |
|---|---|
| Machine | Apple Silicon Mac (M1 / M2 / M3 / M4) |
| OS | macOS 14+ (Sonoma or later) on Apple silicon; CI validates macOS 15 |
| Python | 3.11 – 3.12 (3.10 is unsupported because `mlx-audio` requires 3.11+; do not use 3.13, the Kokoro dependency chain is not fully compatible yet) |
| Memory | 16 GB works; 32 GB is more comfortable; 64 GB allows higher VLM concurrency |
| Disk | At least 10 GB free (models + intermediate files) |
| External tools | `ffmpeg`, `ffmpeg-full`, `ffprobe`, `ollama` |
| Network | Needed for the initial model download; offline afterwards |

Intel Macs are **not supported**. `mlx-audio` / `mlx-whisper` publish no x86_64 macOS wheels, and a Rosetta/x86 build of the same pipeline is both slower and lower quality (draft models, fewer frames, no Kokoro). `reachreel doctor` fails the `Platform` check on any host that is not macOS on Apple silicon; if you only want to check tool wiring on such a machine, expect that one `!!` row and ignore the rest of the report.

---

## 3. Installation

### 3.1 Install the system tools

```bash
brew install ffmpeg ffmpeg-full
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

In the project directory:

```bash
cd /path/to/reachreel
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .
```

If you use `uv`:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
```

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
reachreel run video.mp4 \
  --vlm-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b
```

### 3.4 Self-check

```bash
reachreel doctor
```

Once everything shows `OK`, you are ready to start. An empty BGM directory only shows `--` and does not affect the run.

---

## 4. Preparing your media

### 4.1 Video format

Common formats that FFmpeg can read are supported: `.mp4` `.mov` `.mkv` `.webm` `.m4v`, and so on.

Recommendations:

- Resolution: 1080p is the fastest; for 4K, downscale to 1080p on output.
- Frame rate: anything from 24–60 fps works; output keeps the source frame rate by default, and specifying 30 explicitly is recommended.
- Duration: the MVP works best with 1–10 minute clips; longer clips significantly increase VLM time.
- Audio track: ambient audio is preferred; the pipeline also runs without an audio track.
- Rotation: iPhone portrait videos carry rotation metadata. The program outputs the frame as auto-rotated by FFmpeg, and the logs/`manifest` record the display resolution.

### 4.2 Landscape / portrait

```bash
# 4K landscape -> 1080p30
reachreel run video.mp4 --height 1080 --fps 30

# Portrait -> 1080x1920
reachreel run video.mp4 --height 1920 --fps 30
```

`--height` sets the output height; the width is calculated automatically to preserve the aspect ratio.

### 4.3 Shooting tips

- Clear cuts or movement between scenes make it easier for the VLM to write something distinct.
- Continuous single-take footage is split into chunks according to `max_scene_seconds` (default 8s), and the narration may end up describing similar shots repeatedly.
- If the footage involves place names, relationships between people, or background context for the activity, put them in `--brief`; this significantly reduces fabrication.

---

## 5. Preparing BGM

`inputs/bgm/` is a local input directory, ignored by Git and created automatically on first run. No BGM is bundled. See [BGM](BGM.md) for details.

Put music in `inputs/bgm/`:

```text
inputs/bgm/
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
reachreel run video.mp4 --bgm inputs/bgm/calm-morning.mp3
```

To skip BGM:

```bash
reachreel run video.mp4 --no-bgm
```

Recommended sources: Pixabay Music, Free Music Archive (CC0), YouTube Audio Library, and CC0 audio from the Internet Archive. Verify the license of each track before publishing.

---

## 6. Your first full run

```bash
reachreel run /path/to/video.mp4 \
  --brief "拍摄于云南雨崩，清晨从雨崩村出发，途经冰湖" \
  --style "安静、克制，像独自徒步时的自言自语" \
  --voice zf_xiaoxiao \
  --density 0.5 \
  --height 1080 --fps 30
```

### Character-focused narration

- Use `--brief` to tell ReachReel **what it should know about the video**. Include the location, who the people are, and what they did or said. For a character-focused video, give concrete actions, recurring habits, or decisions that show the person's traits or expertise. ReachReel uses this context to analyze the footage and write the script.
- Use `--style` to tell ReachReel **how to narrate the video**. Specify the perspective, tone, and traits to highlight. For example, ask for third-person narration that shows the subject's expertise through their actions. A custom `--style` overrides `--style-preset`.

This example shows a barista's attention to detail through how he adjusts an espresso shot. `--review-script` stops after writing the script so you can check `output/barista/script.md` before voiceover.

```bash
reachreel run video.mp4 --out output/barista --content-language en --review-script \
  --brief 'The subject is Ajie, a barista. The first shot ran faster than expected. He checked the timer, set the grinder one step finer, and pulled another shot with the same amount of coffee.' \
  --style 'Use a conversational third-person voice. Show how methodically Ajie works by describing the change he makes to the grind and what he keeps the same.'
```

The narration could read, “The first shot ran fast. Ajie checked the timer and set the grinder one step finer. For the next shot, he kept the amount of coffee the same.”

### What happens during the run

1. `Probe video`: ffprobe reads duration, resolution, frame rate, and audio tracks.
2. `Detect scenes`: FFmpeg scene scores find hard cuts; long takes are split into chunks and fragmented shots are merged.
3. `Extract keyframes`: 1–3 frames per scene, 768 px on the long edge.
4. `VLM analysis`: Ollama is called scene by scene and returns structured visual descriptions.
5. `Write script`: the local LLM reads the scene table and writes JSON narration segments.
6. `Voiceover`: Kokoro synthesizes each segment and caches it in `tts/`.
7. `Narration placement`: narration is anchored to scene starts; when it runs long, atempo speeds it up overall.
8. `Subtitles`: Whisper detects speech boundaries; script text + timestamps produce the SRT.
9. `Mix`: sidechain ducking for BGM / ambient / narration, with loudness normalized to -14 LUFS.
10. `Render`: burn subtitles, H.264, AAC, faststart.

### Time estimates

Measured on an M4 Pro / 64 GB with `qwen3-vl:8b` and 2 workers:

| Footage | Scenes | VLM | Script | TTS | Subtitles | Render | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| 82s portrait 1080p | 12 | ~3 min | ~10s | ~5s | ~5s | ~30s | ~4 min |
| 93s landscape 4K | 12 | ~4 min | ~10s | ~5s | ~5s | ~50s | ~5 min |

Add model download time for the first run.

---

## 7. Command reference

### 7.1 `reachreel run`

Runs the full pipeline.

```bash
reachreel run VIDEO [options]
```

| Option | Default | Description |
|---|---|---|
| `VIDEO` | Required | Input video path |
| `--out DIR` | Auto | Use this exact work directory |
| `--work-root DIR` | Configured root or `output` | Create a named job directory under this root |
| `-y`, `--yes` | Off | Skip confirmation for the default output directory |
| `--config FILE` | None | TOML configuration file |
| `--bgm FILE` | Random | Specific BGM file |
| `--bgm-dir DIR` | `inputs/bgm` | BGM directory |
| `--bgm-fade N` | `2.0` | Fade the BGM out over the final N seconds |
| `--no-bgm` | Off | Do not mix BGM |
| `--voice NAME` | Follows language | Built-in voice (`zf_xiaoxiao`, `af_heart`, `Serena`, `Ryan`, ...); audition with `reachreel voices --preview <name>` |
| `--tts ENGINE` | `kokoro` | `kokoro`, `qwen3`, or `say` (for debugging) |
| `--tts-language TAG` | Follows content language | Voiceover language as a BCP 47 tag (`zh-CN`, `en-US`, `en-GB`); the voice must match it |
| `--vlm-model NAME` | `qwen3-vl:8b-instruct` | Visual understanding model |
| `--llm-model NAME` | `qwen3:30b-instruct` | Script-writing model |
| `--whisper-model NAME` | `mlx-community/whisper-large-v3-turbo` | Subtitle model |
| `--vlm-workers N` | `2` | VLM concurrency |
| `--vlm-frames N` | `3` | Frames extracted per scene |
| `--vlm-dedup X` | `4.0` | Drop frames whose difference from the previous kept frame is below `X` (`0` disables deduplication) |
| `--scene-threshold X` | `0.32` | Scene cut threshold; lower is more sensitive |
| `--style TEXT` | Built-in | How to narrate the video, including perspective, tone, and focus |
| `--brief TEXT` | Empty | What to know about the video, including location, people, and what they did or said |
| `--package` | Off | Prepare a cover, title options, and a description after the selected stages |
| `--density X` | `0.62` | Narration density 0.2–1.0; lower leaves more breathing room |
| `--max-speedup X` | `1.32` | Maximum speedup allowed when narration runs too long |
| `--asr MODE` | `mlx-whisper` | `mlx-whisper` or `none` (use the TTS timeline) |
| `--height N` | Source resolution | Output height |
| `--fps N` | Source frame rate | Output frame rate |
| `--subtitle-size N` | `48` | Subtitle font size (output pixels) |
| `--subtitle-chars N` | Follows language (`18` zh / `42` en) | Maximum characters per line |
| `--subtitle-preset NAME` | Empty | `douyin` / `reels` / `shorts` / `landscape` safe-area preset; overrides the margins |
| `--subtitle-render MODE` | `outline` | `outline`: white text + black stroke + soft shadow; `box`: translucent black box (older look, hides more video); `none`: plain white text |
| `--subtitle-outline X` | `0` | Stroke width in output pixels (`outline` mode); `0` = auto (about 6% of the font size) |
| `--subtitle-box-padding X` | `0` | Text padding in output pixels (`box` mode); `0` = auto (about 6.7 px at 1920 height) |
| `--subtitle-margin-v N` | `36` | Bottom safe margin (output pixels) |
| `--subtitle-margin-left N` | `50` | Left safe margin (output pixels) |
| `--subtitle-margin-right N` | `50` | Right safe margin (output pixels) |
| `--no-burn` | Off | Do not burn hard subtitles; use a soft subtitle track instead |
| `--no-qa` | Off | Skip the QA gate |
| `--qa-strict` | Off | Return non-zero even when QA only reports warnings |
| `--only STAGES` | All | Run only the specified stages, comma-separated, e.g. `vlm,script` |
| `--dry-run` | Off | Only print the stages that would run and their cache status; do not call models or write files |
| `--review-script` | Off | Stop after the script stage and write `script.md` for review |
| `--json` | Off | Print a machine-readable JSON plan (`--dry-run`) or execution summary (including `workdir`, artifacts, QA report, and `next_command`) to stdout |
| `--force` | Off | Regenerate the selected stages and bypass work directory and shared cache reads |
| `--no-resume` | Off | Do not reuse scenes/script, but keep the VLM/TTS cache |
| `--verbose` | Off | Debug logging |
| `-q`, `--quiet` | Off | Hide routine progress logs and keep warnings, errors, and results |

> Global options: `--lang en|zh-CN` switches the CLI language; `--content-language zh|en` switches narration/subtitle language. They are independent. `--cache-dir DIR` and `--no-cache` control the shared cache.

`run` and `analyze` accept either `--out DIR` or `--work-root DIR`. When neither flag nor an explicit `work_root` is set, the CLI uses `<CWD>/output/<video_stem>_<YYYYMMDD_HHMMSS>`. In a terminal it shows both paths and asks for confirmation. The default answer is no when the output is inside the input video's directory. `--yes` skips the prompt. Pipes, CI, `--json`, and `run --dry-run` proceed without a prompt. `--quiet` and `--verbose` are mutually exclusive.

For scripts written before this change, replace root-scoped `--out DIR` with `--work-root DIR`. Replace `--workdir DIR` with `--out DIR` to keep using the same exact directory. `--workdir` remains a deprecated alias.

Common patterns:

```bash
# First confirm which stages would run
reachreel run video.mp4 --out output/xxx --only vlm,script --dry-run

# Redo VLM + script only, without re-voicing
reachreel run video.mp4 --out output/xxx --only vlm,script

# Redo subtitles and the final render only
reachreel run video.mp4 --out output/xxx --only subtitles,mix,render

# Generate the script, review script.md, then continue in one command
reachreel run video.mp4 --out output/xxx --review-script
# edit output/xxx/script.json, then:
reachreel resume output/xxx

# English narration, voiceover, and subtitles (requires the tts-en extra + en_core_web_sm)
reachreel run video.mp4 --content-language en --height 1080 --fps 30
# British English voiceover
reachreel run video.mp4 --content-language en --tts-language en-GB --voice bf_emma
```

`--only` accepts `probe`, `vlm` (alias `analyze`), `script`, `tts`, `subtitles` (alias `subtitle`), `mix`, `render`, and `qa`. The selected stages run in pipeline order. A missing input produces a command for the prerequisite stage.

`run --only` prints the artifact from the last selected stage. For example, `run --only vlm,script` prints `script.json`, and `reachreel tts <workdir>` can resume from that work directory. Scripts that consume a movie path from stdout should use a run that ends at `render`.

### 7.2 `reachreel analyze`

Runs scene detection, frame extraction, and VLM analysis. It prints `scenes.json` and saves a work directory that `reachreel script <workdir>` can resume.

`source_start_kind` and `source_end_kind` identify why each source analysis window begins and ends. `picture_changes` records source events, including changes inside a merged window. A `picture_change` is a potential abrupt edit. `flash` and `continuous_camera_motion` are locally verified changes that did not split a window. A `dissolve` has source `start` and `end` timestamps for the gradual change and a `time` near its midpoint for review.

When a window contains an abrupt edit or a dissolve, `analyze` checks the source shots separately and omits frames inside the dissolve. `shot_visibility`, when present, gives the source range and visibility track for each reviewed shot. One action's evidence must stay within that shot.

`visibility.camera_only_motion`, when present, gives a measured source interval where the tracked subject's screen displacement follows the camera. The analysis and narration use that check when reviewing untimed movement claims about the tracked subject.

```bash
reachreel analyze video.mp4 --out output/analysis
```

`scenes.json` records decoded source timestamps in `frame_times`, in the same order as `frames` after deduplication. `timed_actions` lists candidate changes reported by the model. Each item contains `text`, source seconds `start` and `end`, and 1-based evidence frame numbers `from_frame` and `to_frame`. Check both frames or play the interval to confirm the action. Run `analyze` again to add this evidence to an older job.

When the participant pass has usable results, `entities` records instance IDs, labels, kinds, and visible boxes at decoded source times. IDs are local to the analyzed view. `entity_event_candidates` links the cited source interval to entity IDs and proposed roles. These records are for review. Action confirmation, narration and cut protection continue to require their existing evidence.

`reachreel evidence --scene` exports `entity_observations` sheets with numbered boxes and `entity_event_review` sheets with candidate participant roles. The JSON index maps each number to the original label and full-frame box in `items[].frames[].entities`. Candidate sheets carry `action_status: "review_only"`.

An entity can carry `continued_from` when the observed participant matches one in the preceding analysis window of the same shot. It records the preceding entity ID, source times, original and tracked boxes, and the visible basis for the match. The `entity_continuity` evidence sheet shows the participants on the two original frames. The link concerns identity across the boundary. Candidate actions still have their own review status.

For a small candidate tool, a focused single-frame check can add `observations[].localization` to the entity. It records the selected `box`, the `coarse_box` and the `method`. A corroborating crop also records `crop_box` in full-frame coordinates. Evidence sheets display the focused box when available. Interaction confirmation still requires separate evidence from the source timeline.

A candidate event can include `contact_observations` for a tool and affected entity visible in the same source frame. The local review looks near the interface between their boxes and withholds the point when depth is unclear. Evidence marks each apparent contact with a cross. `items[].frames[].contact_points` records the source time, both entity IDs and the full-frame point on the 0–1000 coordinate scale. The event remains `review_only`.

When three source frames support a local workpiece comparison, the event and the evidence report can include `workpiece_changes`. Each item records the same tool and affected IDs, source times `before`, `changed_at` and `retained_at`, the location, and the fraction of persistent changed pixels near it and in the surrounding reference region. The radius is expressed in analysis-frame pixels. The measurement describes a visible difference and the event remains `review_only`.

`registration: "surface_sequence"` identifies a workpiece comparison registered through neighboring source frames. The three recorded witnesses still define the visible change.

`registration: "contact_anchor"` records a comparison anchored to a separate contact candidate at `contact_at`. The before, changed, and retained frames show the involved surface and can include views where the tool has moved away.

`frame_facts` entries with `kind: "key_pose"` describe a useful visible posture of the tracked person during an action. The analyzer independently reviews the first, middle, and last sample with the named participant. The entry stores the middle source time in `middle`, and `reachreel evidence` exports all three original frames. The source interval anchors narration and cut protection. This records a posture such as bent knees, with separate evidence needed for an outcome or a precise motion boundary.

When two small opposing offsets both support the measurement, `alignment_offsets` lists them relative to the recorded point in 0–1000 full-frame units.

```bash
reachreel evidence output/analysis --scene 1 --json
```

Use a scene ID from `scenes.json`. The command reopens the analyzed source and writes JPEGs labeled with source timecodes. Refined action boundaries and returns after occlusion show their two witnesses side by side. The JSON index also lists observed tracking loss and occlusion. Open an item's `image` to review its frames. An unmatched source timestamp has `status: unavailable` and its group has `image: null`. The command uses saved analysis without calling a model.

A `cut_review` item shows a local movement window where contact with the held food remains unresolved. Its frames are available for review. Confirmed cut actions, narration, and automatic cut anchors require separate contact evidence.

An action item has `action_status: confirmed` when the source analysis independently confirms the action, or `action_status: review_only` when the action text still needs verification. A review-only item can have decoded frames and a refined boundary. Run `evidence` again to add this field to an older export.

For an object that is already supported, `supported_release` shows the original grip, the measured visible change, and a later view confirming that the hand is clear. Use the later frame to verify clearance when part of the grip is hidden during the change.

When the model can anchor a target, `visibility` records sampled observations. `tracking_lost` means the model could not verify the same subject in that frame. `occluded` requires a visible blocker over the target's located position. If a short sequence was decoded around the first loss, its source times and position evidence appear in `visibility.short_track`. `reappeared` records a new match to the original subject after a gap. Narration can describe a return to view when the same shot shows confirmed occlusion followed by a verified sighting. An action whose sampled frames support continuous visibility can receive local boundary checks for a single occurrence. Optional `timed_actions[].refinement` entries give two source times bracketing the observed onset or completion. For a knife pass marked `completion: blade_clear`, the completion uses a separate check for actual blade exit.

A measured departure through a physical frame edge appears as `visibility.frame_exit`. `reachreel evidence` exports the bracket and a later clearance frame. When the same target returns through that edge in the adjacent analysis window of the same shot, `visibility.frame_return` records the first visible arrival separately from the later identity confirmation. Run `evidence` for the later window to view both the original identity reference and the return frames. Narration can use this evidence while both sides remain in the same kept clip.

When the analysis has an initial subject box, `scenes.json` saves it as `visibility.anchor_box` for the reference frame identified by `visibility.anchor_frame`. Its full-frame coordinates run from 0 to 1000 in left, top, right, bottom order.

If adjacent windows describe the same subject differently, the return can still be confirmed when consecutive source frames connect the later subject box to the measured return. The optional `visibility.frame_return.track_anchor_at` records the later reference time. `reachreel evidence` exports that frame, and the narration requires it to remain in the same kept clip as the other return witnesses.

When two source frames substantiate a changing visual state, `scenes.json` can record it under `frame_facts`. The scene evidence report exports both frames. A line citing that state uses the observed playback window, and cut previews flag the line if either witness is removed or the pair is split.

Good for:

- checking whether the VLM actually understands the footage;
- reusing the analysis results and writing the script later;
- debugging `--brief` / `--scene-threshold`.

#### Calling analysis from an agent

```bash
reachreel contract --json
reachreel contract --command tune --json
```

The first command lists the installed CLI commands and their JSON flags. `workflows.analyze_and_deliver` provides ordered steps, argument templates, and the result fields to read. Replace each `<placeholder>` with one argument value. The second command reports the selected command's positional arguments, flags, choices, and repeatable entries. A nested command such as `cache info` takes one quoted name.

Generate the script before saving a cut preview so its revision is part of the selection check. Use IDs from `cut_suggestions` to preview or accept a selection. The suggestion and selection preview steps leave the work directory untouched. Accepting a selection saves it. With no selected IDs, continue directly to `resume`. The recipe runs `qa --strict` after rendering. Check the process exit code and the QA result at `summary.exit_code`.

### 7.3 `reachreel render`

Re-renders from an existing work directory without rerunning VLM/TTS.

```bash
reachreel render output/ski_20261121_203000
```

Optional overrides:

```bash
reachreel render output/ski_20261121_203000 --crf 22
reachreel render output/ski_20261121_203000 --height 1080 --fps 30
reachreel render output/ski_20261121_203000 --subtitle-size 52 --subtitle-margin-v 220
reachreel render output/ski_20261121_203000 --no-burn
```

It uses the saved output size, subtitle style, and subtitle mode by default. Pass `--config` or render options to override the saved settings.

If you replaced the original video, run `analyze` again. If the script or scene timing changed after voiceover, run `reachreel tts <workdir>` again. Render and export identify stale subtitles or mixes and give the command to refresh them. You can still edit `subtitles.srt` and render it directly. Successful renders replace the movie and clear its previous QA summary. Failed encodes preserve the previous movie and its report.

### 7.4 `reachreel doctor`

Checks the environment:

```bash
reachreel doctor
reachreel doctor --json
```

`--json` prints a machine-readable report: `{"ok": true, "checks": [{"id", "label", "value", "status", "required", "ok"}]}`.

Checks:

- Python version;
- `ffmpeg` / `ffprobe`;
- `ffmpeg-full` and the `subtitles` / `sidechaincompress` / `loudnorm` / `blackdetect` / `freezedetect` filters;
- `mlx_audio` / `mlx_whisper` / `misaki`;
- whether Ollama is reachable and the models are pulled;
- the BGM directory (optional).

Exit code 0 means all required items passed.

### 7.5 Stage commands

A full run is slow; when you change the script, subtitles, or BGM, redo only the corresponding stage:

```bash
# Rewrite the script from the existing scenes.json
reachreel script output/xxx

# Re-voice and recompute the narration timeline only
reachreel tts output/xxx

# Redo subtitles only: mlx-whisper by default; --asr none uses the TTS timeline
reachreel subtitle output/xxx

# Redo mixing only. An automatic pick can be reused from the same directory.
reachreel mix output/xxx
reachreel mix output/xxx --no-bgm
reachreel mix output/xxx --bgm inputs/bgm/another.mp3

# Re-render only
reachreel render output/xxx

# Run quality checks only
reachreel qa output/xxx
```

Stage commands start from the settings saved in `manifest.json`. Explicit `--config` keys, environment variables, and command-line options can override those settings in that order. [Configuration precedence](CONFIGURATION.md#precedence)

`reachreel script` refreshes scene analysis when its VLM settings change. With `run --only`, include `vlm,script` to apply those changes. Passing a new `--bgm-dir` selects from that directory again. An explicit `--bgm` still takes precedence.

### 7.6 `reachreel qa`

Runs the quality gate against an existing work directory:

```bash
reachreel qa output/xxx
reachreel qa output/xxx --strict
reachreel qa output/xxx --json
reachreel qa output/xxx --config config.toml   # override manifest with [qa] thresholds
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

Thresholds can be tuned in the `[qa]` table of `config.toml`; see the [configuration reference](CONFIGURATION.md#10-qa-thresholds). `qa.json` records the thresholds used for the run.

Exit codes:

- `0`: passed, or only warnings;
- `1`: at least one `fail` item;
- `--strict`: returns `1` even when there are only warnings.

Results are written to `qa.json`. `reachreel run` also runs QA once by default; add `--no-qa` to skip it.

QA checks that the existing movie matches its recorded inputs. After refreshing the narration, subtitles, or mix, follow the reported stage commands and render again before requesting a new QA result.

The hard-subtitle pixel overflow check renders the subtitle layer on a 1080p black background using the SRT timings (2–4 fps), which usually adds a few seconds. If you do not need it, set `skip_subtitle_pixels = true` in `[qa]`.

### 7.7 `reachreel licenses`

Export the BGM license list for a work directory:

```bash
reachreel licenses output/xxx
reachreel licenses output/xxx --out /tmp/licenses.md
```

The command reads `bgm_metadata` from `manifest.json` (populated from `inputs/bgm/manifest.json` during `mix`) and writes `licenses.md`. If the work directory was mixed before the catalog existed, run `reachreel mix output/xxx` again first.

### 7.8 `reachreel cache`

The shared cache lives in the platform cache directory (`~/Library/Caches/reachreel` on macOS) and lets a different work directory reuse VLM analysis and TTS audio for the same footage/text. If the legacy `~/.cache/reachreel` exists and the new directory does not, the legacy directory is used.

```bash
reachreel cache info
reachreel cache clean --dry-run
reachreel cache clean --yes
```

`cache info` prints the location, file count, and size. `cache clean` refuses to delete without `--yes`; `--dry-run` only reports what would be removed.

Disable the shared cache for one run with the global flag before the subcommand:

```bash
reachreel --no-cache run video.mp4 --out output/xxx
reachreel --cache-dir /tmp/rr-cache run video.mp4
```

For subtitles, `--subtitle-preset douyin|reels|shorts|landscape` (or `subtitle_preset` in config) applies platform safe margins and overrides the manual margin values.

### 7.9 `reachreel status`

Inspect an existing work directory to see which stages are `ok`, `stale` (inputs changed since the artifact was built), or `missing`, whether `script.json` was manually edited, the latest QA status, and the next command to run:

```bash
reachreel status output/xxx
reachreel status output/xxx --json
```

`--json` emits a machine-readable report containing `complete`, `video`, `settings`, `script_edited`, `stages`, `artifacts`, `quality_flags`, `qa`, `next_stage`, and `next_command`. This is useful for scripting and AI coding agents resuming or troubleshooting an existing job.

---

### 7.10 `reachreel scan`

Use `scan` to review a directory of original footage before choosing clips for editing.

```bash
reachreel scan ~/Footage/Trip --tier0-only
reachreel scan ~/Footage/Trip --work-root ~/Editing --content-language en
```

Open `review.html` in the catalog directory to compare timed thumbnails, defect flags, repeated takes, and semantic summaries. The page works offline. ReachReel reads the original media without modifying it, skips photos, and marks short videos paired with a same-stem photo as Live Photo companions.

| Option | Behavior |
|---|---|
| `--out DIR` | Use this exact catalog directory |
| `--work-root DIR` | Store the catalog in `DIR/catalogs/<source_name>/`. The built-in root is `<CWD>/output` |
| `--in-place` | Store the catalog in `<source_dir>/.reachreel/`. This is an explicit write to the source volume |
| `--tier0-only` | Measure picture quality and sample audio activity without consulting Ollama |
| `--include-live-photos` | Include Live Photo companions in the semantic pass when they meet its minimum picture requirements |
| `--long-clip-split-seconds N` | Optionally index scenes inside clips longer than `N` seconds. The default is one entry per video |
| `--content-language zh\|en`, `--vlm-model MODEL` | Choose the semantic description language and Ollama model |
| `--force` | Refresh cached analysis while preserving `user_curation` in `catalog.json` |
| `-y`, `-q`, `--json` | Skip confirmation, hide routine logs, or return paths and scan counts as JSON, respectively |

Without `--tier0-only`, ReachReel asks the local vision model once for each uncached eligible clip or scene. A request timeout or temporary server error leaves that clip's technical results available and scanning continues with later clips. `catalog.json` stores sampled black and stationary intervals on the source clock. The speech indicator estimates speech-like activity in sampled audio. Reuse the same catalog directory to retain cached results after a filename change.

### 7.11 `reachreel pick`

Query a saved catalog even after disconnecting the source drive. Open `review.html` to see each saved selection and the reasons beside its thumbnails. The default result is `selections/selection.json`. Use `--name` to keep multiple selections.

```bash
reachreel pick ~/Editing/catalogs/Trip --theme "sunset seaside" --best-per-group --top 12 --name sunset
reachreel pick ~/Editing/catalogs/Trip --preset all --name delivery --source-root /Volumes/TravelSSD/Trip \
  --copy-to ~/Editing/shortlist --export-edit ~/Editing/bundle --format mov
```

| Option | Behavior |
|---|---|
| `--theme TEXT` | Match catalog text and paths. English terms match whole words, and Chinese queries can omit spaces |
| `--preset broll\|vlog\|all` | Apply stricter technical screening for B-roll by default, tolerate more handheld or static shots for vlogs, or skip the preset thresholds with `all` |
| `--quality pick\|keep\|all` | Restrict to an exact recommendation tier or keep all tiers, including unclassified items |
| `--exclude-flags FLAGS` | Exclude specified flags such as `blurry,severe_shake,too_short` |
| `--best-per-group`, `--top N` | Choose the highest-ranked eligible take per repeated-take group and cap the final count |
| `--orientation vertical\|horizontal`, `--no-people` | Match display orientation or require a saved summary that found no people |
| `--has-speech`, `--no-speech` | Filter by the saved speech estimate. Unknown values match neither flag |
| `--rerank` | Rank up to 24 candidates using saved metadata. With `--best-per-group`, shortlist one take per group before ranking. If the model is unavailable, use the regular filters |

Human `user_curation` takes priority over the model recommendation, and a human rejection excludes the item. Live Photo companions stay out unless the catalog was scanned with `--include-live-photos`.

`--symlink-to DIR` links originals. `--copy-to DIR` copies them. Both preserve relative paths and hand off each original once when multiple segments are selected. Pass `--source-root DIR` after remounting the footage. ReachReel checks the content fingerprint, including when it needs to locate a renamed file under that root.

`--export-edit DIR` encodes each selected clip or segment, preserves source sound when present, and strips location metadata. Its `timeline.xml` is for Premiere Pro and DaVinci Resolve, and `timeline.fcpxml` is for Final Cut Pro. You can import the individual files under `clips/` into Jianying or CapCut. The default format is MP4 (H.264/AAC). MOV uses ProRes 422 and PCM. Each handoff destination must be a new or empty directory outside the source tree. Use a plain `pick` to browse without opening or decoding any source video.

## 8. Output directory

```text
output/<video-name>_<timestamp>/
├── final.mp4          # final cut
├── edit/              # optional editing bundle (reachreel export)
├── subtitles.srt      # subtitles (soft-subtitle compatible)
├── subtitles.ass      # hard-subtitle layout (PlayRes = output resolution)
├── script.json        # editable narration segments
├── script.md          # optional script review with scene evidence
├── scenes.json        # scenes + VLM analysis
├── vlm_cache.json     # VLM resume cache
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
reachreel run video.mp4 --density 0.4 --style "轻松、口语化，像和朋友边走边聊"
```

### 9.2 More like a documentary (denser, steadier narration)

```bash
reachreel run video.mp4 --density 0.75 --style "克制、客观、有画面感，不煽情"
```

### 9.3 Fast turnaround from 4K footage

```bash
reachreel run 4k.mp4 --height 1080 --fps 30 --vlm-workers 2
```

### 9.4 Vertical short video

```bash
reachreel run portrait.mov --height 1920 --fps 30 --subtitle-size 56 --subtitle-chars 14
```

### 9.5 Low-memory machines

```bash
reachreel run video.mp4 \
  --vlm-model qwen3-vl:4b-instruct \
  --llm-model qwen3.5:9b \
  --vlm-workers 1 \
  --vlm-frames 2
```

### 9.6 No BGM

```bash
reachreel run video.mp4 --no-bgm
```

The work directory remembers this choice for `resume` and `tune --apply`. Run `reachreel mix output/xxx --bgm track.wav` or import a BGM track to enable music again.

### 9.7 Subtitles only, no voiceover

There is currently no dedicated "subtitles only" command. You can:

```bash
reachreel analyze video.mp4 --out output/analysis
```

and then write an SRT yourself based on `scenes.json`, or run a pass with `subtitle_text="asr"`. A `--subtitle-only` option will be added later.

### 9.8 The file is too large

```bash
reachreel render output/xxx --crf 22
```

The higher the CRF, the smaller the file and the lower the quality. The default is 18; 20–23 is recommended.

---

## 10. Manual review and rework

### 10.1 Change the script

Use `--review-script` to get a `script.md` preview. The start and end columns estimate where the narration plays in the output. The evidence column lists scene facts with original timestamps. A separate review section lists the action candidates and their source ranges. After a cut, it shows candidates whose evidence interval fits inside a single kept clip. The script generator uses actions with independent evidence and can reword them after a second check against the original action fact. Other generated clauses must match the wording of a fact from the linked scenes or your `brief`. Edit the narration text in this file.

```text
output/xxx/script.json
```

Save your `text` changes, then rerun the same command with the same `--out`.

```bash
reachreel run video.mp4 --out output/xxx
```

The program will:

- reuse `scenes.json` / the VLM cache;
- read your edited `script.json`;
- re-run TTS on the new text;
- redo the timeline, subtitles, mixing, and rendering.

After rendering, `review.md` shows the measured output narration times next to their original scene timecodes.

When a short edit leaves too little time for a full scene description, ReachReel can use a shorter fact that stands on its own. It can also shorten one existing observation and independently check that the shorter wording retains its meaning. If no supported line fits the available time, `reachreel script --json` and `reachreel status --json` report `narration_status: no_grounded_narration`. Use `reachreel resume` to render that edit without voiceover or narration subtitles. Original audio and any selected music still follow the usual mix settings.

You can also do it step by step instead of running the whole pipeline at once:

```bash
reachreel tts      output/xxx   # re-voice the new script
reachreel subtitle output/xxx   # redo subtitles
reachreel mix      output/xxx   # redo mixing
reachreel render   output/xxx   # re-render
reachreel qa       output/xxx   # quality checks
reachreel licenses output/xxx   # export the BGM license list
reachreel cache info            # shared cache location and size
```

Normal resume preserves manually edited scripts. It regenerates tracked, unedited scripts when writing inputs such as `--brief` or `--style-preset` change. To replace a draft deliberately, run `reachreel script <workdir>` or select the `script` stage explicitly with `run --only`. Both `--force` and `--no-resume` can also replace the script when that stage runs.

When the requested content language differs from a tracked, manually edited script, resume stops before replacing that script or sending it to the new voice. Use `reachreel script <workdir> --content-language en` to deliberately switch to a newly generated English script.

After voiceover, open `review.md` to find segments whose measured duration exceeds the time available in their linked scenes. Shorten those lines and rerun TTS before checking the new render.

### 10.2 Change subtitles only

Edit `output/xxx/subtitles.srt`, then:

```bash
reachreel render output/xxx
```

`render` uses the existing `mix.wav` and the edited SRT. It regenerates `subtitles.ass` for burned-in subtitles or updates the subtitle track in soft-subtitle mode.

### 10.3 Redo everything

```bash
reachreel run video.mp4 --out output/xxx --force
```

This re-extracts frames, re-runs VLM, rewrites the script, re-voices, and re-renders. VLM and TTS bypass cache reads in both the work directory and the shared cache.

### 10.4 Redo scenes/script only, keep VLM

```bash
reachreel run video.mp4 --out output/xxx --no-resume
```

This re-detects scenes and rewrites the script, but the VLM cache and TTS cache can still hit.

### 10.5 Change the BGM volume

Edit `config.toml`:

```toml
bgm_volume = 0.15       # lighter
ambient_volume = 0.22   # ambient sound more audible
```

Pass the file explicitly when you remix, then render and check the updated cut.

```bash
reachreel mix output/xxx --config config.toml
reachreel render output/xxx
reachreel qa output/xxx
```

### 10.6 Export to an editor

Run `export` once the original video, `narration.wav`, and `subtitles.srt` are available. It uses the existing work directory and runs locally with FFmpeg.

```bash
reachreel export output/my-job
reachreel export output/my-job --format mov --out output/my-job-prores
reachreel export output/my-job --fps 30 --out output/my-job-30fps
reachreel export output/my-job --narration-mode segments --out output/my-job-segs
```

The default destination is `output/my-job/edit`. Choose a new `--out` directory to export another version. MP4 uses H.264 with AAC. MOV uses ProRes 422 with PCM audio. Both keep ReachReel subtitles out of the picture and use a constant frame rate, honoring the work directory's output height and frame rate settings when available. The movie includes the existing full mix when available and uses narration audio otherwise. Pass `--narration-mode segments` to export per-segment WAV clips under `segments/seg_*.wav` so you can reposition individual lines in an NLE and round-trip them back with `reachreel import --timeline`.

The bundle supports whole-number frame rates and the standard fractional rates 23.976, 29.97, 59.94, and 119.88 fps. For other rates, pass `--fps` to choose a supported export rate without changing the job settings.

| Editor | Import |
|---|---|
| Premiere Pro, DaVinci Resolve | `timeline.xml` (Final Cut Pro 7 XML) |
| Final Cut Pro | `timeline.fcpxml` (FCPXML 1.9) via File → Import → XML |
| Jianying / CapCut desktop | Import `video.mp4` as media and `subtitles.srt` through the caption menu. To use independent narration, mute the movie audio and align `narration.wav` to the start. |

The XML timelines use the movie's picture and place `narration.wav` on a separate track. Import `subtitles.srt` separately to edit captions. If the bundle includes `mix.wav`, use it in place of the narration track to hear the existing narration, ambient sound, and BGM mix. Share the whole directory. If its path changes, relink the video and narration files from the new directory.

Before handing off a bundle, verify the import in the receiving editor. Check clip length, frame rate, narration and caption alignment, and media relinking after moving the bundle.

### 10.7 Fine-tune via CLI (`reachreel tune`)

Without manually editing `script.json`, use `reachreel tune` to adjust individual narration segments or define a lightweight non-destructive source video cut list (`cuts.json`, preserving VLM cache):

```bash
# Fine-tune segment 3: text, voice, locked start time, gain, and rerun downstream stages
reachreel tune output/my-job \
  --segment 3 \
  --text "He checked the timer and dialed the grind one notch finer." \
  --voice Serena --speed 1.05 --start 14.5 --gain-db 1.5 \
  --apply

# Disable segment 6, or restore automatic timing for segment 3
reachreel tune output/my-job --segment 6 --disable --apply
reachreel tune output/my-job --segment 3 --start auto --apply

# Lightweight source hard cuts: remove 0-2.0s and 34.5-41.0s (or --keep / --reset-cuts)
reachreel tune output/my-job --cut 0-2.0,34.5-41.0 --apply
reachreel tune output/my-job --keep 2.0-34.5,41.0-88.0 --apply
reachreel tune output/my-job --reset-cuts --apply

# Preview the black frames at the source edges, then apply the suggested cuts
reachreel tune output/my-job --trim-black --dry-run --json
reachreel tune output/my-job --trim-black --apply

# Undo the previous fine-tuning edit (restores script.json and cuts.json from .history/)
reachreel tune output/my-job --undo --apply
```

`--trim-black` detects black spans of at least 0.5 seconds at the start or end of the source. It keeps detected fades and trims the remaining black padding at the edges. It works after probing and preserves existing cuts and interior footage. Preview JSON includes `cut_suggestions` with source time ranges and reasons. Applying an edit saves the resulting keep ranges in `cuts.json`.

Use `--suggest-cuts` to preview quiet stationary lead-ins, tails, and pauses between confirmed actions in one shot. You can preview during analysis or reuse the analysis in a work directory. A long pause can yield several suggestions with short sounds or protected events left in place. An interior suggestion uses `reason: "stationary_pause"` and identifies the flanking actions in `evidence.protected_actions`. Additional protected picture ranges appear in `evidence.protected_in_pause` when present.

Suggestions protect the paired source frames in `frame_facts` even before script generation. Edge suggestions list these source intervals in `evidence.protected_frame_facts` when present.

Suggestions also protect source intervals with repeated apparent contacts for the same tool and affected entity within one shot. Head and tail suggestions list these under `evidence.protected_interaction_reviews`. Cuts between actions include them in `evidence.protected_in_pause` when they overlap the gap. The candidate interaction stays in review.

A tail suggestion after a confirmed placement or release can include `evidence.camera_registration`. This records the frame checks used to account for mild camera drift.

Check `quality_flags` in `analyze --json` or `status --json` when automating the workflow. `vlm.review_incomplete` means a visual review for the reported scene exhausted its retries. You can inspect its confirmed evidence or use it in narration. Cut suggestions skip that scene until a new analysis completes the review.

```bash
reachreel analyze input.mp4 --out output/my-job --suggest-cuts --json
reachreel tune output/my-job --suggest-cuts --json > cut-preview.json
reachreel evidence output/my-job --cut-preview cut-preview.json --cut-id head --json
reachreel tune output/my-job --cut-preview cut-preview.json --accept-cut head --dry-run --json
reachreel tune output/my-job --cut-preview cut-preview.json --accept-cut head --apply --json
```

Each suggestion lists its ID, source times, measured stationary span, protected action times, potentially affected narration IDs, and seconds saved. Use the IDs present in the saved preview and repeat `--accept-cut` to apply more than one. Acceptance rechecks the selected source ranges and rejects previews whose source, analysis, narration, or cut list has changed. `--dry-run` previews the selected cuts. `--apply` runs the affected downstream stages, and `--undo` restores the edit. Generate and review a fresh preview before accepting more cuts after a successful edit.

The optional `evidence` step exports two clips with the original audio so you can inspect the removed span and play the resulting join. `before.path` and `after.path` locate the clips. `after.join_time` is measured from the start of the after clip and is `null` for a head or tail trim. Exporting evidence leaves the edit pending.

Inspect `narration_timing` for the proposed combination and rerun `--accept-cut` with `--dry-run` for the exact selection. `can_apply: false` identifies a timing conflict. The JSON includes the affected segment and timing, and the actual approval refuses the edit. If the timing status is `unmeasured`, run `reachreel tts output/my-job` or import the per-segment speech, then preview again. Keep `qa --strict` after rendering.

After rendering an accepted edit, export the actual picture and mix around its joins and trimmed edges:

```bash
reachreel evidence output/my-job --rendered-cuts --json
```

Each item points to a playable excerpt with up to one second from each adjacent kept clip. `output_time` is the scheduled edit point in `final.mp4`. `before_source_range` and `after_source_range` give the adjacent kept intervals on the source timeline. `output_range` is the requested excerpt window and `duration` is measured from the excerpt. Burned subtitles are visible in the excerpt. Open `final.mp4` for selectable subtitles. A video with no cuts has an empty `items` array. If the edit or render inputs changed, rerun the stage named by the command before exporting again.

Generated narration can carry verified source citations under `segments[].action_evidence` in `script.json`. Checked action rewordings use `relation: "paraphrase"`. A return to view uses `kind: "visibility_return"` and needs both the occlusion and return frames in one kept clip. If an edit removes the last complete occurrence supporting a cited claim, ReachReel disables that segment. Existing scripts can match exact cutting claims and supported return clauses against the saved analysis. The `narration_evidence_lost` field in `--json` reports the segment ID, claim, and source ranges. `script.md` and `review.md` show retained source evidence or indicate that the edit removed it. Changing the narration text clears its stored citations. Use `--undo` to restore the previous cut list and script.

Global subtitle layout and audio mix settings stay on the existing stage commands (`subtitle`, `mix`, `render`) and `reachreel resume output/my-job --subtitle-size 52 --bgm-volume 0.14`, keeping `tune` strictly focused on local segment and cut-list edits.

### 10.8 Import edited artifacts and NLE timelines (`reachreel import`)

Import externally edited scripts, SRT subtitles, custom voiceovers, cut lists, or NLE XML timelines back into a work directory and rerun only the affected downstream stages:

```bash
# Import a polished SRT file (reruns render and qa only; narration and mix stay untouched)
reachreel import output/my-job --subtitles /path/to/edited.srt --resume

# Import edited script.json / script.md, per-segment or full narration audio, or a new BGM
reachreel import output/my-job --script /path/to/script.md --resume
reachreel import output/my-job --segment-audio 1=/path/to/line1.wav --resume
reachreel import output/my-job --narration /path/to/voiceover.wav --resume
reachreel import output/my-job --bgm /path/to/new-bgm.mp3 --resume

# Round-trip an edited Premiere / DaVinci Resolve (.xml) or Final Cut Pro (.fcpxml) timeline
reachreel import output/my-job --timeline /path/to/edited.fcpxml --dry-run
reachreel import output/my-job --timeline /path/to/edited.fcpxml --resume
```

Timeline imports extract hard cuts from the primary video track into `cuts.json`, map moved or deleted segment clips back to `start_override` and `enabled` in `script.json`, and warn explicitly when unsupported NLE transitions or speed ramps are detected.

### 10.9 Local visual fine-tuning panel (`reachreel serve`)

To fine-tune interactively in a browser without leaving ReachReel, launch the local studio server (zero extra dependencies, bound to `127.0.0.1` with per-session token auth):

```bash
# Scan output/ and open the studio panel in your default browser
reachreel serve --open

# Or open a specific job work directory directly
reachreel serve output/my-job --port 8760 --open
```

The browser panel shares the exact same `Pipeline` methods and work directory files as the CLI, providing:
- Final output / source video playback toggle with live subtitle overlay preview;
- Interactive timeline with horizontal drag-to-lock narration segments (`start_override`), split/delete source hard-cut clips (`cuts.json`), and clickable scene keyframe thumbnails;
- Inspector tabs for per-segment text/voice/speed/instruction/gain editing, instant single-segment audition and custom audio upload, SRT cue & global style editing, mix sliders, file/NLE XML import (with dry-run preview), and NLE bundle export;
- One-click undo (`.history/`) and minimal downstream stage rerun with live SSE logs and QA results.

---

## 11. Pre-publish checklist

To draft publishing assets for an existing analyzed job or as part of a new run, use these commands.

```bash
reachreel package output/my-job
reachreel package output/my-job --content-language en --json
reachreel run video.mp4 --out output/my-job --package
```

The package lives under `publish/<draft-id>/` inside the work directory. `cover.jpg` is a still sampled from the source ranges kept by the saved cuts, or from the full source if there are no cuts. ReachReel ranks sample frames for sharpness and exposure, then uses saved scene evidence to pick one that represents the subject of the draft. `metadata.json` records the cover's source timestamp and scene ID when available. It also includes two or three title options and an editable description drafted from the saved scene evidence and `--brief` using the configured Ollama text model. Review the copy and cover before publishing.

`package` uses the saved analysis and can run before rendering. Each successful invocation creates a new draft and records its paths and source, analysis, and cut fingerprints in `manifest.json` under `publishing_package`. Generate a new draft after changing the cuts. The command prints the metadata path, and `--json` reports both file paths. For `run --package --json`, those paths appear under `publishing_package`.

Run through this before publishing:

```bash
reachreel qa output/xxx --strict
```

For cuts kept in source order with source frame timing preserved, look for `cut_frame_timing` in `qa.json`. It reports the first and last frame times and frame counts for every kept clip. Strict QA fails on a timing mismatch or an unreadable video frame clock.

When timing passes, `cut_frame_content` compares each kept clip's first, middle, and last pictures with the corresponding source frames. Use a mismatch's source and output timestamps to inspect the cut and rerender it. Localized overlays are tolerated. A failed comparison or unavailable images fail strict QA.

For an edit with joins and only original sound, `cut_audio_alignment` compares short audio windows around each join. The report shows the clip, its side of the join, and the measured offset. A positive offset means the sound is late. Strict QA fails if a measured offset exceeds 15 milliseconds in either direction or if none of the windows can be matched reliably. When all sampled windows are quiet in both the source and the output, QA reports the quiet windows without assigning an offset.

If a cut touches a saved evidence timestamp, ReachReel checks the actual source frame before deciding whether the citation survives. For an existing edit with enabled cited narration, `narration_cut_evidence` reports the affected segments and source intervals. If it fails, adjust the cut or the narration and run `reachreel resume` again.

For a line with timed evidence, automatic placement follows the cited occurrence. Check `narration_evidence_timing` for the eligible output windows and for lines that start outside those windows or run past the edit. A start locked with `tune --start` is preserved.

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

Make sure the model names match `--vlm-model` / `--llm-model`.

### 12.4 VLM is slow / out of memory

```bash
reachreel run video.mp4 --vlm-workers 1 --vlm-frames 2
```

Or switch to the 4B model.

### 12.5 Narration is too long / too short

- Too long: `--density 0.45`, or edit `script.json` and delete sentences;
- Too short: `--density 0.75`;
- Speech is too fast: lower `--max-speedup`, or shorten the script.

### 12.6 Subtitles are too large / too small / overflow the frame

```bash
# Portrait 1080x1920
reachreel run video.mp4 --subtitle-size 56 --subtitle-chars 14

# Landscape 1920x1080
reachreel run video.mp4 --subtitle-size 46 --subtitle-chars 18
```

`subtitle_size` now means the pixel height in the final video. For portrait, 52–64 with 14–16 characters per line is recommended; for landscape, 42–52 with 18 characters per line. If a portrait video also needs to leave room for a platform's bottom UI:

```toml
subtitle_margin_v = 220
subtitle_margin_left = 60
subtitle_margin_right = 60
```

QA's `subtitle_overflow_pixels` renders the actual `subtitles.ass` used by hard subtitles (falling back to the SRT for old work directories) and measures the left/right/bottom margins with pixel bounding boxes. When it reports overflow, first reduce the font size or characters per line, or adjust the safe margins.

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

- you used the same `--out`;
- you did not add `--force`;
- the script/models/voice did not change (a change triggers a new TTS or VLM run).

### 12.11 QA reports a `true_peak` warning

This means the final video's true peak is slightly above the target ceiling (default `-1.5 dBTP`). You can:

```toml
true_peak = -2.0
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
