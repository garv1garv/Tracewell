"""Benchmark: measure exact-reproduction rate and recording overhead."""

from __future__ import annotations

import statistics
import tempfile
import time

import httpx
from demo.buggy_agent.agent import _fake_model_transport, run_agent

import tracewell
from tracewell.config import TracewellConfig


def main() -> None:
    """Record 50 runs varying seed and prompt, replay each, and print metrics."""
    tracewell.init(project="bench")
    prompts = [
        "What is the status of order 118?",
        "Please process a refund for order 118.",
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = TracewellConfig(dir=tmpdir)
        exact_matches = 0
        mismatches: dict[str, int] = {}
        record_times_ms: list[float] = []

        for i in range(50):
            tracewell.seed(100 + i)
            prompt = prompts[i % len(prompts)]
            bug_b = i % 2 == 1

            t0 = time.perf_counter()
            with tracewell.run(
                name=f"bench-{i}",
                mode="record",
                run_id=f"bench-{i}",
                config=cfg,
            ) as rec:
                out_rec = run_agent(prompt, use_fake_model=True, bug_a=True, bug_b=bug_b)
                rec.set_output(out_rec)
            record_times_ms.append((time.perf_counter() - t0) * 1000.0)

            try:
                with tracewell.run(
                    name=f"bench-{i}",
                    mode="replay",
                    run_id=f"bench-{i}",
                    config=cfg,
                ):
                    out_rep = run_agent(prompt, use_fake_model=True, bug_a=True, bug_b=bug_b)
                if out_rep == out_rec:
                    exact_matches += 1
                else:
                    mismatches["output_diff"] = mismatches.get("output_diff", 0) + 1
            except Exception as exc:
                key = type(exc).__name__
                mismatches[key] = mismatches.get(key, 0) + 1

        # Baseline unpatched httpx timing
        baseline_times_ms: list[float] = []
        transport = _fake_model_transport(bug_b=False)
        with httpx.Client(transport=transport) as client:
            for _ in range(50):
                t0 = time.perf_counter()
                client.post(
                    "http://localhost:11434/v1/chat/completions",
                    json={"model": "fake", "messages": [{"role": "user", "content": "hi"}]},
                )
                baseline_times_ms.append((time.perf_counter() - t0) * 1000.0)

        rate = (exact_matches / 50.0) * 100.0
        rec_med = statistics.median(record_times_ms)
        rec_p95 = sorted(record_times_ms)[int(0.95 * len(record_times_ms))]
        base_med = statistics.median(baseline_times_ms)

        print(f"Exact-reproduction rate: {exact_matches}/50 ({rate:.1f}%)")
        print(f"Mismatches: {mismatches or 'none'}")
        print(f"Recording run median: {rec_med:.2f} ms, p95: {rec_p95:.2f} ms")
        print(f"Unpatched httpx call median: {base_med:.2f} ms")


if __name__ == "__main__":
    main()
