"""Compiler from VisualCardProgram hybrid graphs to readable YGOPro Lua."""

from __future__ import annotations

import re
from typing import Any

from studio.compiler.blocks_builtin import BlockDefinition, BlockRegistry
from studio.compiler.graph_model import (
    EffectGraph,
    VisualCardProgram,
    program_from_dict,
)

_ACTION_CATEGORIES: dict[str, tuple[str, ...]] = {
    "builtin:act_draw_cards": ("CATEGORY_DRAW",),
    "builtin:act_damage_opponent": ("CATEGORY_DAMAGE",),
    "builtin:act_gain_lp": ("CATEGORY_RECOVER",),
    "builtin:act_search_deck_to_hand": ("CATEGORY_TOHAND", "CATEGORY_SEARCH"),
    "builtin:act_special_summon": ("CATEGORY_SPECIAL_SUMMON",),
    "builtin:act_special_summon_negated": ("CATEGORY_SPECIAL_SUMMON", "CATEGORY_DISABLE"),
    "builtin:act_destroy_targets": ("CATEGORY_DESTROY",),
    "builtin:act_banish_targets": ("CATEGORY_REMOVE",),
    "builtin:act_banish_until_end_phase": ("CATEGORY_REMOVE",),
    "builtin:act_send_to_gy": ("CATEGORY_TOGRAVE",),
    "builtin:act_add_counter": ("CATEGORY_COUNTER",),
    "builtin:act_apply_atk_boost": ("CATEGORY_ATKCHANGE",),
    "builtin:act_mill_cards": ("CATEGORY_DECKDES",),
    "builtin:act_shuffle_into_deck": ("CATEGORY_TODECK",),
    "builtin:act_place_on_top_deck": ("CATEGORY_TODECK",),
    "builtin:act_place_on_bottom_deck": ("CATEGORY_TODECK",),
    "builtin:act_return_to_hand": ("CATEGORY_TOHAND",),
    "builtin:act_discard_opponent": ("CATEGORY_HANDES",),
    "builtin:act_equip_to_target": ("CATEGORY_EQUIP",),
    "builtin:act_change_battle_position": ("CATEGORY_POSITION",),
    "builtin:act_take_control": ("CATEGORY_CONTROL",),
    "builtin:act_summon_token": ("CATEGORY_SPECIAL_SUMMON", "CATEGORY_TOKEN"),
    "builtin:act_negate_activation_and_destroy": ("CATEGORY_NEGATE",),
    "builtin:act_negate_effect": ("CATEGORY_DISABLE",),
    "builtin:act_negate_chain_effect": ("CATEGORY_DISABLE",),
    "builtin:act_negate_target_monster_effects": ("CATEGORY_DISABLE",),
    "builtin:act_negate_summon": ("CATEGORY_DISABLE_SUMMON",),
    "builtin:act_draw_on_opponent_spsummon": ("CATEGORY_DRAW",),
    "builtin:act_spsummon_tethered": ("CATEGORY_SPECIAL_SUMMON",),
    "builtin:act_spsummon_from_hand_or_deck_negated": ("CATEGORY_SPECIAL_SUMMON",),
    "builtin:act_return_self_to_deck_top": ("CATEGORY_TODECK",),
    "builtin:act_modify_atk_def": ("CATEGORY_ATKCHANGE", "CATEGORY_DEFCHANGE"),
    "builtin:act_set_atk_def": ("CATEGORY_ATKCHANGE",),
    "builtin:act_double_atk": ("CATEGORY_ATKCHANGE",),
    "builtin:act_halve_atk": ("CATEGORY_ATKCHANGE",),
    "builtin:act_coin_toss": ("CATEGORY_COIN",),
    "builtin:act_dice_roll": ("CATEGORY_DICE",),
}

_TARGET_SELECT_BLOCKS = frozenset(
    {
        "builtin:target_card",
        "builtin:target_select_field",
        "builtin:target_select_gy",
        "builtin:target_select_banished",
    }
)

_EXPLICIT_TARGET_BLOCKS = frozenset(
    {
        "builtin:target_select_cards",
        "builtin:target_check_requirement",
        "builtin:target_operation_info",
        "builtin:target_player_param",
        "builtin:target_chain_limit",
    }
)

_TARGET_ALL_BLOCKS = frozenset({"builtin:target_all_matching"})

_STANDALONE_PROC_BLOCKS = frozenset(
    {
        "builtin:proc_fusion_summon",
        "builtin:proc_fusion_spell_eff",
        "builtin:proc_fusion_mix",
        "builtin:proc_ritual_summon",
        "builtin:proc_ritual_spell_eff",
        "builtin:proc_synchro_tuner",
        "builtin:proc_synchro_official",
        "builtin:proc_xyz_attach",
        "builtin:proc_xyz_official",
        "builtin:proc_link_summon",
        "builtin:proc_link_official",
        "builtin:proc_pendulum_scales",
        "builtin:proc_pendulum_enable",
        "builtin:proc_equip_spell",
        "builtin:proc_persistent_tether",
        "builtin:proc_must_spsummon",
        "builtin:attack_pos_only",
    }
)

_MODIFIER_EFFECT_BLOCKS = frozenset(
    {
        "builtin:mod_cannot_destroy_battle",
        "builtin:mod_cannot_destroy_effect",
        "builtin:mod_cannot_target_effect",
        "builtin:mod_unaffected_by_effects",
        "builtin:mod_piercing_damage",
        "builtin:mod_direct_attack",
        "builtin:mod_cannot_tribute",
        "builtin:mod_cannot_use_material",
        "builtin:mod_atk_gain_per_count",
        "builtin:mod_battle_damage_zero",
        "builtin:cont_trap_act_in_hand",
        "builtin:cont_atk_per_linked_monster",
        "builtin:floodgate_negate_field_effects",
        "builtin:floodgate_macro_banish",
        "builtin:floodgate_cannot_activate_in_gy",
        "builtin:floodgate_cannot_spsummon_type",
    }
)

_TRIGGER_FRAME_BLOCKS = frozenset(
    {
        "builtin:ignition",
        "builtin:spell_activate",
        "builtin:trap_activate",
        "builtin:quick_effect",
        "builtin:on_summon_trigger",
        "builtin:continuous_aura",
        "builtin:pendulum_activate",
        "builtin:proc_special_summon_hand",
        "builtin:trig_destroyed_battle_or_effect",
        "builtin:trig_sent_to_gy",
        "builtin:trig_banished",
        "builtin:trig_leaves_field",
        "builtin:trig_attack_declared",
        "builtin:trig_battle_damage",
        "builtin:trig_flip_summon",
        "builtin:trig_phase_start_end",
        "builtin:trig_card_drawn",
        "builtin:trig_chain_activated",
        "builtin:trig_lingering_end_phase",
        "builtin:trap_counter_negate",
    }
)

_OPT_META_BLOCKS = frozenset(
    {
        "builtin:opt_hard",
        "builtin:opt_soft",
        "builtin:opd_once_per_duel",
    }
)

_SAFE_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]")
_FN_REF_RE = re.compile(r"^[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*$")

_SUBTYPE_MAP = {
    "effect": "TYPE_EFFECT",
    "normal": "TYPE_NORMAL",
    "tuner": "TYPE_TUNER",
    "fusion": "TYPE_FUSION",
    "ritual": "TYPE_RITUAL",
    "synchro": "TYPE_SYNCHRO",
    "xyz": "TYPE_XYZ",
    "pendulum": "TYPE_PENDULUM",
    "link": "TYPE_LINK",
    "flip": "TYPE_FLIP",
    "toon": "TYPE_TOON",
    "spirit": "TYPE_SPIRIT",
    "union": "TYPE_UNION",
    "gemini": "TYPE_GEMINI",
    "quickplay": "TYPE_QUICKPLAY",
    "quick-play": "TYPE_QUICKPLAY",
    "continuous": "TYPE_CONTINUOUS",
    "equip": "TYPE_EQUIP",
    "field": "TYPE_FIELD",
    "counter": "TYPE_COUNTER",
}


def _norm_bid(block_id: str) -> str:
    bid = (block_id or "").strip()
    if bid and ":" not in bid:
        return f"builtin:{bid}"
    return bid


def _safe_id(raw: str, fallback: str = "e1") -> str:
    cleaned = _SAFE_IDENT_RE.sub("_", raw or "").strip("_")
    if not cleaned or cleaned[0].isdigit():
        return fallback
    return cleaned


def _indent(lines: list[str], tabs: int = 1) -> list[str]:
    prefix = "\t" * tabs
    out: list[str] = []
    for line in lines:
        for sub in line.splitlines():
            if sub.strip():
                out.append(f"{prefix}{sub}")
            else:
                out.append("")
    return out


def _lua_bool(val: Any) -> str:
    return "true" if bool(val) else "false"


def _lua_val(val: Any, default: str = "nil") -> str:
    if val is True:
        return "true"
    if val is False:
        return "false"
    if val is None:
        return "nil"
    s = str(val).strip()
    return s if s else default


def _format_lua_template(template: str, params: dict[str, Any]) -> str:
    lua_params = {
        k: ("true" if v is True else "false" if v is False else "nil" if v is None else v)
        for k, v in params.items()
    }
    try:
        return template.format(**lua_params)
    except KeyError:
        return template


def _next_sub_var(
    var_counter: list[int] | None,
    prefix: str,
    requested_var: Any = "",
) -> str:
    req = str(requested_var or "").strip()
    if req:
        return _safe_id(req, prefix)
    if var_counter is None:
        return prefix
    var_counter[0] += 1
    return f"{prefix}_{var_counter[0]}"


def _emit_subeffect_setters(
    v: str,
    params: dict[str, Any],
    *,
    is_clone: bool = False,
) -> list[str]:
    """Emit idiomatic EDOPro Effect setter lines for a sub-effect builder."""
    out: list[str] = []
    desc = str(params.get("description", "") or "").strip()
    if desc not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetDescription({desc})")

    cat = str(params.get("category", "") or "").strip()
    if cat not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetCategory({cat})")

    et = str(params.get("effect_type", "") or "").strip()
    if et not in ("", "0", "nil", "None") and (not is_clone or params.get("effect_type")):
        out.append(f"{v}:SetType({et})")

    prop = str(params.get("property", "") or "").strip()
    if prop not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetProperty({prop})")

    code = str(params.get("code", "") or "").strip()
    if code not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetCode({code})")

    rng = str(params.get("range", "") or "").strip()
    if rng not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetRange({rng})")

    trs = params.get("target_range_self", "")
    tro = params.get("target_range_opp", "")
    trs_s = "" if trs is None else str(trs).strip()
    tro_s = "" if tro is None else str(tro).strip()
    if trs_s != "" or tro_s != "":
        out.append(f"{v}:SetTargetRange({trs_s or '0'},{tro_s or '0'})")

    ht = str(params.get("hint_timing", "") or "").strip()
    if ht not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetHintTiming({ht})")

    cl = params.get("count_limit", 0)
    cl_s = "" if cl is None else str(cl).strip()
    if cl_s not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetCountLimit({cl_s})")

    lbl = params.get("label", "")
    lbl_s = "" if lbl is None else str(lbl).strip()
    if lbl_s not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetLabel({lbl_s})")

    lobj = str(params.get("label_object", "") or "").strip()
    if lobj not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetLabelObject({lobj})")

    con = str(params.get("condition_expr", "") or "").strip()
    if con not in ("", "nil", "None"):
        out.append(f"{v}:SetCondition({con})")

    cost = str(params.get("cost_expr", "") or "").strip()
    if cost not in ("", "nil", "None"):
        out.append(f"{v}:SetCost({cost})")

    tg = str(params.get("target_expr", "") or "").strip()
    if tg not in ("", "nil", "None"):
        out.append(f"{v}:SetTarget({tg})")

    val = params.get("value", "")
    if val is True:
        val_s = "true"
    elif val is False:
        val_s = "false"
    elif val is None:
        val_s = ""
    else:
        val_s = str(val).strip()
    if val_s not in ("", "nil", "None"):
        out.append(f"{v}:SetValue({val_s})")

    op = str(params.get("operation_expr", "") or "").strip()
    if op not in ("", "nil", "None"):
        out.append(f"{v}:SetOperation({op})")

    rst = str(params.get("reset", "") or "").strip()
    if rst not in ("", "0", "nil", "None"):
        out.append(f"{v}:SetReset({rst})")

    for es in params.get("extra_setters") or []:
        es_s = str(es).strip()
        if es_s:
            out.append(f"{v}:{es_s}")

    return out


def _psct_fallback_comment(params: dict[str, Any]) -> str:
    text = str(params.get("text", "") or "").replace("\r", " ").replace("\n", " ").strip()
    if text:
        return f"-- Unparsed PSCT clause preserved for manual block mapping: {text}"
    return "-- Unparsed PSCT clause preserved for manual block mapping"


def _resolve_block(
    block_id: str,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
) -> BlockDefinition | None:
    blk = registry.get(block_id)
    if blk is not None:
        return blk
    short = block_id.split(":", 1)[1] if ":" in block_id else block_id
    for cand_id in (block_id, short):
        if cand_id in derived_map:
            desc = derived_map[cand_id]
            return registry.register_descriptor(
                desc,
                source_pack=str(desc.get("source_pack", "derived")),
            )
    return None


