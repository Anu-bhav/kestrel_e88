"""HTTP/WebSocket host validation and same-origin/CSRF protection.

WebSocket authentication is intentionally out of scope (waived by the owner);
this module protects the HTTP surface that mutates drone/capture state and
validates Host/Origin on WebSocket handshakes so cross-origin browser pages
cannot open the control sockets.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Only frame-ancestors is set so NiceGUI's own inline scripts/styles are
    # unaffected while clickjacking from other origins is blocked.
    "Content-Security-Policy": "frame-ancestors 'none'",
}


def normalize_host(value: str | None) -> str:
    """Return a lowercase hostname without port or IPv6 brackets."""
    if not value:
        return ""
    host = value.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end != -1:
            return host[1:end]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def host_is_allowed(
    host_header: str | None,
    allowed_hosts: Sequence[str] = (),
    extra_hosts: Sequence[str] = (),
) -> bool:
    """Validate a Host header against localhost, IP literals and allowlists."""
    host = normalize_host(host_header)
    if not host:
        return False
    if host in _LOOPBACK_HOSTS or _is_ip_literal(host):
        return True
    configured = {normalize_host(item) for item in (*allowed_hosts, *extra_hosts)}
    return host in configured


def _split_host_port(host_header: str, scheme: str) -> tuple[str, int]:
    raw = host_header.strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            host = raw[1:end]
            rest = raw[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                return host, int(rest[1:])
            return host, _DEFAULT_PORTS.get(scheme, 80)
    if raw.count(":") == 1:
        host, port = raw.split(":", 1)
        if port.isdigit():
            return host, int(port)
    return raw, _DEFAULT_PORTS.get(scheme, 80)


def origin_allowed(
    origin: str | None,
    host_header: str | None,
    *,
    sec_fetch_site: str | None = None,
    request_scheme: str = "http",
) -> bool:
    """Return True when an unsafe request is same-origin or non-browser.

    Both the host/port and the request scheme must match, so an HTTPS page
    cannot drive an HTTP-bound control server (and vice versa).
    """
    site = (sec_fetch_site or "").strip().lower()
    if origin is None:
        # Modern browsers send Sec-Fetch-Site even when Origin is absent.
        return not (site and site not in {"same-origin", "none"})
    if origin.strip().lower() == "null":
        return False
    parsed = urlsplit(origin.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    scheme = (request_scheme or "http").strip().lower()
    if scheme not in {"http", "https"} or parsed.scheme != scheme:
        return False
    if not host_header:
        return False
    origin_host, origin_port = _split_host_port(parsed.netloc, scheme)
    request_host, request_port = _split_host_port(host_header, scheme)
    return origin_host == request_host and origin_port == request_port


class SecurityMiddleware:
    """Pure ASGI middleware enforcing Host/same-origin rules on HTTP and WS."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings_getter: Callable[[], Any] | None = None,
    ) -> None:
        self.app = app
        self._settings_getter = settings_getter

    def _allowed_hosts(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        settings = self._settings_getter() if self._settings_getter is not None else None
        if settings is None:
            return (), ()
        extra: list[str] = []
        web_host = str(getattr(settings, "web_host", "") or "")
        normalized = normalize_host(web_host)
        if normalized and normalized not in {"0.0.0.0", "::", "*"}:
            extra.append(normalized)
        return tuple(getattr(settings, "allowed_hosts", ()) or ()), tuple(extra)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        is_websocket = scope_type == "websocket"

        async def reject_websocket() -> None:
            # Closing before accept makes the server refuse the handshake.
            await send({"type": "websocket.close", "code": 1008})

        async def send_with_headers(message: Any) -> None:
            if message.get("type") == "http.response.start":
                existing = list(message.get("headers", []))
                present = {key.lower() for key, _value in existing}
                for name, value in SECURITY_HEADERS.items():
                    raw_name = name.lower().encode("latin-1")
                    if raw_name not in present:
                        existing.append((raw_name, value.encode("latin-1")))
                message = {**message, "headers": existing}
            await send(message)

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        allowed, extra = self._allowed_hosts()
        host_header = headers.get("host")
        if not host_is_allowed(host_header, allowed, extra):
            if is_websocket:
                await reject_websocket()
                return
            response = JSONResponse(
                {"detail": "Invalid Host header"}, status_code=400
            )
            await response(scope, receive, send_with_headers)
            return

        scheme = str(scope.get("scheme", "http")).lower()
        request_scheme = {"ws": "http", "wss": "https"}.get(scheme, scheme)
        method = "" if is_websocket else str(scope.get("method", "GET")).upper()
        if (is_websocket or method in UNSAFE_METHODS) and not origin_allowed(
            headers.get("origin"),
            host_header,
            sec_fetch_site=headers.get("sec-fetch-site"),
            request_scheme=request_scheme,
        ):
            if is_websocket:
                await reject_websocket()
                return
            response = JSONResponse(
                {"detail": "Cross-origin request rejected"}, status_code=403
            )
            await response(scope, receive, send_with_headers)
            return

        if is_websocket:
            await self.app(scope, receive, send)
        else:
            await self.app(scope, receive, send_with_headers)
