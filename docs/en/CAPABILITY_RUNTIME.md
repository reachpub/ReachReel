**English** | [简体中文](../zh-CN/CAPABILITY_RUNTIME.md)

# Capability runtime

This design specifies an incremental migration to Python `apcore` as ReachReel's capability runtime and `apcore-surfaces[cli]` as the default CLI adapter at cutover. It covers the delivery contract, component boundaries, compatibility tests, migration and rollback. It is a proposed design, not a description of installed behavior.

Related docs: [Development](DEVELOPMENT.md), [Desktop and multi-frontend architecture](DESKTOP_ARCHITECTURE.md), [Video analysis and cutting](VIDEO_ANALYSIS_AND_CUTTING.md), [Roadmap](ROADMAP.md).

## 1. Scope and delivery contract

The first release must still help a creator take their own footage through local analysis, narration review, revision and delivery. The architectural change is that CLI and Studio invoke the same typed application operations. It is not a rewrite of media processing. Desktop remains the production environment; a mobile client or remote Studio is not a prerequisite.

| ID | Requirement | Acceptance test | Gate |
|---|---|---|---|
| R1 | Register each migrated operation once in Python `apcore`; use `apcore-surfaces[cli]` for ordinary public commands. | The installed `reachreel status <workdir>` invokes its registered capability once; a direct call with the same input returns the same report. No reflection on `argparse` or parse-and-forward argv in the final path. | M1, M5 |
| R2 | Preserve the existing CLI, including both `reachreel` and `python -m reachreel`, and the current Studio HTTP and event contracts. | Parity tests match argv acceptance, human/JSON output, exit codes, and Studio API payloads. Both language catalogs still work. | M1–M5 |
| R3 | Preserve work directories, single-writer behavior, evidence revisions, and stage reuse. | Reopen a pre-migration job without migration or unnecessary model work. Edit narration, resume, and verify that analysis is not rerun. Reject a stale approved cut exactly as before. | M2–M5 |
| R4 | Preserve the difference between preflight and a ReachReel business preview. | Preview probes and reports the same plan or edit diff, does not call models or write project/config/cache state, and keeps failure and exit behavior. Invalid input never becomes a successful empty preview. | M3 |
| R5 | Preserve local execution and consent. No new default network listener, outbound request, privileged tool exposure, or background downloader. | A prepared supported Mac completes the smoke test with network access disabled. Existing path confirmations and Studio authorization are tested; denial causes no side effect. | M0–M5 |
| R6 | Keep Studio queue, progress, cancellation and failure isolation during migration. | A queued cancellation starts no worker; an active cancellation stops the stage worker and owned children; after restart, completed artifacts remain reusable and interrupted output is not marked current. | M4 |
| R7 | Ship the integrated CLI from normal release artifacts. | A clean macOS environment installs the wheel and its dependencies without sibling checkouts or editable installs. CLI help and the smoke workflow work through the installed entry points. | M0, M5 |

**Non-goals:** TypeScript/Bun or Python sidecar redesign, plugin discovery, a new job database, a new manifest or cache format, new evidence rules, stock or generated media, feature-length movie workflows, new providers, NLE formats, auto-publishing, LAN exposure, and enabling MCP/A2A. Future workflows may reuse application operations but do not need speculative fields or registries now. The change is internal to the local application; it does not add a network API or change a client-facing transport contract.

The follow-on [extensions and distribution design](EXTENSIONS_AND_DISTRIBUTION.md) defines package trust, updates and provider/analyzer extension points. Its validation work can proceed alongside M0–M5; it does not make a downloader or external code loader a cutover prerequisite.

## 2. Architecture and component ownership

```text
Human / automation CLI             Studio HTTP + serial JobRunner
apcore_surfaces.cli + host glue    existing routes + isolated worker
                 \                    /
               Python apcore registry + executor
                 typed capability adapters
                            |
                Pipeline and application operations
                            |
         generation/ engines/ media/ domain/ -> core/
                   workdir + artifacts on disk
```

