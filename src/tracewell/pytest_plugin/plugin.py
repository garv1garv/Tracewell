"""Tracewell pytest plugin: @tracewell.agent_test, agent_run fixture, and --tracewell."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal, TypeVar

import pytest

from tracewell.assertions.dsl import AssertionResult, EvalContext, TraceAssertion
from tracewell.capture.context import run as tw_run
from tracewell.capture.httpx_hook import init as tw_init
from tracewell.cassette.models import Manifest, Step
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig, load_config
from tracewell.replay.engine import ReplayDivergenceError

F = TypeVar("F", bound=Callable[..., Any])


class AgentRunHandle:
    """Handle exposed by the `agent_run` pytest fixture."""

    def __init__(
        self,
        run_id: str,
        store: CassetteStore,
        config: TracewellConfig,
        test_name: str,
    ) -> None:
        self.run_id = run_id
        self.store = store
        self.config = config
        self.test_name = test_name
        self._output: Any = None
        self._has_output = False

    def set_output(self, output: Any) -> None:
        """Record the agent's final output for assertion evaluation."""
        self._output = output
        self._has_output = True

    @property
    def manifest(self) -> Manifest:
        """Load the run's Manifest."""
        return self.store.load_manifest(self.run_id)

    @property
    def steps(self) -> list[Step]:
        """Load the run's recorded steps."""
        return self.store.load_steps(self.run_id)

    @property
    def output(self) -> Any:
        """Return the final output (from set_output or manifest)."""
        if self._has_output:
            return self._output
        m = self.manifest
        if m.final_output_blob:
            return self.store.get_json_blob(self.run_id, m.final_output_blob)
        return None

    def assert_that(self, *assertions: TraceAssertion) -> None:
        """Evaluate one or more TraceAssertions and fail with a rich message on error."""
        ctx = EvalContext(
            manifest=self.manifest,
            steps=self.steps,
            output=self.output,
            store=self.store,
            config=self.config,
        )
        failures: list[AssertionResult] = []
        for assertion in assertions:
            res = assertion.evaluate(ctx)
            if not res.passed:
                failures.append(res)

        if failures:
            lines = ["Tracewell assertion(s) failed:"]
            for f in failures:
                lines.append(f"  - {f.message}")
                if f.offending_step_ids:
                    step_map = {s.step_id: s for s in ctx.steps}
                    for sid in f.offending_step_ids:
                        s = step_map.get(sid)
                        if s:
                            lines.append(f"      step #{s.seq} [{s.kind}] {s.name}")
            lines.append(
                f"Reproduce: pytest -k {self.test_name} --tracewell=replay"
            )
            pytest.fail("\n".join(lines), pytrace=False)


def agent_test(
    runs: int = 1,
    cassette: str = "auto",
) -> Callable[[F], F]:
    """Decorator marking a pytest function as a Tracewell agent regression test.

    Args:
        runs: Number of runs (used by gate in Phase 3; default 1).
        cassette: 'auto' (stored in tests/__tracewell__/<test_name>/) or explicit path.
    """

    def decorator(fn: F) -> F:
        fn._tracewell_agent_test = {"runs": runs, "cassette": cassette}  # type: ignore[attr-defined]

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return fn(*args, **kwargs)

        wrapper._tracewell_agent_test = {"runs": runs, "cassette": cassette}  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorator


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register --tracewell CLI option."""
    group = parser.getgroup("tracewell")
    group.addoption(
        "--tracewell",
        action="store",
        default="replay",
        choices=["replay", "record", "gate"],
        help="Tracewell execution mode: replay (default, offline), record, or gate.",
    )


def _resolve_cassette_dir(request: pytest.FixtureRequest, cassette_opt: str) -> tuple[Path, str]:
    test_file = Path(str(request.path))
    test_name = request.node.name
    if cassette_opt == "auto":
        base_dir = test_file.parent / "__tracewell__"
        return base_dir, test_name
    p = Path(cassette_opt)
    if p.is_absolute():
        return p.parent, p.name
    return test_file.parent / p.parent, p.name


@pytest.fixture
def agent_run(request: pytest.FixtureRequest) -> Iterator[AgentRunHandle]:
    """Pytest fixture providing an active Tracewell run (replay or record)."""
    tw_init()
    mode_opt: str = request.config.getoption("--tracewell", default="replay")
    mode: Literal["record", "replay", "off"] = "record" if mode_opt == "record" else "replay"

    marker_info: dict[str, Any] = getattr(request.function, "_tracewell_agent_test", {})
    cassette_opt = str(marker_info.get("cassette", "auto"))
    base_dir, run_id = _resolve_cassette_dir(request, cassette_opt)

    cfg = load_config()
    cfg = cfg.model_copy(update={"dir": str(base_dir)})
    store = CassetteStore(base_dir)
    handle = AgentRunHandle(run_id=run_id, store=store, config=cfg, test_name=request.node.name)

    try:
        with tw_run(name=request.node.name, mode=mode, run_id=run_id, config=cfg) as ctx:
            yield handle
            if handle._has_output:
                ctx.set_output(handle._output)
    except ReplayDivergenceError as exc:
        report = exc.report
        diff_lines = "\n".join(
            f"  {d.path}: recorded={d.recorded!r} actual={d.actual!r}"
            for d in report.diffs[:10]
        )
        msg = (
            f"Tracewell replay diverged at step #{report.step_number} "
            f"({report.kind}: {report.name})\n"
            f"Likely cause: {report.likely_cause}\n"
            f"{diff_lines}\n"
            f"Reproduce: pytest -k {request.node.name} --tracewell=replay"
        )
        pytest.fail(msg, pytrace=False)
