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
    "builtin:act_destroy_targets": ("CATEGORY_DESTROY",),
    "builtin:act_banish_targets": ("CATEGORY_REMOVE",),
    "builtin:act_send_to_gy": ("CATEGORY_TOGRAVE",),
    "builtin:act_add_counter": ("CATEGORY_COUNTER",),
    "builtin:act_apply_atk_boost": ("CATEGORY_ATKCHANGE",),
}

_SAFE_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]")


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


def _format_lua_template(template: str, params: dict[str, Any]) -> str:
    lua_params = {
        k: ("true" if v is True else "false" if v is False else v)
        for k, v in params.items()
    }
    try:
        return template.format(**lua_params)
    except KeyError:
        return template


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


def _build_value_map(
    eff: EffectGraph,
    global_edges: list[Any],
    registry: BlockRegistry,
) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Resolve value nodes and data edges into Lua expressions."""
    nodes_by_id = {vn.node_id: vn for vn in eff.value_nodes}
    all_edges = list(eff.data_edges) + list(global_edges)
    incoming: dict[tuple[str, str], str] = {}

    # Topological / iterative resolution over value nodes (depth-bounded for safety).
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
            elif kind == "count_matching":
                flt = str(params.get("filter_expr", "Card.IsFaceup"))
                ls = str(params.get("location_self", "LOCATION_ONFIELD"))
                lo = str(params.get("location_opp", "0"))
                resolved[vn.node_id] = f"Duel.GetMatchingGroupCount({flt},tp,{ls},{lo},nil)"
            elif kind == "expr_higher_atk_than":
                lhs = str(params.get("lhs", "c:GetAttack()"))
                rhs = str(params.get("rhs", "2000"))
                resolved[vn.node_id] = f"({lhs}>{rhs})"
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
                params[to_port] = expr
    return params


def _collect_all_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for step in steps:
        out.append(step)
        for key in ("then_steps", "else_steps", "steps"):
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


def _build_filter_expr(params: dict[str, Any], ability_check: str) -> str:
    clauses: list[str] = []
    card_code = str(params.get("card_code", "") or "").strip()
    setcode = str(params.get("setcode", "") or "").strip()
    card_type = str(params.get("card_type", "") or "").strip()
    custom_filter = str(params.get("filter_expr", "") or "").strip()

    if custom_filter:
        clauses.append(custom_filter)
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
    return " and ".join(clauses) if clauses else "true"


def _render_condition_expr(
    step: dict[str, Any],
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    value_exprs: dict[str, str],
    port_exprs: dict[tuple[str, str], str],
) -> str:
    bid = step.get("block_id", "")
    blk = _resolve_block(bid, registry, derived_map)
    params = _step_params(step, blk, port_exprs)

    if bid in ("builtin:cond_control_name", "cond_control_name"):
        code = params.get("card_code", "0")
        expr = f"Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsCode,{code}),tp,LOCATION_ONFIELD,0,1,nil)"
        return f"not {expr}" if params.get("negate") else expr
    if bid in ("builtin:cond_phase_main", "cond_phase_main"):
        return "Duel.IsMainPhase()"
    if bid in ("builtin:cond_opponent_controls_more", "cond_opponent_controls_more"):
        return "Duel.GetFieldGroupCount(tp,0,LOCATION_MZONE)>Duel.GetFieldGroupCount(tp,LOCATION_MZONE,0)"
    if bid in ("builtin:cond_lp_below", "cond_lp_below"):
        return f"Duel.GetLP(tp)<{params.get('lp', 4000)}"
    if bid in ("builtin:cond_turn_player", "cond_turn_player"):
        return f"Duel.GetTurnPlayer()=={params.get('owner', 'tp')}"
    if bid in ("builtin:cond_custom_lua", "cond_custom_lua", "builtin:raw_lua", "raw_lua"):
        return str(params.get("code", "true")).strip() or "true"
    if bid in ("builtin:expr_higher_atk_than", "expr_higher_atk_than"):
        lhs = params.get("lhs", "c:GetAttack()")
        rhs = params.get("rhs", "2000")
        return f"({lhs}>{rhs})"

    nid = step.get("node_id")
    if isinstance(nid, str) and nid in value_exprs:
        return value_exprs[nid]
    if blk and blk.lua_template:
        return _format_lua_template(blk.lua_template, params)
    return "true"


def _emit_step_lines(
    step: dict[str, Any],
    eff_id: str,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    value_exprs: dict[str, str],
    port_exprs: dict[tuple[str, str], str],
    helper_funcs: list[str],
    counter: list[int],
    desc_counter: list[int],
    has_targets: bool,
) -> list[str]:
    bid = step["block_id"]
    blk = _resolve_block(bid, registry, derived_map)
    params = _step_params(step, blk, port_exprs)

    if bid in ("builtin:raw_lua", "raw_lua"):
        code = str(params.get("code", "")).rstrip()
        return code.splitlines() if code else []

    if bid in ("builtin:act_draw_cards", "act_draw_cards"):
        player = params.get("player", "tp")
        count = params.get("count", 1)
        return [f"Duel.Draw({player},{count},REASON_EFFECT)"]

    if bid in ("builtin:act_damage_opponent", "act_damage_opponent"):
        player = params.get("player", "1-tp")
        amount = params.get("amount", 500)
        return [f"Duel.Damage({player},{amount},REASON_EFFECT)"]

    if bid in ("builtin:act_gain_lp", "act_gain_lp"):
        player = params.get("player", "tp")
        amount = params.get("amount", 1000)
        return [f"Duel.Recover({player},{amount},REASON_EFFECT)"]

    if bid in ("builtin:act_add_counter", "act_add_counter"):
        target = params.get("target", "e:GetHandler()")
        cid = params.get("counter_id", "0x1e00")
        cnt = params.get("count", 1)
        if target == "e:GetHandler()":
            return [
                "local c=e:GetHandler()",
                f"if c:IsRelateToEffect(e) and c:IsFaceup() then c:AddCounter({cid},{cnt}) end",
            ]
        return [f"{target}:AddCounter({cid},{cnt})"]

    if bid in ("builtin:act_apply_atk_boost", "act_apply_atk_boost"):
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

    if bid in ("builtin:act_search_deck_to_hand", "act_search_deck_to_hand"):
        loc = params.get("location", "LOCATION_DECK")
        count = params.get("count", 1)
        fn_name = str(params.get("filter_fn") or "")
        if not fn_name:
            counter[0] += 1
            fn_name = f"s.{eff_id}_thfilter" if counter[0] == 1 else f"s.{eff_id}_thfilter{counter[0]}"
            expr = _build_filter_expr(params, "c:IsAbleToHand()")
            helper_funcs.append(f"function {fn_name}(c)\n\treturn {expr}\nend")
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)",
            f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,{count},{count},nil)",
            "if #g>0 then",
            "\tDuel.SendtoHand(g,nil,REASON_EFFECT)",
            "\tDuel.ConfirmCards(1-tp,g)",
            "end",
        ]

    if bid in ("builtin:act_special_summon", "act_special_summon"):
        loc = params.get("location", "LOCATION_HAND|LOCATION_GRAVE")
        count = params.get("count", 1)
        ignore_cond = _lua_bool(params.get("ignore_cond", False))
        counter[0] += 1
        fn_name = f"s.{eff_id}_spfilter" if counter[0] == 1 else f"s.{eff_id}_spfilter{counter[0]}"
        expr = _build_filter_expr(params, f"c:IsCanBeSpecialSummoned(e,0,tp,{ignore_cond},false)")
        helper_funcs.append(f"function {fn_name}(c,e,tp)\n\treturn {expr}\nend")
        return [
            f"if Duel.GetLocationCount(tp,LOCATION_MZONE)<={0} then return end",
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)",
            f"local g=Duel.SelectMatchingCard(tp,{fn_name},tp,{loc},0,{count},{count},nil,e,tp)",
            "if #g>0 then",
            f"\tDuel.SpecialSummon(g,0,tp,tp,{ignore_cond},false,POS_FACEUP)",
            "end",
        ]

    if bid in ("builtin:act_destroy_targets", "act_destroy_targets"):
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                "if #tg>0 then Duel.Destroy(tg,REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD")
        cnt = params.get("count", 1)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_DESTROY)",
            f"local g=Duel.SelectMatchingCard(tp,aux.TRUE,tp,{ls},{lo},{cnt},{cnt},nil)",
            "if #g>0 then Duel.Destroy(g,REASON_EFFECT) end",
        ]

    if bid in ("builtin:act_banish_targets", "act_banish_targets"):
        pos = params.get("position", "POS_FACEUP")
        if has_targets:
            return [
                "local tg=Duel.GetTargetCards(e)",
                f"if #tg>0 then Duel.Remove(tg,{pos},REASON_EFFECT) end",
            ]
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD|LOCATION_GRAVE")
        cnt = params.get("count", 1)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)",
            f"local g=Duel.SelectMatchingCard(tp,Card.IsAbleToRemove,tp,{ls},{lo},{cnt},{cnt},nil)",
            f"if #g>0 then Duel.Remove(g,{pos},REASON_EFFECT) end",
        ]

    if bid in ("builtin:act_send_to_gy", "act_send_to_gy"):
        ls = params.get("location_self", "LOCATION_DECK")
        lo = params.get("location_opp", "0")
        cnt = params.get("count", 1)
        return [
            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TOGRAVE)",
            f"local g=Duel.SelectMatchingCard(tp,Card.IsAbleToGrave,tp,{ls},{lo},{cnt},{cnt},nil)",
            "if #g>0 then Duel.SendtoGrave(g,REASON_EFFECT) end",
        ]

    if bid in ("builtin:branch_if", "branch_if"):
        cs = step.get("condition_socket")
        if isinstance(cs, dict):
            cond_expr = _render_condition_expr(cs, registry, derived_map, value_exprs, port_exprs)
        elif ("condition_socket", ) in [(k[1],) for k in port_exprs if k[0] == step.get("node_id")]:
            cond_expr = port_exprs[(step["node_id"], "condition_socket")]
        else:
            cond_expr = str(params.get("condition", "true"))
        then_steps = step.get("then_steps")
        if then_steps is None and isinstance(step.get("branches"), dict):
            then_steps = step["branches"].get("then", [])
        else_steps = step.get("else_steps")
        if else_steps is None and isinstance(step.get("branches"), dict):
            else_steps = step["branches"].get("else", [])
        lines = [f"if {cond_expr} then"]
        for sub in then_steps or []:
            lines.extend(
                _indent(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs, helper_funcs, counter, desc_counter, has_targets
                    )
                )
            )
        if else_steps:
            lines.append("else")
            for sub in else_steps:
                lines.extend(
                    _indent(
                        _emit_step_lines(
                            sub, eff_id, registry, derived_map, value_exprs, port_exprs, helper_funcs, counter, desc_counter, has_targets
                        )
                    )
                )
        lines.append("end")
        return lines

    if bid in ("builtin:player_choice", "player_choice"):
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
            for sub in option_specs[0][1]:
                out.extend(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs, helper_funcs, counter, desc_counter, has_targets
                    )
                )
            return out

        prompt_args = ",".join(f"aux.Stringid(id,{pidx})" for pidx, _ in option_specs)
        lines = [f"local op=Duel.SelectOption(tp,{prompt_args})"]
        for idx, (_pidx, sub_steps) in enumerate(option_specs):
            kw = "if" if idx == 0 else "elseif"
            lines.append(f"{kw} op=={idx} then")
            for sub in sub_steps:
                lines.extend(
                    _indent(
                        _emit_step_lines(
                            sub, eff_id, registry, derived_map, value_exprs, port_exprs, helper_funcs, counter, desc_counter, has_targets
                        )
                    )
                )
        lines.append("end")
        return lines

    if bid in ("builtin:for_each_matching", "for_each_matching"):
        ls = params.get("location_self", "LOCATION_MZONE")
        lo = params.get("location_opp", "0")
        flt = params.get("filter_expr", "Card.IsFaceup")
        body_steps = step.get("steps") or (step.get("branches", {}).get("body", []) if isinstance(step.get("branches"), dict) else [])
        lines = [
            f"local g=Duel.GetMatchingGroup({flt},tp,{ls},{lo},nil)",
            "for tc in aux.Next(g) do",
        ]
        for sub in body_steps:
            lines.extend(
                _indent(
                    _emit_step_lines(
                        sub, eff_id, registry, derived_map, value_exprs, port_exprs, helper_funcs, counter, desc_counter, has_targets
                    )
                )
            )
        lines.append("end")
        return lines

    if blk and blk.lua_template:
        return _format_lua_template(blk.lua_template, params).splitlines()

    return []


def _step_target_info(
    step: dict[str, Any],
    eff_id: str,
    registry: BlockRegistry,
    derived_map: dict[str, dict[str, Any]],
    port_exprs: dict[tuple[str, str], str],
    filter_hint: str,
) -> tuple[list[str], list[str]]:
    """Return (chk0_checks, op_info_lines) for an unconditional step."""
    bid = step["block_id"]
    blk = _resolve_block(bid, registry, derived_map)
    params = _step_params(step, blk, port_exprs)
    checks: list[str] = []
    infos: list[str] = []

    if bid in ("builtin:act_search_deck_to_hand", "act_search_deck_to_hand"):
        loc = params.get("location", "LOCATION_DECK")
        cnt = params.get("count", 1)
        fn_name = str(params.get("filter_fn") or filter_hint or f"s.{eff_id}_thfilter")
        checks.append(f"Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,{cnt},nil)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,{cnt},tp,{loc})")
    elif bid in ("builtin:act_special_summon", "act_special_summon"):
        loc = params.get("location", "LOCATION_HAND|LOCATION_GRAVE")
        cnt = params.get("count", 1)
        fn_name = f"s.{eff_id}_spfilter"
        checks.append(f"Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and Duel.IsExistingMatchingCard({fn_name},tp,{loc},0,{cnt},nil,e,tp)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,{cnt},tp,{loc})")
    elif bid in ("builtin:act_draw_cards", "act_draw_cards"):
        player = params.get("player", "tp")
        cnt = params.get("count", 1)
        checks.append(f"Duel.IsPlayerCanDraw({player},{cnt})")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DRAW,nil,0,{player},{cnt})")
    elif bid in ("builtin:act_damage_opponent", "act_damage_opponent"):
        player = params.get("player", "1-tp")
        amount = params.get("amount", 500)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DAMAGE,nil,0,{player},{amount})")
    elif bid in ("builtin:act_gain_lp", "act_gain_lp"):
        player = params.get("player", "tp")
        amount = params.get("amount", 1000)
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_RECOVER,nil,0,{player},{amount})")
    elif bid in ("builtin:act_destroy_targets", "act_destroy_targets"):
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD")
        cnt = params.get("count", 1)
        checks.append(f"Duel.IsExistingMatchingCard(aux.TRUE,tp,{ls},{lo},{cnt},nil)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_DESTROY,nil,{cnt},0,0)")
    elif bid in ("builtin:act_banish_targets", "act_banish_targets"):
        ls = params.get("location_self", "0")
        lo = params.get("location_opp", "LOCATION_ONFIELD|LOCATION_GRAVE")
        cnt = params.get("count", 1)
        checks.append(f"Duel.IsExistingMatchingCard(Card.IsAbleToRemove,tp,{ls},{lo},{cnt},nil)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_REMOVE,nil,{cnt},0,0)")
    elif bid in ("builtin:act_send_to_gy", "act_send_to_gy"):
        ls = params.get("location_self", "LOCATION_DECK")
        lo = params.get("location_opp", "0")
        cnt = params.get("count", 1)
        checks.append(f"Duel.IsExistingMatchingCard(Card.IsAbleToGrave,tp,{ls},{lo},{cnt},nil)")
        infos.append(f"Duel.SetOperationInfo(0,CATEGORY_TOGRAVE,nil,{cnt},tp,{ls})")

    return checks, infos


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

    for idx, eff in enumerate(prog.effects):
        eid = _safe_id(eff.effect_id, f"e{idx + 1}")
        value_exprs, port_exprs = _build_value_map(eff, prog.edges, registry)

        # Preserve attached helper functions (e.g., complex filters parsed from hand-written Lua)
        for fn_name, fn_code in eff.helper_functions.items():
            if fn_name not in seen_helper_fns:
                seen_helper_fns.add(fn_name)
                extra_funcs.append(fn_code.strip())

        # Direct card-level custom mechanics (e.g. ROES.RegisterUndying / raw setup statements)
        if eff.category == "custom":
            if eff.raw_lua.strip() and not eff.operations:
                init_body.extend(eff.raw_lua.strip().splitlines())
                continue
            if eff.operations and all(
                op["block_id"] in ("builtin:raw_lua", "builtin:attack_pos_only")
                or (
                    (_rblk := _resolve_block(op["block_id"], registry, derived_map)) is not None
                    and _rblk.category in ("custom_mechanic", "modifier")
                )
                for op in eff.operations
            ):
                for op in eff.operations:
                    op_blk = _resolve_block(op["block_id"], registry, derived_map)
                    op_params = _step_params(op, op_blk, port_exprs)
                    if op["block_id"] == "builtin:raw_lua":
                        code = str(op_params.get("code", "")).strip()
                        if code:
                            init_body.extend(code.splitlines())
                    elif op_blk and op_blk.lua_template:
                        rendered = _format_lua_template(op_blk.lua_template, op_params)
                        init_body.extend(rendered.splitlines())
                continue

        if eff.raw_lua.strip() and not (
            eff.conditions or eff.costs or eff.targets or eff.operations
        ):
            init_body.extend(eff.raw_lua.strip().splitlines())
            continue

        # Standard Effect.CreateEffect(c) emission
        init_body.append(f"local {eid}=Effect.CreateEffect(c)")
        if eff.description_index is not None:
            init_body.append(f"{eid}:SetDescription(aux.Stringid(id,{eff.description_index}))")

        # Categories
        cats: list[str] = list(eff.category_flags)
        all_steps = _collect_all_steps(eff.targets) + _collect_all_steps(eff.operations)
        for st in all_steps:
            for cflag in _ACTION_CATEGORIES.get(st["block_id"], ()):
                if cflag not in cats:
                    cats.append(cflag)
            if st["block_id"] == "builtin:target_card":
                tcat = st.get("params", {}).get("category")
                if isinstance(tcat, str) and tcat and tcat not in cats:
                    cats.append(tcat)
        if cats:
            init_body.append(f"{eid}:SetCategory({'+'.join(cats)})")

        # Type / Code / Default Range
        props: list[str] = list(eff.property_flags)
        eff_range = eff.range
        ev_code = eff.event_code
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

        has_target_step = any(
            st["block_id"] in ("builtin:target_card", "target_card")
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

        if eff.opt == "soft":
            init_body.append(f"{eid}:SetCountLimit({eff.count})")
        elif eff.opt == "hard":
            if eff.description_index is not None and eff.description_index > 0:
                init_body.append(f"{eid}:SetCountLimit({eff.count},{{id,{eff.description_index}}})")
            else:
                init_body.append(f"{eid}:SetCountLimit({eff.count},id)")

        # Condition function
        if eff.conditions:
            con_fn = f"s.{eid}_con"
            init_body.append(f"{eid}:SetCondition({con_fn})")
            cond_exprs = [
                _render_condition_expr(cstep, registry, derived_map, value_exprs, port_exprs)
                for cstep in eff.conditions
            ]
            joined = " and ".join(f"({e})" if " or " in e else e for e in cond_exprs)
            extra_funcs.append(
                f"function {con_fn}(e,tp,eg,ep,ev,re,r,rp)\n\treturn {joined}\nend"
            )

        # Cost function
        if eff.costs:
            cost_fn = f"s.{eid}_cost"
            init_body.append(f"{eid}:SetCost({cost_fn})")
            chk0_parts: list[str] = []
            pay_lines: list[str] = []
            for cstep in eff.costs:
                cbid = cstep["block_id"]
                cblk = _resolve_block(cbid, registry, derived_map)
                cparams = _step_params(cstep, cblk, port_exprs)
                if cbid in ("builtin:cost_pay_lp", "cost_pay_lp"):
                    amt = cparams.get("amount", 1000)
                    chk0_parts.append(f"Duel.CheckLPCost(tp,{amt})")
                    pay_lines.append(f"Duel.PayLPCost(tp,{amt})")
                elif cbid in ("builtin:cost_discard", "cost_discard"):
                    cnt = cparams.get("count", 1)
                    chk0_parts.append(
                        f"Duel.IsExistingMatchingCard(Card.IsDiscardable,tp,LOCATION_HAND,0,{cnt},e:GetHandler())"
                    )
                    pay_lines.append(
                        f"Duel.DiscardHand(tp,Card.IsDiscardable,{cnt},{cnt},REASON_COST|REASON_DISCARD)"
                    )
                elif cbid in ("builtin:cost_tribute_self", "cost_tribute_self"):
                    chk0_parts.append("e:GetHandler():IsReleasable()")
                    pay_lines.append("Duel.Release(e:GetHandler(),REASON_COST)")
                elif cbid in ("builtin:cost_banish_self", "cost_banish_self"):
                    chk0_parts.append("e:GetHandler():IsAbleToRemoveAsCost()")
                    pay_lines.append("Duel.Remove(e:GetHandler(),POS_FACEUP,REASON_COST)")
                elif cbid in ("builtin:cost_banish_gy", "cost_banish_gy"):
                    cnt = cparams.get("count", 1)
                    flt = cparams.get("filter_expr", "Card.IsAbleToRemoveAsCost")
                    chk0_parts.append(
                        f"Duel.IsExistingMatchingCard({flt},tp,LOCATION_GRAVE,0,{cnt},nil)"
                    )
                    pay_lines.extend(
                        [
                            "Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)",
                            f"local g=Duel.SelectMatchingCard(tp,{flt},tp,LOCATION_GRAVE,0,{cnt},{cnt},nil)",
                            "Duel.Remove(g,POS_FACEUP,REASON_COST)",
                        ]
                    )
                elif cbid in ("builtin:raw_lua", "raw_lua"):
                    raw_c = str(cparams.get("code", "")).strip()
                    if raw_c:
                        pay_lines.extend(raw_c.splitlines())
                elif cblk and cblk.lua_template:
                    pay_lines.extend(_format_lua_template(cblk.lua_template, cparams).splitlines())
            if pay_lines and all("chk==0" not in ln for ln in pay_lines):
                chk_expr = " and ".join(chk0_parts) if chk0_parts else "true"
                cost_body = [f"if chk==0 then return {chk_expr} end"] + pay_lines
            else:
                cost_body = pay_lines or ["if chk==0 then return true end"]
            extra_funcs.append(
                f"function {cost_fn}(e,tp,eg,ep,ev,re,r,rp,chk)\n"
                + "\n".join(_indent(cost_body))
                + "\nend"
            )

        # Operations first so helper filters (e.g., s.e1_thfilter) are known before target emission
        op_helper_funcs: list[str] = []
        op_lines: list[str] = []
        filter_counter = [0]
        desc_base = (eff.description_index or 0) + 1
        desc_counter = [desc_base]
        for op_step in eff.operations:
            op_lines.extend(
                _emit_step_lines(
                    op_step,
                    eid,
                    registry,
                    derived_map,
                    value_exprs,
                    port_exprs,
                    op_helper_funcs,
                    filter_counter,
                    desc_counter,
                    has_target_step,
                )
            )

        # Target function
        need_tg = bool(eff.targets) or bool(eff.operations)
        if need_tg:
            tg_fn = f"s.{eid}_tg"
            init_body.append(f"{eid}:SetTarget({tg_fn})")
            tg_chk0: list[str] = []
            tg_body: list[str] = []
            raw_tg_override: list[str] = []

            for tstep in eff.targets:
                tbid = tstep["block_id"]
                tblk = _resolve_block(tbid, registry, derived_map)
                tparams = _step_params(tstep, tblk, port_exprs)
                if tbid in ("builtin:raw_lua", "raw_lua"):
                    code = str(tparams.get("code", "")).strip()
                    if code:
                        raw_tg_override.extend(code.splitlines())
                elif tbid in ("builtin:target_card", "target_card"):
                    ls = tparams.get("location_self", "0")
                    lo = tparams.get("location_opp", "LOCATION_ONFIELD")
                    mn = tparams.get("min_count", 1)
                    mx = tparams.get("max_count", 1)
                    cat = tparams.get("category", "CATEGORY_DESTROY")
                    tg_chk0.append(f"Duel.IsExistingTarget(aux.TRUE,tp,{ls},{lo},{mn},nil)")
                    tg_body.append("Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TARGET)")
                    tg_body.append(f"local g=Duel.SelectTarget(tp,aux.TRUE,tp,{ls},{lo},{mn},{mx},nil)")
                    tg_body.append(f"Duel.SetOperationInfo(0,{cat},g,#g,0,0)")

            if raw_tg_override:
                tg_lines = raw_tg_override
            else:
                first_th_fn = f"s.{eid}_thfilter"
                for op_step in eff.operations:
                    cks, ifs = _step_target_info(
                        op_step, eid, registry, derived_map, port_exprs, first_th_fn
                    )
                    tg_chk0.extend(cks)
                    tg_body.extend(ifs)
                chk_expr = " and ".join(tg_chk0) if tg_chk0 else "true"
                tg_lines = [f"if chk==0 then return {chk_expr} end"] + tg_body

            extra_funcs.append(
                f"function {tg_fn}(e,tp,eg,ep,ev,re,r,rp,chk)\n"
                + "\n".join(_indent(tg_lines))
                + "\nend"
            )

        for fn_code in op_helper_funcs:
            fn_sig = fn_code.splitlines()[0]
            if fn_sig not in seen_helper_fns:
                seen_helper_fns.add(fn_sig)
                extra_funcs.append(fn_code)

        if op_lines:
            op_fn = f"s.{eid}_op"
            init_body.append(f"{eid}:SetOperation({op_fn})")
            extra_funcs.append(
                f"function {op_fn}(e,tp,eg,ep,ev,re,r,rp)\n"
                + "\n".join(_indent(op_lines))
                + "\nend"
            )

        init_body.append(f"c:RegisterEffect({eid})")

    lines.append("function s.initial_effect(c)")
    lines.extend(_indent(init_body))
    lines.append("end")
    for fn in extra_funcs:
        lines.append("")
        lines.append(fn)

    return "\n".join(lines) + "\n", derived_blocks
