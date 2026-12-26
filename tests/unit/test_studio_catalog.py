"""Private Studio library capabilities, preview admission and local chat boundaries."""
from __future__ import annotations

import json
import unittest
from dataclasses import asdict
from unittest.mock import patch

from apcore_kit.core import ModuleError

from reachreel.capabilities.features.catalog.schemas import CatalogControls
from reachreel.core.config import Settings
from reachreel.core.util import atomic_write_json
from reachreel.domain.catalog import (
    CATALOG_SCHEMA_VERSION,
    Catalog,
    CatalogItem,
    CatalogSource,
    SemanticSummary,
    TechnicalMetrics,
)
from reachreel.pipeline.studio_catalog_service import explicit_choices

from . import test_studio_server as studio


class StudioCatalogTest(unittest.TestCase):
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req

    def setUp(self):
        studio.StudioServerTest.setUp(self)
        self.enqueue = self.enterContext(patch.object(self.state.runner, "enqueue"))
        self.settings = Settings()
        self.enterContext(patch(
            "reachreel.pipeline.studio_catalog_service.load_settings", return_value=(self.settings, None),
        ))
        self.key = self.post("/api/catalogs", {"name": "Travel"})["id"]
        self.url = "/api/catalogs/" + self.key
        self.wd = self.work_root / (".catalog-" + self.key)
        self.index = self.wd / "index" / "catalog.json"
        self.index.parent.mkdir()
        self.media = self.wd / "source" / "0"
        self.media.mkdir()
        items = [self.item(i) for i in range(3)]
        self.catalog = Catalog(CATALOG_SCHEMA_VERSION, "", "", str(self.media.parent), "", {}, items)
        atomic_write_json(self.index, asdict(self.catalog))

    def item(self, i):
        source = self.media / f"test{i}.mp4"
        source.write_bytes(bytes([i]))
        tech = TechnicalMetrics(
            1, 4, 320, 180, 320, 180, 0, 30, False, 60, 0.01, 0.5, 0, 0, 0, False, "",
            duplicate_group="grp_001" if i != 1 else None, group_rank=i+1,
        )
        data = CatalogSource(source.name, "0/" + source.name, 1, source.stat().st_mtime_ns, f"2024-06-01T09:00:0{i*4}")
        sem = SemanticSummary("local", "v", "en", "Beach", "Sunny day", ["Beach", "Waves"],
                              "wide", "warm", False, "", "pick")
        return CatalogItem(str(i), data, tech, [], sem)

    def post(self, path, body, success=True):
        code, _, raw = self._req("POST", path, token=self.token, body=body)
        if success:
            self.assertEqual(code, 200, raw)
        else:
            self.assertGreaterEqual(code, 400, raw)
        return json.loads(raw)

    def test_browse_index_without_automatic_selection(self):
        body = {"controls": {}, "selection": [], "include_items": True}
        result = self.post(self.url + "/plan", body)
        self.assertEqual(len(result["items"]), 3)
        self.assertEqual(result["selection"], [])
        self.assertEqual(result["groups"], [])
        self.assertNotIn("ranking", result)
        self.post(self.url + "/plan", {**body, "selection": [0]}, False)
        self.post(self.url + "/produce", {**body, "confirmation": result["confirmation"]}, False)
        self.enqueue.assert_not_called()

    def test_selection_reasons_explain_dedup_and_limits(self):
        result = self.post(self.url + "/plan", {"controls": {"dedup": True}})
        self.assertEqual(result["ranking"]["reasons"], {"0": ["group"], "1": ["distinct"]})
        limited = self.post(self.url + "/plan", {"controls": {"dedup": True, "limit": 1}})
        self.assertEqual(limited["ranking"]["matches"], 2)
        self.assertEqual(limited["ranking"]["reasons"], {"0": ["group", "ranked"]})

    def test_auto_join_and_manual_override_use_the_same_ranked_index(self):
        controls = {"mode": "auto", "theme": "waves", "quality": "pick", "no_people": True}
        result = self.state.runtime.call("reel.internal.catalog_plan", {
            "workdir": str(self.wd), "controls": controls, "include_items": True,
        })
        self.assertEqual(result["groups"], [[0, 1]])
        self.assertEqual(result["ranking"]["matches"], 2)
        self.assertIn("group", result["ranking"]["reasons"]["0"])
        self.assertIn("theme", result["ranking"]["reasons"]["1"])
        self.assertEqual(len(result["items"]), 3)
        self.assertNotIn(str(self.work_root), json.dumps(result))
        body = {"revision": result["revision"], "selection": [2, 0], "controls": {"mode": "join", "review": True}}
        proposal = self.post(self.url + "/plan", body)
        self.assertEqual(proposal["groups"], [[2, 0]])
        body["confirmation"] = proposal["confirmation"]
        for override in ({"selection": [0, 2]}, {"selection": [0, 0]}, {"controls": {"mode": "auto"}},
                         {"workdir": "/tmp"}, {"selection": [-1]}, {"selection": [True]}, {"voice_profile": "../x"}):
            self.post(self.url + "/produce", {**body, **override}, False)
        self.enqueue.assert_not_called()
        self.post(self.url + "/produce", body)
        self.assertEqual(self.enqueue.call_args.args[2], ["catalog_prepare", "vlm", "script"])
        self.assertEqual(self.enqueue.call_args.kwargs["catalog_inputs"]["selection"], [2, 0])

    def test_split_ranges_preserve_order_and_bind_to_groups(self):
        revision = self.post(self.url + "/plan", {"controls": {}})["revision"]
        ranges = [{"index": 0, "position": 0, "start": 2, "end": 4},
                  {"index": 0, "position": 2, "start": 0, "end": 1}]
        body = {"revision": revision, "controls": {"mode": "join"}, "selection": [0, 1, 0], "trims": ranges}
        plan = self.post(self.url + "/plan", body)
        self.assertEqual(plan["clip_durations"], [2, 4, 1])
        self.assertEqual(plan["group_positions"], [[0, 1, 2]])
        for change in (ranges[:1], [{**ranges[0], "position": 1}, ranges[1]],
                       [ranges[0], {**ranges[1], "end": 3}], [{**ranges[0], "position": 2}, ranges[1]]):
            self.post(self.url + "/plan", {**body, "trims": change}, False)
        self.post(self.url + "/produce", {**body, "confirmation": plan["confirmation"],
                                           "trims": [{**ranges[0], "start": 3}, ranges[1]]}, False)
        body["controls"] = {"mode": "separate"}
        body["confirmation"] = self.post(self.url + "/plan", body)["confirmation"]
        self.post(self.url + "/produce", body)
        inputs = [call.kwargs["catalog_inputs"]["trims"] for call in self.enqueue.call_args_list]
        self.assertEqual(inputs, [[ranges[0]], [], [{**ranges[1], "position": 0}]])

    def test_trimmed_compilation_requires_fresh_confirmation(self):
        revision = self.post(self.url + "/plan", {"controls": {}})["revision"]
        body = {"controls": {"mode": "join"}, "selection": [1, 0], "revision": revision, "edit_only": True,
                "trims": [{"index": 1, "start": 0.25, "end": 0.75}]}
        proposal = self.post(self.url + "/plan", body)
        self.assertEqual(proposal["durations"], {"1": 0.5, "0": 4})
        body["confirmation"] = proposal["confirmation"]
        for change in ({"edit_only": False}, {"trims": []}, {"trims": [{"index": 1, "start": 0, "end": 5}]},
                       {"trims": [{"index": 2, "start": 0, "end": 1}]}, {"controls": {"mode": "separate"}}):
            self.post(self.url + "/produce", {**body, **change}, False)
        self.enqueue.assert_not_called()
        self.post(self.url + "/produce", body)
        self.assertEqual(self.enqueue.call_args.args[2], ["catalog_prepare"])
        self.assertEqual(self.enqueue.call_args.kwargs["catalog_inputs"]["trims"], body["trims"])

    def test_changed_index_source_and_symbolic_links_are_rejected(self):
        proposal = self.post(self.url + "/plan", {"controls": {}})
        body = {"controls": {}, "revision": proposal["revision"], "selection": [0]}
        (self.media / "test0.mp4").write_bytes(b"changed")
        self.post(self.url + "/plan", body, False)
        body["selection"] = [1]
        source = self.media / "test1.mp4"
        source.unlink()
        source.symlink_to(self.index)
        self.post(self.url + "/plan", body, False)
        body["selection"] = [2]
        atomic_write_json(self.index, {**asdict(self.catalog), "updated_at": "new"})
        self.post(self.url + "/plan", body, False)
        self.enqueue.assert_not_called()

    def test_private_routes_require_authentication_and_fixed_inputs(self):
        self.assertEqual(self._req("GET", self.url)[0], 401)
        self.assertEqual(self._req("POST", self.url + "/scan", body={"basic": True})[0], 401)
        self.post(self.url + "/scan", {"source_dir": "/tmp", "basic": True}, False)
        self.post(self.url + "/plan", {"controls": {"capability_id": "unexpected"}}, False)
        self.post(self.url + "/plan", {"controls": {"limit": 501}}, False)
        self.post(self.url + "/plan", {"controls": {}, "selection": [1]}, False)
        self.enqueue.assert_not_called()
        self.post(self.url + "/scan", {"basic": True})
        self.assertEqual(self.enqueue.call_args.args[2], ["catalog_scan"])
        self.assertEqual(self.enqueue.call_args.kwargs["catalog_inputs"], {"basic": True})

    def test_local_chat_only_proposes_actions_and_preserves_explicit_constraints(self):
        controls = CatalogControls().model_dump()
        proposal = {**controls, "reply": "Selection ready for review.", "action": "pick"}
        request = {"message": "Pick one landscape clip and produce separately.", "controls": controls,
                   "indexed": True, "selected": 2, "ui_language": "en", "history": ["Beach"]}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(proposal)) as model:
            data = self.post("/api/catalogs/chat", request)
            self.assertEqual(data["controls"]["orientation"], "horizontal")
            self.assertEqual(data["controls"]["limit"], 1)
            self.assertNotIn(str(self.work_root), str(model.call_args))
            for changes in ({"path": "/tmp"}, {"limit": -1}, {"action": "delete"}, {"dedup": 1}):
                model.return_value = json.dumps({**proposal, **changes})
                self.post("/api/catalogs/chat", request, False)
            model.return_value = json.dumps({**proposal, "action": "produce", "mode": "join"})
            result = self.post("/api/catalogs/chat", {**request, "message": "Join these without narration"})
            self.assertEqual(result["action"], "edit_only")
            self.assertEqual(result["controls"], {**controls, "mode": "join"})
            result = self.post("/api/catalogs/chat", {**request, "message": "\u5408\u6210\u4e00\u6761\uff0c\u4e0d\u8981\u65c1\u767d"})
            self.assertEqual(result["action"], "edit_only")
            self.enqueue.assert_not_called()
            model.reset_mock()
            self.settings.ollama_url = "https://remote.invalid"
            with self.assertRaises(ModuleError):
                self.state.runtime.call("reel.internal.catalog_chat", request)
            model.assert_not_called()
        self.enqueue.assert_not_called()

    def test_cancel_discards_only_temporary_imports(self):
        self.post(self.url + "/scan", {"basic": True})
        self.post(self.url + "/cancel", {})
        self.assertTrue(self.index.is_file())
        pending = self.post("/api/catalogs", {"name": "Pending"})["id"]
        self.post("/api/catalogs/" + pending + "/cancel", {})
        self.assertFalse((self.work_root / (".catalog-" + pending)).exists())

    def test_scanned_library_reuses_the_index_unless_rescan_requested(self):
        proposal = {**CatalogControls().model_dump(), "reply": "Check selection", "action": "scan"}
        request = {"message": "Pick three clips", "controls": {}, "indexed": True, "selected": 0,
                   "ui_language": "en"}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(proposal)):
            result = self.post("/api/catalogs/chat", request)
            self.assertEqual(result["action"], "pick")
            self.assertEqual(result["controls"]["limit"], 3)
            result = self.post("/api/catalogs/chat", {**request, "message": "Rescan the folder"})
            self.assertEqual(result["action"], "scan")
        self.enqueue.assert_not_called()

    def test_explicit_choices_ignore_negations_and_ambiguous_orientation(self):
        self.assertEqual(explicit_choices("Do not pick vertical clips"), {})
        self.assertEqual(explicit_choices("Both portrait and landscape"), {})
        self.assertEqual(explicit_choices("\u6311\u4e09\u6761\u6a2a\u5c4f\u5408\u6210\u4e00\u6761"),
                         {"limit": 3, "orientation": "horizontal", "mode": "join"})
