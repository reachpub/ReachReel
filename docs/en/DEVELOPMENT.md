**English** | [简体中文](../zh-CN/DEVELOPMENT.md)

# Development

This document is for people who want to change code, add features, or troubleshoot problems. For usage, see [USER_GUIDE.md](USER_GUIDE.md); for configuration, see [CONFIGURATION.md](CONFIGURATION.md).

---

## 1. Design goals

ReachReel is not "yet another do-everything video editor" but a **readable, modifiable, recoverable** local pipeline:

- every stage has explicit input/output files;
- intermediate artifacts are reusable, and editing the script only reruns the affected stages;
- run the default production workflow locally, without an account or network access once provisioned;
- first make "watch the footage → write the script → voiceover → subtitles → mix → final cut" work end to end, then add capabilities incrementally;
- keep the codebase within a maintainable size, and do not pile on frameworks for features.

---

## 2. Overall architecture

### Product architecture and ownership

ReachReel is a desktop-first video production system, not a general timeline editor. The default product remains a working offline path from user footage to a reviewable script, a checked final video and editable delivery assets. The professional workflow adds control over evidence, revision and handoff, not a separate engine. Topic-led production and long-form recap can later add their own input and planning strategies while reusing production stages; neither is required for the core migration.

| Boundary | Product responsibility |
|---|---|
| **Local experience** | CLI and Studio expose select → analyze → review/edit → produce → check → deliver. A desktop shell reuses Studio rather than introducing a second project store. |
| **Application runtime** | Shared typed capabilities dispatch through the proposed Python `apcore` runtime. The job coordinator owns stage connections, source identity, job locks, input resolution, resume and artifact commit. The director proposes a typed plan; it does not execute it. |
| **Production** | Analyzers propose evidence and cuts; provider adapters perform inference; executors realize approved stages. ReachReel owns evidence validation and QA. Built-ins must complete the core workflow without downloads beyond installation/model provisioning. |
| **Durable state** | The work directory remains authoritative for each job. Installed extensions and their grants are machine state, not job state. A job records the exact extension versions and settings fingerprints it used; updates do not change historical provenance. |
| **Distribution** | The application and extensions have independent, signed releases. Download and activation are separate from production jobs; neither needs access to project media. |
| **Delivery** | Export the finished video, subtitles and editable assets for use in another editor. ReachReel does not manage publishing accounts or schedules. |

This repository owns ReachReel's architecture and implementation contracts: [Capability runtime](CAPABILITY_RUNTIME.md) covers the CLI/Studio migration, [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md) defines the extension interfaces and installation flow, and [Desktop architecture](DESKTOP_ARCHITECTURE.md) covers the local panel and service. The [Roadmap](ROADMAP.md) records priorities. Put sprint checklists in issues or in a local work plan rather than duplicating architecture. Never commit credentials or signing keys.

### Current production pipeline

The following diagram describes the existing execution path, not the proposed extension system.

```mermaid
flowchart LR
    V["Video"] --> P["probe_video"]
    P --> S["detect_scenes"]
    S --> F["extract_frames"]
    F --> VLM["analyze_scenes<br/>Ollama qwen3-vl"]
    VLM --> SC["generate_script<br/>Ollama qwen3"]
    SC --> TTS["synthesize_segments<br/>Kokoro / MLX"]
    TTS --> TL["place_segments<br/>build_narration_track"]
    TL --> ASR["mlx-whisper<br/>speech windows"]
    ASR --> SUB["build_subtitles<br/>SRT"]
    TL --> MIX["mix_audio<br/>BGM + ambient + narration"]
    SUB --> R["render<br/>libass + x264"]
    MIX --> R
    R --> OUT["video_narrated.mp4"]
```

Entry point: `src/reachreel/cli/root.py` (Click + `apcore_kit.cli` over `src/reachreel/capabilities/`). Orchestration: `src/reachreel/pipeline/` (`Pipeline`, `production_service`, `edit_service`, `delivery_service`). See [CAPABILITY_RUNTIME.md](CAPABILITY_RUNTIME.md) for the plugin architecture.

### Stage order

```text
prepare_scenes
  ├─ probe_video
  ├─ detect_scenes
  └─ extract_frames
understand
  └─ analyze_scenes
write_script
  ├─ generate_script
  └─ write_script_md (review gate)
make_voice
  └─ synthesize_segments
make_timeline
  ├─ place_segments
  └─ build_narration_track
make_subtitles
  └─ build_subtitles
make_mix
  ├─ pick_bgm
  ├─ prepare_bgm_loop
  └─ mix_audio
render_final
  └─ render
write_manifest
write_review
qa
  └─ run_qa
```

---

## 3. Module map

| File | Responsibility | Key functions/classes |
|---|---|---|
| `src/reachreel/cli/root.py` | Click + `apcore_kit.cli` CLI root, global options, exit codes | `main`, `build_cli` |
| `src/reachreel/capabilities/` | `apcore 0.35` runtime, `FeaturePlugin` host, built-in feature plugins, Studio worker | `create_runtime`, `BUILTIN_PLUGINS` |
| `src/reachreel/core/config.py` | Config dataclasses, TOML, environment variables, precedence | `Settings`, `Settings.load` |
| `src/reachreel/core/util.py` | Subprocesses, ffprobe, JSON, timestamps | `run`, `ffprobe_json`, `ffmpeg_full`, `srt_timestamp` |
| `src/reachreel/core/paths.py` | Platform config file and data root, outside the code checkout | `config_path`, `data_root` |
| `src/reachreel/core/cache.py` | Shared cache paths, video fingerprint, cleanup | `cache_root`, `video_key`, `cache_stats`, `clean_cache` |
| `src/reachreel/i18n/__init__.py` | CLI/UI language negotiation and message catalog | `t`, `set_language`, `negotiate_language` |
| `src/reachreel/prompts/__init__.py` | Prompt-pack and content-catalog loader | `load_prompt`, `load_content`, `text` |
| `src/reachreel/prompts/{zh,en}/` | Language-specific prompts and fallback data | `profile.txt`, `vlm.txt`, `script.txt`, `style.txt`, `messages.toml` |
| `src/reachreel/domain/models.py` | Shared domain models | `VideoInfo`, `Scene`, `NarrationSegment`, `Cue`, `QualityFlag` |
| `src/reachreel/domain/profile.py` | Whole-video profile model shared by the adapter, the orchestrator and the writer | `VideoProfile`, `GENRES`, `NARRATION_STRATEGIES` |
| `src/reachreel/domain/timeline.py` | Narration placement, global speed-up, narration track | `place_segments`, `build_narration_track` |
| `src/reachreel/engines/vlm.py` | Ollama OpenAI-compatible client, per-shot analysis prompt, cache | `OllamaClient`, `analyze_scenes` |
| `src/reachreel/engines/profile.py` | Whole-video analysis prompt: genre, viewer, narration approach | `analyze_profile`, `profile_frame_count`, `profile_timestamps` |
| `src/reachreel/engines/tts.py` | Kokoro / say synthesis, text chunking, cache | `KokoroEngine`, `SayEngine`, `synthesize_segments` |
| `src/reachreel/generation/script.py` | Script writing, compression/expansion, fallback | `generate_script` |
| `src/reachreel/media/scenes.py` | Video probing, scene detection, frame extraction | `probe_video`, `detect_scenes`, `extract_frames` |
| `src/reachreel/media/subtitles.py` | Whisper transcription, speech windows, SRT, ASS layout | `cues_from_timeline`, `build_subtitles`, `write_ass` |
| `src/reachreel/media/audio.py` | BGM selection/looping, catalog metadata, license export, sidechain ducking, loudness | `pick_bgm`, `mix_audio`, `bgm_metadata`, `bgm_license_markdown` |
| `src/reachreel/media/render.py` | Scaling/frame rate, burned-in/soft subtitles, muxing | `render`, `subtitle_style` |
| `src/reachreel/media/edit_export.py` | Clean video encoding and editor XML serialization | `write_edit_bundle` |
| `src/reachreel/pipeline/orchestrator.py` | Stage orchestration, caching, manifest, doctor | `Pipeline`, `doctor`, `doctor_report` |
| `src/reachreel/pipeline/stage_inputs.py` | Shared input verification for orchestration and standalone QA | `StageInputs` |
| `src/reachreel/pipeline/qa.py` | Final-cut quality gate | `run_qa`, `print_report`, `parse_srt` |
| `scripts/check_commit_messages.py` | Conventional Commits validator shared by the pre-commit hook and CI | `validate`, `messages_in_range` |
| `scripts/apdev_charset.json` | Charset for `apdev check-chars`: ASCII + emoji + CJK punctuation, Chinese ideographs illegal | — |
| `scripts/check_config_docs.py` | Configuration surface: `Settings` ↔ `config.example.toml` ↔ both `CONFIGURATION.md` | `settings_fields`, `compare` |
| `scripts/check_changelog.py` | `CHANGELOG.md` / `CHANGELOG.zh-CN.md` structural parity | `parse`, `compare`, `main` |

