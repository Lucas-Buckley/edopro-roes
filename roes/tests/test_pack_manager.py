"""Comprehensive tests for Pack Manager and Private HTTP Pack Server."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import build_cdb, pack_manager, pack_publish, pack_registry, serve_pack


def _write_minimal_cdb(
    cdb_path: Path,
    cards: list[tuple[int, int, int, str]],
) -> None:
    """Create a minimal CDB populated with (id, setcode, race, desc) rows."""
    cdb_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(build_cdb.SCHEMA_SQL)
        empty_strs = ("",) * 16
        for cid, setcode, race, desc in cards:
            conn.execute(
                "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
                "VALUES (?, 3, 0, ?, 33, 1500, 1200, 4, ?, 1, 0)",
                (cid, setcode, race),
            )
            conn.execute(
                "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
                "str9, str10, str11, str12, str13, str14, str15, str16) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, f"Card {cid}", desc, *empty_strs),
            )
        conn.commit()
    finally:
        conn.close()


class TestPackManager(unittest.TestCase):
    def test_local_subscribe_sync_unsubscribe_rollback_preserves_user_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            profile = tmp_root / "edopro_profile"
            dist_dir = tmp_root / "dist"

            initial_user_cfg = {
                "nickname": "TestDuelist",
                "servers": [
                    {"name": "LocalHost", "address": "127.0.0.1", "port": 7911},
                ],
                "repos": [
                    {
                        "repo_name": "Existing User Repo",
                        "repo_path": "./repositories/user-custom",
                        "should_update": True,
                        "should_read": True,
                    },
                ],
                "urls": [
                    {"url": "https://user.example.com/pics/{}.png", "type": "pic"},
                ],
            }
            user_cfg_path = profile / "config" / "user_configs.json"
            user_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            user_cfg_path.write_text(
                json.dumps(initial_user_cfg, indent=2) + "\n",
                encoding="utf-8",
            )

            pack_publish.publish_pack(ROOT, out_dir=dist_dir)
            sub_res = pack_manager.subscribe_pack(profile, str(dist_dir))
            self.assertTrue(sub_res["ok"])
            self.assertEqual(sub_res["pack_key"], "lucas-buckley/roes")

            cfg_after_sub = json.loads(user_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(
                set(cfg_after_sub.keys()),
                {"nickname", "servers", "repos", "urls"},
            )
            self.assertEqual(cfg_after_sub["nickname"], initial_user_cfg["nickname"])
            self.assertEqual(cfg_after_sub["servers"], initial_user_cfg["servers"])
            self.assertEqual(cfg_after_sub["urls"], initial_user_cfg["urls"])
            self.assertIn(initial_user_cfg["repos"][0], cfg_after_sub["repos"])

            roes_entries = [
                r
                for r in cfg_after_sub["repos"]
                if r.get("repo_path") == "repositories/packs/lucas-buckley__roes"
            ]
            self.assertEqual(len(roes_entries), 1)
            roes_entry = roes_entries[0]
            self.assertEqual(
                set(roes_entry.keys()),
                {
                    "repo_name",
                    "repo_path",
                    "not_git_repo",
                    "should_update",
                    "should_read",
                    "data_path",
                    "script_path",
                    "lflist_path",
                    "pics_path",
                },
            )
            self.assertEqual(
                roes_entry["repo_path"],
                "repositories/packs/lucas-buckley__roes",
            )
            self.assertFalse(roes_entry["repo_path"].startswith("./"))
            self.assertIs(roes_entry["not_git_repo"], True)
            self.assertIs(roes_entry["should_update"], False)
            self.assertIs(roes_entry["should_read"], True)
            self.assertEqual(roes_entry["data_path"], "")
            self.assertEqual(roes_entry["script_path"], "script")
            self.assertEqual(roes_entry["lflist_path"], "lflists")
            self.assertEqual(roes_entry["pics_path"], "pics")

            staged_root = profile / "repositories" / "packs" / "lucas-buckley__roes"
            self.assertTrue((staged_root / "roes.cdb").is_file())
            self.assertTrue((staged_root / "strings.conf").is_file())
            self.assertTrue((staged_root / "lflists" / "roes.lflist.conf").is_file())
            self.assertTrue((staged_root / "script" / "c990400001.lua").is_file())

            sync_res = pack_manager.sync_packs(profile)
            self.assertTrue(sync_res["ok"])
            self.assertEqual(sync_res["synced"], ["lucas-buckley/roes"])

            unsub_res = pack_manager.unsubscribe_pack(profile, "lucas-buckley/roes")
            self.assertTrue(unsub_res["ok"])
            self.assertEqual(unsub_res["unsubscribed"], "lucas-buckley/roes")
            self.assertTrue(unsub_res["removed_dir"])
            self.assertFalse(staged_root.exists())

            cfg_after_unsub = json.loads(user_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg_after_unsub["repos"], initial_user_cfg["repos"])

            rb_res = pack_manager.rollback_all(profile)
            self.assertTrue(rb_res["ok"])
            self.assertEqual(rb_res["status"], "rolled_back")
            self.assertTrue(rb_res["restored_user_configs"])
            self.assertTrue(rb_res["removed_state"])

            self.assertFalse((profile / "config" / "roes_packs.json").exists())
            self.assertFalse((profile / "config" / ".roes_user_configs.backup.json").exists())
            restored_cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(restored_cfg, initial_user_cfg)

    def test_live_http_serve_pack_and_friend_id_subscription(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            dist_dir = tmp_root / "dist"
            pics_dir = tmp_root / "pics"
            profile = tmp_root / "edopro_profile"

            pics_dir.mkdir(parents=True, exist_ok=True)
            nur_png = b"\x89PNG\r\n\x1a\n" + b"NUR_PNG"
            apoc_jpg = b"\xff\xd8\xff\xe0" + b"APOC_JPG"
            (pics_dir / "990400001.png").write_bytes(nur_png)
            (pics_dir / "990400002.jpg").write_bytes(apoc_jpg)

            pack_publish.publish_pack(ROOT, out_dir=dist_dir)

            existing_url_entry = {
                "url": "https://fallback.example.com/pics/{}.png",
                "type": "pic",
            }
            user_cfg_path = profile / "config" / "user_configs.json"
            user_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            user_cfg_path.write_text(
                json.dumps({"urls": [existing_url_entry]}, indent=2) + "\n",
                encoding="utf-8",
            )

            server = serve_pack.create_pack_server(
                dist_dir,
                pics_dir=pics_dir,
                host="127.0.0.1",
                port=0,
                quiet=True,
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 2.0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            base_url = server.base_url
            friend_res = pack_manager.add_friend(
                profile,
                "lucas",
                base_url,
                note="host LAN",
            )
            self.assertTrue(friend_res["ok"])
            self.assertEqual(friend_res["friend_id"], "lucas")

            sub_res = pack_manager.subscribe_pack(profile, "lucas")
            self.assertTrue(sub_res["ok"])
            self.assertEqual(sub_res["pack_key"], "lucas-buckley/roes")

            cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))
            expected_pic_entry = {"url": f"{base_url}/pics/{{}}.png", "type": "pic"}
            self.assertEqual(cfg["urls"][0], expected_pic_entry)
            self.assertEqual(cfg["urls"][1], existing_url_entry)

            pic_tpl = cfg["urls"][0]["url"]
            with urllib.request.urlopen(pic_tpl.format(990400001), timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.read(), nur_png)

            with urllib.request.urlopen(pic_tpl.format(990400002), timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.read(), apoc_jpg)

            for bad_path in ("/pics/../secret", "/pics/%2e%2e/secret"):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base_url}{bad_path}", timeout=5)
                self.assertIn(ctx.exception.code, (400, 404))
                ctx.exception.close()

    def test_unattributed_friend_pack_gets_card_info_attribution_on_subscribe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            profile = tmp_root / "edopro_profile"
            friend_dir = tmp_root / "raw_friend_pack"
            friend_dir.mkdir(parents=True, exist_ok=True)

            bob_ns = pack_registry.derive_creator_namespace("friend-bob")
            card_id = bob_ns["start"] + 1
            _write_minimal_cdb(
                friend_dir / "custom.cdb",
                [(card_id, 0, 1, "Draw 1 card.")],
            )

            res = pack_manager.subscribe_pack(
                profile,
                str(friend_dir),
                creator_id="friend-bob",
                pack_id="custom",
                source_url="https://example.com/bob",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["attributed_rows"], 1)

            staged_cdb = (
                profile / "repositories" / "packs" / "friend-bob__custom" / "custom.cdb"
            )
            self.assertTrue(staged_cdb.is_file())

            conn = sqlite3.connect(staged_cdb)
            try:
                row = conn.execute(
                    "SELECT desc FROM texts WHERE id = ?",
                    (card_id,),
                ).fetchone()
            finally:
                conn.close()

            self.assertIsNotNone(row)
            desc = row[0]
            self.assertIn("[Creator: friend-bob | Pack: custom]", desc)
            self.assertIn("[Source: https://example.com/bob]", desc)

    def test_cross_pack_collision_aborts_cleanly_without_mutating_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            profile = tmp_root / "edopro_profile"
            dist_dir = tmp_root / "dist"
            bad_pack_dir = tmp_root / "bad_pack"

            pack_publish.publish_pack(ROOT, out_dir=dist_dir)
            pack_manager.subscribe_pack(profile, str(dist_dir))

            user_cfg_path = profile / "config" / "user_configs.json"
            state_path = profile / "config" / "roes_packs.json"
            packs_root = profile / "repositories" / "packs"

            cfg_snapshot = user_cfg_path.read_bytes()
            state_snapshot = state_path.read_bytes()
            packs_snapshot = sorted(p.name for p in packs_root.iterdir())

            # Passcode 990400001 collides directly with ROES.
            _write_minimal_cdb(
                bad_pack_dir / "collide.cdb",
                [(990400001, 0, 1, "Colliding passcode card.")],
            )

            with self.assertRaises(pack_manager.CollisionError):
                pack_manager.subscribe_pack(
                    profile,
                    str(bad_pack_dir),
                    creator_id="friend-mallory",
                    pack_id="collide",
                )

            self.assertEqual(user_cfg_path.read_bytes(), cfg_snapshot)
            self.assertEqual(state_path.read_bytes(), state_snapshot)
            self.assertEqual(sorted(p.name for p in packs_root.iterdir()), packs_snapshot)

    def test_native_git_mode_emits_stock_edopro_git_repo_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            profile = Path(tmpdir) / "edopro_profile"
            git_url = "https://github.com/friend-carol/galaxy.git"

            res = pack_manager.subscribe_pack(
                profile,
                git_url,
                native_git=True,
                creator_id="friend-carol",
                pack_id="galaxy",
                pic_url="https://example.com/pics",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack_key"], "friend-carol/galaxy")

            cfg = json.loads((profile / "config" / "user_configs.json").read_text(encoding="utf-8"))
            self.assertEqual(len(cfg["repos"]), 1)
            entry = cfg["repos"][0]
            self.assertIs(entry["not_git_repo"], False)
            self.assertIs(entry["should_update"], True)
            self.assertEqual(entry["url"], git_url)
            self.assertEqual(entry["repo_path"], "repositories/packs/friend-carol__galaxy")
            self.assertEqual(
                cfg["urls"],
                [{"url": "https://example.com/pics/{}.png", "type": "pic"}],
            )

    def test_check_compat_match_and_mismatch_between_two_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            dist_dir = tmp_root / "dist"
            profile_a = tmp_root / "profile_a"
            profile_b = tmp_root / "profile_b"
            disjoint_dir = tmp_root / "disjoint_pack"

            pack_publish.publish_pack(ROOT, out_dir=dist_dir)
            pack_manager.subscribe_pack(profile_a, str(dist_dir))
            pack_manager.subscribe_pack(profile_b, str(dist_dir))

            status_a = pack_manager.get_status(profile_a)
            digest_a = status_a["profile_compat_sha256"]

            match_res = pack_manager.check_compat(profile_b, digest_a)
            self.assertTrue(match_res["match"])
            self.assertTrue(match_res["ok"])

            bob_ns = pack_registry.derive_creator_namespace("friend-bob")
            _write_minimal_cdb(
                disjoint_dir / "disjoint.cdb",
                [(bob_ns["start"] + 1, 0, 1, "Disjoint custom card.")],
            )
            pack_manager.subscribe_pack(
                profile_b,
                str(disjoint_dir),
                creator_id="friend-bob",
                pack_id="disjoint",
            )

            mismatch_res = pack_manager.check_compat(profile_b, digest_a)
            self.assertFalse(mismatch_res["match"])
            self.assertFalse(mismatch_res["ok"])

    def test_tcc_protected_folder_refused_and_friends_import(self) -> None:
        protected_target = Path.home() / "Desktop" / "test_profile"
        with self.assertRaises(PermissionError):
            pack_manager.ensure_safe_profile(protected_target)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            profile = tmp_root / "edopro_profile"
            friends_file = tmp_root / "friends.json"
            friends_payload = {
                "friends": {
                    "alice": {
                        "source": "https://example.com/alice/pack",
                        "pic_url": "https://example.com/alice/pics",
                        "note": "Alice LAN pack",
                    },
                    "bob": "https://github.com/friend-bob/nebula.git",
                }
            }
            friends_file.write_text(json.dumps(friends_payload, indent=2), encoding="utf-8")

            imp_res = pack_manager.import_friends(profile, str(friends_file))
            self.assertTrue(imp_res["ok"])
            self.assertEqual(imp_res["count"], 2)
            self.assertEqual(imp_res["imported"], ["alice", "bob"])

            listed = pack_manager.list_friends(profile)
            self.assertEqual(listed["count"], 2)
            self.assertEqual(
                listed["friends"]["alice"]["pic_url"],
                "https://example.com/alice/pics/{}.png",
            )
            self.assertEqual(
                listed["friends"]["bob"]["source"],
                "https://github.com/friend-bob/nebula.git",
            )


if __name__ == "__main__":
    unittest.main()
