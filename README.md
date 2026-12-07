<p align="center">
  <img src="docs/brand/actunode_logo_mark_square.png" width="120" alt="ActuNode logo" />
</p>

<h1 align="center">ActuNode Lab</h1>

<p align="center">An open-source lab for testing and debugging AMR fleet integrations over VDA 5050 / MQTT.</p>

---

Integration incidents between a fleet manager, a WMS and autonomous mobile robots are hard to reproduce:
they happen on a live site, with real robots, and the evidence is gone once the robots move on. ActuNode
Lab gives you a local copy of that world. It **simulates robots**, **inspects and validates every
message** against the official VDA 5050 schemas, **injects failures** on command, and **records incidents
so you can replay them** against the system under test, with no physical fleet.

![ActuNode Lab: six simulated robots on the warehouse map, robot table and live message stream](docs/images/lab-overview.png)

**New here?** [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md): from clone to a first passing scenario in about
10 minutes, with only Docker.

## Contents

[Features](#features) · [Quick start](#quick-start) · [Five-minute tour](#five-minute-tour) · [Sharing the lab](#sharing-the-lab-on-a-network) · [Connecting a real robot](#connecting-a-real-robot) · [Connecting your fleet manager](#connecting-your-fleet-manager-master-control) · [Configuration](#configuration) ·
[API](#api) · [Scenario tests](#scenario-tests-actunode-test) · [CLI](#cli-validate-a-session-file) · [Troubleshooting](#troubleshooting) · [Development](#development) · [Project status](#project-status) · [License](#license) · [Security](#security)

## Features

### Simulated AMRs

- 1 to 50 simulated robots (`ACTUNODE_SIM_ROBOTS`, default 3), one MQTT client each, with their own last
  will. They speak **VDA 5050 2.1.0 or 3.0.0** (`ACTUNODE_VDA_VERSION`), and the backend handles both at
  once, per robot, chosen by the topic (`uagv/v2/...` or `uagv/v3/...`, [D-15](docs/DECISIONS.md)).
- **Orders** per the spec: the first node must be where the robot stands, released base vs. horizon,
  pick and drop actions, version-specific error types. **Order updates** stitch at the decision point
  ([D-35](docs/DECISIONS.md)).
- **Instant actions**: `cancelOrder`, `startPause` / `stopPause`, `stateRequest`, `factsheetRequest`
  (3.0 also `clearInstantActions`). The UI and API send `cancelOrder`; the simulator handles all of them
  from any sender.
- State every second and on every VDA 5050 event; a retained **factsheet** on every connect
  ([D-34](docs/DECISIONS.md)). Battery drains 0.2 % per metre; robots **charge** in the charging area
  ([D-33](docs/DECISIONS.md)).

### Live inspector and validation

- Map, robot table and a raw message stream (filter, pause, click a row for the full JSON) over a
  WebSocket.
- Every message is checked on arrival against the **official VDA 5050 2.1.0 and 3.0.0 JSON schemas**
  (vendored, see [NOTICE](NOTICE)) plus rules that need history: `headerId` per topic, order sequence
  ids, topic/payload consistency, mission state machine and more. Issues are counted per rule in the
  Validation panel and shown inline. Rules: [docs/VDA5050_NOTES.md](docs/VDA5050_NOTES.md#what-the-validator-checks).

![Validation panel counting schema errors from an injected invalid payload](docs/images/validation.png)

### Failure injection

Nine failures, from the Failure injection panel or `POST /api/failures`, on simulated robots
([D-42](docs/DECISIONS.md), [D-48](docs/DECISIONS.md)):

| Failure | What the robot does | Parameters (default) | Clear |
|---|---|---|---|
| `BLOCKED_PATH` | Stops on its route, `BLOCKED`, reports `pathBlocked` (2.1 WARNING, 3.0 CRITICAL) | none | yes, the mission resumes |
| `LOW_BATTERY` | Battery set to `level`; `batteryLow` below 20 % (2.1 WARNING, 3.0 URGENT) | `level` 1–99 (15) | yes, level restored |
| `DISCONNECT` | `broken`: drops the connection so the broker publishes the last will `CONNECTIONBROKEN` (3.0: `CONNECTION_BROKEN`); `offline`: clean `OFFLINE`. Reconnects after `duration_s` | `duration_s` 1–300 (10), `mode` (broken) | no, ends by itself |
| `INVALID_PAYLOAD` | Publishes malformed messages on its state topic | `kind` `not-json` / `schema` / `wrong-serial` / `wrong-version` (schema), `count` 1–10 (1) | no |
| `UNRESPONSIVE` | Stays connected (`ONLINE`, no last will) but sends no state and ignores `order` and `instantActions` for `duration_s`, while it keeps driving its current order; then answers again (`headerId`s continue). A fleet manager must notice stale state (the plan's "timeouts" failure) | `duration_s` 1–300 (10) | no, ends by itself |
| `SPEED` | Drives at `m_per_s` until cleared (normally 1 m/s); its factsheet `speedMax` follows. For fast robots: does the fleet manager extend the base in time on dense routes? | `m_per_s` 0.1–5.0 (2.0) | yes, normal speed restored |
| `BATCHED_STATE` | Sends its state only every `every_s` s, not at each node or other event, so one state can report several nodes passed; explicit state requests are still answered. A fleet manager must accept several nodes reported at once | `every_s` 2–30 (5) | yes, normal state sending restored |
| `ACTION_FAILURE` | The next `count` order actions of `action_type` end `FAILED` (result description "injected failure") instead of running; the order goes on and finishes. A failed pick leaves no load, a failed drop keeps it | `action_type` `pick` / `drop` (required), `count` 1–10 (1) | yes, pending failures removed |
| `ERROR` | Adds an error to `errors` in every state until cleared. `FATAL` also stops the robot like an empty battery (order `FAILED`, kept; new orders and updates refused); other levels only report | `level` (required: 2.x `WARNING` / `FATAL`; 3.0 also `URGENT` / `CRITICAL`; another level is a 422), `type` (`injectedError`), `description` up to 200 characters | yes, error removed |

![Failure injection panel with the disconnect parameters](docs/images/failures.png)

### Near-collision detection

ActuNode **detects near-collisions and never avoids them**: traffic management is the job of the fleet
manager under test ([D-22](docs/DECISIONS.md)). When two live robots on the same map come closer than
`ACTUNODE_PROXIMITY_M` (1.0 m), a `proximity` warning goes into the stream, the Validation panel and
recordings, and a line is drawn between them on the map. Simulated robots drive straight lines, so at
25–50 robots these warnings are frequent; that is expected.

### Record, replay, validate offline

- **Record** every MQTT message the backend sees (orders, states, connections, failure injections) to
  a JSONL session file in `./sessions`. A recording stops itself at 200 MB (`ACTUNODE_MAX_SESSION_MB`).
- **Replay** republishes a session with its original timing (1×–10× in the UI, 0.1×–20× via the API), so the UI or any system
  listening on the broker sees the incident again. Robot-side traffic only by default; refused while
  robots with the same ids are live ([D-7](docs/DECISIONS.md), [D-36](docs/DECISIONS.md)). Option `current_time` (UI checkbox **Current time**): each replayed message gets the time it is sent again in its `timestamp`, for a fleet manager that drops stale state; the gaps between messages stay as recorded, and payloads that are not JSON objects are replayed unchanged ([D-48](docs/DECISIONS.md)). A replay to a connected fleet manager needs the simulator stopped (`docker compose stop simulator`).
- **Validate offline**: run a saved session through the same validator as the live feed, from the UI,
  the API or a CLI that exits non-zero for CI ([D-40](docs/DECISIONS.md)).
- **Upload** a session file someone sent you; it is checked as untrusted input, then validated and
  replayed like your own. **Retention** by age (30 days) and total size (2000 MB) ([D-41](docs/DECISIONS.md)).
- Format and rules: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#session-file-format-v1).

![Sessions panel with a recorded incident and its offline validation result](docs/images/sessions.png)

### Security

- Ports are published on `127.0.0.1` only, unless you choose to share ([D-18](docs/DECISIONS.md)).
- The broker has no anonymous access. Generated passwords; **per-robot ACL**: each robot login
  (`<manufacturer>.<serial>`) may publish only its own topics and read only its own commands; only the
  backend may send orders ([D-23](docs/DECISIONS.md), [D-28](docs/DECISIONS.md)).
- Sharing on a network requires a **web login** (the backend refuses to start shared without one) and
  uses **TLS** for HTTPS and MQTT; plain ports never leave the computer ([D-25](docs/DECISIONS.md),
  [D-26](docs/DECISIONS.md)).
- The API answers only allowed `Host` names and refuses cross-site state-changing requests and
  WebSockets (**same-origin checks**, [D-24](docs/DECISIONS.md), [D-32](docs/DECISIONS.md)).
- Robot data and session files are treated as hostile input: size, depth and id limits everywhere
  ([D-31](docs/DECISIONS.md), [D-36](docs/DECISIONS.md)).

### Tested

| Suite | Count | Where |
|---|---|---|
| Backend (pytest) | 576 | CI |
| Simulator (pytest, incl. conformance against the official 2.1.0 and 3.0.0 schemas) | 465 | CI |
| Frontend (Vitest: unit, component, shared backend contract fixtures) | 137 | CI |
| Scenario runner `actunode test` and `actunode import` (pytest) | 220 | CI |
| End to end against the real Docker stack, incl. Chromium via Playwright, `actunode test` and an outside fleet manager | 45 | CI, three configurations: VDA 2.1, VDA 3.0, VDA 2.1 with login; plus the Docker scenario runner on 2.1 and 3.0 |
| Load test, 10 / 25 / 50 robots with missions, 18 thresholds | 18/18 passed at each size | Weekly in CI ([load.yml](.github/workflows/load.yml)) |

Plus ruff, oxlint, `tsc`, and weekly security scans (pip-audit, npm audit, Trivy). Load figures were
measured on a workstation by `tests/load/run_load.py` (results in
[tests/load/results/latest.md](tests/load/results/latest.md)); CI re-runs it weekly. At 50 robots (13 Oct 2026, v0.1.0 code): state cadence p99 1.03 s, robot → browser
latency p99 76 ms, backend CPU 10.5 % of one core, backend memory 47 MiB, UI 60 fps, nothing dropped.
Method and thresholds: [tests/load/README.md](tests/load/README.md).

## Quick start

Needs Docker with Compose. Your user needs access to Docker (`sudo usermod -aG docker $USER`, then log in
again).

```bash
git clone https://github.com/Bahuncoder/ActuNode.git && cd ActuNode
docker compose up --build
```

| What | Where |
|---|---|
| Lab UI | http://localhost:8080 (or https://localhost:8443 with the local CA) |
| API docs (OpenAPI) | http://localhost:8080/api/docs |
| Backend directly | http://localhost:8000 |
| MQTT broker | `localhost:1883` (WebSocket `9001`), login required |

The header shows **API**, **MQTT** and **Live** in green when everything is up, and three robots sit in
the charging area. More robots: `ACTUNODE_SIM_ROBOTS=6 docker compose up --build`. VDA 5050 3.0 robots:
`ACTUNODE_VDA_VERSION=3`.

- Recordings are written to `./sessions` as your user. If `id -u` / `id -g` are not `1000`, start with
  `ACTUNODE_UID=$(id -u) ACTUNODE_GID=$(id -g) docker compose up --build`.
- Stop with `docker compose down`. Replay needs the simulator stopped: `docker compose stop simulator`.
- Watch raw traffic with the read-only `tools` login:

```bash
docker compose run --rm mqtt-init show tools     # prints the password
mosquitto_sub -h localhost -u tools -P '<password>' -t 'uagv/#' -v
```

This needs the Mosquitto clients on the host (`sudo apt install mosquitto-clients`), or run it inside the
container: `docker compose exec mosquitto mosquitto_sub -h localhost -u tools -P '<password>' -t 'uagv/#' -v`.

## Five-minute tour

The scenario: a WMS job moves pallet **P-1042** from **Receiving door 2** to **Storage A17**, the aisle gets
blocked, and you capture the incident.

1. In **Sessions**, name the session `p1042-blocked-aisle` and click **Start recording**.
2. In **Mission sender** (prefilled: `robot_01`, `RECEIVING_DOOR_2` → `STORAGE_A17`, `P-1042`), click
   **Send mission**. The robot goes `ACCEPTED` → `MOVING`.

   ![robot_01 MOVING on mission P-1042, its route drawn on the map](docs/images/mission.png)

3. In **Failure injection**, choose **Blocked path** and click **Inject**. The robot stops, turns `BLOCKED`
   and reports `Path blocked on edge …`. Click **Clear**; the mission completes.

   ![robot_01 stopped with a pathBlocked error after a blocked path was injected](docs/images/blocked-path.png)

4. Inject **Invalid payload** (kind `schema`) on another robot and watch the **Validation** panel count it.
5. Inject **Disconnect** (mode `broken`) on a third robot: the broker publishes `CONNECTIONBROKEN`, then the
   robot comes back `ONLINE`.
6. **Stop recording**, then click **Validate** on the session row.
7. `docker compose stop simulator`, choose a speed, click **▶ Replay**: the incident happens again.

The same steps as a scripted 3-minute demo, and how the video is produced automatically:
[docs/DEMO.md](docs/DEMO.md).

The same mission and failure from the command line:

```bash
curl -X POST localhost:8080/api/missions -H 'content-type: application/json' \
  -d '{"robot_id":"robot_01","source":"RECEIVING_DOOR_2","destination":"STORAGE_A17","load_id":"P-1042"}'
curl -X POST localhost:8080/api/failures -H 'content-type: application/json' \
  -d '{"robot_id":"robot_01","failure":"BLOCKED_PATH"}'
curl -X POST localhost:8080/api/failures -H 'content-type: application/json' \
  -d '{"robot_id":"robot_01","failure":"BLOCKED_PATH","action":"clear"}'
curl -X POST localhost:8080/api/failures -H 'content-type: application/json' \
  -d '{"robot_id":"robot_02","failure":"INVALID_PAYLOAD","params":{"kind":"schema","count":3}}'
curl -X POST localhost:8080/api/failures -H 'content-type: application/json' \
  -d '{"robot_id":"robot_03","failure":"DISCONNECT","params":{"duration_s":5,"mode":"broken"}}'
curl -X POST localhost:8080/api/recording/start -H 'content-type: application/json' \
  -d '{"name":"p1042-blocked-aisle"}'
curl -X POST localhost:8080/api/recording/stop
```

`GET /api/sessions` returns a JSON array of objects whose id field is `sessionId`.

With `ACTUNODE_REQUIRE_LOGIN=1`, log in first and send the cookie with every request:
`curl -c jar -X POST localhost:8080/api/login -H 'content-type: application/json' -d '{"token":"<api token>"}'`,
then add `-b jar` to the calls above.

## Sharing the lab on a network

By default nothing is reachable from the network. Sharing needs a login ([D-25](docs/DECISIONS.md)); the
backend refuses to start shared without one:

```bash
ACTUNODE_BIND_ADDRESS=0.0.0.0 ACTUNODE_REQUIRE_LOGIN=1 \
ACTUNODE_ALLOWED_HOSTS=localhost,127.0.0.1,::1,<this machine's name or IP> \
docker compose up --build
docker compose run --rm mqtt-init show api-token               # the token people enter in the browser
docker compose run --rm cert-init show ca > actunode-ca.crt   # the certificate authority to trust
```

Others open `https://<this machine>:8443` (import `actunode-ca.crt` in the browser to avoid the
certificate warning) and log in with the token. Only HTTPS (8443) and MQTT over TLS (8883) follow
`ACTUNODE_BIND_ADDRESS`; plain HTTP and MQTT ports always stay on `127.0.0.1` ([D-26](docs/DECISIONS.md)).
The certificate covers the names in `ACTUNODE_ALLOWED_HOSTS`.

**One login per person** ([D-56](docs/DECISIONS.md)): give everybody their own token, so the lab knows who did
what. A *viewer* can watch the map, messages, recordings and replays but not change anything; an *operator*
can do everything. The token is printed once (the lab keeps only its hash) and works at once, no restart:

```bash
docker compose run --rm mqtt-init add-user alice operator    # or viewer
docker compose run --rm mqtt-init list-users
docker compose run --rm mqtt-init rotate user alice          # new token; the old one stops working
docker compose run --rm mqtt-init remove-user alice          # their open sessions end within seconds
```

The shared `api-token` keeps working as the operator `admin` (the CLI and CI use it). Every change to the lab
(missions, failures, recordings, uploads, deletes, replays, logins) is recorded with the person's name: the
**Activity** panel in the UI, `GET /api/audit` (filters `user`, `action`, `limit`), and the file
`.audit.jsonl` next to the recordings (rotated at 10 MB). Without login (one computer) everything is recorded
as `local`.

The local CA can only vouch for those names, `localhost`, and private network addresses (name constraints,
`pathlen:0`), so importing it does not let anyone mint certificates for other sites. A CA made by an older
version has no such limit and a name the CA does not permit stops `cert-init` with an error. Replace the CA
(everybody then imports the new `actunode-ca.crt`):

```bash
docker compose run --rm cert-init recreate-ca
docker compose up -d --force-recreate cert-init mosquitto frontend
```

Passwords and tokens: `docker compose run --rm mqtt-init rotate tools` (or `api-token`, which also needs
`docker compose restart backend`), then `docker compose kill -s HUP mosquitto`. Back up the logins and
certificates (secret: keep the file private) with `docker compose run --rm -T mqtt-init backup > actunode-secrets.tar`
and restore them with `docker compose run --rm -T mqtt-init restore < actunode-secrets.tar`, then
`docker compose up -d --force-recreate`.

## Published images

Each release's images (from 0.3.0 on) are published for amd64 and arm64 (Apple silicon, Raspberry
Pi 4/5) with build provenance and an SBOM ([D-58](docs/DECISIONS.md)). Skip the local build:

```bash
export ACTUNODE_IMAGES=ghcr.io/bahuncoder/actunode ACTUNODE_VERSION=0.4.1 ACTUNODE_PULL_POLICY=missing
docker compose up -d --wait            # pulls backend, simulator, frontend; runner when first used
gh attestation verify oci://ghcr.io/bahuncoder/actunode-backend:0.4.1 --owner Bahuncoder   # optional
```

Put the three variables in a `.env` file next to `docker-compose.yml` to keep them. Without them the lab builds
its images from the checkout, as before. The ROS 2 robot (`--profile ros2`) is always built locally.

## Metrics

`GET /api/metrics` answers in the Prometheus text format ([D-57](docs/DECISIONS.md)): traffic, rejected messages
and validation issues by rule, live feeds and their backlog, robots by connection state, recordings, storage, and
the broker's memory, clients and dropped messages. A Prometheus scrape job for a shared lab:

```yaml
- job_name: actunode
  scheme: https
  metrics_path: /api/metrics
  authorization: {credentials_file: /etc/prometheus/actunode-token}   # a viewer token is enough
  tls_config: {ca_file: /etc/prometheus/actunode-ca.crt}
  static_configs: [{targets: ['<this machine>:8443']}]
```

On one computer (no login): `curl localhost:8080/api/metrics`. Alerts are yours to set: for example
`actunode_live_clients_dropped_total` or `actunode_broker_messages_dropped_total` rising, or
`actunode_mqtt_connected == 0`.

## Connecting a real robot

A real robot (or your own robot driver) connects to the same broker with its own login:

```bash
docker compose run --rm mqtt-init add-robot Acme amr_7          # prints the password; user = Acme.amr_7
docker compose kill -s HUP mosquitto                            # apply it: the broker reloads its logins, nobody is disconnected
```

Manage logins the same way: `remove-robot Acme amr_7`, `rotate robot Acme amr_7` (new password, printed), then the
`kill -s HUP` line. `ActuNode.robot_01` ... are the simulated robots' names and cannot be added.

- On this computer: `localhost:1883`. From the network: MQTT over TLS on `<this machine>:8883`, trusting
  `actunode-ca.crt` (see [Sharing](#sharing-the-lab-on-a-network)).
- Topics: `uagv/v2/Acme/amr_7/...` (or `v3`). The login may publish only that robot's robot-to-master
  topics and read only its own commands (`order`, `instantActions`, ...) ([D-28](docs/DECISIONS.md)).
- Its traffic is inspected, validated and recorded like a simulated robot's. To send it a mission, name
  the target: `"manufacturer": "Acme", "vda_version": "2"` in `POST /api/missions`, or the **Target**
  select in the UI. Orders are never routed from observed traffic ([D-21](docs/DECISIONS.md)).
- Failure injection works only on ActuNode's simulated robots.

## Connecting your fleet manager (master control)

To test a fleet manager against simulated robots (does it cancel, reroute or escalate when an aisle is
blocked?), give it its own login ([D-47](docs/DECISIONS.md)):

```bash
docker compose run --rm mqtt-init add-master wms_fleet           # prints the password; user = master@wms_fleet
docker compose kill -s HUP mosquitto                             # apply it: the broker reloads its logins, nobody is disconnected
```

`remove-master wms_fleet` and `rotate master wms_fleet` work like the robot commands (then `kill -s HUP`).

- Point it at the broker (`localhost:1883`, or MQTT over TLS on 8883 from the network), interface `uagv`,
  manufacturer `ActuNode`, robots `robot_01`, `robot_02`, ... (VDA 5050 2.1 or 3.0, `ACTUNODE_VDA_VERSION`).
- The login may send `order`, `instantActions`, `zoneSet` and `responses` to those robots and read their
  traffic. It cannot publish as a robot or inject failures. For real robots of other makers, list them:
  `add-master wms_fleet ActuNode Acme`.
- Everything it sends is inspected, validated and recorded. Inject failures from the UI and check its
  reactions with scenario `message` expectations ([cli/README.md](cli/README.md)).
- VDA 5050 assumes one master per robot. If ActuNode's mission sender and your fleet manager both send orders
  to the same robot, the validator warns about `headerId` restarting: two senders on one topic.
- A ready example, and the scenario that asks whether it cancels, reroutes or escalates: [examples/fleet_manager/](examples/fleet_manager/README.md).

Who uses ActuNode for what, and what works today: [docs/USE_CASES.md](docs/USE_CASES.md).

## Learn from it

- [docs/FAILURE_CATALOGUE.md](docs/FAILURE_CATALOGUE.md): what goes wrong between fleet managers and robots, and how to
  make each failure happen in the lab.
- [docs/SCENARIO_GALLERY.md](docs/SCENARIO_GALLERY.md): every shipped scenario, what it proves, how long it takes.
- [docs/MESSAGE_FLOWS.md](docs/MESSAGE_FLOWS.md): an order, a cancel and a dropped connection on the wire, from real
  recordings.
- [docs/USE_CASES.md](docs/USE_CASES.md): who uses ActuNode for what.

## Your robot in the lab

Bring a VDA 5050 robot (or its simulator, or a ROS 2 stack) into the lab and check how well it speaks VDA 5050:
[docs/CONNECT_YOUR_ROBOT.md](docs/CONNECT_YOUR_ROBOT.md). The conformance suite (`conformance/vda5050-2/`) and a
worked example, InOrbit's ROS 2 connector measured: [docs/CONFORMANCE_ROS2_CONNECTOR.md](docs/CONFORMANCE_ROS2_CONNECTOR.md).

## A real ROS 2 robot (optional)

A ROS 2 robot stack, as integrators meet it: Nav2 on ROS 2 Humble with a fake TurtleBot3 (odometry only, headless)
behind InOrbit's open-source VDA 5050 connector, on a map generated from this warehouse ([D-51](docs/DECISIONS.md)).
It logs in like a real robot (`ROS2.nav2_01`, MQTT over TLS) and ActuNode inspects, validates and records it.

```bash
docker compose --profile ros2 up -d --build      # first build: several minutes (ROS 2, Nav2, the connector)
curl -s -X POST localhost:8080/api/missions -H 'content-type: application/json' \
  -d '{"robot_id":"nav2_01","manufacturer":"ROS2","vda_version":"2","destination":"STORAGE_A17","theta":1.57}'
```

On a lab that was already running, apply the robot's login first: `docker compose kill -s HUP mosquitto`. The
connector drops orders without node headings, so send `theta`. What the lab found running it (an order ignored
without error, nodes reported reached when navigation failed, schema errors in every state):
[docs/CONFORMANCE_ROS2_CONNECTOR.md](docs/CONFORMANCE_ROS2_CONNECTOR.md). Test: `ACTUNODE_E2E_ROS2=1 tests/e2e/.venv/bin/pytest
tests/e2e/test_13_ros2_robot.py` (weekly in CI).

## Configuration

All variables, with defaults: [docs/ARCHITECTURE.md, Configuration](docs/ARCHITECTURE.md#configuration).
The ones you are most likely to set:

| Variable | Default | What |
|---|---|---|
| `ACTUNODE_SIM_ROBOTS` | `3` | Number of simulated robots (1–50) |
| `ACTUNODE_VDA_VERSION` | `2` | Simulated robots speak VDA 5050 2.1.0 (`2`) or 3.0.0 (`3`) |
| `ACTUNODE_BIND_ADDRESS` | `127.0.0.1` | Interface for HTTPS 8443 and MQTT/TLS 8883 (sharing) |
| `ACTUNODE_REQUIRE_LOGIN` | `0` | Web login; required when shared |
| `ACTUNODE_ALLOWED_HOSTS` | `localhost,127.0.0.1,::1` | Host names the API answers to; also the TLS certificate's names |
| `ACTUNODE_PROXIMITY_M` | `1.0` | Near-collision distance in metres |
| `ACTUNODE_MAX_SESSION_MB` | `200` | A recording stops itself at this size |
| `ACTUNODE_SESSIONS_KEEP_DAYS` | `30` | Delete sessions older than this (`0` keeps forever) |
| `ACTUNODE_SESSIONS_MAX_TOTAL_MB` | `2000` | Delete the oldest sessions above this total (`0` unlimited) |
| `ACTUNODE_UID`, `ACTUNODE_GID` | `1000` | Host user that owns `./sessions` |
| `ACTUNODE_*_HOST_PORT` | 8080, 8443, 8000, 1883, 9001, 8883 | Host ports, to run next to something else |

## API

Interactive OpenAPI docs: **http://localhost:8080/api/docs**. Full table:
[docs/ARCHITECTURE.md, HTTP API](docs/ARCHITECTURE.md#http-api).

| Area | Endpoints |
|---|---|
| Robots and live feed | `GET /api/health`, `GET /api/map`, `GET /api/locations`, `GET /api/robots`, `GET /api/messages`, `GET /api/proximity`, `WS /api/ws` |
| Missions | `POST /api/missions` (optional `theta`, heading in radians), `POST /api/missions/{robot}/cancel`, `POST /api/missions/{robot}/extend` |
| Failures | `GET` / `POST /api/failures` |
| Validation | `GET /api/validation`, `POST /api/validation/reset` |
| Recording | `GET /api/recording`, `POST /api/recording/start`, `POST /api/recording/stop` |
| Sessions | `GET /api/sessions`, `GET /api/sessions/storage`, `POST /api/sessions/upload`, `POST /api/sessions/{id}/validate`, `GET /api/sessions/{id}/download`, `DELETE /api/sessions/{id}` |
| Replay | `POST /api/sessions/{id}/replay` (`speed`, `include_commands`, `current_time`), `GET /api/replay`, `POST /api/replay/stop` |
| Login | `GET /api/session`, `POST /api/login`, `POST /api/logout` |

MQTT topics, WebSocket events and the session file format are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Scenario tests: `actunode test`

Describe an incident as a YAML scenario (send a mission, inject a failure, expect what the robot reports)
and run it against the lab; it reports pass or fail, and JUnit XML for CI, and records each run as a session
you can replay. Six sample scenarios are in [scenarios/](scenarios/); the full format is in
[cli/README.md](cli/README.md).

```bash
python3 -m venv cli/.venv && cli/.venv/bin/pip install ./cli
cli/.venv/bin/actunode test scenarios/ --junit junit.xml
```

```yaml
name: P-1042 blocked on the way to storage
steps:
  - send_mission: {robot: robot_01, source: RECEIVING_DOOR_2, destination: STORAGE_A17, load: P-1042, as: p1042}
  - expect: {robot: robot_01, order: p1042, status: MOVING, within: 15}
  - inject: {robot: robot_01, failure: BLOCKED_PATH}
  - expect: {robot: robot_01, order: p1042, status: BLOCKED, error: pathBlocked, within: 5}
  - clear: {robot: robot_01, failure: BLOCKED_PATH}
  - expect: {robot: robot_01, order: p1042, status: COMPLETED, within: 120}
```

Exit codes: 0 passed, 1 failed, 2 invalid scenario, 3 the lab could not be used.

Without installing Python, in the lab's own Docker network ([D-49](docs/DECISIONS.md)):

```bash
mkdir -p test-results
docker compose run --rm runner test scenarios/ --junit test-results/junit.xml
ACTUNODE_SCENARIOS=/path/to/your/scenarios docker compose run --rm runner test scenarios/
```

In CI, on every push: copy [examples/ci/github-actions.yml](examples/ci/github-actions.yml) (guide:
[examples/ci/](examples/ci/README.md)). ActuNode's own CI runs the same steps (job `scenarios`).

## CLI: validate a session file

Checks a session file with the same validator as the live feed, without the stack, for example in your
own CI. Only Python 3.12 is needed (no broker, no Node). Set up once, then run from `backend/`:

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.validate_session path/to/session.jsonl
```

It prints a summary per rule and exits `0` (no errors), `1` (at least one error-severity issue) or
`2` (not a valid session file). Recorded session files are in `./sessions/` (from `backend/`:
`../sessions/<sessionId>.jsonl`). The same check runs from the UI (**Validate**) and
`POST /api/sessions/{id}/validate`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `localhost:8000` or `localhost:1883` hangs while the UI on `localhost:8080` works | A host firewall that denies outgoing connections (for example ufw with `DEFAULT_OUTPUT_POLICY="DROP"`) blocks this computer's own connections to Docker container ports. Check with `journalctl -k \| grep "UFW BLOCK"`. The UI, API docs (`localhost:8080/api/docs`) and robots are unaffected. Fix below. |
| Replay is refused | Robots with the same ids are publishing live state. `docker compose stop simulator` first. |
| Permission errors in `./sessions` | Your user id is not 1000: start with `ACTUNODE_UID=$(id -u) ACTUNODE_GID=$(id -g)`. |
| Backend exits at startup when sharing | `ACTUNODE_BIND_ADDRESS` is not loopback and `ACTUNODE_REQUIRE_LOGIN` is not `1`. |
| `mosquitto_sub` is refused | The broker needs a login: use `-u tools -P <password>` from `mqtt-init show tools`. |
| Browser warns about the certificate on 8443 | Import `actunode-ca.crt` (`docker compose run --rm cert-init show ca`). |

To allow the firewalled connections, narrowly:

```bash
sudo ufw allow out proto tcp to 172.16.0.0/12 port 1883,8000,8883,9001 comment 'ActuNode containers'
```

## Development

How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md). Running the parts without Docker needs Python 3.12,
Node.js 24 (`frontend/.nvmrc`) and an MQTT broker on `localhost:1883`. Simplest: a local broker without
logins (`sudo apt install mosquitto`); backend and simulator connect anonymously when no
`ACTUNODE_MQTT_USERNAME` / `ACTUNODE_MQTT_PASSWORD_FILE` is set.

```bash
# Backend
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload --port 8000

# Frontend (second terminal; proxies /api to :8000)
cd frontend && nvm use && npm install && npm run dev      # http://localhost:5173

# Simulator (third terminal, from the repo root)
python3 -m venv simulator/.venv && simulator/.venv/bin/pip install -r simulator/requirements-dev.txt
simulator/.venv/bin/python -m simulator --robots 3        # up to 50; --vda-version 3 for 3.0
```

Tests and checks:

```bash
backend/.venv/bin/ruff check . && backend/.venv/bin/ruff format --check .
(cd backend && .venv/bin/pytest)
simulator/.venv/bin/pytest simulator
(cd frontend && npm run lint && npm test && npm run build)

# End to end: starts an isolated copy of the Docker stack (ports 18080/11883), then removes it (~2 min)
python3 -m venv tests/e2e/.venv && tests/e2e/.venv/bin/pip install -r tests/e2e/requirements.txt
tests/e2e/.venv/bin/python -m playwright install chromium   # once; add --with-deps on a fresh machine
tests/e2e/.venv/bin/pytest tests/e2e

# Load test (isolated stack, 10/25/50 robots, about 4–5 minutes) and the demo recorder
tests/e2e/.venv/bin/python tests/load/run_load.py
tests/e2e/.venv/bin/python tests/demo/record_demo.py
```

Offline playground with no MQTT at all (one mission through the robot state machine): `python3 main.py`.

### Repository layout

| Path | What |
|---|---|
| `backend/` | FastAPI service: missions, failures, validation, recording, replay, login |
| `frontend/` | React + TypeScript lab UI (nginx in Docker) |
| `simulator/` | Python AMR simulator, VDA 5050 2.1 and 3.0 |
| `mosquitto/`, `tls/` | Broker config, login and ACL generation, local CA |
| `conformance/` | VDA 5050 2.x conformance suite for any robot, and raw checks |
| `ros2/` | The optional ROS 2 robot: Dockerfile, launch, Nav2 parameters, generated warehouse map |
| `examples/` | An example fleet manager and the scenario that tests it |
| `site/` | The public front page, published by GitHub Pages ([pages.yml](.github/workflows/pages.yml)) |
| `cli/`, `scenarios/` | `actunode test`, the scenario runner; scenario files |
| `contracts/` | Shared fixtures that tie backend and frontend (and simulator) message shapes |
| `tests/e2e`, `tests/load`, `tests/demo` | End-to-end tests, load test, demo recorder |
| `docs/` | Architecture, decisions, protocol notes, progress |

## Project status

**v0.4.1 (15 November 2026)** is a security and fix release: images built with Debian's latest security updates
(two zlib CVEs), the ROS 2 robot built from InOrbit's code now that all five of ActuNode's conformance fixes are
merged upstream, and a keyboard-focus fix in the session list.

**v0.4.0 (24 October 2026)** makes ActuNode runnable as a shared online service: single sign-on for labs, a
control plane with GitHub and Google sign-in, one isolated lab per workspace behind a TLS edge (MQTT routed by
SNI), idle labs that sleep and wake, backups with a tested restore, alerts and abuse limits
([docs/HOSTED_SERVICE.md](docs/HOSTED_SERVICE.md)); the lab's screens follow the design brief and the
accessibility review. It is an invite-only beta, built and tested but not live yet.

**v0.3.0 (17 October 2026)** closes the full audit: one web login per person with viewer and operator roles and
an audit trail of who changed what; Prometheus metrics, including the broker's own load; published multi-architecture
images with provenance; fixes for every conformance failure of the ROS 2 robot, proposed upstream as pull requests (all five merged by
InOrbit by 14 November);
scenario checks scoped to one robot for shared labs.

**v0.2.0 (16 October 2026)** completed Phase 2 of the plan ([docs/PLAN.md](docs/PLAN.md)): scenario tests with timing
and message expectations, in CI through a Docker runner; testing an outside fleet manager; site capture import; a
real ROS 2 robot stack (Nav2 behind InOrbit's open-source VDA 5050 connector) and a VDA 5050 conformance suite for
any robot; a failure catalogue, scenario gallery and message-flow walkthroughs; a full audit of every component
([docs/AUDIT_2026-10-14.md](docs/AUDIT_2026-10-14.md)). v0.1.0 (13 October) was Phase 1: the lab itself.

What we do not know yet is how teams use it on real projects: user conversations decide what comes next. What
is stable between 0.x releases: [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md). Detailed status and measurements:
[docs/PROGRESS.md](docs/PROGRESS.md); changes: [CHANGELOG.md](CHANGELOG.md).

## Documentation

| Document | What it covers |
|---|---|
| [Product specification](docs/product/README.md) | PRD, technical requirements, app flow, UI/UX brief, backend schema and implementation plan |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, topics, API, WebSocket events, session format, configuration, tests |
| [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) | From clone to a first passing scenario |
| [docs/CONNECT_YOUR_ROBOT.md](docs/CONNECT_YOUR_ROBOT.md) | Bring your robot into the lab; the conformance suite |
| [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) | What stays stable between 0.x releases |
| [docs/TRIAGE.md](docs/TRIAGE.md) | Reporting a problem; how issues are handled |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Why things are built the way they are (D-1 to D-68) |
| [docs/VDA5050_NOTES.md](docs/VDA5050_NOTES.md) | Protocol notes and validator rules |
| [docs/research/VDA5050_3_0.md](docs/research/VDA5050_3_0.md) | VDA 5050 3.0 compared with 2.1 |
| [docs/DEMO.md](docs/DEMO.md) | 3-minute demo script and the automated recorder |
| [docs/PROGRESS.md](docs/PROGRESS.md) | Schedule, verification status, session log |
| [CHANGELOG.md](CHANGELOG.md) | Changes |

## License

Apache License 2.0, see [LICENSE](LICENSE). The vendored official VDA 5050 JSON schemas
(`backend/app/schemas/vda5050-*`) are MIT-licensed by the Verband der Automobilindustrie; see
[NOTICE](NOTICE) and the `LICENSE.txt` in each schema folder.

## Security

Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md), not in public issues.
