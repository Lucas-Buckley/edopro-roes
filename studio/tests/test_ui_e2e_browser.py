"""Real headless-Chrome CDP end-to-end UI tests using pure Python 3.12 stdlib."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

from studio.core.official_cards import find_official_cdb
from studio.core.paths import STUDIO_ROOT
from studio.server import StudioHTTPServer, create_studio_server

_WS_MAGIC = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _find_chrome_binary() -> str | None:
    """Discover a local Chrome or Chromium binary."""
    env_bin = os.environ.get("EDOPRO_TEST_CHROME", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin

    mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if mac_chrome.is_file():
        return str(mac_chrome)

    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


class _WebSocketError(RuntimeError):
    """Raised on RFC 6455 WebSocket protocol or transport failure."""


class _StdlibWebSocket:
    """Minimal RFC 6455 WebSocket client implemented purely with Python stdlib."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlsplit(ws_url)
        if parsed.scheme != "ws":
            raise _WS_MAGIC_ERR(f"Unsupported WebSocket scheme: {parsed.scheme!r}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._send_lock = threading.Lock()
        self._closed = False
        self._buffer = bytearray()

        key_bytes = secrets.token_bytes(16)
        sec_key = base64.b64encode(key_bytes).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1(sec_key.encode("ascii") + _WS_MAGIC).digest()
        ).decode("ascii")

        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)

        raw_headers = bytearray()
        while b"\r\n\r\n" not in raw_headers:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise _WebSocketError("WebSocket closed during HTTP upgrade handshake")
            raw_headers.extend(chunk)
            if len(raw_headers) > 65536:
                raise _WebSocketError("WebSocket handshake response too large")

        header_end = raw_headers.index(b"\r\n\r\n") + 4
        header_block = bytes(raw_headers[:header_end]).decode("latin-1")
        leftover = bytes(raw_headers[header_end:])
        if leftover:
            self._buffer.extend(leftover)

        lines = header_block.split("\r\n")
        status_line = lines[0] if lines else ""
        if " 101 " not in status_line:
            raise _WebSocketError(f"WebSocket upgrade failed: {status_line!r}")

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if headers.get("sec-websocket-accept") != expected_accept:
            raise _WebSocketError("Invalid Sec-WebSocket-Accept in WebSocket handshake")

    def set_timeout(self, timeout: float | None) -> None:
        self._sock.settimeout(timeout)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buffer) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buffer)))
            if not chunk:
                raise _WebSocketError("WebSocket connection closed by peer")
            self._buffer.extend(chunk)
        out = bytes(self._buffer[:n])
        del self._buffer[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask_key = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            if self._closed:
                raise _WebSocketError("WebSocket already closed")
            self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_message(self) -> str | None:
        """Read one complete WebSocket message (handling fragmentation and control frames)."""
        msg_opcode: int | None = None
        fragments: list[bytes] = []

        while True:
            b1, b2 = self._read_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._read_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._read_exact(8))
            mask_key = self._read_exact(4) if masked else b""
            payload = self._read_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                try:
                    self._send_frame(0x8, payload[:2])
                except OSError:
                    pass
                self._closed = True
                return None
            if opcode == 0x9:  # Ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode != 0x0:
                msg_opcode = opcode
            fragments.append(payload)
            if fin:
                full_payload = b"".join(fragments)
                if msg_opcode == 0x1:
                    return full_payload.decode("utf-8")
                return full_payload.decode("utf-8", errors="replace")

    def close(self) -> None:
        if not self._closed:
            try:
                self._send_frame(0x8, b"")
            except OSError:
                pass
            self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass


def _WS_MAGIC_ERR(msg: str) -> _WebSocketError:
    return _WebSocketError(msg)


