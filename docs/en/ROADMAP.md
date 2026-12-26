**English** | [简体中文](../zh-CN/ROADMAP.md)

# Roadmap

This document answers two questions:

1. What the current version can already do;
2. What still needs work, and in what priority order.

> The complete design for the desktop panel, cross-platform support, and the engine abstraction is in [Desktop and multi-frontend architecture](DESKTOP_ARCHITECTURE.md). This document only records priorities and acceptance criteria.
> The strategy for English code, UI i18n, and multilingual output is in [Localization](LOCALIZATION.md).

---

## 0. Current status

The first priority is a complete first video in [Studio](DESKTOP_ARCHITECTURE.md). The CLI remains available for automation. Both clients use the [capability runtime](CAPABILITY_RUNTIME.md).

Already working reliably:

- local scene detection + frame extraction;
- per-scene visual understanding with an Ollama VLM;
- Chinese and English narration written by a local LLM;
- Chinese and English voiceover with Kokoro and Qwen3-TTS;
- mlx-whisper speech boundaries + script-based subtitles;
- sidechain ducking between BGM / ambient audio / narration;
- burned-in / soft subtitles;
- landscape 1080p, portrait 1080×1920;
- cache reuse, manifest, basic doctor, unit tests;
- stage commands: `script` / `voiceover` / `subtitle` / `mix` / `render` / `check-video`;
- QA gate: stream/duration/loudness/true peak/clipping/black frames/frozen frames (static long shots tuned)/subtitle pixel overflow/narration-vs-subtitle per-sentence deviation/narration speed; thresholds are configurable.

Validated on two real clips:

- 82s indoor ski, portrait;
- 93s Niagara Falls, landscape 4K input → 1080p output.

---

## 0.1 Recently completed

- **P0-2 stage commands (done)**. `make --only analyze,script` saves the work directory and reports `script.json`, so the dedicated `voiceover` command can resume it. Explicit config keys and flags override saved settings.
- **P0-5 QA gate (done)**: `reachreel check-video`, writes `qa.json`; `make` executes it automatically by default; `--fail-on-warning` makes warnings fail too. Added subtitle pixel overflow, narration/subtitle per-sentence deviation, `astats` clipping checks, `[qa]` threshold configuration, and tuning for static long-shot freeze false positives.
- **Subtitle layout (done)**: burned-in subtitles now use `subtitles.ass`, `PlayRes` equals the output resolution, and `subtitle_size` / margins are real pixels; the portrait overflow issue is fixed.
- **P0-1 rotation metadata (done)**: display vs coded dimensions and rotation tests.
- **P0-3 retries and quality flags (done)**: VLM/LLM/TTS/Whisper retry or fall back; degradations land in `manifest.quality_flags`.
- **P0-8 BGM metadata (done)**: `inputs/bgm/manifest.json`, `manifest.bgm_metadata`, and `reachreel licenses`.
- **P0-4 subtitle safe areas (done)**: platform presets, punctuation/word-aware splitting, pause-weighted timing, hard line limits.
- **P0-7 cross-workdir cache (done)**. VLM retries failed scenes on resume and `make --rebuild` / `analyze --refresh` bypasses local and shared cache reads. TTS caches successful audio by content.
- **P0-9 macOS slice (done)**: UTF-8 subprocesses, `platformdirs` cache, `doctor --format json`, and a Chinese/space-path integration smoke.
- **P1-3 review gate (done)**: `--review-script` writes `script.md` and stops before TTS.
- **P1-4 audio (done)**: two-pass `loudnorm` with single-pass fallback and BGM fade-out.
- Rotation/portrait display resolution fix.
- `render` reuses `manifest.render_settings`.

---

## P0: Correctness and usability (next priority)

If these are not solved, the more features we add, the more likely things break.

### P0-11 Studio workflows and CLI coverage (in progress)

