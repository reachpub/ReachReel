"""The native host owns an ephemeral Studio process, including its shutdown pipe."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from reachreel.server.desktop import desktop_language


class DesktopTest(unittest.TestCase):
    def test_language_uses_saved_choice_then_system_then_english(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.toml"
            self.assertEqual(desktop_language("zh-Hans", config), "zh-CN")
            self.assertEqual(desktop_language("ja", config), "en")
            config.write_text('ui_language = "en"\n', encoding="utf-8")
            self.assertEqual(desktop_language("zh-Hans", config), "en")

    def test_host_uses_private_handshake_and_stops_at_eof(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.toml"
            config.write_text(f'data_root = "{directory}"\n', encoding="utf-8")
            with subprocess.Popen(
                [sys.executable, "-m", "reachreel.server.desktop"],
                env={**os.environ, "REACHREEL_DESKTOP_CONFIG": str(config)},
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as process:
                try:
                    message = json.loads(process.stdout.readline())
                    url = f"http://127.0.0.1:{message['port']}"
                    with urllib.request.urlopen(url + "/api/health", timeout=5) as response:
                        health = json.load(response)
                    self.assertTrue(health["desktop"])
                    self.assertNotIn(message["token"], json.dumps(health))
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(url + "/api/jobs", timeout=5)
                    self.assertEqual(error.exception.code, 401)
                    request = urllib.request.Request(url + "/api/jobs", headers={"X-ReachReel-Token": message["token"]})
                    with urllib.request.urlopen(request, timeout=5) as response:
                        self.assertEqual(json.load(response)["jobs"], [])
                finally:
                    process.stdin.close()
                    self.assertEqual(process.wait(timeout=15), 0)
