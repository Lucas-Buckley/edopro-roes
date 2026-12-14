"""Hybrid Scratch + node-graph program model for EDOPro Custom Studio."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PROGRAM_SCHEMA_VERSION = 1

EFFECT_CATEGORIES = (
    "ignition",
    "trigger_o",
    "trigger_f",
    "quick",
    "activate_spell",
    "activate_trap",
    "pendulum_ignition",
    "continuous",
    "custom",
)

OPT_MODES = ("none", "soft", "hard")

PSCT_CONJUNCTIONS = ("", "and_if_you_do", "then", "also", "also_after_that")

PSCT_FALLBACK_LANES = (
    "conditions",
    "costs",
    "targets",
    "operations",
    "triggers",
    "modifiers",
    "general",
)

FILTER_COMBINATORS = ("and", "or", "not")

VALUE_NODE_KINDS = (
    "atk_of_card",
    "count_matching",
    "setcode_ref",
    "constant",
    "expr_card_atk",
    "expr_higher_atk_than",
    "expr_count_matching",
    "expr_multiply",
    "expr_card_level",
    "expr_card_def",
    "expr_lp_diff",
    "filter_pipeline",
    "filter_is_type",
    "filter_is_setcode",
    "filter_level_range",
    "filter_atk_compare",
    "filter_boolean_combine",
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class FilterPipelineSpec:
    """Composable multi-clause card filter specification."""

    location: str = ""
    controller: str = ""
    card_type: str = ""
    subtype: str = ""
    attribute: str = ""
    race: str = ""
    setcode: str | int = ""
    exact_code: str | int = ""
    mentions_name: str | int = ""
    min_level: int | None = None
    max_level: int | None = None
    min_atk: int | None = None
    max_atk: int | None = None
    min_def: int | None = None
    max_def: int | None = None
    position: str = ""
    has_counter: str | int = ""
    summoned_this_turn: bool | None = None
    combinator: str = "and"
    clauses: list[FilterPipelineSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"combinator": self.combinator}
        for key in (
            "location",
            "controller",
            "card_type",
            "subtype",
            "attribute",
            "race",
            "setcode",
            "exact_code",
            "mentions_name",
            "position",
            "has_counter",
        ):
            val = getattr(self, key)
            if val != "" and val is not None:
                out[key] = val
        for key in (
            "min_level",
            "max_level",
            "min_atk",
            "max_atk",
            "min_def",
            "max_def",
            "summoned_this_turn",
        ):
            val = getattr(self, key)
            if val is not None:
                out[key] = val
        if self.clauses:
            out["clauses"] = [c.to_dict() for c in self.clauses]
        return out

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        ctx: str = "filter_pipeline",
    ) -> FilterPipelineSpec:
        if not isinstance(raw, dict):
            raise ValueError(f"{ctx} must be a dict")

        combinator = raw.get("combinator", "and")
        if not isinstance(combinator, str) or combinator not in FILTER_COMBINATORS:
            raise ValueError(
                f"{ctx}.combinator must be one of {FILTER_COMBINATORS}, got {combinator!r}"
            )

        str_vals: dict[str, str] = {}
        for key in (
            "location",
            "controller",
            "card_type",
            "subtype",
            "attribute",
            "race",
            "position",
        ):
            val = raw.get(key, "")
            if val is None:
                val = ""
            if not isinstance(val, str):
                raise ValueError(f"{ctx}.{key} must be a string")
            str_vals[key] = val.strip()

        code_vals: dict[str, str | int] = {}
        for key in ("setcode", "exact_code", "mentions_name", "has_counter"):
            val = raw.get(key, "")
            if val is None:
                val = ""
            if isinstance(val, str):
                code_vals[key] = val.strip()
            elif _is_strict_int(val):
                code_vals[key] = val
            else:
                raise ValueError(f"{ctx}.{key} must be a string or int")

        bound_vals: dict[str, int | None] = {}
        for key in (
            "min_level",
            "max_level",
            "min_atk",
            "max_atk",
            "min_def",
            "max_def",
        ):
            val = raw.get(key)
            if val is not None:
                if not _is_strict_int(val) or val < 0:
                    raise ValueError(f"{ctx}.{key} must be a non-negative int or None")
            bound_vals[key] = val

        for lo_key, hi_key in (
            ("min_level", "max_level"),
            ("min_atk", "max_atk"),
            ("min_def", "max_def"),
        ):
            lo = bound_vals[lo_key]
            hi = bound_vals[hi_key]
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"{ctx}.{lo_key} ({lo}) cannot exceed {hi_key} ({hi})")

        summoned_this_turn = raw.get("summoned_this_turn")
        if summoned_this_turn is not None and not isinstance(summoned_this_turn, bool):
            raise ValueError(f"{ctx}.summoned_this_turn must be a bool or None")

        raw_clauses = raw.get("clauses", [])
        if raw_clauses is None:
            raw_clauses = []
        if not isinstance(raw_clauses, list):
            raise ValueError(f"{ctx}.clauses must be a list")
        clauses: list[FilterPipelineSpec] = []
        for idx, item in enumerate(raw_clauses):
            if isinstance(item, FilterPipelineSpec):
                clauses.append(item)
            elif isinstance(item, dict):
                clauses.append(cls.from_dict(item, ctx=f"{ctx}.clauses[{idx}]"))
            else:
                raise ValueError(f"{ctx}.clauses[{idx}] must be a dict")

        return cls(
            location=str_vals["location"],
            controller=str_vals["controller"],
            card_type=str_vals["card_type"],
            subtype=str_vals["subtype"],
            attribute=str_vals["attribute"],
            race=str_vals["race"],
            setcode=code_vals["setcode"],
            exact_code=code_vals["exact_code"],
            mentions_name=code_vals["mentions_name"],
            min_level=bound_vals["min_level"],
            max_level=bound_vals["max_level"],
            min_atk=bound_vals["min_atk"],
            max_atk=bound_vals["max_atk"],
            min_def=bound_vals["min_def"],
            max_def=bound_vals["max_def"],
            position=str_vals["position"],
            has_counter=code_vals["has_counter"],
            summoned_this_turn=summoned_this_turn,
            combinator=combinator,
            clauses=clauses,
        )


def normalize_filter_pipeline(
    raw: FilterPipelineSpec | dict[str, Any],
    ctx: str = "filter_pipeline",
) -> dict[str, Any]:
    """Validate and normalize a composable filter pipeline into a JSON-ready dict."""
    if isinstance(raw, FilterPipelineSpec):
        return FilterPipelineSpec.from_dict(raw.to_dict(), ctx=ctx).to_dict()
    return FilterPipelineSpec.from_dict(raw, ctx=ctx).to_dict()


def _normalize_psct_highlights(raw: Any, ctx: str) -> list[dict[str, Any]]:
    """Validate and normalize PSCT fallback highlight span metadata."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{ctx}.psct_fallback_highlights must be a list")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"{ctx}.psct_fallback_highlights[{idx}] must be a dict")
        norm = dict(item)
        for start_key, end_key in (
            ("start", "end"),
            ("byte_start", "byte_end"),
            ("char_start", "char_end"),
        ):
            s_val = norm.get(start_key)
            e_val = norm.get(end_key)
            if s_val is not None and (not _is_strict_int(s_val) or s_val < 0):
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].{start_key} must be a non-negative int"
                )
            if e_val is not None and (not _is_strict_int(e_val) or e_val < 0):
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].{end_key} must be a non-negative int"
                )
            if s_val is not None and e_val is not None and e_val < s_val:
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].{end_key} must be >= {start_key}"
                )
        if "lane" in norm and norm["lane"] is not None:
            if not isinstance(norm["lane"], str):
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].lane must be a string"
                )
            lane = norm["lane"].strip()
            if lane and lane not in PSCT_FALLBACK_LANES:
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].lane must be one of {PSCT_FALLBACK_LANES}, got {lane!r}"
                )
            norm["lane"] = lane
        for text_key in ("note", "reason", "text"):
            if text_key in norm and norm[text_key] is not None and not isinstance(norm[text_key], str):
                raise ValueError(
                    f"{ctx}.psct_fallback_highlights[{idx}].{text_key} must be a string"
                )
        out.append(norm)
    return out


