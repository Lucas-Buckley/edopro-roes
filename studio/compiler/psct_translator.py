"""3-Way Bidirectional PSCT <-> VisualCardProgram <-> YGOPro Lua translator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from studio.compiler.blocks_builtin import BlockDefinition, BlockRegistry
from studio.compiler.graph_model import (
    PSCT_CONJUNCTIONS,
    PSCT_FALLBACK_LANES,
    EffectGraph,
    FilterPipelineSpec,
    VisualCardProgram,
    normalize_filter_pipeline,
    program_from_dict,
    program_to_dict,
)
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program
from studio.core.paths import PACKS_DIR_REL, REPO_ROOT, ROES_ROOT

# ---------------------------------------------------------------------------
# PSCT Vocabulary Tables
# ---------------------------------------------------------------------------

_CONJUNCTION_TO_PSCT: dict[str, str] = {
    "": ", and ",
    "and_if_you_do": ", and if you do, ",
    "then": ", then ",
    "also": ", also ",
    "also_after_that": ", also, after that, ",
}

_ATTRIBUTES: dict[str, str] = {
    "dark": "ATTRIBUTE_DARK",
    "light": "ATTRIBUTE_LIGHT",
    "earth": "ATTRIBUTE_EARTH",
    "water": "ATTRIBUTE_WATER",
    "fire": "ATTRIBUTE_FIRE",
    "wind": "ATTRIBUTE_WIND",
    "divine": "ATTRIBUTE_DIVINE",
}
_ATTR_TO_PSCT: dict[str, str] = {
    "ATTRIBUTE_DARK": "DARK",
    "ATTRIBUTE_LIGHT": "LIGHT",
    "ATTRIBUTE_EARTH": "EARTH",
    "ATTRIBUTE_WATER": "WATER",
    "ATTRIBUTE_FIRE": "FIRE",
    "ATTRIBUTE_WIND": "WIND",
    "ATTRIBUTE_DIVINE": "DIVINE",
}

_RACES: list[tuple[str, str]] = [
    ("beast-warrior", "RACE_BEASTWARRIOR"),
    ("winged beast", "RACE_WINDBEAST"),
    ("sea serpent", "RACE_SEASERPENT"),
    ("divine-beast", "RACE_DIVINE"),
    ("spellcaster", "RACE_SPELLCASTER"),
    ("warrior", "RACE_WARRIOR"),
    ("dragon", "RACE_DRAGON"),
    ("zombie", "RACE_ZOMBIE"),
    ("machine", "RACE_MACHINE"),
    ("fiend", "RACE_FIEND"),
    ("fairy", "RACE_FAIRY"),
    ("beast", "RACE_BEAST"),
    ("aqua", "RACE_AQUA"),
    ("pyro", "RACE_PYRO"),
    ("thunder", "RACE_THUNDER"),
    ("rock", "RACE_ROCK"),
    ("plant", "RACE_PLANT"),
    ("insect", "RACE_INSECT"),
    ("dinosaur", "RACE_DINOSAUR"),
    ("reptile", "RACE_REPTILE"),
    ("fish", "RACE_FISH"),
    ("psychic", "RACE_PSYCHIC"),
    ("wyrm", "RACE_WYRM"),
    ("cyberse", "RACE_CYBERSE"),
    ("illusion", "RACE_ILLUSION"),
]
_RACE_TO_PSCT: dict[str, str] = {
    "RACE_BEASTWARRIOR": "Beast-Warrior",
    "RACE_WINDBEAST": "Winged Beast",
    "RACE_SEASERPENT": "Sea Serpent",
    "RACE_DIVINE": "Divine-Beast",
    "RACE_SPELLCASTER": "Spellcaster",
    "RACE_WARRIOR": "Warrior",
    "RACE_DRAGON": "Dragon",
    "RACE_ZOMBIE": "Zombie",
    "RACE_MACHINE": "Machine",
    "RACE_FIEND": "Fiend",
    "RACE_FAIRY": "Fairy",
    "RACE_BEAST": "Beast",
    "RACE_AQUA": "Aqua",
    "RACE_PYRO": "Pyro",
    "RACE_THUNDER": "Thunder",
    "RACE_ROCK": "Rock",
    "RACE_PLANT": "Plant",
    "RACE_INSECT": "Insect",
    "RACE_DINOSAUR": "Dinosaur",
    "RACE_REPTILE": "Reptile",
    "RACE_FISH": "Fish",
    "RACE_PSYCHIC": "Psychic",
    "RACE_WYRM": "Wyrm",
    "RACE_CYBERSE": "Cyberse",
    "RACE_ILLUSION": "Illusion",
}

_SUBTYPES: list[tuple[str, str]] = [
    ("quick-play", "TYPE_QUICKPLAY"),
    ("continuous", "TYPE_CONTINUOUS"),
    ("pendulum", "TYPE_PENDULUM"),
    ("synchro", "TYPE_SYNCHRO"),
    ("ritual", "TYPE_RITUAL"),
    ("fusion", "TYPE_FUSION"),
    ("normal", "TYPE_NORMAL"),
    ("effect", "TYPE_EFFECT"),
    ("tuner", "TYPE_TUNER"),
    ("equip", "TYPE_EQUIP"),
    ("field", "TYPE_FIELD"),
    ("counter", "TYPE_COUNTER"),
    ("spirit", "TYPE_SPIRIT"),
    ("gemini", "TYPE_DUAL"),
    ("union", "TYPE_UNION"),
    ("toon", "TYPE_TOON"),
    ("flip", "TYPE_FLIP"),
    ("xyz", "TYPE_XYZ"),
    ("link", "TYPE_LINK"),
]
_SUBTYPE_TO_PSCT: dict[str, str] = {
    "TYPE_QUICKPLAY": "Quick-Play",
    "TYPE_CONTINUOUS": "Continuous",
    "TYPE_PENDULUM": "Pendulum",
    "TYPE_SYNCHRO": "Synchro",
    "TYPE_RITUAL": "Ritual",
    "TYPE_FUSION": "Fusion",
    "TYPE_NORMAL": "Normal",
    "TYPE_EFFECT": "Effect",
    "TYPE_TUNER": "Tuner",
    "TYPE_EQUIP": "Equip",
    "TYPE_FIELD": "Field",
    "TYPE_COUNTER": "Counter",
    "TYPE_SPIRIT": "Spirit",
    "TYPE_DUAL": "Gemini",
    "TYPE_UNION": "Union",
    "TYPE_TOON": "Toon",
    "TYPE_FLIP": "Flip",
    "TYPE_XYZ": "Xyz",
    "TYPE_LINK": "Link",
}

_PRONOUN_REFS = frozenset(
    {
        "it",
        "its",
        "that card",
        "that monster",
        "that target",
        "that spell/trap",
        "them",
        "those cards",
        "those monsters",
        "those targets",
        "this card",
        "all of them",
    }
)

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

# ---------------------------------------------------------------------------
# Span & Quote-Aware Text Utilities
# ---------------------------------------------------------------------------


@dataclass
class _Span:
    text: str
    start: int
    end: int

    def stripped(self) -> _Span:
        if not self.text:
            return self
        l_strip = len(self.text) - len(self.text.lstrip())
        r_strip = len(self.text) - len(self.text.rstrip())
        new_start = self.start + l_strip
        new_end = self.end - r_strip
        if new_end < new_start:
            new_end = new_start
        return _Span(self.text.strip(), new_start, new_end)

    def slice(self, rel_start: int, rel_end: int) -> _Span:
        return _Span(
            self.text[rel_start:rel_end],
            self.start + rel_start,
            self.start + rel_end,
        ).stripped()


def _parse_int_token(tok: str) -> int | None:
    low = tok.strip().lower()
    if low.isdigit():
        return int(low)
    return _NUMBER_WORDS.get(low)


def _plural(count: int, singular: str, plural_form: str | None = None) -> str:
    if count == 1:
        return singular
    return plural_form or f"{singular}s"


def _find_outside_quotes(text: str, char: str) -> int:
    in_quotes = False
    for idx, ch in enumerate(text):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == char and not in_quotes:
            return idx
    return -1


def _split_sentences_preserve_quotes(span: _Span) -> list[_Span]:
    """Split a paragraph span into sentences at `. ` outside quotes."""
    raw = span.text
    out: list[_Span] = []
    in_quotes = False
    paren_depth = 0
    seg_start = 0
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == "(":
                paren_depth += 1
            elif ch == ")" and paren_depth > 0:
                paren_depth -= 1
            elif ch == "." and paren_depth == 0:
                nxt = raw[i + 1] if i + 1 < n else ""
                if nxt == "" or nxt.isspace():
                    part = span.slice(seg_start, i + 1)
                    if part.text:
                        out.append(part)
                    seg_start = i + 1
        i += 1
    if seg_start < n:
        tail = span.slice(seg_start, n)
        if tail.text:
            out.append(tail)
    return out


def _split_paragraphs(full_text: str, base_offset: int = 0) -> list[_Span]:
    out: list[_Span] = []
    pos = 0
    for m in re.finditer(r"\r?\n+", full_text):
        if m.start() > pos:
            sp = _Span(full_text[pos : m.start()], base_offset + pos, base_offset + m.start()).stripped()
            if sp.text:
                out.append(sp)
        pos = m.end()
    if pos < len(full_text):
        sp = _Span(full_text[pos:], base_offset + pos, base_offset + len(full_text)).stripped()
        if sp.text:
            out.append(sp)
    return out


def _split_pendulum_sections(psct_text: str) -> tuple[_Span | None, _Span | None]:
    """Split Pendulum / Monster sections while preserving exact offsets."""
    m_pend = re.search(r"\[\s*Pendulum Effect\s*\]", psct_text, re.IGNORECASE)
    m_mon = re.search(r"\[\s*Monster Effect\s*\]", psct_text, re.IGNORECASE)
    if not m_pend and not m_mon:
        return None, _Span(psct_text, 0, len(psct_text)).stripped()

    pend_span: _Span | None = None
    mon_span: _Span | None = None
    if m_pend:
        p_start = m_pend.end()
        m_sep = re.search(r"(?:^|\n)\s*-{3,}\s*(?:\n|$)", psct_text[p_start:])
        if m_mon and m_mon.start() >= p_start:
            p_end = m_mon.start()
            if m_sep and p_start + m_sep.start() < p_end:
                p_end = p_start + m_sep.start()
            pend_span = _Span(psct_text[p_start:p_end], p_start, p_end).stripped()
            mon_span = _Span(psct_text[m_mon.end() :], m_mon.end(), len(psct_text)).stripped()
        elif m_sep:
            p_end = p_start + m_sep.start()
            m_start = p_start + m_sep.end()
            pend_span = _Span(psct_text[p_start:p_end], p_start, p_end).stripped()
            mon_span = _Span(psct_text[m_start:], m_start, len(psct_text)).stripped()
        else:
            pend_span = _Span(psct_text[p_start:], p_start, len(psct_text)).stripped()
    elif m_mon:
        mon_span = _Span(psct_text[m_mon.end() :], m_mon.end(), len(psct_text)).stripped()
    return pend_span, mon_span


# ---------------------------------------------------------------------------
# Custom Pack PSCT Pattern Discovery
# ---------------------------------------------------------------------------


def _load_custom_psct_patterns(
    registry: BlockRegistry,
) -> list[tuple[BlockDefinition, list[str]]]:
    """Collect psct_patterns from block definitions and pack *.block.json files."""
    json_patterns: dict[str, list[str]] = {}
    search_dirs: list[Path] = []
    roes_blocks = ROES_ROOT / "blocks"
    if roes_blocks.is_dir():
        search_dirs.append(roes_blocks)
    packs_root = REPO_ROOT / PACKS_DIR_REL
    if packs_root.is_dir():
        for pdir in sorted(packs_root.iterdir()):
            bdir = pdir / "blocks"
            if bdir.is_dir():
                search_dirs.append(bdir)

    for bdir in search_dirs:
        for fpath in sorted(bdir.glob("*.block.json")):
            try:
                raw = json.loads(fpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(raw, dict):
                continue
            sid = str(raw.get("block_id", "")).strip()
            pack = str(raw.get("source_pack", "")).strip()
            pats = raw.get("psct_patterns")
            if isinstance(pats, list) and all(isinstance(p, str) and p.strip() for p in pats):
                if pack and sid:
                    json_patterns[f"{pack}:{sid}"] = list(pats)
                if sid:
                    json_patterns.setdefault(sid, list(pats))

    out: list[tuple[BlockDefinition, list[str]]] = []
    for blk in registry.custom_blocks():
        attr_pats = getattr(blk, "psct_patterns", None)
        pats = (
            list(attr_pats)
            if isinstance(attr_pats, list) and attr_pats
            else json_patterns.get(blk.block_id) or json_patterns.get(blk.short_id) or []
        )
        if pats:
            out.append((blk, pats))
    return out


# ---------------------------------------------------------------------------
# Filter Phrase <-> FilterPipelineSpec
# ---------------------------------------------------------------------------


@dataclass
class _ParsedFilter:
    recognized: bool
    pipeline: FilterPipelineSpec
    count: int = 1
    min_count: int = 1
    max_count: int = 1
    all_matching: bool = False
    is_pronoun: bool = False
    pronoun_text: str = ""
    raw_text: str = ""

    def to_lua_callable(self) -> str:
        """Return a Lua function expression suitable for SelectTarget / SelectMatchingCard."""
        preds = _pipeline_lua_predicates(self.pipeline)
        if not preds:
            return "aux.TRUE"
        if len(preds) == 1:
            p = preds[0]
            if p == "c:IsMonster()":
                return "Card.IsMonster"
            if p == "c:IsSpell()":
                return "Card.IsSpell"
            if p == "c:IsTrap()":
                return "Card.IsTrap"
            if p == "c:IsSpellTrap()":
                return "Card.IsSpellTrap"
            if p == "c:IsFaceup()":
                return "Card.IsFaceup"
            if p == "c:IsFacedown()":
                return "Card.IsFacedown"
        return f"function(c) return {' and '.join(preds)} end"

    def to_lua_body_expr(self) -> str:
        """Return a Lua boolean expression on `c` for `_build_filter_expr`."""
        preds = _pipeline_lua_predicates(self.pipeline)
        return " and ".join(preds) if preds else ""

    def location_pair(self, default_loc: str = "LOCATION_ONFIELD") -> tuple[str, str]:
        loc = self.pipeline.location or default_loc
        ctrl = self.pipeline.controller or "tp"
        if ctrl == "1-tp":
            return "0", loc
        if ctrl == "both":
            return loc, loc
        return loc, "0"


def _pipeline_lua_predicates(fp: FilterPipelineSpec) -> list[str]:
    preds: list[str] = []
    if fp.card_type:
        if fp.card_type == "TYPE_MONSTER":
            preds.append("c:IsMonster()")
        elif fp.card_type == "TYPE_SPELL":
            preds.append("c:IsSpell()")
        elif fp.card_type == "TYPE_TRAP":
            preds.append("c:IsTrap()")
        elif fp.card_type == "TYPE_SPELL|TYPE_TRAP":
            preds.append("c:IsSpellTrap()")
        else:
            preds.append(f"c:IsType({fp.card_type})")
    if fp.subtype:
        preds.append(f"c:IsType({fp.subtype})")
    if fp.attribute:
        preds.append(f"c:IsAttribute({fp.attribute})")
    if fp.race:
        preds.append(f"c:IsRace({fp.race})")
    if fp.position == "POS_FACEUP":
        preds.append("c:IsFaceup()")
    elif fp.position == "POS_FACEDOWN":
        preds.append("c:IsFacedown()")
    elif fp.position == "POS_FACEUP_ATTACK":
        preds.append("c:IsFaceup() and c:IsAttackPos()")
    elif fp.position == "POS_FACEUP_DEFENSE":
        preds.append("c:IsFaceup() and c:IsDefensePos()")
    if fp.min_level is not None and fp.max_level is not None and fp.min_level == fp.max_level:
        preds.append(f"c:IsLevel({fp.min_level})")
    else:
        if fp.min_level is not None:
            preds.append(f"c:IsLevelAbove({fp.min_level})")
        if fp.max_level is not None:
            preds.append(f"c:IsLevelBelow({fp.max_level})")
    if fp.min_atk is not None and fp.max_atk is not None and fp.min_atk == fp.max_atk:
        preds.append(f"c:IsAttack({fp.min_atk})")
    else:
        if fp.min_atk is not None:
            preds.append(f"c:IsAttackAbove({fp.min_atk})")
        if fp.max_atk is not None:
            preds.append(f"c:IsAttackBelow({fp.max_atk})")
    if fp.min_def is not None and fp.max_def is not None and fp.min_def == fp.max_def:
        preds.append(f"c:IsDefense({fp.min_def})")
    else:
        if fp.min_def is not None:
            preds.append(f"c:IsDefenseAbove({fp.min_def})")
        if fp.max_def is not None:
            preds.append(f"c:IsDefenseBelow({fp.max_def})")
    if isinstance(fp.setcode, int) or (
        isinstance(fp.setcode, str) and fp.setcode.lower().startswith("0x")
    ):
        preds.append(f"c:IsSetCard({fp.setcode})")
    return preds


def _parse_card_filter_phrase(raw: str, *, default_location: str = "") -> _ParsedFilter:
    """Parse a PSCT card filter noun phrase into a FilterPipelineSpec."""
    text = raw.strip().rstrip(".")
    low = text.lower()
    if low in _PRONOUN_REFS:
        return _ParsedFilter(
            recognized=True,
            pipeline=FilterPipelineSpec(),
            is_pronoun=True,
            pronoun_text=text,
            raw_text=text,
        )

    fp = FilterPipelineSpec(location=default_location)
    count = 1
    min_count = 1
    max_count = 1
    all_matching = False

    work = text

    # 1. Extract quoted archetype / card name first
    m_quote = re.search(r'"([^"]+)"', work)
    if m_quote:
        qname = m_quote.group(1)
        if re.search(r'\bnamed\s+"' + re.escape(qname) + r'"', work, re.IGNORECASE):
            fp.exact_code = qname
            work = re.sub(r'\bnamed\s+"' + re.escape(qname) + r'"', " ", work, count=1, flags=re.IGNORECASE)
        else:
            fp.setcode = qname
            work = work[: m_quote.start()] + " " + work[m_quote.end() :]

    # 2. Quantity prefix
    m_all = re.match(r"^\s*all\b", work, re.IGNORECASE)
    if m_all:
        all_matching = True
        work = work[m_all.end() :]
    else:
        m_upto = re.match(r"^\s*up\s+to\s+(\d+|one|two|three|four|five|six)\b", work, re.IGNORECASE)
        if m_upto:
            val = _parse_int_token(m_upto.group(1))
            if val is not None and val >= 1:
                min_count = 1
                max_count = val
                count = val
                work = work[m_upto.end() :]
        else:
            m_num = re.match(r"^\s*(\d+|one|two|three|four|five|six)\b", work, re.IGNORECASE)
            if m_num:
                val = _parse_int_token(m_num.group(1))
                if val is not None and val >= 1:
                    min_count = val
                    max_count = val
                    count = val
                    work = work[m_num.end() :]

    # 3. Location / controller phrases (strip longest matches first)
    loc_patterns: list[tuple[str, str, str]] = [
        (r"\bfrom\s+your\s+hand,\s*Deck,\s*or\s+GY\b", "LOCATION_HAND|LOCATION_DECK|LOCATION_GRAVE", "tp"),
        (r"\bfrom\s+your\s+Deck\s+or\s+GY\b", "LOCATION_DECK|LOCATION_GRAVE", "tp"),
        (r"\bfrom\s+your\s+hand\s+or\s+GY\b", "LOCATION_HAND|LOCATION_GRAVE", "tp"),
        (r"\bin\s+your\s+hand\s+or\s+GY\b", "LOCATION_HAND|LOCATION_GRAVE", "tp"),
        (r"\bfrom\s+your\s+opponent's\s+Deck\b", "LOCATION_DECK", "1-tp"),
        (r"\bof\s+your\s+opponent's\s+Deck\b", "LOCATION_DECK", "1-tp"),
        (r"\bfrom\s+your\s+Deck\b", "LOCATION_DECK", "tp"),
        (r"\bin\s+your\s+Deck\b", "LOCATION_DECK", "tp"),
        (r"\bof\s+your\s+Deck\b", "LOCATION_DECK", "tp"),
        (r"\bfrom\s+your\s+Extra\s+Deck\b", "LOCATION_EXTRA", "tp"),
        (r"\bin\s+your\s+Extra\s+Deck\b", "LOCATION_EXTRA", "tp"),
        (r"\bfrom\s+your\s+hand\b", "LOCATION_HAND", "tp"),
        (r"\bin\s+your\s+hand\b", "LOCATION_HAND", "tp"),
        (r"\bfrom\s+your\s+opponent's\s+hand\b", "LOCATION_HAND", "1-tp"),
        (r"\bin\s+either\s+GY\b", "LOCATION_GRAVE", "both"),
        (r"\bfrom\s+either\s+GY\b", "LOCATION_GRAVE", "both"),
        (r"\bin\s+your\s+opponent's\s+GY\b", "LOCATION_GRAVE", "1-tp"),
        (r"\bfrom\s+your\s+opponent's\s+GY\b", "LOCATION_GRAVE", "1-tp"),
        (r"\bin\s+your\s+GY\b", "LOCATION_GRAVE", "tp"),
        (r"\bfrom\s+your\s+GY\b", "LOCATION_GRAVE", "tp"),
        (r"\bin\s+the\s+GY\b", "LOCATION_GRAVE", "tp"),
        (r"\byour\s+opponent\s+controls\b", "", "1-tp"),
        (r"\byou\s+control\b", "", "tp"),
        (r"\beither\s+player\s+controls\b", "LOCATION_ONFIELD", "both"),
        (r"\bon\s+the\s+field\b", "LOCATION_ONFIELD", "both"),
        (r"\bthat\s+is\s+banished\b", "LOCATION_REMOVED", "tp"),
        (r"\bbanished\b", "LOCATION_REMOVED", ""),
    ]
    for pat, loc, ctrl in loc_patterns:
        m = re.search(pat, work, re.IGNORECASE)
        if m:
            if loc:
                fp.location = loc
            if ctrl:
                fp.controller = ctrl
            work = work[: m.start()] + " " + work[m.end() :]

    # 4. Level / Rank bounds
    level_patterns: list[tuple[str, str]] = [
        (r"\b(?:Level|Rank)\s+(\d+)\s+or\s+lower\b", "max"),
        (r"\b(?:Level|Rank)\s+(\d+)\s+or\s+higher\b", "min"),
        (r"\b(?:Level|Rank)\s+(\d+)\b", "exact"),
    ]
    for pat, kind in level_patterns:
        m = re.search(pat, work, re.IGNORECASE)
        if m:
            lvl = int(m.group(1))
            if kind == "max":
                fp.max_level = lvl
            elif kind == "min":
                fp.min_level = lvl
            else:
                fp.min_level = lvl
                fp.max_level = lvl
            work = work[: m.start()] + " " + work[m.end() :]

    # 5. ATK / DEF bounds
    stat_patterns: list[tuple[str, str]] = [
        (r"\bwith\s+(\d+)\s+or\s+less\s+ATK\b", "max_atk"),
        (r"\bwith\s+(\d+)\s+or\s+more\s+ATK\b", "min_atk"),
        (r"\bwith\s+(\d+)\s+ATK\b", "exact_atk"),
        (r"\bwith\s+(\d+)\s+or\s+less\s+DEF\b", "max_def"),
        (r"\bwith\s+(\d+)\s+or\s+more\s+DEF\b", "min_def"),
        (r"\bwith\s+(\d+)\s+DEF\b", "exact_def"),
    ]
    for pat, skind in stat_patterns:
        m = re.search(pat, work, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            if skind == "max_atk":
                fp.max_atk = val
            elif skind == "min_atk":
                fp.min_atk = val
            elif skind == "exact_atk":
                fp.min_atk = val
                fp.max_atk = val
            elif skind == "max_def":
                fp.max_def = val
            elif skind == "min_def":
                fp.min_def = val
            elif skind == "exact_def":
                fp.min_def = val
                fp.max_def = val
            work = work[: m.start()] + " " + work[m.end() :]

    # 6. Positions
    pos_patterns: list[tuple[str, str]] = [
        (r"\bface-up\s+Attack\s+Position\b", "POS_FACEUP_ATTACK"),
        (r"\bface-up\s+Defense\s+Position\b", "POS_FACEUP_DEFENSE"),
        (r"\bface-down\s+Defense\s+Position\b", "POS_FACEDOWN_DEFENSE"),
        (r"\bAttack\s+Position\b", "POS_FACEUP_ATTACK"),
        (r"\bDefense\s+Position\b", "POS_FACEUP_DEFENSE"),
        (r"\bface-up\b", "POS_FACEUP"),
        (r"\bface-down\b", "POS_FACEDOWN"),
    ]
    for pat, pos_val in pos_patterns:
        m = re.search(pat, work, re.IGNORECASE)
        if m:
            fp.position = pos_val
            work = work[: m.start()] + " " + work[m.end() :]

    # 7. Attribute
    for attr_word, attr_const in _ATTRIBUTES.items():
        m = re.search(r"\b" + re.escape(attr_word) + r"\b", work, re.IGNORECASE)
        if m:
            fp.attribute = attr_const
            work = work[: m.start()] + " " + work[m.end() :]
            break

    # 8. Race (Monster Type)
    for race_word, race_const in _RACES:
        m = re.search(r"\b" + re.escape(race_word) + r"\b", work, re.IGNORECASE)
        if m:
            fp.race = race_const
            work = work[: m.start()] + " " + work[m.end() :]
            break

    # 9. Card Type & Subtype
    m_st = re.search(r"\bSpell\s*/\s*Trap(?:\s+Cards?)?\b", work, re.IGNORECASE)
    if m_st:
        fp.card_type = "TYPE_SPELL|TYPE_TRAP"
        work = work[: m_st.start()] + " " + work[m_st.end() :]
    else:
        for st_word, st_const in _SUBTYPES:
            m = re.search(r"\b" + re.escape(st_word) + r"\b", work, re.IGNORECASE)
            if m:
                fp.subtype = st_const
                work = work[: m.start()] + " " + work[m.end() :]
                break
        if re.search(r"\bmonsters?\b", work, re.IGNORECASE):
            fp.card_type = "TYPE_MONSTER"
            work = re.sub(r"\bmonsters?\b", " ", work, flags=re.IGNORECASE)
        elif re.search(r"\bSpell(?:\s+Cards?)?\b", work, re.IGNORECASE):
            fp.card_type = "TYPE_SPELL"
            work = re.sub(r"\bSpell(?:\s+Cards?)?\b", " ", work, flags=re.IGNORECASE)
        elif re.search(r"\bTrap(?:\s+Cards?)?\b", work, re.IGNORECASE):
            fp.card_type = "TYPE_TRAP"
            work = re.sub(r"\bTrap(?:\s+Cards?)?\b", " ", work, flags=re.IGNORECASE)
        elif re.search(r"\bcards?\b", work, re.IGNORECASE):
            work = re.sub(r"\bcards?\b", " ", work, flags=re.IGNORECASE)

    # Infer field location when controller is specified without explicit location
    if not fp.location:
        if fp.card_type == "TYPE_MONSTER":
            fp.location = "LOCATION_MZONE"
        elif fp.card_type == "TYPE_SPELL|TYPE_TRAP" and fp.controller == "both":
            fp.location = "LOCATION_SZONE"
        elif fp.controller in ("tp", "1-tp", "both"):
            fp.location = "LOCATION_ONFIELD"

    # Normalize on-field Spell/Trap location
    if fp.location == "LOCATION_ONFIELD" and fp.card_type == "TYPE_SPELL|TYPE_TRAP":
        fp.location = "LOCATION_SZONE"
    elif fp.location == "LOCATION_ONFIELD" and fp.card_type == "TYPE_MONSTER":
        fp.location = "LOCATION_MZONE"

    # 10. Residual token check — reject if unknown modifiers remain
    residual = re.sub(r"[(),]", " ", work.lower())
    allowed_noise = {
        "",
        "a",
        "an",
        "the",
        "card",
        "cards",
        "monster",
        "monsters",
        "of",
        "your",
        "opponent",
        "s",
        "in",
        "from",
        "on",
        "to",
        "other",
    }
    leftover = [tok for tok in re.split(r"\s+", residual) if tok and tok not in allowed_noise]
    recognized = len(leftover) == 0

    return _ParsedFilter(
        recognized=recognized,
        pipeline=fp,
        count=count,
        min_count=min_count,
        max_count=max_count,
        all_matching=all_matching,
        raw_text=text,
    )


def _render_filter_phrase(
    fp: FilterPipelineSpec,
    *,
    count: int = 1,
    all_matching: bool = False,
    include_location: bool = True,
    location_prep: str = "from",
    default_controller: str = "tp",
) -> str:
    """Render a FilterPipelineSpec back into authentic PSCT phrase."""
    parts: list[str] = []
    if all_matching:
        parts.append("all")
    else:
        parts.append(str(count))

    if fp.position == "POS_FACEUP":
        parts.append("face-up")
    elif fp.position == "POS_FACEDOWN":
        parts.append("face-down")
    elif fp.position == "POS_FACEUP_ATTACK":
        parts.append("face-up Attack Position")
    elif fp.position == "POS_FACEUP_DEFENSE":
        parts.append("face-up Defense Position")
    elif fp.position == "POS_FACEDOWN_DEFENSE":
        parts.append("face-down Defense Position")

    if fp.location == "LOCATION_REMOVED" and not include_location:
        parts.append("banished")

    if fp.min_level is not None and fp.max_level is not None and fp.min_level == fp.max_level:
        parts.append(f"Level {fp.min_level}")
    elif fp.max_level is not None and fp.min_level is None:
        parts.append(f"Level {fp.max_level} or lower")
    elif fp.min_level is not None and fp.max_level is None:
        parts.append(f"Level {fp.min_level} or higher")
    elif fp.min_level is not None and fp.max_level is not None:
        parts.append(f"Level {fp.min_level}-{fp.max_level}")

    if fp.attribute and fp.attribute in _ATTR_TO_PSCT:
        parts.append(_ATTR_TO_PSCT[fp.attribute])

    if fp.race and fp.race in _RACE_TO_PSCT:
        parts.append(_RACE_TO_PSCT[fp.race])

    if fp.setcode:
        sc = str(fp.setcode)
        parts.append(f'"{sc}"' if not sc.startswith('"') else sc)

    if fp.subtype and fp.subtype in _SUBTYPE_TO_PSCT:
        parts.append(_SUBTYPE_TO_PSCT[fp.subtype])

    noun_count = 2 if all_matching else count
    if fp.card_type == "TYPE_MONSTER":
        parts.append(_plural(noun_count, "monster"))
    elif fp.card_type == "TYPE_SPELL|TYPE_TRAP":
        parts.append("Spell/Trap" if noun_count == 1 else "Spells/Traps")
    elif fp.card_type == "TYPE_SPELL":
        parts.append(_plural(noun_count, "Spell"))
    elif fp.card_type == "TYPE_TRAP":
        parts.append(_plural(noun_count, "Trap"))
    else:
        parts.append(_plural(noun_count, "card"))

    if fp.exact_code:
        parts.append(f'named "{fp.exact_code}"')

    if fp.max_atk is not None and fp.min_atk is None:
        parts.append(f"with {fp.max_atk} or less ATK")
    elif fp.min_atk is not None and fp.max_atk is None:
        parts.append(f"with {fp.min_atk} or more ATK")
    elif fp.min_atk is not None and fp.max_atk is not None:
        parts.append(f"with {fp.min_atk} ATK")

    if fp.max_def is not None and fp.min_def is None:
        parts.append(f"with {fp.max_def} or less DEF")
    elif fp.min_def is not None and fp.max_def is None:
        parts.append(f"with {fp.min_def} or more DEF")
    elif fp.min_def is not None and fp.max_def is not None:
        parts.append(f"with {fp.min_def} DEF")

    if include_location:
        loc = fp.location
        ctrl = fp.controller or default_controller
        if loc == "LOCATION_DECK":
            parts.append("from your opponent's Deck" if ctrl == "1-tp" else f"{location_prep} your Deck")
        elif loc == "LOCATION_DECK|LOCATION_GRAVE":
            parts.append(f"{location_prep} your Deck or GY")
        elif loc == "LOCATION_HAND|LOCATION_GRAVE":
            parts.append(f"{location_prep} your hand or GY")
        elif loc == "LOCATION_HAND|LOCATION_DECK|LOCATION_GRAVE":
            parts.append(f"{location_prep} your hand, Deck, or GY")
        elif loc == "LOCATION_HAND":
            parts.append("from your opponent's hand" if ctrl == "1-tp" else f"{location_prep} your hand")
        elif loc == "LOCATION_EXTRA":
            parts.append(f"{location_prep} your Extra Deck")
        elif loc == "LOCATION_GRAVE":
            if ctrl == "1-tp":
                parts.append("in your opponent's GY")
            elif ctrl == "both":
                parts.append("in either GY")
            else:
                parts.append("in your GY" if location_prep == "in" else f"{location_prep} your GY")
        elif loc == "LOCATION_REMOVED":
            if ctrl == "1-tp":
                parts.append("your opponent's banished")
            else:
                parts.append("that is banished")
        elif loc in ("LOCATION_MZONE", "LOCATION_SZONE", "LOCATION_ONFIELD"):
            if ctrl == "1-tp":
                parts.append("your opponent controls")
            elif ctrl == "tp":
                parts.append("you control")
            else:
                parts.append("on the field")

    return " ".join(parts)


# ---------------------------------------------------------------------------
# Condition / Cost / Target / Operation / Modifier Parsers
# ---------------------------------------------------------------------------


def _make_fallback_step(
    span: _Span,
    lane: str,
    reason: str,
    suggested: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a `builtin:psct_fallback` step and matching highlight descriptor."""
    sugs = list(suggested or [])
    step = {
        "block_id": "builtin:psct_fallback",
        "params": {
            "text": span.text,
            "lane": lane,
            "reason": reason,
            "suggested": sugs,
        },
    }
    highlight = {
        "start": span.start,
        "end": span.end,
        "lane": lane,
        "clause": span.text,
        "reason": reason,
        "suggested": sugs,
    }
    return step, highlight


