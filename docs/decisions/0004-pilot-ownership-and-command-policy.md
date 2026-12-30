# ADR 0004 — Pilot ownership, command policy and `/ws/ui` connection binding

- Status: Accepted (2026-12-30)

## Context

Multiple surfaces can write to the single-writer controller: browser tabs
(`ui:<client_id>`), external WebSocket clients (`ws:<id>`), the HTTP API
(`api`) and autopilot plugins (`plugin:<name>`). The original arbiter already
serialised stick input per lease, but one-shot commands and profile changes
were global: a second client could `takeoff`, `calibrate`, flip headless mode
or swap the flight profile while someone else was flying. Conversely, a
running plugin owning the lease could *block* the pilot's own safety
commands. `/ws/ui` also accepted any `client_id` in every snapshot, so a
second connection (or a spoofed snapshot) could silently hijack another
tab's input identity, and disconnect handling could not tell which connection
really owned a lease.

## Decision

**Ownership visibility (controller as source of truth).**
`FlightController.ownership()` exposes `{owner, owner_active, owner_is_plugin,
armed, mode, last_control_source, plugins_allowed}`; `GET /control/owner`
returns it and the console renders a plain-text ownership line with
**Take control** / **Release control** buttons (`POST /control/take`,
`POST /control/release`).

**Command policy in `FlightController.try_command` (structured
`ControlResult`).**

- *Flight-affecting commands* (`takeoff`, `calibrate`, `toggle_headless`) and
  profile changes (`set_profile`) are rejected with `owned_by_other` while
  **another** source actively owns the lease (fresh `last_axes_ts` within the
  source's timeout). The active pilot itself is never blocked, and re-applying
  the already-current profile is a no-op that needs no ownership.
- *Safety commands* (`land`, `estop`, alias `emergency_stop`) are global —
  any source can always stop the drone.
- *Passive sources* (`failsafe`, `init`, `mode-switch`, `armed`, `released`,
  `disarmed`, `plugin-stop`) and expired leases never block anything.
- *Plugins are not pilots*: manual commands and real stick input **cancel**
  the plugin (plugin-stop callback + `plugin_cancelled` event) instead of
  being rejected; a neutral latched poll is not pilot activity and does not
  cancel.
- **Explicit takeover**: `claim_control(source)` is the deliberate override —
  it refuses invalid/passive/plugin-prefixed sources and disarmed state,
  cancels any running plugin, centres the sticks, restores the mode strategy
  and hands the lease to the caller. Implicit stick takeovers remain rejected
  while another pilot is active. `release_control` is the structured
  counterpart of `release_source` and only succeeds for the owner.

**`/ws/ui` connection binding.**
`UiInputRegistry.claim(client_id, connection_id)` binds each id to exactly one
WebSocket connection: the first valid snapshot claims it, later snapshots must
keep it (mismatches are warning-logged and dropped), a second connection
cannot claim or evict a live id, and `release`/`owns` only act for the owning
connection. Disconnect releases the registry entry and the controller lease
only when the disconnecting connection actually owns the id. Repeated
malformed-message logs on both WebSocket routes are aggregated by a
`_ThrottledLog` (first occurrence logs immediately, then a per-interval
summary with a suppressed count) while error replies to the client are
preserved for every message.

## Consequences

- A second browser/tab can watch and even arm, but cannot command the drone
  while someone else flies; safety always remains one keypress away.
- Plugins become cooperative: the pilot regains control with any real input,
  and `Take control` recovers from a wedged plugin without a restart.
- `runtime.update_input_config`/`reset_input_config` apply profile changes
  through the same policy (409 on rejection) and validate before persisting,
  so tuning saves never desync the model.
- Ownership is trust-based (no authentication, per ADR 0003): a hostile
  client can still call `POST /control/take`. That is an accepted residual
  risk of the waived WS auth on a trusted network.
