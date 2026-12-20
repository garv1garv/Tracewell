"""Phase 1 acceptance tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from demo.buggy_agent.agent import run_agent

import tracewell
from tracewell.cassette.canon import hash_request
from tracewell.cassette.models import UnsupportedFormatVersionError
from tracewell.cassette.store import CassetteStore
from tracewell.config import TracewellConfig
from tracewell.export.otel import export_run_otel
from tracewell.replay.engine import ReplayDivergenceError, ReplayEngine


# 1. Hash stability and sensitivity
def test_hash_stability_and_sensitivity() -> None:
    b1 = {"model": "gpt-4o", "temperature": 0.70, "messages": [{"role": "user", "content": "hi"}]}
    b2 = {"messages": [{"content": "hi", "role": "user"}], "temperature": 0.7, "model": "gpt-4o"}
    h1 = hash_request("POST", "https://api.openai.com/v1/chat/completions", b1)
    h2 = hash_request("POST", "https://other.host/v1/chat/completions", b2)
    assert h1 == h2

    # Volatile field dropped
    b3 = {**b1, "user": "user-123", "request_id": "req-999"}
    h3 = hash_request(
        "POST",
        "https://api.openai.com/v1/chat/completions",
        b3,
        volatile_fields=["user", "request_id"],
    )
    assert h3 == h1

    # Changing message, temperature, or model changes hash
    assert (
        hash_request(
            "POST",
            "https://api.openai.com/v1/chat/completions",
            {**b1, "temperature": 0.8},
        )
        != h1
    )
    assert (
        hash_request(
            "POST",
            "https://api.openai.com/v1/chat/completions",
            {**b1, "model": "gpt-4o-mini"},
        )
        != h1
    )


# 2. Record then replay: identical final output and step sequence with sockets blocked
def test_record_and_replay_offline(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))
    tracewell.seed(42)

    with tracewell.run(name="offline-test", mode="record", run_id="r1", config=cfg) as rec:
        out1 = run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)
        rec.set_output(out1)

    with tracewell.run(name="offline-test", mode="replay", run_id="r1", config=cfg):
        out2 = run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)

    assert out1 == out2
    store = CassetteStore(cfg.tracewell_dir)
    steps = store.load_steps("r1")
    assert len(steps) >= 4
    assert store.load_manifest("r1").seed == 42


# 3. Concurrency: async agent with parallel calls replays correctly
@pytest.mark.asyncio
async def test_async_parallel_replay(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msg = body["messages"][0]["content"]
        return httpx.Response(200, json={"reply": f"echo:{msg}"})

    transport = httpx.MockTransport(handler)

    async def run_parallel() -> list[str]:
        async with httpx.AsyncClient(transport=transport) as client:
            r1, r2 = await asyncio.gather(
                client.post(
                    "http://localhost/v1/chat/completions",
                    json={"model": "m", "messages": [{"role": "user", "content": "a"}]},
                ),
                client.post(
                    "http://localhost/v1/chat/completions",
                    json={"model": "m", "messages": [{"role": "user", "content": "b"}]},
                ),
            )
            return [r1.json()["reply"], r2.json()["reply"]]

    with tracewell.run(name="async", mode="record", run_id="async1", config=cfg):
        res_rec = await run_parallel()

    with tracewell.run(name="async", mode="replay", run_id="async1", config=cfg):
        res_rep = await run_parallel()

    assert res_rec == ["echo:a", "echo:b"]
    assert res_rep == res_rec


# 4. Streaming: replayed chunk sequence equals recorded
def test_streaming_replay(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    class ChunkStream(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            yield b"data: hello\n\n"
            yield b"data: world\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=ChunkStream()
        )

    transport = httpx.MockTransport(handler)

    def do_stream() -> list[bytes]:
        with (
            httpx.Client(transport=transport) as client,
            client.stream(
                "POST",
                "http://localhost/v1/chat/completions",
                json={
                    "model": "m",
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}],
                },
            ) as resp,
        ):
            return list(resp.iter_bytes())

    with tracewell.run(name="stream", mode="record", run_id="s1", config=cfg):
        chunks_rec = do_stream()

    with tracewell.run(name="stream", mode="replay", run_id="s1", config=cfg):
        chunks_rep = do_stream()

    assert chunks_rec == [b"data: hello\n\n", b"data: world\n\n"]
    assert chunks_rep == chunks_rec


# 5. Error replay: recorded HTTP 500 and timeout replay as the same exceptions
def test_error_and_timeout_replay(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body["messages"][0]["content"] == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(500, json={"error": "server_error"})

    transport = httpx.MockTransport(handler)

    with (
        tracewell.run(name="err", mode="record", run_id="e1", config=cfg),
        httpx.Client(transport=transport) as client,
    ):
        with pytest.raises(httpx.ReadTimeout):
            client.post(
                "http://localhost/v1/chat/completions",
                json={"model": "m", "messages": [{"role": "user", "content": "timeout"}]},
            )
        resp_500 = client.post(
            "http://localhost/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "500"}]},
        )
        assert resp_500.status_code == 500

    with (
        tracewell.run(name="err", mode="replay", run_id="e1", config=cfg),
        httpx.Client(transport=transport) as client,
    ):
        with pytest.raises(httpx.ReadTimeout):
            client.post(
                "http://localhost/v1/chat/completions",
                json={"model": "m", "messages": [{"role": "user", "content": "timeout"}]},
            )
        rep_500 = client.post(
            "http://localhost/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "500"}]},
        )
        assert rep_500.status_code == 500


# 6. Divergence: changing one message produces a report naming the exact field path
def test_divergence_report_field_path(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))

    with (
        tracewell.run(name="div", mode="record", run_id="d1", config=cfg),
        httpx.Client(transport=transport) as client,
    ):
        client.post(
            "http://localhost/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "original"}]},
        )

    with (
        pytest.raises(ReplayDivergenceError) as exc_info,
        tracewell.run(name="div", mode="replay", run_id="d1", config=cfg),
        httpx.Client(transport=transport) as client,
    ):
        client.post(
            "http://localhost/v1/chat/completions",
            json={"model": "m", "messages": [{"role": "user", "content": "changed"}]},
        )

    paths = [d.path for d in exc_info.value.report.diffs]
    assert "messages[0].content" in paths


# 7. Unconsumed-step detection works
def test_unconsumed_step_detection(tmp_path: Path) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    with tracewell.run(name="unconsumed", mode="record", run_id="u1", config=cfg):
        run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)

    store = CassetteStore(cfg.tracewell_dir)
    engine = ReplayEngine(run_id="u1", store=store, config=cfg)
    assert len(engine.unconsumed_steps()) >= 4


# 8. Secrets: planted fake API key never appears anywhere under .tracewell
def test_no_secrets_in_cassette(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))
    fake_secret = "sk-test-FAKE-KEY-1234567890"
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))

    with (
        tracewell.run(name="sec", mode="record", run_id="sec1", config=cfg),
        httpx.Client(transport=transport) as client,
    ):
        client.post(
            "http://localhost/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {fake_secret}",
                "x-api-key": fake_secret,
                "content-type": "application/json",
            },
            json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
        )

    for p in cfg.tracewell_dir.rglob("*"):
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            assert fake_secret not in text, f"Secret leaked in {p}"


# 9. Unknown format_version rejected with a clear message
def test_unknown_format_version_rejected(tmp_path: Path) -> None:
    store = CassetteStore(tmp_path / ".tracewell")
    rdir = store.run_dir("badver")
    rdir.mkdir(parents=True)
    (rdir / "manifest.json").write_text(
        json.dumps({"format_version": 999, "run_id": "badver"}), encoding="utf-8"
    )
    with pytest.raises(UnsupportedFormatVersionError, match="format_version=999"):
        store.load_manifest("badver")


# 10. Crash safety: kill/crash mid-run leaves cassette loadable with status "error"
def test_crash_safety_manifest_status_error(tmp_path: Path) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))

    with (
        pytest.raises(RuntimeError, match="boom"),
        tracewell.run(name="crash", mode="record", run_id="c1", config=cfg),
    ):
        raise RuntimeError("boom")

    store = CassetteStore(cfg.tracewell_dir)
    manifest = store.load_manifest("c1")
    assert manifest.status == "error"


# Extra: OTel export produces valid OTLP-style structure
def test_otel_export(tmp_path: Path, block_network: None) -> None:
    tracewell.init()
    cfg = TracewellConfig(dir=str(tmp_path / ".tracewell"))
    with tracewell.run(name="otel", mode="record", run_id="o1", config=cfg):
        run_agent("What is the status of order 118?", use_fake_model=True, bug_a=True)

    store = CassetteStore(cfg.tracewell_dir)
    otel = export_run_otel(store.load_manifest("o1"), store.load_steps("o1"))
    assert "resourceSpans" in otel
    spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert len(spans) >= 5
