"""Config and options flow for the HomeStats integration."""
from __future__ import annotations

import re
from urllib.parse import urlparse

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import (
    TARGET_HOMESTATS,
    TARGETS,
    ApiError,
    Unauthorized,
    Unreachable,
    fetch_latest,
    push_report,
    push_target,
)
from .const import (
    CONF_CPU_ENTITY,
    CONF_DISK_ENTITIES,
    CONF_EXTRA_ENTITIES,
    CONF_MEM_ENTITY,
    CONF_NAME_FILTER,
    CONF_SCAN_INTERVAL,
    CONF_TARGET,
    CONF_TEMPERATURE_ENTITIES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

INTERVAL_SCHEMA = vol.All(vol.Coerce(int), vol.Range(min=5, max=3600))

SENSOR_SELECTOR = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))

ANY_SELECTOR = selector.EntitySelector(selector.EntitySelectorConfig())

TARGET_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=list(TARGETS),
        translation_key=CONF_TARGET,
        mode=selector.SelectSelectorMode.DROPDOWN,
    )
)


def _sensor_multi() -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(domain="sensor", multiple=True)
    )


def _multi_any() -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(multiple=True))


def _guess_sensors(hass) -> dict:
    """Best-guess System Monitor style entities to preselect.

    Matches on entity id *or* friendly name so it works across HA versions
    (System Monitor entities are `sensor.system_monitor_processor_use` in
    recent HA, plain `sensor.processor_use` in older ones).
    """

    def haystack(state) -> str:
        return (state.entity_id + " " + (state.attributes.get("friendly_name") or "")).lower()

    def pct(state) -> bool:
        return (state.attributes.get("unit_of_measurement") or "") == "%"

    def has(word: str, state) -> bool:
        # whole-word match so "temp" never matches "attempted"
        return word in re.split(r"[^a-z0-9]+", haystack(state))

    # Our own pulled metrics describe remote machines, never HA's own box.
    sensors = [
        s
        for s in hass.states.async_all(["sensor"])
        if not s.entity_id.startswith(f"sensor.{DOMAIN}_")
    ]

    # System Monitor has %-unit pressure sensors (cpu_pressure_some_avg10,
    # memory_pressure_*) and free-percent sensors that must not win over the
    # real usage sensors, whatever order states were registered in.
    def usable(state) -> bool:
        return pct(state) and not any(
            has(w, state) for w in ("pressure", "load", "free", "empty")
        )

    def first(*words: str) -> str:
        return next(
            (s.entity_id for s in sensors if usable(s) and any(has(w, s) for w in words)),
            "",
        )

    cpu = first("cpu", "processor")
    mem = first("mem", "memory", "ram")
    # Disk pickers take % usage plus used/free data-size sensors.
    data_units = {"B", "KiB", "MiB", "GiB", "TiB", "kB", "MB", "GB", "TB"}
    disks = [
        s.entity_id
        for s in sensors
        if has("disk", s)
        and not any(has(w, s) for w in ("pressure", "load"))
        and (pct(s) or (s.attributes.get("unit_of_measurement") or "") in data_units)
    ]
    temps = [
        s.entity_id
        for s in sensors
        if s.attributes.get("device_class") == "temperature"
        or has("temp", s)
        or has("temperature", s)
    ]
    return {
        CONF_CPU_ENTITY: cpu,
        CONF_MEM_ENTITY: mem,
        CONF_DISK_ENTITIES: disks,
        CONF_TEMPERATURE_ENTITIES: temps,
    }


