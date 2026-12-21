**English** | [简体中文](../zh-CN/MEDIA_CATALOG_AND_SELECTION.md)

# Media Catalog and Selection

This document specifies ReachReel's upstream footage organization capability: fast local triage, quality screening, deduplication, and theme-based selection across raw creator footage directories.

Related docs: [Development](DEVELOPMENT.md) (global CLI output-directory & confirmation conventions in §5.12), [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md), [Desktop and multi-frontend architecture](DESKTOP_ARCHITECTURE.md), [Configuration](CONFIGURATION.md), [Roadmap](ROADMAP.md).

---

## 1. Product positioning and boundaries

### 1.1 Problem statement

Travel vloggers and independent creators rarely start from one clean clip. A typical trip or shoot produces 50–300 raw clips (often mixed with photos on a phone export, SD card, or external SSD), including accidental 1-second taps, out-of-focus shots, severe camera shake, covered lenses, and 3–5 repeated takes of the same street or dish.

ReachReel's core pipeline (`probe -> profile -> vlm -> script -> tts -> subtitles -> mix -> render -> qa`) solves production **after** a clip has been chosen. Media catalog and selection extends ReachReel **upstream** into the most tedious pre-editing step — ingest triage and theme picking — while keeping every architectural invariant intact:

- **Fully local**: source media never leaves the machine; no cloud API is required.
- **Disk is the source of truth**: every catalog lives on disk (`catalog.json`, thumbnails, review page, and selections).
- **Source media is strictly read-only**: ReachReel never deletes, renames, or modifies original footage.
- **Not a timeline editor**: the goal is fast handoff from raw footage into `reachreel analyze`/`reachreel make` or an NLE via `reachreel export` (Premiere Pro, DaVinci Resolve, FCPXML, Jianying, CapCut).

### 1.2 Strict separation from Phase 1 deep analysis

Phase 1 video analysis ([VIDEO_ANALYSIS_AND_CUTTING.md](VIDEO_ANALYSIS_AND_CUTTING.md)) is **forensic, evidence-backed frame-level grounding** (tracking identities, verifying physical contacts and action phases across frames, and protecting cut points). Its cold runtime is measured in minutes per clip (100–1,750 seconds on 8–18 second footage).

Running Phase 1 deep analysis across 200 raw clips would take days and violate the goal of fast organization. Therefore, catalog triage and deep analysis must stay strictly decoupled:

| Layer | Purpose | Target speed | Output |
|---|---|---|---|
| **Tier 0** | Objective technical scan, metadata, duplicate grouping | milliseconds to ~1 s / clip (zero VLM) | Numeric metrics, defect flags, duplicate groups, thumbnails |
| **Tier 1** | Lightweight semantic indexing (`scan`) | ~1–3 s / clip (single VLM skim) | Title, description, structured tags, shot type, recommendation tier |
| **Tier 2** | Existing Phase 1 deep analysis (`analyze` / `make`) | minutes / clip (winners only) | Grounded timed actions, frame witnesses, safe cut plan, narration |

---

## 2. Three-tier funnel architecture

```text
raw footage directory (read-only: local / relative path / SSD / SD card)
  │
  ├─► Tier 0: Fast Technical & Metadata Scan (zero VLM)
  │     • ffprobe metadata (duration, display/coded size, fps, captured_at, audio)
  │     • blur / sharpness, camera shake, exposure, black & static intervals
  │     • Live Photo companion detection + repeated-take duplicate grouping
  │     • 1–3 deduplicated lightweight thumbnails (640px) with source timestamps
  │
  ├─► Tier 1: Lightweight Semantic Indexing (scan once, query many)
  │     • single structured VLM call over cached keyframes
  │     • persists title, description, tags, shot_type, has_people, quality_tier
  │     • writes catalog.json + static review.html
  │
  ├─► Fast Theme Query & Curation (pick — seconds, no re-decoding)
  │     • filter/rank over catalog.json by theme, preset, flags, best-per-group
  │     • optional VLM/LLM rerank on shortlisted thumbnails/descriptions
  │     • writes selections/<name>.json + symlink/copy/NLE export handoff
  │
  └─► Tier 2: Deep Analysis & Production (selected winners only)
        • reachreel analyze / reachreel make / reachreel export
```

