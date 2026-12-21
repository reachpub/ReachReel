"""Pydantic v2 schemas for the delivery feature plugin."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...schemas import ConfigOptionMixin, LanguageOptionMixin, ReachReelInput, ReachReelOutput


class PreparePostInput(ConfigOptionMixin, LanguageOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    ollama_url: str | None = Field(default=None, description="Ollama API endpoint URL.")
    llm_model: str | None = Field(default=None, description="Text LLM model name.")
    video_context: str | None = Field(default=None, description="Creator brief / context.")


class ExportInput(ConfigOptionMixin):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    video_format: Literal["mp4", "mov"] = Field(default="mp4", description="Export video container format.")
    split_narration: bool = Field(default=False, description="Export per-segment narration tracks.")
    fps: float | None = Field(default=None, description="Optional frame rate override.")
    output_dir: str | None = Field(default=None, description="Optional export destination directory.")
    overwrite: bool = Field(default=False, description="Overwrite existing export directory.")


class EvidenceInput(ReachReelInput):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    mode: Literal["scene", "cut", "rendered_cuts"] = Field(
        default="scene", description="Evidence export mode.",
    )
    scene: int | None = Field(default=None, description="Scene ID (for mode=scene).")
    cut_suggestions_path: str | None = Field(
        default=None, description="Cut suggestions JSON path (for mode=cut).",
    )
    cut_id: str | None = Field(default=None, description="Cut suggestion ID (for mode=cut).")


class LicensesInput(ReachReelInput):
    workdir: str = Field(
        description="Path to an existing ReachReel job work directory.",
        json_schema_extra={"x-cli-positional": 1},
    )
    output_path: str | None = Field(
        default=None, description="Destination markdown file path (defaults to workdir/licenses.md).",
    )


class DeliveryOutput(ReachReelOutput):
    ok: bool
