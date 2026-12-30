# Phase 1 Spec — Safety, Config, UI Correctness

## Requirements

- Manual pilot input (keyboard, gamepad, touch, WebSocket) and all manual flight commands
  must cancel any running plugin before acting. Plugins must never override E-Stop/Land.
- Only one plugin may run at a time; completed plugins must disappear from `running()`.
- Plugin frames must be latest-only and never stale from a previous plugin session; remove the
  unused overlay queue instead of keeping dead code.
- All axis inputs are finite floats clamped to `[-1, 1]`; NaN/inf must become neutral/rejected.
  `/ws` payloads are validated (authentication explicitly out of scope).
- Mutating HTTP endpoints must reject cross-origin browser requests; host validation blocks
  foreign hostnames (DNS rebinding); non-loopback bind emits a warning. WS auth is waived.
- Live raw video must never be cropped (`object-fit: contain` at all sizes).
- `.env` parsing supports inline comments (as used by `.env.example`), quoted values and
  environment precedence; invalid/non-finite env values warn and fall back safely.
- `FlightController` and plugins receive settings through constructors; dead settings are
  wired (`FLIGHT_LOG_CONTROLS`, `RC_DEBUG_PACKETS`) or removed.

## Design

- Shared `kestrel_e88/control/axes.py::clamp_axis`.
- Plugin manager/controller contract: controller owns `plugins_allowed`/plugin strategy;
  plugin manager owns single-active lifecycle and completion callback. Manual action revokes
  plugin permission inside the controller lock and invokes a stop callback outside the lock.
- `Settings` uses `python-dotenv` (declared direct dependency) and strict parsing helpers with
  warnings; nested `PluginSettings` for autopilot values.
- HTTP middleware: host allowlist (localhost, IP literals, configured hosts) and same-origin
  check for unsafe methods using `Origin`/`Sec-Fetch-Site` when present.

## Acceptance / Verification

- New tests: plugin cancel on E-Stop/Land/Takeoff/WS/touch, single plugin, completion cleanup,
  stale queue cleared, NaN WS rejected, cross-origin POST 403, Host allowlist, `.env` inline
  comments and `nan` fallback, controller/plugin settings wiring, CSS contain.
- Existing tests updated where behavior intentionally changed (display semantics, arming).
