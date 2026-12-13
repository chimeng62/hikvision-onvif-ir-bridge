# Copilot Instructions: Hikvision ONVIF-to-ISAPI Bridge

Place this file at `.github/copilot-instructions.md` in the repository.

## What this project is

A **mock ONVIF server** that Frigate NVR connects to as if it were a PTZ camera. It translates Frigate's ONVIF SOAP requests into HTTP Digest-authenticated **Hikvision ISAPI** XML calls to real cameras. It also serves a small Web UI for managing cameras, custom actions, status, and a live translation log.

Main use case: toggling IR illuminators on cameras inside a swiftlet house (red IR scares the birds). Preset `98` = IR ON, preset `99` = IR OFF. **Fail-safe-off:** on any failure, prefer leaving IR off.

## How to work

1. Read `docs/IMPLEMENTATION_PLAN.md` first. It defines the stages, data model, behavior, and acceptance criteria.
2. Work on **one stage at a time**, in order. Do not implement features from later stages.
3. Before writing code for a stage, restate its acceptance criteria. After finishing, tick the checklist in the plan and add a short dated note (what was done, how it was tested, open issues).
4. If something in the plan is ambiguous or conflicts with reality (for example how Frigate's ONVIF client behaves), stop and ask instead of guessing. Record decisions in `docs/DECISIONS.md`.
5. Keep changes small and reviewable. Do not refactor unrelated code.
6. There is no real camera in your environment. Verify ISAPI behavior against the fake camera in `tests/fake_camera/`.

## Tech stack and constraints

- Python, **FastAPI + uvicorn**, async throughout. No blocking network calls on the event loop.
- Camera HTTP client with Digest auth (httpx).
- Parse all incoming XML with **defusedxml** (or equivalent hardened parser).
- Frontend: **plain HTML, CSS, vanilla JS.** No build step, no framework, no npm toolchain, **no CDN links** (the LAN may be offline; vendor assets locally).
- Must run unchanged on Windows and in Docker.
- Run as a **single process**. Never assume multiple workers: event buffers and per-camera locks are in memory.
- Add a dependency only when needed, and say why.

## Architecture rules (do not break)

- **One port (8000).** ONVIF under `/onvif/...`, REST under `/api/...`, UI under `/ui/...`.
- **Route by WS-Security `<Username>`** in the SOAP header. One virtual username = one real camera. Validate the password digest using the camera's `onvif_pass`.
- **Data-driven.** Cameras and custom actions come from the JSON store. New cameras or ISAPI functions must never require code changes.
- **One execution engine.** ONVIF handlers and UI/REST test buttons must call the same function to reach the camera.
- **`GotoPreset` logic:** if the token is a key in `custom_actions`, run that action. Otherwise call the standard Hikvision preset goto endpoint. A custom action wins on conflict.
- **Failures** from the camera are returned to Frigate as proper SOAP Faults, not as success.
- **Concurrency:** serialize commands **per camera**, never globally. Every outgoing call has a timeout.
- **Retries:** only timeouts, connection errors, and 5xx, with capped backoff. Never retry 401/403 or movement commands.
- **Safety:** a PTZ move with no `Stop` must auto-stop after a short timeout.
- Placeholders in action templates are replaced with a plain `{channel}` substitution only. Never use a general format engine on XML.
- The ISAPI path must be a relative `/ISAPI/...` path. Never allow a scheme, host, or path traversal.

## Data model (summary)

- Storage: `data/config.json`, atomic writes, `schema_version`, behind a repository interface.
- `cameras` keyed by virtual ONVIF username: `name`, `ip`, `port` (default 80), `real_user`, `real_pass`, `channel` (default 1), `onvif_pass`.
- `custom_actions` keyed by preset token string: `label`, `http_method` (PUT/POST/GET), `isapi_path`, `xml_payload`.
- Seed on first run: `98` IR ON and `99` IR OFF using `PUT /ISAPI/Image/channels/{channel}/supplementLight` with `supplementLightMode` set to `irLight` / `close`.
- **Do not use `ircutFilter` for IR LEDs.** That endpoint controls the day/night filter, not the LEDs.
- New optional fields must have defaults so an older file stays valid.

## Security and secrets

- **Never** put credentials in source, tests, fixtures, docs, logs, events, or error messages.
- REST responses never include `real_pass` or `onvif_pass`. In the UI they are write-only (blank means keep).
- Redact Authorization headers, nonces, digests, and passwords in all log and event output.
- UI and REST API require authentication (Stage 9). ONVIF endpoints use WS-Security only.
- Dangerous ISAPI paths (factory reset, reboot, format, user/security management, firmware) need an explicit confirmation flag when saved as actions.
- Never suggest exposing port 8000 to the internet.
- Handle malformed, empty, and oversized request bodies without crashing.

## Coding conventions

- Type hints everywhere; small functions; clear module boundaries as in the plan's layout.
- Pydantic models for config and API payloads.
- Structured events for everything received and sent (see Stage 5), with a correlation ID linking each ONVIF request to its ISAPI calls.
- Error messages must say what failed and where: unreachable, auth rejected, non-2xx (include the ISAPI `statusString` when present).
- Comments explain why, not what. Keep README and docs in sync with behavior.
- UI: accessible, responsive, works on a phone. Escape all dynamic content to avoid XSS (camera names and log bodies are untrusted text).

## Testing

- Every stage ships with tests. Run the whole suite before declaring a stage done.
- Keep a **standing regression test** that presets `98` and `99` send the exact same ISAPI path and body as the original prototype (`legacy/onvif_isapi_bridge.py`).
- Use the fake camera for fault injection: timeout, 500, 401, slow response, unsupported endpoint.
- ONVIF integration tests should use the same client library Frigate uses (verify in Frigate's requirements; likely onvif-zeep / onvif-zeep-async).
- Use captured real SOAP requests in `tests/fixtures/` where available.

## Do not

- Do not copy the prototype's behavior of always answering `GotoPreset` with success.
- Do not hardcode IPs, usernames, passwords, or preset tokens outside the seed data.
- Do not add a frontend build step, a CSS or JS framework, or CDN assets.
- Do not use multiple worker processes.
- Do not make interactive prompts (`input`, `getpass`) part of startup. Configuration comes from environment variables and the data file.
- Do not skip ahead to later stages or silently change the plan. Ask first.