One composition factory builds a registry and executor **per process** from an explicit list of built-in capabilities. CLI and Studio worker share the factory, not a cross-process singleton. Registration and `--help` must not load models, create files, or scan for third-party modules. Expose only intended CLI aliases; in embedded mode keep the generic `apcli` group disabled. If an operation exists only for Studio or support tooling, do not publish it just because it is registered.

Use a small ReachReel Click root with the public `apcore_surfaces.cli.build_module_command` to generate standard commands from registry descriptors and dispatch through the shared executor. Attach only an explicit alias allowlist. Use supported result/error hooks and host commands where required. Do not mount `create_cli()` wholesale: even with `apcli=False` it adds root flags such as caller identity assertions. `create_cli(app=..., apcli=False)` is a useful upstream smoke check, not production root assembly. Generated commands are the default, not a second automation-only CLI. Do not subclass private Surface internals or maintain a fork. Keep `apcore` out of `core/`, `domain/`, `media/`, `engines/`, `generation/` and the pipeline implementation itself. Do not route per-frame, per-cue, or per-segment loops through the executor.

| Location | Ownership and reason for change |
|---|---|
| `src/reachreel/capabilities/` (new) | Registry composition, typed inputs/results, transport-neutral error mapping, and adapters. ReachReel needs this seam because the current `Pipeline` is an execution facade, not a callable capability contract. Keep adapters small; one group per operation family, not one file per command. |
| `src/reachreel/pipeline/orchestrator.py` | Keep `Pipeline` as a facade throughout migration. Move coherent operation bodies only as required; keep stage sequencing, lock acquisition and state/cache coordination in the existing pipeline seam. Do not register a capability from inside the pipeline or recursively dispatch every stage from `make`. |
| `src/reachreel/pipeline/` | Extract reports first (`workdir_status`, diagnostic report logic). Then extract edit/cut and stage bodies where needs are demonstrated by migrated callers. Pure decision code should accept explicit inputs rather than a whole `Pipeline` argument. Keep `stage_inputs.py`, `batch.py`, `catalog.py`, `qa.py` and `narration_timing.py` as owners for their existing concerns. |
| `src/reachreel/cli/` | Keep CLI naming, language selection, output rendering and compatible parsing. Move migrated behavior out of `main.py`. Keep `contract.py`'s v1 projection until its implementation no longer depends on the old parser; never conflate the argv contract with a raw JSON Schema. |
| `src/reachreel/server/` | Keep HTTP transport, authentication, path checks, queue and events. Migrate stage dispatch behind the existing worker boundary. Do not replace the HTTP server or make desktop packaging a dependency of this refactor. |

### Operation inventory

The IDs below are proposed internal names. Freeze public aliases now, not public access to every internal ID. `reel.job.make` continues to run the existing pipeline for a single job and delegates batch work to the existing batch flow. No second stage scheduler is introduced.

| Group | Capability IDs or family | CLI projection / implementation seam |
|---|---|---|
| Diagnostics | `reel.diagnostics.doctor`, `reel.job.status` | `doctor`, `status`; existing diagnostic and workdir reports; M1. |
| Production | `reel.job.make`, `reel.batch.run`; `reel.stage.analyze`, `.script`, `.voiceover`, `.subtitle`, `.mix`, `.render`, `.check_video` | `make`, `run`, corresponding stage commands, and `check-video`; wrap current stage methods and current `Pipeline.run`. `probe` remains an internal stage and `make --only` choice, not a new top-level command. `analyze` still includes profile and per-shot work. |
| Catalog and delivery | `reel.catalog.scan`, `.pick`; `reel.delivery.prepare_post`, `.export`; `reel.job.evidence`, `.licenses` | `scan`, `pick`, `prepare-post`, `export`, `evidence`, `licenses`; reuse catalog/selection, publishing package and evidence writers. `evidence` can write files; do not mark it read-only. |
| Edit and preview | `reel.job.edit`, `.import_artifacts`, `.preview_make`, `.preview_run`, `.preview_edit`, `.preview_import` | Keep `edit`, `import`, their dry runs and existing cut-review/apply checks; map the four preview IDs behind existing flags, not new public commands. |
| Local utilities | Migrate pure reports only if useful to a second caller | `contract`, `studio`, `config` (including `config edit`), `cache` and `voices` can stay host Click commands. Playback, browser/editor launch and cache cleanup must not become remotely callable as a side effect. |

