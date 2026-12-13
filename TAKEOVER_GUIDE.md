# Takeover Guide: Hikvision ONVIF-to-ISAPI Bridge

This guide is for another AI assistant or maintainer taking over this repository.
Read this file, `IMPLEMENTATION_PLAN.md`, and `copilot-instructions.md` before
making changes.

## 1. Project purpose

This is a single-process Python/FastAPI mock ONVIF server used by Frigate NVR.

The intended flow is:

```text
Frigate
  -> ONVIF SOAP on bridge:8000
  -> bridge routes by WS-Security <Username>
  -> bridge reads camera config from data/config.json
  -> bridge sends authenticated Hikvision ISAPI HTTP requests
  -> real Hikvision camera
```

The primary use case is controlling red IR illumination inside a swiftlet house.

- Preset `98` means IR ON.
- Preset `99` means IR OFF.
- IR actions use `/ISAPI/Image/channels/{channel}/supplementLight`.
- The bridge reads the current SupplementLight XML and changes only
  `supplementLightMode`; it does not overwrite other SupplementLight fields.

The design goal is fail-safe-off: on failures, prefer leaving IR off.

## 2. Current implementation state

Stages 0 through 8 are marked complete in `IMPLEMENTATION_PLAN.md`.

Stages 9, 10, and 11 remain incomplete.

Completed behavior includes:

- FastAPI and uvicorn application.
- Atomic JSON camera/action storage.
- Camera CRUD REST API.
- WS-Security SOAP parsing and routing.
- PasswordText and PasswordDigest support.
- ONVIF allowlist for `GetSystemDateAndTime`.
- Device, media, PTZ discovery, profile, stream URI, and preset responses.
- Per-camera ISAPI Digest HTTP client.
- Custom-action-first `GotoPreset`.
- Real camera preset fallback.
- Per-camera locks.
- Capped retries for timeout, connection, and 5xx failures.
- ContinuousMove, Stop, scaling, and auto-stop backend.
- Reachability and Frigate-last-seen status.
- In-memory event ring buffer and SSE history.
- Plain HTML/CSS/vanilla JavaScript UI.
- Compact camera cards, read-only 98/99 action catalog, live log, and
  "How it works" flow dialog.
- Real Hikvision IR ON and IR OFF testing through UI/API/SOAP.

Recent UI decisions intentionally changed the original Stage 7 scope:

- There is no custom-action editor UI.
- There is no action reset UI.
- There is no PTZ pad in the bridge UI.
- Presets `98` and `99` are code/config-defined supported actions and are
  represented as read-only information in the UI.
- The PTZ backend remains implemented for Frigate; it was not removed.

Do not re-add a dynamic action editor or UI PTZ pad unless the owner explicitly
asks for it. The remaining plan stages still exist, but later work should be
treated separately.

## 3. Repository layout

```text
app/
  main.py               FastAPI app, lifespan, router mounting, static UI
  settings.py           Environment/runtime settings
  api/
    config.py           Camera/action/status REST endpoints
    visibility.py       Event history, SSE, reachability endpoints
  onvif/
    routes.py           ONVIF device/media/PTZ routes
    soap.py             Hardened XML parsing and SOAP/Fault envelopes
  isapi/
    engine.py           Digest HTTP client and one execution engine
    autostop.py         Per-camera move auto-stop tasks
  store/
    models.py           Pydantic camera/action validation
    repository.py       Atomic JSON repository and seed actions
  events/
    bus.py              In-memory bounded event bus
  status/
    tracker.py          Frigate last-seen and camera reachability
  web/static/
    index.html          UI shell and dialogs
    style.css           Dark compact UI
    app.js              Camera CRUD, actions, status, SSE log
tests/
  test_stage*.py        Stage-level unit/integration tests
  fake_camera/          FastAPI fake Hikvision server
  fixtures/             SOAP fixture guidance/material
legacy/
  onvif_isapi_bridge.py Original prototype, credential-free copy
docs/
  FRIGATE_TEST.md       Frigate validation procedure
  DECISIONS.md          Recorded decisions
data/
  config.json           Runtime secrets/config, gitignored
IMPLEMENTATION_PLAN.md Stage requirements and checklist
copilot-instructions.md Project rules
TAKEOVER_GUIDE.md      This handoff
```

## 4. Runtime entry points

Install dependencies:

```powershell
py -m pip install -r requirements.txt
```

Run tests:

```powershell
py -m pytest
```

Run the bridge:

