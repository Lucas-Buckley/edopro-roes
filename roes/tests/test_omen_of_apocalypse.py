import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_DECK,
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

DARK_MAGICIAN = 46986414
ALEXANDRITE = 43096270
SOLEMN_JUDGMENT = 41420027
DD_CROW = 24508238

APOC_STUB = "Duel.LoadScript('roes_lib.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"
SHIP_STUB = APOC_STUB
NUR_STUB = APOC_STUB


class TestOmenOfApocalypse(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        base_stubs = {
            f"c{ID_APOCALYPSE}.lua": APOC_STUB,
            f"c{ID_SHIP}.lua": SHIP_STUB,
            f"c{ID_NUR}.lua": NUR_STUB,
        }
        if inline_scripts:
            base_stubs.update(inline_scripts)
        return DuelConfig(
            seed=(601, 602, 603, 604),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=base_stubs,
            starting_draw=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_effect1_search_and_solemn_consumes_hard_use_opt(self) -> None:
        cfg = self._cfg(
            draw_per_turn=0,
            p0_deck=[DARK_MAGICIAN, ID_NUR, ID_SHIP, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_OMEN],
            extra_placements=[Placement(SOLEMN_JUDGMENT, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE)],
        )
        r = DuelRunner(cfg)
        act1 = False
        solemn = False
        second_omen_offered = None

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal act1, solemn, second_omen_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if not act1:
                    act1 = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                second_omen_offered = any(a["code"] == ID_OMEN for a in msg["activatable"])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and act1 and not solemn:
                sol = [i for i, c in enumerate(msg["chains"]) if c["code"] == SOLEMN_JUDGMENT]
                if sol:
                    solemn = True
                    return rr.encode_select_chain(sol[0])
                return rr.encode_pass_chain()
            return None

        r.run(pol, max_steps=60, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(solemn)
        self.assertFalse(second_omen_offered, "Hard USE OPT must still be consumed after activation negation by Solemn Judgment")
        r.close()

    def test_effect2_opponent_ep_deck_top_facedown_filter_and_single_draw(self) -> None:
        # Scenario A: Activate Omen #1 Effect 1 on Turn 1 searching SHIP; on Turn 1 EP Omen #1 in GY CANNOT activate.
        # On Turn 2 opponent EP, Omen #1 activates Effect 2 placing En Sabah Nur from Deck on top of Deck;
        # Omen #2 in GY CANNOT also activate Effect 2 that turn; hand size doesn't change in EP,
        # and Turn 3 Draw Phase draws En Sabah Nur! Also verify face-down banished SHIP is NOT selectable.
        cfg = self._cfg(
            draw_per_turn=1,
            p0_deck=[DARK_MAGICIAN, ALEXANDRITE, ID_NUR, ID_SHIP, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 6,
            p0_hand=[ID_OMEN],
            extra_placements=[
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_SHIP, 0, LOCATION_REMOVED, 0, POS_FACEDOWN),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        phase = 0
        own_ep_offered = False
        opp_ep_activated = False
        opp_ep_second_offered = None
        opp_ep_choices: list[tuple[int, int]] = []
        hand_after_opp_ep = None

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal own_ep_offered, opp_ep_activated, opp_ep_second_offered, hand_after_opp_ep
            if msg["msg"] == "SELECT_IDLECMD":
                if turn == 1 and msg["player"] == 0:
                    omen_hand = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN]
                    if omen_hand:
                        return rr.encode_idle_activate(omen_hand[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                if turn == 1:
                    ship_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_SHIP)
                    return rr.encode_select_cards([ship_idx])
                opp_ep_choices[:] = [(c["code"], c["loc"]["location"]) for c in msg["cards"]]
                nur_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_NUR)
                return rr.encode_select_cards([nur_idx])
            if msg["msg"] == "SELECT_CHAIN":
                omen_gy = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                if turn == 1 and phase == 512 and omen_gy:
                    own_ep_offered = True
                if turn == 2 and phase == 512:
                    if not opp_ep_activated and omen_gy:
                        opp_ep_activated = True
                        return rr.encode_select_chain(omen_gy[0])
                    if opp_ep_activated and opp_ep_second_offered is None:
                        opp_ep_second_offered = bool(omen_gy)
                        hand_after_opp_ep = len(r.query_location(0, LOCATION_HAND))
                return rr.encode_pass_chain()
            return None

        def stop_t3_m1(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 3 and phase == 4

        r.run(pol, max_steps=160, stop_when=stop_t3_m1)
        self.assertEqual(r.logs_errors(), [])
        self.assertFalse(own_ep_offered, "Effect 2 must NOT be activatable during your own End Phase")
        self.assertTrue(opp_ep_activated, "Effect 2 must be activatable during opponent's End Phase")
        self.assertFalse(opp_ep_second_offered, "Second Omen in GY must be blocked by Effect 2 HOPT")
        # Face-down banished ID_SHIP must NOT be offered among selectable cards
        self.assertNotIn((ID_SHIP, LOCATION_REMOVED), opp_ep_choices)
        self.assertEqual(opp_ep_choices, [(ID_NUR, LOCATION_DECK)])
        # Placing on top of Deck in EP does NOT draw extra card; next Turn 3 Draw Phase draws ID_NUR
        p0_hand_t3 = [c["code"] for c in r.query_location(0, LOCATION_HAND)]
        self.assertEqual(hand_after_opp_ep, 1)  # only the searched ID_SHIP from Turn 1
        self.assertIn(ID_NUR, p0_hand_t3, "Turn 3 Draw Phase must draw the En Sabah Nur placed on top of Deck")
        r.close()

        # Scenario B: Face-up Apocalypse blocks Effect 2 in opponent EP; D.D. Crow removing Omen blocks Effect 2
        cfg_block = self._cfg(
            draw_per_turn=0,
            p0_deck=[ID_NUR, DARK_MAGICIAN, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            extra_placements=[
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        rb = DuelRunner(cfg_block)
        offered_with_apoc = False
        tb = 0
        pb = 0

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal offered_with_apoc
            if msg["msg"] == "SELECT_IDLECMD":
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                if tb == 2 and pb == 512 and any(c["code"] == ID_OMEN for c in msg["chains"]):
                    offered_with_apoc = True
                return rr.encode_pass_chain()
            return None

        def stop_b(_r: DuelRunner, m: dict) -> bool:
            nonlocal tb, pb
            if m["msg"] == "NEW_TURN":
                tb += 1
            elif m["msg"] == "NEW_PHASE":
                pb = m["phase"]
            return tb == 3

        rb.run(pol_b, max_steps=100, stop_when=stop_b)
        self.assertEqual(rb.logs_errors(), [])
        self.assertFalse(offered_with_apoc, "Controlling face-up Apocalypse must prevent Effect 2 activation")
        rb.close()

        # Scenario C: Preemptive D.D. Crow banishing Omen before opponent EP blocks Effect 2
        cfg_crow = self._cfg(
            draw_per_turn=0,
            p0_deck=[ID_NUR, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p1_hand=[DD_CROW],
            extra_placements=[Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP)],
        )
        rc = DuelRunner(cfg_crow)
        tc_turn = 0
        tc_phase = 0
        crow_used = False
        omen_after_crow = False

        def pol_c(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal crow_used, omen_after_crow
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not crow_used:
                    crow = [i for i, a in enumerate(msg["activatable"]) if a["code"] == DD_CROW]
                    if crow:
                        crow_used = True
                        return rr.encode_idle_activate(crow[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_CHAIN":
                if tc_turn == 2 and tc_phase == 512 and any(c["code"] == ID_OMEN for c in msg["chains"]):
                    omen_after_crow = True
                return rr.encode_pass_chain()
            return None

        def stop_c(_r: DuelRunner, m: dict) -> bool:
            nonlocal tc_turn, tc_phase
            if m["msg"] == "NEW_TURN":
                tc_turn += 1
            elif m["msg"] == "NEW_PHASE":
                tc_phase = m["phase"]
            return tc_turn == 3

        rc.run(pol_c, max_steps=100, stop_when=stop_c)
        self.assertEqual(rc.logs_errors(), [])
        self.assertTrue(crow_used)
        self.assertFalse(omen_after_crow, "Preemptive GY removal of Omen must prevent Effect 2 activation")
        rc.close()

    def test_pre_vs_post_first_summon_apocalypse_recovery_and_per_player_history(self) -> None:
        # Scenario A: Pre-first-Summon P0 has Apocalypse in GY, P1 has D.D. Crow in hand to banish it face-up before EP;
        # P0 Effect 2 can STILL recover face-up banished Apocalypse on top of Deck!
        cfg_pre = self._cfg(
            draw_per_turn=1,
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p1_hand=[DD_CROW],
            extra_placements=[
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r1 = DuelRunner(cfg_pre)
        t1 = 0
        p1 = 0
        did_crow = False
        did_omen = False
        offered_codes: list[int] = []

        def pol1(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_crow, did_omen
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_crow:
                    crow = [i for i, a in enumerate(msg["activatable"]) if a["code"] == DD_CROW]
                    if crow:
                        did_crow = True
                        return rr.encode_idle_activate(crow[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                if msg["player"] == 1:
                    ap_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_APOCALYPSE)
                    return rr.encode_select_cards([ap_idx])
                offered_codes[:] = [c["code"] for c in msg["cards"]]
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_CHAIN":
                omen = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                if t1 == 2 and p1 == 512 and omen and not did_omen:
                    did_omen = True
                    return rr.encode_select_chain(omen[0])
                return rr.encode_pass_chain()
            return None

        def stop1(_r: DuelRunner, m: dict) -> bool:
            nonlocal t1, p1
            if m["msg"] == "NEW_TURN":
                t1 += 1
            elif m["msg"] == "NEW_PHASE":
                p1 = m["phase"]
            return t1 == 3 and p1 == 4

        r1.run(pol1, max_steps=140, stop_when=stop1)
        self.assertEqual(r1.logs_errors(), [])
        self.assertTrue(did_crow)
        self.assertTrue(did_omen)
        self.assertEqual(offered_codes, [ID_APOCALYPSE])
        self.assertIn(ID_APOCALYPSE, [c["code"] for c in r1.query_location(0, LOCATION_HAND)])
        r1.close()

        # Scenario B: After P0 records having Special Summoned Apocalypse, P0 CANNOT pick Apocalypse in GY
        # even after Apocalypse left the field, while SHIP remains selectable;
        # meanwhile P1 CAN still pick P1's own GY Apocalypse (per-player independence)!
        mark_p0_summoned = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        ROES.RecordApocalypseSummoned(0)
    end)
    c:RegisterEffect(e1)
end
"""
        cfg_post = self._cfg(
            inline_scripts={f"c{ID_WAR}.lua": mark_p0_summoned},
            draw_per_turn=0,
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_SHIP, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_OMEN, 1, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r2 = DuelRunner(cfg_post)
        t2 = 0
        p2 = 0
        did_mark = False
        p0_done = False
        p1_done = False
        p0_choices: list[int] = []
        p1_choices: list[int] = []

        def pol2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_mark, p0_done, p1_done
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and not did_mark:
                    did_mark = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                if msg["player"] == 0 and t2 == 2 and p2 == 512 and not p0_done:
                    omen = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                    if omen:
                        p0_done = True
                        return rr.encode_select_chain(omen[0])
                if msg["player"] == 1 and t2 == 3 and p2 == 512 and not p1_done:
                    omen = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                    if omen:
                        p1_done = True
                        return rr.encode_select_chain(omen[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                if msg["player"] == 0:
                    p0_choices[:] = [c["code"] for c in msg["cards"]]
                else:
                    p1_choices[:] = [c["code"] for c in msg["cards"]]
                return rr.encode_select_cards([0])
            return None

        def stop2(_r: DuelRunner, m: dict) -> bool:
            nonlocal t2, p2
            if m["msg"] == "NEW_TURN":
                t2 += 1
            elif m["msg"] == "NEW_PHASE":
                p2 = m["phase"]
            return t2 == 4

        r2.run(pol2, max_steps=160, stop_when=stop2)
        self.assertEqual(r2.logs_errors(), [])
        self.assertTrue(p0_done)
        self.assertTrue(p1_done)
        self.assertEqual(p0_choices, [ID_SHIP], "Once P0 Special Summoned Apocalypse, P0 can only recover SHIP/Nur, never Apocalypse")
        self.assertEqual(p1_choices, [ID_APOCALYPSE], "P1 must still have pre-first-Summon Apocalypse recovery")
        r2.close()


if __name__ == "__main__":
    unittest.main()