def _validate_psct_fallback_params(params: dict[str, Any], ctx: str) -> None:
    """Validate parameter fields for a `builtin:psct_fallback` step."""
    if "text" in params and params["text"] is not None and not isinstance(params["text"], str):
        raise ValueError(f"{ctx}.params.text must be a string")
    if "reason" in params and params["reason"] is not None and not isinstance(params["reason"], str):
        raise ValueError(f"{ctx}.params.reason must be a string")
    if "lane" in params and params["lane"] is not None:
        if not isinstance(params["lane"], str):
            raise ValueError(f"{ctx}.params.lane must be a string")
        lane = params["lane"].strip()
        if lane and lane not in PSCT_FALLBACK_LANES:
            raise ValueError(
                f"{ctx}.params.lane must be one of {PSCT_FALLBACK_LANES}, got {lane!r}"
            )
    for sug_key in ("suggested_categories", "suggested"):
        if sug_key in params and params[sug_key] is not None:
            sval = params[sug_key]
            if not isinstance(sval, list) or not all(isinstance(x, str) for x in sval):
                raise ValueError(f"{ctx}.params.{sug_key} must be a list of strings")


@dataclass
class DataEdge:
    """Directed data connection from an output port to an input port."""

    from_node: str
    from_port: str
    to_node: str
    to_port: str

    def to_dict(self) -> dict[str, str]:
        return {
            "from_node": self.from_node,
            "from_port": self.from_port,
            "to_node": self.to_node,
            "to_port": self.to_port,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DataEdge:
        if not isinstance(raw, dict):
            raise ValueError("DataEdge must be a dict")
        for key in ("from_node", "from_port", "to_node", "to_port"):
            val = raw.get(key)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"DataEdge.{key} must be a non-empty string")
        return cls(
            from_node=raw["from_node"].strip(),
            from_port=raw["from_port"].strip(),
            to_node=raw["to_node"].strip(),
            to_port=raw["to_port"].strip(),
        )


