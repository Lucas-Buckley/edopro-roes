"""Registry, creator namespace derivation, pack inspection, and conflict detection."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from studio.core.schemas import (
    CUSTOM_PASSCODE_MIN,
    PASSCODE_BLOCK_SIZE,
    RESERVED_CREATOR_ID,
    RESERVED_PASSCODE_BLOCK,
    SUPPORTED_PACK_SCHEMA_VERSIONS,
    TOTAL_PASSCODE_BLOCKS,
    normalize_id,
)

SETCODE_RANGE_START = 0x8000
SETCODE_RANGE_END = 0x8FFF
RESERVED_SETCODE_START = 0x0E00
RESERVED_SETCODE_COUNT = 16

COUNTER_RANGE_START = 0x1E10
COUNTER_RANGE_END = 0x1EFF
RESERVED_COUNTER_START = 0x1E00
RESERVED_COUNTER_COUNT = 16

CUSTOM_RACE_BIT_MIN = 30
CUSTOM_RACE_BIT_MAX = 62
CUSTOM_SYSTEM_ID_BASE = 2500


def pack_key(creator_id: str, pack_id: str) -> str:
    """Return the canonical pack key '<creator_id>/<pack_id>'."""
    return f"{creator_id}/{pack_id}"


def pack_dir_name(creator_id: str, pack_id: str) -> str:
    """Return the filesystem directory name '<creator_id>__<pack_id>'."""
    return f"{creator_id}__{pack_id}"


def _parse_int_or_hex(value: Any) -> int | None:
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


def _system_id_for_race_bit(bit: int) -> int:
    return (CUSTOM_SYSTEM_ID_BASE - CUSTOM_RACE_BIT_MIN) + bit if bit >= CUSTOM_RACE_BIT_MIN else 1020 + bit


def derive_creator_passcode_block(
    creator_id: str, existing_blocks: set[int] | None = None
) -> dict[str, int]:
    """Derive a deterministic 1,000-passcode block within 990000000..999999999.

    Block 400 (990400000..990400999) is permanently reserved for ``lucas-buckley``.
    Other creators hash via SHA-256 into the remaining 9,999 blocks, probing
    deterministically if ``existing_blocks`` already contains the primary slot.
    """
    norm = normalize_id(creator_id)
    if not norm:
        raise ValueError("creator_id cannot be empty after normalization")

    if norm == RESERVED_CREATOR_ID:
        idx = RESERVED_PASSCODE_BLOCK
    else:
        digest = hashlib.sha256(norm.encode("utf-8")).digest()
        primary = int.from_bytes(digest[:8], "big") % (TOTAL_PASSCODE_BLOCKS - 1)
        if primary >= RESERVED_PASSCODE_BLOCK:
            primary += 1

        blocked = set(existing_blocks) if existing_blocks else set()
        blocked.add(RESERVED_PASSCODE_BLOCK)

        if primary not in blocked:
            idx = primary
        else:
            found: int | None = None
            for step in range(1, 128):
                candidate = (primary + step * step) % TOTAL_PASSCODE_BLOCKS
                if candidate not in blocked:
                    found = candidate
                    break
            if found is None:
                for step in range(1, TOTAL_PASSCODE_BLOCKS):
                    candidate = (primary + step) % TOTAL_PASSCODE_BLOCKS
                    if candidate not in blocked:
                        found = candidate
                        break
            if found is None:
                raise RuntimeError("No available passcode blocks remaining in 0..9999")
            idx = found

    start = CUSTOM_PASSCODE_MIN + idx * PASSCODE_BLOCK_SIZE
    end = start + PASSCODE_BLOCK_SIZE - 1
    return {
        "block_index": idx,
        "start": start,
        "end": end,
        "size": PASSCODE_BLOCK_SIZE,
    }


def derive_creator_setcode_block(creator_id: str, count: int = 16) -> dict[str, Any]:
    """Derive a deterministic setcode block in [0x8000..0x8fff].

    Reserves [0x0e00..0x0e0f] for ``lucas-buckley``.
    """
    norm = normalize_id(creator_id)
    if not norm:
        raise ValueError("creator_id cannot be empty after normalization")
    span = SETCODE_RANGE_END - SETCODE_RANGE_START + 1
    if isinstance(count, bool) or not isinstance(count, int) or count < 1 or count > span:
        raise ValueError(f"count must be an integer in 1..{span}")

    if norm == RESERVED_CREATOR_ID:
        if count > RESERVED_SETCODE_COUNT:
            raise ValueError(
                f"Reserved setcode block for {RESERVED_CREATOR_ID} supports at most {RESERVED_SETCODE_COUNT} entries"
            )
        start = RESERVED_SETCODE_START
        end = start + count - 1
        return {
            "block_index": -1,
            "start": start,
            "end": end,
            "size": count,
            "values": list(range(start, end + 1)),
        }

    num_blocks = span // count
    digest = hashlib.sha256(f"setcode:{norm}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[:8], "big") % num_blocks
    start = SETCODE_RANGE_START + idx * count
    end = start + count - 1
    return {
        "block_index": idx,
        "start": start,
        "end": end,
        "size": count,
        "values": list(range(start, end + 1)),
    }


def derive_creator_counter_block(creator_id: str, count: int = 16) -> dict[str, Any]:
    """Derive a deterministic counter block in [0x1e10..0x1eff].

    Preserves [0x1e00..0x1e0f] for ``lucas-buckley``.
    """
    norm = normalize_id(creator_id)
    if not norm:
        raise ValueError("creator_id cannot be empty after normalization")
    span = COUNTER_RANGE_END - COUNTER_RANGE_START + 1
    if isinstance(count, bool) or not isinstance(count, int) or count < 1 or count > span:
        raise ValueError(f"count must be an integer in 1..{span}")

    if norm == RESERVED_CREATOR_ID:
        if count > RESERVED_COUNTER_COUNT:
            raise ValueError(
                f"Reserved counter block for {RESERVED_CREATOR_ID} supports at most {RESERVED_COUNTER_COUNT} entries"
            )
        start = RESERVED_COUNTER_START
        end = start + count - 1
        return {
            "block_index": -1,
            "start": start,
            "end": end,
            "size": count,
            "values": list(range(start, end + 1)),
        }

    num_blocks = span // count
    digest = hashlib.sha256(f"counter:{norm}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[:8], "big") % num_blocks
    start = COUNTER_RANGE_START + idx * count
    end = start + count - 1
    return {
        "block_index": idx,
        "start": start,
        "end": end,
        "size": count,
        "values": list(range(start, end + 1)),
    }


def _parse_setcode_chunks(raw_setcode: int) -> list[int]:
    val = int(raw_setcode or 0) & 0xFFFFFFFFFFFFFFFF
    chunks: list[int] = []
    for shift in (0, 16, 32, 48):
        chunk = (val >> shift) & 0xFFFF
        if chunk:
            chunks.append(chunk)
    return chunks


def _read_cdb_entries(cdb_path: Path) -> tuple[set[int], set[int], set[int]]:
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


def _read_strings_conf(
    strings_path: Path,
) -> tuple[set[int], set[int], set[int], dict[int, str]]:
    setcodes: set[int] = set()
    counters: set[int] = set()
    system_ids: set[int] = set()
    system_names: dict[int, str] = {}

    if not strings_path.is_file():
        return setcodes, counters, system_ids, system_names

    text = strings_path.read_text(encoding="utf-8", errors="ignore")
    for match in re.finditer(r"^[ \t]*!setname[ \t]+0x([0-9a-fA-F]+)", text, re.M):
        val = int(match.group(1), 16)
        if val:
            setcodes.add(val)
    for match in re.finditer(r"^[ \t]*!counter[ \t]+0x([0-9a-fA-F]+)", text, re.M):
        counters.add(int(match.group(1), 16))
    for match in re.finditer(r"^[ \t]*!system[ \t]+(\d+)(?:[ \t]+([^\r\n]*))?", text, re.M):
        sys_id = int(match.group(1))
        system_ids.add(sys_id)
        if match.group(2):
            system_names[sys_id] = match.group(2).strip()

    return setcodes, counters, system_ids, system_names


def load_vendor_baselines(vendor_dir: Path | None) -> dict[str, set[int]]:
    """Load used passcodes, setcodes, race bits, counters, and system IDs from vendor_dir."""
    baselines: dict[str, set[int]] = {
        "used_ids": set(),
        "used_setcodes": set(),
        "used_race_bits": set(),
        "used_counters": set(),
        "used_sys": set(),
    }

    if vendor_dir is None:
        return baselines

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
        s_setcodes, s_counters, s_sys, _ = _read_strings_conf(str_file)
        for val in s_setcodes:
            baselines["used_setcodes"].add(val)
            if val & 0xFFF:
                baselines["used_setcodes"].add(val & 0xFFF)
        baselines["used_counters"].update(s_counters)
        baselines["used_sys"].update(s_sys)

    return baselines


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


def _extract_mechanics_ids(
    mechanics: dict[str, Any],
    race_bits: set[int],
    system_ids: set[int],
    setcodes: set[int],
    counters: set[int],
) -> None:
    def _iter_items(field_val: Any) -> list[Any]:
        if isinstance(field_val, list):
            return field_val
        if isinstance(field_val, dict):
            return list(field_val.values())
        return []

    for item in _iter_items(mechanics.get("custom_races")):
        if isinstance(item, dict):
            for key in ("bit", "race_bit"):
                parsed = _parse_int_or_hex(item.get(key))
                if parsed is not None and 0 <= parsed <= 63:
                    race_bits.add(parsed)
            sys_parsed = _parse_int_or_hex(item.get("system_id"))
            if sys_parsed is not None and sys_parsed >= 0:
                system_ids.add(sys_parsed)
        else:
            parsed = _parse_int_or_hex(item)
            if parsed is not None and CUSTOM_RACE_BIT_MIN <= parsed <= 63:
                race_bits.add(parsed)

    for item in _iter_items(mechanics.get("custom_setcodes")):
        if isinstance(item, dict):
            for key in ("setcode", "id", "value", "code"):
                parsed = _parse_int_or_hex(item.get(key))
                if parsed is not None and parsed > 0:
                    setcodes.add(parsed)
                    break
        else:
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed > 0:
                setcodes.add(parsed)

    for item in _iter_items(mechanics.get("custom_counters")):
        if isinstance(item, dict):
            for key in ("counter", "id", "value", "code"):
                parsed = _parse_int_or_hex(item.get(key))
                if parsed is not None and parsed >= 0:
                    counters.add(parsed)
                    break
        else:
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed >= 0:
                counters.add(parsed)


def inspect_pack_dir(pack_dir: Path, data_subpath: str = "") -> dict[str, Any]:
    """Inspect a v1 or v2 pack directory and return a normalized summary dictionary."""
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

    raw_sv = meta.get("schema_version", SUPPORTED_PACK_SCHEMA_VERSIONS[-1])
    schema_version = (
        raw_sv
        if isinstance(raw_sv, int)
        and not isinstance(raw_sv, bool)
        and raw_sv in SUPPORTED_PACK_SCHEMA_VERSIONS
        else SUPPORTED_PACK_SCHEMA_VERSIONS[-1]
    )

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
    system_names: dict[int, str] = {}

    for cdb in cdb_files:
        c_ids, c_setcodes, c_bits = _read_cdb_entries(cdb)
        passcodes.update(c_ids)
        setcodes.update(c_setcodes)
        race_bits.update(bit for bit in c_bits if bit >= CUSTOM_RACE_BIT_MIN)

    for strings_path in strings_files:
        s_setcodes, s_counters, s_sys, s_names = _read_strings_conf(strings_path)
        setcodes.update(s_setcodes)
        counters.update(s_counters)
        system_ids.update(s_sys)
        system_names.update(s_names)

    # Read blocks/*.block.json (v2)
    disk_blocks: list[dict[str, Any]] = []
    block_files: list[Path] = []
    seen_block_paths: set[Path] = set()
    for base in (root / "blocks", data_dir / "blocks"):
        if base.is_dir():
            for blk_path in sorted(base.glob("*.block.json")):
                resolved_blk = blk_path.resolve()
                if resolved_blk in seen_block_paths:
                    continue
                seen_block_paths.add(resolved_blk)
                block_files.append(blk_path)
                blk_loaded = json.loads(blk_path.read_text(encoding="utf-8"))
                if isinstance(blk_loaded, dict):
                    disk_blocks.append(blk_loaded)

    blocks_by_id: dict[str, dict[str, Any]] = {}
    meta_blocks = meta.get("blocks")
    if isinstance(meta_blocks, list):
        for idx, blk in enumerate(meta_blocks):
            if isinstance(blk, dict):
                key = str(blk.get("block_id") or f"__meta_{idx}")
                blocks_by_id[key] = blk
    for idx, blk in enumerate(disk_blocks):
        key = str(blk.get("block_id") or f"__disk_{idx}")
        blocks_by_id[key] = blk
    merged_blocks = list(blocks_by_id.values())

    # Read mechanics.json (v2)
    mechanics: dict[str, Any] | None = None
    mechanics_files: list[Path] = []
    for candidate_mech in (root / "mechanics.json", data_dir / "mechanics.json"):
        if candidate_mech.is_file():
            loaded_mech = json.loads(candidate_mech.read_text(encoding="utf-8"))
            if isinstance(loaded_mech, dict):
                mechanics = loaded_mech
                mechanics_files.append(candidate_mech)
                break
    if mechanics is None and isinstance(meta.get("mechanics"), dict):
        mechanics = dict(meta["mechanics"])
    if mechanics is not None:
        _extract_mechanics_ids(mechanics, race_bits, system_ids, setcodes, counters)

    # Fall back to pack.json declarations when no on-disk CDB/strings.conf were found
    if not cdb_files:
        for item in meta.get("passcodes", []):
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed >= 0:
                passcodes.add(parsed)
        for item in meta.get("race_bits", []):
            parsed = _parse_int_or_hex(item)
            if parsed is not None and 0 <= parsed <= 63:
                race_bits.add(parsed)
    if not cdb_files and not strings_files:
        for item in meta.get("setcodes", []):
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed > 0:
                setcodes.add(parsed)
    if not strings_files:
        for item in meta.get("system_ids", []):
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed >= 0:
                system_ids.add(parsed)
        for item in meta.get("counters", []):
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed >= 0:
                counters.add(parsed)

    compat_sha256 = str(
        meta.get("compat_sha256")
        or _compute_files_compat_sha256(
            root, [*cdb_files, *strings_files, *block_files, *mechanics_files]
        )
    )

    summary: dict[str, Any] = {
        "schema_version": schema_version,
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
        "system_names": system_names,
        "counters": sorted(counters),
        "blocks": merged_blocks,
        "mechanics": mechanics,
        "pack_dir": str(root),
    }

    for optional_key in (
        "files",
        "art_files",
        "art_sha256",
        "art_revision",
        "art_substantive",
        "art_privacy",
        "art_base_url",
        "art_fallback_mode",
        "derived_blocks",
        "signature",
    ):
        if optional_key in meta and meta[optional_key] is not None:
            summary[optional_key] = meta[optional_key]

    return summary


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
        "custom_race_bits": {b for b in race_bits if b >= CUSTOM_RACE_BIT_MIN},
        "system_ids": system_ids,
        "counters": counters,
    }


def _next_free_race_bit(
    used_race_bits: set[int], used_system_ids: set[int]
) -> int | None:
    for bit in range(CUSTOM_RACE_BIT_MIN, CUSTOM_RACE_BIT_MAX + 1):
        if bit not in used_race_bits and _system_id_for_race_bit(bit) not in used_system_ids:
            return bit
    for bit in range(CUSTOM_RACE_BIT_MIN, CUSTOM_RACE_BIT_MAX + 1):
        if bit not in used_race_bits:
            return bit
    return None


def _next_free_system_id(used_system_ids: set[int]) -> int:
    candidate = CUSTOM_SYSTEM_ID_BASE
    while candidate in used_system_ids:
        candidate += 1
    return candidate


def _next_free_setcode(used_setcodes: set[int]) -> int | None:
    for sc in range(SETCODE_RANGE_START, SETCODE_RANGE_END + 1):
        base = sc & 0xFFF
        if sc not in used_setcodes and (base == 0 or base not in used_setcodes):
            return sc
    return None


def _next_free_counter(used_counters: set[int]) -> int | None:
    for ctr in range(COUNTER_RANGE_START, COUNTER_RANGE_END + 1):
        if ctr not in used_counters:
            return ctr
    return None


def detect_conflicts(
    candidate: dict[str, Any],
    active_packs: list[dict[str, Any]],
    vendor_dir: Path | None = None,
) -> dict[str, Any]:
    """Check candidate pack against vendor baselines and active packs.

    Returns a structured report with ``has_conflicts``, ``fatal_conflicts``,
    ``remappable_conflicts``, and ``warnings``.
    """
    baselines = load_vendor_baselines(vendor_dir)
    cand = _extract_pack_sets(candidate)
    active_entries = [_extract_pack_sets(p) for p in active_packs]

    fatal_conflicts: list[dict[str, Any]] = []
    remappable_conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []

    used_race_bits: set[int] = set(baselines["used_race_bits"]) | set(cand["race_bits"])
    used_system_ids: set[int] = set(baselines["used_sys"]) | set(cand["system_ids"])
    used_setcodes: set[int] = (
        set(baselines["used_setcodes"])
        | set(cand["setcode_chunks"])
        | set(cand["setcode_bases"])
    )
    used_counters: set[int] = set(baselines["used_counters"]) | set(cand["counters"])

    for entry in active_entries:
        used_race_bits.update(entry["race_bits"])
        used_system_ids.update(entry["system_ids"])
        used_setcodes.update(entry["setcode_chunks"])
        used_setcodes.update(entry["setcode_bases"])
        used_counters.update(entry["counters"])

    bit_suggestions: dict[int, int] = {}
    seen_remappable: set[tuple[str, int]] = set()

    def _add_remappable(kind: str, value: int, with_pack: str, suggested: int | None, reason: str) -> None:
        if (kind, value) in seen_remappable:
            return
        if suggested is None:
            fatal_conflicts.append(
                {
                    "kind": kind,
                    "value": value,
                    "with_pack": with_pack,
                    "reason": f"{reason} (no free replacement IDs available)",
                }
            )
            return
        seen_remappable.add((kind, value))
        remappable_conflicts.append(
            {
                "kind": kind,
                "value": value,
                "with_pack": with_pack,
                "suggested": suggested,
                "reason": reason,
            }
        )

    # 1. Vendor baseline checks
    if vendor_dir is not None:
        v_ids = baselines["used_ids"]
        v_sc = baselines["used_setcodes"]
        v_bits = baselines["used_race_bits"]
        v_ctr = baselines["used_counters"]
        v_sys = baselines["used_sys"]

        for code in sorted(cand["passcodes"] & v_ids):
            fatal_conflicts.append(
                {
                    "kind": "passcode",
                    "value": code,
                    "with_pack": "vendor",
                    "reason": f"Passcode {code} collides with vendor BabelCDB",
                }
            )

        for chunk in sorted(cand["setcode_chunks"]):
            base = chunk & 0xFFF
            if chunk in v_sc or (base != 0 and base in v_sc):
                fatal_conflicts.append(
                    {
                        "kind": "setcode",
                        "value": chunk,
                        "with_pack": "vendor",
                        "reason": f"Setcode 0x{chunk:04x} collides with vendor baselines",
                    }
                )

        for ctr in sorted(cand["counters"]):
            base = ctr & 0xFFF
            if ctr in v_ctr or (base != 0 and base in v_ctr):
                fatal_conflicts.append(
                    {
                        "kind": "counter",
                        "value": ctr,
                        "with_pack": "vendor",
                        "reason": f"Counter 0x{ctr:04x} collides with vendor baselines",
                    }
                )

        for bit in sorted(cand["race_bits"] & v_bits):
            if bit < CUSTOM_RACE_BIT_MIN:
                fatal_conflicts.append(
                    {
                        "kind": "race_bit",
                        "value": bit,
                        "with_pack": "vendor",
                        "reason": f"Race bit {bit} collides with standard vendor race",
                    }
                )
            else:
                suggested = _next_free_race_bit(used_race_bits, used_system_ids)
                if suggested is not None:
                    used_race_bits.add(suggested)
                    used_system_ids.add(_system_id_for_race_bit(suggested))
                    bit_suggestions[bit] = suggested
                _add_remappable(
                    "race_bit",
                    bit,
                    "vendor",
                    suggested,
                    f"Custom race bit {bit} collides with vendor baselines",
                )

        for sys_id in sorted(cand["system_ids"] & v_sys):
            if sys_id < CUSTOM_SYSTEM_ID_BASE:
                fatal_conflicts.append(
                    {
                        "kind": "system_id",
                        "value": sys_id,
                        "with_pack": "vendor",
                        "reason": f"System ID {sys_id} collides with standard vendor system string",
                    }
                )
            else:
                linked_bit = sys_id - (CUSTOM_SYSTEM_ID_BASE - CUSTOM_RACE_BIT_MIN)
                if linked_bit in bit_suggestions:
                    suggested_sys = _system_id_for_race_bit(bit_suggestions[linked_bit])
                else:
                    suggested_sys = _next_free_system_id(used_system_ids)
                    used_system_ids.add(suggested_sys)
                _add_remappable(
                    "system_id",
                    sys_id,
                    "vendor",
                    suggested_sys,
                    f"System ID {sys_id} collides with vendor baselines",
                )

    # 2. Pairwise checks against active packs
    for active in active_entries:
        other_key = active["key"]

        if cand["key"] == other_key:
            fatal_conflicts.append(
                {
                    "kind": "pack_key",
                    "value": cand["key"],
                    "with_pack": other_key,
                    "reason": f"Duplicate pack_key: {cand['key']}",
                }
            )

        for code in sorted(cand["passcodes"] & active["passcodes"]):
            fatal_conflicts.append(
                {
                    "kind": "passcode",
                    "value": code,
                    "with_pack": other_key,
                    "reason": f"Passcode {code} collides with {other_key}",
                }
            )

        for bit in sorted(cand["custom_race_bits"] & active["custom_race_bits"]):
            if ( "race_bit", bit ) not in seen_remappable:
                suggested = _next_free_race_bit(used_race_bits, used_system_ids)
                if suggested is not None:
                    used_race_bits.add(suggested)
                    used_system_ids.add(_system_id_for_race_bit(suggested))
                    bit_suggestions[bit] = suggested
                _add_remappable(
                    "race_bit",
                    bit,
                    other_key,
                    suggested,
                    f"Custom race bit {bit} collides with {other_key}",
                )

        for sys_id in sorted(cand["system_ids"] & active["system_ids"]):
            if ("system_id", sys_id) not in seen_remappable:
                linked_bit = sys_id - (CUSTOM_SYSTEM_ID_BASE - CUSTOM_RACE_BIT_MIN)
                if linked_bit in bit_suggestions:
                    suggested_sys = _system_id_for_race_bit(bit_suggestions[linked_bit])
                else:
                    suggested_sys = _next_free_system_id(used_system_ids)
                    used_system_ids.add(suggested_sys)
                _add_remappable(
                    "system_id",
                    sys_id,
                    other_key,
                    suggested_sys,
                    f"System ID {sys_id} collides with {other_key}",
                )

        other_all_sc = active["setcode_chunks"] | active["setcode_bases"]
        for chunk in sorted(cand["setcode_chunks"]):
            base = chunk & 0xFFF
            if chunk in other_all_sc or (base != 0 and base in other_all_sc):
                if ("setcode", chunk) not in seen_remappable:
                    suggested_sc = _next_free_setcode(used_setcodes)
                    if suggested_sc is not None:
                        used_setcodes.add(suggested_sc)
                        if suggested_sc & 0xFFF:
                            used_setcodes.add(suggested_sc & 0xFFF)
                    _add_remappable(
                        "setcode",
                        chunk,
                        other_key,
                        suggested_sc,
                        f"Setcode 0x{chunk:04x} collides with {other_key}",
                    )

        for ctr in sorted(cand["counters"] & active["counters"]):
            if ("counter", ctr) not in seen_remappable:
                suggested_ctr = _next_free_counter(used_counters)
                if suggested_ctr is not None:
                    used_counters.add(suggested_ctr)
                _add_remappable(
                    "counter",
                    ctr,
                    other_key,
                    suggested_ctr,
                    f"Counter 0x{ctr:04x} collides with {other_key}",
                )

    return {
        "has_conflicts": bool(fatal_conflicts or remappable_conflicts),
        "fatal_conflicts": fatal_conflicts,
        "remappable_conflicts": remappable_conflicts,
        "warnings": warnings,
    }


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
