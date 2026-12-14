"""Unit and integration tests for BlockRegistry, hybrid VisualCardProgram compiler, Lua parser, and ocgcore verifier."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.compiler.blocks_builtin import BlockRegistry
from studio.compiler.graph_model import (
    DataEdge,
    EffectGraph,
    ValueNode,
    VisualCardProgram,
    validate_program,
)
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program, validate_lua_syntax
from studio.compiler.verifier import (
    TYPE_EFFECT,
    TYPE_MONSTER,
    TYPE_SPELL,
    _has_ocg_bridge,
    verify_card_in_engine,
)
from studio.core.paths import ROES_ROOT


class TestBlockRegistryDiscovery(unittest.TestCase):
    """Verify built-in palette and ROES custom block descriptor discovery."""

    def test_discovers_builtin_and_roes_custom_blocks(self) -> None:
        registry = BlockRegistry()
        for builtin_id in (
            "builtin:ignition",
            "builtin:player_choice",
            "builtin:branch_if",
            "builtin:raw_lua",
            "builtin:act_draw_cards",
            "builtin:attack_pos_only",
        ):
            self.assertIsNotNone(registry.get(builtin_id), f"Missing {builtin_id}")

        expected_roes = {
            "lucas-buckley/roes:undying": "roes_mantle.lua",
            "lucas-buckley/roes:seal": "roes_lib.lua",
            "lucas-buckley/roes:transcendent": "roes_lib.lua",
            "lucas-buckley/roes:mantle": "roes_mantle.lua",
        }
        for full_id, expected_helper in expected_roes.items():
            blk = registry.get(full_id)
            self.assertIsNotNone(blk, f"Missing discovered ROES block {full_id}")
            assert blk is not None
            self.assertEqual(blk.helper_module, expected_helper)
            self.assertIsNotNone(blk.helper_lua)
            self.assertIn("ROES", blk.helper_lua or "")
            self.assertIsNotNone(blk.derived_from)


class TestHybridVisualCompilerRoundTrip(unittest.TestCase):
    """Verify hybrid Scratch + branch + data-edge + raw_lua compilation, engine check, and round-trip."""

    def test_hybrid_program_compile_verify_parse_recompile_reverify(self) -> None:
        registry = BlockRegistry()
        passcode = 990900011
        card_data = {
            "passcode": passcode,
            "name": "Chrono Tactician",
            "type": TYPE_MONSTER | TYPE_EFFECT,
            "atk": 1800,
            "def": 1500,
            "level": 4,
            "race": 2,
            "attribute": 16,
        }

        prog = VisualCardProgram(
            passcode=passcode,
            name="Chrono Tactician",
            effects=[
                EffectGraph(
                    effect_id="e1",
                    description_index=0,
                    category="ignition",
                    range="LOCATION_MZONE",
                    opt="soft",
                    count=1,
                    conditions=[{"block_id": "builtin:cond_phase_main", "params": {}}],
                    costs=[{"block_id": "builtin:cost_pay_lp", "params": {"amount": 500}}],
                    value_nodes=[
                        ValueNode(
                            node_id="val_burn",
                            kind="constant",
                            params={"value": 300},
                        )
                    ],
                    data_edges=[
                        DataEdge(
                            from_node="val_burn",
                            from_port="value",
                            to_node="step_burn",
                            to_port="amount",
                        )
                    ],
                    operations=[
                        {
                            "block_id": "builtin:player_choice",
                            "params": {},
                            "options": [
                                {
                                    "prompt_idx": 1,
                                    "label": "option_a",
                                    "steps": [
                                        {
                                            "block_id": "builtin:act_draw_cards",
                                            "params": {"player": "tp", "count": 1},
                                        }
                                    ],
                                },
                                {
                                    "prompt_idx": 2,
                                    "label": "option_b",
                                    "steps": [
                                        {
                                            "block_id": "builtin:branch_if",
                                            "params": {},
                                            "condition_socket": {
                                                "block_id": "builtin:cond_lp_below",
                                                "params": {"lp": 4000},
                                            },
                                            "then_steps": [
                                                {
                                                    "block_id": "builtin:act_gain_lp",
                                                    "params": {"player": "tp", "amount": 800},
                                                }
                                            ],
                                            "else_steps": [
                                                {
                                                    "node_id": "step_burn",
                                                    "block_id": "builtin:act_damage_opponent",
                                                    "params": {"player": "1-tp", "amount": 100},
                                                }
                                            ],
                                        }
                                    ],
                                },
                            ],
                        },
                        {
                            "block_id": "builtin:raw_lua",
                            "params": {"code": "Duel.Hint(HINT_OPSELECTED,tp,aux.Stringid(id,0))"},
                        },
                    ],
                )
            ],
        )

        self.assertEqual(validate_program(prog), [])
        lua_1, derived_1 = compile_program_to_lua(prog, registry)
        self.assertEqual(derived_1, [])
        self.assertEqual(validate_lua_syntax(lua_1), [])
        self.assertIn("Duel.SelectOption(tp,aux.Stringid(id,1),aux.Stringid(id,2))", lua_1)
        self.assertIn("if Duel.GetLP(tp)<4000 then", lua_1)
        # ValueNode + DataEdge resolved 300 into step_burn.
        self.assertIn("Duel.Damage(1-tp,300,REASON_EFFECT)", lua_1)
        self.assertIn("Duel.Hint(HINT_OPSELECTED,tp,aux.Stringid(id,0))", lua_1)

        res_1 = verify_card_in_engine(card_data, lua_1)
        self.assertTrue(res_1["ok"], res_1["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res_1["engine_tested"])
            self.assertGreater(res_1["trace_events"], 0)

        # Round-trip parse back to VisualCardProgram, recompile, and re-verify.
        parsed = parse_lua_to_program(
            lua_1, passcode=passcode, name="Chrono Tactician", block_registry=registry
        )
        self.assertEqual(validate_program(parsed), [])
        self.assertEqual(len(parsed["effects"]), 1)
        node_blocks = {n["block_id"] for n in parsed["nodes"]}
        self.assertIn("builtin:player_choice", node_blocks)
        self.assertIn("builtin:branch_if", node_blocks)

        lua_2, _ = compile_program_to_lua(parsed, registry)
        self.assertEqual(validate_lua_syntax(lua_2), [])
        self.assertIn("Duel.Damage(1-tp,300,REASON_EFFECT)", lua_2)
        self.assertIn("Duel.Hint(HINT_OPSELECTED,tp,aux.Stringid(id,0))", lua_2)

        res_2 = verify_card_in_engine(card_data, lua_2)
        self.assertTrue(res_2["ok"], res_2["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res_2["engine_tested"])
            self.assertGreater(res_2["trace_events"], 0)

    def test_friend_card_using_roes_undying_bundles_helper_and_attribution(self) -> None:
        registry = BlockRegistry()
        passcode = 990900022
        card_data = {
            "passcode": passcode,
            "name": "Friend Eternal Phoenix",
            "type": TYPE_MONSTER | TYPE_EFFECT,
            "atk": 2100,
            "def": 1400,
            "level": 6,
            "race": 512,
            "attribute": 4,
        }

        friend_prog = VisualCardProgram(
            passcode=passcode,
            name="Friend Eternal Phoenix",
            effects=[
                EffectGraph(
                    effect_id="e1",
                    description_index=None,
                    category="custom",
                    operations=[
                        {
                            "block_id": "lucas-buckley/roes:undying",
                            "params": {"target": "c", "delay_turns": 2, "unnegatable": True},
                        }
                    ],
                )
            ],
        )

        lua_src, derived_blocks = compile_program_to_lua(friend_prog, registry)
        self.assertIn('Duel.LoadScript("roes_mantle.lua")', lua_src)
        self.assertIn("ROES.RegisterUndying(c,2,true)", lua_src)
        self.assertEqual(len(derived_blocks), 1)
        self.assertEqual(derived_blocks[0]["block_id"], "undying")
        self.assertEqual(derived_blocks[0]["helper_module"], "roes_mantle.lua")
        self.assertEqual(
            derived_blocks[0]["derived_from"],
            {"pack_id": "lucas-buckley/roes", "block_id": "undying"},
        )
        self.assertIn("ROES.RegisterUndying", derived_blocks[0].get("helper_lua", ""))

        res = verify_card_in_engine(card_data, lua_src)
        self.assertTrue(res["ok"], res["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res["engine_tested"])
            self.assertGreater(res["trace_events"], 0)

        # Reverse-parse recognizes lucas-buckley/roes:undying and preserves helper.
        reparsed = parse_lua_to_program(lua_src, block_registry=registry)
        self.assertIn("roes_mantle.lua", reparsed["helpers"])
        self.assertIn("lucas-buckley/roes:undying", reparsed["blocks_used"])


class TestRealRoesLuaBidirectionalAndSyntaxErrors(unittest.TestCase):
    """Verify bidirectional parsing of real ROES scripts and Lua syntax error reporting."""

    def test_parse_and_recompile_omen_of_apocalypse(self) -> None:
        registry = BlockRegistry()
        omen_path = ROES_ROOT / "scripts" / "c990400005.lua"
        omen_src = omen_path.read_text(encoding="utf-8")

        parsed = parse_lua_to_program(
            omen_src, passcode=990400005, name="Omen of Apocalypse", block_registry=registry
        )
        self.assertEqual(validate_program(parsed), [])
        self.assertIn("roes_lib.lua", parsed["helpers"])
        self.assertEqual(len(parsed["effects"]), 2)

        recompiled, _ = compile_program_to_lua(parsed, registry)
        self.assertEqual(validate_lua_syntax(recompiled), [])
        self.assertIn("s.thfilter", recompiled)
        self.assertIn("s.tdfilter", recompiled)

        res = verify_card_in_engine(
            {
                "passcode": 990400005,
                "name": "Omen of Apocalypse",
                "type": TYPE_SPELL,
                "level": 0,
                "atk": 0,
                "def": 0,
                "race": 0,
                "attribute": 0,
            },
            recompiled,
        )
        self.assertTrue(res["ok"], res["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res["engine_tested"])

    def test_parse_and_recompile_apocalypse_zero_dropped_effects(self) -> None:
        registry = BlockRegistry()
        apoc_path = ROES_ROOT / "scripts" / "c990400002.lua"
        apoc_src = apoc_path.read_text(encoding="utf-8")

        parsed = parse_lua_to_program(
            apoc_src, passcode=990400002, name="Apocalypse", block_registry=registry
        )
        self.assertEqual(validate_program(parsed), [])
        self.assertIn("roes_mantle.lua", parsed["helpers"])
        self.assertIn("builtin:attack_pos_only", parsed["blocks_used"])
        self.assertIn("lucas-buckley/roes:undying", parsed["blocks_used"])
        # Zero dropped effects: Unsummonable, e0, e_rec, e_imm, material loop, erel,
        # AttackPositionOnly, eatk, es, einact, ediseff, enodis, Undying = 13 statements.
        self.assertGreaterEqual(len(parsed["effects"]), 13)

        recompiled, derived = compile_program_to_lua(parsed, registry)
        self.assertEqual(validate_lua_syntax(recompiled), [])
        self.assertIn("c:EnableUnsummonable()", recompiled)
        self.assertIn("ROES.RegisterAttackPositionOnly(c)", recompiled)
        self.assertIn("ROES.RegisterUndying(c,2,true)", recompiled)
        self.assertIn("EFFECT_CANNOT_BE_LINK_MATERIAL", recompiled)
        self.assertTrue(any(d.get("block_id") == "undying" for d in derived))

        res = verify_card_in_engine(
            {
                "passcode": 990400002,
                "name": "Apocalypse",
                "type": TYPE_MONSTER | TYPE_EFFECT,
                "atk": 3000,
                "def": 3000,
                "level": 10,
                "race": 1 << 33,
                "attribute": 16,
            },
            recompiled,
        )
        self.assertTrue(res["ok"], res["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res["engine_tested"])

    def test_invalid_lua_syntax_errors_reported(self) -> None:
        self.assertTrue(validate_lua_syntax(""))
        self.assertTrue(
            any("unclosed 'if'" in e or "unclosed 'function'" in e for e in validate_lua_syntax(
                "function s.initial_effect(c)\n\tif true then\nend\n"
            ))
        )
        self.assertTrue(
            any("unclosed '('" in e for e in validate_lua_syntax("local x = (1 + 2\n"))
        )
        self.assertTrue(
            any("unclosed string" in e for e in validate_lua_syntax("local s = 'unterminated\n"))
        )

        bad_res = verify_card_in_engine(
            {"passcode": 990900099, "name": "Broken Card"},
            "function s.initial_effect(c)\n  local x = (\nend\n",
        )
        self.assertFalse(bad_res["ok"])
        self.assertFalse(bad_res["engine_tested"])
        self.assertTrue(bad_res["errors"])


if __name__ == "__main__":
    unittest.main()
