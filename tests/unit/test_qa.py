import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import click
import numpy as np

from reachreel.cli.root import build_cli, main
from reachreel.core.config import Settings, settings_to_dict
from reachreel.domain.cuts import build_keep_cuts
from reachreel.pipeline.context import resolve_workdir_context
from reachreel.pipeline.orchestrator import (
    STAGE_ORDER,
    _flag_stage,
    parse_only,
    review_stages,
)
from reachreel.pipeline.qa import (
    Check,
    QAReport,
    QAThresholds,
    _cut_audio_alignment,
    _cut_frame_timing,
    _parse_astats,
    compare_narration_subtitles,
    parse_srt,
    subtitle_margin_status,
)


class QATests(unittest.TestCase):
    def test_join_audio_reports_quiet_windows_without_claiming_timing(self) -> None:
        cuts = build_keep_cuts([(0, 1), (2, 3)], 3)
        quiet_source = np.full(1920, .000025)
        quiet_output = np.full(3840, .000025)
        loud_output = np.random.default_rng(451).normal(0, .1, 3840)
        for output, expected in ((quiet_output, "pass"), (loud_output, "warn")):
            with (
                self.subTest(status=expected),
                patch("reachreel.pipeline.qa._cut_audio_samples", side_effect=[quiet_source, output] * 2),
            ):
                check = _cut_audio_alignment(Path("source.mp4"), Path("final.mp4"), cuts)
                self.assertEqual(check.status, expected)
                self.assertEqual(check.details["measured_windows"], 0)
                self.assertEqual(check.details["quiet_windows"], 2 if expected == "pass" else 0)

    def test_cut_frame_timing_keeps_a_frame_immediately_before_the_join(self) -> None:
        cuts = build_keep_cuts([(0, 1), (2, 3)], 3)
        source_pts = [0, 969_000, 999_988, 2_010_000, 2_040_000]
        output_pts = [0, 969_000, 999_989, 1_000_000, 1_040_000]
        with patch("reachreel.pipeline.qa._decoded_pts_us", side_effect=[source_pts, output_pts]):
            check = _cut_frame_timing(Path("source.mp4"), Path("final.mp4"), cuts)
        self.assertEqual(check.status, "pass")
        self.assertEqual(check.details["clips"][0]["observed_frames"], 3)

    def test_parse_srt(self):
        content = (
            "1\n00:00:01,000 --> 00:00:03,500\n第一行\n第二行\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\n下一句\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.srt"
            path.write_text(content, encoding="utf-8")
            cues = parse_srt(path)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0]["start"], 1.0)
        self.assertAlmostEqual(cues[0]["end"], 3.5)
        self.assertEqual(cues[0]["lines"], ["第一行", "第二行"])
        self.assertAlmostEqual(cues[1]["start"], 4.0)

    def test_report_exit_code(self):
        report = QAReport(
            workdir="/tmp",
            output="/tmp/final.mp4",
            checks=[Check("x", "pass", "ok")],
            summary={"pass": 1, "warn": 0, "fail": 0, "status": "pass", "exit_code": 0},
        )
        self.assertEqual(report.exit_code(), 0)
        self.assertEqual(report.exit_code(strict=True), 0)

        warn = QAReport(
            workdir="/tmp",
            output="/tmp/final.mp4",
            checks=[Check("x", "warn", "hmm")],
            summary={"pass": 0, "warn": 1, "fail": 0, "status": "warn", "exit_code": 0},
        )
        self.assertEqual(warn.exit_code(), 0)
        self.assertEqual(warn.exit_code(strict=True), 1)

        fail = QAReport(
            workdir="/tmp",
            output="/tmp/final.mp4",
            checks=[Check("x", "fail", "bad")],
            summary={"pass": 0, "warn": 0, "fail": 1, "status": "fail", "exit_code": 1},
        )
        self.assertEqual(fail.exit_code(), 1)

    def test_settings_snapshot_is_json_serializable(self):
        data = settings_to_dict(Settings())
        json.dumps(data)
        self.assertNotIn("bgm_root_resolved", data)
        self.assertEqual(data["vision_model"], "qwen3-vl:8b-instruct")

    def test_stage_commands_are_registered(self):
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            for command in ("script", "voiceover", "subtitle", "mix", "render", "check-video", "licenses"):
                cmd = cli.get_command(ctx, command)
                self.assertIsNotNone(cmd, f"Missing command: {command}")
            make_cmd = cli.get_command(ctx, "make")
            self.assertIsNotNone(make_cmd)
            sub = make_cmd.make_context("make", ["/tmp/video.mp4", "--skip-video-check", "--fail-on-warning"])
            self.assertTrue(sub.params["skip_video_check"])
            self.assertTrue(sub.params["fail_on_warning"])
        finally:
            runtime.close()

    def test_licenses_command_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "bgm_metadata": {
                    "file": "calm.mp3",
                    "title": "Calm",
                    "license": "CC0-1.0",
                }
            }
            (Path(tmp) / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8")
            code = main(["licenses", tmp])
            self.assertEqual(code, 0)
            text = (Path(tmp) / "licenses.md").read_text(encoding="utf-8")
            custom_output = Path(tmp) / "reports" / "music-credits.md"
            self.assertEqual(main(["licenses", tmp, "--output-path", str(custom_output)]), 0)
            self.assertEqual(custom_output.read_text(encoding="utf-8"), text)
        self.assertIn("Calm", text)
        self.assertIn("CC0-1.0", text)

    def test_cache_commands_are_registered(self):
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            cache_cmd = cli.get_command(ctx, "cache")
            self.assertIsNotNone(cache_cmd)
            self.assertIsNotNone(cache_cmd.get_command(click.Context(cache_cmd), "info"))
            clean_cmd = cache_cmd.get_command(click.Context(cache_cmd), "clean")
            self.assertIsNotNone(clean_cmd)
            clean_ctx = clean_cmd.make_context("clean", ["--preview"])
            self.assertTrue(clean_ctx.params["preview"])

            make_cmd = cli.get_command(ctx, "make")
            preset = make_cmd.make_context("make", ["/tmp/video.mp4", "--subtitle-preset", "douyin"])
            self.assertEqual(preset.params["subtitle_preset"], "douyin")
            run_en = make_cmd.make_context("make", ["/tmp/video.mp4", "--content-language", "en"])
            self.assertEqual(run_en.params["content_language"], "en")
            review = make_cmd.make_context("make", ["/tmp/video.mp4", "--review-script"])
            self.assertTrue(review.params["review_script"])

            doctor_cmd = cli.get_command(ctx, "doctor")
            doc_ctx = doctor_cmd.make_context("doctor", ["--format", "json"])
            self.assertEqual(doc_ctx.params["format"], "json")
            doc_en = doctor_cmd.make_context(
                "doctor", ["--voice-engine", "kokoro", "--voice", "bf_emma"]
            )
            self.assertEqual(doc_en.params["voice_engine"], "kokoro")
            self.assertEqual(doc_en.params["voice"], "bf_emma")

            mix_cmd = cli.get_command(ctx, "mix")
            mix_ctx = mix_cmd.make_context("mix", ["/tmp/workdir", "--background-music-fade-out", "3"])
            self.assertEqual(mix_ctx.params["background_music_fade_out"], 3.0)
        finally:
            runtime.close()

    def test_every_subcommand_help_renders(self):
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            self.assertIn("reachreel", cli.get_help(ctx).lower())
            names = cli.list_commands(ctx)
            self.assertTrue(names)
            for name in names:
                with self.subTest(subcommand=name):
                    cmd = cli.get_command(ctx, name)
                    self.assertIsNotNone(cmd)
                    sub_ctx = click.Context(cmd, info_name=name, parent=ctx)
                    self.assertIn(name, cmd.get_help(sub_ctx))
        finally:
            runtime.close()

    def test_manifest_render_settings_are_reused_by_stage_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "work"
            workdir.mkdir()
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"stub")
            manifest = {
                "video": {"path": str(video)},
                # The old partial snapshot must not win over render_settings.
                "settings_snapshot": {"output_height": 1080, "quality": "small", "preset": "medium"},
                "render_settings": {
                    "output_height": 720,
                    "quality": "balanced",
                    "subtitle_size": 44,
                    "subtitle_preset": "douyin",
                    "subtitle_size_unit": "px",
                    "subtitle_layout": "ass",
                    "burn_subtitles": True,
                },
            }
            (workdir / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            _, _, reused, _ = resolve_workdir_context(workdir)
            self.assertEqual(reused.output_height, 720)
            self.assertEqual(reused.quality, "balanced")
            self.assertEqual(reused.subtitle_size, 44)
            self.assertEqual(reused.subtitle_preset, "douyin")

            # CLI overrides still win over the manifest.
            _, _, overridden, _ = resolve_workdir_context(
                workdir, overrides={"output_height": 480, "quality": "high"}
            )
            self.assertEqual(overridden.output_height, 480)
            self.assertEqual(overridden.quality, "high")
            self.assertEqual(overridden.subtitle_size, 44)

    def test_review_stages_stops_at_script(self):
        self.assertEqual(review_stages(STAGE_ORDER), ["probe", "profile", "vlm", "script"])
        self.assertEqual(review_stages(["probe", "script", "tts"]), ["probe", "script"])
        with self.assertRaises(ValueError):
            review_stages(["probe", "tts"])

    def test_subtitle_margin_status_uses_preset(self):
        status, details = subtitle_margin_status(
            {"left": 100, "right": 100, "top": 0, "bottom": 1500},
            width=1080,
            height=1920,
            settings={"subtitle_preset": "douyin"},
            thresholds=QAThresholds(),
        )
        self.assertEqual(details["limits"], {"left": 80, "right": 80, "bottom": 280})
        self.assertEqual(details["preset"], "douyin")
        self.assertEqual(status, "pass")

    def test_quality_flag_stage_mapping(self):
        self.assertEqual(_flag_stage("vlm.scene_failed"), "vlm")
        self.assertEqual(_flag_stage("tts.segment_failed"), "tts")
        self.assertEqual(_flag_stage("asr.fallback"), "subtitles")
        self.assertEqual(_flag_stage("qa.warn"), "qa")
        self.assertEqual(_flag_stage("unknown"), "")

    def test_parse_only(self):
        self.assertEqual(parse_only("analyze,script"), ["profile", "vlm", "script"])
        self.assertEqual(parse_only("script, analyze"), ["profile", "vlm", "script"])
        self.assertEqual(parse_only("subtitle"), ["subtitles"])
        self.assertEqual(parse_only("voiceover,subtitle"), ["tts", "subtitles"])
        self.assertEqual(parse_only("check-video,render"), ["render", "qa"])
        self.assertEqual(parse_only("tts,profile,vlm", allow_internal=True), ["profile", "vlm", "tts"])
        for retired in ("vlm", "vlm,script", "scenes", "tts", "timeline", "qa", "subtitles", "analyze,tts"):
            with self.subTest(retired=retired), self.assertRaises(ValueError):
                parse_only(retired)
        self.assertEqual(parse_only("all"), STAGE_ORDER)
        self.assertIsNone(parse_only(None))
        with self.assertRaises(ValueError):
            parse_only("bogus")

    def test_run_dry_run_and_only_flags(self):
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            plan_cmd = cli.get_command(ctx, "plan")
            self.assertIsNotNone(plan_cmd)
            sub = plan_cmd.make_context("plan", ["/tmp/video.mp4", "--only", "analyze,script"])
            self.assertEqual(sub.params["only"], "analyze,script")
        finally:
            runtime.close()

    def test_qa_config_table(self):
        content = (
            "[qa]\n"
            "freeze_min_seconds = 5.0\n"
            "lufs_warn_delta = 1.5\n"
            "skip_subtitle_pixels = true\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(content, encoding="utf-8")
            settings = Settings.load(path)
        self.assertEqual(settings.qa_freeze_min_seconds, 5.0)
        self.assertEqual(settings.qa_lufs_warn_delta, 1.5)
        self.assertTrue(settings.qa_skip_subtitle_pixels)
        snapshot = settings_to_dict(settings)
        thresholds = QAThresholds.from_settings(snapshot)
        self.assertEqual(thresholds.freeze_min_seconds, 5.0)
        self.assertTrue(thresholds.skip_subtitle_pixels)

    def test_parse_astats(self):
        text = (
            "[Parsed_astats_0] Overall\n"
            "[Parsed_astats_0] Peak level dB: -0.001856\n"
            "[Parsed_astats_0] Flat factor: 0.000000\n"
            "[Parsed_astats_0] Peak count: 2000.000000\n"
            "[Parsed_astats_0] Number of samples: 48000\n"
        )
        stats = _parse_astats(text)
        self.assertAlmostEqual(stats["Peak level dB"], -0.001856)
        self.assertEqual(stats["Peak count"], 2000.0)
        self.assertEqual(stats["Number of samples"], 48000.0)

    def test_subtitle_margin_status(self):
        settings = {
            "subtitle_margin_left": 50,
            "subtitle_margin_right": 50,
            "subtitle_margin_v": 36,
        }
        thresholds = QAThresholds()
        ok = {"left": 100, "top": 10, "right": 900, "bottom": 450}
        status, _ = subtitle_margin_status(
            ok, width=1000, height=500, settings=settings, thresholds=thresholds
        )
        self.assertEqual(status, "pass")
        warn = {"left": 40, "top": 10, "right": 900, "bottom": 450}
        status, details = subtitle_margin_status(
            warn, width=1000, height=500, settings=settings, thresholds=thresholds
        )
        self.assertEqual(status, "warn")
        self.assertIn("left", details["violations"])
        fail = {"left": 0, "top": 10, "right": 1000, "bottom": 500}
        status, _ = subtitle_margin_status(
            fail, width=1000, height=500, settings=settings, thresholds=thresholds
        )
        self.assertEqual(status, "fail")

    def test_compare_narration_subtitles(self):
        segments = [
            {"id": 1, "text": "第一句。第二句。", "start": 0.8, "end": 3.5},
        ]
        cues = [
            {"start": 0.8, "end": 2.0, "text": "第一句。", "lines": ["第一句。"]},
            {"start": 2.0, "end": 3.5, "text": "第二句。", "lines": ["第二句。"]},
        ]
        result = compare_narration_subtitles(segments, cues)
        self.assertEqual(result["text_mismatches"], [])
        self.assertEqual(result["missing_segments"], [])
        self.assertEqual(result["timing_mismatches"], [])

        cues[1]["text"] = "第二句话。"
        result = compare_narration_subtitles(segments, cues)
        self.assertEqual(len(result["text_mismatches"]), 1)


if __name__ == "__main__":
    unittest.main()
