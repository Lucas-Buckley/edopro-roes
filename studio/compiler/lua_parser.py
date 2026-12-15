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
    normalize_filter_pipeline,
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
                prev = tokens[idx - 1] if idx > 0 else None
                is_loop_do = False
                if block_stack and block_stack[-1][0] in ("for", "while"):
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
        if prev.kind == "op" and prev.value in (
            "=", ",", ".", ":", "+", "-", "*", "/", "%", "^", "&", "|", "~",
            "<", ">", "==", "~=", "<=", ">=", "<<", ">>", "//", "..",
        ):
            return True
        if prev.kind == "kw" and prev.value in ("and", "or", "not", "return", "local"):
            return True
        if nxt.kind == "op" and nxt.value in (
            "(", "{", "[", ".", ":", "=", ",", "+", "-", "*", "/", "%", "^",
            "&", "|", "~", "<", ">", "==", "~=", "<=", ">=", "<<", ">>", "//", "..",
        ):
            return True
        if nxt.kind == "kw" and nxt.value in ("and", "or"):
            return True
        return False

    while i < n:
        if tokens[i].kind == "op" and tokens[i].value == ";":
            i += 1
            continue
        tok = tokens[i]

        if tok.kind == "kw" and tok.value in ("if", "for", "while", "do", "repeat", "function"):
            end_i = _find_matching_end(tokens, i)
            if tok.value == "repeat":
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

        if tok.kind == "kw" and tok.value == "local" and i + 1 < n and tokens[i + 1].kind == "kw" and tokens[i + 1].value == "function":
            end_i = _find_matching_end(tokens, i + 1)
            stmts.append(tokens[i : end_i + 1])
            i = end_i + 1
            continue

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
        m_load = re.fullmatch(r'Duel\.LoadScript\(\s*["\']([^"\']+)["\']\s*\)', src)
        if m_load:
            mod = m_load.group(1)
            if mod not in helpers:
                helpers.append(mod)
            continue
        if re.fullmatch(r"local\s+s\s*,\s*id\s*=\s*GetID\(\s*\)", src):
            continue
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


def _int_or_none(s: str) -> int | None:
    s = s.strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return None


def _split_lua_args(args_str: str) -> list[str]:
    """Split top-level comma-separated Lua arguments."""
    s = args_str.strip()
    if not s:
        return []
    toks, _ = tokenize_lua(s)
    return [_slice_src(s, a) for a in _split_top_level_args(toks)]


def _collect_step_strings(step: Any) -> list[str]:
    """Recursively collect all string values from a step and its nested branches."""
    out: list[str] = []
    if isinstance(step, str):
        out.append(step)
        return out
    if isinstance(step, list):
        for item in step:
            out.extend(_collect_step_strings(item))
        return out
    if not isinstance(step, dict):
        return out
    for v in step.get("params", {}).values() if isinstance(step.get("params"), dict) else ():
        out.extend(_collect_step_strings(v))
    if isinstance(step.get("condition_socket"), dict):
        out.extend(_collect_step_strings(step["condition_socket"]))
    for key in ("then_steps", "else_steps", "steps", "first_steps", "next_steps"):
        if isinstance(step.get(key), list):
            out.extend(_collect_step_strings(step[key]))
    if isinstance(step.get("branches"), dict):
        for bval in step["branches"].values():
            out.extend(_collect_step_strings(bval))
    if isinstance(step.get("options"), list):
        for opt in step["options"]:
            if isinstance(opt, dict) and isinstance(opt.get("steps"), list):
                out.extend(_collect_step_strings(opt["steps"]))
    return out


def _step_uses_ident_c(step: Any) -> bool:
    """Return True if any parameter or nested step references standalone Lua identifier `c`."""
    for s in _collect_step_strings(step):
        if re.search(r"(?<![.:])\bc\b", s):
            return True
    return False


def _parse_assign_or_call(
    src: str,
    tokens: list[Token],
) -> dict[str, Any] | None:
    """Parse an assignment or call statement into structured lhs/callee/args fields."""
    if not tokens:
        return None
    n = len(tokens)
    pos = 0
    is_local = False
    if tokens[0].kind == "kw" and tokens[0].value == "local":
        is_local = True
        pos = 1
        if pos >= n:
            return None
        if tokens[pos].kind == "kw" and tokens[pos].value == "function":
            return None

    # Find top-level '='
    eq_idx = -1
    pdepth = 0
    bdepth = 0
    for j in range(pos, n):
        t = tokens[j]
        if t.kind == "op" and t.value in ("(", "{", "["):
            pdepth += 1
        elif t.kind == "op" and t.value in (")", "}", "]"):
            pdepth = max(0, pdepth - 1)
        elif t.kind == "kw" and t.value in ("function", "if", "for", "while", "repeat"):
            bdepth += 1
        elif t.kind == "kw" and t.value in ("end", "until"):
            bdepth = max(0, bdepth - 1)
        elif t.kind == "op" and t.value == "=" and pdepth == 0 and bdepth == 0:
            eq_idx = j
            break

    lhs = ""
    rhs_toks = tokens[pos:]
    if eq_idx != -1:
        lhs = _slice_src(src, tokens[pos:eq_idx])
        rhs_toks = tokens[eq_idx + 1 :]
        if not lhs or not rhs_toks:
            return None
    elif is_local:
        # Uninitialized `local x[, y]`
        lhs = _slice_src(src, tokens[pos:])
        return {
            "kind": "local_uninit",
            "is_local": True,
            "lhs": lhs,
            "rhs": "",
            "is_call": False,
            "is_brace_call": False,
            "callee": "",
            "args": [],
            "args_raw": "",
        }

    rhs_src = _slice_src(src, rhs_toks)

    # Check if rhs_toks is a single call `<callee>(<args>)`, `<callee>{<tbl>}`,
    # a chained method call `<obj>:<m1>(...):<m2>(<args>)`, or a curried call `<fn>(...)(<args>)`.
    call_callee = ""
    call_args: list[str] = []
    call_args_raw = ""
    is_brace_call = False
    is_call = False
    if len(rhs_toks) >= 3:
        # Find first '(' or '{' after simple ident/./: chain
        open_idx = -1
        for k, t in enumerate(rhs_toks):
            if t.kind == "op" and t.value in ("(", "{"):
                open_idx = k
                break
            if t.kind not in ("ident", "op") or (t.kind == "op" and t.value not in (".", ":")):
                open_idx = -1
                break
        matched_open = -1
        if open_idx > 0 and _find_matching_paren(rhs_toks, open_idx) == len(rhs_toks) - 1:
            matched_open = open_idx
        elif rhs_toks[-1].kind == "op" and rhs_toks[-1].value in (")", "}"):
            # Scan backwards from closing paren/brace to find matching opening token
            close_ch = rhs_toks[-1].value
            open_ch = "(" if close_ch == ")" else "{"
            depth = 0
            cand_open = -1
            for k in range(len(rhs_toks) - 1, -1, -1):
                tk = rhs_toks[k]
                if tk.kind == "op" and tk.value == close_ch:
                    depth += 1
                elif tk.kind == "op" and tk.value == open_ch:
                    depth -= 1
                    if depth == 0:
                        cand_open = k
                        break
            if cand_open > 0:
                prev_tok = rhs_toks[cand_open - 1]
                # Ensure prefix before cand_open is a pure chain of ident / . / : / (...) / [...] (no top-level binary ops)
                prefix_ok = prev_tok.kind == "ident" or (prev_tok.kind == "op" and prev_tok.value == ")")
                if prefix_ok:
                    p_d = 0
                    for pt in rhs_toks[:cand_open]:
                        if pt.kind == "op" and pt.value in ("(", "{", "["):
                            p_d += 1
                        elif pt.kind == "op" and pt.value in (")", "}", "]"):
                            p_d = max(0, p_d - 1)
                        elif p_d == 0 and not (
                            pt.kind == "ident" or (pt.kind == "op" and pt.value in (".", ":"))
                        ):
                            prefix_ok = False
                            break
                if prefix_ok:
                    matched_open = cand_open
        if matched_open > 0:
            call_callee = _slice_src(src, rhs_toks[:matched_open])
            is_brace_call = rhs_toks[matched_open].value == "{"
            if is_brace_call:
                call_args_raw = rhs_src[len(call_callee) :].strip()
                call_args = [call_args_raw]
            else:
                inner_toks = rhs_toks[matched_open + 1 : -1]
                call_args_raw = _slice_src(src, inner_toks) if inner_toks else ""
                call_args = (
                    [_slice_src(src, a) for a in _split_top_level_args(inner_toks)]
                    if inner_toks
                    else []
                )
            is_call = True

    return {
        "kind": "assign" if eq_idx != -1 else ("call" if is_call else "expr"),
        "is_local": is_local,
        "lhs": lhs,
        "rhs": rhs_src,
        "is_call": is_call,
        "is_brace_call": is_brace_call,
        "callee": call_callee,
        "args": call_args,
        "args_raw": call_args_raw,
    }


def _split_top_level_kw(expr_src: str, kw: str) -> list[str]:
    toks, _ = tokenize_lua(expr_src)
    parts: list[str] = []
    cur: list[Token] = []
    pdepth = 0
    for tok in toks:
        if tok.kind == "op" and tok.value in ("(", "{", "["):
            pdepth += 1
        elif tok.kind == "op" and tok.value in (")", "}", "]"):
            pdepth = max(0, pdepth - 1)
        if tok.kind == "kw" and tok.value == kw and pdepth == 0:
            s = _slice_src(expr_src, cur)
            if s:
                parts.append(s)
            cur = []
        else:
            cur.append(tok)
    s = _slice_src(expr_src, cur)
    if s:
        parts.append(s)
    return parts


def _strip_outer_parens(expr: str) -> str:
    s = expr.strip()
    while s.startswith("(") and s.endswith(")"):
        toks, _ = tokenize_lua(s)
        if toks and toks[0].value == "(" and _find_matching_paren(toks, 0) == len(toks) - 1:
            s = s[1:-1].strip()
        else:
            break
    return s


def _extract_filter_pipeline(
    fn_body_src: str,
    funcs: dict[str, _ParsedFunc] | None = None,
    _depth: int = 0,
    skip_ability_checks: bool = True,
) -> dict[str, Any] | None:
    """Extract a composable FilterPipelineSpec dict from a filter body if all clauses are preset."""
    if _depth > 4:
        return None
    m_body = re.fullmatch(r"return\s+(.+)", fn_body_src.strip(), re.DOTALL)
    if not m_body:
        return None
    expr = _strip_outer_parens(m_body.group(1))
    if not expr or expr == "true":
        return None

    # Handle top-level 'or' vs 'and'
    or_parts = _split_top_level_kw(expr, "or")
    if len(or_parts) > 1:
        sub_clauses: list[dict[str, Any]] = []
        for op_part in or_parts:
            sub = _extract_filter_pipeline(
                f"return {op_part}", funcs, _depth + 1, skip_ability_checks=skip_ability_checks
            )
            if sub is None:
                return None
            sub_clauses.append(sub)
        return normalize_filter_pipeline({"combinator": "or", "clauses": sub_clauses})

    and_parts = _split_top_level_kw(expr, "and")
    spec: dict[str, Any] = {"combinator": "and"}
    clauses: list[dict[str, Any]] = []
    has_filter_clause = False

    for raw_cl in and_parts:
        cl = _strip_outer_parens(raw_cl)
        if not cl:
            continue

        # Ignore standard movement/cost/summon ability checks when codegen re-attaches them
        if skip_ability_checks and re.fullmatch(
            r"c:(?:IsAbleToHand|IsAbleToGrave|IsAbleToGraveAsCost|IsAbleToRemove|"
            r"IsAbleToRemoveAsCost|IsAbleToDeck|IsAbleToExtra|IsReleasable|IsDiscardable)\(\s*\)",
            cl,
        ):
            continue
        if skip_ability_checks and re.fullmatch(
            r"c:IsCanBeSpecialSummoned\(\s*e\s*,\s*[^,]+\s*,\s*tp\s*,\s*(?:true|false)\s*,\s*(?:true|false)(?:\s*,\s*[^)]+)?\s*\)",
            cl,
        ):
            continue

        # Referenced s.filter_N(c[,tp])
        m_sref = re.fullmatch(r"s\.([a-zA-Z_]\w*)\(\s*c(?:\s*,\s*tp)?\s*\)", cl)
        if m_sref and funcs and m_sref.group(1) in funcs:
            sub = _extract_filter_pipeline(
                funcs[m_sref.group(1)].body_src,
                funcs,
                _depth + 1,
                skip_ability_checks=skip_ability_checks,
            )
            if sub is None:
                return None
            if len(and_parts) == 1 or (not sub.get("clauses") and sub.get("combinator", "and") == "and"):
                for k, v in sub.items():
                    if k != "combinator" and k not in spec:
                        spec[k] = v
                if sub.get("clauses"):
                    clauses.extend(sub["clauses"])
            else:
                clauses.append(sub)
            has_filter_clause = True
            continue

        # Nested 'or' inside parentheses
        if _split_top_level_kw(cl, "or") and len(_split_top_level_kw(cl, "or")) > 1:
            sub = _extract_filter_pipeline(
                f"return {cl}", funcs, _depth + 1, skip_ability_checks=skip_ability_checks
            )
            if sub is None:
                return None
            clauses.append(sub)
            has_filter_clause = True
            continue

        # Negation `not (<expr>)`
        if cl.startswith("not ") or cl.startswith("not("):
            inner = _strip_outer_parens(cl[3:].strip())
            if inner == "c:IsStatus(STATUS_SUMMON_TURN|STATUS_SPSUMMON_TURN|STATUS_FLIP_SUMMON_TURN)" and "summoned_this_turn" not in spec:
                spec["summoned_this_turn"] = False
                has_filter_clause = True
                continue
            sub = _extract_filter_pipeline(
                f"return {inner}", funcs, _depth + 1, skip_ability_checks=skip_ability_checks
            )
            if sub is None:
                return None
            sub["combinator"] = "not"
            clauses.append(sub)
            has_filter_clause = True
            continue

        m_lv_b = re.fullmatch(r"c:IsLevelBelow\(\s*(\d+)\s*\)", cl)
        if m_lv_b and "max_level" not in spec:
            spec["max_level"] = int(m_lv_b.group(1))
            has_filter_clause = True
            continue

        m_lv_a = re.fullmatch(r"c:IsLevelAbove\(\s*(\d+)\s*\)", cl)
        if m_lv_a and "min_level" not in spec:
            spec["min_level"] = int(m_lv_a.group(1))
            has_filter_clause = True
            continue

        m_lv_eq = re.fullmatch(r"c:(?:IsLevel\(\s*(\d+)\s*\)|GetLevel\(\s*\)\s*==\s*(\d+))", cl)
        if m_lv_eq and "min_level" not in spec and "max_level" not in spec:
            lv = int(m_lv_eq.group(1) or m_lv_eq.group(2))
            spec["min_level"] = lv
            spec["max_level"] = lv
            has_filter_clause = True
            continue

        m_lv_gb = re.fullmatch(r"c:GetLevel\(\s*\)\s*<=\s*(\d+)", cl)
        if m_lv_gb and "max_level" not in spec:
            spec["max_level"] = int(m_lv_gb.group(1))
            has_filter_clause = True
            continue

        m_lv_ga = re.fullmatch(r"c:GetLevel\(\s*\)\s*>=\s*(\d+)", cl)
        if m_lv_ga and "min_level" not in spec:
            spec["min_level"] = int(m_lv_ga.group(1))
            has_filter_clause = True
            continue

        m_atk_b = re.fullmatch(r"c:(?:IsAttackBelow\(\s*(\d+)\s*\)|GetAttack\(\s*\)\s*<=\s*(\d+))", cl)
        if m_atk_b and "max_atk" not in spec:
            spec["max_atk"] = int(m_atk_b.group(1) or m_atk_b.group(2))
            has_filter_clause = True
            continue

        m_atk_a = re.fullmatch(r"c:(?:IsAttackAbove\(\s*(\d+)\s*\)|GetAttack\(\s*\)\s*>=\s*(\d+))", cl)
        if m_atk_a and "min_atk" not in spec:
            spec["min_atk"] = int(m_atk_a.group(1) or m_atk_a.group(2))
            has_filter_clause = True
            continue

        m_def_b = re.fullmatch(r"c:(?:IsDefenseBelow\(\s*(\d+)\s*\)|GetDefense\(\s*\)\s*<=\s*(\d+))", cl)
        if m_def_b and "max_def" not in spec:
            spec["max_def"] = int(m_def_b.group(1) or m_def_b.group(2))
            has_filter_clause = True
            continue

        m_def_a = re.fullmatch(r"c:(?:IsDefenseAbove\(\s*(\d+)\s*\)|GetDefense\(\s*\)\s*>=\s*(\d+))", cl)
        if m_def_a and "min_def" not in spec:
            spec["min_def"] = int(m_def_a.group(1) or m_def_a.group(2))
            has_filter_clause = True
            continue

        m_race = re.fullmatch(r"c:IsRace\(\s*([A-Z0-9_|]+)\s*\)", cl)
        if m_race and "race" not in spec:
            spec["race"] = m_race.group(1).strip()
            has_filter_clause = True
            continue

        m_attr = re.fullmatch(r"c:IsAttribute\(\s*([A-Z0-9_|]+)\s*\)", cl)
        if m_attr and "attribute" not in spec:
            spec["attribute"] = m_attr.group(1).strip()
            has_filter_clause = True
            continue

        m_sc = re.fullmatch(r"c:IsSetCard\(\s*([A-Za-z0-9_x]+)\s*\)", cl)
        if m_sc and "setcode" not in spec:
            spec["setcode"] = m_sc.group(1).strip()
            has_filter_clause = True
            continue

        m_code = re.fullmatch(r"c:IsCode\(\s*(\d+)\s*\)", cl)
        if m_code and "exact_code" not in spec:
            spec["exact_code"] = int(m_code.group(1))
            has_filter_clause = True
            continue

        m_lists = re.fullmatch(r"c:ListsCode\(\s*(\d+)\s*\)", cl)
        if m_lists and "mentions_name" not in spec:
            spec["mentions_name"] = int(m_lists.group(1))
            has_filter_clause = True
            continue

        if cl == "c:IsMonster()" and "card_type" not in spec:
            spec["card_type"] = "monster"
            has_filter_clause = True
            continue
        if cl == "c:IsSpell()" and "card_type" not in spec:
            spec["card_type"] = "spell"
            has_filter_clause = True
            continue
        if cl == "c:IsTrap()" and "card_type" not in spec:
            spec["card_type"] = "trap"
            has_filter_clause = True
            continue
        if cl == "c:IsSpellTrap()" and "card_type" not in spec:
            spec["card_type"] = "TYPE_SPELL|TYPE_TRAP"
            has_filter_clause = True
            continue

        m_type = re.fullmatch(r"c:IsType\(\s*([A-Z0-9_|]+)\s*\)", cl)
        if m_type:
            tval = m_type.group(1).strip()
            if "card_type" not in spec and tval in ("TYPE_MONSTER", "TYPE_SPELL", "TYPE_TRAP"):
                spec["card_type"] = tval
                has_filter_clause = True
                continue
            if "subtype" not in spec:
                spec["subtype"] = tval
                has_filter_clause = True
                continue

        if cl == "c:IsFaceup()" and "position" not in spec:
            spec["position"] = "POS_FACEUP"
            has_filter_clause = True
            continue
        if cl == "c:IsFacedown()" and "position" not in spec:
            spec["position"] = "POS_FACEDOWN"
            has_filter_clause = True
            continue
        if cl == "c:IsAttackPos()" and "position" not in spec:
            spec["position"] = "attack"
            has_filter_clause = True
            continue
        if cl == "c:IsDefensePos()" and "position" not in spec:
            spec["position"] = "defense"
            has_filter_clause = True
            continue

        m_pos = re.fullmatch(r"c:IsPosition\(\s*([A-Z0-9_|]+)\s*\)", cl)
        if m_pos and "position" not in spec:
            spec["position"] = m_pos.group(1).strip()
            has_filter_clause = True
            continue

        m_loc = re.fullmatch(r"c:IsLocation\(\s*([A-Z0-9_|]+)\s*\)", cl)
        if m_loc and "location" not in spec:
            spec["location"] = m_loc.group(1).strip()
            has_filter_clause = True
            continue

        m_ctrl = re.fullmatch(r"c:IsControler\(\s*([^)]+)\s*\)", cl)
        if m_ctrl and "controller" not in spec:
            spec["controller"] = m_ctrl.group(1).strip()
            has_filter_clause = True
            continue

        m_cnt = re.fullmatch(r"c:GetCounter\(\s*(0x[0-9a-fA-F]+|\d+)\s*\)\s*>\s*0", cl)
        if m_cnt and "has_counter" not in spec:
            spec["has_counter"] = m_cnt.group(1).strip()
            has_filter_clause = True
            continue

        if cl == "c:IsStatus(STATUS_SUMMON_TURN|STATUS_SPSUMMON_TURN|STATUS_FLIP_SUMMON_TURN)" and "summoned_this_turn" not in spec:
            spec["summoned_this_turn"] = True
            has_filter_clause = True
            continue

        # Any unrecognized clause aborts clean extraction so helper function is preserved verbatim.
        return None

    if not has_filter_clause:
        return None
    if clauses:
        spec["clauses"] = clauses
    return normalize_filter_pipeline(spec)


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


def _bind_filter_param(
    params: dict[str, Any],
    flt_ref: str,
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
    *,
    as_filter_fn: bool = True,
) -> None:
    """Attach `filter_pipeline` if cleanly extractable, else `filter_fn` or `filter_expr`."""
    if flt_ref.startswith("s."):
        short_fn = flt_ref[2:]
        if short_fn in funcs:
            fp = _extract_filter_pipeline(
                funcs[short_fn].body_src, funcs, skip_ability_checks=as_filter_fn
            )
            if fp is not None:
                params["filter_pipeline"] = fp
                return
            details = _extract_filter_details(funcs[short_fn].body_src)
            if details and as_filter_fn:
                params.update(details)
                return
            params["filter_fn" if as_filter_fn else "filter_expr"] = flt_ref
            referenced_helpers.add(short_fn)
        else:
            params["filter_fn" if as_filter_fn else "filter_expr"] = flt_ref
    else:
        params["filter_expr"] = flt_ref