```powershell
py -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open:

- UI: `http://127.0.0.1:8000/ui/`
- Health: `http://127.0.0.1:8000/api/health`
- OpenAPI: `http://127.0.0.1:8000/docs`

Run fake camera tests:

```powershell
py -m uvicorn tests.fake_camera.fake_camera:app --host 127.0.0.1 --port 8010
```

Windows combined runner:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_fake.ps1
```

Do not run duplicate uvicorn instances on port 8000.

## 5. Configuration model

Runtime storage is `data/config.json`, atomic-write JSON.

The file is gitignored. It contains plaintext ISAPI and virtual passwords.
Never copy values from this file into chat, logs, source, tests, docs, screenshots,
or commits.

Top-level structure:

```json
{
  "schema_version": 1,
  "settings": {},
  "cameras": {},
  "custom_actions": {}
}
```

Camera key:

- The top-level key under `cameras` is the virtual ONVIF username.
- Frigate's `onvif.user` must match this exact key.
- Camera display name is not the routing key.

Camera fields:

- `name`: UI display name.
- `ip`: real camera IP or hostname.
- `port`: real HTTP port, default `80`.
- `real_user`: camera ISAPI Digest username.
- `real_pass`: camera ISAPI Digest password.
- `channel`: ISAPI channel, default `1`.
- `scheme`: `http` or `https`, default `http`.
- `timeout_seconds`: outgoing call timeout, default `5.0`.
- `onvif_pass`: virtual WS-Security password.
- `actions`: optional list of preset tokens exposed for this camera.

Username-only routing:

- An empty `onvif_pass` allows routing solely by `<Username>`.
- Frigate still requires a password field syntactically; an arbitrary
  nonempty value is accepted when virtual-password validation is disabled.
- Unknown virtual usernames are rejected.

Custom action fields:

- `label`
- `http_method`: `PUT`, `POST`, or `GET`
- `isapi_path`: must begin `/ISAPI/`
- `xml_payload`: required for PUT/POST and validated as XML
- `requires_confirmation`: reserved for dangerous-action protection

## 6. Seeded IR actions

Preset `98`:

- Label: `IR ON`
- Method: `PUT`
- Path: `/ISAPI/Image/channels/{channel}/supplementLight`
- Desired mode: `irLight`

Preset `99`:

- Label: `IR OFF`
- Method: `PUT`
- Path: `/ISAPI/Image/channels/{channel}/supplementLight`
- Desired mode: `close`

IR execution is read-modify-write:

1. `GET` `/ISAPI/Image/channels/{channel}/supplementLight`.
2. Parse the returned `SupplementLight` XML.
3. Change only `supplementLightMode`.
4. Preserve all other existing XML elements and values.
5. `PUT` the merged XML.

Do not replace this with a static full XML payload. The real camera confirmed
that extra and brightness fields should be preserved.

Do not use `/ISAPI/Image/channels/{channel}/ircutFilter` for IR LEDs.
That endpoint controls the IR-cut filter/day-night mechanism, not the LEDs.

## 7. ONVIF behavior

ONVIF routes:

- `/onvif/device_service`
- `/onvif/media_service`
- `/onvif/ptz_service`

Important discovery requests:

- `GetSystemDateAndTime` is allowlisted.
- `GetCapabilities`
- `GetServices`
- `GetDeviceInformation`
- `GetVideoSources`
- `GetProfiles`
- `GetStreamUri`
- `GetPresets`
- `GetConfigurations`
- `GetNodes`
- `GetConfigurationOptions`
- `GetStatus`
- `GetServiceCapabilities`
- `GotoPreset`
- `ContinuousMove`
- `Stop`

The media profile must include:

- `VideoSourceConfiguration`
- `VideoEncoderConfiguration`
- `PTZConfiguration`

Frigate profile initialization previously failed when `GetProfiles` omitted
encoder configuration. Keep that complete profile response.

`XAddr` values use the request host unless `advertised_host` is configured.
Under Docker or LAN NAT, this setting is important.

## 8. ISAPI execution behavior

The execution engine is the same for:

- Frigate `GotoPreset`
- Frigate PTZ calls
- UI quick-trigger/API test calls

Core file:

- `app/isapi/engine.py`

Rules:

- Resolve virtual username to camera.
- Resolve custom preset token first.
- Otherwise call real preset goto endpoint.
- Serialize commands per camera.
- Use hard timeouts.
- Retry timeout, connection error, and 5xx.
- Never retry 401/403.
- Never retry movement commands.
- Movement has a 5-second UI backend auto-stop default.
- Unsupported PTZ maps to a clean SOAP Fault.

IR read-modify-write uses a GET and PUT in the same per-camera lock.

## 9. Event and status behavior

Event bus:

- In-memory bounded ring buffer.
- Default size comes from settings.
- SSE endpoint: `/api/events/stream`.
- History endpoint: `/api/events`.
- UI status endpoint: `/api/status`.

Events contain:

- Correlation ID.
- Timestamp.
- Source (`frigate` or `ui`).
- Username and camera name.
- SOAP action or ISAPI method/path.
- Status code.
- Latency.
- Optional redacted response/request snippets.

Never log or expose:

- `real_pass`
- `onvif_pass`
- Authorization headers
- WS-Security nonce/digest
- Passwords

Reachability:

- `reachable`
- `auth_failed`
- `unreachable`
- `unknown`

Reachability and Frigate-last-seen are in memory. Restart clears them.

## 10. UI behavior

Static UI location:

- `app/web/static/index.html`
- `app/web/static/style.css`
- `app/web/static/app.js`

Current UI sections:

- Compact camera cards.
- Add/edit/delete camera dialog.
- Copy Frigate YAML button.
- Native hover tooltip showing the YAML preview.
- Read-only supported-action list for presets `98` and `99`.
- IR ON/IR OFF quick buttons.
- Reachability badge and last Frigate request.
- Small console-style live translation log.
- Filters for camera/source, pause, clear, and hide date-time noise.
- "How it works" flow diagram and maintenance summary.

There is intentionally no UI action editor and no UI PTZ pad.

The UI has camera CRUD but currently has no authentication. This is a known
Stage 9 gap and should not be exposed outside the trusted LAN.

## 11. Frigate integration

Example virtual configuration:

```yaml
onvif:
  host: 192.168.0.174
  port: 8000
  user: admin
  password: <nonempty-placeholder>
  ignore_time_mismatch: true
