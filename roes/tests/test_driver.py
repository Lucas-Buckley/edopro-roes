import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestRealCoreDriver(unittest.TestCase):
    def test_ordinary_control_rota_and_deterministic_replay(self) -> None:
        from driver.duel_runner import DuelConfig, DuelRunner, POS_FACEDOWN_DEFENSE, LOCATION_DECK, LOCATION_HAND

        # 32807846 = Reinforcement of the Army
        # 2460565  = Marauding Captain (Level 3 Warrior)
        # 46986414 = Dark Magician (Level 7 Spellcaster, ineligible)
        cfg = DuelConfig(
            seed=(111111, 222222, 333333, 444444),
            cdb_paths=[ROOT / "vendor" / "BabelCDB" / "cards.cdb"],
            script_dirs=[
                ROOT / "scripts",
                ROOT / "vendor" / "CardScripts",
                ROOT / "vendor" / "CardScripts" / "official",
                ROOT / "vendor" / "CardScripts" / "unofficial",
            ],
            p0_deck=[32807846, 2460565, 46986414, 46986414, 46986414, 46986414],
            p1_deck=[46986414] * 6,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )

        # Put ROTA directly in hand and targets in Deck via custom setup
        cfg.p0_deck = [2460565, 46986414, 46986414, 46986414, 46986414]
        cfg.p0_hand = [32807846]

        def scripted_policy(runner: DuelRunner, msg: dict) -> bytes | None:
            mtype = msg["msg"]
            if mtype == "SELECT_IDLECMD":
                for idx, act in enumerate(msg["activatable"]):
                    if act["code"] == 32807846:
                        return runner.encode_idle_activate(idx)
                return runner.encode_idle_to_ep()
            if mtype == "SELECT_CARD":
                # Only Marauding Captain should be eligible
                codes = [c["code"] for c in msg["cards"]]
                self.assertEqual(codes, [2460565])
                return runner.encode_select_cards([0])
            if mtype == "SELECT_CHAIN":
                return runner.encode_pass_chain()
            if mtype == "SELECT_PLACE":
                return runner.encode_select_place_first(msg)
            return None

        def stop_on_p1_turn(_r: DuelRunner, msg: dict) -> bool:
            return msg["msg"] == "NEW_TURN" and msg["player"] == 1

        runner1 = DuelRunner(cfg)
        trace1 = runner1.run(scripted_policy, max_steps=60, stop_when=stop_on_p1_turn)
        self.assertEqual(runner1.logs_errors(), [])

        hand_codes = [c["code"] for c in runner1.query_location(0, LOCATION_HAND)]
        deck_codes = [c["code"] for c in runner1.query_location(0, LOCATION_DECK)]
        self.assertIn(2460565, hand_codes)
        self.assertNotIn(2460565, deck_codes)
        self.assertTrue(any(e["msg"] == "CHAINING" and e["code"] == 32807846 for e in trace1["events"]))
        runner1.close()

        # Deterministic replay from saved input log
        runner2 = DuelRunner(cfg)
        trace2 = runner2.replay(trace1["inputs"], max_steps=60, stop_when=stop_on_p1_turn)
        runner2.close()
        self.assertEqual(trace1["events"], trace2["events"])

    def test_intentional_failed_assertion_reports_first_divergence(self) -> None:
        from driver.duel_runner import DuelConfig, DuelRunner, first_divergence

        t_expected = [{"msg": "NEW_TURN", "player": 0}, {"msg": "CHAINING", "code": 32807846}]
        t_actual = [{"msg": "NEW_TURN", "player": 0}, {"msg": "CHAINING", "code": 99999999}]
        diff = first_divergence(t_expected, t_actual)
        self.assertIsNotNone(diff)
        self.assertEqual(diff["index"], 1)
        self.assertIn("32807846", json.dumps(diff))

        # Also test real-core assertion failure on wrong target check
        cfg = DuelConfig(
            seed=(1, 2, 3, 4),
            cdb_paths=[ROOT / "vendor" / "BabelCDB" / "cards.cdb"],
            script_dirs=[
                ROOT / "scripts",
                ROOT / "vendor" / "CardScripts",
                ROOT / "vendor" / "CardScripts" / "official",
                ROOT / "vendor" / "CardScripts" / "unofficial",
            ],
            p0_deck=[46986414] * 5,  # No Warriors in deck -> ROTA cannot activate
            p0_hand=[32807846],
            p1_deck=[46986414] * 5,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )
        runner = DuelRunner(cfg)

        def fail_if_no_rota(r: DuelRunner, msg: dict) -> bytes | None:
            if msg["msg"] == "SELECT_IDLECMD":
                rota = [a for a in msg["activatable"] if a["code"] == 32807846]
                self.assertEqual(len(rota), 1, "Intentional negative assertion: ROTA should not be activatable")
            return r.encode_idle_to_ep()

        with self.assertRaises(AssertionError):
            runner.run(fail_if_no_rota, max_steps=20)
        runner.close()

    def test_duel_isolation_no_state_leakage(self) -> None:
        from driver.duel_runner import DuelConfig, DuelRunner, LOCATION_HAND

        base_dirs = [
            ROOT / "scripts",
            ROOT / "vendor" / "CardScripts",
            ROOT / "vendor" / "CardScripts" / "official",
            ROOT / "vendor" / "CardScripts" / "unofficial",
        ]
        cfg1 = DuelConfig(
            seed=(10, 20, 30, 40),
            cdb_paths=[ROOT / "vendor" / "BabelCDB" / "cards.cdb"],
            script_dirs=base_dirs,
            p0_deck=[2460565, 46986414],
            p0_hand=[32807846],
            p1_deck=[46986414] * 3,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )
        r1 = DuelRunner(cfg1)
        r1.run(
            lambda r, m: (
                r.encode_idle_activate(0)
                if m["msg"] == "SELECT_IDLECMD" and m["activatable"]
                else (r.encode_select_cards([0]) if m["msg"] == "SELECT_CARD" else None)
            ),
            max_steps=30,
            stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1,
        )
        self.assertIn(2460565, [c["code"] for c in r1.query_location(0, LOCATION_HAND)])
        r1.close()

        # Second duel must start clean with only Dark Magician in hand
        cfg2 = DuelConfig(
            seed=(50, 60, 70, 80),
            cdb_paths=[ROOT / "vendor" / "BabelCDB" / "cards.cdb"],
            script_dirs=base_dirs,
            p0_deck=[46986414] * 3,
            p0_hand=[46986414],
            p1_deck=[46986414] * 3,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )
        r2 = DuelRunner(cfg2)
        r2.run(
            lambda r, m: r.encode_idle_to_ep() if m["msg"] == "SELECT_IDLECMD" else None,
            max_steps=10,
            stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1,
        )
        self.assertEqual([c["code"] for c in r2.query_location(0, LOCATION_HAND)], [46986414])
        r2.close()


if __name__ == "__main__":
    unittest.main()
