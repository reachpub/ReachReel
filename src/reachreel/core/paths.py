"""Platform locations for user configuration and local media.

Two different kinds of file with two different homes:

- **Settings** are a rarely edited file, so they live in the platform config
  directory (macOS: ``~/Library/Application Support/reachreel``, Linux:
  ``~/.config/reachreel``). ``reachreel doctor`` and ``reachreel --help`` print
  the exact path.
- **Media** — background music, work directories, finished videos — is what the
  person actually opens, so it lives in a visible folder under the organisation
  workspace container: ``~/reach-workspace/reachreel`` by default, overridable
  through ``data_root`` in the config file or ``--data-dir`` at installation.

``~/reach-workspace`` is only a container: every Reach product owns exactly one
child directory named after its product/CLI name, and no product writes files at
the container root. ReachRelay treats its own workspace as a project tree it
enumerates, so the sibling layout is what keeps two products from indexing each
other's output.
"""
from __future__ import annotations

from pathlib import Path

from platformdirs import user_config_dir

APP_NAME = "reachreel"
WORKSPACE_ROOT_NAME = "reach-workspace"


def config_path() -> Path:
    """The user configuration file, outside the code checkout."""
    return Path(user_config_dir(APP_NAME)) / "config.toml"


def workspace_root() -> Path:
    """The organisation workspace container shared by every Reach product."""
    return Path.home() / WORKSPACE_ROOT_NAME


def data_root() -> Path:
    """Visible media root for this product: background music in, jobs and renders out."""
    return workspace_root() / APP_NAME
