# Scratch — verification scripts & benchmarks

Reference toolbox used while building and verifying the Kestrel E88 stack.
Nothing here is imported by the application; it is kept so the UI checks,
isolated test setup and enhancement benchmarks can be re-run later.

## Layout

| Path | Contents |
|------|----------|
| `*.js` | Playwright browser checks, layout audits and README screenshot captures (real Windows Chrome) |
| `*.py` | `fake_e88_drone.py` (UDP video test sender) and enhancement benchmarks |
| `package.json` / `node_modules/` | `playwright-core` (git-ignored), already installed |
| `artifacts/` | Generated screenshots and comparison images (git-ignored) |
| `docs/enhance_*.jpg` | README comparison images written by `make_readme_images.py` |

## Running browser scripts

The scripts use the Windows Chrome at
`C:\Program Files\Google\Chrome\Application\chrome.exe` via `playwright-core`.
Run them with the artifacts folder as the working directory so relative
screenshot outputs land in `artifacts/` (module resolution still finds
`../node_modules`):

```powershell
# from Windows, repo checked out in WSL:
$scratch = "\\wsl.localhost\Ubuntu\home\anon\kestrel_e88\scratch"
Set-Location "$scratch\artifacts"
node ..\kestrel_ui_check.js
```

If `node_modules` is ever missing: `cd scratch && npm install`.

### Servers expected by the scripts

| Script group | Expected server |
|--------------|-----------------|
| `kestrel_ui_check.js`, `kestrel_e2e.js`, `dom_check.js`, `inspect_dom.js`, `layout_check.js`, `live_audit.js`, `live_check.js`, `fallback_check.js`, `redesign_audit.js`, `baseline_audit.js`, `standby_desktop.js`, `diag_live.js`, `verify_polish.js`, `layout_pills.js`, `shot_glass.js`, `shot_glass_detail.js`, `shot_pills.js`, `audit_current.js`, `inspect_menu.js`, `inspect_theme.js` | Isolated test server on `http://localhost:8001` |
| `adaptive_audit.js`, `center_audit.js`, `measure_layout.js`, `desktop_actual.js`, `capture_readme*.js`, `inspect_controls.js` | Live server on `http://127.0.0.1:8000` |
| `ps4_e2e.js` | Old `e88pilot` dev server on `:5173` / `:8000` (reference only) |

Isolated server (WSL, repo root `/home/anon/kestrel_e88`):

```bash
DRONE_IP=127.0.0.1 CONTROL_PORT=18090 VIDEO_PORT=18080 WEB_PORT=8001 \
  CAPTURES_DIR=/tmp/kestrel_test_captures \
  nohup .venv/bin/python -m kestrel_e88 > /tmp/kestrel_e88_test.log 2>&1 &
```

Fake video drone (WSL; defaults to the real 640×480 frame in
`scratch/fake_frame.jpg` at 25 fps — close to the real E88's ~22 fps live feed
and 25 Hz control loop; `--fps` is capped at 30):

```bash
nohup .venv/bin/python scratch/fake_e88_drone.py \
  --video-port 18080 --fps 25 > /tmp/fake_e88.log 2>&1 &
```

Run the Playwright checks **sequentially, never in parallel** — they share the
same backend control state / input mode.

## Script index

