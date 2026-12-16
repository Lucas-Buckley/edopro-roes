"""Tests for WASM verifier hook in verifier.py and web official assets/lazy fetch in official_cards.py."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.compiler.verifier import (
    TYPE_EFFECT,
    TYPE_MONSTER,
    TYPE_SPELL,
    _has_ocg_bridge,
    get_wasm_verifier_hook,
    set_wasm_verifier_hook,
    verify_card_in_engine,
    verify_card_in_ocgcore,
)
from studio.core.http_client import HttpResponse, set_http_transport
from studio.core.official_cards import (
    OFFICIAL_ART_CDN_TEMPLATE,
    OFFICIAL_ART_FULL_CDN_TEMPLATE,
    find_official_cdb,
    find_official_script_dirs,
    inspect_official_card,
    load_official_script,
    reset_official_web_assets,
    search_official_cards,
    set_official_web_assets,
)

_SAMPLE_POT_OF_GREED_LUA = """-- Pot of Greed
local s,id=GetID()
function s.initial_effect(c)
\tlocal e1=Effect.CreateEffect(c)
\te1:SetCategory(CATEGORY_DRAW)
\te1:SetType(EFFECT_TYPE_ACTIVATE)
\te1:SetCode(EVENT_FREE_CHAIN)
\te1:SetTarget(s.target)
\te1:SetOperation(s.activate)
\tc:RegisterEffect(e1)
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
\tif chk==0 then return Duel.IsPlayerCanDraw(tp,2) end
\tDuel.SetTargetPlayer(tp)
\tDuel.SetTargetParam(2)
\tDuel.SetOperationInfo(0,CATEGORY_DRAW,nil,0,tp,2)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
\tlocal p,d=Duel.GetChainInfo(0,CHAININFO_TARGET_PLAYER,CHAININFO_TARGET_PARAM)
\tDuel.Draw(p,d,REASON_EFFECT)
end
"""


def _create_synthetic_official_cdb(cdb_path: Path) -> None:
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
        rows = [
            (55144522, 3, 0, 0, TYPE_SPELL, 0, 0, 0, 0, 0, 256, "Pot of Greed", "Draw 2 cards."),
            (
                89631133,
                3,
                0,
                0,
                TYPE_MONSTER | 0x10,
                3000,
                2500,
                8,
                8192,
                16,
                0,
                "Blue-Eyes White Dragon",
                "This legendary dragon is a powerful engine of destruction.",
            ),
            (
                14558127,
                3,
                0,
                0,
                TYPE_MONSTER | TYPE_EFFECT,
                0,
                1800,
                3,
                16,
                4,
                0,
                "Ash Blossom & Joyous Spring",
                "When a card or effect is activated...",
            ),
        ]
        for code, ot, alias, setcode, ctype, atk, defn, lvl, race, attr, cat, name, desc in rows:
            conn.execute(
                "INSERT INTO datas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (code, ot, alias, setcode, ctype, atk, defn, lvl, race, attr, cat),
            )
            conn.execute(
                "INSERT INTO texts VALUES (?, ?, ?, '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '')",
                (code, name, desc),
            )
        conn.commit()
    finally:
        conn.close()


class TestWasmVerifierHook(unittest.TestCase):
    """Tests for pluggable WASM verifier hook and desktop/web routing."""

    def setUp(self) -> None:
        self._prev_runtime = os.environ.get("STUDIO_RUNTIME")
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        set_wasm_verifier_hook(None)
        if self._prev_runtime is None:
            os.environ.pop("STUDIO_RUNTIME", None)
        else:
            os.environ["STUDIO_RUNTIME"] = self._prev_runtime

    def test_set_and_get_wasm_verifier_hook(self) -> None:
        self.assertIsNone(get_wasm_verifier_hook())

        def sample_hook(payload: dict[str, Any]) -> dict[str, Any]:
            return {"ok": True}

        set_wasm_verifier_hook(sample_hook)
        self.assertIs(get_wasm_verifier_hook(), sample_hook)

        set_wasm_verifier_hook(None)
        self.assertIsNone(get_wasm_verifier_hook())

    def test_wasm_hook_pass_path_and_payload_schema(self) -> None:
        os.environ["STUDIO_RUNTIME"] = "web"
        seen_payloads: list[dict[str, Any]] = []

        def fake_wasm_hook(payload: dict[str, Any]) -> dict[str, Any]:
            seen_payloads.append(payload)
            return {
                "ok": True,
                "warnings": ["non-fatal wasm notice"],
                "logs": [{"type": 0, "text": "duel_started"}],
            }

        set_wasm_verifier_hook(fake_wasm_hook)

        card = {
            "passcode": 990900101,
            "name": "WASM Test Knight",
            "type": TYPE_MONSTER | TYPE_EFFECT,
            "atk": 1800,
            "def": 1200,
            "level": 4,
            "race": 1,
            "attribute": 1,
        }
        lua = "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n"
        extra = {"helper.lua": "local M = {}\nreturn M\n"}
        deps = [{"passcode": 990900102, "name": "Dep Card"}]

        res = verify_card_in_ocgcore(
            card,
            lua,
            extra_scripts=extra,
            dependency_cards=deps,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["syntax_ok"])
        self.assertTrue(res["ocgcore_checked"])
        self.assertTrue(res["engine_tested"])
        self.assertEqual(res["backend"], "ocgcore-wasm")
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], ["non-fatal wasm notice"])
        self.assertEqual(res["logs"], [{"type": 0, "text": "duel_started"}])

        self.assertEqual(len(seen_payloads), 1)
        payload = seen_payloads[0]
        self.assertEqual(payload["code"], 990900101)
        self.assertEqual(payload["card"], card)
        self.assertEqual(payload["lua_code"], lua)
        self.assertEqual(payload["extra_scripts"], extra)
        self.assertEqual(payload["dependency_cards"], deps)

        # Also works when native bridge is absent even outside STUDIO_RUNTIME=web.
        os.environ.pop("STUDIO_RUNTIME", None)
        with patch("studio.compiler.verifier._has_ocg_bridge", return_value=False):
            res2 = verify_card_in_engine(card, lua)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["backend"], "ocgcore-wasm")
        self.assertTrue(res2["ocgcore_checked"])
        self.assertEqual(len(seen_payloads), 2)

    def test_wasm_hook_failure_paths(self) -> None:
        os.environ["STUDIO_RUNTIME"] = "web"
        card = {"passcode": 990900103, "name": "Failing Card"}
        valid_lua = "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n"

        # Runtime error reported via errors[]
        set_wasm_verifier_hook(
            lambda _p: {
                "ok": False,
                "errors": ["attempt to call a nil value (field 'MissingApi')"],
                "logs": [{"type": 1, "text": "lua runtime error"}],
            }
        )
        res_err = verify_card_in_ocgcore(card, valid_lua)
        self.assertFalse(res_err["ok"])
        self.assertTrue(res_err["ocgcore_checked"])
        self.assertEqual(res_err["backend"], "ocgcore-wasm")
        self.assertIn("attempt to call a nil value (field 'MissingApi')", res_err["errors"])

        # Lua syntax error reported by WASM hook
        set_wasm_verifier_hook(
            lambda _p: {
                "ok": False,
                "syntax_ok": False,
                "error": "c990900103.lua:3: unexpected symbol near '}'",
            }
        )
        res_syn = verify_card_in_ocgcore(card, valid_lua)
        self.assertFalse(res_syn["ok"])
        self.assertFalse(res_syn["syntax_ok"])
        self.assertTrue(res_syn["ocgcore_checked"])
        self.assertEqual(res_syn["backend"], "ocgcore-wasm")
        self.assertIn("c990900103.lua:3: unexpected symbol near '}'", res_syn["errors"])

        # Failure indicated only via ok=False + logs
        set_wasm_verifier_hook(
            lambda _p: {
                "ok": False,
                "logs": [{"type": 1, "text": "script load failed in wasm"}],
            }
        )
        res_log = verify_card_in_ocgcore(card, valid_lua)
        self.assertFalse(res_log["ok"])
        self.assertIn("script load failed in wasm", res_log["errors"])

        # Hook exception handled cleanly
        def boom(_p: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("wasm trap: unreachable")

        set_wasm_verifier_hook(boom)
        res_exc = verify_card_in_ocgcore(card, valid_lua)
        self.assertFalse(res_exc["ok"])
        self.assertEqual(res_exc["backend"], "ocgcore-wasm")
        self.assertTrue(any("wasm trap: unreachable" in e for e in res_exc["errors"]))

    def test_broken_lua_fails_before_invoking_hook(self) -> None:
        os.environ["STUDIO_RUNTIME"] = "web"
        called = False

        def guard_hook(_p: dict[str, Any]) -> dict[str, Any]:
            nonlocal called
            called = True
            return {"ok": True}

        set_wasm_verifier_hook(guard_hook)

        broken_lua = "function s.initial_effect(c)\n  local x = (\nend\n"
        res = verify_card_in_ocgcore(
            {"passcode": 990900104, "name": "Broken Syntax"},
            broken_lua,
        )
        self.assertFalse(called)
        self.assertFalse(res["ok"])
        self.assertFalse(res["syntax_ok"])
        self.assertFalse(res["ocgcore_checked"])
        self.assertFalse(res["engine_tested"])
        self.assertTrue(res["errors"])

        # Broken extra_scripts also fails before invoking hook
        valid_lua = "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n"
        res_extra = verify_card_in_ocgcore(
            {"passcode": 990900104, "name": "Broken Extra"},
            valid_lua,
            extra_scripts={"helper.lua": "if true then\n"},
        )
        self.assertFalse(called)
        self.assertFalse(res_extra["ok"])
        self.assertFalse(res_extra["syntax_ok"])
        self.assertTrue(any("helper.lua" in e for e in res_extra["errors"]))

    def test_desktop_libocg_bridge_takes_precedence_over_hook(self) -> None:
        os.environ.pop("STUDIO_RUNTIME", None)
        hook_calls = 0

        def wasm_hook(_p: dict[str, Any]) -> dict[str, Any]:
            nonlocal hook_calls
            hook_calls += 1
            return {"ok": True}

        set_wasm_verifier_hook(wasm_hook)
        card = {
            "passcode": 990900105,
            "name": "Native Precedence Card",
            "type": TYPE_MONSTER | TYPE_EFFECT,
            "atk": 1600,
            "def": 1000,
            "level": 4,
            "race": 1,
            "attribute": 1,
        }
        lua = "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n"

        if _has_ocg_bridge():
            res = verify_card_in_ocgcore(card, lua)
            self.assertTrue(res["ok"], res["errors"])
            self.assertTrue(res["engine_tested"])
            self.assertTrue(res["ocgcore_checked"])
            self.assertEqual(res["backend"], "ocgcore-native")
            self.assertEqual(hook_calls, 0)
        else:
            # Verify precedence logic even when libocg_bridge binary is absent in an environment.
            with patch("studio.compiler.verifier._has_ocg_bridge", return_value=True):
                with self.assertRaises(Exception):
                    # Attempts native DuelRunner import/execution rather than invoking WASM hook
                    verify_card_in_ocgcore(card, lua)
            self.assertEqual(hook_calls, 0)


class TestOfficialCardsWebAssetsAndLazyFetch(unittest.TestCase):
    """Tests for web asset overrides, lazy remote script fetching/caching, and CDN art URLs."""

    def setUp(self) -> None:
        self._prev_env = {
            k: os.environ.get(k)
            for k in (
                "STUDIO_RUNTIME",
                "EDOPRO_OFFICIAL_CDB",
                "EDOPRO_OFFICIAL_SCRIPTS",
                "EDOPRO_OFFICIAL_RAW_BASE",
                "EDOPRO_OFFICIAL_ART_CDN_TEMPLATE",
                "EDOPRO_OFFICIAL_ART_FULL_CDN_TEMPLATE",
            )
        }
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        set_http_transport(None)
        reset_official_web_assets()
        for key, prev in self._prev_env.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev

    def test_lazy_script_fetch_caches_locally_and_avoids_repeat_http(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_official_web_") as tmp_dir:
            tmp = Path(tmp_dir)
            cdb_path = tmp / "cards.cdb"
            _create_synthetic_official_cdb(cdb_path)
            cache_dir = tmp / "scripts_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            profile_dir = tmp / "profile"
            profile_dir.mkdir(parents=True, exist_ok=True)

            os.environ["STUDIO_RUNTIME"] = "web"
            raw_base = "https://cdn.example.invalid/CardScripts/official"
            set_official_web_assets(
                cdb_path=cdb_path,
                scripts_dir=cache_dir,
                script_raw_base=raw_base,
            )

            self.assertEqual(find_official_cdb(profile_root=profile_dir), cdb_path.resolve())
            self.assertEqual(
                find_official_script_dirs(profile_root=profile_dir),
                [cache_dir.resolve()],
            )

            http_calls: list[tuple[str, float]] = []

            def fake_transport(
                url: str,
                method: str,
                headers: dict[str, str],
                body: bytes | None,
                timeout: float,
            ) -> HttpResponse:
                http_calls.append((url, timeout))
                if url == f"{raw_base}/c55144522.lua":
                    return HttpResponse(200, {}, _SAMPLE_POT_OF_GREED_LUA.encode("utf-8"))
                return HttpResponse(404, {}, b"Not Found")

            set_http_transport(fake_transport)

            # First load fetches remotely and caches locally
            lua_1 = load_official_script(55144522, profile_root=profile_dir)
            self.assertIsNotNone(lua_1)
            self.assertIn("CATEGORY_DRAW", lua_1 or "")
            self.assertEqual(len(http_calls), 1)
            self.assertEqual(http_calls[0][0], f"{raw_base}/c55144522.lua")
            self.assertAlmostEqual(http_calls[0][1], 10.0)

            cached_file = cache_dir / "c55144522.lua"
            self.assertTrue(cached_file.is_file())
            self.assertEqual(cached_file.read_text(encoding="utf-8"), _SAMPLE_POT_OF_GREED_LUA)

            # Second load & inspect_official_card hit local disk cache with ZERO HTTP calls
            lua_2 = load_official_script(55144522, profile_root=profile_dir)
            self.assertEqual(lua_2, _SAMPLE_POT_OF_GREED_LUA)
            self.assertEqual(len(http_calls), 1)

            inspected = inspect_official_card(55144522, profile_root=profile_dir)
            self.assertTrue(inspected["ok"])
            self.assertTrue(inspected["has_script"])
            self.assertTrue(inspected["card"]["has_script"])
            self.assertEqual(Path(inspected["script_path"]), cached_file.resolve())
            self.assertEqual(inspected["lua_source"], _SAMPLE_POT_OF_GREED_LUA)
            self.assertGreater(inspected["coverage"]["total_steps"], 0)
            self.assertEqual(len(http_calls), 1)

    def test_lazy_fetch_prefers_official_subdir_and_handles_404_and_network_errors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_official_404_") as tmp_dir:
            tmp = Path(tmp_dir)
            cdb_path = tmp / "cards.cdb"
            _create_synthetic_official_cdb(cdb_path)
            scripts_root = tmp / "scripts"
            official_sub = scripts_root / "official"
            official_sub.mkdir(parents=True, exist_ok=True)
            profile_dir = tmp / "profile"
            profile_dir.mkdir(parents=True, exist_ok=True)

            # Configure via environment variables
            os.environ["STUDIO_RUNTIME"] = "web"
            os.environ["EDOPRO_OFFICIAL_CDB"] = str(cdb_path)
            os.environ["EDOPRO_OFFICIAL_SCRIPTS"] = str(scripts_root)
            os.environ["EDOPRO_OFFICIAL_RAW_BASE"] = "https://raw.example.invalid/official/"

            calls: list[str] = []

            def err_transport(
                url: str,
                method: str,
                headers: dict[str, str],
                body: bytes | None,
                timeout: float,
            ) -> HttpResponse:
                calls.append(url)
                if url.endswith("c89631133.lua"):
                    return HttpResponse(404, {}, b"404: Not Found")
                if url.endswith("c14558127.lua"):
                    raise OSError("Simulated offline network failure")
                return HttpResponse(200, {}, _SAMPLE_POT_OF_GREED_LUA.encode("utf-8"))

            set_http_transport(err_transport)

            # 404 handled gracefully (no exception, no file cached)
            self.assertIsNone(load_official_script(89631133, profile_root=profile_dir))
            self.assertFalse((official_sub / "c89631133.lua").exists())

            bewd = inspect_official_card(89631133, profile_root=profile_dir)
            self.assertTrue(bewd["ok"])
            self.assertFalse(bewd["has_script"])
            self.assertIsNone(bewd["script_path"])
            self.assertEqual(bewd["lua_source"], "")

            # Network exception handled gracefully
            self.assertIsNone(load_official_script(14558127, profile_root=profile_dir))
            self.assertFalse((official_sub / "c14558127.lua").exists())

            # Successful fetch caches inside <scripts_dir>/official/ when it exists
            inspected_pot = inspect_official_card(55144522, profile_root=profile_dir)
            self.assertTrue(inspected_pot["has_script"])
            self.assertTrue((official_sub / "c55144522.lua").is_file())
            self.assertEqual(
                Path(inspected_pot["script_path"]),
                (official_sub / "c55144522.lua").resolve(),
            )

            # Subsequent inspect hits local <scripts_dir>/official/c55144522.lua with 0 HTTP calls
            calls_before = len(calls)
            inspected_pot_2 = inspect_official_card(55144522, profile_root=profile_dir)
            self.assertTrue(inspected_pot_2["has_script"])
            self.assertEqual(len(calls), calls_before)

    def test_art_url_cdn_template_population_and_local_art_precedence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_official_art_") as tmp_dir:
            tmp = Path(tmp_dir)
            cdb_path = tmp / "cards.cdb"
            _create_synthetic_official_cdb(cdb_path)
            profile_dir = tmp / "profile"
            profile_dir.mkdir(parents=True, exist_ok=True)

            os.environ["STUDIO_RUNTIME"] = "web"
            set_official_web_assets(cdb_path=cdb_path, scripts_dir=tmp / "scripts")

            # Default CDN templates in search and inspect
            search_res = search_official_cards(query="Pot of Greed", profile_root=profile_dir)
            self.assertTrue(search_res["ok"])
            self.assertEqual(len(search_res["items"]), 1)
            pot_item = search_res["items"][0]
            self.assertEqual(
                pot_item["art_url"],
                OFFICIAL_ART_CDN_TEMPLATE.format(code=55144522),
            )
            self.assertEqual(
                pot_item["art_full_url"],
                OFFICIAL_ART_FULL_CDN_TEMPLATE.format(code=55144522),
            )
            self.assertTrue(len(search_res["staples"]) >= 2)
            for staple in search_res["staples"]:
                code = staple["passcode"]
                self.assertEqual(staple["art_url"], OFFICIAL_ART_CDN_TEMPLATE.format(code=code))
                self.assertEqual(
                    staple["art_full_url"], OFFICIAL_ART_FULL_CDN_TEMPLATE.format(code=code)
                )

            insp = inspect_official_card(89631133, profile_root=profile_dir)
            self.assertEqual(
                insp["card"]["art_url"],
                "https://images.ygoprodeck.com/images/cards_small/89631133.jpg",
            )
            self.assertEqual(
                insp["card"]["art_full_url"],
                "https://images.ygoprodeck.com/images/cards/89631133.jpg",
            )

            # Custom CDN templates via set_official_web_assets
            set_official_web_assets(
                art_cdn_template="https://art.example.invalid/small/{code}.webp",
                art_full_cdn_template="https://art.example.invalid/full/{code}.webp",
            )
            custom_search = search_official_cards(query="89631133", profile_root=profile_dir)
            self.assertEqual(
                custom_search["items"][0]["art_url"],
                "https://art.example.invalid/small/89631133.webp",
            )
            self.assertEqual(
                custom_search["items"][0]["art_full_url"],
                "https://art.example.invalid/full/89631133.webp",
            )

            # When a local image exists in profile/pics, art_path is set instead of art_url
            pics_dir = profile_dir / "pics"
            pics_dir.mkdir(parents=True, exist_ok=True)
            local_png = pics_dir / "55144522.png"
            local_png.write_bytes(b"\x89PNG\r\n\x1a\nLOCALART")

            local_insp = inspect_official_card(55144522, profile_root=profile_dir)
            self.assertTrue(local_insp["card"].get("has_art"))
            self.assertEqual(Path(local_insp["card"]["art_path"]), local_png.resolve())
            self.assertNotIn("art_url", local_insp["card"])
            self.assertNotIn("art_full_url", local_insp["card"])


if __name__ == "__main__":
    unittest.main()
