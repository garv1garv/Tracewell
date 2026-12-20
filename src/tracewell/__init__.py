"""Tracewell: turn AI-agent failures into regression tests."""

from __future__ import annotations

from tracewell.capture.context import run, seed
from tracewell.capture.httpx_hook import init
from tracewell.capture.tools import tool
from tracewell.pytest_plugin.plugin import agent_test

__version__ = "0.1.0"
version = __version__

__all__ = ["__version__", "agent_test", "init", "run", "seed", "tool", "version"]