| Script | Purpose |
|--------|---------|
| `kestrel_ui_check.js` | Main UI check on `:8001` (raw default feed, Raw/Enhanced toggle, status pills, axis quadrants, keyboard axes, drawer, Photo, errors) |
| `video_mode_check.js` | Focused raw-default and Video toggle check (lazy enhancement while raw, Enhanced opt-in stats, desktop + phone-landscape drawer scroll, reload keeps raw, raw endpoint sanity) |
| `kestrel_e2e.js` | Injected PS4 gamepad end-to-end check on `:8001` |
| `verify_polish.js` | Cockpit polish + glassmorphism check on `:8001`: themed Quasar controls, collapsible sections, semantic pills, on-stage chips, glass blur, axis dock markup, touch pads, drawer focus/inert, `/ws/ui` offline warning |
| `layout_pills.js` | Status pill / readout overlap audit at 13 viewports × calm/all-chips on `:8001` |
| `shot_glass.js`, `shot_glass_detail.js` | Glassmorphism + axis dock screenshots (`glass-*.png`, `detail-*.png` at DPR 2) from `:8001` |
| `audit_current.js`, `shot_pills.js`, `inspect_controls.js`, `inspect_menu.js`, `inspect_theme.js` | Exploratory cockpit layout, pill, uploader/menu and theme inspection scripts |
| `standby_desktop.js` | Standby-frame check at 2560/1920/phone-landscape when no drone is streaming |
| `live_check.js` / `fallback_check.js` | Live-feed layout fit and stall/fallback behaviour |
| `adaptive_audit.js` | 8-viewport desktop/tablet/phone responsive layout + screenshots |
| `center_audit.js` | Centring/overlap audit for quadrants + T/Y/P/R readout across viewports |
| `measure_layout.js` | Status-bar / axis / readout bounding boxes and font sizes |
| `baseline_audit.js`, `redesign_audit.js`, `layout_check.js`, `live_audit.js`, `dom_check.js`, `inspect_dom.js`, `diag_live.js`, `desktop_actual.js` | Earlier exploratory layout/DOM audits kept for reference |
| `capture_readme.js`, `capture_readme_43.js`, `capture_readme_final.js` | Capture README screenshots from `:8000` (`capture_readme_final.js` → 1600×900 hero) |
| `ps4_e2e.js` | Old `e88pilot` PS4 check (not used by `kestrel_e88`) |
| `fake_e88_drone.py` | Minimal localhost E88 video sender for isolated testing |
| `capture_live_frames.py` | Saves consecutive validated `/mjpeg` frames from a running server into `/tmp/kestrel_bench/live_raw/frame_*.jpg` (`base_url`, `out_dir`, `count`; pass `/tmp/kestrel_bench/live_now` for the current 90-frame reference set) |
| `bench_live_clean.py` | **Primary live benchmark** — production `FrameEnhancer` (NLM + motion-adaptive temporal blend + thresholded edge sharpen) on all 90 frames of `live_now`, with old-Gaussian, spatial-only, NLM-h, CLAHE, sharpen-off, chroma-off, upscale and quality ablations plus component microbenchmarks; renders frames to `/tmp/kestrel_bench/clean/` |
| `experiment_fix_feed.py` | Diagnostic sweep that found the NLM + thresholded-USM cleaner on `live_now` (writes rendered candidates and metric sheets to `/tmp/kestrel_bench/fixfeed`) |
| `experiment_temporal.py` | Motion-adaptive temporal blend sweep on all 90 `live_now` frames + 3 px/frame synthetic pan ghost test (writes sheets to `/tmp/kestrel_bench/fixfeed`) |
| `experiment_temporal_tune.py` | Edge-sharpen radius/amount/threshold and chroma sweep for the temporal NLM chain + 2× zoom crops (`/tmp/kestrel_bench/fixfeed/zoom_sheet.jpg`) |
| `bench_live_defaults.py` | Historical Gaussian-coring round benchmark on 45 frames of `live_raw` (kept for reference; current primary is `bench_live_clean.py`) |
| `experiment_enhance.py` | Shared metric regions/helpers + first coring-chain experiments (writes `/tmp/kestrel_bench/exp3`) |
| `experiment_enhance2.py` … `experiment_enhance6.py` | Recorded tuning rounds on the same 45 live frames: 8-bit vs 16-bit CLAHE and coring sweep (`exp4`), base/detail finalists (`exp5`), structure-masked CLAHE (`exp6`), finalist parameter sweeps (`exp7`), Gaussian vs bilateral base (`exp8`) |
| `live_enhance_search.py` | Early superseded search over the 45-frame sample (kept for history) |
| `make_sheet.py` | Contact-sheet renderer for experiment frames (`EXP_DIR`, modes full/wall/wood/pipe) |
| `bench_enhance.py` | Historical round-1 benchmark on the 89-frame `/tmp/kestrel_bench/stream.bin` capture (decode/denoise/CLAHE/USM/encode, PNG visuals) |
| `bench_finalists.py` | Historical round-2 finalists benchmark on `stream.bin` |
| `bench_pipeline.py` | Earlier production `FrameEnhancer` benchmark on `stream.bin` — superseded by `bench_live_defaults.py` |
| `bench_scale.py` | OpenCV thread-count scaling and synthetic 1024×768 / 1280×720 headroom (`stream.bin`) |
| `bench_stream.py` | Live raw vs enhanced MJPEG fps/bytes/status check against a running server (`base_url`, `seconds`) |
| `make_readme_images.py` | Builds `docs/enhance_raw.jpg`, `docs/enhance_default.jpg`, `docs/enhance_options.jpg` from frame 45 of the 90-frame `live_now` capture (production defaults sequentially through frames 0..45) |

`bench_live_clean.py`, `experiment_fix_feed.py`, `experiment_temporal*.py` and
`make_readme_images.py` read the 90-frame current-scene capture in
`/tmp/kestrel_bench/live_now/frame_*.jpg` (refresh it with
`capture_live_frames.py http://127.0.0.1:8000 /tmp/kestrel_bench/live_now 90`
while the drone is streaming). `bench_live_defaults.py`,
`live_enhance_search.py`, `experiment_enhance*.py` and `make_sheet.py` read the
older 133-frame capture in `/tmp/kestrel_bench/live_raw/frame_*.jpg`; their
renders go to `/tmp/kestrel_bench/exp*` and `/tmp/kestrel_bench/final/`. The
earlier `bench_enhance.py`, `bench_finalists.py`, `bench_pipeline.py` and
`bench_scale.py` expect the 89-frame capture
`/tmp/kestrel_bench/stream.bin` and write visuals under
`/tmp/kestrel_bench/vis*`. Run from the repo root with `.venv/bin/python`.

For realistic video-path checks, launch the isolated server and fake
drone as above, then run:

```powershell
# from scratch\artifacts (Windows):
node ..\kestrel_ui_check.js
node ..\video_mode_check.js
node ..\kestrel_e2e.js
```

```bash
# from the repo root (WSL):
.venv/bin/python scratch/bench_stream.py http://127.0.0.1:8001 5
```
