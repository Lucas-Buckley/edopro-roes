import hashlib
import json
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "data" / "roes_manifest.json"
ROES_CDB = ROOT / "build" / "roes.cdb"
STRINGS_CONF = ROOT / "build" / "strings.conf"
LFLIST_CONF = ROOT / "build" / "lflist.conf"

ID_NUR = 990400001
ID_APOCALYPSE = 990400002
ID_ESON = 990400003
ID_SHIP = 990400004
ID_OMEN = 990400005
DARK_MAGICIAN = 46986414


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestCdbAndLflist(unittest.TestCase):
    def test_deterministic_cdb_and_config_generation(self) -> None:
        from tools import build_cdb

        build_cdb.build_all(ROOT)
        h1 = sha256_file(ROES_CDB)
        build_cdb.build_all(ROOT)
        h2 = sha256_file(ROES_CDB)
        self.assertEqual(h1, h2, "CDB build must be byte-for-byte deterministic")

        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        conn = sqlite3.connect(ROES_CDB)
        try:
            rows = conn.execute("SELECT id, type, atk, def, level, race, attribute FROM datas ORDER BY id").fetchall()
            self.assertEqual(len(rows), 9)
            texts = conn.execute("SELECT id, name, desc FROM texts ORDER BY id").fetchall()
            self.assertEqual(len(texts), 9)
            by_id = {r[0]: r for r in texts}
            self.assertEqual(by_id[ID_ESON][1], "Eson the Searcher")
            self.assertIn("[Celestial / Pendulum / Transcendent / Effect]", by_id[ID_ESON][2])
            self.assertIn("[ Pendulum Effect ]", by_id[ID_ESON][2])
            self.assertIn("[ Monster Effect ]", by_id[ID_ESON][2])
            self.assertIn("[Psychic / Undying / Effect]", by_id[990400002][2])
            self.assertIn("[Equip Spell (Mantle)]", by_id[990400006][2])
        finally:
            conn.close()

        strings_txt = STRINGS_CONF.read_text(encoding="utf-8")
        self.assertIn("!system 2503 Celestial", strings_txt)
        self.assertIn("!counter 0x1e00 Plague Counter", strings_txt)
        self.assertIn("!setname 0x0e00 Apocalyptic", strings_txt)
        self.assertIn("!setname 0x0e01 Mantle", strings_txt)
        self.assertIn("!setname 0x0e02 Undying", strings_txt)
        self.assertIn("!setname 0x0e03 Transcendent", strings_txt)

        lf_txt = LFLIST_CONF.read_text(encoding="utf-8")
        self.assertNotIn("$whitelist", lf_txt)
        for card in manifest["cards"]:
            self.assertIn(f"{card['passcode']} {card['limit']}", lf_txt)

    def test_omen_vertical_slice_real_core_search_and_rejection(self) -> None:
        from tools import build_cdb
        from driver.duel_runner import DuelConfig, DuelRunner, LOCATION_DECK, LOCATION_HAND

        build_cdb.build_all(ROOT)

        script_dirs = [
            ROOT / "scripts",
            ROOT / "vendor" / "CardScripts",
            ROOT / "vendor" / "CardScripts" / "official",
            ROOT / "vendor" / "CardScripts" / "unofficial",
        ]
        cdb_paths = [ROES_CDB, ROOT / "vendor" / "BabelCDB" / "cards.cdb"]
        stub_scripts = {
            f"c{ID_NUR}.lua": "local s,id=GetID()\nfunction s.initial_effect(c) end\n",
            f"c{ID_APOCALYPSE}.lua": "local s,id=GetID()\nfunction s.initial_effect(c) end\n",
            f"c{ID_SHIP}.lua": "local s,id=GetID()\nfunction s.initial_effect(c) end\n",
        }

        # Positive case: 2 Omens in hand; SHIP, Nur, Apocalypse, Dark Magician in Deck
        cfg = DuelConfig(
            seed=(777, 888, 999, 111),
            cdb_paths=cdb_paths,
            script_dirs=script_dirs,
            inline_scripts=stub_scripts,
            p0_deck=[ID_SHIP, ID_NUR, ID_APOCALYPSE, DARK_MAGICIAN, DARK_MAGICIAN],
            p0_hand=[ID_OMEN, ID_OMEN],
            p1_deck=[DARK_MAGICIAN] * 5,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )
        runner = DuelRunner(cfg)
        seen_choices: list[list[int]] = []
        omen_activations = 0

        def policy(r: DuelRunner, msg: dict) -> bytes | None:
            nonlocal omen_activations
            if msg["msg"] == "SELECT_IDLECMD":
                for idx, act in enumerate(msg["activatable"]):
                    if act["code"] == ID_OMEN:
                        omen_activations += 1
                        return r.encode_idle_activate(idx)
                return r.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = sorted(c["code"] for c in msg["cards"])
                seen_choices.append(codes)
                # Must offer ONLY En Sabah Nur and SHIP (not Apocalypse or Dark Magician)
                self.assertEqual(codes, [ID_NUR, ID_SHIP])
                ship_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_SHIP)
                return r.encode_select_cards([ship_idx])
            return None

        runner.run(
            policy,
            max_steps=40,
            stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1,
        )
        self.assertEqual(runner.logs_errors(), [])
        self.assertEqual(omen_activations, 1, "Hard OPT must prevent second Omen activation")
        self.assertEqual(len(seen_choices), 1)
        hand_codes = [c["code"] for c in runner.query_location(0, LOCATION_HAND)]
        deck_codes = [c["code"] for c in runner.query_location(0, LOCATION_DECK)]
        self.assertIn(ID_SHIP, hand_codes)
        self.assertNotIn(ID_SHIP, deck_codes)
        runner.close()

        # Negative case: only Apocalypse and Dark Magician in Deck -> Omen cannot activate
        cfg_neg = DuelConfig(
            seed=(777, 888, 999, 222),
            cdb_paths=cdb_paths,
            script_dirs=script_dirs,
            inline_scripts=stub_scripts,
            p0_deck=[ID_APOCALYPSE, DARK_MAGICIAN, DARK_MAGICIAN, DARK_MAGICIAN],
            p0_hand=[ID_OMEN],
            p1_deck=[DARK_MAGICIAN] * 4,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )
        r_neg = DuelRunner(cfg_neg)

        def neg_policy(r: DuelRunner, msg: dict) -> bytes | None:
            if msg["msg"] == "SELECT_IDLECMD":
                omen_acts = [a for a in msg["activatable"] if a["code"] == ID_OMEN]
                self.assertEqual(omen_acts, [], "Omen must not be activatable without SHIP or Nur in Deck")
                return r.encode_idle_to_ep()
            return None

        r_neg.run(
            neg_policy,
            max_steps=20,
            stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1,
        )
        self.assertEqual(r_neg.logs_errors(), [])
        r_neg.close()

    def test_isolated_dev_profile_staging(self) -> None:
        from tools import build_cdb

        build_cdb.build_all(ROOT)
        dev_dir = ROOT / "local" / "edopro-dev"
        if dev_dir.is_dir():
            build_cdb.stage_dev_profile(ROOT, dev_dir)
            self.assertTrue((dev_dir / "expansions" / "roes.cdb").is_file())
            self.assertTrue((dev_dir / "expansions" / "strings.conf").is_file())
            self.assertTrue((dev_dir / "lflists" / "roes.lflist.conf").is_file())
            self.assertTrue((dev_dir / "expansions" / "script" / f"c{ID_OMEN}.lua").is_file())


if __name__ == "__main__":
    unittest.main()
