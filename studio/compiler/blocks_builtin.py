"""Built-in visual block palette and pack-discoverable BlockRegistry."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from studio.core.paths import PACKS_DIR_REL, REPO_ROOT, ROES_ROOT
from studio.core.schemas import (
    BLOCK_CATEGORIES,
    BLOCK_SCHEMA_VERSION,
    BLOCK_SHAPES,
    validate_block_descriptor,
)


@dataclass
class BlockDefinition:
    """Descriptor for either a built-in or pack-published Studio block."""

    block_id: str
    short_id: str
    name: str
    category: str
    shape: str
    inputs: list[dict[str, Any]] = field(default_factory=list)
    branches: list[dict[str, Any]] = field(default_factory=list)
    lua_template: str = ""
    helper_module: str | None = None
    helper_lua: str | None = None
    reverse_patterns: list[Any] = field(default_factory=list)
    derived_from: Any = None
    source_pack: str = "builtin"
    defaults: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    schema_version: int = BLOCK_SCHEMA_VERSION
    psct_template: str = ""
    color: str = ""

    def to_descriptor_dict(self) -> dict[str, Any]:
        """Serialize as a schema-valid block descriptor dict."""
        desc_id = self.short_id if self.block_id.startswith("builtin:") else self.block_id
        if ":" in desc_id:
            desc_id = desc_id.split(":", 1)[1]
        schema_category = (
            self.category if self.category in BLOCK_CATEGORIES else "custom_mechanic"
        )
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "block_id": desc_id,
            "name": self.name,
            "category": schema_category,
            "shape": self.shape,
            "inputs": list(self.inputs),
            "branches": list(self.branches),
            "lua_template": self.lua_template or "-- builtin",
        }
        if schema_category != self.category:
            out["semantic_category"] = self.category
        if self.psct_template:
            out["psct_template"] = self.psct_template
        if self.color:
            out["color"] = self.color
        if self.helper_module:
            out["helper_module"] = self.helper_module
        if self.helper_lua is not None:
            out["helper_lua"] = self.helper_lua
        if self.reverse_patterns:
            out["reverse_patterns"] = list(self.reverse_patterns)
        if self.derived_from is not None:
            out["derived_from"] = self.derived_from
        out["source_pack"] = self.source_pack
        return out


def _b(
    short_id: str,
    name: str,
    category: str,
    shape: str,
    *,
    inputs: list[dict[str, Any]] | None = None,
    branches: list[dict[str, Any]] | None = None,
    lua_template: str = "",
    defaults: dict[str, Any] | None = None,
    helper_module: str | None = None,
    reverse_patterns: list[Any] | None = None,
    description: str = "",
    psct_template: str = "",
    color: str = "",
) -> BlockDefinition:
    assert (
        category in BLOCK_CATEGORIES or category == "fallback"
    ), f"Unknown block category: {category}"
    assert shape in BLOCK_SHAPES, f"Unknown block shape: {shape}"
    return BlockDefinition(
        block_id=f"builtin:{short_id}",
        short_id=short_id,
        name=name,
        category=category,
        shape=shape,
        inputs=inputs or [],
        branches=branches or [],
        lua_template=lua_template,
        helper_module=helper_module,
        reverse_patterns=reverse_patterns or [],
        source_pack="builtin",
        defaults=defaults or {},
        description=description,
        psct_template=psct_template,
        color=color,
    )


BUILTIN_BLOCKS: tuple[BlockDefinition, ...] = (
    # --- Existing Triggers / Frameworks ---
    _b(
        "ignition",
        "Ignition Effect",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "opt", "type": "opt_mode", "default": "soft"},
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="e:SetType(EFFECT_TYPE_IGNITION)\ne:SetRange({range})",
        defaults={"range": "LOCATION_MZONE", "opt": "soft", "count": 1},
        psct_template="Once per turn: ",
        description="Main Phase ignition effect.",
    ),
    _b(
        "spell_activate",
        "Spell Activation",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "event_code", "type": "event", "default": "EVENT_FREE_CHAIN"},
            {"name": "opt", "type": "opt_mode", "default": "hard"},
        ],
        lua_template="e:SetType(EFFECT_TYPE_ACTIVATE)\ne:SetCode({event_code})",
        defaults={"event_code": "EVENT_FREE_CHAIN", "opt": "hard", "count": 1},
        psct_template="Activate this card: ",
        description="Standard Spell Card activation effect.",
    ),
    _b(
        "trap_activate",
        "Trap Activation",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "event_code", "type": "event", "default": "EVENT_FREE_CHAIN"},
            {"name": "opt", "type": "opt_mode", "default": "hard"},
        ],
        lua_template="e:SetType(EFFECT_TYPE_ACTIVATE)\ne:SetCode({event_code})",
        defaults={"event_code": "EVENT_FREE_CHAIN", "opt": "hard", "count": 1},
        psct_template="Activate this Trap Card: ",
        description="Standard Trap Card activation effect.",
    ),
    _b(
        "quick_effect",
        "Quick Effect",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "event_code", "type": "event", "default": "EVENT_FREE_CHAIN"},
            {"name": "opt", "type": "opt_mode", "default": "hard"},
        ],
        lua_template="e:SetType(EFFECT_TYPE_QUICK_O)\ne:SetCode({event_code})\ne:SetRange({range})",
        defaults={"range": "LOCATION_MZONE", "event_code": "EVENT_FREE_CHAIN", "opt": "hard", "count": 1},
        psct_template="(Quick Effect): ",
        description="Quick Effect (Spell Speed 2).",
    ),
    _b(
        "on_summon_trigger",
        "On Summon Trigger",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "event_code", "type": "event", "default": "EVENT_SUMMON_SUCCESS"},
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template="e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\ne:SetProperty(EFFECT_FLAG_DELAY)\ne:SetCode({event_code})",
        defaults={"event_code": "EVENT_SUMMON_SUCCESS", "optional": True},
        psct_template="If this card is Normal or Special Summoned: ",
        description="Triggers when this card is Normal or Special Summoned.",
    ),
    _b(
        "continuous_aura",
        "Continuous Effect",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_FIELD"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "code", "type": "effect_code", "default": "EFFECT_UPDATE_ATTACK"},
        ],
        lua_template="e:SetType({scope})\ne:SetRange({range})\ne:SetCode({code})",
        defaults={"scope": "EFFECT_TYPE_FIELD", "range": "LOCATION_MZONE", "code": "EFFECT_UPDATE_ATTACK"},
        psct_template="While this card is face-up on the field, ",
        description="Continuous single or field aura effect.",
    ),
    _b(
        "pendulum_activate",
        "Pendulum Ignition",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_PZONE"},
            {"name": "opt", "type": "opt_mode", "default": "soft"},
        ],
        lua_template="e:SetType(EFFECT_TYPE_IGNITION)\ne:SetRange(LOCATION_PZONE)",
        defaults={"range": "LOCATION_PZONE", "opt": "soft", "count": 1},
        psct_template="Once per turn, in your Pendulum Zone: ",
        description="Pendulum Zone ignition effect.",
    ),
    _b(
        "attack_pos_only",
        "Attack Position Only",
        "modifier",
        "linear_block",
        inputs=[],
        lua_template="ROES.RegisterAttackPositionOnly(c)",
        helper_module="roes_lib.lua",
        reverse_patterns=[r"ROES\.RegisterAttackPositionOnly\(\s*c\s*\)"],
        psct_template="This card can only exist in face-up Attack Position.",
        description="Monster can only exist in face-up Attack Position.",
    ),
    # --- Existing Conditions ---
    _b(
        "cond_control_name",
        "Control Named Card",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "card_code", "type": "card_code", "default": "0"},
            {"name": "negate", "type": "bool", "default": False},
        ],
        lua_template="Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsCode,{card_code}),tp,LOCATION_ONFIELD,0,1,nil)",
        defaults={"card_code": "0", "negate": False},
        psct_template="if you control {card_code}",
        description="Checks whether controller controls a face-up card with the given passcode/constant.",
    ),
    _b(
        "cond_phase_main",
        "During Main Phase",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.IsMainPhase()",
        psct_template="during the Main Phase",
        description="True during Main Phase 1 or Main Phase 2.",
    ),
    _b(
        "cond_opponent_controls_more",
        "Opponent Controls More Monsters",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.GetFieldGroupCount(tp,0,LOCATION_MZONE)>Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)",
        psct_template="if your opponent controls more monsters than you do",
        description="True when opponent controls strictly more monsters than you.",
    ),
    _b(
        "cond_lp_below",
        "LP Below Threshold",
        "condition",
        "condition_pill",
        inputs=[{"name": "lp", "type": "int", "default": 4000}],
        lua_template="Duel.GetLP(tp)<{lp}",
        defaults={"lp": 4000},
        psct_template="if your LP is lower than {lp}",
        description="True when controller LP is strictly below the threshold.",
    ),
    _b(
        "cond_turn_player",
        "Turn Player Check",
        "condition",
        "condition_pill",
        inputs=[{"name": "owner", "type": "player", "default": "tp"}],
        lua_template="Duel.GetTurnPlayer()=={owner}",
        defaults={"owner": "tp"},
        psct_template="during {owner}'s turn",
        description="True when the specified player is the turn player.",
    ),
    _b(
        "cond_custom_lua",
        "Custom Condition Lua",
        "condition",
        "condition_pill",
        inputs=[{"name": "code", "type": "lua_expr", "default": "true"}],
        lua_template="{code}",
        defaults={"code": "true"},
        psct_template="if ({code})",
        description="Inline Lua boolean expression for a condition.",
    ),
    # --- Existing Costs ---
    _b(
        "cost_pay_lp",
        "Pay LP",
        "cost",
        "linear_block",
        inputs=[{"name": "amount", "type": "int", "default": 1000}],
        lua_template="Duel.PayLPCost(tp,{amount})",
        defaults={"amount": 1000},
        psct_template="pay {amount} LP",
        description="Pay a fixed amount of LP as cost.",
    ),
    _b(
        "cost_discard",
        "Discard Cards",
        "cost",
        "linear_block",
        inputs=[{"name": "count", "type": "int", "default": 1}],
        lua_template="Duel.DiscardHand(tp,Card.IsDiscardable,{count},{count},REASON_COST|REASON_DISCARD)",
        defaults={"count": 1},
        psct_template="discard {count} card(s)",
        description="Discard cards from hand as cost.",
    ),
    _b(
        "cost_tribute_self",
        "Tribute This Card",
        "cost",
        "linear_block",
        inputs=[],
        lua_template="Duel.Release(e:GetHandler(),REASON_COST)",
        psct_template="Tribute this card",
        description="Tribute this card as cost.",
    ),
    _b(
        "cost_banish_gy",
        "Banish from GY as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsAbleToRemoveAsCost"},
        ],
        lua_template="Duel.Remove(g,POS_FACEUP,REASON_COST)",
        defaults={"count": 1, "filter_expr": "Card.IsAbleToRemoveAsCost"},
        psct_template="banish {count} card(s) from your GY",
        description="Banish card(s) from your GY as cost.",
    ),
    _b(
        "cost_banish_self",
        "Banish This Card as Cost",
        "cost",
        "linear_block",
        inputs=[],
        lua_template="Duel.Remove(e:GetHandler(),POS_FACEUP,REASON_COST)",
        psct_template="banish this card",
        description="Banish this card from its current zone as cost.",
    ),
    # --- Existing Targets & Actions ---
    _b(
        "target_card",
        "Target Card(s) on Field/GY",
        "target",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "0"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "category", "type": "category", "default": "CATEGORY_DESTROY"},
        ],
        lua_template="Duel.SelectTarget(tp,aux.TRUE,tp,{location_self},{location_opp},{min_count},{max_count},nil)",
        defaults={
            "location_self": "0",
            "location_opp": "LOCATION_ONFIELD",
            "min_count": 1,
            "max_count": 1,
            "category": "CATEGORY_DESTROY",
        },
        psct_template="target {min_count} card(s) on the field or GY",
        description="Selects target card(s) on the field or GY during targeting.",
    ),
    _b(
        "act_search_deck_to_hand",
        "Search Deck to Hand",
        "action",
        "linear_block",
        inputs=[
            {"name": "location", "type": "location", "default": "LOCATION_DECK"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "card_code", "type": "card_code", "default": ""},
            {"name": "setcode", "type": "setcode", "default": ""},
            {"name": "card_type", "type": "card_type", "default": ""},
        ],
        lua_template="Duel.SendtoHand(g,nil,REASON_EFFECT)\nDuel.ConfirmCards(1-tp,g)",
        defaults={"location": "LOCATION_DECK", "count": 1, "card_code": "", "setcode": "", "card_type": ""},
        psct_template="add {count} matching card(s) from your Deck to your hand",
        description="Search Deck (or Deck/GY) and add matching card(s) to hand.",
    ),
    _b(
        "act_special_summon",
        "Special Summon Card",
        "action",
        "linear_block",
        inputs=[
            {"name": "location", "type": "location", "default": "LOCATION_HAND|LOCATION_GRAVE"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "card_code", "type": "card_code", "default": ""},
            {"name": "ignore_cond", "type": "bool", "default": False},
        ],
        lua_template="Duel.SpecialSummon(g,0,tp,tp,{ignore_cond},false,POS_FACEUP)",
        defaults={"location": "LOCATION_HAND|LOCATION_GRAVE", "count": 1, "card_code": "", "ignore_cond": False},
        psct_template="Special Summon {count} matching monster(s) from {location}",
        description="Special Summon a matching card from hand, Deck, or GY.",
    ),
    _b(
        "act_draw_cards",
        "Draw Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.Draw({player},{count},REASON_EFFECT)",
        defaults={"player": "tp", "count": 1},
        psct_template="{player} draws {count} card(s)",
        description="Controller (or opponent) draws N cards.",
    ),
    _b(
        "act_destroy_targets",
        "Destroy Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "0"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.Destroy(g,REASON_EFFECT)",
        defaults={"location_self": "0", "location_opp": "LOCATION_ONFIELD", "count": 1},
        psct_template="destroy {count} card(s)",
        description="Destroy target or selected matching card(s).",
    ),
    _b(
        "act_banish_targets",
        "Banish Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "0"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD|LOCATION_GRAVE"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
        ],
        lua_template="Duel.Remove(g,{position},REASON_EFFECT)",
        defaults={
            "location_self": "0",
            "location_opp": "LOCATION_ONFIELD|LOCATION_GRAVE",
            "count": 1,
            "position": "POS_FACEUP",
        },
        psct_template="banish {count} card(s)",
        description="Banish selected or targeted card(s).",
    ),
    _b(
        "act_send_to_gy",
        "Send Cards to GY",
        "action",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_DECK"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.SendtoGrave(g,REASON_EFFECT)",
        defaults={"location_self": "LOCATION_DECK", "location_opp": "0", "count": 1},
        psct_template="send {count} matching card(s) to the GY",
        description="Send selected card(s) to the GY.",
    ),
    _b(
        "act_gain_lp",
        "Gain LP",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "amount", "type": "int", "default": 1000},
        ],
        lua_template="Duel.Recover({player},{amount},REASON_EFFECT)",
        defaults={"player": "tp", "amount": 1000},
        psct_template="{player} gains {amount} LP",
        description="Gain LP via card effect.",
    ),
    _b(
        "act_damage_opponent",
        "Inflict Effect Damage",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "1-tp"},
            {"name": "amount", "type": "int", "default": 500},
        ],
        lua_template="Duel.Damage({player},{amount},REASON_EFFECT)",
        defaults={"player": "1-tp", "amount": 500},
        psct_template="inflict {amount} damage to {player}",
        description="Inflict effect damage to opponent.",
    ),
    _b(
        "act_add_counter",
        "Place Counter(s)",
        "action",
        "linear_block",
        inputs=[
            {"name": "counter_id", "type": "hex", "default": "0x1e00"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template="{target}:AddCounter({counter_id},{count})",
        defaults={"counter_id": "0x1e00", "count": 1, "target": "e:GetHandler()"},
        psct_template="place {count} Counter(s) on that card",
        description="Place counter(s) on this card or a selected card.",
    ),
    _b(
        "act_apply_atk_boost",
        "Apply ATK Boost",
        "action",
        "linear_block",
        inputs=[
            {"name": "amount", "type": "int", "default": 500},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT|RESETS_STANDARD_DISABLE|RESET_PHASE|PHASE_END"},
        ],
        lua_template="e1:SetCode(EFFECT_UPDATE_ATTACK)\ne1:SetValue({amount})",
        defaults={"amount": 500, "reset": "RESET_EVENT|RESETS_STANDARD_DISABLE|RESET_PHASE|PHASE_END"},
        psct_template="gains {amount} ATK",
        description="Modify a monster's ATK until reset.",
    ),
    # --- Existing Branching, Loops & Escape Hatch ---
    _b(
        "branch_if",
        "If / Then / Else Branch",
        "branch",
        "branch_node",
        inputs=[{"name": "condition_socket", "type": "bool_expr"}],
        branches=[{"name": "then_steps"}, {"name": "else_steps"}],
        lua_template="if {condition} then\n{then_body}\nelse\n{else_body}\nend",
        psct_template="If {condition}, {then_steps}; otherwise {else_steps}",
        description="Conditional execution branch with true/false sockets.",
    ),
    _b(
        "player_choice",
        "Player Choice (SelectOption)",
        "branch",
        "branch_node",
        inputs=[{"name": "options", "type": "list"}],
        branches=[{"name": "option_a"}, {"name": "option_b"}],
        lua_template="local op=Duel.SelectOption(tp,...)",
        psct_template="activate 1 of these effects",
        description="Prompts controller to choose between two or more effect branches.",
    ),
    _b(
        "for_each_matching",
        "For Each Matching Card",
        "branch",
        "branch_node",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsFaceup"},
        ],
        branches=[{"name": "steps"}],
        lua_template="for tc in aux.Next(g) do\n{body}\nend",
        defaults={"location_self": "LOCATION_MZONE", "location_opp": "0", "filter_expr": "Card.IsFaceup"},
        psct_template="for each matching card, {steps}",
        description="Iterates over every card matching a filter in the specified zones.",
    ),
    _b(
        "raw_lua",
        "Custom Lua Escape Hatch",
        "custom_mechanic",
        "linear_block",
        inputs=[{"name": "code", "type": "lua_block", "default": ""}],
        lua_template="{code}",
        defaults={"code": ""},
        psct_template="[Custom effect logic]",
        description="Raw YGOPro Lua snippet preserved verbatim across round-trips.",
    ),
    # --- Existing Data / Value Expressions ---
    _b(
        "expr_card_atk",
        "Card ATK Expression",
        "expression",
        "value_expr",
        inputs=[{"name": "target", "type": "card_ref", "default": "e:GetHandler()"}],
        lua_template="{target}:GetAttack()",
        defaults={"target": "e:GetHandler()"},
        psct_template="that monster's ATK",
        description="Evaluates current ATK of a card.",
    ),
    _b(
        "expr_higher_atk_than",
        "Compare Higher ATK",
        "expression",
        "value_expr",
        inputs=[
            {"name": "lhs", "type": "int_expr", "default": "c:GetAttack()"},
            {"name": "rhs", "type": "int_expr", "default": "2000"},
        ],
        lua_template="({lhs}>{rhs})",
        defaults={"lhs": "c:GetAttack()", "rhs": "2000"},
        psct_template="ATK higher than {rhs}",
        description="Returns true if left-hand ATK expression is greater than right-hand.",
    ),
    _b(
        "atk_of_card",
        "ATK of Card",
        "expression",
        "value_expr",
        inputs=[{"name": "target", "type": "card_ref", "default": "e:GetHandler()"}],
        lua_template="{target}:GetAttack()",
        defaults={"target": "e:GetHandler()"},
        psct_template="the ATK of that monster",
        description="Reads current ATK of a card socket.",
    ),
    _b(
        "count_matching",
        "Count Matching Cards",
        "expression",
        "value_expr",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsFaceup"},
        ],
        lua_template="Duel.GetMatchingGroupCount({filter_expr},tp,{location_self},{location_opp},nil)",
        defaults={"location_self": "LOCATION_ONFIELD", "location_opp": "0", "filter_expr": "Card.IsFaceup"},
        psct_template="the number of matching cards",
        description="Counts matching cards in the specified zones.",
    ),
    _b(
        "setcode_ref",
        "Setcode Reference",
        "expression",
        "value_expr",
        inputs=[{"name": "setcode", "type": "hex", "default": "0x0e00"}],
        lua_template="{setcode}",
        defaults={"setcode": "0x0e00"},
        psct_template="archetype {setcode}",
        description="Archetype setcode constant expression.",
    ),
    _b(
        "constant",
        "Constant Value",
        "expression",
        "value_expr",
        inputs=[{"name": "value", "type": "any", "default": 0}],
        lua_template="{value}",
        defaults={"value": 0},
        psct_template="{value}",
        description="Literal numeric or Lua constant value.",
    ),
    # =========================================================================
    # Phase 2 Full Vanilla Yu-Gi-Oh! Preset Visual Block & Filter Library
    # =========================================================================
    # --- Summon Procedures & Extra Deck Mechanics ---
    _b(
        "proc_special_summon_hand",
        "Inherent Special Summon (Hand)",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "opt", "type": "opt_mode", "default": "hard"},
            {"name": "condition_expr", "type": "lua_expr", "default": "true"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD)\n"
            "e:SetCode(EFFECT_SPSUMMON_PROC)\n"
            "e:SetProperty(EFFECT_FLAG_UNCOPYABLE)\n"
            "e:SetRange(LOCATION_HAND)"
        ),
        defaults={"position": "POS_FACEUP", "opt": "hard", "condition_expr": "true"},
        psct_template="You can Special Summon this card (from your hand)",
        description="Inherent Special Summon procedure from the hand (non-activated).",
    ),
    _b(
        "proc_must_spsummon",
        "Must Be Special Summoned",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "first_only", "type": "bool", "default": False},
            {"name": "condition_fn", "type": "lua_expr", "default": "aux.FALSE"},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "local e0=Effect.CreateEffect(c)\n"
            "e0:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)\n"
            "e0:SetType(EFFECT_TYPE_SINGLE)\n"
            "e0:SetCode(EFFECT_SPSUMMON_CONDITION)\n"
            "e0:SetValue({condition_fn})\n"
            "c:RegisterEffect(e0)"
        ),
        defaults={"first_only": False, "condition_fn": "aux.FALSE"},
        psct_template="Must be Special Summoned (and cannot be Special Summoned by other ways).",
        description="Sets revive limit and Special Summon restriction (Nomi / Semi-Nomi).",
    ),
    _b(
        "proc_fusion_summon",
        "Fusion Material Procedure",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "material_filter", "type": "lua_expr", "default": "aux.FilterBoolFunctionEx(Card.IsType,TYPE_MONSTER)"},
            {"name": "material_count", "type": "int", "default": 2},
            {"name": "sub", "type": "bool", "default": True},
            {"name": "insf", "type": "bool", "default": True},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Fusion.AddProcMixN(c,{sub},{insf},{material_filter},{material_count})"
        ),
        defaults={
            "material_filter": "aux.FilterBoolFunctionEx(Card.IsType,TYPE_MONSTER)",
            "material_count": 2,
            "sub": True,
            "insf": True,
        },
        psct_template="{material_count} monsters",
        description="Registers Fusion Monster material procedure.",
    ),
    _b(
        "proc_ritual_summon",
        "Ritual Summon Procedure",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "ritual_spell_code", "type": "card_code", "default": "0"},
            {"name": "level_exact", "type": "bool", "default": False},
        ],
        lua_template="c:EnableReviveLimit()",
        defaults={"ritual_spell_code": "0", "level_exact": False},
        psct_template="You can Ritual Summon this card with {ritual_spell_code}.",
        description="Marks monster as Ritual Summonable with a Ritual Spell.",
    ),
    _b(
        "proc_synchro_tuner",
        "Synchro Summon Procedure",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "tuner_filter", "type": "lua_expr", "default": "nil"},
            {"name": "tuner_min", "type": "int", "default": 1},
            {"name": "tuner_max", "type": "int", "default": 1},
            {"name": "nontuner_filter", "type": "lua_expr", "default": "aux.NonTuner(nil)"},
            {"name": "nontuner_min", "type": "int", "default": 1},
            {"name": "nontuner_max", "type": "int", "default": 99},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Synchro.AddProcedure(c,{tuner_filter},{tuner_min},{tuner_max},{nontuner_filter},{nontuner_min},{nontuner_max})"
        ),
        defaults={
            "tuner_filter": "nil",
            "tuner_min": 1,
            "tuner_max": 1,
            "nontuner_filter": "aux.NonTuner(nil)",
            "nontuner_min": 1,
            "nontuner_max": 99,
        },
        psct_template="1 Tuner + 1+ non-Tuner monsters",
        description="Registers Synchro Monster Tuner and non-Tuner material procedure.",
    ),
    _b(
        "proc_xyz_attach",
        "Xyz Summon Procedure",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "material_filter", "type": "lua_expr", "default": "nil"},
            {"name": "level", "type": "int", "default": 4},
            {"name": "material_count", "type": "int", "default": 2},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Xyz.AddProcedure(c,{material_filter},{level},{material_count})"
        ),
        defaults={"material_filter": "nil", "level": 4, "material_count": 2},
        psct_template="{material_count} Level {level} monsters",
        description="Registers Xyz Monster material procedure.",
    ),
    _b(
        "proc_link_summon",
        "Link Summon Procedure",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "material_filter", "type": "lua_expr", "default": "nil"},
            {"name": "min_count", "type": "int", "default": 2},
            {"name": "max_count", "type": "int", "default": 2},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Link.AddProcedure(c,{material_filter},{min_count},{max_count})"
        ),
        defaults={"material_filter": "nil", "min_count": 2, "max_count": 2},
        psct_template="{min_count}+ monsters",
        description="Registers Link Monster material procedure.",
    ),
    _b(
        "proc_pendulum_scales",
        "Pendulum Procedure",
        "trigger",
        "linear_block",
        inputs=[],
        lua_template="Pendulum.AddProcedure(c)",
        defaults={},
        psct_template="Pendulum Zone activation enabled.",
        description="Enables Pendulum Spell activation and Pendulum Summon mechanics.",
    ),
    # --- Activation & Trigger Frameworks ---
    _b(
        "trig_destroyed_battle_or_effect",
        "If Destroyed (Battle or Effect)",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": True},
            {"name": "reason", "type": "reason", "default": "REASON_BATTLE|REASON_EFFECT"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e:SetCode(EVENT_DESTROYED)"
        ),
        defaults={"optional": True, "reason": "REASON_BATTLE|REASON_EFFECT"},
        psct_template="If this card is destroyed by battle or card effect: ",
        description="Triggers when this card is destroyed by battle or card effect.",
    ),
    _b(
        "trig_sent_to_gy",
        "If Sent to the GY",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": True},
            {"name": "from_location", "type": "location", "default": "0"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e:SetCode(EVENT_TO_GRAVE)"
        ),
        defaults={"optional": True, "from_location": "0"},
        psct_template="If this card is sent to the GY: ",
        description="Triggers when this card is sent to the GY.",
    ),
    _b(
        "trig_banished",
        "If Banished",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e:SetCode(EVENT_REMOVE)"
        ),
        defaults={"optional": True},
        psct_template="If this card is banished: ",
        description="Triggers when this card is banished.",
    ),
    _b(
        "trig_leaves_field",
        "If Leaves the Field",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e:SetCode(EVENT_LEAVE_FIELD)"
        ),
        defaults={"optional": True},
        psct_template="If this face-up card leaves the field: ",
        description="Triggers when this card leaves the field.",
    ),
    _b(
        "trig_attack_declared",
        "When Attack Is Declared",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "self_only", "type": "bool", "default": False},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetCode(EVENT_ATTACK_ANNOUNCE)\n"
            "e:SetRange({range})"
        ),
        defaults={"range": "LOCATION_MZONE", "self_only": False},
        psct_template="When an attack is declared: ",
        description="Triggers on attack declaration.",
    ),
    _b(
        "trig_battle_damage",
        "When Inflicting Battle Damage",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetCode(EVENT_BATTLE_DAMAGE)"
        ),
        defaults={"optional": True},
        psct_template="When this card inflicts battle damage to your opponent: ",
        description="Triggers when this card inflicts battle damage.",
    ),
    _b(
        "trig_flip_summon",
        "When Flipped Face-Up",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "optional", "type": "bool", "default": False},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_F)\n"
            "e:SetCode(EVENT_FLIP)"
        ),
        defaults={"optional": False},
        psct_template="FLIP: ",
        description="Triggers when this card is flipped face-up (Flip effect).",
    ),
    _b(
        "trig_phase_start_end",
        "During Phase Start/End",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "phase", "type": "phase", "default": "PHASE_END"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetCode(EVENT_PHASE+{phase})\n"
            "e:SetRange({range})"
        ),
        defaults={"phase": "PHASE_END", "range": "LOCATION_MZONE", "optional": True},
        psct_template="Once per turn, during the {phase}: ",
        description="Triggers during a specific phase (Standby, Battle, End Phase).",
    ),
    _b(
        "trig_card_drawn",
        "If Card(s) Are Drawn",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "optional", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)\n"
            "e:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e:SetCode(EVENT_DRAW)\n"
            "e:SetRange({range})"
        ),
        defaults={"range": "LOCATION_MZONE", "optional": True},
        psct_template="If a card(s) is drawn: ",
        description="Triggers when a player draws card(s).",
    ),
    _b(
        "trig_chain_activated",
        "When Card/Effect Is Activated",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "opt", "type": "opt_mode", "default": "hard"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_QUICK_O)\n"
            "e:SetCode(EVENT_CHAINING)\n"
            "e:SetRange({range})"
        ),
        defaults={"range": "LOCATION_MZONE", "opt": "hard"},
        psct_template="When a card or effect is activated (Quick Effect): ",
        description="Chains directly to an activated card or effect.",
    ),
    _b(
        "trig_lingering_end_phase",
        "Lingering End Phase Trigger",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "turns", "type": "int", "default": 1},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)\n"
            "e:SetCode(EVENT_PHASE+PHASE_END)\n"
            "e:SetCountLimit(1)\n"
            "e:SetReset(RESET_PHASE+PHASE_END,{turns})"
        ),
        defaults={"turns": 1},
        psct_template="During the End Phase of this turn, ",
        description="Delayed/lingering effect that resolves automatically during the End Phase.",
    ),
    _b(
        "trap_counter_negate",
        "Counter Trap Negation Frame",
        "trigger",
        "linear_block",
        inputs=[
            {"name": "event_code", "type": "event", "default": "EVENT_CHAINING"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_ACTIVATE)\n"
            "e:SetCode({event_code})\n"
            "e:SetCategory(CATEGORY_NEGATE+CATEGORY_DESTROY)"
        ),
        defaults={"event_code": "EVENT_CHAINING"},
        psct_template="When a Spell/Trap Card, or monster effect, is activated: ",
        description="Counter Trap (Spell Speed 3) activation frame for negation.",
    ),
    # --- Activation Restrictions & OPT / Turn Locks ---
    _b(
        "opt_hard",
        "Hard Once Per Turn",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="e:SetCountLimit({count},id)",
        defaults={"count": 1},
        psct_template="You can only use this effect of \"{card_name}\" once per turn.",
        description="Hard once-per-turn limit shared across all copies of this card name.",
    ),
    _b(
        "opt_soft",
        "Soft Once Per Turn",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="e:SetCountLimit({count})",
        defaults={"count": 1},
        psct_template="Once per turn: ",
        description="Soft once-per-turn limit for this face-up instance.",
    ),
    _b(
        "opd_once_per_duel",
        "Once Per Duel",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="e:SetCountLimit({count},id+EFFECT_COUNT_CODE_DUEL)",
        defaults={"count": 1},
        psct_template="You can only use this effect of \"{card_name}\" once per Duel.",
        description="Hard once-per-duel restriction.",
    ),
    _b(
        "restrict_cannot_spsummon_except",
        "Special Summon Lock (Rest of Turn)",
        "action",
        "linear_block",
        inputs=[
            {"name": "exception_filter", "type": "lua_expr", "default": "aux.FALSE"},
            {"name": "oath", "type": "bool", "default": True},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_FIELD)\n"
            "e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET+EFFECT_FLAG_OATH)\n"
            "e1:SetCode(EFFECT_CANNOT_SPECIAL_SUMMON)\n"
            "e1:SetTargetRange(1,0)\n"
            "e1:SetTarget({exception_filter})\n"
            "e1:SetReset(RESET_PHASE+PHASE_END)\n"
            "Duel.RegisterEffect(e1,tp)"
        ),
        defaults={"exception_filter": "aux.FALSE", "oath": True},
        psct_template="you cannot Special Summon monsters for the rest of this turn, except matching monsters",
        description="Restricts controller from Special Summoning other monsters for the rest of the turn.",
    ),
    _b(
        "restrict_cannot_attack_turn",
        "Cannot Attack This Turn",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_CANNOT_ATTACK)\n"
            "e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"target": "e:GetHandler()"},
        psct_template="this card cannot attack this turn",
        description="Prevents this monster from attacking for the rest of the turn.",
    ),
    _b(
        "chain_limit_neither_respond",
        "Neither Player Can Respond",
        "action",
        "linear_block",
        inputs=[
            {"name": "limit_fn", "type": "lua_expr", "default": "aux.FALSE"},
        ],
        lua_template="Duel.SetChainLimit({limit_fn})",
        defaults={"limit_fn": "aux.FALSE"},
        psct_template="Neither player can activate cards or effects in response to this effect's activation.",
        description="Sets a Spell Speed 4 / chain-limit preventing responses.",
    ),
    # --- Expanded Conditions ---
    _b(
        "cond_control_archetype",
        "Control Archetype Card",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "setcode", "type": "hex", "default": "0x0e00"},
            {"name": "location", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "min_count", "type": "int", "default": 1},
        ],
        lua_template="Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsSetCard,{setcode}),tp,{location},0,{min_count},nil)",
        defaults={"setcode": "0x0e00", "location": "LOCATION_MZONE", "min_count": 1},
        psct_template="if you control a face-up {setcode} card",
        description="True when controller controls at least N face-up cards of the archetype.",
    ),
    _b(
        "cond_control_no_monsters",
        "Control No Monsters",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)==0",
        defaults={},
        psct_template="if you control no monsters",
        description="True when controller controls 0 monsters.",
    ),
    _b(
        "cond_gy_has_card",
        "GY Contains Matching Card",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsMonster"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "self_gy", "type": "bool", "default": True},
        ],
        lua_template="Duel.IsExistingMatchingCard({filter_expr},tp,LOCATION_GRAVE,0,{min_count},nil)",
        defaults={"filter_expr": "Card.IsMonster", "min_count": 1, "self_gy": True},
        psct_template="if you have at least {min_count} matching card(s) in your GY",
        description="Checks whether controller's (or opponent's) GY contains matching cards.",
    ),
    _b(
        "cond_attacker_check",
        "Attacker / Battle Target Check",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
        ],
        lua_template="Duel.GetAttacker() and Duel.GetAttacker():IsControler({player})",
        defaults={"player": "tp"},
        psct_template="if a monster controlled by {player} is attacking",
        description="Checks the current attacking monster and its controller.",
    ),
    _b(
        "cond_chain_is_monster_spell_trap",
        "Chain Activation Type Check",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "active_type", "type": "card_type", "default": "TYPE_MONSTER|TYPE_SPELL|TYPE_TRAP"},
            {"name": "opponent_only", "type": "bool", "default": True},
        ],
        lua_template="re:IsActiveType({active_type}) and Duel.IsChainNegatable(ev)",
        defaults={"active_type": "TYPE_MONSTER|TYPE_SPELL|TYPE_TRAP", "opponent_only": True},
        psct_template="when your opponent activates a {active_type} effect",
        description="Checks active chain link card/effect type and negatability.",
    ),
    _b(
        "cond_lp_higher",
        "LP Higher Than Opponent",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "margin", "type": "int", "default": 0},
        ],
        lua_template="Duel.GetLP(tp)>Duel.GetLP(1-tp)+{margin}",
        defaults={"margin": 0},
        psct_template="if your LP is higher than your opponent's",
        description="True when controller's LP exceeds opponent's LP by margin.",
    ),
    _b(
        "cond_exact_cards_in_hand",
        "Cards in Hand Count Check",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "min_count", "type": "int", "default": 0},
            {"name": "max_count", "type": "int", "default": 0},
        ],
        lua_template="(Duel.GetFieldGroupCount({player},LOCATION_HAND,0)>={min_count} and Duel.GetFieldGroupCount({player},LOCATION_HAND,0)<={max_count})",
        defaults={"player": "tp", "min_count": 0, "max_count": 0},
        psct_template="if {player} has {min_count} to {max_count} card(s) in hand",
        description="Checks exact or bounded hand size for a player.",
    ),
    _b(
        "cond_card_is_equipped",
        "Card Is Equipped",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template="{target}:GetEquipCount()>0",
        defaults={"target": "e:GetHandler()"},
        psct_template="while this card is equipped",
        description="True when the monster has at least 1 Equip Card.",
    ),
    _b(
        "cond_field_has_counter",
        "Counter Exists on Field",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "counter_id", "type": "hex", "default": "0x1e00"},
            {"name": "min_count", "type": "int", "default": 1},
        ],
        lua_template="Duel.GetCounter(tp,1,1,{counter_id})>={min_count}",
        defaults={"counter_id": "0x1e00", "min_count": 1},
        psct_template="if there are at least {min_count} Counter(s) on the field",
        description="Checks total counters of a type across the field.",
    ),
    _b(
        "cond_turn_count_gte",
        "Turn Count At Least N",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "turn_count", "type": "int", "default": 2},
        ],
        lua_template="Duel.GetTurnCount()>={turn_count}",
        defaults={"turn_count": 2},
        psct_template="from Turn {turn_count} onward",
        description="True when the duel turn counter is at least N.",
    ),
    _b(
        "cond_summoned_type",
        "Was Summoned By Type",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "summon_type", "type": "summon_type", "default": "SUMMON_TYPE_SPECIAL"},
        ],
        lua_template="e:GetHandler():IsSummonType({summon_type})",
        defaults={"summon_type": "SUMMON_TYPE_SPECIAL"},
        psct_template="if this card was {summon_type} Summoned",
        description="True when this card was Summoned by the given Summon Type.",
    ),
    # --- Expanded Costs ---
    _b(
        "cost_pay_half_lp",
        "Pay Half LP",
        "cost",
        "linear_block",
        inputs=[],
        lua_template="Duel.PayLPCost(tp,math.floor(Duel.GetLP(tp)/2))",
        defaults={},
        psct_template="pay half your LP",
        description="Pay half of your current Life Points as cost.",
    ),
    _b(
        "cost_pay_fixed_lp",
        "Pay Fixed LP",
        "cost",
        "linear_block",
        inputs=[{"name": "amount", "type": "int", "default": 800}],
        lua_template="Duel.PayLPCost(tp,{amount})",
        defaults={"amount": 800},
        psct_template="pay {amount} LP",
        description="Pay a fixed LP amount as cost.",
    ),
    _b(
        "cost_discard_exact",
        "Discard Exact Cards (Filtered)",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsDiscardable"},
        ],
        lua_template="Duel.DiscardHand(tp,{filter_expr},{count},{count},REASON_COST|REASON_DISCARD)",
        defaults={"count": 1, "filter_expr": "Card.IsDiscardable"},
        psct_template="discard {count} matching card(s)",
        description="Discard an exact number of matching cards from hand as cost.",
    ),
    _b(
        "cost_mill_deck",
        "Send Top of Deck to GY as Cost",
        "cost",
        "linear_block",
        inputs=[{"name": "count", "type": "int", "default": 1}],
        lua_template="Duel.DiscardDeck(tp,{count},REASON_COST)",
        defaults={"count": 1},
        psct_template="send the top {count} card(s) of your Deck to the GY",
        description="Mill N cards from top of your Deck to GY as cost.",
    ),
    _b(
        "cost_tribute_monster",
        "Tribute Monster(s) as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsReleasable"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_RELEASE)\n"
            "local g=Duel.SelectMatchingCard(tp,{filter_expr},tp,LOCATION_MZONE,0,{count},{count},nil)\n"
            "Duel.Release(g,REASON_COST)"
        ),
        defaults={"count": 1, "filter_expr": "Card.IsReleasable"},
        psct_template="Tribute {count} monster(s)",
        description="Select and Tribute monster(s) you control as cost.",
    ),
    _b(
        "cost_tribute_other",
        "Tribute Other Monster(s) as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsReleasable"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_RELEASE)\n"
            "local g=Duel.SelectMatchingCard(tp,{filter_expr},tp,LOCATION_MZONE,0,{count},{count},e:GetHandler())\n"
            "Duel.Release(g,REASON_COST)"
        ),
        defaults={"count": 1, "filter_expr": "Card.IsReleasable"},
        psct_template="Tribute {count} other monster(s)",
        description="Select and Tribute other monster(s) you control (excluding this card) as cost.",
    ),
    _b(
        "cost_banish_hand_or_gy",
        "Banish from Hand/GY as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "location", "type": "location", "default": "LOCATION_HAND|LOCATION_GRAVE"},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsAbleToRemoveAsCost"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)\n"
            "local g=Duel.SelectMatchingCard(tp,{filter_expr},tp,{location},0,{count},{count},nil)\n"
            "Duel.Remove(g,POS_FACEUP,REASON_COST)"
        ),
        defaults={
            "count": 1,
            "location": "LOCATION_HAND|LOCATION_GRAVE",
            "filter_expr": "Card.IsAbleToRemoveAsCost",
        },
        psct_template="banish {count} card(s) from your hand or GY",
        description="Banish matching card(s) from hand and/or GY as cost.",
    ),
    _b(
        "cost_detach_xyz",
        "Detach Xyz Material(s)",
        "cost",
        "linear_block",
        inputs=[{"name": "count", "type": "int", "default": 1}],
        lua_template="e:GetHandler():RemoveOverlayCard(tp,{count},{count},REASON_COST)",
        defaults={"count": 1},
        psct_template="detach {count} material(s) from this card",
        description="Detach Xyz Material(s) from this Xyz Monster as cost.",
    ),
    _b(
        "cost_remove_counter",
        "Remove Counter(s) as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "counter_id", "type": "hex", "default": "0x1e00"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "from_field", "type": "bool", "default": False},
        ],
        lua_template="e:GetHandler():RemoveCounter(tp,{counter_id},{count},REASON_COST)",
        defaults={"counter_id": "0x1e00", "count": 1, "from_field": False},
        psct_template="remove {count} Counter(s) from this card",
        description="Remove counter(s) from this card or the field as cost.",
    ),
    _b(
        "cost_reveal_hand",
        "Reveal Card(s) in Hand as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.NOT(Card.IsPublic)"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_CONFIRM)\n"
            "local g=Duel.SelectMatchingCard(tp,{filter_expr},tp,LOCATION_HAND,0,{count},{count},nil)\n"
            "Duel.ConfirmCards(1-tp,g)\n"
            "Duel.ShuffleHand(tp)"
        ),
        defaults={"count": 1, "filter_expr": "aux.NOT(Card.IsPublic)"},
        psct_template="reveal {count} card(s) in your hand",
        description="Reveal matching card(s) in hand as cost.",
    ),
    _b(
        "cost_send_field_to_gy",
        "Send Field Card(s) to GY as Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsAbleToGraveAsCost"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TOGRAVE)\n"
            "local g=Duel.SelectMatchingCard(tp,{filter_expr},tp,LOCATION_ONFIELD,0,{count},{count},nil)\n"
            "Duel.SendtoGrave(g,REASON_COST)"
        ),
        defaults={"count": 1, "filter_expr": "Card.IsAbleToGraveAsCost"},
        psct_template="send {count} card(s) you control to the GY",
        description="Send card(s) from your field to the GY as cost.",
    ),
    # --- Expanded Targeting ---
    _b(
        "target_select_field",
        "Target Card(s) on Field",
        "target",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "0"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "category", "type": "category", "default": "CATEGORY_DESTROY"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TARGET)\n"
            "Duel.SelectTarget(tp,{filter_expr},tp,{location_self},{location_opp},{min_count},{max_count},nil)"
        ),
        defaults={
            "location_self": "0",
            "location_opp": "LOCATION_ONFIELD",
            "min_count": 1,
            "max_count": 1,
            "filter_expr": "aux.TRUE",
            "category": "CATEGORY_DESTROY",
        },
        psct_template="target {min_count} card(s) on the field",
        description="Target card(s) on either or both sides of the field.",
    ),
    _b(
        "target_select_gy",
        "Target Card(s) in GY",
        "target",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_GRAVE"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "category", "type": "category", "default": "CATEGORY_TOHAND"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TARGET)\n"
            "Duel.SelectTarget(tp,{filter_expr},tp,{location_self},{location_opp},{min_count},{max_count},nil)"
        ),
        defaults={
            "location_self": "LOCATION_GRAVE",
            "location_opp": "0",
            "min_count": 1,
            "max_count": 1,
            "filter_expr": "aux.TRUE",
            "category": "CATEGORY_TOHAND",
        },
        psct_template="target {min_count} card(s) in the GY",
        description="Target card(s) in your and/or opponent's GY.",
    ),
    _b(
        "target_select_banished",
        "Target Banished Card(s)",
        "target",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_REMOVED"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsFaceup"},
            {"name": "category", "type": "category", "default": "CATEGORY_TOHAND"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TARGET)\n"
            "Duel.SelectTarget(tp,{filter_expr},tp,{location_self},{location_opp},{min_count},{max_count},nil)"
        ),
        defaults={
            "location_self": "LOCATION_REMOVED",
            "location_opp": "0",
            "min_count": 1,
            "max_count": 1,
            "filter_expr": "Card.IsFaceup",
            "category": "CATEGORY_TOHAND",
        },
        psct_template="target {min_count} banished card(s)",
        description="Target banished card(s) from either player's banished zone.",
    ),
    _b(
        "target_all_matching",
        "Non-Targeting Matching Group",
        "target",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "category", "type": "category", "default": "CATEGORY_DESTROY"},
        ],
        lua_template=(
            "local g=Duel.GetMatchingGroup({filter_expr},tp,{location_self},{location_opp},nil)\n"
            "Duel.SetOperationInfo(0,{category},g,#g,0,0)"
        ),
        defaults={
            "location_self": "LOCATION_ONFIELD",
            "location_opp": "LOCATION_ONFIELD",
            "filter_expr": "aux.TRUE",
            "category": "CATEGORY_DESTROY",
        },
        psct_template="all matching cards",
        description="Sets operation info for all matching cards without targeting.",
    ),
    # --- Deck / Hand / GY / Banish Actions ---
    _b(
        "act_excavate_top_n",
        "Excavate Top N Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 3},
            {"name": "player", "type": "player", "default": "tp"},
        ],
        lua_template=(
            "Duel.ConfirmDecktop({player},{count})\n"
            "local g=Duel.GetDecktopGroup({player},{count})"
        ),
        defaults={"count": 3, "player": "tp"},
        psct_template="excavate the top {count} card(s) of {player}'s Deck",
        description="Excavates top N cards of the Deck for inspection and follow-up.",
    ),
    _b(
        "act_mill_cards",
        "Send Top of Deck to GY (Effect)",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "count", "type": "int", "default": 3},
        ],
        lua_template="Duel.DiscardDeck({player},{count},REASON_EFFECT)",
        defaults={"player": "tp", "count": 3},
        psct_template="send the top {count} card(s) of {player}'s Deck to the GY",
        description="Sends top N cards from Deck to GY by card effect.",
    ),
    _b(
        "act_shuffle_into_deck",
        "Shuffle into the Deck",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "PLAYER_NONE"},
            {"name": "seq", "type": "int", "default": 2},
        ],
        lua_template="Duel.SendtoDeck(g,nil,SEQ_DECKSHUFFLE,REASON_EFFECT)",
        defaults={"player": "PLAYER_NONE", "seq": 2},
        psct_template="shuffle them into the Deck",
        description="Shuffles selected or targeted card(s) into the Deck.",
    ),
    _b(
        "act_place_on_top_deck",
        "Place on Top of Deck",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.SendtoDeck(g,nil,SEQ_DECKTOP,REASON_EFFECT)",
        defaults={"count": 1},
        psct_template="place {count} card(s) on top of the Deck",
        description="Places selected/targeted card(s) on top of the Deck.",
    ),
    _b(
        "act_place_on_bottom_deck",
        "Place on Bottom of Deck",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.SendtoDeck(g,nil,SEQ_DECKBOTTOM,REASON_EFFECT)",
        defaults={"count": 1},
        psct_template="place {count} card(s) on the bottom of the Deck",
        description="Places selected/targeted card(s) on the bottom of the Deck.",
    ),
    _b(
        "act_return_to_hand",
        "Return Card(s) to Hand",
        "action",
        "linear_block",
        inputs=[
            {"name": "location_self", "type": "location", "default": "0"},
            {"name": "location_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template="Duel.SendtoHand(g,nil,REASON_EFFECT)",
        defaults={"location_self": "0", "location_opp": "LOCATION_ONFIELD", "count": 1},
        psct_template="return {count} card(s) to the hand",
        description="Returns card(s) from the field or GY to the hand.",
    ),
    _b(
        "act_discard_opponent",
        "Opponent Discards Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "random", "type": "bool", "default": False},
        ],
        lua_template="Duel.DiscardHand(1-tp,nil,{count},{count},REASON_EFFECT|REASON_DISCARD)",
        defaults={"count": 1, "random": False},
        psct_template="your opponent discards {count} card(s)",
        description="Forces opponent to discard N card(s) by effect.",
    ),
    _b(
        "act_banish_until_end_phase",
        "Banish Temporarily Until End Phase",
        "action",
        "linear_block",
        inputs=[
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "reset_phase", "type": "phase", "default": "PHASE_END"},
        ],
        lua_template=(
            "if Duel.Remove(tc,{position},REASON_EFFECT|REASON_TEMPORARY)>0 then\n"
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())\n"
            "\te1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)\n"
            "\te1:SetCode(EVENT_PHASE+{reset_phase})\n"
            "\te1:SetReset(RESET_PHASE+{reset_phase})\n"
            "\te1:SetLabelObject(tc)\n"
            "\te1:SetCountLimit(1)\n"
            "\te1:SetOperation(function(e) Duel.ReturnToField(e:GetLabelObject()) end)\n"
            "\tDuel.RegisterEffect(e1,tp)\n"
            "end"
        ),
        defaults={"position": "POS_FACEUP", "reset_phase": "PHASE_END"},
        psct_template="banish it until the End Phase",
        description="Temporarily banishes a monster and returns it during the End Phase.",
    ),
    _b(
        "act_special_summon_negated",
        "Special Summon with Effects Negated",
        "action",
        "linear_block",
        inputs=[
            {"name": "location", "type": "location", "default": "LOCATION_GRAVE"},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "ignore_cond", "type": "bool", "default": False},
        ],
        lua_template=(
            "if Duel.SpecialSummonStep(tc,0,tp,tp,{ignore_cond},false,{position}) then\n"
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())\n"
            "\te1:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te1:SetCode(EFFECT_DISABLE)\n"
            "\te1:SetReset(RESET_EVENT+RESETS_STANDARD)\n"
            "\ttc:RegisterEffect(e1)\n"
            "\tlocal e2=Effect.CreateEffect(e:GetHandler())\n"
            "\te2:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)\n"
            "\te2:SetReset(RESET_EVENT+RESETS_STANDARD)\n"
            "\ttc:RegisterEffect(e2)\n"
            "end\n"
            "Duel.SpecialSummonComplete()"
        ),
        defaults={"location": "LOCATION_GRAVE", "position": "POS_FACEUP", "ignore_cond": False},
        psct_template="Special Summon it, but negate its effects",
        description="Special Summons a monster with its effects negated.",
    ),
    # --- Field Manipulation Actions ---
    _b(
        "act_equip_to_target",
        "Equip Card to Target Monster",
        "action",
        "linear_block",
        inputs=[
            {"name": "equip_card", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "target", "type": "card_ref", "default": "tc"},
        ],
        lua_template="Duel.Equip(tp,{equip_card},{target})",
        defaults={"equip_card": "e:GetHandler()", "target": "tc"},
        psct_template="equip {equip_card} to that target",
        description="Equips a card to a face-up monster on the field.",
    ),
    _b(
        "act_attach_xyz_material",
        "Attach as Xyz Material",
        "action",
        "linear_block",
        inputs=[
            {"name": "xyz_monster", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "material_group", "type": "card_ref", "default": "g"},
        ],
        lua_template="Duel.Overlay({xyz_monster},{material_group})",
        defaults={"xyz_monster": "e:GetHandler()", "material_group": "g"},
        psct_template="attach it to that monster as material",
        description="Attaches card(s) to an Xyz Monster as Xyz Material.",
    ),
    _b(
        "act_change_battle_position",
        "Change Battle Position",
        "action",
        "linear_block",
        inputs=[
            {"name": "position", "type": "position", "default": "POS_FACEUP_DEFENSE"},
        ],
        lua_template="Duel.ChangePosition(g,{position})",
        defaults={"position": "POS_FACEUP_DEFENSE"},
        psct_template="change its battle position",
        description="Changes battle position of selected/targeted monster(s).",
    ),
    _b(
        "act_take_control",
        "Take Control of Monster",
        "action",
        "linear_block",
        inputs=[
            {"name": "until_phase", "type": "phase", "default": "PHASE_END"},
            {"name": "permanent", "type": "bool", "default": False},
        ],
        lua_template="Duel.GetControl(tc,tp,{until_phase},1)",
        defaults={"until_phase": "PHASE_END", "permanent": False},
        psct_template="take control of it",
        description="Takes control of an opponent's monster until End Phase or permanently.",
    ),
    _b(
        "act_place_in_st_or_pend_zone",
        "Place in Spell/Trap or Pendulum Zone",
        "action",
        "linear_block",
        inputs=[
            {"name": "location", "type": "location", "default": "LOCATION_SZONE"},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
        ],
        lua_template="Duel.MoveToField(tc,tp,tp,{location},{position},true)",
        defaults={"location": "LOCATION_SZONE", "position": "POS_FACEUP"},
        psct_template="place it face-up in your Spell & Trap / Pendulum Zone",
        description="Places a card directly into a Spell & Trap Zone or Pendulum Zone.",
    ),
    _b(
        "act_summon_token",
        "Special Summon Token(s)",
        "action",
        "linear_block",
        inputs=[
            {"name": "token_code", "type": "card_code", "default": "990000001"},
            {"name": "count", "type": "int", "default": 1},
            {"name": "atk", "type": "int", "default": 0},
            {"name": "def", "type": "int", "default": 0},
            {"name": "level", "type": "int", "default": 1},
            {"name": "race", "type": "race", "default": "RACE_FIEND"},
            {"name": "attribute", "type": "attribute", "default": "ATTRIBUTE_DARK"},
        ],
        lua_template=(
            "for i=1,{count} do\n"
            "\tlocal token=Duel.CreateToken(tp,{token_code})\n"
            "\tDuel.SpecialSummonStep(token,0,tp,tp,false,false,POS_FACEUP)\n"
            "end\n"
            "Duel.SpecialSummonComplete()"
        ),
        defaults={
            "token_code": "990000001",
            "count": 1,
            "atk": 0,
            "def": 0,
            "level": 1,
            "race": "RACE_FIEND",
            "attribute": "ATTRIBUTE_DARK",
        },
        psct_template="Special Summon {count} Token(s)",
        description="Creates and Special Summons Monster Token(s).",
    ),
    _b(
        "act_extra_normal_summon",
        "Grant Extra Normal Summon",
        "action",
        "linear_block",
        inputs=[
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_FIELD)\n"
            "e1:SetCode(EFFECT_EXTRA_SUMMON_COUNT)\n"
            "e1:SetTargetRange(LOCATION_HAND+LOCATION_MZONE,0)\n"
            "e1:SetTarget({filter_expr})\n"
            "e1:SetReset(RESET_PHASE+PHASE_END)\n"
            "Duel.RegisterEffect(e1,tp)"
        ),
        defaults={"filter_expr": "aux.TRUE"},
        psct_template="immediately after this effect resolves, Normal Summon 1 monster",
        description="Grants an additional Normal Summon/Set this turn.",
    ),
    _b(
        "act_copy_effect",
        "Copy Name / Original Effects",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local code={target}:GetOriginalCodeRule()\n"
            "e:GetHandler():CopyEffect(code,{reset},1)"
        ),
        defaults={
            "target": "tc",
            "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END",
        },
        psct_template="this card's name becomes that monster's, and replace this effect with that monster's original effects",
        description="Copies another card's original effects onto this card.",
    ),
    _b(
        "act_grant_extra_attack",
        "Grant Extra Attack(s)",
        "action",
        "linear_block",
        inputs=[
            {"name": "extra_attacks", "type": "int", "default": 1},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "monsters_only", "type": "bool", "default": False},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_EXTRA_ATTACK)\n"
            "e1:SetValue({extra_attacks})\n"
            "e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"extra_attacks": 1, "target": "e:GetHandler()", "monsters_only": False},
        psct_template="it can make {extra_attacks} additional attack(s) during each Battle Phase this turn",
        description="Allows a monster to make extra attack(s) during the Battle Phase.",
    ),
    _b(
        "act_change_level",
        "Modify / Set Monster Level",
        "action",
        "linear_block",
        inputs=[
            {"name": "delta_or_level", "type": "int", "default": 1},
            {"name": "is_set", "type": "bool", "default": False},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_UPDATE_LEVEL)\n"
            "e1:SetValue({delta_or_level})\n"
            "e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"delta_or_level": 1, "is_set": False, "target": "e:GetHandler()"},
        psct_template="change its Level by {delta_or_level}",
        description="Increases, decreases, or sets a monster's Level.",
    ),
    _b(
        "act_change_attribute_race",
        "Change Attribute / Type",
        "action",
        "linear_block",
        inputs=[
            {"name": "effect_code", "type": "effect_code", "default": "EFFECT_CHANGE_ATTRIBUTE"},
            {"name": "value", "type": "any", "default": "ATTRIBUTE_DARK"},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode({effect_code})\n"
            "e1:SetValue({value})\n"
            "e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"effect_code": "EFFECT_CHANGE_ATTRIBUTE", "value": "ATTRIBUTE_DARK", "target": "e:GetHandler()"},
        psct_template="it becomes {value} until the end of this turn",
        description="Changes a monster's Attribute or Monster Type.",
    ),
    # --- Negation & Combat Actions ---
    _b(
        "act_negate_activation_and_destroy",
        "Negate Activation and Destroy",
        "action",
        "linear_block",
        inputs=[
            {"name": "destroy", "type": "bool", "default": True},
        ],
        lua_template=(
            "if Duel.NegateActivation(ev) and re:GetHandler():IsRelateToEffect(re) then\n"
            "\tDuel.Destroy(eg,REASON_EFFECT)\n"
            "end"
        ),
        defaults={"destroy": True},
        psct_template="negate the activation, and if you do, destroy that card",
        description="Negates the activated card/effect in the chain and destroys it.",
    ),
    _b(
        "act_negate_effect",
        "Negate Monster/Card Effects",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_DISABLE)\n"
            "e1:SetReset({reset})\n"
            "{target}:RegisterEffect(e1)\n"
            "local e2=Effect.CreateEffect(e:GetHandler())\n"
            "e2:SetType(EFFECT_TYPE_SINGLE)\n"
            "e2:SetCode(EFFECT_DISABLE_EFFECT)\n"
            "e2:SetReset({reset})\n"
            "{target}:RegisterEffect(e2)"
        ),
        defaults={"target": "tc", "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        psct_template="negate its effects",
        description="Negates the effects of a targeted face-up card.",
    ),
    _b(
        "act_negate_summon",
        "Negate Summon and Destroy",
        "action",
        "linear_block",
        inputs=[
            {"name": "destroy", "type": "bool", "default": True},
        ],
        lua_template=(
            "Duel.NegateSummon(eg)\n"
            "Duel.Destroy(eg,REASON_EFFECT)"
        ),
        defaults={"destroy": True},
        psct_template="negate the Summon, and if you do, destroy that monster(s)",
        description="Negates an inherent Summon (Normal, Flip, or Special) and destroys it.",
    ),
    _b(
        "act_negate_attack",
        "Negate Attack",
        "action",
        "linear_block",
        inputs=[],
        lua_template="Duel.NegateAttack()",
        defaults={},
        psct_template="negate the attack",
        description="Negates the current attack.",
    ),
    _b(
        "act_modify_atk_def",
        "Modify ATK / DEF",
        "action",
        "linear_block",
        inputs=[
            {"name": "atk_delta", "type": "int", "default": 500},
            {"name": "def_delta", "type": "int", "default": 500},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_UPDATE_ATTACK)\n"
            "e1:SetValue({atk_delta})\n"
            "e1:SetReset({reset})\n"
            "{target}:RegisterEffect(e1)\n"
            "local e2=e1:Clone()\n"
            "e2:SetCode(EFFECT_UPDATE_DEFENSE)\n"
            "e2:SetValue({def_delta})\n"
            "{target}:RegisterEffect(e2)"
        ),
        defaults={
            "atk_delta": 500,
            "def_delta": 500,
            "target": "tc",
            "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END",
        },
        psct_template="modify ATK by {atk_delta} and DEF by {def_delta}",
        description="Modifies both ATK and DEF of a monster.",
    ),
    _b(
        "act_set_atk_def",
        "Set ATK / DEF to Fixed Value",
        "action",
        "linear_block",
        inputs=[
            {"name": "atk", "type": "int", "default": 0},
            {"name": "def", "type": "int", "default": 0},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_SET_ATTACK_FINAL)\n"
            "e1:SetValue({atk})\n"
            "e1:SetReset({reset})\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"atk": 0, "def": 0, "target": "tc", "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        psct_template="its ATK becomes {atk}",
        description="Changes a monster's ATK (and optionally DEF) to a fixed value.",
    ),
    _b(
        "act_double_atk",
        "Double ATK",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_SET_ATTACK_FINAL)\n"
            "e1:SetValue({target}:GetAttack()*2)\n"
            "e1:SetReset({reset})\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"target": "tc", "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        psct_template="double its ATK",
        description="Doubles a monster's current ATK.",
    ),
    _b(
        "act_halve_atk",
        "Halve ATK",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        ],
        lua_template=(
            "local e1=Effect.CreateEffect(e:GetHandler())\n"
            "e1:SetType(EFFECT_TYPE_SINGLE)\n"
            "e1:SetCode(EFFECT_SET_ATTACK_FINAL)\n"
            "e1:SetValue(math.ceil({target}:GetAttack()/2))\n"
            "e1:SetReset({reset})\n"
            "{target}:RegisterEffect(e1)"
        ),
        defaults={"target": "tc", "reset": "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END"},
        psct_template="halve its ATK",
        description="Halves a monster's current ATK.",
    ),
    # --- Randomness & Declaration Actions ---
    _b(
        "act_coin_toss",
        "Toss Coin(s)",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "player", "type": "player", "default": "tp"},
        ],
        lua_template="local res=Duel.TossCoin({player},{count})",
        defaults={"count": 1, "player": "tp"},
        psct_template="toss a coin {count} time(s)",
        description="Tosses one or more coins.",
    ),
    _b(
        "act_dice_roll",
        "Roll Six-Sided Die",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "player", "type": "player", "default": "tp"},
        ],
        lua_template="local res=Duel.TossDice({player},{count})",
        defaults={"count": 1, "player": "tp"},
        psct_template="roll a six-sided die {count} time(s)",
        description="Rolls one or more six-sided dice.",
    ),
    _b(
        "act_declare_card_name",
        "Declare 1 Card Name",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
        ],
        lua_template=(
            "Duel.Hint(HINT_SELECTMSG,{player},HINTMSG_CODE)\n"
            "local ac=Duel.AnnounceCard({player})"
        ),
        defaults={"player": "tp"},
        psct_template="declare 1 card name",
        description="Prompts player to declare 1 card name.",
    ),
    # --- Continuous Modifiers & Floodgates ---
    _b(
        "mod_cannot_destroy_battle",
        "Cannot Be Destroyed by Battle",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetCode(EFFECT_INDESTRUCTABLE_BATTLE)\n"
            "e:SetRange({range})\n"
            "e:SetValue(1)"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE", "range": "LOCATION_MZONE"},
        psct_template="Cannot be destroyed by battle.",
        description="Grants battle destruction protection.",
    ),
    _b(
        "mod_cannot_destroy_effect",
        "Cannot Be Destroyed by Card Effects",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "opponent_only", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetCode(EFFECT_INDESTRUCTABLE_EFFECT)\n"
            "e:SetRange({range})\n"
            "e:SetValue(aux.indoval)"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE", "range": "LOCATION_MZONE", "opponent_only": True},
        psct_template="Cannot be destroyed by your opponent's card effects.",
        description="Grants card effect destruction protection.",
    ),
    _b(
        "mod_cannot_target_effect",
        "Cannot Be Targeted by Card Effects",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "opponent_only", "type": "bool", "default": True},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetProperty(EFFECT_FLAG_SINGLE_RANGE)\n"
            "e:SetCode(EFFECT_CANNOT_BE_EFFECT_TARGET)\n"
            "e:SetRange({range})\n"
            "e:SetValue(aux.tgoval)"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE", "range": "LOCATION_MZONE", "opponent_only": True},
        psct_template="Cannot be targeted by your opponent's card effects.",
        description="Prevents card from being targeted by opponent's effects.",
    ),
    _b(
        "mod_unaffected_by_effects",
        "Unaffected by Other Card Effects",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "value_fn", "type": "lua_expr", "default": "aux.imval1"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE)\n"
            "e:SetProperty(EFFECT_FLAG_SINGLE_RANGE)\n"
            "e:SetCode(EFFECT_IMMUNE_EFFECT)\n"
            "e:SetRange({range})\n"
            "e:SetValue({value_fn})"
        ),
        defaults={"range": "LOCATION_MZONE", "value_fn": "aux.imval1"},
        psct_template="Unaffected by other cards' effects.",
        description="Grants immunity to other cards' or opponent's effects.",
    ),
    _b(
        "mod_piercing_damage",
        "Inflicts Piercing Battle Damage",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetCode(EFFECT_PIERCE)\n"
            "e:SetRange({range})"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE", "range": "LOCATION_MZONE"},
        psct_template="If this card attacks a Defense Position monster, inflict piercing battle damage.",
        description="Grants piercing battle damage against Defense Position monsters.",
    ),
    _b(
        "mod_direct_attack",
        "Can Attack Directly",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetCode(EFFECT_DIRECT_ATTACK)\n"
            "e:SetRange({range})"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE", "range": "LOCATION_MZONE"},
        psct_template="This card can attack directly.",
        description="Allows monster to attack the opponent directly.",
    ),
    _b(
        "mod_cannot_tribute",
        "Cannot Be Tributed",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "value", "type": "int", "default": 1},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE)\n"
            "e:SetProperty(EFFECT_FLAG_SINGLE_RANGE)\n"
            "e:SetCode(EFFECT_UNRELEASABLE_SUM)\n"
            "e:SetRange({range})\n"
            "e:SetValue({value})"
        ),
        defaults={"range": "LOCATION_MZONE", "value": 1},
        psct_template="Cannot be Tributed.",
        description="Prevents monster from being Tributed.",
    ),
    _b(
        "mod_cannot_use_material",
        "Cannot Be Used as Extra Deck Material",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "material_code", "type": "effect_code", "default": "EFFECT_CANNOT_BE_LINK_MATERIAL"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE)\n"
            "e:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)\n"
            "e:SetCode({material_code})\n"
            "e:SetValue(1)"
        ),
        defaults={"material_code": "EFFECT_CANNOT_BE_LINK_MATERIAL"},
        psct_template="Cannot be used as material for an Extra Deck Summon.",
        description="Prevents monster from being used as Fusion/Synchro/Xyz/Link Material.",
    ),
    _b(
        "mod_atk_gain_per_count",
        "Continuous ATK Gain Per Count",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "per_unit", "type": "int", "default": 300},
            {"name": "count_expr", "type": "int_expr", "default": "Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)"},
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_SINGLE)\n"
            "e:SetProperty(EFFECT_FLAG_SINGLE_RANGE)\n"
            "e:SetCode(EFFECT_UPDATE_ATTACK)\n"
            "e:SetRange({range})\n"
            "e:SetValue(function(e,c) return {count_expr}*{per_unit} end)"
        ),
        defaults={
            "per_unit": 300,
            "count_expr": "Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)",
            "range": "LOCATION_MZONE",
        },
        psct_template="Gains {per_unit} ATK for each matching card.",
        description="Continuously increases ATK scaled by a matching card count expression.",
    ),
    _b(
        "mod_battle_damage_zero",
        "Take No Battle Damage",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
        ],
        lua_template=(
            "e:SetType({scope})\n"
            "e:SetCode(EFFECT_AVOID_BATTLE_DAMAGE)\n"
            "e:SetValue(1)"
        ),
        defaults={"scope": "EFFECT_TYPE_SINGLE"},
        psct_template="You take no battle damage from battles involving this card.",
        description="Reduces battle damage from battles involving this card to 0.",
    ),
    _b(
        "floodgate_negate_field_effects",
        "Floodgate: Negate Field Monster Effects",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_SZONE"},
            {"name": "target_self", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "target_opp", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsFaceup"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD)\n"
            "e:SetCode(EFFECT_DISABLE)\n"
            "e:SetRange({range})\n"
            "e:SetTargetRange({target_self},{target_opp})\n"
            "e:SetTarget({filter_expr})"
        ),
        defaults={
            "range": "LOCATION_SZONE",
            "target_self": "LOCATION_MZONE",
            "target_opp": "LOCATION_MZONE",
            "filter_expr": "Card.IsFaceup",
        },
        psct_template="Negate the effects of all face-up monsters while they are face-up on the field.",
        description="Skill Drain-style field effect negation floodgate.",
    ),
    _b(
        "floodgate_macro_banish",
        "Floodgate: Redirect Sent to GY -> Banish",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_SZONE"},
            {"name": "target_self", "type": "location", "default": "0xff"},
            {"name": "target_opp", "type": "location", "default": "0xff"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD)\n"
            "e:SetProperty(EFFECT_FLAG_SET_AVAILABLE+EFFECT_FLAG_IGNORE_RANGE+EFFECT_FLAG_IGNORE_IMMUNE)\n"
            "e:SetCode(EFFECT_TO_GRAVE_REDIRECT)\n"
            "e:SetRange({range})\n"
            "e:SetTargetRange({target_self},{target_opp})\n"
            "e:SetValue(LOCATION_REMOVED)"
        ),
        defaults={"range": "LOCATION_SZONE", "target_self": "0xff", "target_opp": "0xff"},
        psct_template="Any card sent to the GY is banished instead.",
        description="Macro Cosmos-style floodgate redirecting GY sends to Banished.",
    ),
    _b(
        "floodgate_cannot_activate_in_gy",
        "Floodgate: Cannot Activate Effects in GY",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "player_self", "type": "int", "default": 1},
            {"name": "player_opp", "type": "int", "default": 1},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD)\n"
            "e:SetProperty(EFFECT_FLAG_PLAYER_TARGET)\n"
            "e:SetCode(EFFECT_CANNOT_ACTIVATE)\n"
            "e:SetRange({range})\n"
            "e:SetTargetRange({player_self},{player_opp})\n"
            "e:SetValue(function(e,re,tp) return re:GetActivateLocation()==LOCATION_GRAVE end)"
        ),
        defaults={"range": "LOCATION_MZONE", "player_self": 1, "player_opp": 1},
        psct_template="Neither player can activate card effects in the GY.",
        description="Necrovalley/Abyss Dweller-style floodgate locking GY activations.",
    ),
    _b(
        "floodgate_cannot_spsummon_type",
        "Floodgate: Restrict Special Summons",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "range", "type": "location", "default": "LOCATION_MZONE"},
            {"name": "player_self", "type": "int", "default": 1},
            {"name": "player_opp", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
        ],
        lua_template=(
            "e:SetType(EFFECT_TYPE_FIELD)\n"
            "e:SetProperty(EFFECT_FLAG_PLAYER_TARGET)\n"
            "e:SetCode(EFFECT_CANNOT_SPECIAL_SUMMON)\n"
            "e:SetRange({range})\n"
            "e:SetTargetRange({player_self},{player_opp})\n"
            "e:SetTarget({filter_expr})"
        ),
        defaults={"range": "LOCATION_MZONE", "player_self": 1, "player_opp": 1, "filter_expr": "aux.TRUE"},
        psct_template="Players cannot Special Summon matching monsters.",
        description="Floodgate preventing Special Summons of matching monsters.",
    ),
    # --- Composable Filter Pipeline Nodes & Value Expressions ---
    _b(
        "filter_pipeline",
        "Composable Card Filter Pipeline",
        "expression",
        "value_expr",
        inputs=[
            {"name": "location", "type": "location", "default": ""},
            {"name": "controller", "type": "player", "default": ""},
            {"name": "card_type", "type": "card_type", "default": ""},
            {"name": "subtype", "type": "card_type", "default": ""},
            {"name": "attribute", "type": "attribute", "default": ""},
            {"name": "race", "type": "race", "default": ""},
            {"name": "setcode", "type": "setcode", "default": ""},
            {"name": "exact_code", "type": "card_code", "default": ""},
            {"name": "mentions_name", "type": "card_code", "default": ""},
            {"name": "min_level", "type": "int", "default": None},
            {"name": "max_level", "type": "int", "default": None},
            {"name": "min_atk", "type": "int", "default": None},
            {"name": "max_atk", "type": "int", "default": None},
            {"name": "position", "type": "position", "default": ""},
            {"name": "has_counter", "type": "hex", "default": ""},
            {"name": "summoned_this_turn", "type": "bool", "default": None},
            {"name": "combinator", "type": "combinator", "default": "and"},
        ],
        lua_template="function(c) return true end",
        defaults={
            "location": "",
            "controller": "",
            "card_type": "",
            "subtype": "",
            "attribute": "",
            "race": "",
            "setcode": "",
            "exact_code": "",
            "mentions_name": "",
            "min_level": None,
            "max_level": None,
            "min_atk": None,
            "max_atk": None,
            "position": "",
            "has_counter": "",
            "summoned_this_turn": None,
            "combinator": "and",
        },
        psct_template="matching card",
        description="Multi-clause Blender-style card filter combining card type, attribute, Monster Type, archetype, level/ATK bounds, position, and boolean logic.",
    ),
    _b(
        "filter_is_type",
        "Filter: Card Type / Subtype",
        "expression",
        "value_expr",
        inputs=[
            {"name": "card_type", "type": "card_type", "default": "TYPE_MONSTER"},
        ],
        lua_template="c:IsType({card_type})",
        defaults={"card_type": "TYPE_MONSTER"},
        psct_template="{card_type} card",
        description="Filter clause checking Card.IsType.",
    ),
    _b(
        "filter_is_setcode",
        "Filter: Archetype Setcode",
        "expression",
        "value_expr",
        inputs=[
            {"name": "setcode", "type": "hex", "default": "0x0e00"},
        ],
        lua_template="c:IsSetCard({setcode})",
        defaults={"setcode": "0x0e00"},
        psct_template="{setcode} card",
        description="Filter clause checking Card.IsSetCard.",
    ),
    _b(
        "filter_level_range",
        "Filter: Level / Rank Range",
        "expression",
        "value_expr",
        inputs=[
            {"name": "min_level", "type": "int", "default": 1},
            {"name": "max_level", "type": "int", "default": 4},
        ],
        lua_template="(c:GetLevel()>={min_level} and c:GetLevel()<={max_level})",
        defaults={"min_level": 1, "max_level": 4},
        psct_template="Level {min_level} to {max_level} monster",
        description="Filter clause bounding monster Level or Rank.",
    ),
    _b(
        "filter_atk_compare",
        "Filter: ATK Comparison",
        "expression",
        "value_expr",
        inputs=[
            {"name": "op", "type": "comparison", "default": "<="},
            {"name": "value", "type": "int", "default": 1500},
        ],
        lua_template="(c:GetAttack(){op}{value})",
        defaults={"op": "<=", "value": 1500},
        psct_template="with {value} or less ATK",
        description="Filter clause comparing a monster's ATK against a threshold.",
    ),
    _b(
        "filter_boolean_combine",
        "Filter: Boolean Combinator (AND / OR / NOT)",
        "expression",
        "value_expr",
        inputs=[
            {"name": "combinator", "type": "combinator", "default": "and"},
            {"name": "lhs", "type": "lua_expr", "default": "true"},
            {"name": "rhs", "type": "lua_expr", "default": "true"},
        ],
        lua_template="({lhs} {combinator} {rhs})",
        defaults={"combinator": "and", "lhs": "true", "rhs": "true"},
        psct_template="({lhs} {combinator} {rhs})",
        description="Combines two filter predicates with AND, OR, or NOT.",
    ),
    _b(
        "expr_count_matching",
        "Count Matching Cards (Expr)",
        "expression",
        "value_expr",
        inputs=[
            {"name": "location_self", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "location_opp", "type": "location", "default": "0"},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsFaceup"},
        ],
        lua_template="Duel.GetMatchingGroupCount({filter_expr},tp,{location_self},{location_opp},nil)",
        defaults={"location_self": "LOCATION_ONFIELD", "location_opp": "0", "filter_expr": "Card.IsFaceup"},
        psct_template="the number of matching cards",
        description="Evaluates total matching cards across specified zones.",
    ),
    _b(
        "expr_multiply",
        "Multiply Expression",
        "expression",
        "value_expr",
        inputs=[
            {"name": "lhs", "type": "int_expr", "default": "1"},
            {"name": "rhs", "type": "int_expr", "default": "500"},
        ],
        lua_template="({lhs}*{rhs})",
        defaults={"lhs": "1", "rhs": "500"},
        psct_template="{lhs} x {rhs}",
        description="Multiplies two numeric expressions (e.g., count * 500).",
    ),
    _b(
        "expr_card_level",
        "Card Level / Rank Expression",
        "expression",
        "value_expr",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template="{target}:GetLevel()",
        defaults={"target": "e:GetHandler()"},
        psct_template="that monster's Level",
        description="Reads current Level of a monster.",
    ),
    _b(
        "expr_card_def",
        "Card DEF Expression",
        "expression",
        "value_expr",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
        ],
        lua_template="{target}:GetDefense()",
        defaults={"target": "e:GetHandler()"},
        psct_template="that monster's DEF",
        description="Reads current DEF of a monster.",
    ),
    _b(
        "expr_lp_diff",
        "LP Difference Expression",
        "expression",
        "value_expr",
        inputs=[],
        lua_template="math.abs(Duel.GetLP(tp)-Duel.GetLP(1-tp))",
        defaults={},
        psct_template="the difference in LP between both players",
        description="Computes absolute Life Point difference between both players.",
    ),
    # --- Control Flow & In-Place PSCT Fallback ---
    _b(
        "psct_conjunction",
        "PSCT Conjunction Sequence",
        "branch",
        "branch_node",
        inputs=[
            {"name": "kind", "type": "conjunction", "default": "and_if_you_do"},
        ],
        branches=[{"name": "first_steps"}, {"name": "next_steps"}],
        lua_template="-- PSCT conjunction: {kind}\n{first_body}\n{next_body}",
        defaults={"kind": "and_if_you_do"},
        psct_template="{first_steps}, {kind} {next_steps}",
        description="Sequences PSCT clauses with exact Yu-Gi-Oh! conjunction semantics (then, and if you do, also, also after that).",
    ),
    _b(
        "psct_fallback",
        "PSCT Unparsed Fragment",
        "fallback",
        "linear_block",
        inputs=[
            {"name": "text", "type": "string", "default": ""},
            {"name": "lane", "type": "string", "default": "operations"},
            {"name": "reason", "type": "string", "default": ""},
            {"name": "suggested", "type": "list", "default": []},
        ],
        lua_template="-- PSCT fallback: {text}",
        defaults={"text": "", "lane": "operations", "reason": "", "suggested": []},
        psct_template="{text}",
        color="#f59e0b",
        description="Highlighted in-place placeholder for PSCT fragments that did not map unambiguously to a preset block.",
    ),
    # --- Official CardScripts Procedures ---
    _b(
        "proc_fusion_spell_eff",
        "Fusion Summon Spell Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "extra_filter", "type": "lua_expr", "default": ""},
            {"name": "mat_filter", "type": "lua_expr", "default": ""},
            {"name": "stage2", "type": "lua_expr", "default": ""},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
        ],
        lua_template="Fusion.RegisterSummonEff(c{extra_args})",
        defaults={
            "extra_filter": "",
            "mat_filter": "",
            "stage2": "",
            "extra_args": "",
        },
        psct_template="Fusion Summon 1 Fusion Monster from your Extra Deck, using monsters from your hand or field as Fusion Material.",
        description="Registers an official EDOPro Fusion Spell/effect summon procedure via Fusion.RegisterSummonEff or Fusion.CreateSummonEff.",
    ),
    _b(
        "proc_fusion_mix",
        "Fusion Material Mix Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "variant", "type": "string", "default": "AddProcMixN"},
            {"name": "sub", "type": "bool", "default": True},
            {"name": "insf", "type": "bool", "default": True},
            {"name": "materials_expr", "type": "lua_expr", "default": "CARD_BLUEEYES_W_DRAGON"},
            {"name": "count", "type": "int", "default": 3},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Fusion.{variant}(c,{sub},{insf},{materials_expr},{count})"
        ),
        defaults={
            "variant": "AddProcMixN",
            "sub": True,
            "insf": True,
            "materials_expr": "CARD_BLUEEYES_W_DRAGON",
            "count": 3,
        },
        psct_template="{count}x {materials_expr} Fusion Materials",
        description="Registers official EDOPro Fusion material requirements via Fusion.AddProcMix, AddProcMixN, AddProcMixRep, or AddProcCodeFun.",
    ),
    _b(
        "proc_ritual_spell_eff",
        "Ritual Summon Spell Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "variant", "type": "string", "default": "AddProcGreaterCode"},
            {"name": "level", "type": "int", "default": 8},
            {"name": "filter_expr", "type": "lua_expr", "default": "nil"},
            {"name": "card_code", "type": "card_code", "default": "5405694"},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
        ],
        lua_template="Ritual.{variant}(c,{level},{filter_expr},{card_code}{extra_args})",
        defaults={
            "variant": "AddProcGreaterCode",
            "level": 8,
            "filter_expr": "nil",
            "card_code": "5405694",
            "extra_args": "",
        },
        psct_template="This card is used to Ritual Summon {card_code} (Level {level}).",
        description="Registers an official EDOPro Ritual Spell procedure via Ritual.AddProcGreater, AddProcGreaterCode, AddProcEqual, AddProcEqualCode, or CreateProc.",
    ),
    _b(
        "proc_xyz_official",
        "Official Xyz Summon Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "filter_expr", "type": "lua_expr", "default": "nil"},
            {"name": "level", "type": "int", "default": 4},
            {"name": "count", "type": "int", "default": 2},
            {"name": "max_count", "type": "int", "default": 2},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
        ],
        lua_template=(
            "Xyz.AddProcedure(c,{filter_expr},{level},{count}{extra_args})\n"
            "c:EnableReviveLimit()"
        ),
        defaults={
            "filter_expr": "nil",
            "level": 4,
            "count": 2,
            "max_count": 2,
            "extra_args": "",
        },
        psct_template="{count} Level {level} monsters",
        description="Registers official EDOPro Xyz.AddProcedure and revive limit.",
    ),
    _b(
        "proc_synchro_official",
        "Official Synchro Summon Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "tuner_filter", "type": "lua_expr", "default": "nil"},
            {"name": "tuner_min", "type": "int", "default": 1},
            {"name": "tuner_max", "type": "int", "default": 1},
            {"name": "nontuner_filter", "type": "lua_expr", "default": "Synchro.NonTuner(nil)"},
            {"name": "nontuner_min", "type": "int", "default": 1},
            {"name": "nontuner_max", "type": "int", "default": 99},
            {"name": "raw_args", "type": "lua_expr", "default": ""},
        ],
        lua_template=(
            "c:EnableReviveLimit()\n"
            "Synchro.AddProcedure(c,{tuner_filter},{tuner_min},{tuner_max},{nontuner_filter},{nontuner_min},{nontuner_max}{raw_args})"
        ),
        defaults={
            "tuner_filter": "nil",
            "tuner_min": 1,
            "tuner_max": 1,
            "nontuner_filter": "Synchro.NonTuner(nil)",
            "nontuner_min": 1,
            "nontuner_max": 99,
            "raw_args": "",
        },
        psct_template="{tuner_min} Tuner + {nontuner_min}+ non-Tuner monsters",
        description="Registers official EDOPro Synchro.AddProcedure with Synchro.NonTuner and revive limit.",
    ),
    _b(
        "proc_link_official",
        "Official Link Summon Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.FilterBoolFunctionEx(Card.IsType,TYPE_EFFECT)"},
            {"name": "min_count", "type": "int", "default": 2},
            {"name": "max_count", "type": "int", "default": 3},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
        ],
        lua_template=(
            "Link.AddProcedure(c,{filter_expr},{min_count},{max_count}{extra_args})\n"
            "c:EnableReviveLimit()"
        ),
        defaults={
            "filter_expr": "aux.FilterBoolFunctionEx(Card.IsType,TYPE_EFFECT)",
            "min_count": 2,
            "max_count": 3,
            "extra_args": "",
        },
        psct_template="{min_count}+ Effect Monsters",
        description="Registers official EDOPro Link.AddProcedure and revive limit.",
    ),
    _b(
        "proc_pendulum_enable",
        "Enable Pendulum Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "reg_activate", "type": "bool", "default": True},
        ],
        lua_template="Pendulum.AddProcedure(c,{reg_activate})",
        defaults={"reg_activate": True},
        psct_template="Pendulum Zone activation enabled.",
        description="Enables Pendulum attributes and optional Pendulum Spell activation via Pendulum.AddProcedure.",
    ),
    _b(
        "proc_equip_spell",
        "Equip Spell Procedure",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "PLAYER_ALL"},
            {"name": "filter_expr", "type": "lua_expr", "default": "nil"},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
        ],
        lua_template="aux.AddEquipProcedure(c,{player},{filter_expr}{extra_args})",
        defaults={"player": "PLAYER_ALL", "filter_expr": "nil", "extra_args": ""},
        psct_template="Equip only to a matching monster.",
        description="Registers an Equip Spell activation and targeting procedure via aux.AddEquipProcedure.",
    ),
    _b(
        "proc_persistent_tether",
        "Persistent Card Target Tether",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "destroy_target_and_self"},
            {"name": "destroy_on_leave", "type": "bool", "default": True},
            {"name": "destroy_self_on_target_leave", "type": "bool", "default": True},
        ],
        lua_template=(
            'if "{mode}"=="aux_persistent" then\n'
            "\taux.AddPersistentProcedure(c,nil,nil,CATEGORY_SPECIAL_SUMMON,nil,nil,TIMINGS_CHECK_MONSTER_E)\n"
            "else\n"
            "\tif {destroy_on_leave} then\n"
            "\t\tlocal e_p=Effect.CreateEffect(c)\n"
            "\t\te_p:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_CONTINUOUS)\n"
            "\t\te_p:SetProperty(EFFECT_FLAG_CANNOT_DISABLE)\n"
            "\t\te_p:SetCode(EVENT_LEAVE_FIELD_P)\n"
            "\t\te_p:SetOperation(function(e) e:SetLabel(e:GetHandler():IsDisabled() and 1 or 0) end)\n"
            "\t\tc:RegisterEffect(e_p)\n"
            "\t\tlocal e_l=Effect.CreateEffect(c)\n"
            "\t\te_l:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_CONTINUOUS)\n"
            "\t\te_l:SetCode(EVENT_LEAVE_FIELD)\n"
            "\t\te_l:SetLabelObject(e_p)\n"
            "\t\te_l:SetOperation(function(e)\n"
            "\t\t\tif e:GetLabelObject():GetLabel()~=0 then return end\n"
            "\t\t\tlocal tc=e:GetHandler():GetFirstCardTarget()\n"
            "\t\t\tif tc and tc:IsLocation(LOCATION_MZONE) then Duel.Destroy(tc,REASON_EFFECT) end\n"
            "\t\tend)\n"
            "\t\tc:RegisterEffect(e_l)\n"
            "\tend\n"
            "\tif {destroy_self_on_target_leave} then\n"
            "\t\tlocal e_s=Effect.CreateEffect(c)\n"
            "\t\te_s:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)\n"
            "\t\te_s:SetCode(EVENT_LEAVE_FIELD)\n"
            "\t\te_s:SetRange(LOCATION_SZONE)\n"
            "\t\te_s:SetCondition(function(e,tp,eg)\n"
            "\t\t\tlocal tc=e:GetHandler():GetFirstCardTarget()\n"
            "\t\t\treturn tc and eg:IsContains(tc) and tc:IsReason(REASON_DESTROY)\n"
            "\t\tend)\n"
            "\t\te_s:SetOperation(function(e) Duel.Destroy(e:GetHandler(),REASON_EFFECT) end)\n"
            "\t\tc:RegisterEffect(e_s)\n"
            "\tend\n"
            "end"
        ),
        defaults={
            "mode": "destroy_target_and_self",
            "destroy_on_leave": True,
            "destroy_self_on_target_leave": True,
        },
        psct_template="When this card leaves the field, destroy that monster. When that monster is destroyed, destroy this card.",
        description="Registers bidirectional persistent target destruction triggers or aux.AddPersistentProcedure.",
    ),
    # --- Official CardScripts Conditions ---
    _b(
        "cond_chain_includes_deck_action",
        "Chain Includes Deck Action",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "opponent_only", "type": "bool", "default": False},
        ],
        lua_template=(
            "(function() if {opponent_only} and rp==tp then return false end "
            "if re:GetHandler():IsDisabled() or not Duel.IsChainDisablable(ev) then return false end "
            "local chk=function(cat,checkloc) "
            "if not checkloc and re:IsHasCategory(cat) then return true end "
            "local ex1,g1,gc1,dp1,dv1=Duel.GetOperationInfo(ev,cat) "
            "local ex2,g2,gc2,dp2,dv2=Duel.GetPossibleOperationInfo(ev,cat) "
            "if not (ex1 or ex2) then return false end "
            "if cat==CATEGORY_DRAW or cat==CATEGORY_DECKDES then return true end "
            "local g=Group.CreateGroup() "
            "if g1 then g:Merge(g1) end "
            "if g2 then g:Merge(g2) end "
            "return (((dv1 or 0)|(dv2 or 0))&LOCATION_DECK)~=0 or (#g>0 and g:IsExists(Card.IsLocation,1,nil,LOCATION_DECK)) end "
            "return chk(CATEGORY_TOHAND,true) or chk(CATEGORY_SPECIAL_SUMMON,true) or chk(CATEGORY_TOGRAVE,true) "
            "or chk(CATEGORY_DRAW,true) or chk(CATEGORY_DRAW,false) or chk(CATEGORY_SEARCH,false) "
            "or chk(CATEGORY_DECKDES,true) or chk(CATEGORY_DECKDES,false) end)()"
        ),
        defaults={"opponent_only": False},
        psct_template="when a card or effect is activated that includes adding a card from the Deck to the hand, Special Summoning from the Deck, or sending a card from the Deck to the GY",
        description="Checks whether the current chain link includes a Deck-to-hand, Deck-to-field, Deck-to-GY, draw, or mill operation.",
    ),
    _b(
        "cond_control_no_cards",
        "Control No Cards",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.GetFieldGroupCount(tp,LOCATION_ONFIELD,0)==0",
        defaults={},
        psct_template="if you control no cards",
        description="True when controller controls 0 cards on the field.",
    ),
    _b(
        "cond_opponent_main_phase",
        "During Opponent's Main Phase",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="(Duel.IsTurnPlayer(1-tp) and Duel.IsMainPhase())",
        defaults={},
        psct_template="during your opponent's Main Phase",
        description="True during the opponent's Main Phase 1 or Main Phase 2.",
    ),
    _b(
        "cond_attack_target_self_no_overlay",
        "Attacked With 0 Xyz Materials",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="(Duel.GetAttackTarget()==e:GetHandler() and e:GetHandler():GetOverlayCount()==0)",
        defaults={},
        psct_template="when this card is targeted for an attack while it has no Xyz Materials",
        description="True when this card is the attack target while having 0 Xyz Materials attached.",
    ),
    _b(
        "cond_chain_targets_your_field",
        "Chain Targets Your Field Card",
        "condition",
        "condition_pill",
        inputs=[
            {"name": "opponent_only", "type": "bool", "default": True},
        ],
        lua_template=(
            "(function() if ({opponent_only} and rp==tp) or e:GetHandler():IsStatus(STATUS_BATTLE_DESTROYED) then return false end "
            "if not re:IsHasProperty(EFFECT_FLAG_CARD_TARGET) then return false end "
            "local tg=Duel.GetChainInfo(ev,CHAININFO_TARGET_CARDS) "
            "return tg and tg:IsExists(function(tc,p) return tc:IsOnField() and tc:IsControler(p) end,1,nil,tp) and Duel.IsChainNegatable(ev) end)()"
        ),
        defaults={"opponent_only": True},
        psct_template="when your opponent activates a card or effect that targets a card(s) you control",
        description="True when a negatable chain link targets at least one card you control on the field.",
    ),
    _b(
        "cond_chain_destroys_card_on_field",
        "Chain Would Destroy Field Card",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template=(
            "(function() if e:GetHandler():IsStatus(STATUS_BATTLE_DESTROYED) or not Duel.IsChainNegatable(ev) then return false end "
            "if re:IsHasCategory(CATEGORY_NEGATE) and Duel.GetChainInfo(ev-1,CHAININFO_TRIGGERING_EFFECT):IsHasType(EFFECT_TYPE_ACTIVATE) then return false end "
            "local ex,tg,tc=Duel.GetOperationInfo(ev,CATEGORY_DESTROY) "
            "return ex and tg~=nil and tc+tg:FilterCount(Card.IsOnField,nil)-#tg>0 end)()"
        ),
        defaults={},
        psct_template="when a card or effect is activated that would destroy a card(s) on the field",
        description="True when a negatable chain link would destroy card(s) on the field.",
    ),
    _b(
        "cond_left_field_to_gy",
        "Sent From Field to GY",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="e:GetHandler():IsPreviousLocation(LOCATION_ONFIELD)",
        defaults={},
        psct_template="if this card is sent from the field to the GY",
        description="True when this card was on the field immediately before being sent to the GY.",
    ),
    # --- Official CardScripts Costs ---
    _b(
        "cost_discard_self",
        "Discard This Card",
        "cost",
        "linear_block",
        inputs=[],
        lua_template=(
            "if chk==0 then return e:GetHandler():IsDiscardable() end\n"
            "Duel.SendtoGrave(e:GetHandler(),REASON_COST|REASON_DISCARD)"
        ),
        defaults={},
        psct_template="discard this card",
        description="Discard this card from your hand as cost.",
    ),
    _b(
        "cost_send_self_to_gy",
        "Send This Card to GY as Cost",
        "cost",
        "linear_block",
        inputs=[],
        lua_template=(
            "if chk==0 then return e:GetHandler():IsAbleToGraveAsCost() end\n"
            "Duel.SendtoGrave(e:GetHandler(),REASON_COST)"
        ),
        defaults={},
        psct_template="send this card from your hand or field to the GY",
        description="Send this card from your hand or field to the GY as cost.",
    ),
    _b(
        "cost_tribute_linked_monster",
        "Tribute Linked Monster(s)",
        "cost",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
        ],
        lua_template=(
            "local lg=e:GetHandler():GetLinkedGroup()\n"
            "if chk==0 then return Duel.CheckReleaseGroupCost(tp,function(c,g) return g:IsContains(c) and not c:IsStatus(STATUS_BATTLE_DESTROYED) and ({filter_expr})(c) end,{count},false,nil,nil,lg) end\n"
            "local g=Duel.SelectReleaseGroupCost(tp,function(c,g) return g:IsContains(c) and not c:IsStatus(STATUS_BATTLE_DESTROYED) and ({filter_expr})(c) end,{count},{count},false,nil,nil,lg)\n"
            "Duel.Release(g,REASON_COST)"
        ),
        defaults={"count": 1, "filter_expr": "aux.TRUE"},
        psct_template="Tribute {count} monster(s) this card points to",
        description="Tribute monster(s) linked to this Link Monster as cost.",
    ),
    # --- Official CardScripts Actions & Continuous Modifiers ---
    _b(
        "act_negate_chain_effect",
        "Negate Activated Effect (Chain)",
        "action",
        "linear_block",
        inputs=[],
        lua_template="Duel.NegateEffect(ev)",
        defaults={},
        psct_template="negate that effect",
        description="Negates the resolving effect of the active chain link via Duel.NegateEffect(ev).",
    ),
    _b(
        "act_negate_target_monster_effects",
        "Negate Target Monster Effects (Until End Phase)",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "reset", "type": "reset", "default": "RESETS_STANDARD_PHASE_END"},
            {"name": "negate_column_st", "type": "bool", "default": False},
        ],
        lua_template=(
            "local c=e:GetHandler()\n"
            "local tc=Duel.GetFirstTarget()\n"
            "if tc and tc:IsFaceup() and tc:IsRelateToEffect(e) and not tc:IsDisabled() then\n"
            "\tDuel.NegateRelatedChain(tc,RESET_TURN_SET)\n"
            "\tlocal e1=Effect.CreateEffect(c)\n"
            "\te1:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te1:SetCode(EFFECT_DISABLE)\n"
            "\te1:SetReset({reset})\n"
            "\ttc:RegisterEffect(e1)\n"
            "\tlocal e2=Effect.CreateEffect(c)\n"
            "\te2:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)\n"
            "\te2:SetValue(RESET_TURN_SET)\n"
            "\te2:SetReset({reset})\n"
            "\ttc:RegisterEffect(e2)\n"
            "\tif {negate_column_st} and c:IsRelateToEffect(e) and c:IsPreviousPosition(POS_FACEDOWN) then\n"
            "\t\tDuel.BreakEffect()\n"
            "\t\tc:RegisterFlagEffect(id,RESET_CHAIN,0,0)\n"
            "\t\tlocal seq=c:GetSequence()\n"
            "\t\tlocal e3=Effect.CreateEffect(c)\n"
            "\t\te3:SetType(EFFECT_TYPE_FIELD)\n"
            "\t\te3:SetCode(EFFECT_DISABLE)\n"
            "\t\te3:SetTargetRange(LOCATION_ONFIELD,LOCATION_ONFIELD)\n"
            "\t\te3:SetTarget(function(ef,cc) local sseq=seq if cc:IsControler(1-ef:GetHandlerPlayer()) then sseq=4-sseq end return cc:IsSpellTrap() and sseq==cc:GetSequence() and cc:GetFlagEffect(id)==0 end)\n"
            "\t\te3:SetReset(RESET_PHASE|PHASE_END)\n"
            "\t\tDuel.RegisterEffect(e3,tp)\n"
            "\tend\n"
            "end"
        ),
        defaults={
            "target": "tc",
            "reset": "RESETS_STANDARD_PHASE_END",
            "negate_column_st": False,
        },
        psct_template="negate that target's effects until the end of this turn",
        description="Negates a targeted face-up monster's effects until End Phase, with optional same-column Spell/Trap negation.",
    ),
    _b(
        "act_draw_on_opponent_spsummon",
        "Draw on Opponent Special Summon",
        "action",
        "linear_block",
        inputs=[
            {"name": "count", "type": "int", "default": 1},
        ],
        lua_template=(
            "local c=e:GetHandler()\n"
            "local e1=Effect.CreateEffect(c)\n"
            "e1:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)\n"
            "e1:SetProperty(EFFECT_FLAG_DELAY)\n"
            "e1:SetCode(EVENT_SPSUMMON_SUCCESS)\n"
            "e1:SetCondition(function(ef,p,eg,ep,ev,re,r,rp) return eg:IsExists(function(sc) return sc:GetSummonPlayer()==1-p end,1,nil) and (not re:IsHasType(EFFECT_TYPE_ACTIONS) or re:IsHasType(EFFECT_TYPE_CONTINUOUS)) end)\n"
            "e1:SetOperation(function(ef,p) Duel.Draw(p,{count},REASON_EFFECT) end)\n"
            "e1:SetReset(RESET_PHASE|PHASE_END)\n"
            "Duel.RegisterEffect(e1,tp)\n"
            "local e2=Effect.CreateEffect(c)\n"
            "e2:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)\n"
            "e2:SetCode(EVENT_SPSUMMON_SUCCESS)\n"
            "e2:SetCondition(function(ef,p,eg,ep,ev,re,r,rp) return eg:IsExists(function(sc) return sc:GetSummonPlayer()==1-p end,1,nil) and re:IsHasType(EFFECT_TYPE_ACTIONS) and not re:IsHasType(EFFECT_TYPE_CONTINUOUS) end)\n"
            "e2:SetOperation(function(ef,p) Duel.RegisterFlagEffect(p,id,RESET_CHAIN,0,1) end)\n"
            "e2:SetReset(RESET_PHASE|PHASE_END)\n"
            "Duel.RegisterEffect(e2,tp)\n"
            "local e3=Effect.CreateEffect(c)\n"
            "e3:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)\n"
            "e3:SetCode(EVENT_CHAIN_SOLVED)\n"
            "e3:SetCondition(function(ef,p) return Duel.GetFlagEffect(p,id)>0 end)\n"
            "e3:SetOperation(function(ef,p) local n=Duel.GetFlagEffect(p,id) Duel.ResetFlagEffect(p,id) Duel.Draw(p,n*{count},REASON_EFFECT) end)\n"
            "e3:SetReset(RESET_PHASE|PHASE_END)\n"
            "Duel.RegisterEffect(e3,tp)"
        ),
        defaults={"count": 1},
        psct_template="each time your opponent Special Summons a monster(s) this turn, immediately draw {count} card(s)",
        description="Registers a turn-long EVENT_SPSUMMON_SUCCESS trigger to draw card(s) whenever the opponent Special Summons.",
    ),
    _b(
        "act_spsummon_tethered",
        "Special Summon and Tether Card",
        "action",
        "linear_block",
        inputs=[
            {"name": "position", "type": "position", "default": "POS_FACEUP_ATTACK"},
            {"name": "ignore_cond", "type": "bool", "default": False},
        ],
        lua_template=(
            "local c=e:GetHandler()\n"
            "local tc=Duel.GetFirstTarget()\n"
            "if tc and tc:IsRelateToEffect(e) and Duel.SpecialSummonStep(tc,0,tp,tp,{ignore_cond},false,{position}) and c:IsRelateToEffect(e) then\n"
            "\tc:SetCardTarget(tc)\n"
            "end\n"
            "Duel.SpecialSummonComplete()"
        ),
        defaults={"position": "POS_FACEUP_ATTACK", "ignore_cond": False},
        psct_template="Special Summon that target in {position} and tether it to this card",
        description="Special Summons the targeted monster with Duel.SpecialSummonStep and binds it with c:SetCardTarget(tc).",
    ),
    _b(
        "act_spsummon_from_hand_or_deck_negated",
        "Special Summon from Hand/Deck (Negated)",
        "action",
        "linear_block",
        inputs=[
            {"name": "location", "type": "location", "default": "LOCATION_HAND|LOCATION_DECK"},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "cannot_be_synchro_material", "type": "bool", "default": True},
        ],
        lua_template=(
            "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end\n"
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)\n"
            "local g=Duel.SelectMatchingCard(tp,function(sc) return ({filter_expr})(sc) and sc:IsCanBeSpecialSummoned(e,0,tp,false,false,{position}) end,tp,{location},0,1,1,nil)\n"
            "local tc=g:GetFirst()\n"
            "if tc and Duel.SpecialSummonStep(tc,0,tp,tp,false,false,{position}) then\n"
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())\n"
            "\te1:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te1:SetCode(EFFECT_DISABLE)\n"
            "\te1:SetReset(RESET_EVENT|RESETS_STANDARD)\n"
            "\ttc:RegisterEffect(e1,true)\n"
            "\tlocal e2=Effect.CreateEffect(e:GetHandler())\n"
            "\te2:SetType(EFFECT_TYPE_SINGLE)\n"
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)\n"
            "\te2:SetReset(RESET_EVENT|RESETS_STANDARD)\n"
            "\ttc:RegisterEffect(e2,true)\n"
            "\tif {cannot_be_synchro_material} then\n"
            "\t\tlocal e3=Effect.CreateEffect(e:GetHandler())\n"
            "\t\te3:SetType(EFFECT_TYPE_SINGLE)\n"
            "\t\te3:SetCode(EFFECT_CANNOT_BE_SYNCHRO_MATERIAL)\n"
            "\t\te3:SetProperty(EFFECT_FLAG_UNCOPYABLE)\n"
            "\t\te3:SetValue(1)\n"
            "\t\te3:SetReset(RESET_EVENT|RESETS_STANDARD)\n"
            "\t\ttc:RegisterEffect(e3,true)\n"
            "\tend\n"
            "end\n"
            "Duel.SpecialSummonComplete()"
        ),
        defaults={
            "location": "LOCATION_HAND|LOCATION_DECK",
            "filter_expr": "aux.TRUE",
            "position": "POS_FACEUP",
            "cannot_be_synchro_material": True,
        },
        psct_template="Special Summon 1 matching monster from your hand or Deck, negate its effects",
        description="Special Summons 1 monster from hand or Deck with effects negated and optional Synchro Material restriction.",
    ),
    _b(
        "act_return_self_to_deck_top",
        "Place This Card on Top of Deck",
        "action",
        "linear_block",
        inputs=[],
        lua_template=(
            "local c=e:GetHandler()\n"
            "if c:IsRelateToEffect(e) then\n"
            "\tDuel.SendtoDeck(c,nil,SEQ_DECKTOP,REASON_EFFECT)\n"
            "end"
        ),
        defaults={},
        psct_template="place this card on top of your Deck",
        description="Places this card on top of your Deck by effect.",
    ),
    _b(
        "act_register_end_phase_revive_self",
        "Register End Phase Self-Revive",
        "action",
        "linear_block",
        inputs=[
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
        ],
        lua_template=(
            "local c=e:GetHandler()\n"
            "local e1=Effect.CreateEffect(c)\n"
            "e1:SetDescription(aux.Stringid(id,1))\n"
            "e1:SetCategory(CATEGORY_SPECIAL_SUMMON)\n"
            "e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)\n"
            "e1:SetCode(EVENT_PHASE+PHASE_END)\n"
            "e1:SetRange(LOCATION_GRAVE)\n"
            "e1:SetCountLimit(1)\n"
            "e1:SetTarget(function(ef,p,eg,ep,ev,re,r,rp,chk) local sc=ef:GetHandler() if chk==0 then return Duel.GetLocationCount(p,LOCATION_MZONE)>0 and sc:IsCanBeSpecialSummoned(ef,0,p,false,false,{position}) end Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,sc,1,0,0) end)\n"
            "e1:SetOperation(function(ef,p) local sc=ef:GetHandler() if sc:IsRelateToEffect(ef) then Duel.SpecialSummon(sc,0,p,p,false,false,{position}) end end)\n"
            "e1:SetReset(RESET_EVENT|RESETS_STANDARD|RESET_PHASE|PHASE_END)\n"
            "c:RegisterEffect(e1)"
        ),
        defaults={"position": "POS_FACEUP"},
        psct_template="during the End Phase, if this card is in the GY because it was Tributed this turn: Special Summon it",
        description="Registers an End Phase trigger to Special Summon this card from the GY.",
    ),
    _b(
        "cont_trap_act_in_hand",
        "Activate Trap from Hand",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "condition_expr", "type": "lua_expr", "default": "Duel.GetFieldGroupCount(e:GetHandlerPlayer(),LOCATION_ONFIELD,0)==0"},
        ],
        lua_template=(
            "local e_hand=Effect.CreateEffect(c)\n"
            "e_hand:SetDescription(aux.Stringid(id,0))\n"
            "e_hand:SetType(EFFECT_TYPE_SINGLE)\n"
            "e_hand:SetCode(EFFECT_TRAP_ACT_IN_HAND)\n"
            "e_hand:SetCondition(function(e) return {condition_expr} end)\n"
            "c:RegisterEffect(e_hand)"
        ),
        defaults={
            "condition_expr": "Duel.GetFieldGroupCount(e:GetHandlerPlayer(),LOCATION_ONFIELD,0)==0",
        },
        psct_template="If you control no cards, you can activate this card from your hand.",
        description="Allows a Trap Card to be activated from the hand while the given condition holds.",
    ),
    _b(
        "cont_atk_per_linked_monster",
        "ATK Gain Per Linked Monster",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "per_monster", "type": "int", "default": 500},
            {"name": "filter_expr", "type": "lua_expr", "default": "Card.IsMonster"},
        ],
        lua_template=(
            "local e_lnk=Effect.CreateEffect(c)\n"
            "e_lnk:SetType(EFFECT_TYPE_SINGLE)\n"
            "e_lnk:SetCode(EFFECT_UPDATE_ATTACK)\n"
            "e_lnk:SetProperty(EFFECT_FLAG_SINGLE_RANGE)\n"
            "e_lnk:SetRange(LOCATION_MZONE)\n"
            "e_lnk:SetValue(function(e,sc) return sc:GetLinkedGroup():FilterCount({filter_expr},nil)*{per_monster} end)\n"
            "c:RegisterEffect(e_lnk)"
        ),
        defaults={"per_monster": 500, "filter_expr": "Card.IsMonster"},
        psct_template="Gains {per_monster} ATK for each monster this card points to.",
        description="Continuously increases this Link Monster's ATK per matching monster it points to.",
    ),
    # =========================================================================
    # Universal Semantic Preset Block Library
    # =========================================================================
    # --- Dynamic Sub-Effect Builders ---
    _b(
        "act_apply_card_modifier",
        "Apply Card Modifier Sub-Effect",
        "action",
        "linear_block",
        inputs=[
            {"name": "effect_type", "type": "effect_type", "default": "EFFECT_TYPE_SINGLE"},
            {"name": "code", "type": "effect_code", "default": "EFFECT_UPDATE_ATTACK"},
            {"name": "value", "type": "any", "default": "0"},
            {"name": "property", "type": "lua_expr", "default": "0"},
            {"name": "range", "type": "location", "default": "0"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT|RESETS_STANDARD"},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "description", "type": "lua_expr", "default": "0"},
            {"name": "condition_expr", "type": "lua_expr", "default": "nil"},
            {"name": "forced", "type": "bool", "default": False},
        ],
        lua_template=(
            "local e_mod=Effect.CreateEffect(e:GetHandler())\n"
            "e_mod:SetType({effect_type})\n"
            "e_mod:SetCode({code})\n"
            "e_mod:SetValue({value})\n"
            "if {property}~=0 then e_mod:SetProperty({property}) end\n"
            "if {range}~=0 then e_mod:SetRange({range}) end\n"
            "if {reset}~=0 then e_mod:SetReset({reset}) end\n"
            "if {description}~=0 then e_mod:SetDescription({description}) end\n"
            "if {condition_expr}~=nil then e_mod:SetCondition({condition_expr}) end\n"
            "{target}:RegisterEffect(e_mod,{forced})"
        ),
        defaults={
            "effect_type": "EFFECT_TYPE_SINGLE",
            "code": "EFFECT_UPDATE_ATTACK",
            "value": "0",
            "property": "0",
            "range": "0",
            "reset": "RESET_EVENT|RESETS_STANDARD",
            "target": "tc",
            "description": "0",
            "condition_expr": "nil",
            "forced": False,
        },
        psct_template="apply modifier {code} ({value}) to {target}",
        description="Creates and registers a SINGLE or EQUIP sub-effect modifier onto a target card.",
    ),
    _b(
        "act_apply_field_modifier",
        "Apply Field / Lingering Modifier",
        "action",
        "linear_block",
        inputs=[
            {"name": "effect_type", "type": "effect_type", "default": "EFFECT_TYPE_FIELD"},
            {"name": "code", "type": "effect_code", "default": "EFFECT_CANNOT_SPECIAL_SUMMON"},
            {"name": "property", "type": "lua_expr", "default": "EFFECT_FLAG_PLAYER_TARGET"},
            {"name": "target_range_self", "type": "location", "default": "1"},
            {"name": "target_range_opp", "type": "location", "default": "0"},
            {"name": "target_expr", "type": "lua_expr", "default": "nil"},
            {"name": "value", "type": "any", "default": "1"},
            {"name": "condition_expr", "type": "lua_expr", "default": "nil"},
            {"name": "operation_expr", "type": "lua_expr", "default": "nil"},
            {"name": "reset", "type": "reset", "default": "RESET_PHASE|PHASE_END"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "description", "type": "lua_expr", "default": "0"},
            {"name": "count_limit", "type": "int", "default": 0},
            {"name": "label", "type": "lua_expr", "default": "0"},
        ],
        lua_template=(
            "local e_fld=Effect.CreateEffect(e:GetHandler())\n"
            "e_fld:SetType({effect_type})\n"
            "if {code}~=0 then e_fld:SetCode({code}) end\n"
            "if {property}~=0 then e_fld:SetProperty({property}) end\n"
            "e_fld:SetTargetRange({target_range_self},{target_range_opp})\n"
            "if {target_expr}~=nil then e_fld:SetTarget({target_expr}) end\n"
            "e_fld:SetValue({value})\n"
            "if {condition_expr}~=nil then e_fld:SetCondition({condition_expr}) end\n"
            "if {operation_expr}~=nil then e_fld:SetOperation({operation_expr}) end\n"
            "if {reset}~=0 then e_fld:SetReset({reset}) end\n"
            "if {description}~=0 then e_fld:SetDescription({description}) end\n"
            "if {count_limit}>0 then e_fld:SetCountLimit({count_limit}) end\n"
            "if {label}~=0 then e_fld:SetLabel({label}) end\n"
            "Duel.RegisterEffect(e_fld,{player})"
        ),
        defaults={
            "effect_type": "EFFECT_TYPE_FIELD",
            "code": "EFFECT_CANNOT_SPECIAL_SUMMON",
            "property": "EFFECT_FLAG_PLAYER_TARGET",
            "target_range_self": "1",
            "target_range_opp": "0",
            "target_expr": "nil",
            "value": "1",
            "condition_expr": "nil",
            "operation_expr": "nil",
            "reset": "RESET_PHASE|PHASE_END",
            "player": "tp",
            "description": "0",
            "count_limit": 0,
            "label": "0",
        },
        psct_template="register field effect {code} for {player}",
        description="Creates and registers a FIELD, FIELD+CONTINUOUS, or FIELD+TRIGGER sub-effect via Duel.RegisterEffect.",
    ),
    _b(
        "act_clone_effect_modifier",
        "Clone and Register Sub-Effect",
        "action",
        "linear_block",
        inputs=[
            {"name": "source_var", "type": "string", "default": "e1"},
            {"name": "code", "type": "effect_code", "default": "EFFECT_UPDATE_DEFENSE"},
            {"name": "value", "type": "any", "default": "0"},
            {"name": "property", "type": "lua_expr", "default": "0"},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "register_mode", "type": "string", "default": "card"},
        ],
        lua_template=(
            "local e_cl={source_var}:Clone()\n"
            "if {code}~=0 then e_cl:SetCode({code}) end\n"
            "e_cl:SetValue({value})\n"
            "if {property}~=0 then e_cl:SetProperty({property}) end\n"
            'if "{register_mode}"=="duel" then\n'
            "\tDuel.RegisterEffect(e_cl,{target})\n"
            'elseif "{register_mode}"=="card_forced" then\n'
            "\t{target}:RegisterEffect(e_cl,true)\n"
            "else\n"
            "\t{target}:RegisterEffect(e_cl)\n"
            "end"
        ),
        defaults={
            "source_var": "e1",
            "code": "EFFECT_UPDATE_DEFENSE",
            "value": "0",
            "property": "0",
            "target": "tc",
            "register_mode": "card",
        },
        psct_template="clone {source_var} as {code} onto {target}",
        description="Clones an existing sub-effect with updated code/value/property and registers it onto a card or duel.",
    ),
    # --- Universal Yu-Gi-Oh! Game Actions ---
    _b(
        "act_select_cards",
        "Select or Gather Cards",
        "action",
        "linear_block",
        inputs=[
            {"name": "var_name", "type": "string", "default": "g"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "loc_self", "type": "location", "default": "LOCATION_DECK"},
            {"name": "loc_opp", "type": "location", "default": "0"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "exclude", "type": "lua_expr", "default": "nil"},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
            {"name": "hint_msg", "type": "lua_expr", "default": "HINTMSG_SELECT"},
            {"name": "mode", "type": "string", "default": "select"},
        ],
        lua_template=(
            "local {var_name}\n"
            'if "{mode}"=="matching_group" then\n'
            "\t{var_name}=Duel.GetMatchingGroup({filter_expr},{player},{loc_self},{loc_opp},{exclude}{extra_args})\n"
            'elseif "{mode}"=="first_target" then\n'
            "\t{var_name}=Duel.GetFirstTarget()\n"
            'elseif "{mode}"=="target_cards" then\n'
            "\t{var_name}=Duel.GetTargetCards(e)\n"
            'elseif "{mode}"=="field_group" then\n'
            "\t{var_name}=Duel.GetFieldGroup({player},{loc_self},{loc_opp})\n"
            'elseif "{mode}"=="overlay_group" then\n'
            "\t{var_name}=Duel.GetOverlayGroup({player},{loc_self},{loc_opp})\n"
            'elseif "{mode}"=="label_object" then\n'
            "\t{var_name}=e:GetLabelObject()\n"
            "else\n"
            "\tDuel.Hint(HINT_SELECTMSG,{player},{hint_msg})\n"
            "\t{var_name}=Duel.SelectMatchingCard({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{exclude}{extra_args})\n"
            "end"
        ),
        defaults={
            "var_name": "g",
            "player": "tp",
            "filter_expr": "aux.TRUE",
            "loc_self": "LOCATION_DECK",
            "loc_opp": "0",
            "min_count": 1,
            "max_count": 1,
            "exclude": "nil",
            "extra_args": "",
            "hint_msg": "HINTMSG_SELECT",
            "mode": "select",
        },
        psct_template="choose {min_count} to {max_count} matching card(s)",
        description="Selects or gathers card(s) via SelectMatchingCard, GetMatchingGroup, GetFirstTarget, GetTargetCards, GetFieldGroup, GetOverlayGroup, or GetLabelObject.",
    ),
    _b(
        "act_special_summon_card",
        "Special Summon Card(s) (Generalized)",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "sum_type", "type": "summon_type", "default": "0"},
            {"name": "sum_player", "type": "player", "default": "tp"},
            {"name": "target_player", "type": "player", "default": "tp"},
            {"name": "ignore_cond", "type": "bool", "default": False},
            {"name": "ignore_limit", "type": "bool", "default": False},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "step_only", "type": "bool", "default": False},
            {"name": "zone", "type": "lua_expr", "default": "0xff"},
            {"name": "complete", "type": "bool", "default": True},
        ],
        lua_template=(
            "if {step_only} then\n"
            "\tDuel.SpecialSummonStep({target},{sum_type},{sum_player},{target_player},{ignore_cond},{ignore_limit},{position},{zone})\n"
            "\tif {complete} then Duel.SpecialSummonComplete() end\n"
            "else\n"
            "\tDuel.SpecialSummon({target},{sum_type},{sum_player},{target_player},{ignore_cond},{ignore_limit},{position},{zone})\n"
            "end"
        ),
        defaults={
            "target": "tc",
            "sum_type": "0",
            "sum_player": "tp",
            "target_player": "tp",
            "ignore_cond": False,
            "ignore_limit": False,
            "position": "POS_FACEUP",
            "step_only": False,
            "zone": "0xff",
            "complete": True,
        },
        psct_template="Special Summon {target} in {position}",
        description="Generalized Special Summon or SpecialSummonStep with full summon type, player, ignore flags, position, and zone control.",
    ),
    _b(
        "act_move_cards",
        "Move Card(s) Between Zones",
        "action",
        "linear_block",
        inputs=[
            {"name": "action", "type": "string", "default": "to_grave"},
            {"name": "target", "type": "card_ref", "default": "g"},
            {"name": "player", "type": "player", "default": "nil"},
            {"name": "position_or_seq", "type": "lua_expr", "default": "POS_FACEUP"},
            {"name": "reason", "type": "reason", "default": "REASON_EFFECT"},
            {"name": "confirm_to_opponent", "type": "bool", "default": False},
        ],
        lua_template=(
            'if "{action}"=="to_hand" then\n'
            "\tif Duel.SendtoHand({target},{player},{reason})>0 and {confirm_to_opponent} then\n"
            "\t\tDuel.ConfirmCards(1-tp,{target})\n"
            "\tend\n"
            'elseif "{action}"=="to_deck" then\n'
            "\tDuel.SendtoDeck({target},{player},{position_or_seq},{reason})\n"
            'elseif "{action}"=="banish" then\n'
            "\tDuel.Remove({target},{position_or_seq},{reason})\n"
            'elseif "{action}"=="destroy" then\n'
            "\tDuel.Destroy({target},{reason})\n"
            'elseif "{action}"=="release" then\n'
            "\tDuel.Release({target},{reason})\n"
            "else\n"
            "\tDuel.SendtoGrave({target},{reason})\n"
            "end"
        ),
        defaults={
            "action": "to_grave",
            "target": "g",
            "player": "nil",
            "position_or_seq": "POS_FACEUP",
            "reason": "REASON_EFFECT",
            "confirm_to_opponent": False,
        },
        psct_template="move {target} ({action})",
        description="Moves card(s) via SendtoHand, SendtoGrave, SendtoDeck, Remove, Destroy, or Release.",
    ),
    _b(
        "act_change_position",
        "Change Card Position (Generalized)",
        "action",
        "linear_block",
        inputs=[
            {"name": "target", "type": "card_ref", "default": "g"},
            {"name": "pos_atk", "type": "position", "default": "POS_FACEUP_DEFENSE"},
            {"name": "pos_facedown_atk", "type": "position", "default": "POS_FACEDOWN_DEFENSE"},
            {"name": "pos_def", "type": "position", "default": "POS_FACEUP_ATTACK"},
            {"name": "pos_facedown_def", "type": "position", "default": "POS_FACEDOWN_ATTACK"},
            {"name": "no_flip", "type": "bool", "default": False},
        ],
        lua_template="Duel.ChangePosition({target},{pos_atk},{pos_facedown_atk},{pos_def},{pos_facedown_def},{no_flip})",
        defaults={
            "target": "g",
            "pos_atk": "POS_FACEUP_DEFENSE",
            "pos_facedown_atk": "POS_FACEDOWN_DEFENSE",
            "pos_def": "POS_FACEUP_ATTACK",
            "pos_facedown_def": "POS_FACEDOWN_ATTACK",
            "no_flip": False,
        },
        psct_template="change the battle position of {target}",
        description="Changes battle position(s) of card(s) with full position mapping and no_flip control.",
    ),
    _b(
        "act_equip_card",
        "Equip Card (Generalized)",
        "action",
        "linear_block",
        inputs=[
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "equip_card", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "target_monster", "type": "card_ref", "default": "tc"},
            {"name": "up", "type": "bool", "default": True},
            {"name": "step", "type": "bool", "default": False},
        ],
        lua_template="Duel.Equip({player},{equip_card},{target_monster},{up},{step})",
        defaults={
            "player": "tp",
            "equip_card": "e:GetHandler()",
            "target_monster": "tc",
            "up": True,
            "step": False,
        },
        psct_template="equip {equip_card} to {target_monster}",
        description="Equips a card to a monster with explicit face-up and step options.",
    ),
    _b(
        "act_xyz_overlay",
        "Xyz Material Attach / Detach",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "attach"},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "materials_or_player", "type": "lua_expr", "default": "g"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "reason", "type": "reason", "default": "REASON_EFFECT"},
        ],
        lua_template=(
            'if "{mode}"=="detach" then\n'
            "\t{target}:RemoveOverlayCard({materials_or_player},{min_count},{max_count},{reason})\n"
            "else\n"
            "\tDuel.Overlay({target},{materials_or_player})\n"
            "end"
        ),
        defaults={
            "mode": "attach",
            "target": "e:GetHandler()",
            "materials_or_player": "g",
            "min_count": 1,
            "max_count": 1,
            "reason": "REASON_EFFECT",
        },
        psct_template="{mode} Xyz Material(s) on {target}",
        description="Attaches Xyz Materials via Duel.Overlay or detaches via RemoveOverlayCard.",
    ),
    _b(
        "act_place_or_set_card",
        "Place, Set, or Move Card Sequence",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "move_to_field"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "dest_player", "type": "player", "default": "tp"},
            {"name": "location", "type": "location", "default": "LOCATION_SZONE"},
            {"name": "position", "type": "position", "default": "POS_FACEUP"},
            {"name": "enabled_or_seq", "type": "lua_expr", "default": "true"},
        ],
        lua_template=(
            'if "{mode}"=="sset" then\n'
            "\tDuel.SSet({player},{target},{dest_player})\n"
            'elseif "{mode}"=="move_sequence" then\n'
            "\tDuel.MoveSequence({target},{enabled_or_seq})\n"
            "else\n"
            "\tDuel.MoveToField({target},{player},{dest_player},{location},{position},{enabled_or_seq})\n"
            "end"
        ),
        defaults={
            "mode": "move_to_field",
            "player": "tp",
            "target": "tc",
            "dest_player": "tp",
            "location": "LOCATION_SZONE",
            "position": "POS_FACEUP",
            "enabled_or_seq": "true",
        },
        psct_template="place or Set {target} on the field",
        description="Moves a card onto the field (MoveToField), Sets it (SSet), or changes its zone sequence (MoveSequence).",
    ),
    _b(
        "act_control_op",
        "Take or Swap Control",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "take"},
            {"name": "target", "type": "card_ref", "default": "tc"},
            {"name": "target2", "type": "card_ref", "default": "tc2"},
            {"name": "phase", "type": "phase", "default": "PHASE_END"},
            {"name": "reset_count", "type": "int", "default": 1},
            {"name": "zone", "type": "lua_expr", "default": "0xff"},
        ],
        lua_template=(
            'if "{mode}"=="swap" then\n'
            "\tDuel.SwapControl({target},{target2},{phase},{reset_count})\n"
            "else\n"
            "\tDuel.GetControl({target},tp,{phase},{reset_count},{zone})\n"
            "end"
        ),
        defaults={
            "mode": "take",
            "target": "tc",
            "target2": "tc2",
            "phase": "PHASE_END",
            "reset_count": 1,
            "zone": "0xff",
        },
        psct_template="take or swap control of {target}",
        description="Takes control of a monster (Duel.GetControl) or swaps control of two monsters (Duel.SwapControl).",
    ),
    _b(
        "act_discard_or_mill",
        "Discard from Hand or Mill Deck",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "discard_hand"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "reason", "type": "reason", "default": "REASON_EFFECT|REASON_DISCARD"},
            {"name": "exclude", "type": "lua_expr", "default": "nil"},
        ],
        lua_template=(
            'if "{mode}"=="mill" then\n'
            "\tDuel.DiscardDeck({player},{min_count},{reason})\n"
            "else\n"
            "\tDuel.DiscardHand({player},{filter_expr},{min_count},{max_count},{reason},{exclude})\n"
            "end"
        ),
        defaults={
            "mode": "discard_hand",
            "player": "tp",
            "filter_expr": "aux.TRUE",
            "min_count": 1,
            "max_count": 1,
            "reason": "REASON_EFFECT|REASON_DISCARD",
            "exclude": "nil",
        },
        psct_template="discard or mill {min_count} card(s)",
        description="Discards from hand (Duel.DiscardHand) or sends top cards of Deck to GY (Duel.DiscardDeck).",
    ),
    _b(
        "act_lp_op",
        "Modify Life Points",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "damage"},
            {"name": "player", "type": "player", "default": "1-tp"},
            {"name": "amount", "type": "int_expr", "default": 500},
            {"name": "reason", "type": "reason", "default": "REASON_EFFECT"},
            {"name": "step", "type": "bool", "default": False},
        ],
        lua_template=(
            'if "{mode}"=="recover" then\n'
            "\tDuel.Recover({player},{amount},{reason},{step})\n"
            'elseif "{mode}"=="set_lp" then\n'
            "\tDuel.SetLP({player},{amount})\n"
            'elseif "{mode}"=="pay_lp" then\n'
            "\tDuel.PayLPCost({player},{amount})\n"
            "else\n"
            "\tDuel.Damage({player},{amount},{reason},{step})\n"
            "end"
        ),
        defaults={
            "mode": "damage",
            "player": "1-tp",
            "amount": 500,
            "reason": "REASON_EFFECT",
            "step": False,
        },
        psct_template="{mode} {amount} LP for {player}",
        description="Inflicts damage, recovers LP, sets LP, or pays LP cost.",
    ),
    _b(
        "act_counter_op",
        "Add or Remove Counters",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "add"},
            {"name": "target", "type": "card_ref", "default": "e:GetHandler()"},
            {"name": "counter_type", "type": "hex", "default": "0x1e00"},
            {"name": "count", "type": "int_expr", "default": 1},
            {"name": "reason", "type": "reason", "default": "REASON_EFFECT"},
        ],
        lua_template=(
            'if "{mode}"=="remove" then\n'
            "\t{target}:RemoveCounter(tp,{counter_type},{count},{reason})\n"
            "else\n"
            "\t{target}:AddCounter({counter_type},{count})\n"
            "end"
        ),
        defaults={
            "mode": "add",
            "target": "e:GetHandler()",
            "counter_type": "0x1e00",
            "count": 1,
            "reason": "REASON_EFFECT",
        },
        psct_template="{mode} {count} Counter(s) on {target}",
        description="Adds or removes counters on a card.",
    ),
    _b(
        "act_flag_effect",
        "Register or Reset Flag Effect",
        "action",
        "linear_block",
        inputs=[
            {"name": "scope", "type": "string", "default": "card"},
            {"name": "target_or_player", "type": "lua_expr", "default": "e:GetHandler()"},
            {"name": "code", "type": "lua_expr", "default": "id"},
            {"name": "reset", "type": "reset", "default": "RESET_EVENT|RESETS_STANDARD"},
            {"name": "property", "type": "lua_expr", "default": "0"},
            {"name": "reset_count", "type": "int", "default": 1},
            {"name": "label", "type": "lua_expr", "default": "0"},
            {"name": "mode", "type": "string", "default": "register"},
        ],
        lua_template=(
            'if "{scope}"=="duel" then\n'
            '\tif "{mode}"=="reset" then\n'
            "\t\tDuel.ResetFlagEffect({target_or_player},{code})\n"
            "\telse\n"
            "\t\tDuel.RegisterFlagEffect({target_or_player},{code},{reset},{property},{reset_count},{label})\n"
            "\tend\n"
            "else\n"
            '\tif "{mode}"=="reset" then\n'
            "\t\t{target_or_player}:ResetFlagEffect({code})\n"
            "\telse\n"
            "\t\t{target_or_player}:RegisterFlagEffect({code},{reset},{property},{reset_count},{label})\n"
            "\tend\n"
            "end"
        ),
        defaults={
            "scope": "card",
            "target_or_player": "e:GetHandler()",
            "code": "id",
            "reset": "RESET_EVENT|RESETS_STANDARD",
            "property": "0",
            "reset_count": 1,
            "label": "0",
            "mode": "register",
        },
        psct_template="{mode} flag effect {code}",
        description="Registers or resets a card or player flag effect.",
    ),
    _b(
        "act_deck_manip",
        "Deck / Hand / Extra Manipulation",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "confirm_decktop"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "target_or_count", "type": "lua_expr", "default": "1"},
        ],
        lua_template=(
            'if "{mode}"=="sort_decktop" then\n'
            "\tDuel.SortDecktop({player},{player},{target_or_count})\n"
            'elseif "{mode}"=="shuffle_deck" then\n'
            "\tDuel.ShuffleDeck({player})\n"
            'elseif "{mode}"=="shuffle_hand" then\n'
            "\tDuel.ShuffleHand({player})\n"
            'elseif "{mode}"=="shuffle_extra" then\n'
            "\tDuel.ShuffleExtra({player})\n"
            'elseif "{mode}"=="confirm_cards" then\n'
            "\tDuel.ConfirmCards({player},{target_or_count})\n"
            "else\n"
            "\tDuel.ConfirmDecktop({player},{target_or_count})\n"
            "end"
        ),
        defaults={
            "mode": "confirm_decktop",
            "player": "tp",
            "target_or_count": "1",
        },
        psct_template="{mode} for {player}",
        description="Confirms, sorts, or shuffles the Deck, Hand, Extra Deck, or revealed cards.",
    ),
    _b(
        "act_random_chance",
        "Coin, Dice, or Player Declaration",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "toss_coin"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "args_expr", "type": "lua_expr", "default": "1"},
            {"name": "var_name", "type": "string", "default": "res"},
        ],
        lua_template=(
            "local {var_name}\n"
            'if "{mode}"=="toss_dice" then\n'
            "\t{var_name}=Duel.TossDice({player},{args_expr})\n"
            'elseif "{mode}"=="announce_number" then\n'
            "\t{var_name}=Duel.AnnounceNumber({player},{args_expr})\n"
            'elseif "{mode}"=="announce_race" then\n'
            "\t{var_name}=Duel.AnnounceRace({player},{args_expr})\n"
            'elseif "{mode}"=="announce_attribute" then\n'
            "\t{var_name}=Duel.AnnounceAttribute({player},{args_expr})\n"
            'elseif "{mode}"=="announce_card" then\n'
            "\t{var_name}=Duel.AnnounceCard({player},{args_expr})\n"
            'elseif "{mode}"=="announce_level" then\n'
            "\t{var_name}=Duel.AnnounceLevel({player},{args_expr})\n"
            "else\n"
            "\t{var_name}=Duel.TossCoin({player},{args_expr})\n"
            "end"
        ),
        defaults={
            "mode": "toss_coin",
            "player": "tp",
            "args_expr": "1",
            "var_name": "res",
        },
        psct_template="perform {mode} for {player}",
        description="Tosses coins, rolls dice, or prompts player to announce a number, Type, Attribute, card name, or Level.",
    ),
    _b(
        "act_create_token",
        "Create Token Card",
        "action",
        "linear_block",
        inputs=[
            {"name": "var_name", "type": "string", "default": "token"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "token_code", "type": "card_code", "default": "990000001"},
        ],
        lua_template="local {var_name}=Duel.CreateToken({player},{token_code})",
        defaults={"var_name": "token", "player": "tp", "token_code": "990000001"},
        psct_template="create Token {token_code}",
        description="Creates a Monster Token object bound to a local variable via Duel.CreateToken.",
    ),
    _b(
        "act_negate_op",
        "Negate Attack / Activation / Effect / Summon",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "activation"},
            {"name": "target_expr", "type": "lua_expr", "default": "ev"},
            {"name": "reset", "type": "reset", "default": "RESET_TURN_SET"},
        ],
        lua_template=(
            'if "{mode}"=="attack" then\n'
            "\tDuel.NegateAttack()\n"
            'elseif "{mode}"=="effect" then\n'
            "\tDuel.NegateEffect({target_expr})\n"
            'elseif "{mode}"=="related_chain" then\n'
            "\tDuel.NegateRelatedChain({target_expr},{reset})\n"
            'elseif "{mode}"=="summon" then\n'
            "\tDuel.NegateSummon({target_expr})\n"
            "else\n"
            "\tDuel.NegateActivation({target_expr})\n"
            "end"
        ),
        defaults={
            "mode": "activation",
            "target_expr": "ev",
            "reset": "RESET_TURN_SET",
        },
        psct_template="negate {mode}",
        description="Negates an attack, chain activation, chain effect, related chain, or inherent summon.",
    ),
    _b(
        "act_break_effect",
        "Break Effect (PSCT 'then')",
        "action",
        "linear_block",
        inputs=[],
        lua_template="Duel.BreakEffect()",
        defaults={},
        psct_template="then",
        description="Inserts a Duel.BreakEffect() timing separation between sequential resolution steps.",
    ),
    _b(
        "act_ui_hint",
        "Show UI / Selection Hint",
        "action",
        "linear_block",
        inputs=[
            {"name": "hint_type", "type": "lua_expr", "default": "HINT_SELECTMSG"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "message_expr", "type": "lua_expr", "default": "HINTMSG_TARGET"},
        ],
        lua_template=(
            'if "{hint_type}"=="client_hint" then\n'
            "\taux.RegisterClientHint(e:GetHandler(),nil,{player},1,0,{message_expr},nil)\n"
            "else\n"
            "\tDuel.Hint({hint_type},{player},{message_expr})\n"
            "end"
        ),
        defaults={
            "hint_type": "HINT_SELECTMSG",
            "player": "tp",
            "message_expr": "HINTMSG_TARGET",
        },
        psct_template="display hint to {player}",
        description="Displays a Duel.Hint prompt or registers a client hint via aux.RegisterClientHint.",
    ),
    _b(
        "act_set_effect_label",
        "Set Effect Label or Card Target",
        "action",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "set_label"},
            {"name": "target", "type": "card_ref", "default": "e"},
            {"name": "value_expr", "type": "lua_expr", "default": "0"},
        ],
        lua_template=(
            'if "{mode}"=="set_label_object" then\n'
            "\t{target}:SetLabelObject({value_expr})\n"
            'elseif "{mode}"=="set_card_target" then\n'
            "\t{target}:SetCardTarget({value_expr})\n"
            'elseif "{mode}"=="cancel_card_target" then\n'
            "\t{target}:CancelCardTarget({value_expr})\n"
            "else\n"
            "\t{target}:SetLabel({value_expr})\n"
            "end"
        ),
        defaults={
            "mode": "set_label",
            "target": "e",
            "value_expr": "0",
        },
        psct_template="track {value_expr} on {target}",
        description="Stores an integer label or object on an Effect, or sets/cancels a persistent Card target.",
    ),
    _b(
        "act_guard_return",
        "Early-Exit Guard Return",
        "action",
        "linear_block",
        inputs=[
            {"name": "condition_expr", "type": "lua_expr", "default": "false"},
            {"name": "return_expr", "type": "lua_expr", "default": ""},
            {"name": "negated", "type": "bool", "default": False},
        ],
        lua_template=(
            "if {negated} then\n"
            "\tif not ({condition_expr}) then return {return_expr} end\n"
            "else\n"
            "\tif {condition_expr} then return {return_expr} end\n"
            "end"
        ),
        defaults={
            "condition_expr": "false",
            "return_expr": "",
            "negated": False,
        },
        psct_template="if {condition_expr} holds, stop",
        description="Early-exit guard that returns from the current callback when the condition (or its negation) holds.",
    ),
    _b(
        "act_bind_value",
        "Bind Local Value",
        "action",
        "linear_block",
        inputs=[
            {"name": "var_name", "type": "string", "default": "val"},
            {"name": "value_expr", "type": "lua_expr", "default": "0"},
            {"name": "kind", "type": "string", "default": "value"},
        ],
        lua_template="local {var_name}={value_expr}",
        defaults={"var_name": "val", "value_expr": "0", "kind": "value"},
        psct_template="compute {var_name} as {value_expr}",
        description="Binds a structured local card, group, count, flag, or value expression.",
    ),
    _b(
        "act_group_op",
        "Group / Card Collection Operation",
        "action",
        "linear_block",
        inputs=[
            {"name": "op", "type": "string", "default": "AddCard"},
            {"name": "target", "type": "card_ref", "default": "g"},
            {"name": "arg_expr", "type": "lua_expr", "default": "tc"},
        ],
        lua_template=(
            'if "{op}"=="GetFirst" or "{op}"=="GetNext" or "{op}"=="DeleteGroup" or "{op}"=="KeepAlive" or "{op}"=="Clear" then\n'
            "\t{target}:{op}()\n"
            "else\n"
            "\t{target}:{op}({arg_expr})\n"
            "end"
        ),
        defaults={"op": "AddCard", "target": "g", "arg_expr": "tc"},
        psct_template="{op} on {target}",
        description="Applies a Group or Card collection operation such as AddCard, RemoveCard, Merge, Sub, Filter, or Clear.",
    ),
    # --- Structured Visual Loops ---
    _b(
        "loop_for_each_card",
        "For Each Card in Iterator",
        "branch",
        "branch_node",
        inputs=[
            {"name": "var_name", "type": "string", "default": "tc"},
            {"name": "iter_expr", "type": "lua_expr", "default": "aux.Next(g)"},
        ],
        branches=[{"name": "steps"}],
        lua_template="for {var_name} in {iter_expr} do\nend",
        defaults={"var_name": "tc", "iter_expr": "aux.Next(g)"},
        psct_template="for each {var_name} in {iter_expr}, {steps}",
        description="Iterates over each card yielded by an iterator expression such as aux.Next(g) or g:Iter().",
    ),
    _b(
        "loop_numeric",
        "Numeric For Loop",
        "branch",
        "branch_node",
        inputs=[
            {"name": "var_name", "type": "string", "default": "i"},
            {"name": "start_expr", "type": "int_expr", "default": "1"},
            {"name": "end_expr", "type": "int_expr", "default": "1"},
            {"name": "step_expr", "type": "int_expr", "default": "1"},
        ],
        branches=[{"name": "steps"}],
        lua_template="for {var_name}={start_expr},{end_expr},{step_expr} do\nend",
        defaults={
            "var_name": "i",
            "start_expr": "1",
            "end_expr": "1",
            "step_expr": "1",
        },
        psct_template="repeat from {start_expr} to {end_expr}: {steps}",
        description="Repeats nested steps over a numeric range with explicit start, end, and step.",
    ),
    # --- Generalized Target & Cost Blocks ---
    _b(
        "target_select_cards",
        "Select Target Card(s) (Generalized)",
        "target",
        "linear_block",
        inputs=[
            {"name": "var_name", "type": "string", "default": "g"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "loc_self", "type": "location", "default": "0"},
            {"name": "loc_opp", "type": "location", "default": "LOCATION_ONFIELD"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "exclude", "type": "lua_expr", "default": "nil"},
            {"name": "extra_args", "type": "lua_expr", "default": ""},
            {"name": "hint_msg", "type": "lua_expr", "default": "HINTMSG_TARGET"},
            {"name": "chkc_expr", "type": "lua_expr", "default": "true"},
            {"name": "chk0_expr", "type": "lua_expr", "default": "true"},
        ],
        lua_template=(
            "if chkc then return {chkc_expr} end\n"
            "if chk==0 then return {chk0_expr} and Duel.IsExistingTarget({filter_expr},{player},{loc_self},{loc_opp},{min_count},{exclude}{extra_args}) end\n"
            "Duel.Hint(HINT_SELECTMSG,{player},{hint_msg})\n"
            "local {var_name}=Duel.SelectTarget({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{exclude}{extra_args})"
        ),
        defaults={
            "var_name": "g",
            "player": "tp",
            "filter_expr": "aux.TRUE",
            "loc_self": "0",
            "loc_opp": "LOCATION_ONFIELD",
            "min_count": 1,
            "max_count": 1,
            "exclude": "nil",
            "extra_args": "",
            "hint_msg": "HINTMSG_TARGET",
            "chkc_expr": "true",
            "chk0_expr": "true",
        },
        psct_template="target {min_count} to {max_count} matching card(s)",
        description="Generalized targeting block supporting custom chkc/chk==0 checks, exclusions, extra args, and hint messages.",
    ),
    _b(
        "target_check_requirement",
        "Target Legality / chkc Requirement",
        "target",
        "linear_block",
        inputs=[
            {"name": "check_expr", "type": "lua_expr", "default": "true"},
            {"name": "chkc_expr", "type": "lua_expr", "default": "false"},
        ],
        lua_template=(
            "if chkc then return {chkc_expr} end\n"
            "if chk==0 then return {check_expr} end"
        ),
        defaults={"check_expr": "true", "chkc_expr": "false"},
        psct_template="verify activation legality",
        description="Emits chkc and chk==0 legality checks inside an effect's target callback.",
    ),
    _b(
        "target_operation_info",
        "Set Operation Info / Possible Info",
        "target",
        "linear_block",
        inputs=[
            {"name": "possible", "type": "bool", "default": False},
            {"name": "chain_index", "type": "int", "default": 0},
            {"name": "category", "type": "category", "default": "CATEGORY_DESTROY"},
            {"name": "targets_expr", "type": "lua_expr", "default": "g"},
            {"name": "count_expr", "type": "int_expr", "default": "#g"},
            {"name": "player_expr", "type": "player", "default": "0"},
            {"name": "location_expr", "type": "location", "default": "0"},
        ],
        lua_template=(
            "if {possible} then\n"
            "\tDuel.SetPossibleOperationInfo({chain_index},{category},{targets_expr},{count_expr},{player_expr},{location_expr})\n"
            "else\n"
            "\tDuel.SetOperationInfo({chain_index},{category},{targets_expr},{count_expr},{player_expr},{location_expr})\n"
            "end"
        ),
        defaults={
            "possible": False,
            "chain_index": 0,
            "category": "CATEGORY_DESTROY",
            "targets_expr": "g",
            "count_expr": "#g",
            "player_expr": "0",
            "location_expr": "0",
        },
        psct_template="declare operation info ({category})",
        description="Declares Duel.SetOperationInfo or Duel.SetPossibleOperationInfo for the effect.",
    ),
    _b(
        "target_player_param",
        "Set Target Player or Parameter",
        "target",
        "linear_block",
        inputs=[
            {"name": "mode", "type": "string", "default": "target_player"},
            {"name": "value_expr", "type": "lua_expr", "default": "tp"},
        ],
        lua_template=(
            'if "{mode}"=="target_param" then\n'
            "\tDuel.SetTargetParam({value_expr})\n"
            "else\n"
            "\tDuel.SetTargetPlayer({value_expr})\n"
            "end"
        ),
        defaults={"mode": "target_player", "value_expr": "tp"},
        psct_template="set {mode} to {value_expr}",
        description="Sets Duel.SetTargetPlayer or Duel.SetTargetParam inside a target callback.",
    ),
    _b(
        "target_chain_limit",
        "Target Chain Response Limit",
        "target",
        "linear_block",
        inputs=[
            {"name": "limit_expr", "type": "lua_expr", "default": "aux.FALSE"},
            {"name": "till_chain_end", "type": "bool", "default": False},
        ],
        lua_template=(
            "if {till_chain_end} then\n"
            "\tDuel.SetChainLimitTillChainEnd({limit_expr})\n"
            "else\n"
            "\tDuel.SetChainLimit({limit_expr})\n"
            "end"
        ),
        defaults={"limit_expr": "aux.FALSE", "till_chain_end": False},
        psct_template="restrict chain responses",
        description="Applies Duel.SetChainLimit or Duel.SetChainLimitTillChainEnd during targeting.",
    ),
    _b(
        "cost_check_and_pay",
        "Check and Pay Cost (Generalized)",
        "cost",
        "linear_block",
        inputs=[
            {"name": "chk0_expr", "type": "lua_expr", "default": "true"},
            {"name": "action_kind", "type": "string", "default": "pay_lp"},
            {"name": "target_expr", "type": "lua_expr", "default": "nil"},
            {"name": "player", "type": "player", "default": "tp"},
            {"name": "loc_self", "type": "location", "default": "LOCATION_HAND"},
            {"name": "loc_opp", "type": "location", "default": "0"},
            {"name": "min_count", "type": "int", "default": 1},
            {"name": "max_count", "type": "int", "default": 1},
            {"name": "filter_expr", "type": "lua_expr", "default": "aux.TRUE"},
            {"name": "reason", "type": "reason", "default": "REASON_COST"},
            {"name": "amount_expr", "type": "int_expr", "default": 500},
        ],
        lua_template=(
            "if chk==0 then return {chk0_expr} end\n"
            'if "{action_kind}"=="discard" then\n'
            "\tDuel.DiscardHand({player},{filter_expr},{min_count},{max_count},{reason},{target_expr})\n"
            'elseif "{action_kind}"=="release" then\n'
            "\tlocal g=Duel.SelectMatchingCard({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{target_expr})\n"
            "\tDuel.Release(g,{reason})\n"
            'elseif "{action_kind}"=="to_grave" then\n'
            "\tlocal g=Duel.SelectMatchingCard({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{target_expr})\n"
            "\tDuel.SendtoGrave(g,{reason})\n"
            'elseif "{action_kind}"=="remove" then\n'
            "\tlocal g=Duel.SelectMatchingCard({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{target_expr})\n"
            "\tDuel.Remove(g,POS_FACEUP,{reason})\n"
            'elseif "{action_kind}"=="detach" then\n'
            "\te:GetHandler():RemoveOverlayCard({player},{min_count},{max_count},{reason})\n"
            'elseif "{action_kind}"=="remove_counter" then\n'
            "\te:GetHandler():RemoveCounter({player},{amount_expr},{min_count},{reason})\n"
            'elseif "{action_kind}"=="confirm" then\n'
            "\tlocal g=Duel.SelectMatchingCard({player},{filter_expr},{player},{loc_self},{loc_opp},{min_count},{max_count},{target_expr})\n"
            "\tDuel.ConfirmCards(1-{player},g)\n"
            'elseif "{action_kind}"=="mill" then\n'
            "\tDuel.DiscardDeck({player},{min_count},{reason})\n"
            "else\n"
            "\tDuel.PayLPCost({player},{amount_expr})\n"
            "end"
        ),
        defaults={
            "chk0_expr": "true",
            "action_kind": "pay_lp",
            "target_expr": "nil",
            "player": "tp",
            "loc_self": "LOCATION_HAND",
            "loc_opp": "0",
            "min_count": 1,
            "max_count": 1,
            "filter_expr": "aux.TRUE",
            "reason": "REASON_COST",
            "amount_expr": 500,
        },
        psct_template="pay cost ({action_kind})",
        description="Generalized cost block combining a chk==0 legality check with LP, discard, Tribute, GY, banish, detach, counter, confirm, or mill cost payment.",
    ),
    _b(
        "cost_activity_lock",
        "Activity / Oath Restriction Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "activity_kind", "type": "string", "default": "spsummon"},
            {"name": "counter_id", "type": "lua_expr", "default": "id"},
            {"name": "lock_code", "type": "effect_code", "default": "EFFECT_CANNOT_SPECIAL_SUMMON"},
            {"name": "lock_target_expr", "type": "lua_expr", "default": "1"},
            {"name": "description", "type": "lua_expr", "default": "0"},
        ],
        lua_template=(
            "if chk==0 then\n"
            '\tif "{activity_kind}"=="attack" then\n'
            "\t\treturn Duel.GetActivityCount(tp,ACTIVITY_ATTACK)==0\n"
            '\telseif "{activity_kind}"=="spsummon" then\n'
            "\t\treturn Duel.GetActivityCount(tp,ACTIVITY_SPSUMMON)==0\n"
            '\telseif "{activity_kind}"=="custom" then\n'
            "\t\treturn Duel.GetCustomActivityCount({counter_id},tp,ACTIVITY_CUSTOM)==0\n"
            "\telse\n"
            "\t\treturn Duel.GetCustomActivityCount({counter_id},tp,ACTIVITY_CHAIN)==0\n"
            "\tend\n"
            "end\n"
            "local e_lock=Effect.CreateEffect(e:GetHandler())\n"
            "e_lock:SetType(EFFECT_TYPE_FIELD)\n"
            "e_lock:SetProperty(EFFECT_FLAG_PLAYER_TARGET|EFFECT_FLAG_OATH|EFFECT_FLAG_CLIENT_HINT)\n"
            "e_lock:SetCode({lock_code})\n"
            "e_lock:SetTargetRange(1,0)\n"
            "if {description}~=0 then e_lock:SetDescription({description}) end\n"
            "if {lock_target_expr}~=1 then e_lock:SetTarget({lock_target_expr}) end\n"
            "e_lock:SetReset(RESET_PHASE|PHASE_END)\n"
            "Duel.RegisterEffect(e_lock,tp)"
        ),
        defaults={
            "activity_kind": "spsummon",
            "counter_id": "id",
            "lock_code": "EFFECT_CANNOT_SPECIAL_SUMMON",
            "lock_target_expr": "1",
            "description": "0",
        },
        psct_template="apply turn oath restriction ({activity_kind})",
        description="Enforces an activity count check at chk==0 and registers an oath lock for the rest of the turn.",
    ),
    _b(
        "cost_set_label",
        "Set Label in Cost",
        "cost",
        "linear_block",
        inputs=[
            {"name": "label_value", "type": "lua_expr", "default": "1"},
            {"name": "chk0_expr", "type": "lua_expr", "default": "true"},
        ],
        lua_template=(
            "if chk==0 then return {chk0_expr} end\n"
            "e:SetLabel({label_value})"
        ),
        defaults={"label_value": "1", "chk0_expr": "true"},
        psct_template="record cost state ({label_value})",
        description="Records a numeric or bitmask label on the effect during cost payment.",
    ),
    # --- Card-Level Setup & Procedure Blocks ---
    _b(
        "proc_revive_limit",
        "Enable Revive Limit",
        "modifier",
        "linear_block",
        inputs=[],
        lua_template="c:EnableReviveLimit()",
        defaults={},
        psct_template="Must first be properly Summoned.",
        description="Marks this card with c:EnableReviveLimit() in initial_effect.",
    ),
    _b(
        "proc_card_property",
        "Card Initialization Method Call",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "method", "type": "string", "default": "AddMustBeRitualSummoned"},
            {"name": "args_expr", "type": "lua_expr", "default": ""},
        ],
        lua_template="c:{method}({args_expr})",
        defaults={"method": "AddMustBeRitualSummoned", "args_expr": ""},
        psct_template="configure card property {method}",
        description="Calls a card-level setup method such as EnableCounterPermit, SetUniqueOnField, AddSetcodesRule, or AddMustBeRitualSummoned on c.",
    ),
    _b(
        "proc_helper_call",
        "Card Initialization Helper Call",
        "modifier",
        "linear_block",
        inputs=[
            {"name": "helper_call", "type": "string", "default": "aux.AddEquipProcedure"},
            {"name": "args_expr", "type": "lua_expr", "default": "c"},
        ],
        lua_template="{helper_call}({args_expr})",
        defaults={"helper_call": "aux.AddEquipProcedure", "args_expr": "c"},
        psct_template="register procedure {helper_call}",
        description="Calls a global/auxiliary card setup helper such as aux.AddEquipProcedure, aux.AddLavaGolemProcedure, or Duel.AddCustomActivityCounter.",
    ),
)


class BlockRegistry:
    """Registry of built-in and pack-discovered Studio blocks."""

    def __init__(
        self,
        pack_dirs: list[Path] | None = None,
        include_defaults: bool = True,
    ) -> None:
        self._by_id: dict[str, BlockDefinition] = {}
        self._short_aliases: dict[str, str] = {}
        self._load_builtins()

        if include_defaults:
            self.discover_default_packs()
        if pack_dirs:
            for pdir in pack_dirs:
                path = Path(pdir)
                if not path.exists():
                    continue
                if (path / "blocks").is_dir() or (path / "pack.json").is_file():
                    self.discover_pack_dir(path)
                else:
                    self.discover_directory(path, source_pack=path.parent.name or "custom")

    def _load_builtins(self) -> None:
        for blk in BUILTIN_BLOCKS:
            self._by_id[blk.block_id] = blk
            self._short_aliases[blk.short_id] = blk.block_id

    def discover_default_packs(self) -> None:
        """Discover *.block.json files in roes/blocks/ and repositories/packs/*/blocks/."""
        roes_blocks = ROES_ROOT / "blocks"
        if roes_blocks.is_dir():
            self.discover_directory(
                roes_blocks,
                source_pack="roes",
                helper_search_dirs=[ROES_ROOT / "scripts"],
            )

        packs_root = REPO_ROOT / PACKS_DIR_REL
        if packs_root.is_dir():
            for pack_dir in sorted(packs_root.iterdir()):
                if pack_dir.is_dir():
                    self.discover_pack_dir(pack_dir)

    def discover_pack_dir(self, pack_dir: Path) -> list[BlockDefinition]:
        """Discover blocks from a pack directory (`pack.json` + `blocks/*.block.json`)."""
        loaded: list[BlockDefinition] = []
        source_pack = pack_dir.name
        pack_json_path = pack_dir / "pack.json"
        helper_dirs = [pack_dir / "scripts", pack_dir, ROES_ROOT / "scripts"]

        if pack_json_path.is_file():
            try:
                pack_desc = json.loads(pack_json_path.read_text(encoding="utf-8"))
                if isinstance(pack_desc, dict):
                    if isinstance(pack_desc.get("pack_id"), str) and pack_desc["pack_id"].strip():
                        source_pack = pack_desc["pack_id"].strip()
                    for field_name in ("blocks", "derived_blocks"):
                        entries = pack_desc.get(field_name)
                        if isinstance(entries, list):
                            for entry in entries:
                                if isinstance(entry, dict):
                                    loaded.append(
                                        self.register_descriptor(
                                            entry,
                                            source_pack=source_pack,
                                            helper_search_dirs=helper_dirs,
                                        )
                                    )
            except (OSError, json.JSONDecodeError):
                pass

        blocks_subdir = pack_dir / "blocks"
        if blocks_subdir.is_dir():
            loaded.extend(
                self.discover_directory(
                    blocks_subdir,
                    source_pack=source_pack,
                    helper_search_dirs=helper_dirs,
                )
            )
        return loaded

    def discover_directory(
        self,
        blocks_dir: Path,
        source_pack: str | None = None,
        helper_search_dirs: list[Path] | None = None,
    ) -> list[BlockDefinition]:
        """Discover and register all `*.block.json` descriptors in a directory."""
        if not blocks_dir.is_dir():
            return []
        pack_name = source_pack or blocks_dir.parent.name or "custom"
        search_dirs = list(helper_search_dirs or [])
        search_dirs.extend([blocks_dir, blocks_dir.parent / "scripts", ROES_ROOT / "scripts"])
        loaded: list[BlockDefinition] = []
        for fpath in sorted(blocks_dir.glob("*.block.json")):
            raw = json.loads(fpath.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded.append(
                    self.register_descriptor(
                        raw,
                        source_pack=pack_name,
                        helper_search_dirs=search_dirs,
                    )
                )
        return loaded

    def register_descriptor(
        self,
        desc: dict[str, Any],
        source_pack: str = "custom",
        helper_search_dirs: list[Path] | None = None,
    ) -> BlockDefinition:
        """Validate and register a custom block descriptor."""
        errors = validate_block_descriptor(desc)
        if errors:
            raise ValueError(f"Invalid block descriptor: {'; '.join(errors)}")

        short_id = desc["block_id"].strip()
        pack_tag = str(desc.get("source_pack") or source_pack or "custom").strip()
        namespaced_id = f"{pack_tag}:{short_id}" if ":" not in short_id else short_id

        helper_module = desc.get("helper_module")
        helper_lua = desc.get("helper_lua")
        if helper_module and helper_lua is None and helper_search_dirs:
            for sdir in helper_search_dirs:
                cand = sdir / helper_module
                if cand.is_file():
                    helper_lua = cand.read_text(encoding="utf-8")
                    break

        inputs_norm: list[dict[str, Any]] = []
        defaults: dict[str, Any] = {}
        for item in desc.get("inputs", []):
            if isinstance(item, dict):
                inputs_norm.append(dict(item))
                iname = item.get("name")
                if isinstance(iname, str) and "default" in item:
                    defaults[iname] = item["default"]
            elif isinstance(item, str):
                inputs_norm.append({"name": item, "type": "any"})

        branches_norm: list[dict[str, Any]] = []
        for item in desc.get("branches", []):
            if isinstance(item, dict):
                branches_norm.append(dict(item))
            elif isinstance(item, str):
                branches_norm.append({"name": item})

        derived_from = desc.get("derived_from")
        if derived_from is None and pack_tag != "builtin":
            derived_from = {"pack_id": pack_tag, "block_id": short_id}

        blk = BlockDefinition(
            schema_version=int(desc.get("schema_version", BLOCK_SCHEMA_VERSION)),
            block_id=namespaced_id,
            short_id=short_id,
            name=desc["name"].strip(),
            category=desc.get("semantic_category") or desc["category"],
            shape=desc["shape"],
            inputs=inputs_norm,
            branches=branches_norm,
            lua_template=desc["lua_template"],
            helper_module=helper_module,
            helper_lua=helper_lua,
            reverse_patterns=list(desc.get("reverse_patterns") or []),
            derived_from=derived_from,
            source_pack=pack_tag,
            defaults=defaults,
            description=str(desc.get("description", "")),
            psct_template=str(desc.get("psct_template", "")),
            color=str(desc.get("color", "")),
        )
        self._by_id[namespaced_id] = blk
        if short_id not in self._short_aliases:
            self._short_aliases[short_id] = namespaced_id
        return blk

    def get(self, block_id: str) -> BlockDefinition | None:
        """Resolve a block by exact ID, `builtin:<id>`, `<pack>:<id>`, or short ID."""
        if not block_id:
            return None
        if block_id in self._by_id:
            return self._by_id[block_id]
        if f"builtin:{block_id}" in self._by_id:
            return self._by_id[f"builtin:{block_id}"]
        if block_id in self._short_aliases:
            return self._by_id.get(self._short_aliases[block_id])
        return None

    def require(self, block_id: str) -> BlockDefinition:
        blk = self.get(block_id)
        if blk is None:
            raise KeyError(f"Unknown block_id: {block_id!r}")
        return blk

    def resolve_with_pinned_fallbacks(
        self,
        block_id: str,
        pinned_blocks: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
        *,
        prefer_pinned: bool = False,
        register_fallback: bool = False,
    ) -> BlockDefinition | None:
        """Resolve a block from the registry, falling back to pinned dependency descriptors."""
        if not block_id:
            return None

        target_id = block_id.strip()
        base_id, _, _version_tag = target_id.partition("@")
        short_target = base_id.split(":", 1)[1] if ":" in base_id else base_id

        def _match_pinned() -> dict[str, Any] | None:
            if not pinned_blocks:
                return None
            if isinstance(pinned_blocks, dict):
                for key in (target_id, base_id, short_target):
                    cand = pinned_blocks.get(key)
                    if isinstance(cand, dict):
                        return cand
                entries = list(pinned_blocks.values())
            elif isinstance(pinned_blocks, list):
                entries = [e for e in pinned_blocks if isinstance(e, dict)]
            else:
                return None

            for entry in entries:
                eid = str(entry.get("block_id", "")).strip()
                pack = str(entry.get("source_pack", "")).strip()
                full = f"{pack}:{eid}" if pack and ":" not in eid else eid
                df = entry.get("derived_from")
                df_full = ""
                if isinstance(df, dict):
                    dp = str(df.get("pack_id", "")).strip()
                    db = str(df.get("block_id", "")).strip()
                    if dp and db:
                        df_full = f"{dp}:{db}"
                if base_id in (eid, full, df_full) or short_target == eid:
                    return entry
            return None

        def _build_from_desc(desc: dict[str, Any]) -> BlockDefinition | None:
            if validate_block_descriptor(desc):
                return None
            if register_fallback:
                return self.register_descriptor(
                    desc,
                    source_pack=str(desc.get("source_pack") or "pinned"),
                )
            sid = desc["block_id"].strip()
            pack_tag = str(desc.get("source_pack") or "pinned").strip()
            namespaced = f"{pack_tag}:{sid}" if ":" not in sid else sid
            inputs_norm: list[dict[str, Any]] = []
            defaults: dict[str, Any] = {}
            for item in desc.get("inputs", []):
                if isinstance(item, dict):
                    inputs_norm.append(dict(item))
                    iname = item.get("name")
                    if isinstance(iname, str) and "default" in item:
                        defaults[iname] = item["default"]
                elif isinstance(item, str):
                    inputs_norm.append({"name": item, "type": "any"})
            branches_norm = [
                dict(item) if isinstance(item, dict) else {"name": item}
                for item in desc.get("branches", [])
            ]
            return BlockDefinition(
                schema_version=int(desc.get("schema_version", BLOCK_SCHEMA_VERSION)),
                block_id=namespaced,
                short_id=sid,
                name=desc["name"].strip(),
                category=desc.get("semantic_category") or desc["category"],
                shape=desc["shape"],
                inputs=inputs_norm,
                branches=branches_norm,
                lua_template=desc["lua_template"],
                helper_module=desc.get("helper_module"),
                helper_lua=desc.get("helper_lua"),
                reverse_patterns=list(desc.get("reverse_patterns") or []),
                derived_from=desc.get("derived_from"),
                source_pack=pack_tag,
                defaults=defaults,
                description=str(desc.get("description", "")),
                psct_template=str(desc.get("psct_template", "")),
                color=str(desc.get("color", "")),
            )

        if prefer_pinned:
            pinned_desc = _match_pinned()
            if pinned_desc is not None:
                built = _build_from_desc(pinned_desc)
                if built is not None:
                    return built
            return self.get(base_id)

        live = self.get(base_id)
        if live is not None:
            return live
        pinned_desc = _match_pinned()
        if pinned_desc is not None:
            return _build_from_desc(pinned_desc)
        return None

    def list_blocks(
        self,
        category: str | None = None,
        source_pack: str | None = None,
    ) -> list[BlockDefinition]:
        items = list(self._by_id.values())
        if category is not None:
            items = [b for b in items if b.category == category]
        if source_pack is not None:
            items = [b for b in items if b.source_pack == source_pack]
        return items

    def list_all(self) -> list[BlockDefinition]:
        """Return all registered built-in and pack-discovered blocks."""
        return self.list_blocks()

    def custom_blocks(self) -> list[BlockDefinition]:
        return [b for b in self._by_id.values() if b.source_pack != "builtin"]

    def match_reverse_pattern(self, lua_snippet: str) -> tuple[BlockDefinition, dict[str, Any]] | None:
        """Match a Lua statement/expression against custom and built-in reverse_patterns."""
        snippet = lua_snippet.strip()
        ordered = self.custom_blocks() + [
            b for b in self._by_id.values() if b.source_pack == "builtin" and b.reverse_patterns
        ]
        for blk in ordered:
            for pat in blk.reverse_patterns:
                if isinstance(pat, str):
                    m = re.fullmatch(pat, snippet) or re.match(pat, snippet)
                    if m:
                        params: dict[str, Any] = {}
                        for k, v in m.groupdict().items():
                            if v is not None:
                                params[k] = _coerce_lua_literal(v)
                        return blk, params
                elif isinstance(pat, dict):
                    rx = pat.get("pattern")
                    if isinstance(rx, str) and rx:
                        m = re.fullmatch(rx, snippet) or re.match(rx, snippet)
                        if m:
                            params = dict(pat.get("defaults", {}))
                            for k, v in m.groupdict().items():
                                if v is not None:
                                    params[k] = _coerce_lua_literal(v)
                            return blk, params
        return None


def _coerce_lua_literal(raw: str) -> Any:
    text = raw.strip()
    if text == "true":
        return True
    if text == "false":
        return False
    if text == "nil":
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    return text