def _comma_prefix(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return s if s.startswith(",") else f",{s}"


class _FilterEmitter:
    """Compiles FilterPipelineSpec dicts and c-expressions into numbered `s.filter_N` Lua functions."""

    def __init__(self, existing_names: set[str] | None = None) -> None:
        self._counter = 0
        self._by_sig: dict[tuple[str, bool, bool], str] = {}
        self.needs_tp: dict[str, bool] = {}
        self.needs_e: dict[str, bool] = {}
        self.funcs: list[str] = []
        self._existing = set(existing_names or ())

    def _next_name(self) -> str:
        while True:
            self._counter += 1
            short = f"filter_{self._counter}"
            if short not in self._existing:
                self._existing.add(short)
                return f"s.{short}"

    def register_expr(self, expr: str, *, uses_tp: bool = False, uses_e: bool = False) -> str:
        expr_clean = expr.strip() or "true"
        key = (expr_clean, uses_tp, uses_e)
        if key in self._by_sig:
            return self._by_sig[key]
        fn_name = self._next_name()
        self._by_sig[key] = fn_name
        self.needs_tp[fn_name] = uses_tp
        self.needs_e[fn_name] = uses_e
        if uses_e and uses_tp:
            sig_args = "c,e,tp"
        elif uses_e:
            sig_args = "c,e"
        elif uses_tp:
            sig_args = "c,tp"
        else:
            sig_args = "c"
        self.funcs.append(f"function {fn_name}({sig_args})\n\treturn {expr_clean}\nend")
        return fn_name

    def extra_args(self, fn_name: str, helper_sig_args: dict[str, str] | None = None) -> str:
        if fn_name in self.needs_tp or fn_name in self.needs_e:
            parts: list[str] = []
            if self.needs_e.get(fn_name):
                parts.append("e")
            if self.needs_tp.get(fn_name):
                parts.append("tp")
            return "," + ",".join(parts) if parts else ""
        if helper_sig_args and fn_name in helper_sig_args:
            return helper_sig_args[fn_name]
        return ""

    def compile_pipeline(self, spec: dict[str, Any]) -> str:
        needs_tp = [False]
        expr = _compile_filter_pipeline_expr(spec, needs_tp)
        return self.register_expr(expr, uses_tp=needs_tp[0], uses_e=False)

    def resolve_filter_ref(
        self,
        params: dict[str, Any],
        default: str = "aux.TRUE",
    ) -> tuple[str, bool]:
        """Return (lua_fn_name, takes_tp_arg) from filter_pipeline/filter/filter_fn/filter_expr."""
        fp = params.get("filter_pipeline")
        if isinstance(fp, dict):
            fn = self.compile_pipeline(fp)
            return fn, self.needs_tp.get(fn, False)
        flt_dict = params.get("filter")
        if isinstance(flt_dict, dict):
            fn = self.compile_pipeline(flt_dict)
            return fn, self.needs_tp.get(fn, False)
        ffn = str(params.get("filter_fn") or "").strip()
        if ffn:
            return ffn, self.needs_tp.get(ffn, False)
        fexpr = str(params.get("filter_expr") or "").strip()
        if not fexpr:
            return default, False
        if fexpr in self.needs_tp or fexpr in self.needs_e:
            return fexpr, self.needs_tp.get(fexpr, False)
        if _FN_REF_RE.match(fexpr):
            return fexpr, False
        uses_tp = bool(re.search(r"\btp\b", fexpr))
        uses_e = bool(re.search(r"\be\b", fexpr))
        fn = self.register_expr(fexpr, uses_tp=uses_tp, uses_e=uses_e)
        return fn, uses_tp


def _normalize_const(val: str, prefix: str) -> str:
    raw = val.strip()
    if not raw:
        return ""
    if "|" in raw:
        return "|".join(_normalize_const(part, prefix) for part in raw.split("|"))
    if raw.upper().startswith(prefix) or raw.isdigit() or raw.lower().startswith("0x"):
        return raw
    return f"{prefix}{raw.upper()}"


def _compile_filter_pipeline_expr(spec: dict[str, Any], needs_tp: list[bool]) -> str:
    """Compile a FilterPipelineSpec dictionary into a Lua boolean expression on `c`."""
    parts: list[str] = []

    card_type = str(spec.get("card_type", "") or "").strip()
    if card_type:
        low = card_type.lower()
        if low == "monster":
            parts.append("c:IsMonster()")
        elif low == "spell":
            parts.append("c:IsSpell()")
        elif low == "trap":
            parts.append("c:IsTrap()")
        else:
            parts.append(f"c:IsType({_normalize_const(card_type, 'TYPE_')})")

    subtype = str(spec.get("subtype", "") or "").strip()
    if subtype:
        sub_norm = _SUBTYPE_MAP.get(subtype.lower()) or _normalize_const(subtype, "TYPE_")
        parts.append(f"c:IsType({sub_norm})")

    attribute = str(spec.get("attribute", "") or "").strip()
    if attribute:
        parts.append(f"c:IsAttribute({_normalize_const(attribute, 'ATTRIBUTE_')})")

    race = str(spec.get("race", "") or "").strip()
    if race:
        parts.append(f"c:IsRace({_normalize_const(race, 'RACE_')})")

    setcode = spec.get("setcode", "")
    if setcode not in ("", None):
        parts.append(f"c:IsSetCard({str(setcode).strip()})")

    exact_code = spec.get("exact_code", "")
    if exact_code not in ("", None):
        parts.append(f"c:IsCode({str(exact_code).strip()})")

    mentions_name = spec.get("mentions_name", "")
    if mentions_name not in ("", None):
        parts.append(f"c:ListsCode({str(mentions_name).strip()})")

    location = str(spec.get("location", "") or "").strip()
    if location:
        parts.append(f"c:IsLocation({_normalize_const(location, 'LOCATION_')})")

    controller = str(spec.get("controller", "") or "").strip()
    if controller:
        clow = controller.lower()
        if clow in ("tp", "self", "0"):
            needs_tp[0] = True
            parts.append("c:IsControler(tp)")
        elif clow in ("1-tp", "opp", "opponent", "1"):
            needs_tp[0] = True
            parts.append("c:IsControler(1-tp)")
        else:
            parts.append(f"c:IsControler({controller})")

    min_lv = spec.get("min_level")
    max_lv = spec.get("max_level")
    if min_lv is not None and max_lv is not None and min_lv == max_lv:
        parts.append(f"c:IsLevel({min_lv})")
    else:
        if min_lv is not None:
            parts.append(f"c:IsLevelAbove({min_lv})")
        if max_lv is not None:
            parts.append(f"c:IsLevelBelow({max_lv})")

    min_atk = spec.get("min_atk")
    max_atk = spec.get("max_atk")
    if min_atk is not None:
        parts.append(f"c:IsAttackAbove({min_atk})")
    if max_atk is not None:
        parts.append(f"c:IsAttackBelow({max_atk})")

    min_def = spec.get("min_def")
    max_def = spec.get("max_def")
    if min_def is not None:
        parts.append(f"c:IsDefenseAbove({min_def})")
    if max_def is not None:
        parts.append(f"c:IsDefenseBelow({max_def})")

    position = str(spec.get("position", "") or "").strip()
    if position:
        plow = position.lower()
        if plow in ("faceup", "pos_faceup"):
            parts.append("c:IsFaceup()")
        elif plow in ("facedown", "pos_facedown"):
            parts.append("c:IsFacedown()")
        elif plow in ("attack", "pos_attack"):
            parts.append("c:IsAttackPos()")
        elif plow in ("defense", "pos_defense"):
            parts.append("c:IsDefensePos()")
        else:
            parts.append(f"c:IsPosition({_normalize_const(position, 'POS_')})")

    has_counter = spec.get("has_counter", "")
    if has_counter not in ("", None):
        parts.append(f"c:GetCounter({str(has_counter).strip()})>0")

    summoned_this_turn = spec.get("summoned_this_turn")
    if summoned_this_turn is True:
        parts.append("c:IsStatus(STATUS_SUMMON_TURN|STATUS_SPSUMMON_TURN|STATUS_FLIP_SUMMON_TURN)")
    elif summoned_this_turn is False:
        parts.append("not c:IsStatus(STATUS_SUMMON_TURN|STATUS_SPSUMMON_TURN|STATUS_FLIP_SUMMON_TURN)")

    for sub_clause in spec.get("clauses") or []:
        if isinstance(sub_clause, dict):
            sub_expr = _compile_filter_pipeline_expr(sub_clause, needs_tp)
            if sub_expr and sub_expr != "true":
                if " and " in sub_expr or " or " in sub_expr:
                    parts.append(f"({sub_expr})")
                else:
                    parts.append(sub_expr)

    if not parts:
        return "true"

    combinator = str(spec.get("combinator", "and") or "and").strip().lower()
    if combinator == "or":
        return " or ".join(parts)
    if combinator == "not":
        joined = " and ".join(parts)
        return f"not ({joined})" if len(parts) > 1 or " " in joined else f"not {joined}"
    return " and ".join(parts)


def _as_c_predicate(expr_or_fn: str) -> str:
    """Convert a filter function name or c-expression into a boolean expression on `c`."""
    raw = expr_or_fn.strip()
    if not raw or raw in ("aux.TRUE", "true"):
        return ""
    if _FN_REF_RE.match(raw):
        return f"{raw}(c)"
    return raw


def _wrap_ec_target(filter_expr: str, filter_emitter: _FilterEmitter) -> str:
    """Ensure a SetTarget callback receives `(e,c)` safely in ocgcore."""
    raw = filter_expr.strip()
    if not raw or raw in ("aux.TRUE", "aux.FALSE"):
        return raw or "aux.TRUE"
    if raw.startswith("function"):
        return raw
    if raw in filter_emitter.needs_tp:
        if filter_emitter.needs_tp[raw]:
            return f"function(e,c) return {raw}(c,e:GetHandlerPlayer()) end"
        return f"function(e,c) return {raw}(c) end"
    if _FN_REF_RE.match(raw):
        # e.g., Card.IsFaceup -> aux.TargetBoolFunction(Card.IsFaceup)
        if raw.startswith("s.") and not raw.endswith("filter"):
            return raw
        return f"function(e,c) return {raw}(c) end"
    if "c:" in raw or "c." in raw:
        return f"function(e,c) return {raw} end"
    return raw


def _build_value_map(
    eff: EffectGraph,
    global_edges: list[Any],
    registry: BlockRegistry,
    filter_emitter: _FilterEmitter,
) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Resolve value nodes and data edges into Lua expressions."""
    nodes_by_id = {vn.node_id: vn for vn in eff.value_nodes}
    all_edges = list(eff.data_edges) + list(global_edges)
    incoming: dict[tuple[str, str], str] = {}

    resolved: dict[str, str] = {}
    for _ in range(len(nodes_by_id) + 2):
        for vn in eff.value_nodes:
            params = dict(vn.params)
            for edge in all_edges:
                if edge.to_node == vn.node_id and edge.from_node in resolved:
                    params[edge.to_port] = resolved[edge.from_node]
            kind = vn.kind
            if kind.startswith("builtin:"):
                kind = kind.split(":", 1)[1]
            if kind == "constant":
                resolved[vn.node_id] = str(params.get("value", 0))
            elif kind == "setcode_ref":
                resolved[vn.node_id] = str(params.get("setcode", "0x0e00"))
            elif kind in ("atk_of_card", "expr_card_atk"):
                target = str(params.get("target", "e:GetHandler()"))
                resolved[vn.node_id] = f"{target}:GetAttack()"
            elif kind == "expr_card_level":
                target = str(params.get("target", "e:GetHandler()"))
                resolved[vn.node_id] = f"{target}:GetLevel()"
            elif kind == "expr_card_def":
                target = str(params.get("target", "e:GetHandler()"))
                resolved[vn.node_id] = f"{target}:GetDefense()"
            elif kind == "expr_lp_diff":
                resolved[vn.node_id] = "math.abs(Duel.GetLP(tp)-Duel.GetLP(1-tp))"
            elif kind == "expr_multiply":
                lhs = str(params.get("lhs", "1"))
                rhs = str(params.get("rhs", "500"))
                resolved[vn.node_id] = f"({lhs}*{rhs})"
            elif kind in ("count_matching", "expr_count_matching"):
                flt, takes_tp = filter_emitter.resolve_filter_ref(params, default="Card.IsFaceup")
                ls = str(params.get("location_self", "LOCATION_ONFIELD"))
                lo = str(params.get("location_opp", "0"))
                extra = ",tp" if takes_tp else ""
                resolved[vn.node_id] = f"Duel.GetMatchingGroupCount({flt},tp,{ls},{lo},nil{extra})"
            elif kind == "expr_higher_atk_than":
                lhs = str(params.get("lhs", "c:GetAttack()"))
                rhs = str(params.get("rhs", "2000"))
                resolved[vn.node_id] = f"({lhs}>{rhs})"
            elif kind == "filter_pipeline":
                resolved[vn.node_id] = filter_emitter.compile_pipeline(params)
            elif kind == "filter_is_type":
                ct = str(params.get("card_type", "TYPE_MONSTER"))
                resolved[vn.node_id] = f"c:IsType({ct})"
            elif kind == "filter_is_setcode":
                sc = str(params.get("setcode", "0x0e00"))
                resolved[vn.node_id] = f"c:IsSetCard({sc})"
            elif kind == "filter_level_range":
                mn = params.get("min_level", 1)
                mx = params.get("max_level", 4)
                resolved[vn.node_id] = f"(c:GetLevel()>={mn} and c:GetLevel()<={mx})"
            elif kind == "filter_atk_compare":
                op = str(params.get("op", "<="))
                val = params.get("value", 1500)
                resolved[vn.node_id] = f"(c:GetAttack(){op}{val})"
            elif kind == "filter_boolean_combine":
                comb = str(params.get("combinator", "and") or "and").strip().lower()
                lhs = str(params.get("lhs", "true"))
                rhs = str(params.get("rhs", "true"))
                if comb == "not":
                    resolved[vn.node_id] = f"(not ({lhs}))"
                else:
                    resolved[vn.node_id] = f"({lhs} {comb} {rhs})"
            else:
                blk = registry.get(vn.block_id or kind)
                if blk and blk.lua_template:
                    merged = {**blk.defaults, **params}
                    resolved[vn.node_id] = _format_lua_template(blk.lua_template, merged)
                else:
                    resolved[vn.node_id] = str(params.get("code", params.get("value", "0")))

    for edge in all_edges:
        if edge.from_node in resolved:
            incoming[(edge.to_node, edge.to_port)] = resolved[edge.from_node]
    return resolved, incoming


def _step_params(
    step: dict[str, Any],
    blk: BlockDefinition | None,
    port_exprs: dict[tuple[str, str], str],
) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if blk is not None:
        params.update(blk.defaults)
    params.update(step.get("params", {}))
    nid = step.get("node_id")
    if isinstance(nid, str) and nid:
        for (to_node, to_port), expr in port_exprs.items():
            if to_node == nid:
                if to_port == "filter" and expr in params:
                    continue
                params[to_port] = expr
    return params


def _collect_all_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for step in steps:
        out.append(step)
        for key in ("then_steps", "else_steps", "steps", "first_steps", "next_steps"):
            if isinstance(step.get(key), list):
                out.extend(_collect_all_steps(step[key]))
        if isinstance(step.get("branches"), dict):
            for bsteps in step["branches"].values():
                if isinstance(bsteps, list):
                    out.extend(_collect_all_steps(bsteps))
        if isinstance(step.get("options"), list):
            for opt in step["options"]:
                if isinstance(opt, dict) and isinstance(opt.get("steps"), list):
                    out.extend(_collect_all_steps(opt["steps"]))
    return out


def _collect_used_blocks(
    prog: VisualCardProgram,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Return (ordered helpers, ordered derived_blocks) required by program."""
    helpers: list[str] = list(prog.helpers)
    derived_out: list[dict[str, Any]] = []
    seen_derived: set[str] = set()

    def _add_derived(desc: dict[str, Any]) -> None:
        bid = str(desc.get("block_id", ""))
        if bid and bid not in seen_derived:
            seen_derived.add(bid)
            derived_out.append(dict(desc))
        hm = desc.get("helper_module")
        if isinstance(hm, str) and hm.strip() and hm.strip() not in helpers:
            helpers.append(hm.strip())

    for d in prog.derived_blocks:
        if isinstance(d, dict):
            _add_derived(d)

    all_block_ids: list[str] = list(prog.blocks_used)
    for eff in prog.effects:
        for lane in (eff.conditions, eff.costs, eff.targets):
            for st in _collect_all_steps(lane):
                all_block_ids.append(st["block_id"])
        for st in _collect_all_steps(eff.operations):
            all_block_ids.append(st["block_id"])
            cs = st.get("condition_socket")
            if isinstance(cs, dict) and isinstance(cs.get("block_id"), str):
                all_block_ids.append(cs["block_id"])

    for bid in all_block_ids:
        blk = _resolve_block(bid, registry, derived_map)
        if blk is None:
            continue
        if blk.helper_module and blk.helper_module not in helpers:
            helpers.append(blk.helper_module)
        if blk.source_pack != "builtin":
            _add_derived(blk.to_descriptor_dict())

    return helpers, derived_out


def _build_filter_expr(
    params: dict[str, Any],
    ability_check: str,
    filter_emitter: _FilterEmitter | None = None,
) -> tuple[str, bool]:
    """Build a Lua filter body on `c` and report whether it references `tp`."""
    clauses: list[str] = []
    uses_tp = False

    fp = params.get("filter_pipeline") or params.get("filter")
    if isinstance(fp, dict) and filter_emitter is not None:
        fn = filter_emitter.compile_pipeline(fp)
        if filter_emitter.needs_tp.get(fn):
            clauses.append(f"{fn}(c,tp)")
            uses_tp = True
        else:
            clauses.append(f"{fn}(c)")

    card_code = str(params.get("card_code", "") or "").strip()
    setcode = str(params.get("setcode", "") or "").strip()
    card_type = str(params.get("card_type", "") or "").strip()
    custom_filter = str(params.get("filter_expr", "") or "").strip()

    if custom_filter:
        if filter_emitter is not None and custom_filter in filter_emitter.needs_tp:
            if filter_emitter.needs_tp[custom_filter]:
                clauses.append(f"{custom_filter}(c,tp)")
                uses_tp = True
            else:
                clauses.append(f"{custom_filter}(c)")
        else:
            pred = _as_c_predicate(custom_filter)
            if pred:
                clauses.append(pred)
                if re.search(r"\btp\b", pred):
                    uses_tp = True
    if card_code:
        clauses.append(f"c:IsCode({card_code})")
    if setcode:
        clauses.append(f"c:IsSetCard({setcode})")
    if card_type:
        low = card_type.lower()
        if low == "monster":
            clauses.append("c:IsMonster()")
        elif low == "spell":
            clauses.append("c:IsSpell()")
        elif low == "trap":
            clauses.append("c:IsTrap()")
        else:
            clauses.append(f"c:IsType({card_type})")
    if ability_check:
        clauses.append(ability_check)
    return (" and ".join(clauses) if clauses else "true"), uses_tp


def _render_condition_expr(
    step: dict[str, Any],
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    value_exprs: dict[str, str],
    port_exprs: dict[tuple[str, str], str],
    filter_emitter: _FilterEmitter,
    pre_comments: list[str] | None = None,
) -> str:
    bid = _norm_bid(step.get("block_id", ""))
    blk = _resolve_block(step.get("block_id", ""), registry, derived_map)
    params = _step_params(step, blk, port_exprs)

    if bid == "builtin:psct_fallback":
        if pre_comments is not None:
            pre_comments.append(_psct_fallback_comment(params))
        return "true"
    if bid == "builtin:cond_control_name":
        code = params.get("card_code", "0")
        expr = f"Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsCode,{code}),tp,LOCATION_ONFIELD,0,1,nil)"
        return f"not {expr}" if params.get("negate") else expr
    if bid == "builtin:cond_phase_main":
        return "Duel.IsMainPhase()"
    if bid == "builtin:cond_opponent_controls_more":
        return "Duel.GetFieldGroupCount(tp,0,LOCATION_MZONE)>Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)"
    if bid == "builtin:cond_lp_below":
        return f"Duel.GetLP(tp)<{params.get('lp', 4000)}"
    if bid == "builtin:cond_turn_player":
        return f"Duel.GetTurnPlayer()=={params.get('owner', 'tp')}"
    if bid in ("builtin:cond_custom_lua", "builtin:raw_lua"):
        c_code = str(params.get("code", "true")).strip() or "true"
        if re.fullmatch(r"aux\.[a-zA-Z_]\w*(?:Condition|Cond|Con)", c_code):
            return f"{c_code}(e,tp,eg,ep,ev,re,r,rp)"
        return c_code
    if bid == "builtin:expr_higher_atk_than":
        lhs = params.get("lhs", "c:GetAttack()")
        rhs = params.get("rhs", "2000")
        return f"({lhs}>{rhs})"
    if bid == "builtin:cond_control_archetype":
        sc = params.get("setcode", "0x0e00")
        loc = params.get("location", "LOCATION_MZONE")
        mc = params.get("min_count", 1)
        return f"Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsSetCard,{sc}),tp,{loc},0,{mc},nil)"
    if bid == "builtin:cond_control_no_monsters":
        return "Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)==0"
    if bid == "builtin:cond_gy_has_card":
        flt, takes_tp = filter_emitter.resolve_filter_ref(params, default="Card.IsMonster")
        mc = params.get("min_count", 1)
        self_gy = params.get("self_gy", True)
        ls = "LOCATION_GRAVE" if self_gy else "0"
        lo = "0" if self_gy else "LOCATION_GRAVE"
        extra = ",tp" if takes_tp else ""
        return f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},{mc},nil{extra})"
    if bid == "builtin:cond_attacker_check":
        player = params.get("player", "tp")
        return f"Duel.GetAttacker() and Duel.GetAttacker():IsControler({player})"
    if bid == "builtin:cond_chain_is_monster_spell_trap":
        atype = params.get("active_type", "TYPE_MONSTER|TYPE_SPELL|TYPE_TRAP")
        opp_only = params.get("opponent_only", True)
        prefix = "rp==1-tp and " if opp_only else ""
        return f"{prefix}re:IsActiveType({atype}) and Duel.IsChainNegatable(ev)"
    if bid == "builtin:cond_lp_higher":
        margin = params.get("margin", 0)
        return f"Duel.GetLP(tp)>Duel.GetLP(1-tp)+{margin}"
    if bid == "builtin:cond_exact_cards_in_hand":
        pl = params.get("player", "tp")
        mn = params.get("min_count", 0)
        mx = params.get("max_count", 0)
        return f"(Duel.GetFieldGroupCount({pl},LOCATION_HAND,0)>={mn} and Duel.GetFieldGroupCount({pl},LOCATION_HAND,0)<={mx})"
    if bid == "builtin:cond_card_is_equipped":
        target = params.get("target", "e:GetHandler()")
        return f"{target}:GetEquipCount()>0"
    if bid == "builtin:cond_field_has_counter":
        cid = params.get("counter_id", "0x1e00")
        mc = params.get("min_count", 1)
        return f"Duel.GetCounter(tp,1,1,{cid})>={mc}"
    if bid == "builtin:cond_turn_count_gte":
        tc = params.get("turn_count", 2)
        return f"Duel.GetTurnCount()>={tc}"
    if bid == "builtin:cond_summoned_type":
        st = params.get("summon_type", "SUMMON_TYPE_SPECIAL")
        return f"e:GetHandler():IsSummonType({st})"

    nid = step.get("node_id")
    if isinstance(nid, str) and nid in value_exprs:
        return value_exprs[nid]
    if blk and blk.lua_template:
        return _format_lua_template(blk.lua_template, params)
    return "true"


_TRACKABLE_INT_DUEL_CALL_RE = re.compile(
    r"^(\s*)(Duel\.(?:Destroy|Remove|Draw|SendtoHand|SendtoGrave|SendtoDeck|"
    r"SpecialSummon|Recover|Damage|DiscardHand|DiscardDeck|ChangePosition|GetControl)\(.+\))\s*$"
)
_TRACKABLE_BOOL_DUEL_CALL_RE = re.compile(
    r"^(\s*)(Duel\.(?:NegateActivation|NegateAttack|Equip)\(.+\))\s*$"
)


def _instrument_conjunction_first_lines(lines: list[str], ok_var: str) -> tuple[list[str], bool]:
    """Instrument action lines in first_steps so `ok_var` tracks whether the action resolved > 0."""
    out: list[str] = []
    instrumented = False
    for ln in lines:
        m_if_neg = re.match(r"^(\s*)if\s+(Duel\.NegateActivation\([^)]+\))(.*)$", ln)
        if m_if_neg:
            out.append(f"{m_if_neg.group(1)}local _neg_ok={m_if_neg.group(2)}")
            out.append(f"{m_if_neg.group(1)}if _neg_ok then {ok_var}=true end")
            out.append(f"{m_if_neg.group(1)}if _neg_ok{m_if_neg.group(3)}")
            instrumented = True
            continue
        m_if_int = re.match(
            r"^(\s*)if\s+(.+?)\s+then\s+(Duel\.(?:Destroy|Remove|Draw|SendtoHand|SendtoGrave|SendtoDeck|"
            r"SpecialSummon|Recover|Damage|DiscardHand|DiscardDeck|ChangePosition|GetControl)\(.+\))\s+end\s*$",
            ln,
        )
        if m_if_int:
            out.append(f"{m_if_int.group(1)}if ({m_if_int.group(2)}) and ({m_if_int.group(3)})>0 then {ok_var}=true end")
            instrumented = True
            continue
        m_int = _TRACKABLE_INT_DUEL_CALL_RE.match(ln)
        if m_int:
            out.append(f"{m_int.group(1)}if ({m_int.group(2)})>0 then {ok_var}=true end")
            instrumented = True
            continue
        m_bool = _TRACKABLE_BOOL_DUEL_CALL_RE.match(ln)
        if m_bool:
            out.append(f"{m_bool.group(1)}if {m_bool.group(2)} then {ok_var}=true end")
            instrumented = True
            continue
        out.append(ln)
    return out, instrumented


