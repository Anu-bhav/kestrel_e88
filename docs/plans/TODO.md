# Kestrel E88 Improvement Plan

Source: architecture/code review of `b2f14d6` (2026-12-29). Scope: all review findings,
architecture recommendations, optimisations and feature suggestions **except WebSocket
authentication**, which the owner explicitly waived.

Status values: `BACKLOG`, `READY`, `IN_PROGRESS`, `BLOCKED`, `DONE`.

## Phase 1 — Safety, security (non-WS-auth), config and UI correctness

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P1-01 | Central plugin auto-stop on manual input/commands; single active plugin; lifecycle cleanup; no stale plugin frames; remove dead overlay queue | High | DONE | — | Tests prove E-Stop/Land/Takeoff/WS/UI/touch input cancel plugins; second plugin start rejected; finished plugin disappears from `running()`; queue empty when idle. `pytest tests/test_control.py tests/test_plugins.py` |
| P1-02 | Shared finite clamping + typed `/ws` payload validation (reject NaN/inf; no auth added) | High | DONE | — | `NaN`/`Infinity` rejected; all controller/strategy/UI paths use shared clamp; tests. `pytest tests/test_control.py tests/test_app.py` |
| P1-03 | CSRF/same-origin protection for mutating HTTP endpoints + host validation + non-loopback warning (WS auth explicitly out of scope) | High | DONE | — | Cross-origin `POST /capture/*`, `/plugins/*`, `/safety/*`, `/input/config` rejected 403; same-origin/API clients without Origin allowed; Host allowlist blocks foreign hostnames; tests. |
| P1-04 | Raw feed must stay uncropped on all viewports (`object-fit: contain`) | High | DONE | — | CSS + test updated; no `cover` on `.video-feed`. |
| P1-05 | Robust `.env` loading (inline comments, quoted values, python-dotenv), finite/strict config validation with warnings, single settings source for controller/plugins, wire or remove dead settings | High | DONE | — | `.env.example` copied with comments parses identically; edited commented values apply; `nan` falls back with warning; controller/plugins take values from `Settings`; tests. |

## Phase 2 — Control/video reliability

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P2-01 | Control arbiter: source ownership/leases, per-source release, single-writer lock in `FlightController`, plugin lockout, WS disconnect releases only own source, hidden tab releases lease | High | DONE | P1-01, P1-02 | Multi-client tests; WS disconnect does not neutralise another owner; hidden tab does not fight active tab; no race in strategy/mode swaps. |
| P2-02 | Actual-dt latched throttle, fix takeoff hover overwrite, deadline-based 25 Hz loop + loop metrics (Hz/jitter/packets/send errors) | High | DONE | P2-01 | Loop deadline test; throttle ramp uses elapsed time; takeoff hover persists until pilot changes throttle; stats exposed in `/status`. |
| P2-03 | Capture service: worker-thread recorder, measured FPS, unique collision-safe filenames, atomic photo writes, non-blocking API/UI, capture list/download/delete | High | DONE | — | Recording does not block frame pump; AVI FPS near measured input rate; same-second photos do not collide; API tests. |
| P2-04 | Latest-only MJPEG hub, stale-client timeout for new connections, no-store/buffering headers, stall/fallback race cleanup, `/status` display semantics | Medium | DONE | — | Queue size 1 default; client connecting during stall closes after timeout; fallback publishes raw only; `/status.video.display` reflects active enhanced clients; tests. |
| P2-05 | Safe shutdown and async hygiene (blocking I/O off event loop, capture calls via threadpool, dead helpers removed) | Medium | DONE | P2-03 | No blocking file I/O in async routes; tests. |

