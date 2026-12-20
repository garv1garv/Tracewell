"""Heuristic assertion suggestion generator for `tracewell test add`."""

from __future__ import annotations

from collections import Counter

from tracewell.cassette.models import Manifest, Step


def suggest_assertions(manifest: Manifest, steps: list[Step]) -> list[str]:
    """Generate commented assertion suggestions from explicit heuristics.

    Each suggestion is marked 'suggested, review me' for human approval.
    """
    lines: list[str] = []
    tool_steps = [s for s in sorted(steps, key=lambda x: x.seq) if s.kind == "tool"]

    # 1. No error steps
    if all(s.error is None for s in steps):
        lines.append("    # Observed: no steps raised errors")
        lines.append("    # Suggested, review me: agent_run.assert_that(no_error_steps())")

    # 2. Max call counts per tool
    counts = Counter(s.name for s in tool_steps)
    for name, count in sorted(counts.items()):
        lines.append(f"    # Observed: '{name}' called {count} time(s)")
        lines.append(
            f"    # Suggested, review me: agent_run.assert_that(max_calls({name!r}, {count}))"
        )

    # 3. Tool-order invariants (e.g. consecutive distinct tool pairs)
    seen_pairs: set[tuple[str, str]] = set()
    for i in range(len(tool_steps) - 1):
        first = tool_steps[i].name
        second = tool_steps[i + 1].name
        if first != second and (first, second) not in seen_pairs:
            seen_pairs.add((first, second))
            lines.append(f"    # Observed: {second} called after {first}")
            lines.append(
                f"    # Suggested, review me: agent_run.assert_that("
                f"never(call({second!r}), before=call({first!r})))"
            )

    # 4. Non-empty output
    if manifest.final_output_blob is not None:
        lines.append("    # Observed: non-empty final output")
        lines.append('    # Suggested, review me: agent_run.assert_that(output_matches(r".+"))')

    return lines
