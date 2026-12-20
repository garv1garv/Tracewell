"""Post or update a sticky PR comment and commit status, or fall back to job summary."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import httpx

MARKER = "<!-- tracewell-gate-comment -->"


def post_or_summarize(
    report_md: str,
    exit_code: int,
    *,
    github_token: str | None = None,
    repo: str | None = None,
    pr_number: str | None = None,
    sha: str | None = None,
    summary_path: Path | None = None,
    api_base: str = "https://api.github.com",
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Post/update sticky PR comment + commit status, or write to GITHUB_STEP_SUMMARY on forks."""
    body = f"{MARKER}\n{report_md}"
    if not github_token or not repo or not pr_number:
        if summary_path is not None:
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            with summary_path.open("a", encoding="utf-8") as f:
                f.write(body + "\n")
        return "summary"

    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
    }
    with httpx.Client(
        base_url=api_base, headers=headers, transport=transport, timeout=15.0
    ) as client:
        comments_url = f"/repos/{repo}/issues/{pr_number}/comments"
        resp = client.get(comments_url)
        resp.raise_for_status()
        existing_id: int | None = None
        for c in resp.json():
            if isinstance(c, dict) and MARKER in str(c.get("body", "")):
                existing_id = int(c["id"])
                break

        if existing_id is not None:
            client.patch(f"/repos/{repo}/issues/comments/{existing_id}", json={"body": body})
        else:
            client.post(comments_url, json={"body": body})

        if sha:
            state = "success" if exit_code == 0 else "failure"
            client.post(
                f"/repos/{repo}/statuses/{sha}",
                json={
                    "state": state,
                    "context": "tracewell/gate",
                    "description": f"Tracewell gate exited with {exit_code}",
                },
            )
    return "pr_comment"


def main() -> None:
    """CLI entrypoint for action/post_comment.py."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--exit-code", type=int, required=True)
    args = parser.parse_args()

    report_md = args.report.read_text(encoding="utf-8")
    summary_env = os.environ.get("GITHUB_STEP_SUMMARY")
    post_or_summarize(
        report_md=report_md,
        exit_code=args.exit_code,
        github_token=os.environ.get("GITHUB_TOKEN"),
        repo=os.environ.get("GITHUB_REPOSITORY"),
        pr_number=os.environ.get("PR_NUMBER"),
        sha=os.environ.get("GITHUB_SHA"),
        summary_path=Path(summary_env) if summary_env else None,
    )


if __name__ == "__main__":
    main()
