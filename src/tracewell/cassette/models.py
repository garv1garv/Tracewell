"""Pydantic models for Tracewell cassette format v1."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FORMAT_VERSION = 1


class UnsupportedFormatVersionError(ValueError):
    """Raised when a cassette manifest has an unknown format_version."""


class EnvFingerprint(BaseModel):
    """Environment metadata captured at recording time."""

    os: str
    python: str
    packages: dict[str, str] = Field(default_factory=dict)


class Manifest(BaseModel):
    """Top-level metadata for a recorded run (.tracewell/runs/<run_id>/manifest.json)."""

    format_version: int = FORMAT_VERSION
    run_id: str
    name: str = ""
    tags: list[str] = Field(default_factory=list)
    started_at: str
    ended_at: str | None = None
    command: list[str] = Field(default_factory=list)
    python_version: str
    tracewell_version: str
    seed: int | None = None
    status: Literal["ok", "error"] = "ok"
    final_output_blob: str | None = None
    env_fingerprint: EnvFingerprint


class StepError(BaseModel):
    """Recorded exception or HTTP error."""

    type: str
    message: str


class StepMeta(BaseModel):
    """Optional metadata for an LLM or tool step."""

    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    http_status: int | None = None
    retry_attempt: int | None = None


class Step(BaseModel):
    """A single recorded LLM or tool call in steps.jsonl."""

    step_id: str
    parent_id: str | None = None
    seq: int
    kind: Literal["llm", "tool"]
    name: str
    request_hash: str
    request_blob: str
    response_blob: str | None = None
    stream_chunks_blob: str | None = None
    started_at: str
    duration_ms: float
    error: StepError | None = None
    meta: StepMeta = Field(default_factory=StepMeta)
