# Implementation Checklist

Use this as the execution checklist. Mark items only after their verification passes.

## Phase 1
- [x] P1-01 Plugin auto-stop on every manual input/command; single active plugin; lifecycle cleanup; latest-only plugin frames; dead overlay code removed; tests. (`tests/test_plugins.py`, `tests/test_ws_and_api.py`, `tests/test_controller_arbiter.py`)
- [x] P1-02 Shared finite `clamp_axis` in controller/strategies/UI; typed `/ws` validation rejects NaN/inf; tests. (`control/axes.py`, `web/schemas.py`, `tests/test_controller_arbiter.py`, `tests/test_ws_and_api.py`)
- [x] P1-03 Same-origin/CSRF protection for unsafe HTTP methods; Host allowlist middleware; non-loopback warning; tests. (WS auth intentionally not added.) (`web/security.py`, `tests/test_security.py`)
- [x] P1-04 `.video-feed` uses `contain` always; CSS test updated. (`web/static/app.css`, `tests/test_app.py`)
- [x] P1-05 `python-dotenv` declared/used; strict finite parsing with warnings; nested `PluginSettings`; `FLIGHT_LOG_CONTROLS`/`RC_DEBUG_PACKETS` wired; tests. (`config.py`, `tests/test_config.py`, `tests/test_packaging.py`)

## Phase 2
- [x] P2-01 Controller lock, owner/lease, `release_source`, plugin lockout, per-source WS/hidden-tab release; multi-client tests. (`tests/test_controller_arbiter.py`, `tests/test_ws_and_api.py`)
- [x] P2-02 Deadline loop + metrics; actual-dt throttle; takeoff hover persists; tests. (`tests/test_controller_arbiter.py`, `tests/test_input.py`)
- [x] P2-03 `CaptureService` worker recorder, measured FPS, unique names, atomic photo, list/resolve/delete; tests. (`services/capture.py`, `tests/test_capture.py`)
- [x] P2-04 `FrameHub` default size 1; stale-client timeout; headers; fallback race; display semantics; tests. (`services/video.py`, `tests/test_video.py`, `tests/test_enhance.py`)
- [x] P2-05 Async hygiene: capture calls via threadpool, no blocking I/O in async routes, dead helpers removed. (`web/api.py`, `web/ui.py`)

## Phase 3
- [x] P3-01 Remove `_CORE`; `create_app(settings)` with `app.state`; DI in API/UI; tests. (`web/app.py`, `tests/test_ws_and_api.py`, `tests/test_app.py`)
- [x] P3-02 `/ws/ui` push input + registry; `input.js` push/reconnect; UI timer no JS pull; tests. (`web/ui_input.py`, `web/static/input.js`, `tests/test_ui_input.py`, `tests/test_ws_and_api.py`, `tests/test_ui.py`)
- [x] P3-03 Diagnostics recorder + sampler + endpoints + UI panel; tests. (`services/diagnostics.py`, `runtime.py`, `web/api.py`, `web/ui.py`, `tests/test_diagnostics.py`, `tests/test_ws_and_api.py`)
- [x] P3-04 Pydantic schemas for WS/snapshot/input config/capture/diagnostics; tests. (`web/schemas.py`, `services/input_config.py`, `tests/test_ws_and_api.py`, `tests/test_input_config.py`)
- [x] P3-05 Enhancement per-stage timings + optional thread cap setting; tests. (`services/enhance.py`, `tests/test_enhance.py`, README runtime-instrumentation note)
- [x] P3-06 CI workflow; fake-drone integration test; console script; `uv.lock` updated; docs. (`.github/workflows/ci.yml`, `tests/test_fake_drone_integration.py`, `scratch/fake_e88_drone.py`, `kestrel_e88/__main__.py`, `tests/test_packaging.py`)

