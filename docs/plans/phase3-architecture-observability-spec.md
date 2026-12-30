# Phase 3 Spec — Architecture, Observability, Performance

## Architecture

- Remove `runtime._CORE`, `set_core`, `get_core`, `try_get_core`, `core_status`.
- `create_app(settings: Settings | None = None)` stores settings and `AppState` on
  `app.state`; lifespan builds core from `app.state.settings`, starts/stops it.
- API routes obtain core through a FastAPI dependency (`request.app.state.core` /
  `websocket.app.state.core`). UI page is registered by `register_ui(app)` and reads
  `app.state.core` inside the page handler.
- Module-level `app = create_app()` remains for `uvicorn kestrel_e88.web.app:app`.

## Push input

- New `/ws/ui` WebSocket accepts browser snapshots `{client_id, hidden, keys, gamepads,
  touch, commands, seq, ts}`. `UiInputRegistry` stores latest snapshot + monotonic receive
  time; snapshots older than 0.5 s are ignored. Disconnect marks client disconnected and
  releases its controller lease.
- `input.js` opens the socket, sends at ~30 Hz when input is active and ~10 Hz heartbeat,
  reconnects with backoff, includes touch state and Space E-Stop command, reads key bindings
  from `window.e88InputConfig`.
- NiceGUI timer reads the registry locally; no per-tick `ui.run_javascript` round trip.

## Diagnostics

- `DiagnosticsRecorder` (services/diagnostics.py): thread-safe queue + writer thread, JSONL
  files under `DIAGNOSTICS_DIR` with size rotation, ring buffer (500 events), `record()`,
  `snapshot()`, `export_path()`, `close()`.
- Events: controller commands/mode/arm/failsafe, plugin start/stop/completion, video
  stall/fallback/receiver restart, periodic status sample (2 Hz).
- API `GET /diagnostics`, `GET /diagnostics/export`; UI panel metrics + download link.

## Contracts / perf

- Pydantic schemas for WS messages, UI snapshot, input config, capture metadata.
- Enhancement per-stage timings (`stages_ms`) and optional `ENHANCE_OPENCV_THREADS` (0=auto).
- CI workflow, fake-drone integration test under `tests/`, console script `kestrel-e88`,
  `uv.lock` updated.

## Verification

- Tests for app.state wiring, input registry + `/ws/ui`, diagnostics file/export/rotation,
  WS schema validation, stage timings, fake-drone end-to-end, CI config presence.
