from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import click

from reachreel.cli.root import build_cli, main
from reachreel.domain.models import VideoInfo
from reachreel.pipeline.context import load_settings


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
        # Settings and media live outside the checkout; keep them inside the test.
        self.data = self.cwd / "platform-data"
        self.enterContext(patch("reachreel.core.config.default_data_root", return_value=self.data))
        self.enterContext(
            patch("reachreel.pipeline.context.default_config_path", return_value=self.cwd / "platform-data" / "config.toml")
        )
        self.analyze = self.enterContext(patch("reachreel.pipeline.orchestrator.Pipeline.prepare_scenes"))
        self.enterContext(patch("reachreel.pipeline.orchestrator.Pipeline.prepare_profile"))
        self.enterContext(patch("reachreel.pipeline.orchestrator.Pipeline.understand"))
        self.enterContext(patch("reachreel.pipeline.orchestrator.Pipeline.write_manifest"))

    def cli(self, *options: str) -> int:
        return main(["analyze", str(self.video), *options])

    def test_workspace_override_uses_settings_string_type(self) -> None:
        settings, _ = load_settings(overrides={"workspace": "parent"}, use_installed=False)
        self.assertEqual(settings.workspace, "parent")

    def test_workspace_is_the_public_option_and_config_key(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text('workspace = "new folder"\n', encoding="utf-8")
        self.assertEqual(self.cli("--config-path", str(config), "--format", "json"), 0)
        # A relative config value resolves against data_root, never the checkout.
        self.assertEqual(Path(json.loads(self.stdout.getvalue())["workdir"]).parent,
                         self.data / "new folder")
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            make_cmd = cli.get_command(ctx, "make")
            self.assertIsNotNone(make_cmd)
            help_text = make_cmd.get_help(click.Context(make_cmd, info_name="make", parent=ctx))
            self.assertIn("--workspace", help_text)
            self.assertNotIn("--work-root", help_text)
        finally:
            runtime.close()

    def test_data_root_moves_the_media_folder(self) -> None:
        config = self.cwd / "settings" / "config.toml"
        config.parent.mkdir()
        elsewhere = self.cwd / "volume"
        config.write_text(
            f'data_root = "{elsewhere}"\nworkspace = "jobs"\n', encoding="utf-8"
        )
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(self.cli("--config-path", str(config), "--format", "json"), 0)
        self.assertEqual(Path(json.loads(stdout.getvalue())["workdir"]).parent,
                         elsewhere / "jobs")

    def test_entry_commands_reject_exact_destination_flags(self) -> None:
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            for command in ("make", "analyze", "scan"):
                cmd = cli.get_command(ctx, command)
                self.assertIsNotNone(cmd)
                for option in ("--out", "--workdir"):
                    with self.subTest(command=command, option=option), self.assertRaises(click.ClickException):
                        cmd.make_context(command, [str(self.video), option, "exact"])
        finally:
            runtime.close()

    def test_scan_rejects_legacy_in_place_option(self) -> None:
        cli, runtime = build_cli()
        try:
            cmd = cli.get_command(click.Context(cli), "scan")
            self.assertIsNotNone(cmd)
            with self.assertRaises(click.ClickException) as result:
                cmd.make_context("scan", [str(self.video.parent), "--in-place"])
            self.assertIn("--in-place", str(result.exception))
        finally:
            runtime.close()

    def test_existing_job_directory_is_a_positional_argument(self) -> None:
        job = self.cwd / "existing"
        job.mkdir()
        (job / "manifest.json").write_text(json.dumps({"video": {"path": str(self.video)}}), encoding="utf-8")
        status = main(["analyze", str(job), "--format", "json"])
        self.assertEqual(status, 0, self.stderr.getvalue())
        self.assertEqual(Path(json.loads(self.stdout.getvalue())["output"]), job / "scenes.json")
        self.stdout.seek(0)
        self.stdout.truncate(0)
        with patch("reachreel.pipeline.orchestrator.Pipeline.run", return_value=job / "script.json") as run:
            self.assertEqual(main(["make", str(job), "--only", "script", "--format", "json"]), 0)
        self.assertEqual(run.call_args.kwargs["only"], ["script"])
        self.assertEqual(Path(json.loads(self.stdout.getvalue())["output"]), job / "script.json")
        self.assertFalse((self.cwd / "output").exists())

    def test_existing_jobs_keep_saved_settings_until_a_config_is_passed(self) -> None:
        config = self.cwd / "config.toml"
        config.write_text('content_language = "zh"\n', encoding="utf-8")
        job = self.cwd / "existing"
        job.mkdir()
        (job / "manifest.json").write_text(json.dumps({
            "video": {"path": str(self.video)},
            "settings_snapshot": {"content_language": "en"},
        }), encoding="utf-8")
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            for options, language in (([], "en"), (["--config-path", str(config)], "zh")):
                with self.subTest(language=language), redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(main(["plan", str(job), "--format", "json", *options]), 0)
                    self.assertEqual(json.loads(stdout.getvalue())["language"]["content"], language)

    def test_first_run_with_missing_scenes_suggests_analysis_from_video(self) -> None:
        rc = main(["make", str(self.video), "--workspace", "root", "--only", "script", "--format", "json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("analyze", self.stderr.getvalue())

    def test_dry_run_preserves_the_filesystem(self) -> None:
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            rc = main(["plan", str(self.video), "--only", "probe", "--format", "json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(self.stdout.getvalue())["dry_run"])
        self.assertFalse((self.cwd / "output").exists())

    def test_make_uses_a_stable_job_for_the_same_video_and_settings(self) -> None:
        info = VideoInfo(str(self.video), 1.0, 720, 480, 30.0, False)
        plans = []
        with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
            for options in ([], [], ["--content-language", "en"]):
                with redirect_stdout(io.StringIO()) as stdout:
                    result = main(["plan", str(self.video), "--format", "json", *options])
                self.assertEqual(result, 0, stdout.getvalue())
                plans.append(json.loads(stdout.getvalue()))
        self.assertEqual(plans[0]["workdir"], plans[1]["workdir"])
        self.assertNotEqual(plans[0]["workdir"], plans[2]["workdir"])
        self.assertRegex(Path(plans[0]["workdir"]).name, r"^clip_[0-9a-f]{16}$")
        self.assertFalse(Path(plans[0]["workdir"]).exists())

    def test_workspace_selects_the_parent_without_a_prompt(self) -> None:
        self.assertEqual(self.cli("--workspace", "root", "--format", "json"), 0)
        job = Path(json.loads(self.stdout.getvalue())["workdir"])
        self.assertEqual(job.parent, self.cwd / "root")
        self.assertRegex(job.name, r"^clip_\d{8}_\d{6}$")


if __name__ == "__main__":
    unittest.main()