@dataclass
class ValueNode:
    """Expression / value producer node inside an effect graph."""

    node_id: str
    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    block_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "node_id": self.node_id,
            "kind": self.kind,
            "params": dict(self.params),
        }
        if self.block_id:
            out["block_id"] = self.block_id
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ValueNode:
        if not isinstance(raw, dict):
            raise ValueError("ValueNode must be a dict")
        node_id = raw.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("ValueNode.node_id must be a non-empty string")
        kind = raw.get("kind") or raw.get("block_id", "")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("ValueNode.kind must be a non-empty string")
        params = raw.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("ValueNode.params must be a dict")
        norm_params = dict(params)
        norm_kind = kind.strip()
        if norm_kind in ("filter_pipeline", "builtin:filter_pipeline"):
            norm_params = normalize_filter_pipeline(norm_params, ctx=f"ValueNode({node_id}).params")
        elif "filter_pipeline" in norm_params and isinstance(norm_params["filter_pipeline"], dict):
            norm_params["filter_pipeline"] = normalize_filter_pipeline(
                norm_params["filter_pipeline"],
                ctx=f"ValueNode({node_id}).params.filter_pipeline",
            )
        block_id = raw.get("block_id", "")
        if not isinstance(block_id, str):
            raise ValueError("ValueNode.block_id must be a string")
        return cls(
            node_id=node_id.strip(),
            kind=norm_kind,
            params=norm_params,
            block_id=block_id.strip(),
        )


@dataclass
class BranchNode:
    """Top-level control/branch descriptor node for visual graph inspection."""

    node_id: str
    block_id: str
    effect_id: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    branches: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "node_id": self.node_id,
            "block_id": self.block_id,
            "params": dict(self.params),
            "branches": {k: list(v) for k, v in self.branches.items()},
        }
        if self.effect_id:
            out["effect_id"] = self.effect_id
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BranchNode:
        if not isinstance(raw, dict):
            raise ValueError("BranchNode must be a dict")
        node_id = raw.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("BranchNode.node_id must be a non-empty string")
        block_id = raw.get("block_id")
        if not isinstance(block_id, str) or not block_id.strip():
            raise ValueError("BranchNode.block_id must be a non-empty string")
        effect_id = raw.get("effect_id", "")
        if not isinstance(effect_id, str):
            raise ValueError("BranchNode.effect_id must be a string")
        params = raw.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("BranchNode.params must be a dict")
        branches = raw.get("branches", {})
        if not isinstance(branches, dict):
            raise ValueError("BranchNode.branches must be a dict")
        norm_branches: dict[str, list[dict[str, Any]]] = {}
        for bkey, steps in branches.items():
            if not isinstance(bkey, str) or not isinstance(steps, list):
                raise ValueError("BranchNode.branches values must be lists of steps")
            norm_branches[bkey] = [_normalize_step(s, f"BranchNode({node_id}).branches[{bkey!r}]") for s in steps]
        return cls(
            node_id=node_id.strip(),
            block_id=block_id.strip(),
            effect_id=effect_id.strip(),
            params=dict(params),
            branches=norm_branches,
        )


