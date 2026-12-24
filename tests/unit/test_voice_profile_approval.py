"""Exercise the Core approval gate and Kit's actual generated delete command."""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import click
from apcore_kit.core import ApprovalRequest, ApprovalResult, Context, ModuleAnnotations, ModuleError
from click.testing import CliRunner

from reachreel.capabilities import create_runtime
from reachreel.cli.approval import ReachReelApprovalHandler
from reachreel.cli.root import build_cli
from reachreel.i18n import current_language, set_language, t
from reachreel.pipeline import voice_profiles
from reachreel.pipeline.voice_profiles import delete_profile


class VoiceProfileApprovalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(set_language, current_language())
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = root / "voices" / "sample"
        self.profile.mkdir(parents=True)
        self.config = root / "config.toml"
        self.config.write_text(f'data_root = "{root}"\n', encoding="utf-8")
        self.cli, runtime = build_cli()
        self.addCleanup(runtime.close)
        self.runner = CliRunner()
        self.args = ["--ui-language", "en", "voice-profile", "delete", "--config-path", str(self.config), "sample"]

    def test_missing_default_voice_does_not_block_library_management(self) -> None:
        with self.config.open("a", encoding="utf-8") as config:
            config.write('voice_profile = "missing"\n')
        result = self.runner.invoke(self.cli, ["voice-profile", "list", "--config-path", str(self.config)])
        self.assertEqual(result.exit_code, 0, result.output)
        with patch.dict(os.environ, {"REACHREEL_VOICE_PROFILE": "missing-env"}):
            result = self.runner.invoke(self.cli, [*self.args, "--yes"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertFalse(self.profile.exists())

    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_consent_cannot_follow_a_changed_data_root_or_replaced_directory(self, _terminal) -> None:
        other = self.config.parent / "other"
        replacement = other / "voices" / "sample"
        replacement.mkdir(parents=True)
        for action in ("replace", "redirect"):
            def change_target(prompt, action=action, **kwargs):
                if action == "replace":
                    self.profile.rename(self.profile.with_name("original"))
                    self.profile.mkdir()
                else:
                    self.config.write_text(f'data_root = "{other}"\n', encoding="utf-8")
                return True

            with self.subTest(action=action), patch("click.confirm", side_effect=change_target) as confirm:
                result = self.runner.invoke(self.cli, self.args)
                confirm.assert_called_once()
                self.assertNotEqual(result.exit_code, 0, result.output)
                self.assertTrue(self.profile.is_dir())
                self.assertTrue(replacement.is_dir())
                self.assertIn(str(self.profile.resolve()), confirm.call_args.args[0])

    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_swap_after_final_confirmation_check_preserves_both_directories(self, _terminal) -> None:
        original = self.profile.with_name("original")
        (self.profile / "profile.json").write_bytes(b"original")
        identify = voice_profiles.deletion_target
        calls = []

        def swap(*args, **kwargs):
            target = identify(*args, **kwargs)
            calls.append(target)
            if len(calls) == 2:
                self.profile.rename(original)
                self.profile.mkdir()
                (self.profile / "profile.json").write_bytes(b"replacement")
            return target

        with patch.object(voice_profiles, "deletion_target", side_effect=swap):
            result = self.runner.invoke(self.cli, self.args, input="y\n")
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(result.exit_code, 0, result.output)
        self.assertEqual((original / "profile.json").read_bytes(), b"original")
        self.assertEqual((self.profile / "profile.json").read_bytes(), b"replacement")
        self.assertEqual(set(self.profile.parent.iterdir()), {original, self.profile})

    def test_replacement_is_retained_if_a_new_profile_occupies_the_original_path(self) -> None:
        root = self.config.parent
        original = self.profile.with_name("original")
        rename = os.rename

        def replace_on_move(src, dst, **kwargs):
            rename(self.profile, original)
            self.profile.mkdir()
            (self.profile / "reference.wav").write_bytes(b"replacement")
            rename(src, dst, **kwargs)
            self.profile.mkdir()
            (self.profile / "reference.wav").write_bytes(b"new")

        with patch.object(os, "rename", side_effect=replace_on_move), self.assertRaises(ValueError) as error:
            delete_profile("sample", root)
        isolated, = self.profile.parent.glob(".delete-*/profile")
        self.assertIn(str(isolated.resolve()), str(error.exception))
        self.assertEqual((isolated / "reference.wav").read_bytes(), b"replacement")
        self.assertEqual((self.profile / "reference.wav").read_bytes(), b"new")
        self.assertTrue(original.is_dir())

    def test_interrupted_profile_removal_restores_remaining_files(self) -> None:
        (self.profile / "reference.wav").write_bytes(b"reference")
        with patch.object(voice_profiles.shutil, "rmtree", side_effect=PermissionError("busy")):
            result = self.runner.invoke(self.cli, [*self.args, "--yes"])
        self.assertNotEqual(result.exit_code, 0, result.output)
        self.assertEqual((self.profile / "reference.wav").read_bytes(), b"reference")
        self.assertEqual(list(self.profile.parent.iterdir()), [self.profile])

    def test_profile_mutations_respect_the_same_directory_lock(self) -> None:
        root = self.config.parent
        fd = os.open(self.profile.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError):
                delete_profile("sample", root)
            for create in (voice_profiles.create_profile_from_audio, voice_profiles.create_profile_from_design):
                with self.assertRaises(ValueError):
                    create("sample", "placeholder", data_root=root)
            self.assertTrue(self.profile.is_dir())
        finally:
            os.close(fd)
        self.assertTrue(delete_profile("sample", root))

    def test_trace_interrupt_preserves_the_committed_deletion_verdict(self) -> None:
        from click.testing import _NamedTextIOWrapper

        original = click.echo

        def interrupt(*args, **kwargs):
            if args and "Pipeline Trace" in str(args[0]):
                raise KeyboardInterrupt
            return original(*args, **kwargs)

        with (
            patch.object(_NamedTextIOWrapper, "isatty", return_value=True),
            patch("click.echo", side_effect=interrupt),
            self.assertLogs("reachreel.execution", "DEBUG") as logs,
        ):
            result = self.runner.invoke(self.cli, [*self.args, "--yes", "--trace"])
        self.assertEqual(result.exit_code, 130, result.output)
        self.assertFalse(self.profile.exists())
        self.assertEqual(len(logs.records), 1)
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual((record["exit_code"], record["verdict"]), (130, "ok"))
        self.assertEqual(record["business_exit_code"], 0)
        self.assertIs(record["output_failed"], True)

    def test_direct_runtime_requires_explicit_approval(self) -> None:
        runtime = create_runtime()
        self.addCleanup(runtime.close)
        with self.assertRaises(ModuleError) as caught:
            runtime.call("reel.voice_profile.delete", {"config_path": str(self.config), "name": "sample"})
        self.assertEqual(caught.exception.code, "APPROVAL_DENIED")
        self.assertTrue(self.profile.is_dir())

    def test_no_ambient_consent_or_inherited_default(self) -> None:
        result = self.runner.invoke(
            self.cli, [*self.args, "--format", "json"],
            env={"APCORE_CLI_AUTO_APPROVE": "1"},
            default_map={"voice-profile": {"delete": {"yes": True}}},
        )
        self.assertEqual(result.exit_code, 46, result.output)
        self.assertEqual(json.loads(result.stderr)["code"], "APPROVAL_DENIED")
        self.assertEqual(result.stdout, "")
        self.assertTrue(self.profile.is_dir())

    def test_nested_commands_keep_host_errors_and_exit_codes(self) -> None:
        with self.assertLogs("reachreel.execution", "DEBUG") as logs:
            denied = self.runner.invoke(self.cli, [*self.args, "--format", "json"])
            missing = self.runner.invoke(self.cli, [
                "voice-profile", "show", "missing", "--config-path", str(self.config), "--format", "json",
            ])
        self.assertEqual(denied.exit_code, 46)
        self.assertEqual(missing.exit_code, 2, missing.output)
        self.assertEqual([json.loads(r.getMessage())["error_code"] for r in logs.records],
                         ["APPROVAL_DENIED", "REEL_VOICE_PROFILE_NOT_FOUND"])
        self.assertTrue(self.profile.is_dir())

    def test_nested_commands_have_the_same_cli_boundaries(self) -> None:
        help_text = self.runner.invoke(self.cli, ["voice-profile", "delete", "--help"]).stdout
        self.assertNotIn("--all-options", help_text)
        self.assertIn("--approval-timeout", help_text)
        for option in ("--sandbox", "--approval-token=token"):
            result = self.runner.invoke(self.cli, [*self.args, option])
            self.assertEqual(result.exit_code, 2, result.output)
        self.assertTrue(self.profile.is_dir())

    def test_command_consent_does_not_transfer_to_delegated_or_unrelated_requests(self) -> None:
        handler = ReachReelApprovalHandler()
        module_id = "reel.voice_profile.delete"
        root = click.Context(self.cli)
        group = click.Context(click.Group("voice-profile"), parent=root)
        command = click.Context(click.Command("delete"), parent=group)
        command.params["yes"] = True
        command.set_parameter_source("yes", click.core.ParameterSource.COMMANDLINE)

        def decision(caller=None, name="sample", nested=False):
            context = Context.create()
            if nested:
                context = context.child("reel.other")
            request = ApprovalRequest(
                module_id=module_id,
                arguments={"name": name},
                context=context.child(module_id),
                annotations=ModuleAnnotations(destructive=True, requires_approval=True),
                caller_id=caller,
            )
            return asyncio.run(handler.request_approval(request)).status

        self.assertEqual(decision(), "rejected")
        with command:
            self.assertEqual(decision(), "approved")
            self.assertEqual(decision(caller="reel.other"), "rejected")
            self.assertEqual(decision(nested=True), "rejected")
            self.assertEqual(decision(name="../other"), "rejected")
            command.command.name = "create"
            self.assertEqual(decision(), "rejected")

    def test_redirecting_only_one_output_disables_the_tty_prompt(self) -> None:
        for redirect in ("stdout", "stderr"):
            with self.subTest(redirect=redirect):
                master, slave = pty.openpty()
                try:
                    result = subprocess.run(
                        [sys.executable, "-m", "reachreel", *self.args], check=False, stdin=slave,
                        stdout=slave if redirect == "stderr" else subprocess.PIPE,
                        stderr=slave if redirect == "stdout" else subprocess.PIPE,
                        timeout=5, encoding="utf-8", errors="replace",
                    )
                    self.assertEqual(result.returncode, 46)
                    self.assertNotIn("[y/N]", getattr(result, redirect))
                    self.assertTrue(self.profile.is_dir())
                finally:
                    os.close(slave)
                    os.close(master)

    def test_noninteractive_input_is_never_a_yes(self) -> None:
        with patch("click.confirm") as confirm:
            result = self.runner.invoke(self.cli, self.args, input="yes\n")
            self.assertEqual(result.exit_code, 46, result.output)
            confirm.assert_not_called()
        self.assertTrue(self.profile.is_dir())

    def test_preflight_preserves_profile_and_explicit_yes_deletes_once(self) -> None:
        args = [*self.args, "--format", "json"]
        preview = self.runner.invoke(self.cli, [*args, "--dry-run", "-y"])
        self.assertEqual(preview.exit_code, 0, preview.output)
        self.assertTrue(json.loads(preview.stdout)["requires_approval"])
        self.assertTrue(self.profile.is_dir())
        result = self.runner.invoke(self.cli, [*args, "--yes"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(json.loads(result.stdout)["deleted"])
        self.assertFalse(self.profile.exists())

    def test_approval_cannot_delete_a_different_profile_via_symlink(self) -> None:
        alias = self.profile.parent / "alias"
        alias.symlink_to(self.profile, target_is_directory=True)
        with self.assertRaises(ValueError):
            delete_profile("alias", self.profile.parent.parent)
        self.assertTrue(self.profile.is_dir())

    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_prompt_is_on_stderr_and_defaults_to_no(self, _terminal) -> None:
        for answer in ("\n", "n\n", ""):
            with self.subTest(answer=answer):
                result = self.runner.invoke(self.cli, self.args, input=answer)
                self.assertEqual(result.exit_code, 46, result.output)
                self.assertIn("sample", result.stderr)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertTrue(self.profile.is_dir())
        result = self.runner.invoke(self.cli, self.args, input="y\n")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("[y/N]", result.stderr)
        self.assertEqual(result.stdout.strip(), t("voice_profile.deleted", name="sample"))
        self.assertFalse(self.profile.exists())

    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_never_prompt_for_machine_formats_or_json_stdin(self, _terminal) -> None:
        with patch("click.confirm") as confirm:
            for options in (["--format", "json"], ["--fields", "name"], ["--input", "-"], ["--stream"], ["--strict-stream"]):
                with self.subTest(options=options):
                    result = self.runner.invoke(self.cli, [*self.args, *options], input="{}")
                    self.assertEqual(result.exit_code, 46, result.output)
            confirm.assert_not_called()
        self.assertTrue(self.profile.is_dir())

    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_prompt_deadline_precedence_and_bounds(self, _terminal) -> None:
        with patch.dict(os.environ, {"APCORE_CLI_APPROVAL_TIMEOUT": "30"}):
            cli, runtime = build_cli()
        self.addCleanup(runtime.close)
        with patch("reachreel.cli.approval._confirm_delete", return_value=ApprovalResult("rejected")) as prompt:
            for value, expected in ((None, 30), ("12", 12), ("0", 1), ("3601", 3600)):
                options = [] if value is None else ["--approval-timeout", value]
                result = self.runner.invoke(cli, [*self.args, *options])
                self.assertEqual(result.exit_code, 46, result.output)
                prompt.assert_called_once_with(str(self.profile.resolve()), expected)
                prompt.reset_mock()
        self.assertTrue(self.profile.is_dir())

    @unittest.skipUnless(hasattr(signal, "SIGALRM"), "POSIX timer required")
    @patch("reachreel.cli.approval._interactive_terminal", return_value=True)
    def test_timeout_restores_signal_handler_and_timer(self, _terminal) -> None:
        original = signal.getsignal(signal.SIGALRM)

        def expire(*args, **kwargs):
            self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 0)
            self.assertLessEqual(signal.getitimer(signal.ITIMER_REAL)[0], 2)
            signal.raise_signal(signal.SIGALRM)

        with patch("click.confirm", side_effect=expire):
            result = self.runner.invoke(self.cli, [*self.args, "--approval-timeout", "2"])
        self.assertEqual(result.exit_code, 46, result.output)
        self.assertIn("APPROVAL_TIMEOUT", result.stderr)
        self.assertEqual(signal.getsignal(signal.SIGALRM), original)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        self.assertTrue(self.profile.is_dir())
