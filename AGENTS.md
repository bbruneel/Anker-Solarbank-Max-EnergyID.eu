# AGENTS.md

Guidance for coding agents working in this repository.

## What this project is

A small Python app that:

1. Reads an **Anker SOLIX Solarbank Max AC** over **local Modbus TCP** (default `192.168.50.100:502`).
2. Maps those registers to EnergyID predefined webhook keys.
3. Queues the payload in SQLite and POSTs pending readings to EnergyID as one JSON object or batch array.

It is intentionally **not** a Home Assistant integration. The sibling project is [APsystems-EZ1-energyid.eu](https://github.com/bbruneel/APsystems-EZ1-energyid.eu) — follow the same layout, logging, token cache, deploy scripts, and CI style.

## Co-installation defaults (avoid clashes)

Both repos historically shared generic paths (`/var/lib/energyid-monitor`, `/var/log/energyid/energyid.log`) and a generic CLI/tarball name (`energyid-monitor`). **This project uses Solarbank-specific defaults** so it can run beside the APsystems monitor on one machine:

- CLI command: `energyid-solarbank-monitor`
- Release tarball: `energyid-solarbank-monitor-v*.tar.gz` (extracts to `energyid-solarbank-monitor/`)

- Install dir: `/var/lib/energyid-solarbank-monitor`
- Log file: `/var/log/energyid-solarbank/energyid-solarbank.log`
- systemd: `energyid-solarbank.service` / `energyid-solarbank.timer`

When adding new file paths, cron jobs, or systemd units, **keep the `solarbank` suffix** (or another device-specific name). Never reuse the sibling’s generic `energyid` paths. See `DEPLOYMENT.md` for the full comparison table.

## Do not add

- Home Assistant as a dependency
- Anker cloud / app-login APIs
- Write/control commands unless the user explicitly asks (this app is read + report)
- Secrets, `.env`, serial numbers, or live tokens in git

## Architecture

```
scripts/test_battery.py          live Modbus probe (no EnergyID)
src/energyid_monitor/
  __main__.py                    python -m energyid_monitor
  battery.py                     env + YAML + snapshot + EnergyID payload mapping
  modbus_client.py               pymodbus 3.x async TCP client + decode helpers
  energyid.py                    /hello, token cache, queue flush, webhook POST
  token_store.py                 SQLite token cache
  reading_store.py               SQLite reading queue + sync_state
  logging_config.py              loguru setup, token masking
  devices/solarbank_max_ac.yaml  register map (from official HA integration)
dbscripts/                       SQLite migrations (tokens + readings queue)
```

Cron/systemd runs `python -m energyid_monitor` as a **one-shot** every few minutes. Do not turn it into a long-running daemon unless asked.

## Modbus facts (verified live)

- Protocol: Modbus TCP, port **502**, `device_id=1`
- Input registers (FC 04) for sensors; holding registers (FC 03) for RW fields
- Values are **big-endian**; INT32/UINT32 use two registers; STRING is UTF-8 packed two bytes per register
- Energy registers use `gain: 10` (raw `61` → `6.1 kWh`)
- Signed battery/grid power: negative = charge / export (then split into two positive sensors)
- PV power = PCS PV (10002) + third-party PV (10004)
- Device PN register `0x8000` / 32768 decodes to `A17E2` for Solarbank Max AC
- ICMP ping may fail even when port 502 works

Register map source (keep YAML in sync if Anker updates it):

- https://github.com/anker-charging/ha-anker-solix-official
- `custom_components/anker_solix_official/config/*.yaml` (Solarbank Max AC file, hashed filename)

## EnergyID mapping

Docs: https://help.energyid.eu/en/developer/incoming-webhooks/

| Key | Type | Unit | Source |
| --- | --- | --- | --- |
| `ts` | unix seconds | — | `time.time()` |
| `pv` | cumulative | kWh | `pv_total_generation` |
| `bat` | cumulative | kWh | `cumulative_charge_energy` |
| `bat-i` | cumulative | kWh | `cumulative_discharge_energy` |
| `bat-soc` | gauge | % | `battery_soc` |
| `pwr` | gauge | kW | `grid_import_power / 1000` |
| `pwr-i` | gauge | kW | `grid_export_power / 1000` |

Subset selection: `ENERGYID_WEBHOOK_KEYS` (comma-separated) controls which keys above are included in the webhook payload. Default: all keys.

Webhook rules to preserve:

- Pass `authorization` and `x-twin-id` headers **exactly** as `/hello` returned them
- Cache `/hello` `webhookUrl` with the token (do not fall back to `ENERGYID_WEBHOOK_URL` when a stored URL exists); EnergyID may rotate URL / auth / twin together
- On webhook HTTP 401 **or** 5xx, call `/hello` again once and retry with the refreshed credentials
- `/hello` authorization is an Azure **SharedAccessSignature** (SAS) string, not a JWT — parse expiry from the SAS `se` query parameter (unix seconds). EnergyID documents ~48 h validity; refresh via `/hello` (and on HTTP 401 / 5xx)
- Accept HTTP 200 and 201 as success
- On 401, call `/hello` again and retry once
- If `/hello` returns `claimCode` / `claimUrl`, fail with a clear “claim this device” message
- Cache tokens in SQLite with a 1-hour expiry buffer (relative to SAS `se`)
- Always enqueue each Modbus snapshot; flush all pending rows as one JSON array POST
- Do not POST more often than the effective upload interval: `max(ENERGYID_UPLOAD_INTERVAL_SECONDS, cached hello uploadInterval)`, or env only when `ENERGYID_UPLOAD_INTERVAL_OVERRIDE=true`
- When override is false and hello’s interval is not yet cached, call `/hello` once before gating; if that fails, fall back to the env interval (may hit 429)
- Keep readings until `ENERGYID_READING_RETENTION_SECONDS` (default 7 days); mark `sent_at` on success instead of deleting
- On 429, leave rows pending and log `Retry-After`

## Commands

```bash
uv sync --extra dev
uv run pytest
uv run black .
uv run isort .
uv run flake8 . --max-line-length=127 --exclude=.venv,venv,__pycache__,.eggs,*.egg,dist,build

# Live battery only (no EnergyID credentials needed)
ENERGYID_CONSOLE_LOGGING=true uv run python scripts/test_battery.py

# Full EnergyID flow (needs a filled-in .env)
ENERGYID_CONSOLE_LOGGING=true uv run python -m energyid_monitor
```

Python: **3.11+** (local `.python-version` is 3.12). Package manager: **uv**.

## Conventions

- Match the APsystems repo: `src/` layout, `env.example`, `loguru`, `aiosqlite`, deploy/package/version scripts
- Keep functions typed; prefer small modules over a HA-style coordinator
- Never log raw authorization / SAS tokens or provisioning credentials (`logging_config.mask_token` / `redact_secrets`; keep loguru `diagnose=False`)
- Decode/register tests belong in `tests/test_modbus_decode.py`; EnergyID /hello and webhook tests in `tests/test_energyid.py`; token cache tests in `tests/test_token_store.py`; reading queue tests in `tests/test_reading_store.py`
- Do not hit the real battery or EnergyID from unit tests
- When adding registers, update the YAML, the EnergyID mapping (if a predefined key exists), tests, README, and this file