def _normalize_step(raw: Any, ctx: str) -> dict[str, Any]:
    """Validate and normalize a linear block step or nested branch control node."""
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx}: step must be a dict")
    block_id = raw.get("block_id")
    if not isinstance(block_id, str) or not block_id.strip():
        raise ValueError(f"{ctx}: step.block_id must be a non-empty string")

    step: dict[str, Any] = {"block_id": block_id.strip()}
    if "node_id" in raw and raw["node_id"] is not None:
        if not isinstance(raw["node_id"], str):
            raise ValueError(f"{ctx}: step.node_id must be a string")
        step["node_id"] = raw["node_id"].strip()

    params = raw.get("params")
    if params is not None:
        if not isinstance(params, dict):
            raise ValueError(f"{ctx}: step.params must be a dict")
        step["params"] = dict(params)
    else:
        step["params"] = {}

    if step["block_id"] in ("builtin:psct_fallback", "psct_fallback"):
        _validate_psct_fallback_params(step["params"], ctx)

    if step["block_id"] in ("builtin:filter_pipeline", "filter_pipeline"):
        step["params"] = normalize_filter_pipeline(step["params"], ctx=f"{ctx}.params")
    elif isinstance(step["params"].get("filter_pipeline"), dict):
        step["params"]["filter_pipeline"] = normalize_filter_pipeline(
            step["params"]["filter_pipeline"],
            ctx=f"{ctx}.params.filter_pipeline",
        )
    elif isinstance(step["params"].get("filter"), dict):
        step["params"]["filter"] = normalize_filter_pipeline(
            step["params"]["filter"],
            ctx=f"{ctx}.params.filter",
        )

    if "conjunction" in raw and raw["conjunction"] is not None:
        conj = raw["conjunction"]
        if not isinstance(conj, str) or conj not in PSCT_CONJUNCTIONS:
            raise ValueError(
                f"{ctx}: conjunction must be one of {PSCT_CONJUNCTIONS}, got {conj!r}"
            )
        step["conjunction"] = conj

    if "condition_socket" in raw and raw["condition_socket"] is not None:
        cs = raw["condition_socket"]
        if isinstance(cs, dict):
            cs_copy = dict(cs)
            if isinstance(cs_copy.get("block_id"), str) and cs_copy["block_id"].strip() in (
                "builtin:psct_fallback",
                "psct_fallback",
            ):
                cs_params = cs_copy.get("params", {})
                if not isinstance(cs_params, dict):
                    raise ValueError(f"{ctx}.condition_socket.params must be a dict")
                _validate_psct_fallback_params(cs_params, f"{ctx}.condition_socket")
            step["condition_socket"] = cs_copy
        elif isinstance(cs, str):
            step["condition_socket"] = {"block_id": "builtin:cond_custom_lua", "params": {"code": cs}}
        else:
            raise ValueError(f"{ctx}: condition_socket must be a dict or string")

    for seq_key in ("then_steps", "else_steps", "steps", "first_steps", "next_steps"):
        if seq_key in raw and raw[seq_key] is not None:
            seq_val = raw[seq_key]
            if not isinstance(seq_val, list):
                raise ValueError(f"{ctx}: {seq_key} must be a list")
            step[seq_key] = [
                _normalize_step(item, f"{ctx}.{seq_key}[{idx}]")
                for idx, item in enumerate(seq_val)
            ]

    if "branches" in raw and raw["branches"] is not None:
        branches = raw["branches"]
        if not isinstance(branches, dict):
            raise ValueError(f"{ctx}: branches must be a dict")
        norm_b: dict[str, list[dict[str, Any]]] = {}
        for bname, bsteps in branches.items():
            if not isinstance(bname, str) or not isinstance(bsteps, list):
                raise ValueError(f"{ctx}: branches[{bname!r}] must be a list")
            norm_b[bname] = [
                _normalize_step(item, f"{ctx}.branches[{bname!r}][{idx}]")
                for idx, item in enumerate(bsteps)
            ]
        step["branches"] = norm_b

    if "options" in raw and raw["options"] is not None:
        options = raw["options"]
        if not isinstance(options, list):
            raise ValueError(f"{ctx}: options must be a list")
        norm_opts: list[dict[str, Any]] = []
        for idx, opt in enumerate(options):
            if not isinstance(opt, dict):
                raise ValueError(f"{ctx}: options[{idx}] must be a dict")
            opt_copy = dict(opt)
            opt_steps = opt.get("steps", [])
            if not isinstance(opt_steps, list):
                raise ValueError(f"{ctx}: options[{idx}].steps must be a list")
            opt_copy["steps"] = [
                _normalize_step(item, f"{ctx}.options[{idx}].steps[{j}]")
                for j, item in enumerate(opt_steps)
            ]
            norm_opts.append(opt_copy)
        step["options"] = norm_opts

    return step


