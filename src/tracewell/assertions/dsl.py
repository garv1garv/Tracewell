"""Deterministic assertion DSL for Tracewell agent runs."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from tracewell.cassette.models import Manifest, Step
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig


class AssertionResult(BaseModel):
    """Structured result of evaluating a Tracewell assertion."""

    passed: bool
    message: str
    offending_step_ids: list[str] = []


@dataclass
class EvalContext:
    """Context passed to assertions during evaluation."""

    manifest: Manifest
    steps: list[Step]
    output: Any
    store: CassetteStore
    config: TracewellConfig
    _step_args_cache: dict[str, dict[str, Any]] = field(default_factory=dict)

    def get_step_args(self, step: Step) -> dict[str, Any]:
        """Load and cache the request args/body for a step."""
        if step.step_id not in self._step_args_cache:
            rec = self.store.get_json_blob(self.manifest.run_id, step.request_blob)
            if step.kind == "tool":
                args = rec.get("args", {})
            else:
                args = rec.get("body", {})
            self._step_args_cache[step.step_id] = args if isinstance(args, dict) else {}
        return self._step_args_cache[step.step_id]

    def get_step_result_text(self, step: Step) -> str:
        """Load the response payload of a step as text."""
        if not step.response_blob:
            return ""
        rec = self.store.get_json_blob(self.manifest.run_id, step.response_blob)
        return json.dumps(rec, ensure_ascii=False)


class StepMatcher:
    """Matches a recorded LLM or tool step by name and optional argument matchers."""

    def __init__(self, name: str, **arg_matchers: Any) -> None:
        self.name = name
        self.arg_matchers = arg_matchers

    def matches(self, step: Step, ctx: EvalContext) -> bool:
        """Return True if step matches name and all arg_matchers."""
        if step.name != self.name:
            return False
        if not self.arg_matchers:
            return True
        args = ctx.get_step_args(step)
        for k, expected in self.arg_matchers.items():
            if k not in args:
                return False
            actual = args[k]
            if callable(expected):
                if not expected(actual):
                    return False
            elif actual != expected:
                return False
        return True

    def __repr__(self) -> str:
        if not self.arg_matchers:
            return f"call({self.name!r})"
        args_str = ", ".join(f"{k}={v!r}" for k, v in self.arg_matchers.items())
        return f"call({self.name!r}, {args_str})"


def call(name: str, **arg_matchers: Any) -> StepMatcher:
    """Create a StepMatcher for a tool or LLM step."""
    return StepMatcher(name, **arg_matchers)


class TraceAssertion:
    """Base class for deterministic trace assertions."""

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        """Evaluate this assertion against an EvalContext."""
        raise NotImplementedError


class _NeverAssertion(TraceAssertion):
    def __init__(self, matcher: StepMatcher, before: StepMatcher | None = None) -> None:
        self.matcher = matcher
        self.before = before

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        ordered = sorted(ctx.steps, key=lambda s: s.seq)
        a_steps = [s for s in ordered if self.matcher.matches(s, ctx)]
        if not a_steps:
            return AssertionResult(passed=True, message=f"OK: {self.matcher} never occurred.")

        if self.before is None:
            seqs = ", ".join(f"#{s.seq}" for s in a_steps)
            return AssertionResult(
                passed=False,
                message=f"Expected {self.matcher} never to occur, but found at step(s) {seqs}.",
                offending_step_ids=[s.step_id for s in a_steps],
            )

        b_steps = [s for s in ordered if self.before.matches(s, ctx)]
        if not b_steps:
            seqs = ", ".join(f"#{s.seq}" for s in a_steps)
            return AssertionResult(
                passed=False,
                message=(
                    f"Expected {self.matcher} never before {self.before}, "
                    f"but {self.before} was absent while {self.matcher} ran at {seqs}."
                ),
                offending_step_ids=[s.step_id for s in a_steps],
            )

        first_b_seq = b_steps[0].seq
        bad = [s for s in a_steps if s.seq <= first_b_seq]
        if bad:
            seqs = ", ".join(f"#{s.seq}" for s in bad)
            return AssertionResult(
                passed=False,
                message=(
                    f"{self.matcher} occurred at step(s) {seqs} before "
                    f"{self.before} (step #{first_b_seq})."
                ),
                offending_step_ids=[s.step_id for s in bad],
            )
        return AssertionResult(
            passed=True,
            message=f"OK: {self.matcher} did not occur before {self.before}.",
        )


def never(matcher: StepMatcher, *, before: StepMatcher | None = None) -> TraceAssertion:
    """Assert that matcher never occurs (or never occurs before `before`)."""
    return _NeverAssertion(matcher, before=before)


class _EveryAssertion(TraceAssertion):
    def __init__(self, matcher: StepMatcher, requires: StepMatcher) -> None:
        self.matcher = matcher
        self.requires = requires

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        ordered = sorted(ctx.steps, key=lambda s: s.seq)
        a_steps = [s for s in ordered if self.matcher.matches(s, ctx)]
        b_seqs = [s.seq for s in ordered if self.requires.matches(s, ctx)]
        bad = [s for s in a_steps if not any(b_seq < s.seq for b_seq in b_seqs)]
        if bad:
            seqs = ", ".join(f"#{s.seq}" for s in bad)
            return AssertionResult(
                passed=False,
                message=(
                    f"{self.matcher} at step(s) {seqs} had no earlier {self.requires}."
                ),
                offending_step_ids=[s.step_id for s in bad],
            )
        return AssertionResult(
            passed=True,
            message=f"OK: every {self.matcher} was preceded by {self.requires}.",
        )


def every(matcher: StepMatcher, *, requires: StepMatcher) -> TraceAssertion:
    """Assert that every occurrence of matcher has an earlier occurrence of requires."""
    return _EveryAssertion(matcher, requires=requires)


class _CountAssertion(TraceAssertion):
    def __init__(self, name: str, min_n: int | None = None, max_n: int | None = None) -> None:
        self.name = name
        self.min_n = min_n
        self.max_n = max_n

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        matched = [s for s in ctx.steps if s.name == self.name]
        count = len(matched)
        if self.max_n is not None and count > self.max_n:
            return AssertionResult(
                passed=False,
                message=f"Expected at most {self.max_n} calls to '{self.name}', got {count}.",
                offending_step_ids=[s.step_id for s in matched[self.max_n :]],
            )
        if self.min_n is not None and count < self.min_n:
            return AssertionResult(
                passed=False,
                message=f"Expected at least {self.min_n} calls to '{self.name}', got {count}.",
                offending_step_ids=[],
            )
        return AssertionResult(passed=True, message=f"OK: '{self.name}' called {count} time(s).")


def max_calls(name: str, n: int) -> TraceAssertion:
    """Assert that step `name` is called at most `n` times."""
    return _CountAssertion(name, max_n=n)


def min_calls(name: str, n: int) -> TraceAssertion:
    """Assert that step `name` is called at least `n` times."""
    return _CountAssertion(name, min_n=n)


class _CalledWithAssertion(TraceAssertion):
    def __init__(self, name: str, args_subset: dict[str, Any]) -> None:
        self.name = name
        self.args_subset = args_subset

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        matcher = StepMatcher(self.name, **self.args_subset)
        if any(matcher.matches(s, ctx) for s in ctx.steps):
            return AssertionResult(
                passed=True,
                message=f"OK: '{self.name}' was called with {self.args_subset}.",
            )
        return AssertionResult(
            passed=False,
            message=f"Expected '{self.name}' to be called with subset {self.args_subset}.",
            offending_step_ids=[],
        )


def called_with(name: str, args_subset: dict[str, Any]) -> TraceAssertion:
    """Assert that `name` was called at least once with `args_subset`."""
    return _CalledWithAssertion(name, args_subset)


class _FnAssertion(TraceAssertion):
    def __init__(self, fn: Callable[[EvalContext], AssertionResult]) -> None:
        self._fn = fn

    def evaluate(self, ctx: EvalContext) -> AssertionResult:
        return self._fn(ctx)


def output_contains(substring: str) -> TraceAssertion:
    """Assert that the stringified final output contains `substring`."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        text = str(ctx.output or "")
        if substring in text:
            return AssertionResult(passed=True, message=f"OK: output contains {substring!r}.")
        return AssertionResult(
            passed=False,
            message=f"Expected output to contain {substring!r}, got {text[:120]!r}.",
        )

    return _FnAssertion(_eval)


