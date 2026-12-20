"""Gate report models and renderers (Rich terminal, JSON, Markdown PR comment)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from rich.console import Console
from rich.panel import Panel
from rich.table import Table


class RegressionCard(BaseModel):
    """Details for a single regressed test."""

    test_name: str
    diverging_step: str
    diff_summary: str
    repro_command: str


class GateReport(BaseModel):
    """Complete output of a `tracewell gate` run."""

    verdict: Literal["PASS", "REGRESSION", "INCONCLUSIVE", "ERROR"]
    baseline_ref: str
    budget_runs: int
    runs_used: int
    mde_pp: float
    bootstrap_diff: float
    bootstrap_ci: tuple[float, float]
    regressions: list[RegressionCard] = Field(default_factory=list)
    quarantined: list[str] = Field(default_factory=list)
    model_calls_made: int = 0
    calls_without_cache: int = 0
    est_cost_with_cache: float = 0.0
    est_cost_without_cache: float = 0.0


def render_gate_markdown(report: GateReport) -> str:
    """Render GateReport as a Markdown PR comment."""
    lines = [
        f"## Tracewell Gate: **{report.verdict}**",
        "",
        f"- **Baseline:** `{report.baseline_ref}`",
        f"- **Pass-rate diff:** {report.bootstrap_diff:+.1%} "
        f"(95% CI: [{report.bootstrap_ci[0]:+.1%}, {report.bootstrap_ci[1]:+.1%}])",
        f"- **Model calls this run:** {report.model_calls_made} "
        f"({report.calls_without_cache} without cache)",
        f"- **Power note:** with {report.runs_used} runs per test, "
        f"effects below {report.mde_pp:.1f} pp are not reliably detectable.",
    ]

    if report.regressions:
        lines.extend(["", "### Regressions"])
        for r in report.regressions:
            lines.extend(
                [
                    f"- **{r.test_name}** (step: `{r.diverging_step}`)",
                    f"  - {r.diff_summary}",
                    f"  - Reproduce: `{r.repro_command}`",
                ]
            )

    if report.quarantined:
        lines.extend(["", "### Quarantined Flaky Tests"])
        for q in report.quarantined:
            lines.append(f"- `{q}`")

    return "\n".join(lines) + "\n"


def render_gate_rich(report: GateReport, console: Console | None = None) -> None:
    """Render GateReport to terminal using Rich."""
    con = console or Console()
    color = {"PASS": "green", "REGRESSION": "red", "INCONCLUSIVE": "yellow", "ERROR": "red"}[
        report.verdict
    ]
    summary = (
        f"[bold {color}]Verdict: {report.verdict}[/bold {color}]\n"
        f"Baseline: [cyan]{report.baseline_ref}[/cyan] | "
        f"Diff: {report.bootstrap_diff:+.1%} "
        f"(CI: [{report.bootstrap_ci[0]:+.1%}, {report.bootstrap_ci[1]:+.1%}])\n"
        f"Model calls this run: {report.model_calls_made} "
        f"({report.calls_without_cache} without cache)\n"
        f"Power note: with {report.runs_used} runs per test, "
        f"effects below {report.mde_pp:.1f} pp are not reliably detectable."
    )
    con.print(Panel(summary, title="Tracewell Gate", border_style=color))

    if report.regressions:
        table = Table(title="Regressions")
        table.add_column("Test", style="red")
        table.add_column("Step")
        table.add_column("Diff")
        table.add_column("Reproduce", style="cyan")
        for r in report.regressions:
            table.add_row(r.test_name, r.diverging_step, r.diff_summary, r.repro_command)
        con.print(table)
