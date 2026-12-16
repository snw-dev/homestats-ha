"""HomeStats collector API client.

No Home Assistant imports on purpose: the wire format, paging and unit
mapping live here so they can be tested standalone with plain aiohttp.
"""
from __future__ import annotations

from dataclasses import dataclass

import aiohttp


class HomestatsError(Exception):
    """Base error for collector API failures."""


class Unauthorized(HomestatsError):
    """Bearer token missing or rejected (HTTP 401)."""


class Unreachable(HomestatsError):
    """Collector could not be reached."""


class ApiError(HomestatsError):
    """Collector answered, but the envelope reported an error."""


@dataclass(frozen=True)
class Sample:
    name: str
    unit: str
    kind: str
    entity: str
    ts: int
    value: float

    @property
    def key(self) -> str:
        return f"{self.name}|{self.entity}"


def map_unit(unit: str) -> tuple[str | None, str | None]:
    """Return (device_class, unit_of_measurement) for a collector unit.

    Unknown units are passed through verbatim (HA displays them unconverted);
    an empty unit yields no unit at all.
    """
    return {
        "percent": (None, "%"),
        "bytes": ("data", "B"),
        "celsius": ("temperature", "°C"),
        "seconds": ("duration", "s"),
        "count": (None, None),
    }.get(unit, (None, unit or None))


def state_class_for(kind: str) -> str:
    return "total" if kind == "counter" else "measurement"


def human_name(name: str, entity: str) -> str:
    """'server.cpu.usage' + 'system' -> 'Server Cpu Usage System'."""
    def clean(value: str) -> str:
        for sep in (".", "_", "/", ":"):
            value = value.replace(sep, " ")
        return " ".join(value.split())

    label = clean(name)
    if entity:
        label += " " + clean(entity)
    return label.title()


async def fetch_latest(
    session: aiohttp.ClientSession,
    base_url: str,
    token: str,
    name_filter: str = "",
    page_size: int = 1000,
    timeout_s: int = 10,
) -> list[Sample]:
    """GET /api/v1/metrics (latest sample per series), following paging."""
    url = base_url.rstrip("/") + "/api/v1/metrics"
    headers = {"Authorization": f"Bearer {token}"}
    samples: list[Sample] = []
    offset, total = 0, None
    while total is None or offset < total:
        params = {"limit": str(max(1, min(page_size, 10000))), "offset": str(offset)}
        if name_filter:
            params["name"] = name_filter
        try:
            async with session.get(
                url,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout_s),
            ) as resp:
                if resp.status == 401:
                    raise Unauthorized("collector rejected the token")
                # Fail() answers with a JSON envelope at the mapped status,
                # so the body carries a better message than the status alone.
                try:
                    payload = await resp.json()
                except ValueError:
                    payload = None
        except (aiohttp.ClientError, TimeoutError) as err:
            raise Unreachable(str(err)) from err
        if resp.status != 200 or not payload or payload.get("status") not in ("ok", "partial"):
            err = (payload or {}).get("error") or {}
            raise ApiError(err.get("message") or f"HTTP {resp.status} from collector")
        data = payload.get("data") or {}
        items = data.get("items") or []
        total = int(data.get("total", len(items)))
        for it in items:
            samples.append(
                Sample(
                    name=str(it["name"]),
                    unit=str(it.get("unit") or ""),
                    kind=str(it.get("kind") or "gauge"),
                    entity=str(it.get("entity") or ""),
                    ts=int(it["ts"]),
                    value=float(it["value"]),
                )
            )
        if not items:
            break
        offset += len(items)
    return samples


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
            headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            if resp.status == 401:
                raise Unauthorized("collector rejected the agent token")
            try:
                body = await resp.json()
            except ValueError:
                body = None
    except (aiohttp.ClientError, TimeoutError) as err:
        raise Unreachable(str(err)) from err
    if resp.status != 200 or not body or body.get("status") not in ("ok", "partial"):
        err = (body or {}).get("error") or {}
        raise ApiError(err.get("message") or f"HTTP {resp.status} from collector")
    return body.get("data") or {}
