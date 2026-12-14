"""Pure-Python Lua tokenizer and bidirectional parser to VisualCardProgram."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from studio.compiler.blocks_builtin import BlockRegistry
from studio.compiler.graph_model import (
    BranchNode,
    EffectGraph,
    VisualCardProgram,
    _collect_branch_nodes_from_steps,
)

LUA_KEYWORDS = frozenset(
    {
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "goto",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    }
)

_MULTI_OPS = ("...", "..", "==", "~=", "<=", ">=", "//", "<<", ">>", "::")


@dataclass(frozen=True)
class Token:
    """Single Lua lexical token with source byte offsets."""

    kind: str  # "ident", "kw", "num", "str", "op", "comment"
    value: str
    start: int
    end: int
    line: int


def tokenize_lua(source: str, include_comments: bool = False) -> tuple[list[Token], list[str]]:
    """Tokenize Lua source code using only Python stdlib."""
    tokens: list[Token] = []
    errors: list[str] = []
    n = len(source)
    i = 0
    line = 1

    def _match_long_bracket(pos: int) -> int:
        if pos >= n or source[pos] != "[":
            return -1
        j = pos + 1
        while j < n and source[j] == "=":
            j += 1
        if j < n and source[j] == "[":
            return j - pos - 1
        return -1

    while i < n:
        ch = source[i]
        if ch in " \t\r\f\v":
            i += 1
            continue
        if ch == "\n":
            line += 1
            i += 1
            continue

        # Comments
        if ch == "-" and i + 1 < n and source[i + 1] == "-":
            start = i
            start_line = line
            i += 2
            eq_count = _match_long_bracket(i)
            if eq_count >= 0:
                i += eq_count + 2
                closer = "]" + ("=" * eq_count) + "]"
                end_pos = source.find(closer, i)
                if end_pos == -1:
                    errors.append(f"Line {start_line}: unclosed long comment")
                    line += source[start:].count("\n")
                    i = n
                else:
                    i = end_pos + len(closer)
                    line += source[start:i].count("\n")
            else:
                while i < n and source[i] != "\n":
                    i += 1
            if include_comments:
                tokens.append(Token("comment", source[start:i], start, i, start_line))
            continue

        # Long string
        if ch == "[":
            eq_count = _match_long_bracket(i)
            if eq_count >= 0:
                start = i
                start_line = line
                i += eq_count + 2
                closer = "]" + ("=" * eq_count) + "]"
                end_pos = source.find(closer, i)
                if end_pos == -1:
                    errors.append(f"Line {start_line}: unclosed long string")
                    line += source[start:].count("\n")
                    i = n
                else:
                    i = end_pos + len(closer)
                    line += source[start:i].count("\n")
                tokens.append(Token("str", source[start:i], start, i, start_line))
                continue

        # Quoted strings
        if ch in ('"', "'"):
            start = i
            start_line = line
            quote = ch
            i += 1
            closed = False
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 1
                    if i < n:
                        if source[i] == "\n":
                            line += 1
                        i += 1
                    continue
                if c == "\n":
                    errors.append(f"Line {start_line}: unclosed string literal")
                    break
                if c == quote:
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed and i >= n:
                errors.append(f"Line {start_line}: unclosed string literal")
            tokens.append(Token("str", source[start:i], start, i, start_line))
            continue

        # Numbers (hex or decimal)
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start = i
            if source[i : i + 2].lower() == "0x":
                i += 2
                while i < n and (source[i] in "0123456789abcdefABCDEF"):
                    i += 1
            else:
                while i < n and (source[i].isdigit() or source[i] == "."):
                    i += 1
                if i < n and source[i] in "eE":
                    i += 1
                    if i < n and source[i] in "+-":
                        i += 1
                    while i < n and source[i].isdigit():
                        i += 1
            tokens.append(Token("num", source[start:i], start, i, line))
            continue

        # Identifiers / Keywords
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            word = source[start:i]
            kind = "kw" if word in LUA_KEYWORDS else "ident"
            tokens.append(Token(kind, word, start, i, line))
            continue

        # Operators
        matched_op = ""
        for mop in _MULTI_OPS:
            if source.startswith(mop, i):
                matched_op = mop
                break
        if matched_op:
            tokens.append(Token("op", matched_op, i, i + len(matched_op), line))
            i += len(matched_op)
            continue

        tokens.append(Token("op", ch, i, i + 1, line))
        i += 1

    return tokens, errors


def validate_lua_syntax(lua_source: str) -> list[str]:
    """Perform structural Lua syntax checks (strings, brackets, block balance)."""
    if not isinstance(lua_source, str) or not lua_source.strip():
        return ["Lua source is empty"]
    tokens, lex_errors = tokenize_lua(lua_source)
    errors = list(lex_errors)

    bracket_stack: list[tuple[str, int]] = []
    block_stack: list[tuple[str, int]] = []
    pairs = {"(": ")", "{": "}", "[": "]"}
    closing = {")": "(", "}": "{", "]": "["}

    for idx, tok in enumerate(tokens):
        if tok.kind == "op":
            if tok.value in pairs:
                bracket_stack.append((tok.value, tok.line))
            elif tok.value in closing:
                expected = closing[tok.value]
                if not bracket_stack or bracket_stack[-1][0] != expected:
                    errors.append(f"Line {tok.line}: unmatched '{tok.value}'")
                else:
                    bracket_stack.pop()
        elif tok.kind == "kw":
            if tok.value in ("function", "if", "repeat"):
                block_stack.append((tok.value, tok.line))
            elif tok.value in ("for", "while"):
                block_stack.append((tok.value, tok.line))
            elif tok.value == "do":
                # 'do' following 'for' or 'while' completes that header; standalone 'do' opens a block
                prev = tokens[idx - 1] if idx > 0 else None
                is_loop_do = False
                if block_stack and block_stack[-1][0] in ("for", "while"):
                    # Check if we haven't opened another block since for/while
                    for k in range(idx - 1, -1, -1):
                        if tokens[k].kind == "kw" and tokens[k].value in ("for", "while"):
                            is_loop_do = True
                            break
                        if tokens[k].kind == "kw" and tokens[k].value in ("do", "then", "end"):
                            break
                if not is_loop_do and (prev is None or prev.value != "end"):
                    block_stack.append(("do", tok.line))
            elif tok.value in ("elseif", "else"):
                if not block_stack or block_stack[-1][0] != "if":
                    errors.append(f"Line {tok.line}: '{tok.value}' outside 'if'")
            elif tok.value == "until":
                if not block_stack or block_stack[-1][0] != "repeat":
                    errors.append(f"Line {tok.line}: 'until' without matching 'repeat'")
                else:
                    block_stack.pop()
            elif tok.value == "end":
                if not block_stack or block_stack[-1][0] == "repeat":
                    errors.append(f"Line {tok.line}: unexpected 'end'")
                else:
                    block_stack.pop()

    for b, ln in bracket_stack:
        errors.append(f"Line {ln}: unclosed '{b}'")
    for kw, ln in block_stack:
        errors.append(f"Line {ln}: unclosed '{kw}' block")

    return errors


def _find_matching_paren(tokens: list[Token], open_idx: int) -> int:
    open_ch = tokens[open_idx].value
    close_ch = {"(": ")", "{": "}", "[": "]"}[open_ch]
    depth = 0
    for j in range(open_idx, len(tokens)):
        if tokens[j].kind == "op":
            if tokens[j].value == open_ch:
                depth += 1
            elif tokens[j].value == close_ch:
                depth -= 1
                if depth == 0:
                    return j
    return len(tokens) - 1


def _find_matching_end(tokens: list[Token], start_idx: int) -> int:
    """Given token index at a block opener (function/if/for/while/do), return index of matching 'end'."""
    depth = 0
    i = start_idx
    while i < len(tokens):
        tok = tokens[i]
        if tok.kind == "kw":
            if tok.value in ("function", "if", "for", "while", "repeat"):
                depth += 1
            elif tok.value == "do":
                # Only push if standalone 'do' (not loop header 'do')
                is_loop_do = False
                for k in range(i - 1, start_idx - 1, -1):
                    if tokens[k].kind == "kw" and tokens[k].value in ("for", "while"):
                        is_loop_do = True
                        break
                    if tokens[k].kind == "kw" and tokens[k].value in ("do", "then", "end"):
                        break
                if not is_loop_do:
                    depth += 1
            elif tok.value == "until":
                depth -= 1
                if depth == 0:
                    return i
            elif tok.value == "end":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return len(tokens) - 1


def _split_top_level_args(tokens: list[Token]) -> list[list[Token]]:
    args: list[list[Token]] = []
    cur: list[Token] = []
    paren_depth = 0
    block_depth = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.kind == "op" and tok.value in ("(", "{", "["):
            paren_depth += 1
        elif tok.kind == "op" and tok.value in (")", "}", "]"):
            paren_depth = max(0, paren_depth - 1)
        elif tok.kind == "kw" and tok.value in ("function", "if", "for", "while"):
            block_depth += 1
        elif tok.kind == "kw" and tok.value == "end":
            block_depth = max(0, block_depth - 1)
        if tok.kind == "op" and tok.value == "," and paren_depth == 0 and block_depth == 0:
            args.append(cur)
            cur = []
        else:
            cur.append(tok)
        i += 1
    if cur:
        args.append(cur)
    return args


def _slice_src(source: str, tokens: list[Token]) -> str:
    if not tokens:
        return ""
    return source[tokens[0].start : tokens[-1].end].strip()


def _split_statements(tokens: list[Token]) -> list[list[Token]]:
    """Split a token list representing a block body into top-level statements."""
    stmts: list[list[Token]] = []
    n = len(tokens)
    i = 0

    def _is_expr_continuation(prev: Token, nxt: Token) -> bool:
        if prev.kind == "op" and prev.value in ("=", ",", ".", ":", "+", "-", "*", "/", "%", "^", "&", "|", "~", "<", ">", "==", "~=", "<=", ">=", "<<", ">>", "//", ".."):
            return True
        if prev.kind == "kw" and prev.value in ("and", "or", "not", "return", "local"):
            return True
        if nxt.kind == "op" and nxt.value in ("(", "{", "[", ".", ":", "=", ",", "+", "-", "*", "/", "%", "^", "&", "|", "~", "<", ">", "==", "~=", "<=", ">=", "<<", ">>", "//", ".."):
            return True
        if nxt.kind == "kw" and nxt.value in ("and", "or"):
            return True
        return False

    while i < n:
        if tokens[i].kind == "op" and tokens[i].value == ";":
            i += 1
            continue
        tok = tokens[i]

        # Compound block statements starting with keyword
        if tok.kind == "kw" and tok.value in ("if", "for", "while", "do", "repeat", "function"):
            end_i = _find_matching_end(tokens, i)
            if tok.value == "repeat":
                # Include until expression
                j = end_i + 1
                pdepth = 0
                while j < n:
                    if tokens[j].kind == "op" and tokens[j].value in ("(", "{", "["):
                        pdepth += 1
                    elif tokens[j].kind == "op" and tokens[j].value in (")", "}", "]"):
                        pdepth = max(0, pdepth - 1)
                    elif pdepth == 0 and tokens[j].line > tokens[end_i].line:
                        break
                    j += 1
                stmts.append(tokens[i:j])
                i = j
            else:
                stmts.append(tokens[i : end_i + 1])
                i = end_i + 1
            continue

        # Local function definition
        if tok.kind == "kw" and tok.value == "local" and i + 1 < n and tokens[i + 1].kind == "kw" and tokens[i + 1].value == "function":
            end_i = _find_matching_end(tokens, i + 1)
            stmts.append(tokens[i : end_i + 1])
            i = end_i + 1
            continue

        # Simple / expression / assignment / return statement
        start = i
        paren_depth = 0
        block_depth = 0
        while i < n:
            cur = tokens[i]
            if cur.kind == "op":
                if cur.value in ("(", "{", "["):
                    paren_depth += 1
                elif cur.value in (")", "}", "]"):
                    paren_depth = max(0, paren_depth - 1)
                elif cur.value == ";" and paren_depth == 0 and block_depth == 0:
                    i += 1
                    break
            elif cur.kind == "kw":
                if cur.value in ("function", "if", "for", "while", "repeat"):
                    block_depth += 1
                elif cur.value == "do" and block_depth == 0 and i > start:
                    # e.g., standalone do? Shouldn't happen mid-expr unless inline
                    block_depth += 1
                elif cur.value in ("end", "until"):
                    block_depth = max(0, block_depth - 1)

            if i + 1 < n and paren_depth == 0 and block_depth == 0:
                nxt = tokens[i + 1]
                if nxt.line > cur.line and not _is_expr_continuation(cur, nxt):
                    i += 1
                    break
                if (
                    nxt.kind == "kw"
                    and nxt.value in ("local", "if", "for", "while", "return", "function", "repeat")
                    and not _is_expr_continuation(cur, nxt)
                ):
                    i += 1
                    break
            i += 1
        stmts.append(tokens[start:i])
    return stmts


@dataclass
class _ParsedFunc:
    name: str
    params_str: str
    body_tokens: list[Token]
    body_src: str
    full_src: str


def _parse_top_level(
    source: str, tokens: list[Token]
) -> tuple[list[str], dict[str, _ParsedFunc], list[str]]:
    """Extract LoadScript helpers, `function s.<name>(...)` defs, and prelude lines."""
    helpers: list[str] = []
    funcs: dict[str, _ParsedFunc] = {}
    prelude: list[str] = []

    stmts = _split_statements(tokens)
    for st in stmts:
        if not st:
            continue
        src = _slice_src(source, st)
        # Duel.LoadScript("...")
        m_load = re.fullmatch(r'Duel\.LoadScript\(\s*["\']([^"\']+)["\']\s*\)', src)
        if m_load:
            mod = m_load.group(1)
            if mod not in helpers:
                helpers.append(mod)
            continue
        # local s,id=GetID()
        if re.fullmatch(r"local\s+s\s*,\s*id\s*=\s*GetID\(\s*\)", src):
            continue
        # function s.<name>(...) ... end
        if (
            len(st) >= 6
            and st[0].kind == "kw"
            and st[0].value == "function"
            and st[1].kind == "ident"
            and st[1].value == "s"
            and st[2].kind == "op"
            and st[2].value == "."
            and st[3].kind == "ident"
            and st[4].kind == "op"
            and st[4].value == "("
        ):
            fn_name = st[3].value
            close_p = _find_matching_paren(st, 4)
            params_str = source[st[4].end : st[close_p].start].strip()
            body_toks = st[close_p + 1 : -1]
            body_src = source[st[close_p].end : st[-1].start].strip()
            funcs[fn_name] = _ParsedFunc(
                name=fn_name,
                params_str=params_str,
                body_tokens=body_toks,
                body_src=body_src,
                full_src=src,
            )
            continue
        prelude.append(src)

    return helpers, funcs, prelude


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _int_or_none(s: str) -> int | None:
    s = s.strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return None


def _parse_condition_expr(
    expr_src: str,
    registry: BlockRegistry,
) -> list[dict[str, Any]]:
    """Parse a Lua boolean condition expression into condition block steps."""
    # Split on top-level 'and'
    toks, _ = tokenize_lua(expr_src)
    clauses: list[list[Token]] = []
    cur: list[Token] = []
    pdepth = 0
    for tok in toks:
        if tok.kind == "op" and tok.value in ("(", "{", "["):
            pdepth += 1
        elif tok.kind == "op" and tok.value in (")", "}", "]"):
            pdepth = max(0, pdepth - 1)
        if tok.kind == "kw" and tok.value == "and" and pdepth == 0:
            clauses.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        clauses.append(cur)

    steps: list[dict[str, Any]] = []
    for cl in clauses:
        csrc = _slice_src(expr_src, cl)
        if not csrc:
            continue
        matched = registry.match_reverse_pattern(csrc)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            continue
        if re.fullmatch(r"Duel\.IsMainPhase\(\s*\)", csrc):
            steps.append({"block_id": "builtin:cond_phase_main", "params": {}})
            continue
        m_tp = re.fullmatch(r"Duel\.GetTurnPlayer\(\s*\)\s*==\s*(.+)", csrc)
        if m_tp:
            steps.append({"block_id": "builtin:cond_turn_player", "params": {"owner": m_tp.group(1).strip()}})
            continue
        m_lp = re.fullmatch(r"Duel\.GetLP\(\s*tp\s*\)\s*<\s*(\d+)", csrc)
        if m_lp:
            steps.append({"block_id": "builtin:cond_lp_below", "params": {"lp": int(m_lp.group(1))}})
            continue
        if re.fullmatch(
            r"Duel\.GetFieldGroupCount\(\s*tp\s*,\s*0\s*,\s*LOCATION_MZONE\s*\)\s*>\s*Duel\.GetFieldGroupCount\(\s*tp\s*,\s*LOCATION_MZONE\s*,\s*0\s*\)",
            csrc,
        ):
            steps.append({"block_id": "builtin:cond_opponent_controls_more", "params": {}})
            continue
        m_ctrl = re.fullmatch(
            r"(not\s+)?Duel\.IsExistingMatchingCard\(\s*aux\.FaceupFilter\(\s*Card\.IsCode\s*,\s*([^)]+)\)\s*,\s*tp\s*,\s*LOCATION_ONFIELD\s*,\s*0\s*,\s*1\s*,\s*nil\s*\)",
            csrc,
        )
        if m_ctrl:
            steps.append(
                {
                    "block_id": "builtin:cond_control_name",
                    "params": {
                        "card_code": m_ctrl.group(2).strip(),
                        "negate": bool(m_ctrl.group(1)),
                    },
                }
            )
            continue
        steps.append({"block_id": "builtin:cond_custom_lua", "params": {"code": csrc}})
    return steps


def _parse_condition_fn(
    fn_src: str,
    fn_tokens: list[Token],
    registry: BlockRegistry,
) -> list[dict[str, Any]]:
    stmts = _split_statements(fn_tokens)
    if len(stmts) == 1 and stmts[0] and stmts[0][0].kind == "kw" and stmts[0][0].value == "return":
        expr_src = _slice_src(fn_src, stmts[0][1:])
        return _parse_condition_expr(expr_src, registry)
    return [{"block_id": "builtin:cond_custom_lua", "params": {"code": _slice_src(fn_src, fn_tokens)}}]


def _parse_cost_fn(
    fn_src: str,
    fn_tokens: list[Token],
    registry: BlockRegistry,
) -> list[dict[str, Any]]:
    stmts = _split_statements(fn_tokens)
    steps: list[dict[str, Any]] = []
    remaining_raw: list[str] = []
    for st in stmts:
        src = _slice_src(fn_src, st)
        if re.match(r"if\s+chk\s*==\s*0\s+then\b", src):
            continue
        if re.match(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", src):
            continue
        matched = registry.match_reverse_pattern(src)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            continue
        m_lp = re.fullmatch(r"Duel\.PayLPCost\(\s*tp\s*,\s*(\d+)\s*\)", src)
        if m_lp:
            steps.append({"block_id": "builtin:cost_pay_lp", "params": {"amount": int(m_lp.group(1))}})
            continue
        m_disc = re.fullmatch(r"Duel\.DiscardHand\(\s*tp\s*,\s*[^,]+\s*,\s*(\d+)\s*,\s*\d+\s*,\s*[^)]+\)", src)
        if m_disc:
            steps.append({"block_id": "builtin:cost_discard", "params": {"count": int(m_disc.group(1))}})
            continue
        if re.fullmatch(r"Duel\.Release\(\s*(?:e:GetHandler\(\)|c)\s*,\s*REASON_COST\s*\)", src):
            steps.append({"block_id": "builtin:cost_tribute_self", "params": {}})
            continue
        if re.fullmatch(r"Duel\.Remove\(\s*(?:e:GetHandler\(\)|c)\s*,\s*POS_FACEUP\s*,\s*REASON_COST\s*\)", src):
            steps.append({"block_id": "builtin:cost_banish_self", "params": {}})
            continue
        remaining_raw.append(src)
    if remaining_raw:
        # Preserve full cost logic if any custom cost statements exist
        steps = [{"block_id": "builtin:raw_lua", "params": {"code": _slice_src(fn_src, fn_tokens)}}]
    return steps


def _extract_filter_details(fn_body_src: str) -> dict[str, Any]:
    """Best-effort extraction of simple filter clauses from s.*filter(c)."""
    info: dict[str, Any] = {}
    m_body = re.fullmatch(r"return\s+(.+)", fn_body_src.strip(), re.DOTALL)
    if not m_body:
        return info
    expr = m_body.group(1).strip()
    m_code = re.search(r"c:IsCode\(([^)]+)\)", expr)
    if m_code and " or " not in expr:
        info["card_code"] = m_code.group(1).strip()
    m_sc = re.search(r"c:IsSetCard\(([^)]+)\)", expr)
    if m_sc and " or " not in expr:
        info["setcode"] = m_sc.group(1).strip()
    if "c:IsMonster()" in expr:
        info["card_type"] = "monster"
    elif "c:IsSpell()" in expr:
        info["card_type"] = "spell"
    elif "c:IsTrap()" in expr:
        info["card_type"] = "trap"
    return info


def _parse_if_branches(
    full_src: str,
    if_tokens: list[Token],
) -> tuple[list[tuple[str, list[Token]]], list[Token]]:
    """Split an `if ... then ... elseif ... then ... else ... end` into [(cond_src, body_toks)] and else_toks."""
    branches: list[tuple[str, list[Token]]] = []
    else_toks: list[Token] = []
    n = len(if_tokens)
    i = 0
    depth = 0
    cur_cond_start = 1
    cur_body_start = -1
    cur_cond_src = ""
    in_else = False

    while i < n:
        tok = if_tokens[i]
        if tok.kind == "kw":
            if tok.value in ("function", "if", "for", "while", "repeat") and i > 0:
                depth += 1
            elif tok.value == "do" and depth > 0:
                # loop do check
                is_loop_do = False
                for k in range(i - 1, 0, -1):
                    if if_tokens[k].kind == "kw" and if_tokens[k].value in ("for", "while"):
                        is_loop_do = True
                        break
                    if if_tokens[k].kind == "kw" and if_tokens[k].value in ("do", "then", "end"):
                        break
                if not is_loop_do:
                    depth += 1
            elif tok.value == "until" and depth > 0:
                depth -= 1
            elif tok.value == "end":
                if depth == 0:
                    if in_else:
                        else_toks = if_tokens[cur_body_start:i]
                    elif cur_body_start != -1:
                        branches.append((cur_cond_src, if_tokens[cur_body_start:i]))
                    break
                depth -= 1
            elif tok.value == "then" and depth == 0:
                cur_cond_src = full_src[if_tokens[cur_cond_start].start : tok.start].strip()
                cur_body_start = i + 1
            elif tok.value == "elseif" and depth == 0:
                branches.append((cur_cond_src, if_tokens[cur_body_start:i]))
                cur_cond_start = i + 1
                cur_body_start = -1
            elif tok.value == "else" and depth == 0:
                branches.append((cur_cond_src, if_tokens[cur_body_start:i]))
                in_else = True
                cur_body_start = i + 1
        i += 1
    return branches, else_toks


def _parse_operation_tokens(
    full_src: str,
    op_tokens: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
) -> list[dict[str, Any]]:
    """Parse Lua operation statements into linear blocks and nested branch nodes."""
    stmts = _split_statements(op_tokens)
    steps: list[dict[str, Any]] = []
    idx = 0

    while idx < len(stmts):
        st = stmts[idx]
        if not st:
            idx += 1
            continue
        src = _slice_src(full_src, st)

        # 1. Custom block reverse patterns
        matched = registry.match_reverse_pattern(src)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            idx += 1
            continue

        # 2. local op=Duel.SelectOption(...) followed by if op==0 then ...
        m_selopt = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.SelectOption\(\s*tp\s*,\s*(.+)\)", src)
        if m_selopt and idx + 1 < len(stmts):
            op_var = m_selopt.group(1)
            opt_args_toks, _ = tokenize_lua(m_selopt.group(2))
            opt_args = _split_top_level_args(opt_args_toks)
            nxt = stmts[idx + 1]
            if nxt and nxt[0].kind == "kw" and nxt[0].value == "if":
                if_branches, else_toks = _parse_if_branches(full_src, nxt)
                # Confirm conditions check op_var == k
                if if_branches and all(
                    re.fullmatch(rf"{re.escape(op_var)}\s*==\s*\d+", c.strip())
                    for c, _ in if_branches
                ):
                    options_list: list[dict[str, Any]] = []
                    branches_map: dict[str, list[dict[str, Any]]] = {}
                    for b_idx, (_cond, b_toks) in enumerate(if_branches):
                        sub_steps = _parse_operation_tokens(
                            full_src, b_toks, registry, funcs, referenced_helpers
                        )
                        pidx = b_idx + 1
                        if b_idx < len(opt_args):
                            arg_src = _slice_src(m_selopt.group(2), opt_args[b_idx])
                            m_strid = re.search(r"aux\.Stringid\(\s*id\s*,\s*(\d+)\s*\)", arg_src)
                            if m_strid:
                                pidx = int(m_strid.group(1))
                        label = f"option_{chr(ord('a') + b_idx)}" if b_idx < 26 else f"option_{b_idx}"
                        options_list.append(
                            {"prompt_idx": pidx, "label": label, "steps": sub_steps}
                        )
                        branches_map[label] = sub_steps
                    if else_toks:
                        b_idx = len(if_branches)
                        sub_steps = _parse_operation_tokens(
                            full_src, else_toks, registry, funcs, referenced_helpers
                        )
                        label = f"option_{chr(ord('a') + b_idx)}" if b_idx < 26 else f"option_{b_idx}"
                        options_list.append(
                            {"prompt_idx": b_idx + 1, "label": label, "steps": sub_steps}
                        )
                        branches_map[label] = sub_steps
                    steps.append(
                        {
                            "block_id": "builtin:player_choice",
                            "params": {},
                            "options": options_list,
                            "branches": branches_map,
                        }
                    )
                    idx += 2
                    continue

        # 3. Search Deck/GY to hand pattern:
        # [Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)]
        # local g=Duel.SelectMatchingCard(tp, <filter>, tp, <loc>, 0, <min>, <max>, nil)
        # if #g>0 then Duel.SendtoHand(g,nil,REASON_EFFECT); Duel.ConfirmCards(1-tp,g) end
        if re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*HINTMSG_ATOHAND\s*\)", src):
            if idx + 2 < len(stmts):
                s1 = _slice_src(full_src, stmts[idx + 1])
                s2 = _slice_src(full_src, stmts[idx + 2])
                m_sel = re.fullmatch(
                    r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil\s*\)",
                    s1,
                )
                if m_sel and "Duel.SendtoHand" in s2 and "Duel.ConfirmCards" in s2:
                    flt_ref = m_sel.group(1).strip()
                    loc = m_sel.group(2).strip()
                    cnt = int(m_sel.group(3))
                    params: dict[str, Any] = {"location": loc, "count": cnt}
                    if flt_ref.startswith("s."):
                        short_fn = flt_ref[2:]
                        if short_fn in funcs:
                            details = _extract_filter_details(funcs[short_fn].body_src)
                            if details:
                                params.update(details)
                            else:
                                params["filter_fn"] = flt_ref
                                referenced_helpers.add(short_fn)
                        else:
                            params["filter_fn"] = flt_ref
                    else:
                        params["filter_expr"] = flt_ref
                    steps.append({"block_id": "builtin:act_search_deck_to_hand", "params": params})
                    idx += 3
                    continue

        # 4. Special Summon pattern
        if (
            idx + 3 < len(stmts)
            and re.match(r"if\s+Duel\.GetLocationCount\(\s*tp\s*,\s*LOCATION_MZONE\s*\)\s*<=\s*0\s+then\s+return\s+end", src)
        ):
            s1 = _slice_src(full_src, stmts[idx + 1])
            s2 = _slice_src(full_src, stmts[idx + 2])
            s3 = _slice_src(full_src, stmts[idx + 3])
            m_sel = re.fullmatch(
                r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil\s*(?:,\s*e\s*,\s*tp\s*)?\)",
                s2,
            )
            if "HINTMSG_SPSUMMON" in s1 and m_sel and "Duel.SpecialSummon" in s3:
                flt_ref = m_sel.group(1).strip()
                loc = m_sel.group(2).strip()
                cnt = int(m_sel.group(3))
                params = {"location": loc, "count": cnt}
                if flt_ref.startswith("s.") and flt_ref[2:] in funcs:
                    details = _extract_filter_details(funcs[flt_ref[2:]].body_src)
                    if details:
                        params.update(details)
                    else:
                        params["filter_fn"] = flt_ref
                        referenced_helpers.add(flt_ref[2:])
                steps.append({"block_id": "builtin:act_special_summon", "params": params})
                idx += 4
                continue

        # 5. Linear action blocks
        m_draw = re.fullmatch(r"Duel\.Draw\(\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", src)
        if m_draw:
            steps.append(
                {
                    "block_id": "builtin:act_draw_cards",
                    "params": {"player": m_draw.group(1).strip(), "count": int(m_draw.group(2))},
                }
            )
            idx += 1
            continue

        m_dmg = re.fullmatch(r"Duel\.Damage\(\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", src)
        if m_dmg:
            steps.append(
                {
                    "block_id": "builtin:act_damage_opponent",
                    "params": {"player": m_dmg.group(1).strip(), "amount": int(m_dmg.group(2))},
                }
            )
            idx += 1
            continue

        m_rec = re.fullmatch(r"Duel\.Recover\(\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", src)
        if m_rec:
            steps.append(
                {
                    "block_id": "builtin:act_gain_lp",
                    "params": {"player": m_rec.group(1).strip(), "amount": int(m_rec.group(2))},
                }
            )
            idx += 1
            continue

        # 6. Generic if ... then ... [else ...] end -> builtin:branch_if
        if st[0].kind == "kw" and st[0].value == "if":
            if_branches, else_toks = _parse_if_branches(full_src, st)
            if len(if_branches) == 1:
                cond_src, then_toks = if_branches[0]
                cond_steps = _parse_condition_expr(cond_src, registry)
                cond_socket = (
                    cond_steps[0]
                    if len(cond_steps) == 1
                    else {"block_id": "builtin:cond_custom_lua", "params": {"code": cond_src}}
                )
                then_steps = _parse_operation_tokens(
                    full_src, then_toks, registry, funcs, referenced_helpers
                )
                else_steps = (
                    _parse_operation_tokens(
                        full_src, else_toks, registry, funcs, referenced_helpers
                    )
                    if else_toks
                    else []
                )
                steps.append(
                    {
                        "block_id": "builtin:branch_if",
                        "params": {},
                        "condition_socket": cond_socket,
                        "then_steps": then_steps,
                        "else_steps": else_steps,
                    }
                )
                idx += 1
                continue

        # 7. for_each_matching: local g=Duel.GetMatchingGroup(...) + for tc in aux.Next(g) do ... end
        m_grp = re.fullmatch(
            r"local\s+g\s*=\s*Duel\.GetMatchingGroup\(\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*nil\s*\)",
            src,
        )
        if m_grp and idx + 1 < len(stmts):
            nxt = stmts[idx + 1]
            nxt_src = _slice_src(full_src, nxt)
            m_for = re.match(r"for\s+tc\s+in\s+aux\.Next\(\s*g\s*\)\s+do\b", nxt_src)
            if m_for and nxt[-1].kind == "kw" and nxt[-1].value == "end":
                do_pos = next((k for k, t in enumerate(nxt) if t.kind == "kw" and t.value == "do"), -1)
                if do_pos != -1:
                    inner_toks = nxt[do_pos + 1 : -1]
                    inner_steps = _parse_operation_tokens(
                        full_src, inner_toks, registry, funcs, referenced_helpers
                    )
                    steps.append(
                        {
                            "block_id": "builtin:for_each_matching",
                            "params": {
                                "filter_expr": m_grp.group(1).strip(),
                                "location_self": m_grp.group(2).strip(),
                                "location_opp": m_grp.group(3).strip(),
                            },
                            "steps": inner_steps,
                        }
                    )
                    idx += 2
                    continue

        # 8. Escape hatch: preserve verbatim
        steps.append({"block_id": "builtin:raw_lua", "params": {"code": src}})
        idx += 1

    return steps


def _map_effect_category(etype: str, ecode: str, erange: str) -> str:
    t = etype.replace(" ", "")
    if "EFFECT_TYPE_ACTIVATE" in t:
        return "activate_spell"
    if "EFFECT_TYPE_IGNITION" in t:
        if "LOCATION_PZONE" in erange:
            return "pendulum_ignition"
        return "ignition"
    if "EFFECT_TYPE_QUICK_O" in t or "EFFECT_TYPE_QUICK_F" in t:
        return "quick"
    if "EFFECT_TYPE_TRIGGER_O" in t:
        return "trigger_o"
    if "EFFECT_TYPE_TRIGGER_F" in t:
        return "trigger_f"
    if t in ("EFFECT_TYPE_FIELD", "EFFECT_TYPE_SINGLE") or "EFFECT_TYPE_CONTINUOUS" in t:
        return "continuous"
    return "custom"


def _collect_referenced_s_funcs(
    code_blobs: list[str],
    funcs: dict[str, _ParsedFunc],
    already_included: set[str],
) -> dict[str, str]:
    """Transitively collect `s.<fn>` helper functions referenced in code_blobs."""
    out: dict[str, str] = {}
    queue: list[str] = []
    for blob in code_blobs:
        for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", blob):
            fn = m.group(1)
            if fn not in already_included and fn in funcs and fn not in out:
                queue.append(fn)
    while queue:
        fn = queue.pop(0)
        if fn in out or fn in already_included or fn not in funcs:
            continue
        fdef = funcs[fn]
        out[fn] = fdef.full_src
        for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", fdef.full_src):
            sub = m.group(1)
            if sub not in out and sub not in already_included and sub in funcs:
                queue.append(sub)
    return out


def parse_lua_to_program(
    lua_source: str,
    passcode: int = 0,
    name: str = "",
    block_registry: BlockRegistry | None = None,
) -> dict[str, Any]:
    """Parse compiler-emitted or hand-written YGOPro Lua into a VisualCardProgram dict."""
    registry = block_registry or BlockRegistry()
    tokens, _lex_errs = tokenize_lua(lua_source)
    helpers, funcs, prelude = _parse_top_level(lua_source, tokens)

    # Extract name/passcode from header comment if not supplied
    if not name or not passcode:
        first_line = lua_source.lstrip().splitlines()[0] if lua_source.strip() else ""
        m_hdr = re.match(r"^--\s*(.+?)\s*\((\d+)\)\s*$", first_line)
        if m_hdr:
            if not name:
                name = m_hdr.group(1).strip()
            if not passcode:
                passcode = int(m_hdr.group(2))

    effects: list[EffectGraph] = []
    init_fn = funcs.get("initial_effect")

    if init_fn is not None:
        builders: dict[str, dict[str, Any]] = {}
        init_stmts = _split_statements(init_fn.body_tokens)
        custom_counter = 0

        for st in init_stmts:
            if not st:
                continue
            src = _slice_src(lua_source, st)

            # Check for custom block pattern first (e.g. ROES.RegisterUndying / RegisterAttackPositionOnly)
            matched = registry.match_reverse_pattern(src)
            if matched:
                blk, params = matched
                custom_counter += 1
                if blk.helper_module and blk.helper_module not in helpers:
                    helpers.append(blk.helper_module)
                effects.append(
                    EffectGraph(
                        effect_id=f"c{custom_counter}",
                        description_index=None,
                        category="custom",
                        operations=[{"block_id": blk.block_id, "params": params}],
                    )
                )
                continue

            # local e1=Effect.CreateEffect(c)
            m_new = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Effect\.CreateEffect\(\s*c\s*\)", src)
            if m_new:
                var = m_new.group(1)
                builders[var] = {
                    "effect_id": var,
                    "description_index": None,
                    "type": "",
                    "code": "",
                    "range": "",
                    "properties": [],
                    "categories": [],
                    "hint_timing": [],
                    "opt": "none",
                    "count": 1,
                    "con": None,
                    "cost": None,
                    "tg": None,
                    "op": None,
                    "extra_setters": [],
                }
                continue

            # local e2=e1:Clone()
            m_clone = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*([a-zA-Z_]\w*):Clone\(\s*\)", src)
            if m_clone and m_clone.group(2) in builders:
                var, src_var = m_clone.group(1), m_clone.group(2)
                cloned = dict(builders[src_var])
                cloned["effect_id"] = var
                cloned["properties"] = list(cloned["properties"])
                cloned["categories"] = list(cloned["categories"])
                cloned["hint_timing"] = list(cloned["hint_timing"])
                cloned["extra_setters"] = list(cloned["extra_setters"])
                builders[var] = cloned
                continue

            # <var>:Set<Method>(<args>)
            m_set = re.fullmatch(r"([a-zA-Z_]\w*):Set([A-Za-z0-9_]+)\((.+)\)", src, re.DOTALL)
            if m_set and m_set.group(1) in builders:
                var, method, args_src = m_set.group(1), m_set.group(2), m_set.group(3).strip()
                b = builders[var]
                if method == "Description":
                    m_sid = re.search(r"aux\.Stringid\(\s*id\s*,\s*(\d+)\s*\)", args_src)
                    if m_sid:
                        b["description_index"] = int(m_sid.group(1))
                    else:
                        b["extra_setters"].append(src)
                elif method == "Type":
                    b["type"] = args_src
                elif method == "Code":
                    b["code"] = args_src
                elif method == "Range":
                    b["range"] = args_src
                elif method == "Property":
                    b["properties"] = [p.strip() for p in args_src.split("+") if p.strip()]
                elif method == "Category":
                    b["categories"] = [c.strip() for c in args_src.split("+") if c.strip()]
                elif method == "HintTiming":
                    b["hint_timing"] = [h.strip() for h in args_src.split(",") if h.strip()]
                elif method == "CountLimit":
                    arg_toks, _ = tokenize_lua(args_src)
                    parts = [_slice_src(args_src, a) for a in _split_top_level_args(arg_toks)]
                    cnt = _int_or_none(parts[0]) if parts else 1
                    b["count"] = cnt if cnt and cnt >= 1 else 1
                    if len(parts) == 1:
                        b["opt"] = "soft"
                    else:
                        b["opt"] = "hard"
                elif method == "Condition":
                    b["con"] = args_src
                elif method == "Cost":
                    b["cost"] = args_src
                elif method == "Target":
                    b["tg"] = args_src
                elif method == "Operation":
                    b["op"] = args_src
                else:
                    b["extra_setters"].append(src)
                continue

            # c:RegisterEffect(<var>)
            m_reg = re.fullmatch(r"c:RegisterEffect\(\s*([a-zA-Z_]\w*)\s*\)", src)
            if m_reg and m_reg.group(1) in builders:
                b = builders[m_reg.group(1)]
                cat = _map_effect_category(b["type"], b["code"], b["range"])
                referenced_helpers: set[str] = set()
                direct_handled_funcs: set[str] = {"initial_effect"}

                # Parse Condition
                conditions: list[dict[str, Any]] = []
                if b["con"]:
                    con_expr = b["con"]
                    if con_expr.startswith("s.") and con_expr[2:] in funcs:
                        fn = funcs[con_expr[2:]]
                        direct_handled_funcs.add(fn.name)
                        conditions = _parse_condition_fn(lua_source, fn.body_tokens, registry)
                    elif con_expr.startswith("function"):
                        ctoks, _ = tokenize_lua(con_expr)
                        open_p = next(k for k, t in enumerate(ctoks) if t.value == "(")
                        close_p = _find_matching_paren(ctoks, open_p)
                        conditions = _parse_condition_fn(con_expr, ctoks[close_p + 1 : -1], registry)
                    else:
                        conditions = [{"block_id": "builtin:cond_custom_lua", "params": {"code": con_expr}}]

                # Parse Cost
                costs: list[dict[str, Any]] = []
                if b["cost"]:
                    cost_expr = b["cost"]
                    if cost_expr.startswith("s.") and cost_expr[2:] in funcs:
                        fn = funcs[cost_expr[2:]]
                        direct_handled_funcs.add(fn.name)
                        costs = _parse_cost_fn(lua_source, fn.body_tokens, registry)
                    else:
                        costs = [{"block_id": "builtin:raw_lua", "params": {"code": cost_expr}}]

                # Parse Operation
                operations: list[dict[str, Any]] = []
                if b["op"]:
                    op_expr = b["op"]
                    if op_expr.startswith("s.") and op_expr[2:] in funcs:
                        fn = funcs[op_expr[2:]]
                        direct_handled_funcs.add(fn.name)
                        operations = _parse_operation_tokens(
                            lua_source, fn.body_tokens, registry, funcs, referenced_helpers
                        )
                    elif op_expr.startswith("function"):
                        otoks, _ = tokenize_lua(op_expr)
                        open_p = next(k for k, t in enumerate(otoks) if t.value == "(")
                        close_p = _find_matching_paren(otoks, open_p)
                        operations = _parse_operation_tokens(
                            op_expr, otoks[close_p + 1 : -1], registry, funcs, referenced_helpers
                        )
                    else:
                        operations = [{"block_id": "builtin:raw_lua", "params": {"code": op_expr}}]

                # Parse Target
                targets: list[dict[str, Any]] = []
                if b["tg"]:
                    tg_expr = b["tg"]
                    if tg_expr.startswith("s.") and tg_expr[2:] in funcs:
                        fn = funcs[tg_expr[2:]]
                        direct_handled_funcs.add(fn.name)
                        tg_stmts = _split_statements(fn.body_tokens)
                        # Check if compiler-style inferred target (only chk==0 + SetOperationInfo)
                        # AND all referenced custom s.* filters are already bound by structured operation steps.
                        has_raw_op = any(
                            op.get("block_id") == "builtin:raw_lua" for op in operations
                        )
                        is_simple_inferred = (
                            not has_raw_op
                            and bool(operations)
                            and all(
                                re.match(r"if\s+chk\s*==\s*0\s+then\b", _slice_src(lua_source, s_))
                                or re.match(r"Duel\.SetOperationInfo\(", _slice_src(lua_source, s_))
                                or re.match(r"Duel\.SetPossibleOperationInfo\(", _slice_src(lua_source, s_))
                                for s_ in tg_stmts
                            )
                        )
                        if not is_simple_inferred:
                            targets = [{"block_id": "builtin:raw_lua", "params": {"code": fn.body_src}}]
                            referenced_helpers.update(
                                m.group(1) for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", fn.body_src)
                            )
                        else:
                            for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", fn.body_src):
                                fn_ref = m.group(1)
                                if fn_ref in funcs and any(
                                    op.get("params", {}).get("filter_fn") == f"s.{fn_ref}"
                                    for op in operations
                                ):
                                    referenced_helpers.add(fn_ref)
                    else:
                        targets = [{"block_id": "builtin:raw_lua", "params": {"code": tg_expr}}]

                # If effect has extra setters (e.g. SetValue, SetTargetRange, SetTarget), preserve raw creation block
                raw_lua_fallback = ""
                if b["extra_setters"]:
                    raw_lines = [f"local {b['effect_id']}=Effect.CreateEffect(c)"]
                    if b["description_index"] is not None:
                        raw_lines.append(f"{b['effect_id']}:SetDescription(aux.Stringid(id,{b['description_index']}))")
                    if b["categories"]:
                        raw_lines.append(f"{b['effect_id']}:SetCategory({'+'.join(b['categories'])})")
                    if b["type"]:
                        raw_lines.append(f"{b['effect_id']}:SetType({b['type']})")
                    if b["properties"]:
                        raw_lines.append(f"{b['effect_id']}:SetProperty({'+'.join(b['properties'])})")
                    if b["code"]:
                        raw_lines.append(f"{b['effect_id']}:SetCode({b['code']})")
                    if b["range"]:
                        raw_lines.append(f"{b['effect_id']}:SetRange({b['range']})")
                    if b["hint_timing"]:
                        raw_lines.append(f"{b['effect_id']}:SetHintTiming({','.join(b['hint_timing'])})")
                    if b["opt"] == "soft":
                        raw_lines.append(f"{b['effect_id']}:SetCountLimit({b['count']})")
                    elif b["opt"] == "hard":
                        raw_lines.append(f"{b['effect_id']}:SetCountLimit({b['count']},id)")
                    for es in b["extra_setters"]:
                        raw_lines.append(es)
                    for setter_name, val in (
                        ("Condition", b["con"]),
                        ("Cost", b["cost"]),
                        ("Target", b["tg"]),
                        ("Operation", b["op"]),
                    ):
                        if val:
                            raw_lines.append(f"{b['effect_id']}:Set{setter_name}({val})")
                    raw_lines.append(f"c:RegisterEffect({b['effect_id']})")
                    raw_lua_fallback = "\n".join(raw_lines)
                    # Clear structured lanes when falling back to full raw effect block so codegen emits verbatim
                    conditions = []
                    costs = []
                    targets = []
                    operations = []
                    for val in (b["con"], b["cost"], b["tg"], b["op"], *b["extra_setters"]):
                        if isinstance(val, str):
                            for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", val):
                                referenced_helpers.add(m.group(1))

                # Collect referenced helper functions
                helper_blobs: list[str] = [raw_lua_fallback]
                for step in operations + targets + costs + conditions:
                    p = step.get("params", {})
                    if isinstance(p.get("code"), str):
                        helper_blobs.append(p["code"])
                    if isinstance(p.get("filter_fn"), str):
                        helper_blobs.append(p["filter_fn"])
                for rname in referenced_helpers:
                    if rname in funcs:
                        helper_blobs.append(f"s.{rname}")
                helper_fn_map = _collect_referenced_s_funcs(
                    helper_blobs, funcs, direct_handled_funcs - referenced_helpers
                )

                effects.append(
                    EffectGraph(
                        effect_id=b["effect_id"],
                        description_index=b["description_index"],
                        category=cat,
                        range=b["range"],
                        opt=b["opt"],
                        count=b["count"],
                        event_code=b["code"],
                        property_flags=b["properties"],
                        category_flags=b["categories"],
                        hint_timing=b["hint_timing"],
                        conditions=conditions,
                        costs=costs,
                        targets=targets,
                        operations=operations,
                        raw_lua=raw_lua_fallback,
                        helper_functions=helper_fn_map,
                    )
                )
                continue

            # Any other standalone or loop statement inside initial_effect (never dropped!)
            custom_counter += 1
            extra_blobs = [src]
            helper_fn_map = _collect_referenced_s_funcs(extra_blobs, funcs, {"initial_effect"})
            effects.append(
                EffectGraph(
                    effect_id=f"c{custom_counter}",
                    description_index=None,
                    category="custom",
                    operations=[{"block_id": "builtin:raw_lua", "params": {"code": src}}],
                    helper_functions=helper_fn_map,
                )
            )

    nodes: list[BranchNode] = []
    counter = [0]
    for eff in effects:
        _collect_branch_nodes_from_steps(eff.operations, eff.effect_id, nodes, counter)

    prog = VisualCardProgram(
        version=1,
        passcode=passcode,
        name=name,
        helpers=helpers,
        effects=effects,
        nodes=nodes,
        edges=[],
        prelude_lua="\n".join(prelude),
    )
    prog.blocks_used = prog.compute_blocks_used()
    return prog.to_dict()
