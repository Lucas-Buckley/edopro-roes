"""Official EDOPro card database indexer, visual coverage inspector, and workspace cloner."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import urllib.error
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio.compiler.blocks_builtin import BlockRegistry
from studio.compiler.graph_model import VisualCardProgram
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program
from studio.compiler.psct_translator import blocks_to_psct
from studio.core.http_client import http_get_text, is_web_runtime
from studio.core.paths import (
    DEFAULT_PROFILE,
    LOCAL_WORKSPACE_REL,
    REPO_ROOT,
    ROES_ROOT,
    ensure_safe_profile,
)
from studio.core.registry import (
    derive_creator_passcode_block,
    pack_dir_name,
    pack_key,
)
from studio.core.schemas import normalize_id, validate_id
from studio.core.sync_engine import _atomic_write_json, _atomic_write_text

# Official YGOPro / EDOPro card type bitmasks
TYPE_MONSTER = 0x1
TYPE_SPELL = 0x2
TYPE_TRAP = 0x4
TYPE_FUSION = 0x40
TYPE_RITUAL = 0x80
TYPE_SYNCHRO = 0x2000
TYPE_XYZ = 0x800000
TYPE_PENDULUM = 0x1000000
TYPE_LINK = 0x4000000

CARD_TYPE_MASKS: dict[str, int] = {
    "monster": TYPE_MONSTER,
    "spell": TYPE_SPELL,
    "trap": TYPE_TRAP,
    "fusion": TYPE_FUSION,
    "ritual": TYPE_RITUAL,
    "synchro": TYPE_SYNCHRO,
    "xyz": TYPE_XYZ,
    "pendulum": TYPE_PENDULUM,
    "link": TYPE_LINK,
}

# Curated showcase of 21 iconic official cards spanning Spells, Traps, handtraps,
# searchers, and Extra Deck / Ritual summon mechanics.
STAPLE_SHOWCASE_ENTRIES: tuple[tuple[int, str], ...] = (
    (24094653, "Polymerization"),
    (32807846, "Reinforcement of the Army"),
    (97077563, "Call of the Haunted"),
    (14558127, "Ash Blossom & Joyous Spring"),
    (97268402, "Effect Veiler"),
    (10045474, "Infinite Impermanence"),
    (23434538, 'Maxx "C"'),
    (55144522, "Pot of Greed"),
    (83764718, "Monster Reborn"),
    (53129443, "Dark Hole"),
    (5318639, "Mystical Space Typhoon"),
    (44095762, "Mirror Force"),
    (41420027, "Solemn Judgment"),
    (26202165, "Sangan"),
    (10802915, "Tour Guide From the Underworld"),
    (23995346, "Blue-Eyes Ultimate Dragon"),
    (44508094, "Stardust Dragon"),
    (84013237, "Number 39: Utopia"),
    (1861629, "Decode Talker"),
    (55761792, "Black Luster Ritual"),
    (40619825, "Axe of Despair"),
)

STAPLE_SHOWCASE_PASSCODES: tuple[int, ...] = tuple(
    code for code, _ in STAPLE_SHOWCASE_ENTRIES
)
STAPLE_SHOWCASE_TITLES: dict[int, str] = dict(STAPLE_SHOWCASE_ENTRIES)
_STAPLE_PASSCODE_SET: frozenset[int] = frozenset(STAPLE_SHOWCASE_PASSCODES)
_STAPLE_ORDER_INDEX: dict[int, int] = {
    code: idx for idx, code in enumerate(STAPLE_SHOWCASE_PASSCODES)
}

_SCRIPT_CACHE_LOCK = threading.Lock()
_SCRIPT_CACHE_KEY: tuple[tuple[str, int], ...] | None = None
_SCRIPT_CACHE_INDEX: dict[int, Path] = {}

OFFICIAL_ART_CDN_TEMPLATE = "https://images.ygoprodeck.com/images/cards_small/{code}.jpg"
OFFICIAL_ART_FULL_CDN_TEMPLATE = "https://images.ygoprodeck.com/images/cards/{code}.jpg"
OFFICIAL_SCRIPT_RAW_BASE = (
    "https://raw.githubusercontent.com/ProjectIgnis/CardScripts/master/official/"
)

_UNSET: Any = object()
_WEB_ASSETS_LOCK = threading.RLock()
_WEB_ASSET_CDB_PATH: Path | None = None
_WEB_ASSET_SCRIPTS_DIRS: tuple[Path, ...] | None = None
_WEB_ASSET_SCRIPT_RAW_BASE: str | None = None
_WEB_ASSET_ART_CDN_TEMPLATE: str | None = None
_WEB_ASSET_ART_FULL_CDN_TEMPLATE: str | None = None

_ART_SUFFIXES = (".png", ".jpg", ".jpeg")
_NESTED_STEP_LIST_KEYS = (
    "then_steps",
    "else_steps",
    "steps",
    "first_steps",
    "next_steps",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _resolve_profile(profile_root: Path | str | None) -> Path:
    if profile_root is not None:
        return ensure_safe_profile(profile_root)
    return ensure_safe_profile(DEFAULT_PROFILE)


def _parse_script_dirs_value(raw: str | Path | Sequence[str | Path]) -> list[Path]:
    if isinstance(raw, Path):
        return [raw.expanduser().resolve()]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        cand = Path(text).expanduser()
        if cand.is_dir() or os.pathsep not in text:
            return [cand.resolve()]
        return [
            Path(part.strip()).expanduser().resolve()
            for part in text.split(os.pathsep)
            if part.strip()
        ]
    out: list[Path] = []
    for part in raw:
        text = str(part).strip()
        if text:
            out.append(Path(text).expanduser().resolve())
    return out


def _invalidate_script_cache() -> None:
    global _SCRIPT_CACHE_KEY
    with _SCRIPT_CACHE_LOCK:
        _SCRIPT_CACHE_KEY = None


def set_official_web_assets(
    cdb_path: str | Path | None = _UNSET,
    scripts_dir: str | Path | Sequence[str | Path] | None = _UNSET,
    script_raw_base: str | None = _UNSET,
    art_cdn_template: str | None = _UNSET,
    art_full_cdn_template: str | None = _UNSET,
) -> dict[str, Any]:
    """Configure or clear runtime overrides for official web assets (CDB, scripts, CDN templates)."""
    global _WEB_ASSET_CDB_PATH
    global _WEB_ASSET_SCRIPTS_DIRS
    global _WEB_ASSET_SCRIPT_RAW_BASE
    global _WEB_ASSET_ART_CDN_TEMPLATE
    global _WEB_ASSET_ART_FULL_CDN_TEMPLATE

    with _WEB_ASSETS_LOCK:
        if cdb_path is not _UNSET:
            if cdb_path is None or (isinstance(cdb_path, str) and not cdb_path.strip()):
                _WEB_ASSET_CDB_PATH = None
            else:
                _WEB_ASSET_CDB_PATH = Path(cdb_path).expanduser().resolve()

        if scripts_dir is not _UNSET:
            if scripts_dir is None or (isinstance(scripts_dir, str) and not scripts_dir.strip()):
                _WEB_ASSET_SCRIPTS_DIRS = None
            else:
                parsed = _parse_script_dirs_value(scripts_dir)
                _WEB_ASSET_SCRIPTS_DIRS = tuple(parsed) if parsed else None

        if script_raw_base is not _UNSET:
            text = str(script_raw_base).strip() if script_raw_base is not None else ""
            _WEB_ASSET_SCRIPT_RAW_BASE = text or None

        if art_cdn_template is not _UNSET:
            text = str(art_cdn_template).strip() if art_cdn_template is not None else ""
            _WEB_ASSET_ART_CDN_TEMPLATE = text or None

        if art_full_cdn_template is not _UNSET:
            text = str(art_full_cdn_template).strip() if art_full_cdn_template is not None else ""
            _WEB_ASSET_ART_FULL_CDN_TEMPLATE = text or None

    _invalidate_script_cache()
    return get_official_web_assets()


def reset_official_web_assets() -> dict[str, Any]:
    """Clear all programmatic official web asset overrides."""
    return set_official_web_assets(
        cdb_path=None,
        scripts_dir=None,
        script_raw_base=None,
        art_cdn_template=None,
        art_full_cdn_template=None,
    )


def _get_script_raw_base() -> str:
    with _WEB_ASSETS_LOCK:
        override = _WEB_ASSET_SCRIPT_RAW_BASE
    if override:
        return override.rstrip("/") + "/"
    env_base = os.environ.get("EDOPRO_OFFICIAL_RAW_BASE", "").strip()
    if env_base:
        return env_base.rstrip("/") + "/"
    return OFFICIAL_SCRIPT_RAW_BASE


def _get_art_cdn_templates() -> tuple[str, str]:
    with _WEB_ASSETS_LOCK:
        art_tmpl = _WEB_ASSET_ART_CDN_TEMPLATE
        art_full_tmpl = _WEB_ASSET_ART_FULL_CDN_TEMPLATE
    if not art_tmpl:
        art_tmpl = (
            os.environ.get("EDOPRO_OFFICIAL_ART_CDN_TEMPLATE", "").strip()
            or OFFICIAL_ART_CDN_TEMPLATE
        )
    if not art_full_tmpl:
        art_full_tmpl = (
            os.environ.get("EDOPRO_OFFICIAL_ART_FULL_CDN_TEMPLATE", "").strip()
            or OFFICIAL_ART_FULL_CDN_TEMPLATE
        )
    return art_tmpl, art_full_tmpl


def get_official_web_assets() -> dict[str, Any]:
    """Return the effective official web asset configuration."""
    with _WEB_ASSETS_LOCK:
        override_cdb = _WEB_ASSET_CDB_PATH
        override_dirs = _WEB_ASSET_SCRIPTS_DIRS
    art_tmpl, art_full_tmpl = _get_art_cdn_templates()
    return {
        "cdb_path": str(override_cdb) if override_cdb is not None else os.environ.get("EDOPRO_OFFICIAL_CDB", ""),
        "scripts_dirs": (
            [str(p) for p in override_dirs]
            if override_dirs is not None
            else [str(p) for p in _parse_script_dirs_value(os.environ.get("EDOPRO_OFFICIAL_SCRIPTS", ""))]
        ),
        "script_raw_base": _get_script_raw_base(),
        "art_cdn_template": art_tmpl,
        "art_full_cdn_template": art_full_tmpl,
    }


def find_official_cdb(profile_root: Path | str | None = None) -> Path | None:
    """Locate the official EDOPro cards.cdb file if available."""
    candidates: list[Path] = []

    with _WEB_ASSETS_LOCK:
        override_cdb = _WEB_ASSET_CDB_PATH
    if override_cdb is not None:
        candidates.append(override_cdb)

    env_cdb = os.environ.get("EDOPRO_OFFICIAL_CDB", "").strip()
    if env_cdb:
        candidates.append(Path(env_cdb).expanduser().resolve())

    web_mode = is_web_runtime()
    if not web_mode:
        candidates.append((ROES_ROOT / "vendor" / "BabelCDB" / "cards.cdb").resolve())

    profile = _resolve_profile(profile_root)
    candidates.append((profile / "expansions" / "cards.cdb").resolve())
    if not web_mode:
        candidates.append((REPO_ROOT / "expansions" / "cards.cdb").resolve())

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def find_official_script_dirs(profile_root: Path | str | None = None) -> list[Path]:
    """Locate official card script directories in priority order."""
    raw_candidates: list[Path] = []
    has_explicit_override = False

    with _WEB_ASSETS_LOCK:
        override_dirs = _WEB_ASSET_SCRIPTS_DIRS

    if override_dirs:
        has_explicit_override = True
        for base_dir in override_dirs:
            raw_candidates.append((base_dir / "official").resolve())
            raw_candidates.append(base_dir.resolve())

    env_scripts = os.environ.get("EDOPRO_OFFICIAL_SCRIPTS", "").strip()
    if env_scripts:
        has_explicit_override = True
        for base_dir in _parse_script_dirs_value(env_scripts):
            raw_candidates.append((base_dir / "official").resolve())
            raw_candidates.append(base_dir.resolve())

    if not is_web_runtime() and not has_explicit_override:
        raw_candidates.append((ROES_ROOT / "vendor" / "CardScripts" / "official").resolve())
        raw_candidates.append((ROES_ROOT / "vendor" / "CardScripts" / "unofficial").resolve())

    profile = _resolve_profile(profile_root)
    raw_candidates.append((profile / "script" / "official").resolve())
    raw_candidates.append((profile / "script").resolve())

    dirs: list[Path] = []
    seen: set[Path] = set()
    for cand in raw_candidates:
        if cand.is_dir() and cand not in seen:
            seen.add(cand)
            dirs.append(cand)
    return dirs


def _get_script_cache_dir(profile_root: Path | str | None = None) -> Path:
    with _WEB_ASSETS_LOCK:
        override_dirs = _WEB_ASSET_SCRIPTS_DIRS
    if override_dirs:
        base_dir = override_dirs[0]
        official_sub = base_dir / "official"
        return official_sub.resolve() if official_sub.is_dir() else base_dir.resolve()

    env_scripts = os.environ.get("EDOPRO_OFFICIAL_SCRIPTS", "").strip()
    if env_scripts:
        parsed = _parse_script_dirs_value(env_scripts)
        if parsed:
            base_dir = parsed[0]
            official_sub = base_dir / "official"
            return official_sub.resolve() if official_sub.is_dir() else base_dir.resolve()

    profile = _resolve_profile(profile_root)
    return (profile / "script" / "official").resolve()


def _load_official_script_with_path(
    passcode: int | str,
    *,
    profile_root: Path | str | None = None,
    allow_remote_fetch: bool | None = None,
    timeout: float = 10.0,
) -> tuple[str | None, Path | None]:
    code = _parse_int_filter(passcode)
    if code <= 0:
        raise ValueError(f"Invalid passcode: {passcode!r}")

    script_dirs = find_official_script_dirs(profile_root=profile_root)
    script_index = _get_script_index(script_dirs)
    script_file = script_index.get(code)
    if script_file is None or not script_file.is_file():
        script_file = None
        for sdir in script_dirs:
            cand = sdir / f"c{code}.lua"
            if cand.is_file():
                script_file = cand
                break

    if script_file is not None and script_file.is_file():
        return script_file.read_text(encoding="utf-8", errors="replace"), script_file

    should_fetch = is_web_runtime() if allow_remote_fetch is None else bool(allow_remote_fetch)
    if not should_fetch:
        return None, None

    raw_base = _get_script_raw_base()
    if not raw_base:
        return None, None

    url = f"{raw_base.rstrip('/')}/c{code}.lua"
    try:
        lua_text = http_get_text(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if hasattr(exc, "close"):
            exc.close()
        return None, None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None
    except Exception:
        return None, None

    if not isinstance(lua_text, str) or not lua_text.strip():
        return None, None

    cache_dir = _get_script_cache_dir(profile_root=profile_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (cache_dir / f"c{code}.lua").resolve()
    _atomic_write_text(dest_path, lua_text)
    _invalidate_script_cache()
    return lua_text, dest_path


def load_official_script(
    passcode: int | str,
    profile_root: Path | str | None = None,
    allow_remote_fetch: bool | None = None,
    timeout: float = 10.0,
) -> str | None:
    """Load an official card's Lua script from local cache or remote raw base in web mode."""
    lua_text, _ = _load_official_script_with_path(
        passcode,
        profile_root=profile_root,
        allow_remote_fetch=allow_remote_fetch,
        timeout=timeout,
    )
    return lua_text


