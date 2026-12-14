#!/usr/bin/env python3
"""YDK deck validator for Rocks of the Eternal Shore (ROES)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXTRA_TYPE_MASK = 0x40 | 0x2000 | 0x800000 | 0x4000000  # Fusion | Synchro | Xyz | Link


def parse_ydk(path: Path) -> dict[str, list[int]]:
    sections: dict[str, list[int]] = {"main": [], "extra": [], "side": []}
    cur: str | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#created"):
            continue
        if line == "#main":
            cur = "main"
            continue
        if line == "#extra":
            cur = "extra"
            continue
        if line == "!side":
            cur = "side"
            continue
        if line.startswith("#") or line.startswith("!"):
            continue
        if cur is None:
            raise ValueError(f"{path}: card line '{line}' before section header (#main/#extra/!side)")
        try:
            code = int(line)
        except ValueError as exc:
            raise ValueError(f"{path}: invalid non-integer passcode '{line}'") from exc
        sections[cur].append(code)
    return sections


def _load_cdb_types(cdb_path: Path) -> dict[int, int]:
    if not cdb_path.is_file():
        return {}
    conn = sqlite3.connect(cdb_path)
    try:
        return {int(row[0]): int(row[1]) for row in conn.execute("SELECT id, type FROM datas")}
    finally:
        conn.close()


def validate_deck(path: Path, root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    try:
        sections = parse_ydk(path)
    except ValueError as exc:
        return [str(exc)]

    main_c, extra_c, side_c = sections["main"], sections["extra"], sections["side"]
    if not (40 <= len(main_c) <= 60):
        errors.append(f"Main Deck must contain 40-60 cards (found {len(main_c)})")
    if len(extra_c) > 15:
        errors.append(f"Extra Deck must contain at most 15 cards (found {len(extra_c)})")
    if len(side_c) > 15:
        errors.append(f"Side Deck must contain at most 15 cards (found {len(side_c)})")

    manifest = json.loads((root / "data" / "roes_manifest.json").read_text(encoding="utf-8"))
    roes_cards = {int(c["passcode"]): c for c in manifest["cards"]}
    cdb_types = _load_cdb_types(root / "vendor" / "BabelCDB" / "cards.cdb")
    cdb_types.update({code: int(c["type"]) for code, c in roes_cards.items()})
    has_full_cdb = (root / "vendor" / "BabelCDB" / "cards.cdb").is_file()

    counts: dict[int, int] = {}
    for code in main_c + extra_c + side_c:
        counts[code] = counts.get(code, 0) + 1

    for code, cnt in sorted(counts.items()):
        if has_full_cdb and code not in cdb_types:
            errors.append(f"Unknown card passcode: {code}")
        roes_entry = roes_cards.get(code)
        max_copies = int(roes_entry["limit"]) if roes_entry else 3
        if cnt > max_copies:
            name = roes_entry["name"] if roes_entry else str(code)
            errors.append(f"Card '{name}' ({code}) exceeds copy limit {max_copies} (found {cnt})")

    for code in main_c:
        ctype = cdb_types.get(code)
        if ctype is not None and (ctype & EXTRA_TYPE_MASK) != 0 and (ctype & 0x1000000) == 0:
            errors.append(f"Extra Deck monster {code} cannot be placed in Main Deck")

    for code in extra_c:
        ctype = cdb_types.get(code)
        if ctype is not None and (ctype & EXTRA_TYPE_MASK) == 0:
            errors.append(f"Non-Extra Deck card {code} cannot be placed in Extra Deck")

    return errors


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("Usage: validate_deck.py <deck.ydk> [<deck2.ydk> ...]", file=sys.stderr)
        return 2
    failed = False
    results: dict[str, Any] = {}
    for raw in args:
        p = Path(raw)
        errs = validate_deck(p, ROOT)
        results[p.as_posix()] = {"valid": len(errs) == 0, "errors": errs}
        if errs:
            failed = True
    print(json.dumps(results, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
