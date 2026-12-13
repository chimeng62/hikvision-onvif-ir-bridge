# Frigate ONVIF test script

Before testing, create the camera through `POST /api/cameras/{username}` or
the Web UI. Do not put camera passwords in source or in this document.

## Required virtual camera fields

- Virtual username: `admin`
- Virtual password: optional. Leave it blank to route only by virtual username.
- Camera name: `hik_3346`
- Real IP: the Hikvision camera IP
- Real username/password: the camera ISAPI credentials
- Channel: `1`
- Advertised host: `192.168.0.174` if Frigate reaches the bridge at that address

## Frigate YAML

Use an environment/secret mechanism in Frigate for `password` rather than
embedding it in a shared document:

```yaml
onvif:
  host: 192.168.0.174
  port: 8000
  user: admin
  password: <leave-any-nonempty-value-if-username-only>
  ignore_time_mismatch: true
```

When `onvif_pass` is blank, the bridge ignores the password and routes solely
by `user` / `<Username>`. The Hikvision ISAPI username and password are separate
fields and are used only for calls from the bridge to the camera.

## Success checks

1. Restart or reload Frigate.
2. Inspect Frigate logs for ONVIF connection/discovery success.
3. Confirm Frigate lists presets `98` IR ON and `99` IR OFF.
4. Trigger preset `98`, then `99`.
5. Check bridge UI status/history and camera reachability.
6. Check Frigate logs for SOAP or timeout faults.

Rotate the old virtual/password value if it was ever used in a shared chat,
terminal history, test fixture, or public configuration.
