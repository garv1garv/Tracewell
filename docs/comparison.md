# Comparison

This table compares Tracewell with observability/evaluation platforms and plain HTTP VCR libraries based on their documented capabilities (checked 2026-12-20). Anything not directly verified is marked `not verified`.

| Tool | Primary Focus | Local-First / No Server | Offline HTTP Replay in `pytest` | Statistical CI Gate (SPRT + Bootstrap) | OpenTelemetry Export |
|---|---|---|---|---|---|
| **Tracewell** | Turn agent failures into offline `pytest` regression tests | Yes | Yes (`httpx` + `@tool`) | Yes | Yes (OTLP JSON) |
| **Langfuse** | Open-source/cloud tracing, prompt management, datasets & evals | Self-hostable server | `not verified` (SDK dataset evals) | `not verified` | Yes |
| **LangSmith** | Tracing, dataset versioning, experiment comparison | Cloud / enterprise | `not verified` (SDK dataset evals) | `not verified` | `not verified` |
| **Braintrust** | Evaluation-first logging, playground, CI/CD experiments | Cloud | `not verified` | `not verified` | `not verified` |
| **Arize Phoenix** | OpenTelemetry-based (OpenInference) tracing & evals | Local or cloud server | `not verified` | `not verified` | Yes (native) |
| **VCR.py / pytest-recording** | Generic HTTP record/replay | Yes | Yes (HTTP only, no `@tool` or trace DSL) | No | No |