## Phase 4
- [x] P4-01 Arming/preflight controller/API/WS/UI; disarmed gating; E-Stop/Land disarm; tests. (`control/flight_controller.py`, `runtime.py`, `web/schemas.py`, `web/api.py`, `web/ui.py`, `tests/test_controller_arbiter.py`, `tests/test_ws_and_api.py`)
- [x] P4-02 Touch pads + Touch mode + Space E-Stop hotkey; CSS/JS/server tests. (`web/static/input.js`, `web/static/app.css`, `web/ui.py`, `tests/test_ui.py`, `tests/test_input.py`)
- [x] P4-03 Input tuning store/API/UI; deadzone/invert/key bindings/profile persistence; tests. (`services/input_config.py`, `web/api.py`, `web/ui.py`, `tests/test_input_config.py`, `tests/test_ws_and_api.py`)
- [x] P4-04 Capture manager UI list/download/delete; tests. (`web/ui.py`, `tests/test_ws_and_api.py`, `tests/test_ui.py`)
- [x] P4-05 Diagnostics UI panel; verification. (`web/ui.py`, `tests/test_ui.py`)
- [x] P4-06 Hover/Rotate/Figure8 plugins + settings/caps; tests. (`services/plugins.py`, `config.py`, `tests/test_plugins.py`)
- [x] P4-07 README, `.env.example`, ADRs, plan docs, CodeGraph sync; final checks. (`README.md`, `.env.example`, `docs/decisions/0001-*.md` … `0003-*.md`, `docs/plans/`)

## Phase 5 — fresh audit findings
- [x] P5-01 Console input state machine (`web/console_state.py`): disarmed/rejected resets, controller-mirrored displays, throttled rejection notices; tests. (`tests/test_console_state.py`, `web/ui.py`)
- [x] P5-02 Ownership policy + Take/Release control + `/control/owner|take|release`; command/profile guards; plugin non-blocking. (`control/flight_controller.py`, `control/commands.py`, `web/api.py`, `tests/test_control_contract.py`, `tests/test_ws_and_api.py`, ADR 0004)
- [x] P5-03 Plugin default hover 0.0 → centred hover byte 128. (`services/plugins.py`, `config.py`, `tests/test_plugins.py`, `tests/test_control_contract.py`)
- [x] P5-04 Touch lift-off modes (hover/idle) + label/toggle; hover keeps lease for failsafe. (`services/input_config.py`, `web/console_state.py`, `web/ui.py`, `tests/test_input_config.py`, `tests/test_console_state.py`, ADR 0005)
- [x] P5-05 Enhanced stall/watchdog/reset + `/video/health`, `/video/enhanced/reset`. (`services/video.py`, `web/api.py`, `web/ui.py`, `tests/test_video.py`, `tests/test_ws_and_api.py`)
- [x] P5-06 Plugin preflight gate, countdown, auto-abort, phase/status surface. (`services/plugins.py`, `runtime.py`, `web/api.py`, `web/ui.py`, `tests/test_plugins.py`)
- [x] P5-07 Capture honesty: stale-photo guard, failed/zero-frame cleanup, `RecordingResult`, estimated FPS, `recording_info()` consistency. (`services/capture.py`, `web/api.py`, `web/ui.py`, `tests/test_capture.py`, `tests/test_app.py`)
- [x] P5-08 `/health` `started_at` (wall clock) + `uptime_s` (monotonic). (`runtime.py`, `web/api.py`, `tests/test_app.py`, `tests/test_ws_and_api.py`)
- [x] P5-09 `/ws/ui` connection binding + spoof rejection + owner-only release. (`web/ui_input.py`, `web/api.py`, `tests/test_ws_and_api.py`, `tests/test_ui_input.py`, ADR 0004)
- [x] P5-10 Security headers + scheme-aware origin. (`web/security.py`, `tests/test_security.py`)
- [x] P5-11 `_ThrottledLog` on `/ws` + `/ws/ui`; replies preserved. (`web/api.py`, `tests/test_ws_and_api.py`)
- [x] P5-12 Config validation: empty hosts rejected, duplicate bindings rejected. (`config.py`, `services/input_config.py`, `tests/test_config.py`, `tests/test_input_config.py`)
- [x] P5-13 Preflight `plugins.has_active()`; deadline countdown scheduling. (`runtime.py`, `services/plugins.py`, `tests/test_plugins.py`)
- [x] P5-14 UI/API consistency: structured results, alias handling, diagnostics totals, shared constants. (`web/ui.py`, `web/api.py`, `control/commands.py`, `tests/test_ui.py`, `tests/test_ws_and_api.py`)
- [x] P5-15 Zero-client publish guard while timestamps/recorder/plugins update. (`services/video.py`, `tests/test_video.py`)
- [x] P5-16 Input tuning reset/export/import + conflict detection + UI controls. (`services/input_config.py`, `web/api.py`, `web/ui.py`, `tests/test_input_config.py`, `tests/test_ws_and_api.py`, `tests/test_ui.py`)
- [x] P5-17 Fake-drone end-to-end full-flight scenario with wire-byte assertions. (`tests/test_fake_drone_e2e.py`)
- [x] P5-18 README, ADR 0004, ADR 0005, plan docs. (`README.md`, `docs/decisions/`, `docs/plans/`)

