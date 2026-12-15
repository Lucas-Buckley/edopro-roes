#!/usr/bin/env python3
"""Python ctypes wrapper and deterministic binary message runner for ygopro-core."""

from __future__ import annotations

import ctypes
import json
import platform
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent

# Locations (ocgapi_constants.h)
LOCATION_DECK = 0x01
LOCATION_HAND = 0x02
LOCATION_MZONE = 0x04
LOCATION_SZONE = 0x08
LOCATION_GRAVE = 0x10
LOCATION_REMOVED = 0x20
LOCATION_EXTRA = 0x40
LOCATION_OVERLAY = 0x80

# Positions
POS_FACEUP_ATTACK = 0x1
POS_FACEDOWN_ATTACK = 0x2
POS_FACEUP_DEFENSE = 0x4
POS_FACEDOWN_DEFENSE = 0x8
POS_FACEUP = POS_FACEUP_ATTACK | POS_FACEUP_DEFENSE
POS_FACEDOWN = POS_FACEDOWN_ATTACK | POS_FACEDOWN_DEFENSE

# Duel options (DUEL_MODE_MR5)
DUEL_PSEUDO_SHUFFLE = 0x10
DUEL_PZONE = 0x800
DUEL_EMZONE = 0x2000
DUEL_FSX_MMZONE = 0x4000
DUEL_TRAP_MONSTERS_NOT_USE_ZONE = 0x8000
DUEL_TRIGGER_ONLY_IN_LOCATION = 0x20000
DUEL_MODE_MR5 = DUEL_PZONE | DUEL_EMZONE | DUEL_FSX_MMZONE | DUEL_TRAP_MONSTERS_NOT_USE_ZONE | DUEL_TRIGGER_ONLY_IN_LOCATION

# OCG_DuelProcess status
OCG_DUEL_STATUS_END = 0
OCG_DUEL_STATUS_AWAITING = 1
OCG_DUEL_STATUS_CONTINUE = 2

# Query flags
QUERY_CODE = 0x1
QUERY_POSITION = 0x2
QUERY_ALIAS = 0x4
QUERY_TYPE = 0x8
QUERY_LEVEL = 0x10
QUERY_RANK = 0x20
QUERY_ATTRIBUTE = 0x40
QUERY_RACE = 0x80
QUERY_ATTACK = 0x100
QUERY_DEFENSE = 0x200
QUERY_BASE_ATTACK = 0x400
QUERY_BASE_DEFENSE = 0x800
QUERY_REASON = 0x1000
QUERY_REASON_CARD = 0x2000
QUERY_EQUIP_CARD = 0x4000
QUERY_TARGET_CARD = 0x8000
QUERY_OVERLAY_CARD = 0x10000
QUERY_COUNTERS = 0x20000
QUERY_OWNER = 0x40000
QUERY_STATUS = 0x80000
QUERY_IS_PUBLIC = 0x100000
QUERY_LSCALE = 0x200000
QUERY_RSCALE = 0x400000
QUERY_LINK = 0x800000
QUERY_COVER = 0x2000000
QUERY_ALL = (
    QUERY_CODE
    | QUERY_POSITION
    | QUERY_ALIAS
    | QUERY_TYPE
    | QUERY_LEVEL
    | QUERY_RANK
    | QUERY_ATTRIBUTE
    | QUERY_RACE
    | QUERY_ATTACK
    | QUERY_DEFENSE
    | QUERY_BASE_ATTACK
    | QUERY_BASE_DEFENSE
    | QUERY_REASON
    | QUERY_EQUIP_CARD
    | QUERY_COUNTERS
    | QUERY_OWNER
    | QUERY_STATUS
    | QUERY_IS_PUBLIC
    | QUERY_LSCALE
    | QUERY_RSCALE
    | QUERY_LINK
)

