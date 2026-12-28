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
| `kestrel_ui_check.js`, `kestrel_e2e.js`, `dom_check.js`, `inspect_dom.js`, `layout_check.js`, `live_audit.js`, `live_check.js`, `fallback_check.js`, `redesign_audit.js`, `baseline_audit.js`, `standby_desktop.js`, `diag_live.js` | Isolated test server on `http://localhost:8001` |
| `adaptive_audit.js`, `center_audit.js`, `measure_layout.js`, `desktop_actual.js`, `capture_readme*.js` | Live server on `http://127.0.0.1:8000` |
| `ps4_e2e.js` | Legacy `e88pilot` dev server on `:5173` / `:8000` (old stack, reference only) |

Isolated server (WSL, repo root `/home/anon/kestrel_e88`):

```bash
DRONE_IP=127.0.0.1 CONTROL_PORT=18090 VIDEO_PORT=18080 WEB_PORT=8001 \
  CAPTURES_DIR=/tmp/kestrel_test_captures \
  nohup .venv/bin/python -m kestrel_e88 > /tmp/kestrel_e88_test.log 2>&1 &
```

Fake video drone (WSL, 640×480 / 60 fps / 1280×720 variants):

```bash
nohup .venv/bin/python scratch/fake_e88_drone.py \
  --video-port 18080 --image /tmp/kestrel_test_frame.jpg --fps 60 > /tmp/fake_e88.log 2>&1 &
```

Run the Playwright checks **sequentially, never in parallel** — they share the
same backend control state / input mode.

## Script index

| Script | Purpose |
|--------|---------|
| `kestrel_ui_check.js` | Main UI check on `:8001` (raw/live feed, status pills, axis quadrants, keyboard axes, drawer, Photo, errors) |
| `kestrel_e2e.js` | Injected PS4 gamepad end-to-end check on `:8001` |
| `standby_desktop.js` | Standby-frame check at 2560/1920/phone-landscape when no drone is streaming |
| `live_check.js` / `fallback_check.js` | Live-feed layout fit and stall/fallback behaviour |
| `adaptive_audit.js` | 8-viewport desktop/tablet/phone responsive layout + screenshots |
| `center_audit.js` | Centring/overlap audit for quadrants + T/Y/P/R readout across viewports |
| `measure_layout.js` | Status-bar / axis / readout bounding boxes and font sizes |
| `baseline_audit.js`, `redesign_audit.js`, `layout_check.js`, `live_audit.js`, `dom_check.js`, `inspect_dom.js`, `diag_live.js`, `desktop_actual.js` | Earlier exploratory layout/DOM audits kept for reference |
| `capture_readme.js`, `capture_readme_43.js`, `capture_readme_final.js` | Capture README screenshots from `:8000` (`capture_readme_final.js` → 1600×900 hero) |
| `ps4_e2e.js` | Legacy `e88pilot` PS4 check (not used by `kestrel_e88`) |
| `fake_e88_drone.py` | Minimal localhost E88 video sender for isolated testing |
| `bench_enhance.py` | Round 1 enhancement benchmark (decode/denoise/CLAHE/USM/encode, PNG visuals) |
| `bench_finalists.py` | Round 2 benchmark of finalist enhancement settings |

`bench_*.py` expect `/tmp/kestrel_bench/stream.bin` (a short capture of
`/mjpeg` split on MJPEG boundaries) and write visual comparisons under
`/tmp/kestrel_bench/vis*`.