class _CDPClient:
    """Chrome DevTools Protocol client over stdlib RFC 6455 WebSocket."""

    def __init__(self, ws_url: str) -> None:
        self._ws = _StdlibWebSocket(ws_url, timeout=15.0)
        self._ws.set_timeout(None)
        self._cond = threading.Condition()
        self._next_id = 1
        self._responses: dict[int, dict[str, Any]] = {}
        self._stopped = False

        self.runtime_exceptions: list[dict[str, Any]] = []
        self.console_errors: list[dict[str, Any]] = []
        self.unexpected_api_errors: list[dict[str, Any]] = []
        self.api_history: list[dict[str, Any]] = []
        self.load_events: list[float] = []

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            while not self._stopped:
                raw = self._ws.recv_message()
                if raw is None:
                    break
                msg = json.loads(raw)
                if "id" in msg:
                    with self._cond:
                        self._responses[int(msg["id"])] = msg
                        self._cond.notify_all()
                elif "method" in msg:
                    self._handle_event(msg)
        except Exception:
            pass
        finally:
            with self._cond:
                self._stopped = True
                self._cond.notify_all()

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            text = details.get("text") or "Uncaught exception"
            exc = details.get("exception") or {}
            desc = exc.get("description") or exc.get("value") or text
            self.runtime_exceptions.append({"text": text, "description": desc})
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args = [
                    str(a.get("value") if "value" in a else a.get("description") or a.get("type"))
                    for a in (params.get("args") or [])
                ]
                self.console_errors.append({"source": "console", "args": args})
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            if entry.get("level") == "error":
                url = str(entry.get("url") or "")
                text = str(entry.get("text") or "")
                parsed_url = urllib.parse.urlsplit(url)
                # Ignore benign browser-automatic /favicon.ico 404 or external Google Fonts offline errors.
                if parsed_url.path == "/favicon.ico":
                    return
                if parsed_url.hostname in ("fonts.googleapis.com", "fonts.gstatic.com"):
                    return
                self.console_errors.append(
                    {"source": "log", "level": entry.get("level"), "url": url, "text": text}
                )
        elif method == "Network.requestWillBeSent":
            req = params.get("request") or {}
            url = str(req.get("url") or "")
            parsed_url = urllib.parse.urlsplit(url)
            if parsed_url.path.startswith("/api/"):
                self.api_history.append(
                    {"phase": "req", "method": req.get("method"), "path": parsed_url.path}
                )
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            url = str(resp.get("url") or "")
            status = int(resp.get("status") or 0)
            parsed_url = urllib.parse.urlsplit(url)
            if parsed_url.path.startswith("/api/"):
                self.api_history.append(
                    {"phase": "resp", "status": status, "path": parsed_url.path}
                )
                if status >= 400:
                    self.unexpected_api_errors.append(
                        {
                            "url": url,
                            "path": parsed_url.path,
                            "status": status,
                            "status_text": resp.get("statusText", ""),
                        }
                    )
        elif method == "Page.loadEventFired":
            self.load_events.append(time.monotonic())

    def send_cmd(
        self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 20.0
    ) -> dict[str, Any]:
        with self._cond:
            if self._stopped:
                raise _WebSocketError(f"CDP connection already closed before {method}")
            cmd_id = self._next_id
            self._next_id += 1
        payload = {"id": cmd_id, "method": method, "params": params or {}}
        self._ws.send_text(json.dumps(payload))

        deadline = time.monotonic() + timeout
        with self._cond:
            while cmd_id not in self._responses:
                if self._stopped:
                    raise _WebSocketError(f"CDP connection closed while waiting for {method}")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"CDP command {method} timed out after {timeout}s")
                self._cond.wait(timeout=remaining)
            msg = self._responses.pop(cmd_id)

        if "error" in msg:
            raise RuntimeError(f"CDP {method} error: {msg['error']}")
        return msg.get("result") or {}

    def enable_domains(self) -> None:
        for domain in ("Page", "Runtime", "DOM", "Network", "Log"):
            self.send_cmd(f"{domain}.enable")

    def navigate(self, url: str, *, timeout: float = 20.0) -> None:
        prev_loads = len(self.load_events)
        self.send_cmd("Page.navigate", {"url": url}, timeout=timeout)
        self.wait_until(
            lambda: len(self.load_events) > prev_loads,
            timeout=timeout,
            desc=f"Page load for {url}",
        )

    def reload(self, *, timeout: float = 20.0) -> None:
        prev_loads = len(self.load_events)
        self.send_cmd("Page.reload", {"ignoreCache": False}, timeout=timeout)
        self.wait_until(
            lambda: len(self.load_events) > prev_loads,
            timeout=timeout,
            desc="Page reload",
        )

    def eval_js(self, expression: str, *, await_promise: bool = True) -> Any:
        res = self.send_cmd(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        if "exceptionDetails" in res:
            details = res["exceptionDetails"]
            exc = details.get("exception") or {}
            raise AssertionError(
                f"JS evaluation failed: {exc.get('description') or details.get('text') or details}"
            )
        remote = res.get("result") or {}
        return remote.get("value")

    def wait_until(
        self,
        predicate: Any,
        *,
        timeout: float = 15.0,
        interval: float = 0.08,
        desc: str = "condition",
    ) -> Any:
        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            try:
                val = predicate()
                if val:
                    return val
            except Exception as exc:
                last_err = exc
            time.sleep(interval)
        extra = f" (last error: {last_err})" if last_err else ""
        raise AssertionError(f"Timed out after {timeout:.1f}s waiting for: {desc}{extra}")

    def wait_js(
        self, js_expr: str, *, timeout: float = 15.0, desc: str = "JS predicate"
    ) -> Any:
        return self.wait_until(
            lambda: self.eval_js(js_expr), timeout=timeout, desc=desc
        )

    def _locate_box(self, find_js: str, desc: str) -> dict[str, Any]:
        info = self.eval_js(
            f"""(() => {{
                const el = ({find_js});
                if (!el) return {{ found: false }};
                el.scrollIntoView({{ block: 'center', inline: 'center', behavior: 'instant' }});
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                const cx = rect.left + rect.width / 2;
                const cy = rect.top + rect.height / 2;
                const hit = document.elementFromPoint(cx, cy);
                const clickable = Boolean(
                    hit && (hit === el || el.contains(hit) || hit.contains(el))
                );
                return {{
                    found: true,
                    tag: el.tagName,
                    type: el.type || '',
                    disabled: Boolean(el.disabled),
                    readOnly: Boolean(el.readOnly),
                    width: rect.width,
                    height: rect.height,
                    cx,
                    cy,
                    visible: style.visibility !== 'hidden' && style.display !== 'none' && parseFloat(style.opacity || '1') > 0,
                    clickable,
                    hitTag: hit ? hit.tagName : null,
                    hitClass: hit ? String(hit.className || '') : '',
                    value: 'value' in el ? String(el.value) : '',
                }};
            }})()"""
        )
        if not info or not info.get("found"):
            raise AssertionError(f"Element not found for {desc}: {find_js}")
        if not info.get("visible") or info.get("width", 0) <= 0 or info.get("height", 0) <= 0:
            raise AssertionError(f"Element is not visible for {desc}: {info}")
        if info.get("disabled"):
            raise AssertionError(f"Element is disabled for {desc}: {info}")
        if not info.get("clickable"):
            raise AssertionError(
                f"Element {desc} is intercepted at ({info.get('cx')}, {info.get('cy')}) "
                f"by <{info.get('hitTag')} class='{info.get('hitClass')}'>"
            )
        return info

    def click_at(self, cx: float, cy: float) -> None:
        self.send_cmd(
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", "x": cx, "y": cy, "button": "none"},
        )
        self.send_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mousePressed",
                "x": cx,
                "y": cy,
                "button": "left",
                "clickCount": 1,
            },
        )
        self.send_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseReleased",
                "x": cx,
                "y": cy,
                "button": "left",
                "clickCount": 1,
            },
        )

    def click_element(self, find_js: str, desc: str = "element") -> dict[str, Any]:
        info = self.wait_until(
            lambda: self._locate_box(find_js, desc),
            timeout=12.0,
            desc=f"clickable {desc}",
        )
        self.click_at(float(info["cx"]), float(info["cy"]))
        return info

    def _send_key_code(self, key: str, code: str, vk: int) -> None:
        self.send_cmd(
            "Input.dispatchKeyEvent",
            {
                "type": "keyDown",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
            },
        )
        self.send_cmd(
            "Input.dispatchKeyEvent",
            {
                "type": "keyUp",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
            },
        )

    def _send_char(self, ch: str) -> None:
        if ch == "\n":
            self.send_cmd(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyDown",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "text": "\r",
                },
            )
            self.send_cmd(
                "Input.dispatchKeyEvent",
                {"type": "char", "text": "\r", "unmodifiedText": "\r"},
            )
            self.send_cmd(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )
            return

        self.send_cmd(
            "Input.dispatchKeyEvent",
            {
                "type": "rawKeyDown",
                "key": ch,
                "unmodifiedText": ch,
            },
        )
        self.send_cmd(
            "Input.dispatchKeyEvent",
            {"type": "char", "key": ch, "text": ch, "unmodifiedText": ch},
        )
        self.send_cmd(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "key": ch},
        )

    def type_into(
        self,
        find_js: str,
        text: str,
        *,
        replace: bool = True,
        desc: str = "input",
    ) -> None:
        info = self.click_element(find_js, desc=desc)
        if info.get("readOnly"):
            raise AssertionError(f"Input {desc} is readOnly")

        self.eval_js(
            f"""(() => {{
                const el = ({find_js});
                if (el && document.activeElement !== el) el.focus();
            }})()"""
        )

        if replace:
            cur = str(self.eval_js(f"(({find_js})?.value ?? '')"))
            if cur:
                # Select all via CDP editing command + DOM select(), then overwrite
                # directly when typing non-empty text (avoids React numeric inputs
                # snapping "" -> "0" on intermediate Backspace).
                self.send_cmd(
                    "Input.dispatchKeyEvent",
                    {
                        "type": "rawKeyDown",
                        "key": "a",
                        "code": "KeyA",
                        "windowsVirtualKeyCode": 65,
                        "modifiers": 4,
                        "commands": ["selectAll"],
                    },
                )
                self.send_cmd(
                    "Input.dispatchKeyEvent",
                    {
                        "type": "keyUp",
                        "key": "a",
                        "code": "KeyA",
                        "windowsVirtualKeyCode": 65,
                        "modifiers": 4,
                    },
                )
                self.eval_js(
                    f"""(() => {{
                        const el = ({find_js});
                        try {{ if (el && typeof el.select === 'function') el.select(); }} catch (_) {{}}
                    }})()"""
                )
                if not text:
                    self._send_key_code("Backspace", "Backspace", 8)
                    remaining = str(self.eval_js(f"(({find_js})?.value ?? '')"))
                    if remaining:
                        self._send_key_code("End", "End", 35)
                        for _ in range(len(remaining) + 2):
                            self._send_key_code("Backspace", "Backspace", 8)

        for ch in text:
            self._send_char(ch)

        actual = self.eval_js(f"(({find_js})?.value ?? null)")
        if replace:
            if actual != text:
                raise AssertionError(
                    f"Typed value mismatch in {desc}: expected {text!r}, got {actual!r}"
                )
        elif not str(actual or "").endswith(text):
            raise AssertionError(
                f"Appended value mismatch in {desc}: expected suffix {text!r}, got {actual!r}"
            )

    def dismiss_toasts(self) -> None:
        """Dismiss any visible notification toasts via their real close button."""
        while self.eval_js(
            "Boolean(document.querySelector('.toast-stack button[aria-label=\"Dismiss notification\"]'))"
        ):
            self.click_element(
                "document.querySelector('.toast-stack button[aria-label=\"Dismiss notification\"]')",
                desc="Dismiss notification toast",
            )
            time.sleep(0.05)

    def assert_all_visible_inputs_editable(self, scope_label: str) -> int:
        """Sweep all visible, enabled inputs/textareas in active modal or page via real CDP clicks & keys."""
        candidates = self.eval_js(
            """(() => {
                const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'))
                    .filter(d => {
                        const r = d.getBoundingClientRect();
                        const s = window.getComputedStyle(d);
                        return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
                    });
                const root = dialogs.length > 0 ? dialogs[dialogs.length - 1] : document.body;
                const nodes = Array.from(root.querySelectorAll('input, textarea'));
                const editableTypes = new Set(['', 'text', 'search', 'number', 'password', 'url']);
                const results = [];
                nodes.forEach((el, domIndex) => {
                    if (el.tagName === 'INPUT') {
                        const t = (el.getAttribute('type') || 'text').toLowerCase();
                        if (!editableTypes.has(t)) return;
                    }
                    if (el.disabled || el.readOnly) return;
                    const s = window.getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) return;
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return;
                    el.setAttribute('data-e2e-sweep-idx', String(results.length));
                    results.push({
                        idx: results.length,
                        tag: el.tagName,
                        type: (el.getAttribute('type') || (el.tagName === 'TEXTAREA' ? 'textarea' : 'text')).toLowerCase(),
                        id: el.id || '',
                        placeholder: el.getAttribute('placeholder') || '',
                        ariaLabel: el.getAttribute('aria-label') || '',
                        value: el.value || '',
                    });
                });
                return results;
            })()"""
        )

        if not candidates:
            raise AssertionError(f"No visible editable inputs found in {scope_label}")

        try:
            for item in candidates:
                idx = item["idx"]
                find_js = f"document.querySelector('[data-e2e-sweep-idx=\"{idx}\"]')"
                label = (
                    item["ariaLabel"]
                    or item["id"]
                    or item["placeholder"]
                    or f"{item['tag']}[{idx}]"
                )

                box = self._locate_box(find_js, f"{scope_label} input ({label})")
                self.click_at(float(box["cx"]), float(box["cy"]))
                orig = str(self.eval_js(f"{find_js}.value"))

                # Ensure caret is at the end so Backspace cleanly reverts the probe char.
                self.eval_js(
                    f"""(() => {{
                        const el = {find_js};
                        if (document.activeElement !== el) el.focus();
                        try {{
                            if (typeof el.setSelectionRange === 'function') {{
                                const n = el.value.length;
                                el.setSelectionRange(n, n);
                            }}
                        }} catch (_) {{}}
                    }})()"""
                )

                probe = "7" if item["type"] == "number" else "q"
                self._send_char(probe)
                after_type = str(self.eval_js(f"{find_js}.value"))
                if after_type == orig:
                    raise AssertionError(
                        f"Input {label!r} in {scope_label} did not accept typed character {probe!r} (stayed {orig!r})"
                    )

                self._send_key_code("Backspace", "Backspace", 8)
                after_bs = str(self.eval_js(f"{find_js}.value"))
                if after_bs != orig:
                    raise AssertionError(
                        f"Input {label!r} in {scope_label} did not revert on Backspace: "
                        f"orig={orig!r}, after_type={after_type!r}, after_bs={after_bs!r}"
                    )
        finally:
            self.eval_js(
                """(() => {
                    document.querySelectorAll('[data-e2e-sweep-idx]').forEach(el => {
                        el.removeAttribute('data-e2e-sweep-idx');
                    });
                })()"""
            )
        return len(candidates)

    def close(self) -> None:
        self._stopped = True
        self._ws.close()
        self._reader.join(timeout=2.0)