class HomestatsFlowHandler(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _try_connect(self, url: str, token: str, name_filter: str) -> str | None:
        try:
            await fetch_latest(
                async_get_clientsession(self.hass), url, token, name_filter, page_size=1
            )
        except Unauthorized:
            return "invalid_auth"
        except (Unreachable, ApiError):
            return "cannot_connect"
        return None

    async def _try_push(self, target: str, url: str, token: str) -> str | None:
        """Send one minimal test report to a push-only target."""
        payload = {
            "hostname": self.hass.config.location_name or "home-assistant",
            "uptime_seconds": 0,
        }
        try:
            await push_target(
                async_get_clientsession(self.hass), target, url, token, payload
            )
        except Unauthorized:
            return "invalid_auth"
        except (Unreachable, ApiError):
            return "cannot_connect"
        return None

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            target = user_input.get(CONF_TARGET) or TARGET_HOMESTATS
            url = user_input["url"].strip().rstrip("/")
            token = (user_input.get("token") or "").strip()
            name_filter = user_input.get(CONF_NAME_FILTER, "").strip()
            if not url.startswith(("http://", "https://")):
                errors["url"] = "invalid_url"
            else:
                if target == TARGET_HOMESTATS:
                    err = await self._try_connect(url, token, name_filter)
                else:
                    err = await self._try_push(target, url, token)
                if err:
                    errors["base"] = err
                else:
                    # HomeStats keeps its pre-1.4 id (host) so old entries match.
                    unique_id = (
                        urlparse(url).netloc.lower()
                        if target == TARGET_HOMESTATS
                        else f"{target}:{url.lower()}"
                    )
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                    self._user_data = {
                        CONF_TARGET: target,
                        "url": url,
                        "token": token,
                        CONF_NAME_FILTER: name_filter,
                        CONF_SCAN_INTERVAL: int(
                            user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                        ),
                    }
                    return await self.async_step_report()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TARGET, default=TARGET_HOMESTATS): TARGET_SELECTOR,
                    vol.Required("url"): str,
                    vol.Optional("token", default=""): str,
                    vol.Optional(CONF_NAME_FILTER, default=""): str,
                    vol.Optional(
                        CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                    ): INTERVAL_SCHEMA,
                }
            ),
            errors=errors,
        )

    async def async_step_report(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """Optional: report Home Assistant's own hardware to the collector."""
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = [
                user_input.get(CONF_CPU_ENTITY),
                user_input.get(CONF_MEM_ENTITY),
                *(user_input.get(CONF_TEMPERATURE_ENTITIES) or []),
                *(user_input.get(CONF_DISK_ENTITIES) or []),
                *(user_input.get(CONF_EXTRA_ENTITIES) or []),
            ]
            homestats = self._user_data[CONF_TARGET] == TARGET_HOMESTATS
            if not homestats and not any(chosen):
                # Push-only targets have nothing to do without sensors.
                errors["base"] = "no_sensors"
            elif homestats and any(chosen):
                try:
                    await push_report(
                        async_get_clientsession(self.hass),
                        self._user_data["url"],
                        self._user_data["token"],
                        {"hostname": "home-assistant", "uptime_seconds": 0},
                    )
                except Unauthorized:
                    errors["base"] = "token_not_agent"
                except (Unreachable, ApiError):
                    errors["base"] = "token_not_agent"
            if not errors:
                netloc = urlparse(self._user_data["url"]).netloc
                return self.async_create_entry(
                    title=netloc if homestats else f"{netloc} ({self._user_data[CONF_TARGET]})",
                    data={
                        **self._user_data,
                        CONF_CPU_ENTITY: user_input.get(CONF_CPU_ENTITY) or "",
                        CONF_MEM_ENTITY: user_input.get(CONF_MEM_ENTITY) or "",
                        CONF_TEMPERATURE_ENTITIES: user_input.get(
                            CONF_TEMPERATURE_ENTITIES
                        )
                        or [],
                        CONF_DISK_ENTITIES: user_input.get(CONF_DISK_ENTITIES) or [],
                        CONF_EXTRA_ENTITIES: user_input.get(CONF_EXTRA_ENTITIES) or [],
                    },
                )
        guess = _guess_sensors(self.hass)
        return self.async_show_form(
            step_id="report",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_CPU_ENTITY, default=guess[CONF_CPU_ENTITY] or None
                    ): SENSOR_SELECTOR,
                    vol.Optional(
                        CONF_MEM_ENTITY, default=guess[CONF_MEM_ENTITY] or None
                    ): SENSOR_SELECTOR,
                    vol.Optional(
                        CONF_TEMPERATURE_ENTITIES,
                        default=guess[CONF_TEMPERATURE_ENTITIES],
                    ): _sensor_multi(),
                    vol.Optional(
                        CONF_DISK_ENTITIES, default=guess[CONF_DISK_ENTITIES]
                    ): _sensor_multi(),
                    vol.Optional(CONF_EXTRA_ENTITIES, default=[]): _multi_any(),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict) -> FlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict | None = None
    ) -> FlowResult:
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        errors: dict[str, str] = {}
        if user_input is not None:
            token = (user_input.get("token") or "").strip()
            err = await self._try_connect(
                entry.data["url"], token, entry.data.get(CONF_NAME_FILTER, "")
            )
            if err:
                errors["base"] = err
            else:
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, "token": token}
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Optional("token", default=""): str}),
            description_placeholders={"url": entry.data["url"]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> "HomestatsOptionsFlow":
        return HomestatsOptionsFlow(config_entry)


class HomestatsOptionsFlow(OptionsFlow):
    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(
        self, user_input: dict | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(step_id="init", data_schema=self._schema())

    def _cur(self, key: str, fallback):
        return self._entry.options.get(key, self._entry.data.get(key, fallback))

    def _schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Optional(
                    CONF_NAME_FILTER, default=self._cur(CONF_NAME_FILTER, "")
                ): str,
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=self._cur(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): INTERVAL_SCHEMA,
                vol.Optional(
                    CONF_CPU_ENTITY, default=self._cur(CONF_CPU_ENTITY, "") or None
                ): SENSOR_SELECTOR,
                vol.Optional(
                    CONF_MEM_ENTITY, default=self._cur(CONF_MEM_ENTITY, "") or None
                ): SENSOR_SELECTOR,
                vol.Optional(
                    CONF_TEMPERATURE_ENTITIES,
                    default=self._cur(CONF_TEMPERATURE_ENTITIES, []),
                ): _sensor_multi(),
                vol.Optional(
                    CONF_DISK_ENTITIES,
                    default=self._cur(CONF_DISK_ENTITIES, []),
                ): _sensor_multi(),
                vol.Optional(
                    CONF_EXTRA_ENTITIES,
                    default=self._cur(CONF_EXTRA_ENTITIES, []),
                ): _multi_any(),
            }
        )
