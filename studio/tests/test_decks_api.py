"""Tests for Wave 5.2 Unified Deck Manager, .ydk import/export, HTTP/WebRuntime/CLI parity, and profile bundle round-trip."""

from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from studio import cli as studio_cli
from studio.core.decks import (
    MAX_EXTRA_CARDS,
    MAX_MAIN_CARDS,
    MAX_SIDE_CARDS,
    MAX_YDK_BYTES,
    DeckManager,
    parse_ydk,
    serialize_ydk,
    validate_deck_id,
)
from studio.core.profile_bundle import (
    export_profile_bundle,
    import_profile_bundle,
    inspect_profile_bundle,
)
from studio.server import StudioHTTPServer, StudioService, create_studio_server
from studio.web_runtime import WebStudioRuntime


def _make_official_cdb(cdb_path: Path) -> None:
    cdb_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(
            """
            CREATE TABLE datas (
                id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER,
                type INTEGER, atk INTEGER, def INTEGER, level INTEGER,
                race INTEGER, attribute INTEGER, category INTEGER
            );
            CREATE TABLE texts (
                id INTEGER PRIMARY KEY, name TEXT, desc TEXT,
                str1 TEXT, str2 TEXT, str3 TEXT, str4 TEXT,
                str5 TEXT, str6 TEXT, str7 TEXT, str8 TEXT,
                str9 TEXT, str10 TEXT, str11 TEXT, str12 TEXT,
                str13 TEXT, str14 TEXT, str15 TEXT, str16 TEXT
            );
            """
        )
        cards = [
            (55144522, 3, 0, 0, 2, 0, 0, 0, 0, 0, 256, "Pot of Greed", "Draw 2 cards."),
            (83764718, 3, 0, 0, 2, 0, 0, 0, 0, 0, 262144, "Monster Reborn", "Special Summon 1 monster from either GY."),
            (44508094, 3, 0, 0, 0x2021, 2500, 2000, 8, 8192, 8, 0, "Stardust Dragon", "1 Tuner + 1+ non-Tuner monsters"),
            (5318639, 3, 0, 0, 0x10002, 0, 0, 0, 0, 0, 1, "Mystical Space Typhoon", "Destroy 1 Spell/Trap on the field."),
        ]
        for code, ot, alias, sc, ctype, atk, df, lvl, race, attr, cat, name, desc in cards:
            conn.execute(
                "INSERT INTO datas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (code, ot, alias, sc, ctype, atk, df, lvl, race, attr, cat),
            )
            conn.execute(
                "INSERT INTO texts VALUES (?, ?, ?, '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '')",
                (code, name, desc),
            )
        conn.commit()
    finally:
        conn.close()


def _http_call(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers: dict[str, str] = {"Connection": "close"}
    if token is not None:
        headers["X-Studio-Token"] = token
    body_bytes: bytes | None = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body_bytes))

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, resp.read()
    finally:
        conn.close()


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = studio_cli.main(argv)
    raw = out_buf.getvalue().strip()
    if not raw:
        raise AssertionError(f"Empty CLI stdout for {argv!r}; stderr={err_buf.getvalue()!r}")
    return rc, json.loads(raw)


