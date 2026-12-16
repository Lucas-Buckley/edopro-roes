"""Headless ygopro-core / DuelRunner verifier for compiled Studio cards."""

from __future__ import annotations

import platform
import sqlite3
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from studio.compiler.lua_parser import validate_lua_syntax
from studio.core.http_client import is_web_runtime
from studio.core.paths import REPO_ROOT, ROES_ROOT

TYPE_MONSTER = 0x1
TYPE_SPELL = 0x2
TYPE_TRAP = 0x4
TYPE_EFFECT = 0x20
TYPE_FUSION = 0x40
TYPE_SYNCHRO = 0x2000
TYPE_XYZ = 0x800000
TYPE_LINK = 0x4000000
TYPE_EXTRA = TYPE_FUSION | TYPE_SYNCHRO | TYPE_XYZ | TYPE_LINK

_CDB_SCHEMA_SQL = """
CREATE TABLE "datas" (
    "id"        INTEGER,
    "ot"        INTEGER,
    "alias"     INTEGER,
    "setcode"   INTEGER,
    "type"      INTEGER,
    "atk"       INTEGER,
    "def"       INTEGER,
    "level"     INTEGER,
    "race"      INTEGER,
    "attribute" INTEGER,
    "category"  INTEGER,
    PRIMARY KEY("id")
);
CREATE TABLE "texts" (
    "id"    INTEGER,
    "name"  TEXT,
    "desc"  TEXT,
    "str1"  TEXT,
    "str2"  TEXT,
    "str3"  TEXT,
    "str4"  TEXT,
    "str5"  TEXT,
    "str6"  TEXT,
    "str7"  TEXT,
    "str8"  TEXT,
    "str9"  TEXT,
    "str10" TEXT,
    "str11" TEXT,
    "str12" TEXT,
    "str13" TEXT,
    "str14" TEXT,
    "str15" TEXT,
    "str16" TEXT,
    PRIMARY KEY("id")
);
"""


def _parse_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return default
        return int(s, 16) if s.lower().startswith(("0x", "-0x")) else int(s, 10)
    return default


def _encode_level(card_data: dict[str, Any]) -> int:
    lvl = _parse_int(card_data.get("level"), 4) & 0xFF
    lscale = card_data.get("lscale")
    rscale = card_data.get("rscale")
    if lscale is not None and rscale is not None:
        lvl |= ((_parse_int(rscale, 0) & 0xFF) << 16) | ((_parse_int(lscale, 0) & 0xFF) << 24)
    return lvl


_WASM_HOOK_LOCK = threading.RLock()
_WASM_VERIFIER_HOOK: Callable[[dict[str, Any]], dict[str, Any]] | None = None


def set_wasm_verifier_hook(
    hook: Callable[[dict[str, Any]], dict[str, Any]] | None,
) -> None:
    """Register or clear the pluggable WASM ocgcore verifier callback."""
    global _WASM_VERIFIER_HOOK
    with _WASM_HOOK_LOCK:
        _WASM_VERIFIER_HOOK = hook


def get_wasm_verifier_hook() -> Callable[[dict[str, Any]], dict[str, Any]] | None:
    """Return the currently registered WASM ocgcore verifier callback, if any."""
    with _WASM_HOOK_LOCK:
        return _WASM_VERIFIER_HOOK


