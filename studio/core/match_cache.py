"""Isolated match-temporary pack cache, creator trust gate, and mid-duel promotion."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio.core.paths import MATCH_TEMP_REL, PACKS_DIR_REL, REPO_ROOT, ensure_safe_profile
from studio.core.registry import (
    compute_profile_compat_sha256,
    inspect_pack_dir,
    pack_dir_name,
    pack_key,
)
from studio.core.remapper import apply_conflict_policy
from studio.core.schemas import normalize_id, validate_id
from studio.core.sync_engine import (
    DEFAULT_VENDOR,
    _copy_regular_tree,
    _resolve_vendor_dir,
    add_trusted_creator,
    load_state,
    normalize_pic_url,
    save_state,
    stage_pack_source,
    sync_pack_artwork,
    sync_user_configs,
)
from studio.publish.art_vault import decode_vault_invite
from studio.publish.github_auth import HttpFn

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from roes.tools import build_cdb

_MATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class TrustRequiredError(PermissionError):
    """Raised when a match pack comes from an untrusted creator without allow_untrusted=True."""

    def __init__(
        self,
        *,
        creator_id: str,
        pack_id: str,
        pack_key_str: str,
        pack_name: str,
        card_count: int,
        source_url: str,
        tofu_status: str,
        public_key: str | None = None,
    ) -> None:
        self.creator_id = creator_id
        self.pack_id = pack_id
        self.pack_key = pack_key_str
        self.pack_name = pack_name
        self.card_count = card_count
        self.source_url = source_url
        self.tofu_status = tofu_status
        self.public_key = public_key
        super().__init__(
            f"Creator '{creator_id}' is not trusted to load '{pack_name}' ({card_count} cards)"
        )

    def to_dict(self) -> dict[str, Any]:
        """Return structured fields suitable for a GUI trust confirmation prompt."""
        return {
            "error": "trust_required",
            "creator_id": self.creator_id,
            "pack_id": self.pack_id,
            "pack_key": self.pack_key,
            "pack_name": self.pack_name,
            "card_count": self.card_count,
            "source_url": self.source_url,
            "tofu_status": self.tofu_status,
            "public_key": self.public_key,
            "message": str(self),
        }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validate_match_id(match_id: str) -> str:
    if not isinstance(match_id, str) or not match_id.strip():
        raise ValueError("match_id must be a non-empty string")
    cleaned = match_id.strip()
    if ".." in cleaned or "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError(f"Unsafe match_id: {match_id!r}")
    if not _MATCH_ID_RE.match(cleaned):
        raise ValueError(f"Invalid match_id {match_id!r}: must match {_MATCH_ID_RE.pattern}")
    return cleaned


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, sort_keys=False) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _load_match_index(match_dir: Path) -> dict[str, Any]:
    index_path = match_dir / ".match_index.json"
    if not index_path.is_file():
        return {"packs": {}}
    loaded = json.loads(index_path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {"packs": {}}
    if not isinstance(loaded.get("packs"), dict):
        loaded["packs"] = {}
    return loaded


def _save_match_index(match_dir: Path, index: dict[str, Any]) -> None:
    _atomic_write_json(match_dir / ".match_index.json", index)


def _atomic_install_dir(src_dir: Path, dest_dir: Path) -> Path:
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_target = Path(
        tempfile.mkdtemp(prefix=f".{dest_dir.name}.new.", dir=str(dest_dir.parent))
    )
    old_backup: Path | None = None
    try:
        _copy_regular_tree(src_dir, tmp_target)
        if dest_dir.exists():
            old_backup = Path(
                tempfile.mkdtemp(prefix=f".{dest_dir.name}.old.", dir=str(dest_dir.parent))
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


def _collect_pack_load_paths(pack_dir: Path, data_subpath: str = "", script_subpath: str = "script", pics_subpath: str = "pics") -> dict[str, list[str]]:
    data_dir = pack_dir / data_subpath if data_subpath else pack_dir
    cdb_paths = [str(p) for p in sorted(data_dir.rglob("*.cdb"))] if data_dir.is_dir() else []
    strings_confs = (
        [str(p) for p in sorted(data_dir.rglob("strings.conf"))]
        if data_dir.is_dir()
        else []
    )
    script_dir = pack_dir / script_subpath
    pic_dir = pack_dir / pics_subpath
    return {
        "cdb_paths": cdb_paths,
        "strings_confs": strings_confs,
        "script_dirs": [str(script_dir)] if script_dir.is_dir() else [],
        "pic_dirs": [str(pic_dir)] if pic_dir.is_dir() else [],
    }


def is_creator_trusted(profile: Path | str, creator_id: str) -> bool:
    """Return True if creator_id is in the profile's trusted creators allowlist."""
    safe_profile = ensure_safe_profile(profile)
    state = load_state(safe_profile)
    trusted = state.get("trusted_creators") or {}
    norm_cid = normalize_id(creator_id)
    return (creator_id in trusted) or (bool(norm_cid) and norm_cid in trusted)


