# HomeStats Custom Component

![Marketplace](https://img.shields.io/badge/Marketplace-Custom_repository-orange.svg?style=for-the-badge)
![GitHub Release](https://img.shields.io/github/v/release/snw-dev/homestats-ha?style=for-the-badge)
![Maintenance](https://img.shields.io/maintenance/yes/2026?style=for-the-badge)

Send Home Assistant's own hardware stats (CPU, memory, disks, temperatures
and any other numeric sensors you pick) to the monitoring system you
already use, on a fixed interval. It works with standard tools; you don't
need the HomeStats app.

| Target | Use it with |
|---|---|
| **Prometheus Pushgateway** | Prometheus, then graph in Grafana |
| **InfluxDB** (v1 or v2) | InfluxDB, then graph in Grafana or Chronograf |
| **Webhook (JSON)** | anything that accepts a JSON POST: Node-RED, n8n, Home Assistant on another machine, your own API |
| **HomeStats app** | the [HomeStats](https://snw.com.au/apps#homestats) collector; Home Assistant shows up as a live agent |

It only sends data. It doesn't create any sensors in Home Assistant.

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

(Older Home Assistant versions name these without the `system_monitor_` prefix.)

You can skip the rest of System Monitor's sensors (load, pressure, swap,
network); HomeStats doesn't use them. Sensors left disabled don't show up
in the HomeStats pickers.

### Step 2: Install HomeStats from the Marketplace

**Home Assistant 2026.11 or newer** (built-in Marketplace):

1. Go to **Settings → Marketplace**.
2. Click **⋮ (top right) → Custom repositories**.
3. Paste `https://github.com/snw-dev/homestats-ha`, set the type to **Integration**, and click **Add**.
4. Search the Marketplace for **HomeStats**, open it and click **Install**.

**Older Home Assistant:** do the same steps in [HACS](https://hacs.xyz/),
the Marketplace's predecessor (install HACS first if you don't have it).
HACS calls the last step **Download**.

**Manual:** download the [latest release](https://github.com/snw-dev/homestats-ha/releases/latest)
(or the repo as a zip) and copy `custom_components/homestats` into your
Home Assistant's `/config/custom_components/` folder.

**Updating:** open HomeStats in the Marketplace (or HACS), check for
updates, install, then do a full restart. A quick reload doesn't load new code.

### Step 3: Restart Home Assistant

Go to **Settings → System → ⋮ → Restart Home Assistant** and pick the full
restart, not "Quick reload". Home Assistant only finds HomeStats after a
full restart; the "add integration" link in step 4
says *not found* until you've done this.

### Step 4: Add the HomeStats integration

Go to **Settings → Devices & Services → Add Integration** and search for
**HomeStats**, or use this link:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homestats)

1. Pick a **target**: Prometheus Pushgateway, InfluxDB, Webhook or the HomeStats app (see below), enter its **URL** and, if it needs one, a **token**.
2. Click Submit. HomeStats sends a test report, so a wrong URL or token shows up straight away.

### Step 5: Pick the sensors to send

The System Monitor sensors from step 1 are preselected. Check them, add
anything else you want under **Extra sensors**, and click Submit. Done.

To change the sensors or the interval later, open the integration and click **Configure**.
To change the target, URL or token, use **⋮ → Reconfigure** on the entry.

## Target URLs and data formats

**Prometheus Pushgateway**: the base URL, e.g. `http://pushgateway:9091`.
Each report replaces the group `job="homestats", instance="Home Assistant"` (plus your location name if you set one)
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
{"hostname": "Home Assistant", "os": "Home Assistant 2026.12.0", "arch": "x86_64",
 "agent_version": "homestats-ha", "ip": "192.168.1.20", "uptime_seconds": 3600, "cpu_pct": 12.5,
 "mem_used_pct": 48.0,
 "disks": [{"mount": "/", "used_pct": 40.1, "used": 12345, "free": 67890}],
 "temps": [{"label": "Processor temperature", "value": 44.0}],
 "extras": [{"label": "Power (W)", "value": 230.0}]}
```

`ip` is Home Assistant's LAN address (left out if unknown). `uptime_seconds`
is the machine's uptime from System Monitor's **Last boot** sensor when it's
enabled, otherwise the time since Home Assistant started.

If you set a token, it is sent as `Authorization: Bearer <token>`.

To change the sensors or the push interval, open the integration and click
`Configure`; to change the target, URL or token, use `Reconfigure`.
Saved options are used as defaults, falling back to the original
configuration for settings that have not been changed.

**HomeStats app (collector)**: the base URL, e.g. `http://192.168.1.10:8095`.
Reports go to `POST /api/v1/agent/report`. If the collector uses auth, the token is sent as
`Authorization: Bearer <token>`.

## Choosing sensors

Pick at least one sensor: a CPU % sensor, a memory-used % sensor, any
temperature and disk sensors (usage %, used, free), plus any other numeric
entities under **Extra sensors**. Each report holds the current values;
unavailable sensors are left out.

A rejected or failed push is logged once (see Troubleshooting).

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

1. Reports are sent at the configured interval (default 30 seconds, minimum 5).
2. Upgrading from a version before 1.5 deletes the sensors those versions pulled from the collector.
3. Add the integration more than once to send to several targets.
4. All feature requests, issues and questions are welcome via the project repository on GitHub.

## Release Notes

See the project's [Releases](https://github.com/snw-dev/homestats-ha/releases) page on GitHub for release notes of each version.
