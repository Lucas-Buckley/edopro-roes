"""Runtime-agnostic HTTP client and transport hook for desktop and Pyodide web builds."""

from __future__ import annotations

import io
import json
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.message import Message
from typing import Any, Protocol


def is_web_runtime() -> bool:
    """Return True when executing inside the browser Pyodide/WASM web runtime."""
    return os.environ.get("STUDIO_RUNTIME") == "web"


@dataclass
class HttpResponse:
    """Normalized HTTP response returned by an HttpTransport."""

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    @property
    def text(self) -> str:
        """Decode body bytes as UTF-8, replacing invalid byte sequences."""
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parse body bytes as UTF-8 JSON."""
        return json.loads(self.body.decode("utf-8"))


class HttpTransport(Protocol):
    """Callable transport protocol for executing outbound HTTP requests."""

    def __call__(
        self,
        url: str,
        method: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float,
    ) -> HttpResponse: ...


def _coerce_headers(raw_headers: Any) -> dict[str, str]:
    if not raw_headers:
        return {}
    if isinstance(raw_headers, dict):
        return {str(k): str(v) for k, v in raw_headers.items()}
    if hasattr(raw_headers, "items"):
        return {str(k): str(v) for k, v in raw_headers.items()}
    return {}


def _default_urllib_transport(
    url: str,
    method: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
) -> HttpResponse:
    req = urllib.request.Request(
        url,
        data=body,
        headers=dict(headers),
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None)
            if status is None and callable(getattr(resp, "getcode", None)):
                status = resp.getcode()
            resp_headers = _coerce_headers(getattr(resp, "headers", None))
            raw = resp.read()
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            return HttpResponse(
                status=int(status or 200),
                headers=resp_headers,
                body=bytes(raw),
            )
    except urllib.error.HTTPError as exc:
        try:
            raw_err = exc.read() if hasattr(exc, "read") else b""
            if isinstance(raw_err, str):
                raw_err = raw_err.encode("utf-8")
            return HttpResponse(
                status=int(getattr(exc, "code", 500)),
                headers=_coerce_headers(getattr(exc, "headers", None)),
                body=bytes(raw_err),
            )
        finally:
            if hasattr(exc, "close"):
                exc.close()


_TRANSPORT_LOCK = threading.RLock()
_CUSTOM_TRANSPORT: HttpTransport | None = None


def set_http_transport(transport: HttpTransport | None) -> None:
    """Install a custom process-wide HTTP transport (or None to restore default urllib)."""
    global _CUSTOM_TRANSPORT
    with _TRANSPORT_LOCK:
        _CUSTOM_TRANSPORT = transport


def get_http_transport() -> HttpTransport:
    """Return the active HTTP transport (defaults to stdlib urllib)."""
    with _TRANSPORT_LOCK:
        return _CUSTOM_TRANSPORT if _CUSTOM_TRANSPORT is not None else _default_urllib_transport


def _build_http_error(url: str, resp: HttpResponse) -> urllib.error.HTTPError:
    hdrs = Message()
    for k, v in resp.headers.items():
        hdrs[str(k)] = str(v)
    preview = resp.text.strip()
    if len(preview) > 240:
        preview = preview[:240] + "..."
    msg = f"HTTP {resp.status}" + (f": {preview}" if preview else "")
    return urllib.error.HTTPError(
        url,
        int(resp.status),
        msg,
        hdrs,
        io.BytesIO(resp.body),
    )


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | str | None = None,
    timeout: float = 20.0,
    raise_for_status: bool = False,
) -> HttpResponse:
    """Execute an HTTP request through the active HttpTransport."""
    norm_headers = {str(k): str(v) for k, v in (headers or {}).items()}
    norm_body: bytes | None
    if body is None:
        norm_body = None
    elif isinstance(body, str):
        norm_body = body.encode("utf-8")
    else:
        norm_body = bytes(body)

    transport = get_http_transport()
    try:
        resp = transport(url, method.upper(), norm_headers, norm_body, float(timeout))
    except urllib.error.HTTPError as exc:
        raw_err = exc.read() if hasattr(exc, "read") else b""
        if isinstance(raw_err, str):
            raw_err = raw_err.encode("utf-8")
        resp = HttpResponse(
            status=int(getattr(exc, "code", 500)),
            headers=_coerce_headers(getattr(exc, "headers", None)),
            body=bytes(raw_err),
        )

    if raise_for_status and resp.status >= 400:
        raise _build_http_error(url, resp)
    return resp


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> bytes:
    """Fetch raw bytes via HTTP GET, raising urllib.error.HTTPError when status >= 400."""
    resp = http_request(
        url,
        method="GET",
        headers=headers,
        timeout=timeout,
        raise_for_status=True,
    )
    return resp.body


def http_get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> str:
    """Fetch UTF-8 text via HTTP GET, raising urllib.error.HTTPError when status >= 400."""
    resp = http_request(
        url,
        method="GET",
        headers=headers,
        timeout=timeout,
        raise_for_status=True,
    )
    return resp.text


def http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> Any:
    """Fetch and parse JSON via HTTP GET, raising urllib.error.HTTPError when status >= 400."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    resp = http_request(
        url,
        method="GET",
        headers=req_headers,
        timeout=timeout,
        raise_for_status=True,
    )
    return resp.json()


def http_post_json(
    url: str,
    payload: Any = None,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> Any:
    """Send a JSON HTTP POST request and decode the JSON response body."""
    req_headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    encoded = json.dumps(payload).encode("utf-8") if payload is not None else None
    resp = http_request(
        url,
        method="POST",
        headers=req_headers,
        body=encoded,
        timeout=timeout,
        raise_for_status=True,
    )
    if not resp.body:
        return {}
    return resp.json()
