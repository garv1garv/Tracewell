"""Content-addressed step cache for cheap CI gate runs."""

from __future__ import annotations

import contextlib
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tracewell.cassette.canon import canonical_json
from tracewell.cassette.store import atomic_write_text


@dataclass
class CacheStats:
    """Tracks cache hits, misses, and estimated cost savings for a gate run."""

    model_calls_made: int = 0
    calls_served_from_cache: int = 0
    est_cost_with_cache: float = 0.0
    est_cost_without_cache: float = 0.0

    def record_hit(self, est_cost: float = 0.0) -> None:
        """Record a cache hit."""
        self.calls_served_from_cache += 1
        self.est_cost_without_cache += est_cost

    def record_miss(self, est_cost: float = 0.0) -> None:
        """Record a cache miss (live model call)."""
        self.model_calls_made += 1
        self.est_cost_with_cache += est_cost
        self.est_cost_without_cache += est_cost


class StepCache:
    """Content-addressed cache stored in .tracewell/cache/."""

    def __init__(
        self, cache_dir: Path | str = ".tracewell/cache", max_bytes: int = 50_000_000
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_bytes = max_bytes

    @staticmethod
    def tool_key(tool_name: str, args: Any) -> str:
        """Compute cache key for a tool step: sha256(tool_name + canonical_args)."""
        payload = canonical_json({"tool": tool_name, "args": args}).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _entry_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        """Return cached step payload if present, else None."""
        p = self._entry_path(key)
        if not p.is_file():
            return None
        with contextlib.suppress(OSError):
            p.touch()
        return json.loads(p.read_text(encoding="utf-8"))  # type: ignore[no-any-return]

    def put(self, key: str, payload: dict[str, Any]) -> Path:
        """Store a step payload under `key`."""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        p = self._entry_path(key)
        atomic_write_text(p, json.dumps(payload, ensure_ascii=False))
        return p

    def total_bytes(self) -> int:
        """Return total size of cached files in bytes."""
        if not self.cache_dir.is_dir():
            return 0
        return sum(p.stat().st_size for p in self.cache_dir.glob("*.json") if p.is_file())

    def gc(self, max_bytes: int | None = None) -> int:
        """Evict oldest cache entries until total size is <= max_bytes. Returns files removed."""
        limit = self.max_bytes if max_bytes is None else max_bytes
        if not self.cache_dir.is_dir():
            return 0
        files = [p for p in self.cache_dir.glob("*.json") if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        removed = 0
        for p in files:
            if total <= limit:
                break
            sz = p.stat().st_size
            p.unlink(missing_ok=True)
            total -= sz
            removed += 1
        return removed
