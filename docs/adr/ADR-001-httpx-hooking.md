# ADR-001: HTTPX-Level Hooking for LLM Capture and Replay

## Status
Accepted (Phase 1)

## Context
Tracewell needs to record and replay LLM HTTP calls across multiple SDKs (OpenAI, Anthropic, LiteLLM, Ollama/vLLM OpenAI-compatible endpoints) without requiring users to rewrite their agent code or wrap every SDK client manually.

## Decision
Patch `httpx.Client.send` and `httpx.AsyncClient.send` once via `tracewell.init()`.

- **Why:** `httpx` is the underlying HTTP transport for the official OpenAI Python SDK, Anthropic Python SDK, and LiteLLM, and is standard for calling local endpoints like Ollama. Intercepting at `.send()` captures both sync and async calls, streaming responses, HTTP errors, timeouts, and SDK-level retries in one place.
- **URL filtering:** Only requests matching configured LLM path patterns (e.g. `/chat/completions`, `/messages`, `/embeddings`) are recorded; all other HTTP traffic passes through untouched.

## Consequences & Limits
- **Non-httpx clients are unsupported:** Calls made via `requests`, `urllib`, `aiohttp`, or raw `socket` are not captured or replayed.
- **Process-local:** `tracewell.init()` must be called in the Python process making the `httpx` calls (the CLI passes mode/run via `TRACEWELL_*` environment variables).
