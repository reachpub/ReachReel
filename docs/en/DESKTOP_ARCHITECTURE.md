**English** | [简体中文](../zh-CN/DESKTOP_ARCHITECTURE.md)

# Desktop and Multi-Frontend Architecture

Studio takes a local video from import to a checked MP4 in the browser. This document defines its interface, process boundaries and planned desktop distribution.

Related docs — [Capability runtime](CAPABILITY_RUNTIME.md) · [Roadmap](ROADMAP.md) · [User guide](USER_GUIDE.md#open-studio)

## 1. First video

After first-use setup, an empty workspace opens the creation composer. Choose one local video, optionally change its content language and select script review. Start production with one primary action. Keep advanced controls in the existing editor. The result view distinguishes a playable render from a passed quality check.

### 1.1 Desktop workspace

The desktop app and local browser use one creation form, one project conversation and one task list. Switching layouts leaves these controls and the event stream mounted. Show confirmation, retry and download beside the current result. Hide the competing production action while a suggestion awaits review.

- **AI Create** starts with a centered brief when idle. A pinned project takes precedence, then active work. Add one video to reveal a preview to the right of the brief, or add multiple videos or a folder to review a batch. Options reveals language, voice and script review. More reveals Batch, Library, Voices and system checks. During production, show the submitted brief, current step and controls in the conversation column. Expand narration for review or by request. The initial brief guides writing. A follow-up queued during production is sent after success.

During visual analysis, the monitor follows the most recently started active scene and displays its existing keyframe. Selecting a different scene or opening the source pauses following. Back to live resumes tracking without changing playback position. Studio reconciles the running job with a fresh snapshot after an event gap, reconnect or a period without events.
- **Editing workspace** exposes media, production and adjustment tabs on the left. An open project has a central player and a lightweight timeline spanning the left and center below it. Both modes can send the selected line to AI.

Switch modes in place. Keep the current project, event stream, selected line, chat, proposal and draft forms. Pause playback and transfer the playhead between players once metadata is available. Store the mode and media layout separately in browser preferences. If storage is unavailable, keep changes for the current page. Switching projects isolates chats and discards unconfirmed proposals. Reloading clears chat.

During import or in AI Create, the layout selector positions the open media browser beside or below the monitor. Auto stacks these for landscape footage in narrower windows. Preview local files with object URLs and release them on replacement. Use authenticated project media URLs after import.

The project media panel offers **Import video** for a new single-video draft and **Import edits** for the current project. Selecting a new video preserves the return path to the open project. The editing file picker uses a localized button and a separate filename row below the type selector. Changing the type or project clears the previous file and validation result. Preview lists pending stages without saving edits.

User preferences in Settings controls the interface language. The browser stores that preference and uses the server default on first use. Content and caption languages belong to their respective project controls.

#### Right sidebar and tasks

In AI Create, keep Tasks closed until the creator opens it or requests recovery. The navigation indicator reflects background activity. Tasks shares the conversation column without replacing the composer. The editing workspace keeps the resizable right sidebar with AI and Tasks. The library, voice and settings workspaces in AI mode use a separate sidebar state. A maximized task list in the editor cannot hide the creation conversation. Only opening a project changes the target.

Drag the left edge for width or the horizontal divider for height. Store the preferred width in pixels, clamped to the window, and store the split as a ratio. Persist only layout preferences. Fall back to page-local state when storage is unavailable. The sections scroll independently. While production runs, users can draft a request and send it once editing is available.

Batch results reuse `reel.internal.catalog_chat` for keywords and counts. Match analyzed jobs by filename, relative path or scene summary. Confirm selection, adjust manually and confirm production separately. Use Library for advanced filters, deduplication and compilation. Ignore late replies after switching batches. Model output cannot queue a run directly.

#### P0 browser acceptance

**Acceptance beyond ten minutes.** Chrome imported two complete public-domain 640×480 films into Studio. Ollama used `reachreel-qwen3-vl:8b-32k` for vision and `qwen3.5:9b` for writing, with macOS `say` for voiceover. The initial detailed analysis was stopped for runtime. Fresh projects restarted at import with overview enabled, at most 16 windows and shared caching disabled. Each overview project ran in Studio from import through QA. After correcting opening, credit and identity selection, rerun writing through QA via the Studio stage endpoint on saved analysis with unchanged briefs. The table covers those reruns. Rewrite acceptance counts only submitted changes, excluding unchanged lines.

| Footage | Requested | Retained | Rewrites accepted | Seconds narrated | QA pass/warn/fail |
|---|---|---|---|---|---|
| [Electromagnetism](https://archive.org/details/electromagnetism), 626.5 s | 10 | 10 | 5/10 | 57.8 | 19/1/0 |
| [Street parade](https://archive.org/details/cornwall_ny_celebration), 901.5 s | 12 | 12 | 5/8 | 55.0 | 19/1/0 |

The longest gaps between spoken passages were 98.2 s and 135.7 s respectively. Each output had one black-frame warning. The same checks on the originals identified three and two corresponding black intervals respectively. Both runs produced intermittent commentary. The lesson initially matched an absence of apparatus as its opening and later introduced the topic instead. A spot check of the English title card in window 13 found imprecise wording about the voltage and winding ratios. Review technical claims against the source frames. Technical checks cannot measure teaching accuracy or story continuity. Coverage of 20–30 minute originals remains open. The lesson finished before the final posture rule. In a separate documentary draft check, polishing added unsupported parking and seating descriptions. Block new states while allowing omission of incidental poses and lower the editorial pass threshold. The documentary was rerun with these changes. Settings chat previewed the change before confirmation and manual controls restored overview.

**Longer video conversations.** Chrome imported two complete 1080p videos into isolated projects. Local Ollama used `reachreel-qwen3-vl:8b-32k` for vision and `qwen3.5:9b` for writing and chat. Speech used macOS `say`. Both initial imports ran through QA. The following reruns reused visual analysis and regenerated the scripts after selection changes.

| Footage | Brief and result | Conversation check |
|---|---|---|
| Travel, 200.4 s, 11 scenes | Six passages in travel order, all six retained | Confirmed production from saved narration through QA with one submission |
| Pendulum, 158.9 s, eight scenes | Introduce the apparatus and end with the formula without inventing findings, five passages retained | Enabled automatic edits, supplied the first line and changed caption size from 48 to 56 in one save and one submission |

Each conversation submitted one job for voiceover, captions, mix, render and QA. Both final videos passed 20 technical checks with H.264 video, AAC audio, nonempty sidecar SRT and non-silent narration. The first travel run had a loudness warning that did not recur on the final run.

All five experimental paraphrases failed evidence review and reverted to cited observations. A cup still distracted from the experiment and the procedure remained unclear. Passage counts measure coverage only.

**Cross-genre checks.** Chrome imported the original files without caching or a brief, using local Ollama `qwen3-vl:8b-instruct`, `qwen3.5:9b` and macOS `say`. A first-pass success means the initial model result passed evidence and timing checks without compression, substitution or recovery.

| Footage | First run | After changes |
|---|---|---|
| Niagara, 17 s | Direct observation of water on the first pass | Narration, captions, MP4 and 20 checks passed |
| Welding, 18.4 s | Invalid scene IDs, rendered after recovery | Fresh import selected welding a metal frame on the first pass, 20 checks passed |
| Pendulum, 17 s | Over budget, rejected after compression, no narration and two warnings, failed acceptance | Fresh import selected the pendulum formula and calculations on the first pass, 20 checks passed |

All three final outputs had non-silent narration, nonempty SRT, H.264 video and AAC audio. Each selected one existing observation. Technical checks do not assess longer storytelling or spoken style. A separate writing-only comparison held the original scene evidence, models and briefs from the three historical Niagara runs below fixed. Both blank runs passed directly. The guided run still needed recovery. First-pass results changed from 0/3 to 2/3.

With automatic edits enabled, two consecutive subtitle changes from 48 to 56 to 60 saved and rendered automatically. In a browser connected to the packaged service, dropping the first suggestion request produced two suggestion requests, one save and one job submission. The new size of 52 passed QA.

**Earlier single-clip baseline**

Two Chrome runs used the same 17-second Niagara clip with local Ollama `qwen3-vl:8b-instruct` and `qwen3.5:9b`. Both the blank and single-sentence briefs failed first-draft evidence review. Automatic observation selection recovered both with narration, captions and MP4 output. Each passed 20 QA checks. A queued subtitle request survived a layout switch. Follow-up chat refined the proposed size from 56 to 60 before confirmation and rendering, starting at 48.

A third blank run used the new macOS bundle service and default writer `qwen3:30b-instruct`. It also recovered after evidence review and passed 20 QA checks. All three used macOS `say` with caching disabled. Captions were nonempty and narration audio was non-silent. A single clip cannot establish success rates across genres.

Previously, with the packaged local service, Chrome at 1440×900 processed a 17-second Niagara clip. During analysis the frame and counts advanced. The initial narration failed evidence review. A creator supplied a line, requested a replacement in chat, switched layouts and confirmed the suggestion. The next run started with voiceover and passed all 20 QA checks. A separate subtitle-size suggestion, typed follow-up, manual line draft and playhead survived switching. Chrome and WebKit at 1100×700 covered language switching, folder selection, Library and the editor with a saved maximized task panel. These browser checks leave clean-machine and native-window acceptance open.

### 1.2 Folders and batches

The browser enumerates only the folder the user selects. Relative paths distinguish files within this tab. Each selected source becomes an independent project in the serial worker queue. Users can produce immediately or run the profile and scene analysis behind `analyze` for each video and stop before writing. Results show status, thumbnail, duration, scene count and summaries of the first few scenes. Search matches names, current relative paths and summaries locally. Changing the filter clears production selections.

Imports share the optional `batch` query parameter on `POST /api/jobs` (32 lowercase hexadecimal characters, grouping only, never a path). Set `analysis=1` for analysis only. Store `studio_import.batch_id` in each project's `manifest.json` and restore groups from work directories. Unsubmitted files and checkbox state stay in the tab. Send `{"stages":"after_analysis"}` to each selected project's `/stages` endpoint. Recompute pending stages and return 409 unless the first is `script`. Preserve the original review gate. This avoids reimport and keeps the videos independent.

#### Library and batch production

Select a thumbnail to preview it above the grid. Selection and reordering leave the preview open. Leaving the library, rescanning or changing index revisions stops playback and releases the video.

Batch creates one project per video. Library imports on confirmation and distinguishes equal filenames using numeric folder IDs assigned in the browser. Managed copies live in `.catalog-<id>/source/` under the workspace. `CatalogPipeline` writes `index/catalog.json` and thumbnails. `collection.json` records the display name, scan mode and latest job group. Older projects reopen from their own work directories. Rescanning reads imported copies. Choose the folder again to include changes on disk.

Both layouts share one conversation and controls. The local model receives the request, history, selection count, index state and controls. It can propose bounded choices. Chat and manual controls use `rank_candidates` and `continuous_takes` with theme, defect, rating, orientation, speech, people, duplicate and count filters. Select up to 500 clips at once. Automatic grouping recognizes continuous takes by capture times and shared subject. Unmatched clips produce individual outputs. An explicit compilation preserves the confirmed order. Duration previews sum clip lengths before frame alignment.

A regular scan or reopening a library requests an empty selection with the full index. Only explicit smart selection or a chat pick request ranks candidates. The preview reports the count after filtering and deduplication, before the limit, and gives reasons by clip ID. A manual selection uses the index revision and ordered IDs. Preview controls set bounds from the playhead. Replacing a similar take preserves its position.

The bottom strip in Library holds an ordered list of source ranges. Manual and AI picks share the same editor. Click a thumbnail to preview, drag to reorder, or drag an edge to trim. Use the nearest indexed frame when the range has no thumbnail. Removing a middle section keeps both sides and selects ordered compilation. Undo restores up to 40 edits in this page, including a new selection. Changing the index clears the draft.

The catalog plan identifies a range by its source index and optional zero-based position in the ordered selection. Repeated source IDs require explicit, disjoint ranges. The server validates every endpoint and binds the ordered ranges to the confirmation. Group previews use positions and per-clip durations. The queue remaps positions within each job and saves the ranges for retry. The manifest records the actual frame-aligned sequence.

In the editing workspace, **Video clips** shows the retained footage. **Analysis** shows the model's sampling windows for seeking. A long continuous shot can span several windows. Fit and zoom change only the display scale. The analysis window limit does not introduce cuts.

The isolated queue handles scanning and preparation. On confirmation the server recomputes groups and checks index revision, picks, settings and voice. Each output gets its own project. The worker verifies file and content identities before copying one clip or using `plan_assembly` and `assemble_sources`. Record provenance and the compilation time map before regular production. Reselect a failed group or continue its project. The original folder remains unchanged.

The browser reads selection JSON and matches each video fingerprint and source range uniquely against the current index. External paths are ignored. The server checks the index, selections, source times, order and edit-only choice before dispatch. An edit-only job stops after assembly and exposes the compilation through the source download route. Users can continue with narration.

### 1.3 CLI and Studio coverage

The 42 executable commands include 28 public capabilities and 14 local commands. Group headings are excluded. Available means the common task can be completed in Studio. Partial coverage means Studio handles part of the task while advanced options or handoffs remain CLI-only. Use `reachreel COMMAND --help` for standalone operation and all supported options. See [Media catalog and selection](MEDIA_CATALOG_AND_SELECTION.md) for the catalog workflow.

| Command | CLI task | Studio | Scope |
|---|---|---|---|
| `scan` | Index a folder, measure defects and group duplicates. Use --basic to skip semantic analysis. | Partial | Library indexes managed copies with technical checks, duplicates and optional local semantics |
| `pick` | Filter a catalog by theme, quality, orientation, speech and duplicate groups | Partial | Theme, quality, orientation, speech, people, duplicate groups and limits by chat or hand. No reranking or file handoff |
| `batch-plan` | Preview the run workflow and join plan | Partial | Library previews groups, order, duration and count. The full CLI execution plan remains separate |
| `run` | Scan, select and optionally join clips automatically or manually before production | Partial | Separate outputs, automatic continuous takes or ordered compilation. Set source ranges and join with original audio only |
| `plan` | Preview make for a video, existing job or batch | Partial | Preview run and skip decisions for one file, checked batch items or saved projects. Library imports selection JSON matching the current footage. |
| `make` | Produce a video, resume a job or process a folder or selection JSON | Partial | Individual and queued videos, with matching selection JSON in Library. CLI batch reports remain separate |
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
| `evidence` | Export evidence frames for scenes, proposed cuts or rendered cuts | Partial | Compare suggested cuts in video excerpts. Download source scene evidence images and an index as a ZIP. Rendered cut evidence uses the CLI. |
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

**The goal is to support every user task in the table.** The left rail selects the task. The top switch controls how to work. AI Create starts with the conversation and reveals the preview when media is available. Editing workspace exposes media, fine-tuning and the timeline with the same AI suggestions. Keep status and confirmation together in the active task without duplicating actions in a footer.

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
| Conversation in AI Create or upper right in the editor | Brief, current target, progress, chat, proposed changes and confirmation | Start with the composer. Reveal controls in context and preserve drafts across modes |
| Below conversation on request or lower right in the editor | Task queue, exceptions, cancellation and recovery | Refresh in the background. Keep the active conversation visible in AI Create |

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
- In the editing workspace, default sidebar width is 30% of the window, capped at 460 px. Drag from 312 px to 46% of window width, capped at 660 px. AI starts maximized. The first split is 54 to 46. Resizing the split affects only sidebar height allocation. Maximizing retains the other heading. Restore the last ratio and double-click either divider to reset it. Use a 4 px radius for workspace panels. The vertical divider occupies 1 px with a wider pointer target.
- Reuse existing buttons, form controls, status colors and spacing. Give icon buttons localized names and hints. Pair status colors with text. Show keyboard focus, support arrow keys on dividers and return focus to the trigger after closing a menu or dialog. Associate errors with their inputs and keep DOM IDs unique.

#### Exceptions and acceptance

Allow `auth-modal` when authentication blocks access. Production tools and library previews are embedded. Voice profiles, cloning and design share a dedicated workspace. Settings and Tools has its own workspace with scoped chat and operation status in the right sidebar. P2 still moves `start-guide` and `doctor-dialog`. Never stack dialogs. Justify any new blocking interaction in review and document dismissal and focus restoration.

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

Voice profiles use fixed `GET /api/voice-profiles` and `POST /api/voice-profiles` routes. The browser captures or decodes authorized audio to mono 24 kHz 16-bit PCM (including in-app microphone recording with local-only `WKWebView` permission on macOS). Studio accepts only 5–18 seconds and bounded parameters. The server provides a temporary WAV to the creation capability and disallows replacement. `GET /api/voices` returns available built-in voices together with the active default voice; `POST /api/voices/default` persists a default built-in voice or profile via governed config updates, and `POST /api/voices/preview` returns cached `audio/wav` auditions for built-in voices, saved profiles, or unsaved clone drafts. Video imports accept a profile name in `X-ReachReel-Voice`, a built-in voice (`<engine>:<voice>`) in `X-ReachReel-Builtin-Voice`, and an optional style preset in `X-ReachReel-Style`. Resume resolves the library from the trusted data root.

## 7. Review and continuation

Use `GET /api/jobs`, `GET /api/jobs/{id}` and §5 events. Edit one line with `PATCH /api/jobs/{id}/segments/{seg_id}`. Send `{"stages":"pending"}` to `POST /api/jobs/{id}/stages` to continue from disk. The same job supports `POST` actions `cancel` and `reveal`. Play the current output at `GET /api/jobs/{id}/preview/final.mp4`.

In an empty workspace the first-video shortcut enables narration review before opening the file picker. It can be dismissed. Quick start remains available for single videos, batches, the library and setup checks.

Tasks refreshes the project list every four seconds while expanded, active or reconnecting, and every twenty seconds when collapsed and idle. Batch results share these snapshots. Current project events still arrive over SSE. Elapsed stage time, queue position and cancellation state come from the serial runner. Cards read at most the last 64 KiB of the journal for outcome, stage and stopping point. The model's `tasks` action only opens a filtered list. Users may cancel a specific run or confirm selected stopped projects by name and stopping point. Submit `stages=resume`, `run_id` and `revision` to each project's `/stages`. Check the run and revision, plan from disk and check the revision again before the first stage starts. Preserve analysis-only and narration review stops. Segment timing is optional. Missing sources, ambiguous records, standalone tools and finished projects are excluded from automatic retry. Tasks never replays commands, paths or model-provided arguments.

### 7.1 Conversational editing

The brief is optional. Writing and project chat use the configured Ollama text model. Local Qwen3.5 text requests use `/api/chat` with `think=false`. Short local Qwen3.5 and `qwen3:30b-instruct` text calls use the native endpoint with `num_ctx` set to 16,384 only when the UTF-8 byte count, reply budget and template allowance fit. Longer inputs are preserved. Other models keep the compatible endpoint. When a contextual draft is empty, exceeds timing or fails evidence review, the model can select one of up to 64 observations. Accept only an existing ID and recheck evidence and timing. Respect silence, missing evidence and explicit skips.

Project chat includes the original brief, recent context and pending proposal. Retry transient transport errors within a fixed limit. Retry malformed JSON or a missing reply, lines or settings field once with a larger output budget. Creators can queue one follow-up during production. Send only after refreshed state confirms success for the same project and run. Withdrawal or failure keeps the text. Leaving the project or reloading ends the queue. Changes require confirmation by default. If the browser loses its connection to Studio, retry a read-only suggestion once for the same idle project and revision. Never replay a save or render request automatically.

After a render with no pending stages, the creator can opt into automatic edits for this project. A single request can combine specific narration edits with numeric caption and audio settings. Check the revision and unsaved manual work, use the existing save and conflict checks, record the before and after values, then run pending stages. Keep previews for outstanding proposals and manual drafts. Tools still require confirmation. Switching projects, clearing chat, reloading, a failed save or failed production turns off automatic edits.

The import request sends up to 500 characters of percent-encoded guidance in `X-ReachReel-Brief`. This maps to `video_context` and the existing `brief` setting. Chat is available while the project is idle, including before the first script. A tab keeps up to 24 messages for each of 12 recently left projects and sends six recent context entries. Switching projects drops unconfirmed edits. Clearing a chat affects only the open project. Reloading restores only disk projects.

A follow-up includes a `draft`. Validate the originals, bounds, editable line IDs and settings expectations before projecting draft values into the model input. Carry both narration and setting changes across turns and compare against disk. Keep the proposal on questions and inference errors. Allow stepping back through up to five previous previews in this project. Discarding a proposal resets its model context.

Ask AI to edit inserts the selected line ID into the composer. The creator can refine the request before sending. Switching panels preserves manual drafts and chat. If a proposed change overlaps a manual draft, ask the creator to save the draft and request a fresh suggestion before applying.

The read-only suggestion capability reads enabled narration without replacement audio and editable controls from disk. It sends text and numbers only to the loopback Ollama writing model selected by trusted configuration. The service validates structured output. It accepts line IDs and text, bounded caption, audio and output values, or one predefined action for review. The preview lists actual differences and projected stages. The model cannot select paths, dispatch capabilities or start jobs.

A `combined` proposal retains original lines and expected settings. Under one project lock, check editable IDs, original wording, bounds, fixed configuration and saved values. One snapshot covers both changes. Script and manifest writes are individually atomic. A manifest write error restores the script. The two files do not share an atomic transaction. Undo checks for intervening changes to the relevant settings. Settings alone still use the existing endpoint with `_expected`.

For a request to rebuild through final output from the saved script, `produce` accepts only voiceover, subtitles, mix, subtitles plus mix, or render as starting points. Accept a full list from the model only when it exactly matches a built-in sequence. Reclassify a rebuild containing narration edits once and reject persistent contradictions. The server recomputes dependencies, checks the project revision and queues the serial stages through QA. Stop if analysis or a new script is needed. Tool options, translation, publishing preparation, exports and destructive operations remain outside automatic execution. Preview steps by default. Run directly only with project opt-in and no pending manual edits. See [long-form narration](VIDEO_ANALYSIS_AND_CUTTING.md#long-form-narration).

Use `narration_status` to distinguish insufficient evidence from intentional silence. Identify projects without narration in the project and task center. Offer to rewrite through the existing `script` tool with its evidence checks or continue without narration.

### 7.2 Standalone production and delivery

Production tools and chat open the same left Produce panel in both layouts. The step selector leads to prerequisites, parameters and results. Adjust switches to the relevant inspector tab. Opening or closing the panel preserves playback and chat. Switching projects clears old previews and ignores late submissions from the previous project. Text and numeric edits show a diff. The model can propose one action with a brief, speech speed, profile name, caption timing, analysis refresh or strict QA. After confirmation, `POST /api/jobs/{id}/tools` checks the project revision and bounded inputs. The runner checks the revision again before dispatch. Ordinary tools queue one action. YouTube captions queues a confirmed sequence of optional realignment, one translation per target, `selectable` rendering and QA. Accept up to eight target tags. The serial runner stops on failure. Completed SRTs remain downloadable while the source matches. No upload occurs. Analysis includes probing and profiling. Writing may refresh analysis. Continue still runs pending stages.

Cut suggestions live in `manifest.json` under `studio_cut_preview`. Comparison and application use saved IDs and a proposal revision. The server verifies the source, analysis, cuts and script and recomputes selected suggestions. Application reuses the edit and undo path. Comparison videos, covers and credits come from managed directories. Post preparation creates a local draft. Title and description edits affect only the downloaded text.

Scene evidence uses reel.job.evidence for a source scene. Downloads package the matching index and listed JPEGs only when the source and analysis revisions still match.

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

## 11. macOS desktop distribution

The local test build targets Apple Silicon and macOS 14 or later. The native AppKit and WebKit host lives in `desktop/macos/` because the Python server cannot own macOS window, file picker, download and application lifecycle events. It displays the shared Studio frontend. Windows and Linux packaging remain planned.

### 11.1 Installation and lifecycle

Build with a standalone CPython 3.12, uv, the macOS command-line tools and Homebrew ffmpeg-full. Run `python scripts/build_macos.py --output /path/to/new/build` from the repository. Use `--offline` when the wheel build requirements and locked dependencies are cached. The script creates a fresh application, installs the wheel and locked dependencies in its own interpreter, relocates the FFmpeg and FFprobe libraries and checks libass. It builds the app icon from the repository logo and produces a drag-to-install DMG with an Applications shortcut. The local test build uses ad hoc signing. Verify the app and disk image before copying.

The host and its stage workers disable Python bytecode writes with `-B`. Verify the application signature again after processing a video. The host starts `reachreel.server.desktop` with an ephemeral loopback port. A private pipe carries the port and token to the native window. The token stays out of the command line and token file. The web view accepts only the local origin. Native panels handle file choice, confirmation and downloads. On quit or parent pipe closure the service closes its queue, terminates active worker groups and releases the runtime. Projects and settings follow the standard user paths. An isolated test may set `REACHREEL_DESKTOP_CONFIG` at launch.

### 11.2 First use

The macOS application menu opens Settings with Command-comma. Help opens the same guide as the Studio toolbar. Both preserve the current project.

The desktop host remembers the interface language and first-use dismissal. Language priority is the user preference, explicitly configured language, system language and English. An empty workspace shows setup on first use. The **Setup** button reopens it. The authenticated setup request checks the video tools, local Ollama service and exact model tags. The host opens the installed Ollama app or its official macOS download page. Missing model downloads require confirmation and use the existing serial queue. The optional light profile uses `qwen3-vl:4b-instruct` and `qwen3.5:9b`. The user can switch to the system voice through the versioned configuration save.

For a new single video, the desktop defaults to segment-timed captions and no background music. The offline compilation path uses a basic scan, ordered selection and original sound. If the model leaves the narration empty, the user can write a line in Studio. Saving it uses the existing script import and undo history. Continuing production reruns pending stages.

### 11.3 Release boundary

The local DMG is for development and acceptance. Distribution requires a Developer ID Application identity, hardened runtime verification, notarization, stapling, a clean-machine check and a review of redistribution terms for bundled dependencies. The current package includes the locked Python dependencies, including torch, and uses macOS system fonts. A separate Ollama installation and model downloads may be needed. Future updates follow [Extensions and distribution](EXTENSIONS_AND_DISTRIBUTION.md).

---

## 12. Rollout and acceptance

1. **P0 Studio.** Test an empty workspace, duplicate names, malformed media, interrupted upload, a complete single-video run, script review, cancellation, reconnect, retry and playback. Preserve CLI and existing editor behavior.
2. **P0 onboarding.** Guide missing model and dependency repairs. Test first-time use against [roadmap targets](ROADMAP.md).
3. **P1 desktop.** Validate the signed and notarized macOS release on a clean Mac before expanding platform support.
