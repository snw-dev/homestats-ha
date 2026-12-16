"""Reports Home Assistant's own hardware back to the collector.

Uses POST /api/v1/agent/report (the same contract the Go agents use), so
each report also refreshes the agent's last_seen: Home Assistant shows up
as a live agent in HomeStats.
"""
from __future__ import annotations

import logging
import platform
import time
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .client import ApiError, Unauthorized, Unreachable, push_report
from .const import (
    CONF_CPU_ENTITY,
    CONF_DISK_ENTITIES,
    CONF_MEM_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_TEMPERATURE_ENTITIES,
    CONF_EXTRA_ENTITIES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _num(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """State of entity as float, or None if unavailable/non-numeric."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


def _label(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is not None:
        return str(state.attributes.get("friendly_name") or entity_id)
    return entity_id


def _label_unit(hass: HomeAssistant, entity_id: str) -> str:
    label = _label(hass, entity_id)
    state = hass.states.get(entity_id)
    unit = (state.attributes.get("unit_of_measurement") or "") if state else ""
    return f"{label} ({unit})" if unit else label


def build_payload(hass: HomeAssistant, entry: ConfigEntry, started: float) -> dict:
    def opt(key: str):
        return entry.options.get(key, entry.data.get(key))

    payload: dict = {
        "hostname": hass.config.location_name or "home-assistant",
        "os": f"Home Assistant {hass.config.version}",
        "arch": platform.machine(),
        "agent_version": "homestats-ha",
        "uptime_seconds": max(0, int(time.time() - started)),
    }
    cpu = _num(hass, opt(CONF_CPU_ENTITY))
    if cpu is not None:
        payload["cpu_pct"] = cpu
    mem = _num(hass, opt(CONF_MEM_ENTITY))
    if mem is not None:
        payload["mem_used_pct"] = mem
    disks = []
    for ent in opt(CONF_DISK_ENTITIES) or []:
        pct = _num(hass, ent)
        if pct is not None:
            disks.append({"mount": _label(hass, ent), "used_pct": pct})
    if disks:
        payload["disks"] = disks
    temps = []
    for ent in opt(CONF_TEMPERATURE_ENTITIES) or []:
        val = _num(hass, ent)
        if val is not None:
            temps.append({"label": _label(hass, ent), "value": val})
    if temps:
        payload["temps"] = temps
    extras = []
    for ent in opt(CONF_EXTRA_ENTITIES) or []:
        val = _num(hass, ent)
        if val is not None:
            extras.append({"label": _label_unit(hass, ent), "value": val})
    if extras:
        payload["extras"] = extras
    return payload


async def async_start_pusher(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Start periodic reports when at least one report entity is configured."""
    def opt(key: str):
        return entry.options.get(key, entry.data.get(key))

    if not any(
        opt(k)
        for k in (
            CONF_CPU_ENTITY,
            CONF_MEM_ENTITY,
            CONF_DISK_ENTITIES,
            CONF_TEMPERATURE_ENTITIES,
            CONF_EXTRA_ENTITIES,
        )
    ):
        return
    base_url = entry.data["url"]
    token = entry.data["token"]
    started = time.time()
    warned: set[str] = set()

    async def _report(_now=None) -> None:
        payload = build_payload(hass, entry, started)
        try:
            await push_report(
                async_get_clientsession(hass), base_url, token, payload
            )
            warned.clear()
        except Unauthorized as err:
            if "auth" not in warned:
                warned.add("auth")
                _LOGGER.error("HomeStats push rejected (check token scope): %s", err)
        except (Unreachable, ApiError) as err:
            if "conn" not in warned:
                warned.add("conn")
                _LOGGER.warning("HomeStats push failed: %s", err)

    interval = entry.options.get(
        CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    entry.async_on_unload(
        async_track_time_interval(
            hass, _report, timedelta(seconds=int(interval)), name=DOMAIN
        )
    )
    hass.async_create_task(_report())
