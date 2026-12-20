"""Closest-match search, field-level JSON diff, and divergence reporting."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from tracewell.cassette.models import Step
from tracewell.cassette.store import CassetteStore


class FieldDiff(BaseModel):
    """A single field-level difference between recorded and actual requests."""

    path: str
    recorded: Any
    actual: Any


class DivergenceReport(BaseModel):
    """Structured report describing where and why a replay diverged."""

    step_number: int
    kind: str
    name: str
    closest_step_seq: int | None = None
    diffs: list[FieldDiff] = Field(default_factory=list)
    likely_cause: str
    unconsumed_steps: list[int] = Field(default_factory=list)


def compute_json_diff(recorded: Any, actual: Any, prefix: str = "") -> list[FieldDiff]:
    """Compute field-level diffs between two JSON-like structures.

    Produces paths like 'messages[3].content' or 'temperature'.
    """
    diffs: list[FieldDiff] = []
    if type(recorded) is not type(actual):
        diffs.append(FieldDiff(path=prefix or "<root>", recorded=recorded, actual=actual))
        return diffs

    if isinstance(recorded, dict):
        all_keys = sorted(set(recorded.keys()) | set(actual.keys()))
        for k in all_keys:
            child_path = f"{prefix}.{k}" if prefix else str(k)
            if k not in recorded:
                diffs.append(FieldDiff(path=child_path, recorded="<missing>", actual=actual[k]))
            elif k not in actual:
                diffs.append(FieldDiff(path=child_path, recorded=recorded[k], actual="<missing>"))
            else:
                diffs.extend(compute_json_diff(recorded[k], actual[k], child_path))
        return diffs

    if isinstance(recorded, list):
        min_len = min(len(recorded), len(actual))
        for i in range(min_len):
            child_path = f"{prefix}[{i}]"
            diffs.extend(compute_json_diff(recorded[i], actual[i], child_path))
        for i in range(min_len, len(recorded)):
            diffs.append(FieldDiff(path=f"{prefix}[{i}]", recorded=recorded[i], actual="<missing>"))
        for i in range(min_len, len(actual)):
            diffs.append(FieldDiff(path=f"{prefix}[{i}]", recorded="<missing>", actual=actual[i]))
        return diffs

    if recorded != actual:
        diffs.append(FieldDiff(path=prefix or "<root>", recorded=recorded, actual=actual))
    return diffs


def build_divergence_report(
    run_id: str,
    store: CassetteStore,
    step_number: int,
    kind: str,
    name: str,
    actual_body: Any,
    candidates: list[Step],
    had_earlier_tool_change: bool = False,
) -> DivergenceReport:
    """Find the closest recorded step of the same kind and name and build a DivergenceReport."""
    same_kind_name = [s for s in candidates if s.kind == kind and s.name == name]
    if not same_kind_name:
        return DivergenceReport(
            step_number=step_number,
            kind=kind,
            name=name,
            closest_step_seq=None,
            diffs=[],
            likely_cause=f"No recorded {kind} step named '{name}' exists in this cassette.",
        )

    best_step: Step | None = None
    best_diffs: list[FieldDiff] = []
    for cand in same_kind_name:
        rec_record = store.get_json_blob(run_id, cand.request_blob)
        rec_body = rec_record.get("body") if kind == "llm" else rec_record.get("args")
        diffs = compute_json_diff(rec_body, actual_body)
        if best_step is None or len(diffs) < len(best_diffs):
            best_step = cand
            best_diffs = diffs

    if had_earlier_tool_change:
        likely_cause = "A tool output earlier in the run changed (heuristic)."
    elif any("messages" in d.path for d in best_diffs):
        likely_cause = "Prompt or conversation history changed (heuristic)."
    else:
        likely_cause = "Request arguments or model parameters changed (heuristic)."

    return DivergenceReport(
        step_number=step_number,
        kind=kind,
        name=name,
        closest_step_seq=best_step.seq if best_step else None,
        diffs=best_diffs,
        likely_cause=likely_cause,
    )


def render_divergence_rich(report: DivergenceReport, console: Console | None = None) -> None:
    """Render a DivergenceReport to the terminal using rich."""
    con = console or Console(stderr=True)
    header = (
        f"[bold red]Replay diverged at step #{report.step_number}[/bold red] "
        f"({report.kind}: [cyan]{report.name}[/cyan])\n"
        f"[bold]Likely cause:[/bold] {report.likely_cause}"
    )
    if report.closest_step_seq is not None:
        header += f"\n[bold]Closest recorded step:[/bold] #{report.closest_step_seq}"
    if report.unconsumed_steps:
        unconsumed = ", ".join(f"#{s}" for s in report.unconsumed_steps[:10])
        header += f"\n[bold]Unconsumed recorded steps:[/bold] {unconsumed}"

    con.print(Panel(header, title="Tracewell Divergence Report", border_style="red"))

    if report.diffs:
        table = Table(show_header=True, header_style="bold")
        table.add_column("Field Path", style="yellow")
        table.add_column("Recorded", style="green")
        table.add_column("Actual", style="red")
        for d in report.diffs[:20]:
            table.add_row(d.path, repr(d.recorded), repr(d.actual))
        con.print(table)
