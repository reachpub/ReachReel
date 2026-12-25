"""Import a generated video and exercise the isolated Studio pipeline without downloading models."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from reachreel.core.util import ffmpeg_bin, ffprobe_json, find_ffmpeg, find_ffprobe, run
from reachreel.server.app import create_server

# Keep the real worker entry point, event pipe, media tools, manifest and QA.
_WORKER = """
from unittest.mock import patch
import shutil
from reachreel.domain.models import NarrationSegment
from reachreel.capabilities.worker import main

def synthesize(engine, text, out_wav, *, speed):
    shutil.copyfile(VOICE, out_wav)
    return 3.0

with (
    patch('reachreel.pipeline.orchestrator.analyze_profile', return_value=None),
    patch('reachreel.engines.vlm.analyze_scene', return_value={'summary':'A moving pattern.'}),
    patch('reachreel.pipeline.orchestrator.generate_publishing_copy',
          return_value=(['Travel day', 'Trip two'], 'Travel story', 0)),
    patch('reachreel.pipeline.orchestrator.generate_script',
          return_value=[NarrationSegment(1, [1], 'A pattern moves across the screen.')]),
    patch('reachreel.engines.tts.SayEngine.synthesize', synthesize),
    patch('reachreel.engines.tts.SayEngine.language'),
    patch('reachreel.media.subtitles.transcribe_with_mlx_whisper', return_value=None),
):
    raise SystemExit(main())
"""


@unittest.skipUnless(os.environ.get("REACHREEL_INTEGRATION") == "1", "set REACHREEL_INTEGRATION=1")
@unittest.skipUnless(find_ffmpeg() and find_ffprobe(), "FFmpeg is required")
class StudioCreationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.video = root / "Trip clip.mp4"
        voice = root / "voice.wav"
        for source, args, target in (
            ("testsrc2=size=320x180:rate=24:duration=6", ["-c:v", "libx264"], self.video),
            ("sine=sample_rate=48000:duration=3", ["-c:a", "pcm_s16le"], voice),
        ):
            run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", source, *args, target], timeout=30)
        config = root / "studio.toml"
        config.write_text('tts_engine = "say"\ncache_enabled = false\n', encoding="utf-8")
        self.httpd, self.state = create_server(
            work_root=root / "projects", port=0, config_path=config, write_token_file=False, default_lang="en",
        )
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.state.close)
        self.enterContext(patch.object(self.state.runner, "_build_stage_command", return_value=[
            sys.executable, "-c", f"VOICE = {str(voice)!r}\n" + _WORKER,
        ]))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None, *, expected=None):
        conn = HTTPConnection(*self.httpd.server_address, timeout=15)
        try:
            conn.request(method, path, body, {
                "X-ReachReel-Token": self.state.token,
                "Content-Type": "application/octet-stream" if isinstance(body, bytes) else "application/json",
            })
            response = conn.getresponse()
            raw = response.read()
            self.assertIn(response.status, (expected,) if expected else (200, 201, 202), raw[:500])
            return raw if path.endswith((".mp4", ".jpg", "/video", "/source-video", ".zip")) else json.loads(raw)
        finally:
            conn.close()

    def wait_for_run(self, path, job_id):
        until = time.monotonic() + 90
        while self.state.runner.job_state(job_id) != "idle" and time.monotonic() < until:
            time.sleep(0.1)
        detail = self.request("GET", path)
        self.assertEqual(detail["runtime_state"], "idle")
        self.assertEqual(detail["events"][-1].get("status"), "done", detail["events"][-4:])
        return detail

    def test_preview_file_and_resume_without_production(self):
        path = "/api/system/preview?filename=Trip.mp4&review=1"
        plan = self.request("POST", path, self.video.read_bytes())
        self.assertTrue(plan["dry_run"])
        self.assertEqual([s["stage"] for s in plan["stages"] if s["action"] == "run"][-1], "script")
        self.assertNotIn("workdir", plan)
        only = self.request("POST", "/api/system/preview?filename=Trip.mp4&analysis=1", self.video.read_bytes())
        self.assertEqual([s["stage"] for s in only["stages"] if s["action"] == "run"], ["probe", "profile", "vlm"])
        self.assertFalse(self.state.discover_jobs())
        self.assertFalse(list(self.state.work_root.glob(".preview-file-*")))
        job = self.request("POST", "/api/jobs?filename=Test.mp4&analysis=1", self.video.read_bytes())["job_id"]
        self.wait_for_run("/api/jobs/" + job, job)
        manifest = self.state.work_root / job / "manifest.json"
        before = manifest.read_bytes()
        plan = self.request("POST", "/api/system/plan", json.dumps({"job": job}))
        self.assertEqual(next(s["stage"] for s in plan["stages"] if s["action"] == "run"), "script")
        self.assertEqual(before, manifest.read_bytes())

    def test_standalone_tools_from_analysis_to_delivery(self):
        job = self.request("POST", "/api/jobs?filename=Test.mp4&analysis=1", self.video.read_bytes())["job_id"]
        path = "/api/jobs/" + job
        detail = self.wait_for_run(path, job)
        scene = detail["evidence_scenes"][0]["id"]
        self.request("POST", path + "/tools", json.dumps({
            "action": "scene_evidence", "scene": scene, "revision": detail["tools"]["revision"],
        }))
        detail = self.wait_for_run(path, job)
        self.assertIn(scene, detail["tools"]["evidence"])
        bundle = self.request("GET", path + f"/preview/scene-{scene}.zip")
        self.assertTrue(bundle.startswith(b"PK"))
        self.request("GET", path + "/preview/scene-9999.zip", expected=404)
        for action in ("script", "tts", "subtitles", "mix", "render", "qa", "post", "licenses", "cuts"):
            with self.subTest(action=action):
                body = {"action": action, "revision": detail["tools"]["revision"], "timing": "segments"}
                self.request("POST", path + "/tools", json.dumps(body))
                detail = self.wait_for_run(path, job)
                if action in ("script", "tts", "subtitles", "mix"):
                    self.assertFalse(detail["has_final"])
        tools = detail["tools"]
        self.assertTrue(detail["qa"]["checks"])
        self.assertEqual(tools["post"]["titles"][0], "Travel day")
        self.assertTrue(self.request("GET", path + "/preview/" + tools["post"]["cover"]))
        self.assertIn("licenses", tools)
        self.assertIn("items", tools["cuts"])

    def test_cut_comparison_and_confirmed_application(self):
        job = self.request("POST", "/api/jobs?filename=Cut.mp4&analysis=1", self.video.read_bytes())["job_id"]
        path = "/api/jobs/" + job
        detail = self.wait_for_run(path, job)
        # Supply one deterministic suggestion, keeping revision checks, export, and editing real.
        worker = """