def _parse_condition_expr(
    expr_src: str,
    registry: BlockRegistry,
) -> list[dict[str, Any]]:
    """Parse a Lua boolean condition expression into condition block steps."""
    clauses = _split_top_level_kw(expr_src, "and")
    steps: list[dict[str, Any]] = []
    idx = 0
    while idx < len(clauses):
        csrc = clauses[idx].strip()
        if not csrc:
            idx += 1
            continue

        # Combined two-clause hand count check:
        # (Duel.GetFieldGroupCount(p,LOCATION_HAND,0)>=mn and Duel.GetFieldGroupCount(p,LOCATION_HAND,0)<=mx)
        m_hcnt = re.fullmatch(
            r"\(\s*Duel\.GetFieldGroupCount\(\s*([^,]+)\s*,\s*LOCATION_HAND\s*,\s*0\s*\)\s*>=\s*(\d+)\s+and\s+"
            r"Duel\.GetFieldGroupCount\(\s*[^,]+\s*,\s*LOCATION_HAND\s*,\s*0\s*\)\s*<=\s*(\d+)\s*\)",
            csrc,
        )
        if m_hcnt:
            steps.append(
                {
                    "block_id": "builtin:cond_exact_cards_in_hand",
                    "params": {
                        "player": m_hcnt.group(1).strip(),
                        "min_count": int(m_hcnt.group(2)),
                        "max_count": int(m_hcnt.group(3)),
                    },
                }
            )
            idx += 1
            continue

        # Combined attacker check: Duel.GetAttacker() and Duel.GetAttacker():IsControler(p)
        if (
            idx + 1 < len(clauses)
            and re.fullmatch(r"Duel\.GetAttacker\(\s*\)", csrc)
            and re.fullmatch(r"Duel\.GetAttacker\(\s*\):IsControler\(\s*([^)]+)\s*\)", clauses[idx + 1].strip())
        ):
            m_atk = re.fullmatch(
                r"Duel\.GetAttacker\(\s*\):IsControler\(\s*([^)]+)\s*\)",
                clauses[idx + 1].strip(),
            )
            assert m_atk is not None
            steps.append(
                {
                    "block_id": "builtin:cond_attacker_check",
                    "params": {"player": m_atk.group(1).strip()},
                }
            )
            idx += 2
            continue

        # Combined chain negatable check:
        # [rp==1-tp and] re:IsActiveType(T) and Duel.IsChainNegatable(ev)
        if idx + 1 < len(clauses):
            c_next = clauses[idx + 1].strip()
            if (
                re.fullmatch(r"rp\s*==\s*1\s*-\s*tp", csrc)
                and idx + 2 < len(clauses)
                and re.fullmatch(r"re:IsActiveType\(\s*([^)]+)\s*\)", c_next)
                and re.fullmatch(r"Duel\.IsChainNegatable\(\s*ev\s*\)", clauses[idx + 2].strip())
            ):
                m_at = re.fullmatch(r"re:IsActiveType\(\s*([^)]+)\s*\)", c_next)
                assert m_at is not None
                steps.append(
                    {
                        "block_id": "builtin:cond_chain_is_monster_spell_trap",
                        "params": {"active_type": m_at.group(1).strip(), "opponent_only": True},
                    }
                )
                idx += 3
                continue
            m_at = re.fullmatch(r"re:IsActiveType\(\s*([^)]+)\s*\)", csrc)
            if m_at and re.fullmatch(r"Duel\.IsChainNegatable\(\s*ev\s*\)", c_next):
                steps.append(
                    {
                        "block_id": "builtin:cond_chain_is_monster_spell_trap",
                        "params": {"active_type": m_at.group(1).strip(), "opponent_only": False},
                    }
                )
                idx += 2
                continue

        # Opponent Main Phase: Duel.IsTurnPlayer(1-tp) and Duel.IsMainPhase()
        if re.fullmatch(
            r"\(\s*Duel\.IsTurnPlayer\(\s*1\s*-\s*tp\s*\)\s+and\s+\(?\s*Duel\.IsMainPhase\(\s*\)\s*\)?\s*\)",
            csrc,
        ):
            steps.append({"block_id": "builtin:cond_opponent_main_phase", "params": {}})
            idx += 1
            continue
        if (
            idx + 1 < len(clauses)
            and re.fullmatch(r"Duel\.IsTurnPlayer\(\s*1\s*-\s*tp\s*\)", csrc)
            and re.fullmatch(r"\(?\s*Duel\.IsMainPhase\(\s*\)\s*\)?", clauses[idx + 1].strip())
        ):
            steps.append({"block_id": "builtin:cond_opponent_main_phase", "params": {}})
            idx += 2
            continue

        # Attack target self with 0 overlay: Duel.GetAttackTarget()==e:GetHandler() and e:GetHandler():GetOverlayCount()==0
        if re.fullmatch(
            r"\(\s*Duel\.GetAttackTarget\(\s*\)\s*==\s*e:GetHandler\(\s*\)\s+and\s+e:GetHandler\(\s*\):GetOverlayCount\(\s*\)\s*==\s*0\s*\)",
            csrc,
        ):
            steps.append({"block_id": "builtin:cond_attack_target_self_no_overlay", "params": {}})
            idx += 1
            continue
        if (
            idx + 1 < len(clauses)
            and re.fullmatch(r"Duel\.GetAttackTarget\(\s*\)\s*==\s*e:GetHandler\(\s*\)", csrc)
            and re.fullmatch(r"e:GetHandler\(\s*\):GetOverlayCount\(\s*\)\s*==\s*0", clauses[idx + 1].strip())
        ):
            steps.append({"block_id": "builtin:cond_attack_target_self_no_overlay", "params": {}})
            idx += 2
            continue

        # Inline anonymous condition blocks for Ash Blossom / Decode Talker / Stardust Dragon
        if "Duel.IsChainDisablable(ev)" in csrc and "CATEGORY_TOHAND" in csrc and "LOCATION_DECK" in csrc:
            opp_only = bool(re.search(r"if\s+true\s+and\s+rp==tp", csrc))
            steps.append({"block_id": "builtin:cond_chain_includes_deck_action", "params": {"opponent_only": opp_only}})
            idx += 1
            continue
        if "EFFECT_FLAG_CARD_TARGET" in csrc and "CHAININFO_TARGET_CARDS" in csrc and "Duel.IsChainNegatable(ev)" in csrc:
            opp_only = not bool(re.search(r"\bfalse\s+and\s+rp==tp", csrc))
            steps.append({"block_id": "builtin:cond_chain_targets_your_field", "params": {"opponent_only": opp_only}})
            idx += 1
            continue
        if "Duel.IsChainNegatable(ev)" in csrc and "CATEGORY_DESTROY" in csrc and "Card.IsOnField" in csrc:
            steps.append({"block_id": "builtin:cond_chain_destroys_card_on_field", "params": {}})
            idx += 1
            continue

        matched = registry.match_reverse_pattern(csrc)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.IsMainPhase\(\s*\)", csrc):
            steps.append({"block_id": "builtin:cond_phase_main", "params": {}})
            idx += 1
            continue
        m_tp = re.fullmatch(r"Duel\.GetTurnPlayer\(\s*\)\s*==\s*(.+)", csrc)
        if m_tp:
            steps.append({"block_id": "builtin:cond_turn_player", "params": {"owner": m_tp.group(1).strip()}})
            idx += 1
            continue
        m_istp = re.fullmatch(r"Duel\.IsTurnPlayer\(\s*([^)]+)\s*\)", csrc)
        if m_istp:
            steps.append({"block_id": "builtin:cond_turn_player", "params": {"owner": m_istp.group(1).strip()}})
            idx += 1
            continue
        m_lp = re.fullmatch(r"Duel\.GetLP\(\s*tp\s*\)\s*<\s*(\d+)", csrc)
        if m_lp:
            steps.append({"block_id": "builtin:cond_lp_below", "params": {"lp": int(m_lp.group(1))}})
            idx += 1
            continue
        m_lph = re.fullmatch(r"Duel\.GetLP\(\s*tp\s*\)\s*>\s*Duel\.GetLP\(\s*1\s*-\s*tp\s*\)(?:\s*\+\s*(\d+))?", csrc)
        if m_lph:
            steps.append(
                {
                    "block_id": "builtin:cond_lp_higher",
                    "params": {"margin": int(m_lph.group(1)) if m_lph.group(1) else 0},
                }
            )
            idx += 1
            continue
        if re.fullmatch(
            r"Duel\.GetFieldGroupCount\(\s*tp\s*,\s*0\s*,\s*LOCATION_MZONE\s*\)\s*>\s*Duel\.GetFieldGroupCount\(\s*tp\s*,\s*LOCATION_MZONE\s*,\s*0\s*\)",
            csrc,
        ):
            steps.append({"block_id": "builtin:cond_opponent_controls_more", "params": {}})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.GetFieldGroupCount\(\s*tp\s*,\s*LOCATION_MZONE\s*,\s*0\s*\)\s*==\s*0", csrc):
            steps.append({"block_id": "builtin:cond_control_no_monsters", "params": {}})
            idx += 1
            continue
        if re.fullmatch(
            r"Duel\.GetFieldGroupCount\(\s*(?:tp|e:GetHandlerPlayer\(\s*\))\s*,\s*LOCATION_ONFIELD\s*,\s*0\s*\)\s*==\s*0",
            csrc,
        ):
            steps.append({"block_id": "builtin:cond_control_no_cards", "params": {}})
            idx += 1
            continue
        if re.fullmatch(r"e:GetHandler\(\s*\):IsPreviousLocation\(\s*LOCATION_ONFIELD\s*\)", csrc):
            steps.append({"block_id": "builtin:cond_left_field_to_gy", "params": {}})
            idx += 1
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
            idx += 1
            continue
        m_arch = re.fullmatch(
            r"Duel\.IsExistingMatchingCard\(\s*aux\.FaceupFilter\(\s*Card\.IsSetCard\s*,\s*([^)]+)\)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*nil\s*\)",
            csrc,
        )
        if m_arch:
            steps.append(
                {
                    "block_id": "builtin:cond_control_archetype",
                    "params": {
                        "setcode": m_arch.group(1).strip(),
                        "location": m_arch.group(2).strip(),
                        "min_count": int(m_arch.group(3)),
                    },
                }
            )
            idx += 1
            continue
        m_gy = re.fullmatch(
            r"Duel\.IsExistingMatchingCard\(\s*([^,]+)\s*,\s*tp\s*,\s*(LOCATION_GRAVE|0)\s*,\s*(0|LOCATION_GRAVE)\s*,\s*(\d+)\s*,\s*nil(?:\s*,\s*tp)?\s*\)",
            csrc,
        )
        if m_gy and (m_gy.group(2) == "LOCATION_GRAVE") != (m_gy.group(3) == "LOCATION_GRAVE"):
            steps.append(
                {
                    "block_id": "builtin:cond_gy_has_card",
                    "params": {
                        "filter_expr": m_gy.group(1).strip(),
                        "self_gy": m_gy.group(2) == "LOCATION_GRAVE",
                        "min_count": int(m_gy.group(4)),
                    },
                }
            )
            idx += 1
            continue
        m_eq = re.fullmatch(r"(.+):GetEquipCount\(\s*\)\s*>\s*0", csrc)
        if m_eq:
            steps.append(
                {
                    "block_id": "builtin:cond_card_is_equipped",
                    "params": {"target": m_eq.group(1).strip()},
                }
            )
            idx += 1
            continue
        m_fcnt = re.fullmatch(r"Duel\.GetCounter\(\s*tp\s*,\s*1\s*,\s*1\s*,\s*([^)]+)\)\s*>=\s*(\d+)", csrc)
        if m_fcnt:
            steps.append(
                {
                    "block_id": "builtin:cond_field_has_counter",
                    "params": {"counter_id": m_fcnt.group(1).strip(), "min_count": int(m_fcnt.group(2))},
                }
            )
            idx += 1
            continue
        m_tc = re.fullmatch(r"Duel\.GetTurnCount\(\s*\)\s*>=\s*(\d+)", csrc)
        if m_tc:
            steps.append({"block_id": "builtin:cond_turn_count_gte", "params": {"turn_count": int(m_tc.group(1))}})
            idx += 1
            continue
        m_st = re.fullmatch(r"e:GetHandler\(\s*\):IsSummonType\(\s*([^)]+)\s*\)", csrc)
        if m_st:
            steps.append({"block_id": "builtin:cond_summoned_type", "params": {"summon_type": m_st.group(1).strip()}})
            idx += 1
            continue

        steps.append({"block_id": "builtin:cond_custom_lua", "params": {"code": csrc}})
        idx += 1
    return steps


def _parse_condition_fn(
    fn_src: str,
    fn_tokens: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc] | None = None,
) -> list[dict[str, Any]]:
    stmts = _split_statements(fn_tokens)
    body_all = _slice_src(fn_src, fn_tokens)

    # Strip leading `local c=e:GetHandler()` or `local ph=Duel.GetCurrentPhase()`
    cleaned_stmts: list[list[Token]] = []
    used_local_c = False
    for st in stmts:
        s_txt = _slice_src(fn_src, st)
        if re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", s_txt):
            used_local_c = True
            continue
        if re.fullmatch(r"local\s+ph\s*=\s*Duel\.GetCurrentPhase\(\s*\)", s_txt):
            continue
        cleaned_stmts.append(st)

    if len(cleaned_stmts) == 1 and cleaned_stmts[0] and cleaned_stmts[0][0].kind == "kw" and cleaned_stmts[0][0].value == "return":
        expr_src = _slice_src(fn_src, cleaned_stmts[0][1:])
        if used_local_c:
            expr_src = re.sub(r"\bc\b(?=:)", "e:GetHandler()", expr_src)
            expr_src = re.sub(r"==\s*c\b", "==e:GetHandler()", expr_src)
        return _parse_condition_expr(expr_src, registry)

    # Multi-statement official condition patterns:
    # 1. Ash Blossom (`s.discon` calling `s.check(ev,re)` or checking deck categories)
    if (
        ("Duel.IsChainDisablable(ev)" in body_all or "IsChainDisablable" in body_all)
        and (
            ("CATEGORY_TOHAND" in body_all and "CATEGORY_DECKDES" in body_all)
            or (
                re.search(r"\bs\.([a-zA-Z_]\w*)\(", body_all)
                and funcs
                and any(
                    "CATEGORY_TOHAND" in funcs[m.group(1)].body_src
                    and "LOCATION_DECK" in funcs[m.group(1)].body_src
                    for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)\(", body_all)
                    if m.group(1) in funcs
                )
            )
        )
    ):
        opp_only = "rp==tp" in body_all.replace(" ", "")
        return [{"block_id": "builtin:cond_chain_includes_deck_action", "params": {"opponent_only": opp_only}}]

    # 2. Decode Talker (`s.discon` targeting card(s) you control)
    if (
        "EFFECT_FLAG_CARD_TARGET" in body_all
        and "CHAININFO_TARGET_CARDS" in body_all
        and "Duel.IsChainNegatable(ev)" in body_all
    ):
        opp_only = "rp==tp" in body_all.replace(" ", "")
        return [{"block_id": "builtin:cond_chain_targets_your_field", "params": {"opponent_only": opp_only}}]

    # 3. Stardust Dragon (`s.condition` chain would destroy card(s) on the field)
    if (
        "Duel.IsChainNegatable(ev)" in body_all
        and "CATEGORY_DESTROY" in body_all
        and "Card.IsOnField" in body_all
    ):
        return [{"block_id": "builtin:cond_chain_destroys_card_on_field", "params": {}}]

    return [{"block_id": "builtin:cond_custom_lua", "params": {"code": body_all}}]


def _try_lift_setter_expr(
    expr: str, referenced_helpers: set[str] | None = None
) -> dict[str, Any] | None:
    """Lift a setter callable/factory expression (`aux.RemainFieldCost`, `Fusion.SummonEffTG(...)`, etc.) to `proc_helper_call`."""
    e_s = expr.strip()
    if not e_s or e_s.startswith("s.") or e_s.startswith("function"):
        return None
    if referenced_helpers is not None:
        for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", e_s):
            referenced_helpers.add(m.group(1))
    if re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+", e_s):
        return {
            "block_id": "builtin:proc_helper_call",
            "params": {"helper_call": e_s, "args_expr": "", "is_ref": True, "as_setter_expr": True},
        }
    etoks, _ = tokenize_lua(e_s)
    open_p = -1
    for k, tk in enumerate(etoks):
        if tk.kind == "op" and tk.value == "(":
            open_p = k
            break
        if tk.kind not in ("ident", "op") or (tk.kind == "op" and tk.value != "."):
            open_p = -1
            break
    if open_p > 0 and _find_matching_paren(etoks, open_p) == len(etoks) - 1:
        callee = _slice_src(e_s, etoks[:open_p])
        if "." in callee:
            args_raw = _slice_src(e_s, etoks[open_p + 1 : -1]) if open_p + 1 < len(etoks) - 1 else ""
            return {
                "block_id": "builtin:proc_helper_call",
                "params": {"helper_call": callee, "args_expr": args_raw, "as_setter_expr": True},
            }
    return None


def _parse_cost_expr(
    cost_expr: str,
    lua_source: str,
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc],
    direct_handled_funcs: set[str],
    referenced_helpers: set[str],
    _depth: int = 0,
) -> list[dict[str, Any]]:
    """Parse a SetCost(...) expression (Cost.* combinators, inline functions, or s.<fn>) into cost blocks."""
    expr = cost_expr.strip()
    if not expr or _depth > 6:
        return []
    if expr.startswith("s.") and expr[2:] in funcs:
        fn = funcs[expr[2:]]
        direct_handled_funcs.add(fn.name)
        return _parse_cost_fn(
            lua_source, fn.body_tokens, registry, funcs, referenced_helpers
        )
    if expr.startswith("function"):
        ctoks, _ = tokenize_lua(expr)
        open_p = next((k for k, t in enumerate(ctoks) if t.value == "("), -1)
        if open_p != -1:
            close_p = _find_matching_paren(ctoks, open_p)
            return _parse_cost_fn(
                expr, ctoks[close_p + 1 : -1], registry, funcs, referenced_helpers
            )
    if expr in ("Cost.SelfDiscard", "Cost.SelfDiscard()"):
        return [{"block_id": "builtin:cost_discard_self", "params": {}}]
    if expr in ("Cost.SelfToGrave", "Cost.SelfToGrave()", "Cost.SelfDiscardToGrave", "Cost.SelfDiscardToGrave()"):
        return [{"block_id": "builtin:cost_send_self_to_gy", "params": {}}]
    if expr in ("Cost.SelfTribute", "Cost.SelfTribute()", "Cost.SelfRelease", "Cost.SelfRelease()"):
        return [{"block_id": "builtin:cost_tribute_self", "params": {}}]
    if expr in ("Cost.SelfBanish", "Cost.SelfBanish()", "aux.bfgcost"):
        return [{"block_id": "builtin:cost_banish_self", "params": {}}]
    if expr in ("Cost.SelfReveal", "Cost.SelfReveal()"):
        return [{"block_id": "builtin:cost_reveal_hand", "params": {"count": 1}}]
    if expr in ("Cost.PayHalfLP", "Cost.PayHalfLP()"):
        return [{"block_id": "builtin:cost_pay_half_lp", "params": {}}]
    m_clp = re.fullmatch(r"Cost\.PayLP\(\s*(\d+)\s*\)", expr)
    if m_clp:
        return [{"block_id": "builtin:cost_pay_lp", "params": {"amount": int(m_clp.group(1))}}]
    m_cdet = re.fullmatch(r"Cost\.(?:DetachFromSelf|Detach)\(\s*(\d+)(?:\s*,\s*[^)]+)?\s*\)", expr)
    if m_cdet:
        return [{"block_id": "builtin:cost_detach_xyz", "params": {"count": int(m_cdet.group(1))}}]
    if expr in ("Cost.SelfToDeck", "Cost.SelfToDeck()"):
        return [
            {"block_id": "builtin:cost_check_and_pay", "params": {"chk0_expr": "e:GetHandler():IsAbleToDeckAsCost()", "action_kind": "none"}},
            {"block_id": "builtin:act_move_cards", "params": {"action": "to_deck", "target": "e:GetHandler()", "player": "nil", "position_or_seq": "SEQ_DECKSHUFFLE", "reason": "REASON_COST"}},
        ]
    if expr in ("Cost.SelfToExtra", "Cost.SelfToExtra()"):
        return [
            {"block_id": "builtin:cost_check_and_pay", "params": {"chk0_expr": "e:GetHandler():IsAbleToExtraAsCost()", "action_kind": "none"}},
            {"block_id": "builtin:act_move_cards", "params": {"action": "to_deck", "target": "e:GetHandler()", "player": "nil", "position_or_seq": "SEQ_DECKTOP", "reason": "REASON_COST"}},
        ]
    m_crepl = re.fullmatch(r"(?:Cost\.Replaceable|aux\.CostWithReplace)\(\s*(.+)\s*\)", expr, re.DOTALL)
    if m_crepl:
        arg_toks, _ = tokenize_lua(m_crepl.group(1))
        parts = [_slice_src(m_crepl.group(1), a) for a in _split_top_level_args(arg_toks)]
        if parts:
            return _parse_cost_expr(
                parts[0], lua_source, registry, funcs, direct_handled_funcs, referenced_helpers, _depth + 1
            )
    m_cand = re.fullmatch(r"Cost\.AND\(\s*(.+)\s*\)", expr, re.DOTALL)
    if m_cand:
        arg_toks, _ = tokenize_lua(m_cand.group(1))
        parts = [_slice_src(m_cand.group(1), a) for a in _split_top_level_args(arg_toks)]
        out: list[dict[str, Any]] = []
        for p in parts:
            sub = _parse_cost_expr(
                p, lua_source, registry, funcs, direct_handled_funcs, referenced_helpers, _depth + 1
            )
            if not sub or any(s.get("block_id") == "builtin:raw_lua" for s in sub):
                lifted_and = _try_lift_setter_expr(expr, referenced_helpers)
                return [lifted_and] if lifted_and else [{"block_id": "builtin:raw_lua", "params": {"code": expr}}]
            out.extend(sub)
        return out
    m_cdisc = re.fullmatch(r"Cost\.Discard\(\s*(.*)\s*\)", expr, re.DOTALL)
    if m_cdisc:
        inner_d = m_cdisc.group(1).strip()
        if not inner_d:
            return [{"block_id": "builtin:cost_discard", "params": {"count": 1}}]
        arg_toks, _ = tokenize_lua(inner_d)
        parts = [_slice_src(inner_d, a) for a in _split_top_level_args(arg_toks)]
        flt = parts[0] if parts else "nil"
        cnt = _int_or_none(parts[2]) if len(parts) > 2 else None
        cnt = cnt if cnt and cnt >= 1 else 1
        if flt in ("nil", "aux.TRUE", "Card.IsDiscardable"):
            return [{"block_id": "builtin:cost_discard", "params": {"count": cnt}}]
        cp: dict[str, Any] = {"count": cnt}
        _bind_filter_param(cp, flt, funcs, referenced_helpers, as_filter_fn=False)
        return [{"block_id": "builtin:cost_discard_exact", "params": cp}]
    lifted = _try_lift_setter_expr(expr, referenced_helpers)
    if lifted is not None:
        return [lifted]
    return [{"block_id": "builtin:raw_lua", "params": {"code": expr}}]


