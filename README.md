# HomeStats Custom Component

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge)](https://github.com/hacs/integration)
![GitHub Release](https://img.shields.io/github/v/release/snw-dev/homestats-ha?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

This Home Assistant custom component sends Home Assistant's own hardware
stats (CPU, memory, disks, temperatures and any other numeric sensors you
pick) to a target of your choice on a fixed interval:

| Target | What it is for |
|---|---|
| **HomeStats collector** | the [HomeStats](https://github.com/snw-dev/HomeStats) app. Home Assistant shows up as a live agent, and the collector's own metrics come back as sensors |
| **Prometheus Pushgateway** | Prometheus scrapes the Pushgateway; graph it in Grafana |
| **InfluxDB** | line protocol straight into InfluxDB (v1 or v2); graph it in Grafana |
| **Webhook (JSON)** | any endpoint that accepts a JSON POST (Node-RED, n8n, your own API) |

The token is optional for every target. Leave it blank if the target needs
no authentication.

## Setup

Do these steps in order.

### Step 1: Add System Monitor (gives Home Assistant its own CPU, memory, disk and temperature sensors)

1. In Home Assistant go to **Settings → Devices & Services → Add Integration**, search for **System Monitor** and add it.
2. Open **System Monitor → Configure** and add: **Processor**, **Memory**, **File System Disk Point** (mount `/`) and **Temperature**.
3. System Monitor's sensors are **disabled by default**. Open each one below and turn on **Enabled** (Settings → Devices & Services → Entities, search "system monitor"):

| Enable (entity) | Why |
|---|---|
| **Processor use** (`sensor.system_monitor_processor_use`) | CPU % |
| **Memory usage** (`sensor.system_monitor_memory_usage`) | RAM % — *not* "Memory use", that's MB |
| **Disk usage /** (`sensor.system_monitor_disk_usage`) | disk used % |
| **Disk use /** and **Disk free /** (optional) | used/free bytes, converted from the sensor's unit |
| **Processor temperature** (`sensor.system_monitor_processor_temperature`) | CPU temp |

(Older HA versions name these without the `system_monitor_` prefix.)

(Older Home Assistant versions name these without the `system_monitor_` prefix.)

You can skip the rest of System Monitor's sensors (load, pressure, swap,
network); HomeStats doesn't use them. Sensors left disabled don't show up
in the HomeStats pickers.

### Step 2: Install HomeStats with HACS

You need [HACS](https://hacs.xyz/) installed first.

1. Open **HACS → ⋮ (top right) → Custom repositories**.
2. Paste `https://github.com/snw-dev/homestats-ha`, set the type to **Integration**, and click **Add**.
3. Search HACS for **HomeStats**, open it and click **Download**.

Or open this link, which jumps straight to it in your Home Assistant:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=snw-dev&repository=homestats-ha&category=integration)

**Without HACS:** download the [latest release](https://github.com/snw-dev/homestats-ha/releases/latest)
(or the repo as a zip) and copy `custom_components/homestats` into your
Home Assistant's `/config/custom_components/` folder.

### Step 3: Restart Home Assistant

Go to **Settings → System → ⋮ → Restart Home Assistant**. Home Assistant
only finds HomeStats after a restart; the "add integration" link in step 4
says *not found* until you've done this.

### Step 4: Add the HomeStats integration

Go to **Settings → Devices & Services → Add Integration** and search for
**HomeStats**, or use this link:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homestats)

1. Pick a **target** (see below), enter its **URL** and, if it needs one, a **token**.
2. Click Submit. HomeStats sends a test report, so a wrong URL or token shows up straight away.

### Step 5: Pick the sensors to send

The System Monitor sensors from step 1 are preselected. Check them, add
anything else you want under **Extra sensors**, and click Submit. Done.

To change sensors, the interval or the metric filter later, open the
integration and click **Configure**.

## Target URLs and data formats

**HomeStats collector**: the base URL, e.g. `http://192.168.1.10:8095`.
Reports go to `POST /api/v1/agent/report`, and metrics are pulled from
`GET /api/v1/metrics`. If the collector uses auth, the token is sent as
`Authorization: Bearer <token>`.

**Prometheus Pushgateway**: the base URL, e.g. `http://pushgateway:9091`.
Each report replaces the group `job="homestats", instance="<HA location name>"`
(`PUT /metrics/job/homestats/instance/<name>`). Metrics are gauges:
`homestats_cpu_pct`, `homestats_mem_used_pct`, `homestats_uptime_seconds`,
`homestats_disk_used_pct{mount}`, `homestats_disk_used_bytes{mount}`,
`homestats_disk_free_bytes{mount}`, `homestats_temp_celsius{label}` and
`homestats_extra{label}`. Add the Pushgateway to Prometheus with
`honor_labels: true`:

```yaml
scrape_configs:
  - job_name: pushgateway
    honor_labels: true
    static_configs:
      - targets: ['pushgateway:9091']
```

**InfluxDB**: the full write URL, including database or bucket:
- v2: `http://influx:8086/api/v2/write?org=home&bucket=homestats` with an API token
- v1: `http://influx:8086/write?db=homestats` (token optional; 1.8+ accepts `user:password` as the token)

The token is sent as `Authorization: Token <token>`. Points use the same
names as above as measurements, with a `host` tag (plus `mount` or `label`)
and a single `value` field. InfluxDB adds the timestamp.

**Webhook**: any URL. The JSON body is the report itself:

```json
{"hostname": "Home", "os": "Home Assistant 2026.12.0", "arch": "x86_64",
 "agent_version": "homestats-ha", "uptime_seconds": 3600, "cpu_pct": 12.5,
 "mem_used_pct": 48.0,
 "disks": [{"mount": "/", "used_pct": 40.1, "used": 12345, "free": 67890}],
 "temps": [{"label": "Processor temperature", "value": 44.0}],
 "extras": [{"label": "Power (W)", "value": 230.0}]}
```

If you set a token, it is sent as `Authorization: Bearer <token>`.

To change the metric name filter (e.g. `server` to export only `server.*`
metrics) or the poll interval, open the integration and click `Configure`.
Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

## Choosing sensors

For the HomeStats collector the sensor step is optional (leave it empty to
only pull metrics). For the other targets, pick at least one sensor. If the
collector uses tokens, the token needs agent scope to accept reports:

```
homestats token create -name homeassistant -scope read,agent
```

In setup (or `Configure`), pick the sensors to report: a CPU percent sensor,
a memory-used-percent sensor, any number of temperature sensors and
disk-used-percent sensors, plus any other numeric entities under Extra
sensors (forwarded as `agent.custom` with the unit kept in the label). Each
report is sent to the collector on the same poll interval; unselected
sensors are simply left out. Pick no sensors and pushing stays off.

If the HomeStats collector rejects the token, the integration shows a
reauth prompt instead of failing silently; enter a new token there. For other
targets, a rejected push is logged once as an error.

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

1. Reports (and HomeStats polling) run at the configured interval (default 30 seconds, minimum 5).
2. HomeStats target only: every collector metric series (metric name + entity) becomes a sensor under a single **HomeStats** device; new series appear automatically.
3. Add the integration more than once to send to several targets.
4. All feature requests, issues and questions are welcome via the project repository on GitHub.

## Release Notes

See the project's [Releases](https://github.com/snw-dev/homestats-ha/releases) page on GitHub for release notes of each version.
