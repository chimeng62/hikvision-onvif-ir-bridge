# Implementation Plan: Hikvision ONVIF-to-ISAPI Bridge (v2)

This document is the build plan for an AI coding assistant. It contains **no code on purpose**: the implementer decides the code, this plan decides behavior, order, and acceptance criteria.

Work **one stage at a time**. Do not start a stage until the previous one meets its acceptance criteria. After each stage, tick its box in the progress checklist at the bottom and write a short note on what was done, how it was tested, and anything left unresolved.

---

## 1. Project Goal

Frigate NVR cannot toggle things like the IR illuminator on Hikvision cameras, because that is only available through Hikvision's proprietary **ISAPI**, not through ONVIF. This app is a **mock ONVIF server** that Frigate connects to as if it were a PTZ camera. It translates Frigate's ONVIF SOAP requests into HTTP Digest-authenticated ISAPI XML calls to the real cameras.

**Real-world driver:** the cameras are inside a swiftlet house. Red IR light scares the birds, so IR must be on only when someone is actually looking. The IR ON / IR OFF presets (tokens `98` / `99`) are the core use case and must keep working through every stage. **Fail-safe-off:** whenever something goes wrong, the preferred end state is IR off.

### Known environment

| Item | Value |
| :--- | :--- |
| Frigate | `192.168.0.104:5000` (Docker Compose / Dockge in a Proxmox LXC) |
| Bridge (current prototype) | Windows desktop `192.168.0.174:8000`; later Docker alongside Frigate |
| Camera (example) | Hikvision at `192.168.0.4` |
| Working IR endpoint | `PUT /ISAPI/Image/channels/{channel}/supplementLight`, `<supplementLightMode>` = `irLight` or `close` |
| Prototype to preserve behavior from | `onvif_isapi_bridge.py` (keep a copy in `legacy/`) |

> **Important:** An earlier note suggested `/ISAPI/Image/channels/{channel}/ircutFilter` as an example for IR. That endpoint controls the **day/night IR-cut filter**, not the IR LEDs. The proven path for LEDs is `supplementLight`. The seeded `98` / `99` actions must use `supplementLight`.

---

## 2. Core Architecture

- **Single port, username-based routing.** One server on `0.0.0.0:8000`. Frigate's `onvif:` block only has `host`, `port`, `user`, `password`, so each camera is identified by the WS-Security `<Username>` in the SOAP header. One virtual username equals one real camera.
- **Data-driven.** Adding a camera or a new ISAPI function must require **zero code changes**, only data (via the UI or the JSON file).
- **One execution engine.** ONVIF requests from Frigate and test clicks from the Web UI must go through the same code path to the camera, so what you test in the UI is exactly what Frigate gets.
- **Paths on the one port:**
  - ONVIF endpoints under `/onvif/...`
  - REST API under `/api/...`
  - Web UI static files under `/ui/...` (root redirects there)
