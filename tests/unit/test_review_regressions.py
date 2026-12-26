"""Regression and acceptance tests covering review findings B1-B2, C01-C31, and P0/P1 acceptance gates."""
from __future__ import annotations

import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.root import main
from reachreel.core.cache import cache_stats, clean_cache
from reachreel.core.config import (
    Settings,
    parse_setting_value,
    read_config_file,
    remove_config_setting,
    write_config_setting,
)
from reachreel.core.util import atomic_write_json, ffmpeg_bin, ffmpeg_full, find_ffmpeg, run
from reachreel.domain.cuts import CutClip, CutList, load_cuts
from reachreel.domain.models import NarrationSegment, Scene
from reachreel.domain.timeline import place_segments
from reachreel.engines.tts import SayEngine, preview_voice
from reachreel.engines.vlm import (
    OllamaClient,
    OllamaError,
    analyze_scene_travel,
    analyze_scenes,
    analyze_travel_arc,
)
from reachreel.i18n import current_language, set_language
from reachreel.media.audio import mix_audio
from reachreel.media.edit_export import write_edit_bundle
from reachreel.media.render import render
from reachreel.media.scenes import probe_video
from reachreel.media.subtitles import (
    _merge_orphans,
    cues_from_asr,
    cues_from_timeline,
    validate_srt,
    write_srt,
)
from reachreel.pipeline.context import workdir_write_lock
from reachreel.pipeline.diagnostics import doctor_report
from reachreel.pipeline.orchestrator import Pipeline, _parse_script_md_updates
from reachreel.pipeline.qa import _freeze_intervals
from reachreel.server.app import STATIC_DIR, create_server
from reachreel.server.runner import JobRunner, _normalize_studio_stages


