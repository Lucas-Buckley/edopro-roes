"""Unit and integration tests for GitHub OAuth Device Flow, release bundling, Private Art Vault, and room hosting."""

from __future__ import annotations

import base64
import json
import sqlite3
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.core.sync_engine import sync_pack_artwork
from studio.net import upnp
from studio.net.room_host import (
    ROOM_CODE_PREFIX,
    RoomHostManager,
    decode_room_code,
    discover_best_endpoints,
    encode_room_code,
)
from studio.publish.art_vault import (
    VAULT_INVITE_PREFIX,
    VAULT_MANIFEST_PATH,
    ArtVaultError,
    create_or_sync_private_vault,
    decode_vault_invite,
    encode_vault_invite,
    fetch_vault_art_file,
)
from studio.publish.card_renderer import TYPE_EFFECT, TYPE_MONSTER, render_procedural_card_png
from studio.publish.github_auth import (
    clear_github_token,
    load_github_token,
    poll_device_flow,
    save_github_token,
    start_device_flow,
)
from studio.publish.github_release import (
    build_publishable_bundle,
    publish_to_github_release,
)

_CDB_SCHEMA = """
CREATE TABLE datas (
    id INTEGER PRIMARY KEY,
    ot INTEGER,
    alias INTEGER,
    setcode INTEGER,
    type INTEGER,
    atk INTEGER,
    def INTEGER,
    level INTEGER,
    race INTEGER,
    attribute INTEGER,
    category INTEGER
);
CREATE TABLE texts (
    id INTEGER PRIMARY KEY,
    name TEXT,
    desc TEXT,
    str1 TEXT, str2 TEXT, str3 TEXT, str4 TEXT,
    str5 TEXT, str6 TEXT, str7 TEXT, str8 TEXT,
    str9 TEXT, str10 TEXT, str11 TEXT, str12 TEXT,
    str13 TEXT, str14 TEXT, str15 TEXT, str16 TEXT
);
"""


class _MockHttpResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> _MockHttpResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _make_sample_pack(pack_dir: Path, passcodes: tuple[int, ...] = (990700001, 990700002)) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    cdb_path = pack_dir / "vault_test.cdb"
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(_CDB_SCHEMA)
        for idx, code in enumerate(passcodes, start=1):
            conn.execute(
                "INSERT INTO datas VALUES (?, 3, 0, 0x8200, ?, 2400, 1900, 7, 1, 32, 0)",
                (code, TYPE_MONSTER | TYPE_EFFECT),
            )
            conn.execute(
                "INSERT INTO texts VALUES (?, ?, ?, " + ", ".join("''" for _ in range(16)) + ")",
                (code, f"Vault Sovereign {idx}", f"Effect text for card {idx}."),
            )
        conn.commit()
    finally:
        conn.close()

    (pack_dir / "strings.conf").write_text("!setname 0x8200 Vault\n", encoding="utf-8")
    (pack_dir / "script").mkdir(parents=True, exist_ok=True)
    (pack_dir / "pics").mkdir(parents=True, exist_ok=True)
    for idx, code in enumerate(passcodes, start=1):
        (pack_dir / "script" / f"c{code}.lua").write_text(
            f"-- Card {code}\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n",
            encoding="utf-8",
        )
        (pack_dir / "pics" / f"{code}.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + f"ART-{idx}".encode("ascii")
        )


def _assert_valid_421x614_png(test: unittest.TestCase, raw: bytes) -> None:
    test.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
    length, chunk_type = struct.unpack(">I4s", raw[8:16])
    test.assertEqual(chunk_type, b"IHDR")
    test.assertEqual(length, 13)
    width, height = struct.unpack(">II", raw[16:24])
    test.assertEqual((width, height), (421, 614))


