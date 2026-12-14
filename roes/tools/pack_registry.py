#!/usr/bin/env python3
"""Registry, namespace derivation, and cross-pack collision checks for ROES packs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

PACK_SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
CUSTOM_PASSCODE_MIN = 990000000
CUSTOM_PASSCODE_MAX = 999999999
NAMESPACE_BLOCK_SIZE = 10000

_TOTAL_NAMESPACE_BLOCKS = 1000
_RESERVED_LUCAS_CREATOR = "lucas-buckley"
_RESERVED_LUCAS_BLOCK = 40
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ALLOWED_URL_SCHEMES = {"http", "https", "file"}


def normalize_id(raw: str) -> str:
    """Normalize an identifier into lowercase slug form."""
    text = raw.strip().lower()
    text = re.sub(r"[\s./\\]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    return text.strip("_-")


def validate_id(value: str, field_name: str) -> list[str]:
    """Validate that a field is a non-empty string matching ID_RE."""
    if not isinstance(value, str) or not value:
        return [f"{field_name} must be a non-empty string"]
    if not ID_RE.match(value):
        return [
            f"{field_name} {value!r} must match {ID_RE.pattern}"
        ]
    return []


def pack_key(creator_id: str, pack_id: str) -> str:
    """Return the canonical pack key '<creator_id>/<pack_id>'."""
    return f"{creator_id}/{pack_id}"


def pack_dir_name(creator_id: str, pack_id: str) -> str:
    """Return the filesystem directory name '<creator_id>__<pack_id>'."""
    return f"{creator_id}__{pack_id}"


def derive_creator_namespace(creator_id: str) -> dict[str, int]:
    """Derive a deterministic 10,000-passcode block within 990000000..999999999."""
    norm = normalize_id(creator_id)
    if not norm:
        raise ValueError("creator_id cannot be empty after normalization")

    if norm == _RESERVED_LUCAS_CREATOR:
        idx = _RESERVED_LUCAS_BLOCK
    else:
        digest = hashlib.sha256(norm.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:8], "big") % (_TOTAL_NAMESPACE_BLOCKS - 1)
        if idx >= _RESERVED_LUCAS_BLOCK:
            idx += 1

    start = CUSTOM_PASSCODE_MIN + idx * NAMESPACE_BLOCK_SIZE
    end = CUSTOM_PASSCODE_MIN + (idx + 1) * NAMESPACE_BLOCK_SIZE - 1
    return {
        "block_index": idx,
        "start": start,
        "end": end,
        "size": NAMESPACE_BLOCK_SIZE,
    }


def _parse_int_or_hex(value: Any) -> int | None:
    """Parse an integer or decimal/0x-prefixed hex string, rejecting booleans."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if text.lower().startswith(("0x", "-0x")):
                return int(text, 16)
            return int(text, 10)
        except ValueError:
            return None
    return None


def _is_valid_source_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or any(ch in stripped for ch in ("\r", "\n")):
        return False
    if "://" in stripped:
        scheme, _, rest = stripped.partition("://")
        return scheme.lower() in _ALLOWED_URL_SCHEMES and bool(rest)
    return True


def _is_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if value.startswith(("/", "\\")):
        return False
    parts = Path(value).parts
    return bool(parts) and ".." not in parts and not Path(value).is_absolute()