def _suggest_blocks_for_clause(text: str, lane: str) -> list[str]:
    low = text.lower()
    suggestions: list[str] = []
    if "banish" in low:
        suggestions.extend(["builtin:act_banish_targets", "builtin:act_banish_until_end_phase"])
    if "draw" in low:
        suggestions.append("builtin:act_draw_cards")
    if "destroy" in low:
        suggestions.append("builtin:act_destroy_targets")
    if "special summon" in low:
        suggestions.append("builtin:act_special_summon")
    if "add" in low and "hand" in low:
        suggestions.append("builtin:act_search_deck_to_hand")
    if "pay" in low and "lp" in low:
        suggestions.append("builtin:cost_pay_lp")
    if "discard" in low:
        suggestions.append("builtin:cost_discard")
    if "target" in low:
        suggestions.append("builtin:target_select_field")
    if not suggestions:
        suggestions.append(
            "builtin:cond_custom_lua" if lane == "conditions" else "builtin:raw_lua"
        )
    return suggestions


def _parse_condition_clause(
    span: _Span,
    *,
    is_spell_trap: bool = False,
) -> dict[str, Any]:
    """Parse a single trigger/condition prefix (before `:`)."""
    raw = span.text
    low = raw.lower()

    opt = "none"
    category = "ignition"
    event_code = ""
    optional = True
    conditions: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []
    trigger_hint = ""

    # Strip (Quick Effect)
    has_quick = bool(re.search(r"\(\s*Quick Effect\s*\)", raw, re.IGNORECASE))
    work_span = span
    if has_quick:
        category = "quick"
        event_code = "EVENT_FREE_CHAIN"
        cleaned = re.sub(r"\s*\(\s*Quick Effect\s*\)\s*", " ", raw, flags=re.IGNORECASE).strip()
        if cleaned:
            # Find cleaned span slice when possible
            idx = raw.lower().find(cleaned.lower())
            work_span = (
                _Span(cleaned, span.start + idx, span.start + idx + len(cleaned))
                if idx >= 0
                else _Span(cleaned, span.start, span.end)
            )
        else:
            return {
                "category": "quick",
                "event_code": "EVENT_FREE_CHAIN",
                "opt": "none",
                "conditions": [],
                "fallbacks": [],
                "trigger_hint": "",
            }

    # Split top-level comma clauses outside quotes
    clauses = _split_outside_quotes_commas(work_span)
    for cl in clauses:
        cl_low = cl.text.lower().strip()
        if not cl_low:
            continue

        # Soft OPT
        if cl_low == "once per turn":
            opt = "soft"
            continue

        # Solemn Judgment style summon/activation trigger
        if re.fullmatch(
            r"when\s+a\s+monster\(s\)\s+would\s+be\s+summoned,\s*or\s+a\s+spell/trap\s+card\s+is\s+activated",
            cl_low,
        ) or cl_low in (
            "when a monster(s) would be summoned",
            "or a spell/trap card is activated",
        ):
            category = "activate_trap" if is_spell_trap else "quick"
            event_code = "EVENT_CHAINING"
            trigger_hint = "solemn_summon_or_st"
            if not any(c["block_id"] == "builtin:cond_chain_is_monster_spell_trap" for c in conditions):
                conditions.append(
                    {
                        "block_id": "builtin:cond_chain_is_monster_spell_trap",
                        "params": {
                            "active_type": "TYPE_SPELL|TYPE_TRAP",
                            "opponent_only": True,
                            "psct_phrase": cl.text,
                        },
                    }
                )
            continue

        if re.fullmatch(
            r"when\s+a\s+spell/trap\s+card(?:,\s*or\s+monster\s+effect,?)?\s+is\s+activated",
            cl_low,
        ):
            category = "activate_trap" if is_spell_trap else "quick"
            event_code = "EVENT_CHAINING"
            conditions.append(
                {
                    "block_id": "builtin:cond_chain_is_monster_spell_trap",
                    "params": {
                        "active_type": "TYPE_MONSTER|TYPE_SPELL|TYPE_TRAP",
                        "opponent_only": True,
                        "psct_phrase": cl.text,
                    },
                }
            )
            continue

        if re.fullmatch(
            r"when\s+a\s+card\s+or\s+effect\s+is\s+activated\s+that\s+includes\s+adding\s+a\s+card\s+from\s+the\s+deck\s+to\s+the\s+hand,\s*special\s+summoning\s+from\s+the\s+deck,\s*or\s+sending\s+a\s+card\s+from\s+the\s+deck\s+to\s+the\s+gy",
            cl_low,
        ):
            if not is_spell_trap:
                category = "quick"
            event_code = "EVENT_CHAINING"
            conditions.append({"block_id": "builtin:cond_chain_includes_deck_action", "params": {"opponent_only": False}})
            continue

        if re.fullmatch(
            r"when\s+your\s+opponent\s+activates\s+a\s+card\s+or\s+effect\s+that\s+targets\s+a\s+card\(s\)\s+you\s+control",
            cl_low,
        ):
            if not is_spell_trap:
                category = "quick"
            event_code = "EVENT_CHAINING"
            conditions.append({"block_id": "builtin:cond_chain_targets_your_field", "params": {"opponent_only": True}})
            continue

        if re.fullmatch(
            r"when\s+a\s+card\s+or\s+effect\s+is\s+activated\s+that\s+would\s+destroy\s+a\s+card\(s\)\s+on\s+the\s+field",
            cl_low,
        ):
            if not is_spell_trap:
                category = "quick"
            event_code = "EVENT_CHAINING"
            conditions.append({"block_id": "builtin:cond_chain_destroys_card_on_field", "params": {}})
            continue

        if re.fullmatch(
            r"when\s+this\s+card\s+is\s+targeted\s+for\s+an\s+attack\s+while\s+it\s+has\s+no\s+xyz\s+materials",
            cl_low,
        ):
            category = "trigger_f"
            event_code = "EVENT_BE_BATTLE_TARGET"
            conditions.append({"block_id": "builtin:cond_attack_target_self_no_overlay", "params": {}})
            continue

        if re.fullmatch(r"when\s+a\s+card\s+or\s+effect\s+is\s+activated", cl_low):
            if not is_spell_trap:
                category = "quick"
            event_code = "EVENT_CHAINING"
            conditions.append(
                {
                    "block_id": "builtin:cond_chain_is_monster_spell_trap",
                    "params": {
                        "active_type": "TYPE_MONSTER|TYPE_SPELL|TYPE_TRAP",
                        "opponent_only": False,
                        "psct_phrase": cl.text,
                    },
                }
            )
            continue

        # Trigger events
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+normal\s+or\s+special\s+summoned", cl_low):
            category = "trigger_o"
            event_code = "EVENT_SUMMON_SUCCESS"
            trigger_hint = "normal_or_special_summoned"
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+normal\s+summoned", cl_low):
            category = "trigger_o"
            event_code = "EVENT_SUMMON_SUCCESS"
            trigger_hint = "normal_summoned"
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+special\s+summoned", cl_low):
            category = "trigger_o"
            event_code = "EVENT_SPSUMMON_SUCCESS"
            trigger_hint = "special_summoned"
            continue
        if cl_low == "flip":
            category = "trigger_f"
            event_code = "EVENT_FLIP"
            optional = False
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+destroyed\s+by\s+battle\s+or\s+card\s+effect", cl_low):
            category = "trigger_o"
            event_code = "EVENT_DESTROYED"
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+sent\s+from\s+the\s+field\s+to\s+the\s+gy", cl_low):
            category = "trigger_o"
            event_code = "EVENT_TO_GRAVE"
            conditions.append({"block_id": "builtin:cond_left_field_to_gy", "params": {}})
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+sent\s+to\s+the\s+gy", cl_low):
            category = "trigger_o"
            event_code = "EVENT_TO_GRAVE"
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+card\s+is\s+banished", cl_low):
            category = "trigger_o"
            event_code = "EVENT_REMOVE"
            continue
        if re.fullmatch(r"(?:if|when)\s+this\s+(?:face-up\s+)?card\s+leaves\s+the\s+field", cl_low):
            category = "trigger_o"
            event_code = "EVENT_LEAVE_FIELD"
            continue
        if re.fullmatch(r"when\s+an\s+attack\s+is\s+declared", cl_low):
            category = "trigger_o"
            event_code = "EVENT_ATTACK_ANNOUNCE"
            continue
        if re.fullmatch(r"when\s+this\s+card\s+inflicts\s+battle\s+damage\s+to\s+your\s+opponent", cl_low):
            category = "trigger_o"
            event_code = "EVENT_BATTLE_DAMAGE"
            continue
        if re.fullmatch(r"(?:if|when)\s+a\s+card\(s\)\s+is\s+drawn", cl_low):
            category = "trigger_o"
            event_code = "EVENT_DRAW"
            continue

        # Phase / Turn conditions
        m_main = re.fullmatch(
            r"during\s+(?:(your\s+opponent's|your|the)\s+)?main\s+phase(?:\s+(\d+))?",
            cl_low,
        )
        if m_main:
            who = (m_main.group(1) or "the").strip()
            player = "1-tp" if "opponent" in who else ("tp" if who == "your" else "both")
            if player == "1-tp":
                conditions.append({"block_id": "builtin:cond_opponent_main_phase", "params": {}})
            else:
                conditions.append(
                    {
                        "block_id": "builtin:cond_phase_main",
                        "params": {"player": player, "psct_phrase": cl.text},
                    }
                )
            if player == "1-tp" and not has_quick and not is_spell_trap:
                category = "quick"
                event_code = "EVENT_FREE_CHAIN"
            continue

        if re.fullmatch(r"during\s+your\s+turn", cl_low):
            conditions.append({"block_id": "builtin:cond_turn_player", "params": {"owner": "tp"}})
            continue
        if re.fullmatch(r"during\s+your\s+opponent's\s+turn", cl_low):
            conditions.append({"block_id": "builtin:cond_turn_player", "params": {"owner": "1-tp"}})
            if not has_quick and not is_spell_trap:
                category = "quick"
                event_code = "EVENT_FREE_CHAIN"
            continue

        m_phase_trig = re.fullmatch(
            r"during\s+(?:the|your|your\s+opponent's)\s+(standby|battle|end)\s+phase",
            cl_low,
        )
        if m_phase_trig:
            ph_map = {"standby": "PHASE_STANDBY", "battle": "PHASE_BATTLE", "end": "PHASE_END"}
            category = "trigger_o"
            event_code = f"EVENT_PHASE+{ph_map[m_phase_trig.group(1)]}"
            trigger_hint = cl.text
            continue

        # Control conditions
        if re.fullmatch(r"(?:if|while)\s+you\s+control\s+no\s+cards", cl_low):
            conditions.append({"block_id": "builtin:cond_control_no_cards", "params": {}})
            continue
        if re.fullmatch(r"(?:if|while)\s+you\s+control\s+no\s+monsters", cl_low):
            conditions.append({"block_id": "builtin:cond_control_no_monsters", "params": {}})
            continue
        if re.fullmatch(r"(?:if|while)\s+your\s+opponent\s+controls\s+more\s+monsters\s+than\s+you\s+do", cl_low):
            conditions.append({"block_id": "builtin:cond_opponent_controls_more", "params": {}})
            continue
        m_ctrl_arch = re.fullmatch(
            r'(?:if|while)\s+you\s+control\s+(?:a|an|another)?\s*(face-up\s+)?\"([^\"]+)\"\s+(card|monster)',
            cl.text.strip(),
            re.IGNORECASE,
        )
        if m_ctrl_arch:
            conditions.append(
                {
                    "block_id": "builtin:cond_control_archetype",
                    "params": {
                        "setcode": m_ctrl_arch.group(2),
                        "location": "LOCATION_MZONE" if m_ctrl_arch.group(3).lower() == "monster" else "LOCATION_ONFIELD",
                        "min_count": 1,
                    },
                }
            )
            continue
        m_ctrl_name = re.fullmatch(
            r'(?:if|while)\s+you\s+(do\s+not\s+)?control\s+\"([^\"]+)\"',
            cl.text.strip(),
            re.IGNORECASE,
        )
        if m_ctrl_name:
            conditions.append(
                {
                    "block_id": "builtin:cond_control_name",
                    "params": {
                        "card_code": m_ctrl_name.group(2),
                        "negate": bool(m_ctrl_name.group(1)),
                    },
                }
            )
            continue

        # LP conditions
        m_lp_low = re.fullmatch(r"if\s+your\s+lp\s+(?:is|are)\s+lower\s+than\s+(\d+)", cl_low)
        if m_lp_low:
            conditions.append(
                {"block_id": "builtin:cond_lp_below", "params": {"lp": int(m_lp_low.group(1))}}
            )
            continue
        if re.fullmatch(r"if\s+your\s+lp\s+(?:is|are)\s+higher\s+than\s+your\s+opponent's", cl_low):
            conditions.append({"block_id": "builtin:cond_lp_higher", "params": {"margin": 0}})
            continue
        if re.fullmatch(r"while\s+this\s+card\s+is\s+equipped", cl_low):
            conditions.append({"block_id": "builtin:cond_card_is_equipped", "params": {}})
            continue
        if re.fullmatch(r"if\s+you\s+have\s+no\s+cards\s+in\s+(?:your\s+)?hand", cl_low):
            conditions.append(
                {
                    "block_id": "builtin:cond_exact_cards_in_hand",
                    "params": {"player": "tp", "min_count": 0, "max_count": 0},
                }
            )
            continue

        # Unparsed condition clause -> in-place fallback in conditions lane
        fb_step, fb_hl = _make_fallback_step(
            cl,
            "conditions",
            "Condition clause did not match a built-in condition block unambiguously.",
            _suggest_blocks_for_clause(cl.text, "conditions"),
        )
        conditions.append(fb_step)
        fallbacks.append(fb_hl)

    return {
        "category": category,
        "event_code": event_code,
        "opt": opt,
        "optional": optional,
        "conditions": conditions,
        "fallbacks": fallbacks,
        "trigger_hint": trigger_hint,
    }


