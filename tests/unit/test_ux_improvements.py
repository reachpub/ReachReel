"""Unit tests for CLI UX, JSON purity, portable workdirs, resume, voices, and export."""
from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.contract import describe_cli
from reachreel.cli.main import _overrides, build_parser, main
from reachreel.core.config import Settings
from reachreel.core.util import (
    atomic_write_json,
    display_width,
    find_ffmpeg,
    find_ffprobe,
    media_filename,
    pad_display,
)
from reachreel.domain.models import NarrationSegment, Scene, VideoInfo
from reachreel.i18n import current_language, set_language
from reachreel.languages import resolve_tts_language
from reachreel.media.edit_export import _timeline, _write_fcpxml, _write_xmeml
from reachreel.media.scenes import save_scenes
from reachreel.pipeline.orchestrator import Pipeline, doctor_report, workdir_status
from reachreel.pipeline.qa import _resolve_workdir_file
from reachreel.pipeline.stage_inputs import StageInputs


def _write_silence_wav(path: Path, *, duration_s: float = 1.0, channels: int = 1, rate: int = 48000) -> None:
    frames = int(duration_s * rate)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(channels)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(b"\x00\x00" * frames * channels)


def _seed_post_script_workdir(root: Path, *, delete_source: bool = False) -> tuple[Path, Path]:
    root = root.resolve()
    video = root / "clip.mp4"
    video.write_bytes(b"video-bytes")
    workdir = root / "job"
    workdir.mkdir(parents=True, exist_ok=True)
    info = VideoInfo(str(video), 10.0, 1080, 1920, 30.0, True)
    scene = Scene(1, 0.0, 10.0, summary="A misty waterfall.")
    save_scenes(workdir / "scenes.json", info, [scene])
    seg = NarrationSegment(1, [1], "The mist rises above the river.")
    atomic_write_json(
        workdir / "script.json",
        {
            "content_language": "en",
            "segments": [seg.to_dict()],
            "generation": {"inputs_key": "k1", "segments_key": "orig"},
        },
    )
    atomic_write_json(
        workdir / "profile.json",
        {"schema_version": 1, "inputs_key": "p1",
         "profile": {"genre": "scenery", "narration_strategy": "observe",
                     "summary": "A misty waterfall."}},
    )
    stage_inputs = StageInputs(workdir, video)
    atomic_write_json(
        workdir / "manifest.json",
        {
            "schema_version": 2,
            "video": {
                "path": str(video),
                "duration": 10.0,
                "width": 1080,
                "height": 1920,
                "fps": 30.0,
                "has_audio": True,
            },
            "workdir": str(workdir),
            "output": str(workdir / "final.mp4"),
            "settings": {"tts_engine": "kokoro", "voice": "af_heart"},
            "settings_snapshot": {"content_language": "en"},
            "artifact_inputs": {
                "profile": stage_inputs.capture("profile"),
                "vlm": stage_inputs.capture("vlm"),
            },
        },
    )
    if delete_source:
        video.unlink()
    return video, workdir


