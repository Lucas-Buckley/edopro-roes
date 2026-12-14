#!/usr/bin/env python3
"""Deterministic SQLite CDB, strings.conf, and lflist.conf compiler for ROES."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import manifest_check

SCHEMA_SQL = """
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


def encode_level(card: dict[str, Any]) -> int:
    lvl = int(card["level"]) & 0xFF
    lscale = card.get("lscale")
    rscale = card.get("rscale")
    if lscale is not None and rscale is not None:
        lvl |= ((int(rscale) & 0xFF) << 16) | ((int(lscale) & 0xFF) << 24)
    return lvl


def format_attribution_footer(card: dict[str, Any], creator: dict[str, Any] | None = None) -> str:
    """Format a Card Info footer displaying the creator ID, pack ID, and source URL."""
    base = dict(creator or {})
    override = card.get("creator")
    if isinstance(override, dict):
        base.update({k: v for k, v in override.items() if v})

    creator_id = (base.get("creator_id") or "").strip()
    pack_id = (base.get("pack_id") or "").strip()
    source_url = (base.get("source_url") or "").strip()

    lines: list[str] = []
    if creator_id:
        header = f"[Creator: {creator_id}"
        if pack_id:
            header += f" | Pack: {pack_id}"
        header += "]"
        lines.append(header)
    if source_url:
        lines.append(f"[Source: {source_url}]")
    return "\r\n".join(lines)


def format_desc(card: dict[str, Any], creator: dict[str, Any] | None = None) -> str:
    label = card.get("custom_type_label")
    prefix = f"{label}\r\n" if label else ""
    if "pendulum_effect" in card and "monster_effect" in card:
        p = card["pendulum_effect"].replace("\n", "\r\n")
        m = card["monster_effect"].replace("\n", "\r\n")
        body = f"{prefix}[ Pendulum Effect ]\r\n{p}\r\n----------------------------------------\r\n[ Monster Effect ]\r\n{m}"
    else:
        body = prefix + card["effect_text"].replace("\n", "\r\n")
    footer = format_attribution_footer(card, creator)
    if footer:
        return f"{body}\r\n\r\n{footer}"
    return body


def stamp_cdb_attribution(
    cdb_path: Path,
    creator_id: str,
    pack_id: str | None = None,
    source_url: str | None = None,
) -> int:
    """Append creator/source attribution to any unattributed card rows in an existing CDB."""
    footer = format_attribution_footer(
        {},
        {
            "creator_id": creator_id,
            "pack_id": pack_id or "",
            "source_url": source_url or "",
        },
    )
    if not footer:
        return 0

    updated = 0
    conn = sqlite3.connect(cdb_path)
    try:
        rows = conn.execute("SELECT id, desc FROM texts ORDER BY id").fetchall()
        for cid, raw_desc in rows:
            desc = raw_desc or ""
            has_creator = "[Creator:" in desc
            has_source = (not source_url) or ("[Source:" in desc)
            if has_creator and has_source:
                continue
            new_desc = f"{desc}\r\n\r\n{footer}" if desc else footer
            conn.execute("UPDATE texts SET desc = ? WHERE id = ?", (new_desc, cid))
            updated += 1
        if updated:
            conn.commit()
    finally:
        conn.close()
    return updated


def build_cdb(manifest: dict[str, Any], out_cdb: Path) -> str:
    out_cdb.parent.mkdir(parents=True, exist_ok=True)
    if out_cdb.exists():
        out_cdb.unlink()

    conn = sqlite3.connect(out_cdb)
    try:
        conn.execute("PRAGMA journal_mode = DELETE;")
        conn.execute("PRAGMA page_size = 4096;")
        conn.executescript(SCHEMA_SQL)

        creator = manifest.get("creator")
        cards = sorted(manifest["cards"], key=lambda c: int(c["passcode"]))
        for card in cards:
            conn.execute(
                "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(card["passcode"]),
                    int(card["ot"]),
                    int(card["alias"]),
                    int(card["setcode"]),
                    int(card["type"]),
                    int(card["atk"]),
                    int(card["def"]),
                    encode_level(card),
                    int(card["race"]),
                    int(card["attribute"]),
                    int(card["category"]),
                ),
            )
            strs = card.get("strings", [""] * 16)
            strs = (list(strs) + [""] * 16)[:16]
            conn.execute(
                "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
                "str9, str10, str11, str12, str13, str14, str15, str16) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(card["passcode"]), card["name"], format_desc(card, creator), *strs),
            )
        conn.commit()
    finally:
        conn.close()

    return hashlib.sha256(out_cdb.read_bytes()).hexdigest()


