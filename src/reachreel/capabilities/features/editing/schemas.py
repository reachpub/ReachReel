"""Pydantic v2 schemas for the editing feature plugin."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ...schemas import ConfigOptionMixin, ReachReelInput, ReachReelOutput


class EditInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    segment_id: int | None = Field(default=None, description="Narration segment ID to edit.")
    text: str | None = Field(default=None, description="Updated narration text.")
    voice: str | None = Field(default=None, description="Per-segment voice override.")
    voice_instructions: str | None = Field(default=None, description="Per-segment delivery instructions.")
    voice_speed: float | None = Field(default=None, description="Per-segment speech speed multiplier.")
    segment_start: str | None = Field(default=None, description="Explicit start timestamp or 'auto'.")
    voice_volume_db: float | None = Field(default=None, description="Per-segment gain adjustment in dB.")
    enabled: bool | None = Field(default=None, description="Enable or skip segment (--enabled/--no-enabled).")
    use_generated_voiceover: bool = Field(
        default=False, description="Clear custom audio override and use generated TTS.",
    )
    remove_ranges: str | None = Field(default=None, description="Time ranges to remove.")
    keep_ranges: str | None = Field(default=None, description="Time ranges to keep.")
    reset_cuts: bool = Field(default=False, description="Reset cuts to the full source video.")
    trim_black_edges: bool = Field(default=False, description="Trim black intro/outro edges.")
    cut_suggestions_path: str | None = Field(default=None, description="Saved cut suggestions JSON path.")
    accept_cuts: list[str] = Field(default_factory=list, description="Cut suggestion IDs to accept.")
    update_video: bool = Field(default=False, description="Rerun pending stages to update final video.")
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Subtitle timing mode.",
    )
    skip_video_check: bool = Field(default=False, description="Skip final QA check when updating.")
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")
    preview_only: bool = Field(default=False, description="Preview edit changes without writing files.")


class SuggestCutsInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )


class ImportArtifactsInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    script_path: str | None = Field(default=None, description="Edited script file path.")
    subtitles_path: str | None = Field(default=None, description="Edited subtitles file path.")
    narration_audio_path: str | None = Field(default=None, description="External narration track path.")
    segment_audio: list[str] = Field(default_factory=list, description="Per-segment audio mappings (ID=PATH).")
    background_music_path: str | None = Field(default=None, description="External background music path.")
    cut_list_path: str | None = Field(default=None, description="External cuts JSON path.")
    timeline_path: str | None = Field(default=None, description="External timeline JSON path.")
    update_video: bool = Field(default=False, description="Rerun pending stages after import.")
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Subtitle timing mode.",
    )
    skip_video_check: bool = Field(default=False, description="Skip final QA check when updating.")
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")
    preview_only: bool = Field(default=False, description="Preview import changes without writing files.")


class UndoInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    update_video: bool = Field(
        default=False, description="Rerun pending stages after undo to update final video.",
    )
    subtitle_timing: Literal["speech", "segments"] | None = Field(
        default=None, description="Subtitle timing mode.",
    )
    skip_video_check: bool = Field(default=False, description="Skip final QA check when updating.")
    fail_on_warning: bool = Field(default=False, description="Treat QA warnings as failures.")
    preview_only: bool = Field(default=False, description="Preview undo changes without writing files.")


class AuditionSegmentInput(ConfigOptionMixin):
    workdir: str = Field(description="Path to an existing ReachReel job work directory.")
    segment_id: int = Field(description="Narration segment ID to synthesize.")
    force: bool = Field(default=False, description="Bypass TTS cache for this audition.")


class UpdateSettingsInput(ReachReelInput):
    workdir: str = Field(min_length=1, description="Path to an existing ReachReel job directory.")
    changes: dict[str, Any] = Field(description="Studio settings with their native JSON types.")
    expected: dict[str, Any] | None = Field(default=None, description="Original values of the edited fields.")


class SuggestEditInput(ReachReelInput):
    workdir: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=1000)
    history: list[str] = Field(default_factory=list, max_length=6)
    draft: dict[str, Any] | None = None
    ui_language: Literal["en", "zh-CN"] = "en"


class ReviseNarrationInput(ReachReelInput):
    workdir: str = Field(min_length=1)
    before: dict[str, str] = Field(min_length=1, max_length=20)
    after: dict[str, str] = Field(min_length=1, max_length=20)
    changes: dict[str, Any] | None = None
    expected: dict[str, Any] | None = None


class EditingOutput(ReachReelOutput):
    ok: bool


class StudioCutsInput(ConfigOptionMixin):
    workdir: str
    operation: Literal["suggest", "evidence", "apply"]
    selection: list[str] = Field(default_factory=list, max_length=100)
    revision: str = ""