class BinaryDiscoveryAndAlignmentTests(unittest.TestCase):
    def test_find_ffmpeg_and_ffprobe_from_env_full(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            fake_ffmpeg = bindir / "ffmpeg"
            fake_ffprobe = bindir / "ffprobe"
            fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_ffprobe.write_text("#!/bin/sh\n", encoding="utf-8")
            with (
                patch.dict("os.environ", {"FFMPEG_FULL": str(fake_ffmpeg)}),
                patch("shutil.which", return_value=None),
            ):
                self.assertEqual(find_ffmpeg(), str(fake_ffmpeg))
                self.assertEqual(find_ffprobe(), str(fake_ffprobe))

    def test_find_ffmpeg_from_installer_bin(self) -> None:
        real_is_file = Path.is_file
        brew_paths = {
            "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg",
            "/opt/homebrew/opt/ffmpeg-full/bin/ffprobe",
            "/usr/local/opt/ffmpeg-full/bin/ffmpeg",
            "/usr/local/opt/ffmpeg-full/bin/ffprobe",
        }

        def is_file(path: Path) -> bool:
            return False if str(path) in brew_paths else real_is_file(path)

        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / ".local" / "share" / "reachreel" / "bin"
            bindir.mkdir(parents=True)
            fake_ffmpeg = bindir / "ffmpeg"
            fake_ffprobe = bindir / "ffprobe"
            fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_ffprobe.write_text("#!/bin/sh\n", encoding="utf-8")
            with (
                patch.dict("os.environ", {}, clear=True),
                patch("pathlib.Path.home", return_value=Path(tmp)),
                patch("pathlib.Path.is_file", is_file),
                patch("shutil.which", return_value=None),
            ):
                self.assertEqual(find_ffmpeg(), str(fake_ffmpeg))
                self.assertEqual(find_ffprobe(), str(fake_ffprobe))

    def test_doctor_report_includes_fix_hints_on_missing_items(self) -> None:
        settings = Settings()
        with (
            patch("reachreel.pipeline.orchestrator.find_ffmpeg", return_value=None),
            patch("reachreel.pipeline.orchestrator.find_ffprobe", return_value=None),
            patch("reachreel.pipeline.orchestrator.ffmpeg_full", return_value=None),
            patch("reachreel.core.util.ffmpeg_filters", return_value=set()),
            patch("urllib.request.urlopen", side_effect=OSError("refused")),
        ):
            report = doctor_report(settings)
        self.assertFalse(report["ok"])
        by_id = {c["id"]: c for c in report["checks"]}
        self.assertEqual(by_id["ffmpeg"]["hint"], "rerun install.sh")
        self.assertEqual(by_id["ffprobe"]["hint"], "rerun install.sh")
        self.assertEqual(by_id["ollama"]["hint"], "ollama serve")

    def test_display_width_and_pad_display_handle_cjk(self) -> None:
        self.assertEqual(display_width("abc"), 3)
        self.assertEqual(display_width("\u5e73\u53f0"), 4)
        padded = pad_display("\u5e73\u53f0", 10)
        self.assertEqual(display_width(padded), 10)
        self.assertTrue(padded.endswith("      "))


class CliFlagsAndJsonPurityTests(unittest.TestCase):
    def test_output_options_use_the_name_for_their_destination(self) -> None:
        parser = build_parser()
        for argv, option, retired in (
            (["export", "job"], "--output-dir", "--out"),
            (["voices", "--preview", "Serena"], "--output-file", "--out"),
            (["licenses", "job"], "--output-file", "--out"),
            (["pick", "catalog"], "--export-for-editing", "--export-edit"),
        ):
            with self.subTest(command=argv[0]):
                parsed = parser.parse_args([*argv, option, "destination"])
                self.assertEqual(getattr(parsed, option[2:].replace("-", "_")), Path("destination"))
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    parser.parse_args([*argv, retired, "destination"])
                self.assertEqual(result.exception.code, 2)

    def test_named_audio_options_update_the_existing_mix_settings(self) -> None:
        parser = build_parser()
        options = (
            ("--background-music", "--bgm", "track.mp3", "bgm_file", "track.mp3"),
            ("--background-music-dir", "--bgm-dir", "music", "bgm_dir", "music"),
            ("--background-music-fade-out", "--bgm-fade", "3", "bgm_fade_seconds", 3.0),
            ("--background-music-volume", "--bgm-volume", "0.3", "bgm_volume", 0.3),
            ("--background-music-reduction", "--bgm-duck-db", "-18", "bgm_duck_db", -18.0),
            ("--original-audio-volume", "--ambient-volume", "0.2", "ambient_volume", 0.2),
            ("--original-audio-reduction", "--ambient-duck-db", "-12", "ambient_duck_db", -12.0),
        )
        for command in ("make", "mix"):
            base = [command, "job"]
            for new, old, raw, key, expected in options:
                with self.subTest(command=command, option=new):
                    self.assertEqual(_overrides(parser.parse_args([*base, new, raw]))[key], expected)
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([*base, old, raw])
                    self.assertEqual(result.exception.code, 2)
            self.assertTrue(parser.parse_args([*base, "--no-background-music"]).no_background_music)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                parser.parse_args([*base, "--no-bgm"])
            self.assertEqual(result.exception.code, 2)
        imported = parser.parse_args(["import", "job", "--background-music", "track.mp3"])
        self.assertEqual(imported.background_music, Path("track.mp3"))

    def test_skip_video_check_uses_the_same_name_across_commands(self) -> None:
        parser = build_parser()
        for command in ("make", "edit", "import"):
            with self.subTest(command=command):
                self.assertTrue(parser.parse_args([command, "job", "--skip-video-check"]).skip_video_check)
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    parser.parse_args([command, "job", "--no-qa"])
                self.assertEqual(result.exception.code, 2)

    def test_video_check_studio_and_prepare_post_options(self) -> None:
        parser = build_parser()
        self.assertTrue(parser.parse_args(["studio", "--open"]).open)
        self.assertEqual(parser.parse_args(["prepare-post", "job"]).workdir, Path("job"))
        self.assertTrue(parser.parse_args(["make", "video.mp4", "--prepare-post"]).prepare_post)
        for command in ("check-video", "make", "edit", "import"):
            with self.subTest(command=command):
                self.assertTrue(parser.parse_args([command, "job", "--fail-on-warning"]).fail_on_warning)
        for argv in (
            ["qa", "job"],
            ["serve"],
            ["package", "job"],
            ["check-video", "job", "--strict"],
            ["make", "video.mp4", "--package"],
            ["make", "video.mp4", "--qa-strict"],
        ):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                parser.parse_args(argv)
            self.assertEqual(result.exception.code, 2)

    def test_edit_and_import_only_offer_interface_language(self) -> None:
        for command in ("edit", "import"):
            with self.subTest(command=command):
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(SystemExit) as result:
                    main([command, "--ui-language", "en", "--help"])
                self.assertEqual(result.exception.code, 0)
                self.assertIn("--ui-language", output.getvalue())
                for option, value in (
                    ("--language", "en"),
                    ("--content-language", "en"),
                    ("--voice-language", "en-US"),
                ):
                    self.assertNotIn(option, output.getvalue())
                    for argv in ([option, value, command, "job"], [command, "job", option, value]):
                        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                            main(argv)
                        self.assertEqual(result.exception.code, 2)

    def test_shared_language_restores_voiceover_following_content(self) -> None:
        parser = build_parser()
        for tag, ui, voice in (("en", "en", "en-US"), ("zh", "zh-CN", "zh-CN")):
            with self.subTest(tag=tag):
                args = parser.parse_args(["make", "video.mp4", "--language", tag])
                settings = Settings.load(
                    overrides=_overrides(args),
                    inherited={"content_language": "en", "tts_language": "en-GB"},
                )
                self.assertEqual((settings.ui_language, settings.content_language, settings.tts_language),
                                 (ui, tag, ""))
                self.assertEqual(resolve_tts_language(content_language=settings.content_language).tag, voice)

    def test_individual_language_flags_override_the_shared_value_independently(self) -> None:
        parser = build_parser()
        for options, expected in (
            (["--ui-language", "zh"], ("zh-CN", "en", "")),
            (["--content-language", "zh"], ("en", "zh", "")),
            (["--voice-language", "en-GB"], ("en", "en", "en-GB")),
        ):
            with self.subTest(options=options):
                args = parser.parse_args([*options, "make", "video.mp4", "--language=en"])
                settings = Settings.load(overrides=_overrides(args))
                self.assertEqual((settings.ui_language, settings.content_language, settings.tts_language),
                                 expected)

    def test_language_changes_reset_only_incompatible_lower_priority_kokoro_voices(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "settings.toml"
            config.write_text('voice = "zf_xiaoxiao"\n', encoding="utf-8")
            args = parser.parse_args(["make", "video.mp4", "--language", "en"])
            settings = Settings.load(config, _overrides(args))
            self.assertEqual(settings.voice, "")
            self.assertEqual(settings.resolved_voice(), "af_heart")

        inherited = {"content_language": "en", "voice": "af_heart,af_bella"}
        self.assertEqual(Settings.load(overrides={"content_language": "en"}, inherited=inherited).voice,
                         "af_heart,af_bella")
        self.assertEqual(Settings.load(overrides={"tts_language": "en-GB"}, inherited=inherited).voice, "")
        self.assertEqual(Settings.load(overrides={"content_language": "zh", "voice": "af_bella"},
                                       inherited=inherited).voice, "af_bella")
        self.assertEqual(Settings.load(overrides={"content_language": "zh"},
                                       inherited={**inherited, "tts_language": "en-US"}).voice,
                         "af_heart,af_bella")
        default_content = Settings.load(overrides={"content_language": "en-GB"},
                                        inherited={"content_language": "zh", "voice": "zf_xiaoni"})
        self.assertEqual((default_content.content_language, default_content.voice), ("zh", "zf_xiaoni"))

    def test_stage_options_match_the_work_the_command_can_do(self) -> None:
        parser = build_parser()
        global_args = describe_cli(parser)["global_arguments"]
        global_flags = {flag for argument in global_args for flag in argument["flags"]}
        self.assertIn("--ui-language", global_flags)
        self.assertTrue({"--language", "--content-language", "--voice-language"}.isdisjoint(global_flags))
        for command, expected, excluded in (
            ("analyze", {"--vision-model", "--content-language"}, {"--llm-model", "--voice", "--subtitle-model"}),
            ("script", {"--llm-model", "--vision-model", "--content-language"}, {"--voice", "--subtitle-model"}),
            ("voiceover", {"--voice", "--voice-engine", "--voice-language"}, {"--vision-model", "--subtitle-model"}),
            ("subtitle", {"--subtitle-model", "--content-language"}, {"--ollama-url", "--voice", "--voice-language"}),
            ("check-video", {"--ui-language"}, {"--language", "--content-language", "--voice-language"}),
        ):
            with self.subTest(command=command):
                arguments = describe_cli(parser, command)["commands"][command]["arguments"]
                options = {flag for argument in arguments for flag in argument["flags"]}
                self.assertLessEqual(expected, options)
                self.assertTrue(excluded.isdisjoint(options), excluded & options)

        for invocation in (["status", "job"], ["check-video", "job"], ["cache", "info"], ["contract"]):
            with self.subTest(invocation=invocation), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["--content-language", "en", *invocation])

    def test_edit_and_import_short_options_use_the_same_destinations(self) -> None:
        parser = build_parser()
        edit = parser.parse_args(["edit", "job", "-s", "3", "-u"])
        self.assertEqual(edit.narration_segment, 3)
        self.assertTrue(edit.update_video)
        self.assertTrue(parser.parse_args(["import", "job", "-u"]).update_video)

    def test_language_flags_localize_help_before_argparse_exits(self) -> None:
        for argv, expected in (
            (["--language=zh", "make", "--help"], "zh-CN"),
            (["make", "--language", "en", "--ui-language=zh-CN", "--help"], "zh-CN"),
            (["--ui-language", "zh", "make", "--ui-language", "en", "--help"], "en"),
        ):
            with self.subTest(argv=argv), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as result:
                main(argv)
            self.assertEqual(result.exception.code, 0)
            self.assertEqual(current_language(), expected)

    def test_retired_language_flags_are_rejected(self) -> None:
        parser = build_parser()
        for argv in (
            ["--lang", "en", "doctor"],
            ["doctor", "--lang=en"],
            ["cache", "info", "--lang", "en"],
            ["doctor", "--tts-language", "en-GB"],
            ["make", "video.mp4", "--language", "en-GB"],
        ):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                parser.parse_args(argv)
            self.assertEqual(result.exception.code, 2)

    def test_contract_lists_current_commands_and_parseable_workflow(self) -> None:
        report = io.StringIO()
        with redirect_stdout(report), patch.object(Pipeline, "__init__", side_effect=AssertionError("Opened a job")):
            self.assertEqual(main(["contract", "--json"]), 0)
        data = json.loads(report.getvalue())
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["commands"]["analyze"]["json_flag"], "--json")
        self.assertIsNone(data["commands"]["studio"]["json_flag"])
        self.assertIn("cache info", data["commands"])
        self.assertEqual(data["commands"]["cache"]["subcommands"], ["info", "clean"])
        self.assertTrue(data["commands"]["cache"]["subcommand_required"])
        steps = data["workflows"]["analyze_and_deliver"]["steps"]
        parser = build_parser()
        args = {"<video>": "video.mp4", "<workdir>": "job", "<scene_id>": "1",
                "<cut_id>": "head", "<preview_file>": "cut-preview.json"}
        for step in steps.values():
            with self.subTest(step=step):
                self.assertTrue(parser.parse_args([args.get(token, token) for token in step["argv"]]).json)
        self.assertFalse(steps["suggest_cuts"]["writes_workdir"])
        self.assertEqual(steps["measure_narration"]["argv"][0], "voiceover")
        self.assertFalse(steps["preview_selection"]["writes_workdir"])
        self.assertTrue(steps["accept_selection"]["writes_workdir"])
        self.assertTrue(steps["qa"]["writes_workdir"])
        self.assertEqual(steps["qa"]["argv"], ["check-video", "<workdir>", "--fail-on-warning", "--json"])

        focused = io.StringIO()
        with redirect_stdout(focused):
            self.assertEqual(main(["contract", "--command", "edit", "--json"]), 0)
        options = json.loads(focused.getvalue())["commands"]["edit"]["arguments"]
        by_name = {option["name"]: option for option in options}
        self.assertEqual(by_name["accept_cut"]["flags"], ["--accept-cut"])
        self.assertEqual(by_name["accept_cut"]["value_count"], 1)
        self.assertTrue(by_name["accept_cut"]["repeatable"])
        self.assertEqual(by_name["dry_run"]["value_count"], 0)

    def test_global_flags_accepted_after_subcommand(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "make", "/tmp/video.mp4", "--ui-language", "zh-CN", "--no-cache",
            "--cache-dir", "/tmp/rr", "--verbose", "--quality", "balanced",
            "--background-music-volume", "0.25", "--loudness", "-16",
        ])
        self.assertEqual(args.ui_language, "zh-CN")
        self.assertTrue(args.no_cache)
        self.assertEqual(args.cache_dir, "/tmp/rr")
        self.assertTrue(args.verbose)
        overrides = _overrides(args)
        self.assertEqual(overrides["quality"], "balanced")
        self.assertEqual(overrides["bgm_volume"], 0.25)
        self.assertEqual(overrides["loudness"], -16.0)

    def test_stage_specific_new_flags(self) -> None:
        parser = build_parser()
        tts_args = parser.parse_args(["voiceover", "/tmp/job", "--max-speedup", "1.4", "--json"])
        self.assertEqual(tts_args.max_speedup, 1.4)
        self.assertTrue(tts_args.json)

        mix_args = parser.parse_args([
            "mix", "/tmp/job", "--background-music-volume", "0.15", "--background-music-reduction", "-18",
            "--original-audio-volume", "0.1", "--original-audio-reduction", "-12", "--loudness", "-15", "--json",
        ])
        self.assertEqual(mix_args.background_music_reduction, -18.0)
        self.assertTrue(mix_args.json)

        exp_args = parser.parse_args(["export", "/tmp/job", "--overwrite", "--json"])
        self.assertTrue(exp_args.overwrite)
        self.assertTrue(exp_args.json)

    def test_voice_engine_option_updates_settings_and_replaces_tts_flag(self) -> None:
        parser = build_parser()
        for invocation in (
            ["make", "video.mp4"],
            ["voiceover", "output/job"],
            ["doctor"],
            ["voices"],
        ):
            with self.subTest(command=invocation[0]):
                arguments = describe_cli(parser, invocation[0])["commands"][invocation[0]]["arguments"]
                options = {flag for argument in arguments for flag in argument["flags"]}
                self.assertIn("--voice-engine", options)
                self.assertNotIn("--tts", options)
                args = parser.parse_args([*invocation, "--voice-engine", "qwen3"])
                self.assertEqual(_overrides(args)["tts_engine"], "qwen3")
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    parser.parse_args([*invocation, "--tts", "qwen3"])
                self.assertEqual(result.exception.code, 2)

    def test_voice_controls_apply_to_run_voiceover_and_preview(self) -> None:
        parser = build_parser()
        for invocation in (["make", "video.mp4"], ["voiceover", "output/job"], ["voices", "--preview", "Serena"]):
            with self.subTest(invocation=invocation):
                args = parser.parse_args([*invocation, "--voice-speed", "0.9", "--voice-instructions", "Warm tone"])
                settings = Settings.load(overrides=_overrides(args))
                self.assertEqual(settings.tts_speed, 0.9)
                self.assertEqual(settings.tts_instruct, "Warm tone")
                for retired in ("--tts-speed=0.9", "--tts-instruct=Warm tone"):
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([*invocation, retired])
                    self.assertEqual(result.exception.code, 2)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
            parser.parse_args(["tts", "output/job"])
        self.assertEqual(result.exception.code, 2)

    def test_advanced_voice_options_map_to_existing_settings_and_replace_old_flags(self) -> None:
        parser = build_parser()
        reference_audio = ("--voice-reference-audio", "--tts-ref-audio", "tts_ref_audio", "voice sample.wav")
        advanced = (
            ("--voice-pitch", "--tts-pitch", "tts_pitch", -1.5),
            ("--voice-volume", "--tts-volume", "tts_volume", 1.15),
            reference_audio,
            ("--voice-reference-text", "--tts-ref-text", "tts_ref_text", "A recorded line."),
        )
        for invocation, options in (
            (["make", "video.mp4"], advanced),
            (["voiceover", "output/job"], advanced),
            (["doctor"], (reference_audio,)),
        ):
            arguments = describe_cli(parser, invocation[0])["commands"][invocation[0]]["arguments"]
            flags = {flag for argument in arguments for flag in argument["flags"]}
            for new, old, key, value in options:
                with self.subTest(command=invocation[0], option=new):
                    self.assertIn(new, flags)
                    args = parser.parse_args([*invocation, new, str(value)])
                    settings = Settings.load(overrides=_overrides(args))
                    self.assertEqual(getattr(settings, key), value)
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([*invocation, f"{old}={value}"])
                    self.assertEqual(result.exception.code, 2)

    def test_scan_and_export_only_accept_the_new_flag_names(self) -> None:
        parser = build_parser()
        for command, option, retired_options, dest in (
            ("scan", "--basic", ("--tier0-only", "--technical-only"), "basic"),
            ("export", "--overwrite", ("--force",), "overwrite"),
            ("export", "--split-narration", ("--narration-mode=track", "--narration-mode=segments"), "split_narration"),
        ):
            with self.subTest(command=command):
                arguments = describe_cli(parser, command)["commands"][command]["arguments"]
                options = {flag for argument in arguments for flag in argument["flags"]}
                self.assertIn(option, options)
                self.assertTrue(getattr(parser.parse_args([command, "/tmp/job", option]), dest))
                self.assertFalse(getattr(parser.parse_args([command, "/tmp/job"]), dest))
                for spelling in retired_options:
                    self.assertNotIn(spelling, options)
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([command, "/tmp/job", spelling])
                    self.assertEqual(result.exception.code, 2)

    def test_edit_and_import_only_accept_the_new_public_names(self) -> None:
        parser = build_parser()
        commands = describe_cli(parser)["commands"]
        self.assertIn("edit", commands)
        self.assertNotIn("tune", commands)
        for command, option_pairs in (
            ("edit", (
                ("--narration-segment", "--segment"),
                ("--segment-start", "--start"),
                ("--voice-speed", "--speed"),
                ("--voice-instructions", "--instruct"),
                ("--voice-volume-db", "--gain-db"),
                ("--remove-ranges", "--cut"),
                ("--keep-ranges", "--keep"),
                ("--update-video", "--apply"),
            )),
            ("import", (("--narration-audio", "--narration"), ("--update-video", "--resume"))),
        ):
            args = describe_cli(parser, command)["commands"][command]["arguments"]
            flags = {flag for argument in args for flag in argument["flags"]}
            self.assertFalse(parser.parse_args([command, "output/job"]).update_video)
            self.assertTrue(parser.parse_args([command, "output/job", "--update-video"]).update_video)
            for new, old in option_pairs:
                with self.subTest(command=command, flag=new):
                    self.assertIn(new, flags)
                    self.assertNotIn(old, flags)
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([command, "output/job", old])
                    self.assertEqual(result.exception.code, 2)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
            parser.parse_args(["tune", "output/job"])
        self.assertEqual(result.exception.code, 2)

    def test_cut_and_narration_commands_reject_retired_option_names(self) -> None:
        parser = build_parser()
        for command, new, old, extra in (
            ("edit", "--cut-suggestions-file=cuts.json", "--cut-preview=cuts.json", ["--accept-cut", "head"]),
            ("evidence", "--cut-suggestions-file=cuts.json", "--cut-preview=cuts.json", ["--cut-id", "head"]),
            ("edit", "--trim-black-edges", "--trim-black", []),
            ("import", "--narration-segment-audio=3=line 3.wav", "--segment-audio=3=line 3.wav", []),
            ("edit", "--skip-segment", "--disable", ["--narration-segment", "3"]),
            ("edit", "--restore-segment", "--enable", ["--narration-segment", "3"]),
            ("edit", "--use-generated-voiceover", "--clear-audio-override", ["--narration-segment", "3"]),
            ("import", "--cut-list=cuts.json", "--cuts=cuts.json", []),
        ):
            with self.subTest(command=command, option=new):
                arguments = describe_cli(parser, command)["commands"][command]["arguments"]
                flags = {flag for argument in arguments for flag in argument["flags"]}
                self.assertIn(new.split("=", 1)[0], flags)
                self.assertEqual(parser.parse_args([command, "output/job", new, *extra]).command, command)
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    parser.parse_args([command, "output/job", old, *extra])
                self.assertEqual(result.exception.code, 2)

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
            parser.parse_args(["edit", "output/job", "--narration-segment", "3", "--skip-segment", "--restore-segment"])
        self.assertEqual(result.exception.code, 2)

    def test_subtitle_mode_and_style_override_saved_preferences(self) -> None:
        parser = build_parser()
        for command in ("make", "render"):
            with self.subTest(command=command):
                base = [command, "/tmp/job"]
                inherited = {"burn_subtitles": False, "subtitle_render": "box"}
                initial = Settings.load(overrides=_overrides(parser.parse_args(base)), inherited=inherited)
                self.assertFalse(initial.burn_subtitles)
                self.assertEqual(initial.subtitle_render, "box")
                for mode, style, burned, stored_style in (
                    ("always-on", "plain", True, "none"),
                    ("selectable", "background", False, "box"),
                ):
                    settings = Settings.load(overrides=_overrides(parser.parse_args([
                        *base, "--subtitle-mode", mode, "--subtitle-style", style,
                    ])), inherited={"burn_subtitles": not burned, "subtitle_render": "outline"})
                    self.assertIs(settings.burn_subtitles, burned)
                    self.assertEqual(settings.subtitle_render, stored_style)

        args = parser.parse_args(["subtitle", "/tmp/job", "--subtitle-style", "outline"])
        self.assertEqual(Settings.load(overrides=_overrides(args)).subtitle_render, "outline")

    def test_new_run_options_use_the_existing_settings(self) -> None:
        parser = build_parser()
        arguments = describe_cli(parser, "make")["commands"]["make"]["arguments"]
        flags = {flag for argument in arguments for flag in argument["flags"]}
        self.assertIn("--video-context", flags)

        args = parser.parse_args([
            "make", "clip.mp4", "--video-context", "A trip to the lake", "--narration-style", "Conversational",
            "--narration-preset", "casual", "--narration-amount", "0.4", "--subtitle-timing", "segments",
            "--subtitle-chars-per-line", "14", "--subtitle-margin-bottom", "220",
            "--subtitle-background-padding", "8", "--rebuild", "--redo-scenes-and-script",
        ])
        overrides = _overrides(args)
        self.assertEqual(overrides["brief"], "A trip to the lake")
        self.assertEqual(overrides["style"], "Conversational")
        self.assertEqual(overrides["style_preset"], "casual")
        self.assertEqual(overrides["narration_density"], 0.4)
        self.assertEqual(overrides["subtitle_max_chars"], 14)
        self.assertEqual(overrides["subtitle_margin_v"], 220)
        self.assertEqual(overrides["subtitle_box_padding"], 8.0)
        self.assertEqual(args.subtitle_timing, "segments")
        self.assertTrue(args.rebuild)
        self.assertTrue(args.redo_scenes_and_script)

    def test_first_batch_rejects_retired_flags(self) -> None:
        parser = build_parser()
        for command, options in (
            ("make", ("--brief=trip", "--style=casual", "--style-preset=oral", "--density=0.5",
                     "--force", "--no-resume", "--asr=none")),
            ("analyze", ("--force",)),
            ("scan", ("--force",)),
            ("prepare-post", ("--brief=trip",)),
            ("subtitle", ("--subtitle-chars=14", "--asr=none")),
            ("make", ("--subtitle-chars=14", "--asr=none")),
            ("render", ("--subtitle-margin-v=36", "--subtitle-box-padding=0")),
            ("import", ("--asr=none",)),
            ("edit", ("--asr=none",)),
        ):
            for option in options:
                with (
                    self.subTest(command=command, option=option),
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as result,
                ):
                    parser.parse_args([command, "clip.mp4", option])
                self.assertEqual(result.exception.code, 2)

    def test_subtitle_contract_uses_only_the_new_option_names(self) -> None:
        parser = build_parser()
        for command in ("make", "render", "subtitle"):
            with self.subTest(command=command):
                arguments = describe_cli(parser, command)["commands"][command]["arguments"]
                options = {flag: argument for argument in arguments for flag in argument["flags"]}
                self.assertIn("--subtitle-style", options)
                self.assertEqual(options["--subtitle-style"]["choices"], ["outline", "background", "plain"])
                if command != "subtitle":
                    self.assertEqual(options["--subtitle-mode"]["choices"], ["always-on", "selectable"])
                retired_flags = ["--subtitle-render=box"]
                if command != "subtitle":
                    retired_flags.append("--no-burn")
                for retired in retired_flags:
                    with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                        parser.parse_args([command, "/tmp/job", retired])
                    self.assertEqual(result.exception.code, 2)

    def test_run_json_guards_stdout_against_third_party_prints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_post_script_workdir(Path(tmp))

            def noisy_run(self: Pipeline, **kwargs):
                print("Creating new KokoroPipeline for language: z")
                self.executed_stages = ["tts", "subtitles", "mix", "render", "qa"]
                self.burned_subtitles = True
                return self.output_path

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "run", noisy_run),
                redirect_stdout(buf),
            ):
                rc = main([
                    "make", str(workdir),
                    "--only", "voiceover,subtitle,mix,render,check-video", "--json",
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["output"], str((workdir / "final.mp4").resolve()))
            self.assertEqual(payload["last_artifact"], str((workdir / "qa.json").resolve()))

    def test_run_only_ending_in_qa_returns_final_mp4_when_render_selected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_post_script_workdir(Path(tmp))
            pipeline = Pipeline(video, Settings(), workdir=workdir)
            with (
                patch.object(Pipeline, "_run_stages"),
                patch.object(Pipeline, "write_review"),
                patch("reachreel.pipeline.qa.run_qa") as mock_qa,
                patch("reachreel.pipeline.qa.attach_to_manifest"),
                patch("reachreel.pipeline.qa.print_report"),
            ):
                mock_qa.return_value = None
                out = pipeline.run(only="render,qa", print_qa=False)
            self.assertEqual(out, pipeline.output_path)

    def test_licenses_rejects_missing_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "not-created"
            with self.assertRaises(SystemExit) as ctx:
                main(["licenses", str(missing)])
            self.assertEqual(ctx.exception.code, 2)
            self.assertFalse(missing.exists())


class ResumeAndPortabilityTests(unittest.TestCase):
    def test_media_filenames_keep_the_source_label_within_portable_limits(self) -> None:
        self.assertEqual(media_filename("Scene: 1", prefix="0001_", suffix=".mp4"), "0001_Scene_ 1.mp4")
        long_name = media_filename("\u754c" * 100, suffix="_narrated.mp4")
        self.assertLessEqual(len(long_name.encode("utf-8")), 255)
        self.assertTrue(long_name.startswith("\u754c"))
        self.assertTrue(long_name.endswith("_narrated.mp4"))

    def test_status_exposes_pending_stages_and_resume_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_post_script_workdir(Path(tmp))
            report = workdir_status(workdir)
            self.assertEqual(report["pending_stages"], ["tts", "subtitles", "mix", "render", "qa"])
            self.assertEqual(report["resume_command"], f"reachreel make {workdir.resolve()}")

    def test_resume_executes_only_pending_stages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_post_script_workdir(Path(tmp))
            captured_only: list[list[str]] = []

            def fake_run(self: Pipeline, **kwargs):
                captured_only.append(list(kwargs.get("only") or []))
                self.executed_stages = list(kwargs.get("only") or [])
                return self.output_path

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "run", fake_run),
                redirect_stdout(buf),
            ):
                rc = main(["make", str(workdir), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(captured_only, [["tts", "subtitles", "mix", "render", "qa"]])
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["stages_executed"], ["tts", "subtitles", "mix", "render", "qa"])

    def test_tts_stage_runs_without_original_source_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_post_script_workdir(Path(tmp), delete_source=True)
            ran: list[bool] = []

            def fake_stage_tts(pipe: Pipeline) -> None:
                info = pipe.load_video()
                self.assertEqual(info.duration, 10.0)
                ran.append(True)

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "stage_tts", fake_stage_tts),
                redirect_stdout(buf),
            ):
                rc = main(["voiceover", str(workdir), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(ran, [True])
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["stage"], "tts")

    def test_relocated_and_copied_workdir_resolves_local_final_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            job_a = root / "job_a"
            job_b = root / "job_b"
            job_a.mkdir()
            job_b.mkdir()
            final_a = job_a / "final.mp4"
            final_b = job_b / "final.mp4"
            final_a.write_bytes(b"mp4-a")
            final_b.write_bytes(b"mp4-b")
            # Moved workdir (original missing)
            resolved_moved = _resolve_workdir_file(job_b, "/old/machine/path/final.mp4", "final.mp4")
            self.assertEqual(resolved_moved, final_b)
            # Copied workdir (original still exists on disk) -> must check job_b, not job_a!
            resolved_copied = _resolve_workdir_file(
                job_b, str(final_a), "final.mp4", prefer_workdir=True
            )
            self.assertEqual(resolved_copied, final_b)

    def test_resume_does_not_force_vlm_cache_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_post_script_workdir(Path(tmp))
            pipeline = Pipeline(video, Settings(), workdir=workdir)
            seen_force: list[bool | None] = []

            def fake_understand(self: Pipeline, *, force: bool | None = None, report=None) -> None:
                seen_force.append(force)

            with (
                patch.object(Pipeline, "prepare_scenes"),
                patch.object(Pipeline, "understand", fake_understand),
                patch.object(Pipeline, "write_manifest"),
            ):
                pipeline.run(only=["vlm"], force_selected=False)
            self.assertEqual(seen_force, [False])

    def test_export_rejects_destination_containing_workdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_post_script_workdir(Path(tmp))
            _write_silence_wav(workdir / "narration.wav", duration_s=1.0)
            (workdir / "subtitles.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            pipeline = Pipeline(video, Settings(), workdir=workdir)
            with patch.object(Pipeline, "_require_current"):
                with self.assertRaises(ValueError):
                    pipeline.export_edit(destination=workdir, overwrite=True)
                with self.assertRaises(ValueError):
                    pipeline.export_edit(destination=workdir.parent, overwrite=True)


class VoicesDryRunAndExportTests(unittest.TestCase):
    def test_voices_output_file_requires_preview(self) -> None:
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as result:
            main(["voices", "--ui-language", "en", "--output-file", "sample.wav"])
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--output-file requires --preview", error.getvalue())

    def test_voices_json_includes_details_and_preview_works(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["voices", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertIn("details", payload)
        self.assertEqual(payload["details"]["zf_xiaoxiao"]["gender"], "female")

        filtered = io.StringIO()
        with redirect_stdout(filtered):
            self.assertEqual(main(["voices", "--voice-engine", "qwen3", "--json"]), 0)
        self.assertEqual(set(json.loads(filtered.getvalue())["voices"]), {"qwen3"})

        with tempfile.TemporaryDirectory() as tmp:
            out_wav = Path(tmp) / "sample.wav"

            def fake_preview(voice, settings, *, text=None, out_wav: Path, explicit_engine: bool = False):
                self.assertEqual(settings.tts_engine, "kokoro")
                self.assertTrue(explicit_engine)
                _write_silence_wav(out_wav, duration_s=1.2)
                return 1.2

            pbuf = io.StringIO()
            with (
                patch("reachreel.engines.tts.preview_voice", fake_preview),
                redirect_stdout(pbuf),
            ):
                prc = main([
                    "voices", "--preview", "zf_xiaoxiao", "--voice-engine", "kokoro", "--output-file", str(out_wav),
                    "--no-play", "--json",
                ])
            self.assertEqual(prc, 0)
            pdata = json.loads(pbuf.getvalue())
            self.assertTrue(pdata["ok"])
            self.assertEqual(pdata["voice"], "zf_xiaoxiao")
            self.assertEqual(pdata["output"], str(out_wav.resolve()))

            # Path traversal in default preview filename must be sanitized inside tempdir.
            seen_paths: list[Path] = []

            def capture_preview(voice, settings, *, text=None, out_wav: Path, explicit_engine: bool = False):
                seen_paths.append(out_wav)
                return 0.5

            tbuf = io.StringIO()
            with (
                patch("reachreel.engines.tts.preview_voice", capture_preview),
                redirect_stdout(tbuf),
            ):
                trc = main(["voices", "--preview", "../../evil/voice", "--no-play", "--json"])
            self.assertEqual(trc, 0)
            self.assertEqual(len(seen_paths), 1)
            self.assertEqual(seen_paths[0].parent.resolve(), Path(tempfile.gettempdir()).resolve())
            self.assertNotIn("..", seen_paths[0].name)

    def test_preview_voice_auto_selects_engine_and_case_insensitive_qwen3(self) -> None:
        from reachreel.engines.tts import preview_voice

        captured: list[tuple[str, str]] = []

        class _FakeEngine:
            def __init__(self, settings: Settings) -> None:
                self.settings = settings

            def synthesize(self, text, out_wav, *, speed=1.0, voice=None, instruct=None):
                captured.append((self.settings.tts_engine, str(voice)))
                return 1.0

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("reachreel.engines.tts.make_engine", side_effect=lambda s: _FakeEngine(s)),
        ):
            # Config defaulted to qwen3, previewing Kokoro voice switches to kokoro.
            preview_voice(
                "zf_xiaoxiao",
                Settings(tts_engine="qwen3"),
                out_wav=Path(tmp) / "a.wav",
            )
            # Lowercase Qwen3 speaker normalizes to canonical case & selects qwen3.
            preview_voice(
                "serena",
                Settings(tts_engine="kokoro"),
                out_wav=Path(tmp) / "b.wav",
            )
        self.assertEqual(captured, [("kokoro", "zf_xiaoxiao"), ("qwen3", "Serena")])

    def test_dry_run_plan_includes_rich_metadata_and_asr_none_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"v")
            info = VideoInfo(str(video), 10.0, 1080, 1920, 30.0, True)
            pipeline = Pipeline(video, Settings(subtitle_preset="douyin"), workdir=Path(tmp) / "job", create_dir=False)
            printed = io.StringIO()
            with patch("reachreel.pipeline.orchestrator.probe_video", return_value=info):
                plan = pipeline.dry_run_plan(None, asr_engine="none", no_bgm=True)
                with redirect_stdout(printed):
                    pipeline.print_dry_run(["tts"])
            self.assertIn("[run ] voiceover", printed.getvalue())
            self.assertEqual(plan["language"]["content"], "zh")
            self.assertEqual(plan["subtitles"]["preset"], "douyin")
            self.assertEqual(plan["models"]["asr"], "none")
            self.assertFalse(plan["bgm"]["enabled"])
            sub_stage = next(s for s in plan["stages"] if s["stage"] == "subtitles")
            self.assertIn("--subtitle-timing segments", sub_stage["note"])

    def test_export_xml_includes_bgm_ambient_stems_and_scene_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / "edit"
            dest.mkdir()
            video = root / "video.mp4"
            video.write_bytes(b"v")
            narration = root / "narration.wav"
            bgm = root / "bgm.wav"
            ambient = root / "ambient.wav"
            _write_silence_wav(narration, duration_s=2.0, channels=1)
            _write_silence_wav(bgm, duration_s=2.0, channels=2)
            _write_silence_wav(ambient, duration_s=2.0, channels=2)

            probe_payload = {
                "streams": [
                    {"codec_type": "video", "avg_frame_rate": "30/1", "nb_frames": "60", "width": 1920, "height": 1080},
                    {"codec_type": "audio", "sample_rate": "48000", "channels": 2, "bits_per_sample": 16},
                ]
            }
            scenes = [
                {"id": 1, "start": 0.0, "end": 1.0, "summary": "Opening view"},
                {"id": 2, "start": 1.0, "end": 2.0, "summary": "Close-up action"},
            ]
            with patch("reachreel.media.edit_export.ffprobe_json", return_value=probe_payload):
                edit = _timeline(video, narration, dest, bgm=bgm, ambient=ambient, scenes=scenes)

            xmeml_path = dest / "timeline.xml"
            fcp_path = dest / "timeline.fcpxml"
            _write_xmeml(xmeml_path, edit)
            _write_fcpxml(fcp_path, edit)

            xroot = ET.parse(xmeml_path).getroot()
            audio_tracks = xroot.findall("./sequence/media/audio/track")
            self.assertEqual(len(audio_tracks), 3)
            self.assertEqual(
                audio_tracks[0].findtext("./clipitem/file/name"),
                "narration.wav",
            )
            self.assertEqual(
                audio_tracks[1].findtext("./clipitem/file/name"),
                "bgm.wav",
            )
            self.assertEqual(
                audio_tracks[2].findtext("./clipitem/file/name"),
                "ambient.wav",
            )
            markers = xroot.findall("./sequence/marker")
            self.assertEqual(len(markers), 2)
            self.assertIn("Scene 2", markers[1].findtext("name") or "")

            froot = ET.parse(fcp_path).getroot()
            connected = froot.findall(".//spine/asset-clip/asset-clip")
            self.assertEqual([c.get("lane") for c in connected], ["-1", "-2", "-3"])
            self.assertEqual([c.get("audioRole") for c in connected], ["dialogue", "music", "effects"])
            fcp_markers = froot.findall(".//spine/asset-clip/marker")
            self.assertEqual(len(fcp_markers), 2)

    def test_make_and_run_help_document_single_job_and_batch_option_scopes(self) -> None:
        previous = current_language()
        self.addCleanup(set_language, previous)
        set_language("en")
        parser = build_parser()
        subparsers = next(
            action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
        )
        make_parser = subparsers.choices["make"]
        groups = {
            group.title: {opt for action in group._group_actions for opt in action.option_strings}
            for group in make_parser._action_groups
        }
        self.assertEqual(
            groups["Single-video / job options"],
            {"--review-script", "--prepare-post", "--only", "--rebuild", "--redo-scenes-and-script"},
        )
        self.assertEqual(
            groups["Saved selection options"],
            {"--source-root", "--keep-clips"},
        )
        make_help = " ".join(make_parser.format_help().split())
        self.assertIn("apply to every clip in the batch", make_help)

        run_help = " ".join(subparsers.choices["run"].format_help().split())
        self.assertIn("pass --config or run scan -> pick -> make", run_help)


if __name__ == "__main__":
    unittest.main()
