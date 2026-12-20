"""Benchmark: 24 planted-fault scenarios for shrink and blame."""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from tracewell.blame.counterfactual import blame_steps
from tracewell.shrink.ddmin import FailureSignature, ddmin_shrink


def main() -> None:
    """Run 24 planted-fault scenarios and print honest shrink/blame metrics."""
    n_scenarios = 24
    top1_hits = 0
    top3_hits = 0
    same_failure_ok = 0
    ratios: list[float] = []
    replays_list: list[int] = []

    for i in range(n_scenarios):
        length = 6 + (i % 5)
        culprit_idx = (i * 3) % length
        good_steps = [f"ok_{j}" for j in range(length)]
        bad_steps = list(good_steps)
        bad_steps[culprit_idx] = f"fault_{culprit_idx}"

        def eval_sig(cand: Sequence[str], target: int = culprit_idx) -> FailureSignature | None:
            if f"fault_{target}" in cand:
                return FailureSignature(assertion_id="no_fault", offending_name=f"fault_{target}")
            return None

        shrink_res = ddmin_shrink(bad_steps, eval_sig)
        if shrink_res.same_failure_verified:
            same_failure_ok += 1
        ratios.append(shrink_res.ratio)
        replays_list.append(shrink_res.replays_used)

        def is_fail(cand: Sequence[str], t: int = culprit_idx) -> bool:
            return eval_sig(cand, t) is not None

        blame_res = blame_steps(bad_steps, good_steps, is_fail)
        ranked_indices = [c.index for c in blame_res.candidates]
        if ranked_indices and ranked_indices[0] == culprit_idx:
            top1_hits += 1
        if culprit_idx in ranked_indices[:3]:
            top3_hits += 1

    top1_acc = (top1_hits / n_scenarios) * 100.0
    top3_acc = (top3_hits / n_scenarios) * 100.0
    same_fail_rate = (same_failure_ok / n_scenarios) * 100.0
    sorted_ratios = sorted(ratios)
    med_ratio = statistics.median(sorted_ratios)
    p10_ratio = sorted_ratios[int(0.10 * len(sorted_ratios))]
    p90_ratio = sorted_ratios[int(0.90 * len(sorted_ratios))]
    avg_replays = statistics.mean(replays_list)

    print(f"Scenarios: {n_scenarios}")
    print(f"Blame top-1 accuracy: {top1_acc:.1f}%")
    print(f"Blame top-3 accuracy: {top3_acc:.1f}%")
    print(f"Shrink same-failure verification rate: {same_fail_rate:.1f}%")
    print(f"Shrink ratio median={med_ratio:.3f}, p10={p10_ratio:.3f}, p90={p90_ratio:.3f}")
    print(f"Average replays per shrink: {avg_replays:.1f}")


if __name__ == "__main__":
    main()
