"""Setup and options flows, driven the way the Home Assistant UI drives them."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homestats.const import (
    CONF_CPU_ENTITY,
    CONF_DISK_ENTITIES,
    CONF_EXTRA_ENTITIES,
    CONF_MEM_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_TARGET,
    CONF_TEMPERATURE_ENTITIES,
    DOMAIN,
)
from custom_components.homestats.pusher import build_payload

LISTS = {CONF_TEMPERATURE_ENTITIES: [], CONF_DISK_ENTITIES: [], CONF_EXTRA_ENTITIES: []}


@pytest.fixture(autouse=True)
def push():
    with (
        patch("custom_components.homestats.config_flow.push_target", AsyncMock()),
        patch("custom_components.homestats.pusher.push_target", AsyncMock()) as mock,
    ):
        yield mock


def add_sensors(hass):
    hass.states.async_set("sensor.system_monitor_processor_use", "12", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.system_monitor_memory_usage", "48", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.power", "230", {"unit_of_measurement": "W"})


def suggested(result, key):
    marker = next(k for k in result["data_schema"].schema if k == key)
    return (marker.description or {}).get("suggested_value")


async def start_setup(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_TARGET: "webhook", "url": "http://example.test/hook"}
    )
    assert result["step_id"] == "report"
    return result


async def add_entry(hass):
    add_sensors(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_TARGET: "webhook",
            "url": "http://example.test/hook",
            "token": "",
            CONF_SCAN_INTERVAL: 30,
            CONF_CPU_ENTITY: "sensor.system_monitor_processor_use",
            CONF_MEM_ENTITY: "sensor.system_monitor_memory_usage",
            **LISTS,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_with_only_extra_sensors(hass):
    """No System Monitor: CPU and memory stay empty."""
    hass.states.async_set("sensor.power", "230", {"unit_of_measurement": "W"})
    form = await start_setup(hass)
    assert suggested(form, CONF_CPU_ENTITY) is None
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_EXTRA_ENTITIES: ["sensor.power"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CPU_ENTITY] == ""
    assert result["data"][CONF_MEM_ENTITY] == ""
    assert result["data"][CONF_EXTRA_ENTITIES] == ["sensor.power"]


async def test_setup_suggested_sensor_can_be_cleared(hass):
    add_sensors(hass)
    form = await start_setup(hass)
    assert suggested(form, CONF_CPU_ENTITY) == "sensor.system_monitor_processor_use"
    assert suggested(form, CONF_MEM_ENTITY) == "sensor.system_monitor_memory_usage"
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_CPU_ENTITY: "sensor.system_monitor_processor_use"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CPU_ENTITY] == "sensor.system_monitor_processor_use"
    assert result["data"][CONF_MEM_ENTITY] == ""


async def test_setup_needs_a_sensor(hass):
    form = await start_setup(hass)
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_sensors"}


async def test_options_clear_sensor(hass):
    entry = await add_entry(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert suggested(form, CONF_MEM_ENTITY) == "sensor.system_monitor_memory_usage"
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_CPU_ENTITY: "sensor.system_monitor_processor_use"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_MEM_ENTITY] == ""
    payload = build_payload(hass, entry, 0)
    assert payload["cpu_pct"] == 12
    assert "mem_used_pct" not in payload
    # The cleared field stays empty when the form is opened again.
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert suggested(form, CONF_MEM_ENTITY) is None


async def test_options_save_with_empty_cpu_and_memory(hass):
    entry = await add_entry(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_EXTRA_ENTITIES: ["sensor.power"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_CPU_ENTITY] == ""
    assert entry.options[CONF_MEM_ENTITY] == ""


async def test_options_need_a_sensor(hass):
    entry = await add_entry(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_sensors"}
    # The cleared fields stay cleared, and picking one sensor then saves.
    assert suggested(result, CONF_CPU_ENTITY) is None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EXTRA_ENTITIES: ["sensor.power"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_reloads_once_without_warning(hass, push, caplog):
    entry = await add_entry(hass)
    push.reset_mock()
    form = await entry.start_reconfigure_flow(hass)
    assert form["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"],
        {CONF_TARGET: "webhook", "url": "http://example.test/new", "token": "abc"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data["url"] == "http://example.test/new"
    assert entry.data[CONF_CPU_ENTITY] == "sensor.system_monitor_processor_use"
    assert entry.title == "example.test (webhook)"
    # One reload, so one first report, sent to the new target.
    assert [call.args[2] for call in push.await_args_list] == ["http://example.test/new"]
    assert "update listener" not in caplog.text
