#!/usr/bin/env python3
"""Deterministic EDOPro-native ROES pack publisher (Pack Schema v2)."""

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
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from studio.core.crypto_tofu import ed25519_keygen, hex_to_bytes, sign_pack_descriptor
from studio.core.schemas import (
    ART_FALLBACK_MODES,
    ART_PRIVACY_MODES,
    PACK_SCHEMA_VERSION,
    validate_block_descriptor,
    validate_mechanics_descriptor,
    validate_pack_descriptor,
)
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


def _resolve_creator_keypair(
    creator_keypair: dict[str, Any] | Path | str,
) -> tuple[str, str]:
    """Extract (private_key_hex, public_key_hex) from a dict or JSON file path."""
    if isinstance(creator_keypair, (str, Path)):
        kp_path = Path(creator_keypair)
        loaded = json.loads(kp_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"creator_keypair file must contain a JSON object: {kp_path}")
        kp = loaded
    elif isinstance(creator_keypair, dict):
        kp = creator_keypair
    else:
        raise TypeError("creator_keypair must be a dict or path to a keypair JSON file")

    priv_hex = str(kp.get("private_key", "")).strip().lower()
    if not priv_hex:
        raise ValueError("creator_keypair must include 'private_key'")
    pub_hex = str(kp.get("public_key", "")).strip().lower()
    if not pub_hex:
        _, pub_bytes = ed25519_keygen(hex_to_bytes(priv_hex, expected_len=32))
        pub_hex = pub_bytes.hex()
    return priv_hex, pub_hex


