"""End-to-end tests for Opt-In Live Local Companion Pairing + Cross-Play Server Wiring."""

from __future__ import annotations

import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

from studio.net.room_host import decode_room_code
from studio.net.ws_room_bridge import encode_edopro_frame
from studio.server import StudioHTTPServer, create_studio_server
from studio.tests.test_crossplay_ws_bridge import (
    _MockNetServerSession,
    _MockRelayTCPServer,
    _wait_until,
)


def _http_request(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {"Connection": "close"}
    if headers:
        req_headers.update(headers)
    body_bytes: bytes | None = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req_headers["Content-Length"] = str(len(body_bytes))

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body_bytes, headers=req_headers)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        payload = resp.read()
        return resp.status, resp_headers, payload
    finally:
        conn.close()


def _json_request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    status, resp_headers, raw = _http_request(
        port, method, path, json_body=json_body, headers=headers
    )
    decoded = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    return status, resp_headers, decoded


class CompanionPairingAndCrossPlayServerTests(unittest.TestCase):
    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_unauthorized_external_origins_rejected_without_cors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_companion_deny_") as tmp_dir:
            server = self._start_server(Path(tmp_dir))
            self.assertFalse(server.service.allow_companion)
            self.assertEqual(server.service.companion_approved_origins, {})

            st, hdrs, status_body = _json_request(server.port, "GET", "/api/companion/status")
            self.assertEqual(st, 200)
            self.assertFalse(status_body["allow_companion"])
            self.assertFalse(status_body["pairing_active"])
            self.assertEqual(status_body["paired_origins"], [])
            self.assertNotIn("access-control-allow-origin", hdrs)

            for bad_origin in (
                "https://evil.example",
                "http://evil.example",
                "http://127.0.0.1:5173",
                "null",
            ):
                opt_st, opt_hdrs, _ = _http_request(
                    server.port,
                    "OPTIONS",
                    "/api/companion/pair",
                    headers={"Origin": bad_origin},
                )
                self.assertEqual(opt_st, 403)
                self.assertNotIn("access-control-allow-origin", opt_hdrs)

                get_st, get_hdrs, get_body = _json_request(
                    server.port,
                    "GET",
                    "/api/status",
                    headers={"Origin": bad_origin},
                )
                self.assertEqual(get_st, 403)
                self.assertFalse(get_body["ok"])
                self.assertNotIn("access-control-allow-origin", get_hdrs)

                post_st, post_hdrs, _ = _json_request(
                    server.port,
                    "POST",
                    "/api/profile/export",
                    headers={"Origin": bad_origin},
                    json_body={},
                )
                self.assertEqual(post_st, 403)
                self.assertNotIn("access-control-allow-origin", post_hdrs)

            # Local CSRF protection must remain intact without X-Studio-Token
            unauth_st, _, _ = _json_request(
                server.port, "POST", "/api/companion/enable", json_body={}
            )
            self.assertEqual(unauth_st, 403)

    def test_full_six_digit_pairing_profile_sync_and_revoke(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_companion_flow_") as tmp_dir:
            root = Path(tmp_dir)
            profile_a = root / "desktop_a"
            profile_b = root / "desktop_b"
            server = self._start_server(profile_a)
            tok = server.session_token
            allowed_origin = "https://lucasbuckley.github.io"
            attacker_origin = "https://attacker.example"

            # Seed a deck in Desktop profile_a so export/import carries real data.
            st, _, deck_res = _json_request(
                server.port,
                "POST",
                "/api/decks",
                headers={"X-Studio-Token": tok},
                json_body={
                    "id": "companion-sync-deck",
                    "name": "Companion Sync Deck",
                    "main": [89631139, 89631139],
                    "extra": [],
                    "side": [],
                },
            )
            self.assertEqual(st, 200)
            self.assertTrue(deck_res["ok"])

            # 1. Enable companion pairing locally with X-Studio-Token.
            en_st, _, en_body = _json_request(
                server.port,
                "POST",
                "/api/companion/enable",
                headers={"X-Studio-Token": tok},
                json_body={},
            )
            self.assertEqual(en_st, 200)
            self.assertTrue(en_body["allow_companion"])
            code = str(en_body["pairing_code"])
            self.assertRegex(code, r"^\d{6}$")
            self.assertGreater(float(en_body["expires_at"]), time.time() + 500.0)

            # Pairing preflight allowed for valid HTTPS/loopback Origin ONLY on /api/companion/pair.
            opt_st, opt_hdrs, _ = _http_request(
                server.port,
                "OPTIONS",
                "/api/companion/pair",
                headers={"Origin": allowed_origin},
            )
            self.assertEqual(opt_st, 204)
            self.assertEqual(opt_hdrs.get("access-control-allow-origin"), allowed_origin)

            # Non-loopback plain HTTP Origin is still rejected even during active pairing.
            http_opt_st, http_opt_hdrs, _ = _http_request(
                server.port,
                "OPTIONS",
                "/api/companion/pair",
                headers={"Origin": "http://insecure.example"},
            )
            self.assertEqual(http_opt_st, 403)
            self.assertNotIn("access-control-allow-origin", http_opt_hdrs)

            # Unpaired origin still cannot preflight other endpoints.
            other_opt_st, other_opt_hdrs, _ = _http_request(
                server.port,
                "OPTIONS",
                "/api/profile/export",
                headers={"Origin": allowed_origin},
            )
            self.assertEqual(other_opt_st, 403)
            self.assertNotIn("access-control-allow-origin", other_opt_hdrs)

            # 2. Wrong pairing code rejected with 403 and no CORS reflection.
            wrong_code = "000000" if code != "000000" else "111111"
            bad_pair_st, bad_pair_hdrs, bad_pair_body = _json_request(
                server.port,
                "POST",
                "/api/companion/pair",
                headers={"Origin": allowed_origin},
                json_body={"pairing_code": wrong_code},
            )
            self.assertEqual(bad_pair_st, 403)
            self.assertFalse(bad_pair_body["ok"])
            self.assertNotIn("access-control-allow-origin", bad_pair_hdrs)

            # Missing Origin header rejected even with right code.
            no_orig_st, _, _ = _json_request(
                server.port,
                "POST",
                "/api/companion/pair",
                json_body={"pairing_code": code},
            )
            self.assertEqual(no_orig_st, 403)

            # 3. Right pairing code issues ephemeral companion_token bound to exact Origin.
            pair_st, pair_hdrs, pair_body = _json_request(
                server.port,
                "POST",
                "/api/companion/pair",
                headers={"Origin": allowed_origin},
                json_body={"pairing_code": code},
            )
            self.assertEqual(pair_st, 200)
            self.assertTrue(pair_body["paired"])
            self.assertEqual(pair_body["origin"], allowed_origin)
            companion_token = str(pair_body["companion_token"])
            self.assertTrue(len(companion_token) >= 24)
            self.assertEqual(pair_hdrs.get("access-control-allow-origin"), allowed_origin)

            # One-time code is consumed immediately; replay fails.
            replay_st, _, _ = _json_request(
                server.port,
                "POST",
                "/api/companion/pair",
                headers={"Origin": "http://127.0.0.1:5173"},
                json_body={"pairing_code": code},
            )
            self.assertEqual(replay_st, 403)

            # 4. Different Origin using stolen companion_token gets 403 and no CORS.
            stolen_st, stolen_hdrs, _ = _json_request(
                server.port,
                "POST",
                "/api/profile/export",
                headers={
                    "Origin": attacker_origin,
                    "X-Companion-Token": companion_token,
                },
                json_body={},
            )
            self.assertEqual(stolen_st, 403)
            self.assertNotIn("access-control-allow-origin", stolen_hdrs)

            # Paired origin with missing or wrong X-Companion-Token gets 403.
            missing_tok_st, _, _ = _json_request(
                server.port,
                "GET",
                "/api/companion/status",
                headers={"Origin": allowed_origin},
            )
            self.assertEqual(missing_tok_st, 403)

            wrong_tok_st, _, _ = _json_request(
                server.port,
                "POST",
                "/api/profile/export",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": "wrong-companion-token",
                },
                json_body={},
            )
            self.assertEqual(wrong_tok_st, 403)

            # Paired origin cannot fetch local X-Studio-Token via /api/bootstrap.
            boot_st, _, _ = _json_request(
                server.port,
                "GET",
                "/api/bootstrap",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": companion_token,
                },
            )
            self.assertEqual(boot_st, 403)

            # 5. Paired origin exports & imports profile bundle cleanly.
            exp_st, exp_hdrs, exp_body = _json_request(
                server.port,
                "POST",
                "/api/profile/export",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": companion_token,
                },
                json_body={"include_auth_token": True},
            )
            self.assertEqual(exp_st, 200)
            self.assertEqual(exp_hdrs.get("access-control-allow-origin"), allowed_origin)
            self.assertTrue(exp_body["ok"])
            self.assertFalse(exp_body["manifest"].get("includes_auth_token", False))
            bundle_b64 = str(exp_body["bundle_b64"])
            self.assertTrue(bundle_b64)

            # Import that bundle into a second server via paired cross-origin call.
            server_b = self._start_server(profile_b)
            en_b_st, _, en_b = _json_request(
                server_b.port,
                "POST",
                "/api/companion/enable",
                headers={"X-Studio-Token": server_b.session_token},
                json_body={},
            )
            self.assertEqual(en_b_st, 200)
            pair_b_st, _, pair_b = _json_request(
                server_b.port,
                "POST",
                "/api/companion/pair",
                headers={"Origin": allowed_origin},
                json_body={"pairing_code": en_b["pairing_code"]},
            )
            self.assertEqual(pair_b_st, 200)
            tok_b = pair_b["companion_token"]

            imp_st, imp_hdrs, imp_body = _json_request(
                server_b.port,
                "POST",
                "/api/profile/import",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": tok_b,
                },
                json_body={"bundle_b64": bundle_b64, "mode": "merge"},
            )
            self.assertEqual(imp_st, 200)
            self.assertEqual(imp_hdrs.get("access-control-allow-origin"), allowed_origin)
            self.assertTrue(imp_body["ok"])

            decks_st, _, decks_body = _json_request(
                server_b.port,
                "GET",
                "/api/decks",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": tok_b,
                },
            )
            self.assertEqual(decks_st, 200)
            self.assertTrue(
                any(d["id"] == "companion-sync-deck" for d in decks_body.get("decks", []))
            )

            # Local CSRF check still rejects /api/profile/export without X-Studio-Token.
            local_unauth_st, _, _ = _json_request(
                server.port, "POST", "/api/profile/export", json_body={}
            )
            self.assertEqual(local_unauth_st, 403)

            # 6. Revoke clears paired origins & blocks further cross-origin access.
            rev_st, _, rev_body = _json_request(
                server.port,
                "POST",
                "/api/companion/revoke",
                headers={"X-Studio-Token": tok},
                json_body={},
            )
            self.assertEqual(rev_st, 200)
            self.assertFalse(rev_body["allow_companion"])
            self.assertEqual(rev_body["revoked_origins"], 1)

            after_rev_st, after_rev_hdrs, _ = _json_request(
                server.port,
                "POST",
                "/api/profile/export",
                headers={
                    "Origin": allowed_origin,
                    "X-Companion-Token": companion_token,
                },
                json_body={},
            )
            self.assertEqual(after_rev_st, 403)
            self.assertNotIn("access-control-allow-origin", after_rev_hdrs)

    def test_crossplay_room_host_and_join_endpoints_with_mock_relay(self) -> None:
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        net_server = _MockNetServerSession()
        self.addCleanup(net_server.close)

        with tempfile.TemporaryDirectory(prefix="studio_crossplay_http_") as tmp_dir:
            root = Path(tmp_dir)
            host_srv = self._start_server(root / "host_profile")
            guest_srv = self._start_server(root / "guest_profile")

            # Persist web_relay_url via /api/settings
            set_st, _, set_body = _json_request(
                host_srv.port,
                "PATCH",
                "/api/settings",
                headers={"X-Studio-Token": host_srv.session_token},
                json_body={"web_relay_url": relay.base_url},
            )
            self.assertEqual(set_st, 200)
            self.assertEqual(set_body["settings"]["web_relay_url"], relay.base_url)

            get_set_st, _, get_set_body = _json_request(host_srv.port, "GET", "/api/settings")
            self.assertEqual(get_set_st, 200)
            self.assertEqual(get_set_body["settings"]["web_relay_url"], relay.base_url)

            # Host room using persisted web_relay_url and explicit web_room_id
            host_st, _, host_body = _json_request(
                host_srv.port,
                "POST",
                "/api/room/host",
                headers={"X-Studio-Token": host_srv.session_token},
                json_body={
                    "port": net_server.port,
                    "room_name": "Companion Cross-Play Room",
                    "try_upnp": False,
                    "use_p2p_tunnel": False,
                    "web_room_id": "crossplay_room_74",
                },
            )
            self.assertEqual(host_st, 200)
            self.assertTrue(host_body["ok"])
            self.assertTrue(host_body["active"])
            self.assertEqual(host_body["web_crossplay"]["status"], "connected")
            self.assertEqual(host_body["web_crossplay"]["room_id"], "crossplay_room_74")
            self.assertEqual(host_body["web_crossplay"]["relay_url"], relay.base_url)

            room_code = str(host_body["room_code"])
            decoded = decode_room_code(room_code)
            self.assertEqual(
                decoded["web_relay"],
                {"relay_url": relay.base_url, "room_id": "crossplay_room_74"},
            )

            # Join via /api/room/join-crossplay
            join_st, _, join_body = _json_request(
                guest_srv.port,
                "POST",
                "/api/room/join-crossplay",
                headers={"X-Studio-Token": guest_srv.session_token},
                json_body={"room_code": room_code},
            )
            self.assertEqual(join_st, 200)
            self.assertTrue(join_body["ok"])
            self.assertTrue(join_body["active"])
            self.assertEqual(join_body["room_id"], "crossplay_room_74")
            self.assertTrue(net_server.connected_event.wait(timeout=3.0))

            sample_pkt = encode_edopro_frame(b"\x10\xca\xfe\xba\xbe")
            with socket.create_connection(
                (str(join_body["host"]), int(join_body["port"])), timeout=3.0
            ) as tcp_client:
                tcp_client.sendall(sample_pkt)
                self.assertTrue(_wait_until(lambda: len(net_server.received_frames) >= 1))
                self.assertEqual(net_server.received_frames[0], sample_pkt)

            # Stop crossplay join and verify automatic fallback in /api/room/join-tunnel
            stop_cp_st, _, stop_cp_body = _json_request(
                guest_srv.port,
                "POST",
                "/api/room/join-crossplay/stop",
                headers={"X-Studio-Token": guest_srv.session_token},
                json_body={},
            )
            self.assertEqual(stop_cp_st, 200)
            self.assertTrue(stop_cp_body["stopped"])

            tunnel_join_st, _, tunnel_join_body = _json_request(
                guest_srv.port,
                "POST",
                "/api/room/join-tunnel",
                headers={"X-Studio-Token": guest_srv.session_token},
                json_body={"code": room_code},
            )
            self.assertEqual(tunnel_join_st, 200)
            self.assertTrue(tunnel_join_body["ok"])
            self.assertEqual(tunnel_join_body["transport"], "web_relay")
            self.assertGreater(int(tunnel_join_body["port"]), 0)

            tunnel_stop_st, _, tunnel_stop_body = _json_request(
                guest_srv.port,
                "POST",
                "/api/room/join-tunnel/stop",
                headers={"X-Studio-Token": guest_srv.session_token},
                json_body={},
            )
            self.assertEqual(tunnel_stop_st, 200)
            self.assertTrue(tunnel_stop_body["stopped"])


if __name__ == "__main__":
    unittest.main()
