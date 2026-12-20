# Cassette Format (Version 1)

Each recorded run is stored in `.tracewell/runs/<run_id>/`:

```text
.tracewell/runs/<run_id>/
  manifest.json         Run metadata, status ("ok" | "error"), environment fingerprint
  steps.jsonl           One JSON-serialized Step per line in execution order
  blobs/<sha256>        Content-addressed request/response/stream/output payloads
```

## `manifest.json`
- `format_version` (`int`): Must be `1`. Loaders reject unknown versions with an actionable error.
- `run_id`, `name`, `tags`, `started_at`, `ended_at`, `command`, `python_version`, `tracewell_version`, `seed`, `status` (`"ok"` or `"error"`), `final_output_blob`, `env_fingerprint`.
- Writes are atomic (temp file + `os.replace`). If a run crashes mid-execution, `manifest.json` is updated with `status: "error"` and remains loadable.

## `steps.jsonl`
Each line is a JSON object with:
- `step_id`, `parent_id`, `seq`, `kind` (`"llm"` | `"tool"`), `name`
- `request_hash`, `request_blob`, `response_blob`, `stream_chunks_blob` (nullable)
- `started_at`, `duration_ms`, `error` (nullable `{type, message}`), `meta` (`model`, `tokens_in`, `tokens_out`, `http_status`, `retry_attempt`)

## Security & Redaction
- **Header allowlist:** Only `content-type` and `accept` are ever persisted. `Authorization`, `x-api-key`, cookies, and org/project headers are dropped before storage.
- **Body redaction hook:** `redact.body_paths` in `tracewell.toml` replaces matching JSON paths with `"[REDACTED]"` in stored blobs.
  - **Tradeoff:** `request_hash` is computed *before* redaction so replay still matches live requests, which means the SHA-256 hash is derived from the unredacted payload while the stored blob has the sensitive value removed.
