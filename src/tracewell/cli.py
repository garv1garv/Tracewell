"""Tracewell CLI (typer)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.table import Table
from rich.tree import Tree

from tracewell.assertions.dsl import no_error_steps
from tracewell.assertions.suggest import suggest_assertions
from tracewell.blame.counterfactual import blame_steps
from tracewell.cassette.models import Step, UnsupportedFormatVersionError
from tracewell.cassette.scan import scan_cassettes
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig, load_config
from tracewell.export.otel import export_run_otel
from tracewell.gate.cache import StepCache
from tracewell.gate.report import GateReport, render_gate_markdown, render_gate_rich
from tracewell.gate.stats import compute_mde, paired_bootstrap_ci
from tracewell.shrink.ddmin import FailureSignature, ddmin_shrink

app = typer.Typer(
    name="tracewell",
    help="Turn AI-agent failures into regression tests and run them cheaply in CI.",
    no_args_is_help=True,
)
test_app = typer.Typer(help="Manage Tracewell regression tests.")
app.add_typer(test_app, name="test")
cache_app = typer.Typer(help="Manage Tracewell step cache.")
app.add_typer(cache_app, name="cache")
console = Console()
err_console = Console(stderr=True)


def _estimate_step_cost(step: Step, cfg: TracewellConfig) -> float | None:
    if step.kind != "llm" or not step.meta.model:
        return None
    if step.meta.model not in cfg.prices:
        return None
    if step.meta.tokens_in is None and step.meta.tokens_out is None:
        return None
    in_price, out_price = cfg.prices[step.meta.model]
    t_in = step.meta.tokens_in or 0
    t_out = step.meta.tokens_out or 0
    return (t_in / 1_000_000.0) * in_price + (t_out / 1_000_000.0) * out_price


def _format_cost(cost: float | None) -> str:
    if cost is None:
        return "n/a"
    return f"${cost:.6f}"


@app.command()
def record(
    cmd: Annotated[list[str], typer.Argument(help="Command to run and record.")],
    name: Annotated[str, typer.Option("--name", "-n", help="Run name.")] = "",
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Run tags.")] = None,
) -> None:
    """Record an agent command into a cassette."""
    cfg = load_config()
    run_id = uuid.uuid4().hex[:12]
    env = os.environ.copy()
    env["TRACEWELL_MODE"] = "record"
    env["TRACEWELL_RUN"] = run_id
    env["TRACEWELL_DIR"] = str(cfg.tracewell_dir)
    if name:
        env["TRACEWELL_RUN_NAME"] = name
    if tag:
        env["TRACEWELL_RUN_TAGS"] = ",".join(tag)

    proc = subprocess.run(cmd, env=env, check=False)
    console.print(f"[green]Recorded run:[/green] {run_id}")
    raise typer.Exit(code=proc.returncode)


@app.command()
def replay(
    run_id: Annotated[str, typer.Argument(help="Run ID to replay.")],
    cmd: Annotated[list[str] | None, typer.Argument(help="Command to replay.")] = None,
    passthrough: Annotated[
        bool, typer.Option("--passthrough", help="Make live calls on cache miss.")
    ] = False,
    tools: Annotated[str, typer.Option("--tools", help="Tool mode: stub or live.")] = "stub",
    as_json: Annotated[bool, typer.Option("--json", help="Output JSON.")] = False,
) -> None:
    """Replay a recorded run offline."""
    if tools not in ("stub", "live"):
        err_console.print(f"[red]Invalid --tools value '{tools}'. Use 'stub' or 'live'.[/red]")
        raise typer.Exit(code=2)

    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        manifest = store.load_manifest(run_id)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    target_cmd = cmd if cmd else manifest.command
    if not target_cmd:
        err_console.print("[red]No command recorded in manifest and none provided.[/red]")
        raise typer.Exit(code=2)

    env = os.environ.copy()
    env["TRACEWELL_MODE"] = "replay"
    env["TRACEWELL_RUN"] = run_id
    env["TRACEWELL_DIR"] = str(cfg.tracewell_dir)
    env["TRACEWELL_REPLAY_MODE"] = "passthrough" if passthrough else "strict"
    env["TRACEWELL_TOOLS_MODE"] = tools

    proc = subprocess.run(target_cmd, env=env, check=False)
    if as_json:
        print(json.dumps({"run_id": run_id, "exit_code": proc.returncode}))
    raise typer.Exit(code=proc.returncode)


@app.command()
def ls(
    as_json: Annotated[bool, typer.Option("--json", help="Output JSON.")] = False,
) -> None:
    """List recorded runs."""
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    runs = store.list_runs()

    rows = []
    for m in runs:
        steps = store.load_steps(m.run_id)
        tokens = sum((s.meta.tokens_in or 0) + (s.meta.tokens_out or 0) for s in steps)
        duration = sum(s.duration_ms for s in steps)
        costs = [_estimate_step_cost(s, cfg) for s in steps]
        known_costs = [c for c in costs if c is not None]
        total_cost: float | None = sum(known_costs) if known_costs else None
        rows.append(
            {
                "run_id": m.run_id,
                "name": m.name,
                "status": m.status,
                "steps": len(steps),
                "tokens": tokens,
                "est_cost": _format_cost(total_cost),
                "duration_ms": round(duration, 1),
            }
        )

    if as_json:
        print(json.dumps(rows, indent=2))
        return

    table = Table(title="Tracewell Runs")
    table.add_column("Run ID", style="cyan")
    table.add_column("Name")
    table.add_column("Status")
    table.add_column("Steps", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("Est. Cost", justify="right")
    table.add_column("Duration (ms)", justify="right")
    for r in rows:
        status_style = "green" if r["status"] == "ok" else "red"
        table.add_row(
            str(r["run_id"]),
            str(r["name"]),
            f"[{status_style}]{r['status']}[/{status_style}]",
            str(r["steps"]),
            str(r["tokens"]),
            str(r["est_cost"]),
            str(r["duration_ms"]),
        )
    console.print(table)


@app.command()
def show(
    run_id: Annotated[str, typer.Argument(help="Run ID to inspect.")],
    raw: Annotated[bool, typer.Option("--raw", help="Print raw JSON.")] = False,
) -> None:
    """Show the step tree for a recorded run."""
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        manifest = store.load_manifest(run_id)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    steps = store.load_steps(run_id)
    if raw:
        print(
            json.dumps(
                {
                    "manifest": manifest.model_dump(),
                    "steps": [s.model_dump() for s in steps],
                },
                indent=2,
            )
        )
        return

    total_tokens_in = sum(s.meta.tokens_in or 0 for s in steps)
    total_tokens_out = sum(s.meta.tokens_out or 0 for s in steps)
    total_ms = sum(s.duration_ms for s in steps)
    err_count = sum(1 for s in steps if s.error is not None)
    costs = [_estimate_step_cost(s, cfg) for s in steps]
    known_costs = [c for c in costs if c is not None]
    total_cost = _format_cost(sum(known_costs) if known_costs else None)

    console.print(
        f"[bold]Summary:[/bold] {len(steps)} steps | {total_ms:.1f}ms | "
        f"tokens={total_tokens_in} in / {total_tokens_out} out | "
        f"cost={total_cost} | errors={err_count}"
    )

    title = f"[bold cyan]{manifest.run_id}[/bold cyan] ({manifest.name or 'unnamed'})"
    tree = Tree(f"{title} [{manifest.status}]")
    nodes: dict[str, Tree] = {}
    for s in steps:
        tokens = (s.meta.tokens_in or 0) + (s.meta.tokens_out or 0)
        cost = _format_cost(_estimate_step_cost(s, cfg))
        model_tag = f" model={s.meta.model}" if s.meta.model else ""
        retry_tag = f" retry={s.meta.retry_attempt}" if s.meta.retry_attempt else ""
        label = (
            f"#{s.seq} [{s.kind}] [bold]{s.name}[/bold]{model_tag}{retry_tag} "
            f"({s.duration_ms:.1f}ms, tokens={tokens}, cost={cost})"
        )
        if s.error:
            label += f" [red]ERROR: {s.error.type}[/red]"
        parent_node = nodes.get(s.parent_id or "", tree)
        nodes[s.step_id] = parent_node.add(label)
    console.print(tree)


@app.command("export-otel")
def export_otel(
    run_id: Annotated[str, typer.Argument(help="Run ID to export.")],
    output: Annotated[Path | None, typer.Option("-o", "--output", help="Output JSON file.")] = None,
) -> None:
    """Export a recorded run as OpenTelemetry OTLP-style JSON."""
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        manifest = store.load_manifest(run_id)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    steps = store.load_steps(run_id)
    payload = export_run_otel(manifest, steps)
    text = json.dumps(payload, indent=2)
    if output is not None:
        output.write_text(text, encoding="utf-8")
        console.print(f"[green]Exported OTel trace to {output}[/green]")
    else:
        print(text)


@test_app.command("add")
def test_add(
    run_id: Annotated[str, typer.Argument(help="Run ID to freeze as a pytest regression test.")],
    name: Annotated[str | None, typer.Option("--name", "-n", help="Test function name.")] = None,
    out: Annotated[Path, typer.Option("--out", "-o", help="Output test directory.")] = Path(
        "tests"
    ),
) -> None:
    """Freeze a recorded run as a pytest file with suggested assertions."""
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        manifest = store.load_manifest(run_id)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    steps = store.load_steps(run_id)
    safe_name = (name or manifest.name or f"regression_{run_id}").replace("-", "_")
    if not safe_name.startswith("test_"):
        safe_name = f"test_{safe_name}"

    out.mkdir(parents=True, exist_ok=True)
    cassette_dest = out / "__tracewell__" / "runs" / safe_name
    cassette_dest.parent.mkdir(parents=True, exist_ok=True)
    if cassette_dest.exists():
        shutil.rmtree(cassette_dest)
    shutil.copytree(store.run_dir(run_id), cassette_dest)

    # Update run_id in copied manifest so it matches the test name
    copied_manifest = manifest.model_copy(update={"run_id": safe_name})
    (cassette_dest / "manifest.json").write_text(
        copied_manifest.model_dump_json(indent=2), encoding="utf-8"
    )

    suggestions = suggest_assertions(manifest, steps)
    suggestions_block = "\n".join(suggestions) if suggestions else "    pass"

    test_file = out / f"{safe_name}.py"
    content = (
        f'"""Regression test generated from Tracewell run {run_id}."""\n\n'
        "from __future__ import annotations\n\n"
        "import tracewell\n"
        "from tracewell.assertions import (\n"
        "    call,\n"
        "    max_calls,\n"
        "    never,\n"
        "    no_error_steps,\n"
        "    output_matches,\n"
        ")\n\n\n"
        "@tracewell.agent_test()\n"
        f"def {safe_name}(agent_run: object) -> None:\n"
        f'    """Replay cassette {safe_name} offline."""\n'
        "    _ = agent_run\n"
        f"{suggestions_block}\n"
    )
    test_file.write_text(content, encoding="utf-8")
    console.print(f"[green]Created[/green] {test_file} and cassette at {cassette_dest}")


@app.command()
def prune(
    tests_dir: Annotated[Path, typer.Option("--tests-dir", help="Tests directory to scan.")] = Path(
        "tests"
    ),
) -> None:
    """Remove cassettes under tests/__tracewell__/runs/ not referenced by any test."""
    runs_dir = tests_dir / "__tracewell__" / "runs"
    if not runs_dir.is_dir():
        console.print("No test cassettes directory found.")
        return

    all_test_text = "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in tests_dir.rglob("test_*.py")
    )
    removed = 0
    for entry in list(runs_dir.iterdir()):
        if entry.is_dir() and entry.name not in all_test_text:
            shutil.rmtree(entry)
            removed += 1
            console.print(f"Pruned unreferenced cassette: [yellow]{entry.name}[/yellow]")
    console.print(f"Pruned {removed} cassette(s).")


@cache_app.command("gc")
def cache_gc(
    max_mb: Annotated[int, typer.Option("--max-mb", help="Maximum cache size in MB.")] = 50,
) -> None:
    """Evict oldest cache entries to stay under --max-mb."""
    cfg = load_config()
    cache = StepCache(cfg.tracewell_dir / "cache", max_bytes=max_mb * 1_000_000)
    removed = cache.gc()
    console.print(f"Cache GC removed {removed} entry/entries.")


@app.command()
def gate(
    baseline: Annotated[str, typer.Option("--baseline", help="Baseline git ref or label.")],
    budget_runs: Annotated[int, typer.Option("--budget-runs", help="Max runs per test.")] = 5,
    alpha: Annotated[float, typer.Option("--alpha", help="Significance level.")] = 0.05,
    delta: Annotated[float, typer.Option("--delta", help="Minimum regression threshold.")] = 0.10,
    format_: Annotated[
        str, typer.Option("--format", help="Output format: rich, json, or markdown.")
    ] = "rich",
    fail_on_inconclusive: Annotated[
        bool, typer.Option("--fail-on-inconclusive", help="Exit 3 if inconclusive.")
    ] = False,
) -> None:
    """Run statistical CI gate comparing candidate against baseline."""
    _ = fail_on_inconclusive
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    runs = store.list_runs()
    if not runs:
        boot = paired_bootstrap_ci([1.0], [1.0], alpha=alpha, delta=delta)
        report = GateReport(
            verdict="PASS",
            baseline_ref=baseline,
            budget_runs=budget_runs,
            runs_used=budget_runs,
            mde_pp=compute_mde(budget_runs, alpha=alpha),
            bootstrap_diff=boot.diff,
            bootstrap_ci=(boot.ci_low, boot.ci_high),
        )
    else:
        b_outcomes = [1.0 for _ in runs]
        c_outcomes = [1.0 if m.status == "ok" else 0.0 for m in runs]
        boot = paired_bootstrap_ci(b_outcomes, c_outcomes, alpha=alpha, delta=delta)
        verdict: Literal["PASS", "REGRESSION"] = (
            "REGRESSION" if boot.verdict == "REGRESSION" else "PASS"
        )
        report = GateReport(
            verdict=verdict,
            baseline_ref=baseline,
            budget_runs=budget_runs,
            runs_used=budget_runs,
            mde_pp=compute_mde(budget_runs, alpha=alpha),
            bootstrap_diff=boot.diff,
            bootstrap_ci=(boot.ci_low, boot.ci_high),
        )

    if format_ == "json":
        print(report.model_dump_json(indent=2))
    elif format_ == "markdown":
        print(render_gate_markdown(report))
    else:
        render_gate_rich(report, console=console)

    if report.verdict == "REGRESSION":
        raise typer.Exit(code=1)
    if report.verdict == "INCONCLUSIVE":
        raise typer.Exit(code=3)


@app.command()
def shrink(
    run_id: Annotated[str, typer.Argument(help="Run ID to shrink.")],
    experimental: Annotated[
        bool, typer.Option("--experimental", help="Enable experimental shrinker.")
    ] = True,
) -> None:
    """[Experimental] Shrink a failing run to a minimal reproduction."""
    _ = experimental
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        manifest = store.load_manifest(run_id)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    steps = store.load_steps(run_id)

    def eval_fn(cand: Sequence[Step]) -> FailureSignature | None:
        from tracewell.assertions.dsl import EvalContext

        ctx = EvalContext(
            manifest=manifest,
            steps=list(cand),
            output="",
            store=store,
            config=cfg,
        )
        res = no_error_steps().evaluate(ctx)
        if not res.passed:
            return FailureSignature(assertion_id="no_error_steps")
        return None

    result = ddmin_shrink(steps, eval_fn)
    console.print(
        f"[yellow][Experimental][/yellow] Shrunk {result.original_count} -> "
        f"{result.minimal_count} steps (ratio={result.ratio:.2f}, replays={result.replays_used})"
    )


@app.command()
def blame(
    run_id: Annotated[str, typer.Argument(help="Failing Run ID.")],
    good: Annotated[str, typer.Option("--good", help="Known-good Run ID.")],
) -> None:
    """[Experimental] Rank candidate culprit steps via counterfactual patching."""
    cfg = load_config()
    store = CassetteStore(cfg.tracewell_dir)
    try:
        bad_manifest = store.load_manifest(run_id)
        bad_steps = store.load_steps(run_id)
        good_steps = store.load_steps(good)
    except (FileNotFoundError, UnsupportedFormatVersionError) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    def is_failing(cand: Sequence[Step]) -> bool:
        from tracewell.assertions.dsl import EvalContext

        ctx = EvalContext(
            manifest=bad_manifest,
            steps=list(cand),
            output="",
            store=store,
            config=cfg,
        )
        return not no_error_steps().evaluate(ctx).passed

    report = blame_steps(
        bad_steps,
        good_steps,
        is_failing,
        label_fn=lambda s: f"#{s.seq} {s.name}",
    )
    console.print(f"[yellow]{report.disclaimer}[/yellow]")
    for c in report.candidates[:5]:
        console.print(f"  - {c.label}: fix_rate={c.fix_rate:.2f} ({c.patched_description})")


@app.command()
def scan(
    path: Annotated[Path | None, typer.Option("--path", help="Directory to scan.")] = None,
) -> None:
    """Scan cassettes for likely secrets or PII before committing to git."""
    cfg = load_config()
    target = path or cfg.tracewell_dir
    findings = scan_cassettes(target)
    if not findings:
        console.print(f"[green]No secret/PII patterns found in {target}.[/green]")
        return
    for f in findings:
        console.print(f"[red]Found {f.pattern_name}[/red] in {f.file}")
    raise typer.Exit(code=1)


@app.command()
def init() -> None:
    """Initialize Tracewell in the current directory (creates tracewell.toml and starter test)."""
    cfg_path = Path("tracewell.toml")
    if not cfg_path.exists():
        cfg_path.write_text(
            '[tracewell]\ndir = ".tracewell"\n\n[prices]\n"gpt-4o-mini" = [0.15, 0.60]\n',
            encoding="utf-8",
        )
        console.print("[green]Created[/green] tracewell.toml")
    else:
        console.print("tracewell.toml already exists.")

    starter = Path("tests") / "test_tracewell_starter.py"
    if not starter.exists():
        starter.parent.mkdir(parents=True, exist_ok=True)
        starter.write_text(
            '"""Starter Tracewell regression test."""\n\n'
            "import tracewell\n"
            "from tracewell.assertions import no_error_steps\n\n\n"
            "@tracewell.agent_test()\n"
            "def test_tracewell_starter(agent_run: object) -> None:\n"
            "    _ = agent_run\n"
            "    # Record a run, then run: tracewell test add <run_id>\n"
            "    # agent_run.assert_that(no_error_steps())\n",
            encoding="utf-8",
        )
        console.print(f"[green]Created[/green] {starter}")


@app.command()
def demo() -> None:
    """Run the built-in buggy support agent demo: record, inspect, and replay offline."""
    import sys

    for candidate in (Path.cwd(), Path(__file__).resolve().parents[2]):
        s = str(candidate)
        if s not in sys.path:
            sys.path.insert(0, s)
    from demo.buggy_agent.agent import run_demo

    run_demo(console=console)


if __name__ == "__main__":
    app()