## 3. Data, execution and permissions

- **Input and settings:** use Pydantic models at the capability boundary, with unknown input fields rejected once existing option normalization is complete. Input paths are strings at the wire boundary; reuse ReachReel resolution, validation and output authorization, not Pydantic types as access checks. Preserve `make` routing for a file, saved job, saved selection and footage folder. Keep existing config/environment/job snapshot/explicit override precedence; omitted values must not become explicit defaults. Product settings are not loaded from `apcore.yaml`.
- **Results:** capabilities return typed, JSON-serializable reports or artifact references; they do not print or call `sys.exit`. The adapter maps those reports to existing per-command JSON and exit codes (including a valid QA report with a nonzero exit). Prefer existing report fields and paths. Pass identifiers/paths, not media bytes; `ArtifactRef` is optional and must not replace existing manifest fields. Do not add a universal JSON envelope to shipped commands.
- **Persistence:** keep existing `manifest.json`, source identity, stage IDs, file names, cache keys, revisions and atomic writes. Process memory may cache state or schedule a worker but is not the record of a completed stage. Do not add framework versions to media cache keys unless they affect outputs. Continue to check required/current inputs and provide the same next actionable command. Read-only operations must not acquire a write lock merely to run validation.
- **Execution deadlines:** the inspected Core defaults are 30 seconds per call and 60 seconds per call tree. Set the embedded executor's `executor.default_timeout` and `executor.global_timeout` to `0` for migration parity; keep existing bounded model/subprocess timeouts and the Studio process watchdog or cancellation path. Do not return a timeout while releasing the job lock and leaving a writer running. M2 must demonstrate that a stage simulated to exceed the SDK defaults can complete and that an actual command timeout still fails and releases the lock.
- **Progress and cancellation:** reuse `core/progress.py`, the current subprocess lifecycle and the Studio event stream. Any apcore progress adapter translates at the capability boundary; it is not another durable event store. `CancelToken` is cooperative and is not a process kill; preserve a bounded terminate/escalate path and test the model/FFmpeg isolation before considering in-process stages. A worker request should be one validated operation plus a job/workdir reference and safe overrides, with structured result/error and progress channels. Do not change public HTTP or NDJSON formats to fit an upstream protocol.

| Caller | Allowed | Denied behavior |
|---|---|---|
| Local CLI | Shipped operations, under existing source and destination checks and user confirmations. | Preserve current errors and exit codes; no writes on rejected paths or confirmation denial. `-y` has its existing destination-confirmation meaning, not a global governance bypass. |
| Studio | Only existing authenticated actions, job IDs resolved inside authorized roots, with existing upload, path and preview constraints. | Preserve existing HTTP error status and payload; do not enqueue or return private artifact paths on denial. Never accept arbitrary capability IDs or arbitrary filesystem paths from a browser. |
| MCP/A2A or other remote caller | None in this migration. | No endpoint or tool is exposed by installing the default package. |

