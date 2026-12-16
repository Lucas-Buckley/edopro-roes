"""End-to-end tests for pure-stdlib WebSocket cross-play bridges and room_host.py integration."""

from __future__ import annotations

import base64
import hashlib
import json
import queue
import re
import socket
import socketserver
import struct
import sys
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.net.room_host import (
    ROOM_CODE_PREFIX,
    RoomHostManager,
    decode_room_code,
    encode_room_code,
    host_room,
    join_crossplay_room,
)
from studio.net.ws_room_bridge import (
    OPCODE_BINARY,
    OPCODE_CLOSE,
    OPCODE_CONT,
    OPCODE_PING,
    OPCODE_PONG,
    OPCODE_TEXT,
    WS_GUID,
    DesktopWsGuestBridge,
    DesktopWsHostBridge,
    WebSocketClient,
    WebSocketError,
    build_room_ws_url,
    encode_edopro_frame,
    extract_edopro_frames,
    _encode_ws_frame,
    _mask_payload,
)

_ROOM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _read_exact_from_sock(sock: socket.socket, rx_buf: bytearray, n: int) -> bytes:
    while len(rx_buf) < n:
        chunk = sock.recv(max(4096, n - len(rx_buf)))
        if not chunk:
            raise EOFError("Client socket closed")
        rx_buf.extend(chunk)
    out = bytes(rx_buf[:n])
    del rx_buf[:n]
    return out


def _read_client_ws_frame(sock: socket.socket, rx_buf: bytearray) -> tuple[bool, int, bytes]:
    b0, b1 = _read_exact_from_sock(sock, rx_buf, 2)
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _read_exact_from_sock(sock, rx_buf, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _read_exact_from_sock(sock, rx_buf, 8))
    mask_key = _read_exact_from_sock(sock, rx_buf, 4) if masked else b""
    payload = _read_exact_from_sock(sock, rx_buf, length)
    if masked:
        payload = _mask_payload(payload, mask_key)
    return fin, opcode, payload


class _MockRelayPeer:
    def __init__(self, sock: socket.socket, room_id: str, role: str, peer_id: str) -> None:
        self.sock = sock
        self.room_id = room_id
        self.role = role
        self.peer_id = peer_id
        self.send_lock = threading.Lock()
        self.closed = False

    def send_frame(self, opcode: int, payload: bytes, *, fin: bool = True) -> None:
        raw = _encode_ws_frame(opcode, payload, mask=False, fin=fin)
        with self.send_lock:
            if self.closed:
                return
            try:
                self.sock.sendall(raw)
            except OSError:
                self.closed = True

    def send_json(self, obj: dict[str, Any]) -> None:
        self.send_frame(OPCODE_TEXT, json.dumps(obj, separators=(",", ":")).encode("utf-8"))

    def send_binary(self, data: bytes) -> None:
        self.send_frame(OPCODE_BINARY, data)

    def close(self, code: int = 1000) -> None:
        with self.send_lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.sock.sendall(_encode_ws_frame(OPCODE_CLOSE, struct.pack("!H", code), mask=False))
            except OSError:
                pass
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class _RoomRelayState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rooms: dict[str, dict[str, _MockRelayPeer]] = {}
        self.next_seq: dict[str, int] = {}

    def register(
        self, room_id: str, role: str, sock: socket.socket
    ) -> tuple[_MockRelayPeer | None, int, str, dict[str, Any] | None, list[_MockRelayPeer], dict[str, Any] | None]:
        with self.lock:
            peers = self.rooms.setdefault(room_id, {})
            if role == "host" and "host" in peers:
                return None, 409, "host_already_connected", None, [], None
            if len(peers) >= 6:
                return None, 409, "room_full", None, [], None
            if role == "host":
                peer_id = "host"
            else:
                seq = self.next_seq.get(room_id, 0) + 1
                self.next_seq[room_id] = seq
                peer_id = f"guest-{seq}"
            peer = _MockRelayPeer(sock, room_id, role, peer_id)
            peers[peer_id] = peer
            peer_ids = list(peers.keys())
            host_connected = "host" in peers
            others = [p for pid, p in peers.items() if pid != peer_id]

        welcome = {
            "type": "room_welcome",
            "role": role,
            "peerId": peer_id,
            "roomId": room_id,
            "hostConnected": host_connected,
            "peers": peer_ids,
        }
        join_notice = {
            "type": "peer_joined",
            "fromRole": "server",
            "role": role,
            "peerId": peer_id,
            "hostConnected": host_connected,
            "peers": peer_ids,
        }
        return peer, 101, "ok", welcome, others, join_notice

    def unregister(self, peer: _MockRelayPeer) -> None:
        with self.lock:
            peers = self.rooms.get(peer.room_id)
            if not peers or peer.peer_id not in peers:
                return
            del peers[peer.peer_id]
            peer_ids = list(peers.keys())
            host_connected = "host" in peers
            others = list(peers.values())
            if not peers:
                del self.rooms[peer.room_id]

        leave_notice = {
            "type": "peer_left",
            "fromRole": "server",
            "role": peer.role,
            "peerId": peer.peer_id,
            "hostConnected": host_connected,
            "peers": peer_ids,
        }
        for other in others:
            other.send_json(leave_notice)

    def relay_binary(self, sender: _MockRelayPeer, data: bytes) -> None:
        with self.lock:
            peers = self.rooms.get(sender.room_id, {})
            if sender.role == "guest":
                host = peers.get("host")
                targets = [host] if host is not None else []
            else:
                targets = [p for p in peers.values() if p.role == "guest"]
        for target in targets:
            target.send_binary(data)

    def relay_json(self, sender: _MockRelayPeer, raw_text: str) -> None:
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            sender.send_json({"type": "error", "error": "invalid_json"})
            return
        if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
            sender.send_json({"type": "error", "error": "invalid_message"})
            return
        if msg["type"] == "ping":
            sender.send_json({"type": "pong", "ts": int(time.time() * 1000)})
            return

        stamped = {**msg, "fromRole": sender.role, "peerId": sender.peer_id}
        target_id = msg.get("targetPeerId")
        with self.lock:
            peers = self.rooms.get(sender.room_id, {})
            if isinstance(target_id, str):
                target = peers.get(target_id)
                if target is None or target.peer_id == sender.peer_id:
                    sender.send_json(
                        {"type": "error", "error": "target_peer_not_found", "targetPeerId": target_id}
                    )
                    return
                targets = [target]
            elif sender.role == "guest":
                host = peers.get("host")
                targets = [host] if host is not None else []
            else:
                targets = [p for p in peers.values() if p.role == "guest"]
        for target in targets:
            target.send_json(stamped)


