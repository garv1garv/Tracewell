"""Tests for CLI commands, body redaction, and secret scanning."""

from __future__ import annotations

import json
from pathlib import Path

from demo.buggy_agent.agent import run_agent
from typer.testing import CliRunner

import tracewell
from tracewell.cassette.redact import filter_headers, redact_body
from tracewell.cassette.scan import scan_cassettes
from tracewell.cli import app
from tracewell.config import TracewellConfig

runner = CliRunner()


def test_redact_body_and_filter_headers() -> None:
    headers = {
        "Authorization": "Bearer secret",
        "x-api-key": "sk-123",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    filtered = filter_headers(headers)
    assert filtered == {"content-type": "application/json", "accept": "application/json"}

    body = {"metadata": {"email": "a@b.com", "ok": 1}, "messages": [{"content": "hi"}]}
    redacted = redact_body(body, ["metadata.email", "messages.*.content"])
    assert redacted["metadata"]["email"] == "[REDACTED]"
    assert redacted["metadata"]["ok"] == 1
    assert redacted["messages"][0]["content"] == "[REDACTED]"


def test_scan_cassettes_detects_secret(tmp_path: Path) -> None:
    tw_dir = tmp_path / ".tracewell"
    tw_dir.mkdir()
    (tw_dir / "leak.txt").write_text("token=sk-1234567890abcdef123456", encoding="utf-8")
    findings = scan_cassettes(tw_dir)
    assert len(findings) == 1
    assert findings[0].pattern_name == "openai_key"


def test_cli_ls_show_export_gate_scan(tmp_path: Path, monkeypatch: object) -> None:
    tw_dir = tmp_path / ".tracewell"
    monkeypatch.setenv("TRACEWELL_DIR", str(tw_dir))  # type: ignore[attr-defined]
    tracewell.init()
    cfg = TracewellConfig(dir=str(tw_dir))
    with tracewell.run(name="cli-test", mode="record", run_id="cli1", config=cfg) as rec:
        out = run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)
        rec.set_output(out)

    res_ls = runner.invoke(app, ["ls", "--json"])
    assert res_ls.exit_code == 0
    rows = json.loads(res_ls.stdout)
    assert any(r["run_id"] == "cli1" for r in rows)

    res_show = runner.invoke(app, ["show", "cli1"])
    assert res_show.exit_code == 0

    otel_out = tmp_path / "otel.json"
    res_otel = runner.invoke(app, ["export-otel", "cli1", "-o", str(otel_out)])
    assert res_otel.exit_code == 0
    assert otel_out.is_file()

    res_gate = runner.invoke(app, ["gate", "--baseline", "main", "--format", "json"])
    assert res_gate.exit_code == 0
    assert json.loads(res_gate.stdout)["verdict"] == "PASS"

    res_scan = runner.invoke(app, ["scan", "--path", str(tw_dir)])
    assert res_scan.exit_code == 1
    assert "email" in res_scan.stdout