**Core invariant**: **indexing (`scan`) and querying (`pick`) are separate operations.** A creator scans a trip folder once, then runs multiple fast theme queries ("food close-ups", "sunset empty B-roll", "high-energy opening hooks") in seconds without re-decoding video files.

---

## 3. Defining "good" without black-box scoring

Creators distrust an opaque single score ("clip A = 74, clip B = 68") because artistic value is context-dependent: handheld shake may hurt an architectural B-roll shot but feel energetic in a ski POV, and a slightly soft clip may contain priceless laughter or dialogue.

ReachReel splits quality into **three transparent, independently filterable dimensions**:

1. **Raw objective metrics + derived defect flags (Tier 0)**
   - Persist raw numeric measurements (`sharpness`, `shake`, `exposure_mean`, `clipped_highlight_ratio`, `black_ratio`, `static_ratio`, `speech_present`) alongside derived flags (`too_short`, `blurry`, `severe_shake`, `underexposed`, `overexposed`, `black_or_covered`, `static_only`, `live_photo_companion`).
   - Because raw numbers are persisted, switching evaluation presets (`--preset broll` vs `--preset vlog` vs `--preset all`) recomputes eligibility in milliseconds without re-scanning any video.
2. **Same-scene duplicate grouping and best-take ranking**
   - Travel creators frequently shoot 3–5 consecutive takes of the same building, dish, or view within a few minutes.
   - Group clips by nearby `captured_at` (or file ordering) + keyframe perceptual similarity (`duplicate_group`), and rank within each group (`group_rank = 1` for the sharpest, steadiest, cleanest take).
   - Comparing repeated takes of the same subject is objectively verifiable and immediately eliminates redundant footage.
3. **Semantic fit + three-tier recommendation + visual evidence (Tier 1)**
   - Bucket clips into `pick` / `keep` / `reject` with a one-sentence `aesthetic_note` / selection reason, always displayed beside the 1–3 cached keyframe thumbnails so the creator can verify every decision at a glance.

---

## 4. Source media, external storage, and mixed directories

### 4.1 Arbitrary paths and read-only external storage

- `inputs/` is never a requirement for user footage. Users pass any local path, relative path (for example `../resources/tercel-honor`), or mounted external volume (`/Volumes/TravelSSD/DCIM`, SD card, NAS mount).
- **Direct read-only scanning**: ReachReel never forces copying tens or hundreds of gigabytes onto the local disk before triage. Tier 0/1 reads metadata and seeks to a handful of keyframes rather than sequentially decoding full multi-gigabyte files.
- **External volume I/O guard**: cap decode concurrency when scanning external/removable volumes so slow SD cards or USB drives are not saturated.
- **Mobile USB limitation**: on macOS, phones connected over USB use PTP/MTP and are not mounted as POSIX paths; FFmpeg cannot read them directly. Users export or sync footage to a readable local folder or external drive first.
- **Offline triage and relink**: because `catalog.json` and lightweight thumbnails live locally, users can browse `review.html` and run `pick` even after unplugging the SD card or SSD. When the volume is reconnected, ReachReel relinks winners via `video_key` and `relative_path` to copy or export only the selected files.

### 4.2 Mixed photo and video directories

Mobile and camera export folders (such as `../resources/tercel-honor`) almost always mix photos and videos.

- **Graceful filtering**: v1 focuses on video curation; non-video files are skipped without error and reported in the scan summary (for example `42 videos; 118 images skipped`).
- **Live Photo / motion-photo companion detection**: when a short video clip (for example `<= 3.5 s`) shares the same directory and filename stem as a still photo (`.heic`, `.jpg`, `.jpeg`, `.dng`), mark it with the `live_photo_companion` flag and exclude it from default picks unless `--include-live-photos` is passed, preventing 2-second Live Photos from flooding video selections.
- **Forward-compatible media typing**: every catalog entry carries `media_type` (`"video"` in v1; `"image"` reserved for future photo/cover triage so the schema does not break later).
- **Long clips**: v1 indexes one entry per clip by default; clips longer than a configurable threshold (for example `> 30 s`) can optionally split into scene segments via existing `media.scenes.detect_scenes` so strong moments inside a long walk-through remain discoverable.

