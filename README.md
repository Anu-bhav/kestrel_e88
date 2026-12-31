<div align="center">

# Kestrel E88

**Python-only flight control, live video and safety stack for the E88 WiFi_CAM drone.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![NiceGUI](https://img.shields.io/badge/UI-NiceGUI-4f8ef7?style=flat-square)](https://nicegui.io/)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9?style=flat-square)](https://docs.astral.sh/uv/)
![Video](https://img.shields.io/badge/video-raw%20%2B%20enhanced-16a34a?style=flat-square)

![Kestrel E88 console showing live raw drone video with top-centred axis readout, bottom-centred quadrants and the side-tucked controls handle](docs/screenshot.jpg)

<sub>Actual screenshot from a connected E88 WiFi_CAM (~22 fps, 16:9 desktop layout): untouched raw live video (the default console view, `/mjpeg`), overlaid status, top-centred T/Y/P/R readout, bottom-centred axis quadrants and the side-tucked Controls handle. The drawer's Video toggle switches to the opt-in Enhanced display stream.</sub>

</div>

---

**Kestrel E88** is the canonical control stack for the **E88 WiFi_CAM**
variant (`192.168.4.153`). One Python process connects to the drone over UDP,
serves a full-screen browser console, and exposes an HTTP/WebSocket API. There
is no Node/npm build and no AI pipeline. Two video paths leave the same UDP
stream: the drone's raw JPEGs are forwarded byte-for-byte on `/mjpeg` and are
the **default console view**, while a separate opt-in enhanced display stream
on `/mjpeg/enhanced` (selectable via the drawer's Video toggle) runs non-local
means luma denoise, a motion-adaptive temporal blend, thresholded edge
sharpening and chroma cleanup without dropping the native ~22 fps cadence.

## ✨ Highlights

- **Single Python process** — [NiceGUI](https://nicegui.io) console, FastAPI
  REST/WS API and both drone UDP links share one runtime and one port.
- **Raw live video by default at native FPS** — validated JPEG frames from the
  drone are forwarded untouched to `/mjpeg` and `/stream` (the console's
  default view). One UDP `Bv` consumer feeds every MJPEG client through an
  in-process `FrameHub` with drop-oldest fan-out, per-hub publish timestamps
  and stall detection (`/video/health`, manual `/video/enhanced/reset`).
- **Opt-in enhanced display** — the drawer's **Video** toggle can switch the
  console to `/mjpeg/enhanced`: non-local means luma denoise → motion-adaptive
  temporal blend (averages residual grain only where the scene is still) →
  thresholded edge sharpening → gentle contrast → chroma cleanup → accurate
  JPEG encode, on a supervised worker thread (timeout → raw fallback →
  self-healing reset) with a single-slot latest-frame buffer (~14 ms per frame
  on the development host, and zero CPU while nobody watches it). On live
  captures this cuts flat-wall temporal grain by ~48% versus raw while keeping
  wood slats and frame edges crisp. The raw path is never touched by the
  enhancer.
- **Keyboard + PS4 controller + touch pads** — gentle, small-room profiles;
  PS4 pads are auto-detected and mapped with a tension-free `0.08` deadzone,
  and phones get two on-screen virtual sticks (left: yaw/throttle,
  right: roll/pitch) with a configurable lift-off behaviour (hold **hover** or
  drop to **idle**). Absolute sticks (gamepad, touch and `/ws` abs input) use
  a dedicated per-profile expo curve and cyclic/yaw gain cap plus a persisted
  **Stick sensitivity** slider so small stick movements stay gentle; **R1**
  arms the drone through the safety preflight.
- **Pilot ownership & command policy** — one active pilot lease at a time,
  visible in the drawer with **Take control** / **Release control**.
  Flight-affecting commands (`takeoff`, `calibrate`, headless, profile) are
  rejected while another client flies; **Land** and **E-Stop** are always
  global; running plugins never block and are cancelled by real input.
- **Arming & preflight** — the controller starts **disarmed**; a preflight
  check (control loop, video receiver, live video, neutral sticks, plugins
  idle) gates arming, motion, takeoff and plugins. <kbd>Space</kbd> is a
  global E-Stop hotkey.
- **One console truth** — the UI mirrors the controller's accepted state
  (axes, armed, mode, ownership) via a pure, unit-tested input state machine
  and resets its local throttle/keys on every disarmed transition or rejected
  push, so stale input is never re-sent after a disarm/re-arm.
- **Input tuning that persists** — deadzone, stick sensitivity, per-axis
  inversion, flight profile, key bindings and touch lift-off mode are
  validated, applied server-side and saved to `data/input.json` (configurable
  via `INPUT_CONFIG_PATH`), with conflict detection plus reset / export /
  import.
- **Safety first** — 25 Hz control loop, per-source leases with watchdog
  failsafes, latched-throttle resets, plugin preflight/countdown/abort
  envelope, corrupt-frame rejection and protocol framing protection.
- **Responsive console** — live video fills the viewport on phone, tablet and
  desktop, with translucent status pills, compact axis quadrants and a
  side-tucked controls drawer over the feed. A standby frame is shown whenever
  no live video is arriving.
- **Honest tools** — raw-frame photo capture refuses stale frames, MJPEG-in-AVI
  recording reports real success/failure (no fake filenames), a capture manager
  (list/download/delete), flight diagnostics with JSONL event log and export,
  and optional open-loop manoeuvre plugins.
- **Verified without hardware** — protocol wire-byte golden tests and a
  fake-drone end-to-end flight scenario (real UDP sockets, real 8-byte frames)
  run in CI alongside unit, API/WS, security and UI tests.

> [!NOTE]
> The E88 WiFi_CAM firmware supports **takeoff, land, E-stop, calibrate,
> headless toggle, the `0x08` flip/roll stunt (opt-in, off by default), per-axis
> trims and camera image rotate (`Bx`)**. Turtle mode, altitude hold, camera
> tilt and speed control are not part of the protocol, and camera switch (`By`)
> only applies to the H264 camera variant; `/capabilities` reports the exact
> support matrix including the probed `camera_type`.

## 🚀 Quick start

**Prerequisites:** Python 3.11+ (developed on 3.15.3), [uv](https://docs.astral.sh/uv/),
and a host connected to the E88's Wi-Fi access point.

```bash
git clone git@github.com:Anu-bhav/kestrel_e88.git
cd kestrel_e88

# 1. Create .venv and install the project + dev tools (pytest, httpx, ruff, ty)
uv sync

# 2. Configure (optional — defaults target the E88 and live video)
cp .env.example .env

# 3. Start the console, API and drone links
uv run kestrel-e88          # console-script entry point
# …or equivalently:
uv run python -m kestrel_e88
```

Open **<http://127.0.0.1:8000>** — the console, REST API and `/mjpeg` share the
same port. The `.env` file at the repository root is loaded automatically;
process environment variables take precedence.

> [!NOTE]
> Running the console on an Android phone (Termux + proot Ubuntu, `uv`, and a
> Bluetooth PS4 controller)? See
> [docs/termux-proot.md](docs/termux-proot.md).

> [!TIP]
> To reach the console from another device on your network, set
> `WEB_HOST=0.0.0.0` in `.env`. Non-loopback binds log a warning because the
> app has **no authentication** (WebSocket authentication is intentionally
> waived for this project); the Host allowlist and same-origin checks below
> still apply.

## 🏗️ Architecture

The console is a **mirror, not the source of truth**: the browser pushes
input snapshots over `/ws/ui`, a pure state machine (`web/console_state.py`)
turns them into controller writes, and every displayed value (axes, armed,
mode, ownership) is read back from the controller snapshot. The controller is
a single-writer arbiter with per-source leases; the frame pump, recorder,
enhancer and plugins are services around it.

```mermaid
flowchart LR
    subgraph Browser["Browser"]
        direction TB
        UI["NiceGUI console<br/>raw feed by default<br/>enhanced toggle in drawer"]
        JS["input.js + console.js<br/>keyboard, Gamepad API, touch pads"]
        UI <--> JS
    end

    subgraph Core["Single Python process"]
        direction TB
        Sec["SecurityMiddleware<br/>host allowlist, origin, headers"]
        Web["FastAPI + NiceGUI<br/>REST + /ws + /ws/ui"]
        Reg["UiInputRegistry<br/>connection-bound client ids"]
        CS["ConsoleInput<br/>pure input state machine"]
        FC["FlightController<br/>25 Hz loop, leases,<br/>ownership + command policy"]
        RC["E88RcProtocolAdapter"]
        RX["VideoReceiverService<br/>UDP 8080 JPEG"]
        Pipe["VideoPipeline<br/>raw + enhanced hubs,<br/>stall watchdog"]
        Enh["FrameEnhancer thread<br/>supervised, latest-frame-only"]
        Cap["CaptureService<br/>photo + AVI sessions"]
        Plugins["PluginManager<br/>preflight/countdown/abort"]
        Diag["DiagnosticsRecorder<br/>JSONL events"]
    end

    Drone["E88 WiFi_CAM<br/>192.168.4.153"]

    JS -- "30 Hz snapshots" --> Sec --> Web
    Web --> Reg --> CS --> FC
    FC -- "8-byte frames at 25 Hz" --> RC
    RC -- "UDP 8090" --> Drone
    Drone -- "UDP 8080" --> RX
    RX --> Pipe
    Pipe -- "raw /mjpeg (default)" --> UI
    Pipe -- "newest raw frame" --> Enh
    Enh -- "enhanced /mjpeg/enhanced (opt-in)" --> EnhHub["Enhanced FrameHub"]
    EnhHub --> UI
    Pipe --> Cap
    Pipe -- "frames while active" --> Plugins
    FC --> Diag
```

| Component | Location | Responsibility |
|-----------|----------|----------------|
| `FlightController` | `kestrel_e88/control/flight_controller.py` | Single-writer 25 Hz control loop, per-source leases, arming, **pilot ownership + command policy** (`try_command` → structured `ControlResult`), `claim_control`/`release_control` override, watchdog failsafes |
| Command constants | `kestrel_e88/control/commands.py` | Shared command sets, wire aliases (`emergency_stop` → `estop`), safety vs flight command split |
| `E88RcModel` | `kestrel_e88/models/` | Stick model (128 centre, 50..200 safe range) and flight profiles |
| `E88RcProtocolAdapter` | `kestrel_e88/protocol/e88_rc.py` | Encodes and sends 8-byte UDP control frames |
| `VideoReceiverService` | `kestrel_e88/services/video.py` | Single `Bv` UDP consumer, camera-type probe, `Bw`/`Bx`/`By` commands, reconnects with backoff |
| `VideoPipeline` / `FrameHub` | `kestrel_e88/services/video.py` | Fans out raw JPEGs untouched, feeds recorder/plugins, runs the enhanced-display worker with **stall watchdog + manual reset**, per-hub publish timestamps and `health_snapshot()` |
| `FrameEnhancer` / `PerformanceMonitor` | `kestrel_e88/services/enhance.py` | JPEG → JPEG enhancement chain, per-stage timings and rolling processing-time / FPS statistics |
| `CaptureService` | `kestrel_e88/services/capture.py` | Atomic photos, worker-thread AVI recorder with **session state machine** (`recording → completed/failed`, honest `RecordingResult`), capture list/resolve/delete |
| `DiagnosticsRecorder` | `kestrel_e88/services/diagnostics.py` | Queue + writer thread, JSONL event log with size rotation, ring buffer, export |
| `InputConfigStore` | `kestrel_e88/services/input_config.py` | Validated, atomically persisted input tuning (deadzone, stick sensitivity, invert, profile, bindings, **touch release mode**) with duplicate-binding conflict detection |
| `PluginManager` | `kestrel_e88/services/plugins.py` | Single active plugin, latest-only frames, lifecycle cleanup, **preflight gate + start countdown + auto-abort** (stale video, disarm, owner change), phase/countdown/last-abort status |
| `Settings` / `EnhancementSettings` / `PluginSettings` | `kestrel_e88/config.py` | Environment / `.env` configuration (`.env` + real env precedence, strict finite parsing) |
| Console state machine | `kestrel_e88/web/console_state.py` | Pure, NiceGUI-free `ConsoleInput`: snapshots → controller writes, disarmed/rejected resets, mode switches, touch lift-off, gamepad auto-select; fully unit-tested |
| `UiInputRegistry` | `kestrel_e88/web/ui_input.py` | Latest snapshot per browser client with a 0.5 s stale window and **connection-bound ids** (claim/owns/release) |
| Security middleware | `kestrel_e88/web/security.py` | Host allowlist, scheme-aware same-origin/CSRF checks, security headers |
| NiceGUI console + API | `kestrel_e88/web/` | Full-screen UI, typed Pydantic schemas, REST endpoints, `/mjpeg`, `/mjpeg/enhanced`, `/ws`, `/ws/ui` with throttled malformed-message logging |

## 🎞️ Video pipeline & image enhancement

Kestrel E88 serves two video paths from the same validated UDP stream:

| Path | Endpoint(s) | What it is |
|------|-------------|------------|
| **Raw** *(default console view)* | `/mjpeg`, `/stream` | Drone JPEGs forwarded byte-for-byte; no decode or re-encode. The reference path for judging obstacles and distances. |
| **Enhanced** *(opt-in via the drawer's Video toggle)* | `/mjpeg/enhanced`, `/stream/enhanced` | Separate display stream: non-local means luma denoise → motion-adaptive temporal blend → thresholded edge sharpen → gentle contrast → chroma cleanup → accurate JPEG encode. Falls back to raw frames automatically if enhancement is disabled or fails. |

> **Raw stays the default console view.** The untouched `/mjpeg` feed is the
> reference path for obstacles and distances. The opt-in Enhanced stream now
> uses the NLM + temporal chain below — visibly cleaner than raw on flat walls
> and much cleaner than the earlier Gaussian-coring defaults; switch to it via
> **Video → Enhanced** in the drawer.

### Enhancement chain

1. **Decode** — `simplejpeg` (libjpeg-turbo) to BGR with accurate IDCT (`fastdct=False`) and fast chroma upsampling (`fastupsample=True`).
2. **Separate luma** — BGR → LAB; luma denoise/sharpening and chroma cleanup act on separate channels so colour balance is preserved.
3. **Non-local means luma denoise** — default `ENHANCE_DENOISE=nlmeans`: `cv2.fastNlMeansDenoising` on the L channel only with `h = ENHANCE_NLM_H = 3.0` and 7×7 template/search windows (OpenCV's default search window of 21 costs ~60 ms per 640×480 frame; 7×7 costs ~10 ms). The classic `gaussian` and `bilateral` base/detail-coring modes and `none` remain selectable through `ENHANCE_DENOISE`.
4. **Motion-adaptive temporal blend** — default `ENHANCE_TEMPORAL_ALPHA = 0.55`: compare the denoised luma with the previous denoised output. Pixels whose difference is below `2.0` luma levels blend with weight `alpha`; pixels above `10.0` use the current frame only (linear ramp between): `out = prev·w + cur·(1−w)`, `w = alpha · clip((10 − |cur − prev|) / 8, 0, 1)`. This averages residual grain only where the scene is still. History is dropped after `reset()`, a frame-size change, or a pause longer than `0.2 s` (e.g. nobody was watching Enhanced), so stale frames are never blended in.
5. **Optional CLAHE** — `ENHANCE_CLAHE_CLIP` (clip limit, fixed `8×8` tiles) is applied to the denoised luma and defaults to `0.0` (off): live multi-frame tests showed positive clip levels brought flat-wall grain straight back (1.43 raw → 1.62 at clip 1.5).
6. **Thresholded edge sharpening** — a high-threshold unsharp mask on luma (`ENHANCE_USM_RADIUS = 1.4`, `ENHANCE_USM_AMOUNT = 0.60`, gate `T = ENHANCE_USM_THRESHOLD = 3`) restores crispness after denoising: detail below `0.5·T = 1.5` luma levels is ignored (flat-wall grain is not re-amplified), detail above `1.5·T = 4.5` is added fully, with a linear ramp between. In the classic `gaussian`/`bilateral`/`none` modes, `ENHANCE_USM_RADIUS`/`AMOUNT`/`THRESHOLD` keep their original base/detail-coring or classic-USM meanings.
7. **Gentle global contrast** — luma gain `ENHANCE_CONTRAST_GAIN = 1.03` around LAB neutral `128`.
8. **Chroma cleanup** — Gaussian blur on LAB `a`/`b` only (`ENHANCE_CHROMA_SIGMA = 4.0`), then optional chroma gain (`ENHANCE_COLOR_GAIN = 1.0`).
9. **Optional stages (off by default)** — second fine-detail unsharp pass (`ENHANCE_EDGE_AMOUNT`, radius `0.6`), cubic upscaling (`ENHANCE_SCALE = 1.0`).
10. **Encode** — `simplejpeg` JPEG quality `88`, 4:2:0 chroma, accurate IDCT (`fastdct=False`).

| Before — raw `/mjpeg` (console default) | After — opt-in enhanced `/mjpeg/enhanced` |
|:---:|:---:|
| ![Raw 640x480 frame from the E88 feed](docs/enhance_raw.jpg) | ![Enhanced 640x480 frame with the default settings](docs/enhance_default.jpg) |
| Raw JPEG · 15,854 B · wall temporal noise 1.43 · wall spatial noise 2.02 | Enhanced · 24,508 B · wall temporal noise 0.75 · wall spatial noise 1.15 |

<sub>Actual 640×480 frame (frame 45 of a 90-frame live capture from the E88 feed, lights on, 21.9 fps, not upscaled) processed sequentially with the production defaults. Across all 90 frames the wall is far cleaner than raw (temporal noise 1.43 → 0.75, spatial noise 2.02 → 1.15, chroma noise 2.17 → 1.30) while wood slats stay crisp (slat gradient 2.40 → 2.20, strongest frame/outlet edge gradient 53 → 75); the full live evaluation is below. The enhanced view is a display aid, not a substitute for the raw feed when judging obstacles or distances — the console defaults to **Raw** (`/mjpeg`), and enhanced is opt-in via **Video → Enhanced**.</sub>

![Comparison of the raw frame and enhancement alternatives](docs/enhance_options.jpg)

<sub>Live 90-frame evaluation on the same real 640×480 scene (lights on); tiles show frame 45 downscaled to 320×240 for this README. **Enhanced — default** cuts flat-wall noise well below raw (temporal 0.75 vs 1.43, spatial 1.15 vs 2.02, chroma 1.30 vs 2.17) while keeping wood slats (slat gradient 2.20 vs 2.40 raw) and making edges crisper (edge gradient 75 vs 53). **Old Gaussian defaults** barely changed temporal wall grain (1.37) and grain inflated wood Laplacian variance (32.1 vs 23.3 raw). **Spatial NLM only** (no temporal blend) left wall flicker at 1.07 and frames 1.5 KB larger. **NLM h=2** keeps more texture but the wall stays slightly grainier (spatial 1.20); **NLM h=10 (rejected)** smears the slats (slat gradient 1.17, wood Laplacian variance 4.2). **Edge sharpen off** leaves slats soft (slat gradient 1.90, edge gradient 54). **CLAHE 1.5 (rejected)** brings wall grain and halos back (temporal 1.62, edge gradient 117). **Upscale 1.5×** grows frames to 960×720 and the stream to 46 KB without adding detail.</sub>

### Worker model & fallbacks

- **Raw is never touched** — validated frames go straight to the raw `FrameHub`, recorder and plugins before the enhancer sees a copy. The raw path has no decode, re-encode or overlay. Photo capture and recording also use raw frames.
- **Dedicated thread, latest frame only** — `FrameEnhancer` runs on its own thread with a single-slot pending buffer. If a new frame arrives while the previous pending frame is still waiting, the old one is overwritten and counted in `skipped_total`; latency cannot build up from queued frames.
- **Supervised worker** — a watchdog thread bounds each enhancement call: a hung enhance is abandoned after `ENHANCE_TIMEOUT_S`, the stream falls back to raw, and a generation guard guarantees the stale worker can never publish again. `POST /video/enhanced/reset` (or the drawer's **Reset enhanced** button) clears the fallback state and restarts the worker — recovery is verified by tests, no app restart needed.
- **Lazy CPU use** — frames are submitted for enhancement only while at least one client is connected to `/mjpeg/enhanced`; raw-only viewers cost zero enhancement CPU. Hub fan-out is likewise skipped while no MJPEG client is connected (frame timestamps, the recorder and plugin delivery still update every frame). Temporal history is dropped after any 0.2 s gap between processed frames, so returning to Enhanced or a stalled stream never blends an old frame.
- **Per-frame failure isolation** — if enhancement raises, the raw JPEG is published on the enhanced stream for that frame. After 3 consecutive failures (`failed_total`), the pipeline switches the enhanced hub to raw passthrough at runtime (`fallback: true`, `display: "raw"`). With `ENHANCE_ENABLED=false` the worker is not started and both paths serve raw frames.
- **Stall handling** — both hubs track their own publish timestamps, so an enhanced-stream stall is detected independently of raw. After 5 s without frames, hubs close their MJPEG clients and the console falls back to the **NO LIVE FEED** standby frame. The console's 2 s freshness check uses the raw frame timestamp, so enhanced and raw share the same live/stale state. `GET /video/health` reports per-hub clients, ages, stalls and the enhancer state (`active` / `fallback` / `degraded` / `disabled`).
- **Observability** — `/status` exposes `video.display` (`"enhanced"` or `"raw"`), the full `video.health` snapshot, `video.enhancement` (`enabled`, `active`, `fallback`, `processing_ms`, `p95_ms`, `processing_fps`, `processed_total`, `failed_total`, `skipped_total`, `clients`, `settings`, `samples`, `enhanced_frame_age_s`) and per-hub client counts (`mjpeg_clients_raw`, `mjpeg_clients_enhanced`). `PerformanceMonitor` keeps a rolling 100-sample window of processing durations.

### Research & benchmarks

**Test setup.** Real E88 WiFi_CAM (`192.168.4.153`), **90 consecutive 640×480 frames** captured from the live `/mjpeg` stream (~21.9 fps, lights on, raw JPEG average **15.9 KB**); all 90 frames are used for every metric below. Earlier single-frame and Gaussian-coring evaluations missed the problem visible in live playback — residual grain on flat walls — so this round measures temporal noise across consecutive frames plus region-level detail checks:

- **Flat wall** (`y 40:320, x 15:200`) — `wall_t`: temporal std of luma across the 90 frames (lower = less flicker/grain); `wall_s`: mean spatial Laplacian std (lower = less static micro-noise); `wall_ct`: temporal std of LAB chroma (lower = less colour noise).
- **Wood slats** (`y 90:360, x 450:620`) — `slats` (`wood_dy`): mean vertical luma gradient (structure/contrast of the slats; higher = crisper slats); `wood_lap`: mean Laplacian variance (grain also inflates this, so judge alongside slats and visual crops).
- **Door frame / outlet edge** (`y 20:360, x 230:430`) — `maxgrad`: mean strongest horizontal luma gradient (higher = sharper edges; far above raw = halos/over-sharpening).
- **Brightness** — wall mean 154.4 → 155.6 and wood mean 67.8 → 66.3 with the 1.03 contrast gain, with no clipping problem (enhanced luma max 215).

Benchmarks ran in WSL2 Ubuntu on an Intel i9-13900KF host with Python 3.15.3, OpenCV 5.1.0, simplejpeg 1.10.1 and NumPy 2.5.5, using the production `FrameEnhancer` via `scratch/bench_live_clean.py` with OpenCV's default threading (timings vary by ~1 ms with host load). Phone (S22 Plus) browser latency was **not** measured on this host — the numbers are host measurements and should be verified on the target device.

**Runtime instrumentation.** `video.enhancement.stages_ms` reports rolling per-stage means (`decode`, `denoise`, `sharpen`, `color`, `encode`, `total`) in `/status` and the console diagnostics panel, and `ENHANCE_OPENCV_THREADS` optionally caps OpenCV's worker threads (`cv2.setNumThreads`; `0` keeps the auto default). The timings above were measured on the connected E88 with default OpenCV threading; after the live drone route became unavailable on this host the production numbers were not re-run — use the stage readout and the scripts in `scratch/` to re-measure on the target machine.

**Per-operation microbenchmarks (640×480 real frame, 40 runs).**

| Operation | Mean / p95 ms | Finding |
|-----------|:-------------:|---------|
| `simplejpeg` decode → BGR, accurate IDCT (`fastdct=False`, `fastupsample=True`) | 0.33 / 0.34 | Accurate libjpeg-turbo decode |
| BGR → LAB + split | 0.25 / 0.27 | Separates luma from chroma |
| `fastNlMeansDenoising` L-only, h=3, 7×7 template / 7×7 search | 9.87 / 10.07 | Chosen — cuts flat-wall grain while keeping edges |
| `fastNlMeansDenoising` L-only, h=3, 7×7 template / 21 search (OpenCV default) | 59.93 / 61.16 | Rejected — 6× slower, overruns the 40 ms frame interval |
| Gaussian blur on L, σ 1.4 (edge-sharpen base) | 0.11 / 0.15 | Cheap; forms the detail layer for thresholded sharpening |
| Chroma Gaussian on a/b, σ 4.0 | 1.00 / 1.27 | Chosen — removes colour flicker |
| LAB → BGR + merge | 0.51 / 0.54 | Recombines luma and chroma |
| `simplejpeg` encode, q88, 4:2:0, accurate IDCT | 0.39 / 0.42 | Chosen — accurate IDCT encode |

On the denoised frame-45 test frame, a fresh q88 encode is 26,114 B with 4:2:0 versus 32,050 B with 4:2:2 (+~6 KB, ~23% larger); 4:2:0 matches the drone's own chroma layout.

**Live multi-frame ablation (all 90 frames; default OpenCV threading, 640×480, production `FrameEnhancer`).**

| Configuration | Mean / p95 ms | Avg bytes | wall_t | wall_s | wall_ct | wood_lap | slats | maxgrad | Verdict |
|---------------|:-------------:|:---------:|:------:|:------:|:-------:|:--------:|:-----:|:-------:|---------|
| Raw `/mjpeg` | — | 15,884 | 1.43 | 2.02 | 2.17 | 23.3 | 2.40 | 53 | Reference |
| **Default (chosen)** | **14.19 / 14.89** | 24,545 | **0.75** | **1.15** | **1.30** | 19.6 | 2.20 | 75 | Clean wall, slats and edges crisp |
| Old Gaussian defaults (coring, q85) | 2.76 / 3.03 | 23,913 | 1.37 | 1.81 | 1.67 | 32.1 | 2.60 | 63 | Rejected — temporal grain barely changed |
| Spatial NLM only (`temporal_alpha=0`) | 13.65 / 14.29 | 26,023 | 1.07 | 1.29 | 1.29 | 22.3 | 2.34 | 75 | Cleaner, but wall flicker remains; larger frames |
| NLM h=2 (gentler) | 14.24 / 15.10 | 25,857 | 0.78 | 1.20 | 1.30 | 26.2 | 2.45 | 75 | More texture, slightly grainier wall |
| NLM h=4 | 14.12 / 14.76 | 23,658 | 0.74 | 1.14 | 1.30 | 15.6 | 1.99 | 73 | Slightly softer slats |
| NLM h=8 | 14.39 / 15.07 | 21,663 | 0.74 | 1.13 | 1.30 | 6.2 | 1.34 | 67 | Rejected — slats smeared |
| NLM h=10 | 14.18 / 14.81 | 21,113 | 0.73 | 1.13 | 1.30 | 4.2 | 1.17 | 65 | Rejected — over-smoothed slats |
| Edge sharpen off (`usm_amount=0`) | 13.48 / 14.17 | 23,292 | 0.75 | 1.15 | 1.30 | 11.5 | 1.90 | 54 | Slats and frame edges soft |
| CLAHE 1.5 | 14.70 / 15.47 | 36,663 | 1.62 | 1.84 | 1.29 | 101.1 | 5.43 | 117 | Rejected — wall grain and halos return |
| Chroma cleanup off (`chroma_sigma=0`) | 12.96 / 13.59 | 24,817 | 0.78 | 1.23 | 2.30 | 19.7 | 2.20 | 75 | Colour noise/flicker returns |
| Upscale 1.5× (960×720) | 15.28 / 15.76 | 47,494 | 0.73 | 0.99 | 1.31 | 26.7 | 0.61 | 45 | No new detail; pixel-scale metrics not comparable |
| Quality 85 | 14.09 / 14.68 | 21,170 | 0.75 | 1.07 | 1.26 | 19.6 | 2.19 | 75 | Saves ~3.4 KB; slightly more edge ringing in 4× crops |
| Quality 90 | 14.18 / 14.80 | 27,362 | 0.74 | 1.17 | 1.33 | 19.6 | 2.20 | 75 | +2.8 KB with no visible gain |

A **JPEG quality check** on the same 90 frames (q85 / q88 / q90 → 21.2 / 24.5 / 27.4 KB): q85 saves ~3.4 KB per frame but shows slightly more ringing on hard edges in 4× crops, while q90 adds ~2.8 KB with no visible gain, so q88 is kept.

**Motion / ghosting check.** On an 8-frame synthetic 3 px/frame pan of a real frame, the production temporal blend (alpha 0.55) compared with spatial-only production output differed by only **0.84–0.86 luma levels MAE, p99 3.0, max 9–12** at pan frames 2, 4 and 7: moving edges exceed the 10-level motion threshold and take the current frame, so trails stay well below visibility. On the real static captures the temporal blend cut wall temporal noise from 1.07 (spatial NLM only) to 0.75 and average frame size from 26.0 KB to 24.5 KB for ~0.5 ms extra.

**Live real-drone smoke test** (server restarted with these defaults; `scratch/bench_stream.py http://127.0.0.1:8000 8` read `/mjpeg` and `/mjpeg/enhanced` concurrently for 8 s from the connected E88, with two console tabs watching raw): raw **177 frames / 22.1 fps**, 640×480, avg **15.8 KB** (15,623–16,031 B), 0 errors; enhanced **176 frames / 22.0 fps**, 640×480, avg **24.2 KB** (23,943–25,910 B), 0 errors. Server `/status` after the run: processed_total 177, failed 0, skipped 0, rolling processing mean **14.43 ms** / p95 **15.63 ms** at 23.3 processing fps (isolated `FrameEnhancer` runs faster at 14.19 ms mean above). The isolated fake-drone test at **25 fps** (close to the real feed's ~22 fps and 25 Hz control cadence) likewise delivered **25.0 fps on both streams** (125 frames in 5 s, 0 errors, 0 failed / 0 skipped, processing mean 14.45 ms / p95 15.22 ms after the run, 26.0 processing fps). Raw frames stay byte-for-byte the validated UDP payloads; the raw hub never waits on the enhancer.

### Why these defaults

- **No upscaling** — the feed is natively 640×480; 1.5× upscaling grew the stream from 24.5 KB to 47.5 KB, took 15.3 ms instead of 14.2 ms and spread the same detail over 2.25× more pixels without adding information. `ENHANCE_SCALE` remains available if a larger display frame is wanted.
- **Non-local means luma denoise with 7×7 search, h=3** — the earlier default rejected NLM because OpenCV's default 21-pixel search window costs ~60 ms per frame. A 7×7 template/search window cuts that to ~10 ms and keeps the whole chain at ~14 ms, about one third of the 45 ms frame interval at 22 fps. h=3 is the texture/noise balance: h=2 leaves more wall grain (`wall_s` 1.20 vs 1.15) and larger frames (25.9 KB); h=4 softens the slats (`slats` 1.99 vs 2.20, `wood_lap` 15.6 vs 19.6); h=8 and h=10 smear them (`slats` 1.34 / 1.17, `wood_lap` 6.2 / 4.2). Denoising luma only keeps chroma cleanup dedicated and avoids the ~25 ms cost of `fastNlMeansDenoisingColored`.
- **Motion-adaptive temporal blend (alpha 0.55, gate 2–10 luma levels)** — spatial NLM alone left flat-wall temporal noise at 1.07 (spatial 1.29) and grew frames to 26.0 KB. Blending residual static grain with the previous denoised output drops `wall_t` to 0.75 and `wall_s` to 1.15 while frames shrink to 24.5 KB. Pixels that move more than 10 luma levels use the current frame only (ghost test above: 0.84–0.86 MAE), and history resets after a 0.2 s pause so returning to Enhanced never blends stale content.
- **Thresholded edge sharpening (radius 1.4, amount 0.60, threshold 3)** — with sharpening off, denoising leaves slats soft (`slats` 1.90, `maxgrad` 54 — no sharper than raw 53, `wood_lap` 11.5). Adding the gated mask restores slats (2.20, `wood_lap` 19.6) and frame/outlet edges (`maxgrad` 75) for ~0.7 ms with no change in wall noise (0.75 / 1.15). Because detail below 1.5 luma levels is ignored, flat-wall grain is not re-amplified; compared with raw, `maxgrad` rises 53 → 75 rather than the old-defaults / CLAHE halo territory (~107–117).
- **CLAHE off by default (`ENHANCE_CLAHE_CLIP=0`)** — live multi-frame testing shows it is the main grain amplifier on this feed: clip 1.5 pushes flat-wall temporal noise above raw (1.43 → 1.62), adds halos (`maxgrad` 53 → 117), inflates wood variance (23.3 → 101.1) and grows frames to 36.7 KB. It stays implemented and configurable for other scenes, but the shipped default is off.
- **Gentle contrast 1.03 + LAB chroma cleanup σ4.0** — contrast keeps wall/wood means close to raw (154.4 → 155.6, 67.8 → 66.3). Gaussian σ4.0 on LAB `a`/`b` cuts wall chroma temporal noise from 2.30 (cleanup off) to 1.30 (raw 2.17) for ~1.0 ms. Optional chroma gain stays 1.0 to preserve colour balance.
- **Second sharpening pass off** — the main gated mask already restores slat and edge crispness, so `ENHANCE_EDGE_AMOUNT` remains off by default (earlier rounds found the extra radius-0.6 pass made the image crunchier).
- **Accurate IDCT, q88, 4:2:0, 640×480** — accurate libjpeg-turbo decode/encode (0.33 / 0.39 ms on the test frame) avoids extra IDCT approximation error on fine detail; q88 / 4:2:0 is the quality/size balance (output averages 24.5 KB vs 15.9 KB raw; 4:2:2 would add ~6 KB per frame with no visible benefit).
- **Separate worker + latest-frame slot** — processing is ~14.2 ms mean / 14.9 ms p95 against ~45 ms between frames (~3× headroom at 22 fps, still comfortable at 25 fps); if the worker falls behind, the single-slot buffer drops stale frames instead of adding delay. Raw `/mjpeg` never waits on the enhancer, and enhancement failures fall back to raw instead of interrupting the feed.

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

All four axes are analog, with a `0.08` deadzone (rescaled) followed by the
active flight profile's **Stick expo** curve around centre, and cyclic/yaw
sticks are capped by its **Stick scale** multiplied by the persisted **Stick
sensitivity** (default `1.00`, tunable down to `0.30`). Throttle keeps its
full range (centre = hover, full up/down = max/idle) while still getting the
expo curve near hover. Buttons are edge-triggered, at most one command per
poll, in priority order
○ E-STOP > <span style="font-size:1.3em;line-height:1;vertical-align:-0.06em">□</span> Land > △ Takeoff > L1 Calibrate > R1 Arm:

| Button | Command |
|--------|---------|
| ○ Circle | E-STOP |
| <span style="font-size:1.3em;line-height:1;vertical-align:-0.06em">□</span> Square | Land |
| △ Triangle | Takeoff |
| L1 | Calibrate gyro |
| R1 | Arm (preflight-gated, works while disarmed; no-op when already armed) |

`Cross`, `Options`, `PS`, `Share`, `L2`, `R2` and the d-pad are intentionally
unbound. Headless mode is still available from the drawer's **Headless**
button, `/ws` commands (`{"type": "toggle_headless"}`) and
`FlightController.try_command("toggle_headless")`.

The controller is **auto-detected**: when a pad connects the console switches
to Gamepad mode automatically — even while disarmed, so **R1** can arm it.
Selecting Keyboard manually sticks until the pad disconnects and reconnects;
pad buttons are only active in Gamepad mode. If the pad disconnects or the
window loses focus while in Gamepad mode, the UI falls back to Keyboard mode
after 500 ms and zeroes the throttle.

### Touch — `Touch` mode

On touch devices the drawer offers a **Touch** toggle that reveals two
on-screen pads mapped like a Mode-2 transmitter:

| Pad | Axes |
|-----|------|
| Left pad | Yaw (horizontal) / Throttle (vertical) |
| Right pad | Roll (horizontal) / Pitch (vertical) |

Pointer events (delegated from the document, so the pads work even when
NiceGUI mounts the console markup after the script loads) drive the pads;
multi-touch works with one pointer per pad, the knob follows the finger
inside the pad, and releasing, hiding the tab or losing window focus
neutralises both pads immediately. A page loaded while Touch mode is already
active renders the pads straight away. The same deadzone, per-axis
inversion, profile stick shaping and **Stick sensitivity** from *Input
tuning* apply. Touch input owns the
`ui:<client_id>` lease exactly like keyboard/gamepad input.

**Touch lift-off behaviour** is configurable under *Input tuning → Touch
lift-off* (persisted in `input.json`):

| Mode | On releasing the touch pads (while armed) | Wire bytes |
|------|-------------------------------------------|------------|
| **Hover** *(default)* | Sticks stay centred under DirectStrategy — the drone holds its hover | throttle/yaw/pitch/roll = `128` (centred) |
| **Idle** | The lease is released and the model drops to the latched idle mapping | throttle = `0` (motors idle) |

The drawer shows the active behaviour as a plain-text label, and both modes
keep the safety paths intact: hiding the tab, closing the browser or losing
the 0.5 s input heartbeat always drops to **safe idle**, even right after a
Hover lift-off (the console keeps its lease while hovering precisely so the
failsafe stays armed).

### Global hotkeys

| Key | Action |
|-----|--------|
| <kbd>Space</kbd> | **E-Stop** (edge-triggered: one command per press; ignored while typing in an input field) |
| <kbd>Escape</kbd> | Close the controls drawer |

## 🔒 Arming & preflight

The controller starts **disarmed** and the console shows a *Disarmed* safety
pill. Arming runs the preflight check first:

| Check | Meaning |
|-------|---------|
| `controller_running` | 25 Hz control loop thread is alive |
| `receiver_running` | UDP video receiver is running |
| `video_live` | A validated frame arrived within the last 2 s |
| `axes_neutral` | Throttle and all sticks are centred |
| `plugins_idle` | No autopilot plugin is currently running |

While disarmed, motion axes and `takeoff`/plugin starts are rejected;
**land**, **E-stop**, **calibrate** and **headless** always remain available,
and both **Land** and **E-Stop** disarm the drone and neutralise the sticks.
Arm via the gamepad's **R1** (in Gamepad mode; works while disarmed and runs
the same preflight), the drawer's *Safety* section (`POST /safety/arm`), via
the WebSocket (`{"type": "arm"}`), or programmatically through
`AppState.arm()`; failed arming shows/returns the concrete preflight reasons.
R1 is edge-triggered and never grabs the pilot lease in the arming snapshot:
sticks start contributing on the next snapshot.

### Pilot ownership & command policy

The controller has a single active pilot lease at a time (UI tab, `/ws`
client, API or plugin). The current owner is visible in the drawer's *Input*
section (`Control: this console / another client (id) / plugin X is flying /
free`) with **Take control** and **Release control** buttons backed by
`POST /control/take` and `POST /control/release`:

- **Flight-affecting commands** — `takeoff`, `calibrate`,
  `toggle_headless` and profile changes — are rejected while *another*
  client actively owns the controls (`409 owned_by_other` / structured
  `ControlResult`).
- **Safety commands** — `land` and `estop` (`emergency_stop`) — are global:
  any client can always stop the drone.
- **A running plugin is not a pilot**: manual commands or real stick input
  cancel it instead of being blocked, and it never blocks other clients.
- **Take control** is the explicit override: it cancels a running plugin or
  replaces a stuck/foreign lease, centres the sticks and hands the lease to
  the calling console. Arbitrary implicit takeovers via stick input stay
  rejected while another pilot is active.
- Disarming, failsafes and lease timeouts reset ownership; an expired lease
  never blocks anyone.

> The full rationale lives in [ADR 0004](docs/decisions/0004-pilot-ownership-and-command-policy.md);
> the console state machine, touch lift-off and honest capture decisions in
> [ADR 0005](docs/decisions/0005-console-input-state-machine-touch-liftoff-and-honest-capture.md);
> R1 arming and decoupled absolute-stick shaping in
> [ADR 0006](docs/decisions/0006-r1-arm-and-gentle-absolute-stick-shaping.md);
> the indoor retune of all profile stick gains in
> [ADR 0007](docs/decisions/0007-indoor-stick-detune.md).

The console mirrors the *controller's accepted state* (not local intent):
axes displays, mode pills and throttle all sync from the controller
snapshot, and every disarmed transition or rejected input clears the
console's local throttle/keys so no stale input is ever re-sent.

### Autopilot plugins

Optional open-loop manoeuvres (`TimedHover`, `SlowRotate`, `Figure8`,
`Circle`, `Square`) run through a single-plugin safety envelope in
`PluginManager` (enable with `PLUGINS_ENABLED=true`):

1. **Preflight gate** — a start is refused unless the drone is armed, the
   video stream is live, the sticks are neutral and no plugin is running;
   the plugin never takes control on a failed start.
2. **Countdown** — after taking control the plugin announces a start
   countdown (`AUTOPILOT_START_COUNTDOWN_S`, default 2 s) that can be
   aborted by disarm, another client taking control, or any real manual
   input.
3. **Runtime aborts** — while flying, the plugin self-aborts (releasing
   control to safe idle) when the video goes stale, the drone is disarmed,
   the owner changes, or the video receiver stops. Latched all-zero neutral
   polls are *not* treated as pilot activity, but any real stick movement,
   abs/touch input or flight command cancels the plugin immediately.
4. **Status** — the drawer's plugin section shows running/countdown/last-abort
   state; `/status` exposes the same under `plugins.status`. Plugins speak
   normalised axes only and default to centred hover (`byte 128`), never a
   climb.

## 🎚️ Flight profiles

Select **Precise** (default), **Normal** or **Aggressive** under *Flight
profile*. All three are tuned gently for small-room flying:

| Profile | Accel ratio | Decel ratio | Keyboard `expo_factor` | Immediate boost | Stick expo | Stick scale |
|---------|:-----------:|:-----------:|:----------------------:|:---------------:|:----------:|:-----------:|
| **Precise** *(default)* | 0.35 | 5.0 | 0.08 | 0.02 | 0.90 | 0.45 |
| **Normal** | 0.50 | 4.0 | 0.20 | 0.04 | 0.65 | 0.65 |
| **Aggressive** | 0.90 | 3.0 | 0.50 | 0.06 | 0.35 | 0.85 |

- `accel_ratio` sets keyboard ramp-up speed and `immediate_ratio` is the
  one-shot first-tick kick on a key press.
- `expo_factor` shapes the **keyboard** ramp/spring-back curve only.
- `stick_expo` shapes **absolute sticks** (gamepad, touch and `/ws` abs/touch
  input) around neutral: `output = sign(v) · |v|^(1 + stick_expo)`. For
  example, in Precise quarter stick gives ~3 % authority
  (`0.25^1.9 · 0.45`), half stick ~12 % (`0.5^1.9 · 0.45`) and full stick
  45 %, so tiny stick movements stay gentle near centre.
- `stick_scale` caps full-deflection cyclic/yaw authority (0.45 in Precise,
  0.65 in Normal, 0.85 in Aggressive) and the persisted **Stick sensitivity**
  (`0.30–1.00`, default `1.00`) multiplies it further. Throttle keeps its
  full idle→max range while still using the expo curve around hover.
- Autopilot plugins bypass pilot stick shaping (`DirectStrategy(shaped=False)`)
  so their normalised manoeuvre amplitudes are not distorted by profile or
  sensitivity tuning.
- `decel_ratio` is the brake / spring-back rate, intentionally kept high so
  sticks return to centre promptly on release.

## 🖥️ Web UI

The console at `/` is a full-bleed, single-screen dark cockpit. The chrome
scales from compact touch controls on phones and tablets up to full-size
readouts, quadrants and a wider controls drawer on desktop monitors:

- **Full-screen live video (raw by default)** — the console plays the
  untouched `/mjpeg` stream, which fills the viewport. The drawer's **Video**
  toggle can opt into **Enhanced** (`/mjpeg/enhanced`, the cleaned NLM +
  temporal display stream) or return to **Raw** (`/mjpeg`, the default).
  Phones and tablets keep the 4:3 feed
  uncropped; on wide desktop screens it fills the display edge to edge. While
  no validated live frames are arriving (or after the stream stalls for 2 s),
  a simulated standby frame reading **NO LIVE FEED** is shown; the live feed
  fades in on top as soon as fresh frames return.
- **Glassmorphism chrome** — every control surface (status pills, readout,
  axis dock, drawer, buttons, toggles, touch pads, capture list, uploader,
  toasts and dropdown menus) is frosted glass built from shared CSS tokens
  (`backdrop-filter: blur(18px) saturate(1.65)` with sheen, edge highlight
  and soft shadow), with an opaque fallback where `backdrop-filter` is
  unsupported. No external fonts or CDN assets are used.
- **Overlaid status** — translucent pills show the app title and current
  control mode + flight profile top-left, and the safety state
  (`DISARMED` neutral/green, `ARMED` red), receiver status, live video link
  FPS and gamepad state top-right. State is colour-coded: an armed pill turns
  red, an amber link pill flags receiver/FPS loss, and session chips appear
  on stage only while relevant (`REC` while recording, `Plugin: <name>` while
  a plugin runs, amber `Input offline` when `/ws/ui` drops). Left and right
  groups wrap independently and never overlap the centred readout.
- **Numeric axes readout** — a centred pill at the top shows live `T / Y / P / R`
  values (throttle, yaw, pitch, roll). Below 1400 px wide it drops onto a
  second centred row under the status bar, and on narrow portrait phones it is
  hidden.
- **Axis quadrants** — a unified frosted instrument dock sits centred along
  the bottom of the feed with two HUD pads showing live stick intent:
  emerald `Move · Roll / Pitch` (WASD / right stick) and sky
  `Turn / Alt · Yaw / Throttle` (Q/E and R/F / left stick). Each pad has a
  fading crosshair, centre reticle, four direction chevrons and a glowing
  puck that travels 32% from centre and brightens with deflection magnitude
  (kept fully inside the pad at full deflection). Hidden on phones, where
  the numeric readout still gives stick feedback.
- **Side-tucked controls** — a translucent handle on the right edge opens a
  glass controls drawer with a Keyboard/Gamepad/Touch mode toggle,
  **Safety** (Arm/Disarm + live preflight text and mode), an **ownership
  line** with **Take control** / **Release control** buttons, Takeoff/Land/
  E-Stop, Headless/Calibrate (plus **Flip** when `FLIP_ENABLED=true`), flight
  profile selector, a compact keyboard-shortcut legend derived from the
  active bindings, **Input tuning** (deadzone slider, **Stick sensitivity**
  slider for gamepad/touch cyclic & yaw gain, per-axis invert switches, ±15
  yaw/roll/pitch trim sliders matching the stock finetune, key-binding
  selects, the Touch lift-off toggle and label — all persisted, with **Reset
  tuning** plus **Export/Import JSON**), **Video** toggle
  (Raw/Enhanced) with a live enhanced-stream health line, a **Reset enhanced**
  button and a **Rotate feed** (`Bx`) button, Photo and Record, a **Capture**
  list with download and delete links, a **Diagnostics** panel (loop
  Hz/jitter, video fps/drop/clients/camera-type, enhancer per-stage timings,
  event counts + JSONL download) and a **Plugins** section showing the
  running/countdown/last-abort status per plugin. **Input tuning** and
  **Diagnostics** are collapsible sections (closed by default) so the
  everyday flight, video and capture controls stay near the top; plugin
  buttons show their CamelCase names in full.
  Close it with ×, a tap on the dimmed backdrop, or Escape.
- **Honest capture feedback** — Photo refuses to save from a stale stream
  ("Video stream is stale — photo not saved"), and stopping a recording
  reports the real outcome: failed recordings surface their error instead
  of a fake filename, short recordings label their FPS as *(estimated)*,
  and the record button flips to Stop while a session is active.
- **Input link safety** — if `/ws/ui` disconnects, the console clears held
  keys, touch pointers and queued commands, shows the amber **Input offline**
  chip, and reconnects with backoff; the chip clears once the socket is back.
  The drawer keeps its open/closed state across server-side status and mode
  updates, and status pills use semantic colours from the shared emerald
  palette (Quasar sliders, toggles and uploader follow the same theme).
- **Touch & safe areas** — overlays fade to 95% opacity on phones and tablets,
  controls use ≥40 px touch targets and respect `env(safe-area-inset-*)` for
  notched phones in landscape.

The browser pushes input snapshots over a dedicated `/ws/ui` WebSocket
(~30 Hz while active, 10 Hz heartbeat) instead of being polled from the
server; the NiceGUI timer reads the latest snapshot from an in-process
registry, so UI updates stay on the event loop with no per-tick JS round
trip. Hiding the tab, losing focus or disconnecting releases the client's
controller lease immediately.

`/mjpeg` and `/stream` are interchangeable **raw** MJPEG endpoints (frames
forwarded untouched). `/mjpeg/enhanced` and `/stream/enhanced` serve the
enhanced display stream and fall back to raw frames when enhancement is
disabled or has failed. All four can be opened directly in a browser, VLC or
OpenCV.

> [!NOTE]
> Use **Raw** (or `/mjpeg`) when judging obstacles or distances; the enhanced
> stream is a cleaner, sharper display for piloting, not a measurement
> reference.

## 🔌 API

All endpoints are served on the same origin as the console
(`http://127.0.0.1:8000` by default).

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | NiceGUI console |
| `GET` | `/health` | Liveness, drone type, wall-clock `started_at` (Unix seconds) and monotonic `uptime_s` |
| `GET` | `/capabilities` | Supported commands / features, including `camera_type` and `flip`/`camera_rotate`/`camera_switch` flags |
| `GET` | `/status` | Control state, axes, safety, video link + enhancement stats, input config, diagnostics counters, recording and plugins |
| `GET` | `/mjpeg` | Raw live MJPEG stream (untouched drone JPEGs) |
| `GET` | `/stream` | Alias of `/mjpeg` |
| `GET` | `/mjpeg/enhanced` | Opt-in enhanced display MJPEG stream (raw fallback) |
| `GET` | `/stream/enhanced` | Alias of `/mjpeg/enhanced` |
| `POST` | `/capture/photo` | Save the latest raw frame to `captures/` (503 when the stream is stale) |
| `POST` | `/capture/video/start` | Start MJPEG-in-AVI recording (measured FPS written into the AVI) |
| `POST` | `/capture/video/stop` | Stop recording; 422 with the real error when the session failed |
| `GET` | `/capture/status` | `{"recording": bool, "info": {...}, "last_result": {status, filename, frames, fps, error}}` |
| `GET` | `/captures` | Capture manager list (name, kind, size, modified, url) |
| `GET` | `/captures/{name}` | Download a photo (JPEG) or recording (AVI) |
| `DELETE` | `/captures/{name}` | Delete a capture (409 while it is the active recording) |
| `GET` | `/plugins` | Available and running plugins (requires plugins enabled) |
| `POST` | `/plugins/{name}/start` | Start a plugin (409 when disarmed, preflight fails or another is running) |
| `POST` | `/plugins/{name}/stop` | Stop a plugin |
| `GET` | `/control/owner` | Ownership snapshot (owner, active, plugin flag, mode) |
| `POST` | `/control/take` | Explicitly take the pilot lease (cancels plugins/foreign leases); 409 when disarmed |
| `POST` | `/control/release` | Release the caller's pilot lease; 409 when not the owner |
| `GET` | `/safety/status` | Armed flag + preflight checks/reasons/mode |
| `POST` | `/safety/arm` | Arm after preflight; 409 with `reasons` when rejected |
| `POST` | `/safety/disarm` | Disarm and neutralise controls |
| `GET` | `/input/config` | Current input tuning (deadzone, stick sensitivity, invert flags, yaw/roll/pitch trims ±15, profile, key bindings, touch release mode) |
| `PUT` | `/input/config` | Validate + persist input tuning and apply it live (409 when another pilot blocks the profile change) |
| `POST` | `/input/config/reset` | Restore factory input tuning defaults |
| `GET` | `/input/config/export` | Download the current tuning as `kestrel-e88-input.json` |
| `POST` | `/input/config/import` | Import a previously exported tuning document |
| `GET` | `/video/health` | Per-hub/stage health: raw + enhanced clients, ages, stalls, enhancer state, probed `camera_type` |
| `POST` | `/video/enhanced/reset` | Clear enhancer fallback/timeouts and restart the worker (409 when disabled) |
| `POST` | `/video/camera/rotate` | Send the stock `Bx` image-rotate command (409 when the video receiver is not running) |
| `POST` | `/video/camera/switch` | Send the stock `By` camera-switch command (409 on the MJPEG variant or when the receiver is not running) |
| `GET` | `/diagnostics` | Diagnostics snapshot (totals, dropped, pending, recent events) |
| `GET` | `/diagnostics/export` | Download the current JSONL event log |
| `WS` | `/ws` | External control + heartbeat socket (typed JSON messages) |
| `WS` | `/ws/ui` | Browser input snapshot push (keyboard/gamepad/touch/commands) |

`/status` reports `video.display` (`"enhanced"` or `"raw"`), the probed
`video.camera_type`, and a `video.enhancement` block with `enabled`, `active`, `fallback`,
`processing_ms`, `p95_ms`, `processing_fps`, `processed_total`,
`failed_total`, `skipped_total`, `clients`, per-stage `stages_ms` and the
active `settings`. `video.mjpeg_clients` is the total across both hubs, split
into `mjpeg_clients_raw` and `mjpeg_clients_enhanced`, and `video.health`
carries the full per-hub/enhancer health snapshot (also available standalone
on `/video/health`). `plugins.status` adds the plugin phase/countdown/
last-abort summary, and `control` embeds the ownership snapshot alongside the
axes and loop metrics.

### HTTP security (no authentication by design)

There is **no login** — this is a single-operator drone console. The
`SecurityMiddleware` (`kestrel_e88/web/security.py`) still protects the HTTP
surface:

- **Host allowlist** — requests whose `Host` header is not `localhost`, an IP
  literal or a configured `ALLOWED_HOSTS` entry get `400` (DNS-rebinding
  defence). The configured `WEB_HOST` is always accepted.
- **Same-origin / CSRF** — unsafe methods (`POST`/`PUT`/`PATCH`/`DELETE`) must
  be same-origin: a matching `Origin` header (scheme-aware — an `https:`
  origin is only accepted when the app itself is served over HTTPS) or a
  browser `Sec-Fetch-Site` of `same-origin`/`none`; non-browser clients
  (curl, scripts) that send neither header are allowed. Cross-origin
  attempts get `403`.
- **Security headers** on every response: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and a
  `Content-Security-Policy` with `frame-ancestors 'none'` (clickjacking
  defence).
- **WebSocket authentication is intentionally waived** for this project; `/ws`
  and `/ws/ui` are unauthenticated by design.

### WebSocket control (`/ws`)

Every message is validated with a strict Pydantic schema (`kestrel_e88/web/schemas.py`):
unknown message types, extra fields and non-finite numbers (`NaN`, `Infinity`)
are rejected with an `error` reply and never reach the controller.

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
{"type": "flip"}           // 0x08 flip/roll stunt; rejected unless FLIP_ENABLED=true and armed
{"type": "ping"}           // round-trip check; replies {"type": "pong"}

// Arming (motion/takeoff/plugins are rejected while disarmed)
{"type": "arm"}            // ack: {"type": "ack", "command": "arm", "armed": true}
                           // rejected: {"type": "error", "detail": "arm rejected", "reasons": [...]}
{"type": "disarm"}         // ack: {"type": "ack", "command": "disarm", "armed": false}
```

Invalid messages get `{"type": "error", "detail": "..."}` and are ignored.
`takeoff`, `calibrate`, `toggle_headless`, `flip`, and stick input are
rejected with an error while disarmed or while another source actively owns
the controls (`flip` additionally returns `flip_disabled` unless
`FLIP_ENABLED=true`); `land` and `estop` are always accepted. A flood of malformed messages cannot
spam the server log — repeated rejections are aggregated into a throttled
summary while every client still receives its error reply.

Each connected `/ws` client is its own controller source (`ws:<id>`), so one
client cannot overwrite or release another's sticks. Disconnecting the socket
resets that client's controls and releases its lease. Inputs from `/ws` and
`/ws/ui` are treated as frontend sources with the `FRONTEND_TIMEOUT_S` (0.5 s)
failsafe; plugins and other internal sources use `CONTROL_FAILSAFE_TIMEOUT_S`
(1.0 s).

### Browser input push (`/ws/ui`)

The console does not poll input from JavaScript with timers. `input.js` opens a
`/ws/ui` socket and pushes an `UiInputSnapshot` roughly 30 times per second
while keys/pads are active and 10 times per second as a heartbeat:

```jsonc
{
  "client_id": "a1b2c3d4e5f6a7b8",  // 1–64 chars of [A-Za-z0-9_.:-]
  "seq": 42,                        // monotonic per client; commands are consumed once per seq
  "ts": 123.45,                     // client timestamp from performance.now() / 1000
  "hidden": false,                  // true releases all keys, touch and the controller lease
  "keys": ["w", "d"],               // mapped key names (lowercase letters or key names)
  "gamepads": [{
    "id": "Wireless Controller (STANDARD GAMEPAD Vendor: 054c ...)",
    "connected": true,
    "mapping": "standard",
    "axes": [0.0, 0.0, 0.0, 0.0],   // up to 16 finite floats clamped to [-1, 1]
    "buttons": [{"pressed": false, "value": 0.0}]  // up to 32 entries
  }],
  "touch": {"active": true, "left_x": 0.0, "left_y": 0.25, "right_x": 0.0, "right_y": 0.0},
  "commands": ["estop"]             // edge-triggered command names (max 8, cleared after send)
}
```

Invalid snapshots are dropped (debug-logged; malformed-message warnings are
rate-limited so a flood of bad frames cannot spam the log). Each WebSocket
connection is **bound to the first valid `client_id` it sends**: later
snapshots must keep that id, a second connection cannot claim or evict an id
that is still connected, and the registry entry plus controller lease are
released only when the owning connection disconnects. The server stores the
latest snapshot per client in `UiInputRegistry`
(`kestrel_e88/web/ui_input.py`) with a 0.5 s stale window; the NiceGUI timer
reads the registry in-process and drives the controller source
`ui:<client_id>`, releasing that lease when snapshots go stale, `hidden`
becomes true, or the socket disconnects.

## 📡 E88 WiFi_CAM protocol

### Control link — UDP 8090

Frames are sent at **25 Hz** in the stock app's 8-byte format:

| Byte | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|:----:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Value | `0x66` | roll | pitch | throttle | yaw | flags | checksum | `0x99` |

- Cyclic sticks (roll/pitch/yaw) are centred at `128` within a `50..200` safe
  range; throttle maps upward from `128`.
- Under `DirectStrategy` a fully centred stick set maps to **byte `128`
  everywhere — throttle `128` is hover, not idle**. Pilot sticks (Gamepad,
  Touch and `/ws` abs/touch input) are shaped around that centre by the
  active profile's `stick_expo`/`stick_scale` and `stick_sensitivity`;
  throttle keeps its full idle→max range. Autopilot plugins use the unshaped
  mapping (`DirectStrategy(shaped=False)`). The latched idle frame is throttle
  byte `0` with centred cyclic. These wire bytes are pinned by golden tests
  (`tests/test_control_contract.py`) and asserted end-to-end against the fake
  drone.
- Flag bits: `0x01` takeoff, `0x02` land, `0x04` stop, `0x08` flip/roll
  stunt, `0x10` headless, `0x80` calibrate.
- One-shot flags pulse for 20 ticks (0.8 s) — E-stop (`STOP_TICKS`) matches the
  stock app's ~21-frame clear window; the `flip` flag pulses for 50 ticks
  (~2 s at 25 Hz), matching the stock app's full-stick hold.
- When disarmed and no one-shot pulse is pending, the stock idle snap packet
  `AA 80 80 00 80 00 80 55` is sent at ~750 ms cadence instead of 25 Hz `0x66`
  idle frames (`RC_IDLE_SNAP=true`, stock RESUME behaviour). Any pending pulse
  drains at regular cadence first. Set `RC_IDLE_SNAP=false` for the previous
  25 Hz `0x66` idle stream.
- Per-axis trims (`trim_yaw`, `trim_roll`, `trim_pitch`, each ±15 raw bytes,
  matching the stock finetune `MAX_FINETUNE_VALUE`) are added to the yaw,
  roll and pitch bytes before framing and clamped to the `50..200` safe range.
  They are persisted in the input config, exposed as UI sliders and included
  in import/export/reset.
- Sanitising nudges any stick or checksum byte equal to the `0x66` / `0x99`
  framing bytes forward by one. The checksum is the XOR of the sanitised roll,
  pitch, throttle, yaw and flags bytes, sanitised the same way.

### Video link — UDP 8080

- The receiver sends the `Bv` start command to the drone's video port and
  waits up to 0.2 s for the stock camera-type probe reply
  `55 00 01 00 00 00 01 99` (MJPEG, 8-byte control frames) or
  `55 00 02 00 00 00 02 99` (H264, 20-byte control frames). Any other first
  datagram is forwarded to the frame reassembler unchanged. The probed type is
  reported as `camera_type` / `camera_type_name` in `/status`, `/video/health`
  and `/capabilities`, and logged as a diagnostics event.
- The receiver sends `Bw` (stop) before closing the video socket, `Bx` for
  image rotate (`POST /video/camera/rotate` / **Rotate feed**) and `By` for
  camera switch (`POST /video/camera/switch`, only offered when the probe
  reports cameraType 2 — the stock app rejects it on the MJPEG variant).
- Incoming `TZH`-framed (or raw) JPEG chunks are reassembled and strictly
  validated with `simplejpeg` (libjpeg-turbo).
- Validated frames are published untouched to the raw path; partial or mid-gap
  fragments are dropped instead of shown.
- The optional enhanced display path consumes copies of the same validated
  frames on its own thread and never modifies the raw path's bytes.

### E88 WiFi_CAM capabilities

| Supported | Not supported by firmware |
|-----------|---------------------------|
| Takeoff, land, E-stop, calibrate gyro, toggle headless, flip/roll stunt (`0x08`, opt-in behind `FLIP_ENABLED`), per-axis trims ±15, camera image rotate (`Bx`), camera-type probe | Turtle mode, altitude hold, camera tilt, speed control; camera switch (`By`) only on cameraType 2 (rejected on our MJPEG cameraType 1) |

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
| `WEB_HOST` | `127.0.0.1` | Web UI / API bind address (non-loopback logs a no-auth warning) |
| `WEB_PORT` | `8000` | Web UI / API port |
| `ALLOWED_HOSTS` | empty | Extra comma-separated hostnames accepted in the `Host` header |
| `PLUGINS_ENABLED` | `false` | Enable optional open-loop manoeuvre plugins |
| `CAPTURES_DIR` | `<repo>/captures` | Photo and video capture output directory |
| `INPUT_CONFIG_PATH` | `<repo>/data/input.json` | Persisted input tuning (deadzone, stick sensitivity, inversion, profile, bindings) |
| `DIAGNOSTICS_ENABLED` | `true` | Record flight diagnostics events and serve `/diagnostics` |
| `DIAGNOSTICS_DIR` | `<repo>/logs/diagnostics` | JSONL diagnostics log directory |
| `DIAGNOSTICS_MAX_BYTES` | `2000000` | Rotate the JSONL log when it reaches this size |
| `DIAGNOSTICS_BACKUPS` | `3` | Number of rotated `.jsonl.N` backups kept |
| `LOG_LEVEL` | `INFO` | Python log level |
| `FLIGHT_LOG_CONTROLS` | `true` | Periodically log stick intent at debug level |
| `RC_DEBUG_PACKETS` | `false` | Log outgoing E88 RC packets at debug level |
| `RC_IDLE_SNAP` | `true` | While disarmed, send the stock `AA…55` idle snap packet at ~750 ms cadence instead of 25 Hz `0x66` idle frames |
| `FLIP_ENABLED` | `false` | Enable the stock `0x08` flip/roll stunt command (`flip`); off by default as an indoor-safety hazard |

Relative paths such as `CAPTURES_DIR`, `INPUT_CONFIG_PATH` and
`DIAGNOSTICS_DIR` are resolved against the repository root. Parsing is strict:
invalid or non-finite values fall back to the default and emit a warning
instead of crashing startup.

### Enhancement tuning variables

These control the enhanced display stream only; raw `/mjpeg` frames are always
untouched. Out-of-range values are clamped and invalid `ENHANCE_DENOISE`
values fall back to `nlmeans`.

| Variable | Default | Range / choices | Description |
|----------|---------|-----------------|-------------|
| `ENHANCE_ENABLED` | `true` | `true` / `false` | Start the enhancer worker; when `false`, both streams serve raw frames |
| `ENHANCE_QUALITY` | `88` | 60–95 | Output JPEG quality |
| `ENHANCE_DENOISE` | `nlmeans` | `nlmeans`, `gaussian`, `bilateral`, `none` | Default non-local means luma denoise + temporal blend; classic modes keep Gaussian/bilateral base/detail coring or the plain optional-CLAHE/USM path |
| `ENHANCE_NLM_H` | `3.0` | 0–20 (`0` disables NLM) | Non-local means luma strength (`h`; fixed 7×7 template/search windows) |
| `ENHANCE_TEMPORAL_ALPHA` | `0.55` | 0–0.9 (`0` disables) | Max blend weight of the previous denoised luma for still pixels (motion gate 2–10 luma levels; history resets after a 0.2 s gap) |
| `ENHANCE_CLAHE_CLIP` | `0.0` | 0–8 (`0` disables) | CLAHE clip limit (fixed 8×8 tile grid) applied after denoise in `nlmeans` mode or to the base in classic modes; off by default because it amplified wall grain |
| `ENHANCE_USM_RADIUS` | `1.4` | 0.3–5.0 | Thresholded edge-sharpen Gaussian radius (in classic `gaussian` mode also the base radius; classic USM radius in `none`) |
| `ENHANCE_USM_AMOUNT` | `0.60` | 0–2.0 (`0` = no boost) | Edge-sharpen strength in `nlmeans` mode; classic `gaussian`/`bilateral` modes treat it as detail boost × (`1 + amount`) |
| `ENHANCE_USM_THRESHOLD` | `3` | 0–30 | Edge-sharpen gate: detail below `0.5×T` ignored, above `1.5×T` full (`T=3` → 1.5–4.5 luma levels); `0` disables the gate (classic soft-coring threshold in `gaussian`/`bilateral`; classic gate in `none`) |
| `ENHANCE_CHROMA_SIGMA` | `4.0` | 0–6.0 (`0` disables) | Gaussian blur on LAB `a`/`b` chroma channels |
| `ENHANCE_CONTRAST_GAIN` | `1.03` | 0.8–1.3 | Gentle global luma contrast around neutral 128 |
| `ENHANCE_EDGE_AMOUNT` | `0.0` | 0–1.5 (`0` disables) | Optional second fine-detail unsharp pass (radius 0.6) |
| `ENHANCE_COLOR_GAIN` | `1.0` | 0.5–1.6 | Optional LAB chroma gain around neutral 128 |
| `ENHANCE_SCALE` | `1.0` | 1.0–2.0 | Optional cubic upscale; `1.0` keeps the native 640×480 frame |
| `ENHANCE_OPENCV_THREADS` | `0` | 0–64 | Worker threads for OpenCV (`cv2.setNumThreads`); `0` keeps OpenCV's auto default |

`video.enhancement.stages_ms` in `/status` (and the console diagnostics panel)
reports per-stage averages for `decode`, `denoise`, `sharpen`, `color`,
`encode` and `total`.

### Plugin tuning variables

All plugin parameters are validated and clamped by `PluginSettings`; invalid
values fall back to defaults with a warning.

| Variable | Default | Plugin |
|----------|---------|--------|
| `AUTOPILOT_CIRCLE_DURATION_S` | `12.0` | `CircleManeuverPlugin` |
| `AUTOPILOT_CIRCLE_FORWARD` | `0.25` | `CircleManeuverPlugin` |
| `AUTOPILOT_CIRCLE_YAW` | `0.15` | `CircleManeuverPlugin` |
| `AUTOPILOT_SQUARE_LEG_S` | `2.0` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_TURN_S` | `1.0` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_SPEED` | `0.30` | `SquareManeuverPlugin` |
| `AUTOPILOT_SQUARE_YAW_SPEED` | `0.6` | `SquareManeuverPlugin` |
| `AUTOPILOT_HOVER_DURATION_S` | `8.0` | `TimedHoverPlugin` |
| `AUTOPILOT_HOVER_THROTTLE` | `0.0` | All plugins — normalised hover under DirectStrategy (protocol byte 128); positive climbs, negative sinks |
| `AUTOPILOT_START_COUNTDOWN_S` | `2.0` | All plugins — abortable countdown between preflight and takeoff |
| `AUTOPILOT_ROTATE_DURATION_S` | `6.0` | `SlowRotatePlugin` |
| `AUTOPILOT_ROTATE_YAW` | `0.25` | `SlowRotatePlugin` |
| `AUTOPILOT_FIGURE8_LEG_S` | `1.5` | `Figure8Plugin` |
| `AUTOPILOT_FIGURE8_TURN_S` | `0.8` | `Figure8Plugin` |
| `AUTOPILOT_FIGURE8_SPEED` | `0.25` | `Figure8Plugin` |
| `AUTOPILOT_FIGURE8_YAW_SPEED` | `0.5` | `Figure8Plugin` |

## 🛡️ Safety model

| Guard | Behaviour |
|-------|-----------|
| **25 Hz control loop** | Stock app cadence; one-shot flags and E-stop pulse for 20 ticks (0.8 s), flip holds `0x08` for 50 ticks (~2 s) |
| **Disarmed by default** | Motion axes, `takeoff`, `flip` and plugin starts are rejected until preflight passes and `/safety/arm`, WS `arm` or gamepad **R1** succeeds; `land`, `estop`, `calibrate` and `toggle_headless` remain available |
| **Disarmed idle snap** | While disarmed (and no pulse is draining) the link sends the stock `AA…55` snap at ~750 ms instead of 25 Hz frames; `RC_IDLE_SNAP=false` falls back to `0x66` idle frames |
| **Flip opt-in** | The `0x08` flip/roll stunt is disabled unless `FLIP_ENABLED=true`; even then it requires armed state and an unowned/own pilot lease (`flip_disabled` / `disarmed` / `owned_by_other`) |
| **Preflight gate** | Arm requires running control loop + video receiver, a frame within 2 s, neutral sticks and no running plugin; failures return concrete `reasons` |
| **Per-source leases** | `FlightController` has one writer; each source (`ui:<id>`, `ws:<id>`, plugins) owns its own lease and releasing one never affects another |
| **Failsafe watchdog** | Browser/UI input is neutralised after `FRONTEND_TIMEOUT_S` (0.5 s); other sources after `CONTROL_FAILSAFE_TIMEOUT_S` (1.0 s) |
| **Abs-mode failsafe** | Falls back to latched idle; fresh gamepad input restores direct mapping |
| **Latched-throttle resets** | Land, E-stop, calibrate, mode switch, disarm/re-arm, any rejected input, window blur / tab hide, heartbeat loss, WebSocket disconnect |
| **Gamepad fallback** | Disconnect or blur in Gamepad mode falls back to Keyboard after 500 ms and zeroes throttle |
| **Single `Bv` guard** | Starting a second video receiver raises `RuntimeError` |
| **Corrupt-frame drop** | `simplejpeg` validates every frame; partial or invalid JPEGs are dropped |
| **Input validation** | `/ws` and `/ws/ui` payloads are Pydantic-validated; non-finite/non-numeric axes are rejected; stick values are clamped with the shared finite `clamp_axis` |
| **HTTP surface** | Host allowlist (`400` on unknown hosts) and same-origin/CSRF checks on unsafe methods (`403`); no login by design and WebSocket auth is intentionally waived |
| **Path safety** | Capture downloads/deletes and input-config paths reject traversal; active recording cannot be deleted |
| **Raw video isolation** | The enhancer never modifies raw `/mjpeg`, photo capture, recording or plugin frames |
| **Enhancement fallback** | A failed enhanced frame passes the raw JPEG through; 3 consecutive failures switch the enhanced stream to raw passthrough (`fallback: true`) |
| **Freshness over completeness** | Single-slot latest-frame buffer overwrites stale pending frames (`skipped_total`) rather than queueing latency |
| **Packet sanitiser** | Stick bytes and checksum are nudged past the `0x66` / `0x99` framing bytes |
| **Plugin auto-stop** | Manual stick or button input stops any running plugin; only one plugin may run at a time; stop/complete always releases controller permission |
| **Plugin safety envelope** | Starts pass a preflight gate (armed, video live, sticks neutral, idle), honour a configurable countdown with abort, and self-abort on stale video, disarm, owner change or receiver stop; the drawer shows running/countdown/last-abort status |
| **Ownership policy** | Flight-affecting commands and profile changes are rejected while another pilot actively owns the lease; `land`/`estop` stay global; plugins never block; **Take control** is the explicit override |
| **Single console truth** | The UI mirrors the controller's accepted axes/armed/mode and resets its local throttle/keys on every disarmed transition or rejected push, so stale input is never re-sent |
| **Honest capture results** | Photos refuse stale frames; failed recordings surface their error (422 / UI warning) instead of a fake filename; short recordings mark FPS as estimated |
| **Diagnostics** | Rotated JSONL event log with bounded ring buffer and export; control loop, video, security and plugin events are recorded |

> [!WARNING]
> Failsafes are a safety net, not a licence to fly near people or fragile
> things. Keep clear of the propellers while testing and prefer the **Precise**
> profile indoors. The enhanced stream is a display aid — use **Raw** or
> `/mjpeg` when judging obstacles and distances.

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
dev dependency group (`pytest`, `httpx`, `ruff`, `ty`). The same checks run in
CI via [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (`uv sync
--frozen`, Ruff, ty, pytest on Python 3.12). Two fake-drone test layers run
without hardware: `tests/test_fake_drone_integration.py` exercises the
receiver → raw hub → enhancer path against the localhost fake drone in
`scratch/`, and `tests/test_fake_drone_e2e.py` flies a full scenario over real
UDP sockets — arming, plugin envelope, takeoff/hover, absolute axes, photo,
recording, E-Stop and yaw — asserting the actual 8-byte protocol bytes
(including hover `128`, full-scale `255` and the takeoff/stop flag pulses)
received by the fake drone.

### Reference scripts & benchmarks

`scratch/` collects the Playwright UI checks, isolated fake-drone sender,
enhancement benchmarks and README image builder used while building and
verifying the stack. Nothing there is imported by the application, and the
folder is excluded from Ruff. See [`scratch/README.md`](scratch/README.md) for
the script index and how to run them.

### Project layout

```text
kestrel_e88/               repo root
├── kestrel_e88/
│   ├── config.py          Settings/EnhancementSettings/PluginSettings + .env loader
│   ├── runtime.py         AppState (model, controller, receiver, hubs, services),
│   │                      preflight, input-config application with ownership guard
│   ├── models/            Stick model, control profiles, video frame
│   ├── control/           clamp_axis, command constants/aliases, control strategies
│   │                      + 25 Hz FlightController (leases, ownership, commands)
│   ├── protocol/          E88 RC packet encoder + UDP MJPEG video adapter
│   ├── services/          Video pipeline (raw/enhanced hubs, stall watchdog),
│   │                      FrameEnhancer, PerformanceMonitor, CaptureService
│   │                      (session state machine), DiagnosticsRecorder,
│   │                      InputConfigStore, PluginManager (safety envelope)
│   └── web/               FastAPI app factory, SecurityMiddleware, NiceGUI UI,
│                          console input state machine, REST/WS API, Pydantic
│                          schemas, UI input registry, static assets
├── tests/                 pytest suite (control + wire-byte goldens, protocol,
│                          video, enhancement, capture, diagnostics, config,
│                          security, API/WS, UI, console state machine,
│                          fake-drone integration + full-flight e2e)
├── docs/                  README screenshot + enhancement comparison images,
│                          plans/, decisions/ (ADRs), termux-proot.md
├── scratch/               Reference Playwright checks, fake drone and benchmarks
├── .github/workflows/     CI workflow (uv sync --frozen, ruff, ty, pytest)
├── .env.example           Configuration template
├── pyproject.toml         Project metadata, dependencies, console script, tool config
├── uv.lock                Locked dependency versions
└── README.md
```