def _emit_step_lines(
    step: dict[str, Any],
    eff_id: str,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    value_exprs: dict[str, str],
    port_exprs: dict[tuple[str, str], str],
    filter_emitter: _FilterEmitter,
    helper_funcs: list[str],
    counter: list[int],
    desc_counter: list[int],
    conj_counter: list[int],
    has_targets: bool,
    all_matching_info: tuple[str, str, str, str] | None = None,
    var_counter: list[int] | None = None,
    default_owner: str = "e:GetHandler()",
    helper_sig_args: dict[str, str] | None = None,
    is_last: bool = False,
) -> list[str]:
    bid = _norm_bid(step["block_id"])
    blk = _resolve_block(step["block_id"], registry, derived_map)
    params = _step_params(step, blk, port_exprs)
    raw_params = step.get("params", {}) or {}

    if bid == "builtin:psct_fallback":
        return [_psct_fallback_comment(params)]

    if bid == "builtin:raw_lua":
        code = str(params.get("code", "")).rstrip()
        return code.splitlines() if code else []

    if bid == "builtin:chain_limit_neither_respond":
        # Emitted inside SetTarget; do not emit duplicate dead call in SetOperation.
        return []

    if bid == "builtin:act_draw_cards":
        player = params.get("player", "tp")
        count = params.get("count", 1)
        return [f"Duel.Draw({player},{count},REASON_EFFECT)"]

    if bid == "builtin:act_damage_opponent":
        player = params.get("player", "1-tp")
        amount = params.get("amount", 500)
        return [f"Duel.Damage({player},{amount},REASON_EFFECT)"]

    if bid == "builtin:act_gain_lp":
        player = params.get("player", "tp")
        amount = params.get("amount", 1000)
        return [f"Duel.Recover({player},{amount},REASON_EFFECT)"]

    if bid == "builtin:act_add_counter":
        target = params.get("target", "e:GetHandler()")
        cid = params.get("counter_id", "0x1e00")
        cnt = params.get("count", 1)
        if target == "e:GetHandler()":
            return [
                "local c=e:GetHandler()",
                f"if c:IsRelateToEffect(e) and c:IsFaceup() then c:AddCounter({cid},{cnt}) end",
            ]
        if target == "tc" and has_targets:
            return [
                "local tc=Duel.GetFirstTarget()",
                f"if tc and tc:IsRelateToEffect(e) and tc:IsFaceup() then tc:AddCounter({cid},{cnt}) end",
            ]
        return [f"{target}:AddCounter({cid},{cnt})"]

    if bid == "builtin:act_apply_atk_boost":
        amount = params.get("amount", 500)
        reset = params.get("reset", "RESET_EVENT|RESETS_STANDARD_DISABLE|RESET_PHASE|PHASE_END")
        return [
            "local c=e:GetHandler()",
            "if c:IsRelateToEffect(e) and c:IsFaceup() then",
            "\tlocal e1=Effect.CreateEffect(c)",
            "\te1:SetType(EFFECT_TYPE_SINGLE)",
            "\te1:SetCode(EFFECT_UPDATE_ATTACK)",
            f"\te1:SetValue({amount})",
            f"\te1:SetReset({reset})",
            "\tc:RegisterEffect(e1)",
            "end",
        ]

    if bid == "builtin:act_search_deck_to_hand":
        loc = params.get("location", "LOCATION_DECK")
        count = params.get("count", 1)
        fn_name = str(params.get("filter_fn") or "")
        uses_tp = False
        if not fn_name:
            counter[0] += 1
            fn_name = f"s.{eff_id}_thfilter" if counter[0] == 1 else f"s.{eff_id}_thfilter{counter[0]}"
            expr, uses_tp = _build_filter_expr(params, "c:IsAbleToHand()", filter_emitter)
            sig = "(c,tp)" if uses_tp else "(c)"
            helper_funcs.append(f"function {fn_name}{sig}\n\treturn {expr}\nend")
        extra = ",tp" if uses_tp else ""
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)",
            f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,{count},{count},nil{extra})",
            "if #g>0 then",
            "\tDuel.SendtoHand(g,nil,REASON_EFFECT)",
            "\tDuel.ConfirmCards(1-tp,g)",
            "end",
        ]

    if bid == "builtin:act_special_summon":
        loc = params.get("location", "LOCATION_HAND|LOCATION_GRAVE")
        count = params.get("count", 1)
        ignore_cond = _lua_bool(params.get("ignore_cond", False))
        if has_targets:
            return [
                "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end",
                "local tg=Duel.GetTargetCards(e)",
                f"if #tg>0 then Duel.SpecialSummon(tg,0,tp,tp,{ignore_cond},false,POS_FACEUP) end",
            ]
        counter[0] += 1
        fn_name = f"s.{eff_id}_spfilter" if counter[0] == 1 else f"s.{eff_id}_spfilter{counter[0]}"
        expr, _ = _build_filter_expr(
            params, f"c:IsCanBeSpecialSummoned(e,0,tp,{ignore_cond},false)", filter_emitter
        )
        helper_funcs.append(f"function {fn_name}(c,e,tp)\n\treturn {expr}\nend")
        return [
            "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end",
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)",
            f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,{count},{count},nil,e,tp)",
            "if #g>0 then",
            f"\tDuel.SpecialSummon(g,0,tp,tp,{ignore_cond},false,POS_FACEUP)",
            "end",
        ]

    if bid == "builtin:act_special_summon_negated":
        loc = params.get("location", "LOCATION_GRAVE")
        pos = params.get("position", "POS_FACEUP")
        ignore_cond = _lua_bool(params.get("ignore_cond", False))
        if has_targets:
            head = [
                "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end",
                "local tc=Duel.GetFirstTarget()",
                f"if tc and tc:IsRelateToEffect(e) and Duel.SpecialSummonStep(tc,0,tp,tp,{ignore_cond},false,{pos}) then",
            ]
        else:
            counter[0] += 1
            fn_name = f"s.{eff_id}_spfilter" if counter[0] == 1 else f"s.{eff_id}_spfilter{counter[0]}"
            expr, _ = _build_filter_expr(
                params,
                f"c:IsCanBeSpecialSummoned(e,0,tp,{ignore_cond},false,{pos})",
                filter_emitter,
            )
            helper_funcs.append(f"function {fn_name}(c,e,tp)\n\treturn {expr}\nend")
            head = [
                "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end",
                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)",
                f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,1,1,nil,e,tp)",
                "local tc=g:GetFirst()",
                f"if tc and Duel.SpecialSummonStep(tc,0,tp,tp,{ignore_cond},false,{pos}) then",
            ]
        return head + [
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())",
            "\te1:SetType(EFFECT_TYPE_SINGLE)",
            "\te1:SetCode(EFFECT_DISABLE)",
            "\te1:SetReset(RESET_EVENT+RESETS_STANDARD)",
            "\ttc:RegisterEffect(e1)",
            "\tlocal e2=Effect.CreateEffect(e:GetHandler())",
            "\te2:SetType(EFFECT_TYPE_SINGLE)",
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)",
            "\te2:SetReset(RESET_EVENT+RESETS_STANDARD)",
            "\ttc:RegisterEffect(e2)",
            "end",
            "Duel.SpecialSummonComplete()",
        ]

    if bid == "builtin:act_destroy_targets":
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            return [
                "local c=e:GetHandler()",
                "if c:IsRelateToEffect(e) then Duel.Destroy(c,REASON_EFFECT) end",
            ]
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                "if #tg>0 then Duel.Destroy(tg,REASON_EFFECT) end",
            ]
        if all_matching_info is not None:
            flt, ls, lo, extra = all_matching_info
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                "if #g>0 then Duel.Destroy(g,REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD")
        cnt = params.get("count", 1)
        flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
        extra = filter_emitter.extra_args(flt)
        if params.get("all_matching") or cnt == 0:
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                "if #g>0 then Duel.Destroy(g,REASON_EFFECT) end",
            ]
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_DESTROY)",
            f"local g=Duel.SelectMatchingCard(tp,{flt},tp,{ls},{lo},{cnt},{cnt},nil{extra})",
            "if #g>0 then Duel.Destroy(g,REASON_EFFECT) end",
        ]

    if bid == "builtin:act_banish_targets":
        pos = params.get("position", "POS_FACEUP")
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            return [
                "local c=e:GetHandler()",
                f"if c:IsRelateToEffect(e) then Duel.Remove(c,{pos},REASON_EFFECT) end",
            ]
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                f"if #tg>0 then Duel.Remove(tg,{pos},REASON_EFFECT) end",
            ]
        if all_matching_info is not None:
            flt, ls, lo, extra = all_matching_info
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                f"if #g>0 then Duel.Remove(g,{pos},REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD|LOCATION_GRAVE")
        cnt = params.get("count", 1)
        flt, _ = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToRemove")
        extra = filter_emitter.extra_args(flt)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)",
            f"local g=Duel.SelectMatchingCard(tp,{flt},tp,{ls},{lo},{cnt},{cnt},nil{extra})",
            f"if #g>0 then Duel.Remove(g,{pos},REASON_EFFECT) end",
        ]

    if bid == "builtin:act_send_to_gy":
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            return [
                "local c=e:GetHandler()",
                "if c:IsRelateToEffect(e) then Duel.SendtoGrave(c,REASON_EFFECT) end",
            ]
        if params.get("target") == "tc" and has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                "if #tg>0 then Duel.SendtoGrave(tg,REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "LOCATION_DECK")
        lo = params.get("location_opp", "0")
        cnt = params.get("count", 1)
        flt, _ = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToGrave")
        extra = filter_emitter.extra_args(flt)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TOGRAVE)",
            f"local g=Duel.SelectMatchingCard(tp,{flt},tp,{ls},{lo},{cnt},{cnt},nil{extra})",
            "if #g>0 then Duel.SendtoGrave(g,REASON_EFFECT) end",
        ]

    if bid == "builtin:act_excavate_top_n":
        cnt = params.get("count", 3)
        player = params.get("player", "tp")
        return [
            f"Duel.ConfirmDecktop({player},{cnt})",
            f"local g=Duel.GetDecktopGroup({player},{cnt})",
        ]

    if bid == "builtin:act_mill_cards":
        player = params.get("player", "tp")
        cnt = params.get("count", 3)
        return [f"Duel.DiscardDeck({player},{cnt},REASON_EFFECT)"]

    if bid in (
        "builtin:act_shuffle_into_deck",
        "builtin:act_place_on_top_deck",
        "builtin:act_place_on_bottom_deck",
    ):
        seq_map = {
            "builtin:act_shuffle_into_deck": "SEQ_DECKSHUFFLE",
            "builtin:act_place_on_top_deck": "SEQ_DECKTOP",
            "builtin:act_place_on_bottom_deck": "SEQ_DECKBOTTOM",
        }
        seq = seq_map[bid]
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                f"if #tg>0 then Duel.SendtoDeck(tg,nil,{seq},REASON_EFFECT) end",
            ]
        if all_matching_info is not None:
            flt, ls, lo, extra = all_matching_info
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                f"if #g>0 then Duel.SendtoDeck(g,nil,{seq},REASON_EFFECT) end",
            ]
        cnt = params.get("count", 1)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TODECK)",
            f"local g=Duel.SelectMatchingCard(tp,Card.IsAbleToDeck,tp,LOCATION_ONFIELD|LOCATION_GRAVE,0,{cnt},{cnt},nil)",
            f"if #g>0 then Duel.SendtoDeck(g,nil,{seq},REASON_EFFECT) end",
        ]

    if bid == "builtin:act_return_to_hand":
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                "if #tg>0 then Duel.SendtoHand(tg,nil,REASON_EFFECT) end",
            ]
        if all_matching_info is not None:
            flt, ls, lo, extra = all_matching_info
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                "if #g>0 then Duel.SendtoHand(g,nil,REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD")
        cnt = params.get("count", 1)
        flt, takes_tp = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToHand")
        extra = ",tp" if takes_tp else ""
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_RTOHAND)",
            f"local g=Duel.SelectMatchingCard(tp,{flt},tp,{ls},{lo},{cnt},{cnt},nil{extra})",
            "if #g>0 then Duel.SendtoHand(g,nil,REASON_EFFECT) end",
        ]

    if bid == "builtin:act_discard_opponent":
        cnt = params.get("count", 1)
        if params.get("random"):
            return [
                f"local g=Duel.GetFieldGroup(tp,0,LOCATION_HAND):RandomSelect(tp,{cnt})",
                "if #g>0 then Duel.SendtoGrave(g,REASON_EFFECT|REASON_DISCARD) end",
            ]
        return [f"Duel.DiscardHand(1-tp,nil,{cnt},{cnt},REASON_EFFECT|REASON_DISCARD)"]

    if bid == "builtin:act_banish_until_end_phase":
        pos = params.get("position", "POS_FACEUP")
        rphase = params.get("reset_phase", "PHASE_END")
        bind_tc = (
            "local tc=Duel.GetFirstTarget()\nif tc and tc:IsRelateToEffect(e) and "
            if has_targets
            else "local tc=e:GetHandler()\nif tc:IsRelateToEffect(e) and "
        )
        return [
            f"{bind_tc}Duel.Remove(tc,{pos},REASON_EFFECT|REASON_TEMPORARY)>0 then",
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())",
            "\te1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)",
            f"\te1:SetCode(EVENT_PHASE+{rphase})",
            f"\te1:SetReset(RESET_PHASE+{rphase})",
            "\te1:SetLabelObject(tc)",
            "\te1:SetCountLimit(1)",
            "\te1:SetOperation(function(e) Duel.ReturnToField(e:GetLabelObject()) end)",
            "\tDuel.RegisterEffect(e1,tp)",
            "end",
        ]

    if bid == "builtin:act_equip_to_target":
        eq_card = params.get("equip_card", "e:GetHandler()")
        target = params.get("target", "tc")
        if target == "tc" and has_targets:
            return [
                f"local eqc={eq_card}",
                "local tc=Duel.GetFirstTarget()",
                "if eqc:IsRelateToEffect(e) and tc and tc:IsRelateToEffect(e) and tc:IsFaceup() then",
                "\tDuel.Equip(tp,eqc,tc)",
                "end",
            ]
        return [f"Duel.Equip(tp,{eq_card},{target})"]

    if bid == "builtin:act_attach_xyz_material":
        xyz_m = params.get("xyz_monster", "e:GetHandler()")
        mat_g = params.get("material_group", "g")
        if mat_g == "g" and has_targets:
            return [
                "local g=Duel.GetTargetCards(e)",
                f"if #g>0 and {xyz_m}:IsRelateToEffect(e) then Duel.Overlay({xyz_m},g) end",
            ]
        return [f"Duel.Overlay({xyz_m},{mat_g})"]

    if bid == "builtin:act_change_battle_position":
        pos = params.get("position", "POS_FACEUP_DEFENSE")
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                f"if #tg>0 then Duel.ChangePosition(tg,{pos}) end",
            ]
        if all_matching_info is not None:
            flt, ls, lo, extra = all_matching_info
            return [
                f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
                f"if #g>0 then Duel.ChangePosition(g,{pos}) end",
            ]
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_POSCHANGE)",
            "local g=Duel.SelectMatchingCard(tp,Card.IsCanChangePosition,tp,LOCATION_MZONE,LOCATION_MZONE,1,1,nil)",
            f"if #g>0 then Duel.ChangePosition(g,{pos}) end",
        ]

    if bid == "builtin:act_take_control":
        until_phase = params.get("until_phase", "PHASE_END")
        permanent = bool(params.get("permanent", False))
        ctrl_call = "Duel.GetControl(tc,tp)" if permanent else f"Duel.GetControl(tc,tp,{until_phase},1)"
        if has_targets:
            return [
                "local tc=Duel.GetFirstTarget()",
                f"if tc and tc:IsRelateToEffect(e) then {ctrl_call} end",
            ]
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_CONTROL)",
            "local g=Duel.SelectMatchingCard(tp,Card.IsControlerCanBeChanged,tp,0,LOCATION_MZONE,1,1,nil)",
            "local tc=g:GetFirst()",
            f"if tc then {ctrl_call} end",
        ]

    if bid == "builtin:act_place_in_st_or_pend_zone":
        loc = params.get("location", "LOCATION_SZONE")
        pos = params.get("position", "POS_FACEUP")
        if has_targets:
            return [
                "local tc=Duel.GetFirstTarget()",
                f"if tc and tc:IsRelateToEffect(e) then Duel.MoveToField(tc,tp,tp,{loc},{pos},true) end",
            ]
        return [
            "local tc=e:GetHandler()",
            f"if tc:IsRelateToEffect(e) then Duel.MoveToField(tc,tp,tp,{loc},{pos},true) end",
        ]

    if bid == "builtin:act_summon_token":
        tcode = params.get("token_code", "990000001")
        cnt = params.get("count", 1)
        atk = params.get("atk", 0)
        defn = params.get("def", 0)
        lv = params.get("level", 1)
        race = params.get("race", "RACE_FIEND")
        attr = params.get("attribute", "ATTRIBUTE_DARK")
        return [
            f"if Duel.GetLocationCount(tp,LOCATION_MZONE)<{cnt} then return end",
            f"if not Duel.IsPlayerCanSpecialSummonMonster(tp,{tcode},0,TYPES_TOKEN,{atk},{defn},{lv},{race},{attr}) then return end",
            f"for i=1,{cnt} do",
            f"\tlocal token=Duel.CreateToken(tp,{tcode})",
            "\tDuel.SpecialSummonStep(token,0,tp,tp,false,false,POS_FACEUP)",
            "end",
            "Duel.SpecialSummonComplete()",
        ]

    if bid == "builtin:act_extra_normal_summon":
        flt_raw = str(params.get("filter_expr", "aux.TRUE") or "aux.TRUE")
        tg_fn = _wrap_ec_target(flt_raw, filter_emitter)
        return [
            "local e1=Effect.CreateEffect(e:GetHandler())",
            "e1:SetType(EFFECT_TYPE_FIELD)",
            "e1:SetCode(EFFECT_EXTRA_SUMMON_COUNT)",
            "e1:SetTargetRange(LOCATION_HAND+LOCATION_MZONE,0)",
            f"e1:SetTarget({tg_fn})",
            "e1:SetReset(RESET_PHASE+PHASE_END)",
            "Duel.RegisterEffect(e1,tp)",
        ]

    if bid == "builtin:act_copy_effect":
        target = params.get("target", "tc")
        reset = params.get("reset", "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END")
        if target == "tc" and has_targets:
            return [
                "local tc=Duel.GetFirstTarget()",
                "if tc and tc:IsRelateToEffect(e) then",
                "\tlocal code=tc:GetOriginalCodeRule()",
                f"\te:GetHandler():CopyEffect(code,{reset},1)",
                "end",
            ]
        return [
            f"local code={target}:GetOriginalCodeRule()",
            f"e:GetHandler():CopyEffect(code,{reset},1)",
        ]

    if bid in (
        "builtin:act_grant_extra_attack",
        "builtin:act_change_level",
        "builtin:act_change_attribute_race",
        "builtin:act_negate_effect",
        "builtin:act_modify_atk_def",
        "builtin:act_set_atk_def",
        "builtin:act_double_atk",
        "builtin:act_halve_atk",
        "builtin:restrict_cannot_attack_turn",
    ):
        target = str(params.get("target", "e:GetHandler()") or "e:GetHandler()")
        reset = params.get("reset", "RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END")
        inner: list[str] = []
        if bid == "builtin:act_grant_extra_attack":
            ea = params.get("extra_attacks", 1)
            code = "EFFECT_EXTRA_ATTACK_MONSTER" if params.get("monsters_only") else "EFFECT_EXTRA_ATTACK"
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                f"e1:SetCode({code})",
                f"e1:SetValue({ea})",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
        elif bid == "builtin:act_change_level":
            val = params.get("delta_or_level", 1)
            code = "EFFECT_CHANGE_LEVEL" if params.get("is_set") else "EFFECT_UPDATE_LEVEL"
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                f"e1:SetCode({code})",
                f"e1:SetValue({val})",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
        elif bid == "builtin:act_change_attribute_race":
            ecode = params.get("effect_code", "EFFECT_CHANGE_ATTRIBUTE")
            val = params.get("value", "ATTRIBUTE_DARK")
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                f"e1:SetCode({ecode})",
                f"e1:SetValue({val})",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
        elif bid == "builtin:act_negate_effect":
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_DISABLE)",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
                "local e2=Effect.CreateEffect(e:GetHandler())",
                "e2:SetType(EFFECT_TYPE_SINGLE)",
                "e2:SetCode(EFFECT_DISABLE_EFFECT)",
                f"e2:SetReset({reset})",
                f"{target}:RegisterEffect(e2)",
            ]
        elif bid == "builtin:act_modify_atk_def":
            atk_d = params.get("atk_delta", 500)
            def_d = params.get("def_delta", 500)
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_UPDATE_ATTACK)",
                f"e1:SetValue({atk_d})",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
                "local e2=e1:Clone()",
                "e2:SetCode(EFFECT_UPDATE_DEFENSE)",
                f"e2:SetValue({def_d})",
                f"{target}:RegisterEffect(e2)",
            ]
        elif bid == "builtin:act_set_atk_def":
            atk_v = params.get("atk", 0)
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_SET_ATTACK_FINAL)",
                f"e1:SetValue({atk_v})",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
            if "def" in step.get("params", {}) or params.get("def", 0) != 0:
                def_v = params.get("def", 0)
                inner.extend(
                    [
                        "local e2=e1:Clone()",
                        "e2:SetCode(EFFECT_SET_DEFENSE_FINAL)",
                        f"e2:SetValue({def_v})",
                        f"{target}:RegisterEffect(e2)",
                    ]
                )
        elif bid == "builtin:act_double_atk":
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_SET_ATTACK_FINAL)",
                f"e1:SetValue({target}:GetAttack()*2)",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
        elif bid == "builtin:act_halve_atk":
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_SET_ATTACK_FINAL)",
                f"e1:SetValue(math.ceil({target}:GetAttack()/2))",
                f"e1:SetReset({reset})",
                f"{target}:RegisterEffect(e1)",
            ]
        elif bid == "builtin:restrict_cannot_attack_turn":
            inner = [
                "local e1=Effect.CreateEffect(e:GetHandler())",
                "e1:SetType(EFFECT_TYPE_SINGLE)",
                "e1:SetCode(EFFECT_CANNOT_ATTACK)",
                "e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)",
                f"{target}:RegisterEffect(e1)",
            ]

        if target == "tc" and has_targets:
            return ["local tc=Duel.GetFirstTarget()", "if tc and tc:IsRelateToEffect(e) and tc:IsFaceup() then"] + _indent(inner) + ["end"]
        return inner

    if bid == "builtin:restrict_cannot_spsummon_except":
        exc_flt = _wrap_ec_target(str(params.get("exception_filter", "aux.FALSE") or "aux.FALSE"), filter_emitter)
        prop_line = "e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET+EFFECT_FLAG_OATH)" if params.get("oath", True) else "e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET)"
        return [
            "local e1=Effect.CreateEffect(e:GetHandler())",
            "e1:SetType(EFFECT_TYPE_FIELD)",
            prop_line,
            "e1:SetCode(EFFECT_CANNOT_SPECIAL_SUMMON)",
            "e1:SetTargetRange(1,0)",
            f"e1:SetTarget({exc_flt})",
            "e1:SetReset(RESET_PHASE+PHASE_END)",
            "Duel.RegisterEffect(e1,tp)",
        ]

    if bid == "builtin:act_negate_activation_and_destroy":
        if params.get("destroy", True):
            return [
                "if Duel.NegateActivation(ev) and re:GetHandler():IsRelateToEffect(re) then",
                "\tDuel.Destroy(eg,REASON_EFFECT)",
                "end",
            ]
        return ["Duel.NegateActivation(ev)"]

    if bid == "builtin:act_negate_summon":
        lines = ["Duel.NegateSummon(eg)"]
        if params.get("destroy", True):
            lines.append("Duel.Destroy(eg,REASON_EFFECT)")
        return lines

    if bid == "builtin:act_negate_attack":
        return ["Duel.NegateAttack()"]

    if bid == "builtin:act_negate_chain_effect":
        return ["Duel.NegateEffect(ev)"]

    if bid == "builtin:act_negate_target_monster_effects":
        reset = params.get("reset", "RESETS_STANDARD_PHASE_END")
        neg_col = bool(params.get("negate_column_st", False))
        out = [
            "local c=e:GetHandler()",
            "local tc=Duel.GetFirstTarget()",
            "if tc and tc:IsFaceup() and tc:IsRelateToEffect(e) and not tc:IsDisabled() then",
            "\tDuel.NegateRelatedChain(tc,RESET_TURN_SET)",
            "\tlocal e1=Effect.CreateEffect(c)",
            "\te1:SetType(EFFECT_TYPE_SINGLE)",
            "\te1:SetCode(EFFECT_DISABLE)",
            f"\te1:SetReset({reset})",
            "\ttc:RegisterEffect(e1)",
            "\tlocal e2=Effect.CreateEffect(c)",
            "\te2:SetType(EFFECT_TYPE_SINGLE)",
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)",
            "\te2:SetValue(RESET_TURN_SET)",
            f"\te2:SetReset({reset})",
            "\ttc:RegisterEffect(e2)",
        ]
        if neg_col:
            out.extend(
                [
                    "\tif c:IsRelateToEffect(e) and c:IsPreviousPosition(POS_FACEDOWN) then",
                    "\t\tDuel.BreakEffect()",
                    "\t\tc:RegisterFlagEffect(id,RESET_CHAIN,0,0)",
                    "\t\tlocal seq=c:GetSequence()",
                    "\t\tlocal e3=Effect.CreateEffect(c)",
                    "\t\te3:SetType(EFFECT_TYPE_FIELD)",
                    "\t\te3:SetCode(EFFECT_DISABLE)",
                    "\t\te3:SetTargetRange(LOCATION_ONFIELD,LOCATION_ONFIELD)",
                    "\t\te3:SetTarget(function(ef,cc) local sseq=seq if cc:IsControler(1-ef:GetHandlerPlayer()) then sseq=4-sseq end return cc:IsSpellTrap() and sseq==cc:GetSequence() and cc:GetFlagEffect(id)==0 end)",
                    "\t\te3:SetReset(RESET_PHASE|PHASE_END)",
                    "\t\tDuel.RegisterEffect(e3,tp)",
                    "\tend",
                ]
            )
        out.append("end")
        return out

    if bid == "builtin:act_draw_on_opponent_spsummon":
        cnt = params.get("count", 1)
        return [
            "local c=e:GetHandler()",
            "local e1=Effect.CreateEffect(c)",
            "e1:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)",
            "e1:SetProperty(EFFECT_FLAG_DELAY)",
            "e1:SetCode(EVENT_SPSUMMON_SUCCESS)",
            "e1:SetCondition(function(ef,p,eg,ep,ev,re,r,rp) return eg:IsExists(function(sc) return sc:GetSummonPlayer()==1-p end,1,nil) and (not re:IsHasType(EFFECT_TYPE_ACTIONS) or re:IsHasType(EFFECT_TYPE_CONTINUOUS)) end)",
            f"e1:SetOperation(function(ef,p) Duel.Draw(p,{cnt},REASON_EFFECT) end)",
            "e1:SetReset(RESET_PHASE|PHASE_END)",
            "Duel.RegisterEffect(e1,tp)",
            "local e2=Effect.CreateEffect(c)",
            "e2:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)",
            "e2:SetCode(EVENT_SPSUMMON_SUCCESS)",
            "e2:SetCondition(function(ef,p,eg,ep,ev,re,r,rp) return eg:IsExists(function(sc) return sc:GetSummonPlayer()==1-p end,1,nil) and re:IsHasType(EFFECT_TYPE_ACTIONS) and not re:IsHasType(EFFECT_TYPE_CONTINUOUS) end)",
            "e2:SetOperation(function(ef,p) Duel.RegisterFlagEffect(p,id,RESET_CHAIN,0,1) end)",
            "e2:SetReset(RESET_PHASE|PHASE_END)",
            "Duel.RegisterEffect(e2,tp)",
            "local e3=Effect.CreateEffect(c)",
            "e3:SetType(EFFECT_TYPE_CONTINUOUS+EFFECT_TYPE_FIELD)",
            "e3:SetCode(EVENT_CHAIN_SOLVED)",
            "e3:SetCondition(function(ef,p) return Duel.GetFlagEffect(p,id)>0 end)",
            f"e3:SetOperation(function(ef,p) local n=Duel.GetFlagEffect(p,id) Duel.ResetFlagEffect(p,id) Duel.Draw(p,n*{cnt},REASON_EFFECT) end)",
            "e3:SetReset(RESET_PHASE|PHASE_END)",
            "Duel.RegisterEffect(e3,tp)",
        ]

    if bid == "builtin:act_spsummon_tethered":
        pos = params.get("position", "POS_FACEUP_ATTACK")
        ign = _lua_bool(params.get("ignore_cond", False))
        return [
            "local c=e:GetHandler()",
            "local tc=Duel.GetFirstTarget()",
            f"if tc and tc:IsRelateToEffect(e) and Duel.SpecialSummonStep(tc,0,tp,tp,{ign},false,{pos}) and c:IsRelateToEffect(e) then",
            "\tc:SetCardTarget(tc)",
            "end",
            "Duel.SpecialSummonComplete()",
        ]

    if bid == "builtin:act_spsummon_from_hand_or_deck_negated":
        loc = params.get("location", "LOCATION_HAND|LOCATION_DECK")
        pos = params.get("position", "POS_FACEUP")
        no_syn = bool(params.get("cannot_be_synchro_material", True))
        counter[0] += 1
        fn_name = f"s.{eff_id}_spfilter" if counter[0] == 1 else f"s.{eff_id}_spfilter{counter[0]}"
        expr, _ = _build_filter_expr(
            params,
            f"c:IsCanBeSpecialSummoned(e,0,tp,false,false,{pos})",
            filter_emitter,
        )
        helper_funcs.append(f"function {fn_name}(c,e,tp)\n\treturn {expr}\nend")
        out = [
            "if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end",
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)",
            f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,1,1,nil,e,tp)",
            "local tc=g:GetFirst()",
            f"if tc and Duel.SpecialSummonStep(tc,0,tp,tp,false,false,{pos}) then",
            "\tlocal e1=Effect.CreateEffect(e:GetHandler())",
            "\te1:SetType(EFFECT_TYPE_SINGLE)",
            "\te1:SetCode(EFFECT_DISABLE)",
            "\te1:SetReset(RESET_EVENT|RESETS_STANDARD)",
            "\ttc:RegisterEffect(e1,true)",
            "\tlocal e2=Effect.CreateEffect(e:GetHandler())",
            "\te2:SetType(EFFECT_TYPE_SINGLE)",
            "\te2:SetCode(EFFECT_DISABLE_EFFECT)",
            "\te2:SetReset(RESET_EVENT|RESETS_STANDARD)",
            "\ttc:RegisterEffect(e2,true)",
        ]
        if no_syn:
            out.extend(
                [
                    "\tlocal e3=Effect.CreateEffect(e:GetHandler())",
                    "\te3:SetType(EFFECT_TYPE_SINGLE)",
                    "\te3:SetCode(EFFECT_CANNOT_BE_SYNCHRO_MATERIAL)",
                    "\te3:SetProperty(EFFECT_FLAG_UNCOPYABLE)",
                    "\te3:SetValue(1)",
                    "\te3:SetReset(RESET_EVENT|RESETS_STANDARD)",
                    "\ttc:RegisterEffect(e3,true)",
                ]
            )
        out.extend(["end", "Duel.SpecialSummonComplete()"])
        return out

    if bid == "builtin:act_return_self_to_deck_top":
        return [
            "local c=e:GetHandler()",
            "if c:IsRelateToEffect(e) then",
            "\tDuel.SendtoDeck(c,nil,SEQ_DECKTOP,REASON_EFFECT)",
            "end",
        ]

    if bid == "builtin:act_register_end_phase_revive_self":
        pos = params.get("position", "POS_FACEUP")
        return [
            "local c=e:GetHandler()",
            "local e_rev=Effect.CreateEffect(c)",
            "e_rev:SetDescription(aux.Stringid(id,1))",
            "e_rev:SetCategory(CATEGORY_SPECIAL_SUMMON)",
            "e_rev:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)",
            "e_rev:SetCode(EVENT_PHASE+PHASE_END)",
            "e_rev:SetRange(LOCATION_GRAVE)",
            "e_rev:SetCountLimit(1)",
            f"e_rev:SetTarget(function(ef,p,eg,ep,ev,re,r,rp,chk) local sc=ef:GetHandler() if chk==0 then return Duel.GetLocationCount(p,LOCATION_MZONE)>0 and sc:IsCanBeSpecialSummoned(ef,0,p,false,false,{pos}) end Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,sc,1,0,0) end)",
            f"e_rev:SetOperation(function(ef,p) local sc=ef:GetHandler() if sc:IsRelateToEffect(ef) then Duel.SpecialSummon(sc,0,p,p,false,false,{pos}) end end)",
            "e_rev:SetReset(RESET_EVENT|RESETS_STANDARD|RESET_PHASE|PHASE_END)",
            "c:RegisterEffect(e_rev)",
        ]

    if bid == "builtin:act_coin_toss":
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        return [f"local res=Duel.TossCoin({player},{cnt})"]

    if bid == "builtin:act_dice_roll":
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        return [f"local res=Duel.TossDice({player},{cnt})"]

    if bid == "builtin:act_declare_card_name":
        player = params.get("player", "tp")
        return [
            f"Duel.Hint(HINT_SELECTMSG,{player},HINTMSG_CODE)",
            f"local ac=Duel.AnnounceCard({player})",
        ]

    if bid == "builtin:psct_conjunction":
        kind = str(params.get("kind") or step.get("conjunction") or "and_if_you_do").strip()
        branches = step.get("branches") if isinstance(step.get("branches"), dict) else {}
        first_steps = step.get("first_steps")
        if first_steps is None:
            first_steps = branches.get("first_steps") or branches.get("first") or []
        next_steps = step.get("next_steps")
        if next_steps is None:
            next_steps = branches.get("next_steps") or branches.get("next") or []

        first_lines: list[str] = []
        for s_i, sub in enumerate(first_steps):
            first_lines.extend(
                _emit_step_lines(
                    sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                    filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                    has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                    is_last=(s_i == len(first_steps) - 1),
                )
            )
        next_lines: list[str] = []
        for s_i, sub in enumerate(next_steps):
            next_lines.extend(
                _emit_step_lines(
                    sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                    filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                    has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                    is_last=(s_i == len(next_steps) - 1),
                )
            )

        lines = [f"-- PSCT conjunction: {kind}"]
        if kind in ("and_if_you_do", "then") and next_lines:
            conj_counter[0] += 1
            ok_var = f"_ok_{conj_counter[0]}"
            tracked_first, instrumented = _instrument_conjunction_first_lines(first_lines, ok_var)
            if instrumented:
                lines.append(f"local {ok_var}=false")
                lines.extend(tracked_first)
            else:
                lines.extend(first_lines)
                lines.append(f"local {ok_var}=true")
            lines.append(f"if {ok_var} then")
            if kind == "then":
                lines.append("\tDuel.BreakEffect()")
            lines.extend(_indent(next_lines))
            lines.append("end")
        else:
            lines.extend(first_lines)
            if kind == "also_after_that" and next_lines:
                lines.append("Duel.BreakEffect()")
            lines.extend(next_lines)
        return lines

    if bid == "builtin:branch_if":
        def _branch_cond(bstep: dict[str, Any], bparams: dict[str, Any], p_comments: list[str]) -> str:
            cs = bstep.get("condition_socket")
            if isinstance(cs, dict):
                return _render_condition_expr(
                    cs, registry, derived_map, value_exprs, port_exprs, filter_emitter, p_comments
                )
            if any(k[0] == bstep.get("node_id") and k[1] == "condition_socket" for k in port_exprs):
                return port_exprs[(bstep["node_id"], "condition_socket")]
            return str(bparams.get("condition", "true"))

        lines: list[str] = []
        cur_step: dict[str, Any] | None = step
        cur_params = params
        first_kw = "if"
        while cur_step is not None:
            pre_comments: list[str] = []
            cond_expr = _branch_cond(cur_step, cur_params, pre_comments)
            if pre_comments and first_kw == "elseif":
                # Fallback to nested else -> if when pre_comments exist
                lines.append("else")
                nested_lines = _emit_step_lines(
                    cur_step, eff_id, registry, derived_map, value_exprs, port_exprs,
                    filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                    has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                    is_last=True,
                )
                lines.extend(_indent(nested_lines))
                break
            lines.extend(pre_comments)
            lines.append(f"{first_kw} {cond_expr} then")
            then_steps = cur_step.get("then_steps")
            if then_steps is None and isinstance(cur_step.get("branches"), dict):
                then_steps = cur_step["branches"].get("then", [])
            for s_i, sub in enumerate(then_steps or []):
                lines.extend(
                    _indent(
                        _emit_step_lines(
                            sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                            filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                            has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                            is_last=(s_i == len(then_steps or []) - 1),
                        )
                    )
                )
            else_steps = cur_step.get("else_steps")
            if else_steps is None and isinstance(cur_step.get("branches"), dict):
                else_steps = cur_step["branches"].get("else", [])
            if (
                else_steps
                and len(else_steps) == 1
                and _norm_bid(else_steps[0].get("block_id", "")) == "builtin:branch_if"
            ):
                cur_step = else_steps[0]
                cblk = _resolve_block(cur_step["block_id"], registry, derived_map)
                cur_params = _step_params(cur_step, cblk, port_exprs)
                first_kw = "elseif"
                continue
            if else_steps:
                lines.append("else")
                for s_i, sub in enumerate(else_steps):
                    lines.extend(
                        _indent(
                            _emit_step_lines(
                                sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                                filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                                has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                                is_last=(s_i == len(else_steps) - 1),
                            )
                        )
                    )
            break
        lines.append("end")
        return lines

    if bid == "builtin:player_choice":
        option_specs: list[tuple[int, list[dict[str, Any]]]] = []
        if isinstance(step.get("options"), list) and step["options"]:
            for opt in step["options"]:
                pidx = opt.get("prompt_idx")
                if not isinstance(pidx, int):
                    pidx = desc_counter[0]
                    desc_counter[0] += 1
                option_specs.append((pidx, list(opt.get("steps", []))))
        elif isinstance(step.get("branches"), dict) and step["branches"]:
            for _bname, bsteps in step["branches"].items():
                pidx = desc_counter[0]
                desc_counter[0] += 1
                option_specs.append((pidx, list(bsteps)))

        if not option_specs:
            return []
        if len(option_specs) == 1:
            out: list[str] = []
            subs = option_specs[0][1]
            for s_i, sub in enumerate(subs):
                out.extend(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                        filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                        has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                        is_last=(s_i == len(subs) - 1),
                    )
                )
            return out

        prompt_args = ",".join(f"aux.Stringid(id,{pidx})" for pidx, _ in option_specs)
        lines = [f"local op=Duel.SelectOption(tp,{prompt_args})"]
        for idx, (_pidx, sub_steps) in enumerate(option_specs):
            kw = "if" if idx == 0 else "elseif"
            lines.append(f"{kw} op=={idx} then")
            for s_i, sub in enumerate(sub_steps):
                lines.extend(
                    _indent(
                        _emit_step_lines(
                            sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                            filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                            has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                            is_last=(s_i == len(sub_steps) - 1),
                        )
                    )
                )
        lines.append("end")
        return lines

    if bid == "builtin:for_each_matching":
        ls = params.get("location_self", "LOCATION_MZONE")
        lo = params.get("location_opp", "0")
        flt, takes_tp = filter_emitter.resolve_filter_ref(params, default="Card.IsFaceup")
        extra = ",tp" if takes_tp else ""
        body_steps = step.get("steps") or (
            step.get("branches", {}).get("body", []) if isinstance(step.get("branches"), dict) else []
        )
        lines = [
            f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})",
            "for tc in aux.Next(g) do",
        ]
        for s_i, sub in enumerate(body_steps):
            lines.extend(
                _indent(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                        filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                        has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                        is_last=(s_i == len(body_steps) - 1),
                    )
                )
            )
        lines.append("end")
        return lines

    if bid == "builtin:loop_for_each_card":
        var_name = str(params.get("var_name", "tc") or "tc").strip()
        iter_expr = str(params.get("iter_expr", "aux.Next(g)") or "aux.Next(g)").strip()
        body_steps = step.get("steps") or (
            (step["branches"].get("steps") or step["branches"].get("body") or [])
            if isinstance(step.get("branches"), dict)
            else []
        )
        lines = [f"for {var_name} in {iter_expr} do"]
        for s_i, sub in enumerate(body_steps):
            lines.extend(
                _indent(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                        filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                        has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                        is_last=(s_i == len(body_steps) - 1),
                    )
                )
            )
        lines.append("end")
        return lines

    if bid == "builtin:loop_numeric":
        var_name = str(params.get("var_name", "i") or "i").strip()
        start_expr = _lua_val(params.get("start_expr", "1"), "1")
        end_expr = _lua_val(params.get("end_expr", "1"), "1")
        step_expr = str(params.get("step_expr", "1") or "1").strip()
        step_part = f",{step_expr}" if step_expr not in ("", "1") else ""
        body_steps = step.get("steps") or (
            (step["branches"].get("steps") or step["branches"].get("body") or [])
            if isinstance(step.get("branches"), dict)
            else []
        )
        lines = [f"for {var_name}={start_expr},{end_expr}{step_part} do"]
        for s_i, sub in enumerate(body_steps):
            lines.extend(
                _indent(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs,
                        filter_emitter, helper_funcs, counter, desc_counter, conj_counter,
                        has_targets, all_matching_info, var_counter, default_owner, helper_sig_args,
                        is_last=(s_i == len(body_steps) - 1),
                    )
                )
            )
        lines.append("end")
        return lines

    # --- Universal Dynamic Sub-Effect Builders ---
    if bid == "builtin:act_apply_card_modifier":
        v = _next_sub_var(var_counter, "e_mod", params.get("var_name", ""))
        owner = _lua_val(params.get("owner"), default_owner)
        create_expr = str(params.get("create_expr", "") or "").strip()
        head = f"local {v}={create_expr}" if create_expr else f"local {v}=Effect.CreateEffect({owner})"
        out_l = [head] + _emit_subeffect_setters(v, params, is_clone=bool(create_expr))
        tgt = _lua_val(params.get("target"), "tc")
        if bool(params.get("forced", False)):
            out_l.append(f"{tgt}:RegisterEffect({v},true)")
        else:
            out_l.append(f"{tgt}:RegisterEffect({v})")
        return out_l

    if bid == "builtin:act_apply_field_modifier":
        v = _next_sub_var(var_counter, "e_fld", params.get("var_name", ""))
        owner = _lua_val(params.get("owner"), default_owner)
        create_expr = str(params.get("create_expr", "") or "").strip()
        head = f"local {v}={create_expr}" if create_expr else f"local {v}=Effect.CreateEffect({owner})"
        out_l = [head] + _emit_subeffect_setters(v, params, is_clone=bool(create_expr))
        if params.get("register_mode") == "card":
            tgt = _lua_val(params.get("register_target"), "c")
            if bool(params.get("forced", False)):
                out_l.append(f"{tgt}:RegisterEffect({v},true)")
            else:
                out_l.append(f"{tgt}:RegisterEffect({v})")
        else:
            pl = _lua_val(params.get("player"), "tp")
            out_l.append(f"Duel.RegisterEffect({v},{pl})")
        return out_l

    if bid == "builtin:act_clone_effect_modifier":
        v = _next_sub_var(var_counter, "e_cl", params.get("var_name", ""))
        src_v = _lua_val(params.get("source_var"), "e1")
        out_l = [f"local {v}={src_v}:Clone()"] + _emit_subeffect_setters(v, params, is_clone=True)
        rmode = str(params.get("register_mode", "card") or "card").strip()
        tgt = _lua_val(params.get("target"), "tc")
        if rmode == "duel":
            out_l.append(f"Duel.RegisterEffect({v},{tgt})")
        elif rmode == "card_forced":
            out_l.append(f"{tgt}:RegisterEffect({v},true)")
        else:
            out_l.append(f"{tgt}:RegisterEffect({v})")
        return out_l

    # --- Universal Game Actions ---
    if bid == "builtin:act_select_cards":
        mode = str(params.get("mode", "select") or "select").strip()
        var_name = str(params.get("var_name", "g") or "").strip()
        is_local = bool(params.get("is_local", True))
        assign = (f"local {var_name}=" if is_local else f"{var_name}=") if var_name else ""
        player = _lua_val(params.get("player"), "tp")
        raw_lp = params.get("loc_player")
        loc_player = _lua_val(raw_lp, player) if str(raw_lp or "").strip() not in ("", "nil", "None") else player
        ls = _lua_val(params.get("loc_self"), "LOCATION_DECK")
        lo = _lua_val(params.get("loc_opp"), "0")
        mn = _lua_val(params.get("min_count"), "1")
        mx = _lua_val(params.get("max_count"), "1")
        ex = _lua_val(params.get("exclude"), "nil")
        if mode == "first_target":
            return [f"{assign}Duel.GetFirstTarget()"]
        if mode == "target_cards":
            return [f"{assign}Duel.GetTargetCards(e)"]
        if mode == "field_group":
            return [f"{assign}Duel.GetFieldGroup({player},{ls},{lo})"]
        if mode == "overlay_group":
            return [f"{assign}Duel.GetOverlayGroup({player},{ls},{lo})"]
        if mode == "label_object":
            return [f"{assign}e:GetLabelObject()"]
        flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
        if "extra_args" in raw_params:
            ea = _comma_prefix(str(params.get("extra_args", "") or ""))
        else:
            ea = filter_emitter.extra_args(flt, helper_sig_args)
        if mode == "matching_group":
            return [f"{assign}Duel.GetMatchingGroup({flt},{player},{ls},{lo},{ex}{ea})"]
        out_l: list[str] = []
        hint_msg = str(params.get("hint_msg", "") or "").strip()
        if hint_msg not in ("", "0", "nil", "None"):
            out_l.append(f"Duel.Hint(HINT_SELECTMSG,{player},{hint_msg})")
        out_l.append(
            f"{assign}Duel.SelectMatchingCard({player},{flt},{loc_player},{ls},{lo},{mn},{mx},{ex}{ea})"
        )
        return out_l

    if bid == "builtin:act_special_summon_card":
        tgt = _lua_val(params.get("target"), "tc")
        st = _lua_val(params.get("sum_type"), "0")
        sp = _lua_val(params.get("sum_player"), "tp")
        tp_arg = _lua_val(params.get("target_player"), "tp")
        ic = _lua_bool(params.get("ignore_cond", False))
        il = _lua_bool(params.get("ignore_limit", False))
        pos = _lua_val(params.get("position"), "POS_FACEUP")
        zone = str(params.get("zone", "0xff") or "0xff").strip()
        zone_part = f",{zone}" if zone not in ("", "0xff") else ""
        if bool(params.get("step_only", False)):
            out_l = [f"Duel.SpecialSummonStep({tgt},{st},{sp},{tp_arg},{ic},{il},{pos}{zone_part})"]
            if bool(params.get("complete", True)):
                out_l.append("Duel.SpecialSummonComplete()")
            return out_l
        return [f"Duel.SpecialSummon({tgt},{st},{sp},{tp_arg},{ic},{il},{pos}{zone_part})"]

    if bid == "builtin:act_move_cards":
        act = str(params.get("action", "to_grave") or "to_grave").strip()
        tgt = _lua_val(params.get("target"), "g")
        pl = _lua_val(params.get("player"), "nil")
        pos_seq = _lua_val(params.get("position_or_seq"), "POS_FACEUP")
        rsn = _lua_val(params.get("reason"), "REASON_EFFECT")
        confirm = bool(params.get("confirm_to_opponent", False))
        confirm_pl = _lua_val(params.get("confirm_player"), "1-tp")
        if act == "to_hand":
            if confirm:
                return [
                    f"if Duel.SendtoHand({tgt},{pl},{rsn})>0 then",
                    f"\tDuel.ConfirmCards({confirm_pl},{tgt})",
                    "end",
                ]
            return [f"Duel.SendtoHand({tgt},{pl},{rsn})"]
        if act == "to_deck":
            return [f"Duel.SendtoDeck({tgt},{pl},{pos_seq},{rsn})"]
        if act == "banish":
            return [f"Duel.Remove({tgt},{pos_seq},{rsn})"]
        if act == "destroy":
            return [f"Duel.Destroy({tgt},{rsn})"]
        if act == "release":
            return [f"Duel.Release({tgt},{rsn})"]
        return [f"Duel.SendtoGrave({tgt},{rsn})"]

    if bid == "builtin:act_change_position":
        tgt = _lua_val(params.get("target"), "g")
        p_atk = _lua_val(params.get("pos_atk"), "POS_FACEUP_DEFENSE")
        if bool(params.get("short_args", False)):
            return [f"Duel.ChangePosition({tgt},{p_atk})"]
        p_fdatk = _lua_val(params.get("pos_facedown_atk"), "POS_FACEDOWN_DEFENSE")
        p_def = _lua_val(params.get("pos_def"), "POS_FACEUP_ATTACK")
        p_fddef = _lua_val(params.get("pos_facedown_def"), "POS_FACEDOWN_ATTACK")
        no_flip = _lua_bool(params.get("no_flip", False))
        return [f"Duel.ChangePosition({tgt},{p_atk},{p_fdatk},{p_def},{p_fddef},{no_flip})"]

    if bid == "builtin:act_equip_card":
        pl = _lua_val(params.get("player"), "tp")
        eqc = _lua_val(params.get("equip_card"), "e:GetHandler()")
        tgt = _lua_val(params.get("target_monster"), "tc")
        up = _lua_bool(params.get("up", True))
        step_f = _lua_bool(params.get("step", False))
        return [f"Duel.Equip({pl},{eqc},{tgt},{up},{step_f})"]

    if bid == "builtin:act_xyz_overlay":
        mode = str(params.get("mode", "attach") or "attach").strip()
        tgt = _lua_val(params.get("target"), "e:GetHandler()")
        mats = _lua_val(params.get("materials_or_player"), "g")
        if mode == "detach":
            mn = _lua_val(params.get("min_count"), "1")
            mx = _lua_val(params.get("max_count"), "1")
            rsn = _lua_val(params.get("reason"), "REASON_EFFECT")
            return [f"{tgt}:RemoveOverlayCard({mats},{mn},{mx},{rsn})"]
        extra_arg = str(params.get("extra_args", "") or "").strip()
        ea = _comma_prefix(extra_arg)
        return [f"Duel.Overlay({tgt},{mats}{ea})"]

    if bid == "builtin:act_place_or_set_card":
        mode = str(params.get("mode", "move_to_field") or "move_to_field").strip()
        pl = _lua_val(params.get("player"), "tp")
        tgt = _lua_val(params.get("target"), "tc")
        dpl = _lua_val(params.get("dest_player"), "tp")
        loc = _lua_val(params.get("location"), "LOCATION_SZONE")
        pos = _lua_val(params.get("position"), "POS_FACEUP")
        en_seq = _lua_val(params.get("enabled_or_seq"), "true")
        if mode == "sset":
            return [f"Duel.SSet({pl},{tgt},{dpl})"]
        if mode == "move_sequence":
            return [f"Duel.MoveSequence({tgt},{en_seq})"]
        extra_arg = _comma_prefix(str(params.get("extra_args", "") or ""))
        return [f"Duel.MoveToField({tgt},{pl},{dpl},{loc},{pos},{en_seq}{extra_arg})"]

    if bid == "builtin:act_control_op":
        mode = str(params.get("mode", "take") or "take").strip()
        tgt = _lua_val(params.get("target"), "tc")
        tgt2 = _lua_val(params.get("target2"), "tc2")
        ph = _lua_val(params.get("phase"), "PHASE_END")
        rc = _lua_val(params.get("reset_count"), "1")
        zone = _lua_val(params.get("zone"), "0xff")
        pl = _lua_val(params.get("player"), "tp")
        if mode == "swap":
            return [f"Duel.SwapControl({tgt},{tgt2},{ph},{rc})"]
        return [f"Duel.GetControl({tgt},{pl},{ph},{rc},{zone})"]

    if bid == "builtin:act_discard_or_mill":
        mode = str(params.get("mode", "discard_hand") or "discard_hand").strip()
        pl = _lua_val(params.get("player"), "tp")
        mn = _lua_val(params.get("min_count"), "1")
        mx = _lua_val(params.get("max_count"), "1")
        rsn = _lua_val(params.get("reason"), "REASON_EFFECT|REASON_DISCARD")
        if mode == "mill":
            return [f"Duel.DiscardDeck({pl},{mn},{rsn})"]
        ex = _lua_val(params.get("exclude"), "nil")
        flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
        if "extra_args" in raw_params:
            ea = _comma_prefix(str(params.get("extra_args", "") or ""))
        else:
            ea = filter_emitter.extra_args(flt, helper_sig_args)
        return [f"Duel.DiscardHand({pl},{flt},{mn},{mx},{rsn},{ex}{ea})"]

    if bid == "builtin:act_lp_op":
        mode = str(params.get("mode", "damage") or "damage").strip()
        pl = _lua_val(params.get("player"), "1-tp")
        amt = _lua_val(params.get("amount"), "500")
        rsn = _lua_val(params.get("reason"), "REASON_EFFECT")
        st_f = _lua_bool(params.get("step", False))
        if mode == "recover":
            return [f"Duel.Recover({pl},{amt},{rsn},{st_f})"]
        if mode == "set_lp":
            return [f"Duel.SetLP({pl},{amt})"]
        if mode == "pay_lp":
            return [f"Duel.PayLPCost({pl},{amt})"]
        return [f"Duel.Damage({pl},{amt},{rsn},{st_f})"]

    if bid == "builtin:act_counter_op":
        mode = str(params.get("mode", "add") or "add").strip()
        tgt = _lua_val(params.get("target"), "e:GetHandler()")
        ct = _lua_val(params.get("counter_type"), "0x1e00")
        cnt = _lua_val(params.get("count"), "1")
        rsn = _lua_val(params.get("reason"), "REASON_EFFECT")
        pl = _lua_val(params.get("player"), "tp")
        if mode == "remove":
            return [f"{tgt}:RemoveCounter({pl},{ct},{cnt},{rsn})"]
        return [f"{tgt}:AddCounter({ct},{cnt})"]

    if bid == "builtin:act_flag_effect":
        scope = str(params.get("scope", "card") or "card").strip()
        mode = str(params.get("mode", "register") or "register").strip()
        tp_or_c = _lua_val(params.get("target_or_player"), "e:GetHandler()")
        code = _lua_val(params.get("code"), "id")
        if mode == "reset":
            return [f"Duel.ResetFlagEffect({tp_or_c},{code})" if scope == "duel" else f"{tp_or_c}:ResetFlagEffect({code})"]
        rst = _lua_val(params.get("reset"), "RESET_EVENT|RESETS_STANDARD")
        prop = _lua_val(params.get("property"), "0")
        rcnt = _lua_val(params.get("reset_count"), "1")
        lbl = _lua_val(params.get("label"), "0")
        lbl_part = f",{lbl}" if lbl not in ("", "0") or "label" in raw_params else ""
        if scope == "duel":
            return [f"Duel.RegisterFlagEffect({tp_or_c},{code},{rst},{prop},{rcnt}{lbl_part})"]
        return [f"{tp_or_c}:RegisterFlagEffect({code},{rst},{prop},{rcnt}{lbl_part})"]

    if bid == "builtin:act_deck_manip":
        mode = str(params.get("mode", "confirm_decktop") or "confirm_decktop").strip()
        pl = _lua_val(params.get("player"), "tp")
        tgt_cnt = _lua_val(params.get("target_or_count"), "1")
        if mode == "sort_decktop":
            tpl = _lua_val(params.get("target_player"), pl)
            return [f"Duel.SortDecktop({pl},{tpl},{tgt_cnt})"]
        if mode == "shuffle_deck":
            return [f"Duel.ShuffleDeck({pl})"]
        if mode == "shuffle_hand":
            return [f"Duel.ShuffleHand({pl})"]
        if mode == "shuffle_extra":
            return [f"Duel.ShuffleExtra({pl})"]
        if mode == "confirm_cards":
            return [f"Duel.ConfirmCards({pl},{tgt_cnt})"]
        return [f"Duel.ConfirmDecktop({pl},{tgt_cnt})"]

    if bid == "builtin:act_random_chance":
        mode = str(params.get("mode", "toss_coin") or "toss_coin").strip()
        pl = _lua_val(params.get("player"), "tp")
        args_expr = str(params.get("args_expr", "") or "").strip()
        var_name = str(params.get("var_name", "res") or "").strip()
        is_local = bool(params.get("is_local", True))
        assign = (f"local {var_name}=" if is_local else f"{var_name}=") if var_name else ""
        fn_map = {
            "toss_dice": "Duel.TossDice",
            "announce_number": "Duel.AnnounceNumber",
            "announce_race": "Duel.AnnounceRace",
            "announce_attribute": "Duel.AnnounceAttribute",
            "announce_card": "Duel.AnnounceCard",
            "announce_level": "Duel.AnnounceLevel",
        }
        fn = fn_map.get(mode, "Duel.TossCoin")
        args_part = f",{args_expr}" if args_expr else ""
        return [f"{assign}{fn}({pl}{args_part})"]

    if bid == "builtin:act_create_token":
        var_name = str(params.get("var_name", "token") or "token").strip()
        is_local = bool(params.get("is_local", True))
        assign = f"local {var_name}=" if is_local else f"{var_name}="
        pl = _lua_val(params.get("player"), "tp")
        tcode = _lua_val(params.get("token_code"), "990000001")
        return [f"{assign}Duel.CreateToken({pl},{tcode})"]

    if bid == "builtin:act_negate_op":
        mode = str(params.get("mode", "activation") or "activation").strip()
        tgt = _lua_val(params.get("target_expr"), "ev")
        rst = _lua_val(params.get("reset"), "RESET_TURN_SET")
        if mode == "attack":
            return ["Duel.NegateAttack()"]
        if mode == "effect":
            return [f"Duel.NegateEffect({tgt})"]
        if mode == "related_chain":
            return [f"Duel.NegateRelatedChain({tgt},{rst})"]
        if mode == "summon":
            return [f"Duel.NegateSummon({tgt})"]
        return [f"Duel.NegateActivation({tgt})"]

    if bid == "builtin:act_break_effect":
        return ["Duel.BreakEffect()"]

    if bid == "builtin:act_ui_hint":
        htype = _lua_val(params.get("hint_type"), "HINT_SELECTMSG")
        pl = _lua_val(params.get("player"), "tp")
        msg = _lua_val(params.get("message_expr"), "HINTMSG_TARGET")
        if htype == "client_hint":
            card_ref = _lua_val(params.get("card"), default_owner)
            p_arg = _lua_val(params.get("player_arg"), "nil")
            s_flag = _lua_val(params.get("self_flag"), "1")
            o_flag = _lua_val(params.get("opp_flag"), "0")
            rst = _lua_val(params.get("reset"), "nil")
            return [f"aux.RegisterClientHint({card_ref},{p_arg},{pl},{s_flag},{o_flag},{msg},{rst})"]
        return [f"Duel.Hint({htype},{pl},{msg})"]

    if bid == "builtin:act_set_effect_label":
        mode = str(params.get("mode", "set_label") or "set_label").strip()
        tgt = _lua_val(params.get("target"), "e")
        val_expr = _lua_val(params.get("value_expr"), "0")
        m_map = {
            "set_label_object": "SetLabelObject",
            "set_card_target": "SetCardTarget",
            "cancel_card_target": "CancelCardTarget",
        }
        method = m_map.get(mode, "SetLabel")
        return [f"{tgt}:{method}({val_expr})"]

    if bid == "builtin:act_guard_return":
        cond_expr = str(params.get("condition_expr", "false") or "false").strip()
        ret_expr = str(params.get("return_expr", "") or "").strip()
        neg = bool(params.get("negated", False))
        ret_part = f" {ret_expr}" if ret_expr else ""
        if cond_expr == "true" and not neg:
            if is_last:
                return [f"return{ret_part}"]
            return [f"do return{ret_part} end"]
        if neg:
            return [f"if not ({cond_expr}) then return{ret_part} end"]
        return [f"if {cond_expr} then return{ret_part} end"]

    if bid == "builtin:act_bind_value":
        var_name = str(params.get("var_name", "val") or "val").strip()
        val_expr = str(params.get("value_expr", "") or "").strip()
        is_local = bool(params.get("is_local", True))
        if not val_expr and is_local:
            return [f"local {var_name}"]
        prefix = "local " if is_local else ""
        return [f"{prefix}{var_name}={val_expr or '0'}"]

    if bid == "builtin:act_group_op":
        op = str(params.get("op", "AddCard") or "AddCard").strip()
        tgt = _lua_val(params.get("target"), "g")
        arg_expr = str(params.get("arg_expr", "") or "").strip()
        if op in ("GetFirst", "GetNext", "DeleteGroup", "KeepAlive", "Clear") or not arg_expr:
            return [f"{tgt}:{op}()"]
        return [f"{tgt}:{op}({arg_expr})"]

    if bid == "builtin:target_operation_info":
        poss = bool(params.get("possible", False))
        cidx = _lua_val(params.get("chain_index"), "0")
        cat = _lua_val(params.get("category"), "CATEGORY_DESTROY")
        tgs = _lua_val(params.get("targets_expr"), "g")
        cnt = _lua_val(params.get("count_expr"), "#g")
        pl = _lua_val(params.get("player_expr"), "0")
        loc = _lua_val(params.get("location_expr"), "0")
        fn_oi = "Duel.SetPossibleOperationInfo" if poss else "Duel.SetOperationInfo"
        return [f"{fn_oi}({cidx},{cat},{tgs},{cnt},{pl},{loc})"]

    if bid == "builtin:target_player_param":
        mode = str(params.get("mode", "target_player") or "target_player").strip()
        val_e = _lua_val(params.get("value_expr"), "tp")
        return [f"Duel.SetTargetParam({val_e})" if mode == "target_param" else f"Duel.SetTargetPlayer({val_e})"]

    if bid == "builtin:target_chain_limit":
        lim_e = _lua_val(params.get("limit_expr"), "aux.FALSE")
        till = bool(params.get("till_chain_end", False))
        return [f"Duel.SetChainLimitTillChainEnd({lim_e})" if till else f"Duel.SetChainLimit({lim_e})"]

    if bid == "builtin:target_check_requirement":
        chkc_e = str(params.get("chkc_expr", "") or "").strip()
        chk0_e = str(params.get("check_expr", "") or "").strip()
        out_r: list[str] = []
        if chkc_e not in ("", "nil", "None"):
            out_r.append(f"if chkc then return {chkc_e} end")
        if chk0_e not in ("", "nil", "None"):
            out_r.append(f"if chk==0 then return {chk0_e} end")
        return out_r

    if bid == "builtin:target_select_cards":
        chkc_e = str(params.get("chkc_expr", "") or "").strip()
        chk0_e = str(params.get("chk0_expr", "") or "").strip()
        pl = _lua_val(params.get("player"), "tp")
        raw_lp = params.get("loc_player")
        loc_pl = _lua_val(raw_lp, pl) if str(raw_lp or "").strip() not in ("", "nil", "None") else pl
        ls = _lua_val(params.get("loc_self"), "0")
        lo = _lua_val(params.get("loc_opp"), "LOCATION_ONFIELD")
        mn = _lua_val(params.get("min_count"), "1")
        mx = _lua_val(params.get("max_count"), "1")
        ex = _lua_val(params.get("exclude"), "nil")
        hmsg = str(params.get("hint_msg", "") or "").strip()
        vname = str(params.get("var_name", "g") or "").strip()
        is_loc = bool(params.get("is_local", True))
        assign = (f"local {vname}=" if is_loc else f"{vname}=") if vname else ""
        flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
        ea = _comma_prefix(str(params.get("extra_args", "") or "")) if "extra_args" in raw_params else filter_emitter.extra_args(flt, helper_sig_args)
        out_ts: list[str] = []
        if chkc_e not in ("", "nil", "None"):
            out_ts.append(f"if chkc then return {chkc_e} end")
        if chk0_e not in ("", "nil", "None"):
            if "IsExistingTarget" in chk0_e:
                out_ts.append(f"if chk==0 then return {chk0_e} end")
            elif chk0_e == "true":
                out_ts.append(f"if chk==0 then return Duel.IsExistingTarget({flt},{loc_pl},{ls},{lo},{mn},{ex}{ea}) end")
            else:
                out_ts.append(f"if chk==0 then return {chk0_e} and Duel.IsExistingTarget({flt},{loc_pl},{ls},{lo},{mn},{ex}{ea}) end")
        if hmsg not in ("", "0", "nil", "None"):
            out_ts.append(f"Duel.Hint(HINT_SELECTMSG,{pl},{hmsg})")
        out_ts.append(f"{assign}Duel.SelectTarget({pl},{flt},{loc_pl},{ls},{lo},{mn},{mx},{ex}{ea})")
        return out_ts

    if bid == "builtin:proc_revive_limit":
        return ["c:EnableReviveLimit()"]

    if bid == "builtin:proc_card_property":
        method = str(params.get("method", "AddMustBeRitualSummoned") or "AddMustBeRitualSummoned").strip()
        args_expr = str(params.get("args_expr", "") or "").strip()
        return [f"c:{method}({args_expr})"]

    if bid == "builtin:proc_helper_call":
        hcall = str(params.get("helper_call", "aux.AddEquipProcedure") or "aux.AddEquipProcedure").strip()
        if bool(params.get("is_ref", False)):
            return [hcall]
        args_expr = str(params.get("args_expr", "") or "").strip()
        if args_expr.startswith("{") and args_expr.endswith("}") and bool(params.get("brace_call", False)):
            return [f"{hcall}{args_expr}"]
        return [f"{hcall}({args_expr})"]

    if blk and blk.lua_template:
        return _format_lua_template(blk.lua_template, params).splitlines()

    return []


