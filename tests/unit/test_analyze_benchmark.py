from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import click

from reachreel.cli.root import build_cli
from reachreel.core.util import atomic_write_json, read_json, run


def _extract_subcommand(argv: list[str]) -> tuple[str, list[str]]:
    """Skip leading global flags (e.g. ``--ui-language en``) and return ``(cmd, rest)``."""
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] in {"--ui-language", "--content-language", "--cache-dir"}:
            i += 2
        else:
            i += 1
    return (argv[i], argv[i + 1 :]) if i < len(argv) else ("", [])
from scripts import analyze_benchmark
from scripts.analyze_benchmark import (
    counts,
    replay,
    score_actions,
    score_case,
    score_trims,
    score_visibility,
)


class AnalyzeBenchmarkTests(unittest.TestCase):
    def test_real_subprocess_keeps_diagnostics_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "progress.log"
            command = [sys.executable, "-c",
                       "import sys, time; print('vision started', file=sys.stderr, flush=True); time.sleep(30)"]
            with self.assertRaises(RuntimeError):
                run(command, timeout=2, stderr_log=log_path)
            self.assertEqual(log_path.read_text(encoding="utf-8"), "vision started\n")

    def test_replay_records_the_live_stage_and_retains_its_log_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "clip"
            spec = {"kind": "key_action", "source": Path("clip.mp4")}

            def run_until_timeout(_command, **kwargs):
                self.assertEqual(read_json(folder / "stages.json"), {
                    "analyze": {"status": "running", "returncode": None},
                })
                self.assertEqual(kwargs["stderr_log"], folder / "analyze.log")
                kwargs["stderr_log"].write_text("vision started\n", encoding="utf-8")
                raise RuntimeError("timeout")

            with patch("scripts.analyze_benchmark.run", side_effect=run_until_timeout) as command:
                replay(spec, folder, package_root=folder / "implementation")
            command.assert_called_once()
            self.assertEqual((folder / "analyze.log").read_text(encoding="utf-8"), "vision started\n")
            scored = score_case(spec, folder)
            self.assertEqual((scored["status"], scored["stage"]), ("stage_error", "analyze"))
            self.assertEqual(scored["stages"]["analyze"]["error"], "timeout")

    def test_finished_analysis_is_scored_when_narration_or_preview_fails(self) -> None:
        action = {
            "text": "The runner clears the hurdle.", "subject": "runner", "start": 1.9, "end": 2.2,
            "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": 1.6, "active": 1.9, "after": 2.2, "context_end": 3.,
                               "observations": ["approaches", "clears", "continues"], "identity": "same bib"},
        }
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            job = folder / "job"
            job.mkdir()
            source = folder / "source.mp4"
            spec = {"source": source, "kind": "key_action", "label": {"events": [{
                "id": "clearance", "kind": "action", "phase": "active", "range": [1.8, 2.],
                "pattern": "clears", "narration": True,
            }]}}
            scenes = job / "scenes.json"
            atomic_write_json(scenes, {"scenes": [{"id": 1, "start": 0., "end": 4., "timed_actions": [action]}]})
            atomic_write_json(job / "manifest.json", {"video": {"path": str(source)}})
            atomic_write_json(folder / "analyze.json", {"ok": True, "output": str(scenes)})
            for stage, extra_gates, expected_citation in (
                ("script", {}, None),
                ("preview", {"uncited_key_action_narration": 1}, True),
            ):
                with self.subTest(stage=stage):
                    stages = {"analyze": {"status": "finished", "returncode": 0}}
                    if stage == "preview":
                        stages["script"] = {"status": "finished", "returncode": 0}
                        atomic_write_json(folder / "script.json", {"ok": True, "workdir": str(job)})
                        atomic_write_json(job / "script.json", {"segments": []})
                    stages[stage] = {"status": "failed", "returncode": 1}
                    atomic_write_json(folder / "stages.json", stages)
                    row = score_case(spec, folder)
                    self.assertEqual((row["status"], row["stage"]), ("stage_error", stage))
                    event = row["key_actions"]["events"]["clearance"]
                    self.assertEqual((event["status"], event["missing_narration"]), ("confirmed", expected_citation))
                    self.assertNotIn("trims", row)
                    self.assertEqual(analyze_benchmark.acceptance_failures(counts({"clip": row}), strict=True),
                                     {"failed_cases": 1, **extra_gates})

    def test_score_only_does_not_call_running_analysis_a_failed_stage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            atomic_write_json(folder / "stages.json", {"analyze": {"status": "running", "returncode": None}})
            row = score_case({"kind": "key_action"}, folder)
            self.assertEqual((row["status"], row["stage"]), ("stage_incomplete", "analyze"))
            self.assertNotIn("key_actions", row)

    def test_frozen_run_publishes_case_scores_before_the_next_case_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            source.touch()
            matrix, output = root / "matrix.json", root / "out"
            spec = {"kind": "picture_change", "source": source.name,
                    "label": {"sha256": analyze_benchmark.file_digest(source), "events": []}}
            atomic_write_json(matrix, {"cases": {"first": spec, "second": spec}})
            progress_path = output / "benchmark-progress.json"
            assessment_path = output / "benchmark-assessment.json"
            visited = []

            def check_progress(_spec, folder, *, package_root):
                progress = read_json(progress_path)
                self.assertEqual(progress["current_case"], folder.name)
                self.assertEqual(progress["status"], "running")
                self.assertEqual(progress["selected_cases"], ["first", "second"])
                self.assertEqual(list(progress["cases"]), visited)
                self.assertFalse(assessment_path.exists())
                self.assertTrue(package_root.is_dir())
                visited.append(folder.name)

            with (
                patch.object(sys, "argv", ["benchmark", str(matrix), str(output), "--strict"]),
                patch.object(analyze_benchmark, "replay", side_effect=check_progress),
                patch.object(analyze_benchmark, "score_case", return_value={"status": "ok"}),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                self.assertEqual(analyze_benchmark.main(), 0)
            self.assertEqual(visited, ["first", "second"])
            progress, assessment = read_json(progress_path), read_json(assessment_path)
            self.assertEqual(progress["status"], "finished")
            self.assertIsNone(progress["current_case"])
            self.assertEqual(progress["cases"], assessment["cases"])
            self.assertTrue(assessment["acceptance"]["passed"])
            self.assertEqual(assessment["scoring_rules_sha256"],
                             analyze_benchmark.file_digest(Path(analyze_benchmark.__file__)))

    def test_key_action_gate_rejects_duplicate_confirmations_of_one_occurrence(self) -> None:
        spec = {"label": {"events": [{
            "id": "hurdle", "kind": "action", "phase": "active", "range": [1.8, 2.3], "pattern": "clears",
        }]}}
        actions = [{
            "text": "The red runner clears the hurdle.", "subject": "red runner",
            "start": active, "end": active + .15, "from_frame": 1, "to_frame": 2,
            "phase_evidence": {"before": active - .15, "active": active, "after": active + .15,
                               "context_end": 3., "observations": ["approach", "over", "beyond"],
                               "identity": "Same lane and bib."},
        } for active in (1.9, 2.2)]
        scenes = [{"id": 1, "start": 0., "end": 4., "timed_actions": actions}]
        result = analyze_benchmark.score_key_actions(spec, scenes, {})
        row = result["events"]["hurdle"]
        self.assertEqual(row["status"], "ambiguous")
        self.assertEqual([proof["phases"]["active"] for proof in row["evidence"]], [1.9, 2.2])
        summary = counts({"sports": {"status": "ok", "key_actions": result}})
        for strict in (False, True):
            self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=strict),
                             {"ambiguous_key_actions": 1})

    def test_key_action_gate_checks_the_labeled_phase_inside_a_long_proof(self) -> None:
        fact = "The skater jumps, then lands."
        action = {"text": fact, "start": 2., "end": 3.,
                  "from_frame": 1, "to_frame": 2, "subject": "skater",
                  "phase_evidence": {"before": 1., "active": 2., "after": 3., "context_end": 4.,
                                     "observations": ["rolling", "airborne", "rolling again"], "identity": "blue shirt"}}
        spec = {"label": {"events": [
            {"id": "airborne", "kind": "action", "phase": "active", "range": [1.9, 2.1], "pattern": "jumps"},
            {"id": "landing", "kind": "action", "phase": "after", "range": [2.8, 2.9], "pattern": "lands"},
        ]}}
        scenes = [{"id": 1, "start": 0, "end": 5, "timed_actions": [action]}]
        result = analyze_benchmark.score_key_actions(spec, scenes, {})
        self.assertEqual(result["events"]["airborne"]["status"], "confirmed")
        self.assertEqual(result["events"]["landing"]["status"], "displaced")
        summary = counts({"sports": {"status": "ok", "key_actions": result}})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {"unconfirmed_key_actions": 1})
        airborne, landing = spec["label"]["events"]
        airborne["narration"] = landing["narration"] = True
        landing["range"] = [2.9, 3.1]
        line = "The skater jumps."
        script = {"segments": [{"id": 1, "text": line, "scene_ids": [1], "action_evidence": {
            "narration": line,
            "witnesses": [{"claim": "the skater jumps", "fact": fact, "scene_id": 1, "start": 1., "end": 3.}],
        }}]}
        result = analyze_benchmark.score_key_actions(spec, scenes, script)
        self.assertFalse(result["events"]["airborne"]["missing_narration"])
        self.assertTrue(result["events"]["landing"]["missing_narration"])

        landing.pop("phase")
        result = analyze_benchmark.score_key_actions(spec, scenes, script)
        self.assertEqual(result["events"]["landing"]["status"], "confirmed")
        self.assertTrue(result["events"]["landing"]["missing_narration"])

        airborne["pattern"] = "jumps, then lands"
        airborne["narration_pattern"] = "jumps"
        result = analyze_benchmark.score_key_actions(spec, scenes, script)
        self.assertFalse(result["events"]["airborne"]["missing_narration"])

    def test_key_action_gate_does_not_credit_one_unassigned_line_to_two_occurrences(self) -> None:
        fact = "She jumps."
        starts = (1., 5.)
        scene = {"id": 1, "start": 0., "end": 9., "timed_actions": [
            {"text": fact, "start": start + .5, "end": start + 1, "from_frame": 1, "to_frame": 2,
             "phase_evidence": {"before": start, "active": start + .5, "after": start + 1, "context_end": start + 3,
                                "observations": ["approach", "airborne", "running again"], "identity": "same athlete"}}
            for start in starts
        ]}
        spec = {"label": {"events": [
            {"id": str(start), "kind": "action", "range": [start, start + 1], "pattern": "jumps", "narration": True}
            for start in starts
        ]}}
        witnesses = [{"claim": "she jumps", "fact": fact, "scene_id": 1, "start": start, "end": start + 1}
                     for start in starts]

        def score(rows_by_line):
            script = {"segments": [
                {"id": index + 1, "text": fact, "scene_ids": [1],
                 "action_evidence": {"narration": fact, "witnesses": rows}}
                for index, rows in enumerate(rows_by_line)
            ]}
            result = analyze_benchmark.score_key_actions(spec, [scene], script)
            return [row["missing_narration"] for row in result["events"].values()]

        self.assertEqual(score([witnesses]), [True, True])
        self.assertEqual(score([[witnesses[0]]]), [False, True])
        self.assertEqual(score([[witnesses[0]], [witnesses[1]]]), [False, False])

    def test_key_action_gate_requires_named_source_evidence_and_optional_narration(self) -> None:
        label = {"events": [{"id": "bend", "kind": "key_pose", "range": [1., 3.],
                             "pattern": "knee", "subject_pattern": "skier", "narration": True}],
                 "forbidden_patterns": ["wins the race"]}
        text = "The skier bends both knees."
        scene = {"id": 1, "start": 0., "end": 5., "summary": "A skier goes downhill.",
                 "visibility": {"target": "blue skier", "anchor_frame": 1, "observations": []},
                 "frame_facts": [{"kind": "key_pose", "text": text, "start": .9, "middle": 1.8, "end": 3.1}],
                 "entity_event_candidates": [{"text": text, "start": .8, "end": 3.2, "participants": []}]}
        line = {"id": 1, "scene_ids": [1], "text": text, "action_evidence": {"narration": text, "witnesses": [{
            "claim": text[:-1].casefold(), "fact": text, "scene_id": 1, "start": .9, "end": 3.1, "kind": "frame_fact",
        }]}}

        def score():
            result = analyze_benchmark.score_key_actions({"label": label}, [scene], {"segments": [line]})
            summary = counts({"ski": {"status": "ok", "key_actions": result}})
            return result["events"]["bend"]["status"], analyze_benchmark.acceptance_failures(summary, strict=True)

        self.assertEqual(score(), ("confirmed", {}))
        scene["frame_facts"].append({**scene["frame_facts"][0], "text": "The skier leans forward."})
        label["events"].append({**label["events"][0], "id": "lean", "pattern": "leans"})
        self.assertEqual(score(), ("confirmed", {"uncited_key_action_narration": 1}))
        label["events"].pop()
        scene["frame_facts"].pop()
        copied = line.pop("action_evidence")
        self.assertEqual(score(), ("confirmed", {"uncited_key_action_narration": 1}))
        line["action_evidence"] = copied
        scene["visibility"]["target"] = "spectator"
        self.assertEqual(score(), ("misattributed", {"misattributed_key_actions": 1}))
        scene["visibility"]["target"] = "blue skier"
        scene["frame_facts"].clear()
        scene["summary"] = "The skier wins the race."
        self.assertEqual(score(), ("review_only", {"unconfirmed_key_actions": 1, "unsupported_key_action_claims": 1}))

    def test_key_action_control_rejects_a_confirmed_occurrence_outside_the_forbidden_words(self) -> None:
        spec = {"label": {"events": [], "forbidden_patterns": ["jumps"]}}
        scene = {"id": 1, "start": 0., "end": 5., "timed_actions": [
            {"text": "The athlete swerves.", "start": 2., "end": 3., "subject": "athlete",
             "from_frame": 1, "to_frame": 2, "motion_evidence": {
                 "before": 2., "after": 3., "box_before": [200, 200, 300, 500],
                 "box_after": [300, 200, 400, 500], "raw_motion_px": 82., "camera_motion_px": 0.,
                 "relative_motion_px": 82., "samples": 5,
             }},
        ]}
        result = analyze_benchmark.score_key_actions(spec, [scene], {})
        summary = counts({"control": {"status": "ok", "key_actions": result}})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {"unexpected_key_actions": 1})

    def test_workpiece_gate_checks_witness_times_patch_and_named_roles(self) -> None:
        spec = {"kind": "workpiece_change", "label": {"effects": [{
            "id": "new_mark", "before": [1., 2.], "changed_at": [3., 4.], "retained_at": [4., 5.],
            "region": [200, 400, 400, 600], "tool_pattern": "pencil", "affected_pattern": "wood",
        }]}}
        entities = [{"id": "p", "label": "green pencil"}, {"id": "w", "label": "wooden block"},
                    {"id": "d", "label": "idle drill"}]
        event = {"participants": [{"entity_id": "p", "role": "tool"}, {"entity_id": "w", "role": "affected"},
                                  {"entity_id": "d", "role": "tool"}], "workpiece_changes": [{
            "tool_id": "p", "affected_id": "w", "before": 1.5, "changed_at": 3.5, "retained_at": 4.5,
            "point": [300, 500],
        }]}

        def score(case=spec):
            result = analyze_benchmark.score_workpiece_changes(
                case, [{"id": 1, "entities": entities, "entity_event_candidates": [event]}],
            )
            summary = analyze_benchmark.counts({"clip": {"status": "ok", "workpiece_changes": result}})
            return result, analyze_benchmark.acceptance_failures(summary, strict=True)

        result, gates = score()
        self.assertEqual(result["effects"]["new_mark"]["status"], "localized")
        self.assertEqual(gates, {})
        self.assertEqual(score({"label": {"effects": []}})[1], {"unexpected_workpiece_changes": 1})
        proof = event["workpiece_changes"][0]
        proof.update(registration="contact_anchor", contact_at=2.5)
        self.assertEqual(score()[1], {"invalid_workpiece_changes": 1, "missed_workpiece_changes": 1})
        event["contact_observations"] = [{"time": 2.5, "tool_id": "p", "affected_id": "w", "point": [305, 505]}]
        self.assertEqual(score()[1], {})
        proof.pop("registration")
        proof.pop("contact_at")
        event["workpiece_changes"][0]["tool_id"] = "d"
        self.assertEqual(score()[1], {"wrong_workpiece_participants": 1})
        event["workpiece_changes"][0]["point"] = [100, 100]
        self.assertEqual(score()[1], {"missed_workpiece_changes": 1, "unexpected_workpiece_changes": 1})
        event["workpiece_changes"].clear()
        self.assertEqual(score()[1], {"missed_workpiece_changes": 1})

    def test_workpiece_gate_requires_identity_link_for_earlier_baseline(self) -> None:
        label = {"effects": [{
            "id": "new_mark", "before": [.5, 1.], "changed_at": [2.5, 3.], "retained_at": [3., 3.5],
            "region": [200, 400, 400, 600], "tool_pattern": "pencil", "affected_pattern": "wood",
        }]}
        earlier = {"id": 1, "start": 0., "end": 2., "source_end_kind": "analysis_window", "entities": [
            {"id": "prior-board", "label": "board"},
        ]}
        board = {"id": "w", "label": "wood", "continued_from": {
            "entity_id": "prior-board", "before": 1.8, "after": 2.2,
        }}
        proof = {"tool_id": "p", "affected_id": "w", "before": .8, "changed_at": 2.8, "retained_at": 3.2,
                 "point": [300, 500], "registration": "surface_sequence"}
        later = {"id": 2, "start": 2., "end": 4., "source_start_kind": "analysis_window",
                 "entities": [{"id": "p", "label": "pencil"}, board], "entity_event_candidates": [{
                     "participants": [{"entity_id": "p", "role": "tool"}, {"entity_id": "w", "role": "affected"}],
                     "workpiece_changes": [proof],
                 }]}
        for entity_id, barrier, expected in ((None, False, "missed"), ("another", False, "missed"),
                                             ("prior-board", True, "missed"), ("prior-board", False, "localized")):
            with self.subTest(entity_id=entity_id, barrier=barrier):
                if entity_id is not None:
                    proof["baseline_observation"] = {"entity_id": entity_id, "box": [100, 300, 700, 800]}
                earlier["picture_changes"] = [{"kind": "picture_change", "time": 1.6}] if barrier else []
                scored = analyze_benchmark.score_workpiece_changes({"label": label}, [earlier, later])
                self.assertEqual(scored["effects"]["new_mark"]["status"], expected)
                self.assertEqual(len(scored["invalid"]), int(expected == "missed"))

    def test_supported_interactions_distinguish_completion_and_narration_evidence(self) -> None:
        text = "The cup is set down on the saucer."
        release = "The hand lets go of the cup."
        settled = {"before": 2., "after": 2.04}
        placement = {"text": text, "subject": "coffee cup", "start": 1.4, "end": 2.04,
                     "from_frame": 1, "to_frame": 2, "refinement": {"end": settled},
                     "placement_evidence": {"support": "saucer", "rest_confirmed_at": 2.30}}
        scene = {"id": 1, "start": 0., "end": 3., "timed_actions": [placement],
                 "summary": "A hand places a red cup on the table."}
        labels = {"events": [{"id": "set-down", "kind": "placement", "active": [1.4, 2.2],
                              "support_pattern": "saucer", "boundaries": {"contact": [1.8, 1.84],
                                                                                 "settled": [2., 2.04]}}]}
        script = {"segments": [{"id": 1, "scene_ids": [1], "text": text},
                               {"id": 2, "scene_ids": [1], "text": release}]}
        result = analyze_benchmark.score_interactions({"label": labels}, [scene], script)
        event = result.get("events", {}).get("set-down", {})
        self.assertEqual(event.get("status"), "confirmed")
        self.assertEqual(event["boundaries"]["contact"]["status"], "missed")
        self.assertEqual(event["boundaries"]["settled"]["status"], "localized")
        self.assertEqual([item["kind"] for item in result["unsupported_narration"]], ["supported_release"])
        self.assertEqual([item["kind"] for item in result["unsupported_prose"]], ["placement"])
        summary = counts({"test": {"status": "ok", "interactions": result}})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {
            "unsupported_interaction_narration": 1, "unlocalized_interaction_boundaries": 1,
            "unsupported_interaction_prose": 1,
        })

    def test_interaction_replay_runs_analysis_and_script_without_requesting_trims(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder) / "cup"
            report = json.dumps({"workdir": str(case / "cup_20261203_123456")})
            with patch("scripts.analyze_benchmark.run", return_value=CompletedProcess([], 0, report, "")) as command:
                replay({"kind": "interaction", "source": Path("cup.mp4")}, case, package_root=Path(folder))
            args = [call.args[0][3:] for call in command.call_args_list]
            self.assertEqual([_extract_subcommand(row)[0] for row in args], ["analyze", "script"])
            self.assertNotIn("--suggest-cuts", args[0])

    def test_visibility_keeps_tracking_recovery_separate_from_a_real_return(self) -> None:
        def score(rows):
            return score_visibility({"label": {"target_pattern": "sign", "events": [
                {"id": "occlusion", "kind": "occluded", "range": [1.0, 1.1]},
                {"id": "return", "kind": "occlusion_return", "range": [2.0, 2.1]},
            ]}}, [{"id": 1, "start": 0., "end": 3., "visibility": {
                "target": "red sign", "anchor_frame": 1, "observations": rows,
            }}])

        def row(time, state):
            return {"frame": 1, "time": time, "state": state}

        visible = row(.4, "visible")
        later = row(2.05, "reappeared")
        lost = score([visible, row(1.05, "tracking_lost"), later])
        self.assertEqual([event["status"] for event in lost.get("events", {}).values()], ["missed", "missed"])
        verified = score([visible, row(1.05, "occluded"), later])
        self.assertEqual([event["status"] for event in verified["events"].values()], ["localized", "localized"])

    def test_visibility_flags_wrong_subject_and_late_frame_return_identity(self) -> None:
        label = {"target_pattern": "black cup", "events": [
            {"id": "arrival", "kind": "frame_return", "range": [1.0, 1.1], "edge": "top", "identity_by": 1.4},
        ]}
        scenes = [{"id": 2, "start": .5, "end": 3., "visibility": {
            "target": "black cup", "anchor_frame": 1, "observations": [],
            "frame_return": {"edge": "top", "before": 1.0, "after": 1.1, "verified_at": 1.8},
        }}, {"id": 3, "start": 0., "end": 3., "visibility": {
            "target": "white mug", "anchor_frame": 1, "observations": [],
            "frame_return": {"edge": "top", "before": 1.0, "after": 1.1, "verified_at": 1.2},
        }}]
        result = score_visibility({"label": label}, scenes)
        self.assertEqual(result.get("events", {}).get("arrival", {}).get("status"), "localized")
        self.assertEqual(result["events"]["arrival"]["identity_delay_ms"], 400.)
        self.assertEqual([event["target"] for event in result["wrong_target"]], ["white mug"])
        summary = counts({"source": {"status": "ok", "visibility": result}})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {
            "wrong_visibility_targets": 1, "delayed_visibility_identities": 1,
        })

    def test_visibility_anchor_distinguishes_people_independently_of_model_wording(self) -> None:
        label = {"target_pattern": "dark coat", "target_anchors": [{"time": .28, "box": [60, 130, 230, 950]}],
                 "events": [{"id": "block", "kind": "occluded", "range": [1., 1.1]}]}
        for target, time, box, expected in (
            ("person in a dark jacket", .28, [65, 125, 245, 945], "localized"),
            ("person in a dark coat", .28, [500, 130, 675, 950], "missed"),
            ("person in a dark coat", .32, [65, 125, 245, 945], "missed"),
            ("person in a dark coat", .28, [0, 0, 1000, 1000], "missed"),
        ):
            track = {"target": target, "anchor_frame": 1, "anchor_box": box, "observations": [
                {"frame": 1, "time": time, "state": "visible"},
                {"frame": 2, "time": 1.05, "state": "occluded"},
            ]}
            with self.subTest(target=target, time=time, box=box):
                report = score_visibility({"label": label}, [
                    {"id": 1, "start": 0., "end": 2., "visibility": track},
                ])
                self.assertEqual(report["events"]["block"]["status"], expected)
                self.assertEqual(report["target_seen"], expected == "localized")
                if expected == "missed":
                    self.assertEqual([item["target"] for item in report["wrong_target"]], [target])

    def test_visibility_replay_does_not_require_unrelated_postprocessing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with patch("scripts.analyze_benchmark.run", return_value=CompletedProcess([], 0, "{}", "")) as command:
                replay({"kind": "subject_visibility", "source": Path("street.mp4")}, Path(folder) / "street",
                       package_root=Path(folder))
            command.assert_called_once()
            self.assertEqual(_extract_subcommand(command.call_args.args[0][3:])[0], "analyze")

    def test_picture_case_scores_public_analysis_without_requiring_narration(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder)
            job = case / "job"
            job.mkdir()
            source = (case / "shore.mp4").resolve()
            change = {"kind": "dissolve", "time": 1.83, "start": 1.46, "end": 2.25}
            scenes = job / "scenes.json"
            atomic_write_json(job / "manifest.json", {"video": {"path": str(source)}})
            atomic_write_json(scenes, {"scenes": [
                {"id": 1, "picture_changes": [change]},
                {"id": 2, "picture_changes": [{**change, "fit_error": 0.2}]},
            ]})
            atomic_write_json(case / "stages.json", {"analyze": {"returncode": 0}})
            atomic_write_json(case / "analyze.json", {"ok": True, "output": str(scenes)})
            spec = {"source": source, "kind": "picture_change", "label": {"tolerance_ms": 42, "events": [
                {"id": "blend", "kind": "dissolve", "start": 1.50, "end": 2.25},
            ]}}
            result = score_case(spec, case)
            self.assertEqual(result["status"], "ok")
            score = result["picture_changes"]
            self.assertEqual(score["events"]["blend"]["status"], "localized")
            self.assertEqual(score["events"]["blend"]["signed_error_ms"], {"start": -40.0, "end": 0.0})
            self.assertEqual(score["unexpected"], [])

    def test_strict_picture_gates_separate_boundary_errors_misses_and_false_events(self) -> None:
        label = {"tolerance_ms": 42, "events": [
            {"id": "blend", "kind": "dissolve", "start": 1.50, "end": 2.25},
            {"id": "flash", "kind": "flash", "time": 3.0},
        ]}
        scenes = [{"id": 1, "picture_changes": [
            {"kind": "dissolve", "time": 1.83, "start": 1.40, "end": 2.25},
            {"kind": "picture_change", "time": 3.0},
        ]}]
        score = analyze_benchmark.score_picture_changes({"label": label}, scenes)
        summary = counts({"pictures": {"status": "ok", "picture_changes": score}})
        self.assertEqual(score["events"]["blend"]["signed_error_ms"], {"start": -100.0, "end": 0.0})
        self.assertEqual(score["events"]["flash"]["status"], "missed")
        self.assertEqual(score["unexpected"], [{"kind": "picture_change", "time": 3.0}])
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {
            "unexpected_picture_changes": 1, "missed_picture_changes": 1,
            "displaced_picture_boundaries": 1,
        })

    def test_picture_duplicates_inside_one_window_fail_acceptance(self) -> None:
        cut = {"kind": "picture_change", "time": .20}
        label = {"tolerance_ms": 40, "events": [{"id": "cut", **cut}]}
        score = analyze_benchmark.score_picture_changes({"label": label}, [{"picture_changes": [cut, cut]}])
        summary = counts({"pictures": {"status": "ok", "picture_changes": score}})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=False), {
            "ambiguous_picture_changes": 1,
        })

    def test_neighboring_cuts_resolve_to_distinct_best_native_frames(self) -> None:
        first = {"kind": "picture_change", "time": .20}
        second = {"kind": "picture_change", "time": .225}
        label = {"tolerance_ms": 40, "events": [{"id": "first", **first}, {"id": "second", **second}]}
        score = analyze_benchmark.score_picture_changes({"label": label}, [{"picture_changes": [first, second]}])
        self.assertEqual([row["output"] for row in score["events"].values() if row["status"] == "localized"],
                         [first, second])
        self.assertEqual(score["unexpected"], [])

    def test_picture_change_replay_runs_only_the_public_analysis_command(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with patch("scripts.analyze_benchmark.run", return_value=CompletedProcess([], 0, "{}", "")) as command:
                replay({"kind": "picture_change", "source": Path("ski.mp4")}, Path(folder) / "ski",
                       package_root=Path(folder))
            command.assert_called_once()
            args = command.call_args.args[0][3:]
            self.assertEqual(_extract_subcommand(args)[0], "analyze")
            self.assertNotIn("--suggest-cuts", args)

    def test_boundary_intervals_need_more_than_a_shared_endpoint(self) -> None:
        adjacent = analyze_benchmark.boundary_score([2.68, 2.76], [2.76, 2.80], None)
        self.assertEqual(adjacent["status"], "adjacent")
        self.assertEqual(adjacent["overlap_ms"], 0.)
        localized = analyze_benchmark.boundary_score([2.68, 2.76], [2.72, 2.80], None)
        self.assertEqual(localized["status"], "localized")
        self.assertEqual(localized["overlap_ms"], 40.)
        self.assertEqual(analyze_benchmark.boundary_score([2.76, 2.76], [2.72, 2.80], None)["status"],
                         "localized")

    def test_strict_acceptance_gates_labeled_content_and_excludes_censored_boundaries(self) -> None:
        summary = counts({})
        summary["action_events"] = {"confirmed": 1, "review_only": 2, "missed": 1}
        summary["action_boundaries"] = {"localized": 1, "censored": 1, "unobservable": 2,
                                        "adjacent": 1, "displaced": 2, "missed": 1}
        summary["allowed_trim_windows_missed"] = 3
        summary["trim_suggestions_outside_labels"] = 1
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=False), {})
        self.assertEqual(analyze_benchmark.acceptance_failures(summary, strict=True), {
            "unconfirmed_action_events": 3,
            "unlocalized_action_boundaries": 4,
            "allowed_trim_windows_missed": 3,
            "trim_suggestions_outside_labels": 1,
        })

    def test_incomplete_model_coverage_fails_benchmark_despite_successful_stages(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder)
            job = case / "job"
            job.mkdir()
            atomic_write_json(
                case / "stages.json",
                {stage: {"returncode": 0} for stage in ("analyze", "script", "preview")},
            )
            revisions = {"source_revision": "source", "analysis_revision": "analysis"}
            scenes = job / "scenes.json"
            atomic_write_json(scenes, {"scenes": []})
            atomic_write_json(job / "script.json", {})
            atomic_write_json(case / "analyze.json", {"ok": True, "output": str(scenes), **revisions})
            atomic_write_json(case / "script.json", {"ok": True, "workdir": str(job)})
            atomic_write_json(
                case / "preview.json",
                {"ok": True, "workdir": str(job), "dry_run": True, "cut_suggestions": [], **revisions},
            )
            source = case / "video.mp4"
            spec = {
                "source": source.resolve(),
                "kind": "editorial_trim",
                "label": {"allowed": {"hold": [1.0, 3.0]}, "protected": []},
            }
            for code in (
                "vlm.scene_failed",
                "vlm.no_frames",
                "vlm.partial_shots",
                "vlm.unparsed",
                "vlm.review_incomplete",
                "script.template_fallback",
                None,
            ):
                with self.subTest(code=code):
                    flags = [{"code": code}] if code else []
                    atomic_write_json(
                        job / "manifest.json", {"video": {"path": str(source)}, "quality_flags": flags}
                    )
                    result = score_case(spec, case)
                    incomplete = code is not None and code.startswith("vlm.")
                    self.assertEqual(result["status"], "partial_analysis" if incomplete else "ok")
                    self.assertEqual(counts({"test": result})["failed_cases"], int(incomplete))
                    self.assertEqual(result["trims"]["allowed_windows_missed"], ["hold"])

    def test_replay_keeps_using_frozen_package_after_source_edits(self) -> None:
        freeze = getattr(analyze_benchmark, "freeze_package", None)
        self.assertIsNotNone(freeze)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "live" / "reachreel"
            package.mkdir(parents=True)
            (package / "__init__.py").touch()
            module = package / "__main__.py"
            module.write_text(
                'import json, sys\n'
                'from pathlib import Path\n'
                'report = {"version": "frozen version"}\n'
                'if "--workspace" in sys.argv:\n'
                '    report["workdir"] = str(Path(sys.argv[sys.argv.index("--workspace") + 1]) / "job")\n'
                'print(json.dumps(report))\n',
                encoding="utf-8",
            )
            output = root / "run"
            output.mkdir()
            snapshot, revision = freeze(package, output)
            module.write_text('print("edited version")\n', encoding="utf-8")
            case = output / "case"
            replay({"source": Path("video.mp4")}, case, package_root=snapshot)
            for stage in ("analyze", "script", "preview"):
                self.assertEqual(read_json(case / f"{stage}.json")["version"], "frozen version")
            self.assertEqual(analyze_benchmark.package_revision(snapshot / "reachreel"), revision)

    def test_replay_commands_use_the_public_cli_with_case_config(self) -> None:
        def parse_command(command: list[str], **options) -> CompletedProcess[str]:
            cmd_name, rest = _extract_subcommand(command[3:])
            rest = [tok for tok in rest if tok != "--json"]
            cli, runtime = build_cli()
            try:
                cmd = cli.get_command(click.Context(cli), cmd_name)
                if cmd is None:
                    self.fail(f"Unknown benchmark command {cmd_name}")
                self.assertIsNotNone(cmd)
            finally:
                runtime.close()
            self.assertIn("--config-path", rest)
            self.assertEqual(Path(rest[rest.index("--config-path") + 1]), Path("bench.toml"))
            if cmd_name == "analyze":
                idx = rest.index("--workspace")
                self.assertEqual(Path(rest[idx + 1]), case)
                return CompletedProcess(command, 0, json.dumps({"workdir": str(job)}), "")
            self.assertEqual(Path(rest[0]), job.resolve())
            return CompletedProcess(command, 0, "{}", "")

        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder) / "case"
            job = case / "video_20261203_123456"
            with patch("scripts.analyze_benchmark.run", side_effect=parse_command) as run_command:
                replay(
                    {"source": Path("video.mp4"), "config": Path("bench.toml")},
                    case,
                    package_root=Path(folder),
                )
            self.assertEqual(run_command.call_count, 3)

    def test_two_confirmations_of_one_occurrence_count_as_a_duplicate(self) -> None:
        action = {"text": "The knife cuts the apple.", "start": 1.0, "end": 1.5, "cut_evidence": {}}
        event = {"id": "first", "active": [1.1, 1.4], "start": [1.0, 1.1], "end": None}
        with tempfile.TemporaryDirectory() as folder:
            frame_map = Path(folder) / "frames.json"
            atomic_write_json(frame_map, {"input": [1.0, 1.5], "source": [11.0, 11.5]})
            label = dict(event, active=[11.1, 11.4], start=[11.0, 11.1])
            score = score_actions(
                {"map": frame_map, "label": {"events": [label]}},
                [{"id": 1, "timed_actions": [action, action]}],
                None,
            )
        self.assertEqual(score["events"]["first"]["status"], "ambiguous_confirmation")
        self.assertEqual(score["duplicate_confirmations"], 1)
        self.assertEqual(score["confirmations"][0]["source_range"], [11.0, 11.5])

    def test_any_protected_overlap_invalidates_a_trim(self) -> None:
        score = score_trims(
            {"protected": [[0.5, 1.0001]], "allowed": {"hold": [1.0, 4.0]}},
            [{"id": "trim", "start": 1.0, "end": 3.0}],
        )
        self.assertGreater(score["suggestions"][0]["protected_overlap_seconds"], 0)
        self.assertEqual(score["allowed_windows_missed"], ["hold"])
