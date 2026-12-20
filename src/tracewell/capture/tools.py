"""@tool decorator for recording and replaying tool calls."""

from __future__ import annotations

import dataclasses
import functools
import inspect
import time
import uuid
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, TypeVar, overload

from pydantic import BaseModel

from tracewell.capture.context import get_active_run
from tracewell.cassette.canon import hash_request
from tracewell.cassette.models import Step, StepError

F = TypeVar("F", bound=Callable[..., Any])


class ToolSerializationError(TypeError):
    """Raised when a tool argument or return value cannot be serialized."""


def to_json_compatible(value: Any) -> Any:
    """Convert common Python types to JSON-compatible structures.

    Supports primitives, lists, tuples, dicts, datetime/date, Decimal,
    dataclasses, and Pydantic BaseModel. Raises ToolSerializationError on
    unknown types.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, BaseModel):
        return to_json_compatible(value.model_dump())
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_json_compatible(dataclasses.asdict(value))
    if isinstance(value, (list, tuple)):
        return [to_json_compatible(item) for item in value]
    if isinstance(value, dict):
        return {str(k): to_json_compatible(v) for k, v in value.items()}
    raise ToolSerializationError(
        f"Cannot serialize value of type '{type(value).__name__}' in @tool. "
        "Supported types: primitives, list, tuple, dict, datetime, date, Decimal, "
        "dataclass, and Pydantic BaseModel. Convert it to a dict or string first."
    )


def _bind_args(func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    sig = inspect.signature(func)
    bound = sig.bind(*args, **kwargs)
    bound.apply_defaults()
    return to_json_compatible(dict(bound.arguments))


@overload
def tool(func: F) -> F: ...


@overload
def tool(*, name: str | None = None) -> Callable[[F], F]: ...


def tool(func: F | None = None, *, name: str | None = None) -> Any:
    """Decorator that records and replays tool calls within an active Tracewell run.

    Works on both sync and async functions.
    """

    def decorator(fn: F) -> F:
        tool_name = name or fn.__name__

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                ctx = get_active_run()
                if ctx is None or ctx.mode == "off":
                    return await fn(*args, **kwargs)

                serialized_args = _bind_args(fn, args, kwargs)
                req_hash = hash_request(
                    method="TOOL",
                    url=f"/tool/{tool_name}",
                    body=serialized_args,
                )

                if ctx.mode == "replay" and ctx.replay_engine is not None:
                    if ctx.replay_engine.tools_mode == "live":
                        return await fn(*args, **kwargs)
                    return ctx.replay_engine.replay_tool(
                        tool_name=tool_name,
                        req_hash=req_hash,
                        serialized_args=serialized_args,
                    )

                step_id = uuid.uuid4().hex[:12]
                parent_id = ctx.current_parent_id()
                seq = ctx.next_seq()
                started_at = datetime.now().astimezone().isoformat()
                req_blob = ctx.store.put_json_blob(
                    ctx.run_id, {"tool": tool_name, "args": serialized_args}
                )
                t0 = time.perf_counter()
                try:
                    with ctx.step_scope(step_id):
                        result = await fn(*args, **kwargs)
                    duration_ms = (time.perf_counter() - t0) * 1000.0
                    resp_blob = ctx.store.put_json_blob(
                        ctx.run_id, {"result": to_json_compatible(result)}
                    )
                    ctx.record_step(
                        Step(
                            step_id=step_id,
                            parent_id=parent_id,
                            seq=seq,
                            kind="tool",
                            name=tool_name,
                            request_hash=req_hash,
                            request_blob=req_blob,
                            response_blob=resp_blob,
                            started_at=started_at,
                            duration_ms=round(duration_ms, 3),
                        )
                    )
                    return result
                except Exception as exc:
                    duration_ms = (time.perf_counter() - t0) * 1000.0
                    ctx.record_step(
                        Step(
                            step_id=step_id,
                            parent_id=parent_id,
                            seq=seq,
                            kind="tool",
                            name=tool_name,
                            request_hash=req_hash,
                            request_blob=req_blob,
                            started_at=started_at,
                            duration_ms=round(duration_ms, 3),
                            error=StepError(type=type(exc).__name__, message=str(exc)),
                        )
                    )
                    raise

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            ctx = get_active_run()
            if ctx is None or ctx.mode == "off":
                return fn(*args, **kwargs)

            serialized_args = _bind_args(fn, args, kwargs)
            req_hash = hash_request(
                method="TOOL",
                url=f"/tool/{tool_name}",
                body=serialized_args,
            )

            if ctx.mode == "replay" and ctx.replay_engine is not None:
                if ctx.replay_engine.tools_mode == "live":
                    return fn(*args, **kwargs)
                return ctx.replay_engine.replay_tool(
                    tool_name=tool_name,
                    req_hash=req_hash,
                    serialized_args=serialized_args,
                )

            step_id = uuid.uuid4().hex[:12]
            parent_id = ctx.current_parent_id()
            seq = ctx.next_seq()
            started_at = datetime.now().astimezone().isoformat()
            req_blob = ctx.store.put_json_blob(
                ctx.run_id, {"tool": tool_name, "args": serialized_args}
            )
            t0 = time.perf_counter()
            try:
                with ctx.step_scope(step_id):
                    result = fn(*args, **kwargs)
                duration_ms = (time.perf_counter() - t0) * 1000.0
                resp_blob = ctx.store.put_json_blob(
                    ctx.run_id, {"result": to_json_compatible(result)}
                )
                ctx.record_step(
                    Step(
                        step_id=step_id,
                        parent_id=parent_id,
                        seq=seq,
                        kind="tool",
                        name=tool_name,
                        request_hash=req_hash,
                        request_blob=req_blob,
                        response_blob=resp_blob,
                        started_at=started_at,
                        duration_ms=round(duration_ms, 3),
                    )
                )
                return result
            except Exception as exc:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                ctx.record_step(
                    Step(
                        step_id=step_id,
                        parent_id=parent_id,
                        seq=seq,
                        kind="tool",
                        name=tool_name,
                        request_hash=req_hash,
                        request_blob=req_blob,
                        started_at=started_at,
                        duration_ms=round(duration_ms, 3),
                        error=StepError(type=type(exc).__name__, message=str(exc)),
                    )
                )
                raise

        return sync_wrapper  # type: ignore[return-value]

    if func is not None:
        return decorator(func)
    return decorator