from reachreel.pipeline.orchestrator import Pipeline, CUT_PREVIEW_VERSION

def suggest(self, info, scenes, cuts, segments, revisions, **kwargs):
    row = dict(id="tail", start=5.0, end=6.0, seconds_saved=1.0, reason="stationary_tail")
    return dict(cut_preview_version=CUT_PREVIEW_VERSION, cut_suggestions=[row], **revisions)

Pipeline._suggest_cuts = suggest
""" + _WORKER
        with patch.object(self.state.runner, "_build_stage_command", return_value=[sys.executable, "-c", worker]):
            for action in ("cuts", "cut_evidence", "cut_apply"):
                tools = detail["tools"]
                body = {"action": action, "revision": tools["revision"]}
                if action != "cuts":
                    body.update(cut_revision=tools["cuts"]["revision"], selection=["tail"])
                self.request("POST", path + "/tools", json.dumps(body))
                detail = self.wait_for_run(path, job)
                if action == "cut_evidence":
                    item, = detail["tools"]["cuts"]["items"]
                    for name in ("before.mp4", "after.mp4"):
                        self.assertTrue(self.request("GET", path + "/preview/" + item["evidence"] + "/" + name))
        self.assertAlmostEqual(detail["cuts"]["edited_duration"], 5.0, places=1)
        self.assertNotIn("cuts", detail["tools"])
        self.assertGreater(detail["history_count"], 0)

    def test_design_task_publishes_a_local_profile(self):
        root = self.video.parent
        self.state.config_path.write_text(f'data_root = "{root}"\n', encoding="utf-8")
        worker = f"VOICE = {str(root / 'voice.wav')!r}\n" + _WORKER.replace(
            "with (", """with (
    patch('reachreel.engines.tts.Qwen3TTSEngine.synthesize',
          side_effect=lambda text, path, **kwargs: shutil.copyfile(VOICE, path)),
    patch('reachreel.pipeline.voice_profiles.master_reference_audio',
          side_effect=lambda src, dst, **kwargs: (shutil.copyfile(src, dst), 3.0)[1]),""",
        )
        base = "/api/voice-profiles/"
        with patch.object(self.state.runner, "_build_stage_command", return_value=[sys.executable, "-c", worker]):
            task = self.request("POST", base + "design", '{"name":"guide","design":"Calm host"}')["task"]
            until = time.monotonic() + 30
            while time.monotonic() < until:
                status = self.request("GET", base + "tasks/" + task)["status"]
                if status not in ("running", "queued"):
                    break
                time.sleep(0.1)
            directory = self.state.work_root / (".voice-" + task)
            self.assertEqual(status, "done", self.state.runner.recent_events(directory)[-3:])
        self.assertTrue((root / "voices/guide/profile.json").is_file())
        self.assertEqual(self.request("GET", base + "guide")["profile"]["source"], "design")

    def test_catalog_scan_dedup_manual_order_and_compilation(self):
        key = self.request("POST", "/api/catalogs", '{"name":"Travel"}')["id"]
        path = "/api/catalogs/" + key
        for folder in ("0", "1"):
            self.request("POST", path + "/files?filename=clip.mp4&folder=" + folder, self.video.read_bytes())
        self.request("POST", path + "/scan", '{"basic":true}')
        until = time.monotonic() + 45
        while self.state.runner.job_state(".catalog-" + key) != "idle" and time.monotonic() < until:
            time.sleep(0.1)
        wd = self.state.work_root / (".catalog-" + key)
        self.assertTrue(self.request("GET", path)["indexed"], self.state.runner.recent_events(wd)[-4:])
        picked = self.request("POST", path + "/plan", '{"controls":{},"include_items":true}')
        self.assertEqual(len(picked["items"]), 2)
        self.assertEqual(len(picked["selection"]), 1)
        self.assertTrue(picked["items"][0]["group"])
        preview = path + "/preview/" + picked["revision"] + "/0/"
        thumb = path + "/preview/" + picked["items"][0]["thumbnail"]
        self.assertTrue(self.request("GET", thumb).startswith(bytes.fromhex("ffd8")))
        self.assertEqual(self.request("GET", preview + "video"), self.video.read_bytes())
        body = {"controls": {"mode": "join"}, "revision": picked["revision"], "selection": [1, 0]}
        proposal = self.request("POST", path + "/plan", json.dumps(body))
        self.assertEqual(proposal["groups"], [[1, 0]])
        body["confirmation"] = proposal["confirmation"]
        result = self.request("POST", path + "/produce", json.dumps(body))
        job, = result["jobs"]
        self.wait_for_run("/api/jobs/" + job, job)
        manifest = json.loads((self.state.work_root / job / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["studio_import"]["selection"], [1, 0])
        self.assertAlmostEqual(manifest["source_sequence"]["duration_sec"], 12, places=1)
        self.assertTrue(self.request("GET", "/api/jobs/" + job + "/preview/final.mp4"))
        self.assertEqual(self.request("GET", path)["jobs"][0]["status"], "done")

        body.update(edit_only=True, trims=[{"index": 1, "start": 1.0, "end": 3.0}])
        body["confirmation"] = self.request("POST", path + "/plan", json.dumps(body))["confirmation"]
        job, = self.request("POST", path + "/produce", json.dumps(body))["jobs"]
        detail = self.wait_for_run("/api/jobs/" + job, job)
        self.assertTrue(detail["edit_only"])
        self.assertFalse(detail["has_final"])
        self.assertTrue(self.request("GET", detail["source_url"]))
        self.assertAlmostEqual(detail["video"]["duration"], 8, places=1)
        self.assertTrue(self.request("GET", path)["jobs"][0]["edit_only"])

        body.update(selection=[0, 0], trims=[
            {"index": 0, "position": 0, "start": 4, "end": 6},
            {"index": 0, "position": 1, "start": 0, "end": 1},
        ])
        body["confirmation"] = self.request("POST", path + "/plan", json.dumps(body))["confirmation"]
        job, = self.request("POST", path + "/produce", json.dumps(body))["jobs"]
        detail = self.wait_for_run("/api/jobs/" + job, job)
        self.assertAlmostEqual(detail["video"]["duration"], 3, places=1)
        manifest = json.loads((self.state.work_root / job / "manifest.json").read_text())
        self.assertEqual([(c["start_sec"], c["end_sec"]) for c in manifest["source_sequence"]["clips"]],
                         [(4, 6), (0, 1)])
        self.assertEqual(self.request("GET", path)["jobs"][0]["trims"], body["trims"])

    def test_batch_analysis_then_selective_production_and_review(self):
        group = "b" * 32
        ids = []
        for index in range(2):
            job = self.request(
                "POST", f"/api/jobs?filename=clip{index}.mp4&batch={group}&analysis=1&review={index}",
                self.video.read_bytes(),
            )
            self.assertEqual(job["stages"], ["vlm"])
            ids.append(job["job_id"])
        for job_id in ids:
            detail = self.wait_for_run("/api/jobs/" + job_id, job_id)
            self.assertEqual(detail["status"]["pending_stages"][0], "script")
            self.assertFalse(detail["segments"])
            self.assertFalse(detail["has_final"])
        cards = self.request("GET", "/api/jobs")["jobs"]
        self.assertEqual({card["batch_id"] for card in cards}, {group})
        for card in cards:
            self.assertGreater(card["scene_count"], 0)
            self.assertIn("moving pattern", card["scene_summary"])
        paths = ["/api/jobs/" + job_id for job_id in ids]
        for index in (1, 0):
            result = self.request("POST", paths[index] + "/stages", b'{"stages":"after_analysis"}')
            self.assertEqual(result["stages"][0], "script")
            self.assertEqual(result["stages"][-1], "script" if index else "qa")
            detail = self.wait_for_run(paths[index], ids[index])
            if index:
                self.assertEqual(detail["status"]["pending_stages"][0], "tts")
                self.assertFalse(self.request("GET", paths[0])["segments"])
            else:
                self.assertTrue(detail["status"]["complete"])
        self.assertEqual(len(self.request("GET", "/api/jobs")["jobs"]), 2)

    def test_youtube_separate_translations_and_switchable_track(self):
        from reachreel.media.subtitles import read_srt

        job = self.request("POST", "/api/jobs?filename=Project.mp4&review=0", self.video.read_bytes())["job_id"]
        path = "/api/jobs/" + job
        result = self.wait_for_run(path, job)
        source = self.state.work_root / job / "subtitles.srt"
        original = source.read_bytes()
        worker = self.state.runner._build_stage_command.return_value
        prefix = """
import json
from reachreel.engines.vlm import OllamaClient
def translate(self, messages, **kwargs):
    language, lines = messages[-1]["content"].split("\\n", 1)
    value = "The scene changes as the pattern moves." if "(en)" in language else "\\u753b\\u9762\\u304c\\u5909\\u308f\\u308a\\u307e\\u3059\\u3002"
    return json.dumps({key: value for key in json.loads(lines)})
OllamaClient.chat = translate
"""
        command = [*worker[:-1], prefix + worker[-1]]
        body = {"action": "youtube", "targets": ["en", "ja", "EN"], "revision": result["tools"]["revision"]}
        self.request("POST", path + "/tools", json.dumps({**body, "targets": ["../outside"]}), expected=409)
        with patch.object(self.state.runner, "_build_stage_command", return_value=command):
            plan = self.request("POST", path + "/tools", json.dumps(body))
            self.assertEqual(plan["stages"], ["translate", "translate", "render", "qa"])
            detail = self.wait_for_run(path, job)
        self.assertEqual(original, source.read_bytes())
        self.assertEqual(detail["tools"]["translations"], ["subtitles.en.srt", "subtitles.ja.srt"])
        for name in detail["tools"]["translations"]:
            captions = read_srt(source.with_name(name))
            self.assertEqual([(c.start, c.end) for c in captions], [(c.start, c.end) for c in read_srt(source)])
        streams = ffprobe_json(Path(detail["status"]["artifacts"]["output"]))["streams"]
        self.assertEqual([s["codec_name"] for s in streams if s["codec_type"] == "subtitle"], ["mov_text"])
        self.assertTrue(detail["status"]["complete"])

    def test_resume_only_failed_tasks_at_original_stopping_point(self):
        with patch.object(self.state.runner, "_run_stage", return_value=(1, ["fixture failure"], {})):
            ids = []
            for query in ("analysis=1", "review=1"):
                job = self.request("POST", "/api/jobs?filename=Trip.mp4&" + query, self.video.read_bytes())["job_id"]
                ids.append(job)
                until = time.monotonic() + 10
                while self.state.runner.job_state(job) != "idle" and time.monotonic() < until:
                    time.sleep(0.05)
        cards = {card["id"]: card for card in self.request("GET", "/api/jobs")["jobs"]}
        for job, stop in zip(ids, ["script", "tts"], strict=True):
            path = "/api/jobs/" + job
            task = cards[job]["task"]
            self.assertEqual(task["outcome"], "failed")
            self.assertEqual(task["stage"], "vlm")
            request = {"stages": "resume", "revision": task["revision"], "run_id": task["run_id"]}
            for key in ["revision", "run_id"]:
                self.request("POST", path + "/stages", json.dumps({**request, key: "stale"}).encode(), expected=409)
            self.request("POST", path + "/stages", json.dumps(request).encode())
            result = self.wait_for_run(path, job)
            self.assertEqual(result["status"]["pending_stages"][0], stop)
            self.assertNotIn("revision", result["task"])
            self.request("POST", path + "/stages", json.dumps(request).encode(), expected=409)

    def test_empty_workspace_through_review_and_final_preview(self):
        self.assertEqual(self.request("GET", "/api/jobs")["jobs"], [])
        job = self.request("POST", "/api/jobs?filename=Trip%20clip.mp4&language=en&review=1", self.video.read_bytes())
        path = "/api/jobs/" + job["job_id"]
        detail = self.wait_for_run(path, job["job_id"])
        self.assertEqual(detail["settings"]["content_language"], "en")
        self.assertTrue(detail["segments"])
        self.assertFalse(detail["has_final"])
        self.assertEqual(detail["status"]["pending_stages"][0], "tts")
        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps({
            "reply": "Try this.", "lines": [{"id": 1, "text": "Watch the pattern move."}], "settings": {},
        })):
            answer = self.request("POST", path + "/chat", b'{"message":"Shorten the first line"}')
        plan = answer["proposal"]
        revision = json.dumps({"before": plan["before"], "after": plan["after"]}).encode()
        self.request("POST", path + "/revise-narration", revision)
        run_info = self.request("POST", path + "/stages", b'{"stages":"pending"}')
        self.assertEqual(run_info["stages"], ["tts", "subtitles", "mix", "render", "qa"])
        detail = self.wait_for_run(path, job["job_id"])
        self.assertTrue(detail["status"]["complete"], detail["status"])
        self.assertEqual(detail["segments"][0]["text"], "Watch the pattern move.")
        self.assertTrue(detail["qa"]["checks"])
        output = Path(detail["status"]["artifacts"]["output"])
        self.assertEqual(self.request("GET", path + "/preview/final.mp4"), output.read_bytes())
        self.assertTrue({"video", "audio"} <= {s["codec_type"] for s in ffprobe_json(output)["streams"]})

        with patch("reachreel.engines.vlm.OllamaClient.chat", return_value=json.dumps({
            "reply": "", "lines": [], "settings": {"subtitle_size": 62, "ambient_volume": 0.1},
        })):
            answer = self.request("POST", path + "/chat", b'{"message":"Larger subtitles and less sound"}')
        plan = answer["proposal"]
        patch_body = json.dumps({**plan["after"], "_expected": plan["expected"]}).encode()
        saved = self.request("PUT", path + "/settings", patch_body)["job"]
        self.assertEqual(saved["settings"]["subtitle_size"], 62)
        self.assertEqual(saved["settings"]["ambient_volume"], 0.1)
        self.assertIsNone(saved["qa"])
        run_info = self.request("POST", path + "/stages", b'{"stages":"pending"}')
        self.assertEqual(run_info["stages"], answer["stages"])
        self.assertNotIn("tts", run_info["stages"])
        detail = self.wait_for_run(path, job["job_id"])
        self.assertTrue(detail["status"]["complete"], detail["status"])
        self.assertTrue(detail["qa"]["checks"])
