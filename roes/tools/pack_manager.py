#!/usr/bin/env python3
"""Friend-ID & Custom Pack Subscription Manager for EDOPro profiles."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import build_cdb, pack_registry

SCHEMA_VERSION = 1
PACKS_STATE_REL = Path("config") / "roes_packs.json"
USER_CONFIGS_REL = Path("config") / "user_configs.json"
USER_CONFIGS_BACKUP_REL = Path("config") / ".roes_user_configs.backup.json"
DEFAULT_PROFILE = ROOT / "local" / "edopro-dev"
DEFAULT_VENDOR = ROOT / "vendor"

_GITHUB_SHORTHAND_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAX_HTTP_BYTES = 256 * 1024 * 1024
_HTTP_TIMEOUT_SECONDS = 30
_GIT_TIMEOUT_SECONDS = 120
_IGNORED_COPY_NAMES = {".git", "__pycache__"}


class CollisionError(ValueError):
    """Raised when a pack collides with vendor baselines or subscribed packs."""


def ensure_safe_profile(target: Path) -> Path:
    """Resolve profile path and refuse macOS TCC-protected directories."""
    resolved = Path(target).expanduser().resolve()
    home = Path.home().resolve()
    for protected in ("Desktop", "Documents", "Downloads"):
        prot_dir = home / protected
        if resolved == prot_dir or prot_dir in resolved.parents:
            raise PermissionError(f"Refusing to touch TCC-protected folder: {resolved}")
    return resolved


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, sort_keys=False) + "\n")


def _default_state() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "friends": {},
        "subscriptions": {},
        "managed_repo_paths": [],
        "managed_pic_urls": [],
        "user_configs_backup": None,
    }


def load_state(profile: Path) -> dict[str, Any]:
    """Load config/roes_packs.json from profile, returning normalized state."""
    safe_profile = ensure_safe_profile(profile)
    state_path = safe_profile / PACKS_STATE_REL
    if not state_path.is_file():
        return _default_state()

    raw = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid state file (expected JSON object): {state_path}")
    if raw.get("schema_version") not in (None, SCHEMA_VERSION):
        raise ValueError(
            f"Unsupported roes_packs.json schema_version: {raw.get('schema_version')!r}"
        )

    state = _default_state()
    if isinstance(raw.get("friends"), dict):
        state["friends"] = dict(raw["friends"])
    if isinstance(raw.get("subscriptions"), dict):
        state["subscriptions"] = dict(raw["subscriptions"])
    if isinstance(raw.get("managed_repo_paths"), list):
        state["managed_repo_paths"] = [str(p) for p in raw["managed_repo_paths"] if p]
    if isinstance(raw.get("managed_pic_urls"), list):
        state["managed_pic_urls"] = [str(u) for u in raw["managed_pic_urls"] if u]
    if "user_configs_backup" in raw:
        val = raw["user_configs_backup"]
        state["user_configs_backup"] = str(val) if val is not None else None
    return state


def save_state(profile: Path, state: dict[str, Any]) -> Path:
    """Atomically write config/roes_packs.json inside profile."""
    safe_profile = ensure_safe_profile(profile)
    state_path = safe_profile / PACKS_STATE_REL
    payload = {
        "schema_version": SCHEMA_VERSION,
        "friends": dict(sorted(state.get("friends", {}).items())),
        "subscriptions": dict(sorted(state.get("subscriptions", {}).items())),
        "managed_repo_paths": list(state.get("managed_repo_paths", [])),
        "managed_pic_urls": list(state.get("managed_pic_urls", [])),
        "user_configs_backup": state.get("user_configs_backup"),
    }
    _atomic_write_json(state_path, payload)
    return state_path


def normalize_pic_url(pic_url: str | None) -> str:
    """Normalize a card picture URL template so it contains '{}'."""
    if pic_url is None:
        return ""
    cleaned = pic_url.strip()
    if not cleaned:
        return ""
    if "{}" in cleaned:
        return cleaned
    if cleaned.endswith("/"):
        return f"{cleaned}{{}}.png"
    if cleaned.endswith("/pics"):
        return f"{cleaned}/{{}}.png"
    raise ValueError(
        f"pic_url must contain '{{}}' placeholder or end with '/' or '/pics': {pic_url!r}"
    )


def _resolve_friend_or_source(
    source: str, state: dict[str, Any], pic_url_override: str | None
) -> tuple[str, str | None]:
    friends = state.get("friends", {})
    entry: dict[str, Any] | None = None
    if source in friends:
        entry = friends[source]
    else:
        norm = pack_registry.normalize_id(source)
        if norm and norm in friends:
            entry = friends[norm]

    if entry is None:
        return source, pic_url_override

    resolved_source = str(entry.get("source") or "").strip()
    if not resolved_source:
        raise ValueError(f"Friend entry for {source!r} has an empty source")
    effective_pic = pic_url_override if pic_url_override else (entry.get("pic_url") or None)
    return resolved_source, effective_pic


def _validate_friend_id(friend_id: str) -> str:
    norm = pack_registry.normalize_id(friend_id)
    errors = pack_registry.validate_id(norm, "friend_id")
    if errors:
        raise ValueError("; ".join(errors))
    return norm


def _is_http_url(value: str) -> bool:
    parsed = urllib.parse.urlsplit(value)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _http_get_bytes(url: str) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported HTTP URL: {url!r}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "roes-pack-manager/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_SECONDS) as resp:
        data = resp.read(_MAX_HTTP_BYTES + 1)
    if len(data) > _MAX_HTTP_BYTES:
        raise ValueError(f"HTTP response exceeds {_MAX_HTTP_BYTES} byte limit: {url}")
    return data


def _http_get_json(url: str) -> dict[str, Any]:
    raw = _http_get_bytes(url)
    loaded = json.loads(raw.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected JSON object from {url}")
    return loaded


def _copy_regular_tree(src_dir: Path, dst_dir: Path) -> None:
    """Safely copy regular files from src_dir to dst_dir, skipping symlinks and VCS dirs."""
    src_resolved = src_dir.resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    for current_root, dirnames, filenames in os.walk(src_resolved, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _IGNORED_COPY_NAMES and not (Path(current_root) / d).is_symlink()
        )
        rel_parent = Path(current_root).relative_to(src_resolved)
        for filename in sorted(filenames):
            src_file = Path(current_root) / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            target_file = dst_dir / rel_parent / filename
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, target_file)


def _safe_extract_tar_bytes(archive_bytes: bytes, dest_dir: Path) -> None:
    """Extract a .tar.gz archive into dest_dir, rejecting unsafe paths and links."""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            raw_name = member.name
            if not raw_name or raw_name == ".":
                continue
            if raw_name.startswith(("/", "\\")) or "\\" in raw_name or "\x00" in raw_name:
                raise ValueError(f"Unsafe archive member path: {raw_name!r}")

            rel = Path(raw_name)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe archive member path: {raw_name!r}")

            if member.issym() or member.islnk():
                raise ValueError(f"Unsafe link in archive: {raw_name!r}")

            if not member.isfile():
                continue

            out_path = (dest_resolved / rel).resolve()
            if not out_path.is_relative_to(dest_resolved):
                raise ValueError(f"Archive path escapes staging directory: {raw_name!r}")

            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(extracted.read())

    _flatten_single_wrapper_dir(dest_resolved)


def _flatten_single_wrapper_dir(stage_dir: Path) -> None:
    """Flatten a single wrapper directory or dist pack/ subdirectory if needed."""
    if list(stage_dir.glob("*.cdb")):
        return

    inner_pack = stage_dir / "pack"
    if (stage_dir / "pack.json").is_file() and inner_pack.is_dir() and (
        list(inner_pack.glob("*.cdb")) or (inner_pack / "pack.json").is_file()
    ):
        for item in list(inner_pack.iterdir()):
            dest = stage_dir / item.name
            if dest.exists():
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            shutil.move(str(item), str(dest))
        inner_pack.rmdir()
        for pattern in ("*-pack.tar.gz", "*-pack.sha256"):
            for artifact in stage_dir.glob(pattern):
                if artifact.is_file():
                    artifact.unlink()
        return

    if (stage_dir / "pack.json").is_file():
        return
    children = [p for p in stage_dir.iterdir()]
    if len(children) != 1 or not children[0].is_dir():
        return
    wrapper = children[0]
    if not ((wrapper / "pack.json").is_file() or list(wrapper.glob("*.cdb"))):
        return
    for item in list(wrapper.iterdir()):
        shutil.move(str(item), str(stage_dir / item.name))
    wrapper.rmdir()


def _verify_pack_json_files(stage_dir: Path, pack_meta: dict[str, Any]) -> None:
    """Verify SHA-256 checksums for all files listed in pack_meta['files']."""
    files_map = pack_meta.get("files")
    if not isinstance(files_map, dict):
        return
    stage_resolved = stage_dir.resolve()
    for rel_str, expected_sha in files_map.items():
        if not isinstance(rel_str, str) or not isinstance(expected_sha, str):
            raise ValueError("Invalid files entry in pack.json")
        if rel_str.startswith(("/", "\\")) or "\\" in rel_str:
            raise ValueError(f"Unsafe file path in pack.json: {rel_str!r}")
        rel = Path(rel_str)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError(f"Unsafe file path in pack.json: {rel_str!r}")
        target = (stage_resolved / rel).resolve()
        if not target.is_relative_to(stage_resolved) or not target.is_file():
            raise ValueError(f"Missing pack file declared in pack.json: {rel_str}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest().lower()
        if actual != expected_sha.lower():
            raise ValueError(
                f"SHA-256 mismatch for {rel_str}: expected {expected_sha}, got {actual}"
            )


def _looks_like_git_source(source: str) -> bool:
    stripped = source.strip()
    if not stripped:
        return False
    if _GITHUB_SHORTHAND_RE.fullmatch(stripped):
        local_candidate = Path(stripped).expanduser()
        return not local_candidate.exists()
    if stripped.startswith(("git@", "ssh://", "file://")):
        return True
    if stripped.startswith(("http://", "https://")) and stripped.rstrip("/").endswith(".git"):
        return True
    return False


def _looks_like_hosted_git_repo_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url.rstrip("/"))
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if parsed.netloc.lower() not in ("github.com", "gitlab.com", "codeberg.org", "bitbucket.org"):
        return False
    parts = [p for p in parsed.path.split("/") if p]
    return len(parts) == 2


def _normalize_git_url_and_ids(
    source: str,
    creator_id_override: str | None = None,
    pack_id_override: str | None = None,
) -> tuple[str, str, str]:
    stripped = source.strip()
    inferred_creator = ""
    inferred_pack = ""

    if _GITHUB_SHORTHAND_RE.fullmatch(stripped):
        owner, repo = stripped.split("/", 1)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        normalized_url = f"https://github.com/{owner}/{repo_clean}.git"
        inferred_creator = pack_registry.normalize_id(owner)
        inferred_pack = pack_registry.normalize_id(repo_clean)
    elif stripped.startswith("git@") and ":" in stripped:
        _, _, path_part = stripped.partition(":")
        parts = [p for p in path_part.strip("/").split("/") if p]
        normalized_url = stripped
        if len(parts) >= 2:
            inferred_creator = pack_registry.normalize_id(parts[-2])
            repo_clean = parts[-1][:-4] if parts[-1].endswith(".git") else parts[-1]
            inferred_pack = pack_registry.normalize_id(repo_clean)
        elif parts:
            repo_clean = parts[0][:-4] if parts[0].endswith(".git") else parts[0]
            inferred_pack = pack_registry.normalize_id(repo_clean)
    else:
        parsed = urllib.parse.urlsplit(stripped)
        if parsed.scheme.lower() not in ("http", "https", "file", "ssh"):
            raise ValueError(f"Unsupported git URL: {source!r}")
        normalized_url = stripped
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.scheme.lower() == "file":
            if parts:
                repo_clean = parts[-1][:-4] if parts[-1].endswith(".git") else parts[-1]
                inferred_pack = pack_registry.normalize_id(repo_clean)
        elif len(parts) >= 2:
            inferred_creator = pack_registry.normalize_id(parts[-2])
            repo_clean = parts[-1][:-4] if parts[-1].endswith(".git") else parts[-1]
            inferred_pack = pack_registry.normalize_id(repo_clean)
        elif parts:
            repo_clean = parts[0][:-4] if parts[0].endswith(".git") else parts[0]
            inferred_pack = pack_registry.normalize_id(repo_clean)

    creator_id = (
        pack_registry.normalize_id(creator_id_override)
        if creator_id_override
        else inferred_creator
    )
    pack_id = (
        pack_registry.normalize_id(pack_id_override)
        if pack_id_override
        else inferred_pack
    )
    if not creator_id or not pack_id:
        raise ValueError(
            "Could not determine both creator_id and pack_id from git URL; pass --creator-id and --pack-id"
        )
    errs = [
        *pack_registry.validate_id(creator_id, "creator_id"),
        *pack_registry.validate_id(pack_id, "pack_id"),
    ]
    if errs:
        raise ValueError("; ".join(errs))

    return normalized_url, creator_id, pack_id


def _find_pack_root_in_clone(clone_dir: Path) -> tuple[Path, Path | None]:
    """Locate the pack payload directory and optional outer pack.json inside a cloned repo."""
    candidates = [
        clone_dir / "pack",
        clone_dir / "roes" / "build" / "pack",
        clone_dir / "build" / "pack",
        clone_dir,
    ]
    for cand in candidates:
        if not cand.is_dir():
            continue
        if (cand / "pack.json").is_file() and not list(cand.glob("*.cdb")):
            inner = cand / "pack"
            if inner.is_dir() and list(inner.glob("*.cdb")):
                return inner, cand / "pack.json"
        if (cand / "pack.json").is_file() or list(cand.glob("*.cdb")):
            return cand, None
    raise ValueError(
        f"Cloned repository does not contain pack.json or .cdb files: {clone_dir}"
    )


def _stage_managed_source(
    source: str,
    stage_dir: Path,
    data_path: str = "",
) -> tuple[str, str | None]:
    """Resolve and stage a managed pack source into stage_dir.

    Returns (canonical_source, discovered_pic_url_template).
    """
    local_path = Path(source).expanduser()
    if local_path.is_dir():
        resolved_dir = local_path.resolve()
        outer_pack_json = resolved_dir / "pack.json"
        inner_pack_dir = resolved_dir / "pack"
        if (
            outer_pack_json.is_file()
            and not list(resolved_dir.glob("*.cdb"))
            and inner_pack_dir.is_dir()
            and list(inner_pack_dir.glob("*.cdb"))
        ):
            _copy_regular_tree(inner_pack_dir, stage_dir)
            if not (stage_dir / "pack.json").is_file():
                shutil.copy2(outer_pack_json, stage_dir / "pack.json")
        else:
            _copy_regular_tree(resolved_dir, stage_dir)

        discovered_pic: str | None = None
        if (stage_dir / "pack.json").is_file():
            meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
            if isinstance(meta, dict) and meta.get("pic_url_template"):
                discovered_pic = str(meta["pic_url_template"])
        return str(resolved_dir), discovered_pic

    if local_path.is_file() and local_path.name.endswith((".tar.gz", ".tgz")):
        resolved_file = local_path.resolve()
        _safe_extract_tar_bytes(resolved_file.read_bytes(), stage_dir)
        discovered_pic = None
        if (stage_dir / "pack.json").is_file():
            meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
            if isinstance(meta, dict) and meta.get("pic_url_template"):
                discovered_pic = str(meta["pic_url_template"])
        return str(resolved_file), discovered_pic

    if _looks_like_git_source(source):
        git_url, _, _ = _normalize_git_url_and_ids(
            source, creator_id_override="tmp", pack_id_override="tmp"
        )
        with tempfile.TemporaryDirectory(prefix="roes-git-clone-") as tmp_clone:
            clone_path = Path(tmp_clone) / "repo"
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", git_url, str(clone_path)],
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                check=False,
            )
            if proc.returncode != 0:
                stderr = proc.stderr.strip() or proc.stdout.strip()
                raise RuntimeError(f"git clone failed for {git_url}: {stderr}")

            pack_root, extra_pack_json = _find_pack_root_in_clone(clone_path)
            _copy_regular_tree(pack_root, stage_dir)
            if extra_pack_json is not None and not (stage_dir / "pack.json").is_file():
                shutil.copy2(extra_pack_json, stage_dir / "pack.json")

        discovered_pic = None
        if (stage_dir / "pack.json").is_file():
            meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
            if isinstance(meta, dict) and meta.get("pic_url_template"):
                discovered_pic = str(meta["pic_url_template"])
        return git_url, discovered_pic

    if _is_http_url(source):
        base = source.strip().rstrip("/")
        if base.endswith((".tar.gz", ".tgz")):
            archive_bytes = _http_get_bytes(base)
            _safe_extract_tar_bytes(archive_bytes, stage_dir)
            discovered_pic = None
            if (stage_dir / "pack.json").is_file():
                meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    _verify_pack_json_files(stage_dir, meta)
                    if meta.get("pic_url_template"):
                        discovered_pic = str(meta["pic_url_template"])
            return base, discovered_pic

        pack_meta: dict[str, Any] | None = None
        pack_base_url = base
        if base.endswith("/pack.json"):
            pack_meta = _http_get_json(base)
            pack_base_url = base[: -len("/pack.json")]
        else:
            try:
                pack_meta = _http_get_json(f"{base}/pack.json")
            except (urllib.error.URLError, ValueError, json.JSONDecodeError):
                raw_probe = _http_get_bytes(base)
                if raw_probe[:2] == b"\x1f\x8b":
                    _safe_extract_tar_bytes(raw_probe, stage_dir)
                    discovered_pic = None
                    if (stage_dir / "pack.json").is_file():
                        meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
                        if isinstance(meta, dict):
                            _verify_pack_json_files(stage_dir, meta)
                            if meta.get("pic_url_template"):
                                discovered_pic = str(meta["pic_url_template"])
                    return base, discovered_pic
                if _looks_like_hosted_git_repo_url(base):
                    return _stage_managed_source(f"{base}.git", stage_dir, data_path=data_path)
                raise

        assert pack_meta is not None
        archive_url = str(pack_meta.get("archive_url") or f"{pack_base_url}/pack.tar.gz")
        if not _is_http_url(archive_url):
            raise ValueError(f"pack.json archive_url must be http:// or https://: {archive_url!r}")
        archive_bytes = _http_get_bytes(archive_url)
        _safe_extract_tar_bytes(archive_bytes, stage_dir)
        if not (stage_dir / "pack.json").is_file():
            _atomic_write_json(stage_dir / "pack.json", pack_meta)
        _verify_pack_json_files(stage_dir, pack_meta)
        discovered_pic = (
            str(pack_meta["pic_url_template"]) if pack_meta.get("pic_url_template") else None
        )
        return base, discovered_pic

    raise ValueError(f"Unsupported or missing pack source: {source!r}")


def _resolve_vendor_dir(vendor_dir: Path | None, no_vendor_check: bool = False) -> Path | None:
    if no_vendor_check:
        return None
    if vendor_dir is None:
        return DEFAULT_VENDOR if (DEFAULT_VENDOR / "BabelCDB").is_dir() else None
    resolved = Path(vendor_dir).expanduser()
    if resolved == DEFAULT_VENDOR:
        return resolved if (resolved / "BabelCDB").is_dir() else None
    return resolved if resolved.is_dir() else None


def _preserve_existing_pics(
    dest_dir: Path, stage_dir: Path, pics_subpath: str
) -> None:
    if not pics_subpath or not dest_dir.is_dir():
        return
    old_pics = dest_dir / pics_subpath
    new_pics = stage_dir / pics_subpath
    if not old_pics.is_dir():
        return
    has_new_pics = new_pics.is_dir() and any(p.is_file() for p in new_pics.iterdir())
    if has_new_pics:
        return
    if any(old_pics.iterdir()):
        _copy_regular_tree(old_pics, new_pics)


def _install_staged_pack(
    stage_dir: Path,
    profile: Path,
    creator_id: str,
    pack_id: str,
    script_path: str,
    lflist_path: str,
    pics_path: str,
) -> Path:
    """Atomically install stage_dir into <profile>/repositories/packs/<creator_id>__<pack_id>."""
    packs_root = profile / "repositories" / "packs"
    packs_root.mkdir(parents=True, exist_ok=True)
    dir_name = pack_registry.pack_dir_name(creator_id, pack_id)
    dest_dir = packs_root / dir_name

    _preserve_existing_pics(dest_dir, stage_dir, pics_path)
    for sub in (script_path, lflist_path, pics_path):
        if sub:
            (stage_dir / sub).mkdir(parents=True, exist_ok=True)

    tmp_target = Path(tempfile.mkdtemp(prefix=f".{dir_name}.new.", dir=str(packs_root)))
    old_backup: Path | None = None
    try:
        _copy_regular_tree(stage_dir, tmp_target)
        for sub in (script_path, lflist_path, pics_path):
            if sub:
                (tmp_target / sub).mkdir(parents=True, exist_ok=True)

        if dest_dir.exists():
            old_backup = Path(
                tempfile.mkdtemp(prefix=f".{dir_name}.old.", dir=str(packs_root))
            )
            old_backup.rmdir()
            os.replace(dest_dir, old_backup)
        os.replace(tmp_target, dest_dir)
    except Exception:
        if old_backup is not None and old_backup.exists() and not dest_dir.exists():
            os.replace(old_backup, dest_dir)
        shutil.rmtree(tmp_target, ignore_errors=True)
        raise
    else:
        if old_backup is not None and old_backup.exists():
            shutil.rmtree(old_backup, ignore_errors=True)
    return dest_dir


def sync_user_configs(profile: Path, state: dict[str, Any]) -> Path:
    """Synchronize managed subscriptions into config/user_configs.json atomically."""
    safe_profile = ensure_safe_profile(profile)
    user_cfg_path = safe_profile / USER_CONFIGS_REL
    backup_rel = state.get("user_configs_backup")

    if user_cfg_path.is_file():
        if backup_rel is None:
            backup_rel = USER_CONFIGS_BACKUP_REL.as_posix()
            backup_path = safe_profile / backup_rel
            if not backup_path.is_file():
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(user_cfg_path, backup_path)
        cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            raise ValueError(f"Expected JSON object in {user_cfg_path}")
    else:
        if backup_rel is None:
            backup_rel = ""
        cfg = {}

    subscriptions = state.get("subscriptions", {})
    prev_managed_paths = set(state.get("managed_repo_paths", []))
    active_paths = {
        str(sub.get("repo_path", ""))
        for sub in subscriptions.values()
        if sub.get("repo_path")
    }
    filter_paths = prev_managed_paths | active_paths

    existing_repos = [
        repo
        for repo in cfg.get("repos", [])
        if isinstance(repo, dict) and repo.get("repo_path") not in filter_paths
    ]

    managed_repos: list[dict[str, Any]] = []
    managed_pic_urls: list[str] = []
    seen_pics: set[str] = set()

    for key in sorted(subscriptions.keys()):
        sub = subscriptions[key]
        repo_path = str(sub["repo_path"]).lstrip("./")
        entry: dict[str, Any] = {
            "repo_name": pack_registry.pack_key(sub["creator_id"], sub["pack_id"]),
            "repo_path": repo_path,
            "not_git_repo": sub.get("mode", "managed") != "native_git",
            "should_update": sub.get("mode", "managed") == "native_git",
            "should_read": True,
            "data_path": sub.get("data_path", ""),
            "script_path": sub.get("script_path", "script"),
            "lflist_path": sub.get("lflist_path", "lflists"),
            "pics_path": sub.get("pics_path", "pics"),
        }
        if sub.get("mode") == "native_git":
            entry["url"] = sub["source"]
        managed_repos.append(entry)

        pic = str(sub.get("pic_url") or "").strip()
        if pic and pic not in seen_pics:
            seen_pics.add(pic)
            managed_pic_urls.append(pic)

    cfg["repos"] = [*existing_repos, *managed_repos]

    prev_managed_pics = set(state.get("managed_pic_urls", []))
    existing_urls = [
        item
        for item in cfg.get("urls", [])
        if not (
            isinstance(item, dict)
            and item.get("type") == "pic"
            and item.get("url") in (prev_managed_pics | seen_pics)
        )
    ]
    managed_url_entries = [{"url": url, "type": "pic"} for url in managed_pic_urls]
    if managed_url_entries or "urls" in cfg:
        cfg["urls"] = [*managed_url_entries, *existing_urls]

    state["managed_repo_paths"] = [entry["repo_path"] for entry in managed_repos]
    state["managed_pic_urls"] = managed_pic_urls
    state["user_configs_backup"] = backup_rel

    _atomic_write_json(user_cfg_path, cfg)
    return user_cfg_path


def add_friend(
    profile: Path,
    friend_id: str,
    source: str,
    pic_url: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Register or update a friend ID mapping in config/roes_packs.json."""
    safe_profile = ensure_safe_profile(profile)
    fid = _validate_friend_id(friend_id)
    cleaned_source = source.strip()
    if not cleaned_source:
        raise ValueError("Friend source cannot be empty")
    normalized_pic = normalize_pic_url(pic_url)

    state = load_state(safe_profile)
    state["friends"][fid] = {
        "source": cleaned_source,
        "pic_url": normalized_pic,
        "note": note,
    }
    save_state(safe_profile, state)
    return {
        "ok": True,
        "friend_id": fid,
        "friend": state["friends"][fid],
    }


