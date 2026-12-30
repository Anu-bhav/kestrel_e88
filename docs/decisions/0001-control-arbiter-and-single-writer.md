# ADR 0001 — Single-writer FlightController with source leases and plugin lockout

- Status: Accepted (2026-12-29)

## Context

UI pages, WebSocket clients and plugin threads mutated `FlightController`/`BaseRCModel`
directly without a lock. E-Stop/Land did not stop plugins, plugin threads re-wrote axes at
30 Hz, any WS disconnect reset global controls, and hidden UI tabs reset controls every poll.
`set_axes_from` was documented as atomic but assigned four fields separately.

## Decision

- `FlightController` owns a re-entrant lock protecting model, mode, armed flag, axes, flags,
  owner source and lease timestamp. External calls (`set_axes_from`, `command`, `set_mode`,
  `arm`, `disarm`, `begin_plugin`, `end_plugin`, `release_source`, `reset_controls`) are
  atomic under this lock. The control loop performs failsafe check, model update and packet
  build under the same lock and sends UDP outside it.
- One owner source at a time (`ui:<client_id>`, `ws:<client_id>`, `plugin:<name>`). Leases
  expire using existing frontend/source timeouts. `release_source(source)` only neutralises
  when that source owns control; `reset_controls()` remains for internal failsafe/tests.
- Plugin writes are accepted only while `plugins_allowed` is true and the plugin owns the
  lease. Any manual input or command revokes plugin permission and restores the previous
  model strategy under the lock, then invokes the plugin-stop callback outside the lock to
  avoid lock-order deadlocks with plugin threads.
- `PluginManager` enforces a single active plugin, passes settings from `Settings`, and
  cleans up completed plugins via a completion callback. Frames are delivered only to the
  active plugin through a fresh queue (latest-only behaviour).

## Consequences

- Manual E-Stop/Land can never be overwritten by a plugin even if stop is delayed.
- Multiple clients no longer fight; disconnecting one client only releases its own lease.
- Controller unit tests must acquire a source/arm explicitly where behavior is gated.
- Stop callbacks run outside the controller lock; plugin `_on_stop` paths are idempotent.