class TestGitHubOAuthDeviceFlow(unittest.TestCase):
    """Verify OAuth Device Flow start/poll state transitions and token persistence."""

    def test_device_flow_start_poll_states_and_token_store(self) -> None:
        poll_queue: list[tuple[int, dict[str, Any]]] = [
            (200, {"error": "authorization_pending"}),
            (200, {"error": "slow_down", "interval": 10}),
            (200, {"access_token": "gho_mocktoken_123", "token_type": "bearer", "scope": "repo"}),
            (200, {"error": "expired_token", "error_description": "The device code has expired."}),
        ]

        def mock_http(req: Any, **_kwargs: Any) -> _MockHttpResponse:
            url = req.full_url
            if url.endswith("/login/device/code"):
                return _MockHttpResponse(
                    200,
                    json.dumps(
                        {
                            "device_code": "dev_code_abc",
                            "user_code": "ABCD-1234",
                            "verification_uri": "https://github.com/login/device",
                            "expires_in": 900,
                            "interval": 5,
                        }
                    ).encode("utf-8"),
                )
            if url.endswith("/login/oauth/access_token"):
                status, payload = poll_queue.pop(0)
                return _MockHttpResponse(status, json.dumps(payload).encode("utf-8"))
            if url.endswith("/user"):
                return _MockHttpResponse(
                    200,
                    json.dumps({"login": "alice", "name": "Alice", "id": 42}).encode("utf-8"),
                )
            return _MockHttpResponse(404, b"{}")

        started = start_device_flow(client_id="client-xyz", scopes="repo", http_fn=mock_http)
        self.assertEqual(started["device_code"], "dev_code_abc")
        self.assertEqual(started["user_code"], "ABCD-1234")
        self.assertEqual(started["verification_uri"], "https://github.com/login/device")

        p1 = poll_device_flow("client-xyz", "dev_code_abc", http_fn=mock_http)
        self.assertEqual(p1["status"], "pending")
        self.assertEqual(p1["error"], "authorization_pending")

        p2 = poll_device_flow("client-xyz", "dev_code_abc", http_fn=mock_http)
        self.assertEqual(p2["status"], "pending")
        self.assertTrue(p2.get("slow_down"))
        self.assertEqual(p2.get("interval"), 10)

        p3 = poll_device_flow("client-xyz", "dev_code_abc", http_fn=mock_http)
        self.assertEqual(p3["status"], "authorized")
        self.assertEqual(p3["token"], "gho_mocktoken_123")
        self.assertEqual(p3["user"]["login"], "alice")

        p4 = poll_device_flow("client-xyz", "dev_code_abc", http_fn=mock_http)
        self.assertEqual(p4["status"], "expired")
        self.assertEqual(p4["error"], "expired_token")

        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            save_github_token(
                "gho_mocktoken_123", profile_dir=profile, use_keychain=False
            )
            self.assertEqual(
                load_github_token(profile_dir=profile, use_keychain=False),
                "gho_mocktoken_123",
            )
            self.assertTrue(
                clear_github_token(profile_dir=profile, use_keychain=False)
            )
            self.assertIsNone(
                load_github_token(profile_dir=profile, use_keychain=False)
            )


