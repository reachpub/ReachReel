"""Test batch planning through the public CLI without running models."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reachreel.cli.root import main
from reachreel.pipeline.batch_review import write_batch_html


class BatchPlanningTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "footage"
        self.source.mkdir()
        self.output = self.source / "generated"

    def test_batch_html_uses_local_escaped_media_and_escapes_model_text(self) -> None:
        batch = self.root / "batch"
        job = batch / "jobs" / "first"
        job.mkdir(parents=True)
        movie = job / "街 角#.mp4"
        movie.touch()
        frames = job / "frames"
        frames.mkdir()
        (frames / "scene_0001_01.jpg").touch()
        outside = self.root / "outside.mp4"
        outside.touch()
        linked = job / "outside.mp4"
        linked.symlink_to(outside)
        path = batch / "batch.html"
        write_batch_html(path, {
            "source_root": str(self.source),
            "counts": {"pending": 0, "complete": 1, "reused": 0, "failed": 1},
            "items": [
                {"relative_path": "<script>untrusted</script>", "status": "complete", "workdir": str(job),
                 "output": str(movie), "editorial": {"editing_approach": "urban_observation", "reason": "<model>"}},
                {"relative_path": "outside.mp4", "status": "failed", "workdir": str(job), "output": str(linked)},
            ],
        })
        page = path.read_text(encoding="utf-8")
        self.assertIn('src="jobs/first/%E8%A1%97%20%E8%A7%92%23.mp4"', page)
        self.assertIn('poster="jobs/first/frames/scene_0001_01.jpg"', page)
        self.assertIn("&lt;script&gt;untrusted&lt;/script&gt;", page)
        self.assertIn("&lt;model&gt;", page)
        self.assertEqual(page.count("<video "), 1)

    def test_run_resolves_gender_and_delivery_without_loading_models(self) -> None:
        for gender, style, expected in (
            ("male", "conversational", "zm_yunxi"),
            ("female", "calm", "zf_xiaoyi"),
        ):
            with self.subTest(gender=gender), redirect_stdout(io.StringIO()) as stdout:
                code = main(["batch-plan", str(self.source), "--workspace", str(self.output),
                             "--content-language", "zh", "--voice-engine", "kokoro",
                             "--voice-gender", gender, "--voice-style", style, "--format", "json"])
            self.assertEqual(code, 0, stdout.getvalue())
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["voiceover"], {
                "engine": "kokoro", "voice": expected, "gender": gender, "style": style,
            })
            self.assertTrue(payload["dry_run"])
            self.assertIn("scan", payload["actions"])
            self.assertIn("pick", payload["actions"])
        self.assertFalse(self.output.exists())

    def test_folder_preview_excludes_its_output_and_escaping_symlinks(self) -> None:
        for name in ("a/take.mp4", "b/take.mp4", "generated/old.mp4", "notes.txt"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")
        external = self.root / "external.mp4"
        external.write_bytes(b"outside")
        (self.source / "escape.mp4").symlink_to(external)

        with redirect_stdout(io.StringIO()) as stdout:
            result = main(["plan", str(self.source), "--workspace", str(self.output), "--format", "json"])

        self.assertEqual(result, 0, stdout.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertTrue(report["dry_run"])
        self.assertEqual([row["relative_path"] for row in report["items"]], ["a/take.mp4", "b/take.mp4"])
        self.assertEqual(len({Path(row["workdir"]) for row in report["items"]}), 2)
        self.assertFalse(Path(report["batch_dir"]).exists())
        self.assertFalse(Path(report["batch_html"]).exists())

    def test_saved_selection_rejects_an_entry_that_escapes_the_source_root(self) -> None:
        selection = self.root / "catalog" / "selections" / "shortlist.json"
        selection.parent.mkdir(parents=True)
        (self.root / "catalog" / "catalog.json").write_text(
            json.dumps({"schema_version": 1, "source_dir": str(self.source), "items": []}),
            encoding="utf-8",
        )
        selection.write_text(json.dumps({
            "schema_version": 1,
            "name": "shortlist",
            "created_at": "example",
            "source_dir": str(self.source),
            "filters": {},
            "items": [{
                "relative_path": "../external.mp4",
                "video_key": "a123",
                "title": "External",
                "selection_reason": "Example",
            }],
        }), encoding="utf-8")

        from contextlib import redirect_stderr

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            result = main(["make", str(selection), "--workspace", str(self.output), "--format", "json"])

        self.assertNotEqual(result, 0)
        combined = (out_buf.getvalue() + "\n" + err_buf.getvalue()).lower()
        self.assertTrue(
            "escape" in combined or "outside" in combined or "external.mp4" in combined or "path" in combined,
            f"Expected path-escape rejection message, got: {combined!r}",
        )
        self.assertFalse(self.output.exists())

    def test_user_config_lives_outside_the_code_checkout(self) -> None:
        install = self.root / "ReachReel"
        module = install / "src/reachreel/cli/main.py"
        module.parent.mkdir(parents=True)
        (install / "install.sh").touch()
        # A config beside the checkout is ignored: only the platform config counts.
        (install / "config.toml").write_text('workspace = "checkout"\n', encoding="utf-8")
        (self.source / "video.mp4").write_bytes(b"example source")
        user_config = self.root / "platform" / "config.toml"
        user_config.parent.mkdir()
        user_config.write_text(
            f'data_root = "{self.root / "media"}"\nworkspace = "finished"\n', encoding="utf-8"
        )

        with (
            chdir(self.root),
            patch("reachreel.pipeline.context.default_config_path", return_value=user_config),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            result = main(["plan", str(self.source), "--format", "json"])

        self.assertEqual(result, 0, stdout.getvalue())
        report = json.loads(stdout.getvalue())
        # Relative paths in the config resolve against data_root, not the checkout.
        self.assertEqual(Path(report["batch_dir"]).parent, self.root / "media" / "finished" / "batches")
        self.assertFalse((install / "checkout").exists())

        explicit = self.root / "explicit.toml"
        explicit.write_text(f'data_root = "{self.root}"\nworkspace = "other"\n', encoding="utf-8")
        with (
            chdir(self.root),
            patch("reachreel.pipeline.context.default_config_path", return_value=user_config),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            result = main(["plan", str(self.source), "--config-path", str(explicit), "--format", "json"])

        self.assertEqual(result, 0, stdout.getvalue())
        self.assertEqual(Path(json.loads(stdout.getvalue())["batch_dir"]).parent,
                         self.root / "other" / "batches")

    def test_run_rejects_catalog_symlink_escaping_workspace(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        self.output.mkdir()
        (self.output / "catalogs").symlink_to(outside)

        with redirect_stdout(io.StringIO()):
            code = main(["run", str(self.source), "--workspace", str(self.output), "--basic", "--format", "json"])

        self.assertNotEqual(code, 0)
        self.assertEqual(list(outside.iterdir()), [])

    def test_make_rejects_single_job_options_for_batch_folder(self) -> None:
        with redirect_stdout(io.StringIO()):
            code = main(["make", str(self.source), "--workspace", str(self.output), "--only", "qa", "--format", "json"])
        self.assertEqual(code, 2)
        self.assertFalse(self.output.exists())

    def test_parse_join_clip_spec_handles_ranges_and_plain_paths(self) -> None:
        from reachreel.pipeline.production_service import parse_join_clip_spec

        self.assertEqual(parse_join_clip_spec("a.mp4"), ["a.mp4"])
        self.assertEqual(parse_join_clip_spec("a.mp4:0-5"), ["a.mp4", "0", "5"])
        self.assertEqual(parse_join_clip_spec("sub/a.mp4:0:02-0:08"), ["sub/a.mp4", "0:02", "0:08"])
        self.assertEqual(parse_join_clip_spec("a.mp4 1.5 4.0"), ["a.mp4", "1.5", "4.0"])
