"""build_payload tests, with just enough Home Assistant stubbed to import pusher.py."""
from __future__ import annotations

import importlib.util
import os
import sys
import time
import types

_PKG_DIR = os.path.join(os.path.dirname(__file__), "..", "custom_components", "homestats")


def _stub(name: str, **attrs) -> None:
    mod = sys.modules.get(name) or types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod


_stub("homeassistant")
_stub("homeassistant.config_entries", ConfigEntry=object)
_stub("homeassistant.const", __version__="2026.12.0")
_stub("homeassistant.core", HomeAssistant=object)
_stub("homeassistant.helpers")
_stub("homeassistant.helpers.aiohttp_client", async_get_clientsession=None)
_stub("homeassistant.helpers.event", async_track_time_interval=None)

# Load the package without its __init__ (which needs the HA registries).
_pkg = types.ModuleType("hs_pkg")
_pkg.__path__ = [_PKG_DIR]
sys.modules["hs_pkg"] = _pkg
_spec = importlib.util.spec_from_file_location("hs_pkg.pusher", os.path.join(_PKG_DIR, "pusher.py"))
pusher = importlib.util.module_from_spec(_spec)
sys.modules["hs_pkg.pusher"] = pusher
_spec.loader.exec_module(pusher)
const = sys.modules["hs_pkg.const"]


class State:
    def __init__(self, state, name, unit=""):
        self.state = str(state)
        self.attributes = {"friendly_name": name, "unit_of_measurement": unit}


class Hass:
    def __init__(self, states):
        self.states = types.SimpleNamespace(get=states.get)
        self.config = types.SimpleNamespace(location_name="Home")


def entry(**data):
    return types.SimpleNamespace(data=data, options={})


def test_cpu_mem_temps_with_fahrenheit_and_unavailable():
    hass = Hass({
        "sensor.cpu": State(12.5, "CPU"),
        "sensor.mem": State("unavailable", "Mem"),
        "sensor.t1": State(212, "Board", "°F"),
        "sensor.t2": State(41, "CPU temp", "°C"),
        "sensor.t3": State(300.15, "Probe", "K"),
    })
    p = pusher.build_payload(hass, entry(**{
        const.CONF_CPU_ENTITY: "sensor.cpu",
        const.CONF_MEM_ENTITY: "sensor.mem",
        const.CONF_TEMPERATURE_ENTITIES: ["sensor.t1", "sensor.t2", "sensor.t3"],
    }), time.time() - 30)
    assert p["hostname"] == "Home Assistant"
    assert p["cpu_pct"] == 12.5
    assert "mem_used_pct" not in p
    assert p["temps"] == [{"label": "Board", "value": 100.0}, {"label": "CPU temp", "value": 41.0},
                         {"label": "Probe", "value": 27.0}]
    assert 29 <= p["uptime_seconds"] <= 31


def test_disks_merge_by_mount_and_convert_units():
    hass = Hass({
        "sensor.u": State(1, "System Monitor Disk use /media/free", "GiB"),
        "sensor.f": State(3, "System Monitor Disk free /media/free", "GiB"),
        "sensor.p": State(40, "System Monitor Disk usage /", "%"),
    })
    p = pusher.build_payload(hass, entry(**{
        const.CONF_DISK_ENTITIES: ["sensor.u", "sensor.f", "sensor.p"],
    }), time.time())
    disks = {d["mount"]: d for d in p["disks"]}
    gib = 1024 ** 3
    assert disks["/media/free"] == {"mount": "/media/free", "used": gib, "free": 3 * gib, "used_pct": 25.0}
    assert disks["/"] == {"mount": "/", "used_pct": 40.0}


def test_extras_carry_unit_in_label():
    hass = Hass({"sensor.w": State(230, "Power", "W")})
    p = pusher.build_payload(hass, entry(**{const.CONF_EXTRA_ENTITIES: ["sensor.w"]}), time.time())
    assert p["extras"] == [{"label": "Power (W)", "value": 230.0}]


def test_ip_and_uptime_from_last_boot():
    boot = State("2026-11-06T01:07:35+00:00", "Last boot")
    boot.entity_id = "sensor.system_monitor_last_boot"
    boot.attributes["device_class"] = "timestamp"
    hass = Hass({})
    hass.states.async_all = lambda domain=None: [boot]
    payload = pusher.build_payload(hass, entry(), time.time(), "192.168.0.29")
    assert payload["ip"] == "192.168.0.29"
    expected = time.time() - 1793927255  # 2026-11-06T01:07:35Z
    assert abs(payload["uptime_seconds"] - expected) < 5


def test_last_boot_with_uptime_device_class():
    boot = State("2026-11-06T01:07:35+00:00", "System Monitor Uptime")
    boot.entity_id = "sensor.system_monitor_last_boot"
    boot.attributes["device_class"] = "uptime"
    hass = Hass({})
    hass.states.async_all = lambda domain=None: [boot]
    payload = pusher.build_payload(hass, entry(), time.time())
    assert payload["uptime_seconds"] > 86400


def test_no_last_boot_or_ip_falls_back():
    hass = Hass({})
    payload = pusher.build_payload(hass, entry(), time.time() - 100)
    assert "ip" not in payload
    assert 99 <= payload["uptime_seconds"] <= 101


def test_system_monitor_boot_wins_and_bad_states_are_skipped():
    def boot(eid, value):
        st = State(value, eid)
        st.entity_id = eid
        st.attributes["device_class"] = "timestamp"
        return st

    hass = Hass({})
    hass.states.async_all = lambda domain=None: [
        boot("sensor.esp_last_boot", "2026-12-16T00:00:00+00:00"),
        boot("sensor.system_monitor_last_boot", "unavailable"),
        boot("sensor.system_monitor_last_boot_2", "2026-11-06T01:07:35+00:00"),
    ]
    assert pusher._boot_time(hass) == 1793927255
