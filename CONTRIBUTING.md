# Contributing to Tracewell

1. Install dev dependencies: `pip install -e ".[dev]"`
2. Run checks before opening a PR:
   ```bash
   ruff check src tests demo bench
   mypy src/tracewell demo bench tests action
   python -m pytest --cov=tracewell -v
   ```
3. Follow Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
