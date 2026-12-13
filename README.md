# Hikvision ONVIF-to-ISAPI Bridge

A single-process FastAPI bridge that lets Frigate NVR control Hikvision ISAPI
features through a mock ONVIF/PTZ interface.

The primary use case is switching IR illumination in a swiftlet house from Frigate NVR livestream via PTZ presets:

- Frigate preset `98` -> Hikvision IR ON
- Frigate preset `99` -> Hikvision IR OFF

For a full architecture and maintenance guide, read [TAKEOVER_GUIDE.md](TAKEOVER_GUIDE.md).

## Screenshots

**Dashboard & Live Translation Log**

![ONVIF IR Bridge Dashboard](docs/images/ui-dashboard.jpg)

**Camera Configuration & Live Frigate ONVIF Config Preview**

![Edit Camera Modal](docs/images/ui-edit-camera.png)

**How This Bridge Works**

![How This Bridge Works Dialog](docs/images/ui-how-it-works.png)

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

Stage 9 hardening is intentionally skipped (for trusted LAN / Tailscale-only deployments).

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

## Run with Docker / Dockge

### Option A: Pull prebuilt image in Dockge (recommended)

Create a new stack in **Dockge** LXC that also host the Frigate NVR and paste this `compose.yaml`:

```yaml
services:
  hikvision-onvif-ir-bridge:
    image: ghcr.io/chimeng62/hikvision-onvif-ir-bridge:latest
    container_name: hikvision-onvif-ir-bridge
    restart: unless-stopped
    ports:
      - "8000:8000"
    environment:
      TZ: Asia/Phnom_Penh
      DATA_DIR: /app/data
      LOG_BUFFER_SIZE: 500
    volumes:
      - ./data:/app/data
```

Then open `http://<host-ip>:8000/ui/` to add your cameras.

### Option B: Build locally from source

Docker files live in `docker/`:

```bash
docker compose -f docker/docker-compose.yml up -d --build
```

- `docker/docker-compose.yml` mounts `../data:/app/data` so `data/config.json` persists across rebuilds.
- Runs as a single `uvicorn` worker process on port `8000` (required for in-memory event history, status tracking, and per-camera locks).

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
Frigate onvif.user = "hik3346"
                 -> data/config.json cameras["hik3346"]
                 -> real camera IP and ISAPI credentials
```

In the Web UI, the **Virtual Username** is also used as the camera's display name
so it matches your Frigate NVR camera name 1-to-1. The UI configures
`onvif_pass` as blank (`""`) for username-only routing.

Each camera stores:

- Real IP/hostname
- Real HTTP port
- Real ISAPI username/password (`real_user`, `real_pass` — write-only in the UI/API)
- Channel

See [Frigate testing instructions](docs/FRIGATE_TEST.md).

## Frigate example

```yaml
onvif:
  host: 192.168.0.174
  port: 8000
  # Must match Virtual Username in ONVIF IR Bridge
  user: hik3346
  password: doesnotmatter
  ignore_time_mismatch: true
```

Because the bridge routes by username when `onvif_pass` is blank, `password`
can be `doesnotmatter` (Frigate only requires a nonempty string). The camera's
real ISAPI credentials remain separate inside `data/config.json`.

Frigate should discover:

- Profile `Profile_1`
- PTZ configuration `PTZCfg_1`
- Preset `98` — IR ON
- Preset `99` — IR OFF

## Web UI

The UI provides:

- Compact camera cards with a clickable reachability badge (`reachable`, `auth failed`, `unreachable`, `unknown`) and hover details
- Automatic reachability and IR state (`supplementLightMode`) polling at startup, every 60 seconds, and on camera add/edit, plus a **Check all** button
- **IR ON** / **IR OFF** quick buttons with a glowing green indicator dot showing each camera's current IR state (updated live from both UI and Frigate actions)
- Add/edit camera modal with a **Camera's Web UI Credentials** section and a live-updating Frigate NVR ONVIF YAML preview
- Frigate YAML copy modal and non-blocking toast notifications
- Live translation log (newest at top) with camera/source filters, pause toggle, and **Clear log** (`DELETE /api/events`)
- "How it works" dialog explaining the bridge flow and why Frigate NVR shows the PTZ menu

There is no UI authentication. Keep port `8000` on a trusted LAN or Tailscale
network and do not expose it to the public internet.

## Security

- `data/config.json` is gitignored and contains plaintext ISAPI credentials (`real_pass` is write-only in the UI/API and omitted from REST responses).
- Never commit passwords or put them in fixtures, logs, events, or screenshots.
- Use the UI/API only on a trusted LAN or secured Tailscale network.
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
