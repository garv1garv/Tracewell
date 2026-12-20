# Tracewell Assertion DSL Specification

All assertions in `tracewell.assertions` are deterministic and require zero LLM calls.

## Evaluation Result
Every assertion returns `AssertionResult(passed: bool, message: str, offending_step_ids: list[str])`.

## Ordering & Edge Cases
- Steps are ordered by `seq` (monotonic recording order).
- **Parallel steps**: Concurrent async steps receive distinct `seq` numbers in the order they were initiated. Ordering assertions (`never(..., before=...)`, `every(..., requires=...)`) compare `seq`.
- **Missing `before` step**: In `never(A, before=B)`, if `A` occurs and `B` is **absent**, the assertion **fails** (because `A` ran without `B` ever occurring). If `A` never occurs, it **passes**.
- **Missing `requires` step**: In `every(A, requires=B)`, each `A` must have at least one `B` with `B.seq < A.seq`.

## Grounding Baseline (`answer_grounded_in`)
`answer_grounded_in(source="tool:search_orders", method="token_overlap", threshold=0.2)` computes:
$$\text{overlap} = \frac{|\text{tokens}(\text{output}) \cap \text{tokens}(\text{source})|}{|\text{tokens}(\text{output})|}$$
**Limits:** This is a purely lexical, deterministic baseline. It does not detect semantic contradictions, negation, or paraphrasing.