| Condition | Boundary behavior |
|---|---|
| Invalid argv, unknown field, missing workdir or rejected destination | Return the existing command-specific error and exit behavior; CLI owns usage and localization, the application owns job/path checks. |
| Missing prerequisites, model or FFmpeg failure | Keep current actionable diagnostics, bounded timeout, sanitized stderr tail, and current degradation policy. Do not retry a failed mutation on the old backend. |
| Stale cut revision, held lock or cancelled job | Keep edit/cut and lock semantics; no automatic reapplication or successful terminal event. |
| QA warnings or failures | Preserve reports and `--fail-on-warning` exit behavior; never treat a serialized result as proof of success. |
| Runtime not importable or incompatible | Fail the candidate install/smoke gate. Do not mask the error by resolving a sibling checkout or starting a second fallback execution. |

Studio transition invariants: `queued → running → done | failed | canceled`, or `queued → canceled`. Duplicate enqueue stays rejected; cancellation after a terminal state does not rewrite that state. A new attempt uses the current disk artifacts, not a remembered worker result. Preserve existing external state names/event payloads; these transition labels are not a wire-schema proposal.

## 4. CLI compatibility and upstream integration

| Contract | Implementation and verification |
|---|---|
| Entry points and positionals | Use `metadata["display"]["cli"]["alias"]` and `x-cli-positional` for scalar positionals such as `status <workdir>`. Capture existing accepted flag placement, `--`, Unicode/space paths and root/subcommand help in characterization tests. Do not add undocumented alternative machine syntax to the v1 contract. |
| Global options and i18n | Select UI language before building command descriptions; keep it independent of content/voice language. Resolve help, usage/errors and next-command hints through ReachReel catalogs. Keep old override precedence and root/subcommand flag placement. Pass host-only options via invocation context; `extra_input` is merged before schema validation and must not inject undeclared keys. |
| `--json` | Preserve existing stdout JSON shape, stderr/progress separation, and exit codes. Use `on_result` / `on_error` where applicable; verify parse errors outside these hooks separately. Do not replace `--json` with `--format json`. |
| Generic Surface options | Hidden is not disabled. Use a tested allowlist when attaching generated Click commands: retain only existing public parameters and explicit ReachReel additions, including required positionals; filter non-contract options through Click's command parameter list. Do not inherit `--sandbox`, `--strategy`, `--input`, `--trace`, `--approval-token` or generic `--dry-run` in the shipped CLI. Test that rejected options never invoke a capability. |
| `--format mp4\|mov` and `-y / --yes` | Surface reserves `format` and `yes`. Use distinct capability fields (e.g. `video_format`) and thin host Click commands for affected argv. Retain existing checks, prompts and skip-confirmation semantics. Never map `--yes` to approval for unrelated actions. |
| `make/run/edit/import --dry-run` | Host commands dispatch dedicated preview capabilities using the same planner as actual execution. The Surface currently calls `Executor.validate()`. Core already invokes `Module.preview()` when present, but Surface's preflight renderer does not emit `predicted_changes` or ReachReel's preview JSON, and Core preview failure is advisory. Do not use generic preflight as the compatibility path. |
| `contract --json` | Keep schema version, workflow argv examples and command details. Before removing argparse, project generated command metadata plus explicit descriptors for legacy host exceptions and workflow topology. Compare to the frozen v1 fixture; expose any separate machine schema independently in a later change. |

Do not block the first migration on an upstream API change. If the same compatibility gap recurs, propose a public Surface customization (for instance, rebinding built-in flags or a host-rendered preflight result), with upstream fixtures and default-behavior parity. It can replace host glue only after a released wheel passes the same compatibility tests. Do not weaken path or consent checks to use generated flags.

## 5. Execution sequence and release gates

Land one reviewable PR per row at minimum. Each PR description records the old path, the new path, commands run, and artifact/contract comparison. Prioritize real footage quality regressions over framework adoption. No PR should change a prompt, model, QA threshold or render preset as part of the framework migration.