Of 42 commands, one starts Studio and the other 41 have corresponding UI actions. Some advanced options still require the CLI. Start in AI Create and switch to Editing workspace for manual control with the same chat. See [coverage and interactions](DESKTOP_ARCHITECTURE.md#13-cli-and-studio-coverage).

1. **Available workflows** include single import, optional review, local chat for narration, subtitles and volume, cancellation, resume, MP4 playback and saving. Analyze a folder video by video, filter summaries, produce selected items and reopen past batches. Keep Single and Batch drafts separate, search projects, select voices, create profiles from authorized recordings and recheck the environment.
2. **Library selection and joining are available in Studio.** Both layouts support folder import, indexing local copies, duplicate grouping and filtering by quality and theme. Refine selections and production settings by chat, override picks and order, then preview groups and confirm separate outputs, continuous takes or one compilation. Next, benchmark large libraries, improve multi-turn accuracy and recovery guidance. Target eight independent completions among ten beginners and under one minute to start on a ready machine.
3. **Phase three connects production and delivery.** Chat and Production tools share standalone analysis, writing, voiceover, captions, mix, render and QA in both layouts. Adjust captions, audio and output, design and manage voices, compare and approve cuts, and download credits, covers and post copy. Next, extend frame evidence and handoff options. Validate follow-up edits, voice models and output quality on real projects.
4. **Phase four connects settings and advanced tools.** Workspace chat and manual panels share global settings, model selection, Ollama downloads, cache preview and cleanup, single and batch plans, public discovery and input validation. Projects can export translated SRTs. Next, verify interrupted downloads, more editor integrations and service lifecycle in the desktop shell.
5. **Phase five adds follow-up edits, onboarding and recovery.** Refine previews before saving and return to each project's chat in the same tab. Tasks shows queued, paused and stopped work. Confirm several resumptions while preserving selection and narration review. YouTube captions exports separate SRTs. Visual analysis took about 17 min 50 s for a 17 s pendulum clip and 29 min 11 s for an 18.43 s welding clip. The pendulum required an imported script and the welding narration repeated a point. Improve draft recovery, writing and analysis time. Next, measure follow-up accuracy, queue responsiveness and interruption recovery across more footage and observe first-time creators working independently.
6. **Explore creation without footage.** Evaluate optional text or image to video providers. Approve a sample shot before generating the set, then reuse joining, narration and QA. Generation is unavailable today. Training our own video model remains out of scope.

**Workspace layout**

Apply the [layout and interaction rules](DESKTOP_ARCHITECTURE.md#studio-ui-rules) to new features. Review new destinations, modal exceptions and acceptance evidence with the code.

- **P0 implemented.** AI Create starts with a brief, adds a preview with media and shows progress in the conversation. Open Tasks on demand. The editor keeps its resizable sidebar. Switching preserves the playhead, selection, pending suggestions, drafts and active run. Next, test the first video with new users and improve recovery when a model returns no usable narration.
- **P1 in progress.** The left Produce panel exposes 13 actions with links to relevant adjustments. The Media panel offers separate video and editing file imports with localized pickers. Library opens with no selections. Manual and AI picks share a thumbnail strip with drag reordering, edge trimming, middle removal and undo. The editing workspace separates analysis windows from retained clips and supports timeline zoom. Smart selection shows match counts and reasons. Voices brings profiles, cloning, design and reference comparison into one workspace. Library imports matching selections, sets trim ranges and joins clips without narration. Source scene evidence exports as a ZIP. Next, refine ranking and editing handoff.
- **P2 in progress.** Settings, models, cache, plans and capability inspection share a workspace with chat and status in the right sidebar. Desktop startup checks are available. Browser diagnostics and onboarding remain.

**AI Create acceptance.** The final blank-brief runs on scenery, welding and a physics demonstration each passed first-draft review and 20 QA checks. Writing-only comparisons on fixed historical evidence improved from 0/3 to 2/3. Project-scoped automatic edits and connection recovery were verified. Full travel and pendulum videos retained six and five passages respectively. Verified conversational production through QA and combined narration and caption size edits. Whole-film planning, overview sampling and two-pass wording review are available. The ten-minute lesson retained 10 passages and the fifteen-minute documentary retained 12. Next verify 20–30 minute originals, commentary density, continuity and experimental detail. See [browser acceptance](DESKTOP_ARCHITECTURE.md#p0-browser-acceptance).

**macOS desktop preview.** The Apple Silicon test DMG includes a native window, Python and FFmpeg. Setup checks local models and offers downloads, a lightweight profile, system speech and local compilation. On macOS 15.8.3, the installed app processed the 17-second Niagara clip with local models. The initial script was empty. The second build accepted a manually entered line, generated voiceover and captions, passed all 20 QA checks and saved a byte-identical MP4 copy. A separate run with Ollama unreachable completed local compilation. Next, verify a clean Mac without existing models, download recovery, novice workflows, distribution signing and notarization.

### P0-1 Rotation/portrait metadata (done)

- `probe_video` records `coded_width`/`coded_height` plus the swapped display `width`/`height`; `manifest.json` carries both.
- `--height` is documented and logged as display height.
- Tests cover 0°/90°/180°/270°/-90° and square frames.

**Acceptance**: a portrait iPhone clip logs 1080×1920, outputs 1080×1920, and the `manifest` agrees. Passed.

### P0-2 Stage commands (done)

```bash
reachreel script      output/xxx
reachreel voiceover   output/xxx
reachreel subtitle    output/xxx
reachreel mix         output/xxx
reachreel render      output/xxx
reachreel check-video output/xxx

reachreel make output/xxx --only analyze,script
reachreel plan output/xxx --only analyze,script
```

`--only` accepts `probe`, `analyze`, `script`, `voiceover`, `subtitle`, `mix`, `render`, and `check-video`. `analyze` covers the whole analysis: the whole-video profile plus the per-shot pass. The pipeline runs the selected stages in order and shows the next command when an input is missing. `plan` reads probe and cache information without calling models or writing files.

**Acceptance**: editing the script does not require rerunning the VLM; editing subtitles does not require rerunning TTS; every step can be retried independently. Passed.

### P0-3 Error handling and retries (done)

- Ollama VLM/LLM calls retry with backoff; `quality_flags` records `vlm.scene_failed`, `vlm.no_frames`, and `vlm.unparsed`.
- TTS retries each segment and isolates failures as `tts.segment_failed`; only a total TTS failure aborts the stage.
- Whisper retries once, then falls back to the TTS timeline (`asr.fallback`).
- When FFmpeg fails, the full command and stderr tail are preserved.

**Acceptance**: when the network is down / Ollama is dead / a model is missing, the error directly points to "which step, which file, how to fix it". Passed.

### P0-4 Subtitle safe area and line breaking (done)

- `subtitle_preset` supports `douyin` / `reels` / `shorts` / `landscape`; a preset overrides the manual margins in both ASS output and QA.
- CJK splitting prefers punctuation; whitespace languages pack whole words instead of breaking mid-word.
- Cue duration is weighted by character count plus a pause bonus after sentence/clause punctuation.
- `subtitle_max_chars` and `subtitle_max_lines` are hard limits.
- Old-workdir subtitle style migration is documented in CONFIGURATION.

**Acceptance**: 20 randomly sampled cues with no dropped characters, no overflow, and no half-sentence breaks. Covered by unit tests and the integration smoke.

### P0-5 QA gate (done)

Implemented:

- final cut/stream/duration/audio-video sync;
- integrated loudness, true peak;
- `astats` peak / full-scale sample ratio / Flat factor clipping checks;
- black frames, frozen frames; freeze detection compares against source-footage motion, so static long shots are no longer false-flagged;
- subtitle cue count, characters per line, line count, timing, overlaps, boundaries, per-cue duration;
- actual rendered subtitle overflow detection: render onto a black background with the real libass style and measure pixel margins with `bbox`;
- per-sentence text/timing deviation between narration and subtitles;
- narration speed, narration end position;
- BGM file, burned-in/soft subtitle mode;
- writes `qa.json`; `make` executes it by default; `check-video --fail-on-warning` makes warnings fail too;
- thresholds via `[qa]` configuration; `check-video --config` can override; `qa.json` records the actual thresholds.

**Acceptance**: a good cut returns 0, and a bad cut can be traced to a specific check; tuning thresholds no longer requires code changes.

### P0-6 Tests and CI (done)

- scene detection fixtures: `tests/integration/test_scenes.py` builds a three-colour clip with cuts at 2 s / 4 s and asserts the reported boundaries, the `min_len` merge, and the `max_len` split;
- subtitle character-preservation property test;
- timeline boundary tests: empty list, no scenes, unknown scene id, overlong narration logs a warning instead of raising, clips shorter than `tail_padding`, and the no-speed-up case; the real `atempo` rewrite is covered by `tests/integration/test_timeline.py`;
- mix filter graph unit tests: `mix_filter_graph()` is pure string construction; tests cover narration-only, ambient-only, BGM-only, both side-chains, zero ambient volume, and duck-ratio clamping;
- `render` reuses manifest settings: `_workdir_context` merging is covered, including that CLI flags still win;
- stage command smoke test: the smoke chain runs `voiceover` / `subtitle` / `mix` / `render` / `check-video` / `licenses` as separate commands on a non-ASCII, space-containing workdir;
- QA SRT parsing/exit code tests, plus QA threshold, astats parsing, subtitle margin, per-sentence alignment, and `--only` parsing tests;
- The `make --only` reuse smoke test (`tests/integration/test_smoke.py::OnlyReuseTest`) compares hashes for `scenes.json`, `narration.wav`, and `subtitles.srt` across runs that select `voiceover`, `mix,render`, or `check-video`.
- no audio track / mono / 5.1 at probe level (`probe_video` reports 0 / 1 / 6 channels) and rotation end to end (90° / 180° / 270° clips written with `-display_rotation`, asserting coded vs display size);
- GitHub Actions runs lint, unit tests, and model-free integration fixtures covering resume, scenes, timeline, and editing export on macOS.

**Acceptance**. PR checks include lint, unit tests, and the selected media integration tests. Use `REACHREEL_INTEGRATION=1` to run the full integration suite locally.

### P0-7 Cache keys and cross-workdir reuse (done)

- The shared VLM cache uses the video fingerprint, analysis settings, and scene frame contents to identify reusable results.
- TTS audio is keyed by text and active synthesis settings.
- The optional shared root defaults to the platform cache dir; `cache_dir` overrides it.
- Workdir caches remain the primary visible artifacts, and the shared cache is merged into them.
- `reachreel cache info` and `cache clean --yes` inspect and remove the shared cache.

### P0-8 BGM metadata (done)

- `inputs/bgm/manifest.json` carries title, author, source URL, license, duration, and mood tags.
- `mix` copies the matching entry into `manifest.json` as `bgm_metadata`.
- `reachreel licenses <workdir>` writes `licenses.md` for publishing review.

### P0-9 Cross-platform correctness (macOS slice done; Windows pending)

See [DESKTOP_ARCHITECTURE.md §9](DESKTOP_ARCHITECTURE.md).

Done on macOS:

- `util.run` subprocesses use UTF-8 with replacement;
- the shared cache uses `platformdirs` (`~/Library/Caches/reachreel`) with a legacy-directory fallback;
- `doctor --format json` exposes the availability matrix;
- the integration smoke runs from a Chinese/space path and burns subtitles.

Remaining for Windows/desktop:

- resolve the workspace from packaged desktop apps (`.app` / `.exe`);
- split extras (`accel-mlx` / `cpu` / `gui`);
- ship a subsetted Chinese font + `fontsdir`;
- prefer the app-bundled FFmpeg binary;
- replace MLX TTS/ASR with cross-platform engines (P2-1).

**Acceptance**: non-ASCII filenames and paths containing spaces can run through to `<source_stem>_narrated.mp4` on all three platforms. macOS passes today; Windows waits for P2-1.

### P0-10 Code language and string externalization

See [LOCALIZATION.md](LOCALIZATION.md).

- code comments/logs/CLI/errors are English; Python source has 0 CJK, Chinese exists only in `prompts/` and `locales/`, so enable the CJK lint in CI;
- `i18n.py` + `locales/{en,zh-CN}.toml`; externalize user-visible strings as `t()`;
- change events/errors to "code + params + current-language msg" so the CLI and the panel can use different languages;
- docs are bilingual: README, CHANGELOG, user docs, and engineering docs all have Chinese and English versions; user docs are Chinese-authoritative, engineering docs English-authoritative.

See [LOCALIZATION.md §4](LOCALIZATION.md) (split table / migration steps / banner / sync rules / CI / effort).

**Acceptance**: `doctor` / error messages / panel copy are each correct under `--ui-language en` and `--ui-language zh-CN`; both catalogs have identical keys.

---

## P1: Quality improvements (determine whether the final cut looks good)

### P1-8 macOS distribution

Reuse Studio in a Tauri shell on Apple Silicon first. Verify a signed, notarized installer on a clean Mac, model size and storage disclosure, resumable setup, background jobs and project preservation on upgrade. Then integrate folder production, presets and model management before expanding to Windows.

### P1-1 TTS upgrade

- Done. Qwen3-TTS, including `CustomVoice`, `VoiceDesign`, and optional reference-audio cloning with authorized samples.
- Done. `script.json` supports per-segment `voice`, `instruct`, and `speed` controls.
- Add IndexTTS2 and Ming-3.0 TTS.
- voice preview/selection;
- pronunciation dictionary for polyphonic characters/proper nouns;
- more natural pauses at sentence ends;

**Goal**: Chinese naturalness clearly better than Kokoro, natural enough for a finished narration track.

### P1-2 VLM scene understanding upgrade

The [video analysis and cutting development guide](VIDEO_ANALYSIS_AND_CUTTING.md) records the active implementation, candidate review rules, and evaluation order.

- done: representative-frame deduplication — near-identical keyframes are dropped before the VLM call, so a static long shot sends one frame instead of three;
- instead of uniform frame sampling, choose representative frames by "visual change/motion intensity";
- in-scene action recognition (jumping, turning, water flow direction);
- deduplication: merge descriptions of similar scenes;
- support video clip input (Qwen3-VL video / other local video models);
- subject tracking in frame to reduce generic labels like "tourist" and "child".

**Goal**: summaries for 12 scenes are no longer all alike, and can describe specific actions and spatial relationships.

### P1-3 Script quality

**Initial implementation.** Whole-video analysis guides the approach, focus, text budget, and fallback for creator footage. Review results on real footage before refining the use of original speech and adding reusable narrator profiles. See [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md) for editorial acceptance tests.

- Done. `--review-script` writes `script.md` with linked scene evidence and flags missing evidence before voiceover.
- Done. Narration presets include `oral`, `casual`, `literary`, `documentary`, and `commentary`.
- Done. `review.md` flags measured voiceover segments that exceed their linked scene budgets.
- Check factual claims against individual pieces of scene evidence or facts supplied in `brief`.
- proper-noun whitelist (from `brief`);
- first-3-second hook;
- use measured TTS duration to improve the initial script length budget;
- first-3-second hook quality metrics.

### P1-4 Audio quality

- Done: two-pass `loudnorm` (measure first, then linear normalization) with a single-pass fallback;
- Done: BGM fade-out over `bgm_fade_seconds`;
- BGM structure-aware ducking (different depth for intro/chorus);
- ambient denoising/wind noise removal;
- Demucs separation of vocals/ambient audio to avoid the original speech clashing with the narration;
- optional "keep ambient audio only, drop the original speech".

### P1-5 Subtitle upgrade

- Done: portrait/landscape safe-area presets (`subtitle_preset`);
- Done: white text + black outline as the default look (`subtitle_render = "outline"`, `subtitle_outline`), with the old translucent box selectable as `background` (`subtitle_box_padding`) and plain white text as `plain`;
- per-character/per-word highlighting (karaoke);
- bilingual subtitles;
- subtitle templates: bottom bar, top title, name tags;
- portrait safe-area presets (Douyin/Reels/Shorts);
- SRT/ASS dual output;
- subtitle editor (local web).

### P1-6 Render upgrade

- `h264_videotoolbox` / `hevc_videotoolbox` hardware encoding;
- 4K / 10-bit / HDR (requires tone mapping);
- smart vertical reframing (face/subject tracking);
- intro/outro/title cards/progress bar;
- transitions (fade in/out, cross dissolve);
- Done. Export a cover from kept source footage with `reachreel prepare-post`.
- multi-platform master presets (Douyin/Xiaohongshu/Bilibili/YouTube).

### P1-7 Batch, media catalog, and project management

See [Media catalog and selection](MEDIA_CATALOG_AND_SELECTION.md) for the three-tier triage funnel (`scan` / `pick`) and `catalog.json` schema, and [Development §5.12](DEVELOPMENT.md) for the shared CLI output-directory confirmation convention.

- `reachreel scan <dir>` and `reachreel pick <catalog_dir>` (fast Tier 0 technical screening, duplicate grouping, Tier 1 semantic indexing, theme selection, and NLE/production handoff);
- Shipped. `reachreel make` produces one narrated video per entry in a saved selection or a folder of footage. It reports progress and failures, reuses finished jobs, and resumes pending stages;
- Implemented. `run` can join creator-selected files and ranges into one video or opt in to automatic grouping of related takes. See [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md).
- watch folders and process new footage automatically;
- project file (`project.json`) storing footage, script, style, BGM;
- Background task queue and estimated time remaining.

---

## P2: Platform and productization

### P2-1 Cross-platform

- Windows / Linux;
- CUDA / ROCm / CPU backends;
- non-Apple TTS: Piper and Kokoro ONNX;
- non-Apple VLM: cross-platform Ollama is enough, but needs testing.

### P2-3 Additional distribution channels

Evaluate pipx, Homebrew and Docker after the macOS package.

### P2-4 Extensions and trusted distribution

See [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md). Validate a versioned analyzer with the local production workflow first. Signed packs can be tested locally; remote catalogs and automatic updates are later milestones, not prerequisites for the core release. Optional model endpoints and supported installed CLI adapters are a separate text-first pilot; they do not wait for the updater or extension catalog. Executable third-party packages and private-project protection have separate release gates.

### P2-5 Delivery and editing handoff

- export to Jianying/CapCut drafts;
- Done. Draft title options and a description with `reachreel prepare-post` or `make --prepare-post`.
- generate tags and a photo album from selected stills.

`reachreel export` provides editing bundles with Premiere Pro / DaVinci Resolve XML and FCPXML timelines, plus separate media and caption files for Jianying and CapCut.

---

## Not recommended now

These would significantly increase complexity with little current payoff:

- local music generation models (slow, unstable quality; CC0 BGM is more reliable);
- lip sync / digital humans;
- a full non-linear editing timeline;
- training our own video generation models.

---

## Suggested version milestones

### v0.2 — Shippable (released as 0.2.0)

- P0-1 through P0-4;
- stage commands;
- subtitle safe areas;
- basic QA;
- tests filled in.

### v0.3 — Good-looking

- TTS upgrade;
- VLM representative frames/deduplication;
- script style presets + human review;
- two-pass loudnorm;
- subtitle templates;
- portrait presets.

### v0.4 — Easy to use

- Folder watching;
- Studio project browsing;
- project files;
- model management;
- initial cross-platform support.

### v1.0 — Distributable

- plugin-based providers;
- Homebrew/DMG/pipx;
- complete docs + sample footage;
- stable QA/regression tests;
- a clear license/media compliance process.

---

## Contribution priorities

If you want to contribute, the most welcome areas are:

1. **Testing**: regression tests for scene detection, subtitles, timeline, and mixing;
2. **Subtitles**: line breaking, safe areas, per-character highlighting;
3. **TTS providers**: IndexTTS2 / Piper;
4. **VLM representative frames**: motion/change-based frame selection;
5. **QA**: black frames, freezes, clipping, overflow;
6. **Docs**: tuning case studies from more real footage.

Before submitting, please run:

```bash
uvx ruff check src/reachreel tests
python -m unittest discover -s tests -v
reachreel doctor
```