# Message IDs (ocgapi_constants.h)
MSG_RETRY = 1
MSG_HINT = 2
MSG_WAITING = 3
MSG_START = 4
MSG_WIN = 5
MSG_UPDATE_DATA = 6
MSG_UPDATE_CARD = 7
MSG_SELECT_BATTLECMD = 10
MSG_SELECT_IDLECMD = 11
MSG_SELECT_EFFECTYN = 12
MSG_SELECT_YESNO = 13
MSG_SELECT_OPTION = 14
MSG_SELECT_CARD = 15
MSG_SELECT_CHAIN = 16
MSG_SELECT_PLACE = 18
MSG_SELECT_POSITION = 19
MSG_SELECT_TRIBUTE = 20
MSG_SORT_CHAIN = 21
MSG_SELECT_COUNTER = 22
MSG_SELECT_SUM = 23
MSG_SELECT_DISFIELD = 24
MSG_SORT_CARD = 25
MSG_SELECT_UNSELECT_CARD = 26
MSG_CONFIRM_DECKTOP = 30
MSG_CONFIRM_CARDS = 31
MSG_SHUFFLE_DECK = 32
MSG_SHUFFLE_HAND = 33
MSG_NEW_TURN = 40
MSG_NEW_PHASE = 41
MSG_MOVE = 50
MSG_POS_CHANGE = 53
MSG_SET = 54
MSG_SWAP = 55
MSG_SUMMONING = 60
MSG_SUMMONED = 61
MSG_SPSUMMONING = 62
MSG_SPSUMMONED = 63
MSG_FLIPSUMMONING = 64
MSG_FLIPSUMMONED = 65
MSG_CHAINING = 70
MSG_CHAINED = 71
MSG_CHAIN_SOLVING = 72
MSG_CHAIN_SOLVED = 73
MSG_CHAIN_END = 74
MSG_CHAIN_NEGATED = 75
MSG_CHAIN_DISABLED = 76
MSG_DRAW = 90
MSG_DAMAGE = 91
MSG_RECOVER = 92
MSG_EQUIP = 93
MSG_LPUPDATE = 94
MSG_PAY_LPCOST = 100
MSG_ADD_COUNTER = 101
MSG_REMOVE_COUNTER = 102
MSG_ATTACK = 110
MSG_BATTLE = 111
MSG_ATTACK_DISABLED = 112
MSG_DAMAGE_STEP_START = 113
MSG_DAMAGE_STEP_END = 114
MSG_ANNOUNCE_RACE = 140
MSG_ANNOUNCE_ATTRIB = 141
MSG_ANNOUNCE_CARD = 142
MSG_ANNOUNCE_NUMBER = 143


def _load_bridge() -> ctypes.CDLL:
    ext = ".dylib" if platform.system() == "Darwin" else ".so"
    for cand in (
        ROOT / "build" / "ocgcore" / f"libocg_bridge{ext}",
        ROOT / "build" / "ocgcore" / "Release" / f"libocg_bridge{ext}",
    ):
        if cand.is_file():
            lib = ctypes.CDLL(str(cand))
            break
    else:
        raise FileNotFoundError(f"libocg_bridge{ext} not found under build/ocgcore")

    lib.roes_duel_create.argtypes = [
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.c_int,
    ]
    lib.roes_duel_create.restype = ctypes.c_void_p
    lib.roes_duel_destroy.argtypes = [ctypes.c_void_p]
    lib.roes_duel_destroy.restype = None
    lib.roes_duel_set_inline_script.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    lib.roes_duel_set_inline_script.restype = None
    lib.roes_duel_load_script_buffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    lib.roes_duel_load_script_buffer.restype = ctypes.c_int
    lib.roes_duel_new_card.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint32,
        ctypes.c_uint8,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.roes_duel_new_card.restype = None
    lib.roes_duel_start.argtypes = [ctypes.c_void_p]
    lib.roes_duel_start.restype = None
    lib.roes_duel_process.argtypes = [ctypes.c_void_p]
    lib.roes_duel_process.restype = ctypes.c_int
    lib.roes_duel_get_message.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    lib.roes_duel_get_message.restype = ctypes.POINTER(ctypes.c_uint8)
    lib.roes_duel_set_response.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint32]
    lib.roes_duel_set_response.restype = None
    lib.roes_duel_query_count.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint32]
    lib.roes_duel_query_count.restype = ctypes.c_uint32
    lib.roes_duel_query.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint8,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    lib.roes_duel_query.restype = ctypes.POINTER(ctypes.c_uint8)
    lib.roes_duel_query_location.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint8,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    lib.roes_duel_query_location.restype = ctypes.POINTER(ctypes.c_uint8)
    lib.roes_duel_drain_logs.argtypes = [ctypes.c_void_p]
    lib.roes_duel_drain_logs.restype = ctypes.c_char_p
    return lib


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def u64(self) -> int:
        v = struct.unpack_from("<Q", self.data, self.pos)[0]
        self.pos += 8
        return v

    def loc_info(self) -> dict[str, int]:
        return {
            "controller": self.u8(),
            "location": self.u8(),
            "sequence": self.u32(),
            "position": self.u32(),
        }

    def remaining(self) -> bytes:
        return self.data[self.pos :]


