# ADR 0003 — HTTP host/CSRF middleware and API-only app mode

- Status: Accepted (2026-12-29)

## Context

The console has no login by design (single operator on a trusted network) and
WebSocket authentication was explicitly waived by the owner. Without any HTTP
checks, a malicious page in the same browser could POST to `127.0.0.1:8000`
(cross-origin/CSRF) or reach a rebinding hostname, and non-loopback binds gave
no warning. Separately, NiceGUI 4.x owns a process-wide singleton application:
once a UI-enabled app has started serving, a second `create_app()` with
`ui.run_with(app)` raises `RuntimeError: Cannot add middleware after an
application has started`. Tests therefore could not create isolated apps.

## Decision

- `kestrel_e88/web/security.py::SecurityMiddleware` is a pure ASGI middleware
  applied to every HTTP app:
  - **Host allowlist** — `localhost`, loopback names, IP literals and any
    configured `ALLOWED_HOSTS` (plus a non-wildcard `WEB_HOST`) pass; anything
    else receives `400`. WebSocket scopes are passed through unchanged.
  - **Same-origin/CSRF** — unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`)
    require the `Origin` host and port to match the `Host` header when
    `Origin` is present, or a `Sec-Fetch-Site` of `same-origin`/`none` when it
    is present. Non-browser clients that send neither header (curl, scripts)
    remain allowed; `Origin: null` is rejected. Cross-origin gets `403`.
- `AppState.start()` logs a warning when `WEB_HOST` is not loopback because
  there is no authentication.
- `create_app(settings=None, *, ui_enabled=True)` keeps the production
  signature-compatible default; `ui_enabled=False` builds an API-only app
  (REST + `/ws` + `/ws/ui`) without touching NiceGUI's global app. Tests and
  headless tools that need custom settings use `ui_enabled=False`; the
  module-level `app = create_app()` remains the uvicorn entry point.
- `lifespan` wraps `core.start()`/`yield` in `try/finally` so `core.stop()`
  always releases the control thread, recorder, receiver and diagnostics
  logger, including on startup failures.

## Consequences

- Browser clients on a custom hostname must add it to `ALLOWED_HOSTS`; normal
  `localhost`/IP access works without configuration.
- WebSockets remain unauthenticated and are not subject to the origin check by
  design (explicitly waived).
- Multiple isolated app instances can be tested in one pytest process, at the
  cost of skipping the console page in those tests; the real console is still
  covered by `tests/test_app.py` using the module-level app.
