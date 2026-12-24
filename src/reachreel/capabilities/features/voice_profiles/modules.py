"""apcore Module implementations for the voice_profiles feature plugin."""
from __future__ import annotations

from typing import Any, ClassVar

from apcore_kit.core import Context, ModuleAnnotations, ModuleExample

from ...errors import make_module_error
from .schemas import (
    VoiceProfileCreateInput,
    VoiceProfileDeleteInput,
    VoiceProfileListInput,
    VoiceProfileListOutput,
    VoiceProfileOutput,
    VoiceProfileShowInput,
)


def _data_root_from_inputs(inputs: dict[str, Any]) -> str:
    from reachreel.pipeline.context import ContextError, voice_library_data_root

    try:
        return voice_library_data_root(inputs.get("config_path"))
    except ContextError as exc:
        raise make_module_error(exc.code, str(exc), suggestion=exc.suggestion) from exc


class VoiceProfileListModule:
    """List saved local voice profiles."""

    input_schema = VoiceProfileListInput
    output_schema = VoiceProfileListOutput
    native_inputs = True
    description = "List all reusable voice profiles saved under data_root/voices."
    annotations = ModuleAnnotations(
        readonly=True,
        destructive=False,
        idempotent=True,
        open_world=False,
    )
    tags: ClassVar[list[str]] = ["plugin:voice_profiles", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {"cli": {"group": "voice-profile", "alias": "list"}}
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="List saved voice profiles",
            inputs={},
            output={"ok": True, "voices_dir": "~/reach-workspace/reachreel/voices", "profiles": []},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.voice_profiles import list_profiles, voices_root

        data_root = _data_root_from_inputs(inputs)
        return {
            "ok": True,
            "voices_dir": str(voices_root(data_root)),
            "profiles": list_profiles(data_root),
        }


class VoiceProfileShowModule:
    """Show metadata for one saved local voice profile."""

    input_schema = VoiceProfileShowInput
    output_schema = VoiceProfileOutput
    native_inputs = True
    description = "Show details of a saved local voice profile."
    annotations = ModuleAnnotations(
        readonly=True,
        destructive=False,
        idempotent=True,
        open_world=False,
    )
    tags: ClassVar[list[str]] = ["plugin:voice_profiles", "local", "readonly"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {"cli": {"group": "voice-profile", "alias": "show"}}
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Inspect a saved voice profile",
            inputs={"name": "my-host"},
            output={"ok": True, "profile": {"name": "my-host", "engine": "indextts"}},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.voice_profiles import load_profile

        data_root = _data_root_from_inputs(inputs)
        try:
            profile = load_profile(inputs["name"], data_root)
        except FileNotFoundError as exc:
            raise make_module_error("REEL_VOICE_PROFILE_NOT_FOUND", str(exc)) from exc
        except ValueError as exc:
            raise make_module_error("REEL_INVALID_ARGUMENT", str(exc)) from exc
        return {"ok": True, "profile": profile}


class VoiceProfileCreateModule:
    """Create a reusable local voice profile from reference audio or a text description."""

    input_schema = VoiceProfileCreateInput
    output_schema = VoiceProfileOutput
    native_inputs = True
    description = (
        "Create a reusable local voice profile by mastering an authorized reference recording "
        "or designing a new host voice from text (Qwen3-TTS VoiceDesign)."
    )
    annotations = ModuleAnnotations(
        readonly=False,
        destructive=False,
        idempotent=False,
        open_world=False,
    )
    tags: ClassVar[list[str]] = ["plugin:voice_profiles", "local", "tts"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {"cli": {"group": "voice-profile", "alias": "create"}}
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Create a cloned voice profile from audio",
            inputs={"name": "my-host", "audio_path": "/path/to/clean_voice.wav"},
            output={"ok": True, "profile": {"name": "my-host", "source": "audio"}},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.voice_profiles import (
            create_profile_from_audio,
            create_profile_from_design,
        )

        audio_path = (inputs.get("audio_path") or "").strip()
        design = (inputs.get("design") or "").strip()
        if bool(audio_path) == bool(design):
            raise make_module_error(
                "REEL_INVALID_ARGUMENT",
                "Specify exactly one of --audio-path or --design when creating a voice profile.",
            )
        data_root = _data_root_from_inputs(inputs)
        try:
            if audio_path:
                profile = create_profile_from_audio(
                    inputs["name"],
                    audio_path,
                    data_root=data_root,
                    engine=inputs.get("voice_engine") or "indextts",
                    model=inputs.get("model") or "",
                    ref_text=inputs.get("reference_text") or "",
                    transcribe=bool(inputs.get("transcribe")),
                    content_language=inputs.get("content_language") or "zh",
                    voice_polish=inputs.get("voice_polish") or "crisp",
                    speed=float(inputs.get("speed") or 1.0),
                    pitch=float(inputs.get("pitch") or 0.0),
                    temperature=float(inputs.get("temperature") or 0.62),
                    top_k=int(inputs.get("top_k") or 25),
                    trim_silence=bool(inputs.get("trim_silence", True)),
                    master=bool(inputs.get("master", True)),
                    notes=inputs.get("notes") or "",
                    overwrite=bool(inputs.get("overwrite")),
                )
            else:
                profile = create_profile_from_design(
                    inputs["name"],
                    design,
                    data_root=data_root,
                    sample_text=inputs.get("sample_text") or "",
                    engine=inputs.get("voice_engine") or "indextts",
                    content_language=inputs.get("content_language") or "zh",
                    voice_polish=inputs.get("voice_polish") or "crisp",
                    speed=float(inputs.get("speed") or 1.0),
                    pitch=float(inputs.get("pitch") or 0.0),
                    temperature=float(inputs.get("temperature") or 0.65),
                    top_k=int(inputs.get("top_k") or 25),
                    notes=inputs.get("notes") or "",
                    overwrite=bool(inputs.get("overwrite")),
                )
        except FileExistsError as exc:
            raise make_module_error("REEL_VOICE_PROFILE_EXISTS", str(exc)) from exc
        except FileNotFoundError as exc:
            raise make_module_error("REEL_INPUT_NOT_FOUND", str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise make_module_error("REEL_STAGE_FAILED", str(exc)) from exc
        return {"ok": True, "profile": profile}


class VoiceProfileDeleteModule:
    """Delete a saved local voice profile."""

    input_schema = VoiceProfileDeleteInput
    output_schema = VoiceProfileOutput
    native_inputs = True
    description = (
        "Delete the saved profile and its reference audio after confirmation. "
        "Use --dry-run to check the request or --yes to confirm in a script."
    )
    annotations = ModuleAnnotations(
        readonly=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        requires_approval=True,
    )
    tags: ClassVar[list[str]] = ["plugin:voice_profiles", "local", "tts"]
    metadata: ClassVar[dict[str, Any]] = {
        "display": {"cli": {"group": "voice-profile", "alias": "delete"}}
    }
    examples: ClassVar[list[ModuleExample]] = [
        ModuleExample(
            title="Delete a saved voice profile",
            inputs={"name": "my-host"},
            output={"ok": True, "deleted": True, "name": "my-host"},
        )
    ]

    def execute(self, inputs: dict[str, Any], context: Context[Any]) -> dict[str, Any]:
        from reachreel.pipeline.voice_profiles import delete_profile

        data_root = _data_root_from_inputs(inputs)
        try:
            deleted = delete_profile(inputs["name"], data_root, confirmed=context.data.get("reachreel.delete_target"))
        except ValueError as exc:
            raise make_module_error("REEL_INVALID_ARGUMENT", str(exc)) from exc
        if not deleted:
            raise make_module_error(
                "REEL_VOICE_PROFILE_NOT_FOUND",
                f"Voice profile not found: {inputs['name']}",
            )
        return {"ok": True, "deleted": True, "name": inputs["name"]}
