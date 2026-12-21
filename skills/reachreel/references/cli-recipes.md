# ReachReel CLI Recipes

## 1. Environment & discovery

```bash
# Default Chinese setup check
reachreel doctor --format json

# Check English Kokoro setup (requires `tts-en` extra + en_core_web_sm)
reachreel doctor --voice-engine kokoro --format json

# Check Qwen3-TTS setup
reachreel doctor --voice-engine qwen3 --voice Serena --format json

# List available voices and style presets
reachreel voices --format json

# List registered capabilities and inspect schemas
reachreel inspect list --format json
reachreel inspect describe reel.job.make
```

## 2. Chinese portrait short video (Douyin / Reels / Shorts)

```bash
reachreel make video.mp4 \
  --workspace output/clip_zh \
  --content-language zh \
  --narration-preset oral \
  --video-context "Weekend indoor ski session in Shanghai" \
  --subtitle-preset douyin \
  --format json
```

## 3. English landscape narration

```bash
reachreel make video.mp4 \
  --workspace output/clip_en \
  --content-language en \
  --voice-engine kokoro \
  --voice af_heart \
  --subtitle-preset landscape \
  --format json

# Use a Chinese interface and British English voiceover for an English video
reachreel --ui-language zh-CN make video.mp4 --content-language en --voice-language en-GB
```

## 4. Qwen3-TTS CustomVoice with delivery instruction

```bash
reachreel make video.mp4 \
  --workspace output/clip_qwen3 \
  --voice-engine qwen3 \
  --voice Serena \
  --voice-instructions "Warm, natural, relaxed storytelling tone" \
  --format json
```

## 5. Qwen3-TTS voice cloning

```bash
reachreel voiceover output/clip_clone \
  --voice-engine qwen3 \
  --voice-reference-audio /path/to/ref_5s.wav \
  --voice-reference-text "Exact transcript of the reference audio clip." \
  --format json
```

## 6. Two-step script review & Agent editing

```bash
# Step 1: Stop after script generation (writes scenes.json, script.json, script.md)
result=$(reachreel make video.mp4 \
  --workspace output/clip_edit \
  --video-context "Context about the location and people" \
  --review-script \
  --format json)

# Step 2: Read the job path from the response, then edit "$workdir/script.json"
workdir=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["workdir"])' <<< "$result")

# Step 3: Check what is pending/stale
reachreel status "$workdir" --format json

# Step 4: Resume all remaining stages (TTS through QA) in one command
reachreel make "$workdir" --format json
```

## 7. Produce a folder or saved selection

Set `selection` to the `output` path returned by `reachreel pick --format json` for the saved-selection commands.

```bash
# Generate one narrated video per source clip in a folder
reachreel make videos --workspace output --format json

# Produce the clips and source ranges in a saved selection
reachreel plan "$selection" --workspace output --format json
reachreel make "$selection" --workspace output --format json
```

To keep only the clips checked on the review page, use the production command copied from that page, which includes `--keep-clips`.

The batch writes `batch.json` under `output/batches/`. Use its `items` to find each status, job directory, finished video, or error. `reachreel plan` previews the batch without writing the report. Rerun `reachreel make` to retry failed or incomplete jobs and reuse completed videos.

## 8. Targeted stage reruns on an existing workdir

Replace `output/clip_zh` in the remaining examples with the `workdir` returned for your job.

```bash
# Change voice only -> rebuild TTS, subtitles, mix, render, QA
reachreel voiceover output/clip_zh --voice-engine qwen3 --voice Vivian
reachreel subtitle output/clip_zh
reachreel mix output/clip_zh
reachreel render output/clip_zh
reachreel check-video output/clip_zh --format json

# Change subtitle layout only -> rebuild subtitles + render
reachreel subtitle output/clip_zh --subtitle-preset shorts --subtitle-size 44
reachreel render output/clip_zh --subtitle-preset shorts --subtitle-size 44
reachreel check-video output/clip_zh --format json

# Change BGM only -> rebuild mix + render
reachreel mix output/clip_zh --background-music /path/to/track.mp3
reachreel render output/clip_zh
reachreel check-video output/clip_zh --format json

# Let viewers turn subtitles on or off in the player
reachreel render output/clip_zh --subtitle-mode selectable

# Show subtitles on the video with a translucent black background
reachreel render output/clip_zh --subtitle-mode always-on --subtitle-style background
```

## 9. Export for external NLE & license check

```bash
# Export H.264 MP4 editing bundle (default: <workdir>/edit)
reachreel export output/clip_zh

# Place each available narration segment separately on the editing timeline
reachreel export output/clip_zh --split-narration --output-dir output/clip_zh_split

# Export ProRes 422 MOV editing bundle to a custom folder
reachreel export output/clip_zh --video-format mov --output-dir output/clip_zh_prores

# Replace the existing editing bundle at the default export path
reachreel export output/clip_zh --overwrite

# Skip a narration segment, restore it, or switch it back to generated speech
reachreel edit output/clip_zh --segment-id 3 --no-enabled
reachreel edit output/clip_zh --segment-id 3 --enabled
reachreel edit output/clip_zh --segment-id 3 --use-generated-voiceover

# Preview a ReachReel cut list for the same source video
reachreel import output/clip_zh --cut-list-path saved-cuts.json --preview-only

# Generate BGM attribution markdown
reachreel licenses output/clip_zh --output-path output/clip_zh/licenses.md
```

## 10. Shared cache management

```bash
reachreel cache info
reachreel cache clean --preview
reachreel cache clean --yes
```