---

## 4. Data formats

All intermediate files live under `workdir/` and use UTF-8 JSON.

### 4.1 `profile.json`

The whole-video analysis. It is written before any shot is read and drives every later wording decision.

```json
{
  "schema_version": 1,
  "inputs_key": "…",
  "video": {"path": "/abs/path/video.mp4", "duration": 60.371973, "...": "..."},
  "profile": {
    "genre": "scenery",
    "subject": "a park fountain on a lake",
    "viewer": "someone scrolling short videos",
    "intent": "slow down and watch the water",
    "tone": "calm, unhurried",
    "narration_strategy": "observe",
    "avoid": ["restating every shot", "bright exclamations"],
    "summary": "A summer afternoon around a park lake fountain."
  }
}
```

- `genre` is one of `scenery`, `vlog`, `craft`, `food`, `event`, `portrait`, `city`, `wildlife`, `other`.
- `narration_strategy` is one of `describe_action`, `observe`, `narrate`, `inform`, `silent`. It selects the wording rule the script stage applies and the evidence gate it uses; `observe` and `narrate` are checked structurally instead of clause by clause because they describe appearance rather than asserting a timed action, and `silent` writes no narration at all.
- `inputs_key` covers the prompt version, source identity, vision model, frame width, content language, and brief. A change reuses nothing.
- An unavailable model writes `"status": "unavailable"` with the same `inputs_key` and the script stage falls back to scene-by-scene wording. `--rebuild` or `reachreel analyze --refresh` retries.
- The file is human-editable. Editing it changes the script stage's recorded inputs, so the next `make` rewrites the script even though no setting changed.

### 4.2 `scenes.json`


```json
{
  "video": {
    "path": "/abs/path/video.mp4",
    "duration": 92.891667,
    "width": 3840,
    "height": 2160,
    "fps": 59.94,
    "has_audio": true,
    "audio_channels": 2,
    "audio_sample_rate": 44100,
    "rotation": 0.0,
    "coded_width": 3840,
    "coded_height": 2160
  },
  "scenes": [
    {
      "id": 1,
      "start": 0.0,
      "end": 7.74,
      "frames": ["/abs/workdir/frames/scene_0001_00.jpg"],
      "summary": "观光船靠近尼亚加拉瀑布，游客穿雨衣观景",
      "details": ["白色水雾", "绿色河水", "阴天"],
      "mood": "壮阔",
      "place": "尼亚加拉瀑布",
      "hint": "从水雾和船的行进角度写",
      "subjects": ["游客", "观光船"],
      "actions": ["乘船靠近瀑布"],
      "duration": 7.74
    }
  ]
}
```

- `width` / `height` are the **display resolution**: if the video carries 90°/270° rotation metadata, width and height are swapped.
- `coded_width` / `coded_height` are the encoded frame size before rotation is applied; `0` means an old work directory that predates these fields.
- `frames` are absolute paths.
- When available, `frame_times` gives decoded source timestamps in the same order as `frames`. `timed_actions` contains action candidates with source ranges and two 1-based evidence frame numbers. See [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md) for the contract and evaluation procedure.
- `visibility` is optional and scoped to one visually anchored subject per analysis window. Its 1-based frame references address `frames`. An action can also carry optional `refinement.start` and `refinement.end` evidence brackets in source seconds. Refinement preserves the candidate's coarse range.
- When present, `visibility.short_track` records additional decoded source times around the first loss. A short-track `box` marks a visible subject. An `occluded` row records `predicted_box`, `blocker_box`, and blocker evidence. Box edges are normalized to 0–1000 and ordered left, top, right, bottom. These samples leave the original frame numbering intact.
- `visibility.frame_exit` is an optional event for a measured crossing of one physical frame edge. It records the verified `anchor` and normalized `anchor_box`, the `edge`, the adjacent decoded bracket `before` and `after`, a sustained-clearance frame at `clear_at`, and the number of supporting edge strips. Subdivided windows store it on the relevant `shot_visibility[].visibility` track. These fields use the source clock.
- `visibility.frame_return` is optional on the later of two adjacent analysis windows within one shot. It references `exit_scene`, `exit_anchor` and `exit_clear_at`. `clear_before`, `before` and `after` bracket the return through the same edge, and `verified_at` and `verified_box` identify the later identity witness. `supporting_strips`, `matched_features` and `evidence` describe the checks. All timestamps use the source clock and the box uses normalized edges. The boundary cache keys include both windows and the entry search seed. A failed optional model review is retried on reanalysis.
- Optional `timed_actions[].supported_release_evidence` records the visual support, `held_at`, `tracked_from`, `visible_opening`, `clear_at`, and `clearance_evidence`. The object and grip boxes use normalized image coordinates. The motion bracket describes the visible fingers, and the later frame confirms clearance. Cut projection requires the full witness range. Narration can start from `visible_opening.after`.
- A visible short-track row may also record the `blocker_box` used to isolate an observed trailing fragment from an oversized location proposal.
- A knife pass can set `timed_actions[].completion` to `blade_clear`. Its refined completion requires adjacent decoded samples showing the same blade in contact and then clear. The crop moves between verified subject positions to keep the workpiece, hand, and blade in the review frame.
- `inputs_key` records the source and the settings used for scene detection and frame extraction. A run that selects the VLM stage can refresh older `scenes.json` files that lack the key.
- VLM fields may be empty; the script stage has a fallback.

### 4.3 `vlm_cache.json`

```json
{
  "settings": "<settings-hash>",
  "scenes": {
    "<scene-hash>": {
      "summary": "...",
      "place": "...",
      "subjects": [],
      "actions": [],
      "details": [],
      "mood": "...",
      "narration_hint": "...",
      "raw": "..."
    }
  }
}
```

- `settings` fingerprints the VLM endpoint, content language, model, prompt and its version, frame width, deduplication threshold, and `brief`.
- Each scene key fingerprints the scene ID, time bounds, and ordered frame contents. This lets different work directories reuse results for the same inputs.
- The cache stores successful results. A later run can retry failed or degraded scenes, including missing frames and unparsed model responses. Older cache keys are rebuilt on use.
- `analyze --refresh` and `make --rebuild` bypass work directory and shared cache reads. Successful results can populate the caches again.

### 4.4 `script.json`

