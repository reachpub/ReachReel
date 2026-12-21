from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import numpy as np

from reachreel.cli.root import main
from reachreel.core.cache import video_key
from reachreel.core.util import ffmpeg_bin, run
from reachreel.domain.models import VideoInfo
from reachreel.media.inspect import inspect_clip


@unittest.skipUnless(shutil.which(ffmpeg_bin()) and shutil.which("ffprobe"), "FFmpeg is required")
class CatalogScanTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = root / "footage"
        self.source.mkdir()
        self.work_root = root / "output"
        self.catalog = self.work_root / "catalogs" / self.source.name

    def clip(self, name: str, picture: str, duration: float = 3) -> Path:
        path = self.source / name
        run([
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "lavfi", "-i", picture, "-t", str(duration), "-pix_fmt", "yuv420p", path,
        ], timeout=15)
        return path

    def scan(self, *options: str, tier0_only: bool = True) -> dict:
        with redirect_stdout(io.StringIO()) as stdout:
            rc = main(["--ui-language", "en", "scan", str(self.source), "--workspace", str(self.work_root),
                       *(["--basic"] if tier0_only else []), "--format", "json", *options])
        self.assertEqual(rc, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(Path(payload["catalog_dir"]), self.catalog)
        catalog = json.loads((self.catalog / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["summary"], catalog["summary"])
        return catalog

    def test_scan_saves_current_elapsed_seconds_for_each_video_and_batch(self) -> None:
        (self.source / "day1").mkdir()
        self.clip("day1/clip.mp4", "testsrc2=size=160x120:rate=24")
        (self.source / "broken.mp4").write_bytes(b"invalid video")
        elapsed = 0.0

        def identify(path):
            nonlocal elapsed
            elapsed += 1
            if path.name == "broken.mp4":
                raise OSError("Could not read video")
            return video_key(path)

        def inspect(*args):
            nonlocal elapsed
            elapsed += 2
            return inspect_clip(*args)

        def summarize(*args, **kwargs):
            nonlocal elapsed
            elapsed += 4
            return json.dumps({"title": "Shore", "description": "Beach", "quality_tier": "pick"})

        def tool_versions(*args):
            nonlocal elapsed
            elapsed += 8
            return "test-tool-versions"

        with (
            patch("reachreel.pipeline.catalog.perf_counter", side_effect=lambda: elapsed),
            patch("reachreel.pipeline.catalog.video_key", side_effect=identify),
            patch("reachreel.pipeline.catalog.inspect_clip", side_effect=inspect),
            patch("reachreel.engines.vlm.OllamaClient.chat", side_effect=summarize),
            patch("reachreel.pipeline.catalog.CatalogPipeline._tier0_settings", side_effect=tool_versions),
        ):
            first = self.scan(tier0_only=False)["summary"]
            cached = self.scan(tier0_only=False)["summary"]

        self.assertEqual(first.get("video_elapsed_seconds"), {"day1/clip.mp4": 7, "broken.mp4": 1})
        self.assertEqual(first.get("elapsed_seconds"), 16)
        self.assertEqual(first["failed"], 1)
        self.assertEqual(cached["video_elapsed_seconds"], {"day1/clip.mp4": 1, "broken.mp4": 1})
        self.assertEqual(cached["elapsed_seconds"], 10)
        self.assertEqual(cached["tier0_cache_hits"], 1)
        self.assertEqual(cached["tier1_cache_hits"], 1)

    def test_scan_reports_progress_by_video_with_failures(self) -> None:
        (self.source / "day1").mkdir()
        self.clip("day1/clip.mp4", "testsrc2=size=160x120:rate=24")
        (self.source / "broken.mp4").write_bytes(b"invalid video")
        with self.assertLogs("reachreel", level="INFO") as logs, redirect_stdout(io.StringIO()) as stdout:
            rc = main(["--ui-language", "en", "scan", str(self.source), "--workspace", str(self.work_root), "--basic"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.getvalue().strip(), str(self.catalog / "review.html"))
        output = "\n".join(logs.output)
        self.assertIn("Inspect videos 0/2 (0%)", output)
        self.assertIn("Inspect videos 1/2 (50%) · failed 1 · day1/clip.mp4", output)
        self.assertIn("Inspect videos 2/2 (100%) · failed 1", output)

    def test_scan_reports_duplicate_grouping_and_escapes_control_characters(self) -> None:
        self.clip("clip\nsecond line.mp4", "testsrc2=size=160x120:rate=24")
        with self.assertLogs("reachreel", level="INFO") as logs, redirect_stdout(io.StringIO()):
            def rank(items: list) -> None:
                self.assertEqual(len(items), 1)
                self.assertIn("Group duplicate videos", "\n".join(logs.output))

            with patch("reachreel.pipeline.catalog.rank_duplicate_groups", side_effect=rank):
                self.assertEqual(main([
                    "--ui-language", "en", "scan", str(self.source), "--workspace", str(self.work_root),
                    "--basic",
                ]), 0)
        output = "\n".join(logs.output)
        self.assertIn(r"clip\nsecond line.mp4", output)
        self.assertNotIn("\nsecond line.mp4", output)

    def test_mixed_footage_measures_defects_and_creates_local_gallery(self) -> None:
        pattern = "testsrc2=size=320x240:rate=24"
        source = self.clip("clean.mp4", pattern)
        original = hashlib.sha256(source.read_bytes()).digest()
        self.clip("soft.mp4", f"{pattern},gblur=sigma=8")
        self.clip("covered.mp4", "color=c=black:s=320x240:r=24")
        self.clip("tap.mp4", pattern, 0.35)
        self.clip("live.MOV", pattern, 1.8)
        (self.source / "live.HEIC").touch()
        (self.source / "still.jpg").touch()
        data = self.scan()
        self.assertEqual(data["summary"]["images_skipped"], 2)
        by_name = {item["source"]["filename"]: item for item in data["items"]}
        metrics = {name: item["tier0_technical"] for name, item in by_name.items()}
        self.assertGreater(metrics["clean.mp4"]["sharpness"], metrics["soft.mp4"]["sharpness"])
        self.assertIn("blurry", metrics["soft.mp4"]["flags"])
        self.assertIn("black_or_covered", metrics["covered.mp4"]["flags"])
        self.assertIn("static_only", metrics["covered.mp4"]["flags"])
        self.assertIn("too_short", metrics["tap.mp4"]["flags"])
        self.assertIn("live_photo_companion", metrics["live.MOV"]["flags"])
        self.assertTrue((self.catalog / "review.html").is_file())
        for item in by_name.values():
            self.assertLessEqual(len(item["keyframes"]), 3)
            self.assertTrue(item["keyframes"])
            for frame in item["keyframes"]:
                self.assertTrue((self.catalog / frame["path"]).is_file())
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original)

    def test_rename_hits_cache_and_force_preserves_curation(self) -> None:
        source = self.clip("before.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        curation = {"title": "Edited by user", "tags": ["custom"], "note": "Keep this", "decision": "pick"}
        data["items"][0]["user_curation"] = curation
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        source.rename(self.source / "after.mp4")
        with patch("reachreel.pipeline.catalog.inspect_clip",
                   side_effect=AssertionError("Unexpected decode")) as inspect:
            refreshed = self.scan()
        inspect.assert_not_called()
        self.assertEqual(refreshed["items"][0]["source"]["filename"], "after.mp4")
        self.assertEqual(refreshed["items"][0]["user_curation"], curation)
        forced = self.scan("--refresh")
        self.assertEqual(forced["items"][0]["user_curation"], curation)

    def test_groups_identical_takes_and_skips_escaping_symlink_and_own_output(self) -> None:
        source = self.clip("take1.mp4", "testsrc2=size=160x120:rate=24")
        shutil.copy2(source, self.source / "take2.mp4")
        external = self.source.parent / "external.mp4"
        shutil.copy2(source, external)
        (self.source / "escape.mp4").symlink_to(external)
        self.work_root = self.source
        self.catalog = self.work_root / "catalogs" / self.source.name
        self.catalog.mkdir(parents=True)
        shutil.copy2(source, self.catalog / "self.mp4")
        data = self.scan()
        first, second = data["items"]
        self.assertEqual(first["tier0_technical"]["duplicate_group"], second["tier0_technical"]["duplicate_group"])
        self.assertIsNotNone(first["tier0_technical"]["duplicate_group"])
        self.assertEqual({item["tier0_technical"]["group_rank"] for item in (first, second)}, {1, 2})
        self.assertEqual({item["source"]["filename"] for item in (first, second)}, {"take1.mp4", "take2.mp4"})

    def test_skim_makes_one_request_and_invalidates_without_another_decode(self) -> None:
        self.clip("clip.mp4", "testsrc2=size=160x120:rate=24")
        reply = {"title": "<sunset>", "description": "A view of a beach", "tags": ["beach"],
                 "shot_type": "wide", "mood": "calm", "aesthetic_note": "Clean framing",
                 "has_people": False, "quality_tier": "pick"}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(reply)) as chat:
            first = self.scan("--content-language", "en", tier0_only=False)
            self.assertEqual(chat.call_count, 1)
            self.assertEqual(chat.call_args.kwargs["retries"], 1)
            self.assertIn("response_schema", chat.call_args.kwargs)
            self.assertEqual(first["items"][0]["tier1_semantic"]["title"], "<sunset>")
            self.assertIn("&lt;sunset&gt;", (self.catalog / "review.html").read_text(encoding="utf-8"))
            with patch("reachreel.pipeline.catalog.inspect_clip", side_effect=AssertionError("Unexpected decode")):
                self.assertEqual(self.scan("--content-language", "en", tier0_only=False)["summary"]["tier1_cache_hits"], 1)
                self.assertEqual(chat.call_count, 1)
                self.scan("--content-language", "zh", "--vision-model", "new", tier0_only=False)
                self.assertEqual(chat.call_count, 2)

    def test_transient_skim_failure_keeps_scanning(self) -> None:
        self.clip("a.mp4", "testsrc2=size=160x120:rate=24")
        self.clip("b.mp4", "testsrc2=size=160x120:rate=30")
        reply = {"title": "Shore", "description": "Beach", "quality_tier": "pick"}
        body = json.dumps({"choices": [{"message": {"content": json.dumps(reply)}}]}).encode()
        for failure in (
            TimeoutError("Model loading timed out"),
            HTTPError("http://localhost", 503, "Unavailable", {}, io.BytesIO()),
        ):
            with self.subTest(failure=failure), patch(
                "reachreel.engines.vlm.urllib.request.urlopen", side_effect=[failure, io.BytesIO(body)]
            ) as request:
                result = self.scan("--refresh", tier0_only=False)["summary"]
                self.assertEqual(request.call_count, 2)
                self.assertEqual(result["tier1_indexed"], 1)
                self.assertEqual(result["tier1_failures"], 1)

    def test_unreachable_endpoint_skips_further_skim_calls(self) -> None:
        self.clip("a.mp4", "testsrc2=size=160x120:rate=24")
        self.clip("b.mp4", "testsrc2=size=160x120:rate=30")
        with patch("reachreel.engines.vlm.urllib.request.urlopen",
                   side_effect=URLError(ConnectionRefusedError())) as request:
            result = self.scan(tier0_only=False)["summary"]
        self.assertEqual(request.call_count, 1)
        self.assertEqual(result["tier1_failures"], 2)

    def test_json_keeps_pipeline_diagnostics_off_stdout(self) -> None:
        def noisy(*args, **kwargs):
            print("Library diagnostic")
            return SimpleNamespace(summary={})

        with (redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr,
              patch("reachreel.pipeline.catalog.CatalogPipeline.scan", side_effect=noisy)):
            self.assertEqual(main(["scan", str(self.source), "--workspace", str(self.work_root), "--format", "json"]), 0)
        self.assertTrue(json.loads(stdout.getvalue())["ok"])
        self.assertIn("Library diagnostic", stderr.getvalue())

        def broken(*args, **kwargs):
            print("Export diagnostic")
            raise RuntimeError("Export failed")

        with (redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr,
              patch("reachreel.pipeline.catalog.CatalogPipeline.pick", side_effect=broken)):
            self.assertNotEqual(main(["pick", str(self.catalog), "--export-for-editing", "example", "--format", "json"]), 0)
        self.assertIn("Export failed", stderr.getvalue())
        self.assertIn("Export diagnostic", stderr.getvalue())

    def test_catalog_rejects_thumbnail_traversal(self) -> None:
        self.clip("clip.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        data["items"][0]["keyframes"][0]["path"] = "thumbs/../../outside.jpg"
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr:
            rc = main(["scan", str(self.source), "--workspace", str(self.work_root), "--basic", "--format", "json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("Unsafe relative path", stderr.getvalue())

    def test_force_refuses_to_replace_curation_edited_during_the_scan(self) -> None:
        self.clip("clip.mp4", "testsrc2=size=160x120:rate=24")
        original = self.scan()
        original["items"][0]["user_curation"]["note"] = "Keep concurrent edit"
        catalog_file = self.catalog / "catalog.json"

        def edit_during_inspection(*args):
            catalog_file.write_text(json.dumps(original), encoding="utf-8")
            return inspect_clip(*args)

        with (
            patch("reachreel.pipeline.catalog.inspect_clip", side_effect=edit_during_inspection),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()) as stderr,
        ):
            rc = main(["scan", str(self.source), "--workspace", str(self.work_root), "--basic", "--refresh", "--format", "json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("changed during the scan", stderr.getvalue())
        self.assertEqual(json.loads(catalog_file.read_text(encoding="utf-8")), original)

    def test_opt_in_splits_long_clips_on_the_source_clock(self) -> None:
        self.clip("clip.mp4", "testsrc2=size=160x120:rate=24", 4)
        catalog = self.scan("--long-clip-split-seconds", "2")
        items = catalog["items"]
        self.assertGreaterEqual(len(items), 2)
        self.assertEqual(set(catalog["summary"].get("video_elapsed_seconds", {})), {"clip.mp4"})
        self.assertEqual(items[0]["source"]["start_sec"], 0)
        self.assertEqual(items[-1]["source"]["end_sec"], 4)
        for item in items:
            self.assertTrue(all(item["source"]["start_sec"] <= frame["time_sec"] < item["source"]["end_sec"]
                                for frame in item["keyframes"]))

    def test_submillisecond_bounds_exclude_early_frame_and_preserve_near_end_timestamp(self) -> None:
        times = [0.100, 0.1004, 1.9998, 2.000]
        pictures = np.stack([np.full((16, 16, 3), level, dtype=np.uint8) for level in (0, 80, 180, 255)])
        source = self.source / "clip.mp4"
        with patch("reachreel.media.inspect.sample_picture_window", return_value=(times, pictures)):
            result = inspect_clip(source, VideoInfo(str(source), 2, 16, 16, 24.0, False), 0.1003, 1.9999)
        self.assertEqual(result.technical.black_ratio, 0)
        self.assertEqual([time for time, _ in result.thumbnails], [0.1004, 1.9998])

    def pick(self, *options: str) -> dict:
        with redirect_stdout(io.StringIO()) as stdout:
            rc = main(["--ui-language", "en", "pick", str(self.catalog), "--preset", "all", "--format", "json", *options])
        self.assertEqual(rc, 0, stdout.getvalue())
        result = json.loads(stdout.getvalue())
        selection = json.loads(Path(result["output"]).read_text(encoding="utf-8"))
        return {**result, "selection": selection}

    def test_pick_filters_group_members_without_calling_media_tools(self) -> None:
        original = self.clip("shore_a.mp4", "testsrc2=size=160x120:rate=24")
        shutil.copy2(original, self.source / "shore_b.mp4")
        self.clip("portrait.mp4", "testsrc2=size=120x160:rate=24")
        self.clip("live.mp4", "testsrc2=size=160x120:rate=24", 1)
        (self.source / "live.jpg").touch()
        data = self.scan()
        row = next(item for item in data["items"] if item["source"]["filename"] == "shore_b.mp4")
        row["user_curation"] = {"title": "Sunset Cove", "decision": "pick"}
        row["tier1_semantic"] = {
            "vision_model": "test", "prompt_version": "test", "content_language": "en",
            "title": "Waves", "description": "Sea cliffs at dusk", "tags": ["cove"],
            "shot_type": "wide", "mood": "quiet", "has_people": False, "aesthetic_note": "",
            "quality_tier": "keep",
        }
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        self.source.rename(self.source.parent / "offline")
        with (patch("reachreel.pipeline.catalog.run", side_effect=AssertionError("Unexpected subprocess")),
              patch("reachreel.pipeline.catalog.video_key", side_effect=AssertionError("Unexpected source read"))):
            first = self.pick("--theme", "shore", "--best-per-group", "--orientation", "horizontal", "--no-speech")
            self.assertEqual([item["relative_path"] for item in first["selection"]["items"]], ["shore_a.mp4"])
            second = self.pick("--theme", "sunset", "--quality", "pick", "--no-people", "--top", "1", "--name", "night")
            self.assertEqual([item["title"] for item in second["selection"]["items"]], ["Sunset Cove"])
            self.assertEqual(self.pick("--orientation", "vertical")["count"], 1)
            self.assertEqual(self.pick("--speech")["count"], 0)
            self.assertEqual(self.pick("--theme", "live")["count"], 0)
        html = (self.catalog / "review.html").read_text(encoding="utf-8")
        self.assertIn("night", html)
        self.assertIn("Catalog fields match: sunset", html)

    def test_review_checkbox_identifies_the_clip_to_produce(self) -> None:
        self.clip("beach.mp4", "testsrc2=size=160x120:rate=24")
        self.clip("dunes.mp4", "color=c=blue:s=160x120:r=24")
        self.scan()
        selection = self.pick()
        path = Path(selection["output"])
        saved = path.read_bytes()
        page = (self.catalog / "review.html").read_text(encoding="utf-8")
        ids = re.findall(r'data-keep-clip value="([0-9a-f]+)"', page)
        self.assertEqual(len(ids), 2)
        self.assertIn("Copy production command", page)
        self.assertIn("media-src file:", page)
        self.assertIn('<video controls preload="none" playsinline poster="thumbs/', page)
        self.assertIn(f'src="{(self.source / "beach.mp4").resolve().as_uri()}"', page)
        keep, remove = selection["selection"]["items"]
        (self.source / remove["relative_path"]).unlink()

        with redirect_stdout(io.StringIO()) as stdout:
            code = main(["plan", str(path), "--keep-clips", ids[0], "--format", "json"])

        self.assertEqual(code, 0, stdout.getvalue())
        self.assertEqual([row["relative_path"] for row in json.loads(stdout.getvalue())["items"]],
                         [keep["relative_path"]])
        self.assertEqual(path.read_bytes(), saved)

    def test_rerank_uses_one_metadata_request_and_rejects_unmatched_clips(self) -> None:
        self.clip("beach.mp4", "testsrc2=size=160x120:rate=24")
        self.clip("dunes.mp4", "color=c=blue:s=160x120:r=24")
        self.scan()
        reply = {"matches": [
            {"id": 1, "relevance": 0, "reason": "Wrong location"},
            {"id": 2, "relevance": 5, "reason": "Good color palette"},
        ]}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(reply)) as chat:
            selected = self.pick("--theme", "opening", "--rerank")
        self.assertTrue(selected["reranked"])
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(selected["count"], 1)
        self.assertEqual(selected["selection"]["items"][0]["selection_reason"], "Good color palette")

    def test_rerank_shortlists_distinct_groups_and_sends_matching_fields(self) -> None:
        self.clip("a.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        template = data["items"][0]
        template["tier1_semantic"] = {
            "vision_model": "test", "prompt_version": "test", "content_language": "en",
            "title": "Scene", "description": "Light", "tags": [], "shot_type": "wide",
            "mood": "calm", "has_people": False, "aesthetic_note": "", "quality_tier": "keep",
        }
        data["items"] = []
        for index in range(26):
            row = deepcopy(template)
            path = f"location/{index:02}.mp4"
            row["source"]["relative_path"] = path
            row["tier0_technical"].update(
                duplicate_group="repeat" if index < 25 else None, group_rank=index + 1 if index < 25 else None
            )
            data["items"].append(row)
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        reply = {"matches": [{"id": i, "relevance": 5, "reason": "Location matches"} for i in (1, 2)]}
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps(reply)) as chat:
            selected = self.pick("--theme", "location", "--best-per-group", "--rerank")
        records = json.loads(chat.call_args.args[0][1]["content"])["items"]
        self.assertEqual([row.get("relative_path") for row in records], ["location/00.mp4", "location/25.mp4"])
        self.assertTrue(all(row.get("mood") == "calm" and row.get("shot_type") == "wide" for row in records))
        self.assertTrue(selected["reranked"])

    def test_theme_matches_unspaced_han_words_and_whole_latin_words(self) -> None:
        self.clip("location.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        data["items"][0]["user_curation"]["title"] = "\u843d\u65e5\u6d77\u8fb9\u6728\u6808\u9053"
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.pick("--theme", "\u6d77\u8fb9\u843d\u65e5")["count"], 1)
        self.assertEqual(self.pick("--theme", "cat")["count"], 0)
        self.assertEqual(self.pick("--theme", "LOCATION")["count"], 1)

    def test_review_accepts_null_curation_fields_and_localizes_manual_badge(self) -> None:
        self.clip("a.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        data["items"][0]["user_curation"] = {"decision": "pick", "tags": None, "note": None}
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["--ui-language", "zh-CN", "pick", str(self.catalog), "--preset", "all", "--format", "json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["count"], 1)
        html = (self.catalog / "review.html").read_text(encoding="utf-8")
        self.assertIn("\u4eba\u5de5\u6807\u6ce8 \u00b7 \u63a8\u8350", html)

    def test_handoff_refuses_output_inside_source_before_creating_it(self) -> None:
        self.clip("a.mp4", "testsrc2=size=160x120:rate=24")
        self.scan()
        outside_alias = self.source.parent / "alias"
        outside_alias.symlink_to(self.source, target_is_directory=True)
        for handoff_args in (
            ["--handoff-mode", "copy", "--handoff-dir"],
            ["--handoff-mode", "symlink", "--handoff-dir"],
            ["--export-for-editing"],
        ):
            with self.subTest(flag=handoff_args[0]), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr:
                rc = main([
                    "--ui-language", "en", "pick", str(self.catalog), "--preset", "all",
                    *handoff_args, str(outside_alias / "new"), "--format", "json",
                ])
                self.assertNotEqual(rc, 0)
                self.assertIn("overlaps the source", stderr.getvalue())
            self.assertFalse((self.source / "new").exists())

    def test_explicit_defect_filter_also_respects_saved_flags(self) -> None:
        self.clip("soft.mp4", "testsrc2=size=160x120:rate=24")
        data = self.scan()
        metrics = data["items"][0]["tier0_technical"]
        metrics["sharpness"] = 20
        metrics["flags"] = ["blurry"]
        (self.catalog / "catalog.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.pick("--preset", "vlog")["count"], 1)
        self.assertEqual(self.pick("--preset", "vlog", "--exclude-flags", "blurry")["count"], 0)
        self.assertEqual(self.pick("--preset", "vlog", "--exclude-flags", "blurry,severe_shake")["count"], 0)

    def test_export_failure_leaves_both_handoff_destinations_unpublished(self) -> None:
        self.clip("test.mp4", "testsrc2=size=160x120:rate=24")
        self.scan()
        copies, bundle = (self.catalog.parent / name for name in ("copies", "bundle"))
        with (
            patch("reachreel.pipeline.catalog.write_catalog_edit_bundle", side_effect=RuntimeError("encode failure")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()) as stderr,
        ):
            rc = main([
                "--ui-language", "en", "pick", str(self.catalog),
                "--handoff-mode", "copy", "--handoff-dir", str(copies),
                "--export-for-editing", str(bundle),
                "--name", "failed", "--preset", "all", "--format", "json",
            ])
        self.assertNotEqual(rc, 0)
        self.assertIn("encode failure", stderr.getvalue())
        self.assertFalse(copies.exists())
        self.assertFalse(bundle.exists())
        self.assertFalse((self.catalog / "selections/failed.json").exists())

    def test_selection_name_cannot_escape_catalog(self) -> None:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr:
            rc = main(["--ui-language", "en", "pick", str(self.catalog), "--name", "../outside", "--format", "json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("Selection names", stderr.getvalue())
        self.assertFalse((self.catalog.parent / "outside.json").exists())


if __name__ == "__main__":
    unittest.main()
