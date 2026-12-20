"""Phase 2 acceptance tests for the pytest plugin, test add, and prune."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from demo.buggy_agent.agent import run_agent

import tracewell
from tracewell.config import TracewellConfig


def test_pytest_plugin_offline_and_prune(tmp_path: Path) -> None:
    tracewell.init()
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    cassette_base = tests_dir / "__tracewell__"

    # Record a run directly into tests/__tracewell__/runs/test_offline_agent
    cfg = TracewellConfig(dir=str(cassette_base))
    with tracewell.run(
        name="test_offline_agent", mode="record", run_id="test_offline_agent", config=cfg
    ) as rec:
        out = run_agent("Please process a refund for order 118.", use_fake_model=True, bug_b=False)
        rec.set_output(out)

    # Also create an unreferenced cassette to test `tracewell prune`
    orphan = cassette_base / "runs" / "test_orphan_unused"
    orphan.mkdir(parents=True)
    (orphan / "manifest.json").write_text("{}", encoding="utf-8")

    test_file = tests_dir / "test_offline_agent.py"
    test_file.write_text(
        "import tracewell\n"
        "from tracewell.assertions import call, never, no_error_steps\n\n"
        "@tracewell.agent_test()\n"
        "def test_offline_agent(agent_run):\n"
        "    agent_run.assert_that(\n"
        "        no_error_steps(),\n"
        '        never(call("issue_refund"), before=call("verify_identity")),\n'
        "    )\n",
        encoding="utf-8",
    )

    res = subprocess.run(
        [sys.executable, "-m", "pytest", str(test_file), "-q"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    # Prune should remove orphan but keep test_offline_agent
    res_prune = subprocess.run(
        [sys.executable, "-m", "tracewell.cli", "prune", "--tests-dir", str(tests_dir)],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_prune.returncode == 0, res_prune.stderr
    assert not orphan.exists()
    assert (cassette_base / "runs" / "test_offline_agent").exists()
