"""Structural checks for the Studio interaction rules in DESKTOP_ARCHITECTURE section 1.6."""
from __future__ import annotations

import tomllib
import unittest
from html.parser import HTMLParser

from reachreel.server.app import STATIC_DIR


class Workspace(HTMLParser):
    """Index the static shell without requiring a browser or a model."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str]] = []
        self.parents: dict[str, set[str]] = {}
        self.attributes: dict[str, dict[str, str | None]] = {}
        self.modals: set[str] = set()
        self.feed((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        key = fields.get("id") or ""
        if key:
            if key in self.parents:
                raise ValueError(f"Duplicate Studio id: {key}")
            self.parents[key] = {ancestor for _, ancestor in self.stack if ancestor}
            self.attributes[key] = fields
        if (tag == "dialog" or fields.get("role") in {"dialog", "alertdialog"}
                or fields.get("aria-modal") == "true" or "modal" in (fields.get("class") or "").split()):
            self.modals.add(key)
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input",
                       "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append((tag, key))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break


class StudioLayoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ui = Workspace()

    def test_creation_and_tasks_share_one_nonmodal_sidebar(self) -> None:
        parents = self.ui.parents
        self.assertIn("guided", parents["right-rail"])
        self.assertTrue(parents["right-rail"].isdisjoint({"desk", "catalog", *self.ui.modals}))
        for dock, controls in {
            "ai-dock": ["assistant-heading", "ai-size", "video-brief", "chat-input", "batch-input", "cat-input"],
            "task-dock": ["tasks-open", "task-size", "task-summary", "task-panel", "task-rows"],
        }.items():
            self.assertIn("right-rail", parents[dock])
            for key in controls:
                with self.subTest(control=key):
                    self.assertIn(dock, parents[key])
                    self.assertTrue(parents[key].isdisjoint(self.ui.modals))
        self.assertNotIn("task-panel", parents["task-summary"])
        self.assertNotIn("task-dock", parents["ai-dock"])
        self.assertNotIn("ai-dock", parents["task-dock"])

    def test_import_controls_are_available_in_project_media_and_use_localized_pickers(self) -> None:
        for key in ("import-media", "import-edits"):
            self.assertIn("library", self.ui.parents[key])
            self.assertNotIn("library-fields", self.ui.parents[key])
        for key in ("import-file", "seg-audio-file", "voice-file"):
            self.assertIn("hidden", self.ui.attributes[key])
            button = self.ui.attributes[key + "-pick"]
            self.assertEqual(button["data-i18n"], "pick_file")
            self.assertEqual(button["aria-describedby"], key + "-name")
        self.assertIn("tab-mix", self.ui.parents["import-file-pick"])
        self.assertNotIn("import-kind", self.ui.parents["import-file-pick"])

    def test_catalog_preview_stays_inside_the_board(self) -> None:
        self.assertIn("catalog", self.ui.parents["cat-player"])
        self.assertIn("cat-player", self.ui.parents["cat-video"])
        self.assertIn("cat-player", self.ui.parents["cat-trim"])
        self.assertIn("cat-trim", self.ui.parents["cat-remove-range"])
        self.assertIn("cat-arrange", self.ui.parents["cat-order"])
        self.assertIn("cat-arrange", self.ui.parents["cat-undo"])
        self.assertEqual(self.ui.attributes["cat-order"]["aria-labelledby"], "cat-order-summary")
        self.assertIn("catalog", self.ui.parents["cat-import"])
        limit = self.ui.attributes["cat-limit"]
        self.assertEqual((limit["min"], limit["max"], limit["step"]), ("1", "500", "1"))
        self.assertNotIn("value", limit)
        self.assertEqual(limit["aria-describedby"], "cat-limit-help")
        self.assertIn("ai-dock", self.ui.parents["cat-edit-only"])
        self.assertTrue(self.ui.parents["cat-video"].isdisjoint(self.ui.modals))

    def test_settings_use_the_workspace_and_shared_ai_rail(self) -> None:
        self.assertIn("guided", self.ui.parents["system-workspace"])
        self.assertIn("system-workspace", self.ui.parents["system-panel"])
        self.assertIn("user-preferences", self.ui.parents["ui-language"])
        self.assertNotIn("lang-btn", self.ui.parents)
        self.assertIn("ai-dock", self.ui.parents["system-message"])
        self.assertTrue(self.ui.parents["system-panel"].isdisjoint(self.ui.modals))

    def test_voice_workflows_share_one_nonmodal_workspace(self) -> None:
        for key in ("profiles-list", "voice-form", "design-form", "voice-reference", "voice-compare-audio"):
            self.assertIn("voice-workspace", self.ui.parents[key])
            self.assertTrue(self.ui.parents[key].isdisjoint(self.ui.modals))

    def test_production_tools_share_the_left_panel(self) -> None:
        self.assertIn("file-area", self.ui.parents["project-tools"])
        for key in ("tool-nav", "tool-inputs", "tool-run", "tool-result"):
            self.assertIn("project-tools", self.ui.parents[key])
            self.assertTrue(self.ui.parents[key].isdisjoint(self.ui.modals))
        for key in ("tools-open", "show-production"):
            self.assertEqual(self.ui.attributes[key]["aria-controls"], "project-tools")

    def test_sidebar_keyboard_controls_and_labels(self) -> None:
        attrs = self.ui.attributes
        for key, orientation in [("rail-grip", "vertical"), ("rail-split", "horizontal")]:
            self.assertEqual(attrs[key]["role"], "separator")
            self.assertEqual(attrs[key]["tabindex"], "0")
            self.assertEqual(attrs[key]["aria-orientation"], orientation)
        for key in ("assistant-heading", "tasks-open", "rail-grip", "rail-split"):
            targets = (attrs[key]["aria-controls"] or "").split()
            self.assertTrue(targets)
            self.assertLessEqual(set(targets), attrs.keys())
        for lang in ("en", "zh-CN"):
            path = STATIC_DIR.parents[1] / "locales" / f"{lang}.toml"
            labels = tomllib.loads(path.read_text(encoding="utf-8"))["studio_create"]
            for key in ("rail_height", "rail_resize", "rail_max_ai", "rail_max_tasks", "rail_restore",
                        "rail_running", "rail_offline", "tasks_nav", "chat_title"):
                self.assertTrue(labels[key].strip(), (lang, key))

    def test_modal_exceptions_are_reviewed(self) -> None:
        # Remove IDs as the P1/P2 migrations land. New exceptions need a rationale in section 1.6.
        allowed = {
            "auth-modal",
            "start-guide", "doctor-dialog",
        }
        self.assertFalse(self.ui.modals - allowed, f"Review new blocking surfaces: {self.ui.modals - allowed}")
