"""Exercise offline catalog queries and editor handoff through the CLI."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlsplit

from reachreel.core.util import ffmpeg_bin, ffprobe_json, find_ffmpeg, find_ffprobe, run


@unittest.skipUnless(os.environ.get("REACHREEL_INTEGRATION") == "1", "set REACHREEL_INTEGRATION=1")
@unittest.skipUnless(find_ffmpeg() and find_ffprobe(), "FFmpeg is required")
class CatalogHandoffTests(unittest.TestCase):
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
            run([*cli, "scan", source, "--work-root", work_root, "--basic", "--json"], timeout=20)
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
