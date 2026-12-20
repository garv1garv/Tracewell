# ADR-003: Paired Bootstrap CI and Wald's SPRT for CI Gating

## Status
Accepted (Phase 3)

## Context
LLM agents are noisy. A single-run pass/fail check in CI either cries wolf on normal variance or misses real regressions. Running a large fixed number of trials on every PR is too expensive.

## Decision
1. **Suite-level**: Use a paired bootstrap confidence interval on `(candidate - baseline)` pass rates with a fixed RNG seed.
2. **Per-test sequential stopping**: Use Wald's SPRT on Bernoulli failure outcomes (`H0: p = p0`, `H1: p = p0 + delta`), stopping early when a boundary is crossed and capping at `--budget-runs`.
3. **Power transparency**: Always report the minimum detectable effect (`compute_mde`) for the actual run budget.

## Assumptions & Limits
- Assumes independent runs and stationary failure rates within a commit.
- Small `--budget-runs` (e.g. 5) has low statistical power for small effects; the gate reports this explicitly instead of hiding it.
