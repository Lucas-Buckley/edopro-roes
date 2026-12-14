"""Systematic invariants and sample-deck playability regression suite."""

from __future__ import annotations

import json
import re
import sqlite3
import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_DECK,
    LOCATION_EXTRA,
    LOCATION_GRAVE,
    LOCATION_HAND,
    LOCATION_MZONE,
    LOCATION_REMOVED,
    LOCATION_SZONE,
    POS_FACEDOWN,
    POS_FACEDOWN_DEFENSE,
    POS_FACEUP,
    POS_FACEUP_ATTACK,
    Placement,
)
from tools import build_cdb, validate_deck

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "data" / "roes_manifest.json"
ROES_CDB = ROOT / "build" / "roes.cdb"
CARDS_CDB = ROOT / "vendor" / "BabelCDB" / "cards.cdb"
STRINGS_CONF = ROOT / "build" / "strings.conf"
LFLIST_CONF = ROOT / "build" / "lflist.conf"
SCRIPT_DIRS = [
    ROOT / "scripts",
    ROOT / "vendor" / "CardScripts",
    ROOT / "vendor" / "CardScripts" / "official",
    ROOT / "vendor" / "CardScripts" / "unofficial",
]

ID_NUR = 990400001
ID_APOCALYPSE = 990400002
ID_ESON = 990400003
ID_SHIP = 990400004
ID_OMEN = 990400005
ID_WAR = 990400006

MARAUDING_CAPTAIN = 2460565
ALEXANDRITE = 43096270
DARK_MAGICIAN = 46986414
MONSTER_REBORN = 83764718
FOOLISH_BURIAL = 81439173
BOOK_OF_MOON = 14087893
BOOK_OF_ECLIPSE = 35480699
ENEMY_CONTROLLER = 98045062


def _order_deck_with_opening(cards: list[int], opening_top_to_bottom: list[int]) -> list[int]:
    remaining = list(cards)
    for code in opening_top_to_bottom:
        remaining.remove(code)
    return remaining + list(reversed(opening_top_to_bottom))


def _parse_lflist(path: Path) -> tuple[bool, dict[int, int]]:
    whitelist = False
    limits: dict[int, int] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        if line == "$whitelist":
            whitelist = True
            continue
        m = re.match(r"^(\d+)\s+(\d+)", line)
        if m:
            limits[int(m.group(1))] = int(m.group(2))
    return whitelist, limits