def remove_friend(profile: Path, friend_id: str) -> dict[str, Any]:
    """Remove a friend ID from config/roes_packs.json."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    friends = state["friends"]
    target_key = friend_id if friend_id in friends else pack_registry.normalize_id(friend_id)
    if target_key not in friends:
        raise KeyError(f"Friend ID not found: {friend_id}")
    removed = friends.pop(target_key)
    save_state(safe_profile, state)
    return {
        "ok": True,
        "removed_friend_id": target_key,
        "friend": removed,
    }


def list_friends(profile: Path) -> dict[str, Any]:
    """List registered friend IDs for profile."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    friends = dict(sorted(state.get("friends", {}).items()))
    return {
        "ok": True,
        "profile": str(safe_profile),
        "count": len(friends),
        "friends": friends,
    }


def import_friends(profile: Path, path_or_url: str) -> dict[str, Any]:
    """Import friend definitions from a JSON file or HTTP/HTTPS URL."""
    safe_profile = ensure_safe_profile(profile)
    if _is_http_url(path_or_url):
        payload: Any = json.loads(_http_get_bytes(path_or_url).decode("utf-8"))
    else:
        src_path = Path(path_or_url).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Friends file not found: {src_path}")
        payload = json.loads(src_path.read_text(encoding="utf-8"))

    records: list[tuple[str, str, str | None, str]] = []
    if isinstance(payload, dict):
        mapping = payload.get("friends") if isinstance(payload.get("friends"), dict) else payload
        for raw_id, entry in mapping.items():
            if isinstance(entry, str):
                records.append((str(raw_id), entry, None, ""))
            elif isinstance(entry, dict) and entry.get("source"):
                records.append(
                    (
                        str(raw_id),
                        str(entry["source"]),
                        entry.get("pic_url"),
                        str(entry.get("note", "")),
                    )
                )
            else:
                raise ValueError(f"Invalid friend entry for {raw_id!r}")
    elif isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict) or not item.get("friend_id") or not item.get("source"):
                raise ValueError("List entries must contain friend_id and source")
            records.append(
                (
                    str(item["friend_id"]),
                    str(item["source"]),
                    item.get("pic_url"),
                    str(item.get("note", "")),
                )
            )
    else:
        raise ValueError("Friends import payload must be a JSON object or list")

    state = load_state(safe_profile)
    imported: list[str] = []
    for raw_id, src, pic, note in records:
        fid = _validate_friend_id(raw_id)
        cleaned_src = src.strip()
        if not cleaned_src:
            raise ValueError(f"Empty source for friend_id {raw_id!r}")
        state["friends"][fid] = {
            "source": cleaned_src,
            "pic_url": normalize_pic_url(pic),
            "note": note,
        }
        imported.append(fid)

    save_state(safe_profile, state)
    return {
        "ok": True,
        "imported": sorted(imported),
        "count": len(imported),
    }


