"""Exercise offline catalog queries and editor handoff through the CLI."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from reachreel.cli.root import main
from reachreel.core.util import (
    ffmpeg_bin,
    ffprobe_duration,
    ffprobe_json,
    find_ffmpeg,
    find_ffprobe,
    run,
)
from reachreel.domain.models import NarrationSegment
from reachreel.domain.profile import VideoProfile
from reachreel.pipeline.edit_service import update_settings


@unittest.skipUnless(os.environ.get("REACHREEL_INTEGRATION") == "1", "set REACHREEL_INTEGRATION=1")
@unittest.skipUnless(find_ffmpeg() and find_ffprobe(), "FFmpeg is required")
class CatalogHandoffTests(unittest.TestCase):
    def test_join_preview_suggests_audible_edges_and_edit_only_keeps_audible_join(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "footage"
        source.mkdir()
        work = root / "work"
        first, second = source / "wide.mp4", source / "turn.mp4"
        run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1.8",
             "-c:v", "libx264", "-c:a", "aac", first], timeout=20)
        run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=blue:s=320x180:r=30:d=2",
             "-f", "lavfi", "-i", "sine=frequency=520:duration=1.84", "-af", "adelay=160",
             "-c:v", "libx264", "-c:a", "aac", second], timeout=20)

        def cli(*extra: str) -> dict:
            with (
                patch("reachreel.pipeline.orchestrator.Pipeline.run", side_effect=AssertionError("ran narration")),
                redirect_stdout(io.StringIO()) as stdout,
            ):
                rc = main(["run", str(source), "--workspace", str(work), "--join-audio-fade", "0.1", *extra, "--format", "json"])
            self.assertEqual(rc, 0, stdout.getvalue())
            return json.loads(stdout.getvalue())

        preview = cli("--join-clips", first.name, "--join-clips", second.name, "--preview-joins")
        with_preview = preview["items"][0]
        self.assertIsNone(with_preview["output"])
        join = with_preview["join_previews"][0]
        self.assertTrue(Path(join["path"]).is_file())
        self.assertTrue(Path(join["detail_preview"]["path"]).is_file())
        proposed = join["audio_trim_suggestion"]
        self.assertLess(proposed["left_end_sec"], 1.8)
        self.assertGreater(proposed["right_start_sec"], 0.16)

        argv = [
            "--join-clips", f"{first.name}:0-{proposed['left_end_sec']}",
            "--join-clips", f"{second.name}:{proposed['right_start_sec']}-2",
            "--edit-only",
            "--join-details", json.dumps([{"join": 1, "x": 0.7, "y": 0.7, "zoom": 1.6, "seconds": 0.8}]),
        ]
        final = cli(*argv)["items"][0]
        self.assertEqual(cli(*argv)["counts"]["reused"], 1)
        sequence = final["source_sequence"]
        anchor = sequence["joins"][0]
        self.assertEqual(anchor["detail"]["zoom"], 1.6)
        joined = Path(final["output"])
        streams = ffprobe_json(joined)["streams"]
        self.assertEqual({stream["codec_type"] for stream in streams}, {"video", "audio"})
        self.assertAlmostEqual(float(streams[0]["duration"]), float(streams[1]["duration"]), places=4)
        volume = run([ffmpeg_bin(), "-hide_banner", "-ss", f'{anchor["time_sec"] - .05:.4f}', "-i", joined,
                      "-vn", "-t", "0.1", "-af", "volumedetect", "-f", "null", "-"], timeout=15)
        self.assertGreater(float(re.search(r"mean_volume: ([\d.-]+) dB", volume.stderr).group(1)), -40)
        self.assertFalse((Path(final["workdir"]) / "script.json").exists())

    def test_manual_join_previews_and_renders_one_job_with_aligned_source_audio(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "footage"
        source.mkdir()
        work = root / "work"
        red, blue = source / "red wide.mp4", source / "blue tall.mp4"
        run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x90:r=24:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-c:v", "libx264", "-c:a", "aac", red], timeout=20)
        run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=blue:s=90x160:r=30:d=2",
             "-c:v", "libx264", blue], timeout=20)
        common_args = [
            str(source), "--workspace", str(work), "--skip-video-check",
            "--join-clips", f"{red.name}:0.25-1.5",
            "--join-clips", f"{blue.name}:0.15-0.76",
            "--format", "json",
        ]

        def cli(command: str = "run") -> dict:
            with redirect_stdout(io.StringIO()) as stdout:
                code = main(["--no-cache", command, *common_args])
            self.assertEqual(code, 0, stdout.getvalue())
            return json.loads(stdout.getvalue())

        preview = cli("batch-plan")
        planned = preview["items"][0]["source_sequence"]
        self.assertFalse(work.exists())
        self.assertEqual([row["relative_path"] for row in planned["clips"]], [red.name, blue.name])
        self.assertEqual([(row["sequence_start_frame"], row["sequence_end_frame"]) for row in planned["clips"]],
                         [(0, 30), (30, 45)])
        self.assertEqual(planned["duration_sec"], 1.875)

        with (
            patch("reachreel.pipeline.orchestrator.analyze_profile",
                  return_value=VideoProfile(summary="Two scenes.", narration_strategy="silent")) as profile,
            patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]),
        ):
            first = cli()
            retried = cli()
        self.assertEqual(first["counts"]["complete"], 1)
        self.assertEqual(retried["counts"]["reused"], 1)
        profile.assert_called_once()
        self.assertAlmostEqual(profile.call_args.kwargs["duration"], 1.875, delta=0.01)
        item = first["items"][0]
        self.assertEqual(item["narration_status"], "planned_silence")
        manifest = json.loads((Path(item["workdir"]) / "manifest.json").read_text())
        self.assertEqual(manifest["source_sequence"]["clips"], planned["clips"])
        self.assertTrue(Path(item["output"]).is_file())

        joined = Path(item["video"])
        for when, chroma in (("1.2", "VAVG"), ("1.3", "UAVG")):
            pixels = run([ffmpeg_bin(), "-v", "error", "-ss", when, "-i", joined, "-an",
                          "-vf", "crop=2:2,signalstats,metadata=print:file=-",
                          "-frames:v", "1", "-f", "null", "-"], timeout=15)
            self.assertGreater(float(re.search(rf"{chroma}=([\d.]+)", pixels.stdout).group(1)), 200)
        levels = []
        for when in ("0.4", "1.5"):
            measured = run([ffmpeg_bin(), "-hide_banner", "-ss", when, "-i", joined,
                            "-vn", "-t", "0.2", "-af", "volumedetect", "-f", "null", "-"], timeout=15)
            levels.append(float(re.search(r"mean_volume: ([\d.-]+) dB", measured.stderr).group(1)))
        self.assertGreater(levels[0], -35)
        self.assertLess(levels[1], -70)

        path = Path(item["workdir"]) / "manifest.json"
        path.write_bytes(b"{")
        with patch("reachreel.pipeline.batch.assemble_sources") as assemble, redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["--no-cache", "run", *common_args]), 1)
        self.assertEqual(json.loads(stdout.getvalue())["counts"]["failed"], 1)
        assemble.assert_not_called()
        self.assertEqual(path.read_bytes(), b"{")

    def test_auto_join_cached_preview_finds_three_continuous_takes_and_leaves_other_visits(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "footage"
        source.mkdir()
        work = root / "work"
        names = ["first.mp4", "second.mp4", "third.mp4", "later.mp4", "unknown.mp4", "other.mp4", "portrait.mp4"]
        pictures = ("testsrc2", "smptebars", "testsrc", "smptehdbars", "yuvtestsrc", "rgbtestsrc", "testsrc2")
        for name, picture in zip(names, pictures, strict=True):
            size = "90x160" if name == "portrait.mp4" else "160x90"
            run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                 f"{picture}=size={size}:rate=24", "-t", "2", "-pix_fmt", "yuv420p", source / name], timeout=20)
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["scan", str(source), "--workspace", str(work), "--basic", "--format", "json"]), 0)
        catalog = Path(json.loads(stdout.getvalue())["catalog_dir"]) / "catalog.json"
        data = json.loads(catalog.read_text())
        times = dict(zip(names, ("00", "05", "09", "25", None, "10", "29"), strict=True))
        for row in data["items"]:
            name = row["source"]["relative_path"]
            second = times[name]
            row["source"]["captured_at"] = f"2025-01-01T12:00:{second}+00:00" if second else None
            row["tier0_technical"]["duplicate_group"] = None
            row["tier1_semantic"] = {
                "vision_model": "fixture", "prompt_version": "fixture", "content_language": "en",
                "title": "Street musicians" if name == "other.mp4" else "Cable car at the turntable",
                "tags": ["street", "music"] if name == "other.mp4" else ["cable car", "turntable"],
                "description": "", "shot_type": "", "mood": "", "has_people": None, "aesthetic_note": "",
                "quality_tier": "pick",
            }
        catalog.write_text(json.dumps(data), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as stdout:
            code = main(["batch-plan", str(source), "--workspace", str(work), "--preset", "all",
                         "--auto-join", "--format", "json"])
        self.assertEqual(code, 0, stdout.getvalue())
        preview = json.loads(stdout.getvalue())
        groups = [item["source_sequence"] for item in preview["items"] if "source_sequence" in item]
        self.assertEqual(len(groups), 1)
        self.assertEqual([clip["relative_path"] for clip in groups[0]["clips"]], names[:3])
        self.assertEqual({item["relative_path"] for item in preview["items"] if "source_sequence" not in item},
                         set(names[3:]))
        self.assertFalse((work / "batches").exists())
        self.assertFalse((catalog.parent / "selections" / "automatic.json").exists())
        with (
            patch("reachreel.pipeline.orchestrator.analyze_profile",
                  return_value=VideoProfile(summary="A visit.", narration_strategy="silent")) as profile,
            patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            code = main(["run", str(source), "--workspace", str(work), "--preset", "all", "--auto-join",
                         "--basic", "--skip-video-check", "--format", "json"])
        self.assertEqual(code, 0, stdout.getvalue())
        produced = json.loads(stdout.getvalue())
        self.assertEqual(produced["counts"]["complete"], 5)
        published = [item for item in produced["items"] if "source_sequence" in item]
        self.assertEqual(len(published), 1)
        self.assertEqual(published[0]["source_sequence"]["clips"], groups[0]["clips"])
        self.assertTrue(Path(published[0]["output"]).is_file())
        self.assertEqual(sorted(round(call.kwargs["duration"]) for call in profile.call_args_list), [2, 2, 2, 2, 6])

    def test_make_continues_the_same_single_video_or_job_folder(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        video = root / "one.mp4"
        run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc2=size=160x90:rate=24:duration=3", "-pix_fmt", "yuv420p", video,
        ], timeout=20)
        common = ["--skip-video-check", "--format", "json"]
        original = [str(video), "--workspace", str(root / "work"), "--subtitle-timing", "segments"]

        def make(*args: str) -> dict:
            with redirect_stdout(io.StringIO()) as stdout:
                code = main(["--no-cache", "make", *args, *common])
            self.assertEqual(code, 0, stdout.getvalue())
            return json.loads(stdout.getvalue())

        with (
            patch("reachreel.pipeline.orchestrator.analyze_profile", autospec=True, return_value=None),
            patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]) as vision,
            patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]) as writer,
        ):
            draft = make(*original, "--review-script")
            self.assertEqual(draft["stages_executed"], ["probe", "profile", "vlm", "script"])
            delivered = make(draft["workdir"])
            self.assertEqual(delivered["workdir"], draft["workdir"])
            self.assertEqual(delivered["stages_executed"], ["tts", "subtitles", "mix", "render"])
            self.assertTrue(Path(delivered["output"]).is_file())
            reused = make(*original)
            self.assertEqual(reused["workdir"], delivered["workdir"])
            self.assertEqual(reused["stages_executed"], [])
            self.assertEqual(reused["output"], delivered["output"])
            manifest = json.loads((Path(delivered["workdir"]) / "manifest.json").read_text())
            self.assertEqual(manifest["subtitle_engine"], "none")
            updated = make(delivered["workdir"], "--height", "72", "--subtitle-mode", "selectable")
            self.assertEqual(updated["stages_executed"], ["render"])
            self.assertEqual(updated["output"], delivered["output"])
            render = ffprobe_json(Path(updated["output"]))
            self.assertEqual(render["streams"][0]["height"], 72)
            self.assertEqual(make(delivered["workdir"])["stages_executed"], [])

            from contextlib import redirect_stderr

            with (
                patch("reachreel.pipeline.orchestrator.Pipeline.render_final", side_effect=RuntimeError("Render interrupted")),
                redirect_stdout(io.StringIO()) as stdout,
                redirect_stderr(io.StringIO()) as stderr,
            ):
                self.assertEqual(main([
                    "--no-cache", "make", delivered["workdir"], "--height", "60", "--no-bgm", *common,
                ]), 1)
                self.assertIn("Render interrupted", stdout.getvalue() + stderr.getvalue())
            manifest = json.loads((Path(delivered["workdir"]) / "manifest.json").read_text())
            self.assertEqual(manifest["pending_settings_stages"], ["render"])
            retried = make(delivered["workdir"])
            self.assertEqual(retried["stages_executed"], ["render"])
            self.assertEqual(ffprobe_json(Path(retried["output"]))["streams"][0]["height"], 60)
            manifest = json.loads((Path(delivered["workdir"]) / "manifest.json").read_text())
            self.assertNotIn("pending_settings_stages", manifest)
            vision.assert_called_once()
            writer.assert_called_once()

    def test_run_scans_picks_and_makes_one_video_per_duplicate_group(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "footage"
        source.mkdir()
        first = source / "first.mp4"
        run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc2=size=160x90:rate=24:duration=3", "-pix_fmt", "yuv420p", first,
        ], timeout=20)
        shutil.copyfile(first, source / "second.mp4")
        argv = ["--no-cache", "run", str(source), "--workspace", str(root / "work"), "--basic", "--preset", "all",
                "--skip-video-check", "--format", "json"]
        with (
            patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]),
            patch("reachreel.pipeline.orchestrator.analyze_profile", return_value=VideoProfile(
                summary="An urban scene.", narration_strategy="silent", editing_approach="urban_observation",
                language_style="observational", editorial_reason="The rhythm of the street is already visible.",
            )),
            patch("reachreel.pipeline.orchestrator.generate_script", return_value=[]) as writer,
        ):
            for expected in ("complete", "reused"):
                with redirect_stdout(io.StringIO()) as stdout:
                    code = main(argv)
                self.assertEqual(code, 0, stdout.getvalue())
                report = json.loads(stdout.getvalue())
                self.assertEqual(report["counts"][expected], 1)
                self.assertTrue(Path(report["review"]).is_file())
                self.assertTrue(Path(report["selection"]).is_file())
                self.assertTrue(Path(report["items"][0]["output"]).is_file())
                page = Path(report["batch_html"]).read_text(encoding="utf-8")
                self.assertIn("<video ", page)
                self.assertIn("The rhythm of the street is already visible.", page)
                self.assertEqual(report["items"][0]["editorial"]["editing_approach"], "urban_observation")
            writer.assert_called_once()

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("say"), "macOS say is required")
    def test_batch_produces_saved_ranges_and_resumes_after_individual_failures(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "footage"
        source.mkdir()
        harvest = source / "Harvest.mp4"
        orchard = source / "Orchard.mp4"
        for clip, picture, duration in ((harvest, "testsrc2", 12), (orchard, "smptebars", 6)):
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error",
                "-f", "lavfi", "-i", f"{picture}=size=320x180:rate=24:duration={duration}",
                "-pix_fmt", "yuv420p", clip,
            ], timeout=20)

        def cli(*args: str) -> tuple[int, dict]:
            with redirect_stdout(io.StringIO()) as stdout:
                code = main([*args, "--format", "json"])
            return code, json.loads(stdout.getvalue())

        work_root = root / "output"
        _, catalog = cli("scan", str(source), "--workspace", str(work_root), "--basic",
                         "--long-clip-split-seconds", "6")
        _, picked = cli("pick", catalog["catalog_dir"], "--name", "shortlist", "--preset", "all")
        saved = Path(picked["output"])
        selection = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual(len(selection["items"]), 3)
        remounted = source.rename(root / "remounted")
        (remounted / harvest.name).rename(remounted / "Renamed.mp4")
        offline = (remounted / orchard.name).rename(root / orchard.name)
        shutil.copyfile(offline, remounted / "Not A Pick.txt")
        args = ("--ui-language", "en", "--no-cache", "make", str(saved), "--source-root", str(remounted), "--workspace", str(work_root),
                "--content-language", "en", "--voice-engine", "say", "--subtitle-timing", "segments",
                "--subtitle-mode", "selectable", "--no-bgm")

        def analyze(scenes, **_kwargs):
            for scene in scenes:
                scene.summary = "A static test pattern." if "Orchard_" in scene.frames[0] else "A colorful test pattern."
            return []

        writer_unavailable = True

        def narration(scenes, **_kwargs):
            nonlocal writer_unavailable
            if writer_unavailable:
                writer_unavailable = False
                raise RuntimeError("The draft model was unavailable for one clip.")
            if scenes[0].summary == "A static test pattern.":
                return []
            return [NarrationSegment(id=1, scene_ids=[scenes[0].id], text="A colorful pattern.")]

        with (
            patch("reachreel.pipeline.orchestrator.analyze_profile", return_value=None),
            patch("reachreel.pipeline.orchestrator.analyze_scenes", side_effect=analyze) as vision,
            patch("reachreel.pipeline.orchestrator.generate_script", side_effect=narration) as writer,
        ):
            code, report = cli(*args)
            self.assertEqual(code, 1, report)
            self.assertEqual([row["relative_path"] for row in report["items"]],
                             [row["relative_path"] for row in selection["items"]])
            self.assertEqual(report["counts"], {"pending": 0, "complete": 1, "reused": 0, "failed": 2})
            [missing] = [row for row in report["items"] if row["relative_path"] == orchard.name]
            self.assertIn("Could not relink Orchard.mp4", missing["error"])
            [incomplete] = [row for row in report["items"] if row["video"] and row["status"] == "failed"]
            self.assertIn("draft model was unavailable", incomplete["error"])
            self.assertTrue((Path(incomplete["workdir"]) / "scenes.json").is_file())
            self.assertEqual(json.loads(Path(report["report"]).read_text(encoding="utf-8")), report)
            self.assertEqual(vision.call_count, 2)
            self.assertEqual(writer.call_count, 2)

            plan_args = ("--ui-language", "en", "--no-cache", "plan", *args[4:])
            preview_code, preview = cli(*plan_args)
            self.assertEqual(preview_code, 1)
            self.assertTrue(preview["dry_run"])
            self.assertEqual(json.loads(Path(report["report"]).read_text(encoding="utf-8")), report)
            offline.rename(remounted / orchard.name)
            code, retried = cli(*args)
            self.assertEqual(code, 0, retried)
            self.assertEqual([row["workdir"] for row in retried["items"]], [row["workdir"] for row in report["items"]])
            self.assertEqual(retried["counts"], {"pending": 0, "complete": 2, "reused": 1, "failed": 0})
            self.assertEqual(vision.call_count, 3)
            self.assertEqual(writer.call_count, 4)
            [undubbed] = [row for row in retried["items"] if row["relative_path"] == orchard.name]
            self.assertEqual(undubbed["narration_status"], "no_grounded_narration")
            ranges = [row for row in retried["items"] if row["start_sec"] is not None]
            self.assertEqual(len({row["output"] for row in ranges}), 2)
            for row in ranges:
                self.assertEqual(Path(row["video"]).name, "Renamed.mp4")
                workdir = Path(row["workdir"])
                cuts = json.loads((workdir / "cuts.json").read_text(encoding="utf-8"))
                self.assertEqual(cuts["clips"][0]["start"], row["start_sec"])
                self.assertEqual(cuts["clips"][0]["end"], row["end_sec"])
                self.assertAlmostEqual(ffprobe_duration(Path(row["output"])), row["end_sec"] - row["start_sec"], places=1)
                self.assertTrue((workdir / "qa.json").is_file())
                manifest = json.loads((workdir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["batch_report"], retried["report"])

            changed = ranges[0]["workdir"]
            other = Path(ranges[1]["workdir"]) / "manifest.json"
            untouched = other.read_bytes()
            update_settings(Path(changed), {"loudness": -18, "subtitle_margin_v": 0})
            code, resumed = cli(*args)
            self.assertEqual(code, 0, resumed)
            self.assertEqual(resumed["counts"]["reused"], 2)
            snapshot = json.loads((Path(changed) / "manifest.json").read_bytes())["settings_snapshot"]
            self.assertEqual(snapshot["loudness"], -18)
            self.assertEqual(snapshot["subtitle_margin_v"], 0)
            self.assertEqual(other.read_bytes(), untouched)

            code, render = cli(
                "--ui-language", "en", "render", changed,
                "--subtitle-mode", "always-on", "--subtitle-size", "120",
                "--subtitle-margin-left", "0", "--subtitle-margin-right", "0", "--subtitle-margin-bottom", "0",
            )
            self.assertEqual(code, 0, render)
            # A manual render can fail QA. The batch explicitly requests selectable
            # subtitles, so it must render again before checking the result.
            code, checked = cli("check-video", changed)
            self.assertEqual(code, 1, checked)
            code, corrected = cli(*args)
            self.assertEqual(code, 0, corrected)
            self.assertEqual(corrected["counts"]["reused"], 2)
            saved_job = json.loads((Path(changed) / "manifest.json").read_bytes())
            self.assertFalse(saved_job["settings"]["burned_subtitles"])
            # Exercise the batch failure path independently of the subtitle override.
            with patch("reachreel.pipeline.qa._loudness", return_value={"input_i": "-1", "input_tp": "2"}):
                update_settings(Path(changed), {"subtitle_margin_v": 1})
                code, checked = cli(*args)
            self.assertEqual(code, 1, checked)
            [failed] = [row for row in checked["items"] if row["status"] == "failed"]
            self.assertEqual(failed["workdir"], changed)
            self.assertEqual(failed["qa"]["status"], "fail")
            self.assertIn("failed the requested quality check", failed["error"])
            self.assertTrue(Path(failed["output"]).is_file())
            self.assertEqual(checked["counts"]["reused"], 2)
            self.assertEqual(vision.call_count, 3)
            self.assertEqual(writer.call_count, 4)

    def test_offline_selection_relink_and_gps_free_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / "Footage"
            source.mkdir()
            path = source / "Dunes.mov"
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=3",
                "-metadata", "com.apple.quicktime.location.ISO6709=+37.3318-122.0312/",
                "-movflags", "use_metadata_tags", "-pix_fmt", "yuv420p", path,
            ], timeout=20)
            self.assertIn("+37.3318", json.dumps(ffprobe_json(path)))
            (source / "second").mkdir()
            second = source / "second" / "dunes.mp4"
            run([
                ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=90x160:rate=30:duration=2",
                "-f", "lavfi", "-i", "sine=duration=2", "-pix_fmt", "yuv420p", second,
            ], timeout=20)
            work_root = root / "output"
            catalog = work_root / "catalogs" / source.name
            cli = [sys.executable, "-m", "reachreel", "--ui-language", "en"]
            run([*cli, "scan", source, "--workspace", work_root, "--basic", "--format", "json"], timeout=20)
            remounted = source.rename(root / "new mount")
            renamed = (remounted / path.name).rename(remounted / "renamed.mov")
            saved = run([*cli, "pick", catalog, "--theme", "dunes", "--preset", "all",
                         "--name", "offline", "--top", "2", "--format", "json"],
                        env={"FFMPEG": "/unavailable", "FFPROBE": "/unavailable"}, timeout=15)
            offline = json.loads(saved.stdout)
            self.assertEqual(offline["count"], 2)
            self.assertTrue(Path(offline["output"]).is_file())
            self.assertIn("offline", (catalog / "review.html").read_text(encoding="utf-8"))

            output = root / "editor package"
            link = root / "links"
            base = [*cli, "pick", catalog, "--preset", "all", "--source-root", remounted, "--format", "json"]
            run([*base, "--name", "editor", "--handoff-mode", "symlink", "--handoff-dir", link,
                 "--export-for-editing", output, "--video-format", "mov"], timeout=45)
            self.assertTrue((link / path.name).is_symlink())
            self.assertEqual((link / path.name).resolve(), renamed)
            self.assertEqual((link / "second/dunes.mp4").resolve(), remounted / "second/dunes.mp4")
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["clips"]), 2)
            output_names = [Path(clip["file"]).stem for clip in manifest["clips"]]
            self.assertEqual({name.partition("_")[2] for name in output_names}, {"Dunes", "dunes"})
            self.assertEqual([Path(clip["file"]).name[:5] for clip in manifest["clips"]], ["0001_", "0002_"])
            self.assertNotIn("+37.3318", json.dumps(manifest))
            for clip in manifest["clips"]:
                exported = ffprobe_json(output / clip["file"])
                self.assertNotIn("+37.3318", json.dumps(exported))
                self.assertNotIn("location", " ".join(exported["format"].get("tags", {})).lower())
                self.assertEqual(exported["streams"][0]["codec_name"], "prores")
            premiere = ET.parse(output / "timeline.xml")
            self.assertEqual(len(premiere.findall("./sequence/media/video/track/clipitem")), 2)
            final_cut = ET.parse(output / "timeline.fcpxml")
            references = final_cut.findall("./resources/asset/media-rep")
            self.assertEqual(len(references), 2)
            for reference in references:
                self.assertTrue(Path(unquote(urlsplit(reference.attrib["src"]).path)).is_file())

            copies = root / "copies"
            mp4 = root / "mp4 package"
            run([*base, "--name", "copies", "--handoff-mode", "copy", "--handoff-dir", copies,
                 "--export-for-editing", mp4, "--video-format", "mp4"], timeout=45)
            self.assertFalse((copies / path.name).is_symlink())
            self.assertEqual((copies / path.name).read_bytes(), renamed.read_bytes())
            self.assertEqual((copies / "second/dunes.mp4").read_bytes(), (remounted / "second/dunes.mp4").read_bytes())
            self.assertEqual({file.stem.partition("_")[2] for file in (mp4 / "clips").glob("*.mp4")}, {"Dunes", "dunes"})


if __name__ == "__main__":
    unittest.main()
