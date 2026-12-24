"""apcore Module implementations for the stages feature plugin."""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import make_module_error, translate_exception
from .schemas import (
    AnalyzeInput,
    CheckVideoInput,
    MixInput,
    RenderInput,
    ScriptInput,
    StageOutput,
    SubtitleInput,
    TranslateSubtitlesInput,
    VoiceoverInput,
)


def _collect_overrides(inputs: dict[str, Any]) -> dict[str, Any]:
    from reachreel.pipeline.production_service import production_overrides

    return production_overrides(inputs)


def _build_workdir_pipeline(
    workdir_raw: str,
    inputs: dict[str, Any],
    *,
    require_source: bool = False,
) -> tuple[Any, dict[str, Any]]:
    from reachreel.pipeline.context import resolve_workdir_context
    from reachreel.pipeline.orchestrator import Pipeline

    try:
        workdir, video, settings, manifest = resolve_workdir_context(
            workdir_raw,
            config_path=inputs.get("config_path"),
            overrides=_collect_overrides(inputs),
            require_source=require_source,
        )
    except Exception as exc:
        raise translate_exception(exc) from exc
    pipeline = Pipeline(video, settings, workdir=workdir, resume=True, force=False)
    bgm_source = manifest.get("bgm_source") or manifest.get("settings", {}).get("bgm")
    if bgm_source:
        pipeline.bgm_source = Path(bgm_source)
    return pipeline, manifest


class AnalyzeModule:
    input_schema = AnalyzeInput
    output_schema = StageOutput
    native_inputs = True
    description = "Run scene detection, whole-video profiling, and per-shot VLM analysis."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "analyze"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Analyze a video", inputs={"source": "/path/to/video.mp4"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.context import resolve_source_context
        from reachreel.pipeline.orchestrator import Pipeline

        overrides = _collect_overrides(inputs)
        try:
            workdir, video, settings, _ = resolve_source_context(
                inputs["source"],
                config_path=inputs.get("config_path"),
                overrides=overrides,
                workspace_override=inputs.get("workspace"),
                preview_only=False,
                require_source=True,
            )
            pipeline = Pipeline(video, settings, workdir=workdir, force=bool(inputs.get("refresh")))
            with contextlib.redirect_stdout(sys.stderr):
                elapsed = pipeline.stage_analyze()
                suggestions = pipeline.suggest_cuts() if inputs.get("suggest_cuts") else {}
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "stage": "analyze",
            "workdir": str(pipeline.workdir),
            "profile": str(pipeline.profile_path),
            "output": str(pipeline.scenes_path),
            "elapsed_seconds": elapsed,
            "quality_flags": [flag.to_dict() for flag in pipeline.quality_flags],
            **suggestions,
        }


class ScriptModule:
    input_schema = ScriptInput
    output_schema = StageOutput
    native_inputs = True
    description = "Generate or refresh the narration script from analyzed scenes."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "script"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Generate script", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        pipeline, _ = _build_workdir_pipeline(inputs["workdir"], inputs, require_source=False)
        refresh_analysis = any(
            inputs.get(key) is not None
            for key in ("ollama_url", "vision_model", "vision_workers", "vision_frames", "vision_dedup", "shot_sensitivity")
        )
        try:
            with contextlib.redirect_stdout(sys.stderr):
                pipeline.stage_script(refresh_analysis=refresh_analysis)
        except Exception as exc:
            raise translate_exception(exc) from exc
        payload: dict[str, Any] = {
            "ok": True,
            "stage": "script",
            "workdir": str(pipeline.workdir),
            "output": str(pipeline.script_path),
        }
        if pipeline.narration_status is not None:
            payload["narration_status"] = pipeline.narration_status
        return payload


class VoiceoverModule:
    input_schema = VoiceoverInput
    output_schema = StageOutput
    native_inputs = True
    description = "Synthesize narration voiceover audio and build timeline placement."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "voiceover"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Synthesize voiceover", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        pipeline, _ = _build_workdir_pipeline(inputs["workdir"], inputs, require_source=False)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                pipeline.stage_tts()
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "stage": "tts",
            "workdir": str(pipeline.workdir),
            "output": str(pipeline.timeline_path),
        }


