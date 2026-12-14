"""Deterministic replay custom-card snapshot archiver and safe playback extractor."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from studio.core.paths import MATCH_TEMP_REL, REPLAY_TEMP_REL, ensure_safe_profile
from studio.core.registry import inspect_pack_dir, pack_key
from studio.core.schemas import REPLAY_SNAPSHOT_SCHEMA_VERSION, normalize_id

_ARCHIVE_SUFFIX = ".custom_cards.tar.gz"
_MATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_IGNORED_NAMES = {".git", "__pycache__", ".DS_Store"}
_MAX_EXTRACT_BYTES = 512 * 1024 * 1024


def _validate_match_id(match_id: str) -> str:
    if not isinstance(match_id, str) or not match_id.strip():
        raise ValueError("match_id must be a non-empty string")
    cleaned = match_id.strip()
    if ".." in cleaned or "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError(f"Unsafe match_id: {match_id!r}")
    if not _MATCH_ID_RE.match(cleaned):
        raise ValueError(f"Invalid match_id {match_id!r}: must match {_MATCH_ID_RE.pattern}")
    return cleaned


def _ensure_safe_replay_path(replay_path: Path | str) -> Path:
    raw = str(replay_path or "")
    if not raw.strip() or "\x00" in raw:
        raise ValueError(f"Invalid replay_path: {replay_path!r}")
    resolved = ensure_safe_profile(raw)
    if resolved.is_dir():
        raise ValueError(f"replay_path must be a file path, not a directory: {resolved}")
    return resolved


def _archive_path_for_replay(resolved_replay: Path) -> Path:
    if resolved_replay.name.endswith(_ARCHIVE_SUFFIX):
        return resolved_replay
    return Path(f"{resolved_replay}{_ARCHIVE_SUFFIX}")


def _replay_base_path(archive_path: Path) -> Path:
    name = archive_path.name
    if name.endswith(_ARCHIVE_SUFFIX):
        return archive_path.with_name(name[: -len(_ARCHIVE_SUFFIX)])
    return archive_path


def _safe_replay_stem(resolved_replay: Path) -> str:
    archive_path = _archive_path_for_replay(resolved_replay)
    base_name = _replay_base_path(archive_path).name
    stem = Path(base_name).stem or "replay"
    slug = normalize_id(stem) or "replay"
    slug = slug[:48]
    digest = hashlib.sha256(str(archive_path).encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _build_deterministic_targz(entries: list[tuple[str, bytes]]) -> bytes:
    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for arcname, payload in sorted(entries, key=lambda kv: kv[0]):
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(payload)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(payload))

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buf, mtime=0) as gf:
        gf.write(raw_tar.getvalue())
    return gz_buf.getvalue()


def _safe_extract_tar_bytes(archive_bytes: bytes, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    total_bytes = 0

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            raw_name = member.name
            if not raw_name or raw_name == ".":
                continue
            if raw_name.startswith(("/", "\\")) or "\\" in raw_name or "\x00" in raw_name:
                raise ValueError(f"Unsafe archive member path: {raw_name!r}")

            rel = Path(raw_name)
            if rel.is_absolute() or ".." in rel.parts or "." in rel.parts:
                raise ValueError(f"Unsafe archive member path: {raw_name!r}")

            if member.issym() or member.islnk():
                raise ValueError(f"Unsafe link in replay archive: {raw_name!r}")

            if member.isdir():
                continue

            if not member.isfile():
                raise ValueError(f"Unsupported non-regular file in replay archive: {raw_name!r}")

            out_path = (dest_resolved / rel).resolve()
            if not out_path.is_relative_to(dest_resolved):
                raise ValueError(f"Replay archive path escapes target directory: {raw_name!r}")

            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            data = extracted.read(_MAX_EXTRACT_BYTES + 1)
            total_bytes += len(data)
            if total_bytes > _MAX_EXTRACT_BYTES:
                raise ValueError("Replay archive exceeds maximum extraction size")

            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(data)


def _collect_pack_entries(pack_dir: Path, entries: list[tuple[str, bytes]]) -> None:
    pack_resolved = pack_dir.resolve()
    prefix = f"packs/{pack_dir.name}"
    for current_root, dirnames, filenames in os.walk(pack_resolved, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _IGNORED_NAMES and not (Path(current_root) / d).is_symlink()
        )
        rel_parent = Path(current_root).relative_to(pack_resolved)
        for filename in sorted(filenames):
            if filename in _IGNORED_NAMES:
                continue
            src_file = Path(current_root) / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            rel_path = (rel_parent / filename).as_posix()
            entries.append((f"{prefix}/{rel_path}", src_file.read_bytes()))


def archive_match_cards_for_replay(
    profile: Path | str,
    match_id: str,
    replay_path: Path | str,
) -> dict[str, Any]:
    """Archive all packs in cache/match_temp/<match_id>/ into <replay_path>.custom_cards.tar.gz."""
    safe_profile = ensure_safe_profile(profile)
    safe_match_id = _validate_match_id(match_id)
    resolved_replay = _ensure_safe_replay_path(replay_path)
    archive_path = _archive_path_for_replay(resolved_replay)

    match_dir = (safe_profile / MATCH_TEMP_REL / safe_match_id).resolve()
    match_temp_root = (safe_profile / MATCH_TEMP_REL).resolve()
    if not match_dir.is_relative_to(match_temp_root) or not match_dir.is_dir():
        raise FileNotFoundError(f"Match-temp directory not found: {match_dir}")

    pack_dirs = [
        p
        for p in sorted(match_dir.iterdir())
        if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
    ]
    if not pack_dirs:
        raise FileNotFoundError(
            f"No match-temp packs found in {match_dir} to archive for replay"
        )

    entries: list[tuple[str, bytes]] = []
    packs_meta: list[dict[str, Any]] = []
    cards_meta: dict[str, dict[str, Any]] = {}

    for pdir in pack_dirs:
        inspected = inspect_pack_dir(pdir)
        cid = str(inspected["creator_id"])
        pid = str(inspected["pack_id"])
        key = pack_key(cid, pid)
        passcodes = sorted(int(c) for c in inspected.get("passcodes", []))
        packs_meta.append(
            {
                "dir_name": pdir.name,
                "pack_key": key,
                "creator_id": cid,
                "pack_id": pid,
                "display_name": str(inspected.get("display_name") or pid),
                "pack_version": str(inspected.get("pack_version") or "0.0.0"),
                "compat_sha256": str(inspected.get("compat_sha256") or ""),
                "source_url": str(inspected.get("source_url") or ""),
                "passcodes": passcodes,
            }
        )
        for code in passcodes:
            cards_meta[str(code)] = {
                "passcode": code,
                "pack_key": key,
                "creator_id": cid,
                "pack_id": pid,
            }
        _collect_pack_entries(pdir, entries)

    replay_cards = {
        "schema_version": REPLAY_SNAPSHOT_SCHEMA_VERSION,
        "match_id": safe_match_id,
        "replay_name": _replay_base_path(archive_path).name,
        "packs": packs_meta,
        "cards": dict(sorted(cards_meta.items(), key=lambda kv: int(kv[0]))),
    }
    replay_cards_bytes = (
        json.dumps(replay_cards, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    entries.append(("replay_cards.json", replay_cards_bytes))

    archive_bytes = _build_deterministic_targz(entries)
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    _atomic_write_bytes(archive_path, archive_bytes)

    return {
        "ok": True,
        "match_id": safe_match_id,
        "replay_path": str(_replay_base_path(archive_path)),
        "archive_path": str(archive_path),
        "archive_sha256": archive_sha256,
        "size_bytes": len(archive_bytes),
        "pack_count": len(packs_meta),
        "card_count": len(cards_meta),
        "packs": packs_meta,
    }


def extract_replay_cards(
    profile: Path | str,
    replay_path: Path | str,
) -> dict[str, Any]:
    """Safely extract <replay_path>.custom_cards.tar.gz into cache/replay_temp/<safe_stem>/."""
    safe_profile = ensure_safe_profile(profile)
    resolved_replay = _ensure_safe_replay_path(replay_path)
    archive_path = _archive_path_for_replay(resolved_replay)
    if not archive_path.is_file():
        raise FileNotFoundError(f"Replay custom cards archive not found: {archive_path}")

    replay_temp_root = (safe_profile / REPLAY_TEMP_REL).resolve()
    replay_temp_root.mkdir(parents=True, exist_ok=True)
    safe_stem = _safe_replay_stem(resolved_replay)
    target_dir = (replay_temp_root / safe_stem).resolve()
    if not target_dir.is_relative_to(replay_temp_root) or target_dir == replay_temp_root:
        raise ValueError(f"Unsafe replay extraction directory: {target_dir}")

    archive_bytes = archive_path.read_bytes()
    tmp_extract = Path(
        tempfile.mkdtemp(prefix=f".{safe_stem}.extract.", dir=str(replay_temp_root))
    )
    old_backup: Path | None = None
    try:
        _safe_extract_tar_bytes(archive_bytes, tmp_extract)
        if target_dir.exists():
            old_backup = Path(
                tempfile.mkdtemp(prefix=f".{safe_stem}.old.", dir=str(replay_temp_root))
            )
            old_backup.rmdir()
            os.replace(target_dir, old_backup)
        os.replace(tmp_extract, target_dir)
    except Exception:
        if old_backup is not None and old_backup.exists() and not target_dir.exists():
            os.replace(old_backup, target_dir)
        shutil.rmtree(tmp_extract, ignore_errors=True)
        raise
    else:
        if old_backup is not None and old_backup.exists():
            shutil.rmtree(old_backup, ignore_errors=True)

    replay_cards_meta: dict[str, Any] = {}
    rc_file = target_dir / "replay_cards.json"
    if rc_file.is_file():
        loaded = json.loads(rc_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            replay_cards_meta = loaded

    packs_root = target_dir / "packs"
    cdb_paths: list[str] = []
    strings_confs: list[str] = []
    script_dirs: list[str] = []
    pic_dirs: list[str] = []
    lflist_dirs: list[str] = []

    if packs_root.is_dir():
        for pdir in sorted(p for p in packs_root.iterdir() if p.is_dir()):
            cdb_paths.extend(str(p) for p in sorted(pdir.rglob("*.cdb")))
            strings_confs.extend(str(p) for p in sorted(pdir.rglob("strings.conf")))
            sdir = pdir / "script"
            if sdir.is_dir():
                script_dirs.append(str(sdir))
            picdir = pdir / "pics"
            if picdir.is_dir():
                pic_dirs.append(str(picdir))
            lfdir = pdir / "lflists"
            if lfdir.is_dir():
                lflist_dirs.append(str(lfdir))

    return {
        "ok": True,
        "replay_path": str(_replay_base_path(archive_path)),
        "archive_path": str(archive_path),
        "extract_dir": str(target_dir),
        "safe_stem": safe_stem,
        "replay_cards": replay_cards_meta,
        "cdb_paths": sorted(cdb_paths),
        "strings_confs": sorted(strings_confs),
        "script_dirs": sorted(script_dirs),
        "pic_dirs": sorted(pic_dirs),
        "lflist_dirs": sorted(lflist_dirs),
    }


def cleanup_replay_cards(
    profile: Path | str,
    replay_path: Path | str | None = None,
) -> dict[str, Any]:
    """Remove extracted replay_temp directories for one replay or all replays."""
    safe_profile = ensure_safe_profile(profile)
    replay_temp_root = (safe_profile / REPLAY_TEMP_REL).resolve()
    removed: list[str] = []

    if not replay_temp_root.is_dir():
        return {"ok": True, "removed": removed, "count": 0}

    if replay_path is not None:
        resolved_replay = _ensure_safe_replay_path(replay_path)
        safe_stem = _safe_replay_stem(resolved_replay)
        target = (replay_temp_root / safe_stem).resolve()
        if not target.is_relative_to(replay_temp_root) or target == replay_temp_root:
            raise ValueError(f"Unsafe replay_temp target: {target}")
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(safe_stem)
    else:
        for child in sorted(replay_temp_root.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
                removed.append(child.name)

    if replay_temp_root.is_dir() and not any(replay_temp_root.iterdir()):
        replay_temp_root.rmdir()
    cache_root = safe_profile / "cache"
    if cache_root.is_dir() and not any(cache_root.iterdir()):
        cache_root.rmdir()

    return {"ok": True, "removed": removed, "count": len(removed)}


def _peek_replay_cards_json(archive_path: Path) -> dict[str, Any]:
    try:
        with tarfile.open(archive_path, mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.name == "replay_cards.json" and member.isfile():
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        loaded = json.loads(extracted.read().decode("utf-8"))
                        if isinstance(loaded, dict):
                            return loaded
    except (OSError, tarfile.TarError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return {}


def list_replay_archives(profile: Path | str) -> list[dict[str, Any]]:
    """List *.custom_cards.tar.gz replay card archives inside profile/replay(s)."""
    safe_profile = ensure_safe_profile(profile)
    replay_temp_root = (safe_profile / REPLAY_TEMP_REL).resolve()
    archives: list[dict[str, Any]] = []
    seen_paths: set[Path] = set()

    for rel_dir in ("replay", "replays"):
        rdir = safe_profile / rel_dir
        if not rdir.is_dir():
            continue
        for archive_path in sorted(rdir.rglob(f"*{_ARCHIVE_SUFFIX}")):
            resolved_arch = archive_path.resolve()
            if resolved_arch in seen_paths or not archive_path.is_file():
                continue
            seen_paths.add(resolved_arch)
            base_replay = _replay_base_path(resolved_arch)
            safe_stem = _safe_replay_stem(base_replay)
            meta = _peek_replay_cards_json(resolved_arch)
            packs = meta.get("packs") if isinstance(meta.get("packs"), list) else []
            cards = meta.get("cards") if isinstance(meta.get("cards"), dict) else {}
            archives.append(
                {
                    "archive_path": str(resolved_arch),
                    "replay_path": str(base_replay),
                    "replay_exists": base_replay.is_file(),
                    "match_id": str(meta.get("match_id") or ""),
                    "size_bytes": resolved_arch.stat().st_size,
                    "pack_count": len(packs),
                    "card_count": len(cards),
                    "packs": packs,
                    "extracted": (replay_temp_root / safe_stem).is_dir(),
                    "safe_stem": safe_stem,
                }
            )

    return archives


__all__ = [
    "archive_match_cards_for_replay",
    "cleanup_replay_cards",
    "extract_replay_cards",
    "list_replay_archives",
]
