# ADR 0006 — R1 arms via preflight; absolute-stick shaping decoupled from keyboard expo

- Status: Accepted (2026-12-31)
- Note: the stick preset values below were reduced further for indoor flying
  in [ADR 0007](0007-indoor-stick-detune.md).

## Context

Two pilot-requested changes interacted with existing design:

1. **R1 should arm the drone.** R1 was bound to `toggle_headless`. Gamepad
   buttons were only evaluated after `ConsoleInput`'s disarmed early return
   and only in Gamepad (`abs`) mode, so no pad button could act while
   disarmed. Arming also needs `AppState.arm()`'s safety preflight (video
   live, axes neutral, plugins idle, control loop running) and is not a
   `FlightController.try_command` command.
2. **Joystick controls felt too sensitive, even in Precise.** The default
   Precise profile had `expo_factor = 0.08`, which in `DirectStrategy` is
   effectively linear: deadzone rescaled 50 % stick to ≈47 % output and full
   deflection to 100 % authority. `expo_factor` is shared with the keyboard
   ramp equations (`1 + expo * dist / half_range`), so raising it would also
   speed up keyboard ramps far from centre. `DirectStrategy` is also used by
   autopilot plugins, whose normalised manoeuvre amplitudes should not be
   distorted by pilot stick tuning.

## Decision

**R1 → arm, preflight-gated.**

- `PS4_COMMAND_BUTTONS` maps R1 to `"arm"` (L1 stays calibrate). Headless
  toggle remains available from the drawer's **Headless** button, `/ws`
  commands and `FlightController.try_command("toggle_headless")`; it is no
  longer bound to a pad button.
- `ConsoleInput` takes an optional `arm` hook (`AppState.arm`, wired in
  `ui.py`). `send_command("arm")` routes through it, returning
  `InputNotice("Armed", "positive")` or `"Cannot arm: <reasons>"` on
  preflight failure; the drawer's Arm button uses the same path.
- Pad auto-switch runs on connection even while disarmed so R1 is processed
  before first arming. Gamepad buttons are edge-triggered in Gamepad mode and
  handled while disarmed; pad-loss fallback to Keyboard (500 ms grace) also
  runs while disarmed. Manual Keyboard selection still disables pad buttons
  until the pad reconnects.
- When a pad command changes the armed state (R1 arms, or Land/E-Stop
  disarms), local intent is reset and that snapshot returns without pushing
  axes or claiming the pilot lease; sticks take effect on the next snapshot
  (30 Hz).

**Absolute-stick shaping separate from keyboard `expo_factor`.**

- `ControlProfile` gains `stick_expo` and `stick_scale` (defaults 0.0 / 1.0,
  so other models are unaffected). Presets on `E88RcModel`:

  | Profile | `expo_factor` (keyboard) | `stick_expo` | `stick_scale` |
  |---------|:------------------------:|:------------:|:-------------:|
  | Precise (default) | 0.08 | 0.70 | 0.65 |
  | Normal | 0.20 | 0.45 | 0.85 |
  | Aggressive | 0.50 | 0.15 | 1.00 |

- `DirectStrategy(shaped=True)` (pilot gamepad/touch/`/ws` abs input) shapes
  every axis around neutral with `sign(v) · |v|^(1 + stick_expo)` and scales
  cyclic/yaw by `stick_scale * stick_sensitivity`. Throttle keeps its full
  idle→max range while receiving the same expo curve around hover.
- `DirectStrategy(shaped=False)` is installed for autopilot plugins; it keeps
  the legacy `expo_factor` cyclic/yaw curve and full authority, so plugins are
  unaffected by pilot profile/sensitivity tuning.
- `InputConfig.stick_sensitivity` (`0.30–1.00`, default `1.00`) multiplies
  cyclic/yaw gain only, is persisted in `input.json`, applied live via
  `AppState`, and exposed as a **Stick sensitivity** slider in Input tuning.
- Deadzone (0.08) and controller raw axes are unchanged; shaping happens in
  the RC model.

## Consequences

- Precise gives ≈20 % cyclic/yaw authority at half stick
  (`0.5^1.7 · 0.65 ≈ 0.20`) and 65 % at full stick; the sensitivity slider can
  lower it further. Keyboard ramps and plugins are untouched.
- Wire-byte goldens change intentionally: precise half throttle maps to raw
  175.08 / wire byte 167 (was 182 / 191), and full gamepad yaw in the default
  profile maps to wire byte 210 (was 255). Programs wanting maximum authority
  can select Aggressive and/or sensitivity 1.0.
- R1 works while disarmed and reports preflight failures; arming never leaks
  a lease or pushes stale sticks from the arming snapshot.
- Covered by `tests/test_input.py`, `tests/test_console_state.py`,
  `tests/test_control.py`, `tests/test_control_contract.py`,
  `tests/test_input_config.py`, `tests/test_ui.py`,
  `tests/test_ws_and_api.py` and `tests/test_fake_drone_e2e.py`.
