# Denkirs for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![CI](https://github.com/Wayfarer545/denkirs/actions/workflows/ci.yml/badge.svg)](https://github.com/Wayfarer545/denkirs/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

> **Fork note.** This is a fork of [Wayfarer545/denkirs](https://github.com/Wayfarer545/denkirs)
> v1.1.1 with local fixes (v1.1.2):
> - tolerate partial and asynchronous gateway replies (state cache, empty write
>   acknowledgements, replies for another fixture, one write retry, optimistic
>   state after a write);
> - link fixtures to the gateway with `via_device_id` (HA 2026.x deprecates
>   `via_device`, removal in 2027.8).
>
> To install with HACS, add `https://github.com/Max3del/denkirs` as a custom
> repository (type: Integration).

Local control of **Denkirs** smart track lighting in Home Assistant — no cloud at
runtime, no vendor account, no polling of anyone's servers.

Denkirs SMART fixtures are Tuya BLE-mesh nodes that sit behind a Wi-Fi gateway.
This integration talks to the gateway over the local Tuya LAN protocol and
addresses each fixture by its mesh id, so brightness and colour-temperature
control stay entirely on your network.

## Features

- **Fully local.** Control runs over the LAN; the gateway never needs the
  internet once it is set up.
- **Tunable-white lights.** On/off, brightness and colour temperature, exposed
  as native Home Assistant `light` entities with proper Kelvin support.
- **One device per fixture.** Every fixture is its own device, linked to the
  gateway, so dashboards and automations stay tidy.
- **Resilient polling.** A fixture that stops answering goes unavailable on its
  own without taking its neighbours down.
- **Guided setup.** A local config flow validates the connection before it
  creates the entry, and an options flow tunes the polling interval.

## How it works

```
Home Assistant ── Tuya LAN (:6668) ──> Wi-Fi gateway ── BLE mesh ──> fixtures
```

The gateway is the only device Home Assistant talks to. Each fixture is a mesh
node reached through the gateway by its mesh id (`cid`). The integration keeps a
single serialised connection to the gateway and applies changes atomically so
fixtures never flicker between intermediate states.

## Requirements

- Home Assistant 2026.6 or newer.
- The gateway joined to the same LAN as Home Assistant.
- The gateway's `device id` and `local key`, and each fixture's `device id` and
  mesh `cid` (see [Finding your credentials](#finding-your-credentials)).

## Installation

### HACS (recommended)

1. In HACS, open the menu → **Custom repositories**.
2. Add `https://github.com/Wayfarer545/denkirs` as an **Integration**.
3. Install **Denkirs** and restart Home Assistant.

### Manual

Copy `custom_components/denkirs` into your Home Assistant `config/custom_components`
directory and restart.

## Configuration

Go to **Settings → Devices & Services → Add Integration → Denkirs**, then choose
how to add your fixtures.

### Automatic (recommended)

Enter the credentials of a Tuya IoT project — **region**, **client id** and
**client secret** — and Denkirs discovers the gateway and every fixture behind
it, reads their keys and mesh ids, finds the gateway on your network and lets
you tick which fixtures to add. If several gateways are found you pick one; if
the gateway is not found automatically you are asked for its IP address. The
credentials are stored so the fixture list can be re-synced later; runtime
control never touches the cloud.

### Manual

Enter the gateway host, device id and local key, then add each fixture by its
device id and mesh `cid`. Useful for air-gapped provisioning or when no cloud
project is available.

Either way, the integration polls the first fixture before creating the entry
to confirm the connection.

### Options and re-sync

**Configure** on the integration changes the polling interval (5–600 seconds,
default 30). **Reconfigure** re-runs cloud discovery and refreshes the fixture
list, so fixtures added later can be pulled in with a couple of clicks.

## Entities

Each fixture becomes one `light` entity supporting:

| Capability        | Datapoint | Range (device)     |
| ----------------- | --------- | ------------------ |
| On / off          | `1`       | boolean            |
| Brightness        | `3`       | 10–1000            |
| Colour temperature| `4`       | 0–1000 (2700–6500 K)|

## Finding your credentials

Both setup paths use a free [Tuya IoT Platform](https://iot.tuya.com) project
linked to the app account that owns the gateway. Automatic setup needs only the
project's **region**, **access id** (client id) and **access secret** (client
secret) — Denkirs reads every device id, local key and mesh `cid` for you.
Manual setup instead uses the
[`tinytuya` wizard](https://github.com/jasonacox/tinytuya#setup-wizard) to list
those values. Either way the cloud is only touched during setup; the gateway
does not use it afterwards.

## Running without internet

Because control is entirely local, you can block the gateway's outbound internet
access on your router and everything keeps working. Note that Tuya gateways tend
to use hard-coded public DNS, so a DNS-level block is not enough — block the
gateway's WAN access at the router (for example by its MAC address).

## Troubleshooting

- **Cannot connect during setup** — check the host and local key. The local key
  changes if the device is reset or re-paired; re-read it if in doubt.
- **A fixture is unavailable** — verify its mesh `cid`. A wrong `cid` produces no
  error but the fixture never reports state.
- **Download diagnostics** from the integration for a redacted snapshot of the
  configuration and current fixture state.

## Development

```bash
pip install -r requirements_test.txt
ruff check . && ruff format --check .
mypy custom_components/denkirs
pytest
```

The test suite runs against a mocked transport and Home Assistant's test
harness; no hardware is required.

## Branding

The Denkirs icon ships with the integration under `custom_components/denkirs/brand/`.
Home Assistant serves it directly — local brand images take priority over the
brands CDN since 2026.3 — so it appears in the UI with no submission to the
[home-assistant/brands](https://github.com/home-assistant/brands) repository.

## License

Released under the [Apache License 2.0](LICENSE).