class TestGitHubReleaseAndPrivateVault(unittest.TestCase):
    """Verify public vs private_vault releases, incremental vault sync, invites, and procedural fallback."""

    def test_public_and_private_vault_release_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack_src"
            _make_sample_pack(src)

            public_bundle = build_publishable_bundle(
                src,
                creator_id="alice",
                pack_id="vault-pack",
                out_dir=root / "dist_public",
                key_dir=root / "keys",
                art_privacy="public",
            )
            self.assertIsNotNone(public_bundle["art_archive_path"])

            private_bundle = build_publishable_bundle(
                src,
                creator_id="alice",
                pack_id="vault-pack",
                out_dir=root / "dist_private",
                key_dir=root / "keys",
                art_privacy="private_vault",
            )
            self.assertIsNone(private_bundle["art_archive_path"])
            self.assertEqual(
                private_bundle["pack_descriptor"]["art_privacy"], "private_vault"
            )

            uploaded_names: list[str] = []

            def mock_release_api(req: Any, **_kwargs: Any) -> _MockHttpResponse:
                url = req.full_url
                method = req.get_method()
                if method == "GET" and url.endswith("/repos/alice/edopro-custom-packs"):
                    return _MockHttpResponse(200, json.dumps({"id": 1, "name": "edopro-custom-packs"}).encode("utf-8"))
                if method == "GET" and "/releases/tags/" in url:
                    return _MockHttpResponse(404, json.dumps({"message": "Not Found"}).encode("utf-8"))
                if method == "POST" and url.endswith("/releases"):
                    return _MockHttpResponse(
                        201,
                        json.dumps(
                            {
                                "id": 99,
                                "html_url": "https://github.com/alice/edopro-custom-packs/releases/tag/v1.0.0",
                                "upload_url": "https://uploads.github.com/repos/alice/edopro-custom-packs/releases/99/assets{?name,label}",
                                "assets": [],
                            }
                        ).encode("utf-8"),
                    )
                if method == "POST" and "uploads.github.com" in url:
                    name = url.split("name=")[-1]
                    uploaded_names.append(name)
                    return _MockHttpResponse(
                        201,
                        json.dumps(
                            {
                                "id": len(uploaded_names),
                                "name": name,
                                "size": len(req.data or b""),
                                "browser_download_url": f"https://github.com/alice/edopro-custom-packs/releases/download/v1.0.0/{name}",
                            }
                        ).encode("utf-8"),
                    )
                return _MockHttpResponse(404, b"{}")

            pub_res = publish_to_github_release(
                "tok",
                "alice",
                "edopro-custom-packs",
                "v1.0.0",
                public_bundle,
                include_public_art=True,
                http_fn=mock_release_api,
            )
            self.assertIn("pack.json", uploaded_names)
            self.assertIn("art-pack.tar.gz", uploaded_names)
            self.assertIn("990700001.png", uploaded_names)
            self.assertTrue(pub_res["pack_json_url"].endswith("/pack.json"))

            uploaded_names.clear()
            publish_to_github_release(
                "tok",
                "alice",
                "edopro-custom-packs",
                "v1.0.1",
                private_bundle,
                include_public_art=True,
                http_fn=mock_release_api,
            )
            # Private vault release MUST omit copyrighted PNGs and art-pack.tar.gz.
            self.assertEqual(
                uploaded_names,
                ["pack.json", "alice__vault-pack-pack.tar.gz", "alice__vault-pack-pack.sha256"],
            )

    def test_private_vault_incremental_sync_invite_and_unauthorized_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pics_dir = root / "pics"
            pics_dir.mkdir(parents=True, exist_ok=True)
            pic1 = b"\x89PNG\r\n\x1a\nVAULT1"
            pic2 = b"\x89PNG\r\n\x1a\nVAULT2"
            (pics_dir / "990700001.png").write_bytes(pic1)
            (pics_dir / "990700002.png").write_bytes(pic2)

            vault_files: dict[str, bytes] = {}
            valid_token = "ghp_vault_write_token"
            friend_read_token = "github_pat_friend_read"

            def mock_vault_http(req: Any, **_kwargs: Any) -> _MockHttpResponse:
                url = req.full_url
                method = req.get_method()
                auth = req.headers.get("Authorization", "")
                if auth not in (f"Bearer {valid_token}", f"Bearer {friend_read_token}"):
                    return _MockHttpResponse(401, json.dumps({"message": "Bad credentials"}).encode("utf-8"))

                if method == "GET" and url.endswith("/repos/alice/edopro-art-vault"):
                    return _MockHttpResponse(
                        200,
                        json.dumps({"private": True, "default_branch": "main"}).encode("utf-8"),
                    )
                if method == "GET" and "/git/trees/" in url:
                    import hashlib

                    tree = [
                        {
                            "path": p,
                            "type": "blob",
                            "sha": hashlib.sha1(
                                f"blob {len(data)}\0".encode("ascii") + data
                            ).hexdigest(),
                        }
                        for p, data in sorted(vault_files.items())
                    ]
                    return _MockHttpResponse(200, json.dumps({"tree": tree}).encode("utf-8"))
                if method == "GET" and "/contents/" in url:
                    rel_part = url.split("/contents/", 1)[1].split("?", 1)[0]
                    if rel_part in vault_files:
                        return _MockHttpResponse(200, vault_files[rel_part])
                    return _MockHttpResponse(404, json.dumps({"message": "Not Found"}).encode("utf-8"))
                if method == "PUT" and "/contents/" in url:
                    rel_part = url.split("/contents/", 1)[1].split("?", 1)[0]
                    payload = json.loads((req.data or b"{}").decode("utf-8"))
                    vault_files[rel_part] = base64.b64decode(payload["content"])
                    return _MockHttpResponse(201, json.dumps({"content": {"path": rel_part}}).encode("utf-8"))
                return _MockHttpResponse(404, b"{}")

            # Reject public repo.
            with self.assertRaises(ArtVaultError):
                create_or_sync_private_vault(
                    valid_token,
                    "alice",
                    "public-repo",
                    pics_dir,
                    http_fn=lambda _req, **_kw: _MockHttpResponse(
                        200, json.dumps({"private": False}).encode("utf-8")
                    ),
                )

            # First sync uploads both PNGs + manifest.
            sync1 = create_or_sync_private_vault(
                valid_token, "alice", "edopro-art-vault", pics_dir, http_fn=mock_vault_http
            )
            self.assertEqual(sync1["uploaded"], ["pics/990700001.png", "pics/990700002.png"])
            self.assertEqual(sync1["skipped"], [])
            self.assertIn(VAULT_MANIFEST_PATH, vault_files)

            # Modify only card 2 PNG -> second sync skips card 1 and uploads only card 2.
            pic2_new = b"\x89PNG\r\n\x1a\nVAULT2-NEW"
            (pics_dir / "990700002.png").write_bytes(pic2_new)
            sync2 = create_or_sync_private_vault(
                valid_token, "alice", "edopro-art-vault", pics_dir, http_fn=mock_vault_http
            )
            self.assertEqual(sync2["skipped"], ["pics/990700001.png"])
            self.assertEqual(sync2["uploaded"], ["pics/990700002.png"])

            # Encode / decode EDOPRO-VAULT-... invite code.
            invite = encode_vault_invite(
                "alice",
                "edopro-art-vault",
                read_token=friend_read_token,
                pack_key="alice/vault-pack",
            )
            self.assertTrue(invite.startswith(VAULT_INVITE_PREFIX))
            decoded = decode_vault_invite(invite)
            self.assertEqual(decoded["owner"], "alice")
            self.assertEqual(decoded["vault_repo"], "edopro-art-vault")
            self.assertEqual(decoded["read_token"], friend_read_token)
            self.assertEqual(decoded["pack_key"], "alice/vault-pack")

            with self.assertRaises(ValueError):
                decode_vault_invite("INVALID-INVITE")

            # Authorized fetch succeeds.
            fetched = fetch_vault_art_file(
                {"invite_code": invite}, "990700002.png", http_fn=mock_vault_http
            )
            self.assertEqual(fetched, pic2_new)

            # Unauthorized fetch fails with ArtVaultError(401), and sync_pack_artwork falls back to 421x614 procedural PNG.
            with self.assertRaises(ArtVaultError) as unauth_ctx:
                fetch_vault_art_file(
                    {"owner": "alice", "vault_repo": "edopro-art-vault", "read_token": "bad"},
                    "990700001.png",
                    http_fn=mock_vault_http,
                )
            self.assertEqual(unauth_ctx.exception.status, 401)

            stage_pack = root / "stage_pack"
            _make_sample_pack(stage_pack, passcodes=(990700001,))
            (stage_pack / "pics" / "990700001.png").unlink()
            art_res = sync_pack_artwork(
                stage_pack,
                {
                    "creator_id": "alice",
                    "pack_id": "vault-pack",
                    "art_privacy": "private_vault",
                    "art_fallback_mode": "procedural",
                    "art_files": {"pics/990700001.png": "a" * 64},
                },
                vault_cfg={"owner": "alice", "vault_repo": "edopro-art-vault", "read_token": "bad"},
                http_fn=mock_vault_http,
            )
            self.assertEqual(len(art_res["art_failed_cards"]), 1)
            self.assertEqual(art_res["fallback_rendered"], ["pics/990700001.png"])
            fallback_bytes = (stage_pack / "pics" / "990700001.png").read_bytes()
            _assert_valid_421x614_png(self, fallback_bytes)

            # Direct card_renderer sanity check.
            direct_png = render_procedural_card_png(
                {"passcode": 990700001, "name": "Direct Check", "type": TYPE_MONSTER | TYPE_EFFECT}
            )
            _assert_valid_421x614_png(self, direct_png)


