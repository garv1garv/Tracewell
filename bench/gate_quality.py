"""Benchmark: compare naive single-run, fixed-N bootstrap, and bootstrap+SPRT."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from tracewell.gate.stats import compute_mde, paired_bootstrap_ci, wald_sprt


def run_benchmark(seed: int = 42, n_trials: int = 200, budget: int = 10) -> dict[str, Any]:
    """Simulate noise-only and injected-regression suites and return measured metrics."""
    rng = np.random.default_rng(seed)
    p_base = 0.05  # 5% baseline failure rate
    effects = [0.0, 0.15, 0.30]

    results: list[dict[str, Any]] = []
    for eff in effects:
        p_cand = p_base + eff
        naive_blocks = 0
        boot_blocks = 0
        sprt_blocks = 0
        sprt_runs_total = 0

        for t in range(n_trials):
            # Simulate `budget` runs for baseline and candidate
            b_fail = rng.binomial(1, p_base, size=budget)
            c_fail = rng.binomial(1, p_cand, size=budget)

            if c_fail[0] == 1:
                naive_blocks += 1

            boot = paired_bootstrap_ci(
                1.0 - b_fail.astype(float),
                1.0 - c_fail.astype(float),
                alpha=0.05,
                n_boot=300,
                seed=seed + t,
                delta=0.05,
            )
            if boot.verdict == "REGRESSION":
                boot_blocks += 1

            sprt = wald_sprt(
                c_fail.tolist(),
                p0=p_base,
                delta=max(0.10, eff) if eff > 0 else 0.15,
                alpha=0.05,
                beta=0.20,
                max_runs=budget,
            )
            sprt_runs_total += sprt.runs_used
            if sprt.decision == "accept_h1":
                sprt_blocks += 1

        results.append(
            {
                "effect_pp": int(round(eff * 100)),
                "naive_rate": round(naive_blocks / n_trials, 3),
                "bootstrap_rate": round(boot_blocks / n_trials, 3),
                "sprt_rate": round(sprt_blocks / n_trials, 3),
                "sprt_avg_runs": round(sprt_runs_total / n_trials, 2),
                "mde_pp": compute_mde(budget, alpha=0.05),
            }
        )

    return {"budget": budget, "n_trials": n_trials, "rows": results}


def main() -> None:
    """Run gate quality benchmark and print summary."""
    data = run_benchmark()
    print(json.dumps(data, indent=2))
    out_path = Path("bench/gate_quality_latest.json")
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
