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
on `/mjpeg/enhanced` (selectable via the drawer's Video toggle) runs non-local
means luma denoise, a motion-adaptive temporal blend, thresholded edge
sharpening and chroma cleanup without dropping the native ~22 fps cadence.

## ✨ Highlights

- **Single Python process** — [NiceGUI](https://nicegui.io) console, FastAPI
  REST/WS API and both drone UDP links share one runtime and one port.
- **Raw live video by default at native FPS** — validated JPEG frames from the
  drone are forwarded untouched to `/mjpeg` and `/stream` (the console's
  default view). One UDP `Bv` consumer feeds every MJPEG client through an
  in-process `FrameHub` with drop-oldest fan-out.
- **Opt-in enhanced display** — the drawer's **Video** toggle can switch the
  console to `/mjpeg/enhanced`: non-local means luma denoise → motion-adaptive
  temporal blend (averages residual grain only where the scene is still) →
  thresholded edge sharpening → gentle contrast → chroma cleanup → accurate
  JPEG encode, on a dedicated worker thread with a single-slot latest-frame
  buffer (~14 ms per frame on the development host, and zero CPU while nobody
  watches it). On live captures this cuts flat-wall temporal grain by ~48%
  versus raw while keeping wood slats and frame edges crisp. The raw path is
  never touched by the enhancer.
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
| **Enhanced** *(opt-in via the drawer's Video toggle)* | `/mjpeg/enhanced`, `/stream/enhanced` | Separate display stream: non-local means luma denoise → motion-adaptive temporal blend → thresholded edge sharpen → gentle contrast → chroma cleanup → accurate JPEG encode. Falls back to raw frames automatically if enhancement is disabled or fails. |

> **Raw stays the default console view.** The untouched `/mjpeg` feed is the
> reference path for obstacles and distances. The opt-in Enhanced stream now
> uses the NLM + temporal chain below — visibly cleaner than raw on flat walls
> and much cleaner than the earlier Gaussian-coring defaults; switch to it via
> **Video → Enhanced** in the drawer.

### Enhancement chain

1. **Decode** — `simplejpeg` (libjpeg-turbo) to BGR with accurate IDCT (`fastdct=False`) and fast chroma upsampling (`fastupsample=True`).
2. **Separate luma** — BGR → LAB; luma denoise/sharpening and chroma cleanup act on separate channels so colour balance is preserved.
3. **Non-local means luma denoise** — default `ENHANCE_DENOISE=nlmeans`: `cv2.fastNlMeansDenoising` on the L channel only with `h = ENHANCE_NLM_H = 3.0` and 7×7 template/search windows (OpenCV's default search window of 21 costs ~60 ms per 640×480 frame; 7×7 costs ~10 ms). The legacy `gaussian` and `bilateral` base/detail-coring modes and `none` remain selectable through `ENHANCE_DENOISE`.
4. **Motion-adaptive temporal blend** — default `ENHANCE_TEMPORAL_ALPHA = 0.55`: compare the denoised luma with the previous denoised output. Pixels whose difference is below `2.0` luma levels blend with weight `alpha`; pixels above `10.0` use the current frame only (linear ramp between): `out = prev·w + cur·(1−w)`, `w = alpha · clip((10 − |cur − prev|) / 8, 0, 1)`. This averages residual grain only where the scene is still. History is dropped after `reset()`, a frame-size change, or a pause longer than `0.2 s` (e.g. nobody was watching Enhanced), so stale frames are never blended in.
5. **Optional CLAHE** — `ENHANCE_CLAHE_CLIP` (clip limit, fixed `8×8` tiles) is applied to the denoised luma and defaults to `0.0` (off): live multi-frame tests showed positive clip levels brought flat-wall grain straight back (1.43 raw → 1.62 at clip 1.5).
6. **Thresholded edge sharpening** — a high-threshold unsharp mask on luma (`ENHANCE_USM_RADIUS = 1.4`, `ENHANCE_USM_AMOUNT = 0.60`, gate `T = ENHANCE_USM_THRESHOLD = 3`) restores crispness after denoising: detail below `0.5·T = 1.5` luma levels is ignored (flat-wall grain is not re-amplified), detail above `1.5·T = 4.5` is added fully, with a linear ramp between. In the legacy `gaussian`/`bilateral`/`none` modes, `ENHANCE_USM_RADIUS`/`AMOUNT`/`THRESHOLD` keep their original base/detail-coring or classic-USM meanings.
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
- **Lazy CPU use** — frames are submitted for enhancement only while at least one client is connected to `/mjpeg/enhanced`; raw-only viewers cost zero enhancement CPU. Temporal history is dropped after any 0.2 s gap between processed frames, so returning to Enhanced or a stalled stream never blends an old frame.
- **Per-frame failure isolation** — if enhancement raises, the raw JPEG is published on the enhanced stream for that frame. After 3 consecutive failures (`failed_total`), the pipeline switches the enhanced hub to raw passthrough at runtime (`fallback: true`, `display: "raw"`). With `ENHANCE_ENABLED=false` the worker is not started and both paths serve raw frames.
- **Stall handling** — after 5 s without frames, both hubs close their MJPEG clients and the console falls back to the **NO LIVE FEED** standby frame. The console's 2 s freshness check uses the raw frame timestamp, so enhanced and raw share the same live/stale state.
- **Observability** — `/status` exposes `video.display` (`"enhanced"` or `"raw"`), `video.enhancement` (`enabled`, `active`, `fallback`, `processing_ms`, `p95_ms`, `processing_fps`, `processed_total`, `failed_total`, `skipped_total`, `clients`, `settings`, `samples`, `enhanced_frame_age_s`) and per-hub client counts (`mjpeg_clients_raw`, `mjpeg_clients_enhanced`). `PerformanceMonitor` keeps a rolling 100-sample window of processing durations.

### Research & benchmarks

**Test setup.** Real E88 WiFi_CAM (`192.168.4.153`), **90 consecutive 640×480 frames** captured from the live `/mjpeg` stream (~21.9 fps, lights on, raw JPEG average **15.9 KB**); all 90 frames are used for every metric below. Earlier single-frame and Gaussian-coring evaluations missed the problem visible in live playback — residual grain on flat walls — so this round measures temporal noise across consecutive frames plus region-level detail checks:

- **Flat wall** (`y 40:320, x 15:200`) — `wall_t`: temporal std of luma across the 90 frames (lower = less flicker/grain); `wall_s`: mean spatial Laplacian std (lower = less static micro-noise); `wall_ct`: temporal std of LAB chroma (lower = less colour noise).
- **Wood slats** (`y 90:360, x 450:620`) — `slats` (`wood_dy`): mean vertical luma gradient (structure/contrast of the slats; higher = crisper slats); `wood_lap`: mean Laplacian variance (grain also inflates this, so judge alongside slats and visual crops).
- **Door frame / outlet edge** (`y 20:360, x 230:430`) — `maxgrad`: mean strongest horizontal luma gradient (higher = sharper edges; far above raw = halos/over-sharpening).
- **Brightness** — wall mean 154.4 → 155.6 and wood mean 67.8 → 66.3 with the 1.03 contrast gain, with no clipping problem (enhanced luma max 215).

Benchmarks ran in WSL2 Ubuntu on an Intel i9-13900KF host with Python 3.15.3, OpenCV 5.1.0, simplejpeg 1.10.1 and NumPy 2.5.5, using the production `FrameEnhancer` via `scratch/bench_live_clean.py` with OpenCV's default threading (timings vary by ~1 ms with host load). Phone (S22 Plus) browser latency was **not** measured on this host — the numbers are host measurements and should be verified on the target device.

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
  toggle can opt into **Enhanced** (`/mjpeg/enhanced`, the cleaned NLM +
  temporal display stream) or return to **Raw** (`/mjpeg`, the default).
  Phones and tablets keep the 4:3 feed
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
> stream is a cleaner, sharper display for piloting, not a measurement
> reference.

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
values fall back to `nlmeans`.

| Variable | Default | Range / choices | Description |
|----------|---------|-----------------|-------------|
| `ENHANCE_ENABLED` | `true` | `true` / `false` | Start the enhancer worker; when `false`, both streams serve raw frames |
| `ENHANCE_QUALITY` | `88` | 60–95 | Output JPEG quality |
| `ENHANCE_DENOISE` | `nlmeans` | `nlmeans`, `gaussian`, `bilateral`, `none` | Default non-local means luma denoise + temporal blend; legacy modes keep Gaussian/bilateral base/detail coring or the plain optional-CLAHE/USM path |
| `ENHANCE_NLM_H` | `3.0` | 0–20 (`0` disables NLM) | Non-local means luma strength (`h`; fixed 7×7 template/search windows) |
| `ENHANCE_TEMPORAL_ALPHA` | `0.55` | 0–0.9 (`0` disables) | Max blend weight of the previous denoised luma for still pixels (motion gate 2–10 luma levels; history resets after a 0.2 s gap) |
| `ENHANCE_CLAHE_CLIP` | `0.0` | 0–8 (`0` disables) | CLAHE clip limit (fixed 8×8 tile grid) applied after denoise in `nlmeans` mode or to the base in legacy modes; off by default because it amplified wall grain |
| `ENHANCE_USM_RADIUS` | `1.4` | 0.3–5.0 | Thresholded edge-sharpen Gaussian radius (in legacy `gaussian` mode also the base radius; classic USM radius in `none`) |
| `ENHANCE_USM_AMOUNT` | `0.60` | 0–2.0 (`0` = no boost) | Edge-sharpen strength in `nlmeans` mode; legacy `gaussian`/`bilateral` modes treat it as detail boost × (`1 + amount`) |
| `ENHANCE_USM_THRESHOLD` | `3` | 0–30 | Edge-sharpen gate: detail below `0.5×T` ignored, above `1.5×T` full (`T=3` → 1.5–4.5 luma levels); `0` disables the gate (legacy soft-coring threshold in `gaussian`/`bilateral`; classic gate in `none`) |
| `ENHANCE_CHROMA_SIGMA` | `4.0` | 0–6.0 (`0` disables) | Gaussian blur on LAB `a`/`b` chroma channels |
| `ENHANCE_CONTRAST_GAIN` | `1.03` | 0.8–1.3 | Gentle global luma contrast around neutral 128 |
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
