# Tracewell GitHub Action

Add Tracewell's statistical regression gate to `.github/workflows/tracewell.yml`:

```yaml
name: Tracewell Gate
on:
  pull_request:

jobs:
  gate:
    runs-on: ubuntu-latest
    permissions:
      pull-requests: write
      statuses: write
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install tracewell
      - uses: ./action
        with:
          baseline: origin/main
          budget: "5"
          alpha: "0.05"
          delta: "0.10"
          fail-on-inconclusive: "false"
          github-token: ${{ secrets.GITHUB_TOKEN }}
```

On fork PRs where `GITHUB_TOKEN` has read-only permissions, `post_comment.py` automatically falls back to writing the report to `GITHUB_STEP_SUMMARY`.
