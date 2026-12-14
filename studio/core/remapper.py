"""Dynamic custom race bit, system ID, setcode, and counter remapper."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from studio.core.registry import (
    COUNTER_RANGE_END,
    COUNTER_RANGE_START,
    CUSTOM_RACE_BIT_MAX,
    CUSTOM_RACE_BIT_MIN,
    CUSTOM_SYSTEM_ID_BASE,
    SETCODE_RANGE_END,
    SETCODE_RANGE_START,
    detect_conflicts,
    inspect_pack_dir,
    load_vendor_baselines,
)
from studio.core.schemas import CONFLICT_POLICIES


class ConflictError(ValueError):
    """Raised when pack conflicts cannot be resolved under the active policy."""

    def __init__(self, report: dict[str, Any], message: str | None = None) -> None:
        self.report = report
        if message is None:
            reasons: list[str] = []
            for item in report.get("fatal_conflicts", []):
                reasons.append(str(item.get("reason") or item))
            for item in report.get("remappable_conflicts", []):
                reasons.append(str(item.get("reason") or item))
            message = "; ".join(reasons) if reasons else "Pack conflicts detected"
        super().__init__(message)


class ConflictPromptRequired(Exception):
    """Raised when policy is 'prompt' and remappable conflicts require user input."""

    def __init__(self, report: dict[str, Any], message: str | None = None) -> None:
        self.report = report
        if message is None:
            reasons = [
                str(item.get("reason") or item)
                for item in report.get("remappable_conflicts", [])
            ]
            message = (
                "User conflict resolution required: " + "; ".join(reasons)
                if reasons
                else "User conflict resolution required"
            )
        super().__init__(message)


def find_unused_race_bit(used_bits: set[int]) -> int:
    """Return the lowest unused custom race bit in 30..62, or raise RuntimeError."""
    for bit in range(CUSTOM_RACE_BIT_MIN, CUSTOM_RACE_BIT_MAX + 1):
        if bit not in used_bits:
            return bit
    raise RuntimeError(
        f"All custom race bits ({CUSTOM_RACE_BIT_MIN}..{CUSTOM_RACE_BIT_MAX}) are exhausted"
    )


def system_id_for_race_bit(bit: int) -> int:
    """Map a race bit (0..63) to its EDOPro strings.conf !system ID."""
    if isinstance(bit, bool) or not isinstance(bit, int) or not (0 <= bit <= 63):
        raise ValueError(f"Race bit must be an integer in 0..63, got {bit!r}")
    if bit >= CUSTOM_RACE_BIT_MIN:
        return (CUSTOM_SYSTEM_ID_BASE - CUSTOM_RACE_BIT_MIN) + bit
    return 1020 + bit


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


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=False) + "\n")


def _parse_manual_override_map(
    manual_overrides: dict[str, Any] | None, *keys: str
) -> dict[int, int]:
    if not isinstance(manual_overrides, dict):
        return {}
    result: dict[int, int] = {}
    for key in keys:
        mapping = manual_overrides.get(key)
        if not isinstance(mapping, dict):
            continue
        for raw_old, raw_new in mapping.items():
            old_val = _parse_int_or_hex(raw_old)
            new_val = _parse_int_or_hex(raw_new)
            if old_val is not None and new_val is not None:
                result[old_val] = new_val
    return result


def _collect_used_sets(
    candidate: dict[str, Any],
    active_packs: list[dict[str, Any]],
    vendor_dir: Path | None,
) -> tuple[set[int], set[int], set[int], set[int]]:
    baselines = load_vendor_baselines(vendor_dir)
    used_bits: set[int] = set(baselines["used_race_bits"])
    used_sys: set[int] = set(baselines["used_sys"])
    used_sc: set[int] = set(baselines["used_setcodes"])
    used_ctr: set[int] = set(baselines["used_counters"])

    for pack in [*active_packs, candidate]:
        for b in pack.get("race_bits", []):
            parsed = _parse_int_or_hex(b)
            if parsed is not None:
                used_bits.add(parsed)
        for s in pack.get("system_ids", []):
            parsed = _parse_int_or_hex(s)
            if parsed is not None:
                used_sys.add(parsed)
        for sc in pack.get("setcodes", []):
            parsed = _parse_int_or_hex(sc)
            if parsed is not None and parsed > 0:
                used_sc.add(parsed)
                if parsed & 0xFFF:
                    used_sc.add(parsed & 0xFFF)
        for ctr in pack.get("counters", []):
            parsed = _parse_int_or_hex(ctr)
            if parsed is not None:
                used_ctr.add(parsed)

    return used_bits, used_sys, used_sc, used_ctr


def _find_unused_race_bit_with_free_sys(
    used_bits: set[int], used_sys: set[int]
) -> int:
    for bit in range(CUSTOM_RACE_BIT_MIN, CUSTOM_RACE_BIT_MAX + 1):
        if bit not in used_bits and system_id_for_race_bit(bit) not in used_sys:
            return bit
    return find_unused_race_bit(used_bits)


def _find_unused_system_id(used_sys: set[int]) -> int:
    candidate = CUSTOM_SYSTEM_ID_BASE
    while candidate in used_sys:
        candidate += 1
    return candidate


def _find_unused_setcode(used_sc: set[int]) -> int:
    for sc in range(SETCODE_RANGE_START, SETCODE_RANGE_END + 1):
        base = sc & 0xFFF
        if sc not in used_sc and (base == 0 or base not in used_sc):
            return sc
    raise RuntimeError("No unused setcodes remaining in 0x8000..0x8fff")


def _find_unused_counter(used_ctr: set[int]) -> int:
    for ctr in range(COUNTER_RANGE_START, COUNTER_RANGE_END + 1):
        if ctr not in used_ctr:
            return ctr
    raise RuntimeError("No unused counters remaining in 0x1e10..0x1eff")


def _rewrite_cdb_file(
    cdb_path: Path,
    race_bit_map: dict[int, int],
    setcode_map: dict[int, int],
) -> bool:
    if not race_bit_map and not setcode_map:
        return False

    conn = sqlite3.connect(cdb_path)
    changed = False
    try:
        has_datas = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='datas'"
        ).fetchone()
        if not has_datas:
            return False

        rows = conn.execute("SELECT id, race, setcode FROM datas").fetchall()
        updates: list[tuple[int, int, int]] = []
        for cid, raw_race, raw_sc in rows:
            orig_race = int(raw_race or 0)
            new_race = orig_race
            if race_bit_map:
                for old_bit in race_bit_map:
                    if (orig_race >> old_bit) & 1:
                        new_race &= ~(1 << old_bit)
                for old_bit, new_bit in race_bit_map.items():
                    if (orig_race >> old_bit) & 1:
                        new_race |= 1 << new_bit

            orig_sc = int(raw_sc or 0)
            new_sc = orig_sc
            if setcode_map and orig_sc:
                rebuilt = 0
                for shift in (0, 16, 32, 48):
                    chunk = (orig_sc >> shift) & 0xFFFF
                    if chunk in setcode_map:
                        chunk = setcode_map[chunk] & 0xFFFF
                    rebuilt |= chunk << shift
                new_sc = rebuilt

            if new_race != orig_race or new_sc != orig_sc:
                updates.append((new_race, new_sc, int(cid)))

        if updates:
            conn.executemany(
                "UPDATE datas SET race = ?, setcode = ? WHERE id = ?", updates
            )
            conn.commit()
            changed = True
    finally:
        conn.close()
    return changed


def _rewrite_strings_conf(
    strings_path: Path,
    system_id_map: dict[int, int],
    setcode_map: dict[int, int],
    counter_map: dict[int, int],
) -> bool:
    if not strings_path.is_file():
        return False
    original = strings_path.read_text(encoding="utf-8", errors="ignore")
    lines = original.splitlines(keepends=True)
    out_lines: list[str] = []
    changed = False

    sys_re = re.compile(r"^([ \t]*!system[ \t]+)(\d+)([ \t]+.*|)$")
    sc_re = re.compile(r"^([ \t]*!setname[ \t]+)0x([0-9a-fA-F]+)([ \t]+.*|)$")
    ctr_re = re.compile(r"^([ \t]*!counter[ \t]+)0x([0-9a-fA-F]+)([ \t]+.*|)$")

    for line in lines:
        line_ending = ""
        if line.endswith("\r\n"):
            body, line_ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, line_ending = line[:-1], "\n"
        else:
            body = line

        if system_id_map:
            m = sys_re.match(body)
            if m:
                old_sys = int(m.group(2))
                if old_sys in system_id_map:
                    body = f"{m.group(1)}{system_id_map[old_sys]}{m.group(3)}"
                    changed = True

        if setcode_map:
            m = sc_re.match(body)
            if m:
                old_sc = int(m.group(2), 16)
                if old_sc in setcode_map:
                    width = max(len(m.group(2)), 4)
                    body = f"{m.group(1)}0x{setcode_map[old_sc]:0{width}x}{m.group(3)}"
                    changed = True

        if counter_map:
            m = ctr_re.match(body)
            if m:
                old_ctr = int(m.group(2), 16)
                if old_ctr in counter_map:
                    width = max(len(m.group(2)), 4)
                    body = f"{m.group(1)}0x{counter_map[old_ctr]:0{width}x}{m.group(3)}"
                    changed = True

        out_lines.append(body + line_ending)

    if changed:
        _atomic_write_text(strings_path, "".join(out_lines))
    return changed


def _rewrite_lua_file(
    lua_path: Path,
    race_bit_map: dict[int, int],
    setcode_map: dict[int, int],
    counter_map: dict[int, int],
) -> bool:
    if not lua_path.is_file():
        return False

    # Build exact token-boundary patterns; combine in single pass to prevent chained overwrites.
    token_map: dict[str, str] = {}
    pattern_parts: list[str] = []

    for old_bit, new_bit in sorted(race_bit_map.items()):
        old_mask = 1 << old_bit
        new_mask = 1 << new_bit
        hex_key = f"0x{old_mask:x}"
        token_map[hex_key] = f"0x{new_mask:x}"
        pattern_parts.append(rf"0[xX]0*{old_mask:x}")
        if old_bit >= CUSTOM_RACE_BIT_MIN:
            dec_key = str(old_mask)
            token_map[dec_key] = str(new_mask)
            pattern_parts.append(re.escape(dec_key))

    for old_sc, new_sc in sorted(setcode_map.items()):
        hex_key = f"0x{old_sc:x}"
        token_map[hex_key] = f"0x{new_sc:04x}"
        pattern_parts.append(rf"0[xX]0*{old_sc:x}")

    for old_ctr, new_ctr in sorted(counter_map.items()):
        hex_key = f"0x{old_ctr:x}"
        token_map[hex_key] = f"0x{new_ctr:04x}"
        pattern_parts.append(rf"0[xX]0*{old_ctr:x}")

    if not pattern_parts:
        return False

    combined_re = re.compile(
        r"(?<![0-9A-Za-z_])(" + "|".join(pattern_parts) + r")(?![0-9A-Za-z_])",
        re.IGNORECASE,
    )

    text = lua_path.read_text(encoding="utf-8", errors="ignore")

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(1)
        if raw.lower().startswith("0x"):
            normalized = f"0x{int(raw, 16):x}"
            return token_map.get(normalized, raw)
        return token_map.get(raw, raw)

    updated = combined_re.sub(_replace, text)
    if updated != text:
        _atomic_write_text(lua_path, updated)
        return True
    return False


def _rewrite_mechanics_json(
    mech_path: Path,
    race_bit_map: dict[int, int],
    system_id_map: dict[int, int],
    setcode_map: dict[int, int],
    counter_map: dict[int, int],
) -> bool:
    if not mech_path.is_file():
        return False
    loaded = json.loads(mech_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return False

    changed = False

    def _update_race_list(items: Any) -> Any:
        nonlocal changed
        if isinstance(items, list):
            new_list = []
            for item in items:
                if isinstance(item, dict):
                    updated_item = dict(item)
                    for key in ("bit", "race_bit"):
                        val = _parse_int_or_hex(updated_item.get(key))
                        if val is not None and val in race_bit_map:
                            updated_item[key] = race_bit_map[val]
                            changed = True
                    sys_val = _parse_int_or_hex(updated_item.get("system_id"))
                    if sys_val is not None and sys_val in system_id_map:
                        updated_item["system_id"] = system_id_map[sys_val]
                        changed = True
                    new_list.append(updated_item)
                elif isinstance(item, int) and not isinstance(item, bool) and item in race_bit_map:
                    new_list.append(race_bit_map[item])
                    changed = True
                else:
                    new_list.append(item)
            return new_list
        return items

    def _update_hex_list(items: Any, mapping: dict[int, int], keys: tuple[str, ...]) -> Any:
        nonlocal changed
        if not mapping or not isinstance(items, list):
            return items
        new_list = []
        for item in items:
            if isinstance(item, dict):
                updated_item = dict(item)
                for key in keys:
                    val = _parse_int_or_hex(updated_item.get(key))
                    if val is not None and val in mapping:
                        updated_item[key] = (
                            f"0x{mapping[val]:04x}"
                            if isinstance(updated_item.get(key), str)
                            else mapping[val]
                        )
                        changed = True
                new_list.append(updated_item)
            else:
                val = _parse_int_or_hex(item)
                if val is not None and val in mapping:
                    new_list.append(
                        f"0x{mapping[val]:04x}" if isinstance(item, str) else mapping[val]
                    )
                    changed = True
                else:
                    new_list.append(item)
        return new_list

    if "custom_races" in loaded:
        loaded["custom_races"] = _update_race_list(loaded["custom_races"])
    if "custom_setcodes" in loaded:
        loaded["custom_setcodes"] = _update_hex_list(
            loaded["custom_setcodes"], setcode_map, ("setcode", "id", "value", "code")
        )
    if "custom_counters" in loaded:
        loaded["custom_counters"] = _update_hex_list(
            loaded["custom_counters"], counter_map, ("counter", "id", "value", "code")
        )

    if changed:
        _atomic_write_json(mech_path, loaded)
    return changed


def _rewrite_pack_json(
    stage_root: Path,
    race_bit_map: dict[int, int],
    system_id_map: dict[int, int],
    setcode_map: dict[int, int],
    counter_map: dict[int, int],
) -> bool:
    pack_json = stage_root / "pack.json"
    if not pack_json.is_file():
        return False
    loaded = json.loads(pack_json.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return False

    changed = False

    def _remap_int_list(field: str, mapping: dict[int, int]) -> None:
        nonlocal changed
        if not mapping or not isinstance(loaded.get(field), list):
            return
        updated_vals = []
        for item in loaded[field]:
            parsed = _parse_int_or_hex(item)
            if parsed is not None and parsed in mapping:
                if isinstance(item, str):
                    updated_vals.append(f"0x{mapping[parsed]:04x}")
                else:
                    updated_vals.append(mapping[parsed])
                changed = True
            else:
                updated_vals.append(item)
        loaded[field] = updated_vals

    _remap_int_list("race_bits", race_bit_map)
    _remap_int_list("system_ids", system_id_map)
    _remap_int_list("setcodes", setcode_map)
    _remap_int_list("counters", counter_map)

    files_map = loaded.get("files")
    if isinstance(files_map, dict) and files_map:
        entries: list[list[str]] = []
        for rel_path, old_digest in sorted(files_map.items()):
            target = stage_root / rel_path
            if target.is_file():
                new_digest = hashlib.sha256(target.read_bytes()).hexdigest()
                if new_digest != old_digest:
                    files_map[rel_path] = new_digest
                    changed = True
                entries.append([rel_path, new_digest])
            elif isinstance(old_digest, str):
                entries.append([rel_path, old_digest])
        new_compat = hashlib.sha256(
            json.dumps(entries, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if loaded.get("compat_sha256") != new_compat:
            loaded["compat_sha256"] = new_compat
            changed = True

    if changed:
        _atomic_write_json(pack_json, loaded)
    return changed


def apply_conflict_policy(
    stage_dir: Path,
    candidate: dict[str, Any],
    active_packs: list[dict[str, Any]],
    vendor_dir: Path | None = None,
    policy: str = "auto_remap",
    manual_overrides: dict[str, Any] | None = None,
    data_subpath: str = "",
    script_subpath: str = "script",
) -> dict[str, Any]:
    """Resolve conflicts on a staged pack directory under the chosen policy."""
    if policy not in CONFLICT_POLICIES:
        raise ValueError(
            f"policy must be one of {CONFLICT_POLICIES}, got {policy!r}"
        )

    stage_root = Path(stage_dir)
    if not stage_root.is_dir():
        raise FileNotFoundError(f"Stage directory does not exist: {stage_root}")
    data_dir = stage_root / data_subpath if data_subpath else stage_root

    report = detect_conflicts(candidate, active_packs, vendor_dir=vendor_dir)
    fatal_conflicts = report["fatal_conflicts"]
    remappable_conflicts = report["remappable_conflicts"]

    if fatal_conflicts:
        has_vendor_fatal = any(c.get("with_pack") == "vendor" for c in fatal_conflicts)
        if policy != "prefer_incoming" or has_vendor_fatal:
            raise ConflictError(report)

    if policy == "prefer_incoming" and not manual_overrides:
        has_vendor_remappable = any(
            c.get("with_pack") == "vendor" for c in remappable_conflicts
        )
        if has_vendor_remappable:
            raise ConflictError(report)
        updated_pack = inspect_pack_dir(stage_root, data_subpath=data_subpath)
        return {
            "remaps_applied": [],
            "updated_pack": updated_pack,
            "remaining_conflicts": [],
        }

    if remappable_conflicts:
        if policy == "prompt" and not manual_overrides:
            raise ConflictPromptRequired(report)
        if policy == "prefer_existing":
            owners = sorted(
                {str(c.get("with_pack", "existing")) for c in remappable_conflicts}
            )
            raise ConflictError(
                report,
                message=(
                    f"Existing pack(s) ({', '.join(owners)}) own conflicting ID(s) "
                    f"under policy 'prefer_existing'"
                ),
            )

    manual_race_bits = _parse_manual_override_map(
        manual_overrides, "race_bit", "race_bits"
    )
    manual_system_ids = _parse_manual_override_map(
        manual_overrides, "system_id", "system_ids"
    )
    manual_setcodes = _parse_manual_override_map(
        manual_overrides, "setcode", "setcodes"
    )
    manual_counters = _parse_manual_override_map(
        manual_overrides, "counter", "counters"
    )

    if not remappable_conflicts and not (
        manual_race_bits or manual_system_ids or manual_setcodes or manual_counters
    ):
        updated_pack = inspect_pack_dir(stage_root, data_subpath=data_subpath)
        return {
            "remaps_applied": [],
            "updated_pack": updated_pack,
            "remaining_conflicts": [],
        }

    used_bits, used_sys, used_sc, used_ctr = _collect_used_sets(
        candidate, active_packs, vendor_dir
    )

    race_bit_map: dict[int, int] = {}
    system_id_map: dict[int, int] = {}
    setcode_map: dict[int, int] = {}
    counter_map: dict[int, int] = {}
    remaps_applied: list[dict[str, Any]] = []

    cand_system_ids = {
        v
        for v in (_parse_int_or_hex(x) for x in candidate.get("system_ids", []))
        if v is not None
    }

    # 1. Plan race_bit remaps
    race_conflicts = [c for c in remappable_conflicts if c.get("kind") == "race_bit"]
    for old_bit, new_bit in manual_race_bits.items():
        if not (CUSTOM_RACE_BIT_MIN <= new_bit <= CUSTOM_RACE_BIT_MAX):
            raise ConflictError(
                report,
                message=f"Manual race_bit override {new_bit} must be in {CUSTOM_RACE_BIT_MIN}..{CUSTOM_RACE_BIT_MAX}",
            )
        if new_bit in used_bits and new_bit != old_bit:
            raise ConflictError(
                report, message=f"Manual race_bit override {new_bit} is already in use"
            )
        used_bits.add(new_bit)
        race_bit_map[old_bit] = new_bit
        remaps_applied.append(
            {
                "kind": "race_bit",
                "old": old_bit,
                "new": new_bit,
                "old_mask": f"0x{(1 << old_bit):x}",
                "new_mask": f"0x{(1 << new_bit):x}",
                "with_pack": "manual_override",
            }
        )

    for conflict in race_conflicts:
        old_bit = int(conflict["value"])
        if old_bit in race_bit_map:
            continue
        if old_bit < CUSTOM_RACE_BIT_MIN:
            raise ConflictError(
                report, message=f"Cannot auto-remap standard race bit {old_bit}"
            )
        new_bit = _find_unused_race_bit_with_free_sys(used_bits, used_sys)
        used_bits.add(new_bit)
        race_bit_map[old_bit] = new_bit
        remaps_applied.append(
            {
                "kind": "race_bit",
                "old": old_bit,
                "new": new_bit,
                "old_mask": f"0x{(1 << old_bit):x}",
                "new_mask": f"0x{(1 << new_bit):x}",
                "with_pack": str(conflict.get("with_pack", "")),
            }
        )

    # 2. Plan system_id remaps (coordinating with remapped race bits)
    for old_sys, new_sys in manual_system_ids.items():
        if new_sys in used_sys and new_sys != old_sys:
            raise ConflictError(
                report, message=f"Manual system_id override {new_sys} is already in use"
            )
        used_sys.add(new_sys)
        system_id_map[old_sys] = new_sys
        remaps_applied.append(
            {
                "kind": "system_id",
                "old": old_sys,
                "new": new_sys,
                "with_pack": "manual_override",
            }
        )

    # Ensure system IDs linked to remapped race bits move together
    for old_bit, new_bit in race_bit_map.items():
        old_sys = system_id_for_race_bit(old_bit)
        if old_sys in cand_system_ids and old_sys not in system_id_map:
            target_sys = system_id_for_race_bit(new_bit)
            if target_sys not in used_sys:
                used_sys.add(target_sys)
                system_id_map[old_sys] = target_sys
                with_pack = next(
                    (
                        str(c.get("with_pack", ""))
                        for c in remappable_conflicts
                        if c.get("kind") == "system_id" and int(c["value"]) == old_sys
                    ),
                    next(
                        (
                            str(r.get("with_pack", ""))
                            for r in remaps_applied
                            if r["kind"] == "race_bit" and r["old"] == old_bit
                        ),
                        "",
                    ),
                )
                remaps_applied.append(
                    {
                        "kind": "system_id",
                        "old": old_sys,
                        "new": target_sys,
                        "with_pack": with_pack,
                    }
                )

    sys_conflicts = [c for c in remappable_conflicts if c.get("kind") == "system_id"]
    for conflict in sys_conflicts:
        old_sys = int(conflict["value"])
        if old_sys in system_id_map:
            continue
        linked_bit = old_sys - (CUSTOM_SYSTEM_ID_BASE - CUSTOM_RACE_BIT_MIN)
        if linked_bit in race_bit_map:
            candidate_sys = system_id_for_race_bit(race_bit_map[linked_bit])
            new_sys = (
                candidate_sys
                if candidate_sys not in used_sys
                else _find_unused_system_id(used_sys)
            )
        else:
            new_sys = _find_unused_system_id(used_sys)
        used_sys.add(new_sys)
        system_id_map[old_sys] = new_sys
        remaps_applied.append(
            {
                "kind": "system_id",
                "old": old_sys,
                "new": new_sys,
                "with_pack": str(conflict.get("with_pack", "")),
            }
        )

    # 3. Plan setcode remaps
    for old_sc, new_sc in manual_setcodes.items():
        if new_sc in used_sc and new_sc != old_sc:
            raise ConflictError(
                report, message=f"Manual setcode override 0x{new_sc:04x} is already in use"
            )
        used_sc.add(new_sc)
        if new_sc & 0xFFF:
            used_sc.add(new_sc & 0xFFF)
        setcode_map[old_sc] = new_sc
        remaps_applied.append(
            {
                "kind": "setcode",
                "old": old_sc,
                "new": new_sc,
                "with_pack": "manual_override",
            }
        )

    for conflict in remappable_conflicts:
        if conflict.get("kind") != "setcode":
            continue
        old_sc = int(conflict["value"])
        if old_sc in setcode_map:
            continue
        new_sc = _find_unused_setcode(used_sc)
        used_sc.add(new_sc)
        if new_sc & 0xFFF:
            used_sc.add(new_sc & 0xFFF)
        setcode_map[old_sc] = new_sc
        remaps_applied.append(
            {
                "kind": "setcode",
                "old": old_sc,
                "new": new_sc,
                "with_pack": str(conflict.get("with_pack", "")),
            }
        )

    # 4. Plan counter remaps
    for old_ctr, new_ctr in manual_counters.items():
        if new_ctr in used_ctr and new_ctr != old_ctr:
            raise ConflictError(
                report, message=f"Manual counter override 0x{new_ctr:04x} is already in use"
            )
        used_ctr.add(new_ctr)
        counter_map[old_ctr] = new_ctr
        remaps_applied.append(
            {
                "kind": "counter",
                "old": old_ctr,
                "new": new_ctr,
                "with_pack": "manual_override",
            }
        )

    for conflict in remappable_conflicts:
        if conflict.get("kind") != "counter":
            continue
        old_ctr = int(conflict["value"])
        if old_ctr in counter_map:
            continue
        new_ctr = _find_unused_counter(used_ctr)
        used_ctr.add(new_ctr)
        counter_map[old_ctr] = new_ctr
        remaps_applied.append(
            {
                "kind": "counter",
                "old": old_ctr,
                "new": new_ctr,
                "with_pack": str(conflict.get("with_pack", "")),
            }
        )

    # 5. Apply rewrites across staged files
    modified_files: list[str] = []

    for cdb_path in sorted(data_dir.rglob("*.cdb")):
        if _rewrite_cdb_file(cdb_path, race_bit_map, setcode_map):
            modified_files.append(cdb_path.relative_to(stage_root).as_posix())

    for strings_path in sorted(data_dir.rglob("strings.conf")):
        if _rewrite_strings_conf(
            strings_path, system_id_map, setcode_map, counter_map
        ):
            modified_files.append(strings_path.relative_to(stage_root).as_posix())

    lua_files: list[Path] = []
    seen_lua: set[Path] = set()
    script_candidates = [stage_root / script_subpath]
    if data_subpath:
        script_candidates.append(data_dir / script_subpath)
    for script_dir in script_candidates:
        if script_dir.is_dir():
            for lua_path in sorted(script_dir.rglob("*.lua")):
                resolved = lua_path.resolve()
                if resolved not in seen_lua:
                    seen_lua.add(resolved)
                    lua_files.append(lua_path)

    for lua_path in lua_files:
        if _rewrite_lua_file(lua_path, race_bit_map, setcode_map, counter_map):
            modified_files.append(lua_path.relative_to(stage_root).as_posix())

    for mech_path in (stage_root / "mechanics.json", data_dir / "mechanics.json"):
        if _rewrite_mechanics_json(
            mech_path, race_bit_map, system_id_map, setcode_map, counter_map
        ):
            modified_files.append(mech_path.relative_to(stage_root).as_posix())
            break

    if _rewrite_pack_json(
        stage_root, race_bit_map, system_id_map, setcode_map, counter_map
    ):
        modified_files.append("pack.json")

    manifest_path = stage_root / "remap_manifest.json"
    _atomic_write_json(
        manifest_path,
        {
            "schema_version": 1,
            "pack_key": candidate.get("pack_key")
            or f"{candidate.get('creator_id', '')}/{candidate.get('pack_id', '')}",
            "policy": policy,
            "remaps": remaps_applied,
            "modified_files": sorted(set(modified_files)),
        },
    )

    updated_pack = inspect_pack_dir(stage_root, data_subpath=data_subpath)
    post_report = detect_conflicts(updated_pack, active_packs, vendor_dir=vendor_dir)
    if post_report["has_conflicts"]:
        raise ConflictError(
            post_report, message="Conflicts remain after applying remaps"
        )

    return {
        "remaps_applied": remaps_applied,
        "updated_pack": updated_pack,
        "remaining_conflicts": [],
    }
