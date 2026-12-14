#!/usr/bin/env python3
"""Safe installer and rollback manager for the ROES private EDOPro expansion."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import package_expansion

MANIFEST_NAME = ".roes_install_manifest.json"
BACKUP_DIR_NAME = ".roes_backup"


def _ensure_safe_target(target: Path) -> Path:
    resolved = target.resolve()
    home = Path.home().resolve()
    for protected in ("Desktop", "Documents", "Downloads"):
        prot_dir = home / protected
        if resolved == prot_dir or prot_dir in resolved.parents:
            raise PermissionError(f"Refusing to touch TCC-protected folder: {resolved}")
    return resolved


def install_expansion(target_dir: Path, root: Path = ROOT) -> dict[str, Any]:
    target = _ensure_safe_target(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    pkg = package_expansion.package_expansion(root)
    archive_path = Path(pkg["archive_path"])

    backup_root = target / BACKUP_DIR_NAME
    if (target / MANIFEST_NAME).is_file():
        rollback_expansion(target)

    installed_files: list[str] = []
    backed_up_files: list[str] = []

    with tarfile.open(archive_path, mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe archive member path: {member.name}")
            dest = target / rel
            if dest.exists():
                bkp = backup_root / rel
                bkp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bkp)
                backed_up_files.append(rel.as_posix())
            dest.parent.mkdir(parents=True, exist_ok=True)
            extracted = tf.extractfile(member)
            assert extracted is not None
            dest.write_bytes(extracted.read())
            installed_files.append(rel.as_posix())

    state = {
        "schema_version": 1,
        "compat_sha256": pkg["compat_sha256"],
        "archive_sha256": pkg["archive_sha256"],
        "installed_files": sorted(installed_files),
        "backed_up_files": sorted(backed_up_files),
    }
    (target / MANIFEST_NAME).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return state


def rollback_expansion(target_dir: Path) -> dict[str, Any]:
    target = _ensure_safe_target(target_dir)
    manifest_path = target / MANIFEST_NAME
    if not manifest_path.is_file():
        return {"status": "nothing_installed", "removed": [], "restored": []}

    state = json.loads(manifest_path.read_text(encoding="utf-8"))
    backup_root = target / BACKUP_DIR_NAME
    removed: list[str] = []
    restored: list[str] = []

    for rel_str in state.get("installed_files", []):
        dest = target / rel_str
        if dest.is_file():
            dest.unlink()
            removed.append(rel_str)

    for rel_str in state.get("backed_up_files", []):
        bkp = backup_root / rel_str
        dest = target / rel_str
        if bkp.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(bkp), str(dest))
            restored.append(rel_str)

    if backup_root.exists():
        shutil.rmtree(backup_root)
    manifest_path.unlink()

    # Prune empty directories created solely by installation
    for subdir in ("expansions/script", "expansions", "lflists", "deck"):
        p = target / subdir
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()

    return {"status": "rolled_back", "removed": removed, "restored": restored}


def check_status(target_dir: Path) -> dict[str, Any]:
    target = _ensure_safe_target(target_dir)
    manifest_path = target / MANIFEST_NAME
    if not manifest_path.is_file():
        return {"installed": False}
    state = json.loads(manifest_path.read_text(encoding="utf-8"))
    meta_path = target / "roes-bundle-manifest.json"
    ok = meta_path.is_file() and all((target / f).is_file() for f in state["installed_files"])
    compat = None
    if meta_path.is_file():
        compat = json.loads(meta_path.read_text(encoding="utf-8")).get("compat_sha256")
    return {
        "installed": ok,
        "compat_sha256": compat,
        "file_count": len(state["installed_files"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install or rollback the ROES expansion")
    parser.add_argument("action", choices=["install", "rollback", "status"])
    parser.add_argument("--target", type=Path, default=ROOT / "local" / "edopro-dev")
    args = parser.parse_args(argv)

    if args.action == "install":
        res = install_expansion(args.target, ROOT)
    elif args.action == "rollback":
        res = rollback_expansion(args.target)
    else:
        res = check_status(args.target)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