def output_matches(pattern: str) -> TraceAssertion:
    """Assert that the stringified final output matches regex `pattern`."""
    compiled = re.compile(pattern)

    def _eval(ctx: EvalContext) -> AssertionResult:
        text = str(ctx.output or "")
        if compiled.search(text):
            return AssertionResult(passed=True, message=f"OK: output matches /{pattern}/.")
        return AssertionResult(
            passed=False,
            message=f"Expected output to match /{pattern}/, got {text[:120]!r}.",
        )

    return _FnAssertion(_eval)


def _validate_simple_schema(data: Any, schema: dict[str, Any], path: str = "$") -> str | None:
    expected_type = schema.get("type")
    if expected_type == "object":
        if not isinstance(data, dict):
            return f"{path}: expected object, got {type(data).__name__}"
        for req in schema.get("required", []):
            if req not in data:
                return f"{path}: missing required key '{req}'"
        props = schema.get("properties", {})
        for k, subschema in props.items():
            if k in data:
                err = _validate_simple_schema(data[k], subschema, f"{path}.{k}")
                if err:
                    return err
    elif expected_type == "array":
        if not isinstance(data, list):
            return f"{path}: expected array, got {type(data).__name__}"
    elif expected_type == "string":
        if not isinstance(data, str):
            return f"{path}: expected string, got {type(data).__name__}"
    elif expected_type == "number":
        if not isinstance(data, (int, float)) or isinstance(data, bool):
            return f"{path}: expected number, got {type(data).__name__}"
    elif expected_type == "integer":
        if not isinstance(data, int) or isinstance(data, bool):
            return f"{path}: expected integer, got {type(data).__name__}"
    elif expected_type == "boolean" and not isinstance(data, bool):
        return f"{path}: expected boolean, got {type(data).__name__}"
    return None