def validate_pack_descriptor(desc: dict[str, Any]) -> list[str]:
    """Validate a pack.json descriptor dictionary and return error messages."""
    if not isinstance(desc, dict):
        return ["Pack descriptor must be a JSON object"]

    errors: list[str] = []

    schema_version = desc.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != PACK_SCHEMA_VERSION:
        errors.append(
            f"schema_version must equal {PACK_SCHEMA_VERSION}, got {schema_version!r}"
        )

    errors.extend(validate_id(desc.get("creator_id", ""), "creator_id"))
    errors.extend(validate_id(desc.get("pack_id", ""), "pack_id"))

    pack_version = desc.get("pack_version")
    if not isinstance(pack_version, str) or not pack_version.strip():
        errors.append("pack_version must be a non-empty string")

    if not _is_valid_source_url(desc.get("source_url")):
        errors.append(
            "source_url must be a non-empty http://, https://, file:// URL, or local path"
        )

    compat_sha = desc.get("compat_sha256")
    if not isinstance(compat_sha, str) or not _SHA256_RE.match(compat_sha):
        errors.append("compat_sha256 must be a 64-character hex SHA-256 string")

    pic_template = desc.get("pic_url_template")
    if pic_template:
        if not isinstance(pic_template, str) or "{}" not in pic_template:
            errors.append(
                "pic_url_template must be a string containing '{}' placeholder"
            )

    for int_list_field in ("passcodes", "system_ids"):
        items = desc.get(int_list_field)
        if not isinstance(items, list):
            errors.append(f"{int_list_field} must be a list of integers")
            continue
        for idx, item in enumerate(items):
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                errors.append(
                    f"{int_list_field}[{idx}] must be a non-negative integer, got {item!r}"
                )

    for hex_list_field in ("setcodes", "counters"):
        items = desc.get(hex_list_field)
        if not isinstance(items, list):
            errors.append(f"{hex_list_field} must be a list of integers or hex strings")
            continue
        for idx, item in enumerate(items):
            parsed = _parse_int_or_hex(item)
            if parsed is None or parsed < 0:
                errors.append(
                    f"{hex_list_field}[{idx}] must be a non-negative int or hex string, got {item!r}"
                )

    race_bits = desc.get("race_bits")
    if not isinstance(race_bits, list):
        errors.append("race_bits must be a list of integers in 0..63")
    else:
        for idx, bit in enumerate(race_bits):
            if isinstance(bit, bool) or not isinstance(bit, int) or not (0 <= bit <= 63):
                errors.append(
                    f"race_bits[{idx}] must be an integer in 0..63, got {bit!r}"
                )

    files = desc.get("files")
    if not isinstance(files, dict):
        errors.append("files must be an object mapping relative paths to SHA-256 hex strings")
    else:
        for rel_path, digest in files.items():
            if not _is_relative_path(rel_path):
                errors.append(f"files key must be a relative path without '..': {rel_path!r}")
            if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                errors.append(
                    f"files[{rel_path!r}] must be a 64-character hex SHA-256 string"
                )

    return errors


def _parse_setcode_chunks(raw_setcode: int) -> list[int]:
    """Extract non-zero 16-bit setcode chunks from a 64-bit integer."""
    val = int(raw_setcode or 0) & 0xFFFFFFFFFFFFFFFF
    chunks: list[int] = []
    for shift in (0, 16, 32, 48):
        chunk = (val >> shift) & 0xFFFF
        if chunk:
            chunks.append(chunk)
    return chunks


def _read_cdb_entries(cdb_path: Path) -> tuple[set[int], set[int], set[int]]:
    """Read passcodes, setcode chunks, and set race bits (0..63) from a .cdb file."""
    ids: set[int] = set()
    setcodes: set[int] = set()
    race_bits: set[int] = set()

    conn = sqlite3.connect(cdb_path)
    try:
        has_datas = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='datas'"
        ).fetchone()
        if not has_datas:
            return ids, setcodes, race_bits

        for cid, setcode, race in conn.execute("SELECT id, setcode, race FROM datas"):
            ids.add(int(cid))
            for chunk in _parse_setcode_chunks(int(setcode or 0)):
                setcodes.add(chunk)
            r = int(race or 0) & 0xFFFFFFFFFFFFFFFF
            for bit in range(64):
                if (r >> bit) & 1:
                    race_bits.add(bit)
    finally:
        conn.close()

    return ids, setcodes, race_bits


def _read_strings_conf(strings_path: Path) -> tuple[set[int], set[int], set[int]]:
    """Extract !setname, !counter, and !system entries from a strings.conf file."""
    setcodes: set[int] = set()
    counters: set[int] = set()
    system_ids: set[int] = set()

    if not strings_path.is_file():
        return setcodes, counters, system_ids

    text = strings_path.read_text(encoding="utf-8", errors="ignore")
    for match in re.finditer(r"^!setname\s+0x([0-9a-fA-F]+)", text, re.M):
        val = int(match.group(1), 16)
        if val:
            setcodes.add(val)
    for match in re.finditer(r"^!counter\s+0x([0-9a-fA-F]+)", text, re.M):
        counters.add(int(match.group(1), 16))
    for match in re.finditer(r"^!system\s+(\d+)", text, re.M):
        system_ids.add(int(match.group(1)))

    return setcodes, counters, system_ids


def _infer_ids_from_dirname(pack_dir: Path) -> tuple[str, str]:
    name = pack_dir.name
    if "__" in name:
        creator_raw, pack_raw = name.split("__", 1)
        creator_id = normalize_id(creator_raw) or "local"
        pack_id = normalize_id(pack_raw) or "pack"
        return creator_id, pack_id
    return "local", normalize_id(name) or "pack"