def _write_wav(path: Path, *, duration: float = 0.5, sample_rate: int = 16000, value: int = 1000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(duration * sample_rate)
    sample = int(value).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(sample_rate)
        fh.writeframes(sample * frames)


class CacheSafetyTests(unittest.TestCase):
    """B1: Cache cleanup must only delete ReachReel-owned cache entries."""

    def test_clean_cache_preserves_unrelated_user_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "shared"
            (root / "vlm").mkdir(parents=True)
            (root / "tts").mkdir(parents=True)
            (root / "vlm" / "clip1.json").write_text("{}", encoding="utf-8")
            (root / "tts" / "seg1.wav").write_bytes(b"RIFF" + b"\x00" * 50)
            # Unrelated user files inside the same configured cache_dir
            config_file = root / "config.toml"
            manifest_file = root / "manifest.json"
            unrelated_media = root / "vacation.mp4"
            unrelated_in_vlm = root / "vlm" / "notes.txt"
            config_file.write_text('quality = "high"\n', encoding="utf-8")
            manifest_file.write_text('{"schema_version": 1}\n', encoding="utf-8")
            unrelated_media.write_bytes(b"video")
            unrelated_in_vlm.write_text("keep me", encoding="utf-8")

            preview = cache_stats(root)
            self.assertEqual(preview["files"], 2)
            cleaned = clean_cache(root)
            self.assertEqual(cleaned, preview)

            self.assertFalse((root / "vlm" / "clip1.json").exists())
            self.assertFalse((root / "tts" / "seg1.wav").exists())
            self.assertTrue(config_file.is_file())
            self.assertTrue(manifest_file.is_file())
            self.assertTrue(unrelated_media.is_file())
            self.assertTrue(unrelated_in_vlm.is_file())

    def test_clean_cache_refuses_home_and_root_directories(self) -> None:
        with self.assertRaises(ValueError):
            clean_cache(Path("/"))
        with self.assertRaises(ValueError):
            clean_cache(Path.home())


class StudioUiAndGovernanceTests(unittest.TestCase):
    """B2, C01-C07, P0 governed writes, P0 execution outcomes, P1 worker lifecycle."""

    def test_studio_html_separates_i18n_label_from_seg_gain_val(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('<span data-i18n="seg_gain">Gain (dB)</span>: <strong id="seg-gain-val">0.0</strong>', html)
        self.assertNotIn('data-i18n="seg_gain">Gain (dB): <strong', html)

    def test_studio_js_uses_canonical_loudness_and_source_split_and_localized_logs(self) -> None:
        js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("loudness: parseFloat($(\"set-lufs\").value)", js)
        self.assertNotIn("target_lufs", js)
        self.assertIn("isSourcePreview", js)
        self.assertIn("formatEventLine", js)
        self.assertIn("renderLogs(state.events)", js)

    def test_runner_normalizes_profile_and_vlm_and_handles_stop_and_spawn_cancel(self) -> None:
        self.assertEqual(_normalize_studio_stages(["probe", "profile", "vlm", "script"]), ["vlm", "script"])
        self.assertEqual(_normalize_studio_stages(["profile"]), ["vlm"])

        runner = JobRunner()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                wd = Path(tmp) / "job"
                wd.mkdir()
                # Malformed JSONL lines are tolerated and SSE reconnect with `since` skips old events
                (wd / "events.jsonl").write_text(
                    '{"seq": 1, "type": "log", "msg": "one"}\n'
                    '{not valid json\n'
                    '{"seq": 2, "type": "log", "msg": "two"}\n',
                    encoding="utf-8",
                )
                events = runner.read_events(wd, since=1)
                self.assertEqual([e["seq"] for e in events], [2])

                # Pause during spawn and cancel before process is installed
                entered_spawn = threading.Event()
                release_spawn = threading.Event()
                terminated = threading.Event()

                class _FakeProc:
                    pid = 999999
                    stdin = None
                    stdout = iter(())

                    def poll(self) -> int | None:
                        return None if not terminated.is_set() else -15

                    def terminate(self) -> None:
                        terminated.set()

                    def kill(self) -> None:
                        terminated.set()

                    def wait(self, timeout: float | None = None) -> int:
                        return -15

                def _slow_popen(*args, **kwargs):
                    entered_spawn.set()
                    release_spawn.wait(timeout=3.0)
                    return _FakeProc()

                with (
                    patch("reachreel.server.runner.subprocess.Popen", side_effect=_slow_popen),
                    patch.object(runner, "_terminate_proc", side_effect=lambda p, **kw: terminated.set()),
                ):
                    runner.enqueue("job1", wd, ["script"])
                    self.assertTrue(entered_spawn.wait(timeout=3.0))
                    self.assertTrue(runner.cancel("job1"))
                    release_spawn.set()
                    deadline = time.monotonic() + 3.0
                    while runner.job_state("job1") != "idle" and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(terminated.is_set())
                    self.assertEqual(runner.job_state("job1"), "idle")
        finally:
            runner.stop()
        # Reject enqueue after stop
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(RuntimeError):
            runner.enqueue("job2", Path(tmp), ["script"])

    def test_studio_http_settings_governance_and_strict_qa_continuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "work"
            job = root / "pinned_job"
            job.mkdir(parents=True)
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"0" * 16)
            atomic_write_json(
                job / "manifest.json",
                {
                    "schema_version": 2,
                    "video": {"path": str(video), "duration": 6.0, "width": 640, "height": 360, "fps": 24.0, "has_audio": True},
                    "settings_snapshot": {"loudness": -14.0, "bgm_volume": 0.2},
                    "artifact_inputs": {},
                },
            )
            atomic_write_json(job / "scenes.json", {"video": {"path": str(video), "duration": 6.0}, "scenes": []})
            atomic_write_json(job / "script.json", {"segments": []})
            atomic_write_json(job / "timeline.json", {"segments": [], "total_chars": 0})
            _write_wav(job / "narration.wav", duration=0.2)
            _write_wav(job / "mix.wav", duration=0.2)
            (job / "subtitles.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            (job / "final.mp4").write_bytes(b"mp4")
            atomic_write_json(
                job / "qa.json",
                {"status": "warn", "summary": {"pass": 1, "warn": 1, "fail": 0}, "checks": [{"id": "c1", "status": "warn", "message": "w"}]},
            )

            httpd, state = create_server(
                work_root=root,
                pinned_workdir=job,
                port=0,
                token="test-token",
                write_token_file=False,
            )
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            port = httpd.server_address[1]
            base = f"http://127.0.0.1:{port}"

            def _req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
                data = json.dumps(body).encode("utf-8") if body is not None else None
                req = urllib.request.Request(
                    f"{base}{path}",
                    data=data,
                    method=method,
                    headers={
                        "X-ReachReel-Token": "test-token",
                        "Content-Type": "application/json",
                    },
                )
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))

            try:
                # 1. Invalid patch key rejected with 400
                code, payload = _req("PUT", "/api/jobs/pinned_job/settings", {"target_lufs": -16.0})
                self.assertEqual(code, 400)
                self.assertFalse(payload.get("ok", True))

                # 2. Valid canonical loudness patch succeeds on pinned job
                code, payload = _req("PUT", "/api/jobs/pinned_job/settings", {"loudness": -16.0})
                self.assertEqual(code, 200)
                self.assertEqual(payload["updated"]["loudness"], -16.0)

                # 3. Lock contention returns HTTP 409
                with workdir_write_lock(job):
                    code, payload = _req("PUT", "/api/jobs/pinned_job/settings", {"loudness": -15.0})
                    self.assertEqual(code, 409)

                # 4. Strict QA warning schedules qa via continuation_stages()
                with (
                    patch.object(
                        state,
                        "call_capability",
                        return_value={
                            "pending_stages": [],
                            "qa": {"status": "warn"},
                            "artifacts": {"output": str(job / "final.mp4")},
                        },
                    ),
                    patch.object(
                        state.runner,
                        "enqueue",
                        return_value={"queued": True, "job_id": "pinned_job", "stages": ["qa"], "state": "queued"},
                    ) as mock_enqueue,
                ):
                    code, payload = _req(
                        "POST",
                        "/api/jobs/pinned_job/stages",
                        {"stages": "pending", "qa_strict": True},
                    )
                    self.assertEqual(code, 202)
                    self.assertTrue(payload["queued"])
                    self.assertEqual(mock_enqueue.call_args.args[2], ["qa"])
            finally:
                httpd.shutdown()
                httpd.server_close()
                state.close()