def _split_outside_quotes_commas(span: _Span) -> list[_Span]:
    """Split on `,` outside quotes, keeping `, OR a Spell/Trap Card is activated` intact."""
    raw = span.text
    # Keep Solemn Judgment's & Ash Blossom's single compound clauses intact
    if re.fullmatch(
        r"\s*when\s+a\s+monster\(s\)\s+would\s+be\s+summoned,\s*or\s+a\s+spell/trap\s+card\s+is\s+activated\s*",
        raw,
        re.IGNORECASE,
    ) or re.fullmatch(
        r"\s*when\s+a\s+spell/trap\s+card,\s*or\s+monster\s+effect,\s*is\s+activated\s*",
        raw,
        re.IGNORECASE,
    ) or re.fullmatch(
        r"\s*when\s+a\s+card\s+or\s+effect\s+is\s+activated\s+that\s+includes\s+adding\s+a\s+card\s+from\s+the\s+deck\s+to\s+the\s+hand,\s*special\s+summoning\s+from\s+the\s+deck,\s*or\s+sending\s+a\s+card\s+from\s+the\s+deck\s+to\s+the\s+gy\s*",
        raw,
        re.IGNORECASE,
    ):
        return [span.stripped()]

    out: list[_Span] = []
    in_quotes = False
    seg_start = 0
    for i, ch in enumerate(raw):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "," and not in_quotes:
            part = span.slice(seg_start, i)
            if part.text:
                out.append(part)
            seg_start = i + 1
    if seg_start < len(raw):
        tail = span.slice(seg_start, len(raw))
        if tail.text:
            out.append(tail)
    return out


def _split_cost_target_clauses(span: _Span) -> list[_Span]:
    """Split between `:` and `;` into individual cost/target sub-clauses."""
    raw = span.text
    # Match `, then `, `, and `, or ` and target ` outside quotes
    seps: list[tuple[int, int]] = []
    in_quotes = False
    i = 0
    while i < len(raw):
        if raw[i] == '"':
            in_quotes = not in_quotes
            i += 1
            continue
        if not in_quotes:
            m = re.match(r",\s*(?:then|and)\s+|,\s+(?=target\b)|\s+and\s+(?=target\b)", raw[i:], re.IGNORECASE)
            if m:
                seps.append((i, i + m.end()))
                i += m.end()
                continue
        i += 1
    if not seps:
        return [span.stripped()] if span.stripped().text else []
    out: list[_Span] = []
    pos = 0
    for s_idx, e_idx in seps:
        part = span.slice(pos, s_idx)
        if part.text:
            out.append(part)
        pos = e_idx
    if pos < len(raw):
        tail = span.slice(pos, len(raw))
        if tail.text:
            out.append(tail)
    return out


