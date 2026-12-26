**English** | [简体中文](CHANGELOG.zh-CN.md)

# Changelog

## [Unreleased]

### Added

- Redesign Studio Voice Center into three tabs: Built-in Voices (filter by language, gender, and engine, audition, tune speed and Qwen3 emotion/delivery instructions, and persist a default voice), My Voices & Clone (in-app microphone recording with reading prompts, live level meter, playback, pre-save clone audition, and optional set-as-default), and AI Voice Design.
- Add `POST /api/voices/default` (persisting default built-in voice or voice profile to `config.toml`) and `POST /api/voices/preview` (cached WAV audition for built-in voices, saved profiles, and unsaved clone drafts), and include the current default voice in `GET /api/voices`.
- Add narration voice and optional video style selectors to Studio AI Create (Single Video and Batch) with instant voice preview and `X-ReachReel-Builtin-Voice` / `X-ReachReel-Style` import headers.
- Add one-click Video Style presets (Casual Vlog, Short-Form Punchy, Documentary, Cinematic, Commentary) with a live WYSIWYG subtitle preview stage and tone audition in Studio Workbench, linking subtitle appearance and narration speed/delivery.
- Add Analyze-Only queue display, live per-file scan progress (`GET /api/catalogs/{id}`), local video preview, and cancellation in Studio AI Create, plus whole-card click selection for analyzed clips.
- Grant local-only microphone capture permission in the macOS desktop app (`NSMicrophoneUsageDescription` in `Info.plist` and `WKUIDelegate` media capture permission for `127.0.0.1`).

### Fixed

- Stop preview media flickering in Studio AI Create by caching video/image elements by raw URL and skipping token query parameters on `blob:` URLs, and display analyzed scene counts consistently in batch view.
- Fix Studio Analyze-Only `Input validation failed` by sending `"orientation": "any"`, localize validation errors in Chinese, allow macOS `Settings…` and topbar Voice/Settings buttons to open in AI Create mode, and add a dismiss button and `Escape` shortcut to the setup check overlay.

## [0.13.0] - 2026-12-26

### Fixed

- Restrict `cache clean` and `cache info` to ReachReel-owned cache files (`vlm/*.json`, `tts/*.wav`) and validate the cache root so unrelated files in shared directories are never deleted.
- Fix Studio job initialization crash on narrated jobs by separating the localized gain label from `#seg-gain-val`, align mix loudness to `loudness`, guard async job switches, convert split coordinates by preview mode, and localize historical/live logs with keyboard-accessible timeline selection.
- Route Studio `PUT /api/jobs/{id}/settings` through the governed `reel.internal.update_settings` capability under the workdir write lock (409 on contention, 400 on invalid keys), use shared `continuation_stages()` for pending/strict QA scheduling, normalize `profile` and `vlm` in `JobRunner`, and close spawn-time cancellation/shutdown races.
- Preserve immutable content-hashed imported segment recordings for undo/fingerprinting, persist pending settings on partial `--only` runs, inherit absolute `tts_ref_audio` on resume, prevent compounding timeline speedups above `max_speedup`, reject malformed `cuts.json` and SRT inputs, preserve escaped pipes in Markdown script imports, keep trailing subtitle words and character limits, retain trailing unclosed freeze intervals, escape apostrophes in subtitle render paths, trim exported ambient audio to cuts, preserve imported BGM attribution through mixing, and omit disabled BGM on export.
- Cache and restore travel arcs in the shared VLM cache, validate Ollama response envelopes, reject zero-image travel analysis with `vlm.no_frames`, support `SayEngine` in `preview_voice()`, match exact model tags in `doctor`, and harden TOML config editing for commented headers, `[tts]` aliases, and `ollama_url` validation.
- Prevent double-counting repeated key-action labels in `scripts/analyze_benchmark.py`, resolve Homebrew `ffmpeg-full` prefix after installation in `install.sh`, and check both directions for empty changelog sections in `scripts/check_changelog.py`.

## [0.12.0] - 2026-12-24

### Added

- Add a genre-agnostic diagnostic story review loop (`motion_verified` scope plus `{"issue", "ok"}` verdicts) with one-shot targeted retry feedback, align polish/filter/retry thresholds to 60 s videos, reuse VLM scene analysis when editing `--video-context`, unload local Ollama models between stages, and recommend `qwen3.5:9b` for 24 GB and 32 GB Apple silicon Macs in `reachreel doctor`.

- Plan long narration across batches and double-check spoken rewrites. Enable overview sampling in Studio Settings or with `--long-video-overview`.

- Draft chronological long-form narration with per-line review. Combine line, subtitle and volume edits in Studio chat or rebuild from saved narration through QA.

- Select grounded observations on the first pass for short scenic narration. Opt into automatic chat edits and rendering per project, with previews when manual changes are pending.

- Recover rejected contextual drafts from observed details and queue a follow-up for local Ollama after successful production.

- AI Create opens with a centered brief. Add footage to preview it, follow progress in the conversation and switch to the editor without losing drafts or playback position.

- Add Settings and User Guide to the macOS application menu.

- Add an Apple Silicon Studio test app and DMG builder with first-launch checks, model setup, system speech and offline compilation. Enter narration directly when the generated script is empty.

- Studio exposes video and editing file imports in the project media panel. Localized file pickers display the filename separately and show validation results before import.

- Studio adds a horizontal thumbnail strip for manual and AI picks. Drag to reorder or trim, remove a middle section and undo edits. The editing workspace separates video clips from analysis windows and adds timeline zoom.

- Studio opens the library with no clips selected. Preview and select clips directly, set boundaries from playback and replace similar takes in place. Smart selection shows match counts and reasons.

- Studio imports matching selection JSON, trims clips, joins with original audio only and exports source scene evidence ZIPs. Select narration or captions to open adjustments.

- Studio shares a resizable sidebar between AI and Tasks. Collapse, maximize or restore sections while keeping the preview and drafts. Filter batch results in chat and confirm selections manually.

- Studio follows scene keyframes during visual analysis, can pause and resume following, and recovers progress after a silent event stream.

