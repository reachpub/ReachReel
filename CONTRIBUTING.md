# Contributing to ReachReel

Thank you for your interest in contributing to ReachReel! This guide helps both human contributors and AI-assisted development workflows ship clean, consistent changes.

For the complete engineering ruleset (also read by Codex, Claude Code, Gemini, and other AI harnesses), see [AGENTS.md](AGENTS.md). For architecture details, see [docs/en/CAPABILITY_RUNTIME.md](docs/en/CAPABILITY_RUNTIME.md) and [docs/en/DEVELOPMENT.md](docs/en/DEVELOPMENT.md).

---

## 1. Local Development Setup

Requires Python **3.11 or 3.12** (3.12 recommended) and `uv`.

```bash
python3.12 -m venv .venv
uv pip install --python .venv/bin/python -e '.[dev]'
pre-commit install
```

Run the fast, model-free test suite and linters to verify your setup:

```bash
uvx ruff check src/reachreel tests scripts
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')
.venv/bin/apdev check-imports
.venv/bin/python scripts/check_config_docs.py
.venv/bin/python scripts/check_changelog.py
```

---

## 2. Architecture at a Glance

ReachReel uses a one-way layered architecture with a two-tier plugin model:

```text
{cli, server} -> capabilities -> pipeline -> {generation, engines, media, domain} -> core
```

- **Tier A — Feature Plugins (`src/reachreel/capabilities/features/<name>/`):** self-contained user-facing features registered as `apcore` capabilities via `FeaturePlugin` + `FeatureHost`. Adding a plugin automatically wires CLI subcommands (`GroupedModuleGroup`), `--format json|table|yaml`, `--fields`, `--input`, `--dry-run` preflight, `inspect describe`, and Studio worker execution.
- **Tier B — Engine / Strategy Providers (`src/reachreel/engines/`, `src/reachreel/media/`):** low-level pluggable backends (TTS engines, VLM/LLM adapters, action analyzers, NLE exporters) written as pure Python `Protocol` implementations with **zero `apcore` imports**.

---

## 3. Adding a New Feature Plugin (4 Steps)

You do **not** need to edit `cli/root.py`, `cli/main.py`, or `capabilities/worker.py` to add a new feature:

### Step 1: Write `apcore`-free business logic in `pipeline/`

Create `src/reachreel/pipeline/<feature>_service.py` using pure Python dataclasses and domain/media helpers. Validate paths through `pipeline/context.py` and keep all disk writes atomic via `core.util.atomic_write_json`.

### Step 2: Create a self-contained plugin under `capabilities/features/<feature>/`

```text
src/reachreel/capabilities/features/<feature>/
  __init__.py    # exports `plugin: FeaturePlugin`
  schemas.py     # Pydantic v2 models inheriting ReachReelInput (extra="forbid")
  modules.py     # apcore Module classes (lazy-import pipeline/ inside execute())
  renderers.py   # optional localized TTY human renderer
```

Minimal plugin skeleton:

```python
# src/reachreel/capabilities/features/example/__init__.py
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import ExampleModule
from .renderers import render_example


class ExamplePlugin:
    id = "reachreel.example"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module("reel.example.run", ExampleModule(), renderer=render_example)


plugin = ExamplePlugin()
```

Keep these `apcore-kit` schema rules in mind (enforced automatically by `tests/unit/test_plugin_conformance.py`):

- Always inherit `ReachReelInput` (`ConfigDict(extra="forbid")`).
- Never use reserved CLI property names (`format`, `yes`, `dry_run`, `input`, `fields`, `trace`, `stream`, `sandbox`, `strategy`, `all_options`, `large_input`, `max_input_bytes`, `max-input-bytes`, `approval_timeout`, `approval_token`).
- Never name a destination output path field `*_file` (use `*_path`, e.g., `output_path`).
- Include non-empty `description`, `ModuleAnnotations`, `tags=["plugin:<feature>", ...]`, `metadata["display"]["cli"]`, and at least one `ModuleExample`.
- Lazy-import heavy ML/media modules (`mlx_audio`, `mlx_whisper`, `cv2`, `misaki`) inside `execute()`, never at module import time.

### Step 3: Register the plugin in `BUILTIN_PLUGINS`

Add your plugin instance to `BUILTIN_PLUGINS` in `src/reachreel/capabilities/plugins.py` (1 line).

### Step 4: Add tests & verify conformance

- Unit tests for your `pipeline/<feature>_service.py` logic.
- Capability and CLI invocation tests (both `runtime.call(...)` and CLI `--format json` / TTY rendering).
- Run `.venv/bin/python -m unittest discover -s tests -v` (includes `test_plugin_conformance.py`).

---

## 4. Language, Docs, and Commit Conventions

- **English source only:** all Python identifiers, comments, docstrings, log messages, error messages, commit messages, and PR descriptions must be in English (`apdev check-chars` enforces zero CJK in Python source outside `prompts/` and `locales/`).
- **Bilingual user strings:** add UI copy to both `src/reachreel/locales/en.toml` and `src/reachreel/locales/zh-CN.toml` and render via `reachreel.i18n.t()`.
- **Bilingual docs & changelogs:** any update to `docs/en/<DOC>.md` must update `docs/zh-CN/<DOC>.md` in the same PR (check [docs/GLOSSARY.md](docs/GLOSSARY.md) for consistent terminology). Behavior changes update both `CHANGELOG.md` and `CHANGELOG.zh-CN.md`.
- **New config keys:** add to `core/config.py`, `config.example.toml`, and both `docs/{en,zh-CN}/CONFIGURATION.md` (verified by `scripts/check_config_docs.py`).
- **Conventional Commits (English, <= 72 chars, no trailing period):**
  - `feat(delivery): add cover generator feature plugin`
  - `fix(editing): reject stale cut preview revisions`
  - `docs(runtime): sync bilingual plugin guide`
  - `refactor(pipeline): extract job context service`

---

## 5. Submitting a Pull Request

1. Keep PRs small and single-purpose (do not mix model/prompt tuning with architecture refactors).
2. Run all quality gates listed in Section 1 and paste verification results in the PR description.
3. Fill out the PR checklist completely.