---

## 5. Catalog output directory layout

`reachreel scan` follows the global CLI output-directory resolution, interactive `Y/n` confirmation, output-inside-source guard, and `-y`/`-q`/`--json` conventions defined in [Development §5.12](DEVELOPMENT.md).

Catalog-specific additions:

- **Default subdirectory**: `<workspace>/catalogs/<source_name>/` (no timestamp suffix, so repeated runs incrementally refresh the same media catalog rather than creating duplicates):

  ```text
  <workspace>/catalogs/<source_name>/
  ├── catalog.json
  ├── thumbs/
  │   └── <video_key>/
  │       ├── 01_1.20s.jpg
  │       └── 02_5.60s.jpg
  ├── review.html
  └── selections/
      └── <selection_name>.json
  ```

- **Interactive prompt preview**: before creating the catalog directory in an interactive terminal, `scan` shows the read-only source path, discovered media counts, and resolved output path:

  ```text
  Source (read-only): /Users/tercel/Workspace/reachpub/resources/tercel-honor
                      (42 videos; 118 images skipped)
  Output directory:   /Users/tercel/Projects/vlog/output/catalogs/tercel-honor
  Create output directory and start scan? [Y/n]
  ```

- **Portable catalogs** travel with the footage when `--workspace` points to a folder on the source drive. When the chosen root is the source directory itself, the catalog goes into `<source_dir>/catalogs/<source_name>/`, which `scan` excludes from recursive discovery.

---

## 6. Data model, persistence, and caching

### 6.1 Canonical item schema (`catalog.json`)

Every catalog file is written atomically via `core.util.atomic_write_json` and carries top-level provenance (`schema_version`, `created_at`, `updated_at`, `source_root`, `source_volume`, `summary`) plus `items`:

```json
{
  "video_key": "a1b2c3d4e5f6g7h8i9j0",
  "media_type": "video",
  "source": {
    "filename": "IMG_4821.MOV",
    "relative_path": "Day2/IMG_4821.MOV",
    "size_bytes": 48291044,
    "mtime_ns": 1760258538000000000,
    "captured_at": "2026-10-12T17:42:18+09:00",
    "gps_coarse": null
  },
  "tier0_technical": {
    "analyzer_version": 1,
    "duration": 9.4,
    "width": 1080,
    "height": 1920,
    "coded_width": 1920,
    "coded_height": 1080,
    "rotation": 90.0,
    "fps": 60.0,
    "has_audio": true,
    "sharpness": 182.5,
    "shake": 0.18,
    "exposure_mean": 0.52,
    "clipped_highlight_ratio": 0.01,
    "black_ratio": 0.0,
    "static_ratio": 0.12,
    "speech_present": false,
    "visual_signature": "f3a19c08...",
    "flags": [],
    "duplicate_group": "grp_014",
    "group_rank": 1
  },
  "tier1_semantic": {
    "vision_model": "qwen3-vl:8b-instruct",
    "prompt_version": "catalog_skim_v2",
    "content_language": "en",
    "title": "Sunset wooden boardwalk slow push",
    "description": "Warm golden-hour slow push-in along a seaside wooden boardwalk with calm water on the right and no pedestrians.",
    "tags": ["seaside", "sunset", "broll", "boardwalk", "warm-light"],
    "shot_type": "slow_push",
    "mood": "calm",
    "has_people": false,
    "aesthetic_note": "Balanced framing and clean warm light",
    "quality_tier": "pick"
  },
  "keyframes": [
    {"time_sec": 1.2, "path": "thumbs/a1b2c3d4e5f6g7h8i9j0/01_1.20s.jpg"},
    {"time_sec": 5.6, "path": "thumbs/a1b2c3d4e5f6g7h8i9j0/02_5.60s.jpg"}
  ],
  "user_curation": {
    "decision": null,
    "title": null,
    "tags": [],
    "note": ""
  }
}
```