def output_json_schema(schema: dict[str, Any]) -> TraceAssertion:
    """Assert that final output (dict or JSON string) conforms to a JSON schema."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        data = ctx.output
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError as exc:
                return AssertionResult(
                    passed=False,
                    message=f"Output is not valid JSON: {exc}",
                )
        err = _validate_simple_schema(data, schema)
        if err:
            return AssertionResult(passed=False, message=f"Schema validation failed: {err}")
        return AssertionResult(passed=True, message="OK: output matches JSON schema.")

    return _FnAssertion(_eval)


def no_error_steps() -> TraceAssertion:
    """Assert that no recorded step has an error."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        bad = [s for s in ctx.steps if s.error is not None]
        if bad:
            seqs = ", ".join(f"#{s.seq} ({s.error.type if s.error else ''})" for s in bad)
            return AssertionResult(
                passed=False,
                message=f"Found error step(s): {seqs}.",
                offending_step_ids=[s.step_id for s in bad],
            )
        return AssertionResult(passed=True, message="OK: no error steps.")

    return _FnAssertion(_eval)


def cost_under(usd: float) -> TraceAssertion:
    """Assert that total estimated LLM cost is under `usd`."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        total = 0.0
        for s in ctx.steps:
            if s.kind == "llm" and s.meta.model and s.meta.model in ctx.config.prices:
                in_p, out_p = ctx.config.prices[s.meta.model]
                total += ((s.meta.tokens_in or 0) / 1_000_000.0) * in_p
                total += ((s.meta.tokens_out or 0) / 1_000_000.0) * out_p
        if total >= usd:
            return AssertionResult(
                passed=False,
                message=f"Estimated cost ${total:.6f} >= limit ${usd:.6f}.",
            )
        return AssertionResult(passed=True, message=f"OK: cost ${total:.6f} < ${usd:.6f}.")

    return _FnAssertion(_eval)


def latency_under(ms: float) -> TraceAssertion:
    """Assert that total step duration is under `ms` milliseconds."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        total = sum(s.duration_ms for s in ctx.steps)
        if total >= ms:
            return AssertionResult(
                passed=False,
                message=f"Total step latency {total:.1f}ms >= limit {ms:.1f}ms.",
            )
        return AssertionResult(passed=True, message=f"OK: latency {total:.1f}ms < {ms:.1f}ms.")

    return _FnAssertion(_eval)


def steps_under(n: int) -> TraceAssertion:
    """Assert that total number of recorded steps is strictly under `n`."""

    def _eval(ctx: EvalContext) -> AssertionResult:
        count = len(ctx.steps)
        if count >= n:
            return AssertionResult(
                passed=False,
                message=f"Step count {count} >= limit {n}.",
            )
        return AssertionResult(passed=True, message=f"OK: {count} steps < {n}.")

    return _FnAssertion(_eval)


def answer_grounded_in(
    source: str,
    method: str = "token_overlap",
    threshold: float = 0.2,
) -> TraceAssertion:
    """Deterministic baseline grounding check using token overlap against a source step.

    Args:
        source: Step selector, e.g. 'tool:search_orders' or 'search_orders'.
        method: Currently only 'token_overlap' is supported.
        threshold: Minimum Jaccard/overlap ratio of output tokens present in source.
    """
    if method != "token_overlap":
        raise ValueError(f"Unsupported grounding method '{method}'. Use 'token_overlap'.")

    kind_filter: str | None = None
    name_filter = source
    if ":" in source:
        kind_filter, name_filter = source.split(":", 1)

    def _tokenize(text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", text.lower()))

    def _eval(ctx: EvalContext) -> AssertionResult:
        src_steps = [
            s
            for s in ctx.steps
            if s.name == name_filter and (kind_filter is None or s.kind == kind_filter)
        ]
        if not src_steps:
            return AssertionResult(
                passed=False,
                message=f"Grounding source '{source}' not found in recorded steps.",
            )
        src_tokens: set[str] = set()
        for s in src_steps:
            src_tokens |= _tokenize(ctx.get_step_result_text(s))

        out_tokens = _tokenize(str(ctx.output or ""))
        if not out_tokens:
            return AssertionResult(passed=False, message="Output is empty; cannot verify grounding.")

        overlap = len(out_tokens & src_tokens) / len(out_tokens)
        if overlap < threshold:
            return AssertionResult(
                passed=False,
                message=(
                    f"Token overlap {overlap:.2f} with '{source}' is below threshold {threshold:.2f}."
                ),
            )
        return AssertionResult(
            passed=True,
            message=f"OK: token overlap {overlap:.2f} >= {threshold:.2f} with '{source}'.",
        )

    return _FnAssertion(_eval)
