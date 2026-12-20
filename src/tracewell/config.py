"""Configuration loading for Tracewell."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore[import-not-found]


DEFAULT_LLM_PATH_PATTERNS = [
    "/chat/completions",
    "/completions",
    "/embeddings",
    "/messages",
]

DEFAULT_VOLATILE_FIELDS = [
    "user",
    "request_id",
    "x-request-id",
    "timeout",
    "stream_options.include_usage",
]


class CaptureConfig(BaseModel):
    """Configuration for HTTP and tool capture."""

    llm_path_patterns: list[str] = Field(default_factory=lambda: list(DEFAULT_LLM_PATH_PATTERNS))
    llm_host_patterns: list[str] = Field(default_factory=list)


class CanonConfig(BaseModel):
    """Configuration for request canonicalization and hashing."""

    volatile_fields: list[str] = Field(default_factory=lambda: list(DEFAULT_VOLATILE_FIELDS))
    include_query: bool = False


class RedactConfig(BaseModel):
    """Configuration for optional body-field redaction."""

    body_paths: list[str] = Field(default_factory=list)


class TracewellConfig(BaseModel):
    """Root Tracewell configuration."""

    dir: str = ".tracewell"
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    canon: CanonConfig = Field(default_factory=CanonConfig)
    redact: RedactConfig = Field(default_factory=RedactConfig)
    prices: dict[str, tuple[float, float]] = Field(default_factory=dict)

    @property
    def tracewell_dir(self) -> Path:
        """Return the resolved Tracewell storage directory, respecting TRACEWELL_DIR."""
        env_dir = os.environ.get("TRACEWELL_DIR")
        return Path(env_dir) if env_dir else Path(self.dir)


def load_config(config_path: Path | None = None) -> TracewellConfig:
    """Load Tracewell configuration from tracewell.toml and environment overrides.

    Args:
        config_path: Optional explicit path to a TOML config file.

    Returns:
        A validated TracewellConfig instance.
    """
    path = config_path
    if path is None:
        env_cfg = os.environ.get("TRACEWELL_CONFIG")
        path = Path(env_cfg) if env_cfg else Path("tracewell.toml")

    raw: dict[str, Any] = {}
    if path.is_file():
        with path.open("rb") as f:
            raw = tomllib.load(f)

    tw_section = raw.get("tracewell", {})
    data: dict[str, Any] = {
        "dir": tw_section.get("dir", ".tracewell"),
        "capture": raw.get("capture", {}),
        "canon": raw.get("canon", {}),
        "redact": raw.get("redact", {}),
        "prices": raw.get("prices", {}),
    }
    return TracewellConfig.model_validate(data)
