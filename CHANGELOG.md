**English** | [简体中文](CHANGELOG.zh-CN.md)

# Changelog

## [Unreleased]

### Added

- Preview or remove source-edge black frames with `reachreel tune --trim-black`. JSON output lists the proposed source ranges and reasons.
- Show original scene timecodes alongside output narration timestamps in `script.md` and `review.md`.

### Fixed

- Check generated narration against scene facts and reject revisions that exceed the estimated speaking budget of their linked scenes.
- Keep an explicit `--no-bgm` selection when applying edits or resuming the job.

## [0.6.0] - 2026-11-28

### Added

- Local browser fine-tuning studio via `reachreel serve [workdir] [--port 8760] [--open]`, providing a dark-mode interactive timeline (draggable narration segment `start_override`, split/delete source hard cuts, clickable scene thumbnails), live subtitle preview overlay, per-segment audition and audio upload, SRT/mix/import/export inspector, `.history/` undo, HTTP Range media streaming, per-session token auth, and SSE live logs backed by the shared `Pipeline`.
- In-app fine-tuning via `reachreel tune <workdir>` (per-segment text, voice, speed, delivery instruction, locked `start_override`, `gain_db`, `--enable`/`--disable`, `--clear-audio-override`, lightweight non-destructive source video hard cuts in `cuts.json` via `--cut`/`--keep`/`--reset-cuts`, and `.history/` `--undo`), plus `--subtitle-*` layout overrides on `reachreel resume`.
- `reachreel import <workdir>` to validate and import edited scripts (`script.json`/`script.md`), SRT subtitles, full or per-segment narration audio (`--narration`, `--segment-audio ID=PATH`), replacement BGM, `cuts.json`, and round-tripped FCP7 XML / FCPXML timelines (`--timeline`), paired with `reachreel export --narration-mode segments`.
- `install.sh` interactive installer and initializer with an ASCII `ReachReel` banner, step progress bar, spinner, RAM-based model recommendation, `config.toml` generation, and post-install `reachreel doctor` check.
- `reachreel resume <workdir>` resumes all remaining or stale stages in one command without re-specifying the source video path, and `status` reports both `pending_stages` and `resume_command`.
- `reachreel voices` now shows gender/tone traits and supports `--preview <voice>` to synthesize and audition voices directly.
- `reachreel export` now exports separate `bgm.wav` and `ambient.wav` audio stems, adds multi-track audio and scene-cut markers to `timeline.xml` and `timeline.fcpxml`, and supports `--force` overwrite and `--json`.
- Grouped `reachreel run --help` sections, `--json` across all subcommands, `--crf` on `run`, `--max-speedup` on `tts`, and audio mix CLI flags (`--bgm-volume`, `--bgm-duck-db`, `--ambient-volume`, `--ambient-duck-db`, `--target-lufs`) on `run`, `resume`, and `mix`.
- `reachreel status <workdir> [--json]` inspects an existing work directory and reports per-stage state (`ok`, `stale`, `missing`), manual script edits, existing artifacts, QA status, `quality_flags`, and the next actionable command.
- `reachreel run ... --json` prints a machine-readable JSON execution plan (`--dry-run --json`) or execution summary (including `workdir`, artifacts, QA report, and `next_command`) without mixing human-readable QA tables into stdout.
- Agent Skill bundle under `skills/reachreel/` (`SKILL.md` and `references/`) for OpenAI Codex, Claude Code, and other Agent Skills-compatible harnesses.

### Fixed

- Guarded stdout during `--json` runs and model calls so third-party prints (such as Kokoro pipeline startup messages) never corrupt JSON output, and made `run --only ...,render,qa` return `final.mp4` as `output`.
- Unified `ffmpeg` and `ffprobe` discovery (`ffmpeg_bin()` / `ffprobe_bin()`) to find Homebrew's keg-only `ffmpeg-full/bin` automatically, and added actionable fix hints and CJK-aligned columns to `reachreel doctor`.
- Made `reachreel qa` tolerate relocated or renamed work directories by resolving missing absolute manifest paths against the current workdir, and allowed `script`, `tts`, and `subtitle` to run without the original source video file when metadata is saved.
- Accepted global flags (`--lang`, `--verbose`, `--cache-dir`, `--no-cache`) both before and after subcommands, preferred local cached HuggingFace snapshots for offline runs, validated `workdir` existence in `licenses` and `qa`, and removed the misleading speed-up log during `--review-script` estimation.