def decode_message(payload: bytes) -> dict[str, Any]:
    r = _Reader(payload)
    msg_id = r.u8()

    if msg_id == MSG_RETRY:
        return {"msg": "RETRY", "msg_id": msg_id}
    if msg_id == MSG_START:
        return {"msg": "START", "msg_id": msg_id}
    if msg_id == MSG_WIN:
        return {"msg": "WIN", "msg_id": msg_id, "player": r.u8(), "reason": r.u8()}
    if msg_id == MSG_HINT:
        return {"msg": "HINT", "msg_id": msg_id, "hint_type": r.u8(), "player": r.u8(), "value": r.u64()}
    if msg_id == MSG_NEW_TURN:
        return {"msg": "NEW_TURN", "msg_id": msg_id, "player": r.u8()}
    if msg_id == MSG_NEW_PHASE:
        return {"msg": "NEW_PHASE", "msg_id": msg_id, "phase": r.u16()}
    if msg_id == MSG_DRAW:
        player = r.u8()
        count = r.u32()
        cards = [{"code": r.u32(), "position": r.u32()} for _ in range(count)]
        return {"msg": "DRAW", "msg_id": msg_id, "player": player, "cards": cards}
    if msg_id == MSG_MOVE:
        code = r.u32()
        src = r.loc_info()
        dst = r.loc_info()
        reason = r.u32()
        return {"msg": "MOVE", "msg_id": msg_id, "code": code, "from": src, "to": dst, "reason": reason}
    if msg_id == MSG_POS_CHANGE:
        return {
            "msg": "POS_CHANGE",
            "msg_id": msg_id,
            "code": r.u32(),
            "controller": r.u8(),
            "location": r.u8(),
            "sequence": r.u8(),
            "prev_pos": r.u8(),
            "cur_pos": r.u8(),
        }
    if msg_id == MSG_EQUIP:
        return {"msg": "EQUIP", "msg_id": msg_id, "equip": r.loc_info(), "target": r.loc_info()}
    if msg_id in (MSG_SUMMONING, MSG_SPSUMMONING, MSG_FLIPSUMMONING):
        names = {MSG_SUMMONING: "SUMMONING", MSG_SPSUMMONING: "SPSUMMONING", MSG_FLIPSUMMONING: "FLIPSUMMONING"}
        return {"msg": names[msg_id], "msg_id": msg_id, "code": r.u32(), "loc": r.loc_info()}
    if msg_id in (MSG_SUMMONED, MSG_SPSUMMONED, MSG_FLIPSUMMONED):
        names = {MSG_SUMMONED: "SUMMONED", MSG_SPSUMMONED: "SPSUMMONED", MSG_FLIPSUMMONED: "FLIPSUMMONED"}
        return {"msg": names[msg_id], "msg_id": msg_id}
    if msg_id == MSG_CHAINING:
        code = r.u32()
        loc = r.loc_info()
        trig_ctrl = r.u8()
        trig_loc = r.u8()
        trig_seq = r.u32()
        desc = r.u64()
        chain_num = r.u32()
        return {
            "msg": "CHAINING",
            "msg_id": msg_id,
            "code": code,
            "loc": loc,
            "trigger_controller": trig_ctrl,
            "trigger_location": trig_loc,
            "trigger_sequence": trig_seq,
            "description": desc,
            "chain_count": chain_num,
        }
    if msg_id in (MSG_CHAINED, MSG_CHAIN_SOLVING, MSG_CHAIN_SOLVED, MSG_CHAIN_NEGATED, MSG_CHAIN_DISABLED):
        names = {
            MSG_CHAINED: "CHAINED",
            MSG_CHAIN_SOLVING: "CHAIN_SOLVING",
            MSG_CHAIN_SOLVED: "CHAIN_SOLVED",
            MSG_CHAIN_NEGATED: "CHAIN_NEGATED",
            MSG_CHAIN_DISABLED: "CHAIN_DISABLED",
        }
        return {"msg": names[msg_id], "msg_id": msg_id, "chain_count": r.u8()}
    if msg_id == MSG_CHAIN_END:
        return {"msg": "CHAIN_END", "msg_id": msg_id}
    if msg_id in (MSG_DAMAGE, MSG_RECOVER, MSG_PAY_LPCOST, MSG_LPUPDATE):
        names = {
            MSG_DAMAGE: "DAMAGE",
            MSG_RECOVER: "RECOVER",
            MSG_PAY_LPCOST: "PAY_LPCOST",
            MSG_LPUPDATE: "LPUPDATE",
        }
        return {"msg": names[msg_id], "msg_id": msg_id, "player": r.u8(), "amount": r.u32()}
    if msg_id in (MSG_ADD_COUNTER, MSG_REMOVE_COUNTER):
        names = {MSG_ADD_COUNTER: "ADD_COUNTER", MSG_REMOVE_COUNTER: "REMOVE_COUNTER"}
        return {
            "msg": names[msg_id],
            "msg_id": msg_id,
            "counter_type": r.u16(),
            "controller": r.u8(),
            "location": r.u8(),
            "sequence": r.u8(),
            "count": r.u16(),
        }
    if msg_id == MSG_CONFIRM_CARDS:
        player = r.u8()
        cnt = r.u32()
        cards = [{"code": r.u32(), "controller": r.u8(), "location": r.u8(), "sequence": r.u32()} for _ in range(cnt)]
        return {"msg": "CONFIRM_CARDS", "msg_id": msg_id, "player": player, "cards": cards}
    if msg_id == MSG_SELECT_IDLECMD:
        player = r.u8()
        def _read_u32seq_cards() -> list[dict[str, int]]:
            n = r.u32()
            return [{"code": r.u32(), "controller": r.u8(), "location": r.u8(), "sequence": r.u32()} for _ in range(n)]
        def _read_u8seq_cards() -> list[dict[str, int]]:
            n = r.u32()
            return [{"code": r.u32(), "controller": r.u8(), "location": r.u8(), "sequence": r.u8()} for _ in range(n)]
        summonable = _read_u32seq_cards()
        spsummonable = _read_u32seq_cards()
        repositionable = _read_u8seq_cards()
        msetable = _read_u32seq_cards()
        ssetable = _read_u32seq_cards()
        act_n = r.u32()
        activatable = [
            {
                "code": r.u32(),
                "controller": r.u8(),
                "location": r.u8(),
                "sequence": r.u32(),
                "description": r.u64(),
                "client_mode": r.u8(),
            }
            for _ in range(act_n)
        ]
        to_bp = bool(r.u8())
        to_ep = bool(r.u8())
        can_shuffle = bool(r.u8())
        return {
            "msg": "SELECT_IDLECMD",
            "msg_id": msg_id,
            "player": player,
            "summonable": summonable,
            "spsummonable": spsummonable,
            "repositionable": repositionable,
            "msetable": msetable,
            "ssetable": ssetable,
            "activatable": activatable,
            "to_bp": to_bp,
            "to_ep": to_ep,
            "can_shuffle": can_shuffle,
        }
    if msg_id == MSG_SELECT_BATTLECMD:
        player = r.u8()
        act_n = r.u32()
        activatable = [
            {
                "code": r.u32(),
                "controller": r.u8(),
                "location": r.u8(),
                "sequence": r.u32(),
                "description": r.u64(),
                "client_mode": r.u8(),
            }
            for _ in range(act_n)
        ]
        atk_n = r.u32()
        attackable = [
            {
                "code": r.u32(),
                "controller": r.u8(),
                "location": r.u8(),
                "sequence": r.u8(),
                "direct": bool(r.u8()),
            }
            for _ in range(atk_n)
        ]
        to_m2 = bool(r.u8())
        to_ep = bool(r.u8())
        return {
            "msg": "SELECT_BATTLECMD",
            "msg_id": msg_id,
            "player": player,
            "activatable": activatable,
            "attackable": attackable,
            "to_m2": to_m2,
            "to_ep": to_ep,
        }
    if msg_id == MSG_SELECT_CHAIN:
        player = r.u8()
        spe_count = r.u8()
        forced = bool(r.u8())
        hint0 = r.u32()
        hint1 = r.u32()
        cnt = r.u32()
        chains = [
            {
                "code": r.u32(),
                "loc": r.loc_info(),
                "description": r.u64(),
                "client_mode": r.u8(),
            }
            for _ in range(cnt)
        ]
        return {
            "msg": "SELECT_CHAIN",
            "msg_id": msg_id,
            "player": player,
            "spe_count": spe_count,
            "forced": forced,
            "hint_timing": [hint0, hint1],
            "chains": chains,
        }
    if msg_id == MSG_SELECT_CARD:
        player = r.u8()
        cancelable = bool(r.u8())
        min_sel = r.u32()
        max_sel = r.u32()
        cnt = r.u32()
        cards = [{"code": r.u32(), "loc": r.loc_info()} for _ in range(cnt)]
        return {
            "msg": "SELECT_CARD",
            "msg_id": msg_id,
            "player": player,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "cards": cards,
        }
    if msg_id == MSG_SELECT_TRIBUTE:
        player = r.u8()
        cancelable = bool(r.u8())
        min_sel = r.u32()
        max_sel = r.u32()
        cnt = r.u32()
        cards = [
            {
                "code": r.u32(),
                "controller": r.u8(),
                "location": r.u8(),
                "sequence": r.u32(),
                "release_param": r.u8(),
            }
            for _ in range(cnt)
        ]
        return {
            "msg": "SELECT_TRIBUTE",
            "msg_id": msg_id,
            "player": player,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "cards": cards,
        }
    if msg_id == MSG_SELECT_UNSELECT_CARD:
        player = r.u8()
        finishable = bool(r.u8())
        cancelable = bool(r.u8())
        min_sel = r.u32()
        max_sel = r.u32()
        sel_n = r.u32()
        selectable = [{"code": r.u32(), "loc": r.loc_info()} for _ in range(sel_n)]
        unsel_n = r.u32()
        unselectable = [{"code": r.u32(), "loc": r.loc_info()} for _ in range(unsel_n)]
        return {
            "msg": "SELECT_UNSELECT_CARD",
            "msg_id": msg_id,
            "player": player,
            "finishable": finishable,
            "cancelable": cancelable,
            "min": min_sel,
            "max": max_sel,
            "selectable": selectable,
            "unselectable": unselectable,
        }
    if msg_id in (MSG_SELECT_PLACE, MSG_SELECT_DISFIELD):
        return {
            "msg": "SELECT_DISFIELD" if msg_id == MSG_SELECT_DISFIELD else "SELECT_PLACE",
            "msg_id": msg_id,
            "player": r.u8(),
            "count": r.u8(),
            "flag": r.u32(),
        }
    if msg_id == MSG_SELECT_POSITION:
        return {
            "msg": "SELECT_POSITION",
            "msg_id": msg_id,
            "player": r.u8(),
            "code": r.u32(),
            "positions": r.u8(),
        }
    if msg_id == MSG_SELECT_OPTION:
        player = r.u8()
        cnt = r.u8()
        options = [r.u64() for _ in range(cnt)]
        return {"msg": "SELECT_OPTION", "msg_id": msg_id, "player": player, "options": options}
    if msg_id == MSG_SELECT_YESNO:
        return {"msg": "SELECT_YESNO", "msg_id": msg_id, "player": r.u8(), "description": r.u64()}
    if msg_id == MSG_SELECT_EFFECTYN:
        return {
            "msg": "SELECT_EFFECTYN",
            "msg_id": msg_id,
            "player": r.u8(),
            "code": r.u32(),
            "loc": r.loc_info(),
            "description": r.u64(),
        }
    if msg_id == MSG_ANNOUNCE_RACE:
        return {
            "msg": "ANNOUNCE_RACE",
            "msg_id": msg_id,
            "player": r.u8(),
            "count": r.u8(),
            "available": r.u64(),
        }
    if msg_id == MSG_ANNOUNCE_ATTRIB:
        return {
            "msg": "ANNOUNCE_ATTRIB",
            "msg_id": msg_id,
            "player": r.u8(),
            "count": r.u8(),
            "available": r.u32(),
        }
    if msg_id == MSG_ANNOUNCE_CARD:
        player = r.u8()
        cnt = r.u8()
        opcodes = [r.u64() for _ in range(cnt)]
        return {"msg": "ANNOUNCE_CARD", "msg_id": msg_id, "player": player, "opcodes": opcodes}
    if msg_id == MSG_ANNOUNCE_NUMBER:
        player = r.u8()
        cnt = r.u8()
        options = [r.u64() for _ in range(cnt)]
        return {"msg": "ANNOUNCE_NUMBER", "msg_id": msg_id, "player": player, "options": options}
    return {"msg": f"MSG_{msg_id}", "msg_id": msg_id, "raw_hex": r.remaining().hex()}