- Studio prepares separate YouTube SRTs, renders a selectable original track and runs QA in one confirmed job. Rewrite or import a script if no narration was generated.

- Studio adds first-video guidance and a task center. Refine unsaved previews, revisit chats by project in one tab, inspect the queue and confirm recovery of selected stopped jobs.

- Use Studio chat or manual tools to review global settings, select models, confirm Ollama downloads, inspect shared caches, preview execution plans and validate public command inputs. Export translated captions from project tools.

- Export translated SRT files with `reachreel translate-subtitles` while keeping the original cue timings.

- Ask Studio to run a single stage, adjust caption, audio and output settings, design and manage voices, compare and confirm cut suggestions, run QA or prepare local music credits and publishing drafts. Both desktop layouts share manual review controls.

- Scan footage in Studio Library, group similar takes and select clips by chat or hand. Review the order before producing separate videos, joining continuous takes or making one compilation.
- Switch between Single and Batch in Studio with separate import drafts on the current page. Search projects, open voice profiles and recheck local dependencies from the left rail.
- Create a video in Studio from a single local file. Review narration before voiceover if desired, follow progress, continue interrupted work and play or save the finished MP4.
- Describe the video at import and chat with a local model in Studio. Preview narration, subtitle and volume changes before saving or regenerating the MP4.
- Preview sources and results on desktop, switch layouts, scan folders and queue selected videos in Studio. Create profiles from authorized recordings, select a narrator and fine-tune individual lines.
- Analyze a folder of videos in Studio and pause before writing. Search summaries, produce selected projects and reopen imported batches.

### Changed

- Studio moves the interface language to User preferences and remembers the selection in the current browser.

- Studio reduces the gap at the right sidebar and uses smaller workspace panel corners.

- Studio opens Settings and Tools in a dedicated workspace and keeps settings chat and Tasks in the right sidebar.

- Studio moves voice profiles, cloning, design and reference comparison into the voice workspace.

- Studio opens production tools in the left panel and previews clips above the library grid. AI and Tasks remain available while reviewing options or picking clips.

- Studio opens in AI Create by default. Switch to Pro workspace for media, fine-tuning and the timeline. Both modes keep chat, progress and video actions together on the right and preserve drafts when switching.
- Show full grouped command paths such as `voice-profile create` in `inspect list` and accept quoted paths in `inspect describe` and `inspect validate`. Remove unsupported root help hints and correct manual join options in examples.

- Require confirmation to delete a local voice profile. Use `--yes` for scripts. Ambient auto-approval cannot authorize deletion.
- Share business exit codes across the CLI and Studio worker. Correlate Studio operations and stage events by run ID, with optional diagnostics.
- Show stage counts for the current Studio run and resume the event stream after a disconnect. Legacy workers still stream logs.

### Fixed

- Studio workers now honor the desktop host’s bytecode policy so processing a video preserves the macOS app signature.
- Studio displays voice cloning and voice detail errors in their respective forms.
- Install the declared lightweight runtime dependencies in CI so subtitle translation tests can run.
- Name the target language in the translation prompts and reject detected language mismatches before replacing an exported SRT.
- Keep Studio audio previews, file selections and export results with the correct project. Encode media links for names containing URL punctuation and allow sign-in when browser storage is blocked.
- Keep the voice library and standalone video checks usable after a saved narrator is removed. Avoid repeating analysis for a storage path change and preserve damaged job manifests on join retries.
- Keep imported subtitles and narration on resume, preserve the actual mix target when rendering alone and recheck the video when QA thresholds change.
- Keep Studio drafts on the correct job and segment during drags, failed navigation and delayed saves. Recover after an event log is truncated and refilled. Preserve a voice profile that replaces the confirmed folder before removal.
- Serialize Studio settings and standalone QA writes with the pipeline. Preserve zero margins, disabled options and mix loudness, and reject invalid settings without partial updates.
- Replan explicit batch and Studio changes before reuse. Recover source metadata for the first check and preview. Hide inconsistent QA reports and rerun failed or strict warning checks when requested.
- Preserve Studio drafts across saves, reject conflicting field updates and restore counters after a missed stage start. Stop voice profile deletion if the confirmed directory changes and preserve the business result if trace output is interrupted.
- Honor cancellation before a worker starts, between stages and during shutdown. Protect job discovery, export and profile deletion from symlink redirects.
- Reuse the event sequence during a run, recover incomplete log tails and serialize concurrent Studio writers. Keep slow clients and worker output bursts from blocking the next run.
- Reject stale job writes and invalid quality settings. Keep the video reference when saving settings before the first manifest and preserve QA reports when job metadata is corrupt.
- Wait for worker shutdown, combine pending analysis stages and recover Studio progress after concurrent event writes or journal replacement.
- Require explicit consent for streamed voice profile deletion. Align approval exits, redact unknown capability names and report interrupted executions as exit 130.
- Restore per-job settings on batch resume. Show configured fields in Studio, keep drafts on reconnect and reload replaced previews.
- Recover missing video references in partial jobs and repeat QA when the report and job summary disagree.
- Allow cancellation and shutdown while another writer holds the event log. Isolate progress by run, align validation and cancellation exits, and preserve business results when output is interrupted.
- Remove unfinished Studio imports when the runner rejects them and show QA failures in the project list only while the report is current.
- Create private Studio event logs and reject job metadata symlinks that point outside their work directory.

## [0.11.0] - 2026-12-22

### Added

