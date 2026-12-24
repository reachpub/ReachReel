from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import click

from reachreel.cli.root import build_cli, main
from reachreel.core.util import atomic_write_json
from reachreel.domain.models import NarrationSegment, Scene, VideoInfo
from reachreel.media.scenes import save_scenes
from reachreel.pipeline.orchestrator import Pipeline, workdir_status
from reachreel.pipeline.qa import WARN, Check, QAReport
from reachreel.pipeline.stage_inputs import StageInputs


def _seed_complete_workdir(root: Path) -> tuple[Path, Path]:
    root = root.resolve()
    video = root / "clip.mp4"
    video.write_bytes(b"source-video-bytes")
    workdir = root / "job"
    workdir.mkdir(parents=True, exist_ok=True)
    info = VideoInfo(str(video), 12.0, 1080, 1920, 30.0, True)
    scene = Scene(1, 0.0, 12.0, summary="A calm harbor at sunset.")
    save_scenes(workdir / "scenes.json", info, [scene])

    seg = NarrationSegment(
        id=1,
        scene_ids=[1],
        text="A quiet evening by the water.",
        audio_path=str(workdir / "tts/001.wav"),
        duration=3.0,
        start=0.5,
        end=3.5,
    )
    atomic_write_json(
        workdir / "script.json",
        {
            "content_language": "en",
            "segments": [seg.to_dict()],
            "generation": {"inputs_key": "k1", "segments_key": "orig"},
        },
    )
    atomic_write_json(workdir / "timeline.json", {"segments": [seg.to_dict()]})
    (workdir / "narration.wav").write_bytes(b"wav-narration")
    (workdir / "subtitles.srt").write_text(
        "1\n00:00:00,500 --> 00:00:03,500\nA quiet evening by the water.\n",
        encoding="utf-8",
    )
    (workdir / "subtitles.ass").write_text("[Script Info]\n", encoding="utf-8")
    (workdir / "mix.wav").write_bytes(b"wav-mix")
    (workdir / "final.mp4").write_bytes(b"rendered-final-mp4")
    atomic_write_json(
        workdir / "qa.json",
        {
            "workdir": str(workdir),
            "output": str(workdir / "final.mp4"),
            "summary": {"pass": 10, "warn": 0, "fail": 0},
            "checks": [{"id": str(i), "status": "pass", "message": "ok"} for i in range(10)],
        },
    )

    atomic_write_json(
        workdir / "profile.json",
        {
            "schema_version": 1,
            "inputs_key": "p1",
            "profile": {
                "genre": "scenery",
                "subject": "a calm harbor at sunset",
                "viewer": "anyone scrolling by",
                "intent": "slow down and look",
                "tone": "quiet",
                "narration_strategy": "observe",
                "avoid": ["shot-by-shot inventory"],
                "summary": "A calm harbor at sunset.",
            },
        },
    )

    stage_inputs = StageInputs(workdir, video)
    render_inputs = stage_inputs.capture("render")
    render_inputs["output"] = stage_inputs.rendered_key() or ""
    render_inputs["subtitles.ass"] = stage_inputs.rendered_subtitles_key() or ""
    atomic_write_json(
        workdir / "manifest.json",
        {
            "schema_version": 2,
            "video": {
                "path": str(video),
                "duration": 12.0,
                "width": 1080,
                "height": 1920,
                "fps": 30.0,
                "has_audio": True,
            },
            "workdir": str(workdir),
            "output": str(workdir / "final.mp4"),
            "settings": {
                "vision_model": "qwen2.5vl:7b",
                "llm_model": "qwen2.5:14b",
                "tts_engine": "kokoro",
                "voice": "af_heart",
                "subtitle_model": "mlx-community/whisper-large-v3-turbo",
                "burned_subtitles": True,
            },
            "settings_snapshot": {"content_language": "en"},
            "quality_flags": [],
            "artifact_inputs": {
                "profile": stage_inputs.capture("profile"),
                "vlm": stage_inputs.capture("vlm"),
                "tts": stage_inputs.capture("tts"),
                "subtitles": stage_inputs.capture("subtitles"),
                "mix": stage_inputs.capture("mix"),
                "render": render_inputs,
            },
            "qa": {"pass": 10, "warn": 0, "fail": 0},
        },
    )
    return video, workdir


