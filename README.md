# HomeStats Custom Component

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/hacs/integration)
![GitHub Release](https://img.shields.io/github/v/release/snw-dev/homestats-ha?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

This Home Assistant custom component shows the metrics collected by the
[HomeStats](https://github.com/snw-dev/HomeStats) collector as sensors. It
polls the collector's generic metrics endpoint (`GET /api/v1/metrics`) and
creates one sensor per metric series — for example server CPU and memory,
disk usage per mount, temperatures, and one sensor per container. Units and
gauge/counter behaviour come from the collector's metric definitions.

**NOTE:** Home Assistant must be able to reach your HomeStats collector
(LAN only by default), and you need an API token created in the HomeStats
app. Tokens are never shown again after creation, so make a new one for
Home Assistant.

## Installation

This component can be installed via the Home Assistant Marketplace, or manually.

### Marketplace

If you are running Home Assistant version 2026.11 or newer, use the [Marketplace](https://www.home-assistant.io/integrations/marketplace/) in Home Assistant's "Settings" to search for 'homestats' and install it.

If your Home Assistant is older than version 2026.11, you can install the component via the Marketplace's predecessor, [HACS](https://hacs.xyz/) (Home Assistant Community Store). If you do not have HACS installed, it will be necessary to install it first.

### Manual Installation
Download the [latest stable release](https://github.com/snw-dev/homestats-ha/releases/latest) in either 'zip' or 'tar.gz' format, extract the archive, and copy the files in a new 'custom_components/homestats' directory in your Home Assistant installation.

## Configuration
After installation (which puts the files in place), the integration needs to be added to your Home Assistant instance to make it active, and then configured for your needs.

### Assisted
This link will open your Home Assistant instance (if you are on the same network) and begin the process of setting up the HomeStats integration.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homestats)

### Manual
After you have installed the custom component (see above):

1. Goto the `Configuration` -> `Integrations` page.
2. On the bottom right of the page, click on the `+ Add Integration` sign to add an integration.
3. Search for `HomeStats`. (If you don't see it, try refreshing your browser page to reload the cache.)
4. Enter the collector URL (for example `http://192.168.0.2:8095`) and your API token, then submit.

To change the metric name filter (e.g. `server` to export only `server.*`
metrics) or the poll interval, open the integration and click `Configure`.
Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

### Reporting Home Assistant's hardware back to HomeStats

Setup has an optional second step: Home Assistant can post its own hardware
stats to the collector, so the machine running Home Assistant appears as a
live agent in the HomeStats app (this also acts as an alive ping). Nothing
extra to log in — it uses the same API token. To allow it, create the token
with the agent scope on the collector machine:

```
homestats token create -name homeassistant -scope read,agent
```

The preselected sensors normally come from the built-in **System Monitor**
integration (Settings -> Devices & Services -> Add Integration ->
System Monitor). Add these types in its Configure dialog: Processor,
Memory, File System Disk Point (mount `/`) and Temperature. Its entities
are **disabled by default** — enable exactly the percent-based ones:

| Enable (entity) | Why |
|---|---|
| **Processor use** (`sensor.system_monitor_processor_use`) | CPU % |
| **Memory usage** (`sensor.system_monitor_memory_usage`) | RAM % — *not* "Memory use", that's MB |
| **Disk usage /** (`sensor.system_monitor_disk_usage`) | disk used % |
| **Disk use /** and **Disk free /** (optional) | used/free bytes, converted from the sensor's unit |
| **Processor temperature** (`sensor.system_monitor_processor_temperature`) | CPU temp |

(Older HA versions name these without the `system_monitor_` prefix.)

Left disabled, they will not appear in the pickers and nothing gets
reported. Ignore System Monitor's other entities (load, pressure, swap,
IPv4, network, packets) — HomeStats does not use them.

In setup (or `Configure`), pick the sensors to report: a CPU percent sensor,
a memory-used-percent sensor, any number of temperature sensors and
disk-used-percent sensors, plus any other numeric entities under Extra
sensors (forwarded as `agent.custom` with the unit kept in the label). Each
report is sent to the collector on the same poll interval; unselected
sensors are simply left out. Pick no sensors and pushing stays off.

If the collector rejects the token, the integration shows a reauth prompt
instead of failing silently; enter a new token there.

## Troubleshooting

Please set your logging for the custom_component to debug:

```yaml
logger:
  default: warn
  logs:
    custom_components.homestats: debug
```

Reload Home Assistant.

Go to Settings → System → Logs, select the 'Home Assistant Core' log provider, and either open 'Filters' and select the 'HomeStats' integration or enter 'custom_components.homestats' (without the quotes) in the search box to check the logs for messages from the custom component.

## Notes

1. The integration polls the collector at the configured interval (default 30 seconds, minimum 5).
2. Every metric series (metric name + entity) becomes a sensor under a single **HomeStats** device; new series appear automatically.
3. All feature requests, issues and questions are welcome via the project repository on GitHub.

## Release Notes

See the project's [Releases](https://github.com/snw-dev/homestats-ha/releases) page on GitHub for release notes of each version.
