import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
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
ID_OMEN = 990400005
ID_WAR = 990400006
ID_DEATH = 990400009

MARAUDING_CAPTAIN = 2460565   # ATK 1200 Warrior (opposing Warriors cannot be targeted for attacks)
BREAKER = 71413901            # ATK 1600
ALEXANDRITE = 43096270        # ATK 2000
DARK_MAGICIAN = 46986414      # ATK 2500
BLUE_EYES = 89631139          # ATK 3000
CREATURE_SWAP = 31036355
FORBIDDEN_LANCE = 27243130
BOOK_OF_MOON = 14087893


class TestDeathAndWar(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        return DuelConfig(
            seed=(1001, 1002, 1003, 1004),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=inline_scripts or {},
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_death_battle_seal_and_delayed_retaliation_edge_cases(self) -> None:
        # Subcase A: Death-equipped Blue-Eyes destroys Alexandrite -> Alexandrite sealed face-down (not GY).
        # Turn 2 (P1's turn): P1's Dark Magician (2500, with P1 controlling War!) destroys P0's Death-equipped Alexandrite (2000),
        # so Dark Magician gains +300 (snapshot = 2800 at end of Damage Step!).
        # P1 still uses Creature Swap in M2 giving Dark Magician to P0, then THIS Turn 2 End Phase seals Dark Magician!
        cfg_a = self._cfg(
            p0_deck=[BREAKER] * 5,
            p1_deck=[BREAKER] * 5,
            p0_hand=[ID_DEATH],
            p1_hand=[CREATURE_SWAP],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                # P1 already has an established War + bearer (so War's +300 triggers when DM destroys Alexandrite!)
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 3, POS_FACEUP_ATTACK),
            ],
        )
        # Wait: simpler split into clean Subcase A1 (Turn 1 battle Seal + Turn 1 crash -> Turn 2 EP after Creature Swap & War +300)
        # and Subcase A2 (Turn 2 opponent attack -> same-turn Turn 2 EP blocked by +500 boost / Forbidden Lance / Book of Moon).
        # Let's test Subcase A1 directly: P0 Turn 1 equips Death onto BREAKER (1600), kills P1's MARAUDING_CAPTAIN (1200) -> sealed!
        # Then Turn 1? No, on Turn 2 P1's DARK_MAGICIAN (2500) destroys BREAKER (1600) while P1 has War (+300 -> 2800!);
        # in M2 P1 plays Creature Swap (giving DM to P0, taking P0's BLUE_EYES) -> Turn 2 End Phase STILL seals DM (2800 <= 2800)!
        cfg_a1 = self._cfg(
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_DEATH],
            p1_hand=[ID_WAR, CREATURE_SWAP],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BREAKER, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        ra = DuelRunner(cfg_a1)
        turn = 0
        did_death = False
        did_t1_atk = False
        did_war_p1 = False
        did_t2_atk = False
        did_swap = False
        phase = 0

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_death, did_t1_atk, did_war_p1, did_t2_atk, did_swap
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if not did_death:
                        did_death = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_DEATH))
                    # Turn 1 CANNOT battle in Duel 1st turn in YGO! Use Turn 2 -> P0 attacks Turn 3? Wait:
                    # Turn 1 cannot enter Battle Phase in MR5! So Turn 2 (P1) enters BP, OR start P0 BP on Turn 3!
                    if turn == 1:
                        return rr.encode_idle_to_ep()
                if msg["player"] == 1 and turn == 2 and phase == 4:
                    if not did_war_p1:
                        did_war_p1 = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                    # In M1, DON'T swap yet; go to BP to kill BREAKER (Wait: actually let P0 attack on Turn 3, NO: let P1 attack BREAKER only? If P0 has no BP Turn 1, let Turn 2 kill BREAKER with P1's DARK_MAGICIAN; wait: test Battle Seal on Turn 3 too in Subcase B!)
                    return rr.encode_idle_to_bp()
                if msg["player"] == 1 and turn == 2 and phase == 256 and not did_swap:
                    did_swap = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == CREATURE_SWAP))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 1 and turn == 2 and not did_t2_atk:
                    did_t2_atk = True
                    dm_idx = next(i for i, a in enumerate(msg["attackable"]) if a["code"] == DARK_MAGICIAN)
                    return rr.encode_battle_attack(dm_idx)
                return rr.encode_battle_to_m2()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if BREAKER in codes and not did_swap:
                    return rr.encode_select_cards([codes.index(BREAKER)])
                if ALEXANDRITE in codes and did_war_p1 and not did_t2_atk:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                if did_t2_atk and msg["player"] == 1 and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                return rr.encode_select_cards([0])
            return None

        def stop_a(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 3

        ra.run(pol_a, max_steps=180, stop_when=stop_a)
        self.assertEqual(ra.logs_errors(), [])
        self.assertTrue(did_t2_atk)
        self.assertTrue(did_swap)
        # Note: in Turn 2 M2, DARK_MAGICIAN gained +300 from War (so ATK was 2800), swapped to P0's field,
        # and at Turn 2 End Phase (`this turn` for P1 = P0's opponent!) Death's delayed retaliation SEALED DARK_MAGICIAN face-down!
        self.assertFalse(any(c["code"] == DARK_MAGICIAN for c in ra.query_location(0, LOCATION_MZONE)))
        self.assertFalse(any(c["code"] == DARK_MAGICIAN for c in ra.query_location(1, LOCATION_MZONE)))
        self.assertTrue(any(c["code"] == DARK_MAGICIAN and c["position"] == POS_FACEDOWN for c in ra.query_location(1, LOCATION_REMOVED)),
                        "Death delayed Seal must survive Creature Swap and execute during orig_tp's opponent's End Phase (Turn 2)")
        ra.close()

        # Subcase B: Battle Seal on opponent monster + Delayed retaliation ATK comparison / Lance immunity / Book of Moon cancel!
        # Run 3 targeted sub-checks from Turn 2 -> Turn 3 -> Turn 4:
        # Turn 2 (P1) passes so Turn 3 P0 enters BP cleanly:
        # 1) Turn 3 P0's Death-equipped Blue-Eyes (3000) destroys P1's BREAKER (1600) -> BREAKER is SEALED face-down!
        # 2) Then P0's Death-equipped Alexandrite (2000) suicides into P1's BLUE_EYES (3000) ->
        #    Wait: it's P0's turn (Turn 3), so orig_tp's opponent's next End Phase is Turn 4 (NOT Turn 3!).
        #    Check BLUE_EYES still on field at Turn 4 M1, then at Turn 4 EP? Test with Forbidden Lance (spell immune -> survives!)
        #    AND separately without Lance (sealed at Turn 4 EP!).
        for use_lance in (False, True):
            extras = [
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            ]
            # Wait: we need Death on ALEXANDRITE for the suicide check AND Death on Blue-Eyes for Battle Seal check;
            # since Death is OPT per name, summon Blue-Eyes via Death on Turn 1 (kill Breaker on Turn 3), OR equip Death on ALEXANDRITE Turn 3!
            # Actually: Turn 1 equip Death on BLUE_EYES (NO, BLUE_EYES can attack on Turn 3 AND crash into... 2500/3000? If P1 has 4000? Or test Death on DARK_MAGICIAN: kills BREAKER (1600) Turn 3 -> BREAKER sealed; then Turn 4 P1's BLUE_EYES (3000) kills DARK_MAGICIAN (2500) -> Turn 4 EP seals BLUE_EYES unless Lance!)
            cfg_b = self._cfg(
                p0_deck=[MARAUDING_CAPTAIN] * 5,
                p1_deck=[MARAUDING_CAPTAIN] * 5,
                p0_hand=[ID_DEATH],
                p1_hand=[FORBIDDEN_LANCE] if use_lance else [],
                extra_placements=[
                    Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                    Placement(DARK_MAGICIAN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                    Placement(BREAKER, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                    Placement(BLUE_EYES, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                ],
            )
            rb = DuelRunner(cfg_b)
            tb = 0
            pb = 0
            b_death = False
            b_t3_atk = False
            b_t4_atk = False
            b_lance = False

            def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
                nonlocal b_death, b_t3_atk, b_t4_atk, b_lance
                if msg["msg"] == "SELECT_IDLECMD":
                    if msg["player"] == 0 and tb == 1 and not b_death:
                        b_death = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_DEATH))
                    if msg["player"] == 0 and tb == 3 and pb == 4 and not b_t3_atk:
                        return rr.encode_idle_to_bp()
                    if msg["player"] == 1 and tb == 4 and pb == 4 and not b_t4_atk:
                        return rr.encode_idle_to_bp()
                    if msg["player"] == 1 and tb == 4 and pb == 256 and use_lance and not b_lance:
                        b_lance = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == FORBIDDEN_LANCE))
                    return rr.encode_idle_to_ep()
                if msg["msg"] == "SELECT_BATTLECMD":
                    if msg["player"] == 0 and tb == 3 and not b_t3_atk:
                        b_t3_atk = True
                        idx = next(i for i, a in enumerate(msg["attackable"]) if a["code"] == DARK_MAGICIAN)
                        return rr.encode_battle_attack(idx)
                    if msg["player"] == 1 and tb == 4 and not b_t4_atk:
                        b_t4_atk = True
                        idx = next(i for i, a in enumerate(msg["attackable"]) if a["code"] == BLUE_EYES)
                        return rr.encode_battle_attack(idx)
                    return rr.encode_battle_to_m2()
                if msg["msg"] == "SELECT_CARD":
                    codes = [c["code"] for c in msg["cards"]]
                    if tb == 1 and DARK_MAGICIAN in codes:
                        return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                    if tb == 3 and BREAKER in codes:
                        return rr.encode_select_cards([codes.index(BREAKER)])
                    if tb == 4 and b_t4_atk and not b_lance and DARK_MAGICIAN in codes:
                        return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                    if BLUE_EYES in codes:
                        return rr.encode_select_cards([codes.index(BLUE_EYES)])
                    return rr.encode_select_cards([0])
                return None

            def stop_b(_r: DuelRunner, m: dict) -> bool:
                nonlocal tb, pb
                if m["msg"] == "NEW_TURN":
                    tb += 1
                elif m["msg"] == "NEW_PHASE":
                    pb = m["phase"]
                return tb == 5

            rb.run(pol_b, max_steps=200, stop_when=stop_b)
            self.assertEqual(rb.logs_errors(), [])
            self.assertTrue(b_t3_atk)
            self.assertTrue(b_t4_atk)
            # BREAKER was battle-destroyed on Turn 3 -> MUST be SEALED face-down!
            self.assertTrue(any(c["code"] == BREAKER and c["position"] == POS_FACEDOWN for c in rb.query_location(1, LOCATION_REMOVED)),
                            "Monster destroyed by battle with Death bearer must be Sealed face-down instead of GY")
            if use_lance:
                self.assertTrue(b_lance)
                self.assertTrue(any(c["code"] == BLUE_EYES for c in rb.query_location(1, LOCATION_MZONE)),
                                "Spell immunity (Forbidden Lance) must block Death's delayed Seal")
            else:
                self.assertTrue(any(c["code"] == BLUE_EYES and c["position"] == POS_FACEDOWN for c in rb.query_location(1, LOCATION_REMOVED)),
                                "Death delayed Seal must execute at opponent's Turn 4 End Phase when ATK <= snapshot")
            rb.close()

        # Subcase C: ATK rising above snapshot (inline +500 Spell -> 3000 > 2500) OR Book of Moon cancels Death Seal
        boost_500 = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local tc=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_MZONE,0,nil,46986414)
        if tc then
            local e1=Effect.CreateEffect(e:GetHandler())
            e1:SetType(EFFECT_TYPE_SINGLE)
            e1:SetCode(EFFECT_UPDATE_ATTACK)
            e1:SetValue(500)
            e1:SetReset(RESET_EVENT|RESETS_STANDARD)
            tc:RegisterEffect(e1)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        for extra_card in (ID_OMEN, BOOK_OF_MOON):
            cfg_c = self._cfg(
                inline_scripts={f"c{ID_OMEN}.lua": boost_500} if extra_card == ID_OMEN else {},
                p0_deck=[MARAUDING_CAPTAIN] * 5,
                p1_deck=[MARAUDING_CAPTAIN] * 5,
                p0_hand=[ID_DEATH],
                p1_hand=[extra_card],
                extra_placements=[
                    Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                    Placement(BREAKER, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                    Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                ],
            )
            rc = DuelRunner(cfg_c)
            tc = 0
            pc = 0
            c_death = False
            c_atk = False
            c_m2 = False

            def pol_c(rr: DuelRunner, msg: dict) -> bytes | None:
                nonlocal c_death, c_atk, c_m2
                if msg["msg"] == "SELECT_IDLECMD":
                    if msg["player"] == 0 and tc == 1 and not c_death:
                        c_death = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_DEATH))
                    if msg["player"] == 1 and tc == 2 and pc == 4 and not c_atk:
                        return rr.encode_idle_to_bp()
                    if msg["player"] == 1 and tc == 2 and pc == 256 and not c_m2:
                        c_m2 = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == extra_card))
                    return rr.encode_idle_to_ep()
                if msg["msg"] == "SELECT_BATTLECMD":
                    if msg["player"] == 1 and tc == 2 and not c_atk:
                        c_atk = True
                        return rr.encode_battle_attack(next(i for i, a in enumerate(msg["attackable"]) if a["code"] == DARK_MAGICIAN))
                    return rr.encode_battle_to_m2()
                if msg["msg"] == "SELECT_CARD":
                    codes = [c["code"] for c in msg["cards"]]
                    if tc == 1 and BREAKER in codes:
                        return rr.encode_select_cards([codes.index(BREAKER)])
                    if tc == 2 and not c_m2 and BREAKER in codes:
                        return rr.encode_select_cards([codes.index(BREAKER)])
                    if DARK_MAGICIAN in codes:
                        return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                    return rr.encode_select_cards([0])
                return None

            def stop_c(_r: DuelRunner, m: dict) -> bool:
                nonlocal tc, pc
                if m["msg"] == "NEW_TURN":
                    tc += 1
                elif m["msg"] == "NEW_PHASE":
                    pc = m["phase"]
                return tc == 3

            rc.run(pol_c, max_steps=160, stop_when=stop_c)
            self.assertEqual(rc.logs_errors(), [])
            self.assertTrue(c_m2)
            self.assertTrue(any(c["code"] == DARK_MAGICIAN for c in rc.query_location(1, LOCATION_MZONE)),
                            "Boosting ATK above snapshot or flipping face-down must avoid Death Seal")
            rc.close()

    def test_war_chain_attack_no_direct_target_lock_and_mirror_reward(self) -> None:
        # Case A: P0 controls Apocalypse, Marauding Captain (1200), and En Sabah Nur (1600, Warrior) equipped with War!
        # - Turn 3 (P0 BP): Nur destroys P1's BREAKER (1600? Wait: Nur 1600 vs MARAUDING_CAPTAIN 1200) -> gains +300 (1900!) ->
        #   War triggers ChainAttack -> Nur immediately attacks P1's BREAKER (1600)! Destroys BREAKER -> gains +300 (2200!).
        #   Now P1 controls 0 monsters -> Nur CANNOT make a 3rd/direct attack via War!
        # - Turn 4 (P1 BP): P1 summons/attacks with BLUE_EYES (3000): P1 can target BOTH Nur (equipped with War) AND Marauding Captain,
        #   and CANNOT target Apocalypse!
        cfg_a = self._cfg(
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
            ],
        )
        # Note: Turn 3 Nur (1600) destroys P1's MARAUDING_CAPTAIN (1200) -> Nur becomes 1900, chains into BREAKER (1600) -> Nur becomes 2200;
        # P1 still has BLUE_EYES (3000) -> wait, if P1 still has BLUE_EYES (3000), let's make sure Turn 3 Nur CANNOT chain again OR verify target lock Turn 4!
        # Even cleaner: give P1 a 2nd MARAUDING_CAPTAIN instead of BLUE_EYES on Turn 3? Wait: if P1 has BLUE_EYES in Hand or P1 has ONLY MARAUDING_CAPTAIN (1200) + BREAKER (1600),
        # then after Nur kills BOTH, P1 has 0 monsters -> verify `attackable` has NO direct attack for Nur!
        # Wait: then Turn 4 P1 Normal Summons ALEXANDRITE (or BLUE_EYES? Level 4 DARK_MAGICIAN? No, Level 4 ALEXANDRITE from hand!) to test target lock Turn 4!
        cfg_a = self._cfg(
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            p1_hand=[ALEXANDRITE],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(MARAUDING_CAPTAIN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            ],
        )
        ra = DuelRunner(cfg_a)
        ta = 0
        pa = 0
        did_war = False
        t3_atks = 0
        t3_atk_post_clear_offered = None
        t4_ns = False
        t4_atk_offered = False
        t4_battle_targets: list[int] = []

        def pol_a(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_war, t3_atks, t3_atk_post_clear_offered, t4_ns, t4_atk_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and ta == 1 and not did_war:
                    did_war = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if msg["player"] == 0 and ta == 3 and pa == 4 and t3_atks == 0:
                    return rr.encode_idle_to_bp()
                if msg["player"] == 1 and ta == 4 and pa == 4:
                    if not t4_ns:
                        t4_ns = True
                        return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ALEXANDRITE))
                    return rr.encode_idle_to_bp()
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 0 and ta == 3:
                    nur_atks = [i for i, a in enumerate(msg["attackable"]) if a["code"] == ID_NUR]
                    if t3_atks < 2 and nur_atks:
                        t3_atks += 1
                        return rr.encode_battle_attack(nur_atks[0])
                    if t3_atks == 2 and t3_atk_post_clear_offered is None:
                        t3_atk_post_clear_offered = any(a["code"] == ID_NUR for a in msg["attackable"])
                if msg["player"] == 1 and ta == 4 and not t4_atk_offered:
                    al = [i for i, a in enumerate(msg["attackable"]) if a["code"] == ALEXANDRITE]
                    if al:
                        t4_atk_offered = True
                        return rr.encode_battle_attack(al[0])
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if msg["player"] == 0 and MARAUDING_CAPTAIN in codes and t3_atks == 1:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if msg["player"] == 1 and ta == 4:
                    t4_battle_targets[:] = codes
                    # Pick MARAUDING_CAPTAIN so Alexandrite dies or test choice recorded!
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                return rr.encode_select_cards([0])
            return None

        def stop_a(_r: DuelRunner, m: dict) -> bool:
            nonlocal ta, pa
            if m["msg"] == "NEW_TURN":
                ta += 1
            elif m["msg"] == "NEW_PHASE":
                pa = m["phase"]
            return ta == 5

        ra.run(pol_a, max_steps=200, stop_when=stop_a)
        self.assertEqual(ra.logs_errors(), [])
        self.assertEqual(t3_atks, 2, "War must allow consecutive attack onto 2nd opponent monster")
        self.assertFalse(t3_atk_post_clear_offered, "War must NOT grant an extra direct attack after clearing monsters")
        # P1 destroyed 0 monsters Turn 4; verify P0's NUR gained +300 twice = 1600 + 300 + 300 = 2200 ATK!
        nur_field = [c for c in ra.query_location(0, LOCATION_MZONE) if c["code"] == ID_NUR]
        self.assertEqual(len(nur_field), 1)
        self.assertEqual(nur_field[0]["attack"], 2200)
        # Turn 4 battle target lock: BOTH ID_NUR (War bearer) and MARAUDING_CAPTAIN (blocks targeting Nur) must be selectable,
        # and ID_APOCALYPSE MUST NOT!
        self.assertNotIn(ID_APOCALYPSE, t4_battle_targets)
        self.assertEqual(sorted(t4_battle_targets), sorted([ID_NUR, MARAUDING_CAPTAIN]))
        ra.close()

        # Case B: Mirror non-stacking +300 ATK reward (BOTH players control face-up War -> only +300 total, NOT +600!)
        cfg_b = self._cfg(
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            p1_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BREAKER, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        rb = DuelRunner(cfg_b)
        tb = 0
        pb = 0
        p0_war = False
        p1_war = False
        dm_atk_step = False

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal p0_war, p1_war, dm_atk_step
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and tb == 1 and not p0_war:
                    p0_war = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if msg["player"] == 1 and tb == 2 and not p1_war:
                    p1_war = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if msg["player"] == 0 and tb == 3 and pb == 4 and not dm_atk_step:
                    return rr.encode_idle_to_bp()
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 0 and tb == 3 and not dm_atk_step:
                    dm_atk_step = True
                    return rr.encode_battle_attack(next(i for i, a in enumerate(msg["attackable"]) if a["code"] == DARK_MAGICIAN))
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if tb == 3 and ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                return rr.encode_select_cards([0])
            return None

        def stop_b(_r: DuelRunner, m: dict) -> bool:
            nonlocal tb, pb
            if m["msg"] == "NEW_TURN":
                tb += 1
            elif m["msg"] == "NEW_PHASE":
                pb = m["phase"]
            return tb == 4

        rb.run(pol_b, max_steps=160, stop_when=stop_b)
        self.assertEqual(rb.logs_errors(), [])
        self.assertTrue(dm_atk_step)
        dm = [c for c in rb.query_location(0, LOCATION_MZONE) if c["code"] == DARK_MAGICIAN]
        self.assertEqual(len(dm), 1)
        self.assertEqual(dm[0]["attack"], 2800, "Mirror Mantle of War must NOT stack: +300 total (2500 -> 2800, not 3100)")
        rb.close()


if __name__ == "__main__":
    unittest.main()