def _step_target_info(
    step: dict[str, Any],
    eff_id: str,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    port_exprs: dict[tuple[str, str], str],
    filter_emitter: _FilterEmitter,
    filter_hint: str,
    has_targets: bool,
) -> tuple[list[str], list[str]]:
    """Return (chk0_checks, op_info_lines) for an unconditional step."""
    bid = _norm_bid(step["block_id"])
    blk = _resolve_block(step["block_id"], registry, derived_map)
    params = _step_params(step, blk, port_exprs)
    checks: list[str] = []
    infos: list[str] = []

    if bid == "builtin:act_search_deck_to_hand":
        loc = params.get("location", "LOCATION_DECK")
        cnt = params.get("count", 1)
        fn_name = str(params.get("filter_fn") or filter_hint or f"s.{eff_id}_thfilter")
        checks.append(f"Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,{cnt},nil)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,{cnt},tp,{loc})")
    elif bid == "builtin:act_special_summon":
        loc = params.get("location", "LOCATION_HAND|LOCATION_GRAVE")
        cnt = params.get("count", 1)
        if not has_targets:
            fn_name = f"s.{eff_id}_spfilter"
            checks.append(
                f"Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,{cnt},nil,e,tp)"
            )
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,{cnt},tp,{loc})")
    elif bid == "builtin:act_special_summon_negated":
        loc = params.get("location", "LOCATION_GRAVE")
        if not has_targets:
            fn_name = f"s.{eff_id}_spfilter"
            checks.append(
                f"Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,1,nil,e,tp)"
            )
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,1,tp,{loc})")
    elif bid == "builtin:act_draw_cards":
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        checks.append(f"Duel.IsPlayerCanDraw({player},{cnt})")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DRAW,nil,0,{player},{cnt})")
    elif bid == "builtin:act_damage_opponent":
        player = params.get("player", "1-tp")
        amount = params.get("amount", 500)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DAMAGE,nil,0,{player},{amount})")
    elif bid == "builtin:act_gain_lp":
        player = params.get("player", "tp")
        amount = params.get("amount", 1000)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_RECOVER,nil,0,{player},{amount})")
    elif bid == "builtin:act_destroy_targets":
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            infos.append("Duel.SetOperationInfo(0,CATEGORY_DESTROY,e:GetHandler(),1,0,0)")
        elif not has_targets:
            ls = params.get("location_self", "0")
            lo = params.get("location_opp", "LOCATION_ONFIELD")
            cnt = params.get("count", 1)
            flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
            extra = filter_emitter.extra_args(flt)
            min_chk = 1 if cnt == 0 else cnt
            checks.append(f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},{min_chk},nil{extra})")
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DESTROY,nil,{min_chk},0,0)")
    elif bid == "builtin:act_banish_targets":
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            infos.append("Duel.SetOperationInfo(0,CATEGORY_REMOVE,e:GetHandler(),1,0,0)")
        elif not has_targets:
            ls = params.get("location_self", "0")
            lo = params.get("location_opp", "LOCATION_ONFIELD|LOCATION_GRAVE")
            cnt = params.get("count", 1)
            flt, _ = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToRemove")
            extra = filter_emitter.extra_args(flt)
            checks.append(f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},{cnt},nil{extra})")
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_REMOVE,nil,{cnt},0,0)")
    elif bid == "builtin:act_send_to_gy":
        if params.get("target") == "e:GetHandler()" or params.get("target_ref") == "this card":
            infos.append("Duel.SetOperationInfo(0,CATEGORY_TOGRAVE,e:GetHandler(),1,0,0)")
        elif not has_targets:
            ls = params.get("location_self", "LOCATION_DECK")
            lo = params.get("location_opp", "0")
            cnt = params.get("count", 1)
            flt, _ = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToGrave")
            extra = filter_emitter.extra_args(flt)
            checks.append(f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},{cnt},nil{extra})")
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOGRAVE,nil,{cnt},tp,{ls})")
    elif bid == "builtin:act_excavate_top_n":
        player = params.get("player", "tp")
        cnt = params.get("count", 3)
        checks.append(f"Duel.GetFieldGroupCount({player},LOCATION_DECK,0)>={cnt}")
    elif bid == "builtin:act_mill_cards":
        player = params.get("player", "tp")
        cnt = params.get("count", 3)
        checks.append(f"Duel.IsPlayerCanDiscardDeck({player},{cnt})")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DECKDES,nil,0,{player},{cnt})")
    elif bid == "builtin:act_return_to_hand":
        if not has_targets:
            ls = params.get("location_self", "0")
            lo = params.get("location_opp", "LOCATION_ONFIELD")
            cnt = params.get("count", 1)
            flt, takes_tp = filter_emitter.resolve_filter_ref(params, default="Card.IsAbleToHand")
            extra = ",tp" if takes_tp else ""
            checks.append(f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},{cnt},nil{extra})")
            infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,{cnt},0,0)")
    elif bid == "builtin:act_discard_opponent":
        cnt = params.get("count", 1)
        checks.append(f"Duel.GetFieldGroupCount(tp,0,LOCATION_HAND)>={cnt}")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_HANDES,nil,0,1-tp,{cnt})")
    elif bid == "builtin:act_summon_token":
        cnt = params.get("count", 1)
        tcode = params.get("token_code", "990000001")
        atk = params.get("atk", 0)
        defn = params.get("def", 0)
        lv = params.get("level", 1)
        race = params.get("race", "RACE_FIEND")
        attr = params.get("attribute", "ATTRIBUTE_DARK")
        chk = (
            f"Duel.GetLocationCount(tp,LOCATION_MZONE)>={cnt} "
            f"and Duel.IsPlayerCanSpecialSummonMonster(tp,{tcode},0,TYPES_TOKEN,{atk},{defn},{lv},{race},{attr})"
        )
        if isinstance(cnt, int) and cnt > 1:
            chk += " and not Duel.IsPlayerAffectedByEffect(tp,CARD_BLUEEYES_SPIRIT)"
        checks.append(chk)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOKEN,nil,{cnt},0,0)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,{cnt},tp,0)")
    elif bid == "builtin:act_negate_activation_and_destroy":
        infos.append("Duel.SetOperationInfo(0,CATEGORY_NEGATE,eg,1,0,0)")
        if params.get("destroy", True):
            infos.append(
                "if re:GetHandler():IsDestructable() and re:GetHandler():IsRelateToEffect(re) then\n"
                "\tDuel.SetOperationInfo(0,CATEGORY_DESTROY,eg,1,0,0)\n"
                "end"
            )
    elif bid == "builtin:act_negate_summon":
        infos.append("Duel.SetOperationInfo(0,CATEGORY_DISABLE_SUMMON,eg,#eg,0,0)")
        if params.get("destroy", True):
            infos.append("Duel.SetOperationInfo(0,CATEGORY_DESTROY,eg,#eg,0,0)")
    elif bid == "builtin:act_coin_toss":
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_COIN,nil,0,{player},{cnt})")
    elif bid == "builtin:act_dice_roll":
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DICE,nil,0,{player},{cnt})")
    elif bid == "builtin:act_negate_chain_effect":
        checks.append("(not re or not re:GetHandler():IsStatus(STATUS_DISABLED))")
        infos.append("Duel.SetOperationInfo(0,CATEGORY_DISABLE,eg,1,0,0)")
    elif bid == "builtin:act_spsummon_tethered":
        if not has_targets:
            checks.append("Duel.GetLocationCount(tp,LOCATION_MZONE)>0")
            infos.append("Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,1,tp,LOCATION_GRAVE)")
    elif bid == "builtin:act_spsummon_from_hand_or_deck_negated":
        loc = params.get("location", "LOCATION_HAND|LOCATION_DECK")
        fn_name = f"s.{eff_id}_spfilter"
        checks.append(
            f"Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,1,nil,e,tp)"
        )
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,1,tp,{loc})")
    elif bid == "builtin:act_return_self_to_deck_top":
        checks.append("e:GetHandler():IsAbleToDeck()")
        infos.append("Duel.SetOperationInfo(0,CATEGORY_TODECK,e:GetHandler(),1,0,0)")
    elif bid == "builtin:psct_conjunction":
        branches = step.get("branches") if isinstance(step.get("branches"), dict) else {}
        first_steps = step.get("first_steps") or branches.get("first_steps") or branches.get("first") or []
        for sub in first_steps:
            cks, ifs = _step_target_info(
                sub, eff_id, registry, derived_map, port_exprs, filter_emitter, filter_hint, has_targets
            )
            checks.extend(cks)
            infos.extend(ifs)
        kind = str(params.get("kind") or step.get("conjunction") or "and_if_you_do").strip()
        if kind in ("also", "also_after_that"):
            next_steps = step.get("next_steps") or branches.get("next_steps") or branches.get("next") or []
            for sub in next_steps:
                cks, ifs = _step_target_info(
                    sub, eff_id, registry, derived_map, port_exprs, filter_emitter, filter_hint, has_targets
                )
                checks.extend(cks)
                infos.extend(ifs)

    return checks, infos


