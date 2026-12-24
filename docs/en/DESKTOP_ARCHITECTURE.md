**English** | [简体中文](../zh-CN/DESKTOP_ARCHITECTURE.md)

# Desktop and Multi-Frontend Architecture

Studio takes a local video from import to a checked MP4 in the browser. This document defines its interface, process boundaries and planned desktop distribution.

Related docs — [Capability runtime](CAPABILITY_RUNTIME.md) · [Roadmap](ROADMAP.md) · [User guide](USER_GUIDE.md#open-studio)

## 1. First video

Launch Studio once. An empty workspace opens the importer. Choose one local video, optionally change its content language and select script review. Start production with one primary action. Keep advanced controls in the existing editor. The result view distinguishes a playable render from a passed quality check.

### 1.1 Desktop workspace

Studio targets a local desktop browser. Portrait and landscape describe the footage. Two modes share the right-hand ReachReel AI panel. It collects the brief at import, shows progress and checks, and offers conversation during review and after production. Put confirmation, retry and file actions beside the current status. When an AI suggestion awaits review, show its actions and hide the competing production button.

- **AI Create** is the default. Show the preview and AI panel, then add narration cards when the script arrives. Keep media, project history, language and voice controls available on demand.

During visual analysis, the monitor follows the most recently started active scene and displays its existing keyframe. Selecting a different scene or opening the source pauses following. Back to live resumes tracking without changing playback position. Studio reconciles the running job with a fresh snapshot after an event gap, reconnect or a period without events.
- **Pro workspace** exposes media and fine-tuning tabs on the left. An open project has a central player and a lightweight timeline spanning the left and center below it. Both modes can send the selected line to AI.

Switch modes in place. Keep the current project, event stream, selected line, chat, proposal and draft forms. Pause playback and transfer the playhead between players once metadata is available. Store the mode and media layout separately in browser preferences. If storage is unavailable, keep changes for the current page. Switching projects isolates chats and discards unconfirmed proposals. Reloading clears chat.

During import or in AI Create, the layout selector positions the open media browser beside or below the monitor. Auto stacks these for landscape footage in narrower windows. Preview local files with object URLs and release them on replacement. Use authenticated project media URLs after import.

#### Right sidebar and tasks

Single, Batch, Library and Pro share the same sidebar. Initially ReachReel AI uses the available height above a task summary. Select Tasks to split the sidebar. Collapse a section by selecting its heading. Maximizing one section leaves the other heading accessible. Restore returns to the last split. Opening Tasks preserves playback, drafts, filters and the current project. Only Open navigates to a project.

Drag the left edge for width or the horizontal divider for height. Store the preferred width in pixels, clamped to the window, and store the split as a ratio. Persist only layout preferences. Fall back to page-local state when storage is unavailable. The sections scroll independently. While production runs, users can draft a request and send it once editing is available.

Batch results reuse `reel.internal.catalog_chat` for keywords and counts. Match analyzed jobs by filename, relative path or scene summary. Confirm selection, adjust manually and confirm production separately. Use Library for advanced filters, deduplication and compilation. Ignore late replies after switching batches. Model output cannot queue a run directly.

### 1.2 Folders and batches

The browser enumerates only the folder the user selects. Relative paths distinguish files within this tab. Each selected source becomes an independent project in the serial worker queue. Users can produce immediately or run the profile and scene analysis behind `analyze` for each video and stop before writing. Results show status, thumbnail, duration, scene count and summaries of the first few scenes. Search matches names, current relative paths and summaries locally. Changing the filter clears production selections.

Imports share the optional `batch` query parameter on `POST /api/jobs` (32 lowercase hexadecimal characters, grouping only, never a path). Set `analysis=1` for analysis only. Store `studio_import.batch_id` in each project's `manifest.json` and restore groups from work directories. Unsubmitted files and checkbox state stay in the tab. Send `{"stages":"after_analysis"}` to each selected project's `/stages` endpoint. Recompute pending stages and return 409 unless the first is `script`. Preserve the original review gate. This avoids reimport and keeps the videos independent.

#### Library and batch production

Select a thumbnail to preview it above the grid. Selection and reordering leave the preview open. Leaving the library, rescanning or changing index revisions stops playback and releases the video.

Batch creates one project per video. Library imports on confirmation and distinguishes equal filenames using numeric folder IDs assigned in the browser. Managed copies live in `.catalog-<id>/source/` under the workspace. `CatalogPipeline` writes `index/catalog.json` and thumbnails. `collection.json` records the display name, scan mode and latest job group. Older projects reopen from their own work directories. Rescanning reads imported copies. Choose the folder again to include changes on disk.

Both layouts share one conversation and controls. The local model receives the request, history, selection count, index state and controls. It can propose bounded choices. Chat and manual controls use `rank_candidates` and `continuous_takes` with theme, defect, rating, orientation, speech, people, duplicate and count filters. Select up to 500 clips at once. Automatic grouping recognizes continuous takes by capture times and shared subject. Unmatched clips produce individual outputs. An explicit compilation preserves the confirmed order. Duration previews sum clip lengths before frame alignment.

The isolated queue handles scanning and preparation. On confirmation the server recomputes groups and checks index revision, picks, settings and voice. Each output gets its own project. The worker verifies file and content identities before copying one clip or using `plan_assembly` and `assemble_sources`. Record provenance and the compilation time map before regular production. Reselect a failed group or continue its project. The original folder remains unchanged.

### 1.3 CLI and Studio coverage

The 42 executable commands include 28 public capabilities and 14 local commands. Group headings are excluded. Available means the common task can be completed in Studio. Partial coverage means Studio handles part of the task while advanced options or handoffs remain CLI-only. Use `reachreel COMMAND --help` for standalone operation and all supported options. See [Media catalog and selection](MEDIA_CATALOG_AND_SELECTION.md) for the catalog workflow.

| Command | CLI task | Studio | Scope |
|---|---|---|---|
| `scan` | Index a folder, measure defects and group duplicates. Use --basic to skip semantic analysis. | Partial | Library indexes managed copies with technical checks, duplicates and optional local semantics |
| `pick` | Filter a catalog by theme, quality, orientation, speech and duplicate groups | Partial | Theme, quality, orientation, speech, people, duplicate groups and limits by chat or hand. No reranking or file handoff |
| `batch-plan` | Preview the run workflow and join plan | Partial | Library previews groups, order, duration and count. The full CLI execution plan remains separate |
| `run` | Scan, select and optionally join clips automatically or manually before production | Partial | Separate outputs, automatic continuous takes or ordered compilation. Use CLI for silent edits and precise source ranges |
| `plan` | Preview make for a video, existing job or batch | Partial | Preview run and skip decisions for one file, checked batch items or saved projects. Use the CLI for external selection JSON. |
| `make` | Produce a video, resume a job or process a folder or selection JSON | Partial | Individual and queued videos, without selection JSON or CLI batch reports |
| `analyze` | Analyze one source or job by profile and scene, optionally suggest cuts | Partial | Pause after batch analysis or analyze a project separately with optional cache bypass. Includes probe and profiling. |
| `script` | Write or refresh narration from the analysis and brief | Partial | Rewrite with a brief, or edit individual lines in chat or by hand. |
| `voiceover` | Synthesize and place narration | Partial | Choose a local profile and speed, run voiceover separately and audition lines. |
| `subtitle` | Generate captions using speech alignment or segment timing | Partial | Run speech or segment timing and adjust cues, line length, margins and style. |
| `translate-subtitles` | Export a translated SRT | Available | Export one SRT or use YouTube captions for multiple languages and a selectable original track. |
| `mix` | Mix speech, ambient sound and music | Partial | Mix separately and adjust level, ducking, music fades and loudness. |
| `render` | Render with encoding, resolution and caption settings | Partial | Choose height, frame rate, quality and burned or selectable original captions. |
| `check-video` | Check a render and write the QA report | Partial | Run QA separately, optionally fail on warnings, and read current results and logs. |
| `status` | Inspect artifacts, stale stages and next steps | Partial | Project state, progress, checks and continuation |
| `suggest-cuts` | Suggest cuts without applying them | Partial | Request suggestions in chat or tools and inspect ranges and reasons. |
| `evidence` | Export evidence frames for scenes, proposed cuts or rendered cuts | Partial | Compare suggested cuts in video excerpts. Frame evidence bundles still require the CLI. |
| `edit` | Edit narration, voice, placement and ranges or accept cuts | Partial | Fine-tune lines, split manually and confirm selected suggestions. |
| `import` | Import scripts, captions, audio, cuts or timelines | Partial | Upload editing assets and preview changes |
| `undo` | Undo an edit or import with optional preview | Partial | Undo button |
| `voices` | List and audition built-in voices or save a sample | Partial | Voice picker and in-project audition |
| `voice-profile list` | List local voice profiles | Partial | Browse profiles in the voice library or during project voiceover. |
| `voice-profile create` | Clone authorized speech or design a voice from text | Partial | Create from authorized audio or a description with speed and pitch settings. |
| `voice-profile show` | Inspect a voice profile | Partial | Inspect properties and design instructions and play the local reference. |
| `voice-profile delete` | Delete a profile and its recording after confirmation | Partial | Type the name to confirm. The server rechecks the target. AI cannot delete profiles. |
| `export` | Export a bundle for external editing | Partial | Export in Fine-tune |
| `licenses` | Write a summary of music license metadata | Partial | Generate, read and download the project music credits. |
| `prepare-post` | Draft titles, description and cover still | Partial | Generate titles, description and cover locally. Edit and download without publishing. |
| `studio` | Start the local workspace with an optional job and browser | Launch | Launches the GUI |
| `doctor` | Diagnose local tools, models and speech settings | Partial | System shows required and optional checks, hints and retry. Overrides remain in the CLI |
| `config path` | Print the active configuration path | Available | Global settings shows the active file location. |
| `config list` | List effective configuration | Available | Browse machine settings with effective values and origins. |
| `config get` | Read a setting | Available | Search by label or key to view an effective value. |
| `config set` | Set a configuration value | Partial | Draft by chat or hand and review before saving. Paths, service addresses and environment values are read-only. |
| `config unset` | Remove a configuration key | Partial | Remove file overrides for editable fields. |
| `config init` | Create a starter configuration | Partial | Create a starter file only when missing. |
| `config edit` | Open configuration in an editor | Partial | Edit several settings together. On macOS open the bound file in a text editor. |
| `cache info` | Inspect cache path and usage | Partial | Show path, counts and size of recognized shared vision and speech files. |
| `cache clean` | Preview or confirm cache removal | Partial | Preview and confirm cleanup. Preserve other files and recheck the inventory on change. |
| `inspect list` | List registered capabilities and command paths | Partial | Search all public capabilities by command, ID, description or tag. |
| `inspect describe` | Show metadata and input schema | Partial | View descriptions, input and output schemas and examples. |
| `inspect validate` | Validate capability inputs | Available | Edit example JSON and run preflight on public commands. Review the checks and errors. |

### 1.4 Task navigation and coverage criteria

**The goal is to support every user task in the table.** The left rail selects the task. The top switch controls how to work. AI Create emphasizes preview, conversation and the next decision. Pro workspace exposes media, fine-tuning and the timeline with the same AI suggestions. Keep status and confirmation together in the active task without duplicating actions in a footer.

**Current switching behavior**

- Single and Batch keep separate selections, briefs, languages, voices and review preferences. Projects searches by filename, project ID or status. Voices and System open on demand and close back to the current task.
- Visit an importer and choose Back to project to resume playback at the previous position with manual drafts and chat intact. Resolve unsaved edits before switching to another project or submitting a new single video. Unsubmitted drafts, file references and selections live only in the current page. Reloading restores imported projects and past batches from work directories.

**Planned interactions and acceptance criteria**

| Task | Controls and expected result |
|---|---|
| Select footage (core available) | Index an authorized folder. Show thumbnails, quality, themes and duplicate groups. Ask for three distinct beach clips, replace individual picks, then choose three separate videos or one compilation. Preview order, cuts and output count before running. |
| Produce and revise | Select any eligible stage within a project. Show prerequisites, stale outputs, expected work and advanced options. Preview and apply cut suggestions, inspect evidence frames, import, undo, cancel and retry failures. |
| Manage voices and deliver | Preview, design, clone, inspect and confirm deletion of voices. Collect QA, editing packages, music rights, covers and post copy in delivery. Distinguish a local draft from external publication. |
| Configure and maintain | Separate project overrides and local defaults. Initialize, inspect, change, reset and open settings. Recheck dependencies, show cache usage and preview cleanup. Advanced tools list public capabilities, describe parameters and validate inputs. The desktop shell controls service lifetime and opening a selected project. |

AI and manual controls share an action preview. Resolve scope first (line, project, selection or entire batch), then display changes, destinations and output counts. Clarify ambiguous requests. Invalidate previews when the project, selection or source revision changes. Require explicit confirmation for batch writes, overwrites, deletion and cleanup. Scope conversations to a project or batch. Keep completed outputs after cancellation and retry only failures.

Fixed server routes validate allowed actions, managed resource IDs and typed inputs. The model cannot supply arbitrary commands, capability IDs or paths. Reuse registered capabilities, services and isolated workers. Check inputs, defaults, previews, output and recovery against the CLI and verify both layouts. An automated test compares public command paths to both translations of the table when commands change. It checks inventory only. Usability still requires workflow tests.

### 1.5 Text or image to video (planned)

Creators without footage can start from a brief or reference image. Review the storyboard, duration and aspect ratio, approve one sample shot, then decide whether to generate the rest. Retry and replace individual shots. Select and join generated and filmed assets together or produce a video without narration. For narrated work, feed approved footage through the existing pipeline from `probe` through QA.

Use an optional adapter in `engines/`, shot management in `pipeline/`, an explicitly registered `FeaturePlugin` and isolated workers. Chat proposes the plan. Show local requirements, availability and time estimates before generation. Disclose outgoing data and fees and obtain consent before using a remote provider. Track provenance, rights, reference identities, model and prompt versions, parameters and seed. Key caches by all result-changing inputs. Save new assets separately, preserve originals and keep credentials out of artifacts. Existing local workflows remain available without a generation provider.

<a id="studio-ui-rules"></a>

### 1.6 Layout and interaction rules

Apply this section to every new or redesigned Studio feature. Section 1.1 describes shipped behavior and §1.3 tracks coverage. Migrate existing dialogs as listed below. Changes to the workspace layout must update both translations of this section, relevant tests and acceptance evidence together.

#### Choose a location

Identify the user action and its target first. Give each action one primary home. AI, keyboard shortcuts and menus can reach the same action and must share parameters, previews, validation and confirmation.

| Region | Contents | Boundary |
|---|---|---|
| Top bar | Current project, return, AI Create or Pro mode, global actions | Keep individual stage actions inside the project |
| Left navigation | Workspace switching | Justify a new destination with an independent object, complete workflow and return path. A new command alone is insufficient |
| Left panel | Folders, media, projects, filters and adjustments to the selected object | Project edits affect only that project. Defaults belong in Settings |
| Center | Import, player, keyframes, batch results, media comparison and output inspection | Global task changes must preserve content, project and focus |
| Below content | Shot-specific storyboard, narration, captions and lightweight timeline | Collapse when empty. Do not duplicate global status or production actions here |
| Upper right | ReachReel AI, current target, conversation, proposed changes and confirmation | Show beginners one clear next step. Keep the same draft in Pro |
| Lower right | Global task summary, queue, progress, exceptions, cancellation and recovery | Refresh while collapsed. Only explicit project navigation changes the creative target |

**Example.** A Japanese caption export belongs in project delivery. Choose the language in caption settings, inspect captions in the center, propose the same plan in AI, monitor export in Tasks and download the result from delivery. For future image-to-video work, preview one shot per §1.5, confirm the set and reuse Tasks.

#### Actions and feedback

| Situation | Required behavior |
|---|---|
| Inspect, search, audition or expand | Respond in place. Preserve project data and playback in other projects. Do not start production |
| Reversible edits | Show a draft or diff with apply and undo or discard. Highlight one primary action per decision |
| Batch operations | Show selection count, scope, output count and destination. Distinguish separate outputs from compilation. Empty selection never means all. Allow changes before confirmation |
| Consequential actions | Explicitly confirm overwrite, deletion, cleanup, loss of unsaved edits, external transmission, charges and large runs. Show affected objects, recoverability and cost. Prefer inline confirmation. Block only if proceeding safely requires a decision first |
| Waiting and execution | Show queue state, stage and real counts. Omit percentages for unknown totals. Prevent duplicate submissions while keeping unrelated actions available. Show reconnection and reconcile by project, run and revision |
| Failure, interruption and completion | Keep errors at the action site with cause, retained work and next step. Retry only eligible failures. Success notices may be transient. Keep results reachable in their home. Distinguish rendered, QA passed and published |

Both AI and manual actions must identify the segment, current project, selection or entire batch. Clarify ambiguity. Reject stale confirmations and late replies when source, selection or revision changes. Enter sends chat, Shift+Enter inserts a newline and input method composition must finish before sending. Background completion must preserve focus, input and collapsed sections.

#### Sizing and accessibility

- Design for desktop windows. Portrait footage changes preview fitting only. Collapse secondary explanations, wrap toolbars and scroll sections independently to keep primary actions and input accessible.
- Default sidebar width is 30% of the window, capped at 460 px. Drag from 312 px to 46% of window width, capped at 660 px. AI starts maximized. The first split is 54 to 46. Resizing the split affects only sidebar height allocation. Maximizing retains the other heading. Restore the last ratio and double-click either divider to reset it.
- Reuse existing buttons, form controls, status colors and spacing. Give icon buttons localized names and hints. Pair status colors with text. Show keyboard focus, support arrow keys on dividers and return focus to the trigger after closing a menu or dialog. Associate errors with their inputs and keep DOM IDs unique.

#### Exceptions and acceptance

Allow `auth-modal` when authentication blocks access. Production tools and library previews are embedded. Voice profiles, cloning and design share a dedicated workspace. P2 moves `start-guide`, `doctor-dialog` and `system-dialog` into inline onboarding and Settings. Never stack dialogs. Justify any new blocking interaction in review and document dismissal and focus restoration.

Record ownership, AI and manual paths, confirmation conditions, recovery and results in the PR. Cover English and Chinese, AI and Pro, and applicable single and batch paths. Check long filenames, empty lists, running, failed and completed states at 1100×700 and 1440×900. During playback expand, resize, maximize and restore. Verify playhead, drafts, selection and keyboard focus. Explain omissions.

`tests/unit/test_studio_layout.py` checks static structure, duplicate IDs, sidebar controls and modal exceptions. `test_studio_progress.py` and `test_studio_creation.py` cover split and batch behavior. Verify dynamic dialogs, browser confirmations, visual occlusion and actual playback continuity in a browser.

## 2. Boundaries

Reuse the shipped HTML, CSS and JavaScript. Evaluate a gradual React + TypeScript + Vite migration as the project browser grows. The CLI continues to call capabilities directly. The future Tauri shell reuses the same UI and manages process lifetime, native file selection, notifications and installation.

## 3. Execution

`Browser → authenticated local HTTP → production plugin → JobRunner → python -m reachreel.capabilities.worker → stage plugins → Pipeline`

Use one serial queue per Studio process. Keep inference, synthesis and rendering in cancellable process groups. The browser follows SSE and reloads job details at completion. Closing a tab leaves the service running. Stopping the service stops its workers.

## 4. Project lifecycle

### 4.1 Storage

The work directory is authoritative. Studio creates a private directory under the configured workspace, stores a copy in `source/` and writes the standard `manifest.json` after probing. No second job database. Keep the source for subsequent edits and retries.

### 4.2 Recovery

An import appears in Studio after the runner accepts it. If preparation or queue admission fails, Studio removes the new import directory. Queued and running states come from the local runner, stage completion from artifacts and recent outcomes from `events.jsonl`. The project list shows a QA failure only while the report is current. Script review ends the first run after script generation. Continue explicitly using pending stages. A canceled or interrupted job retains its checkpoints. Restarting Studio does not automatically run work.

### 4.3 Stages and artifacts (following the existing definitions)

| Stage | Label | Artifact | Can be rerun alone |
|---|---|---|---|
| `probe` | Read video | `manifest.json` | ✅ |
| `profile` | Whole-video analysis | `profile.json` | Part of `analyze` |
| `vlm` | Scene detection + visual analysis | `scenes.json`, `vlm_cache.json` | ✅ |
| `script` | Write narration | `script.json` | ✅ |
| `tts` | Voiceover + timeline | `timeline.json`, `narration.wav` | ✅ |
| `subtitles` | Subtitles | `subtitles.srt`, `.ass` | ✅ |
| `mix` | Mix | `mix.wav` | ✅ |
| `render` | Render final cut | `<source_stem>_narrated.mp4` | ✅ |
| `qa` | Quality check | `qa.json` | ✅ |

Aliases follow `STAGE_ALIASES` (`analyze→profile + vlm`, `voiceover→tts`, `subtitle→subtitles`, `check-video→qa`).

---

## 5. Event protocol

### 5.1 Studio transport

Studio persists sequenced events in `{workdir}/events.jsonl`. The SSE endpoint `GET /api/jobs/{id}/events?since=<seq>` replays events after the larger valid cursor from `since` and `Last-Event-ID`, then streams live updates. Each rerun gets a new `run_id`. The client deduplicates by `seq` and shows counts for the active run and stage. Intermediate progress may be coalesced. Use `stage_end` and `job_end` for final decisions. Pass the job detail’s `event_stream_id` as `generation`. On an unsequenced `resync`, reload the job and its cursor. Use `active_run_id` to distinguish interleaved runs. The opaque generation token includes a bounded sample of the previously read tail to detect truncation followed by rapid regrowth.

A local idle Runner marks queue and start events with `active_run_id=null`. Other processes can append to the same file without exposing a local cancel action. Job details and heartbeats carry `active_stage` for recovery when a stage start cannot be recorded. Automatic refresh updates clean fields and preserves drafts. A successful save supersedes earlier reads. The player compares `final_revision` from file metadata to detect a new render at the same URL. Keep the current editor and stream until the next job loads. A segment draft stays with its original segment during timeline drags. Reconcile overlapping saves with a fresh read and keep later terminal refreshes.

The [capability runtime](CAPABILITY_RUNTIME.md#execution-governance) defines the shipped event types and worker protocol. Runner publishes stage boundaries. The worker reports counts through `core/progress.py` on a separate pipe. Encoding percentages come from the FFmpeg progress file.

### 5.2 Proposed desktop extensions

These examples illustrate possible additional fields and events for future clients. Current Studio integrations should follow §5.1.

```jsonc
// Job starts
{"seq":1,"t":1732269000.1,"type":"job_start","job":"20251122_1430_snow_ski","stages":["probe","vlm","script","tts","subtitles","mix","render","qa"]}

// Stage start/end
{"seq":2,"t":...,"type":"stage_start","stage":"vlm","label":"Scene detection + VLM visual analysis","total":18,"reused":0}
{"seq":9,"t":...,"type":"stage_end","stage":"vlm","ok":true,"elapsed":812.3,"reused":0}

// Progress (optional, within a stage)
{"seq":5,"t":...,"type":"progress","stage":"vlm","done":7,"total":18,"unit":"scenes"}
{"seq":6,"t":...,"type":"progress","stage":"render","done":0.42,"total":1.0,"unit":"segments"}

// Log (turn existing LOG.info calls into events while still writing to stderr)
// The contract is code + params; msg is the fallback rendering in the current process language (see LOCALIZATION.md §3.4)
{"seq":7,"t":...,"type":"log","level":"warning","stage":"mix","code":"bgm_not_found","params":{"dir":"inputs/bgm/"},"msg":"No BGM found in inputs/bgm/"}

// Artifact ready (the panel refreshes previews/buttons based on this)
{"seq":8,"t":...,"type":"artifact","stage":"script","name":"script.json","path":"...","meta":{"segments":12,"chars":418}}

// QA verdict
{"seq":20,"t":...,"type":"qa","status":"warn","warn":2,"fail":0,"items":[{"kind":"subtitle_overflow","at":37.2,"msg":"Subtitle overflow 12px"}]}

// Paused (waiting for human review)
{"seq":15,"t":...,"type":"paused","stage":"script","reason":"pause_after"}

// End
{"seq":21,"t":...,"type":"job_end","status":"done","output":"output/xxx/video_narrated.mp4","qa_status":"warn","elapsed":1934.5}
{"seq":21,"t":...,"type":"job_end","status":"failed","exit_code":1,"error":{"code":"llm_unreachable","params":{"url":"http://localhost:11434"},"message":"Cannot reach Ollama","hint":"Run `ollama serve`"}}
```

---

## 6. Local HTTP contract

Use same-origin requests and the session token. `GET /api/health` is public. Send `X-ReachReel-Token` on writes. The browser sends one raw file with a known length (1 byte to 8 GiB), using `POST /api/jobs?filename=Trip.mp4&language=en&review=1`. Encode the basename. Optional language is `zh` or `en`, omitted for configured defaults. Review defaults to `0`. Reject arbitrary paths, JSON options and capability identifiers. Stream into the project with bounded memory. Remove incomplete imports. Success returns 202 with `job_id`, `stages` and `events_url`.

Voice profiles use fixed `GET /api/voice-profiles` and `POST /api/voice-profiles` routes. The browser decodes authorized audio to mono 24 kHz 16-bit PCM. Studio accepts only 5–18 seconds and bounded parameters. The server provides a temporary WAV to the creation capability and disallows replacement. Video imports accept a profile name only in `X-ReachReel-Voice`. Resume resolves the library from the trusted data root.

## 7. Review and continuation

Use `GET /api/jobs`, `GET /api/jobs/{id}` and §5 events. Edit one line with `PATCH /api/jobs/{id}/segments/{seg_id}`. Send `{"stages":"pending"}` to `POST /api/jobs/{id}/stages` to continue from disk. The same job supports `POST` actions `cancel` and `reveal`. Play the current output at `GET /api/jobs/{id}/preview/final.mp4`.

In an empty workspace the first-video shortcut enables narration review before opening the file picker. It can be dismissed. Quick start remains available for single videos, batches, the library and setup checks.

Tasks refreshes the project list every four seconds while expanded, active or reconnecting, and every twenty seconds when collapsed and idle. Batch results share these snapshots. Current project events still arrive over SSE. Elapsed stage time, queue position and cancellation state come from the serial runner. Cards read at most the last 64 KiB of the journal for outcome, stage and stopping point. The model's `tasks` action only opens a filtered list. Users may cancel a specific run or confirm selected stopped projects by name and stopping point. Submit `stages=resume`, `run_id` and `revision` to each project's `/stages`. Check the run and revision, plan from disk and check the revision again before the first stage starts. Preserve analysis-only and narration review stops. Segment timing is optional. Missing sources, ambiguous records, standalone tools and finished projects are excluded from automatic retry. Tasks never replays commands, paths or model-provided arguments.

### 7.1 Conversational editing

The import request sends up to 500 characters of percent-encoded guidance in `X-ReachReel-Brief`. This maps to `video_context` and the existing `brief` setting. Chat is available while the project is idle, including before the first script. A tab keeps up to 24 messages for each of 12 recently left projects and sends six recent context entries. Switching projects drops unconfirmed edits. Clearing a chat affects only the open project. Reloading restores only disk projects.

A follow-up includes a `draft`. Validate the originals, bounds, editable line IDs and settings expectations before projecting draft values into the model input. Merge same-kind edits and compare against disk. Keep the proposal on questions and inference errors. Allow stepping back through up to five previous previews in this project. Discarding a proposal resets its model context.

Ask AI to edit inserts the selected line ID into the composer. The creator can refine the request before sending. Switching panels preserves manual drafts and chat. If a proposed change overlaps a manual draft, ask the creator to save the draft and request a fresh suggestion before applying.

The read-only suggestion capability reads enabled narration without replacement audio and editable controls from disk. It sends text and numbers only to the loopback Ollama writing model selected by trusted configuration. The service validates structured output. It accepts line IDs and text, bounded caption, audio and output values, or one predefined action for review. The preview lists actual differences and projected stages. The model cannot select paths, dispatch capabilities or start jobs.

On confirmation the narration writer compares originals under lock, takes one undo snapshot and writes atomically. Settings reuse the existing endpoint with `_expected`. A conflict requires a fresh read and suggestion. If the user chooses generation, the serial workers continue from the saved state.

Use `narration_status` to distinguish insufficient evidence from intentional silence. Identify projects without narration in the project and task center. Offer to rewrite through the existing `script` tool with its evidence checks or continue without narration.

### 7.2 Standalone production and delivery

Production tools and chat open the same left Produce panel in both layouts. The step selector leads to prerequisites, parameters and results. Fine adjustments switches to the relevant inspector tab. Opening or closing the panel preserves playback and chat. Switching projects clears old previews and ignores late submissions from the previous project. Text and numeric edits show a diff. The model can propose one action with a brief, speech speed, profile name, caption timing, analysis refresh or strict QA. After confirmation, `POST /api/jobs/{id}/tools` checks the project revision and bounded inputs. The runner checks the revision again before dispatch. Ordinary tools queue one action. YouTube captions queues a confirmed sequence of optional realignment, one translation per target, `selectable` rendering and QA. Accept up to eight target tags. The serial runner stops on failure. Completed SRTs remain downloadable while the source matches. No upload occurs. Analysis includes probing and profiling. Writing may refresh analysis. Continue still runs pending stages.

Cut suggestions live in `manifest.json` under `studio_cut_preview`. Comparison and application use saved IDs and a proposal revision. The server verifies the source, analysis, cuts and script and recomputes selected suggestions. Application reuses the edit and undo path. Comparison videos, covers and credits come from managed directories. Post preparation creates a local draft. Title and description edits affect only the downloaded text.

Text-based design uses `POST /api/voice-profiles/design` and an isolated worker with status and cancellation by task ID. The voice workspace retains AI and Tasks. Inspect profile properties, pin a reference and open a second profile for comparison. Starting one reference pauses the other. Leaving preserves form drafts and the underlying project. Set speed and pitch before saving a profile. For deletion, the user retypes the profile name. The server verifies the target revision and grants approval for that single deletion. The model has no delete action.

### 7.3 Settings, plans and inspection

Settings and tools is available in empty workspaces and both project layouts. The local model can open settings, models, cache, plans or inspection and draft one setting. System chat sends the request, panel, selected key and suggestible key names. Project chat retains the context in §7.1. Model replies cannot save, clear, download or execute inspected commands.

- Studio binds the configuration to the launch option or platform default. The form uses CLI types and choices and identifies value sources. Save checks the original revision and validates a candidate before atomic replacement. Paths, model service addresses and environment overrides are read-only. macOS users can explicitly open the bound file in a text editor. Saving from the panel and clearing caches require an idle queue.
- Local Ollama lists installed models and sizes. After separate user confirmation the serial worker can ask Ollama to download a model over the network. Selecting a default is separate. Speech and recognition identifiers are editable. Ollama does not manage their weights.
- Cleanup covers only recognized `vlm/*.json` and `tts/*.wav` names under the trusted shared root. Bind confirmation to the inventory revision. Exclude links and unrelated files. Preserve project caches.
- Receive new videos one at a time in temporary storage, check the container header and call `reel.job.plan`. Resolve existing projects by managed ID. Show stages to run or skip, models, cache and output parameters. The Library keeps its own grouping preview.
- Inspection reads public definitions, schemas and examples from the same registry. Map command names to `executor.validate` without exposing module execution or path selection. Translation uses a fixed stage and target language tag. Offer exports only while their source captions match.

## 8. Local engine abstraction

### 8.1 Current state and goal

Currently `mlx-audio` / `mlx-whisper` are Apple Silicon exclusive. But the code boundaries are already good:

- `vlm.py` calls the local Ollama HTTP interface. Keep protocol handling in the adapter.
- `tts.py:67` and `subtitles.py:297` both use **lazy imports inside functions**, so they are naturally replaceable.
- `misaki[zh]` (Chinese G2P) is pure Python and cross-platform → replacing TTS only requires replacing the vocoder inference backend.

### 8.2 Engine interfaces

Keep vision, text generation, speech synthesis and speech alignment behind distinct adapter interfaces. The desktop panel defaults to validated local presets and displays availability. For a future optional model connection, show where inference runs and what data may leave the device; an installed CLI is not necessarily an on-device model. [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md) owns the adapter contracts and provider pilot; the panel does not define a separate adapter API.

### 8.3 Engine matrix

| Capability | macOS arm64 | Windows / Linux candidates |
|---|---|---|
| VLM | Ollama `qwen3-vl` (current) | Local Ollama or llama.cpp |
| LLM | Ollama `qwen3` (current) | Local Ollama or llama.cpp |
| TTS | `kokoro-mlx` (current); `say` as a fallback | `kokoro-onnx` |
| ASR | `mlx-whisper` (current) | `faster-whisper` |

### 8.4 Configuration

Reuse the shipped settings and precedence in [Configuration](CONFIGURATION.md), including `ollama_url`, `vision_model`, `llm_model`, `tts_engine` and `subtitle_model`. Do not expose settings that the installed engine does not support. If a required engine is unavailable, show remediation instead of silently switching. Optional external inference requires explicit selection and approval of the input scope.

### 8.5 Cache keys

The pipeline owns cache identity, not the desktop panel. A provider change invalidates only affected stages and their dependents; include the selected engine, model, voice or prompt version where they affect outputs. Use the same cache rules as CLI jobs.

### 8.6 doctor output

System reads `ok`, `checks` and `paths` from `/api/doctor` in the language of the request. Show the report even when `ok=false`, prioritizing unmet requirements. Use `reachreel doctor --format json` in the CLI. Grouping checks by engine is a future display option.

---

## 9. Cross-platform verification

Verify UTF-8 process output, long and non-ASCII paths, packaged FFmpeg and FFprobe, consistent subtitle fonts, platform-specific inference dependencies and cancellation of process groups. Keep user configuration and media outside application resources. Test one full run on each supported platform before distribution.

## 10. Local access

Listen on loopback by default. Restrict previews to allowed artifacts. Resolve managed sources under the job directory. LAN access is outside this release.

## 11. Planned desktop distribution

| Layer | Choice |
|---|---|
| Shell | **Tauri** (v2): one frontend, artifacts `.dmg` / NSIS `.exe` / `.AppImage`; the shell is 10–20 MB |
| Python | python-build-standalone, dependencies installed into the interpreter's own `site-packages` (**do not ship a venv**; venvs contain absolute paths) |
| Dependencies | per-platform extras: MLX on mac, onnx + faster-whisper on Win/Linux |
| FFmpeg | bundled (libass required on all three platforms), `FFMPEG_FULL` points to `<resources>/bin/ffmpeg` |
| Fonts | bundled subsetted Chinese font (OFL) to guarantee consistent subtitle rendering on all three platforms |
| Updates | Early desktop builds use the release installer. An in-app updater is a later milestone, subject to the release and consent gates in [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md). Model and Ollama installation remain separate. |

Size targets (after removing torch): macOS arm64 **450–600 MB**, Windows x64 **550–700 MB**, Linux x64 **550–700 MB**.
Do not bundle CUDA; GPU users install `onnxruntime-gpu` themselves.

Signing: macOS uses Developer ID + `notarytool` (requires the `com.apple.security.cs.allow-jit` and `com.apple.security.cs.disable-library-validation` entitlements); Windows uses Authenticode; Linux publishes AppImage + checksum.
**No App Store** (GPL FFmpeg, external Ollama, runtime model downloads).

---

## 12. Rollout and acceptance

1. **P0 Studio.** Test an empty workspace, duplicate names, malformed media, interrupted upload, a complete single-video run, script review, cancellation, reconnect, retry and playback. Preserve CLI and existing editor behavior.
2. **P0 onboarding.** Guide missing model and dependency repairs. Test first-time use against [roadmap targets](ROADMAP.md).
3. **P1 desktop.** Validate signed macOS packaging and lifecycle before extending platform support. Extend folder selection, presets and the model manager later. Multi-track editing and remote service hosting are out of scope.