- Add `indextts` TTS engine support (`mlx-community/IndexTTS-1.5`) alongside a local `voice-profile` feature plugin (`reachreel voice-profile create|list|show|delete`) under `data_root/voices/<name>/`.
- Add `voice_polish` presets (`raw`, `crisp`, `crisp_magnetic`, `ultra_clear`), `ambient_clean` wind-noise high-pass modes (`off`, `auto`, `on`), and adaptive narration loudness normalization (`loudnorm=I=-16:TP=-1.5:LRA=9`) before sidechain ducking.
- Add outdoor/travel style bundles (`citywalk`, `travel_vlog`, `street_doc`), `--speech-tone` (`casual`, `balanced`, `formal`), mood-aware `pick_bgm(..., mood_hint=...)` matching `manifest.json` moods/tags or track stems, and peak-window ambient swell.
- Add lightweight travel VLM analysis (`vlm_travel`, `vlm_travel_arc`), source audio profiling (`media/audio_profile.py`), and translation-aligned keyframe pixel metrics (`media/visual_metrics.py`) to ground brightness and motion claims.
- Add bottom-up shot curation (`shot_role`, `worth_speaking`, `highlight`, `skip_reason`), labeled per-scene arc frames (`[scene_id=X, Y.Ys]`), highest-score beat prioritization in `_fit_segments()`, per-beat evidence isolation, and `must_reflect` concrete noun anchors during polish.
- Migrate the capability runtime, CLI, and Studio server to `apcore 0.35.0` and `apcore-kit[cli] 0.3.1` with static `FeaturePlugin` registration (`diagnostics`, `stages`, `production`, `catalog`, `delivery`, `editing`).
- Extract pure `apcore`-free application services (`pipeline/context.py`, `pipeline/diagnostics.py`, `pipeline/production_service.py`, `pipeline/edit_service.py`, `pipeline/delivery_service.py`) shared by both CLI and Studio.
- Add native capability discovery (`reachreel inspect list|describe|validate`), dedicated read-only planning/cut commands (`plan`, `batch-plan`, `suggest-cuts`), and top-level `undo`.
- Register ReachReel domain error codes (`REEL_*`) in `ErrorCodeRegistry` with unified CLI exit codes and Studio HTTP status mapping.

### Changed

- **Breaking CLI changes** aligned with `apcore-kit[cli]`:
  - Replace `--json` with `--format json|table|yaml|jsonl` (and `--fields` projection).
  - Replace `contract --json` with `reachreel inspect list|describe|validate`.
  - Replace business `--dry-run` on `make`/`run` with `plan`/`batch-plan`, and on `edit`/`import`/`undo` with `--preview-only` (`cache clean --preview`), reserving `--dry-run` for `apcore` preflight validation.
  - Rename `--format mp4|mov` to `--video-format mp4|mov` on `export` and `pick`, `--output-file` to `--output-path` on `licenses` and `voices`, and boolean toggles to positive `--bgm/--no-bgm`, `--enabled/--no-enabled`, and `--speech/--no-speech`.
  - Move global options (`--ui-language`, `--config`, `--verbose`, `--quiet`, `--cache-dir`, `--no-cache`) onto the root `reachreel` Click group.
- Route Studio HTTP endpoints through `ReachReelRuntime` with explicit `config_path` forwarding and isolated `python -m reachreel.capabilities.worker` subprocess execution.

### Fixed
- Split `IndexTTSEngine` synthesis per sentence with a duration hallucination retry guard on both `Qwen3TTSEngine` and `IndexTTSEngine` to avoid skipped or garbled Mandarin lines.
- Split multi-sentence timeline segments into per-sentence subtitle cues when the spoken window exceeds `max_seconds`, and tighten overflowing segments gently in `place_segments()` to prevent domino lag across scene boundaries.
- Preserve `original.instruct` during script polish, use natural `3.1` chars/s default pacing for `indextts` Mandarin scripts, keep `travel_editorial` phrasing from being dropped by verbatim quote checks, and honor `data_root` overrides in `Settings._resolve_paths()`.
- Prevent choppy 1–2 character fragment sentences and vague clichés in spoken polish prompts.
- Ensure Studio job cancellation inspects the full process group and escalates to `SIGKILL` when child processes ignore `SIGTERM`.
- Ensure `edit --update-video` and `import --update-video` preserve newly edited scripts (`force_selected=False`) and saved `subtitle_engine` settings.
- Enforce workspace boundary checks on `run` catalog and batch outputs and isolate third-party stdout writes during JSON output.

## [0.10.1] - 2026-12-12

### Added

- Let the installer take a custom FFmpeg source through `REACHREEL_FFMPEG_URL`; the pinned SHA-256 still decides whether the file is accepted.
- Find the FFmpeg that the installer places in ReachReel's default binary search path.

### Changed

- Install the local toolchain without requiring Homebrew: uv manages Python 3.12, Ollama uses its official installer, and FFmpeg falls back to a checksum-verified build (GitHub first, then a mirror) when Homebrew is absent or cannot provide `ffmpeg-full`.
- Check macOS 14 or newer and the available disk space before downloading models, retry interrupted downloads, and list any model that still needs `ollama pull` when the run ends.
- Warn when an existing `reachreel` command points to another installation, and name the binary this run installed.
- Point the `doctor` FFmpeg hints at rerunning the installer instead of Homebrew.

## [0.10.0] - 2026-12-12

### Added

- Let `run` join related takes automatically or assemble specific files and ranges in creator-selected order. Preview the edit and trace joined times to the originals.
- Export playable join comparisons and original-sound edits. Apply optional sound overlaps and creator-selected detail shots at joins.
- Choose a built-in voice and speaking style directly on `run`. Filter the voice catalog by gender.
- Recommend a video approach and wording style from whole-video analysis. Play finished batch videos and inspect these decisions in `batch.html`.
- Play originals from the catalog review and use existing job frames as posters in batch previews.

### Fixed

- End editing-export audio exactly on the last picture frame so the exported movie keeps the timeline duration on every frame rate and FFmpeg build.
- Honor the whole-video narration approach through drafting, compression and fallback. Give scenic and travel footage room to breathe and show the narration plan in script review.

## [0.9.0] - 2026-12-11

### Changed

- Let narration drafting select whole scene facts by evidence ID.

### Fixed

- Keep whole scene facts reselected during compression when they fit alongside existing action evidence.
- Preserve compound narration openings so a repeated-background judgment cannot remove a distinct action.
- Keep whole draft clauses in their original scenes when shortening narration. Log why a line was rejected or a fallback was used.
- Keep valid narration citations when the review response also contains invalid quotes.
- Recover omitted narration citations for whole timed facts in the linked scenes.

## [0.8.0] - 2026-12-10

