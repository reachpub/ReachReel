"""Whole-video profile: parsing, sampling, wording rules, and stage caching."""
from __future__ import annotations

import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reachreel.domain.models import Scene, VideoInfo
from reachreel.domain.profile import VideoProfile
from reachreel.engines.profile import profile_frame_count, profile_timestamps
from reachreel.generation.script import (
    _evidence_rule,
    _profile_block,
    generate_script,
    resolve_narration_plan,
)
from reachreel.media.scenes import save_scenes


class VideoProfileModelTests(unittest.TestCase):
    def test_unknown_values_fall_back_to_safe_defaults(self) -> None:
        profile = VideoProfile.from_dict(
            {
                "genre": "wedding",
                "narration_strategy": "shout",
                "subject": "  a   fountain ",
                "avoid": ["restating shots", "", None],
                "summary": "A park fountain.",
            }
        )
        assert profile is not None
        self.assertEqual(profile.genre, "other")
        self.assertEqual(profile.narration_strategy, "describe_action")
        self.assertEqual(profile.subject, "a fountain")
        self.assertEqual(profile.avoid, ["restating shots"])
        self.assertTrue(profile.narrates)
        self.assertFalse(profile.observes)

    def test_an_empty_answer_is_rejected(self) -> None:
        self.assertIsNone(VideoProfile.from_dict({}))
        self.assertIsNone(VideoProfile.from_dict("scenery"))
        self.assertIsNone(VideoProfile.from_dict(None))

    def test_silent_answers_do_not_narrate(self) -> None:
        profile = VideoProfile.from_dict({"genre": "scenery", "summary": "Waves.", "narration_strategy": "silent"})
        assert profile is not None
        self.assertFalse(profile.narrates)

    def test_round_trip_through_dict(self) -> None:
        profile = VideoProfile(
            genre="scenery",
            subject="a fountain",
            viewer="someone scrolling",
            intent="slow down",
            tone="calm",
            narration_strategy="observe",
            avoid=["bright exclamations"],
            summary="A park fountain.",
            editorial_focus="Sunlight across the water.",
            editing_approach="scenic",
            language_style="lyrical",
            editorial_reason="The spray and the sunlight carry the scene.",
        )
        self.assertEqual(VideoProfile.from_dict(profile.to_dict()), profile)


class ProfileSamplingTests(unittest.TestCase):
    def test_frame_count_stays_between_six_and_twelve(self) -> None:
        self.assertEqual(profile_frame_count(0.0), 6)
        self.assertEqual(profile_frame_count(5.0), 6)
        self.assertEqual(profile_frame_count(60.0), 10)
        self.assertEqual(profile_frame_count(600.0), 12)

    def test_timestamps_are_evenly_spaced_and_inside_the_source(self) -> None:
        times = profile_timestamps(60.0, 6)
        self.assertEqual(len(times), 6)
        self.assertTrue(all(0.0 < value < 60.0 for value in times))
        gaps = [second - first for first, second in itertools.pairwise(times)]
        self.assertLess(max(gaps) - min(gaps), 0.01)
        self.assertEqual(profile_timestamps(0.0, 6), [])


class ProfileWordingTests(unittest.TestCase):
    def test_observation_profiles_replace_the_copy_the_scene_rule(self) -> None:
        observe = VideoProfile.from_dict(
            {"genre": "scenery", "summary": "A park fountain.", "narration_strategy": "observe"}
        )
        literal = _evidence_rule(None, "en")
        self.assertIn("Copy scene descriptions", literal)
        observation = _evidence_rule(observe, "en")
        self.assertNotEqual(observation, literal)
        self.assertIn("the picture plainly shows", observation)

    def test_profile_block_reports_the_decision(self) -> None:
        profile = VideoProfile.from_dict(
            {
                "genre": "scenery",
                "subject": "a park fountain",
                "tone": "calm",
                "narration_strategy": "observe",
                "avoid": ["restating every shot"],
                "summary": "A park fountain.",
            }
        )
        block = _profile_block(profile, "en")
        self.assertIn("a park fountain", block)
        self.assertIn("observation", block)
        self.assertIn("Never do this", block)
        self.assertEqual(_profile_block(None, "en"), "")


