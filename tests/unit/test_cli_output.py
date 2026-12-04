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
        # Settings and media live outside the checkout; keep them inside the test.
        self.data = self.cwd / "platform-data"
        self.enterContext(patch("reachreel.core.config.default_data_root", return_value=self.data))
        self.enterContext(
            patch("reachreel.cli.main.default_config_path", return_value=self.cwd / "platform-data" / "config.toml")
        )
        self.answer = self.enterContext(patch("builtins.input", return_value=""))
        self.analyze = self.enterContext(patch("reachreel.cli.main.Pipeline.prepare_scenes"))
        self.enterContext(patch("reachreel.cli.main.Pipeline.prepare_profile"))
        self.enterContext(patch("reachreel.cli.main.Pipeline.understand"))
        self.enterContext(patch("reachreel.cli.main.Pipeline.write_manifest"))

    def cli(self, *options: str) -> int:
        return main(["--ui-language", "en", "analyze", str(self.video), *options])

    def test_workspace_override_uses_settings_string_type(self) -> None:
        args = build_parser().parse_args(["make", str(self.video), "--workspace", "parent"])
        self.assertEqual(_settings(args).workspace, "parent")

    def test_workspace_is_the_public_option_and_config_key(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text('workspace = "new folder"\n', encoding="utf-8")
        self.assertEqual(self.cli("--config", str(config), "--json"), 0)
        # A relative config value resolves against data_root, never the checkout.
        self.assertEqual(Path(json.loads(self.stdout.getvalue())["workdir"]).parent,
                         self.data / "new folder")
        self.stdout.seek(0)
        self.stdout.truncate(0)
        with self.assertRaises(SystemExit):
            main(["--ui-language", "en", "make", "--help"])
        self.assertIn("--workspace", self.stdout.getvalue())
        self.assertNotIn("--work-root", self.stdout.getvalue())

    def test_data_root_moves_the_media_folder(self) -> None:
        config = self.cwd / "settings" / "config.toml"
        config.parent.mkdir()
        elsewhere = self.cwd / "volume"
        config.write_text(
            f'data_root = "{elsewhere}"\nworkspace = "jobs"\n', encoding="utf-8"
        )
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(self.cli("--config", str(config), "--json"), 0)
        self.assertEqual(Path(json.loads(stdout.getvalue())["workdir"]).parent,
                         elsewhere / "jobs")
        self.answer.assert_not_called()

    def test_entry_commands_reject_exact_destination_flags(self) -> None:
        parser = build_parser()
        for command in ("make", "analyze", "scan"):
            for option in ("--out", "--workdir"):
                with self.subTest(command=command, option=option), self.assertRaises(SystemExit) as result:
                    parser.parse_args([command, str(self.video), option, "exact"])
                self.assertEqual(result.exception.code, 2)

    def test_scan_rejects_legacy_in_place_option(self) -> None:
        with self.assertRaises(SystemExit) as result:
            build_parser().parse_args(["scan", str(self.video.parent), "--in-place"])
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--in-place", self.stderr.getvalue())

    def test_existing_job_directory_is_a_positional_argument(self) -> None:
        job = self.cwd / "existing"
        job.mkdir()
        (job / "manifest.json").write_text(json.dumps({"video": {"path": str(self.video)}}), encoding="utf-8")
        try:
            status = main(["analyze", str(job)])
        except SystemExit as exc:
            status = exc.code
        self.assertEqual(status, 0, self.stderr.getvalue())
        self.assertEqual(Path(self.stdout.getvalue().strip()), job / "scenes.json")
        with patch("reachreel.cli.main.Pipeline.run", return_value=job / "script.json") as run:
            self.assertEqual(main(["make", str(job), "--only", "script"]), 0)
        self.assertEqual(run.call_args.kwargs["only"], ["script"])
        self.assertEqual(Path(self.stdout.getvalue().splitlines()[-1]), job / "script.json")
        self.assertFalse((self.cwd / "output").exists())
        self.answer.assert_not_called()

    def test_existing_jobs_keep_saved_settings_until_a_config_is_passed(self) -> None:
        installed_module = self.cwd / "src/reachreel/cli/main.py"
        installed_module.parent.mkdir(parents=True)
        (self.cwd / "install.sh").touch()
        config = self.cwd / "config.toml"
        config.write_text('content_language = "zh"\n', encoding="utf-8")
        job = self.cwd / "existing"
        job.mkdir()
        (job / "manifest.json").write_text(json.dumps({
            "video": {"path": str(self.video)},
            "settings_snapshot": {"content_language": "en"},
        }), encoding="utf-8")
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        with (
            patch("reachreel.cli.main.__file__", str(installed_module)),
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
        ):
            for options, language in (([], "en"), (["--config", str(config)], "zh")):
                with self.subTest(language=language), redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(main(["make", str(job), "--dry-run", "--json", *options]), 0)
                    self.assertEqual(json.loads(stdout.getvalue())["language"]["content"], language)

    def test_first_run_with_missing_scenes_suggests_analysis_from_video(self) -> None:
        self.assertEqual(main(["--ui-language", "en", "make", str(self.video), "--workspace", "root",
                               "--only", "script", "--json"]), 1)
        result = json.loads(self.stdout.getvalue())
        self.assertIn(f"reachreel analyze {self.video} --workspace {self.cwd / 'root'}", result["error"])

    def test_automatic_directory_cannot_reuse_a_different_video(self) -> None:
        workdir = self.cwd / "parent" / "clip_20261203_123456"
        workdir.mkdir(parents=True)
        (workdir / "manifest.json").write_text(json.dumps({"video": {"path": __file__}}), encoding="utf-8")
        with (
            patch("reachreel.cli.main.Pipeline.default_workdir_name", return_value=workdir.name),
            self.assertRaises(SystemExit) as result,
        ):
            self.cli("--workspace", "parent")
        self.assertEqual(result.exception.code, 2)
        self.assertIn("different video", self.stderr.getvalue())
        self.answer.assert_not_called()

    def test_dry_run_preserves_the_filesystem(self) -> None:
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            rc = main(["make", str(self.video), "--dry-run", "--only", "probe", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(self.stdout.getvalue())["dry_run"])
        self.assertFalse((self.cwd / "output").exists())
        self.answer.assert_not_called()

    def test_make_uses_a_stable_job_for_the_same_video_and_settings(self) -> None:
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        plans = []
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            for options in ([], [], ["--language", "en"]):
                with redirect_stdout(io.StringIO()) as stdout:
                    result = main(["make", str(self.video), "--dry-run", "--json", *options])
                self.assertEqual(result, 0, stdout.getvalue())
                plans.append(json.loads(stdout.getvalue()))
        self.assertEqual(plans[0]["workdir"], plans[1]["workdir"])
        self.assertNotEqual(plans[0]["workdir"], plans[2]["workdir"])
        self.assertFalse(Path(plans[0]["workdir"]).exists())

    def test_tty_default_prints_paths_and_quiet_still_confirms(self) -> None:
        self.assertEqual(self.cli("-q"), 0)
        self.assertIn(str(self.video), self.stderr.getvalue())
        self.assertIn(str(self.data / "output/clip_"), self.stderr.getvalue())
        self.assertIn("[Y/n]", self.stderr.getvalue())
        self.answer.assert_called_once()
        self.assertTrue(Path(self.stdout.getvalue().strip()).parent.is_dir())

    def test_analyze_logs_source_path_and_leaves_stdout_for_the_result(self) -> None:
        with self.assertLogs("reachreel", level="INFO") as logs:
            self.assertEqual(self.cli("--yes"), 0)
        self.assertIn(f"Shot detection + frame analysis · {self.video}", "\n".join(logs.output))
        self.assertEqual(Path(self.stdout.getvalue().strip()).name, "scenes.json")

    def test_data_root_inside_the_footage_prompts_with_default_no(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text(f'data_root = "{self.video.parent}"\n', encoding="utf-8")
        with chdir(self.video.parent), self.assertRaises(SystemExit) as result:
            self.cli("--config", str(config))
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
                         self.data / "output")
        self.tty.return_value = False
        self.assertEqual(self.cli(), 0)
        self.tty.return_value = True
        with patch.dict(os.environ, {"CI": "true"}):
            self.assertEqual(self.cli(), 0)
        self.assertEqual(self.cli("-y"), 0)
        self.answer.assert_not_called()

    def test_workspace_selects_the_parent_without_a_prompt(self) -> None:
        self.assertEqual(self.cli("--workspace", "root"), 0)
        job = Path(self.stdout.getvalue().strip()).parent
        self.assertEqual(job.parent, self.cwd / "root")
        self.assertRegex(job.name, r"^clip_\d{8}_\d{6}$")
        self.answer.assert_not_called()

    def test_explicit_workspace_even_with_builtin_value(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text('workspace = "output"\n', encoding="utf-8")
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
            self.cli("--workspace", str(locked / "new"))
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--workspace", self.stderr.getvalue())
        self.assertIn("not writable", self.stderr.getvalue())
        self.answer.assert_not_called()
        self.analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main()
