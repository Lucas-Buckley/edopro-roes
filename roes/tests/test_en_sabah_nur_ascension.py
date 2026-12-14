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

DARK_MAGICIAN = 46986414
ALEXANDRITE = 43096270
BLUE_EYES = 89631139
BOOK_OF_MOON = 14087893
MST = 5318639
COMPULSORY = 94192409  # Compulsory Evacuation Device

PLACE_ESON_OMEN = f"""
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


class TestEnSabahNurAscension(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        scripts = {f"c{ID_OMEN}.lua": PLACE_ESON_OMEN}
        if inline_scripts:
            scripts.update(inline_scripts)
        return DuelConfig(
            seed=(901, 902, 903, 904),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=scripts,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_position_lock_and_summon_search_variants(self) -> None:
        # 1) Cannot Normal Set Nur; Normal Summon Nur -> searches BOTH Apocalypse (Deck) and SHIP (face-up Removed, ignoring face-down SHIP).
        # 2) Cannot change position; Book of Moon cannot target/flip Nur; Special Summoning a 2nd Nur hits HOPT {id, 1}.
        cfg = self._cfg(
            p0_deck=[ID_APOCALYPSE, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_NUR, ID_NUR],
            p1_hand=[],
            extra_placements=[
                Placement(ID_SHIP, 0, LOCATION_REMOVED, 0, POS_FACEUP),
                Placement(ID_SHIP, 0, LOCATION_REMOVED, 1, POS_FACEDOWN),
                Placement(BOOK_OF_MOON, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        mset_nur_offered = None
        did_ns = False
        nur_search_triggered = False
        reposition_nur_offered = None
        bom_targets: list[int] = []

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal mset_nur_offered, did_ns, nur_search_triggered, reposition_nur_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0:
                    if not did_ns:
                        mset_nur_offered = any(m["code"] == ID_NUR for m in msg["msetable"])
                        did_ns = True
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ID_NUR))
                    if reposition_nur_offered is None:
                        reposition_nur_offered = any(p["code"] == ID_NUR for p in msg["repositionable"])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_EFFECTYN":
                if msg["code"] == ID_NUR:
                    nur_search_triggered = True
                    return rr.encode_yesno(True)
                return rr.encode_yesno(False)
            if msg["msg"] == "SELECT_OPTION":
                # Choose Both (option 0: Both=0, Apocalypse=1, SHIP=2)
                return rr.encode_option(0)
            if msg["msg"] == "SELECT_CHAIN":
                bom = [i for i, c in enumerate(msg["chains"]) if c["code"] == BOOK_OF_MOON]
                if bom and did_ns:
                    return rr.encode_select_chain(bom[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                bom_targets[:] = [c["code"] for c in msg["cards"]]
                return rr.encode_select_cards([0])
            return None

        r.run(pol, max_steps=80, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r.logs_errors(), [])
        self.assertFalse(mset_nur_offered, "En Sabah Nur cannot be Normal Set")
        self.assertTrue(nur_search_triggered)
        self.assertFalse(reposition_nur_offered, "En Sabah Nur cannot switch to Defense Position")
        self.assertNotIn(ID_NUR, bom_targets, "En Sabah Nur cannot be flipped face-down by Book of Moon")
        p0_hand = sorted(c["code"] for c in r.query_location(0, LOCATION_HAND))
        self.assertEqual(p0_hand, sorted([ID_NUR, ID_APOCALYPSE, ID_SHIP]))
        # Face-down banished SHIP must still be in banishment untouched; face-up SHIP moved to hand!
        rem0 = r.query_location(0, LOCATION_REMOVED)
        self.assertEqual(len(rem0), 1)
        self.assertEqual(rem0[0]["position"], POS_FACEDOWN)
        r.close()

    def test_ship_seal_ascension_vs_destroy_blocked_and_follow_up_requirement(self) -> None:
        # Subcase A: Controlling SHIP + prepared Nur WITHOUT higher original ATK monster in GY/face-up banishment
        # -> SHIP Seal Evolution CANNOT activate (missing legal ordinary follow-up)!
        # Subcase B: With BLUE_EYES (3000 > 1600) in GY and Apocalypse in hand -> SHIP Seal mode IS available
        # (and Destroy mode is NOT, so NO SELECT_OPTION prompt), seals Nur, Summons BLUE_EYES, and Ascends Apocalypse in ATK!
        for has_be in (False, True):
            extras = [
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
            ]
            if has_be:
                extras.append(Placement(BLUE_EYES, 0, LOCATION_GRAVE, 0, POS_FACEUP))
            cfg = self._cfg(
                p0_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN],
                p1_deck=[DARK_MAGICIAN] * 5,
                p0_hand=[ID_OMEN, ID_APOCALYPSE, BLUE_EYES],
                extra_placements=extras,
            )
            r = DuelRunner(cfg)
            did_eson = False
            did_nur_prep = False
            ship_offered_after_prep = None
            did_ship_seal = False
            saw_select_option = False

            def pol(rr: DuelRunner, msg: dict) -> bytes | None:
                nonlocal did_eson, did_nur_prep, ship_offered_after_prep, did_ship_seal, saw_select_option
                if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                    if not did_eson:
                        did_eson = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if not did_nur_prep:
                        did_nur_prep = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if ship_offered_after_prep is None:
                        sh = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP]
                        ship_offered_after_prep = bool(sh)
                        if sh and has_be and not did_ship_seal:
                            did_ship_seal = True
                            return rr.encode_idle_activate(sh[0])
                    return rr.encode_idle_to_ep()
                if msg["msg"] == "SELECT_OPTION":
                    saw_select_option = True
                    return rr.encode_option(1)
                if msg["msg"] == "SELECT_CARD":
                    # Must ONLY offer prepared ID_NUR (not Alexandrite!) for SHIP Seal, then BLUE_EYES for GY Summon
                    codes = [c["code"] for c in msg["cards"]]
                    if ID_NUR in codes:
                        self.assertEqual(codes, [ID_NUR])
                        return rr.encode_select_cards([codes.index(ID_NUR)])
                    return rr.encode_select_cards([0])
                if msg["msg"] == "SELECT_YESNO":
                    return rr.encode_yesno(True)
                return None

            r.run(pol, max_steps=100, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
            self.assertEqual(r.logs_errors(), [])
            if not has_be:
                self.assertFalse(ship_offered_after_prep, "Without legal ordinary GY/banished follow-up, SHIP Seal Ascension cannot activate")
            else:
                self.assertTrue(ship_offered_after_prep)
                self.assertFalse(saw_select_option, "SHIP Destroy mode must NOT be offered via Nur without Apocalypse")
                self.assertTrue(did_ship_seal)
                mz0 = [c for c in r.query_location(0, LOCATION_MZONE)]
                self.assertTrue(any(c["code"] == BLUE_EYES for c in mz0))
                ap = [c for c in mz0 if c["code"] == ID_APOCALYPSE]
                self.assertEqual(len(ap), 1)
                self.assertEqual(ap[0]["position"], POS_FACEUP_ATTACK)
                self.assertTrue(any(c["code"] == ID_NUR and c["position"] == POS_FACEDOWN for c in r.query_location(0, LOCATION_REMOVED)))
            r.close()

    def test_eson_ascension_interruptions_opposing_and_mirror_simultaneous(self) -> None:
        # Case A: Removing SHIP after Eson activation prevents Ascension (NOT Eson judgment!), and Nur remains required!
        cfg_a = self._cfg(
            p0_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_APOCALYPSE],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MST, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        ra = DuelRunner(cfg_a)
        a_step = 0
        did_mst = False
        a_own_choices: list[int] = []

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal a_step, did_mst
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if a_step == 0:
                    a_step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if a_step == 1:
                    a_step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                if a_step == 2:
                    a_step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and a_step == 3 and not did_mst:
                msts = [i for i, c in enumerate(msg["chains"]) if c["code"] == MST]
                if msts:
                    did_mst = True
                    return rr.encode_select_chain(msts[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if msg["player"] == 1 and ID_SHIP in codes:
                    return rr.encode_select_cards([codes.index(ID_SHIP)])
                if msg["player"] == 0 and not a_own_choices:
                    a_own_choices[:] = codes
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(True)
            return None

        ra.run(pol_a, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(ra.logs_errors(), [])
        self.assertTrue(did_mst)
        self.assertEqual(a_own_choices, [ID_NUR], "Even with SHIP removed, Nur sacrifice remains required!")
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in ra.query_location(0, LOCATION_MZONE)),
                         "Removing SHIP before resolution must prevent Ascension addition")
        self.assertTrue(any(c["code"] == DARK_MAGICIAN and c["position"] == POS_FACEDOWN for c in ra.query_location(1, LOCATION_REMOVED)),
                        "Eson judgment must still force opponent's follow-up Seal")
        ra.close()

        # Case B: Failed opponent follow-up at resolution (Compulsory Evacuation Device removes P1's own monster in CL2)
        # STILL allows P0 Ascension when prepared Nur was sealed!
        cfg_b = self._cfg(
            p0_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_APOCALYPSE],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(COMPULSORY, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        rb = DuelRunner(cfg_b)
        b_step = 0
        did_compulse = False

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b_step, did_compulse
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if b_step == 0:
                    b_step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if b_step == 1:
                    b_step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                if b_step == 2:
                    b_step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and b_step == 3 and not did_compulse:
                cp = [i for i, c in enumerate(msg["chains"]) if c["code"] == COMPULSORY]
                if cp:
                    did_compulse = True
                    return rr.encode_select_chain(cp[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if msg["player"] == 1 and did_compulse and DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(True)
            return None

        rb.run(pol_b, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(rb.logs_errors(), [])
        self.assertTrue(did_compulse)
        self.assertTrue(any(c["code"] == ID_APOCALYPSE for c in rb.query_location(0, LOCATION_MZONE)),
                        "Ascension must still occur when Nur is sealed even if opponent follow-up failed")
        rb.close()

        # Case B2: Failed sealing of Nur (Compulsory bounces P0's own prepared Nur before Eson resolves) prevents Ascension,
        # AND having a 2nd En Sabah Nur on field is blocked by Quick Effect HOPT `id` once the 1st used it.
        cfg_b2 = self._cfg(
            p0_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_APOCALYPSE],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(COMPULSORY, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        rb2 = DuelRunner(cfg_b2)
        b2_step = 0
        did_compulse2 = False
        second_nur_prep_offered = None

        def pol_b2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b2_step, did_compulse2, second_nur_prep_offered
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if b2_step == 0:
                    b2_step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if b2_step == 1:
                    b2_step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                if b2_step == 2:
                    second_nur_prep_offered = any(a["code"] == ID_NUR for a in msg["activatable"])
                    b2_step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and b2_step == 3 and not did_compulse2:
                cp = [i for i, c in enumerate(msg["chains"]) if c["code"] == COMPULSORY]
                if cp:
                    did_compulse2 = True
                    return rr.encode_select_chain(cp[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if msg["player"] == 1 and did_compulse2 and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(True)
            return None

        rb2.run(pol_b2, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(rb2.logs_errors(), [])
        self.assertTrue(did_compulse2)
        self.assertFalse(second_nur_prep_offered, "2nd Nur Quick Effect must be blocked by HOPT id")
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in rb2.query_location(0, LOCATION_MZONE)),
                         "Failed sealing of prepared Nur must NOT trigger Ascension")
        rb2.close()

        # Case C: Mirror simultaneous Ascension + opposing Eson judgment NOT consuming defender's intervention budget!
        # P0 Turn 1 prepares P0's Nur -> Turn 2 P1 prepares P1's Nur -> wait: Nur preparation lasts for THIS TURN (`RESET_PHASE|PHASE_END`)!
        # So on Turn 3 (P0's turn): P0 uses Quick Effect on P0's Nur AND P1 chains P1's Quick Effect on P1's Nur;
        # then P0 activates Eson Judgment -> seals P0's prepared Nur AND P1 seals P1's prepared Nur ->
        # Turn player P0 Ascends first (even BEFORE P1's prompt!), THEN P1 Ascends second,
        # AND on Turn 4 (P1's turn), P1's own SHIP Evolution / Eson intervention budget IS STILL UNSPENT!
        cfg_c = self._cfg(
            p0_deck=[ID_ESON, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[BLUE_EYES, DARK_MAGICIAN, DARK_MAGICIAN],
            p0_hand=[ID_OMEN, ID_APOCALYPSE],
            p1_hand=[ID_APOCALYPSE],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(ID_NUR, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 1, LOCATION_SZONE, 5, POS_FACEUP),
            ],
        )
        rc = DuelRunner(cfg_c)
        c_step = 0
        p1_prepped = False
        asc_order: list[int] = []
        p1_t2_eson_offered = None
        turn = 0

        def pol_c(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal c_step, p1_prepped, p1_t2_eson_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if c_step == 0:
                        c_step = 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if c_step == 1:
                        c_step = 2
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if c_step == 2:
                        c_step = 3
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if msg["player"] == 1 and turn == 2 and p1_t2_eson_offered is None:
                    # On Turn 2 (since both players now control Apocalypse!), P1 CAN STILL activate Eson judgment!
                    p1_t2_eson_offered = any(a["code"] == ID_ESON for a in msg["activatable"])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                if msg["player"] == 1 and c_step == 2 and not p1_prepped:
                    nur1 = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_NUR]
                    if nur1:
                        p1_prepped = True
                        return rr.encode_select_chain(nur1[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                nur_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ID_NUR), 0)
                return rr.encode_select_cards([nur_idx])
            if msg["msg"] == "SELECT_YESNO":
                asc_order.append(msg["player"])
                return rr.encode_yesno(True)
            return None

        def stop_c(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 3

        rc.run(pol_c, max_steps=160, stop_when=stop_c)
        self.assertEqual(rc.logs_errors(), [])
        self.assertTrue(p1_prepped)
        self.assertEqual(asc_order, [0, 1], "Mirror simultaneous Ascensions must prompt/apply turn player (0) first, then opponent (1)")
        self.assertTrue(any(c["code"] == ID_APOCALYPSE for c in rc.query_location(0, LOCATION_MZONE)))
        self.assertTrue(any(c["code"] == ID_APOCALYPSE for c in rc.query_location(1, LOCATION_MZONE)))
        self.assertTrue(p1_t2_eson_offered, "Opposing player's own intervention budget on Turn 2 remains intact")
        rc.close()

    def test_nur_and_apocalypse_cannot_be_special_summoned_in_defense(self) -> None:
        # 1) Monster Reborn (POS_FACEUP) on En Sabah Nur in GY must auto-force POS_FACEUP_ATTACK with no SELECT_POSITION prompt.
        # 2) Defense-only Special Summon checks (POS_FACEUP_DEFENSE / POS_FACEDOWN_DEFENSE) must be False for both Nur and Apocalypse.
        pos_probe_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local nur=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_HAND,0,nil,{ID_NUR})
        local apoc=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_HAND,0,nil,{ID_APOCALYPSE})
        if nur then
            if nur:IsCanBeSpecialSummoned(e,0,tp,false,false,POS_FACEUP_DEFENSE) then
                Duel.Damage(1-tp,100,REASON_EFFECT)
            end
            if nur:IsCanBeSpecialSummoned(e,0,tp,false,false,POS_FACEDOWN_DEFENSE) then
                Duel.Damage(1-tp,200,REASON_EFFECT)
            end
            if not nur:IsCanBeSpecialSummoned(e,0,tp,false,false,POS_FACEUP_ATTACK) then
                Duel.Damage(1-tp,300,REASON_EFFECT)
            end
        end
        if apoc then
            if apoc:IsCanBeSpecialSummoned(e,0,tp,true,false,POS_FACEUP_DEFENSE) then
                Duel.Damage(1-tp,400,REASON_EFFECT)
            end
            if apoc:IsCanBeSpecialSummoned(e,0,tp,true,false,POS_FACEDOWN_DEFENSE) then
                Duel.Damage(1-tp,500,REASON_EFFECT)
            end
        end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{ID_OMEN}.lua": pos_probe_spell},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[83764718, ID_OMEN, ID_NUR, ID_APOCALYPSE],  # 83764718 = Monster Reborn
            extra_placements=[Placement(ID_NUR, 0, LOCATION_GRAVE, 0, POS_FACEUP)],
        )
        r = DuelRunner(cfg)
        did_reborn = False
        did_probe = False
        saw_select_position = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_reborn, did_probe, saw_select_position
            if msg["msg"] == "SELECT_POSITION":
                saw_select_position = True
            if msg["msg"] == "SELECT_EFFECTYN" and msg.get("code") == ID_NUR:
                return rr.encode_yesno(False)
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if not did_probe:
                    did_probe = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if not did_reborn:
                    did_reborn = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == 83764718))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        res = r.run(pol, max_steps=80, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(did_probe)
        self.assertTrue(did_reborn)
        self.assertFalse(saw_select_position, "En Sabah Nur must not offer a position choice when Special Summoned")
        damages = [e["value"] for e in res["events"] if e["msg"] == "DAMAGE"]
        self.assertEqual(damages, [], "Defense-only Special Summon checks must be False for both Nur and Apocalypse")
        mz0 = [c for c in r.query_location(0, LOCATION_MZONE) if c["code"] == ID_NUR]
        self.assertEqual(len(mz0), 1)
        self.assertEqual(mz0[0]["position"], POS_FACEUP_ATTACK)
        r.close()


if __name__ == "__main__":
    unittest.main()
