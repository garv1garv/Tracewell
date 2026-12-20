# Tracewell

Tracewell turns agent failures into regression tests and runs them cheaply in CI. Record a run, replay it offline, pin the failure as a test, and gate PRs with statistics that tolerate LLM noise. Works with Langfuse and Phoenix via OpenTelemetry.

## Quickstart

```bash
pip install tracewell

# 1. Run the built-in buggy agent demo (records & replays offline)
tracewell demo

# 2. Initialize Tracewell in your project (creates tracewell.toml + starter test)
tracewell init
```

### Instrument your own agent

```python
import httpx
import tracewell

@tracewell.tool
def lookup_user(user_id: str) -> dict[str, str]:
    return {"user_id": user_id, "tier": "pro"}

with tracewell.run(name="my-agent") as rec:
    user = lookup_user("u1")
    resp = httpx.post(
        "http://localhost:11434/v1/chat/completions",
        json={
            "model": "llama3.2",
            "messages": [{"role": "user", "content": f"Greet {user['tier']} user"}],
        },
    )
    rec.set_output(resp.json()["choices"][0]["message"]["content"])
```

### Record, freeze, and run offline in CI

```bash
tracewell record --name my-agent -- python my_agent.py
tracewell ls
tracewell show <run_id>
tracewell test add <run_id>
pytest --tracewell=replay
```

## CLI Reference

| Command | Purpose |
|---|---|
| `tracewell init` | Scaffold `tracewell.toml` and a starter `pytest` file |
| `tracewell demo` | Record and replay the built-in buggy support agent |
| `tracewell record -- <cmd>` | Record LLM (`httpx`) and `@tool` calls into a cassette |
| `tracewell replay <run_id>` | Replay offline (`--strict` or `--passthrough`, `--tools stub\|live`) |
| `tracewell ls` | List recorded runs with status, steps, tokens, cost, duration |
| `tracewell show <run_id>` | Show run summary and parent/child step tree |
| `tracewell test add <run_id>` | Freeze a run as a `pytest` file with suggested assertions |
| `tracewell prune` | Remove unreferenced test cassettes |
| `tracewell gate --baseline <ref>` | Run statistical CI gate (bootstrap CI + Wald's SPRT) |
| `tracewell cache gc` | Evict oldest entries in `.tracewell/cache` |
| `tracewell export-otel <run_id>` | Export run as OpenTelemetry OTLP-style JSON |
| `tracewell scan` | Scan cassettes for likely secrets or PII before committing |
| `tracewell shrink <run_id>` | `[Experimental]` Delta-debug a failing trace to minimal steps |
| `tracewell blame <run_id> --good <id>` | `[Experimental]` Rank candidate culprit steps via counterfactual patching |

## Assertion DSL (`tracewell.assertions`)

```python
from tracewell.assertions import (
    answer_grounded_in,
    call,
    called_with,
    cost_under,
    every,
    latency_under,
    max_calls,
    min_calls,
    never,
    no_error_steps,
    output_contains,
    output_json_schema,
    output_matches,
    steps_under,
)

agent_run.assert_that(
    no_error_steps(),
    never(call("issue_refund"), before=call("verify_identity")),
    every(call("issue_refund"), requires=call("verify_identity")),
    max_calls("search_orders", 2),
    output_contains("shipped"),
)
```

## Measured Benchmark Results

- **Exact-reproduction rate** ([bench/repro_rate.py](bench/repro_rate.py)): `50/50 (100.0%)`, recording median `62.63 ms` (p95 `75.78 ms`), unpatched `httpx` median `0.15 ms`.
- **Time to test** ([bench/time_to_test.py](bench/time_to_test.py)): `6.59 s` end-to-end (`record` -> `test add` -> offline `pytest` pass -> bug caught), `2` manual steps.
- **Gate quality** ([bench/gate_quality.py](bench/gate_quality.py) -> [docs/results.md](docs/results.md)): at 30 pp regression (budget 10), SPRT detects `0.750` in `5.84` avg runs vs `0.305` naive single-run; false-block rate `0.020` (SPRT) / `0.005` (bootstrap) vs `0.085` (naive).
- **Shrink & Blame (Experimental)** ([bench/shrink_blame.py](bench/shrink_blame.py)): `100.0%` top-1/top-3 blame accuracy and `100.0%` same-failure verification on 24 synthetic single-culprit scenarios (median shrink ratio `0.125`, avg `6.5` replays).

## How It Works

```mermaid
flowchart LR
    A[Agent Run] -->|httpx + @tool| B[Cassette v1]
    B -->|offline| C[tracewell replay]
    B -->|freeze| D[pytest --tracewell=replay]
    B -->|SPRT + Bootstrap| E[tracewell gate]
    B -->|OTLP JSON| F[Langfuse / Phoenix]
```

## Configuration (`tracewell.toml`)

```toml
[tracewell]
dir = ".tracewell"

[capture]
llm_path_patterns = ["/chat/completions", "/completions", "/embeddings", "/messages"]

[canon]
volatile_fields = ["user", "request_id", "x-request-id", "timeout", "stream_options.include_usage"]

[redact]
body_paths = ["metadata.user_email"]

[prices]
"gpt-4o-mini" = [0.15, 0.60]
"gpt-4o" = [2.50, 10.00]
```

## GitHub Actions CI

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.11"
- run: pip install tracewell
- run: pytest --tracewell=replay
- uses: ./action
  with:
    baseline: origin/main
    budget: "5"
    github-token: ${{ secrets.GITHUB_TOKEN }}
```

## Limitations

- **HTTPX-only capture:** Non-`httpx` clients (`requests`, `urllib`, `aiohttp`) are not captured.
- **Non-determinism:** Live LLM calls are non-deterministic; `tracewell.seed(n)` seeds `random` and `numpy` locally.
- **Statistical power:** Small `--budget-runs` cannot reliably detect small regressions; `tracewell gate` prints the minimum detectable effect on every run.
- **Shrink & Blame:** Experimental heuristics; `blame` patches one step at a time and cannot isolate multi-step interacting faults.

## Documentation

- [Cassette Format](docs/cassette-format.md)
- [Assertion DSL](docs/assertions.md)
- [Gate Statistics](docs/gate-statistics.md)
- [GitHub Action](docs/github-action.md)
- [Security & Threat Model](docs/security.md)
- [Comparison](docs/comparison.md)
- [Limitations](docs/limitations.md)

## Troubleshooting & FAQ

- **Replay diverged on a timestamp or request ID?** Add the field path to `[canon] volatile_fields` in `tracewell.toml`.
- **Using a non-`httpx` client (`requests`, `aiohttp`)?** Only `httpx` is hooked in v0.1.0; wrap external calls with `@tracewell.tool` instead.
- **Worried about secrets in cassettes?** Headers are filtered by a strict allowlist (`content-type`, `accept`), and `tracewell scan` checks cassettes for common secret/PII patterns before you commit.

## Contributing & License

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under the MIT License.
