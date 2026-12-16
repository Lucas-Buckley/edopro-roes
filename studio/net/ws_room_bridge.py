"""Pure-stdlib RFC 6455 WebSocket client and EDOPro cross-play TCP<->WebSocket room bridge."""

from __future__ import annotations

import atexit
import base64
import collections
import hashlib
import json
import os
import re
import secrets
import socket
try:
    import ssl
except ImportError:  # pragma: no cover - Pyodide omits unvendored ssl
    ssl = None  # type: ignore[assignment]
import struct
import threading
import time
import urllib.parse
import weakref
from collections.abc import Callable
from typing import Any

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OPCODE_CONT = 0x0
OPCODE_TEXT = 0x1
OPCODE_BINARY = 0x2
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
OPCODE_PONG = 0xA

_ROOM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_MAX_HTTP_HEADER_BYTES = 64 * 1024
_DEFAULT_MAX_MESSAGE_BYTES = 32 * 1024 * 1024
_EDOPRO_MAX_FRAME_LEN = 65535

_ACTIVE_BRIDGES_LOCK = threading.Lock()
_ACTIVE_BRIDGES: weakref.WeakSet[Any] = weakref.WeakSet()


def _cleanup_all_bridges() -> None:
    """Best-effort shutdown for any active cross-play bridges at interpreter exit."""
    with _ACTIVE_BRIDGES_LOCK:
        bridges = list(_ACTIVE_BRIDGES)
    for bridge in bridges:
        try:
            bridge.stop()
        except Exception:
            pass


atexit.register(_cleanup_all_bridges)


class WebSocketError(OSError):
    """Raised on WebSocket handshake, protocol, or transport errors."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def validate_room_id(room_id: Any) -> bool:
    """Return True if ``room_id`` matches RoomRelayDO's ``^[A-Za-z0-9_-]{4,64}$`` rule."""
    return isinstance(room_id, str) and bool(_ROOM_ID_RE.match(room_id))


def generate_room_id() -> str:
    """Generate an unguessable 16-character URL-safe room ID."""
    return secrets.token_urlsafe(12)


def normalize_relay_base_url(relay_base_url: str) -> str:
    """Validate and normalize a relay base URL (http/https/ws/wss) without trailing slash."""
    if not isinstance(relay_base_url, str) or not relay_base_url.strip():
        raise ValueError("relay_base_url must be a non-empty URL")
    cleaned = relay_base_url.strip()
    if any(ch.isspace() or ch in ("\r", "\n") for ch in cleaned):
        raise ValueError("relay_base_url must not contain whitespace or control characters")
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https", "ws", "wss"):
        raise ValueError(f"Unsupported relay URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise ValueError(f"relay_base_url missing hostname: {relay_base_url!r}")
    base_path = parsed.path.rstrip("/")
    return urllib.parse.urlunsplit((scheme, parsed.netloc, base_path, "", ""))


def build_room_ws_url(relay_base_url: str, room_id: str, role: str) -> str:
    """Construct the ``RoomRelayDO`` WebSocket URL ``<relay>/room/<room_id>/ws?role=<role>``."""
    if role not in ("host", "guest"):
        raise ValueError(f"role must be 'host' or 'guest', got {role!r}")
    if not validate_room_id(room_id):
        raise ValueError("room_id must match ^[A-Za-z0-9_-]{4,64}$")

    normalized = normalize_relay_base_url(relay_base_url)
    parsed = urllib.parse.urlsplit(normalized)
    ws_scheme = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}[parsed.scheme]
    base_path = parsed.path.rstrip("/")
    ws_path = f"{base_path}/room/{room_id}/ws"
    query = urllib.parse.urlencode({"role": role})
    return urllib.parse.urlunsplit((ws_scheme, parsed.netloc, ws_path, query, ""))


def extract_edopro_frames(buffer: bytes | bytearray | memoryview) -> tuple[list[bytes], bytes]:
    """Split a raw EDOPro TCP stream buffer into complete ``[uint16_le len][body]`` frames.

    Returns ``(frames, remainder)`` where each item in ``frames`` preserves the full
    2-byte length prefix plus ``len`` payload bytes, and ``remainder`` holds any trailing
    incomplete packet bytes.
    """
    view = memoryview(buffer)
    total = len(view)
    offset = 0
    frames: list[bytes] = []

    while total - offset >= 2:
        frame_len = struct.unpack_from("<H", view, offset)[0]
        packet_size = 2 + frame_len
        if total - offset < packet_size:
            break
        frames.append(bytes(view[offset : offset + packet_size]))
        offset += packet_size

    return frames, bytes(view[offset:])


