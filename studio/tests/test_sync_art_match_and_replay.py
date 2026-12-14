"""Unit and integration tests for pack sync, incremental artwork, procedural fallback, match-temp, and replay archive."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import struct
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.core.crypto_tofu import generate_keypair, sign_pack_descriptor
from studio.core.match_cache import (
    TrustRequiredError,
    is_creator_trusted,
    prepare_match_temp_pack,
    promote_match_pack_to_permanent,
    purge_match_temp,
    trust_creator,
)
from studio.core.paths import MATCH_TEMP_REL, PACKS_DIR_REL, STUDIO_STATE_REL, USER_CONFIGS_REL
from studio.core.replay_archive import (
    archive_match_cards_for_replay,
    cleanup_replay_cards,
    extract_replay_cards,
    list_replay_archives,
)
from studio.core.sync_engine import (
    SecurityError,
    get_status,
    rollback_all,
    sync_all,
    sync_pack_from_source,
)
from studio.publish.github_release import build_publishable_bundle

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


def _make_fake_png(tag: bytes) -> bytes:
    # Minimal valid PNG header + tag payload for hash-differentiated art sync tests.
    return b"\x89PNG\r\n\x1a\n" + tag


def _read_png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    length, chunk_type = struct.unpack(">I4s", png_bytes[8:16])
    assert chunk_type == b"IHDR" and length == 13
    width, height = struct.unpack(">II", png_bytes[16:24])
    return width, height


def _build_two_card_workspace(
    pack_dir: Path,
    *,
    passcodes: tuple[int, int] = (990600001, 990600002),
    pic1_bytes: bytes,
    pic2_bytes: bytes,
) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    cdb_path = pack_dir / "chronos.cdb"
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(_CDB_SCHEMA)
        for idx, code in enumerate(passcodes, start=1):
            conn.execute(
                "INSERT INTO datas VALUES (?, 3, 0, 0x8111, 33, ?, 1200, 4, 1, 16, 0)",
                (code, 1500 + idx * 300),
            )
            conn.execute(
                "INSERT INTO texts VALUES (?, ?, ?, " + ", ".join("''" for _ in range(16)) + ")",
                (code, f"Chronos Card {idx}", f"Effect of Chronos Card {idx}."),
            )
        conn.commit()
    finally:
        conn.close()

    (pack_dir / "strings.conf").write_text("!setname 0x8111 Chronos\n", encoding="utf-8")
    script_dir = pack_dir / "script"
    script_dir.mkdir(parents=True, exist_ok=True)
    for code in passcodes:
        (script_dir / f"c{code}.lua").write_text(
            f"-- Card {code}\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n",
            encoding="utf-8",
        )
    pics_dir = pack_dir / "pics"
    pics_dir.mkdir(parents=True, exist_ok=True)
    (pics_dir / f"{passcodes[0]}.png").write_bytes(pic1_bytes)
    (pics_dir / f"{passcodes[1]}.png").write_bytes(pic2_bytes)


class TestSignedSubscribeAndIncrementalArt(unittest.TestCase):
    """Verify GitHub-handle Pack v2 subscribe, TOFU pin, incremental art reload, and offline fallback."""

    def test_signed_handle_subscribe_and_incremental_art_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir(parents=True, exist_ok=True)
            key_dir = root / "keys"

            src_v1 = root / "src_v1"
            pic1_v1 = _make_fake_png(b"ART1-V1")
            pic2_v1 = _make_fake_png(b"ART2-V1")
            _build_two_card_workspace(src_v1, pic1_bytes=pic1_v1, pic2_bytes=pic2_v1)

            base_dl = "https://github.com/alice/edopro-custom-packs/releases/latest/download"
            bundle_v1 = build_publishable_bundle(
                src_v1,
                creator_id="alice",
                pack_id="chronos",
                out_dir=root / "dist_v1",
                key_dir=key_dir,
                pack_version="1.0.0",
                art_privacy="public",
                art_base_url=base_dl,
                art_revision=1,
                art_substantive=False,
            )

            routes: dict[str, bytes] = {
                f"{base_dl}/pack.json": Path(bundle_v1["pack_json_path"]).read_bytes(),
                f"{base_dl}/alice__chronos-pack.tar.gz": Path(bundle_v1["archive_path"]).read_bytes(),
                f"{base_dl}/990600001.png": pic1_v1,
                f"{base_dl}/990600002.png": pic2_v1,
            }
            requested_urls: list[str] = []

            def mock_http(req: Any) -> _MockHttpResponse:
                url = req.full_url
                requested_urls.append(url)
                if url in routes:
                    return _MockHttpResponse(200, routes[url])
                return _MockHttpResponse(404, b"Not Found")

            # Seed stale profile/pics copies that must be evicted when updated.
            profile_pics = profile / "pics"
            profile_pics.mkdir(parents=True, exist_ok=True)
            (profile_pics / "990600001.png").write_bytes(b"STALE1")
            (profile_pics / "990600002.png").write_bytes(b"STALE2")

            sub_res = sync_pack_from_source(
                profile,
                "alice",
                no_vendor_check=True,
                allow_unsigned=False,
                http_fn=mock_http,
            )
            self.assertTrue(sub_res["ok"])
            self.assertEqual(sub_res["pack_key"], "alice/chronos")
            self.assertEqual(sub_res["tofu_status"], "tofu_pinned_new")
            self.assertEqual(sub_res["public_key"], bundle_v1["public_key"])
            self.assertEqual(sub_res["art_download_count"], 2)
            self.assertEqual(sub_res["updated_pic_codes"], [990600001, 990600002])
            self.assertFalse((profile_pics / "990600001.png").exists())
            self.assertFalse((profile_pics / "990600002.png").exists())

            # Now publish v2 where ONLY 990600002.png changed; 990600001.png is unchanged.
            src_v2 = root / "src_v2"
            pic2_v2 = _make_fake_png(b"ART2-V2-UPDATED")
            _build_two_card_workspace(src_v2, pic1_bytes=pic1_v1, pic2_bytes=pic2_v2)

            bundle_v2 = build_publishable_bundle(
                src_v2,
                creator_id="alice",
                pack_id="chronos",
                out_dir=root / "dist_v2",
                key_dir=key_dir,
                pack_version="1.1.0",
                art_privacy="public",
                art_base_url=base_dl,
                art_revision=2,
                art_substantive=True,
            )
            # Attach art_change_note and re-sign with the same keypair.
            kp = json.loads((key_dir / "alice.ed25519.json").read_text(encoding="utf-8"))
            desc_v2 = dict(bundle_v2["pack_descriptor"])
            desc_v2["art_change_note"] = "Updated boss artwork for card 2"
            desc_v2_signed = sign_pack_descriptor(desc_v2, kp["private_key"], kp["public_key"])

            routes[f"{base_dl}/pack.json"] = json.dumps(desc_v2_signed, indent=2).encode("utf-8")
            routes[f"{base_dl}/alice__chronos-pack.tar.gz"] = Path(
                bundle_v2["archive_path"]
            ).read_bytes()
            routes[f"{base_dl}/990600002.png"] = pic2_v2

            # Seed stale copies again; only 990600002.png should be evicted on incremental sync.
            (profile_pics / "990600001.png").write_bytes(b"KEEP_ME")
            (profile_pics / "990600002.png").write_bytes(b"STALE_V2")
            requested_urls.clear()

            sync_res = sync_all(
                profile,
                no_vendor_check=True,
                allow_unsigned=False,
                http_fn=mock_http,
            )
            self.assertTrue(sync_res["ok"])
            pack_res = sync_res["results"]["alice/chronos"]
            self.assertEqual(pack_res["tofu_status"], "verified")
            self.assertEqual(pack_res["art_download_count"], 1)
            self.assertEqual(pack_res["updated_pic_codes"], [990600002])
            self.assertEqual(pack_res["art_skipped_files"], ["pics/990600001.png"])
            self.assertTrue(pack_res["art_substantive"])
            self.assertEqual(pack_res["art_change_note"], "Updated boss artwork for card 2")
            self.assertNotIn(f"{base_dl}/990600001.png", requested_urls)
            self.assertIn(f"{base_dl}/990600002.png", requested_urls)
            self.assertFalse((profile_pics / "990600002.png").exists())
            self.assertTrue((profile_pics / "990600001.png").is_file())

            # Impostor key on subsequent sync must be rejected by TOFU.
            impostor = generate_keypair()
            impostor_desc = sign_pack_descriptor(
                desc_v2, impostor["private_key"], impostor["public_key"]
            )
            routes[f"{base_dl}/pack.json"] = json.dumps(impostor_desc).encode("utf-8")
            with self.assertRaises(SecurityError) as sec_ctx:
                sync_all(profile, no_vendor_check=True, allow_unsigned=False, http_fn=mock_http)
            self.assertEqual(sec_ctx.exception.reason, "tofu_key_mismatch")

    def test_offline_art_failure_falls_back_to_procedural_421x614_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir(parents=True, exist_ok=True)
            src = root / "src"
            pic1 = _make_fake_png(b"ONLINE-ONLY-1")
            pic2 = _make_fake_png(b"ONLINE-ONLY-2")
            _build_two_card_workspace(src, pic1_bytes=pic1, pic2_bytes=pic2)

            base_dl = "https://github.com/bob/edopro-custom-packs/releases/latest/download"
            bundle = build_publishable_bundle(
                src,
                creator_id="bob",
                pack_id="fallback-test",
                out_dir=root / "dist",
                key_dir=root / "keys",
                pack_version="1.0.0",
                art_privacy="public",
                art_base_url=base_dl,
                art_fallback_mode="procedural",
            )

            routes: dict[str, bytes] = {
                f"{base_dl}/pack.json": Path(bundle["pack_json_path"]).read_bytes(),
                f"{base_dl}/bob__fallback-test-pack.tar.gz": Path(
                    bundle["archive_path"]
                ).read_bytes(),
                f"{base_dl}/990600002.png": pic2,
            }

            def flaky_http(req: Any) -> _MockHttpResponse:
                url = req.full_url
                if url.endswith("990600001.png"):
                    raise urllib.error.URLError("offline art CDN")
                if url in routes:
                    return _MockHttpResponse(200, routes[url])
                return _MockHttpResponse(404, b"Not Found")

            res = sync_pack_from_source(
                profile,
                "bob",
                no_vendor_check=True,
                allow_unsigned=False,
                http_fn=flaky_http,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["art_failed_cards"]), 1)
            self.assertEqual(res["art_failed_cards"][0]["passcode"], 990600001)
            self.assertEqual(
                res["subscription"]["compat_sha256"], bundle["compat_sha256"]
            )

            fallback_png = (
                profile / PACKS_DIR_REL / "bob__fallback-test" / "pics" / "990600001.png"
            )
            self.assertTrue(fallback_png.is_file())
            width, height = _read_png_dimensions(fallback_png.read_bytes())
            self.assertEqual((width, height), (421, 614))


class TestMatchTempAndReplayLifecycle(unittest.TestCase):
    """Verify untrusted gate, match-temp isolation, replay snapshot archive/extract, promotion, and rollback."""

    def test_full_match_temp_replay_promote_and_rollback_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            (profile / "config").mkdir(parents=True, exist_ok=True)
            original_user_cfg = json.dumps(
                {
                    "repos": [
                        {
                            "repo_name": "user-existing",
                            "repo_path": "repositories/user-existing",
                            "should_read": True,
                        }
                    ]
                },
                indent=2,
            )
            (profile / USER_CONFIGS_REL).write_text(original_user_cfg, encoding="utf-8")

            # Build signed opponent pack.
            opp_src = root / "opp_src"
            pic1 = _make_fake_png(b"OPP-1")
            pic2 = _make_fake_png(b"OPP-2")
            _build_two_card_workspace(
                opp_src,
                passcodes=(990610001, 990610002),
                pic1_bytes=pic1,
                pic2_bytes=pic2,
            )
            bundle = build_publishable_bundle(
                opp_src,
                creator_id="rival-creator",
                pack_id="opp-pack",
                out_dir=root / "opp_dist",
                key_dir=root / "opp_keys",
                display_name="Rival Pack",
            )
            # Stage a ready directory from the generated tarball + pics.
            opp_pack_dir = root / "opp_ready"
            opp_pack_dir.mkdir(parents=True, exist_ok=True)
            for item in opp_src.iterdir():
                dest = opp_pack_dir / item.name
                if item.is_dir():
                    import shutil

                    shutil.copytree(item, dest)
                else:
                    import shutil

                    shutil.copy2(item, dest)
            (opp_pack_dir / "pack.json").write_bytes(
                Path(bundle["pack_json_path"]).read_bytes()
            )

            # 1. Untrusted opponent blocked with TrustRequiredError & plain-English details.
            with self.assertRaises(TrustRequiredError) as trust_ctx:
                prepare_match_temp_pack(
                    profile,
                    opp_pack_dir,
                    match_id="match-001",
                    allow_untrusted=False,
                    allow_unsigned=False,
                    no_vendor_check=True,
                )
            exc = trust_ctx.exception
            self.assertEqual(exc.creator_id, "rival-creator")
            self.assertEqual(exc.card_count, 2)
            self.assertIn("rival-creator", str(exc))
            self.assertIn("2 cards", str(exc))
            details = exc.to_dict()
            self.assertEqual(details["error"], "trust_required")
            self.assertEqual(details["tofu_status"], "tofu_pinned_new")

            # 2. Allow once -> isolated under cache/match_temp/match-001, user_configs.json untouched.
            prep = prepare_match_temp_pack(
                profile,
                opp_pack_dir,
                match_id="match-001",
                allow_untrusted=True,
                allow_unsigned=False,
                no_vendor_check=True,
            )
            self.assertTrue(prep["ok"])
            self.assertFalse(is_creator_trusted(profile, "rival-creator"))
            match_pack_path = Path(prep["pack_dir"])
            self.assertTrue(match_pack_path.is_dir())
            self.assertTrue(
                match_pack_path.resolve().is_relative_to((profile / MATCH_TEMP_REL).resolve())
            )
            self.assertTrue(prep["cdb_paths"])
            self.assertTrue(prep["strings_confs"])
            self.assertTrue(prep["script_dirs"])
            self.assertTrue(prep["pic_dirs"])
            self.assertEqual(
                (profile / USER_CONFIGS_REL).read_text(encoding="utf-8"),
                original_user_cfg,
            )

            # 3. Archive match cards for replay -> creates <replay>.custom_cards.tar.gz.
            replay_file = profile / "replay" / "match_001.yrp"
            replay_file.parent.mkdir(parents=True, exist_ok=True)
            replay_file.write_bytes(b"YRP2-REPLAY-STUB")

            arch = archive_match_cards_for_replay(profile, "match-001", replay_file)
            self.assertTrue(arch["ok"])
            self.assertEqual(arch["pack_count"], 1)
            self.assertEqual(arch["card_count"], 2)
            archive_path = Path(arch["archive_path"])
            self.assertTrue(archive_path.name.endswith(".custom_cards.tar.gz"))
            self.assertTrue(archive_path.is_file())

            listed = list_replay_archives(profile)
            self.assertEqual(len(listed), 1)
            self.assertTrue(listed[0]["replay_exists"])

            # 4. Purge match_temp -> wipes cache/match_temp/.
            purged = purge_match_temp(profile, "match-001")
            self.assertTrue(purged["ok"])
            self.assertEqual(purged["purged_matches"], ["match-001"])
            self.assertFalse((profile / MATCH_TEMP_REL).exists())

            # 5. Extract replay cards -> restores CDB, strings, scripts, and pics for playback.
            extracted = extract_replay_cards(profile, replay_file)
            self.assertTrue(extracted["ok"])
            self.assertTrue(extracted["cdb_paths"])
            self.assertTrue(extracted["strings_confs"])
            self.assertTrue(extracted["script_dirs"])
            self.assertTrue(extracted["pic_dirs"])
            self.assertTrue(Path(extracted["cdb_paths"][0]).is_file())
            self.assertTrue(Path(extracted["strings_confs"][0]).is_file())
            self.assertTrue((Path(extracted["script_dirs"][0]) / "c990610001.lua").is_file())
            self.assertTrue((Path(extracted["pic_dirs"][0]) / "990610001.png").is_file())

            cleanup_res = cleanup_replay_cards(profile, replay_file)
            self.assertEqual(cleanup_res["count"], 1)

            # 6. Trust creator -> prepare match-002 without prompt -> promote to permanent.
            trust_creator(profile, "rival-creator", note="Verified opponent")
            self.assertTrue(is_creator_trusted(profile, "rival-creator"))
            prep2 = prepare_match_temp_pack(
                profile,
                opp_pack_dir,
                match_id="match-002",
                allow_untrusted=False,
                allow_unsigned=False,
                no_vendor_check=True,
            )
            self.assertTrue(prep2["trusted_creator"])

            promo = promote_match_pack_to_permanent(
                profile,
                "match-002",
                "rival-creator/opp-pack",
                no_vendor_check=True,
            )
            self.assertTrue(promo["ok"])
            self.assertTrue(Path(promo["dest_dir"]).is_dir())
            user_cfg_after = json.loads((profile / USER_CONFIGS_REL).read_text(encoding="utf-8"))
            repo_names = [r["repo_name"] for r in user_cfg_after.get("repos", [])]
            self.assertIn("rival-creator/opp-pack", repo_names)
            self.assertIn("user-existing", repo_names)
            self.assertEqual(get_status(profile)["subscription_count"], 1)

            # 7. Rollback removes managed packs, cleans state, and restores original user_configs.json.
            purge_match_temp(profile)
            rb = rollback_all(profile)
            self.assertTrue(rb["ok"])
            self.assertTrue(rb["restored_user_configs"])
            self.assertTrue(rb["removed_state"])
            self.assertFalse((profile / PACKS_DIR_REL / "rival-creator__opp-pack").exists())
            self.assertFalse((profile / STUDIO_STATE_REL).exists())
            self.assertEqual(
                (profile / USER_CONFIGS_REL).read_text(encoding="utf-8"),
                original_user_cfg,
            )


if __name__ == "__main__":
    unittest.main()