@dataclass
class EffectGraph:
    """Hybrid linear-stack + node-socket graph for a single card effect."""

    effect_id: str
    description_index: int | None = 0
    category: str = "ignition"
    range: str = ""
    opt: str = "none"
    count: int = 1
    event_code: str = ""
    property_flags: list[str] = field(default_factory=list)
    category_flags: list[str] = field(default_factory=list)
    hint_timing: list[str] = field(default_factory=list)
    conditions: list[dict[str, Any]] = field(default_factory=list)
    costs: list[dict[str, Any]] = field(default_factory=list)
    targets: list[dict[str, Any]] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)
    value_nodes: list[ValueNode] = field(default_factory=list)
    data_edges: list[DataEdge] = field(default_factory=list)
    raw_lua: str = ""
    helper_functions: dict[str, str] = field(default_factory=dict)
    effect_text_psct: str = ""
    psct_fallback_highlights: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "effect_id": self.effect_id,
            "description_index": self.description_index,
            "category": self.category,
            "range": self.range,
            "opt": self.opt,
            "count": self.count,
            "conditions": list(self.conditions),
            "costs": list(self.costs),
            "targets": list(self.targets),
            "operations": list(self.operations),
            "value_nodes": [vn.to_dict() for vn in self.value_nodes],
            "data_edges": [de.to_dict() for de in self.data_edges],
        }
        if self.event_code:
            out["event_code"] = self.event_code
        if self.property_flags:
            out["property_flags"] = list(self.property_flags)
        if self.category_flags:
            out["category_flags"] = list(self.category_flags)
        if self.hint_timing:
            out["hint_timing"] = list(self.hint_timing)
        if self.raw_lua:
            out["raw_lua"] = self.raw_lua
        if self.helper_functions:
            out["helper_functions"] = dict(self.helper_functions)
        if self.effect_text_psct:
            out["effect_text_psct"] = self.effect_text_psct
        if self.psct_fallback_highlights:
            out["psct_fallback_highlights"] = [dict(h) for h in self.psct_fallback_highlights]
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any], index: int = 0) -> EffectGraph:
        if not isinstance(raw, dict):
            raise ValueError(f"effects[{index}] must be a dict")
        effect_id = raw.get("effect_id") or f"e{index + 1}"
        if not isinstance(effect_id, str) or not effect_id.strip():
            raise ValueError(f"effects[{index}].effect_id must be a non-empty string")

        desc_idx = raw.get("description_index", 0)
        if desc_idx is not None:
            if not _is_strict_int(desc_idx) or not (0 <= desc_idx <= 15):
                raise ValueError(
                    f"effects[{index}].description_index must be in 0..15 or None, got {desc_idx!r}"
                )

        category = raw.get("category", "ignition")
        if category not in EFFECT_CATEGORIES:
            raise ValueError(
                f"effects[{index}].category must be one of {EFFECT_CATEGORIES}, got {category!r}"
            )

        opt = raw.get("opt", "none")
        if opt not in OPT_MODES:
            raise ValueError(
                f"effects[{index}].opt must be one of {OPT_MODES}, got {opt!r}"
            )

        count = raw.get("count", 1)
        if not _is_strict_int(count) or count < 1:
            raise ValueError(f"effects[{index}].count must be an int >= 1, got {count!r}")

        effect_range = raw.get("range", "")
        if not isinstance(effect_range, str):
            raise ValueError(f"effects[{index}].range must be a string")

        event_code = raw.get("event_code", "")
        if not isinstance(event_code, str):
            raise ValueError(f"effects[{index}].event_code must be a string")

        def _str_list(key: str) -> list[str]:
            val = raw.get(key, [])
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                raise ValueError(f"effects[{index}].{key} must be a list of strings")
            return [x.strip() for x in val if x.strip()]

        def _step_list(key: str) -> list[dict[str, Any]]:
            val = raw.get(key, [])
            if not isinstance(val, list):
                raise ValueError(f"effects[{index}].{key} must be a list")
            return [
                _normalize_step(item, f"effects[{index}].{key}[{j}]")
                for j, item in enumerate(val)
            ]

        raw_vnodes = raw.get("value_nodes", [])
        if not isinstance(raw_vnodes, list):
            raise ValueError(f"effects[{index}].value_nodes must be a list")
        value_nodes = [ValueNode.from_dict(vn) for vn in raw_vnodes]

        raw_edges = raw.get("data_edges", [])
        if not isinstance(raw_edges, list):
            raise ValueError(f"effects[{index}].data_edges must be a list")
        data_edges = [DataEdge.from_dict(de) for de in raw_edges]

        raw_lua = raw.get("raw_lua", "")
        if not isinstance(raw_lua, str):
            raise ValueError(f"effects[{index}].raw_lua must be a string")

        helper_fns = raw.get("helper_functions", {})
        if not isinstance(helper_fns, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in helper_fns.items()
        ):
            raise ValueError(
                f"effects[{index}].helper_functions must map strings to strings"
            )

        effect_text_psct = raw.get("effect_text_psct", "")
        if effect_text_psct is None:
            effect_text_psct = ""
        if not isinstance(effect_text_psct, str):
            raise ValueError(f"effects[{index}].effect_text_psct must be a string")

        psct_fallback_highlights = _normalize_psct_highlights(
            raw.get("psct_fallback_highlights", []),
            ctx=f"effects[{index}]",
        )

        return cls(
            effect_id=effect_id.strip(),
            description_index=desc_idx,
            category=category,
            range=effect_range.strip(),
            opt=opt,
            count=count,
            event_code=event_code.strip(),
            property_flags=_str_list("property_flags"),
            category_flags=_str_list("category_flags"),
            hint_timing=_str_list("hint_timing"),
            conditions=_step_list("conditions"),
            costs=_step_list("costs"),
            targets=_step_list("targets"),
            operations=_step_list("operations"),
            value_nodes=value_nodes,
            data_edges=data_edges,
            raw_lua=raw_lua,
            helper_functions=dict(helper_fns),
            effect_text_psct=effect_text_psct,
            psct_fallback_highlights=psct_fallback_highlights,
        )


