import re
import shutil
import subprocess
import tomllib
import unittest
from importlib import resources
from pathlib import Path

from reachreel.core.config import Settings
from reachreel.domain.models import Scene
from reachreel.generation.script import _scene_table
from reachreel.i18n import set_language, t
from reachreel.prompts import load_content, load_prompt


def _flatten(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            keys.update(_flatten(value, full))
        else:
            keys.add(full)
    return keys


class I18nPromptTests(unittest.TestCase):
    def test_catalogs_have_identical_keys(self):
        def keys(language: str) -> set[str]:
            path = resources.files("reachreel") / "locales" / f"{language}.toml"
            return _flatten(tomllib.loads(path.read_text(encoding="utf-8")))

        self.assertEqual(keys("en"), keys("zh-CN"))

    def test_prompt_packs_exist_for_both_languages(self):
        for language in ("zh", "en"):
            for name in ("vlm", "script", "style"):
                prompt = load_prompt(language, name)
                self.assertTrue(prompt.strip(), f"{language}/{name} is empty")

    def test_english_prompts_have_no_chinese(self):
        cjk = re.compile(r"[\u4e00-\u9fff]")
        for name in ("vlm", "script", "style"):
            self.assertIsNone(cjk.search(load_prompt("en", name)), name)

    def test_ui_language_switch(self):
        set_language("zh-CN")
        self.assertEqual(t("cli.run"), "扫描素材文件夹、自动挑片，并逐条制作成片")
        set_language("en")
        self.assertEqual(t("cli.run"), "Scan a footage folder, pick clips, and make videos automatically")

    def test_settings_normalize_languages(self):
        settings = Settings.load(
            overrides={"ui_language": "zh_CN.UTF-8", "content_language": "EN"}
        )
        self.assertEqual(settings.ui_language, "zh-CN")
        self.assertEqual(settings.content_language, "en")

    def test_content_catalog_keys_match(self):
        self.assertEqual(set(load_content("en")), set(load_content("zh")))

    def test_no_cjk_in_python_source(self):
        # Same command CI runs; skipped when the dev extra is not installed,
        # since the unit-test job installs no dev dependencies.
        apdev = shutil.which("apdev")
        if apdev is None:
            self.skipTest("apdev is not installed (pip install -e '.[dev]')")
        root = Path(__file__).resolve().parents[2]
        sources = sorted(str(path) for path in (root / "src/reachreel").rglob("*.py"))
        proc = subprocess.run(
            [apdev, "check-chars", "--charset-file", str(root / "scripts/apdev_charset.json"), *sources],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(
            proc.returncode,
            0,
            "Chinese ideographs in Python source; keep localized text in "
            "locales/*.toml or prompts/*.toml: " + (proc.stderr or proc.stdout).strip()[:500],
        )

    def test_english_scene_table_uses_english_labels(self):
        table = _scene_table(
            [Scene(id=1, start=0, end=3, summary="A boat approaches the falls", place="Niagara")],
            "en",
        )
        self.assertIn("Place:", table)
        self.assertIn("Description:", table)


if __name__ == "__main__":
    unittest.main()
