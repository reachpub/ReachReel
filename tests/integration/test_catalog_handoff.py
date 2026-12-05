"""Exercise offline catalog queries and editor handoff through the CLI."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from reachreel.cli.main import main
from reachreel.core.util import (
    ffmpeg_bin,
    ffprobe_duration,
    ffprobe_json,
    find_ffmpeg,
    find_ffprobe,
    run,
)
from reachreel.domain.models import NarrationSegment


@unittest.skipUnless(os.environ.get("REACHREEL_INTEGRATION") == "1", "set REACHREEL_INTEGRATION=1")
@unittest.skipUnless(find_ffmpeg() and find_ffprobe(), "FFmpeg is required")
class CatalogHandoffTests(unittest.TestCase):
    def test_make_continues_the_same_single_video_or_job_folder(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        video = root / "one.mp4"
        run([
            ffmpeg_bin(), "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc2=size=160x90:rate=24:duration=3", "-pix_fmt", "yuv420p", video,
        ], timeout=20)
        common = ["--no-cache", "--skip-video-check", "--json"]
        original = [str(video), "--workspace", str(root / "work"), "--subtitle-timing", "segments"]

        def make(*args: str) -> dict:
            with redirect_stdout(io.StringIO()) as stdout:
                code = main(["make", *args, *common])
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

            with (
                patch("reachreel.pipeline.orchestrator.Pipeline.render_final", side_effect=RuntimeError("Render interrupted")),
                redirect_stdout(io.StringIO()) as stdout,
            ):
                self.assertEqual(main([
                    "make", delivered["workdir"], "--height", "60", "--no-background-music", *common,
                ]), 1)
                self.assertEqual(json.loads(stdout.getvalue())["error"], "Render interrupted")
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
        argv = ["run", str(source), "--workspace", str(root / "work"), "--basic", "--preset", "all",
                "--skip-video-check", "--no-cache", "--json"]
        with (
            patch("reachreel.pipeline.orchestrator.analyze_scenes", return_value=[]),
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
                code = main(["--ui-language", "en", *args, "--json"])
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
        args = ("make", str(saved), "--source-root", str(remounted), "--workspace", str(work_root),
                "--language", "en", "--voice-engine", "say", "--subtitle-timing", "segments",
                "--subtitle-mode", "selectable", "--no-background-music",
                "--no-cache")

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

            preview_code, preview = cli(*args, "--dry-run")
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
            code, render = cli("render", changed, "--subtitle-mode", "always-on", "--subtitle-size", "120")
            self.assertEqual(code, 0, render)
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
            run([*cli, "scan", source, "--workspace", work_root, "--basic", "--json"], timeout=20)
            remounted = source.rename(root / "new mount")
            renamed = (remounted / path.name).rename(remounted / "renamed.mov")
            saved = run([*cli, "pick", catalog, "--theme", "dunes", "--preset", "all",
                         "--name", "offline", "--top", "2", "--json"],
                        env={"FFMPEG": "/unavailable", "FFPROBE": "/unavailable"}, timeout=15)
            offline = json.loads(saved.stdout)
            self.assertEqual(offline["count"], 2)
            self.assertTrue(Path(offline["output"]).is_file())
            self.assertIn("offline", (catalog / "review.html").read_text(encoding="utf-8"))

            output = root / "editor package"
            link = root / "links"
            base = [*cli, "pick", catalog, "--preset", "all", "--source-root", remounted, "--json"]
            run([*base, "--name", "editor", "--symlink-to", link,
                 "--export-for-editing", output, "--format", "mov"], timeout=45)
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
            run([*base, "--name", "copies", "--copy-to", copies,
                 "--export-for-editing", mp4, "--format", "mp4"], timeout=45)
            self.assertFalse((copies / path.name).is_symlink())
            self.assertEqual((copies / path.name).read_bytes(), renamed.read_bytes())
            self.assertEqual((copies / "second/dunes.mp4").read_bytes(), (remounted / "second/dunes.mp4").read_bytes())
            self.assertEqual({file.stem.partition("_")[2] for file in (mp4 / "clips").glob("*.mp4")}, {"Dunes", "dunes"})


if __name__ == "__main__":
    unittest.main()