def subscribe_pack(
    profile: Path,
    source_or_friend_id: str,
    *,
    creator_id: str | None = None,
    pack_id: str | None = None,
    source_url: str | None = None,
    pic_url: str | None = None,
    native_git: bool = False,
    data_path: str = "",
    script_path: str = "script",
    lflist_path: str = "lflists",
    pics_path: str = "pics",
    vendor_dir: Path | None = DEFAULT_VENDOR,
    no_vendor_check: bool = False,
) -> dict[str, Any]:
    """Subscribe to a custom pack by friend ID, local path, tarball, HTTP URL, or git URL."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)

    resolved_source, effective_pic_override = _resolve_friend_or_source(
        source_or_friend_id, state, pic_url
    )

    if native_git:
        git_url, eff_creator_id, eff_pack_id = _normalize_git_url_and_ids(
            resolved_source, creator_id_override=creator_id, pack_id_override=pack_id
        )
        key = pack_registry.pack_key(eff_creator_id, eff_pack_id)
        repo_path = f"repositories/packs/{pack_registry.pack_dir_name(eff_creator_id, eff_pack_id)}"
        final_pic = normalize_pic_url(effective_pic_override)
        subscription = {
            "creator_id": eff_creator_id,
            "pack_id": eff_pack_id,
            "display_name": eff_pack_id,
            "pack_version": "git",
            "source": git_url,
            "source_url": source_url or git_url,
            "mode": "native_git",
            "repo_path": repo_path,
            "data_path": data_path,
            "script_path": script_path,
            "lflist_path": lflist_path,
            "pics_path": pics_path,
            "pic_url": final_pic,
            "compat_sha256": "",
            "passcodes": [],
            "setcodes": [],
            "race_bits": [],
            "system_ids": [],
            "counters": [],
            "synced_at": _utc_now_iso(),
        }
        state["subscriptions"][key] = subscription
        sync_user_configs(safe_profile, state)
        save_state(safe_profile, state)
        return {
            "ok": True,
            "pack_key": key,
            "subscription": subscription,
            "profile_compat_sha256": pack_registry.compute_profile_compat_sha256(
                list(state["subscriptions"].values())
            ),
        }

    with tempfile.TemporaryDirectory(prefix="roes-pack-stage-") as tmp_dir:
        stage_dir = Path(tmp_dir)
        canonical_source, discovered_pic = _stage_managed_source(
            resolved_source, stage_dir, data_path=data_path
        )

        data_dir = stage_dir / data_path if data_path else stage_dir
        if not data_dir.is_dir():
            raise FileNotFoundError(f"Pack data directory not found: {data_dir}")
        cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb"))
        if not cdb_files and not (stage_dir / "pack.json").is_file():
            raise ValueError(f"No .cdb files or pack.json found in pack source: {resolved_source}")

        inspected = pack_registry.inspect_pack_dir(stage_dir, data_subpath=data_path)
        eff_creator_id = (
            pack_registry.normalize_id(creator_id)
            if creator_id
            else str(inspected["creator_id"])
        )
        eff_pack_id = (
            pack_registry.normalize_id(pack_id)
            if pack_id
            else str(inspected["pack_id"])
        )
        id_errors = [
            *pack_registry.validate_id(eff_creator_id, "creator_id"),
            *pack_registry.validate_id(eff_pack_id, "pack_id"),
        ]
        if id_errors:
            raise ValueError("; ".join(id_errors))

        inspected_source_url = str(inspected.get("source_url") or "")
        if not inspected_source_url or inspected_source_url == str(stage_dir):
            inspected_source_url = canonical_source
        eff_source_url = source_url or inspected_source_url
        final_pic = normalize_pic_url(
            effective_pic_override or discovered_pic or inspected.get("pic_url_template")
        )

        candidate_pack = {
            "creator_id": eff_creator_id,
            "pack_id": eff_pack_id,
            "display_name": str(inspected.get("display_name") or eff_pack_id),
            "pack_version": str(inspected.get("pack_version") or "0.0.0"),
            "source_url": eff_source_url,
            "compat_sha256": str(inspected["compat_sha256"]),
            "passcodes": list(inspected["passcodes"]),
            "setcodes": list(inspected["setcodes"]),
            "race_bits": list(inspected["race_bits"]),
            "system_ids": list(inspected["system_ids"]),
            "counters": list(inspected["counters"]),
        }

        key = pack_registry.pack_key(eff_creator_id, eff_pack_id)
        existing_others = [
            sub for k, sub in state["subscriptions"].items() if k != key
        ]
        resolved_vendor = _resolve_vendor_dir(vendor_dir, no_vendor_check=no_vendor_check)
        collisions = pack_registry.check_cross_pack_collisions(
            [*existing_others, candidate_pack], vendor_dir=resolved_vendor
        )
        if collisions:
            raise CollisionError("; ".join(collisions))

        stamped_rows = 0
        for cdb_file in cdb_files:
            stamped_rows += build_cdb.stamp_cdb_attribution(
                cdb_file, eff_creator_id, eff_pack_id, eff_source_url
            )

        if stamped_rows and not (stage_dir / "pack.json").is_file():
            reinspected = pack_registry.inspect_pack_dir(stage_dir, data_subpath=data_path)
            candidate_pack["compat_sha256"] = str(reinspected["compat_sha256"])

        _install_staged_pack(
            stage_dir,
            safe_profile,
            eff_creator_id,
            eff_pack_id,
            script_path=script_path,
            lflist_path=lflist_path,
            pics_path=pics_path,
        )

    repo_path = f"repositories/packs/{pack_registry.pack_dir_name(eff_creator_id, eff_pack_id)}"
    subscription = {
        "creator_id": eff_creator_id,
        "pack_id": eff_pack_id,
        "display_name": candidate_pack["display_name"],
        "pack_version": candidate_pack["pack_version"],
        "source": canonical_source,
        "source_url": eff_source_url,
        "mode": "managed",
        "repo_path": repo_path,
        "data_path": data_path,
        "script_path": script_path,
        "lflist_path": lflist_path,
        "pics_path": pics_path,
        "pic_url": final_pic,
        "compat_sha256": candidate_pack["compat_sha256"],
        "passcodes": candidate_pack["passcodes"],
        "setcodes": candidate_pack["setcodes"],
        "race_bits": candidate_pack["race_bits"],
        "system_ids": candidate_pack["system_ids"],
        "counters": candidate_pack["counters"],
        "synced_at": _utc_now_iso(),
    }

    state["subscriptions"][key] = subscription
    sync_user_configs(safe_profile, state)
    save_state(safe_profile, state)

    return {
        "ok": True,
        "pack_key": key,
        "attributed_rows": stamped_rows,
        "subscription": subscription,
        "profile_compat_sha256": pack_registry.compute_profile_compat_sha256(
            list(state["subscriptions"].values())
        ),
    }


def _resolve_subscription_key(state: dict[str, Any], pack_key_str: str) -> str:
    subs = state.get("subscriptions", {})
    if pack_key_str in subs:
        return pack_key_str
    if "/" not in pack_key_str and "__" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("__", 1)
        candidate = pack_registry.pack_key(
            pack_registry.normalize_id(c_raw), pack_registry.normalize_id(p_raw)
        )
        if candidate in subs:
            return candidate
    if "/" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("/", 1)
        candidate = pack_registry.pack_key(
            pack_registry.normalize_id(c_raw), pack_registry.normalize_id(p_raw)
        )
        if candidate in subs:
            return candidate
    raise KeyError(f"Subscription not found: {pack_key_str}")


def _safe_remove_pack_dir(profile: Path, repo_path: str) -> bool:
    packs_root = (profile / "repositories" / "packs").resolve()
    target = (profile / repo_path.lstrip("./")).resolve()
    if not target.is_relative_to(packs_root) or target == packs_root:
        return False
    if target.is_dir():
        shutil.rmtree(target)
        return True
    return False


def _prune_empty_pack_parents(profile: Path) -> None:
    for rel in (Path("repositories") / "packs", Path("repositories")):
        p = profile / rel
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()


def unsubscribe_pack(
    profile: Path, pack_key_str: str, *, remove_files: bool = True
) -> dict[str, Any]:
    """Unsubscribe from a pack and synchronize user_configs.json."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    key = _resolve_subscription_key(state, pack_key_str)
    removed_sub = state["subscriptions"].pop(key)

    removed_dir = False
    if remove_files and removed_sub.get("repo_path"):
        removed_dir = _safe_remove_pack_dir(safe_profile, str(removed_sub["repo_path"]))
        _prune_empty_pack_parents(safe_profile)

    sync_user_configs(safe_profile, state)
    save_state(safe_profile, state)

    return {
        "ok": True,
        "unsubscribed": key,
        "removed_dir": removed_dir,
        "profile_compat_sha256": pack_registry.compute_profile_compat_sha256(
            list(state["subscriptions"].values())
        ),
    }


