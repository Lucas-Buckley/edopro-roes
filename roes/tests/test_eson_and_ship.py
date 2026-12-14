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

ROOT = Path(__file__).resolve().parent.parent
ROES_CDB = ROOT / "build" / "roes.cdb"
CARDS_CDB = ROOT / "vendor" / "BabelCDB" / "cards.cdb"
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
ID_FAMINE = 990400007
ID_DEATH = 990400009

DARK_MAGICIAN = 46986414  # ATK 2500
ALEXANDRITE = 43096270    # ATK 2000
BLUE_EYES = 89631139      # ATK 3000
SUMMONED_SKULL = 70781052 # ATK 2500
WICKED_AVATAR = 21208154  # ATK ? (-2 in DB -> 0 original ATK)
SOLEMN_JUDGMENT = 41420027
HEAVY_STORM = 19613556
DARK_HOLE = 53129443
MONSTER_REBORN = 83764718
MST = 5318639

STUB = "Duel.LoadScript('roes_lib.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"


class TestEsonAndShip(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        # Keep Apocalypse real unless overridden; stub only helper cards specified in `stubs`.
        stubs = {
            f"c{ID_NUR}.lua": STUB,
            f"c{ID_WAR}.lua": STUB,
            f"c{ID_FAMINE}.lua": STUB,
            f"c{ID_DEATH}.lua": STUB,
            f"c{ID_OMEN}.lua": STUB,
        }
        if inline_scripts:
            stubs.update(inline_scripts)
        return DuelConfig(
            seed=(801, 802, 803, 804),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=stubs,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_eson_transcendent_pendulum_battle_and_banish_redirect(self) -> None:
        # 1) Pendulum placement -> Extra Deck face-up + optional SHIP search; blocked when another Eson is face-up in opp Extra.
        # 2) Battle protection while either player controls Apocalypse (2500 vs 2500 survive; 3000 kills 2500).
        # 3) External face-down banish (custom non-Eson Seal Spell) on face-up Apocalypse / SHIP redirects to face-up banishment!
        # Use a 3000-ATK monster Ignition (BLUE_EYES > 2800 ATK) so it CAN affect Apocalypse,
        # proving Eson redirects external face-down banishment of both Apocalypse and SHIP to face-up!
        ext_seal_mon = f"""
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_ONFIELD,nil,{ID_APOCALYPSE},{ID_SHIP})
        if #g>0 then ROES.Seal(g,REASON_EFFECT,e,tp) end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{BLUE_EYES}.lua": ext_seal_mon},
            p0_deck=[ID_SHIP, ALEXANDRITE, ALEXANDRITE, ALEXANDRITE],
            p1_deck=[ALEXANDRITE] * 5,
            p0_hand=[ID_ESON],
            p1_hand=[],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(SUMMONED_SKULL, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_ESON, 1, LOCATION_HAND, 0, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        did_pend_act = False
        did_pend_eff = False
        p1_pend_eff_offered = None
        did_p1_seal = False
        did_b1 = False
        did_b2 = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_pend_act, did_pend_eff, p1_pend_eff_offered, did_p1_seal, did_b1, did_b2
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if not did_pend_act:
                        did_pend_act = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                    if not did_pend_eff:
                        did_pend_eff = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                    return rr.encode_idle_to_ep()
                if msg["player"] == 1 and turn == 2:
                    if p1_pend_eff_offered is None:
                        # P1 puts P1's Eson into PZone if allowed, or checks if P1 can activate Pendulum Effect
                        p1_act = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON]
                        if p1_act and not any(c["code"] == ID_ESON for c in r.query_location(1, LOCATION_SZONE)):
                            return rr.encode_idle_activate(p1_act[0])
                        # Now Eson in P1's PZone: must NOT offer Pendulum Effect in SZONE since P0 Extra Deck already has face-up Eson!
                        p1_pend_eff_offered = any(
                            a["code"] == ID_ESON and a["location"] == LOCATION_SZONE for a in msg["activatable"]
                        )
                    return rr.encode_idle_to_bp()
                if msg["player"] == 1 and turn == 4:
                    if not did_p1_seal:
                        did_p1_seal = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BLUE_EYES))
                    return rr.encode_idle_to_ep()
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 1 and turn == 2:
                    if not did_b1:
                        did_b1 = True
                        idx = next(i for i, a in enumerate(msg["attackable"]) if a["code"] == SUMMONED_SKULL)
                        return rr.encode_battle_attack(idx)
                    if not did_b2:
                        did_b2 = True
                        idx = next(i for i, a in enumerate(msg["attackable"]) if a["code"] == BLUE_EYES)
                        return rr.encode_battle_attack(idx)
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                dm_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == DARK_MAGICIAN), 0)
                return rr.encode_select_cards([dm_idx])
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(True)
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 5

        r.run(pol, max_steps=200, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertIn(ID_SHIP, [c["code"] for c in r.query_location(0, LOCATION_HAND)])
        self.assertTrue(any(c["code"] == ID_ESON and c["position"] == POS_FACEUP for c in r.query_location(0, LOCATION_EXTRA)))
        self.assertFalse(p1_pend_eff_offered, "2nd Eson Pendulum Effect must be blocked while face-up Eson exists in either Extra")
        # In Turn 2 Battle: Summoned Skull (2500) vs Dark Magician (2500) BOTH survive (2500 <= 2500),
        # then Blue-Eyes (3000) destroys Dark Magician (2500 < 3000)!
        self.assertTrue(any(c["code"] == SUMMONED_SKULL for c in r.query_location(1, LOCATION_MZONE)),
                        "2500 vs 2500 battle under Eson+Apocalypse must NOT destroy either monster")
        self.assertFalse(any(c["code"] == DARK_MAGICIAN for c in r.query_location(0, LOCATION_MZONE)),
                         "3000 ATK attacking 2500 ATK must still destroy lower-ATK monster")
        # In Turn 4, external Seal banished P0's Apocalypse and SHIP -> Eson redirected BOTH to FACE-UP banishment!
        rem0 = r.query_location(0, LOCATION_REMOVED)
        ap_rem = [c for c in rem0 if c["code"] == ID_APOCALYPSE]
        sh_rem = [c for c in rem0 if c["code"] == ID_SHIP]
        self.assertEqual(len(ap_rem), 1)
        self.assertEqual(ap_rem[0]["position"], POS_FACEUP, "Eson must redirect external face-down banish of Apocalypse to face-up")
        self.assertEqual(len(sh_rem), 1)
        self.assertEqual(sh_rem[0]["position"], POS_FACEUP, "Eson must redirect external face-down banish of SHIP to face-up")
        r.close()

    def test_eson_judgment_both_sides_apoc_restriction_and_shared_budget(self) -> None:
        # P1 holds face-up Eson in P1's Extra Deck (from earlier Turn), P1 has SHIP + Apocalypse on P1 field + Alexandrite;
        # Turn 3 (P0's turn!): P0 activates P1's Extra Deck Eson's Judgment (`EFFECT_FLAG_BOTH_SIDE`), sealing P0's Alexandrite ->
        # P1 (controlling Apocalypse) MUST seal from {Apocalypse, Mantle-equipped monster, Mantle in hand/GY}, CANNOT choose non-Mantle monster!
        # Also verify Eson CAN seal face-up Apocalypse FACE-DOWN (bypassing Eson's own redirect!),
        # AND P0 activating Eson Judgment blocks P0's own SHIP Evolution on the same turn!
        place_eson_p1 = f"""
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_DECK,0,nil,{ID_ESON})
        ROES.PlaceTranscendentExtra(g,REASON_EFFECT)
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{ID_OMEN}.lua": place_eson_p1},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_hand=[ID_OMEN],
            extra_placements=[
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_WAR, 1, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        did_place_eson = False
        did_p0_eson = False
        p1_seal_choices: list[tuple[int, int]] = []
        ship_after_eson_offered = None

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_place_eson, did_p0_eson, ship_after_eson_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and turn == 2 and not did_place_eson:
                    did_place_eson = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if msg["player"] == 0 and turn == 3:
                    if not did_p0_eson:
                        es = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON]
                        if es:
                            did_p0_eson = True
                            return rr.encode_idle_activate(es[0])
                    elif ship_after_eson_offered is None:
                        # SHIP Evolution options (destroy/seal) must NOT be offered after P0 used Eson judgment this turn!
                        # Note SHIP's soft OPT search (`desc 1`?) might still be offered unless checked; ensure SHIP has only 0 or 1 non-intervention activation (Apoc deck search fails since Deck has no Apoc!).
                        ship_after_eson_offered = any(a["code"] == ID_SHIP for a in msg["activatable"])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                if msg["player"] == 0:
                    al_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ALEXANDRITE), 0)
                    return rr.encode_select_cards([al_idx])
                else:
                    p1_seal_choices[:] = [(c["code"], c["loc"]["location"]) for c in msg["cards"]]
                    # Pick Apocalypse to prove Eson's own judgment seals Apocalypse FACE-DOWN despite Eson redirect!
                    ap_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_APOCALYPSE)
                    return rr.encode_select_cards([ap_idx])
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 4

        r.run(pol, max_steps=160, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(did_p0_eson, "Turn player P0 must be able to activate Eson's judgment even from P1's Extra Deck")
        self.assertFalse(ship_after_eson_offered, "Shared intervention limit must block SHIP evolution after Eson judgment")
        # P1 had Apocalypse, Dark Magician (no Mantle), and War in GY: P1 MUST choose from {Apocalypse, War in GY}, NOT Dark Magician!
        self.assertNotIn((DARK_MAGICIAN, LOCATION_MZONE), p1_seal_choices)
        self.assertEqual(sorted(p1_seal_choices), sorted([(ID_APOCALYPSE, LOCATION_MZONE), (ID_WAR, LOCATION_GRAVE)]))
        # P1's Apocalypse was Sealed FACE-DOWN!
        ap1_rem = [c for c in r.query_location(1, LOCATION_REMOVED) if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(ap1_rem), 1)
        self.assertEqual(ap1_rem[0]["position"], POS_FACEDOWN, "Eson's own judgment must seal Apocalypse FACE-DOWN")
        r.close()

    def test_ship_activation_cost_search_evolution_and_destroy_replace(self) -> None:
        # Subcase A: SHIP 1st activation must Seal a face-up non-Nur monster (CANNOT Seal Nur; CANNOT Seal Apocalypse if face-up Eson in Extra);
        # even if Solemn Judgment negates SHIP #1 activation, SHIP #2 requires NO Seal cost!
        # On activation: optional add Eson from GY to Extra face-up; soft OPT Deck search for Apocalypse;
        # Evolution: Seal mode summons higher original ATK from GY/face-up banishment (never face-down), blocks Eson & Destroy afterward!
        cfg_a = self._cfg(
            p0_deck=[ID_APOCALYPSE, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_SHIP, ID_SHIP, BLUE_EYES],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(ID_ESON, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BLUE_EYES, 0, LOCATION_REMOVED, 0, POS_FACEUP),
                Placement(DARK_MAGICIAN, 0, LOCATION_REMOVED, 1, POS_FACEDOWN),
                Placement(SOLEMN_JUDGMENT, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        ra = DuelRunner(cfg_a)
        ship_cost_choices: list[int] = []
        ship_acts = 0
        solemn_used = False
        did_ship_search = False
        did_ship_seal_evo = False
        eson_after_evo = None

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal ship_acts, solemn_used, did_ship_search, did_ship_seal_evo, eson_after_evo
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if ship_acts < 2:
                    sh = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP]
                    if sh:
                        ship_acts += 1
                        return rr.encode_idle_activate(sh[0])
                # After SHIP #2 resolves (searching Apoc? Actually Apoc is on field? No, Summon Apoc from hand OR test Evo when we place Apoc in Subcase B! Wait: place Apoc on field? Or test Search here!)
                if not did_ship_search:
                    sh = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP]
                    if sh:
                        did_ship_search = True
                        return rr.encode_idle_activate(sh[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if not ship_cost_choices:
                    ship_cost_choices[:] = codes
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_CHAIN" and ship_acts == 1 and not solemn_used:
                sol = [i for i, c in enumerate(msg["chains"]) if c["code"] == SOLEMN_JUDGMENT]
                if sol:
                    solemn_used = True
                    return rr.encode_select_chain(sol[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(True)
            return None

        ra.run(pol_a, max_steps=100, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(ra.logs_errors(), [])
        self.assertTrue(solemn_used)
        self.assertEqual(ship_acts, 2, "Second SHIP must activate without paying Seal cost again")
        self.assertNotIn(ID_NUR, ship_cost_choices, "SHIP Seal cost CANNOT choose En Sabah Nur")
        self.assertEqual(sorted(ship_cost_choices), sorted([ALEXANDRITE, DARK_MAGICIAN]))
        self.assertTrue(any(c["code"] == ID_ESON and c["position"] == POS_FACEUP for c in ra.query_location(0, LOCATION_EXTRA)))
        self.assertIn(ID_APOCALYPSE, [c["code"] for c in ra.query_location(0, LOCATION_HAND)])
        # P0 now has 1 face-down sealed monster (ALEXANDRITE, Sealed in cost), and 1 leftover face-up monster (DARK_MAGICIAN)!
        self.assertEqual(len([c for c in ra.query_location(0, LOCATION_REMOVED) if c["position"] == POS_FACEDOWN]), 2)
        ra.close()

        # Subcase B: SHIP Evolution modes (Destroy & Seal) + DESTROY_REPLACE simultaneous wipe with SHIP + immune exclusion
        # Scenario B1: Control Apocalypse + SHIP + War (on Alexandrite) + Famine (on Summoned Skull).
        # Use Real Mantles (stubbed simply with ROES.RegisterMantle from roes_mantle.lua!)
        mantle_lua = "Duel.LoadScript('roes_mantle.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) ROES.RegisterMantle(c) end\n"
        # First test SHIP Evolution Seal mode on P0 Turn 1 -> Seals WICKED_AVATAR (0 original ATK), summons BLUE_EYES (3000 > 0) from face-up banishment!
        # Also test Heavy Storm on Turn 2 (P1) destroying SHIP + War + Famine: SHIP saves 1 Mantle (Famine), lets War die (destroying Alexandrite via tether), and SHIP is destroyed!
        cfg_b = self._cfg(
            inline_scripts={f"c{ID_WAR}.lua": mantle_lua, f"c{ID_FAMINE}.lua": mantle_lua},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_FAMINE],
            p1_hand=[HEAVY_STORM],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(WICKED_AVATAR, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(SUMMONED_SKULL, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BLUE_EYES, 0, LOCATION_REMOVED, 0, POS_FACEUP),
                Placement(ID_ESON, 0, LOCATION_DECK, 0, POS_FACEUP),
            ],
        )
        # Put Blue-Eyes in GY or Removed face-up (already in REMOVED face-up!) + place Eson via SHIP? No, SHIP already on field -> put Eson face-up via an extra slot? No, SHIP Evolution test directly!
        rb = DuelRunner(cfg_b)
        b_step = 0
        did_seal_evo = False
        did_heavy = False

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b_step, did_seal_evo, did_heavy
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0:
                    if b_step == 0:
                        b_step = 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                    if b_step == 1:
                        b_step = 2
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                    if not did_seal_evo:
                        did_seal_evo = True
                        b_step = 3
                        sh_evo = next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP)
                        return rr.encode_idle_activate(sh_evo)
                if msg["player"] == 1 and not did_heavy:
                    did_heavy = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == HEAVY_STORM))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_OPTION":
                # Choose Seal mode (option 1: Destroy=0, Seal=1)
                return rr.encode_option(1)
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if b_step == 1 and ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                if b_step == 2 and SUMMONED_SKULL in codes:
                    return rr.encode_select_cards([codes.index(SUMMONED_SKULL)])
                if b_step == 3 and WICKED_AVATAR in codes:
                    return rr.encode_select_cards([codes.index(WICKED_AVATAR)])
                if ID_WAR in codes:
                    # Heavy Storm SHIP destroy replace: choose ID_WAR as the ONE card that stays subject to destruction (saving ID_FAMINE)!
                    return rr.encode_select_cards([codes.index(ID_WAR)])
                return rr.encode_select_cards([0])
            return None

        rb.run(pol_b, max_steps=160, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and did_heavy)
        self.assertEqual(rb.logs_errors(), [])
        self.assertTrue(did_seal_evo)
        self.assertTrue(did_heavy)
        # SHIP Evolution sealed WICKED_AVATAR (0 original ATK) and Special Summoned BLUE_EYES (3000) from face-up banishment!
        self.assertTrue(any(c["code"] == BLUE_EYES for c in rb.query_location(0, LOCATION_MZONE)))
        self.assertTrue(any(c["code"] == WICKED_AVATAR and c["position"] == POS_FACEDOWN for c in rb.query_location(0, LOCATION_REMOVED)))
        # Heavy Storm destroyed SHIP and ID_WAR (which via tether destroyed ALEXANDRITE), while ID_FAMINE & SUMMONED_SKULL SURVIVED!
        self.assertFalse(any(c["code"] == ID_SHIP for c in rb.query_location(0, LOCATION_SZONE)), "SHIP itself must not be protected from Heavy Storm")
        self.assertFalse(any(c["code"] == ALEXANDRITE for c in rb.query_location(0, LOCATION_MZONE)), "Unprotected War's tether must destroy Alexandrite")
        self.assertTrue(any(c["code"] == ID_FAMINE for c in rb.query_location(0, LOCATION_SZONE)), "SHIP must save the other Mantle (Famine)")
        self.assertTrue(any(c["code"] == SUMMONED_SKULL for c in rb.query_location(0, LOCATION_MZONE)), "Saved Mantle's bearer (Summoned Skull) must survive")
        rb.close()

        # Subcase C: SHIP Destroy mode (2000 ATK -> Summons 3000 ATK from hand, blocks Eson afterward)
        # AND Immune bearer exclusion (1 immune bearer + 1 normal Mantle under wipe -> only 1 qualifies -> NO SHIP replace!)
        immune_spell_holder = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,43096270)
        for tc in aux.Next(g) do
            local ei=Effect.CreateEffect(e:GetHandler())
            ei:SetType(EFFECT_TYPE_SINGLE)
            ei:SetCode(EFFECT_IMMUNE_EFFECT)
            ei:SetValue(function(e2,te) return te:GetHandler():IsCode(990400004) end)
            ei:SetReset(RESET_EVENT|RESETS_STANDARD)
            tc:RegisterEffect(ei)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        # Destroy Dark Magician (2500) via SHIP -> Summon BLUE_EYES (3000) from hand;
        # then Dark Hole hits immune Alexandrite + normal Summoned Skull -> only 1 qualifies (< 2) -> NO SHIP protection!
        cfg_c2 = self._cfg(
            inline_scripts={
                f"c{ID_WAR}.lua": mantle_lua,
                f"c{ID_FAMINE}.lua": mantle_lua,
                f"c{ID_OMEN}.lua": immune_spell_holder,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_FAMINE, ID_OMEN, BLUE_EYES],
            p1_hand=[DARK_HOLE],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),  # 2500 -> Destroy via SHIP -> Summon BLUE_EYES (3000)!
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(SUMMONED_SKULL, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        rc = DuelRunner(cfg_c2)
        c_step = 0
        did_destroy_evo = False
        did_hole = False

        def pol_c(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal c_step, did_destroy_evo, did_hole
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0:
                    if c_step == 0:
                        c_step = 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                    if c_step == 1:
                        c_step = 2
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                    if c_step == 2:
                        c_step = 3
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if not did_destroy_evo:
                        did_destroy_evo = True
                        sh_evo = next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP)
                        return rr.encode_idle_activate(sh_evo)
                if msg["player"] == 1 and not did_hole:
                    did_hole = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == DARK_HOLE))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_OPTION":
                return rr.encode_option(0)  # Destroy mode
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if c_step == 1 and ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                if c_step == 2 and SUMMONED_SKULL in codes:
                    return rr.encode_select_cards([codes.index(SUMMONED_SKULL)])
                if DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                return rr.encode_select_cards([0])
            return None

        rc.run(pol_c, max_steps=160, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and did_hole)
        self.assertEqual(rc.logs_errors(), [])
        self.assertTrue(did_destroy_evo)
        self.assertIn(DARK_MAGICIAN, [c["code"] for c in rc.query_location(0, LOCATION_GRAVE)])
        # Dark Hole tried to destroy BOTH Alexandrite (immune to SHIP!) and Summoned Skull (qualifies);
        # since only 1 monster qualified for SHIP (< 2), SHIP CANNOT protect Summoned Skull -> BOTH bearers died!
        self.assertFalse(any(c["code"] == ALEXANDRITE for c in rc.query_location(0, LOCATION_MZONE)))
        self.assertFalse(any(c["code"] == SUMMONED_SKULL for c in rc.query_location(0, LOCATION_MZONE)),
                         "With immune bearer excluded, only 1 bearer qualifies so SHIP must NOT prevent destruction")
        rc.close()


if __name__ == "__main__":
    unittest.main()
