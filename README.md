# Tracewell

Tracewell turns agent failures into regression tests and runs them cheaply in CI. Record a run, replay it offline, pin the failure as a test, and gate PRs with statistics that tolerate LLM noise. Works with Langfuse and Phoenix via OpenTelemetry.

## Quickstart

```bash
pip install tracewell

# 1. Run the built-in buggy agent demo (records & replays offline)
tracewell demo

# 2. Record your own agent
tracewell record --name my-run -- python my_agent.py

# 3. Freeze a run as an offline pytest regression test
tracewell test add <run_id>

# 4. Run tests offline in CI
pytest --tracewell=replay

# 5. Gate PRs statistically
tracewell gate --baseline origin/main --budget-runs 5
```

## Measured Benchmark Results

- **Exact-reproduction rate** ([bench/repro_rate.py](bench/repro_rate.py)): `50/50 (100.0%)`, recording median `62.63 ms` (p95 `75.78 ms`).
- **Gate quality** ([bench/gate_quality.py](bench/gate_quality.py) -> [docs/results.md](docs/results.md)): at 30 pp regression (budget 10), SPRT detects `0.750` in `5.84` avg runs vs `0.305` naive single-run; false-block rate `0.020` (SPRT) / `0.005` (bootstrap) vs `0.085` (naive).
- **Shrink & Blame (Experimental)** ([bench/shrink_blame.py](bench/shrink_blame.py)): `100.0%` top-1/top-3 blame accuracy and `100.0%` same-failure verification on 24 synthetic single-culprit scenarios (median shrink ratio `0.125`, avg `6.5` replays).

## Documentation
- [Cassette Format](docs/cassette-format.md)
- [Assertion DSL](docs/assertions.md)
- [Gate Statistics](docs/gate-statistics.md)
- [GitHub Action](docs/github-action.md)
- [Security & Threat Model](docs/security.md)
- [Comparison](docs/comparison.md)
- [Limitations](docs/limitations.md)