## [0.5.0] - 2026-11-27

### Added

- Script review shows the linked scene evidence and flags segments without evidence. The post-voiceover review flags segments whose measured duration exceeds their scene budget.
- `reachreel export` creates an editing bundle with H.264 MP4 or ProRes 422 MOV, separate narration and SRT captions, an optional mix, and XML timelines for Premiere Pro, DaVinci Resolve, and Final Cut Pro.
- Speaking style presets via `style_preset` / `--style-preset` (`oral`, `casual`, `literary`, `documentary`, `commentary`, defaulting to `oral`), custom style override via `style` / `--style`, and an optional spoken-delivery polish pass (`script_oral_polish`, `--oral-polish` / `--no-oral-polish`) paired with concrete, conversational VLM scene prompts (`vf-vlm-3`).
- `Qwen3TTSEngine` (`tts_engine = "qwen3"` / `--tts qwen3`) via `mlx-audio`, supporting `CustomVoice` speakers (`Serena`, `Vivian`, `Uncle_Fu`, `Dylan`, `Eric`, `Ryan`, `Aiden`) with natural-language `tts_instruct`, `VoiceDesign`, and `Base` zero-shot voice cloning (`tts_ref_audio` / `tts_ref_text`).
- Configurable voice and acoustic parameters across config (`[tts]` table or top-level `tts_*` keys), CLI flags (`--qwen3-model`, `--tts-speed`, `--tts-instruct`, `--tts-ref-audio`, `--tts-ref-text`, `--tts-temperature`, `--tts-top-p`, `--tts-top-k`, `--tts-repetition-penalty`, `--tts-seed`, `--tts-chunk-pause`, `--tts-pitch`, `--tts-volume`), and per-segment overrides (`voice`, `instruct`, `speed`) in `script.json`, plus comma-blended Kokoro voices and a `reachreel voices` command.

### Fixed

- Partial runs save the work directory and print the last selected stage's artifact. `analyze` also saves a resumable work directory. Stage commands report missing or stale prerequisites and how to regenerate them.
- Explicit configuration, environment variables, and command-line options take precedence over saved work directory settings. Normal resume regenerates unchanged, tracked drafts when writing inputs change and preserves edited drafts.
- VLM retries failed scenes on resume. `--force` bypasses both work directory and shared cache reads for VLM and TTS.
- Both render commands use the same pipeline and preserve the saved subtitle mode unless overridden.
- QA rejects a stale movie after its inputs change. Render and export detect changes to the source and scene timing. Failed encodes preserve the previous movie and QA result.
- Ollama URLs are saved without credentials, query parameters, or fragments.
- Remixing selects a fresh track after the BGM directory changes. Standalone script generation applies changed VLM settings to scene analysis.
- TTS caches publish WAV files atomically and retry synthesis if cached audio is invalid or truncated.
- Editing export preserves the picture span during frame-rate conversion. Unsupported rates report an error with an `export --fps` override.

## [0.4.0] - 2026-11-23

### Added

- English narration, voiceover, and subtitle support (`en-US` and `en-GB` promoted to `supported` in `src/reachreel/languages.py`). Running `reachreel run video.mp4 --content-language en` (or `--tts-language en-GB`) now resolves the full English profile automatically: script target rate (`14.5` chars/sec), default Kokoro voice (`af_heart` / `bf_emma`), default macOS `say` voice (`Samantha` / `Daniel`), Whisper `en` hint, subtitle line width (`42` chars), Latin font (`Helvetica Neue`), and soft-subtitle track metadata (`language=eng`).
- Optional `tts-en` extra in `pyproject.toml` (`spacy`, `num2words`, `espeakng-loader`, `phonemizer-fork`) that stays torch-free by matching `mlx-audio`'s non-transformer `KokoroPipeline` (`trf=False` + `en_core_web_sm` + `EspeakFallback`), plus `tts-zh` as the Chinese group extra.
- English-aware TTS chunking in `_split_for_tts` (splits on sentence/clause boundaries and spaces up to 250 chars instead of chopping words at 70 chars) and punctuation-aware, balanced English subtitle wrapping in `media/subtitles.py`.
- `reachreel doctor` now accepts `--content-language`, `--tts-language`, `--voice`, and `--tts`, validates voice/language agreement, and checks the language-specific G2P stack (including `en_core_web_sm`) with actionable install hints.
- Validation for `en-US` and `en-GB` per `docs/en/LANGUAGES.md` §6: Whisper round-trip CER 0.00% (`af_heart`, `am_michael`, `bf_emma`) and 0.51% (`bm_george`), plus an end-to-end 1080p Niagara Falls run passing QA 20/20 (`pass=20 warn=0 fail=0`).
- Bilingual MkDocs Material site (`mkdocs.yml`, `scripts/mkdocs_hooks.py`, `docs` extra in `pyproject.toml`) with English at the root and Simplified Chinese under `/zh-CN/`, plus `.github/workflows/docs.yml` to copy `README.md` / `README.zh-CN.md` into `index.md`, build in strict mode, and deploy to GitHub Pages.
- `[tool.apdev] pypi_repository = "reachreel"` selects the `[reachreel]` section of `~/.pypirc` for `apdev release`, so this project's uploads use its own PyPI account while the other repositories keep the default section. Requires `apdev >= 0.2.6`; DEVELOPMENT documents the resolution order, the first-upload ownership rule, and the `TWINE_REPOSITORY` fallback.