```json
{
  "content_language": "zh",
  "segments": [
    {
      "id": 1,
      "scene_ids": [1, 2, 3],
      "text": "水声越来越大，船正往瀑布腹地开。",
      "audio_path": "",
      "duration": 0.0,
      "start": 0.0,
      "end": 0.0,
      "tts_speed": 1.0
    }
  ]
}
```

- `text` is a human-editable field;
- `audio_path` / `duration` / `start` / `end` / `tts_speed` are filled in by later stages;
- `scene_ids` determines which scene the narration is anchored to.
- Generated scripts also record `video_profile` (the whole-video analysis the wording followed), `generation.inputs_key` (the writing inputs, including that profile) and `generation.segments_key` (the generated segments). These hashes let a normal resume update a generated script when inputs change while preserving a manually edited one. Scripts from older versions remain reusable when the content language matches.

The draft prompt lists eligible whole scene facts by evidence ID. An ID-only response selects the fact and its scene, and ReachReel builds the segment and its source witnesses from the local analysis. The catalog is scoped to one draft request. Unknown IDs and selections that also supply text are rejected. Selected facts retain their wording through compression and polish, and must fit the timeline. Free-text replies still undergo the existing checks.

When a draft exceeds the character budget or does not fit its scenes, the compression pass selects whole clauses by their original indexes. ReachReel reconstructs the text and scene links from the draft, then applies the usual evidence and timing checks.

For generated narration without a brief, a shorter compression reply can give a previously excluded evidence-ID fact another chance. ReachReel keeps already selected action witnesses, then fills any remaining space with compatible draft lines. The original wording, scenes, and total budget still apply. Observation-style narration keeps the existing selection order.

An invalid quote is ignored and logged with its position in the review response. A segment can pass when its remaining valid citations, independently timed facts, and verified paraphrases cover every clause. For a review row with a valid structure, ReachReel can supply an omitted citation when a complete clause matches a whole timed fact in a linked scene. The citation uses the surviving source occurrence. Other clauses still require valid citations or the usual action paraphrase review. Local additions are logged with `result=local_exact_citations`.

ReachReel preserves the openings of accepted compound lines when saving the script. Similar wording can describe separate actions, even in the same scene and without timed witnesses. Repeated background can remain in the generated script and can be edited during review.

Script-stage warnings on stderr identify the `stage`, `segment_id`, `scene_ids` and `reason` for a rejected line. The segment ID identifies its row in the draft before the saved script is renumbered. A batch warning uses a dash for identifiers it cannot assign. An empty body can include Ollama's `finish_reason`, such as `length`, when available. The fallback warning records which source supplied the final lines. These records omit prompts and draft text and also appear with `--format json`.

### 4.5 `timeline.json`

```json
{
  "segments": [
    {
      "id": 1,
      "scene_ids": [1, 2, 3],
      "text": "...",
      "audio_path": "/abs/workdir/tts/seg_001_abcd1234.wav",
      "duration": 7.28,
      "start": 0.7,
      "end": 7.98,
      "tts_speed": 1.0
    }
  ],
  "total_chars": 203
}
```

### 4.6 `manifest.json`

For a [Studio import](DESKTOP_ARCHITECTURE.md), `video.path` points to the copy under `source/`. The optional `studio_import.review_script` boolean preserves the review preference when Studio resumes before script generation. It has no effect on media cache keys or CLI continuation.

Key fields:

```json
{
  "schema_version": 2,
  "video": { "...": "same as scenes.json" },
  "workdir": "...",
  "output": "...",
  "settings": {
    "vision_model": "...",
    "llm_model": "...",
    "tts_engine": "kokoro",
    "voice": "zf_xiaoxiao",
    "subtitle_model": "...",
    "bgm": "...",
    "burned_subtitles": true
  },
  "render_settings": {
    "output_height": 1920,
    "output_fps": 30,
    "crf": 20,
    "subtitle_size": 56,
    "subtitle_render": "outline",
    "subtitle_outline": 0.0,
    "subtitle_box_padding": 0.0,
    "subtitle_size_unit": "px",
    "subtitle_layout": "ass",
    "subtitle_max_chars": 14,
    "subtitle_margin_v": 220,
    "burn_subtitles": true
  },
  "settings_snapshot": {
    "ollama_url": "http://localhost:11434",
    "vision_model": "qwen3-vl:8b-instruct",
    "llm_model": "qwen3:30b-instruct",
    "voice": "zf_xiaoxiao",
    "tts_engine": "kokoro",
    "...": "full Settings snapshot for stage commands to restore from"
  },
  "bgm_source": "/abs/inputs/bgm/ski-ukulele.mp3",
  "bgm_metadata": {
    "file": "ski-ukulele.mp3",
    "title": "...",
    "author": "...",
    "source": "https://...",
    "license": "CC0-1.0"
  },
  "cache": {
    "enabled": true,
    "dir": "/Users/you/.cache/reachreel",
    "video_key": "5c1f..."
  },
  "quality_flags": [
    {
      "code": "asr.fallback",
      "params": {"engine": "mlx-whisper", "model": "..."},
      "severity": "warning"
    }
  ],
  "scenes": 12,
  "narration_segments": 5,
  "narration_chars": 146,
  "narration_seconds": 33.4,
  "timeline": [],
  "elapsed_seconds": 220.6,
  "analysis_elapsed_seconds": 48.312,
  "qa": {
    "pass": 17,
    "warn": 0,
    "fail": 0,
    "status": "pass",
    "exit_code": 0
  }
}
```

`settings_snapshot` holds the latest job settings for the next command. In schema version 2, `render_settings` records the settings of the last successful render for QA. Only a successful render updates it. Legacy manifests still supply their saved settings when a stage resumes. The optional `mix_loudness` is the target in LUFS used for the last completed mix. On older jobs, recover it from the last render when a mix is pending, or from saved settings otherwise. A render copies this value into `render_settings.loudness`.

`artifact_inputs` records stage input fingerprints, plus the published movie and hard-subtitle sidecar for a successful render. Media identities use the sampled video fingerprint and modification time. The TTS scene fingerprint covers timing and duration, so a change to a scene description alone does not invalidate narration timing. Standalone QA and the pipeline share these checks through `StageInputs`; legacy work directories use available fingerprints and modification times until their stages run again.