def _get_script_index(script_dirs: list[Path]) -> dict[int, Path]:
    """Return a cached mapping of passcode -> Lua script path across script_dirs."""
    global _SCRIPT_CACHE_KEY, _SCRIPT_CACHE_INDEX

    sig_parts: list[tuple[str, int]] = []
    for sdir in script_dirs:
        try:
            mtime_ns = sdir.stat().st_mtime_ns
        except OSError:
            mtime_ns = -1
        sig_parts.append((str(sdir), mtime_ns))
    cache_key = tuple(sig_parts)

    with _SCRIPT_CACHE_LOCK:
        if _SCRIPT_CACHE_KEY == cache_key:
            return _SCRIPT_CACHE_INDEX

        index: dict[int, Path] = {}
        for sdir in script_dirs:
            try:
                with os.scandir(sdir) as it:
                    for entry in it:
                        name = entry.name
                        if (
                            name.startswith("c")
                            and name.endswith(".lua")
                            and len(name) > 5
                            and name[1:-4].isdigit()
                        ):
                            code = int(name[1:-4])
                            index.setdefault(code, Path(entry.path))
            except OSError:
                continue

        _SCRIPT_CACHE_KEY = cache_key
        _SCRIPT_CACHE_INDEX = index
        return index


def _open_cdb_readonly(cdb_path: Path) -> sqlite3.Connection:
    uri = f"{cdb_path.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_int_filter(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return 0
        try:
            if raw.lower().startswith(("0x", "-0x")):
                return int(raw, 16)
            return int(raw, 10)
        except ValueError:
            return 0
    return 0


