"""Headless Pyodide/browser runtime wrapper around StudioService and dispatch_service_request."""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from studio.core.http_client import HttpResponse, set_http_transport
from studio.server import StudioService, _exception_to_response, dispatch_service_request


def _coerce_pyodide_value(value: Any) -> Any:
    to_py = getattr(value, "to_py", None)
    if callable(to_py):
        return to_py()
    return value


def _coerce_body_bytes(body: bytes | bytearray | memoryview | str | dict[str, Any] | None) -> bytes:
    value = _coerce_pyodide_value(body)
    if value is None:
        return b""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")
    raise TypeError(f"Unsupported request body type: {type(value).__name__}")


def _coerce_http_response(raw: Any) -> HttpResponse:
    value = _coerce_pyodide_value(raw)
    if isinstance(value, HttpResponse):
        return value

    if isinstance(value, dict):
        status = int(value.get("status", 200))
        raw_headers = value.get("headers") or {}
        headers = {str(k): str(v) for k, v in dict(raw_headers).items()}
        if value.get("body_b64") is not None:
            body = base64.b64decode(str(value["body_b64"]))
        elif value.get("body") is not None:
            raw_body = _coerce_pyodide_value(value["body"])
            if isinstance(raw_body, (bytes, bytearray, memoryview)):
                body = bytes(raw_body)
            elif isinstance(raw_body, str):
                body = raw_body.encode("utf-8")
            else:
                body = bytes(raw_body)
        else:
            body = b""
        return HttpResponse(status=status, headers=headers, body=body)

    if hasattr(value, "status"):
        status = int(getattr(value, "status"))
        raw_headers = getattr(value, "headers", None) or {}
        headers = {str(k): str(v) for k, v in dict(_coerce_pyodide_value(raw_headers)).items()}
        raw_b64 = getattr(value, "body_b64", None)
        if raw_b64 is not None:
            body = base64.b64decode(str(raw_b64))
        else:
            raw_body = _coerce_pyodide_value(getattr(value, "body", b""))
            if raw_body is None:
                body = b""
            elif isinstance(raw_body, (bytes, bytearray, memoryview)):
                body = bytes(raw_body)
            elif isinstance(raw_body, str):
                body = raw_body.encode("utf-8")
            else:
                body = bytes(raw_body)
        return HttpResponse(status=status, headers=headers, body=body)

    raise TypeError(f"Unsupported JS HTTP handler return type: {type(value).__name__}")


class WebStudioRuntime:
    """Socket-free Studio runtime for Pyodide / browser Web Workers."""

    def __init__(
        self,
        profile_dir: str | Path,
        *,
        vendor_dir: str | Path | None = None,
        session_token: str = "",
        server_url: str = "",
    ) -> None:
        os.environ.setdefault("STUDIO_RUNTIME", "web")
        self.service = StudioService(profile=Path(profile_dir), vendor_dir=vendor_dir)
        self.service.profile.mkdir(parents=True, exist_ok=True)
        self.profile_dir: Path = self.service.profile
        self._session_token = str(session_token)
        self._server_url = str(server_url)
        self._js_http_handler: Callable[..., Any] | None = None

    def dispatch_api_request(
        self,
        method: str,
        path: str,
        query_string: str = "",
        body: bytes | str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Dispatch an API call through Studio's shared router and return a JSON-serializable envelope."""
        try:
            body_bytes = _coerce_body_bytes(body)
        except Exception as exc:
            status, content_type, payload = _exception_to_response(exc)
        else:
            status, content_type, payload = dispatch_service_request(
                self.service,
                method,
                path,
                query_string,
                body_bytes,
                session_token=self._session_token,
                server_url=self._server_url,
            )

        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type == "application/json":
            parsed_json = json.loads(payload.decode("utf-8")) if payload.strip() else None
            return {
                "status": int(status),
                "content_type": content_type,
                "is_binary": False,
                "json": parsed_json,
                "body_b64": None,
            }

        return {
            "status": int(status),
            "content_type": content_type,
            "is_binary": True,
            "json": None,
            "body_b64": base64.b64encode(payload).decode("ascii"),
        }

    def set_js_http_handler(self, handler: Callable[..., Any] | None) -> None:
        """Install (or clear with None) a JS/host HTTP transport handler for outbound calls."""
        self._js_http_handler = handler
        if handler is None:
            set_http_transport(None)
            return

        def _transport(
            url: str,
            method: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> HttpResponse:
            raw = handler(url, method, headers, body, timeout)
            return _coerce_http_response(raw)

        set_http_transport(_transport)

    def configure_web_assets(
        self,
        *,
        cards_cdb_path: str | Path | None = None,
        scripts_dir: str | Path | Sequence[str | Path] | None = None,
    ) -> dict[str, Any]:
        """Point official card lookup at browser-staged cards.cdb and script directories."""
        if cards_cdb_path is not None:
            resolved_cdb = str(Path(cards_cdb_path).expanduser().resolve())
            os.environ["EDOPRO_OFFICIAL_CDB"] = resolved_cdb
        if scripts_dir is not None:
            if isinstance(scripts_dir, (str, Path)):
                resolved_scripts = str(Path(scripts_dir).expanduser().resolve())
            else:
                resolved_scripts = os.pathsep.join(
                    str(Path(p).expanduser().resolve()) for p in scripts_dir
                )
            os.environ["EDOPRO_OFFICIAL_SCRIPTS"] = resolved_scripts
        return {
            "ok": True,
            "cards_cdb_path": os.environ.get("EDOPRO_OFFICIAL_CDB", ""),
            "scripts_dir": os.environ.get("EDOPRO_OFFICIAL_SCRIPTS", ""),
        }

    def close(self) -> None:
        self.service.close()


__all__ = ["WebStudioRuntime"]
