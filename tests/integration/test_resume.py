"""Exercise stage handoffs with generated media and deterministic model responses."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np

from reachreel.cli.root import main
from reachreel.core.config import Settings
from reachreel.core.util import (
    atomic_write_json,
    ffmpeg_bin,
    ffmpeg_full,
    ffprobe_duration,
    ffprobe_json,
    find_ffmpeg,
    find_ffprobe,
    read_json,
    run,
    sha1_file,
)
from reachreel.domain.models import NarrationSegment
from reachreel.generation.script import generate_script
from reachreel.i18n import current_language, set_language
from reachreel.media.audio import mix_audio
from reachreel.media.render import render
from reachreel.pipeline.qa import (
    QAThresholds,
    _cut_sample_images,
    subtitle_margin_status,
    subtitle_pixel_bounds,
)
from reachreel.pipeline.stage_inputs import StageInputs


@unittest.skipUnless(os.environ.get("REACHREEL_INTEGRATION") == "1", "set REACHREEL_INTEGRATION=1")
@unittest.skipUnless(find_ffmpeg() and find_ffprobe(), "FFmpeg is required")
class ResumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmpdir = tempfile.TemporaryDirectory(prefix="reachreel-resume-")
        cls.addClassCleanup(tmpdir.cleanup)
        cls.root = Path(tmpdir.name).resolve()
        cls.source = cls.root / "source clip.mp4"
        cls.voice = cls.root / "voice.wav"
        cls.revised_voice = cls.root / "revised.wav"
        run(
            [
                ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                "testsrc2=size=320x180:rate=24:duration=6",
                "-c:v", "libx264", "-preset", "ultrafast", cls.source,
            ],
            timeout=30,
        )
        run(
            [
                ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                "sine=frequency=500:sample_rate=48000:duration=3", "-c:a", "pcm_s16le",
                cls.revised_voice,
            ],
            timeout=30,
        )
        run(
            [
                ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                "sine=sample_rate=48000:duration=3", "-c:a", "pcm_s16le", cls.voice,
            ],
            timeout=30,
        )

    def setUp(self) -> None:
        tmpdir = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(tmpdir.cleanup)
        self.job = Path(tmpdir.name) / "new job"
        self.say_config = self.job.parent / "say.toml"
        self.say_config.write_text('tts_engine = "say"\n', encoding="utf-8")
        self.addCleanup(set_language, current_language())

        def generate_script(*args, **kwargs) -> list[NarrationSegment]:
            return [NarrationSegment(1, [1], "A pattern moves across the screen.")]

        def synthesize(_engine, text: str, out_wav: Path, *, speed: float) -> float:
            wav = self.revised_voice if text == "Manually revised narration." else self.voice
            shutil.copyfile(wav, out_wav)
            return 3.0

        synthesize_patch = patch(
            "reachreel.engines.tts.SayEngine.synthesize", autospec=True, side_effect=synthesize,
        )
        self.addCleanup(synthesize_patch.stop)
        self.synthesize = synthesize_patch.start()
        analysis_patch = patch(
            "reachreel.engines.vlm.analyze_scene",
            return_value={"summary": "A moving test pattern."},
        )
        self.addCleanup(analysis_patch.stop)
        self.analyze_scene = analysis_patch.start()
        # The whole-video profile needs a live Ollama, so it is unavailable here,
        # exactly as it is on a CI runner without the model server.
        profile_patch = patch(
            "reachreel.pipeline.orchestrator.analyze_profile", autospec=True, return_value=None,
        )
        self.addCleanup(profile_patch.stop)
        profile_patch.start()
        mocks = (
            patch("reachreel.cli.root.setup_logging"),
            patch("reachreel.pipeline.context.default_config", return_value=None),
            patch("reachreel.core.config.default_data_root", return_value=self.job.parent / "data-root"),
            patch("reachreel.pipeline.orchestrator.generate_script", side_effect=generate_script),
            patch("reachreel.engines.tts.SayEngine.language"),
        )
        for mock in mocks:
            self.addCleanup(mock.stop)
            mock.start()

    def cli(self, *args: str | Path, expected: int = 0) -> str:
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                exit_code = main(["--ui-language", "en", "--no-cache", *[str(arg) for arg in args]])
            except SystemExit as exc:
                exit_code = exc.code
        self.assertEqual(
            exit_code,
            expected,
            f"reachreel {args}\n{output.getvalue()}\n{errors.getvalue()}",
        )
        return output.getvalue().strip() if expected == 0 else (output.getvalue() + "\n" + errors.getvalue()).strip()

    def job_cli(self, command: str, source: Path, job: Path, *options: str | Path) -> str:
        if (job / "manifest.json").is_file() or (job / "scenes.json").is_file():
            return self.cli(command, job, *options)
        with (
            patch("reachreel.pipeline.context.default_workdir_name", return_value=job.name),
            patch("reachreel.pipeline.orchestrator.Pipeline.default_workdir_name", return_value=job.name),
            patch("reachreel.pipeline.production_service.make_job_name", return_value=job.name),
        ):
            return self.cli(command, source, "--workspace", job.parent, *options)

    def start_script(self, *stage_options: str | Path) -> str:
        return self.job_cli(
            "make", self.source, self.job,
            "--content-language", "en", "--voice-engine", "say", *stage_options,
        )

    def _recorded_output(self) -> Path:
        return Path(read_json(self.job / "manifest.json")["output"])

    def test_analyze_saves_elapsed_seconds_and_later_stages_preserve_it(self) -> None:
        manifest = self.job / "manifest.json"
        with patch("reachreel.pipeline.orchestrator.perf_counter",
                   side_effect=[0, 7.25, 10, 10.125, 20, 23.5]):
            first = json.loads(self.job_cli("analyze", self.source, self.job, "--format", "json"))
            self.assertEqual(first.get("elapsed_seconds"), 7.25)
            self.assertEqual(read_json(manifest).get("analysis_elapsed_seconds"), 7.25)

            repeated = json.loads(self.cli("analyze", self.job, "--format", "json"))
            self.assertEqual(repeated["elapsed_seconds"], 0.125)
            self.assertEqual(read_json(manifest)["analysis_elapsed_seconds"], 0.125)

            self.cli("make", self.job, "--only", "analyze,script")
            self.assertEqual(read_json(manifest)["analysis_elapsed_seconds"], 3.5)

    def _render_job(self) -> Path:
        self.start_script("--only", "analyze,script")
        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.cli("mix", self.job, "--no-bgm")
        self.cli("render", self.job, "--subtitle-mode", "selectable")
        return self._recorded_output()

    def test_imported_subtitles_survive_deferred_options_and_layout_changes(self) -> None:
        self._render_job()
        self.cli("make", self.job, "--only", "probe", "--subtitle-chars-per-line", "32")
        edited = self.job.parent / "edited.srt"
        edited.write_text("1\n00:00:00,100 --> 00:00:02,000\nManual words\n\n", encoding="utf-8")
        for options in ((), ("--subtitle-preset", "douyin")):
            with self.subTest(options=options):
                self.cli("import", self.job, "--subtitles-path", edited)
                path = self.job / "subtitles.srt"
                before = path.read_bytes()
                self.assertIn(b"Manual words", before)
                summary = json.loads(self.cli("make", self.job, *options, "--skip-video-check", "--format", "json"))
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(summary["stages_executed"], ["render"])

    def test_imported_voice_fulfils_pending_tts(self) -> None:
        self._render_job()
        manifest = self.job / "manifest.json"
        atomic_write_json(manifest, {**read_json(manifest), "pending_settings_stages": ["tts", "mix", "render", "qa"]})
        self.cli("import", self.job, "--narration-audio-path", self.revised_voice)
        audio = self.job / "narration.wav"
        before = sha1_file(audio)
        self.assertNotIn("tts", read_json(manifest)["pending_settings_stages"])
        summary = json.loads(self.cli("make", self.job, "--skip-video-check", "--format", "json"))
        self.assertNotIn("tts", summary["stages_executed"])
        self.assertEqual(sha1_file(audio), before)

    def test_render_only_preserves_mix_loudness_until_remix(self) -> None:
        self._render_job()
        manifest = self.job / "manifest.json"
        before = sha1_file(self.job / "mix.wav")
        actual = read_json(manifest)["render_settings"]["loudness"]
        self.cli("make", self.job, "--only", "render", "--loudness", "-18")
        saved = read_json(manifest)
        self.assertEqual(sha1_file(self.job / "mix.wav"), before)
        self.assertEqual(saved["settings_snapshot"]["loudness"], -18)
        self.assertIn("mix", saved["pending_settings_stages"])
        self.assertEqual(saved["render_settings"]["loudness"], actual)
        self.cli("make", self.job, "--skip-video-check")
        self.assertEqual(read_json(manifest)["render_settings"]["loudness"], -18)
        self.assertNotEqual(sha1_file(self.job / "mix.wav"), before)

        from reachreel.pipeline.edit_service import update_settings

        update_settings(self.job, {"loudness": -17})
        self.assertEqual(read_json(manifest)["render_settings"]["loudness"], -18)
        self.cli("make", self.job, "--skip-video-check")
        self.assertEqual(read_json(manifest)["render_settings"]["loudness"], -17)

    def test_threshold_change_rechecks_only_qa_once(self) -> None:
        self._render_job()
        self.cli("check-video", self.job)
        path = self.job / "manifest.json"
        saved = read_json(path)
        saved["settings_snapshot"]["data_root"] = str(self.job.parent / "previous-root")
        atomic_write_json(path, saved)
        cfg = self.job.parent / "check.toml"
        cfg.write_text("[qa]\nduration_fail_seconds = 0.125\n", encoding="utf-8")
        for expected in (["qa"], []):
            result = self.cli("make", self.job, "--config-path", cfg, "--format", "json")
            summary = json.loads(result)
            self.assertEqual(summary["stages_executed"], expected)
            self.assertIsNone(summary["next_stage"])
            self.assertEqual(read_json(self.job / "qa.json")["thresholds"]["duration_fail_seconds"], 0.125)

    def test_first_check_uses_recovered_source_duration(self) -> None:
        from reachreel.pipeline.qa import check_video

        self._render_job()
        path = self.job / "manifest.json"
        data = read_json(path)
        del data["video"]
        atomic_write_json(path, data)
        scenes = read_json(self.job / "scenes.json")
        scenes["video"]["duration"] += 8
        atomic_write_json(self.job / "scenes.json", scenes)
        # Keep the analysis revision consistent with the reconstructed job.
        inputs = StageInputs(self.job, self.source)
        for stage, captured in data["artifact_inputs"].items():
            if "scenes.json" in captured:
                captured["scenes.json"] = inputs.capture(stage)["scenes.json"]
        atomic_write_json(path, data)
        for _ in range(2):
            report = check_video(self.job)
            self.assertIn(("duration_match", "fail"), [(c.id, c.status) for c in report.checks])
            self.assertEqual(report.exit_code(), 1)
        self.assertEqual(read_json(path)["video"], scenes["video"])

    def test_resume_keeps_artifacts_and_keys_when_diagnostics_change(self) -> None:
        from reachreel.capabilities import create_runtime
        from reachreel.capabilities.outcomes import ExecutionObserver, execution_run
        from reachreel.core.progress import use_progress_sink

        movie = self._render_job()
        self.cli("check-video", self.job)
        manifest = self.job / "manifest.json"
        before = manifest.read_bytes()
        artifacts = [movie, self.job / "qa.json", self.job / "script.json",
                     self.job / "subtitles.srt", self.job / "mix.wav", self.job / "timeline.json"]
        digests = [sha1_file(path) for path in artifacts]

        def keys():
            inputs = StageInputs(self.job, self.source)
            return {stage: inputs.capture(stage) for stage in ("vlm", "script", "tts", "subtitles", "mix", "render")}

        original = keys()
        self.synthesize.reset_mock()
        self.analyze_scene.reset_mock()
        for observed in (False, True):
            with self.subTest(observed=observed), contextlib.ExitStack() as stack:
                runtime = create_runtime(outcome_observers=(ExecutionObserver(),) if observed else ())
                stack.callback(runtime.close)
                stack.enter_context(execution_run("worker"))
                if observed:
                    stack.enter_context(use_progress_sink(lambda done, total: None))
                result = runtime.call("reel.job.make", {"source": str(self.job), "skip_video_check": True})
                self.assertEqual(result["stages_executed"], [])
                self.assertEqual(manifest.read_bytes(), before)
                self.assertEqual(keys(), original)
                self.assertEqual([sha1_file(path) for path in artifacts], digests)
        self.analyze_scene.assert_not_called()
        self.synthesize.assert_not_called()

    def test_hard_subtitles_fit_inside_narrow_portrait_margins(self) -> None:
        if not ffmpeg_full():
            self.skipTest("FFmpeg with libass is required")
        self.job.mkdir()
        subtitles = self.job / "subtitles.srt"
        for name, language, width, height, line in (
            ("portrait-cjk", "zh", 432, 768, "溪流中石头上的青苔随水流晃动。"),
            ("portrait-english", "en", 432, 768, "Water flows around the stones on the riverbed."),
            ("portrait-cjk-legacy", "zh", 432, 768, "溪流中石头上的青苔随水流晃动。"),
            ("portrait-unbreakable", "en", 432, 768, "W" * 20),
            ("portrait-fullwidth-punctuation", "zh", 432, 768, "！" * 20),
            ("large-portrait-cjk", "zh", 1080, 1920, "溪流中石头上的青苔随水流晃动。"),
            ("landscape-unbreakable", "en", 960, 540, "W" * 20),
        ):
            with self.subTest(name=name):
                source = self.job / f"{name}-source.mp4"
                run([
                    ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                    f"color=black:s={width}x{height}:r=24:d=3",
                    "-c:v", "libx264", "-preset", "ultrafast", source,
                ], timeout=30)
                content = f"1\n00:00:00,250 --> 00:00:02,750\n{line}\n"
                subtitles.write_text(content, encoding="utf-8")
                output = self.job / f"{name}.mp4"
                unicode_wrap = (
                    patch("reachreel.media.render._supports_unicode_wrap", return_value=False)
                    if name == "portrait-cjk-legacy" else contextlib.nullcontext()
                )
                with unicode_wrap:
                    self.assertTrue(render(
                        video=source, audio=self.voice, subtitles=subtitles, out=output,
                        settings=Settings(content_language=language, preset="ultrafast"),
                    ))
                frame = run([
                    ffmpeg_bin(), "-hide_banner", "-ss", "1", "-i", output,
                    "-vf", "bbox=min_val=20,metadata=print", "-frames:v", "1", "-f", "null", "-",
                ], timeout=30)
                actual = {
                    axis: int(pixel)
                    for axis, pixel in re.findall(r"lavfi\.bbox\.(x[12]|y[12])=(\d+)", frame.stderr)
                }
                self.assertIn("x1", actual, "The subtitle must be visible in the encoded video")
                self.assertGreaterEqual(actual["x1"], 44)
                self.assertGreaterEqual(width - 1 - actual["x2"], 44)
                ass = subtitles.with_suffix(".ass")
                measured = subtitle_pixel_bounds(
                    subtitles, width=width, height=height, duration=3, settings={}, ass_path=ass,
                )
                self.assertIsNotNone(measured)
                status, _ = subtitle_margin_status(
                    measured, width=width, height=height, settings={}, thresholds=QAThresholds(),
                )
                self.assertEqual(status, "pass", measured)
                event = ass.read_text(encoding="utf-8").splitlines()[-1]
                self.assertTrue(event.startswith("Dialogue: 0,0:00:00.25,0:00:02.75,"))
                rendered_text = event.split(",", 9)[-1]
                self.assertEqual(re.sub(r"^\{\\fscx\d+\}", "", rendered_text).replace("\u200b", ""), line)
                if width > 432:
                    self.assertEqual(rendered_text, line)
                if name == "portrait-fullwidth-punctuation":
                    self.assertIn("\u200b", rendered_text)
                    self.assertNotIn(r"\fscx", rendered_text)
                self.assertEqual(subtitles.read_text(encoding="utf-8"), content)

    def test_applying_an_edit_with_no_enabled_narration_renders_without_subtitles(self) -> None:
        self.start_script("--only", "analyze,script", "--no-bgm")
        self.cli("edit", self.job, "--segment-id", "1", "--no-enabled", "--update-video", "--subtitle-timing", "segments", "--fail-on-warning")
        segment, = read_json(self.job / "timeline.json")["segments"]
        self.assertFalse(segment["enabled"])
        self.assertEqual((self.job / "subtitles.srt").read_text(encoding="utf-8").strip(), "")
        self.assertTrue((self._recorded_output()).is_file())
        self.assertEqual(read_json(self.job / "qa.json")["summary"]["status"], "pass")
        self.synthesize.assert_not_called()

    def test_generated_empty_script_resumes_and_delivers_without_synthesis(self) -> None:
        with patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]) as generate:
            self.start_script("--only", "analyze", "--no-bgm")
            self.cli("edit", self.job, "--keep-ranges", "0.000-0.800")
            self.cli("script", self.job)
            script = read_json(self.job / "script.json")
            self.assertEqual(script["segments"], [])
            self.assertEqual(script["generation"]["status"], "no_grounded_narration")
            status = json.loads(self.cli("status", self.job, "--format", "json"))
            self.assertEqual(status["next_stage"], "tts")
            self.cli("make", self.job, "--subtitle-timing", "segments", "--fail-on-warning")
        generate.assert_called_once()
        self.synthesize.assert_not_called()
        self.assertEqual(read_json(self.job / "timeline.json")["segments"], [])
        self.assertEqual((self.job / "subtitles.srt").read_text(encoding="utf-8").strip(), "")
        self.assertTrue((self._recorded_output()).is_file())
        with wave.open(str(self.job / "mix.wav"), "rb") as mix:
            self.assertEqual(mix.getnframes(), 38_400)
            self.assertFalse(any(mix.readframes(mix.getnframes())))
        self.assertEqual(read_json(self.job / "qa.json")["summary"]["status"], "pass")
        status = json.loads(self.cli("status", self.job, "--format", "json"))
        self.assertTrue(status["complete"])
        self.assertEqual(status["narration_status"], "no_grounded_narration")

    def test_mix_with_ducked_music_preserves_the_requested_edit_duration(self) -> None:
        narration = self.job.parent / "test-narration.wav"
        music = self.job.parent / "test-music.wav"
        target = 7.716
        for path, frequency, duration, audio_filter in (
            (narration, 550, 8.216, "volume=0:enable='gte(t,2.7)'"),
            (music, 230, target, "anull"),
        ):
            run([
                ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                f"sine=frequency={frequency}:sample_rate=48000:duration={duration}",
                "-af", audio_filter, str(path),
            ], timeout=30)
        mixed = self.job.parent / "test-mix.wav"
        mix_audio(
            video=self.source, narration_wav=narration, bgm_wav=music, out_wav=mixed,
            duration=target, has_ambient=False, settings=Settings(),
        )
        self.assertAlmostEqual(ffprobe_duration(mixed), target, places=3)

    def test_cut_render_keeps_vfr_join_and_delayed_ambient_on_the_edit_clock(self) -> None:
        source = self.job.parent / "offset-vfr.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=6",
            "-itsoffset", "0.6", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4.9",
            "-vf", "select='eq(n,0)+eq(n,5)+eq(n,7)+eq(n,10)+eq(n,14)+eq(n,15)+eq(n,20)+eq(n,21)+gte(n,24)'",
            "-fps_mode:v", "passthrough", "-output_ts_offset", "3", "-c:v", "libx264", "-c:a", "aac", str(source),
        ], timeout=30)
        self.job_cli("make", source, self.job, "--content-language", "en", "--voice-engine", "say", "--only", "analyze")
        self.cli("edit", self.job, "--keep-ranges", "0.180-0.460,0.580-3.940")
        with patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]):
            self.cli("script", self.job)
        self.cli(
            "make", self.job, "--subtitle-timing", "segments", "--no-bgm",
            "--quality", "high", "--skip-video-check",
        )
        final = self._recorded_output()
        ffprobe = find_ffprobe()
        assert ffprobe is not None
        decoded = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames",
                       "-show_entries", "frame=pts_time", "-of", "json", str(final)], timeout=30)
        times = [round(float(frame["pts_time"]), 3) for frame in json.loads(decoded.stdout)["frames"]]
        self.assertEqual(times[:7], [0.000, .112, .237, .280, .325, .533, .575])

        def frame_error(source_indices: list[int], output_indices: list[int]) -> float:
            # The render is lossy, so compare decoded pictures with the same
            # thumbnail yardstick QA uses instead of exact frame hashes.
            expected = _cut_sample_images(source, source_indices)
            actual = _cut_sample_images(final, output_indices)
            return float(np.abs(expected.astype(np.int16) - actual).mean())

        self.assertLess(frame_error(list(range(1, 8)), list(range(7))), 9.0)
        self.assertLess(frame_error([78], [len(times) - 1]), 9.0)
        qa = json.loads(self.cli("check-video", self.job, "--format", "json"))
        frame_check = next((check for check in qa["checks"] if check["id"] == "cut_frame_timing"), None)
        self.assertIsNotNone(frame_check, "QA must report measured cut frame timing")
        assert frame_check is not None
        self.assertEqual(frame_check["status"], "pass")
        first, second = frame_check["details"]["clips"]
        self.assertAlmostEqual(first["source_first_pts"], 5 / 24, places=5)
        self.assertAlmostEqual(first["source_last_pts"], 10 / 24, places=5)
        self.assertAlmostEqual(second["source_first_pts"], 14 / 24, places=5)
        self.assertAlmostEqual(second["output_first_pts"], .280, places=5)
        self.assertAlmostEqual(second["source_last_pts"], 94 / 24, places=5)
        decoded_audio = self.job.parent / "final-audio.wav"
        run([ffmpeg_bin(), "-v", "error", "-i", str(final), "-map", "0:a:0",
             "-c:a", "pcm_s16le", str(decoded_audio)], timeout=30)
        with wave.open(str(self.job / "mix.wav"), "rb") as mix:
            self.assertEqual(mix.getnframes(), 174_720)
        for path in (self.job / "mix.wav", decoded_audio):
            with self.subTest(track=path.name), wave.open(str(path), "rb") as track:
                samples = memoryview(track.readframes(track.getnframes())).cast("h")
                onset = next(index // track.getnchannels() for index, sample in enumerate(samples) if abs(sample) > 100)
                self.assertAlmostEqual(onset / track.getframerate(), .300, delta=.015)

        shifted = self.job.parent / "shifted.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", final,
            "-vf", "settb=AVTB,setpts='PTS+if(eq(N,3),18000,0)'",
            "-fps_mode:v", "passthrough", "-enc_time_base:v", "1:90000",
            "-c:v", "libx264", "-c:a", "copy", shifted,
        ], timeout=30)
        flipped = self.job.parent / "flipped.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", final, "-vf", "hflip",
            "-fps_mode:v", "passthrough", "-enc_time_base:v", "1:90000",
            "-c:v", "libx264", "-c:a", "copy", flipped,
        ], timeout=30)
        local_change = self.job.parent / "local-change.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", final,
            "-vf", "drawbox=x=40:y=24:w=72:h=42:color=white:t=fill:enable='eq(n,4)'",
            "-fps_mode:v", "passthrough", "-enc_time_base:v", "1:90000",
            "-c:v", "libx264", "-c:a", "copy", local_change,
        ], timeout=30)
        # Record the deliberately faulty encode as current to exercise QA past the stale-file gate.
        def replace_render(path: Path) -> None:
            path.replace(final)
            manifest = read_json(self.job / "manifest.json")
            manifest["artifact_inputs"]["render"]["output"] = StageInputs(self.job, source).rendered_key()
            atomic_write_json(self.job / "manifest.json", manifest)

        replace_render(flipped)
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["cut_frame_timing"]["status"], "pass")
        content = checks["cut_frame_content"]
        self.assertEqual(content["status"], "fail")
        self.assertEqual(content["details"]["first_mismatch"]["clip_id"], 1)
        self.assertEqual(content["details"]["first_mismatch"]["output_pts"], 0.0)
        verified_content = next(check for check in qa["checks"] if check["id"] == "cut_frame_content")
        self.assertEqual(verified_content["status"], "pass")

        replace_render(local_change)
        self.cli("check-video", self.job, "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["cut_frame_timing"]["status"], "pass")
        self.assertEqual(checks["cut_frame_content"]["status"], "fail")
        mismatch = checks["cut_frame_content"]["details"]["first_mismatch"]
        self.assertEqual(mismatch["clip_id"], 2)
        self.assertEqual(mismatch["output_frame_index"], 4)
        self.assertAlmostEqual(mismatch["source_pts"], 15 / 24, places=5)
        self.assertLess(mismatch["mean_rgb_error"], 9)
        self.assertGreater(mismatch["local_rgb_error"], 24)
        x, y, w, h = mismatch["local_region"]
        self.assertTrue(0 <= x < x + w <= 1 and 0 <= y < y + h <= 1)

        replace_render(shifted)
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["duration_match"]["status"], "pass")
        self.assertEqual(checks["cut_frame_timing"]["status"], "fail")
        mismatch = checks["cut_frame_timing"]["details"]["first_mismatch"]
        self.assertEqual(mismatch["clip_id"], 2)
        self.assertAlmostEqual(mismatch["expected_pts"], .280, places=5)
        self.assertAlmostEqual(mismatch["observed_pts"], .298, places=5)

    def test_cut_audio_alignment_rejects_shifted_ambient_with_unchanged_video(self) -> None:
        source = self.job.parent / "ambient.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=6",
            "-f", "lavfi", "-i", "anoisesrc=sample_rate=48000:duration=6:seed=42:amplitude=0.25",
            "-c:v", "libx264", "-c:a", "aac", str(source),
        ], timeout=30)
        self.job_cli("analyze", source, self.job, "--content-language", "en", "--config", self.say_config)
        self.cli("edit", self.job, "--keep-ranges", "0.200-1.900,2.450-5.750")
        with patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]):
            self.cli("script", self.job)
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--skip-video-check")
        report = json.loads(self.cli("check-video", self.job, "--format", "json"))
        baseline = next(row for row in report["checks"] if row["id"] == "cut_audio_alignment")
        self.assertEqual(baseline["status"], "pass", baseline)
        self.assertEqual(baseline["details"]["measured_windows"], 2)
        self.assertLess(abs(baseline["details"]["windows"][0]["offset_ms"]), 10)

        final = self._recorded_output()
        shifted = self.job.parent / "shifted-ambient.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", final, "-map", "0:v", "-map", "0:a",
            "-af", "adelay=65:all=1,atrim=duration=5", "-c:v", "copy", "-c:a", "aac", shifted,
        ], timeout=30)
        shifted.replace(final)
        manifest = read_json(self.job / "manifest.json")
        manifest["artifact_inputs"]["render"]["output"] = StageInputs(self.job, source).rendered_key()
        atomic_write_json(self.job / "manifest.json", manifest)
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        report = read_json(self.job / "qa.json")
        checks = {row["id"]: row for row in report["checks"]}
        for check_id in ("cut_frame_timing", "cut_frame_content", "av_duration_match"):
            self.assertEqual(checks[check_id]["status"], "pass")
        check = checks["cut_audio_alignment"]
        self.assertEqual(check["status"], "fail", check)
        mismatch = check["details"]["first_mismatch"]
        original = baseline["details"]["windows"][0]
        self.assertEqual((mismatch["clip_id"], mismatch["side"], mismatch["join_seconds"]), (1, "outgoing", 1.7))
        self.assertAlmostEqual(mismatch["offset_ms"] - original["offset_ms"], 65, delta=2)

    def test_cut_preview_resolves_rounded_action_witnesses_on_both_edges(self) -> None:
        source = self.job.parent / "ntsc.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=320x180:rate=24000/1001:duration=6",
            "-output_ts_offset", "3", "-c:v", "libx264", source,
        ], timeout=30)
        fact = "The pattern moves."
        self.analyze_scene.return_value = {"summary": fact, "timed_actions": [{
            "text": fact, "start": 1.335, "end": 1.919, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": 1.335, "after": 1.919},
        }]}
        self.job_cli("analyze", source, self.job, "--content-language", "en")
        shutil.copyfile(self.voice, self.job / "voice.wav")
        script = {"content_language": "en", "segments": [{
            "id": 1, "text": fact, "scene_ids": [1], "audio_override": "voice.wav", "action_evidence": {
                "narration": fact, "witnesses": [{
                    "scene_id": 1, "claim": "the pattern moves", "fact": fact, "start": 1.335, "end": 1.919,
                }],
            },
        }]}
        atomic_write_json(self.job / "script.json", script)
        unsafe = json.loads(self.cli("edit", self.job, "--keep-ranges", "1.335-5.900", "--preview-only", "--format", "json"))
        self.assertEqual([item["segment_id"] for item in unsafe["narration_evidence_lost"]], [1])
        self.assertEqual(read_json(self.job / "script.json"), script)
        self.assertFalse((self.job / "cuts.json").exists())
        safe = json.loads(self.cli("edit", self.job, "--keep-ranges", "1.334-1.919", "--preview-only", "--format", "json"))
        self.assertEqual(safe["narration_evidence_lost"], [])
        applied = json.loads(self.cli("edit", self.job, "--keep-ranges", "1.335-5.900", "--format", "json"))
        self.assertEqual(applied["narration_evidence_lost"], unsafe["narration_evidence_lost"])
        self.assertFalse(read_json(self.job / "script.json")["segments"][0]["enabled"])
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        self.assertEqual((self.job / "subtitles.srt").read_text().strip(), "")
        self.assertFalse(any(stream["codec_type"] == "subtitle" for stream in
                             ffprobe_json(self._recorded_output())["streams"]))
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json")

        # Simulate an existing cut saved before the preview checked native timestamps.
        atomic_write_json(self.job / "script.json", script)
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["cut_frame_timing"]["status"], "pass")
        self.assertEqual(checks["narration_cut_evidence"]["status"], "fail")
        self.assertEqual(checks["narration_cut_evidence"]["details"]["lost"], unsafe["narration_evidence_lost"])

    def test_resume_anchors_audio_and_subtitles_to_the_cited_second_occurrence(self) -> None:
        source = self.job.parent / "repeated-action.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=320x180:rate=24000/1001:duration=6", "-c:v", "libx264", source,
        ], timeout=30)
        fact = "The pattern moves."
        self.analyze_scene.return_value = {"summary": fact, "timed_actions": [{
            "text": fact, "start": start, "end": end, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": start, "after": end},
        } for start, end in ((.209, .834), (1.335, 1.919))]}
        self.job_cli("analyze", source, self.job, "--content-language", "en")
        shutil.copyfile(self.voice, self.job / "voice.wav")
        atomic_write_json(self.job / "script.json", {"content_language": "en", "segments": [{
            "id": 1, "text": fact, "scene_ids": [1], "audio_override": "voice.wav", "action_evidence": {
                "narration": fact, "witnesses": [{
                    "scene_id": 1, "claim": "the pattern moves", "fact": fact, "start": 1.335, "end": 1.919,
                }],
            },
        }]})
        self.cli("edit", self.job, "--keep-ranges", "0-0.900,1.334-5.900")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        segment, = read_json(self.job / "timeline.json")["segments"]
        self.assertEqual(segment["start"], .900)
        self.assertIn("00:00:00,900 --> 00:00:03,900", (self.job / "subtitles.srt").read_text())
        with wave.open(str(self.job / "narration.wav"), "rb") as track:
            samples = memoryview(track.readframes(track.getnframes())).cast("h")
            onset = next(index for index, value in enumerate(samples) if abs(value) > 100)
            self.assertAlmostEqual(onset / track.getframerate(), .900, delta=.015)
        qa = json.loads(self.cli("check-video", self.job, "--fail-on-warning", "--format", "json"))
        timing = next((check for check in qa["checks"] if check["id"] == "narration_evidence_timing"), None)
        self.assertIsNotNone(timing)
        assert timing is not None
        self.assertEqual(timing["status"], "pass")

        manifest = read_json(self.job / "manifest.json")
        manifest["artifact_inputs"]["tts"].pop("narration_timing", None)
        atomic_write_json(self.job / "manifest.json", manifest)
        status = json.loads(self.cli("status", self.job, "--format", "json"))
        self.assertEqual(status["next_stage"], "tts")
        resumed = json.loads(self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check", "--format", "json"))
        self.assertEqual(resumed["stages_executed"], ["tts", "subtitles", "mix", "render"])

        self.cli("edit", self.job, "--segment-id", "1", "--segment-start", ".300")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        locked, = read_json(self.job / "timeline.json")["segments"]
        self.assertEqual(locked["start"], .300)
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["narration_cut_evidence"]["status"], "pass")
        self.assertEqual(checks["narration_evidence_timing"]["status"], "warn")

        self.cli("edit", self.job, "--segment-id", "1", "--segment-start", "auto", "--keep-ranges", "0-0.900,1.334-3.900")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {check["id"]: check for check in read_json(self.job / "qa.json")["checks"]}
        self.assertEqual(checks["narration_evidence_timing"]["details"]["tail_overruns"], [{
            "segment_id": 1, "end": 3.9, "edit_end": 3.466,
        }])

    def test_generated_repeated_action_lines_follow_their_own_source_occurrences(self) -> None:
        fact = "She jumps, then lands."
        self.analyze_scene.return_value = {"summary": "The same athlete is visible.", "timed_actions": [{
            "text": fact, "start": active, "end": after, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": before, "active": active, "after": after, "context_end": context,
                               "observations": ["Approach.", "Airborne.", "On the ground."], "identity": "Same athlete."},
        } for before, active, after, context in ((.5, .75, 1., 3.25), (3., 3.25, 3.5, 5.75))]}
        self.job_cli("analyze", self.source, self.job, "--content-language", "en")
        config = self.job.parent / "repeated-action-narration.toml"
        config.write_text("script_oral_polish = false\n", encoding="utf-8")
        responses = ([{"scene_ids": [1], "text": fact}], [{"id": 1, "evidence": [fact]}])
        with (
            patch("reachreel.pipeline.orchestrator.generate_script", new=generate_script),
            patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=map(json.dumps, responses)),
        ):
            self.cli("script", self.job, "--config", config)
        segments = read_json(self.job / "script.json")["segments"]
        self.assertEqual([line["text"] for line in segments], [fact, fact])
        self.assertEqual([
            {(row["start"], row["end"]) for row in line["action_evidence"]["witnesses"]} for line in segments
        ], [{(.5, 1.)}, {(3., 3.5)}])
        recorded = self.job.parent / "one-second.wav"
        run([ffmpeg_bin(), "-v", "error", "-i", self.voice, "-t", "1", recorded], timeout=30)
        self.cli("import", self.job, "--segment-audio", f"1={recorded}", "--segment-audio", f"2={recorded}")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        timeline = read_json(self.job / "timeline.json")["segments"]
        self.assertEqual([line["start"] for line in timeline if line.get("enabled", True)], [1., 3.5])
        subtitles = (self.job / "subtitles.srt").read_text(encoding="utf-8")
        self.assertIn("00:00:01,000 --> 00:00:02,000", subtitles)
        self.assertIn("00:00:03,500 --> 00:00:04,500", subtitles)
        self.cli("check-video", self.job, "--fail-on-warning")
        preview = json.loads(self.cli("edit", self.job, "--keep-ranges", ".6-6", "--preview-only", "--format", "json"))
        self.assertEqual({row["segment_id"] for row in preview["narration_evidence_lost"]}, {1})

    def test_generated_sentences_follow_separate_actions_and_manual_compound_lines_are_flagged(self) -> None:
        first, second = "The cup is set down.", "The hand moves again."
        self.analyze_scene.return_value = {"summary": first, "timed_actions": [
            {"text": first, "start": 1., "end": 1.5, "from_frame": 1, "to_frame": 2,
             "placement_evidence": {"support": "table", "rest_confirmed_at": 1.667}},
            {"text": second, "start": 4., "end": 4.75, "from_frame": 3, "to_frame": 4,
             "motion_evidence": {"before": 4., "after": 4.75}},
        ]}
        self.job_cli("analyze", self.source, self.job, "--content-language", "en")
        config = self.job.parent / "sentence-anchors.toml"
        config.write_text("script_oral_polish = false\n", encoding="utf-8")
        replies = [
            [{"scene_ids": [1], "text": first + " " + second}],
            [{"id": 1, "evidence": [first, second]}],
        ]
        with (
            patch("reachreel.pipeline.orchestrator.generate_script", new=generate_script),
            patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=map(json.dumps, replies)),
        ):
            self.cli("script", self.job, "--config", config)
        script = read_json(self.job / "script.json")
        self.assertEqual([segment["text"] for segment in script["segments"]], [first, second])
        recorded = self.job.parent / "one-second.wav"
        run([ffmpeg_bin(), "-v", "error", "-i", self.voice, "-t", "1", recorded], timeout=30)
        self.cli("import", self.job, "--segment-audio", f"1={recorded}", "--segment-audio", f"2={recorded}")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        qa = json.loads(self.cli("check-video", self.job, "--fail-on-warning", "--format", "json"))
        timeline = read_json(self.job / "timeline.json")["segments"]
        self.assertEqual([line["start"] for line in timeline], [1.5, 4.])
        self.assertIn("00:00:04,000 --> 00:00:05,000", (self.job / "subtitles.srt").read_text())
        self.assertEqual(next(row["status"] for row in qa["checks"] if row["id"] == "narration_evidence_timing"), "pass")

        narration = first + " " + second
        combined = self.job.parent / "manual-compound.json"
        atomic_write_json(combined, {"content_language": "en", "segments": [{
            "id": 1, "scene_ids": [1], "text": narration, "action_evidence": {
                "narration": narration,
                "witnesses": [line["action_evidence"]["witnesses"][0] for line in script["segments"]],
            },
        }]})
        self.cli("import", self.job, "--script-path", combined, "--segment-audio", f"1={recorded}")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        self.assertEqual([line["text"] for line in read_json(self.job / "script.json")["segments"]], [narration])
        self.cli("check-video", self.job, "--fail-on-warning", "--format", "json", expected=1)
        checks = {row["id"]: row for row in read_json(self.job / "qa.json")["checks"]}
        conflict, = checks["narration_evidence_timing"]["details"]["disjoint_clauses"]
        self.assertEqual(conflict["segment_id"], 1)
        self.assertEqual(list(conflict["clause_windows"].values()), [[[1.5, 1.667]], [[4., 4.75]]])

    def test_suggest_cuts_checks_video_holds_and_protects_audible_source_edges(self) -> None:
        silent = self.job.parent / "holds.mp4"
        audible = self.job.parent / "audible holds.mp4"
        audible_head = self.job.parent / "audible head.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", self.source, "-t", "7",
            "-vf", "trim=duration=3,tpad=start_mode=clone:start_duration=2:stop_mode=clone:stop_duration=2",
            "-c:v", "libx264", silent,
        ], timeout=30)
        run([
            ffmpeg_bin(), "-v", "error", "-i", silent, "-f", "lavfi", "-i", "sine=duration=7",
            "-c:v", "copy", "-c:a", "aac", audible,
        ], timeout=30)
        run([
            ffmpeg_bin(), "-v", "error", "-i", audible, "-af", "volume=0:enable='gte(t,1)'",
            "-c:v", "copy", "-c:a", "aac", audible_head,
        ], timeout=30)
        self.analyze_scene.return_value = {"summary": "The pattern moves.", "timed_actions": [{
            "text": "The pattern moves.", "start": 2.3, "end": 4.7, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": 2.3, "after": 4.7},
        }]}
        results = {}
        for source in (silent, audible, audible_head):
            with self.subTest(source=source):
                job = self.job.parent / source.stem
                analysis = json.loads(self.job_cli("analyze", source, job, "--suggest-cuts", "--format", "json"))
                tune = json.loads(self.cli("suggest-cuts", job, "--format", "json"))
                self.assertEqual(tune["cut_suggestions"], analysis["cut_suggestions"])
                self.assertEqual(tune["source_revision"], analysis["source_revision"])
                self.assertFalse((job / "cuts.json").exists())
                results[source] = tune
        cut_result = results[silent]
        head, tail = cut_result["cut_suggestions"]
        self.assertEqual((head["reason"], tail["reason"]), ("stationary_leadin", "stationary_tail"))
        self.assertLess(head["end"], 1.6)
        self.assertGreater(tail["start"], 5.5)
        self.assertGreater(cut_result["seconds_saved"], 2)
        self.assertEqual(results[audible]["cut_suggestions"], [])
        self.assertIsNone(results[audible]["proposed_cuts"])
        quiet_tail, = results[audible_head]["cut_suggestions"]
        self.assertEqual(quiet_tail["reason"], "stationary_tail")
        complete = self.analyze_scene.return_value
        for note, start, end, expected in (
            ("head", .333, 1.25, ["tail"]),
            ("tail", 5.833, 6.5, ["head"]),
        ):
            with self.subTest(frame_fact=note):
                job = self.job.parent / f"frame-fact-{note}"
                result = {**complete, "frame_facts": [{
                    "text": "The color bars are visible.", "start": start, "end": end,
                }]}
                with patch("reachreel.engines.vlm.analyze_scene", return_value=result):
                    preview = json.loads(self.job_cli("analyze", silent, job, "--suggest-cuts", "--format", "json"))
                self.assertFalse((job / "script.json").exists())
                self.assertEqual([row["id"] for row in preview["cut_suggestions"]], expected)
        for name, track, expected in (
            ("uncertain-head", [(0.5, "tracking_lost"), (1.75, "reappeared")], ["tail"]),
            ("uncertain-tail", [(5.25, "occluded")], ["head"]),
            ("recovered-before-tail", [(4.85, "tracking_lost"), (5.0, "reappeared")], ["head", "tail"]),
        ):
            with self.subTest(visibility=name):
                job = self.job.parent / name
                visibility = {"target": "pattern", "anchor_frame": 1, "observations": [], "short_track": [
                    {"time": time, "state": state} for time, state in track
                ]}
                with patch("reachreel.engines.vlm.analyze_scene", return_value={**complete, "visibility": visibility}):
                    partial = json.loads(self.job_cli("analyze", silent, job, "--suggest-cuts", "--format", "json"))
                self.assertEqual([row["id"] for row in partial["cut_suggestions"]], expected)
                if name == "recovered-before-tail":
                    _, recovered_tail = partial["cut_suggestions"]
                    self.assertGreaterEqual(recovered_tail["start"], 6.0)
                    self.assertEqual(recovered_tail["evidence"]["protected_visibility"], [[4.85, 5.0]])
        self.assertEqual(quiet_tail["evidence"]["audio"], "silent_below_minus_50_db")

        work_root = self.job.parent / "contract"
        preview_file = self.job.parent / "approved-preview.json"
        discovered = {item["command"] for item in json.loads(self.cli("inspect", "list", "--format", "json"))}
        for cap in ("analyze", "evidence", "suggest-cuts", "edit", "script", "make", "check-video", "undo"):
            self.assertIn(cap, discovered)
        steps = {
            "analyze": ["analyze", str(silent), "--workspace", str(work_root), "--format", "json"],
            "evidence": ["evidence", "<workdir>", "--mode", "scene", "--scene", "1", "--format", "json"],
            "suggest_cuts": ["suggest-cuts", "<workdir>", "--format", "json"],
            "preview_selection": ["edit", "<workdir>", "--cut-suggestions-path", str(preview_file), "--accept-cuts", head["id"], "--preview-only", "--format", "json"],
            "review_cut": ["evidence", "<workdir>", "--mode", "cut", "--cut-suggestions-path", str(preview_file), "--cut-id", head["id"], "--format", "json"],
            "accept_selection": ["edit", "<workdir>", "--cut-suggestions-path", str(preview_file), "--accept-cuts", head["id"], "--format", "json"],
            "script": ["script", "<workdir>", "--format", "json"],
            "make": ["make", "<workdir>", "--format", "json"],
            "qa": ["check-video", "<workdir>", "--format", "json"],
            "review_rendered_cuts": ["evidence", "<workdir>", "--mode", "rendered_cuts", "--format", "json"],
        }
        values: dict[str, str] = {}

        def argv(name: str) -> list[str]:
            return [values.get(word, word) for word in steps[name]]

        def execute(name: str, *options: str) -> dict:
            return json.loads(self.cli(*argv(name), *options))

        tail_job = self.job.parent / audible_head.stem
        tail_preview = self.job.parent / "tail-preview.json"
        atomic_write_json(tail_preview, results[audible_head])
        tail_review = json.loads(self.cli(
            "evidence", tail_job, "--mode", "cut", "--cut-suggestions-path", tail_preview, "--cut-id", quiet_tail["id"], "--format", "json",
        ))
        self.assertTrue(tail_review["source_audio"])
        self.assertEqual(tail_review["removed_source_range"], [quiet_tail["start"], quiet_tail["end"]])
        self.assertIsNone(tail_review["after"]["join_time"])
        for excerpt in (tail_review["before"], tail_review["after"]):
            self.assertTrue(any(stream["codec_type"] == "audio" for stream in ffprobe_json(Path(excerpt["path"]))["streams"]))
            self.assertAlmostEqual(excerpt["duration"], excerpt["planned_duration"], delta=0.060)
        self.assertFalse((tail_job / "cuts.json").exists())

        analysis = execute("analyze")
        job = Path(analysis["workdir"])
        values["<workdir>"] = str(job)
        self.assertEqual(job.parent, work_root)
        self.assertEqual(Path(analysis["output"]), job / "scenes.json")
        self.assertTrue(Path(execute("evidence")["index"]).is_file())
        shutil.copyfile(self.voice, job / "edge-voice.wav")
        script_path = job / "script.json"
        atomic_write_json(script_path, {"content_language": "en", "segments": [{
            "id": 1, "scene_ids": [1], "text": "The pattern moves.", "start_override": 2,
            "audio_override": "edge-voice.wav",
        }]})
        combined = execute("suggest_cuts")
        self.assertEqual(combined["narration_timing"]["status"], "conflict")
        atomic_write_json(preview_file, combined)
        self.assertTrue(execute("preview_selection")["can_apply"])
        both = execute("preview_selection", "--accept-cuts", tail["id"])
        self.assertFalse(both["can_apply"])
        self.assertFalse((job / "cuts.json").exists())
        script_path.unlink()

        with patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]):
            self.assertEqual(execute("script")["narration_status"], "no_grounded_narration")
        manifest = job / "manifest.json"
        before = sha1_file(manifest)
        preview = execute("suggest_cuts")
        atomic_write_json(preview_file, preview)
        dry = execute("preview_selection")
        self.assertEqual(dry["accepted_cut_ids"], ["head"])
        self.assertFalse((job / "cuts.json").exists())
        self.assertEqual(sha1_file(manifest), before)
        self.assertTrue(Path(execute("review_cut")["index"]).is_file())
        committed = execute("accept_selection")
        self.assertEqual(committed["cuts"]["clips"], [{"id": 1, "start": head["end"], "end": 7.0}])
        self.assertIn("cuts_revision", self.cli(*argv("accept_selection")[:-2], expected=1))
        delivered = execute("make", "--no-bgm", "--voice-engine", "say")
        self.assertTrue(Path(delivered["output"]).is_file())
        self.assertEqual(execute("qa")["summary"]["exit_code"], 0)
        delivery_review = execute("review_rendered_cuts")
        head_review, = delivery_review["items"]
        self.assertEqual((head_review["kind"], head_review["output_time"]), ("head", 0.0))
        self.assertIsNone(head_review["before_source_range"])
        self.assertEqual(head_review["after_source_range"], [head["end"], 7.0])
        self.assertEqual(head_review["output_range"], [0.0, 1.0])
        self.assertTrue(Path(head_review["path"]).is_file())
        self.cli("undo", job)
        self.assertFalse((job / "cuts.json").exists())

    def test_suggest_cuts_can_shorten_the_silent_remainder_of_an_audible_tail(self) -> None:
        footage = self.job.parent / "audible-tail.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", self.source, "-f", "lavfi", "-i", "sine=duration=0.25",
            "-filter_complex",
            ("[0:v]trim=end=2,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=5.5[v];"
             "[1:a]adelay=4250,apad[audio]"),
            "-map", "[v]", "-map", "[audio]", "-c:v", "libx264", "-c:a", "aac", "-t", "7.5", footage,
        ], timeout=30)
        self.analyze_scene.return_value = {"summary": "The pattern moves and stops.", "timed_actions": [{
            "text": "The pattern moves.", "start": .25, "end": 1.75, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": .25, "after": 1.75},
        }]}
        options = (footage, self.job, "--content-language", "en")
        preview = json.loads(self.job_cli("analyze", *options, "--suggest-cuts", "--format", "json"))
        tail, = preview["cut_suggestions"]
        self.assertEqual(tail["id"], "tail")
        self.assertGreaterEqual(tail["start"], 5.0)
        self.assertGreater(tail["seconds_saved"], 2)

    def test_suggest_cuts_keeps_a_local_sound_and_review_item_inside_a_long_pause(self) -> None:
        fixture = self.job.parent / "local-protection.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", self.source, "-f", "lavfi", "-i", "sine=duration=0.25",
            "-filter_complex",
            ("[0:v]split=2[a][b];[a]trim=end=1.5,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=6.8[hold];"
             "[b]trim=start=1.5:end=3,setpts=PTS-STARTPTS[next];[hold][next]concat=n=2:v=1:a=0[v];"
             "[1:a]adelay=4850,apad[audio]"),
            "-map", "[v]", "-map", "[audio]", "-c:v", "libx264", "-c:a", "aac", "-shortest", fixture,
        ], timeout=30)
        self.analyze_scene.return_value = {"summary": "The pattern moves twice.", "timed_actions": [{
            "text": "The pattern moves.", "start": start, "end": end, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": start, "after": end},
        } for start, end in ((.25, 1.25), (8.5, 9.25))]}
        config = self.job.parent / "analysis.toml"
        config.write_text("max_scene_seconds = 12\n", encoding="utf-8")
        options = (fixture, self.job, "--content-language", "en", "--config", config)
        preview = json.loads(self.job_cli("analyze", *options, "--suggest-cuts", "--format", "json"))
        first, second = preview["cut_suggestions"]
        self.assertEqual((first["reason"], second["reason"]), ("stationary_pause", "stationary_pause"))
        self.assertLessEqual(first["end"], 4.35)
        self.assertGreaterEqual(second["start"], 5.60)
        self.assertGreater(preview["seconds_saved"], 3)

        path = self.job / "scenes.json"
        data = json.loads(path.read_text())
        data["scenes"][0]["timed_actions"].append({
            "text": "A possible movement is under review.", "start": 3.25, "end": 3.65,
            "from_frame": 1, "to_frame": 2, "cut_review": {"peak": 3.45, "residual": 4.0},
        })
        atomic_write_json(path, data)
        preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        first, second = preview["cut_suggestions"]
        self.assertLessEqual(first["end"], 2.75)
        self.assertGreaterEqual(second["start"], 5.60)
        self.assertEqual(first["evidence"]["protected_in_pause"], [[3.25, 3.65]])
        saved_preview = self.job.parent / "protected-preview.json"
        atomic_write_json(saved_preview, preview)
        trial = json.loads(self.cli("edit", self.job, "--cut-suggestions-path", saved_preview, "--accept-cuts", first["id"],
                                    "--accept-cuts", second["id"], "--preview-only", "--format", "json"))
        self.assertTrue(trial["can_apply"])
        data["scenes"][0]["frame_facts"] = [{
            "text": "The color bars are visible.", "start": 6.958, "end": 7.208,
        }]
        atomic_write_json(path, data)
        protected = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        first, second = protected["cut_suggestions"]
        self.assertFalse((self.job / "script.json").exists())
        self.assertEqual(second["evidence"]["protected_in_pause"], [[3.25, 3.65], [6.958, 7.208]])
        self.assertLessEqual(second["end"], 6.458)

    def test_trim_black_preserves_fades_without_running_visual_analysis(self) -> None:
        video = self.job.parent / "fades.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=c=0x505050:s=320x180:r=24:d=4.5",
            "-vf", "fade=t=in:st=0.75:d=0.75,fade=t=out:st=2.25:d=0.75",
            "-c:v", "libx264", video,
        ], timeout=30)
        self.job_cli("make", video, self.job, "--only", "probe", "--format", "json")
        options = ("edit", self.job, "--trim-black-edges", "--format", "json")
        preview = json.loads(self.cli(*options, "--preview-only"))
        head, tail = preview["cut_suggestions"]
        self.assertGreaterEqual(head["end"], .65)
        self.assertLessEqual(head["end"], .75)
        self.assertGreaterEqual(tail["start"], 3.0)
        self.assertLessEqual(tail["start"], 3.1)
        self.assertFalse((self.job / "cuts.json").exists())
        applied = json.loads(self.cli(*options))
        self.assertEqual(applied["cut_suggestions"], preview["cut_suggestions"])
        kept, = read_json(self.job / "cuts.json")["clips"]
        self.assertEqual((kept["start"], kept["end"]), (head["end"], tail["start"]))
        self.analyze_scene.assert_not_called()

    def test_suggest_cuts_measures_and_applies_a_quiet_pause_between_actions(self) -> None:
        quiet = self.job.parent / "interior-hold.mp4"
        audible = self.job.parent / "audible-hold.mp4"
        run([
            ffmpeg_bin(), "-v", "error", "-i", self.source, "-filter_complex",
            ("[0:v]split=2[a][b];[a]trim=end=1.5,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=2.8[hold];"
             "[b]trim=start=1.5:end=3,setpts=PTS-STARTPTS[next];[hold][next]concat=n=2:v=1:a=0"),
            "-c:v", "libx264", quiet,
        ], timeout=30)
        run([
            ffmpeg_bin(), "-v", "error", "-i", quiet, "-f", "lavfi", "-i", "sine=duration=0.20",
            "-af", "adelay=2700,apad", "-shortest", "-c:v", "copy", "-c:a", "aac", audible,
        ], timeout=30)
        self.analyze_scene.return_value = {"summary": "The pattern moves twice.", "timed_actions": [{
            "text": fact, "start": start, "end": end, "from_frame": 1, "to_frame": 2,
            "motion_evidence": {"before": start, "after": end},
        } for fact, start, end in (
            ("The pattern moves first.", .25, 1.25), ("The pattern moves again.", 4.5, 5.417)
        )]}
        analysis_preview = json.loads(self.job_cli(
            "analyze", quiet, self.job, "--content-language", "en", "--suggest-cuts", "--format", "json",
        ))
        preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(preview["cut_suggestions"], analysis_preview["cut_suggestions"])
        self.assertEqual([row["reason"] for row in preview["cut_suggestions"]], ["stationary_pause"])
        pause, = preview["cut_suggestions"]
        self.assertGreater(pause["seconds_saved"], .75)
        self.assertGreaterEqual(pause["start"], 1.75)
        self.assertLessEqual(pause["end"], 4.0)
        self.assertEqual(pause["evidence"]["protected_actions"], [[.25, 1.25], [4.5, 5.417]])
        partial_job = self.job.parent / "unavailable-review"
        with patch("reachreel.engines.vlm.analyze_scene",
                   return_value={**self.analyze_scene.return_value, "review_failures": 1}):
            partial = json.loads(self.job_cli("analyze", quiet, partial_job, "--content-language", "en",
                                          "--suggest-cuts", "--format", "json"))
        flag, = partial.get("quality_flags", [])
        self.assertEqual(flag, {"code": "vlm.review_incomplete", "params": {"scene": 1, "count": 1},
                                "severity": "warning"})
        self.assertEqual(read_json(partial_job / "manifest.json")["quality_flags"], [flag])
        self.assertEqual(read_json(partial_job / "vlm_cache.json")["scenes"], {})
        self.assertEqual(partial["cut_suggestions"], [])
        self.assertEqual(json.loads(self.cli("suggest-cuts", partial_job, "--format", "json"))["cut_suggestions"], [])
        self.assertTrue(json.loads(self.cli("evidence", partial_job, "--mode", "scene", "--scene", "1", "--format", "json"))["items"])
        self.assertTrue(json.loads(self.cli("script", partial_job, "--format", "json"))["ok"])
        recovered = json.loads(self.job_cli("analyze", quiet, partial_job, "--content-language", "en",
                                        "--suggest-cuts", "--format", "json"))
        self.assertEqual(recovered["quality_flags"], [])
        self.assertEqual([row["id"] for row in recovered["cut_suggestions"]], [pause["id"]])
        held_audio = json.loads(self.job_cli("analyze", audible, self.job.parent / "audible",
                                        "--suggest-cuts", "--format", "json"))
        self.assertEqual(held_audio["cut_suggestions"], [])
        moving = json.loads(self.job_cli("analyze", self.source, self.job.parent / "moving",
                                    "--suggest-cuts", "--format", "json"))
        self.assertEqual(moving["cut_suggestions"], [])

        analysis_path = self.job / "scenes.json"
        original = analysis_path.read_bytes()
        analysis = json.loads(original)
        analysis["scenes"][0]["timed_actions"].append({
            "text": "A possible movement is under review.", "start": 2.8, "end": 3.1,
            "from_frame": 1, "to_frame": 2, "cut_review": {"peak": 2.95, "residual": 4.0},
        })
        atomic_write_json(analysis_path, analysis)
        blocked = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(blocked["cut_suggestions"], [])
        analysis = json.loads(original)
        analysis["scenes"][0]["visibility"] = {
            "target": "pattern", "anchor_frame": 1, "observations": [
                {"frame": 1, "time": 1.20, "state": "visible"},
                {"frame": 2, "time": 2.20, "state": "tracking_lost"},
                {"frame": 3, "time": 3.40, "state": "reappeared"},
            ],
        }
        atomic_write_json(analysis_path, analysis)
        blocked = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(blocked["cut_suggestions"], [])
        analysis["scenes"][0].pop("visibility")
        analysis["scenes"][0]["picture_changes"] = [{"time": 2.85, "kind": "flash"}]
        atomic_write_json(analysis_path, analysis)
        blocked = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(blocked["cut_suggestions"], [])

        source_scene, = json.loads(original)["scenes"]
        left_action, right_action = source_scene["timed_actions"]
        left_scene = {**source_scene, "end": 3.2, "source_end_kind": "analysis_window", "timed_actions": [left_action]}
        right_scene = {**source_scene, "id": 2, "start": 3.2, "source_start_kind": "analysis_window",
                       "timed_actions": [right_action]}
        split_analysis = {**json.loads(original), "scenes": [left_scene, right_scene]}
        atomic_write_json(analysis_path, split_analysis)
        split_preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(len(split_preview["cut_suggestions"]), 1)
        split_pause, = split_preview["cut_suggestions"]
        self.assertEqual(split_pause["id"], pause["id"])
        self.assertEqual(split_pause["evidence"]["scene_ids"], [1, 2])
        right_scene["source_start_kind"] = "picture_change"
        atomic_write_json(analysis_path, split_analysis)
        blocked = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(blocked["cut_suggestions"], [])
        analysis_path.write_bytes(original)

        preview_file = self.job.parent / "interior-preview.json"
        voice = self.job / "locked-voice.wav"
        run([ffmpeg_bin(), "-v", "error", "-i", self.voice, "-t", "1", voice], timeout=30)
        script_path = self.job / "script.json"
        script = {"content_language": "en", "segments": [{
            "id": 1, "text": "The pattern moves twice.", "scene_ids": [1], "start_override": 2,
            "audio_override": "locked-voice.wav",
        }]}
        atomic_write_json(script_path, script)
        saved_preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(saved_preview["narration_timing"]["status"], "checked")
        atomic_write_json(preview_file, saved_preview)
        shutil.copyfile(self.voice, voice)
        preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(preview.get("narration_timing", {}).get("status"), "conflict")
        before = sha1_file(self.job / "manifest.json")
        options = ("edit", self.job, "--cut-suggestions-path", preview_file, "--accept-cuts", pause["id"])
        trial = json.loads(self.cli(*options, "--preview-only", "--format", "json"))
        self.assertFalse(trial["can_apply"])
        self.assertEqual(trial["narration_timing"], preview["narration_timing"])
        conflict, = trial["narration_timing"]["conflicts"]
        self.assertEqual((conflict["kind"], conflict["segment_id"], conflict["end"]), ("tail_overrun", 1, 5.0))
        self.assertIn("narration", self.cli(*options, expected=2))
        self.assertFalse((self.job / "cuts.json").exists())
        self.assertEqual(sha1_file(self.job / "manifest.json"), before)

        script["segments"].append({"id": 2, "text": "Another line.", "scene_ids": [1]})
        atomic_write_json(script_path, script)
        partial = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))["narration_timing"]
        self.assertEqual(partial["status"], "conflict")
        self.assertEqual(partial["unmeasured_segment_ids"], [2])

        script["segments"].pop()
        script["segments"][0].pop("audio_override")
        atomic_write_json(script_path, script)
        unmeasured = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))["narration_timing"]
        self.assertEqual(unmeasured["status"], "unmeasured")
        self.assertEqual(unmeasured["unmeasured_segment_ids"], [1])
        self.cli("voiceover", self.job, "--voice-engine", "say")
        measured = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))["narration_timing"]
        self.assertEqual(measured["conflicts"], trial["narration_timing"]["conflicts"])
        script_path.unlink()

        with patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]):
            self.cli("script", self.job)
        preview = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        atomic_write_json(preview_file, preview)
        before = sha1_file(self.job / "manifest.json")
        options = ("edit", self.job, "--cut-suggestions-path", preview_file, "--accept-cuts", pause["id"], "--format", "json")
        trial = json.loads(self.cli(*options, "--preview-only"))
        self.assertEqual(trial["cuts"], preview["proposed_cuts"])
        self.assertFalse((self.job / "cuts.json").exists())
        self.assertEqual(sha1_file(self.job / "manifest.json"), before)
        review_args = ("evidence", self.job, "--mode", "cut", "--cut-suggestions-path", preview_file, "--cut-id", pause["id"])
        review = json.loads(self.cli(*review_args, "--format", "json"))
        self.assertFalse((self.job / "cuts.json").exists())
        self.assertEqual(review["removed_source_range"], [pause["start"], pause["end"]])
        self.assertEqual(review["after"]["join_time"], 1.0)
        self.assertEqual(review["after"]["kept_source_ranges"][0][1], pause["start"])
        self.assertEqual(review["after"]["kept_source_ranges"][1][0], pause["end"])
        for name in ("before", "after"):
            clip = Path(review[name]["path"])
            self.assertTrue(clip.is_file())
            self.assertAlmostEqual(ffprobe_duration(clip), review[name]["planned_duration"], delta=.060)
        self.assertEqual(read_json(Path(review["index"])), review)
        manifest = read_json(self.job / "manifest.json")
        self.assertTrue(any(row["index"] == review["index"] for row in manifest["cut_review_evidence"].values()))
        applied = json.loads(self.cli(*options))
        self.assertEqual(applied["cuts"], trial["cuts"])
        kept = applied["cuts"]["clips"]
        self.assertEqual([clip["id"] for clip in kept], [1, 2])
        self.assertEqual((kept[0]["end"], kept[1]["start"]), (pause["start"], pause["end"]))
        self.assertIn("cuts_revision", self.cli(*options[:-2], expected=1))
        self.assertIn("cuts_revision", self.cli(*review_args, expected=1))
        updated = json.loads(self.cli("suggest-cuts", self.job, "--format", "json"))
        self.assertEqual(updated["cut_suggestions"], [])
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check")
        qa = json.loads(self.cli("check-video", self.job, "--fail-on-warning", "--format", "json"))
        self.assertEqual(next(check["status"] for check in qa["checks"] if check["id"] == "cut_frame_timing"), "pass")
        delivery_args = ("evidence", self.job, "--mode", "rendered_cuts", "--format", "json")
        movie = self._recorded_output()
        digest = sha1_file(movie)
        delivery_review = json.loads(self.cli(*delivery_args))
        self.assertEqual(Path(delivery_review["rendered"]), movie)
        self.assertEqual(read_json(Path(delivery_review["index"])), delivery_review)
        self.assertEqual(read_json(self.job / "manifest.json")["rendered_cut_evidence"]["index"],
                         delivery_review["index"])
        join, = delivery_review["items"]
        self.assertEqual(join["kind"], "join")
        self.assertEqual(join["before_source_range"], [kept[0]["start"], pause["start"]])
        self.assertEqual(join["after_source_range"], [pause["end"], kept[1]["end"]])
        self.assertEqual(join["output_time"], pause["start"])
        self.assertEqual(join["output_range"], [round(pause["start"] - 1, 3), round(pause["start"] + 1, 3)])
        self.assertAlmostEqual(ffprobe_duration(Path(join["path"])), 2.0, delta=.060)
        self.assertTrue(join["has_audio"])
        self.assertFalse(any(stream["codec_type"] == "audio" for stream in ffprobe_json(quiet)["streams"]))
        self.assertEqual(sha1_file(movie), digest)
        self.assertEqual(json.loads(self.cli(*delivery_args)), delivery_review)

        self.cli("undo", self.job)
        self.assertIn("reachreel render", self.cli(*delivery_args[:-2], expected=1))
        self.assertEqual(sha1_file(movie), digest)

    def test_qa_rejects_old_video_after_upstream_artifacts_change(self) -> None:
        final = self._render_job()
        delivery = json.loads(self.cli("evidence", self.job, "--mode", "rendered_cuts", "--format", "json"))
        self.assertEqual(delivery["items"], [])
        self.assertTrue(Path(delivery["index"]).is_file())
        old_final = sha1_file(final)
        self.cli("check-video", self.job, "--fail-on-warning")
        script = self.job / "script.json"
        data = read_json(script)
        data["segments"][0]["text"] = "Manually revised narration."
        atomic_write_json(script, data)
        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.cli("mix", self.job, "--no-bgm")
        self.assertEqual(sha1_file(final), old_final)

        for command in (
            ("check-video", self.job, "--fail-on-warning"),
            ("make", self.job, "--only", "check-video", "--fail-on-warning"),
        ):
            with self.subTest(command=command[0]):
                self.cli(*command, expected=1)
                report = read_json(self.job / "qa.json")
                self.assertEqual(report["summary"]["status"], "fail")
                self.assertTrue(any("reachreel render" in check["message"] for check in report["checks"]))
        self.cli("render", self.job, "--subtitle-mode", "selectable")
        self.assertNotIn("rendered_cut_evidence", read_json(self.job / "manifest.json"))
        self.cli("check-video", self.job, "--fail-on-warning")

    def test_failed_rerender_preserves_the_previous_movie_and_qa(self) -> None:
        final = self._render_job()
        self.cli("check-video", self.job, "--fail-on-warning")
        movie_digest = sha1_file(final)
        manifest_digest = sha1_file(self.job / "manifest.json")
        self.cli("render", self.job, "--height", "119", "--subtitle-mode", "selectable", expected=1)
        self.assertEqual(sha1_file(final), movie_digest)
        self.assertEqual(sha1_file(self.job / "manifest.json"), manifest_digest)

    def test_legacy_render_can_pass_qa_until_inputs_change(self) -> None:
        named_output = self._render_job()
        legacy_output = named_output.rename(self.job / "final.mp4")
        manifest = self.job / "manifest.json"
        data = read_json(manifest)
        data.pop("artifact_inputs")
        data.pop("schema_version")
        data["output"] = str(legacy_output)
        atomic_write_json(manifest, data)
        self.cli("check-video", self.job, "--fail-on-warning")
        self.assertEqual(read_json(self.job / "qa.json")["output"], str(legacy_output))
        subtitles = self.job / "subtitles.srt"
        subtitles.write_text(subtitles.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.cli("check-video", self.job, "--fail-on-warning", expected=1)
        self.assertEqual(read_json(self.job / "qa.json")["checks"][0]["details"]["stage"], "render")
        self.cli("render", self.job, "--subtitle-mode", "selectable")
        self.assertEqual(self._recorded_output(), named_output)
        self.assertTrue(named_output.is_file())
        self.cli("check-video", self.job, "--fail-on-warning")
        self.assertEqual(read_json(self.job / "qa.json")["output"], str(named_output))

    def test_probe_updates_requested_settings_without_relabeling_a_render(self) -> None:
        self._render_job()
        self.job_cli("make", self.source, self.job, "--only", "probe", "--height", "120")
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(manifest["settings_snapshot"]["output_height"], 120)
        self.assertEqual(manifest["render_settings"]["output_height"], 0)
        self.cli("render", self.job)
        self.assertEqual(ffprobe_json(self._recorded_output())["streams"][0]["height"], 120)

    def test_reanalysis_marks_the_tts_timeline_stale(self) -> None:
        first = self.job.parent / "first.toml"
        second = self.job.parent / "second.toml"
        first.write_text("max_scene_seconds = 3.0\n", encoding="utf-8")
        second.write_text("max_scene_seconds = 2.0\n", encoding="utf-8")
        self.start_script("--only", "analyze,script", "--config", first)
        script = self.job / "script.json"
        data = read_json(script)
        data["segments"][0]["scene_ids"] = [2]
        atomic_write_json(script, data)
        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.cli("mix", self.job, "--no-bgm")
        self.assertEqual(read_json(self.job / "timeline.json")["segments"][0]["start"], 3.0)
        self.job_cli("analyze", self.source, self.job, "--config", second)

        self.assertIn("reachreel voiceover", self.cli("render", self.job, "--subtitle-mode", "selectable", expected=1))
        self.cli("voiceover", self.job)
        self.assertEqual(read_json(self.job / "timeline.json")["segments"][0]["start"], 2.0)

    def test_replacing_the_source_blocks_stale_export_and_tts(self) -> None:
        private_source = self.job.parent / "replaceable.mp4"
        shutil.copy2(self.source, private_source)
        self.source = private_source
        self._render_job()
        run(
            [
                ffmpeg_bin(), "-v", "error", "-y", "-f", "lavfi", "-i",
                "testsrc2=size=320x180:rate=24:duration=1", "-c:v", "libx264", self.source,
            ],
            timeout=30,
        )
        self.assertIn("reachreel analyze", self.cli("export", self.job, expected=1))
        self.assertFalse((self.job / "edit").exists())
        self.assertIn("reachreel analyze", self.cli("voiceover", self.job, expected=1))

    def test_make_reuses_custom_bgm_when_rebuilding_mix(self) -> None:
        self.enterContext(patch(
            "reachreel.core.config.default_data_root", return_value=self.job.parent / "default data",
        ))
        music = self.job.parent / "custom music"
        music.mkdir()
        track = music / "chosen track.wav"
        shutil.copy2(self.voice, track)
        replacement = music / "replacement.wav"
        shutil.copy2(self.revised_voice, replacement)
        self.say_config.write_text(
            f'tts_engine = "say"\nbgm_dir = "{music}"\nbgm_file = "{track}"\n',
            encoding="utf-8",
        )
        self.start_script(
            "--config", self.say_config, "--subtitle-timing", "segments", "--subtitle-mode", "selectable",
            "--skip-video-check",
        )
        manifest_path = self.job / "manifest.json"
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(track))
        (self.job / "mix.wav").unlink()
        manifest_before = manifest_path.read_bytes()
        script_before = (self.job / "script.json").read_bytes()
        self.analyze_scene.reset_mock()
        self.synthesize.reset_mock()

        preview = json.loads(self.cli("plan", self.job, "--format", "json", "--skip-video-check"))
        self.assertEqual(preview["bgm"]["file"], str(track))
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertFalse((self.job / "mix.wav").exists())
        result = json.loads(self.cli("make", self.job, "--format", "json", "--skip-video-check"))

        self.assertEqual(result["stages_executed"], ["mix", "render"])
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(track))
        self.assertEqual((self.job / "script.json").read_bytes(), script_before)
        self.analyze_scene.assert_not_called()
        self.synthesize.assert_not_called()

        override = self.job.parent / "override.toml"
        override.write_text(f'bgm_file = "{replacement}"\n', encoding="utf-8")
        self.cli("make", self.job, "--config", override, "--skip-video-check")
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(replacement))
        self.cli("make", self.job, "--no-bgm", "--skip-video-check")
        self.assertIsNone(read_json(manifest_path)["bgm_source"])

    def test_resume_with_only_saved_bgm_source_preserves_track_and_overrides(self) -> None:
        outside = self.job.parent / "outside repository"
        outside.mkdir()
        default_music = outside / "default data" / "inputs" / "bgm"
        self.enterContext(patch(
            "reachreel.core.config.default_data_root", return_value=default_music.parents[1],
        ))
        self.job = self.job.with_name("\u65e7 \u4f5c\u4e1a")
        music = self.job.parent / "\u81ea\u9009 \u97f3\u4e50"
        music.mkdir()
        track = music / "\u9a8c\u6536 \u914d\u4e50.wav"
        shutil.copy2(self.voice, track)
        self.start_script("--review-script", "--background-music", track)
        script_path = self.job / "script.json"
        script = read_json(script_path)
        script["segments"][0]["text"] = "Manually revised narration."
        atomic_write_json(script_path, script)
        self.cli(
            "make", self.job, "--background-music", track, "--subtitle-timing", "segments",
            "--subtitle-mode", "selectable", "--skip-video-check",
        )

        manifest_path = self.job / "manifest.json"
        manifest = read_json(manifest_path)
        self.assertEqual(manifest["bgm_source"], str(track))
        for key in ("bgm_dir", "bgm_file"):
            manifest["settings_snapshot"].pop(key, None)
        atomic_write_json(manifest_path, manifest)
        mix = self.job / "mix.wav"
        mix.unlink()
        before = {
            path.relative_to(self.job): (path.stat().st_mtime_ns, sha1_file(path))
            for path in self.job.rglob("*") if path.is_file()
        }
        self.analyze_scene.reset_mock()
        self.synthesize.reset_mock()

        with contextlib.chdir(outside):
            preview = json.loads(self.cli("plan", self.job, "--format", "json", "--skip-video-check"))
            after = {
                path.relative_to(self.job): (path.stat().st_mtime_ns, sha1_file(path))
                for path in self.job.rglob("*") if path.is_file()
            }
            self.assertEqual(after, before)
            self.assertFalse(default_music.exists())
            result = json.loads(self.cli("make", self.job, "--format", "json", "--skip-video-check"))

        self.assertEqual(preview["bgm"]["file"], str(track))
        self.assertEqual(result["stages_executed"], ["mix", "render"])
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(track))
        self.assertEqual(sha1_file(script_path), before[Path("script.json")][1])
        self.analyze_scene.assert_not_called()
        self.synthesize.assert_not_called()

        override_music = outside / "override music"
        override_music.mkdir()
        replacement = override_music / "fallback.wav"
        shutil.copy2(self.revised_voice, replacement)
        self.cli("make", self.job, "--background-music-dir", override_music, "--skip-video-check")
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(replacement))

        self.cli("import", self.job, "--background-music-path", track)
        imported = Path(read_json(manifest_path)["bgm_source"])
        self.assertEqual(imported.parent, self.job / "imports")
        self.assertEqual(sha1_file(imported), sha1_file(track))
        imported_preview = json.loads(self.cli("plan", self.job, "--format", "json", "--skip-video-check"))
        self.assertEqual(imported_preview["bgm"]["file"], str(imported))
        imported_result = json.loads(self.cli("make", self.job, "--format", "json", "--skip-video-check"))
        self.assertEqual(imported_result["stages_executed"], ["mix", "render"])
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(imported))

        override = outside / "replacement.toml"
        override.write_text(f'bgm_file = "{replacement}"\n', encoding="utf-8")
        config_preview = json.loads(self.cli(
            "plan", self.job, "--config", override, "--format", "json", "--skip-video-check",
        ))
        self.assertEqual(config_preview["bgm"]["file"], str(replacement))
        self.cli("make", self.job, "--config", override, "--skip-video-check")
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(replacement))

        self.cli("import", self.job, "--background-music-path", track)
        override.write_text(f'bgm_dir = "{override_music}"\n', encoding="utf-8")
        self.cli("make", self.job, "--config", override, "--skip-video-check")
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(replacement))

        track.unlink()
        manifest = read_json(manifest_path)
        manifest["bgm_source"] = str(track)
        manifest["settings_snapshot"]["bgm_file"] = str(track)
        atomic_write_json(manifest_path, manifest)
        mix.unlink()
        self.cli("make", self.job, "--skip-video-check")
        self.assertEqual(read_json(manifest_path)["bgm_source"], str(replacement))

        manifest = read_json(manifest_path)
        manifest.pop("bgm_source")
        manifest.pop("bgm_metadata", None)
        manifest["settings"].pop("bgm", None)
        manifest["settings_snapshot"].pop("bgm_dir", None)
        manifest["settings_snapshot"].pop("bgm_file", None)
        atomic_write_json(manifest_path, manifest)
        mix.unlink()
        self.cli("make", self.job, "--skip-video-check")
        self.assertIsNone(read_json(manifest_path)["bgm_source"])

    def test_mix_reselects_after_bgm_directory_changes(self) -> None:
        self.start_script("--only", "analyze,script")
        self.cli("voiceover", self.job)
        first, second = (self.job.parent / "old bgm", self.job.parent / "new bgm")
        for directory in (first, second):
            directory.mkdir()
            shutil.copy2(self.voice, directory / "track.wav")
        self.cli("mix", self.job, "--background-music-dir", first)
        self.cli("mix", self.job, "--background-music-dir", second)
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(Path(manifest["bgm_source"]), second / "track.wav")

    def test_script_applies_an_explicit_vision_model_change(self) -> None:
        self.job_cli("analyze", self.source, self.job, "--vision-model", "initial")
        self.analyze_scene.reset_mock()
        self.cli("script", self.job, "--vision-model", "changed")
        self.assertTrue(self.analyze_scene.called)
        self.assertTrue(all(call.args[0].model == "changed" for call in self.analyze_scene.call_args_list))

    def test_resume_from_script_to_quality_check(self) -> None:
        self.assertEqual(
            Path(json.loads(self.start_script("--only", "analyze,script", "--format", "json"))["output"]),
            self.job / "script.json",
        )
        self.assertTrue((self.job / "script.json").is_file())
        self.assertTrue((self.job / "script.md").is_file())
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(Path(manifest["video"]["path"]), self.source)
        final = self.job / "source clip_narrated.mp4"
        self.assertFalse(final.exists())

        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.cli("mix", self.job, "--no-bgm")
        render_res = json.loads(self.cli("render", self.job, "--subtitle-mode", "selectable", "--format", "json"))
        self.assertEqual((Path(render_res["output"]), render_res["burned_subtitles"]), (final, False))
        self.cli("check-video", self.job)

        qa = self.job / "qa.json"
        self.assertTrue(final.is_file())
        self.assertIn("subtitle", {stream["codec_type"] for stream in ffprobe_json(final)["streams"]})
        self.assertEqual(json.loads(self.cli("status", self.job, "--format", "json"))["artifacts"]["output"], str(final))
        self.assertEqual(read_json(self.job / "manifest.json")["output"], str(final))
        self.assertEqual(read_json(qa)["output"], str(final))
        self.assertEqual(read_json(qa)["summary"]["fail"], 0)
        self.assertIn("qa", read_json(self.job / "manifest.json"))

        result = json.loads(self.job_cli(
            "make", self.source, self.job, "--only", "render",
            "--height", "120", "--subtitle-mode", "selectable", "--format", "json",
        ))
        self.assertEqual(Path(result["output"]), final)
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(manifest["render_settings"]["output_height"], 120)
        self.assertNotIn("qa", manifest)

        result = json.loads(self.job_cli("make", self.source, self.job, "--only", "check-video", "--format", "json"))
        self.assertEqual(Path(result["output"]), qa)
        self.assertEqual(read_json(qa)["summary"]["fail"], 0)

    def test_analyze_hands_off_to_script(self) -> None:
        self.assertEqual(
            Path(json.loads(self.job_cli("analyze", self.source, self.job, "--format", "json"))["output"]),
            self.job / "scenes.json",
        )
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(Path(manifest["video"]["path"]), self.source)
        self.assertEqual(Path(json.loads(self.cli("script", self.job, "--format", "json"))["output"]), self.job / "script.json")
        self.assertTrue((self.job / "script.json").is_file())

    def test_shared_language_keeps_voiceover_linked_to_the_saved_script(self) -> None:
        self.job_cli(
            "make", self.source, self.job, "--content-language", "en", "--voice-engine", "say", "--only", "analyze,script",
        )
        manifest_path = self.job / "manifest.json"
        self.assertEqual(read_json(manifest_path)["settings_snapshot"]["tts_language"], "")
        with patch("reachreel.pipeline.orchestrator.generate_script",
                   return_value=[NarrationSegment(1, [1], "画面中的图案在移动。")]):
            self.cli("script", self.job, "--content-language", "zh")

        self.cli("make", self.job, "--subtitle-timing", "segments", "--skip-video-check")
        saved = read_json(manifest_path)["settings_snapshot"]
        self.assertEqual(saved["content_language"], "zh")
        self.assertEqual(saved["tts_language"], "")
        self.assertTrue((self.job / "narration.wav").is_file())
        self.synthesize.assert_called()

    def test_frame_fact_uses_source_witnesses_for_narration_and_cut_preview(self) -> None:
        fact = "The colored pattern is visible."
        self.analyze_scene.return_value = {"frame_facts": [{"text": fact, "start": 2., "end": 5.5}]}
        self.job_cli("analyze", self.source, self.job, "--content-language", "en", "--config", self.say_config)
        atomic_write_json(self.job / "script.json", {"content_language": "en", "segments": [{
            "id": 1, "scene_ids": [1], "text": fact, "action_evidence": {"narration": fact, "witnesses": [{
                "scene_id": 1, "claim": "the colored pattern is visible", "fact": fact,
                "kind": "frame_fact", "start": 2., "end": 5.5,
            }]},
        }]})
        report = json.loads(self.cli("evidence", self.job, "--mode", "scene", "--scene", "1", "--format", "json"))
        item, = report["items"]
        self.assertEqual(item["kind"], "frame_fact")
        self.assertEqual([frame["decoded_seconds"] for frame in item["frames"]], [2., 5.5])
        rejected = json.loads(self.cli("edit", self.job, "--keep-ranges", "0-5.5", "--preview-only", "--format", "json"))
        self.assertEqual(rejected["narration_evidence_lost"][0]["segment_id"], 1)
        self.cli("edit", self.job, "--keep-ranges", "1-6", "--format", "json")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--fail-on-warning")
        self.assertEqual(read_json(self.job / "timeline.json")["segments"][0]["start"], 1.)
        self.assertIn("00:00:01,000", (self.job / "subtitles.srt").read_text())
        self.assertTrue(read_json(self.job / "qa.json")["summary"]["strict"])

    def test_short_action_uses_retained_follow_through_after_a_cut(self) -> None:
        claim = "The pattern turns, then moves left."
        self.analyze_scene.return_value = {"timed_actions": [{
            "text": claim, "subject": "pattern", "start": 1.5, "end": 1.75, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": 1.25, "active": 1.5, "after": 1.75, "context_end": 5.75,
                               "observations": ["moves right", "turns", "moves left"], "identity": "same colors"},
        }]}
        self.job_cli("analyze", self.source, self.job, "--content-language", "en", "--config", self.say_config)
        atomic_write_json(self.job / "script.json", {"content_language": "en", "segments": [{
            "id": 1, "scene_ids": [1], "text": claim, "action_evidence": {"narration": claim, "witnesses": [{
                "scene_id": 1, "claim": part, "fact": claim, "start": 1.25, "end": 1.75,
            } for part in ("the pattern turns", "then moves left")]},
        }]})
        report = json.loads(self.cli("evidence", self.job, "--mode", "scene", "--scene", "1", "--format", "json"))
        item, = report["items"]
        self.assertEqual(item["kind"], "phase_evidence")
        self.assertEqual([frame["decoded_seconds"] for frame in item["frames"]], [1.25, 1.5, 1.75])
        unsafe = json.loads(self.cli("edit", self.job, "--keep-ranges", "1.5-6", "--preview-only", "--format", "json"))
        self.assertEqual(unsafe["narration_evidence_lost"][0]["segment_id"], 1)
        self.cli("edit", self.job, "--keep-ranges", "1-5.75", "--format", "json")
        self.cli("make", self.job, "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--fail-on-warning")
        line, = read_json(self.job / "timeline.json")["segments"]
        self.assertEqual((line["start"], line["end"]), (.75, 3.75))
        self.assertEqual(len(line["action_evidence"]["witnesses"]), 2)
        self.assertEqual(read_json(self.job / "qa.json")["summary"]["status"], "pass")

    def test_evidence_exports_saved_source_frames_without_reanalyzing(self) -> None:
        self.analyze_scene.return_value = {
            "summary": "A moving test pattern.",
            "timed_actions": [{
                "text": "The pattern starts moving.", "start": .417, "end": 1.5,
                "from_frame": 1, "to_frame": 2,
                "refinement": {"start": {"before": .417, "after": .458, "evidence": "The pattern moves."},
                               "end": {"before": 1.417, "after": 1.430, "evidence": "The pattern stops."}},
            }, {
                "text": "The object is set down on the board.", "start": .5, "end": .958,
                "from_frame": 1, "to_frame": 2,
                "placement_evidence": {"support": "board", "rest_confirmed_at": 1.208},
            }, {
                "text": "The object is lifted clear of its support.", "start": .542, "end": .667,
                "from_frame": 1, "to_frame": 2,
                "lift_evidence": {"support": "board", "supported_at": .333},
            }],
            "visibility": {
                "target": "pattern", "anchor_frame": 1, "observations": [],
                "short_track": [{"time": 2.0, "state": "tracking_lost"}, {"time": 2.5, "state": "occluded"},
                                {"time": 3.0, "state": "reappeared"}],
            },
            "entities": [
                {"id": "0.000:1", "label": "tool", "kind": "object",
                 "observations": [{"time": .417, "box": [40, 180, 250, 480], "localization": {
                     "coarse_box": [40, 180, 250, 480], "box": [50, 190, 240, 470], "method": "whole_frame",
                 }}]},
                {"id": "0.000:2", "label": "board", "kind": "object",
                 "observations": [{"time": .417, "box": [220, 380, 650, 710]},
                                  {"time": .458, "box": [220, 380, 650, 710]}]},
                {"id": "0.000:3", "label": "idle drill", "kind": "object",
                 "observations": [{"time": .458, "box": [680, 50, 890, 290]}]},
            ],
            "entity_event_candidates": [{
                "text": "A tool meets the board.", "start": .417, "end": .458,
                "participants": [{"entity_id": "0.000:1", "role": "tool"},
                                 {"entity_id": "0.000:2", "role": "affected"}],
                "contact_observations": [{"time": .417, "tool_id": "0.000:1", "affected_id": "0.000:2",
                                          "point": [230, 430]}],
            }],
        }
        self.job_cli("analyze", self.source, self.job)
        self.analyze_scene.reset_mock()
        report = json.loads(self.cli("evidence", self.job, "--mode", "scene", "--scene", "1", "--format", "json"))
        self.analyze_scene.assert_not_called()
        items = {row["kind"]: row for row in report["items"]}
        start = items["action_start"]
        self.assertEqual(start["action_status"], "review_only")
        self.assertEqual([frame["decoded_seconds"] for frame in start["frames"]], [.417, .458])
        self.assertTrue(Path(start["image"]).is_file())
        self.assertIsNone(items["action_end"]["image"])
        self.assertEqual(items["action_end"]["frames"][1]["status"], "unavailable")
        movement = items["placement_motion"]
        self.assertEqual(movement["action_status"], "confirmed")
        self.assertEqual([frame["decoded_seconds"] for frame in movement["frames"]], [.5, .958])
        self.assertTrue(Path(movement["image"]).is_file())
        self.assertEqual([frame["decoded_seconds"] for frame in items["placement_rest"]["frames"]], [.958, 1.208])
        lift = items["lift_evidence"]
        self.assertEqual(lift["action_status"], "confirmed")
        self.assertEqual([frame["decoded_seconds"] for frame in lift["frames"]], [.333, .667])
        self.assertEqual(lift["support"], "board")
        self.assertEqual([frame["decoded_seconds"] for frame in items["visibility_return"]["frames"]], [2.5, 3.0])
        self.assertNotIn("action_status", items["visibility_return"])
        self.assertEqual(items["tracking_lost"]["frames"][0]["decoded_seconds"], 2.0)
        overview = items["entity_observations"]
        self.assertEqual([frame["decoded_seconds"] for frame in overview["frames"]], [.417, .458])
        self.assertEqual([item["label"] for item in overview["frames"][1]["entities"]], ["board", "idle drill"])
        candidate = items["entity_event_review"]
        self.assertEqual(candidate["action_status"], "review_only")
        self.assertEqual([row["role"] for frame in candidate["frames"] for row in frame["entities"]], [
            "tool", "affected", "affected",
        ])
        self.assertEqual(candidate["frames"][0]["contact_points"][0]["point"], [230, 430])
        self.assertNotIn("contact_points", candidate["frames"][1])
        self.assertEqual(candidate["frames"][0]["entities"][0]["box"], [50, 190, 240, 470])
        self.assertEqual(candidate["frames"][0]["entities"][0]["localization"]["coarse_box"], [40, 180, 250, 480])
        self.assertTrue(Path(candidate["image"]).is_file())
        self.assertTrue(Path(overview["image"]).is_file())
        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(manifest["analysis_evidence"]["1"]["analysis_revision"], report["analysis_revision"])
        self.assertEqual(read_json(Path(report["index"])), report)

        self.analyze_scene.return_value = {"summary": "A different scene description."}
        self.job_cli("analyze", self.source, self.job, "--refresh")
        self.assertEqual(read_json(self.job / "manifest.json")["analysis_evidence"], {})

    def test_changed_narration_requires_new_subtitles_and_mix(self) -> None:
        self.start_script("--only", "analyze,script")
        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.cli("mix", self.job, "--no-bgm")

        # Manual caption changes are a supported input to render.
        subtitles = self.job / "subtitles.srt"
        subtitles.write_text(subtitles.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.cli("render", self.job, "--subtitle-mode", "selectable")

        script = self.job / "script.json"
        data = read_json(script)
        data["segments"][0]["text"] = "Manually revised narration."
        atomic_write_json(script, data)
        self.assertIn("reachreel voiceover", self.cli("render", self.job, "--subtitle-mode", "selectable", expected=1))
        self.cli("voiceover", self.job)
        self.assertIn("reachreel subtitle", self.cli("render", self.job, "--subtitle-mode", "selectable", expected=1))
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        self.assertIn("reachreel mix", self.cli("render", self.job, "--subtitle-mode", "selectable", expected=1))
        self.cli("mix", self.job, "--no-bgm")
        self.cli("render", self.job, "--subtitle-mode", "selectable")

    def test_subtitle_and_mix_require_explicit_tts(self) -> None:
        self.start_script("--review-script")
        timeline = self.job / "timeline.json"
        narration = self.job / "narration.wav"
        for dependency in (timeline, narration):
            if dependency == narration:
                self.cli("voiceover", self.job)
            for command in (
                ("subtitle", self.job, "--subtitle-timing", "segments"),
                ("mix", self.job, "--no-bgm"),
                ("make", self.job, "--only", "subtitle,mix",
                 "--subtitle-timing", "segments", "--no-bgm"),
            ):
                with self.subTest(dependency=dependency.name, command=command[0]):
                    dependency.unlink(missing_ok=True)
                    self.synthesize.reset_mock()
                    self.assertIn("reachreel voiceover", self.cli(*command, expected=1))
                    self.synthesize.assert_not_called()
                    self.assertFalse(dependency.exists())

    def test_resuming_uses_explicit_config_and_preserves_other_saved_settings(self) -> None:
        initial = self.root / "initial.toml"
        changed = self.root / "changed.toml"
        initial.write_text('bgm_volume = 0.20\npreset = "ultrafast"\n', encoding="utf-8")
        changed.write_text(
            'bgm_volume = 0.15\noutput_height = 120\nsubtitle_model = "config-model"\n',
            encoding="utf-8",
        )
        self.start_script("--review-script", "--config", initial)
        self.cli("voiceover", self.job)
        self.cli("subtitle", self.job, "--subtitle-timing", "segments")
        with patch.dict(os.environ, {"REACHREEL_WHISPER_MODEL": "env-model"}):
            self.cli("mix", self.job, "--no-bgm", "--config", changed)

        manifest = read_json(self.job / "manifest.json")
        self.assertEqual(manifest["settings_snapshot"]["bgm_volume"], 0.15)
        self.assertEqual(manifest["settings_snapshot"]["preset"], "ultrafast")
        self.assertEqual(manifest["settings_snapshot"]["subtitle_model"], "env-model")
        self.cli("render", self.job, "--config", changed, "--height", "90", "--subtitle-mode", "selectable")
        stream = ffprobe_json(self._recorded_output())["streams"][0]
        self.assertEqual(stream["height"], 90)

    def test_package_uses_saved_evidence_and_kept_source_frames(self) -> None:
        self.job_cli("analyze", self.source, self.job, "--content-language", "en")
        scenes_path = self.job / "scenes.json"
        analysis = read_json(scenes_path)
        template = analysis["scenes"][0]
        analysis["scenes"] = [
            {**template, "id": scene_id, "start": start, "end": end, "summary": summary}
            for scene_id, start, end, summary in (
                (1, 0, 2, "A removed opening shot."),
                (2, 2, 3, "A moving test pattern."),
                (3, 3, 6, "A close view of colorful shapes."),
            )
        ]
        atomic_write_json(scenes_path, analysis)
        self.cli("edit", self.job, "--keep-ranges", "2-4")

        def choose_close_view(messages, **_):
            choices = json.loads(messages[0]["content"].strip().splitlines()[-1])
            cover = next(choice["candidate"] for choice in choices if choice["scene"] == 3)
            return json.dumps({
                "titles": ["Moving Shapes", "A Shifting Pattern"],
                "description": "Colorful shapes move across the screen.",
                "cover_candidate": cover,
            })

        with patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=choose_close_view) as model:
            result = json.loads(self.cli("prepare-post", self.job, "--video-context", "A test clip.", "--format", "json"))
        prompt = model.call_args.args[0][0]["content"]
        self.assertIn("A moving test pattern.", prompt)
        self.assertIn("A test clip.", prompt)
        self.assertIn("Cover candidates", prompt)
        self.assertNotIn("A removed opening shot.", prompt)
        metadata = read_json(Path(result["metadata"]))
        self.assertEqual(metadata["titles"], ["Moving Shapes", "A Shifting Pattern"])
        self.assertEqual(metadata["description"], "Colorful shapes move across the screen.")
        self.assertEqual(metadata["content_language"], "en")
        self.assertEqual(metadata["cover"]["scene_id"], 3)
        self.assertTrue(3 <= metadata["cover"]["source_time"] < 4)
        self.assertEqual(ffprobe_json(Path(result["cover"]))["streams"][0]["codec_name"], "mjpeg")
        self.assertEqual(read_json(self.job / "manifest.json")["publishing_package"], result)
        self.assertFalse((self._recorded_output()).exists())

        metadata_path = Path(result["metadata"])
        metadata["description"] = "An edited description."
        atomic_write_json(metadata_path, metadata)
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value="invalid output"):
            self.cli("prepare-post", self.job, expected=1)
        self.assertEqual(read_json(metadata_path)["description"], "An edited description.")
        self.assertEqual(read_json(self.job / "manifest.json")["publishing_package"], result)

    def test_run_package_shortcut_and_dry_run(self) -> None:
        planned = json.loads(self.job_cli(
            "plan", self.source, self.job, "--content-language", "en", "--voice-engine", "say",
            "--only", "analyze", "--prepare-post", "--format", "json",
        ))
        self.assertTrue(planned["publishing_package"])
        self.assertFalse(self.job.exists())
        response = '{"titles":["Moving Shapes","Shifting Colors"],"description":"Shapes move.","cover_candidate":1}'
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=response):
            summary = json.loads(self.start_script(
                "--prepare-post", "--subtitle-timing", "segments", "--no-bgm", "--subtitle-mode", "selectable", "--skip-video-check", "--format", "json",
            ))
        self.assertTrue(Path(summary["publishing_package"]["cover"]).is_file())
        self.assertEqual(summary["stages_executed"][-1], "render")
        self.assertTrue(Path(summary["output"]).is_file())