## Verification log (2026-12-29)

Run from `/home/anon/kestrel_e88` (WSL Ubuntu):

- `.venv/bin/pytest -q` → **180 passed** in ~34 s (includes fake-drone end-to-end integration).
- `.venv/bin/ruff check .` → **All checks passed!**
- `.venv/bin/ty check --python .venv kestrel_e88` → **All checks passed!**
- `git diff --check` → clean.
- `git diff --stat` / review: all product edits, tests, docs, CI and ADRs present; no sentinel/AI code or dependencies.

### Explicitly out of scope / not verified on this host

- **WebSocket authentication** — waived by the owner; `/ws` and `/ws/ui` remain unauthenticated.
- **Physical PS4/gamepad in-browser confirmation** — requires a physical pad and browser; injected-gamepad and server mapping tests pass.
- **Real E88 hardware flight testing** (arming, takeoff, plugins, failsafe timing over the AP link) — requires a powered drone; controller/protocol behaviour verified with unit tests and the localhost fake drone.
- **S22 Plus browser latency** — target-device measurement not possible on this host; host benchmarks remain documented in README.
- **Live E88 benchmark re-run** — the connected drone AP route was unavailable after the WSL restart, so existing production benchmark numbers were not re-measured; runtime `stages_ms` instrumentation is in place for re-measurement.

## Verification log (2026-12-30) — Phase 5

Run from `/home/anon/kestrel_e88` (WSL Ubuntu):

- `.venv/bin/pytest -q` → **240 passed** in ~50 s (includes the new
  `test_console_state.py`, `test_control_contract.py` wire-byte goldens and
  `test_fake_drone_e2e.py` full-flight scenario over real UDP sockets).
- `.venv/bin/ruff check kestrel_e88 tests` → **All checks passed!**
- `.venv/bin/ty check --python .venv kestrel_e88` → **All checks passed!**
- `git diff --check` → clean.

### Explicitly out of scope / not verified on this host (unchanged)

- **WebSocket authentication** — waived by the owner; `/ws` and `/ws/ui` remain unauthenticated.
- **Physical PS4/gamepad in-browser confirmation** — requires a physical pad and browser.
- **Real E88 hardware flight testing** — controller/protocol behaviour verified with unit tests, the localhost fake drone and the full-flight e2e scenario; live flight needs the drone on its AP link.
- **S22 Plus browser latency** and **live E88 benchmark re-run** — target device / live AP route unavailable on this host.

## Verification log (2026-12-30) — Phase 7

Run from `/home/anon/kestrel_e88` (WSL Ubuntu):

- `.venv/bin/pytest -q` → **257 passed** in ~62 s (includes
  `tests/test_protocol_discoveries.py` and the updated fake-drone e2e that
  replies to the camera-type probe and observes `Bw` on shutdown).
- `.venv/bin/ruff check kestrel_e88 tests` → **All checks passed!**
- `.venv/bin/ty check --python .venv kestrel_e88` → **All checks passed!**
- `git diff --check` → clean.

### Implemented and software-verified (Phase 7)

- `0x08` flip/roll flag held for `FLIP_TICKS = 50` (~2 s), model/controller
  `flip` command gated by `FLIP_ENABLED` (default off), armed state and pilot
  ownership; exposed via `/ws`, `/ws/ui`, `/capabilities` and the UI button
  only when enabled.
- `STOP_TICKS = 20` (stock ~21-frame clear window) and one-shot pulses at 20.
- Disarmed idle snap `AA 80 80 00 80 00 80 55` at ~750 ms (`RC_IDLE_SNAP`,
  default on), with pending pulses draining at normal cadence first.
- Yaw/roll/pitch trims ±15 persisted in `InputConfig`, applied as raw byte
  offsets on the RC model, UI sliders, reset/export/import.
- Camera-type probe after `Bv` (MJPEG/H264 replies, non-probe datagram
  passthrough), exposed in `/status`, `/video/health`, `/capabilities` and
  diagnostics; `Bw` on receiver stop; `Bx`/`By` senders and
  `POST /video/camera/rotate` / `POST /video/camera/switch` (409 on cameraType 1
  or stopped receiver); **Rotate feed** button and camera-type diagnostic line.

### Explicitly not verified on this host (Phase 7)

- **On-drone wire behaviour**: whether the real E88 accepts the `AA…55` idle
  snap at 750 ms, acts on `Bw` before socket close, reports the probe reply
  reliably on our cameraType-1 unit, rotates via `Bx`, and how `flip`/trims
  behave in flight. Requires a powered E88 on its AP link.