def _resolve_card_type_mask(card_type: str | int | None) -> int:
    if card_type is None or isinstance(card_type, bool):
        return 0
    if isinstance(card_type, int):
        return max(0, card_type)
    raw = str(card_type).strip().lower()
    if not raw or raw == "all":
        return 0
    if raw in CARD_TYPE_MASKS:
        return CARD_TYPE_MASKS[raw]
    parsed = _parse_int_filter(raw)
    if parsed > 0:
        return parsed
    raise ValueError(
        f"Unsupported card_type {card_type!r}; expected one of {sorted(CARD_TYPE_MASKS)}"
    )


def _trim_cdb_strings(raw_strs: tuple[Any, ...] | list[Any]) -> list[str]:
    """Convert str1..str16 columns into a list, stripping trailing empty entries."""
    out = [str(val or "") for val in raw_strs[:16]]
    while out and out[-1] == "":
        out.pop()
    return out


def _find_official_pics_dirs(profile_root: Path | str | None = None) -> list[Path]:
    candidates: list[Path] = []
    profile = _resolve_profile(profile_root)
    candidates.append((profile / "pics").resolve())
    if not is_web_runtime():
        candidates.append((ROES_ROOT / "vendor" / "pics").resolve())
        candidates.append((ROES_ROOT / "pics").resolve())
        candidates.append((REPO_ROOT / "pics").resolve())
    dirs: list[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        if cand.is_dir() and cand not in seen:
            seen.add(cand)
            dirs.append(cand)
    return dirs


def _find_local_official_art(code: int, pics_dirs: Sequence[Path]) -> Path | None:
    for pdir in pics_dirs:
        art = _find_art_path(pdir, code)
        if art is not None:
            return art
    return None


def _format_art_url(template: str, code: int) -> str:
    if "{code}" in template or "{passcode}" in template:
        return template.format(code=code, passcode=code)
    if "{}" in template:
        return template.format(code)
    return template


def _row_to_official_card(
    row: tuple[Any, ...],
    script_index: dict[int, Path],
    *,
    include_strings: bool = False,
    pics_dirs: Sequence[Path] = (),
    art_templates: tuple[str, str] | None = None,
) -> dict[str, Any]:
    code = int(row[0])
    card_type = int(row[4] or 0)
    raw_level = int(row[7] or 0)
    is_pendulum = bool(card_type & TYPE_PENDULUM)
    desc = str(row[12] or "")

    card: dict[str, Any] = {
        "passcode": code,
        "ot": int(row[1] or 0),
        "alias": int(row[2] or 0),
        "setcode": int(row[3] or 0),
        "type": card_type,
        "atk": int(row[5] or 0),
        "def": int(row[6] or 0),
        # EDOPro packs Pendulum scales in the upper 16 bits of datas.level.
        "level": raw_level & 0xFF,
        "lscale": ((raw_level >> 24) & 0xFF) if is_pendulum else None,
        "rscale": ((raw_level >> 16) & 0xFF) if is_pendulum else None,
        "race": int(row[8] or 0),
        "attribute": int(row[9] or 0),
        "category": int(row[10] or 0),
        "name": str(row[11] or f"Card {code}"),
        "desc": desc,
        "effect_text": desc,
        "has_script": code in script_index,
        "is_staple": code in _STAPLE_PASSCODE_SET,
    }
    local_art = _find_local_official_art(code, pics_dirs) if pics_dirs else None
    if local_art is not None:
        card["has_art"] = True
        card["art_path"] = str(local_art)
    else:
        art_tmpl, art_full_tmpl = art_templates if art_templates is not None else _get_art_cdn_templates()
        if art_tmpl:
            card["art_url"] = _format_art_url(art_tmpl, code)
        if art_full_tmpl:
            card["art_full_url"] = _format_art_url(art_full_tmpl, code)
    if code in STAPLE_SHOWCASE_TITLES:
        card["staple_title"] = STAPLE_SHOWCASE_TITLES[code]
    if include_strings:
        card["strings"] = _trim_cdb_strings(row[13:29])
    return card


def search_official_cards(
    query: str = "",
    card_type: str = "",
    attribute: int = 0,
    race: int = 0,
    limit: int = 30,
    offset: int = 0,
    staples_only: bool = False,
    profile_root: Path | str | None = None,
) -> dict[str, Any]:
    """Search official cards in cards.cdb with parameterized SQLite filters."""
    eff_limit = max(1, min(int(limit or 30), 200))
    eff_offset = max(0, int(offset or 0))
    type_mask = _resolve_card_type_mask(card_type)
    attr_mask = _parse_int_filter(attribute)
    race_mask = _parse_int_filter(race)
    q_text = str(query or "").strip()

    cdb_path = find_official_cdb(profile_root=profile_root)
    if cdb_path is None:
        return {
            "ok": True,
            "available": False,
            "cdb_path": None,
            "total": 0,
            "limit": eff_limit,
            "offset": eff_offset,
            "items": [],
            "staples": [],
        }

    script_dirs = find_official_script_dirs(profile_root=profile_root)
    script_index = _get_script_index(script_dirs)
    pics_dirs = _find_official_pics_dirs(profile_root=profile_root)
    art_templates = _get_art_cdn_templates()

    where_clauses: list[str] = []
    params: list[Any] = []

    if q_text:
        like_pat = f"%{_escape_like(q_text)}%"
        if q_text.isdigit():
            where_clauses.append(
                "(d.id = ? OR t.name LIKE ? ESCAPE '\\' OR t.desc LIKE ? ESCAPE '\\')"
            )
            params.extend([int(q_text), like_pat, like_pat])
        else:
            where_clauses.append("(t.name LIKE ? ESCAPE '\\' OR t.desc LIKE ? ESCAPE '\\')")
            params.extend([like_pat, like_pat])

    if type_mask:
        where_clauses.append("(d.type & ?) != 0")
        params.append(type_mask)
    if attr_mask:
        where_clauses.append("(d.attribute & ?) != 0")
        params.append(attr_mask)
    if race_mask:
        where_clauses.append("(d.race & ?) != 0")
        params.append(race_mask)
    if staples_only:
        placeholders = ",".join("?" for _ in STAPLE_SHOWCASE_PASSCODES)
        where_clauses.append(f"d.id IN ({placeholders})")
        params.extend(STAPLE_SHOWCASE_PASSCODES)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    select_cols = (
        "d.id, d.ot, d.alias, d.setcode, d.type, d.atk, d.def, d.level, "
        "d.race, d.attribute, d.category, COALESCE(t.name, ''), COALESCE(t.desc, '')"
    )

    conn = _open_cdb_readonly(cdb_path)
    try:
        total_row = conn.execute(
            f"SELECT COUNT(*) FROM datas d JOIN texts t ON d.id = t.id {where_sql}",
            params,
        ).fetchone()
        total = int(total_row[0]) if total_row else 0

        if staples_only:
            rows = conn.execute(
                f"SELECT {select_cols} FROM datas d JOIN texts t ON d.id = t.id {where_sql}",
                params,
            ).fetchall()
            rows.sort(key=lambda r: _STAPLE_ORDER_INDEX.get(int(r[0]), 9999))
            paged_rows = rows[eff_offset : eff_offset + eff_limit]
        else:
            if q_text:
                order_sql = (
                    "ORDER BY CASE WHEN LOWER(t.name) = LOWER(?) THEN 0 "
                    "WHEN LOWER(t.name) LIKE LOWER(?) ESCAPE '\\' THEN 1 ELSE 2 END, "
                    "t.name ASC, d.id ASC"
                )
                order_params: list[Any] = [q_text, f"{_escape_like(q_text)}%"]
            else:
                order_sql = "ORDER BY d.id ASC"
                order_params = []

            paged_rows = conn.execute(
                f"SELECT {select_cols} FROM datas d JOIN texts t ON d.id = t.id "
                f"{where_sql} {order_sql} LIMIT ? OFFSET ?",
                [*params, *order_params, eff_limit, eff_offset],
            ).fetchall()

        items = [
            _row_to_official_card(
                row,
                script_index,
                pics_dirs=pics_dirs,
                art_templates=art_templates,
            )
            for row in paged_rows
        ]

        staple_placeholders = ",".join("?" for _ in STAPLE_SHOWCASE_PASSCODES)
        staple_rows = conn.execute(
            f"SELECT {select_cols} FROM datas d JOIN texts t ON d.id = t.id "
            f"WHERE d.id IN ({staple_placeholders})",
            list(STAPLE_SHOWCASE_PASSCODES),
        ).fetchall()
        staple_rows.sort(key=lambda r: _STAPLE_ORDER_INDEX.get(int(r[0]), 9999))
        staples = [
            _row_to_official_card(
                row,
                script_index,
                pics_dirs=pics_dirs,
                art_templates=art_templates,
            )
            for row in staple_rows
        ]
    finally:
        conn.close()

    return {
        "ok": True,
        "available": True,
        "cdb_path": str(cdb_path),
        "total": total,
        "limit": eff_limit,
        "offset": eff_offset,
        "items": items,
        "staples": staples,
    }


def compute_program_coverage(program: dict[str, Any] | VisualCardProgram | None) -> dict[str, Any]:
    """Recursively measure visual preset coverage vs. raw Lua/fallback steps in a program."""
    if hasattr(program, "to_dict"):
        prog_dict: dict[str, Any] = program.to_dict()  # type: ignore[union-attr]
    elif isinstance(program, dict):
        prog_dict = program
    else:
        prog_dict = {}

    total_steps = 0
    preset_steps = 0
    raw_lua_count = 0
    custom_cond_count = 0
    psct_fallback_count = 0

    def _walk_step(step: Any) -> None:
        nonlocal total_steps, preset_steps, raw_lua_count, custom_cond_count, psct_fallback_count
        if not isinstance(step, dict):
            return

        bid = str(step.get("block_id") or "").strip()
        if bid:
            total_steps += 1
            if bid == "builtin:raw_lua":
                raw_lua_count += 1
            elif bid == "builtin:cond_custom_lua":
                custom_cond_count += 1
            elif bid == "builtin:psct_fallback":
                psct_fallback_count += 1
            else:
                preset_steps += 1

        cond_sock = step.get("condition_socket")
        if isinstance(cond_sock, dict):
            _walk_step(cond_sock)
        elif isinstance(cond_sock, list):
            for sub in cond_sock:
                _walk_step(sub)

        for key in _NESTED_STEP_LIST_KEYS:
            sub_list = step.get(key)
            if isinstance(sub_list, list):
                for sub in sub_list:
                    _walk_step(sub)

        branches = step.get("branches")
        if isinstance(branches, dict):
            for bval in branches.values():
                if isinstance(bval, list):
                    for sub in bval:
                        _walk_step(sub)
                elif isinstance(bval, dict):
                    _walk_step(bval)

        options = step.get("options")
        if isinstance(options, list):
            for opt in options:
                if isinstance(opt, dict):
                    if "block_id" in opt:
                        _walk_step(opt)
                    opt_steps = opt.get("steps")
                    if isinstance(opt_steps, list):
                        for sub in opt_steps:
                            _walk_step(sub)
                elif isinstance(opt, list):
                    for sub in opt:
                        _walk_step(sub)
        elif isinstance(options, dict):
            for oval in options.values():
                if isinstance(oval, list):
                    for sub in oval:
                        _walk_step(sub)
                elif isinstance(oval, dict):
                    _walk_step(oval)

    effects = prog_dict.get("effects")
    if isinstance(effects, list):
        for eff in effects:
            if not isinstance(eff, dict):
                continue
            lane_steps = 0
            for lane_name in ("conditions", "costs", "targets", "operations"):
                lane = eff.get(lane_name)
                if isinstance(lane, list):
                    lane_steps += len(lane)
                    for step in lane:
                        _walk_step(step)
            # Bespoke continuous/extra-setter effects emit raw_lua directly on the effect.
            if lane_steps == 0 and isinstance(eff.get("raw_lua"), str) and eff["raw_lua"].strip():
                total_steps += 1
                raw_lua_count += 1

    is_fully_visual = raw_lua_count == 0 and total_steps > 0
    visual_coverage_pct = (
        100.0
        if total_steps == 0
        else round(((total_steps - raw_lua_count) / total_steps) * 100.0, 1)
    )

    return {
        "total_steps": total_steps,
        "preset_steps": preset_steps,
        "raw_lua_count": raw_lua_count,
        "custom_cond_count": custom_cond_count,
        "psct_fallback_count": psct_fallback_count,
        "is_fully_visual": is_fully_visual,
        "visual_coverage_pct": visual_coverage_pct,
    }


def _call_program_to_psct(
    program: dict[str, Any], block_registry: BlockRegistry | None = None
) -> dict[str, Any]:
    from studio.compiler import psct_translator

    fn = getattr(psct_translator, "program_to_psct", None) or blocks_to_psct
    return fn(program, block_registry=block_registry)


def inspect_official_card(
    passcode: int | str,
    profile_root: Path | str | None = None,
    allow_remote_fetch: bool | None = None,
) -> dict[str, Any]:
    """Fetch official card metadata, parse its Lua script (if any), and compute coverage."""
    code = _parse_int_filter(passcode)
    if code <= 0:
        raise ValueError(f"Invalid passcode: {passcode!r}")

    cdb_path = find_official_cdb(profile_root=profile_root)
    if cdb_path is None:
        raise FileNotFoundError("Official cards.cdb could not be located")

    script_dirs = find_official_script_dirs(profile_root=profile_root)
    script_index = _get_script_index(script_dirs)
    pics_dirs = _find_official_pics_dirs(profile_root=profile_root)
    art_templates = _get_art_cdn_templates()

    str_cols = ", ".join(f"COALESCE(t.str{i}, '')" for i in range(1, 17))
    sql = (
        "SELECT d.id, d.ot, d.alias, d.setcode, d.type, d.atk, d.def, d.level, "
        "d.race, d.attribute, d.category, COALESCE(t.name, ''), COALESCE(t.desc, ''), "
        f"{str_cols} "
        "FROM datas d JOIN texts t ON d.id = t.id WHERE d.id = ?"
    )

    conn = _open_cdb_readonly(cdb_path)
    try:
        row = conn.execute(sql, (code,)).fetchone()
    finally:
        conn.close()

    if row is None:
        raise KeyError(f"Official card {code} not found in {cdb_path}")

    card = _row_to_official_card(
        row,
        script_index,
        include_strings=True,
        pics_dirs=pics_dirs,
        art_templates=art_templates,
    )
    loaded_lua, script_file = _load_official_script_with_path(
        code,
        profile_root=profile_root,
        allow_remote_fetch=allow_remote_fetch,
    )
    has_script = loaded_lua is not None and script_file is not None
    card["has_script"] = has_script
    lua_source = loaded_lua or ""

    registry = BlockRegistry(include_defaults=True)
    if has_script:
        program = parse_lua_to_program(
            lua_source,
            passcode=code,
            name=card["name"],
            block_registry=registry,
        )
    else:
        program = VisualCardProgram(
            version=1,
            passcode=code,
            name=card["name"],
        ).to_dict()

    coverage = compute_program_coverage(program)
    generated_psct = _call_program_to_psct(program, block_registry=registry)

    return {
        "ok": True,
        "card": card,
        "has_script": has_script,
        "script_path": str(script_file) if has_script and script_file is not None else None,
        "lua_source": lua_source,
        "program": program,
        "generated_psct": generated_psct,
        "coverage": coverage,
    }


def _parse_workspace_key(workspace_key: str) -> tuple[str, str, str]:
    raw = str(workspace_key or "").strip()
    if not raw:
        raise ValueError("workspace_key cannot be empty")
    if "/" in raw:
        c_raw, p_raw = raw.split("/", 1)
    elif "__" in raw:
        c_raw, p_raw = raw.split("__", 1)
    else:
        raise ValueError(
            f"workspace_key must be '<creator_id>/<pack_id>' or '<creator_id>__<pack_id>', got {workspace_key!r}"
        )
    cid = normalize_id(c_raw)
    pid = normalize_id(p_raw)
    errs = validate_id(cid, "creator_id") + validate_id(pid, "pack_id")
    if errs:
        raise ValueError("; ".join(errs))
    return cid, pid, pack_key(cid, pid)


def _resolve_workspace_root(
    profile_root: Path | str | None,
    paths: Any,
    dir_name: str,
) -> Path:
    if paths is not None:
        for attr in ("workspace_root", "workspaces_dir", "packs_dir"):
            val = getattr(paths, attr, None)
            if val is not None:
                return ensure_safe_profile(val)
        prof_attr = getattr(paths, "profile", None) or getattr(paths, "profile_root", None)
        if prof_attr is not None:
            return (ensure_safe_profile(prof_attr) / LOCAL_WORKSPACE_REL / "packs").resolve()
        if isinstance(paths, (str, Path)):
            p = ensure_safe_profile(paths)
            if (p / dir_name).is_dir():
                return p
            return (p / LOCAL_WORKSPACE_REL / "packs").resolve()
    profile = _resolve_profile(profile_root)
    return (profile / LOCAL_WORKSPACE_REL / "packs").resolve()


def _allocate_next_passcode(manifest: dict[str, Any], creator_id: str) -> int:
    pb = manifest.get("passcode_block")
    if isinstance(pb, dict) and "start" in pb and "end" in pb:
        start = int(pb["start"])
        end = int(pb["end"])
    elif isinstance(pb, dict) and "block_start" in pb and "block_end" in pb:
        start = int(pb["block_start"])
        end = int(pb["block_end"])
    else:
        pb = derive_creator_passcode_block(str(manifest.get("creator_id") or creator_id))
        manifest["passcode_block"] = pb
        start = int(pb["start"])
        end = int(pb["end"])

    used = {int(c["passcode"]) for c in manifest.get("cards", []) if "passcode" in c}
    for code in range(start, end + 1):
        if code not in used:
            return code
    raise RuntimeError(f"All passcodes in block {start}..{end} are exhausted for {creator_id}")


def _rewrite_lua_header(
    lua_source: str,
    *,
    cloned_name: str,
    new_passcode: int,
    official_name: str,
    official_passcode: int,
) -> str:
    """Replace leading single-line comment headers with cloned card metadata."""
    header = [
        f"-- {cloned_name} ({new_passcode})",
        f"-- Cloned from {official_name} ({official_passcode})",
    ]
    if not lua_source.strip():
        return "\n".join([*header, "local s,id=GetID()", "function s.initial_effect(c)", "end", ""])

    lines = lua_source.splitlines()
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if stripped == "" or (stripped.startswith("--") and not stripped.startswith("--[[")):
            idx += 1
        else:
            break
    body_lines = lines[idx:] if idx < len(lines) else lines
    return "\n".join([*header, *body_lines]).rstrip() + "\n"


def _find_art_path(pics_dir: Path, passcode: int) -> Path | None:
    for ext in _ART_SUFFIXES:
        cand = pics_dir / f"{passcode}{ext}"
        if cand.is_file():
            return cand
    return None


def clone_official_card_to_workspace(
    passcode: int | str,
    workspace_key: str,
    new_name: str | None = None,
    profile_root: Path | str | None = None,
    paths: Any = None,
) -> dict[str, Any]:
    """Clone an official card into a creator workspace pack with a newly allocated passcode."""
    inspected = inspect_official_card(passcode, profile_root=profile_root)
    official_card = inspected["card"]

    cid, pid, canonical_key = _parse_workspace_key(workspace_key)
    dir_name = pack_dir_name(cid, pid)
    ws_root = _resolve_workspace_root(profile_root, paths, dir_name)
    ws_dir = (ws_root / dir_name).resolve()
    if not ws_dir.is_relative_to(ws_root.resolve()):
        raise ValueError(f"Unsafe workspace pack path: {workspace_key!r}")

    manifest_path = ws_dir / "manifest.json"
    if not manifest_path.is_file():
        alt_path = ws_dir / "workspace.json"
        if alt_path.is_file():
            manifest_path = alt_path
        else:
            raise FileNotFoundError(f"Workspace pack not found: {canonical_key}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Invalid manifest in {ws_dir}")
    if not isinstance(manifest.get("cards"), list):
        manifest["cards"] = []

    new_passcode = _allocate_next_passcode(manifest, str(manifest.get("creator_id") or cid))
    cloned_name = (
        new_name.strip()
        if isinstance(new_name, str) and new_name.strip()
        else f"{official_card['name']} (Clone)"
    )

    program = copy.deepcopy(inspected["program"])
    program["version"] = 1
    program["passcode"] = new_passcode
    program["name"] = cloned_name

    coverage = dict(inspected["coverage"])
    registry = BlockRegistry(pack_dirs=[ws_dir], include_defaults=True)

    if coverage.get("is_fully_visual"):
        lua_source, _ = compile_program_to_lua(program, block_registry=registry)
    else:
        lua_source = _rewrite_lua_header(
            inspected["lua_source"] if inspected.get("has_script") else "",
            cloned_name=cloned_name,
            new_passcode=new_passcode,
            official_name=official_card["name"],
            official_passcode=int(official_card["passcode"]),
        )

    card: dict[str, Any] = {
        "passcode": new_passcode,
        "name": cloned_name,
        "ot": int(official_card.get("ot") or 3),
        "alias": int(official_card.get("alias") or 0),
        "setcode": int(official_card.get("setcode") or 0),
        "type": int(official_card.get("type") or 0x21),
        "atk": int(official_card.get("atk") or 0),
        "def": int(official_card.get("def") or 0),
        "level": int(official_card.get("level") or 0),
        "lscale": official_card.get("lscale"),
        "rscale": official_card.get("rscale"),
        "race": int(official_card.get("race") or 0),
        "attribute": int(official_card.get("attribute") or 0),
        "category": int(official_card.get("category") or 0),
        "limit": 3,
        "strings": list(official_card.get("strings") or []),
        "effect_text": str(official_card.get("desc") or ""),
        "creator": {
            "creator_id": cid,
            "pack_id": pid,
            "source_url": str(manifest.get("source_url") or ""),
        },
        "visual_program": program,
    }

    scripts_dir = ws_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    script_path = scripts_dir / f"c{new_passcode}.lua"
    _atomic_write_text(script_path, lua_source)

    manifest["cards"].append(card)
    manifest["cards"].sort(key=lambda c: int(c["passcode"]))
    manifest["updated_at"] = _utc_now_iso()
    _atomic_write_json(manifest_path, manifest)

    art_path = _find_art_path(ws_dir / "pics", new_passcode)
    enriched_card = dict(card)
    enriched_card["has_script"] = True
    enriched_card["script_path"] = str(script_path)
    enriched_card["has_art"] = art_path is not None
    enriched_card["art_path"] = str(art_path) if art_path is not None else None
    enriched_card["lua_source"] = lua_source

    return {
        "ok": True,
        "workspace_key": canonical_key,
        "passcode": new_passcode,
        "card": enriched_card,
        "coverage": coverage,
    }


__all__ = [
    "CARD_TYPE_MASKS",
    "OFFICIAL_ART_CDN_TEMPLATE",
    "OFFICIAL_ART_FULL_CDN_TEMPLATE",
    "OFFICIAL_SCRIPT_RAW_BASE",
    "STAPLE_SHOWCASE_ENTRIES",
    "STAPLE_SHOWCASE_PASSCODES",
    "STAPLE_SHOWCASE_TITLES",
    "TYPE_FUSION",
    "TYPE_LINK",
    "TYPE_MONSTER",
    "TYPE_PENDULUM",
    "TYPE_RITUAL",
    "TYPE_SPELL",
    "TYPE_SYNCHRO",
    "TYPE_TRAP",
    "TYPE_XYZ",
    "clone_official_card_to_workspace",
    "compute_program_coverage",
    "find_official_cdb",
    "find_official_script_dirs",
    "get_official_web_assets",
    "inspect_official_card",
    "load_official_script",
    "reset_official_web_assets",
    "search_official_cards",
    "set_official_web_assets",
]