class TestRoomCodeEndpointsUpnpAndHostManager(unittest.TestCase):
    """Verify room invite encoding/decoding, endpoint discovery, fast UPnP timeout, and RoomHostManager."""

    def test_room_code_roundtrip_and_malformed_rejection(self) -> None:
        payload = {
            "host": "100.88.12.34",
            "port": 7911,
            "room_name": "ROES Custom Lobby",
            "room_password": "secret",
            "host_creator_id": "lucas-buckley",
            "host_display_name": "Lucas",
            "transport_hint": "tailscale",
            "required_packs": [
                {
                    "pack_key": "lucas-buckley/roes",
                    "source_url": "https://github.com/lucas-buckley/edopro-custom-packs",
                    "compat_sha256": "a" * 64,
                    "public_key": "b" * 64,
                }
            ],
        }
        code = encode_room_code(payload)
        self.assertTrue(code.startswith(ROOM_CODE_PREFIX))
        decoded = decode_room_code(code)
        self.assertEqual(decoded, payload)

        for bad in (
            "NOT-A-ROOM-CODE",
            ROOM_CODE_PREFIX,
            ROOM_CODE_PREFIX + "!!!invalid!!!",
            code[:-2],
        ):
            with self.assertRaises(ValueError):
                decode_room_code(bad)

    def test_discover_endpoints_upnp_fast_timeout_and_host_lifecycle(self) -> None:
        discovery = discover_best_endpoints(port=7911, try_upnp=False)
        self.assertEqual(discovery["port"], 7911)
        self.assertTrue(discovery["endpoints"])
        self.assertEqual(discovery["primary_endpoint"], discovery["endpoints"][0])
        self.assertTrue(discovery["status_badge"])
        self.assertTrue(discovery["guidance"])

        # Fast-timeout UPnP check must complete quickly without hanging.
        t0 = time.monotonic()
        upnp_res = upnp.try_forward_port(7911, protocol="TCP", timeout=0.15)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.0)
        self.assertIn("ok", upnp_res)
        self.assertIn("method", upnp_res)

        invalid_upnp = upnp.try_forward_port(0, protocol="ICMP", timeout=0.1)
        self.assertFalse(invalid_upnp["ok"])

        # RoomHostManager start -> status -> stop lifecycle with a real child process.
        with RoomHostManager() as mgr:
            status = mgr.start(
                port=17911,
                room_name="Integration Room",
                room_password="pw",
                host_creator_id="alice",
                host_display_name="Alice",
                try_upnp=False,
                edopro_binary=sys.executable,
                edopro_args=["-c", "import time; time.sleep(10)"],
            )
            self.assertTrue(status["active"])
            self.assertTrue(status["process_running"])
            self.assertIsNotNone(status["process_pid"])
            self.assertTrue(str(status["room_code"]).startswith(ROOM_CODE_PREFIX))
            decoded = decode_room_code(status["room_code"])
            self.assertEqual(decoded["port"], 17911)
            self.assertEqual(decoded["room_name"], "Integration Room")

            stopped = mgr.stop()
            self.assertTrue(stopped["ok"])
            self.assertTrue(stopped["was_active"])
            self.assertTrue(stopped["process_stopped"])
            self.assertFalse(mgr.active)
            self.assertFalse(mgr.is_process_running())


if __name__ == "__main__":
    unittest.main()
