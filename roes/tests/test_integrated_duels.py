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
ID_PESTILENCE = 990400008
ID_DEATH = 990400009

COUNTER_PLAGUE = 0x1E00

ROTA = 32807846               # Reinforcement of the Army
MARAUDING_CAPTAIN = 2460565   # ATK 1200 Lv3 Warrior
BREAKER = 71413901            # ATK 1600 Lv4
ALEXANDRITE = 43096270        # ATK 2000 Lv4
DARK_MAGICIAN = 46986414      # ATK 2500 Lv7
BLUE_EYES = 89631139          # ATK 3000 Lv8
DD_CROW = 24508238
HEAVY_STORM = 19613556
MST = 5318639


def _run_scenario1() -> tuple[dict, dict]:
    """Run full Setup -> Ascension -> Mantle of War recruitment -> Combat using zero stubs."""
    cfg = DuelConfig(
        seed=(2001, 2002, 2003, 2004),
        cdb_paths=[ROES_CDB, CARDS_CDB],
        script_dirs=SCRIPT_DIRS,
        starting_draw=0,
        draw_per_turn=0,
        pseudo_shuffle=True,
        p0_deck=[ID_NUR, ID_APOCALYPSE, ID_SHIP, ID_WAR, DARK_MAGICIAN],
        p1_deck=[DARK_MAGICIAN] * 5,
        p0_hand=[ID_OMEN, ID_ESON],
        extra_placements=[
            Placement(MARAUDING_CAPTAIN, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            Placement(DARK_MAGICIAN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            Placement(ALEXANDRITE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
        ],
    )
    r = DuelRunner(cfg)
    turn = 0
    phase = 0
    step = 0
    t3_atks = 0
    saw_direct_after_2 = False

    def pol(rr: DuelRunner, msg: dict) -> bytes | None:
        nonlocal step, t3_atks
        if msg["msg"] == "SELECT_IDLECMD":
            if msg["player"] == 0 and turn == 1:
                if step == 0:
                    step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if step == 1:
                    step = 2
                    return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ID_NUR))
                if step == 2:
                    step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if step == 3:
                    step = 4
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if step == 4:
                    step = 5
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP))
                if step == 5:
                    step = 6
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                if step == 6:
                    step = 7
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if step == 7:
                    step = 8
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_APOCALYPSE))
                if step == 8:
                    step = 9
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
            if msg["player"] == 0 and turn == 3 and phase == 4 and t3_atks == 0:
                return rr.encode_idle_to_bp()
            return rr.encode_idle_to_ep()
        if msg["msg"] == "SELECT_BATTLECMD":
            if msg["player"] == 0 and turn == 3 and t3_atks < 2:
                dm = [i for i, a in enumerate(msg["attackable"]) if a["code"] == DARK_MAGICIAN]
                if dm:
                    t3_atks += 1
                    return rr.encode_battle_attack(dm[0])
            return rr.encode_battle_to_ep()
        if msg["msg"] == "SELECT_OPTION":
            # Nur Summon search: option 0 = Both Apocalypse and SHIP
            return rr.encode_option(0)
        if msg["msg"] == "SELECT_YESNO":
            # Pendulum Eson optional SHIP search: Decline (No) since SHIP is already searched by Nur; Ascension: Yes
            if step < 7:
                return rr.encode_yesno(False)
            return rr.encode_yesno(True)
        if msg["msg"] == "SELECT_EFFECTYN":
            return rr.encode_yesno(True)
        if msg["msg"] == "SELECT_CARD":
            codes = [c["code"] for c in msg["cards"]]
            if msg["player"] == 0:
                if step == 1 and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if step == 5 and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if step == 7 and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if step == 8 and ID_WAR in codes:
                    return rr.encode_select_cards([codes.index(ID_WAR)])
                if step == 9 and DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                if turn == 3 and t3_atks == 1 and MARAUDING_CAPTAIN in codes:
                    return rr.encode_select_cards([codes.index(MARAUDING_CAPTAIN)])
                if turn == 3 and t3_atks == 2 and BREAKER in codes:
                    return rr.encode_select_cards([codes.index(BREAKER)])
            else:
                if ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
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
        return turn == 4

    tr = r.run(pol, max_steps=320, stop_when=stop)
    errs = r.logs_errors()
    snap = {
        "errors": errs,
        "p0_mzone": [(c["code"], c["attack"], c["position"]) for c in r.query_location(0, LOCATION_MZONE)],
        "p0_extra": [(c["code"], c["position"]) for c in r.query_location(0, LOCATION_EXTRA)],
        "p0_removed": [(c["code"], c["position"]) for c in r.query_location(0, LOCATION_REMOVED)],
        "p1_removed": [(c["code"], c["position"]) for c in r.query_location(1, LOCATION_REMOVED)],
        "p1_gy": [c["code"] for c in r.query_location(1, LOCATION_GRAVE)],
        "t3_atks": t3_atks,
    }
    r.close()
    return tr, snap