def sync_packs(
    profile: Path,
    *,
    vendor_dir: Path | None = DEFAULT_VENDOR,
    no_vendor_check: bool = False,
) -> dict[str, Any]:
    """Re-sync all active subscriptions from their recorded sources."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    keys = sorted(state.get("subscriptions", {}).keys())
    synced: list[str] = []

    for key in keys:
        current = load_state(safe_profile)["subscriptions"][key]
        subscribe_pack(
            safe_profile,
            current["source"],
            creator_id=current["creator_id"],
            pack_id=current["pack_id"],
            source_url=current.get("source_url") or None,
            pic_url=current.get("pic_url") or None,
            native_git=current.get("mode") == "native_git",
            data_path=current.get("data_path", ""),
            script_path=current.get("script_path", "script"),
            lflist_path=current.get("lflist_path", "lflists"),
            pics_path=current.get("pics_path", "pics"),
            vendor_dir=vendor_dir,
            no_vendor_check=no_vendor_check,
        )
        synced.append(key)

    final_state = load_state(safe_profile)
    sync_user_configs(safe_profile, final_state)
    save_state(safe_profile, final_state)

    return {
        "ok": True,
        "synced": synced,
        "count": len(synced),
        "profile_compat_sha256": pack_registry.compute_profile_compat_sha256(
            list(final_state["subscriptions"].values())
        ),
    }


def get_status(profile: Path) -> dict[str, Any]:
    """Return profile subscription status, friend mappings, and compatibility digest."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    subscriptions = dict(sorted(state.get("subscriptions", {}).items()))
    friends = dict(sorted(state.get("friends", {}).items()))
    compat_sha = pack_registry.compute_profile_compat_sha256(list(subscriptions.values()))

    sub_details: dict[str, Any] = {}
    for key, sub in subscriptions.items():
        repo_dir = safe_profile / str(sub.get("repo_path", "")).lstrip("./")
        sub_details[key] = {
            **sub,
            "installed_on_disk": repo_dir.is_dir(),
        }

    backup_rel = state.get("user_configs_backup") or USER_CONFIGS_BACKUP_REL.as_posix()
    return {
        "ok": True,
        "profile": str(safe_profile),
        "schema_version": state.get("schema_version", SCHEMA_VERSION),
        "profile_compat_sha256": compat_sha,
        "subscription_count": len(sub_details),
        "friend_count": len(friends),
        "subscriptions": sub_details,
        "friends": friends,
        "user_configs_exists": (safe_profile / USER_CONFIGS_REL).is_file(),
        "user_configs_backup_exists": (safe_profile / backup_rel).is_file(),
    }