def _normalize_wasm_hook_result(
    raw: Any,
    *,
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        errors.append(
            f"WASM verifier hook returned invalid response type: {type(raw).__name__}"
        )
        return {
            "ok": False,
            "syntax_ok": True,
            "engine_tested": True,
            "ocgcore_checked": True,
            "backend": "ocgcore-wasm",
            "errors": errors,
            "warnings": warnings,
            "logs": [],
            "trace_events": 0,
        }

    hook_errors = [str(item) for item in (raw.get("errors") or []) if str(item).strip()]
    single_err = raw.get("error")
    if isinstance(single_err, str) and single_err.strip():
        if single_err.strip() not in hook_errors:
            hook_errors.append(single_err.strip())

    hook_warnings = [str(item) for item in (raw.get("warnings") or []) if str(item).strip()]
    raw_logs = raw.get("logs")
    hook_logs = list(raw_logs) if isinstance(raw_logs, list) else []

    raw_ok = raw.get("ok")
    syntax_ok = bool(raw.get("syntax_ok", True))

    if raw_ok is False and not hook_errors:
        log_errs: list[str] = []
        for entry in hook_logs:
            if isinstance(entry, dict):
                txt = str(entry.get("text") or entry.get("message") or "").strip()
                if txt:
                    log_errs.append(txt)
            elif isinstance(entry, str) and entry.strip():
                log_errs.append(entry.strip())
        if log_errs:
            hook_errors.extend(log_errs)
        else:
            hook_errors.append("WASM ocgcore verification failed")

    errors.extend(hook_errors)
    warnings.extend(hook_warnings)

    ok = (True if raw_ok is None else bool(raw_ok)) and syntax_ok and len(errors) == 0
    trace_events = int(raw.get("trace_events") or len(hook_logs) or 0)

    return {
        "ok": ok,
        "syntax_ok": syntax_ok,
        "engine_tested": True,
        "ocgcore_checked": True,
        "backend": "ocgcore-wasm",
        "errors": errors,
        "warnings": warnings,
        "logs": hook_logs,
        "trace_events": trace_events,
    }


def _has_ocg_bridge() -> bool:
    ext = ".dylib" if platform.system() == "Darwin" else ".so"
    for cand in (
        ROES_ROOT / "build" / "ocgcore" / f"libocg_bridge{ext}",
        ROES_ROOT / "build" / "ocgcore" / "Release" / f"libocg_bridge{ext}",
    ):
        if cand.is_file():
            return True
    return False


def _insert_card_row(conn: sqlite3.Connection, card: dict[str, Any], code: int) -> None:
    ot = _parse_int(card.get("ot"), 3)
    alias = _parse_int(card.get("alias"), 0)
    setcode = _parse_int(card.get("setcode"), 0)
    ctype = _parse_int(card.get("type"), TYPE_MONSTER | TYPE_EFFECT)
    atk = _parse_int(card.get("atk"), 1500)
    defn = _parse_int(card.get("def"), 1200)
    level = _encode_level(card)
    race = _parse_int(card.get("race"), 1)
    attr = _parse_int(card.get("attribute"), 1)
    cat = _parse_int(card.get("category"), 0)

    conn.execute(
        "INSERT OR REPLACE INTO datas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (code, ot, alias, setcode, ctype, atk, defn, level, race, attr, cat),
    )

    name = str(card.get("name") or f"Custom Card {code}")
    desc = str(card.get("desc") or card.get("effect_text") or "")
    raw_strings = card.get("strings") or []
    strs = [str(raw_strings[i]) if i < len(raw_strings) else "" for i in range(16)]
    conn.execute(
        "INSERT OR REPLACE INTO texts VALUES (?, ?, ?, " + ", ".join("?" for _ in range(16)) + ")",
        (code, name, desc, *strs),
    )


def verify_card_in_engine(
    card_data: dict[str, Any],
    lua_source: str,
    vendor_dir: Path | None = None,
    extra_scripts: dict[str, str] | None = None,
    extra_strings: str = "",
    dependency_cards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a card's CDB metadata and Lua script in a real headless DuelRunner or WASM hook."""
    errors: list[str] = []
    warnings: list[str] = []
    trace_events = 0

    passcode = _parse_int(card_data.get("passcode") or card_data.get("id"), 990999001)
    if passcode <= 0:
        errors.append(f"Invalid passcode: {passcode}")
        return {
            "ok": False,
            "syntax_ok": False,
            "engine_tested": False,
            "ocgcore_checked": False,
            "backend": "syntax",
            "errors": errors,
            "warnings": warnings,
            "logs": [],
            "trace_events": 0,
        }

    for err in validate_lua_syntax(lua_source):
        errors.append(f"c{passcode}.lua: {err}")

    if extra_scripts:
        for sname, ssrc in extra_scripts.items():
            for err in validate_lua_syntax(ssrc):
                errors.append(f"{sname}: {err}")

    if errors:
        return {
            "ok": False,
            "syntax_ok": False,
            "engine_tested": False,
            "ocgcore_checked": False,
            "backend": "syntax",
            "errors": errors,
            "warnings": warnings,
            "logs": [],
            "trace_events": 0,
        }

    wasm_hook = get_wasm_verifier_hook()
    native_available = _has_ocg_bridge()
    if wasm_hook is not None and (is_web_runtime() or not native_available):
        payload: dict[str, Any] = {
            "card": dict(card_data),
            "lua_code": lua_source,
            "extra_scripts": dict(extra_scripts or {}),
            "code": passcode,
            "dependency_cards": list(dependency_cards or []),
        }
        try:
            raw_res = wasm_hook(payload)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            return {
                "ok": False,
                "syntax_ok": True,
                "engine_tested": True,
                "ocgcore_checked": True,
                "backend": "ocgcore-wasm",
                "errors": errors,
                "warnings": warnings,
                "logs": [],
                "trace_events": 0,
            }
        return _normalize_wasm_hook_result(raw_res, errors=errors, warnings=warnings)

    if not native_available:
        warnings.append("libocg_bridge not built; skipping live ocgcore verification")
        return {
            "ok": True,
            "syntax_ok": True,
            "engine_tested": False,
            "ocgcore_checked": False,
            "backend": "syntax",
            "errors": errors,
            "warnings": warnings,
            "logs": [],
            "trace_events": 0,
        }

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from roes.driver.duel_runner import (
        DuelConfig,
        DuelRunner,
        LOCATION_MZONE,
        LOCATION_SZONE,
        POS_FACEDOWN_DEFENSE,
        POS_FACEUP_ATTACK,
        Placement,
    )

    vdir = Path(vendor_dir) if vendor_dir is not None else (ROES_ROOT / "vendor")

    with tempfile.TemporaryDirectory(prefix="studio_verify_") as tmp:
        tmp_path = Path(tmp)
        tmp_cdb = tmp_path / "verify.cdb"
        tmp_scripts = tmp_path / "scripts"
        tmp_scripts.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(tmp_cdb)
        try:
            conn.executescript(_CDB_SCHEMA_SQL)
            _insert_card_row(conn, card_data, passcode)
            # Insert deterministic filler cards so Deck searches/draws work without external CDBs
            _insert_card_row(
                conn,
                {
                    "name": "Studio Dummy Warrior",
                    "type": TYPE_MONSTER | TYPE_EFFECT,
                    "atk": 1500,
                    "def": 1200,
                    "level": 4,
                    "race": 1,
                    "attribute": 1,
                },
                990999901,
            )
            _insert_card_row(
                conn,
                {
                    "name": "Studio Dummy Spellcaster",
                    "type": TYPE_MONSTER | TYPE_EFFECT,
                    "atk": 1800,
                    "def": 1000,
                    "level": 4,
                    "race": 2,
                    "attribute": 32,
                },
                990999902,
            )
            _insert_card_row(
                conn,
                {
                    "name": "Studio Dummy Spell",
                    "type": TYPE_SPELL,
                    "level": 0,
                    "atk": 0,
                    "def": 0,
                    "race": 0,
                    "attribute": 0,
                },
                990999903,
            )
            conn.commit()
        finally:
            conn.close()

        (tmp_scripts / f"c{passcode}.lua").write_text(lua_source, encoding="utf-8")
        inline_scripts: dict[str, str] = {f"c{passcode}.lua": lua_source}
        if extra_scripts:
            for sname, ssrc in extra_scripts.items():
                (tmp_scripts / sname).write_text(ssrc, encoding="utf-8")
                inline_scripts[sname] = ssrc

        if extra_strings:
            (tmp_path / "strings.conf").write_text(extra_strings, encoding="utf-8")

        cdb_paths = [tmp_cdb]
        roes_cdb = ROES_ROOT / "build" / "roes.cdb"
        if roes_cdb.is_file():
            cdb_paths.append(roes_cdb)
        babel_cdb = vdir / "BabelCDB" / "cards.cdb"
        if babel_cdb.is_file():
            cdb_paths.append(babel_cdb)

        script_dirs = [tmp_scripts]
        if (ROES_ROOT / "scripts").is_dir():
            script_dirs.append(ROES_ROOT / "scripts")
        cs_dir = vdir / "CardScripts"
        if cs_dir.is_dir():
            script_dirs.append(cs_dir)
            for sub in ("official", "unofficial"):
                if (cs_dir / sub).is_dir():
                    script_dirs.append(cs_dir / sub)

        ctype = _parse_int(card_data.get("type"), TYPE_MONSTER | TYPE_EFFECT)
        p0_hand: list[int] = []
        p0_extra: list[int] = []
        placements: list[Placement] = []

        if ctype & TYPE_EXTRA:
            p0_extra.append(passcode)
            placements.append(Placement(passcode, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK))
        elif ctype & (TYPE_SPELL | TYPE_TRAP):
            p0_hand.append(passcode)
            if ctype & TYPE_TRAP:
                placements.append(Placement(passcode, 0, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE))
        else:
            p0_hand.append(passcode)
            placements.append(Placement(passcode, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK))

        # Dummy filler script for 990999901..990999903 so core never logs missing script warnings
        stub_lua = "local s,id=GetID()\nfunction s.initial_effect(c) end\n"
        for dummy_id in (990999901, 990999902, 990999903):
            inline_scripts[f"c{dummy_id}.lua"] = stub_lua

        cfg = DuelConfig(
            seed=(777, 888, 999, 1001),
            cdb_paths=cdb_paths,
            script_dirs=script_dirs,
            inline_scripts=inline_scripts,
            p0_deck=[990999901, 990999902, 990999903, 990999901, 990999902, passcode],
            p1_deck=[990999901] * 6,
            p0_hand=p0_hand,
            p0_extra=p0_extra,
            extra_placements=placements,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
        )

        runner: DuelRunner | None = None
        try:
            runner = DuelRunner(cfg)
            activated_once = False
            yesno_count = 0

            def _verify_policy(r: DuelRunner, msg: dict[str, Any]) -> bytes | None:
                nonlocal activated_once, yesno_count
                mtype = msg["msg"]
                if mtype == "SELECT_IDLECMD":
                    if not activated_once:
                        for idx, act in enumerate(msg.get("activatable", [])):
                            if act.get("code") == passcode:
                                activated_once = True
                                return r.encode_idle_activate(idx)
                    return r.encode_idle_to_ep()
                if mtype == "SELECT_OPTION":
                    return r.encode_option(0)
                if mtype == "SELECT_CARD":
                    min_sel = int(msg.get("min", 1))
                    cards = msg.get("cards", [])
                    if min_sel == 0 and msg.get("cancelable"):
                        return r.encode_cancel_cards()
                    pick = list(range(min(min_sel, len(cards))))
                    return r.encode_select_cards(pick)
                if mtype == "SELECT_TRIBUTE":
                    min_sel = int(msg.get("min", 1))
                    cards = msg.get("cards", [])
                    return r.encode_select_cards(list(range(min(min_sel, len(cards)))))
                if mtype == "SELECT_UNSELECT_CARD":
                    if msg.get("finishable") or msg.get("cancelable"):
                        return r.encode_cancel_cards()
                    return r.encode_select_unselect_card(0)
                if mtype in ("SELECT_PLACE", "SELECT_DISFIELD"):
                    return r.encode_select_place_first(msg)
                if mtype == "SELECT_POSITION":
                    positions = int(msg.get("positions", 1))
                    for bit in (1, 4, 2, 8):
                        if positions & bit:
                            return r.encode_position(bit)
                    return r.encode_position(1)
                if mtype == "ANNOUNCE_RACE":
                    avail = int(msg.get("available", 1))
                    cnt = max(1, int(msg.get("count", 1)))
                    mask = 0
                    picked = 0
                    for b in range(64):
                        if avail & (1 << b):
                            mask |= 1 << b
                            picked += 1
                            if picked >= cnt:
                                break
                    return r.encode_announce_bitmask(mask or 1, wide=True)
                if mtype == "ANNOUNCE_ATTRIB":
                    avail = int(msg.get("available", 1))
                    cnt = max(1, int(msg.get("count", 1)))
                    mask = 0
                    picked = 0
                    for b in range(32):
                        if avail & (1 << b):
                            mask |= 1 << b
                            picked += 1
                            if picked >= cnt:
                                break
                    return r.encode_announce_bitmask(mask or 1, wide=False)
                if mtype == "ANNOUNCE_CARD":
                    return r.encode_announce_card(990999901)
                if mtype == "ANNOUNCE_NUMBER":
                    return r.encode_announce_number(0)
                if mtype == "SELECT_CHAIN":
                    return r.encode_pass_chain()
                if mtype in ("SELECT_YESNO", "SELECT_EFFECTYN"):
                    yesno_count += 1
                    return r.encode_yesno(yesno_count <= 1)
                return None

            def _stop_on_p1(_r: DuelRunner, msg: dict[str, Any]) -> bool:
                return msg.get("msg") == "NEW_TURN" and msg.get("player") == 1

            trace = runner.run(_verify_policy, max_steps=60, stop_when=_stop_on_p1)
            trace_events = len(trace.get("events", []))
            for entry in runner.logs_errors():
                errors.append(str(entry.get("message") or entry))
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            if runner is not None:
                for entry in runner.logs_errors():
                    msg_txt = str(entry.get("message") or entry)
                    if msg_txt not in errors:
                        errors.append(msg_txt)
        finally:
            if runner is not None:
                runner.close()

    return {
        "ok": len(errors) == 0,
        "syntax_ok": True,
        "engine_tested": True,
        "ocgcore_checked": True,
        "backend": "ocgcore-native",
        "errors": errors,
        "warnings": warnings,
        "logs": [],
        "trace_events": trace_events,
    }


def verify_card_in_ocgcore(
    card_data: dict[str, Any],
    lua_source: str,
    vendor_dir: Path | None = None,
    extra_scripts: dict[str, str] | None = None,
    extra_strings: str = "",
    dependency_cards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a card's CDB metadata and Lua script in ocgcore (native DuelRunner or WASM hook)."""
    return verify_card_in_engine(
        card_data,
        lua_source,
        vendor_dir=vendor_dir,
        extra_scripts=extra_scripts,
        extra_strings=extra_strings,
        dependency_cards=dependency_cards,
    )