class SubtitleModule:
    input_schema = SubtitleInput
    output_schema = StageOutput
    native_inputs = True
    description = "Generate SRT/ASS subtitles from speech alignment or TTS segment timings."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "subtitle"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Generate subtitles", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.production_service import subtitle_engine

        pipeline, manifest = _build_workdir_pipeline(inputs["workdir"], inputs, require_source=False)
        asr_engine = subtitle_engine(inputs.get("subtitle_timing"), manifest)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                pipeline.stage_subtitle(asr_engine=asr_engine)
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "stage": "subtitles",
            "workdir": str(pipeline.workdir),
            "output": str(pipeline.subtitles_path),
        }


class TranslateSubtitlesModule:
    input_schema = TranslateSubtitlesInput
    output_schema = StageOutput
    native_inputs = True
    description = "Translate the existing SRT and export a separate subtitle file for the target language."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=True)
    tags: ClassVar[list[str]] = ["plugin:stages", "subtitles", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "translate-subtitles"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Export English subtitles",
            inputs={"workdir": "/path/to/job", "target_language": "en"},
            output={"ok": True, "workdir": "/path/to/job", "output": "/path/to/job/subtitles.en.srt"},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.subtitle_translation_service import export_translated_subtitles

        try:
            output = export_translated_subtitles(
                inputs["workdir"], inputs["target_language"], config_path=inputs.get("config_path"),
            )
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {"ok": True, "workdir": str(output.parent), "output": str(output)}


class MixModule:
    input_schema = MixInput
    output_schema = StageOutput
    native_inputs = True
    description = "Mix narration, ambient audio, and background music with sidechain ducking."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "mix"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Mix audio tracks", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        pipeline, _ = _build_workdir_pipeline(inputs["workdir"], inputs, require_source=True)
        bgm_file = Path(inputs["background_music"]).expanduser() if inputs.get("background_music") else None
        no_bgm = inputs.get("bgm") is False
        try:
            with contextlib.redirect_stdout(sys.stderr):
                pipeline.stage_mix(bgm_file=bgm_file, no_bgm=no_bgm)
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "stage": "mix",
            "workdir": str(pipeline.workdir),
            "output": str(pipeline.mix_path),
        }


class RenderModule:
    input_schema = RenderInput
    output_schema = StageOutput
    native_inputs = True
    description = "Render the final narrated video with FFmpeg."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=False, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "render"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Render final video", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        pipeline, _ = _build_workdir_pipeline(inputs["workdir"], inputs, require_source=True)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                out_path = pipeline.run(only="render", burn=pipeline.settings.burn_subtitles)
        except Exception as exc:
            raise translate_exception(exc) from exc
        return {
            "ok": True,
            "stage": "render",
            "workdir": str(pipeline.workdir),
            "output": str(out_path),
            "burned_subtitles": pipeline.burned_subtitles,
        }


class CheckVideoModule:
    input_schema = CheckVideoInput
    output_schema = StageOutput
    native_inputs = True
    description = "Run final-cut QA checks and write qa.json."
    annotations = ModuleAnnotations(readonly=False, destructive=False, idempotent=True, open_world=False)
    tags: ClassVar[list[str]] = ["plugin:stages", "stage", "qa", "local"]
    metadata: ClassVar[dict[str, Any]] = {"display": {"cli": {"group": "", "alias": "check-video"}}}
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(title="Run QA checks", inputs={"workdir": "/path/to/job"}, output={"ok": True, "workdir": "/path/to/job"})
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.context import load_settings, resolve_config_path
        from reachreel.pipeline.diagnostics import _read_dict_json
        from reachreel.pipeline.qa import attach_to_manifest, run_qa

        workdir = Path(inputs["workdir"]).expanduser().resolve()
        if not workdir.is_dir():
            raise make_module_error("REEL_WORKDIR_NOT_FOUND", f"Work directory not found: {workdir}")
        overrides = None
        strict = bool(inputs.get("fail_on_warning"))
        try:
            resolved_cfg = resolve_config_path(inputs.get("config_path"), use_installed=False)
            if resolved_cfg is not None:
                manifest = _read_dict_json(workdir / "manifest.json")
                settings, _ = load_settings(
                    config_path=resolved_cfg,
                    inherited=manifest.get("settings_snapshot"),
                    use_installed=False,
                )
                overrides = settings.qa_values()
            with contextlib.redirect_stdout(sys.stderr):
                report = run_qa(workdir, strict=strict, settings_override=overrides)
                attach_to_manifest(workdir, report)
        except Exception as exc:
            raise translate_exception(exc) from exc
        data = report.to_dict()
        exit_code = report.exit_code(strict=strict)
        data.setdefault("summary", {})["exit_code"] = exit_code
        data["ok"] = exit_code == 0
        data.setdefault("workdir", str(workdir))
        return data
