"""Unified .ydk deck manager, parser/serializer, and custom-pack resolver."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio.core.official_cards import TYPE_PENDULUM, find_official_cdb
from studio.core.paths import LOCAL_WORKSPACE_REL, PACKS_DIR_REL, ensure_safe_profile
from studio.core.registry import inspect_pack_dir, pack_key
from studio.core.schemas import CUSTOM_PASSCODE_MAX, CUSTOM_PASSCODE_MIN
from studio.core.sync_engine import load_state

DECK_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}$")

STANDARD_MAX_MAIN_CARDS = 60
STANDARD_MAX_EXTRA_CARDS = 15
STANDARD_MAX_SIDE_CARDS = 15
STANDARD_MAX_CARD_COPIES = 3

MAX_MAIN_CARDS = 100
MAX_EXTRA_CARDS = 30
MAX_SIDE_CARDS = 30
MAX_TOTAL_CARDS = 160
MAX_YDK_BYTES = 256 * 1024
MAX_PASSCODE = 2_147_483_647


def validate_deck_id(deck_id: str) -> str:
    """Validate that a deck_id is safe (lowercase/alphanumeric/-/_ 1-64 chars, no traversal)."""
    if not isinstance(deck_id, str) or not deck_id:
        raise ValueError("deck_id must be a non-empty string")
    if not DECK_ID_RE.fullmatch(deck_id):
        raise ValueError(
            f"Invalid deck_id {deck_id!r}: must match {DECK_ID_RE.pattern} (lowercase alphanumeric, '-', '_')"
        )
    return deck_id


def _is_strict_positive_int(value: Any) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= MAX_PASSCODE
    )


def _validate_card_list(cards: Any, section_name: str, max_count: int) -> list[int]:
    if not isinstance(cards, (list, tuple)):
        raise ValueError(f"{section_name} deck must be a list of integer passcodes")
    if len(cards) > max_count:
        raise ValueError(
            f"{section_name} deck exceeds maximum allowed limit of {max_count} cards (got {len(cards)})"
        )
    out: list[int] = []
    for idx, code in enumerate(cards):
        if not _is_strict_positive_int(code):
            raise ValueError(
                f"{section_name}[{idx}] must be a positive 32-bit integer passcode, got {code!r}"
            )
        out.append(int(code))
    return out


def _extract_ydk_name(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    cleaned = text.lstrip("\ufeff")
    for raw in cleaned.splitlines():
        line = raw.strip()
        if line.lower().startswith("#name "):
            candidate = line[6:].strip()
            if candidate:
                return candidate
    return None


def parse_ydk(text: str) -> dict[str, Any]:
    """Parse EDOPro .ydk text into main/extra/side passcode lists and warnings."""
    if not isinstance(text, str):
        raise ValueError("YDK text must be a string")
    if len(text.encode("utf-8")) > MAX_YDK_BYTES:
        raise ValueError(f"YDK payload exceeds maximum allowed size of {MAX_YDK_BYTES} bytes")

    cleaned = text.lstrip("\ufeff")
    sections: dict[str, list[int]] = {"main": [], "extra": [], "side": []}
    warnings: list[str] = []
    current_section: str | None = None

    for lineno, raw in enumerate(cleaned.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()
        if lower == "#main":
            current_section = "main"
            continue
        if lower == "#extra":
            current_section = "extra"
            continue
        if lower == "!side":
            current_section = "side"
            continue
        if line.startswith("#") or line.startswith("!"):
            continue
        if current_section is None:
            warnings.append(
                f"Line {lineno}: ignored content before section header (#main/#extra/!side): {line!r}"
            )
            continue
        if not re.fullmatch(r"\d+", line):
            warnings.append(f"Line {lineno}: ignored invalid passcode {line!r}")
            continue
        code = int(line, 10)
        if code <= 0 or code > MAX_PASSCODE:
            warnings.append(f"Line {lineno}: passcode out of valid range: {line!r}")
            continue
        sections[current_section].append(code)

    main = sections["main"]
    extra = sections["extra"]
    side = sections["side"]

    if len(main) > MAX_MAIN_CARDS:
        raise ValueError(
            f"Main deck exceeds maximum allowed limit of {MAX_MAIN_CARDS} cards (got {len(main)})"
        )
    if len(extra) > MAX_EXTRA_CARDS:
        raise ValueError(
            f"Extra deck exceeds maximum allowed limit of {MAX_EXTRA_CARDS} cards (got {len(extra)})"
        )
    if len(side) > MAX_SIDE_CARDS:
        raise ValueError(
            f"Side deck exceeds maximum allowed limit of {MAX_SIDE_CARDS} cards (got {len(side)})"
        )
    total = len(main) + len(extra) + len(side)
    if total > MAX_TOTAL_CARDS:
        raise ValueError(
            f"Total deck size exceeds maximum allowed limit of {MAX_TOTAL_CARDS} cards (got {total})"
        )

    if len(main) > STANDARD_MAX_MAIN_CARDS:
        warnings.append(
            f"Main deck has {len(main)} cards (standard limit is {STANDARD_MAX_MAIN_CARDS})"
        )
    if len(extra) > STANDARD_MAX_EXTRA_CARDS:
        warnings.append(
            f"Extra deck has {len(extra)} cards (standard limit is {STANDARD_MAX_EXTRA_CARDS})"
        )
    if len(side) > STANDARD_MAX_SIDE_CARDS:
        warnings.append(
            f"Side deck has {len(side)} cards (standard limit is {STANDARD_MAX_SIDE_CARDS})"
        )

    counts = Counter(main + extra + side)
    for code, cnt in counts.items():
        if cnt > STANDARD_MAX_CARD_COPIES:
            warnings.append(
                f"Card {code} appears {cnt} times (standard limit is {STANDARD_MAX_CARD_COPIES})"
            )

    return {
        "main": main,
        "extra": extra,
        "side": side,
        "warnings": warnings,
    }


def serialize_ydk(
    name: str,
    main: list[int],
    extra: list[int],
    side: list[int],
) -> str:
    """Serialize main/extra/side passcode lists into deterministic EDOPro Studio .ydk text."""
    main_codes = _validate_card_list(main, "main", MAX_MAIN_CARDS)
    extra_codes = _validate_card_list(extra, "extra", MAX_EXTRA_CARDS)
    side_codes = _validate_card_list(side, "side", MAX_SIDE_CARDS)
    total = len(main_codes) + len(extra_codes) + len(side_codes)
    if total > MAX_TOTAL_CARDS:
        raise ValueError(
            f"Total deck size exceeds maximum allowed limit of {MAX_TOTAL_CARDS} cards (got {total})"
        )

    clean_name = re.sub(r"[\r\n\x00]+", " ", str(name or "")).strip()
    lines: list[str] = ["#created by EDOPro Studio"]
    if clean_name:
        lines.append(f"#name {clean_name}")
    lines.append("#main")
    lines.extend(str(code) for code in main_codes)
    lines.append("#extra")
    lines.extend(str(code) for code in extra_codes)
    lines.append("!side")
    lines.extend(str(code) for code in side_codes)
    return "\n".join(lines) + "\n"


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
        tmp_path.unlink(missing_ok=True)
        raise


def _mtime_iso(path: Path) -> str:
    try:
        ts = path.stat().st_mtime
    except OSError:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_cdb_cards_map(cdb_path: Path) -> dict[int, dict[str, Any]]:
    cards: dict[int, dict[str, Any]] = {}
    if not cdb_path.is_file() or cdb_path.is_symlink():
        return cards
    try:
        uri = f"{cdb_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return cards
    try:
        has_datas = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='datas'"
        ).fetchone()
        if not has_datas:
            return cards
        has_texts = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='texts'"
        ).fetchone()
        if has_texts:
            rows = conn.execute(
                "SELECT d.id, d.ot, d.alias, d.setcode, d.type, d.atk, d.def, d.level, "
                "d.race, d.attribute, d.category, COALESCE(t.name, ''), COALESCE(t.desc, '') "
                "FROM datas d LEFT JOIN texts t ON d.id = t.id ORDER BY d.id"
            ).fetchall()
        else:
            rows = [
                (*row, "", "")
                for row in conn.execute(
                    "SELECT id, ot, alias, setcode, type, atk, def, level, race, attribute, category "
                    "FROM datas ORDER BY id"
                ).fetchall()
            ]
        for row in rows:
            code = int(row[0])
            card_type = int(row[4] or 0)
            raw_level = int(row[7] or 0)
            is_pend = bool(card_type & TYPE_PENDULUM)
            desc = str(row[12] or "")
            cards[code] = {
                "passcode": code,
                "ot": int(row[1] or 0),
                "alias": int(row[2] or 0),
                "setcode": int(row[3] or 0),
                "type": card_type,
                "atk": int(row[5] or 0),
                "def": int(row[6] or 0),
                "level": raw_level & 0xFF,
                "lscale": ((raw_level >> 24) & 0xFF) if is_pend else None,
                "rscale": ((raw_level >> 16) & 0xFF) if is_pend else None,
                "race": int(row[8] or 0),
                "attribute": int(row[9] or 0),
                "category": int(row[10] or 0),
                "name": str(row[11] or f"Card {code}"),
                "desc": desc,
                "effect_text": desc,
            }
    except sqlite3.Error:
        return cards
    finally:
        conn.close()
    return cards


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _normalize_custom_card(
    raw: dict[str, Any],
    *,
    passcode: int,
    pkey: str,
    creator_id: str,
    pack_id: str,
    origin: str,
) -> dict[str, Any]:
    desc = str(raw.get("effect_text") if raw.get("effect_text") is not None else (raw.get("desc") or ""))
    card_type = int(raw.get("type") or 0)
    raw_level = int(raw.get("level") or 0)
    is_pend = bool(card_type & TYPE_PENDULUM)
    lscale = raw.get("lscale")
    rscale = raw.get("rscale")
    if lscale is None and is_pend:
        lscale = (raw_level >> 24) & 0xFF
    if rscale is None and is_pend:
        rscale = (raw_level >> 16) & 0xFF

    return {
        "passcode": int(passcode),
        "ot": int(raw.get("ot") or 0),
        "alias": int(raw.get("alias") or 0),
        "setcode": int(raw.get("setcode") or 0),
        "type": card_type,
        "atk": int(raw.get("atk") or 0),
        "def": int(raw.get("def") or 0),
        "level": raw_level & 0xFF,
        "lscale": lscale,
        "rscale": rscale,
        "race": int(raw.get("race") or 0),
        "attribute": int(raw.get("attribute") or 0),
        "category": int(raw.get("category") or 0),
        "name": str(raw.get("name") or f"Card {passcode}"),
        "desc": desc,
        "effect_text": desc,
        "is_custom": True,
        "source": origin,
        "pack_key": pkey,
        "creator_id": creator_id,
        "pack_id": pack_id,
        "art_url": f"/api/art/preview/{pkey}/{int(passcode)}.png" if "/" in pkey else None,
    }


def _query_official_cdb(cdb_path: Path, passcodes: set[int]) -> dict[int, dict[str, Any]]:
    if not passcodes or not cdb_path.is_file() or cdb_path.is_symlink():
        return {}
    sorted_codes = sorted(passcodes)
    out: dict[int, dict[str, Any]] = {}
    try:
        uri = f"{cdb_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return {}
    try:
        has_datas = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='datas'"
        ).fetchone()
        if not has_datas:
            return {}
        has_texts = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='texts'"
        ).fetchone()

        # Chunk IN clauses safely below SQLite parameter limits
        chunk_size = 500
        for start in range(0, len(sorted_codes), chunk_size):
            batch = sorted_codes[start : start + chunk_size]
            placeholders = ",".join("?" for _ in batch)
            if has_texts:
                rows = conn.execute(
                    "SELECT d.id, d.ot, d.alias, d.setcode, d.type, d.atk, d.def, d.level, "
                    "d.race, d.attribute, d.category, COALESCE(t.name, ''), COALESCE(t.desc, '') "
                    f"FROM datas d LEFT JOIN texts t ON d.id = t.id WHERE d.id IN ({placeholders})",
                    batch,
                ).fetchall()
            else:
                rows = [
                    (*row, "", "")
                    for row in conn.execute(
                        "SELECT id, ot, alias, setcode, type, atk, def, level, race, attribute, category "
                        f"FROM datas WHERE id IN ({placeholders})",
                        batch,
                    ).fetchall()
                ]
            for row in rows:
                code = int(row[0])
                card_type = int(row[4] or 0)
                raw_level = int(row[7] or 0)
                is_pend = bool(card_type & TYPE_PENDULUM)
                desc = str(row[12] or "")
                out[code] = {
                    "passcode": code,
                    "ot": int(row[1] or 0),
                    "alias": int(row[2] or 0),
                    "setcode": int(row[3] or 0),
                    "type": card_type,
                    "atk": int(row[5] or 0),
                    "def": int(row[6] or 0),
                    "level": raw_level & 0xFF,
                    "lscale": ((raw_level >> 24) & 0xFF) if is_pend else None,
                    "rscale": ((raw_level >> 16) & 0xFF) if is_pend else None,
                    "race": int(row[8] or 0),
                    "attribute": int(row[9] or 0),
                    "category": int(row[10] or 0),
                    "name": str(row[11] or f"Card {code}"),
                    "desc": desc,
                    "effect_text": desc,
                    "is_custom": False,
                    "source": "official",
                    "pack_key": None,
                    "creator_id": None,
                    "pack_id": None,
                    "art_url": None,
                }
    except sqlite3.Error:
        return out
    finally:
        conn.close()
    return out


class DeckManager:
    """Manage .ydk decks in <profile_dir>/decks and <profile_dir>/deck transparently."""

    def __init__(
        self,
        profile_dir: Path | str,
        registry: Any = None,
        official_cards: Any = None,
    ) -> None:
        self.profile_dir: Path = ensure_safe_profile(profile_dir)
        self.decks_dir: Path = (self.profile_dir / "decks").resolve()
        self.legacy_deck_dir: Path = (self.profile_dir / "deck").resolve()
        self.registry = registry
        self.official_cards = official_cards

    def _canonical_path(self, deck_id: str) -> Path:
        safe_id = validate_deck_id(deck_id)
        target = (self.decks_dir / f"{safe_id}.ydk").resolve()
        if not target.is_relative_to(self.decks_dir):
            raise ValueError(f"Unsafe deck path for {deck_id!r}")
        return target

    def _legacy_path(self, deck_id: str) -> Path:
        safe_id = validate_deck_id(deck_id)
        target = (self.legacy_deck_dir / f"{safe_id}.ydk").resolve()
        if not target.is_relative_to(self.legacy_deck_dir):
            raise ValueError(f"Unsafe legacy deck path for {deck_id!r}")
        return target

    def _resolve_existing_deck_file(self, deck_id: str) -> tuple[Path, str]:
        canonical = self._canonical_path(deck_id)
        if canonical.is_symlink():
            raise ValueError(f"Refusing to access symlinked deck file: {canonical}")
        if canonical.is_file():
            return canonical, "decks"

        legacy = self._legacy_path(deck_id)
        if legacy.is_symlink():
            raise ValueError(f"Refusing to access symlinked deck file: {legacy}")
        if legacy.is_file():
            return legacy, "deck"

        raise FileNotFoundError(f"Deck not found: {deck_id}")

    def _collect_deck_files(self) -> list[tuple[str, Path, str]]:
        """Collect (deck_id, path, source_dir) across decks/ and deck/, deduplicating by deck_id."""
        found: dict[str, tuple[Path, str]] = {}
        # Scan legacy deck/ first, then canonical decks/ so decks/ takes precedence on collision.
        for source_name, root_dir in (("deck", self.legacy_deck_dir), ("decks", self.decks_dir)):
            if not root_dir.is_dir() or root_dir.is_symlink():
                continue
            for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
                if entry.is_symlink() or not entry.is_file():
                    continue
                if entry.suffix.lower() != ".ydk":
                    continue
                stem = entry.stem
                if not DECK_ID_RE.fullmatch(stem):
                    continue
                resolved = entry.resolve()
                if not resolved.is_relative_to(root_dir):
                    continue
                found[stem] = (resolved, source_name)
        return [(did, pair[0], pair[1]) for did, pair in sorted(found.items())]

    def _build_custom_index(self) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
        """Index custom cards and pack metadata from installed packs, draft workspaces, and registry."""
        cards_by_code: dict[int, dict[str, Any]] = {}
        packs_by_key: dict[str, dict[str, Any]] = {}

        def _register_pack(
            pkey: str,
            *,
            creator_id: str,
            pack_id: str,
            source_url: str = "",
            compat_sha256: str = "",
            public_key: str = "",
            origin: str = "installed_pack",
        ) -> None:
            existing = packs_by_key.get(pkey)
            if existing is None:
                packs_by_key[pkey] = {
                    "pack_key": pkey,
                    "creator_id": creator_id,
                    "pack_id": pack_id,
                    "source_url": source_url,
                    "compat_sha256": compat_sha256,
                    "public_key": public_key,
                    "origin": origin,
                }
            else:
                if source_url and not existing.get("source_url"):
                    existing["source_url"] = source_url
                if compat_sha256 and not existing.get("compat_sha256"):
                    existing["compat_sha256"] = compat_sha256
                if public_key and not existing.get("public_key"):
                    existing["public_key"] = public_key

        # 1. Installed / subscribed packs from state.json
        seen_pack_dirs: set[Path] = set()
        state = load_state(self.profile_dir)
        subs = state.get("subscriptions") if isinstance(state, dict) else {}
        if isinstance(subs, dict):
            for pkey, sub in sorted(subs.items()):
                if not isinstance(sub, dict):
                    continue
                rel_repo = str(sub.get("repo_path") or "").lstrip("./")
                if not rel_repo:
                    continue
                pdir = (self.profile_dir / rel_repo).resolve()
                if not pdir.is_dir() or not pdir.is_relative_to(self.profile_dir):
                    continue
                seen_pack_dirs.add(pdir)
                data_subpath = str(sub.get("data_path") or "")
                pack_json = _read_json_safe(pdir / "pack.json") or {}
                cid = str(sub.get("creator_id") or pack_json.get("creator_id") or pkey.split("/", 1)[0])
                pid = str(sub.get("pack_id") or pack_json.get("pack_id") or pkey.split("/", 1)[-1])
                sig = pack_json.get("signature") if isinstance(pack_json.get("signature"), dict) else {}
                _register_pack(
                    pkey,
                    creator_id=cid,
                    pack_id=pid,
                    source_url=str(sub.get("source_url") or sub.get("source") or pack_json.get("source_url") or ""),
                    compat_sha256=str(sub.get("compat_sha256") or pack_json.get("compat_sha256") or ""),
                    public_key=str(sub.get("public_key") or sig.get("public_key") or ""),
                    origin="installed_pack",
                )
                data_dir = (pdir / data_subpath) if data_subpath else pdir
                cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb")) if data_dir.is_dir() else []
                for cdb in cdb_files:
                    for code, cmeta in _read_cdb_cards_map(cdb).items():
                        cards_by_code[code] = _normalize_custom_card(
                            cmeta,
                            passcode=code,
                            pkey=pkey,
                            creator_id=cid,
                            pack_id=pid,
                            origin="installed_pack",
                        )
                for raw_code in pack_json.get("passcodes") or []:
                    if _is_strict_positive_int(raw_code) and int(raw_code) not in cards_by_code:
                        code = int(raw_code)
                        cards_by_code[code] = _normalize_custom_card(
                            {"name": f"Card {code}"},
                            passcode=code,
                            pkey=pkey,
                            creator_id=cid,
                            pack_id=pid,
                            origin="installed_pack",
                        )

        # 2. Any installed pack directories under repositories/packs not listed in state.json
        packs_root = (self.profile_dir / PACKS_DIR_REL).resolve()
        if packs_root.is_dir() and not packs_root.is_symlink():
            for pdir in sorted(packs_root.iterdir(), key=lambda p: p.name):
                if pdir.is_symlink() or not pdir.is_dir() or pdir.name.startswith("."):
                    continue
                resolved_pdir = pdir.resolve()
                if resolved_pdir in seen_pack_dirs:
                    continue
                try:
                    inspected = inspect_pack_dir(resolved_pdir)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                cid = str(inspected.get("creator_id") or "")
                pid = str(inspected.get("pack_id") or "")
                pkey = str(inspected.get("pack_key") or pack_key(cid, pid))
                pack_json = _read_json_safe(resolved_pdir / "pack.json") or {}
                sig = pack_json.get("signature") if isinstance(pack_json.get("signature"), dict) else {}
                _register_pack(
                    pkey,
                    creator_id=cid,
                    pack_id=pid,
                    source_url=str(inspected.get("source_url") or ""),
                    compat_sha256=str(inspected.get("compat_sha256") or ""),
                    public_key=str(sig.get("public_key") or ""),
                    origin="installed_pack",
                )
                cdb_files = sorted(resolved_pdir.glob("*.cdb")) or sorted(resolved_pdir.rglob("*.cdb"))
                for cdb in cdb_files:
                    for code, cmeta in _read_cdb_cards_map(cdb).items():
                        cards_by_code[code] = _normalize_custom_card(
                            cmeta,
                            passcode=code,
                            pkey=pkey,
                            creator_id=cid,
                            pack_id=pid,
                            origin="installed_pack",
                        )
                for raw_code in inspected.get("passcodes") or []:
                    if _is_strict_positive_int(raw_code) and int(raw_code) not in cards_by_code:
                        code = int(raw_code)
                        cards_by_code[code] = _normalize_custom_card(
                            {"name": f"Card {code}"},
                            passcode=code,
                            pkey=pkey,
                            creator_id=cid,
                            pack_id=pid,
                            origin="installed_pack",
                        )

        # 3. Draft workspaces under studio_workspace/packs/*/manifest.json
        ws_root = (self.profile_dir / LOCAL_WORKSPACE_REL / "packs").resolve()
        if ws_root.is_dir() and not ws_root.is_symlink():
            for ws_dir in sorted(ws_root.iterdir(), key=lambda p: p.name):
                if ws_dir.is_symlink() or not ws_dir.is_dir() or ws_dir.name.startswith("."):
                    continue
                manifest = _read_json_safe(ws_dir / "manifest.json")
                if manifest is None:
                    continue
                cid = str(manifest.get("creator_id") or "")
                pid = str(manifest.get("pack_id") or "")
                if not cid or not pid:
                    continue
                pkey = str(manifest.get("pack_key") or pack_key(cid, pid))
                built_pack = (
                    _read_json_safe(ws_dir / "dist" / "pack.json")
                    or _read_json_safe(ws_dir / "build_pack" / "pack.json")
                    or {}
                )
                sig = built_pack.get("signature") if isinstance(built_pack.get("signature"), dict) else {}
                _register_pack(
                    pkey,
                    creator_id=cid,
                    pack_id=pid,
                    source_url=str(manifest.get("source_url") or built_pack.get("source_url") or ""),
                    compat_sha256=str(built_pack.get("compat_sha256") or ""),
                    public_key=str(sig.get("public_key") or ""),
                    origin="workspace",
                )
                for raw_card in manifest.get("cards") or []:
                    if not isinstance(raw_card, dict):
                        continue
                    code = raw_card.get("passcode")
                    if not _is_strict_positive_int(code):
                        continue
                    cards_by_code[int(code)] = _normalize_custom_card(
                        raw_card,
                        passcode=int(code),
                        pkey=pkey,
                        creator_id=cid,
                        pack_id=pid,
                        origin="workspace",
                    )

        # 4. Caller-supplied registry override/supplement
        if isinstance(self.registry, dict):
            for raw_code, entry in self.registry.items():
                try:
                    code = int(raw_code)
                except (TypeError, ValueError):
                    continue
                if not _is_strict_positive_int(code):
                    continue
                if isinstance(entry, str):
                    pkey = entry.strip()
                    cid, _, pid = pkey.partition("/")
                    if not pid:
                        cid, pid = "", pkey
                    _register_pack(pkey, creator_id=cid, pack_id=pid, origin="registry")
                    cards_by_code.setdefault(
                        code,
                        _normalize_custom_card(
                            {"name": f"Card {code}"},
                            passcode=code,
                            pkey=pkey,
                            creator_id=cid,
                            pack_id=pid,
                            origin="registry",
                        ),
                    )
                elif isinstance(entry, dict):
                    pkey = str(entry.get("pack_key") or entry.get("pack_id") or "")
                    if not pkey:
                        continue
                    cid = str(entry.get("creator_id") or (pkey.split("/", 1)[0] if "/" in pkey else ""))
                    pid = str(entry.get("pack_id") or (pkey.split("/", 1)[1] if "/" in pkey else pkey))
                    _register_pack(
                        pkey,
                        creator_id=cid,
                        pack_id=pid,
                        source_url=str(entry.get("source_url") or ""),
                        compat_sha256=str(entry.get("compat_sha256") or ""),
                        public_key=str(entry.get("public_key") or ""),
                        origin="registry",
                    )
                    cards_by_code[code] = _normalize_custom_card(
                        entry,
                        passcode=code,
                        pkey=pkey,
                        creator_id=cid,
                        pack_id=pid,
                        origin="registry",
                    )

        return cards_by_code, packs_by_key

    def _lookup_official_cards(self, passcodes: set[int]) -> dict[int, dict[str, Any]]:
        if not passcodes:
            return {}
        if isinstance(self.official_cards, dict):
            found: dict[int, dict[str, Any]] = {}
            for code in passcodes:
                raw = self.official_cards.get(code)
                if raw is None:
                    raw = self.official_cards.get(str(code))
                if isinstance(raw, dict):
                    card = dict(raw)
                    card["passcode"] = code
                    card.setdefault("name", f"Card {code}")
                    card.setdefault("desc", str(card.get("effect_text") or ""))
                    card.setdefault("effect_text", str(card.get("desc") or ""))
                    card["is_custom"] = False
                    card["source"] = "official"
                    card.setdefault("pack_key", None)
                    card.setdefault("creator_id", None)
                    card.setdefault("pack_id", None)
                    card.setdefault("art_url", None)
                    found[code] = card
            return found

        if callable(self.official_cards):
            found = {}
            for code in passcodes:
                raw = self.official_cards(code)
                if isinstance(raw, dict):
                    card = dict(raw)
                    card["passcode"] = code
                    card["is_custom"] = False
                    card["source"] = "official"
                    found[code] = card
            return found

        if isinstance(self.official_cards, (Path, str)):
            cdb_path = Path(self.official_cards).expanduser().resolve()
        else:
            cdb_path = find_official_cdb(profile_root=self.profile_dir)

        if cdb_path is None:
            return {}
        return _query_official_cdb(cdb_path, passcodes)

    def _annotate_deck_cards(
        self,
        passcodes: list[int],
        *,
        custom_cards_index: dict[int, dict[str, Any]],
        packs_by_key: dict[str, dict[str, Any]],
        include_metadata: bool,
    ) -> tuple[bool, list[str], list[dict[str, Any]], dict[str, dict[str, Any]]]:
        unique_codes = sorted(set(passcodes))
        custom_pack_passcodes: dict[str, list[int]] = {}
        has_custom = False
        cards_meta: dict[str, dict[str, Any]] = {}
        non_indexed_codes: set[int] = set()

        for code in unique_codes:
            cmeta = custom_cards_index.get(code)
            if cmeta is not None:
                has_custom = True
                pkey = str(cmeta.get("pack_key") or "")
                if pkey:
                    custom_pack_passcodes.setdefault(pkey, []).append(code)
                if include_metadata:
                    cards_meta[str(code)] = dict(cmeta)
            else:
                non_indexed_codes.add(code)

        official_meta: dict[int, dict[str, Any]] = {}
        if non_indexed_codes:
            # Query official CDB when enriching metadata or when checking ambiguous custom-range passcodes.
            need_official = include_metadata or any(
                CUSTOM_PASSCODE_MIN <= c <= CUSTOM_PASSCODE_MAX for c in non_indexed_codes
            )
            if need_official:
                official_meta = self._lookup_official_cards(non_indexed_codes)

        for code in sorted(non_indexed_codes):
            ometa = official_meta.get(code)
            if ometa is not None:
                if include_metadata:
                    cards_meta[str(code)] = ometa
            elif CUSTOM_PASSCODE_MIN <= code <= CUSTOM_PASSCODE_MAX:
                has_custom = True

        custom_pack_ids = sorted(custom_pack_passcodes.keys())
        custom_packs: list[dict[str, Any]] = []
        for pkey in custom_pack_ids:
            pinfo = dict(packs_by_key.get(pkey) or {"pack_key": pkey})
            pinfo["passcodes"] = sorted(custom_pack_passcodes[pkey])
            custom_packs.append(pinfo)

        return has_custom, custom_pack_ids, custom_packs, cards_meta

    def list_decks(self) -> list[dict[str, Any]]:
        """List all decks in <profile>/decks and <profile>/deck with custom-card annotations."""
        custom_index, packs_by_key = self._build_custom_index()
        decks: list[dict[str, Any]] = []
        for deck_id, path, source_dir in self._collect_deck_files():
            try:
                text = path.read_text(encoding="utf-8")
                parsed = parse_ydk(text)
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            name = _extract_ydk_name(text) or deck_id
            all_codes = parsed["main"] + parsed["extra"] + parsed["side"]
            has_custom, custom_pack_ids, _, _ = self._annotate_deck_cards(
                all_codes,
                custom_cards_index=custom_index,
                packs_by_key=packs_by_key,
                include_metadata=False,
            )
            decks.append(
                {
                    "id": deck_id,
                    "name": name,
                    "main_count": len(parsed["main"]),
                    "extra_count": len(parsed["extra"]),
                    "side_count": len(parsed["side"]),
                    "has_custom_cards": has_custom,
                    "custom_pack_ids": custom_pack_ids,
                    "updated_at": _mtime_iso(path),
                    "source_dir": source_dir,
                }
            )
        return decks

    def get_deck(self, deck_id: str) -> dict[str, Any]:
        """Load a deck with full passcode lists, .ydk text, and enriched card metadata."""
        safe_id = validate_deck_id(deck_id)
        path, source_dir = self._resolve_existing_deck_file(safe_id)
        text = path.read_text(encoding="utf-8")
        parsed = parse_ydk(text)
        name = _extract_ydk_name(text) or safe_id

        custom_index, packs_by_key = self._build_custom_index()
        all_codes = parsed["main"] + parsed["extra"] + parsed["side"]
        has_custom, custom_pack_ids, custom_packs, cards_meta = self._annotate_deck_cards(
            all_codes,
            custom_cards_index=custom_index,
            packs_by_key=packs_by_key,
            include_metadata=True,
        )

        return {
            "id": safe_id,
            "name": name,
            "main": parsed["main"],
            "extra": parsed["extra"],
            "side": parsed["side"],
            "main_count": len(parsed["main"]),
            "extra_count": len(parsed["extra"]),
            "side_count": len(parsed["side"]),
            "ydk_text": text,
            "warnings": parsed["warnings"],
            "has_custom_cards": has_custom,
            "custom_pack_ids": custom_pack_ids,
            "custom_packs": custom_packs,
            "cards": cards_meta,
            "updated_at": _mtime_iso(path),
            "source_dir": source_dir,
        }

    def save_deck(
        self,
        deck_id: str,
        main: list[int],
        extra: list[int],
        side: list[int],
        *,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Atomically save a deck to <profile_dir>/decks/<deck_id>.ydk."""
        safe_id = validate_deck_id(deck_id)
        clean_name = (
            re.sub(r"[\r\n\x00]+", " ", name).strip()
            if isinstance(name, str) and name.strip()
            else ""
        )
        ydk_text = serialize_ydk(clean_name, main, extra, side)
        dest = self._canonical_path(safe_id)
        if dest.is_symlink():
            raise ValueError(f"Refusing to overwrite symlinked deck file: {dest}")
        _atomic_write_text(dest, ydk_text)
        return self.get_deck(safe_id)

    def delete_deck(self, deck_id: str) -> dict[str, Any]:
        """Delete a deck from <profile_dir>/decks (and <profile_dir>/deck if present)."""
        safe_id = validate_deck_id(deck_id)
        removed: list[str] = []
        for candidate in (self._canonical_path(safe_id), self._legacy_path(safe_id)):
            if candidate.is_symlink():
                raise ValueError(f"Refusing to delete symlinked deck file: {candidate}")
            if candidate.is_file():
                candidate.unlink()
                removed.append(str(candidate))
        if not removed:
            raise FileNotFoundError(f"Deck not found: {safe_id}")
        return {
            "deleted": True,
            "id": safe_id,
            "removed_paths": removed,
        }

    def import_ydk(self, deck_id: str, ydk_text: str) -> dict[str, Any]:
        """Parse and validate .ydk text and save it as <deck_id>."""
        safe_id = validate_deck_id(deck_id)
        parsed = parse_ydk(ydk_text)
        extracted_name = _extract_ydk_name(ydk_text)
        saved = self.save_deck(
            safe_id,
            parsed["main"],
            parsed["extra"],
            parsed["side"],
            name=extracted_name,
        )
        merged_warnings = list(dict.fromkeys([*parsed["warnings"], *saved.get("warnings", [])]))
        saved["warnings"] = merged_warnings
        return saved

    def export_ydk(self, deck_id: str) -> str:
        """Return the .ydk text for <deck_id>."""
        safe_id = validate_deck_id(deck_id)
        path, _ = self._resolve_existing_deck_file(safe_id)
        return path.read_text(encoding="utf-8")

    def resolve_deck_custom_packs(self, deck_id: str) -> list[dict[str, Any]]:
        """Return custom pack descriptors required for pre-duel handshake for <deck_id>."""
        deck = self.get_deck(deck_id)
        return list(deck.get("custom_packs") or [])


__all__ = [
    "DECK_ID_RE",
    "MAX_EXTRA_CARDS",
    "MAX_MAIN_CARDS",
    "MAX_SIDE_CARDS",
    "MAX_TOTAL_CARDS",
    "MAX_YDK_BYTES",
    "STANDARD_MAX_CARD_COPIES",
    "STANDARD_MAX_EXTRA_CARDS",
    "STANDARD_MAX_MAIN_CARDS",
    "STANDARD_MAX_SIDE_CARDS",
    "DeckManager",
    "parse_ydk",
    "serialize_ydk",
    "validate_deck_id",
]
