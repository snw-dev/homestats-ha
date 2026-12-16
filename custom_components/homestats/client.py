"""Push client: sends a report to a target in that target's format.

No Home Assistant imports on purpose, so it can be tested standalone with
plain aiohttp.
"""
from __future__ import annotations

import json
from urllib.parse import quote

import aiohttp

# Where Home Assistant pushes its data.
TARGET_HOMESTATS = "homestats"
TARGET_PUSHGATEWAY = "pushgateway"
TARGET_INFLUXDB = "influxdb"
TARGET_WEBHOOK = "webhook"
TARGETS = (TARGET_PUSHGATEWAY, TARGET_INFLUXDB, TARGET_WEBHOOK, TARGET_HOMESTATS)


def auth_headers(token: str | None, scheme: str = "Bearer") -> dict[str, str]:
    """Authorization header, or none at all when no token is set."""
    token = (token or "").strip()
    return {"Authorization": f"{scheme} {token}"} if token else {}


class HomestatsError(Exception):
    """Base error for collector API failures."""


class Unauthorized(HomestatsError):
    """Bearer token missing or rejected (HTTP 401)."""


class Unreachable(HomestatsError):
    """Collector could not be reached."""


class ApiError(HomestatsError):
    """Collector answered, but the envelope reported an error."""


async def push_report(
    session: aiohttp.ClientSession,
    base_url: str,
    token: str,
    payload: dict,
    timeout_s: int = 10,
) -> dict:
    """POST /api/v1/agent/report with an agent-scope token."""
    url = base_url.rstrip("/") + "/api/v1/agent/report"
    try:
        async with session.post(
            url,
            json=payload,
            headers=auth_headers(token),
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status == 401:
                raise Unauthorized("collector rejected the agent token")
            try:
                body = await resp.json(content_type=None)
            except ValueError:
                body = None
    except (aiohttp.ClientError, TimeoutError) as err:
        raise Unreachable(str(err) or type(err).__name__) from err
    if not isinstance(body, dict):
        body = None
    if resp.status != 200 or not body or body.get("status") not in ("ok", "partial"):
        err = (body or {}).get("error") or {}
        raise ApiError(err.get("message") or f"HTTP {resp.status} from collector")
    return body.get("data") or {}


def _rows(payload: dict) -> list[tuple[str, dict[str, str], float]]:
    """Flatten a report payload into (metric, labels, value) rows."""
    rows: list[tuple[str, dict[str, str], float]] = []
    for key, metric in (
        ("cpu_pct", "cpu_pct"),
        ("mem_used_pct", "mem_used_pct"),
        ("uptime_seconds", "uptime_seconds"),
    ):
        if payload.get(key) is not None:
            rows.append((metric, {}, float(payload[key])))
    for disk in payload.get("disks") or []:
        labels = {"mount": str(disk.get("mount") or "unknown")}
        for key, metric in (
            ("used_pct", "disk_used_pct"),
            ("used", "disk_used_bytes"),
            ("free", "disk_free_bytes"),
        ):
            if disk.get(key) is not None:
                rows.append((metric, labels, float(disk[key])))
    for item in payload.get("temps") or []:
        rows.append(("temp_celsius", {"label": str(item["label"])}, float(item["value"])))
    for item in payload.get("extras") or []:
        rows.append(("extra", {"label": str(item["label"])}, float(item["value"])))
    return rows


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def to_prometheus(payload: dict) -> str:
    """Prometheus text exposition format (for a Pushgateway)."""
    lines: list[str] = []
    typed: set[str] = set()
    for metric, labels, value in _rows(payload):
        name = f"homestats_{metric}"
        if name not in typed:
            typed.add(name)
            lines.append(f"# TYPE {name} gauge")
        label_txt = ",".join(f'{k}="{_prom_escape(v)}"' for k, v in labels.items())
        lines.append(f"{name}{{{label_txt}}} {value!r}" if label_txt else f"{name} {value!r}")
    return "\n".join(lines) + "\n" if lines else ""


def _influx_escape(value: str) -> str:
    value = value.replace("\r", " ").replace("\n", " ")
    for ch in ("\\", ",", "=", " "):
        value = value.replace(ch, "\\" + ch)
    return value or "unknown"


def to_influx(payload: dict) -> str:
    """InfluxDB line protocol, one point per row, server-side timestamps."""
    host = _influx_escape(str(payload.get("hostname") or "home-assistant"))
    lines = []
    for metric, labels, value in _rows(payload):
        tags = "".join(f",{k}={_influx_escape(v)}" for k, v in labels.items())
        lines.append(f"homestats_{metric},host={host}{tags} value={value!r}")
    return "\n".join(lines) + "\n" if lines else ""


async def push_target(
    session: aiohttp.ClientSession,
    target: str,
    base_url: str,
    token: str | None,
    payload: dict,
    timeout_s: int = 10,
) -> None:
    """Push one report to the configured target in its own format.

    - homestats:   POST {url}/api/v1/agent/report (JSON, Bearer token)
    - pushgateway: PUT {url}/metrics/job/homestats/instance/<hostname>
    - influxdb:    POST line protocol to the full write URL given
                   (e.g. .../api/v2/write?org=O&bucket=B), "Token" auth
    - webhook:     POST the report JSON to the URL, Bearer token
    """
    if target == TARGET_HOMESTATS:
        await push_report(session, base_url, token or "", payload, timeout_s)
        return
    url = base_url.rstrip("/")
    if target == TARGET_PUSHGATEWAY:
        host = str(payload.get("hostname") or "home-assistant")
        method, url = "PUT", f"{url}/metrics/job/homestats/instance/{quote(host, safe='')}"
        body = to_prometheus(payload)
        headers = {"Content-Type": "text/plain; version=0.0.4", **auth_headers(token)}
    elif target == TARGET_INFLUXDB:
        method, body = "POST", to_influx(payload)
        headers = {"Content-Type": "text/plain; charset=utf-8", **auth_headers(token, "Token")}
    elif target == TARGET_WEBHOOK:
        method, body = "POST", json.dumps(payload)
        headers = {"Content-Type": "application/json", **auth_headers(token)}
    else:
        raise ValueError(f"unknown target {target!r}")
    try:
        async with session.request(
            method,
            url,
            data=body.encode(),
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status in (401, 403):
                raise Unauthorized(f"{target} rejected the token")
            if resp.status >= 300:
                text = (await resp.text())[:200]
                raise ApiError(f"HTTP {resp.status} from {target}: {text}")
    except (aiohttp.ClientError, TimeoutError) as err:
        raise Unreachable(str(err) or type(err).__name__) from err