class PipelineAndMediaIntegrityTests(unittest.TestCase):
    """C08-C21, P0 subtitle preservation, P0 music attribution, P1 audio fallback."""

    def test_c08_immutable_segment_recording_replacement_and_undo(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"v")
            wd = root / "job"
            wd.mkdir()
            atomic_write_json(wd / "manifest.json", {"schema_version": 2, "video": {"path": str(video), "duration": 5.0}})
            atomic_write_json(wd / "scenes.json", {"video": {"path": str(video), "duration": 5.0}, "scenes": [{"id": 1, "start": 0.0, "end": 5.0, "frames": []}]})
            atomic_write_json(wd / "script.json", {"segments": [{"id": 1, "scene_ids": [1], "text": "Hello", "enabled": True}]})
            rec1 = root / "rec1.wav"
            rec2 = root / "rec2.wav"
            _write_wav(rec1, duration=0.5, value=1000)
            _write_wav(rec2, duration=0.5, value=5000)

            pipe = Pipeline(video, Settings(), workdir=wd, resume=True, create_dir=False)
            pipe.import_artifacts(segment_audio=[(1, rec1)])
            script1 = json.loads((wd / "script.json").read_text(encoding="utf-8"))
            override1 = script1["segments"][0]["audio_override"]

            pipe.import_artifacts(segment_audio=[(1, rec2)])
            script2 = json.loads((wd / "script.json").read_text(encoding="utf-8"))
            override2 = script2["segments"][0]["audio_override"]

            self.assertNotEqual(override1, override2)
            self.assertTrue((wd / override1).is_file())
            self.assertTrue((wd / override2).is_file())

            pipe.undo_last_edit()
            script_undo = json.loads((wd / "script.json").read_text(encoding="utf-8"))
            self.assertEqual(script_undo["segments"][0]["audio_override"], override1)
            self.assertTrue((wd / override1).is_file())

    def test_c10_reference_voice_persists_across_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.wav"
            ref.write_bytes(b"RIFF" + b"\x00" * 40)
            inherited = {
                "tts_engine": "qwen3",
                "tts_ref_audio": str(ref.resolve()),
                "tts_ref_text": "hello world",
            }
            resumed = Settings.from_config_values({}, inherited=inherited)
            self.assertEqual(resumed.tts_engine, "qwen3")
            self.assertEqual(resumed.tts_ref_audio, str(ref.resolve()))

    def test_c11_timeline_speedup_never_compounds_above_max_speedup(self) -> None:
        scenes = [
            Scene(id=1, start=0.0, end=2.0),
            Scene(id=2, start=2.0, end=4.0),
        ]
        segs = [
            NarrationSegment(id=1, scene_ids=[1], text="First long narration", duration=3.0),
            NarrationSegment(id=2, scene_ids=[2], text="Second long narration", duration=3.0),
        ]
        settings = Settings(max_speedup=1.32, start_offset=0.2, tail_padding=0.2, min_gap_seconds=0.2)
        orig_dur = segs[0].duration
        place_segments(segs, scenes, video_duration=4.0, settings=settings, estimate_only=True)
        effective_speedup = orig_dur / segs[0].duration
        self.assertLessEqual(effective_speedup, settings.max_speedup + 0.02)

    def test_c12_malformed_cuts_raises_instead_of_returning_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "cuts.json"
            bad.write_text("{damaged json", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_cuts(bad)

    def test_c13_markdown_import_preserves_escaped_pipes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "script.md"
            md.write_text(
                "| # | Scenes | Time | Status | Text |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| 1 | 1 | 0.0-2.0s | ok | A \\| B \\| C |\n",
                encoding="utf-8",
            )
            updates = _parse_script_md_updates(md)
            self.assertEqual(updates[1], "A | B | C")

    def test_c14_c15_c16_subtitle_preservation_limits_and_strict_validation(self) -> None:
        # C15: orphan merging respects max_chars
        self.assertEqual(_merge_orphans(["Hello", "!"], max_chars=5), ["Hello", "!"])
        self.assertEqual(_merge_orphans(["Hi", "!"], max_chars=5), ["Hi!"])

        # C14: short segment preserves all words without dropping trailing cues
        seg = NarrationSegment(id=1, scene_ids=[1], text="One two three", start=0.0, end=1.5, duration=1.5)
        cues = cues_from_timeline([seg], max_chars=5, max_lines=1)
        self.assertEqual(" ".join(c.text for c in cues), "One two three")
        self.assertTrue(all(c.end > c.start for c in cues))
        self.assertTrue(all(len(line) <= 5 for c in cues for line in c.text.splitlines()))

        asr_cues = cues_from_asr(
            {"segments": [{"start": 0.0, "end": 1.0, "text": "One two three"}]},
            max_chars=5,
            max_lines=1,
        )
        self.assertEqual(" ".join(c.text for c in asr_cues), "One two three")

        # C16: validate_srt rejects invalid timestamps and malformed blocks
        with tempfile.TemporaryDirectory() as tmp:
            bad_ts = Path(tmp) / "bad_ts.srt"
            bad_ts.write_text("1\nINVALID --> 00:00:02,000\nHello\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_srt(bad_ts)

            bad_block = Path(tmp) / "bad_block.srt"
            bad_block.write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nGood\n\n"
                "garbage block without timing\nstill garbage\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                validate_srt(bad_block)

    def test_c17_freeze_detection_retains_final_unclosed_interval(self) -> None:
        fake_stderr = (
            "[freezedetect] lavfi.freezedetect.freeze_start: 0\n"
            "[freezedetect] lavfi.freezedetect.freeze_end: 4.0\n"
            "[freezedetect] lavfi.freezedetect.freeze_start: 5.0\n"
        )
        fake_proc = subprocess.CompletedProcess([], 0, "", fake_stderr)
        with patch("reachreel.pipeline.qa.run", return_value=fake_proc):
            intervals = _freeze_intervals(Path("dummy.mp4"))
        self.assertEqual(intervals, [(0.0, 4.0), (5.0, float("inf"))])

    def test_c18_apostrophe_path_renders_subtitles_cleanly(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory(prefix="Jane's_") as tmp:
            root = Path(tmp)
            video = root / "src.mp4"
            audio = root / "mix.wav"
            srt = root / "subtitles.srt"
            out = root / "out.mp4"
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=black:s=320x240:r=10:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
            ])
            _write_wav(audio, duration=1.0)
            from reachreel.domain.models import Cue

            write_srt([Cue(0.0, 0.9, "Hello Jane's world")], srt)
            burned = render(
                video=video,
                audio=audio,
                subtitles=srt,
                out=out,
                settings=Settings(output_height=240),
                burn=True,
            )
            self.assertTrue(out.is_file())
            if ffmpeg_full():
                self.assertTrue(burned)

    def test_c19_edit_export_trims_ambient_audio_to_cuts(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.mp4"
            # 4s video with audio
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=blue:s=320x240:r=10:d=4",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
            ])
            nar = root / "narration.wav"
            _write_wav(nar, duration=2.0)
            srt = root / "subtitles.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,500\nHi\n", encoding="utf-8")
            info = probe_video(src)
            cuts = CutList(clips=[CutClip(id=1, start=2.0, end=4.0)], source_duration=info.duration)
            dest = root / "bundle"
            write_edit_bundle(
                dest,
                source=info,
                narration=nar,
                subtitles=srt,
                mix=None,
                settings=Settings(output_height=240),
                video_format="mp4",
                cuts=cuts,
                overwrite=True,
            )
            ambient_wav = dest / "ambient.wav"
            self.assertTrue(ambient_wav.is_file())
            with wave.open(str(ambient_wav), "rb") as fh:
                amb_dur = fh.getnframes() / float(fh.getframerate())
            self.assertAlmostEqual(amb_dur, 2.0, delta=0.15)

    def test_c20_c21_bgm_attribution_survives_mix_and_disabled_bgm_not_exported(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=black:s=320x240:r=10:d=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
            ])
            wd = root / "job"
            wd.mkdir()
            bgm_dir = root / "bgm"
            bgm_dir.mkdir()
            track = bgm_dir / "track.wav"
            _write_wav(track, duration=1.0)
            atomic_write_json(
                bgm_dir / "manifest.json",
                {"tracks": [{"file": "track.wav", "title": "Sunset Walk", "author": "Jane Doe", "license": "CC-BY 4.0"}]},
            )
            atomic_write_json(wd / "manifest.json", {"schema_version": 2, "video": {"path": str(video), "duration": 2.0}})
            atomic_write_json(wd / "scenes.json", {"video": {"path": str(video), "duration": 2.0}, "scenes": [{"id": 1, "start": 0.0, "end": 2.0, "frames": []}]})
            atomic_write_json(wd / "script.json", {"segments": [{"id": 1, "scene_ids": [1], "text": "Hi", "enabled": True}]})
            _write_wav(wd / "narration.wav", duration=1.0)
            atomic_write_json(wd / "timeline.json", {"segments": [{"id": 1, "scene_ids": [1], "text": "Hi", "start": 0.0, "end": 1.0, "duration": 1.0, "enabled": True}]})

            pipe = Pipeline(video, Settings(bgm_dir=str(bgm_dir)), workdir=wd, resume=True, create_dir=False)
            pipe.import_artifacts(bgm_file=track)
            pipe._segments = [NarrationSegment(id=1, scene_ids=[1], text="Hi", start=0.0, end=1.0, duration=1.0, enabled=True)]
            pipe.make_mix(bgm_file=None, no_bgm=False)
            self.assertEqual((pipe.bgm_metadata or {}).get("author"), "Jane Doe")
            self.assertEqual((pipe.bgm_metadata or {}).get("license"), "CC-BY 4.0")
            from reachreel.media.audio import bgm_license_markdown

            credits_md = bgm_license_markdown([pipe.bgm_metadata])
            self.assertIn("Jane Doe", credits_md)
            self.assertIn("CC-BY 4.0", credits_md)

            # C21: when no_bgm=True in manifest, stale bgm_loop.wav must not be passed to export
            manifest = json.loads((wd / "manifest.json").read_text(encoding="utf-8"))
            manifest["no_bgm"] = True
            atomic_write_json(wd / "manifest.json", manifest)
            _write_wav(wd / "bgm_loop.wav", duration=1.0)
            (wd / "subtitles.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            with (
                patch.object(pipe, "_require_current"),
                patch("reachreel.media.edit_export.write_edit_bundle") as mock_export,
            ):
                pipe.export_edit(destination=root / "exp", overwrite=True)
                self.assertIsNone(mock_export.call_args.kwargs["bgm"])

    def test_p1_loudnorm_first_pass_failure_falls_back_to_usable_mix(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=black:s=320x240:r=10:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
            ])
            nar = root / "nar.wav"
            _write_wav(nar, duration=1.0)
            out_wav = root / "mix.wav"
            with patch("reachreel.media.audio._parse_loudnorm_json", return_value=None):
                mix_audio(
                    video=video,
                    narration_wav=nar,
                    bgm_wav=None,
                    out_wav=out_wav,
                    duration=1.0,
                    has_ambient=False,
                    settings=Settings(),
                    has_narration=True,
                )
            self.assertTrue(out_wav.is_file())
            self.assertGreater(out_wav.stat().st_size, 44)

    def test_p0_rotation_metadata_portrait_render_dimensions_agree(self) -> None:
        if not find_ffmpeg():
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "rotated.mp4"
            # Create landscape 320x180 video tagged with 90-degree display rotation (effective portrait 180x320)
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-display_rotation", "90",
                "-f", "lavfi", "-i", "color=red:s=320x180:r=10:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(src),
            ])
            info = probe_video(src)
            self.assertLess(info.width, info.height)
            audio = root / "mix.wav"
            _write_wav(audio, duration=1.0)
            srt = root / "sub.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:00,900\nHi\n", encoding="utf-8")
            out = root / "rendered.mp4"
            render(
                video=src,
                audio=audio,
                subtitles=srt,
                out=out,
                settings=Settings(output_height=0),
                burn=False,
            )
            rendered_info = probe_video(out)
            self.assertLess(rendered_info.width, rendered_info.height)
            self.assertEqual((rendered_info.width, rendered_info.height), (info.width, info.height))


