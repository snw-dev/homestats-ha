"""Tests for the HomeStats API client against a local fake collector."""
from __future__ import annotations

import asyncio
import json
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


# --- push targets -----------------------------------------------------------

push_target = _mod.push_target
to_prometheus = _mod.to_prometheus
to_influx = _mod.to_influx
auth_headers = _mod.auth_headers

REPORT = {
    "hostname": "ha box",
    "uptime_seconds": 60,
    "cpu_pct": 12.5,
    "disks": [{"mount": "/", "used_pct": 40.0, "used": 400, "free": 600}],
    "temps": [{"label": 'CPU "pkg"', "value": 44.0}],
    "extras": [{"label": "Power, W (W)", "value": 230.0}],
}


def test_auth_headers_blank_token_sends_nothing():
    assert auth_headers("") == {}
    assert auth_headers(None) == {}
    assert auth_headers(" t ") == {"Authorization": "Bearer t"}
    assert auth_headers("t", "Token") == {"Authorization": "Token t"}


def test_to_prometheus():
    text = to_prometheus(REPORT)
    assert "# TYPE homestats_cpu_pct gauge\nhomestats_cpu_pct 12.5\n" in text
    assert 'homestats_disk_used_bytes{mount="/"} 400.0' in text
    assert 'homestats_temp_celsius{label="CPU \\"pkg\\""} 44.0' in text
    assert text.count("# TYPE homestats_disk_used_pct") == 1
    assert text.endswith("\n")


def test_to_influx_escapes_tags():
    lines = to_influx(REPORT).splitlines()
    assert "homestats_cpu_pct,host=ha\\ box value=12.5" in lines
    assert "homestats_disk_free_bytes,host=ha\\ box,mount=/ value=600.0" in lines
    assert "homestats_extra,host=ha\\ box,label=Power\\,\\ W\\ (W) value=230.0" in lines


def capture_server(status=200):
    seen = []

    async def handler(request):
        seen.append({
            "method": request.method,
            "path": request.path,
            "query": dict(request.query),
            "auth": request.headers.get("Authorization"),
            "type": request.headers.get("Content-Type"),
            "body": await request.text(),
        })
        return web.Response(status=status, text="nope" if status >= 300 else "")

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    return app, seen


def run_capture(target, url_suffix, token, status=200):
    app, seen = capture_server(status)

    async def drive():
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with aiohttp.ClientSession() as session:
                await push_target(
                    session, target, f"http://127.0.0.1:{port}{url_suffix}", token, REPORT
                )
        finally:
            await runner.cleanup()

    asyncio.run(drive())
    return seen


def test_push_pushgateway():
    [req] = run_capture("pushgateway", "/", "")
    assert req["method"] == "PUT"
    assert req["path"] == "/metrics/job/homestats/instance/ha box"
    assert req["auth"] is None
    assert "homestats_cpu_pct 12.5" in req["body"]


def test_push_influxdb_keeps_query_and_uses_token_scheme():
    [req] = run_capture("influxdb", "/api/v2/write?org=o&bucket=b", "secret")
    assert req["method"] == "POST" and req["path"] == "/api/v2/write"
    assert req["query"] == {"org": "o", "bucket": "b"}
    assert req["auth"] == "Token secret"
    assert "homestats_cpu_pct,host=ha\\ box value=12.5" in req["body"]


def test_push_webhook_json():
    [req] = run_capture("webhook", "/hook", "abc")
    assert req["method"] == "POST" and req["path"] == "/hook"
    assert req["auth"] == "Bearer abc"
    assert req["type"].startswith("application/json")
    assert json.loads(req["body"]) == REPORT


def test_push_target_errors():
    with pytest.raises(Unauthorized):
        run_capture("webhook", "/", "x", status=401)
    with pytest.raises(ApiError, match="HTTP 500"):
        run_capture("influxdb", "/write", "", status=500)
    with pytest.raises(ValueError):
        run_capture("nope", "/", "")


def test_push_target_homestats_uses_agent_report():
    data = run_with_server(
        lambda s, base: push_target(s, "homestats", base, "agentgood", {"hostname": "ha"}),
        mode="auth",
    )
    assert data is None