| PR / dependency | Implementation work and touchpoints | Merge or stop criterion |
|---|---|---|
| **M0 — baseline and dependency probe**, none | Freeze baseline commit and the current root and command contracts (including `contract --json`) in `tests/fixtures/` with only documented volatile fields normalized. Extend `tests/unit/test_cli_json_status.py`, `test_studio_server.py`, `test_cut_confirmation.py`, `test_resume.py` and FFmpeg smoke coverage where missing. Record old workdir artifacts, first-run and resume behavior on a supported Mac. Inspect a candidate pair from `../../apstack/apcore/python` and `../../apstack/apcore-surfaces/python`; exercise import, positional argument, alias, hooks and clean shutdown in an isolated environment. | Baseline passes; record wheel versions/source revision, supported Python versions, and public-index resolution. Local source wheels can unblock experiments, not an installable default. If API or parity probes fail, fix the gap before selecting a release pair. |
| **M1 — read-only vertical slice**, M0 | Extract `status` and diagnostic report logic from `pipeline/orchestrator.py`, leaving existing callers working. Add registry and typed capability adapters; attach generated `status` and `doctor` to an embedded candidate CLI. Keep diagnostic options and checks intact. Add the tested pair to the CI candidate environment without enabling the candidate path for users; the model-free CI job uses `--no-deps` and must explicitly install that pair. Compare direct calls, candidate CLI and shipped CLI in a subprocess from a different working directory, in both UI languages and with injected probe failures. | R1/R2 for both commands, including output, exit behavior and startup/import cost. No default dispatch change required. A missing workdir must not be created. |
| **M2 — stages and disk parity**, M1 | Add production stage adapters around existing stage methods. Move stage bodies only where a test establishes the seam; reuse existing `Pipeline.run`, path helpers, `stage_inputs.py` and QA. Migrate stages first; then make `make` and `run` use the same application services, including persisted config and batch retry. | Old and new runs on separate fixture copies produce equivalent manifests, revisions, scripts, timings, captions and QA checks. After a script edit, cache keys and the set of rerun stages match baseline. Do not proceed if an unchanged old job gets rebuilt. |
| **M3 — CLI command coverage and compatibility**, M2 | Migrate catalog, delivery, evidence and edit commands; implement compatibility adapters for format/confirmation, all four previews and the v1 contract. Register remaining local utility commands on the same Click root. Keep the candidate and old CLI selectable explicitly in tests until M5, never as per-error fallback. | R2–R5 across every command group, including stale cut rejection, refusal at confirmation, missing inputs, and previews without writes. Every legacy command is mapped to a generated command or a documented thin host command. |
| **M4 — Studio integration**, M2 for worker smoke, M3 for full cutover | Change `server/runner.py` stage dispatch to use the registered capability in an isolated worker; adapt `server/app.py` routes to the same operations where CLI coverage exists. Keep existing worker concurrency, event replay, auth and response shapes. Verify live progress and cancellation; close the runtime at worker teardown. | R6 with real subprocess smoke: queued and active cancel, duplicate enqueue, lock contention, retry after restart. CLI vs Studio on identical job fixtures produce the same artifact state for equivalent stage sequences. Keep worker isolation if progress or cancellation parity is not proven. |
| **M5 — default cutover and cleanup**, M3 + M4 | Add `apcore` and `apcore-surfaces[cli]` to default runtime dependencies with an install-tested compatible pair; update `uv.lock`, preserve the executable, and switch `python -m reachreel` as well. Remove the old parse/dispatch path and temporary selectors only after parity review. Update the dependency-direction rule in `AGENTS.md` and both language versions of impacted engineering/user docs; update both changelogs for user-visible changes. | R1–R7 pass from a public-index-resolvable wheel on supported Apple Silicon/Python combinations. No old parser, duplicate dispatcher, hidden dependency, or new data migration. Approve by maintainer review of evidence, not line-count reduction. |

Review order: M0 and M1 are the first implementation tickets. M2 extraction is not a prerequisite for the diagnostics slice. M4 may start against stable M2 stage contracts, but cannot ship before the M3/M4 acceptance checks. Defer optional `apcore-surfaces[mcp]`, A2A and new workflows to separately scoped work after M5.

