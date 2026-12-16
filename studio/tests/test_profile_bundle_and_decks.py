"""Tests for Wave 0.4 portable .edopro-profile.zip bundles, encryption, server API, and CLI parity."""

from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import os
import struct
import tempfile
import threading
import unittest
import zipfile
import zlib
from pathlib import Path
from typing import Any
from unittest import mock

from studio import cli as studio_cli
from studio.core.crypto_tofu import load_or_create_creator_keypair
from studio.core.paths import LOCAL_WORKSPACE_REL, STUDIO_STATE_REL
from studio.core.profile_bundle import (
    PROFILE_BUNDLE_FILENAME,
    PROFILE_BUNDLE_VERSION,
    export_profile_bundle,
    import_profile_bundle,
    inspect_profile_bundle,
)
from studio.core.sync_engine import (
    add_friend,
    add_trusted_creator,
    load_state,
    save_state,
    update_settings,
)
from studio.publish.github_auth import save_pat_token
from studio.server import StudioHTTPServer, StudioService, create_studio_server


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _make_minimal_png(width: int = 8, height: int = 8) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + (b"\x10\x40\x90" * width) for _ in range(height))
    idat = zlib.compress(raw_rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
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
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["X-Studio-Token"] = token
    status, resp_headers, raw = _http_request(
        port, method, path, json_body=json_body, headers=headers
    )
    return status, resp_headers, json.loads(raw.decode("utf-8"))


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = studio_cli.main(argv)
    text = out_buf.getvalue().strip()
    if not text:
        raise AssertionError(
            f"CLI produced empty stdout for {argv!r}; stderr={err_buf.getvalue()!r}"
        )
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON object from CLI, got {type(parsed).__name__}")
    return rc, parsed


def _populate_rich_profile(profile: Path, creator_id: str = "alice-creator") -> dict[str, Any]:
    """Create a realistic profile with workspace, card, art, block, mechanics, key, state, deck, replay."""
    svc = StudioService(profile=profile)
    ws = svc.workspace_init(creator_id, "starlight-echo", display_name="Starlight Echo")
    pack_key = ws["pack_key"]

    program = {
        "version": 1,
        "passcode": 0,
        "name": "Starlight Dragon",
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
                        "block_id": "builtin:act_draw_cards",
                        "params": {"player": "tp", "count": 1},
                    }
                ],
            }
        ],
    }
    card_res = svc.create_card(
        pack_key,
        {
            "name": "Starlight Dragon",
            "type": 0x21,
            "atk": 2500,
            "def": 2000,
            "level": 7,
            "effect_text": "Once per turn: Draw 1 card.",
            "visual_program": program,
        },
    )
    passcode = int(card_res["passcode"])

    png_bytes = _make_minimal_png(12, 12)
    art_src = profile.parent / f"{creator_id}_art.png"
    art_src.write_bytes(png_bytes)
    svc.import_art(pack_key, passcode, src_path=str(art_src))

    svc.blocks_create(
        pack_key,
        {
            "block_id": "star_burst",
            "name": "Star Burst",
            "category": "action",
            "shape": "linear_block",
            "lua_template": "Duel.Draw(tp,{{count}},REASON_EFFECT)",
            "inputs": [{"name": "count", "type": "int", "default": 1}],
        },
    )
    svc.mechanics_save(
        pack_key,
        {
            "custom_races": [{"name": "Celestial", "bit": 35, "system_id": 2505}],
            "custom_types": [],
            "custom_setcodes": [],
            "custom_counters": [],
            "keywords": ["Starlight"],
        },
    )

    keypair = load_or_create_creator_keypair(profile / "config" / "keys", creator_id)

    add_friend(profile, "bob-duels", "https://github.com/bob-duels/edopro-custom-packs")
    add_trusted_creator(profile, "bob-duels", display_name="Bob Duels")
    update_settings(profile, {"allow_vanilla_lan_override": True, "conflict_policy": "prefer_existing"})

    state = load_state(profile)
    state["subscriptions"]["bob-duels/ember-pack"] = {
        "creator_id": "bob-duels",
        "pack_id": "ember-pack",
        "pack_key": "bob-duels/ember-pack",
        "source": "https://github.com/bob-duels/edopro-custom-packs",
        "source_url": "https://github.com/bob-duels/edopro-custom-packs",
        "repo_path": "./repositories/packs/bob-duels__ember-pack",
        "compat_sha256": "a" * 64,
    }
    state["tofu_pins"]["bob-duels/ember-pack"] = "b" * 64
    state["creator_pins"]["bob-duels"] = {
        "public_key": "c" * 64,
        "creator_anchor": "github-id:777",
        "creator_handle": "bob-duels",
        "source_origin": "https://github.com/bob-duels/edopro-custom-packs",
        "aliases": [],
    }
    state["local_draft_creator_id"] = "draft-deadbeef"
    state["user_configs_backup"] = str(profile / "config" / ".edopro_studio_user_configs.backup.json")
    save_state(profile, state)

    # Save ephemeral GitHub token that must NOT be bundled by default
    save_pat_token("ghp_ephemeral_secret_token_123456", profile_dir=profile, validate=False)

    # Decks & Replays
    deck_file = profile / "deck" / "starlight_main.ydk"
    deck_file.parent.mkdir(parents=True, exist_ok=True)
    deck_content = f"#created by alice\n#main\n{passcode}\n{passcode}\n#extra\n!side\n"
    deck_file.write_text(deck_content, encoding="utf-8")

    replay_file = profile / "replays" / "match_starlight.yrp"
    replay_file.parent.mkdir(parents=True, exist_ok=True)
    replay_bytes = b"YRP2-STARLIGHT-REPLAY-DATA"
    replay_file.write_bytes(replay_bytes)
    replay_snap = profile / "replays" / "match_starlight.yrp.custom_cards.tar.gz"
    replay_snap.write_bytes(b"\x1f\x8b\x08\x00STUB_SNAPSHOT")

    return {
        "pack_key": pack_key,
        "dir_name": f"{creator_id}__starlight-echo",
        "passcode": passcode,
        "png_bytes": png_bytes,
        "keypair": keypair,
        "deck_content": deck_content,
        "replay_bytes": replay_bytes,
    }