def _compute_files_compat_sha256(base_dir: Path, files: list[Path]) -> str:
    entries: list[list[str]] = []
    for path in sorted(set(files)):
        if not path.is_file():
            continue
        rel = path.relative_to(base_dir).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append([rel, digest])
    payload = json.dumps(entries, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def inspect_pack_dir(pack_dir: Path, data_subpath: str = "") -> dict[str, Any]:
    """Inspect a pack directory and return a normalized pack summary dict."""
    root = Path(pack_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Pack directory does not exist: {root}")

    data_dir = root / data_subpath if data_subpath else root
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Pack data directory does not exist: {data_dir}")

    meta: dict[str, Any] = {}
    pack_json = root / "pack.json"
    if pack_json.is_file():
        loaded = json.loads(pack_json.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            meta = loaded

    default_creator_id, default_pack_id = _infer_ids_from_dirname(root)
    creator_id = str(meta.get("creator_id") or default_creator_id)
    pack_id = str(meta.get("pack_id") or default_pack_id)

    cdb_files = sorted(data_dir.glob("*.cdb"))
    if not cdb_files:
        cdb_files = sorted(data_dir.rglob("*.cdb"))

    direct_strings = data_dir / "strings.conf"
    if direct_strings.is_file():
        strings_files = [direct_strings]
    else:
        strings_files = sorted(data_dir.rglob("strings.conf"))

    passcodes: set[int] = set()
    setcodes: set[int] = set()
    race_bits: set[int] = set()
    system_ids: set[int] = set()
    counters: set[int] = set()

    for cdb in cdb_files:
        c_ids, c_setcodes, c_bits = _read_cdb_entries(cdb)
        passcodes.update(c_ids)
        setcodes.update(c_setcodes)
        race_bits.update(bit for bit in c_bits if bit >= 30)

    for strings_path in strings_files:
        s_setcodes, s_counters, s_sys = _read_strings_conf(strings_path)
        setcodes.update(s_setcodes)
        counters.update(s_counters)
        system_ids.update(s_sys)

    compat_sha256 = str(
        meta.get("compat_sha256")
        or _compute_files_compat_sha256(data_dir, [*cdb_files, *strings_files])
    )

    return {
        "schema_version": meta.get("schema_version", PACK_SCHEMA_VERSION),
        "creator_id": creator_id,
        "pack_id": pack_id,
        "pack_key": pack_key(creator_id, pack_id),
        "display_name": str(meta.get("display_name") or pack_id),
        "pack_version": str(meta.get("pack_version") or "0.0.0"),
        "source_url": str(meta.get("source_url") or str(root)),
        "compat_sha256": compat_sha256,
        "pic_url_template": str(meta.get("pic_url_template") or ""),
        "passcodes": sorted(passcodes),
        "setcodes": sorted(setcodes),
        "race_bits": sorted(race_bits),
        "system_ids": sorted(system_ids),
        "counters": sorted(counters),
        "pack_dir": str(root),
    }


def load_vendor_baselines(vendor_dir: Path) -> dict[str, set[int]]:
    """Load used passcodes, setcodes, race bits, counters, and system IDs from vendor_dir."""
    baselines: dict[str, set[int]] = {
        "used_ids": set(),
        "used_setcodes": set(),
        "used_race_bits": set(),
        "used_counters": set(),
        "used_sys": set(),
    }

    root = Path(vendor_dir)
    if not root.is_dir():
        return baselines

    babel_dir = root / "BabelCDB"
    if babel_dir.is_dir():
        for cdb in sorted(babel_dir.glob("*.cdb")):
            c_ids, c_setcodes, c_bits = _read_cdb_entries(cdb)
            baselines["used_ids"].update(c_ids)
            for chunk in c_setcodes:
                baselines["used_setcodes"].add(chunk)
                if chunk & 0xFFF:
                    baselines["used_setcodes"].add(chunk & 0xFFF)
            baselines["used_race_bits"].update(c_bits)

    cs_dir = root / "CardScripts"
    sc_file = cs_dir / "archetype_setcode_constants.lua"
    if sc_file.is_file():
        sc_text = sc_file.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(r"0x([0-9a-fA-F]+)", sc_text):
            val = int(match.group(1), 16)
            if val:
                baselines["used_setcodes"].add(val)
                if val & 0xFFF:
                    baselines["used_setcodes"].add(val & 0xFFF)

    ctr_file = cs_dir / "card_counter_constants.lua"
    if ctr_file.is_file():
        ctr_text = ctr_file.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(r"0x([0-9a-fA-F]+)", ctr_text):
            baselines["used_counters"].add(int(match.group(1), 16))

    const_file = cs_dir / "constant.lua"
    if const_file.is_file():
        const_text = const_file.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(
            r"^RACE_[A-Z0-9_]+\s*=\s*0x([0-9a-fA-F]+)", const_text, re.M
        ):
            r = int(match.group(1), 16)
            if r != 0 and (r & (r - 1)) == 0:
                baselines["used_race_bits"].add(r.bit_length() - 1)

    str_file = root / "Distribution" / "config" / "strings.conf"
    if str_file.is_file():
        s_setcodes, s_counters, s_sys = _read_strings_conf(str_file)
        for val in s_setcodes:
            baselines["used_setcodes"].add(val)
            if val & 0xFFF:
                baselines["used_setcodes"].add(val & 0xFFF)
        baselines["used_counters"].update(s_counters)
        baselines["used_sys"].update(s_sys)

    return baselines


def _extract_pack_sets(pack: dict[str, Any]) -> dict[str, Any]:
    creator_id = str(pack.get("creator_id", ""))
    pack_id = str(pack.get("pack_id", ""))

    passcodes: set[int] = set()
    for item in pack.get("passcodes", []):
        parsed = _parse_int_or_hex(item)
        if parsed is not None:
            passcodes.add(parsed)

    setcode_chunks: set[int] = set()
    setcode_bases: set[int] = set()
    for item in pack.get("setcodes", []):
        parsed = _parse_int_or_hex(item)
        if parsed is None or parsed == 0:
            continue
        chunks = _parse_setcode_chunks(parsed) if parsed > 0xFFFF else [parsed]
        for chunk in chunks:
            setcode_chunks.add(chunk)
            if chunk & 0xFFF:
                setcode_bases.add(chunk & 0xFFF)

    race_bits: set[int] = set()
    for item in pack.get("race_bits", []):
        parsed = _parse_int_or_hex(item)
        if parsed is not None:
            race_bits.add(parsed)

    system_ids: set[int] = set()
    for item in pack.get("system_ids", []):
        parsed = _parse_int_or_hex(item)
        if parsed is not None:
            system_ids.add(parsed)

    counters: set[int] = set()
    for item in pack.get("counters", []):
        parsed = _parse_int_or_hex(item)
        if parsed is not None:
            counters.add(parsed)

    return {
        "key": pack_key(creator_id, pack_id),
        "passcodes": passcodes,
        "setcode_chunks": setcode_chunks,
        "setcode_bases": setcode_bases,
        "race_bits": race_bits,
        "custom_race_bits": {b for b in race_bits if b >= 30},
        "system_ids": system_ids,
        "counters": counters,
    }


def check_cross_pack_collisions(
    packs: list[dict[str, Any]], vendor_dir: Path | None = None
) -> list[str]:
    """Check packs against optional vendor baselines and pairwise against each other."""
    errors: list[str] = []
    baselines = load_vendor_baselines(vendor_dir) if vendor_dir is not None else None
    extracted = [_extract_pack_sets(p) for p in packs]

    if baselines is not None:
        used_ids = baselines["used_ids"]
        used_setcodes = baselines["used_setcodes"]
        used_race_bits = baselines["used_race_bits"]
        used_counters = baselines["used_counters"]
        used_sys = baselines["used_sys"]

        for entry in extracted:
            key = entry["key"]
            for code in sorted(entry["passcodes"] & used_ids):
                errors.append(f"[{key}] Passcode collision with vendor: {code}")

            for chunk in sorted(entry["setcode_chunks"]):
                base = chunk & 0xFFF
                if chunk in used_setcodes or (base != 0 and base in used_setcodes):
                    errors.append(f"[{key}] Setcode collision with vendor: 0x{chunk:04x}")

            for bit in sorted(entry["race_bits"] & used_race_bits):
                errors.append(f"[{key}] Race bit collision with vendor: bit {bit}")

            for sys_id in sorted(entry["system_ids"] & used_sys):
                errors.append(f"[{key}] System ID collision with vendor: {sys_id}")

            for ctr in sorted(entry["counters"]):
                base = ctr & 0xFFF
                if ctr in used_counters or (base != 0 and base in used_counters):
                    errors.append(f"[{key}] Counter collision with vendor: 0x{ctr:04x}")

    for i in range(len(extracted)):
        a = extracted[i]
        for j in range(i + 1, len(extracted)):
            b = extracted[j]
            pair = f"{a['key']} <-> {b['key']}"

            if a["key"] == b["key"]:
                errors.append(f"Duplicate pack_key: {a['key']}")

            for code in sorted(a["passcodes"] & b["passcodes"]):
                errors.append(f"[{pair}] Overlapping passcode: {code}")

            a_all_sc = a["setcode_chunks"] | a["setcode_bases"]
            b_all_sc = b["setcode_chunks"] | b["setcode_bases"]
            overlapping_sc = (
                (a["setcode_chunks"] & b_all_sc)
                | (b["setcode_chunks"] & a_all_sc)
                | (a["setcode_bases"] & b["setcode_bases"])
            )
            if overlapping_sc:
                formatted = ", ".join(f"0x{val:04x}" for val in sorted(overlapping_sc))
                errors.append(f"[{pair}] Overlapping setcode(s): {formatted}")

            for bit in sorted(a["custom_race_bits"] & b["custom_race_bits"]):
                errors.append(f"[{pair}] Overlapping custom race bit: {bit}")

            for sys_id in sorted(a["system_ids"] & b["system_ids"]):
                errors.append(f"[{pair}] Overlapping system ID: {sys_id}")

            for ctr in sorted(a["counters"] & b["counters"]):
                errors.append(f"[{pair}] Overlapping counter: 0x{ctr:04x}")

    return errors


def compute_profile_compat_sha256(packs: list[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 compatibility digest across an ordered pack list."""
    ordered = sorted(
        packs,
        key=lambda p: (
            pack_key(str(p.get("creator_id", "")), str(p.get("pack_id", ""))),
            str(p.get("compat_sha256", "")),
        ),
    )
    entries = [
        [
            pack_key(str(p.get("creator_id", "")), str(p.get("pack_id", ""))),
            str(p.get("compat_sha256", "")),
        ]
        for p in ordered
    ]
    payload = json.dumps(entries, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ROES pack registry, namespace derivation, and collision checker."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ns_cmd = sub.add_parser("namespace", help="Derive deterministic passcode namespace.")
    ns_cmd.add_argument("creator_id", help="Creator identifier to derive block for.")

    val_cmd = sub.add_parser("validate", help="Validate a pack.json descriptor.")
    val_cmd.add_argument("pack_json_path", type=Path, help="Path to pack.json file.")

    chk_cmd = sub.add_parser(
        "check", help="Inspect pack directories and check for cross-pack collisions."
    )
    chk_cmd.add_argument(
        "pack_dirs", nargs="+", type=Path, help="One or more pack directories."
    )
    chk_cmd.add_argument(
        "--vendor",
        type=Path,
        default=None,
        help="Optional vendor directory containing BabelCDB, CardScripts, Distribution.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "namespace":
        try:
            ns = derive_creator_namespace(args.creator_id)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            return 1
        print(json.dumps(ns, indent=2, sort_keys=True))
        return 0

    if args.command == "validate":
        path: Path = args.pack_json_path
        if not path.is_file():
            print(json.dumps({"valid": False, "errors": [f"File not found: {path}"]}, indent=2))
            return 1
        try:
            desc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"valid": False, "errors": [str(exc)]}, indent=2))
            return 1
        errors = validate_pack_descriptor(desc)
        print(json.dumps({"valid": not errors, "errors": errors}, indent=2))
        return 0 if not errors else 1

    if args.command == "check":
        packs: list[dict[str, Any]] = []
        load_errors: list[str] = []
        for pack_dir in args.pack_dirs:
            try:
                packs.append(inspect_pack_dir(pack_dir))
            except (OSError, sqlite3.Error, json.JSONDecodeError) as exc:
                load_errors.append(f"{pack_dir}: {exc}")

        collision_errors = check_cross_pack_collisions(packs, vendor_dir=args.vendor)
        all_errors = [*load_errors, *collision_errors]
        report = {
            "ok": not all_errors,
            "compat_sha256": compute_profile_compat_sha256(packs),
            "packs": [
                {
                    "pack_key": p["pack_key"],
                    "pack_version": p["pack_version"],
                    "compat_sha256": p["compat_sha256"],
                    "passcode_count": len(p["passcodes"]),
                    "setcode_count": len(p["setcodes"]),
                    "race_bits": p["race_bits"],
                    "system_ids": p["system_ids"],
                    "counters": p["counters"],
                }
                for p in packs
            ],
            "errors": all_errors,
        }
        print(json.dumps(report, indent=2))
        return 0 if not all_errors else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
