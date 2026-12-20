"""HTTPX client hooking for recording and replaying LLM HTTP calls."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import httpx

from tracewell.capture.context import RunContext, get_active_run
from tracewell.capture.streaming import RecordedAsyncStream, RecordedSyncStream
from tracewell.cassette.canon import hash_request
from tracewell.cassette.models import Step, StepError, StepMeta
from tracewell.cassette.redact import filter_headers, redact_body

_HOOK_INSTALLED = False
_ORIG_SYNC_SEND: Callable[..., httpx.Response] | None = None
_ORIG_ASYNC_SEND: Callable[..., Any] | None = None


def _matches_llm_url(url: httpx.URL, ctx: RunContext) -> bool:
    path = url.path
    path_patterns = ctx.config.capture.llm_path_patterns
    if path_patterns and not any(p in path for p in path_patterns):
        return False
    host_patterns = ctx.config.capture.llm_host_patterns
    return not (host_patterns and not any(h in url.host for h in host_patterns))


def _parse_request_body(request: httpx.Request) -> Any:
    raw = request.content
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return raw.decode("utf-8", errors="replace")


def _extract_llm_meta(
    req_body: Any,
    resp_body: Any,
    status_code: int | None,
    retry_attempt: int | None = None,
) -> StepMeta:
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None

    if isinstance(req_body, dict) and isinstance(req_body.get("model"), str):
        model = req_body["model"]

    if isinstance(resp_body, dict):
        if isinstance(resp_body.get("model"), str):
            model = resp_body["model"]
        usage = resp_body.get("usage")
        if isinstance(usage, dict):
            if isinstance(usage.get("prompt_tokens"), int):
                tokens_in = usage["prompt_tokens"]
            elif isinstance(usage.get("input_tokens"), int):
                tokens_in = usage["input_tokens"]
            if isinstance(usage.get("completion_tokens"), int):
                tokens_out = usage["completion_tokens"]
            elif isinstance(usage.get("output_tokens"), int):
                tokens_out = usage["output_tokens"]

    return StepMeta(
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        http_status=status_code,
        retry_attempt=retry_attempt,
    )


def _build_request_record(request: httpx.Request, req_body: Any, ctx: RunContext) -> dict[str, Any]:
    redacted_body = redact_body(req_body, ctx.config.redact.body_paths)
    return {
        "method": request.method,
        "url": str(request.url),
        "headers": filter_headers(request.headers),
        "body": redacted_body,
    }


def _reconstruct_response(
    request: httpx.Request,
    status_code: int,
    headers: dict[str, str],
    content: bytes,
) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        headers=headers,
        content=content,
        request=request,
    )


def _record_sync(
    self: httpx.Client,
    request: httpx.Request,
    ctx: RunContext,
    orig_send: Callable[..., httpx.Response],
    **kwargs: Any,
) -> httpx.Response:
    req_body = _parse_request_body(request)
    req_hash = hash_request(
        method=request.method,
        url=str(request.url),
        body=req_body,
        volatile_fields=ctx.config.canon.volatile_fields,
        include_query=ctx.config.canon.include_query,
    )
    req_record = _build_request_record(request, req_body, ctx)
    req_blob = ctx.store.put_json_blob(ctx.run_id, req_record)

    step_id = uuid.uuid4().hex[:12]
    parent_id = ctx.current_parent_id()
    seq = ctx.next_seq()
    started_at = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()

    is_stream = bool(kwargs.get("stream", False))

    try:
        response = orig_send(self, request, **kwargs)
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        step = Step(
            step_id=step_id,
            parent_id=parent_id,
            seq=seq,
            kind="llm",
            name=request.url.path,
            request_hash=req_hash,
            request_blob=req_blob,
            started_at=started_at,
            duration_ms=round(duration_ms, 3),
            error=StepError(type=type(exc).__name__, message=str(exc)),
            meta=_extract_llm_meta(req_body, None, None),
        )
        ctx.record_step(step)
        raise

    if is_stream:
        resp_headers = filter_headers(response.headers)
        status_code = response.status_code

        def on_stream_complete(chunks: list[dict[str, Any]], total_ms: float) -> None:
            chunks_blob = ctx.store.put_json_blob(ctx.run_id, chunks)
            resp_meta_blob = ctx.store.put_json_blob(
                ctx.run_id,
                {"status_code": status_code, "headers": resp_headers, "stream": True},
            )
            step = Step(
                step_id=step_id,
                parent_id=parent_id,
                seq=seq,
                kind="llm",
                name=request.url.path,
                request_hash=req_hash,
                request_blob=req_blob,
                response_blob=resp_meta_blob,
                stream_chunks_blob=chunks_blob,
                started_at=started_at,
                duration_ms=round(total_ms, 3),
                meta=_extract_llm_meta(req_body, None, status_code),
            )
            ctx.record_step(step)

        wrapped_stream = RecordedSyncStream(response.stream, on_stream_complete)  # type: ignore[arg-type]
        return httpx.Response(
            status_code=status_code,
            headers=response.headers,
            stream=wrapped_stream,
            request=request,
        )

    raw_content = response.read()
    duration_ms = (time.perf_counter() - t0) * 1000.0
    try:
        parsed_resp = json.loads(raw_content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed_resp = raw_content.decode("utf-8", errors="replace")

    resp_record = {
        "status_code": response.status_code,
        "headers": filter_headers(response.headers),
        "body": redact_body(parsed_resp, ctx.config.redact.body_paths),
    }
    resp_blob = ctx.store.put_json_blob(ctx.run_id, resp_record)
    step = Step(
        step_id=step_id,
        parent_id=parent_id,
        seq=seq,
        kind="llm",
        name=request.url.path,
        request_hash=req_hash,
        request_blob=req_blob,
        response_blob=resp_blob,
        started_at=started_at,
        duration_ms=round(duration_ms, 3),
        meta=_extract_llm_meta(req_body, parsed_resp, response.status_code),
    )
    ctx.record_step(step)
    return _reconstruct_response(request, response.status_code, dict(response.headers), raw_content)


async def _record_async(
    self: httpx.AsyncClient,
    request: httpx.Request,
    ctx: RunContext,
    orig_send: Callable[..., Any],
    **kwargs: Any,
) -> httpx.Response:
    req_body = _parse_request_body(request)
    req_hash = hash_request(
        method=request.method,
        url=str(request.url),
        body=req_body,
        volatile_fields=ctx.config.canon.volatile_fields,
        include_query=ctx.config.canon.include_query,
    )
    req_record = _build_request_record(request, req_body, ctx)
    req_blob = ctx.store.put_json_blob(ctx.run_id, req_record)

    step_id = uuid.uuid4().hex[:12]
    parent_id = ctx.current_parent_id()
    seq = ctx.next_seq()
    started_at = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()

    is_stream = bool(kwargs.get("stream", False))

    try:
        response: httpx.Response = await orig_send(self, request, **kwargs)
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        step = Step(
            step_id=step_id,
            parent_id=parent_id,
            seq=seq,
            kind="llm",
            name=request.url.path,
            request_hash=req_hash,
            request_blob=req_blob,
            started_at=started_at,
            duration_ms=round(duration_ms, 3),
            error=StepError(type=type(exc).__name__, message=str(exc)),
            meta=_extract_llm_meta(req_body, None, None),
        )
        ctx.record_step(step)
        raise

    if is_stream:
        resp_headers = filter_headers(response.headers)
        status_code = response.status_code

        def on_stream_complete(chunks: list[dict[str, Any]], total_ms: float) -> None:
            chunks_blob = ctx.store.put_json_blob(ctx.run_id, chunks)
            resp_meta_blob = ctx.store.put_json_blob(
                ctx.run_id,
                {"status_code": status_code, "headers": resp_headers, "stream": True},
            )
            step = Step(
                step_id=step_id,
                parent_id=parent_id,
                seq=seq,
                kind="llm",
                name=request.url.path,
                request_hash=req_hash,
                request_blob=req_blob,
                response_blob=resp_meta_blob,
                stream_chunks_blob=chunks_blob,
                started_at=started_at,
                duration_ms=round(total_ms, 3),
                meta=_extract_llm_meta(req_body, None, status_code),
            )
            ctx.record_step(step)

        wrapped_stream = RecordedAsyncStream(response.stream, on_stream_complete)  # type: ignore[arg-type]
        return httpx.Response(
            status_code=status_code,
            headers=response.headers,
            stream=wrapped_stream,
            request=request,
        )

    raw_content = await response.aread()
    duration_ms = (time.perf_counter() - t0) * 1000.0
    try:
        parsed_resp = json.loads(raw_content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed_resp = raw_content.decode("utf-8", errors="replace")

    resp_record = {
        "status_code": response.status_code,
        "headers": filter_headers(response.headers),
        "body": redact_body(parsed_resp, ctx.config.redact.body_paths),
    }
    resp_blob = ctx.store.put_json_blob(ctx.run_id, resp_record)
    step = Step(
        step_id=step_id,
        parent_id=parent_id,
        seq=seq,
        kind="llm",
        name=request.url.path,
        request_hash=req_hash,
        request_blob=req_blob,
        response_blob=resp_blob,
        started_at=started_at,
        duration_ms=round(duration_ms, 3),
        meta=_extract_llm_meta(req_body, parsed_resp, response.status_code),
    )
    ctx.record_step(step)
    return _reconstruct_response(request, response.status_code, dict(response.headers), raw_content)


def init(project: str | None = None) -> None:
    """Install Tracewell HTTPX hooks idempotently.

    Args:
        project: Optional project identifier (reserved for future use).
    """
    global _HOOK_INSTALLED, _ORIG_SYNC_SEND, _ORIG_ASYNC_SEND
    _ = project
    if _HOOK_INSTALLED:
        return

    _ORIG_SYNC_SEND = httpx.Client.send
    _ORIG_ASYNC_SEND = httpx.AsyncClient.send

    def patched_sync_send(
        self: httpx.Client, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        assert _ORIG_SYNC_SEND is not None
        ctx = get_active_run()
        if ctx is None or ctx.mode == "off" or not _matches_llm_url(request.url, ctx):
            return _ORIG_SYNC_SEND(self, request, **kwargs)
        if ctx.mode == "record":
            return _record_sync(self, request, ctx, _ORIG_SYNC_SEND, **kwargs)
        if ctx.mode == "replay" and ctx.replay_engine is not None:
            req_body = _parse_request_body(request)
            return ctx.replay_engine.replay_http_sync(
                request=request,
                req_body=req_body,
                fallback=lambda: _ORIG_SYNC_SEND(self, request, **kwargs),
            )
        return _ORIG_SYNC_SEND(self, request, **kwargs)

    async def patched_async_send(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        assert _ORIG_ASYNC_SEND is not None
        ctx = get_active_run()
        if ctx is None or ctx.mode == "off" or not _matches_llm_url(request.url, ctx):
            return await _ORIG_ASYNC_SEND(self, request, **kwargs)
        if ctx.mode == "record":
            return await _record_async(self, request, ctx, _ORIG_ASYNC_SEND, **kwargs)
        if ctx.mode == "replay" and ctx.replay_engine is not None:
            req_body = _parse_request_body(request)
            return await ctx.replay_engine.replay_http_async(
                request=request,
                req_body=req_body,
                fallback=lambda: _ORIG_ASYNC_SEND(self, request, **kwargs),
            )
        return await _ORIG_ASYNC_SEND(self, request, **kwargs)

    httpx.Client.send = patched_sync_send  # type: ignore[method-assign]
    httpx.AsyncClient.send = patched_async_send  # type: ignore[method-assign]
    _HOOK_INSTALLED = True