def _emit_modifier_effect(
    bid: str,
    eid: str,
    params: dict[str, Any],
    eff: EffectGraph,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    value_exprs: dict[str, str],
    port_exprs: dict[tuple[str, str], str],
    filter_emitter: _FilterEmitter,
    extra_funcs: list[str],
) -> list[str]:
    """Emit a continuous modifier or floodgate `Effect.CreateEffect(c)` block."""
    out = [f"local {eid}=Effect.CreateEffect(c)"]
    if eff.description_index is not None:
        out.append(f"{eid}:SetDescription(aux.Stringid(id,{eff.description_index}))")

    scope = params.get("scope", "EFFECT_TYPE_SINGLE")
    rng = params.get("range", eff.range or "LOCATION_MZONE")

    if bid == "builtin:mod_cannot_destroy_battle":
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetCode(EFFECT_INDESTRUCTABLE_BATTLE)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetValue(1)",
            ]
        )
    elif bid == "builtin:mod_cannot_destroy_effect":
        val = "aux.indoval" if params.get("opponent_only", True) else "1"
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetCode(EFFECT_INDESTRUCTABLE_EFFECT)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetValue({val})",
            ]
        )
    elif bid == "builtin:mod_cannot_target_effect":
        val = "aux.tgoval" if params.get("opponent_only", True) else "1"
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                f"{eid}:SetCode(EFFECT_CANNOT_BE_EFFECT_TARGET)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetValue({val})",
            ]
        )
    elif bid == "builtin:mod_unaffected_by_effects":
        vfn = params.get("value_fn", "aux.imval1")
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                f"{eid}:SetCode(EFFECT_IMMUNE_EFFECT)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetValue({vfn})",
            ]
        )
    elif bid == "builtin:mod_piercing_damage":
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetCode(EFFECT_PIERCE)",
                f"{eid}:SetRange({rng})",
            ]
        )
    elif bid == "builtin:mod_direct_attack":
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetCode(EFFECT_DIRECT_ATTACK)",
                f"{eid}:SetRange({rng})",
            ]
        )
    elif bid == "builtin:mod_cannot_tribute":
        val = params.get("value", 1)
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                f"{eid}:SetCode(EFFECT_UNRELEASABLE_SUM)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetValue({val})",
            ]
        )
    elif bid == "builtin:mod_cannot_use_material":
        mcode = params.get("material_code", "EFFECT_CANNOT_BE_LINK_MATERIAL")
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                f"{eid}:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)",
                f"{eid}:SetCode({mcode})",
                f"{eid}:SetValue(1)",
            ]
        )
    elif bid == "builtin:mod_atk_gain_per_count":
        scope = str(params.get("scope", "") or "").strip()
        per_unit = params.get("per_unit", 300)
        count_expr = params.get("count_expr", "Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)")
        ecode = params.get("code", "EFFECT_UPDATE_ATTACK")
        if scope == "EFFECT_TYPE_EQUIP":
            out.extend(
                [
                    f"{eid}:SetType(EFFECT_TYPE_EQUIP)",
                    f"{eid}:SetCode({ecode})",
                    f"{eid}:SetValue({per_unit})",
                ]
            )
        elif str(count_expr).strip() == "1" and scope:
            out.extend(
                [
                    f"{eid}:SetType({scope})",
                    f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                    f"{eid}:SetCode({ecode})",
                    f"{eid}:SetRange({rng})",
                    f"{eid}:SetValue({per_unit})",
                ]
            )
        else:
            out.extend(
                [
                    f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                    f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                    f"{eid}:SetCode({ecode})",
                    f"{eid}:SetRange({rng})",
                    f"{eid}:SetValue(function(e,c) local tp=e:GetHandlerPlayer() return {count_expr}*{per_unit} end)",
                ]
            )
    elif bid == "builtin:cont_trap_act_in_hand":
        if eff.conditions:
            pre_comments: list[str] = []
            cond_exprs = [
                _render_condition_expr(
                    cstep, registry, derived_map, value_exprs, port_exprs, filter_emitter, pre_comments
                )
                for cstep in eff.conditions
            ]
            joined = " and ".join(f"({e})" if " or " in e else e for e in cond_exprs)
            cond_fn = f"function(e) local tp=e:GetHandlerPlayer() return {joined} end"
        else:
            cond_expr = str(
                params.get(
                    "condition_expr",
                    "Duel.GetFieldGroupCount(e:GetHandlerPlayer(),LOCATION_ONFIELD,0)==0",
                )
                or "true"
            ).strip()
            cond_fn = f"function(e) return {cond_expr} end"
        if eff.description_index is None:
            out.append(f"{eid}:SetDescription(aux.Stringid(id,0))")
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                f"{eid}:SetCode(EFFECT_TRAP_ACT_IN_HAND)",
                f"{eid}:SetCondition({cond_fn})",
                f"c:RegisterEffect({eid})",
            ]
        )
        return out
    elif bid == "builtin:cont_atk_per_linked_monster":
        per_m = params.get("per_monster", 500)
        flt_raw = str(params.get("filter_expr", "Card.IsMonster") or "Card.IsMonster").strip()
        if not _FN_REF_RE.match(flt_raw) and not flt_raw.startswith("function"):
            flt_raw = f"function(mc) return {flt_raw.replace('c:', 'mc:')} end"
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_SINGLE)",
                f"{eid}:SetCode(EFFECT_UPDATE_ATTACK)",
                f"{eid}:SetProperty(EFFECT_FLAG_SINGLE_RANGE)",
                f"{eid}:SetRange(LOCATION_MZONE)",
                f"{eid}:SetValue(function(e,sc) return sc:GetLinkedGroup():FilterCount({flt_raw},nil)*{per_m} end)",
            ]
        )
    elif bid == "builtin:mod_battle_damage_zero":
        out.extend(
            [
                f"{eid}:SetType({scope})",
                f"{eid}:SetCode(EFFECT_AVOID_BATTLE_DAMAGE)",
                f"{eid}:SetValue(1)",
            ]
        )
    elif bid == "builtin:floodgate_negate_field_effects":
        rng_fg = params.get("range", eff.range or "LOCATION_SZONE")
        ts = params.get("target_self", "LOCATION_MZONE")
        to = params.get("target_opp", "LOCATION_MZONE")
        flt, _ = filter_emitter.resolve_filter_ref(params, default="Card.IsFaceup")
        tg_fn = _wrap_ec_target(flt, filter_emitter)
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_FIELD)",
                f"{eid}:SetCode(EFFECT_DISABLE)",
                f"{eid}:SetRange({rng_fg})",
                f"{eid}:SetTargetRange({ts},{to})",
                f"{eid}:SetTarget({tg_fn})",
            ]
        )
    elif bid == "builtin:floodgate_macro_banish":
        rng_fg = params.get("range", eff.range or "LOCATION_SZONE")
        ts = params.get("target_self", "0xff")
        to = params.get("target_opp", "0xff")
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_FIELD)",
                f"{eid}:SetProperty(EFFECT_FLAG_SET_AVAILABLE+EFFECT_FLAG_IGNORE_RANGE+EFFECT_FLAG_IGNORE_IMMUNE)",
                f"{eid}:SetCode(EFFECT_TO_GRAVE_REDIRECT)",
                f"{eid}:SetRange({rng_fg})",
                f"{eid}:SetTargetRange({ts},{to})",
                f"{eid}:SetValue(LOCATION_REMOVED)",
            ]
        )
    elif bid == "builtin:floodgate_cannot_activate_in_gy":
        ps = params.get("player_self", 1)
        po = params.get("player_opp", 1)
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_FIELD)",
                f"{eid}:SetProperty(EFFECT_FLAG_PLAYER_TARGET)",
                f"{eid}:SetCode(EFFECT_CANNOT_ACTIVATE)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetTargetRange({ps},{po})",
                f"{eid}:SetValue(function(e,re,tp) return re:GetActivateLocation()==LOCATION_GRAVE end)",
            ]
        )
    elif bid == "builtin:floodgate_cannot_spsummon_type":
        ps = params.get("player_self", 1)
        po = params.get("player_opp", 1)
        flt, _ = filter_emitter.resolve_filter_ref(params, default="aux.TRUE")
        tg_fn = _wrap_ec_target(flt, filter_emitter)
        out.extend(
            [
                f"{eid}:SetType(EFFECT_TYPE_FIELD)",
                f"{eid}:SetProperty(EFFECT_FLAG_PLAYER_TARGET)",
                f"{eid}:SetCode(EFFECT_CANNOT_SPECIAL_SUMMON)",
                f"{eid}:SetRange({rng})",
                f"{eid}:SetTargetRange({ps},{po})",
                f"{eid}:SetTarget({tg_fn})",
            ]
        )

    if eff.conditions:
        con_fn = f"s.{eid}_con"
        out.append(f"{eid}:SetCondition({con_fn})")
        pre_comments: list[str] = []
        cond_exprs = [
            _render_condition_expr(
                cstep, registry, derived_map, value_exprs, port_exprs, filter_emitter, pre_comments
            )
            for cstep in eff.conditions
        ]
        joined = " and ".join(f"({e})" if " or " in e else e for e in cond_exprs)
        body = pre_comments + [f"return {joined}"]
        extra_funcs.append(
            f"function {con_fn}(e,tp,eg,ep,ev,re,r,rp)\n" + "\n".join(_indent(body)) + "\nend"
        )

    out.append(f"c:RegisterEffect({eid})")
    return out