def _collect_blocks_from_steps(steps: list[dict[str, Any]], seen: list[str]) -> None:
    for step in steps:
        bid = step.get("block_id")
        if isinstance(bid, str) and bid and bid not in seen:
            seen.append(bid)
        cs = step.get("condition_socket")
        if isinstance(cs, dict):
            cbid = cs.get("block_id")
            if isinstance(cbid, str) and cbid and cbid not in seen:
                seen.append(cbid)
        for key in ("then_steps", "else_steps", "steps", "first_steps", "next_steps"):
            if isinstance(step.get(key), list):
                _collect_blocks_from_steps(step[key], seen)
        if isinstance(step.get("branches"), dict):
            for bsteps in step["branches"].values():
                if isinstance(bsteps, list):
                    _collect_blocks_from_steps(bsteps, seen)
        if isinstance(step.get("options"), list):
            for opt in step["options"]:
                if isinstance(opt, dict) and isinstance(opt.get("steps"), list):
                    _collect_blocks_from_steps(opt["steps"], seen)


def _collect_branch_nodes_from_steps(
    steps: list[dict[str, Any]],
    effect_id: str,
    out: list[BranchNode],
    counter: list[int],
) -> None:
    for step in steps:
        bid = step.get("block_id", "")
        is_branch = (
            bid
            in (
                "builtin:branch_if",
                "builtin:player_choice",
                "builtin:for_each_matching",
                "builtin:psct_conjunction",
            )
            or "branches" in step
            or "then_steps" in step
            or "options" in step
            or "first_steps" in step
            or "next_steps" in step
        )
        if is_branch:
            counter[0] += 1
            nid = step.get("node_id") or f"{effect_id}_node_{counter[0]}"
            branches: dict[str, list[dict[str, Any]]] = {}
            if "then_steps" in step:
                branches["then"] = list(step["then_steps"])
                _collect_branch_nodes_from_steps(step["then_steps"], effect_id, out, counter)
            if "else_steps" in step:
                branches["else"] = list(step["else_steps"])
                _collect_branch_nodes_from_steps(step["else_steps"], effect_id, out, counter)
            if "steps" in step:
                branches["body"] = list(step["steps"])
                _collect_branch_nodes_from_steps(step["steps"], effect_id, out, counter)
            if "first_steps" in step:
                branches["first"] = list(step["first_steps"])
                _collect_branch_nodes_from_steps(step["first_steps"], effect_id, out, counter)
            if "next_steps" in step:
                branches["next"] = list(step["next_steps"])
                _collect_branch_nodes_from_steps(step["next_steps"], effect_id, out, counter)
            if "branches" in step:
                for bname, bsteps in step["branches"].items():
                    branches[bname] = list(bsteps)
                    _collect_branch_nodes_from_steps(bsteps, effect_id, out, counter)
            if "options" in step:
                for idx, opt in enumerate(step["options"]):
                    label = str(opt.get("label") or f"option_{idx}")
                    osteps = list(opt.get("steps", []))
                    branches[label] = osteps
                    _collect_branch_nodes_from_steps(osteps, effect_id, out, counter)
            out.append(
                BranchNode(
                    node_id=nid,
                    block_id=bid,
                    effect_id=effect_id,
                    params=dict(step.get("params", {})),
                    branches=branches,
                )
            )


