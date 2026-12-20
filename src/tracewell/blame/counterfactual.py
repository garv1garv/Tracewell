"""Counterfactual patching to rank candidate culprit steps."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


@dataclass
class BlameCandidate:
    """A single step ranked by how often patching it fixes the failure."""

    index: int
    label: str
    fix_rate: float
    patched_description: str


@dataclass
class BlameReport:
    """Ranked blame report with explicit heuristic disclaimer."""

    candidates: list[BlameCandidate]
    disclaimer: str = "heuristic: patches can interact; see limitations"


def blame_steps(
    bad_steps: Sequence[T],
    good_steps: Sequence[T],
    is_failing_fn: Callable[[Sequence[T]], bool],
    label_fn: Callable[[T], str] | None = None,
    n_trials: int = 1,
) -> BlameReport:
    """Patch each step in `bad_steps` with the corresponding step in `good_steps` one at a time.

    Args:
        bad_steps: Failing trace steps.
        good_steps: Known-good trace steps of the same scenario.
        is_failing_fn: Returns True if the patched trace still fails, False if fixed.
        label_fn: Optional function to format step labels.
        n_trials: Number of evaluations per patch (for stochastic predicates).
    """
    candidates: list[BlameCandidate] = []
    limit = min(len(bad_steps), len(good_steps))

    for i in range(limit):
        if bad_steps[i] == good_steps[i]:
            continue
        patched = list(bad_steps)
        patched[i] = good_steps[i]
        fixes = 0
        for _ in range(n_trials):
            if not is_failing_fn(patched):
                fixes += 1
        fix_rate = fixes / n_trials
        lbl = label_fn(bad_steps[i]) if label_fn else f"step[{i}]"
        candidates.append(
            BlameCandidate(
                index=i,
                label=lbl,
                fix_rate=round(fix_rate, 3),
                patched_description=f"Replaced {lbl} with known-good step[{i}]",
            )
        )

    candidates.sort(key=lambda c: c.fix_rate, reverse=True)
    return BlameReport(candidates=candidates)