### Verification commands and evidence

Run repository gates on each implementation PR:

```bash
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
python3 scripts/check_config_docs.py
python3 scripts/check_changelog.py
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports
```

For M0/M5, test the local-source pair separately from the released pair. The sibling checkout inspected for this design declares `apcore==0.34.1` and `apcore-surfaces==0.1.0`, with Surfaces pinning that Core version. The exact pair with the `cli` extra installed from PyPI and both public CLI builders imported in an isolated Python 3.12.16 environment during drafting. A standalone module also passed probes for alias resolution, a positional path containing a space, the result hook and rejection of generic `--dry-run` after filtering. This verifies the adapter seam, not ReachReel integration or a mandatory release pin. Verify a selected pair in a fresh environment with `uv venv --python 3.12`, `uv pip install` for the pair (including the `cli` extra), then `uv build` and a clean wheel install with dependencies. Repeat on each supported Python version used for the release. Record resolver output and verify the wheel includes `reachreel` and no checkout-relative dependency. Use a fresh environment outside the repository to invoke both entry points.

Start M0 from the repository root with a contract capture and a public-index probe (substitute the candidate pair under review if needed):

```bash
probe_dir=$(mktemp -d)
.venv/bin/reachreel --ui-language en contract --json > "$probe_dir/contract-en.json"
.venv/bin/reachreel --ui-language zh-CN contract --json > "$probe_dir/contract-zh-CN.json"
uv venv --python 3.12 "$probe_dir/venv"
uv --no-config pip install --python "$probe_dir/venv/bin/python" --index-url https://pypi.org/simple \
  'apcore==0.34.1' 'apcore-surfaces[cli]==0.1.0'
"$probe_dir/venv/bin/python" -c 'from apcore import APCore; from apcore_surfaces.cli import build_module_command, create_cli'
```

Capture command-specific contracts as well: root `contract --json` does not enumerate each command's full arguments. Measure `--help` and `status` in ten fresh processes per build on the same machine with no model loads; record median and maximum and investigate a median increase over 100 ms before M5. For media integration, use the opt-in `REACHREEL_INTEGRATION=1` lane in CI and add the required parity tests there.

Minimum verification matrix:

- **Deterministic CI:** generated fixture with `say`, segment subtitle timing, FFmpeg; CLI and Studio contract tests, no live models required. Compare exit codes and JSON keys/values, plus normalized SRT, source/evidence revisions, cache inputs and QA check results. Compare output media by streams, timing and checks rather than bytes. Do not normalize semantic changes.
- **Release smoke on supported Apple Silicon:** local full analysis, script review, one-line edit, resume and final QA on portrait Chinese and landscape English footage, with models prepared before disconnecting network. Record model/tool versions, cold and resume elapsed time, executed stages and QA results. Use each fixture's baseline settings; do not make acceptance pass by loosening thresholds. A model-dependent test is not added to default CI.
- **Negative cases:** non-ASCII/space paths, symlink escape and wrong workdir, rejected output confirmation, stale cut preview, missing model or FFmpeg (injected), concurrent writer, canceled job, and stale/failed QA. Snapshot directory trees before/after negative and preview paths to demonstrate that no unauthorized write occurred. Keep temporary test media outside repo data defaults.

### Cutover and rollback

Maintain a known-good build for the migration, and evaluate candidate/legacy on separate copies of workdirs. Before any general release, verify both directions: candidate resumes an old job, then the preceding build can read a job continued by the candidate. If a parity, dependency, cancellation, or privacy gate fails, stop cutover or ship a revert of the affected code and dependency changes; do not add a hidden schema migration to get unstuck. Users can reinstall the preceding build without deleting jobs or caches. Never fall back automatically after execution has started.

Close the milestone only when the local review-and-rerun workflow passes the release smoke and both clients use the same capability composition. Further context sourcing, long-form analysis and export should be prioritized on user evidence, not on how many modules can be registered.
