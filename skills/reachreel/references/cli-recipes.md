# ReachReel CLI Recipes

## 1. Environment & discovery

```bash
# Default Chinese setup check
reachreel doctor --json

# Check English Kokoro setup (requires `tts-en` extra + en_core_web_sm)
reachreel doctor --language en --voice-engine kokoro --json

# Check Qwen3-TTS setup
reachreel doctor --voice-engine qwen3 --voice Serena --json

# List available voices and style presets
reachreel voices --json
```

## 2. Chinese portrait short video (Douyin / Reels / Shorts)

```bash
reachreel run video.mp4 \
  --work-root output/clip_zh \
  --language zh \
  --narration-preset oral \
  --video-context "Weekend indoor ski session in Shanghai" \
  --subtitle-preset douyin \
  --json
```

## 3. English landscape narration

```bash
reachreel run video.mp4 \
  --work-root output/clip_en \
  --language en \
  --voice-engine kokoro \
  --voice af_heart \
  --subtitle-preset landscape \
  --json

# Use a Chinese interface and British English voiceover for an English video
reachreel run video.mp4 --language en --ui-language zh --voice-language en-GB
```

## 4. Qwen3-TTS CustomVoice with delivery instruction

```bash
reachreel run video.mp4 \
  --work-root output/clip_qwen3 \
  --voice-engine qwen3 \
  --voice Serena \
  --voice-instructions "Warm, natural, relaxed storytelling tone" \
  --json
```

## 5. Qwen3-TTS voice cloning

```bash
reachreel run video.mp4 \
  --work-root output/clip_clone \
  --voice-engine qwen3 \
  --voice-reference-audio /path/to/ref_5s.wav \
  --voice-reference-text "Exact transcript of the reference audio clip." \
  --json
```

## 6. Two-step script review & Agent editing

```bash
# Step 1: Stop after script generation (writes scenes.json, script.json, script.md)
reachreel run video.mp4 \
  --work-root output/clip_edit \
  --video-context "Context about the location and people" \
  --review-script \
  --json

# Step 2: Set workdir to the returned workdir value, then edit its script.json
workdir=output/clip_edit/video_20261203_090000

# Step 3: Check what is pending/stale
reachreel status "$workdir" --json

# Step 4: Resume all remaining stages (TTS through QA) in one command
reachreel resume "$workdir" --json
```

## 7. Targeted stage reruns on an existing workdir

Replace `output/clip_zh` in the remaining examples with your existing job directory.

```bash
# Change voice only -> rebuild TTS, subtitles, mix, render, QA
reachreel voiceover output/clip_zh --voice-engine qwen3 --voice Vivian
reachreel subtitle output/clip_zh
reachreel mix output/clip_zh
reachreel render output/clip_zh
reachreel check-video output/clip_zh --json

# Change subtitle layout only -> rebuild subtitles + render
reachreel subtitle output/clip_zh --subtitle-preset shorts --subtitle-size 44
reachreel render output/clip_zh --subtitle-preset shorts --subtitle-size 44
reachreel check-video output/clip_zh --json

# Change BGM only -> rebuild mix + render
reachreel mix output/clip_zh --background-music /path/to/track.mp3
reachreel render output/clip_zh
reachreel check-video output/clip_zh --json

# Let viewers turn subtitles on or off in the player
reachreel render output/clip_zh --subtitle-mode selectable

# Show subtitles on the video with a translucent black background
reachreel render output/clip_zh --subtitle-mode always-on --subtitle-style background
```

## 8. Export for external NLE & license check

```bash
# Export H.264 MP4 editing bundle (default: <workdir>/edit)
reachreel export output/clip_zh

# Place each available narration segment separately on the editing timeline
reachreel export output/clip_zh --split-narration --output-dir output/clip_zh_split

# Export ProRes 422 MOV editing bundle to a custom folder
reachreel export output/clip_zh --format mov --output-dir output/clip_zh_prores

# Replace the existing editing bundle at the default export path
reachreel export output/clip_zh --overwrite

# Skip a narration segment, restore it, or switch it back to generated speech
reachreel edit output/clip_zh --narration-segment 3 --skip-segment
reachreel edit output/clip_zh --narration-segment 3 --restore-segment
reachreel edit output/clip_zh --narration-segment 3 --use-generated-voiceover

# Preview a ReachReel cut list for the same source video
reachreel import output/clip_zh --cut-list saved-cuts.json --dry-run

# Generate BGM attribution markdown
reachreel licenses output/clip_zh
```

## 9. Shared cache management

```bash
reachreel cache info
reachreel cache clean --dry-run
reachreel cache clean --yes
```
