"""OpenTelemetry GenAI OTLP-style JSON exporter.

Spec reference: OpenTelemetry GenAI Semantic Conventions (Development status,
open-telemetry/semantic-conventions-genai, checked 2026-12-20).
All OTel attribute names are isolated in this single mapping file.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from tracewell.cassette.models import Manifest, Step

# Single mapping of OTel GenAI attribute names
OTEL_ATTRS = {
    "operation_name": "gen_ai.operation.name",
    "request_model": "gen_ai.request.model",
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
    "tool_name": "gen_ai.tool.name",
    "tracewell_run_id": "tracewell.run_id",
    "tracewell_step_seq": "tracewell.step.seq",
    "http_status": "http.response.status_code",
}


def _iso_to_unix_ns(iso_str: str) -> int:
    dt = datetime.fromisoformat(iso_str)
    return int(dt.timestamp() * 1_000_000_000)


def _hex_id(seed: str, length: int) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:length]


def _step_to_span(
    manifest: Manifest, step: Step, trace_id: str, root_span_id: str
) -> dict[str, Any]:
    start_ns = _iso_to_unix_ns(step.started_at)
    end_ns = start_ns + int(step.duration_ms * 1_000_000)
    span_id = _hex_id(f"{manifest.run_id}:{step.step_id}", 16)
    parent_span_id = (
        _hex_id(f"{manifest.run_id}:{step.parent_id}", 16) if step.parent_id else root_span_id
    )

    attrs: list[dict[str, Any]] = [
        {"key": OTEL_ATTRS["tracewell_step_seq"], "value": {"intValue": str(step.seq)}},
    ]

    if step.kind == "llm":
        op = "embeddings" if "embeddings" in step.name else "chat"
        attrs.append({"key": OTEL_ATTRS["operation_name"], "value": {"stringValue": op}})
        if step.meta.model:
            attrs.append(
                {"key": OTEL_ATTRS["request_model"], "value": {"stringValue": step.meta.model}}
            )
            span_name = f"{op} {step.meta.model}"
        else:
            span_name = f"{op} {step.name}"
        if step.meta.tokens_in is not None:
            attrs.append(
                {"key": OTEL_ATTRS["input_tokens"], "value": {"intValue": str(step.meta.tokens_in)}}
            )
        if step.meta.tokens_out is not None:
            attrs.append(
                {
                    "key": OTEL_ATTRS["output_tokens"],
                    "value": {"intValue": str(step.meta.tokens_out)},
                }
            )
        if step.meta.http_status is not None:
            attrs.append(
                {
                    "key": OTEL_ATTRS["http_status"],
                    "value": {"intValue": str(step.meta.http_status)},
                }
            )
    else:
        attrs.append(
            {"key": OTEL_ATTRS["operation_name"], "value": {"stringValue": "execute_tool"}}
        )
        attrs.append({"key": OTEL_ATTRS["tool_name"], "value": {"stringValue": step.name}})
        span_name = f"execute_tool {step.name}"

    status = {"code": 2, "message": step.error.message} if step.error else {"code": 1}

    return {
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": parent_span_id,
        "name": span_name,
        "kind": 3 if step.kind == "llm" else 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attrs,
        "status": status,
    }


def export_run_otel(manifest: Manifest, steps: list[Step]) -> dict[str, Any]:
    """Convert a Tracewell run (manifest + steps) to OTLP-style JSON."""
    trace_id = _hex_id(manifest.run_id, 32)
    root_span_id = _hex_id(f"{manifest.run_id}:root", 16)
    start_ns = _iso_to_unix_ns(manifest.started_at)
    end_ns = _iso_to_unix_ns(manifest.ended_at) if manifest.ended_at else start_ns

    root_span: dict[str, Any] = {
        "traceId": trace_id,
        "spanId": root_span_id,
        "name": f"invoke_agent {manifest.name or manifest.run_id}",
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": [
            {"key": OTEL_ATTRS["operation_name"], "value": {"stringValue": "invoke_agent"}},
            {"key": OTEL_ATTRS["tracewell_run_id"], "value": {"stringValue": manifest.run_id}},
        ],
        "status": {"code": 2 if manifest.status == "error" else 1},
    }

    spans = [root_span, *[_step_to_span(manifest, s, trace_id, root_span_id) for s in steps]]
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "tracewell"}},
                        {
                            "key": "service.version",
                            "value": {"stringValue": manifest.tracewell_version},
                        },
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "tracewell", "version": manifest.tracewell_version},
                        "spans": spans,
                    }
                ],
            }
        ]
    }
