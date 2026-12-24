# AGENTS.md — ReachReel

This file is the canonical working agreement for AI coding harnesses (Codex, Claude Code, Gemini, OpenCode, etc.) and human contributors in this repository. `CLAUDE.md` symlinks here so every harness follows one source of truth.

## Language policy (mandatory)

- All source code, identifiers, comments, docstrings, log messages, error messages, commit messages, and PR descriptions MUST be written in English.
- All documentation is bilingual: `README.md` (English) and `README.zh-CN.md` (Simplified Chinese); `docs/en/` and `docs/zh-CN/` hold the two language versions of every document.
- User documentation is Chinese-authoritative; engineering documentation is English-authoritative. Both versions must be kept in sync.
- Prompt content is data, not source code. Language-specific prompts live under `src/reachreel/prompts/<language>/`.
- Do not add Chinese comments or Chinese log messages to Python source.

## What this repository is

ReachReel is a fully local video narration pipeline:

```text
source video -> scene detection -> VLM understanding -> narration script
             -> local TTS -> subtitles -> audio mix -> FFmpeg render -> QA
```

The product is a pipeline, not a timeline editor. The authoritative state is the work directory: `manifest.json` plus the stage artifacts.

## Repository layout

```text
src/reachreel/
  capabilities/ # apcore 0.35 runtime, FeaturePlugin host, built-in features/, Studio worker
    features/   # self-contained feature plugins (diagnostics, stages, production, catalog, delivery, editing)
  cli/          # Click + apcore_kit.cli root (GroupedModuleGroup, ExposureFilter, inspect, local utilities)
  server/       # Studio local HTTP/SSE service and isolated subprocess JobRunner
  pipeline/     # apcore-free application services, orchestrator, batch, catalog, QA, stage_inputs
  generation/   # LLM script generation
  engines/      # external model adapters & strategy providers (VLM, TTS, motion, placement)
  media/        # FFmpeg-facing work: scenes, subtitles, audio, render, edit export/import, evidence
  domain/       # pure domain models and timeline placement
  core/         # TOML config, subprocess, JSON, logging, paths, cache, progress
  i18n/         # UI language negotiation and catalog loader
  locales/      # en.toml, zh-CN.toml UI copy
  prompts/      # language-specific prompts and content fallbacks
tests/
  unit/         # fast, deterministic tests (including test_plugin_conformance.py)
  integration/  # model-free FFmpeg tests + opt-in REACHREEL_INTEGRATION=1 tests
  fixtures/     # small generated media fixtures
docs/
  en/           # English versions of all docs
  zh-CN/        # Chinese versions of all docs
  *.md          # bilingual index (README.md) and glossary (GLOSSARY.md)
```

> Active migration note: the repository is transitioning from the legacy `argparse` `cli/main.py` and monolithic `pipeline/orchestrator.py` to the `apcore 0.35.0` + `apcore-kit[cli] 0.3.1` plugin-module architecture specified in `docs/en/CAPABILITY_RUNTIME.md`. All new features and refactors MUST follow the target architecture below.

The checkout holds code only. Settings live in the platform config directory and media in `~/reach-workspace/reachreel`, both outside the repository — see `src/reachreel/core/paths.py`.

Dependency direction is strictly one-way (enforced in CI by `apdev check-imports`):

```text
{cli, server} -> capabilities -> pipeline -> {generation, engines, media, domain} -> core
```

- `core/`, `domain/`, `media/`, `engines/`, `generation/`, and `pipeline/` MUST NOT import `apcore`, `apcore_kit`, or `click`.
- `capabilities/` MUST NOT import `cli/` or `server/`.
- Sibling plugins under `capabilities/features/*` MUST NOT import one another; share code through `capabilities/{schemas,errors}.py` or `pipeline/`.
- `domain/` must not import adapters, media tooling, or the pipeline. `engines/` and `media/` may import `domain/` and `core/`. Do not introduce cycles.

## Commands

```bash
# Environment (Python 3.11-3.12; 3.12 is recommended)
python3.12 -m venv .venv
uv pip install --python .venv/bin/python -e .
uv pip install --python .venv/bin/python -e '.[dev]'   # apdev + lint/test tooling

# Quality gates (run before handing off any change)
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v

# Repo conventions (same commands CI runs; use .venv/bin/python for 3.11+ tomllib)
.venv/bin/python scripts/check_commit_messages.py --range origin/main..HEAD
.venv/bin/python scripts/check_changelog.py
.venv/bin/python scripts/check_config_docs.py
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports

# Local hooks (once per clone)
pre-commit install

# Environment check
.venv/bin/reachreel doctor

# Build
uv build
```