Technical ratios summarize bounded sample windows recorded in `sample_windows`. `black_intervals` and `static_intervals` use source seconds. Thumbnail samples include the window start and exclude its end. `speech_present` is a speech-activity estimate and can be null when the samples are unavailable. Split entries share the source fingerprint and carry `source.start_sec` and `source.end_sec`.

`summary.elapsed_seconds` records the latest scan's elapsed time, including discovery and shared work such as duplicate grouping, up to the catalog write. `summary.video_elapsed_seconds` maps each discovered video's relative path to the time spent fingerprinting it, inspecting it, and running or checking for semantic analysis across all its scenes. Failed attempts and cache checks count toward the time. Both fields use seconds measured by a monotonic clock and are optional when reading older catalogs. `scan --json` returns the same `summary`.

### 6.2 Persistence and cache invariants

1. **Identity by content fingerprint (`video_key`)**: reuses `core.cache.video_key()` (file size + first/last 1 MiB SHA-1). Renaming `IMG_4821.MOV` or moving it into a subfolder still hits both Tier 0 and Tier 1 caches.
2. **Independent Tier 0 and Tier 1 cache invalidation**:
   - `tier0_technical` + thumbnails depend only on `video_key` and `analyzer_version` — upgrading VLM models or switching `content_language` never re-decodes the video.
   - `tier1_semantic` is keyed by `(video_key, vision_model, prompt_version, content_language)` and consumes the already-cached thumbnails.
   - Both layers optionally integrate with the shared platform cache (`core.cache.cache_root()`).
3. **Human curation is sacred**: `user_curation` (`decision`, custom `title`, custom `tags`, `note`) is stored separately from `tier1_semantic`. Re-running `scan --refresh` refreshes AI fields without overwriting user edits.
4. **Thumbnail footprint**: 1–3 keyframes per clip scaled to 640px wide JPEG/WebP (~20–40 KB each; ~15–30 MB for 300 clips).
5. **Privacy and safety**:
   - Validate all paths against path traversal and symlink escape outside the declared source/output roots.
   - Never store credentials, tokens, or raw API headers in `catalog.json`.
   - If GPS metadata is read for location clustering, keep only coarse/local clustering info in `catalog.json` and strip exact coordinates from any exported selection or NLE package.

---

## 7. CLI contract and downstream handoff

### 7.1 `reachreel scan`

```bash
reachreel scan <source_dir> \
  [--config <file>] \
  [--workspace <dir>] \
  [--basic] \
  [--include-live-photos] \
  [--long-clip-split-seconds 30] \
  [--content-language zh|en] \
  [--vision-model <model>] \
  [--refresh] \
  [-y | --yes] \
  [-q | --quiet] \
  [--json]
```

