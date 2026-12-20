# Limitations

- **HTTPX-only capture:** Non-`httpx` clients (`requests`, `urllib`, `aiohttp`, raw sockets) are not captured or replayed (see `ADR-001`).
- **Non-determinism:** Live LLM calls are non-deterministic; `tracewell.seed(n)` seeds `random` and `numpy` locally, not remote model weights.
- **Grounding baseline:** `answer_grounded_in(..., method="token_overlap")` is a lexical overlap check and does not detect semantic contradictions or paraphrasing.
- **Statistical power:** Small `--budget-runs` (e.g. 5) cannot reliably detect small regressions; `tracewell gate` prints the minimum detectable effect on every run.
- **Shrink & Blame (Experimental):** `shrink` and `blame` are heuristics. `blame` patches one step at a time and cannot isolate multi-step interacting faults.