class _StubClient:
    model = "stub"

    def __init__(self, *answers: str) -> None:
        self.answers = iter(answers)
        self.prompts: list[str] = []

    def chat(self, messages: list[dict], **_kwargs) -> str:
        self.prompts.append(json.dumps(messages, ensure_ascii=False))
        return next(self.answers, "[]")


def _scenes() -> list[Scene]:
    return [Scene(1, 0.0, 10.0, summary="A fountain sprays water over a park lake.")]


class ProfileScriptTests(unittest.TestCase):
    def test_automatic_wording_guidance_and_explicit_override(self) -> None:
        profile = VideoProfile(
            genre="city", subject="A fountain", narration_strategy="observe",
            editing_approach="urban_observation", language_style="dry_humor",
            editorial_reason="A little fountain draws a crowd.",
        )
        for style, expected in (("", "understated quip"), ("Formal brief chosen by the creator", "Formal brief chosen")):
            with self.subTest(style=style):
                client = _StubClient("[]")
                generate_script(_scenes(), duration=10, client=client, style=style, profile=profile,
                                content_language="en", oral_polish=False)
                self.assertIn(expected, client.prompts[0])
                self.assertIn(profile.editorial_reason, client.prompts[0])
                self.assertIn("Look across all scenes", client.prompts[0])
                self.assertIn("Each segment uses scene_ids and text", client.prompts[0])
                if style:
                    self.assertNotIn("understated quip", client.prompts[0])

    def test_silent_footage_writes_no_narration(self) -> None:
        client = _StubClient('[{"scene_ids": [1], "text": "The fountain sprays."}]')
        profile = VideoProfile.from_dict(
            {"genre": "scenery", "summary": "Waves on a beach.", "narration_strategy": "silent"}
        )
        segments = generate_script(
            _scenes(), duration=10.0, client=client, style="", profile=profile,
            content_language="en", cps=14.5,
        )
        self.assertEqual(segments, [])
        self.assertEqual(client.prompts, [])

    def test_observation_narration_reaches_the_prompt_and_survives_review(self) -> None:
        claim = "The spray catches the light."
        fact = "Sunlight glints on the fountain spray."
        client = _StubClient(
            json.dumps([{"scene_ids": [1], "text": claim}]),
            json.dumps([{"id": 1, "evidence": [], "paraphrases": [{"claim": claim[:-1], "fact": fact}]}]),
            '[{"id": 1, "supported": true}]',
        )
        profile = VideoProfile(genre="scenery", summary="A park fountain.", narration_strategy="observe",
                               editorial_focus="Light on the water")
        scenes = _scenes()
        scenes[0].details = [fact]
        with patch("reachreel.generation.script._short_action_lines") as fill_actions:
            segments = generate_script(
                scenes, duration=10.0, client=client, style="", profile=profile,
                content_language="en", oral_polish=False, cps=14.5,
            )
        self.assertEqual([segment.text for segment in segments], [claim])
        fill_actions.assert_not_called()
        self.assertIn("Light on the water", client.prompts[0])
        self.assertIn("leave incidental movement", client.prompts[0])

    def test_overlong_contextual_draft_retries_with_a_short_grounded_line(self) -> None:
        claim = "The spray catches the light."
        fact = "Sunlight glints on the fountain spray."
        client = _StubClient(
            '[{"scene_ids": [1], "text": "The fountain spray catches the bright afternoon sunlight and shimmers steadily across the entire park lake."}]',
            '[{"id": 1, "clauses": [1]}]',
            json.dumps([{"scene_ids": [1], "text": claim}]),
            json.dumps([{"id": 1, "evidence": [], "paraphrases": [{"claim": claim[:-1], "fact": fact}]}]),
            '[{"id": 1, "supported": true}]',
        )
        scene = Scene(1, 0.0, 10.0, summary="A park fountain.", details=[fact])
        profile = VideoProfile(genre="scenery", summary=scene.summary, narration_strategy="observe")
        segments = generate_script([scene], duration=10.0, client=client, style="", profile=profile,
                                   content_language="en", cps=14.5, oral_polish=False)
        self.assertEqual([segment.text for segment in segments], [claim])
        self.assertIn("one short spoken sentence", client.prompts[2])
        self.assertIn("the picture plainly shows", client.prompts[0])

    def test_travel_does_not_fall_back_to_action_copy_when_grounding_fails(self) -> None:
        profile = VideoProfile(genre="travel", summary="A park visit.", narration_strategy="narrate")
        client = _StubClient('[{"scene_ids": [1], "text": "This fountain was built in 1782."}]', "[]")
        with patch("reachreel.generation.script._fallback_segments") as fallback:
            segments = generate_script(
                _scenes(), duration=10.0, client=client, style="", profile=profile,
                content_language="en", oral_polish=False, cps=14.5,
            )
        self.assertEqual(segments, [])
        fallback.assert_not_called()

    def test_short_observation_cites_a_fitting_line_on_first_request(self) -> None:
        profile = VideoProfile(genre="scenery", narration_strategy="observe")
        for brief in ("", "Describe the fountain"):
            client = _StubClient('[{"evidence_id":"1:1"}]')
            with patch.object(client, "chat", wraps=client.chat) as send:
                result = generate_script(_scenes(), duration=10, client=client, style="", profile=profile,
                                         brief=brief, content_language="en", cps=20)
            self.assertEqual([s.text for s in result], [_scenes()[0].summary])
            send.assert_called_once()
            if brief:
                self.assertNotIn("response_schema", send.call_args.kwargs)
            else:
                schema = send.call_args.kwargs["response_schema"]
                self.assertEqual(schema["items"]["properties"]["evidence_id"]["enum"], ["1:1"])

    def test_action_selection_is_scoped_to_short_automatic_drafts(self) -> None:
        profile = VideoProfile(genre="craft", narration_strategy="describe_action")
        for duration, style, constrained in [(18, "", True), (24, "", False), (18, "Explain it", False)]:
            client = _StubClient('[{"evidence_id":"1:1"}]')
            with patch.object(client, "chat", wraps=client.chat) as send:
                generate_script(_scenes(), duration=duration, client=client, style=style, profile=profile,
                                content_language="en", cps=15)
            self.assertEqual("response_schema" in send.call_args_list[0].kwargs, constrained)

    def test_short_demonstration_selects_one_concept_without_rewriting(self) -> None:
        profile = VideoProfile(genre="education", narration_strategy="inform")
        client = _StubClient('[{"evidence_id":"1:1"}]')
        result = generate_script(_scenes(), duration=17, client=client, style="", profile=profile,
                                 content_language="en", cps=15)
        self.assertIn("main concept", client.prompts[0])
        self.assertEqual(len(client.prompts), 1)
        self.assertEqual(result[0].text, _scenes()[0].summary)

    def test_editorial_recovery_only_selects_existing_fitting_observations(self) -> None:
        profile = VideoProfile(genre="scenery", narration_strategy="observe")
        for pick, accepted in [("1:1", True), ("9:9", False), (1, False), ("skip", False)]:
            client = _StubClient("", json.dumps({"pick": pick}))
            result = generate_script(_scenes(), duration=10, client=client, style="", profile=profile,
                                     content_language="en", oral_polish=False, cps=20)
            self.assertEqual([s.text for s in result], [_scenes()[0].summary] if accepted else [])
            self.assertEqual(len(client.prompts), 2)

    def test_small_local_writer_context_never_truncates_long_requests(self) -> None:
        from reachreel.engines.vlm import OllamaClient

        with patch("urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = (
                b'{"message":{"content":"ok"},"choices":[{"message":{"content":"ok"}}]}'
            )
            client = OllamaClient("http://localhost:11434", "qwen3:30b-instruct", direct_answer=True)
            seen = set()
            for size in (50, 18000):
                client.chat([{"role": "user", "content": "x" * size}])
                body = json.loads(send.call_args.args[0].data)
                seen.add(body.get("options", {}).get("num_ctx"))
                self.assertEqual(len(body["messages"][0]["content"]), size)
                self.assertNotIn("think", body)
            self.assertEqual(seen, {client._num_ctx})

    def test_native_text_request_uses_configured_ollama_model_without_thinking(self) -> None:
        from reachreel.engines.vlm import OllamaClient

        with patch("urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = (
                b'{"message":{"content":"{}"},"done_reason":"stop"}'
            )
            client = OllamaClient("http://localhost:11434", "qwen3.5:9b", direct_answer=True)
            schema = {"type": "object"}
            self.assertEqual(client.chat([{"role": "user", "content": "Test"}], response_schema=schema), "{}")
            req = send.call_args.args[0]
            self.assertEqual(req.full_url, "http://localhost:11434/api/chat")
            body = json.loads(req.data)
            self.assertIs(body["think"], False)
            self.assertEqual(body["model"], client.model)
            self.assertEqual(body["format"], schema)

    def test_scenic_plan_uses_less_of_the_speaking_time(self) -> None:
        timing = {"duration": 60, "cps": 14.5, "density": 0.62, "start_offset": 0.7, "tail_padding": 0.8}
        observation = resolve_narration_plan(VideoProfile(narration_strategy="observe"), **timing)
        demonstration = resolve_narration_plan(VideoProfile(narration_strategy="describe_action"), **timing)
        self.assertLess(observation.target_chars, demonstration.target_chars)
        self.assertLess(observation.suggested_segments, demonstration.suggested_segments)