## Phase 3 — Architecture, observability, performance

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P3-01 | Remove global `_CORE`; app factory/DI: `AppState` on `app.state`, injected into API/UI closures; module-level app kept for uvicorn | High | DONE | P2-01 | No `runtime.get_core()` in routes/UI; tests can inspect `app.state.core`; app works. |
| P3-02 | Push-based browser input over `/ws/ui` + per-client snapshot registry; replace 30 Hz `ui.run_javascript` pull | High | DONE | P2-01, P3-01 | `input.js` pushes snapshots/heartbeats; UI timer reads registry with no JS round-trip; reconnect/disconnect handled; tests for registry/endpoint. |
| P3-03 | Diagnostics black-box: JSONL event log with rotation, ring buffer, sampler, events from control/plugins/video; `/diagnostics`, `/diagnostics/export`, UI panel | High | DONE | P3-01, P2-02 | Events recorded; export downloads JSONL; status shows loop/video/diagnostics; tests. |
| P3-04 | Typed API contracts / schemas for WS messages, input config, capture, diagnostics; response consistency | Medium | DONE | P1-02 | Pydantic models validate WS/input config; OpenAPI updated; tests. |
| P3-05 | Enhancement observability/optimisation: per-stage timing, optional OpenCV thread cap setting, benchmark note; raw hub/encoder keep `simplejpeg` | Medium | DONE | — | Stage timings in `/status`; thread cap env applied; tests. |
| P3-06 | CI workflow (`ruff`, `ty`, `pytest`), fake-drone integration test in `tests/`, console script entry point, `uv.lock` updated | Medium | DONE | — | Workflow file present; `uv run` commands documented; `kestrel-e88` entry point; integration test passes. |

## Phase 4 — Features

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P4-01 | Arming/preflight safety state machine: disarmed default, preflight checks (video live, receiver/loop running, neutral), arm/disarm API/UI/WS, E-Stop/Land disarm, takeoff/plugins require armed | High | DONE | P2-01, P2-02 | Disarmed motion/commands rejected; arm fails with reasons until video live; E-Stop/Land disarm; UI shows state; tests. |
| P4-02 | Touch/virtual joysticks for phones/tablets + input mode Touch; Space keyboard E-Stop hotkey | High | DONE | P3-02, P4-01 | Touch mode maps two pads to yaw/throttle and roll/pitch with deadzone; hidden/blur releases; JS/CSS/UI present; server tests. |
| P4-03 | Input tuning UI/API: persisted deadzone, invert axes, keyboard remapping, profile persistence, status HUD shows profile/mode | Medium | DONE | P3-02, P3-04 | `data/input.json` persists; JS gets bindings; server applies deadzone/invert/profile; API/UI tests. |
| P4-04 | Capture manager UI: recent captures list with download/delete + photo/record via capture service | Medium | DONE | P2-03, P3-01 | UI lists captures, links work, delete refreshes; tests/API. |
| P4-05 | Diagnostics UI panel: loop/video/enhancer stats, recent events, download log | Medium | DONE | P3-03 | Drawer shows live metrics and download link. |
| P4-06 | Plugin expansion & safety envelope: TimedHover, SlowRotate, Figure8; settings-driven params, bounded durations, single active, auto-stop on any manual input/command | Medium | DONE | P1-01, P4-01 | New plugins registered, start/stop/complete cleanly, duration clamped, tests. |
| P4-07 | Docs, `.env.example`, ADRs, README rewrite for all changes, scratch/index updates | Medium | DONE | all | README matches code/config/API; `.env.example` complete; ADRs written; `git diff --check`. |

## Phase 5 — Fresh audit findings (2026-12-30)

