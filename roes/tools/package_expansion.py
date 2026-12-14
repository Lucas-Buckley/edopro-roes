#!/usr/bin/env python3
"""Deterministic ROES private expansion archive builder."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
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


def collect_bundle_entries(root: Path = ROOT) -> list[tuple[str, bytes]]:
    build_dir = root / "build"
    if not (build_dir / "roes.cdb").is_file() or not (build_dir / "strings.conf").is_file() or not (build_dir / "lflist.conf").is_file():
        build_cdb.build_all(root)

    manifest = json.loads((root / "data" / "roes_manifest.json").read_text(encoding="utf-8"))
    entries: dict[str, bytes] = {
        "expansions/roes.cdb": (build_dir / "roes.cdb").read_bytes(),
        "expansions/strings.conf": (build_dir / "strings.conf").read_bytes(),
        "lflists/roes.lflist.conf": (build_dir / "lflist.conf").read_bytes(),
    }

    for lua_path in sorted((root / "scripts").glob("*.lua")):
        entries[f"expansions/script/{lua_path.name}"] = lua_path.read_bytes()

    decks_dir = root / "data" / "decks"
    if decks_dir.is_dir():
        for ydk_path in sorted(decks_dir.glob("*.ydk")):
            entries[f"deck/{ydk_path.name}"] = ydk_path.read_bytes()

    file_hashes = {k: _sha256_bytes(v) for k, v in sorted(entries.items())}
    compat_digest = _sha256_bytes(json.dumps(file_hashes, sort_keys=True).encode("utf-8"))

    bundle_meta = {
        "schema_version": 1,
        "set_code": manifest["set_code"],
        "creator": manifest.get("creator", {}),
        "compat_sha256": compat_digest,
        "files": file_hashes,
    }
    entries["roes-bundle-manifest.json"] = (json.dumps(bundle_meta, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return sorted(entries.items(), key=lambda kv: kv[0])


def package_expansion(root: Path = ROOT, out_dir: Path | None = None) -> dict[str, Any]:
    dist_dir = out_dir or (root / "build" / "dist")
    dist_dir.mkdir(parents=True, exist_ok=True)

    archive_path = dist_dir / "roes-expansion.tar.gz"
    sha_path = dist_dir / "roes-expansion.sha256"

    entries = collect_bundle_entries(root)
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
    archive_path.write_bytes(archive_bytes)
    archive_sha = _sha256_bytes(archive_bytes)
    sha_path.write_text(f"{archive_sha}  {archive_path.name}\n", encoding="utf-8")

    bundle_meta = json.loads(dict(entries)["roes-bundle-manifest.json"].decode("utf-8"))
    return {
        "archive_path": archive_path.as_posix(),
        "sha256_path": sha_path.as_posix(),
        "archive_sha256": archive_sha,
        "compat_sha256": bundle_meta["compat_sha256"],
        "file_count": len(entries),
    }


def main() -> int:
    info = package_expansion(ROOT)
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
