"""End-to-end tests for the bundled Rust `edopro-tunnel` P2P TCP tunnel, settings, HTTP API, and CLI."""

from __future__ import annotations

import json
import os
import socket
import socketserver
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from studio import cli
from studio.core.sync_engine import get_settings, update_settings
from studio.net.p2p_tunnel import (
    P2PTunnelJoinManager,
    detect_p2p_tunnel_status,
    find_tunnel_binary,
)
from studio.net.room_host import (
    RoomHostManager,
    decode_room_code,
    discover_best_endpoints,
    encode_room_code,
)
from studio.server import create_studio_server


class _TCPEchoHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        while True:
            chunk = self.request.recv(4096)
            if not chunk:
                break
            self.request.sendall(chunk)


class _ThreadedTCPEchoServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


class TestP2PTunnelBinaryAndSettings(unittest.TestCase):
    """Verify bundled `edopro-tunnel` binary discovery, probe, room codes, and P2P settings parity."""

    def test_probe_and_binary_discovery(self) -> None:
        binary = find_tunnel_binary()
        self.assertIsNotNone(binary, "Expected compiled/bundled edopro-tunnel binary")
        assert binary is not None
        self.assertTrue(binary.is_file())

        status = detect_p2p_tunnel_status()
        self.assertTrue(status["available"], f"Probe failed: {status}")
        self.assertEqual(status["backend"], "iroh")
        self.assertEqual(status["mode"], "auto")
        self.assertTrue(status["version"])

    def test_room_code_backward_compat_and_p2p_ticket(self) -> None:
        legacy_payload = {
            "host": "192.168.1.40",
            "port": 7911,
            "room_name": "Legacy LAN Room",
            "room_password": "",
            "host_creator_id": "alice",
            "host_display_name": "Alice",
            "transport_hint": "lan",
            "required_packs": [],
        }
        legacy_code = encode_room_code(legacy_payload)
        legacy_decoded = decode_room_code(legacy_code)
        self.assertEqual(legacy_decoded, legacy_payload)
        self.assertNotIn("p2p_ticket", legacy_decoded)

        p2p_payload = {
            **legacy_payload,
            "transport_hint": "p2p_iroh",
            "p2p_ticket": "edpt1_test_ticket_payload",
        }
        p2p_code = encode_room_code(p2p_payload)
        p2p_decoded = decode_room_code(p2p_code)
        self.assertEqual(p2p_decoded, p2p_payload)
        self.assertEqual(p2p_decoded["p2p_ticket"], "edpt1_test_ticket_payload")

    def test_settings_p2p_mode_and_relay_validation_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            (profile / "config").mkdir(parents=True)

            defaults = get_settings(profile)["settings"]
            self.assertEqual(defaults["p2p_tunnel_mode"], "auto")
            self.assertEqual(defaults["p2p_relay_urls"], [])

            with self.assertRaises(ValueError):
                update_settings(profile, {"p2p_tunnel_mode": "invalid_mode"})
            with self.assertRaises(ValueError):
                update_settings(profile, {"p2p_relay_urls": ["ftp://not-http.example"]})
            with self.assertRaises(ValueError):
                update_settings(profile, {"p2p_relay_urls": "not-a-url"})

            res = update_settings(
                profile,
                {
                    "p2p_tunnel_mode": "always",
                    "p2p_relay_urls": "https://relay-a.example/, https://relay-b.example/, https://relay-a.example/",
                },
            )
            self.assertEqual(res["settings"]["p2p_tunnel_mode"], "always")
            self.assertEqual(
                res["settings"]["p2p_relay_urls"],
                ["https://relay-a.example/", "https://relay-b.example/"],
            )

            # CLI settings parity
            rc = cli.main(
                [
                    "--profile",
                    str(profile),
                    "--json",
                    "packs",
                    "settings",
                    "--p2p-tunnel-mode",
                    "off",
                    "--p2p-relay-urls",
                    "",
                ]
            )
            self.assertEqual(rc, 0)
            after_cli = get_settings(profile)["settings"]
            self.assertEqual(after_cli["p2p_tunnel_mode"], "off")
            self.assertEqual(after_cli["p2p_relay_urls"], [])


