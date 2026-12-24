"""Unit tests for the native Click + GroupedModuleGroup CLI root."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import click
from click.testing import CliRunner

from reachreel.capabilities import create_runtime
from reachreel.cli.root import build_cli, main


class CliRootTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = create_runtime(include_internal=True)
        self.cli, _ = build_cli(self.runtime)
        self.runner = CliRunner()

    def tearDown(self) -> None:
        self.runtime.close()

    def test_studio_coverage_tracks_every_public_command_in_both_languages(self) -> None:
        def leaves(group: click.Group, prefix: str = "") -> list[str]:
            paths = []
            with click.Context(group) as ctx:
                for name in group.list_commands(ctx):
                    command = group.get_command(ctx, name)
                    self.assertIsNotNone(command)
                    if isinstance(command, click.Group):
                        paths.extend(leaves(command, f"{prefix}{name} "))
                    elif not command.hidden:
                        paths.append(prefix + name)
            return paths

        commands = leaves(self.cli)
        docs = Path(__file__).resolve().parents[2] / "docs"
        for language in ("en", "zh-CN"):
            with self.subTest(language=language):
                document = (docs / language / "DESKTOP_ARCHITECTURE.md").read_text(encoding="utf-8")
                section = document.split("### 1.3 ", 1)[1].split("\n#", 1)[0]
                listed = [line.split("`")[1] for line in section.splitlines() if line.startswith("| `")]
                self.assertCountEqual(listed, commands)

    def test_root_exposes_all_public_plugins_and_hides_internal(self) -> None:
        ctx = click.Context(self.cli)
        commands = set(self.cli.list_commands(ctx))
        expected = {
            "status",
            "doctor",
            "analyze",
            "script",
            "voiceover",
            "subtitle",
            "mix",
            "render",
            "check-video",
            "make",
            "plan",
            "run",
            "batch-plan",
            "scan",
            "pick",
            "prepare-post",
            "export",
            "evidence",
            "licenses",
            "edit",
            "suggest-cuts",
            "import",
            "undo",
            "inspect",
            "studio",
            "config",
            "cache",
            "voices",
        }
        self.assertTrue(expected.issubset(commands), f"Missing commands: {expected - commands}")
        self.assertNotIn("audition-segment", commands)
        self.assertNotIn("reel.internal.audition_segment", commands)

    def test_stripped_kit_options_are_rejected(self) -> None:
        res = self.runner.invoke(self.cli, ["status", "/tmp", "--sandbox"])
        self.assertNotEqual(res.exit_code, 0)
        res2 = self.runner.invoke(self.cli, ["status", "/tmp", "--approval-token", "tok"])
        self.assertNotEqual(res2.exit_code, 0)

    def test_status_json_output_via_grouped_module_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job"
            workdir.mkdir()
            res = self.runner.invoke(self.cli, ["status", str(workdir), "--format", "json"])
            self.assertEqual(res.exit_code, 0, msg=res.output)
            payload = json.loads(res.output)
            self.assertEqual(payload["workdir"], str(workdir.resolve()))
            self.assertFalse(payload["complete"])

    def test_inspect_list_describe_and_validate_use_consistent_ids(self) -> None:
        res = self.runner.invoke(self.cli, ["inspect", "list", "--format", "json"])
        self.assertEqual(res.exit_code, 0, msg=res.output)
        payload = json.loads(res.output)
        ids = {item["id"] for item in payload}
        commands = {item["command"] for item in payload}
        self.assertIn("reel.job.status", ids)
        self.assertIn("reel.stage.render", ids)
        self.assertNotIn("reel.internal.audition_segment", ids)
        self.assertIn("status", commands)
        self.assertIn("render", commands)

        for target in ("reel.job.status", "status"):
            desc_res = self.runner.invoke(self.cli, ["inspect", "describe", target, "--format", "json"])
            self.assertEqual(desc_res.exit_code, 0, msg=desc_res.output)
            desc_payload = json.loads(desc_res.output)
            self.assertEqual(desc_payload["id"], "reel.job.status")

        val_res = self.runner.invoke(
            self.cli,
            ["inspect", "validate", "reel.job.status", "--input", "-", "--format", "json"],
            input='{"workdir": "/tmp/job"}',
        )
        self.assertEqual(val_res.exit_code, 0, msg=val_res.output)
        val_alias = self.runner.invoke(
            self.cli,
            ["inspect", "validate", "status", "--input", "-", "--format", "json"],
            input='{"workdir": "/tmp/job"}',
        )
        self.assertEqual(val_alias.exit_code, 0, msg=val_alias.output)

    def test_every_public_example_validates_by_its_runnable_command_path(self) -> None:
        root = self.runner.invoke(self.cli, ["--help"])
        self.assertEqual(root.exit_code, 0, root.output)
        for flag in ("--all-options", "--man"):
            self.assertNotIn(flag, root.output)
        result = self.runner.invoke(self.cli, ["inspect", "list", "--format", "json"])
        self.assertEqual(result.exit_code, 0, result.output)
        commands = json.loads(result.output)
        self.assertIn("voice-profile create", {row["command"] for row in commands})
        for row in commands:
            with self.subTest(command=row["command"]):
                path = row["command"]
                help_result = self.runner.invoke(self.cli, [*path.split(), "--help"])
                self.assertEqual(help_result.exit_code, 0, help_result.output)
                description = self.runner.invoke(self.cli, ["inspect", "describe", path, "--format", "json"])
                self.assertEqual(description.exit_code, 0, description.output)
                self.assertEqual(json.loads(description.output)["id"], row["id"])
                example = self.runtime.registry.get_definition(row["id"]).examples[0].inputs
                check = self.runner.invoke(
                    self.cli, ["inspect", "validate", path, "--input", "-", "--format", "json"],
                    input=json.dumps(example),
                )
                self.assertEqual(check.exit_code, 0, check.output)

    def test_main_entrypoint_version_and_status(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn("reachreel", buf.getvalue().lower())

        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job"
            workdir.mkdir()
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = main(["status", str(workdir), "--format", "json"])
            self.assertEqual(rc2, 0)
            payload = json.loads(buf2.getvalue())
            self.assertEqual(payload["workdir"], str(workdir.resolve()))

    def test_root_global_options_supported_and_documented(self) -> None:
        res = self.runner.invoke(self.cli, ["--help"])
        self.assertEqual(res.exit_code, 0)
        for flag in (
            "--language",
            "--ui-language",
            "--content-language",
            "--voice-language",
            "--config",
            "--verbose",
            "--quiet",
            "--cache-dir",
            "--no-cache",
        ):
            self.assertIn(flag, res.output)

        from unittest.mock import patch

        fake_report = {"ok": True, "checks": []}
        for ui_val in ("zh-CN", "zh", "en"):
            buf = io.StringIO()
            with (
                patch("reachreel.pipeline.diagnostics.doctor_report", return_value=fake_report),
                redirect_stdout(buf),
            ):
                rc = main(["--ui-language", ui_val, "doctor", "--format", "json"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

    def test_ui_language_env_overrides_config_file(self) -> None:
        import os
        from unittest.mock import patch

        from reachreel.i18n import current_language

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text('ui_language = "zh-CN"\n', encoding="utf-8")
            fake_report = {"ok": True, "checks": []}
            with (
                patch.dict(os.environ, {"REACHREEL_LANG": "en"}, clear=False),
                patch("reachreel.pipeline.diagnostics.doctor_report", return_value=fake_report),
                redirect_stdout(io.StringIO()),
            ):
                rc = main(["--config", str(cfg), "doctor", "--format", "json"])
                self.assertEqual(rc, 0)
                self.assertEqual(current_language(), "en")

    def test_cli_returns_nonzero_when_result_ok_is_false(self) -> None:
        from unittest.mock import patch

        fake_report = {"ok": False, "checks": []}
        buf_json = io.StringIO()
        with (
            patch("reachreel.pipeline.diagnostics.doctor_report", return_value=fake_report),
            redirect_stdout(buf_json),
        ):
            rc_json = main(["doctor", "--format", "json"])
        self.assertEqual(rc_json, 1)
        self.assertFalse(json.loads(buf_json.getvalue())["ok"])

        buf_text = io.StringIO()
        with (
            patch("reachreel.pipeline.diagnostics.doctor_report", return_value=fake_report),
            redirect_stdout(buf_text),
        ):
            rc_text = main(["--ui-language", "en", "doctor"])
        self.assertEqual(rc_text, 1)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(buf_text.getvalue())

    def test_completed_job_plan_and_make_skip_all_stages_and_preserve_subtitle_engine(self) -> None:
        from unittest.mock import patch

        from reachreel.pipeline.orchestrator import Pipeline

        self.enterContext(patch("reachreel.core.config.Settings.environment_values", return_value={}))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            video = root / "clip.mp4"
            video.write_bytes(b"video")
            workdir = root / "done_job"
            workdir.mkdir()
            (workdir / "manifest.json").write_text(
                json.dumps({
                    "schema_version": 2,
                    "video": {"path": str(video)},
                    "output": str(workdir / "final.mp4"),
                    "subtitle_engine": "none",
                }),
                encoding="utf-8",
            )
            fake_status = {
                "workdir": str(workdir),
                "complete": True,
                "pending_stages": [],
                "artifacts": {"output": str(workdir / "final.mp4")},
                "qa": {"status": "pass"},
            }
            buf = io.StringIO()
            with (
                patch("reachreel.pipeline.production_service.workdir_status", return_value=fake_status),
                patch.object(Pipeline, "run", side_effect=AssertionError("Pipeline.run must not be called")),
                redirect_stdout(buf),
            ):
                rc = main(["make", str(workdir), "--format", "json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["complete"])
            self.assertEqual(payload["stages_executed"], [])

    def test_cut_completion_and_quality_schema_enums_match_config(self) -> None:
        from reachreel.capabilities.features.production.schemas import MakeInput
        from reachreel.capabilities.features.stages.schemas import AnalyzeInput, RenderInput
        from reachreel.core.config import CUT_COMPLETIONS, QUALITY_PRESETS

        for mode in CUT_COMPLETIONS:
            self.assertEqual(AnalyzeInput(source="a.mp4", cut_completion=mode).cut_completion, mode)
            self.assertEqual(MakeInput(source="a.mp4", cut_completion=mode).cut_completion, mode)
        for preset in QUALITY_PRESETS:
            self.assertEqual(RenderInput(workdir="job", quality=preset).quality, preset)
            self.assertEqual(MakeInput(source="a.mp4", quality=preset).quality, preset)

    def test_check_video_human_renderer_uses_qa_report_from_dict(self) -> None:
        from reachreel.capabilities.features.stages.renderers import render_check_video

        payload = {
            "ok": False,
            "workdir": "/tmp/job",
            "output": "/tmp/job/final.mp4",
            "checks": [
                {"id": "duration", "status": "fail", "message": "Duration drift 3.0s", "details": {}},
            ],
            "summary": {"status": "fail", "pass": 0, "warn": 0, "fail": 1, "exit_code": 1},
            "thresholds": {},
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = render_check_video(payload)
        self.assertEqual(rc, 1)
        self.assertIn("duration", buf.getvalue())
        self.assertIn("Duration drift 3.0s", buf.getvalue())

    def test_scan_json_is_not_corrupted_by_third_party_stdout(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "footage"
            src.mkdir()
            ws = root / "ws"

            def noisy_scan(self_cat, *args, **kwargs):
                print("NOISY LIBRARY STDOUT")
                return SimpleNamespace(summary={"total": 0})

            buf = io.StringIO()
            with (
                patch("reachreel.pipeline.catalog.CatalogPipeline.scan", noisy_scan),
                redirect_stdout(buf),
            ):
                rc = main(["scan", str(src), "--workspace", str(ws), "--basic", "--format", "json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertNotIn("NOISY LIBRARY STDOUT", buf.getvalue())

    def test_make_and_voiceover_accept_advanced_tts_and_mix_options(self) -> None:
        from reachreel.pipeline.production_service import production_overrides

        ctx = click.Context(self.cli)
        make_cmd = self.cli.get_command(ctx, "make")
        vo_cmd = self.cli.get_command(ctx, "voiceover")
        assert make_cmd is not None and vo_cmd is not None

        make_ctx = make_cmd.make_context(
            "make",
            [
                "/tmp/video.mp4",
                "--loudness", "-14.5",
                "--background-music-fade-out", "1.5",
                "--background-music-volume", "0.25",
                "--background-music-reduction", "-18",
                "--original-audio-volume", "0.2",
                "--original-audio-reduction", "-12",
                "--max-speedup", "1.4",
                "--voice-pitch", "1.0",
                "--voice-volume", "1.1",
                "--qwen3-model", "custom-model",
                "--voice-reference-audio", "/tmp/ref.wav",
                "--voice-reference-text", "hello",
                "--tts-temperature", "0.7",
                "--tts-top-p", "0.9",
                "--tts-top-k", "40",
                "--tts-repetition-penalty", "1.1",
                "--tts-seed", "42",
                "--tts-chunk-pause", "0.2",
            ],
        )
        overrides = production_overrides(make_ctx.params)
        self.assertEqual(overrides["loudness"], -14.5)
        self.assertEqual(overrides["bgm_fade_seconds"], 1.5)
        self.assertEqual(overrides["bgm_volume"], 0.25)
        self.assertEqual(overrides["bgm_duck_db"], -18.0)
        self.assertEqual(overrides["ambient_volume"], 0.2)
        self.assertEqual(overrides["ambient_duck_db"], -12.0)
        self.assertEqual(overrides["max_speedup"], 1.4)
        self.assertEqual(overrides["tts_pitch"], 1.0)
        self.assertEqual(overrides["tts_volume"], 1.1)
        self.assertEqual(overrides["qwen3_model"], "custom-model")
        self.assertEqual(overrides["tts_ref_audio"], "/tmp/ref.wav")
        self.assertEqual(overrides["tts_ref_text"], "hello")
        self.assertEqual(overrides["tts_temperature"], 0.7)
        self.assertEqual(overrides["tts_top_p"], 0.9)
        self.assertEqual(overrides["tts_top_k"], 40)
        self.assertEqual(overrides["tts_repetition_penalty"], 1.1)
        self.assertEqual(overrides["tts_seed"], 42)
        self.assertEqual(overrides["tts_chunk_pause_seconds"], 0.2)

        vo_ctx = vo_cmd.make_context(
            "voiceover",
            [
                "/tmp/job",
                "--tts-temperature", "0.7",
                "--tts-top-p", "0.85",
                "--tts-top-k", "30",
                "--tts-repetition-penalty", "1.05",
                "--tts-seed", "7",
                "--tts-chunk-pause", "0.15",
            ],
        )
        vo_overrides = production_overrides(vo_ctx.params)
        self.assertEqual(vo_overrides["tts_temperature"], 0.7)
        self.assertEqual(vo_overrides["tts_chunk_pause_seconds"], 0.15)

    def test_voices_preview_options_and_structured_error_handling(self) -> None:
        from unittest.mock import patch

        captured: dict[str, object] = {}

        def fake_preview(voice, settings, **kwargs):
            captured["voice"] = voice
            captured["speed"] = settings.tts_speed
            captured["instruct"] = settings.tts_instruct
            return 1.25

        buf = io.StringIO()
        with (
            patch("reachreel.engines.tts.preview_voice", side_effect=fake_preview),
            redirect_stdout(buf),
        ):
            rc = main([
                "voices", "--preview", "zf_xiaoxiao",
                "--voice-speed", "0.9",
                "--voice-instructions", "Warm tone",
                "--no-play", "--format", "json",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(captured, {"voice": "zf_xiaoxiao", "speed": 0.9, "instruct": "Warm tone"})
        self.assertTrue(json.loads(buf.getvalue())["ok"])

        err_buf = io.StringIO()
        with (
            patch("reachreel.engines.tts.preview_voice", side_effect=ValueError("Unknown voice: bad_voice")),
            redirect_stdout(err_buf),
        ):
            rc_err = main(["voices", "--preview", "bad_voice", "--no-play", "--format", "json"])
        self.assertEqual(rc_err, 1)
        payload = json.loads(err_buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["voice"], "bad_voice")
        self.assertIn("Unknown voice", payload["error"])

    def test_pick_validates_handoff_mode_and_comma_flags(self) -> None:
        from contextlib import redirect_stderr

        with tempfile.TemporaryDirectory() as tmp:
            cat_dir = Path(tmp) / "cat"
            cat_dir.mkdir()
            stderr = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                rc1 = main(["pick", str(cat_dir), "--handoff-mode", "copy", "--format", "json"])
            self.assertNotEqual(rc1, 0)
            self.assertIn("--handoff-dir", stderr.getvalue())

            stderr2 = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr2):
                rc2 = main(["pick", str(cat_dir), "--handoff-dir", str(Path(tmp) / "out"), "--format", "json"])
            self.assertNotEqual(rc2, 0)
            self.assertIn("--handoff-mode", stderr2.getvalue())

    def test_undo_supports_update_video(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job"
            workdir.mkdir()
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"video")
            (workdir / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "video": {"path": str(video)}}),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with (
                patch("reachreel.pipeline.orchestrator.Pipeline.undo_last_edit", return_value={"restored": True}),
                patch(
                    "reachreel.pipeline.edit_service.apply_pending_stages",
                    return_value=({"executed": ["tts", "render"], "output": str(workdir / "final.mp4")}, 0),
                ) as apply_mock,
                redirect_stdout(buf),
            ):
                rc = main(["undo", str(workdir), "--update-video", "--subtitle-timing", "segments", "--format", "json"])
            self.assertEqual(rc, 0)
            apply_mock.assert_called_once()
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["apply"]["executed"], ["tts", "render"])


if __name__ == "__main__":
    unittest.main()
