# ADR-004: What Shrink and Blame Can and Cannot Guarantee

## Status
Experimental (Phase 4)

## Context
Users want minimal failing reproductions (`shrink`) and root-cause localization (`blame`).

## Guarantees & Limits
- **Shrink (`ddmin_shrink`)**:
  - Guarantees that the returned minimal trace still triggers the **same failure signature** (`assertion_id` + `offending_name`) and is 1-minimal within the tested step set.
  - Cannot guarantee semantic validity if removing a step breaks causal dependencies in downstream LLM prompts without re-running live.
- **Blame (`blame_steps`)**:
  - Heuristic counterfactual patching: replaces one step at a time with a known-good step.
  - Cannot isolate multi-step interacting faults when two steps must both change to fix the failure.
