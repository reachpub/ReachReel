# AGENTS.md — ReachReel

This file is the working agreement for AI agents and contributors in this repository.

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
  cli/          # argparse entry points and command wiring
  core/         # config, subprocess, JSON, logging, shared utilities
  domain/       # pure models and timeline placement
  engines/      # external model adapters (VLM, TTS, ASR)
  generation/   # LLM script generation
  i18n/         # UI language negotiation and catalog loader
  locales/      # en.toml, zh-CN.toml UI copy
  media/        # FFmpeg-facing work: scenes, subtitles, audio, render
  pipeline/     # orchestration, caching, manifest, QA
  prompts/      # language-specific prompts and content fallbacks
tests/
  unit/         # fast, deterministic tests
  integration/  # optional end-to-end tests (may require FFmpeg/models)
  fixtures/     # small generated media fixtures
docs/
  en/           # English versions of all docs
  zh-CN/        # Chinese versions of all docs
  *.md          # bilingual index and glossary
```

The checkout holds code only. Settings live in the platform config directory and
media in `~/reach-workspace/reachreel`, both outside the repository — see
`src/reachreel/core/paths.py` and the organisation path convention in
`reachpub-hq/organization/local-paths.md`.

Dependency direction is one-way:

```text
cli -> pipeline -> {generation, engines, media, domain} -> core
```

`domain/` must not import adapters, media tooling, or the pipeline. `engines/` and `media/` may import `domain/` and `core/`. Do not introduce cycles.

## Commands

```bash
# Environment (Python 3.11-3.12; 3.12 is recommended)
python3.12 -m venv .venv
uv pip install --python .venv/bin/python -e .
uv pip install --python .venv/bin/python -e '.[dev]'   # apdev + lint/test tooling

# Quality gates
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v

# Repo conventions (same commands CI runs)
python3 scripts/check_commit_messages.py --range origin/main..HEAD
python3 scripts/check_changelog.py
python3 scripts/check_config_docs.py
apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
apdev check-imports

# Local hooks (once per clone)
pre-commit install

# Environment check
.venv/bin/reachreel doctor