def build_pack_entries(
    root: Path = ROOT,
    include_pics_dir: Path | None = None,
    pic_url_template: str | None = None,
    art_revision: int = 1,
    art_substantive: bool | None = None,
    art_privacy: str = "public",
    art_fallback_mode: str = "procedural",
    creator_keypair: dict[str, Any] | Path | str | None = None,
) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """Collect EDOPro-native GitRepo layout entries and Pack Schema v2 metadata."""
    if isinstance(art_revision, bool) or not isinstance(art_revision, int) or art_revision < 0:
        raise ValueError(f"art_revision must be a non-negative integer, got {art_revision!r}")
    if art_privacy not in ART_PRIVACY_MODES:
        raise ValueError(f"art_privacy must be one of {ART_PRIVACY_MODES}, got {art_privacy!r}")
    if art_fallback_mode not in ART_FALLBACK_MODES:
        raise ValueError(
            f"art_fallback_mode must be one of {ART_FALLBACK_MODES}, got {art_fallback_mode!r}"
        )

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

    blocks_meta: list[dict[str, Any]] = []
    blocks_dir = root / "blocks"
    if blocks_dir.is_dir():
        for blk_path in sorted(blocks_dir.glob("*.block.json")):
            raw_blk = blk_path.read_bytes()
            parsed_blk = json.loads(raw_blk.decode("utf-8"))
            blk_errs = validate_block_descriptor(parsed_blk)
            if blk_errs:
                raise ValueError(f"Invalid block descriptor {blk_path.name}: {'; '.join(blk_errs)}")
            gameplay_entries[f"blocks/{blk_path.name}"] = raw_blk
            blocks_meta.append(parsed_blk)

    mechanics_meta: dict[str, Any] | None = None
    mechanics_path = root / "mechanics.json"
    if mechanics_path.is_file():
        raw_mech = mechanics_path.read_bytes()
        parsed_mech = json.loads(raw_mech.decode("utf-8"))
        mech_errs = validate_mechanics_descriptor(parsed_mech)
        if mech_errs:
            raise ValueError(f"Invalid mechanics.json: {'; '.join(mech_errs)}")
        gameplay_entries["mechanics.json"] = raw_mech
        mechanics_meta = parsed_mech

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
            for ext in (".png", ".jpg", ".jpeg"):
                pic_path = include_pics_dir / f"{passcode}{ext}"
                if pic_path.is_file():
                    rel_pic = f"pics/{pic_path.name}"
                    pic_bytes = pic_path.read_bytes()
                    art_entries[rel_pic] = pic_bytes
                    art_hashes[rel_pic] = _sha256_bytes(pic_bytes)

    sorted_art_hashes = dict(sorted(art_hashes.items()))
    art_sha256 = _sha256_bytes(json.dumps(sorted_art_hashes, sort_keys=True).encode("utf-8"))
    resolved_art_substantive = (
        bool(art_substantive) if art_substantive is not None else bool(sorted_art_hashes)
    )

    pack_desc: dict[str, Any] = {
        "schema_version": PACK_SCHEMA_VERSION,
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
        "art_files": sorted_art_hashes,
        "art_sha256": art_sha256,
        "art_revision": int(art_revision),
        "art_substantive": resolved_art_substantive,
        "art_privacy": art_privacy,
        "art_fallback_mode": art_fallback_mode,
    }
    if pic_url_template:
        pack_desc["pic_url_template"] = pic_url_template
    if blocks_meta:
        pack_desc["blocks"] = blocks_meta
    if mechanics_meta is not None:
        pack_desc["mechanics"] = mechanics_meta

    if creator_keypair is not None:
        priv_hex, pub_hex = _resolve_creator_keypair(creator_keypair)
        pack_desc = sign_pack_descriptor(pack_desc, priv_hex, pub_hex)

    desc_errs = validate_pack_descriptor(pack_desc)
    if desc_errs:
        raise ValueError(f"Generated pack.json failed schema validation: {'; '.join(desc_errs)}")

    all_entries: dict[str, bytes] = {}
    all_entries.update(gameplay_entries)
    all_entries.update(art_entries)
    all_entries["pack.json"] = (
        json.dumps(pack_desc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    sorted_entries = sorted(all_entries.items(), key=lambda kv: kv[0])
    return pack_desc, sorted_entries


def publish_pack(
    root: Path = ROOT,
    out_dir: Path | None = None,
    include_pics_dir: Path | None = None,
    pic_url_template: str | None = None,
    art_revision: int = 1,
    art_substantive: bool | None = None,
    art_privacy: str = "public",
    art_fallback_mode: str = "procedural",
    creator_keypair: dict[str, Any] | Path | str | None = None,
) -> dict[str, Any]:
    """Stage an EDOPro-native pack directory, pack.json, and deterministic tarball."""
    target_dir = out_dir or (root / "build" / "pack")
    target_dir.mkdir(parents=True, exist_ok=True)

    pack_desc, entries = build_pack_entries(
        root,
        include_pics_dir=include_pics_dir,
        pic_url_template=pic_url_template,
        art_revision=art_revision,
        art_substantive=art_substantive,
        art_privacy=art_privacy,
        art_fallback_mode=art_fallback_mode,
        creator_keypair=creator_keypair,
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
        "schema_version": pack_desc["schema_version"],
        "creator_id": creator_id,
        "pack_id": pack_id,
        "pack_dir": stage_dir.as_posix(),
        "pack_json_path": pack_json_path.as_posix(),
        "archive_path": archive_path.as_posix(),
        "sha256_path": sha_path.as_posix(),
        "archive_sha256": archive_sha,
        "compat_sha256": pack_desc["compat_sha256"],
        "art_sha256": pack_desc["art_sha256"],
        "signed": "signature" in pack_desc,
        "file_count": len(entries),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish deterministic ROES EDOPro-native pack")
    parser.add_argument("--root", type=Path, default=ROOT, help="Project root containing data/ and build/")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (defaults to <root>/build/pack)")
    parser.add_argument("--include-pics", type=Path, default=None, help="Optional directory of {passcode}.{png,jpg} art")
    parser.add_argument("--pic-url", type=str, default=None, help="Optional pic_url_template metadata string")
    parser.add_argument("--art-revision", type=int, default=1, help="Monotonic art revision counter (default: 1)")
    parser.add_argument(
        "--art-substantive",
        action="store_true",
        default=None,
        help="Mark art update as substantive (defaults to true when pics are included)",
    )
    parser.add_argument(
        "--art-privacy",
        choices=ART_PRIVACY_MODES,
        default="public",
        help="Artwork privacy mode (default: public)",
    )
    parser.add_argument(
        "--art-fallback-mode",
        choices=ART_FALLBACK_MODES,
        default="procedural",
        help="Artwork fallback mode (default: procedural)",
    )
    parser.add_argument(
        "--keypair",
        type=Path,
        default=None,
        help="Optional creator Ed25519 keypair JSON file for signing pack.json",
    )
    args = parser.parse_args(argv)

    info = publish_pack(
        root=args.root,
        out_dir=args.out_dir,
        include_pics_dir=args.include_pics,
        pic_url_template=args.pic_url,
        art_revision=args.art_revision,
        art_substantive=args.art_substantive,
        art_privacy=args.art_privacy,
        art_fallback_mode=args.art_fallback_mode,
        creator_keypair=args.keypair,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