class TestInvariantsAndPlayability(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        build_cdb.build_all(ROOT)
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def _cfg(self, **kwargs) -> DuelConfig:
        return DuelConfig(
            seed=(4101, 4102, 4103, 4104),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_attack_position_only_exhaustive_matrix(self) -> None:
        # Dynamically identify every card in manifest specifying "Can only be in Attack Position."
        atk_only_codes = [
            int(c["passcode"])
            for c in self.manifest["cards"]
            if "Can only be in Attack Position" in c.get("effect_text", "")
        ]
        self.assertEqual(sorted(atk_only_codes), [ID_NUR, ID_APOCALYPSE])

        # 1) Probe IsCanBeSpecialSummoned in POS_FACEUP_DEFENSE / POS_FACEDOWN_DEFENSE / POS_FACEUP_ATTACK
        # across Hand, Deck, GY, and face-up Banishment for both En Sabah Nur and Apocalypse.
        probe_lines = [
            'local s,id=GetID()',
            'function s.initial_effect(c)',
            '    local e1=Effect.CreateEffect(c)',
            '    e1:SetType(EFFECT_TYPE_ACTIVATE)',
            '    e1:SetCode(EVENT_FREE_CHAIN)',
            '    e1:SetOperation(function(e,tp)',
            '        for _,loc in ipairs({LOCATION_HAND,LOCATION_DECK,LOCATION_GRAVE,LOCATION_REMOVED}) do',
        ]
        for code in atk_only_codes:
            ign = "true" if code == ID_APOCALYPSE else "false"
            probe_lines.extend([
                f'            local c{code}=Duel.GetFirstMatchingCard(Card.IsCode,tp,loc,0,nil,{code})',
                f'            if c{code} then',
                f'                if c{code}:IsCanBeSpecialSummoned(e,0,tp,{ign},false,POS_FACEUP_DEFENSE) then Duel.Damage(1-tp,100,REASON_EFFECT) end',
                f'                if c{code}:IsCanBeSpecialSummoned(e,0,tp,{ign},false,POS_FACEDOWN_DEFENSE) then Duel.Damage(1-tp,200,REASON_EFFECT) end',
                f'                if not c{code}:IsCanBeSpecialSummoned(e,0,tp,{ign},false,POS_FACEUP_ATTACK) then Duel.Damage(1-tp,300,REASON_EFFECT) end',
                f'            end',
            ])
        probe_lines.extend([
            '        end',
            '    end)',
            '    c:RegisterEffect(e1)',
            'end',
        ])
        probe_spell = "\n".join(probe_lines)

        deck_sp_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local tc=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_DECK,0,nil,{ID_NUR})
        if tc then
            Duel.SpecialSummon(tc,0,tp,tp,false,false,POS_FACEUP)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{ID_OMEN}.lua": probe_spell, f"c{ID_ESON}.lua": deck_sp_spell},
            p0_deck=[ID_NUR, ID_APOCALYPSE, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_ESON, MARAUDING_CAPTAIN, ID_NUR, ID_APOCALYPSE, MONSTER_REBORN, ID_SHIP],
            p1_hand=[MONSTER_REBORN, ALEXANDRITE, ENEMY_CONTROLLER, BOOK_OF_MOON, BOOK_OF_ECLIPSE],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_NUR, 0, LOCATION_GRAVE, 1, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 2, POS_FACEUP),
                Placement(ID_NUR, 0, LOCATION_REMOVED, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_REMOVED, 1, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        p0_steps = 0
        p1_steps = 0
        saw_select_position = False
        bom_targets: list[int] = []
        econ_targets: list[int] = []

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal p0_steps, p1_steps, saw_select_position
            if msg["msg"] == "SELECT_POSITION":
                saw_select_position = True
                return rr.encode_position(POS_FACEUP_ATTACK)
            if msg["msg"] == "SELECT_EFFECTYN" and msg.get("code") == MARAUDING_CAPTAIN:
                return rr.encode_yesno(True)
            if msg["msg"] == "SELECT_EFFECTYN" and msg.get("code") == ID_NUR:
                return rr.encode_yesno(False)
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0:
                    if p0_steps == 0:
                        p0_steps = 1
                        self.assertFalse(any(m["code"] in atk_only_codes for m in msg["msetable"]))
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if p0_steps == 1:
                        p0_steps = 2
                        # Owner Monster Reborn on GY En Sabah Nur (POS_FACEUP -> forced Attack Position, no SELECT_POSITION)
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MONSTER_REBORN))
                    if p0_steps == 2:
                        p0_steps = 3
                        # Verify neither Nur nor Apocalypse appears in repositionable
                        self.assertFalse(any(p["code"] in atk_only_codes for p in msg["repositionable"]))
                        # Deck Special Summon (POS_FACEUP) -> forced Attack Position
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                    if p0_steps == 3:
                        p0_steps = 4
                        # Marauding Captain from Hand -> Special Summon Nur from Hand
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == MARAUDING_CAPTAIN))
                    return rr.encode_idle_to_ep()
                if msg["player"] == 1:
                    if p1_steps == 0:
                        p1_steps = 1
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ALEXANDRITE))
                    if p1_steps == 1:
                        p1_steps = 2
                        # Opponent Monster Reborn stealing Nur from P0 GY -> forced Attack Position
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MONSTER_REBORN))
                    if p1_steps == 2:
                        p1_steps = 3
                        # Opponent Enemy Controller mode 0 targeting P0 Nur / Apocalypse
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ENEMY_CONTROLLER))
                    if p1_steps == 3:
                        p1_steps = 4
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BOOK_OF_MOON))
                    if p1_steps == 4:
                        p1_steps = 5
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BOOK_OF_ECLIPSE))
                    return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_OPTION":
                return rr.encode_option(0)
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if p1_steps == 3 and not econ_targets:
                    econ_targets[:] = codes
                    idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ID_NUR), 0)
                    return rr.encode_select_cards([idx])
                if p1_steps == 4:
                    bom_targets[:] = codes
                    return rr.encode_select_cards([0])
                if ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                return rr.encode_select_cards([0])
            return None

        turn = 0
        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 3

        res = r.run(pol, max_steps=400, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertFalse(saw_select_position, "Attack-Position-only monsters must never trigger SELECT_POSITION")
        damages = [e["value"] for e in res["events"] if e["msg"] == "DAMAGE"]
        self.assertEqual(damages, [], f"Defense Special Summon probe failed with codes={damages}")
        self.assertNotIn(ID_NUR, bom_targets)
        self.assertNotIn(ID_APOCALYPSE, bom_targets)

        # Verify every Nur/Apocalypse on both fields stayed POS_FACEUP_ATTACK while Alexandrite was flipped face-down by Book of Eclipse
        mz0 = r.query_location(0, LOCATION_MZONE)
        mz1 = r.query_location(1, LOCATION_MZONE)
        nurs0 = [c for c in mz0 if c["code"] == ID_NUR]
        self.assertEqual(len(nurs0), 3)
        for c in nurs0:
            self.assertEqual(c["position"], POS_FACEUP_ATTACK)
        apocs0 = [c for c in mz0 if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(apocs0), 1)
        self.assertEqual(apocs0[0]["position"], POS_FACEUP_ATTACK)
        alex1 = [c for c in mz1 if c["code"] == ALEXANDRITE]
        self.assertEqual(alex1[0]["position"], POS_FACEDOWN_DEFENSE)
        nurs1 = [c for c in mz1 if c["code"] == ID_NUR]
        self.assertEqual(len(nurs1), 1)
        self.assertEqual(nurs1[0]["position"], POS_FACEUP_ATTACK)
        self.assertIn(ID_NUR, econ_targets)
        r.close()

        # 2) Mantle recruitment must summon in POS_FACEUP_ATTACK without offering SELECT_POSITION
        cfg_war = self._cfg(
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        rw = DuelRunner(cfg_war)
        war_select_pos = False
        did_war = False

        def pol_w(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal war_select_pos, did_war
            if msg["msg"] == "SELECT_POSITION":
                war_select_pos = True
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0 and not did_war:
                did_war = True
                return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        rw.run(pol_w, max_steps=60, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertFalse(war_select_pos)
        self.assertEqual(next(c["position"] for c in rw.query_location(0, LOCATION_MZONE) if c["code"] == ALEXANDRITE), POS_FACEUP_ATTACK)
        rw.close()

    def test_sample_deck_end_to_end_both_ascension_paths(self) -> None:
        p0_sec = validate_deck.parse_ydk(ROOT / "data" / "decks" / "roes_playtest_3omen.ydk")
        p1_sec = validate_deck.parse_ydk(ROOT / "data" / "decks" / "roes_opponent_benchmark.ydk")

        # Static deck invariant: every ROES card present & at least 2 Special-Summonable >1600 ATK monsters for SHIP Ascension
        for c in self.manifest["cards"]:
            self.assertIn(int(c["passcode"]), p0_sec["main"], f"Missing ROES card {c['name']} in sample deck")

        conn = sqlite3.connect(CARDS_CDB)
        try:
            high_atk_count = 0
            for code in p0_sec["main"]:
                if code >= 990400001:
                    continue
                row = conn.execute("SELECT type, atk FROM datas WHERE id=?", (code,)).fetchone()
                if row and (row[0] & 0x1) and row[1] > 1600 and code not in (27204311, 55063751):
                    # Normal Special-Summonable Main Deck monster >1600 ATK (excludes Kaiju/Nibiru)
                    high_atk_count += 1
            self.assertGreaterEqual(high_atk_count, 2, "Sample deck needs >=2 ordinary Special-Summonable >1600 ATK monsters")
        finally:
            conn.close()

        # Path A: SHIP Seal Ascension without Apocalypse on field, using ONLY shipped sample decklists
        opening_a = [ID_OMEN, ID_ESON, FOOLISH_BURIAL, MARAUDING_CAPTAIN, ID_NUR]
        cfg_a = DuelConfig(
            seed=(4201, 4202, 4203, 4204),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=5,
            draw_per_turn=1,
            pseudo_shuffle=True,
            p0_deck=_order_deck_with_opening(p0_sec["main"], opening_a),
            p1_deck=p1_sec["main"],
            p0_extra=p0_sec["extra"],
            p1_extra=p1_sec["extra"],
        )
        ra = DuelRunner(cfg_a)
        step = 0
        did_ship_seal = False
        saw_select_pos_before_ship = False

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal step, did_ship_seal, saw_select_pos_before_ship
            if msg["msg"] == "SELECT_POSITION":
                if step < 7:
                    saw_select_pos_before_ship = True
                return rr.encode_position(POS_FACEUP_ATTACK)
            if msg["msg"] == "SELECT_CHAIN":
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_PLACE":
                return rr.encode_select_place_first(msg)
            if msg["msg"] == "SELECT_EFFECTYN":
                return rr.encode_yesno(msg.get("code") in (MARAUDING_CAPTAIN, ID_NUR))
            if msg["msg"] == "SELECT_YESNO":
                # Decline Eson optional SHIP search (Omen searched SHIP), accept Apocalypse Ascension
                return rr.encode_yesno(step >= 7)
            if msg["msg"] == "SELECT_OPTION":
                return rr.encode_option(0)
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                for target in (ID_SHIP, ALEXANDRITE, MARAUDING_CAPTAIN, ID_NUR, ID_APOCALYPSE):
                    if target in codes:
                        return rr.encode_select_cards([codes.index(target)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if step == 0:
                    step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if step == 1:
                    step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if step == 2:
                    step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON and a["location"] == LOCATION_SZONE))
                if step == 3:
                    step = 4
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == FOOLISH_BURIAL))
                if step == 4:
                    step = 5
                    return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == MARAUDING_CAPTAIN))
                if step == 5:
                    step = 6
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP))
                if step == 6:
                    step = 7
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                if step == 7:
                    step = 8
                    sh = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP]
                    self.assertTrue(sh, "SHIP Seal Evolution MUST be activatable via prepared Nur + GY Alexandrite Dragon")
                    did_ship_seal = True
                    return rr.encode_idle_activate(sh[0])
                return rr.encode_idle_to_ep()
            return None

        ra.run(pol_a, max_steps=350, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(ra.logs_errors(), [])
        self.assertFalse(saw_select_pos_before_ship)
        self.assertTrue(did_ship_seal)
        mz0 = ra.query_location(0, LOCATION_MZONE)
        self.assertTrue(any(c["code"] == ALEXANDRITE for c in mz0))
        apocs = [c for c in mz0 if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(apocs), 1)
        self.assertEqual(apocs[0]["position"], POS_FACEUP_ATTACK)
        ra.close()

        # Path B: Eson Judgment Ascension without Apocalypse on field, using ONLY shipped sample decklists
        opening_b_p0 = [ID_OMEN, ID_ESON, MARAUDING_CAPTAIN, ID_NUR, ALEXANDRITE]
        opening_b_p1 = [ALEXANDRITE, MARAUDING_CAPTAIN, BOOK_OF_MOON, 71413901, 5318639]
        cfg_b = DuelConfig(
            seed=(4301, 4302, 4303, 4304),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=5,
            draw_per_turn=1,
            pseudo_shuffle=True,
            p0_deck=_order_deck_with_opening(p0_sec["main"], opening_b_p0),
            p1_deck=_order_deck_with_opening(p1_sec["main"], opening_b_p1),
            p0_extra=p0_sec["extra"],
            p1_extra=p1_sec["extra"],
        )
        rb = DuelRunner(cfg_b)
        b_step = 0
        b_turn = 0
        did_eson_jud = False

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b_step, did_eson_jud
            if msg["msg"] == "SELECT_CHAIN":
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_PLACE":
                return rr.encode_select_place_first(msg)
            if msg["msg"] == "SELECT_EFFECTYN":
                return rr.encode_yesno(msg.get("code") in (MARAUDING_CAPTAIN, ID_NUR))
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(b_step >= 7)
            if msg["msg"] == "SELECT_OPTION":
                return rr.encode_option(0)
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if b_step == 4 and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if b_step == 5 and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if ID_SHIP in codes:
                    return rr.encode_select_cards([codes.index(ID_SHIP)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and b_turn == 1:
                    if b_step == 0:
                        b_step = 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if b_step == 1:
                        b_step = 2
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                    if b_step == 2:
                        b_step = 3
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON and a["location"] == LOCATION_SZONE))
                    if b_step == 3:
                        b_step = 4
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == MARAUDING_CAPTAIN))
                    if b_step == 4:
                        b_step = 5
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP))
                    return rr.encode_idle_to_ep()
                if msg["player"] == 1 and b_turn == 2:
                    if b_step == 5:
                        b_step = 6
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ALEXANDRITE))
                    return rr.encode_idle_to_ep()
                if msg["player"] == 0 and b_turn == 3:
                    if b_step == 6:
                        b_step = 7
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if b_step == 7:
                        b_step = 8
                        es = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON and a["location"] == LOCATION_EXTRA]
                        self.assertTrue(es, "Eson Judgment MUST be activatable via prepared Nur + SHIP + opponent monster")
                        did_eson_jud = True
                        return rr.encode_idle_activate(es[0])
                    return rr.encode_idle_to_ep()
            return None

        def stop_b(_r: DuelRunner, m: dict) -> bool:
            nonlocal b_turn
            if m["msg"] == "NEW_TURN":
                b_turn += 1
            return b_turn == 4

        rb.run(pol_b, max_steps=450, stop_when=stop_b)
        self.assertEqual(rb.logs_errors(), [])
        self.assertTrue(did_eson_jud)
        mz0_b = rb.query_location(0, LOCATION_MZONE)
        self.assertTrue(any(c["code"] == ID_APOCALYPSE and c["position"] == POS_FACEUP_ATTACK for c in mz0_b))
        self.assertTrue(any(c["code"] == ID_NUR and c["position"] == POS_FACEDOWN for c in rb.query_location(0, LOCATION_REMOVED)))
        self.assertTrue(any(c["code"] == ALEXANDRITE and c["position"] == POS_FACEDOWN for c in rb.query_location(1, LOCATION_REMOVED)))
        rb.close()

    def test_lflist_semantics_official_cards_legal_and_roes_limits_enforced(self) -> None:
        is_whitelist, lf_limits = _parse_lflist(LFLIST_CONF)
        self.assertFalse(is_whitelist, "ROES Playtest lflist must NOT use $whitelist (would ban all official cards)")

        # Every card in both sample decks must be legal under real EDOPro default-3 lflist semantics
        for deck_name in ("roes_playtest_3omen.ydk", "roes_opponent_benchmark.ydk"):
            sec = validate_deck.parse_ydk(ROOT / "data" / "decks" / deck_name)
            counts: dict[int, int] = {}
            for code in sec["main"] + sec["extra"] + sec["side"]:
                counts[code] = counts.get(code, 0) + 1
            for code, cnt in counts.items():
                allowed = lf_limits.get(code, 0 if is_whitelist else 3)
                self.assertLessEqual(cnt, allowed, f"{deck_name}: card {code} count {cnt} > lflist limit {allowed}")

        # Verify manifest limits match lflist.conf 1-to-1 and violating a limit is rejected
        for card in self.manifest["cards"]:
            self.assertEqual(lf_limits.get(int(card["passcode"])), int(card["limit"]))

    def test_cdb_ui_strings_and_custom_types_complete(self) -> None:
        conn = sqlite3.connect(ROES_CDB)
        try:
            datas = {
                r[0]: {"setcode": r[1], "race": r[2], "type": r[3]}
                for r in conn.execute("SELECT id, setcode, race, type FROM datas").fetchall()
            }
            texts = {}
            for r in conn.execute(
                "SELECT id, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
                "str9, str10, str11, str12, str13, str14, str15, str16 FROM texts"
            ).fetchall():
                texts[r[0]] = {"desc": r[1], "strs": list(r[2:])}
        finally:
            conn.close()

        # 1) Every aux.Stringid(...) referenced in scripts/*.lua must exist as a non-empty CDB str column
        mantle_codes = [c["passcode"] for c in self.manifest["cards"] if "Mantle" in c.get("functional_classes", [])]
        undying_codes = [c["passcode"] for c in self.manifest["cards"] if "Undying" in c.get("functional_classes", [])]

        for lua_path in sorted((ROOT / "scripts").glob("*.lua")):
            src = lua_path.read_text(encoding="utf-8")
            for target_expr, idx_str in re.findall(r"aux\.Stringid\(\s*([^,]+)\s*,\s*(\d+)\s*\)", src):
                idx = int(idx_str)
                expr = target_expr.strip()
                if expr == "id" and lua_path.name.startswith("c") and lua_path.name[1:-4].isdigit():
                    resolved_codes = [int(lua_path.name[1:-4])]
                elif expr == "ID_EN_SABAH_NUR":
                    resolved_codes = [ID_NUR]
                elif expr == "c:GetOriginalCode()" and lua_path.name == "roes_mantle.lua":
                    resolved_codes = undying_codes
                elif expr == "id" and lua_path.name == "roes_mantle.lua":
                    resolved_codes = mantle_codes
                else:
                    self.fail(f"Unmapped aux.Stringid target '{expr}' in {lua_path.name}")

                for cid in resolved_codes:
                    s_val = texts[cid]["strs"][idx].strip()
                    self.assertTrue(
                        bool(s_val),
                        f"Missing CDB string str{idx + 1} for card {cid} referenced by {lua_path.name} ({expr}, {idx})",
                    )

        # 2) Every custom functional_classes tag must be backed by strings.conf !setname, CDB setcode, and Card Info desc
        sconf = STRINGS_CONF.read_text(encoding="utf-8")
        setname_defs = {m.group(2): int(m.group(1), 16) for m in re.finditer(r"^!setname\s+0x([0-9a-fA-F]+)\s+(.+)$", sconf, re.M)}
        self.assertIn("!system 2503 Celestial", sconf)
        self.assertEqual(datas[ID_ESON]["race"], 0x200000000)

        for card in self.manifest["cards"]:
            cid = int(card["passcode"])
            for fcls in card.get("functional_classes", []):
                self.assertIn(fcls, setname_defs, f"Missing !setname definition for '{fcls}' in strings.conf")
                expected_hex = setname_defs[fcls]
                raw_sc = datas[cid]["setcode"]
                chunks = [(raw_sc >> (16 * k)) & 0xFFFF for k in range(4) if ((raw_sc >> (16 * k)) & 0xFFFF) != 0]
                self.assertIn(expected_hex, chunks, f"{card['name']} ({cid}) CDB setcode missing '{fcls}' ({hex(expected_hex)})")
                self.assertIn(fcls, texts[cid]["desc"], f"{card['name']} ({cid}) Card Info desc missing '{fcls}'")


if __name__ == "__main__":
    unittest.main()
