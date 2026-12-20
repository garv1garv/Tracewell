"""Run context, parent/child step tracking via contextvars, and deterministic seeding."""

from __future__ import annotations

import contextvars
import importlib.metadata
import os
import platform
import random
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal

from tracewell.cassette.models import EnvFingerprint, Manifest, Step
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig, load_config

if TYPE_CHECKING:
    from tracewell.replay.engine import ReplayEngine


_active_run: contextvars.ContextVar[RunContext | None] = contextvars.ContextVar(
    "tracewell_active_run", default=None
)
_step_stack: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "tracewell_step_stack", default=()
)
_pending_seed: int | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _collect_env_fingerprint() -> EnvFingerprint:
    packages: dict[str, str] = {}
    for pkg in ("httpx", "openai", "anthropic", "pydantic"):
        with suppress(importlib.metadata.PackageNotFoundError):
            packages[pkg] = importlib.metadata.version(pkg)
    return EnvFingerprint(
        os=f"{platform.system()} {platform.release()}",
        python=platform.python_version(),
        packages=packages,
    )


def seed(n: int) -> None:
    """Seed random and numpy (if installed) and record the seed in the active run."""
    global _pending_seed
    _pending_seed = n
    random.seed(n)
    try:
        import numpy as np

        np.random.seed(n)
    except ImportError:
        pass
    ctx = _active_run.get()
    if ctx is not None and ctx.manifest is not None:
        ctx.manifest.seed = n


class RunContext:
    """Active Tracewell run context (record or replay)."""

    def __init__(
        self,
        run_id: str,
        mode: Literal["record", "replay", "off"],
        store: CassetteStore,
        config: TracewellConfig,
        name: str = "",
        tags: list[str] | None = None,
        replay_engine: ReplayEngine | None = None,
    ) -> None:
        self.run_id = run_id
        self.mode = mode
        self.store = store
        self.config = config
        self.name = name
        self.tags = tags or []
        self.replay_engine = replay_engine
        self._seq = 0
        self._final_output: Any = None
        self._has_output = False
        self.manifest: Manifest | None = None

    def next_seq(self) -> int:
        """Return the next monotonic sequence number for steps in this run."""
        self._seq += 1
        return self._seq

    def current_parent_id(self) -> str | None:
        """Return the step_id of the enclosing step, if any."""
        stack = _step_stack.get()
        return stack[-1] if stack else None

    @contextmanager
    def step_scope(self, step_id: str) -> Iterator[None]:
        """Push step_id onto the contextvar stack for nested child steps."""
        stack = _step_stack.get()
        token = _step_stack.set((*stack, step_id))
        try:
            yield
        finally:
            _step_stack.reset(token)

    def set_output(self, output: Any) -> None:
        """Record the final output of the agent run."""
        self._final_output = output
        self._has_output = True

    def record_step(self, step: Step) -> None:
        """Persist a recorded step to steps.jsonl."""
        if self.mode == "record":
            self.store.append_step(self.run_id, step)


def get_active_run() -> RunContext | None:
    """Return the currently active RunContext, or None."""
    return _active_run.get()


@contextmanager
def run(
    name: str = "",
    tags: list[str] | None = None,
    mode: Literal["record", "replay", "off"] | None = None,
    run_id: str | None = None,
    config: TracewellConfig | None = None,
    replay_engine: ReplayEngine | None = None,
) -> Iterator[RunContext]:
    """Context manager that creates/attaches a Tracewell run and writes manifest on exit.

    Args:
        name: Human-readable name for the run.
        tags: Optional list of tags.
        mode: Override mode ('record', 'replay', 'off'). Defaults to TRACEWELL_MODE env var
              or 'record'.
        run_id: Optional explicit run_id.
        config: Optional TracewellConfig.
        replay_engine: Optional ReplayEngine when mode == 'replay'.

    Yields:
        The active RunContext.
    """
    cfg = config or load_config()
    from tracewell.capture.httpx_hook import init as _init_hook

    _init_hook()
    resolved_mode: Literal["record", "replay", "off"]
    if mode is not None:
        resolved_mode = mode
    else:
        env_mode = os.environ.get("TRACEWELL_MODE", "record").lower()
        resolved_mode = (
            env_mode if env_mode in ("record", "replay", "off") else "record"  # type: ignore[assignment]
        )

    resolved_run_id = run_id or os.environ.get("TRACEWELL_RUN") or uuid.uuid4().hex[:12]
    store = CassetteStore(cfg.tracewell_dir)

    if resolved_mode == "replay" and replay_engine is None:
        from tracewell.replay.engine import ReplayEngine

        replay_engine = ReplayEngine(run_id=resolved_run_id, store=store, config=cfg)

    ctx = RunContext(
        run_id=resolved_run_id,
        mode=resolved_mode,
        store=store,
        config=cfg,
        name=name,
        tags=tags,
        replay_engine=replay_engine,
    )

    if resolved_mode == "record":
        from tracewell import __version__

        manifest = Manifest(
            run_id=resolved_run_id,
            name=name,
            tags=tags or [],
            started_at=_utc_now_iso(),
            command=list(sys.argv),
            python_version=platform.python_version(),
            tracewell_version=__version__,
            seed=_pending_seed,
            status="ok",
            env_fingerprint=_collect_env_fingerprint(),
        )
        ctx.manifest = manifest
        store.init_run(manifest)

    token = _active_run.set(ctx)
    status: Literal["ok", "error"] = "ok"
    try:
        yield ctx
    except BaseException:
        status = "error"
        raise
    finally:
        _active_run.reset(token)
        if resolved_mode == "record" and ctx.manifest is not None:
            ctx.manifest.ended_at = _utc_now_iso()
            ctx.manifest.status = status
            if ctx._has_output:
                ctx.manifest.final_output_blob = store.put_json_blob(
                    resolved_run_id, ctx._final_output
                )
            store.write_manifest(ctx.manifest)
