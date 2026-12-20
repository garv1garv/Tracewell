"""Statistical tests for the Tracewell CI gate: paired bootstrap CI and Wald's SPRT."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy.stats import norm  # type: ignore[import-untyped]


@dataclass
class BootstrapResult:
    """Result of a paired bootstrap confidence interval on pass-rate difference."""

    diff: float
    ci_low: float
    ci_high: float
    verdict: Literal["REGRESSION", "IMPROVEMENT", "NO_SIGNIFICANT_CHANGE"]


@dataclass
class SPRTResult:
    """Result of Wald's Sequential Probability Ratio Test."""

    decision: Literal["accept_h0", "accept_h1", "inconclusive"]
    runs_used: int
    log_lr: float


def paired_bootstrap_ci(
    baseline_passes: Sequence[float],
    candidate_passes: Sequence[float],
    alpha: float = 0.05,
    n_boot: int = 2000,
    seed: int = 42,
    delta: float = 0.10,
) -> BootstrapResult:
    """Compute paired bootstrap CI on (candidate - baseline) pass rate.

    Args:
        baseline_passes: Per-test pass rates (or 0/1 outcomes) for baseline.
        candidate_passes: Per-test pass rates (or 0/1 outcomes) for candidate.
        alpha: Significance level (default 0.05 -> 95% CI).
        n_boot: Number of bootstrap resamples.
        seed: Fixed RNG seed for determinism.
        delta: Minimum regression threshold.
    """
    b_arr = np.asarray(baseline_passes, dtype=float)
    c_arr = np.asarray(candidate_passes, dtype=float)
    if b_arr.shape != c_arr.shape or b_arr.size == 0:
        raise ValueError("baseline_passes and candidate_passes must be non-empty and same length.")

    diffs = c_arr - b_arr
    observed = float(np.mean(diffs))
    rng = np.random.default_rng(seed)
    n = diffs.size
    boot_means = np.empty(n_boot, dtype=float)
    for i in range(n_boot):
        idx = rng.integers(0, n, size=n)
        boot_means[i] = float(np.mean(diffs[idx]))

    ci_low = float(np.quantile(boot_means, alpha / 2.0))
    ci_high = float(np.quantile(boot_means, 1.0 - alpha / 2.0))

    if ci_high < -delta:
        verdict: Literal["REGRESSION", "IMPROVEMENT", "NO_SIGNIFICANT_CHANGE"] = "REGRESSION"
    elif ci_low > delta:
        verdict = "IMPROVEMENT"
    else:
        verdict = "NO_SIGNIFICANT_CHANGE"

    return BootstrapResult(diff=observed, ci_low=ci_low, ci_high=ci_high, verdict=verdict)


def wald_sprt(
    failures: Sequence[int],
    p0: float,
    delta: float = 0.10,
    alpha: float = 0.05,
    beta: float = 0.20,
    max_runs: int | None = None,
) -> SPRTResult:
    """Run Wald's SPRT on Bernoulli failure outcomes (1=fail, 0=pass).

    Assumptions: independent runs and stationary failure rates.
    H0: failure_rate = p0
    H1: failure_rate = p0 + delta
    """
    p0_c = min(max(p0, 1e-4), 0.99)
    p1_c = min(max(p0_c + delta, p0_c + 1e-4), 0.999)

    upper = math.log((1.0 - beta) / alpha)
    lower = math.log(beta / (1.0 - alpha))

    log_lr = 0.0
    limit = len(failures) if max_runs is None else min(len(failures), max_runs)

    for idx in range(limit):
        x = 1 if failures[idx] else 0
        if x == 1:
            log_lr += math.log(p1_c / p0_c)
        else:
            log_lr += math.log((1.0 - p1_c) / (1.0 - p0_c))

        if log_lr >= upper:
            return SPRTResult(decision="accept_h1", runs_used=idx + 1, log_lr=log_lr)
        if log_lr <= lower:
            return SPRTResult(decision="accept_h0", runs_used=idx + 1, log_lr=log_lr)

    return SPRTResult(decision="inconclusive", runs_used=limit, log_lr=log_lr)


def compute_mde(n_runs: int, alpha: float = 0.05, power: float = 0.80) -> float:
    """Compute minimum detectable effect (in percentage points) for n_runs per arm."""
    if n_runs <= 0:
        return 100.0
    z_alpha = float(norm.ppf(1.0 - alpha / 2.0))
    z_beta = float(norm.ppf(power))
    # Worst-case variance at p=0.5: 2 * 0.5 * 0.5 / n = 0.5 / n
    mde = (z_alpha + z_beta) * math.sqrt(0.5 / n_runs)
    return min(100.0, round(mde * 100.0, 1))
