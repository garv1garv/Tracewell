# AGENTS.md: rules for every session in this repo

## Mission
Tracewell turns AI-agent failures into regression tests and runs them cheaply in CI. Local-first Python package. No server in the MVP.

## Non-negotiables
1. PLAN FIRST. Before any phase, write a plan artifact: tasks, files, acceptance tests, risks. Then execute.
2. TESTS ARE PROOF. Write tests with the code. Run them. Paste real output. Never say "tests pass" without running them.
3. NO INVENTED NUMBERS. Every metric in docs comes from a script in /bench. Until measured, write "TBD". Never estimate, round up, or "illustrate" results.
4. NO SECRETS. Header handling is an ALLOWLIST (keep only content-type, accept, openai-model-style metadata). Never write Authorization, x-api-key, cookies, or any header not on the allowlist into a cassette. A test greps the whole .tracewell dir for a planted fake key.
5. HONEST DOCS. State what is non-deterministic and what is heuristic (blame, shrink). Do not call anything "unique". Do not claim parity with Langfuse/LangSmith/Braintrust/Phoenix.
6. SCOPE DISCIPLINE. If a phase is too big, cut the LAST item and tell me. Do not add features not listed.
7. SMALL COMMITS. Conventional commits (feat:, fix:, test:, docs:, chore:). Tag each phase: phase-1, phase-2, ...
8. STOP AT PHASE END. Output: what was built, how to run it, test output, known gaps, next-phase plan. Wait for approval.

## Engineering standards
- Python 3.10+. Type everything. pyright (strict) or mypy --strict must pass.
- ruff (lint + format), pre-commit hooks.
- pytest with coverage; report real coverage, no target gaming.
- Public functions have docstrings. Errors have actionable messages (say what happened, why, and what to try).
- No network in unit tests. A fixture blocks sockets; any test needing network is marked and skipped by default.
- Deterministic tests: seed all randomness, freeze time where relevant.
- Windows, macOS, Linux compatible (use pathlib, avoid shell-specific code).

## Definition of "done" for any task
Code + tests + docs updated + lint/type checks green + real test output shown.
