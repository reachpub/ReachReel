"""User configuration and media live in platform directories, not the checkout."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.core.config import Settings
from reachreel.core.paths import config_path, data_root, workspace_root
from reachreel.pipeline.context import default_config


class PlatformLocationTests(unittest.TestCase):
    def test_neither_path_is_inside_the_code_checkout(self) -> None:
        checkout = Path(__file__).resolve().parents[2]
        for path in (config_path(), data_root()):
            with self.subTest(path=path):
                self.assertFalse(path.resolve().is_relative_to(checkout))

    def test_config_file_ends_with_the_expected_name(self) -> None:
        self.assertEqual(config_path().name, "config.toml")

    def test_media_folder_is_a_visible_home_folder(self) -> None:
        # Settings may hide in the platform config directory; renders may not.
        self.assertEqual(data_root(), Path.home() / "reach-workspace" / "reachreel")
        self.assertEqual(workspace_root(), Path.home() / "reach-workspace")

    def test_a_config_beside_the_checkout_is_not_picked_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "reached" / "config.toml"
            with patch("reachreel.pipeline.context.default_config_path", return_value=missing):
                self.assertIsNone(default_config())
            missing.parent.mkdir(parents=True)
            missing.write_text("ui_language = \"en\"\n", encoding="utf-8")
            with patch("reachreel.pipeline.context.default_config_path", return_value=missing):
                self.assertEqual(default_config(), missing)


class DataRootResolutionTests(unittest.TestCase):
    def _write(self, root: Path, body: str) -> Path:
        path = root / "config.toml"
        path.write_text(body, encoding="utf-8")
        return path

    def test_relative_config_paths_anchor_on_data_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            media = root / "media"
            path = self._write(root, f'data_root = "{media}"\nworkspace = "jobs"\nbgm_dir = "music"\n')
            settings = Settings.load(path)
            self.assertEqual(settings.data_root, str(media))
            self.assertEqual(settings.workspace, str(media / "jobs"))
            self.assertEqual(settings.bgm_dir, str(media / "music"))
            self.assertEqual(settings.resolved_bgm_dir(), media / "music")

    def test_defaults_follow_the_data_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp).resolve() / "media"
            path = self._write(Path(tmp).resolve(), f'data_root = "{media}"\n')
            settings = Settings.load(path)
            self.assertEqual(settings.workspace, str(media / "output"))
            self.assertEqual(settings.bgm_dir, str(media / "inputs/bgm"))

    def test_an_empty_data_root_uses_the_platform_data_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp).resolve(), 'ui_language = "en"\n')
            with patch("reachreel.core.config.default_data_root", return_value=Path("/platform/data")):
                settings = Settings.load(path)
            self.assertEqual(settings.data_root, "/platform/data")
            self.assertEqual(settings.workspace, "/platform/data/output")

    def test_command_line_paths_keep_the_callers_meaning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = self._write(root, f'data_root = "{root / "media"}"\n')
            settings = Settings.load(path, {"workspace": "relative-dir"})
            self.assertEqual(settings.workspace, "relative-dir")

    def test_absolute_config_paths_are_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            explicit = root / "elsewhere"
            path = self._write(root, f'data_root = "{root / "media"}"\nworkspace = "{explicit}"\n')
            settings = Settings.load(path)
            self.assertEqual(settings.workspace, str(explicit))


if __name__ == "__main__":
    unittest.main()