class TestIntegratedDuels(unittest.TestCase):
    def test_01_full_setup_ascension_war_combat_and_replay_determinism(self) -> None:
        tr1, s1 = _run_scenario1()
        tr2, s2 = _run_scenario1()
        self.assertEqual(s1["errors"], [])
        self.assertEqual(s1, s2, "Replay state must be 100% deterministic")
        self.assertEqual(tr1["events"], tr2["events"], "Replay trace events must be bit-identical")

        self.assertEqual(s1["t3_atks"], 2)
        mz0 = dict((code, atk) for code, atk, _pos in s1["p0_mzone"])
        self.assertEqual(mz0.get(ID_APOCALYPSE), 3100)  # 2800 + 300 from War
        self.assertEqual(mz0.get(DARK_MAGICIAN), 3100)  # 2500 + 300 + 300 from War's two kills
        self.assertIn((ID_ESON, POS_FACEUP), s1["p0_extra"])
        self.assertIn((ID_NUR, POS_FACEDOWN), s1["p0_removed"])
        self.assertIn((MARAUDING_CAPTAIN, POS_FACEDOWN), s1["p0_removed"])
        self.assertIn((ALEXANDRITE, POS_FACEDOWN), s1["p1_removed"])
        self.assertIn(MARAUDING_CAPTAIN, s1["p1_gy"])
        self.assertIn(BREAKER, s1["p1_gy"])

    def test_02_disrupted_recovery_undying_and_permanent_seal_lockout(self) -> None:
        # Turn 1: P0 ends with Omen + Apocalypse in GY (pre-first-Summon) + Eson + SHIP + Nur + 2nd Apocalypse in Deck/Hand.
        # Turn 2: P1 uses D.D. Crow to banish P0 GY Apocalypse face-up -> Turn 2 EP Omen topdecks Apocalypse -> Turn 3 Draw draws Apocalypse!
        # Turn 3: P0 Summons Nur (searches nothing needed), prepares Nur, uses Eson Judgment -> Ascends Apocalypse (recording Summon history!).
        # Turn 4: P1 BLUE_EYES (3000) destroys Apocalypse by battle -> Undying returns Apocalypse Turn 6 Standby!
        # Turn 7: P0 uses Eson Judgment and Seals P0's own Apocalypse face-down -> Undying expires & Omen #2 cannot recover Apocalypse!
        cfg = DuelConfig(
            seed=(2101, 2102, 2103, 2104),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=0,
            draw_per_turn=1,
            pseudo_shuffle=True,
            p0_deck=[ID_SHIP, DARK_MAGICIAN, DARK_MAGICIAN, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 10,
            p0_hand=[],
            p1_hand=[DD_CROW],
            extra_placements=[
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_OMEN, 0, LOCATION_GRAVE, 1, POS_FACEUP),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 2, POS_FACEUP),
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(ALEXANDRITE, 0, LOCATION_DECK, 0, POS_FACEUP),
                Placement(BLUE_EYES, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BREAKER, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 1, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
            ],
        )
        # Note: place Eson via Pendulum Zone on Turn 1 (put ID_ESON in P0 hand) so Eson is face-up in Extra!
        cfg.p0_hand = [ID_ESON]
        r = DuelRunner(cfg)
        turn = 0
        phase = 0
        t1_step = 0
        did_crow = False
        did_omen1 = False
        drew_apoc_t3 = False
        t3_prepped = False
        t3_eson = False
        t4_killed_apoc = False
        returned_t6 = False
        t7_sealed_own_apoc = False
        t8_omen2_choices: list[int] = []

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal t1_step, did_crow, did_omen1, drew_apoc_t3, t3_prepped, t3_eson
            nonlocal t4_killed_apoc, returned_t6, t7_sealed_own_apoc
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if t1_step == 0:
                        t1_step = 1
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                    if t1_step == 1:
                        t1_step = 2
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if msg["player"] == 1 and turn == 2 and not did_crow:
                    did_crow = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == DD_CROW))
                if msg["player"] == 0 and turn == 3:
                    if not drew_apoc_t3:
                        drew_apoc_t3 = any(c["code"] == ID_APOCALYPSE for c in r.query_location(0, LOCATION_HAND))
                    if not t3_prepped:
                        t3_prepped = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if not t3_eson:
                        t3_eson = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if msg["player"] == 1 and turn == 4 and phase == 4 and not t4_killed_apoc:
                    return rr.encode_idle_to_bp()
                if msg["player"] == 0 and turn == 7:
                    if not returned_t6:
                        returned_t6 = any(c["code"] == ID_APOCALYPSE for c in r.query_location(0, LOCATION_MZONE))
                    if not t7_sealed_own_apoc:
                        es = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON]
                        if es:
                            t7_sealed_own_apoc = True
                            return rr.encode_idle_activate(es[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_BATTLECMD":
                if msg["player"] == 1 and turn == 4 and not t4_killed_apoc:
                    t4_killed_apoc = True
                    return rr.encode_battle_attack(next(i for i, a in enumerate(msg["attackable"]) if a["code"] == BLUE_EYES))
                return rr.encode_battle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                if msg["forced"]:
                    return rr.encode_select_chain(0)
                if msg["player"] == 0 and turn == 2 and phase == 512 and not did_omen1:
                    om = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                    if om:
                        did_omen1 = True
                        return rr.encode_select_chain(om[0])
                if msg["player"] == 0 and turn == 8 and phase == 512 and not t8_omen2_choices:
                    om = [i for i, c in enumerate(msg["chains"]) if c["code"] == ID_OMEN]
                    if om:
                        return rr.encode_select_chain(om[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_YESNO":
                if turn == 1:
                    return rr.encode_yesno(False)
                return rr.encode_yesno(True)
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if turn == 2 and msg["player"] == 1 and ID_APOCALYPSE in codes:
                    return rr.encode_select_cards([codes.index(ID_APOCALYPSE)])
                if turn == 2 and msg["player"] == 0 and ID_APOCALYPSE in codes:
                    return rr.encode_select_cards([codes.index(ID_APOCALYPSE)])
                if turn == 3 and msg["player"] == 0 and ID_NUR in codes:
                    return rr.encode_select_cards([codes.index(ID_NUR)])
                if turn == 3 and msg["player"] == 1 and BREAKER in codes:
                    return rr.encode_select_cards([codes.index(BREAKER)])
                if turn == 4 and t4_killed_apoc and ID_APOCALYPSE in codes:
                    return rr.encode_select_cards([codes.index(ID_APOCALYPSE)])
                if turn == 7 and msg["player"] == 0 and ID_APOCALYPSE in codes:
                    return rr.encode_select_cards([codes.index(ID_APOCALYPSE)])
                if turn == 8 and msg["player"] == 0:
                    t8_omen2_choices[:] = codes
                return rr.encode_select_cards([0])
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, phase
            if m["msg"] == "NEW_TURN":
                turn += 1
            elif m["msg"] == "NEW_PHASE":
                phase = m["phase"]
            return turn == 10

        tr = r.run(pol, max_steps=320, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(did_crow)
        self.assertTrue(did_omen1)
        self.assertTrue(drew_apoc_t3, "Pre-first-Summon Omen must recover banished Apocalypse to top of Deck")
        self.assertTrue(t4_killed_apoc)
        self.assertTrue(returned_t6, "Apocalypse must return via Undying on T+2 Standby Phase (Turn 6)")
        self.assertTrue(t7_sealed_own_apoc)
        # On Turn 7 Eson Sealed Apocalypse face-down -> must remain Sealed on Turn 10 (no Undying return!),
        # and Turn 8 Omen #2 could ONLY select ID_SHIP (not Apocalypse, because sealed AND post-first-Summon lockout!).
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in r.query_location(0, LOCATION_MZONE)))
        self.assertTrue(any(c["code"] == ID_APOCALYPSE and c["position"] == POS_FACEDOWN for c in r.query_location(0, LOCATION_REMOVED)))
        self.assertEqual(t8_omen2_choices, [ID_SHIP])
        r.close()

    def test_03_cross_card_horsemen_and_ship_wipe(self) -> None:
        # P0 controls Apocalypse, SHIP, Famine (on DARK_MAGICIAN), Pestilence (on ALEXANDRITE).
        # Turn 1: Pestilence infects P1 BREAKER (MMZ 0, next to P1 ID_NUR in MMZ 1 -> later P1 Turn 2 BREAKER activates or P0 sees End Phase Famine tax).
        # Turn 2: P1 activates Heavy Storm -> SHIP saves Pestilence + Alexandrite while Famine + Dark Magician (tether) and SHIP are destroyed!
        cfg = DuelConfig(
            seed=(2201, 2202, 2203, 2204),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            p0_deck=[MARAUDING_CAPTAIN] * 5,
            p1_deck=[MARAUDING_CAPTAIN] * 5,
            p0_hand=[ID_FAMINE, ID_PESTILENCE],
            p1_hand=[HEAVY_STORM],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
                Placement(DARK_MAGICIAN, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 1, POS_FACEUP),
                Placement(BREAKER, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_NUR, 1, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        s_fam = False
        s_pest = False
        s_inf = False
        s_heavy = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal s_fam, s_pest, s_inf, s_heavy
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if not s_fam:
                        s_fam = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_FAMINE))
                    if not s_pest:
                        s_pest = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_PESTILENCE))
                    if not s_inf:
                        s_inf = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ALEXANDRITE))
                if msg["player"] == 1 and turn == 2 and not s_heavy:
                    s_heavy = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == HEAVY_STORM))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                codes = [c["code"] for c in msg["cards"]]
                if turn == 1 and not s_pest and DARK_MAGICIAN in codes:
                    return rr.encode_select_cards([codes.index(DARK_MAGICIAN)])
                if turn == 1 and s_pest and not s_inf and ALEXANDRITE in codes:
                    return rr.encode_select_cards([codes.index(ALEXANDRITE)])
                if turn == 1 and s_inf and BREAKER in codes:
                    return rr.encode_select_cards([codes.index(BREAKER)])
                if turn == 2 and ID_FAMINE in codes:
                    return rr.encode_select_cards([codes.index(ID_FAMINE)])
                return rr.encode_select_cards([0])
            if msg["msg"] == "SELECT_CHAIN" and msg["forced"]:
                return rr.encode_select_chain(0)
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 3

        r.run(pol, max_steps=160, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(s_heavy)
        breaker = next(c for c in r.query_location(1, LOCATION_MZONE) if c["code"] == BREAKER)
        self.assertEqual(breaker["counters"].get(COUNTER_PLAGUE, 0), 1)
        # SHIP saved Pestilence + Alexandrite; Famine destroyed -> tether killed DARK_MAGICIAN; SHIP destroyed by Heavy Storm
        self.assertTrue(any(c["code"] == ID_PESTILENCE for c in r.query_location(0, LOCATION_SZONE)))
        self.assertTrue(any(c["code"] == ALEXANDRITE for c in r.query_location(0, LOCATION_MZONE)))
        self.assertFalse(any(c["code"] == DARK_MAGICIAN for c in r.query_location(0, LOCATION_MZONE)))
        self.assertFalse(any(c["code"] == ID_SHIP for c in r.query_location(0, LOCATION_SZONE)))
        r.close()

    def test_04_ordinary_control_duel_with_roes_loaded(self) -> None:
        # Pure ordinary Yu-Gi-Oh! interaction (ROTA -> Marauding Captain -> Normal Summon -> battle Breaker -> direct attack?)
        cfg = DuelConfig(
            seed=(2301, 2302, 2303, 2304),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            p0_deck=[MARAUDING_CAPTAIN, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ROTA],
            extra_placements=[Placement(MARAUDING_CAPTAIN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK)],
        )
        r2 = DuelRunner(cfg)
        did_r = False
        did_s = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_r, did_s
            if msg["msg"] == "SELECT_IDLECMD":
                if not did_r:
                    did_r = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ROTA))
                if not did_s:
                    did_s = True
                    return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == MARAUDING_CAPTAIN))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        r2.run(pol, max_steps=60, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r2.logs_errors(), [])
        self.assertTrue(any(c["code"] == MARAUDING_CAPTAIN for c in r2.query_location(0, LOCATION_MZONE)))
        r2.close()


if __name__ == "__main__":
    unittest.main()