def _extract_remote_compat(target_data: dict[str, Any]) -> tuple[str, dict[str, str]]:
    digest = str(
        target_data.get("profile_compat_sha256")
        or target_data.get("compat_sha256")
        or ""
    )
    packs_map: dict[str, str] = {}
    raw_subs = target_data.get("subscriptions")
    if isinstance(raw_subs, dict):
        for key, sub in raw_subs.items():
            if isinstance(sub, dict):
                packs_map[str(key)] = str(sub.get("compat_sha256") or "")
    elif isinstance(target_data.get("packs"), list):
        for item in target_data["packs"]:
            if isinstance(item, dict):
                key = str(
                    item.get("pack_key")
                    or pack_registry.pack_key(
                        str(item.get("creator_id", "")), str(item.get("pack_id", ""))
                    )
                )
                packs_map[key] = str(item.get("compat_sha256") or "")
    return digest, packs_map


def check_compat(profile: Path, digest_or_json_path: str) -> dict[str, Any]:
    """Compare local profile_compat_sha256 against a digest string or status JSON file."""
    status = get_status(profile)
    local_digest = status["profile_compat_sha256"]
    local_packs = {
        key: str(sub.get("compat_sha256") or "")
        for key, sub in status["subscriptions"].items()
    }

    target_packs: dict[str, str] = {}
    candidate = Path(digest_or_json_path).expanduser()
    if _SHA256_RE.fullmatch(digest_or_json_path.strip()):
        target_digest = digest_or_json_path.strip().lower()
    elif candidate.is_file():
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in {candidate}")
        target_digest, target_packs = _extract_remote_compat(loaded)
        target_digest = target_digest.lower()
        if not target_digest and target_packs:
            packs_for_hash = [
                {
                    "creator_id": k.split("/", 1)[0],
                    "pack_id": k.split("/", 1)[1] if "/" in k else "",
                    "compat_sha256": v,
                }
                for k, v in target_packs.items()
            ]
            target_digest = pack_registry.compute_profile_compat_sha256(packs_for_hash)
    else:
        raise ValueError(
            f"Argument must be a 64-char SHA-256 hex digest or existing JSON file: {digest_or_json_path!r}"
        )

    diff: dict[str, Any] = {}
    if target_packs:
        local_keys = set(local_packs.keys())
        target_keys = set(target_packs.keys())
        only_local = sorted(local_keys - target_keys)
        only_remote = sorted(target_keys - local_keys)
        mismatched = {
            k: {"local": local_packs[k], "target": target_packs[k]}
            for k in sorted(local_keys & target_keys)
            if local_packs[k] != target_packs[k]
        }
        diff = {
            "only_local": only_local,
            "only_remote": only_remote,
            "mismatched": mismatched,
        }

    match = bool(target_digest) and local_digest.lower() == target_digest
    return {
        "ok": match,
        "match": match,
        "local_compat_sha256": local_digest,
        "target_compat_sha256": target_digest,
        "diff": diff,
    }


