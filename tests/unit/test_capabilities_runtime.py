"""Unit tests for the apcore 0.35 capability runtime and diagnostics plugin."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apcore_kit.cli import build_module_command
from apcore_kit.core import ModuleError
from click.testing import CliRunner

from reachreel.capabilities import FeatureHost, create_runtime
from reachreel.capabilities.features.diagnostics import plugin as diagnostics_plugin
from reachreel.i18n import set_language
from reachreel.pipeline.context import ContextError, job_video
from reachreel.pipeline.diagnostics import workdir_status


class _DuplicatePlugin:
    id = "reachreel.diagnostics"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        pass


class CapabilitiesRuntimeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = create_runtime()

    def tearDown(self) -> None:
        set_language("en")
        self.runtime.close()

    def test_runtime_uses_zero_timeouts(self) -> None:
        from reachreel.capabilities.errors import REEL_ERROR_SPECS

        settings = self.runtime.executor._settings
        self.assertEqual(settings.default_timeout_ms, 0)
        self.assertEqual(settings.global_timeout_ms, 0)
        self.assertIn("reachreel.diagnostics", self.runtime.loaded_plugins)
        registered = self.runtime.error_codes.all_codes
        for code, *_ in REEL_ERROR_SPECS:
            self.assertIn(code, registered)

    def test_duplicate_plugin_id_rejected(self) -> None:
        with self.assertRaises(ValueError):
            create_runtime(plugins=(diagnostics_plugin, _DuplicatePlugin()))

    def test_status_capability_matches_direct_service_and_rejects_extra_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job dir"
            workdir.mkdir()
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"")
            (workdir / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "video": {"path": str(video)}}),
                encoding="utf-8",
            )
            direct = workdir_status(workdir)
            via_runtime = self.runtime.call("reel.job.status", {"workdir": str(workdir)})
            self.assertEqual(via_runtime["workdir"], direct["workdir"])
            self.assertEqual(via_runtime["complete"], direct["complete"])
            self.assertEqual(via_runtime["stages"], direct["stages"])

            with self.assertRaises(ModuleError):
                self.runtime.call(
                    "reel.job.status",
                    {"workdir": str(workdir), "unexpected": True},
                )

    def test_status_missing_workdir_is_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            with self.assertRaises(ModuleError) as ctx:
                self.runtime.call("reel.job.status", {"workdir": str(missing)})
            self.assertEqual(ctx.exception.code, "REEL_WORKDIR_NOT_FOUND")
            self.assertFalse(missing.exists())

    def test_status_rejects_metadata_symlinks_outside_the_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job"
            workdir.mkdir()
            outside = Path(tmp) / "metadata.json"
            outside.write_text("{}", encoding="utf-8")
            for name in ("manifest.json", "scenes.json", "profile.json", "script.json",
                         "timeline.json", "qa.json", "cuts.json"):
                with self.subTest(name=name):
                    link = workdir / name
                    link.symlink_to(outside)
                    try:
                        with self.assertRaises(ModuleError) as ctx:
                            self.runtime.call("reel.job.status", {"workdir": str(workdir)})
                        self.assertEqual(ctx.exception.code, "REEL_PATH_ESCAPE")
                        if name == "scenes.json":
                            with self.assertRaises(ContextError) as error:
                                job_video(workdir, {}, {"video": {"path": "clip.mp4"}})
                            self.assertEqual(error.exception.code, "REEL_PATH_ESCAPE")
                    finally:
                        link.unlink()
            outside.rename(workdir / "metadata.json")
            (workdir / "scenes.json").symlink_to("metadata.json")
            result = self.runtime.call("reel.job.status", {"workdir": str(workdir)})
            self.assertFalse(result["complete"])

    def test_doctor_capability_returns_report_with_paths(self) -> None:
        fake_report = {
            "ok": True,
            "checks": [
                {
                    "id": "python",
                    "label": "Python",
                    "value": "3.12",
                    "ok": True,
                    "required": True,
                    "status": "ok",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text("", encoding="utf-8")
            with patch("reachreel.pipeline.diagnostics.doctor_report", return_value=fake_report):
                result = self.runtime.call("reel.diagnostics.doctor", {"config_path": str(cfg)})
        self.assertTrue(result["ok"])
        self.assertIn("checks", result)
        self.assertIn("paths", result)
        self.assertIn("data_root", result["paths"])

    def test_status_projects_to_click_command_with_space_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "job with space"
            workdir.mkdir()
            desc = self.runtime.registry.get_definition("reel.job.status")
            assert desc is not None
            captured: list[dict] = []
            cmd = build_module_command(
                desc,
                self.runtime.executor,
                host_config=False,
                print_result=False,
                on_result=lambda result, _mid: captured.append(result),
            )
            runner = CliRunner()
            res = runner.invoke(cmd, [str(workdir)])
            self.assertEqual(res.exit_code, 0, msg=res.output)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["workdir"], str(workdir.resolve()))


if __name__ == "__main__":
    unittest.main()