Follow-up audit of the Phase 1–4 implementation; all items probe-verified
before implementation. Status values as above.

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P5-01 | Fix stale latched throttle after disarm/re-arm/reject: reset local UI throttle/axes/keys on disarmed transitions and rejected inputs, never ramp/push while disarmed, mirror accepted controller state; pure `ConsoleInput` state machine | High | DONE | P3-02 | `tests/test_console_state.py` (14 tests): disarmed reset, rejected-push reset + throttled notice, takeoff hover sync, display mirror. |
| P5-02 | Non-owner command guard: `takeoff`/`calibrate`/`toggle_headless`/`set_profile` blocked by another active pilot; `land`/`estop` global; plugins/passive/expired owners non-blocking; manual commands cancel plugins; ownership visibility + Take/Release control | High | DONE | P2-01 | `tests/test_control_contract.py`, `tests/test_ws_and_api.py` (`/control/owner|take|release`); ADR 0004. |
| P5-03 | Plugin default hover must be centred hover (`hover_throttle=0.0` → byte 128, not climb) | High | DONE | P1-01 | `tests/test_plugins.py` default-hover test; protocol golden in `tests/test_control_contract.py`; e2e plugin hover byte. |
| P5-04 | Touch lift-off release modes (`hover`/`idle`, persisted) + visible toggle/label; hover keeps lease so failsafe stays armed; hidden/disconnect always safe idle | High | DONE | P4-02 | `tests/test_console_state.py`, `tests/test_control_contract.py`, `tests/test_input_config.py`; ADR 0005. |
| P5-05 | Enhanced-stream stall/watchdog: per-hub publish timestamps, enhancer timeout/supervisor/fallback/diagnostics/reset | High | DONE | P2-04 | `tests/test_video.py`; `/video/health` + `/video/enhanced/reset` API tests. |
| P5-06 | Plugin preflight gate + start countdown + auto-abort on stale video/owner change/disarm/receiver stop; phase/countdown/last-abort status | High | DONE | P1-01 | `tests/test_plugins.py` (preflight, countdown abort, stale-video abort); e2e plugin envelope. |
| P5-07 | Capture edge cases: session states, zero-frame/failed cleanup, honest stop results, short-recording FPS estimate, stale-photo guard | High | DONE | P2-03 | `tests/test_capture.py`, `tests/test_app.py` (503 stale photo, honest failures); ADR 0005. |
| P5-08 | `/health` wall-clock `started_at` + monotonic `uptime_s` | Medium | DONE | P3-01 | `tests/test_app.py`, `tests/test_ws_and_api.py`. |
| P5-09 | `/ws/ui` spoofing defence: connection-bound `client_id` claim, reject changed ids, release only by owner | High | DONE | P3-02 | `tests/test_ws_and_api.py` (spoof, isolation, warning throttle); ADR 0004. |
| P5-10 | HTTP hardening: scheme-aware origin check + security headers (`nosniff`, `DENY`, `no-referrer`, CSP `frame-ancestors 'none'`) | Medium | DONE | P1-03 | `tests/test_security.py` (25 tests). |
| P5-11 | WS log flood protection: `_ThrottledLog` aggregation on `/ws` + `/ws/ui` with error replies preserved | Medium | DONE | P3-02 | `tests/test_ws_and_api.py` (flood + summary, changed-id warning). |
| P5-12 | Config/input validation: non-empty `DRONE_IP`/`WEB_HOST`, duplicate cross-action key bindings rejected | Medium | DONE | P1-05 | `tests/test_config.py`, `tests/test_input_config.py`. |
| P5-13 | Preflight race/timing: preflight uses `plugins.has_active()`; deadline-based countdown scheduling | Medium | DONE | P4-06 | `tests/test_plugins.py`, `runtime.py`. |
| P5-14 | UI/API consistency: checked command results, `emergency_stop` alias, diagnostics total clients from health snapshot, shared command constants | Medium | DONE | P3-04 | `tests/test_ui.py`, `tests/test_ws_and_api.py`, `control/commands.py`. |
| P5-15 | Publish optimisation: skip hub publishes with zero MJPEG clients while timestamps/recorder/plugins still update | Medium | DONE | P2-04 | `tests/test_video.py` zero-client guard test. |
| P5-16 | Input tuning extras: reset / export / import + conflict detection; UI controls wired | Medium | DONE | P4-03 | `tests/test_ws_and_api.py`, `tests/test_input_config.py`, `tests/test_ui.py`. |
| P5-17 | Fake-drone end-to-end scenario test: full flight over real UDP with wire-byte assertions | Medium | DONE | P3-06 | `tests/test_fake_drone_e2e.py` (arm, plugin envelope, takeoff/hover, abs axes, photo, recording, estop, yaw, enhanced reset, `/ws/ui` release). |
| P5-18 | Docs: README (ownership, touch lift-off, API table, security headers, `/ws/ui` binding), ADRs 0004/0005, plan updates | Medium | DONE | all | This file, `checklist.md`, ADRs. |

## Definition of Done

- `pytest` full suite passes, `ruff check .` clean, `ty check --python .venv kestrel_e88` clean.
- No known unaddressed review findings except explicitly waived WS authentication.
- README, `.env.example`, plan docs, ADRs, and CodeGraph index (`codegraph sync .`) updated.
- Physical PS4/hardware/S22 items remain explicitly documented as unverified.