### Changed

- Install the latest published ReachReel from PyPI in a dedicated environment. Run the installer and the CLI from any folder. Reruns preserve existing settings and existing command links.

### Fixed

- `mlx-whisper` subtitle alignment now adds ReachReel's resolved FFmpeg directory (such as keg-only Homebrew `ffmpeg-full`) to `PATH` while transcribing, so macOS runs without `ffmpeg` on the shell `PATH` no longer fall back to the TTS timeline.

- Retain a job's saved custom background music when `make` rebuilds the mix. The preview shows the retained track, and explicit music settings can still select a different one. Older jobs that saved only the chosen track can reuse it too.

- Wrap hard subtitles within the horizontal safe area on narrow videos, including Chinese text, without changing the separate subtitle file or its timing.

- Keep oversized hard-subtitle words and identifiers inside the horizontal safe area on narrow videos.

## [0.7.0] - 2026-12-04

### Added

- Use `reachreel make` to produce a narrated video for each clip in a saved selection or footage folder. Preserve selected source ranges, preview jobs, and retry failed or incomplete jobs while reusing finished videos.
- Keep or exclude clips on the offline review page before starting production.
- Use `reachreel config` to read and change settings without opening the file: `path`, `list`, `get`, `set`, `unset`, `edit`, and `init`. `set` validates the name and the value, keeps comments and other keys, and prints the value in effect.
- Understand the whole video before writing a word. `reachreel analyze` samples frames from across the source and saves `profile.json` with the genre, the intended viewer, the tone, and the narration approach: step-by-step action, observation, story, explanation, or no narration. Every narration line now follows that profile instead of describing one shot after another.
- `analyze` and `make --dry-run` report the whole-video pass as its own stage, and `script.json` records the profile it followed under `video_profile`.

### Changed

- Load the settings saved by the installer automatically for new jobs, including when ReachReel is launched from another folder.
- Apply changed production settings when continuing a finished job with `make`, including environment overrides. Report a missing explicit settings file before starting.
- The installer prompts for a data directory and prints a runnable first command.
- Footage judged observational asks for fewer narration lines and leaves room for the picture; footage judged silent writes no narration and keeps only the original sound.
- Observation and story narration are checked against the footage structurally (unsupported cuts, handling changes, contradicting scene claims) instead of clause by clause, so a natural line is no longer rewritten back into a scene description.
- Settings and media no longer live in the code checkout. `config.toml` moves to the platform configuration directory (`~/Library/Application Support/reachreel/config.toml` on macOS, `~/.config/reachreel/config.toml` on Linux) and background music, job directories and finished videos move to the new `data_root`, which defaults to `~/reach-workspace/reachreel`. `~/reach-workspace` is the container shared by every Reach product; each product owns one child folder named after its CLI, so a tool that enumerates its own workspace never sees another product's output. `reachreel doctor` prints both paths. A `config.toml` next to the checkout is no longer read.
- Rename the installer's `--workspace PATH` to `--data-dir PATH`, which sets `data_root`.
- Defaults and relative values in `config.toml` — `workspace`, `bgm_dir`, `bgm_file`, `tts_ref_audio` — now resolve against `data_root` instead of the directory holding the config file. Paths given on the command line or in environment variables still resolve against the current directory.

### Fixed

- `reachreel status` and `make --dry-run` treat a saved whole-video analysis with no usable answer as a finished stage, so a job without a reachable vision model resumes at the next real step instead of looping on `profile`.

### Breaking