class _HeadlessChromeSession:
    """Manages a headless Chrome process and attached page CDP client."""

    def __init__(self, chrome_bin: str) -> None:
        self._chrome_bin = chrome_bin
        self._user_data_dir = tempfile.TemporaryDirectory(prefix="studio_ui_chrome_")
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_thread: threading.Thread | None = None
        self.cdp: _CDPClient | None = None

    def start(self) -> _CDPClient:
        cmd = [
            self._chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--remote-debugging-port=0",
            f"--user-data-dir={self._user_data_dir.name}",
            "--window-size=1440,960",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        stderr_lines: list[str] = []
        ws_browser_url: str | None = None
        ws_event = threading.Event()

        def _drain_stderr() -> None:
            nonlocal ws_browser_url
            assert self._proc is not None and self._proc.stderr is not None
            try:
                for line in self._proc.stderr:
                    stderr_lines.append(line.rstrip())
                    m = re.search(r"DevTools listening on (ws://\S+)", line)
                    if m and ws_browser_url is None:
                        ws_browser_url = m.group(1)
                        ws_event.set()
            except (ValueError, OSError):
                pass

        t = threading.Thread(target=_drain_stderr, daemon=True)
        self._stderr_thread = t
        t.start()

        deadline = time.monotonic() + 15.0
        active_port_file = Path(self._user_data_dir.name) / "DevToolsActivePort"
        debug_port: int | None = None

        while time.monotonic() < deadline:
            if ws_browser_url:
                parsed = urllib.parse.urlsplit(ws_browser_url)
                if parsed.port:
                    debug_port = parsed.port
                    break
            if active_port_file.is_file():
                parts = active_port_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                if parts and parts[0].strip().isdigit():
                    debug_port = int(parts[0].strip())
                    break
            if self._proc.poll() is not None:
                raise RuntimeError(
                    f"Chrome exited prematurely ({self._proc.returncode}): " + "\n".join(stderr_lines)
                )
            ws_event.wait(timeout=0.05)

        if debug_port is None:
            raise TimeoutError(
                "Timed out waiting for Chrome DevTools port: " + "\n".join(stderr_lines)
            )

        page_ws_url: str | None = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and page_ws_url is None:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", debug_port, timeout=3.0)
                try:
                    conn.request("GET", "/json/list")
                    resp = conn.getresponse()
                    if resp.status == 200:
                        targets = json.loads(resp.read().decode("utf-8"))
                        for tgt in targets:
                            if tgt.get("type") == "page" and tgt.get("webSocketDebuggerUrl"):
                                page_ws_url = str(tgt["webSocketDebuggerUrl"])
                                break
                finally:
                    conn.close()
            except OSError:
                pass
            if page_ws_url is None:
                time.sleep(0.08)

        if not page_ws_url:
            raise RuntimeError("Could not find a page target via /json/list")

        self.cdp = _CDPClient(page_ws_url)
        self.cdp.enable_domains()
        return self.cdp

    def close(self) -> None:
        if self.cdp is not None:
            try:
                self.cdp.close()
            except Exception:
                pass
            self.cdp = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=3.0)
            except Exception:
                pass
            if self._stderr_thread is not None:
                self._stderr_thread.join(timeout=2.0)
                self._stderr_thread = None
            if self._proc.stderr is not None:
                try:
                    self._proc.stderr.close()
                except Exception:
                    pass
            self._proc = None
        self._user_data_dir.cleanup()


def _js_str(val: str) -> str:
    return json.dumps(val)


def _find_button_by_text(text: str, *, root_js: str = "document") -> str:
    lit = _js_str(text)
    return (
        f"Array.from({root_js}.querySelectorAll('button')).find("
        f"b => !b.disabled && b.offsetParent !== null && "
        f"(b.innerText || b.textContent || '').includes({lit}))"
    )


def _find_input_by_label(label_text: str, *, root_js: str = "document") -> str:
    lit = _js_str(label_text)
    return (
        f"(() => {{"
        f" const lbl = Array.from({root_js}.querySelectorAll('label.field-label, label')).find("
        f"  l => l.offsetParent !== null && ("
        f"   (l.querySelector('span')?.textContent || '').trim() === {lit} || "
        f"   (l.textContent || '').trim() === {lit}"
        f"  )"
        f" );"
        f" if (!lbl) return null;"
        f" const fg = lbl.closest('.field-group') || lbl.parentElement;"
        f" return fg ? fg.querySelector('input, textarea') : null;"
        f"}})()"
    )


