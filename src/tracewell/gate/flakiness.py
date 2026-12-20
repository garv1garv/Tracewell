"""Flakiness detection and quarantine budget."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass
class QuarantineResult:
    """Result of evaluating flakiness across a test suite."""

    quarantined: list[str]
    fraction: float
    exceeded_budget: bool


def compute_flake_score(outcomes: Sequence[int]) -> float:
    """Compute flake score as fraction of disagreeing outcomes relative to majority."""
    if not outcomes:
        return 0.0
    ones = sum(1 for x in outcomes if x)
    zeros = len(outcomes) - ones
    minority = min(ones, zeros)
    return minority / len(outcomes)


def quarantine_flaky_tests(
    flake_scores: dict[str, float],
    threshold: float = 0.20,
    max_fraction: float = 0.05,
) -> QuarantineResult:
    """Quarantine tests whose flake score exceeds `threshold` up to `max_fraction` of suite."""
    if not flake_scores:
        return QuarantineResult(quarantined=[], fraction=0.0, exceeded_budget=False)
    quarantined = sorted(name for name, score in flake_scores.items() if score >= threshold)
    fraction = len(quarantined) / len(flake_scores)
    return QuarantineResult(
        quarantined=quarantined,
        fraction=fraction,
        exceeded_budget=fraction > max_fraction,
    )
