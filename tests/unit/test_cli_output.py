from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.main import _settings, build_parser, main
from reachreel.domain.models import VideoInfo


class OutputDirectoryTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.cwd = Path(temp).resolve()
        self.enterContext(chdir(self.cwd))
        self.enterContext(patch.dict(os.environ, {"CI": "", "CODEX_SANDBOX": ""}))
        self.video = self.cwd / "media" / "clip.mp4"
        self.video.parent.mkdir()
        self.video.touch()
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.tty = self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.answer = self.enterContext(patch("builtins.input", return_value=""))
        self.analyze = self.enterContext(patch("reachreel.cli.main.Pipeline.stage_analyze"))

    def cli(self, *options: str) -> int:
        return main(["--lang", "en", "analyze", str(self.video), *options])

    def test_work_root_override_uses_settings_string_type(self) -> None:
        args = build_parser().parse_args(["run", str(self.video), "--work-root", "parent"])
        self.assertEqual(_settings(args).work_root, "parent")

    def test_legacy_exact_destination_and_source_mismatch(self) -> None:
        self.assertEqual(self.cli("--workdir", "existing"), 0)
        self.assertEqual(Path(self.stdout.getvalue().strip()), self.cwd / "existing/scenes.json")
        (self.cwd / "existing/manifest.json").write_text(
            json.dumps({"video": {"path": str(__file__)}}), encoding="utf-8"
        )
        with self.assertRaises(SystemExit) as result:
            self.cli("--workdir", "existing")
        self.assertEqual(result.exception.code, 2)
        self.assertIn("different video", self.stderr.getvalue())
        self.answer.assert_not_called()

    def test_dry_run_preserves_the_filesystem(self) -> None:
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            rc = main(["run", str(self.video), "--dry-run", "--only", "probe", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(self.stdout.getvalue())["dry_run"])
        self.assertFalse((self.cwd / "output").exists())
        self.answer.assert_not_called()

    def test_tty_default_prints_paths_and_quiet_still_confirms(self) -> None:
        self.assertEqual(self.cli("-q"), 0)
        self.assertIn(str(self.video), self.stderr.getvalue())
        self.assertIn(str(self.cwd / "output/clip_"), self.stderr.getvalue())
        self.assertIn("[Y/n]", self.stderr.getvalue())
        self.answer.assert_called_once()
        self.assertTrue(Path(self.stdout.getvalue().strip()).parent.is_dir())

    def test_inside_source_prompts_with_default_no(self) -> None:
        with chdir(self.video.parent), self.assertRaises(SystemExit) as result:
            self.cli()
        self.assertEqual(result.exception.code, 1)
        self.assertIn("[y/N]", self.stderr.getvalue())
        self.assertIn("inside the source directory", self.stderr.getvalue())
        self.assertFalse((self.video.parent / "output").exists())
        self.analyze.assert_not_called()

    def test_verbosity_conflict_across_subcommand_boundary(self) -> None:
        with self.assertRaises(SystemExit) as result:
            main(["--quiet", "analyze", str(self.video), "--verbose"])
        self.assertEqual(result.exception.code, 2)
        self.answer.assert_not_called()

    def test_json_non_tty_ci_and_yes_bypass_confirmation(self) -> None:
        self.assertEqual(self.cli("--json"), 0)
        self.assertEqual(Path(json.loads(self.stdout.getvalue())["workdir"]).parent,
                         self.cwd / "output")
        self.tty.return_value = False
        self.assertEqual(self.cli(), 0)
        self.tty.return_value = True
        with patch.dict(os.environ, {"CI": "true"}):
            self.assertEqual(self.cli(), 0)
        self.assertEqual(self.cli("-y"), 0)
        self.answer.assert_not_called()

    def test_destination_flags(self) -> None:
        with self.assertRaises(SystemExit) as result:
            self.cli("--out", "exact", "--work-root", "root")
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(self.cli("--out", "exact"), 0)
        self.assertEqual(Path(self.stdout.getvalue().strip()).parent, self.cwd / "exact")
        self.assertEqual(self.cli("--work-root", "root"), 0)
        self.assertEqual(Path(self.stdout.getvalue().splitlines()[-1]).parent.parent,
                         self.cwd / "root")
        self.answer.assert_not_called()

    def test_explicit_work_root_even_with_builtin_value(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text('work_root = "output"\n', encoding="utf-8")
        self.assertEqual(self.cli("--config", str(config)), 0)
        self.answer.assert_not_called()
        config.write_text('content_language = "en"\n', encoding="utf-8")
        self.assertEqual(self.cli("--config", str(config)), 0)
        self.answer.assert_called_once()

    def test_unwritable_ancestor_fails_before_prompt(self) -> None:
        locked = self.cwd / "locked"
        locked.mkdir(mode=0o500)
        self.addCleanup(locked.chmod, 0o700)
        with self.assertRaises(SystemExit) as result:
            self.cli("--out", str(locked / "new" / "job"))
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--out", self.stderr.getvalue())
        self.assertIn("not writable", self.stderr.getvalue())
        self.answer.assert_not_called()
        self.analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main()