## Completion log (2026-12-29)

All P1–P4 items are `DONE`. Final verification: `pytest -q` → 180 passed;
`ruff check .` → clean; `ty check --python .venv kestrel_e88` → clean;
`git diff --check` → clean. See [`checklist.md`](checklist.md) for the
per-item evidence and the list of host-limited items (WebSocket auth waived,
physical PS4 confirmation, real-drone flight, S22 latency, live benchmark
re-run).

## Phase 6 — Protocol research (original-app audit, 2026-12-30)

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P6-01 | Reverse the stock WiFi_CAM 6.2.2 app (Java + `libCamera.so`) and audit our E88 protocol against it | High | DONE | — | [`docs/research/e88-protocol-app-audit.md`](../research/e88-protocol-app-audit.md): 8-byte frame, flags 0x01/02/04/10/80, checksum, 25 Hz — all byte-accurate matches; gaps are additive features (0x08 flip, trims ±15, `Bw` stop on disconnect, `Bx` image rotate, `AA…55` idle packet) and benign divergences (continuous `Bv`, `0x66` idle). |
| P6-02 | Follow-up candidates needing hardware: send `Bw` on shutdown, `0x08` flip plugin (consent-gated), yaw/roll/pitch trim, camera-type probe logging, `AA…55` idle, align STOP_TICKS to 20 | Medium | PARTIAL | P6-01, hardware | Software implemented in Phase 7 (P7-01..P7-05); on-drone verification of the wire behaviours remains outstanding (see `checklist.md`). |

## Phase 7 — Original-app protocol features (2026-12-30)

Implements the P6-01 research findings. Fidelity-first: only behaviours the
stock app exercises on our cameraType-1 variant; hardware-unverified changes
are gated behind settings with safe defaults.

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P7-01 | Flip stunt: flag `0x08` (FLIP_TICKS=50 ≈ 2 s stock hold), `flip` model flag + controller command, gated by `FLIP_ENABLED` (default off), exposed via WS/API/UI/capabilities when enabled | Medium | DONE | P6-01 | Controller tests: gating (disabled/disarmed/other-pilot), pulse byte golden; e2e flag visible. |
| P7-02 | Per-axis trims: `trim_yaw/roll/pitch` (±15 raw, stock `MAX_FINETUNE_VALUE`) in InputConfig, applied to model axis bytes; UI sliders; reset/export/import cover them | Medium | DONE | P6-01 | InputConfig validation tests, model trim application test, config→model wiring test. |
| P7-03 | Stock idle packet: disarmed controller sends `AA 80 80 00 80 00 80 55` at ~750 ms cadence (stock RESUME behaviour) instead of 25 Hz `0x66`; `RC_IDLE_SNAP` setting (default on) | High | DONE | P6-01 | Adapter golden test for the snap bytes; controller cadence test (disarmed ≈1.3 pkt/s, armed 25 Hz). |
| P7-04 | Video-link commands: camera-type probe after `Bv` (`55 00 0X 00 00 00 0X 99` → camera_type 1/2, diagnostics + `/video/health` + `/status`), `Bw` stop sent on adapter stop (stock disconnect behaviour), `Bx` rotate + `By` switch senders; `POST /video/camera/rotate`, `POST /video/camera/switch` (409 when unsupported) | High | DONE | P6-01 | Fake-socket tests: probe reply parsed, `Bw` observed on stop; e2e fake drone sees `Bv`…`Bw`. |
| P7-05 | `STOP_TICKS` 50 → 20 (stock clears the stop pulse after ~21 frames) | Low | DONE | P6-01 | Protocol pulse-length test. |
| P7-06 | Docs + config surface: `.env.example` (`RC_IDLE_SNAP`, `FLIP_ENABLED`), README protocol section update, research doc implementation notes | Medium | DONE | all | Parity test passes; README matches behaviour. |

## Completion log (2026-12-30) — Phase 5

All P5 items are `DONE`. Final verification: `pytest -q` → **240 passed**;
`ruff check kestrel_e88 tests` → clean; `ty check --python .venv kestrel_e88`
→ clean. New suites: `test_console_state.py`, `test_control_contract.py`
(protocol byte goldens + ownership policy), `test_fake_drone_e2e.py`
(full-flight scenario over real UDP sockets). Hardware-limited items
unchanged: physical PS4 confirmation, real E88 flight, S22 latency, live
benchmark re-run (see `checklist.md`).

