"""Tests for built-in preset block library, FilterPipeline, 3-way PSCT translator, and official CardScripts."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.compiler.blocks_builtin import BUILTIN_BLOCKS, BlockDefinition, BlockRegistry
from studio.compiler.graph_model import (
    DataEdge,
    EffectGraph,
    ValueNode,
    VisualCardProgram,
    validate_program,
)
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program, validate_lua_syntax
from studio.compiler.psct_translator import blocks_to_psct, psct_to_blocks, sync_three_way
from studio.compiler.verifier import (
    TYPE_EFFECT,
    TYPE_MONSTER,
    TYPE_SPELL,
    TYPE_TRAP,
    TYPE_XYZ,
    _has_ocg_bridge,
    verify_card_in_engine,
)
from studio.core.paths import ROES_ROOT
from studio.core.schemas import validate_block_descriptor

_TYPE_QUICKPLAY = 0x10000
_TYPE_COUNTER = 0x100000

_METADATA_ONLY_SHORT_IDS = frozenset(
    {
        "opt_hard",
        "opt_soft",
        "opd_once_per_duel",
        "psct_fallback",
        "raw_lua",
    }
)


def _synthesize_effect_for_block(blk: BlockDefinition) -> EffectGraph:
    """Build a minimal valid EffectGraph exercising a built-in block with default params."""
    params = dict(blk.defaults)
    sid = blk.short_id

    if blk.category == "condition":
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            conditions=[{"block_id": blk.block_id, "params": params}],
            operations=[{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}],
        )

    if blk.category == "cost":
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            costs=[{"block_id": blk.block_id, "params": params}],
            operations=[{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}],
        )

    if blk.category == "target":
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            targets=[{"block_id": blk.block_id, "params": params}],
            operations=[{"block_id": "builtin:act_destroy_targets", "params": {}}],
        )

    if blk.category == "expression":
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            value_nodes=[
                ValueNode(
                    node_id="val_1",
                    kind=sid,
                    block_id=blk.block_id,
                    params=params,
                )
            ],
            operations=[{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}],
        )

    if blk.category in ("modifier", "custom_mechanic"):
        return EffectGraph(
            effect_id="e1",
            category="custom",
            operations=[{"block_id": blk.block_id, "params": params}],
        )

    if blk.category == "branch":
        step: dict[str, Any] = {"block_id": blk.block_id, "params": params}
        if sid == "branch_if":
            step["condition_socket"] = {"block_id": "builtin:cond_phase_main", "params": {}}
            step["then_steps"] = [{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}]
        elif sid == "player_choice":
            step["options"] = [
                {
                    "prompt_idx": 1,
                    "label": "option_a",
                    "steps": [{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}],
                },
                {
                    "prompt_idx": 2,
                    "label": "option_b",
                    "steps": [{"block_id": "builtin:act_gain_lp", "params": {"amount": 500}}],
                },
            ]
        elif sid == "for_each_matching":
            step["steps"] = [{"block_id": "builtin:act_apply_atk_boost", "params": {"amount": 200}}]
        elif sid == "psct_conjunction":
            step["first_steps"] = [{"block_id": "builtin:act_destroy_targets", "params": {}}]
            step["next_steps"] = [{"block_id": "builtin:act_draw_cards", "params": {"count": 1}}]
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            operations=[step],
        )

    if blk.category == "trigger":
        if sid in (
            "proc_fusion_summon",
            "proc_ritual_summon",
            "proc_synchro_tuner",
            "proc_xyz_attach",
            "proc_link_summon",
            "proc_pendulum_scales",
        ):
            return EffectGraph(
                effect_id="p1",
                description_index=None,
                category="custom",
                operations=[{"block_id": blk.block_id, "params": params}],
            )
        return EffectGraph(
            effect_id="e1",
            category="ignition",
            operations=[
                {"block_id": blk.block_id, "params": params},
                {"block_id": "builtin:act_draw_cards", "params": {"count": 1}},
            ],
        )

    # Action blocks (including chain_limit_neither_respond)
    ops: list[dict[str, Any]] = [{"block_id": blk.block_id, "params": params}]
    if sid == "chain_limit_neither_respond":
        ops.insert(0, {"block_id": "builtin:act_draw_cards", "params": {"count": 1}})
    return EffectGraph(
        effect_id="e1",
        category="ignition",
        operations=ops,
    )


class TestVanillaBlocksAndPSCT(unittest.TestCase):
    """Comprehensive tests for built-in vanilla blocks, FilterPipeline, PSCT, and official CardScripts."""

    def test_all_builtin_blocks_compile_and_pass_schema(self) -> None:
        self.assertGreaterEqual(len(BUILTIN_BLOCKS), 140)
        registry = BlockRegistry(include_defaults=False)

        for blk in BUILTIN_BLOCKS:
            desc_errors = validate_block_descriptor(blk.to_descriptor_dict())
            self.assertEqual(
                desc_errors,
                [],
                f"Schema validation failed for {blk.block_id}: {desc_errors}",
            )

            if blk.short_id in _METADATA_ONLY_SHORT_IDS:
                continue

            eff = _synthesize_effect_for_block(blk)
            prog = VisualCardProgram(
                passcode=990900100,
                name=f"Synth {blk.short_id}",
                effects=[eff],
            )
            self.assertEqual(
                validate_program(prog),
                [],
                f"Program validation failed for {blk.block_id}",
            )
            lua_src, _derived = compile_program_to_lua(prog, block_registry=registry)
            lua_errors = validate_lua_syntax(lua_src)
            self.assertEqual(
                lua_errors,
                [],
                f"Lua syntax error for {blk.block_id}: {lua_errors}\n{lua_src}",
            )

    def test_filter_pipeline_and_xyz_psct_conjunction_roundtrip_in_ocgcore(self) -> None:
        registry = BlockRegistry()
        passcode = 990900101
        card_data = {
            "passcode": passcode,
            "name": "Terra Rank-4 Sentinel",
            "type": TYPE_MONSTER | TYPE_EFFECT | TYPE_XYZ,
            "atk": 2400,
            "def": 2000,
            "level": 4,
            "race": 1,
            "attribute": 1,
        }

        filter_spec = {
            "attribute": "ATTRIBUTE_EARTH",
            "race": "RACE_WARRIOR",
            "max_level": 4,
        }

        prog = VisualCardProgram(
            passcode=passcode,
            name="Terra Rank-4 Sentinel",
            effects=[
                EffectGraph(
                    effect_id="p1",
                    description_index=None,
                    category="custom",
                    operations=[
                        {
                            "block_id": "builtin:proc_xyz_attach",
                            "params": {
                                "material_filter": "nil",
                                "level": 4,
                                "material_count": 2,
                            },
                        }
                    ],
                ),
                EffectGraph(
                    effect_id="e1",
                    description_index=None,
                    category="continuous",
                    range="LOCATION_MZONE",
                    operations=[
                        {
                            "block_id": "builtin:mod_cannot_destroy_battle",
                            "params": {
                                "scope": "EFFECT_TYPE_SINGLE",
                                "range": "LOCATION_MZONE",
                            },
                        }
                    ],
                ),
                EffectGraph(
                    effect_id="e2",
                    description_index=0,
                    category="ignition",
                    range="LOCATION_MZONE",
                    opt="soft",
                    value_nodes=[
                        ValueNode(
                            node_id="fp_earth_warrior",
                            kind="filter_pipeline",
                            params=filter_spec,
                        )
                    ],
                    data_edges=[
                        DataEdge(
                            from_node="fp_earth_warrior",
                            from_port="filter",
                            to_node="tg_field",
                            to_port="filter_fn",
                        )
                    ],
                    costs=[
                        {"block_id": "builtin:cost_detach_xyz", "params": {"count": 1}}
                    ],
                    targets=[
                        {
                            "node_id": "tg_field",
                            "block_id": "builtin:target_select_field",
                            "params": {
                                "location_self": "0",
                                "location_opp": "LOCATION_ONFIELD",
                                "min_count": 1,
                                "max_count": 1,
                                "category": "CATEGORY_DESTROY",
                            },
                        }
                    ],
                    operations=[
                        {
                            "block_id": "builtin:psct_conjunction",
                            "params": {"kind": "and_if_you_do"},
                            "first_steps": [
                                {"block_id": "builtin:act_destroy_targets", "params": {}}
                            ],
                            "next_steps": [
                                {
                                    "block_id": "builtin:act_draw_cards",
                                    "params": {"player": "tp", "count": 1},
                                }
                            ],
                        },
                        {"block_id": "builtin:chain_limit_neither_respond", "params": {}},
                    ],
                ),
                EffectGraph(
                    effect_id="e3",
                    description_index=1,
                    category="quick",
                    range="LOCATION_MZONE",
                    opt="hard",
                    event_code="EVENT_CHAINING",
                    conditions=[
                        {
                            "block_id": "builtin:cond_chain_is_monster_spell_trap",
                            "params": {
                                "active_type": "TYPE_SPELL|TYPE_TRAP",
                                "opponent_only": True,
                            },
                        }
                    ],
                    costs=[
                        {"block_id": "builtin:cost_detach_xyz", "params": {"count": 1}}
                    ],
                    operations=[
                        {
                            "block_id": "builtin:act_negate_activation_and_destroy",
                            "params": {"destroy": True},
                        }
                    ],
                ),
            ],
        )

        self.assertEqual(validate_program(prog), [])
        lua_1, _ = compile_program_to_lua(prog, block_registry=registry)
        self.assertEqual(validate_lua_syntax(lua_1), [])
        self.assertIn("Xyz.AddProcedure(c,nil,4,2)", lua_1)
        self.assertIn("EFFECT_INDESTRUCTABLE_BATTLE", lua_1)
        self.assertIn("c:IsAttribute(ATTRIBUTE_EARTH) and c:IsRace(RACE_WARRIOR) and c:IsLevelBelow(4)", lua_1)
        self.assertIn("Duel.SetChainLimit(aux.FALSE)", lua_1)
        self.assertIn("Duel.NegateActivation(ev)", lua_1)

        res_1 = verify_card_in_engine(card_data, lua_1)
        self.assertTrue(res_1["ok"], res_1["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res_1["engine_tested"])
            self.assertGreater(res_1["trace_events"], 0)

        parsed = parse_lua_to_program(
            lua_1,
            passcode=passcode,
            name="Terra Rank-4 Sentinel",
            block_registry=registry,
        )
        self.assertEqual(validate_program(parsed), [])
        self.assertNotIn("builtin:raw_lua", parsed["blocks_used"])
        for eff in parsed["effects"]:
            self.assertEqual(eff.get("raw_lua", ""), "", f"Unexpected raw_lua in {eff['effect_id']}")

        expected_blocks = {
            "builtin:proc_xyz_attach",
            "builtin:mod_cannot_destroy_battle",
            "builtin:cost_detach_xyz",
            "builtin:target_select_field",
            "builtin:psct_conjunction",
            "builtin:act_destroy_targets",
            "builtin:act_draw_cards",
            "builtin:chain_limit_neither_respond",
            "builtin:cond_chain_is_monster_spell_trap",
            "builtin:act_negate_activation_and_destroy",
        }
        self.assertTrue(expected_blocks.issubset(set(parsed["blocks_used"])))

        e2 = next(e for e in parsed["effects"] if e["effect_id"] == "e2")
        tg_step = next(t for t in e2["targets"] if t["block_id"] == "builtin:target_select_field")
        fp = tg_step["params"]["filter_pipeline"]
        self.assertEqual(fp["attribute"], "ATTRIBUTE_EARTH")
        self.assertEqual(fp["race"], "RACE_WARRIOR")
        self.assertEqual(fp["max_level"], 4)

        lua_2, _ = compile_program_to_lua(parsed, block_registry=registry)
        self.assertEqual(validate_lua_syntax(lua_2), [])
        res_2 = verify_card_in_engine(card_data, lua_2)
        self.assertTrue(res_2["ok"], res_2["errors"])
        if _has_ocg_bridge():
            self.assertTrue(res_2["engine_tested"])
            self.assertGreater(res_2["trace_events"], 0)

    def test_official_cardscripts_bidirectional_preset_extraction(self) -> None:
        official_dir = ROES_ROOT / "vendor" / "CardScripts" / "official"
        if not official_dir.is_dir():
            self.skipTest("Official CardScripts directory not present")

        registry = BlockRegistry()
        benchmarks = [
            (32807846, "Reinforcement of the Army", TYPE_SPELL),
            (53129443, "Dark Hole", TYPE_SPELL),
            (44095762, "Mirror Force", TYPE_TRAP),
            (5318639, "Mystical Space Typhoon", TYPE_SPELL | _TYPE_QUICKPLAY),
            (83764718, "Monster Reborn", TYPE_SPELL),
            (41420027, "Solemn Judgment", TYPE_TRAP | _TYPE_COUNTER),
        ]

        for passcode, name, card_type in benchmarks:
            script_path = official_dir / f"c{passcode}.lua"
            if not script_path.is_file():
                self.skipTest(f"Missing official script {script_path.name}")
            lua_src = script_path.read_text(encoding="utf-8")

            parsed = parse_lua_to_program(
                lua_src,
                passcode=passcode,
                name=name,
                block_registry=registry,
            )
            self.assertEqual(validate_program(parsed), [], f"Invalid program for {name}")
            self.assertNotIn(
                "builtin:raw_lua",
                parsed["blocks_used"],
                f"Unexpected raw_lua in {name}: {parsed}",
            )
            for eff in parsed["effects"]:
                self.assertEqual(eff.get("raw_lua", ""), "", f"raw_lua set on {name} {eff['effect_id']}")

            if passcode == 32807846:  # ROTA
                self.assertIn("builtin:act_search_deck_to_hand", parsed["blocks_used"])
                op_params = parsed["effects"][0]["operations"][0]["params"]
                self.assertEqual(op_params["filter_pipeline"]["race"], "RACE_WARRIOR")
                self.assertEqual(op_params["filter_pipeline"]["max_level"], 4)
            elif passcode == 53129443:  # Dark Hole
                self.assertIn("builtin:target_all_matching", parsed["blocks_used"])
                self.assertIn("builtin:act_destroy_targets", parsed["blocks_used"])
            elif passcode == 44095762:  # Mirror Force
                self.assertEqual(parsed["effects"][0]["event_code"], "EVENT_ATTACK_ANNOUNCE")
                self.assertIn("builtin:cond_turn_player", parsed["blocks_used"])
                self.assertIn("builtin:target_all_matching", parsed["blocks_used"])
                self.assertIn("builtin:act_destroy_targets", parsed["blocks_used"])
            elif passcode == 5318639:  # MST
                self.assertIn("builtin:target_select_field", parsed["blocks_used"])
                self.assertIn("builtin:act_destroy_targets", parsed["blocks_used"])
            elif passcode == 83764718:  # Monster Reborn
                self.assertIn("builtin:target_select_gy", parsed["blocks_used"])
                self.assertIn("builtin:act_special_summon", parsed["blocks_used"])
            elif passcode == 41420027:  # Solemn Judgment
                self.assertEqual(len(parsed["effects"]), 4)
                events = [e.get("event_code") for e in parsed["effects"]]
                self.assertEqual(
                    events,
                    ["EVENT_SUMMON", "EVENT_FLIP_SUMMON", "EVENT_SPSUMMON", "EVENT_CHAINING"],
                )
                for eff in parsed["effects"][:3]:
                    self.assertEqual(eff["costs"][0]["block_id"], "builtin:cost_pay_half_lp")
                    self.assertEqual(eff["operations"][0]["block_id"], "builtin:act_negate_summon")
                    self.assertTrue(eff["operations"][0]["params"].get("destroy"))
                e4 = parsed["effects"][3]
                self.assertEqual(e4["costs"][0]["block_id"], "builtin:cost_pay_half_lp")
                self.assertEqual(
                    e4["operations"][0]["block_id"],
                    "builtin:act_negate_activation_and_destroy",
                )
                self.assertTrue(e4["operations"][0]["params"].get("destroy"))

            recompiled, _ = compile_program_to_lua(parsed, block_registry=registry)
            self.assertEqual(validate_lua_syntax(recompiled), [], f"Lua syntax error on {name}")

            res = verify_card_in_engine(
                {
                    "passcode": passcode,
                    "name": name,
                    "type": card_type,
                    "level": 0,
                    "atk": 0,
                    "def": 0,
                    "race": 0,
                    "attribute": 0,
                },
                recompiled,
            )
            self.assertTrue(res["ok"], f"{name} failed ocgcore check: {res['errors']}")
            if _has_ocg_bridge():
                self.assertTrue(res["engine_tested"])

    def test_psct_bidirectional_vanilla_cards_and_pendulum_custom_vocab(self) -> None:
        registry = BlockRegistry()

        vanilla_cases = [
            (
                "ROTA",
                "Add 1 Level 4 or lower Warrior monster from your Deck to your hand.",
                "Spell",
                {"builtin:act_search_deck_to_hand"},
            ),
            (
                "Dark Hole",
                "Destroy all monsters on the field.",
                "Spell",
                {"builtin:target_all_matching", "builtin:act_destroy_targets"},
            ),
            (
                "MST",
                "Target 1 Spell/Trap on the field; destroy that target.",
                "Spell",
                {"builtin:target_select_field", "builtin:act_destroy_targets"},
            ),
            (
                "Solemn Judgment",
                "When a monster(s) would be Summoned, OR a Spell/Trap Card is activated: Pay half your LP; negate the Summon or activation, and if you do, destroy that card.",
                "Trap",
                {
                    "builtin:cond_chain_is_monster_spell_trap",
                    "builtin:cost_pay_half_lp",
                    "builtin:act_negate_activation_and_destroy",
                },
            ),
            (
                "Continuous Protections",
                "Cannot be destroyed by battle. Cannot be destroyed by your opponent's card effects. Cannot be targeted by your opponent's card effects.",
                "Monster",
                {
                    "builtin:mod_cannot_destroy_battle",
                    "builtin:mod_cannot_destroy_effect",
                    "builtin:mod_cannot_target_effect",
                },
            ),
        ]

        for idx, (name, psct, hint, expected_blocks) in enumerate(vanilla_cases):
            passcode = 990900200 + idx
            parsed = psct_to_blocks(
                psct,
                passcode=passcode,
                name=name,
                card_type_hint=hint,
                block_registry=registry,
            )
            self.assertEqual(parsed["fallback_count"], 0, f"Unexpected fallback for {name}: {parsed['highlights']}")
            self.assertEqual(parsed["highlights"], [])
            self.assertEqual(validate_program(parsed["program"]), [])
            self.assertTrue(expected_blocks.issubset(set(parsed["program"]["blocks_used"])))

            rendered = blocks_to_psct(parsed["program"], block_registry=registry)
            self.assertTrue(rendered["ok"])

            sync_p = sync_three_way(
                "psct",
                psct,
                passcode=passcode,
                name=name,
                card_type_hint=hint,
                block_registry=registry,
            )
            self.assertEqual(sync_p["fallback_count"], 0)
            self.assertEqual(validate_program(sync_p["program"]), [])
            self.assertEqual(validate_lua_syntax(sync_p["lua"]), [])

            sync_v = sync_three_way(
                "visual",
                sync_p["program"],
                passcode=passcode,
                name=name,
                card_type_hint=hint,
                block_registry=registry,
            )
            self.assertEqual(sync_v["fallback_count"], 0)
            self.assertEqual(validate_lua_syntax(sync_v["lua"]), [])

            sync_l = sync_three_way(
                "lua",
                sync_v["lua"],
                passcode=passcode,
                name=name,
                card_type_hint=hint,
                block_registry=registry,
            )
            self.assertEqual(validate_program(sync_l["program"]), [])
            self.assertNotIn("builtin:raw_lua", sync_l["program"]["blocks_used"])

        # Pendulum + ROES custom vocabulary (Undying + Seal)
        if registry.get("lucas-buckley/roes:undying") and registry.get("lucas-buckley/roes:seal"):
            pend_psct = (
                "[ Pendulum Effect ]\n"
                "Once per turn: You can target 1 monster your opponent controls; seal that target.\n"
                "----------------------------------------\n"
                "[ Monster Effect ]\n"
                "Undying (Standby Phase of the turn after next). This effect and its activation cannot be negated.\n"
                "Once per turn: You can discard 1 card; add 1 DARK monster from your Deck to your hand."
            )
            pend_parsed = psct_to_blocks(
                pend_psct,
                passcode=990900250,
                name="Eternal Seal Pendulum",
                card_type_hint="Monster",
                block_registry=registry,
            )
            self.assertEqual(pend_parsed["fallback_count"], 0, pend_parsed["highlights"])
            self.assertEqual(validate_program(pend_parsed["program"]), [])
            used = set(pend_parsed["program"]["blocks_used"])
            self.assertIn("lucas-buckley/roes:seal", used)
            self.assertIn("lucas-buckley/roes:undying", used)
            self.assertIn("builtin:cost_discard", used)
            self.assertIn("builtin:act_search_deck_to_hand", used)

            pend_b2p = blocks_to_psct(pend_parsed["program"], block_registry=registry)
            self.assertIn("[ Pendulum Effect ]", pend_b2p["psct_text"])
            self.assertIn("[ Monster Effect ]", pend_b2p["psct_text"])
            self.assertIn("seal", pend_b2p["pendulum_psct"].lower())
            self.assertIn("Undying", pend_b2p["monster_psct"])

            pend_sync = sync_three_way(
                "psct",
                pend_psct,
                passcode=990900250,
                name="Eternal Seal Pendulum",
                card_type_hint="Monster",
                block_registry=registry,
            )
            self.assertEqual(pend_sync["fallback_count"], 0)
            self.assertEqual(validate_lua_syntax(pend_sync["lua"]), [])
            self.assertIn("ROES.Seal(", pend_sync["lua"])
            self.assertIn("ROES.RegisterUndying(", pend_sync["lua"])

    def test_unparsed_psct_creates_highlighted_in_place_fallback_preserving_position(self) -> None:
        registry = BlockRegistry()
        psct_text = (
            "During your Main Phase: You can pay 500 LP; "
            "banish the top 3 cards of your opponent's Deck face-down until the End of your next Standby Phase, "
            "then draw 1 card."
        )
        unparsed_clause = (
            "banish the top 3 cards of your opponent's Deck face-down until the End of your next Standby Phase"
        )

        parsed = psct_to_blocks(
            psct_text,
            passcode=990900300,
            name="Chrono Exile",
            card_type_hint="Monster",
            block_registry=registry,
        )
        self.assertEqual(parsed["fallback_count"], 1)
        self.assertEqual(validate_program(parsed["program"]), [])

        eff = parsed["program"]["effects"][0]
        self.assertEqual([c["block_id"] for c in eff["conditions"]], ["builtin:cond_phase_main"])
        self.assertEqual([c["block_id"] for c in eff["costs"]], ["builtin:cost_pay_lp"])
        self.assertEqual(eff["costs"][0]["params"]["amount"], 500)

        op_ids = [op["block_id"] for op in eff["operations"]]
        self.assertEqual(op_ids, ["builtin:psct_fallback", "builtin:act_draw_cards"])
        self.assertLess(
            op_ids.index("builtin:psct_fallback"),
            op_ids.index("builtin:act_draw_cards"),
        )
        self.assertEqual(eff["operations"][0]["params"]["text"], unparsed_clause)

        highlights = parsed["highlights"]
        self.assertEqual(len(highlights), 1)
        hl = highlights[0]
        self.assertEqual(hl["lane"], "operations")
        self.assertEqual(psct_text[hl["start"] : hl["end"]], unparsed_clause)
        self.assertTrue(hl["suggested"])
        self.assertIn("builtin:act_banish_targets", hl["suggested"])

        rendered = blocks_to_psct(parsed["program"], block_registry=registry)
        self.assertEqual(rendered["psct_text"], psct_text)
        self.assertIn(f"pay 500 LP; {unparsed_clause}, then draw 1 card.", rendered["psct_text"])

        synced = sync_three_way(
            "psct",
            psct_text,
            passcode=990900300,
            name="Chrono Exile",
            card_type_hint="Monster",
            block_registry=registry,
        )
        self.assertEqual(synced["fallback_count"], 1)
        self.assertEqual(validate_lua_syntax(synced["lua"]), [])
        self.assertIn(unparsed_clause, synced["lua"])


if __name__ == "__main__":
    unittest.main()
