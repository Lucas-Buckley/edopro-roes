#!/usr/bin/env python3
"""Build web-deliverable official EDOPro card database and Lua core script assets."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from studio.core.official_cards import find_official_cdb, find_official_script_dirs  # noqa: E402

DEFAULT_OUTPUT_DIR = _REPO_ROOT / "studio" / "web" / "public" / "assets" / "official"

OFFICIAL_ART_CDN_TEMPLATE = "https://images.ygoprodeck.com/images/cards_small/{code}.jpg"
OFFICIAL_ART_FULL_CDN_TEMPLATE = "https://images.ygoprodeck.com/images/cards/{code}.jpg"
OFFICIAL_SCRIPT_RAW_BASE = (
    "https://raw.githubusercontent.com/ProjectIgnis/CardScripts/master/official/"
)

_CARD_SCRIPT_RE = re.compile(r"^c\d+\.lua$")
_EXACT_CORE_SCRIPTS = frozenset(
    {
        "archetype_setcode_constants.lua",
        "card_counter_constants.lua",
        "cards_specific_functions.lua",
        "chain.lua",
        "constant.lua",
        "debug_utility.lua",
        "deprecated_functions.lua",
        "rankup_functions.lua",
        "utility.lua",
        "utility_unofficial.lua",
    }
)
_CORE_SCRIPT_PREFIXES = ("proc_", "unofficial_proc_", "c_util")
_ZIP_FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_core_lua_filename(name: str, *, include_non_card_root: bool) -> bool:
    if not name.endswith(".lua") or _CARD_SCRIPT_RE.match(name):
        return False
    if include_non_card_root:
        return True
    return name in _EXACT_CORE_SCRIPTS or name.startswith(_CORE_SCRIPT_PREFIXES)


def _expand_script_search_dirs(base_dirs: Sequence[Path]) -> list[Path]:
    expanded: list[Path] = []
    seen: set[Path] = set()

    def _add(candidate: Path) -> None:
        resolved = candidate.resolve()
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            expanded.append(resolved)

    for raw_dir in base_dirs:
        resolved = Path(raw_dir).expanduser().resolve()
        parent = resolved.parent
        if parent != resolved and (
            (parent / "constant.lua").is_file() or (parent / "utility.lua").is_file()
        ):
            _add(parent)
        _add(resolved)
        unofficial_dir = resolved / "unofficial"
        if unofficial_dir.is_dir():
            _add(unofficial_dir)

    return expanded


def collect_core_lua_scripts(
    scripts_dir: Path | str | Sequence[Path | str] | None = None,
) -> dict[str, Path]:
    """Discover and return sorted `{archive_name: source_path}` for core EDOPro Lua scripts."""
    if scripts_dir is None:
        base_dirs = find_official_script_dirs()
    elif isinstance(scripts_dir, (str, Path)):
        base_dirs = [Path(scripts_dir)]
    else:
        base_dirs = [Path(p) for p in scripts_dir]

    search_dirs = _expand_script_search_dirs(base_dirs)
    if not search_dirs:
        raise FileNotFoundError("Could not locate any official CardScripts directory")

    selected: dict[str, Path] = {}
    for sdir in search_dirs:
        has_core_root = (sdir / "constant.lua").is_file() or (sdir / "utility.lua").is_file()
        try:
            entries = sorted(os.scandir(sdir), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            if _is_core_lua_filename(entry.name, include_non_card_root=has_core_root):
                selected.setdefault(entry.name, Path(entry.path).resolve())

    missing_required = [name for name in ("constant.lua", "utility.lua") if name not in selected]
    if missing_required:
        searched_display = ", ".join(str(p) for p in search_dirs)
        raise FileNotFoundError(
            f"Missing required core Lua script(s) {missing_required} in [{searched_display}]"
        )

    return dict(sorted(selected.items(), key=lambda item: item[0]))


def _package_cdb_gz(cdb_path: Path, dest_gz: Path) -> dict[str, Any]:
    resolved_cdb = cdb_path.expanduser().resolve()
    if not resolved_cdb.is_file():
        raise FileNotFoundError(f"Official cards.cdb not found: {resolved_cdb}")

    dest_gz.parent.mkdir(parents=True, exist_ok=True)
    tmp_gz = dest_gz.with_name(f".{dest_gz.name}.tmp")

    with tempfile.TemporaryDirectory(prefix="edopro_web_cdb_") as tmp_dir:
        tmp_cdb = Path(tmp_dir) / "cards-web.cdb"
        shutil.copyfile(resolved_cdb, tmp_cdb)

        conn = sqlite3.connect(str(tmp_cdb))
        try:
            row = conn.execute("SELECT COUNT(*) FROM datas").fetchone()
            card_count = int(row[0]) if row else 0
            conn.execute("VACUUM")
            conn.commit()
        finally:
            conn.close()

        raw_bytes = tmp_cdb.stat().st_size
        raw_sha256 = _sha256_file(tmp_cdb)

        try:
            with tmp_cdb.open("rb") as src_fh, tmp_gz.open("wb") as raw_out:
                with gzip.GzipFile(
                    filename="",
                    mode="wb",
                    compresslevel=9,
                    fileobj=raw_out,
                    mtime=0,
                ) as gz_out:
                    shutil.copyfileobj(src_fh, gz_out, length=1024 * 1024)
            os.replace(tmp_gz, dest_gz)
        except Exception:
            tmp_gz.unlink(missing_ok=True)
            raise

    gz_bytes = dest_gz.stat().st_size
    gz_sha256 = _sha256_file(dest_gz)
    return {
        "card_count": card_count,
        "cdb_gz": {
            "filename": dest_gz.name,
            "sha256": gz_sha256,
            "bytes": gz_bytes,
            "raw_sha256": raw_sha256,
            "raw_bytes": raw_bytes,
        },
    }


def _package_lua_core_zip(core_scripts: dict[str, Path], dest_zip: Path) -> dict[str, Any]:
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    sorted_names = sorted(core_scripts.keys())
    tmp_zip = dest_zip.with_name(f".{dest_zip.name}.tmp")

    try:
        with zipfile.ZipFile(
            tmp_zip,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as zf:
            for name in sorted_names:
                info = zipfile.ZipInfo(filename=name, date_time=_ZIP_FIXED_TIMESTAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, core_scripts[name].read_bytes())
        os.replace(tmp_zip, dest_zip)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise

    return {
        "filename": dest_zip.name,
        "sha256": _sha256_file(dest_zip),
        "bytes": dest_zip.stat().st_size,
        "file_count": len(sorted_names),
        "files": sorted_names,
    }


def build_official_web_assets(
    *,
    cdb_path: Path | str | None = None,
    scripts_dir: Path | str | Sequence[Path | str] | None = None,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Build `cards-web.cdb.gz`, `lua-core.zip`, and `web-assets-manifest.json`."""
    resolved_cdb = Path(cdb_path) if cdb_path is not None else find_official_cdb()
    if resolved_cdb is None or not resolved_cdb.expanduser().is_file():
        raise FileNotFoundError(
            "Official cards.cdb could not be located; pass --cdb or set EDOPRO_OFFICIAL_CDB"
        )

    out_dir = Path(output_dir).expanduser().resolve() if output_dir is not None else DEFAULT_OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    core_scripts = collect_core_lua_scripts(scripts_dir)
    cdb_info = _package_cdb_gz(resolved_cdb, out_dir / "cards-web.cdb.gz")
    lua_zip_info = _package_lua_core_zip(core_scripts, out_dir / "lua-core.zip")

    manifest: dict[str, Any] = {
        "version": 1,
        "generated_at": _utc_now_iso(),
        "card_count": cdb_info["card_count"],
        "cdb_gz": cdb_info["cdb_gz"],
        "lua_core_zip": lua_zip_info,
        "official_art_cdn_template": OFFICIAL_ART_CDN_TEMPLATE,
        "official_art_full_cdn_template": OFFICIAL_ART_FULL_CDN_TEMPLATE,
        "official_script_raw_base": OFFICIAL_SCRIPT_RAW_BASE,
    }

    manifest_path = out_dir / "web-assets-manifest.json"
    tmp_manifest = out_dir / ".web-assets-manifest.json.tmp"
    try:
        tmp_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_manifest, manifest_path)
    except Exception:
        tmp_manifest.unlink(missing_ok=True)
        raise

    return manifest


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Package official EDOPro cards.cdb and core Lua scripts for web delivery."
    )
    parser.add_argument(
        "--cdb",
        type=Path,
        default=None,
        help="Path to official cards.cdb (auto-discovers via find_official_cdb() if omitted).",
    )
    parser.add_argument(
        "--scripts-dir",
        type=Path,
        default=None,
        help="Path to CardScripts directory (auto-discovers via find_official_script_dirs() if omitted).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory for built web assets (default: {DEFAULT_OUTPUT_DIR}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = build_official_web_assets(
        cdb_path=args.cdb,
        scripts_dir=args.scripts_dir,
        output_dir=args.output_dir,
    )
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