def _parse_cost_or_target_clause(
    span: _Span,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    """Parse one cost or target clause; returns (lane, step_dict, highlight_or_None)."""
    text = span.text.strip()
    low = text.lower()

    # Target clauses
    m_tg = re.match(r"^target\s+(.+)$", text, re.IGNORECASE)
    if m_tg:
        pf = _parse_card_filter_phrase(m_tg.group(1), default_location="LOCATION_ONFIELD")
        if pf.recognized and not pf.is_pronoun:
            ls, lo = pf.location_pair("LOCATION_ONFIELD")
            loc = pf.pipeline.location
            fp_dict = pf.pipeline.to_dict()
            if loc == "LOCATION_GRAVE":
                bid = "builtin:target_select_gy"
            elif loc == "LOCATION_REMOVED":
                bid = "builtin:target_select_banished"
            else:
                bid = "builtin:target_select_field"
            step = {
                "block_id": bid,
                "params": {
                    "location_self": ls,
                    "location_opp": lo,
                    "min_count": pf.min_count,
                    "max_count": pf.max_count,
                    "filter_expr": pf.to_lua_callable(),
                    "filter_pipeline": fp_dict,
                    "category": "CATEGORY_DESTROY",
                },
            }
            return "targets", step, None
        fb_step, fb_hl = _make_fallback_step(
            span,
            "targets",
            "Target filter phrase contains unsupported criteria.",
            ["builtin:target_select_field", "builtin:target_select_gy"],
        )
        return "targets", fb_step, fb_hl

    # Pay half LP
    if re.fullmatch(r"pay\s+half\s+(?:your\s+)?lp", low):
        return "costs", {"block_id": "builtin:cost_pay_half_lp", "params": {}}, None

    # Pay N LP
    m_lp = re.fullmatch(r"pay\s+(\d+)\s+lp", low)
    if m_lp:
        return (
            "costs",
            {"block_id": "builtin:cost_pay_lp", "params": {"amount": int(m_lp.group(1))}},
            None,
        )

    # Discard
    if re.fullmatch(r"discard\s+this\s+card", low):
        return "costs", {"block_id": "builtin:cost_discard_self", "params": {}}, None

    if re.fullmatch(r"send\s+this\s+card\s+(?:from\s+your\s+hand\s+or\s+field\s+)?to\s+the\s+gy", low):
        return "costs", {"block_id": "builtin:cost_send_self_to_gy", "params": {}}, None

    m_trib_lnk = re.fullmatch(r"tribute\s+(\d+|one|two|three)\s+monsters?\s+this\s+card\s+points\s+to", low)
    if m_trib_lnk:
        cnt = _parse_int_token(m_trib_lnk.group(1)) or 1
        return "costs", {"block_id": "builtin:cost_tribute_linked_monster", "params": {"count": cnt, "filter_expr": "aux.TRUE"}}, None

    m_disc = re.fullmatch(r"discard\s+(\d+|one|two|three)\s+cards?", low)
    if m_disc:
        cnt = _parse_int_token(m_disc.group(1)) or 1
        return "costs", {"block_id": "builtin:cost_discard", "params": {"count": cnt}}, None

    m_disc_filt = re.match(r"^discard\s+(.+)$", text, re.IGNORECASE)
    if m_disc_filt:
        pf = _parse_card_filter_phrase(m_disc_filt.group(1), default_location="LOCATION_HAND")
        if pf.recognized and not pf.is_pronoun:
            return (
                "costs",
                {
                    "block_id": "builtin:cost_discard_exact",
                    "params": {
                        "count": pf.count,
                        "filter_expr": pf.to_lua_callable(),
                        "filter_pipeline": pf.pipeline.to_dict(),
                    },
                },
                None,
            )

    # Tribute self / other / monster(s)
    if re.fullmatch(r"tribute\s+this\s+card", low):
        return "costs", {"block_id": "builtin:cost_tribute_self", "params": {}}, None

    m_trib_other = re.fullmatch(
        r"tribute\s+(\d+|one|two|three)\s+other\s+monsters?(?:\s+you\s+control)?",
        low,
    )
    if m_trib_other:
        cnt = _parse_int_token(m_trib_other.group(1)) or 1
        return (
            "costs",
            {
                "block_id": "builtin:cost_tribute_other",
                "params": {"count": cnt, "filter_expr": "Card.IsReleasable"},
            },
            None,
        )

    m_trib = re.match(r"^tribute\s+(.+)$", text, re.IGNORECASE)
    if m_trib:
        pf = _parse_card_filter_phrase(m_trib.group(1), default_location="LOCATION_MZONE")
        if pf.recognized and not pf.is_pronoun:
            return (
                "costs",
                {
                    "block_id": "builtin:cost_tribute_monster",
                    "params": {
                        "count": pf.count,
                        "filter_expr": pf.to_lua_callable(),
                        "filter_pipeline": pf.pipeline.to_dict(),
                    },
                },
                None,
            )

    # Banish self / GY / hand or GY
    if re.fullmatch(r"banish\s+this\s+card(?:\s+from\s+your\s+gy)?", low):
        return "costs", {"block_id": "builtin:cost_banish_self", "params": {}}, None

    m_ban_cost = re.match(r"^banish\s+(.+)$", text, re.IGNORECASE)
    if m_ban_cost:
        pf = _parse_card_filter_phrase(m_ban_cost.group(1))
        if pf.recognized and pf.pipeline.location in ("LOCATION_GRAVE", "LOCATION_HAND|LOCATION_GRAVE"):
            bid = (
                "builtin:cost_banish_gy"
                if pf.pipeline.location == "LOCATION_GRAVE"
                else "builtin:cost_banish_hand_or_gy"
            )
            params: dict[str, Any] = {
                "count": pf.count,
                "filter_expr": pf.to_lua_callable(),
                "filter_pipeline": pf.pipeline.to_dict(),
            }
            if bid == "builtin:cost_banish_hand_or_gy":
                params["location"] = pf.pipeline.location
            return "costs", {"block_id": bid, "params": params}, None

    # Detach Xyz material
    m_det = re.fullmatch(r"detach\s+(\d+)\s+(?:xyz\s+)?materials?(?:\s+from\s+this\s+card)?", low)
    if m_det:
        return (
            "costs",
            {"block_id": "builtin:cost_detach_xyz", "params": {"count": int(m_det.group(1))}},
            None,
        )

    # Remove counter
    m_cnt = re.fullmatch(r"remove\s+(\d+)\s+.*counters?(?:\s+from\s+this\s+card)?", low)
    if m_cnt:
        return (
            "costs",
            {"block_id": "builtin:cost_remove_counter", "params": {"count": int(m_cnt.group(1))}},
            None,
        )

    # Mill cost
    m_mill = re.fullmatch(r"send\s+the\s+top\s+(\d+)\s+cards?\s+of\s+your\s+deck\s+to\s+the\s+gy", low)
    if m_mill:
        return (
            "costs",
            {"block_id": "builtin:cost_mill_deck", "params": {"count": int(m_mill.group(1))}},
            None,
        )

    # Send field card to GY as cost
    m_send_field = re.match(r"^send\s+(.+?)\s+to\s+the\s+gy$", text, re.IGNORECASE)
    if m_send_field:
        pf = _parse_card_filter_phrase(m_send_field.group(1), default_location="LOCATION_ONFIELD")
        if pf.recognized and pf.pipeline.controller == "tp":
            return (
                "costs",
                {
                    "block_id": "builtin:cost_send_field_to_gy",
                    "params": {
                        "count": pf.count,
                        "filter_expr": pf.to_lua_callable(),
                        "filter_pipeline": pf.pipeline.to_dict(),
                    },
                },
                None,
            )

    # Reveal hand
    m_rev = re.match(r"^reveal\s+(.+?)\s+in\s+your\s+hand$", text, re.IGNORECASE)
    if m_rev:
        pf = _parse_card_filter_phrase(m_rev.group(1), default_location="LOCATION_HAND")
        if pf.recognized:
            return (
                "costs",
                {
                    "block_id": "builtin:cost_reveal_hand",
                    "params": {
                        "count": pf.count,
                        "filter_expr": pf.to_lua_callable(),
                        "filter_pipeline": pf.pipeline.to_dict(),
                    },
                },
                None,
            )

    fb_step, fb_hl = _make_fallback_step(
        span,
        "costs",
        "Cost clause did not match a built-in cost block unambiguously.",
        _suggest_blocks_for_clause(text, "costs"),
    )
    return "costs", fb_step, fb_hl


def _split_operation_conjunctions(span: _Span) -> list[tuple[str, _Span]]:
    """Split operation text into [(conjunction_key, clause_span), ...] outside quotes."""
    raw = span.text
    # Compound negation-and-destroy must stay atomic unless trailing clauses follow
    conj_re = re.compile(
        r",\s*and\s+if\s+you\s+do,\s*"
        r"|,\s*also,\s*after\s+that,\s*"
        r"|,\s*then,?\s+"
        r"|,\s*also,?\s+",
        re.IGNORECASE,
    )

    # Find match positions outside quotes
    matches: list[tuple[int, int, str]] = []
    in_quotes = False
    i = 0
    while i < len(raw):
        if raw[i] == '"':
            in_quotes = not in_quotes
            i += 1
            continue
        if not in_quotes and raw[i] == ",":
            m = conj_re.match(raw, i)
            if m:
                frag = m.group(0).lower()
                if "and if you do" in frag:
                    ckey = "and_if_you_do"
                elif "also, after that" in frag:
                    ckey = "also_after_that"
                elif "then" in frag:
                    ckey = "then"
                else:
                    ckey = "also"
                # Do NOT split the atomic "negate the ..., and if you do, destroy that ..."
                prefix = raw[:i].lower().strip()
                suffix = raw[m.end() :].lower().strip()
                if (
                    ckey == "and_if_you_do"
                    and re.search(r"negate\s+the\s+(?:summon\s+or\s+)?(?:activation|summon)$", prefix)
                    and re.match(r"^destroy\s+(?:that|those|it|them)\b", suffix)
                ):
                    i = m.end()
                    continue
                matches.append((i, m.end(), ckey))
                i = m.end()
                continue
        i += 1

    if not matches:
        st = span.stripped()
        return [("", st)] if st.text else []

    out: list[tuple[str, _Span]] = []
    pos = 0
    cur_conj = ""
    for m_start, m_end, next_conj in matches:
        part = span.slice(pos, m_start)
        if part.text:
            out.append((cur_conj, part))
        cur_conj = next_conj
        pos = m_end
    if pos < len(raw):
        tail = span.slice(pos, len(raw))
        if tail.text:
            out.append((cur_conj, tail))
    return out


def _match_custom_psct_patterns(
    text: str,
    custom_patterns: list[tuple[BlockDefinition, list[str]]],
) -> tuple[BlockDefinition, dict[str, Any]] | None:
    """Try matching PSCT text against registered custom block `psct_patterns`."""
    cleaned = text.strip()
    for blk, patterns in custom_patterns:
        for pat in patterns:
            try:
                m = re.fullmatch(pat, cleaned, re.IGNORECASE) or re.search(pat, cleaned, re.IGNORECASE)
            except re.error:
                continue
            if not m:
                continue
            # Ensure regex matched essentially the full clause (not a tiny substring inside unrelated prose)
            matched_len = m.end() - m.start()
            if matched_len < len(cleaned) * 0.6 and m.re.pattern != pat:
                continue
            # Require fullmatch or dominant match so e.g. `seal 1 monster` doesn't hijack compound sentences
            if m.start() > 0 and not re.match(r"^\s*$", cleaned[: m.start()]):
                continue
            if m.end() < len(cleaned) and not re.match(r"^[.\s]*$", cleaned[m.end() :]):
                continue
            params = dict(blk.defaults)
            for k, v in m.groupdict().items():
                if v is None:
                    continue
                v_clean = v.strip()
                if v_clean.isdigit():
                    params[k] = int(v_clean)
                else:
                    params[k] = v_clean
            return blk, params
    return None


def _parse_operation_clause(
    span: _Span,
    conjunction: str,
    custom_patterns: list[tuple[BlockDefinition, list[str]]],
    *,
    prior_targets: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    """Parse one operation clause; returns (op_step, extra_target_steps, fallback_highlight_or_None)."""
    text = span.text.strip().rstrip(".")
    low = text.lower()
    extra_targets: list[dict[str, Any]] = []

    def _with_conj(step: dict[str, Any]) -> dict[str, Any]:
        if conjunction:
            step["conjunction"] = conjunction
        return step

    # 1. Check custom block psct_patterns (e.g. ROES `seal`)
    custom_hit = _match_custom_psct_patterns(text, custom_patterns)
    if custom_hit is not None:
        blk, cparams = custom_hit
        if blk.short_id == "seal" and "filter" in cparams:
            pf = _parse_card_filter_phrase(str(cparams["filter"]), default_location="LOCATION_ONFIELD")
            if not pf.recognized:
                fb_step, fb_hl = _make_fallback_step(
                    span,
                    "operations",
                    "Custom seal filter clause could not be parsed cleanly.",
                    [blk.block_id],
                )
                return _with_conj(fb_step), extra_targets, fb_hl
            cparams["filter_pipeline"] = pf.pipeline.to_dict()
            cparams["filter_desc"] = pf.raw_text
            cparams["target"] = "Duel.GetTargetCards(e)"
        elif blk.short_id == "seal" and "target" in cparams:
            cparams["target_desc"] = str(cparams["target"])
            cparams["target"] = "Duel.GetTargetCards(e)"
        return _with_conj({"block_id": blk.block_id, "params": cparams}), extra_targets, None

    # 2. Negate Summon or Activation + Destroy
    if re.fullmatch(
        r"negate\s+the\s+summon\s+or\s+activation,\s*and\s+if\s+you\s+do,\s*destroy\s+(?:that|those|it|them)(?:\s+cards?)?",
        low,
    ):
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_negate_activation_and_destroy",
                    "params": {"destroy": True, "include_summon": True},
                }
            ),
            extra_targets,
            None,
        )

    if re.fullmatch(
        r"negate\s+the\s+activation(?:,\s*and\s+if\s+you\s+do,\s*destroy\s+(?:that\s+card|it|them))?",
        low,
    ):
        destroy = "destroy" in low
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_negate_activation_and_destroy",
                    "params": {"destroy": destroy},
                }
            ),
            extra_targets,
            None,
        )

    if re.fullmatch(
        r"negate\s+the\s+summon(?:,\s*and\s+if\s+you\s+do,\s*destroy\s+(?:that\s+monster\(s\)|that\s+monster|it|them))?",
        low,
    ):
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_negate_summon",
                    "params": {"destroy": "destroy" in low},
                }
            ),
            extra_targets,
            None,
        )

    if re.fullmatch(r"negate\s+that\s+effect", low):
        return _with_conj({"block_id": "builtin:act_negate_chain_effect", "params": {}}), extra_targets, None

    if re.fullmatch(r"negate\s+(?:its|that\s+target's|their)\s+effects?\s+until\s+the\s+end\s+of\s+this\s+turn", low):
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_negate_target_monster_effects",
                    "params": {"target": "tc", "reset": "RESETS_STANDARD_PHASE_END", "negate_column_st": False},
                }
            ),
            extra_targets,
            None,
        )

    if re.fullmatch(r"negate\s+(?:its|that\s+target's|their)\s+effects?", low):
        return (
            _with_conj({"block_id": "builtin:act_negate_effect", "params": {"target": "tc"}}),
            extra_targets,
            None,
        )

    if re.fullmatch(r"negate\s+(?:the|that)\s+attack", low):
        return _with_conj({"block_id": "builtin:act_negate_attack", "params": {}}), extra_targets, None

    # 3. Draw cards
    m_draw = re.fullmatch(
        r"(?:(your\s+opponent|both\s+players|you)\s+)?draws?\s+(\d+|one|two|three|four|five)\s+cards?",
        low,
    )
    if m_draw:
        who = (m_draw.group(1) or "you").strip()
        cnt = _parse_int_token(m_draw.group(2)) or 1
        player = "1-tp" if "opponent" in who else "tp"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_draw_cards",
                    "params": {"player": player, "count": cnt},
                }
            ),
            extra_targets,
            None,
        )

    # 4. Gain LP / Inflict damage
    m_gain = re.fullmatch(
        r"(?:(your\s+opponent|you)\s+)?gains?\s+(\d+)\s+lp",
        low,
    )
    if m_gain:
        who = (m_gain.group(1) or "you").strip()
        player = "1-tp" if "opponent" in who else "tp"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_gain_lp",
                    "params": {"player": player, "amount": int(m_gain.group(2))},
                }
            ),
            extra_targets,
            None,
        )

    m_dmg = re.fullmatch(
        r"inflict\s+(\d+)\s+damage\s+to\s+(your\s+opponent|yourself|both\s+players)",
        low,
    )
    if m_dmg:
        who = m_dmg.group(2)
        player = "tp" if "yourself" in who else "1-tp"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_damage_opponent",
                    "params": {"player": player, "amount": int(m_dmg.group(1))},
                }
            ),
            extra_targets,
            None,
        )

    # 5. Search Deck (or Deck/GY) to hand: "add <filter> from your Deck to your hand"
    m_add = re.match(r"^add\s+(.+?)\s+to\s+your\s+hand$", text, re.IGNORECASE)
    if m_add:
        pf = _parse_card_filter_phrase(m_add.group(1), default_location="LOCATION_DECK")
        if pf.recognized and not pf.is_pronoun:
            params: dict[str, Any] = {
                "location": pf.pipeline.location or "LOCATION_DECK",
                "count": pf.count,
                "filter_pipeline": pf.pipeline.to_dict(),
            }
            body_expr = pf.to_lua_body_expr()
            if body_expr:
                params["filter_expr"] = body_expr
            if pf.pipeline.card_type:
                params["card_type"] = pf.pipeline.card_type
            return (
                _with_conj({"block_id": "builtin:act_search_deck_to_hand", "params": params}),
                extra_targets,
                None,
            )

    # 6. Return to hand
    m_ret = re.match(r"^return\s+(.+?)\s+to\s+the\s+hand$", text, re.IGNORECASE)
    if m_ret:
        pf = _parse_card_filter_phrase(m_ret.group(1), default_location="LOCATION_ONFIELD")
        if pf.recognized:
            if pf.is_pronoun:
                return (
                    _with_conj(
                        {
                            "block_id": "builtin:act_return_to_hand",
                            "params": {"count": 1, "target_ref": pf.pronoun_text},
                        }
                    ),
                    extra_targets,
                    None,
                )
            ls, lo = pf.location_pair("LOCATION_ONFIELD")
            return (
                _with_conj(
                    {
                        "block_id": "builtin:act_return_to_hand",
                        "params": {
                            "location_self": ls,
                            "location_opp": lo,
                            "count": pf.count,
                            "filter_pipeline": pf.pipeline.to_dict(),
                        },
                    }
                ),
                extra_targets,
                None,
            )

    # 7. Special Summon
    m_sp = re.match(r"^Special\s+Summon\s+(.+)$", text, re.IGNORECASE)
    if m_sp:
        rest = m_sp.group(1).strip()
        negated = False
        m_neg_suffix = re.match(r"^(.+?),\s*but\s+negate\s+its\s+effects$", rest, re.IGNORECASE)
        if m_neg_suffix:
            negated = True
            rest = m_neg_suffix.group(1).strip()
        if re.fullmatch(r"(\d+)\s+tokens?", rest, re.IGNORECASE):
            cnt = int(re.match(r"(\d+)", rest).group(1))  # type: ignore[union-attr]
            return (
                _with_conj({"block_id": "builtin:act_summon_token", "params": {"count": cnt}}),
                extra_targets,
                None,
            )
        pf = _parse_card_filter_phrase(rest, default_location="LOCATION_HAND|LOCATION_GRAVE")
        if pf.recognized:
            bid = "builtin:act_special_summon_negated" if negated else "builtin:act_special_summon"
            params = {
                "location": pf.pipeline.location or "LOCATION_HAND|LOCATION_GRAVE",
                "count": pf.count,
                "filter_pipeline": pf.pipeline.to_dict(),
            }
            if pf.is_pronoun:
                params["target_ref"] = pf.pronoun_text
            else:
                body_expr = pf.to_lua_body_expr()
                if body_expr and bid == "builtin:act_special_summon":
                    params["filter_expr"] = body_expr
            return _with_conj({"block_id": bid, "params": params}), extra_targets, None

    # 8. Destroy
    m_dest = re.match(r"^destroy\s+(.+)$", text, re.IGNORECASE)
    if m_dest:
        pf = _parse_card_filter_phrase(m_dest.group(1), default_location="LOCATION_ONFIELD")
        if pf.recognized:
            if pf.is_pronoun:
                return (
                    _with_conj(
                        {
                            "block_id": "builtin:act_destroy_targets",
                            "params": {"count": 1, "target_ref": pf.pronoun_text},
                        }
                    ),
                    extra_targets,
                    None,
                )
            ls, lo = pf.location_pair("LOCATION_ONFIELD")
            params = {
                "location_self": ls,
                "location_opp": lo,
                "count": pf.count,
                "filter_expr": pf.to_lua_callable(),
                "filter_pipeline": pf.pipeline.to_dict(),
            }
            if pf.all_matching:
                params["all"] = True
                if not prior_targets:
                    extra_targets.append(
                        {
                            "block_id": "builtin:target_all_matching",
                            "params": {
                                "location_self": ls,
                                "location_opp": lo,
                                "filter_expr": pf.to_lua_callable(),
                                "filter_pipeline": pf.pipeline.to_dict(),
                                "category": "CATEGORY_DESTROY",
                            },
                        }
                    )
            return _with_conj({"block_id": "builtin:act_destroy_targets", "params": params}), extra_targets, None

    # 9. Banish (strict: rejects temporal/top-of-deck/face-down-delay modifiers!)
    m_ban = re.match(r"^banish\s+(.+)$", text, re.IGNORECASE)
    if m_ban:
        rest = m_ban.group(1).strip()
        if re.fullmatch(r"(?:it|that\s+target)\s+until\s+the\s+end\s+phase", rest, re.IGNORECASE):
            return (
                _with_conj(
                    {
                        "block_id": "builtin:act_banish_until_end_phase",
                        "params": {"position": "POS_FACEUP", "reset_phase": "PHASE_END"},
                    }
                ),
                extra_targets,
                None,
            )
        pf = _parse_card_filter_phrase(rest, default_location="LOCATION_ONFIELD|LOCATION_GRAVE")
        if pf.recognized:
            pos = pf.pipeline.position or "POS_FACEUP"
            if pf.is_pronoun:
                return (
                    _with_conj(
                        {
                            "block_id": "builtin:act_banish_targets",
                            "params": {
                                "count": 1,
                                "position": pos,
                                "target_ref": pf.pronoun_text,
                            },
                        }
                    ),
                    extra_targets,
                    None,
                )
            ls, lo = pf.location_pair("LOCATION_ONFIELD|LOCATION_GRAVE")
            return (
                _with_conj(
                    {
                        "block_id": "builtin:act_banish_targets",
                        "params": {
                            "location_self": ls,
                            "location_opp": lo,
                            "count": pf.count,
                            "position": pos,
                            "filter_pipeline": pf.pipeline.to_dict(),
                        },
                    }
                ),
                extra_targets,
                None,
            )

    # 10. Mill / Excavate / Send to GY / Shuffle into Deck
    m_mill = re.fullmatch(
        r"send\s+the\s+top\s+(\d+)\s+cards?\s+of\s+(your\s+opponent's|your)\s+deck\s+to\s+the\s+gy",
        low,
    )
    if m_mill:
        player = "1-tp" if "opponent" in m_mill.group(2) else "tp"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_mill_cards",
                    "params": {"player": player, "count": int(m_mill.group(1))},
                }
            ),
            extra_targets,
            None,
        )

    m_exc = re.fullmatch(
        r"excavate\s+the\s+top\s+(\d+)\s+cards?\s+of\s+(your\s+opponent's|your)\s+deck",
        low,
    )
    if m_exc:
        player = "1-tp" if "opponent" in m_exc.group(2) else "tp"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_excavate_top_n",
                    "params": {"player": player, "count": int(m_exc.group(1))},
                }
            ),
            extra_targets,
            None,
        )

    m_gy = re.match(r"^send\s+(.+?)\s+to\s+the\s+gy$", text, re.IGNORECASE)
    if m_gy:
        pf = _parse_card_filter_phrase(m_gy.group(1), default_location="LOCATION_DECK")
        if pf.recognized:
            ls, lo = pf.location_pair("LOCATION_DECK")
            return (
                _with_conj(
                    {
                        "block_id": "builtin:act_send_to_gy",
                        "params": {
                            "location_self": ls,
                            "location_opp": lo,
                            "count": pf.count,
                            "filter_pipeline": pf.pipeline.to_dict(),
                        },
                    }
                ),
                extra_targets,
                None,
            )

    if re.fullmatch(r"(?:place|return)\s+this\s+card\s+(?:on|to)\s+(?:the\s+)?top\s+of\s+(?:your|its\s+owner's)\s+deck", low):
        return _with_conj({"block_id": "builtin:act_return_self_to_deck_top", "params": {}}), extra_targets, None

    m_maxx = re.fullmatch(
        r"each\s+time\s+your\s+opponent\s+special\s+summons\s+a\s+monster\(s\)\s+this\s+turn,\s*immediately\s+draw\s+(\d+)\s+cards?",
        low,
    )
    if m_maxx:
        return (
            _with_conj({"block_id": "builtin:act_draw_on_opponent_spsummon", "params": {"count": int(m_maxx.group(1))}}),
            extra_targets,
            None,
        )

    m_shuf = re.match(r"^shuffle\s+(.+?)\s+into\s+the\s+deck$", text, re.IGNORECASE)
    if m_shuf:
        pf = _parse_card_filter_phrase(m_shuf.group(1))
        if pf.recognized:
            return (
                _with_conj(
                    {
                        "block_id": "builtin:act_shuffle_into_deck",
                        "params": {
                            "target_ref": pf.pronoun_text if pf.is_pronoun else pf.raw_text,
                        },
                    }
                ),
                extra_targets,
                None,
            )

    # 11. ATK / DEF / Counter / Battle actions
    m_atk = re.fullmatch(
        r"(?:this\s+card|it|that\s+target)\s+gains\s+(\d+)\s+atk(?:\s+until\s+the\s+end\s+of\s+this\s+turn)?",
        low,
    )
    if m_atk:
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_apply_atk_boost",
                    "params": {"amount": int(m_atk.group(1))},
                }
            ),
            extra_targets,
            None,
        )

    m_opp_disc = re.fullmatch(r"your\s+opponent\s+discards\s+(\d+)\s+cards?", low)
    if m_opp_disc:
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_discard_opponent",
                    "params": {"count": int(m_opp_disc.group(1))},
                }
            ),
            extra_targets,
            None,
        )

    m_ctr = re.fullmatch(
        r"place\s+(\d+)\s+counters?\s+on\s+(this\s+card|that\s+target|that\s+card)",
        low,
    )
    if m_ctr:
        tgt = "e:GetHandler()" if "this" in m_ctr.group(2) else "tc"
        return (
            _with_conj(
                {
                    "block_id": "builtin:act_add_counter",
                    "params": {"count": int(m_ctr.group(1)), "target": tgt},
                }
            ),
            extra_targets,
            None,
        )

    if re.fullmatch(r"this\s+card\s+cannot\s+attack\s+this\s+turn", low):
        return (
            _with_conj({"block_id": "builtin:restrict_cannot_attack_turn", "params": {}}),
            extra_targets,
            None,
        )

    if re.fullmatch(
        r"neither\s+player\s+can\s+activate\s+cards\s+or\s+effects\s+in\s+response\s+to\s+this\s+effect's\s+activation",
        low,
    ):
        return (
            _with_conj({"block_id": "builtin:chain_limit_neither_respond", "params": {}}),
            extra_targets,
            None,
        )

    # Unparsed operation -> in-place fallback!
    fb_step, fb_hl = _make_fallback_step(
        span,
        "operations",
        "Operation clause did not match any built-in or custom block with 100% certainty.",
        _suggest_blocks_for_clause(text, "operations"),
    )
    return _with_conj(fb_step), extra_targets, fb_hl


