"""Phase 3 acceptance tests: cache, statistics, flakiness, and mocked GitHub Action."""

from __future__ import annotations

from pathlib import Path

import httpx
import numpy as np
from action.post_comment import MARKER, post_or_summarize

from tracewell.gate.cache import CacheStats, StepCache
from tracewell.gate.flakiness import compute_flake_score, quarantine_flaky_tests
from tracewell.gate.report import GateReport, RegressionCard, render_gate_markdown
from tracewell.gate.stats import compute_mde, paired_bootstrap_ci, wald_sprt


def test_step_cache_and_gc(tmp_path: Path) -> None:
    cache = StepCache(tmp_path / "cache", max_bytes=200)
    k1 = StepCache.tool_key("search_orders", {"order_id": "118"})
    k2 = StepCache.tool_key("search_orders", {"order_id": "119"})
    assert cache.get(k1) is None

    cache.put(k1, {"result": "x" * 120})
    cache.put(k2, {"result": "y" * 120})
    assert cache.get(k1) is not None
    removed = cache.gc(max_bytes=160)
    assert removed >= 1

    stats = CacheStats()
    stats.record_hit(est_cost=0.01)
    stats.record_miss(est_cost=0.02)
    assert stats.calls_served_from_cache == 1
    assert stats.model_calls_made == 1
    assert abs(stats.est_cost_with_cache - 0.02) < 1e-9
    assert abs(stats.est_cost_without_cache - 0.03) < 1e-9


def test_sprt_type1_error_and_budget() -> None:
    rng = np.random.default_rng(123)
    false_positives = 0
    n_trials = 200
    budget = 15
    for _ in range(n_trials):
        outcomes = rng.binomial(1, 0.05, size=budget).tolist()
        res = wald_sprt(outcomes, p0=0.05, delta=0.20, alpha=0.05, beta=0.20, max_runs=budget)
        assert 1 <= res.runs_used <= budget
        if res.decision == "accept_h1":
            false_positives += 1
    # Type-I error should be near or below alpha (0.05) within Monte Carlo tolerance
    assert (false_positives / n_trials) <= 0.12


def test_bootstrap_ci_coverage_and_mde() -> None:
    rng = np.random.default_rng(42)
    covered = 0
    trials = 50
    for i in range(trials):
        b = rng.binomial(1, 0.8, size=50).astype(float).tolist()
        c = rng.binomial(1, 0.8, size=50).astype(float).tolist()
        res = paired_bootstrap_ci(b, c, alpha=0.05, n_boot=300, seed=42 + i)
        if res.ci_low <= 0.0 <= res.ci_high:
            covered += 1
    assert covered / trials >= 0.85
    assert compute_mde(5, alpha=0.05) > 20.0


def test_flakiness_quarantine() -> None:
    assert compute_flake_score([1, 1, 1, 0]) == 0.25
    scores = {f"t{i}": 0.0 for i in range(19)}
    scores["t_flaky"] = 0.25
    q = quarantine_flaky_tests(scores, threshold=0.20, max_fraction=0.05)
    assert q.quarantined == ["t_flaky"]
    assert not q.exceeded_budget


def test_gate_markdown_and_mocked_github_action(tmp_path: Path) -> None:
    report = GateReport(
        verdict="REGRESSION",
        baseline_ref="origin/main",
        budget_runs=5,
        runs_used=5,
        mde_pp=62.5,
        bootstrap_diff=-0.20,
        bootstrap_ci=(-0.40, -0.05),
        regressions=[
            RegressionCard(
                test_name="test_refund",
                diverging_step="issue_refund",
                diff_summary="Called before verify_identity",
                repro_command="pytest -k test_refund --tracewell=replay",
            )
        ],
        model_calls_made=2,
        calls_without_cache=10,
    )
    md = render_gate_markdown(report)
    assert "REGRESSION" in md
    assert "Model calls this run:** 2 (10 without cache)" in md

    # Fork fallback (no token) writes to GITHUB_STEP_SUMMARY
    summary = tmp_path / "summary.md"
    mode = post_or_summarize(md, exit_code=1, summary_path=summary)
    assert mode == "summary"
    assert MARKER in summary.read_text(encoding="utf-8")

    # Mocked GitHub API PR comment + commit status
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(201, json={"id": 1})

    mode_pr = post_or_summarize(
        md,
        exit_code=1,
        github_token="tok",
        repo="org/repo",
        pr_number="42",
        sha="abc123",
        transport=httpx.MockTransport(handler),
    )
    assert mode_pr == "pr_comment"
    assert ("POST", "/repos/org/repo/issues/42/comments") in calls
    assert ("POST", "/repos/org/repo/statuses/abc123") in calls
