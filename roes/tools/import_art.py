#!/usr/bin/env python3
"""Optional local art importer and text-only PNG placeholder generator."""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def generate_placeholder_png(dest: Path, card: dict[str, Any], width: int = 177, height: int = 254) -> None:
    """Write a valid deterministic single-color RGBA PNG placeholder without external deps."""
    # Distinct subtle tint per card type (Monster / Pendulum / Field / Normal / Equip)
    ctype = int(card["type"])
    if ctype & 0x1000000:  # Pendulum
        rgb = (42, 118, 108)
    elif ctype & 0x1:  # Monster
        rgb = (146, 98, 56)
    elif ctype & 0x80000:  # Field Spell
        rgb = (36, 122, 92)
    else:
        rgb = (29, 130, 118)

    border = (26, 26, 30)
    row_border = b"\x00" + bytes(border) * width
    row_fill = b"\x00" + bytes(border) * 6 + bytes(rgb) * (width - 12) + bytes(border) * 6
    raw = bytearray()
    for y in range(height):
        if y < 6 or y >= height - 6:
            raw.extend(row_border)
        else:
            raw.extend(row_fill)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(png_bytes)


def build_art_mapping(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    mapping: dict[str, dict[str, Any]] = {}
    for card in manifest["cards"]:
        fname = card["art_filename"]
        if fname in mapping:
            raise ValueError(f"Duplicate art filename in manifest: {fname}")
        mapping[fname] = card
    # Explicit invariant check for 7 vs 8 per specification
    if mapping.get("Image (7).png", {}).get("name") != "Apocalyptic Mantle of Famine":
        raise ValueError("Art mapping invariant violated: Image (7).png must map to Apocalyptic Mantle of Famine")
    if mapping.get("Image (8).png", {}).get("name") != "Apocalyptic Mantle of Pestilence":
        raise ValueError("Art mapping invariant violated: Image (8).png must map to Apocalyptic Mantle of Pestilence")
    return mapping


def import_or_placeholder(
    manifest: dict[str, Any],
    source_dir: Path | None,
    out_dir: Path,
    placeholders: bool = True,
) -> list[dict[str, Any]]:
    mapping = build_art_mapping(manifest)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for fname, card in mapping.items():
        dest = out_dir / f"{card['passcode']}.png"
        src = (source_dir / fname) if source_dir is not None else None
        if src is not None and src.is_file():
            shutil.copy2(src, dest)
            mode = "imported"
        elif placeholders:
            generate_placeholder_png(dest, card)
            mode = "placeholder"
        else:
            mode = "skipped"
        results.append(
            {
                "set_id": card["set_id"],
                "name": card["name"],
                "passcode": card["passcode"],
                "source_filename": fname,
                "mode": mode,
            }
        )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Optional local card art importer for ROES")
    parser.add_argument("--manifest", default="data/roes_manifest.json")
    parser.add_argument("--source-dir", default=None, help="Optional local directory containing Image (1).png..Image (9).png")
    parser.add_argument("--out-dir", default="build/pics")
    parser.add_argument("--no-placeholders", action="store_true", help="Skip missing art instead of generating placeholders")
    args = parser.parse_args(argv)

    manifest = json.loads((ROOT / args.manifest).read_text(encoding="utf-8"))
    src = Path(args.source_dir).expanduser().resolve() if args.source_dir else None
    out = (ROOT / args.out_dir).resolve()
    res = import_or_placeholder(manifest, src, out, placeholders=not args.no_placeholders)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
