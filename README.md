# kestrel_e88 — Python-only control stack for the E88 WiFi_CAM drone

This is the **canonical, consolidated** implementation for the legacy E88
WiFi_CAM variant (`192.168.4.153`). It replaces the earlier split
FastAPI-backend + Vite/React-frontend stack with a **single Python process**
that serves the browser UI, the HTTP API and the drone link.

* **No Node / npm / Vite** — the UI is built with [NiceGUI](https://nicegui.io)
  (Python), plus one small vanilla-JS bridge (`input.js`) for browser APIs
  that Python cannot reach (keyboard, Gamepad API, MJPEG reconnect).
* **One UDP `Bv` consumer** — only this process talks to the drone's video
  port; every MJPEG client (browser tabs, OpenCV, etc.) fans out from the
  in-process `FrameHub`.
* **Raw live video at native frame rate** — each validated JPEG frame from the
  drone is forwarded untouched to `/mjpeg`. There is no decoding, re-encoding,
  enhancement, or overlay on the display path, so latency and CPU use stay low
  and the stream runs as fast as the drone sends it.

## Quick start

```bash
cd kestrel_e88

# 1. one-time: create .venv and install the project + dev tools
uv sync

# 2. configure (optional — defaults target the legacy E88 and live video)
cp .env.example .env

# 3. run (serves UI + API on http://127.0.0.1:8000)
uv run python -m kestrel_e88
```

Open <http://127.0.0.1:8000> — the same port serves the UI, the REST API and
`/mjpeg`.

## Controls

### Keyboard (default — `Keyboard` mode)

| Input | Action |
|-------|--------|
| `W`/`↑` `S`/`↓` | pitch forward / back |
| `A`/`←` `D`/`→` | roll left / right |
| `Q` / `E` | yaw left / right |
| `R` / `F` | throttle up / down (latched: value persists after release) |
| Takeoff button | sends the takeoff flag, then holds throttle at 50 % (hover) |
| Land / E-Stop / Calibrate | reset throttle to 0 % and neutralise sticks |

### PS4 controller (`Gamepad` mode)

Standard-Gamepad mapping, Mode-2 layout:

| Stick | Axis |
|-------|------|
| Left X | yaw (right = +) |
| Left Y | **throttle** (up = climb, centre = hover, down = idle) |
| Right X | roll (right = +) |
| Right Y | pitch (up = forward) |

All four axes are analog and proportional (0.08 deadzone, rescaled). Face and
shoulder buttons are edge-triggered, at most one command per poll, priority
`○ E-STOP > □ land > △ takeoff > L1 calibrate > R1 headless`.
`Cross`, `Options`, `PS`, `Share`, `L2`, `R2` and the d-pad are intentionally
unbound.

The controller is auto-detected: as soon as the browser exposes a connected
pad (press any button once with the page focused) the UI switches to Gamepad
mode automatically. Selecting Keyboard manually sticks until the pad
disconnects and reconnects. If the controller disconnects (or the window loses
focus) while in Gamepad mode, the UI falls back to Keyboard mode after 500 ms
and zeroes the throttle.

### Flight profiles

Select `Precise` (default), `Normal` or `Aggressive` in the controls column.
All three profiles are tuned gently for small-room flying:

| Profile | Accel ratio | Decel ratio | Expo | Immediate boost |
|---------|-------------|-------------|------|-----------------|
| Precise | 0.35 | 5.0 | 0.08 | 0.02 |
| Normal | 0.50 | 4.0 | 0.20 | 0.04 |
| Aggressive | 0.90 | 3.0 | 0.50 | 0.06 |

`accel_ratio` sets keyboard ramp-up speed, `immediate_ratio` the one-shot
first-tick kick on a key press, and `expo_factor` shapes the response curve
(keyboard ramp and gamepad cyclic/yaw; gamepad throttle stays linear).
`decel_ratio` is the brake / spring-back rate and is intentionally kept high
so sticks return to centre promptly when a key is released. The keyboard
latched throttle also ramps at 0.4 per second.

### UI overview

* **Full-screen live video** — the raw `/mjpeg` stream fills the main panel
  straight from the drone's UDP feed. JPEG frames are forwarded untouched:
  no decoding, re-encoding, or overlay is drawn into the video path.
* **Overlaid status** — the top-left overlay shows the app title and current
  control mode; the top-right overlay shows receiver/video link FPS and the
  gamepad connection state.
* **Axis indicators** — two quadrant boxes overlaid at the bottom-left show
  live stick intent: `Move · Roll / Pitch` (WASD / right stick) and
  `Turn / Alt · Yaw / Throttle` (Q/E and R/F / left stick). A numeric axes
  readout sits at the bottom-centre.

## Safety model

* **25 Hz control loop** — the stock app cadence; one-shot flags pulse for
  20 ticks (0.8 s), E-stop for 50 ticks (2 s).
* **Failsafe watchdog** — if the UI stops sending axes for 0.5 s (or another
  source for 1 s), all sticks are neutralised and the model is reset.
* **Latched-throttle resets** on land, E-stop, calibrate, mode switch,
  window blur / tab hide, and WebSocket disconnect.
* **Single `Bv` guard** — starting a second video receiver raises
  `RuntimeError`; the FrameHub fans out raw frames to any number of HTTP
  MJPEG clients without blocking the frame pump.
* **Corrupt-frame drop** — frames are validated with `simplejpeg`
  (libjpeg-turbo); partial or mid-gap fragments are dropped instead of shown.
* **Packet sanitiser** — every stick byte and the checksum are nudged past
  the `0x66` / `0x99` framing bytes.

## Configuration

All settings come from environment variables (optionally via a `.env` file in
this folder). See [`.env.example`](.env.example) for the full list.

## Development

```bash
# tests (no drone required)
uv run pytest

# lint
uv run ruff check .

# type check
uv run ty check --python .venv kestrel_e88
```

### Layout

```
kestrel_e88/           repo root
  pyproject.toml
  .env.example
  kestrel_e88/
    config.py          Settings dataclass + .env loader
    runtime.py         AppState (model, controller, receiver, hub, plugins)
    models/            Stick model, profiles, video frame
    control/           Control strategies + 25 Hz FlightController
    protocol/          Legacy RC packet encoder + UDP MJPEG video adapter
    services/          Video pipeline (hub / recorder / pump), Plugins
    web/               FastAPI app + NiceGUI UI + REST/WS API + static JS/CSS
  tests/               pytest suite (control, protocol, video, API, UI)
```

## Migrating from the old split stack

The old `e88pilot/` (FastAPI backend + Vite/React frontend) is no longer part
of this repository; it remains in the original `E88_Wifi_cam_drone_control`
workspace for reference only. Start commands changed:

| Old | New |
|-----|-----|
| `uvicorn web_server:app` + `npm run dev` | `python -m kestrel_e88` (single process) |
| UI on `:5173`, API on `:8000` | UI + API on `:8000` (same origin) |
| `http://localhost:8000/mjpeg` | `http://127.0.0.1:8000/mjpeg` (or `/stream`) |
