## Summary

<!-- Describe what this PR changes and why. Keep PR descriptions in English. -->

## Type of Change

- [ ] New feature plugin (`capabilities/features/<name>/`)
- [ ] Engine / strategy provider (`engines/` or `media/`)
- [ ] Pipeline / runtime refactor
- [ ] Studio interface or workflow
- [ ] Bug fix
- [ ] Documentation / tooling

## Verification Evidence

<!-- Record commands run and observed results. Do not check boxes without running them. -->

- [ ] `uvx ruff check src/reachreel tests scripts`
- [ ] `.venv/bin/python -m unittest discover -s tests -v`
- [ ] `.venv/bin/apdev check-chars --charset-file scripts/apdev_charset.json $(find src/reachreel -name '*.py')`
- [ ] `.venv/bin/apdev check-imports`
- [ ] `.venv/bin/python scripts/check_config_docs.py`
- [ ] `.venv/bin/python scripts/check_changelog.py`

## Architecture & Conventions Checklist

- [ ] Dependency direction respected (`{cli, server} -> capabilities -> pipeline -> {generation, engines, media, domain} -> core`; no cross-plugin imports)
- [ ] No `apcore` / `apcore_kit` / `click` imports inside `pipeline/`, `generation/`, `engines/`, `media/`, `domain/`, or `core/`
- [ ] New capability schemas use `extra="forbid"`, avoid reserved Kit CLI names and `*_file` output paths, and lazy-import heavy ML/media modules
- [ ] Bilingual docs (`docs/en/` & `docs/zh-CN/`), locales (`en.toml` & `zh-CN.toml`), and changelogs (`CHANGELOG.md` & `CHANGELOG.zh-CN.md`) updated in sync where applicable
- [ ] No secrets, credentials, or repo-relative data paths introduced

## Studio UI review (when applicable)

<!-- Follow docs/en/DESKTOP_ARCHITECTURE.md §1.6. Record actual evidence or explain omissions. -->

- Primary region, target scope and return path
- AI and manual paths, preview, confirmation and stale proposal handling
- Queue, failure recovery and retained work
- Any new navigation or blocking surface, rationale, dismissal and focus restoration
- Layout test results and browser evidence for both modes, languages and relevant window sizes
