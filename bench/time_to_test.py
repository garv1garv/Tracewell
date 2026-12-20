"""Benchmark: measure time-to-test from failing run to offline pytest regression."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from demo.buggy_agent.agent import run_agent

import tracewell
from tracewell.config import TracewellConfig


def main() -> None:
    """Run scripted flow: record -> test add -> pytest passes -> introduce bug -> pytest fails."""
    t_start = time.perf_counter()
    tracewell.init()

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        cfg = TracewellConfig(dir=str(root / ".tracewell"))

        # 1. Record a good run (bug_b=False: verify_identity before issue_refund)
        with tracewell.run(name="refund_flow", mode="record", run_id="rec1", config=cfg) as rec:
            out = run_agent(
                "Please process a refund for order 118.",
                use_fake_model=True,
                bug_a=False,
                bug_b=False,
            )
            rec.set_output(out)

        # 2. Freeze as pytest via `tracewell test add`
        env = {"TRACEWELL_DIR": str(cfg.tracewell_dir), **dict(__import__("os").environ)}
        tests_dir = root / "tests"
        res_add = subprocess.run(
            [
                sys.executable,
                "-m",
                "tracewell.cli",
                "test",
                "add",
                "rec1",
                "--name",
                "test_refund_order",
                "--out",
                str(tests_dir),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_add.returncode == 0, res_add.stderr

        # 3. Run pytest offline (passes)
        res_pass = subprocess.run(
            [sys.executable, "-m", "pytest", str(tests_dir), "-q"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_pass.returncode == 0, res_pass.stdout + res_pass.stderr

        # 4. Write a test that enforces verify_identity before issue_refund and run against BUG-B
        bug_test = tests_dir / "test_bug_b_caught.py"
        bug_test.write_text(
            "import tracewell\n"
            "from tracewell.assertions import call, never\n"
            "from demo.buggy_agent.agent import run_agent\n\n"
            "@tracewell.agent_test()\n"
            "def test_bug_b_caught(agent_run):\n"
            "    pass\n",
            encoding="utf-8",
        )
        # Record BUG-B into test_bug_b_caught cassette
        with tracewell.run(
            name="test_bug_b_caught",
            mode="record",
            run_id="test_bug_b_caught",
            config=TracewellConfig(dir=str(tests_dir / "__tracewell__")),
        ) as rec_b:
            out_b = run_agent(
                "Please process a refund for order 118.",
                use_fake_model=True,
                bug_a=False,
                bug_b=True,
            )
            rec_b.set_output(out_b)

        bug_test.write_text(
            "import tracewell\n"
            "from tracewell.assertions import call, never\n\n"
            "@tracewell.agent_test()\n"
            "def test_bug_b_caught(agent_run):\n"
            '    agent_run.assert_that(never(call("issue_refund"), before=call("verify_identity")))\n',
            encoding="utf-8",
        )
        res_fail = subprocess.run(
            [sys.executable, "-m", "pytest", str(bug_test), "-q"],
            cwd=str(Path.cwd()),
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_fail.returncode != 0

    elapsed_s = time.perf_counter() - t_start
    print(f"Time to test (record -> test add -> offline pass -> bug caught): {elapsed_s:.2f} s")
    print("Manual steps required: 2 (run `tracewell test add`, uncomment suggested assertion)")


if __name__ == "__main__":
    main()