`subtitle_translations` maps a target-language tag to the relative SRT filename (`file`), the original SRT fingerprint (`source_key`), and the Ollama model (`model`). The exporter validates the complete translation before publishing the file and updating that record. These snapshots are outside the render and QA stage inputs. See [subtitle language validation](LANGUAGES.md#subtitle-translation-validation).

When `make` updates saved production settings, each successful stage records any remaining stages in `pending_settings_stages`. A retry can finish those stages with the saved settings after an interruption. Each stage clears its entry when it finishes.

`analysis_elapsed_seconds` measures the latest successful `analyze` stage, from capturing inputs through the whole-video pass, technical scene preparation, and per-shot visual analysis, using a monotonic clock. It includes cache checks and survives later manifest updates by other stages. Older manifests can omit it. `analyze --format json` returns this stage measurement as `elapsed_seconds`.

`quality_flags` records degradations that did not stop the run. Current codes:

| Code | Meaning |
|---|---|
| `vlm.scene_failed` | One scene failed after retries; its summary came from the fallback. |
| `vlm.no_frames` | No keyframe was available for a scene. |
| `vlm.unparsed` | The VLM returned text that was not valid JSON. |
| `tts.segment_failed` | One segment failed after retries and was skipped. |
| `asr.fallback` | Whisper was unavailable or failed; subtitle timing fell back to the TTS timeline. |
| `asr.empty` | Whisper returned no cues while `subtitle_text = "asr"`. |
| `qa.warn` / `qa.fail` | The QA gate reported warnings or failures. |

`bgm_metadata` is copied from `inputs/bgm/manifest.json` when the track exists in the catalog; `reachreel licenses <workdir>` renders it as `licenses.md`.

### 4.7 Other files

| File | Description |
|---|---|
| `profile.json` | Whole-video analysis: genre, viewer, tone, narration approach |
| `audio_profile.json` | Optional travel-mode source audio profile (loudness curve, energy trend, peak window, speech cues, `inputs_key`); indexed in `manifest.json` `files.audio_profile` and tracked by `script`/`mix` |
| `travel_arc.json` | Optional travel-mode continuous-take arc summary, mood progression, peak window, and curated scene IDs; indexed in `manifest.json` `files.travel_arc` and tracked by `script`/`mix` |
| `frames/*.jpg` | Keyframe for each scene |
| `tts/seg_XXX_<hash>.wav` | Per-segment voiceover, 48k mono |
| `narration.wav` | Full-length narration track, including silence gaps |
| `bgm_loop.wav` | BGM looped to the video length |
| `mix.wav` | Final mix |
| `subtitles.srt` | Subtitles (soft-subtitle/compatible) |
| `subtitles.<language>.srt` | Optional translated SRT with original cue timings, indexed in `manifest.json` under `subtitle_translations` |
| `subtitles.ass` | Burned-in subtitle layout, `PlayResX/Y` = output resolution |
| `script.md` | Human-readable script preview for the review gate |
| `qa.json` | QA gate results |
| `evidence/rendered-cuts-*/` | Playable cut and trim excerpts from a specific `<source_stem>_narrated.mp4` revision, indexed by `rendered_cut_evidence` in the manifest |
| `licenses.md` | BGM license list exported by `reachreel licenses` |
| `<source_stem>_narrated.mp4` | Final cut with its path recorded as `output` in `manifest.json` |
| `edit/` | Optional editing bundle with a relative file inventory in `edit/manifest.json` |

### 4.8 Shared cache (optional)

The cross-workdir cache is separate from the work directory:

```text
~/Library/Caches/reachreel/   # platform cache dir; legacy ~/.cache/reachreel is reused
├── vlm/<video_key>.json   # VLM results keyed by a sampled video fingerprint
└── tts/<hash>.wav         # segment audio keyed by engine/model/voice/speed/text
```

The VLM file reuses the `vlm_cache.json` schema. `cache_dir` changes the root; `cache_enabled = false`, `REACHREEL_CACHE=0`, or `--no-cache` disables it. `reachreel cache info` and `cache clean --yes` inspect and remove it.

---

## 5. Key algorithms

### 5.1 Scene detection

`scenes.detect_scenes`:

1. Find hard cuts using FFmpeg's scene score:

   ```bash
   ffmpeg -i video -filter:v "select='gt(scene,0.32)',showinfo" -an -f null -
   ```

2. Parse `pts_time:` from stderr.
3. Add head and tail boundaries to get the raw intervals.
4. Split intervals longer than `max_scene_seconds`.
5. Try to merge intervals shorter than `min_scene_seconds` with the previous interval.
6. When there are more than `max_scenes`, merge evenly.
7. If there are no intervals at all, fall back to one full-length scene.

> PySceneDetect is not used today, and there is no in-scene motion clustering; both are possible future improvements.

### 5.2 Frame extraction

`extract_frames`:

- for each scene, sample `vision_frames_per_shot` timestamps evenly within `[start+pad, end-pad]`;
- extract frames with `ffmpeg -ss T -i video -frames:v 1 -vf scale=...`;
- use `ThreadPoolExecutor` with concurrency 4;
- output `frames/scene_XXXX_YY.jpg`;
- then deduplicate: each frame is downscaled to a 16x16 grayscale thumbnail, and a frame is dropped (file deleted, path removed from `scenes.json`) when its mean absolute pixel difference from the last kept frame is below `vision_frame_dedup` (default `4.0`, `0` disables). `select_representative_frames` is a pure helper, so the rule is unit-tested without FFmpeg;
- the threshold is part of the VLM cache key (`engines.vlm.settings_key`), because it changes which frames the model sees.

### 5.3 VLM analysis

`vlm.analyze_scenes`:

- uses Ollama's OpenAI-compatible endpoint `/v1/chat/completions`;
- sends 1–3 images per scene plus a Chinese JSON prompt;
- output fields: `summary` `place` `subjects` `actions` `details` `mood` `narration_hint`;
- `brief` is injected into the prompt as "known background";
- on parse failure, the raw text is kept so the run can mostly continue;
- cached by `scene_id:start:end`.

### 5.4 Script writing

`script.generate_script`:

1. Compute the target character count:

   ```text
   target_chars = duration × speech_chars_per_second × narration_density
   ```

2. Build a scene table and ask the LLM to output a JSON array:

   ```json
   [{"scene_ids": [1,2], "text": "..."}]
   ```

3. At least `min_segments = duration / 14` segments (at most 10);
4. If the total character count exceeds `1.22 × target` → request compression;
5. If the total character count is below `0.72 × target` and the duration is > 25s → request expansion;
6. If JSON parsing fails → generate a fallback script from the scene summaries.

> There is no strict fact checking; `brief` and the prompt constraints are the main defenses against hallucination.

### 5.5 TTS

`tts.synthesize_segments`:

- uses `mlx_audio` to load Kokoro;
- splits text at punctuation into chunks of ≤70 characters to avoid instability on long sentences;
- concatenates the chunks after synthesis, with 120ms of silence between chunks;
- 24k → 48k / mono / PCM S16;
- cache key = `engine|model|voice|speed|text`;
- the `say` engine is a macOS debug fallback.

### 5.6 Timeline

`timeline.place_segments`:

```text
anchor = start of the first scene in the segment
start  = max(anchor, cursor)
end    = start + duration
cursor = end + min_gap_seconds
```

If the last segment exceeds the video length:

```text
factor = (last_end - start_offset) / (duration - tail_padding - start_offset)
factor = clamp(factor, 1.0, max_speedup)
```

Apply `atempo=factor` to every segment and place them again.

`build_narration_track`:

- build a 48k silent track with numpy;
- overlay each segment wav at its `start`;
- 12ms fade in/out to avoid clicks;
- if the peak exceeds 0.98, attenuate the whole track.

### 5.7 Subtitles

`subtitles.build_subtitles`:

1. Transcribe `narration.wav` with `mlx-whisper` to get `segments` / `words`;
2. For each narration segment, find overlapping Whisper segments to get a more precise speech start/end window;
3. Split lines using the **original script text** by `subtitle_max_chars` and `subtitle_max_lines`: CJK prefers punctuation boundaries, whitespace languages pack whole words;
4. Distribute time within the speech window by character count plus a pause bonus after sentence/clause punctuation;
5. Generate SRT.

Key points:

**Style** (`subtitles.subtitle_border`, `subtitle_render`):

- `outline` (default): `BorderStyle=1`, white fill, black outline colour, stroke width `subtitle_outline` or about 6% of `subtitle_size`, plus a soft shadow. The stroke follows the glyph edges, so the footage behind the text stays visible;
- `box`: `BorderStyle=3`, the older translucent black box (`BackColour=&H80000000`) whose padding is `height / 288`, or `subtitle_box_padding` when set;
- `none`: `BorderStyle=1` with `Outline=0` and `Shadow=0` — plain white text, no stroke.

Because `PlayResX/Y` equals the output resolution and `ScaledBorderAndShadow: yes`, the stroke width is real pixels.

Other key points:

- ASR text is not used, avoiding homophone typos;
- no characters are dropped: `_cue_texts` guarantees every character lands in some cue;
- the line length and line count limits are hard constraints;
- `subtitle_preset` (`douyin` / `reels` / `shorts` / `landscape`) overrides the manual safe margins and applies to both ASS output and QA;
- timestamps are segment/line-level precision, not per-character karaoke.

### 5.8 Mixing

Filter graph of `audio.mix_audio`:

```text
[narration] aformat=48k/stereo, asplit=3 -> [nar][sc_amb][sc_bgm]

[original] volume=ambient_volume -> [amb]
[amb][sc_amb] sidechaincompress -> [amb_duck]

[bgm] volume=bgm_volume, afade=t=out -> [bgm]
[bgm][sc_bgm] sidechaincompress -> [bgm_duck]

[amb_duck][bgm_duck][nar] amix -> [premix]
[premix] loudnorm(measure) -> JSON            # first pass
[premix] loudnorm(measured, linear=true) -> alimiter -> [aout]  # second pass
```

- the `sidechaincompress` ratio is approximated from `abs(duck_db)/2`;
- when ambient audio or BGM is missing, `asplit` outputs are reduced automatically to avoid empty labels;
- BGM fades out over `bgm_fade_seconds` before ducking;
- `accurate_loudness` measures the mix first, then applies a linear normalization; if measurement fails it falls back to single-pass;
- loudness is finally normalized to `loudness` with true peak `peak_ceiling`.

### 5.9 Rendering

`render.render`:

- prefers `ffmpeg_full()` (with libass);
- filter chain: `scale` (optional) → `fps` (optional) → `subtitles`;
- burned-in subtitles use `force_style` to control font, size, border, and margins;
- soft-subtitle mode muxes the SRT as a `mov_text` track;
- H.264 + AAC + `+faststart`;
- uses `-t audio_duration` to control the duration, so the subtitle track cannot make `-shortest` cut the output short.

### 5.10 Stage commands

Stage entry points exposed by `Pipeline`:

| Method | Command | Input | Output |
|---|---|---|---|
| `prepare_profile` | `reachreel analyze` | Source video | `profile.json` |
| `stage_analyze` | `reachreel analyze` | Source video | `profile.json` + `scenes.json` + `manifest.json` |
| `stage_script` | `reachreel script` | `scenes.json` | `script.json` + `script.md` |
| `stage_tts` | `reachreel voiceover` | `script.json` + `scenes.json` | `tts/` + `timeline.json` + `narration.wav` |
| `stage_subtitle` | `reachreel subtitle` | `timeline.json` + `narration.wav` | `subtitles.srt` + `subtitles.ass` |
| `stage_mix` | `reachreel mix` | `timeline.json` + `narration.wav` + optional BGM | `mix.wav` |
| `render_final` | `reachreel render` | `mix.wav` + SRT/ASS | `<source_stem>_narrated.mp4` |
| `run_qa` | `reachreel check-video` | `<source_stem>_narrated.mp4` + intermediate files | `qa.json` |

`analyze` and `make --only analyze,script` persist `manifest.json` before the next command loads the work directory. The manifest supplies saved settings. Explicit configuration keys, environment variables, and CLI options override those settings in that order. Both render commands go through `Pipeline` so the saved render settings and QA state follow the same path.

`Pipeline.export_edit` reads the original video and existing narration, subtitles, and optional mix. The media module owns the editing codecs and the two XML serializers because the publishing renderer produces a single composited movie. Each export writes a temporary sibling directory and publishes the complete bundle with a rename. The job manifest declares the default destination in `files.edit_export`, and the bundle manifest lists the files relative to the bundle root. The XML references the assets at the destination so it can be imported directly there.

### 5.11 QA gate

`qa.run_qa` checks:

- output/stream/duration/audio-video sync;
- `loudnorm` integrated loudness and true peak;
- `astats` peak / full-scale samples / Flat factor clipping;
- `blackdetect`; `freezedetect` plus a comparison against source-footage motion (static long shots are not false-flagged);
- SRT cue count, layout, timing, overlaps, boundaries;
- subtitle pixel overflow: prefer rendering the `subtitles.ass` that burned-in subtitles actually use (older work directories fall back to SRT), take the bounding box with `bbox`, and compare it against the safe margins;
- the max `tts_speed`, end position, and per-sentence narration/subtitle alignment in `timeline.json`;
- BGM file, burned-in/soft subtitle mode.

Thresholds are centralized in `QAThresholds` and populated from the `qa_*` fields in `settings_snapshot` or the `[qa]` table; `qa.json` records the thresholds used for the run. Results are written to `qa.json`; in `strict` mode warnings also return non-zero.

### 5.12 CLI output directories and interaction

All directory-creating CLI entry commands (`make`, `run`, `analyze`, and `scan`) share one output-directory, confirmation, and verbosity contract. Commands that operate on an existing directory (`script`, `voiceover`, `subtitle`, `mix`, `render`, `check-video`, `make`, `prepare-post`, `export`, `pick`) already receive an explicit target path and do not prompt.

#### Output directory layout and precedence

Generated outputs stay grouped in the workspace, and the workspace lives under `data_root`, never inside the code checkout. `data_root` defaults to the visible folder `~/reach-workspace/reachreel` and can be overridden in `config.toml`. The built-in `workspace` value `output` therefore resolves to `<data_root>/output`. Settings live in the platform config directory (`core/paths.py`) because they are edited rarely and are not media.

```text
<workspace>/
├── batches/<batch_name>_<input_id>/   # batch.json and independent jobs/
├── catalogs/
│   └── <source_name>/                 # media catalog (reachreel scan)
├── <video_stem>_<job_id>/            # reusable single-video job (reachreel make)
├── <video_stem>_<YYYYMMDD_HHMMSS>/    # new analysis job (reachreel analyze)
└── ...
```

Resolution precedence (highest priority first):

1. **Explicit `--workspace <dir>`** selects the parent under which ReachReel creates the command-specific directory shown above. The command runs without a confirmation prompt. This is the same parent used by `workspace` in `config.toml` and `reachreel studio --workspace`.
2. **Explicit `workspace` in `config.toml`** (distinguished from the built-in code default, resolved against `data_root`) -> execute immediately, no confirmation prompt.
3. **Zero-config fallback (`<data_root>/output/...`)**:
   - **Interactive terminal (`sys.stdin.isatty()` and not `--format json`)**: print the read-only source path (plus discovery summary where applicable) and the resolved absolute output path, then prompt `[Y/n]` (skipped with `-y` / `--yes`).
   - **Output-inside-source guard**: if the resolved output path is inside or equal to the source directory (for example when `data_root` points at the footage folder), print an explicit warning that original media will not be modified, switch the prompt default to conservative `[y/N]`, and exclude the output directory from recursive input scanning.
   - **Unwritable destination guard**: if the resolved parent directory is not writable (for example `/` or a read-only mount), fail fast and suggest passing `--workspace <writable_dir>`.
   - **Non-interactive environment (scripts, CI, agents, pipes, or `--format json`)**: never block waiting on `stdin`; proceed with the resolved default path and emit the exact output path in logs or JSON output.
4. **Desktop / local service (`reachreel studio`)**: no CWD assumption; use `platformdirs` application data directories or UI-selected directories as defined in [Desktop and multi-frontend architecture](DESKTOP_ARCHITECTURE.md).

#### Flag semantics

Keep confirmation, logging verbosity, and machine output strictly orthogonal (do not add redundant aliases such as `--silence`):

| Flag | Scope | Responsibility |
|---|---|---|
| `--output-dir <dir>` | `export` | Exact destination directory for the editing bundle |
| `--output-path <file>` | `licenses`, `voices --preview` | Exact destination file for the license report or voice sample |
| `--workspace <dir>` | Directory-creating entry commands and `studio` | Parent root overriding `workspace` for auto-named subdirectories |
| `-y`, `--yes` | Directory-creating entry commands and destructive maintenance (`cache clean`) | Skip interactive `Y/n` confirmation prompts |
| `-q`, `--quiet` | Global (symmetric with `--verbose`) | Suppress routine progress logs; keep errors and final output path; **never** implicitly answers `Y/n` |
| `--verbose` | Global | Detailed debug logging |
| `--format json` | Machine contract commands | Structured JSON on stdout; suppresses human prose logs and never blocks on `Y/n` |

Pass an existing work directory directly to `make` or `analyze`. The original video path comes from `manifest.json` or from `scenes.json` for older analysis jobs. Scripts should read `workdir` or `catalog_dir` from the `--format json` result. See the [migration guidance](USER_GUIDE.md#71-reachreel-make) for older commands.

Progress uses INFO logs on stderr and is suppressed by `--quiet` and `--format json`. `core.progress` owns scoped elapsed-time updates because stage and file logs only report when work begins or advances. Report actual completed units when the total is known. Keep failures visible alongside processed counts. FFmpeg render progress is based on the output timestamp and stays below 100% until the movie is published.

#### Production checkpoints

Single-video `make` jobs are keyed by source path, source fingerprint, and production settings. The job manifest records `subtitle_engine` when processing subtitles or preparing a script for review. This lets a later `make <job-dir>` keep the selected timing mode.

A batch directory is named from the canonical input path. Each job name combines its readable source stem with a digest of relative path, source fingerprint, selected range, and production settings. Job directories use the regular manifest and artifacts. The optional `batch_report` field in each job's `manifest.json` points to the batch report. `batch.json` records the current invocation with `schema_version`, `ok`, `dry_run`, input paths, report path, counts, and ordered `items`. Item status is `pending`, `complete`, `reused`, or `failed`. A dry run returns a preview without creating the report. A real run writes the report atomically before starting and after each item under an advisory batch lock. On retry, the individual jobs determine which stages are current. A failed check can leave a rendered MP4 and its QA report available for review, while the batch still returns exit code 1.

The batch also writes `batch.html` from each checkpoint. Relative links stay within the batch directory, so the HTML and MP4 files can move together. New job manifests include `batch_html` beside `batch_report`. Dry runs do not write either report.

---

## 6. Caching and resume

Local inputs live under `inputs/` and are ignored by Git: `inputs/bgm/` is used today; `inputs/fonts/` and `inputs/models/` are reserved. See [BGM](BGM.md).

| Cache | Location | Invalidation |
|---|---|---|
| Scenes/frames | `scenes.json` + `frames/` | Source identity, scene detection or frame settings change, missing frames, `--rebuild`, `--redo-scenes-and-script` |
| Whole-video profile | `profile.json` | Source, vision model, frame width, content language or brief change, `--rebuild`, `reachreel analyze --refresh` |
| Source audio profile (travel) | `audio_profile.json` | Source identity, mtime, duration, `has_audio`, content language, or version change (`inputs_key`), `--rebuild` |
| Travel arc (travel) | `travel_arc.json` | Recomputed during full uncached continuous-take travel analysis; preserves arc fields on cached passes |
| Per-shot analysis | `vlm_cache.json` | Vision settings, scene bounds or frame content change, `--rebuild` |
| Narration | `script.json` | Writing inputs change for a tracked and unedited draft, explicit script regeneration, `--rebuild`, `--redo-scenes-and-script` |
| TTS | `tts/seg_*_<hash>.wav` | Text or active voice and synthesis settings change, `--rebuild` |
| Render | `<source_stem>_narrated.mp4` | reused while its inputs remain current |

The VLM stage refreshes scene detection and frames when its prerequisites change. The commands that start later read their saved inputs and report the prerequisite command when an input is missing.

---

## 7. Extension points

> The engine abstraction for cross-platform local models (the four `engines/` interfaces plus the registry) is designed in [DESKTOP_ARCHITECTURE.md §8](DESKTOP_ARCHITECTURE.md).
> Sections 7.1 / 7.2 describe current built-in development, not a public SDK. The proposed versioned extension contracts and implementation tasks are in [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md).

### 7.1 Add a TTS engine

1. Implement a class in `tts.py`:

   ```python
   class MyTTSEngine:
       def __init__(self, settings): ...
       def synthesize(self, text: str, out_wav: Path, *, speed: float = 1.0) -> float:
           # write a 48k mono PCM S16 wav and return its duration
   ```

2. Register it in `make_engine`:

   ```python
   if settings.tts_engine == "mytts":
       return MyTTSEngine(settings)
   ```

3. Add a field in `config.py`;
4. Add a value to the CLI `--voice-engine` choices;
5. Add unit tests / manual verification.

### 7.2 Swap the VLM / LLM provider

`OllamaClient` is currently an OpenAI-compatible client. To connect a different local service:

- if it is compatible with `/v1/chat/completions`, only `ollama_url` needs to change;
- if not, copy `OllamaClient`, implement `chat(messages, ...) -> str`, and replace it in `vlm.py` / `script.py`;
- a `providers.py` base class would be a good follow-up; it does not exist yet.

### 7.3 Change the BGM selection strategy

`audio.pick_bgm` is currently random. You can:

- match filenames against `style` / `mood` keywords;
- `inputs/bgm/manifest.json` already supplies title/author/source/license metadata for the license export; extend it with mood tags;
- pick a mood based on the video's average brightness/motion intensity.

### 7.4 Change the renderer

`render.render` is a single function. To build Remotion / MoviePy / other template renderers:

- add `render_remotion.py`;
- select it by config in `Pipeline.render_final`;
- keep the inputs `video` / `audio` / `subtitles` / `out` unchanged.

### 7.5 Add a CLI subcommand

Follow the 4-step `FeaturePlugin` pattern in [CAPABILITY_RUNTIME.md](CAPABILITY_RUNTIME.md): put pure business logic in `src/reachreel/pipeline/<feature>_service.py`, add a plugin under `src/reachreel/capabilities/features/<feature>/`, register it in `BUILTIN_PLUGINS`, and verify `tests/unit/test_plugin_conformance.py`. Any new command that creates a new output directory must reuse `pipeline.context.resolve_output_dir` and the `-q`/`--format json` convention in §5.12. Existing:

- `reachreel script <workdir>`: rewrite the script only;
- `reachreel voiceover <workdir>`: redo the voiceover + timeline only;
- `reachreel subtitle <workdir>`: redo subtitles only;
- `reachreel mix <workdir>`: redo mixing only;
- `reachreel render <workdir>`: rerender only;
- `reachreel check-video <workdir>`: run quality checks only;
- `reachreel make ... --only analyze,script`: run only the selected stages in pipeline order. `--only` accepts one user-facing name per stage or stage group (`probe`, `analyze`, `script`, `voiceover`, `subtitle`, `mix`, `render`, `check-video`, `all`); `analyze` expands to the `profile` + `vlm` stages, and internal stage ids are accepted only by internal callers (`allow_internal`);
- `reachreel plan ...`: print the plan and cache status without writing files;
- `reachreel make <folder-or-selection>`: run the single-video pipeline serially for each batch item.

Possible future additions:

- `reachreel preview ...`: generate a low-resolution preview.

### 7.6 Add a QA check

Append a `Check` in `qa.run_qa`:

```python
_add(
    checks,
    "my_check",
    PASS if ok else WARN,
    "description",
    detail=value,
)
```

Principles:

- prefer heuristics over relying on a large model;
- use `FAIL` only for "the final cut is not deliverable" (no audio, wrong duration, broken subtitles);
- use `WARN` for aesthetic/style issues;
- a check must finish in 1–2 minutes.

---

## 8. Development environment

Clone the repository and use an editable installation to run the checkout's code. Use the [user installation guide](USER_GUIDE.md#manual-installation) for the published package.

```bash
git clone https://github.com/reachpub/ReachReel.git
cd ReachReel
uv sync --python 3.12
source .venv/bin/activate

reachreel doctor
uv run ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
```

`uv sync` installs ReachReel in editable mode and installs pytest and Ruff through the default `dev` dependency group. The test command above matches CI.

Development requires macOS on Apple silicon. `reachreel doctor` reports a failing `Platform` check on Intel macOS, Linux, and Windows, because MLX ships no x86_64 macOS build.

### Maintainer tooling (`.[dev]`)

```bash
uv sync --extra dev
apdev check-imports                                      # dependency direction stays acyclic
apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
```

ReachReel uses `apdev[dev]>=0.2.8` for the APCore development tools and configures them under `[tool.apdev]` in `pyproject.toml`.

- `check-chars` is ASCII + emoji + explicitly allowed ranges. `scripts/apdev_charset.json` adds the CJK punctuation blocks (`0x3000-0x303F`, `0xFF00-0xFFEF`) because the splitters use the full-width sentence marks as data, while Chinese ideographs stay illegal outside `locales/` and `prompts/`;
- test fixtures legitimately contain Chinese, so only `src/reachreel/**/*.py` is checked. Run `apdev check-chars --charset chinese tests/` to scan them too.

### Releases

`apdev release` uses `[tool.apdev]` to verify that `pyproject.toml` and `reachreel.__version__` agree. It builds with `python -m build`, runs `twine check`, and prompts before tagging, creating a GitHub release, and uploading to PyPI.

1. Set the release heading to `## [x.y.z] - YYYY-MM-DD` in both changelogs. If the version already has a pending section, add the release date and remove its unpublished note.
2. Set `version` in `pyproject.toml`.
3. From the repository root, run the release command:

   ```bash
   uv run --extra dev --with twine apdev release
   ```

`uv run` refreshes the editable installation. `--extra dev` installs the project's `apdev` and its `build` dependency. `--with twine` makes Twine available to check and upload the distribution. Append `--yes` to approve all release steps automatically.

`apdev release` creates tags such as `python/v0.5.0`.

**Cadence**: release when a version is worth announcing, not per commit. One release per day is the ceiling, and it should carry a meaningful iteration — a new capability, a user-visible behaviour change, or a batch of fixes worth a version number. Documentation, CI and tooling changes accumulate in the pending changelog section until the next release.

### Publishing to PyPI

`pyproject.toml` declares `[tool.apdev] pypi_repository = "reachreel"`, so `apdev release` uploads with `twine upload -r reachreel dist/*` and uses the `[reachreel]` section of `~/.pypirc`. Resolution order is `--repository NAME`, `PYPI_REPOSITORY`, `[tool.apdev]`, then the default `pypi` section; the release header prints the resolved section before anything is uploaded, so a second PyPI account is never a guess.

Requirements:

- `apdev >= 0.2.6`; older versions ignore the key and silently use `[pypi]`;
- a `[reachreel]` section holding a PyPI API token;
- the token must belong to the account that should own the project, because the first successful upload decides ownership. Create an account-wide token for that first upload, then replace it with a project-scoped token for `reachreel`.

Manual fallback, useful with an older `apdev` or for a one-off upload:

```bash
TWINE_REPOSITORY=reachreel uvx twine upload dist/*
```

**Retroactive tags** are only for versions that predate tagging; `apdev release` cannot create them, so do it by hand and label it:

```bash
git worktree add --detach /tmp/v0.2.0 c9c3652
(cd /tmp/v0.2.0 && uv build)
git tag -a v0.2.0 c9c3652 -m "ReachReel 0.2.0 (retroactive tag)"
git push origin v0.2.0
gh release create v0.2.0 --verify-tag --latest=false \
  --title "ReachReel 0.2.0 (retroactive)" \
  --notes-file /tmp/notes.md /tmp/v0.2.0/dist/*
```

Put "retroactive" in the title and in the first line of the notes, and say that the artifacts were built afterwards, so nobody mistakes it for a release that was announced at the time.

### Commit messages

Commits follow Conventional Commits in English, exactly as declared in `AGENTS.md`:

```text
feat(media): add scene-aware frame selection
fix: handle an empty scene list
refactor(core)!: drop python 3.10
```

The header is `type(scope): subject` (`scope` optional, `!` marks a breaking change) with `type` in `build chore ci docs feat fix perf refactor revert style test`, a 72-character limit, no trailing period, and a blank second line before the body. Merge/revert/fixup subjects that Git generates are accepted as-is.

`scripts/check_commit_messages.py` enforces the rule in two places:

- locally, through the `commit-message` hook in `.pre-commit-config.yaml` (`pre-commit install`);
- in CI, over the commits a push or pull request adds (`origin/<base>..HEAD` for pull requests).

`tests/unit/test_commit_messages.py` covers the validator, including that the hook stays executable.

Escape hatches, so the rule never blocks ordinary work:

- CJK is allowed inside backticks and fenced blocks, because quoting the language a document is about is not a Chinese commit message: `docs: document the `新增` heading` passes;
- `Merge`, `Revert "`, `fixup!`, `squash!`, `amend!` subjects are accepted as generated;
- `git commit --no-verify` still skips every local hook, and CI only inspects the commits a push or pull request adds.

### Changelog parity

`scripts/check_changelog.py` runs in CI and compares `CHANGELOG.md` with `CHANGELOG.zh-CN.md` without any dependency. Structure is a hard failure, per-section bullet counts are advisory:

- both files keep a banner linking to the other language version;
- the version headings (`## [Unreleased]`, `## [x.y.z] - date`) match and are in the same order;
- each version has the same sections in the same order, and the English file uses the English heading while the Chinese file uses the Chinese one (`Added` / `新增`, `Changed` / `变更`, `Fixed` / `修复`, `Validation` / `验证`, `Known limitations` / `已知限制`, ...);
- a section that has bullets in one language and none in the other fails; a count mismatch only prints a warning, because one long English bullet legitimately becomes two Chinese ones. `--strict` turns the counts into errors for a release check.

A new section heading must be registered in `SECTIONS` inside the script; the check prints the exact heading and the expected translation. `tests/unit/test_changelog_sync.py` covers every rule plus the real repository pair.

### Local hooks

`.pre-commit-config.yaml` mirrors the CI checks so mistakes surface before a push:

| Hook | Mirrors |
|---|---|
| `apdev check-imports` | the acyclic dependency rule |
| `apdev check-chars` (`scripts/apdev_charset.json`, `src/reachreel/**.py`) | Python sources are English |
| `ruff` | the lint job |
| `commit-message` (commit-msg stage) | `scripts/check_commit_messages.py` |

```bash
uv sync --extra dev
pre-commit install          # both stages, via default_install_hook_types
```

Clones that used the older `.githooks` directory must run `git config --unset core.hooksPath` once, otherwise `core.hooksPath` keeps Git from reading `.git/hooks`. `git commit --no-verify` still bypasses everything, and CI remains authoritative.

### Configuration surface

`scripts/check_config_docs.py` reads the `Settings` dataclass with `ast` (no import, no venv) and checks the four homes AGENTS.md requires for every key:

- a `Settings` field without a key in `config.example.toml` fails;
- a `Settings` field without a `key` entry in either `CONFIGURATION.md` fails;
- a key in `config.example.toml` that is not a `Settings` field fails, which catches typos;
- a key whose value differs from the dataclass default only warns, because the sample file may deliberately show a tuned value; `--strict` makes it fail.

`[qa]` keys are unprefixed in TOML and in the docs (`freeze_noise`), while the dataclass names them `qa_freeze_noise`; the script maps between the two. Fields computed at load time (`bgm_root_resolved`) are exempt through `DERIVED_FIELDS`.

Running it for the first time found 18 `[qa]` thresholds that were in `Settings` and documented, but missing from `config.example.toml`; they are now listed there with their defaults.

### Which check runs where

`ci.yml` has three jobs so the fast checks and unit tests never compete with macOS minutes:

| Job | Runner | Steps |
|---|---|---|
| `checks` | `ubuntu-latest` | commit messages, changelog parity, `apdev check-chars` on Python sources, `apdev check-imports`, configuration surface |
| `test` | `ubuntu-latest` × Python 3.11/3.12 | Ruff, unit tests, `uv build` (3.12 only) |
| `media-integration` | `macos-15` (Python 3.12) | FFmpeg / `ffmpeg-full`, model-free media integration tests |

The `checks` job needs no virtualenv, so it catches malformed commit subjects early. The `test` job runs on `ubuntu-latest` so lint, unit tests, and packaging are not blocked by macOS arm64 runner capacity. The `media-integration` job runs the model-free media tests on `macos-15`. Set `REACHREEL_INTEGRATION=1` to run the full integration suite locally.

### Synthetic test footage

```bash
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=8" \
  -f lavfi -i "sine=frequency=440:duration=8" \
  -shortest -c:v libx264 -preset ultrafast -pix_fmt yuv420p \
  -c:a aac /tmp/vf_test.mp4
```

Quick run-through (no Kokoro/Whisper download; uses `say` + the TTS timeline):

```bash
reachreel make /tmp/vf_test.mp4 \
  --workspace /tmp/vf_work \
  --voice-engine say --subtitle-timing segments --no-bgm --subtitle-mode selectable
```

Full run-through (requires models):

```bash
reachreel make /tmp/vf_test.mp4 \
  --workspace /tmp/vf_work_full \
  --background-music inputs/bgm/niagara-ambient.mp3 \
  --height 720 --fps 30
```

---

## 9. Testing

Current:

- `tests/unit/test_units.py`: timestamps, subtitle splitting, JSON parsing, timeline placement, subtitle character preservation, the `mix_filter_graph` ducking graph, TTS retry/isolation, shared-cache keys.
- `tests/unit/test_qa.py`: SRT parsing, QA exit codes, settings snapshot, `[qa]` thresholds, astats parsing, subtitle margins, per-sentence alignment, `--only` parsing, and manifest `render_settings` reuse (with CLI flags still winning).
- `tests/unit/test_i18n_prompts.py`: catalog key parity, prompt packs, English prompt hygiene, and the CJK-free Python source guard.
- `tests/integration/test_smoke.py` exercises `tts → subtitle --subtitle-timing segments --subtitle-style background → mix → render --subtitle-mode always-on → qa` through the real CLI with macOS `say` and generated footage. Enable it with `REACHREEL_INTEGRATION=1`.
- `tests/integration/test_scenes.py`: opt-in FFmpeg-only fixtures — a three-colour clip with cuts at 2 s / 4 s for `detect_scenes` (boundaries, `min_len` merge, `max_len` split), no-audio / mono / 5.1 clips for `probe_video` channel reporting, and 90° / 180° / 270° clips for coded-vs-display dimensions.
- `tests/integration/test_timeline.py`: opt-in fixture for the narration speed-up path — generated WAVs overrun the clip, so `place_segments` must call `atempo`, rewrite `audio_path`, and shorten the durations; the no-fit case is asserted to leave files untouched.
- `tests/integration/test_smoke.py::OnlyReuseTest`: opt-in `make --only` reuse smoke that hashes `scenes.json` / `narration.wav` / `subtitles.srt` to prove earlier stages are not redone.
- CI selects checks by changed paths. Code and test changes run Ruff, unit tests, and `uv build` (3.12 only) on `ubuntu-latest` for Python 3.11 and 3.12. The `media-integration` job on `macos-15` (Python 3.12) installs `ffmpeg-full` and checks resume, scenes, timeline, editing export, Studio creation and catalog handoff. Static Studio assets alone skip the media job. Set `REACHREEL_INTEGRATION=1` locally to run the full integration suite, including the macOS `say` smoke tests.
- No golden outputs yet.

Suggested additions:

1. more upstream/downstream stage combinations for `--only` resume;
2. QA threshold tuning against real footage (the fixtures are synthetic);
3. a stage-command smoke on a rotated portrait clip end to end.

Done: scene detection fixtures, the mix filter graph, manifest `render_settings` reuse, no-audio / mono / 5.1 probing, rotation probing, timeline boundaries plus the `atempo` fit, and `make --only` reuse.

---

## 10. Performance notes

- **VLM is the bottleneck**: 8B model, concurrency 2, about 10–20 seconds per scene. Reducing the scene count or switching to 4B is most effective.
- **Whisper model loading** happens when generating speech-aligned subtitles in a new process.
- **TTS is serial**: segments are synthesized in order; Kokoro is fast enough for now.
- **Rendering is CPU x264**: about 1–2 minutes per minute of 1080p30 footage; `h264_videotoolbox` can speed it up, but quality/bitrate control differs.
- **Frame extraction runs 4-wide**: 4K footage can still be slow; analyzing a 1080p proxy transcode first is an option.

---

## 11. Code conventions

- Python 3.11+ (3.10 is rejected because `mlx-audio` requires 3.11+), `from __future__ import annotations`.
- Prefer dataclasses; avoid global mutable state.
- All external commands go through `core.util.run`; error messages keep the tail of stderr.
- Write files with `core.util.atomic_write_json` (temp file + rename).
- Use `logging`; module loggers are named `reachreel.<module>` and stay in English.
- UI/CLI copy goes through `reachreel.i18n.t()`; prompts and content fallbacks go through `reachreel.prompts.text()`.
- Python source must contain no CJK; Chinese lives only in `src/reachreel/prompts/zh/` and `src/reachreel/locales/zh-CN.toml`.
- A new UI key updates both `locales/en.toml` and `locales/zh-CN.toml`; a new prompt/fallback updates both `prompts/zh/` and `prompts/en/`.
- New configuration fields must be kept in sync in:
  - `core/config.py` defaults;
  - `config.example.toml`;
  - `docs/en/CONFIGURATION.md` and `docs/zh-CN/CONFIGURATION.md`;
  - the CLI where necessary.
- New intermediate files must be added to `manifest.json` and this document.

---

## 12. Release checklist

- [ ] `uv run ruff check src/reachreel tests scripts` passes;
- [ ] `.venv/bin/python -m unittest discover -s tests -v` passes;
- [ ] `reachreel doctor` passes;
- [ ] Run once with one landscape and one portrait clip;
- [ ] Check burned-in subtitles, soft subtitles, no BGM, and no audio track;
- [ ] Check that `render` reuses manifest settings;
- [ ] Check the `script` / `voiceover` / `subtitle` / `mix` stage commands;
- [ ] Check that `check-video` returns 0/1 on a good/bad cut respectively;
- [ ] Update `README.md` / `README.zh-CN.md` / `docs/en/*` / `docs/zh-CN/*` / `config.example.toml`;
- [ ] Confirm BGM sources and license records;
- [ ] Confirm that models, output videos, and `.venv` are not committed to the repository.
