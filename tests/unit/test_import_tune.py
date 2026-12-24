"""Unit tests for reachreel import, reachreel edit, and XML/FCPXML round-trip."""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import call, patch

import click

from reachreel.cli.root import build_cli, main
from reachreel.core.config import Settings
from reachreel.core.util import atomic_write_json, read_json
from reachreel.domain.cuts import build_keep_cuts
from reachreel.domain.models import NarrationSegment
from reachreel.i18n import set_language
from reachreel.media.edit_export import (
    _AudioFormat,
    _SegmentClip,
    _Timeline,
    _VideoClip,
    _write_fcpxml,
    _write_xmeml,
)
from reachreel.media.edit_import import parse_timeline_xml
from reachreel.media.scene_changes import RegisteredTail
from reachreel.pipeline.orchestrator import MANIFEST_SCHEMA_VERSION, Pipeline, workdir_status


def _seed_workdir(root: Path) -> tuple[Path, Path]:
    video = root / "clip.mp4"
    video.write_bytes(b"fake-video-bytes")
    workdir = root / "job"
    workdir.mkdir()

    scenes_data = {
        "video": {
            "path": str(video),
            "duration": 20.0,
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "has_audio": True,
        },
        "scenes": [
            {"id": 1, "start": 0.0, "end": 5.0, "summary": "Opening"},
            {"id": 2, "start": 5.0, "end": 12.0, "summary": "Middle"},
            {"id": 3, "start": 12.0, "end": 20.0, "summary": "Ending"},
        ],
    }
    atomic_write_json(workdir / "scenes.json", scenes_data)

    script_data = {
        "content_language": "en",
        "segments": [
            {"id": 1, "scene_ids": [1], "text": "Opening line."},
            {"id": 2, "scene_ids": [2], "text": "Middle line."},
            {"id": 3, "scene_ids": [3], "text": "Ending line."},
        ],
    }
    atomic_write_json(workdir / "script.json", script_data)
    atomic_write_json(
        workdir / "timeline.json",
        {
            "segments": [
                {"id": 1, "scene_ids": [1], "text": "Opening line.", "audio_path": "tts/seg_001.wav", "duration": 2.0, "start": 0.4, "end": 2.4},
                {"id": 2, "scene_ids": [2], "text": "Middle line.", "audio_path": "tts/seg_002.wav", "duration": 2.0, "start": 5.0, "end": 7.0},
                {"id": 3, "scene_ids": [3], "text": "Ending line.", "audio_path": "tts/seg_003.wav", "duration": 2.0, "start": 12.0, "end": 14.0},
            ]
        },
    )
    (workdir / "narration.wav").write_bytes(b"fake-narration")
    (workdir / "subtitles.srt").write_text(
        "1\n00:00:00,400 --> 00:00:02,400\nOpening line.\n",
        encoding="utf-8",
    )
    (workdir / "mix.wav").write_bytes(b"fake-mix")
    (workdir / "final.mp4").write_bytes(b"fake-final")

    atomic_write_json(
        workdir / "profile.json",
        {
            "schema_version": 1,
            "inputs_key": "p1",
            "profile": {
                "genre": "scenery",
                "subject": "a harbor",
                "narration_strategy": "observe",
                "summary": "A calm harbor.",
            },
        },
    )

    pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "video": scenes_data["video"],
        "workdir": str(workdir),
        "output": str(workdir / "final.mp4"),
        "settings": {
            "vision_model": "qwen3-vl:8b-instruct",
            "llm_model": "qwen3:30b-instruct",
            "tts_engine": "say",
            "voice": "Samantha",
            "subtitle_model": "none",
            "burned_subtitles": False,
        },
        "settings_snapshot": {"content_language": "en", "tts_engine": "say"},
        "artifact_inputs": {
            "profile": pipeline.stage_inputs.capture("profile"),
            "vlm": pipeline.stage_inputs.capture("vlm"),
            "tts": pipeline.stage_inputs.capture("tts"),
            "subtitles": pipeline.stage_inputs.capture("subtitles"),
            "mix": pipeline.stage_inputs.capture("mix"),
            "render": {
                **pipeline.stage_inputs.capture("render"),
                "output": pipeline.stage_inputs.rendered_key(),
            },
        },
        "qa": {"status": "pass", "summary": {"pass": 1, "warn": 0, "fail": 0}},
    }
    atomic_write_json(workdir / "manifest.json", manifest)
    atomic_write_json(
        workdir / "qa.json",
        {"summary": {"pass": 1, "warn": 0, "fail": 0}, "checks": [{"id": str(i), "status": "pass", "message": "ok"} for i in range(1)]},
    )
    return video, workdir


