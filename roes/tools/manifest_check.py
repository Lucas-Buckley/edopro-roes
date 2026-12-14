#!/usr/bin/env python3
"""Collision checks for ROES custom passcodes, setcodes, race bits, and counters."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any


def check_collisions(manifest: dict[str, Any], vendor_dir: Path) -> list[str]:
    errors: list[str] = []
    used_ids: set[int] = set()
    used_setcodes: set[int] = set()
    used_race_bits: set[int] = set()
    used_counters: set[int] = set()
    used_sys: set[int] = set()

    babel_dir = vendor_dir / "BabelCDB"
    for cdb in sorted(babel_dir.glob("*.cdb")):
        conn = sqlite3.connect(cdb)
        try:
            for cid, setcode, race in conn.execute("SELECT id, setcode, race FROM datas"):
                used_ids.add(int(cid))
                sc = int(setcode or 0)
                for shift in (0, 16, 32, 48):
                    chunk = (sc >> shift) & 0xFFFF
                    if chunk:
                        used_setcodes.add(chunk)
                        used_setcodes.add(chunk & 0xFFF)
                r = int(race or 0)
                for bit in range(64):
                    if (r >> bit) & 1:
                        used_race_bits.add(bit)
        finally:
            conn.close()

    cs_dir = vendor_dir / "CardScripts"
    sc_file = cs_dir / "archetype_setcode_constants.lua"
    if sc_file.is_file():
        for m in re.finditer(r"0x([0-9a-fA-F]+)", sc_file.read_text(encoding="utf-8", errors="ignore")):
            v = int(m.group(1), 16)
            used_setcodes.add(v)
            used_setcodes.add(v & 0xFFF)

    ctr_file = cs_dir / "card_counter_constants.lua"
    if ctr_file.is_file():
        for m in re.finditer(r"0x([0-9a-fA-F]+)", ctr_file.read_text(encoding="utf-8", errors="ignore")):
            used_counters.add(int(m.group(1), 16))

    const_file = cs_dir / "constant.lua"
    if const_file.is_file():
        for m in re.finditer(r"^RACE_[A-Z0-9_]+\s*=\s*0x([0-9a-fA-F]+)", const_file.read_text(encoding="utf-8", errors="ignore"), re.M):
            r = int(m.group(1), 16)
            if r != 0 and (r & (r - 1)) == 0:
                used_race_bits.add(r.bit_length() - 1)

    str_file = vendor_dir / "Distribution" / "config" / "strings.conf"
    if str_file.is_file():
        st = str_file.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"^!counter\s+0x([0-9a-fA-F]+)", st, re.M):
            used_counters.add(int(m.group(1), 16))
        for m in re.finditer(r"^!setname\s+0x([0-9a-fA-F]+)", st, re.M):
            v = int(m.group(1), 16)
            used_setcodes.add(v)
            used_setcodes.add(v & 0xFFF)
        for m in re.finditer(r"^!system\s+(\d+)", st, re.M):
            used_sys.add(int(m.group(1)))

    seen_codes: set[int] = set()
    for card in manifest.get("cards", []):
        code = int(card["passcode"])
        if code in seen_codes:
            errors.append(f"Duplicate manifest passcode: {code}")
        seen_codes.add(code)
        if code in used_ids:
            errors.append(f"Passcode collision with BabelCDB: {code} ({card['name']})")

    consts = manifest["constants"]
    setcode_checks = [
        ("setcode_apocalyptic", consts["setcode_apocalyptic_hex"]),
        ("setcode_mantle", consts["setcode_mantle_hex"]),
    ]
    if "setcode_undying_hex" in consts:
        setcode_checks.append(("setcode_undying", consts["setcode_undying_hex"]))
    if "setcode_transcendent_hex" in consts:
        setcode_checks.append(("setcode_transcendent", consts["setcode_transcendent_hex"]))
    for label, sc_hex in setcode_checks:
        val = int(sc_hex, 16)
        if val in used_setcodes or (val & 0xFFF) in used_setcodes:
            errors.append(f"Setcode collision for {label}: {sc_hex}")

    race_val = int(consts["race_celestial_hex"], 16)
    if race_val <= 0 or (race_val & (race_val - 1)) != 0:
        errors.append(f"RACE_CELESTIAL must be a single power-of-two bit: {consts['race_celestial_hex']}")
    else:
        bit = race_val.bit_length() - 1
        if bit in used_race_bits:
            errors.append(f"RACE_CELESTIAL bit {bit} collides with BabelCDB/CardScripts")
        sys_id = int(consts["race_celestial_system_id"])
        expected_sys = (2500 - 30) + bit if bit >= 30 else 1020 + bit
        if sys_id != expected_sys:
            errors.append(f"RACE_CELESTIAL system id {sys_id} != expected {expected_sys} for bit {bit}")
        if sys_id in used_sys:
            errors.append(f"RACE_CELESTIAL system id {sys_id} collides with strings.conf")

    ctr_val = int(consts["counter_plague_hex"], 16)
    if ctr_val <= 0x1000:
        errors.append(f"COUNTER_PLAGUE must be global (> 0x1000): {consts['counter_plague_hex']}")
    if ctr_val in used_counters or (ctr_val & 0xFFF) in used_counters:
        errors.append(f"COUNTER_PLAGUE collision: {consts['counter_plague_hex']}")

    return errors