class EngineDiagnosticsAndConfigTests(unittest.TestCase):
    """C22-C29, P0 localization, P0 model failure recovery."""

    def test_c22_shared_travel_cache_restores_travel_arc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "f1.jpg"
            f2 = root / "f2.jpg"
            f1.write_bytes(b"frame1")
            f2.write_bytes(b"frame2")
            scenes1 = [
                Scene(id=1, start=0.0, end=5.0, frames=[str(f1)]),
                Scene(id=2, start=5.0, end=10.0, frames=[str(f2)]),
            ]
            scenes2 = [
                Scene(id=1, start=0.0, end=5.0, frames=[str(f1)]),
                Scene(id=2, start=5.0, end=10.0, frames=[str(f2)]),
            ]
            shared = root / "shared.json"
            arc_payload = {
                "place": "Kyoto",
                "arc_summary": "Morning street walk",
                "mood_arc": "calm -> warm",
                "peak_window": [5.0, 9.0],
                "curated_scene_ids": [1, 2],
            }
            scene_results = [
                {"summary": "Gate", "place": "Kyoto", "details": [], "mood": "calm", "narration_hint": "", "subjects": [], "actions": [], "timed_actions": [], "frame_facts": [], "entities": [], "entity_event_candidates": []},
                {"summary": "Shrine", "place": "Kyoto", "details": [], "mood": "warm", "narration_hint": "", "subjects": [], "actions": [], "timed_actions": [], "frame_facts": [], "entities": [], "entity_event_candidates": []},
            ]
            arc_out1: dict = {}
            with patch("reachreel.engines.vlm.analyze_travel_arc", return_value=(arc_payload, scene_results)) as mock_arc:
                analyze_scenes(
                    scenes1,
                    base_url="http://localhost:11434",
                    model="m",
                    cache_path=root / "wd1.json",
                    shared_cache_path=shared,
                    analysis_mode="travel",
                    continuous_take=True,
                    audio_context="wind",
                    travel_arc_out=arc_out1,
                )
                self.assertEqual(mock_arc.call_count, 1)
                self.assertEqual(arc_out1["place"], "Kyoto")

            arc_out2: dict = {}
            with patch("reachreel.engines.vlm.analyze_travel_arc", side_effect=AssertionError("should use cache")):
                analyze_scenes(
                    scenes2,
                    base_url="http://localhost:11434",
                    model="m",
                    cache_path=root / "wd2.json",
                    shared_cache_path=shared,
                    analysis_mode="travel",
                    continuous_take=True,
                    audio_context="wind",
                    travel_arc_out=arc_out2,
                )
            self.assertEqual(arc_out2["place"], "Kyoto")
            self.assertEqual(scenes2[0].summary, "Gate")

    def test_c23_malformed_ollama_response_raises_ollama_error_not_index_error(self) -> None:
        client = OllamaClient("http://localhost:11434", "fake")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return b'{"choices": []}'

        with (
            patch("reachreel.engines.vlm.urllib.request.urlopen", return_value=_FakeResp()),
            self.assertRaises(OllamaError),
        ):
            client.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_c24_travel_analysis_rejects_zero_decoded_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            corrupt = Path(tmp) / "corrupt.jpg"
            corrupt.write_bytes(b"not a jpeg")
            scene = Scene(id=1, start=0.0, end=5.0, frames=[str(corrupt)])
            client = OllamaClient("http://localhost:11434", "fake")
            with patch.object(client, "chat", side_effect=AssertionError("must not call VLM with zero images")):
                res = analyze_scene_travel(client, scene, content_language="en")
                self.assertEqual(res["quality"]["code"], "vlm.no_frames")
                arc, arc_res = analyze_travel_arc(client, [scene], content_language="en")
                self.assertIsNone(arc)
                self.assertIsNone(arc_res)

    def test_c25_preview_voice_works_with_say_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "preview.wav"
            with patch.object(SayEngine, "synthesize", return_value=1.2) as mock_synth:
                dur = preview_voice("Samantha", Settings(tts_engine="say"), out_wav=out)
            self.assertAlmostEqual(dur, 1.2)
            mock_synth.assert_called_once()
            self.assertNotIn("voice", mock_synth.call_args.kwargs)

    def test_c26_doctor_matches_exact_model_tag_and_bilingual_diagnostics(self) -> None:
        fake_tags = json.dumps({"models": [{"name": "qwen3-vl:2b"}, {"name": "qwen3:latest"}]}).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return fake_tags

        prev = current_language()
        try:
            for lang in ("en", "zh-CN"):
                set_language(lang)
                with patch("urllib.request.urlopen", return_value=_FakeResp()):
                    rep = doctor_report(Settings(vision_model="qwen3-vl:8b-instruct", llm_model="qwen3"))
                by_id = {c["id"]: c for c in rep["checks"]}
                self.assertFalse(by_id["model.qwen3-vl:8b-instruct"]["ok"])
                self.assertTrue(by_id["model.qwen3"]["ok"])
                self.assertTrue(by_id["model.qwen3-vl:8b-instruct"]["hint"].startswith("ollama pull "))
        finally:
            set_language(prev)

    def test_c27_c28_c29_config_toml_comments_tts_aliases_and_ollama_url_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                "[qa] # custom thresholds\n"
                "freeze_min_seconds = 5.0\n\n"
                "[tts]\n"
                "speed = 0.95\n",
                encoding="utf-8",
            )
            # C27: editing under commented header does not create duplicate table
            write_config_setting(cfg, "qa_freeze_min_seconds", 6.5)
            parsed = read_config_file(cfg)
            self.assertEqual(parsed["qa"]["freeze_min_seconds"], 6.5)

            # C28: setting canonical tts_speed supersedes [tts] speed alias
            write_config_setting(cfg, "tts_speed", 1.2)
            self.assertAlmostEqual(Settings.load(cfg).tts_speed, 1.2)
            self.assertTrue(remove_config_setting(cfg, "tts_speed"))
            self.assertAlmostEqual(Settings.load(cfg).tts_speed, Settings().tts_speed)

            # C29: invalid ollama_url rejected before persistence
            with self.assertRaises(ValueError):
                parse_setting_value("ollama_url", "not-a-url")

            cfg.write_text('ollama_url = "ftp://bad"\n', encoding="utf-8")
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = main(["config", "get", "ollama_url", "--config", str(cfg)])
            self.assertNotEqual(rc, 0)

    def test_c09_partial_make_preserves_pending_settings_for_later_stages(self) -> None:
        from reachreel.pipeline.production_service import run_make

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"v")
            wd = root / "job"
            wd.mkdir()
            atomic_write_json(
                wd / "manifest.json",
                {
                    "schema_version": 2,
                    "video": {"path": str(video), "duration": 5.0},
                    "settings_snapshot": {"tts_speed": 1.0},
                    "artifact_inputs": {},
                },
            )
            with patch.object(Pipeline, "run", return_value=wd / "final.mp4") as mock_run, patch.object(
                Pipeline, "run_summary", return_value={"ok": True, "exit_code": 0}
            ):
                run_make(
                    {"source": str(wd), "only": "probe", "voice_speed": 1.5},
                    preview_only=False,
                )
            invalidated = mock_run.call_args.kwargs["invalidate_settings_stages"]
            self.assertIn("tts", invalidated)

    def test_c30_benchmark_prevents_double_counting_while_preserving_phase_sharing(self) -> None:
        from scripts.analyze_benchmark import score_key_actions

        scenes = [
            {
                "id": 1,
                "start": 0.0,
                "end": 10.0,
                "timed_actions": [
                    {
                        "text": "clear pass",
                        "subject": "knife",
                        "start": 4.0,
                        "end": 8.0,
                        "from_frame": 1,
                        "to_frame": 2,
                        "phase_evidence": {
                            "before": 1.0,
                            "active": 4.0,
                            "after": 8.0,
                            "context_end": 9.0,
                            "observations": ["approach", "cut", "clear"],
                            "identity": "blade",
                        },
                    }
                ],
            }
        ]
        # Two distinct repetition labels with the SAME phase ("after") must not both confirm from one observation
        dup_spec = {
            "label": {
                "events": [
                    {"id": "rep1", "kind": "action", "phase": "after", "range": [0.0, 10.0], "pattern": "clear"},
                    {"id": "rep2", "kind": "action", "phase": "after", "range": [0.0, 10.0], "pattern": "clear"},
                ]
            }
        }
        dup_res = score_key_actions(dup_spec, scenes, None)
        self.assertEqual(dup_res["events"]["rep1"]["status"], "ambiguous")
        self.assertEqual(dup_res["events"]["rep2"]["status"], "ambiguous")

        # Two labels with DIFFERENT phases ("before" vs "after") may legitimately share the same observation
        phase_spec = {
            "label": {
                "events": [
                    {"id": "start_ev", "kind": "action", "phase": "before", "range": [0.0, 3.0], "pattern": "clear"},
                    {"id": "end_ev", "kind": "action", "phase": "after", "range": [7.0, 10.0], "pattern": "clear"},
                ]
            }
        }
        phase_res = score_key_actions(phase_spec, scenes, None)
        self.assertEqual(phase_res["events"]["start_ev"]["status"], "confirmed")
        self.assertEqual(phase_res["events"]["end_ev"]["status"], "confirmed")

    def test_p0_missing_stage_input_identifies_file_and_remedy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"v")
            wd = root / "job"
            wd.mkdir()
            atomic_write_json(wd / "manifest.json", {"schema_version": 2, "video": {"path": str(video), "duration": 5.0}})
            pipe = Pipeline(video, Settings(), workdir=wd, resume=True, create_dir=False)
            with self.assertRaises(RuntimeError) as ctx:
                pipe.load_script()
            msg = str(ctx.exception)
            self.assertIn("script.json", msg)
            self.assertIn("reachreel script", msg)


if __name__ == "__main__":
    unittest.main()