class TestP2PTunnelEndToEndTcpAndHttp(unittest.TestCase):
    """Verify full E2E TCP tunneling over iroh via RoomHostManager, P2PTunnelJoinManager, and HTTP API."""

    def test_room_host_and_join_tunnel_tcp_echo_roundtrip_http(self) -> None:
        echo_server = _ThreadedTCPEchoServer(("127.0.0.1", 0), _TCPEchoHandler)
        echo_port = int(echo_server.server_address[1])
        echo_thread = threading.Thread(target=echo_server.serve_forever, daemon=True)
        echo_thread.start()
        self.addCleanup(echo_server.server_close)
        self.addCleanup(echo_server.shutdown)

        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            (profile / "config").mkdir(parents=True)

            server = create_studio_server(profile=profile, disable_auth=True, port=0)
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            try:
                discovery = _http_json(
                    f"{server.url}/api/room/endpoints?port={echo_port}&try_upnp=false"
                )
                self.assertTrue(discovery["ok"])
                self.assertTrue(discovery["p2p_tunnel"]["available"])
                self.assertEqual(discovery["status_badge"], "Built-in P2P Ready")

                hosted = _http_json(
                    f"{server.url}/api/room/host",
                    method="POST",
                    payload={
                        "port": echo_port,
                        "room_name": "P2P Duel Echo Room",
                        "room_password": "secret",
                        "host_creator_id": "lucas-buckley",
                        "host_display_name": "Lucas",
                        "try_upnp": False,
                        "use_p2p_tunnel": True,
                        "p2p_no_default_relay": True,
                    },
                )
                self.assertTrue(hosted["ok"])
                self.assertTrue(hosted["active"])
                self.assertTrue(hosted["p2p_tunnel"]["active"])
                self.assertTrue(str(hosted["p2p_ticket"]).startswith("edpt1_"))
                room_code = str(hosted["room_code"])
                decoded = decode_room_code(room_code)
                self.assertEqual(decoded["transport_hint"], "p2p_iroh")
                self.assertEqual(decoded["p2p_ticket"], hosted["p2p_ticket"])

                joined = _http_json(
                    f"{server.url}/api/room/join-tunnel",
                    method="POST",
                    payload={
                        "code": room_code,
                        "no_default_relay": True,
                    },
                )
                self.assertTrue(joined["ok"])
                self.assertTrue(joined["active"])
                self.assertTrue(joined["running"])
                local_host = str(joined["host"])
                local_port = int(joined["port"])
                self.assertEqual(local_host, "127.0.0.1")
                self.assertGreater(local_port, 0)

                # Send TCP payloads through join -> QUIC -> host -> mock EDOPro room port
                with socket.create_connection((local_host, local_port), timeout=5.0) as sock:
                    for msg in (b"ROES_CTOS_PLAYER_INFO_1", b"ROES_DUEL_TURN_PACKET_2"):
                        sock.sendall(msg)
                        received = b""
                        while len(received) < len(msg):
                            chunk = sock.recv(len(msg) - len(received))
                            self.assertTrue(chunk, "Unexpected EOF before full echo")
                            received += chunk
                        self.assertEqual(received, msg)

                room_stat = _http_json(f"{server.url}/api/room/status")
                self.assertTrue(room_stat["join_tunnel"]["active"])
                join_stat = _http_json(f"{server.url}/api/room/join-tunnel/status")
                self.assertTrue(join_stat["active"])

                join_stopped = _http_json(
                    f"{server.url}/api/room/join-tunnel/stop",
                    method="POST",
                    payload={},
                )
                self.assertTrue(join_stopped["ok"])
                self.assertTrue(join_stopped["was_active"])

                host_stopped = _http_json(
                    f"{server.url}/api/room/stop",
                    method="POST",
                    payload={},
                )
                self.assertTrue(host_stopped["ok"])
                self.assertTrue(host_stopped["p2p_stopped"])
            finally:
                server.service.close()

    def test_python_managers_cleanup_directly(self) -> None:
        discovery = discover_best_endpoints(port=17911, try_upnp=False, p2p_tunnel_mode="off")
        self.assertNotEqual(discovery["status_badge"], "Built-in P2P Ready")

        with RoomHostManager() as mgr:
            st = mgr.start(
                port=17911,
                try_upnp=False,
                use_p2p_tunnel=True,
                p2p_no_default_relay=True,
            )
            self.assertTrue(st["p2p_tunnel"]["active"])
            p2p_proc = mgr.p2p_process
            self.assertIsNotNone(p2p_proc)
            assert p2p_proc is not None
            self.assertIsNone(p2p_proc.poll())

        self.assertIsNotNone(p2p_proc.poll())

        join_mgr = P2PTunnelJoinManager()
        with self.assertRaises(ValueError):
            join_mgr.start("")
        stopped = join_mgr.stop()
        self.assertFalse(stopped["was_active"])


if __name__ == "__main__":
    unittest.main()