class _StubPipeline:
    """Minimal stand-in so the profile stage can run without FFmpeg or Ollama."""


class ProfileStageTests(unittest.TestCase):
    def test_the_stage_caches_an_unavailable_answer_and_reuses_a_saved_one(self) -> None:
        from unittest.mock import patch

        from reachreel.core.config import Settings
        from reachreel.pipeline.orchestrator import Pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video-bytes")
            workdir = root / "job"
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir)
            pipeline._info = VideoInfo(str(video), 12.0, 1080, 1920, 30.0, False)
            with (
                patch.object(Pipeline, "load_video", return_value=pipeline._info),
                patch("reachreel.pipeline.orchestrator.sample_source_frames",
                      return_value=[(1.0, b"\xff\xd8jpeg")]),
                patch("reachreel.pipeline.orchestrator.analyze_profile", return_value=None),
            ):
                self.assertIsNone(pipeline.prepare_profile())
            saved = json.loads((workdir / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "unavailable")
            self.assertTrue(saved["inputs_key"])
            # The unavailable answer is remembered, so the model is not called again.
            with patch("reachreel.pipeline.orchestrator.analyze_profile") as analyze:
                self.assertIsNone(pipeline.prepare_profile())
            analyze.assert_not_called()

    def test_a_saved_profile_is_reused_until_the_inputs_change(self) -> None:
        from unittest.mock import patch

        from reachreel.core.config import Settings
        from reachreel.pipeline.orchestrator import Pipeline

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"video-bytes")
            workdir = root / "job"
            pipeline = Pipeline(video, Settings(content_language="en"), workdir=workdir)
            info = VideoInfo(str(video), 12.0, 1080, 1920, 30.0, False)
            scenes = [Scene(1, 0.0, 12.0, summary="A fountain.")]
            save_scenes(workdir / "scenes.json", info, scenes)
            profile = VideoProfile(genre="scenery", summary="A park fountain.", narration_strategy="observe")
            with (
                patch.object(Pipeline, "load_video", return_value=info),
                patch("reachreel.pipeline.orchestrator.sample_source_frames",
                      return_value=[(1.0, b"\xff\xd8jpeg")]),
                patch("reachreel.pipeline.orchestrator.analyze_profile", return_value=profile),
            ):
                self.assertEqual(pipeline.prepare_profile(), profile)
            reused = Pipeline(video, Settings(content_language="en"), workdir=workdir)
            with (
                patch.object(Pipeline, "load_video", return_value=info),
                patch("reachreel.pipeline.orchestrator.analyze_profile") as analyze,
            ):
                self.assertEqual(reused.prepare_profile(), profile)
            analyze.assert_not_called()
            self.assertEqual(reused.load_profile(), profile)


if __name__ == "__main__":
    unittest.main()
