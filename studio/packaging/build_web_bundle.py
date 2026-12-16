#!/usr/bin/env python3
"""Package Studio Python modules and ROES metadata into a self-contained zip bundle for Pyodide."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUTPUT_ZIP = (
    _REPO_ROOT / "studio" / "web" / "public" / "runtime" / "studio_pkg.zip"
)

_STUDIO_TOP_FILES = (
    "__init__.py",
    "server.py",
    "cli.py",
    "web_runtime.py",
)
_STUDIO_SUBPACKAGES = (
    "core",
    "compiler",
    "publish",
    "net",
    "packaging",
)
_EXCLUDED_DIRS = frozenset(
    {
        "__pycache__",
        "tests",
        "web",
        "tunnel",
        "web_edge",
        "wasm_ocgcore",
        "build",
        "docs",
        "node_modules",
        ".git",
    }
)
_EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".zip")
_EXCLUDED_NAMES = frozenset({".DS_Store"})
_ZIP_FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_excluded_path(rel_parts: tuple[str, ...], name: str) -> bool:
    if name in _EXCLUDED_NAMES or name.startswith("."):
        return True
    if name.endswith(_EXCLUDED_SUFFIXES):
        return True
    if any(part in _EXCLUDED_DIRS or part.startswith(".") for part in rel_parts):
        return True
    return False


def collect_bundle_entries(repo_root: Path | None = None) -> dict[str, bytes]:
    """Collect `{archive_rel_path: file_bytes}` for `studio_pkg.zip`."""
    root = (repo_root or _REPO_ROOT).resolve()
    studio_dir = root / "studio"
    roes_dir = root / "roes"
    entries: dict[str, bytes] = {}

    for fname in _STUDIO_TOP_FILES:
        src = studio_dir / fname
        if not src.is_file():
            raise FileNotFoundError(f"Required Studio file missing: {src}")
        entries[f"studio/{fname}"] = src.read_bytes()

    for subpkg in _STUDIO_SUBPACKAGES:
        sub_dir = studio_dir / subpkg
        if not sub_dir.is_dir():
            raise FileNotFoundError(f"Required Studio subpackage missing: {sub_dir}")
        for fpath in sorted(sub_dir.rglob("*")):
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(root)
            if _is_excluded_path(rel.parts[:-1], fpath.name):
                continue
            entries[rel.as_posix()] = fpath.read_bytes()

    roes_init = roes_dir / "__init__.py"
    entries["roes/__init__.py"] = roes_init.read_bytes() if roes_init.is_file() else b""

    for rel_path in (
        "roes/tools/__init__.py",
        "roes/tools/build_cdb.py",
        "roes/tools/manifest_check.py",
        "roes/mechanics.json",
    ):
        src = root / rel_path
        if not src.is_file():
            raise FileNotFoundError(f"Required ROES file missing: {src}")
        entries[rel_path] = src.read_bytes()

    blocks_dir = roes_dir / "blocks"
    if blocks_dir.is_dir():
        for bpath in sorted(blocks_dir.glob("*.block.json")):
            if bpath.is_file():
                entries[bpath.relative_to(root).as_posix()] = bpath.read_bytes()

    return dict(sorted(entries.items()))


def build_web_bundle(
    *,
    repo_root: Path | str | None = None,
    output_zip: Path | str | None = None,
) -> dict[str, Any]:
    """Build deterministic `studio_pkg.zip` and return bundle metadata."""
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else _REPO_ROOT
    dest = (
        Path(output_zip).expanduser().resolve()
        if output_zip is not None
        else DEFAULT_OUTPUT_ZIP
    )
    dest.parent.mkdir(parents=True, exist_ok=True)

    entries = collect_bundle_entries(root)
    tmp_zip = dest.with_name(f".{dest.name}.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for arc_name, payload in entries.items():
                info = zipfile.ZipInfo(arc_name, date_time=_ZIP_FIXED_TIMESTAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, payload)
        os.replace(tmp_zip, dest)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "output_zip": str(dest),
        "bytes": dest.stat().st_size,
        "sha256": _sha256_file(dest),
        "file_count": len(entries),
        "files": list(entries.keys()),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Package Studio Python runtime into studio_pkg.zip for Pyodide web delivery."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=_REPO_ROOT,
        help=f"Repository root directory (default: {_REPO_ROOT}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_ZIP,
        help=f"Destination zip path (default: {DEFAULT_OUTPUT_ZIP}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = build_web_bundle(repo_root=args.repo_root, output_zip=args.output)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
