# Hikvision ONVIF-to-ISAPI Bridge

A single-process FastAPI bridge that lets Frigate NVR control Hikvision ISAPI
features through a mock ONVIF/PTZ interface.

The primary use case is switching IR illumination in a swiftlet house:

- Frigate preset `98` -> Hikvision IR ON
- Frigate preset `99` -> Hikvision IR OFF

For a full architecture and maintenance guide, read [TAKEOVER_GUIDE.md](TAKEOVER_GUIDE.md).

## Current status

Stages 0-8 are implemented:

- Camera and configuration management
- ONVIF discovery and WS-Security routing
- Hikvision HTTP Digest ISAPI client
- IR ON/OFF read-modify-write
- Standard PTZ backend
- Reachability and Frigate-last-seen status
- Event history and SSE translation log
- Compact dark Web UI

Stage 9 hardening and Stage 10 packaging are not complete.

The custom-action editor and UI PTZ pad were intentionally removed. Presets
`98` and `99` are code-defined supported actions. The UI remains a compact
camera-management and monitoring dashboard.

## IR behavior

When preset `98` or `99` executes, the bridge:

1. Sends `GET /ISAPI/Image/channels/{channel}/supplementLight`.
2. Parses the returned `SupplementLight` XML.
3. Changes only `supplementLightMode` to `irLight` or `close`.
4. Sends the modified XML with `PUT`.

Other fields, such as mixed-light mode and brightness values, remain as
returned by the camera. The bridge does not fall back to a static full payload
when the GET fails.

## Run the bridge

```powershell
py -m pip install -r requirements.txt
py -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open:

- UI: `http://127.0.0.1:8000/ui/`
- Health: `http://127.0.0.1:8000/api/health`
- API docs: `http://127.0.0.1:8000/docs`

Do not run duplicate uvicorn instances on port `8000`.

## Run tests

```powershell
py -m pytest
```

The current suite contains 29 passing tests.

Run a fake Hikvision camera:

```powershell
py -m uvicorn tests.fake_camera.fake_camera:app --host 127.0.0.1 --port 8010
```

Windows combined runner:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_fake.ps1
```

## Camera routing

The virtual ONVIF username is the routing key:

```text
Frigate onvif.user = "admin"
                 -> data/config.json cameras["admin"]
                 -> real camera IP and ISAPI credentials
```

The camera display name is only UI text. It is not used for routing.

Each camera also stores:

- Real IP/hostname
- Real HTTP port
- Real ISAPI username/password
- Channel
- Optional virtual ONVIF password

An empty `onvif_pass` enables username-only routing. Camera names, IP addresses,
and camera/virtual credentials are managed through the UI or REST API.

See [Frigate testing instructions](docs/FRIGATE_TEST.md).

## Frigate example

```yaml
onvif:
  host: 192.168.0.174
  port: 8000
  user: admin
  password: <nonempty-placeholder>
  ignore_time_mismatch: true
```

If `onvif_pass` is blank, the password field may contain any nonempty value
because the bridge routes by username. The ISAPI username/password remain
separate camera credentials.

Frigate should discover:

- Profile `Profile_1`
- PTZ configuration `PTZCfg_1`
- Preset `98` — IR ON
- Preset `99` — IR OFF

## Web UI

The UI provides:

- Compact camera cards
- Add/edit/delete cameras
- Frigate YAML copy button with hover preview
- IR ON/OFF quick buttons
- Reachability and last-Frigate-request status
- A compact live translation log
- Source/camera filters, pause, and clear controls
- A "How it works" system-flow dialog

There is currently no UI authentication. Do not expose port `8000` to the
internet; keep it on the trusted LAN until Stage 9 hardening is implemented.

## Security

- `data/config.json` is gitignored and contains plaintext credentials.
- Never commit passwords or put them in fixtures, logs, events, or screenshots.
- Use the UI/API only on a trusted LAN until authentication is added.
- Secrets shown in older chat, terminal history, or documentation should be
  rotated.
- Port `8000` must not be exposed to the public internet.

## Project files

- `app/main.py` - application startup and route mounting
- `app/onvif/routes.py` - ONVIF SOAP handlers
- `app/isapi/engine.py` - ISAPI execution and IR read-modify-write
- `app/store/repository.py` - JSON persistence and seed data
- `app/events/bus.py` - bounded event history and SSE
- `app/web/static/` - plain HTML/CSS/JavaScript UI
- `legacy/onvif_isapi_bridge.py` - original prototype reference
- `IMPLEMENTATION_PLAN.md` - stage plan and checklist
- `TAKEOVER_GUIDE.md` - comprehensive maintainer handoff
