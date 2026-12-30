# ADR 0002 — App factory/DI, validated settings, push input and diagnostics

- Status: Accepted (2026-12-29)

## Context

`runtime._CORE` was a module global mutated by the app lifespan and read by API/UI handlers,
making tests and multiple app instances fragile. Configuration was split between
`Settings.load()`, direct `os.getenv` calls in `FlightController`, and plugin env reads; the
home-grown `.env` parser dropped inline comments used by `.env.example`. The console pulled
browser input with 30 Hz `ui.run_javascript` round trips, adding RTT and stalling throttle
integration when slow. There was no post-flight log or capture management.

## Decision

- `create_app(settings=None)` builds `AppState` in lifespan and stores it on
  `app.state.core`; settings are stored on `app.state.settings` (default `Settings.load()`).
  API routes use a FastAPI dependency; UI is registered via `register_ui(app)` and reads
  `app.state.core`. `runtime._CORE` helpers are removed.
- `Settings` is the single validated configuration source: `python-dotenv` loads `.env`
  (inline comments supported), parsing helpers reject non-finite values with warnings, and
  nested `PluginSettings` carries autopilot parameters. `InputConfigStore` persists runtime
  input tuning separately at `INPUT_CONFIG_PATH`.
- Browser input is pushed over `/ws/ui` to an in-memory `UiInputRegistry`; the NiceGUI timer
  reads the latest snapshot locally. Browser reconnect/backoff and heartbeats are handled in
  `input.js`; stale/disconnected snapshots release the page's controller lease.
- `DiagnosticsRecorder` writes rotated JSONL event logs on a background thread and exposes
  `/diagnostics` and `/diagnostics/export`; `AppState` samples status at 2 Hz.
- `CaptureService` owns a worker-thread recorder and photo storage; API/UI never block on
  recording locks.

## Consequences

- Tests can use `app.state.core`; app factory is cleaner, though NiceGUI page registration
  remains process-global and the module-level `app` is retained for uvicorn.
- Input latency no longer includes a server→browser→server round trip per poll; control
  leases depend on client heartbeat (0.5 s failsafe remains).
- Diagnostics add small background I/O, isolated from the control/video paths.