# Build
uv build
```

The installed command is `reachreel`.

## Architecture invariants

- **Disk is the source of truth.** A job is defined by its work directory: `manifest.json` and the artifacts beside it. Do not keep a second in-memory source of truth.
- **One pipeline.** CLI commands, future HTTP endpoints, and the future local service must call the same `Pipeline` methods. Do not duplicate stage logic in a client.
- **Stages are independently runnable.** The canonical order is `probe -> vlm -> script -> tts -> subtitles -> mix -> render -> qa`. Every stage must validate its inputs and report the next actionable command when an input is missing.
- **Caching is explicit.** Cache keys must include every input that changes the result: source identity, model/provider, voice, prompt version, settings, and tool versions where relevant.
- **Local-first.** The default path must not require a cloud API. Remote providers are optional adapters, never a hidden requirement.
- **Local data is not repo data.** BGM, work directories and renders live in `data_root` (`~/reach-workspace/reachreel`), outside the checkout. Resolve every path through `core/paths.py`; never add a repository-relative default such as `output/` or `inputs/`.
- **No timeline editor.** Do not add multi-track editing, transitions, or a full NLE. Keep the product focused on the handoff between existing tools and publishing.

## Code rules

- Python 3.11+, `from __future__ import annotations`.
- Prefer dataclasses and explicit types. Avoid global mutable state.
- Keep the CLI thin. Business logic belongs in `pipeline/`, `generation/`, `engines/`, or `media/`.
- Run external commands through `core.util.run`. Keep a bounded timeout and preserve the stderr tail in errors.
- All subprocess decoding must use UTF-8 with replacement. Never rely on the system locale.
- Write JSON and manifests with `core.util.atomic_write_json` (temporary file + fsync + replace).
- Validate user-provided input paths. Do not allow path traversal or symlink escape out of an allowed directory.
- Never write API keys, tokens, or credentials into `manifest.json`, logs, or generated packages.
- A new configuration key must be added in all of these places (`scripts/check_config_docs.py` verifies 1-3 in CI; 4 is checked in review):
  1. `core/config.py`
  2. `config.example.toml`
  3. `docs/en/CONFIGURATION.md` and `docs/zh-CN/CONFIGURATION.md`
  4. CLI options when users need to override it
- A new artifact or stage must be added to the orchestrator, `manifest.json`, the relevant docs, and tests.

## Internationalization

- Log messages and internal errors are canonical English.
- User-visible messages should be rendered through `reachreel.i18n.t()` once the i18n layer lands.
- Keep language-specific prompt text out of Python source. Prompt packs belong in `src/reachreel/prompts/<language>/`.
- Do not merge UI language and content language into one setting. Language settings are BCP 47 tags and engine-internal codes stay inside `engines/`: see `docs/en/LANGUAGES.md`.
- CI must reject CJK characters in Python source outside `prompts/` and `locales/` (`apdev check-chars` with `scripts/apdev_charset.json`; full-width punctuation is allowed because it is parsing data).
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
- **Naming**: use English `UPPER_SNAKE_CASE.md` under `docs/{en,zh-CN}/`, named by stable domain/capability or reader role (for example `USER_GUIDE.md`, `MEDIA_CATALOG_AND_SELECTION.md`). Do not put dates, version numbers, or temporary labels (`PLAN`, `DRAFT`, `NEW`, `V2`) in document filenames.
- **Content ownership (single source of truth)**:
  - User docs (`USER_GUIDE.md`, `CONFIGURATION.md`, `BGM.md`): shipped user-facing behavior, flags, config keys, and troubleshooting only. Do not put unimplemented design proposals here.
  - Core engineering doc (`DEVELOPMENT.md`): repo-wide architecture, cross-cutting CLI/runtime conventions (output directories, interactive confirmation, global flags, caching, testing, extension points), and core data formats. Global rules affecting multiple commands belong here, not inside a feature design doc.
  - Subsystem / feature design docs (`VIDEO_ANALYSIS_AND_CUTTING.md`, `MEDIA_CATALOG_AND_SELECTION.md`, `DESKTOP_ARCHITECTURE.md`, `LOCALIZATION.md`, `LANGUAGES.md`): scoped to one subsystem or major capability; link to `DEVELOPMENT.md` or `CONFIGURATION.md` for global rules instead of redefining them.
  - Roadmap (`ROADMAP.md`): current status, priorities, milestones, and links to design docs, not full technical specifications.
- **Structure and sprawl control**:
  - Extend an existing owning doc first. Create a new `docs/{en,zh-CN}/<TOPIC>.md` only for an independent subsystem or major capability with its own architecture and data model, and register it in `docs/README.md` (and new terms in `docs/GLOSSARY.md`) in the same change.
  - Every document starts with: language banner -> `# Title` -> one-paragraph scope summary + `Related docs` links.
  - Subsystem design docs follow a consistent section order where applicable: positioning & boundaries (including non-goals) -> architecture & core flow -> data model & invariants -> CLI/API contracts -> module placement -> phased rollout & verification.
- Update `CHANGELOG.md` and `CHANGELOG.zh-CN.md` for behavior changes and breaking changes.

## Testing and verification

- Run `uvx ruff check src/reachreel tests` and `.venv/bin/python -m unittest discover -s tests -v` before handing off.
- Add characterization tests before restructuring behavior. A passing unit test is not proof that the CLI wiring works.
- Keep model-dependent tests out of the default suite. Use `say`, `--subtitle-timing segments`, and generated fixtures for smoke tests.
- For packaging changes, run `uv build` and verify the wheel contains `src/reachreel`, not the old package.
- Do not claim success without command output or test results.

## Change discipline

- Read the owning module and the relevant document before editing.
- Prefer the existing seam over a new abstraction. A new module needs one written sentence explaining why the current model cannot express the change.
- Do not rename files, modules, CLI flags, environment variables, or manifest fields silently. Add a migration note and update the docs in the same change.
- Do not rewrite pushed history. Do not commit secrets. Do not run destructive git commands without explicit confirmation.
- Release only what is worth announcing: at most one release per day, and only for a meaningful iteration. Docs, CI and tooling accumulate in `[Unreleased]`; retroactive tags must say "retroactive" in the tag message, the release title, and the first line of the notes.
- Use Conventional Commits in English, for example:
  - `refactor(package): move reachreel to src layout`
  - `feat(media): add scene-aware frame selection`
  - `docs(i18n): add English user guide`
  - `chore(ci): run ruff and unit tests`
- Changelog parity is enforced by `scripts/check_changelog.py` in CI: same version headings, same sections (English file in English, Chinese file in Chinese); a section that is empty in one language fails, and a bullet-count drift is only a warning unless `--strict` is passed.
- The format is enforced by `scripts/check_commit_messages.py`: locally through the `commit-message` pre-commit hook and in CI over the commits a push or pull request adds. Header is `type(scope): subject` (scope optional, `!` for a breaking change), at most 72 characters, no trailing period, English only.