@dataclass
class VisualCardProgram:
    """Complete visual Scratch+node-graph program for a custom YGOPro card."""

    version: int = PROGRAM_SCHEMA_VERSION
    passcode: int = 0
    name: str = ""
    helpers: list[str] = field(default_factory=list)
    effects: list[EffectGraph] = field(default_factory=list)
    blocks_used: list[str] = field(default_factory=list)
    derived_blocks: list[dict[str, Any]] = field(default_factory=list)
    nodes: list[BranchNode] = field(default_factory=list)
    edges: list[DataEdge] = field(default_factory=list)
    prelude_lua: str = ""
    effect_text_psct: str = ""
    psct_fallback_highlights: list[dict[str, Any]] = field(default_factory=list)

    def compute_blocks_used(self) -> list[str]:
        seen: list[str] = list(self.blocks_used)
        for eff in self.effects:
            for lane in (eff.conditions, eff.costs, eff.targets, eff.operations):
                _collect_blocks_from_steps(lane, seen)
            for vn in eff.value_nodes:
                bid = vn.block_id or f"builtin:{vn.kind}"
                if bid not in seen:
                    seen.append(bid)
        return seen

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "version": self.version,
            "passcode": self.passcode,
            "name": self.name,
            "helpers": list(self.helpers),
            "effects": [eff.to_dict() for eff in self.effects],
            "blocks_used": self.compute_blocks_used(),
            "derived_blocks": list(self.derived_blocks),
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
        }
        if self.prelude_lua:
            out["prelude_lua"] = self.prelude_lua
        if self.effect_text_psct:
            out["effect_text_psct"] = self.effect_text_psct
        if self.psct_fallback_highlights:
            out["psct_fallback_highlights"] = [dict(h) for h in self.psct_fallback_highlights]
        return out