def encode_edopro_frame(body: bytes) -> bytes:
    """Prefix an EDOPro packet body (``[proto][payload...]``) with its ``uint16_le`` length."""
    if len(body) > _EDOPRO_MAX_FRAME_LEN:
        raise ValueError(f"EDOPro frame body exceeds {_EDOPRO_MAX_FRAME_LEN} bytes")
    return struct.pack("<H", len(body)) + body


def _mask_payload(data: bytes, mask_key: bytes) -> bytes:
    n = len(data)
    if n == 0:
        return b""
    repeated = (mask_key * ((n + 3) // 4))[:n]
    masked_int = int.from_bytes(data, "big") ^ int.from_bytes(repeated, "big")
    return masked_int.to_bytes(n, "big")


def _encode_ws_frame(opcode: int, payload: bytes, *, mask: bool = True, fin: bool = True) -> bytes:
    header = bytearray()
    header.append((0x80 if fin else 0x00) | (opcode & 0x0F))
    length = len(payload)
    mask_bit = 0x80 if mask else 0x00

    if length < 126:
        header.append(mask_bit | length)
    elif length <= 0xFFFF:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if mask:
        mask_key = os.urandom(4)
        header.extend(mask_key)
        return bytes(header) + _mask_payload(payload, mask_key)
    return bytes(header) + payload


def _close_socket_quietly(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


class WebSocketClient:
    """Pure-stdlib RFC 6455 WebSocket client supporting ``ws://`` and ``wss://``."""

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
        ssl_context: ssl.SSLContext | None = None,
        max_message_bytes: int = _DEFAULT_MAX_MESSAGE_BYTES,
    ) -> None:
        self.url = url
        self.extra_headers = dict(headers or {})
        self.timeout = float(timeout)
        self.ssl_context = ssl_context
        self.max_message_bytes = int(max_message_bytes)

        self._sock: socket.socket | None = None
        self._rx_buffer = bytearray()
        self._send_lock = threading.Lock()
        self._recv_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._connected = False
        self._closed = False
        self._close_sent = False
        self.close_code: int | None = None
        self.close_reason: str = ""
        self.response_headers: dict[str, str] = {}

    @property
    def connected(self) -> bool:
        with self._state_lock:
            return self._connected and not self._closed

    def __enter__(self) -> WebSocketClient:
        return self.connect()

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def connect(self) -> WebSocketClient:
        """Perform TCP/TLS connect and RFC 6455 HTTP/1.1 Upgrade handshake."""
        parsed = urllib.parse.urlsplit(self.url)
        scheme = parsed.scheme.lower()
        if scheme not in ("ws", "wss"):
            raise WebSocketError(f"Unsupported WebSocket scheme: {parsed.scheme!r}")
        if not parsed.hostname:
            raise WebSocketError(f"WebSocket URL missing host: {self.url!r}")

        hostname = parsed.hostname
        default_port = 443 if scheme == "wss" else 80
        port = parsed.port or default_port
        host_header = f"[{hostname}]" if ":" in hostname else hostname
        if port != default_port:
            host_header = f"{host_header}:{port}"

        request_target = parsed.path or "/"
        if parsed.query:
            request_target = f"{request_target}?{parsed.query}"

        raw_sock = socket.create_connection((hostname, port), timeout=self.timeout)
        sock: socket.socket = raw_sock
        try:
            if scheme == "wss":
                if ssl is None:
                    raise WebSocketError("TLS WebSocket sockets require the desktop Python ssl module")
                ctx = self.ssl_context or ssl.create_default_context()
                sock = ctx.wrap_socket(raw_sock, server_hostname=hostname)
            sock.settimeout(self.timeout)

            sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
            req_lines = [
                f"GET {request_target} HTTP/1.1",
                f"Host: {host_header}",
                "Upgrade: websocket",
                "Connection: Upgrade",
                f"Sec-WebSocket-Key: {sec_key}",
                "Sec-WebSocket-Version: 13",
            ]
            for name, val in self.extra_headers.items():
                if any(ch in str(name) or ch in str(val) for ch in ("\r", "\n")):
                    raise WebSocketError(f"Invalid header newline in {name!r}")
                req_lines.append(f"{name}: {val}")
            req_bytes = ("\r\n".join(req_lines) + "\r\n\r\n").encode("utf-8")
            sock.sendall(req_bytes)

            header_bytes, leftover = self._read_http_header_block(sock)
            self._validate_handshake_response(header_bytes, sec_key)

            with self._state_lock:
                self._sock = sock
                self._rx_buffer = bytearray(leftover)
                self._connected = True
                self._closed = False
                self._close_sent = False
            # Clear handshake timeout so blocking recv() waits unless per-call timeout is set.
            sock.settimeout(None)
            return self
        except Exception:
            _close_socket_quietly(sock)
            if sock is not raw_sock:
                _close_socket_quietly(raw_sock)
            raise

    @staticmethod
    def _read_http_header_block(sock: socket.socket) -> tuple[bytes, bytes]:
        buf = bytearray()
        while True:
            marker = buf.find(b"\r\n\r\n")
            if marker != -1:
                end = marker + 4
                return bytes(buf[:end]), bytes(buf[end:])
            if len(buf) >= _MAX_HTTP_HEADER_BYTES:
                raise WebSocketError("WebSocket upgrade response headers exceeded 64 KiB")
            chunk = sock.recv(4096)
            if not chunk:
                raise WebSocketError("Connection closed during WebSocket upgrade handshake")
            buf.extend(chunk)

    def _validate_handshake_response(self, header_bytes: bytes, sec_key: str) -> None:
        raw_text = header_bytes.decode("iso-8859-1", errors="replace")
        lines = raw_text.split("\r\n")
        status_line = lines[0] if lines else ""
        parts = status_line.split(" ", 2)
        if len(parts) < 2 or not parts[0].startswith("HTTP/"):
            raise WebSocketError(f"Malformed HTTP status line: {status_line!r}")
        try:
            status_code = int(parts[1])
        except ValueError as exc:
            raise WebSocketError(f"Invalid HTTP status code: {status_line!r}") from exc

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line or ":" not in line:
                continue
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
        self.response_headers = headers

        if status_code != 101:
            reason = parts[2] if len(parts) > 2 else ""
            raise WebSocketError(
                f"WebSocket upgrade rejected with HTTP {status_code} {reason}".strip(),
                status_code=status_code,
            )

        if headers.get("upgrade", "").lower() != "websocket":
            raise WebSocketError("Missing or invalid 'Upgrade: websocket' header")
        conn_tokens = {tok.strip().lower() for tok in headers.get("connection", "").split(",")}
        if "upgrade" not in conn_tokens:
            raise WebSocketError("Missing 'Connection: Upgrade' header")

        expected_accept = base64.b64encode(
            hashlib.sha1((sec_key + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected_accept:
            raise WebSocketError("Sec-WebSocket-Accept mismatch")

    def _send_raw_frame(self, opcode: int, payload: bytes) -> None:
        frame = _encode_ws_frame(opcode, payload, mask=True, fin=True)
        with self._send_lock:
            sock = self._sock
            if sock is None or self._closed or not self._connected:
                raise WebSocketError("WebSocket is not connected")
            sock.sendall(frame)

    def send_text(self, text: str) -> None:
        if not isinstance(text, str):
            raise TypeError("text must be a str")
        self._send_raw_frame(OPCODE_TEXT, text.encode("utf-8"))

    def send_json(self, payload: dict[str, Any]) -> None:
        self.send_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))

    def send_binary(self, data: bytes | bytearray | memoryview) -> None:
        self._send_raw_frame(OPCODE_BINARY, bytes(data))

    def send_ping(self, payload: bytes = b"") -> None:
        if len(payload) > 125:
            raise ValueError("WebSocket control frame payload must be <= 125 bytes")
        self._send_raw_frame(OPCODE_PING, payload)

    def _send_pong_best_effort(self, payload: bytes) -> None:
        try:
            self._send_raw_frame(OPCODE_PONG, payload[:125])
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        if n == 0:
            return b""
        while len(self._rx_buffer) < n:
            sock = self._sock
            if sock is None or self._closed:
                raise EOFError("WebSocket closed")
            chunk = sock.recv(max(4096, n - len(self._rx_buffer)))
            if not chunk:
                raise EOFError("WebSocket EOF")
            self._rx_buffer.extend(chunk)
        out = bytes(self._rx_buffer[:n])
        del self._rx_buffer[:n]
        return out

    def _read_single_frame(self) -> tuple[bool, int, bytes]:
        b0, b1 = self._read_exact(2)
        fin = bool(b0 & 0x80)
        rsv = b0 & 0x70
        if rsv != 0:
            raise WebSocketError(f"Unsupported non-zero RSV bits: {rsv:#x}")
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F

        if length == 126:
            (length,) = struct.unpack("!H", self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read_exact(8))

        if opcode >= 0x8:
            if not fin:
                raise WebSocketError("Fragmented WebSocket control frame is illegal")
            if length > 125:
                raise WebSocketError("WebSocket control frame payload exceeds 125 bytes")
        elif length > self.max_message_bytes:
            raise WebSocketError(
                f"WebSocket frame size {length} exceeds max_message_bytes={self.max_message_bytes}"
            )

        mask_key = self._read_exact(4) if masked else b""
        payload = self._read_exact(length)
        if masked:
            payload = _mask_payload(payload, mask_key)
        return fin, opcode, payload

    def recv(self, timeout: float | None = None) -> tuple[int, bytes] | None:
        """Read the next complete data message ``(opcode, bytes)``, or ``None`` on close."""
        with self._recv_lock:
            sock = self._sock
            if sock is None or self._closed:
                return None

            prev_timeout = sock.gettimeout()
            if timeout is not None:
                sock.settimeout(timeout)

            frag_opcode: int | None = None
            frag_chunks: list[bytes] = []
            frag_total = 0

            try:
                while True:
                    try:
                        fin, opcode, payload = self._read_single_frame()
                    except EOFError:
                        self._mark_closed()
                        return None

                    if opcode == OPCODE_PING:
                        self._send_pong_best_effort(payload)
                        continue
                    if opcode == OPCODE_PONG:
                        continue
                    if opcode == OPCODE_CLOSE:
                        code = 1000
                        reason = ""
                        if len(payload) >= 2:
                            (code,) = struct.unpack("!H", payload[:2])
                            reason = payload[2:].decode("utf-8", errors="replace")
                        self.close_code = code
                        self.close_reason = reason
                        self._reply_close_and_shutdown(code)
                        return None

                    if opcode in (OPCODE_TEXT, OPCODE_BINARY):
                        if frag_opcode is not None:
                            raise WebSocketError("Received new data frame before fragmented message ended")
                        if fin:
                            return opcode, payload
                        frag_opcode = opcode
                        frag_chunks = [payload]
                        frag_total = len(payload)
                        continue

                    if opcode == OPCODE_CONT:
                        if frag_opcode is None:
                            raise WebSocketError("Unexpected WebSocket continuation frame")
                        frag_total += len(payload)
                        if frag_total > self.max_message_bytes:
                            raise WebSocketError("Fragmented WebSocket message exceeds max_message_bytes")
                        frag_chunks.append(payload)
                        if fin:
                            return frag_opcode, b"".join(frag_chunks)
                        continue

                    raise WebSocketError(f"Unsupported WebSocket opcode: {opcode:#x}")
            finally:
                if timeout is not None and not self._closed:
                    try:
                        sock.settimeout(prev_timeout)
                    except OSError:
                        pass

    def recv_message(self, timeout: float | None = None) -> str | bytes | None:
        """Convenience wrapper returning ``str`` for text, ``bytes`` for binary, or ``None`` on close."""
        item = self.recv(timeout=timeout)
        if item is None:
            return None
        opcode, payload = item
        if opcode == OPCODE_TEXT:
            return payload.decode("utf-8")
        return payload

    def _mark_closed(self) -> None:
        with self._state_lock:
            self._closed = True
            self._connected = False
            sock = self._sock
            self._sock = None
        _close_socket_quietly(sock)

    def _reply_close_and_shutdown(self, code: int = 1000) -> None:
        with self._state_lock:
            should_send = self._connected and not self._close_sent and self._sock is not None
            self._close_sent = True
            self._closed = True
            self._connected = False
            sock = self._sock
            self._sock = None
        if should_send and sock is not None:
            try:
                frame = _encode_ws_frame(OPCODE_CLOSE, struct.pack("!H", code), mask=True, fin=True)
                with self._send_lock:
                    sock.sendall(frame)
            except OSError:
                pass
        _close_socket_quietly(sock)

    def close(self, code: int = 1000, reason: str = "") -> None:
        """Send an RFC 6455 Close frame (best-effort) and close the underlying socket."""
        with self._state_lock:
            if self._closed and self._sock is None:
                return
            should_send = self._connected and not self._close_sent and self._sock is not None
            self._close_sent = True
            self._closed = True
            self._connected = False
            sock = self._sock
            self._sock = None

        if should_send and sock is not None:
            payload = struct.pack("!H", code) + reason.encode("utf-8")[:123]
            try:
                frame = _encode_ws_frame(OPCODE_CLOSE, payload, mask=True, fin=True)
                with self._send_lock:
                    sock.sendall(frame)
            except OSError:
                pass
        _close_socket_quietly(sock)


class DesktopWsHostBridge:
    """Bridges a local Desktop EDOPro TCP server (``127.0.0.1:<target_port>``) to ``RoomRelayDO`` as ``role=host``."""

    def __init__(
        self,
        relay_base_url: str,
        room_id: str,
        target_port: int,
        *,
        target_host: str = "127.0.0.1",
        on_control_message: Callable[[dict[str, Any]], None] | None = None,
        connect_timeout: float = 10.0,
        tcp_connect_timeout: float = 5.0,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        if not isinstance(target_port, int) or isinstance(target_port, bool) or not (1 <= target_port <= 65535):
            raise ValueError(f"target_port must be 1..65535, got {target_port!r}")
        self.relay_base_url = normalize_relay_base_url(relay_base_url)
        if not validate_room_id(room_id):
            raise ValueError("room_id must match ^[A-Za-z0-9_-]{4,64}$")
        self.room_id = room_id
        self.ws_url = build_room_ws_url(self.relay_base_url, self.room_id, "host")
        self.target_host = target_host
        self.target_port = target_port
        self.on_control_message = on_control_message
        self.connect_timeout = float(connect_timeout)
        self.tcp_connect_timeout = float(tcp_connect_timeout)
        self.ssl_context = ssl_context

        self._ws: WebSocketClient | None = None
        self._tcp_sock: socket.socket | None = None
        self._tcp_lock = threading.Lock()
        self._tcp_send_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ws_thread: threading.Thread | None = None
        self._tcp_thread: threading.Thread | None = None
        self._active = False
        self.last_error: str | None = None
        self.peers: list[str] = []

    def __enter__(self) -> DesktopWsHostBridge:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def is_running(self) -> bool:
        return self._active and not self._stop_event.is_set() and bool(self._ws and self._ws.connected)

    def start(self) -> DesktopWsHostBridge:
        """Connect to the WebSocket relay as ``host`` and start background relay loops."""
        if self._active:
            return self
        self._stop_event.clear()
        self.last_error = None

        ws = WebSocketClient(
            self.ws_url,
            timeout=self.connect_timeout,
            ssl_context=self.ssl_context,
        )
        try:
            ws.connect()
        except Exception as exc:
            self.last_error = str(exc)
            raise

        self._ws = ws
        self._active = True
        with _ACTIVE_BRIDGES_LOCK:
            _ACTIVE_BRIDGES.add(self)

        self._ws_thread = threading.Thread(
            target=self._ws_reader_loop,
            name=f"ws-host-bridge-{self.room_id[:8]}",
            daemon=True,
        )
        self._ws_thread.start()
        return self

    def send_control(self, payload: dict[str, Any]) -> None:
        """Send a JSON control message (e.g. ``pack_manifest``) to the relay."""
        if not isinstance(payload, dict):
            raise TypeError("control payload must be a dict")
        ws = self._ws
        if ws is None or not ws.connected:
            raise WebSocketError("Host bridge WebSocket is not connected")
        ws.send_json(payload)

    def _ensure_tcp_connected(self) -> socket.socket | None:
        with self._tcp_lock:
            if self._stop_event.is_set():
                return None
            if self._tcp_sock is not None:
                return self._tcp_sock
            try:
                tcp_sock = socket.create_connection(
                    (self.target_host, self.target_port),
                    timeout=self.tcp_connect_timeout,
                )
                tcp_sock.settimeout(None)
            except OSError as exc:
                self.last_error = f"Local EDOPro TCP connect failed: {exc}"
                return None
            self._tcp_sock = tcp_sock
            self._tcp_thread = threading.Thread(
                target=self._tcp_reader_loop,
                args=(tcp_sock,),
                name=f"tcp-host-bridge-{self.room_id[:8]}",
                daemon=True,
            )
            self._tcp_thread.start()
            return tcp_sock

    def _close_tcp_socket(self, target_sock: socket.socket | None = None) -> None:
        with self._tcp_lock:
            sock = self._tcp_sock
            if sock is None:
                return
            if target_sock is not None and sock is not target_sock:
                return
            self._tcp_sock = None
        _close_socket_quietly(sock)

    def _tcp_reader_loop(self, tcp_sock: socket.socket) -> None:
        buf = bytearray()
        try:
            while not self._stop_event.is_set():
                chunk = tcp_sock.recv(16384)
                if not chunk:
                    break
                buf.extend(chunk)
                frames, remainder = extract_edopro_frames(buf)
                buf = bytearray(remainder)
                ws = self._ws
                if ws is None or not ws.connected:
                    break
                for frame in frames:
                    ws.send_binary(frame)
        except OSError as exc:
            if not self._stop_event.is_set():
                self.last_error = str(exc)
        finally:
            self._close_tcp_socket(tcp_sock)

    def _ws_reader_loop(self) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            while not self._stop_event.is_set():
                msg = ws.recv()
                if msg is None:
                    break
                opcode, payload = msg
                if opcode == OPCODE_BINARY:
                    tcp_sock = self._ensure_tcp_connected()
                    if tcp_sock is None:
                        continue
                    try:
                        with self._tcp_send_lock:
                            tcp_sock.sendall(payload)
                    except OSError as exc:
                        self.last_error = str(exc)
                        self._close_tcp_socket(tcp_sock)
                elif opcode == OPCODE_TEXT:
                    self._handle_text_message(payload.decode("utf-8", errors="replace"))
        except OSError as exc:
            if not self._stop_event.is_set():
                self.last_error = str(exc)
        finally:
            self._active = False
            self._close_tcp_socket()
            ws.close()

    def _handle_text_message(self, raw_text: str) -> None:
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return

        msg_type = msg.get("type")
        if isinstance(msg.get("peers"), list):
            self.peers = [str(p) for p in msg["peers"]]

        if msg_type == "peer_joined" and msg.get("role") == "guest":
            self._ensure_tcp_connected()
        elif msg_type == "peer_left" and msg.get("role") == "guest":
            guests = [p for p in self.peers if p != "host"]
            if not guests:
                self._close_tcp_socket()

        if self.on_control_message is not None:
            try:
                self.on_control_message(msg)
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        return {
            "active": self.is_running(),
            "role": "host",
            "room_id": self.room_id,
            "relay_url": self.relay_base_url,
            "ws_url": self.ws_url,
            "target_host": self.target_host,
            "target_port": self.target_port,
            "peers": list(self.peers),
            "last_error": self.last_error,
        }

    def stop(self) -> dict[str, Any]:
        """Close the WebSocket, any local TCP bridge socket, and join background threads."""
        was_active = self._active
        self._stop_event.set()
        self._active = False

        ws = self._ws
        if ws is not None:
            ws.close()
        self._close_tcp_socket()

        current = threading.current_thread()
        for thread in (self._ws_thread, self._tcp_thread):
            if thread is not None and thread.is_alive() and thread is not current:
                thread.join(timeout=1.5)

        self._ws_thread = None
        self._tcp_thread = None
        self._ws = None
        with _ACTIVE_BRIDGES_LOCK:
            _ACTIVE_BRIDGES.discard(self)
        return {"ok": True, "was_active": was_active}


class DesktopWsGuestBridge:
    """Connects as a WebSocket ``guest`` and exposes ``127.0.0.1:<listen_port>`` for Desktop EDOPro."""

    def __init__(
        self,
        relay_base_url: str,
        room_id: str,
        *,
        listen_host: str = "127.0.0.1",
        listen_port: int = 0,
        on_control_message: Callable[[dict[str, Any]], None] | None = None,
        connect_timeout: float = 10.0,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        if not isinstance(listen_port, int) or isinstance(listen_port, bool) or not (0 <= listen_port <= 65535):
            raise ValueError(f"listen_port must be 0..65535, got {listen_port!r}")
        self.relay_base_url = normalize_relay_base_url(relay_base_url)
        if not validate_room_id(room_id):
            raise ValueError("room_id must match ^[A-Za-z0-9_-]{4,64}$")
        self.room_id = room_id
        self.ws_url = build_room_ws_url(self.relay_base_url, self.room_id, "guest")
        self.listen_host = listen_host
        self.requested_listen_port = listen_port
        self.listen_port: int = 0
        self.on_control_message = on_control_message
        self.connect_timeout = float(connect_timeout)
        self.ssl_context = ssl_context

        self._ws: WebSocketClient | None = None
        self._server_sock: socket.socket | None = None
        self._client_sock: socket.socket | None = None
        self._client_lock = threading.Lock()
        self._client_send_lock = threading.Lock()
        self._pending_downstream: collections.deque[bytes] = collections.deque(maxlen=256)
        self._stop_event = threading.Event()
        self._ws_thread: threading.Thread | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_thread: threading.Thread | None = None
        self._active = False
        self.last_error: str | None = None
        self.peers: list[str] = []

    def __enter__(self) -> DesktopWsGuestBridge:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    @property
    def port(self) -> int:
        return self.listen_port

    def is_running(self) -> bool:
        return (
            self._active
            and not self._stop_event.is_set()
            and bool(self._ws and self._ws.connected)
            and self._server_sock is not None
        )

    def start(self) -> DesktopWsGuestBridge:
        """Connect to the relay as ``guest`` and bind the local loopback TCP listener."""
        if self._active:
            return self
        self._stop_event.clear()
        self.last_error = None

        ws = WebSocketClient(
            self.ws_url,
            timeout=self.connect_timeout,
            ssl_context=self.ssl_context,
        )
        server_sock: socket.socket | None = None
        try:
            ws.connect()
            server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server_sock.bind((self.listen_host, self.requested_listen_port))
            server_sock.listen(4)
            self.listen_port = int(server_sock.getsockname()[1])
        except Exception as exc:
            self.last_error = str(exc)
            ws.close()
            _close_socket_quietly(server_sock)
            raise

        self._ws = ws
        self._server_sock = server_sock
        self._active = True
        with _ACTIVE_BRIDGES_LOCK:
            _ACTIVE_BRIDGES.add(self)

        self._ws_thread = threading.Thread(
            target=self._ws_reader_loop,
            name=f"ws-guest-bridge-{self.room_id[:8]}",
            daemon=True,
        )
        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            name=f"tcp-guest-accept-{self.room_id[:8]}",
            daemon=True,
        )
        self._ws_thread.start()
        self._accept_thread.start()
        return self

    def send_control(self, payload: dict[str, Any]) -> None:
        """Send a JSON control message (e.g. ``pack_trust_ack``) to the relay."""
        if not isinstance(payload, dict):
            raise TypeError("control payload must be a dict")
        ws = self._ws
        if ws is None or not ws.connected:
            raise WebSocketError("Guest bridge WebSocket is not connected")
        ws.send_json(payload)

    def _close_client_socket(self, target_sock: socket.socket | None = None) -> None:
        with self._client_lock:
            sock = self._client_sock
            if sock is None:
                return
            if target_sock is not None and sock is not target_sock:
                return
            self._client_sock = None
        _close_socket_quietly(sock)

    def _accept_loop(self) -> None:
        server_sock = self._server_sock
        if server_sock is None:
            return
        while not self._stop_event.is_set():
            try:
                client_sock, _addr = server_sock.accept()
            except OSError:
                break
            client_sock.settimeout(None)
            old_sock: socket.socket | None = None
            with self._client_send_lock:
                with self._client_lock:
                    old_sock = self._client_sock
                    self._client_sock = client_sock
                    buffered = list(self._pending_downstream)
                    self._pending_downstream.clear()
                _close_socket_quietly(old_sock)

                if buffered:
                    try:
                        for packet in buffered:
                            client_sock.sendall(packet)
                    except OSError as exc:
                        self.last_error = str(exc)
                        self._close_client_socket(client_sock)
                        continue

            self._client_thread = threading.Thread(
                target=self._tcp_client_reader_loop,
                args=(client_sock,),
                name=f"tcp-guest-client-{self.room_id[:8]}",
                daemon=True,
            )
            self._client_thread.start()

    def _tcp_client_reader_loop(self, client_sock: socket.socket) -> None:
        buf = bytearray()
        try:
            while not self._stop_event.is_set():
                chunk = client_sock.recv(16384)
                if not chunk:
                    break
                buf.extend(chunk)
                frames, remainder = extract_edopro_frames(buf)
                buf = bytearray(remainder)
                ws = self._ws
                if ws is None or not ws.connected:
                    break
                for frame in frames:
                    ws.send_binary(frame)
        except OSError as exc:
            if not self._stop_event.is_set():
                self.last_error = str(exc)
        finally:
            self._close_client_socket(client_sock)

    def _ws_reader_loop(self) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            while not self._stop_event.is_set():
                msg = ws.recv()
                if msg is None:
                    break
                opcode, payload = msg
                if opcode == OPCODE_BINARY:
                    with self._client_send_lock:
                        with self._client_lock:
                            client_sock = self._client_sock
                            if client_sock is None:
                                self._pending_downstream.append(payload)
                                continue
                        try:
                            client_sock.sendall(payload)
                        except OSError as exc:
                            self.last_error = str(exc)
                            self._close_client_socket(client_sock)
                elif opcode == OPCODE_TEXT:
                    self._handle_text_message(payload.decode("utf-8", errors="replace"))
        except OSError as exc:
            if not self._stop_event.is_set():
                self.last_error = str(exc)
        finally:
            self._active = False
            self._close_client_socket()
            _close_socket_quietly(self._server_sock)
            ws.close()

    def _handle_text_message(self, raw_text: str) -> None:
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        if isinstance(msg.get("peers"), list):
            self.peers = [str(p) for p in msg["peers"]]
        if self.on_control_message is not None:
            try:
                self.on_control_message(msg)
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        return {
            "active": self.is_running(),
            "role": "guest",
            "room_id": self.room_id,
            "relay_url": self.relay_base_url,
            "ws_url": self.ws_url,
            "host": self.listen_host,
            "port": self.listen_port,
            "listen": f"{self.listen_host}:{self.listen_port}" if self.listen_port else None,
            "peers": list(self.peers),
            "last_error": self.last_error,
        }

    def stop(self) -> dict[str, Any]:
        """Close the WebSocket, TCP listener, connected client socket, and join threads."""
        was_active = self._active
        self._stop_event.set()
        self._active = False

        ws = self._ws
        if ws is not None:
            ws.close()
        server_sock = self._server_sock
        self._server_sock = None
        _close_socket_quietly(server_sock)
        self._close_client_socket()

        current = threading.current_thread()
        for thread in (self._ws_thread, self._accept_thread, self._client_thread):
            if thread is not None and thread.is_alive() and thread is not current:
                thread.join(timeout=1.5)

        self._ws_thread = None
        self._accept_thread = None
        self._client_thread = None
        self._ws = None
        self.listen_port = 0
        with _ACTIVE_BRIDGES_LOCK:
            _ACTIVE_BRIDGES.discard(self)
        return {"ok": True, "was_active": was_active}


__all__ = [
    "OPCODE_BINARY",
    "OPCODE_CLOSE",
    "OPCODE_CONT",
    "OPCODE_PING",
    "OPCODE_PONG",
    "OPCODE_TEXT",
    "DesktopWsGuestBridge",
    "DesktopWsHostBridge",
    "WebSocketClient",
    "WebSocketError",
    "build_room_ws_url",
    "encode_edopro_frame",
    "extract_edopro_frames",
    "generate_room_id",
    "normalize_relay_base_url",
    "validate_room_id",
]