class StudioBrowserE2ETests(unittest.TestCase):
    """End-to-end real Chrome browser tests covering all pages, modals, and inputs."""

    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            server.service.room_host_stop()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return server

    def _require_or_skip_chrome(self) -> str:
        chrome = _find_chrome_binary()
        if chrome:
            return chrome
        msg = "Chrome/Chromium binary not found for headless CDP E2E UI tests"
        if (
            os.environ.get("EDOPRO_REQUIRE_UI_E2E") == "1"
            or os.environ.get("CI") == "true"
        ):
            self.fail(msg)
        raise unittest.SkipTest(msg)

    def test_full_studio_interactive_walkthrough_and_input_editability(self) -> None:
        chrome_bin = self._require_or_skip_chrome()
        dist_index = STUDIO_ROOT / "web" / "dist" / "index.html"
        self.assertTrue(
            dist_index.is_file(),
            f"Built frontend bundle required at {dist_index}",
        )
        official_cdb = find_official_cdb()
        self.assertIsNotNone(
            official_cdb,
            "Official BabelCDB/cards.cdb required for Official Card Explorer walkthrough",
        )

        with tempfile.TemporaryDirectory(prefix="studio_ui_e2e_") as tmp_dir:
            server = self._start_server(Path(tmp_dir))
            browser = _HeadlessChromeSession(chrome_bin)
            self.addCleanup(browser.close)
            cdp = browser.start()

            # 1. Load Studio UI
            cdp.navigate(server.url)
            title = cdp.wait_js("document.title", desc="document title")
            self.assertIn("EDOPro", str(title))
            cdp.wait_js(
                "Boolean(document.querySelector('nav.nav-list button.nav-item'))",
                desc="sidebar navigation rendered",
            )

            # 2. Creator & Publish: create pack, create card, verify Dual Auth UI
            cdp.click_element(
                _find_button_by_text("Card Creator & Publish"),
                desc="Card Creator & Publish nav tab",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Card Creator & Publish')",
                desc="Creator & Publish page header",
            )

            cdp.click_element(
                _find_button_by_text("+ New Custom Pack"),
                desc="+ New Custom Pack button",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('[aria-labelledby=\"new-pack-modal-title\"]'))",
                desc="Create New Custom Pack modal",
            )

            modal_js = "document.querySelector('[aria-labelledby=\"new-pack-modal-title\"]')"
            self.assertFalse(
                bool(cdp.eval_js(f"({modal_js}?.innerText || '').includes('Binds on First Publish')")),
                "Normal Mode Create New Custom Pack modal must hide Local Draft identity banner",
            )
            self.assertFalse(
                bool(cdp.eval_js(f"({modal_js}?.innerText || '').includes('Automatically Reserved Creator Blocks')")),
                "Normal Mode Create New Custom Pack modal must hide Automatically Reserved Creator Blocks",
            )
            cdp.type_into(
                f"{modal_js}.querySelector('input[placeholder=\"e.g. astral-knights\"]')",
                "ui_test_pack",
                desc="Pack ID",
            )
            cdp.type_into(
                f"{modal_js}.querySelector('input[placeholder=\"e.g. Astral Knights\"]')",
                "UI Test Pack",
                desc="Set Title",
            )
            cdp.assert_all_visible_inputs_editable("Create New Custom Pack modal")

            cdp.click_element(
                _find_button_by_text("Create Custom Pack", root_js=modal_js),
                desc="Create Custom Pack submit",
            )
            cdp.wait_js(
                "!document.querySelector('[aria-labelledby=\"new-pack-modal-title\"]') && "
                "Boolean(document.querySelector('input[placeholder=\"e.g. Astral Vanguard\"]'))",
                desc="pack workspace card form loaded",
            )

            # Fill out new custom card form
            cdp.type_into(
                "document.querySelector('input[placeholder=\"e.g. Astral Vanguard\"]')",
                "UI Chronos Dragon",
                desc="Card Name",
            )
            cdp.type_into(
                _find_input_by_label("Level"),
                "8",
                desc="Card Level initial",
            )
            cdp.type_into(
                _find_input_by_label("Level"),
                "7",
                desc="Card Level overwrite",
            )
            cdp.type_into(
                _find_input_by_label("ATK"),
                "2500",
                desc="Card ATK",
            )
            cdp.type_into(
                _find_input_by_label("DEF"),
                "2000",
                desc="Card DEF",
            )
            cdp.type_into(
                "document.querySelector('textarea[placeholder=\"Write PSCT card effect text...\"]')",
                "Pay 500 LP; draw 1 card.",
                desc="Card Effect / PSCT",
            )
            self.assertTrue(
                bool(
                    cdp.eval_js(
                        "Array.from(document.querySelectorAll('label.field-label')).some("
                        "l => (l.innerText || '').trim() === 'Monster Type')"
                    )
                ),
                "Card Creator form should label monster types as 'Monster Type'",
            )
            self.assertFalse(
                "Monster Race" in str(cdp.eval_js("document.body.innerText")),
                "User-facing UI must not call monster types 'Monster Race'",
            )
            swept_card_form = cdp.assert_all_visible_inputs_editable("Card Creator form")
            self.assertGreaterEqual(swept_card_form, 6)

            cdp.click_element(
                _find_button_by_text("Create Card"),
                desc="Create Card submit",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Cards & Art (1)') && "
                "Array.from(document.querySelectorAll('aside button')).some("
                "b => (b.innerText || '').includes('UI Chronos Dragon'))",
                desc="UI Chronos Dragon created and listed",
            )

            # Check Mechanics & Definitions tab separation and Monster Type terminology (Normal Mode hides Bit >= 30 / strings.conf)
            cdp.click_element(
                _find_button_by_text("Mechanics & Definitions"),
                desc="Mechanics & Definitions tab",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Custom Monster Types') && "
                "document.body.innerText.includes('Custom Keywords')",
                desc="Mechanics & Definitions panel loaded",
            )
            mech_text = str(cdp.eval_js("document.body.innerText"))
            self.assertIn("Custom Card Abilities & Sub-Properties", mech_text)
            self.assertIn("Pack Definitions", mech_text)
            self.assertIn("Custom Monster Types", mech_text)
            self.assertNotIn("Monster Race", mech_text)
            self.assertNotIn("Custom Monster Races", mech_text)
            self.assertNotIn("Generated strings.conf Preview", mech_text)
            swept_mech = cdp.assert_all_visible_inputs_editable("Mechanics & Definitions panel")
            self.assertGreaterEqual(swept_mech, 4)

            # Check Auth UI in Test & Publish tab (GitHub App visible, Manual Token PAT hidden in Normal Mode)
            cdp.click_element(
                _find_button_by_text("Test & Publish"),
                desc="Test & Publish tab",
            )
            cdp.wait_js(
                "document.body.innerText.includes('GitHub Publishing Account')",
                desc="Publish panel loaded",
            )
            cdp.click_element(
                "Array.from(document.querySelectorAll('[role=\"button\"]')).find("
                "el => (el.innerText || '').includes('GitHub App'))",
                desc="GitHub App auth option",
            )
            cdp.click_element(
                "Array.from(document.querySelectorAll('[role=\"button\"]')).find("
                "el => (el.innerText || '').includes('1-Click GitHub OAuth'))",
                desc="1-Click GitHub OAuth option",
            )
            self.assertIsNone(
                cdp.eval_js(_find_button_by_text("Manual Token (PAT)")),
                "Normal Mode must hide Manual Token (PAT) toggle",
            )

            # 3. Visual Effect Studio + 3-Way PSCT + Official Card Explorer + Custom Block Modal
            cdp.click_element(
                _find_button_by_text("Visual Effect Studio"),
                desc="Visual Effect Studio nav tab",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('textarea.ve-psct-textarea')) && "
                "Array.from(document.querySelectorAll('.ve-top-select')).some("
                "s => s.selectedOptions[0] && s.selectedOptions[0].text.includes('UI Chronos Dragon')) && "
                "!document.body.innerText.includes('Translating...') && "
                "!document.body.innerText.includes('Compiling...')",
                desc="Visual Effect Studio selected UI Chronos Dragon",
            )

            # Edit PSCT -> Parse PSCT -> Visual Blocks -> Verify -> Save
            prev_from_psct = sum(
                1 for x in cdp.api_history
                if x.get("phase") == "resp" and x.get("path") == "/api/visual/from-psct"
            )
            cdp.type_into(
                "document.querySelector('textarea.ve-psct-textarea')",
                "Pay 500 LP; draw 2 cards.",
                desc="PSCT textarea",
            )
            cdp.click_element(
                _find_button_by_text("Parse PSCT → Visual Blocks"),
                desc="Parse PSCT -> Visual Blocks button",
            )
            cdp.wait_until(
                lambda: sum(
                    1 for x in cdp.api_history
                    if x.get("phase") == "resp" and x.get("path") == "/api/visual/from-psct"
                ) > prev_from_psct,
                timeout=15.0,
                desc="POST /api/visual/from-psct response",
            )
            cdp.wait_js(
                "!document.body.innerText.includes('Parsing PSCT...') && "
                "!document.body.innerText.includes('Compiling...') && "
                "document.querySelectorAll('.ve-scratch-block').length >= 1 && "
                "(document.querySelector('textarea.ve-lua-textarea')?.value || '').includes('Duel.Draw')",
                desc="canvas blocks and Lua preview updated from PSCT",
            )
            lua_val = str(cdp.eval_js("document.querySelector('textarea.ve-lua-textarea').value"))
            self.assertIn("Duel.PayLPCost", lua_val)
            self.assertIn("Duel.Draw", lua_val)

            # Toggle + Pendulum on and back off to normal card effect PSCT
            cdp.click_element(
                _find_button_by_text("+ Pendulum"),
                desc="+ Pendulum toggle button",
            )
            cdp.wait_js(
                "(document.querySelector('textarea.ve-psct-textarea')?.value || '').includes('[ Pendulum Effect ]') && "
                "(document.querySelector('textarea.ve-psct-textarea')?.value || '').includes('[ Monster Effect ]') && "
                "Boolean(" + _find_button_by_text("Remove Pendulum") + ")",
                desc="Pendulum PSCT scaffold inserted and Remove Pendulum shown",
            )
            cdp.click_element(
                _find_button_by_text("Remove Pendulum"),
                desc="Remove Pendulum toggle button",
            )
            cdp.wait_js(
                "(document.querySelector('textarea.ve-psct-textarea')?.value || '').trim() === 'Pay 500 LP; draw 2 cards.' && "
                "!(document.querySelector('textarea.ve-psct-textarea')?.value || '').includes('[ Pendulum Effect ]') && "
                "Boolean(" + _find_button_by_text("+ Pendulum") + ")",
                desc="Removed Pendulum section and restored normal card effect PSCT",
            )

            # Verify PSCT editor is unclipped and genuinely scrollable via real mouseWheel
            long_psct = "\n".join(
                f"Line {i}: Once per turn, during your Main Phase: You can pay 500 LP; draw 1 card."
                for i in range(1, 26)
            )
            cdp.eval_js(
                "(() => {"
                " const ta = document.querySelector('textarea.ve-psct-textarea');"
                " const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;"
                f" setter.call(ta, {_js_str(long_psct)});"
                " ta.dispatchEvent(new Event('input', { bubbles: true }));"
                "})()"
            )
            cdp.wait_js(
                "(document.querySelector('textarea.ve-psct-textarea')?.value || '').includes('Line 25')",
                desc="long multi-line PSCT loaded into textarea",
            )

            def _assert_psct_wheel_scrolls(label: str) -> None:
                cdp.eval_js(
                    "(() => {"
                    " const ta = document.querySelector('textarea.ve-psct-textarea');"
                    " if (ta) { ta.scrollTop = 0; ta.dispatchEvent(new Event('scroll')); }"
                    "})()"
                )
                metrics = cdp.eval_js(
                    "(() => {"
                    " const ta = document.querySelector('textarea.ve-psct-textarea');"
                    " const pane = document.querySelector('.ve-psct-pane');"
                    " const r = ta.getBoundingClientRect();"
                    " const pr = pane.getBoundingClientRect();"
                    " return {"
                    "  x: Math.round(r.left + r.width / 2),"
                    "  y: Math.round(r.top + Math.min(r.height, pr.bottom - r.top) / 2),"
                    "  taRight: r.right, innerW: window.innerWidth,"
                    "  visibleH: Math.min(r.bottom, pr.bottom) - r.top,"
                    "  clientH: ta.clientHeight, scrollH: ta.scrollHeight"
                    " };"
                    "})()"
                )
                self.assertGreaterEqual(
                    metrics["visibleH"],
                    150,
                    f"{label}: PSCT textarea is clipped vertically ({metrics})",
                )
                self.assertLessEqual(
                    metrics["taRight"],
                    metrics["innerW"] + 2,
                    f"{label}: PSCT textarea overflowed viewport right edge ({metrics})",
                )
                self.assertGreater(
                    metrics["scrollH"],
                    metrics["clientH"],
                    f"{label}: expected overflowing PSCT content ({metrics})",
                )
                cdp.send_cmd(
                    "Input.dispatchMouseEvent",
                    {
                        "type": "mouseWheel",
                        "x": int(metrics["x"]),
                        "y": int(metrics["y"]),
                        "deltaX": 0,
                        "deltaY": 240,
                    },
                )
                cdp.wait_js(
                    "(() => {"
                    " const ta = document.querySelector('textarea.ve-psct-textarea');"
                    " const bd = document.querySelector('.ve-psct-backdrop');"
                    " return ta && bd && ta.scrollTop > 0 && Math.abs(bd.scrollTop - ta.scrollTop) <= 1;"
                    "})()",
                    timeout=5.0,
                    desc=f"{label}: real mouseWheel scrolls PSCT textarea and syncs backdrop",
                )

            _assert_psct_wheel_scrolls("3-Way @ 1440x960")
            cdp.click_element(
                "Array.from(document.querySelectorAll('.ve-view-switcher button')).find("
                "b => (b.innerText || b.textContent || '').trim() === 'PSCT + Visual')",
                desc="Switch to PSCT + Visual mode for scroll check",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.ve-grid-psct_visual'))",
                desc="PSCT + Visual mode active",
            )
            _assert_psct_wheel_scrolls("PSCT + Visual @ 1440x960")
            cdp.click_element(
                "Array.from(document.querySelectorAll('.ve-view-switcher button')).find("
                "b => (b.innerText || b.textContent || '').trim() === '3-Way (PSCT + Visual + Lua)')",
                desc="Switch back to 3-Way mode",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.ve-grid-three_way'))",
                desc="3-Way mode restored",
            )
            cdp.send_cmd(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1280, "height": 720, "deviceScaleFactor": 1, "mobile": False},
            )
            orig_lua = str(
                cdp.eval_js("document.querySelector('textarea.ve-lua-textarea')?.value || ''")
            )
            long_lua = "\n".join(
                f"-- Lua line {i}: local v_{i} = {i}" for i in range(1, 221)
            )
            try:
                cdp.eval_js(
                    "(() => {"
                    " const lua = document.querySelector('textarea.ve-lua-textarea');"
                    " const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;"
                    f" setter.call(lua, {_js_str(long_lua)});"
                    " lua.dispatchEvent(new Event('input', { bubbles: true }));"
                    " lua.scrollTop = 0; lua.dispatchEvent(new Event('scroll'));"
                    "})()"
                )
                cdp.wait_js(
                    "(document.querySelector('textarea.ve-lua-textarea')?.value || '').includes('Lua line 220')",
                    desc="220-line Lua loaded into 3-way Lua pane",
                )
                _assert_psct_wheel_scrolls("3-Way + 220-line Lua @ 1280x720")

                lua_metrics = cdp.eval_js(
                    "(() => {"
                    " const wrap = document.querySelector('.ve-lua-editor-wrap');"
                    " const lua = document.querySelector('textarea.ve-lua-textarea');"
                    " wrap.scrollIntoView({ block: 'center' });"
                    " const r = lua.getBoundingClientRect();"
                    " return {"
                    "  wrapClientH: wrap.clientHeight,"
                    "  clientH: lua.clientHeight,"
                    "  scrollH: lua.scrollHeight,"
                    "  x: Math.round(r.left + r.width / 2),"
                    "  y: Math.round(r.top + r.height / 2)"
                    " };"
                    "})()"
                )
                self.assertLessEqual(
                    lua_metrics["wrapClientH"],
                    400,
                    f"Lua wrap expanded excessively under 220 lines: {lua_metrics}",
                )
                self.assertGreater(
                    lua_metrics["scrollH"],
                    lua_metrics["clientH"],
                    f"Expected overflowing Lua content: {lua_metrics}",
                )
                cdp.send_cmd(
                    "Input.dispatchMouseEvent",
                    {
                        "type": "mouseWheel",
                        "x": int(lua_metrics["x"]),
                        "y": int(lua_metrics["y"]),
                        "deltaX": 0,
                        "deltaY": 240,
                    },
                )
                cdp.wait_js(
                    "(() => {"
                    " const lua = document.querySelector('textarea.ve-lua-textarea');"
                    " const g = document.querySelector('.ve-lua-gutter');"
                    " return lua && g && lua.scrollTop > 0 && Math.abs(g.scrollTop - lua.scrollTop) <= 1;"
                    "})()",
                    timeout=5.0,
                    desc="real mouseWheel scrolls 220-line Lua textarea and syncs gutter",
                )
            finally:
                cdp.eval_js(
                    "(() => {"
                    " const lua = document.querySelector('textarea.ve-lua-textarea');"
                    " const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;"
                    f" setter.call(lua, {_js_str(orig_lua)});"
                    " lua.dispatchEvent(new Event('input', { bubbles: true }));"
                    "})()"
                )
                cdp.send_cmd("Emulation.clearDeviceMetricsOverride")
            cdp.type_into(
                "document.querySelector('textarea.ve-psct-textarea')",
                "Pay 500 LP; draw 2 cards.",
                desc="Restore short PSCT before Verify",
            )

            prev_verify = sum(
                1 for x in cdp.api_history
                if x.get("phase") == "resp" and x.get("path") == "/api/cards/verify"
            )
            cdp.click_element(
                "document.querySelector('button[aria-label=\"Verify in ocgcore\"]')",
                desc="Verify in ocgcore button",
            )
            cdp.wait_until(
                lambda: sum(
                    1 for x in cdp.api_history
                    if x.get("phase") == "resp" and x.get("path") == "/api/cards/verify"
                ) > prev_verify,
                timeout=15.0,
                desc="POST /api/cards/verify response",
            )
            cdp.wait_js(
                "document.querySelector('.ve-verify-pill.is-pass') !== null && "
                "(document.querySelector('.ve-verify-pill')?.innerText || '').trim() === 'Verified' && "
                "!document.body.innerText.includes('Verifying...') && "
                "!document.body.innerText.includes('Compiling...')",
                timeout=10.0,
                desc="Plain-English Verified status pill persists in Normal Mode",
            )
            cdp.dismiss_toasts()

            prev_save = sum(
                1 for x in cdp.api_history
                if x.get("phase") == "resp" and x.get("method") == "PUT"
            )
            cdp.click_element(
                _find_button_by_text("Save PSCT, Lua & Graph"),
                desc="Save PSCT, Lua & Graph button",
            )
            cdp.wait_js(
                "!document.body.innerText.includes('Saving...') && "
                "(document.querySelector('.toast-stack')?.innerText || '').includes('Saved changes for')",
                desc="Visual card saved toast",
            )
            _ = prev_save

            # Official Card Explorer: search Polymerization, inspect in 3-Way, clone into My Pack
            cdp.click_element(
                _find_button_by_text("Browse Official Cards"),
                desc="Browse Official Cards button",
            )
            oce_js = "document.querySelector('[aria-label=\"Official Card Explorer (Learn by Example)\"]')"
            cdp.wait_js(f"Boolean({oce_js})", desc="Official Card Explorer modal open")

            cdp.type_into(
                f"{oce_js}.querySelector('input.oce-search-input')",
                "Polymerization",
                desc="Explorer search input",
            )
            cdp.wait_js(
                f"Array.from({oce_js}.querySelectorAll('.oce-card-row')).some("
                "r => (r.innerText || '').includes('Polymerization'))",
                desc="Polymerization search result",
            )
            cdp.click_element(
                f"Array.from({oce_js}.querySelectorAll('.oce-card-row')).find("
                "r => (r.innerText || '').includes('Polymerization'))",
                desc="Polymerization result row",
            )
            cdp.wait_js(
                f"({oce_js}.querySelector('.oce-preview-content')?.innerText || '').includes('Polymerization')",
                desc="Polymerization preview loaded cleanly",
            )

            cdp.click_element(
                "Array.from(document.querySelectorAll('button')).find(b => (b.innerText || '').includes('Inspect in Studio') || (b.innerText || '').includes('Inspect in 3-Way Studio'))",
                desc="Inspect Official Card button",
            )
            cdp.wait_js(
                f"!{oce_js} && Boolean(document.querySelector('.ve-official-banner'))",
                desc="Official Example Banner rendered",
            )
            banner_text = str(cdp.eval_js("document.querySelector('.ve-official-banner').innerText"))
            self.assertIn("Official Example", banner_text)
            self.assertIn("Polymerization", banner_text)

            canvas_text = str(
                cdp.eval_js("document.querySelector('.ve-canvas, .ve-workspace-grid').innerText")
            )
            self.assertIn("Fusion", canvas_text)
            poly_lua = str(cdp.eval_js("document.querySelector('textarea.ve-lua-textarea').value"))
            self.assertTrue(
                len(poly_lua.strip()) > 0 and ("Fusion" in poly_lua or "SpecialSummon" in poly_lua),
                f"Expected Polymerization Lua preview, got: {poly_lua!r}",
            )

            # Re-open Official Card Explorer to clone Polymerization as "My Custom Fusion"
            cdp.click_element(
                _find_button_by_text("Browse Official Cards"),
                desc="Browse Official Cards button (for clone)",
            )
            cdp.wait_js(
                f"Boolean({oce_js}) && "
                f"({oce_js}.querySelector('.oce-preview-content')?.innerText || '').includes('Polymerization')",
                desc="Official Card Explorer reopened on Polymerization",
            )
            cdp.type_into(
                f"{oce_js}.querySelector('input[placeholder*=\"(Clone)\"]')",
                "My Custom Fusion",
                desc="Clone custom name input",
            )
            cdp.click_element(
                _find_button_by_text("Clone & Edit", root_js=oce_js),
                desc="Clone & Edit submit",
            )
            cdp.wait_js(
                f"!{oce_js} && !document.querySelector('.ve-official-banner') && "
                "(document.querySelector('input.ve-card-name-input')?.value === 'My Custom Fusion') && "
                "!document.body.innerText.includes('Translating...') && "
                "!document.body.innerText.includes('Compiling...')",
                desc="My Custom Fusion auto-selected in editable mode after clone",
            )
            self.assertTrue(
                bool(cdp.eval_js("Boolean(document.querySelector('.ve-status-strip'))")),
                "Status strip rendered after cloning Polymerization",
            )
            self.assertFalse(
                bool(
                    cdp.eval_js(
                        "Array.from(document.querySelectorAll('button')).find("
                        "b => (b.innerText || '').includes('Save PSCT, Lua & Graph'))?.disabled"
                    )
                ),
                "Save PSCT, Lua & Graph button should be enabled in editable mode",
            )

            # Open 2-Tab Custom Block Creator modal: verify Visual Macro Block default + Scripted Mechanic tab
            cdp.click_element(
                _find_button_by_text("New Custom Block"),
                desc="New Custom Block button",
            )
            cbm_js = "document.querySelector('[aria-label=\"Create Custom Publishable Block\"]')"
            cdp.wait_js(f"Boolean({cbm_js})", desc="Custom Block Creator modal open")
            self.assertTrue(
                bool(
                    cdp.eval_js(
                        f"Array.from({cbm_js}.querySelectorAll('[role=\"tab\"]')).find("
                        "t => t.getAttribute('aria-selected') === 'true')?.innerText.includes('Visual Macro Block')"
                    )
                ),
                "Custom Block Studio must default to Visual Macro Block tab",
            )
            cdp.assert_all_visible_inputs_editable("Custom Block Creator Visual Macro tab")
            cdp.click_element(
                _find_button_by_text("Scripted Mechanic", root_js=cbm_js),
                desc="Switch to Scripted Mechanic tab",
            )
            swept_cbm = cdp.assert_all_visible_inputs_editable("Custom Block Creator Scripted tab")
            self.assertGreaterEqual(swept_cbm, 4)
            cdp.click_element(
                _find_button_by_text("Cancel", root_js=cbm_js),
                desc="Close Custom Block Creator modal",
            )
            cdp.wait_js(f"!{cbm_js}", desc="Custom Block Creator modal closed")

            # 4. Packs (Normal Mode): verify developer clutter moved to Settings, sweep Pack Source + Vault Invite
            cdp.click_element(
                _find_button_by_text("Custom Packs"),
                desc="Custom Packs nav tab",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Subscribe to Custom Pack')",
                desc="Packs page loaded",
            )
            self.assertIsNone(
                cdp.eval_js(_find_button_by_text("Safe Rollback")),
                "Safe Rollback should live inside Settings rather than Custom Packs header",
            )
            self.assertIsNone(
                cdp.eval_js("document.querySelector('#conflict-policy-select')"),
                "Conflict Policy should live inside Settings rather than Custom Packs toolbar",
            )
            cdp.type_into(
                "document.querySelector('input[aria-label=\"Pack source\"]')",
                "ui-tester/example-pack",
                desc="Pack source input",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('#sub-vault')) && !document.querySelector('#sub-creator-id')",
                desc="Vault invite always visible while Creator ID Override stays hidden in Normal Mode",
            )
            swept_packs = cdp.assert_all_visible_inputs_editable("Packs page Normal Mode")
            self.assertGreaterEqual(swept_packs, 2)
            self.assertEqual(
                cdp.eval_js("document.querySelector('input[aria-label=\"Pack source\"]').value"),
                "ui-tester/example-pack",
            )

            # Verify `?` help icon supports hold-to-reveal, left-click pin, and outside-click dismiss
            help_info = cdp.wait_until(
                lambda: cdp._locate_box(
                    "document.querySelector('.field-help-icon')",
                    "Packs field help icon",
                ),
                timeout=12.0,
                desc="clickable Packs field help icon",
            )
            hx, hy = float(help_info["cx"]), float(help_info["cy"])
            # Hold left button on `?` and drag away: remains open while held, closes on outside release
            cdp.send_cmd(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": hx, "y": hy, "button": "none"},
            )
            cdp.send_cmd(
                "Input.dispatchMouseEvent",
                {"type": "mousePressed", "x": hx, "y": hy, "button": "left", "clickCount": 1},
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.field-help-popover')?.textContent?.trim())",
                desc="Help popover reveals when held",
            )
            cdp.send_cmd(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": 10, "y": 10, "button": "left"},
            )
            self.assertTrue(
                cdp.eval_js("Boolean(document.querySelector('.field-help-popover'))"),
                "Help popover should stay open while left mouse button is still held",
            )
            cdp.send_cmd(
                "Input.dispatchMouseEvent",
                {"type": "mouseReleased", "x": 10, "y": 10, "button": "left", "clickCount": 1},
            )
            cdp.wait_js(
                "!document.querySelector('.field-help-popover')",
                desc="Held help popover closes once released after dragging away",
            )
            # Left-click `?` and move pointer away: stays pinned until left-clicking elsewhere
            cdp.click_at(hx, hy)
            cdp.send_cmd(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": 10, "y": 10, "button": "none"},
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.field-help-popover')?.textContent?.trim())",
                desc="Help popover stays pinned after left click",
            )
            cdp.click_at(10, 10)
            cdp.wait_js(
                "!document.querySelector('.field-help-popover')",
                desc="Pinned help popover dismisses on outside left click",
            )

            # 5. Friends & Trust (Normal Mode): friend explanation, Export Friends List, hidden cid badge, sweep editability
            cdp.click_element(
                _find_button_by_text("Friends & Trust"),
                desc="Friends & Trust nav tab",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('#friend-id-input')) && "
                "document.body.innerText.includes('What adding a Friend does:')",
                desc="Friends & Trust page and explanation callout loaded",
            )
            swept_friends = cdp.assert_all_visible_inputs_editable("Friends & Trust page")
            self.assertGreaterEqual(swept_friends, 9)

            cdp.type_into("document.querySelector('#friend-id-input')", "ui-friend", desc="Friend Alias")
            cdp.type_into(
                "document.querySelector('#friend-source-input')",
                "ui-friend/chronicles",
                desc="Friend Pack Source",
            )
            cdp.type_into(
                "document.querySelector('#friend-note-input')",
                "UI E2E test friend",
                desc="Friend Note",
            )
            cdp.click_element(
                _find_button_by_text("Add Friend Alias"),
                desc="Add Friend Alias submit",
            )
            cdp.wait_js(
                "document.body.innerText.includes('1 saved') && "
                "document.body.innerText.includes('ui-friend/chronicles') && "
                "Boolean(" + _find_button_by_text("Export Friends List") + ")",
                desc="Friend alias added cleanly and Export Friends List enabled",
            )
            cdp.click_element(_find_button_by_text("Export Friends List"), desc="Export Friends List")

            cdp.type_into(
                "document.querySelector('#trust-cid-input')",
                "trusted-duelist",
                desc="Opponent Creator ID",
            )
            cdp.type_into(
                "document.querySelector('#trust-name-input')",
                "Trusted Duelist",
                desc="Opponent Display Name",
            )
            cdp.click_element(
                _find_button_by_text("Trust Opponent"),
                desc="Trust Opponent submit",
            )
            cdp.wait_js(
                "document.body.innerText.includes('1 trusted') && "
                "document.body.innerText.includes('Trusted Duelist')",
                desc="Trusted opponent added cleanly",
            )
            self.assertFalse(
                bool(cdp.eval_js("(document.querySelector('main')?.innerText || '').includes('trusted-duelist')")),
                "Normal Mode should hide raw cid slug badge on Trusted Opponent card",
            )

            # 6. Enable Debug Mode in bottom-of-sidebar Settings -> test Desktop Debug Mode across Creator/Packs/Room/Settings!
            cdp.click_element("document.querySelector('button[aria-label=\"Settings\"]')", desc="Sidebar Settings button")
            cdp.wait_js(
                "Boolean(document.querySelector('#settings-debug-mode-toggle')) && "
                "!document.body.innerText.includes('Developer Infrastructure & OAuth Overrides')",
                desc="Settings page loaded cleanly with Debug Mode OFF",
            )
            self.assertFalse(
                bool(cdp.eval_js("Boolean(document.querySelector('#settings-edge-proxy-url'))")),
                "Desktop Settings must hide Web-only Edge Proxy URL even when Debug Mode turns on",
            )
            cdp.click_element("document.querySelector('#settings-debug-mode-toggle')", desc="Enable Debug Mode")
            cdp.wait_js(
                "Boolean(document.querySelector('.nav-debug-pill')) && "
                "Boolean(document.querySelector('button[title=\"Copy full compatibility hash\"]')) && "
                "Boolean(document.querySelector('#settings-oauth-client-id')) && "
                "!document.querySelector('#settings-edge-proxy-url')",
                timeout=10.0,
                desc="Debug Mode enabled sidebar indicator, Profile Compat, and Desktop Developer Overrides (zero Web-only controls)",
            )

            # Verify Debug Mode reveals Advanced Options + Compare / Copy Compat Hash on Custom Packs
            cdp.click_element(_find_button_by_text("Custom Packs"), desc="Custom Packs in Debug Mode")
            cdp.click_element(_find_button_by_text("Advanced Options"), desc="Advanced Options toggle in Debug Mode")
            cdp.wait_js("Boolean(document.querySelector('#sub-creator-id'))", desc="Creator ID Override revealed in Debug Mode")
            cdp.click_element(_find_button_by_text("Compare / Copy"), desc="Compare / Copy Compat Hash in Debug Mode")
            compat_modal_js = "document.querySelector('[aria-label=\"Compare Profile Compatibility Hash\"]')"
            cdp.wait_js(f"Boolean({compat_modal_js})", desc="Compare Compat Hash modal open")
            cdp.type_into(f"{compat_modal_js}.querySelector('#friend-compat-input')", "deadbeef", desc="Friend Compat Hash input")
            cdp.click_element(_find_button_by_text("Close", root_js=compat_modal_js), desc="Close Compare Compat Hash modal")
            cdp.wait_js(f"!{compat_modal_js}", desc="Compare Compat Hash modal closed")

            # 7. Play & Host Room (Desktop Debug Mode + R7.1 conditional cloudflared rule)
            cdp.click_element(
                _find_button_by_text("Play & Host Room"),
                desc="Play & Host Room nav tab",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('#host-room-name')) && "
                "Boolean(document.querySelector('#host-creator-id')) && "
                "Boolean(document.querySelector('#join-room-code-input'))",
                desc="Play & Host Room page loaded in Debug Mode",
            )
            room_page_text = str(cdp.eval_js("document.body.innerText"))
            self.assertIn("Joining Network Requirements", room_page_text)
            self.assertIn("Built-in P2P", room_page_text)
            cdp.wait_js(
                "document.body.innerText.includes('Built-in P2P: Ready')",
                desc="Reachability discovery reports Built-in P2P: Ready",
            )
            self.assertFalse(
                bool(cdp.eval_js("document.body.innerText.includes('cloudflared access tcp')")),
                "cloudflared CLI guidance should remain hidden unless Quick Tunnel is checked/active (R7.1)",
            )
            swept_room = cdp.assert_all_visible_inputs_editable("Play & Host Room Debug Mode page")
            self.assertGreaterEqual(swept_room, 5)

            cdp.type_into("document.querySelector('#host-room-name')", "UI Test Room", desc="Room Name")
            cdp.type_into("document.querySelector('#host-creator-id')", "ui-tester", desc="Host Creator ID")
            cdp.type_into(
                "document.querySelector('#join-room-code-input')",
                "EDOPRO-ROOM-TEST",
                desc="Room Invite input",
            )

            # Uncheck UPnP before hosting locally so test is fast & deterministic
            upnp_checkbox_js = (
                "Array.from(document.querySelectorAll('label.checkbox-row')).find("
                "l => (l.innerText || '').includes('UPnP'))?.querySelector('input[type=\"checkbox\"]')"
            )
            if cdp.eval_js(f"Boolean({upnp_checkbox_js}?.checked)"):
                cdp.click_element(upnp_checkbox_js, desc="UPnP checkbox")

            cdp.click_element(
                _find_button_by_text("Host Room & Generate Invite"),
                desc="Host Room & Generate Invite button",
            )
            cdp.wait_js(
                "document.body.innerText.includes('LIVE ROOM') && "
                "document.body.innerText.includes('EDOPRO-ROOM-') && "
                "document.body.innerText.includes('Friends joining need:')",
                desc="Hosted room live with EDOPRO-ROOM invite code and joiner requirement summary",
            )
            live_code = str(
                cdp.eval_js(
                    "Array.from(document.querySelectorAll('.code-box span')).map(s => (s.innerText || '').trim()).find(t => t.startsWith('EDOPRO-ROOM-')) || ''"
                )
            )
            self.assertTrue(live_code.startswith("EDOPRO-ROOM-"))
            cdp.type_into(
                "document.querySelector('#join-room-code-input')",
                live_code,
                desc="Paste live EDOPRO-ROOM invite code into Join input",
            )
            cdp.click_element(
                _find_button_by_text("Inspect Room Code"),
                desc="Inspect Room Code button",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Sync, Connect P2P & Prepare') && "
                "document.body.innerText.includes('Built-in Encrypted P2P') && "
                "document.body.innerText.includes('UI Test Room')",
                desc="Decoded room displays dynamic joiner transport guidance and Built-in P2P prepare action",
            )
            cdp.click_element(
                _find_button_by_text("Stop Hosting"),
                desc="Stop Hosting button",
            )
            cdp.wait_js(
                "!document.body.innerText.includes('LIVE ROOM')",
                desc="Hosted room stopped",
            )

            # 8. Settings persistence across reload (Option 5A + P2P Tunnel Mode + Custom Relay URLs + Debug Mode)
            cdp.click_element(
                "document.querySelector('button[aria-label=\"Settings\"]')",
                desc="Settings nav tab (Option 5A)",
            )
            lan_checkbox_js = (
                "Array.from(document.querySelectorAll('label.checkbox-row')).find("
                "l => (l.innerText || '').includes('Allow custom decks in standard EDOPro LAN rooms'))"
                "?.querySelector('input[type=\"checkbox\"]')"
            )
            cdp.wait_js(
                f"Boolean({lan_checkbox_js}) && !({lan_checkbox_js}).disabled",
                desc="Option 5A LAN override checkbox",
            )
            self.assertFalse(bool(cdp.eval_js(f"{lan_checkbox_js}.checked")))

            cdp.click_element(lan_checkbox_js, desc="Option 5A LAN override toggle")
            cdp.wait_js(
                f"Boolean({lan_checkbox_js}.checked) && "
                "document.body.innerText.includes('LAN Override ON')",
                desc="Option 5A LAN override enabled",
            )

            # Configure Built-in P2P Tunnel Mode + Custom Relay URLs in Settings (Debug Mode)
            cdp.wait_js(
                "Boolean(document.querySelector('#settings-p2p-tunnel-mode')) && "
                "Boolean(document.querySelector('#settings-p2p-relay-urls'))",
                desc="P2P tunnel mode and relay settings rendered",
            )
            cdp.eval_js(
                "(() => {"
                "const sel = document.querySelector('#settings-p2p-tunnel-mode');"
                "const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;"
                "setter.call(sel, 'always');"
                "sel.dispatchEvent(new Event('change', { bubbles: true }));"
                "})()"
            )
            cdp.wait_js(
                "document.body.innerText.includes('P2P tunnel mode saved') && "
                "!document.querySelector('#settings-p2p-tunnel-mode')?.disabled",
                desc="P2P tunnel mode saved and settings unlocked",
            )
            cdp.type_into(
                "document.querySelector('#settings-p2p-relay-urls')",
                "https://relay.custom-e2e.invalid/",
                desc="Custom P2P Relay URLs input",
            )
            cdp.click_element(
                _find_button_by_text("Save"),
                desc="Save Custom P2P Relay URLs button",
            )
            cdp.wait_js(
                "document.body.innerText.includes('P2P relay URLs saved') && "
                "!document.querySelector('#settings-p2p-relay-urls')?.disabled",
                desc="P2P relay settings saved toast",
            )

            cdp.reload()
            cdp.wait_js(
                "Boolean(document.querySelector('button[aria-label=\"Settings\"]')) && "
                "Boolean(document.querySelector('.nav-debug-pill'))",
                desc="Settings button and persisted Debug Mode pill rendered after reload",
            )
            cdp.click_element(
                "document.querySelector('button[aria-label=\"Settings\"]')",
                desc="Open Settings after reload",
            )
            cdp.wait_js(
                f"Boolean({lan_checkbox_js}) && Boolean({lan_checkbox_js}.checked)",
                desc="Option 5A LAN override persisted across reload",
            )
            self.assertIn(
                "LAN Override ON",
                str(cdp.eval_js("document.body.innerText")),
            )
            cdp.wait_js(
                "document.querySelector('#settings-p2p-tunnel-mode')?.value === 'always' && "
                "document.querySelector('#settings-p2p-relay-urls')?.value === 'https://relay.custom-e2e.invalid/'",
                desc="P2P tunnel mode and custom relay URLs persisted across reload",
            )

            # Final zero-error assertions
            self.assertEqual(
                cdp.runtime_exceptions,
                [],
                f"Unexpected JS runtime exceptions: {cdp.runtime_exceptions}",
            )
            self.assertEqual(
                cdp.console_errors,
                [],
                f"Unexpected browser console/log errors: {cdp.console_errors}",
            )
            self.assertEqual(
                cdp.unexpected_api_errors,
                [],
                f"Unexpected /api/* >= 400 responses: {cdp.unexpected_api_errors}",
            )


if __name__ == "__main__":
    unittest.main()