## Completion log (2026-12-30) — Phase 7

All P7 items are `DONE` at software/test level. Final verification:
`pytest -q` → **257 passed**; `ruff check kestrel_e88 tests` → clean;
`ty check --python .venv kestrel_e88` → clean; `git diff --check` → clean.
New suite `tests/test_protocol_discoveries.py` covers the `0x08` flip pulse
(blocked unless `FLIP_ENABLED`, armed and owner), 20-tick stop pulse, idle-snap
bytes + scaled cadence + pulse drain, camera-type probe parsing (including
first-frame passthrough when no probe replies), `Bw`/`Bx`/`By` senders and
model trim clamping; `test_fake_drone_e2e.py` now answers the probe with the
stock MJPEG reply, exposes `camera_type` and observes `Bw` on shutdown.
Hardware-unverified wire behaviours: `Bw` effect on the real stream, `0x08`
flip flight behaviour, `AA…55` idle acceptance, probe timing, `Bx` image
orientation and trim drift correction. See [`checklist.md`](checklist.md).

## Phase 8 — E88 naming cleanup and additional TZH app audit (2026-12-30)

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P8-01 | Rename active E88 implementation/tests/docs away from misleading old-stack/vendor naming (`E88RcModel`, `E88RcProtocolAdapter`, `E88VideoProtocolAdapter`, `e88_rc.py`, `e88_video.py`, log tags) and scan the repo for stale names | Medium | DONE | — | No source/docs use old-stack naming; only the factual vendor package `com.cooingdv.rcfpv` remains in research notes; README/config/docs updated; full suite/lint/type/diff checks clean. |
| P8-02 | Reverse-engineer TH+FPV 4.6.1 and HK-8K_WiFi 4.5.3 for E88 protocol relevance; adopt only applicable changes | Medium | DONE | P6-01 | Research doc §5 documents packages, native/Java comparisons and verdicts: TH+FPV is the same WiFi_CAM family with older wiring and no new E88 commands; HK-8K is a sibling product with divergent stick mappings plus `right_hand_traffic` bit `0x20` that is not applicable; no E88 protocol code changes required. |

## Completion log (2026-12-30) — Phase 8

All P8 items are `DONE`. Full verification after the rename:
`pytest -q` → **257 passed**; `ruff check kestrel_e88 tests` → clean;
`ty check --python .venv kestrel_e88` → clean; `git diff --check` → clean.
Additional app findings are recorded in
[`docs/research/e88-protocol-app-audit.md`](../research/e88-protocol-app-audit.md) §5.
Hardware-limited items are unchanged (see [`checklist.md`](checklist.md)).

## Phase 9 — Native + Java deep pass, verification prep (2026-12-30)

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P9-01 | Full native analysis of `wificam_libCamera.so` protocol region (JNI table, socket threads, cmd RX, video pipeline, `iYuan*`, notify bridge) | High | DONE | P6-01 | §2 of `docs/research/e88-protocol-app-audit.md` updated; 130 functions decompiled to `APKDecompile/analysis/wificam_decompiled_core/`; helpers `scripts/jni_table.py`, `scripts/show_decomp.py` saved. Discovery: inbound 8090 status frames (`(b5==b6) != (b4^b3^b2)`, dedupe b1, state b2 → app snap/record). |
| P9-02 | Java deep pass: `BaseCmd`, `PlayActivity`, `WiFiPresenter`, `WiFiModelImpl`, `Rudder`, `Camera`, `DataHandler` vs Kestrel E88 | High | DONE | P9-01 | §3 updated: stock throttle `0x66/0x99` sanitisation confirmed at UI layer (our `_sanitize` parity), `0xA1→0xA3` + speed deadband documented as gated non-adoptions (§4 item 8); no further E88 wire gaps. |
| P9-03 | P0 hardware-verification prep (no drone on this host) | High | DONE | P9-01 | `APKDecompile/scripts/e88_wire_harness.py` saved (passive by default; `--send`/`--flight` gates; stages mirror checklist Phase 7 incl. 8090 status listener). Prior pcaps classified as a different variant via `scripts/inspect_pcap.py` + `analysis/pcap-variant-report.md` (§7) — not a wire reference. |
| P9-04 | P2 asset inspection (gesture/speech) | Medium | DONE | — | `hand.bin`/`hand.param` = OpenCV storage XML (gesture model); `command.dic` = pocketsphinx keywords; both app-side only, documented in audit §3/§10. |
| P9-05 | P3 housekeeping: 6.1.8↔6.2.2 diff, docs/TODO/checklist/memory refresh | Medium | DONE | P9-01 | `BaseCmd.java` 6.1.8 vs 6.2.2: zero normalised line differences (protocol unchanged); audit §10 added; checklist/memory updated; suite re-run clean. |