class _MockRelayTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int]) -> None:
        self.relay_state = _RoomRelayState()
        super().__init__(server_address, _MockRelayHandler)

    @property
    def base_url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"


class _MockRelayHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock: socket.socket = self.request
        rx_buf = bytearray()
        while True:
            idx = rx_buf.find(b"\r\n\r\n")
            if idx != -1:
                break
            chunk = sock.recv(4096)
            if not chunk:
                return
            rx_buf.extend(chunk)
        header_end = idx + 4
        raw_headers = bytes(rx_buf[:header_end]).decode("iso-8859-1")
        del rx_buf[:header_end]

        lines = raw_headers.split("\r\n")
        req_parts = lines[0].split(" ")
        if len(req_parts) < 2:
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return
        parsed = urllib.parse.urlsplit(req_parts[1])
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        match = re.match(r"^/room/([^/]+)/ws$", parsed.path)
        if not match or not _ROOM_ID_RE.match(match.group(1)):
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return
        room_id = match.group(1)
        params = urllib.parse.parse_qs(parsed.query)
        role = (params.get("role") or [""])[0]
        if role not in ("host", "guest"):
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return
        if headers.get("upgrade", "").lower() != "websocket" or "sec-websocket-key" not in headers:
            sock.sendall(b"HTTP/1.1 426 Upgrade Required\r\nContent-Length: 0\r\n\r\n")
            return

        state: _RoomRelayState = self.server.relay_state  # type: ignore[attr-defined]
        peer, status, err_msg, welcome, others, join_notice = state.register(room_id, role, sock)
        if peer is None:
            body = json.dumps({"error": err_msg}).encode("utf-8")
            sock.sendall(
                (
                    f"HTTP/1.1 {status} Conflict\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode("ascii")
                + body
            )
            return

        accept_key = base64.b64encode(
            hashlib.sha1((headers["sec-websocket-key"] + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        with peer.send_lock:
            sock.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept_key}\r\n\r\n"
                ).encode("ascii")
            )
        if welcome is not None:
            peer.send_json(welcome)
        if join_notice is not None:
            for other in others:
                other.send_json(join_notice)

        frag_opcode: int | None = None
        frag_chunks: list[bytes] = []
        try:
            while True:
                fin, opcode, payload = _read_client_ws_frame(sock, rx_buf)
                if opcode == OPCODE_PING:
                    peer.send_frame(OPCODE_PONG, payload)
                elif opcode == OPCODE_PONG:
                    continue
                elif opcode == OPCODE_CLOSE:
                    peer.close(1000)
                    break
                elif opcode in (OPCODE_TEXT, OPCODE_BINARY):
                    if fin:
                        if opcode == OPCODE_BINARY:
                            state.relay_binary(peer, payload)
                        else:
                            state.relay_json(peer, payload.decode("utf-8"))
                    else:
                        frag_opcode = opcode
                        frag_chunks = [payload]
                elif opcode == OPCODE_CONT and frag_opcode is not None:
                    frag_chunks.append(payload)
                    if fin:
                        full = b"".join(frag_chunks)
                        done_op = frag_opcode
                        frag_opcode = None
                        frag_chunks = []
                        if done_op == OPCODE_BINARY:
                            state.relay_binary(peer, full)
                        else:
                            state.relay_json(peer, full.decode("utf-8"))
        except (EOFError, OSError):
            pass
        finally:
            state.unregister(peer)


class _MockNetServerSession:
    """Simulates a local Desktop EDOPro NetServer accepting a TCP connection and exchanging framed packets."""

    def __init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(4)
        self.port = int(self._listener.getsockname()[1])

        self.received_frames: list[bytes] = []
        self.connected_event = threading.Event()
        self.client_sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._listener.accept()
            except OSError:
                break
            self.client_sock = conn
            self.connected_event.set()
            buf = bytearray()
            try:
                while not self._stop.is_set():
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    frames, rem = extract_edopro_frames(buf)
                    buf = bytearray(rem)
                    self.received_frames.extend(frames)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def close(self) -> None:
        self._stop.set()
        for s in (self._listener, self.client_sock):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass


def _wait_until(predicate: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


class TestWebSocketClientAndFraming(unittest.TestCase):
    """Unit tests for EDOPro frame splitting and RFC 6455 WebSocketClient edge cases."""

    def test_extract_edopro_frames_split_and_batched(self) -> None:
        pkt1 = encode_edopro_frame(b"\x10\x01\x02\x03")
        pkt2 = encode_edopro_frame(b"\x12" + b"\xab" * 300)
        pkt3 = encode_edopro_frame(b"\x81\xff")

        # Partial header (1 byte)
        frames, rem = extract_edopro_frames(pkt1[:1])
        self.assertEqual(frames, [])
        self.assertEqual(rem, pkt1[:1])

        # Partial body + batched next frames
        stream = pkt1 + pkt2 + pkt3[:-1]
        frames, rem = extract_edopro_frames(stream)
        self.assertEqual(frames, [pkt1, pkt2])
        self.assertEqual(rem, pkt3[:-1])

        # Feed final byte
        frames2, rem2 = extract_edopro_frames(rem + pkt3[-1:])
        self.assertEqual(frames2, [pkt3])
        self.assertEqual(rem2, b"")

    def test_websocket_fragmented_frames_ping_pong_and_duplicate_host_409(self) -> None:
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        host_ws = WebSocketClient(build_room_ws_url(relay.base_url, "frag_room_01", "host")).connect()
        self.addCleanup(host_ws.close)

        welcome = json.loads(host_ws.recv_message(timeout=3.0))  # type: ignore[arg-type]
        self.assertEqual(welcome["type"], "room_welcome")
        self.assertEqual(welcome["peerId"], "host")

        # Duplicate host returns HTTP 409
        with self.assertRaises(WebSocketError) as dup_ctx:
            WebSocketClient(build_room_ws_url(relay.base_url, "frag_room_01", "host")).connect()
        self.assertEqual(dup_ctx.exception.status_code, 409)

        # Guest connects and sends a fragmented binary frame + ping
        guest_ws = WebSocketClient(build_room_ws_url(relay.base_url, "frag_room_01", "guest")).connect()
        self.addCleanup(guest_ws.close)
        _ = guest_ws.recv_message(timeout=3.0)  # guest welcome
        _ = host_ws.recv_message(timeout=3.0)  # host peer_joined

        # Ping/pong works without raising or leaking into recv()
        guest_ws.send_ping(b"hb")
        payload_part1 = b"\x04\x00\x10"
        payload_part2 = b"\x22\x33"
        guest_ws._send_raw_frame  # sanity attribute exists
        assert guest_ws._sock is not None
        with guest_ws._send_lock:
            guest_ws._sock.sendall(_encode_ws_frame(OPCODE_BINARY, payload_part1, mask=True, fin=False))
            guest_ws._sock.sendall(_encode_ws_frame(OPCODE_CONT, payload_part2, mask=True, fin=True))

        msg = host_ws.recv(timeout=3.0)
        self.assertEqual(msg, (OPCODE_BINARY, payload_part1 + payload_part2))


class TestCrossplayWebSocketBridges(unittest.TestCase):
    """Integration tests for DesktopWsHostBridge, DesktopWsGuestBridge, and room_host.py."""

    def test_1_host_bridge_split_batched_packets_and_pack_manifest_control(self) -> None:
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        net_server = _MockNetServerSession()
        self.addCleanup(net_server.close)

        room_id = "crossplay_host_01"
        host_control_msgs: queue.Queue[dict[str, Any]] = queue.Queue()

        host_bridge = DesktopWsHostBridge(
            relay.base_url,
            room_id,
            net_server.port,
            on_control_message=host_control_msgs.put,
        ).start()
        self.addCleanup(host_bridge.stop)

        # Wait for host room_welcome
        self.assertTrue(_wait_until(lambda: not host_control_msgs.empty()))
        welcome = host_control_msgs.get_nowait()
        self.assertEqual(welcome["type"], "room_welcome")

        # Fake Web Guest connects
        fake_web_guest = WebSocketClient(build_room_ws_url(relay.base_url, room_id, "guest")).connect()
        self.addCleanup(fake_web_guest.close)
        guest_welcome = json.loads(fake_web_guest.recv_message(timeout=3.0))  # type: ignore[arg-type]
        self.assertEqual(guest_welcome["type"], "room_welcome")
        self.assertEqual(guest_welcome["peerId"], "guest-1")

        # Host bridge sees peer_joined and opens TCP connection to NetServer
        self.assertTrue(net_server.connected_event.wait(timeout=3.0))
        assert net_server.client_sock is not None

        # A) Split STOC packet from NetServer across 3 TCP chunks -> single complete WS binary frame
        stoc_split = encode_edopro_frame(b"\x81" + b"\x42" * 120)
        net_server.client_sock.sendall(stoc_split[:1])
        time.sleep(0.015)
        net_server.client_sock.sendall(stoc_split[1:50])
        time.sleep(0.015)
        net_server.client_sock.sendall(stoc_split[50:])

        got_split = fake_web_guest.recv(timeout=3.0)
        self.assertEqual(got_split, (OPCODE_BINARY, stoc_split))

        # B) Batched STOC packets in one TCP write -> 3 distinct complete WS binary frames
        stoc_b1 = encode_edopro_frame(b"\x14\x01\x02")
        stoc_b2 = encode_edopro_frame(b"\x15\x03\x04\x05\x06")
        stoc_b3 = encode_edopro_frame(b"\x16" + b"\x99" * 40)
        net_server.client_sock.sendall(stoc_b1 + stoc_b2 + stoc_b3)

        self.assertEqual(fake_web_guest.recv(timeout=3.0), (OPCODE_BINARY, stoc_b1))
        self.assertEqual(fake_web_guest.recv(timeout=3.0), (OPCODE_BINARY, stoc_b2))
        self.assertEqual(fake_web_guest.recv(timeout=3.0), (OPCODE_BINARY, stoc_b3))

        # C) Fake Web Guest sends CTOS binary frames -> NetServer receives complete frames
        ctos_1 = encode_edopro_frame(b"\x10\xaa\xbb\xcc")
        ctos_2 = encode_edopro_frame(b"\x11\x00\x01\x02\x03\x04")
        fake_web_guest.send_binary(ctos_1)
        fake_web_guest.send_binary(ctos_2)

        self.assertTrue(_wait_until(lambda: len(net_server.received_frames) >= 2))
        self.assertEqual(net_server.received_frames[:2], [ctos_1, ctos_2])

        # D) JSON pack_manifest / pack_trust_ack control round-trip
        host_bridge.send_control(
            {
                "type": "pack_manifest",
                "required_packs": [{"pack_key": "alice/roes-pack", "compat_sha256": "a" * 64}],
            }
        )
        guest_manifest = json.loads(fake_web_guest.recv_message(timeout=3.0))  # type: ignore[arg-type]
        self.assertEqual(guest_manifest["type"], "pack_manifest")
        self.assertEqual(guest_manifest["fromRole"], "host")
        self.assertEqual(guest_manifest["required_packs"][0]["pack_key"], "alice/roes-pack")

        fake_web_guest.send_json({"type": "pack_trust_ack", "accepted": True, "pack_key": "alice/roes-pack"})

        ack_msg: dict[str, Any] | None = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            try:
                candidate = host_control_msgs.get(timeout=0.1)
            except queue.Empty:
                continue
            if candidate.get("type") == "pack_trust_ack":
                ack_msg = candidate
                break
        self.assertIsNotNone(ack_msg)
        assert ack_msg is not None
        self.assertTrue(ack_msg["accepted"])
        self.assertEqual(ack_msg["fromRole"], "guest")
        self.assertEqual(ack_msg["peerId"], "guest-1")

    def test_2_guest_bridge_desktop_tcp_client_to_browser_mock_host(self) -> None:
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        room_id = "crossplay_guest_02"
        browser_host = WebSocketClient(build_room_ws_url(relay.base_url, room_id, "host")).connect()
        self.addCleanup(browser_host.close)
        _ = browser_host.recv_message(timeout=3.0)  # room_welcome

        guest_control_msgs: queue.Queue[dict[str, Any]] = queue.Queue()
        guest_bridge = DesktopWsGuestBridge(
            relay.base_url,
            room_id,
            listen_port=0,
            on_control_message=guest_control_msgs.put,
        ).start()
        self.addCleanup(guest_bridge.stop)
        self.assertGreater(guest_bridge.listen_port, 0)

        joined_notice = json.loads(browser_host.recv_message(timeout=3.0))  # type: ignore[arg-type]
        self.assertEqual(joined_notice["type"], "peer_joined")

        # Mock Desktop EDOPro client connects to 127.0.0.1:<bridge_port>
        with socket.create_connection(("127.0.0.1", guest_bridge.listen_port), timeout=5.0) as tcp_client:
            ctos_1 = encode_edopro_frame(b"\x10\x05\x06\x07")
            ctos_2 = encode_edopro_frame(b"\x13" + b"\x55" * 70)

            # Send split + batched CTOS frames over local TCP socket
            tcp_client.sendall(ctos_1[:2])
            time.sleep(0.015)
            tcp_client.sendall(ctos_1[2:] + ctos_2)

            self.assertEqual(browser_host.recv(timeout=3.0), (OPCODE_BINARY, ctos_1))
            self.assertEqual(browser_host.recv(timeout=3.0), (OPCODE_BINARY, ctos_2))

            # Browser host sends STOC frames -> Desktop TCP client receives exact wire bytes
            stoc_1 = encode_edopro_frame(b"\x81\x00\x01\x02")
            stoc_2 = encode_edopro_frame(b"\x82" + b"\x77" * 90)
            browser_host.send_binary(stoc_1)
            browser_host.send_binary(stoc_2)

            expected = stoc_1 + stoc_2
            received = bytearray()
            while len(received) < len(expected):
                chunk = tcp_client.recv(len(expected) - len(received))
                self.assertTrue(chunk, "Unexpected EOF from guest bridge")
                received.extend(chunk)
            self.assertEqual(bytes(received), expected)

        # Control round-trip on guest bridge too
        browser_host.send_json({"type": "pack_manifest", "pack_key": "bob/browser-pack"})
        manifest = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            try:
                item = guest_control_msgs.get(timeout=0.1)
            except queue.Empty:
                continue
            if item.get("type") == "pack_manifest":
                manifest = item
                break
        self.assertIsNotNone(manifest)
        assert manifest is not None
        self.assertEqual(manifest["pack_key"], "bob/browser-pack")

        guest_bridge.send_control({"type": "pack_trust_ack", "accepted": True})
        ack = json.loads(browser_host.recv_message(timeout=3.0))  # type: ignore[arg-type]
        self.assertEqual(ack["type"], "pack_trust_ack")
        self.assertTrue(ack["accepted"])

    def test_3_room_host_codes_web_relay_roundtrip_join_and_offline_fallback(self) -> None:
        # 1) Backward compatibility with legacy + Iroh codes
        legacy_payload = {
            "host": "192.168.1.50",
            "port": 7911,
            "room_name": "Classic LAN",
            "room_password": "pw",
            "host_creator_id": "alice",
            "host_display_name": "Alice",
            "transport_hint": "lan",
            "required_packs": [],
        }
        legacy_decoded = decode_room_code(encode_room_code(legacy_payload))
        self.assertEqual(legacy_decoded, legacy_payload)
        self.assertNotIn("web_relay", legacy_decoded)

        iroh_payload = {
            **legacy_payload,
            "transport_hint": "p2p_iroh",
            "p2p_ticket": "edpt1_backward_compat_ticket",
        }
        iroh_decoded = decode_room_code(encode_room_code(iroh_payload))
        self.assertEqual(iroh_decoded, iroh_payload)

        # 2) web_relay field round-trip + invalid rejection
        crossplay_payload = {
            **legacy_payload,
            "web_relay": {
                "relay_url": "https://edge.example/v1",
                "room_id": "AbCdEf12_3456-Xy",
            },
        }
        code = encode_room_code(crossplay_payload)
        self.assertTrue(code.startswith(ROOM_CODE_PREFIX))
        self.assertEqual(decode_room_code(code), crossplay_payload)

        with self.assertRaises(ValueError):
            encode_room_code({**legacy_payload, "web_relay": {"relay_url": "https://x.test", "room_id": "bad"}})

        # 3) Live host_room + join_crossplay_room end-to-end
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        net_server = _MockNetServerSession()
        self.addCleanup(net_server.close)

        hosted = host_room(
            port=net_server.port,
            room_name="Cross-Play Arena",
            try_upnp=False,
            use_p2p_tunnel=False,
            web_relay_url=relay.base_url,
        )
        mgr: RoomHostManager = hosted["manager"]
        self.addCleanup(mgr.stop)

        self.assertTrue(hosted["active"])
        wc = hosted["web_crossplay"]
        self.assertTrue(wc["enabled"])
        self.assertEqual(wc["status"], "connected")
        self.assertEqual(len(wc["room_id"]), 16)
        self.assertEqual(wc["relay_url"], relay.base_url)
        self.assertIsNone(wc["error"])

        decoded_hosted = decode_room_code(hosted["room_code"])
        self.assertEqual(
            decoded_hosted["web_relay"],
            {"relay_url": relay.base_url, "room_id": wc["room_id"]},
        )

        joined = join_crossplay_room(hosted["room_code"])
        self.addCleanup(joined["bridge"].stop)
        self.assertTrue(joined["ok"])
        self.assertEqual(joined["host"], "127.0.0.1")
        self.assertGreater(joined["port"], 0)
        self.assertTrue(net_server.connected_event.wait(timeout=3.0))

        sample_pkt = encode_edopro_frame(b"\x10\xde\xad\xbe\xef")
        with socket.create_connection((joined["host"], joined["port"]), timeout=3.0) as tcp_client:
            tcp_client.sendall(sample_pkt)
            self.assertTrue(_wait_until(lambda: len(net_server.received_frames) >= 1))
            self.assertEqual(net_server.received_frames[0], sample_pkt)

        stop_res = mgr.stop()
        self.assertTrue(stop_res["ws_bridge_stopped"])

        # 4) Offline / unreachable relay fallback must NOT fail room hosting
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        closed_port = int(probe.getsockname()[1])
        probe.close()

        offline_hosted = host_room(
            port=net_server.port,
            room_name="Fallback Room",
            try_upnp=False,
            use_p2p_tunnel=False,
            web_relay_url=f"http://127.0.0.1:{closed_port}",
            web_relay_timeout=0.5,
        )
        offline_mgr: RoomHostManager = offline_hosted["manager"]
        self.addCleanup(offline_mgr.stop)

        self.assertTrue(offline_hosted["active"])
        self.assertIsNone(offline_hosted["ws_host_bridge"])
        offline_wc = offline_hosted["web_crossplay"]
        self.assertTrue(offline_wc["enabled"])
        self.assertEqual(offline_wc["status"], "error")
        self.assertTrue(offline_wc["error"])
        decoded_offline = decode_room_code(offline_hosted["room_code"])
        self.assertNotIn("web_relay", decoded_offline)


if __name__ == "__main__":
    unittest.main()