def trust_creator(
    profile: Path | str,
    creator_id: str,
    note: str = "",
    *,
    display_name: str = "",
) -> dict[str, Any]:
    """Persistently trust a creator ID so future match-temp packs load without prompting."""
    return add_trusted_creator(
        profile, creator_id, display_name=display_name, note=note
    )


def prepare_match_temp_pack(
    profile: Path | str,
    source_or_dir: str | Path,
    match_id: str,
    *,
    allow_untrusted: bool = False,
    allow_unsigned: bool = True,
    creator_id: str | None = None,
    pack_id: str | None = None,
    source_url: str | None = None,
    pic_url: str | None = None,
    vault_cfg: dict[str, Any] | None = None,
    vault_invite: str | None = None,
    data_path: str = "",
    script_path: str = "script",
    pics_path: str = "pics",
    vendor_dir: Path | str | None = DEFAULT_VENDOR,
    no_vendor_check: bool = False,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Verify, remap, and stage an opponent/room pack strictly into cache/match_temp/<match_id>/."""
    safe_profile = ensure_safe_profile(profile)
    safe_match_id = _validate_match_id(match_id)
    source_str = str(source_or_dir)
    state = load_state(safe_profile)

    with tempfile.TemporaryDirectory(prefix="studio-match-stage-") as tmp_dir:
        stage_dir = Path(tmp_dir)
        staged_info = stage_pack_source(
            source_str,
            stage_dir,
            state,
            allow_unsigned=allow_unsigned,
            http_fn=http_fn,
        )

        data_dir = stage_dir / data_path if data_path else stage_dir
        if not data_dir.is_dir():
            raise FileNotFoundError(f"Pack data directory not found: {data_dir}")
        cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb"))
        if not cdb_files and not (stage_dir / "pack.json").is_file():
            raise ValueError(f"No .cdb files or pack.json found in pack source: {source_str}")

        inspected = inspect_pack_dir(stage_dir, data_subpath=data_path)
        eff_creator_id = (
            normalize_id(creator_id)
            if creator_id
            else normalize_id(str(inspected["creator_id"]))
        )
        eff_pack_id = (
            normalize_id(pack_id)
            if pack_id
            else normalize_id(str(inspected["pack_id"]))
        )
        id_errors = validate_id(eff_creator_id, "creator_id") + validate_id(
            eff_pack_id, "pack_id"
        )
        if id_errors:
            raise ValueError("; ".join(id_errors))

        key = pack_key(eff_creator_id, eff_pack_id)
        display_name = str(inspected.get("display_name") or eff_pack_id)
        inspected_source_url = str(inspected.get("source_url") or "")
        if not inspected_source_url or inspected_source_url == str(stage_dir):
            inspected_source_url = staged_info["canonical_source"]
        eff_source_url = source_url or inspected_source_url

        tofu_status = staged_info["tofu_status"]
        public_key = staged_info["public_key"]

        trusted = is_creator_trusted(safe_profile, eff_creator_id)
        if not trusted and not allow_untrusted:
            raise TrustRequiredError(
                creator_id=eff_creator_id,
                pack_id=eff_pack_id,
                pack_key_str=key,
                pack_name=display_name,
                card_count=len(inspected.get("passcodes", [])),
                source_url=eff_source_url,
                tofu_status=tofu_status,
                public_key=public_key,
            )

        match_dir = (safe_profile / MATCH_TEMP_REL / safe_match_id).resolve()
        match_temp_root = (safe_profile / MATCH_TEMP_REL).resolve()
        if not match_dir.is_relative_to(match_temp_root):
            raise ValueError(f"Match directory escapes cache/match_temp: {match_dir}")

        existing_match_packs: list[dict[str, Any]] = []
        if match_dir.is_dir():
            for child in sorted(match_dir.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if child.name == pack_dir_name(eff_creator_id, eff_pack_id):
                    continue
                existing_match_packs.append(inspect_pack_dir(child, data_subpath=data_path))

        active_packs = [
            *(sub for k, sub in state.get("subscriptions", {}).items() if k != key),
            *existing_match_packs,
        ]
        candidate_pack = {
            **inspected,
            "creator_id": eff_creator_id,
            "pack_id": eff_pack_id,
            "pack_key": key,
            "source_url": eff_source_url,
        }
        resolved_vendor = _resolve_vendor_dir(vendor_dir, no_vendor_check=no_vendor_check)
        remap_result = apply_conflict_policy(
            stage_dir,
            candidate_pack,
            active_packs,
            vendor_dir=resolved_vendor,
            policy="auto_remap",
            data_subpath=data_path,
            script_subpath=script_path,
        )
        updated_pack = remap_result["updated_pack"]
        remaps_applied = remap_result["remaps_applied"]

        eff_vault_cfg = vault_cfg
        if eff_vault_cfg is None and vault_invite:
            decoded_inv = decode_vault_invite(vault_invite)
            eff_vault_cfg = {
                "invite_code": vault_invite.strip(),
                "owner": decoded_inv["owner"],
                "vault_repo": decoded_inv["vault_repo"],
                "read_token": decoded_inv["read_token"],
            }
        if eff_vault_cfg is None:
            stored_vault = (state.get("vault_credentials") or {}).get(key)
            if isinstance(stored_vault, dict):
                eff_vault_cfg = stored_vault

        final_pic = normalize_pic_url(
            pic_url or staged_info["discovered_pic"] or inspected.get("pic_url_template")
        )
        art_desc = dict(staged_info["pack_desc"] or updated_pack)
        art_desc.setdefault("creator_id", eff_creator_id)
        art_desc.setdefault("pack_id", eff_pack_id)
        if final_pic and not art_desc.get("pic_url_template"):
            art_desc["pic_url_template"] = final_pic

        private_without_access = (
            str(art_desc.get("art_privacy") or "public") == "private_vault"
            and not eff_vault_cfg
        )
        art_result = sync_pack_artwork(
            stage_dir,
            art_desc,
            profile=safe_profile,
            vault_cfg=eff_vault_cfg,
            http_fn=http_fn,
            pics_subpath=pics_path,
            data_subpath=data_path,
            evict_profile_pics=False,
            source_base_url=staged_info["source_base_url"],
            force_procedural_if_missing=private_without_access,
        )

        stamped_rows = 0
        for cdb_file in sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb")):
            stamped_rows += build_cdb.stamp_cdb_attribution(
                cdb_file, eff_creator_id, eff_pack_id, eff_source_url
            )

        if stamped_rows and not (stage_dir / "pack.json").is_file():
            updated_pack = inspect_pack_dir(stage_dir, data_subpath=data_path)

        dest_dir = match_dir / pack_dir_name(eff_creator_id, eff_pack_id)
        _atomic_install_dir(stage_dir, dest_dir)

    if public_key is not None:
        state["tofu_pins"][key] = public_key
        save_state(safe_profile, state)

    match_index = _load_match_index(match_dir)
    match_index["match_id"] = safe_match_id
    match_index["packs"][key] = {
        "creator_id": eff_creator_id,
        "pack_id": eff_pack_id,
        "dir_name": pack_dir_name(eff_creator_id, eff_pack_id),
        "display_name": str(updated_pack.get("display_name") or eff_pack_id),
        "pack_version": str(updated_pack.get("pack_version") or "0.0.0"),
        "source": source_str,
        "canonical_source": staged_info["canonical_source"],
        "source_url": eff_source_url,
        "pic_url": final_pic,
        "data_path": data_path,
        "script_path": script_path,
        "pics_path": pics_path,
        "tofu_status": tofu_status,
        "public_key": public_key,
        "trusted_creator": trusted,
        "remaps_applied": remaps_applied,
        "prepared_at": _utc_now_iso(),
    }
    _save_match_index(match_dir, match_index)

    load_paths = _collect_pack_load_paths(
        dest_dir, data_subpath=data_path, script_subpath=script_path, pics_subpath=pics_path
    )
    return {
        "ok": True,
        "match_id": safe_match_id,
        "pack_key": key,
        "creator_id": eff_creator_id,
        "pack_id": eff_pack_id,
        "pack_dir": str(dest_dir),
        "trusted_creator": trusted,
        "tofu_status": tofu_status,
        "public_key": public_key,
        "card_count": len(updated_pack.get("passcodes", [])),
        "remaps_applied": remaps_applied,
        "attributed_rows": stamped_rows,
        "art_summary": art_result,
        **load_paths,
    }


def _resolve_match_pack_dir(
    match_dir: Path, pack_key_str: str
) -> tuple[str, str, str, Path]:
    if "/" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("/", 1)
    elif "__" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("__", 1)
    else:
        raise ValueError(f"pack_key must be '<creator_id>/<pack_id>': {pack_key_str!r}")

    cid = normalize_id(c_raw)
    pid = normalize_id(p_raw)
    canonical = pack_key(cid, pid)
    dir_name = pack_dir_name(cid, pid)
    candidate = match_dir / dir_name
    if candidate.is_dir():
        return canonical, cid, pid, candidate
    raw_dir = match_dir / f"{c_raw}__{p_raw}"
    if raw_dir.is_dir():
        return canonical, cid, pid, raw_dir
    raise FileNotFoundError(
        f"Match-temp pack {canonical} not found in {match_dir}"
    )


def promote_match_pack_to_permanent(
    profile: Path | str,
    match_id: str,
    pack_key_str: str,
    *,
    vendor_dir: Path | str | None = DEFAULT_VENDOR,
    no_vendor_check: bool = False,
) -> dict[str, Any]:
    """Promote a staged match-temp pack straight into permanent subscribed packs + user_configs.json."""
    safe_profile = ensure_safe_profile(profile)
    safe_match_id = _validate_match_id(match_id)
    match_dir = (safe_profile / MATCH_TEMP_REL / safe_match_id).resolve()
    if not match_dir.is_dir():
        raise FileNotFoundError(f"Match-temp directory not found for {safe_match_id}")

    canonical_key, cid, pid, match_pack_dir = _resolve_match_pack_dir(
        match_dir, pack_key_str
    )
    match_index = _load_match_index(match_dir)
    meta = dict((match_index.get("packs") or {}).get(canonical_key) or {})

    data_path = str(meta.get("data_path") or "")
    script_path = str(meta.get("script_path") or "script")
    lflist_path = str(meta.get("lflist_path") or "lflists")
    pics_path = str(meta.get("pics_path") or "pics")

    state = load_state(safe_profile)
    active_packs = [
        sub for k, sub in state.get("subscriptions", {}).items() if k != canonical_key
    ]
    resolved_vendor = _resolve_vendor_dir(vendor_dir, no_vendor_check=no_vendor_check)

    with tempfile.TemporaryDirectory(prefix="studio-promote-") as tmp_dir:
        stage_dir = Path(tmp_dir)
        _copy_regular_tree(match_pack_dir, stage_dir)

        inspected = inspect_pack_dir(stage_dir, data_subpath=data_path)
        candidate_pack = {
            **inspected,
            "creator_id": cid,
            "pack_id": pid,
            "pack_key": canonical_key,
        }
        remap_result = apply_conflict_policy(
            stage_dir,
            candidate_pack,
            active_packs,
            vendor_dir=resolved_vendor,
            policy=state.get("conflict_policy", "auto_remap"),
            data_subpath=data_path,
            script_subpath=script_path,
        )
        updated_pack = remap_result["updated_pack"]

        dest_dir = safe_profile / PACKS_DIR_REL / pack_dir_name(cid, pid)
        for sub in (script_path, lflist_path, pics_path):
            if sub:
                (stage_dir / sub).mkdir(parents=True, exist_ok=True)
        _atomic_install_dir(stage_dir, dest_dir)

    repo_path = f"repositories/packs/{pack_dir_name(cid, pid)}"
    source_val = str(meta.get("source") or meta.get("canonical_source") or str(dest_dir))
    source_url = str(meta.get("source_url") or updated_pack.get("source_url") or source_val)
    pic_url = str(meta.get("pic_url") or updated_pack.get("pic_url_template") or "")

    if meta.get("public_key"):
        state["tofu_pins"][canonical_key] = str(meta["public_key"])

    subscription = {
        "creator_id": cid,
        "pack_id": pid,
        "display_name": str(updated_pack.get("display_name") or pid),
        "pack_version": str(updated_pack.get("pack_version") or "0.0.0"),
        "source": source_val,
        "canonical_source": str(meta.get("canonical_source") or source_val),
        "source_url": source_url,
        "mode": "managed",
        "repo_path": repo_path,
        "data_path": data_path,
        "script_path": script_path,
        "lflist_path": lflist_path,
        "pics_path": pics_path,
        "pic_url": pic_url,
        "compat_sha256": str(updated_pack["compat_sha256"]),
        "passcodes": list(updated_pack["passcodes"]),
        "setcodes": list(updated_pack["setcodes"]),
        "race_bits": list(updated_pack["race_bits"]),
        "system_ids": list(updated_pack["system_ids"]),
        "counters": list(updated_pack["counters"]),
        "tofu_status": str(meta.get("tofu_status") or "promoted"),
        "public_key": meta.get("public_key"),
        "synced_at": _utc_now_iso(),
    }

    state["subscriptions"][canonical_key] = subscription
    sync_user_configs(safe_profile, state)
    save_state(safe_profile, state)

    return {
        "ok": True,
        "promoted_from_match": safe_match_id,
        "pack_key": canonical_key,
        "repo_path": repo_path,
        "dest_dir": str(dest_dir),
        "remaps_applied": remap_result["remaps_applied"],
        "subscription": subscription,
        "profile_compat_sha256": compute_profile_compat_sha256(
            list(state["subscriptions"].values())
        ),
    }


def purge_match_temp(
    profile: Path | str,
    match_id: str | None = None,
    *,
    max_age_seconds: float | None = None,
) -> dict[str, Any]:
    """Remove a specific match_temp directory or all/expired match_temp directories."""
    safe_profile = ensure_safe_profile(profile)
    match_temp_root = (safe_profile / MATCH_TEMP_REL).resolve()
    purged: list[str] = []

    if not match_temp_root.is_dir():
        return {"ok": True, "purged_matches": purged, "count": 0}

    if match_id is not None:
        safe_match_id = _validate_match_id(match_id)
        target = (match_temp_root / safe_match_id).resolve()
        if not target.is_relative_to(match_temp_root) or target == match_temp_root:
            raise ValueError(f"Unsafe match_temp target: {target}")
        if target.is_dir():
            shutil.rmtree(target)
            purged.append(safe_match_id)
    else:
        now = time.time()
        for child in sorted(match_temp_root.iterdir()):
            if not child.is_dir():
                continue
            if max_age_seconds is not None:
                age = now - child.stat().st_mtime
                if age < max_age_seconds:
                    continue
            shutil.rmtree(child)
            purged.append(child.name)

    if match_temp_root.is_dir() and not any(match_temp_root.iterdir()):
        match_temp_root.rmdir()
    cache_root = safe_profile / "cache"
    if cache_root.is_dir() and not any(cache_root.iterdir()):
        cache_root.rmdir()

    return {
        "ok": True,
        "purged_matches": purged,
        "count": len(purged),
    }


__all__ = [
    "TrustRequiredError",
    "is_creator_trusted",
    "prepare_match_temp_pack",
    "promote_match_pack_to_permanent",
    "purge_match_temp",
    "trust_creator",
]
