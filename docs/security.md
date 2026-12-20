# Security & Threat Model

## What Is Recorded
- HTTP requests/responses matching `capture.llm_path_patterns` (e.g. `/chat/completions`, `/messages`).
- `@tool` arguments and return values.
- Environment fingerprint (OS, Python version, `httpx`/`openai`/`anthropic`/`pydantic` versions).

## Protections
- **Header Allowlist:** Only `content-type` and `accept` are ever written to cassettes. `Authorization`, `x-api-key`, cookies, and org/project headers are dropped.
- **Body Redaction Hook:** `redact.body_paths` in `tracewell.toml` replaces matching JSON paths with `"[REDACTED]"` in stored blobs (hashed *before* redaction so replay still matches).
- **Secret/PII Scanner:** Run `tracewell scan` before committing cassettes to git.

## Threat Model
Cassettes may still contain sensitive user prompts or PII in message bodies. Review cassettes or configure `redact.body_paths` and run `tracewell scan` before committing `.tracewell/` or `tests/__tracewell__/` to version control.
