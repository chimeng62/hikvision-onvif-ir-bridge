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

To start both the bridge and fake camera together on Windows:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_fake.ps1
```

Production credentials belong only in environment variables or the gitignored
data file.

## Run the fake camera

```powershell
py -m uvicorn tests.fake_camera.fake_camera:app --host 127.0.0.1 --port 8010
```

The fake camera generates runtime-only Digest credentials; no credential values
are stored in the repository.
