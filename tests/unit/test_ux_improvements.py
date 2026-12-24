"""Unit tests for CLI UX, JSON purity, portable workdirs, resume, voices, and export."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import click

from reachreel.cli.root import build_cli, main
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
            patch("reachreel.pipeline.diagnostics.find_ffmpeg", return_value=None),
            patch("reachreel.pipeline.diagnostics.find_ffprobe", return_value=None),
            patch("reachreel.pipeline.diagnostics.ffmpeg_full", return_value=None),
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
    def test_public_cli_commands_and_inspect_contract(self) -> None:
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            names = set(cli.list_commands(ctx))
            for expected in (
                "make", "plan", "run", "batch-plan",
                "analyze", "script", "voiceover", "subtitle", "mix", "render", "check-video",
                "scan", "pick", "edit", "suggest-cuts", "import", "undo",
                "export", "prepare-post", "evidence", "licenses",
                "status", "doctor", "inspect", "studio", "config", "cache", "voices",
            ):
                self.assertIn(expected, names)
            for retired in ("qa", "serve", "package", "tune", "tts", "contract"):
                self.assertNotIn(retired, names)
            self.assertNotIn("audition-segment", names)
        finally:
            runtime.close()

        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["inspect", "list", "--format", "json"]), 0)
        items = json.loads(buf.getvalue())
        ids = {item["id"] for item in items}
        commands = {item["command"] for item in items}
        self.assertIn("reel.job.make", ids)
        self.assertIn("reel.job.plan", ids)
        self.assertIn("reel.job.edit", ids)
        self.assertIn("reel.job.suggest_cuts", ids)
        self.assertIn("make", commands)
        self.assertIn("plan", commands)
        self.assertIn("edit", commands)
        self.assertIn("suggest-cuts", commands)

    def test_output_options_use_destination_path_names(self) -> None:
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            for cmd_name, argv, option, param_key in (
                ("export", ["job"], "--output-dir", "output_dir"),
                ("licenses", ["job"], "--output-path", "output_path"),
                ("pick", ["catalog"], "--export-for-editing", "export_for_editing"),
            ):
                with self.subTest(command=cmd_name):
                    cmd = cli.get_command(ctx, cmd_name)
                    self.assertIsNotNone(cmd)
                    sub = cmd.make_context(cmd_name, [*argv, option, "destination"])
                    self.assertEqual(sub.params[param_key], "destination")
        finally:
            runtime.close()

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
                    "--only", "voiceover,subtitle,mix,render,check-video", "--format", "json",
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
            rc = main(["licenses", str(missing)])
            self.assertNotEqual(rc, 0)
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
        self.enterContext(patch("reachreel.core.config.Settings.environment_values", return_value={}))
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_post_script_workdir(Path(tmp))
            captured_only: list[list[str]] = []
            captured_force_selected: list[bool] = []

            def fake_run(self: Pipeline, **kwargs):
                captured_only.append(list(kwargs.get("only") or []))
                captured_force_selected.append(bool(kwargs.get("force_selected", True)))
                self.executed_stages = list(kwargs.get("only") or [])
                return self.output_path

            buf = io.StringIO()
            with (
                patch.object(Pipeline, "run", fake_run),
                redirect_stdout(buf),
            ):
                rc = main(["make", str(workdir), "--format", "json"])
            self.assertEqual(rc, 0)
            self.assertEqual(captured_only, [["tts", "subtitles", "mix", "render", "qa"]])
            self.assertEqual(captured_force_selected, [False])
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])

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
                rc = main(["voiceover", str(workdir), "--format", "json"])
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
    def test_voices_output_path_requires_preview(self) -> None:
        error = io.StringIO()
        with redirect_stderr(error):
            rc = main(["--ui-language", "en", "voices", "--output-path", "sample.wav"])
        self.assertNotEqual(rc, 0)
        self.assertIn("--output-path requires --preview", error.getvalue())

    def test_voices_json_includes_details_and_preview_works(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["voices", "--format", "json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertIn("details", payload)
        self.assertEqual(payload["details"]["zf_xiaoxiao"]["gender"], "female")

        filtered = io.StringIO()
        with redirect_stdout(filtered):
            self.assertEqual(main(["voices", "--voice-engine", "qwen3", "--format", "json"]), 0)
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
                    "voices", "--preview", "zf_xiaoxiao", "--voice-engine", "kokoro", "--output-path", str(out_wav),
                    "--no-play", "--format", "json",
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
                trc = main(["voices", "--preview", "../../evil/voice", "--no-play", "--format", "json"])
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

    def test_make_and_run_help_render_cleanly(self) -> None:
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            for name, expected in (
                ("make", "--review-script"),
                ("make", "--prepare-post"),
                ("make", "--only"),
                ("make", "--source-root"),
                ("make", "--keep-clips"),
                ("run", "--preset"),
            ):
                with self.subTest(command=name, option=expected):
                    cmd = cli.get_command(ctx, name)
                    self.assertIsNotNone(cmd)
                    help_text = cmd.get_help(click.Context(cmd, info_name=name, parent=ctx))
                    self.assertIn(expected, help_text)
        finally:
            runtime.close()


if __name__ == "__main__":
    unittest.main()