The installed command is `reachreel`.

## Plugin development & `apcore-kit` rules (`0.35.0` / `0.3.1`)

See `docs/en/CAPABILITY_RUNTIME.md` for the full specification. AI harnesses and contributors MUST follow these rules to avoid known SDK traps:

1. **Single Kit dependency & exact imports:** depend on `apcore-kit[cli]>=0.3.1,<0.4` (paired with `apcore>=0.35.0,<0.36`). Import Core via `apcore_kit.core` and CLI builders via `apcore_kit.cli`. In `apcore 0.35.0`, `apcore_kit.core.module` is a submodule, NOT the decorator — use `Module` protocol classes or `from apcore_kit.core.decorator import module`. Never reference retired `apcore-surfaces`, `apcore.full`, legacy `*Middleware`, `pipeline.configure`, or `set_acl`.
2. **Zero-timeout governed assembly:** assemble the per-process runtime with `APCore.local(APCoreOptions(registry=..., settings=ExecutorSettings(default_timeout_ms=0, global_timeout_ms=0)))` and close it via `runtime.close()` on exit. Do NOT use `apcore_kit.app.create_app()` without zero-timeout `ExecutorSettings` (Core defaults to 30 s / 60 s and will kill long VLM/TTS/render stages). Do NOT load product settings from `apcore.yaml` or `apcore_kit.config`.
3. **Isolated CLI embedding:** always pass `host_config=False, print_result=False` to `GroupedModuleGroup` / `build_module_command` so ReachReel never reads or writes `~/.apcore-cli/`. Never mount `create_cli()` wholesale as the production CLI root. Hide Studio-only capabilities (`reel.internal.*`) via `ExposureFilter(mode="exclude", exclude=["reel.internal.*"])` and `discoverable=False`.
4. **Adding a new feature (4-step `FeaturePlugin` pattern):**
   - Put pure, `apcore`-free business logic in `src/reachreel/pipeline/<feature>_service.py`.
   - Create `src/reachreel/capabilities/features/<feature>/` with `__init__.py` (exporting `plugin: FeaturePlugin`), `schemas.py`, `modules.py`, and optional `renderers.py`.
   - Register the plugin in `BUILTIN_PLUGINS` in `src/reachreel/capabilities/plugins.py` (1 line; never add runtime filesystem scanning via `ConventionScanner` / `DefaultDiscoverer`).
   - Add unit tests and verify `tests/unit/test_plugin_conformance.py` passes. Do NOT edit `cli/root.py` or `capabilities/worker.py` just to wire a new feature.
5. **Adding a new low-level engine / analyzer / exporter:** implement a pure Python `Protocol` provider under `engines/` or `media/` (zero `apcore` imports). Never route per-frame VLM, per-segment TTS, or per-cue subtitle loops through `apcore` `Executor`.
6. **Capability schema & metadata hygiene:**
   - All input models inherit `ReachReelInput(BaseModel)` with `ConfigDict(extra="forbid")`.
   - Never use `apcore_kit.cli`'s 15 reserved property names: `format`, `yes`, `dry_run`, `input`, `fields`, `trace`, `stream`, `sandbox`, `strategy`, `all_options`, `large_input`, `max_input_bytes`, `max-input-bytes`, `approval_timeout`, `approval_token`. Use `--video-format` for media containers, positive boolean names (`bgm`, `oral_polish`, `speech`, `enabled`), and dedicated read-only capabilities (`plan`, `suggest-cuts`) for business previews.
   - Never name a destination output path field `*_file` (Kit maps `*_file` to `click.Path(exists=True)`, rejecting new files); use `*_path` (e.g., `output_path`).
   - Declare non-empty `description`, explicit `ModuleAnnotations`, `tags=["plugin:<name>", ...]`, `metadata["display"]["cli"]`, and at least one `ModuleExample` on every capability.
   - Keep `plugin.register(host)` fast and pure: lazy-import `mlx_audio`, `mlx_whisper`, `cv2`, `misaki`, `engines.*`, and `media.*` inside `execute()`.
7. **Studio process isolation:** keep Studio's serial subprocess `JobRunner` (`server/runner.py` -> `python -m reachreel.capabilities.worker`) with `SIGTERM` -> `SIGKILL` process-group termination. Never replace it with in-process `AsyncTaskManager`, and never accept arbitrary `capability_id` or unrestricted filesystem paths from HTTP requests.

## Architecture invariants

