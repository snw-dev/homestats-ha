"""Pushes Home Assistant's own hardware stats to the configured target.

For the HomeStats collector this is POST /api/v1/agent/report (the same
contract the Go agents use), so Home Assistant shows up as a live agent.
Other targets get the same report in their own format (see client.push_target).
"""
from __future__ import annotations

import logging
import platform
import re
import time
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .client import TARGET_HOMESTATS, ApiError, Unauthorized, Unreachable, push_target
from .const import (
    CONF_CPU_ENTITY,
    CONF_DISK_ENTITIES,
    CONF_MEM_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_TARGET,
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


_UNIT_TO_BYTES = {
    "B": 1,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
    "TiB": 1024**4,
    "kB": 1000,
    "MB": 1000**2,
    "GB": 1000**3,
    "TB": 1000**4,
}


def _disk_mount(label: str) -> str:
    """"System Monitor disk use /config" -> "/config"; else whole label."""
    if label.lower().startswith("system monitor "):
        label = label[len("System Monitor "):]
    words = label.split()
    if (
        len(words) > 2
        and words[0].lower() == "disk"
        and words[1].lower() in ("usage", "use", "used", "free", "total")
    ):
        return " ".join(words[2:]) or label
    return label


def _disk_kind(label: str) -> str | None:
    """"used" or "free" from the words before the mount ("Disk free /media")."""
    mount = _disk_mount(label)
    head = label[: label.rfind(mount)] if mount != label else label
    words = set(re.findall(r"[a-z]+", head.lower()))
    if "free" in words:
        return "free"
    if words & {"use", "used", "usage"}:
        return "used"
    return None


def _celsius(value: float, unit: str) -> float:
    """Temperature in °C; Fahrenheit and Kelvin sensors are converted."""
    if unit in ("°F", "℉", "F"):
        return round((value - 32) * 5 / 9, 1)
    if unit == "K":
        return round(value - 273.15, 1)
    return value


def display_name(hass: HomeAssistant) -> str:
    """Name shown for this machine on the target.

    HA's location name defaults to "Home", which says nothing on a list of
    machines, so always lead with "Home Assistant".
    """
    location = (hass.config.location_name or "").strip()
    if not location or location.lower() in ("home", "home assistant"):
        return "Home Assistant"
    return f"Home Assistant ({location})"


def _boot_time(hass: HomeAssistant) -> float | None:
    """Machine boot time from System Monitor's "Last boot" sensor, if any.

    System Monitor's own sensor wins over other devices' last-boot sensors;
    unavailable or unparsable states are skipped.
    """
    all_states = getattr(hass.states, "async_all", None)
    if all_states is None:
        return None
    candidates = [
        state
        for state in all_states("sensor")
        if "last_boot" in state.entity_id
        # "timestamp" in older HA, "uptime" in newer releases
        and state.attributes.get("device_class") in ("timestamp", "uptime")
    ]
    candidates.sort(key=lambda st: not st.entity_id.startswith("sensor.system_monitor_"))
    for state in candidates:
        try:
            return datetime.fromisoformat(state.state).timestamp()
        except (TypeError, ValueError):
            continue
    return None


async def _source_ip(hass: HomeAssistant) -> str | None:
    """LAN IP Home Assistant uses to reach the network (HA's network helper)."""
    try:
        from homeassistant.components.network import async_get_source_ip

        return await async_get_source_ip(hass)
    except Exception:  # noqa: BLE001 - optional; never break a report over it
        return None


def build_payload(
    hass: HomeAssistant, entry: ConfigEntry, started: float, ip: str | None = None
) -> dict:
    def opt(key: str):
        return entry.options.get(key, entry.data.get(key))

    payload: dict = {
        "hostname": display_name(hass),
        "os": f"Home Assistant {HA_VERSION}",
        "arch": platform.machine(),
        "agent_version": "homestats-ha",
        # Real machine uptime when System Monitor's Last boot is available,
        # otherwise time since Home Assistant started.
        "uptime_seconds": max(0, int(time.time() - (_boot_time(hass) or started))),
    }
    if ip:
        payload["ip"] = ip
    cpu = _num(hass, opt(CONF_CPU_ENTITY))
    if cpu is not None:
        payload["cpu_pct"] = cpu
    mem = _num(hass, opt(CONF_MEM_ENTITY))
    if mem is not None:
        payload["mem_used_pct"] = mem
    # Disk pickers may hold % sensors (usage) and data-size sensors
    # (use/free). Entities sharing a mount merge into one disk entry;
    # sizes are converted to bytes for the collector's disk.free/disk.used.
    by_mount: dict[str, dict] = {}
    for ent in opt(CONF_DISK_ENTITIES) or []:
        val = _num(hass, ent)
        if val is None:
            continue
        state = hass.states.get(ent)
        unit = (state.attributes.get("unit_of_measurement") or "") if state else ""
        label = _label(hass, ent)
        entry_disk = by_mount.setdefault(_disk_mount(label), {})
        if unit == "%":
            entry_disk["used_pct"] = val
        elif unit in _UNIT_TO_BYTES:
            key = _disk_kind(label)
            if key:
                entry_disk[key] = int(val * _UNIT_TO_BYTES[unit])
    for fields in by_mount.values():
        if "used_pct" not in fields and "used" in fields and "free" in fields:
            total = fields["used"] + fields["free"]
            if total:
                fields["used_pct"] = round(100.0 * fields["used"] / total, 1)
    disks = [
        {"mount": mount, **fields}
        for mount, fields in by_mount.items()
        if fields
    ]
    if disks:
        payload["disks"] = disks
    temps = []
    for ent in opt(CONF_TEMPERATURE_ENTITIES) or []:
        val = _num(hass, ent)
        if val is not None:
            state = hass.states.get(ent)
            unit = (state.attributes.get("unit_of_measurement") or "") if state else ""
            temps.append({"label": _label(hass, ent), "value": _celsius(val, unit)})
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
    token = entry.data.get("token", "")
    target = entry.data.get(CONF_TARGET, TARGET_HOMESTATS)
    # Uptime counts from the first setup since HA started, not from reloads.
    started = hass.data.setdefault(DOMAIN, {}).setdefault("started", time.time())
    warned: set[str] = set()

    async def _report(_now=None) -> None:
        payload = build_payload(hass, entry, started, await _source_ip(hass))
        try:
            await push_target(
                async_get_clientsession(hass), target, base_url, token, payload
            )
            warned.clear()
        except Unauthorized as err:
            if "auth" not in warned:
                warned.add("auth")
                _LOGGER.error("HomeStats push to %s rejected (check the token): %s", target, err)
        except (Unreachable, ApiError) as err:
            if "conn" not in warned:
                warned.add("conn")
                _LOGGER.warning("HomeStats push to %s failed: %s", target, str(err) or type(err).__name__)

    interval = entry.options.get(
        CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    entry.async_on_unload(
        async_track_time_interval(
            hass, _report, timedelta(seconds=int(interval)), name=DOMAIN
        )
    )
    entry.async_create_background_task(hass, _report(), f"{DOMAIN} first report")