Behavior:
- `--workspace <dir>` writes the catalog into `<dir>/catalogs/<source_name>/`. Root precedence follows the shared [output directory convention](DEVELOPMENT.md#512-cli-output-directories-and-interaction).
- Recursively discovers video files under `<source_dir>` (skipping hidden/system dirs and its own output dir; reporting skipped images and Live Photo companions).
- Runs Tier 0 technical inspection, thumbnail extraction, and duplicate grouping.
- Unless `--basic` is set, runs Tier 1 lightweight VLM indexing on surviving clips (incrementally skipping cached entries unless `--refresh`).
- Writes `catalog.json` and a static `review.html` gallery with thumbnails, defect badges, duplicate group comparisons, titles, descriptions, and tags. Inline players point to available original files. Segmented entries link to the saved source time range.

### 7.2 `reachreel pick`

```bash
reachreel pick <catalog_dir> \
  [--config <file>] \
  [--theme "sunset seaside broll"] \
  [--preset broll|vlog|all] \
  [--quality pick|keep|all] \
  [--exclude-flags blurry,severe_shake,too_short] \
  [--best-per-group] \
  [--orientation vertical|horizontal] \
  [--no-people] \
  [--speech | --no-speech] \
  [--top 15] \
  [--rerank] \
  [--name sunset_broll] \
  [--source-root <dir>] \
  [--handoff-mode symlink|copy --handoff-dir <dir>] \
  [--export-for-editing <dir> [--video-format mp4|mov]] \
  [--format text|json]
```

Behavior:
- Reads `catalog.json` only (seconds; no video decoding).
- Applies deterministic structured filters (`--preset`, `--quality`, `--exclude-flags`, `--best-per-group`, `--orientation`, `--no-people`, `--speech/--no-speech`).
- Matches `--theme` against the saved text and paths. With `--rerank`, the LLM receives the same catalog fields and records a per-clip `selection_reason`. When combined with `--best-per-group`, the shortlist includes one eligible take per duplicate group.
- Persists `selections/<name>.json` and updates a filtered view in `review.html`.
- Supports four handoff targets:
  1. **Offline visual review**: inspect `review.html` in any browser.
  2. **Folder handoff**: `--handoff-mode symlink --handoff-dir <dir>` (zero extra disk space on local volumes) or `--handoff-mode copy --handoff-dir <dir>` (copies only selected winners off an external SD card/SSD; supports `--source-root <dir>` relink when drive paths change).
  3. **NLE handoff**: `--export-for-editing <dir>` reuses `media/edit_export.py` to export a unified editing bundle (Premiere Pro / DaVinci Resolve XML, FCPXML, and Jianying/CapCut assets, with optional `--video-format mp4|mov`). Clip filenames combine selection order and the catalog source name, for example `clips/0001_Dunes.mp4`. The timelines and bundle manifest reference the actual files.
  4. **ReachReel production handoff**: pass the saved selection to `reachreel make` for one narrated video per entry (Tier 2).

Named selections store item identities, source bounds, filters, and reasons under `selections/`. A catalog writer holds an advisory lock during updates. Scan also checks that the catalog JSON was not edited during analysis before replacing it.

The offline HTML review lets the user check or uncheck clips and copy a production command. It passes the checked IDs to `make --keep-clips`. IDs identify the source and its selected bounds, so changing a selection cannot silently substitute a different clip. The source and saved selection stay read-only during review.

### 7.3 Batch production handoff

`make` reads the saved selection in its original order, using the catalog to locate the source root and assist relinking. The relinker verifies each original's fingerprint and searches only inside the recorded root or the explicit `--source-root`. A selected range initializes the new job's ordinary `cuts.json` on the original source clock. The same `Pipeline` analyzes the original, reuses the shared analysis cache where eligible, and applies the cut to the script and finished video. Later manual cut edits are preserved. See the [batch command reference](USER_GUIDE.md#batch-production).

### 7.4 Candidates for automatic joining

With `--auto-join`, `run` can hand off an ordered group as one production job. Grouping uses the eligible clips from the existing scan and pick rules, including selected bounds and deduplication. The initial implementation looks for two or three distinct takes that appear to continue the same recording sequence or event.

- Group within one source folder and picture orientation. Compare the next take's capture time with the previous take's end, allowing up to 12 seconds of gap and 1.5 seconds of overlap for imprecise timestamps. Require at least two shared semantic tags and one of those tags in both titles. In a three-take group, the semantic check applies to every pair. Missing capture time or semantic evidence leaves a clip independent. Audio corroboration and visual continuity across cameras remain follow-ups.
- Keep distinct consecutive coverage and exclude redundant takes through the existing duplicate handling. Order by capture time and preserve the existing source ranges. The manual path uses explicitly selected order and bounds, including when no catalog exists.
- Each proposal references existing source identities and ranges, rather than copying footage into the catalog. Carry the reason, proposed order and any range suggestion into production preview and the batch report. Batch orchestration owns grouping for production and failure recovery. The catalog supplies evidence and source relinking. See [multi-source edit and narration requirements](VIDEO_ANALYSIS_AND_CUTTING.md).

---

## 8. Architecture and module placement

The design preserves ReachReel's strict one-way dependency graph (`cli -> pipeline -> {generation, engines, media, domain} -> core`) without bloating the single-video `Pipeline` orchestrator:

| Module | Layer | Responsibility |
|---|---|---|
| `src/reachreel/domain/catalog.py` | `domain/` | Pure dataclasses/TypedDicts (`Catalog`, `CatalogItem`, `TechnicalMetrics`, `SemanticSummary`, `UserCuration`, `SelectionResult`), preset threshold evaluation, duplicate grouping, and deterministic filtering/ranking. Zero I/O or external imports. |
| `src/reachreel/media/inspect.py` | `media/` | Tier 0 inspection helpers: batch probing, sharpness/exposure/shake measurement (reusing `media/scenes.py` & `media/scene_changes.py`), Live Photo companion detection, and lightweight thumbnail extraction. |
| `src/reachreel/engines/vlm.py` | `engines/` | Add lightweight `skim_clip()` single-call structured VLM summary using language-specific prompts under `src/reachreel/prompts/<lang>/`. Kept strictly separate from Phase 1 action verification loops. |
| `src/reachreel/pipeline/catalog.py` | `pipeline/` | `CatalogPipeline` orchestrating `scan`, incremental cache merge (`core/cache.py`), `pick`, static `review.html` rendering, file copy/symlink/relink, and NLE export handoff. |
| `src/reachreel/pipeline/batch.py` | `pipeline/` | `BatchPipeline` owns ordering, checkpoints, and failure handling across multiple jobs. The catalog handles selection and relinking, and the single-video pipeline owns each job's stages and artifacts. |
| `src/reachreel/cli/main.py` | `cli/` | Thin `scan`, `pick`, and `make` subcommands, global `-q/--quiet`, and the shared output-directory confirmation. |
| `src/reachreel/locales/{en,zh-CN}.toml` | `locales/` | Localized prompts, confirmation messages, summary copy, and quality flag descriptions via `reachreel.i18n.t()`. |

---

## 9. Phased rollout and verification plan

### Phase A — Shared CLI output & confirmation convention ([Development §5.12](DEVELOPMENT.md))

- Unify `analyze` and `make` onto the shared output-directory resolution (`--workspace <parent_root>` > explicit `config.toml` `workspace` > `<CWD>/output/...` with TTY `Y/n` prompt and output-inside-source `[y/N]` guard). Pass an existing work directory directly to `make` or `analyze`. Document the migration from `--workdir` and `--out` in `CHANGELOG.md`, `USER_GUIDE.md`, and `CONFIGURATION.md`.
- Add `-y/--yes` and global `-q/--quiet`.
- **Verification** covers interactive TTY confirmation, non-TTY non-blocking behavior, `--json`, explicit root overrides, the inside-source warning for default destinations, and errors for unwritable parents. Catalog discovery also excludes the output directory when `--workspace` points to the source directory.

### Phase B — MVP 1: `reachreel scan` (Tier 0 + Tier 1 + `review.html`)

- Implement `domain/catalog.py`, `media/inspect.py`, lightweight VLM `skim_clip()` + bilingual prompt packs, `pipeline/catalog.py`, and `reachreel scan`.
- Support mixed photo/video folders, Live Photo companion detection, repeated-take grouping, shared `video_key` caching, and static `review.html`.
- **Verification**:
  - Deterministic unit tests on generated fixtures (blurry vs sharp, black/static clip, short tap, Live Photo pairing, duplicate group ranking, path traversal rejection, incremental cache reuse after rename, `user_curation` preservation on `--refresh`).
  - Real-world mixed folder acceptance run (verifying read-only source integrity, speed per clip, and zero crashes on mixed media).

### Phase C — MVP 2: `reachreel pick` and downstream handoff

- Implement structured filtering, preset switching (`broll` / `vlog` / `all`), `--theme` matching + optional `--rerank`, `selections/*.json`, `--handoff-mode symlink|copy --handoff-dir` with offline relink, and NLE export integration.
- **Verification**: unit & integration tests verifying zero video re-decoding during `pick`, offline selection when source root is detached, relink on re-attach, and valid symlink/copy/NLE outputs.
- Batch handoff coverage follows a saved selection through relinking, separate ranged renders, per-item failure reporting, and retry with finished jobs reused.

### Phase D — Future extensions

- Photo/image curation (`media_type: "image"`) for cover selection and photo-set generation.
- Optional local multimodal embedding index (CLIP/SigLIP) for instant semantic retrieval across 1,000+ clip libraries.
- Interactive catalog browser and one-click curation inside `reachreel studio` ([DESKTOP_ARCHITECTURE.md](DESKTOP_ARCHITECTURE.md)).