class TimelineXmlRoundTripTest(unittest.TestCase):
    def _sample_timeline(self, root: Path) -> _Timeline:
        fmt = _AudioFormat(rate=48000, channels=1, depth=16)
        return _Timeline(
            video=root / "video.mp4",
            narration=root / "narration.wav",
            width=1920,
            height=1080,
            fps=Fraction(30),
            video_frames=600,
            sequence_frames=390,
            audio_frames=390,
            audio_duration=Fraction(13),
            narration_audio=fmt,
            embedded_audio=_AudioFormat(rate=48000, channels=2, depth=16),
            video_clips=(
                _VideoClip(timeline_start=0, timeline_end=240, source_in=60, source_out=300),
                _VideoClip(timeline_start=240, timeline_end=390, source_in=450, source_out=600),
            ),
            segment_clips=(
                _SegmentClip(
                    id=1,
                    name="seg_001.wav",
                    path=root / "segments" / "seg_001.wav",
                    start_frame=30,
                    frames=60,
                    duration=Fraction(2),
                    fmt=fmt,
                ),
                _SegmentClip(
                    id=3,
                    name="seg_003.wav",
                    path=root / "segments" / "seg_003.wav",
                    start_frame=270,
                    frames=60,
                    duration=Fraction(2),
                    fmt=fmt,
                ),
            ),
        )

    def test_xmeml_and_fcpxml_round_trip(self) -> None:
        existing = [
            NarrationSegment(id=1, scene_ids=[1], text="A"),
            NarrationSegment(id=2, scene_ids=[2], text="B"),
            NarrationSegment(id=3, scene_ids=[3], text="C"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tl = self._sample_timeline(root)
            xmeml_path = root / "timeline.xml"
            fcpxml_path = root / "timeline.fcpxml"
            _write_xmeml(xmeml_path, tl)
            _write_fcpxml(fcpxml_path, tl)

            for path, fmt_name in ((xmeml_path, "xmeml"), (fcpxml_path, "fcpxml")):
                plan = parse_timeline_xml(path, source_duration=20.0, existing_segments=existing)
                self.assertEqual(plan.source_format, fmt_name)
                self.assertTrue(plan.cuts_changed)
                self.assertIsNotNone(plan.cuts)
                assert plan.cuts is not None
                self.assertEqual(
                    [(c.start, c.end) for c in plan.cuts.clips],
                    [(2.0, 10.0), (15.0, 20.0)],
                )
                self.assertEqual(plan.segment_starts, {1: 1.0, 3: 9.0})
                self.assertEqual(plan.disabled_segment_ids, [2])
                self.assertEqual(plan.warnings, [])

    def test_unsupported_nle_features_emit_warnings(self) -> None:
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.9">
  <resources>
    <format id="r1" frameDuration="1/30s" width="1920" height="1080"/>
    <asset id="r2" name="video.mp4" start="0s" duration="10s" hasVideo="1" format="r1"/>
    <asset id="r3" name="seg_001.wav" start="0s" duration="2s" hasAudio="1"/>
  </resources>
  <event name="ReachReel"><project name="ReachReel">
    <sequence format="r1" duration="10s">
      <spine>
        <asset-clip ref="r2" name="video.mp4" offset="0s" start="0s" duration="5s">
          <asset-clip ref="r3" name="seg_001.wav" lane="-1" offset="1.5s" start="0s" duration="2s">
            <adjust-volume amount="+2.5dB"/>
          </asset-clip>
        </asset-clip>
        <transition name="Cross Dissolve" offset="4.5s" duration="1s"/>
        <asset-clip ref="r2" name="video.mp4" offset="5s" start="5s" duration="5s"/>
      </spine>
    </sequence>
  </project></event>
</fcpxml>
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edited.fcpxml"
            path.write_text(xml_text, encoding="utf-8")
            plan = parse_timeline_xml(
                path,
                source_duration=10.0,
                existing_segments=[NarrationSegment(id=1, scene_ids=[1], text="A")],
            )
            self.assertEqual(plan.segment_starts, {1: 1.5})
            self.assertEqual(plan.segment_gains, {1: 2.5})
            self.assertTrue(any("transition" in w.lower() for w in plan.warnings))

    def test_xmeml_uses_clip_fps_and_skips_disabled_video_clips(self) -> None:
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence id="seq">
    <name>ReachReel</name>
    <duration>300</duration>
    <rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate>
    <media>
      <video>
        <track>
          <clipitem id="v1">
            <name>video.mp4</name>
            <enabled>FALSE</enabled>
            <start>0</start><end>60</end><in>0</in><out>120</out>
            <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
          </clipitem>
          <clipitem id="v2">
            <name>video.mp4</name>
            <enabled>TRUE</enabled>
            <start>60</start><end>240</end><in>120</in><out>480</out>
            <rate><timebase>60</timebase><ntsc>FALSE</ntsc></rate>
          </clipitem>
        </track>
      </video>
    </media>
  </sequence>
</xmeml>
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edited.xml"
            path.write_text(xml_text, encoding="utf-8")
            plan = parse_timeline_xml(path, source_duration=10.0, existing_segments=[])
            self.assertTrue(plan.cuts_changed)
            assert plan.cuts is not None
            # Disabled clip v1 is skipped; v2 uses 60fps -> 120/60=2.0s to 480/60=8.0s.
            self.assertEqual([(c.start, c.end) for c in plan.cuts.clips], [(2.0, 8.0)])


class ImportAndTunePipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        # Warnings are localized; pin the language so an earlier CLI test cannot change it.
        set_language("en")

    def test_suggest_cuts_protects_repeated_contact_for_the_same_pair_pending_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            path = workdir / "scenes.json"
            data = read_json(path)
            scene = data["scenes"][-1]
            scene["timed_actions"] = [{"text": "The hand moves.", "start": 12.4, "end": 13.2,
                                       "from_frame": 1, "to_frame": 2,
                                       "motion_evidence": {"before": 12.4, "after": 13.2}}]
            pencil, wood = (100, 100, 240, 300), (200, 240, 600, 600)
            times = [15.0, 16.0]
            scene["entities"] = [{"id": name, "kind": "object", "label": name,
                                  "observations": [{"time": time, "box": box} for time in times]}
                                 for name, box in (("pencil", pencil), ("wood", wood))]
            event = {"text": "A pencil marks the wood.", "start": 14.8, "end": 16.3,
                     "participants": [{"entity_id": "pencil", "role": "tool"}, {"entity_id": "wood", "role": "affected"}],
                     "contact_observations": [{"time": time, "tool_id": "pencil", "affected_id": "wood",
                                               "point": [220, 270]} for time in times]}
            scene["entity_event_candidates"] = [event]
            atomic_write_json(path, data)
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            with (patch("reachreel.pipeline.orchestrator.detect_stationary_edge",
                        side_effect=lambda _video, low, high, **kw: None if kw["leading"] else (low, high)),
                  patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True)):
                tail, = pipeline.suggest_cuts()["cut_suggestions"]
                self.assertEqual((tail["start"], tail["end"]), (17.0, 20.0))
                self.assertEqual(tail["evidence"]["protected_interaction_reviews"], [[15.0, 16.0]])

                event["contact_observations"][1]["tool_id"] = "idle drill"
                atomic_write_json(path, data)
                tail, = pipeline.suggest_cuts()["cut_suggestions"]
                self.assertEqual(tail["start"], 14.2)
                self.assertNotIn("protected_interaction_reviews", tail["evidence"])
    def test_suggest_cuts_keeps_action_context_and_reports_linked_narration_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            scenes_path = workdir / "scenes.json"
            data = read_json(scenes_path)
            data["scenes"][0]["timed_actions"] = [{
                "text": "The tool comes to rest.", "start": 3.3, "end": 4.2, "from_frame": 1, "to_frame": 2,
                "placement_evidence": {"support": "board", "rest_confirmed_at": 4.35},
                "refinement": {"start": {"before": 3.2, "after": 3.3, "evidence": "The tool starts descending."}},
            }]
            atomic_write_json(scenes_path, data)
            script = (workdir / "script.json").read_bytes()
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            with (
                patch("reachreel.pipeline.orchestrator.detect_stationary_edge", return_value=(0.0, 2.7)) as evidence,
                patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True),
            ):
                result = pipeline.suggest_cuts()
            evidence.assert_called_once()
            proposal, = result["cut_suggestions"]
            self.assertEqual((proposal["start"], proposal["end"], proposal["seconds_saved"]), (0.0, 2.2, 2.2))
            self.assertEqual(proposal["evidence"]["protected_action"], [3.2, 4.35])
            self.assertEqual(proposal["narration_segment_ids"], [1])
            self.assertEqual((workdir / "script.json").read_bytes(), script)
            self.assertFalse((workdir / "cuts.json").exists())

    def test_suggest_cuts_keeps_full_gradual_transition_intervals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            path = workdir / "scenes.json"
            data = read_json(path)
            data["scenes"][0].update(
                timed_actions=[{
                    "text": "A subject moves.", "start": 3.3, "end": 4.2, "from_frame": 1, "to_frame": 2,
                    "motion_evidence": {"before": 3.3, "after": 4.2},
                }],
            )
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            for kind in ("dissolve", "fade_from_black", "fade_to_black"):
                with self.subTest(kind=kind):
                    data["scenes"][0]["picture_changes"] = [
                        {"time": 2.3, "kind": kind, "start": 2.0, "end": 2.6, "fit_error": .02},
                    ]
                    atomic_write_json(path, data)
                    with (
                        patch("reachreel.pipeline.orchestrator.detect_stationary_edge", return_value=(0.0, 1.46)) as scan,
                        patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True),
                    ):
                        suggestion, = pipeline.suggest_cuts()["cut_suggestions"]
                    self.assertEqual(scan.call_args.args[1:3], (0.0, 1.5))
                    self.assertEqual(suggestion["end"], .96)
                    self.assertEqual(suggestion["evidence"]["protected_picture_changes"], [[2.0, 2.6]])

    def test_suggest_tail_can_use_a_confirmed_action_across_an_analysis_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            path = workdir / "scenes.json"
            data = read_json(path)
            _, middle, tail = data["scenes"]
            middle.update(end=16.0, source_end_kind="analysis_window", timed_actions=[{
                "text": "A subject moves.", "start": 13.0, "end": 15.0, "from_frame": 1, "to_frame": 2,
                "motion_evidence": {"before": 13.0, "after": 15.0},
            }])
            tail.update(start=16.0, source_start_kind="analysis_window")
            atomic_write_json(path, data)
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            with (
                patch("reachreel.pipeline.orchestrator.detect_stationary_edge", return_value=(17.0, 19.967)) as scan,
                patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True),
            ):
                suggestion, = pipeline.suggest_cuts()["cut_suggestions"]
                self.assertEqual(scan.call_args.args[1:3], (15.5, 20.0))
                self.assertEqual([suggestion["start"], suggestion["end"]], [17.5, 20.0])
                self.assertEqual(suggestion["evidence"]["protected_action"], [13.0, 15.0])
                self.assertEqual(suggestion["narration_segment_ids"], [3])

                middle["source_end_kind"] = tail["source_start_kind"] = "picture_change"
                atomic_write_json(path, data)
                scan.reset_mock()
                self.assertEqual(pipeline.suggest_cuts()["cut_suggestions"], [])
                scan.assert_not_called()

    def test_registered_tail_requires_a_terminal_supported_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            path = workdir / "scenes.json"
            data = read_json(path)
            tail = data["scenes"][-1]
            action = {"text": "The tool comes to rest.", "start": 16.0, "end": 17.0,
                      "from_frame": 1, "to_frame": 2, "placement_evidence": {"support": "board", "rest_confirmed_at": 17.2}}
            tail["timed_actions"] = [action]
            atomic_write_json(path, data)
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            with (
                patch("reachreel.pipeline.orchestrator.detect_stationary_edge", return_value=None),
                patch("reachreel.pipeline.orchestrator.registered_stationary_tail",
                      return_value=RegisteredTail((17.72, 19.96), 7.5, 59, 2)) as registered,
                patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True),
            ):
                suggestion, = pipeline.suggest_cuts()["cut_suggestions"]
                self.assertEqual(suggestion["start"], 18.22)
                self.assertEqual(suggestion["evidence"]["camera_registration"], {
                    "camera_motion_px": 7.5, "sampled_frames": 59, "layers": 2,
                })
                registered.assert_called_once()
                action.pop("placement_evidence")
                action["motion_evidence"] = {"before": 16., "after": 17.}
                atomic_write_json(path, data)
                registered.reset_mock()
                self.assertEqual(pipeline.suggest_cuts()["cut_suggestions"], [])
                registered.assert_not_called()

    def test_accept_cut_preview_selects_a_subset_and_rejects_stale_or_edited_previews(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            scenes_path, script_path = workdir / "scenes.json", workdir / "script.json"
            scenes = read_json(scenes_path)
            scenes["scenes"][0]["timed_actions"] = [{
                "text": "The tool comes to rest.", "start": 3.3, "end": 3.9, "from_frame": 1, "to_frame": 2,
                "placement_evidence": {"support": "board", "rest_confirmed_at": 4.0},
            }]
            scenes["scenes"][-1]["timed_actions"] = [{
                "text": "A subject moves.", "start": 13.0, "end": 15.0, "from_frame": 1, "to_frame": 2,
                "motion_evidence": {"before": 13.0, "after": 15.0},
            }]
            atomic_write_json(scenes_path, scenes)
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            pipeline.tune(keep_ranges=[(0.0, 7.0), (12.0, 20.0)])
            cut_path = workdir / "cuts.json"
            before = cut_path.read_bytes()
            with (
                patch("reachreel.pipeline.orchestrator.detect_stationary_edge", side_effect=lambda *_, leading, **__: (
                    (0.0, 2.7) if leading else (17.0, 19.96)
                )),
                patch("reachreel.pipeline.orchestrator.has_silent_interval", return_value=True),
            ):
                preview = pipeline.suggest_cuts()
                self.assertEqual([row["id"] for row in preview["cut_suggestions"]], ["head", "tail"])
                args = {"cut_preview": preview, "accepted_cut_ids": ["tail"]}
                dry_run = pipeline.tune(**args, dry_run=True)
                self.assertEqual(dry_run["accepted_cut_ids"], ["tail"])
                self.assertEqual(cut_path.read_bytes(), before)

                forged = json.loads(json.dumps(preview))
                forged["cut_suggestions"][1]["start"] = 14.0
                with self.assertRaisesRegex(ValueError, "no longer matches"):
                    pipeline.tune(cut_preview=forged, accepted_cut_ids=["tail"])
                script = script_path.read_bytes()
                script_path.write_text(script.decode().replace("Opening line.", "Updated line."))
                with self.assertRaisesRegex(ValueError, "script_revision"):
                    pipeline.tune(**args)
                script_path.write_bytes(script)
                saved_scenes = scenes_path.read_bytes()
                scenes["scenes"][0]["summary"] = "New analysis."
                atomic_write_json(scenes_path, scenes)
                with self.assertRaisesRegex(ValueError, "analysis_revision"):
                    pipeline.tune(**args)
                scenes_path.write_bytes(saved_scenes)
                manifest = (workdir / "manifest.json").read_bytes()
                with self.assertRaisesRegex(ValueError, "Unknown"):
                    pipeline.tune(cut_preview=preview, accepted_cut_ids=["center"])
                with self.assertRaisesRegex(ValueError, "unique"):
                    pipeline.tune(cut_preview=preview, accepted_cut_ids=["tail", "tail"])
                self.assertEqual(cut_path.read_bytes(), before)
                self.assertEqual((workdir / "manifest.json").read_bytes(), manifest)

                descriptor = os.open(workdir, os.O_RDONLY)
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with self.assertRaisesRegex(RuntimeError, "Another operation"):
                        pipeline.tune(**args)
                    self.assertEqual(cut_path.read_bytes(), before)
                finally:
                    os.close(descriptor)

                applied = pipeline.tune(**args)
                self.assertEqual(applied["cuts"]["clips"], [{"id": 1, "start": 0.0, "end": 7.0},
                                                            {"id": 2, "start": 12.0, "end": 17.5}])
                self.assertEqual(applied["seconds_saved"], 2.5)
                with self.assertRaisesRegex(ValueError, "cuts_revision"):
                    pipeline.tune(**args)
                pipeline.tune(undo=True)
                self.assertEqual(read_json(cut_path), json.loads(before))
                video.write_bytes(b"replacement-video")
                with self.assertRaisesRegex(RuntimeError, r"scenes\.json changed"):
                    pipeline.tune(**args)
                self.assertEqual(cut_path.read_bytes(), before)

    def test_trim_black_previews_and_applies_only_source_edges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            args = ["edit", str(workdir), "--trim-black-edges", "--format", "json"]
            with (
                patch("reachreel.pipeline.orchestrator.detect_black_intervals", return_value=[
                    (0, 1.5), (8, 10), (18.75, 19.967),
                ]) as detect,
                patch(
                    "reachreel.pipeline.orchestrator.preserve_edge_fade",
                    side_effect=lambda _path, boundary, _duration, *, leading: boundary,
                ) as preserve,
            ):
                for preview, expected in ((True, True), (False, True), (False, False)):
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        code = main([*args, "--preview-only"] if preview else args)
                    self.assertEqual(code, 0, stdout.getvalue())
                    result = json.loads(stdout.getvalue())
                    self.assertEqual(result["cut_suggestions"], [
                        {"start": 0.0, "end": 1.5, "reason": "leading_black"},
                        {"start": 18.75, "end": 20.0, "reason": "trailing_black"},
                    ] if expected else [])
                    self.assertEqual((workdir / "cuts.json").exists(), not preview)
                self.assertEqual(detect.call_count, 3)
                self.assertEqual(preserve.call_args_list, [
                    call(video.resolve(), 1.5, 20.0, leading=True),
                    call(video.resolve(), 18.75, 20.0, leading=False),
                ] * 3)
            self.assertEqual(read_json(workdir / "cuts.json")["clips"], [
                {"id": 1, "start": 1.5, "end": 18.75},
            ])

    def test_saved_no_bgm_survives_a_resume_that_rebuilds_mix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            settings = Settings(content_language="en")
            initial = Pipeline(video, settings, workdir=workdir)
            info = initial._saved_video_info()
            initial.run(only="probe", no_bgm=True)
            resumed = Pipeline(video, settings, workdir=workdir)
            with (
                patch.object(resumed, "load_video", return_value=info),
                patch.object(resumed, "_load_narration_inputs"),
                patch.object(resumed, "make_mix") as mix,
            ):
                resumed.run(only="mix", force_selected=False)
                mix.assert_called_once_with(bgm_file=None, no_bgm=True)

    def test_import_subtitles_marks_only_render_and_qa_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, workdir = _seed_workdir(root)
            new_srt = root / "edited.srt"
            new_srt.write_text(
                "1\n00:00:00,500 --> 00:00:02,800\nPolished opening line.\n",
                encoding="utf-8",
            )
            pipe = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            res = pipe.import_artifacts(subtitles_file=new_srt)
            self.assertTrue(res["ok"])
            self.assertEqual(res["affected_stages"], ["render", "qa"])
            self.assertIn("Polished opening line.", (workdir / "subtitles.srt").read_text(encoding="utf-8"))

    def test_import_script_md_and_bgm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, workdir = _seed_workdir(root)
            md = root / "script.md"
            md.write_text(
                "| # | Scenes | Start | End | Text | Evidence |\n"
                "|---|---|---|---|---|---|\n"
                "| 2 | 2 | 5.0 | 7.0 | Updated middle line! | Middle |\n",
                encoding="utf-8",
            )
            bgm = root / "calm.mp3"
            bgm.write_bytes(b"fake-mp3")
            pipe = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            res = pipe.import_artifacts(script_file=md, bgm_file=bgm)
            self.assertTrue(res["ok"])
            saved = read_json(workdir / "script.json")
            self.assertEqual(saved["segments"][1]["text"], "Updated middle line!")
            self.assertEqual(saved["segments"][0]["text"], "Opening line.")
            manifest = read_json(workdir / "manifest.json")
            self.assertTrue(str(manifest["bgm_source"]).endswith("bgm_calm.mp3"))
            self.assertIn("tts", res["affected_stages"])
            self.assertIn("mix", res["affected_stages"])

    def test_tune_segment_cuts_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, workdir = _seed_workdir(root)
            pipe = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)

            res = pipe.tune(
                segment_id=2,
                text="Tuned middle line.",
                voice="Serena",
                speed=1.1,
                start=6.25,
                gain_db=2.0,
            )
            self.assertTrue(res["ok"])
            self.assertIn("tts", res["affected_stages"])
            saved = read_json(workdir / "script.json")
            seg2 = saved["segments"][1]
            self.assertEqual(seg2["text"], "Tuned middle line.")
            self.assertEqual(seg2["voice"], "Serena")
            self.assertEqual(seg2["speed"], 1.1)
            self.assertEqual(seg2["start_override"], 6.25)
            self.assertEqual(seg2["gain_db"], 2.0)

            # Cut out scene 1 (0-5s) -> segment 1 should be auto-disabled.
            res_cut = pipe.tune(cut_ranges=[(0.0, 5.0)])
            self.assertTrue((workdir / "cuts.json").is_file())
            self.assertTrue(any("Auto-disabled" in w for w in res_cut["warnings"]))
            saved_after_cut = read_json(workdir / "script.json")
            self.assertFalse(saved_after_cut["segments"][0]["enabled"])
            status = workdir_status(workdir)
            self.assertIsNotNone(status["cuts"])
            self.assertEqual(status["cuts"]["edited_duration"], 15.0)

            # Undo restores pre-cut state and removes cuts.json.
            res_undo = pipe.tune(undo=True)
            self.assertTrue(res_undo["ok"])
            self.assertFalse((workdir / "cuts.json").is_file())
            restored = read_json(workdir / "script.json")
            self.assertTrue(restored["segments"][0].get("enabled", True))
            self.assertEqual(restored["segments"][1]["text"], "Tuned middle line.")

    def test_cuts_disable_a_line_only_when_its_last_confirmed_action_is_lost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, workdir = _seed_workdir(root)
            scene_path, script_path = workdir / "scenes.json", workdir / "script.json"
            scenes = read_json(scene_path)
            line = "The knife cuts into the held food."
            scenes["scenes"][1].update(actions=[line], timed_actions=[
                {"text": line, "start": start, "end": start + .5, "onset": "blade_contact",
                 "from_frame": 1, "to_frame": 2, "cut_evidence": {"before": start - .1, "after": start + .1}}
                for start in (6.0, 8.0)
            ])
            atomic_write_json(scene_path, scenes)
            script = read_json(script_path)
            script["segments"][1]["text"] = line
            script["segments"].append({"id": 4, "scene_ids": [2], "text": "There is a wooden board."})
            atomic_write_json(script_path, script)
            pipe = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)

            one_pass = pipe.tune(cut_ranges=[(5.8, 6.7)], dry_run=True)
            self.assertEqual(one_pass["narration_evidence_lost"], [])
            ranges = [(0.0, 5.8), (6.0, 7.8), (8.0, 20.0)]
            preview = pipe.tune(keep_ranges=ranges, dry_run=True)
            self.assertEqual(preview["narration_evidence_lost"], [{
                "segment_id": 2,
                "claims": [{"claim": line.rstrip(".").lower(), "source_ranges": [
                    {"scene_id": 2, "start": 5.9, "end": 6.5},
                    {"scene_id": 2, "start": 7.9, "end": 8.5},
                ]}],
            }])
            self.assertEqual(read_json(script_path), script)
            self.assertFalse((workdir / "cuts.json").exists())

            whole_scene = pipe.tune(cut_ranges=[(5.0, 12.0)], dry_run=True)
            self.assertEqual(whole_scene["narration_evidence_lost"], preview["narration_evidence_lost"])

            result = pipe.tune(keep_ranges=ranges)
            self.assertEqual(result["narration_evidence_lost"], preview["narration_evidence_lost"])
            rows = read_json(script_path)["segments"]
            self.assertFalse(rows[1]["enabled"])
            self.assertTrue(rows[3].get("enabled", True))
            self.assertEqual(read_json(scene_path), scenes)

            pipe.tune(undo=True)
            self.assertEqual(read_json(script_path), script)
            cuts_file = root / "editor-cuts.json"
            atomic_write_json(cuts_file, build_keep_cuts(ranges, 20.0).to_dict())
            import_preview = pipe.import_artifacts(cuts_file=cuts_file, dry_run=True)
            self.assertEqual(import_preview["narration_evidence_lost"], preview["narration_evidence_lost"])
            imported = pipe.import_artifacts(cuts_file=cuts_file)
            self.assertEqual(imported["narration_evidence_lost"], preview["narration_evidence_lost"])
            self.assertFalse(read_json(script_path)["segments"][1]["enabled"])

    def test_cut_checks_recorded_placement_witnesses_and_discards_them_on_text_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video, workdir = _seed_workdir(Path(tmp))
            scenes_path, script_path = workdir / "scenes.json", workdir / "script.json"
            scenes = read_json(scenes_path)
            narration = "The tool comes to rest on the board."
            scenes["scenes"][1].update(summary=narration, actions=[narration], timed_actions=[{
                "text": narration, "start": 6.0, "end": 7.0, "from_frame": 1, "to_frame": 2,
                "placement_evidence": {"support": "board", "rest_confirmed_at": 7.3},
            }])
            atomic_write_json(scenes_path, scenes)
            script = read_json(script_path)
            script["segments"][1].update(text=narration, action_evidence={
                "narration": narration, "witnesses": [{
                    "claim": narration.rstrip(".").lower(), "scene_id": 2, "fact": narration,
                    "start": 6.0, "end": 7.3,
                }],
            })
            atomic_write_json(script_path, script)
            pipe = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            preview = pipe.tune(cut_ranges=[(7.2, 7.4)], dry_run=True)
            lost, = preview["narration_evidence_lost"]
            self.assertEqual(lost["segment_id"], 2)
            self.assertEqual(lost["claims"][0]["source_ranges"], [{"scene_id": 2, "start": 6.0, "end": 7.3}])
            self.assertEqual(read_json(script_path), script)
            pipe.tune(segment_id=2, text="A board is visible.", cut_ranges=[(7.2, 7.4)])
            edited = read_json(script_path)["segments"][1]
            self.assertTrue(edited.get("enabled", True))
            self.assertNotIn("action_evidence", edited)

    def test_cut_checks_both_visibility_return_witnesses_in_the_same_kept_clip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, workdir = _seed_workdir(root)
            scenes_path, script_path = workdir / "scenes.json", workdir / "script.json"
            scenes = read_json(scenes_path)
            line = "The sign reappears."
            scenes["scenes"][1].update(summary=line, details=[line, "A street is visible."], visibility={
                "target": "sign", "anchor_frame": 1, "observations": [
                    {"frame": 1, "time": 5.5, "state": "visible"},
                    {"frame": 2, "time": 6.0, "state": "occluded"},
                    {"frame": 3, "time": 7.0, "state": "reappeared"},
                    {"frame": 4, "time": 9.0, "state": "occluded"},
                    {"frame": 5, "time": 9.5, "state": "reappeared"},
                ],
            })
            atomic_write_json(scenes_path, scenes)
            script = read_json(script_path)
            script["segments"][1]["text"] = line
            atomic_write_json(script_path, script)
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir, create_dir=False)
            self.assertEqual(pipeline.tune(cut_ranges=[(6.4, 6.6)], dry_run=True)["narration_evidence_lost"], [])

            keep = [(0., 6.4), (6.6, 9.5), (9.6, 20.)]
            preview = pipeline.tune(keep_ranges=keep, dry_run=True)
            expected = [{"segment_id": 2, "claims": [{"claim": "the sign reappears", "source_ranges": [
                {"scene_id": 2, "start": 6., "end": 7.}, {"scene_id": 2, "start": 9., "end": 9.5},
            ]}]}]
            self.assertEqual(preview["narration_evidence_lost"], expected)
            self.assertEqual(read_json(script_path), script)
            self.assertEqual(pipeline.tune(keep_ranges=keep)["narration_evidence_lost"], expected)
            self.assertFalse(read_json(script_path)["segments"][1]["enabled"])
            pipeline.tune(undo=True)
            self.assertEqual(read_json(script_path), script)

            cuts_file = root / "return-cuts.json"
            atomic_write_json(cuts_file, build_keep_cuts(keep, 20.).to_dict())
            self.assertEqual(pipeline.import_artifacts(cuts_file=cuts_file, dry_run=True)["narration_evidence_lost"], expected)

    def test_cli_edit_import_cache_options_reach_video_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, workdir = _seed_workdir(root)
            custom_cache = root / "custom-cache"
            for command, method in (("edit", "tune"), ("import", "import_artifacts")):
                captured: list[tuple[str, bool, bool]] = []

                def fake_run(pipe: Pipeline, _bucket: list[tuple[str, bool, bool]] = captured, **kwargs):
                    _bucket.append((
                        pipe.settings.cache_dir,
                        pipe.settings.cache_enabled,
                        bool(kwargs.get("force_selected", True)),
                    ))
                    return pipe.output_path

                with (
                    self.subTest(command=command),
                    patch.object(Pipeline, method, return_value={}),
                    patch.object(Pipeline, "run", fake_run),
                    patch.object(Pipeline, "run_summary", return_value={"exit_code": 0}),
                    patch("reachreel.pipeline.edit_service.workdir_status", return_value={"pending_stages": ["tts"]}),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main([
                        "--cache-dir", str(custom_cache), "--no-cache",
                        command, str(workdir), "--update-video", "--format", "json",
                    ]), 0)
                    self.assertEqual(captured, [(str(custom_cache), False, False)])

    def test_edit_update_video_does_not_overwrite_edited_script_when_script_setting_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, workdir = _seed_workdir(root)
            manifest = read_json(workdir / "manifest.json")
            manifest["pending_settings_stages"] = ["script"]
            manifest["subtitle_engine"] = "none"
            atomic_write_json(workdir / "manifest.json", manifest)

            captured_kwargs: list[dict[str, object]] = []

            def fake_run(pipe: Pipeline, **kwargs):
                captured_kwargs.append(kwargs)
                return pipe.output_path

            with (
                patch.object(Pipeline, "run", fake_run),
                patch.object(Pipeline, "run_summary", return_value={"exit_code": 0, "ok": True}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = main([
                    "edit", str(workdir), "--segment-id", "1", "--text", "new-text",
                    "--update-video", "--format", "json",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(read_json(workdir / "script.json")["segments"][0]["text"], "new-text")
            self.assertEqual(len(captured_kwargs), 1)
            self.assertIs(captured_kwargs[0]["force_selected"], False)
            self.assertEqual(captured_kwargs[0]["asr_engine"], "none")

    def test_workdir_lock_contention_classified_as_busy_in_all_languages(self) -> None:
        import fcntl
        import os

        from apcore_kit.core import ModuleError

        from reachreel.capabilities import create_runtime
        from reachreel.i18n import current_language, set_language

        previous = current_language()
        self.addCleanup(set_language, previous)
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_workdir(Path(tmp).resolve())
            fd = os.open(workdir, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                runtime = create_runtime()
                try:
                    for lang in ("en", "zh-CN"):
                        with self.subTest(lang=lang):
                            set_language(lang)
                            with self.assertRaises(ModuleError) as exc_ctx:
                                runtime.call(
                                    "reel.job.edit",
                                    {"workdir": str(workdir), "segment_id": 1, "text": "Blocked"},
                                )
                            self.assertEqual(exc_ctx.exception.code, "REEL_WORKDIR_BUSY")
                            self.assertTrue(exc_ctx.exception.retryable)
                finally:
                    runtime.close()
            finally:
                os.close(fd)

    def test_cli_edit_preview_reports_the_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, workdir = _seed_workdir(Path(tmp).resolve())
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main([
                    "edit", str(workdir), "--segment-id", "1",
                    "--text", "New opening", "--preview-only", "--format", "json",
                ]), 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["dry_run"])
            self.assertEqual(read_json(workdir / "script.json")["segments"][0]["text"], "Opening line.")

    def test_cli_skip_restore_and_use_generated_voiceover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            _, workdir = _seed_workdir(Path(tmp))
            script_path = workdir / "script.json"
            original = read_json(script_path)
            audio_path = "imports/line-1.wav"
            original["segments"][0]["audio_override"] = audio_path
            atomic_write_json(script_path, original)
            edit = ["edit", str(workdir), "--segment-id", "1", "--format", "json"]

            self.assertEqual(main([*edit, "--no-enabled"]), 0)
            self.assertFalse(read_json(script_path)["segments"][0]["enabled"])

            self.assertEqual(main([*edit, "--enabled"]), 0)
            restored = read_json(script_path)["segments"][0]
            self.assertTrue(restored.get("enabled", True))
            self.assertEqual(restored["audio_override"], audio_path)

            self.assertEqual(main([*edit, "--use-generated-voiceover", "--preview-only"]), 0)
            self.assertEqual(read_json(script_path)["segments"][0]["audio_override"], audio_path)
            self.assertEqual(main([*edit, "--use-generated-voiceover"]), 0)
            self.assertNotIn("audio_override", read_json(script_path)["segments"][0])
            self.assertEqual((workdir / "final.mp4").read_bytes(), b"fake-final")

    def test_cli_import_cut_list_can_preview_then_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)
            _, workdir = _seed_workdir(root)
            cuts = build_keep_cuts([(2.0, 19.0)], 20.0).to_dict()
            cut_file = root / "editor-cuts.json"
            atomic_write_json(cut_file, cuts)
            import_cuts = ["import", str(workdir), "--cut-list-path", str(cut_file), "--format", "json"]

            self.assertEqual(main([*import_cuts, "--preview-only"]), 0)
            self.assertFalse((workdir / "cuts.json").exists())
            self.assertEqual(main(import_cuts), 0)
            self.assertEqual(read_json(workdir / "cuts.json"), cuts)
            self.assertEqual((workdir / "final.mp4").read_bytes(), b"fake-final")

    def test_cli_wiring_edit_import_resume_export(self) -> None:
        cli, runtime = build_cli()
        try:
            ctx = click.Context(cli)
            make_cmd = cli.get_command(ctx, "make")
            self.assertIsNotNone(make_cmd)
            res_ctx = make_cmd.make_context("make", ["output/job", "--subtitle-size", "52"])
            self.assertEqual(res_ctx.params["subtitle_size"], 52)
            exp_cmd = cli.get_command(ctx, "export")
            self.assertIsNotNone(exp_cmd)
            exp_ctx = exp_cmd.make_context("export", ["output/job", "--split-narration"])
            self.assertTrue(exp_ctx.params["split_narration"])
        finally:
            runtime.close()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, workdir = _seed_workdir(root)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(
                    [
                        "edit",
                        str(workdir),
                        "--segment-id",
                        "1",
                        "--segment-start",
                        "00:01.5",
                        "--voice-volume-db",
                        "-2.0",
                        "--voice-speed",
                        "0.95",
                        "--voice-instructions",
                        "Conversational",
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["affected_stages"], ["tts", "subtitles", "mix", "render", "qa"])
            self.assertNotIn("apply", payload)
            updated = read_json(workdir / "script.json")["segments"][0]
            self.assertEqual(updated["start_override"], 1.5)
            self.assertEqual(updated["gain_db"], -2.0)
            self.assertEqual(updated["speed"], 0.95)
            self.assertEqual(updated["instruct"], "Conversational")

            # Preview import via CLI.
            srt_file = root / "in.srt"
            srt_file.write_text("1\n00:00:00,200 --> 00:00:01,500\nCLI line\n", encoding="utf-8")
            saved_srt = (workdir / "subtitles.srt").read_bytes()
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                code2 = main(
                    [
                        "import",
                        str(workdir),
                        "--subtitles-path",
                        str(srt_file),
                        "--preview-only",
                        "--update-video",
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(code2, 0)
            payload2 = json.loads(buf2.getvalue())
            self.assertTrue(payload2["dry_run"])
            self.assertNotIn("apply", payload2)
            self.assertEqual(payload2["affected_stages"], ["render", "qa"])
            self.assertEqual((workdir / "subtitles.srt").read_bytes(), saved_srt)


if __name__ == "__main__":
    unittest.main()