class ProfileBundleTests(unittest.TestCase):
    """Test suite for portable profile bundles, crypto, merge/replace, HTTP API, and CLI."""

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

    def test_roundtrip_export_inspect_import_preserves_everything_and_excludes_github_token(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_bundle_rt_") as td:
            root = Path(td)
            src = root / "src_profile"
            dst = root / "dst_profile"
            info = _populate_rich_profile(src)

            bundle_bytes, manifest = export_profile_bundle(src)
            self.assertEqual(manifest["version"], PROFILE_BUNDLE_VERSION)
            self.assertTrue(manifest["includes_keys"])
            self.assertFalse(manifest["keys_encrypted"])
            self.assertFalse(manifest["includes_auth_token"])
            self.assertEqual(manifest["subscribed_packs"], 1)
            self.assertEqual(manifest["friends_count"], 1)
            self.assertEqual(manifest["decks_count"], 1)
            self.assertEqual(manifest["replays_count"], 2)
            self.assertEqual(len(manifest["workspaces"]), 1)
            self.assertEqual(manifest["workspaces"][0]["card_count"], 1)

            # Ephemeral github_token must NOT be inside the ZIP
            with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn(PROFILE_BUNDLE_FILENAME, names)
                self.assertIn("state.json", names)
                self.assertIn("keys/creator_key.json", names)
                self.assertIn("decks/starlight_main.ydk", names)
                self.assertIn("replays/match_starlight.yrp", names)
                self.assertIn("replays/match_starlight.yrp.custom_cards.tar.gz", names)
                self.assertNotIn("keys/github_token.json", names)
                self.assertNotIn("keys/github_token.enc.json", names)
                state_raw = zf.read("state.json").decode("utf-8")
                self.assertNotIn("ghp_ephemeral_secret_token_123456", state_raw)
                exported_state = json.loads(state_raw)
                self.assertIsNone(exported_state["user_configs_backup"])

            inspected = inspect_profile_bundle(bundle_bytes)
            self.assertTrue(inspected["valid"])
            self.assertFalse(inspected["keys_encrypted"])
            self.assertEqual(inspected["key_creator_ids"], ["alice-creator"])

            imp_res = import_profile_bundle(dst, bundle_bytes, mode="merge")
            self.assertEqual(imp_res["mode"], "merge")
            self.assertEqual(imp_res["keys_installed"], ["alice-creator"])

            # Verify byte-for-byte workspace files (manifest, script, art, block, mechanics)
            src_ws = src / LOCAL_WORKSPACE_REL / "packs" / info["dir_name"]
            dst_ws = dst / LOCAL_WORKSPACE_REL / "packs" / info["dir_name"]
            for rel in (
                "manifest.json",
                "mechanics.json",
                f"scripts/c{info['passcode']}.lua",
                f"pics/{info['passcode']}.png",
                "blocks/star_burst.block.json",
            ):
                self.assertEqual(
                    (dst_ws / rel).read_bytes(),
                    (src_ws / rel).read_bytes(),
                    f"Mismatch in workspace file {rel}",
                )

            # Verify Ed25519 creator keypair byte-for-byte
            src_key = src / "config" / "keys" / "alice-creator.ed25519.json"
            dst_key = dst / "config" / "keys" / "alice-creator.ed25519.json"
            self.assertEqual(dst_key.read_bytes(), src_key.read_bytes())

            # Verify state.json fields
            dst_state = load_state(dst)
            self.assertIn("bob-duels/ember-pack", dst_state["subscriptions"])
            self.assertIn("bob-duels", dst_state["friends"])
            self.assertIn("bob-duels", dst_state["creator_pins"])
            self.assertIn("bob-duels", dst_state["trusted_creators"])
            self.assertEqual(dst_state["tofu_pins"]["bob-duels/ember-pack"], "b" * 64)
            self.assertTrue(dst_state["settings"]["allow_vanilla_lan_override"])
            self.assertEqual(dst_state["local_draft_creator_id"], "draft-deadbeef")

            # Verify decks & replays
            self.assertEqual(
                (dst / "deck" / "starlight_main.ydk").read_text(encoding="utf-8"),
                info["deck_content"],
            )
            self.assertEqual(
                (dst / "replays" / "match_starlight.yrp").read_bytes(),
                info["replay_bytes"],
            )
            self.assertFalse((dst / "config" / "github_token.json").exists())

            # Empty profile export/inspect/import works cleanly
            empty_src = root / "empty_src"
            empty_dst = root / "empty_dst"
            empty_bytes, empty_manifest = export_profile_bundle(empty_src)
            self.assertFalse(empty_manifest["includes_keys"])
            self.assertEqual(empty_manifest["decks_count"], 0)
            self.assertTrue(inspect_profile_bundle(empty_bytes)["valid"])
            empty_imp = import_profile_bundle(empty_dst, empty_bytes)
            self.assertEqual(empty_imp["keys_installed"], [])

            # Opt-in include_auth_token=True bundles github_token.json when explicitly requested
            tok_bytes, tok_manifest = export_profile_bundle(
                src, passphrase="tok-pw", include_auth_token=True
            )
            self.assertTrue(tok_manifest["includes_auth_token"])
            tok_dst = root / "tok_dst"
            import_profile_bundle(tok_dst, tok_bytes, passphrase="tok-pw")
            self.assertTrue((tok_dst / "config" / "github_token.json").is_file())

    def test_encrypted_keys_wrong_passphrase_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_bundle_crypto_") as td:
            root = Path(td)
            src = root / "src"
            dst = root / "dst"
            _populate_rich_profile(src)

            bundle_bytes, manifest = export_profile_bundle(src, passphrase="correct-horse-battery")
            self.assertTrue(manifest["includes_keys"])
            self.assertTrue(manifest["keys_encrypted"])

            with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("keys/creator_key.enc.json", names)
                self.assertNotIn("keys/creator_key.json", names)
                enc_raw = zf.read("keys/creator_key.enc.json").decode("utf-8")
                self.assertNotIn("private_key", enc_raw)

            # Preview without passphrase succeeds and signals passphrase_required
            prev_no_pw = inspect_profile_bundle(bundle_bytes)
            self.assertTrue(prev_no_pw["keys_encrypted"])
            self.assertTrue(prev_no_pw["passphrase_required"])
            self.assertIsNone(prev_no_pw["passphrase_valid"])

            # Wrong passphrase rejected in inspect and import
            with self.assertRaises(ValueError):
                inspect_profile_bundle(bundle_bytes, passphrase="wrong-password")
            with self.assertRaises(ValueError):
                import_profile_bundle(dst, bundle_bytes, passphrase=None)
            with self.assertRaises(ValueError):
                import_profile_bundle(dst, bundle_bytes, passphrase="wrong-password")

            # Correct passphrase succeeds
            prev_ok = inspect_profile_bundle(bundle_bytes, passphrase="correct-horse-battery")
            self.assertTrue(prev_ok["passphrase_valid"])
            self.assertEqual(prev_ok["key_creator_ids"], ["alice-creator"])

            imp_ok = import_profile_bundle(dst, bundle_bytes, passphrase="correct-horse-battery")
            self.assertEqual(imp_ok["keys_installed"], ["alice-creator"])
            self.assertEqual(
                (dst / "config" / "keys" / "alice-creator.ed25519.json").read_bytes(),
                (src / "config" / "keys" / "alice-creator.ed25519.json").read_bytes(),
            )

            # Tamper detection: modify 1 byte in state.json inside ZIP -> SHA-256 fails
            tampered_buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zin, zipfile.ZipFile(
                tampered_buf, "w", compression=zipfile.ZIP_DEFLATED
            ) as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == "state.json":
                        data = data.replace(b"bob-duels", b"eve-duels", 1)
                    zout.writestr(info, data)

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                inspect_profile_bundle(tampered_buf.getvalue())
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                import_profile_bundle(
                    root / "dst_tampered",
                    tampered_buf.getvalue(),
                    passphrase="correct-horse-battery",
                )

            # Path traversal entry in ZIP is rejected
            trav_buf = io.BytesIO()
            with zipfile.ZipFile(trav_buf, "w") as zout:
                zout.writestr("../evil.txt", b"pwn")
            with self.assertRaises(ValueError):
                inspect_profile_bundle(trav_buf.getvalue())

    def test_merge_preserves_local_data_and_replace_swaps_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_bundle_modes_") as td:
            root = Path(td)
            src = root / "src"
            dst = root / "dst"
            _populate_rich_profile(src, creator_id="alice-creator")
            bundle_bytes, _ = export_profile_bundle(src)

            # Populate dst with its own local subscription, friend, workspace, deck, and alice key
            dst_svc = StudioService(profile=dst)
            dst_svc.workspace_init("local-user", "local-pack", display_name="Local Pack")
            dst_svc.create_card(
                "local-user/local-pack",
                {"name": "Local Guardian", "type": 0x21, "atk": 1500, "def": 1500, "level": 4},
            )
            add_friend(dst, "zack-local", "https://github.com/zack-local/edopro-custom-packs")
            dst_state = load_state(dst)
            dst_state["subscriptions"]["zack-local/local-sub"] = {
                "creator_id": "zack-local",
                "pack_id": "local-sub",
                "pack_key": "zack-local/local-sub",
                "source": "https://github.com/zack-local/edopro-custom-packs",
                "repo_path": "./repositories/packs/zack-local__local-sub",
            }
            save_state(dst, dst_state)
            (dst / "deck").mkdir(parents=True, exist_ok=True)
            (dst / "deck" / "local_only.ydk").write_text("#main\n123456\n", encoding="utf-8")

            # Existing local keypair for alice-creator must NOT be overwritten when overwrite_existing_keys=False
            local_alice_key = load_or_create_creator_keypair(dst / "config" / "keys", "alice-creator")
            src_alice_key = json.loads(
                (src / "config" / "keys" / "alice-creator.ed25519.json").read_text(encoding="utf-8")
            )
            self.assertNotEqual(local_alice_key["public_key"], src_alice_key["public_key"])

            # 1. Merge mode (overwrite_existing_keys=False)
            merge_res = import_profile_bundle(
                dst, bundle_bytes, mode="merge", overwrite_existing_keys=False
            )
            self.assertEqual(merge_res["keys_skipped"], ["alice-creator"])
            self.assertEqual(
                json.loads(
                    (dst / "config" / "keys" / "alice-creator.ed25519.json").read_text(encoding="utf-8")
                )["public_key"],
                local_alice_key["public_key"],
            )
            merged_state = load_state(dst)
            self.assertIn("zack-local/local-sub", merged_state["subscriptions"])
            self.assertIn("bob-duels/ember-pack", merged_state["subscriptions"])
            self.assertIn("zack-local", merged_state["friends"])
            self.assertIn("bob-duels", merged_state["friends"])
            self.assertTrue((dst / LOCAL_WORKSPACE_REL / "packs" / "local-user__local-pack").is_dir())
            self.assertTrue((dst / LOCAL_WORKSPACE_REL / "packs" / "alice-creator__starlight-echo").is_dir())
            self.assertTrue((dst / "deck" / "local_only.ydk").is_file())
            self.assertTrue((dst / "deck" / "starlight_main.ydk").is_file())

            # 2. Merge mode with overwrite_existing_keys=True
            merge_ow = import_profile_bundle(
                dst, bundle_bytes, mode="merge", overwrite_existing_keys=True
            )
            self.assertEqual(merge_ow["keys_installed"], ["alice-creator"])
            self.assertEqual(
                json.loads(
                    (dst / "config" / "keys" / "alice-creator.ed25519.json").read_text(encoding="utf-8")
                )["public_key"],
                src_alice_key["public_key"],
            )

            # 3. Replace mode swaps profile contents cleanly (drops local-only items)
            # Re-add a local-only workspace, deck, and unrelated file that shouldn't be touched
            (dst / "EDOPro_sentinel.txt").write_text("keep-unrelated-app-file", encoding="utf-8")
            rep_res = import_profile_bundle(dst, bundle_bytes, mode="replace")
            self.assertEqual(rep_res["mode"], "replace")
            self.assertTrue(rep_res["backup_taken"])
            replaced_state = load_state(dst)
            self.assertNotIn("zack-local/local-sub", replaced_state["subscriptions"])
            self.assertIn("bob-duels/ember-pack", replaced_state["subscriptions"])
            self.assertFalse((dst / LOCAL_WORKSPACE_REL / "packs" / "local-user__local-pack").exists())
            self.assertTrue((dst / LOCAL_WORKSPACE_REL / "packs" / "alice-creator__starlight-echo").is_dir())
            self.assertFalse((dst / "deck" / "local_only.ydk").exists())
            self.assertTrue((dst / "deck" / "starlight_main.ydk").is_file())
            self.assertEqual((dst / "EDOPro_sentinel.txt").read_text(encoding="utf-8"), "keep-unrelated-app-file")

            # 4. Verify rollback backup restores previous profile if swap fails mid-replace
            with mock.patch("studio.core.profile_bundle.shutil.move", side_effect=[None, None, OSError("disk full")]):
                with self.assertRaises(OSError):
                    import_profile_bundle(dst, bundle_bytes, mode="replace")
            # Previous state & workspace must still be intact after rollback
            self.assertTrue((dst / STUDIO_STATE_REL).is_file())
            self.assertTrue((dst / LOCAL_WORKSPACE_REL / "packs" / "alice-creator__starlight-echo").is_dir())

    def test_http_endpoints_and_cli_parity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_bundle_http_cli_") as td:
            root = Path(td)
            src = root / "src"
            dst_http = root / "dst_http"
            dst_cli = root / "dst_cli"
            _populate_rich_profile(src)

            server = self._start_server(src)
            tok = server.session_token

            # CSRF protection on /api/profile/export
            no_tok_status, _, _ = _json_request(server.port, "POST", "/api/profile/export", json_body={})
            self.assertEqual(no_tok_status, 403)

            # JSON export
            exp_status, _, exp_json = _json_request(
                server.port,
                "POST",
                "/api/profile/export",
                token=tok,
                json_body={"passphrase": "http-pass"},
            )
            self.assertEqual(exp_status, 200)
            self.assertTrue(exp_json["ok"])
            self.assertTrue(exp_json["filename"].endswith(".edopro-profile.zip"))
            self.assertTrue(exp_json["manifest"]["keys_encrypted"])
            bundle_b64 = exp_json["bundle_b64"]

            # Raw binary export (?format=raw)
            raw_status, raw_headers, raw_bytes = _http_request(
                server.port,
                "POST",
                "/api/profile/export?format=raw",
                headers={"X-Studio-Token": tok},
                json_body={"passphrase": "http-pass"},
            )
            self.assertEqual(raw_status, 200)
            self.assertEqual(raw_headers.get("content-type"), "application/zip")
            self.assertIn("attachment; filename=", raw_headers.get("content-disposition", ""))
            raw_inspected = inspect_profile_bundle(raw_bytes, passphrase="http-pass")
            self.assertTrue(raw_inspected["valid"])
            self.assertTrue(raw_inspected["passphrase_valid"])
            self.assertEqual(raw_inspected["decks_count"], 1)

            # Preview & Import on a target server
            dst_server = self._start_server(dst_http)
            dst_tok = dst_server.session_token

            bad_prev_status, _, bad_prev_json = _json_request(
                dst_server.port,
                "POST",
                "/api/profile/preview",
                token=dst_tok,
                json_body={"bundle_b64": bundle_b64, "passphrase": "nope"},
            )
            self.assertEqual(bad_prev_status, 400)
            self.assertFalse(bad_prev_json["ok"])

            prev_status, _, prev_json = _json_request(
                dst_server.port,
                "POST",
                "/api/profile/preview",
                token=dst_tok,
                json_body={"bundle_b64": bundle_b64, "passphrase": "http-pass"},
            )
            self.assertEqual(prev_status, 200)
            self.assertTrue(prev_json["valid"])
            self.assertTrue(prev_json["passphrase_valid"])
            self.assertEqual(prev_json["decks_count"], 1)

            imp_status, _, imp_json = _json_request(
                dst_server.port,
                "POST",
                "/api/profile/import",
                token=dst_tok,
                json_body={
                    "bundle_b64": bundle_b64,
                    "mode": "merge",
                    "passphrase": "http-pass",
                    "overwrite_existing_keys": True,
                },
            )
            self.assertEqual(imp_status, 200)
            self.assertTrue(imp_json["ok"])
            self.assertEqual(imp_json["keys_installed"], ["alice-creator"])
            self.assertTrue((dst_http / "deck" / "starlight_main.ydk").is_file())

            # CLI parity: profile export / preview / import
            cli_bundle_path = root / "cli_backup.edopro-profile.zip"
            rc, cli_exp = _run_cli_json(
                [
                    "--profile",
                    str(src),
                    "--json",
                    "profile",
                    "export",
                    "--output",
                    str(cli_bundle_path),
                    "--passphrase",
                    "cli-secret",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_exp["ok"])
            self.assertTrue(cli_bundle_path.is_file())
            self.assertTrue(cli_exp["manifest"]["keys_encrypted"])

            # --no-keys export via CLI
            cli_nokeys_path = root / "cli_nokeys.edopro-profile.zip"
            rc, cli_exp_nk = _run_cli_json(
                [
                    "--profile",
                    str(src),
                    "--json",
                    "profile",
                    "export",
                    "--output",
                    str(cli_nokeys_path),
                    "--no-keys",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertFalse(cli_exp_nk["manifest"]["includes_keys"])

            rc, cli_prev = _run_cli_json(
                [
                    "--profile",
                    str(dst_cli),
                    "--json",
                    "profile",
                    "preview",
                    str(cli_bundle_path),
                    "--passphrase",
                    "cli-secret",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_prev["valid"])
            self.assertTrue(cli_prev["passphrase_valid"])

            rc, cli_imp = _run_cli_json(
                [
                    "--profile",
                    str(dst_cli),
                    "--json",
                    "profile",
                    "import",
                    str(cli_bundle_path),
                    "--mode",
                    "replace",
                    "--passphrase",
                    "cli-secret",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_imp["ok"])
            self.assertEqual(cli_imp["mode"], "replace")
            self.assertEqual(
                (dst_cli / "config" / "keys" / "alice-creator.ed25519.json").read_bytes(),
                (src / "config" / "keys" / "alice-creator.ed25519.json").read_bytes(),
            )


if __name__ == "__main__":
    unittest.main()
