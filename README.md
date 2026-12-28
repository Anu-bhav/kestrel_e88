<div align="center">

# Kestrel E88

**Python-only flight control, live video and safety stack for the legacy E88 WiFi_CAM drone.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![NiceGUI](https://img.shields.io/badge/UI-NiceGUI-4f8ef7?style=flat-square)](https://nicegui.io/)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9?style=flat-square)](https://docs.astral.sh/uv/)
![Video](https://img.shields.io/badge/video-raw%20%2B%20enhanced-16a34a?style=flat-square)

![Kestrel E88 console showing live raw drone video with top-centred axis readout, bottom-centred quadrants and the side-tucked controls handle](docs/screenshot.jpg)

<sub>Actual screenshot from a connected E88 WiFi_CAM (~22 fps, 16:9 desktop layout): untouched raw live video (the default console view, `/mjpeg`), overlaid status, top-centred T/Y/P/R readout, bottom-centred axis quadrants and the side-tucked Controls handle. The drawer's Video toggle switches to the opt-in Enhanced display stream.</sub>

</div>

---

**Kestrel E88** is the canonical control stack for the legacy **E88 WiFi_CAM**
variant (`192.168.4.153`). One Python process connects to the drone over UDP,
serves a full-screen browser console, and exposes an HTTP/WebSocket API. There
is no Node/npm build and no AI pipeline. Two video paths leave the same UDP
stream: the drone's raw JPEGs are forwarded byte-for-byte on `/mjpeg` and are
the **default console view**, while a separate opt-in enhanced display stream
on `/mjpeg/enhanced` (selectable via the drawer's Video toggle) runs luma
base/detail coring and chroma cleanup without dropping the native ~22 fps
cadence.

## ✨ Highlights

- **Single Python process** — [NiceGUI](https://nicegui.io) console, FastAPI
  REST/WS API and both drone UDP links share one runtime and one port.
- **Raw live video by default at native FPS** — validated JPEG frames from the
  drone are forwarded untouched to `/mjpeg` and `/stream` (the console's
  default view). One UDP `Bv` consumer feeds every MJPEG client through an
  in-process `FrameHub` with drop-oldest fan-out.
- **Opt-in enhanced display** — the drawer's **Video** toggle can switch the
  console to `/mjpeg/enhanced`: smooth luma base + detail split → soft noise
  coring → detail boost → light chroma cleanup → accurate JPEG encode, on a
  dedicated worker thread with a single-slot latest-frame buffer (~3 ms per
  frame on the development host, and zero CPU while nobody watches it). The
  raw path is never touched by the enhancer.
- **Keyboard + PS4 controller** — gentle, small-room profiles; PS4 pads are
  auto-detected and mapped with a tension-free `0.08` deadzone.
- **Safety first** — 25 Hz control loop, watchdog failsafes, latched-throttle
  resets, corrupt-frame rejection and protocol framing protection.
- **Responsive console** — live video fills the viewport on phone, tablet and
  desktop, with translucent status pills, compact axis quadrants and a
  side-tucked controls drawer over the feed. A standby frame is shown whenever
  no live video is arriving.
- **Tools included** — raw-frame photo capture, MJPEG-in-AVI recording and
  optional open-loop manoeuvre plugins.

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
        UI["NiceGUI console<br/>raw feed by default<br/>enhanced toggle in drawer"]
        JS["input.js + console.js<br/>keyboard, Gamepad API, drawer"]
        UI <--> JS
    end

    subgraph Core["Single Python process"]
        direction TB
        Web["FastAPI + NiceGUI"]
        FC["FlightController<br/>25 Hz loop + watchdog"]
        RC["LegacyRcProtocolAdapter"]
        RX["VideoReceiverService<br/>UDP 8080 JPEG"]
        Pipe["VideoPipeline<br/>raw FrameHub"]
        Enh["FrameEnhancer thread<br/>latest-frame-only buffer"]
        EnhHub["Enhanced FrameHub"]
    end

    Drone["E88 WiFi_CAM<br/>192.168.4.153"]

    JS -- "30 Hz snapshots" --> Web
    Web --> FC
    FC -- "8-byte frames at 25 Hz" --> RC
    RC -- "UDP 8090" --> Drone
    Drone -- "UDP 8080" --> RX
    RX --> Pipe
    Pipe -- "raw /mjpeg (default)" --> UI
    Pipe -- "newest raw frame" --> Enh
    Enh -- "enhanced /mjpeg/enhanced (opt-in)" --> EnhHub
    EnhHub --> UI
```

| Component | Location | Responsibility |
|-----------|----------|----------------|
| `FlightController` | `kestrel_e88/control/` | 25 Hz control loop, strategies, commands, watchdog failsafes |
| `CooingdvRcModel` | `kestrel_e88/models/` | Stick model (128 centre, 50..200 safe range) and flight profiles |
| `LegacyRcProtocolAdapter` | `kestrel_e88/protocol/legacy_rc.py` | Encodes and sends 8-byte UDP control frames |
| `VideoReceiverService` | `kestrel_e88/services/video.py` | Single `Bv` UDP consumer, reconnects with backoff |
| `VideoPipeline` / `FrameHub` | `kestrel_e88/services/video.py` | Fans out raw JPEGs untouched, feeds recorder/plugins, runs the enhanced-display worker and raw fallback |
| `FrameEnhancer` / `PerformanceMonitor` | `kestrel_e88/services/enhance.py` | JPEG → JPEG enhancement chain and rolling processing-time / FPS statistics |
| `EnhancementSettings` / `Settings` | `kestrel_e88/config.py` | Environment / `.env` configuration, including enhancement tuning |
| NiceGUI console + API | `kestrel_e88/web/` | Full-screen UI, REST endpoints, `/mjpeg`, `/mjpeg/enhanced`, `/ws` |

## 🎞️ Video pipeline & image enhancement

Kestrel E88 serves two video paths from the same validated UDP stream:

| Path | Endpoint(s) | What it is |
|------|-------------|------------|
| **Raw** *(default console view)* | `/mjpeg`, `/stream` | Drone JPEGs forwarded byte-for-byte; no decode or re-encode. The reference path for judging obstacles and distances. |
| **Enhanced** *(opt-in via the drawer's Video toggle)* | `/mjpeg/enhanced`, `/stream/enhanced` | Separate display stream: luma base/detail split → soft noise coring → detail boost → light chroma cleanup → accurate JPEG encode. Falls back to raw frames automatically if enhancement is disabled or fails. |

> **Raw is the default console view.** In side-by-side live viewing the tuned
> enhanced output still showed residual grain on flat walls compared with the
> untouched feed, so raw stays the default. The enhanced stream remains
> available as **Video → Enhanced**; its chain, live evaluation and rationale
> are kept below for reference.

### Enhancement chain

1. **Decode** — `simplejpeg` (libjpeg-turbo) to BGR with accurate IDCT (`fastdct=False`) and fast chroma upsampling (`fastupsample=True`).
2. **Separate luma** — BGR → LAB; luma detail and chroma cleanup act on separate channels so colour balance is preserved.
3. **Smooth base + detail split** — default `ENHANCE_DENOISE=gaussian`: a Gaussian blur of luma (`sigma = ENHANCE_USM_RADIUS = 1.6`) forms the smooth base, and `detail = luma - base`. `bilateral` swaps in an edge-preserving bilateral base (`d=7`, `sigmaColor=25`, `sigmaSpace=7`); `none` skips the split and runs a plain optional-CLAHE / thresholded unsharp path.
4. **Soft noise coring** — detail is gated by `clip((|detail| - 0.5·T) / T, 0, 1)` with `T = ENHANCE_USM_THRESHOLD = 2` luma levels: deviations below `1.0` level (sensor/JPEG grain) are removed, values above `3.0` are kept fully, with a linear ramp between. Survivors are multiplied by `1 + ENHANCE_USM_AMOUNT` (`1.20`) — a noise-cored unsharp mask with radius `1.6`.
5. **Optional CLAHE on the base** — `ENHANCE_CLAHE_CLIP` (clip limit, fixed `8×8` tiles) is applied to the smooth base only and defaults to `0.0` (off): live multi-frame tests showed every positive clip level amplified flat-wall grain.
6. **Gentle global contrast** — luma gain `ENHANCE_CONTRAST_GAIN = 1.04` around LAB neutral `128`.
7. **Chroma cleanup** — Gaussian blur on LAB `a`/`b` only (`ENHANCE_CHROMA_SIGMA = 2.0`), then optional chroma gain (`ENHANCE_COLOR_GAIN`).
8. **Optional stages (off by default)** — second fine-detail unsharp pass (`ENHANCE_EDGE_AMOUNT`, radius `0.6`), cubic upscaling (`ENHANCE_SCALE`).
9. **Encode** — `simplejpeg` JPEG quality `85`, 4:2:0 chroma, accurate IDCT (`fastdct=False`).

| Before — raw `/mjpeg` (console default) | After — opt-in enhanced `/mjpeg/enhanced` |
|:---:|:---:|
| ![Raw 640x480 frame from the E88 feed](docs/enhance_raw.jpg) | ![Enhanced 640x480 frame with the default settings](docs/enhance_default.jpg) |
| Raw JPEG · 22,984 B · wall temporal noise 1.12 · wall spatial noise 1.72 | Enhanced · 28,617 B · wall temporal noise 1.08 · wall spatial noise 1.46 |

<sub>Actual 640×480 frame (frame 60 of a 133-frame live capture from the E88 feed, not upscaled) processed with the production defaults. The wall grain is lower than raw while wood texture is crisper (wood Laplacian variance 54 → 78 across 45 live frames); the full live evaluation is below. The enhanced view is a display aid, not a substitute for the raw feed when judging obstacles or distances — the console defaults to **Raw** (`/mjpeg`), and enhanced is opt-in via **Video → Enhanced**.</sub>

![Comparison of the raw frame and enhancement alternatives](docs/enhance_options.jpg)

<sub>Live 45-frame evaluation on the same real 640×480 scene; tiles show frame 60 downscaled to 320×240 for this README. **Enhanced — tuned defaults (best metric score, opt-in)** cuts flat-wall noise below raw (temporal 1.08 vs 1.12, spatial 1.46 vs 1.72, chroma 1.08 vs 1.23) while wood Laplacian variance rises 54 → 78 with no halos (edge gradient 47 → 55); the raw console feed stays the default because residual grain was still visible live. **Old defaults (rejected)**: bilateral + CLAHE 2.0 + USM 0.55 + q82 more than doubled wall temporal noise (2.80), inflated wall spatial noise (2.44) and produced halos (edge gradient 107). **CLAHE 1.5 (rejected)** still pushed wall temporal noise to 2.32 even on the cleaner base. **No coring** kept grain (1.38). **Bilateral base** is slower (4.2 ms) and softer on wood (74). **Second-stage edge 0.3** raises wood detail to 95 but looks crunchier (off by default). **Upscale 1.5×** grows frames to 960×720 and streams to 55 KB without adding detail. **Chroma cleanup off** brings colour noise back (chroma std 1.35).</sub>

### Worker model & fallbacks

- **Raw is never touched** — validated frames go straight to the raw `FrameHub`, recorder and plugins before the enhancer sees a copy. The raw path has no decode, re-encode or overlay. Photo capture and recording also use raw frames.
- **Dedicated thread, latest frame only** — `FrameEnhancer` runs on its own thread with a single-slot pending buffer. If a new frame arrives while the previous pending frame is still waiting, the old one is overwritten and counted in `skipped_total`; latency cannot build up from queued frames.
- **Lazy CPU use** — frames are submitted for enhancement only while at least one client is connected to `/mjpeg/enhanced`; raw-only viewers cost zero enhancement CPU.
- **Per-frame failure isolation** — if enhancement raises, the raw JPEG is published on the enhanced stream for that frame. After 3 consecutive failures (`failed_total`), the pipeline switches the enhanced hub to raw passthrough at runtime (`fallback: true`, `display: "raw"`). With `ENHANCE_ENABLED=false` the worker is not started and both paths serve raw frames.
- **Stall handling** — after 5 s without frames, both hubs close their MJPEG clients and the console falls back to the **NO LIVE FEED** standby frame. The console's 2 s freshness check uses the raw frame timestamp, so enhanced and raw share the same live/stale state.
- **Observability** — `/status` exposes `video.display` (`"enhanced"` or `"raw"`), `video.enhancement` (`enabled`, `active`, `fallback`, `processing_ms`, `p95_ms`, `processing_fps`, `processed_total`, `failed_total`, `skipped_total`, `clients`, `settings`, `samples`, `enhanced_frame_age_s`) and per-hub client counts (`mjpeg_clients_raw`, `mjpeg_clients_enhanced`). `PerformanceMonitor` keeps a rolling 100-sample window of processing durations.

### Research & benchmarks

**Test setup.** Real E88 WiFi_CAM (`192.168.4.153`), **133 consecutive 640×480 frames** captured from the live `/mjpeg` stream (~22 fps, raw JPEG average **22.9 KB**); every 3rd frame (**45 frames over ~2.25 s**) is used for every metric below. The first round of tuning used single static frames and Laplacian/Tenengrad scores, which rewarded the crunchy defaults; judging the live feed needs temporal noise across frames plus region-level detail checks:

- **Flat wall** (`y 40:330, x 20:140`) — `wall_t`: temporal std of luma across the 45 frames (lower = less flicker/grain); `wall_s`: mean spatial Laplacian std (lower = less static micro-noise); `wall_ct`: temporal std of LAB chroma (lower = less colour noise).
- **Wood slats** (`y 110:350, x 380:620`) — `wood_lap`: mean Laplacian variance (higher = more real texture/detail).
- **Pipe / outlet edge** (`y 20:200, x 120:300`) — `maxgrad`: mean strongest horizontal luma gradient (higher = sharper edges; far above raw = halos/over-sharpening).
- **Brightness** — `wall_mean` / `wood_mean` (raw 165.3 / 133.9) check that contrast changes don't darken or clip the scene.

Benchmarks ran in WSL2 Ubuntu on an Intel i9-13900KF host with Python 3.15.3, OpenCV 5.1.0, simplejpeg 1.10.1 and NumPy 2.5.5, using the production `FrameEnhancer` via `scratch/bench_live_defaults.py` with OpenCV's default threading (timings vary by ~1 ms with host load). Phone (S22 Plus) browser latency was **not** measured on this host — the numbers are host measurements and should be verified on the target device.

**Per-operation microbenchmarks (640×480 real frame, 60 runs).**

| Operation | Mean / p95 ms | Finding |
|-----------|:-------------:|---------|
| `simplejpeg` decode → BGR, accurate IDCT (`fastdct=False`, `fastupsample=True`) | 0.38 / 0.45 | Chosen — only ~0.01 ms slower than fastdct |
| `simplejpeg` decode → BGR, fastdct + fastupsample | 0.37 / 0.43 | Used only by the old-defaults replica |
| BGR → LAB + split | 0.27 / 0.38 | Separates luma from chroma |
| Gaussian blur on L, σ 1.6 (base/detail split) | 0.06 / 0.15 | Chosen base — ~25× faster than bilateral |
| Bilateral filter on L, d=7, σc=25, σs=7 | 1.49 / 1.70 | Optional edge-preserving base (`denoise=bilateral`); slower, softer wood |
| CLAHE on L, 8×8 tiles, clip 1.5 | 0.13 / 0.40 | Cheap, but off by default — amplifies wall grain |
| Chroma Gaussian on a/b, σ 2.0 | 0.30 / 0.51 | Chosen — cuts colour noise |
| `fastNlMeansDenoising` L-only, h=3, 7×7 | 9.97 / 10.61 | Rejected — >3× the whole production chain |
| `fastNlMeansDenoisingColored`, h=3, 7×7 | 25.5 / 25.9 | Rejected — >9× the whole production chain |
| `edgePreservingFilter` (RECURS, σs=30, σr=0.2) | 6.78 / 7.22 | Rejected — slow, no visible gain over Gaussian/coring |
| LAB → BGR + merge | 0.34 / 0.44 | Recombines luma and chroma |
| `simplejpeg` encode, q85, 4:2:0, accurate IDCT | 0.41 / 0.51 | Chosen — 29,279 B on the test frame |
| `simplejpeg` encode, q85, 4:2:0, fastdct | 0.41 / 0.50 | No speed gain, so accurate IDCT is kept |
| `simplejpeg` encode, q82, 4:2:0, fastdct | 0.39 / 0.41 | 24,968 B — smaller, slightly noisier wall/chroma (sweep below) |

**Live multi-frame ablation (45 frames; default OpenCV threading, 640×480, production `FrameEnhancer`).**

| Configuration | Mean / p95 ms | Avg bytes | wall_t | wall_s | wall_ct | wood_lap | maxgrad | Verdict |
|---------------|:-------------:|:---------:|:------:|:------:|:-------:|:--------:|:-------:|---------|
| Raw `/mjpeg` | — | 22,938 | 1.12 | 1.72 | 1.23 | 54.1 | 47 | Reference |
| **Default (chosen)** | **2.88 / 3.40** | 28,577 | **1.08** | **1.46** | **1.08** | 77.9 | 55 | Cleaner wall than raw, crisper wood, no halos |
| Old defaults (bilateral + CLAHE 2.0 + USM 0.55 + q82) | 3.34 / 3.60 | 34,278 | 2.80 | 2.44 | 1.55 | 129.5 | 107 | Rejected — ~2.5× wall grain, halos, heavy wood |
| CLAHE 1.5 on new chain | 3.23 / 3.84 | 33,973 | 2.32 | 2.08 | 1.05 | 96.6 | 65 | Rejected — wall grain comes straight back |
| CLAHE 0.5 on new chain | 3.21 / 3.84 | 30,606 | 1.50 | 1.69 | 1.07 | 83.3 | 58 | Rejected — still noisier than raw |
| Bilateral base (`denoise=bilateral`) | 4.17 / 4.54 | 28,510 | 1.09 | 1.47 | 1.08 | 73.8 | 53 | Slower and softer on wood |
| No coring (`denoise=none`) | 2.83 / 3.17 | 29,520 | 1.38 | 1.96 | 1.09 | 76.7 | 55 | Flat-wall grain kept |
| Second-stage edge 0.3 | 2.90 / 3.29 | 28,968 | 1.09 | 1.48 | 1.08 | 95.2 | 61 | Raises wood detail but looks crunchier — optional, off |
| Upscale 1.5× (960×720) | 4.16 / 4.46 | 54,911 | 1.12 | 1.29 | 1.19 | 45.2 | 10 | No new detail; metrics drop at larger pixel scale |
| Chroma cleanup off (`chroma_sigma=0`) | 2.34 / 2.72 | 29,038 | 1.07 | 1.46 | 1.35 | 77.6 | 55 | Colour noise/flicker returns |
| Contrast 1.0 | 2.67 / 3.09 | 28,238 | 1.04 | 1.44 | 1.09 | 73.6 | 54 | Slightly flatter — 1.04 chosen |
| Detail boost 0.10 | 2.79 / 3.06 | 28,195 | 1.08 | 1.44 | 1.08 | 70.5 | 53 | Softer wood |
| Detail boost 0.35 | 2.85 / 3.26 | 29,088 | 1.09 | 1.49 | 1.08 | 93.1 | 60 | Approaches the crunchy look |

A **JPEG quality sweep** on the same 45 frames (80 / 82 / 85 / 88 → 25.0 / 26.3 / 28.6 / 31.7 KB): q85 has the lowest flat-wall temporal luma and chroma noise (1.08 / 1.08 vs 1.10 / 1.10 at q82 and 1.10 / 1.16 at q80); q88 adds ~3 KB with no gain (1.09 / 1.10). On the single test frame, 4:2:0 at q85 is 29,279 B vs 36,097 B for 4:2:2.

**Live real-drone smoke test** (server running these defaults; `scratch/bench_stream.py http://127.0.0.1:8000 8` read `/mjpeg` and `/mjpeg/enhanced` concurrently for 8 s from the connected E88): raw **177 frames / 22.1 fps**, 640×480, avg **15.8 KB** (15.6–16.0 KB), 0 errors; enhanced **177 frames / 22.1 fps**, 640×480, avg **23.7 KB** (23.3–24.0 KB), 0 errors. Server `/status` during the run (3 enhanced clients: the bench plus two open console tabs): processed_total 15,828, failed 0, skipped 0, rolling processing mean **4.46 ms** / p95 **4.59 ms** at **21.7 processing fps**; after the run: processed_total 15,984, mean **4.04 ms** / p95 **4.39 ms**, processing fps 21.2, still 0 failed and 0 skipped (isolated `FrameEnhancer` runs are faster at 2.88 ms mean above). The isolated fake-drone test at **25 fps** (close to the real feed's ~22 fps and 25 Hz control cadence) likewise delivered **25.0 fps on both streams** (125 frames in 5 s, 0 errors, 0 failed / 0 skipped, processing mean 4.01 ms / p95 4.26 ms after the run, 24.6 processing fps). Raw frames stay byte-for-byte the validated UDP payloads; the raw hub never waits on the enhancer.

### Why these defaults

- **No upscaling** — the feed is natively 640×480; 1.5× upscaling grew the stream from 28.6 KB to 54.9 KB, took 4.2 ms instead of 2.9 ms and spread the same detail over 2.25× more pixels (wood pixel-scale Laplacian variance fell 78 → 45 without adding information). `ENHANCE_SCALE` remains available if a larger display frame is wanted.
- **CLAHE off by default (`ENHANCE_CLAHE_CLIP=0`)** — the design note recommended CLAHE, and it is cheap (0.13 ms), but live multi-frame testing showed it is the main grain amplifier on this feed: the old defaults (bilateral + CLAHE 2.0 + USM 0.55) pushed flat-wall temporal noise from 1.12 to 2.80, wall spatial noise from 1.72 to 2.44, and produced halos around the pipe/outlet (maxgrad 47 → 107). Moving CLAHE onto the smooth base and dropping its clip to 1.5 still gave wall_t 2.32; clip 0.5 still 1.50 vs 1.12 raw. (16-bit CLAHE and structure-masked CLAHE were also tried in `scratch/experiment_enhance*.py`; both still raised wall noise.) It stays implemented and configurable for other scenes, but the shipped default is off.
- **Smooth Gaussian base + soft noise coring over bilateral or NLM** — Gaussian σ1.6 costs 0.06 ms vs 1.49 ms for bilateral; the detail layer is then coring-gated (removed below 1.0 luma level, full above 3.0), so sensor/JPEG grain is discarded before surviving detail is boosted by 1.20. Result: flat-wall temporal noise (1.08) and spatial noise (1.46) are both lower than raw (1.12 / 1.72), while wood detail rises 54 → 78 and the pipe gradient rises 47 → 55 without old-default halos (107). Bilateral base was slower and softer on wood (73.8); `denoise=none` skipped coring and left wall temporal noise at 1.38. NLM (10 ms L-only, 25.5 ms colour) would take 22–57% of the 45 ms frame interval on its own.
- **Detail boost 0.20 and no second sharpening pass** — 0.10 barely lifts wood (70.5); 0.35 raises wood Laplacian variance to 93.1 but drifts toward the crunchy look. `ENHANCE_EDGE_AMOUNT=0.0` keeps the optional radius-0.6 pass off: at 0.3 it scored higher on paper (wood 95.2) but looked crunchier.
- **Gentle contrast 1.04 + LAB chroma cleanup** — contrast lifts wall/wood means by only ~1 level (165.3 → 166.6, 133.9 → 134.0); Gaussian σ2.0 on LAB `a`/`b` cuts wall chroma temporal noise from 1.23 (raw) to 1.08 (and 1.35 with cleanup off) for 0.30 ms. Optional chroma gain stays 1.0 to preserve colour balance.
- **Accurate IDCT, q85, 4:2:0, 640×480** — accurate decode/encode costs no measurable time over fastdct in our microbenchmarks (0.38 / 0.41 ms vs 0.37 / 0.41 ms) and avoids extra IDCT approximation error on fine wall grain. Output averages 28.6 KB vs 22.9 KB raw and 34.3 KB for the old defaults; 4:2:2 would add ~7 KB per frame with no visible benefit.
- **Separate worker + latest-frame slot** — processing is ~2.9 ms mean / 3.4 ms p95 against ~45 ms between frames (more than 12× headroom); if the worker falls behind, the single-slot buffer drops stale frames instead of adding delay. Raw `/mjpeg` never waits on the enhancer, and enhancement failures fall back to raw instead of interrupting the feed.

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

- **Full-screen live video (raw by default)** — the console plays the
  untouched `/mjpeg` stream, which fills the viewport. The drawer's **Video**
  toggle can opt into **Enhanced** (`/mjpeg/enhanced`) or return to **Raw**
  (`/mjpeg`, the default). Phones and tablets keep the 4:3 feed
  uncropped; on wide desktop screens it fills the display edge to edge. While
  no validated live frames are arriving (or after the stream stalls for 2 s),
  a simulated standby frame reading **NO LIVE FEED** is shown; the live feed
  fades in on top as soon as fresh frames return.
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
  Headless/Calibrate, flight profile selector, **Video** toggle
  (Raw/Enhanced), Photo and Record, plus Plugins when enabled. Close it with
  ×, a tap on the dimmed backdrop, or Escape.
- **Touch & safe areas** — overlays fade to 95% opacity on phones and tablets,
  controls use ≥40 px touch targets and respect `env(safe-area-inset-*)` for
  notched phones in landscape.

`/mjpeg` and `/stream` are interchangeable **raw** MJPEG endpoints (frames
forwarded untouched). `/mjpeg/enhanced` and `/stream/enhanced` serve the
enhanced display stream and fall back to raw frames when enhancement is
disabled or has failed. All four can be opened directly in a browser, VLC or
OpenCV.

> [!NOTE]
> Use **Raw** (or `/mjpeg`) when judging obstacles or distances; the enhanced
> stream is a sharper display for piloting, not a measurement reference.

## 🔌 API

All endpoints are served on the same origin as the console
(`http://127.0.0.1:8000` by default).

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | NiceGUI console |
| `GET` | `/health` | Liveness, drone type and start timestamp |
| `GET` | `/capabilities` | Supported commands / features |
| `GET` | `/status` | Control state, axes, video link + enhancement stats, recording and plugins |
| `GET` | `/mjpeg` | Raw live MJPEG stream (untouched drone JPEGs) |
| `GET` | `/stream` | Alias of `/mjpeg` |
| `GET` | `/mjpeg/enhanced` | Opt-in enhanced display MJPEG stream (raw fallback) |
| `GET` | `/stream/enhanced` | Alias of `/mjpeg/enhanced` |
| `POST` | `/capture/photo` | Save the latest raw frame to `captures/` |
| `POST` | `/capture/video/start` | Start MJPEG-in-AVI recording (20 fps) |
| `POST` | `/capture/video/stop` | Stop recording and return the filename |
| `GET` | `/capture/status` | `{"recording": bool}` |
| `GET` | `/plugins` | Available and running plugins (requires plugins enabled) |
| `POST` | `/plugins/{name}/start` | Start a plugin |
| `POST` | `/plugins/{name}/stop` | Stop a plugin |
| `WS` | `/ws` | External control + heartbeat socket |

`/status` reports `video.display` (`"enhanced"` or `"raw"`) and a
`video.enhancement` block with `enabled`, `active`, `fallback`,
`processing_ms`, `p95_ms`, `processing_fps`, `processed_total`,
`failed_total`, `skipped_total`, `clients` and the active `settings`.
`video.mjpeg_clients` is the total across both hubs, split into
`mjpeg_clients_raw` and `mjpeg_clients_enhanced`.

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
- Validated frames are published untouched to the raw path; partial or mid-gap
  fragments are dropped instead of shown.
- The optional enhanced display path consumes copies of the same validated
  frames on its own thread and never modifies the raw path's bytes.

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

### Enhancement tuning variables

These control the enhanced display stream only; raw `/mjpeg` frames are always
untouched. Out-of-range values are clamped and invalid `ENHANCE_DENOISE`
values fall back to `gaussian`.

| Variable | Default | Range / choices | Description |
|----------|---------|-----------------|-------------|
| `ENHANCE_ENABLED` | `true` | `true` / `false` | Start the enhancer worker; when `false`, both streams serve raw frames |
| `ENHANCE_QUALITY` | `85` | 60–95 | Output JPEG quality |
| `ENHANCE_DENOISE` | `gaussian` | `gaussian`, `bilateral`, `none` | Luma base filter: Gaussian σ=`ENHANCE_USM_RADIUS` (default), edge-preserving bilateral, or no base/detail split |
| `ENHANCE_CLAHE_CLIP` | `0.0` | 0–8 (`0` disables) | CLAHE clip limit applied to the smooth base (fixed 8×8 tile grid); off by default because it amplified wall grain |
| `ENHANCE_USM_RADIUS` | `1.6` | 0.3–5.0 | Gaussian base/detail split radius (and classic USM radius when `denoise=none`) |
| `ENHANCE_USM_AMOUNT` | `0.20` | 0–2.0 (`0` = no boost) | Detail boost above the noise floor: cored detail × (`1 + amount`) |
| `ENHANCE_USM_THRESHOLD` | `2` | 0–30 | Soft coring gate: detail below `0.5×T` is removed, above `1.5×T` kept fully (`T=2` → 1.0–3.0 luma levels); `0` disables coring |
| `ENHANCE_CHROMA_SIGMA` | `2.0` | 0–6.0 (`0` disables) | Gaussian blur on LAB `a`/`b` chroma channels |
| `ENHANCE_CONTRAST_GAIN` | `1.04` | 0.8–1.3 | Gentle global luma contrast around neutral 128 |
| `ENHANCE_EDGE_AMOUNT` | `0.0` | 0–1.5 (`0` disables) | Optional second fine-detail unsharp pass (radius 0.6) |
| `ENHANCE_COLOR_GAIN` | `1.0` | 0.5–1.6 | Optional LAB chroma gain around neutral 128 |
| `ENHANCE_SCALE` | `1.0` | 1.0–2.0 | Optional cubic upscale; `1.0` keeps the native 640×480 frame |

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
| **Raw video isolation** | The enhancer never modifies raw `/mjpeg`, photo capture, recording or plugin frames |
| **Enhancement fallback** | A failed enhanced frame passes the raw JPEG through; 3 consecutive failures switch the enhanced stream to raw passthrough (`fallback: true`) |
| **Freshness over completeness** | Single-slot latest-frame buffer overwrites stale pending frames (`skipped_total`) rather than queueing latency |
| **Packet sanitiser** | Stick bytes and checksum are nudged past the `0x66` / `0x99` framing bytes |
| **Plugin auto-stop** | Manual stick or button input stops any running plugin |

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
dev dependency group (`pytest`, `httpx`, `ruff`, `ty`).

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
│   ├── config.py          Settings/EnhancementSettings dataclasses + .env loader
│   ├── runtime.py         AppState (model, controller, receiver, hubs, plugins)
│   ├── models/            Stick model, control profiles, video frame
│   ├── control/           Control strategies + 25 Hz FlightController
│   ├── protocol/          Legacy RC packet encoder + UDP MJPEG video adapter
│   ├── services/          Video pipeline (raw/enhanced hubs, pump, recorder),
│   │                      FrameEnhancer + PerformanceMonitor, Plugins
│   └── web/               FastAPI app, NiceGUI UI, REST/WS API, static assets
├── tests/                 pytest suite (control, protocol, video, enhancement,
│                          API, UI)
├── docs/                  README screenshot + enhancement comparison images
├── scratch/               Reference Playwright checks, fake drone and benchmarks
├── .env.example           Configuration template
├── pyproject.toml         Project metadata, dependencies, tool config
├── uv.lock                Locked dependency versions
└── README.md
```
