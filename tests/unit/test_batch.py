"""Test batch planning through the public CLI without running models."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.main import main


class BatchPlanningTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "footage"
        self.source.mkdir()
        self.output = self.source / "generated"

    def test_folder_preview_excludes_its_output_and_escaping_symlinks(self) -> None:
        for name in ("a/take.mp4", "b/take.mp4", "generated/old.mp4", "notes.txt"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")
        external = self.root / "external.mp4"
        external.write_bytes(b"outside")
        (self.source / "escape.mp4").symlink_to(external)

        with redirect_stdout(io.StringIO()) as stdout:
            result = main(["make", str(self.source), "--workspace", str(self.output), "--dry-run", "--json"])

        self.assertEqual(result, 0, stdout.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertTrue(report["dry_run"])
        self.assertEqual([row["relative_path"] for row in report["items"]], ["a/take.mp4", "b/take.mp4"])
        self.assertEqual(len({Path(row["workdir"]) for row in report["items"]}), 2)
        self.assertFalse(Path(report["batch_dir"]).exists())

    def test_saved_selection_rejects_an_entry_that_escapes_the_source_root(self) -> None:
        selection = self.root / "catalog" / "selections" / "shortlist.json"
        selection.parent.mkdir(parents=True)
        selection.write_text(json.dumps({
            "schema_version": 1,
            "name": "shortlist",
            "created_at": "example",
            "filters": {},
            "items": [{
                "relative_path": "../external.mp4",
                "video_key": "a123",
                "title": "External",
                "selection_reason": "Example",
            }],
        }), encoding="utf-8")

        with redirect_stdout(io.StringIO()) as stdout:
            result = main(["make", str(selection), "--workspace", str(self.output), "--json"])

        self.assertEqual(result, 1)
        self.assertIn("Unsafe relative path", json.loads(stdout.getvalue())["error"])
        self.assertFalse(self.output.exists())

    def test_batch_finds_installed_config_from_another_directory(self) -> None:
        install = self.root / "ReachReel"
        module = install / "src/reachreel/cli/main.py"
        module.parent.mkdir(parents=True)
        (install / "install.sh").touch()
        (install / "config.toml").write_text('workspace = "finished"\n', encoding="utf-8")
        (self.source / "video.mp4").write_bytes(b"example source")
        (self.root / "config.toml").write_text('workspace = "unrelated"\n', encoding="utf-8")

        with (
            chdir(self.root),
            patch("reachreel.cli.main.__file__", str(module)),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            result = main(["make", str(self.source), "--dry-run", "--json"])

        self.assertEqual(result, 0, stdout.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertEqual(Path(report["batch_dir"]).parent, install / "finished/batches")
        self.assertFalse((install / "finished").exists())

        with (
            chdir(self.root),
            patch("reachreel.cli.main.__file__", str(module)),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            result = main(["make", str(self.source), "--config", "config.toml", "--dry-run", "--json"])

        self.assertEqual(result, 0, stdout.getvalue())
        self.assertEqual(Path(json.loads(stdout.getvalue())["batch_dir"]).parent, self.root / "unrelated/batches")
