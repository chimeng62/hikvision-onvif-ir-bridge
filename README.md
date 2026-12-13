# Hikvision ONVIF-to-ISAPI Bridge

This project is a mock ONVIF server that translates Frigate PTZ requests into
Hikvision ISAPI calls. Stage 0 provides the scaffold and fake-camera test harness.

## Run tests

```powershell
py -m pip install -r requirements.txt
py -m pytest
```

## Run the bridge

```powershell
py -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000/ui/`.

## Stage 1 configuration API

Camera and custom-action CRUD is available under `/api/cameras` and
`/api/actions`. Camera passwords are write-only: omit or blank password fields
on updates to keep existing values. A camera username can be renamed through
`PUT /api/cameras/{old_username}` with a `"username": "new_username"` field.

To start both the bridge and fake camera together on Windows:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_fake.ps1
```

Production credentials belong only in environment variables or the gitignored
data file.

## Actual Frigate testing

- **Stage 2:** Frigate discovery and ONVIF authentication can be tested. It
  should see virtual cameras and presets, but IR preset execution is not wired
  to the camera until Stage 3.
- **Stage 3:** End-to-end IR ON / IR OFF testing against a real Hikvision test
  camera becomes possible.
- **Stage 4:** Directional and zoom PTZ commands can then be tested. They are
  not required for IR preset control.

## Run the fake camera

```powershell
py -m uvicorn tests.fake_camera.fake_camera:app --host 127.0.0.1 --port 8010
```

The fake camera generates runtime-only Digest credentials; no credential values
are stored in the repository.

## Frigate testing

Use [the staged Frigate test script](docs/FRIGATE_TEST.md). Do not copy a real
camera password or virtual ONVIF password into source, fixtures, logs, or this
repository. Add the camera through the Web UI or REST API before configuring
Frigate.
