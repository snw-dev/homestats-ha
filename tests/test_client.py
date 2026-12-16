"""Tests for the HomeStats API client against a local fake collector."""
from __future__ import annotations

import asyncio
import importlib.util
import os

import aiohttp
import pytest
from aiohttp import web

# Load client.py directly: it is deliberately HA-free, and importing the
# package __init__ would drag in the whole homeassistant dependency.
_spec = importlib.util.spec_from_file_location(
    "hs_client",
    os.path.join(os.path.dirname(__file__), "..", "custom_components", "homestats", "client.py"),
)
_mod = importlib.util.module_from_spec(_spec)
import sys

sys.modules["hs_client"] = _mod  # dataclass processing needs this
_spec.loader.exec_module(_mod)

ApiError = _mod.ApiError
Sample = _mod.Sample
Unauthorized = _mod.Unauthorized
Unreachable = _mod.Unreachable
fetch_latest = _mod.fetch_latest
push_report = _mod.push_report
human_name = _mod.human_name
map_unit = _mod.map_unit
state_class_for = _mod.state_class_for

ITEMS = [
    {"name": "server.cpu.usage", "unit": "percent", "kind": "gauge",
     "entity": "system", "ts": 1700000000, "value": 12.5},
    {"name": "homestats.speedtest.runs", "unit": "count", "kind": "counter",
     "entity": "", "ts": 1700000001, "value": 7},
    {"name": "container.cpu.usage", "unit": "percent", "kind": "gauge",
     "entity": "frigate", "ts": 1700000002, "value": 3.25},
]


def envelope(items, total=None):
    return {
        "status": "ok",
        "timestamp": "2023-11-14T22:13:20Z",
        "data": {"items": items, "total": len(ITEMS) if total is None else total, "limit": 2, "offset": 0},
    }


def make_app(mode="ok"):
    calls = {"n": 0}

    async def metrics(request):
        calls["n"] += 1
        auth = request.headers.get("Authorization", "")
        if mode == "auth" and auth != "Bearer good":
            return web.json_response(
                {"status": "error", "timestamp": "",
                 "error": {"code": "unauthorized", "message": "bad token"}},
                status=401,
            )
        if request.query.get("name") == "server":
            return web.json_response(envelope(ITEMS[:1], total=1))
        if mode == "error":
            return web.json_response(
                {"status": "error", "timestamp": "",
                 "error": {"code": "internal", "message": "db went bang"}},
                status=500,
            )
        offset = int(request.query.get("offset", "0"))
        limit = int(request.query.get("limit", "1000"))
        return web.json_response(envelope(ITEMS[offset:offset + limit]))

    async def report(request):
        auth = request.headers.get("Authorization", "")
        if mode == "auth" and auth != "Bearer agentgood":
            return web.json_response(
                {"status": "error", "timestamp": "",
                 "error": {"code": "unauthorized", "message": "bad agent token"}},
                status=401,
            )
        if mode == "error":
            return web.json_response(
                {"status": "error", "timestamp": "",
                 "error": {"code": "internal", "message": "db went bang"}},
                status=500,
            )
        body = await request.json()
        return web.json_response(
            {"status": "ok", "timestamp": "",
             "data": {"agent_id": "homeassistant", "echo": body}}
        )

    app = web.Application()
    app.router.add_get("/api/v1/metrics", metrics)
    app.router.add_post("/api/v1/agent/report", report)
    return app


def run_with_server(coro_fn, mode="ok"):
    async def drive():
        runner = web.AppRunner(make_app(mode))
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with aiohttp.ClientSession() as session:
                return await coro_fn(session, f"http://127.0.0.1:{port}")
        finally:
            await runner.cleanup()

    return asyncio.run(drive())


def test_fetch_latest_pages_through_all_series():
    samples = run_with_server(
        lambda s, base: fetch_latest(s, base, "good", page_size=2)
    )
    assert [s.name for s in samples] == [i["name"] for i in ITEMS]
    assert samples[0] == Sample("server.cpu.usage", "percent", "gauge", "system", 1700000000, 12.5)
    assert samples[1].key == "homestats.speedtest.runs|"


def test_name_filter_sent_as_query():
    samples = run_with_server(
        lambda s, base: fetch_latest(s, base, "good", name_filter="server")
    )
    assert len(samples) == 1 and samples[0].name == "server.cpu.usage"


def test_bad_token_raises_unauthorized():
    with pytest.raises(Unauthorized):
        run_with_server(lambda s, base: fetch_latest(s, base, "wrong"), mode="auth")


def test_error_envelope_raises_api_error():
    with pytest.raises(ApiError, match="db went bang"):
        run_with_server(lambda s, base: fetch_latest(s, base, "good"), mode="error")


def test_unreachable_host():
    with pytest.raises(Unreachable):
        run_with_server(lambda s, _: fetch_latest(s, "http://127.0.0.1:1", "good", timeout_s=2))


def test_push_report_ok():
    payload = {"hostname": "ha", "uptime_seconds": 5,
               "temps": [{"label": "CPU", "value": 44.0}]}
    data = run_with_server(
        lambda s, base: push_report(s, base, "agentgood", payload)
    )
    assert data["agent_id"] == "homeassistant"
    assert data["echo"] == payload


def test_push_report_bad_token():
    with pytest.raises(Unauthorized):
        run_with_server(
            lambda s, base: push_report(s, base, "wrong", {"hostname": "ha"}),
            mode="auth",
        )


def test_push_report_error_envelope():
    with pytest.raises(ApiError, match="db went bang"):
        run_with_server(
            lambda s, base: push_report(s, base, "agentgood", {"hostname": "ha"}),
            mode="error",
        )


def test_map_unit():
    assert map_unit("percent") == (None, "%")
    assert map_unit("bytes") == ("data", "B")
    assert map_unit("celsius") == ("temperature", "°C")
    assert map_unit("count") == (None, None)
    assert map_unit("mbit_s") == (None, "mbit_s")
    assert map_unit("") == (None, None)


def test_state_class_and_human_name():
    assert state_class_for("counter") == "total"
    assert state_class_for("gauge") == "measurement"
    assert human_name("server.cpu.usage", "system") == "Server Cpu Usage System"
    assert human_name("homestats.db.size_bytes", "") == "Homestats Db Size Bytes"
