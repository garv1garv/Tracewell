# ADR-002: Deterministic Assertions as Code Over LLM Judges First

## Status
Accepted (Phase 2)

## Context
Regression tests in CI need to run fast, offline, and deterministically. Using an LLM-as-a-judge for every CI assertion introduces API cost, latency, and non-determinism.

## Decision
Provide a deterministic, code-first assertion DSL (`tracewell.assertions`) covering tool ordering (`never(before=)`, `every(requires=)`), call counts, argument subsets, output structure/regex/JSON schema, error absence, latency/cost/step budgets, and a lexical `token_overlap` grounding baseline.

## Consequences & Limits
- Zero API calls and deterministic pass/fail in CI.
- Lexical `token_overlap` cannot evaluate semantic equivalence or subtle hallucinations; users needing semantic grading can layer it on later.