def _is_balanced_callable_expr(expr: str, prefixes: tuple[str, ...] | None = None) -> bool:
    """Return True if expr is a dotted identifier ref (`aux.RemainFieldCost`) or single balanced call (`Fusion.SummonEffTG(...)`)."""
    s = expr.strip()
    if not s:
        return False
    if re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+", s):
        return prefixes is None or s.startswith(prefixes)
    m = re.match(r"^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+)\(", s)
    if not m or (prefixes is not None and not m.group(1).startswith(prefixes)):
        return False
    depth = 0
    for idx in range(m.end() - 1, len(s)):
        ch = s[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx == len(s) - 1
    return False


def _render_direct_setter_expr(step: dict[str, Any], raw_prefixes: tuple[str, ...]) -> str:
    """If step represents a direct callable/factory ref (`proc_helper_call` or matching `raw_lua`), return its Lua expression."""
    bid = _norm_bid(step["block_id"])
    params = step.get("params", {}) or {}
    if bid == "builtin:proc_helper_call" and bool(params.get("as_setter_expr", False)):
        hcall = str(params.get("helper_call", "") or "").strip()
        if hcall:
            if bool(params.get("is_ref", False)):
                return hcall
            return f"{hcall}({str(params.get('args_expr', '') or '').strip()})"
    if bid == "builtin:raw_lua":
        code = str(params.get("code", "") or "").strip()
        if _is_balanced_callable_expr(code, raw_prefixes):
            return code
    return ""


def compile_program_to_lua(
    program: dict[str, Any] | VisualCardProgram,
    block_registry: BlockRegistry | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Compile a VisualCardProgram to YGOPro Lua and collect derived block descriptors."""
    prog = (
        program_from_dict(program)
        if isinstance(program, dict)
        else program_from_dict(program.to_dict())
    )
    registry = block_registry or BlockRegistry()

    derived_map: dict[str, dict[str, Any]] = {}
    for d in prog.derived_blocks:
        if isinstance(d, dict) and isinstance(d.get("block_id"), str):
            bid = d["block_id"].strip()
            derived_map[bid] = d
            if ":" in bid:
                derived_map[bid.split(":", 1)[1]] = d

    helpers, derived_blocks = _collect_used_blocks(prog, registry, derived_map)

    lines: list[str] = []
    if prog.name:
        if prog.passcode:
            lines.append(f"-- {prog.name} ({prog.passcode})")
        else:
            lines.append(f"-- {prog.name}")
    for hmod in helpers:
        lines.append(f'Duel.LoadScript("{hmod}")')
    lines.append("local s,id=GetID()")

    if prog.prelude_lua.strip():
        lines.append(prog.prelude_lua.strip())

    init_body: list[str] = []
    extra_funcs: list[str] = []
    seen_helper_fns: set[str] = set()
    existing_helper_names: set[str] = set()
    for eff in prog.effects:
        existing_helper_names.update(eff.helper_functions.keys())

    filter_emitter = _FilterEmitter(existing_names=existing_helper_names)
    helper_sig_args: dict[str, str] = {}
    for eff in prog.effects:
        for fn_name, fn_code in eff.helper_functions.items():
            m_sig = re.match(r"function\s+s\.[a-zA-Z_]\w*\s*\(([^)]*)\)", fn_code.strip())
            if m_sig:
                sig_parts = [p.strip() for p in m_sig.group(1).split(",") if p.strip()]
                if len(sig_parts) > 1:
                    helper_sig_args[f"s.{fn_name}"] = "," + ",".join(sig_parts[1:])
    conj_counter = [0]

    for idx, eff in enumerate(prog.effects):
        eid = _safe_id(eff.effect_id, f"e{idx + 1}")
        value_exprs, port_exprs = _build_value_map(eff, prog.edges, registry, filter_emitter)

        # Preserve attached helper functions
        for fn_name, fn_code in eff.helper_functions.items():
            if fn_name not in seen_helper_fns:
                seen_helper_fns.add(fn_name)
                extra_funcs.append(fn_code.strip())

        # Direct card-level custom mechanics / standalone procs / modifiers / floodgates
        is_card_level_only = False
        if eff.category == "custom":
            if eff.raw_lua.strip() and not eff.operations:
                init_body.extend(eff.raw_lua.strip().splitlines())
                continue
            if (
                eff.operations
                and not eff.conditions
                and not eff.costs
                and not eff.targets
                and not any(_norm_bid(op["block_id"]) in _TRIGGER_FRAME_BLOCKS for op in eff.operations)
            ):
                is_card_level_only = True
        elif eff.category == "continuous" and eff.operations and all(
            _norm_bid(op["block_id"]) in (_MODIFIER_EFFECT_BLOCKS | _STANDALONE_PROC_BLOCKS)
            for op in eff.operations
        ):
            is_card_level_only = True

        if is_card_level_only:
            init_var_counter = [0]
            init_filter_counter = [0]
            init_desc_counter = [1]
            for op_i, op in enumerate(eff.operations):
                op_bid = _norm_bid(op["block_id"])
                op_blk = _resolve_block(op["block_id"], registry, derived_map)
                op_params = _step_params(op, op_blk, port_exprs)
                sub_eid = eid if len(eff.operations) == 1 else f"{eid}_{op_i + 1}"
                if op_bid == "builtin:raw_lua":
                    code = str(op_params.get("code", "")).strip()
                    if code:
                        init_body.extend(code.splitlines())
                elif op_bid == "builtin:psct_fallback":
                    init_body.append(_psct_fallback_comment(op_params))
                elif op_bid == "builtin:proc_must_spsummon":
                    cond_fn = op_params.get("condition_fn", "aux.FALSE")
                    init_body.extend(
                        [
                            "c:EnableReviveLimit()",
                            f"local {sub_eid}=Effect.CreateEffect(c)",
                            f"{sub_eid}:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)",
                            f"{sub_eid}:SetType(EFFECT_TYPE_SINGLE)",
                            f"{sub_eid}:SetCode(EFFECT_SPSUMMON_CONDITION)",
                            f"{sub_eid}:SetValue({cond_fn})",
                            f"c:RegisterEffect({sub_eid})",
                        ]
                    )
                elif op_bid == "builtin:proc_fusion_spell_eff":
                    ea = _comma_prefix(str(op_params.get("extra_args", "") or ""))
                    if ea:
                        init_body.append(f"Fusion.RegisterSummonEff(c{ea})")
                    else:
                        ef = str(op_params.get("extra_filter", "") or "").strip()
                        mf = str(op_params.get("mat_filter", "") or "").strip()
                        s2 = str(op_params.get("stage2", "") or "").strip()
                        if ef or mf or s2:
                            args = [ef or "nil", mf or "nil", "nil", "nil", "nil", s2 or "nil"]
                            while args and args[-1] == "nil":
                                args.pop()
                            init_body.append(f"Fusion.RegisterSummonEff(c,{','.join(args)})")
                        else:
                            init_body.append("Fusion.RegisterSummonEff(c)")
                elif op_bid == "builtin:proc_fusion_mix":
                    variant = str(op_params.get("variant", "AddProcMixN") or "AddProcMixN").strip()
                    sub = _lua_bool(op_params.get("sub", True))
                    insf = _lua_bool(op_params.get("insf", True))
                    mats = str(op_params.get("materials_expr", "CARD_BLUEEYES_W_DRAGON") or "CARD_BLUEEYES_W_DRAGON").strip()
                    cnt = op_params.get("count", 3)
                    init_body.append("c:EnableReviveLimit()")
                    if variant == "AddProcMix":
                        init_body.append(f"Fusion.AddProcMix(c,{sub},{insf},{mats})")
                    elif variant == "AddProcMixRep":
                        if cnt and "," not in mats:
                            init_body.append(f"Fusion.AddProcMixRep(c,{sub},{insf},{mats},{cnt})")
                        else:
                            init_body.append(f"Fusion.AddProcMixRep(c,{sub},{insf},{mats})")
                    elif variant == "AddProcCodeFun":
                        if cnt and "," not in mats:
                            init_body.append(f"Fusion.AddProcCodeFun(c,{mats},{cnt},{sub},{insf})")
                        else:
                            init_body.append(f"Fusion.AddProcCodeFun(c,{mats})")
                    else:
                        init_body.append(f"Fusion.{variant}(c,{sub},{insf},{mats},{cnt})")
                elif op_bid == "builtin:proc_ritual_spell_eff":
                    variant = str(op_params.get("variant", "AddProcGreaterCode") or "AddProcGreaterCode").strip()
                    lv = op_params.get("level", 8)
                    flt = str(op_params.get("filter_expr", "nil") or "nil").strip()
                    cc = str(op_params.get("card_code", "") or "").strip()
                    ea = _comma_prefix(str(op_params.get("extra_args", "") or ""))
                    if variant == "CreateProc":
                        init_body.append(f"local {sub_eid}=Ritual.CreateProc({ea.lstrip(',')})")
                        init_body.append(f"c:RegisterEffect({sub_eid})")
                    elif variant in ("AddProcGreater", "AddProcEqual"):
                        init_body.append(f"Ritual.{variant}(c,{flt},{lv}{ea})")
                    else:
                        init_body.append(f"Ritual.{variant}(c,{lv},{flt},{cc or '5405694'}{ea})")
                elif op_bid == "builtin:proc_xyz_official":
                    flt = str(op_params.get("filter_expr", "nil") or "nil").strip()
                    lv = op_params.get("level", 4)
                    cnt = op_params.get("count", 2)
                    ea = _comma_prefix(str(op_params.get("extra_args", "") or ""))
                    init_body.append(f"Xyz.AddProcedure(c,{flt},{lv},{cnt}{ea})")
                    init_body.append("c:EnableReviveLimit()")
                elif op_bid == "builtin:proc_synchro_official":
                    tf = str(op_params.get("tuner_filter", "nil") or "nil").strip()
                    tmin = op_params.get("tuner_min", 1)
                    tmax = op_params.get("tuner_max", 1)
                    ntf = str(op_params.get("nontuner_filter", "Synchro.NonTuner(nil)") or "Synchro.NonTuner(nil)").strip()
                    ntmin = op_params.get("nontuner_min", 1)
                    ntmax = op_params.get("nontuner_max", 99)
                    ra = _comma_prefix(str(op_params.get("raw_args", "") or ""))
                    init_body.append("c:EnableReviveLimit()")
                    init_body.append(f"Synchro.AddProcedure(c,{tf},{tmin},{tmax},{ntf},{ntmin},{ntmax}{ra})")
                elif op_bid == "builtin:proc_link_official":
                    flt = str(op_params.get("filter_expr", "aux.FilterBoolFunctionEx(Card.IsType,TYPE_EFFECT)") or "aux.FilterBoolFunctionEx(Card.IsType,TYPE_EFFECT)").strip()
                    min_c = op_params.get("min_count", 2)
                    max_c = op_params.get("max_count", 3)
                    ea = _comma_prefix(str(op_params.get("extra_args", "") or ""))
                    if max_c in ("", None, 0) and not ea:
                        init_body.append(f"Link.AddProcedure(c,{flt},{min_c})")
                    else:
                        m_arg = "nil" if max_c in ("", None, 0) else str(max_c)
                        init_body.append(f"Link.AddProcedure(c,{flt},{min_c},{m_arg}{ea})")
                    init_body.append("c:EnableReviveLimit()")
                elif op_bid == "builtin:proc_pendulum_enable":
                    reg = _lua_bool(op_params.get("reg_activate", True))
                    init_body.append(f"Pendulum.AddProcedure(c,{reg})")
                elif op_bid == "builtin:proc_equip_spell":
                    player = str(op_params.get("player", "PLAYER_ALL") or "PLAYER_ALL").strip()
                    flt = str(op_params.get("filter_expr", "nil") or "nil").strip()
                    ea = _comma_prefix(str(op_params.get("extra_args", "") or ""))
                    if player == "PLAYER_ALL" and flt == "nil" and not ea:
                        init_body.append("aux.AddEquipProcedure(c)")
                    else:
                        init_body.append(f"aux.AddEquipProcedure(c,{player},{flt}{ea})")
                elif op_bid == "builtin:proc_persistent_tether":
                    mode = str(op_params.get("mode", "destroy_target_and_self") or "destroy_target_and_self")
                    if mode == "aux_persistent":
                        ea = str(op_params.get("extra_args", "") or "").strip()
                        if ea:
                            init_body.append(f"aux.AddPersistentProcedure(c,{ea.lstrip(',')})")
                        else:
                            init_body.append("aux.AddPersistentProcedure(c,nil,nil,CATEGORY_SPECIAL_SUMMON,nil,nil,TIMINGS_CHECK_MONSTER_E)")
                    else:
                        if op_params.get("destroy_on_leave", True):
                            ep_var = f"{sub_eid}_p"
                            el_var = f"{sub_eid}_l"
                            init_body.extend(
                                [
                                    f"local {ep_var}=Effect.CreateEffect(c)",
                                    f"{ep_var}:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_CONTINUOUS)",
                                    f"{ep_var}:SetProperty(EFFECT_FLAG_CANNOT_DISABLE)",
                                    f"{ep_var}:SetCode(EVENT_LEAVE_FIELD_P)",
                                    f"{ep_var}:SetOperation(function(e) e:SetLabel(e:GetHandler():IsDisabled() and 1 or 0) end)",
                                    f"c:RegisterEffect({ep_var})",
                                    f"local {el_var}=Effect.CreateEffect(c)",
                                    f"{el_var}:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_CONTINUOUS)",
                                    f"{el_var}:SetCode(EVENT_LEAVE_FIELD)",
                                    f"{el_var}:SetLabelObject({ep_var})",
                                    f"{el_var}:SetOperation(function(e) if e:GetLabelObject():GetLabel()~=0 then return end local tc=e:GetHandler():GetFirstCardTarget() if tc and tc:IsLocation(LOCATION_MZONE) then Duel.Destroy(tc,REASON_EFFECT) end end)",
                                    f"c:RegisterEffect({el_var})",
                                ]
                            )
                        if op_params.get("destroy_self_on_target_leave", True):
                            es_var = f"{sub_eid}_s"
                            init_body.extend(
                                [
                                    f"local {es_var}=Effect.CreateEffect(c)",
                                    f"{es_var}:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)",
                                    f"{es_var}:SetCode(EVENT_LEAVE_FIELD)",
                                    f"{es_var}:SetRange(LOCATION_SZONE)",
                                    f"{es_var}:SetCondition(function(e,tp,eg) local tc=e:GetHandler():GetFirstCardTarget() return tc and eg:IsContains(tc) and tc:IsReason(REASON_DESTROY) end)",
                                    f"{es_var}:SetOperation(function(e) Duel.Destroy(e:GetHandler(),REASON_EFFECT) end)",
                                    f"c:RegisterEffect({es_var})",
                                ]
                            )
                elif op_bid in _MODIFIER_EFFECT_BLOCKS:
                    init_body.extend(
                        _emit_modifier_effect(
                            op_bid, sub_eid, op_params, eff, registry, derived_map,
                            value_exprs, port_exprs, filter_emitter, extra_funcs,
                        )
                    )
                else:
                    init_body.extend(
                        _emit_step_lines(
                            op,
                            sub_eid,
                            registry,
                            derived_map,
                            value_exprs,
                            port_exprs,
                            filter_emitter,
                            extra_funcs,
                            init_filter_counter,
                            init_desc_counter,
                            conj_counter,
                            False,
                            None,
                            var_counter=init_var_counter,
                            default_owner="c",
                            helper_sig_args=helper_sig_args,
                            is_last=(op_i == len(eff.operations) - 1),
                        )
                    )
            continue

        if eff.raw_lua.strip() and not (
            eff.conditions or eff.costs or eff.targets or eff.operations
        ):
            init_body.extend(eff.raw_lua.strip().splitlines())
            continue

        # Extract any inline trigger-frame / OPT / chain-limit metadata blocks from eff.operations
        trigger_meta_steps: list[tuple[str, dict[str, Any]]] = []
        opt_meta_steps: list[tuple[str, dict[str, Any]]] = []
        chain_limit_steps: list[dict[str, Any]] = []
        op_steps_filtered: list[dict[str, Any]] = []
        for op in eff.operations:
            nb = _norm_bid(op["block_id"])
            oblk = _resolve_block(op["block_id"], registry, derived_map)
            oparams = _step_params(op, oblk, port_exprs)
            if nb in _TRIGGER_FRAME_BLOCKS:
                trigger_meta_steps.append((nb, oparams))
            elif nb in _OPT_META_BLOCKS:
                opt_meta_steps.append((nb, oparams))
            elif nb == "builtin:chain_limit_neither_respond":
                chain_limit_steps.append(oparams)
            else:
                op_steps_filtered.append(op)

        # Also check eff.targets for chain_limit_neither_respond
        for tstep in eff.targets:
            if _norm_bid(tstep["block_id"]) == "builtin:chain_limit_neither_respond":
                tblk = _resolve_block(tstep["block_id"], registry, derived_map)
                chain_limit_steps.append(_step_params(tstep, tblk, port_exprs))

        # Handle proc_special_summon_hand specially (inherent summon procedure)
        if any(nb == "builtin:proc_special_summon_hand" for nb, _ in trigger_meta_steps):
            sp_params = next(p for nb, p in trigger_meta_steps if nb == "builtin:proc_special_summon_hand")
            pos = sp_params.get("position", "POS_FACEUP")
            opt_mode = sp_params.get("opt", eff.opt)
            cond_expr_str = str(sp_params.get("condition_expr", "true") or "true")
            init_body.extend(
                [
                    f"local {eid}=Effect.CreateEffect(c)",
                    f"{eid}:SetType(EFFECT_TYPE_FIELD)",
                    f"{eid}:SetCode(EFFECT_SPSUMMON_PROC)",
                    f"{eid}:SetProperty(EFFECT_FLAG_UNCOPYABLE+EFFECT_FLAG_SPSUM_PARAM)",
                    f"{eid}:SetRange(LOCATION_HAND)",
                    f"{eid}:SetTargetRange({pos},0)",
                ]
            )
            if opt_mode == "hard":
                init_body.append(f"{eid}:SetCountLimit(1,id,EFFECT_COUNT_CODE_OATH)")
            con_fn = f"s.{eid}_spcon"
            init_body.append(f"{eid}:SetCondition({con_fn})")
            pre_comments: list[str] = []
            c_parts = [
                _render_condition_expr(
                    cstep, registry, derived_map, value_exprs, port_exprs, filter_emitter, pre_comments
                )
                for cstep in eff.conditions
            ]
            if cond_expr_str and cond_expr_str != "true":
                c_parts.append(cond_expr_str)
            extra_cond = " and ".join(f"({e})" if " or " in e else e for e in c_parts)
            ret_line = (
                f"return Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and ({extra_cond})"
                if extra_cond
                else "return Duel.GetLocationCount(tp,LOCATION_MZONE)>0"
            )
            spcon_body = (
                ["if c==nil then return true end", "local tp=c:GetControler()"]
                + pre_comments
                + [ret_line]
            )
            extra_funcs.append(
                f"function {con_fn}(e,c)\n" + "\n".join(_indent(spcon_body)) + "\nend"
            )
            init_body.append(f"c:RegisterEffect({eid})")
            continue

        # Standard Effect.CreateEffect(c) emission
        init_body.append(f"local {eid}=Effect.CreateEffect(c)")
        if eff.description_index is not None:
            init_body.append(f"{eid}:SetDescription(aux.Stringid(id,{eff.description_index}))")

        # Categories
        cats: list[str] = list(eff.category_flags)
        all_steps = _collect_all_steps(eff.targets) + _collect_all_steps(op_steps_filtered)
        for st in all_steps:
            nb = _norm_bid(st["block_id"])
            sblk = _resolve_block(st["block_id"], registry, derived_map)
            sparams = _step_params(st, sblk, port_exprs)
            for cflag in _ACTION_CATEGORIES.get(nb, ()):
                if cflag not in cats:
                    cats.append(cflag)
            if nb in ("builtin:act_negate_activation_and_destroy", "builtin:act_negate_summon"):
                if sparams.get("destroy", True) and "CATEGORY_DESTROY" not in cats:
                    cats.append("CATEGORY_DESTROY")
            if nb == "builtin:act_set_atk_def":
                if ("def" in st.get("params", {}) or sparams.get("def", 0) != 0) and "CATEGORY_DEFCHANGE" not in cats:
                    cats.append("CATEGORY_DEFCHANGE")
            if nb in (_TARGET_SELECT_BLOCKS | _TARGET_ALL_BLOCKS):
                tcat = sparams.get("category")
                if isinstance(tcat, str) and tcat and tcat not in cats:
                    cats.append(tcat)
        for nb, tparams in trigger_meta_steps:
            if nb == "builtin:trap_counter_negate":
                ec = tparams.get("event_code", "EVENT_CHAINING")
                if ec in ("EVENT_SUMMON", "EVENT_FLIP_SUMMON", "EVENT_SPSUMMON"):
                    for cf in ("CATEGORY_DISABLE_SUMMON", "CATEGORY_DESTROY"):
                        if cf not in cats:
                            cats.append(cf)
                else:
                    for cf in ("CATEGORY_NEGATE", "CATEGORY_DESTROY"):
                        if cf not in cats:
                            cats.append(cf)
        if cats:
            init_body.append(f"{eid}:SetCategory({'+'.join(cats)})")

        # Type / Code / Range / Implicit Trigger Conditions
        props: list[str] = list(eff.property_flags)
        eff_range = eff.range
        ev_code = eff.event_code
        eff_opt = eff.opt
        eff_count = eff.count
        opd_flag = False
        extra_init_lines: list[str] = []
        implicit_conds: list[str] = []

        if trigger_meta_steps:
            t_bid, t_params = trigger_meta_steps[0]
            if t_bid == "builtin:ignition":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_IGNITION)")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                if eff_opt == "none":
                    eff_opt = str(t_params.get("opt", "soft"))
                    eff_count = int(t_params.get("count", 1) or 1)
            elif t_bid in ("builtin:spell_activate", "builtin:trap_activate"):
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_ACTIVATE)")
                init_body.append(f"{eid}:SetCode({ev_code or t_params.get('event_code', 'EVENT_FREE_CHAIN')})")
                if eff_opt == "none" and t_params.get("opt") in ("soft", "hard"):
                    eff_opt = str(t_params["opt"])
            elif t_bid == "builtin:trap_counter_negate":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_ACTIVATE)")
                init_body.append(f"{eid}:SetCode({ev_code or t_params.get('event_code', 'EVENT_CHAINING')})")
            elif t_bid == "builtin:quick_effect":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_QUICK_O)")
                init_body.append(f"{eid}:SetCode({ev_code or t_params.get('event_code', 'EVENT_FREE_CHAIN')})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                if eff_opt == "none":
                    eff_opt = str(t_params.get("opt", "hard"))
            elif t_bid == "builtin:on_summon_trigger":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or t_params.get('event_code', 'EVENT_SUMMON_SUCCESS')})")
            elif t_bid == "builtin:continuous_aura":
                init_body.append(f"{eid}:SetType({t_params.get('scope', 'EFFECT_TYPE_FIELD')})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                code_v = ev_code or str(t_params.get("code", ""))
                if code_v:
                    init_body.append(f"{eid}:SetCode({code_v})")
            elif t_bid == "builtin:pendulum_activate":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_IGNITION)")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_PZONE"))
            elif t_bid == "builtin:trig_destroyed_battle_or_effect":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_DESTROYED'})")
                reason = str(t_params.get("reason", "") or "").strip()
                if reason:
                    implicit_conds.append(f"e:GetHandler():IsReason({reason})")
            elif t_bid == "builtin:trig_sent_to_gy":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_TO_GRAVE'})")
                from_loc = str(t_params.get("from_location", "0") or "0").strip()
                if from_loc and from_loc != "0":
                    implicit_conds.append(f"e:GetHandler():IsPreviousLocation({from_loc})")
            elif t_bid == "builtin:trig_banished":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_REMOVE'})")
            elif t_bid == "builtin:trig_leaves_field":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_LEAVE_FIELD'})")
            elif t_bid == "builtin:trig_attack_declared":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_O)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_ATTACK_ANNOUNCE'})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                if t_params.get("self_only"):
                    implicit_conds.append("Duel.GetAttacker()==e:GetHandler()")
            elif t_bid == "builtin:trig_battle_damage":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_BATTLE_DAMAGE'})")
            elif t_bid == "builtin:trig_flip_summon":
                opt_flag = t_params.get("optional", False)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+{trig_t})")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_FLIP'})")
            elif t_bid == "builtin:trig_phase_start_end":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                phase = t_params.get("phase", "PHASE_END")
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_FIELD+{trig_t})")
                init_body.append(f"{eid}:SetCode({ev_code or f'EVENT_PHASE+{phase}'})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                if eff_opt == "none":
                    eff_opt = "soft"
                    eff_count = 1
            elif t_bid == "builtin:trig_card_drawn":
                opt_flag = t_params.get("optional", True)
                trig_t = "EFFECT_TYPE_TRIGGER_O" if opt_flag else "EFFECT_TYPE_TRIGGER_F"
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_FIELD+{trig_t})")
                if opt_flag and "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_DRAW'})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
            elif t_bid == "builtin:trig_chain_activated":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_QUICK_O)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_CHAINING'})")
                eff_range = eff_range or str(t_params.get("range", "LOCATION_MZONE"))
                if eff_opt == "none":
                    eff_opt = str(t_params.get("opt", "hard"))
            elif t_bid == "builtin:trig_lingering_end_phase":
                turns = t_params.get("turns", 1)
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_PHASE+PHASE_END'})")
                if eff_opt == "none":
                    eff_opt = "soft"
                    eff_count = 1
                extra_init_lines.append(f"{eid}:SetReset(RESET_PHASE+PHASE_END,{turns})")
        else:
            if eff.category == "ignition":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_IGNITION)")
                eff_range = eff_range or "LOCATION_MZONE"
            elif eff.category == "pendulum_ignition":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_IGNITION)")
                eff_range = eff_range or "LOCATION_PZONE"
            elif eff.category == "quick":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_QUICK_O)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_FREE_CHAIN'})")
                eff_range = eff_range or "LOCATION_MZONE"
            elif eff.category in ("activate_spell", "activate_trap"):
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_ACTIVATE)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_FREE_CHAIN'})")
            elif eff.category == "trigger_o":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)")
                if "EFFECT_FLAG_DELAY" not in props:
                    props.append("EFFECT_FLAG_DELAY")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_SUMMON_SUCCESS'})")
            elif eff.category == "trigger_f":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_F)")
                init_body.append(f"{eid}:SetCode({ev_code or 'EVENT_SUMMON_SUCCESS'})")
            elif eff.category == "continuous":
                init_body.append(f"{eid}:SetType(EFFECT_TYPE_FIELD)")
                eff_range = eff_range or "LOCATION_MZONE"
                if ev_code:
                    init_body.append(f"{eid}:SetCode({ev_code})")

        for obid, oparams in opt_meta_steps:
            eff_count = int(oparams.get("count", eff_count or 1) or 1)
            if obid == "builtin:opt_hard":
                eff_opt = "hard"
            elif obid == "builtin:opt_soft":
                eff_opt = "soft"
            elif obid == "builtin:opd_once_per_duel":
                eff_opt = "hard"
                opd_flag = True

        has_target_step = any(
            _norm_bid(st["block_id"]) in (_TARGET_SELECT_BLOCKS | {"builtin:target_select_cards"})
            for st in eff.targets
        )
        if has_target_step and "EFFECT_FLAG_CARD_TARGET" not in props:
            props.append("EFFECT_FLAG_CARD_TARGET")
        if props:
            init_body.append(f"{eid}:SetProperty({'+'.join(props)})")

        if eff_range:
            init_body.append(f"{eid}:SetRange({eff_range})")

        if eff.hint_timing:
            init_body.append(f"{eid}:SetHintTiming({','.join(eff.hint_timing)})")

        if opd_flag:
            init_body.append(f"{eid}:SetCountLimit({eff_count},id+EFFECT_COUNT_CODE_DUEL)")
        elif eff_opt == "soft":
            init_body.append(f"{eid}:SetCountLimit({eff_count})")
        elif eff_opt == "hard":
            if eff.description_index is not None and eff.description_index > 0:
                init_body.append(f"{eid}:SetCountLimit({eff_count},{{id,{eff.description_index}}})")
            else:
                init_body.append(f"{eid}:SetCountLimit({eff_count},id)")

        init_body.extend(extra_init_lines)

        # Condition function
        if eff.conditions or implicit_conds:
            con_fn = f"s.{eid}_con"
            init_body.append(f"{eid}:SetCondition({con_fn})")
            pre_comments = []
            cond_exprs: list[str] = list(implicit_conds)
            multiline_stmt_cond: str | None = None
            if (
                not implicit_conds
                and len(eff.conditions) == 1
                and _norm_bid(eff.conditions[0]["block_id"]) in ("builtin:cond_custom_lua", "builtin:raw_lua")
            ):
                raw_code = str(eff.conditions[0].get("params", {}).get("code", "")).strip()
                if "\n" in raw_code or raw_code.startswith(("local ", "if ", "return ")):
                    multiline_stmt_cond = raw_code
            if multiline_stmt_cond is not None:
                con_body = multiline_stmt_cond.splitlines()
            else:
                for cstep in eff.conditions:
                    ce = _render_condition_expr(
                        cstep, registry, derived_map, value_exprs, port_exprs, filter_emitter, pre_comments
                    )
                    if "\n" in ce or ce.startswith(("local ", "if ", "return ")):
                        ce = f"(function()\n{ce}\nend)()"
                    cond_exprs.append(ce)
                joined = " and ".join(f"({e})" if " or " in e else e for e in cond_exprs)
                con_body = pre_comments + [f"return {joined}"]
            extra_funcs.append(
                f"function {con_fn}(e,tp,eg,ep,ev,re,r,rp)\n" + "\n".join(_indent(con_body)) + "\nend"
            )

        # Cost function
        if eff.costs:
            direct_cost = (
                _render_direct_setter_expr(eff.costs[0], ("Cost.", "aux.", "s."))
                if len(eff.costs) == 1
                else ""
            )
            if direct_cost:
                init_body.append(f"{eid}:SetCost({direct_cost})")
            else:
                cost_fn = f"s.{eid}_cost"
                init_body.append(f"{eid}:SetCost({cost_fn})")
                chk0_parts: list[str] = []
                implicit_pay_lines: list[str] = []
                pay_lines: list[str] = []
                cost_var_counter = [0]
                cost_filter_counter = [0]
                cost_desc_counter = [1]
                for c_i, cstep in enumerate(eff.costs):
                    cbid = _norm_bid(cstep["block_id"])
                    cblk = _resolve_block(cstep["block_id"], registry, derived_map)
                    cparams = _step_params(cstep, cblk, port_exprs)
                    craw = cstep.get("params", {}) or {}
                    if cbid == "builtin:psct_fallback":
                        pay_lines.append(_psct_fallback_comment(cparams))
                    elif cbid in ("builtin:cost_pay_lp", "builtin:cost_pay_fixed_lp"):
                        amt = cparams.get("amount", 1000)
                        chk0_parts.append(f"Duel.CheckLPCost(tp,{amt})")
                        implicit_pay_lines.append(f"Duel.PayLPCost(tp,{amt})")
                    elif cbid == "builtin:cost_pay_half_lp":
                        chk0_parts.append("true")
                        implicit_pay_lines.append("Duel.PayLPCost(tp,math.floor(Duel.GetLP(tp)/2))")
                    elif cbid == "builtin:cost_discard":
                        cnt = cparams.get("count", 1)
                        chk0_parts.append(
                            f"Duel.IsExistingMatchingCard(Card.IsDiscardable,tp,LOCATION_HAND,0,{cnt},e:GetHandler())"
                        )
                        implicit_pay_lines.append(
                            f"Duel.DiscardHand(tp,Card.IsDiscardable,{cnt},{cnt},REASON_COST|REASON_DISCARD)"
                        )
                    elif cbid == "builtin:cost_discard_exact":
                        cnt = cparams.get("count", 1)
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="Card.IsDiscardable")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(
                            f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_HAND,0,{cnt},e:GetHandler(){extra})"
                        )
                        implicit_pay_lines.append(
                            f"Duel.DiscardHand(tp,{flt},{cnt},{cnt},REASON_COST|REASON_DISCARD{extra})"
                        )
                    elif cbid == "builtin:cost_mill_deck":
                        cnt = cparams.get("count", 1)
                        chk0_parts.append(f"Duel.IsPlayerCanDiscardDeckAsCost(tp,{cnt})")
                        implicit_pay_lines.append(f"Duel.DiscardDeck(tp,{cnt},REASON_COST)")
                    elif cbid == "builtin:cost_tribute_self":
                        chk0_parts.append("e:GetHandler():IsReleasable()")
                        implicit_pay_lines.append("Duel.Release(e:GetHandler(),REASON_COST)")
                    elif cbid == "builtin:cost_tribute_monster":
                        cnt = cparams.get("count", 1)
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="Card.IsReleasable")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_MZONE,0,{cnt},nil{extra})")
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_RELEASE)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_MZONE,0,{cnt},{cnt},nil{extra})",
                                "Duel.Release(g,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_tribute_other":
                        cnt = cparams.get("count", 1)
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="Card.IsReleasable")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(
                            f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_MZONE,0,{cnt},e:GetHandler(){extra})"
                        )
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_RELEASE)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_MZONE,0,{cnt},{cnt},e:GetHandler(){extra})",
                                "Duel.Release(g,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_banish_self":
                        chk0_parts.append("e:GetHandler():IsAbleToRemoveAsCost()")
                        implicit_pay_lines.append("Duel.Remove(e:GetHandler(),POS_FACEUP,REASON_COST)")
                    elif cbid == "builtin:cost_banish_gy":
                        cnt = cparams.get("count", 1)
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="Card.IsAbleToRemoveAsCost")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_GRAVE,0,{cnt},nil{extra})")
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_GRAVE,0,{cnt},{cnt},nil{extra})",
                                "Duel.Remove(g,POS_FACEUP,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_banish_hand_or_gy":
                        cnt = cparams.get("count", 1)
                        loc = cparams.get("location", "LOCATION_HAND|LOCATION_GRAVE")
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="Card.IsAbleToRemoveAsCost")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(f"Duel.IsExistingMatchingCard({flt},tp,{loc},0,{cnt},nil{extra})")
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,{loc},0,{cnt},{cnt},nil{extra})",
                                "Duel.Remove(g,POS_FACEUP,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_detach_xyz":
                        cnt = cparams.get("count", 1)
                        chk0_parts.append(f"e:GetHandler():CheckRemoveOverlayCard(tp,{cnt},REASON_COST)")
                        implicit_pay_lines.append(f"e:GetHandler():RemoveOverlayCard(tp,{cnt},{cnt},REASON_COST)")
                    elif cbid == "builtin:cost_remove_counter":
                        cid = cparams.get("counter_id", "0x1e00")
                        cnt = cparams.get("count", 1)
                        if cparams.get("from_field"):
                            chk0_parts.append(f"Duel.IsCanRemoveCounter(tp,1,1,{cid},{cnt},REASON_COST)")
                            implicit_pay_lines.append(f"Duel.RemoveCounter(tp,1,1,{cid},{cnt},REASON_COST)")
                        else:
                            chk0_parts.append(f"e:GetHandler():IsCanRemoveCounter(tp,{cid},{cnt},REASON_COST)")
                            implicit_pay_lines.append(f"e:GetHandler():RemoveCounter(tp,{cid},{cnt},REASON_COST)")
                    elif cbid == "builtin:cost_reveal_hand":
                        cnt = cparams.get("count", 1)
                        flt, takes_tp = filter_emitter.resolve_filter_ref(cparams, default="aux.NOT(Card.IsPublic)")
                        extra = ",tp" if takes_tp else ""
                        chk0_parts.append(f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_HAND,0,{cnt},nil{extra})")
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_CONFIRM)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_HAND,0,{cnt},{cnt},nil{extra})",
                                "Duel.ConfirmCards(1-tp,g)",
                                "Duel.ShuffleHand(tp)",
                            ]
                        )
                    elif cbid == "builtin:cost_send_field_to_gy":
                        cnt = cparams.get("count", 1)
                        flt, _ = filter_emitter.resolve_filter_ref(cparams, default="Card.IsAbleToGraveAsCost")
                        extra = filter_emitter.extra_args(flt)
                        chk0_parts.append(f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_ONFIELD,0,{cnt},nil{extra})")
                        implicit_pay_lines.extend(
                            [
                                "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TOGRAVE)",
                                f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_ONFIELD,0,{cnt},{cnt},nil{extra})",
                                "Duel.SendtoGrave(g,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_discard_self":
                        chk0_parts.append("e:GetHandler():IsDiscardable()")
                        implicit_pay_lines.append("Duel.SendtoGrave(e:GetHandler(),REASON_COST|REASON_DISCARD)")
                    elif cbid == "builtin:cost_send_self_to_gy":
                        chk0_parts.append("e:GetHandler():IsAbleToGraveAsCost()")
                        implicit_pay_lines.append("Duel.SendtoGrave(e:GetHandler(),REASON_COST)")
                    elif cbid == "builtin:cost_tribute_linked_monster":
                        cnt = cparams.get("count", 1)
                        flt, _ = filter_emitter.resolve_filter_ref(cparams, default="aux.TRUE")
                        chk0_parts.append(
                            f"Duel.CheckReleaseGroupCost(tp,function(mc,g) return g:IsContains(mc) and not mc:IsStatus(STATUS_BATTLE_DESTROYED) and ({flt})(mc) end,{cnt},false,nil,nil,e:GetHandler():GetLinkedGroup())"
                        )
                        implicit_pay_lines.extend(
                            [
                                "local lg=e:GetHandler():GetLinkedGroup()",
                                f"local g=Duel.SelectReleaseGroupCost(tp,function(mc,g) return g:IsContains(mc) and not mc:IsStatus(STATUS_BATTLE_DESTROYED) and ({flt})(mc) end,{cnt},{cnt},false,nil,nil,lg)",
                                "Duel.Release(g,REASON_COST)",
                            ]
                        )
                    elif cbid == "builtin:cost_check_and_pay":
                        chk0 = str(cparams.get("chk0_expr", "") or "").strip()
                        if chk0 not in ("", "__NONE__") and not any("chk==0" in ln for ln in pay_lines):
                            pay_lines.append(f"if chk==0 then return {chk0} end")
                        akind = str(cparams.get("action_kind", "pay_lp") or "pay_lp").strip()
                        if akind != "none":
                            pl = _lua_val(cparams.get("player"), "tp")
                            tex = _lua_val(cparams.get("target_expr"), "nil")
                            ls = _lua_val(cparams.get("loc_self"), "LOCATION_HAND")
                            lo = _lua_val(cparams.get("loc_opp"), "0")
                            mn = _lua_val(cparams.get("min_count"), "1")
                            mx = _lua_val(cparams.get("max_count"), "1")
                            rsn = _lua_val(cparams.get("reason"), "REASON_COST")
                            amt = _lua_val(cparams.get("amount_expr"), "500")
                            flt, _ = filter_emitter.resolve_filter_ref(cparams, default="aux.TRUE")
                            ea = _comma_prefix(str(cparams.get("extra_args", "") or "")) if "extra_args" in craw else filter_emitter.extra_args(flt, helper_sig_args)
                            if akind == "discard":
                                pay_lines.append(f"Duel.DiscardHand({pl},{flt},{mn},{mx},{rsn},{tex}{ea})")
                            elif akind == "release":
                                if bool(cparams.get("direct_target", False)):
                                    pay_lines.append(f"Duel.Release({tex},{rsn})")
                                else:
                                    pay_lines.extend([
                                        f"Duel.Hint(HINT_SELECTMSG,{pl},HINTMSG_RELEASE)",
                                        f"local g=Duel.SelectMatchingCard({pl},{flt},{pl},{ls},{lo},{mn},{mx},{tex}{ea})",
                                        f"Duel.Release(g,{rsn})",
                                    ])
                            elif akind == "to_grave":
                                if bool(cparams.get("direct_target", False)):
                                    pay_lines.append(f"Duel.SendtoGrave({tex},{rsn})")
                                else:
                                    pay_lines.extend([
                                        f"Duel.Hint(HINT_SELECTMSG,{pl},HINTMSG_TOGRAVE)",
                                        f"local g=Duel.SelectMatchingCard({pl},{flt},{pl},{ls},{lo},{mn},{mx},{tex}{ea})",
                                        f"Duel.SendtoGrave(g,{rsn})",
                                    ])
                            elif akind == "remove":
                                if bool(cparams.get("direct_target", False)):
                                    pay_lines.append(f"Duel.Remove({tex},POS_FACEUP,{rsn})")
                                else:
                                    pay_lines.extend([
                                        f"Duel.Hint(HINT_SELECTMSG,{pl},HINTMSG_REMOVE)",
                                        f"local g=Duel.SelectMatchingCard({pl},{flt},{pl},{ls},{lo},{mn},{mx},{tex}{ea})",
                                        f"Duel.Remove(g,POS_FACEUP,{rsn})",
                                    ])
                            elif akind == "detach":
                                pay_lines.append(f"e:GetHandler():RemoveOverlayCard({pl},{mn},{mx},{rsn})")
                            elif akind == "remove_counter":
                                pay_lines.append(f"e:GetHandler():RemoveCounter({pl},{amt},{mn},{rsn})")
                            elif akind == "confirm":
                                pay_lines.extend([
                                    f"Duel.Hint(HINT_SELECTMSG,{pl},HINTMSG_CONFIRM)",
                                    f"local g=Duel.SelectMatchingCard({pl},{flt},{pl},{ls},{lo},{mn},{mx},{tex}{ea})",
                                    f"Duel.ConfirmCards(1-{pl},g)",
                                ])
                            elif akind == "mill":
                                pay_lines.append(f"Duel.DiscardDeck({pl},{mn},{rsn})")
                            else:
                                pay_lines.append(f"Duel.PayLPCost({pl},{amt})")
                    elif cbid == "builtin:cost_activity_lock":
                        ak = str(cparams.get("activity_kind", "spsummon") or "spsummon").strip()
                        cid = _lua_val(cparams.get("counter_id"), "id")
                        chk0_o = str(cparams.get("chk0_expr", "") or "").strip()
                        lcode = _lua_val(cparams.get("lock_code"), "EFFECT_CANNOT_SPECIAL_SUMMON")
                        ltex = str(cparams.get("lock_target_expr", "1") or "1").strip()
                        desc = str(cparams.get("description", "0") or "0").strip()
                        if not any("chk==0" in ln for ln in pay_lines):
                            if chk0_o:
                                pay_lines.append(f"if chk==0 then return {chk0_o} end")
                            elif ak == "attack":
                                pay_lines.append("if chk==0 then return Duel.GetActivityCount(tp,ACTIVITY_ATTACK)==0 end")
                            elif ak == "battle_phase":
                                pay_lines.append("if chk==0 then return Duel.GetActivityCount(tp,ACTIVITY_BATTLE_PHASE)==0 end")
                            elif ak == "spsummon":
                                pay_lines.append("if chk==0 then return Duel.GetActivityCount(tp,ACTIVITY_SPSUMMON)==0 end")
                            elif ak in ("custom", "custom_spsummon"):
                                pay_lines.append(f"if chk==0 then return Duel.GetCustomActivityCount({cid},tp,ACTIVITY_SPSUMMON)==0 end")
                            else:
                                pay_lines.append(f"if chk==0 then return Duel.GetCustomActivityCount({cid},tp,ACTIVITY_CHAIN)==0 end")
                        elock = _next_sub_var(cost_var_counter, "e_lock", cparams.get("var_name", ""))
                        prop = _lua_val(cparams.get("property"), "EFFECT_FLAG_PLAYER_TARGET|EFFECT_FLAG_OATH|EFFECT_FLAG_CLIENT_HINT")
                        pay_lines.extend([
                            f"local {elock}=Effect.CreateEffect(e:GetHandler())",
                            f"{elock}:SetType(EFFECT_TYPE_FIELD)",
                            f"{elock}:SetProperty({prop})",
                            f"{elock}:SetCode({lcode})",
                            f"{elock}:SetTargetRange(1,0)",
                        ])
                        if desc not in ("", "0", "nil", "None"):
                            pay_lines.append(f"{elock}:SetDescription({desc})")
                        if ltex not in ("", "1", "nil", "None"):
                            pay_lines.append(f"{elock}:SetTarget({ltex})")
                        pay_lines.extend([
                            f"{elock}:SetReset(RESET_PHASE|PHASE_END)",
                            f"Duel.RegisterEffect({elock},tp)",
                        ])
                    elif cbid == "builtin:cost_set_label":
                        chk0 = str(cparams.get("chk0_expr", "") or "").strip()
                        if chk0 not in ("", "__NONE__") and not any("chk==0" in ln for ln in pay_lines):
                            pay_lines.append(f"if chk==0 then return {chk0} end")
                        lval = _lua_val(cparams.get("label_value"), "1")
                        pay_lines.append(f"e:SetLabel({lval})")
                    elif cbid == "builtin:raw_lua":
                        raw_c = str(cparams.get("code", "")).strip()
                        if raw_c:
                            pay_lines.extend(raw_c.splitlines())
                    else:
                        pay_lines.extend(
                            _emit_step_lines(
                                cstep,
                                eid,
                                registry,
                                derived_map,
                                value_exprs,
                                port_exprs,
                                filter_emitter,
                                extra_funcs,
                                cost_filter_counter,
                                cost_desc_counter,
                                conj_counter,
                                False,
                                None,
                                var_counter=cost_var_counter,
                                default_owner="e:GetHandler()",
                                helper_sig_args=helper_sig_args,
                                is_last=(c_i == len(eff.costs) - 1),
                            )
                        )
                has_inline_chk0 = any("chk==0" in ln for ln in pay_lines)
                chk_expr = (
                    " and ".join(f"({e})" if " or " in e else e for e in chk0_parts)
                    if chk0_parts
                    else "true"
                )
                if has_inline_chk0:
                    cost_body = (
                        ([f"if chk==0 and not ({chk_expr}) then return false end"] if chk0_parts else [])
                        + pay_lines
                        + implicit_pay_lines
                    )
                elif implicit_pay_lines or pay_lines:
                    cost_body = [f"if chk==0 then return {chk_expr} end"] + implicit_pay_lines + pay_lines
                else:
                    cost_body = ["if chk==0 then return true end"]
                extra_funcs.append(
                    f"function {cost_fn}(e,tp,eg,ep,ev,re,r,rp,chk)\n"
                    + "\n".join(_indent(cost_body))
                    + "\nend"
                )

        # Inspect non-targeting matching group in eff.targets if present
        all_matching_info: tuple[str, str, str, str] | None = None
        for tstep in eff.targets:
            if _norm_bid(tstep["block_id"]) == "builtin:target_all_matching":
                tblk = _resolve_block(tstep["block_id"], registry, derived_map)
                tparams = _step_params(tstep, tblk, port_exprs)
                flt, takes_tp = filter_emitter.resolve_filter_ref(tparams, default="aux.TRUE")
                ls = str(tparams.get("location_self", "LOCATION_ONFIELD"))
                lo = str(tparams.get("location_opp", "LOCATION_ONFIELD"))
                extra = ",tp" if takes_tp else ""
                all_matching_info = (flt, ls, lo, extra)
                break

        # Operations first so helper filters (e.g., s.e1_thfilter) are known before target emission
        op_helper_funcs: list[str] = []
        op_lines: list[str] = []
        filter_counter = [0]
        desc_base = (eff.description_index or 0) + 1
        desc_counter = [desc_base]
        op_var_counter = [0]
        for op_i, op_step in enumerate(op_steps_filtered):
            op_lines.extend(
                _emit_step_lines(
                    op_step,
                    eid,
                    registry,
                    derived_map,
                    value_exprs,
                    port_exprs,
                    filter_emitter,
                    op_helper_funcs,
                    filter_counter,
                    desc_counter,
                    conj_counter,
                    has_target_step,
                    all_matching_info,
                    var_counter=op_var_counter,
                    default_owner="e:GetHandler()",
                    helper_sig_args=helper_sig_args,
                    is_last=(op_i == len(op_steps_filtered) - 1),
                )
            )

        # Target function
        need_tg = (
            bool(eff.targets)
            or bool(chain_limit_steps)
            or (bool(op_steps_filtered) and eff.category != "continuous")
        )
        if need_tg:
            direct_tg = (
                _render_direct_setter_expr(
                    eff.targets[0],
                    ("Fusion.", "Ritual.", "Synchro.", "Xyz.", "Link.", "Pendulum.", "aux.", "Target.", "s."),
                )
                if len(eff.targets) == 1
                else ""
            )
            if direct_tg:
                init_body.append(f"{eid}:SetTarget({direct_tg})")
            else:
                tg_fn = f"s.{eid}_tg"
                init_body.append(f"{eid}:SetTarget({tg_fn})")
                tg_chk0: list[str] = []
                tg_body: list[str] = []
                tg_var_counter = [0]
                tg_filter_counter = [0]
                tg_desc_counter = [1]
                has_explicit_target_blocks = any(
                    _norm_bid(st["block_id"]) in _EXPLICIT_TARGET_BLOCKS
                    or _norm_bid(st["block_id"]) not in (
                        _TARGET_SELECT_BLOCKS
                        | {"builtin:target_all_matching", "builtin:chain_limit_neither_respond", "builtin:psct_fallback", "builtin:raw_lua"}
                    )
                    for st in eff.targets
                )
                all_raw_tg = bool(eff.targets) and all(
                    _norm_bid(st["block_id"]) == "builtin:raw_lua" for st in eff.targets
                )

                for t_i, tstep in enumerate(eff.targets):
                    tbid = _norm_bid(tstep["block_id"])
                    tblk = _resolve_block(tstep["block_id"], registry, derived_map)
                    tparams = _step_params(tstep, tblk, port_exprs)
                    traw = tstep.get("params", {}) or {}
                    if tbid == "builtin:raw_lua":
                        code = str(tparams.get("code", "")).strip()
                        if code:
                            tg_body.extend(code.splitlines())
                    elif tbid == "builtin:psct_fallback":
                        tg_body.append(_psct_fallback_comment(tparams))
                    elif tbid in _TARGET_SELECT_BLOCKS:
                        ls = tparams.get("location_self", "0")
                        lo = tparams.get("location_opp", "LOCATION_ONFIELD")
                        mn = tparams.get("min_count", 1)
                        mx = tparams.get("max_count", 1)
                        cat = tparams.get("category", "CATEGORY_DESTROY")
                        default_flt = "Card.IsFaceup" if tbid == "builtin:target_select_banished" else "aux.TRUE"
                        flt, _ = filter_emitter.resolve_filter_ref(tparams, default=default_flt)
                        ex_arg = "e:GetHandler()" if tparams.get("exclude_self") else "nil"
                        extra = filter_emitter.extra_args(flt, helper_sig_args)
                        if cat == "CATEGORY_SPECIAL_SUMMON":
                            tg_chk0.append(
                                f"Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and Duel.IsExistingTarget({flt},tp,{ls},{lo},{mn},{ex_arg}{extra})"
                            )
                        else:
                            tg_chk0.append(f"Duel.IsExistingTarget({flt},tp,{ls},{lo},{mn},{ex_arg}{extra})")
                        tg_body.append("Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TARGET)")
                        tg_body.append(f"local g=Duel.SelectTarget(tp,{flt},tp,{ls},{lo},{mn},{mx},{ex_arg}{extra})")
                        tg_body.append(f"Duel.SetOperationInfo(0,{cat},g,#g,0,0)")
                    elif tbid == "builtin:target_all_matching":
                        ls = tparams.get("location_self", "LOCATION_ONFIELD")
                        lo = tparams.get("location_opp", "LOCATION_ONFIELD")
                        cat = tparams.get("category", "CATEGORY_DESTROY")
                        flt, takes_tp = filter_emitter.resolve_filter_ref(tparams, default="aux.TRUE")
                        extra = ",tp" if takes_tp else ""
                        tg_chk0.append(f"Duel.IsExistingMatchingCard({flt},tp,{ls},{lo},1,nil{extra})")
                        tg_body.append(f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil{extra})")
                        tg_body.append(f"Duel.SetOperationInfo(0,{cat},g,#g,0,0)")
                    elif tbid == "builtin:target_select_cards":
                        chkc_e = str(tparams.get("chkc_expr", "") or "").strip()
                        chk0_e = str(tparams.get("chk0_expr", "") or "").strip()
                        pl = _lua_val(tparams.get("player"), "tp")
                        raw_lp = tparams.get("loc_player")
                        loc_pl = _lua_val(raw_lp, pl) if str(raw_lp or "").strip() not in ("", "nil", "None") else pl
                        ls = _lua_val(tparams.get("loc_self"), "0")
                        lo = _lua_val(tparams.get("loc_opp"), "LOCATION_ONFIELD")
                        mn = _lua_val(tparams.get("min_count"), "1")
                        mx = _lua_val(tparams.get("max_count"), "1")
                        ex = _lua_val(tparams.get("exclude"), "nil")
                        hmsg = str(tparams.get("hint_msg", "") or "").strip()
                        vname = str(tparams.get("var_name", "g") or "").strip()
                        is_loc = bool(tparams.get("is_local", True))
                        assign = (f"local {vname}=" if is_loc else f"{vname}=") if vname else ""
                        flt, _ = filter_emitter.resolve_filter_ref(tparams, default="aux.TRUE")
                        ea = _comma_prefix(str(tparams.get("extra_args", "") or "")) if "extra_args" in traw else filter_emitter.extra_args(flt, helper_sig_args)
                        if chkc_e not in ("", "nil", "None"):
                            tg_body.append(f"if chkc then return {chkc_e} end")
                        if chk0_e not in ("", "nil", "None"):
                            if "IsExistingTarget" in chk0_e:
                                tg_body.append(f"if chk==0 then return {chk0_e} end")
                            elif chk0_e == "true":
                                tg_body.append(f"if chk==0 then return Duel.IsExistingTarget({flt},{loc_pl},{ls},{lo},{mn},{ex}{ea}) end")
                            else:
                                tg_body.append(f"if chk==0 then return {chk0_e} and Duel.IsExistingTarget({flt},{loc_pl},{ls},{lo},{mn},{ex}{ea}) end")
                        if hmsg not in ("", "0", "nil", "None"):
                            tg_body.append(f"Duel.Hint(HINT_SELECTMSG,{pl},{hmsg})")
                        tg_body.append(f"{assign}Duel.SelectTarget({pl},{flt},{loc_pl},{ls},{lo},{mn},{mx},{ex}{ea})")
                    elif tbid == "builtin:target_check_requirement":
                        chkc_e = str(tparams.get("chkc_expr", "") or "").strip()
                        chk0_e = str(tparams.get("check_expr", "") or "").strip()
                        if chkc_e not in ("", "nil", "None"):
                            tg_body.append(f"if chkc then return {chkc_e} end")
                        if chk0_e not in ("", "nil", "None"):
                            tg_body.append(f"if chk==0 then return {chk0_e} end")
                    elif tbid == "builtin:target_operation_info":
                        poss = bool(tparams.get("possible", False))
                        cidx = _lua_val(tparams.get("chain_index"), "0")
                        cat = _lua_val(tparams.get("category"), "CATEGORY_DESTROY")
                        tgs = _lua_val(tparams.get("targets_expr"), "g")
                        cnt = _lua_val(tparams.get("count_expr"), "#g")
                        pl = _lua_val(tparams.get("player_expr"), "0")
                        loc = _lua_val(tparams.get("location_expr"), "0")
                        fn_oi = "Duel.SetPossibleOperationInfo" if poss else "Duel.SetOperationInfo"
                        tg_body.append(f"{fn_oi}({cidx},{cat},{tgs},{cnt},{pl},{loc})")
                    elif tbid == "builtin:target_player_param":
                        mode = str(tparams.get("mode", "target_player") or "target_player").strip()
                        val_e = _lua_val(tparams.get("value_expr"), "tp")
                        tg_body.append(f"Duel.SetTargetParam({val_e})" if mode == "target_param" else f"Duel.SetTargetPlayer({val_e})")
                    elif tbid == "builtin:target_chain_limit":
                        lim_e = _lua_val(tparams.get("limit_expr"), "aux.FALSE")
                        till = bool(tparams.get("till_chain_end", False))
                        tg_body.append(f"Duel.SetChainLimitTillChainEnd({lim_e})" if till else f"Duel.SetChainLimit({lim_e})")
                    elif tbid == "builtin:chain_limit_neither_respond":
                        pass
                    else:
                        tg_body.extend(
                            _emit_step_lines(
                                tstep,
                                eid,
                                registry,
                                derived_map,
                                value_exprs,
                                port_exprs,
                                filter_emitter,
                                extra_funcs,
                                tg_filter_counter,
                                tg_desc_counter,
                                conj_counter,
                                has_target_step,
                                all_matching_info,
                                var_counter=tg_var_counter,
                                default_owner="e:GetHandler()",
                                helper_sig_args=helper_sig_args,
                                is_last=(t_i == len(eff.targets) - 1),
                            )
                        )

                for cl_params in chain_limit_steps:
                    lfn = cl_params.get("limit_fn", "aux.FALSE")
                    tg_body.append(f"Duel.SetChainLimit({lfn})")

                if all_raw_tg:
                    tg_lines = tg_body
                else:
                    if not has_explicit_target_blocks:
                        first_th_fn = f"s.{eid}_thfilter"
                        for op_step in op_steps_filtered:
                            cks, ifs = _step_target_info(
                                op_step, eid, registry, derived_map, port_exprs,
                                filter_emitter, first_th_fn, has_target_step,
                            )
                            tg_chk0.extend(cks)
                            tg_body.extend(ifs)
                    if any("chk==0" in ln for ln in tg_body):
                        tg_lines = tg_body
                    else:
                        chk_expr = " and ".join(tg_chk0) if tg_chk0 else "true"
                        tg_lines = [f"if chk==0 then return {chk_expr} end"] + tg_body

                has_chkc_ref = has_target_step or any(re.search(r"\bchkc\b", ln) for ln in tg_lines)
                tg_sig = (
                    f"function {tg_fn}(e,tp,eg,ep,ev,re,r,rp,chk,chkc)"
                    if has_chkc_ref
                    else f"function {tg_fn}(e,tp,eg,ep,ev,re,r,rp,chk)"
                )
                extra_funcs.append(
                    f"{tg_sig}\n" + "\n".join(_indent(tg_lines)) + "\nend"
                )

        for fn_code in op_helper_funcs:
            fn_sig = fn_code.splitlines()[0]
            if fn_sig not in seen_helper_fns:
                seen_helper_fns.add(fn_sig)
                extra_funcs.append(fn_code)

        direct_op = (
            _render_direct_setter_expr(
                op_steps_filtered[0],
                ("Fusion.", "Ritual.", "Synchro.", "Xyz.", "Link.", "Pendulum.", "aux.", "Operation."),
            )
            if len(op_steps_filtered) == 1
            else ""
        )
        if direct_op:
            init_body.append(f"{eid}:SetOperation({direct_op})")
        elif op_lines:
            op_fn = f"s.{eid}_op"
            init_body.append(f"{eid}:SetOperation({op_fn})")
            extra_funcs.append(
                f"function {op_fn}(e,tp,eg,ep,ev,re,r,rp)\n"
                + "\n".join(_indent(op_lines))
                + "\nend"
            )

        init_body.append(f"c:RegisterEffect({eid})")

    for fn_code in filter_emitter.funcs:
        fn_sig = fn_code.splitlines()[0]
        if fn_sig not in seen_helper_fns:
            seen_helper_fns.add(fn_sig)
            extra_funcs.append(fn_code)

    lines.append("function s.initial_effect(c)")
    lines.extend(_indent(init_body))
    lines.append("end")
    for fn in extra_funcs:
        lines.append("")
        lines.append(fn)

    return "\n".join(lines) + "\n", derived_blocks