```

The password value may be any nonempty value when `onvif_pass` is blank,
because username-only routing ignores the virtual password.

For two real cameras, create one virtual username per camera:

```text
Frigate user cam_front -> cameras["cam_front"] -> real camera A
Frigate user cam_back  -> cameras["cam_back"]  -> real camera B
```

`virtual username` is the routing key; `camera name` is only display text.

Frigate validation steps:

1. Reload or restart Frigate.
2. Watch for `GetCapabilities`, `GetProfiles`, and preset discovery.
3. Confirm Frigate lists presets `98` and `99`.
4. Trigger IR ON and verify a linked SOAP/GET/PUT event sequence.
5. Trigger IR OFF and verify the final setting is `close`.
6. Check bridge logs and `/api/events`.

If discovery fails, inspect `/api/events` and confirm:

- Virtual username exists.
- The virtual password matches, or `onvif_pass` is blank.
- `Host`/advertised address is reachable from Frigate.
- `GetProfiles` contains source, encoder, and PTZ configuration.

## 12. Testing

Run all tests:

```powershell
py -m pytest
```

As of the most recent validation, 29 tests pass.

Test areas:

- `test_stage1.py`: JSON persistence and validation.
- `test_stage2.py`: SOAP parsing, auth, routing, profiles.
- `test_stage34.py`: ISAPI actions, PTZ scaling, stop, retries.
- `test_stage56.py`: events, status, UI shell.
- `test_stage78.py`: compact UI and read-only actions.
- `tests/fake_camera/`: Digest auth and fault injection.

The fake camera supports fault modes:

- `timeout`
- `500`
- `401`
- `slow`
- `not-supported`

It is not a complete Hikvision emulator. Add responses only when a real Frigate
or camera behavior exposes a need.

Standing safety regression:

- Preset `98` reads current SupplementLight and PUTs `irLight`.
- Preset `99` reads current SupplementLight and PUTs `close`.
- Existing brightness, mixed-light, and extra fields remain unchanged.

## 13. Security and secret handling

Before source or repository sharing:

1. Rotate old Hikvision/Frigate passwords that appeared in chat or terminal history.
2. Remove credentials from `data/config.json` only if they must not be retained;
   backup that file first.
3. Never commit `data/config.json`.
4. Keep `.env` and credential-bearing files out of Git.
5. Never expose port 8000 to the public internet.
6. Restrict UI/API exposure to the trusted LAN.

Stage 9 is required before deployment hardening:

- REST/UI authentication.
- Audit/authorization for arbitrary API actions.
- Dangerous custom-action guard.
- Stricter body limits and rate limiting.
- File permissions for `data/config.json`.
- Secret-leak audit for logs/errors.
- Replay protection if needed.

Do not assume the current UI/API is safe from unauthorized LAN users.

## 14. Known gaps and risks

1. No UI/API authentication yet.
2. No Dockerfile or Compose package.
3. No Windows service/firewall setup in the repository.
4. SSE and event history are process-memory-only.
5. Reachability state resets on restart.
6. Auto-stop state is process-memory-only.
7. Custom action schema remains in the API/store, but there is no UI editor.
8. IR read-modify-write assumes valid XML and the
   `supplementLightMode` element in the response.
9. 401/403 GET failures stop IR execution because no existing state is overwritten.
10. Unsupported or malformed GET responses are not silently replaced with static
    XML; this is intentional fail-safe behavior.
11. The fake camera and real prototype are not ONVIF-zeep integration coverage.
12. Captured real Frigate SOAP fixtures are incomplete.

Do not silently add fallback static IR payloads after a failed GET. That could
overwrite camera settings.

## 15. Recommended next work

Implement in this order:

### Stage 9: hardening

1. Add UI/API authentication using an environment-configured admin password/token.
2. Keep `/onvif/*` unaffected.
3. Add dangerous-action confirmation checks.
4. Audit config/API responses and error bodies for secrets.
5. Add request-size limits and auth-failure throttling.
6. Document `data/config.json` permissions.

### Stage 10: packaging

1. Add Dockerfile and Docker Compose/Dockge configuration.
2. Mount `data/` persistently.
3. Add healthcheck and restart policy.
4. Set bind, port, advertised host, log size, timezone, and admin credential
   through environment variables.
5. Document Windows firewall and startup.
6. Run a fresh-clone/container restart test.

### Stage 11: optional

Only after Stage 10:

- Auto-revert/timer policy.
- Config import/export.
- Home Assistant HTTP triggers.
- Real preset merging.
- Time-window IR guard.
- Startup IR policy.

Ask the owner before changing failure reporting, UI authentication policy,
auto-revert defaults, or exposed network behavior.

## 16. Safe modification procedure

For every change:

1. Read `copilot-instructions.md`.
2. Work on one stage/item at a time.
3. Restate acceptance criteria before editing.
4. Preserve per-camera locking and async network calls.
5. Do not change multiple worker processes assumptions.
6. Use the repository interface instead of reading JSON directly in handlers.
7. Keep passwords out of event bodies and API responses.
8. Run the smallest targeted test first.
9. Run `py -m pytest`.
10. Run syntax checks for changed JavaScript/Python.
11. Update `IMPLEMENTATION_PLAN.md` and stage notes.
12. Smoke-test `/api/health`, `/ui/`, and the relevant ONVIF/ISAPI path.

Useful validation commands:

```powershell
py -m pytest
py -m compileall -q app tests
node --check app\web\static\app.js
py -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Smoke endpoints:

```powershell
curl.exe -sSf http://127.0.0.1:8000/api/health
curl.exe -sSf http://127.0.0.1:8000/api/cameras
curl.exe -sSf http://127.0.0.1:8000/api/actions
curl.exe -sSf http://127.0.0.1:8000/api/events
```

## 17. Immediate owner environment

The known live setup is:

- Bridge host: `192.168.0.174`
- Bridge port: `8000`
- Example real camera: `192.168.0.4`
- Virtual username: `admin`
- Frigate camera name: `hik_3346`
- Virtual password: username-only mode is supported and was used successfully.
- Channel: `1`
- Frigate is at `192.168.0.104:5000`

Do not copy real credentials from `data/config.json` into any output.

Live ONVIF discovery was observed with:

- `GetSystemDateAndTime`
- `GetCapabilities`
- `GetProfiles`
- Presets `98` and `99`

Live real-camera read-modify-write was verified for IR ON and IR OFF.

## 18. Handoff checklist

Before any next implementation, confirm:

- [ ] You have read this guide and `copilot-instructions.md`.
- [ ] You understand virtual username routing.
- [ ] You have not exposed or committed credentials.
- [ ] You know Stage 9 is next in the original plan.
- [ ] You will not reintroduce the removed action editor/PTZ UI without approval.
- [ ] You know IR uses GET then PUT and must preserve other SupplementLight fields.
- [ ] You will run the fake-camera tests.
- [ ] You will not expose port 8000 to the internet.
- [ ] You will ask for owner decisions on open security/UI questions.
