"""Phase 4 acceptance tests: shrinker properties and counterfactual blame."""

from __future__ import annotations

from collections.abc import Sequence

from tracewell.blame.counterfactual import blame_steps
from tracewell.shrink.ddmin import FailureSignature, ddmin_shrink


def test_shrinker_properties_never_passes_idempotent_1_minimal() -> None:
    steps = ["a", "b", "FAULT_1", "c", "d", "FAULT_2", "e"]

    def eval_fn(cand: Sequence[str]) -> FailureSignature | None:
        if "FAULT_1" in cand and "FAULT_2" in cand:
            return FailureSignature(assertion_id="both_faults", offending_name="FAULT_1")
        return None

    res1 = ddmin_shrink(steps, eval_fn)
    assert res1.same_failure_verified
    # Never returns a trace that passes the predicate
    assert eval_fn(res1.minimal_steps) == FailureSignature(
        assertion_id="both_faults", offending_name="FAULT_1"
    )
    assert set(res1.minimal_steps) == {"FAULT_1", "FAULT_2"}

    # Idempotent
    res2 = ddmin_shrink(res1.minimal_steps, eval_fn)
    assert res2.minimal_steps == res1.minimal_steps

    # 1-minimal: removing any single element makes it pass
    for i in range(len(res1.minimal_steps)):
        sub = res1.minimal_steps[:i] + res1.minimal_steps[i + 1 :]
        assert eval_fn(sub) is None


def test_blame_ranks_culprit_first() -> None:
    good = ["s0", "s1", "s2", "s3"]
    bad = ["s0", "BAD", "s2", "s3"]

    report = blame_steps(bad, good, lambda cand: "BAD" in cand)
    assert "heuristic" in report.disclaimer
    assert report.candidates[0].index == 1
    assert report.candidates[0].fix_rate == 1.0
