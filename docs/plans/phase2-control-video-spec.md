# Phase 2 Spec — Control & Video Reliability

## Control

- `FlightController` uses one re-entrant lock protecting model/mode/axes/flags/owner.
- Source ownership: owner source string + last update timestamp; UI/WS leases expire at
  `frontend_timeout_s`, plugin leases at `source_timeout_s`. `release_source(source)` only
  neutralises when that source owns control. `reset_controls()` remains for failsafe/tests.
- Control loop deadline scheduling (`next_tick += interval`), dt measured from monotonic clock;
  rolling stats: actual Hz, jitter, packets sent, send errors, last packet age.
- Takeoff sets a latched hover throttle that persists until pilot throttle input changes it
  (not overwritten by next poll with 0.0). Gamepad absolute hover remains 0.0.
- Arming is introduced in Phase 4; controller structure must make it easy to gate motion.

## Video & Capture

- `FrameHub` default queue size 1 (latest-only); MJPEG generator uses timeout + stale check so
  new clients during a stall close; headers `Cache-Control: no-store`, `X-Accel-Buffering: no`.
- `VideoPipeline` never blocks the frame pump on recording: `CaptureService.feed()` enqueues.
- `CaptureService` in `kestrel_e88/services/capture.py`: worker-thread AVI writer measuring fps
  from initial frames (1–60 clamp), bounded queue with drop-oldest, unique millisecond names,
  atomic photo writes, capture list/resolve/delete with path traversal protection.
- `/status.video.display` is `"enhanced"` only when an enhanced client is connected and the
  enhancer is active; `enhancer_ready`/`active` remain available. Fallback race cleared.

## Verification

- Unit tests for lease release, hidden tab/WS disconnect ownership, deadline loop metrics,
  takeoff hover persistence, recorder fps and non-blocking feed, photo collisions, stall
  timeout, queue size 1, display semantics.