def decode_card_query_fields(data: bytes) -> dict[str, Any]:
    """Decode field entries from OCG_DuelQuery buffer (without location header)."""
    out: dict[str, Any] = {}
    pos = 0
    while pos + 2 <= len(data):
        item_len = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if item_len == 0:
            break
        if pos + item_len > len(data) or item_len < 4:
            break
        flag = struct.unpack_from("<I", data, pos)[0]
        body = data[pos + 4 : pos + item_len]
        pos += item_len

        if flag == QUERY_CODE:
            out["code"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_POSITION:
            out["position"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_ALIAS:
            out["alias"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_TYPE:
            out["type"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_LEVEL:
            out["level"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_RANK:
            out["rank"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_ATTRIBUTE:
            out["attribute"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_RACE:
            out["race"] = struct.unpack_from("<Q", body, 0)[0]
        elif flag == QUERY_ATTACK:
            out["attack"] = struct.unpack_from("<i", body, 0)[0]
        elif flag == QUERY_DEFENSE:
            out["defense"] = struct.unpack_from("<i", body, 0)[0]
        elif flag == QUERY_BASE_ATTACK:
            out["base_attack"] = struct.unpack_from("<i", body, 0)[0]
        elif flag == QUERY_BASE_DEFENSE:
            out["base_defense"] = struct.unpack_from("<i", body, 0)[0]
        elif flag == QUERY_REASON:
            out["reason"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_OWNER:
            out["owner"] = body[0]
        elif flag == QUERY_STATUS:
            out["status"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_IS_PUBLIC:
            out["is_public"] = bool(body[0])
        elif flag == QUERY_LSCALE:
            out["lscale"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_RSCALE:
            out["rscale"] = struct.unpack_from("<I", body, 0)[0]
        elif flag == QUERY_COUNTERS:
            cnt = struct.unpack_from("<I", body, 0)[0]
            ctrs: dict[int, int] = {}
            for i in range(cnt):
                packed = struct.unpack_from("<I", body, 4 + 4 * i)[0]
                ctrs[packed & 0xFFFF] = packed >> 16
            out["counters"] = ctrs
        elif flag == QUERY_EQUIP_CARD:
            # loc_info (10 bytes) or 10 zero bytes
            c, l = body[0], body[1]
            s, p = struct.unpack_from("<II", body, 2)
            out["equip_target"] = {"controller": c, "location": l, "sequence": s, "position": p} if l else None
    return out


def decode_location_query(buf: bytes) -> list[dict[str, Any] | None]:
    """Decode OCG_DuelQueryLocation buffer."""
    if len(buf) < 4:
        return []
    total_len = struct.unpack_from("<I", buf, 0)[0]
    payload = buf[4 : 4 + total_len]
    pos = 0
    cards: list[dict[str, Any] | None] = []
    # Each slot ends either with item_len==0 (empty slot) or QUERY_END?
    # Note: card::get_infos in ygopro-core writes field chunks, NOT QUERY_END unless requested?
    # Actually let's inspect carefully: in ocgapi.cpp populate(), empty slots write int16(0);
    # non-empty slots write card::get_infos(flags) which writes items ending ONLY if we read until
    # wait: in ygopro-core card::get_infos() does NOT write a trailing 0!
    # Wait: let's check card.cpp get_infos() end!
    return cards


@dataclass
class Placement:
    code: int
    controller: int
    location: int
    sequence: int = 0
    position: int = POS_FACEDOWN_DEFENSE
    owner: int | None = None


@dataclass
class DuelConfig:
    seed: tuple[int, int, int, int] = (1, 2, 3, 4)
    cdb_paths: list[Path] = field(default_factory=list)
    script_dirs: list[Path] = field(default_factory=list)
    inline_scripts: dict[str, str] = field(default_factory=dict)
    p0_lp: int = 8000
    p1_lp: int = 8000
    starting_draw: int = 5
    draw_per_turn: int = 1
    pseudo_shuffle: bool = False
    flags: int = DUEL_MODE_MR5
    p0_deck: list[int] = field(default_factory=list)
    p1_deck: list[int] = field(default_factory=list)
    p0_hand: list[int] = field(default_factory=list)
    p1_hand: list[int] = field(default_factory=list)
    p0_extra: list[int] = field(default_factory=list)
    p1_extra: list[int] = field(default_factory=list)
    extra_placements: list[Placement] = field(default_factory=list)


PROMPT_MSGS = {
    "SELECT_IDLECMD",
    "SELECT_BATTLECMD",
    "SELECT_CHAIN",
    "SELECT_CARD",
    "SELECT_TRIBUTE",
    "SELECT_UNSELECT_CARD",
    "SELECT_PLACE",
    "SELECT_DISFIELD",
    "SELECT_POSITION",
    "SELECT_OPTION",
    "SELECT_YESNO",
    "SELECT_EFFECTYN",
    "SELECT_COUNTER",
    "SELECT_SUM",
    "ANNOUNCE_RACE",
    "ANNOUNCE_ATTRIB",
    "ANNOUNCE_CARD",
    "ANNOUNCE_NUMBER",
}


class DuelRunner:
    def __init__(self, config: DuelConfig) -> None:
        self.lib = _load_bridge()
        self.config = config
        self.logs: list[dict[str, Any]] = []

        seed_arr = (ctypes.c_uint64 * 4)(*config.seed)
        cdb_bytes = [str(p).encode("utf-8") for p in config.cdb_paths]
        cdb_arr = (ctypes.c_char_p * max(1, len(cdb_bytes)))(*cdb_bytes) if cdb_bytes else (ctypes.c_char_p * 1)(None)
        dir_bytes = [str(p).encode("utf-8") for p in config.script_dirs]
        dir_arr = (ctypes.c_char_p * max(1, len(dir_bytes)))(*dir_bytes) if dir_bytes else (ctypes.c_char_p * 1)(None)

        flags = config.flags | (DUEL_PSEUDO_SHUFFLE if config.pseudo_shuffle else 0)
        self.handle = self.lib.roes_duel_create(
            seed_arr,
            flags,
            config.p0_lp,
            config.starting_draw,
            config.draw_per_turn,
            config.p1_lp,
            config.starting_draw,
            config.draw_per_turn,
            cdb_arr,
            len(cdb_bytes),
            dir_arr,
            len(dir_bytes),
        )
        if not self.handle:
            raise RuntimeError("roes_duel_create failed")

        for name, src in config.inline_scripts.items():
            src_b = src.encode("utf-8")
            self.lib.roes_duel_set_inline_script(self.handle, name.encode("utf-8"), src_b, len(src_b))

        for p, deck in ((0, config.p0_deck), (1, config.p1_deck)):
            for seq, code in enumerate(deck):
                self.lib.roes_duel_new_card(self.handle, p, 0, code, p, LOCATION_DECK, seq, POS_FACEDOWN_DEFENSE)
        for p, hand in ((0, config.p0_hand), (1, config.p1_hand)):
            for seq, code in enumerate(hand):
                self.lib.roes_duel_new_card(self.handle, p, 0, code, p, LOCATION_HAND, seq, POS_FACEDOWN_ATTACK)
        for p, extra in ((0, config.p0_extra), (1, config.p1_extra)):
            for seq, code in enumerate(extra):
                self.lib.roes_duel_new_card(self.handle, p, 0, code, p, LOCATION_EXTRA, seq, POS_FACEDOWN_DEFENSE)
        for pl in config.extra_placements:
            owner = pl.owner if pl.owner is not None else pl.controller
            self.lib.roes_duel_new_card(
                self.handle, owner, 0, pl.code, pl.controller, pl.location, pl.sequence, pl.position
            )

        self.lib.roes_duel_start(self.handle)
        self._collect_logs()

    def close(self) -> None:
        if getattr(self, "handle", None):
            self.lib.roes_duel_destroy(self.handle)
            self.handle = None

    def __del__(self) -> None:
        self.close()

    def _collect_logs(self) -> None:
        if not self.handle:
            return
        raw = self.lib.roes_duel_drain_logs(self.handle)
        if raw:
            self.logs.extend(json.loads(raw.decode("utf-8")))

    def logs_errors(self) -> list[dict[str, Any]]:
        self._collect_logs()
        return [entry for entry in self.logs if entry["type"] == 0]

    def load_script(self, name: str, source: str) -> bool:
        b = source.encode("utf-8")
        res = self.lib.roes_duel_load_script_buffer(self.handle, name.encode("utf-8"), b, len(b))
        self._collect_logs()
        return bool(res)

    def _read_messages(self) -> list[dict[str, Any]]:
        length = ctypes.c_uint32(0)
        ptr = self.lib.roes_duel_get_message(self.handle, ctypes.byref(length))
        if not ptr or length.value == 0:
            return []
        buf = bytes(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint8 * length.value)).contents)
        msgs: list[dict[str, Any]] = []
        pos = 0
        while pos + 4 <= len(buf):
            mlen = struct.unpack_from("<I", buf, pos)[0]
            pos += 4
            payload = buf[pos : pos + mlen]
            pos += mlen
            msgs.append(decode_message(payload))
        return msgs

    def _send_response(self, resp: bytes) -> None:
        arr = (ctypes.c_uint8 * len(resp))(*resp)
        self.lib.roes_duel_set_response(self.handle, arr, len(resp))

    def query_count(self, controller: int, location: int) -> int:
        return int(self.lib.roes_duel_query_count(self.handle, controller, location))

    def query_card(self, controller: int, location: int, sequence: int, overlay_seq: int = 0, flags: int = QUERY_ALL) -> dict[str, Any] | None:
        length = ctypes.c_uint32(0)
        ptr = self.lib.roes_duel_query(
            self.handle, flags, controller, location, sequence, overlay_seq, ctypes.byref(length)
        )
        if not ptr or length.value == 0:
            return None
        buf = bytes(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint8 * length.value)).contents)
        return decode_card_query_fields(buf)

    def query_location(self, controller: int, location: int, flags: int = QUERY_ALL) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if location in (LOCATION_MZONE, LOCATION_SZONE):
            max_seq = 7 if location == LOCATION_MZONE else 8
            for seq in range(max_seq):
                c = self.query_card(controller, location, seq, flags=flags)
                if c is not None:
                    c["sequence"] = seq
                    out.append(c)
        else:
            cnt = self.query_count(controller, location)
            for seq in range(cnt):
                c = self.query_card(controller, location, seq, flags=flags)
                if c is not None:
                    c["sequence"] = seq
                    out.append(c)
        return out

    # Response encoders (matching ygopro-core/playerop.cpp)
    @staticmethod
    def encode_idle_summon(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 0)

    @staticmethod
    def encode_idle_spsummon(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 1)

    @staticmethod
    def encode_idle_reposition(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 2)

    @staticmethod
    def encode_idle_mset(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 3)

    @staticmethod
    def encode_idle_sset(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 4)

    @staticmethod
    def encode_idle_activate(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 5)

    @staticmethod
    def encode_idle_to_bp() -> bytes:
        return struct.pack("<I", 6)

    @staticmethod
    def encode_idle_to_ep() -> bytes:
        return struct.pack("<I", 7)

    @staticmethod
    def encode_battle_activate(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 0)

    @staticmethod
    def encode_battle_attack(idx: int) -> bytes:
        return struct.pack("<I", (idx << 16) | 1)

    @staticmethod
    def encode_battle_to_m2() -> bytes:
        return struct.pack("<I", 2)

    @staticmethod
    def encode_battle_to_ep() -> bytes:
        return struct.pack("<I", 3)

    @staticmethod
    def encode_pass_chain() -> bytes:
        return struct.pack("<i", -1)

    @staticmethod
    def encode_select_chain(idx: int) -> bytes:
        return struct.pack("<i", idx)

    @staticmethod
    def encode_select_cards(indices: list[int]) -> bytes:
        return struct.pack("<iI" + "I" * len(indices), 0, len(indices), *indices)

    @staticmethod
    def encode_select_unselect_card(idx: int) -> bytes:
        return struct.pack("<ii", 1, idx)

    @staticmethod
    def encode_cancel_cards() -> bytes:
        return struct.pack("<i", -1)

    @staticmethod
    def encode_announce_bitmask(mask: int, wide: bool = True) -> bytes:
        return struct.pack("<Q" if wide else "<I", mask)

    @staticmethod
    def encode_announce_card(code: int) -> bytes:
        return struct.pack("<i", code)

    @staticmethod
    def encode_announce_number(idx: int) -> bytes:
        return struct.pack("<i", idx)

    @staticmethod
    def encode_yesno(yes: bool) -> bytes:
        return struct.pack("<i", 1 if yes else 0)

    @staticmethod
    def encode_option(idx: int) -> bytes:
        return struct.pack("<i", idx)

    @staticmethod
    def encode_position(pos: int) -> bytes:
        return struct.pack("<i", pos)

    @staticmethod
    def encode_select_place(places: list[tuple[int, int, int]]) -> bytes:
        return b"".join(struct.pack("<BBB", p, loc, seq) for (p, loc, seq) in places)

    @staticmethod
    def encode_select_place_first(msg: dict[str, Any]) -> bytes:
        flag = msg["flag"]
        player = msg["player"]
        count = msg["count"]
        avail = ~flag
        chosen: list[tuple[int, int, int]] = []
        # Scan own MZONE, own SZONE, opp MZONE, opp SZONE
        zones = [
            (player, LOCATION_MZONE, range(0, 7), 0),
            (player, LOCATION_SZONE, range(0, 8), 8),
            (1 - player, LOCATION_MZONE, range(0, 7), 16),
            (1 - player, LOCATION_SZONE, range(0, 8), 24),
        ]
        for ctrl, loc, seqs, shift in zones:
            for seq in seqs:
                if avail & (1 << (shift + seq)):
                    chosen.append((ctrl, loc, seq))
                    if len(chosen) == count:
                        return DuelRunner.encode_select_place(chosen)
        raise RuntimeError(f"No available zone in SELECT_PLACE flag=0x{flag:x}")

    def run(
        self,
        policy: Callable[["DuelRunner", dict[str, Any]], bytes | None],
        max_steps: int = 200,
        stop_when: Callable[["DuelRunner", dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        inputs: list[str] = []

        for _ in range(max_steps):
            status = self.lib.roes_duel_process(self.handle)
            self._collect_logs()
            msgs = self._read_messages()
            events.extend(msgs)

            if stop_when is not None and any(stop_when(self, m) for m in msgs):
                break
            if status == OCG_DUEL_STATUS_END:
                break
            if status == OCG_DUEL_STATUS_CONTINUE:
                continue
            if status == OCG_DUEL_STATUS_AWAITING:
                prompt = next((m for m in reversed(msgs) if m["msg"] in PROMPT_MSGS or m["msg"] == "RETRY"), None)
                if prompt is None:
                    raise RuntimeError(f"Duel awaiting input without prompt message; msgs={msgs}")
                if prompt["msg"] == "RETRY":
                    raise RuntimeError(f"Core rejected response with MSG_RETRY; last_inputs={inputs[-3:]}")
                resp = policy(self, prompt)
                if resp is None:
                    # Default safe idle/pass fallback if policy returns None
                    mtype = prompt["msg"]
                    if mtype == "SELECT_CHAIN":
                        resp = self.encode_pass_chain()
                    elif mtype == "SELECT_IDLECMD":
                        resp = self.encode_idle_to_ep()
                    elif mtype == "SELECT_BATTLECMD":
                        resp = self.encode_battle_to_ep()
                    elif mtype == "SELECT_PLACE":
                        resp = self.encode_select_place_first(prompt)
                    elif mtype == "SELECT_YESNO" or mtype == "SELECT_EFFECTYN":
                        resp = self.encode_yesno(False)
                    elif mtype == "SELECT_OPTION":
                        resp = self.encode_option(0)
                    elif mtype == "SELECT_POSITION":
                        for p in (POS_FACEUP_ATTACK, POS_FACEUP_DEFENSE, POS_FACEDOWN_DEFENSE, POS_FACEDOWN_ATTACK):
                            if prompt["positions"] & p:
                                resp = self.encode_position(p)
                                break
                    else:
                        raise RuntimeError(f"Policy returned None for unhandled prompt {prompt}")
                inputs.append(resp.hex())
                self._send_response(resp)
        else:
            raise TimeoutError(f"Duel did not finish within {max_steps} steps")

        return {"events": events, "inputs": inputs, "logs": self.logs}

    def replay(
        self,
        inputs_hex: list[str],
        max_steps: int = 200,
        stop_when: Callable[["DuelRunner", dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        idx = 0

        def _replay_policy(_runner: DuelRunner, _msg: dict[str, Any]) -> bytes:
            nonlocal idx
            if idx >= len(inputs_hex):
                raise RuntimeError("Replay input log exhausted before duel ended")
            b = bytes.fromhex(inputs_hex[idx])
            idx += 1
            return b

        return self.run(_replay_policy, max_steps=max_steps, stop_when=stop_when)


def first_divergence(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> dict[str, Any] | None:
    for idx, (e, a) in enumerate(zip(expected, actual)):
        if e != a:
            return {"index": idx, "expected": e, "actual": a}
    if len(expected) != len(actual):
        idx = min(len(expected), len(actual))
        return {
            "index": idx,
            "expected": expected[idx] if idx < len(expected) else "<EOF>",
            "actual": actual[idx] if idx < len(actual) else "<EOF>",
        }
    return None
