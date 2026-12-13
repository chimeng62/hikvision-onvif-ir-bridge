# Stage 0 decisions

## Framework

- The implementation uses FastAPI and uvicorn.
- HTTP camera access will use async `httpx`.
- XML parsing for later SOAP stages will use `defusedxml`.
- The UI remains plain HTML, CSS, and vanilla JavaScript.
- The application remains a single process.

## Open owner decisions

These remain unresolved until the owner confirms them:

1. **Failure reporting:** The plan default is SOAP Fault responses for camera failures.
   Frigate's behavior should be verified before implementation.
2. **Empty `onvif_pass`:** Decide whether an empty password allows username-only routing
   or whether password authentication is mandatory.
3. **Auto-revert:** Choose the default delay and whether startup turns IR off or re-arms
   an existing timer.
4. **Storage:** JSON is recommended and is the planned Stage 1 format.
5. **UI scope:** The UI and REST API will share port 8000, protected in a later stage.
