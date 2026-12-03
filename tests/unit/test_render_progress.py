from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.core.config import Settings
from reachreel.core.util import ffmpeg_bin, run
from reachreel.i18n import current_language, set_language
from reachreel.media.render import render


@unittest.skipUnless(shutil.which(ffmpeg_bin()) and shutil.which("ffprobe"), "FFmpeg is required")
class RenderProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(set_language, current_language())
        set_language("en")
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = root / "source.mp4"
        self.audio = root / "mix.wav"
        self.subtitles = root / "subtitles.srt"
        self.output = root / "source_narrated.mp4"
        self.subtitles.touch()
        run([ffmpeg_bin(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=24",
             "-t", "3", self.source], timeout=15)
        run([ffmpeg_bin(), "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
             "-t", "3", self.audio], timeout=15)

    def render(self) -> None:
        render(video=self.source, audio=self.audio, subtitles=self.subtitles, out=self.output,
               settings=Settings(preset="ultrafast"), burn=False)

    def test_render_reports_encoding_and_publication(self) -> None:
        with self.assertLogs("reachreel", level="INFO") as logs:
            self.render()
        output = "\n".join(logs.output)
        self.assertTrue(self.output.is_file())
        self.assertIn("Encode video 0%", output)
        self.assertIn("Saving rendered video", output)
        self.assertIn(f"Render complete (100%) · {self.output}", output)

    def test_render_reports_intermediate_percent_from_ffmpeg(self) -> None:
        def encode_at_playback_speed(cmd, **kwargs):
            video_input = cmd.index("-i")
            return run([*cmd[:video_input], "-stats_period", "0.1", "-re", *cmd[video_input:]], **kwargs)

        with (
            self.assertLogs("reachreel", level="INFO") as logs,
            patch("reachreel.media.render.run", side_effect=encode_at_playback_speed),
        ):
            self.render()
        output = "\n".join(logs.output)
        self.assertRegex(output, r"Encode video [1-9]\d?%")
        self.assertNotIn("Encode video 100%", output)

    def test_failed_publication_never_reports_completion(self) -> None:
        with (self.assertLogs("reachreel", level="INFO") as logs,
              patch.object(Path, "replace", side_effect=OSError("Could not save video")),
              self.assertRaisesRegex(OSError, "Could not save video")):
            self.render()
        output = "\n".join(logs.output)
        self.assertIn("Saving rendered video", output)
        self.assertNotIn("100%", output)
        self.assertFalse(self.output.exists())