## Completion log (2026-12-30) — Phase 9

All P9 items are `DONE` at research/documentation level (no product code
changes required — the deep pass confirmed existing implementation parity and
added documentation + verification tooling only). The one protocol-model
correction (8090 inbound status frames) is receive-side observability,
documented as §4 item 7 and implemented in the verification harness, not in
the product stack. Hardware-unverified behaviours remain as listed in
[`checklist.md`](checklist.md) Phase 7/9.

## Phase 10 — Audit fixes + cockpit UI polish (2026-12-31)

Independent audit of the full stack plus a real-drone wire check (passive
watch → `Bv` stream → idle snap → `Bx` rotate/photo → `Bw` stop; flight stages
skipped) surfaced real backend bugs and frontend wiring gaps. All items below
are implemented, verified, committed and pushed to `origin/main` (`10ce52d`,
`811af7d`).

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P10-01 | Protocol/model fixes: apply yaw/roll/pitch trims at packet encoding only (no per-tick feedback accumulation); make one-shot model flags count as pending work so a command issued while disarmed is not delayed by idle snap; sync protocol armed state on land/E-stop; accept `flip` as a WS command | High | DONE | — | `tests/test_protocol_discoveries.py` (trim/latched accumulation, one-shot pulse, disarmed gating); full suite. |
| P10-02 | Web/security fixes: validate Host/Origin/Sec-Fetch-Site on WebSocket handshakes pre-accept (`websocket.close` 1008); roll back live profile when persisting input config fails; read full 65535-byte camera-probe datagram and only store `probe_reply` for genuine replies | High | DONE | — | `tests/test_ws_and_api.py` (origin/host/`/ws/ui` guards), `tests/test_input_config.py` (save-failure rollback), `tests/test_protocol_discoveries.py` (probe datagram). |
| P10-03 | Cockpit frontend polish: delegated touch-pad pointer handling (pads mount after script load; 62% knob travel); drawer state survives server class updates; on-stage REC/plugin/Input-offline chips; semantic ARMED/DISARMED and link-warn pills; `/ws/ui` close clears stale intent and reconnects; status grid with wrapped side groups (no readout/pill overlap at any width); collapsible Input tuning + Diagnostics; shortcut legend; emerald Quasar palette overrides + dark uploader; video scrim; shortcut/focus-visible/a11y labels | Medium | DONE | — | `tests/test_ui.py`; browser verification `scratch/verify_polish.js` (29/29), `scratch/layout_pills.js` (13 widths × calm/all-chips), `scratch/kestrel_ui_check.js` (24/24), `scratch/audit_current.js` snapshots. |
| P10-04 | Docs + verification script maintenance: README UI/touch sections, TODO Phase 10, scratch scripts aligned with current filename format (`_mmm` ms) and `object-fit: contain` raw feed | Low | DONE | P10-03 | README/TODO updated; scripts re-run clean against the isolated server. |
| P10-05 | Glassmorphism pass + axis dock redesign: shared glass tokens (`--glass-*`, `--key-*`) applied to all chrome surfaces, Quasar toasts/menus/uploader button, opaque `@supports not (backdrop-filter)` fallback; unified `.axis-pair` instrument dock with emerald/sky HUD pads, fading crosshair, centre reticle, four chevrons and magnitude-scaled glowing puck at 32% travel; `PerformanceMonitor` FPS measured over the current contiguous burst so idle gaps between enhanced viewers do not dilute `processing_fps` | Medium | DONE | P10-03 | `tests/test_ui.py` (new axis markup + 32% travel), `tests/test_enhance.py` (idle-gap FPS regression); browser verification `scratch/verify_polish.js` (32/32, includes glass blur + pad markup checks), `scratch/kestrel_ui_check.js` (24/24), `scratch/layout_pills.js` (13 widths), `scratch/shot_glass*.js` visual review. |

