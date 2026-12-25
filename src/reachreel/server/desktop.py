"""Private local Studio service for the macOS application.

The parent owns the pipe. Its EOF closes the queue even on an unexpected app exit.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import BinaryIO

from ..core.config import Settings
from ..core.paths import config_path
from ..i18n import normalize_language, set_language
from ..pipeline.context import load_settings
from .app import create_server


def desktop_language(system_language: str, config: Path | None = None) -> str:
    configured = Settings.config_values(config or config_path())
    return normalize_language(configured.get("ui_language") or system_language)


def serve(control: BinaryIO, ready: BinaryIO, config: Path | None = None) -> None:
    settings, _ = load_settings(config_path=config)
    language = desktop_language(os.environ.get("REACHREEL_DESKTOP_LOCALE", "en"), config)
    set_language(language)
    workspace = Path(settings.workspace).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    server, state = create_server(
        work_root=workspace, port=0, default_lang=language, write_token_file=False, desktop=True, config_path=config,
    )
    thread = threading.Thread(target=server.serve_forever, name="studio-http", daemon=True)
    thread.start()
    try:
        ready.write(json.dumps({"port": server.server_port, "token": state.token}).encode() + b"\n")
        ready.flush()
        ready.close()
        control.read(1)
    finally:
        server.shutdown()
        state.close()
        server.server_close()
        thread.join()


def main() -> None:
    # Keep dependency output and diagnostics away from the private handshake.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as ready:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        config = os.environ.get("REACHREEL_DESKTOP_CONFIG")
        serve(sys.stdin.buffer, ready, Path(config) if config else None)


if __name__ == "__main__":
    main()
