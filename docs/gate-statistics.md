# Gate Statistics

`tracewell gate` combines two complementary methods:

1. **Suite-level Paired Bootstrap CI** (`paired_bootstrap_ci`):
   - Resamples per-test pass-rate differences `(candidate - baseline)` with a fixed RNG seed (`seed=42`) to form a $(1 - \alpha)$ confidence interval.
   - Reports `REGRESSION` if the upper CI bound is below $-\delta$.
2. **Per-test Wald's SPRT** (`wald_sprt`):
   - Sequential Probability Ratio Test on Bernoulli failure outcomes (`H0: p = p0`, `H1: p = p0 + delta`).
   - Stops early when a boundary is crossed, never exceeding `--budget-runs`.
   - **Assumptions:** independent runs and stationary failure rates.
3. **Power Note (`compute_mde`)**:
   - Every gate run prints the minimum detectable effect (in percentage points) for the actual run budget so low-power runs are never hidden.
4. **Flakiness Quarantine**:
   - Tests with flake score above threshold are quarantined up to 5% of the suite.
