"""End-to-end tests for Studio HTTP API, static frontend serving, and CLI parity."""

from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import re
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from typing import Any

from studio import cli as studio_cli
from studio.core.paths import STUDIO_ROOT, STUDIO_STATE_REL, USER_CONFIGS_REL
from studio.core.registry import (
    derive_creator_counter_block,
    derive_creator_passcode_block,
    derive_creator_setcode_block,
)
from studio.server import StudioHTTPServer, create_studio_server


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _make_minimal_png(width: int = 8, height: int = 8) -> bytes:
    """Create a valid minimal RGB PNG image using Python stdlib."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + (b"\x20\x60\xa0" * width) for _ in range(height))
    idat = zlib.compress(raw_rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("Payload does not start with PNG magic signature")
    width, height = struct.unpack(">II", png_bytes[16:24])
    return width, height


def _http_request(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Perform a raw HTTP/1.1 loopback request without client-side path normalization."""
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
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["X-Studio-Token"] = token
    status, resp_headers, raw = _http_request(
        port, method, path, json_body=json_body, headers=headers
    )
    decoded = json.loads(raw.decode("utf-8"))
    return status, resp_headers, decoded


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    """Invoke studio.cli.main with captured stdout/stderr and parse JSON stdout."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = studio_cli.main(argv)
    stdout_text = out_buf.getvalue().strip()
    if not stdout_text:
        raise AssertionError(
            f"CLI produced empty stdout for {argv!r}; stderr={err_buf.getvalue()!r}"
        )
    parsed = json.loads(stdout_text)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON object from CLI, got {type(parsed).__name__}")
    return rc, parsed


def _build_hybrid_program(passcode: int = 0, name: str = "Chrono Weaver") -> dict[str, Any]:
    """Build a hybrid PSCT + player_choice + raw_lua VisualCardProgram."""
    return {
        "version": 1,
        "passcode": passcode,
        "name": name,
        "effects": [
            {
                "effect_id": "e1",
                "description_index": 0,
                "category": "ignition",
                "range": "LOCATION_MZONE",
                "opt": "hard",
                "count": 1,
                "conditions": [{"block_id": "builtin:cond_phase_main", "params": {}}],
                "costs": [],
                "targets": [],
                "operations": [
                    {
                        "block_id": "builtin:player_choice",
                        "params": {},
                        "options": [
                            {
                                "prompt_idx": 1,
                                "label": "option_a",
                                "steps": [
                                    {
                                        "block_id": "builtin:act_draw_cards",
                                        "params": {"player": "tp", "count": 1},
                                    }
                                ],
                            },
                            {
                                "prompt_idx": 2,
                                "label": "option_b",
                                "steps": [
                                    {
                                        "block_id": "builtin:act_gain_lp",
                                        "params": {"player": "tp", "amount": 500},
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "block_id": "builtin:raw_lua",
                        "params": {"code": "Duel.SetLP(tp,Duel.GetLP(tp)+100)"},
                    },
                ],
            }
        ],
    }


class StudioServerAndCliE2ETests(unittest.TestCase):
    """End-to-end tests covering StudioHTTPServer, static bundle serving, and CLI parity."""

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

    def test_server_serves_built_frontend_with_injected_token_and_enforces_csrf(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_e2e_http_sec_") as tmp_dir:
            server = self._start_server(Path(tmp_dir))

            status, headers, body = _http_request(server.port, "GET", "/")
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers.get("content-type", ""))
            self.assertNotIn("access-control-allow-origin", headers)

            html_text = body.decode("utf-8")
            expected_meta = f'<meta name="studio-token" content="{server.session_token}">'
            self.assertIn(expected_meta, html_text)

            if (STUDIO_ROOT / "web" / "dist" / "index.html").is_file():
                js_match = re.search(r"/assets/index-[A-Za-z0-9_-]+\.js", html_text)
                self.assertIsNotNone(js_match, f"Expected built Vite JS asset link in HTML: {html_text}")
                assert js_match is not None
                js_status, js_headers, js_body = _http_request(server.port, "GET", js_match.group(0))
                self.assertEqual(js_status, 200)
                self.assertIn("javascript", js_headers.get("content-type", ""))
                self.assertNotIn("access-control-allow-origin", js_headers)
                self.assertGreater(len(js_body), 0)

            health_status, health_headers, health_json = _json_request(
                server.port, "GET", "/api/health"
            )
            self.assertEqual(health_status, 200)
            self.assertTrue(health_json["ok"])
            self.assertNotIn("access-control-allow-origin", health_headers)

            # CSRF protection: missing or wrong X-Studio-Token must return 403.
            no_tok_status, _, no_tok_json = _json_request(
                server.port,
                "POST",
                "/api/workspace/init",
                json_body={"creator_id": "friend-demo", "pack_id": "chronicles"},
            )
            self.assertEqual(no_tok_status, 403)
            self.assertFalse(no_tok_json["ok"])

            bad_tok_status, _, bad_tok_json = _json_request(
                server.port,
                "POST",
                "/api/workspace/init",
                token="wrong-studio-token",
                json_body={"creator_id": "friend-demo", "pack_id": "chronicles"},
            )
            self.assertEqual(bad_tok_status, 403)
            self.assertFalse(bad_tok_json["ok"])

            # Path traversal probes must be rejected and never return 200 or leak files.
            for traversal_path in ("/../../../../etc/passwd", "/assets/../package.json"):
                trav_status, _, trav_body = _http_request(server.port, "GET", traversal_path)
                self.assertIn(trav_status, (400, 403, 404))
                self.assertNotIn(b"root:", trav_body)

            art_trav_status, _, _ = _http_request(
                server.port,
                "GET",
                "/api/art/preview/friend-demo/chronicles/..%2F..%2Fetc%2Fpasswd",
            )
            self.assertEqual(art_trav_status, 400)

    def test_server_full_creator_workflow_mechanics_blocks_visual_verify_publish_and_refresh(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_e2e_workflow_") as tmp_dir:
            profile_dir = Path(tmp_dir)
            server = self._start_server(profile_dir)
            tok = server.session_token

            # 1. Initialize creator workspace and verify deterministic blocks.
            status, _, init_res = _json_request(
                server.port,
                "POST",
                "/api/workspace/init",
                token=tok,
                json_body={
                    "creator_id": "friend-demo",
                    "pack_id": "chronicles",
                    "display_name": "Chronicles of Time",
                    "set_code": "CHRN",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(init_res["ok"])
            self.assertEqual(init_res["pack_key"], "friend-demo/chronicles")

            expected_pb = derive_creator_passcode_block("friend-demo")
            expected_sc = derive_creator_setcode_block("friend-demo")
            expected_ctr = derive_creator_counter_block("friend-demo")
            self.assertEqual(init_res["passcode_block"], expected_pb)
            self.assertEqual(init_res["passcode_block"]["size"], 1000)
            self.assertEqual(init_res["setcode_block"], expected_sc)
            self.assertEqual(init_res["counter_block"], expected_ctr)

            # 2. Save custom mechanics (custom race bit 34 + custom type Chronobound).
            setcode_hex = f"0x{expected_sc['start']:04x}"
            counter_hex = f"0x{expected_ctr['start']:04x}"
            status, _, mech_save_res = _json_request(
                server.port,
                "POST",
                "/api/mechanics",
                token=tok,
                json_body={
                    "pack": "friend-demo/chronicles",
                    "mechanics": {
                        "custom_races": [
                            {"name": "Astral", "bit": 34, "system_id": 2504}
                        ],
                        "custom_types": [{"name": "Chronobound", "bit": 27}],
                        "custom_setcodes": [{"name": "Chronicles", "setcode": setcode_hex}],
                        "custom_counters": [{"name": "Chrono Counter", "counter": counter_hex}],
                    },
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(mech_save_res["ok"])

            status, _, mech_get = _json_request(
                server.port, "GET", "/api/mechanics?pack=friend-demo/chronicles"
            )
            self.assertEqual(status, 200)
            self.assertEqual(mech_get["mechanics"]["custom_races"][0]["name"], "Astral")
            self.assertEqual(mech_get["mechanics"]["custom_races"][0]["bit"], 34)
            self.assertEqual(mech_get["mechanics"]["custom_types"][0]["name"], "Chronobound")

            # 3. Create custom publishable mechanic block and confirm /api/blocks lists built-ins + ROES + custom.
            status, _, blk_res = _json_request(
                server.port,
                "POST",
                "/api/blocks",
                token=tok,
                json_body={
                    "pack": "friend-demo/chronicles",
                    "block": {
                        "block_id": "chrono_pulse",
                        "name": "Chrono Pulse",
                        "category": "custom_mechanic",
                        "shape": "linear_block",
                        "inputs": [{"name": "amount", "type": "int", "default": 300}],
                        "lua_template": "Chrono.RegisterPulse(c,{amount})",
                        "helper_module": "chrono_lib.lua",
                        "helper_lua": (
                            "Chrono = Chrono or {}\n"
                            "function Chrono.RegisterPulse(c, amount)\n"
                            "\tlocal e1 = Effect.CreateEffect(c)\n"
                            "\te1:SetType(EFFECT_TYPE_SINGLE)\n"
                            "\te1:SetCode(EFFECT_UPDATE_ATTACK)\n"
                            "\te1:SetValue(amount or 300)\n"
                            "\tc:RegisterEffect(e1)\n"
                            "end\n"
                        ),
                        "reverse_patterns": [
                            r"Chrono\.RegisterPulse\(\s*c\s*,\s*(?P<amount>\d+)\s*\)"
                        ],
                    },
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(blk_res["ok"])
            self.assertEqual(blk_res["block"]["short_id"], "chrono_pulse")

            status, _, blk_list = _json_request(
                server.port, "GET", "/api/blocks?pack=friend-demo/chronicles"
            )
            self.assertEqual(status, 200)
            full_ids = {b["full_id"] for b in blk_list["blocks"]}
            self.assertIn("builtin:ignition", full_ids)
            self.assertIn("builtin:player_choice", full_ids)
            self.assertIn("lucas-buckley/roes:undying", full_ids)
            self.assertIn("lucas-buckley/roes:seal", full_ids)
            self.assertIn("chronicles:chrono_pulse", full_ids)

            # 4. Visual compile, parse, and roundtrip with hybrid PSCT + player_choice + raw_lua.
            program = _build_hybrid_program(name="Chrono Weaver")
            status, _, comp_res = _json_request(
                server.port,
                "POST",
                "/api/visual/compile",
                token=tok,
                json_body={"pack": "friend-demo/chronicles", "program": program},
            )
            self.assertEqual(status, 200)
            self.assertEqual(comp_res["syntax_errors"], [])
            compiled_lua = comp_res["lua"]
            self.assertIn("Duel.SelectOption", compiled_lua)
            self.assertIn("Duel.SetLP(tp,Duel.GetLP(tp)+100)", compiled_lua)

            status, _, parse_res = _json_request(
                server.port,
                "POST",
                "/api/visual/parse",
                token=tok,
                json_body={
                    "pack": "friend-demo/chronicles",
                    "lua": compiled_lua,
                    "name": "Chrono Weaver",
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(parse_res["syntax_errors"], [])
            parsed_blocks = set(parse_res["program"]["blocks_used"])
            self.assertIn("builtin:player_choice", parsed_blocks)
            self.assertIn("builtin:raw_lua", parsed_blocks)

            status, _, rt_res = _json_request(
                server.port,
                "POST",
                "/api/visual/roundtrip",
                token=tok,
                json_body={"pack": "friend-demo/chronicles", "program": program},
            )
            self.assertEqual(status, 200)
            self.assertEqual(rt_res["syntax_errors"], [])
            self.assertIn("builtin:player_choice", rt_res["program"]["blocks_used"])
            self.assertIn("builtin:raw_lua", rt_res["program"]["blocks_used"])

            # 5. Create card, render 421x614 fallback PNG, preview it, then upload custom PNG via import-art.
            status, _, card_res = _json_request(
                server.port,
                "POST",
                "/api/cards",
                token=tok,
                json_body={
                    "pack": "friend-demo/chronicles",
                    "card": {
                        "name": "Chrono Weaver",
                        "type": 0x21,
                        "atk": 1900,
                        "def": 1400,
                        "level": 4,
                        "race": 1 << 34,
                        "attribute": 0x10,
                        "setcode": expected_sc["start"],
                        "strings": ["Activate effect", "Draw 1 card", "Gain 500 LP"],
                        "effect_text": "Once per turn: Activate 1 of these effects.",
                        "visual_program": program,
                    },
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(card_res["ok"])
            passcode = int(card_res["passcode"])
            self.assertGreaterEqual(passcode, expected_pb["start"])
            self.assertLessEqual(passcode, expected_pb["end"])

            status, _, fb_res = _json_request(
                server.port,
                "POST",
                "/api/cards/render-fallback",
                token=tok,
                json_body={"pack": "friend-demo/chronicles", "passcode": passcode},
            )
            self.assertEqual(status, 200)
            self.assertTrue(fb_res["ok"])
            fb_bytes = Path(fb_res["art_path"]).read_bytes()
            self.assertEqual(_png_dimensions(fb_bytes), (421, 614))

            art_status, art_headers, art_bytes = _http_request(
                server.port,
                "GET",
                f"/api/art/preview/friend-demo/chronicles/{passcode}.png",
            )
            self.assertEqual(art_status, 200)
            self.assertEqual(art_headers.get("content-type"), "image/png")
            self.assertTrue(art_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(art_bytes, fb_bytes)

            custom_png = _make_minimal_png(16, 16)
            status, _, imp_res = _json_request(
                server.port,
                "POST",
                "/api/cards/import-art",
                token=tok,
                json_body={
                    "pack": "friend-demo/chronicles",
                    "passcode": passcode,
                    "image_base64": base64.b64encode(custom_png).decode("ascii"),
                    "filename": "custom_art.png",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(imp_res["ok"])
            self.assertEqual(imp_res["size_bytes"], len(custom_png))

            art_status_2, _, art_bytes_2 = _http_request(
                server.port,
                "GET",
                f"/api/art/preview/friend-demo/chronicles/{passcode}.png",
            )
            self.assertEqual(art_status_2, 200)
            self.assertEqual(art_bytes_2, custom_png)

            # 6. Verify card against Lua/engine.
            status, _, ver_res = _json_request(
                server.port,
                "POST",
                "/api/cards/verify",
                token=tok,
                json_body={"pack": "friend-demo/chronicles", "passcode": passcode},
            )
            self.assertEqual(status, 200)
            self.assertTrue(ver_res["ok"], f"Card verification failed: {ver_res}")
            self.assertEqual(ver_res["errors"], [])

            # 7. Refresh workspace pack into local profile config/user_configs.json and config/edopro_studio.json.
            status, _, ref_res = _json_request(
                server.port,
                "POST",
                "/api/workspace/friend-demo/chronicles/refresh",
                token=tok,
                json_body={"no_vendor_check": True},
            )
            self.assertEqual(status, 200)
            self.assertTrue(ref_res["ok"])

            user_cfg_path = profile_dir / USER_CONFIGS_REL
            studio_state_path = profile_dir / STUDIO_STATE_REL
            self.assertTrue(user_cfg_path.is_file())
            self.assertTrue(studio_state_path.is_file())

            user_cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))
            repo_paths = {
                str(r.get("repo_path", "")).lstrip("./")
                for r in user_cfg.get("repos", [])
            }
            self.assertIn("repositories/packs/friend-demo__chronicles", repo_paths)

            studio_state = json.loads(studio_state_path.read_text(encoding="utf-8"))
            self.assertIn("friend-demo/chronicles", studio_state.get("subscriptions", {}))

            # 8. Dry-run publish release signs pack.json with Ed25519 and returns bundle metadata.
            status, _, pub_res = _json_request(
                server.port,
                "POST",
                "/api/publish/release",
                token=tok,
                json_body={"pack": "friend-demo/chronicles", "dry_run": True},
            )
            self.assertEqual(status, 200)
            self.assertTrue(pub_res["ok"])
            self.assertTrue(pub_res["dry_run"])
            bundle = pub_res["bundle"]
            pack_json = json.loads(Path(bundle["pack_json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(pack_json["signature"]["alg"], "ed25519")
            self.assertEqual(pack_json["signature"]["public_key"], pub_res["public_key"])
            self.assertEqual(len(pack_json["signature"]["sig"]), 128)

    def test_server_friends_trust_and_room_code_flow(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_e2e_social_room_") as tmp_dir:
            server = self._start_server(Path(tmp_dir))
            tok = server.session_token

            # Friends add / list / remove
            status, _, add_friend_res = _json_request(
                server.port,
                "POST",
                "/api/friends",
                token=tok,
                json_body={
                    "friend_id": "alice-duels",
                    "source": "https://example.invalid/alice/chronicles.git",
                    "pic_url": "https://example.invalid/pics/{}.png",
                    "note": "Test friend",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(add_friend_res["ok"])
            self.assertEqual(add_friend_res["friend_id"], "alice-duels")

            status, _, list_friends_res = _json_request(server.port, "GET", "/api/friends")
            self.assertEqual(status, 200)
            self.assertEqual(list_friends_res["count"], 1)
            self.assertIn("alice-duels", list_friends_res["friends"])

            # Trust add / list
            status, _, add_trust_res = _json_request(
                server.port,
                "POST",
                "/api/trust",
                token=tok,
                json_body={
                    "creator_id": "alice-duels",
                    "display_name": "Alice",
                    "note": "Playtest partner",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(add_trust_res["ok"])

            status, _, list_trust_res = _json_request(server.port, "GET", "/api/trust")
            self.assertEqual(status, 200)
            self.assertIn("alice-duels", list_trust_res["trusted_creators"])

            # Conflict policy update
            status, _, pol_res = _json_request(
                server.port,
                "POST",
                "/api/packs/policy",
                token=tok,
                json_body={
                    "policy": "prefer_existing",
                    "pack_key": "alice-duels/chronicles",
                    "manual_overrides": {"setcodes": {"0x8000": "0x8010"}},
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(pol_res["conflict_policy"], "prefer_existing")
            self.assertIn("alice-duels/chronicles", pol_res["manual_conflict_overrides"])

            # Room host / status / decode / stop
            status, _, host_res = _json_request(
                server.port,
                "POST",
                "/api/room/host",
                token=tok,
                json_body={
                    "port": 7911,
                    "room_name": "Chronicles Lobby",
                    "room_password": "secret",
                    "host_creator_id": "friend-demo",
                    "host_display_name": "Demo Host",
                    "try_upnp": False,
                    "use_p2p_tunnel": False,
                    "required_packs": [
                        {
                            "pack_key": "friend-demo/chronicles",
                            "source_url": "https://example.invalid/friend-demo/chronicles",
                        }
                    ],
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(host_res["ok"])
            self.assertTrue(host_res["active"])
            room_code = host_res["room_code"]
            self.assertTrue(room_code.startswith("EDOPRO-ROOM-"))

            status, _, room_stat = _json_request(server.port, "GET", "/api/room/status")
            self.assertEqual(status, 200)
            self.assertTrue(room_stat["active"])
            self.assertEqual(room_stat["room_code"], room_code)

            status, _, dec_res = _json_request(
                server.port,
                "POST",
                "/api/room/decode",
                token=tok,
                json_body={"code": room_code},
            )
            self.assertEqual(status, 200)
            self.assertTrue(dec_res["ok"])
            self.assertEqual(dec_res["room"]["room_name"], "Chronicles Lobby")
            self.assertEqual(dec_res["room"]["port"], 7911)
            self.assertEqual(dec_res["room"]["host_creator_id"], "friend-demo")

            status, _, stop_res = _json_request(
                server.port, "POST", "/api/room/stop", token=tok, json_body={}
            )
            self.assertEqual(status, 200)
            self.assertTrue(stop_res["ok"])
            self.assertTrue(stop_res["was_active"])

            status, _, room_stat_after = _json_request(server.port, "GET", "/api/room/status")
            self.assertEqual(status, 200)
            self.assertFalse(room_stat_after["active"])

            # Delete friend & trust cleanup
            status, _, del_friend_res = _json_request(
                server.port, "DELETE", "/api/friends/alice-duels", token=tok
            )
            self.assertEqual(status, 200)
            self.assertEqual(del_friend_res["removed_friend_id"], "alice-duels")

            status, _, del_trust_res = _json_request(
                server.port, "DELETE", "/api/trust/alice-duels", token=tok
            )
            self.assertEqual(status, 200)
            self.assertEqual(del_trust_res["removed_creator_id"], "alice-duels")

    def test_cli_json_parity_across_core_subcommands(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_e2e_cli_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            profile_dir = tmp_path / "profile"
            profile = str(profile_dir)

            prog_file = tmp_path / "program.json"
            lua_out_file = tmp_path / "compiled.lua"
            prog_file.write_text(
                json.dumps(_build_hybrid_program(name="Chrono Mage"), indent=2),
                encoding="utf-8",
            )

            rc, status_res = _run_cli_json(["--profile", profile, "--json", "status"])
            self.assertEqual(rc, 0)
            self.assertTrue(status_res["ok"])

            rc, init_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "workspace",
                    "init",
                    "friend-demo",
                    "chronicles",
                    "--display-name",
                    "Chronicles",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(init_res["pack_key"], "friend-demo/chronicles")

            rc, ccreate_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "cards",
                    "create",
                    "friend-demo/chronicles",
                    "--name",
                    "Chrono Mage",
                    "--atk",
                    "1800",
                    "--def",
                    "1200",
                    "--level",
                    "4",
                    "--program-file",
                    str(prog_file),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(ccreate_res["ok"])
            passcode = int(ccreate_res["passcode"])

            rc, clist_res = _run_cli_json(
                ["--profile", profile, "--json", "cards", "list", "friend-demo/chronicles"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(clist_res["count"], 1)
            self.assertEqual(clist_res["cards"][0]["passcode"], passcode)

            rc, blist_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "blocks",
                    "list",
                    "--pack",
                    "friend-demo/chronicles",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertGreater(blist_res["count"], 0)
            self.assertTrue(
                any(b["full_id"] == "lucas-buckley/roes:undying" for b in blist_res["blocks"])
            )

            rc, to_lua_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "visual",
                    "to-lua",
                    str(prog_file),
                    "--pack",
                    "friend-demo/chronicles",
                    "--out",
                    str(lua_out_file),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(to_lua_res["syntax_errors"], [])
            self.assertTrue(lua_out_file.is_file())

            rc, from_lua_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "visual",
                    "from-lua",
                    str(lua_out_file),
                    "--passcode",
                    str(passcode),
                    "--name",
                    "Chrono Mage",
                    "--pack",
                    "friend-demo/chronicles",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(from_lua_res["syntax_errors"], [])
            self.assertIn("builtin:player_choice", from_lua_res["program"]["blocks_used"])

            mech_payload = json.dumps(
                {
                    "custom_races": [{"name": "Astral", "bit": 34, "system_id": 2504}],
                    "custom_types": [{"name": "Chronobound", "bit": 27}],
                    "custom_setcodes": [],
                    "custom_counters": [],
                    "keywords": ["Chrono"],
                }
            )
            rc, mech_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "mechanics",
                    "save",
                    "friend-demo/chronicles",
                    "--data",
                    mech_payload,
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(mech_res["ok"])
            self.assertEqual(mech_res["mechanics"]["custom_races"][0]["name"], "Astral")

            rc, ref_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "workspace",
                    "refresh",
                    "friend-demo/chronicles",
                    "--no-vendor-check",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(ref_res["ok"])

            rc, fadd_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "friends",
                    "add",
                    "alice-duels",
                    "https://example.invalid/alice/pack.git",
                    "--note",
                    "CLI friend",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(fadd_res["friend_id"], "alice-duels")

            rc, tadd_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "trust",
                    "add",
                    "alice-duels",
                    "--display-name",
                    "Alice",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(tadd_res["creator_id"], "alice-duels")

            rc, pol_res = _run_cli_json(
                ["--profile", profile, "--json", "packs", "policy", "prefer_existing"]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(pol_res["conflict_policy"], "prefer_existing")

            rc, rhost_res = _run_cli_json(
                [
                    "--profile",
                    profile,
                    "--json",
                    "room",
                    "host",
                    "--port",
                    "7911",
                    "--name",
                    "CLI Room",
                    "--creator-id",
                    "friend-demo",
                    "--no-upnp",
                    "--no-p2p",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(rhost_res["active"])
            room_code = rhost_res["room_code"]

            rc, rdec_res = _run_cli_json(
                ["--profile", profile, "--json", "room", "decode", room_code]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(rdec_res["room"]["room_name"], "CLI Room")

            rc, rstop_res = _run_cli_json(["--profile", profile, "--json", "room", "stop"])
            self.assertEqual(rc, 0)
            self.assertTrue(rstop_res["ok"])

            rc, rb_res = _run_cli_json(["--profile", profile, "--json", "rollback"])
            self.assertEqual(rc, 0)
            self.assertTrue(rb_res["ok"])
            self.assertFalse((profile_dir / STUDIO_STATE_REL).exists())


if __name__ == "__main__":
    unittest.main()