- **Flip flight safety**: the stock ~2 s `0x08` hold is implemented, but
  indoor flight testing with `FLIP_ENABLED=true` has not been performed.

## Verification log (2026-12-30) — Phase 8 (naming cleanup and app cross-check)

Run from `/home/anon/kestrel_e88` (WSL Ubuntu):

- `.venv/bin/pytest -q` → **257 passed** in ~61 s (same suite after the
  old adapter/model names → E88 naming cleanup).
- `.venv/bin/ruff check kestrel_e88 tests` → **All checks passed!**
- `.venv/bin/ty check --python .venv kestrel_e88` → **All checks passed!**
- `git diff --check` → clean.
- Naming scan: no old-stack filenames remain in source, tests, or docs; only
  the factual vendor package `com.cooingdv.rcfpv` references remain in
  `docs/research/e88-protocol-app-audit.md`.
- Additional app audit: `TH+FPV 4.6.1` is the same WiFi_CAM protocol family
  with older wiring and no E88-applicable additions; `HK-8K_WiFi 4.5.3`
  shares framing/transport but has divergent stick manipulation and a
  variant-only `right_hand_traffic` bit `0x20`. No E88 protocol code or test
  changes were required; details in `docs/research/e88-protocol-app-audit.md`
  §5.

### Explicitly not verified on this host (unchanged)

- **On-drone wire behaviour**: `AA…55` idle snap at 750 ms, `Bw` stream stop,
  probe timing, `Bx` orientation, and `flip`/trim flight effects still need
  a powered E88 on its AP link.

## Verification log (2026-12-30) — Phase 9 (native + Java deep pass)

Research/documentation pass; no product code changes. Run from
`/home/anon/kestrel_e88` (WSL Ubuntu):

- `.venv/bin/pytest -q` → **257 passed** (unchanged suite, re-run after doc
  updates).
- `.venv/bin/ruff check kestrel_e88 tests` → **All checks passed!**
- `.venv/bin/ty check --python .venv kestrel_e88` → **All checks passed!**
- `git diff --check` → clean.

### New knowledge recorded

- **Inbound 8090 status frames exist** (correction of the Phase 6 note "no
  status traffic on 8090"): the stock `cmdSocketEnterance` thread parses
  8-byte `55 … 99`-family frames with rule `(b5 == b6) != ((b4 ^ b3 ^ b2) &
  0xff)`, dedupes on byte 1 and forwards state byte 2 to
  `PlayActivity.snapState` (`0` → photo, `1` → record). Receive-side only;
  recorded as audit §2/§4 item 7, decode implemented in the harness.
- **Throttle `0x66`/`0x99` sanitisation is stock behaviour** (applied in
  `PlayActivity.onAccNotify`), confirming Kestrel's `_sanitize` parity.
- **Gated non-adoptions** (audit §4 item 8): stock `0xA1 → 0xA3` axis-byte
  substitution and the speed-dependent centre deadband (`CUR_OFFSET_VALUE`
  6/10/15). Not adopted without live A/B wire evidence.
- **Prior pcaps are not a wire reference**: `APKDecompile/analysis/
  pcap-variant-report.md` classifies all `e88pilot/packets/*` as the
  cameraType-2-style `cc 5a`/7080 variant.
- **6.1.8 vs 6.2.2**: `BaseCmd` protocol code byte-identical (normalised
  diff = 0); `Camera.java` cosmetic only.

### Hardware verification procedure (when the E88 AP is available)

Saved, ready-to-run: `APKDecompile/scripts/e88_wire_harness.py` (stdlib
only, passive by default; `--send` gates wire activity, `--send --flight`
gates the flight-affecting control stage). Stages map 1:1 to the Phase 7
"not verified" list: probe reply + latency, idle `AA…55` acceptance while
watching stream health, `Bx` orientation (visual), `Bw` stream stop, the new
8090 status-frame listener (trigger a drone-side snap/record if the unit has
the button), and — only with `--flight` — hover + 21-frame calibration pulse
at 25 Hz. Flip (`0x08` with full deflection) remains a manual, clear-area
check per Phase 7.

### CodeGraph note (Phase 9)

`.codegraph` sync remains blocked by `SQLITE_BUSY` (the lock is held by the
session's own Windows-side CodeGraph MCP daemon; no WSL process holds the
db). No product code changed in this phase (docs/tooling only), so the
existing index is still code-accurate. Re-run after the session ends if a
refresh is wanted: `codegraph sync /home/anon/kestrel_e88`.