def build_strings_conf(manifest: dict[str, Any], out_path: Path) -> None:
    consts = manifest["constants"]
    lines = [
        "# Rocks of the Eternal Shore (ROES) custom strings",
        f"!system {consts['race_celestial_system_id']} Celestial",
        f"!setname {consts['setcode_apocalyptic_hex']} Apocalyptic",
        f"!setname {consts['setcode_mantle_hex']} Mantle",
    ]
    if "setcode_undying_hex" in consts:
        lines.append(f"!setname {consts['setcode_undying_hex']} Undying")
    if "setcode_transcendent_hex" in consts:
        lines.append(f"!setname {consts['setcode_transcendent_hex']} Transcendent")
    lines.extend([
        f"!counter {consts['counter_plague_hex']} Plague Counter",
        "",
    ])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def build_lflist_conf(manifest: dict[str, Any], out_path: Path) -> None:
    lines = [
        "#[ROES Playtest]",
        "!ROES Playtest",
        "# Custom ROES per-player limits (standard cards remain unrestricted)",
    ]
    for card in sorted(manifest["cards"], key=lambda c: int(c["passcode"])):
        lines.append(f"{card['passcode']} {card['limit']} --{card['name']}")
    lines.append("")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def build_all(root: Path = ROOT) -> dict[str, Any]:
    manifest = json.loads((root / "data" / "roes_manifest.json").read_text(encoding="utf-8"))
    vendor_dir = root / "vendor"
    if (vendor_dir / "BabelCDB").is_dir():
        errors = manifest_check.check_collisions(manifest, vendor_dir)
        if errors:
            raise RuntimeError(f"Collision errors detected: {errors}")

    build_dir = root / "build"
    cdb_path = build_dir / "roes.cdb"
    strings_path = build_dir / "strings.conf"
    lflist_path = build_dir / "lflist.conf"

    cdb_sha = build_cdb(manifest, cdb_path)
    build_strings_conf(manifest, strings_path)
    build_lflist_conf(manifest, lflist_path)

    return {
        "cdb_path": cdb_path.relative_to(root).as_posix(),
        "cdb_sha256": cdb_sha,
        "strings_path": strings_path.relative_to(root).as_posix(),
        "lflist_path": lflist_path.relative_to(root).as_posix(),
    }


def stage_dev_profile(root: Path, dev_dir: Path) -> None:
    exp_dir = dev_dir / "expansions"
    exp_script_dir = exp_dir / "script"
    lflist_dir = dev_dir / "lflists"
    exp_dir.mkdir(parents=True, exist_ok=True)
    exp_script_dir.mkdir(parents=True, exist_ok=True)
    lflist_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(root / "build" / "roes.cdb", exp_dir / "roes.cdb")
    shutil.copy2(root / "build" / "strings.conf", exp_dir / "strings.conf")
    shutil.copy2(root / "build" / "lflist.conf", lflist_dir / "roes.lflist.conf")

    for lua_file in (root / "scripts").glob("*.lua"):
        shutil.copy2(lua_file, exp_script_dir / lua_file.name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build deterministic ROES CDB and configs")
    parser.add_argument("--stage-dev", action="store_true", help="Also stage into local/edopro-dev")
    args = parser.parse_args(argv)
    info = build_all(ROOT)
    if args.stage_dev and (ROOT / "local" / "edopro-dev").is_dir():
        stage_dev_profile(ROOT, ROOT / "local" / "edopro-dev")
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