## Completion log (2026-12-31) — Phase 10

`pytest -q` → **268 passed**; `ruff check kestrel_e88 tests` → clean;
`ty check kestrel_e88` → clean; `git diff --check` → clean.
Browser checks against the isolated server (fake drone on `:18080`, web on
`:8001`): `verify_polish.js` **32/32**, `kestrel_ui_check.js` **24/24**
(requires an armed controller for the quadrant test), `layout_pills.js`
clean at 13 widths. No protocol changes; `APKDecompile/scripts/e88_wire_harness.py`
flight stages remain skipped.

### Deliberately not done

- Restyling/removing the full-bleed cockpit layout the owner likes (this
  phase is polish only).
- External CDN fonts/assets — the drone AP is offline; the console stays
  self-hosted.

## Phase 11 — R1 arming + gentler joystick response (2026-12-31)

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P11-01 | Bind PS4 R1 to arm through the safety preflight (`ConsoleInput` arm hook → `AppState.arm`), allow gamepad connect/buttons while disarmed so R1 works before first arm, keep headless unbound on the pad; no lease grab or axis push in the arming snapshot | High | DONE | — | `tests/test_input.py` (R1→arm edge, no headless binding), `tests/test_console_state.py` (R1 arms disarmed via hook, preflight failure notice, quiet no-op when armed, direct arm command), `tests/test_ui.py` wiring markers. |
| P11-02 | Make gamepad/touch/`/ws` absolute sticks gentler: dedicated `ControlProfile.stick_expo` + `stick_scale` separate from keyboard `expo_factor`, shaped pilot `DirectStrategy`, unshaped plugin mapping, persisted `InputConfig.stick_sensitivity` (0.3–1.0) + Input tuning slider | High | DONE | — | `tests/test_control.py` (profile ordering, precise half-stick < 0.21 authority, sensitivity scaling, throttle full range), `tests/test_control_contract.py` (updated wire goldens), `tests/test_input_config.py` / `tests/test_ws_and_api.py` (validation, persistence, live apply), `tests/test_fake_drone_e2e.py` (precise yaw byte 210). |
| P11-03 | Docs: README controller/profile/tuning/API/safety updates, Termux phone guide, ADR 0006, TODO Phase 11; Phase 10 git status correction | Low | DONE | P11-01, P11-02 | README/TODO/ADR updated; docs match implementation. |

## Completion log (2026-12-31) — Phase 11

`pytest -q` → **281 passed** (63.4 s); `ruff check kestrel_e88 tests` → clean;
`ty check --python .venv kestrel_e88` → clean; `git diff --check` → clean.
No protocol changes and no drone flight performed. Hardware verification of
R1 on a physical PS4 pad and subjective stick feel remain for the pilot.

## Phase 12 — Indoor detune of all stick profiles (2027-01-01)

| ID | Task | Priority | Status | Depends on | Acceptance / verification |
|----|------|----------|--------|------------|---------------------------|
| P12-01 | Further reduce absolute-stick authority in every profile for indoor flying: Precise `stick_expo/scale` 0.90/0.45, Normal 0.65/0.65, Aggressive 0.35/0.85; keyboard ramps, plugins and throttle full range unchanged; update wire goldens, README, ADR 0007 | High | DONE | P11-02 | `tests/test_control.py` (profile ordering, Precise quarter/half/full authority 3%/12%/45%, Normal 65%, Aggressive 85%), `tests/test_control_contract.py` (precise half throttle 173.646 / byte 162), `tests/test_fake_drone_e2e.py` (precise full yaw byte ~185). |

## Completion log (2027-01-01) — Phase 12

`pytest -q` → **281 passed** (64.5 s); `ruff check kestrel_e88 tests` → clean;
`ty check --python .venv kestrel_e88` → clean; `git diff --check` → clean.
No UI or protocol changes; live server restarted with the new presets.
Subjective indoor stick feel remains for the pilot.
