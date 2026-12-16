"""Tests for Option 1 verified host identity, creator-level TOFU, migration, and anti-impersonation."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

from studio.core.crypto_tofu import (
    export_creator_keypair,
    generate_keypair,
    import_creator_keypair,
    sign_creator_catalog,
    verify_creator_catalog_signature,
)
from studio.core.sync_engine import (
    SecurityError,
    fetch_creator_catalog,
    load_state,
    sync_pack_from_source,
)
from studio.publish.github_release import (
    GitHubReleaseError,
    build_creator_catalog,
    build_publishable_bundle,
    publish_to_github_release,
)
from studio.server import StudioService, create_studio_server


def _create_signed_http_pack(
    root: Path,
    *,
    creator_id: str,
    pack_id: str,
    keypair: dict[str, str],
    creator_anchor: str = "",
    source_url: str = "",
    moved_to: str = "",
    passcode: int = 999111001,
    card_name: str = "Anchor Knight",
) -> Path:
    """Build a minimal signed pack directory for HTTP sync/migration tests."""
    pack_dir = root / f"{creator_id}__{pack_id}"
    (pack_dir / "script").mkdir(parents=True, exist_ok=True)
    cdb_path = pack_dir / "cards.cdb"
    conn = sqlite3.connect(cdb_path)
    try:
        conn.execute(
            "CREATE TABLE datas(id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER, "
            "type INTEGER, atk INTEGER, def INTEGER, level INTEGER, race INTEGER, attribute INTEGER, category INTEGER)"
        )
        conn.execute("CREATE TABLE texts(id INTEGER PRIMARY KEY, name TEXT, desc TEXT)")
        conn.execute(
            "INSERT INTO datas VALUES (?, 3, 0, 0, 33, 2000, 1500, 4, 1, 1, 0)",
            (passcode,),
        )
        conn.execute(
            "INSERT INTO texts VALUES (?, ?, ?)",
            (passcode, card_name, "Effect text."),
        )
        conn.commit()
    finally:
        conn.close()

    (pack_dir / "script" / f"c{passcode}.lua").write_text(
        "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n",
        encoding="utf-8",
    )

    out_dir = pack_dir / "_dist"
    key_dir = pack_dir / "_keys"
    import_creator_keypair(
        key_dir,
        creator_id,
        {
            "creator_id": creator_id,
            "public_key": keypair["public_key"],
            "private_key": keypair["private_key"],
        },
    )
    bundle = build_publishable_bundle(
        pack_dir,
        creator_id=creator_id,
        pack_id=pack_id,
        out_dir=out_dir,
        key_dir=key_dir,
        pack_version="1.0.0",
        display_name=pack_id,
        source_url=source_url or f"https://github.com/{creator_id}/edopro-custom-packs",
        creator_anchor=creator_anchor or None,
        creator_handle=creator_id,
        moved_to=moved_to or None,
    )
    (pack_dir / "pack.json").write_bytes(Path(bundle["pack_json_path"]).read_bytes())
    (pack_dir / f"{creator_id}__{pack_id}-pack.tar.gz").write_bytes(
        Path(bundle["archive_path"]).read_bytes()
    )
    return pack_dir


class _MockHttpResponse:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self._body = body

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        return None

    def __enter__(self) -> "_MockHttpResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _build_mock_http_fn(url_map: dict[str, bytes]) -> Any:
    def _http_fn(req: Any, timeout: float = 30) -> _MockHttpResponse:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url in url_map:
            return _MockHttpResponse(200, {"Content-Type": "application/octet-stream"}, url_map[url])
        return _MockHttpResponse(404, {"Content-Type": "text/plain"}, b"Not Found")

    return _http_fn


def _pack_url_entries(base_url: str, pack_dir: Path, creator_id: str, pack_id: str) -> dict[str, bytes]:
    clean = base_url.rstrip("/")
    tar_name = f"{creator_id}__{pack_id}-pack.tar.gz"
    return {
        f"{clean}/pack.json": (pack_dir / "pack.json").read_bytes(),
        f"{clean}/{tar_name}": (pack_dir / tar_name).read_bytes(),
    }


class TestVerifiedCreatorIdentityAndAntiImpersonation(unittest.TestCase):
    """Verify Option 1 anti-fragmentation, anti-impersonation, migration, and key rotation."""

    def test_persistent_draft_identity_autobinds_and_backfills_source_url(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile"
            (profile / "config").mkdir(parents=True)
            svc = StudioService(profile=profile)

            with (
                mock.patch("studio.server.resolve_github_token", return_value=None),
            ):
                ident1 = svc.get_creator_identity()
                ident2 = svc.get_creator_identity()
                self.assertFalse(ident1["verified"])
                self.assertTrue(ident1["is_draft"])
                self.assertRegex(ident1["creator_id"], r"^draft-[0-9a-f]{8}$")
                self.assertEqual(ident1["creator_id"], ident2["creator_id"])

                ws1 = svc.workspace_init(None, "astral-knights", display_name="Astral Knights")
                ws2 = svc.workspace_init(None, "star-relics", display_name="Star Relics")
                self.assertEqual(ws1["creator_id"], ident1["creator_id"])
                self.assertEqual(ws2["creator_id"], ident1["creator_id"])

                created_card = svc.create_card(
                    ws1["pack_key"],
                    {"name": "Draft Paladins", "type": 0x21, "atk": 1800, "def": 1200, "level": 4},
                    lua_source="local s,id=GetID()\nfunction s.initial_effect(c)\nend\n",
                )
                draft_passcode = int(created_card["passcode"])

            captured_publish: dict[str, Any] = {}

            def _fake_publish(token: str, owner: str, repo_name: str, tag: str, bundle: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
                captured_publish["owner"] = owner
                captured_publish["repo_name"] = repo_name
                captured_publish["bundle"] = bundle
                captured_publish["kwargs"] = kwargs
                return {"ok": True, "html_url": f"https://github.com/{owner}/{repo_name}/releases/tag/{tag}"}

            with (
                mock.patch("studio.server.resolve_github_token", return_value="gho_fake_token"),
                mock.patch(
                    "studio.server.get_authenticated_user",
                    return_value={"login": "Real-Creator", "id": 12345678, "name": "Real Creator"},
                ),
                mock.patch("studio.server.publish_to_github_release", side_effect=_fake_publish),
            ):
                pub_res = svc.publish_pack(ws1["pack_key"])

            self.assertTrue(pub_res["ok"])
            self.assertEqual(pub_res["pack_key"], "real-creator/astral-knights")
            self.assertEqual(pub_res["creator_anchor"], "github-id:12345678")

            # Existing draft card passcode stays unchanged so .ydk decks never break
            cards_after = svc.list_cards("real-creator/astral-knights")["cards"]
            self.assertEqual([int(c["passcode"]) for c in cards_after], [draft_passcode])

            # source_url was auto-backfilled and anchor was embedded in signed pack.json
            pack_desc = json.loads(
                Path(captured_publish["bundle"]["pack_json_path"]).read_text(encoding="utf-8")
            )
            self.assertEqual(
                pack_desc["source_url"], "https://github.com/Real-Creator/edopro-custom-packs"
            )
            self.assertEqual(pack_desc["creator_anchor"], "github-id:12345678")
            self.assertEqual(captured_publish["kwargs"]["creator_anchor"], "github-id:12345678")
            self.assertIsNotNone(captured_publish["kwargs"]["keypair"])

            # Signing key export / import round-trip
            exported = svc.creator_key_export("real-creator")
            self.assertEqual(exported["creator_id"], "real-creator")
            reimported = svc.creator_key_import("backup-alias", exported["keypair"])
            self.assertEqual(reimported["public_key"], exported["keypair"]["public_key"])

    def test_catalog_consistency_guard_rejects_mixed_identities(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_root = Path(td)
            kp_a = generate_keypair()
            kp_b = generate_keypair()
            pack_a = _create_signed_http_pack(
                src_root,
                creator_id="alice",
                pack_id="pack-a",
                keypair=kp_a,
                creator_anchor="github-id:101",
            )
            desc_a = json.loads((pack_a / "pack.json").read_text(encoding="utf-8"))
            existing_cat = build_creator_catalog(
                "alice",
                [desc_a],
                creator_anchor="github-id:101",
                keypair=kp_a,
            )
            ok_sig, status, _ = verify_creator_catalog_signature(existing_cat)
            self.assertTrue(ok_sig, status)

            # Different creator_id & anchor must be rejected when existing catalog exists
            pack_b = _create_signed_http_pack(
                src_root,
                creator_id="bob",
                pack_id="pack-b",
                keypair=kp_b,
                creator_anchor="github-id:202",
                passcode=999222001,
            )
            desc_b = json.loads((pack_b / "pack.json").read_text(encoding="utf-8"))
            (pack_b / "bob__pack-b-pack.sha256").write_text(
                "0" * 64 + "  bob__pack-b-pack.tar.gz\n",
                encoding="utf-8",
            )
            bundle_b = {
                "pack_json_path": str(pack_b / "pack.json"),
                "archive_path": str(pack_b / "bob__pack-b-pack.tar.gz"),
                "sha256_path": str(pack_b / "bob__pack-b-pack.sha256"),
                "pack_descriptor": desc_b,
                "keypair_public_key": kp_b["public_key"],
            }

            cat_bytes = json.dumps(existing_cat).encode("utf-8")

            def _mock_gh_http(req: Any, timeout: float = 30) -> _MockHttpResponse:
                url = req.full_url if hasattr(req, "full_url") else str(req)
                method = req.get_method() if hasattr(req, "get_method") else "GET"
                if method == "GET" and url.endswith("/repos/alice/edopro-custom-packs"):
                    return _MockHttpResponse(200, {}, json.dumps({"full_name": "alice/edopro-custom-packs"}).encode("utf-8"))
                if method == "GET" and "/releases/tags/latest" in url:
                    return _MockHttpResponse(
                        200,
                        {},
                        json.dumps(
                            {
                                "id": 1,
                                "tag_name": "creator-catalog",
                                "assets": [{"name": "creator-index.json", "browser_download_url": "https://cdn.example/creator-index.json"}],
                            }
                        ).encode("utf-8"),
                    )
                if method == "GET" and url == "https://cdn.example/creator-index.json":
                    return _MockHttpResponse(200, {}, cat_bytes)
                if "/releases" in url:
                    return _MockHttpResponse(200, {}, json.dumps({"id": 2, "tag_name": "v1", "assets": []}).encode("utf-8"))
                return _MockHttpResponse(404, {}, b"")

            with self.assertRaises(GitHubReleaseError) as ctx:
                publish_to_github_release(
                    "tok",
                    "alice",
                    "edopro-custom-packs",
                    "v1.0.0",
                    bundle_b,
                    update_catalog=True,
                    creator_anchor="github-id:202",
                    keypair=kp_b,
                    http_fn=_mock_gh_http,
                )
            self.assertIn("anchor mismatch", str(ctx.exception).lower())

    def test_cross_pack_impersonation_takeover_and_origin_mismatch_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = root / "profile"
            (profile / "config").mkdir(parents=True)

            kp_alice = generate_keypair()
            kp_attacker = generate_keypair()

            p_alice_1 = _create_signed_http_pack(
                root / "src1",
                creator_id="alice",
                pack_id="pack-1",
                keypair=kp_alice,
                creator_anchor="github-id:101",
                source_url="https://github.com/alice/edopro-custom-packs",
                passcode=999100001,
            )
            p_fake_2 = _create_signed_http_pack(
                root / "src2",
                creator_id="alice",
                pack_id="pack-2",
                keypair=kp_attacker,
                creator_anchor="github-id:999",
                source_url="https://github.com/alice/edopro-custom-packs",
                passcode=999100002,
            )
            p_origin_spoof = _create_signed_http_pack(
                root / "src3",
                creator_id="alice",
                pack_id="pack-3",
                keypair=kp_alice,
                creator_anchor="github-id:101",
                source_url="https://github.com/real-alice/edopro-custom-packs",
                passcode=999100003,
            )

            urls: dict[str, bytes] = {}
            urls.update(_pack_url_entries("https://github.com/alice/edopro-custom-packs/releases/download/v1", p_alice_1, "alice", "pack-1"))
            urls.update(_pack_url_entries("https://github.com/alice/edopro-custom-packs/releases/download/v2", p_fake_2, "alice", "pack-2"))
            urls.update(_pack_url_entries("https://github.com/evil/repo/releases/download/v3", p_origin_spoof, "alice", "pack-3"))
            http_fn = _build_mock_http_fn(urls)

            # Subscribe first pack from real alice
            res1 = sync_pack_from_source(
                profile,
                "https://github.com/alice/edopro-custom-packs/releases/download/v1/pack.json",
                allow_unsigned=False,
                no_vendor_check=True,
                http_fn=http_fn,
            )
            self.assertTrue(res1["ok"])
            st_alice = load_state(profile)
            self.assertEqual(
                st_alice["subscriptions"]["alice/pack-1"]["creator_anchor"],
                "github-id:101",
            )
            self.assertEqual(
                st_alice["creator_pins"]["alice"]["creator_anchor"],
                "github-id:101",
            )

            # Attacker tries publishing alice/pack-2 with a different key -> blocked by creator_pins!
            with self.assertRaises(SecurityError) as imp_ctx:
                sync_pack_from_source(
                    profile,
                    "https://github.com/alice/edopro-custom-packs/releases/download/v2/pack.json",
                    allow_unsigned=False,
                    no_vendor_check=True,
                    http_fn=http_fn,
                )
            self.assertEqual(imp_ctx.exception.reason, "creator_key_mismatch")

            # Pack served from github.com/evil/repo claiming github.com/real-alice -> blocked by origin check!
            with self.assertRaises(SecurityError) as orig_ctx:
                sync_pack_from_source(
                    profile,
                    "https://github.com/evil/repo/releases/download/v3/pack.json",
                    allow_unsigned=False,
                    no_vendor_check=True,
                    http_fn=http_fn,
                )
            self.assertEqual(orig_ctx.exception.reason, "origin_mismatch")

    def test_rename_moved_to_and_key_rotation_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profile = root / "profile"
            (profile / "config").mkdir(parents=True)

            kp_a = generate_keypair()
            kp_b = generate_keypair()

            # 1. Original subscription: old-alice/chronicles (anchor github-id:101, key A)
            p_old = _create_signed_http_pack(
                root / "src_old",
                creator_id="old-alice",
                pack_id="chronicles",
                keypair=kp_a,
                creator_anchor="github-id:101",
                source_url="https://github.com/old-alice/edopro-custom-packs",
                passcode=999300001,
                card_name="Chronicles v1",
            )
            # 2. Username rename: new-alice/chronicles (same github-id:101, same key A)
            p_renamed = _create_signed_http_pack(
                root / "src_renamed",
                creator_id="new-alice",
                pack_id="chronicles",
                keypair=kp_a,
                creator_anchor="github-id:101",
                source_url="https://github.com/new-alice/edopro-custom-packs",
                passcode=999300001,
                card_name="Chronicles v2 Renamed",
            )
            # 3. Signed moved_to redirect from GitHub to GitLab + forged moved_to destination with wrong key
            p_moved_stub = _create_signed_http_pack(
                root / "src_moved_stub",
                creator_id="new-alice",
                pack_id="chronicles",
                keypair=kp_a,
                creator_anchor="github-id:101",
                source_url="https://github.com/new-alice/edopro-custom-packs",
                moved_to="https://gitlab.example.org/alice/packs/releases/v3",
                passcode=999300001,
            )
            p_moved_target = _create_signed_http_pack(
                root / "src_moved_target",
                creator_id="new-alice",
                pack_id="chronicles",
                keypair=kp_a,
                creator_anchor="github-id:101",
                source_url="https://gitlab.example.org/alice/packs",
                passcode=999300001,
                card_name="Chronicles v3 GitLab",
            )
            p_rotated = _create_signed_http_pack(
                root / "src_rotated",
                creator_id="new-alice",
                pack_id="chronicles",
                keypair=kp_b,
                creator_anchor="github-id:101",
                source_url="https://gitlab.example.org/alice/packs",
                passcode=999300001,
                card_name="Chronicles v4 Key Rotated",
            )

            urls: dict[str, bytes] = {}
            urls.update(_pack_url_entries("https://github.com/old-alice/edopro-custom-packs/releases/download/v1", p_old, "old-alice", "chronicles"))
            urls.update(_pack_url_entries("https://github.com/new-alice/edopro-custom-packs/releases/download/v2", p_renamed, "new-alice", "chronicles"))
            urls.update(_pack_url_entries("https://github.com/new-alice/edopro-custom-packs/releases/download/v3-move", p_moved_stub, "new-alice", "chronicles"))
            urls.update(_pack_url_entries("https://gitlab.example.org/alice/packs/releases/v3", p_moved_target, "new-alice", "chronicles"))
            urls.update(_pack_url_entries("https://gitlab.example.org/alice/packs/releases/v4", p_rotated, "new-alice", "chronicles"))

            # Catalog migration test entries
            desc_old = json.loads((p_old / "pack.json").read_text(encoding="utf-8"))
            cat_dest = build_creator_catalog(
                "new-alice",
                [json.loads((p_moved_target / "pack.json").read_text(encoding="utf-8"))],
                creator_anchor="github-id:101",
                keypair=kp_a,
            )
            cat_src = build_creator_catalog(
                "old-alice",
                [desc_old],
                creator_anchor="github-id:101",
                moved_to="https://gitlab.example.org/alice/packs/creator-index.json",
                keypair=kp_a,
            )
            urls["https://github.com/old-alice/edopro-custom-packs/releases/latest/download/creator-index.json"] = json.dumps(cat_src).encode("utf-8")
            urls["https://gitlab.example.org/alice/packs/creator-index.json"] = json.dumps(cat_dest).encode("utf-8")

            http_fn = _build_mock_http_fn(urls)

            # Catalog follows signed moved_to seamlessly
            cat_res = fetch_creator_catalog("old-alice", http_fn=http_fn)
            self.assertEqual(cat_res["creator_id"], "new-alice")
            self.assertIn("migrated_from", cat_res)

            # Subscribe v1 (old-alice)
            r1 = sync_pack_from_source(
                profile,
                "https://github.com/old-alice/edopro-custom-packs/releases/download/v1/pack.json",
                allow_unsigned=False,
                no_vendor_check=True,
                http_fn=http_fn,
            )
            self.assertEqual(r1["pack_key"], "old-alice/chronicles")

            # Rename sync -> migrates old-alice/chronicles to new-alice/chronicles cleanly
            r2 = sync_pack_from_source(
                profile,
                "https://github.com/new-alice/edopro-custom-packs/releases/download/v2/pack.json",
                allow_unsigned=False,
                no_vendor_check=True,
                http_fn=http_fn,
            )
            self.assertEqual(r2["pack_key"], "new-alice/chronicles")
            self.assertEqual(r2["tofu_status"], "verified_renamed")
            st = load_state(profile)
            self.assertNotIn("old-alice/chronicles", st["subscriptions"])
            self.assertIn("new-alice/chronicles", st["subscriptions"])

            # Signed pack moved_to follows redirect to GitLab and checks same key
            r3 = sync_pack_from_source(
                profile,
                "https://github.com/new-alice/edopro-custom-packs/releases/download/v3-move/pack.json",
                allow_unsigned=False,
                no_vendor_check=True,
                http_fn=http_fn,
            )
            self.assertEqual(
                load_state(profile)["subscriptions"]["new-alice/chronicles"]["source"],
                "https://gitlab.example.org/alice/packs/releases/v3/pack.json",
            )
            self.assertEqual(r3["migrated_from"], "https://github.com/new-alice/edopro-custom-packs/releases/download/v3-move/pack.json")

            # Forged moved_to target signed by attacker key B must be rejected
            p_forged_stub = _create_signed_http_pack(
                root / "src_forged_stub",
                creator_id="new-alice",
                pack_id="chronicles",
                keypair=kp_a,
                creator_anchor="github-id:101",
                source_url="https://gitlab.example.org/alice/packs",
                moved_to="https://gitlab.example.org/alice/packs/releases/v4/pack.json",
                passcode=999300001,
            )
            urls.update(
                _pack_url_entries(
                    "https://gitlab.example.org/alice/packs/releases/forged-move",
                    p_forged_stub,
                    "new-alice",
                    "chronicles",
                )
            )
            with self.assertRaises(SecurityError) as forged_ctx:
                sync_pack_from_source(
                    profile,
                    "https://gitlab.example.org/alice/packs/releases/forged-move/pack.json",
                    allow_unsigned=False,
                    no_vendor_check=True,
                    http_fn=http_fn,
                )
            self.assertEqual(forged_ctx.exception.reason, "migration_key_mismatch")

            # Same-account key rotation (key B, same github-id:101)
            server = create_studio_server(profile=profile, disable_auth=True, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            with self.assertRaises(SecurityError) as rot_ctx:
                sync_pack_from_source(
                    profile,
                    "https://gitlab.example.org/alice/packs/releases/v4/pack.json",
                    allow_unsigned=False,
                    no_vendor_check=True,
                    http_fn=http_fn,
                )
            self.assertEqual(rot_ctx.exception.reason, "creator_key_rotation_required")

            r4 = sync_pack_from_source(
                profile,
                "https://gitlab.example.org/alice/packs/releases/v4/pack.json",
                allow_unsigned=False,
                allow_key_rotation=True,
                no_vendor_check=True,
                http_fn=http_fn,
            )
            self.assertEqual(r4["tofu_status"], "verified_key_rotated")
            self.assertEqual(r4["public_key"], kp_b["public_key"])

            # Verify HTTP /api/creator/identity responds cleanly
            with urllib.request.urlopen(f"{server.url}/api/creator/identity", timeout=5) as resp:
                ident_http = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ident_http["ok"])


if __name__ == "__main__":
    unittest.main()
