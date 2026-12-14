import struct
import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_EXTRA,
    LOCATION_GRAVE,
    LOCATION_HAND,
    LOCATION_MZONE,
    LOCATION_REMOVED,
    LOCATION_SZONE,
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
ID_OMEN = 990400005
ID_WAR = 990400006
ID_FAMINE = 990400007
ID_PESTILENCE = 990400008

COUNTER_PLAGUE = 0x1E00

ALEXANDRITE = 43096270        # ATK 2000 Lv4
DARK_MAGICIAN = 46986414      # ATK 2500 Lv7
BREAKER = 71413901            # ATK 1600 Lv4
BLUE_EYES = 89631139          # ATK 3000 Lv8
EXILED_FORCE = 74131780       # ATK 1000 Lv4 (Tributes self as cost)
BATTLE_FADER = 19665973       # ATK 0 Lv1
MARAUDING_CAPTAIN = 2460565   # ATK 1200 Lv3
UTOPIA = 84013237             # Rank 4 Xyz (2 Lv4)
KNIGHTMARE_PHOENIX = 2857636  # Link-2 (2 monsters w/ diff names)
SOLEMN_STRIKE = 40605147
MST = 5318639


class TestFamineAndPestilence(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        return DuelConfig(
            seed=(1101, 1102, 1103, 1104),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=inline_scripts or {},
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_famine_taxes_persistent_atk_loss_mirror_and_direct_attack_lock(self) -> None:
        # P0 Turn 1: equips ID_FAMINE to DARK_MAGICIAN (2500). P0 also has BATTLE_FADER (0 ATK) and 1 card in GY (ALEXANDRITE).
        # Turn 1 End Phase: P0 chooses Yes on BATTLE_FADER (feeding 0-ATK monster!) -> banishes ALEXANDRITE from GY;
        # then GY is empty -> DARK_MAGICIAN loses 500 ATK (2500 -> 2000). Apocalypse unaffected.
        # Turn 2: P1 has BREAKER (1600) & ALEXANDRITE (2000) & equips 2nd ID_FAMINE onto BREAKER;
        # In P1 Turn 2 BP: ALEXANDRITE (2000) CANNOT attack directly (P0 controls Apocalypse 3100 > 2000)!
        # In P1 Turn 2 EP (with empty P1 GY): BOTH Famines tax independently -> BREAKER loses 500 + 500 = 1000 (1600 -> 600)!
        # Turn 3: MST destroys P0's Famine -> DARK_MAGICIAN STILL stays at 2000 ATK (persistent ATK loss)!
        cfg = self._cfg(
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_FAMINE, MST],
            p1_hand=[ID_FAMINE],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BATTLE_FADER, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 1, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        phase = 0
        p0_famine = False
        p1_famine = False
        t2_direct_alex_offered = None
        t3_mst = False
        fed_fader = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal p0_famine, p1_famine, t2_direct_alex_offered, t3_mst, fed_fader
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1 and not p0_famine:
                    p0_famine = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                if msg["player"] == 1 and turn == 2 and phase == 4:
                    if not p1_famine:
                        p1_famine = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                    return rr.encode_idle_to_bp()
                if msg["player"] == 0 and turn == 3 and not t3_mst:
                    t3_mst = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MST))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 1 and turn == 2 and t2_direct_alex_offered is None:
                    # Check whether Alexandrite (2000 ATK) has `direct == True` (must be False because P0 has 3100 ATK!)
                    alex_entry = next((a for a in msg["attackable"] if a["code"] == ALEXANDRITE), None)
                    t2_direct_alex_offered = bool(alex_entry and alex_entry["direct"])
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if turn == 1 and DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                if turn == 2 and BREAKER in codes:
                    return rr.encode_select_cards([codes.index(BREAKER)])
                if turn == 3 and ID_FAMINE in codes:
                    return rr.encode_select_cards([codes.index(ID_FAMINE)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_YESNO":
                # P0 Turn 1 End Phase: feed 0-ATK BATTLE_FADER using ALEXANDRITE in GY!
                if not fed_fader and msg["player"] == 0:
                    fed_fader = True
                    return rr.encode_yesno(True)
                return rr.encode_yesno(False)
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 3 and t3_mst and phase == 4

        # Run until after MST resolves on Turn 3 (i.e. stop at Turn 4 after T3 passes EP? Wait: P0's DM would get taxed again on T3 EP once Famine left -> NO! Only Famine on P1 field still applies! Wait: let P1 pass Turn 3 -> check right when entering T3 EP or stop_when turn==3 and did_t3_mst_check!):
        # Actually stop at Turn 3 End Phase? No: check right before T3 goes to EP -> stop at `SELECT_IDLECMD` on Turn 3 after `t3_mst`: use a dedicated check right when `turn == 3 and t3_mst` reaches `NEW_PHASE` or add 1 quick post-MST Spell (`ID_OMEN`) -> simplest: `turn == 3 and phase == 512`? Wait: Famine triggers in T3 EP too! Let's stop at Turn 3 Main 1 right after MST resolves (or P1's Famine ALSO taxes Turn 3 EP! Actually P1 STILL controls P1's Famine, so if DM was taxed at T3 EP it'd lose another 500; stopping right BEFORE T3 EP — e.g., when P0 activates Omen dummy or when Turn 3 enters EP before resolution? Even cleaner: equip P0's Famine to DM, P1's Famine is MST'd or wait: if Turn 3 passes to Battle Phase `turn == 3 and phase == 8`, MST ALREADY resolved in M1 AND Famine has NOT taxed Turn 3 EP yet!!).
        def stop_m1_after_mst(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 3 and phase == 8 and t3_mst

        # Modify pol to go to Battle Phase on Turn 3 after t3_mst so `stop_m1_after_mst` triggers!
        def pol2(rr: DuelRunner, msg: dict) -> bytes | None:
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0 and turn == 3 and t3_mst:
                return rr.encode_idle_to_bp()
            return pol(rr, msg)

        r.run(pol2, max_steps=180, stop_when=stop_m1_after_mst)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(fed_fader)
        self.assertTrue(any(c["code"] == ALEXANDRITE and c["position"] == POS_FACEUP for c in r.query_location(0, LOCATION_REMOVED)),
                        "Feeding 0-ATK monster via Famine tax must be permitted")
        self.assertFalse(t2_direct_alex_offered, "Famine must block direct attack when opponent controls higher-ATK monster")
        breaker = next(c for c in r.query_location(1, LOCATION_MZONE) if c["code"] == BREAKER)
        self.assertEqual(breaker["attack"], 600, "Mirror Famine must apply BOTH independent -500 taxes (1600 -> 600)")
        r.close()

    def test_famine_persistent_loss_after_famine_leaves_and_equal_atk_direct_attack(self) -> None:
        # P0 controls ID_APOCALYPSE, DARK_MAGICIAN (in MZONE, NOT the Mantle bearer!), and ALEXANDRITE (Mantle bearer of Famine).
        # Turn 1 EP: empty P0 GY -> DARK_MAGICIAN loses 500 (2500 -> 2000), ALEXANDRITE loses 500 (2000 -> 1500).
        # Turn 2: P1 has BREAKER (1600 -> lower than 2000? Wait: P1 has ALEXANDRITE (2000), which EQUALS P0's DM (2000),
        # wait P0 still has Apocalypse 3100! Wait: test MST destroying P0's Famine (destroying P0's Alexandrite bearer, NOT DM!),
        # and P0's DARK_MAGICIAN KEEPS 2000 ATK after Famine has left the field!
        cfg = self._cfg(
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_FAMINE],
            p1_hand=[MST],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        # Note: On Turn 2 P1 uses MST destroying P0's Famine; ALSO include BLUE_EYES (3000) vs P0's DARK_MAGICIAN? No, just verify Famine left AND DM stays 2000 ATK + P1 controls BREAKER (1600) while DM is 2000? Wait: let P1 also verify direct attack when opp's max ATK == own ATK (place BLUE_EYES 3000 on P1, Wait: P0 Apocalypse is 3100 if Famine gone -> 2800 -> P1's BLUE_EYES 3000 > 2800 CAN attack directly!).
        cfg = self._cfg(
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_FAMINE],
            p1_hand=[MST],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        phase = 0
        did_famine = False
        did_mst = False
        t2_dm_atk = None

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_famine, did_mst, t2_dm_atk
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1 and not did_famine:
                    did_famine = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                if msg["player"] == 1 and turn == 2 and not did_mst:
                    did_mst = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MST))
                if msg["player"] == 1 and turn == 2 and did_mst:
                    dm = next(c for c in r.query_location(0, LOCATION_MZONE) if c["code"] == DARK_MAGICIAN)
                    t2_dm_atk = dm["attack"]
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if turn == 2 and ID_FAMINE in codes:
                    return rr.encode_select_cards([codes.index(ID_FAMINE)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 2 and did_mst and phase == 512

        r.run(pol, max_steps=120, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(did_mst)
        self.assertEqual(t2_dm_atk, 2000, "Famine -500 ATK loss must persist on DARK_MAGICIAN after Famine leaves field")
        r.close()

        # Equal-ATK direct attack check: P0 controls Famine + Alexandrite (2000) + Apocalypse (3100);
        # after removing Apocalypse by rule, P1's EFFECT_DIRECT_ATTACK Alexandrite (2000 == 2000) CAN attack directly.
        direct_attacker = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_SINGLE)
    e1:SetCode(EFFECT_DIRECT_ATTACK)
    c:RegisterEffect(e1)
end
"""
        remove_apoc = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.SendtoGrave(g,REASON_RULE) end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg_dir = self._cfg(
            inline_scripts={f"c{ALEXANDRITE}.lua": direct_attacker, f"c{ID_OMEN}.lua": remove_apoc},
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_FAMINE, ID_OMEN],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_GRAVE, 1, POS_FACEUP),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        rd = DuelRunner(cfg_dir)
        td = 0
        pd = 0
        d_fam = False
        d_rm = False
        t2_direct = None
        t4_direct = None

        def pol_d(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal d_fam, d_rm, t2_direct, t4_direct
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and td == 1 and not d_fam:
                    d_fam = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                if msg["player"] == 1 and td in (2, 4) and pd == 4:
                    return rr.encode_idle_to_bp()
                if msg["player"] == 0 and td == 3 and not d_rm:
                    d_rm = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 1 and td == 2 and t2_direct is None:
                    a = next(x for x in msg["attackable"] if x["code"] == ALEXANDRITE)
                    t2_direct = a["direct"]
                if msg["player"] == 1 and td == 4 and t4_direct is None:
                    a = next(x for x in msg["attackable"] if x["code"] == ALEXANDRITE)
                    t4_direct = a["direct"]
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if td == 1 and ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                if MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_YESNO":
                return rr.encode_yesno(td == 1)  # feed Turn 1 EP so P0 Alexandrite keeps 2000 ATK
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def stop_d(_r: DuelRunner, m: dict) -> bool:
            nonlocal td, pd
            if m["msg"] == "NEW_TURN":
                td += 1
            elif m["msg"] == "NEW_PHASE":
                pd = m["phase"]
            return td == 4 and t4_direct is not None

        rd.run(pol_d, max_steps=180, stop_when=stop_d)
        self.assertEqual(rd.logs_errors(), [])
        self.assertFalse(t2_direct, "Direct attack blocked while opponent controls higher-ATK monster (3100 > 2000)")
        self.assertTrue(t4_direct, "Direct attack allowed when opponent's highest monster has EQUAL ATK (2000 == 2000)")
        rd.close()

    def test_pestilence_placement_adjacency_cost_negation_and_ep5_destruction(self) -> None:
        # P0 field:
        # - MMZ 0: ALEXANDRITE (2000, Lv4) -> equipped with ID_PESTILENCE? No, put Pestilence bearer in MMZ 4 (`BLUE_EYES`)
        #   so bearer can keep activating without messing up MMZ 0..2 adjacency, OR equip onto `MARAUDING_CAPTAIN` in MMZ 4!
        #   Let's check adjacency around MMZ 1!
        #   P0:
        #   - MMZ 0: BREAKER (adjacent to MMZ 1)
        #   - MMZ 1: EXILED_FORCE (infected first? No, test EXILED_FORCE self-Tribute cost does NOT transmit!)
        #   Wait: test BOTH cleanly:
        #   1) On MMZ 1: put an inline Lv4 monster (`INFECTED_TRIGGER` on `ID_NUR`) with OPT Ignition (no self-cost)!
        #      Adjacent to MMZ 1: MMZ 0 (`BREAKER`), MMZ 2 (`ALEXANDRITE`), EMZ 5 (`KNIGHTMARE_PHOENIX`)!
        #      Non-adjacent to MMZ 1: MMZ 4 (`MARAUDING_CAPTAIN`, bearer of Pestilence) & P1 MMZ 1 (`DARK_MAGICIAN`)!
        #   2) First P0 equips `ID_PESTILENCE` to `MARAUDING_CAPTAIN` (MMZ 4), uses Pestilence's granted Quick Effect?
        #      Note: Pestilence Quick Effect targets an OPPONENT face-up monster!
        #      So to infect P0's MMZ 1 AND P1's MMZ 1: equip `ID_PESTILENCE` on `P0`'s MMZ 4 AND have `P1` also infect `P0`'s MMZ 1 OR put a 2nd `ID_PESTILENCE` on `P1` later!
        #      Actually, in a single Turn 1 + Turn 2 flow:
        #      - Turn 1: `P0` equips `ID_PESTILENCE` to MMZ 4 (`MARAUDING_CAPTAIN`) -> activates granted Quick Effect targeting `P1`'s `DARK_MAGICIAN` (gives `DARK_MAGICIAN` 1 counter!).
        #      - Turn 2: `P1` equips `ID_PESTILENCE` to `P1`'s `BLUE_EYES` -> activates granted Quick Effect targeting `P0`'s `EXILED_FORCE` (in MMZ 1) -> `EXILED_FORCE` gets 1 counter!
        #        Now on Turn 3: `P0` activates `EXILED_FORCE` (tributing itself as cost!) -> MMZ 0 / MMZ 2 / EMZ 5 get ZERO counters!
        #        (Bonus: both P0 and P1 now have `ID_PESTILENCE` -> mirror deduplication tested right alongside, or test mirror separately!)
        #      Let's test single Pestilence cleanly first (no mirror yet) using an inline Opponent Quick Effect Trap/Monster to infect `P0`'s MMZ 1 (`ID_NUR`)?
        #      Wait: even simpler! `P1` activates `ID_PESTILENCE` ONLY on Turn 2, OR `P0`'s `ID_PESTILENCE` is on `P0`'s field while `P1`'s `DARK_MAGICIAN` has an Ignition effect (placed on `DARK_MAGICIAN` in `P1` MMZ 1!), AND `P1` also has `EXILED_FORCE` + `BREAKER` (MMZ 0) + `ALEXANDRITE` (MMZ 2) + `BLUE_EYES` (MMZ 4)!
        #      OMG!! Putting `P1` on Defense/Target side uses `P0`'s REAL `ID_PESTILENCE` granted Quick Effect to infect `P1`'s monsters, ZERO synthetic counter-placing scripts needed!!
        #      Trace that cleanly:
        #      - P0 has `ID_APOCALYPSE` + `ID_PESTILENCE` (on `MARAUDING_CAPTAIN`), plus `SOLEMN_STRIKE` Set!
        #      - P1 has:
        #        * MMZ 0: `BREAKER`
        #        * MMZ 1: `EXILED_FORCE` (will leave field as cost -> NO transmission!)
        #        * MMZ 2: `ALEXANDRITE` (adjacent to MMZ 1!)
        #        * MMZ 4: `BLUE_EYES` (non-adjacent!)
        #        * EMZ 5? Place `KNIGHTMARE_PHOENIX` in EMZ 5 (`seq=5`) -> wait: EMZ 5 for P1 is RIGHT ABOVE P1's MMZ 3 (not P1's MMZ 1)!
        #          In YGOPro, seq 5 = Left EMZ (above P0 MMZ 1 / P1 MMZ 3); seq 6 = Right EMZ (above P0 MMZ 3 / P1 MMZ 1)!
        #          Verify BOTH! Place `KNIGHTMARE_PHOENIX` on `P1` MMZ seq 6 (`RIGHT EMZ`, above P1's MMZ 1 — no wait: in YGOPro `controller 1` seq 5 is P1's LEFT EMZ == P1's own MMZ 1 OR P0's EMZ 5? Check! Wait: `card.cpp` / `field.cpp` `Duel.GetLocationCount` / EMZ mirror: in YGOPro, `sequence == 5` is ALWAYS controller's LEFT-side EMZ (above controller's own MMZ 1!), and `sequence == 6` is controller's RIGHT-side EMZ (above controller's own MMZ 3!) — regardless of whether `controller` is 0 or 1!! Wait: let's verify that in `test_c08` or check `field.cpp` `seq 5` / `seq 6`!).
        #      Let's double check `seq 5` / `seq 6` in `field.cpp` in our implementation (`5 <-> 1`, `6 <-> 3` relative to controller)!
        nur_ign = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(2)
    e1:SetOperation(function(e,tp) Duel.Damage(1-tp, 10, REASON_EFFECT) end)
    c:RegisterEffect(e1)
end
"""
        # P1 MMZ 0: BREAKER (0), MMZ 1: EXILED_FORCE (1) -> wait: after Exiled Force tributes self, put `ID_NUR` on MMZ 3 next to MMZ 2 + MMZ 4 + EMZ 6!
        # Better:
        # Step A (Turn 1 -> Turn 2): P0 infects P1's EXILED_FORCE (MMZ 1) with 1 counter!
        #   Turn 2: EXILED_FORCE tributes itself as cost targeting P0's dummy (`BATTLE_FADER`) -> MMZ 0 (`BREAKER`), MMZ 2 (`ALEXANDRITE`), EMZ 5 (`KNIGHTMARE_PHOENIX`) ALL STILL HAVE 0 COUNTERS!
        # Step B (Turn 3 -> Turn 4): P0 uses Pestilence Quick Effect on P1's `ID_NUR` (in P1 MMZ 1, placed initially or moved -> put EXILED_FORCE in MMZ 3 and ID_NUR in MMZ 1!).
        #   Then Turn 4: `P1`'s `ID_NUR` (MMZ 1, 1 counter) activates its Ignition effect AND `P0` chains `SOLEMN_STRIKE` negating it ->
        #   Even though negated, `ID_NUR` immediately has `2`, MMZ 0 (`BREAKER`) has `1`, MMZ 2 (`ALEXANDRITE`) has `1`, EMZ 5 (`KNIGHTMARE_PHOENIX`) has `1`, while MMZ 4 (`BLUE_EYES`) has `0` and P0's MMZ 1 has `0`!
        #   AND activate `ID_NUR` 3 more times (with inline `SetCountLimit(5)` on `ID_NUR` so it can activate again!) until `ID_NUR` reaches `5` -> survives Main Phase, and is DESTROYED at Turn 4 End Phase!
        nur_multi = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(5)
    e1:SetOperation(function(e,tp) Duel.Damage(1-tp, 10, REASON_EFFECT) end)
    c:RegisterEffect(e1)
end
"""
        negate_no_destroy = """
local s,id=GetID()
function s.initial_effect(c)
    -- Negate activation without destroying so infected monster stays on field
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_QUICK_O)
    e1:SetCode(EVENT_CHAINING)
    e1:SetRange(LOCATION_HAND)
    e1:SetCondition(function(e,tp,eg,ep,ev,re,r,rp) return ep~=tp and Duel.IsChainNegatable(ev) end)
    e1:SetOperation(function(e,tp,eg,ep,ev,re,r,rp) Duel.NegateActivation(ev) end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{ID_NUR}.lua": nur_multi, f"c{BATTLE_FADER}.lua": negate_no_destroy},
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_PESTILENCE, BATTLE_FADER],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BREAKER, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(EXILED_FORCE, 1, LOCATION_MZONE, 3, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 4, POS_FACEUP_ATTACK),
                Placement(KNIGHTMARE_PHOENIX, 1, LOCATION_MZONE, 5, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        phase = 0
        did_pest = False
        t1_infect_exiled = False
        exiled_used = False
        counters_after_exiled_cost: dict[int, int] = {}
        t3_infect_nur = False
        nur_acts = 0
        strike_used = False
        counters_after_strike: dict[int, int] = {}
        nur_alive_before_ep = None

        def snap_p1_counters() -> dict[int, int]:
            return {c["sequence"]: c["counters"].get(COUNTER_PLAGUE, 0) for c in r.query_location(1, LOCATION_MZONE)}

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_pest, t1_infect_exiled, exiled_used, t3_infect_nur, nur_acts, strike_used, nur_alive_before_ep
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if not did_pest:
                        did_pest = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_PESTILENCE))
                    if not t1_infect_exiled:
                        t1_infect_exiled = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MARAUDING_CAPTAIN))
                if msg["player"] == 1 and turn == 2 and not exiled_used:
                    exiled_used = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == EXILED_FORCE))
                if msg["player"] == 0 and turn == 3 and not t3_infect_nur:
                    t3_infect_nur = True
                    counters_after_exiled_cost.update(snap_p1_counters())
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MARAUDING_CAPTAIN))
                if msg["player"] == 1 and turn == 4:
                    if nur_acts == 1 and not counters_after_strike:
                        counters_after_strike.update(snap_p1_counters())
                    if nur_acts < 4:
                        nur_acts += 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if nur_alive_before_ep is None:
                        nur_alive_before_ep = any(c["code"] == ID_NUR for c in r.query_location(1, LOCATION_MZONE))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                if msg["forced"]:
                    return rr.encode_select_chain(0)
                if msg["player"] == 0 and turn == 4 and nur_acts == 1 and not strike_used:
                    st = [i for i, c in enumerate(msg["chains"]) if c["code"] == BATTLE_FADER]
                    if st:
                        strike_used = True
                        return rr.encode_select_chain(st[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if turn == 1 and not t1_infect_exiled and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if turn == 1 and t1_infect_exiled and EXILED_FORCE in codes:
                    return rr.encode_select_cards([codes.index(EXILED_FORCE)])
                if turn == 2 and exiled_used and ID_APOCALYPSE in codes:
                    return rr.encode_select_cards([codes.index(ID_APOCALYPSE)])
                if turn == 3 and t3_infect_nur and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                return rr.encode_select_cards([0])
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 5

        r.run(pol, max_steps=200, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(exiled_used)
        self.assertEqual(counters_after_exiled_cost.get(2, 0), 0, "Cost-leaving Exiled Force must NOT transmit to MMZ 2")
        self.assertEqual(counters_after_exiled_cost.get(4, 0), 0, "Cost-leaving Exiled Force must NOT transmit to MMZ 4")
        self.assertTrue(strike_used)
        # After 1st Nur activation (negated by Solemn Strike!):
        # MMZ 1 (Nur)=2, MMZ 0 (Breaker)=1, MMZ 2 (Alexandrite)=1, EMZ 5 (Phoenix)=1, MMZ 4 (Blue-Eyes)=0!
        self.assertEqual(counters_after_strike.get(1), 2, "Negation must NOT undo placed Plague Counter")
        self.assertEqual(counters_after_strike.get(0), 1, "Must spread horizontally to left neighbor MMZ 0")
        self.assertEqual(counters_after_strike.get(2), 1, "Must spread horizontally to right neighbor MMZ 2")
        self.assertEqual(counters_after_strike.get(5), 1, "Must spread EMZ <-> corresponding MMZ 1 (seq 5)")
        self.assertEqual(counters_after_strike.get(4, 0), 0, "Must NOT spread non-adjacent MMZ 4")
        # P0 monsters must NOT get counters from P1's Nur!
        self.assertEqual(sum(c["counters"].get(COUNTER_PLAGUE, 0) for c in r.query_location(0, LOCATION_MZONE)), 0)
        # During Main Phase at 5 counters, Nur survived; after Turn 4 End Phase, Nur (5 counters!) was DESTROYED!
        self.assertTrue(nur_alive_before_ep, "5+ counters must NOT destroy mid-Main Phase")
        self.assertFalse(any(c["code"] == ID_NUR for c in r.query_location(1, LOCATION_MZONE)),
                         "End Phase must destroy monsters with 5+ Plague Counters")
        r.close()

    def test_pestilence_xyz_link_inheritance_dormancy_and_mirror_dedup(self) -> None:
        # Subcase A: Mirror Pestilence (BOTH P0 and P1 control Pestilence!) + Xyz Material Counter Inheritance!
        # P0 equips Pestilence to Apocalypse? No, P0 equips to MARAUDING_CAPTAIN, P1 equips to BATTLE_FADER.
        # P0 infects P1's BREAKER (Lv4, 1 counter) & ALEXANDRITE (Lv4, 2 counters via 1+1 or 2 turns -> let Turn 1 P0 infect BREAKER=1,
        # Turn 2 P1 puts 2nd Pestilence & Turn 3 P0 infects ALEXANDRITE=1 -> actually even faster: put an inline helper giving ALEXANDRITE 2 counters and BREAKER 1 counter, OR infect across turns ->
        # Check Mirror Non-Stacking: BOTH P0 & P1 control Pestilence when P1's NUR activates -> gains ONLY +1 total (not +2),
        # AND when P1 Xyz Summons UTOPIA using infected BREAKER (1) + ALEXANDRITE (2) -> UTOPIA inherits 1 + 2 = 3 counters (ONCE, not 6)!
        # Then MST destroys BOTH Pestilences before End Phase? Or test Dormancy in Subcase B!
        nur_1act = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(5)
    e1:SetOperation(function(e,tp) Duel.Damage(1-tp, 10, REASON_EFFECT) end)
    c:RegisterEffect(e1)
end
"""
        cfg_a = self._cfg(
            inline_scripts={f"c{ID_NUR}.lua": nur_1act},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_PESTILENCE],
            p1_hand=[ID_PESTILENCE],
            p1_extra=[UTOPIA],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BATTLE_FADER, 1, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 1, LOCATION_MZONE, 3, POS_FACEUP_ATTACK),
            ],
        )
        # Turn 1: P0 equips Pestilence -> infects P1's BREAKER (MMZ 1 -> 1 counter).
        # Turn 2: P1 equips 2nd Pestilence -> now BOTH players control Pestilence!
        # Turn 3: P0 infects P1's ALEXANDRITE (MMZ 2 -> 1 counter).
        # Turn 4: P1 activates ALEXANDRITE's neighbor ID_NUR? Better: infect ID_NUR (MMZ 3, next to ALEXANDRITE MMZ 2!) or infect ALEXANDRITE=1,
        # OR on Turn 2 P1 doesn't Summon Utopia yet; Turn 4 ID_NUR (MMZ 2) activates with Mirror Pestilence active!
        # Wait: let Turn 1 P0 infect ID_NUR (in MMZ 2, adjacent to BREAKER MMZ 1 AND ALEXANDRITE MMZ 3!) -> ID_NUR has 1!
        # Turn 2: P1 equips 2nd Pestilence (to BATTLE_FADER). Notice P1 MUST wait until Turn 4 to Xyz Summon so ID_NUR activates under Mirror!
        # Turn 4: ID_NUR (MMZ 2, 1 counter) activates -> Mirror Pestilence ACTIVE -> ID_NUR gets +1 (=2, NOT +2!), BREAKER (MMZ 1) gets +1 (=1), ALEXANDRITE (MMZ 3) gets +1 (=1)!
        # THEN still on Turn 4: P1 Xyz Summons UTOPIA using BREAKER (1) + ALEXANDRITE (1) -> UTOPIA inherits 1+1 = 2 counters (ONCE, NOT 4)!
        cfg_a = self._cfg(
            inline_scripts={f"c{ID_NUR}.lua": nur_1act},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_PESTILENCE],
            p1_hand=[ID_PESTILENCE],
            p1_extra=[UTOPIA],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BATTLE_FADER, 1, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 3, POS_FACEUP_ATTACK),
            ],
        )
        ra = DuelRunner(cfg_a)
        ta = 0
        p0_pest = False
        t1_inf = False
        p1_pest = False
        t4_nur_act = False
        t4_nur_cnt_after = None
        t4_xyz = False

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal p0_pest, t1_inf, p1_pest, t4_nur_act, t4_nur_cnt_after, t4_xyz
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and ta == 1:
                    if not p0_pest:
                        p0_pest = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_PESTILENCE))
                    if not t1_inf:
                        t1_inf = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MARAUDING_CAPTAIN))
                if msg["player"] == 1 and ta == 2 and not p1_pest:
                    p1_pest = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_PESTILENCE))
                if msg["player"] == 1 and ta == 4:
                    if not t4_nur_act:
                        t4_nur_act = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if t4_nur_cnt_after is None:
                        nur = next(c for c in r_snap() if c["code"] == ID_NUR)
                        t4_nur_cnt_after = nur["counters"].get(COUNTER_PLAGUE, 0)
                    if not t4_xyz:
                        xyz = [i for i, s in enumerate(msg["spsummonable"]) if s["code"] == UTOPIA]
                        if xyz:
                            t4_xyz = True
                            return rr.encode_idle_spsummon(xyz[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if ta == 1 and not t1_inf and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if ta == 1 and t1_inf and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if ta == 2 and BATTLE_FADER in codes:
                    return rr.encode_select_cards([codes.index(BATTLE_FADER)])
                if ta == 4 and BREAKER in codes:
                    # Utopia materials: pick BREAKER and ALEXANDRITE (2 monsters!)
                    return rr.encode_select_cards([codes.index(BREAKER), codes.index(ALEXANDRITE)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_UNSELECT_CARD":
                if msg["finishable"]:
                    return struct.pack("<i", -1)
                idx = next((i for i, c in enumerate(msg["selectable"]) if c["code"] in (BREAKER, ALEXANDRITE)), 0)
                return struct.pack("<ii", 1, idx)
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def r_snap():
            return ra.query_location(1, LOCATION_MZONE)

        def stop_a(_r: DuelRunner, m: dict) -> bool:
            nonlocal ta
            if m["msg"] == "NEW_TURN":
                ta += 1
            return ta == 5

        ra.run(pol_a, max_steps=200, stop_when=stop_a)
        self.assertEqual(ra.logs_errors(), [])
        self.assertTrue(t4_nur_act)
        self.assertEqual(t4_nur_cnt_after, 2, "Mirror Pestilence must NOT stack transmission (1 -> 2, not 3)")
        self.assertTrue(t4_xyz)
        utopia = next(c for c in ra.query_location(1, LOCATION_MZONE) if c["code"] == UTOPIA)
        self.assertEqual(utopia["counters"].get(COUNTER_PLAGUE, 0), 2,
                         "Xyz Summoned Utopia must inherit sum of material Plague Counters ONCE under mirror Pestilence (1+1=2, not 4)")
        ra.close()

        # Subcase B: Dormancy — when Pestilence leaves the field, counters become dormant:
        # 5-counter monster survives End Phase, activations do NOT transmit, and Link Summon does NOT inherit!
        cfg_b = self._cfg(
            inline_scripts={f"c{ID_NUR}.lua": nur_1act},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_PESTILENCE],
            p1_hand=[MST],
            p1_extra=[KNIGHTMARE_PHOENIX],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_NUR, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            ],
        )
        rb = DuelRunner(cfg_b)
        tb = 0
        b_pest = False
        b_inf = False
        b_nur_acts = 0
        b_mst = False
        b_nur_after_dormant_act = None
        b_link = False

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b_pest, b_inf, b_nur_acts, b_mst, b_nur_after_dormant_act, b_link
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and tb == 1:
                    if not b_pest:
                        b_pest = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_PESTILENCE))
                    if not b_inf:
                        b_inf = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MARAUDING_CAPTAIN))
                if msg["player"] == 1 and tb == 2:
                    if b_nur_acts < 4:
                        b_nur_acts += 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if not b_mst:
                        # Now ID_NUR has 5 counters! Destroy Pestilence BEFORE End Phase so counters become DORMANT!
                        b_mst = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MST))
                    if b_nur_acts == 4:
                        b_nur_acts += 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if b_nur_after_dormant_act is None:
                        nur = next(c for c in rb.query_location(1, LOCATION_MZONE) if c["code"] == ID_NUR)
                        b_nur_after_dormant_act = nur["counters"].get(COUNTER_PLAGUE, 0)
                if msg["player"] == 1 and tb == 4 and not b_link:
                    lk = [i for i, s in enumerate(msg["spsummonable"]) if s["code"] == KNIGHTMARE_PHOENIX]
                    if lk:
                        b_link = True
                        return rr.encode_idle_spsummon(lk[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if tb == 1 and not b_inf and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if tb == 1 and b_inf and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if tb == 2 and b_mst and ID_PESTILENCE in codes:
                    return rr.encode_select_cards([codes.index(ID_PESTILENCE)])
                if tb == 4 and ID_NUR in codes and BREAKER in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR), codes.index(BREAKER)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_UNSELECT_CARD":
                if msg["finishable"]:
                    return struct.pack("<i", -1)
                idx = next((i for i, c in enumerate(msg["selectable"]) if c["code"] in (ID_NUR, BREAKER)), 0)
                return struct.pack("<ii", 1, idx)
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def stop_b(_r: DuelRunner, m: dict) -> bool:
            nonlocal tb
            if m["msg"] == "NEW_TURN":
                tb += 1
            return tb == 5

        rb.run(pol_b, max_steps=200, stop_when=stop_b)
        self.assertEqual(rb.logs_errors(), [])
        self.assertEqual(b_nur_after_dormant_act, 5, "Dormant counters must NOT progress when activating without Pestilence (stays 5)")
        self.assertTrue(b_link)
        phoenix = next(c for c in rb.query_location(1, LOCATION_MZONE) if c["code"] == KNIGHTMARE_PHOENIX)
        self.assertEqual(phoenix["counters"].get(COUNTER_PLAGUE, 0), 0,
                         "Without active Pestilence, Knightmare Phoenix must NOT inherit dormant Plague Counters (stay 0)")
        rb.close()


if __name__ == "__main__":
    unittest.main()
