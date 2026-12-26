"""`reachreel config` reads and writes the settings file without losing it."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.root import build_cli, main
from reachreel.core.config import (
    parse_setting_value,
    read_config_file,
    remove_config_setting,
    resolve_config_key,
    starter_config,
    write_config_setting,
)


class SettingValidationTests(unittest.TestCase):
    def test_short_table_names_resolve_to_the_field(self) -> None:
        self.assertEqual(resolve_config_key("freeze_min_seconds"), "qa_freeze_min_seconds")
        self.assertEqual(resolve_config_key("qa_freeze_min_seconds"), "qa_freeze_min_seconds")
        self.assertEqual(resolve_config_key("vision_model"), "vision_model")

    def test_unknown_names_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_config_key("vlm_model")

    def test_values_are_typed_and_checked(self) -> None:
        self.assertEqual(parse_setting_value("quality", "Balanced"), "balanced")
        self.assertEqual(parse_setting_value("vision_workers", "3"), 3)
        self.assertAlmostEqual(parse_setting_value("freeze_min_seconds", "4.5"), 4.5)
        self.assertFalse(parse_setting_value("cache_enabled", "no"))
        self.assertEqual(parse_setting_value("workspace", "  jobs  "), "jobs")
        for key, value in (("quality", "ultra"), ("vision_workers", "many"), ("cache_enabled", "maybe")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                parse_setting_value(key, value)


class ConfigFileEditingTests(unittest.TestCase):
    def test_writing_keeps_comments_and_unrelated_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "# my notes\nui_language = \"zh-CN\"\nvision_model = \"old\"\n\n[qa]\nfreeze_min_seconds = 3.0\n",
                encoding="utf-8",
            )
            write_config_setting(path, "vision_model", "new")
            write_config_setting(path, "qa_freeze_min_seconds", 6.5)
            text = path.read_text(encoding="utf-8")
            self.assertIn("# my notes", text)
            self.assertIn('vision_model = "new"', text)
            self.assertIn("freeze_min_seconds = 6.5", text)
            self.assertEqual(text.count("freeze_min_seconds"), 1)
            data = read_config_file(path)
            self.assertEqual(data["vision_model"], "new")
            self.assertEqual(data["qa"]["freeze_min_seconds"], 6.5)

    def test_a_new_table_and_missing_directories_are_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "config.toml"
            write_config_setting(path, "qa_freeze_min_seconds", 4.0)
            write_config_setting(path, "data_root", "/tmp/media")
            data = read_config_file(path)
            self.assertEqual(data["qa"]["freeze_min_seconds"], 4.0)
            self.assertEqual(data["data_root"], "/tmp/media")
            text = path.read_text(encoding="utf-8")
            # Top-level keys go above the table, never inside it.
            self.assertLess(text.index("data_root"), text.index("[qa]"))

    def test_removing_restores_the_default_and_reports_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('quality = "small"\n\n[qa]\nfreeze_min_seconds = 7.0\n', encoding="utf-8")
            self.assertTrue(remove_config_setting(path, "qa_freeze_min_seconds"))
            self.assertFalse(remove_config_setting(path, "qa_freeze_min_seconds"))
            data = read_config_file(path)
            self.assertNotIn("qa", data)
            self.assertEqual(data["quality"], "small")

    def test_starter_file_mentions_the_visible_workspace(self) -> None:
        text = starter_config(ui_language="zh-CN")
        self.assertIn("~/reach-workspace/reachreel", text)
        self.assertIn('ui_language = "zh-CN"', text)


class ConfigCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        from reachreel.i18n import current_language, set_language

        self._prev_lang = current_language()
        set_language("en")
        self._env_patch = patch.dict("os.environ", {"REACHREEL_UI_LANGUAGE": "en"})
        self._env_patch.start()

    def tearDown(self) -> None:
        from reachreel.i18n import set_language

        self._env_patch.stop()
        set_language(self._prev_lang)

    def _run(self, *argv: str) -> str:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(main(["config", *argv]), 0)
        return buffer.getvalue()

    def test_path_prints_the_platform_settings_file(self) -> None:
        expected = Path("/tmp/platform/config.toml")
        with patch("reachreel.cli.local_commands.default_config_path", return_value=expected):
            self.assertEqual(self._run("path").strip(), str(expected))

    def test_init_then_set_get_unset_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            self.assertIn("Created", self._run("init", "--config", str(path)))
            self._run("set", "quality", "balanced", "--config", str(path))
            self._run("set", "data_root", tmp, "--config", str(path))
            self.assertEqual(self._run("get", "quality", "--config", str(path)).strip(), "balanced")
            saved = read_config_file(path)
            self.assertEqual(saved["quality"], "balanced")
            self.assertEqual(saved["data_root"], tmp)
            self.assertIn("Removed", self._run("unset", "quality", "--config", str(path)))
            self.assertEqual(self._run("get", "quality", "--config", str(path)).strip(), "high")

    def test_init_refuses_to_overwrite_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('quality = "small"\n', encoding="utf-8")
            self.assertIn("already exists", self._run("init", "--config", str(path)))
            self.assertEqual(read_config_file(path)["quality"], "small")
            self._run("init", "--config", str(path), "--force")
            self.assertNotIn("quality", read_config_file(path))

    def test_list_json_reports_effective_paths(self) -> None:
        from click.testing import CliRunner

        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "media"
            path = Path(tmp) / "config.toml"
            path.write_text(f'data_root = "{media}"\n', encoding="utf-8")
            cli, runtime = build_cli()
            try:
                res = CliRunner().invoke(cli, ["config", "list", "--config", str(path), "--format", "json"])
            finally:
                runtime.close()
            self.assertEqual(res.exit_code, 0, msg=res.output)
            payload = json.loads(res.output)
            self.assertTrue(payload["exists"])
            self.assertEqual(payload["settings"]["data_root"], str(media))
            self.assertEqual(payload["settings"]["workspace"], str(media / "output"))


if __name__ == "__main__":
    unittest.main()
