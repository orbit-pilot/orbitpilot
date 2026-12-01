<div align="center"><img src="docs/images/orbit-hero.svg" width="820" alt="ORBIT"></div>

<div align="center">

<img src="selfdrive/assets/img_orbit_logo.png" alt="ORBIT" width="110"/>

# ORBITPILOT

### Onboard firmware for ORBIT — Open Remote Bidirectional IoV Telemetry

![sunnypilot fork](https://img.shields.io/badge/fork-sunnypilot%20%2F%20openpilot-FDB927)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
![Hardware](https://img.shields.io/badge/device-comma%203X-111111)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![MQTT](https://img.shields.io/badge/MQTT-Mosquitto-660066?logo=eclipsemosquitto&logoColor=white)
![Sim](https://img.shields.io/badge/sim-MetaDrive-22D3EE)

**A fork of [sunnypilot](https://github.com/sunnyhaibin/sunnypilot) / [openpilot](https://github.com/commaai/openpilot) that turns a comma 3X or comma 4 into a connected node of the ORBIT platform.**<br/>
Live telemetry out, remote commands in, QR pairing to your account, and the ORBIT UI in the car — with driving always behind openpilot's own safety gates.

**[Backend + app (ORBIT-IoV)](https://github.com/orbit-pilot/ORBIT-IoV)**
· **[Researcher profile](https://portalcientifico.universidadeuropea.com/investigadores/1299129/detalle)**
· **[Research group — SICUEM](https://portalcientifico.universidadeuropea.com/grupos/216432/detalle)**

</div>

---

## Contents

- [What ORBIT adds](#what-orbit-adds)
- [The in-car UI](#the-in-car-ui)
- [Architecture](#architecture)
- [QR pairing in 10 seconds](#qr-pairing-in-10-seconds)
- [Run it](#run-it)
- [Simulator](#simulator)
- [Reference (MQTT contract, code map, dev notes, citation)](#reference)
- [Safety](#safety)
- [Acknowledgements & license](#acknowledgements--license)

## What ORBIT adds

| | |
|---|---|
| 📡 **Telemetry publisher**<br/>car state, GPS, radar, model, alerts, camera frames → MQTT, with a 3 s heartbeat | 🎮 **Remote commands**<br/>lane change, speed nudges, steering pulses, emergency brake — bridged via openpilot `Params` |
| 🔔 **On-road command overlay**<br/>the driver *always* sees when the app sends a command; remote braking gets a full red banner | 🔗 **QR enrollment**<br/>scan from the app to claim the device; owner shown in-UI; unlink from app or device |
| 🧠 **Jetson edge link**<br/>ZeroMQ frames + AI steer-torque, live status panel, selectable torque modes | 🚗 **Sim + mod menu**<br/>MetaDrive bridge with hotkey mod-menu: swap maps, spawn traffic/obstacles — test before the real car |
| 📱 **Remote screen**<br/>the phone becomes the comma's screen: the full 3X UI on a comma 4, a live mirror on a 3X — and every button works | 🛡️ **Local kill switch**<br/>one tap on the comma blocks remote commands *and* remote screen sessions, instantly |

## The in-car UI

A full dark "ground-station" redesign of the driver UI — same sunnypilot functionality, ORBIT identity.

**comma 3X**

<table align="center">
  <tr>
    <td align="center" width="33%"><img src="docs/images/ui-splash.png" alt="Boot splash"/><br/><sub><b>Boot splash</b></sub></td>
    <td align="center" width="33%"><img src="docs/images/ui-home.png" alt="Home, linked"/><br/><sub><b>Home</b> — live broker/API status, telemetry pulse, account pill</sub></td>
    <td align="center" width="33%"><img src="docs/images/ui-enroll-qr.png" alt="QR enrollment"/><br/><sub><b>QR pairing</b> — countdown, regenerate, manual code</sub></td>
  </tr>
  <tr>
    <td align="center" width="33%"><img src="docs/images/ui-orbit-panel.png" alt="ORBIT panel"/><br/><sub><b>ORBIT panel</b> — live status hero, connection, telemetry, Jetson</sub></td>
    <td align="center" width="33%"><img src="docs/images/ui-device.png" alt="Device panel"/><br/><sub><b>Device</b> — account, unlink, calibration</sub></td>
    <td align="center" width="33%"><img src="docs/images/ui-home-unlinked.png" alt="Home, unlinked"/><br/><sub><b>Home</b> — unlinked state</sub></td>
  </tr>
</table>

<table align="center">
  <tr>
    <td align="center" width="50%"><img src="docs/images/ui-remote-off.png" alt="Block remote control switch"/><br/><sub><b>Block remote control</b> — local switch</sub></td>
    <td align="center" width="50%"><img src="docs/images/ui-telemetria.png" alt="Telemetry settings"/><br/><sub><b>Telemetry settings</b></sub></td>
  </tr>
</table>

**comma 4** (small screen)

<table align="center">
  <tr>
    <td align="center"><img src="docs/images/ui-comma4-panel.png" alt="ORBIT panel on the comma 4"/><br/><sub><b>ORBIT panel</b></sub></td>
    <td align="center"><img src="docs/images/ui-comma4-qr.png" alt="QR pairing on the comma 4"/><br/><sub><b>QR pairing</b></sub></td>
  </tr>
</table>

**Remote screen** — the comma 4's screen is tiny, so the app can show the comma 3X interface instead. The device itself draws the 3X UI off-screen (real openpilot/ORBIT code, not a copy), streams it as JPEG over MQTT and injects the phone's touches back. On a 3X the same pipe mirrors the physical screen. Owner-only, Funnel-only, one session per car, a token per session, and a "Pantalla en el móvil" pill on the device while it is shared.

<table align="center">
  <tr>
    <td align="center" width="50%"><img src="docs/images/pantalla-remota-3x-en-marcha.png" alt="3X driving view streamed from a comma 4"/><br/><sub><b>comma 4 → 3X driving view</b> on the phone (bench run)</sub></td>
    <td align="center" width="50%"><img src="docs/images/pantalla-remota-3x-ajustes.png" alt="3X settings changed from the phone"/><br/><sub><b>3X settings</b> — a tap on the phone flips the setting on the comma</sub></td>
  </tr>
</table>

## Architecture

```mermaid
flowchart LR
    subgraph CAR["🚗 comma 3X · this firmware"]
        CAN["CAN bus"] --> OP["openpilot / sunnypilot<br/>safety-critical control loop"]
        OP --> ORB["orbit/<br/>MQTT telemetry + commands"]
    end
    subgraph EDGE["🧠 Edge · optional"]
        J["NVIDIA Jetson"]
    end
    subgraph CLOUD["☁️ ORBIT infra · repo ORBIT-IoV"]
        BR["Mosquitto<br/>MQTT broker"]
        BE["Flask backend<br/>REST + SQLite"]
    end
    APP["📱 Flutter app"]

    ORB -- "telemetry_mqtt/&lt;dongle&gt;/*" --> BR
    BR -- "telemetry_config/&lt;dongle&gt;/*  (commands)" --> ORB
    ORB -- "ZeroMQ (frames / torque)" --> J
    BR <--> BE
    BR <--> APP
    APP -- "REST" --> BE
```

Backend, app, database and broker live in **[ORBIT-IoV](https://github.com/orbit-pilot/ORBIT-IoV)**. The safety-critical loop never leaves the car: remote commands only act **through openpilot's actuation and safety gates**.

## QR pairing in 10 seconds

```mermaid
sequenceDiagram
    participant D as 🚗 Device
    participant BE as ☁️ Backend
    participant U as 📱 App
    D->>BE: enroll { pairing_code, ttl 600 s }  +  QR on screen
    U->>BE: scan QR → POST /api/devices/claim
    BE->>D: enroll_ack { claimed, user_name }
    D->>D: ✓ "Vinculado" — owner shown on Home
    U-->>BE: unlink (app)  →  enroll_ack { claimed: false }  →  QR is back
```

Lost acks self-heal, codes can be regenerated from the dialog, and unlinking from the app re-opens enrollment on the device automatically.

## Run it

1. **Install** like any sunnypilot build ([getting started](https://community.sunnypilot.ai/t/getting-started-using-sunnypilot-in-your-supported-car/251)).
2. **Point** the device at your ORBIT broker: Settings → ORBIT → **Servidor ORBIT** → EDITAR. The value is persisted in `/data/orbit_config_mqtt.json` (outside the git tree, so it survives OTA updates); `orbit/config_mqtt.json` is only the factory template (`broker`, `broker_port`, `backend_port`).
3. **Pair**: Settings → Device → **Vincular con ORBIT** → scan with the app. Done — telemetry and remote control flow once claimed.

## Simulator

Test everything with MetaDrive before touching a real car.

```bash
./tools/sim/launch_openpilot.sh          # openpilot side
./tools/sim/run_bridge.py --render       # MetaDrive side, with on-screen HUD
```

<details>
<summary><b>🕹️ Simulator hotkeys</b></summary>

<br/>

Hotkeys in the bridge terminal: `m` cycle map (loop / roundabout / intersections / highway / ramps) · `t` toggle traffic · `l`/`k` spawn lead / cut-in car · `o`/`p` obstacles · `c` clear. `./tools/sim/preview_map.py --map roundabout` previews geometry without openpilot.

</details>

## Reference

<details>
<summary><b>📶 MQTT contract</b> — topics & payloads</summary>

<br/>

**Telemetry — device → cloud** (`telemetry_mqtt/<dongle>/<type>`)

| Type | Notes |
|---|---|
| `carState` | speed, cruise, blinkers, blind-spot; also the 3 s presence heartbeat |
| `carControl` · `controlsState` | actuators / hud, alerts |
| `radarState` · `drivingModelData` | lead(s), lane-line metadata |
| `liveCalibration` · `gpsLocationExternal` · `gpsLocation` | calibration, position |
| `event` · `logs` · `camera/{road,driver,wide}` | alerts, device logs, camera frames |
| `enroll` | pairing announce while unclaimed |
| `sicuem_torque` | Jetson AI steer-torque (when a Jetson mode is active) |

**Commands — cloud → device** (`telemetry_config/<dongle>/<cmd>`)

| Command | Effect (through openpilot gates) |
|---|---|
| `left` · `right` | forced lane change |
| `control` | `forward` / `break` (speed nudge) · `tright` / `tleft` (steering pulse) |
| `speed_up` · `speed_down` · `speed_increment` | cruise-speed control |
| `overtake` | one commanded left lane change *(closed-course validation required)* |
| `brutebreak` | emergency brake (bounded intensity) |
| `intervalos` | periodic longitudinal cut demo |
| `camera_config` · `jetson_config` · `steer_torque_mode` | device configuration |
| `enroll_ack` | claim / unclaim confirmation (`{claimed, user_name, user_email, ts}`) |

Every remote command is mirrored to the driver by the on-road ORBIT overlay.

</details>

<details>
<summary><b>📁 Where the ORBIT code lives</b></summary>

```
ORBITPILOT/
├── orbit/                            # the ORBIT device integration
│   ├── mqtt_envio_general.py         # telemetry publisher + heartbeat + QR enroll + connection state
│   ├── mqtt_comandos.py              # remote-command subscriber/router + enroll_ack (claim/unclaim)
│   ├── camera_sender.py              # camera frame sender (MQTT)
│   ├── zmq_client.py                 # Jetson ZeroMQ link
│   ├── canales.json                  # telemetry channel → topic map
│   ├── config_broker.py              # broker config: template + /data/orbit_config_mqtt.json (survives OTA)
│   └── config_mqtt.json              # factory template: broker host/port + backend port
├── selfdrive/ui/
│   ├── layouts/home.py               # ORBIT home (status cards, telemetry pulse, account pill)
│   ├── widgets/orbit_enroll_dialog.py# QR pairing dialog (countdown, regenerate, success state)
│   ├── widgets/orbit_server.py       # broker + backend health monitor
│   └── sunnypilot/onroad/orbit_command_overlay.py  # on-road remote-command indicator
├── tools/sim/                        # MetaDrive bridge + mod menu (maps, traffic, spawns)
├── common/params_keys.h              # Orbit*/orbit_* param registrations
└── docs/superpowers/specs/           # design docs (enrollment, migration, jetson mode)
```

Everything else is upstream openpilot / sunnypilot.

</details>

<details>
<summary><b>🛠️ Development notes</b> (this fork)</summary>

<br/>

- **Working branch:** `orbit-master`.
- **Pushing:** `origin` is SSH; always push with **`git push --no-verify`**. The tracked `.lfsconfig` points Git LFS at sunnypilot's upstream GitLab (read-only), so the LFS pre-push hook must be skipped. ORBIT images are plain git blobs via `.gitattributes`.
- **Design docs:** `docs/superpowers/specs/` (QR enrollment, sicuem→orbit migration, comma↔Jetson mode).

</details>

<details>
<summary><b>📚 Citation</b></summary>

```bibtex
@article{orbit2026,
  title   = {ORBIT: A Scalable IoV Architecture for Remote Telemetry and Control in Open Autonomous Driving Systems},
  author  = {Ca{\~n}adas Gallardo, Adri{\'a}n and Bemposta Rosende, Sergio and Garc{\'i}a-Fern{\'a}ndez, Manuel and Aliane, Nourdine and Fern{\'a}ndez-Andr{\'e}s, Javier},
  journal = {TBD},
  year    = {2026},
  note    = {Universidad Europea de Madrid}
}
```

</details>

## Safety

> [!WARNING]
> **Alpha-quality research software — not a product.** Remote maneuvers run through openpilot's actuation and safety gates and are always announced to the driver on screen, but this firmware has not passed comma's safety validation. **Validate every remote-control feature on a closed course first** and comply with local laws.

---

<div align="center">

<a href="https://github.com/dragoadri"><img src="docs/images/logo-drago.png" alt="Dragoadri" width="90" align="middle"/></a>
&nbsp;&nbsp;&nbsp;&nbsp;<b>×</b>&nbsp;&nbsp;&nbsp;&nbsp;
<a href="https://universidadeuropea.com"><img src="docs/images/logo-uem.png" alt="Universidad Europea de Madrid" height="90" align="middle"/></a>

**Built by [Dragoadri](https://github.com/dragoadri)** · SICUEM research group, Universidad Europea de Madrid<br/>
Backend + app live in **[ORBIT-IoV](https://github.com/orbit-pilot/ORBIT-IoV)**

</div>

## Acknowledgements & license

Developed within the **SICUEM** research group at **Universidad Europea de Madrid**, on top of [openpilot](https://github.com/commaai/openpilot) and [sunnypilot](https://github.com/sunnyhaibin/sunnypilot). Released under the [MIT License](LICENSE); the original openpilot notice is reproduced below as required:

> openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
>
> Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys' fees and costs) which arise out of, relate to or result from any use of this software by user.
>
> **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> NO WARRANTY EXPRESSED OR IMPLIED.**

For full license terms, see the [`LICENSE`](LICENSE) file.
