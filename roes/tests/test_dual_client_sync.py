"""Tests for dual-client compatibility, hidden-info masking, sync, and replay."""

from __future__ import annotations

import unittest
from copy import deepcopy
from pathlib import Path

from tools import dual_client_smoke

ROOT = Path(__file__).resolve().parent.parent


class TestDualClientSync(unittest.TestCase):
    def test_dual_client_smoke_sync_hidden_info_and_replay(self) -> None:
        summary = dual_client_smoke.run_dual_client_smoke(ROOT)

        self.assertTrue(summary["replay_verified"])
        self.assertGreaterEqual(summary["turns_executed"], 3)
        self.assertGreater(summary["synchronized_hash_count"], 5)

        rep_a = summary["client_a"]
        rep_b = summary["client_b"]
        self.assertEqual(rep_a["state_hashes"], rep_b["state_hashes"])

        self.assertIn("P0:activate_omen", rep_a["actions_taken"])
        self.assertIn("P0:activate_ship_seal_facedown", rep_a["actions_taken"])
        self.assertIn("P0:nur_prepare_ascension", rep_a["actions_taken"])
        self.assertIn("P1:summon_alexandrite", rep_b["actions_taken"])
        self.assertIn("P1:set_book_of_moon_facedown", rep_b["actions_taken"])

        # Both clients observed hidden opponent hands, decks, and face-down cards masked.
        self.assertGreater(rep_a["hidden_info_checks"]["hidden_opponent_hand"], 0)
        self.assertGreater(rep_a["hidden_info_checks"]["hidden_facedown_field"], 0)
        self.assertGreater(rep_a["hidden_info_checks"]["hidden_deck"], 0)
        self.assertGreater(rep_b["hidden_info_checks"]["hidden_opponent_hand"], 0)
        self.assertGreater(rep_b["hidden_info_checks"]["hidden_facedown_removed"], 0)
        self.assertGreater(rep_b["hidden_info_checks"]["hidden_deck"], 0)

    def test_incompatible_manifest_handshake_rejected(self) -> None:
        with self.assertRaises(dual_client_smoke.ManifestMismatchError):
            dual_client_smoke.run_dual_client_smoke(ROOT, incompatible_client_b=True)

    def test_leaked_hidden_information_detected(self) -> None:
        leaked_state = {
            "viewer": 0,
            "turn": 2,
            "phase": 4,
            "players": {
                "0": {"hand": [], "deck": [], "mzone": [], "szone": [], "grave": [], "removed": [], "extra": []},
                "1": {
                    "hand": [{"sequence": 0, "position": 0, "code": 43096270, "alias": 0, "hidden": False}],
                    "deck": [],
                    "mzone": [],
                    "szone": [],
                    "grave": [],
                    "removed": [],
                    "extra": [],
                },
            },
        }
        with self.assertRaises(dual_client_smoke.HiddenInfoLeakError):
            dual_client_smoke.verify_client_projection(leaked_state, viewer_player=0)

        leaked_fd = deepcopy(leaked_state)
        leaked_fd["players"]["1"]["hand"] = []
        leaked_fd["players"]["1"]["szone"] = [
            {"sequence": 0, "position": 0x8, "code": 14087893, "alias": 0, "hidden": False}
        ]
        with self.assertRaises(dual_client_smoke.HiddenInfoLeakError):
            dual_client_smoke.verify_client_projection(leaked_fd, viewer_player=0)

    def test_tampered_replay_detects_divergence(self) -> None:
        with self.assertRaises((AssertionError, RuntimeError)):
            dual_client_smoke.run_dual_client_smoke(ROOT, tamper_replay_index=0)


if __name__ == "__main__":
    unittest.main()