def _parse_continuous_or_procedure(
    span: _Span,
    custom_patterns: list[tuple[BlockDefinition, list[str]]],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Try parsing a standalone continuous modifier, floodgate, or summon procedure."""
    text = span.text.strip().rstrip(".")
    low = text.lower()

    # Check custom pack psct_patterns first (Undying, Transcendent, Mantle, etc.)
    custom_hit = _match_custom_psct_patterns(span.text.strip(), custom_patterns)
    if custom_hit is not None:
        blk, cparams = custom_hit
        return "custom", [{"block_id": blk.block_id, "params": cparams}], []

    if re.fullmatch(r"this\s+card\s+can\s+only\s+exist\s+in\s+face-up\s+attack\s+position", low):
        return "custom", [{"block_id": "builtin:attack_pos_only", "params": {}}], []

    if re.fullmatch(r"cannot\s+be\s+destroyed\s+by\s+battle", low):
        return "continuous", [{"block_id": "builtin:mod_cannot_destroy_battle", "params": {}}], []

    if re.fullmatch(
        r"cannot\s+be\s+destroyed\s+by\s+(?:your\s+opponent's\s+)?card\s+effects",
        low,
    ):
        return (
            "continuous",
            [
                {
                    "block_id": "builtin:mod_cannot_destroy_effect",
                    "params": {"opponent_only": "opponent" in low},
                }
            ],
            [],
        )

    if re.fullmatch(
        r"cannot\s+be\s+targeted\s+by\s+(?:your\s+opponent's\s+)?card\s+effects",
        low,
    ):
        return (
            "continuous",
            [
                {
                    "block_id": "builtin:mod_cannot_target_effect",
                    "params": {"opponent_only": "opponent" in low},
                }
            ],
            [],
        )

    m_imm = re.fullmatch(
        r"unaffected\s+by\s+(other\s+cards'|your\s+opponent's\s+card|spell/trap|monster)\s+effects",
        low,
    )
    if m_imm:
        kind = m_imm.group(1)
        val_fn = "aux.imval1"
        if "spell/trap" in kind:
            val_fn = "function(e,te) return te:IsSpellTrapEffect() end"
        elif "monster" in kind:
            val_fn = "function(e,te) return te:IsMonsterEffect() end"
        return (
            "continuous",
            [
                {
                    "block_id": "builtin:mod_unaffected_by_effects",
                    "params": {"value_fn": val_fn, "psct_phrase": span.text.strip()},
                }
            ],
            [],
        )

    if re.fullmatch(
        r"if\s+this\s+card\s+attacks\s+a\s+defense\s+position\s+monster,\s*inflict\s+piercing\s+battle\s+damage",
        low,
    ):
        return "continuous", [{"block_id": "builtin:mod_piercing_damage", "params": {}}], []

    if re.fullmatch(r"this\s+card\s+can\s+attack\s+directly", low):
        return "continuous", [{"block_id": "builtin:mod_direct_attack", "params": {}}], []

    if re.fullmatch(r"cannot\s+be\s+tributed", low):
        return "continuous", [{"block_id": "builtin:mod_cannot_tribute", "params": {}}], []

    if re.fullmatch(r"cannot\s+be\s+used\s+as\s+material\s+for\s+an\s+extra\s+deck\s+summon", low):
        return "continuous", [{"block_id": "builtin:mod_cannot_use_material", "params": {}}], []

    if re.fullmatch(r"you\s+take\s+no\s+battle\s+damage\s+from\s+battles\s+involving\s+this\s+card", low):
        return "continuous", [{"block_id": "builtin:mod_battle_damage_zero", "params": {}}], []

    m_atk_lnk = re.fullmatch(r"gains\s+(\d+)\s+atk\s+for\s+each\s+monster\s+this\s+card\s+points\s+to", low)
    if m_atk_lnk:
        return (
            "continuous",
            [{"block_id": "builtin:cont_atk_per_linked_monster", "params": {"per_monster": int(m_atk_lnk.group(1)), "filter_expr": "Card.IsMonster"}}],
            [],
        )

    m_eq_atk = re.fullmatch(r"(?:the\s+)?equipped\s+monster\s+gains\s+(\d+)\s+atk", low)
    if m_eq_atk:
        return (
            "continuous",
            [{"block_id": "builtin:mod_atk_gain_per_count", "params": {"scope": "EFFECT_TYPE_EQUIP", "code": "EFFECT_UPDATE_ATTACK", "per_unit": int(m_eq_atk.group(1)), "count_expr": "1", "range": "LOCATION_SZONE"}}],
            [],
        )

    if re.fullmatch(r"if\s+you\s+control\s+no\s+cards,\s*you\s+can\s+activate\s+this\s+card\s+from\s+your\s+hand", low):
        return (
            "continuous",
            [{"block_id": "builtin:cont_trap_act_in_hand", "params": {"condition_expr": "Duel.GetFieldGroupCount(e:GetHandlerPlayer(),LOCATION_ONFIELD,0)==0"}}],
            [],
        )

    if re.fullmatch(r"equip\s+only\s+to\s+a\s+matching\s+monster", low):
        return "custom", [{"block_id": "builtin:proc_equip_spell", "params": {"player": "PLAYER_ALL", "filter_expr": "nil", "extra_args": ""}}], []

    if re.fullmatch(
        r"fusion\s+summon\s+1\s+fusion\s+monster\s+from\s+your\s+extra\s+deck,\s*using\s+monsters\s+from\s+your\s+hand\s+or\s+field\s+as\s+fusion\s+material",
        low,
    ):
        return "custom", [{"block_id": "builtin:proc_fusion_spell_eff", "params": {}}], []

    m_atk_gain = re.fullmatch(r"gains\s+(\d+)\s+atk\s+for\s+each\s+(.+)", low)
    if m_atk_gain:
        per_unit = int(m_atk_gain.group(1))
        pf = _parse_card_filter_phrase(m_atk_gain.group(2), default_location="LOCATION_MZONE")
        if pf.recognized:
            ls, lo = pf.location_pair("LOCATION_MZONE")
            flt = pf.to_lua_callable()
            return (
                "continuous",
                [
                    {
                        "block_id": "builtin:mod_atk_gain_per_count",
                        "params": {
                            "per_unit": per_unit,
                            "count_expr": f"Duel.GetMatchingGroupCount({flt},tp,{ls},{lo},nil)",
                            "filter_pipeline": pf.pipeline.to_dict(),
                        },
                    }
                ],
                [],
            )

    if re.fullmatch(r"any\s+card\s+sent\s+to\s+the\s+gy\s+is\s+banished\s+instead", low):
        return "continuous", [{"block_id": "builtin:floodgate_macro_banish", "params": {}}], []

    if re.fullmatch(r"neither\s+player\s+can\s+activate\s+card\s+effects\s+in\s+the\s+gy", low):
        return "continuous", [{"block_id": "builtin:floodgate_cannot_activate_in_gy", "params": {}}], []

    if re.fullmatch(
        r"negate\s+the\s+effects\s+of\s+all\s+face-up\s+monsters\s+while\s+they\s+are\s+face-up\s+on\s+the\s+field",
        low,
    ):
        return "continuous", [{"block_id": "builtin:floodgate_negate_field_effects", "params": {}}], []

    # Summon procedures
    if re.match(
        r"^(?:cannot\s+be\s+normal\s+summoned/set\.\s*)?must\s+(?:first\s+)?be\s+special\s+summoned",
        low,
    ):
        return (
            "custom",
            [
                {
                    "block_id": "builtin:proc_must_spsummon",
                    "params": {"first_only": "first" in low, "psct_phrase": span.text.strip()},
                }
            ],
            [],
        )

    if re.fullmatch(r"1\s+tuner\s*\+\s*1\+\s*non-tuner\s+monsters?", low):
        return "custom", [{"block_id": "builtin:proc_synchro_tuner", "params": {}}], []

    m_xyz = re.fullmatch(r"(\d+)\s+level\s+(\d+)\s+monsters?", low)
    if m_xyz:
        return (
            "custom",
            [
                {
                    "block_id": "builtin:proc_xyz_attach",
                    "params": {
                        "material_count": int(m_xyz.group(1)),
                        "level": int(m_xyz.group(2)),
                    },
                }
            ],
            [],
        )

    m_lnk = re.fullmatch(r"(\d+)\+\s+(?:effect\s+)?monsters?", low)
    if m_lnk:
        return (
            "custom",
            [
                {
                    "block_id": "builtin:proc_link_summon",
                    "params": {"min_count": int(m_lnk.group(1))},
                }
            ],
            [],
        )

    return "", [], []


# ---------------------------------------------------------------------------
# Public API 1: psct_to_blocks
# ---------------------------------------------------------------------------


_OPT_SENTENCE_RE = re.compile(
    r'^You\s+can\s+only\s+(?:use|activate)\s+(?:(this|each|the\s+\d+(?:st|nd|rd|th))\s+effect|1)\s+(?:of\s+"([^"]+)"\s+)?once\s+per\s+(turn|Duel)(?:,\s*and\s+only\s+once\s+that\s+turn)?\.?$',
    re.IGNORECASE,
)

_CARD_NAME_OPT_RE = re.compile(
    r'^You\s+can\s+only\s+activate\s+1\s+"([^"]+)"\s+per\s+(turn|Duel)\.?$',
    re.IGNORECASE,
)


def _merge_compound_sentences(sentences: list[_Span], raw_text: str) -> list[_Span]:
    """Merge multi-sentence procedures like `Cannot be Normal Summoned/Set. Must be Special Summoned...`."""
    merged: list[_Span] = []
    i = 0
    while i < len(sentences):
        cur = sentences[i]
        low = cur.text.lower().strip()
        if (
            low == "cannot be normal summoned/set."
            and i + 1 < len(sentences)
            and sentences[i + 1].text.lower().startswith("must ")
        ):
            nxt = sentences[i + 1]
            merged.append(_Span(raw_text[cur.start : nxt.end], cur.start, nxt.end))
            i += 2
            continue
        if (
            low.startswith("undying")
            and i + 1 < len(sentences)
            and sentences[i + 1].text.lower().startswith("this effect and its activation cannot be negated")
        ):
            nxt = sentences[i + 1]
            merged.append(_Span(raw_text[cur.start : nxt.end], cur.start, nxt.end))
            i += 2
            continue
        if (
            low.startswith("activate and resolve this card only while you control \"apocalypse\"")
            and i + 2 < len(sentences)
            and "cannot target or be equipped" in sentences[i + 1].text.lower()
            and "special summon the target" in sentences[i + 2].text.lower()
        ):
            end_sp = sentences[i + 2]
            merged.append(_Span(raw_text[cur.start : end_sp.end], cur.start, end_sp.end))
            i += 3
            continue
        merged.append(cur)
        i += 1
    return merged


def psct_to_blocks(
    psct_text: str,
    passcode: int = 0,
    name: str = "",
    card_type_hint: str = "Monster",
    block_registry: BlockRegistry | None = None,
) -> dict[str, Any]:
    """Parse Yu-Gi-Oh! PSCT card text into a VisualCardProgram dict with in-place fallbacks."""
    if not isinstance(psct_text, str):
        raise TypeError("psct_text must be a string")

    registry = block_registry or BlockRegistry()
    custom_patterns = _load_custom_psct_patterns(registry)
    warnings: list[str] = []
    extracted_name = name.strip()

    hint_low = (card_type_hint or "Monster").lower()
    is_spell = "spell" in hint_low
    is_trap = "trap" in hint_low
    is_spell_trap = is_spell or is_trap

    pend_span, mon_span = _split_pendulum_sections(psct_text)
    section_list: list[tuple[bool, _Span]] = []
    if pend_span is not None and pend_span.text:
        section_list.append((True, pend_span))
    if mon_span is not None and mon_span.text:
        section_list.append((False, mon_span))

    effects: list[EffectGraph] = []
    all_highlights: list[dict[str, Any]] = []
    matched_units = 0
    fallback_count = 0
    eff_idx = 0

    for is_pend, sec_span in section_list:
        paragraphs = _split_paragraphs(sec_span.text, sec_span.start)
        for para in paragraphs:
            raw_sentences = _split_sentences_preserve_quotes(para)
            sentences = _merge_compound_sentences(raw_sentences, psct_text)

            for sent in sentences:
                sent_text = sent.text.strip()
                if not sent_text:
                    continue

                # OPT / OPD suffix sentence attaches to preceding effect(s)
                m_opt = _OPT_SENTENCE_RE.match(sent_text) or _CARD_NAME_OPT_RE.match(sent_text)
                if m_opt:
                    groups = m_opt.groups()
                    if len(groups) == 3:
                        scope, qname, unit = groups
                    else:
                        scope, qname, unit = "this", groups[0], groups[1]
                    if qname and not extracted_name:
                        extracted_name = qname.strip()
                    is_duel = (unit or "").lower() == "duel"
                    if effects:
                        targets = (
                            [e for e in effects if (is_pend and e.category == "pendulum_ignition") or (not is_pend and e.category != "pendulum_ignition")]
                            if (scope or "").lower() == "each"
                            else [effects[-1]]
                        )
                        for tgt_eff in targets:
                            tgt_eff.opt = "hard"
                            if is_duel and "EFFECT_COUNT_CODE_DUEL" not in tgt_eff.property_flags:
                                tgt_eff.property_flags.append("EFFECT_COUNT_CODE_DUEL")
                            if tgt_eff.effect_text_psct and sent_text not in tgt_eff.effect_text_psct:
                                tgt_eff.effect_text_psct = f"{tgt_eff.effect_text_psct} {sent_text}"
                    else:
                        warnings.append(f"Orphan OPT clause ignored: {sent_text}")
                    continue

                # Chain-limit follow-up sentence
                if (
                    effects
                    and re.fullmatch(
                        r"neither\s+player\s+can\s+activate\s+cards\s+or\s+effects\s+in\s+response\s+to\s+this\s+effect's\s+activation\.?",
                        sent_text.lower(),
                    )
                ):
                    effects[-1].operations.append(
                        {"block_id": "builtin:chain_limit_neither_respond", "params": {}}
                    )
                    matched_units += 1
                    continue

                # Check standalone continuous modifier / summon procedure / custom block
                colon_idx = _find_outside_quotes(sent_text, ":")
                semi_idx = _find_outside_quotes(sent_text, ";")

                if colon_idx < 0 and semi_idx < 0:
                    proc_cat, proc_ops, proc_hls = _parse_continuous_or_procedure(sent, custom_patterns)
                    if proc_cat:
                        eff_idx += 1
                        eff = EffectGraph(
                            effect_id=f"e{eff_idx}",
                            description_index=0 if proc_cat != "custom" else None,
                            category=proc_cat,
                            range="LOCATION_PZONE" if is_pend else ("LOCATION_SZONE" if is_spell_trap else "LOCATION_MZONE"),
                            operations=proc_ops,
                            effect_text_psct=sent_text,
                            psct_fallback_highlights=proc_hls,
                        )
                        effects.append(eff)
                        matched_units += len(proc_ops)
                        continue

                # Activated / Trigger / Ignition / Quick / Spell / Trap sentence
                eff_idx += 1
                eff_category = (
                    "pendulum_ignition"
                    if is_pend
                    else ("activate_trap" if is_trap else ("activate_spell" if is_spell else "ignition"))
                )
                eff_range = "LOCATION_PZONE" if is_pend else ("" if is_spell_trap else "LOCATION_MZONE")
                eff_event = "EVENT_FREE_CHAIN" if (is_spell_trap or eff_category == "quick") else ""
                eff_opt = "none"
                conditions: list[dict[str, Any]] = []
                costs: list[dict[str, Any]] = []
                targets: list[dict[str, Any]] = []
                operations: list[dict[str, Any]] = []
                eff_highlights: list[dict[str, Any]] = []
                prop_flags: list[str] = []

                # Slice sentence into (cond_span, cost_target_span, op_span)
                cond_span: _Span | None = None
                ct_span: _Span | None = None
                op_span: _Span | None = None

                if colon_idx >= 0 and semi_idx > colon_idx:
                    cond_span = sent.slice(0, colon_idx)
                    ct_span = sent.slice(colon_idx + 1, semi_idx)
                    op_span = sent.slice(semi_idx + 1, len(sent_text))
                elif colon_idx >= 0:
                    cond_span = sent.slice(0, colon_idx)
                    op_span = sent.slice(colon_idx + 1, len(sent_text))
                elif semi_idx >= 0:
                    ct_span = sent.slice(0, semi_idx)
                    op_span = sent.slice(semi_idx + 1, len(sent_text))
                else:
                    op_span = sent

                # Parse Condition/Trigger lane
                if cond_span is not None and cond_span.text:
                    c_res = _parse_condition_clause(cond_span, is_spell_trap=is_spell_trap)
                    if c_res["category"] != "ignition" or not is_spell_trap:
                        if is_pend and c_res["category"] == "ignition":
                            eff_category = "pendulum_ignition"
                        elif not (is_spell_trap and c_res["category"] == "ignition"):
                            eff_category = c_res["category"]
                    if c_res["event_code"]:
                        eff_event = c_res["event_code"]
                    if c_res["opt"] != "none":
                        eff_opt = c_res["opt"]
                    conditions.extend(c_res["conditions"])
                    for fb in c_res["fallbacks"]:
                        eff_highlights.append(fb)
                        fallback_count += 1
                    matched_units += sum(
                        1 for st in c_res["conditions"] if st["block_id"] != "builtin:psct_fallback"
                    )
                    if not c_res["conditions"] and not c_res["fallbacks"]:
                        # Pure trigger frame (e.g. `If this card is Normal or Special Summoned:`)
                        matched_units += 1

                # Strip leading "You can " from first post-colon span
                is_optional = False
                if ct_span is not None and ct_span.text:
                    m_yc = re.match(r"^You\s+can\s+", ct_span.text, re.IGNORECASE)
                    if m_yc:
                        is_optional = True
                        ct_span = ct_span.slice(m_yc.end(), len(ct_span.text))
                    for sub_span in _split_cost_target_clauses(ct_span):
                        lane, step, hl = _parse_cost_or_target_clause(sub_span)
                        if lane == "targets" and step is not None:
                            targets.append(step)
                        elif step is not None:
                            costs.append(step)
                        if hl is not None:
                            eff_highlights.append(hl)
                            fallback_count += 1
                        else:
                            matched_units += 1

                if op_span is not None and op_span.text:
                    if ct_span is None:
                        m_yc = re.match(r"^You\s+can\s+", op_span.text, re.IGNORECASE)
                        if m_yc:
                            is_optional = True
                            op_span = op_span.slice(m_yc.end(), len(op_span.text))

                    for conj, cl_span in _split_operation_conjunctions(op_span):
                        op_step, extra_tgs, fb_hl = _parse_operation_clause(
                            cl_span,
                            conj,
                            custom_patterns,
                            prior_targets=targets,
                        )
                        operations.append(op_step)
                        targets.extend(extra_tgs)
                        if fb_hl is not None:
                            eff_highlights.append(fb_hl)
                            fallback_count += 1
                        else:
                            matched_units += 1

                if is_optional:
                    prop_flags_note = "optional"
                    _ = prop_flags_note

                # Sync target category with primary operation if available
                if targets and operations:
                    first_op_bid = operations[0]["block_id"]
                    cat_map = {
                        "builtin:act_destroy_targets": "CATEGORY_DESTROY",
                        "builtin:act_banish_targets": "CATEGORY_REMOVE",
                        "builtin:act_return_to_hand": "CATEGORY_TOHAND",
                        "builtin:act_special_summon": "CATEGORY_SPECIAL_SUMMON",
                        "builtin:act_special_summon_negated": "CATEGORY_SPECIAL_SUMMON",
                        "builtin:act_send_to_gy": "CATEGORY_TOGRAVE",
                    }
                    if first_op_bid in cat_map:
                        for tg in targets:
                            if "category" in tg.get("params", {}):
                                tg["params"]["category"] = cat_map[first_op_bid]

                eff = EffectGraph(
                    effect_id=f"e{eff_idx}",
                    description_index=max(0, eff_idx - 1) if eff_idx <= 16 else 0,
                    category=eff_category,
                    range=eff_range,
                    opt=eff_opt,
                    count=1,
                    event_code=eff_event,
                    property_flags=prop_flags,
                    conditions=conditions,
                    costs=costs,
                    targets=targets,
                    operations=operations,
                    effect_text_psct=sent_text,
                    psct_fallback_highlights=eff_highlights,
                )
                effects.append(eff)
                all_highlights.extend(eff_highlights)

    total_units = matched_units + fallback_count
    if total_units == 0:
        coverage_ratio = 1.0 if not psct_text.strip() else 0.0
    else:
        coverage_ratio = round(matched_units / total_units, 4)

    prog = VisualCardProgram(
        passcode=passcode,
        name=extracted_name,
        effects=effects,
        effect_text_psct=psct_text,
        psct_fallback_highlights=all_highlights,
    )
    prog_dict = program_to_dict(prog)
    return {
        "ok": True,
        "program": prog_dict,
        "fallback_count": fallback_count,
        "highlights": all_highlights,
        "warnings": warnings,
        "coverage_ratio": coverage_ratio,
    }


# ---------------------------------------------------------------------------
# Public API 2: blocks_to_psct
# ---------------------------------------------------------------------------


def _render_condition_step(
    step: dict[str, Any],
    registry: BlockRegistry,
) -> str:
    bid = step.get("block_id", "")
    params = dict(step.get("params", {}))

    if bid in ("builtin:psct_fallback", "psct_fallback"):
        return str(params.get("text", "")).strip()

    if isinstance(params.get("psct_phrase"), str) and params["psct_phrase"].strip():
        return params["psct_phrase"].strip()

    if bid in ("builtin:cond_phase_main", "cond_phase_main"):
        player = params.get("player", "tp")
        if player == "1-tp":
            return "during your opponent's Main Phase"
        if player == "both":
            return "during the Main Phase"
        return "during your Main Phase"

    if bid in ("builtin:cond_turn_player", "cond_turn_player"):
        owner = params.get("owner", "tp")
        return "during your opponent's turn" if owner == "1-tp" else "during your turn"

    if bid in ("builtin:cond_control_name", "cond_control_name"):
        code = str(params.get("card_code", "0"))
        q = code if code.startswith('"') else f'"{code}"'
        return f"if you do not control {q}" if params.get("negate") else f"if you control {q}"

    if bid in ("builtin:cond_control_archetype", "cond_control_archetype"):
        sc = str(params.get("setcode", "0x0e00"))
        q = sc if sc.startswith('"') else f'"{sc}"'
        loc = str(params.get("location", "LOCATION_MZONE"))
        noun = "monster" if loc == "LOCATION_MZONE" else "card"
        return f"if you control a face-up {q} {noun}"

    if bid in ("builtin:cond_control_no_monsters", "cond_control_no_monsters"):
        return "if you control no monsters"

    if bid in ("builtin:cond_opponent_controls_more", "cond_opponent_controls_more"):
        return "if your opponent controls more monsters than you do"

    if bid in ("builtin:cond_lp_below", "cond_lp_below"):
        return f"if your LP is lower than {params.get('lp', 4000)}"

    if bid in ("builtin:cond_lp_higher", "cond_lp_higher"):
        return "if your LP is higher than your opponent's"

    if bid in ("builtin:cond_card_is_equipped", "cond_card_is_equipped"):
        return "while this card is equipped"

    if bid in ("builtin:cond_exact_cards_in_hand", "cond_exact_cards_in_hand"):
        mn = params.get("min_count", 0)
        mx = params.get("max_count", 0)
        if mn == 0 and mx == 0:
            return "if you have no cards in your hand"
        return f"if you have {mn} to {mx} cards in your hand"

    if bid in ("builtin:cond_chain_is_monster_spell_trap", "cond_chain_is_monster_spell_trap"):
        return "when a Spell/Trap Card, or monster effect, is activated"

    if bid in ("builtin:cond_control_no_cards", "cond_control_no_cards"):
        return "if you control no cards"

    if bid in ("builtin:cond_opponent_main_phase", "cond_opponent_main_phase"):
        return "during your opponent's Main Phase"

    if bid in ("builtin:cond_left_field_to_gy", "cond_left_field_to_gy"):
        return "if this card is sent from the field to the GY"

    if bid in ("builtin:cond_attack_target_self_no_overlay", "cond_attack_target_self_no_overlay"):
        return "when this card is targeted for an attack while it has no Xyz Materials"

    if bid in ("builtin:cond_chain_targets_your_field", "cond_chain_targets_your_field"):
        if params.get("opponent_only", True):
            return "when your opponent activates a card or effect that targets a card(s) you control"
        return "when a card or effect is activated that targets a card(s) you control"

    if bid in ("builtin:cond_chain_destroys_card_on_field", "cond_chain_destroys_card_on_field"):
        return "when a card or effect is activated that would destroy a card(s) on the field"

    if bid in ("builtin:cond_chain_includes_deck_action", "cond_chain_includes_deck_action"):
        return "when a card or effect is activated that includes adding a card from the Deck to the hand, Special Summoning from the Deck, or sending a card from the Deck to the GY"

    blk = registry.get(bid)
    if blk and blk.psct_template:
        merged = {**blk.defaults, **params}
        try:
            return blk.psct_template.format(**merged).strip()
        except KeyError:
            return blk.psct_template.strip()
    return bid


def _psct_player(player: Any, *, possessive: bool = False) -> str:
    raw = str(player or "tp").strip()
    if raw in ("1-tp", "1", "PLAYER_OPPONENT"):
        return "your opponent's" if possessive else "your opponent"
    if raw in ("PLAYER_ALL", "both"):
        return "both players'" if possessive else "both players"
    if raw in ("PLAYER_NONE", "nil"):
        return "neither player's" if possessive else "neither player"
    return "your" if possessive else "you"


def _psct_card_ref(ref: Any) -> str:
    raw = str(ref or "tc").strip()
    if raw in ("e:GetHandler()", "c", "self"):
        return "this card"
    if raw in ("Duel.GetFirstTarget()", "tc", "tc2"):
        return "that target" if raw == "Duel.GetFirstTarget()" else ("the other card" if raw == "tc2" else "that card")
    if raw in ("Duel.GetTargetCards(e)", "tg"):
        return "those targets"
    if raw in ("g", "eg"):
        return "those cards"
    if raw == "token":
        return "that Token"
    if raw == "e":
        return "this effect"
    return raw


def _psct_position(pos: Any) -> str:
    return {
        "POS_FACEUP": "face-up",
        "POS_FACEDOWN": "face-down",
        "POS_FACEUP_ATTACK": "face-up Attack Position",
        "POS_FACEUP_DEFENSE": "face-up Defense Position",
        "POS_FACEDOWN_ATTACK": "face-down Attack Position",
        "POS_FACEDOWN_DEFENSE": "face-down Defense Position",
        "POS_ATTACK": "Attack Position",
        "POS_DEFENSE": "Defense Position",
    }.get(str(pos or "").strip(), str(pos or "").strip())


def _psct_location_noun(loc: Any) -> str:
    parts = [p.strip() for p in str(loc or "").split("|") if p.strip() and p.strip() != "0"]
    mapping = {
        "LOCATION_HAND": "hand",
        "LOCATION_DECK": "Deck",
        "LOCATION_GRAVE": "GY",
        "LOCATION_EXTRA": "Extra Deck",
        "LOCATION_REMOVED": "banishment",
        "LOCATION_MZONE": "Monster Zone",
        "LOCATION_SZONE": "Spell & Trap Zone",
        "LOCATION_PZONE": "Pendulum Zone",
        "LOCATION_FZONE": "Field Zone",
        "LOCATION_ONFIELD": "field",
        "LOCATION_OVERLAY": "Xyz Material",
    }
    names = [mapping.get(p, p) for p in parts]
    if not names:
        return "field"
    if len(names) == 1:
        return names[0]
    return " or ".join(names)


def _describe_loc_pair(loc_self: Any, loc_opp: Any) -> str:
    ls = str(loc_self or "0").strip()
    lo = str(loc_opp or "0").strip()
    if ls != "0" and lo != "0":
        return f" from either player's {_psct_location_noun(ls)}" if ls == lo else f" from {_psct_location_noun(ls)} or your opponent's {_psct_location_noun(lo)}"
    if lo != "0":
        noun = _psct_location_noun(lo)
        return " your opponent controls" if noun == "field" else f" in your opponent's {noun}"
    if ls != "0":
        noun = _psct_location_noun(ls)
        return " you control" if noun == "field" else f" from your {noun}"
    return ""


def _plural_from_expr(mn: Any, mx: Any, singular: str, plural_form: str | None = None) -> str:
    try:
        if int(mn) == 1 and int(mx) == 1:
            return singular
    except (TypeError, ValueError):
        pass
    return plural_form or f"{singular}s"


def _psct_effect_code(code: Any, value: Any = None) -> str:
    c = str(code or "").strip()
    val_str = str(value if value is not None else "0").strip()
    is_neg = False
    abs_val = val_str
    try:
        num = int(val_str)
        if num < 0:
            is_neg = True
            abs_val = str(abs(num))
    except ValueError:
        if val_str.startswith("-"):
            is_neg = True
            abs_val = val_str[1:].strip()

    if c == "EFFECT_UPDATE_ATTACK":
        return f"lose {abs_val} ATK" if is_neg else f"gain {abs_val} ATK"
    if c == "EFFECT_UPDATE_DEFENSE":
        return f"lose {abs_val} DEF" if is_neg else f"gain {abs_val} DEF"
    if c in ("EFFECT_SET_ATTACK", "EFFECT_SET_ATTACK_FINAL"):
        return f"set ATK to {val_str}"
    if c in ("EFFECT_SET_DEFENSE", "EFFECT_SET_DEFENSE_FINAL"):
        return f"set DEF to {val_str}"
    fixed = {
        "EFFECT_DISABLE": "negate its effects",
        "EFFECT_DISABLE_EFFECT": "negate its effects",
        "EFFECT_INDESTRUCTABLE_BATTLE": "cannot be destroyed by battle",
        "EFFECT_INDESTRUCTABLE_EFFECT": "cannot be destroyed by card effects",
        "EFFECT_CANNOT_ATTACK": "cannot attack",
        "EFFECT_CANNOT_ATTACK_ANNOUNCE": "cannot declare an attack",
        "EFFECT_CANNOT_BE_EFFECT_TARGET": "cannot be targeted by card effects",
        "EFFECT_IMMUNE_EFFECT": "unaffected by card effects",
        "EFFECT_CANNOT_SPECIAL_SUMMON": "cannot Special Summon monsters",
        "EFFECT_CANNOT_SUMMON": "cannot Normal Summon/Set monsters",
        "EFFECT_CANNOT_ACTIVATE": "cannot activate effects",
        "EFFECT_CANNOT_TRIGGER": "cannot activate its effects",
        "EFFECT_CANNOT_BE_SYNCHRO_MATERIAL": "cannot be used as Synchro Material",
        "EFFECT_CANNOT_BE_XYZ_MATERIAL": "cannot be used as Xyz Material",
        "EFFECT_CANNOT_BE_FUSION_MATERIAL": "cannot be used as Fusion Material",
        "EFFECT_CANNOT_BE_LINK_MATERIAL": "cannot be used as Link Material",
        "EFFECT_DIRECT_ATTACK": "can attack directly",
        "EFFECT_EXTRA_ATTACK": "can make an extra attack",
        "EFFECT_PIERCE": "inflicts piercing battle damage",
        "EFFECT_CHANGE_LEVEL": f"become Level {val_str}",
        "EFFECT_UPDATE_LEVEL": f"change Level by {val_str}",
        "EFFECT_CHANGE_ATTRIBUTE": "change Attribute",
        "EFFECT_CHANGE_RACE": "change Type",
        "EFFECT_LEAVE_FIELD_REDIRECT": "banish when it leaves the field" if val_str == "LOCATION_REMOVED" else "redirect when it leaves the field",
        "EFFECT_SKIP_BP": "skip the next Battle Phase",
        "EFFECT_SKIP_DP": "skip the next Draw Phase",
        "EFFECT_NO_EFFECT_DAMAGE": "take no effect damage",
        "EFFECT_AVOID_BATTLE_DAMAGE": "take no battle damage",
    }
    if c in fixed:
        return fixed[c]
    human = c.removeprefix("EFFECT_").replace("_", " ").lower()
    return human or "modifier"


def _render_operation_step_list(
    steps: list[dict[str, Any]],
    registry: BlockRegistry,
    card_name: str,
) -> str:
    """Render a list of nested operation steps, honoring conjunctions and break effects."""
    out = ""
    pending_sep: str | None = None
    for sub in steps:
        if not isinstance(sub, dict):
            continue
        sbid = sub.get("block_id", "")
        if sbid in ("builtin:act_break_effect", "act_break_effect"):
            if out:
                pending_sep = ", then "
            else:
                out = "then"
            continue
        txt = _render_operation_step(sub, registry, card_name).strip()
        if not txt:
            continue
        if not out:
            out = txt
        else:
            sep = pending_sep or _CONJUNCTION_TO_PSCT.get(str(sub.get("conjunction", "")), ", and ")
            out += f"{sep}{txt}"
        pending_sep = None
    return out


def _render_cost_step(
    step: dict[str, Any],
    registry: BlockRegistry,
) -> str:
    bid = step.get("block_id", "")
    params = dict(step.get("params", {}))

    if bid in ("builtin:psct_fallback", "psct_fallback"):
        return str(params.get("text", "")).strip()
    if bid in ("builtin:cost_pay_half_lp", "cost_pay_half_lp"):
        return "pay half your LP"
    if bid in ("builtin:cost_pay_lp", "cost_pay_lp", "builtin:cost_pay_fixed_lp", "cost_pay_fixed_lp"):
        return f"pay {params.get('amount', 1000)} LP"
    if bid in ("builtin:cost_discard", "cost_discard"):
        cnt = int(params.get("count", 1))
        return f"discard {cnt} {_plural(cnt, 'card')}"
    if bid in ("builtin:cost_discard_exact", "cost_discard_exact"):
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"discard {_render_filter_phrase(fp, count=cnt, include_location=False)}"
        return f"discard {cnt} {_plural(cnt, 'card')}"
    if bid in ("builtin:cost_tribute_self", "cost_tribute_self"):
        return "Tribute this card"
    if bid in ("builtin:cost_tribute_other", "cost_tribute_other"):
        cnt = int(params.get("count", 1))
        return f"Tribute {cnt} other {_plural(cnt, 'monster')}"
    if bid in ("builtin:cost_tribute_monster", "cost_tribute_monster"):
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"Tribute {_render_filter_phrase(fp, count=cnt, include_location=False)}"
        return f"Tribute {cnt} {_plural(cnt, 'monster')}"
    if bid in ("builtin:cost_banish_self", "cost_banish_self"):
        return "banish this card"
    if bid in ("builtin:cost_banish_gy", "cost_banish_gy"):
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"banish {_render_filter_phrase(fp, count=cnt, location_prep='from')}"
        return f"banish {cnt} {_plural(cnt, 'card')} from your GY"
    if bid in ("builtin:cost_banish_hand_or_gy", "cost_banish_hand_or_gy"):
        cnt = int(params.get("count", 1))
        return f"banish {cnt} {_plural(cnt, 'card')} from your hand or GY"
    if bid in ("builtin:cost_detach_xyz", "cost_detach_xyz"):
        cnt = int(params.get("count", 1))
        return f"detach {cnt} {_plural(cnt, 'material')} from this card"
    if bid in ("builtin:cost_remove_counter", "cost_remove_counter"):
        cnt = int(params.get("count", 1))
        return f"remove {cnt} {_plural(cnt, 'Counter')} from this card"
    if bid in ("builtin:cost_mill_deck", "cost_mill_deck"):
        cnt = int(params.get("count", 1))
        return f"send the top {cnt} {_plural(cnt, 'card')} of your Deck to the GY"
    if bid in ("builtin:cost_reveal_hand", "cost_reveal_hand"):
        cnt = int(params.get("count", 1))
        return f"reveal {cnt} {_plural(cnt, 'card')} in your hand"
    if bid in ("builtin:cost_send_field_to_gy", "cost_send_field_to_gy"):
        cnt = int(params.get("count", 1))
        return f"send {cnt} {_plural(cnt, 'card')} you control to the GY"
    if bid in ("builtin:cost_discard_self", "cost_discard_self"):
        return "discard this card"
    if bid in ("builtin:cost_send_self_to_gy", "cost_send_self_to_gy"):
        return "send this card from your hand or field to the GY"
    if bid in ("builtin:cost_tribute_linked_monster", "cost_tribute_linked_monster"):
        cnt = int(params.get("count", 1))
        return f"Tribute {cnt} {_plural(cnt, 'monster')} this card points to"

    if bid in ("builtin:cost_check_and_pay", "cost_check_and_pay"):
        kind = str(params.get("action_kind", "pay_lp"))
        mn = params.get("min_count", 1)
        mx = params.get("max_count", 1)
        amt = params.get("amount_expr", 500)
        cnt_txt = f"{mn}" if str(mn) == str(mx) else f"{mn} to {mx}"
        loc_desc = _describe_loc_pair(params.get("loc_self", "LOCATION_HAND"), params.get("loc_opp", "0"))
        if kind == "discard":
            return f"discard {cnt_txt} {_plural_from_expr(mn, mx, 'card')}"
        if kind == "release":
            return f"Tribute {cnt_txt} {_plural_from_expr(mn, mx, 'monster')}{loc_desc}"
        if kind == "to_grave":
            return f"send {cnt_txt} {_plural_from_expr(mn, mx, 'card')}{loc_desc} to the GY"
        if kind == "remove":
            return f"banish {cnt_txt} {_plural_from_expr(mn, mx, 'card')}{loc_desc}"
        if kind == "detach":
            return f"detach {cnt_txt} {_plural_from_expr(mn, mx, 'material')} from this card"
        if kind == "remove_counter":
            return f"remove {cnt_txt} {_plural_from_expr(mn, mx, 'Counter')} from this card"
        if kind == "confirm":
            return f"reveal {cnt_txt} {_plural_from_expr(mn, mx, 'card')} in your hand"
        if kind == "mill":
            return f"send the top {mn} {_plural_from_expr(mn, mn, 'card')} of your Deck to the GY"
        return f"pay {amt} LP"

    if bid in ("builtin:cost_activity_lock", "cost_activity_lock"):
        lock_code = str(params.get("lock_code", "EFFECT_CANNOT_SPECIAL_SUMMON"))
        kind = str(params.get("activity_kind", "spsummon"))
        if lock_code == "EFFECT_CANNOT_SPECIAL_SUMMON":
            return "restrict Special Summoning for the turn"
        if lock_code == "EFFECT_CANNOT_ATTACK" or kind == "attack":
            return "restrict this card from attacking this turn"
        return f"apply turn restriction ({kind})"

    if bid in ("builtin:cost_set_label", "cost_set_label"):
        return f"record cost choice ({params.get('label_value', '1')})"

    blk = registry.get(bid)
    if blk and blk.psct_template:
        merged = {**blk.defaults, **params}
        try:
            return blk.psct_template.format(**merged).strip()
        except KeyError:
            return blk.psct_template.strip()
    return bid


def _render_target_step(
    step: dict[str, Any],
    registry: BlockRegistry,
) -> str:
    bid = step.get("block_id", "")
    params = dict(step.get("params", {}))

    if bid in ("builtin:psct_fallback", "psct_fallback"):
        return str(params.get("text", "")).strip()
    if bid in ("builtin:target_all_matching", "target_all_matching"):
        # Non-targeting group: rendered inside the operation step
        return ""

    if bid in ("builtin:target_select_cards", "target_select_cards"):
        mn = params.get("min_count", 1)
        mx = params.get("max_count", 1)
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            cnt_i = int(mn) if str(mn).isdigit() else 1
            return f"target {_render_filter_phrase(fp, count=cnt_i, location_prep='in')}"
        ls = str(params.get("loc_self", "0"))
        lo = str(params.get("loc_opp", "LOCATION_ONFIELD"))
        loc = ls if ls != "0" else lo
        ctrl = "both" if (ls != "0" and lo != "0") else ("1-tp" if lo != "0" else "tp")
        fp = FilterPipelineSpec(location=loc, controller=ctrl)
        if str(mn) != str(mx):
            cnt_mx = int(mx) if str(mx).isdigit() else 2
            phrase = _render_filter_phrase(fp, count=cnt_mx, location_prep="in")
            prefix = f"up to {mx} " if str(mn) == "1" else f"{mn} to {mx} "
            phrase = re.sub(r"^\d+\s+", prefix, phrase)
            return f"target {phrase}"
        cnt_i = int(mn) if str(mn).isdigit() else 1
        return f"target {_render_filter_phrase(fp, count=cnt_i, location_prep='in')}"

    if bid in ("builtin:target_check_requirement", "target_check_requirement"):
        return "verify activation legality"

    if bid in ("builtin:target_operation_info", "target_operation_info"):
        cat = str(params.get("category", "CATEGORY_DESTROY"))
        cat_label = cat.removeprefix("CATEGORY_").replace("_", " ").lower()
        prefix = "possibly " if params.get("possible") else ""
        return f"prepare to {prefix}{cat_label}"

    if bid in ("builtin:target_player_param", "target_player_param"):
        mode = str(params.get("mode", "target_player"))
        val = params.get("value_expr", "tp")
        if mode == "target_param":
            return f"declare parameter ({val})"
        who = _psct_player(val)
        return "target yourself" if who == "you" else f"target {who}"

    if bid in ("builtin:target_chain_limit", "target_chain_limit"):
        if params.get("till_chain_end"):
            return "neither player can activate cards or effects in response until the end of this Chain"
        return "neither player can activate cards or effects in response"

    mn = int(params.get("min_count", 1))
    if isinstance(params.get("filter_pipeline"), dict):
        fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
        return f"target {_render_filter_phrase(fp, count=mn, location_prep='in')}"

    ls = str(params.get("location_self", "0"))
    lo = str(params.get("location_opp", "LOCATION_ONFIELD"))
    loc = ls if ls != "0" else lo
    ctrl = "both" if (ls != "0" and lo != "0") else ("1-tp" if lo != "0" else "tp")
    fp = FilterPipelineSpec(location=loc, controller=ctrl)
    return f"target {_render_filter_phrase(fp, count=mn, location_prep='in')}"


def _render_operation_step(
    step: dict[str, Any],
    registry: BlockRegistry,
    card_name: str,
) -> str:
    bid = step.get("block_id", "")
    params = dict(step.get("params", {}))

    if bid in ("builtin:psct_fallback", "psct_fallback"):
        return str(params.get("text", "")).strip()

    if bid in ("builtin:psct_conjunction", "psct_conjunction"):
        first_steps = step.get("first_steps", [])
        next_steps = step.get("next_steps", [])
        kind = str(params.get("kind", "and_if_you_do"))
        conj_str = _CONJUNCTION_TO_PSCT.get(kind, ", and ")
        first_txt = ", ".join(_render_operation_step(s, registry, card_name) for s in first_steps)
        next_txt = ", ".join(_render_operation_step(s, registry, card_name) for s in next_steps)
        return f"{first_txt}{conj_str}{next_txt}".strip()

    if bid in ("builtin:loop_for_each_card", "loop_for_each_card"):
        branches = step.get("branches") if isinstance(step.get("branches"), dict) else {}
        nested = step.get("steps")
        if nested is None:
            nested = branches.get("steps") or branches.get("body") or []
        body_txt = _render_operation_step_list(nested or [], registry, card_name)
        vn = str(params.get("var_name", "tc"))
        it = str(params.get("iter_expr", "aux.Next(g)"))
        if body_txt:
            return f"for each card ({vn} in {it}), {body_txt}"
        return f"for each card ({vn} in {it})"

    if bid in ("builtin:loop_numeric", "loop_numeric"):
        branches = step.get("branches") if isinstance(step.get("branches"), dict) else {}
        nested = step.get("steps")
        if nested is None:
            nested = branches.get("steps") or branches.get("body") or []
        body_txt = _render_operation_step_list(nested or [], registry, card_name)
        start = params.get("start_expr", "1")
        end = params.get("end_expr", "1")
        if body_txt:
            return f"repeat from {start} to {end}: {body_txt}"
        return f"repeat from {start} to {end}"

    if bid in ("builtin:act_apply_card_modifier", "act_apply_card_modifier"):
        tgt = _psct_card_ref(params.get("target", "tc"))
        code = str(params.get("code", "EFFECT_UPDATE_ATTACK"))
        val = params.get("value", "0")
        reset_txt = " until the end of this turn" if "PHASE_END" in str(params.get("reset", "")) else ""
        eff_txt = _psct_effect_code(code, val)
        if code in ("EFFECT_UPDATE_ATTACK", "EFFECT_UPDATE_DEFENSE"):
            return f"have {tgt} {eff_txt}{reset_txt}"
        if code in ("EFFECT_SET_ATTACK", "EFFECT_SET_ATTACK_FINAL"):
            return f"change the ATK of {tgt} to {val}{reset_txt}"
        if code in ("EFFECT_SET_DEFENSE", "EFFECT_SET_DEFENSE_FINAL"):
            return f"change the DEF of {tgt} to {val}{reset_txt}"
        if code in ("EFFECT_DISABLE", "EFFECT_DISABLE_EFFECT"):
            return f"negate the effects of {tgt}{reset_txt}"
        if code == "EFFECT_LEAVE_FIELD_REDIRECT":
            return f"banish {tgt} when it leaves the field" if str(val) == "LOCATION_REMOVED" else f"redirect {tgt} when it leaves the field"
        if code == "EFFECT_INDESTRUCTABLE_BATTLE":
            return f"prevent {tgt} from being destroyed by battle{reset_txt}"
        if code == "EFFECT_INDESTRUCTABLE_EFFECT":
            return f"prevent {tgt} from being destroyed by card effects{reset_txt}"
        if code == "EFFECT_CANNOT_BE_EFFECT_TARGET":
            return f"prevent {tgt} from being targeted by card effects{reset_txt}"
        return f"apply {eff_txt} to {tgt}{reset_txt}"

    if bid in ("builtin:act_apply_field_modifier", "act_apply_field_modifier"):
        code = str(params.get("code", "EFFECT_CANNOT_SPECIAL_SUMMON"))
        val = params.get("value", "1")
        tr_self = str(params.get("target_range_self", "1"))
        tr_opp = str(params.get("target_range_opp", "0"))
        if tr_self not in ("0", "") and tr_opp not in ("0", ""):
            affected = "neither player" if "CANNOT" in code else "both players"
        elif tr_opp not in ("0", "") and tr_self in ("0", ""):
            affected = "your opponent"
        else:
            affected = _psct_player(params.get("player", "tp"))
        reset_txt = " for the rest of this turn" if "PHASE_END" in str(params.get("reset", "")) else ""
        if code == "EFFECT_CANNOT_SPECIAL_SUMMON":
            return f"prevent {affected} from Special Summoning monsters{reset_txt}"
        if code == "EFFECT_CANNOT_SUMMON":
            return f"prevent {affected} from Normal Summoning/Setting monsters{reset_txt}"
        if code == "EFFECT_CANNOT_ACTIVATE":
            return f"prevent {affected} from activating effects{reset_txt}"
        if code in ("EFFECT_CANNOT_ATTACK", "EFFECT_CANNOT_ATTACK_ANNOUNCE"):
            return f"prevent {affected} from declaring attacks{reset_txt}"
        eff_txt = _psct_effect_code(code, val)
        if code.startswith(("EFFECT_SKIP_", "EFFECT_NO_", "EFFECT_AVOID_")):
            return f"make {affected} {eff_txt}{reset_txt}"
        return f"apply {eff_txt} to {affected}{reset_txt}"

    if bid in ("builtin:act_clone_effect_modifier", "act_clone_effect_modifier"):
        reg_mode = str(params.get("register_mode", "card"))
        raw_tgt = params.get("target", "tc")
        tgt = _psct_player(raw_tgt) if reg_mode == "duel" else _psct_card_ref(raw_tgt)
        code = str(params.get("code", "EFFECT_UPDATE_DEFENSE"))
        val = params.get("value", "0")
        eff_txt = _psct_effect_code(code, val)
        if code in ("EFFECT_UPDATE_ATTACK", "EFFECT_UPDATE_DEFENSE"):
            return f"have {tgt} {eff_txt}"
        if code in ("EFFECT_SET_DEFENSE", "EFFECT_SET_DEFENSE_FINAL"):
            return f"change the DEF of {tgt} to {val}"
        if code in ("EFFECT_SET_ATTACK", "EFFECT_SET_ATTACK_FINAL"):
            return f"change the ATK of {tgt} to {val}"
        return f"also apply {eff_txt} to {tgt}"

    if bid in ("builtin:act_select_cards", "act_select_cards"):
        mode = str(params.get("mode", "select"))
        if mode == "first_target":
            return "select that target"
        if mode == "target_cards":
            return "select those targets"
        if mode == "label_object":
            return "refer to the tracked card(s)"
        loc_desc = _describe_loc_pair(params.get("loc_self", "LOCATION_DECK"), params.get("loc_opp", "0"))
        if mode in ("matching_group", "field_group", "overlay_group"):
            return f"gather matching cards{loc_desc}"
        mn = params.get("min_count", 1)
        mx = params.get("max_count", 1)
        if str(mn) == str(mx):
            cnt_txt = str(mn)
        elif str(mn) == "1":
            cnt_txt = f"up to {mx}"
        else:
            cnt_txt = f"{mn} to {mx}"
        return f"choose {cnt_txt} {_plural_from_expr(mn, mx, 'card')}{loc_desc}"

    if bid in ("builtin:act_special_summon_card", "act_special_summon_card"):
        tgt = _psct_card_ref(params.get("target", "tc"))
        pos = _psct_position(params.get("position", "POS_FACEUP"))
        tplayer = str(params.get("target_player", "tp"))
        field_part = "" if tplayer == "tp" else f" to {_psct_player(tplayer, possessive=True)} field"
        ign = ", ignoring its Summoning conditions" if params.get("ignore_cond") else ""
        if pos in ("face-up", "face-down"):
            pos_part = f" {pos}"
        elif pos:
            pos_part = f" in {pos}"
        else:
            pos_part = ""
        return f"Special Summon {tgt}{field_part}{pos_part}{ign}"

    if bid in ("builtin:act_move_cards", "act_move_cards"):
        action = str(params.get("action", "to_grave"))
        tgt = _psct_card_ref(params.get("target", "g"))
        pos_seq = str(params.get("position_or_seq", "POS_FACEUP"))
        if action == "to_hand":
            return f"add {tgt} to the hand"
        if action == "to_deck":
            if "SEQ_DECKTOP" in pos_seq:
                return f"place {tgt} on top of the Deck"
            if "SEQ_DECKBOTTOM" in pos_seq:
                return f"place {tgt} on the bottom of the Deck"
            return f"shuffle {tgt} into the Deck"
        if action == "banish":
            fd = " face-down" if "FACEDOWN" in pos_seq else ""
            return f"banish {tgt}{fd}"
        if action == "destroy":
            return f"destroy {tgt}"
        if action == "release":
            return f"Tribute {tgt}"
        return f"send {tgt} to the GY"

    if bid in ("builtin:act_change_position", "act_change_position"):
        tgt = _psct_card_ref(params.get("target", "g"))
        pa = str(params.get("pos_atk", "POS_FACEUP_DEFENSE"))
        pd = str(params.get("pos_def", "POS_FACEUP_ATTACK"))
        if pa == "POS_FACEDOWN_DEFENSE" and pd == "POS_FACEDOWN_DEFENSE":
            return f"change {tgt} to face-down Defense Position"
        if pa == "POS_FACEUP_DEFENSE" and pd == "POS_FACEUP_DEFENSE":
            return f"change {tgt} to Defense Position"
        if pa == "POS_FACEUP_ATTACK" and pd == "POS_FACEUP_ATTACK":
            return f"change {tgt} to Attack Position"
        return f"change the battle position of {tgt}"

    if bid in ("builtin:act_equip_card", "act_equip_card"):
        eq = _psct_card_ref(params.get("equip_card", "e:GetHandler()"))
        tm = _psct_card_ref(params.get("target_monster", "tc"))
        return f"equip {eq} to {tm}"

    if bid in ("builtin:act_xyz_overlay", "act_xyz_overlay"):
        mode = str(params.get("mode", "attach"))
        tgt = _psct_card_ref(params.get("target", "e:GetHandler()"))
        if mode == "detach":
            mn = params.get("min_count", 1)
            return f"detach {mn} {_plural_from_expr(mn, mn, 'material')} from {tgt}"
        mat = _psct_card_ref(params.get("materials_or_player", "g"))
        return f"attach {mat} to {tgt} as material"

    if bid in ("builtin:act_place_or_set_card", "act_place_or_set_card"):
        mode = str(params.get("mode", "move_to_field"))
        tgt = _psct_card_ref(params.get("target", "tc"))
        if mode == "sset":
            return f"Set {tgt} to the field"
        if mode == "move_sequence":
            return f"move {tgt} to another zone"
        pos = _psct_position(params.get("position", "POS_FACEUP"))
        loc = _psct_location_noun(params.get("location", "LOCATION_SZONE"))
        return f"place {tgt} {pos} in the {loc}"

    if bid in ("builtin:act_control_op", "act_control_op"):
        mode = str(params.get("mode", "take"))
        tgt = _psct_card_ref(params.get("target", "tc"))
        if mode == "swap":
            tgt2 = _psct_card_ref(params.get("target2", "tc2"))
            return f"switch control of {tgt} and {tgt2}"
        reset_txt = " until the End Phase" if params.get("phase") == "PHASE_END" else ""
        return f"take control of {tgt}{reset_txt}"

    if bid in ("builtin:act_discard_or_mill", "act_discard_or_mill"):
        mode = str(params.get("mode", "discard_hand"))
        player = params.get("player", "tp")
        who = _psct_player(player)
        who_poss = _psct_player(player, possessive=True)
        mn = params.get("min_count", 1)
        mx = params.get("max_count", 1)
        if mode == "mill":
            return f"send the top {mn} {_plural_from_expr(mn, mn, 'card')} of {who_poss} Deck to the GY"
        cnt_txt = f"{mn}" if str(mn) == str(mx) else f"{mn} to {mx}"
        noun = _plural_from_expr(mn, mx, "card")
        return f"discard {cnt_txt} {noun}" if who == "you" else f"{who} discards {cnt_txt} {noun}"

    if bid in ("builtin:act_lp_op", "act_lp_op"):
        mode = str(params.get("mode", "damage"))
        player = params.get("player", "1-tp")
        amt = params.get("amount", 500)
        who = _psct_player(player)
        who_poss = _psct_player(player, possessive=True)
        if mode == "recover":
            return f"gain {amt} LP" if who == "you" else f"{who} gains {amt} LP"
        if mode == "set_lp":
            return f"{who_poss} LP becomes {amt}"
        if mode == "pay_lp":
            return f"pay {amt} LP" if who == "you" else f"{who} pays {amt} LP"
        target_str = "yourself" if who == "you" else who
        return f"inflict {amt} damage to {target_str}"

    if bid in ("builtin:act_counter_op", "act_counter_op"):
        mode = str(params.get("mode", "add"))
        cnt = params.get("count", 1)
        tgt = _psct_card_ref(params.get("target", "e:GetHandler()"))
        noun = _plural_from_expr(cnt, cnt, "Counter")
        if mode == "remove":
            return f"remove {cnt} {noun} from {tgt}"
        return f"place {cnt} {noun} on {tgt}"

    if bid in ("builtin:act_flag_effect", "act_flag_effect"):
        mode = str(params.get("mode", "register"))
        scope = str(params.get("scope", "card"))
        raw_tp = params.get("target_or_player", "e:GetHandler()")
        tgt = _psct_player(raw_tp) if scope == "duel" else _psct_card_ref(raw_tp)
        if mode == "reset":
            return f"clear the lingering marker on {tgt}"
        return f"mark {tgt} for this effect"

    if bid in ("builtin:act_deck_manip", "act_deck_manip"):
        mode = str(params.get("mode", "confirm_decktop"))
        player = params.get("player", "tp")
        who_poss = _psct_player(player, possessive=True)
        toc = params.get("target_or_count", "1")
        if mode == "sort_decktop":
            return f"look at the top {toc} {_plural_from_expr(toc, toc, 'card')} of {who_poss} Deck, and place them on top in any order"
        if mode == "shuffle_deck":
            return f"shuffle {who_poss} Deck"
        if mode == "shuffle_hand":
            return f"shuffle {who_poss} hand"
        if mode == "shuffle_extra":
            return f"shuffle {who_poss} Extra Deck"
        if mode == "confirm_cards":
            return f"reveal {_psct_card_ref(toc)}"
        return f"excavate the top {toc} {_plural_from_expr(toc, toc, 'card')} of {who_poss} Deck"

    if bid in ("builtin:act_random_chance", "act_random_chance"):
        mode = str(params.get("mode", "toss_coin"))
        who = _psct_player(params.get("player", "tp"))
        args_expr = str(params.get("args_expr", "1"))
        if mode == "toss_dice":
            return "roll a six-sided die" if args_expr == "1" else f"roll {args_expr} six-sided dice"
        if mode == "announce_number":
            return "declare a number" if who == "you" else f"{who} declares a number"
        if mode == "announce_race":
            return "declare 1 Monster Type" if who == "you" else f"{who} declares 1 Monster Type"
        if mode == "announce_attribute":
            return "declare 1 Attribute" if who == "you" else f"{who} declares 1 Attribute"
        if mode == "announce_card":
            return "declare 1 card name" if who == "you" else f"{who} declares 1 card name"
        if mode == "announce_level":
            return "declare a Level" if who == "you" else f"{who} declares a Level"
        return "toss a coin" if args_expr == "1" else f"toss {args_expr} coins"

    if bid in ("builtin:act_create_token", "act_create_token"):
        return f"create Token ({params.get('token_code', '990000001')})"

    if bid in ("builtin:act_negate_op", "act_negate_op"):
        mode = str(params.get("mode", "activation"))
        if mode == "attack":
            return "negate the attack"
        if mode == "effect":
            return "negate that effect"
        if mode == "related_chain":
            return "negate that card's effects"
        if mode == "summon":
            return "negate the Summon"
        return "negate the activation"

    if bid in ("builtin:act_break_effect", "act_break_effect"):
        return "then"

    if bid in ("builtin:act_ui_hint", "act_ui_hint"):
        who = _psct_player(params.get("player", "tp"))
        target_who = "yourself" if who == "you" else who
        if params.get("hint_type") == "client_hint":
            return f"prompt {target_who} ({params.get('message_expr', 'HINTMSG_TARGET')})"
        return f"prompt {target_who} to choose"

    if bid in ("builtin:act_set_effect_label", "act_set_effect_label"):
        mode = str(params.get("mode", "set_label"))
        val = params.get("value_expr", "0")
        if mode == "set_card_target":
            return f"continuously target {_psct_card_ref(val)}"
        if mode == "cancel_card_target":
            return f"stop targeting {_psct_card_ref(val)}"
        if mode == "set_label_object":
            return f"remember {_psct_card_ref(val)}"
        return f"record value ({val})"

    if bid in ("builtin:act_guard_return", "act_guard_return"):
        cond = str(params.get("condition_expr", "false"))
        if params.get("negated"):
            return f"stop unless {cond}"
        return f"stop if {cond}"

    if bid in ("builtin:act_bind_value", "act_bind_value"):
        return f"set {params.get('var_name', 'val')} to {params.get('value_expr', '0')}"

    if bid in ("builtin:act_group_op", "act_group_op"):
        op = str(params.get("op", "AddCard"))
        tgt = _psct_card_ref(params.get("target", "g"))
        arg = _psct_card_ref(params.get("arg_expr", "tc"))
        if op in ("GetFirst", "GetNext", "DeleteGroup", "KeepAlive", "Clear"):
            return f"{op} on {tgt}"
        if op == "AddCard":
            return f"add {arg} to {tgt}"
        if op == "RemoveCard":
            return f"remove {arg} from {tgt}"
        return f"{op}({arg}) on {tgt}"

    if bid in ("builtin:proc_revive_limit", "proc_revive_limit"):
        return "Must first be properly Summoned."

    if bid in ("builtin:proc_card_property", "proc_card_property"):
        method = str(params.get("method", "AddMustBeRitualSummoned"))
        args = str(params.get("args_expr", "")).strip()
        prop_map = {
            "AddMustBeRitualSummoned": "Must be Ritual Summoned.",
            "AddMustBeFusionSummoned": "Must be Fusion Summoned.",
            "AddMustBeSynchroSummoned": "Must be Synchro Summoned.",
            "AddMustBeXyzSummoned": "Must be Xyz Summoned.",
            "AddMustBeLinkSummoned": "Must be Link Summoned.",
            "EnableCounterPermit": "Can hold Counters.",
            "SetUniqueOnField": "You can only control 1 of this card.",
            "EnablePendulumAttribute": "Pendulum Summon enabled.",
            "AddSetcodesRule": "Always treated as part of its archetype.",
            "EnableUnsummonable": "Cannot be Normal Summoned/Set.",
        }
        if method in prop_map:
            return prop_map[method]
        return f"Card property: {method}({args})" if args else f"Card property: {method}"

    if bid in ("builtin:proc_helper_call", "proc_helper_call"):
        call = str(params.get("helper_call", "aux.AddEquipProcedure"))
        helper_map = {
            "aux.AddEquipProcedure": "Equip this card to a monster.",
            "aux.AddUnionProcedure": "Once per turn, you can either equip this card to a monster you control, OR unequip it and Special Summon it.",
            "aux.AddLavaGolemProcedure": "Must first be Special Summoned (from your hand) to your opponent's field by Tributing monsters they control.",
            "aux.AddKaijuProcedure": "You can Special Summon this card (from your hand) to your opponent's field in Attack Position, by Tributing 1 monster they control.",
            "Duel.AddCustomActivityCounter": "Tracks turn activity restrictions.",
        }
        return helper_map.get(call, f"Register procedure: {call}")

    if bid in ("builtin:act_draw_cards", "act_draw_cards"):
        cnt = int(params.get("count", 1))
        player = params.get("player", "tp")
        if player == "1-tp":
            return f"your opponent draws {cnt} {_plural(cnt, 'card')}"
        return f"draw {cnt} {_plural(cnt, 'card')}"

    if bid in ("builtin:act_gain_lp", "act_gain_lp"):
        amt = int(params.get("amount", 1000))
        player = params.get("player", "tp")
        return f"your opponent gains {amt} LP" if player == "1-tp" else f"gain {amt} LP"

    if bid in ("builtin:act_damage_opponent", "act_damage_opponent"):
        amt = int(params.get("amount", 500))
        player = params.get("player", "1-tp")
        target_str = "yourself" if player == "tp" else "your opponent"
        return f"inflict {amt} damage to {target_str}"

    if bid in ("builtin:act_search_deck_to_hand", "act_search_deck_to_hand"):
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
        else:
            fp = FilterPipelineSpec(
                location=str(params.get("location", "LOCATION_DECK")),
                controller="tp",
                card_type=str(params.get("card_type", "")),
                setcode=params.get("setcode", ""),
                exact_code=params.get("card_code", ""),
            )
        phrase = _render_filter_phrase(fp, count=cnt, location_prep="from")
        return f"add {phrase} to your hand"

    if bid in ("builtin:act_special_summon", "act_special_summon", "builtin:act_special_summon_negated", "act_special_summon_negated"):
        cnt = int(params.get("count", 1))
        neg_suffix = ", but negate its effects" if "negated" in bid else ""
        if params.get("target_ref"):
            return f"Special Summon {params['target_ref']}{neg_suffix}"
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
        else:
            fp = FilterPipelineSpec(
                location=str(params.get("location", "LOCATION_HAND|LOCATION_GRAVE")),
                controller="tp",
                card_type="TYPE_MONSTER",
            )
        phrase = _render_filter_phrase(fp, count=cnt, location_prep="from")
        return f"Special Summon {phrase}{neg_suffix}"

    if bid in ("builtin:act_destroy_targets", "act_destroy_targets"):
        if params.get("target_ref"):
            return f"destroy {params['target_ref']}"
        all_m = bool(params.get("all"))
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"destroy {_render_filter_phrase(fp, count=cnt, all_matching=all_m, location_prep='on')}"
        ls = str(params.get("location_self", "0"))
        lo = str(params.get("location_opp", "LOCATION_ONFIELD"))
        ctrl = "both" if (ls != "0" and lo != "0") else ("1-tp" if lo != "0" else "tp")
        loc = ls if ls != "0" else lo
        fp = FilterPipelineSpec(location=loc, controller=ctrl)
        return f"destroy {_render_filter_phrase(fp, count=cnt, all_matching=all_m, location_prep='on')}"

    if bid in ("builtin:act_banish_targets", "act_banish_targets"):
        if params.get("target_ref"):
            pos = params.get("position", "POS_FACEUP")
            suf = " face-down" if pos == "POS_FACEDOWN" else ""
            return f"banish {params['target_ref']}{suf}"
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"banish {_render_filter_phrase(fp, count=cnt, location_prep='from')}"
        return f"banish {cnt} {_plural(cnt, 'card')}"

    if bid in ("builtin:act_return_to_hand", "act_return_to_hand"):
        if params.get("target_ref"):
            return f"return {params['target_ref']} to the hand"
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"return {_render_filter_phrase(fp, count=cnt, location_prep='on')} to the hand"
        return f"return {cnt} {_plural(cnt, 'card')} to the hand"

    if bid in ("builtin:act_send_to_gy", "act_send_to_gy"):
        cnt = int(params.get("count", 1))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            return f"send {_render_filter_phrase(fp, count=cnt, location_prep='from')} to the GY"
        return f"send {cnt} {_plural(cnt, 'card')} to the GY"

    if bid in ("builtin:act_shuffle_into_deck", "act_shuffle_into_deck"):
        tgt = params.get("target_ref") or "them"
        return f"shuffle {tgt} into the Deck"

    if bid in ("builtin:act_negate_activation_and_destroy", "act_negate_activation_and_destroy"):
        inc_sum = bool(params.get("include_summon"))
        dest = params.get("destroy", True)
        verb = "negate the Summon or activation" if inc_sum else "negate the activation"
        return f"{verb}, and if you do, destroy that card" if dest else verb

    if bid in ("builtin:act_negate_summon", "act_negate_summon"):
        dest = params.get("destroy", True)
        return "negate the Summon, and if you do, destroy that monster(s)" if dest else "negate the Summon"

    if bid in ("builtin:act_negate_effect", "act_negate_effect"):
        return "negate its effects"

    if bid in ("builtin:act_negate_chain_effect", "act_negate_chain_effect"):
        return "negate that effect"

    if bid in ("builtin:act_negate_target_monster_effects", "act_negate_target_monster_effects"):
        base = "negate that target's effects until the end of this turn"
        if params.get("negate_column_st"):
            return f"{base}, then if this card was Set before activation and is on the field at resolution, negate other Spell/Trap effects in this column until the end of this turn"
        return base

    if bid in ("builtin:act_draw_on_opponent_spsummon", "act_draw_on_opponent_spsummon"):
        cnt = int(params.get("count", 1))
        return f"each time your opponent Special Summons a monster(s) this turn, immediately draw {cnt} {_plural(cnt, 'card')}"

    if bid in ("builtin:act_spsummon_tethered", "act_spsummon_tethered"):
        pos = str(params.get("position", "POS_FACEUP_ATTACK"))
        pos_txt = "Defense Position" if "DEFENSE" in pos else "Attack Position"
        return f"Special Summon that target in {pos_txt}"

    if bid in ("builtin:act_spsummon_from_hand_or_deck_negated", "act_spsummon_from_hand_or_deck_negated"):
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            if not fp.location:
                fp.location = str(params.get("location", "LOCATION_HAND|LOCATION_DECK"))
            phrase = _render_filter_phrase(fp, count=1, location_prep="from")
        else:
            phrase = "1 matching monster from your hand or Deck"
        suf = ", also it cannot be used as Synchro Material" if params.get("cannot_be_synchro_material", True) else ""
        return f"Special Summon {phrase}, but negate its effects{suf}"

    if bid in ("builtin:act_return_self_to_deck_top", "act_return_self_to_deck_top"):
        return "place this card on top of your Deck"

    if bid in ("builtin:act_register_end_phase_revive_self", "act_register_end_phase_revive_self"):
        return "during the End Phase, if this card is in the GY because it was Tributed this turn: Special Summon it"

    if bid in ("builtin:cont_trap_act_in_hand", "cont_trap_act_in_hand"):
        ce = str(params.get("condition_expr", ""))
        if "LOCATION_ONFIELD,0)==0" in ce.replace(" ", ""):
            return "If you control no cards, you can activate this card from your hand."
        return "You can activate this card from your hand."

    if bid in ("builtin:cont_atk_per_linked_monster", "cont_atk_per_linked_monster"):
        per_m = int(params.get("per_monster", 500))
        return f"Gains {per_m} ATK for each monster this card points to."

    if bid in ("builtin:proc_link_official", "proc_link_official"):
        min_c = int(params.get("min_count", 2))
        flt = str(params.get("filter_expr", ""))
        noun = "Effect Monsters" if "TYPE_EFFECT" in flt else "monsters"
        return f"{min_c}+ {noun}"

    if bid in ("builtin:proc_fusion_mix", "proc_fusion_mix"):
        cnt = int(params.get("count", 3) or 0)
        mats = str(params.get("materials_expr", "CARD_BLUEEYES_W_DRAGON"))
        if mats == "CARD_BLUEEYES_W_DRAGON":
            mats = '"Blue-Eyes White Dragon"'
        if cnt > 0:
            return f"{cnt}x {mats} Fusion Materials"
        return f"Fusion Materials: {mats}"

    if bid in ("builtin:mod_atk_gain_per_count", "mod_atk_gain_per_count"):
        per_unit = int(params.get("per_unit", 300))
        if params.get("scope") == "EFFECT_TYPE_EQUIP":
            return f"The equipped monster gains {per_unit} ATK."
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            phrase = _render_filter_phrase(fp, count=1, location_prep="on")
            phrase = re.sub(r"^1\s+", "", phrase)
            return f"Gains {per_unit} ATK for each {phrase}."
        return f"Gains {per_unit} ATK for each matching card."

    if bid in ("builtin:act_negate_attack", "act_negate_attack"):
        return "negate the attack"

    if bid in ("builtin:act_apply_atk_boost", "act_apply_atk_boost"):
        return f"this card gains {params.get('amount', 500)} ATK"

    if bid in ("builtin:act_add_counter", "act_add_counter"):
        cnt = int(params.get("count", 1))
        tgt = "this card" if params.get("target", "e:GetHandler()") == "e:GetHandler()" else "that target"
        return f"place {cnt} {_plural(cnt, 'Counter')} on {tgt}"

    if bid in ("builtin:act_discard_opponent", "act_discard_opponent"):
        cnt = int(params.get("count", 1))
        return f"your opponent discards {cnt} {_plural(cnt, 'card')}"

    if bid in ("builtin:act_mill_cards", "act_mill_cards"):
        cnt = int(params.get("count", 3))
        who = "your opponent's" if params.get("player") == "1-tp" else "your"
        return f"send the top {cnt} {_plural(cnt, 'card')} of {who} Deck to the GY"

    if bid in ("builtin:act_excavate_top_n", "act_excavate_top_n"):
        cnt = int(params.get("count", 3))
        who = "your opponent's" if params.get("player") == "1-tp" else "your"
        return f"excavate the top {cnt} {_plural(cnt, 'card')} of {who} Deck"

    if bid in ("builtin:act_summon_token", "act_summon_token"):
        cnt = int(params.get("count", 1))
        return f"Special Summon {cnt} {_plural(cnt, 'Token')}"

    if bid in ("builtin:mod_atk_gain_per_count_legacy_unused",):
        per_unit = int(params.get("per_unit", 300))
        if isinstance(params.get("filter_pipeline"), dict):
            fp = FilterPipelineSpec.from_dict(params["filter_pipeline"])
            phrase = _render_filter_phrase(fp, count=1, location_prep="on")
            phrase = re.sub(r"^1\s+", "", phrase)
            return f"Gains {per_unit} ATK for each {phrase}."
        return f"Gains {per_unit} ATK for each matching card."

    if bid in ("builtin:mod_unaffected_by_effects", "mod_unaffected_by_effects", "builtin:proc_must_spsummon", "proc_must_spsummon"):
        if isinstance(params.get("psct_phrase"), str) and params["psct_phrase"].strip():
            return params["psct_phrase"].strip()

    if bid in ("builtin:raw_lua", "raw_lua"):
        return "[Custom Lua effect]"

    # Custom blocks (e.g., ROES undying, seal, transcendent, mantle)
    blk = registry.get(bid)
    if blk is not None:
        if blk.short_id == "undying":
            delay = int(params.get("delay_turns", blk.defaults.get("delay_turns", 2)))
            unneg = params.get("unnegatable", blk.defaults.get("unnegatable", True))
            if delay == 2:
                base = "Undying (Standby Phase of the turn after next)."
            else:
                base = f"Undying ({delay} turns later)."
            return f"{base} This effect and its activation cannot be negated." if unneg else base
        if blk.short_id == "seal":
            if params.get("filter_desc"):
                cnt = params.get("count")
                if cnt is not None:
                    return f"seal {cnt} {params['filter_desc']}"
                return f"seal {params['filter_desc']}"
            if params.get("target_desc"):
                return f"seal {params['target_desc']}"
            tgt = str(params.get("target", "that target"))
            if tgt in ("Duel.GetTargetCards(e)", "g", "tg"):
                tgt = "them"
            return f"seal {tgt}"
        if blk.psct_template:
            merged = {**blk.defaults, **params, "card_name": card_name or "this card"}
            try:
                return blk.psct_template.format(**merged).strip()
            except KeyError:
                return blk.psct_template.strip()

    return bid


def _capitalize_clause(text: str) -> str:
    if not text:
        return text
    return text[0].upper() + text[1:]


def _lower_first_if_safe(text: str) -> str:
    if not text:
        return text
    for keep_cap in ("Tribute", "Special Summon", "Normal Summon", "Flip Summon", "Ritual Summon", "Fusion Summon", "Synchro Summon", "Xyz Summon", "Link Summon", "Set ", "FLIP", "Undying", "Transcendent", "LP"):
        if text.startswith(keep_cap):
            return text
    return text[0].lower() + text[1:]


def _render_effect_psct(
    eff: EffectGraph,
    registry: BlockRegistry,
    card_name: str,
) -> tuple[str, int]:
    """Render a single EffectGraph into PSCT text and return (text, blocks_rendered)."""
    blocks_rendered = 0
    is_custom_or_cont = eff.category in ("custom", "continuous")

    # Custom / Continuous / Summon procedure effects
    if is_custom_or_cont and not eff.costs and not eff.targets:
        if not eff.operations and not eff.conditions:
            if eff.effect_text_psct.strip():
                return eff.effect_text_psct.strip(), 1
            return "", 0
        rendered_parts: list[str] = []
        for idx, op in enumerate(eff.operations):
            txt = _render_operation_step(op, registry, card_name).strip()
            if not txt:
                continue
            blocks_rendered += 1
            if idx == 0 and eff.conditions:
                cond_txt = ", ".join(_render_condition_step(c, registry) for c in eff.conditions)
                blocks_rendered += len(eff.conditions)
                txt = f"{_capitalize_clause(cond_txt)}: {txt}"
            if not txt.endswith("."):
                txt += "."
            rendered_parts.append(txt)
        return " ".join(rendered_parts), blocks_rendered

    # Activated / Trigger / Ignition / Quick / Spell / Trap
    prefix_parts: list[str] = []
    if eff.opt == "soft":
        prefix_parts.append("Once per turn")

    trig_phrase = ""
    if eff.category in ("trigger_o", "trigger_f"):
        ev = eff.event_code or "EVENT_SUMMON_SUCCESS"
        if ev == "EVENT_SUMMON_SUCCESS":
            trig_phrase = "If this card is Normal or Special Summoned"
        elif ev == "EVENT_SPSUMMON_SUCCESS":
            trig_phrase = "If this card is Special Summoned"
        elif ev == "EVENT_FLIP_SUMMON_SUCCESS":
            trig_phrase = "If this card is Flip Summoned"
        elif ev == "EVENT_FLIP":
            trig_phrase = "FLIP"
        elif ev == "EVENT_DESTROYED":
            trig_phrase = "If this card is destroyed by battle or card effect"
        elif ev == "EVENT_TO_GRAVE":
            trig_phrase = "If this card is sent to the GY"
        elif ev == "EVENT_REMOVE":
            trig_phrase = "If this card is banished"
        elif ev == "EVENT_LEAVE_FIELD":
            trig_phrase = "If this face-up card leaves the field"
        elif ev == "EVENT_ATTACK_ANNOUNCE":
            trig_phrase = "When an attack is declared"
        elif ev == "EVENT_BATTLE_DAMAGE":
            trig_phrase = "When this card inflicts battle damage to your opponent"
        elif ev == "EVENT_DRAW":
            trig_phrase = "If a card(s) is drawn"
        elif ev.startswith("EVENT_PHASE+"):
            ph = ev.split("+", 1)[1]
            ph_name = {
                "PHASE_STANDBY": "Standby Phase",
                "PHASE_BATTLE": "Battle Phase",
                "PHASE_END": "End Phase",
            }.get(ph, "End Phase")
            trig_phrase = f"during the {ph_name}"
        if trig_phrase:
            prefix_parts.append(trig_phrase)

    for cstep in eff.conditions:
        ctxt = _render_condition_step(cstep, registry)
        if ctxt:
            prefix_parts.append(ctxt)
            blocks_rendered += 1

    prefix_str = ""
    if prefix_parts:
        joined = ", ".join(prefix_parts)
        prefix_str = _capitalize_clause(joined)
        if eff.category == "quick":
            prefix_str += " (Quick Effect)"
        prefix_str += ": "
    elif eff.category == "quick":
        prefix_str = "(Quick Effect): "

    # Middle lane: costs + targeting steps
    cost_target_parts: list[str] = []
    for cstep in eff.costs:
        ct = _render_cost_step(cstep, registry)
        if ct:
            cost_target_parts.append(ct)
            blocks_rendered += 1
    for tstep in eff.targets:
        tt = _render_target_step(tstep, registry)
        if tt:
            cost_target_parts.append(tt)
            blocks_rendered += 1

    # Operations lane
    op_parts: list[tuple[str, str]] = []
    trailing_sentences: list[str] = []
    pending_conj: str | None = None
    for op in eff.operations:
        obid = op.get("block_id")
        if obid in ("builtin:chain_limit_neither_respond", "chain_limit_neither_respond"):
            trailing_sentences.append(
                "Neither player can activate cards or effects in response to this effect's activation."
            )
            blocks_rendered += 1
            continue
        if obid in ("builtin:act_break_effect", "act_break_effect") and len(eff.operations) > 1:
            pending_conj = "then"
            blocks_rendered += 1
            continue
        ot = _render_operation_step(op, registry, card_name)
        if ot:
            conj = pending_conj if pending_conj is not None else op.get("conjunction", "")
            pending_conj = None
            op_parts.append((conj, ot))
            blocks_rendered += 1

    op_str = ""
    for idx, (_conj, ot) in enumerate(op_parts):
        if idx == 0:
            op_str = ot
        else:
            sep = _CONJUNCTION_TO_PSCT.get(_conj, ", and ")
            op_str += f"{sep}{ot}"

    # Determine optionality ("You can ")
    is_optional = eff.category in ("ignition", "pendulum_ignition", "quick", "trigger_o") and (
        not eff.category.startswith("activate_")
    )
    if eff.effect_text_psct:
        if re.search(r"(?:^|:\s*)You\s+can\b", eff.effect_text_psct, re.IGNORECASE):
            is_optional = True
        elif eff.category in ("trigger_o", "ignition", "quick") and not re.search(
            r"\bYou\s+can\b", eff.effect_text_psct, re.IGNORECASE
        ):
            is_optional = False

    if cost_target_parts:
        mid_str = ", then ".join(cost_target_parts)
        if is_optional:
            mid_str = f"You can {_lower_first_if_safe(mid_str)}"
        else:
            mid_str = _capitalize_clause(mid_str)
        body = f"{prefix_str}{mid_str}; {_lower_first_if_safe(op_str)}" if op_str else f"{prefix_str}{mid_str}"
    else:
        if is_optional and op_str:
            op_clause = f"You can {_lower_first_if_safe(op_str)}"
        else:
            op_clause = _capitalize_clause(op_str)
        body = f"{prefix_str}{op_clause}"

    body = body.strip()
    if body and not body.endswith("."):
        body += "."

    out_sentences = [body] if body else []
    out_sentences.extend(trailing_sentences)

    if eff.opt == "hard":
        cname = card_name or "this card"
        if "EFFECT_COUNT_CODE_DUEL" in eff.property_flags:
            out_sentences.append(f'You can only use this effect of "{cname}" once per Duel.')
        else:
            out_sentences.append(f'You can only use this effect of "{cname}" once per turn.')

    if not out_sentences and eff.effect_text_psct.strip():
        return eff.effect_text_psct.strip(), 1

    return " ".join(out_sentences), max(blocks_rendered, 1 if out_sentences else 0)


def blocks_to_psct(
    program: dict[str, Any] | VisualCardProgram,
    block_registry: BlockRegistry | None = None,
) -> dict[str, Any]:
    """Render authentic Yu-Gi-Oh! PSCT text deterministically from a VisualCardProgram."""
    prog = (
        program_from_dict(program)
        if isinstance(program, dict)
        else program_from_dict(program.to_dict())
    )
    registry = block_registry or BlockRegistry()
    warnings: list[str] = []
    blocks_rendered = 0

    pend_lines: list[str] = []
    mon_lines: list[str] = []

    for eff in prog.effects:
        txt, count = _render_effect_psct(eff, registry, prog.name)
        blocks_rendered += count
        if not txt:
            continue
        if eff.category == "pendulum_ignition" or eff.range == "LOCATION_PZONE":
            pend_lines.append(txt)
        else:
            mon_lines.append(txt)

    pendulum_psct = "\n".join(pend_lines)
    monster_psct = "\n".join(mon_lines)

    if pendulum_psct and monster_psct:
        psct_text = (
            f"[ Pendulum Effect ]\n{pendulum_psct}\n"
            f"----------------------------------------\n"
            f"[ Monster Effect ]\n{monster_psct}"
        )
    elif pendulum_psct:
        psct_text = f"[ Pendulum Effect ]\n{pendulum_psct}"
    else:
        psct_text = monster_psct

    if not psct_text and prog.effect_text_psct.strip():
        psct_text = prog.effect_text_psct.strip()
        warnings.append("Rendered from fallback effect_text_psct because program had no effect steps.")

    return {
        "ok": True,
        "psct_text": psct_text,
        "pendulum_psct": pendulum_psct,
        "monster_psct": monster_psct,
        "warnings": warnings,
        "blocks_rendered": blocks_rendered,
    }


program_to_psct = blocks_to_psct


# ---------------------------------------------------------------------------
# Public API 3: 3-Way Synchronizer
# ---------------------------------------------------------------------------


def sync_three_way(
    source_mode: str,
    payload: str | dict[str, Any] | VisualCardProgram,
    *,
    passcode: int = 0,
    name: str = "",
    card_type_hint: str = "Monster",
    block_registry: BlockRegistry | None = None,
) -> dict[str, Any]:
    """Synchronize PSCT <-> VisualCardProgram <-> YGOPro Lua from any edited source."""
    mode = (source_mode or "").strip().lower()
    registry = block_registry or BlockRegistry()

    if mode == "psct":
        if not isinstance(payload, str):
            raise TypeError("payload must be a PSCT string when source_mode == 'psct'")
        parsed = psct_to_blocks(
            payload,
            passcode=passcode,
            name=name,
            card_type_hint=card_type_hint,
            block_registry=registry,
        )
        prog_dict = parsed["program"]
        lua_code, _derived = compile_program_to_lua(prog_dict, block_registry=registry)
        psct_res = blocks_to_psct(prog_dict, block_registry=registry)
        return {
            "ok": True,
            "source_mode": "psct",
            "psct": psct_res["psct_text"],
            "pendulum_psct": psct_res["pendulum_psct"],
            "monster_psct": psct_res["monster_psct"],
            "program": prog_dict,
            "lua": lua_code,
            "fallback_highlights": parsed["highlights"],
            "fallback_count": parsed["fallback_count"],
            "coverage_ratio": parsed["coverage_ratio"],
            "warnings": list(parsed["warnings"]) + list(psct_res["warnings"]),
        }

    if mode == "visual":
        prog_dict = program_to_dict(payload)  # type: ignore[arg-type]
        psct_res = blocks_to_psct(prog_dict, block_registry=registry)
        lua_code, _derived = compile_program_to_lua(prog_dict, block_registry=registry)
        highlights = list(prog_dict.get("psct_fallback_highlights", []))
        return {
            "ok": True,
            "source_mode": "visual",
            "psct": psct_res["psct_text"],
            "pendulum_psct": psct_res["pendulum_psct"],
            "monster_psct": psct_res["monster_psct"],
            "program": prog_dict,
            "lua": lua_code,
            "fallback_highlights": highlights,
            "fallback_count": len(highlights),
            "warnings": list(psct_res["warnings"]),
        }

    if mode == "lua":
        if not isinstance(payload, str):
            raise TypeError("payload must be a Lua source string when source_mode == 'lua'")
        prog_dict = parse_lua_to_program(
            payload,
            passcode=passcode,
            name=name,
            block_registry=registry,
        )
        psct_res = blocks_to_psct(prog_dict, block_registry=registry)
        highlights = list(prog_dict.get("psct_fallback_highlights", []))
        return {
            "ok": True,
            "source_mode": "lua",
            "psct": psct_res["psct_text"],
            "pendulum_psct": psct_res["pendulum_psct"],
            "monster_psct": psct_res["monster_psct"],
            "program": prog_dict,
            "lua": payload,
            "fallback_highlights": highlights,
            "fallback_count": len(highlights),
            "warnings": list(psct_res["warnings"]),
        }

    raise ValueError(
        f"Unsupported source_mode {source_mode!r}; expected 'psct', 'visual', or 'lua'."
    )
