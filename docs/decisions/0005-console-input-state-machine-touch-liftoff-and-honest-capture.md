# ADR 0005 — Console input state machine, touch lift-off modes and honest capture

- Status: Accepted (2026-12-30)

## Context

The original console kept its latched keyboard throttle, held keys and local
axes in scattered UI state. Three bugs followed: (1) after a disarm/re-arm or
a rejected input the UI kept its old throttle and re-sent it as soon as
control became available again — a stale-latched-throttle hazard; (2) touch
lift-off always dropped the drone toward idle, and the controller-side
`keep_hover` release removed the owner lease entirely — after which the
hidden-tab, disconnect and failsafe paths could no longer neutralise the
drone (no lease = no failsafe timer); (3) photo/recording feedback could lie:
a photo could be saved from a stale frame and a failed recording reported a
filename that did not exist.

## Decision

**`kestrel_e88/web/console_state.py` — pure, NiceGUI-free `ConsoleInput`.**
All console input logic (snapshot handling, mode switches, commands, gamepad
auto-select, touch pads) lives in one unit-testable class bound to a real
`FlightController`:

- The console **mirrors the controller** on every snapshot and status tick:
  displayed axes, mode, armed flag and ownership come from the controller
  snapshot, never from local intent.
- `reset_local()` clears latched throttle/keys/axes on **every disarmed
  transition**, every **mode change**, every **rejected push/command** and
  every release/hidden/heartbeat-loss path; nothing is ramped or pushed while
  disarmed. A rejection shows a throttled notice (once per episode) instead of
  spamming per poll.
- Commands go through `try_command` (structured results); `land`/`estop`/
  `calibrate` also clear local intent; a latched takeoff seeds the console
  throttle with the same 0.5 hover so the next neutral poll holds hover.

**Touch lift-off is a stored input-tuning mode** (`touch_release_mode`,
persisted in `input.json`, default `hover`, validated `-` `idle`):

- *Hover*: on stick lift-off the console pushes **neutral axes under its
  existing lease** — centred DirectStrategy sends protocol byte `128`
  (hover) while the lease keeps the 0.5 s frontend failsafe armed, so a
  hidden tab, dead browser or lost heartbeat still drops the drone to safe
  idle (byte `0`).
- *Idle*: lift-off releases the lease and the model falls back to the latched
  idle mapping (byte `0`) immediately.
- The controller-level `release_source(..., keep_hover=)` remains the
  explicit-release primitive; the drawer shows a toggle plus a plain-text
  label for the configured behaviour.

**Honest capture feedback.**

- `take_photo` refuses when `frame_is_live()` says the latest raw frame is
  older than 2 s ("Video stream is stale — photo not saved");
  `POST /capture/photo` returns 503 for the same condition.
- `CaptureService` reports `RecordingResult` with `status`
  `completed|failed`; failed sessions keep no filename/path, delete partial
  files and surface their real error (UI warning / API 422). Short
  recordings mark `fps_measured=false` and the UI prints *(estimated)*.
- `recording_info()` reports only an actively recording session, keeping
  `recording_status()` internally consistent during the finalise window.

**Supporting hardening in the same pass.** `/health` returns a wall-clock
`started_at` (Unix seconds) plus a separate monotonic `uptime_s`; the video
pipeline tracks per-hub publish timestamps so enhanced-stream stalls are
detected independently of raw, with `GET /video/health`,
`POST /video/enhanced/reset` (409 when enhancement is disabled) and a
"Reset enhanced" console button; plugin runs expose `phase`
(`idle/countdown/running/aborted`), `countdown_remaining_s()` and a
`last_abort` record surfaced via `PluginManager.status()`; raw/enhanced hub
publishes are skipped while no MJPEG client is connected (timestamps,
recorder and plugin delivery still update); input tuning gains conflict
detection (duplicate cross-action bindings rejected) plus reset / export /
import.

## Consequences

- The stale-latched-throttle class of bug is structurally impossible: the UI
  cannot hold intent across disarm/reject boundaries, and every write checks
  the structured result.
- Hover lift-off keeps failsafe coverage, closing a gap where a crashed
  browser would otherwise leave the drone hovering forever.
- Capture outcomes can no longer claim files that do not exist, and the API
  response for stop/last-result matches what the console shows.
- The whole input path is covered by real unit tests against a real
  `FlightController` (`tests/test_console_state.py`, protocol goldens in
  `tests/test_control_contract.py`) and an end-to-end fake-drone scenario
  (`tests/test_fake_drone_e2e.py`).
