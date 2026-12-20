"""Offline replay engine matching requests by canonical request_hash."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx

from tracewell.capture.streaming import ReplayAsyncStream, ReplaySyncStream
from tracewell.cassette.canon import hash_request
from tracewell.cassette.models import Step, StepError
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig
from tracewell.replay.divergence import DivergenceReport, build_divergence_report


class ReplayDivergenceError(RuntimeError):
    """Raised in strict replay mode when an outgoing call does not match the cassette."""

    def __init__(self, report: DivergenceReport) -> None:
        self.report = report
        super().__init__(
            f"Replay diverged at step #{report.step_number} ({report.kind}: {report.name}). "
            f"{report.likely_cause}"
        )


def _raise_recorded_error(err: StepError, request: httpx.Request | None = None) -> None:
    """Re-raise a recorded exception type and message."""
    exc_map: dict[str, type[Exception]] = {
        "TimeoutException": httpx.TimeoutException,
        "ReadTimeout": httpx.ReadTimeout,
        "ConnectTimeout": httpx.ConnectTimeout,
        "ConnectError": httpx.ConnectError,
        "RequestError": httpx.RequestError,
        "ValueError": ValueError,
        "RuntimeError": RuntimeError,
        "KeyError": KeyError,
        "TypeError": TypeError,
    }
    exc_cls = exc_map.get(err.type)
    if exc_cls is not None:
        if issubclass(exc_cls, httpx.RequestError) and request is not None:
            raise exc_cls(err.message, request=request)
        raise exc_cls(err.message)
    raise RuntimeError(f"{err.type}: {err.message}")


class ReplayEngine:
    """Matches outgoing LLM and tool calls against recorded cassette steps."""

    def __init__(
        self,
        run_id: str,
        store: CassetteStore,
        config: TracewellConfig,
        mode: Literal["strict", "passthrough"] = "strict",
        tools_mode: Literal["stub", "live"] = "stub",
    ) -> None:
        self.run_id = run_id
        self.store = store
        self.config = config
        self.mode = mode
        self.tools_mode = tools_mode
        self.steps = store.load_steps(run_id)
        self._queues: dict[str, deque[Step]] = defaultdict(deque)
        for s in sorted(self.steps, key=lambda x: x.seq):
            self._queues[s.request_hash].append(s)
        self._step_counter = 0
        self.live_steps: list[int] = []

    def _pop_step(self, req_hash: str) -> Step | None:
        q = self._queues.get(req_hash)
        if q:
            return q.popleft()
        return None

    def unconsumed_steps(self) -> list[Step]:
        """Return all recorded steps that were never requested during replay."""
        remaining: list[Step] = []
        for q in self._queues.values():
            remaining.extend(q)
        remaining.sort(key=lambda s: s.seq)
        return remaining

    def _handle_miss(self, kind: str, name: str, actual_body: Any) -> DivergenceReport:
        return build_divergence_report(
            run_id=self.run_id,
            store=self.store,
            step_number=self._step_counter,
            kind=kind,
            name=name,
            actual_body=actual_body,
            candidates=self.steps,
        )

    def _build_http_response(
        self, request: httpx.Request, step: Step, is_async: bool
    ) -> httpx.Response:
        if step.error is not None:
            _raise_recorded_error(step.error, request=request)

        assert step.response_blob is not None
        resp_record = self.store.get_json_blob(self.run_id, step.response_blob)
        status_code = int(resp_record.get("status_code", 200))
        headers = dict(resp_record.get("headers", {}))

        if step.stream_chunks_blob is not None:
            chunks = self.store.get_json_blob(self.run_id, step.stream_chunks_blob)
            stream: Any = ReplayAsyncStream(chunks) if is_async else ReplaySyncStream(chunks)
            return httpx.Response(
                status_code=status_code,
                headers=headers,
                stream=stream,
                request=request,
            )

        body = resp_record.get("body")
        if isinstance(body, (dict, list)):
            content = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            content = body.encode("utf-8")
        else:
            content = b""

        return httpx.Response(
            status_code=status_code,
            headers=headers,
            content=content,
            request=request,
        )

    def replay_http_sync(
        self,
        request: httpx.Request,
        req_body: Any,
        fallback: Callable[[], httpx.Response],
    ) -> httpx.Response:
        """Replay a synchronous HTTP request or handle miss according to mode."""
        self._step_counter += 1
        req_hash = hash_request(
            method=request.method,
            url=str(request.url),
            body=req_body,
            volatile_fields=self.config.canon.volatile_fields,
            include_query=self.config.canon.include_query,
        )
        step = self._pop_step(req_hash)
        if step is None:
            if self.mode == "passthrough":
                self.live_steps.append(self._step_counter)
                return fallback()
            raise ReplayDivergenceError(self._handle_miss("llm", request.url.path, req_body))
        return self._build_http_response(request, step, is_async=False)

    async def replay_http_async(
        self,
        request: httpx.Request,
        req_body: Any,
        fallback: Callable[[], Awaitable[httpx.Response]],
    ) -> httpx.Response:
        """Replay an asynchronous HTTP request or handle miss according to mode."""
        self._step_counter += 1
        req_hash = hash_request(
            method=request.method,
            url=str(request.url),
            body=req_body,
            volatile_fields=self.config.canon.volatile_fields,
            include_query=self.config.canon.include_query,
        )
        step = self._pop_step(req_hash)
        if step is None:
            if self.mode == "passthrough":
                self.live_steps.append(self._step_counter)
                return await fallback()
            raise ReplayDivergenceError(self._handle_miss("llm", request.url.path, req_body))
        return self._build_http_response(request, step, is_async=True)

    def replay_tool(self, tool_name: str, req_hash: str, serialized_args: Any) -> Any:
        """Replay a recorded @tool call."""
        self._step_counter += 1
        step = self._pop_step(req_hash)
        if step is None:
            raise ReplayDivergenceError(self._handle_miss("tool", tool_name, serialized_args))
        if step.error is not None:
            _raise_recorded_error(step.error)
        assert step.response_blob is not None
        resp_record = self.store.get_json_blob(self.run_id, step.response_blob)
        return resp_record.get("result")
