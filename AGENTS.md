# AGENTS.md: homestats-ha (Home Assistant custom integration)

Public custom integration, installed through the built-in Marketplace (HA 2026.11+, replaces HACS) or HACS on older HA (GitHub `snw-dev/homestats-ha`). Home Assistant pushes its own hardware stats
(CPU, memory, disks, temps, extra sensors) to a chosen **target**: the HomeStats Go collector
(`C:\claude\android\HomeStats\collector`), a Prometheus Pushgateway, InfluxDB or a JSON webhook.
**Push only: never pull collector data back into HA as sensors** (1.4 did, and flooded the owner's HA
with hundreds of collector sensors; 1.5 removed it and deletes those leftovers on setup). The owner uses it with their own
collector and token; the public release must work for other people's endpoints, with **no token**
and no hard-coded home URLs/IPs.

## Layout
- `custom_components/homestats/client.py`: HA-free wire code (push_target, Prometheus/Influx
  formatters). Keep it free of HA imports so tests can load it standalone.
- `config_flow.py` (target, URL, optional token, then sensor picker), `pusher.py` (builds the report),
  `strings.json` = `translations/en.json` (keep identical).
- `brand/icon.png` (256) + `icon@2x.png` (512): integration icon, drawn from the HomeStats app launcher art (HA 2026.3+ reads local brand images).
- Entries made before 1.4 have no `target` key, which means HomeStats. Don't break that.

## Test
- `python -m pytest -q tests` (needs `aiohttp`, `pytest`; runs locally, no HA install needed).
- `tests/test_pusher.py` tests `build_payload` with stubbed `homeassistant` modules.
- The config flow and HA glue aren't unit tested (no HA locally): check them by installing on a real HA.
- Minimum HA is 2024.12 (`hacs.json`): the options flow uses the built-in `self.config_entry`.

## Release
- Bump `version` in `manifest.json`; the Marketplace/HACS only offer GitHub **releases** (tag `vX.Y.Z`), so users get nothing until one is published (ask the owner first).
- `manifest.json` keys must be `domain`, `name`, then alphabetical (hassfest fails otherwise).
- `.github/workflows/validate.yml` (HACS action + hassfest) runs manually or on `v*` tags only.
- Default-list submission: hacs/default PR #16534 (opened 2026-12-16, all checks green). New-repo PR titles must be `Adds new integration [owner/repo]` or the bot doesn't label it and checks are skipped. Never request reviewers there.

## Git workflow
Branch -> commit (short plain message, no AI attribution) -> push -> `gh pr create --reviewer snw-dev`
(drop the reviewer if it fails) -> comment `Seen` -> `gh pr merge --squash --delete-branch` -> `git checkout main; git pull`.
Identity `Snw Labs <20507410+snw-dev@users.noreply.github.com>`. Never add push/PR/schedule Actions triggers.
Keep replies short; the owner is quota-limited.

## Gotchas
- The HomeStats collector names the agent after the token, so a new token makes a new agent in HomeStats.
- HA 2026.11+ has a built-in **Marketplace** (Settings → Marketplace) that replaces HACS; docs must lead with it, HACS only for older HA.
- New Python code needs a full HA restart; "Quick reload" only reloads YAML.
- It is a general tool for anyone (Prometheus/InfluxDB/webhook first); the HomeStats app is one of the targets. README and setup strings must say so and stay in sync.
