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

    def to_descriptor_dict(self) -> dict[str, Any]:
        """Serialize as a schema-valid block descriptor dict."""
        desc_id = self.short_id if self.block_id.startswith("builtin:") else self.block_id
        if ":" in desc_id:
            desc_id = desc_id.split(":", 1)[1]
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "block_id": desc_id,
            "name": self.name,
            "category": self.category,
            "shape": self.shape,
            "inputs": list(self.inputs),
            "branches": list(self.branches),
            "lua_template": self.lua_template or "-- builtin",
        }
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
) -> BlockDefinition:
    assert category in BLOCK_CATEGORIES, f"Unknown block category: {category}"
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
    )


BUILTIN_BLOCKS: tuple[BlockDefinition, ...] = (
    # --- Triggers / Frameworks ---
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
        description="Monster can only exist in face-up Attack Position.",
    ),
    # --- Conditions ---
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
        description="Checks whether controller controls a face-up card with the given passcode/constant.",
    ),
    _b(
        "cond_phase_main",
        "During Main Phase",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.IsMainPhase()",
        description="True during Main Phase 1 or Main Phase 2.",
    ),
    _b(
        "cond_opponent_controls_more",
        "Opponent Controls More Monsters",
        "condition",
        "condition_pill",
        inputs=[],
        lua_template="Duel.GetFieldGroupCount(tp,0,LOCATION_MZONE)>Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)",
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
        description="Inline Lua boolean expression for a condition.",
    ),
    # --- Costs ---
    _b(
        "cost_pay_lp",
        "Pay LP",
        "cost",
        "linear_block",
        inputs=[{"name": "amount", "type": "int", "default": 1000}],
        lua_template="Duel.PayLPCost(tp,{amount})",
        defaults={"amount": 1000},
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
        description="Discard cards from hand as cost.",
    ),
    _b(
        "cost_tribute_self",
        "Tribute This Card",
        "cost",
        "linear_block",
        inputs=[],
        lua_template="Duel.Release(e:GetHandler(),REASON_COST)",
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
        description="Banish card(s) from your GY as cost.",
    ),
    _b(
        "cost_banish_self",
        "Banish This Card as Cost",
        "cost",
        "linear_block",
        inputs=[],
        lua_template="Duel.Remove(e:GetHandler(),POS_FACEUP,REASON_COST)",
        description="Banish this card from its current zone as cost.",
    ),
    # --- Targets & Actions ---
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
        description="Modify a monster's ATK until reset.",
    ),
    # --- Branching, Loops & Escape Hatch ---
    _b(
        "branch_if",
        "If / Then / Else Branch",
        "branch",
        "branch_node",
        inputs=[{"name": "condition_socket", "type": "bool_expr"}],
        branches=[{"name": "then_steps"}, {"name": "else_steps"}],
        lua_template="if {condition} then\n{then_body}\nelse\n{else_body}\nend",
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
        description="Raw YGOPro Lua snippet preserved verbatim across round-trips.",
    ),
    # --- Data / Value Expressions ---
    _b(
        "expr_card_atk",
        "Card ATK Expression",
        "expression",
        "value_expr",
        inputs=[{"name": "target", "type": "card_ref", "default": "e:GetHandler()"}],
        lua_template="{target}:GetAttack()",
        defaults={"target": "e:GetHandler()"},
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
        description="Literal numeric or Lua constant value.",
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
            category=desc["category"],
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
