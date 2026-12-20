"""Tracewell: turn AI-agent failures into regression tests."""

from __future__ import annotations

from tracewell.capture.context import run, seed
from tracewell.capture.httpx_hook import init
from tracewell.capture.tools import tool

__version__ = "0.1.0"
version = __version__

__all__ = ["__version__", "init", "run", "seed", "tool", "version"]
