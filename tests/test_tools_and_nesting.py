"""Tests for @tool decorator, type serialization, and parent/child step nesting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

import tracewell
from tracewell.capture.tools import ToolSerializationError
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig


@dataclass
class Item:
    name: str
    qty: int


class Payload(BaseModel):
    ok: bool


def test_tool_serialization_and_nesting(tmp_path: Path) -> None:
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    @tracewell.tool
    def child_tool(dt: datetime, amount: Decimal, item: Item) -> Payload:
        _ = (dt, amount, item)
        return Payload(ok=True)

    @tracewell.tool
    def parent_tool() -> bool:
        res = child_tool(
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            Decimal("12.34"),
            Item(name="widget", qty=2),
        )
        return bool(res.ok)

    @tracewell.tool
    def bad_tool(x: object) -> object:
        return x

    with tracewell.run(name="nesting", mode="record", run_id="nest1", config=cfg):
        assert parent_tool() is True
        with pytest.raises(ToolSerializationError, match="Cannot serialize value of type"):
            bad_tool(object())

    store = CassetteStore(cfg.tracewell_dir)
    steps = store.load_steps("nest1")
    by_name = {s.name: s for s in steps}
    assert by_name["child_tool"].parent_id == by_name["parent_tool"].step_id


@pytest.mark.asyncio
async def test_async_tool_record_and_replay(tmp_path: Path) -> None:
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))
    calls = 0

    @tracewell.tool
    async def async_lookup(key: str) -> dict[str, str]:
        nonlocal calls
        calls += 1
        return {"key": key}

    with tracewell.run(name="async-tool", mode="record", run_id="at1", config=cfg):
        r1 = await async_lookup("k1")

    with tracewell.run(name="async-tool", mode="replay", run_id="at1", config=cfg):
        r2 = await async_lookup("k1")

    assert r1 == r2 == {"key": "k1"}
    assert calls == 1