### Changed

- `speech_chars_per_second`, `voice`, `say_voice`, `subtitle_max_chars`, and `subtitle_font` now default to `0` / empty in `Settings` and `config.example.toml`, meaning "follow the resolved language profile" (Chinese runs still resolve to `3.9`, `zf_xiaoxiao`, `Tingting`, `18`, and `PingFang SC`; explicit overrides always win).
- PyPI metadata now credits `reachpub` and links to the bilingual documentation site.
- The `dev` extra now requires `apdev[dev]>=0.2.8`.

### Fixed

- The CLI reports the version from installed package metadata.

## [0.3.0] - 2026-11-22

### Added

- `src/reachreel/languages.py`: one registry of language profiles per `docs/en/LANGUAGES.md`, mapping BCP 47 tags to per-language defaults (speech rate, subtitle line length, font, engine code, dependency extra). Engine codes such as Kokoro's `a`/`b`/`z` now live only there.
- `tts_language` (BCP 47, `--tts-language`) and the voice/language guard: an unsupported tag or a voice whose language disagrees fails with the list of validated tags instead of producing a wrong-language voiceover that still passes QA. `reachreel doctor` prints the resolved `content` / `tts` / `asr` axes and the engine code.
- `doctor` reports the resolved TTS language and marks a planned language as missing.
- `docs/en/LANGUAGES.md` and its Chinese counterpart define the language and voice specification: BCP 47 tags only, four separate language axes, one language-profile registry, an engine capability contract, per-language dependency extras, and the validation gate a language must pass before it is called supported. Today only `zh-CN` TTS passes that gate.
- `render` warns when `output_height` is 0 and the source is larger than 1080p on its short side, because such a run silently keeps 4K, produces a much larger file, and makes the subtitle size look small. Found by running the Niagara 4K clip end to end.
- Representative-frame deduplication for the VLM stage: each extracted frame is thumbnailed to 16x16 grayscale and dropped when it barely differs from the last kept frame. New setting `vlm_frame_dedup` (default `4.0`, `0` disables) and `--vlm-dedup`; a static long shot now sends one frame instead of three, and the threshold is part of the VLM cache key.
- CI runs the "no CJK in Python source" guard as its own step, so a violation reports the file and line instead of hiding inside the full test output.
- Commit messages are now validated: `scripts/check_commit_messages.py` runs from the `commit-message` pre-commit hook and in CI over every commit a push or pull request adds.
- `.pre-commit-config.yaml` mirrors the CI convention checks locally (`apdev check-imports`, `apdev check-chars`, `ruff`, commit message), installed with `pre-commit install`; the older `.githooks` directory is gone, so clones that used it run `git config --unset core.hooksPath` once.
- `scripts/check_changelog.py` keeps `CHANGELOG.md` and `CHANGELOG.zh-CN.md` structurally in sync in CI: version headings, section order, and the language of each heading. A section that is empty in one language fails; a per-section bullet-count drift only warns unless `--strict` is passed, because one long English bullet can legitimately become two Chinese ones. It found the untranslated `### Added` / `### Known limitations` headings of the 0.1.0 entry, which are now Chinese.
- Development tooling moves to `apdev` (`apdev[dev]>=0.2.5`, APCore's shared toolkit) through a `dev` extra and `[tool.apdev]`. `apdev check-chars` with `scripts/apdev_charset.json` replaces the in-test CJK scan and allows full-width punctuation while keeping Chinese ideographs illegal, and `apdev check-imports` guards the dependency direction.
- `scripts/check_config_docs.py` keeps the configuration surface honest: every `Settings` field must exist in `config.example.toml` and be documented in both `CONFIGURATION.md` files, unknown keys fail, and a default drift only warns unless `--strict` is passed. Its first run found 18 `[qa]` thresholds missing from `config.example.toml`; they are now listed.
- `ci.yml` is split into a `checks` job on `ubuntu-latest` (commit messages, changelog parity, Python sources are English) and the macOS `test` job, so a bad commit subject fails in seconds instead of after a macOS runner is allocated. The unit-test matrix no longer repeats those checks twice.
- Unit tests for the mix filter graph: `mix_filter_graph()` now builds the ducking graph as a pure function, covered for narration-only, ambient-only, BGM-only, both side-chains, zero ambient volume, and duck-ratio clamping.
- `tests/integration/test_scenes.py`: FFmpeg-only fixtures with known cut points (2 s / 4 s) for `detect_scenes`, no-audio / mono / 5.1 clips for `probe_video` channel reporting, and 90° / 180° / 270° clips for coded-vs-display dimensions.
- `tests/integration/test_timeline.py`: covers the narration `atempo` fit path on real WAVs, and that a timeline that already fits is left untouched.
- `tests/integration/test_smoke.py::OnlyReuseTest`: `run --only tts`, `--only mix,render`, and `--only qa` are asserted not to redo earlier stages, using artifact hashes.
- Unit tests for timeline boundaries: empty list, no scenes, unknown scene id, overlong narration warning, and clips shorter than `tail_padding`.
- Retroactive `v0.1.0` (`b8a60ae`) and `v0.2.0` (`c9c3652`) tags, each with a GitHub release whose wheel and sdist were built from the tagged commit. Both are labelled retroactive because neither version had ever been tagged or announced.
- PyPI-facing project metadata in `pyproject.toml`: `Project-URL` entries (homepage, repository, documentation, changelog, issues), eleven Trove classifiers, keywords, and the author. `twine check` passes for the wheel and the sdist, the licence renders through PEP 639 (`License-Expression: Apache-2.0` plus `License-File: LICENSE`/`NOTICE`), and the build emits Metadata-Version 2.5.

### Changed

- `asr_language` now defaults to empty, which means "follow the primary subtag of `content_language`"; Chinese content still resolves to `zh`, so nothing changes for the supported pipeline.
- Hard subtitles now default to white text with a black outline and a soft shadow (`BorderStyle=1`, `subtitle_render = "outline"`), instead of the translucent black box that hid a large part of the frame. The stroke is about 6% of `subtitle_size` and can be overridden with `subtitle_outline` / `--subtitle-outline`.
- `subtitle_render = "box"` (or `--subtitle-render box`) restores the old look, with its padding now configurable via `subtitle_box_padding` / `--subtitle-box-padding`; `subtitle_render = "none"` draws plain white text without stroke or shadow. Work directories that recorded `render_settings` keep their previous mode.
- Supported platform narrowed to macOS 14+ on Apple silicon; Intel macOS is not targeted, and CI pins the current arm64 label.
- `reachreel doctor` now checks the host architecture and fails a `Platform` row on non-Apple-silicon machines instead of letting them run slowly.
- Minimum Python is now 3.11 (`mlx-audio` requires it) and the `tomli` fallback was removed; Python 3.10 can no longer install the package.

### Fixed

- CI now runs on `macos-15`: the `macos-14` label was retired and queued jobs failed with "The configuration 'macos-14-arm64-us-xl' is not supported".
- `render --crf` was parsed but never applied; the value is now forwarded to `Settings.crf` like `--height` / `--fps`, and a test asserts manifest `render_settings` are reused while CLI flags still win.
- The `dev` extra did not actually list `pre-commit`, although `.pre-commit-config.yaml` and the docs tell contributors that `uv pip install -e '.[dev]'` provides it. It is part of the extra again (`pre-commit>=3.5`).

## [0.2.0] - 2026-11-22

### Added

- CI workflow (`.github/workflows/ci.yml`) running Ruff, the unit suite, and `uv build` on macOS for Python 3.10 and 3.12.
- Opt-in integration smoke test (`tests/integration/test_smoke.py`) covering `tts -> subtitle -> mix -> render -> qa` through the real CLI with macOS `say`.
- `tomli` fallback so Python 3.10 can load TOML catalogs and configuration.
- `manifest.json` now records `quality_flags` for degradations that do not stop the run (VLM scene failure, TTS segment failure, ASR fallback, QA warnings).
- Per-segment TTS retry and failure isolation; a single failed segment is skipped, while a total TTS failure aborts with a clear message.
- VLM and Whisper calls now retry with backoff.
- Optional `inputs/bgm/manifest.json` track catalog; `manifest.json` records `bgm_metadata`, and `reachreel licenses <workdir>` exports `licenses.md`.
- `VideoInfo` now records `coded_width` / `coded_height` alongside the rotated display size.
- Optional shared cache in the platform cache dir: VLM results keyed by a video fingerprint and TTS audio keyed by content, plus `reachreel cache info` and `cache clean`.
- Global `--cache-dir` / `--no-cache` flags.
- `subtitle_preset` platform safe areas (`douyin` / `reels` / `shorts` / `landscape`).
- `reachreel doctor --json` for machine-readable environment checks.
- The integration smoke now runs from a Chinese/space path, mixes a BGM track, and burns subtitles.
- `run --review-script` stops after the script stage and writes `script.md` for human review.
- Two-pass `loudnorm` (`two_pass_loudnorm`) with a single-pass fallback, and BGM fade-out (`bgm_fade_seconds` / `--bgm-fade`).
- Subtitle splitting keeps English words intact, and cue timing adds a pause bonus after sentence/clause punctuation.

### Changed

- Project license changed from MIT to Apache-2.0; added the full license text and a `NOTICE` file.
- `--height` is consistently documented and logged as display height for rotated footage.
- Subtitle line length and line count are enforced as hard limits; QA compares text with whitespace normalized.
- Mixing now measures loudness first and then linear-normalizes by default, which adds one audio-only pass.
- The shared cache now defaults to the platform cache dir (`~/Library/Caches/reachreel` on macOS) via `platformdirs`; the legacy `~/.cache/reachreel` is reused when the new directory does not exist yet.

### Fixed

- Test paths in `docs/en/DEVELOPMENT.md` and `docs/zh-CN/DEVELOPMENT.md` now match the `tests/unit/` layout.
- Reusing `scenes.json` no longer keeps stale video metadata; rotation and coded dimensions are refreshed from a fresh probe.

### Validation

- `output/ski` (1080x1920, 82s): full run with existing caches took 41s wall time; QA 20/20 pass.
- `output/niagara` (1920x1080, 93s): full run with existing caches took 56s wall time; QA 20/20 pass.
- `--review-script` wrote `script.md` on the ski work directory without re-running VLM or TTS.

## [0.1.0] - 2026-11-22

### Added

- Local video narration pipeline:
  - FFmpeg scene detection and keyframe extraction;
  - Ollama `qwen3-vl` scene understanding;
  - Ollama `qwen3` narration writing with language-specific prompt packs;
  - Kokoro-82M / MLX Chinese voiceover, with a macOS `say` fallback;
  - `mlx-whisper` speech boundaries + script-based SRT/ASS subtitles;
  - BGM / ambient / narration sidechain ducking;
  - `ffmpeg-full` + libass hard subtitles;
  - H.264/AAC output.
- CLI: `run`, `analyze`, `script`, `tts`, `subtitle`, `mix`, `render`, `qa`, `doctor`.
- Resumable scene, VLM, script, and TTS caches; `manifest.json` records settings, artifacts, and QA.
- QA gate: streams, duration, loudness/true peak, clipping, black/frozen frames, subtitle layout/overflow, and narration alignment.
- Bilingual CLI/UI via `--lang en|zh-CN` and `REACHREEL_LANG`.
- Independent content language via `--content-language zh|en` and `REACHREEL_CONTENT_LANGUAGE`.
- Language-specific prompt packs under `src/reachreel/prompts/{zh,en}`.
- Local input root `inputs/` (Git-ignored): `inputs/bgm/` for background music; `inputs/fonts/` and `inputs/models/` reserved for future use.
- Bilingual documentation: `README.md` / `README.zh-CN.md`, plus `docs/en/` and `docs/zh-CN/`.
- `src/` package layout: `cli`, `core`, `domain`, `engines`, `generation`, `i18n`, `locales`, `media`, `pipeline`, `prompts`.

### Known limitations

- Apple Silicon macOS only; TTS depends on MLX.
- VLM analyzes keyframes per scene, not the full video.
- Subtitles use segment/line-level timing, not word-level karaoke.
- BGM is selected randomly, not matched to mood.
- No GUI, batch queue, or publishing integration yet.