class DecksApiTests(unittest.TestCase):
    """Comprehensive tests for DeckManager, HTTP/WebStudioRuntime parity, CLI, and profile bundle."""

    def setUp(self) -> None:
        self._prev_cdb = os.environ.get("EDOPRO_OFFICIAL_CDB")
        self._prev_runtime = os.environ.get("STUDIO_RUNTIME")

        def _restore() -> None:
            for key, prev in (
                ("EDOPRO_OFFICIAL_CDB", self._prev_cdb),
                ("STUDIO_RUNTIME", self._prev_runtime),
            ):
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev

        self.addCleanup(_restore)

    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _stop() -> None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_stop)
        return server

    def test_parse_and_serialize_ydk_edge_cases_and_limits(self) -> None:
        raw = (
            "\ufeff#created by EDOPro\r\n"
            "#name Edge Case Deck\r\n"
            "999999\r\n"  # before section header -> warning & ignored
            "#MAIN\r\n"
            "55144522\r\n"
            "not_a_passcode\r\n"
            "0\r\n"
            "-5\r\n"
            "55144522\r\n"
            "55144522\r\n"
            "55144522\r\n"  # 4th copy -> warning
            "#extra\r\n"
            "44508094\r\n"
            "!side\r\n"
            "5318639\r\n"
        )
        parsed = parse_ydk(raw)
        self.assertEqual(parsed["main"], [55144522, 55144522, 55144522, 55144522])
        self.assertEqual(parsed["extra"], [44508094])
        self.assertEqual(parsed["side"], [5318639])
        self.assertTrue(any("before section header" in w for w in parsed["warnings"]))
        self.assertTrue(any("not_a_passcode" in w for w in parsed["warnings"]))
        self.assertTrue(any("4 times" in w for w in parsed["warnings"]))

        serialized = serialize_ydk("Clean Deck", [55144522, 83764718], [44508094], [5318639])
        self.assertTrue(serialized.startswith("#created by EDOPro Studio\n"))
        self.assertIn("#name Clean Deck\n", serialized)
        rt = parse_ydk(serialized)
        self.assertEqual(rt["main"], [55144522, 83764718])
        self.assertEqual(rt["extra"], [44508094])
        self.assertEqual(rt["side"], [5318639])
        self.assertEqual(rt["warnings"], [])

        # Standard size warnings (>60 main, >15 extra, >15 side) are non-fatal
        large_but_safe = serialize_ydk("Big", [55144522] * 61, [44508094] * 16, [5318639] * 16)
        large_parsed = parse_ydk(large_but_safe)
        self.assertEqual(len(large_parsed["main"]), 61)
        self.assertTrue(any("standard limit is 60" in w for w in large_parsed["warnings"]))
        self.assertTrue(any("standard limit is 15" in w for w in large_parsed["warnings"]))

        # Hard safety upper bounds reject oversized payloads
        too_many_main = "#main\n" + "\n".join(["55144522"] * (MAX_MAIN_CARDS + 1)) + "\n"
        with self.assertRaises(ValueError):
            parse_ydk(too_many_main)
        too_many_extra = "#extra\n" + "\n".join(["44508094"] * (MAX_EXTRA_CARDS + 1)) + "\n"
        with self.assertRaises(ValueError):
            parse_ydk(too_many_extra)
        too_many_side = "!side\n" + "\n".join(["5318639"] * (MAX_SIDE_CARDS + 1)) + "\n"
        with self.assertRaises(ValueError):
            parse_ydk(too_many_side)
        with self.assertRaises(ValueError):
            parse_ydk("#main\n" + ("55144522\n" * (MAX_YDK_BYTES // 8)))

        # Invalid passcodes rejected by serialize_ydk
        for bad_cards in ([True], [0], [-10], ["55144522"]):
            with self.assertRaises(ValueError):
                serialize_ydk("Bad", bad_cards, [], [])  # type: ignore[arg-type]

    def test_deck_id_validation_and_traversal_rejection(self) -> None:
        self.assertEqual(validate_deck_id("my_deck-01"), "my_deck-01")
        for bad_id in (
            "",
            "../evil",
            "..\\evil",
            "sub/deck",
            "UpperDeck",
            "has space",
            ".hidden",
            "..",
            "a" * 65,
            "bad\x00id",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad_id!r}"):
                validate_deck_id(bad_id)

        with tempfile.TemporaryDirectory(prefix="studio_deck_trav_") as td:
            prof = Path(td) / "profile"
            dm = DeckManager(prof)
            for bad_id in ("../escape", "dir/sub", "BadCase"):
                with self.assertRaises(ValueError):
                    dm.save_deck(bad_id, [55144522], [], [])
                with self.assertRaises(ValueError):
                    dm.get_deck(bad_id)
                with self.assertRaises(ValueError):
                    dm.import_ydk(bad_id, "#main\n55144522\n")
                with self.assertRaises(ValueError):
                    dm.export_ydk(bad_id)
                with self.assertRaises(ValueError):
                    dm.delete_deck(bad_id)

            # Symlink deck file must be refused
            outside = Path(td) / "secret.ydk"
            outside.write_text("#main\n55144522\n", encoding="utf-8")
            (prof / "decks").mkdir(parents=True, exist_ok=True)
            link_path = prof / "decks" / "sym_deck.ydk"
            try:
                link_path.symlink_to(outside)
            except OSError:
                pass
            else:
                with self.assertRaises(ValueError):
                    dm.get_deck("sym_deck")
                with self.assertRaises(ValueError):
                    dm.delete_deck("sym_deck")

    def test_custom_card_vs_official_detection_and_legacy_deck_dir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_deck_detect_") as td:
            root = Path(td)
            prof = root / "profile"
            cdb = root / "official_cards.cdb"
            _make_official_cdb(cdb)
            os.environ["EDOPRO_OFFICIAL_CDB"] = str(cdb)

            svc = StudioService(profile=prof)
            self.addCleanup(svc.close)

            # Create a draft workspace custom card
            ws = svc.workspace_init("alice", "starlight", display_name="Starlight Pack")
            ws_card = svc.create_card(
                ws["pack_key"],
                {
                    "name": "Starlight Envoy",
                    "type": 0x21,
                    "atk": 2200,
                    "def": 1600,
                    "level": 6,
                    "effect_text": "Custom draft card.",
                },
            )
            ws_code = int(ws_card["passcode"])

            # Create and refresh an installed pack custom card
            inst_ws = svc.workspace_init("bob", "ember-pack", display_name="Ember Pack")
            inst_card = svc.create_card(
                inst_ws["pack_key"],
                {
                    "name": "Ember Wyvern",
                    "type": 0x2021,
                    "atk": 2800,
                    "def": 2100,
                    "level": 8,
                    "effect_text": "Installed pack Synchro.",
                },
            )
            inst_code = int(inst_card["passcode"])
            svc.refresh_local(inst_ws["pack_key"], no_vendor_check=True)

            # Remove inst_ws workspace dir to confirm detection works from installed pack alone
            inst_ws_dir = Path(inst_ws["workspace_dir"])
            for p in sorted(inst_ws_dir.rglob("*"), reverse=True):
                if p.is_file() or p.is_symlink():
                    p.unlink()
                elif p.is_dir():
                    p.rmdir()
            inst_ws_dir.rmdir()

            dm = DeckManager(prof)

            # 1. Official-only deck
            off_saved = dm.save_deck(
                "official_only",
                [55144522, 83764718],
                [44508094],
                [5318639],
                name="Official Control",
            )
            self.assertFalse(off_saved["has_custom_cards"])
            self.assertEqual(off_saved["custom_pack_ids"], [])
            self.assertEqual(off_saved["cards"]["55144522"]["name"], "Pot of Greed")
            self.assertFalse(off_saved["cards"]["55144522"]["is_custom"])
            self.assertEqual(off_saved["cards"]["44508094"]["source"], "official")
            self.assertEqual(dm.resolve_deck_custom_packs("official_only"), [])

            # 2. Mixed custom + official deck (draft workspace + installed pack)
            mixed_saved = dm.save_deck(
                "mixed_custom",
                [55144522, ws_code],
                [44508094, inst_code],
                [5318639],
                name="Starlight Ember",
            )
            self.assertTrue(mixed_saved["has_custom_cards"])
            self.assertEqual(mixed_saved["custom_pack_ids"], ["alice/starlight", "bob/ember-pack"])
            self.assertTrue(mixed_saved["cards"][str(ws_code)]["is_custom"])
            self.assertEqual(mixed_saved["cards"][str(ws_code)]["source"], "workspace")
            self.assertEqual(mixed_saved["cards"][str(ws_code)]["name"], "Starlight Envoy")
            self.assertTrue(mixed_saved["cards"][str(inst_code)]["is_custom"])
            self.assertEqual(mixed_saved["cards"][str(inst_code)]["source"], "installed_pack")
            self.assertEqual(mixed_saved["cards"][str(inst_code)]["name"], "Ember Wyvern")

            req_packs = dm.resolve_deck_custom_packs("mixed_custom")
            self.assertEqual([p["pack_key"] for p in req_packs], ["alice/starlight", "bob/ember-pack"])
            bob_pack = next(p for p in req_packs if p["pack_key"] == "bob/ember-pack")
            self.assertEqual(bob_pack["passcodes"], [inst_code])
            self.assertTrue(bob_pack["compat_sha256"])
            self.assertTrue(bob_pack["public_key"])

            # 3. Transparently list & load desktop deck in <profile>/deck/
            legacy_file = prof / "deck" / "desktop_legacy.ydk"
            legacy_file.parent.mkdir(parents=True, exist_ok=True)
            legacy_file.write_text(f"#created by EDOPro\n#main\n{ws_code}\n#extra\n!side\n", encoding="utf-8")

            listed = dm.list_decks()
            by_id = {d["id"]: d for d in listed}
            self.assertEqual(set(by_id.keys()), {"desktop_legacy", "mixed_custom", "official_only"})
            self.assertEqual(by_id["desktop_legacy"]["source_dir"], "deck")
            self.assertTrue(by_id["desktop_legacy"]["has_custom_cards"])
            self.assertEqual(by_id["desktop_legacy"]["custom_pack_ids"], ["alice/starlight"])
            self.assertFalse(by_id["official_only"]["has_custom_cards"])

    def test_http_and_web_runtime_parity(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="studio_decks_http_") as http_td,
            tempfile.TemporaryDirectory(prefix="studio_decks_web_") as web_td,
        ):
            cdb = Path(http_td) / "cards.cdb"
            _make_official_cdb(cdb)
            os.environ["EDOPRO_OFFICIAL_CDB"] = str(cdb)

            server = self._start_server(Path(http_td))
            runtime = WebStudioRuntime(Path(web_td))
            self.addCleanup(runtime.close)

            # Seed identical workspace card in both profiles
            ws_payload = {"creator_id": "par", "pack_id": "deckpack"}
            card_payload = {
                "pack": "par/deckpack",
                "card": {"name": "Parity Wyrm", "type": 0x21, "atk": 2000, "def": 1500, "level": 5},
            }
            _http_call(server.port, "POST", "/api/workspace/init", token=server.session_token, json_body=ws_payload)
            runtime.dispatch_api_request("POST", "/api/workspace/init", body=ws_payload)

            _, _, hc_raw = _http_call(
                server.port, "POST", "/api/cards", token=server.session_token, json_body=card_payload
            )
            wc = runtime.dispatch_api_request("POST", "/api/cards", body=card_payload)
            custom_code = int(json.loads(hc_raw.decode("utf-8"))["passcode"])
            self.assertEqual(custom_code, int(wc["json"]["passcode"]))

            # CSRF protection check on HTTP POST /api/decks
            unauth_status, _, _ = _http_call(
                server.port,
                "POST",
                "/api/decks",
                json_body={"id": "unauth", "main": [55144522], "extra": [], "side": []},
            )
            self.assertEqual(unauth_status, 403)

            # POST /api/decks
            save_body = {
                "id": "parity_deck",
                "name": "Parity Deck",
                "main": [55144522, custom_code],
                "extra": [44508094],
                "side": [5318639],
            }
            hs_status, _, hs_raw = _http_call(
                server.port, "POST", "/api/decks", token=server.session_token, json_body=save_body
            )
            ws_save = runtime.dispatch_api_request("POST", "/api/decks", body=json.dumps(save_body))
            self.assertEqual(hs_status, 200)
            self.assertEqual(ws_save["status"], 200)
            hs_json = json.loads(hs_raw.decode("utf-8"))
            self.assertTrue(hs_json["ok"])
            self.assertEqual(ws_save["json"]["deck"]["main"], hs_json["deck"]["main"])
            self.assertEqual(ws_save["json"]["deck"]["custom_pack_ids"], ["par/deckpack"])

            # POST /api/decks/import-ydk
            imp_body = {
                "id": "imported_deck",
                "ydk_text": "#created by Test\n#main\n55144522\n83764718\n#extra\n!side\n5318639\n",
            }
            hi_status, _, hi_raw = _http_call(
                server.port, "POST", "/api/decks/import-ydk", token=server.session_token, json_body=imp_body
            )
            wi_res = runtime.dispatch_api_request("POST", "/api/decks/import-ydk", body=imp_body)
            self.assertEqual(hi_status, 200)
            self.assertEqual(wi_res["status"], 200)
            self.assertEqual(
                wi_res["json"]["deck"]["main"],
                json.loads(hi_raw.decode("utf-8"))["deck"]["main"],
            )

            # GET /api/decks
            hl_status, _, hl_raw = _http_call(server.port, "GET", "/api/decks")
            wl_res = runtime.dispatch_api_request("GET", "/api/decks")
            self.assertEqual(hl_status, 200)
            self.assertEqual(wl_res["status"], 200)
            hl_json = json.loads(hl_raw.decode("utf-8"))
            self.assertEqual(
                [d["id"] for d in hl_json["decks"]],
                [d["id"] for d in wl_res["json"]["decks"]],
            )
            self.assertEqual([d["id"] for d in hl_json["decks"]], ["imported_deck", "parity_deck"])

            # GET /api/decks/<deck_id>
            hg_status, _, hg_raw = _http_call(server.port, "GET", "/api/decks/parity_deck")
            wg_res = runtime.dispatch_api_request("GET", "/api/decks/parity_deck")
            self.assertEqual(hg_status, 200)
            self.assertEqual(wg_res["status"], 200)
            hg_json = json.loads(hg_raw.decode("utf-8"))
            self.assertEqual(hg_json["deck"]["cards"][str(custom_code)]["name"], "Parity Wyrm")
            self.assertEqual(wg_res["json"]["deck"]["cards"][str(custom_code)]["name"], "Parity Wyrm")

            # GET /api/decks/<deck_id>/ydk (raw text/plain AND ?format=json)
            hy_status, hy_hdrs, hy_raw = _http_call(server.port, "GET", "/api/decks/parity_deck/ydk")
            wy_raw = runtime.dispatch_api_request("GET", "/api/decks/parity_deck/ydk")
            self.assertEqual(hy_status, 200)
            self.assertTrue(hy_hdrs.get("content-type", "").startswith("text/plain"))
            self.assertEqual(wy_raw["status"], 200)
            self.assertTrue(wy_raw["is_binary"])
            self.assertEqual(base64.b64decode(wy_raw["body_b64"]), hy_raw)

            hyj_status, _, hyj_raw = _http_call(
                server.port, "GET", "/api/decks/parity_deck/ydk?format=json"
            )
            wyj_res = runtime.dispatch_api_request(
                "GET", "/api/decks/parity_deck/ydk", query_string="format=json"
            )
            self.assertEqual(hyj_status, 200)
            self.assertEqual(wyj_res["status"], 200)
            self.assertFalse(wyj_res["is_binary"])
            self.assertEqual(wyj_res["json"], json.loads(hyj_raw.decode("utf-8")))
            self.assertIn("#created by EDOPro Studio", wyj_res["json"]["ydk"])

            # Traversal & 404 error parity
            ht_status, _, ht_raw = _http_call(server.port, "GET", "/api/decks/..%2Fsecret")
            wt_res = runtime.dispatch_api_request("GET", "/api/decks/..%2Fsecret")
            self.assertEqual(ht_status, 400)
            self.assertEqual(wt_res["status"], 400)
            self.assertEqual(wt_res["json"]["error"], json.loads(ht_raw.decode("utf-8"))["error"])

            hm_status, _, _ = _http_call(server.port, "GET", "/api/decks/missing_deck")
            wm_res = runtime.dispatch_api_request("GET", "/api/decks/missing_deck")
            self.assertEqual(hm_status, 404)
            self.assertEqual(wm_res["status"], 404)

            # DELETE /api/decks/<deck_id>
            hd_status, _, hd_raw = _http_call(
                server.port, "DELETE", "/api/decks/imported_deck", token=server.session_token
            )
            wd_res = runtime.dispatch_api_request("DELETE", "/api/decks/imported_deck")
            self.assertEqual(hd_status, 200)
            self.assertEqual(wd_res["status"], 200)
            self.assertTrue(json.loads(hd_raw.decode("utf-8"))["deleted"])
            self.assertTrue(wd_res["json"]["deleted"])

    def test_cli_decks_parity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_decks_cli_") as td:
            root = Path(td)
            prof = root / "profile"
            cdb = root / "cards.cdb"
            _make_official_cdb(cdb)
            os.environ["EDOPRO_OFFICIAL_CDB"] = str(cdb)

            ydk_src = root / "sample.ydk"
            ydk_src.write_text(
                "#created by Test\n#name CLI Sample\n#main\n55144522\n83764718\n#extra\n44508094\n!side\n5318639\n",
                encoding="utf-8",
            )

            rc, imp = _run_cli_json(
                ["--profile", str(prof), "--json", "decks", "import-ydk", "cli_deck", str(ydk_src)]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(imp["ok"])
            self.assertEqual(imp["deck"]["id"], "cli_deck")
            self.assertEqual(imp["deck"]["name"], "CLI Sample")

            rc, lst = _run_cli_json(["--profile", str(prof), "--json", "decks", "list"])
            self.assertEqual(rc, 0)
            self.assertEqual(lst["count"], 1)
            self.assertEqual(lst["decks"][0]["id"], "cli_deck")

            rc, shown = _run_cli_json(["--profile", str(prof), "--json", "decks", "show", "cli_deck"])
            self.assertEqual(rc, 0)
            self.assertEqual(shown["deck"]["main"], [55144522, 83764718])
            self.assertEqual(shown["deck"]["cards"]["55144522"]["name"], "Pot of Greed")

            out_file = root / "exported.ydk"
            rc, exp = _run_cli_json(
                [
                    "--profile",
                    str(prof),
                    "--json",
                    "decks",
                    "export-ydk",
                    "cli_deck",
                    "--output",
                    str(out_file),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            self.assertEqual(out_file.read_text(encoding="utf-8"), exp["ydk"])

            rc, deleted = _run_cli_json(
                ["--profile", str(prof), "--json", "decks", "delete", "cli_deck"]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(deleted["deleted"])

            rc_after, lst_after = _run_cli_json(["--profile", str(prof), "--json", "decks", "list"])
            self.assertEqual(rc_after, 0)
            self.assertEqual(lst_after["count"], 0)

    def test_profile_bundle_roundtrip_with_decks_manager(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_decks_bundle_") as td:
            root = Path(td)
            src = root / "src"
            dst_merge = root / "dst_merge"
            dst_replace = root / "dst_replace"
            cdb = root / "cards.cdb"
            _make_official_cdb(cdb)
            os.environ["EDOPRO_OFFICIAL_CDB"] = str(cdb)

            svc = StudioService(profile=src)
            self.addCleanup(svc.close)
            ws = svc.workspace_init("bundleguy", "bundlepack", display_name="Bundle Pack")
            custom_card = svc.create_card(
                ws["pack_key"],
                {"name": "Bundle Dragon", "type": 0x21, "atk": 2500, "def": 2000, "level": 7},
            )
            custom_code = int(custom_card["passcode"])

            src_dm = DeckManager(src)
            src_dm.save_deck(
                "bundle_custom",
                [55144522, custom_code],
                [44508094],
                [5318639],
                name="Bundle Custom Deck",
            )
            src_dm.save_deck(
                "bundle_official",
                [55144522, 83764718],
                [],
                [],
                name="Bundle Official Deck",
            )

            bundle_bytes, manifest = export_profile_bundle(src)
            self.assertEqual(manifest["decks_count"], 2)
            self.assertEqual(manifest["source_deck_dir"], "decks")
            inspected = inspect_profile_bundle(bundle_bytes)
            self.assertEqual(inspected["decks_count"], 2)

            # Merge import
            import_profile_bundle(dst_merge, bundle_bytes, mode="merge")
            merge_dm = DeckManager(dst_merge)
            merge_list = {d["id"]: d for d in merge_dm.list_decks()}
            self.assertEqual(set(merge_list.keys()), {"bundle_custom", "bundle_official"})
            self.assertTrue(merge_list["bundle_custom"]["has_custom_cards"])
            self.assertEqual(merge_list["bundle_custom"]["custom_pack_ids"], ["bundleguy/bundlepack"])
            self.assertFalse(merge_list["bundle_official"]["has_custom_cards"])
            loaded_custom = merge_dm.get_deck("bundle_custom")
            self.assertEqual(loaded_custom["name"], "Bundle Custom Deck")
            self.assertEqual(loaded_custom["main"], [55144522, custom_code])

            # Replace import
            import_profile_bundle(dst_replace, bundle_bytes, mode="replace")
            rep_dm = DeckManager(dst_replace)
            rep_list = {d["id"]: d for d in rep_dm.list_decks()}
            self.assertEqual(set(rep_list.keys()), {"bundle_custom", "bundle_official"})
            self.assertEqual(rep_dm.get_deck("bundle_custom")["custom_pack_ids"], ["bundleguy/bundlepack"])


if __name__ == "__main__":
    unittest.main()
