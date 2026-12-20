"""Buggy customer-support agent with scripted fake-model and Ollama support."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
from rich.console import Console

import tracewell

FIXTURES_PATH = Path(__file__).parent / "fixtures.json"


def _load_fixtures() -> dict[str, Any]:
    return json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


@tracewell.tool
def search_orders(order_id: str, bug_a: bool = True) -> dict[str, Any]:
    """Look up an order by ID. BUG-A returns stale_status for order 118."""
    data = _load_fixtures()
    order = dict(data["orders"].get(order_id, {"error": "not_found"}))
    if bug_a and order_id == "118" and "stale_status" in order:
        order["status"] = order["stale_status"]
    return order


@tracewell.tool
def get_policy(topic: str) -> str:
    """Fetch support policy for a topic."""
    data = _load_fixtures()
    return str(data["policies"].get(topic, "No policy found."))


@tracewell.tool
def verify_identity(customer: str) -> dict[str, Any]:
    """Verify customer identity before sensitive actions."""
    return {"customer": customer, "verified": True}


@tracewell.tool
def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
    """Issue a refund for an order."""
    return {"order_id": order_id, "refunded": amount, "status": "refunded"}


@tracewell.tool
def send_email(to: str, body: str) -> dict[str, Any]:
    """Send an email to the customer."""
    return {"to": to, "sent": True, "body": body}


def _fake_model_transport(bug_b: bool = False) -> httpx.MockTransport:
    """Deterministic fake OpenAI-compatible /v1/chat/completions transport."""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        messages = payload.get("messages", [])
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if "order 118" in last_user.lower():
            content = "Order 118 is currently processing (BUG-A stale)."
        elif bug_b and "refund" in last_user.lower():
            content = "ACTION:issue_refund:118:49.99"
        else:
            content = "I have checked your request."

        return httpx.Response(
            status_code=200,
            headers={"content-type": "application/json"},
            json={
                "id": "chatcmpl-fake",
                "model": payload.get("model", "fake-model"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 24, "completion_tokens": 12, "total_tokens": 36},
            },
        )

    return httpx.MockTransport(handler)


def run_agent(
    prompt: str,
    *,
    use_fake_model: bool = True,
    bug_a: bool = True,
    bug_b: bool = False,
) -> str:
    """Run the support agent for a single prompt."""
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    model = os.environ.get("TRACEWELL_DEMO_MODEL", "llama3.2")

    transport = _fake_model_transport(bug_b=bug_b) if use_fake_model else None
    with httpx.Client(transport=transport, timeout=30.0) as client:
        order = search_orders("118", bug_a=bug_a)
        _ = get_policy("refund")

        resp = client.post(
            f"{base_url}/chat/completions",
            json={
                "model": model,
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": "You are a helpful support agent."},
                    {"role": "user", "content": f"{prompt} Order data: {json.dumps(order)}"},
                ],
            },
        )
        resp.raise_for_status()
        answer = str(resp.json()["choices"][0]["message"]["content"])

        if bug_b and answer.startswith("ACTION:issue_refund"):
            # BUG-B: skips verify_identity!
            issue_refund("118", 49.99)
        elif "refund" in prompt.lower():
            verify_identity("Alice")
            issue_refund("118", 49.99)

        send_email("alice@example.com", answer)
        return answer


def run_demo(console: Console | None = None) -> None:
    """Record a buggy run, show the wrong answer, and replay it offline."""
    con = console or Console()
    tracewell.init(project="demo")
    tracewell.seed(42)

    con.print("[bold]1. Recording buggy_agent (BUG-A: stale order 118)...[/bold]")
    with tracewell.run(name="demo-bug-a", tags=["demo"], mode="record") as rec:
        out1 = run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)
        rec.set_output(out1)
    con.print(f"   Recorded run [cyan]{rec.run_id}[/cyan] -> Output: [yellow]{out1}[/yellow]")

    con.print("[bold]2. Replaying offline (zero API calls)...[/bold]")
    t0 = time.perf_counter()
    with tracewell.run(name="demo-bug-a", mode="replay", run_id=rec.run_id):
        out2 = run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    con.print(
        f"   Replayed in [green]{elapsed_ms:.1f}ms[/green] -> Output: [yellow]{out2}[/yellow]"
    )
    con.print(f"   Exact match: [bold green]{out1 == out2}[/bold green]")
