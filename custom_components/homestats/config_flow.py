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
    push_target,
)
from .const import (
    CONF_CPU_ENTITY,
    CONF_DISK_ENTITIES,
    CONF_EXTRA_ENTITIES,
    CONF_MEM_ENTITY,
    CONF_SCAN_INTERVAL,
    CONF_TARGET,
    CONF_TEMPERATURE_ENTITIES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .pusher import display_name

INTERVAL_SCHEMA = vol.All(vol.Coerce(int), vol.Range(min=5, max=3600))

SENSOR_KEYS = (
    CONF_CPU_ENTITY,
    CONF_MEM_ENTITY,
    CONF_TEMPERATURE_ENTITIES,
    CONF_DISK_ENTITIES,
    CONF_EXTRA_ENTITIES,
)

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


def _optional_sensor(key: str, current: str) -> vol.Optional:
    """Single-sensor field that may be left empty.

    A default is validated and put back when the field is cleared; a suggested
    value only prefills the form.
    """
    return vol.Optional(key, description={"suggested_value": current or None})


def _any_sensor(user_input: dict) -> bool:
    return any(user_input.get(key) for key in SENSOR_KEYS)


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
    # System Monitor describes the machine itself; add-ons (Matter Server,
    # etc.) expose their own cpu/memory % that must not win.
    sensors.sort(key=lambda s: "system_monitor" not in s.entity_id
                 and "system monitor" not in haystack(s))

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


def _unique_id(target: str, url: str) -> str:
    # HomeStats keeps its pre-1.4 id (host) so old entries match.
    if target == TARGET_HOMESTATS:
        return urlparse(url).netloc.lower()
    return f"{target}:{url.lower()}"


def _title(target: str, url: str) -> str:
    netloc = urlparse(url).netloc
    return netloc if target == TARGET_HOMESTATS else f"{netloc} ({target})"


class HomestatsFlowHandler(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _try_push(self, target: str, url: str, token: str) -> str | None:
        """Send one minimal test report to a push-only target."""
        payload = {
            "hostname": display_name(self.hass),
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
            if not url.startswith(("http://", "https://")):
                errors["url"] = "invalid_url"
            else:
                err = await self._try_push(target, url, token)
                if err:
                    errors["base"] = err
                else:
                    await self.async_set_unique_id(_unique_id(target, url))
                    self._abort_if_unique_id_configured()
                    self._user_data = {
                        CONF_TARGET: target,
                        "url": url,
                        "token": token,
                        CONF_SCAN_INTERVAL: int(
                            user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                        ),
                    }
                    return await self.async_step_report()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TARGET): TARGET_SELECTOR,
                    vol.Required("url"): str,
                    vol.Optional("token", default=""): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                    vol.Optional(
                        CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                    ): INTERVAL_SCHEMA,
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """Change target, URL or token of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            target = user_input.get(CONF_TARGET) or TARGET_HOMESTATS
            url = user_input["url"].strip().rstrip("/")
            token = (user_input.get("token") or "").strip()
            unique_id = _unique_id(target, url)
            if not url.startswith(("http://", "https://")):
                errors["url"] = "invalid_url"
            elif any(
                e.unique_id == unique_id and e.entry_id != entry.entry_id
                for e in self._async_current_entries()
            ):
                errors["base"] = "already_configured"
            else:
                err = await self._try_push(target, url, token)
                if err:
                    errors["base"] = err
                else:
                    # The update listener in __init__ does the reload.
                    self.hass.config_entries.async_update_entry(
                        entry,
                        unique_id=unique_id,
                        title=_title(target, url),
                        data={
                            **entry.data,
                            CONF_TARGET: target,
                            "url": url,
                            "token": token,
                        },
                    )
                    return self.async_abort(reason="reconfigure_successful")
        data = entry.data
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_TARGET, default=data.get(CONF_TARGET, TARGET_HOMESTATS)
                    ): TARGET_SELECTOR,
                    vol.Required("url", default=data.get("url", "")): str,
                    vol.Optional("token", default=data.get("token", "")): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_report(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """Pick the entities whose states are pushed."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not _any_sensor(user_input):
                errors["base"] = "no_sensors"
            if not errors:
                return self.async_create_entry(
                    title=_title(self._user_data[CONF_TARGET], self._user_data["url"]),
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
        # Re-show what the user picked (or cleared) after an error.
        guess = _guess_sensors(self.hass) if user_input is None else {
            CONF_CPU_ENTITY: user_input.get(CONF_CPU_ENTITY) or "",
            CONF_MEM_ENTITY: user_input.get(CONF_MEM_ENTITY) or "",
            CONF_TEMPERATURE_ENTITIES: user_input.get(CONF_TEMPERATURE_ENTITIES) or [],
            CONF_DISK_ENTITIES: user_input.get(CONF_DISK_ENTITIES) or [],
            CONF_EXTRA_ENTITIES: user_input.get(CONF_EXTRA_ENTITIES) or [],
        }
        return self.async_show_form(
            step_id="report",
            data_schema=vol.Schema(
                {
                    _optional_sensor(
                        CONF_CPU_ENTITY, guess[CONF_CPU_ENTITY]
                    ): SENSOR_SELECTOR,
                    _optional_sensor(
                        CONF_MEM_ENTITY, guess[CONF_MEM_ENTITY]
                    ): SENSOR_SELECTOR,
                    vol.Optional(
                        CONF_TEMPERATURE_ENTITIES,
                        default=guess[CONF_TEMPERATURE_ENTITIES],
                    ): _sensor_multi(),
                    vol.Optional(
                        CONF_DISK_ENTITIES, default=guess[CONF_DISK_ENTITIES]
                    ): _sensor_multi(),
                    vol.Optional(
                        CONF_EXTRA_ENTITIES, default=guess.get(CONF_EXTRA_ENTITIES, [])
                    ): _multi_any(),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> "HomestatsOptionsFlow":
        return HomestatsOptionsFlow()


class HomestatsOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        self._input: dict = {}
        if user_input is not None:
            # A cleared picker is missing from user_input. Store "" so the
            # sensor from entry.data doesn't come back.
            self._input = {CONF_CPU_ENTITY: "", CONF_MEM_ENTITY: "", **user_input}
            if _any_sensor(self._input):
                return self.async_create_entry(title="", data=self._input)
            errors["base"] = "no_sensors"
        return self.async_show_form(
            step_id="init", data_schema=self._schema(), errors=errors
        )

    def _cur(self, key: str, fallback):
        # Re-show what the user picked (or cleared) after an error.
        if key in self._input:
            return self._input[key]
        entry = self.config_entry
        return entry.options.get(key, entry.data.get(key, fallback))

    def _schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=self._cur(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): INTERVAL_SCHEMA,
                _optional_sensor(
                    CONF_CPU_ENTITY, self._cur(CONF_CPU_ENTITY, "")
                ): SENSOR_SELECTOR,
                _optional_sensor(
                    CONF_MEM_ENTITY, self._cur(CONF_MEM_ENTITY, "")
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
