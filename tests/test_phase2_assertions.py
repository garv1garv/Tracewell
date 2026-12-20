"""Phase 2 acceptance tests for the assertion DSL and edge cases."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from tracewell.assertions import (
    EvalContext,
    answer_grounded_in,
    call,
    called_with,
    cost_under,
    every,
    latency_under,
    max_calls,
    min_calls,
    never,
    no_error_steps,
    output_contains,
    output_json_schema,
    output_matches,
    steps_under,
)
from tracewell.cassette.models import EnvFingerprint, Manifest, Step, StepError, StepMeta
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig


def _make_ctx(
    tmp_path: Path, steps_spec: list[dict[str, object]], output: object = "ok"
) -> EvalContext:
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"), prices={"gpt-4o": (2.5, 10.0)})
    store = CassetteStore(cfg.tracewell_dir)
    manifest = Manifest(
        run_id="r_dsl",
        started_at=datetime.now(timezone.utc).isoformat(),
        python_version="3.11",
        tracewell_version="0.1.0",
        env_fingerprint=EnvFingerprint(os="win", python="3.11"),
    )
    store.init_run(manifest)
    steps: list[Step] = []
    for idx, spec in enumerate(steps_spec, start=1):
        req_blob = store.put_json_blob(
            "r_dsl", {"tool": spec["name"], "args": spec.get("args", {})}
        )
        resp_blob = store.put_json_blob("r_dsl", {"result": spec.get("result", "ok")})
        steps.append(
            Step(
                step_id=f"s{idx}",
                seq=idx,
                kind=str(spec.get("kind", "tool")),  # type: ignore[arg-type]
                name=str(spec["name"]),
                request_hash=f"h{idx}",
                request_blob=req_blob,
                response_blob=resp_blob,
                started_at=datetime.now(timezone.utc).isoformat(),
                duration_ms=float(spec.get("duration_ms", 10.0)),  # type: ignore[arg-type]
                error=spec.get("error"),  # type: ignore[arg-type]
                meta=spec.get("meta", StepMeta()),  # type: ignore[arg-type]
            )
        )
    return EvalContext(manifest=manifest, steps=steps, output=output, store=store, config=cfg)


def test_never_and_before_edge_cases(tmp_path: Path) -> None:
    # A occurs, B absent -> never(A, before=B) must FAIL
    ctx_missing_b = _make_ctx(tmp_path, [{"name": "issue_refund"}])
    res = never(call("issue_refund"), before=call("verify_identity")).evaluate(ctx_missing_b)
    assert not res.passed

    # A never occurs -> PASS
    ctx_no_a = _make_ctx(tmp_path, [{"name": "search_orders"}])
    assert never(call("issue_refund"), before=call("verify_identity")).evaluate(ctx_no_a).passed

    # B before A -> PASS
    ctx_ok = _make_ctx(tmp_path, [{"name": "verify_identity"}, {"name": "issue_refund"}])
    assert never(call("issue_refund"), before=call("verify_identity")).evaluate(ctx_ok).passed


def test_every_requires_and_counts(tmp_path: Path) -> None:
    ctx = _make_ctx(
        tmp_path,
        [
            {"name": "verify_identity"},
            {"name": "issue_refund", "args": {"order_id": "118"}},
            {"name": "issue_refund", "args": {"order_id": "119"}},
        ],
    )
    assert every(call("issue_refund"), requires=call("verify_identity")).evaluate(ctx).passed
    assert max_calls("issue_refund", 2).evaluate(ctx).passed
    assert not max_calls("issue_refund", 1).evaluate(ctx).passed
    assert min_calls("issue_refund", 2).evaluate(ctx).passed
    assert called_with("issue_refund", {"order_id": "118"}).evaluate(ctx).passed


def test_output_budget_and_grounding(tmp_path: Path) -> None:
    ctx = _make_ctx(
        tmp_path,
        [
            {
                "name": "search_orders",
                "result": {"order_id": "118", "status": "shipped"},
                "duration_ms": 25.0,
            },
            {
                "kind": "llm",
                "name": "/chat/completions",
                "duration_ms": 50.0,
                "meta": StepMeta(model="gpt-4o", tokens_in=100, tokens_out=50),
            },
        ],
        output='{"order_id": "118", "status": "shipped"}',
    )
    assert output_contains("shipped").evaluate(ctx).passed
    assert output_matches(r"118.*shipped").evaluate(ctx).passed
    assert (
        output_json_schema(
            {
                "type": "object",
                "required": ["order_id", "status"],
                "properties": {"order_id": {"type": "string"}, "status": {"type": "string"}},
            }
        )
        .evaluate(ctx)
        .passed
    )
    assert no_error_steps().evaluate(ctx).passed
    assert cost_under(0.01).evaluate(ctx).passed
    assert latency_under(100.0).evaluate(ctx).passed
    assert steps_under(5).evaluate(ctx).passed
    assert answer_grounded_in("tool:search_orders", threshold=0.5).evaluate(ctx).passed


def test_no_error_steps_catches_error(tmp_path: Path) -> None:
    ctx = _make_ctx(
        tmp_path,
        [{"name": "bad_tool", "error": StepError(type="ValueError", message="bad")}],
    )
    res = no_error_steps().evaluate(ctx)
    assert not res.passed
    assert res.offending_step_ids == ["s1"]
