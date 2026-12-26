"""Automated conformance tests for all built-in ReachReel feature plugins."""
from __future__ import annotations

import re
import sys
import unittest

from apcore_kit.core import ModuleAnnotations

from reachreel.capabilities import create_runtime
from reachreel.capabilities.plugins import BUILTIN_PLUGINS

_MODULE_ID_RE = re.compile(r"^reel\.(?:internal|[a-z][a-z0-9_]*)\.[a-z][a-z0-9_]*$")
_RESERVED_CLI_PROPS = frozenset(
    {
        "format",
        "yes",
        "dry_run",
        "input",
        "fields",
        "trace",
        "stream",
        "sandbox",
        "strategy",
        "all_options",
        "large_input",
        "max_input_bytes",
        "max-input-bytes",
        "approval_timeout",
        "approval_token",
    }
)
_HEAVY_MODULES = ("mlx_audio", "mlx_whisper", "cv2", "misaki")


class PluginConformanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = create_runtime(include_internal=True)

    def tearDown(self) -> None:
        self.runtime.close()

    def test_builtin_plugin_ids_are_unique(self) -> None:
        ids = [plugin.id for plugin in BUILTIN_PLUGINS]
        self.assertTrue(ids, "BUILTIN_PLUGINS must not be empty")
        self.assertEqual(len(ids), len(set(ids)))

    def test_registered_modules_follow_naming_and_metadata_contracts(self) -> None:
        seen_cli_entries: set[tuple[str, str]] = set()
        module_ids = self.runtime.registry.list()
        self.assertTrue(module_ids)

        for module_id in module_ids:
            with self.subTest(module_id=module_id):
                self.assertRegex(module_id, _MODULE_ID_RE)
                desc = self.runtime.registry.get_definition(module_id)
                self.assertIsNotNone(desc)
                assert desc is not None
                self.assertTrue((desc.description or "").strip(), f"{module_id}: empty description")
                self.assertIsInstance(desc.annotations, ModuleAnnotations)
                self.assertTrue(
                    any(tag.startswith("plugin:") for tag in (desc.tags or ())),
                    f"{module_id}: missing plugin:<name> tag",
                )
                self.assertTrue(desc.examples, f"{module_id}: missing ModuleExample")

                cli_meta = ((desc.metadata or {}).get("display") or {}).get("cli") or {}
                alias = cli_meta.get("alias")
                if not module_id.startswith("reel.internal."):
                    self.assertTrue(alias, f"{module_id}: missing display.cli.alias")
                    key = (cli_meta.get("group") or "", alias)
                    self.assertNotIn(key, seen_cli_entries, f"Duplicate CLI entry {key}")
                    seen_cli_entries.add(key)

    def test_input_schemas_reject_extras_and_avoid_kit_traps(self) -> None:
        for module_id in self.runtime.registry.list():
            desc = self.runtime.registry.get_definition(module_id)
            assert desc is not None
            schema = desc.input_schema
            if not isinstance(schema, dict) and hasattr(schema, "model_json_schema"):
                schema = schema.model_json_schema()
            self.assertIsInstance(schema, dict)
            with self.subTest(module_id=module_id):
                self.assertIs(
                    schema.get("additionalProperties"),
                    False,
                    f"{module_id}: input schema must set extra='forbid'",
                )
                for prop_name in (schema.get("properties") or {}):
                    self.assertNotIn(
                        prop_name,
                        _RESERVED_CLI_PROPS,
                        f"{module_id}: property {prop_name!r} collides with apcore_kit.cli reserved name",
                    )
                    self.assertFalse(
                        prop_name.endswith("_file"),
                        f"{module_id}: property {prop_name!r} must not end with '_file'",
                    )

    def test_create_runtime_does_not_import_heavy_ml_modules(self) -> None:
        import json
        import subprocess

        probe = (
            "import json, sys; "
            "from reachreel.capabilities import create_runtime; "
            "rt = create_runtime(include_internal=True); "
            "loaded = sorted(sys.modules); "
            "rt.close(); "
            "print(json.dumps(loaded))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            check=True,
        )
        loaded = json.loads(proc.stdout)
        for mod in _HEAVY_MODULES:
            self.assertFalse(
                any(name == mod or name.startswith(f"{mod}.") for name in loaded),
                f"create_runtime() lazily violated cold-start purity by importing {mod}",
            )

    def test_all_emitted_error_codes_are_registered(self) -> None:
        from pathlib import Path

        from reachreel.capabilities.errors import REEL_ERROR_SPECS

        registered = {code for code, *_ in REEL_ERROR_SPECS}
        pattern = re.compile(r'["\'](REEL_[A-Z0-9_]+)["\']')
        src_root = Path(__file__).resolve().parents[2] / "src" / "reachreel"
        emitted: set[str] = set()
        for path in src_root.rglob("*.py"):
            if path.name == "errors.py":
                continue
            emitted.update(pattern.findall(path.read_text(encoding="utf-8")))
        missing = sorted(emitted - registered)
        self.assertEqual(missing, [], f"Unregistered REEL_* error codes found: {missing}")


if __name__ == "__main__":
    unittest.main()
