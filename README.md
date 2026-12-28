<div align="center">

# Kestrel E88

**Python-only flight control, live raw video and safety stack for the legacy E88 WiFi_CAM drone.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![NiceGUI](https://img.shields.io/badge/UI-NiceGUI-4f8ef7?style=flat-square)](https://nicegui.io/)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9?style=flat-square)](https://docs.astral.sh/uv/)
![Raw MJPEG](https://img.shields.io/badge/video-raw%20MJPEG-16a34a?style=flat-square)

![Kestrel E88 console showing live drone video with top-centred axis readout, bottom-centred quadrants and the side-tucked controls handle](docs/screenshot.jpg)

<sub>Actual screenshot from a connected E88 WiFi_CAM (~22 fps, 16:9 desktop layout): raw live video, overlaid status, top-centred T/Y/P/R readout, bottom-centred axis quadrants and the side-tucked Controls handle.</sub>

</div>

---

**Kestrel E88** is the canonical control stack for the legacy **E88 WiFi_CAM**
variant (`192.168.4.153`). One Python process connects to the drone over UDP,
serves a full-screen browser console, and exposes an HTTP/WebSocket API. There
is no Node/npm build, no AI pipeline, and no re-encoding on the live video
path.

## ✨ Highlights

- **Single Python process** — [NiceGUI](https://nicegui.io) console, FastAPI
  REST/WS API and both drone UDP links share one runtime and one port.
- **Raw live video at native FPS** — validated JPEG frames from the drone are
  forwarded untouched to `/mjpeg`. One UDP `Bv` consumer feeds every MJPEG
  client through an in-process `FrameHub` with drop-oldest fan-out.
- **Keyboard + PS4 controller** — gentle, small-room profiles; PS4 pads are
  auto-detected and mapped with a tension-free `0.08` deadzone.
- **Safety first** — 25 Hz control loop, watchdog failsafes, latched-throttle
  resets, corrupt-frame rejection and protocol framing protection.
- **Responsive console** — raw video fills the viewport on phone, tablet and
  desktop, with translucent status pills, compact axis quadrants and a
  side-tucked controls drawer over the feed. A standby frame is shown whenever
  no live video is arriving.
- **Tools included** — photo capture, MJPEG-in-AVI recording and optional
  open-loop manoeuvre plugins.

> [!NOTE]
> The E88 WiFi_CAM firmware only supports **takeoff, land, E-stop, calibrate
> and headless toggle**. Turtle mode, flips, altitude hold and camera tilt are
> not part of the protocol; `/capabilities` reports the exact support matrix.

## 🚀 Quick start

**Prerequisites:** Python 3.11+ (developed on 3.15.3), [uv](https://docs.astral.sh/uv/),
and a host connected to the E88's Wi-Fi access point.

```bash
git clone git@github.com:Anu-bhav/kestrel_e88.git
cd kestrel_e88

# 1. Create .venv and install the project + dev tools (pytest, httpx, ruff, ty)
uv sync

# 2. Configure (optional — defaults target the legacy E88 and live video)
cp .env.example .env

# 3. Start the console, API and drone links
uv run python -m kestrel_e88
```

Open **<http://127.0.0.1:8000>** — the console, REST API and `/mjpeg` share the
same port. The `.env` file at the repository root is loaded automatically;
process environment variables take precedence.

> [!TIP]
> To reach the console from another device on your network, set
> `WEB_HOST=0.0.0.0` in `.env`.

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph Browser["Browser"]
        direction TB
        UI["NiceGUI console<br/>video, overlays, controls"]
        JS["input.js + console.js<br/>keyboard, Gamepad API, drawer"]
        UI <--> JS
    end

    subgraph Core["Single Python process"]
        direction TB
        Web["FastAPI + NiceGUI"]
        FC["FlightController<br/>25 Hz loop + watchdog"]
        RC["LegacyRcProtocolAdapter"]
        RX["VideoReceiverService<br/>UDP 8080 JPEG"]
        Pipe["VideoPipeline + FrameHub"]
    end

    Drone["E88 WiFi_CAM<br/>192.168.4.153"]

    JS -- "30 Hz snapshots" --> Web
    Web --> FC
    FC -- "8-byte frames at 25 Hz" --> RC
    RC -- "UDP 8090" --> Drone
    Drone -- "UDP 8080" --> RX
    RX --> Pipe
    Pipe -- "raw /mjpeg" --> UI
```

| Component | Location | Responsibility |
|-----------|----------|----------------|
| `FlightController` | `kestrel_e88/control/` | 25 Hz control loop, strategies, commands, watchdog failsafes |
| `CooingdvRcModel` | `kestrel_e88/models/` | Stick model (128 centre, 50..200 safe range) and flight profiles |
| `LegacyRcProtocolAdapter` | `kestrel_e88/protocol/legacy_rc.py` | Encodes and sends 8-byte UDP control frames |
| `VideoReceiverService` | `kestrel_e88/services/video.py` | Single `Bv` UDP consumer, reconnects with backoff |
| `VideoPipeline` / `FrameHub` | `kestrel_e88/services/video.py` | Validates frames, fans out raw JPEGs, feeds recorder/plugins |
| `Settings` | `kestrel_e88/config.py` | Environment / `.env` configuration |
| NiceGUI console + API | `kestrel_e88/web/` | Full-screen UI, REST endpoints, `/mjpeg`, `/ws` |

## 🎮 Controls

### Keyboard — default `Keyboard` mode

| Input | Action |
|-------|--------|
| <kbd>W</kbd> / <kbd>↑</kbd> · <kbd>S</kbd> / <kbd>↓</kbd> | Pitch forward / back |
| <kbd>A</kbd> / <kbd>←</kbd> · <kbd>D</kbd> / <kbd>→</kbd> | Roll left / right |
| <kbd>Q</kbd> · <kbd>E</kbd> | Yaw left / right |
| <kbd>R</kbd> · <kbd>F</kbd> | Throttle up / down (latched, ramps at 0.4/s) |
| **Takeoff** button | Sends takeoff flag, then sets hover throttle to 50 % |
| **Land** / **E-Stop** / **Calibrate** | Reset throttle to 0 % and neutralise sticks |
| **Headless** button | Toggles headless mode |

Cyclic sticks spring back to centre on release; throttle stays latched until
you change it or a reset is triggered. Keystrokes are ignored while typing in
an input field.

### PS4 controller — `Gamepad` mode

Standard Gamepad mapping, Mode-2 layout:

| Stick | Axis |
|-------|------|
| Left stick X | Yaw (right = +) |
| Left stick Y | **Throttle** (up = climb, centre = hover, down = idle) |
| Right stick X | Roll (right = +) |
| Right stick Y | Pitch (up = forward) |

All four axes are analog and proportional (0.08 deadzone, rescaled). Gamepad
throttle stays linear. Buttons are edge-triggered, at most one command per
poll, in priority order
○ E-STOP > <span style="font-size:1.3em;line-height:1;vertical-align:-0.06em">□</span> Land > △ Takeoff > L1 Calibrate > R1 Headless:

| Button | Command |
|--------|---------|
| ○ Circle | E-STOP |
| <span style="font-size:1.3em;line-height:1;vertical-align:-0.06em">□</span> Square | Land |
| △ Triangle | Takeoff |
| L1 | Calibrate gyro |
| R1 | Toggle headless |

`Cross`, `Options`, `PS`, `Share`, `L2`, `R2` and the d-pad are intentionally
unbound.

The controller is **auto-detected**: press any button with the page focused
and the console switches to Gamepad mode automatically. Selecting Keyboard
manually sticks until the pad disconnects and reconnects. If the pad
disconnects or the window loses focus while in Gamepad mode, the UI falls back
to Keyboard mode after 500 ms and zeroes the throttle.

## 🎚️ Flight profiles

Select **Precise** (default), **Normal** or **Aggressive** under *Flight
profile*. All three are tuned gently for small-room flying:

| Profile | Accel ratio | Decel ratio | Expo | Immediate boost |
|---------|:-----------:|:-----------:|:----:|:---------------:|
| **Precise** *(default)* | 0.35 | 5.0 | 0.08 | 0.02 |
| **Normal** | 0.50 | 4.0 | 0.20 | 0.04 |
| **Aggressive** | 0.90 | 3.0 | 0.50 | 0.06 |

- `accel_ratio` sets keyboard ramp-up speed.
- `immediate_ratio` is the one-shot first-tick kick on a key press.
- `expo_factor` shapes the response curve (keyboard ramp and gamepad
  cyclic/yaw; gamepad throttle stays linear).
- `decel_ratio` is the brake / spring-back rate, intentionally kept high so
  sticks return to centre promptly on release.

## 🖥️ Web UI

The console at `/` is a full-bleed, single-screen dark cockpit. The chrome
scales from compact touch controls on phones and tablets up to full-size
readouts, quadrants and a wider controls drawer on desktop monitors:

- **Full-screen live video** — the raw `/mjpeg` stream fills the viewport.
  JPEG frames are forwarded untouched; no decoding, re-encoding or overlay is
  drawn into the video path. Phones and tablets keep the 4:3 feed uncropped;
  on wide desktop screens it fills the display edge to edge. While no
  validated live frames are arriving (or after the stream stalls for 2 s), a
  simulated standby frame reading **NO LIVE FEED** is shown; the raw feed
  fades in on top as soon as frames return.
- **Overlaid status** — translucent pills show the app title and current
  control mode top-left, and receiver status, live video link FPS and gamepad
  state top-right.
- **Numeric axes readout** — a centred pill at the top shows live `T / Y / P / R`
  values (throttle, yaw, pitch, roll). Below 1000 px wide it drops onto a
  second centred row under the status bar, and on narrow portrait phones it is
  hidden.
- **Axis quadrants** — two translucent cross-hair boxes sit centred along the
  bottom of the feed and show live stick intent: `Move · Roll / Pitch`
  (WASD / right stick) and `Turn / Alt · Yaw / Throttle` (Q/E and R/F / left
  stick). They scale with the screen on tablets and desktop and are hidden on
  phones, where the numeric readout still gives stick feedback.
- **Side-tucked controls** — a translucent handle on the right edge opens a
  glass controls drawer with Keyboard/Gamepad toggle, Takeoff/Land/E-Stop,
  Headless/Calibrate, flight profile selector, Photo and Record, plus Plugins
  when enabled. Close it with ×, a tap on the dimmed backdrop, or Escape.
- **Touch & safe areas** — overlays fade to 95% opacity on phones and tablets,
  controls use ≥40 px touch targets and respect `env(safe-area-inset-*)` for
  notched phones in landscape.

`/mjpeg` and `/stream` are interchangeable raw MJPEG endpoints and can be
opened directly in a browser, VLC or OpenCV.

## 🔌 API

All endpoints are served on the same origin as the console
(`http://127.0.0.1:8000` by default).

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | NiceGUI console |
| `GET` | `/health` | Liveness, drone type and start timestamp |
| `GET` | `/capabilities` | Supported commands / features |
| `GET` | `/status` | Control state, axes, video link stats, recording and plugins |
| `GET` | `/mjpeg` | Raw live MJPEG stream |
| `GET` | `/stream` | Alias of `/mjpeg` |
| `POST` | `/capture/photo` | Save the latest raw frame to `captures/` |
| `POST` | `/capture/video/start` | Start MJPEG-in-AVI recording (20 fps) |
| `POST` | `/capture/video/stop` | Stop recording and return the filename |
| `GET` | `/capture/status` | `{"recording": bool}` |
| `GET` | `/plugins` | Available and running plugins (requires plugins enabled) |
| `POST` | `/plugins/{name}/start` | Start a plugin |
| `POST` | `/plugins/{name}/stop` | Stop a plugin |
| `WS` | `/ws` | External control + heartbeat socket |

### WebSocket control (`/ws`)

```jsonc
// Analog sticks; also acts as the heartbeat (0.5 s failsafe for this source)
// mode: "latched" (default; "inc" is accepted as latched) or "abs"
{"type": "axes", "mode": "latched", "throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0}

// One-shot commands
{"type": "takeoff"}
{"type": "land"}
{"type": "estop"}          // alias: "emergency_stop"
{"type": "calibrate"}
{"type": "toggle_headless"}
```

Disconnecting the socket resets the controls. Inputs from `/ws` are treated as
a frontend source with a 0.5 s failsafe; plugins and other internal sources use
the 1.0 s failsafe.

## 📡 Legacy E88 protocol

### Control link — UDP 8090

Frames are sent at **25 Hz** in the stock app's 8-byte format:

| Byte | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|:----:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Value | `0x66` | roll | pitch | throttle | yaw | flags | checksum | `0x99` |

- Cyclic sticks (roll/pitch/yaw) are centred at `128` within a `50..200` safe
  range; throttle maps upward from `128`.
- Flag bits: `0x01` takeoff, `0x02` land, `0x04` stop, `0x10` headless,
  `0x80` calibrate.
- One-shot flags pulse for 20 ticks (0.8 s); E-stop pulses for 50 ticks (2 s).
- Sanitising nudges any stick or checksum byte equal to the `0x66` / `0x99`
  framing bytes forward by one. The checksum is the XOR of the sanitised roll,
  pitch, throttle, yaw and flags bytes, sanitised the same way.

### Video link — UDP 8080

- The receiver sends the `Bv` start command to the drone's video port.
- Incoming `TZH`-framed (or raw) JPEG chunks are reassembled and strictly
  validated with `simplejpeg` (libjpeg-turbo).
- Validated frames are published untouched; partial or mid-gap fragments are
  dropped instead of shown.

### E88 WiFi_CAM capabilities

| Supported | Not supported by firmware |
|-----------|---------------------------|
| Takeoff, land, E-stop, calibrate gyro, toggle headless | Turtle mode, flips, altitude hold, camera tilt/switch, speed control |

## ⚙️ Configuration

Settings come from environment variables, optionally loaded from `.env` in
the repository root. See [`.env.example`](.env.example) for a ready-to-copy
template.

| Variable | Default | Description |
|----------|---------|-------------|
| `DRONE_IP` | `192.168.4.153` | Drone AP-mode address |
| `CONTROL_PORT` | `8090` | UDP control port |
| `VIDEO_PORT` | `8080` | UDP video port |
| `CONTROL_RATE` | `25.0` | Control packet rate in Hz |
| `FRONTEND_TIMEOUT_S` | `0.5` | Frontend / browser axis failsafe in seconds |
| `CONTROL_FAILSAFE_TIMEOUT_S` | `1.0` | Failsafe for non-frontend sources, e.g. plugins (seconds) |
| `WEB_HOST` | `127.0.0.1` | Web UI / API bind address |
| `WEB_PORT` | `8000` | Web UI / API port |
| `PLUGINS_ENABLED` | `false` | Enable optional open-loop manoeuvre plugins |
| `CAPTURES_DIR` | `<repo>/captures` | Photo and video capture output directory |
| `LOG_LEVEL` | `INFO` | Python log level |
| `FLIGHT_LOG_CONTROLS` | `true` | Periodically log stick intent at debug level |
| `RC_DEBUG_PACKETS` | `false` | Reserved; parsed but not currently wired to the adapter |

### Plugin tuning variables

| Variable | Default | Plugin |
|----------|---------|--------|
| `AUTOPILOT_CIRCLE_DURATION_S` | `12.0` | `CircleManeuverPlugin` |
| `AUTOPILOT_CIRCLE_FORWARD` | `0.25` | `CircleManeuverPlugin` |
| `AUTOPILOT_CIRCLE_YAW` | `0.15` | `CircleManeuverPlugin` |
| `AUTOPILOT_SQUARE_LEG_S` | `2.0` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_TURN_S` | `1.0` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_SPEED` | `0.30` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_YAW_SPEED` | `0.6` | `SquareManeuverPlugin` |

## 🛡️ Safety model

| Guard | Behaviour |
|-------|-----------|
| **25 Hz control loop** | Stock app cadence; one-shot flags pulse for 20 ticks (0.8 s), E-stop for 50 ticks (2 s) |
| **Failsafe watchdog** | Browser/UI input is neutralised after 0.5 s (other sources 1.0 s) |
| **Abs-mode failsafe** | Falls back to latched idle; fresh gamepad input restores direct mapping |
| **Latched-throttle resets** | Land, E-stop, calibrate, mode switch, window blur / tab hide, WebSocket disconnect |
| **Gamepad fallback** | Disconnect or blur in Gamepad mode falls back to Keyboard after 500 ms and zeroes throttle |
| **Single `Bv` guard** | Starting a second video receiver raises `RuntimeError` |
| **Corrupt-frame drop** | `simplejpeg` validates every frame; partial or invalid JPEGs are dropped |
| **Packet sanitiser** | Stick bytes and checksum are nudged past the `0x66` / `0x99` framing bytes |
| **Plugin auto-stop** | Manual stick or button input stops any running plugin |

> [!WARNING]
> Failsafes are a safety net, not a licence to fly near people or fragile
> things. Keep clear of the propellers while testing and prefer the **Precise**
> profile indoors.

## 🧪 Development

```bash
# Tests (no drone required)
uv run pytest

# Lint
uv run ruff check .

# Type check
uv run ty check --python .venv kestrel_e88
```

`uv sync` creates `.venv` from `pyproject.toml` and `uv.lock` and installs the
dev dependency group (`pytest`, `httpx`, `ruff`, `ty`).

### Project layout

```text
kestrel_e88/               repo root
├── kestrel_e88/
│   ├── config.py          Settings dataclass + .env loader
│   ├── runtime.py         AppState (model, controller, receiver, hub, plugins)
│   ├── models/            Stick model, control profiles, video frame
│   ├── control/           Control strategies + 25 Hz FlightController
│   ├── protocol/          Legacy RC packet encoder + UDP MJPEG video adapter
│   ├── services/          Video pipeline (hub, recorder, pump), Plugins
│   └── web/               FastAPI app, NiceGUI UI, REST/WS API, static assets
├── tests/                 pytest suite (control, protocol, video, API, UI)
├── docs/screenshot.jpg    Console screenshot used in this README
├── .env.example           Configuration template
├── pyproject.toml         Project metadata, dependencies, tool config
├── uv.lock                Locked dependency versions
└── README.md
```
