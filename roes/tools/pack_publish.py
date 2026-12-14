#!/usr/bin/env python3
"""Deterministic EDOPro-native ROES pack publisher (Pack Schema v1)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import build_cdb


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _extract_setcodes(manifest: dict[str, Any]) -> list[int]:
    codes: set[int] = set()
    for card in manifest.get("cards", []):
        raw = int(card.get("setcode", 0))
        for shift in (0, 16, 32, 48):
            chunk = (raw >> shift) & 0xFFFF
            if chunk:
                codes.add(chunk)
    consts = manifest.get("constants", {})
    for key, val in consts.items():
        if key.startswith("setcode_") and key.endswith("_hex"):
            parsed = int(str(val), 16) & 0xFFFF
            if parsed:
                codes.add(parsed)
    return sorted(codes)


def _extract_race_bits(manifest: dict[str, Any]) -> list[int]:
    bits: set[int] = set()
    consts = manifest.get("constants", {})
    for key, val in consts.items():
        if key.startswith("race_") and key.endswith("_bit"):
            bit = int(val)
            if bit >= 30:
                bits.add(bit)
    for card in manifest.get("cards", []):
        race = int(card.get("race", 0))
        for bit in range(30, 64):
            if (race >> bit) & 1:
                bits.add(bit)
    return sorted(bits)


def _extract_system_ids(manifest: dict[str, Any]) -> list[int]:
    consts = manifest.get("constants", {})
    ids = {
        int(val)
        for key, val in consts.items()
        if key.endswith("_system_id")
    }
    return sorted(ids)


def _extract_counters(manifest: dict[str, Any]) -> list[int]:
    consts = manifest.get("constants", {})
    counters = {
        int(str(val), 16)
        for key, val in consts.items()
        if key.startswith("counter_") and key.endswith("_hex")
    }
    return sorted(counters)


def build_pack_entries(
    root: Path = ROOT,
    include_pics_dir: Path | None = None,
    pic_url_template: str | None = None,
) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """Collect EDOPro-native GitRepo layout entries and Pack Schema v1 metadata."""
    build_dir = root / "build"
    if (
        not (build_dir / "roes.cdb").is_file()
        or not (build_dir / "strings.conf").is_file()
        or not (build_dir / "lflist.conf").is_file()
    ):
        build_cdb.build_all(root)

    manifest = json.loads((root / "data" / "roes_manifest.json").read_text(encoding="utf-8"))
    creator = manifest["creator"]
    cards = manifest.get("cards", [])

    gameplay_entries: dict[str, bytes] = {
        "roes.cdb": (build_dir / "roes.cdb").read_bytes(),
        "strings.conf": (build_dir / "strings.conf").read_bytes(),
        "lflists/roes.lflist.conf": (build_dir / "lflist.conf").read_bytes(),
    }

    scripts_dir = root / "scripts"
    if scripts_dir.is_dir():
        for lua_path in sorted(scripts_dir.glob("*.lua")):
            gameplay_entries[f"script/{lua_path.name}"] = lua_path.read_bytes()

    decks_dir = root / "data" / "decks"
    if decks_dir.is_dir():
        for ydk_path in sorted(decks_dir.glob("*.ydk")):
            gameplay_entries[f"decks/{ydk_path.name}"] = ydk_path.read_bytes()

    passcodes = sorted(int(c["passcode"]) for c in cards)
    setcodes = _extract_setcodes(manifest)
    race_bits = _extract_race_bits(manifest)
    system_ids = _extract_system_ids(manifest)
    counters = _extract_counters(manifest)

    file_hashes = {k: _sha256_bytes(v) for k, v in sorted(gameplay_entries.items())}
    compat_sha256 = _sha256_bytes(json.dumps(file_hashes, sort_keys=True).encode("utf-8"))

    art_entries: dict[str, bytes] = {}
    art_hashes: dict[str, str] = {}
    if include_pics_dir is not None and include_pics_dir.is_dir():
        for passcode in passcodes:
            for ext in (".png", ".jpg"):
                pic_path = include_pics_dir / f"{passcode}{ext}"
                if pic_path.is_file():
                    rel_pic = f"pics/{pic_path.name}"
                    pic_bytes = pic_path.read_bytes()
                    art_entries[rel_pic] = pic_bytes
                    art_hashes[rel_pic] = _sha256_bytes(pic_bytes)

    pack_desc: dict[str, Any] = {
        "schema_version": 1,
        "creator_id": creator["creator_id"],
        "display_name": creator.get("display_name", creator["creator_id"]),
        "pack_id": creator["pack_id"],
        "pack_version": creator.get("pack_version", "1.0.0"),
        "set_code": manifest.get("set_code", ""),
        "set_title": manifest.get("set_title", ""),
        "source_url": creator["source_url"],
        "compat_sha256": compat_sha256,
        "passcodes": passcodes,
        "setcodes": setcodes,
        "race_bits": race_bits,
        "system_ids": system_ids,
        "counters": counters,
        "files": file_hashes,
    }
    if pic_url_template:
        pack_desc["pic_url_template"] = pic_url_template
    if art_hashes:
        pack_desc["art_files"] = dict(sorted(art_hashes.items()))

    all_entries: dict[str, bytes] = {}
    all_entries.update(gameplay_entries)
    all_entries.update(art_entries)
    all_entries["pack.json"] = (json.dumps(pack_desc, indent=2, sort_keys=True) + "\n").encode("utf-8")

    sorted_entries = sorted(all_entries.items(), key=lambda kv: kv[0])
    return pack_desc, sorted_entries


def publish_pack(
    root: Path = ROOT,
    out_dir: Path | None = None,
    include_pics_dir: Path | None = None,
    pic_url_template: str | None = None,
) -> dict[str, Any]:
    """Stage an EDOPro-native pack directory, pack.json, and deterministic tarball."""
    target_dir = out_dir or (root / "build" / "pack")
    target_dir.mkdir(parents=True, exist_ok=True)

    pack_desc, entries = build_pack_entries(
        root,
        include_pics_dir=include_pics_dir,
        pic_url_template=pic_url_template,
    )
    creator_id = pack_desc["creator_id"]
    pack_id = pack_desc["pack_id"]

    stage_dir = target_dir / "pack"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    for rel_path, payload in entries:
        dest = stage_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)

    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for arcname, payload in entries:
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(payload)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(payload))

    gz_bytes = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_bytes, mtime=0) as gf:
        gf.write(raw_tar.getvalue())

    archive_bytes = gz_bytes.getvalue()
    archive_path = target_dir / f"{creator_id}__{pack_id}-pack.tar.gz"
    archive_path.write_bytes(archive_bytes)
    archive_sha = _sha256_bytes(archive_bytes)

    sha_path = target_dir / f"{creator_id}__{pack_id}-pack.sha256"
    sha_path.write_text(f"{archive_sha}  {archive_path.name}\n", encoding="utf-8")

    pack_json_path = target_dir / "pack.json"
    pack_json_path.write_bytes(dict(entries)["pack.json"])

    return {
        "creator_id": creator_id,
        "pack_id": pack_id,
        "pack_dir": stage_dir.as_posix(),
        "pack_json_path": pack_json_path.as_posix(),
        "archive_path": archive_path.as_posix(),
        "sha256_path": sha_path.as_posix(),
        "archive_sha256": archive_sha,
        "compat_sha256": pack_desc["compat_sha256"],
        "file_count": len(entries),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish deterministic ROES EDOPro-native pack")
    parser.add_argument("--root", type=Path, default=ROOT, help="Project root containing data/ and build/")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (defaults to <root>/build/pack)")
    parser.add_argument("--include-pics", type=Path, default=None, help="Optional directory of {passcode}.{png,jpg} art")
    parser.add_argument("--pic-url", type=str, default=None, help="Optional pic_url_template metadata string")
    args = parser.parse_args(argv)

    info = publish_pack(
        root=args.root,
        out_dir=args.out_dir,
        include_pics_dir=args.include_pics,
        pic_url_template=args.pic_url,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