- **Disk is the source of truth.** A job is defined by its work directory: `manifest.json` and the artifacts beside it. Do not keep a second in-memory source of truth.
- **One capability runtime.** CLI commands and Studio routes/workers must invoke the same registered capabilities and application services. Do not duplicate stage or context logic across clients.
- **Stages are independently runnable.** The canonical order is `probe -> vlm -> script -> tts -> subtitles -> mix -> render -> qa`. Every stage must validate its inputs and report the next actionable command when an input is missing.
- **Caching is explicit.** Cache keys must include every input that changes the result: source identity, model/provider, voice, prompt version, settings, and tool versions where relevant. Do not add framework versions (`apcore` / `apcore-kit`) to media cache keys.
- **Local-first.** The default path must not require a cloud API. Remote providers are optional adapters, never a hidden requirement.
- **Local data is not repo data.** BGM, work directories, and renders live in `data_root` (`~/reach-workspace/reachreel`), outside the checkout. Resolve every path through `core/paths.py`; never add a repository-relative default such as `output/` or `inputs/`.
- **No timeline editor.** Do not add multi-track editing, transitions, or a full NLE. Keep the product focused on the handoff between existing tools and publishing.

## Studio layout and interactions

- Before changing Studio UI, read [Desktop architecture §1.6](docs/en/DESKTOP_ARCHITECTURE.md#studio-ui-rules). Use that section for placement, feedback, confirmation and acceptance decisions.
- Identify a primary region, target scope, AI and manual entry points, write boundary and recovery path. Reuse the shared sidebar and existing actions. Document exceptions in both translations and the PR.
- Run `.venv/bin/python -m unittest tests.unit.test_studio_layout tests.unit.test_studio_progress tests.unit.test_studio_creation` and record browser evidence for affected flows. Static checks cannot establish usability.

## Code rules

- Python 3.11+, `from __future__ import annotations`.
- Prefer dataclasses, Pydantic v2 models (at capability boundaries), and explicit types. Avoid global mutable state.
- Keep the CLI thin. Business logic belongs in `pipeline/`, `generation/`, `engines/`, or `media/`.
- Run external commands through `core.util.run`. Keep a bounded timeout and preserve the stderr tail in errors.
- All subprocess decoding must use UTF-8 with replacement. Never rely on the system locale.
- Write JSON and manifests with `core.util.atomic_write_json` (temporary file + fsync + replace).
- Validate user-provided input paths through `pipeline/context.py`. Do not allow path traversal or symlink escape out of an allowed directory.
- Never write API keys, tokens, or credentials into `manifest.json`, logs, or generated packages.
- A new configuration key must be added in all of these places (`scripts/check_config_docs.py` verifies 1-3 in CI; 4 is checked in review):
  1. `core/config.py`
  2. `config.example.toml`
  3. `docs/en/CONFIGURATION.md` and `docs/zh-CN/CONFIGURATION.md`
  4. Capability schema / CLI options when users need to override it
- A new artifact or stage must be added to the orchestrator, `manifest.json`, the relevant capability plugin, docs, and tests.

## Internationalization

- Log messages and internal errors are canonical English.
- User-visible messages MUST be rendered through `reachreel.i18n.t()` with matching keys in `src/reachreel/locales/en.toml` and `src/reachreel/locales/zh-CN.toml`.
- Keep language-specific prompt text out of Python source. Prompt packs belong in `src/reachreel/prompts/<language>/`.
- Do not merge UI language and content language into one setting. Language settings are BCP 47 tags and engine-internal codes stay inside `engines/`: see `docs/en/LANGUAGES.md`.
- CI rejects CJK characters in Python source outside `prompts/` and `locales/` (`apdev check-chars` with `scripts/apdev_charset.json`; full-width punctuation is allowed because it is parsing data).
- Dependency direction must stay acyclic; `apdev check-imports` runs in CI.

## User-facing CLI and documentation

- Write command names, option names, help, errors, documentation, and examples for people using ReachReel for the first time. Describe the task in plain language and use the same terms for the same action across commands and both languages.
- Make defaults and results clear. Explain what users pass in, what the command changes, and where to find the result when applicable. When a command offers a preview, saves changes, or updates the finished video, describe those actions explicitly.
- Put the shortest working example for the common task first. Place optional and specialist controls later, with precise meanings, accepted values, units, and prerequisites where relevant. Define technical terms when they are needed and keep bilingual examples aligned with the CLI.

## Documentation rules

- `README.md` is English; `README.zh-CN.md` is Simplified Chinese. Keep the command examples identical in both.
- Every document under `docs/` has a Chinese version in `docs/zh-CN/` and an English version in `docs/en/`. A change to one language must update the other in the same change.
- `docs/README.md` is the only bilingual navigation page (and `docs/GLOSSARY.md` is the single bilingual glossary).
- Every translated document starts with a language banner that links to the real counterpart.
- Never translate command names, option names, paths, config keys, or default values.
- **Naming**: use English `UPPER_SNAKE_CASE.md` under `docs/{en,zh-CN}/`, named by stable domain/capability or reader role (for example `USER_GUIDE.md`, `CAPABILITY_RUNTIME.md`). Do not put dates, version numbers, or temporary labels (`PLAN`, `DRAFT`, `NEW`, `V2`) in document filenames.
- **Content ownership (single source of truth)**:
  - User docs (`USER_GUIDE.md`, `CONFIGURATION.md`, `BGM.md`): shipped user-facing behavior, flags, config keys, and troubleshooting only. Do not put unimplemented design proposals here.
  - Core engineering doc (`DEVELOPMENT.md`): repo-wide architecture, cross-cutting CLI/runtime conventions, and core data formats.
  - Subsystem / feature design docs (`CAPABILITY_RUNTIME.md`, `EXTENSIONS_AND_DISTRIBUTION.md`, `VIDEO_ANALYSIS_AND_CUTTING.md`, `MEDIA_CATALOG_AND_SELECTION.md`, `DESKTOP_ARCHITECTURE.md`, `LOCALIZATION.md`, `LANGUAGES.md`): scoped to one subsystem or major capability; link to `DEVELOPMENT.md` or `CONFIGURATION.md` for global rules instead of redefining them.
  - Roadmap (`ROADMAP.md`): current status, priorities, milestones, and links to design docs, not full technical specifications.
- **Structure and sprawl control**:
  - Extend an existing owning doc first. Create a new `docs/{en,zh-CN}/<TOPIC>.md` only for an independent subsystem or major capability with its own architecture and data model, and register it in `docs/README.md` (and new terms in `docs/GLOSSARY.md`) in the same change.
  - Every document starts with: language banner -> `# Title` -> one-paragraph scope summary + `Related docs` links.
- Update `CHANGELOG.md` and `CHANGELOG.zh-CN.md` for behavior changes and breaking changes.

## Testing and verification

- Run `uvx ruff check src/reachreel tests scripts`, `.venv/bin/python -m unittest discover -s tests -v`, `.venv/bin/apdev check-chars`, `.venv/bin/apdev check-imports`, `.venv/bin/python scripts/check_config_docs.py`, and `.venv/bin/python scripts/check_changelog.py` before handing off.
- Test both direct capability invocation (`runtime.call(...)`) and CLI/Studio wiring. A passing service test alone is not proof that CLI schema projection works.
- Keep model-dependent tests out of the default suite. Use `say`, `--subtitle-timing segments`, and generated fixtures for smoke tests.
- For packaging changes, run `uv build` and verify the wheel contains `reachreel` and installs cleanly in a fresh venv outside the checkout.
- Do not claim success without command output or test results.

## AI harness & change discipline

- Read the owning module and the relevant design doc (`docs/en/CAPABILITY_RUNTIME.md` for runtime/CLI/plugin/Studio work) before editing.
- Keep refactor PRs focused: do not alter prompts, models, QA thresholds, or render presets in architecture/plugin migration PRs.
- Prefer the existing `FeaturePlugin` or provider seam over a new abstraction. A new top-level package needs one written sentence explaining why existing seams cannot express it.
- Do not rename files, modules, CLI flags, environment variables, or manifest fields silently. Update the docs and changelogs in the same change.
- Do not rewrite pushed history. Do not commit secrets. Do not run destructive git commands without explicit confirmation.
- Release only what is worth announcing: at most one release per day, and only for a meaningful iteration. Docs, CI and tooling accumulate in `[Unreleased]`; retroactive tags must say "retroactive" in the tag message, the release title, and the first line of the notes.
- Use Conventional Commits in English, for example:
  - `refactor(capabilities): introduce FeaturePlugin host and runtime`
  - `feat(delivery): add cover generator feature plugin`
  - `docs(runtime): document apcore-kit plugin architecture`
  - `chore(ci): run plugin conformance tests`
- Changelog parity is enforced by `scripts/check_changelog.py` in CI: same version headings, same sections (English file in English, Chinese file in Chinese); a section that is empty in one language fails, and a bullet-count drift is only a warning unless `--strict` is passed.
- Commit format is enforced by `scripts/check_commit_messages.py`: locally through the `commit-message` pre-commit hook and in CI over the commits a push or pull request adds. Header is `type(scope): subject` (scope optional, `!` for a breaking change), at most 72 characters, no trailing period, English only.
