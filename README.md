# HomeStats for Home Assistant

Custom integration that creates one sensor per HomeStats metric series by
polling the collector's generic metrics endpoint (`GET /api/v1/metrics`).

## Install (manual)

1. Copy `custom_components/homestats` into `<ha config>/custom_components/homestats`.
2. Restart Home Assistant.
3. Settings > Devices & Services > Add Integration > **HomeStats**.
4. Enter the collector URL (e.g. `http://192.168.0.2:8095`) and an API token
   (create one in the HomeStats app; tokens are stored server-side and never
   shown again — make a new one for Home Assistant).
5. Optionally set a metric name filter (e.g. `server` exports all
   `server.*` metrics) and the poll interval (default 30 s).

Every metric series (metric + entity, e.g. `container.cpu.usage` for each
container) becomes a sensor under one **HomeStats** device. Units and
gauge/counter kinds come from the collector's `metrics` table; counters get
`state_class: total` so HA can compute deltas.

If the token stops working the integration shows a reauth prompt instead of
silently failing.

## HACS

To offer this on HACS, `custom_components/` and `hacs.json` must sit at the
root of the repo (or of a dedicated integration repo — this folder is a
drop-in for that). Until then install manually as above.

## Tests

From this folder: `python -m pytest tests -q` (needs `pytest` and `aiohttp`).
The tests run the real HTTP client against a local fake collector: paging,
401/auth, error envelopes, unreachable host, unit/name mapping.