- Use `make` for a source video, a folder of videos to produce, a saved selection, or an existing job. It replaces `batch`, `resume`, and the single-video form of `run`. Use `run <source-video-folder>` for automatic scanning, selection, and production. Run `pick` again to refresh saved review pages with the new command.
- Use `--workspace` in place of the `--work-root` CLI option. Configuration and new job snapshots use `workspace`.
- Read `apply` in the JSON response from `import --update-video`, replacing `resume`. The field matches `edit --update-video`.
- `pick` prints the review page path for terminal users. Scripts can use `pick --json` and read `output` for the saved selection path.
- Remove the `work_root` config alias. Only `workspace` is read.
- `--only` accepts one user-facing name per stage: `probe`, `analyze`, `script`, `voiceover`, `subtitle`, `mix`, `render`, `check-video`, `all`. `analyze` covers the whole analysis (the new whole-video pass plus the per-shot pass). The aliases `vlm`, `subtitles`, `qa`, and `scenes` are rejected so a typo cannot silently skip work; internal stage ids stay available to internal callers only.
- Rename the frame-analysis options: `--vlm-model` to `--vision-model`, `--vlm-workers` to `--vision-workers`, `--vlm-frames` to `--vision-frames`, `--vlm-dedup` to `--vision-dedup`, and `--scene-threshold` to `--shot-sensitivity`. The config keys follow: `vlm_model` to `vision_model`, `vlm_workers` to `vision_workers`, `vlm_frames_per_scene` to `vision_frames_per_shot`, `vlm_frame_dedup` to `vision_frame_dedup`, `vlm_max_width` to `vision_max_width`, `scene_threshold` to `shot_sensitivity`, and `REACHREEL_VLM_MODEL` to `REACHREEL_VISION_MODEL`.
- Rename the remaining jargon to plain wording: `--crf` to `--quality` (`high`, `balanced`, or `small`), `--target-lufs` to `--loudness`, `--whisper-model` to `--subtitle-model`, and `--asr-language` to `--subtitle-language`. The config keys follow: `crf` to `quality`, `target_lufs` to `loudness`, `true_peak` to `peak_ceiling`, `two_pass_loudnorm` to `accurate_loudness`, `whisper_model` to `subtitle_model`, and `asr_language` to `subtitle_language`. Rename these keys in an existing `config.toml`; unknown keys are ignored.
- When upgrading an early source installation with checkout-local settings, back up settings and jobs and convert a settings copy using the [migration table](docs/en/CONFIGURATION.md#migrate-legacy-config).

## [0.6.0] - 2026-12-03

### Added

- Show live CLI progress for folder scans and single-video work, including current paths, scene and segment counts, duplicate grouping, and FFmpeg render preparation and encoding.
- `scan` saves the latest elapsed time for each source video and the whole batch in `catalog.json` and returns both with `--json`.
- `analyze` saves the latest analysis time in `manifest.json`, where it stays available after running later stages, and returns it with `--json`.
- Use `reachreel pick` to filter an offline catalog by theme, quality, and repeated takes, with optional local reranking. Save named selections and relink selected originals for copying, symlinking, or MP4 and MOV editing bundles with location metadata removed.
- Use `reachreel scan` to index mixed media directories. Run technical checks without a vision model or add a local semantic skim. Reuse cached results, compare repeated takes in the offline thumbnail gallery, and keep manual curation on rescans.
- Share interactive output directory confirmation across `run`, `analyze`, and `scan`. Use `-y/--yes` to skip confirmation and global `-q/--quiet` to suppress routine progress.
- Export a saved workpiece comparison with its original baseline from an adjacent analysis window and require a verified material identity link when scoring it.
- Retry a failed workpiece registration with one fixed-interval sample sequence inside the same shot.
- Mark the workpiece comparison area during witness selection and review an alternate when the first view is obstructed.
- Sample a bounded local region before and after a workpiece contact when representative frames leave the surface change unresolved.
- Register an apparent tool contact to later exposed views and measure persistent workpiece changes without requiring contact in every witness.
- Reuse conclusive contact labels for the same native source time, crop, and participant instructions in overlapping short-action reviews.
- Start pickup and placement narration at the visible result while retaining earlier evidence for cut validation.
- Report why short-action review withheld a candidate and log source timestamps for accepted witnesses.
- Cite and place narration separately for repeated short actions with the same wording.
- Name the tracked participant when drafting short-action wording for a shot with several people.
- Find the next independently witnessed occurrence when a short-action proposal repeats an already confirmed interval.
- Find cross-window placement candidates from visible descent and background-registered motion, then require independent support and identity review.
- Alternate individual action review attempts among eligible participants in a shot with multiple actors.
- Log action proposal and witness review durations, and reuse identical structured review replies within one scene's analysis.
- Require adjacent decoded source frames before publishing a precise pickup departure and retain the broader pickup if the native-frame review is inconclusive.
- Skip the narration request when the minimum line cannot fit, and use fitting, independently cited lines when the initial default writer request fails.
- Review key-action evidence for up to two anchored participants when a shot has no single tracked subject.
- Verify up to two distinct key-action candidates per picture group, retaining independently confirmed repetitions with their own source witnesses.
- Reconstruct short action phases from a contact or separation review that does not see the proposed spatial relation, then verify the starting and result pictures.
- Refresh cached entity analysis when action-review prompts or wording change.
- Keep the tracked actor and nearby related objects in a stable action-review crop. Sample short windows more densely and verify each claim against its visible relation.
- Verify short actions whose visible result differs from their starting state, comparing the same two parts in all three source frames. A sustained change needs two consecutive observations of the new state.
- Verify brief visible changes on the same tracked person using three separately reviewed action phases. Export the source frames and align narration with the visible result and follow-through.
- Ground short-action phases in separately labeled source pictures and give verified key actions priority in the default draft when the speaking window permits.
- Verify short-action wording and its outcome against their respective source frames, then combine the two verified phrases for narration.
- Prefer confirmed key actions and verified returns when the narration fallback must choose between supported events and static observations.
- Recover a brief action posture from a visible, tracked actor, independently recheck its two endpoint frames and a middle frame, and make the evidence available to narration.
- Preserve intervals with repeated apparent contact between the same participants when suggesting stationary cuts.
- Record source-timed boxes for distinct people and objects, plus review-only interaction candidates with explicit participant roles.
- Export numbered entity boxes and candidate roles on the saved original frames. Merge repeated same-kind entries whose boxes and source times match across multiple observations.
- Focus a single-frame review on small candidate tools using visible appearance. Require a nearby crop to corroborate a materially different box and retain the original box in the report.
- Link apparent tool contact to a named tool, affected entity, source frame and point near both boxes. Show it in candidate evidence.
- Measure localized workpiece changes that persist after surface alignment and retain all three source witnesses in candidate evidence.
- Fall back to sequential surface registration for a bounded set of neighboring frames when the initial three-frame registration cannot measure a change.
- Recheck small opposing contact offsets when nominal surface alignment fails. Add strict workpiece benchmarks for source witnesses, localized regions, participant attribution and negative controls.
- Link participants across adjacent analysis windows in one continuous shot when distributed feature tracks, a unique matching box and a local identity review agree. Export the two original witness frames.
- Recover a short narration line from a longer observed fact when no complete fact fits, with independent review and per-scene timing limits.
- Save paired source witnesses for changing visual states. Use the observed interval for narration timing and recheck it when previewing cuts.
- Record measured fades to and from black, including at the source edges, and protect the transition intervals in cut suggestions.
- Measure subject exits at a video frame edge, export source witnesses, and protect the transition in cut previews.
- Recheck a recent edge direction when a clipped final view makes the apparent direction of subject exit unreliable.
- Verify when the same subject returns through a frame edge across adjacent analysis windows and export the arrival and identity frames.
- Save the initial subject box for visibility tracks when available and allow visibility benchmarks to identify the subject by its position in the original frame.
- Confirm cross-window frame returns when the subject descriptions differ and the later target's continuous source-frame track meets the verified return pose. Keep that reference in evidence and cut checks.
- Prepare a cover from kept footage, title options, and an editable description with `reachreel prepare-post` or `run --prepare-post`.
- Export playable excerpts from the rendered picture and mix at cut joins and trimmed edges, with the corresponding source and output times.
- Label exported action evidence as confirmed or review-only, including groups with refined timestamps and unconfirmed action text.
- Forecast narration timing before approving suggested cuts and refuse selections that introduce or worsen measured timing conflicts.
- Preview and apply quiet stationary pauses between confirmed actions in the same shot, including across analysis window boundaries.
- Recover removable portions of stationary holds around short sounds and protected picture events, leaving context around each event.
- Confirm when a hand withdraws from an object that is already supported, with separate source evidence for visible grip motion and later clearance.
- Recover quiet tails after verified settling when nearby camera planes explain small differences in framing. Preserve local picture detail and report the registration evidence in cut previews.
- Verify decoded frame timing at each source-order cut in QA when the render preserves source frame timing.
- Compare finished cuts with their kept source frames in QA, checking every frame near each join and reporting local picture differences.
- Measure original-audio offsets near joins in ambient-only edits and report offsets and unreadable or ambiguous comparisons in QA.
- Expose a machine-readable CLI contract for command discovery and the analysis, cut review, and delivery workflow.
- Add strict benchmark acceptance for source picture changes, subject visibility, cutting, supported interactions, and trim windows.
- Seek new local knife anchors at camera-compensated motion peaks and export review frames when contact remains unresolved.
- Refine the start of a verified cut when the tracked blade interrupts the prior workpiece outline in consecutive source frames. Recheck unstable workpiece registration with local texture and recover blade points from visible parallel borders.
- Export labeled source evidence for saved action boundaries and visibility with `reachreel evidence`.
- Keep source citations when generated narration uses a verified paraphrase of a confirmed timed action.
- Measure gradual dissolves below the abrupt-cut threshold and protect their complete source intervals in cut previews.
- Record picture-change candidates and analysis-window boundary reasons, preserving original timestamps inside merged windows.
- Apply selected cut suggestions from a saved preview after rechecking revisions and source evidence.
- Preview quiet stationary lead-ins and tails around confirmed actions with `--suggest-cuts`, including retained ranges, evidence, and estimated time saved.
- Export before-and-after source clips and the join timestamp for a saved cut suggestion with `reachreel evidence`.
- Record source ranges for confirmed actions quoted in generated narration and recheck them during cut previews and review.
- Recover supported placements from rejected cutting proposals and record the first sustained resting pose using local tracking and a wider review crop.
- Confirm ordinary supported placements of tracked objects even when the coarse action names the hand as the actor.
- Recover short gaps in placement and pickup registration with nearby measured frame pairs. Track earlier lowering from stable upper object patches and retry placement when the guide box includes pixels at the sides.
- Confirm supported placements across adjacent analysis windows in one shot and retain their original motion and rest evidence through export and cut review.
- Identify the direct support for placements and export an independent first-contact bracket when adjacent source frames substantiate it.
- Derive placement contact from per-frame observations and resample the bracket on the source clock to recover high-rate pictures.
- Confirm an object pickup from a visible support, export the departure frames, and require that evidence for generated pickup narration.
- Recover a timed subject-motion action from tracked pixels and a local background fit when the scene has no action candidate.
- Preview or remove source-edge black frames with `reachreel edit --trim-black-edges`. JSON output lists the proposed source ranges and reasons.
- Show original scene timecodes alongside output narration timestamps in `script.md` and `review.md`.
- Record decoded source-frame timestamps and two-frame action evidence in `scenes.json`, with source ranges in `script.md`.
- Review subject visibility in local crops to distinguish loss, occlusion, and reappearance. Trace one continuously visible action occurrence across local source frames to check its boundaries.
- Sample around the first uncertain visibility gap and record a short source-time track. Confirm moving-subject occlusion only when a visible blocker covers the projected location.
- Move action review crops with the confirmed subject positions and verify blade clearance separately for knife passes. Recover missing subject positions and check foreground blocker boxes in local views around a short track.
- Recover a visible trailing fragment when a separate foreground box explains an oversized subject box. Verify first blade contact with denser source frames near the onset.
- Check the onset of a knife pass against measured local blade and workpiece geometry before using the visual review.
- Refine blade-contact onset separately from first-piece separation using a luminance-based workpiece outline. Select the endpoint check with `--cut-completion`.
- Open a local browser editing panel with `reachreel studio --open`. It supports moving narration segments, splitting or deleting source cuts, scene navigation, live subtitle previews, segment audition and audio replacement, and undo.
- Use `reachreel edit` to change a narration segment's text, voice, delivery, timing, or gain and to save non-destructive cuts to `cuts.json`. Use `--undo` to restore the last saved snapshot. `reachreel resume` accepts subtitle layout overrides.
- Use `reachreel import` to bring in edited scripts, subtitles, narration audio, replacement background music, a cut list, or an FCP7 XML or FCPXML timeline. Use `reachreel export --split-narration` to export separate narration segments.
- `install.sh` interactive installer and initializer with an ASCII `ReachReel` banner, step progress bar, spinner, RAM-based model recommendation, `config.toml` generation, and post-install `reachreel doctor` check.
- `reachreel resume <workdir>` resumes all remaining or stale stages in one command without re-specifying the source video path, and `status` reports both `pending_stages` and `resume_command`.
- `reachreel voices` now shows gender/tone traits and supports `--preview <voice>` to synthesize and audition voices directly.
- `reachreel export` now exports separate `bgm.wav` and `ambient.wav` audio stems, adds multitrack audio and scene-cut markers to `timeline.xml` and `timeline.fcpxml`, and supports `--overwrite` and `--json`.
- Group `reachreel run --help` by task. Expand JSON output and expose render quality, maximum voiceover speedup, and audio mix controls on the commands that use them.
- `reachreel status <workdir> [--json]` inspects an existing work directory and reports per-stage state (`ok`, `stale`, `missing`), manual script edits, existing artifacts, QA status, `quality_flags`, and the next actionable command.
- `reachreel run ... --json` prints a machine-readable JSON execution plan (`--dry-run --json`) or execution summary (including `workdir`, artifacts, QA report, and `next_command`) without mixing human-readable QA tables into stdout.
- Agent Skill bundle under `skills/reachreel/` (`SKILL.md` and `references/`) for OpenAI Codex, Claude Code, and other Agent Skills-compatible harnesses.

### Changed

- **Breaking CLI change.** Replace `export --out` with `export --output-dir`. Replace `--out` on `voices --preview` and `licenses` with `--output-file`. Use `pick --export-for-editing` in place of `pick --export-edit`.
- **Breaking CLI change.** Replace `--bgm`, `--bgm-dir`, `--bgm-fade`, and `--no-bgm` with `--background-music`, `--background-music-dir`, `--background-music-fade-out`, and `--no-background-music`. For mixing, use `--background-music-volume`, `--background-music-reduction`, `--original-audio-volume`, and `--original-audio-reduction` in place of `--bgm-volume`, `--bgm-duck-db`, `--ambient-volume`, and `--ambient-duck-db`. The new options take the same values.
- **Breaking CLI change.** Use `--skip-video-check` in place of `--no-qa` on `run`, `resume`, `edit`, and `import`.
- **Breaking CLI change.** On `edit`, replace `--disable` with `--skip-segment`, `--enable` with `--restore-segment`, and `--clear-audio-override` with `--use-generated-voiceover`. On `import`, replace `--cuts` with `--cut-list` to reuse a `cuts.json` file.
- **Breaking CLI change.** Use `reachreel check-video` to check a finished video, `reachreel studio --open` to open the editing panel, and `reachreel prepare-post` to draft a cover, titles, and description. These replace the `qa`, `serve`, and `package` commands. Replace `run --package` with `run --prepare-post`, and use `--fail-on-warning` in place of `qa --strict` and `--qa-strict`. The former command and option names have been removed.
- `edit` and `import` use the job's saved narration and voice languages by default. Remove `--language`, `--content-language`, and `--voice-language` from these commands and use `--ui-language` to change the terminal messages. Both commands now honor `--cache-dir` and `--no-cache` when updating the video.
- **Breaking CLI change.** Replace `--cut-preview` with `--cut-suggestions-file` on `edit` and `evidence`, `edit --trim-black` with `edit --trim-black-edges`, and `import --segment-audio` with `import --narration-segment-audio`.
- **Breaking CLI change.** Replace `reachreel tune` with `reachreel edit`. Use `--narration-segment`, `--segment-start`, `--voice-speed`, `--voice-instructions`, and `--voice-volume-db` in place of `--segment`, `--start`, `--speed`, `--instruct`, and `--gain-db`. Use `--remove-ranges` and `--keep-ranges` instead of `--cut` and `--keep`.
- **Breaking CLI change.** Replace `tune --apply` with `edit --update-video` and `import --resume` with `import --update-video`. By default, both commands save changes to the job. Add `--update-video` to generate the updated video. Replace `import --narration` with `import --narration-audio`.
- **Breaking CLI change.** Replace `--tts-pitch` and `--tts-volume` with `--voice-pitch` and `--voice-volume`. Use `--voice-reference-audio` and `--voice-reference-text` in place of `--tts-ref-audio` and `--tts-ref-text`.
- **Breaking CLI change.** Replace `reachreel tts` with `reachreel voiceover`. In a `run --only` stage list, use `voiceover` in place of `tts` or `timeline`. Replace `--tts-speed` with `--voice-speed` and `--tts-instruct` with `--voice-instructions`.
- **Breaking CLI change.** Replace `--tts` with `--voice-engine`. For editing exports, replace `--narration-mode segments` with `--split-narration` to put separate narration clips on the timeline. Omit `--narration-mode track` to use the default single narration clip.
- **Breaking CLI change.** Use `--language zh` or `--language en` to set the interface and content together and have voiceover follow the content. Replace `--lang` with `--ui-language` and `--tts-language` with `--voice-language`. In the installer, replace `--lang` with `--ui-language` and `--content-lang` with `--content-language`.
- Stage help lists the options each command uses. Set voice options with `run` or `voiceover`, and subtitle recognition options with `run` or `subtitle`. For terminal messages on tools such as `status`, use `--ui-language`.
- Use `run --only check-video` for the finished video check. Terminal stage lists use command names such as `voiceover` and `check-video`. Use `edit -s` to select a segment and `edit -u` or `import -u` to update the video.
- Changing the voiceover language selects the matching default if a lower-priority Kokoro voice is incompatible. Studio accepts `background` and `plain` subtitle styles.
- **Breaking CLI change.** Use `--video-context`, `--narration-style`, `--narration-preset`, and `--narration-amount` in place of `--brief`, `--style`, `--style-preset`, and `--density`.
- **Breaking CLI change.** Use `--subtitle-timing speech` or `--subtitle-timing segments` in place of `--asr mlx-whisper` or `--asr none`. Use `--subtitle-chars-per-line`, `--subtitle-margin-bottom`, and `--subtitle-background-padding` in place of `--subtitle-chars`, `--subtitle-margin-v`, and `--subtitle-box-padding`.
- **Breaking CLI change.** Use `run --rebuild`, `analyze --refresh`, or `scan --refresh` in place of each command's `--force`. Use `run --redo-scenes-and-script` in place of `run --no-resume`.
- **Breaking CLI change for subtitles.** Use `--subtitle-mode selectable` in place of `--no-burn`, or choose `always-on` to put subtitles on the video. Use `--subtitle-style` in place of `--subtitle-render`. The old `box` and `none` values become `background` and `plain`.
- **Breaking CLI change.** Replace `scan --tier0-only` with `scan --basic` for the basic scan. Replace `export --force` with `export --overwrite` to replace an existing editing bundle.
- Name rendered videos `<source_stem>_narrated.mp4` and batch editing clips `<sequence>_<source_stem>.<format>`. Read the actual output paths from the job or editing bundle manifest. Existing jobs can still read `final.mp4`.
- **Breaking** for `run`, `analyze`, and `scan`. Use `--work-root` to create a job or catalog at its automatically named path. Use an existing work directory as the argument to `run` or `analyze`. This replaces their `--out` and `--workdir` flags. Scripts can read `workdir` or `catalog_dir` from `--json`.
- **Breaking** for `scan --in-place`. Use `--work-root` to store the catalog on the source drive, under `catalogs/<source_name>/`. Move a legacy `.reachreel/` catalog to that path before rescanning to preserve curation.

### Fixed

- Continue catalog scanning after transient VLM failures, keep catalog JSON output parseable, and preserve precise thumbnail timestamps and optional curation fields. Share theme fields with reranking, use one take per duplicate group before reranking when requested, and keep handoff outputs outside the source tree.
- Complete a partially narrated short action with its verified result when the default draft has room for both phases.
- Link posture review to a unique person box on the same source frame when the tracking and participant descriptions differ.
- Review apparent tool contact around the intersection of the named participant boxes. Keep the result unresolved when the local view leaves depth ambiguous.
- Keep horizontal occlusion projection available when a separately verified lower-body fragment is clipped by the bottom of the image.
- Protect observed-state witness frames in automatic cut suggestions before a script cites them.
- Require typed evidence for pickup, placement, and supported release in final scene descriptions.
- Refine same-subject frame returns with a continuous foreground track and preserve the later identity anchor through evidence export and cuts.
- Recheck native frames before a verified moving occlusion and require the same blocker to establish an earlier onset.
- Require independent placement evidence for narration that describes putting an object down. Keep static descriptions of supported objects available.
- Report rejected Ollama requests, including missing models, without retrying the same request.
- Protect fades from source-edge black trimming by checking native frames around the threshold crossing.
- Require a newly seeded short visibility track to preserve the previously verified subject's apparent shape, preventing flat supports from replacing a lost subject.
- Continue local blade review in uncovered intervals, including coarse candidate frames outside a confirmed pass in the same window.
- Protect tracking gaps and verified reappearance frames when suggesting stationary cuts at the start or end of a clip.
- Report exhausted visual reviews in `analyze --json` and the manifest. Preserve existing evidence, retry the unavailable review on reanalysis, and exclude affected windows from cut suggestions.
- Retry disconnected and truncated Ollama responses so a failed optional boundary review preserves evidence already confirmed in the shot.
- Batch nearby source-frame requests while preserving the exact seek results used as evidence.
- Export the first observed motion in a confirmed placement when its exact onset is unavailable.
- Use confirmed timed facts first when generated narration fails evidence review, preserving action citations.
- Give independently timed narration sentences their own evidence and playback placement, and flag compound lines with disjoint evidence in strict QA.
- Detect interior holds with light image noise while protecting small moving details and slow camera drift.
- Use the same noise-tolerant hold measurement at source-order edges and carry action protection across adjacent analysis windows.
- Place supported narration on the occurrence it cites, reproject the start after cuts, and report missed evidence windows in QA.
- Resolve rounded action and visibility witnesses against native frame timestamps before accepting cuts. Strict QA detects cited narration that an existing cut left without source evidence.
- Keep video and audio rendering when an edit disables every narration line and leaves an empty soft subtitle file.
- Apply cut-evidence checks to knife-use phrases with articleless objects and to more explicit chopping descriptions in scene analysis and narration.
- Keep source-order cut joins on the planned edit clock for variable-frame-rate footage and preserve gaps in the original audio.
- Use shorter supported scene facts when the narration budget is tight. Let edits with no fitting fact resume through strict QA, preserving digital silence when there is no other audio.
- Preserve narration about a return to view only when both visibility witnesses remain in one kept clip.
- Require verified occlusion and a later subject match before describing a return to view in scene facts or narration.
- Check camera-only displacement before using an untimed subject movement claim in the summary or narration.
- Recover supported placements that continue just after a rejected cut proposal, including exact-frame review of unresolved tracking.
- Analyze shots independently inside merged windows and require action witnesses to stay clear of detected hard cuts and dissolves.
- Review adjacent frames to suppress brief flashes and continuous pans without discarding isolated jump cuts or short inserts.
- Keep mixed audio and rendered video at the planned cut duration when loudness normalization shifts the final audio block's timestamp.
- Allow subtitle generation, rendering, and QA to finish when a cut disables every narration segment.
- Disable a cutting narration line when an edit removes all confirmed support for a matched claim, retaining the source ranges in cut previews.
- Review ordinary action boundaries against visible outcomes specific to the action, including ends of actions already underway.
- Corroborate local background motion across separate regions to recover subject tracks in scenes with mixed movement.
- Mark action intervals that cross a tracked subject's visibility gap for review and keep them out of the ordinary action list.
- Keep short visibility projections tied to comparable subject boxes when only a small fragment is visible.
- Reconcile scene descriptions and generated narration with verified visibility gaps, occlusion, and reappearance.
- Review the source frames after the last representative sample to verify when a fixed landmark reappears.
- Confirm cuts already underway in the first source frame and search for their later slice separation without inventing an entry timestamp.
- Preserve separately verified blade-clearance and slice-separation boundaries after confirming cut entry.
- Track the visible blade tip through weakened reflections and require fresh clearance evidence for each stroke.
- Separate successive knife passes within a scene and report their visible entry and withdrawal boundaries independently.
- Require camera-stabilized entry evidence on the same blade and workpiece before reporting a new cut in analysis or generated narration.
- Fall back to a complete, shorter observed fact when a scene summary exceeds the narration budget.
- Verify first-piece separation on adjacent source frames using the visible gap and movement relative to the workpiece.
- Reject cut links for blade withdrawal and for a tracked tool.
- Check generated narration against scene facts and reject revisions that exceed the estimated speaking budget of their linked scenes.
- Keep an explicit `--no-background-music` selection when applying edits or resuming the job.
- Route third-party model logs away from JSON output. When a selected-stage run renders and checks a video, report the movie path in `output`.
- Unified `ffmpeg` and `ffprobe` discovery (`ffmpeg_bin()` / `ffprobe_bin()`) to find Homebrew's keg-only `ffmpeg-full/bin` automatically, and added actionable fix hints and CJK-aligned columns to `reachreel doctor`.
- Let `reachreel check-video` resolve missing absolute manifest paths against a moved or renamed work directory. Let `script`, `voiceover`, and `subtitle` work with saved metadata when the original video has been moved.
- Accept global flags such as `--ui-language`, `--verbose`, `--cache-dir`, and `--no-cache` before or after subcommands, prefer local cached Hugging Face snapshots for offline runs, validate work directories in `licenses` and `check-video`, and remove the misleading speed-up log during `--review-script` estimation.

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
