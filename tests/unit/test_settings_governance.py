"""Studio settings and QA writes must share the pipeline's directory lock."""
from __future__ import annotations

import fcntl
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apcore_kit.core import ModuleError

from reachreel.capabilities import create_runtime
from reachreel.capabilities.features.stages import modules
from reachreel.core.config import Settings
from reachreel.domain.models import VideoInfo
from reachreel.pipeline import qa
from reachreel.pipeline.batch import BatchOptions, BatchPipeline
from reachreel.pipeline.context import resolve_workdir_context
from reachreel.pipeline.diagnostics import workdir_status
from reachreel.pipeline.edit_service import update_settings
from reachreel.pipeline.orchestrator import Pipeline
from reachreel.pipeline.qa import QAReport

from . import test_studio_server as studio


def _hold_lock(path: Path, ready, release) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ready.set()
        release.wait(15)
    finally:
        os.close(fd)


class SettingsCapabilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.workdir = studio._seed_studio_job(self.root)
        self.manifest = self.workdir / "manifest.json"
        self.runtime = create_runtime(include_internal=True)
        self.addCleanup(self.runtime.close)

    def update(self, changes):
        return self.runtime.call(
            "reel.internal.update_settings", {"workdir": str(self.workdir), "changes": changes},
        )

    def test_settings_are_internal_and_validate_the_whole_patch(self) -> None:
        public = create_runtime()
        self.addCleanup(public.close)
        self.assertIsNone(public.registry.get_definition("reel.internal.update_settings"))
        definition = self.runtime.registry.get_definition("reel.internal.update_settings")
        self.assertIsNotNone(definition)
        self.assertFalse(definition.annotations.discoverable)
        self.assertFalse(definition.annotations.readonly)
        before = self.manifest.read_bytes()
        for bad in (
            {}, {"unknown": 1}, {"target_lufs": -18}, {"burn_subtitles": "false"},
            {"burn_subtitles": 1}, {"bgm_volume": True}, {"subtitle_size": "44"},
            {"subtitle_size": 35.5}, {"subtitle_size": 501}, {"subtitle_preset": None},
            {"quality": "typo"}, {"quality": ""}, {"loudness": float("inf")}, {"bgm_volume": float("nan")},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ModuleError):
                    self.update({"ambient_volume": 0, **bad} if bad else {})
                self.assertEqual(self.manifest.read_bytes(), before)
        result = self.update({"burn_subtitles": False, "subtitle_margin_v": 0})
        self.assertIs(result["updated"]["burn_subtitles"], False)
        self.assertEqual(result["updated"]["subtitle_margin_v"], 0)

    def test_settings_patch_keeps_last_completed_render_separate_from_next_recipe(self) -> None:
        saved = json.loads(self.manifest.read_bytes())
        rendered = {"loudness": -14, "subtitle_margin_v": 36, "burn_subtitles": True}
        saved["render_settings"] = rendered
        saved["settings_snapshot"]["loudness"] = -16
        saved["pending_settings_stages"] = ["mix", "render", "qa"]
        self.manifest.write_text(json.dumps(saved), encoding="utf-8")
        changes = {"loudness": -18, "subtitle_margin_v": 0, "burn_subtitles": False}
        self.update(changes)
        current = json.loads(self.manifest.read_bytes())
        self.assertEqual(current["render_settings"], rendered)
        self.assertEqual(current["mix_loudness"], -14)
        for key, value in changes.items():
            self.assertEqual(current["settings_snapshot"][key], value)

    def test_mix_rejects_snapshot_changed_before_lock(self) -> None:
        original = modules._build_workdir_pipeline
        info = VideoInfo(**json.loads(self.manifest.read_bytes())["video"])

        def pause(*args, **kwargs):
            pipeline = original(*args, **kwargs)
            update_settings(self.workdir, {"loudness": -18})
            return pipeline

        with (
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
            patch("reachreel.pipeline.orchestrator.mix_audio") as mixer,
        ):
            with patch.object(modules, "_build_workdir_pipeline", side_effect=pause), self.assertRaises(ModuleError) as raised:
                self.runtime.call("reel.stage.mix", {"workdir": str(self.workdir), "bgm": False})
            self.assertEqual(raised.exception.code, "REEL_WORKDIR_BUSY")
            mixer.assert_not_called()
            saved = json.loads(self.manifest.read_bytes())
            self.assertEqual(saved["settings_snapshot"]["loudness"], -18)
            self.assertIn("studio_settings_rev", saved["artifact_inputs"]["mix"])
            self.runtime.call("reel.stage.mix", {"workdir": str(self.workdir), "bgm": False})
            self.assertEqual(mixer.call_args.kwargs["settings"].loudness, -18)

    def test_sequential_writes_refresh_the_expected_manifest(self) -> None:
        pipeline, _ = modules._build_workdir_pipeline(str(self.workdir), {})
        pipeline.run(only="qa", print_qa=False)
        pipeline.run(only="qa", print_qa=False)
        self.assertIn("qa", json.loads(self.manifest.read_bytes()))

    def test_settings_preserve_scenes_only_job(self) -> None:
        info = VideoInfo(**json.loads(self.manifest.read_bytes())["video"])
        self.manifest.unlink()
        self.update({"loudness": -18, "quality": "medium"})
        saved = json.loads(self.manifest.read_bytes())
        self.assertEqual(saved["video"]["path"], info.path)
        self.assertEqual(saved["settings_snapshot"]["quality"], "balanced")
        with (
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
            patch("reachreel.pipeline.orchestrator.mix_audio") as mixer,
        ):
            self.runtime.call("reel.stage.mix", {"workdir": str(self.workdir), "bgm": False})
            self.assertEqual(mixer.call_args.kwargs["settings"].loudness, -18)
        self.manifest.unlink()
        for invalid in ({}, {"video": {"path": " "}}, {"video": 42}):
            (self.workdir / "scenes.json").write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaises(ModuleError):
                self.update({"loudness": -17})
            self.assertFalse(self.manifest.exists())

    def test_batch_resume_uses_saved_job_values_and_keeps_explicit_overrides(self) -> None:
        source = self.root / "media"
        source.mkdir()
        (source / "clip.mp4").write_bytes(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        output = self.root / "batch" / "output"
        options = BatchOptions("none", None, True, False, False)
        for explicit in (False, True):
            settings = Settings(loudness=-14)
            batch = BatchPipeline(source, settings, **({"explicit_fields": {"loudness"}} if explicit else {}))
            directory = output / str(explicit)
            item, = batch._items(directory, options)
            wd = studio._seed_studio_job(source, str(item.workdir))
            (wd / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
            self.assertEqual(workdir_status(wd)["pending_stages"], [])
            update_settings(wd, {"loudness": -18, "burn_subtitles": False})
            manifest = wd / "manifest.json"
            info = VideoInfo(**json.loads(manifest.read_bytes())["video"])

            def render(**kwargs):
                kwargs["out"].write_bytes(b"new render")
                return kwargs["burn"]

            with (
                patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
                patch("reachreel.pipeline.orchestrator.mix_audio") as mix,
                patch("reachreel.pipeline.orchestrator.render", side_effect=render) as renderer,
            ):
                batch._produce(item, options, directory / "batch.json")
            self.assertEqual(item.status, "complete")
            expected = -14 if explicit else -18
            self.assertEqual(mix.call_args.kwargs["settings"].loudness, expected)
            self.assertIs(renderer.call_args.kwargs["burn"], False)
            saved = json.loads(manifest.read_bytes())["settings_snapshot"]
            self.assertEqual(saved["loudness"], expected)
            self.assertIs(saved["burn_subtitles"], False)
            self.assertTrue(settings.burn_subtitles)
            self.assertEqual(settings.loudness, -14)

    def test_completed_batch_replans_explicit_mix_even_when_only_render_is_pending(self) -> None:
        source = self.root / "clips"
        source.mkdir()
        (source / "clip.mp4").write_bytes(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        options = BatchOptions("none", None, True, False, False)
        batch = BatchPipeline(source, Settings(loudness=-14), explicit_fields={"loudness"})
        for only_render in (False, True):
            directory = self.root / "batch" / str(only_render)
            item, = batch._items(directory, options)
            wd = studio._seed_studio_job(source, str(item.workdir))
            (wd / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
            path = wd / "manifest.json"
            manifest = json.loads(path.read_bytes())
            manifest["settings_snapshot"]["loudness"] = -18
            path.write_text(json.dumps(manifest), encoding="utf-8")
            if only_render:
                update_settings(wd, {"subtitle_margin_v": 0})
            self.assertNotIn("mix", workdir_status(wd)["pending_stages"])
            with (
                patch("reachreel.pipeline.orchestrator.probe_video", return_value=VideoInfo(**manifest["video"])),
                patch("reachreel.pipeline.orchestrator.mix_audio") as mixer,
                patch("reachreel.pipeline.orchestrator.render", side_effect=lambda **kw: kw["out"].write_bytes(b"new")),
            ):
                batch._produce(item, options, directory / "batch.json")
            mixer.assert_called_once()
            self.assertEqual(mixer.call_args.kwargs["settings"].loudness, -14)
            self.assertEqual(json.loads(path.read_bytes())["settings_snapshot"]["loudness"], -14)

    def test_partial_manifests_retain_scenes_video_across_writes(self) -> None:
        for initial, module, extra in (
            ({}, "reel.internal.update_settings", {"changes": {"loudness": -18}}),
            ({}, "reel.stage.check_video", {}),
            (None, "reel.job.import_artifacts", {"subtitles_path": str(self.workdir / "subtitles.srt")}),
            ({"video": {}, "settings_snapshot": {}}, "reel.internal.update_settings", {"changes": {"quality": "hd"}}),
        ):
            with self.subTest(module=module, initial=initial):
                if initial is None:
                    self.manifest.unlink(missing_ok=True)
                else:
                    self.manifest.write_text(json.dumps(initial), encoding="utf-8")
                expected = resolve_workdir_context(self.workdir)[1]
                self.runtime.call(module, {"workdir": str(self.workdir), **extra})
                self.assertEqual(resolve_workdir_context(self.workdir)[1], expected)
                self.assertEqual(json.loads(self.manifest.read_bytes())["video"]["path"], str(expected))

    def test_qa_interrupted_after_report_requires_resume(self) -> None:
        self.enterContext(patch("reachreel.core.config.Settings.environment_values", return_value={}))
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        self.assertEqual(workdir_status(self.workdir)["pending_stages"], [])
        old = json.loads(self.manifest.read_bytes())
        old["qa"] = {"pass": 0, "fail": 1, "warn": 0, "status": "fail", "strict": False, "exit_code": 1}
        self.manifest.write_text(json.dumps(old), encoding="utf-8")

        def passed(*args, **kwargs):
            return qa._finish(self.workdir, self.workdir / "final.mp4", [qa.Check("duration", "pass", "ok")], False)

        with patch.object(qa, "run_qa", side_effect=passed):
            with patch.object(qa, "attach_to_manifest", side_effect=OSError("disk full")), self.assertRaises(ModuleError):
                self.runtime.call("reel.stage.check_video", {"workdir": str(self.workdir)})
            status = workdir_status(self.workdir)
            self.assertTrue(status["qa"]["stale"])
            self.assertEqual(status["pending_stages"], ["qa"])
            resumed = self.runtime.call("reel.job.make", {"source": str(self.workdir)})
            self.assertEqual(resumed["stages_executed"], ["qa"])
            self.assertEqual(workdir_status(self.workdir)["pending_stages"], [])
        for raw in (b"{", b'{"summary":{"fail":"bad"}}', b'{"summary":{}}'):
            (self.workdir / "qa.json").write_bytes(raw)
            self.assertIn("qa", workdir_status(self.workdir)["pending_stages"])

    def test_invalid_report_or_contradictory_checks_cannot_complete_qa(self) -> None:
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        path = self.workdir / "qa.json"
        original = json.loads(path.read_bytes())
        for checks in (None, {}, 42, [], [None], [{"id": "stream", "status": "fail"}]):
            path.write_text(json.dumps({**original, "checks": checks}), encoding="utf-8")
            self.assertEqual(workdir_status(self.workdir)["pending_stages"], ["qa"])
        saved = json.loads(self.manifest.read_bytes())
        for invalid in ({"strict": 1}, {"exit_code": False}, {"exit_code": 1}, {"status": "fail"}):
            summary = {**original["summary"], **invalid}
            self.manifest.write_text(json.dumps({**saved, "qa": summary}), encoding="utf-8")
            path.write_text(json.dumps({**original, "summary": summary}), encoding="utf-8")
            self.assertEqual(workdir_status(self.workdir)["pending_stages"], ["qa"])

    def test_both_qa_paths_validate_before_writing(self) -> None:
        qa = self.workdir / "qa.json"
        original = qa.read_bytes()
        manifest = json.loads(self.manifest.read_bytes())
        for patch_data in (None, {"pending_settings_stages": None}, {"quality_flags": 42},
                           {"quality_flags": [None]}, {"artifact_inputs": []}):
            raw = b"{" if patch_data is None else json.dumps({**manifest, **patch_data}).encode()
            for module, inputs in (
                ("reel.stage.check_video", {"workdir": str(self.workdir)}),
                ("reel.job.make", {"source": str(self.workdir), "only": "check-video"}),
            ):
                with self.subTest(module=module, invalid=patch_data):
                    self.manifest.write_bytes(raw)
                    with self.assertRaises(ModuleError) as raised:
                        self.runtime.call(module, inputs)
                    self.assertEqual(raised.exception.code, "REEL_INVALID_ARGUMENT")
                    self.assertEqual(self.manifest.read_bytes(), raw)
                    self.assertEqual(qa.read_bytes(), original)

    def test_escaped_or_corrupt_manifest_cannot_be_overwritten(self) -> None:
        self.manifest.write_bytes(b"{")
        with self.assertRaises(ModuleError):
            self.update({"subtitle_size": 60})
        with self.assertRaises(ModuleError):
            self.runtime.call("reel.stage.check_video", {"workdir": str(self.workdir)})
        self.assertEqual(self.manifest.read_bytes(), b"{")
        outside = self.manifest.rename(self.root / "outside.json")
        self.manifest.symlink_to(outside)
        with self.assertRaises(ModuleError) as raised:
            self.update({"subtitle_size": 60})
        self.assertEqual(raised.exception.code, "REEL_PATH_ESCAPE")
        self.assertTrue(self.manifest.is_symlink())

    def test_settings_update_does_not_republish_legacy_credentials(self) -> None:
        manifest = json.loads(self.manifest.read_bytes())
        manifest.setdefault("settings_snapshot", {})["ollama_url"] = "http://demo:secret@localhost:11434/?key=secret"
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.update({"subtitle_size": 48})
        self.assertEqual(json.loads(self.manifest.read_bytes())["settings_snapshot"]["ollama_url"],
                         "http://localhost:11434/")

    def test_standalone_and_pipeline_qa_hold_one_lock_through_publication(self) -> None:
        def assert_locked(*args, **kwargs):
            fd = os.open(self.workdir, os.O_RDONLY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
            return QAReport(str(self.workdir), "final.mp4", [], {"pass": 1, "warn": 0, "fail": 0})

        pipeline = Pipeline(self.root / "clip.mp4", Settings(), workdir=self.workdir, create_dir=False)
        with (
            patch("reachreel.pipeline.qa.run_qa", side_effect=assert_locked) as run,
            patch("reachreel.pipeline.qa.attach_to_manifest", side_effect=assert_locked) as attach,
        ):
            result = self.runtime.call("reel.stage.check_video", {"workdir": str(self.workdir)})
            self.assertTrue(result["ok"])
            pipeline.run(only="qa", print_qa=False)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(attach.call_count, 2)
        self.assertTrue(self.update({"subtitle_size": 64})["ok"])


class StudioSettingsTest(unittest.TestCase):
    setUp = studio.StudioServerTest.setUp
    tearDown = studio.StudioServerTest.tearDown
    _req = studio.StudioServerTest._req

    def save(self, changes, status=200):
        code, _, raw = self._req("PUT", "/api/jobs/demo_job/settings", body=changes, token=self.token)
        self.assertEqual(code, status, raw)
        return json.loads(raw)

    def test_form_round_trip_and_revisions(self) -> None:
        path = self.workdir / "manifest.json"
        previous = json.loads(path.read_bytes())["artifact_inputs"]
        style = {
            "subtitle_size": 48, "subtitle_preset": "", "subtitle_render": "outline",
            "subtitle_margin_v": 0, "burn_subtitles": False,
        }
        self.assertEqual(self.save(style)["updated"], style)
        current = json.loads(path.read_bytes())["artifact_inputs"]
        self.assertIn("studio_settings_rev", current["render"])
        self.assertEqual(current["mix"], previous["mix"])
        mix = {"bgm_volume": 0, "bgm_duck_db": 0, "ambient_volume": 0, "loudness": -18}
        saved = self.save(mix)
        self.assertEqual(saved["updated"], mix)
        code, _, raw = self._req("GET", "/api/jobs/demo_job", token=self.token)
        self.assertEqual(code, 200)
        fresh = json.loads(raw)
        manifest = json.loads(path.read_bytes())
        for key, value in {**style, **mix}.items():
            self.assertEqual(saved["job"]["settings"][key], value)
            self.assertEqual(fresh["settings"][key], value)
            self.assertEqual(manifest["settings_snapshot"][key], value)
        self.assertEqual(manifest["artifact_inputs"]["render"], current["render"])
        self.assertIn("studio_settings_rev", manifest["artifact_inputs"]["mix"])
        self.assertIn("mix", fresh["status"]["pending_stages"])

    def test_explicit_studio_config_is_visible_and_rejects_conflicting_patch(self) -> None:
        self.save({"loudness": -18})
        config = self.work_root / "explicit.toml"
        config.write_text('loudness = -14\nquality = "medium"\n', encoding="utf-8")
        self.state.config_path = config
        code, _, raw = self._req("GET", "/api/jobs/demo_job", token=self.token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["settings"]["loudness"], -14)
        self.assertEqual(json.loads(raw)["settings"]["quality"], "balanced")
        saved = self.workdir / "manifest.json"
        before = saved.read_bytes()
        self.assertEqual(self.save({"loudness": -17, "bgm_volume": 0}, 400)["error"]["code"], "REEL_INVALID_ARGUMENT")
        self.assertEqual(saved.read_bytes(), before)
        self.assertEqual(self.save({"bgm_volume": 0})["job"]["settings"]["loudness"], -14)
        info = VideoInfo(**json.loads(before)["video"])
        with (
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=info),
            patch("reachreel.pipeline.orchestrator.mix_audio") as mixer,
        ):
            self.state.call_capability("reel.stage.mix", {"workdir": str(self.workdir), "bgm": False})
            self.assertEqual(mixer.call_args.kwargs["settings"].loudness, -14)

    def test_configured_fields_affect_pending_and_cannot_relabel_unmixed_audio(self) -> None:
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        path = self.workdir / "manifest.json"
        saved = json.loads(path.read_bytes())
        saved["settings_snapshot"]["loudness"] = -18
        path.write_text(json.dumps(saved), encoding="utf-8")
        cfg = self.work_root / "studio.toml"
        self.state.config_path = cfg
        for table in ("", "[tts]\n"):
            cfg.write_text(table + "loudness = -14\n", encoding="utf-8")
            detail = self.state.job_detail("demo_job", self.workdir)
            self.assertEqual(detail["configured_settings"], ["loudness"])
            self.assertEqual(detail["status"]["pending_stages"], ["mix", "render", "qa"])
            self.save({"loudness": -17}, 400)
        self.save({"subtitle_margin_v": 0})
        with (
            patch("reachreel.pipeline.orchestrator.probe_video", return_value=VideoInfo(**saved["video"])),
            patch("reachreel.pipeline.orchestrator.render", side_effect=lambda **kw: kw["out"].write_bytes(b"new")),
        ):
            self.state.call_capability("reel.stage.render", {"workdir": str(self.workdir)})
        self.assertEqual(json.loads(path.read_bytes())["settings_snapshot"]["loudness"], -18)
        self.assertIn("mix", self.state.job_detail("demo_job", self.workdir)["status"]["pending_stages"])

    def test_partial_manifest_source_preview_and_stale_qa_agree_with_detail(self) -> None:
        path = self.workdir / "manifest.json"
        saved = json.loads(path.read_bytes())
        video = saved.pop("video")
        saved.pop("qa")
        path.write_text(json.dumps(saved), encoding="utf-8")
        detail = self.state.job_detail("demo_job", self.workdir)
        self.assertTrue(detail["has_source"])
        code, _, body = self._req("GET", detail["source_url"], token=self.token)
        self.assertEqual((code, body), (200, Path(video["path"]).read_bytes()))
        self.assertTrue(detail["status"]["qa"]["stale"])
        self.assertIsNone(detail["qa"])
        (self.workdir / "qa.json").write_text('{"checks":42}', encoding="utf-8")
        self.assertIsNone(self.state.job_detail("demo_job", self.workdir)["qa"])

    def test_edit_invalidation_hides_prior_qa_and_marks_downstream_stale(self) -> None:
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        self.assertIsNotNone(self.state.job_detail("demo_job", self.workdir)["qa"])
        for changes in ({"loudness": -18}, {"subtitle_max_chars": 23}):
            job = self.save(changes)["job"]
            self.assertIn("qa", job["status"]["pending_stages"])
            self.assertTrue(job["status"]["qa"]["stale"])
            self.assertIsNone(job["qa"])
            self.assertIsNone(self.state.job_detail("demo_job", self.workdir)["qa"])

    def test_effective_qa_thresholds_drive_status_and_recheck_only_once(self) -> None:
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        cfg = self.work_root / "qa.toml"
        cfg.write_text("[qa]\nduration_fail_seconds = 0.125\n", encoding="utf-8")
        self.state.config_path = cfg
        check = qa.Check("duration_match", "pass", "ok")

        def publish(thresholds):
            report = qa._finish(self.workdir, self.workdir / "final.mp4", [check], False, thresholds)
            qa.attach_to_manifest(self.workdir, report)

        for expected, limit in ((["qa"], 2.0), ([], 0.125)):
            publish(qa.QAThresholds(duration_fail_seconds=limit))
            detail = self.state.job_detail("demo_job", self.workdir)
            self.assertEqual(detail["status"]["pending_stages"], expected)
            self.assertEqual(detail["qa"] is None, bool(expected))
            with patch.object(self.state.runner, "enqueue", return_value={"queued": bool(expected)}) as enqueue:
                code, _, _ = self._req("POST", "/api/jobs/demo_job/stages", token=self.token, body={"stages": "pending"})
                self.assertEqual(enqueue.call_args.args[2], expected)
                self.assertEqual(code, 202 if expected else 200)

    def test_stage_request_rejects_non_boolean_qa_options(self) -> None:
        with patch.object(self.state.runner, "enqueue", return_value={"queued": False}) as enqueue:
            for key in ("no_qa", "qa_strict"):
                for invalid in ("false", "true", 1, 0, None, []):
                    code, _, _ = self._req("POST", "/api/jobs/demo_job/stages", token=self.token,
                                           body={"stages": "pending", key: invalid})
                    self.assertEqual(code, 400)
            enqueue.assert_not_called()

    def test_http_pending_rechecks_failed_and_strict_warning_reports(self) -> None:
        (self.workdir / "profile.json").write_text('{"status":"unavailable"}', encoding="utf-8")
        for status, strict, skip, expected in (
            ("warn", True, False, ["qa"]), ("warn", False, False, []),
            ("fail", False, False, ["qa"]), ("fail", True, True, []),
        ):
            report = qa._finish(self.workdir, self.workdir / "final.mp4", [qa.Check("audio", status, "test")], False)
            qa.attach_to_manifest(self.workdir, report)
            with patch.object(self.state.runner, "enqueue", return_value={"queued": bool(expected)}) as enqueue:
                code, _, _ = self._req("POST", "/api/jobs/demo_job/stages", token=self.token,
                                       body={"stages": "pending", "qa_strict": strict, "no_qa": skip})
            self.assertEqual(enqueue.call_args.args[2], expected)
            self.assertEqual(code, 202 if expected else 200)

    def test_removed_studio_config_returns_a_structured_error(self) -> None:
        self.state.config_path = self.work_root / "removed.toml"
        code, _, raw = self._req("GET", "/api/jobs/demo_job", token=self.token)
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "REEL_CONFIG_MISSING")

    def test_conditional_patch_compares_only_edited_fields_under_lock(self) -> None:
        self.save({"loudness": -14, "bgm_volume": 0.2})
        self.save({"loudness": -18})
        self.save({"bgm_volume": 0.11, "_expected": {"bgm_volume": 0.2}})
        before = (self.workdir / "manifest.json").read_bytes()
        self.save({"loudness": -16, "_expected": {"loudness": -14}}, 400)
        self.assertEqual((self.workdir / "manifest.json").read_bytes(), before)

    def test_alias_and_http_field_filtering(self) -> None:
        self.assertEqual(self.save({"target_lufs": -18, "unknown": 7})["updated"], {"loudness": -18})
        path = self.workdir / "manifest.json"
        before = path.read_bytes()
        self.assertNotIn("target_lufs", json.loads(before)["settings_snapshot"])
        for changes in (
            {"loudness": -17, "quality": "typo"}, {"target_lufs": -18, "loudness": -17}, {"unknown": 7},
            {"loudness": -18, "burn_subtitles": "false"}, {"ambient_volume": None},
        ):
            self.save(changes, 400)
            self.assertEqual(path.read_bytes(), before)

    def test_cross_process_contention_returns_busy_without_publishing(self) -> None:
        ctx = multiprocessing.get_context("spawn")
        ready, release = ctx.Event(), ctx.Event()
        proc = ctx.Process(target=_hold_lock, args=(self.workdir, ready, release))
        paths = [self.workdir / name for name in ("manifest.json", "qa.json")]
        before = [path.read_bytes() for path in paths]
        proc.start()
        try:
            self.assertTrue(ready.wait(10))
            self.assertEqual(self.save({"subtitle_size": 62}, 409)["error"]["code"], "REEL_WORKDIR_BUSY")
            with self.assertRaises(ModuleError) as raised:
                self.state.call_capability("reel.stage.check_video", {"workdir": str(self.workdir)})
            self.assertEqual(raised.exception.code, "REEL_WORKDIR_BUSY")
            self.assertEqual([path.read_bytes() for path in paths], before)
        finally:
            release.set()
            proc.join(timeout=5)
        self.assertEqual(proc.exitcode, 0)
        self.assertTrue(self.save({"subtitle_size": 62})["ok"])
