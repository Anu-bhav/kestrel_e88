# Phase 4 Spec — Features

## Arming / preflight

- Controller starts disarmed. `arm()` resets neutral state and sets `armed=True`; `disarm()`
  neutralises controls and clears plugins. Disarmed: motion axes ignored, takeoff/plugins
  rejected; land/estop/calibrate/headless allowed. Land and E-Stop disarm.
- `AppState.preflight()` checks: controller loop running, receiver running, video live
  (latest frame < 2 s), throttle neutral, plugins idle, and gamepad connected if mode is abs
  and no touch? (gamepad presence is validated client-side; preflight reports mode).
- API `GET /safety/status`, `POST /safety/arm` (409 with `reasons` when preflight fails),
  `POST /safety/disarm`; WS `arm`/`disarm` messages; UI Safety section with Arm/Disarm and
  preflight text.

## Touch controls & hotkey

- Touch input mode with two on-screen pads (left: yaw/throttle, right: roll/pitch), pointer
  events, deadzone, reset on release/blur/hide. Server maps touch to abs mapping under source
  `ui:<client_id>`. Space triggers edge-triggered E-Stop (ignored while typing).
- CSS `.touch-mode` shows pads; responsive layout keeps pads usable on phones.

## Input tuning

- `InputConfig` persisted at `INPUT_CONFIG_PATH` (default `<repo>/data/input.json`):
  `deadzone` 0–0.4, `invert_throttle/yaw/pitch/roll`, `profile` in presets, `key_bindings`
  for 8 actions. `InputConfigStore` validates/atomic-saves.
- Applied to gamepad/touch/keyboard axes server-side and key bindings sent to browser.
- API `GET/PUT /input/config`; UI Input tuning section (deadzone slider, invert switches,
  binding selects, profile toggle persists); HUD/status shows mode and profile.

## Capture manager & diagnostics UI

- Drawer Capture section lists recent captures (name, size), download links, delete buttons;
  Photo/Record use `CaptureService`.
- Drawer Diagnostics section shows loop Hz/jitter/send errors, video fps/drop, enhancer
  timing, recent event count and download link.
- API `/captures`, `/captures/{name}` GET/DELETE, `/diagnostics`, `/diagnostics/export`.

## Plugins

- New `TimedHoverPlugin`, `SlowRotatePlugin`, `Figure8Plugin`; settings-driven parameters
  from `PluginSettings` (env `AUTOPILOT_*`), duration caps, single active plugin, completion
  cleanup, auto-stop on manual input/command, require armed. Registry names shown in UI.

## Docs/verification

- README, `.env.example`, ADRs, plan checklist updated; full tests/lint/type checks; manual
  fake-drone smoke optional; hardware-dependent items remain documented as unverified.