class WorkdirStatusTests(unittest.TestCase):
    def test_status_reports_complete_workdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            report = workdir_status(workdir)
            self.assertTrue(report["complete"])
            self.assertIsNone(report["next_stage"])
            self.assertIsNone(report["next_command"])
            self.assertTrue(report["video"]["exists"])
            self.assertEqual(report["qa"]["status"], "pass")
            self.assertFalse(report["qa"]["stale"])
            self.assertIn("output", report["artifacts"])
            for entry in report["stages"]:
                self.assertEqual(entry["status"], "ok")

    def test_status_detects_edited_script_and_stale_tts(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            script = json.loads((workdir / "script.json").read_text(encoding="utf-8"))
            script["segments"][0]["text"] = "Updated narration line."
            atomic_write_json(workdir / "script.json", script)

            report = workdir_status(workdir)
            self.assertFalse(report["complete"])
            self.assertTrue(report["script_edited"])
            by_stage = {entry["stage"]: entry["status"] for entry in report["stages"]}
            self.assertEqual(by_stage["script"], "ok")
            self.assertEqual(by_stage["tts"], "stale")
            self.assertEqual(report["next_stage"], "tts")
            self.assertEqual(report["next_command"], f"reachreel voiceover {workdir.resolve()}")

    def test_status_treats_an_unavailable_profile_as_a_finished_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            profile = json.loads((workdir / "profile.json").read_text(encoding="utf-8"))
            profile.pop("profile")
            profile["status"] = "unavailable"
            atomic_write_json(workdir / "profile.json", profile)

            report = workdir_status(workdir)
            by_stage = {entry["stage"]: entry["status"] for entry in report["stages"]}
            self.assertEqual(by_stage["profile"], "ok")
            self.assertTrue(report["complete"])
            self.assertIsNone(report["next_stage"])

    def test_status_detects_stale_qa_when_manifest_qa_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            manifest = json.loads((workdir / "manifest.json").read_text(encoding="utf-8"))
            manifest.pop("qa", None)
            atomic_write_json(workdir / "manifest.json", manifest)

            report = workdir_status(workdir)
            by_stage = {entry["stage"]: entry["status"] for entry in report["stages"]}
            self.assertEqual(by_stage["qa"], "stale")
            self.assertTrue(report["qa"]["stale"])
            self.assertEqual(report["next_stage"], "qa")
            self.assertEqual(report["next_command"], f"reachreel check-video {workdir.resolve()}")

    def test_status_cli_json_and_human_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["status", str(workdir), "--format", "json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["complete"])
            self.assertEqual(payload["workdir"], str(workdir.resolve()))

            text_buf = io.StringIO()
            with redirect_stdout(text_buf), unittest.mock.patch("sys.stdout.isatty", return_value=True):
                rc_text = main(["--ui-language", "en", "status", str(workdir)])
            self.assertEqual(rc_text, 0)
            self.assertIn("ReachReel job status", text_buf.getvalue())
            self.assertIn("State: complete", text_buf.getvalue())
            self.assertIn("voiceover", text_buf.getvalue())
            self.assertIn("check-video", text_buf.getvalue())

    def test_status_cli_rejects_missing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            rc = main(["status", str(missing)])
            self.assertNotEqual(rc, 0)

    def test_status_cli_rejects_redirected_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workdir = root / "job"
            workdir.mkdir()
            outside = root / "script.json"
            atomic_write_json(outside, {})
            (workdir / "script.json").symlink_to(outside)
            errors = io.StringIO()
            with redirect_stderr(errors):
                self.assertEqual(main(["status", str(workdir), "--format", "json"]), 2)
            self.assertEqual(json.loads(errors.getvalue())["code"], "REEL_PATH_ESCAPE")


class RunJsonTests(unittest.TestCase):
    def test_check_video_uses_saved_thresholds_until_config_is_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, workdir = _seed_complete_workdir(root)
            manifest_path = workdir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["settings_snapshot"]["qa_freeze_min_seconds"] = 7.0
            manifest["settings_snapshot"]["voice_profile"] = "removed-narrator"
            manifest["settings_snapshot"]["qa_duration_warn_seconds"] = 1.25
            atomic_write_json(manifest_path, manifest)
            (workdir / "final.mp4").unlink()
            config = root / "config.toml"
            config.write_text("[qa]\nfreeze_min_seconds = 11.0\n", encoding="utf-8")
            with patch("reachreel.pipeline.context.default_config", return_value=config):
                for options, threshold in (([], 7.0), (["--config-path", str(config)], 11.0)):
                    with self.subTest(threshold=threshold), redirect_stdout(io.StringIO()) as stdout:
                        self.assertEqual(main(["check-video", str(workdir), "--format", "json", *options]), 1)
                        thresholds = json.loads(stdout.getvalue())["thresholds"]
                        self.assertEqual(thresholds["freeze_min_seconds"], threshold)
                        self.assertEqual(thresholds["duration_warn_seconds"], 1.25)

    def test_make_previews_stale_stages_when_an_environment_setting_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, workdir = _seed_complete_workdir(Path(tmp))
            info = VideoInfo(str(source), 12.0, 1080, 1920, 30.0, True)
            with (
                patch.dict(os.environ, {"REACHREEL_VISION_MODEL": "another-vlm"}),
                patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
                redirect_stdout(io.StringIO()) as stdout,
            ):
                self.assertEqual(main(["plan", str(workdir), "--format", "json"]), 0)
            plan = json.loads(stdout.getvalue())
            stages = {stage["stage"]: stage["action"] for stage in plan["stages"]}
            self.assertEqual(stages["vlm"], "run")
            self.assertEqual(stages["render"], "run")

    def test_make_previews_render_when_completed_job_changes_subtitle_mode(self):
        self.enterContext(patch("reachreel.core.config.Settings.environment_values", return_value={}))
        with tempfile.TemporaryDirectory() as tmp:
            source, workdir = _seed_complete_workdir(Path(tmp))
            info = VideoInfo(str(source), 12.0, 1080, 1920, 30.0, True)
            with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info), redirect_stdout(
                io.StringIO()
            ) as stdout:
                result = main(["plan", str(workdir), "--subtitle-mode", "selectable", "--format", "json"])
            self.assertEqual(result, 0, stdout.getvalue())
            plan = json.loads(stdout.getvalue())
            stages = [stage["stage"] for stage in plan.get("stages", []) if stage["action"] == "run"]
            self.assertEqual(stages, ["render", "qa"])
            self.assertFalse(plan["render"]["burn_subtitles"])

            with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info), redirect_stdout(
                io.StringIO()
            ) as stdout:
                result = main(["plan", str(workdir), "--subtitle-timing", "segments", "--format", "json"])
            self.assertEqual(result, 0, stdout.getvalue())
            plan = json.loads(stdout.getvalue())
            stages = [stage["stage"] for stage in plan["stages"] if stage["action"] == "run"]
            self.assertEqual(stages, ["subtitles", "render", "qa"])

    def test_make_reports_a_missing_explicit_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, _ = _seed_complete_workdir(Path(tmp))
            config = Path(tmp) / "missing.toml"
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), unittest.mock.patch("sys.stderr", err):
                result = main(["plan", str(source), "--config-path", str(config), "--format", "json"])
            self.assertNotEqual(result, 0, err.getvalue())
            self.assertIn(str(config), err.getvalue())

    def test_parser_accepts_run_json_and_status_json(self):
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            plan_cmd = cli.get_command(ctx, "plan")
            self.assertIsNotNone(plan_cmd)
            run_ctx = plan_cmd.make_context("plan", ["/tmp/video.mp4", "--format", "json"])
            self.assertEqual(run_ctx.params["format"], "json")
            status_cmd = cli.get_command(ctx, "status")
            self.assertIsNotNone(status_cmd)
            status_ctx = status_cmd.make_context("status", ["/tmp/job", "--format", "json"])
            self.assertEqual(status_ctx.params["format"], "json")
        finally:
            runtime.close()

    def test_run_dry_run_json_outputs_pure_plan_without_creating_workdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video")
            info = VideoInfo(str(video), 15.0, 1080, 1920, 30.0, True)

            buf = io.StringIO()
            with (
                patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
                redirect_stdout(buf),
            ):
                rc = main([
                    "plan", str(video), "--workspace", str(root / "jobs"),
                    "--skip-video-check", "--format", "json",
                ])
            self.assertEqual(rc, 0)
            self.assertFalse((root / "jobs").exists())
            plan = json.loads(buf.getvalue())
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["mode"], "full")
            self.assertEqual(Path(plan["workdir"]).parent, (root / "jobs").resolve())
            self.assertFalse(plan["qa"]["enabled"])
            actions = {item["stage"]: item["action"] for item in plan["stages"]}
            self.assertEqual(actions["render"], "run")
            self.assertEqual(actions["qa"], "skip")

    def test_run_json_emits_summary_and_suppresses_human_qa_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_complete_workdir(Path(tmp))
            report = QAReport(
                workdir=str(workdir),
                output=str(workdir / "final.mp4"),
                checks=[Check("duration", WARN, "Slightly off")],
                summary={"pass": 9, "warn": 1, "fail": 0},
            )

            seen_print_qa: list[bool] = []

            def fake_run(self: Pipeline, **kwargs):
                self.executed_stages = ["probe", "vlm", "script", "tts", "subtitles", "mix", "render", "qa"]
                self.burned_subtitles = True
                self.qa_report = report
                seen_print_qa.append(bool(kwargs.get("print_qa", True)))
                return self.output_path

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "run", fake_run),
                redirect_stdout(buf),
            ):
                rc = main([
                    "make", str(workdir),
                    "--only", "check-video", "--fail-on-warning", "--format", "json",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(seen_print_qa, [False])
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["exit_code"], 1)
            self.assertEqual(payload["output"], str((workdir / "final.mp4").resolve()))
            self.assertEqual(payload["qa"]["summary"]["warn"], 1)
            self.assertEqual(payload["stages_executed"][-1], "qa")

    def test_run_json_runtime_error_returns_structured_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video")
            err = io.StringIO()
            with (
                patch.object(Pipeline, "run", side_effect=RuntimeError("Ollama unreachable")),
                redirect_stdout(io.StringIO()),
                unittest.mock.patch("sys.stderr", err),
            ):
                rc = main(["make", str(video), "--workspace", str(root), "--format", "json"])
            self.assertNotEqual(rc, 0)
            self.assertIn("Ollama unreachable", err.getvalue())

    def test_run_review_script_json_includes_next_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video")
            info = VideoInfo(str(video), 10.0, 1080, 1920, 30.0, False)
            scene = Scene(1, 0.0, 10.0, summary="A mountain trail.")

            def fake_run(self: Pipeline, **kwargs):
                save_scenes(self.scenes_path, info, [scene])
                atomic_write_json(
                    self.script_path,
                    {
                        "content_language": "en",
                        "segments": [NarrationSegment(1, [1], "Walking up the trail.").to_dict()],
                    },
                )
                self.script_md_path.write_text("# Script\n", encoding="utf-8")
                atomic_write_json(
                    self.workdir / "profile.json",
                    {"schema_version": 1, "inputs_key": "p1",
                     "profile": {"genre": "scenery", "narration_strategy": "observe",
                                 "summary": "A mountain trail."}},
                )
                inputs = StageInputs(self.workdir, video)
                atomic_write_json(
                    self.manifest_path,
                    {
                        "schema_version": 2,
                        "video": {"path": str(video), "duration": 10.0},
                        "artifact_inputs": {
                            "profile": inputs.capture("profile"),
                            "vlm": inputs.capture("vlm"),
                        },
                    },
                )
                self.executed_stages = ["probe", "profile", "vlm", "script"]
                return self.script_path

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "run", fake_run),
                redirect_stdout(buf),
            ):
                rc = main([
                    "make", str(video), "--workspace", str(root),
                    "--review-script", "--format", "json",
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["review_script"])
            workdir = Path(payload["workdir"])
            self.assertEqual(payload["output"], str((workdir / "script.json").resolve()))
            self.assertIn("script_md", payload["artifacts"])
            self.assertEqual(payload["next_stage"], "tts")
            self.assertEqual(payload["next_command"], f"reachreel voiceover {workdir.resolve()}")


if __name__ == "__main__":
    unittest.main()