- **Tech stack:**
  - Python, **FastAPI + uvicorn** (recommended: async, simple Server-Sent Events for the live log). Flask is acceptable if the implementer has a strong reason; record the decision.
  - HTTP client to cameras with Digest auth (httpx's digest support is a good fit).
  - `defusedxml` (or equivalent) for parsing incoming SOAP. Never parse untrusted XML with plain stdlib settings.
  - Frontend: **plain HTML, CSS and vanilla JS.** No build step, no framework, and **no CDN dependencies** (the LAN may be offline; vendor any asset locally).
- **Must run on Windows and in Docker** with the same code.

### Suggested layout (adjust if justified)

```text
app/
  main.py            # entrypoint, wiring
  settings.py        # runtime settings (env vars), not camera data
  store/             # models, JSON repository, seed data, validation
  onvif/             # soap parsing, ws-security, routing, faults, handlers (device, media, ptz)
  isapi/             # http client, action engine, ptz translation, templating
  events/            # event bus, ring buffer, SSE stream
  status/            # reachability poller, last-frigate-request tracker
  api/               # REST routers for UI
  web/static/        # index.html, app.js, style.css
tests/
  fake_camera/       # fake Hikvision ISAPI server (digest auth, fault injection)
  fixtures/          # captured SOAP requests
legacy/
  onvif_isapi_bridge.py
docs/
data/                # runtime config.json (gitignored)
```

---

## 3. Data Model

Storage: a single **JSON file** (`data/config.json`), written atomically (write temp file then rename) under a lock, with a `schema_version`. Put it behind a repository interface so SQLite could replace it later without touching callers. JSON is recommended because it is human-editable and easy to back up.

```text
config.json
  schema_version
  settings            (optional: advertised_host, log_buffer_size, poll_interval, ...)
  cameras             (dict keyed by virtual ONVIF username)
  custom_actions      (dict keyed by ONVIF preset token, as a string)
```

### `cameras` (key = virtual ONVIF username, e.g. `cam_front`)

| Field | Required | Default | Notes |
| :--- | :--- | :--- | :--- |
| `name` | yes | | Display name |
| `ip` | yes | | Real Hikvision IP or hostname |
| `port` | no | `80` | Real camera HTTP port |
| `real_user` | yes | | Camera ISAPI user |
| `real_pass` | yes | | Camera ISAPI password |
| `channel` | no | `1` | Substituted into `{channel}` |
| `onvif_pass` | yes\* | | Virtual password Frigate uses; needed to validate the WS-Security digest. \*If left empty, route by username only and show a UI warning |

Optional extras are allowed only if a JSON file without them is still valid (everything has a default). Suggested: `scheme` (`http`/`https`), `timeout_seconds`, and `actions` (a list of preset tokens this camera exposes; default is all). The `actions` field is the "link" between the two dictionaries.

### `custom_actions` (key = preset token, e.g. `"98"`)

| Field | Required | Notes |
| :--- | :--- | :--- |
| `label` | yes | Name shown in Frigate's preset list and UI buttons |
| `http_method` | yes | `PUT`, `POST` or `GET` |
| `isapi_path` | yes | Supports `{channel}`; must start with `/ISAPI/` |
| `xml_payload` | for PUT/POST | Supports `{channel}`; must be well-formed XML |

**Seed data (first run only):**

| Token | Label | Method | Path | Payload |
| :--- | :--- | :--- | :--- | :--- |
| `98` | `IR ON` | `PUT` | `/ISAPI/Image/channels/{channel}/supplementLight` | `SupplementLight` with `supplementLightMode=irLight`, mixed-light mode `auto`, white `50`, IR brightness `100` (same as the prototype) |
| `99` | `IR OFF` | `PUT` | same | same but `supplementLightMode=close` |

**Validation rules:** unique tokens; template substitution is a plain placeholder replace for `{channel}` only (never a general format engine, because XML contains braces); the path must never contain a scheme or host, so requests can only reach the camera's own IP.

**Secrets:** `real_pass` and `onvif_pass` must be stored in plaintext (both are needed to authenticate), so the file is sensitive. REST responses must **never return passwords**; the UI shows them as write-only ("leave blank to keep").

---

## 4. Execution Rules

1. **`GotoPreset(token)`:** if the token is a key in `custom_actions`, run that custom action. Otherwise treat the token as a real camera preset and call `PUT /ISAPI/PTZCtrl/channels/{channel}/presets/{preset_id}/goto`. A custom action wins when both exist.
2. **`ContinuousMove` / `Stop`:** translate to Hikvision ISAPI PTZ continuous control. ONVIF velocities are -1..1 and Hikvision's range is -100..100, so scale them. Stop sends zeros.
3. **Failures:** an ISAPI error must be reported back to Frigate as a proper SOAP Fault, not as success (the prototype always answered success; this is a deliberate change).
4. **Retries:** retry only timeouts, connection errors and 5xx, with short capped backoff. Never retry 401/403. Never retry movement commands.
5. **Concurrency:** serialize commands per camera (never globally), so a stuck camera does not block the others. Every call has a hard timeout.
6. **Everything** that is received or sent produces a structured event (see Stage 5).

---

## 5. Stages

### Stage 0: Scaffold, decisions, and test harness

**Goal:** Safe ground to build on.

**Deliverables**
- Repository layout, dependency file, `.gitignore` (must ignore `data/`, `.env`, and any file holding credentials), `legacy/` containing the prototype.
- A **fake Hikvision ISAPI server** for tests: HTTP Digest auth, `GET`/`PUT` on `supplementLight`, `GET /ISAPI/System/status`, PTZ continuous and preset-goto endpoints, plus switches to inject: timeout, 500, 401, slow response, unsupported-endpoint (404 / `notSupport`).
- A way to run the app against the fake camera.
- Capture real SOAP request samples as fixtures (the prototype already logs operation names; use it against Frigate and save the raw requests).
- A short `docs/DECISIONS.md` recording the framework choice and the open decisions in section 7.

**Acceptance**
- Tests run with one command and pass.
- No credentials are present anywhere in the repository. The prototype's hardcoded camera password must be removed from `legacy/`, and the real password should be rotated by the owner.

**Gotchas:** the implementing AI has no access to a real camera or Frigate. The fake camera is its only way to verify ISAPI behavior, so make it faithful.

---

### Stage 1: Data model, storage, and REST CRUD (no UI yet)

**Goal:** Cameras and custom actions can be created, edited, deleted and persisted.

**Deliverables**
- Models and validation per section 3.
- JSON repository with atomic writes, schema version, first-run seeding of `98` / `99`, and safe handling of a missing or corrupt file (never silently wipe data; keep a backup of the corrupt file and refuse to start with a clear message).
- REST endpoints for list/create/update/delete of cameras and custom actions. Passwords are write-only. An update with a blank password keeps the existing one.
- Changing a camera's virtual username is treated as delete + create (or supported explicitly) with no dangling references.

**Acceptance**
- Unit tests for validation (bad path, bad XML, duplicate token, missing fields), persistence across restart, and secrets never appearing in any response or log.

---

### Stage 2: ONVIF SOAP core, auth, and routing

**Goal:** Frigate can connect, authenticate, and discover a camera. Parity with the prototype's discovery behavior.

**Deliverables**
- Safe SOAP parsing: extract operation name, `MessageID`, and WS-Security `UsernameToken` (`Username`, `Password` with its `Type`, `Nonce`, `Created`).
- **Digest validation:** `PasswordDigest = Base64( SHA-1( raw nonce bytes + Created + password ) )` where the nonce is Base64-decoded first. Also accept `PasswordText`. Skip strict `Created` freshness checks or make the tolerance very generous and configurable, because Frigate users enable `ignore_time_mismatch`; the digest check is what matters.
- **Routing:** username maps to a camera. Unknown user or bad digest returns a SOAP 1.2 Fault with a `NotAuthorized` subcode, and an event is logged.
- **Unauthenticated allowlist:** a small configurable set of operations (at least `GetSystemDateAndTime`) must work without a header, because ONVIF clients call it before authenticating.
- **Handlers:** device service, media service, PTZ service, covering every operation Frigate's ONVIF client actually calls. Verify the exact list by reading Frigate's ONVIF code and by replaying the Stage 0 fixtures. Unknown operations return a valid empty response, not an error, as the prototype does.
- Per-camera responses: profile and PTZ configuration tokens, stream URI built from the camera's real IP, `GetPresets` listing the camera's custom actions (token + label).
- **Advertised addresses (`XAddr`)** are built from the request's `Host` header, with an optional `advertised_host` setting as override. A wrong value breaks Frigate's follow-up calls, especially under Docker.
- `GetSystemDateAndTime` returns correct UTC.

**Acceptance**
- Integration test using the same ONVIF client library Frigate uses (verify in Frigate's requirements; likely `onvif-zeep` / `onvif-zeep-async`) connects to the bridge as two different virtual users and sees two different cameras and preset lists.
- Wrong password and unknown user are rejected with a Fault.

**Gotchas**
- Frigate decides which PTZ controls to show based on what `GetNodes`, `GetConfigurationOptions` and `GetServiceCapabilities` advertise. The prototype returned an empty supported-spaces element; check whether directional and zoom controls need real advertised spaces.
- The old prototype's discovery responses are a useful reference but were minimal; do not copy gaps.

---

### Stage 3: ISAPI client and action engine

**Goal:** A single trustworthy path from "run action X on camera Y" to the real camera.

**Deliverables**
- Async Digest-authenticated client built from each camera's `ip`, `port`, `scheme`, `real_user`, `real_pass`.
- Template rendering for `{channel}` in path and payload.
- Engine implementing execution rules 1, 3, 4, 5 and 6 of section 4: custom-action-first `GotoPreset`, fallback to real preset goto, per-camera serialization, timeouts, retry policy, error mapping (unreachable, auth rejected, non-2xx with the ISAPI `statusString` extracted when present).
- `GotoPreset` returns a SOAP Fault on failure, success otherwise.
- Every action goes through one function, usable by both the ONVIF handlers and the REST API (for the UI).

**Acceptance**
- With the fake camera: `98` and `99` send **byte-for-byte the same request path and body** as the prototype did. All fault-injection modes produce the specified outcome. A slow camera A does not delay camera B.
- A real-preset token (for example `1`) hits the preset goto endpoint.

**Gotchas:** an overly slow synchronous call can make Frigate give up. Keep the total time budget per action small (a few seconds) and document it.

---

### Stage 4: Standard PTZ translation

**Goal:** Frigate's PTZ controls work on cameras that have PTZ.

**Deliverables**
- `ContinuousMove` and `Stop` mapped to ISAPI continuous PTZ control, with velocity scaling and clamping.
- **Safety auto-stop:** if a move is started and no `Stop` arrives within a short timeout (and honoring ONVIF's requested timeout if provided), send a stop. A lost `Stop` must never leave a camera panning.
- `GetStatus`, `GetConfigurationOptions` and related PTZ discovery completed so Frigate's UI enables the right controls.
- Cameras without PTZ: the ISAPI "not supported" response is mapped to a clean Fault and a clear log message, not a crash.
- Optional: `RelativeMove` mapped to a short continuous pulse, only if Frigate needs it.

**Acceptance**
- Tests against the fake camera for scaling, stop, auto-stop, and unsupported PTZ.

---

### Stage 5: Event bus, translation log, and status tracking (backend)

**Goal:** Everything the UI needs for visibility, still without a UI.

**Deliverables**
- **Event bus** with an in-memory ring buffer (configurable size, default a few hundred). Each ONVIF request produces an event with a correlation ID, timestamp, source (`frigate` or `ui`), matched virtual username and camera name, SOAP action, and auth result. Each outgoing ISAPI call attaches to the same correlation ID with method, path, status code, latency, and a truncated response snippet.
- **Redaction (mandatory):** no passwords, Authorization headers, nonces or digests ever in events or logs.
- **SSE endpoint** that streams new events to the browser, with resume support, plus an endpoint returning recent history.
- **Frigate-last-seen tracker:** per camera, the timestamp and SOAP action of the last request (kept in memory, optionally persisted).
- **Reachability checker:** `GET /ISAPI/System/status` per camera, with a short timeout. States: `reachable`, `auth_failed` (HTTP 401, camera up but credentials wrong), `unreachable`, `unknown`. Treat any non-auth HTTP response as reachable, and fall back to a device-info endpoint if status is unsupported on some firmware. Poll only while at least one UI client is connected, with limited concurrency, and expose an on-demand check.
- Console logging at a sane level, with the noisy `GetSystemDateAndTime` suppressible.

**Acceptance**
- Tests show that an ONVIF call produces linked events, secrets never appear, the buffer is bounded, and the reachability states match fake-camera scenarios.

---

### Stage 6: Web UI shell and camera management

**Goal:** Add, edit and delete cameras from the browser.

**Deliverables**
- Static page served under `/ui/`, responsive, no build step, no CDN.
- Camera cards listing all cameras with the form to add or edit: Virtual Username, Virtual Password, Camera Name, Real IP, Port, Real Username, Real Password, Channel. Delete requires confirmation. Passwords are write-only.
- **"Copy Frigate YAML"** on each card, producing the exact `onvif:` snippet: `host` (the address of the bridge as seen from Frigate, defaulting to the browser's current host and overridable via the `advertised_host` setting), `port: 8000`, the virtual `user` and `password`, and `ignore_time_mismatch: true`. Handle clipboard failure with a visible fallback (select-all text box).

**Acceptance**
- Manual test script in `docs/` plus an automated API-level test. Created cameras survive a restart and appear in Frigate's discovery (Stage 2 integration test).

---

### Stage 7: Custom action builder, quick triggers, and PTZ pad

**Goal:** Everything testable from the UI without Frigate.

**Deliverables**
- Custom-action manager: preset number (token), label, HTTP method, ISAPI path with `{channel}` hint, XML payload editor. Save-time validation shows clear errors. Pre-seeded `98` / `99` are editable and can be reset to defaults.
- **Dynamic quick-trigger buttons:** each camera card renders one button per defined action (respecting the optional per-camera `actions` list), generated from data, not hardcoded.
- **PTZ pad:** Up / Down / Left / Right / Zoom in / Zoom out. Press-and-hold moves; release sends Stop. Also stop on pointer leave, window blur and page hide, so a move never sticks.
- Each trigger shows an inline result (success, or the error with the ISAPI status). All UI-originated commands go through the same engine as Frigate and are tagged `source=ui` in the log.
- Hide or disable the PTZ pad for cameras that report no PTZ support.

**Acceptance**
- Adding a new action in the UI makes its button appear and its preset show up in `GetPresets` with no restart and no code change.

---

### Stage 8: Status indicators and live translation log (UI)

**Goal:** Visibility in the browser.

**Deliverables**
- Per camera: **Last Frigate Request** (timestamp and SOAP action; show relative time and a clear "never" state; make clear that Frigate's ONVIF is stateless, so idle does not mean broken) and a **reachability badge** (reachable / auth failed / unreachable / unknown) with a manual re-check.
- **Live log viewer** fed by SSE: timestamp, source, matched virtual username and camera, SOAP action, then the outgoing ISAPI method, path and response code (`200`, `401`, ...), with latency. Expandable rows for truncated request and response bodies, colored status, filter by camera, filter by source, hide noisy ops, pause/resume, clear view, auto-reconnect.
- Newly connected browsers get the recent history first, then live events.

**Acceptance**
- Triggering preset `98` from Frigate or the UI shows an incoming `GotoPreset` row linked to an outgoing `PUT` row with its status code, and the camera card's last-request time updates.

---

### Stage 9: Hardening and security

**Goal:** Safe on a LAN, with sensitive credentials and the power to send arbitrary camera commands.

**Deliverables**
- **UI/API authentication** (simple admin password or token configured through an environment variable). The ONVIF endpoints are unaffected because they use WS-Security. Refuse to expose the config UI without it unless explicitly disabled.
- **Dangerous-path guard:** custom actions are effectively arbitrary camera commands. Saving an action whose path matches destructive endpoints (factory reset, reboot, format, user or security management, firmware) requires an explicit confirmation flag in the UI and a log note.
- Strict path validation (must be a relative `/ISAPI/...` path), body size limits on SOAP and API requests, and basic rate limiting on auth failures.
- Optional nonce replay cache for the WS-Security digest.
- Audit of logs, events, API responses and error pages for leaked secrets. File permissions for `data/config.json` documented.
- A clear statement in the docs: do not expose port 8000 to the internet.

**Acceptance**
- Tests for auth on the REST API, rejection of absolute URLs or traversal in `isapi_path`, and the dangerous-path guard.

---

### Stage 10: Packaging, deployment, and documentation

**Goal:** Run unattended on Windows and next to Frigate in Dockge.

**Deliverables**
- Environment-variable settings: bind address, port, data directory, admin credentials, advertised host, log buffer size. No interactive prompts anywhere.
- Dockerfile and Compose file suitable for Dockge, with a persistent volume for `data/`, a healthcheck, a restart policy, and a timezone setting (Cambodia is UTC+7).
- Single process with multiple threads or an async loop. Do **not** use multiple worker processes, because event buffers and per-camera locks live in memory.
- A Windows run instruction (including the firewall rule for TCP 8000).
- Updated README: architecture, data model reference, seeded presets table, UI tour, Frigate `onvif:` example per camera, troubleshooting, migration steps from the prototype.
- A health endpoint.

**Acceptance**
- Fresh clone to working container with the documented steps only. Restart keeps cameras and actions.

**Gotcha:** Frigate runs in an LXC. Confirm the bridge's published address and port are reachable from there and that the advertised host in `XAddr` is correct.

---

### Stage 11 (optional): Safety and quality enhancements

Do these only after Stage 10, one at a time, each behind its own tests.

1. **Auto-revert (recommended for the swiftlet house).** Optional per-action fields: after N seconds run another action (e.g. `98` auto-reverts with `99`). A new trigger restarts the timer, the revert uses retries, a failed revert is retried and logged loudly, and on startup the bridge reads IR state and applies a configurable policy (turn off or re-arm). A timer is lost if the bridge crashes; document this honestly.
2. **Read-modify-write actions.** Optional flag so an action does a `GET` first and only changes the elements given in the payload, preserving other fields (such as brightness values) instead of overwriting them. If the `GET` fails, OFF-type actions may fall back to the static payload; ON-type actions fail.
3. **Import real presets.** Optionally merge the camera's real presets into `GetPresets` (cached), with custom actions winning token conflicts.
4. **Time-window guard.** Optional "allowed hours" for specific actions (such as IR ON), with manual override from the UI.
5. **HTTP trigger endpoints** for Home Assistant (token protected) reusing the same engine.
6. **Config import/export** from the UI.

---

## 6. Cross-Cutting Rules

- **Preset `98` / `99` regression:** the IR flow must keep working after every stage. Keep a standing test for it.
- No secrets in source, logs, events, API responses, or error messages.
- Every outgoing call has a timeout; no unbounded waits.
- Never block the event loop with synchronous network calls.
- Prefer small, reviewable changes; do not refactor unrelated code in a stage.
- Handle malformed, empty and oversized SOAP bodies without crashing.
- Each stage updates docs and tests.

## 7. Open Decisions (owner to confirm; record answers in `docs/DECISIONS.md`)

1. **Failure reporting to Frigate:** default is a SOAP Fault when the camera call fails. Verify how Frigate's UI reacts; the owner may prefer silent success with a log entry.
2. **Empty `onvif_pass`:** allow username-only routing (with UI warning), or require a password?
3. **Auto-revert default delay** (Stage 11), and whether startup should turn IR off immediately or re-arm the timer.
4. **Storage:** JSON (recommended) or SQLite.
5. **UI scope:** same port with authentication (planned), or a separate port for the UI.

---

## 8. Progress Checklist

- [x] Stage 0: Scaffold, decisions, test harness
- [x] Stage 1: Data model, storage, REST CRUD
- [x] Stage 2: ONVIF SOAP core, auth, routing
- [x] Stage 3: ISAPI client and action engine
- [x] Stage 4: Standard PTZ translation
- [x] Stage 5: Event bus, translation log, status (backend)
- [x] Stage 6: Web UI shell and camera management
- [x] Stage 7: Custom action builder, quick triggers, PTZ pad
- [x] Stage 8: Status indicators and live log (UI)
- [ ] Stage 9: Hardening and security
- [ ] Stage 10: Packaging, deployment, documentation
- [ ] Stage 11: Optional enhancements

### Stage notes

_(The implementer adds a dated note here after each stage.)_

**2026-12-13 - Stage 0:** Added the FastAPI scaffold, repository layout,
dependency/test configuration, a digest-auth fake Hikvision ISAPI server with
fault-injection switches, runnable uvicorn commands, fixture guidance, and
`docs/DECISIONS.md`. Verified with `py -m pytest`. Real Frigate SOAP captures
remain open because the real camera and Frigate were not available.

**2026-12-13 - Stage 1:** Added Pydantic camera/action models, atomic JSON
persistence with corrupt-file backups, first-run `98` / `99` seeding, and REST
CRUD endpoints. Password values are never returned. Verified with
`py -m pytest`: 13 tests passed.

**2026-12-13 - Stage 2:** Added SOAP parsing, WS-Security routing and
authentication, discovery responses, preset filtering, and SOAP Fault handling.
Verified with `py -m pytest`: 16 tests passed.

**2026-12-13 - Stage 3 / 4:** Added async HTTP Digest ISAPI execution, custom
action-first preset routing, real preset fallback, per-camera locking, capped
retries, ISAPI fault mapping, ContinuousMove/Stop scaling, PTZ discovery
responses, and auto-stop. Verified with `py -m pytest`: 23 tests passed.

**2026-12-13 - Stage 5 / 6:** Added the bounded redacted event bus, SSE/history
endpoints, Frigate-last-seen and reachability tracking, and a responsive plain
HTML/CSS/JavaScript camera management UI. Verified with `py -m pytest`: 26 tests
passed.

**2026-12-13 - Stage 7 / 8:** Added dynamic custom-action management, IR preset
reset, quick-trigger buttons, press-and-hold PTZ controls, status badges,
Frigate-last-seen display, SSE live log, history, filters, pause, and clear
controls. Verified with `py -m pytest`: 29 tests passed.

**2026-12-13 - Stage 2:** Added hardened SOAP parsing, WS-Security digest/text
authentication, per-camera routing, device/media/PTZ discovery responses,
advertised XAddr construction, UTC date-time, per-camera preset filtering,
PTZ supported-space discovery, and SOAP Faults for malformed or unauthorized
requests. Verified with `py -m pytest`: 16 tests passed.