def _parse_cost_fn(
    fn_src: str,
    fn_tokens: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc] | None = None,
    referenced_helpers: set[str] | None = None,
) -> list[dict[str, Any]]:
    raw_stmts = _split_statements(fn_tokens)
    stmts = [
        st
        for st in raw_stmts
        if not re.match(r"if\s+chk\s*==\s*0\s+then\b", _slice_src(fn_src, st))
        and not re.match(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", _slice_src(fn_src, st))
    ]
    steps: list[dict[str, Any]] = []
    remaining_raw: list[str] = []
    idx = 0
    while idx < len(stmts):
        src = _slice_src(fn_src, stmts[idx])
        matched = registry.match_reverse_pattern(src)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.PayLPCost\(\s*tp\s*,\s*math\.floor\(\s*Duel\.GetLP\(\s*tp\s*\)\s*/\s*2\s*\)\s*\)", src):
            steps.append({"block_id": "builtin:cost_pay_half_lp", "params": {}})
            idx += 1
            continue
        m_lp = re.fullmatch(r"Duel\.PayLPCost\(\s*tp\s*,\s*(\d+)\s*\)", src)
        if m_lp:
            steps.append({"block_id": "builtin:cost_pay_lp", "params": {"amount": int(m_lp.group(1))}})
            idx += 1
            continue
        m_disc = re.fullmatch(r"Duel\.DiscardHand\(\s*tp\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*\d+\s*,\s*[^,)]+(?:\s*,\s*[^)]+)?\s*\)", src)
        if m_disc:
            flt = m_disc.group(1).strip()
            cnt = int(m_disc.group(2))
            if flt in ("Card.IsDiscardable", "nil", "aux.TRUE"):
                steps.append({"block_id": "builtin:cost_discard", "params": {"count": cnt}})
            else:
                p: dict[str, Any] = {"count": cnt}
                _bind_filter_param(p, flt, funcs or {}, referenced_helpers if referenced_helpers is not None else set(), as_filter_fn=False)
                steps.append({"block_id": "builtin:cost_discard_exact", "params": p})
            idx += 1
            continue
        m_mill = re.fullmatch(r"Duel\.DiscardDeck\(\s*tp\s*,\s*(\d+)\s*,\s*REASON_COST\s*\)", src)
        if m_mill:
            steps.append({"block_id": "builtin:cost_mill_deck", "params": {"count": int(m_mill.group(1))}})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.SendtoGrave\(\s*(?:e:GetHandler\(\)|c)\s*,\s*REASON_COST\|REASON_DISCARD\s*\)", src):
            steps.append({"block_id": "builtin:cost_discard_self", "params": {}})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.SendtoGrave\(\s*(?:e:GetHandler\(\)|c)\s*,\s*REASON_COST\s*\)", src):
            steps.append({"block_id": "builtin:cost_send_self_to_gy", "params": {}})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.Release\(\s*(?:e:GetHandler\(\)|c)\s*,\s*REASON_COST\s*\)", src):
            steps.append({"block_id": "builtin:cost_tribute_self", "params": {}})
            idx += 1
            continue
        if re.fullmatch(r"Duel\.Remove\(\s*(?:e:GetHandler\(\)|c)\s*,\s*POS_FACEUP\s*,\s*REASON_COST\s*\)", src):
            steps.append({"block_id": "builtin:cost_banish_self", "params": {}})
            idx += 1
            continue
        m_xyz = re.fullmatch(r"(?:e:GetHandler\(\)|c):RemoveOverlayCard\(\s*tp\s*,\s*(\d+)\s*,\s*\d+\s*,\s*REASON_COST\s*\)", src)
        if m_xyz:
            steps.append({"block_id": "builtin:cost_detach_xyz", "params": {"count": int(m_xyz.group(1))}})
            idx += 1
            continue
        m_rcnt = re.fullmatch(r"(?:e:GetHandler\(\)|c):RemoveCounter\(\s*tp\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_COST\s*\)", src)
        if m_rcnt:
            steps.append(
                {
                    "block_id": "builtin:cost_remove_counter",
                    "params": {"counter_id": m_rcnt.group(1).strip(), "count": int(m_rcnt.group(2)), "from_field": False},
                }
            )
            idx += 1
            continue
        m_fcnt = re.fullmatch(r"Duel\.RemoveCounter\(\s*tp\s*,\s*1\s*,\s*1\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_COST\s*\)", src)
        if m_fcnt:
            steps.append(
                {
                    "block_id": "builtin:cost_remove_counter",
                    "params": {"counter_id": m_fcnt.group(1).strip(), "count": int(m_fcnt.group(2)), "from_field": True},
                }
            )
            idx += 1
            continue

        # Linked monster tribute cost: local lg=e:GetHandler():GetLinkedGroup() + SelectReleaseGroupCost + Duel.Release(g,REASON_COST)
        if re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*(?:e:GetHandler\(\)|c):GetLinkedGroup\(\s*\)", src) and idx + 2 < len(stmts):
            m_lg = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*(?:e:GetHandler\(\)|c):GetLinkedGroup\(\s*\)", src)
            assert m_lg is not None
            lg_var = m_lg.group(1)
            s1 = _slice_src(fn_src, stmts[idx + 1])
            s2 = _slice_src(fn_src, stmts[idx + 2])
            m_rel = re.fullmatch(
                rf"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.SelectReleaseGroupCost\(\s*tp\s*,\s*(.+?)\s*,\s*(\d+)\s*,\s*\d+\s*,\s*(?:true|false)\s*,\s*[^,]+\s*,\s*[^,]+\s*,\s*{re.escape(lg_var)}\s*\)",
                s1,
                re.DOTALL,
            )
            if m_rel and re.fullmatch(rf"Duel\.Release\(\s*{re.escape(m_rel.group(1))}\s*,\s*REASON_COST\s*\)", s2):
                flt_arg = m_rel.group(2).strip()
                cnt_l = int(m_rel.group(3))
                flt_out = "aux.TRUE"
                if flt_arg.startswith("s.") and funcs and flt_arg[2:] in funcs:
                    fbody = funcs[flt_arg[2:]].body_src.strip()
                    if not re.fullmatch(r"return\s+g:IsContains\(c\)\s+and\s+not\s+c:IsStatus\(STATUS_BATTLE_DESTROYED\)", fbody):
                        flt_out = flt_arg
                        if referenced_helpers is not None:
                            referenced_helpers.add(flt_arg[2:])
                elif "IsContains" not in flt_arg and flt_arg not in ("nil", "aux.TRUE"):
                    flt_out = flt_arg
                steps.append(
                    {
                        "block_id": "builtin:cost_tribute_linked_monster",
                        "params": {"count": cnt_l, "filter_expr": flt_out},
                    }
                )
                idx += 3
                continue

        # Generic SelectReleaseGroupCost + Duel.Release(g, REASON_COST) (field-only MZONE tribute)
        m_srel = re.fullmatch(
            r"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.SelectReleaseGroupCost\(\s*tp\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*\d+\s*,\s*false\s*,\s*[^,]+\s*,\s*([^,)]+)(?:\s*,\s*[^)]+)?\s*\)",
            src,
        )
        if m_srel and idx + 1 < len(stmts):
            gvar, flt_s, cnt_s, ex_arg = m_srel.group(1), m_srel.group(2).strip(), int(m_srel.group(3)), m_srel.group(4).strip()
            s1 = _slice_src(fn_src, stmts[idx + 1])
            if re.fullmatch(rf"Duel\.Release\(\s*{re.escape(gvar)}\s*,\s*REASON_COST\s*\)", s1):
                bid = "builtin:cost_tribute_other" if ex_arg != "nil" else "builtin:cost_tribute_monster"
                p = {"count": cnt_s}
                if flt_s not in ("nil", "aux.TRUE", "Card.IsReleasable"):
                    _bind_filter_param(p, flt_s, funcs or {}, referenced_helpers if referenced_helpers is not None else set(), as_filter_fn=False)
                steps.append({"block_id": bid, "params": p})
                idx += 2
                continue

        # Multi-statement cost patterns: Duel.Hint + local g=Duel.SelectMatchingCard + action
        if re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*HINTMSG_(?:RELEASE|REMOVE|TOGRAVE|CONFIRM)\s*\)", src) and idx + 2 < len(stmts):
            s1 = _slice_src(fn_src, stmts[idx + 1])
            s2 = _slice_src(fn_src, stmts[idx + 2])
            m_sel = re.fullmatch(
                r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*([^,)]+)(?:\s*,\s*tp)?\s*\)",
                s1,
            )
            if m_sel:
                flt, loc, cnt_s, ex_arg = m_sel.group(1).strip(), m_sel.group(2).strip(), int(m_sel.group(3)), m_sel.group(4).strip()
                r_helpers = referenced_helpers if referenced_helpers is not None else set()
                if re.fullmatch(r"Duel\.Release\(\s*g\s*,\s*REASON_COST\s*\)", s2) and loc == "LOCATION_MZONE":
                    bid = "builtin:cost_tribute_other" if ex_arg != "nil" else "builtin:cost_tribute_monster"
                    p = {"count": cnt_s}
                    _bind_filter_param(p, flt, funcs or {}, r_helpers, as_filter_fn=False)
                    steps.append({"block_id": bid, "params": p})
                    idx += 3
                    continue
                if re.fullmatch(r"Duel\.Remove\(\s*g\s*,\s*POS_FACEUP\s*,\s*REASON_COST\s*\)", s2):
                    if loc == "LOCATION_GRAVE":
                        p = {"count": cnt_s}
                        _bind_filter_param(p, flt, funcs or {}, r_helpers, as_filter_fn=False)
                        steps.append({"block_id": "builtin:cost_banish_gy", "params": p})
                    else:
                        p = {"count": cnt_s, "location": loc}
                        _bind_filter_param(p, flt, funcs or {}, r_helpers, as_filter_fn=False)
                        steps.append({"block_id": "builtin:cost_banish_hand_or_gy", "params": p})
                    idx += 3
                    continue
                if re.fullmatch(r"Duel\.SendtoGrave\(\s*g\s*,\s*REASON_COST\s*\)", s2):
                    p = {"count": cnt_s}
                    _bind_filter_param(p, flt, funcs or {}, r_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:cost_send_field_to_gy", "params": p})
                    idx += 3
                    continue
                if (
                    idx + 3 < len(stmts)
                    and re.fullmatch(r"Duel\.ConfirmCards\(\s*1\s*-\s*tp\s*,\s*g\s*\)", s2)
                    and re.fullmatch(r"Duel\.ShuffleHand\(\s*tp\s*\)", _slice_src(fn_src, stmts[idx + 3]))
                ):
                    p = {"count": cnt_s}
                    _bind_filter_param(p, flt, funcs or {}, r_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:cost_reveal_hand", "params": p})
                    idx += 4
                    continue

        remaining_raw.append(src)
        idx += 1
    if remaining_raw:
        return _parse_tokens_in_context(
            fn_src,
            fn_tokens,
            registry,
            funcs or {},
            referenced_helpers if referenced_helpers is not None else set(),
            context="cost",
        )
    return steps


_LEGACY_TARGET_COMPAT_OPS = frozenset(
    {
        "builtin:act_draw_cards",
        "builtin:act_damage_opponent",
        "builtin:act_gain_lp",
        "builtin:act_search_deck_to_hand",
        "builtin:act_special_summon",
        "builtin:act_special_summon_negated",
        "builtin:act_destroy_targets",
        "builtin:act_banish_targets",
        "builtin:act_banish_until_end_phase",
        "builtin:act_send_to_gy",
        "builtin:act_add_counter",
        "builtin:act_apply_atk_boost",
        "builtin:act_mill_cards",
        "builtin:act_shuffle_into_deck",
        "builtin:act_place_on_top_deck",
        "builtin:act_place_on_bottom_deck",
        "builtin:act_return_to_hand",
        "builtin:act_discard_opponent",
        "builtin:act_equip_to_target",
        "builtin:act_change_battle_position",
        "builtin:act_take_control",
        "builtin:act_summon_token",
        "builtin:act_negate_activation_and_destroy",
        "builtin:act_negate_effect",
        "builtin:act_negate_chain_effect",
        "builtin:act_negate_target_monster_effects",
        "builtin:act_negate_summon",
        "builtin:act_negate_attack",
        "builtin:act_spsummon_tethered",
        "builtin:act_spsummon_from_hand_or_deck_negated",
        "builtin:act_return_self_to_deck_top",
        "builtin:act_register_end_phase_revive_self",
        "builtin:act_coin_toss",
        "builtin:act_dice_roll",
        "builtin:psct_conjunction",
    }
)


def _parse_target_fn(
    fn_src: str,
    fn_tokens: list[Token],
    funcs: dict[str, _ParsedFunc],
    operations: list[dict[str, Any]],
    referenced_helpers: set[str],
    registry: BlockRegistry | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Parse `s.target` into preset target blocks or detect simple inferred target.

    Returns `(target_steps, parsed_cleanly)`.
    """
    stmts = _split_statements(fn_tokens)
    all_legacy_ops = bool(operations) and all(
        op.get("block_id") in _LEGACY_TARGET_COMPAT_OPS for op in operations
    )

    # 1. Check simple inferred target (chk==0 + SetOperationInfo / SetPossibleOperationInfo / SetTargetPlayer / SetTargetParam)
    def _is_inferred_stmt(s_src: str) -> bool:
        if re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", s_src):
            return True
        if re.match(r"if\s+chk\s*==\s*0\s+then\b", s_src):
            return True
        if re.match(r"Duel\.Set(?:Possible)?OperationInfo\(", s_src):
            return True
        if re.match(r"if\s+.+\bthen\s+Duel\.Set(?:Possible)?OperationInfo\(", s_src, re.DOTALL):
            return True
        if re.match(r"Duel\.SetTarget(?:Player|Param)\(", s_src):
            return True
        return False

    if all_legacy_ops and all(_is_inferred_stmt(_slice_src(fn_src, st)) for st in stmts):
        fn_body = _slice_src(fn_src, fn_tokens)
        for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", fn_body):
            fn_ref = m.group(1)
            if fn_ref in funcs and any(
                op.get("params", {}).get("filter_fn") == f"s.{fn_ref}"
                for op in operations
            ):
                referenced_helpers.add(fn_ref)
        return [], True

    if operations and all(
        re.fullmatch(r"if\s+chk\s*==\s*0\s+then\s+return\s+true\s+end", _slice_src(fn_src, st))
        for st in stmts
    ):
        return [], True

    # 2. Legacy structured target extraction (only when operations consume legacy target steps)
    if all_legacy_ops:
        steps: list[dict[str, Any]] = []
        remaining_raw: list[str] = []
        i = 0
        while i < len(stmts):
            src = _slice_src(fn_src, stmts[i])
            if re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", src):
                i += 1
                continue
            if re.match(r"if\s+chkc\s+then\b", src):
                i += 1
                continue
            if re.match(r"if\s+chk\s*==\s*0\s+then\b", src):
                i += 1
                continue
            if re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*HINTMSG_[A-Z0-9_]+\s*\)", src):
                i += 1
                continue

            m_cl = re.fullmatch(r"Duel\.SetChainLimit\(\s*([^)]+)\s*\)", src)
            if m_cl:
                steps.append({"block_id": "builtin:chain_limit_neither_respond", "params": {"limit_fn": m_cl.group(1).strip()}})
                i += 1
                continue

            # SelectTarget pattern
            m_st = re.fullmatch(
                r"(?:local\s+([a-zA-Z_]\w*)\s*=\s*)?Duel\.SelectTarget\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([^,)]+)(?:\s*,\s*[^)]+)?\s*\)",
                src,
            )
            if m_st:
                gvar = m_st.group(1) or "g"
                flt = m_st.group(2).strip()
                ls = m_st.group(3).strip()
                lo = m_st.group(4).strip()
                mn = int(m_st.group(5))
                mx = int(m_st.group(6))
                ex_arg = m_st.group(7).strip()
                cat = "CATEGORY_DESTROY"
                if i + 1 < len(stmts):
                    nxt_src = _slice_src(fn_src, stmts[i + 1])
                    m_info = re.fullmatch(
                        rf"Duel\.SetOperationInfo\(\s*0\s*,\s*([A-Z0-9_|]+)\s*,\s*{re.escape(gvar)}\s*,\s*[^,]+\s*,\s*[^,]+\s*,\s*[^)]+\s*\)",
                        nxt_src,
                    )
                    if m_info:
                        cat = m_info.group(1).strip()
                        i += 1
                locs_combined = f"{ls} {lo}"
                if "LOCATION_GRAVE" in locs_combined and "LOCATION_ONFIELD" not in locs_combined and "LOCATION_MZONE" not in locs_combined:
                    tbid = "builtin:target_select_gy"
                elif "LOCATION_REMOVED" in locs_combined and "LOCATION_ONFIELD" not in locs_combined and "LOCATION_MZONE" not in locs_combined:
                    tbid = "builtin:target_select_banished"
                elif any(z in locs_combined for z in ("LOCATION_ONFIELD", "LOCATION_MZONE", "LOCATION_SZONE")):
                    tbid = "builtin:target_select_field"
                else:
                    tbid = "builtin:target_card"
                tparams: dict[str, Any] = {
                    "location_self": ls,
                    "location_opp": lo,
                    "min_count": mn,
                    "max_count": mx,
                    "category": cat,
                }
                if ex_arg in ("c", "e:GetHandler()"):
                    tparams["exclude_self"] = True
                if tbid != "builtin:target_card":
                    _bind_filter_param(tparams, flt, funcs, referenced_helpers, as_filter_fn=False)
                elif flt != "aux.TRUE":
                    _bind_filter_param(tparams, flt, funcs, referenced_helpers, as_filter_fn=False)
                steps.append({"block_id": tbid, "params": tparams})
                i += 1
                continue

            # Non-targeting GetMatchingGroup + SetOperationInfo
            m_mg = re.fullmatch(
                r"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.GetMatchingGroup\(\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*nil(?:\s*,\s*tp)?\s*\)",
                src,
            )
            if m_mg and i + 1 < len(stmts):
                gvar = m_mg.group(1)
                flt = m_mg.group(2).strip()
                ls = m_mg.group(3).strip()
                lo = m_mg.group(4).strip()
                nxt_src = _slice_src(fn_src, stmts[i + 1])
                m_info = re.fullmatch(
                    rf"Duel\.SetOperationInfo\(\s*0\s*,\s*([A-Z0-9_|]+)\s*,\s*{re.escape(gvar)}\s*,\s*#{re.escape(gvar)}\s*,\s*0\s*,\s*0\s*\)",
                    nxt_src,
                )
                if m_info:
                    tparams = {
                        "location_self": ls,
                        "location_opp": lo,
                        "category": m_info.group(1).strip(),
                    }
                    _bind_filter_param(tparams, flt, funcs, referenced_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:target_all_matching", "params": tparams})
                    i += 2
                    continue

            # Skip standalone SetOperationInfo / SetPossibleOperationInfo / guarded SetOperationInfo / TargetParam
            if re.match(r"Duel\.Set(?:Possible)?OperationInfo\(", src):
                i += 1
                continue
            if re.match(r"if\s+.+\bthen\s+Duel\.Set(?:Possible)?OperationInfo\(", src, re.DOTALL):
                i += 1
                continue
            if (
                any(op.get("block_id") == "builtin:act_negate_target_monster_effects" and op.get("params", {}).get("negate_column_st") for op in operations)
                and (re.match(r"local\s+pos\s*=", src) or re.match(r"Duel\.SetTargetParam\(", src))
            ):
                i += 1
                continue

            remaining_raw.append(src)
            i += 1

        if not remaining_raw and steps:
            return steps, True

    # 3. Generalized target lifter
    reg = registry or BlockRegistry(include_defaults=False)
    gen_steps = _parse_tokens_in_context(
        fn_src, fn_tokens, reg, funcs, referenced_helpers, context="target"
    )
    return gen_steps, True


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


_SETTER_PARAM_MAP = {
    "Description": "description",
    "Category": "category",
    "Type": "effect_type",
    "Property": "property",
    "Code": "code",
    "Range": "range",
    "HintTiming": "hint_timing",
    "CountLimit": "count_limit",
    "Label": "label",
    "LabelObject": "label_object",
    "Condition": "condition_expr",
    "Cost": "cost_expr",
    "Target": "target_expr",
    "Value": "value",
    "Operation": "operation_expr",
    "Reset": "reset",
}

_GROUP_MUTATE_OPS = frozenset(
    {
        "AddCard",
        "RemoveCard",
        "Merge",
        "Sub",
        "Clear",
        "DeleteGroup",
        "KeepAlive",
        "Copy",
        "Filter",
        "GetFirst",
        "GetNext",
        "Select",
        "RandomSelect",
        "SelectWithSumEqual",
        "SelectWithSumGreater",
    }
)

_INIT_HELPER_PREFIXES = (
    "aux.",
    "Auxiliary.",
    "Duel.",
    "Fusion.",
    "Ritual.",
    "Synchro.",
    "Xyz.",
    "Link.",
    "Pendulum.",
    "Spirit.",
    "Gemini.",
    "Union.",
    "Maximum.",
)


def _builder_to_subeffect_step(
    *,
    var_name: str,
    owner: str,
    source_var: str,
    create_expr: str,
    setters: dict[str, str],
    extra_setters: list[str],
    reg_kind: str,  # "card" | "duel"
    reg_target: str,
    forced: bool,
    target_range: tuple[str, str] | None,
) -> dict[str, Any]:
    """Convert a parsed Effect builder dict into act_apply_card_modifier, act_apply_field_modifier, or act_clone_effect_modifier."""
    if source_var:
        params: dict[str, Any] = {
            "source_var": source_var,
            "var_name": var_name,
            "code": setters.get("code", ""),
            "value": setters.get("value", ""),
            "property": setters.get("property", ""),
            "target": reg_target,
            "register_mode": "duel" if reg_kind == "duel" else ("card_forced" if forced else "card"),
        }
        for k in (
            "effect_type",
            "range",
            "reset",
            "description",
            "condition_expr",
            "cost_expr",
            "target_expr",
            "operation_expr",
            "label",
            "label_object",
            "count_limit",
            "hint_timing",
            "category",
        ):
            if k in setters:
                params[k] = setters[k]
        if target_range is not None:
            params["target_range_self"] = target_range[0]
            params["target_range_opp"] = target_range[1]
        if extra_setters:
            params["extra_setters"] = list(extra_setters)
        return {"block_id": "builtin:act_clone_effect_modifier", "params": params}

    etype = setters.get("effect_type", "EFFECT_TYPE_SINGLE")
    is_field = reg_kind == "duel" or (
        "EFFECT_TYPE_FIELD" in etype.replace(" ", "") and target_range is not None
    )
    if is_field:
        params = {
            "var_name": var_name,
            "owner": owner,
            "effect_type": etype or "EFFECT_TYPE_FIELD",
            "code": setters.get("code", ""),
            "property": setters.get("property", ""),
            "target_range_self": target_range[0] if target_range else "",
            "target_range_opp": target_range[1] if target_range else "",
            "target_expr": setters.get("target_expr", ""),
            "value": setters.get("value", ""),
            "condition_expr": setters.get("condition_expr", ""),
            "operation_expr": setters.get("operation_expr", ""),
            "reset": setters.get("reset", ""),
            "player": reg_target if reg_kind == "duel" else "tp",
            "description": setters.get("description", ""),
            "count_limit": setters.get("count_limit", 0),
            "label": setters.get("label", ""),
        }
        if reg_kind == "card":
            params["register_mode"] = "card"
            params["register_target"] = reg_target
            if forced:
                params["forced"] = True
        if create_expr:
            params["create_expr"] = create_expr
        for k in ("cost_expr", "label_object", "hint_timing", "category", "range"):
            if k in setters:
                params[k] = setters[k]
        if extra_setters:
            params["extra_setters"] = list(extra_setters)
        return {"block_id": "builtin:act_apply_field_modifier", "params": params}

    params = {
        "var_name": var_name,
        "owner": owner,
        "effect_type": etype or "EFFECT_TYPE_SINGLE",
        "code": setters.get("code", ""),
        "value": setters.get("value", ""),
        "property": setters.get("property", ""),
        "range": setters.get("range", ""),
        "reset": setters.get("reset", ""),
        "target": reg_target,
        "description": setters.get("description", ""),
        "condition_expr": setters.get("condition_expr", ""),
        "forced": forced,
    }
    if create_expr:
        params["create_expr"] = create_expr
    if target_range is not None:
        params["target_range_self"] = target_range[0]
        params["target_range_opp"] = target_range[1]
    for k in (
        "cost_expr",
        "target_expr",
        "operation_expr",
        "label",
        "label_object",
        "count_limit",
        "hint_timing",
        "category",
    ):
        if k in setters:
            params[k] = setters[k]
    if extra_setters:
        params["extra_setters"] = list(extra_setters)
    return {"block_id": "builtin:act_apply_card_modifier", "params": params}


def _try_group_subeffect_builder(
    full_src: str,
    stmts: list[list[Token]],
    idx: int,
    *,
    allow_create_expr: bool = False,
) -> tuple[dict[str, Any], int] | None:
    """Group `local eN=Effect.CreateEffect(...)` / `eN=eM:Clone()` + `eN:Set*` + `RegisterEffect`."""
    if idx >= len(stmts):
        return None
    head_src = _slice_src(full_src, stmts[idx])
    var_name = ""
    owner = "e:GetHandler()"
    source_var = ""
    create_expr = ""

    m_ce = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Effect\.CreateEffect\(\s*(.+)\s*\)", head_src, re.DOTALL)
    if m_ce:
        var_name = m_ce.group(1)
        owner = m_ce.group(2).strip()
    else:
        m_cl = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*([a-zA-Z_]\w*):Clone\(\s*\)", head_src)
        if m_cl:
            var_name = m_cl.group(1)
            source_var = m_cl.group(2)
        elif allow_create_expr:
            m_proc = re.fullmatch(
                r"local\s+([a-zA-Z_]\w*)\s*=\s*((?:Fusion|Ritual|Synchro|Xyz|Link|Pendulum|Spirit|Gemini|Union|Maximum|aux)\.[A-Za-z0-9_]+\s*[\(\{].+)",
                head_src,
                re.DOTALL,
            )
            if m_proc:
                var_name = m_proc.group(1)
                create_expr = m_proc.group(2).strip()
    if not var_name:
        return None

    setters: dict[str, str] = {}
    extra_setters: list[str] = []
    target_range: tuple[str, str] | None = None
    reg_kind = ""
    reg_target = ""
    forced = False
    end_idx = -1

    for k in range(idx + 1, min(idx + 35, len(stmts))):
        ksrc = _slice_src(full_src, stmts[k])
        m_dreg = re.fullmatch(rf"Duel\.RegisterEffect\(\s*{re.escape(var_name)}\s*,\s*([^)]+)\s*\)", ksrc)
        if m_dreg:
            reg_kind = "duel"
            reg_target = m_dreg.group(1).strip()
            end_idx = k + 1
            break
        m_creg = re.fullmatch(
            rf"(.+?):RegisterEffect\(\s*{re.escape(var_name)}(?:\s*,\s*(true|false))?\s*\)",
            ksrc,
            re.DOTALL,
        )
        if m_creg:
            reg_kind = "card"
            reg_target = m_creg.group(1).strip()
            forced = m_creg.group(2) == "true"
            end_idx = k + 1
            break
        m_set = re.fullmatch(rf"{re.escape(var_name)}:Set([A-Za-z0-9_]+)\((.+)\)", ksrc, re.DOTALL)
        if not m_set:
            return None
        method, args_src = m_set.group(1), m_set.group(2).strip()
        if method == "TargetRange":
            tr_parts = _split_lua_args(args_src)
            if len(tr_parts) == 2:
                target_range = (tr_parts[0], tr_parts[1])
            else:
                extra_setters.append(f"Set{method}({args_src})")
        elif method in _SETTER_PARAM_MAP:
            setters[_SETTER_PARAM_MAP[method]] = args_src
        else:
            extra_setters.append(f"Set{method}({args_src})")

    if end_idx == -1:
        return None

    step = _builder_to_subeffect_step(
        var_name=var_name,
        owner=owner,
        source_var=source_var,
        create_expr=create_expr,
        setters=setters,
        extra_setters=extra_setters,
        reg_kind=reg_kind,
        reg_target=reg_target,
        forced=forced,
        target_range=target_range,
    )
    return step, end_idx


def _make_select_params(
    *,
    mode: str,
    var_name: str,
    is_local: bool,
    args: list[str],
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
    hint_msg: str = "0",
) -> dict[str, Any]:
    """Build params for act_select_cards or target_select_cards."""
    p: dict[str, Any] = {"var_name": var_name, "is_local": is_local, "mode": mode}
    if mode in ("first_target", "target_cards", "label_object"):
        return p
    if mode in ("field_group", "overlay_group"):
        if len(args) >= 3:
            p["player"] = args[0]
            p["loc_self"] = args[1]
            p["loc_opp"] = args[2]
        return p
    if mode == "matching_group":
        # (filter, player, ls, lo, ex[, extra...])
        flt = args[0] if len(args) > 0 else "aux.TRUE"
        p["player"] = args[1] if len(args) > 1 else "tp"
        p["loc_self"] = args[2] if len(args) > 2 else "0"
        p["loc_opp"] = args[3] if len(args) > 3 else "0"
        p["exclude"] = args[4] if len(args) > 4 else "nil"
        p["extra_args"] = ",".join(args[5:]) if len(args) > 5 else ""
        _bind_filter_param(p, flt, funcs, referenced_helpers, as_filter_fn=False)
        return p
    # select / select_target: (p, flt, p2, ls, lo, mn, mx, ex[, extra...])
    p["player"] = args[0] if len(args) > 0 else "tp"
    flt = args[1] if len(args) > 1 else "aux.TRUE"
    loc_p = args[2] if len(args) > 2 else p["player"]
    if loc_p != p["player"]:
        p["loc_player"] = loc_p
    p["loc_self"] = args[3] if len(args) > 3 else "0"
    p["loc_opp"] = args[4] if len(args) > 4 else "0"
    mn_i = _int_or_none(args[5]) if len(args) > 5 else None
    mx_i = _int_or_none(args[6]) if len(args) > 6 else None
    p["min_count"] = mn_i if mn_i is not None else (args[5] if len(args) > 5 else 1)
    p["max_count"] = mx_i if mx_i is not None else (args[6] if len(args) > 6 else 1)
    p["exclude"] = args[7] if len(args) > 7 else "nil"
    p["extra_args"] = ",".join(args[8:]) if len(args) > 8 else ""
    p["hint_msg"] = hint_msg
    _bind_filter_param(p, flt, funcs, referenced_helpers, as_filter_fn=False)
    return p


def _lift_statement_to_block(
    full_src: str,
    st: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
    *,
    context: str = "op",
) -> dict[str, Any]:
    """Lift a single Lua statement (including if/for/calls/bindings) to a preset block."""
    src = _slice_src(full_src, st)

    # 1. Control flow: `if ... then ... elseif ... else ... end`
    if st and st[0].kind == "kw" and st[0].value == "if":
        if_branches, else_toks = _parse_if_branches(full_src, st)
        if len(if_branches) == 1 and not else_toks:
            cond_src, then_toks = if_branches[0]
            then_stmts = _split_statements(then_toks)
            if (
                len(then_stmts) == 1
                and then_stmts[0]
                and then_stmts[0][0].kind == "kw"
                and then_stmts[0][0].value == "return"
            ):
                ret_expr = _slice_src(full_src, then_stmts[0][1:])
                return {
                    "block_id": "builtin:act_guard_return",
                    "params": {
                        "condition_expr": cond_src,
                        "return_expr": ret_expr,
                        "negated": False,
                    },
                }
        if if_branches:
            cur_else: list[dict[str, Any]] = (
                _parse_tokens_in_context(
                    full_src, else_toks, registry, funcs, referenced_helpers, context=context
                )
                if else_toks
                else []
            )
            node: dict[str, Any] = {}
            for cond_src, body_toks in reversed(if_branches):
                cond_steps = _parse_condition_expr(cond_src, registry)
                cond_socket = (
                    cond_steps[0]
                    if len(cond_steps) == 1
                    else {"block_id": "builtin:cond_custom_lua", "params": {"code": cond_src}}
                )
                then_steps = _parse_tokens_in_context(
                    full_src, body_toks, registry, funcs, referenced_helpers, context=context
                )
                node = {
                    "block_id": "builtin:branch_if",
                    "params": {},
                    "condition_socket": cond_socket,
                    "then_steps": then_steps,
                    "else_steps": cur_else,
                }
                cur_else = [node]
            return node

    # 2. Control flow: `for ... do ... end`
    if st and st[0].kind == "kw" and st[0].value == "for" and st[-1].kind == "kw" and st[-1].value == "end":
        do_idx = -1
        in_idx = -1
        eq_idx = -1
        pdepth = 0
        for k in range(1, len(st)):
            tk = st[k]
            if tk.kind == "op" and tk.value in ("(", "{", "["):
                pdepth += 1
            elif tk.kind == "op" and tk.value in (")", "}", "]"):
                pdepth = max(0, pdepth - 1)
            elif pdepth == 0:
                if tk.kind == "kw" and tk.value == "in" and in_idx == -1:
                    in_idx = k
                elif tk.kind == "op" and tk.value == "=" and eq_idx == -1 and in_idx == -1:
                    eq_idx = k
                elif tk.kind == "kw" and tk.value == "do":
                    do_idx = k
                    break
        if do_idx != -1:
            body_toks = st[do_idx + 1 : -1]
            body_steps = _parse_tokens_in_context(
                full_src, body_toks, registry, funcs, referenced_helpers, context=context
            )
            if in_idx != -1 and in_idx < do_idx:
                vname = full_src[st[1].start : st[in_idx].start].strip()
                iexpr = full_src[st[in_idx].end : st[do_idx].start].strip()
                return {
                    "block_id": "builtin:loop_for_each_card",
                    "params": {"var_name": vname, "iter_expr": iexpr},
                    "steps": body_steps,
                }
            if eq_idx != -1 and eq_idx < do_idx:
                vname = full_src[st[1].start : st[eq_idx].start].strip()
                bounds_src = full_src[st[eq_idx + 1].start : st[do_idx].start].strip()
                b_parts = _split_lua_args(bounds_src)
                if len(b_parts) >= 2:
                    return {
                        "block_id": "builtin:loop_numeric",
                        "params": {
                            "var_name": vname,
                            "start_expr": b_parts[0],
                            "end_expr": b_parts[1],
                            "step_expr": b_parts[2] if len(b_parts) > 2 else "1",
                        },
                        "steps": body_steps,
                    }

    # 3. Bare `return [expr]`
    if st and st[0].kind == "kw" and st[0].value == "return":
        ret_expr = _slice_src(full_src, st[1:])
        return {
            "block_id": "builtin:act_guard_return",
            "params": {"condition_expr": "true", "return_expr": ret_expr, "negated": False},
        }

    # 4. Assignment or Call statement
    parsed = _parse_assign_or_call(full_src, st)
    if parsed is None:
        return {"block_id": "builtin:raw_lua", "params": {"code": src}}

    if parsed["kind"] == "local_uninit":
        return {
            "block_id": "builtin:act_bind_value",
            "params": {"var_name": parsed["lhs"], "value_expr": "", "is_local": True, "kind": "value"},
        }

    if parsed["kind"] == "assign":
        lhs = parsed["lhs"]
        is_loc = parsed["is_local"]
        if parsed["is_call"]:
            callee = parsed["callee"]
            args = parsed["args"]
            if callee == "Duel.SelectMatchingCard" and len(args) >= 8:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": _make_select_params(
                        mode="select", var_name=lhs, is_local=is_loc, args=args, funcs=funcs, referenced_helpers=referenced_helpers
                    ),
                }
            if callee == "Duel.GetMatchingGroup" and len(args) >= 4:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": _make_select_params(
                        mode="matching_group", var_name=lhs, is_local=is_loc, args=args, funcs=funcs, referenced_helpers=referenced_helpers
                    ),
                }
            if callee == "Duel.GetFirstTarget" and not args:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": {"mode": "first_target", "var_name": lhs, "is_local": is_loc},
                }
            if callee == "Duel.GetTargetCards" and len(args) == 1 and args[0] == "e":
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": {"mode": "target_cards", "var_name": lhs, "is_local": is_loc},
                }
            if callee == "Duel.GetFieldGroup" and len(args) >= 3:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": _make_select_params(
                        mode="field_group", var_name=lhs, is_local=is_loc, args=args, funcs=funcs, referenced_helpers=referenced_helpers
                    ),
                }
            if callee == "Duel.GetOverlayGroup" and len(args) >= 3:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": _make_select_params(
                        mode="overlay_group", var_name=lhs, is_local=is_loc, args=args, funcs=funcs, referenced_helpers=referenced_helpers
                    ),
                }
            if callee == "e:GetLabelObject" and not args:
                return {
                    "block_id": "builtin:act_select_cards",
                    "params": {"mode": "label_object", "var_name": lhs, "is_local": is_loc},
                }
            if callee == "Duel.SelectTarget" and len(args) >= 8:
                tp_params = _make_select_params(
                    mode="select", var_name=lhs, is_local=is_loc, args=args, funcs=funcs, referenced_helpers=referenced_helpers
                )
                tp_params.pop("mode", None)
                tp_params["chkc_expr"] = ""
                tp_params["chk0_expr"] = ""
                return {"block_id": "builtin:target_select_cards", "params": tp_params}
            if callee == "Duel.CreateToken" and len(args) >= 2:
                return {
                    "block_id": "builtin:act_create_token",
                    "params": {"var_name": lhs, "is_local": is_loc, "player": args[0], "token_code": args[1]},
                }
            rng_modes = {
                "Duel.TossCoin": "toss_coin",
                "Duel.TossDice": "toss_dice",
                "Duel.AnnounceNumber": "announce_number",
                "Duel.AnnounceRace": "announce_race",
                "Duel.AnnounceAttribute": "announce_attribute",
                "Duel.AnnounceCard": "announce_card",
                "Duel.AnnounceLevel": "announce_level",
            }
            if callee in rng_modes and len(args) >= 1:
                return {
                    "block_id": "builtin:act_random_chance",
                    "params": {
                        "mode": rng_modes[callee],
                        "player": args[0],
                        "args_expr": ",".join(args[1:]),
                        "var_name": lhs,
                        "is_local": is_loc,
                    },
                }
        return {
            "block_id": "builtin:act_bind_value",
            "params": {"var_name": lhs, "value_expr": parsed["rhs"], "is_local": is_loc, "kind": "value"},
        }

    if parsed["kind"] != "call":
        return {"block_id": "builtin:raw_lua", "params": {"code": src}}

    callee = parsed["callee"]
    args = parsed["args"]
    args_raw = parsed["args_raw"]
    is_brace = parsed["is_brace_call"]

    if callee == "Duel.BreakEffect" and not args:
        return {"block_id": "builtin:act_break_effect", "params": {}}

    if callee == "Duel.Hint" and len(args) >= 3:
        return {
            "block_id": "builtin:act_ui_hint",
            "params": {"hint_type": args[0], "player": args[1], "message_expr": args[2]},
        }
    if callee == "aux.RegisterClientHint" and len(args) >= 6:
        return {
            "block_id": "builtin:act_ui_hint",
            "params": {
                "hint_type": "client_hint",
                "card": args[0],
                "player_arg": args[1],
                "player": args[2],
                "self_flag": args[3],
                "opp_flag": args[4],
                "message_expr": args[5],
                "reset": args[6] if len(args) > 6 else "nil",
            },
        }

    if callee == "Duel.SelectTarget" and len(args) >= 8:
        tp_params = _make_select_params(
            mode="select", var_name="", is_local=False, args=args, funcs=funcs, referenced_helpers=referenced_helpers
        )
        tp_params.pop("mode", None)
        tp_params["chkc_expr"] = ""
        tp_params["chk0_expr"] = ""
        return {"block_id": "builtin:target_select_cards", "params": tp_params}

    if callee == "Duel.SelectMatchingCard" and len(args) >= 8:
        return {
            "block_id": "builtin:act_select_cards",
            "params": _make_select_params(
                mode="select", var_name="", is_local=False, args=args, funcs=funcs, referenced_helpers=referenced_helpers
            ),
        }

    if callee in ("Duel.SetOperationInfo", "Duel.SetPossibleOperationInfo") and len(args) >= 6:
        cidx = _int_or_none(args[0])
        return {
            "block_id": "builtin:target_operation_info",
            "params": {
                "possible": callee == "Duel.SetPossibleOperationInfo",
                "chain_index": cidx if cidx is not None else args[0],
                "category": args[1],
                "targets_expr": args[2],
                "count_expr": args[3],
                "player_expr": args[4],
                "location_expr": args[5],
            },
        }
    if callee in ("Duel.SetTargetPlayer", "Duel.SetTargetParam") and len(args) == 1:
        return {
            "block_id": "builtin:target_player_param",
            "params": {
                "mode": "target_param" if callee == "Duel.SetTargetParam" else "target_player",
                "value_expr": args[0],
            },
        }
    if callee in ("Duel.SetChainLimit", "Duel.SetChainLimitTillChainEnd") and len(args) == 1:
        return {
            "block_id": "builtin:target_chain_limit",
            "params": {
                "limit_expr": args[0],
                "till_chain_end": callee == "Duel.SetChainLimitTillChainEnd",
            },
        }

    if callee in ("Duel.SpecialSummon", "Duel.SpecialSummonStep") and len(args) >= 7:
        if args[4] in ("true", "false") and args[5] in ("true", "false"):
            return {
                "block_id": "builtin:act_special_summon_card",
                "params": {
                    "target": args[0],
                    "sum_type": args[1],
                    "sum_player": args[2],
                    "target_player": args[3],
                    "ignore_cond": args[4] == "true",
                    "ignore_limit": args[5] == "true",
                    "position": args[6],
                    "zone": args[7] if len(args) > 7 else "0xff",
                    "step_only": callee == "Duel.SpecialSummonStep",
                    "complete": False,
                },
            }

    if callee == "Duel.SendtoHand" and len(args) == 3:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "to_hand", "target": args[0], "player": args[1], "reason": args[2], "confirm_to_opponent": False},
        }
    if callee == "Duel.SendtoDeck" and len(args) == 4:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "to_deck", "target": args[0], "player": args[1], "position_or_seq": args[2], "reason": args[3]},
        }
    if callee == "Duel.Remove" and len(args) == 3:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "banish", "target": args[0], "position_or_seq": args[1], "reason": args[2]},
        }
    if callee == "Duel.Destroy" and len(args) == 2:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "destroy", "target": args[0], "reason": args[1]},
        }
    if callee == "Duel.Release" and len(args) == 2:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "release", "target": args[0], "reason": args[1]},
        }
    if callee == "Duel.SendtoGrave" and len(args) == 2:
        return {
            "block_id": "builtin:act_move_cards",
            "params": {"action": "to_grave", "target": args[0], "reason": args[1]},
        }

    if callee == "Duel.ChangePosition" and len(args) >= 2:
        if len(args) == 2:
            return {
                "block_id": "builtin:act_change_position",
                "params": {"target": args[0], "pos_atk": args[1], "short_args": True},
            }
        if len(args) <= 6:
            return {
                "block_id": "builtin:act_change_position",
                "params": {
                    "target": args[0],
                    "pos_atk": args[1],
                    "pos_facedown_atk": args[2] if len(args) > 2 else args[1],
                    "pos_def": args[3] if len(args) > 3 else args[1],
                    "pos_facedown_def": args[4] if len(args) > 4 else args[1],
                    "no_flip": (args[5] == "true") if len(args) > 5 else False,
                },
            }

    if callee == "Duel.Equip" and 3 <= len(args) <= 5:
        if all(a in ("true", "false") for a in args[3:]):
            return {
                "block_id": "builtin:act_equip_card",
                "params": {
                    "player": args[0],
                    "equip_card": args[1],
                    "target_monster": args[2],
                    "up": (args[3] == "true") if len(args) > 3 else True,
                    "step": (args[4] == "true") if len(args) > 4 else False,
                },
            }

    if callee == "Duel.Overlay" and len(args) >= 2:
        return {
            "block_id": "builtin:act_xyz_overlay",
            "params": {
                "mode": "attach",
                "target": args[0],
                "materials_or_player": args[1],
                "extra_args": ",".join(args[2:]) if len(args) > 2 else "",
            },
        }

    if callee == "Duel.MoveToField" and len(args) == 6:
        return {
            "block_id": "builtin:act_place_or_set_card",
            "params": {
                "mode": "move_to_field",
                "target": args[0],
                "player": args[1],
                "dest_player": args[2],
                "location": args[3],
                "position": args[4],
                "enabled_or_seq": args[5],
            },
        }
    if callee == "Duel.SSet" and 2 <= len(args) <= 3:
        return {
            "block_id": "builtin:act_place_or_set_card",
            "params": {
                "mode": "sset",
                "player": args[0],
                "target": args[1],
                "dest_player": args[2] if len(args) > 2 else args[0],
            },
        }
    if callee == "Duel.MoveSequence" and len(args) == 2:
        return {
            "block_id": "builtin:act_place_or_set_card",
            "params": {"mode": "move_sequence", "target": args[0], "enabled_or_seq": args[1]},
        }

    if callee == "Duel.GetControl" and 2 <= len(args) <= 5:
        rc_i = _int_or_none(args[3]) if len(args) > 3 else None
        return {
            "block_id": "builtin:act_control_op",
            "params": {
                "mode": "take",
                "target": args[0],
                "player": args[1],
                "phase": args[2] if len(args) > 2 else "0",
                "reset_count": rc_i if rc_i is not None else (args[3] if len(args) > 3 else 0),
                "zone": args[4] if len(args) > 4 else "0xff",
            },
        }
    if callee == "Duel.SwapControl" and 2 <= len(args) <= 4:
        rc_i = _int_or_none(args[3]) if len(args) > 3 else None
        return {
            "block_id": "builtin:act_control_op",
            "params": {
                "mode": "swap",
                "target": args[0],
                "target2": args[1],
                "phase": args[2] if len(args) > 2 else "0",
                "reset_count": rc_i if rc_i is not None else (args[3] if len(args) > 3 else 0),
            },
        }

    if callee == "Duel.DiscardHand" and len(args) >= 5:
        mn_i = _int_or_none(args[2])
        mx_i = _int_or_none(args[3])
        p: dict[str, Any] = {
            "mode": "discard_hand",
            "player": args[0],
            "min_count": mn_i if mn_i is not None else args[2],
            "max_count": mx_i if mx_i is not None else args[3],
            "reason": args[4],
            "exclude": args[5] if len(args) > 5 else "nil",
            "extra_args": ",".join(args[6:]) if len(args) > 6 else "",
        }
        _bind_filter_param(p, args[1], funcs, referenced_helpers, as_filter_fn=False)
        return {"block_id": "builtin:act_discard_or_mill", "params": p}

    if callee == "Duel.DiscardDeck" and len(args) == 3:
        cnt_i = _int_or_none(args[1])
        return {
            "block_id": "builtin:act_discard_or_mill",
            "params": {"mode": "mill", "player": args[0], "min_count": cnt_i if cnt_i is not None else args[1], "reason": args[2]},
        }

    if callee in ("Duel.Damage", "Duel.Recover") and 3 <= len(args) <= 4:
        amt_i = _int_or_none(args[1])
        return {
            "block_id": "builtin:act_lp_op",
            "params": {
                "mode": "recover" if callee == "Duel.Recover" else "damage",
                "player": args[0],
                "amount": amt_i if amt_i is not None else args[1],
                "reason": args[2],
                "step": (args[3] == "true") if len(args) > 3 else False,
            },
        }
    if callee in ("Duel.SetLP", "Duel.PayLPCost") and len(args) == 2:
        if callee == "Duel.SetLP" and args[0] == "tp" and args[1].replace(" ", "") == "Duel.GetLP(tp)+100":
            return {"block_id": "builtin:raw_lua", "params": {"code": src}}
        amt_i = _int_or_none(args[1])
        return {
            "block_id": "builtin:act_lp_op",
            "params": {
                "mode": "set_lp" if callee == "Duel.SetLP" else "pay_lp",
                "player": args[0],
                "amount": amt_i if amt_i is not None else args[1],
            },
        }

    if callee == "Duel.RegisterFlagEffect" and 5 <= len(args) <= 6:
        rc_i = _int_or_none(args[4])
        return {
            "block_id": "builtin:act_flag_effect",
            "params": {
                "scope": "duel",
                "mode": "register",
                "target_or_player": args[0],
                "code": args[1],
                "reset": args[2],
                "property": args[3],
                "reset_count": rc_i if rc_i is not None else args[4],
                "label": args[5] if len(args) > 5 else "0",
            },
        }
    if callee == "Duel.ResetFlagEffect" and len(args) == 2:
        return {
            "block_id": "builtin:act_flag_effect",
            "params": {"scope": "duel", "mode": "reset", "target_or_player": args[0], "code": args[1]},
        }

    if callee in (
        "Duel.ConfirmDecktop",
        "Duel.SortDecktop",
        "Duel.ShuffleDeck",
        "Duel.ShuffleHand",
        "Duel.ShuffleExtra",
        "Duel.ConfirmCards",
    ) and len(args) >= 1:
        if callee == "Duel.SortDecktop" and len(args) == 3:
            return {
                "block_id": "builtin:act_deck_manip",
                "params": {"mode": "sort_decktop", "player": args[0], "target_player": args[1], "target_or_count": args[2]},
            }
        mode_map = {
            "Duel.ConfirmDecktop": "confirm_decktop",
            "Duel.ShuffleDeck": "shuffle_deck",
            "Duel.ShuffleHand": "shuffle_hand",
            "Duel.ShuffleExtra": "shuffle_extra",
            "Duel.ConfirmCards": "confirm_cards",
        }
        if callee in mode_map:
            return {
                "block_id": "builtin:act_deck_manip",
                "params": {
                    "mode": mode_map[callee],
                    "player": args[0],
                    "target_or_count": args[1] if len(args) > 1 else "1",
                },
            }

    rng_modes_call = {
        "Duel.TossCoin": "toss_coin",
        "Duel.TossDice": "toss_dice",
        "Duel.AnnounceNumber": "announce_number",
        "Duel.AnnounceRace": "announce_race",
        "Duel.AnnounceAttribute": "announce_attribute",
        "Duel.AnnounceCard": "announce_card",
        "Duel.AnnounceLevel": "announce_level",
    }
    if callee in rng_modes_call and len(args) >= 1:
        return {
            "block_id": "builtin:act_random_chance",
            "params": {
                "mode": rng_modes_call[callee],
                "player": args[0],
                "args_expr": ",".join(args[1:]),
                "var_name": "",
                "is_local": False,
            },
        }

    if callee == "Duel.NegateAttack" and not args:
        return {"block_id": "builtin:act_negate_op", "params": {"mode": "attack"}}
    if callee == "Duel.NegateActivation" and len(args) == 1:
        return {"block_id": "builtin:act_negate_op", "params": {"mode": "activation", "target_expr": args[0]}}
    if callee == "Duel.NegateEffect" and len(args) == 1:
        return {"block_id": "builtin:act_negate_op", "params": {"mode": "effect", "target_expr": args[0]}}
    if callee == "Duel.NegateRelatedChain" and len(args) == 2:
        return {"block_id": "builtin:act_negate_op", "params": {"mode": "related_chain", "target_expr": args[0], "reset": args[1]}}
    if callee == "Duel.NegateSummon" and len(args) == 1:
        return {"block_id": "builtin:act_negate_op", "params": {"mode": "summon", "target_expr": args[0]}}

    # Method calls `<target>:<Method>(args)` (including chained getters like `e:GetHandler():RegisterFlagEffect(...)`)
    if ":" in callee and callee.rsplit(":", 1)[1].isidentifier():
        tgt_obj, method = callee.rsplit(":", 1)
        if context == "init" and tgt_obj == "c":
            if method == "EnableReviveLimit" and not args:
                return {"block_id": "builtin:proc_revive_limit", "params": {}}
            return {
                "block_id": "builtin:proc_card_property",
                "params": {"method": method, "args_expr": args_raw},
            }
        if method == "RemoveOverlayCard" and len(args) == 4:
            mn_i = _int_or_none(args[1])
            mx_i = _int_or_none(args[2])
            return {
                "block_id": "builtin:act_xyz_overlay",
                "params": {
                    "mode": "detach",
                    "target": tgt_obj,
                    "materials_or_player": args[0],
                    "min_count": mn_i if mn_i is not None else args[1],
                    "max_count": mx_i if mx_i is not None else args[2],
                    "reason": args[3],
                },
            }
        if method == "AddCounter" and len(args) == 2:
            cnt_i = _int_or_none(args[1])
            return {
                "block_id": "builtin:act_counter_op",
                "params": {
                    "mode": "add",
                    "target": tgt_obj,
                    "counter_type": args[0],
                    "count": cnt_i if cnt_i is not None else args[1],
                },
            }
        if method == "RemoveCounter" and len(args) == 4:
            cnt_i = _int_or_none(args[2])
            return {
                "block_id": "builtin:act_counter_op",
                "params": {
                    "mode": "remove",
                    "target": tgt_obj,
                    "player": args[0],
                    "counter_type": args[1],
                    "count": cnt_i if cnt_i is not None else args[2],
                    "reason": args[3],
                },
            }
        if method == "RegisterFlagEffect" and 4 <= len(args) <= 5:
            rc_i = _int_or_none(args[3])
            return {
                "block_id": "builtin:act_flag_effect",
                "params": {
                    "scope": "card",
                    "mode": "register",
                    "target_or_player": tgt_obj,
                    "code": args[0],
                    "reset": args[1],
                    "property": args[2],
                    "reset_count": rc_i if rc_i is not None else args[3],
                    "label": args[4] if len(args) > 4 else "0",
                },
            }
        if method == "ResetFlagEffect" and len(args) == 1:
            return {
                "block_id": "builtin:act_flag_effect",
                "params": {"scope": "card", "mode": "reset", "target_or_player": tgt_obj, "code": args[0]},
            }
        lbl_modes = {
            "SetLabel": "set_label",
            "SetLabelObject": "set_label_object",
            "SetCardTarget": "set_card_target",
            "CancelCardTarget": "cancel_card_target",
        }
        if method in lbl_modes and len(args) == 1:
            return {
                "block_id": "builtin:act_set_effect_label",
                "params": {"mode": lbl_modes[method], "target": tgt_obj, "value_expr": args[0]},
            }
        if method in _GROUP_MUTATE_OPS and len(args) <= 1:
            return {
                "block_id": "builtin:act_group_op",
                "params": {"op": method, "target": tgt_obj, "arg_expr": args[0] if args else ""},
            }
        return {
            "block_id": "builtin:proc_helper_call",
            "params": {"helper_call": callee, "args_expr": args_raw},
        }

    # Global/namespaced helper calls (`Duel.*`, `aux.*`, `Fusion.*`, `table.*`, local fn callbacks, etc.)
    if (
        callee.startswith(_INIT_HELPER_PREFIXES)
        or callee.startswith(("s.", "table.", "math.", "string.", "Cost.", "Proc."))
        or re.fullmatch(r"[a-zA-Z_]\w*", callee)
        or re.fullmatch(r"(?:Fusion|Ritual|Synchro|Xyz|Link|Pendulum|aux|s)\.[a-zA-Z_]\w*\([^()\n]*\)", callee)
    ):
        p_hc: dict[str, Any] = {"helper_call": callee, "args_expr": args_raw}
        if is_brace:
            p_hc["brace_call"] = True
        return {"block_id": "builtin:proc_helper_call", "params": p_hc}

    return {"block_id": "builtin:raw_lua", "params": {"code": src}}


def _parse_tokens_in_context(
    full_src: str,
    tokens: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
    *,
    context: str = "op",
) -> list[dict[str, Any]]:
    """Generalized statement-list lifter shared by operations, costs, targets, and control-flow bodies."""
    if context == "op":
        return _parse_operation_tokens(full_src, tokens, registry, funcs, referenced_helpers)

    stmts = _split_statements(tokens)
    steps: list[dict[str, Any]] = []
    saw_local_c = False
    idx = 0

    while idx < len(stmts):
        st = stmts[idx]
        if not st:
            idx += 1
            continue
        src = _slice_src(full_src, st)

        if context in ("cost", "target") and re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", src):
            saw_local_c = True
            idx += 1
            continue

        matched = registry.match_reverse_pattern(src)
        if matched:
            blk, params = matched
            steps.append({"block_id": blk.block_id, "params": params})
            idx += 1
            continue

        grouped = _try_group_subeffect_builder(full_src, stmts, idx)
        if grouped is not None:
            sub_step, next_idx = grouped
            steps.append(sub_step)
            idx = next_idx
            continue

        if context == "cost":
            # Activity / Oath lock: chk==0 ActivityCount==0 followed by OATH field modifier
            m_chk_act = re.fullmatch(
                r"if\s+chk\s*==\s*0\s+then\s+return\s+(Duel\.Get(?:Custom)?ActivityCount\(.+?\)\s*==\s*0)\s+end",
                src,
                re.DOTALL,
            )
            if m_chk_act and idx + 1 < len(stmts):
                g_lock = _try_group_subeffect_builder(full_src, stmts, idx + 1)
                if g_lock is not None:
                    lock_step, next_idx = g_lock
                    lp = lock_step.get("params", {})
                    if (
                        lock_step.get("block_id") == "builtin:act_apply_field_modifier"
                        and "OATH" in str(lp.get("property", ""))
                        and lp.get("reset", "") in ("RESET_PHASE|PHASE_END", "RESET_PHASE+PHASE_END")
                        and str(lp.get("target_range_self", "")) == "1"
                        and str(lp.get("target_range_opp", "")) == "0"
                        and not lp.get("operation_expr")
                        and not lp.get("value")
                    ):
                        chk_e = m_chk_act.group(1)
                        ak = "custom"
                        cid = "id"
                        if "ACTIVITY_ATTACK" in chk_e:
                            ak = "attack"
                        elif "GetActivityCount" in chk_e and "ACTIVITY_SPSUMMON" in chk_e:
                            ak = "spsummon"
                        elif "GetActivityCount" in chk_e and "ACTIVITY_BATTLE_PHASE" in chk_e:
                            ak = "battle_phase"
                        elif "ACTIVITY_CHAIN" in chk_e:
                            ak = "chain"
                        elif "GetCustomActivityCount" in chk_e and "ACTIVITY_SPSUMMON" in chk_e:
                            ak = "custom_spsummon"
                        m_cid = re.search(r"Duel\.GetCustomActivityCount\(\s*([^,]+)", chk_e)
                        if m_cid:
                            cid = m_cid.group(1).strip()
                        steps.append(
                            {
                                "block_id": "builtin:cost_activity_lock",
                                "params": {
                                    "activity_kind": ak,
                                    "counter_id": cid,
                                    "chk0_expr": chk_e,
                                    "lock_code": lp.get("code", "EFFECT_CANNOT_SPECIAL_SUMMON"),
                                    "lock_target_expr": lp.get("target_expr") or "1",
                                    "description": lp.get("description") or "0",
                                    "property": lp.get("property", ""),
                                    "var_name": lp.get("var_name", ""),
                                },
                            }
                        )
                        idx = next_idx
                        continue

            # Generic `if chk==0 then return <expr> end`
            m_chk0 = re.fullmatch(r"if\s+chk\s*==\s*0\s+then\s+return\s+(.+?)\s+end", src, re.DOTALL)
            if m_chk0:
                chk0_expr = m_chk0.group(1).strip()
                if idx + 1 < len(stmts):
                    nxt_s = _slice_src(full_src, stmts[idx + 1])
                    m_slbl = re.fullmatch(r"e:SetLabel\(\s*(.+)\s*\)", nxt_s, re.DOTALL)
                    if m_slbl and idx + 2 == len(stmts):
                        steps.append(
                            {
                                "block_id": "builtin:cost_set_label",
                                "params": {"label_value": m_slbl.group(1).strip(), "chk0_expr": chk0_expr},
                            }
                        )
                        idx += 2
                        continue
                steps.append(
                    {
                        "block_id": "builtin:cost_check_and_pay",
                        "params": {"chk0_expr": chk0_expr, "action_kind": "none"},
                    }
                )
                idx += 1
                continue

        if context == "target":
            m_chkc = re.fullmatch(r"if\s+chkc\s+then\s+return\s+(.+?)\s+end", src, re.DOTALL)
            if m_chkc:
                chkc_expr = m_chkc.group(1).strip()
                chk0_expr = ""
                if idx + 1 < len(stmts):
                    nxt_s = _slice_src(full_src, stmts[idx + 1])
                    m_chk0 = re.fullmatch(r"if\s+chk\s*==\s*0\s+then\s+return\s+(.+?)\s+end", nxt_s, re.DOTALL)
                    if m_chk0:
                        chk0_expr = m_chk0.group(1).strip()
                        steps.append(
                            {
                                "block_id": "builtin:target_check_requirement",
                                "params": {"chkc_expr": chkc_expr, "check_expr": chk0_expr},
                            }
                        )
                        idx += 2
                        continue
                steps.append(
                    {
                        "block_id": "builtin:target_check_requirement",
                        "params": {"chkc_expr": chkc_expr, "check_expr": ""},
                    }
                )
                idx += 1
                continue

            m_chk0 = re.fullmatch(r"if\s+chk\s*==\s*0\s+then\s+return\s+(.+?)\s+end", src, re.DOTALL)
            if m_chk0:
                steps.append(
                    {
                        "block_id": "builtin:target_check_requirement",
                        "params": {"chkc_expr": "", "check_expr": m_chk0.group(1).strip()},
                    }
                )
                idx += 1
                continue

        # Hint + SelectMatchingCard / SelectTarget pairing
        if idx + 1 < len(stmts):
            p_hint = _parse_assign_or_call(full_src, st)
            p_sel = _parse_assign_or_call(full_src, stmts[idx + 1])
            if (
                p_hint
                and p_hint["kind"] == "call"
                and p_hint["callee"] == "Duel.Hint"
                and len(p_hint["args"]) >= 3
                and p_hint["args"][0] == "HINT_SELECTMSG"
                and p_sel
                and p_sel.get("is_call")
                and p_sel["callee"] in ("Duel.SelectMatchingCard", "Duel.SelectTarget")
                and len(p_sel["args"]) >= 8
                and p_sel["args"][0] == p_hint["args"][1]
            ):
                vname = p_sel["lhs"] if p_sel["kind"] == "assign" else ""
                is_loc = p_sel["is_local"] if p_sel["kind"] == "assign" else False
                if p_sel["callee"] == "Duel.SelectTarget":
                    tp_params = _make_select_params(
                        mode="select",
                        var_name=vname,
                        is_local=is_loc,
                        args=p_sel["args"],
                        funcs=funcs,
                        referenced_helpers=referenced_helpers,
                        hint_msg=p_hint["args"][2],
                    )
                    tp_params.pop("mode", None)
                    tp_params["chkc_expr"] = ""
                    tp_params["chk0_expr"] = ""
                    steps.append({"block_id": "builtin:target_select_cards", "params": tp_params})
                else:
                    steps.append(
                        {
                            "block_id": "builtin:act_select_cards",
                            "params": _make_select_params(
                                mode="select",
                                var_name=vname,
                                is_local=is_loc,
                                args=p_sel["args"],
                                funcs=funcs,
                                referenced_helpers=referenced_helpers,
                                hint_msg=p_hint["args"][2],
                            ),
                        }
                    )
                idx += 2
                continue

        lifted = _lift_statement_to_block(
            full_src, st, registry, funcs, referenced_helpers, context=context
        )
        # Collapse consecutive SendtoHand + ConfirmCards(1-tp, tgt)
        if (
            lifted.get("block_id") == "builtin:act_move_cards"
            and lifted.get("params", {}).get("action") == "to_hand"
            and not lifted.get("params", {}).get("confirm_to_opponent")
            and idx + 1 < len(stmts)
        ):
            nxt_p = _parse_assign_or_call(full_src, stmts[idx + 1])
            if (
                nxt_p
                and nxt_p["kind"] == "call"
                and nxt_p["callee"] == "Duel.ConfirmCards"
                and len(nxt_p["args"]) == 2
                and nxt_p["args"][1] == lifted["params"]["target"]
            ):
                lifted["params"]["confirm_to_opponent"] = True
                if nxt_p["args"][0] != "1-tp":
                    lifted["params"]["confirm_player"] = nxt_p["args"][0]
                steps.append(lifted)
                idx += 2
                continue

        # Collapse SpecialSummonStep + SpecialSummonComplete
        if (
            lifted.get("block_id") == "builtin:act_special_summon_card"
            and lifted.get("params", {}).get("step_only")
            and idx + 1 < len(stmts)
            and re.fullmatch(r"Duel\.SpecialSummonComplete\(\s*\)", _slice_src(full_src, stmts[idx + 1]))
        ):
            lifted["params"]["complete"] = True
            steps.append(lifted)
            idx += 2
            continue

        steps.append(lifted)
        idx += 1

    if saw_local_c and any(_step_uses_ident_c(s) for s in steps):
        steps.insert(
            0,
            {
                "block_id": "builtin:act_bind_value",
                "params": {"var_name": "c", "value_expr": "e:GetHandler()", "is_local": True, "kind": "card"},
            },
        )
    return steps


def _unwrap_conjunction_tracked_stmt(
    stmt_tokens: list[Token],
    full_src: str,
    ok_var: str,
) -> str | None:
    """Unwrap tracked `_ok_N` statements back into standard Lua statements."""
    s = _slice_src(full_src, stmt_tokens)
    m_if_int = re.fullmatch(
        rf"if\s+\((.+?)\)\s+and\s+\(\s*(Duel\.\w+\(.*\))\s*\)\s*>\s*0\s+then\s+{re.escape(ok_var)}\s*=\s*true\s+end",
        s,
        re.DOTALL,
    )
    if m_if_int:
        return f"if {m_if_int.group(1)} then {m_if_int.group(2)} end"
    m_int = re.fullmatch(
        rf"if\s+\(\s*(Duel\.\w+\(.*\))\s*\)\s*>\s*0\s+then\s+{re.escape(ok_var)}\s*=\s*true\s+end",
        s,
        re.DOTALL,
    )
    if m_int:
        return m_int.group(1)
    m_bool = re.fullmatch(
        rf"if\s+(Duel\.\w+\(.*\))\s+then\s+{re.escape(ok_var)}\s*=\s*true\s+end",
        s,
        re.DOTALL,
    )
    if m_bool:
        return m_bool.group(1)
    return None


def _try_lift_maxx_c_op(
    full_src: str,
    stmts: list[list[Token]],
    funcs: dict[str, _ParsedFunc],
) -> dict[str, Any] | None:
    """Detect Maxx 'C' style EVENT_SPSUMMON_SUCCESS + EVENT_CHAIN_SOLVED draw registration."""
    if len(stmts) < 6:
        return None
    joined = "\n".join(_slice_src(full_src, st) for st in stmts)
    if (
        "EVENT_SPSUMMON_SUCCESS" not in joined
        or "EVENT_CHAIN_SOLVED" not in joined
        or "Duel.RegisterEffect(" not in joined
    ):
        return None
    # Verify all statements are local c, local eN=Effect.CreateEffect, eN:Set*, or Duel.RegisterEffect
    for st in stmts:
        s_txt = _slice_src(full_src, st)
        if not (
            re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", s_txt)
            or re.fullmatch(r"local\s+[a-zA-Z_]\w*\s*=\s*Effect\.CreateEffect\(\s*[^)]+\s*\)", s_txt)
            or re.fullmatch(r"[a-zA-Z_]\w*:Set[A-Za-z0-9_]+\(.+\)", s_txt, re.DOTALL)
            or re.fullmatch(r"Duel\.RegisterEffect\(\s*[a-zA-Z_]\w*\s*,\s*tp\s*\)", s_txt)
        ):
            return None

    draw_cnt: int | None = None
    m_inline = re.search(r"Duel\.Draw\(\s*[a-zA-Z_]\w*\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", joined)
    if m_inline:
        draw_cnt = int(m_inline.group(1))
    else:
        for m_fn in re.finditer(r"SetOperation\(\s*s\.([a-zA-Z_]\w*)\s*\)", joined):
            fn_name = m_fn.group(1)
            if fn_name in funcs:
                m_d = re.search(r"Duel\.Draw\(\s*tp\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", funcs[fn_name].body_src)
                if m_d:
                    draw_cnt = int(m_d.group(1))
                    break
    if draw_cnt is None:
        return None
    return {"block_id": "builtin:act_draw_on_opponent_spsummon", "params": {"count": draw_cnt}}


def _parse_operation_tokens(
    full_src: str,
    op_tokens: list[Token],
    registry: BlockRegistry,
    funcs: dict[str, _ParsedFunc],
    referenced_helpers: set[str],
) -> list[dict[str, Any]]:
    """Parse Lua operation statements into linear blocks and nested branch nodes."""
    stmts = _split_statements(op_tokens)
    maxx_hit = _try_lift_maxx_c_op(full_src, stmts, funcs)
    if maxx_hit is not None:
        return [maxx_hit]

    steps: list[dict[str, Any]] = []
    saw_local_c = False
    idx = 0

    while idx < len(stmts):
        st = stmts[idx]
        if not st:
            idx += 1
            continue
        src = _slice_src(full_src, st)

        if re.fullmatch(r"local\s+c\s*=\s*e:GetHandler\(\s*\)", src):
            saw_local_c = True
            idx += 1
            continue

        # 0a. Inline End Phase self-revive registration (compiled act_register_end_phase_revive_self)
        m_rev_init = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Effect\.CreateEffect\(\s*c\s*\)", src)
        if m_rev_init:
            rvar = m_rev_init.group(1)
            end_reg_idx = -1
            rev_pos = "POS_FACEUP"
            is_revive_seq = False
            for k in range(idx + 1, min(idx + 15, len(stmts))):
                ksrc = _slice_src(full_src, stmts[k])
                if re.fullmatch(rf"c:RegisterEffect\(\s*{re.escape(rvar)}\s*\)", ksrc):
                    seq_txt = "\n".join(_slice_src(full_src, stmts[j]) for j in range(idx, k + 1))
                    if "EVENT_PHASE+PHASE_END" in seq_txt and "LOCATION_GRAVE" in seq_txt and "Duel.SpecialSummon(" in seq_txt:
                        m_rpos = re.search(r"Duel\.SpecialSummon\([^,]+,\s*0\s*,\s*\w+\s*,\s*\w+\s*,\s*false\s*,\s*false\s*,\s*([A-Z_]+)\s*\)", seq_txt)
                        if m_rpos:
                            rev_pos = m_rpos.group(1)
                        is_revive_seq = True
                        end_reg_idx = k
                    break
                if not re.match(rf"^{re.escape(rvar)}:Set", ksrc):
                    break
            if is_revive_seq and end_reg_idx != -1:
                steps.append({"block_id": "builtin:act_register_end_phase_revive_self", "params": {"position": rev_pos}})
                idx = end_reg_idx + 1
                continue

        # 0b. Player-target GetChainInfo(0,CHAININFO_TARGET_PLAYER,CHAININFO_TARGET_PARAM)
        m_ptg = re.fullmatch(
            r"local\s+([a-zA-Z_]\w*)\s*,\s*([a-zA-Z_]\w*)\s*=\s*Duel\.GetChainInfo\(\s*0\s*,\s*CHAININFO_TARGET_PLAYER\s*,\s*CHAININFO_TARGET_PARAM\s*\)",
            src,
        )
        if m_ptg and idx + 1 < len(stmts):
            p_var, d_var = m_ptg.group(1), m_ptg.group(2)
            used_later = any(
                re.search(rf"\b(?:{re.escape(p_var)}|{re.escape(d_var)})\b", _slice_src(full_src, s))
                for s in stmts[idx + 2 :]
            )
            nxt_src = _slice_src(full_src, stmts[idx + 1])
            if not used_later and re.fullmatch(rf"Duel\.Draw\(\s*{re.escape(p_var)}\s*,\s*{re.escape(d_var)}\s*,\s*REASON_EFFECT\s*\)", nxt_src):
                steps.append({"block_id": "builtin:act_draw_cards", "params": {"player": "__TARGET_PLAYER__", "count": "__TARGET_PARAM__"}})
                idx += 2
                continue
            if not used_later and re.fullmatch(rf"Duel\.Damage\(\s*{re.escape(p_var)}\s*,\s*{re.escape(d_var)}\s*,\s*REASON_EFFECT\s*\)", nxt_src):
                steps.append({"block_id": "builtin:act_damage_opponent", "params": {"player": "__TARGET_PLAYER__", "amount": "__TARGET_PARAM__"}})
                idx += 2
                continue
            if not used_later and re.fullmatch(rf"Duel\.Recover\(\s*{re.escape(p_var)}\s*,\s*{re.escape(d_var)}\s*,\s*REASON_EFFECT\s*\)", nxt_src):
                steps.append({"block_id": "builtin:act_gain_lp", "params": {"player": "__TARGET_PLAYER__", "amount": "__TARGET_PARAM__"}})
                idx += 2
                continue
            if not used_later and re.fullmatch(rf"Duel\.DiscardDeck\(\s*{re.escape(p_var)}\s*,\s*{re.escape(d_var)}\s*,\s*REASON_EFFECT\s*\)", nxt_src):
                steps.append({"block_id": "builtin:act_mill_cards", "params": {"player": "__TARGET_PLAYER__", "count": "__TARGET_PARAM__"}})
                idx += 2
                continue

        # 0. PSCT conjunction pattern: `local _ok_N=false ... if _ok_N then ... end`
        m_ok_init = re.fullmatch(r"local\s+(_ok_\d+)\s*=\s*false", src)
        if m_ok_init:
            ok_var = m_ok_init.group(1)
            end_if_idx = -1
            for k in range(idx + 1, len(stmts)):
                ksrc = _slice_src(full_src, stmts[k])
                if re.match(rf"if\s+{re.escape(ok_var)}\s+then\b", ksrc):
                    end_if_idx = k
                    break
            if end_if_idx != -1:
                rebuilt_parts: list[str] = []
                for j in range(idx + 1, end_if_idx):
                    unwrapped = _unwrap_conjunction_tracked_stmt(stmts[j], full_src, ok_var)
                    if unwrapped is not None:
                        rebuilt_parts.append(unwrapped)
                    else:
                        rebuilt_parts.append(_slice_src(full_src, stmts[j]))
                first_src_rebuilt = "\n".join(rebuilt_parts)
                first_rebuilt_toks, _ = tokenize_lua(first_src_rebuilt)
                first_steps = _parse_operation_tokens(
                    first_src_rebuilt, first_rebuilt_toks, registry, funcs, referenced_helpers
                )
                if_branches, _ = _parse_if_branches(full_src, stmts[end_if_idx])
                next_toks = if_branches[0][1] if if_branches else []
                kind = "and_if_you_do"
                next_stmts = _split_statements(next_toks)
                if next_stmts and _slice_src(full_src, next_stmts[0]) == "Duel.BreakEffect()":
                    kind = "then"
                    next_toks = [t for s_ in next_stmts[1:] for t in s_]
                next_steps = _parse_operation_tokens(
                    full_src, next_toks, registry, funcs, referenced_helpers
                )
                steps.append(
                    {
                        "block_id": "builtin:psct_conjunction",
                        "params": {"kind": kind},
                        "first_steps": first_steps,
                        "next_steps": next_steps,
                    }
                )
                idx = end_if_idx + 1
                continue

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
        if re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*HINTMSG_ATOHAND\s*\)", src):
            if idx + 2 < len(stmts):
                s1 = _slice_src(full_src, stmts[idx + 1])
                s2 = _slice_src(full_src, stmts[idx + 2])
                m_sel = re.fullmatch(
                    r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil(?:\s*,\s*tp)?\s*\)",
                    s1,
                )
                if m_sel and "Duel.SendtoHand" in s2 and "Duel.ConfirmCards" in s2:
                    flt_ref = m_sel.group(1).strip()
                    loc = m_sel.group(2).strip()
                    cnt = int(m_sel.group(3))
                    params: dict[str, Any] = {"location": loc, "count": cnt}
                    _bind_filter_param(params, flt_ref, funcs, referenced_helpers, as_filter_fn=True)
                    steps.append({"block_id": "builtin:act_search_deck_to_hand", "params": params})
                    idx += 3
                    continue

        # 3b. Generic Hint + SelectMatchingCard + Destroy/Remove/SendtoGrave/SendtoHand
        m_hint_act = re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*(HINTMSG_(?:DESTROY|REMOVE|TOGRAVE|RTOHAND|POSCHANGE))\s*\)", src)
        if m_hint_act and idx + 2 < len(stmts):
            s1 = _slice_src(full_src, stmts[idx + 1])
            s2 = _slice_src(full_src, stmts[idx + 2])
            m_sel = re.fullmatch(
                r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil(?:\s*,\s*tp)?\s*\)",
                s1,
            )
            if m_sel:
                flt_ref, ls, lo, cnt = m_sel.group(1).strip(), m_sel.group(2).strip(), m_sel.group(3).strip(), int(m_sel.group(4))
                if "Duel.Destroy(" in s2:
                    p = {"location_self": ls, "location_opp": lo, "count": cnt}
                    if flt_ref != "aux.TRUE":
                        _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:act_destroy_targets", "params": p})
                    idx += 3
                    continue
                m_rem = re.search(r"Duel\.Remove\(\s*g\s*,\s*([A-Z0-9_|]+)\s*,\s*REASON_EFFECT\s*\)", s2)
                if m_rem:
                    p = {"location_self": ls, "location_opp": lo, "count": cnt, "position": m_rem.group(1).strip()}
                    if flt_ref != "Card.IsAbleToRemove":
                        _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:act_banish_targets", "params": p})
                    idx += 3
                    continue
                if "Duel.SendtoGrave(" in s2:
                    p = {"location_self": ls, "location_opp": lo, "count": cnt}
                    if flt_ref != "Card.IsAbleToGrave":
                        _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:act_send_to_gy", "params": p})
                    idx += 3
                    continue
                if "Duel.SendtoHand(" in s2 and "Duel.ConfirmCards" not in s2:
                    p = {"location_self": ls, "location_opp": lo, "count": cnt}
                    if flt_ref != "Card.IsAbleToHand":
                        _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                    steps.append({"block_id": "builtin:act_return_to_hand", "params": p})
                    idx += 3
                    continue

        # 4. Special Summon pattern (matching card, including Tour Guide negated SS)
        if re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*tp\s*,\s*HINTMSG_SPSUMMON\s*\)", src) and idx + 2 < len(stmts):
            s1 = _slice_src(full_src, stmts[idx + 1])
            s2 = _slice_src(full_src, stmts[idx + 2])
            m_sel = re.fullmatch(
                r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*(.+?)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil\s*(?:,\s*e\s*,\s*tp\s*)?\)",
                s1,
                re.DOTALL,
            )
            if m_sel and (
                re.match(r"^(?:if\s+#g\s*>\s*0\s+then\s+)?Duel\.SpecialSummon\(", s2)
            ):
                flt_ref = m_sel.group(1).strip()
                loc = m_sel.group(2).strip()
                cnt = int(m_sel.group(3))
                params = {"location": loc, "count": cnt}
                _bind_filter_param(params, flt_ref, funcs, referenced_helpers, as_filter_fn=True)
                steps.append({"block_id": "builtin:act_special_summon", "params": params})
                idx += 3
                continue

        if (
            idx + 3 < len(stmts)
            and re.match(r"if\s+Duel\.GetLocationCount\(\s*tp\s*,\s*LOCATION_MZONE\s*\)\s*<=\s*0\s+then\s+return\s+end", src)
        ):
            s1 = _slice_src(full_src, stmts[idx + 1])
            s2 = _slice_src(full_src, stmts[idx + 2])
            s3 = _slice_src(full_src, stmts[idx + 3])
            m_sel = re.fullmatch(
                r"local\s+g\s*=\s*Duel\.SelectMatchingCard\(\s*tp\s*,\s*(.+?)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*0\s*,\s*(\d+)\s*,\s*\d+\s*,\s*nil\s*(?:,\s*e\s*,\s*tp\s*)?\)",
                s2,
                re.DOTALL,
            )
            if "HINTMSG_SPSUMMON" in s1 and m_sel:
                flt_ref = m_sel.group(1).strip()
                loc = m_sel.group(2).strip()
                cnt = int(m_sel.group(3))
                # Tour Guide / negated SS from Hand or Deck:
                # local tc=g:GetFirst(); if tc and Duel.SpecialSummonStep(...) then ... EFFECT_DISABLE ... end; Duel.SpecialSummonComplete()
                if (
                    idx + 5 < len(stmts)
                    and re.fullmatch(r"local\s+tc\s*=\s*g:GetFirst\(\s*\)", s3)
                    and "Duel.SpecialSummonStep(" in _slice_src(full_src, stmts[idx + 4])
                    and "EFFECT_DISABLE" in _slice_src(full_src, stmts[idx + 4])
                    and re.fullmatch(r"Duel\.SpecialSummonComplete\(\s*\)", _slice_src(full_src, stmts[idx + 5]))
                ):
                    s4 = _slice_src(full_src, stmts[idx + 4])
                    m_pos = re.search(r"Duel\.SpecialSummonStep\([^,]+,\s*0\s*,\s*tp\s*,\s*tp\s*,\s*(?:true|false)\s*,\s*(?:true|false)\s*,\s*([A-Z0-9_|]+)\s*\)", s4)
                    pos = m_pos.group(1) if m_pos else "POS_FACEUP"
                    no_syn = "EFFECT_CANNOT_BE_SYNCHRO_MATERIAL" in s4
                    params: dict[str, Any] = {
                        "location": loc,
                        "position": pos,
                        "cannot_be_synchro_material": no_syn,
                    }
                    # Unwrap compiled inline `function(sc) return (...) (sc) and sc:IsCanBeSpecialSummoned(...) end`
                    m_inline_sc = re.fullmatch(
                        r"function\(\s*sc\s*\)\s*return\s+\((.+?)\)\(\s*sc\s*\)\s+and\s+sc:IsCanBeSpecialSummoned\(.+\)\s+end",
                        flt_ref,
                        re.DOTALL,
                    )
                    if m_inline_sc:
                        flt_ref = m_inline_sc.group(1).strip()
                    _bind_filter_param(params, flt_ref, funcs, referenced_helpers, as_filter_fn=True)
                    steps.append({"block_id": "builtin:act_spsummon_from_hand_or_deck_negated", "params": params})
                    idx += 6
                    continue
                if "Duel.SpecialSummon(" in s3:
                    params = {"location": loc, "count": cnt}
                    _bind_filter_param(params, flt_ref, funcs, referenced_helpers, as_filter_fn=True)
                    steps.append({"block_id": "builtin:act_special_summon", "params": params})
                    idx += 4
                    continue

        # 4b. Targeted Special Summon pattern (`if Duel.GetLocationCount...` + `Duel.GetTargetCards(e)` + `Duel.SpecialSummon`)
        if (
            idx + 2 < len(stmts)
            and re.match(r"if\s+Duel\.GetLocationCount\(\s*tp\s*,\s*LOCATION_MZONE\s*\)\s*<=\s*0\s+then\s+return\s+end", src)
            and re.fullmatch(r"local\s+tg\s*=\s*Duel\.GetTargetCards\(\s*e\s*\)", _slice_src(full_src, stmts[idx + 1]))
            and re.search(r"Duel\.SpecialSummon\(\s*tg\s*,\s*0\s*,\s*tp\s*,\s*tp\s*,\s*(true|false)\s*,\s*false\s*,\s*POS_FACEUP\s*\)", _slice_src(full_src, stmts[idx + 2]))
        ):
            m_ign = re.search(r"Duel\.SpecialSummon\(\s*tg\s*,\s*0\s*,\s*tp\s*,\s*tp\s*,\s*(true|false)", _slice_src(full_src, stmts[idx + 2]))
            assert m_ign is not None
            steps.append(
                {
                    "block_id": "builtin:act_special_summon",
                    "params": {"ignore_cond": m_ign.group(1) == "true"},
                }
            )
            idx += 3
            continue

        # 4c. Target resolution: `local tc=Duel.GetFirstTarget()` + `if tc[:IsRelateToEffect(e)] then ... end`
        m_ftg = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.GetFirstTarget\(\s*\)", src)
        if m_ftg and idx + 1 < len(stmts):
            tvar = m_ftg.group(1)
            s1 = _slice_src(full_src, stmts[idx + 1])

            # Call of the Haunted tethered Special Summon:
            # if [tc and ]tc:IsRelateToEffect(e) and Duel.SpecialSummonStep(tc,0,tp,tp,ign,false,pos) and c:IsRelateToEffect(e) then c:SetCardTarget(tc) end; Duel.SpecialSummonComplete()
            m_teth = re.fullmatch(
                rf"if\s+(?:{re.escape(tvar)}\s+and\s+)?{re.escape(tvar)}:IsRelateToEffect\(\s*e\s*\)\s+and\s+Duel\.SpecialSummonStep\(\s*{re.escape(tvar)}\s*,\s*0\s*,\s*tp\s*,\s*tp\s*,\s*(true|false)\s*,\s*false\s*,\s*([A-Z0-9_|]+)\s*\)\s+and\s+c:IsRelateToEffect\(\s*e\s*\)\s+then\s+c:SetCardTarget\(\s*{re.escape(tvar)}\s*\)\s+end",
                s1,
                re.DOTALL,
            )
            if (
                m_teth
                and idx + 2 < len(stmts)
                and re.fullmatch(r"Duel\.SpecialSummonComplete\(\s*\)", _slice_src(full_src, stmts[idx + 2]))
            ):
                steps.append(
                    {
                        "block_id": "builtin:act_spsummon_tethered",
                        "params": {
                            "position": m_teth.group(2).strip(),
                            "ignore_cond": m_teth.group(1) == "true",
                        },
                    }
                )
                idx += 3
                continue

            # Effect Veiler / Infinite Impermanence monster effect negation:
            m_neg_if = re.fullmatch(
                rf"if\s+(?:{re.escape(tvar)}\s+and\s+)?{re.escape(tvar)}:IsFaceup\(\s*\)\s+and\s+{re.escape(tvar)}:IsRelateToEffect\(\s*e\s*\)(?:.+?)?\s+then\s+(.+?)\s+end",
                s1,
                re.DOTALL,
            )
            if m_neg_if and "Duel.NegateRelatedChain" in m_neg_if.group(1) and "EFFECT_DISABLE" in m_neg_if.group(1):
                inner_neg = m_neg_if.group(1)
                m_rst = re.search(r"e1:SetReset\(\s*([^)]+)\s*\)", inner_neg)
                rst = m_rst.group(1).strip() if m_rst else "RESETS_STANDARD_PHASE_END"
                neg_col = "POS_FACEDOWN" in inner_neg and ("GetSequence" in inner_neg or "EFFECT_DISABLE_TRAPMONSTER" in inner_neg)
                steps.append(
                    {
                        "block_id": "builtin:act_negate_target_monster_effects",
                        "params": {
                            "target": tvar,
                            "reset": rst,
                            "negate_column_st": neg_col,
                        },
                    }
                )
                idx += 2
                continue

            m_rel_if = re.fullmatch(
                rf"if\s+(?:{re.escape(tvar)}\s+and\s+)?(?:{re.escape(tvar)}:IsFaceup\(\s*\)\s+and\s+)?{re.escape(tvar)}:IsRelateToEffect\(\s*e\s*\)(?:\s+and\s+{re.escape(tvar)}:IsFaceup\(\s*\))?\s+then\s+(.+?)\s+end",
                s1,
                re.DOTALL,
            )
            if m_rel_if:
                inner = m_rel_if.group(1).strip()
                if re.fullmatch(rf"Duel\.Destroy\(\s*{re.escape(tvar)}\s*,\s*REASON_EFFECT\s*\)", inner):
                    steps.append({"block_id": "builtin:act_destroy_targets", "params": {}})
                    idx += 2
                    continue
                m_rem = re.fullmatch(rf"Duel\.Remove\(\s*{re.escape(tvar)}\s*,\s*([A-Z0-9_|]+)\s*,\s*REASON_EFFECT\s*\)", inner)
                if m_rem:
                    steps.append({"block_id": "builtin:act_banish_targets", "params": {"position": m_rem.group(1).strip()}})
                    idx += 2
                    continue
                if re.fullmatch(rf"Duel\.SendtoHand\(\s*{re.escape(tvar)}\s*,\s*nil\s*,\s*REASON_EFFECT\s*\)", inner):
                    steps.append({"block_id": "builtin:act_return_to_hand", "params": {}})
                    idx += 2
                    continue
                if re.fullmatch(rf"Duel\.SendtoGrave\(\s*{re.escape(tvar)}\s*,\s*REASON_EFFECT\s*\)", inner):
                    steps.append({"block_id": "builtin:act_send_to_gy", "params": {"target": "tc", "target_ref": "that target"}})
                    idx += 2
                    continue
                m_td = re.fullmatch(rf"Duel\.SendtoDeck\(\s*{re.escape(tvar)}\s*,\s*nil\s*,\s*(SEQ_DECKSHUFFLE|SEQ_DECKTOP|SEQ_DECKBOTTOM)\s*,\s*REASON_EFFECT\s*\)", inner)
                if m_td:
                    seq_bid = {
                        "SEQ_DECKSHUFFLE": "builtin:act_shuffle_into_deck",
                        "SEQ_DECKTOP": "builtin:act_place_on_top_deck",
                        "SEQ_DECKBOTTOM": "builtin:act_place_on_bottom_deck",
                    }[m_td.group(1)]
                    steps.append({"block_id": seq_bid, "params": {}})
                    idx += 2
                    continue
                m_ss = re.fullmatch(
                    rf"Duel\.SpecialSummon\(\s*{re.escape(tvar)}\s*,\s*[^,]+\s*,\s*tp\s*,\s*tp\s*,\s*(true|false)\s*,\s*false\s*,\s*(POS_[A-Z0-9_|]+)\s*\)",
                    inner,
                )
                if m_ss:
                    steps.append({"block_id": "builtin:act_special_summon", "params": {"ignore_cond": m_ss.group(1) == "true"}})
                    idx += 2
                    continue
                m_pos = re.fullmatch(rf"Duel\.ChangePosition\(\s*{re.escape(tvar)}\s*,\s*([A-Z0-9_|]+)\s*\)", inner)
                if m_pos:
                    steps.append({"block_id": "builtin:act_change_battle_position", "params": {"position": m_pos.group(1).strip()}})
                    idx += 2
                    continue
                m_ctrl = re.fullmatch(rf"Duel\.GetControl\(\s*{re.escape(tvar)}\s*,\s*tp(?:\s*,\s*([A-Z0-9_+]+)\s*,\s*1)?\s*\)", inner)
                if m_ctrl:
                    steps.append(
                        {
                            "block_id": "builtin:act_take_control",
                            "params": {
                                "until_phase": m_ctrl.group(1).strip() if m_ctrl.group(1) else "PHASE_END",
                                "permanent": m_ctrl.group(1) is None,
                            },
                        }
                    )
                    idx += 2
                    continue

        # 4d. Target cards group resolution: `local tg=Duel.GetTargetCards(e)` + `if #tg>0 then ... end`
        if re.fullmatch(r"local\s+tg\s*=\s*Duel\.GetTargetCards\(\s*e\s*\)", src) and idx + 1 < len(stmts):
            s1 = _slice_src(full_src, stmts[idx + 1])
            m_tg_if = re.fullmatch(r"if\s+#tg\s*>\s*0\s+then\s+(.+?)\s+end", s1, re.DOTALL)
            if m_tg_if:
                inner = m_tg_if.group(1).strip()
                if re.fullmatch(r"Duel\.Destroy\(\s*tg\s*,\s*REASON_EFFECT\s*\)", inner):
                    steps.append({"block_id": "builtin:act_destroy_targets", "params": {}})
                    idx += 2
                    continue
                m_rem = re.fullmatch(r"Duel\.Remove\(\s*tg\s*,\s*([A-Z0-9_|]+)\s*,\s*REASON_EFFECT\s*\)", inner)
                if m_rem:
                    steps.append({"block_id": "builtin:act_banish_targets", "params": {"position": m_rem.group(1).strip()}})
                    idx += 2
                    continue
                if re.fullmatch(r"Duel\.SendtoHand\(\s*tg\s*,\s*nil\s*,\s*REASON_EFFECT\s*\)", inner):
                    steps.append({"block_id": "builtin:act_return_to_hand", "params": {}})
                    idx += 2
                    continue
                m_td = re.fullmatch(r"Duel\.SendtoDeck\(\s*tg\s*,\s*nil\s*,\s*(SEQ_DECKSHUFFLE|SEQ_DECKTOP|SEQ_DECKBOTTOM)\s*,\s*REASON_EFFECT\s*\)", inner)
                if m_td:
                    seq_bid = {
                        "SEQ_DECKSHUFFLE": "builtin:act_shuffle_into_deck",
                        "SEQ_DECKTOP": "builtin:act_place_on_top_deck",
                        "SEQ_DECKBOTTOM": "builtin:act_place_on_bottom_deck",
                    }[m_td.group(1)]
                    steps.append({"block_id": seq_bid, "params": {}})
                    idx += 2
                    continue
                m_pos = re.fullmatch(r"Duel\.ChangePosition\(\s*tg\s*,\s*([A-Z0-9_|]+)\s*\)", inner)
                if m_pos:
                    steps.append({"block_id": "builtin:act_change_battle_position", "params": {"position": m_pos.group(1).strip()}})
                    idx += 2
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

        m_mill_eff = re.fullmatch(r"Duel\.DiscardDeck\(\s*([^,]+)\s*,\s*(\d+)\s*,\s*REASON_EFFECT\s*\)", src)
        if m_mill_eff:
            steps.append(
                {
                    "block_id": "builtin:act_mill_cards",
                    "params": {"player": m_mill_eff.group(1).strip(), "count": int(m_mill_eff.group(2))},
                }
            )
            idx += 1
            continue

        m_opp_disc = re.fullmatch(r"Duel\.DiscardHand\(\s*1\s*-\s*tp\s*,\s*nil\s*,\s*(\d+)\s*,\s*\d+\s*,\s*REASON_EFFECT\|REASON_DISCARD\s*\)", src)
        if m_opp_disc:
            steps.append(
                {
                    "block_id": "builtin:act_discard_opponent",
                    "params": {"count": int(m_opp_disc.group(1)), "random": False},
                }
            )
            idx += 1
            continue

        m_exc = re.fullmatch(r"Duel\.ConfirmDecktop\(\s*([^,]+)\s*,\s*(\d+)\s*\)", src)
        if m_exc and idx + 1 < len(stmts) and re.fullmatch(r"local\s+g\s*=\s*Duel\.GetDecktopGroup\(\s*[^,]+\s*,\s*\d+\s*\)", _slice_src(full_src, stmts[idx + 1])):
            steps.append(
                {
                    "block_id": "builtin:act_excavate_top_n",
                    "params": {"player": m_exc.group(1).strip(), "count": int(m_exc.group(2))},
                }
            )
            idx += 2
            continue

        if re.fullmatch(
            r"if\s+Duel\.NegateActivation\(\s*ev\s*\)\s+and\s+re:GetHandler\(\s*\):IsRelateToEffect\(\s*re\s*\)\s+then\s+Duel\.Destroy\(\s*eg\s*,\s*REASON_EFFECT\s*\)\s+end",
            src,
            re.DOTALL,
        ):
            steps.append({"block_id": "builtin:act_negate_activation_and_destroy", "params": {"destroy": True}})
            idx += 1
            continue

        if re.fullmatch(r"Duel\.NegateActivation\(\s*ev\s*\)", src):
            steps.append({"block_id": "builtin:act_negate_activation_and_destroy", "params": {"destroy": False}})
            idx += 1
            continue

        if re.fullmatch(r"Duel\.NegateSummon\(\s*eg\s*\)", src):
            if idx + 1 < len(stmts) and re.fullmatch(r"Duel\.Destroy\(\s*eg\s*,\s*REASON_EFFECT\s*\)", _slice_src(full_src, stmts[idx + 1])):
                steps.append({"block_id": "builtin:act_negate_summon", "params": {"destroy": True}})
                idx += 2
            else:
                steps.append({"block_id": "builtin:act_negate_summon", "params": {"destroy": False}})
                idx += 1
            continue

        if re.fullmatch(r"Duel\.NegateAttack\(\s*\)", src):
            steps.append({"block_id": "builtin:act_negate_attack", "params": {}})
            idx += 1
            continue

        if re.fullmatch(r"Duel\.Destroy\(\s*(?:c|e:GetHandler\(\s*\))\s*,\s*REASON_EFFECT\s*\)", src):
            steps.append({"block_id": "builtin:act_destroy_targets", "params": {"target": "e:GetHandler()", "target_ref": "this card"}})
            idx += 1
            continue

        if re.fullmatch(r"Duel\.NegateEffect\(\s*ev\s*\)", src):
            steps.append({"block_id": "builtin:act_negate_chain_effect", "params": {}})
            idx += 1
            continue

        # Self-target actions: `if (c|e:GetHandler()):IsRelateToEffect(e) then Duel.<Op>(...) end`
        m_self_act = re.fullmatch(
            r"if\s+(?:c|e:GetHandler\(\s*\)):IsRelateToEffect\(\s*e\s*\)\s+then\s+(.+?)\s+end",
            src,
            re.DOTALL,
        )
        if m_self_act:
            s_inner = m_self_act.group(1).strip()
            if re.fullmatch(r"Duel\.SendtoDeck\(\s*(?:c|e:GetHandler\(\s*\))\s*,\s*nil\s*,\s*SEQ_DECKTOP\s*,\s*REASON_EFFECT\s*\)", s_inner):
                steps.append({"block_id": "builtin:act_return_self_to_deck_top", "params": {}})
                idx += 1
                continue
            if re.fullmatch(r"Duel\.Destroy\(\s*(?:c|e:GetHandler\(\s*\))\s*,\s*REASON_EFFECT\s*\)", s_inner):
                steps.append({"block_id": "builtin:act_destroy_targets", "params": {"target": "e:GetHandler()", "target_ref": "this card"}})
                idx += 1
                continue
            m_srem = re.fullmatch(r"Duel\.Remove\(\s*(?:c|e:GetHandler\(\s*\))\s*,\s*([A-Z0-9_|]+)\s*,\s*REASON_EFFECT\s*\)", s_inner)
            if m_srem:
                steps.append({"block_id": "builtin:act_banish_targets", "params": {"target": "e:GetHandler()", "target_ref": "this card", "position": m_srem.group(1).strip()}})
                idx += 1
                continue
            if re.fullmatch(r"Duel\.SendtoGrave\(\s*(?:c|e:GetHandler\(\s*\))\s*,\s*REASON_EFFECT\s*\)", s_inner):
                steps.append({"block_id": "builtin:act_send_to_gy", "params": {"target": "e:GetHandler()", "target_ref": "this card"}})
                idx += 1
                continue

        m_coin = re.fullmatch(r"(?:local\s+\w+\s*=\s*)?Duel\.TossCoin\(\s*([^,]+)\s*,\s*(\d+)\s*\)", src)
        if m_coin:
            steps.append({"block_id": "builtin:act_coin_toss", "params": {"player": m_coin.group(1).strip(), "count": int(m_coin.group(2))}})
            idx += 1
            continue

        m_dice = re.fullmatch(r"(?:local\s+\w+\s*=\s*)?Duel\.TossDice\(\s*([^,]+)\s*,\s*(\d+)\s*\)", src)
        if m_dice:
            steps.append({"block_id": "builtin:act_dice_roll", "params": {"player": m_dice.group(1).strip(), "count": int(m_dice.group(2))}})
            idx += 1
            continue

        m_ann = re.fullmatch(r"Duel\.Hint\(\s*HINT_SELECTMSG\s*,\s*([^,]+)\s*,\s*HINTMSG_CODE\s*\)", src)
        if m_ann and idx + 1 < len(stmts) and re.fullmatch(r"local\s+ac\s*=\s*Duel\.AnnounceCard\(\s*[^)]+\s*\)", _slice_src(full_src, stmts[idx + 1])):
            steps.append({"block_id": "builtin:act_declare_card_name", "params": {"player": m_ann.group(1).strip()}})
            idx += 2
            continue

        # 5b. Matching group wipe (Dark Hole / Mirror Force):
        # local sg=Duel.GetMatchingGroup(flt,tp,ls,lo,nil) + [if #sg>0 then] Duel.Destroy/Remove/SendtoHand/ChangePosition(sg,...) [end]
        m_grp = re.fullmatch(
            r"local\s+([a-zA-Z_]\w*)\s*=\s*Duel\.GetMatchingGroup\(\s*([^,]+)\s*,\s*tp\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*nil(?:\s*,\s*tp)?\s*\)",
            src,
        )
        if m_grp and idx + 1 < len(stmts):
            gvar = m_grp.group(1)
            flt_ref = m_grp.group(2).strip()
            ls = m_grp.group(3).strip()
            lo = m_grp.group(4).strip()
            nxt = stmts[idx + 1]
            nxt_src = _slice_src(full_src, nxt)

            # Check for_each_matching first
            m_for = re.match(rf"for\s+tc\s+in\s+aux\.Next\(\s*{re.escape(gvar)}\s*\)\s+do\b", nxt_src)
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
                                "filter_expr": flt_ref,
                                "location_self": ls,
                                "location_opp": lo,
                            },
                            "steps": inner_steps,
                        }
                    )
                    idx += 2
                    continue

            # Check direct or `if #g>0 then Duel.Op(g, ...) end`
            m_if_g = re.fullmatch(rf"if\s+#{re.escape(gvar)}\s*>\s*0\s+then\s+(.+?)\s+end", nxt_src, re.DOTALL)
            act_call = m_if_g.group(1).strip() if m_if_g else nxt_src
            if re.fullmatch(rf"Duel\.Destroy\(\s*{re.escape(gvar)}\s*,\s*REASON_EFFECT\s*\)", act_call):
                p: dict[str, Any] = {"location_self": ls, "location_opp": lo, "count": 0, "all_matching": True}
                if flt_ref != "aux.TRUE":
                    _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                steps.append({"block_id": "builtin:act_destroy_targets", "params": p})
                idx += 2
                continue
            m_rem_g = re.fullmatch(rf"Duel\.Remove\(\s*{re.escape(gvar)}\s*,\s*([A-Z0-9_|]+)\s*,\s*REASON_EFFECT\s*\)", act_call)
            if m_rem_g:
                p = {"location_self": ls, "location_opp": lo, "count": 0, "position": m_rem_g.group(1).strip(), "all_matching": True}
                if flt_ref != "Card.IsAbleToRemove":
                    _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                steps.append({"block_id": "builtin:act_banish_targets", "params": p})
                idx += 2
                continue
            if re.fullmatch(rf"Duel\.SendtoHand\(\s*{re.escape(gvar)}\s*,\s*nil\s*,\s*REASON_EFFECT\s*\)", act_call):
                p = {"location_self": ls, "location_opp": lo, "count": 0, "all_matching": True}
                if flt_ref != "Card.IsAbleToHand":
                    _bind_filter_param(p, flt_ref, funcs, referenced_helpers, as_filter_fn=False)
                steps.append({"block_id": "builtin:act_return_to_hand", "params": p})
                idx += 2
                continue
            m_pos_g = re.fullmatch(rf"Duel\.ChangePosition\(\s*{re.escape(gvar)}\s*,\s*([A-Z0-9_|]+)\s*\)", act_call)
            if m_pos_g:
                steps.append({"block_id": "builtin:act_change_battle_position", "params": {"position": m_pos_g.group(1).strip()}})
                idx += 2
                continue

        # 6. Sub-effect builder grouping (Effect.CreateEffect / Clone + setters + RegisterEffect)
        grouped = _try_group_subeffect_builder(full_src, stmts, idx)
        if grouped is not None:
            sub_step, next_idx = grouped
            steps.append(sub_step)
            idx = next_idx
            continue

        # 7. Hint + SelectMatchingCard pairing
        if idx + 1 < len(stmts):
            p_hint = _parse_assign_or_call(full_src, st)
            p_sel = _parse_assign_or_call(full_src, stmts[idx + 1])
            if (
                p_hint
                and p_hint["kind"] == "call"
                and p_hint["callee"] == "Duel.Hint"
                and len(p_hint["args"]) >= 3
                and p_hint["args"][0] == "HINT_SELECTMSG"
                and p_sel
                and p_sel.get("is_call")
                and p_sel["callee"] == "Duel.SelectMatchingCard"
                and len(p_sel["args"]) >= 8
                and p_sel["args"][0] == p_hint["args"][1]
            ):
                vname = p_sel["lhs"] if p_sel["kind"] == "assign" else ""
                is_loc = p_sel["is_local"] if p_sel["kind"] == "assign" else False
                steps.append(
                    {
                        "block_id": "builtin:act_select_cards",
                        "params": _make_select_params(
                            mode="select",
                            var_name=vname,
                            is_local=is_loc,
                            args=p_sel["args"],
                            funcs=funcs,
                            referenced_helpers=referenced_helpers,
                            hint_msg=p_hint["args"][2],
                        ),
                    }
                )
                idx += 2
                continue

        # 8. Generalized statement lifter (if/elseif/else, for-loops, return guards, Duel/Card/Group/aux calls, local bindings)
        lifted = _lift_statement_to_block(
            full_src, st, registry, funcs, referenced_helpers, context="op"
        )
        if (
            lifted.get("block_id") == "builtin:act_move_cards"
            and lifted.get("params", {}).get("action") == "to_hand"
            and not lifted.get("params", {}).get("confirm_to_opponent")
            and idx + 1 < len(stmts)
        ):
            nxt_p = _parse_assign_or_call(full_src, stmts[idx + 1])
            if (
                nxt_p
                and nxt_p["kind"] == "call"
                and nxt_p["callee"] == "Duel.ConfirmCards"
                and len(nxt_p["args"]) == 2
                and nxt_p["args"][1] == lifted["params"]["target"]
            ):
                lifted["params"]["confirm_to_opponent"] = True
                if nxt_p["args"][0] != "1-tp":
                    lifted["params"]["confirm_player"] = nxt_p["args"][0]
                steps.append(lifted)
                idx += 2
                continue

        if (
            lifted.get("block_id") == "builtin:act_special_summon_card"
            and lifted.get("params", {}).get("step_only")
            and idx + 1 < len(stmts)
            and re.fullmatch(r"Duel\.SpecialSummonComplete\(\s*\)", _slice_src(full_src, stmts[idx + 1]))
        ):
            lifted["params"]["complete"] = True
            steps.append(lifted)
            idx += 2
            continue

        steps.append(lifted)
        idx += 1

    if saw_local_c and any(_step_uses_ident_c(st) for st in steps):
        steps.insert(
            0,
            {
                "block_id": "builtin:act_bind_value",
                "params": {"var_name": "c", "value_expr": "e:GetHandler()", "is_local": True, "kind": "card"},
            },
        )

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


def _try_parse_modifier_builder(
    b: dict[str, Any],
    lua_source: str,
    funcs: dict[str, _ParsedFunc],
    registry: BlockRegistry,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]] | None:
    """Attempt to recognize a continuous modifier/floodgate builder as a preset block."""
    extra_map: dict[str, str] = {}
    for es in b["extra_setters"]:
        m_es = re.fullmatch(r"[a-zA-Z_]\w*:Set([A-Za-z0-9_]+)\((.+)\)", es, re.DOTALL)
        if not m_es:
            return None
        method, args_src = m_es.group(1), m_es.group(2).strip()
        if method in extra_map:
            return None
        extra_map[method] = args_src

    code = b["code"].strip()
    etype = b["type"].replace(" ", "")
    rng = b["range"].strip() or "LOCATION_MZONE"
    val = extra_map.get("Value", "")
    tgrange = extra_map.get("TargetRange", "")
    tg_fn = extra_map.get("Target", "")

    # Disallow unexpected methods or callbacks
    allowed = {"Value", "TargetRange", "Target"}
    if not set(extra_map.keys()).issubset(allowed):
        return None
    if b["cost"] or b["tg"] or b["op"]:
        return None

    # Special: EFFECT_TRAP_ACT_IN_HAND (Infinite Impermanence e2)
    if code == "EFFECT_TRAP_ACT_IN_HAND" and etype == "EFFECT_TYPE_SINGLE" and not val and not tgrange and not tg_fn:
        cond_expr = "true"
        if b["con"]:
            con_expr = b["con"].strip()
            if con_expr.startswith("s.") and con_expr[2:] in funcs:
                fn_body = funcs[con_expr[2:]].body_src.strip()
                m_ret = re.fullmatch(r"return\s+(.+)", fn_body, re.DOTALL)
                if not m_ret:
                    return None
                cond_expr = m_ret.group(1).strip()
            elif con_expr.startswith("function"):
                m_f = re.fullmatch(r"function\s*\([^)]*\)\s*return\s+(.+?)\s*end", con_expr, re.DOTALL)
                if not m_f:
                    return None
                cond_expr = m_f.group(1).strip()
            else:
                return None
        return "builtin:cont_trap_act_in_hand", {"condition_expr": cond_expr}, []

    # Special: Decode Talker ATK gain per linked monster (EFFECT_UPDATE_ATTACK + GetLinkedGroup():FilterCount)
    if code == "EFFECT_UPDATE_ATTACK" and etype == "EFFECT_TYPE_SINGLE" and not tgrange and not tg_fn and not b["con"]:
        val_body = ""
        if val.startswith("s.") and val[2:] in funcs:
            val_body = funcs[val[2:]].body_src.strip()
        elif val.startswith("function"):
            m_vf = re.fullmatch(r"function\s*\([^)]*\)\s*(.+?)\s*end", val, re.DOTALL)
            if m_vf:
                val_body = m_vf.group(1).strip()
        if val_body:
            m_lnk = re.fullmatch(
                r"return\s+[a-zA-Z_]\w*:GetLinkedGroup\(\s*\):FilterCount\(\s*(.+?)\s*,\s*nil\s*\)\s*\*\s*(\d+)",
                val_body,
                re.DOTALL,
            )
            if m_lnk:
                flt_inner = m_lnk.group(1).strip()
                m_aux_fn = re.fullmatch(r"aux\.FilterBoolFunction\(\s*([^,]+)\s*\)", flt_inner)
                if m_aux_fn:
                    flt_inner = m_aux_fn.group(1).strip()
                return "builtin:cont_atk_per_linked_monster", {
                    "per_monster": int(m_lnk.group(2)),
                    "filter_expr": flt_inner,
                }, []

    # Parse condition only if simple or absent; if SetCondition references custom s.*, keep raw unless simple
    cond_steps: list[dict[str, Any]] = []
    if b["con"]:
        con_expr = b["con"]
        if con_expr.startswith("s.") and con_expr[2:] in funcs:
            cond_steps = _parse_condition_fn(lua_source, funcs[con_expr[2:]].body_tokens, registry, funcs)
            if any(c["block_id"] == "builtin:cond_custom_lua" for c in cond_steps):
                return None
        else:
            return None

    # Never convert effects whose SetValue/SetTarget calls custom s.* functions (e.g. Apocalypse's s.efilter/s.atkval)
    if re.search(r"\bs\.[a-zA-Z_]\w*", val) or re.search(r"\bs\.[a-zA-Z_]\w*", tg_fn):
        return None

    # Equip / Single constant ATK or DEF modifier (e.g., Axe of Despair)
    if (
        code in ("EFFECT_UPDATE_ATTACK", "EFFECT_UPDATE_DEFENSE")
        and etype in ("EFFECT_TYPE_EQUIP", "EFFECT_TYPE_SINGLE")
        and re.fullmatch(r"-?\d+", val)
        and not tgrange
        and not tg_fn
    ):
        return "builtin:mod_atk_gain_per_count", {
            "scope": etype,
            "code": code,
            "per_unit": int(val),
            "count_expr": "1",
            "range": b["range"].strip() or ("LOCATION_SZONE" if etype == "EFFECT_TYPE_EQUIP" else "LOCATION_MZONE"),
        }, cond_steps

    if code == "EFFECT_INDESTRUCTABLE_BATTLE" and val == "1" and not tgrange and not tg_fn:
        return "builtin:mod_cannot_destroy_battle", {"scope": b["type"], "range": rng}, cond_steps
    if code == "EFFECT_INDESTRUCTABLE_EFFECT" and val in ("aux.indoval", "1") and not tgrange and not tg_fn:
        return "builtin:mod_cannot_destroy_effect", {"scope": b["type"], "range": rng, "opponent_only": val == "aux.indoval"}, cond_steps
    if code == "EFFECT_CANNOT_BE_EFFECT_TARGET" and val in ("aux.tgoval", "1") and not tgrange and not tg_fn:
        return "builtin:mod_cannot_target_effect", {"scope": b["type"], "range": rng, "opponent_only": val == "aux.tgoval"}, cond_steps
    if code == "EFFECT_IMMUNE_EFFECT" and val.startswith("aux.imval") and not tgrange and not tg_fn:
        return "builtin:mod_unaffected_by_effects", {"range": rng, "value_fn": val}, cond_steps
    if code == "EFFECT_PIERCE" and not val and not tgrange and not tg_fn:
        return "builtin:mod_piercing_damage", {"scope": b["type"], "range": rng}, cond_steps
    if code == "EFFECT_DIRECT_ATTACK" and not val and not tgrange and not tg_fn:
        return "builtin:mod_direct_attack", {"scope": b["type"], "range": rng}, cond_steps
    if code == "EFFECT_UNRELEASABLE_SUM" and val in ("1",) and not tgrange and not tg_fn:
        return "builtin:mod_cannot_tribute", {"range": rng, "value": 1}, cond_steps
    if code in (
        "EFFECT_CANNOT_BE_FUSION_MATERIAL",
        "EFFECT_CANNOT_BE_SYNCHRO_MATERIAL",
        "EFFECT_CANNOT_BE_XYZ_MATERIAL",
        "EFFECT_CANNOT_BE_LINK_MATERIAL",
    ) and val == "1" and not tgrange and not tg_fn:
        return "builtin:mod_cannot_use_material", {"material_code": code}, cond_steps
    if code == "EFFECT_AVOID_BATTLE_DAMAGE" and val == "1" and not tgrange and not tg_fn:
        return "builtin:mod_battle_damage_zero", {"scope": b["type"]}, cond_steps
    if code == "EFFECT_TO_GRAVE_REDIRECT" and etype == "EFFECT_TYPE_FIELD" and val == "LOCATION_REMOVED" and tgrange:
        parts = [p.strip() for p in tgrange.split(",")]
        if len(parts) == 2:
            return "builtin:floodgate_macro_banish", {"range": rng, "target_self": parts[0], "target_opp": parts[1]}, cond_steps
    if code == "EFFECT_DISABLE" and etype == "EFFECT_TYPE_FIELD" and tgrange and tg_fn:
        parts = [p.strip() for p in tgrange.split(",")]
        if len(parts) == 2:
            return "builtin:floodgate_negate_field_effects", {
                "range": rng,
                "target_self": parts[0],
                "target_opp": parts[1],
                "filter_expr": tg_fn,
            }, cond_steps
    if code == "EFFECT_CANNOT_ACTIVATE" and etype == "EFFECT_TYPE_FIELD" and tgrange and "LOCATION_GRAVE" in val:
        parts = [p.strip() for p in tgrange.split(",")]
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return "builtin:floodgate_cannot_activate_in_gy", {
                "range": rng,
                "player_self": int(parts[0]),
                "player_opp": int(parts[1]),
            }, cond_steps
    if code == "EFFECT_CANNOT_SPECIAL_SUMMON" and etype == "EFFECT_TYPE_FIELD" and "EFFECT_FLAG_PLAYER_TARGET" in b["properties"] and tgrange:
        parts = [p.strip() for p in tgrange.split(",")]
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return "builtin:floodgate_cannot_spsummon_type", {
                "range": rng,
                "player_self": int(parts[0]),
                "player_opp": int(parts[1]),
                "filter_expr": tg_fn or "aux.TRUE",
            }, cond_steps

    return None


def _parse_proc_statement(
    src: str,
    funcs: dict[str, _ParsedFunc],
    custom_counter: list[int],
    *,
    had_revive_before: bool = False,
) -> EffectGraph | None:
    """Parse official Fusion/Ritual/Xyz/Synchro/Link/Pendulum/Equip/Persistent procedure calls."""
    # Fusion.RegisterSummonEff(c[, ...])
    m_freg = re.fullmatch(r"Fusion\.RegisterSummonEff\(\s*c(?:\s*,\s*(.+))?\s*\)", src, re.DOTALL)
    if m_freg:
        custom_counter[0] += 1
        ea = (m_freg.group(1) or "").strip()
        hmap = _collect_referenced_s_funcs([ea], funcs, {"initial_effect"}) if ea else {}
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[{"block_id": "builtin:proc_fusion_spell_eff", "params": {"extra_args": ea}}],
            helper_functions=hmap,
        )

    # Ritual.AddProcGreaterCode / AddProcEqualCode / AddProcGreater / AddProcEqual
    m_rit_code = re.fullmatch(
        r"Ritual\.(AddProcGreaterCode|AddProcEqualCode)\(\s*c\s*,\s*(\d+)\s*,\s*([^,]+)\s*,\s*([^,)]+)(?:\s*,\s*(.+))?\s*\)",
        src,
        re.DOTALL,
    )
    if m_rit_code:
        custom_counter[0] += 1
        ea = (m_rit_code.group(5) or "").strip()
        hmap = _collect_referenced_s_funcs([ea], funcs, {"initial_effect"}) if ea else {}
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[
                {
                    "block_id": "builtin:proc_ritual_spell_eff",
                    "params": {
                        "variant": m_rit_code.group(1),
                        "level": int(m_rit_code.group(2)),
                        "filter_expr": m_rit_code.group(3).strip(),
                        "card_code": m_rit_code.group(4).strip(),
                        "extra_args": ea,
                    },
                }
            ],
            helper_functions=hmap,
        )
    m_rit = re.fullmatch(
        r"Ritual\.(AddProcGreater|AddProcEqual)\(\s*c\s*,\s*([^,]+)\s*,\s*(\d+)(?:\s*,\s*(.+))?\s*\)",
        src,
        re.DOTALL,
    )
    if m_rit:
        custom_counter[0] += 1
        ea = (m_rit.group(4) or "").strip()
        hmap = _collect_referenced_s_funcs([m_rit.group(2), ea], funcs, {"initial_effect"})
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[
                {
                    "block_id": "builtin:proc_ritual_spell_eff",
                    "params": {
                        "variant": m_rit.group(1),
                        "filter_expr": m_rit.group(2).strip(),
                        "level": int(m_rit.group(3)),
                        "card_code": "",
                        "extra_args": ea,
                    },
                }
            ],
            helper_functions=hmap,
        )

    # Xyz.AddProcedure(c, f, lv, ct[, ...])
    m_xyz = re.fullmatch(r"Xyz\.AddProcedure\(\s*c\s*,\s*(.+)\s*\)", src, re.DOTALL)
    if m_xyz:
        arg_toks, _ = tokenize_lua(m_xyz.group(1))
        parts = [_slice_src(m_xyz.group(1), a) for a in _split_top_level_args(arg_toks)]
        if len(parts) >= 3 and _int_or_none(parts[1]) is not None and _int_or_none(parts[2]) is not None:
            custom_counter[0] += 1
            flt = parts[0]
            lv = int(parts[1])
            ct = int(parts[2])
            ea = ",".join(parts[3:])
            hmap = _collect_referenced_s_funcs([flt, ea], funcs, {"initial_effect"})
            if had_revive_before and not ea:
                return EffectGraph(
                    effect_id=f"p{custom_counter[0]}",
                    description_index=None,
                    category="custom",
                    operations=[
                        {
                            "block_id": "builtin:proc_xyz_attach",
                            "params": {"material_filter": flt, "level": lv, "material_count": ct},
                        }
                    ],
                    helper_functions=hmap,
                )
            return EffectGraph(
                effect_id=f"p{custom_counter[0]}",
                description_index=None,
                category="custom",
                operations=[
                    {
                        "block_id": "builtin:proc_xyz_official",
                        "params": {"filter_expr": flt, "level": lv, "count": ct, "max_count": ct, "extra_args": ea},
                    }
                ],
                helper_functions=hmap,
            )

    # Fusion.AddProcMixN / AddProcMix / AddProcMixRep / AddProcCodeFun
    m_fus_mixn = re.fullmatch(
        r"Fusion\.AddProcMixN\(\s*c\s*,\s*(true|false)\s*,\s*(true|false)\s*,\s*(.+)\s*,\s*(\d+)\s*\)",
        src,
        re.DOTALL,
    )
    if m_fus_mixn:
        custom_counter[0] += 1
        mats = m_fus_mixn.group(3).strip()
        hmap = _collect_referenced_s_funcs([mats], funcs, {"initial_effect"})
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[
                {
                    "block_id": "builtin:proc_fusion_mix",
                    "params": {
                        "variant": "AddProcMixN",
                        "sub": m_fus_mixn.group(1) == "true",
                        "insf": m_fus_mixn.group(2) == "true",
                        "materials_expr": mats,
                        "count": int(m_fus_mixn.group(4)),
                    },
                }
            ],
            helper_functions=hmap,
        )
    m_fus_mix = re.fullmatch(
        r"Fusion\.(AddProcMix|AddProcMixRep)\(\s*c\s*,\s*(true|false)\s*,\s*(true|false)\s*,\s*(.+)\s*\)",
        src,
        re.DOTALL,
    )
    if m_fus_mix:
        custom_counter[0] += 1
        mats = m_fus_mix.group(4).strip()
        hmap = _collect_referenced_s_funcs([mats], funcs, {"initial_effect"})
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[
                {
                    "block_id": "builtin:proc_fusion_mix",
                    "params": {
                        "variant": m_fus_mix.group(1),
                        "sub": m_fus_mix.group(2) == "true",
                        "insf": m_fus_mix.group(3) == "true",
                        "materials_expr": mats,
                        "count": 0,
                    },
                }
            ],
            helper_functions=hmap,
        )
    m_fus_cf = re.fullmatch(r"Fusion\.AddProcCodeFun\(\s*c\s*,\s*(.+)\s*\)", src, re.DOTALL)
    if m_fus_cf:
        custom_counter[0] += 1
        mats = m_fus_cf.group(1).strip()
        hmap = _collect_referenced_s_funcs([mats], funcs, {"initial_effect"})
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[
                {
                    "block_id": "builtin:proc_fusion_mix",
                    "params": {"variant": "AddProcCodeFun", "sub": True, "insf": True, "materials_expr": mats, "count": 0},
                }
            ],
            helper_functions=hmap,
        )

    # Synchro.AddProcedure(c, tf, tmin, tmax, ntf, ntmin, ntmax[, ...])
    m_syn = re.fullmatch(r"Synchro\.AddProcedure\(\s*c\s*,\s*(.+)\s*\)", src, re.DOTALL)
    if m_syn:
        arg_toks, _ = tokenize_lua(m_syn.group(1))
        parts = [_slice_src(m_syn.group(1), a) for a in _split_top_level_args(arg_toks)]
        if (
            len(parts) >= 6
            and _int_or_none(parts[1]) is not None
            and _int_or_none(parts[2]) is not None
            and _int_or_none(parts[4]) is not None
            and _int_or_none(parts[5]) is not None
        ):
            custom_counter[0] += 1
            ra = ",".join(parts[6:])
            hmap = _collect_referenced_s_funcs([parts[0], parts[3], ra], funcs, {"initial_effect"})
            return EffectGraph(
                effect_id=f"p{custom_counter[0]}",
                description_index=None,
                category="custom",
                operations=[
                    {
                        "block_id": "builtin:proc_synchro_official",
                        "params": {
                            "tuner_filter": parts[0],
                            "tuner_min": int(parts[1]),
                            "tuner_max": int(parts[2]),
                            "nontuner_filter": parts[3],
                            "nontuner_min": int(parts[4]),
                            "nontuner_max": int(parts[5]),
                            "raw_args": ra,
                        },
                    }
                ],
                helper_functions=hmap,
            )

    # Link.AddProcedure(c, f, min[, max[, ...]])
    m_lnk = re.fullmatch(r"Link\.AddProcedure\(\s*c\s*,\s*(.+)\s*\)", src, re.DOTALL)
    if m_lnk:
        arg_toks, _ = tokenize_lua(m_lnk.group(1))
        parts = [_slice_src(m_lnk.group(1), a) for a in _split_top_level_args(arg_toks)]
        if len(parts) >= 2 and _int_or_none(parts[1]) is not None:
            custom_counter[0] += 1
            flt = parts[0]
            min_c = int(parts[1])
            max_c: Any = ""
            ea = ""
            if len(parts) >= 3:
                mx_int = _int_or_none(parts[2])
                max_c = mx_int if mx_int is not None else parts[2]
                ea = ",".join(parts[3:])
            hmap = _collect_referenced_s_funcs([flt, ea], funcs, {"initial_effect"})
            return EffectGraph(
                effect_id=f"p{custom_counter[0]}",
                description_index=None,
                category="custom",
                operations=[
                    {
                        "block_id": "builtin:proc_link_official",
                        "params": {"filter_expr": flt, "min_count": min_c, "max_count": max_c, "extra_args": ea},
                    }
                ],
                helper_functions=hmap,
            )

    # Pendulum.AddProcedure / aux.EnablePendulumAttribute
    if re.fullmatch(r"Pendulum\.AddProcedure\(\s*c\s*\)", src):
        custom_counter[0] += 1
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[{"block_id": "builtin:proc_pendulum_scales", "params": {}}],
        )
    m_pend_en = re.fullmatch(r"(?:Pendulum\.AddProcedure|aux\.EnablePendulumAttribute)\(\s*c(?:\s*,\s*(true|false))?\s*\)", src)
    if m_pend_en:
        custom_counter[0] += 1
        reg = True if m_pend_en.group(1) is None else (m_pend_en.group(1) == "true")
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[{"block_id": "builtin:proc_pendulum_enable", "params": {"reg_activate": reg}}],
        )

    # aux.AddEquipProcedure(c[, p, f, ...])
    m_eqp = re.fullmatch(r"aux\.AddEquipProcedure\(\s*c(?:\s*,\s*(.+))?\s*\)", src, re.DOTALL)
    if m_eqp:
        custom_counter[0] += 1
        rest = (m_eqp.group(1) or "").strip()
        if not rest:
            return EffectGraph(
                effect_id=f"p{custom_counter[0]}",
                description_index=None,
                category="custom",
                operations=[{"block_id": "builtin:proc_equip_spell", "params": {"player": "PLAYER_ALL", "filter_expr": "nil", "extra_args": ""}}],
            )
        arg_toks, _ = tokenize_lua(rest)
        parts = [_slice_src(rest, a) for a in _split_top_level_args(arg_toks)]
        pl = parts[0] if parts else "PLAYER_ALL"
        flt = parts[1] if len(parts) > 1 else "nil"
        ea = ",".join(parts[2:])
        hmap = _collect_referenced_s_funcs([flt, ea], funcs, {"initial_effect"})
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[{"block_id": "builtin:proc_equip_spell", "params": {"player": pl, "filter_expr": flt, "extra_args": ea}}],
            helper_functions=hmap,
        )

    # aux.AddPersistentProcedure(c, ...)
    m_per = re.fullmatch(r"aux\.AddPersistentProcedure\(\s*c(?:\s*,\s*(.+))?\s*\)", src, re.DOTALL)
    if m_per:
        custom_counter[0] += 1
        ea = (m_per.group(1) or "").strip()
        hmap = _collect_referenced_s_funcs([ea], funcs, {"initial_effect"}) if ea else {}
        return EffectGraph(
            effect_id=f"p{custom_counter[0]}",
            description_index=None,
            category="custom",
            operations=[{"block_id": "builtin:proc_persistent_tether", "params": {"mode": "aux_persistent", "extra_args": ea}}],
            helper_functions=hmap,
        )

    return None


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

    if not name or not passcode:
        first_line = lua_source.lstrip().splitlines()[0] if lua_source.strip() else ""
        m_hdr = re.match(r"^--\s*(.+?)\s*\((\d+)\)\s*$", first_line)
        if m_hdr:
            if not name:
                name = m_hdr.group(1).strip()
            if not passcode:
                passcode = int(m_hdr.group(2))

    effects: list[EffectGraph] = []
    effect_meta: list[dict[str, Any]] = []
    init_fn = funcs.get("initial_effect")

    if init_fn is not None:
        builders: dict[str, dict[str, Any]] = {}
        emitted_init_vars: set[str] = set()
        init_stmts = _split_statements(init_fn.body_tokens)
        custom_counter = [0]
        s_idx = 0

        while s_idx < len(init_stmts):
            st = init_stmts[s_idx]
            if not st:
                s_idx += 1
                continue
            src = _slice_src(lua_source, st)

            # Check Extra Deck / Ritual procedures preceded by c:EnableReviveLimit()
            if re.fullmatch(r"c:EnableReviveLimit\(\s*\)", src):
                if s_idx + 1 < len(init_stmts):
                    nxt_src = _slice_src(lua_source, init_stmts[s_idx + 1])
                    proc_eff = _parse_proc_statement(nxt_src, funcs, custom_counter, had_revive_before=True)
                    if proc_eff is not None:
                        effects.append(proc_eff)
                        effect_meta.append({})
                        s_idx += 2
                        continue
                # Consume c:EnableReviveLimit() if immediately preceded by an Extra Deck proc
                if effects and effects[-1].operations and effects[-1].operations[0].get("block_id") in (
                    "builtin:proc_xyz_official",
                    "builtin:proc_xyz_attach",
                    "builtin:proc_synchro_official",
                    "builtin:proc_link_official",
                    "builtin:proc_fusion_mix",
                ):
                    s_idx += 1
                    continue
                custom_counter[0] += 1
                effects.append(
                    EffectGraph(
                        effect_id=f"c{custom_counter[0]}",
                        description_index=None,
                        category="custom",
                        operations=[{"block_id": "builtin:proc_revive_limit", "params": {}}],
                    )
                )
                effect_meta.append({})
                s_idx += 1
                continue

            proc_eff = _parse_proc_statement(src, funcs, custom_counter, had_revive_before=False)
            if proc_eff is not None:
                effects.append(proc_eff)
                effect_meta.append({})
                if (
                    s_idx + 1 < len(init_stmts)
                    and re.fullmatch(r"c:EnableReviveLimit\(\s*\)", _slice_src(lua_source, init_stmts[s_idx + 1]))
                    and proc_eff.operations[0].get("block_id")
                    in (
                        "builtin:proc_xyz_official",
                        "builtin:proc_synchro_official",
                        "builtin:proc_link_official",
                        "builtin:proc_fusion_mix",
                    )
                ):
                    s_idx += 2
                else:
                    s_idx += 1
                continue

            # Check for custom block pattern first (e.g. ROES.RegisterUndying / RegisterAttackPositionOnly)
            matched = registry.match_reverse_pattern(src)
            if matched:
                blk, params = matched
                custom_counter[0] += 1
                if blk.helper_module and blk.helper_module not in helpers:
                    helpers.append(blk.helper_module)
                effects.append(
                    EffectGraph(
                        effect_id=f"c{custom_counter[0]}",
                        description_index=None,
                        category="custom",
                        operations=[{"block_id": blk.block_id, "params": params}],
                    )
                )
                effect_meta.append({})
                s_idx += 1
                continue

            # Check contiguous `local e1=<ProcHelper>(...)` + setters + `RegisterEffect(e1)`
            if re.match(
                r"local\s+[a-zA-Z_]\w*\s*=\s*(?:Fusion|Ritual|Synchro|Xyz|Link|Pendulum|Spirit|Gemini|Union|Maximum|aux)\.",
                src,
            ):
                grouped_proc = _try_group_subeffect_builder(
                    lua_source, init_stmts, s_idx, allow_create_expr=True
                )
                if grouped_proc is not None:
                    sub_step, next_idx = grouped_proc
                    sub_v = str(sub_step.get("params", {}).get("var_name", "") or "")
                    if sub_v:
                        emitted_init_vars.add(sub_v)
                    hmap = _collect_referenced_s_funcs(_collect_step_strings(sub_step), funcs, {"initial_effect"})
                    effects.append(
                        EffectGraph(
                            effect_id=sub_v or f"c{custom_counter[0] + 1}",
                            description_index=None,
                            category="custom",
                            operations=[sub_step],
                            helper_functions=hmap,
                        )
                    )
                    effect_meta.append({})
                    s_idx = next_idx
                    continue

            # local e1=Effect.CreateEffect(c)
            m_new = re.fullmatch(r"local\s+([a-zA-Z_]\w*)\s*=\s*Effect\.CreateEffect\(\s*c\s*\)", src)
            if m_new:
                var = m_new.group(1)
                builders[var] = {
                    "effect_id": var,
                    "description_index": None,
                    "description_raw": "",
                    "type": "",
                    "code": "",
                    "range": "",
                    "properties": [],
                    "categories": [],
                    "hint_timing": [],
                    "opt": "none",
                    "count": 1,
                    "count_limit_raw": "",
                    "con": None,
                    "cost": None,
                    "tg": None,
                    "op": None,
                    "extra_setters": [],
                    "cloned_from": "",
                    "clone_setters": {},
                    "clone_extra_setters": [],
                    "clone_target_range": None,
                }
                s_idx += 1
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
                cloned["cloned_from"] = src_var
                cloned["clone_setters"] = {}
                cloned["clone_extra_setters"] = []
                cloned["clone_target_range"] = None
                builders[var] = cloned
                s_idx += 1
                continue

            # <var>:Set<Method>(<args>)
            m_set = re.fullmatch(r"([a-zA-Z_]\w*):Set([A-Za-z0-9_]+)\((.+)\)", src, re.DOTALL)
            if m_set and m_set.group(1) in builders:
                var, method, args_src = m_set.group(1), m_set.group(2), m_set.group(3).strip()
                b = builders[var]
                if method in _SETTER_PARAM_MAP:
                    b["clone_setters"][_SETTER_PARAM_MAP[method]] = args_src
                elif method == "TargetRange":
                    tr_p = _split_lua_args(args_src)
                    if len(tr_p) == 2:
                        b["clone_target_range"] = (tr_p[0], tr_p[1])
                    else:
                        b["clone_extra_setters"].append(f"Set{method}({args_src})")
                else:
                    b["clone_extra_setters"].append(f"Set{method}({args_src})")

                if method == "Description":
                    b["description_raw"] = args_src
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
                    b["count_limit_raw"] = args_src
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
                s_idx += 1
                continue

            # c:RegisterEffect(<var>[, forced]) or Duel.RegisterEffect(<var>, player)
            m_reg = re.fullmatch(r"c:RegisterEffect\(\s*([a-zA-Z_]\w*)(?:\s*,\s*(true|false))?\s*\)", src)
            m_dreg = None if m_reg else re.fullmatch(r"Duel\.RegisterEffect\(\s*([a-zA-Z_]\w*)\s*,\s*([^)]+)\s*\)", src)
            reg_var = m_reg.group(1) if m_reg else (m_dreg.group(1) if m_dreg else "")
            if reg_var and reg_var in builders:
                b = builders[reg_var]
                reg_kind = "duel" if m_dreg else "card"
                reg_target = m_dreg.group(2).strip() if m_dreg else "c"
                reg_forced = (m_reg.group(2) == "true") if m_reg else False

                # Check if builder cleanly matches a continuous modifier / floodgate preset block
                if (
                    reg_kind == "card"
                    and not reg_forced
                    and (
                        b["extra_setters"]
                        or (
                            not b["cost"]
                            and not b["tg"]
                            and not b["op"]
                            and b["code"].strip() in ("EFFECT_TRAP_ACT_IN_HAND", "EFFECT_PIERCE", "EFFECT_DIRECT_ATTACK")
                        )
                    )
                ):
                    mod_match = _try_parse_modifier_builder(b, lua_source, funcs, registry)
                    if mod_match is not None:
                        mod_bid, mod_params, mod_conds = mod_match
                        effects.append(
                            EffectGraph(
                                effect_id=b["effect_id"],
                                description_index=b["description_index"],
                                category="continuous",
                                range=b["range"],
                                event_code=b["code"],
                                conditions=mod_conds,
                                operations=[{"block_id": mod_bid, "params": mod_params}],
                            )
                        )
                        emitted_init_vars.add(b["effect_id"])
                        effect_meta.append({"builder": b})
                        s_idx += 1
                        continue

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
                        conditions = _parse_condition_fn(lua_source, fn.body_tokens, registry, funcs)
                    elif con_expr.startswith("function"):
                        ctoks, _ = tokenize_lua(con_expr)
                        open_p = next((k for k, t in enumerate(ctoks) if t.value == "("), -1)
                        if open_p != -1:
                            close_p = _find_matching_paren(ctoks, open_p)
                            conditions = _parse_condition_fn(con_expr, ctoks[close_p + 1 : -1], registry, funcs)
                        else:
                            conditions = [{"block_id": "builtin:cond_custom_lua", "params": {"code": con_expr}}]
                    else:
                        conditions = [{"block_id": "builtin:cond_custom_lua", "params": {"code": con_expr}}]

                # Parse Cost (including modern Cost.* expressions)
                costs: list[dict[str, Any]] = []
                if b["cost"]:
                    costs = _parse_cost_expr(
                        b["cost"], lua_source, registry, funcs, direct_handled_funcs, referenced_helpers
                    )

                # Parse Operation
                operations: list[dict[str, Any]] = []
                op_has_stardust_flag = False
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
                        open_p = next((k for k, t in enumerate(otoks) if t.value == "("), -1)
                        if open_p != -1:
                            close_p = _find_matching_paren(otoks, open_p)
                            operations = _parse_operation_tokens(
                                op_expr, otoks[close_p + 1 : -1], registry, funcs, referenced_helpers
                            )
                        else:
                            operations = [{"block_id": "builtin:raw_lua", "params": {"code": op_expr}}]
                    else:
                        lifted_op = _try_lift_setter_expr(op_expr, referenced_helpers)
                        operations = [lifted_op] if lifted_op else [{"block_id": "builtin:raw_lua", "params": {"code": op_expr}}]

                # Check trailing Stardust flag registration in op (raw_lua OR act_flag_effect)
                if operations:
                    last_op = operations[-1]
                    if last_op.get("block_id") == "builtin:raw_lua":
                        last_code = str(last_op.get("params", {}).get("code", "")).strip()
                        if re.fullmatch(
                            r"(?:e:GetHandler\(\s*\)|c):RegisterFlagEffect\(\s*id\s*,\s*(?:RESETS_STANDARD_PHASE_END|RESET_EVENT\|RESETS_STANDARD\|RESET_PHASE\|PHASE_END)\s*,\s*0\s*,\s*0\s*\)",
                            last_code,
                        ):
                            op_has_stardust_flag = True
                    elif last_op.get("block_id") == "builtin:act_flag_effect":
                        lp = last_op.get("params", {})
                        if (
                            lp.get("scope") == "card"
                            and lp.get("mode") == "register"
                            and str(lp.get("code", "")).strip() == "id"
                            and str(lp.get("reset", "")).replace(" ", "")
                            in ("RESETS_STANDARD_PHASE_END", "RESET_EVENT|RESETS_STANDARD|RESET_PHASE|PHASE_END")
                        ):
                            op_has_stardust_flag = True

                # Parse Target (and substitute player-target params if present)
                targets: list[dict[str, Any]] = []
                if b["tg"]:
                    tg_expr = b["tg"]
                    tg_tokens: list[Token] | None = None
                    tg_body_src = ""
                    tg_src_base = lua_source
                    if tg_expr.startswith("s.") and tg_expr[2:] in funcs:
                        fn = funcs[tg_expr[2:]]
                        direct_handled_funcs.add(fn.name)
                        tg_tokens = fn.body_tokens
                        tg_body_src = fn.body_src
                    elif tg_expr.startswith("function"):
                        ttoks, _ = tokenize_lua(tg_expr)
                        open_p = next((k for k, t in enumerate(ttoks) if t.value == "("), -1)
                        if open_p != -1:
                            close_p = _find_matching_paren(ttoks, open_p)
                            tg_tokens = ttoks[close_p + 1 : -1]
                            tg_body_src = _slice_src(tg_expr, tg_tokens)
                            tg_src_base = tg_expr

                    if tg_tokens is not None:
                        tp_val: str | None = None
                        dp_raw: str | None = None
                        for _tst in _split_statements(tg_tokens):
                            _tsrc = _slice_src(tg_src_base, _tst)
                            _tp = _parse_assign_or_call(tg_src_base, _tst)
                            if _tp and _tp["kind"] == "call" and len(_tp["args"]) == 1:
                                if _tp["callee"] == "Duel.SetTargetPlayer" and tp_val is None:
                                    tp_val = _tp["args"][0]
                                elif _tp["callee"] == "Duel.SetTargetParam" and dp_raw is None:
                                    dp_raw = _tp["args"][0]
                        if tp_val is not None or dp_raw is not None:
                            tp_resolved = tp_val if tp_val is not None else "tp"
                            dp_val: Any = int(dp_raw) if (dp_raw is not None and dp_raw.isdigit()) else (dp_raw if dp_raw is not None else 1)
                            for op_step in operations:
                                op_p = op_step.get("params", {})
                                if op_p.get("player") == "__TARGET_PLAYER__":
                                    op_p["player"] = tp_resolved
                                for k_cnt in ("count", "amount"):
                                    if op_p.get(k_cnt) == "__TARGET_PARAM__":
                                        op_p[k_cnt] = dp_val
                        parsed_tg, tg_ok = _parse_target_fn(
                            tg_src_base, tg_tokens, funcs, operations, referenced_helpers, registry=registry
                        )
                        if tg_ok:
                            targets = parsed_tg
                        else:
                            targets = [{"block_id": "builtin:raw_lua", "params": {"code": tg_body_src}}]
                            referenced_helpers.update(
                                m.group(1) for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", tg_body_src)
                            )
                    else:
                        lifted_tg = _try_lift_setter_expr(tg_expr, referenced_helpers)
                        targets = [lifted_tg] if lifted_tg else [{"block_id": "builtin:raw_lua", "params": {"code": tg_expr}}]

                for op_step in operations:
                    op_p = op_step.get("params", {})
                    if op_p.get("player") == "__TARGET_PLAYER__":
                        op_p["player"] = "tp"
                    for k_cnt in ("count", "amount"):
                        if op_p.get(k_cnt) == "__TARGET_PARAM__":
                            op_p[k_cnt] = 1

                # If effect has extra setters, duel registration, forced flag, or is bespoke continuous,
                # lift cleanly into act_apply_card_modifier / act_apply_field_modifier / act_clone_effect_modifier!
                is_bespoke_continuous = (
                    "EFFECT_TYPE_CONTINUOUS" in b["type"].replace(" ", "")
                    and (
                        b["con"]
                        or b["op"]
                        or any(op.get("block_id") == "builtin:raw_lua" for op in operations)
                    )
                )
                if b["extra_setters"] or is_bespoke_continuous or reg_kind == "duel" or reg_forced:
                    direct_handled_funcs = {"initial_effect"}
                    referenced_helpers = set()
                    for val in (b["con"], b["cost"], b["tg"], b["op"], *b["extra_setters"]):
                        if isinstance(val, str):
                            for m in re.finditer(r"\bs\.([a-zA-Z_]\w*)", val):
                                referenced_helpers.add(m.group(1))

                    src_clone_var = b.get("cloned_from", "")
                    if src_clone_var and src_clone_var in emitted_init_vars:
                        sub_step = _builder_to_subeffect_step(
                            var_name=b["effect_id"],
                            owner="c",
                            source_var=src_clone_var,
                            create_expr="",
                            setters=dict(b.get("clone_setters", {})),
                            extra_setters=list(b.get("clone_extra_setters", [])),
                            reg_kind=reg_kind,
                            reg_target=reg_target,
                            forced=reg_forced,
                            target_range=b.get("clone_target_range"),
                        )
                    else:
                        full_setters: dict[str, str] = {}
                        if b["description_raw"]:
                            full_setters["description"] = b["description_raw"]
                        elif b["description_index"] is not None:
                            full_setters["description"] = f"aux.Stringid(id,{b['description_index']})"
                        if b["categories"]:
                            full_setters["category"] = "+".join(b["categories"])
                        if b["type"]:
                            full_setters["effect_type"] = b["type"]
                        if b["properties"]:
                            full_setters["property"] = "+".join(b["properties"])
                        if b["code"]:
                            full_setters["code"] = b["code"]
                        if b["range"]:
                            full_setters["range"] = b["range"]
                        if b["hint_timing"]:
                            full_setters["hint_timing"] = ",".join(b["hint_timing"])
                        if b["count_limit_raw"]:
                            full_setters["count_limit"] = b["count_limit_raw"]
                        if b["con"]:
                            full_setters["condition_expr"] = b["con"]
                        if b["cost"]:
                            full_setters["cost_expr"] = b["cost"]
                        if b["tg"]:
                            full_setters["target_expr"] = b["tg"]
                        if b["op"]:
                            full_setters["operation_expr"] = b["op"]

                        parsed_extra: list[str] = []
                        parsed_tr: tuple[str, str] | None = None
                        for es in b["extra_setters"]:
                            m_es = re.fullmatch(r"[a-zA-Z_]\w*:Set([A-Za-z0-9_]+)\((.+)\)", es, re.DOTALL)
                            if m_es:
                                em, ea = m_es.group(1), m_es.group(2).strip()
                                if em == "TargetRange":
                                    tr_p = _split_lua_args(ea)
                                    if len(tr_p) == 2:
                                        parsed_tr = (tr_p[0], tr_p[1])
                                        continue
                                if em in _SETTER_PARAM_MAP:
                                    full_setters[_SETTER_PARAM_MAP[em]] = ea
                                    continue
                                parsed_extra.append(f"Set{em}({ea})")
                            else:
                                parsed_extra.append(es)

                        sub_step = _builder_to_subeffect_step(
                            var_name=b["effect_id"],
                            owner="c",
                            source_var="",
                            create_expr="",
                            setters=full_setters,
                            extra_setters=parsed_extra,
                            reg_kind=reg_kind,
                            reg_target=reg_target,
                            forced=reg_forced,
                            target_range=parsed_tr,
                        )

                    helper_blobs = _collect_step_strings(sub_step) + [f"s.{r}" for r in referenced_helpers if r in funcs]
                    helper_fn_map = _collect_referenced_s_funcs(helper_blobs, funcs, {"initial_effect"})
                    effects.append(
                        EffectGraph(
                            effect_id=b["effect_id"],
                            description_index=None,
                            category="custom",
                            operations=[sub_step],
                            helper_functions=helper_fn_map,
                        )
                    )
                    emitted_init_vars.add(b["effect_id"])
                    effect_meta.append({"builder": b, "stardust_flag": op_has_stardust_flag})
                    s_idx += 1
                    continue

                # Collect referenced helper functions recursively
                helper_blobs: list[str] = []
                for step in operations + targets + costs + conditions:
                    helper_blobs.extend(_collect_step_strings(step))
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
                        raw_lua="",
                        helper_functions=helper_fn_map,
                    )
                )
                emitted_init_vars.add(b["effect_id"])
                effect_meta.append({"builder": b, "stardust_flag": op_has_stardust_flag})
                s_idx += 1
                continue

            # Any other standalone, helper, or loop/if statement inside initial_effect
            custom_counter[0] += 1
            init_refs: set[str] = set()
            lifted_init = _lift_statement_to_block(
                lua_source, st, registry, funcs, init_refs, context="init"
            )
            extra_blobs = _collect_step_strings(lifted_init) + [f"s.{r}" for r in init_refs if r in funcs]
            helper_fn_map = _collect_referenced_s_funcs(extra_blobs, funcs, {"initial_effect"})
            effects.append(
                EffectGraph(
                    effect_id=f"c{custom_counter[0]}",
                    description_index=None,
                    category="custom",
                    operations=[lifted_init],
                    helper_functions=helper_fn_map,
                )
            )
            effect_meta.append({})
            s_idx += 1

        # Post-pass 1: Collapse Call of the Haunted bidirectional persistent tether (e_p + e_l [+ e_s])
        collapsed_effects: list[EffectGraph] = []
        collapsed_meta: list[dict[str, Any]] = []
        ei = 0
        while ei < len(effects):
            m_cur = effect_meta[ei]
            b_cur = m_cur.get("builder")
            if (
                b_cur
                and b_cur.get("code", "").strip() == "EVENT_LEAVE_FIELD_P"
                and "EFFECT_TYPE_CONTINUOUS" in b_cur.get("type", "").replace(" ", "")
                and ei + 1 < len(effects)
            ):
                b_nxt = effect_meta[ei + 1].get("builder")
                if (
                    b_nxt
                    and b_nxt.get("code", "").strip() == "EVENT_LEAVE_FIELD"
                    and "EFFECT_TYPE_SINGLE" in b_nxt.get("type", "").replace(" ", "")
                    and any("SetLabelObject" in es for es in b_nxt.get("extra_setters", []))
                ):
                    has_self_des = False
                    consume = 2
                    if ei + 2 < len(effects):
                        b_3 = effect_meta[ei + 2].get("builder")
                        if (
                            b_3
                            and b_3.get("code", "").strip() == "EVENT_LEAVE_FIELD"
                            and "EFFECT_TYPE_FIELD" in b_3.get("type", "").replace(" ", "")
                            and "GetFirstCardTarget" in (
                                funcs[b_3["con"][2:]].body_src
                                if (b_3.get("con") or "").startswith("s.") and b_3["con"][2:] in funcs
                                else (b_3.get("con") or "")
                            )
                        ):
                            has_self_des = True
                            consume = 3
                    custom_counter[0] += 1
                    collapsed_effects.append(
                        EffectGraph(
                            effect_id=f"p_tether_{custom_counter[0]}",
                            description_index=None,
                            category="custom",
                            operations=[
                                {
                                    "block_id": "builtin:proc_persistent_tether",
                                    "params": {
                                        "mode": "destroy_target_and_self",
                                        "destroy_on_leave": True,
                                        "destroy_self_on_target_leave": has_self_des,
                                    },
                                }
                            ],
                        )
                    )
                    collapsed_meta.append({})
                    ei += consume
                    continue
            collapsed_effects.append(effects[ei])
            collapsed_meta.append(m_cur)
            ei += 1
        effects = collapsed_effects
        effect_meta = collapsed_meta

        # Post-pass 2: Collapse Stardust Dragon's RegisterFlagEffect + End Phase GY self-revive
        stardust_idx = next((idx for idx, m in enumerate(effect_meta) if m.get("stardust_flag")), -1)
        if stardust_idx != -1:
            for r_idx in range(stardust_idx + 1, len(effects)):
                re_b = effect_meta[r_idx].get("builder")
                if (
                    re_b
                    and re_b.get("code", "").strip() == "EVENT_PHASE+PHASE_END"
                    and re_b.get("range", "").strip() == "LOCATION_GRAVE"
                    and re_b.get("tg")
                    and re_b.get("op")
                ):
                    tg_src = funcs[re_b["tg"][2:]].body_src if re_b["tg"].startswith("s.") and re_b["tg"][2:] in funcs else re_b["tg"]
                    op_src = funcs[re_b["op"][2:]].body_src if re_b["op"].startswith("s.") and re_b["op"][2:] in funcs else re_b["op"]
                    if "HasFlagEffect(" in tg_src and "Duel.SpecialSummon(" in op_src:
                        m_pos = re.search(r"Duel\.SpecialSummon\([^,]+,\s*0\s*,\s*tp\s*,\s*tp\s*,\s*(?:true|false)\s*,\s*(?:true|false)\s*,\s*([A-Z_]+)\s*\)", op_src)
                        pos = m_pos.group(1) if m_pos else "POS_FACEUP"
                        effects[stardust_idx].operations.pop()
                        effects[stardust_idx].operations.append(
                            {"block_id": "builtin:act_register_end_phase_revive_self", "params": {"position": pos}}
                        )
                        st_b = effect_meta[stardust_idx].get("builder")
                        if st_b and st_b.get("tg") and st_b["tg"].startswith("s.") and st_b["tg"][2:] in funcs:
                            st_tg_fn = funcs[st_b["tg"][2:]]
                            st_refs: set[str] = set()
                            parsed_st_tg, st_tg_ok = _parse_target_fn(
                                lua_source, st_tg_fn.body_tokens, funcs, effects[stardust_idx].operations, st_refs
                            )
                            if st_tg_ok:
                                effects[stardust_idx].targets = parsed_st_tg
                        effects.pop(r_idx)
                        break

    prelude_str = "\n".join(prelude)
    if prelude_str and effects:
        already_fns = {"initial_effect"}
        for eff in effects:
            already_fns.update(eff.helper_functions.keys())
        prelude_helpers = _collect_referenced_s_funcs([prelude_str], funcs, already_fns)
        if prelude_helpers:
            effects[0].helper_functions.update(prelude_helpers)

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
        prelude_lua=prelude_str,
    )
    prog.blocks_used = prog.compute_blocks_used()
    return prog.to_dict()