def rollback_all(profile: Path) -> dict[str, Any]:
    """Remove all managed packs and restore pre-ROES user_configs.json."""
    safe_profile = ensure_safe_profile(profile)
    state_path = safe_profile / PACKS_STATE_REL
    state = load_state(safe_profile)

    removed_packs: list[str] = []
    candidate_paths = set(state.get("managed_repo_paths", []))
    for sub in state.get("subscriptions", {}).values():
        if sub.get("repo_path"):
            candidate_paths.add(str(sub["repo_path"]))

    for repo_path in sorted(candidate_paths):
        if _safe_remove_pack_dir(safe_profile, repo_path):
            removed_packs.append(repo_path)
    _prune_empty_pack_parents(safe_profile)

    backup_rel = state.get("user_configs_backup") or USER_CONFIGS_BACKUP_REL.as_posix()
    backup_path = safe_profile / backup_rel
    user_cfg_path = safe_profile / USER_CONFIGS_REL
    restored_from_backup = False
    cleaned_user_configs = False

    if backup_path.is_file():
        user_cfg_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(backup_path, user_cfg_path)
        restored_from_backup = True
    elif user_cfg_path.is_file():
        cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict):
            managed_paths = set(state.get("managed_repo_paths", [])) | candidate_paths
            managed_pics = set(state.get("managed_pic_urls", []))
            if isinstance(cfg.get("repos"), list):
                cfg["repos"] = [
                    r for r in cfg["repos"]
                    if not (isinstance(r, dict) and r.get("repo_path") in managed_paths)
                ]
                if not cfg["repos"]:
                    cfg.pop("repos", None)
            if isinstance(cfg.get("urls"), list):
                cfg["urls"] = [
                    u for u in cfg["urls"]
                    if not (
                        isinstance(u, dict)
                        and u.get("type") == "pic"
                        and u.get("url") in managed_pics
                    )
                ]
                if not cfg["urls"]:
                    cfg.pop("urls", None)
            if cfg:
                _atomic_write_json(user_cfg_path, cfg)
            else:
                user_cfg_path.unlink()
            cleaned_user_configs = True

    removed_state = False
    if state_path.is_file():
        state_path.unlink()
        removed_state = True

    cfg_dir = safe_profile / "config"
    if cfg_dir.is_dir() and not any(cfg_dir.iterdir()):
        cfg_dir.rmdir()

    return {
        "ok": True,
        "status": "rolled_back",
        "profile": str(safe_profile),
        "removed_packs": removed_packs,
        "restored_user_configs": restored_from_backup,
        "cleaned_user_configs": cleaned_user_configs,
        "removed_state": removed_state,
    }


