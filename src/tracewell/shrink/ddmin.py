"""Delta-debugging (ddmin) over recorded trace steps."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class FailureSignature:
    """Identifies the specific failure mode so shrinking preserves the same failure."""

    assertion_id: str
    offending_name: str | None = None


@dataclass
class ShrinkResult(Generic[T]):
    """Result of delta-debugging a failing trace."""

    minimal_steps: list[T]
    original_count: int
    minimal_count: int
    ratio: float
    replays_used: int
    same_failure_verified: bool
    log: list[str] = field(default_factory=list)


def ddmin_shrink(
    steps: Sequence[T],
    eval_fn: Callable[[Sequence[T]], FailureSignature | None],
    *,
    required_passes: int = 1,
) -> ShrinkResult[T]:
    """Shrink `steps` using ddmin while preserving the exact initial FailureSignature.

    Args:
        steps: Original sequence of steps.
        eval_fn: Returns a FailureSignature if the trace fails, or None if it passes.
        required_passes: Number of consecutive evaluations required for nondeterministic failures.
    """
    items = list(steps)
    orig_count = len(items)
    replays = 0
    log: list[str] = []

    def _same_failure(candidate: Sequence[T], target: FailureSignature) -> bool:
        nonlocal replays
        for _ in range(required_passes):
            replays += 1
            sig = eval_fn(candidate)
            if sig != target:
                return False
        return True

    initial_sig = eval_fn(items)
    replays += 1
    if initial_sig is None:
        return ShrinkResult(
            minimal_steps=items,
            original_count=orig_count,
            minimal_count=orig_count,
            ratio=1.0,
            replays_used=replays,
            same_failure_verified=False,
            log=["Initial trace did not fail; nothing to shrink."],
        )

    n = 2
    current = items
    while len(current) >= 2:
        chunk_size = max(1, len(current) // n)
        reduced = False
        for start in range(0, len(current), chunk_size):
            candidate = current[:start] + current[start + chunk_size :]
            if not candidate:
                continue
            if _same_failure(candidate, initial_sig):
                log.append(f"Removed {len(current) - len(candidate)} step(s) -> {len(candidate)}")
                current = candidate
                n = max(2, n - 1)
                reduced = True
                break
        if not reduced:
            if n >= len(current):
                break
            n = min(len(current), n * 2)

    # Final 1-minimal pass
    i = 0
    while i < len(current) and len(current) > 1:
        candidate = current[:i] + current[i + 1 :]
        if _same_failure(candidate, initial_sig):
            log.append(f"1-minimal pass removed step at index {i} -> {len(candidate)}")
            current = candidate
        else:
            i += 1

    ratio = len(current) / orig_count if orig_count else 1.0
    return ShrinkResult(
        minimal_steps=current,
        original_count=orig_count,
        minimal_count=len(current),
        ratio=round(ratio, 3),
        replays_used=replays,
        same_failure_verified=True,
        log=log,
    )
