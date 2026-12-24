"""Cross-host contracts for invocation scopes, diagnostics and business outcomes."""
from __future__ import annotations

import contextlib
import io
import json
import logging
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from apcore_kit.core import Context, ModuleError
from click.testing import CliRunner

from reachreel.capabilities import create_runtime
from reachreel.capabilities.features.diagnostics.modules import StatusModule
from reachreel.capabilities.outcomes import (
    ExecutionObserver,
    current_call,
    execution_run,
    result_exit_code,
)
from reachreel.capabilities.worker import run_request
from reachreel.cli.root import build_cli
from reachreel.pipeline.context import HostContext, current_host_context, use_host_context
from reachreel.pipeline.qa import Check, QAReport

LOGGER = "reachreel.execution"


class ExecutionGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.inputs = {"workdir": self.temp.name}
        self.runtime = create_runtime(outcome_observers=(ExecutionObserver(),))
        self.addCleanup(self.runtime.close)
        self.cli, _ = build_cli(self.runtime)
        self.addCleanup(logging.getLogger().setLevel, logging.getLogger().level)

    def test_exit_precedence(self):
        for value, expected in (
            ({"exit_code": 4, "summary": {"exit_code": 3}}, 4),
            ({"exit_code": True, "summary": {"exit_code": 3}}, 3),
            ({"exit_code": 0, "summary": {"exit_code": True}}, 0),
            ({"exit_code": 0, "ok": False}, 1),
            ({"ok": True}, 0),
        ):
            with self.subTest(value=value):
                self.assertEqual(result_exit_code(value), expected)

    def test_failed_qa_is_one_business_failure_on_cli_and_worker(self):
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            result = CliRunner().invoke(self.cli, [
                "check-video", self.temp.name, "--fail-on-warning", "--format", "json", "--fields", "ok",
            ])
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(json.loads(result.stdout), {"ok": False})
        self.assertEqual(len(logs.records), 1)
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual((record["origin"], record["exit_code"], record["module_outcome"]), ("cli", 1, "ok"))
        self.assertNotIn(self.temp.name, logs.records[0].getMessage())
        run_id = "a" * 32
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            code = run_request({"capability_id": "reel.stage.check_video", "inputs": self.inputs,
                                "host_context": {"run_id": run_id}})
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(logs.records[0].getMessage())["run_id"], run_id)

    def test_warning_only_qa_respects_strict_mode_in_both_hosts(self):
        for strict in (False, True):
            report = QAReport(self.temp.name, "final.mp4", [Check("duration", "warn", "test")],
                              {"pass": 0, "fail": 0, "warn": 1, "status": "warn"})
            with self.subTest(strict=strict), patch("reachreel.pipeline.qa.run_qa", return_value=report):
                result = CliRunner().invoke(self.cli, [
                    "check-video", self.temp.name, "--format", "json", "--fields", "ok",
                    *(["--fail-on-warning"] if strict else []),
                ])
                self.assertEqual(result.exit_code, int(strict), result.output)
                self.assertEqual(json.loads(result.stdout), {"ok": not strict})
                self.assertEqual(run_request({
                    "capability_id": "reel.stage.check_video", "inputs": {**self.inputs, "fail_on_warning": strict},
                }), int(strict))

    def test_unknown_or_invalid_module_names_are_never_logged(self):
        for module_id in ("sensitive_value.missing", "../sensitive_value", ""):
            with self.subTest(module=module_id), self.assertLogs(LOGGER, "DEBUG") as logs:
                with self.assertRaises(ModuleError):
                    self.runtime.call(module_id, {})
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    self.assertEqual(run_request({"capability_id": module_id, "inputs": {}}), 2)
                self.assertNotIn("sensitive_value", stderr.getvalue())
                self.assertEqual(len(logs.records), 2 if module_id else 1)
                for entry in logs.records:
                    record = json.loads(entry.getMessage())
                    self.assertEqual((record["module_id"], record["exit_code"]), ("unknown", 2))
                    self.assertNotIn("sensitive_value", entry.getMessage())

    def test_worker_and_cli_share_schema_and_cancellation_exits(self):
        for code, expected in (("SCHEMA_VALIDATION_ERROR", 45), ("EXECUTION_CANCELLED", 130)):
            with (
                self.subTest(code=code),
                contextlib.ExitStack() as stack,
                self.assertLogs(LOGGER, "DEBUG") as logs,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                inputs = {}
                if code == "EXECUTION_CANCELLED":
                    stack.enter_context(patch.object(StatusModule, "execute", side_effect=ModuleError(code, "stopped")))
                    inputs = self.inputs
                result = CliRunner().invoke(
                    self.cli, ["status", "--input", "-", "--format", "json"], input=json.dumps(inputs),
                )
                self.assertEqual(result.exit_code, expected, result.output)
                self.assertEqual(run_request({"capability_id": "reel.job.status", "inputs": inputs}), expected)
            records = [json.loads(entry.getMessage()) for entry in logs.records]
            self.assertEqual([(r["error_code"], r["exit_code"]) for r in records], [(code, expected)] * 2)

    def test_interruption_while_printing_preserves_business_result(self):
        for flags in ([], ["--trace"], ["--stream"], ["--strict-stream"], ["--format", "json"]):
            with (
                self.subTest(flags=flags),
                patch.dict(self.runtime.renderers, {"reel.job.status": unittest.mock.Mock(side_effect=KeyboardInterrupt)}),
                patch("reachreel.cli.root.format_exec_result", side_effect=KeyboardInterrupt),
                self.assertLogs(LOGGER, "DEBUG") as logs,
            ):
                result = CliRunner().invoke(self.cli, ["status", self.temp.name, *flags])
                self.assertEqual(result.exit_code, 130, result.output)
                self.assertEqual(len(logs.records), 1)
                record = json.loads(logs.records[0].getMessage())
                self.assertEqual(record["exit_code"], 130)
                self.assertTrue(record["output_failed"])
                self.assertEqual(record["business_exit_code"], 0)
                self.assertEqual(record["verdict"], "ok")

    def test_worker_approval_exits_match_cli(self):
        for code in ("APPROVAL_DENIED", "APPROVAL_TIMEOUT"):
            with (
                patch.object(StatusModule, "execute", side_effect=ModuleError(code, "rejected")),
                self.assertLogs(LOGGER, "DEBUG") as logs,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(run_request({"capability_id": "reel.job.status", "inputs": self.inputs}), 46)
            self.assertEqual(json.loads(logs.records[0].getMessage())["exit_code"], 46)

    def test_interrupt_keeps_one_nonzero_verdict_per_dispatch(self):
        with patch.object(StatusModule, "execute", side_effect=KeyboardInterrupt), self.assertLogs(LOGGER, "DEBUG") as logs:
            with self.assertRaises(KeyboardInterrupt):
                self.runtime.call("reel.job.status", self.inputs)
            for flags in ([], ["--trace"], ["--stream"]):
                result = CliRunner().invoke(self.cli, ["status", self.temp.name, *flags])
                self.assertEqual(result.exit_code, 130, result.output)
        self.assertEqual(len(logs.records), 4)
        for entry in logs.records:
            record = json.loads(entry.getMessage())
            self.assertEqual((record["module_id"], record["exit_code"]), ("reel.job.status", 130))
            self.assertNotEqual(record["verdict"], "ok")

    def test_interrupted_failed_report_retains_nonzero_business_verdict(self):
        with (
            patch("reachreel.cli.root.format_exec_result", side_effect=KeyboardInterrupt),
            self.assertLogs(LOGGER, "DEBUG") as logs,
        ):
            result = CliRunner().invoke(self.cli, ["check-video", self.temp.name, "--format", "json"])
        self.assertEqual(result.exit_code, 130, result.output)
        self.assertEqual(len(logs.records), 1)
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual((record["verdict"], record["business_exit_code"], record["exit_code"]), ("failed", 1, 130))

    def test_cli_renderer_overrides_and_output_failure(self):
        module_id = "reel.job.status"
        for override, expected in ((True, 0), (4, 4)):
            self.runtime.renderers[module_id] = lambda _, rc=override: rc
            result = CliRunner().invoke(self.cli, ["status", self.temp.name])
            self.assertEqual(result.exit_code, expected, result.output)
        with self.assertLogs(LOGGER, "DEBUG") as logs, patch(
            "reachreel.cli.root.format_exec_result", side_effect=ValueError("sensitive-value")
        ):
            result = CliRunner().invoke(self.cli, ["status", self.temp.name, "--format", "json"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn("sensitive-value", logs.records[0].getMessage())
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual(record["exit_code"], 0)
        self.assertTrue(record["output_failed"])

    def test_cli_error_once_and_no_preflight_or_help_records(self):
        runner = CliRunner()
        with self.assertNoLogs(LOGGER, "DEBUG"):
            for args in (["--help"], ["status", self.temp.name, "--dry-run"]):
                self.assertEqual(runner.invoke(self.cli, args).exit_code, 0)
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            res = runner.invoke(self.cli, ["status", self.temp.name + "/missing", "--format", "json"])
        self.assertEqual(res.exit_code, 2, res.output)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(json.loads(logs.records[0].getMessage())["error_code"], "REEL_WORKDIR_NOT_FOUND")

    def test_rejected_and_successful_calls_are_independent(self):
        with execution_run("studio") as run, self.assertLogs(LOGGER, "DEBUG") as logs:
            with self.assertRaises(ModuleError):
                self.runtime.call("reel.job.status", {})
            self.runtime.call("reel.job.status", self.inputs)
        failure, success = [json.loads(r.getMessage()) for r in logs.records]
        self.assertEqual(failure["run_id"], run.run_id)
        self.assertEqual(success["run_id"], run.run_id)
        self.assertIn("error_code", failure)
        self.assertNotIn("error_code", success)
        self.assertNotIn("trace_id", failure)
        self.assertIn("trace_id", success)

    def test_interleaved_hosts_and_supplied_context(self):
        def status(_module, inputs, context):
            return {"workdir": current_host_context().config_path or inputs["workdir"],
                    "metadata": context.data, "complete": False}

        def call(label):
            with execution_run("studio") as run, use_host_context(HostContext(config_path=label)):
                result = self.runtime.call("reel.job.status", self.inputs)
                return result["workdir"], result["metadata"]["run_id"], run.run_id

        with patch.object(StatusModule, "execute", status), ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(call, ["first", "second"]))
            self.assertEqual([v[0] for v in values], ["first", "second"])
            self.assertNotEqual(values[0][1], values[1][1])
            for _, received, expected in values:
                self.assertEqual(received, expected)
            ctx = Context.create(data={"existing": "preserved"})
            result = self.runtime.call("reel.job.status", self.inputs, context=ctx)
            self.assertEqual(result["metadata"]["existing"], "preserved")

    def test_observer_failure_cannot_change_the_result(self):
        with patch.object(ExecutionObserver, "observe", side_effect=RuntimeError("observer failure")):
            result = self.runtime.call("reel.job.status", self.inputs)
        self.assertEqual(Path(result["workdir"]), Path(self.temp.name).resolve())

    def test_nested_failure_restores_the_outer_capture(self):
        dispatch = self.runtime.executor.call

        def nested(module_id, inputs, **kwargs):
            if inputs:
                outer = current_call()
                with self.assertRaises(ModuleError):
                    self.runtime.call("reel.job.status", {})
                self.assertIs(current_call(), outer)
            return dispatch(module_id, inputs, **kwargs)

        with patch.object(self.runtime.executor, "call", side_effect=nested), self.assertLogs(LOGGER, "DEBUG") as logs:
            self.runtime.call("reel.job.status", self.inputs)
        inner, outer = [json.loads(r.getMessage()) for r in logs.records]
        self.assertEqual(inner["run_id"], outer["run_id"])
        self.assertEqual((inner["verdict"], outer["verdict"]), ("error", "ok"))
        with self.assertRaises(LookupError):
            current_call()

    def test_batch_failure_keeps_its_exit_code_across_hosts(self):
        result = {"ok": False, "exit_code": 3, "report": "Partial batch"}
        with patch("reachreel.pipeline.production_service.run_batch", return_value=result):
            for suffix in ([], ["--format", "json", "--fields", "ok"]):
                response = CliRunner().invoke(self.cli, ["run", self.temp.name, *suffix])
                self.assertEqual(response.exit_code, 3, response.output)
            self.assertEqual(run_request({
                "capability_id": "reel.batch.run", "inputs": {"source_dir": self.temp.name},
            }), 3)