def _format_human_output(command: str, result: dict[str, Any]) -> str:
    if command in ("status", "list"):
        lines = [
            f"Profile: {result['profile']}",
            f"Compat SHA-256: {result['profile_compat_sha256']}",
            f"Subscriptions ({result['subscription_count']}):",
        ]
        if not result["subscriptions"]:
            lines.append("  (none)")
        else:
            lines.append(
                f"  {'PACK KEY':<28} {'VER':<8} {'MODE':<11} {'CARDS':>5}  {'DISK':<5}  SOURCE"
            )
            for key, sub in result["subscriptions"].items():
                lines.append(
                    f"  {key:<28} {sub.get('pack_version', ''):<8} "
                    f"{sub.get('mode', ''):<11} {len(sub.get('passcodes', [])):>5}  "
                    f"{'yes' if sub.get('installed_on_disk') else 'no':<5}  "
                    f"{sub.get('source', '')}"
                )
        lines.append(f"Friends ({result['friend_count']}):")
        if not result["friends"]:
            lines.append("  (none)")
        else:
            for fid, info in result["friends"].items():
                pic = f" (pic: {info['pic_url']})" if info.get("pic_url") else ""
                lines.append(f"  {fid}: {info.get('source', '')}{pic}")
        return "\n".join(lines)

    if command == "friends-list":
        lines = [f"Friends ({result['count']}) in {result['profile']}:"]
        if not result["friends"]:
            lines.append("  (none)")
        else:
            lines.append(f"  {'FRIEND ID':<22} {'SOURCE':<40} PIC URL")
            for fid, info in result["friends"].items():
                lines.append(
                    f"  {fid:<22} {info.get('source', ''):<40} {info.get('pic_url', '')}"
                )
        return "\n".join(lines)

    return json.dumps(result, indent=2)


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--profile",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"Target EDOPro profile directory (default: {DEFAULT_PROFILE})",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print JSON output (default)",
    )
    common.add_argument(
        "--human",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print human-readable output for status/list commands",
    )

    parser = argparse.ArgumentParser(
        description="Friend-ID & Custom Pack Subscription Manager for EDOPro.",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    friends_cmd = sub.add_parser("friends", help="Manage friend ID mappings.", parents=[common])
    friends_sub = friends_cmd.add_subparsers(dest="friends_command", required=True)

    f_add = friends_sub.add_parser("add", help="Add or update a friend ID.", parents=[common])
    f_add.add_argument("friend_id", help="Friend identifier (slug).")
    f_add.add_argument("source", help="Pack URL, tarball, local dir, or git repo.")
    f_add.add_argument("--pic-url", default=None, help="Optional pic URL template.")
    f_add.add_argument("--note", default="", help="Optional note.")

    f_rm = friends_sub.add_parser("remove", help="Remove a friend ID.", parents=[common])
    f_rm.add_argument("friend_id", help="Friend identifier to remove.")

    friends_sub.add_parser("list", help="List registered friend IDs.", parents=[common])

    f_imp = friends_sub.add_parser(
        "import", help="Import friend IDs from a JSON file or URL.", parents=[common]
    )
    f_imp.add_argument("path_or_url", help="Path or HTTP(S) URL to friends JSON.")

    sub_cmd = sub.add_parser(
        "subscribe", help="Subscribe to a custom pack by source or friend ID.", parents=[common]
    )
    sub_cmd.add_argument("source_or_friend_id", help="Friend ID, path, tarball, URL, or git repo.")
    sub_cmd.add_argument("--creator-id", default=None, help="Override creator_id.")
    sub_cmd.add_argument("--pack-id", default=None, help="Override pack_id.")
    sub_cmd.add_argument("--source-url", default=None, help="Override Card Info source URL.")
    sub_cmd.add_argument("--pic-url", default=None, help="Card picture URL template.")
    sub_cmd.add_argument(
        "--native-git",
        action="store_true",
        help="Register a stock EDOPro git repo entry instead of staging locally.",
    )
    sub_cmd.add_argument("--data-path", default="", help="Relative CDB subpath (default: '').")
    sub_cmd.add_argument(
        "--script-path", default="script", help="Relative script subpath (default: 'script')."
    )
    sub_cmd.add_argument(
        "--lflist-path", default="lflists", help="Relative lflist subpath (default: 'lflists')."
    )
    sub_cmd.add_argument(
        "--pics-path", default="pics", help="Relative pics subpath (default: 'pics')."
    )
    sub_cmd.add_argument(
        "--vendor-dir", type=Path, default=None, help="Optional vendor directory for collision checks."
    )
    sub_cmd.add_argument(
        "--no-vendor-check",
        action="store_true",
        help="Skip vendor baseline collision checking.",
    )

    unsub_cmd = sub.add_parser("unsubscribe", help="Unsubscribe from a pack.", parents=[common])
    unsub_cmd.add_argument("pack_key", help="Pack key '<creator_id>/<pack_id>'.")

    sync_cmd = sub.add_parser("sync", help="Re-sync all subscribed packs.", parents=[common])
    sync_cmd.add_argument(
        "--vendor-dir", type=Path, default=None, help="Optional vendor directory for collision checks."
    )
    sync_cmd.add_argument(
        "--no-vendor-check",
        action="store_true",
        help="Skip vendor baseline collision checking.",
    )

    sub.add_parser(
        "status", aliases=["list"], help="Show subscribed packs and compat digest.", parents=[common]
    )

    chk_cmd = sub.add_parser(
        "check-compat",
        help="Compare local profile_compat_sha256 against a digest or status JSON.",
        parents=[common],
    )
    chk_cmd.add_argument("digest_or_json_path", help="64-char SHA-256 hex digest or JSON file path.")

    sub.add_parser(
        "rollback",
        help="Remove all managed packs and restore backed-up user_configs.json.",
        parents=[common],
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    profile: Path = getattr(args, "profile", DEFAULT_PROFILE)
    human: bool = bool(getattr(args, "human", False)) and not bool(getattr(args, "json", False))

    try:
        cmd = args.command
        if cmd == "friends":
            fcmd = args.friends_command
            if fcmd == "add":
                result = add_friend(
                    profile, args.friend_id, args.source, pic_url=args.pic_url, note=args.note
                )
            elif fcmd == "remove":
                result = remove_friend(profile, args.friend_id)
            elif fcmd == "list":
                result = list_friends(profile)
                cmd = "friends-list"
            elif fcmd == "import":
                result = import_friends(profile, args.path_or_url)
            else:
                parser.error(f"Unknown friends command: {fcmd}")
                return 2
            exit_code = 0
        elif cmd == "subscribe":
            result = subscribe_pack(
                profile,
                args.source_or_friend_id,
                creator_id=args.creator_id,
                pack_id=args.pack_id,
                source_url=args.source_url,
                pic_url=args.pic_url,
                native_git=args.native_git,
                data_path=args.data_path,
                script_path=args.script_path,
                lflist_path=args.lflist_path,
                pics_path=args.pics_path,
                vendor_dir=args.vendor_dir,
                no_vendor_check=args.no_vendor_check,
            )
            exit_code = 0
        elif cmd == "unsubscribe":
            result = unsubscribe_pack(profile, args.pack_key)
            exit_code = 0
        elif cmd == "sync":
            result = sync_packs(
                profile, vendor_dir=args.vendor_dir, no_vendor_check=args.no_vendor_check
            )
            exit_code = 0
        elif cmd in ("status", "list"):
            result = get_status(profile)
            exit_code = 0
        elif cmd == "check-compat":
            result = check_compat(profile, args.digest_or_json_path)
            exit_code = 0 if result["match"] else 1
        elif cmd == "rollback":
            result = rollback_all(profile)
            exit_code = 0
        else:
            parser.error(f"Unknown command: {cmd}")
            return 2
    except (
        PermissionError,
        ValueError,
        KeyError,
        FileNotFoundError,
        CollisionError,
        urllib.error.URLError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        tarfile.TarError,
        json.JSONDecodeError,
        sqlite3.Error,
        OSError,
        RuntimeError,
    ) as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if human:
            print(f"Error: {exc}", file=sys.stderr)
        else:
            print(json.dumps(err_payload, indent=2), file=sys.stderr)
        return 1

    if human:
        print(_format_human_output(cmd, result))
    else:
        print(json.dumps(result, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