def program_from_dict(data: dict[str, Any]) -> VisualCardProgram:
    """Deserialize and validate a VisualCardProgram from a JSON-compatible dict."""
    if not isinstance(data, dict):
        raise ValueError("VisualCardProgram must be a dict")

    version = data.get("version", PROGRAM_SCHEMA_VERSION)
    if not _is_strict_int(version) or version != PROGRAM_SCHEMA_VERSION:
        raise ValueError(
            f"VisualCardProgram.version must equal {PROGRAM_SCHEMA_VERSION}, got {version!r}"
        )

    passcode = data.get("passcode", 0)
    if not _is_strict_int(passcode) or passcode < 0:
        raise ValueError(f"VisualCardProgram.passcode must be a non-negative int, got {passcode!r}")

    name = data.get("name", "")
    if not isinstance(name, str):
        raise ValueError("VisualCardProgram.name must be a string")

    helpers = data.get("helpers", [])
    if not isinstance(helpers, list) or not all(isinstance(h, str) and h.strip() for h in helpers):
        raise ValueError("VisualCardProgram.helpers must be a list of non-empty strings")

    raw_effects = data.get("effects", [])
    if not isinstance(raw_effects, list):
        raise ValueError("VisualCardProgram.effects must be a list")
    effects = [EffectGraph.from_dict(e, idx) for idx, e in enumerate(raw_effects)]

    blocks_used = data.get("blocks_used", [])
    if not isinstance(blocks_used, list) or not all(isinstance(b, str) for b in blocks_used):
        raise ValueError("VisualCardProgram.blocks_used must be a list of strings")

    derived_blocks = data.get("derived_blocks", [])
    if not isinstance(derived_blocks, list) or not all(isinstance(d, dict) for d in derived_blocks):
        raise ValueError("VisualCardProgram.derived_blocks must be a list of dicts")

    raw_nodes = data.get("nodes", [])
    if not isinstance(raw_nodes, list):
        raise ValueError("VisualCardProgram.nodes must be a list")
    nodes = [BranchNode.from_dict(n) for n in raw_nodes]

    raw_edges = data.get("edges", [])
    if not isinstance(raw_edges, list):
        raise ValueError("VisualCardProgram.edges must be a list")
    edges = [DataEdge.from_dict(e) for e in raw_edges]

    prelude_lua = data.get("prelude_lua", "")
    if not isinstance(prelude_lua, str):
        raise ValueError("VisualCardProgram.prelude_lua must be a string")

    effect_text_psct = data.get("effect_text_psct", "")
    if effect_text_psct is None:
        effect_text_psct = ""
    if not isinstance(effect_text_psct, str):
        raise ValueError("VisualCardProgram.effect_text_psct must be a string")

    psct_fallback_highlights = _normalize_psct_highlights(
        data.get("psct_fallback_highlights", []),
        ctx="VisualCardProgram",
    )

    if not nodes:
        counter = [0]
        for eff in effects:
            _collect_branch_nodes_from_steps(eff.operations, eff.effect_id, nodes, counter)

    if not edges:
        for eff in effects:
            edges.extend(eff.data_edges)

    prog = VisualCardProgram(
        version=version,
        passcode=passcode,
        name=name,
        helpers=[h.strip() for h in helpers],
        effects=effects,
        blocks_used=list(blocks_used),
        derived_blocks=[dict(d) for d in derived_blocks],
        nodes=nodes,
        edges=edges,
        prelude_lua=prelude_lua,
        effect_text_psct=effect_text_psct,
        psct_fallback_highlights=psct_fallback_highlights,
    )
    prog.blocks_used = prog.compute_blocks_used()
    return prog


def program_to_dict(prog: VisualCardProgram | dict[str, Any]) -> dict[str, Any]:
    """Normalize, validate, and serialize a VisualCardProgram to a JSON-ready dict."""
    if isinstance(prog, dict):
        validated = program_from_dict(prog)
        return validated.to_dict()
    if isinstance(prog, VisualCardProgram):
        return program_from_dict(prog.to_dict()).to_dict()
    raise TypeError("Expected VisualCardProgram or dict")


def validate_program(data: VisualCardProgram | dict[str, Any]) -> list[str]:
    """Return validation error strings for a VisualCardProgram (empty list if valid)."""
    try:
        program_to_dict(data)
        return []
    except (ValueError, TypeError) as exc:
        return [str(exc)]
