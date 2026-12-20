"""Streaming response wrappers for recording and replaying chunks."""

from __future__ import annotations

import base64
import time
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx


class RecordedSyncStream(httpx.SyncByteStream):
    """Wraps an httpx.SyncByteStream to record raw chunks and timing."""

    def __init__(
        self,
        inner: httpx.SyncByteStream,
        on_complete: Callable[[list[dict[str, Any]], float], None],
    ) -> None:
        self._inner = inner
        self._on_complete = on_complete
        self._chunks: list[dict[str, Any]] = []
        self._start = time.perf_counter()
        self._completed = False

    def __iter__(self) -> Iterator[bytes]:
        try:
            for chunk in self._inner:
                elapsed_ms = (time.perf_counter() - self._start) * 1000.0
                self._chunks.append(
                    {
                        "b64": base64.b64encode(chunk).decode("ascii"),
                        "t_ms": round(elapsed_ms, 3),
                    }
                )
                yield chunk
        finally:
            self._finish()

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            self._finish()

    def _finish(self) -> None:
        if not self._completed:
            self._completed = True
            total_ms = (time.perf_counter() - self._start) * 1000.0
            self._on_complete(self._chunks, total_ms)


class RecordedAsyncStream(httpx.AsyncByteStream):
    """Wraps an httpx.AsyncByteStream to record raw chunks and timing."""

    def __init__(
        self,
        inner: httpx.AsyncByteStream,
        on_complete: Callable[[list[dict[str, Any]], float], None],
    ) -> None:
        self._inner = inner
        self._on_complete = on_complete
        self._chunks: list[dict[str, Any]] = []
        self._start = time.perf_counter()
        self._completed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._inner:
                elapsed_ms = (time.perf_counter() - self._start) * 1000.0
                self._chunks.append(
                    {
                        "b64": base64.b64encode(chunk).decode("ascii"),
                        "t_ms": round(elapsed_ms, 3),
                    }
                )
                yield chunk
        finally:
            self._finish()

    async def aclose(self) -> None:
        try:
            await self._inner.aclose()
        finally:
            self._finish()

    def _finish(self) -> None:
        if not self._completed:
            self._completed = True
            total_ms = (time.perf_counter() - self._start) * 1000.0
            self._on_complete(self._chunks, total_ms)


class ReplaySyncStream(httpx.SyncByteStream):
    """Replays recorded chunks as a synchronous httpx byte stream."""

    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        self._chunks = [base64.b64decode(c["b64"]) for c in chunks]

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks


class ReplayAsyncStream(httpx.AsyncByteStream):
    """Replays recorded chunks as an asynchronous httpx byte stream."""

    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        self._chunks = [base64.b64decode(c["b64"]) for c in chunks]

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk
