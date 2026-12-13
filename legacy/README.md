# Hikvision ONVIF-to-ISAPI IR Bridge

A lightweight Python Flask bridge that exposes a mock ONVIF PTZ preset interface (`IR ON` and `IR OFF`) to **Frigate NVR** and translates `GotoPreset` commands into Hikvision **ISAPI** `supplementLight` HTTP Digest `PUT` requests.

This lets you toggle a Hikvision camera's IR illuminator from Frigate's live view / PTZ preset menu without modifying Frigate's frontend or touching the camera's day/night IR-cut filter switching directly.

## How It Works (Mock ONVIF vs. Camera ISAPI)

This bridge acts as a **mock ONVIF server** for Frigate—ONVIF SOAP requests from Frigate go to the Python bridge (`192.168.0.174:8000`), **not** to the Hikvision camera. You do **not** need to enable or create an ONVIF user/password on the camera for the bridge to function.

```text
Frigate NVR (192.168.0.104:5000)
        │  ONVIF SOAP (GetCapabilities, GetProfiles, GetPresets, GotoPreset)
        ▼
Mock ONVIF-to-ISAPI Bridge (192.168.0.174:8000)
        │  ISAPI PUT /ISAPI/Image/channels/1/supplementLight (HTTP Digest Auth)
        ▼
Hikvision Camera (192.168.0.4)
```

* **Frigate → Bridge:** Frigate requires `user` and `password` fields in its `onvif:` config block, but the mock bridge does not forward ONVIF traffic to the camera or require a camera ONVIF account.
* **Bridge → Camera:** The bridge uses the Hikvision camera's standard web/ISAPI credentials (HTTP Digest auth) only when sending ISAPI `PUT` commands to control IR.

### ONVIF Presets Exposed

| Preset Name | ONVIF Preset Token | ISAPI `<supplementLightMode>` | Effect |
| :--- | :--- | :--- | :--- |
| **IR ON** | `98` | `irLight` | Enables IR illuminator (`irLightBrightness = 100`) |
| **IR OFF** | `99` | `close` | Disables IR illuminator while keeping night/IR-cut behavior intact |

## Setup (Windows Desktop)

1. **Create the project folder and move files**
   Place `onvif_isapi_bridge.py` and `README.md` in `C:\hikvision-onvif-ir-bridge`.

2. **Install Python dependencies**
   ```powershell
   py -m pip install flask requests
   ```

3. **Allow inbound TCP port `8000` on Windows Firewall**
   ```powershell
   New-NetFirewallRule -DisplayName "Hikvision ONVIF IR Bridge" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
   ```

4. **Configure script constants**
   In `onvif_isapi_bridge.py`, verify:
   * `HOST_IP` — LAN IP of the machine hosting the bridge (e.g., `192.168.0.174`)
   * `PORT` — Listening port (default `8000`)
   * `CAMERA_IP` — Target Hikvision camera IP (e.g., `192.168.0.4`)

5. **Start the bridge**
   ```powershell
   py C:\hikvision-onvif-ir-bridge\onvif_isapi_bridge.py
   ```
   Enter the Hikvision camera's ISAPI/web username and password when prompted.

## Frigate Configuration (`config.yml`)

Add an `onvif` block under your camera entry in Frigate:

```yaml
cameras:
  hik_3346:
    onvif:
      host: 192.168.0.174
      port: 8000
      user: admin
      password: any_password
      ignore_time_mismatch: true
```

Restart Frigate and open the camera's PTZ / preset controls in the Frigate web UI to select **IR ON** or **IR OFF**.

## Notes & Limitations

* **Mock ONVIF endpoint:** Frigate talks exclusively to the bridge's ONVIF endpoints; the camera's own ONVIF service is not used by this bridge.
* **Desktop dependency:** When running on a Windows PC, Frigate's ONVIF preset controls rely on that machine staying powered on and reachable on the LAN.
* **Security:** Keep the bridge bound to your local network; do not expose port `8000` directly to the public internet.
* **Single-channel / single-camera scope:** Current script targets channel `1` (`/ISAPI/Image/channels/1/supplementLight`) on one configured `CAMERA_IP`.