"""Unified pack sync engine, source resolution, TOFU verification, and incremental artwork sync."""

from __future__ import annotations

import hashlib
import hmac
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
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from studio.core.crypto_tofu import verify_creator_catalog_signature, verify_pack_tofu
from studio.core.http_client import http_get_bytes, http_request
from studio.core.paths import (
    DEFAULT_PROFILE,
    LEGACY_ROES_STATE_REL,
    LOCAL_WORKSPACE_REL,
    PACKS_DIR_REL,
    REPO_ROOT,
    ROES_ROOT,
    STUDIO_STATE_REL,
    USER_CONFIGS_BACKUP_REL,
    USER_CONFIGS_REL,
    ensure_safe_profile,
)
from studio.core.registry import (
    compute_profile_compat_sha256,
    inspect_pack_dir,
    pack_dir_name,
    pack_key,
)
from studio.core.remapper import apply_conflict_policy
from studio.core.schemas import (
    ART_PRIVACY_MODES,
    CONFLICT_POLICIES,
    P2P_TUNNEL_MODES,
    CREATOR_CATALOG_SCHEMA_VERSION,
    STUDIO_SETTINGS_DEFAULTS,
    STUDIO_STATE_SCHEMA_VERSION,
    normalize_id,
    validate_creator_catalog,
    validate_id,
)
from studio.publish.art_vault import ArtVaultError, decode_vault_invite, fetch_vault_art_file
from studio.publish.card_renderer import render_procedural_card_png
from studio.publish.github_auth import GitHubAuthError, HttpFn

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from roes.tools import build_cdb

DEFAULT_VENDOR = ROES_ROOT / "vendor"
DEFAULT_GITHUB_PACK_REPO = "edopro-custom-packs"

_GITHUB_HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GITHUB_SHORTHAND_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_PACK_JSON_ASSET_RE = re.compile(r"/pack(?:--[a-z0-9][a-z0-9_-]*)?\.json$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ART_SUFFIXES = (".png", ".jpg", ".jpeg")
_IGNORED_COPY_NAMES = {".git", "__pycache__"}
_MAX_HTTP_BYTES = 256 * 1024 * 1024
_GIT_TIMEOUT_SECONDS = 120
_STATE_LOCK = threading.RLock()


class SecurityError(PermissionError):
    """Raised when Ed25519 signature verification or TOFU key pinning fails."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "security_error",
        pack_key_str: str = "",
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.pack_key = pack_key_str


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, sort_keys=False) + "\n")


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


def _default_settings() -> dict[str, Any]:
    return {
        "conflict_policy": str(STUDIO_SETTINGS_DEFAULTS["conflict_policy"]),
        "allow_vanilla_lan_override": bool(STUDIO_SETTINGS_DEFAULTS["allow_vanilla_lan_override"]),
        "debug_mode": bool(STUDIO_SETTINGS_DEFAULTS["debug_mode"]),
        "auto_subscribe_followed_creators": list(
            STUDIO_SETTINGS_DEFAULTS["auto_subscribe_followed_creators"]
        ),
        "github_oauth_client_id": str(STUDIO_SETTINGS_DEFAULTS["github_oauth_client_id"]),
        "github_app_client_id": str(STUDIO_SETTINGS_DEFAULTS["github_app_client_id"]),
        "p2p_tunnel_mode": str(STUDIO_SETTINGS_DEFAULTS["p2p_tunnel_mode"]),
        "p2p_relay_urls": list(STUDIO_SETTINGS_DEFAULTS["p2p_relay_urls"]),
    }


def normalize_p2p_relay_urls(raw: Any, *, strict: bool = True) -> list[str]:
    """Validate and normalize custom P2P relay URLs from a string or sequence."""
    if raw is None:
        return []
    if isinstance(raw, str):
        tokens = [t.strip() for t in re.split(r"[\s,;]+", raw) if t.strip()]
    elif isinstance(raw, (list, tuple)):
        tokens = [str(item or "").strip() for item in raw if str(item or "").strip()]
    else:
        if strict:
            raise ValueError("p2p_relay_urls must be a list of URLs or comma-separated string")
        return []

    out: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        parsed = urllib.parse.urlparse(token)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            if strict:
                raise ValueError(
                    f"Invalid P2P relay URL {token!r}: must start with https:// or http:// and include a host"
                )
            continue
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _default_state() -> dict[str, Any]:
    return {
        "schema_version": STUDIO_STATE_SCHEMA_VERSION,
        "friends": {},
        "subscriptions": {},
        "followed_creators": {},
        "settings": _default_settings(),
        "tofu_pins": {},
        "creator_pins": {},
        "trusted_creators": {},
        "vault_credentials": {},
        "conflict_policy": "auto_remap",
        "manual_conflict_overrides": {},
        "local_draft_creator_id": "",
        "github_auth": {},
        "managed_repo_paths": [],
        "managed_pic_urls": [],
        "user_configs_backup": None,
        "last_sync_summary": None,
    }


def _normalize_creator_pins(raw_pins: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_pins, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for raw_cid, entry in raw_pins.items():
        cid = normalize_id(str(raw_cid or ""))
        if not cid or validate_id(cid, "creator_id"):
            continue
        if isinstance(entry, str):
            pub = entry.strip().lower()
            if not pub:
                continue
            out[cid] = {
                "public_key": pub,
                "creator_anchor": "",
                "creator_handle": "",
                "source_origin": "",
                "aliases": [],
            }
            continue
        if not isinstance(entry, dict):
            continue
        pub = str(entry.get("public_key") or "").strip().lower()
        anchor = str(entry.get("creator_anchor") or "").strip()
        handle = str(entry.get("creator_handle") or "").strip()
        origin = str(entry.get("source_origin") or "").strip()
        raw_aliases = entry.get("aliases")
        aliases: list[str] = []
        seen: set[str] = set()
        if isinstance(raw_aliases, (list, tuple)):
            for raw_alias in raw_aliases:
                na = normalize_id(str(raw_alias or ""))
                if na and na != cid and not validate_id(na, "creator_id") and na not in seen:
                    seen.add(na)
                    aliases.append(na)
        elif isinstance(raw_aliases, str) and raw_aliases.strip():
            na = normalize_id(raw_aliases)
            if na and na != cid and not validate_id(na, "creator_id"):
                aliases.append(na)
        out[cid] = {
            "public_key": pub,
            "creator_anchor": anchor,
            "creator_handle": handle,
            "source_origin": origin,
            "aliases": aliases,
        }
    return out


def _normalize_followed_creators(raw_fc: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_fc, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for raw_cid, entry in raw_fc.items():
        cid = normalize_id(str(raw_cid or ""))
        if not cid or validate_id(cid, "creator_id"):
            continue
        if not isinstance(entry, dict):
            continue
        known = entry.get("known_packs")
        known_list = (
            sorted({normalize_id(str(p)) for p in known if normalize_id(str(p))})
            if isinstance(known, list)
            else []
        )
        out[cid] = {
            "catalog_url": str(entry.get("catalog_url") or ""),
            "source": str(entry.get("source") or entry.get("catalog_url") or cid),
            "display_name": str(entry.get("display_name") or cid),
            "auto_subscribe_new": bool(entry.get("auto_subscribe_new", False)),
            "known_packs": known_list,
            "followed_at": str(entry.get("followed_at") or ""),
            "last_checked_at": str(entry.get("last_checked_at") or ""),
        }
    return out


def _normalize_settings(
    raw_settings: Any,
    *,
    top_policy: str,
    followed_creators: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    settings = _default_settings()
    if isinstance(raw_settings, dict):
        if "allow_vanilla_lan_override" in raw_settings:
            settings["allow_vanilla_lan_override"] = bool(
                raw_settings["allow_vanilla_lan_override"]
            )
        if "debug_mode" in raw_settings:
            settings["debug_mode"] = bool(raw_settings["debug_mode"])
        if "github_oauth_client_id" in raw_settings:
            settings["github_oauth_client_id"] = str(
                raw_settings.get("github_oauth_client_id") or ""
            ).strip()
        if "github_app_client_id" in raw_settings:
            settings["github_app_client_id"] = str(
                raw_settings.get("github_app_client_id") or ""
            ).strip()
        if "p2p_tunnel_mode" in raw_settings:
            raw_mode = str(raw_settings.get("p2p_tunnel_mode") or "").strip().lower()
            if raw_mode in P2P_TUNNEL_MODES:
                settings["p2p_tunnel_mode"] = raw_mode
        if "p2p_relay_urls" in raw_settings:
            settings["p2p_relay_urls"] = normalize_p2p_relay_urls(
                raw_settings.get("p2p_relay_urls"),
                strict=False,
            )
        raw_auto = raw_settings.get("auto_subscribe_followed_creators")
        if isinstance(raw_auto, list):
            settings["auto_subscribe_followed_creators"] = sorted(
                {normalize_id(str(c)) for c in raw_auto if normalize_id(str(c))}
            )
    settings["conflict_policy"] = top_policy if top_policy in CONFLICT_POLICIES else "auto_remap"
    if followed_creators:
        from_fc = sorted(
            cid for cid, info in followed_creators.items() if info.get("auto_subscribe_new")
        )
        if from_fc or not settings["auto_subscribe_followed_creators"]:
            settings["auto_subscribe_followed_creators"] = from_fc
    return settings


def _normalize_loaded_state(raw: dict[str, Any]) -> dict[str, Any]:
    state = _default_state()
    if isinstance(raw.get("friends"), dict):
        state["friends"] = dict(raw["friends"])
    if isinstance(raw.get("subscriptions"), dict):
        state["subscriptions"] = dict(raw["subscriptions"])
    state["followed_creators"] = _normalize_followed_creators(raw.get("followed_creators"))
    if isinstance(raw.get("tofu_pins"), dict):
        state["tofu_pins"] = {
            str(k): str(v).strip().lower()
            for k, v in raw["tofu_pins"].items()
            if isinstance(k, str) and isinstance(v, str) and v.strip()
        }
    state["creator_pins"] = _normalize_creator_pins(raw.get("creator_pins"))
    if isinstance(raw.get("trusted_creators"), dict):
        state["trusted_creators"] = dict(raw["trusted_creators"])
    if isinstance(raw.get("vault_credentials"), dict):
        state["vault_credentials"] = dict(raw["vault_credentials"])

    policy = raw.get("conflict_policy", "auto_remap")
    if policy not in CONFLICT_POLICIES and isinstance(raw.get("settings"), dict):
        policy = raw["settings"].get("conflict_policy", "auto_remap")
    if policy in CONFLICT_POLICIES:
        state["conflict_policy"] = policy
    state["settings"] = _normalize_settings(
        raw.get("settings"),
        top_policy=state["conflict_policy"],
        followed_creators=state["followed_creators"],
    )

    if isinstance(raw.get("manual_conflict_overrides"), dict):
        state["manual_conflict_overrides"] = dict(raw["manual_conflict_overrides"])
    raw_draft_cid = raw.get("local_draft_creator_id")
    if isinstance(raw_draft_cid, str) and raw_draft_cid.strip():
        norm_draft_cid = normalize_id(raw_draft_cid)
        if norm_draft_cid and not validate_id(norm_draft_cid, "local_draft_creator_id"):
            state["local_draft_creator_id"] = norm_draft_cid
    if isinstance(raw.get("github_auth"), dict):
        state["github_auth"] = dict(raw["github_auth"])
    if isinstance(raw.get("managed_repo_paths"), list):
        state["managed_repo_paths"] = [str(p) for p in raw["managed_repo_paths"] if p]
    if isinstance(raw.get("managed_pic_urls"), list):
        state["managed_pic_urls"] = [str(u) for u in raw["managed_pic_urls"] if u]
    if "user_configs_backup" in raw:
        val = raw["user_configs_backup"]
        state["user_configs_backup"] = str(val) if val is not None else None
    if isinstance(raw.get("last_sync_summary"), dict):
        state["last_sync_summary"] = dict(raw["last_sync_summary"])
    return state


def load_state(profile: Path | str) -> dict[str, Any]:
    """Load config/edopro_studio.json, auto-migrating legacy config/roes_packs.json if present."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state_path = safe_profile / STUDIO_STATE_REL
        if state_path.is_file():
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError(f"Invalid state file (expected JSON object): {state_path}")
            sv = raw.get("schema_version")
            if sv not in (None, STUDIO_STATE_SCHEMA_VERSION):
                raise ValueError(f"Unsupported edopro_studio.json schema_version: {sv!r}")
            return _normalize_loaded_state(raw)

        legacy_path = safe_profile / LEGACY_ROES_STATE_REL
        if legacy_path.is_file():
            raw_legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
            if not isinstance(raw_legacy, dict):
                raise ValueError(f"Invalid legacy state file (expected JSON object): {legacy_path}")
            migrated = _normalize_loaded_state(raw_legacy)
            save_state(safe_profile, migrated)
            return migrated

        return _default_state()


def save_state(profile: Path | str, state: dict[str, Any]) -> Path:
    """Atomically write config/edopro_studio.json inside profile."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state_path = safe_profile / STUDIO_STATE_REL
        policy = state.get("conflict_policy", "auto_remap")
        if policy not in CONFLICT_POLICIES:
            policy = "auto_remap"
        followed_creators = _normalize_followed_creators(state.get("followed_creators"))
        creator_pins = _normalize_creator_pins(state.get("creator_pins"))
        settings = _normalize_settings(
            state.get("settings"),
            top_policy=policy,
            followed_creators=followed_creators,
        )
        raw_draft = state.get("local_draft_creator_id")
        draft_cid = ""
        if raw_draft is not None and str(raw_draft).strip():
            if not isinstance(raw_draft, str):
                raise ValueError("local_draft_creator_id must be a string")
            norm_draft = normalize_id(raw_draft)
            draft_errs = validate_id(norm_draft, "local_draft_creator_id")
            if draft_errs:
                raise ValueError("; ".join(draft_errs))
            draft_cid = norm_draft

        payload = {
            "schema_version": STUDIO_STATE_SCHEMA_VERSION,
            "friends": dict(sorted((state.get("friends") or {}).items())),
            "subscriptions": dict(sorted((state.get("subscriptions") or {}).items())),
            "followed_creators": dict(sorted(followed_creators.items())),
            "settings": settings,
            "tofu_pins": dict(sorted((state.get("tofu_pins") or {}).items())),
            "creator_pins": dict(sorted(creator_pins.items())),
            "trusted_creators": dict(sorted((state.get("trusted_creators") or {}).items())),
            "vault_credentials": dict(sorted((state.get("vault_credentials") or {}).items())),
            "conflict_policy": policy,
            "manual_conflict_overrides": dict(state.get("manual_conflict_overrides") or {}),
            "local_draft_creator_id": draft_cid,
            "github_auth": dict(state.get("github_auth") or {}),
            "managed_repo_paths": list(state.get("managed_repo_paths") or []),
            "managed_pic_urls": list(state.get("managed_pic_urls") or []),
            "user_configs_backup": state.get("user_configs_backup"),
            "last_sync_summary": state.get("last_sync_summary"),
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


def _is_http_url(value: str) -> bool:
    parsed = urllib.parse.urlsplit(value)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _http_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    http_fn: HttpFn | None = None,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported HTTP URL: {url!r}")

    if http_fn is not None:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "EDOPro-Custom-Studio/1.0", **(headers or {})},
            method="GET",
        )
        # Support both urllib-style http_fn(req) -> response and tuple-returning mocks.
        try:
            probe = http_fn(req)
        except urllib.error.HTTPError as exc:
            raw_err = exc.read() if hasattr(exc, "read") else b""
            err_headers = dict(getattr(exc, "headers", {}) or {})
            return int(getattr(exc, "code", 500)), err_headers, raw_err
        except urllib.error.URLError as exc:
            raise GitHubAuthError(f"Network error contacting {url}: {exc.reason}") from exc

        if isinstance(probe, tuple):
            if len(probe) == 3:
                st, hdrs, body = probe
                raw_body = body.encode("utf-8") if isinstance(body, str) else bytes(body)
                return int(st), dict(hdrs or {}), raw_body
            if len(probe) == 2:
                st, body = probe
                raw_body = body.encode("utf-8") if isinstance(body, str) else bytes(body)
                return int(st), {}, raw_body
        if isinstance(probe, (bytes, bytearray)):
            return 200, {}, bytes(probe)
        if hasattr(probe, "read"):
            if hasattr(probe, "__enter__"):
                with probe as handle:
                    st = getattr(handle, "status", None)
                    if st is None and callable(getattr(handle, "getcode", None)):
                        st = handle.getcode()
                    hdrs = dict(getattr(handle, "headers", {}) or {})
                    raw = handle.read()
            else:
                st = getattr(probe, "status", None)
                if st is None and callable(getattr(probe, "getcode", None)):
                    st = probe.getcode()
                hdrs = dict(getattr(probe, "headers", {}) or {})
                raw = probe.read()
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            if len(raw) > _MAX_HTTP_BYTES:
                raise ValueError(f"HTTP response exceeds {_MAX_HTTP_BYTES} byte limit: {url}")
            return int(st or 200), hdrs, raw

    try:
        resp = http_request(
            url,
            method="GET",
            headers={"User-Agent": "EDOPro-Custom-Studio/1.0", **(headers or {})},
        )
    except urllib.error.HTTPError as exc:
        raw_err = exc.read() if hasattr(exc, "read") else b""
        err_headers = dict(getattr(exc, "headers", {}) or {})
        raw = bytes(raw_err)
        if len(raw) > _MAX_HTTP_BYTES:
            raise ValueError(f"HTTP response exceeds {_MAX_HTTP_BYTES} byte limit: {url}")
        return int(getattr(exc, "code", 500)), err_headers, raw
    except urllib.error.URLError as exc:
        raise GitHubAuthError(f"Network error contacting {url}: {exc.reason}") from exc

    if len(resp.body) > _MAX_HTTP_BYTES:
        raise ValueError(f"HTTP response exceeds {_MAX_HTTP_BYTES} byte limit: {url}")
    return int(resp.status), dict(resp.headers), bytes(resp.body)


def _http_get_bytes(url: str, *, http_fn: HttpFn | None = None) -> bytes:
    if http_fn is None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Unsupported HTTP URL: {url!r}")
        try:
            raw = http_get_bytes(
                url,
                headers={"User-Agent": "EDOPro-Custom-Studio/1.0"},
            )
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as exc:
            raise GitHubAuthError(f"Network error contacting {url}: {exc.reason}") from exc
        if len(raw) > _MAX_HTTP_BYTES:
            raise ValueError(f"HTTP response exceeds {_MAX_HTTP_BYTES} byte limit: {url}")
        return raw

    status, _, raw = _http_get(url, http_fn=http_fn)
    if status >= 400:
        raise urllib.error.HTTPError(url, status, f"HTTP {status}", {}, None)  # type: ignore[arg-type]
    return raw


def _http_get_json(url: str, *, http_fn: HttpFn | None = None) -> dict[str, Any]:
    raw = _http_get_bytes(url, http_fn=http_fn)
    loaded = json.loads(raw.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected JSON object from {url}")
    return loaded


def _try_fetch_pack_json(
    url: str, *, http_fn: HttpFn | None = None
) -> dict[str, Any] | None:
    try:
        status, _, raw = _http_get(
            url, headers={"Accept": "application/json"}, http_fn=http_fn
        )
    except (GitHubAuthError, urllib.error.URLError, OSError, ValueError):
        return None
    if status >= 400 or not raw:
        return None
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _looks_like_hosted_git_repo_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url.rstrip("/"))
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if parsed.netloc.lower() not in ("github.com", "gitlab.com", "codeberg.org", "bitbucket.org"):
        return False
    parts = [p for p in parsed.path.split("/") if p]
    return len(parts) == 2


def resolve_source(
    source: str,
    state: dict[str, Any] | None = None,
    *,
    http_fn: HttpFn | None = None,
    default_repo: str = DEFAULT_GITHUB_PACK_REPO,
    _visited_friends: set[str] | None = None,
) -> dict[str, Any]:
    """Resolve a friend alias, local dir/tarball, URL, GitHub handle, or owner/repo shorthand."""
    raw = str(source or "").strip()
    if not raw:
        raise ValueError("Pack source cannot be empty")

    friends = (state or {}).get("friends", {}) if isinstance(state, dict) else {}
    visited = set(_visited_friends or ())

    # 1. Friend alias lookup
    friend_key: str | None = None
    if raw in friends:
        friend_key = raw
    else:
        norm = normalize_id(raw)
        if norm and norm in friends:
            friend_key = norm

    if friend_key is not None and friend_key not in visited:
        visited.add(friend_key)
        entry = friends[friend_key]
        if not isinstance(entry, dict) or not str(entry.get("source") or "").strip():
            raise ValueError(f"Friend entry for {friend_key!r} has an empty source")
        inner = resolve_source(
            str(entry["source"]).strip(),
            state,
            http_fn=http_fn,
            default_repo=default_repo,
            _visited_friends=visited,
        )
        inner["friend_id"] = friend_key
        if entry.get("pic_url") and not inner.get("pic_url"):
            inner["pic_url"] = str(entry["pic_url"])
        return inner

    # 2. Local directory or .tar.gz / .tgz archive
    local_candidate = Path(raw).expanduser()
    if local_candidate.is_dir():
        resolved_dir = str(local_candidate.resolve())
        return {
            "input": raw,
            "kind": "local_dir",
            "resolved_source": resolved_dir,
            "pack_meta": None,
        }
    if local_candidate.is_file() and local_candidate.name.endswith((".tar.gz", ".tgz")):
        resolved_file = str(local_candidate.resolve())
        return {
            "input": raw,
            "kind": "local_archive",
            "resolved_source": resolved_file,
            "pack_meta": None,
        }

    # 3. http:// / https:// URLs
    if _is_http_url(raw):
        base = raw.rstrip("/")
        if base.endswith(".git"):
            return {
                "input": raw,
                "kind": "git",
                "resolved_source": raw,
                "repo_url": raw,
                "pack_meta": None,
            }
        if base.endswith((".tar.gz", ".tgz")):
            return {
                "input": raw,
                "kind": "http_archive",
                "resolved_source": base,
                "pack_meta": None,
            }
        if base.endswith("/pack.json") or _PACK_JSON_ASSET_RE.search(base):
            meta = _try_fetch_pack_json(base, http_fn=http_fn)
            return {
                "input": raw,
                "kind": "http_pack_json",
                "resolved_source": base,
                "pack_json_url": base,
                "pack_base_url": base.rsplit("/", 1)[0],
                "pack_meta": meta,
            }
        if _looks_like_hosted_git_repo_url(base):
            parsed = urllib.parse.urlsplit(base)
            parts = [p for p in parsed.path.split("/") if p]
            if parsed.netloc.lower() == "github.com" and len(parts) == 2:
                owner, repo = parts
                rel_url = f"https://github.com/{owner}/{repo}/releases/latest/download/pack.json"
                meta = _try_fetch_pack_json(rel_url, http_fn=http_fn)
                if meta is not None:
                    return {
                        "input": raw,
                        "kind": "github_release",
                        "resolved_source": rel_url,
                        "pack_json_url": rel_url,
                        "pack_base_url": rel_url[: -len("/pack.json")],
                        "github_repo": f"{owner}/{repo}",
                        "pack_meta": meta,
                    }
            return {
                "input": raw,
                "kind": "git",
                "resolved_source": f"{base}.git",
                "repo_url": f"{base}.git",
                "pack_meta": None,
            }
        return {
            "input": raw,
            "kind": "http_base",
            "resolved_source": base,
            "pack_base_url": base,
            "pack_meta": None,
        }

    # 4. Explicit git / ssh / file URLs
    if raw.startswith(("git@", "ssh://", "file://")):
        return {
            "input": raw,
            "kind": "git",
            "resolved_source": raw,
            "repo_url": raw,
            "pack_meta": None,
        }

    # 5. GitHub owner/repo shorthand
    if _GITHUB_SHORTHAND_RE.fullmatch(raw):
        owner, repo = raw.split("/", 1)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        rel_url = (
            f"https://github.com/{owner}/{repo_clean}/releases/latest/download/pack.json"
        )
        meta = _try_fetch_pack_json(rel_url, http_fn=http_fn)
        if meta is not None:
            return {
                "input": raw,
                "kind": "github_release",
                "resolved_source": rel_url,
                "pack_json_url": rel_url,
                "pack_base_url": rel_url[: -len("/pack.json")],
                "github_repo": f"{owner}/{repo_clean}",
                "pack_meta": meta,
            }
        git_url = f"https://github.com/{owner}/{repo_clean}.git"
        return {
            "input": raw,
            "kind": "github_repo",
            "resolved_source": f"{owner}/{repo_clean}",
            "repo_url": git_url,
            "github_repo": f"{owner}/{repo_clean}",
            "pack_meta": None,
        }

    # 6. Plain GitHub handle (e.g. "alice" -> tries alice/edopro-custom-packs release pack.json, falls back to repo)
    if _GITHUB_HANDLE_RE.fullmatch(raw):
        owner = raw
        rel_url = (
            f"https://github.com/{owner}/{default_repo}/releases/latest/download/pack.json"
        )
        meta = _try_fetch_pack_json(rel_url, http_fn=http_fn)
        if meta is not None:
            return {
                "input": raw,
                "kind": "github_release",
                "resolved_source": rel_url,
                "pack_json_url": rel_url,
                "pack_base_url": rel_url[: -len("/pack.json")],
                "github_handle": owner,
                "github_repo": f"{owner}/{default_repo}",
                "pack_meta": meta,
            }
        return {
            "input": raw,
            "kind": "github_repo",
            "resolved_source": f"{owner}/{default_repo}",
            "repo_url": f"https://github.com/{owner}/{default_repo}.git",
            "github_handle": owner,
            "github_repo": f"{owner}/{default_repo}",
            "pack_meta": None,
        }

    raise ValueError(f"Unsupported or missing pack source: {source!r}")


def _copy_regular_tree(src_dir: Path, dst_dir: Path) -> None:
    src_resolved = src_dir.resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    for current_root, dirnames, filenames in os.walk(src_resolved, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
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


def _flatten_single_wrapper_dir(stage_dir: Path) -> None:
    if list(stage_dir.glob("*.cdb")):
        return

    inner_pack = stage_dir / "pack"
    if (
        (stage_dir / "pack.json").is_file()
        and inner_pack.is_dir()
        and (list(inner_pack.glob("*.cdb")) or (inner_pack / "pack.json").is_file())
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


def _safe_extract_tar_bytes(archive_bytes: bytes, dest_dir: Path) -> None:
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


def _verify_pack_json_files(stage_dir: Path, pack_meta: dict[str, Any]) -> None:
    files_map = pack_meta.get("files")
    if not isinstance(files_map, dict):
        return
    stage_resolved = stage_dir.resolve()
    for rel_str, expected_sha in files_map.items():
        if not isinstance(rel_str, str) or not isinstance(expected_sha, str):
            raise ValueError("Invalid files entry in pack.json")
        if rel_str.startswith(("/", "\\")) or "\\" in rel_str or "\x00" in rel_str:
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


def _find_pack_root_in_clone(clone_dir: Path) -> tuple[Path, Path | None]:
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


def _extract_github_owner(url: str) -> str:
    """Extract normalized GitHub owner from github.com or raw.githubusercontent.com URLs."""
    if not isinstance(url, str):
        return ""
    cleaned = url.strip()
    if not _is_http_url(cleaned):
        return ""
    parsed = urllib.parse.urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    if host not in ("github.com", "www.github.com", "raw.githubusercontent.com"):
        return ""
    parts = [p for p in parsed.path.split("/") if p]
    return parts[0].lower() if parts else ""


def _format_source_origin(source: str) -> str:
    """Format normalized source_origin from an HTTP(S) URL or local path."""
    if not isinstance(source, str):
        return ""
    cleaned = source.strip()
    if not cleaned:
        return ""
    if not _is_http_url(cleaned):
        return "local"
    parsed = urllib.parse.urlsplit(cleaned)
    host = (parsed.hostname or parsed.netloc).lower()
    parts = [p for p in parsed.path.split("/") if p]
    if host in ("github.com", "www.github.com", "raw.githubusercontent.com") and len(parts) >= 2:
        owner = parts[0].lower()
        repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
        return f"github.com/{owner}/{repo}"
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    origin = f"{netloc}{path}"
    if len(origin) > 120:
        origin = origin[:120].rstrip("/")
    return origin


def _verify_source_origin(
    actual_url: str,
    desc: dict[str, Any],
    key_str: str = "",
) -> None:
    """Verify HTTP(S) fetch origin against claimed source_url and github:<handle> anchor."""
    if (
        not isinstance(actual_url, str)
        or not actual_url.strip().lower().startswith(("http://", "https://"))
    ):
        return
    if not isinstance(desc, dict):
        return

    actual_owner = _extract_github_owner(actual_url)
    if not actual_owner:
        return

    claimed_source = str(desc.get("source_url") or "").strip()
    if claimed_source and _is_http_url(claimed_source):
        claimed_owner = _extract_github_owner(claimed_source)
        if claimed_owner and actual_owner.lower() != claimed_owner.lower():
            raise SecurityError(
                f"Origin mismatch for {key_str or 'pack'}: fetched from GitHub owner {actual_owner!r} but descriptor source_url claims {claimed_owner!r}",
                reason="origin_mismatch",
                pack_key_str=key_str,
            )

    anchor = str(desc.get("creator_anchor") or "").strip()
    if anchor.startswith("github:"):
        anchor_handle = anchor[len("github:") :].strip()
        if anchor_handle and actual_owner.lower() != anchor_handle.lower():
            raise SecurityError(
                f"Origin mismatch for {key_str or 'pack'}: fetched from GitHub owner {actual_owner!r} but creator_anchor claims {anchor_handle!r}",
                reason="origin_mismatch",
                pack_key_str=key_str,
            )


def _verify_descriptor_tofu(
    desc: dict[str, Any] | None,
    tofu_pins: dict[str, str],
    *,
    allow_unsigned: bool,
    fallback_pack_key: str = "",
    creator_pins: dict[str, Any] | None = None,
    allow_key_rotation: bool = False,
) -> tuple[str, str | None]:
    """Verify Ed25519 signature and TOFU/creator pin; raise SecurityError on failure."""
    if desc is None:
        if fallback_pack_key and fallback_pack_key in tofu_pins:
            raise SecurityError(
                f"Missing pack.json signature for previously signed pack {fallback_pack_key}",
                reason="missing_signature_for_signed_pack",
                pack_key_str=fallback_pack_key,
            )
        if not allow_unsigned:
            raise SecurityError(
                "Unsigned pack rejected (missing pack.json)",
                reason="unsigned_rejected",
                pack_key_str=fallback_pack_key,
            )
        return "unsigned", None

    cid = str(desc.get("creator_id") or "")
    pid = str(desc.get("pack_id") or "")
    key = pack_key(cid, pid) if (cid and pid) else fallback_pack_key
    ok, status_str, pub_hex = verify_pack_tofu(
        desc,
        tofu_pins,
        allow_unsigned=allow_unsigned,
        creator_pins=creator_pins,
        allow_key_rotation=allow_key_rotation,
    )
    if not ok:
        raise SecurityError(
            f"Signature/TOFU verification failed for {key or 'pack'}: {status_str}",
            reason=status_str,
            pack_key_str=key,
        )
    return status_str, pub_hex


def _candidate_pack_urls(target_url: str) -> list[str]:
    cleaned = target_url.strip().rstrip("/")
    if cleaned.endswith("/pack.json") or _PACK_JSON_ASSET_RE.search(cleaned):
        return [cleaned]
    cands: list[str] = []
    if _looks_like_hosted_git_repo_url(cleaned):
        parsed = urllib.parse.urlsplit(cleaned)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.netloc.lower() == "github.com" and len(parts) == 2:
            owner, repo = parts
            cands.append(f"https://github.com/{owner}/{repo}/releases/latest/download/pack.json")
    cands.append(f"{cleaned}/pack.json")
    return cands


def _fetch_pack_descriptor_at_target(
    target_url: str,
    *,
    http_fn: HttpFn | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """Resolve an HTTP(S) pack or repo/release base URL and fetch its pack.json."""
    cleaned = target_url.strip().rstrip("/")
    if cleaned.endswith("/pack.json") or _PACK_JSON_ASSET_RE.search(cleaned):
        return cleaned, cleaned.rsplit("/", 1)[0], _http_get_json(cleaned, http_fn=http_fn)

    if _looks_like_hosted_git_repo_url(cleaned):
        parsed = urllib.parse.urlsplit(cleaned)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.netloc.lower() == "github.com" and len(parts) == 2:
            owner, repo = parts
            rel_url = f"https://github.com/{owner}/{repo}/releases/latest/download/pack.json"
            rel_meta = _try_fetch_pack_json(rel_url, http_fn=http_fn)
            if rel_meta is not None:
                return rel_url, rel_url[: -len("/pack.json")], rel_meta

    direct_url = f"{cleaned}/pack.json"
    return direct_url, cleaned, _http_get_json(direct_url, http_fn=http_fn)


def _follow_pack_moved_to(
    pack_meta: dict[str, Any],
    pack_json_url: str,
    pack_base_url: str,
    orig_pub: str,
    *,
    http_fn: HttpFn | None = None,
) -> tuple[dict[str, Any], str, str, str | None]:
    """Follow up to 2 signed HTTP(S) moved_to pack hops with cycle and key checks."""
    orig_url = pack_json_url
    current_meta = pack_meta
    current_url = pack_json_url
    current_base = pack_base_url
    visited: set[str] = {pack_json_url.rstrip("/")}

    for _hop in range(2):
        moved_raw = str(current_meta.get("moved_to") or "").strip()
        if not moved_raw or not _is_http_url(moved_raw):
            break

        cur_key = pack_key(
            str(current_meta.get("creator_id") or ""),
            str(current_meta.get("pack_id") or ""),
        )
        if moved_raw.rstrip("/") in visited or any(
            cand.rstrip("/") in visited for cand in _candidate_pack_urls(moved_raw)
        ):
            raise SecurityError(
                f"Pack migration cycle detected at {moved_raw}",
                reason="migration_cycle",
                pack_key_str=cur_key,
            )

        next_url, next_base, next_meta = _fetch_pack_descriptor_at_target(
            moved_raw, http_fn=http_fn
        )
        next_key = pack_key(
            str(next_meta.get("creator_id") or ""),
            str(next_meta.get("pack_id") or ""),
        )
        if next_url.rstrip("/") in visited:
            raise SecurityError(
                f"Pack migration cycle detected at {next_url}",
                reason="migration_cycle",
                pack_key_str=next_key,
            )
        visited.add(moved_raw.rstrip("/"))
        visited.add(next_url.rstrip("/"))

        ok_mig, mig_status, mig_pub = verify_pack_tofu(
            next_meta, {}, allow_unsigned=False
        )
        if not ok_mig or mig_pub is None:
            raise SecurityError(
                f"Migrated pack.json at {next_url} failed signature verification: {mig_status}",
                reason="migration_key_mismatch" if mig_status == "unsigned_rejected" else mig_status,
                pack_key_str=next_key,
            )
        if not hmac.compare_digest(mig_pub, orig_pub):
            raise SecurityError(
                f"Migrated pack.json signing key mismatch at {next_url}",
                reason="migration_key_mismatch",
                pack_key_str=next_key,
            )
        current_meta = next_meta
        current_url = next_url
        current_base = next_base

    remaining = str(current_meta.get("moved_to") or "").strip()
    if remaining and _is_http_url(remaining):
        raise SecurityError(
            f"Pack migration exceeded maximum of 2 hops from {orig_url}",
            reason="migration_too_many_hops",
            pack_key_str=pack_key(
                str(current_meta.get("creator_id") or ""),
                str(current_meta.get("pack_id") or ""),
            ),
        )

    migrated_from = orig_url if current_url != orig_url else None
    return current_meta, current_url, current_base, migrated_from


def _stage_http_pack_from_meta(
    pack_meta: dict[str, Any],
    pack_base_url: str,
    stage_dir: Path,
    *,
    http_fn: HttpFn | None = None,
) -> None:
    archive_candidates: list[str] = []
    explicit_archive = pack_meta.get("archive_url")
    if explicit_archive:
        archive_candidates.append(str(explicit_archive))
    else:
        cid = str(pack_meta.get("creator_id") or "").strip()
        pid = str(pack_meta.get("pack_id") or "").strip()
        if cid and pid:
            archive_candidates.append(f"{pack_base_url}/{cid}__{pid}-pack.tar.gz")
        archive_candidates.append(f"{pack_base_url}/pack.tar.gz")

    archive_bytes: bytes | None = None
    for cand_url in archive_candidates:
        if not _is_http_url(cand_url):
            raise ValueError(f"pack.json archive_url must be http:// or https://: {cand_url!r}")
        status, _, raw = _http_get(cand_url, http_fn=http_fn)
        if status < 400 and raw:
            archive_bytes = raw
            break

    if archive_bytes is not None:
        _safe_extract_tar_bytes(archive_bytes, stage_dir)
    else:
        files_map = pack_meta.get("files")
        if not isinstance(files_map, dict) or not files_map:
            raise FileNotFoundError(
                f"No pack archive found at {archive_candidates[0]} and no files manifest present"
            )
        stage_resolved = stage_dir.resolve()
        for rel_str in sorted(files_map.keys()):
            if rel_str.startswith(("/", "\\")) or "\\" in rel_str or "\x00" in rel_str:
                raise ValueError(f"Unsafe file path in pack.json: {rel_str!r}")
            rel = Path(rel_str)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe file path in pack.json: {rel_str!r}")
            out_path = (stage_resolved / rel).resolve()
            if not out_path.is_relative_to(stage_resolved):
                raise ValueError(f"Unsafe file path in pack.json: {rel_str!r}")
            file_bytes = _http_get_bytes(f"{pack_base_url}/{rel_str}", http_fn=http_fn)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(file_bytes)

    if (stage_dir / "pack.json").is_file():
        staged_meta = json.loads((stage_dir / "pack.json").read_text(encoding="utf-8"))
        if isinstance(staged_meta, dict):
            pack_meta_pub = (pack_meta.get("signature") or {}).get("public_key")
            staged_pub = (staged_meta.get("signature") or {}).get("public_key")
            if pack_meta_pub and staged_pub and pack_meta_pub != staged_pub:
                raise SecurityError(
                    "Staged archive pack.json signing key differs from fetched pack.json",
                    reason="archive_descriptor_mismatch",
                )
    _atomic_write_json(stage_dir / "pack.json", pack_meta)
    _verify_pack_json_files(stage_dir, pack_meta)


def stage_pack_source(
    source: str,
    stage_dir: Path,
    state: dict[str, Any],
    *,
    allow_unsigned: bool = True,
    allow_key_rotation: bool = False,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Resolve, stage, TOFU-verify, and hash-check a pack source into stage_dir."""
    resolved = resolve_source(source, state, http_fn=http_fn)
    kind = resolved["kind"]
    tofu_pins = dict(state.get("tofu_pins") or {})
    creator_pins = dict(state.get("creator_pins") or {})

    tofu_status = "unsigned"
    public_key: str | None = None
    source_base_url = str(resolved.get("pack_base_url") or "")
    canonical_source = str(resolved["resolved_source"])
    discovered_pic: str | None = resolved.get("pic_url")
    migrated_from: str | None = None
    orig_creator_id = ""

    if kind == "local_dir":
        src_dir = Path(canonical_source)
        outer_pack_json = src_dir / "pack.json"
        inner_pack_dir = src_dir / "pack"
        if (
            outer_pack_json.is_file()
            and not list(src_dir.glob("*.cdb"))
            and inner_pack_dir.is_dir()
            and list(inner_pack_dir.glob("*.cdb"))
        ):
            _copy_regular_tree(inner_pack_dir, stage_dir)
            if not (stage_dir / "pack.json").is_file():
                shutil.copy2(outer_pack_json, stage_dir / "pack.json")
        else:
            _copy_regular_tree(src_dir, stage_dir)

    elif kind == "local_archive":
        _safe_extract_tar_bytes(Path(canonical_source).read_bytes(), stage_dir)

    elif kind in ("http_pack_json", "github_release"):
        pack_json_url = str(resolved["pack_json_url"])
        pack_base_url = str(resolved["pack_base_url"])
        pack_meta = resolved.get("pack_meta")
        if pack_meta is None:
            pack_meta = _http_get_json(pack_json_url, http_fn=http_fn)
        tofu_status, public_key = _verify_descriptor_tofu(
            pack_meta,
            tofu_pins,
            allow_unsigned=allow_unsigned,
            creator_pins=creator_pins,
            allow_key_rotation=allow_key_rotation,
        )
        if (
            public_key is not None
            and isinstance(pack_meta.get("moved_to"), str)
            and _is_http_url(pack_meta["moved_to"].strip())
        ):
            orig_creator_id = normalize_id(str(pack_meta.get("creator_id") or ""))
            pack_meta, pack_json_url, pack_base_url, migrated_from = _follow_pack_moved_to(
                pack_meta, pack_json_url, pack_base_url, public_key, http_fn=http_fn
            )
            canonical_source = pack_json_url
            source_base_url = pack_base_url
            tofu_status, public_key = _verify_descriptor_tofu(
                pack_meta,
                tofu_pins,
                allow_unsigned=allow_unsigned,
                creator_pins=creator_pins,
                allow_key_rotation=allow_key_rotation,
            )
        _stage_http_pack_from_meta(
            pack_meta, pack_base_url, stage_dir, http_fn=http_fn
        )

    elif kind == "http_archive":
        archive_bytes = _http_get_bytes(canonical_source, http_fn=http_fn)
        _safe_extract_tar_bytes(archive_bytes, stage_dir)
        source_base_url = canonical_source.rsplit("/", 1)[0]

    elif kind == "http_base":
        base = resolved["pack_base_url"]
        pack_json_url = f"{base}/pack.json"
        pack_meta = _try_fetch_pack_json(pack_json_url, http_fn=http_fn)
        if pack_meta is not None:
            tofu_status, public_key = _verify_descriptor_tofu(
                pack_meta,
                tofu_pins,
                allow_unsigned=allow_unsigned,
                creator_pins=creator_pins,
                allow_key_rotation=allow_key_rotation,
            )
            if (
                public_key is not None
                and isinstance(pack_meta.get("moved_to"), str)
                and _is_http_url(pack_meta["moved_to"].strip())
            ):
                orig_creator_id = normalize_id(str(pack_meta.get("creator_id") or ""))
                pack_meta, pack_json_url, base, migrated_from = _follow_pack_moved_to(
                    pack_meta, pack_json_url, base, public_key, http_fn=http_fn
                )
                canonical_source = pack_json_url
                source_base_url = base
                tofu_status, public_key = _verify_descriptor_tofu(
                    pack_meta,
                    tofu_pins,
                    allow_unsigned=allow_unsigned,
                    creator_pins=creator_pins,
                    allow_key_rotation=allow_key_rotation,
                )
            _stage_http_pack_from_meta(pack_meta, base, stage_dir, http_fn=http_fn)
        else:
            raw_probe = _http_get_bytes(base, http_fn=http_fn)
            if raw_probe[:2] == b"\x1f\x8b":
                _safe_extract_tar_bytes(raw_probe, stage_dir)
            else:
                raise ValueError(f"HTTP source did not serve pack.json or .tar.gz: {base}")

    elif kind in ("git", "github_repo"):
        git_url = str(resolved.get("repo_url") or canonical_source)
        with tempfile.TemporaryDirectory(prefix="studio-git-clone-") as tmp_clone:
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
        canonical_source = git_url if kind == "git" else resolved["resolved_source"]

    else:
        raise ValueError(f"Unsupported resolved source kind: {kind!r}")

    # Verify staged pack.json (for local/archive/git/http_archive or second pass)
    staged_desc: dict[str, Any] | None = None
    pack_json_path = stage_dir / "pack.json"
    if pack_json_path.is_file():
        loaded = json.loads(pack_json_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("Staged pack.json must be a JSON object")
        staged_desc = loaded
        tofu_status, public_key = _verify_descriptor_tofu(
            staged_desc,
            tofu_pins,
            allow_unsigned=allow_unsigned,
            creator_pins=creator_pins,
            allow_key_rotation=allow_key_rotation,
        )
        _verify_pack_json_files(stage_dir, staged_desc)
        if not discovered_pic and staged_desc.get("pic_url_template"):
            discovered_pic = str(staged_desc["pic_url_template"])
    else:
        tofu_status, public_key = _verify_descriptor_tofu(
            None,
            tofu_pins,
            allow_unsigned=allow_unsigned,
            creator_pins=creator_pins,
            allow_key_rotation=allow_key_rotation,
        )

    return {
        "resolved": resolved,
        "canonical_source": canonical_source,
        "source_base_url": source_base_url,
        "discovered_pic": discovered_pic,
        "pack_desc": staged_desc,
        "tofu_status": tofu_status,
        "public_key": public_key,
        "migrated_from": migrated_from,
        "orig_creator_id": orig_creator_id,
    }


def _load_cdb_card_map(stage_dir: Path, data_subpath: str = "") -> dict[int, dict[str, Any]]:
    data_dir = stage_dir / data_subpath if data_subpath else stage_dir
    if not data_dir.is_dir():
        return {}
    cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb"))
    cards: dict[int, dict[str, Any]] = {}
    for cdb in cdb_files:
        conn = sqlite3.connect(cdb)
        try:
            has_datas = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='datas'"
            ).fetchone()
            if not has_datas:
                continue
            has_texts = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='texts'"
            ).fetchone()
            if has_texts:
                rows = conn.execute(
                    "SELECT d.id, d.type, d.atk, d.def, d.level, d.race, d.attribute, "
                    "COALESCE(t.name, ''), COALESCE(t.desc, '') "
                    "FROM datas d LEFT JOIN texts t ON d.id = t.id"
                ).fetchall()
            else:
                rows = [
                    (*row, "", "")
                    for row in conn.execute(
                        "SELECT id, type, atk, def, level, race, attribute FROM datas"
                    ).fetchall()
                ]
            for cid, ctype, atk, defense, level, race, attr, name, desc in rows:
                passcode = int(cid)
                cards[passcode] = {
                    "passcode": passcode,
                    "type": int(ctype or 0),
                    "atk": int(atk or 0),
                    "def": int(defense or 0),
                    "level": int(level or 0),
                    "race": int(race or 0),
                    "attribute": int(attr or 0),
                    "name": str(name or f"Card {passcode}"),
                    "desc": str(desc or ""),
                }
        finally:
            conn.close()
    return cards


def _safe_art_rel_path(raw_key: str) -> tuple[str, str]:
    cleaned = str(raw_key or "").strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or "\x00" in cleaned:
        raise ValueError(f"Unsafe art path: {raw_key!r}")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or ".." in parts or "." in parts:
        raise ValueError(f"Unsafe art path: {raw_key!r}")
    filename = parts[-1]
    return "/".join(parts), filename


def _evict_profile_pic_copies(profile_dir: Path | None, passcode: int) -> list[str]:
    if profile_dir is None:
        return []
    pics_root = profile_dir / "pics"
    if not pics_root.is_dir():
        return []
    evicted: list[str] = []
    for ext in _ART_SUFFIXES:
        candidate = pics_root / f"{passcode}{ext}"
        if candidate.is_file() or candidate.is_symlink():
            candidate.unlink(missing_ok=True)
            evicted.append(str(candidate))
    return evicted


def _download_public_art(
    rel_key: str,
    pic_name: str,
    passcode_str: str,
    pack_desc: dict[str, Any],
    *,
    source_base_url: str = "",
    http_fn: HttpFn | None = None,
) -> bytes:
    art_urls = pack_desc.get("art_urls")
    if isinstance(art_urls, dict):
        for lookup in (rel_key, pic_name, passcode_str):
            if lookup in art_urls and isinstance(art_urls[lookup], str):
                return _http_get_bytes(art_urls[lookup], http_fn=http_fn)

    art_base_url = str(pack_desc.get("art_base_url") or "").strip().rstrip("/")
    if art_base_url:
        candidates = [f"{art_base_url}/{pic_name}"]
        if rel_key != pic_name:
            candidates.append(f"{art_base_url}/{rel_key}")
        for url in candidates:
            status, _, raw = _http_get(url, http_fn=http_fn)
            if status < 400 and raw:
                return raw
        raise urllib.error.HTTPError(
            candidates[0], 404, f"Art file not found at {candidates[0]}", {}, None  # type: ignore[arg-type]
        )

    pic_template = str(pack_desc.get("pic_url_template") or "").strip()
    if pic_template and "{}" in pic_template:
        url = pic_template.format(passcode_str)
        return _http_get_bytes(url, http_fn=http_fn)

    if source_base_url and _is_http_url(source_base_url):
        base = source_base_url.rstrip("/")
        candidates = [f"{base}/{pic_name}"]
        if rel_key != pic_name:
            candidates.append(f"{base}/{rel_key}")
        for url in candidates:
            status, _, raw = _http_get(url, http_fn=http_fn)
            if status < 400 and raw:
                return raw
        raise urllib.error.HTTPError(
            candidates[0], 404, f"Art file not found at {candidates[0]}", {}, None  # type: ignore[arg-type]
        )

    raise FileNotFoundError(f"No art URL configured for {rel_key}")


def _seed_existing_pics(
    existing_pack_dir: Path | str | None,
    target_pics_dir: Path,
    pics_subpath: str,
) -> None:
    if existing_pack_dir is None:
        return
    old_pics = Path(existing_pack_dir) / pics_subpath
    if not old_pics.is_dir():
        return
    target_pics_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(old_pics.iterdir()):
        if item.is_symlink() or not item.is_file():
            continue
        if item.suffix.lower() not in _ART_SUFFIXES:
            continue
        dest = target_pics_dir / item.name
        if not dest.exists():
            shutil.copy2(item, dest)


def sync_pack_artwork(
    staged_pack_dir: Path | str,
    pack_desc: dict[str, Any],
    *,
    profile: Path | str | None = None,
    existing_pack_dir: Path | str | None = None,
    vault_cfg: dict[str, Any] | None = None,
    http_fn: HttpFn | None = None,
    pics_subpath: str = "pics",
    data_subpath: str = "",
    evict_profile_pics: bool = True,
    source_base_url: str = "",
    force_procedural_if_missing: bool = False,
) -> dict[str, Any]:
    """Incrementally sync missing/changed artwork and evict stale profile pic copies."""
    stage_root = Path(staged_pack_dir)
    target_pics_dir = stage_root / pics_subpath
    target_pics_dir.mkdir(parents=True, exist_ok=True)

    _seed_existing_pics(existing_pack_dir, target_pics_dir, pics_subpath)

    safe_profile = ensure_safe_profile(profile) if profile is not None else None
    art_privacy = str(pack_desc.get("art_privacy") or "public")
    art_fallback_mode = str(pack_desc.get("art_fallback_mode") or "procedural")
    if force_procedural_if_missing and art_fallback_mode != "procedural":
        art_fallback_mode = "procedural"

    card_map = _load_cdb_card_map(stage_root, data_subpath=data_subpath)
    creator_id = str(pack_desc.get("creator_id") or "")
    pack_id = str(pack_desc.get("pack_id") or "")

    art_files_raw = pack_desc.get("art_files")
    targets: dict[str, str | None] = {}
    if isinstance(art_files_raw, dict) and art_files_raw:
        for raw_key, expected_sha in sorted(art_files_raw.items()):
            targets[str(raw_key)] = str(expected_sha).strip().lower() if expected_sha else None
    elif isinstance(pack_desc.get("art_urls"), dict) and pack_desc["art_urls"]:
        for raw_key in sorted(pack_desc["art_urls"].keys()):
            key_str = str(raw_key)
            if key_str.isdigit():
                key_str = f"pics/{key_str}.png"
            targets[key_str] = None
    elif (
        art_privacy == "private_vault"
        or pack_desc.get("art_base_url")
        or pack_desc.get("pic_url_template")
        or force_procedural_if_missing
    ):
        for code in sorted(card_map.keys()):
            has_local = any(
                (target_pics_dir / f"{code}{ext}").is_file() for ext in _ART_SUFFIXES
            )
            if not has_local:
                targets[f"pics/{code}.png"] = None

    downloaded_files: list[str] = []
    skipped_files: list[str] = []
    fallback_rendered: list[str] = []
    art_failed_cards: list[dict[str, Any]] = []
    updated_pic_codes_set: set[int] = set()
    evicted_profile_pics: list[str] = []

    for raw_key, expected_sha in targets.items():
        rel_key, pic_name = _safe_art_rel_path(raw_key)
        stem = Path(pic_name).stem
        passcode_int = int(stem) if stem.isdigit() else None
        local_pic_path = target_pics_dir / pic_name

        if expected_sha and local_pic_path.is_file():
            actual_sha = hashlib.sha256(local_pic_path.read_bytes()).hexdigest().lower()
            if actual_sha == expected_sha:
                skipped_files.append(rel_key)
                continue

        if not expected_sha and passcode_int is not None and any(
            (target_pics_dir / f"{passcode_int}{ext}").is_file() for ext in _ART_SUFFIXES
        ):
            skipped_files.append(rel_key)
            continue

        fetch_error: str | None = None
        art_bytes: bytes | None = None
        try:
            if art_privacy == "private_vault":
                if not vault_cfg:
                    raise ArtVaultError(
                        "Missing private vault invite or token for pack", status=401
                    )
                art_bytes = fetch_vault_art_file(
                    vault_cfg, pic_name, http_fn=http_fn
                )
            else:
                art_bytes = _download_public_art(
                    rel_key,
                    pic_name,
                    stem,
                    pack_desc,
                    source_base_url=source_base_url,
                    http_fn=http_fn,
                )

            if expected_sha:
                got_sha = hashlib.sha256(art_bytes).hexdigest().lower()
                if got_sha != expected_sha:
                    raise ValueError(
                        f"Artwork SHA-256 mismatch for {rel_key}: expected {expected_sha}, got {got_sha}"
                    )
        except Exception as exc:
            fetch_error = str(exc)
            art_bytes = None

        if art_bytes is not None:
            _atomic_write_bytes(local_pic_path, art_bytes)
            downloaded_files.append(rel_key)
            if passcode_int is not None:
                updated_pic_codes_set.add(passcode_int)
                if evict_profile_pics:
                    evicted_profile_pics.extend(
                        _evict_profile_pic_copies(safe_profile, passcode_int)
                    )
        else:
            card_meta = (
                dict(card_map.get(passcode_int, {}))
                if passcode_int is not None
                else {}
            )
            if passcode_int is not None and "passcode" not in card_meta:
                card_meta["passcode"] = passcode_int
            card_name = str(card_meta.get("name") or f"Card {stem}")
            art_failed_cards.append(
                {
                    "passcode": passcode_int,
                    "name": card_name,
                    "file": rel_key,
                    "reason": fetch_error or "Artwork download failed",
                }
            )
            if art_fallback_mode == "procedural" and passcode_int is not None:
                card_meta["creator"] = {"creator_id": creator_id, "pack_id": pack_id}
                png_bytes = render_procedural_card_png(card_meta)
                fallback_path = target_pics_dir / f"{passcode_int}.png"
                if local_pic_path != fallback_path and local_pic_path.is_file():
                    local_pic_path.unlink(missing_ok=True)
                _atomic_write_bytes(fallback_path, png_bytes)
                fallback_rendered.append(f"pics/{passcode_int}.png")
                updated_pic_codes_set.add(passcode_int)
                if evict_profile_pics:
                    evicted_profile_pics.extend(
                        _evict_profile_pic_copies(safe_profile, passcode_int)
                    )

    return {
        "updated_pic_codes": sorted(updated_pic_codes_set),
        "downloaded_files": downloaded_files,
        "skipped_files": skipped_files,
        "download_count": len(downloaded_files),
        "fallback_rendered": fallback_rendered,
        "art_failed_cards": art_failed_cards,
        "evicted_profile_pics": evicted_profile_pics,
        "art_substantive": bool(pack_desc.get("art_substantive", False)),
        "art_change_note": str(pack_desc.get("art_change_note") or ""),
        "art_revision": pack_desc.get("art_revision"),
        "art_sha256": pack_desc.get("art_sha256"),
    }


def _install_staged_pack(
    stage_dir: Path,
    profile: Path,
    creator_id: str,
    pack_id: str,
    *,
    script_path: str = "script",
    lflist_path: str = "lflists",
    pics_path: str = "pics",
) -> Path:
    packs_root = profile / PACKS_DIR_REL
    packs_root.mkdir(parents=True, exist_ok=True)
    dir_name = pack_dir_name(creator_id, pack_id)
    dest_dir = packs_root / dir_name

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


def sync_user_configs(profile: Path | str, state: dict[str, Any]) -> Path:
    """Synchronize managed subscriptions into stock-pure config/user_configs.json atomically."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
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
        prev_managed_paths = {
            str(p).lstrip("./") for p in state.get("managed_repo_paths", []) if p
        }
        active_paths = {
            str(sub.get("repo_path", "")).lstrip("./")
            for sub in subscriptions.values()
            if sub.get("repo_path")
        }
        filter_paths = prev_managed_paths | active_paths

        existing_repos = [
            repo
            for repo in cfg.get("repos", [])
            if isinstance(repo, dict)
            and str(repo.get("repo_path", "")).lstrip("./") not in filter_paths
        ]

        managed_repos: list[dict[str, Any]] = []
        managed_pic_urls: list[str] = []
        seen_pics: set[str] = set()

        for key in sorted(subscriptions.keys()):
            sub = subscriptions[key]
            repo_path = str(sub["repo_path"]).lstrip("./")
            entry: dict[str, Any] = {
                "repo_name": pack_key(sub["creator_id"], sub["pack_id"]),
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


def _resolve_vendor_dir(vendor_dir: Path | str | None, no_vendor_check: bool = False) -> Path | None:
    if no_vendor_check:
        return None
    if vendor_dir is None:
        return DEFAULT_VENDOR if (DEFAULT_VENDOR / "BabelCDB").is_dir() else None
    resolved = Path(vendor_dir).expanduser()
    if resolved == DEFAULT_VENDOR:
        return resolved if (resolved / "BabelCDB").is_dir() else None
    return resolved if resolved.is_dir() else None


def _select_manual_overrides(
    state: dict[str, Any],
    key: str,
    explicit_overrides: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if explicit_overrides is not None:
        return explicit_overrides
    stored = state.get("manual_conflict_overrides")
    if not isinstance(stored, dict) or not stored:
        return None
    if key in stored and isinstance(stored[key], dict):
        return stored[key]
    if any(k in stored for k in ("race_bit", "race_bits", "system_id", "system_ids", "setcode", "setcodes", "counter", "counters")):
        return stored
    return None


def sync_pack_from_source(
    profile: Path | str,
    source: str,
    *,
    creator_id: str | None = None,
    pack_id: str | None = None,
    source_url: str | None = None,
    pic_url: str | None = None,
    vault_cfg: dict[str, Any] | None = None,
    vault_invite: str | None = None,
    policy: str | None = None,
    manual_overrides: dict[str, Any] | None = None,
    allow_unsigned: bool = True,
    allow_key_rotation: bool = False,
    native_git: bool = False,
    data_path: str = "",
    script_path: str = "script",
    lflist_path: str = "lflists",
    pics_path: str = "pics",
    vendor_dir: Path | str | None = None,
    no_vendor_check: bool = False,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Subscribe to or update a custom pack with TOFU verification, conflict remapping, and incremental art sync."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)

        if native_git:
            resolved = resolve_source(source, state, http_fn=http_fn)
            git_url = str(resolved.get("repo_url") or resolved["resolved_source"])
            eff_creator = normalize_id(creator_id or resolved.get("github_handle") or "local")
            eff_pack = normalize_id(pack_id or Path(git_url.rstrip("/")).stem)
            errs = validate_id(eff_creator, "creator_id") + validate_id(eff_pack, "pack_id")
            if errs:
                raise ValueError("; ".join(errs))
            key = pack_key(eff_creator, eff_pack)
            repo_path = f"repositories/packs/{pack_dir_name(eff_creator, eff_pack)}"
            final_pic = normalize_pic_url(pic_url or resolved.get("pic_url"))
            eff_source_url = source_url or git_url
            subscription = {
                "creator_id": eff_creator,
                "pack_id": eff_pack,
                "display_name": eff_pack,
                "pack_version": "git",
                "source": git_url,
                "source_url": eff_source_url,
                "source_origin": _format_source_origin(eff_source_url),
                "creator_anchor": "",
                "creator_handle": str(resolved.get("github_handle") or ""),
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
                "tofu_status": "native_git",
                "public_key": None,
                "synced_at": _utc_now_iso(),
            }
            state["subscriptions"][key] = subscription
            sync_user_configs(safe_profile, state)
            save_state(safe_profile, state)
            return {
                "ok": True,
                "pack_key": key,
                "creator_id": eff_creator,
                "pack_id": eff_pack,
                "tofu_status": "native_git",
                "public_key": None,
                "remaps_applied": [],
                "attributed_rows": 0,
                "updated_pic_codes": [],
                "art_download_count": 0,
                "art_skipped_files": [],
                "art_failed_cards": [],
                "art_substantive": False,
                "art_change_note": "",
                "evicted_profile_pics": [],
                "subscription": subscription,
                "profile_compat_sha256": compute_profile_compat_sha256(
                    list(state["subscriptions"].values())
                ),
            }

        eff_policy = policy or state.get("conflict_policy") or "auto_remap"
        if eff_policy not in CONFLICT_POLICIES:
            raise ValueError(f"Unsupported conflict policy: {eff_policy!r}")

        with tempfile.TemporaryDirectory(prefix="studio-pack-stage-") as tmp_dir:
            stage_dir = Path(tmp_dir)
            staged_info = stage_pack_source(
                source,
                stage_dir,
                state,
                allow_unsigned=allow_unsigned,
                allow_key_rotation=allow_key_rotation,
                http_fn=http_fn,
            )

            data_dir = stage_dir / data_path if data_path else stage_dir
            if not data_dir.is_dir():
                raise FileNotFoundError(f"Pack data directory not found: {data_dir}")
            cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb"))
            if not cdb_files and not (stage_dir / "pack.json").is_file():
                raise ValueError(f"No .cdb files or pack.json found in pack source: {source}")

            inspected = inspect_pack_dir(stage_dir, data_subpath=data_path)
            migrated_from = staged_info.get("migrated_from")
            tofu_status = staged_info["tofu_status"]
            public_key = staged_info["public_key"]

            if tofu_status == "verified_renamed" or (
                migrated_from and staged_info.get("pack_desc") is not None
            ):
                eff_creator_id = normalize_id(str(inspected["creator_id"]))
                eff_pack_id = normalize_id(str(inspected["pack_id"]))
            else:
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

            # Re-check TOFU against the normalized key in case creator_id/pack_id was overridden
            if staged_info["pack_desc"] is not None:
                desc_for_tofu = dict(staged_info["pack_desc"])
                desc_for_tofu["creator_id"] = eff_creator_id
                desc_for_tofu["pack_id"] = eff_pack_id
            else:
                desc_for_tofu = None
            if desc_for_tofu is None:
                tofu_status, public_key = _verify_descriptor_tofu(
                    None,
                    state["tofu_pins"],
                    allow_unsigned=allow_unsigned,
                    fallback_pack_key=key,
                    creator_pins=state.get("creator_pins"),
                    allow_key_rotation=allow_key_rotation,
                )

            staged_desc = staged_info["pack_desc"] or {}
            if staged_info["pack_desc"] is not None:
                _verify_source_origin(
                    staged_info["canonical_source"],
                    staged_info["pack_desc"],
                    key_str=key,
                )

            inspected_source_url = str(inspected.get("source_url") or "")
            if not inspected_source_url or inspected_source_url == str(stage_dir):
                inspected_source_url = staged_info["canonical_source"]
            if migrated_from:
                eff_source_url = staged_info["canonical_source"]
                saved_source = staged_info["canonical_source"]
            else:
                eff_source_url = source_url or inspected_source_url
                saved_source = source
            final_pic = normalize_pic_url(
                pic_url or staged_info["discovered_pic"] or inspected.get("pic_url_template")
            )

            origin_url = eff_source_url
            if not _is_http_url(origin_url):
                repo_url = str((staged_info.get("resolved") or {}).get("repo_url") or "")
                if _is_http_url(repo_url):
                    origin_url = repo_url
            source_origin = _format_source_origin(origin_url)
            creator_anchor = str(staged_desc.get("creator_anchor") or "").strip()
            creator_handle = str(staged_desc.get("creator_handle") or "").strip()

            # Identify rename/alias migrations before conflict detection so old self-pack is excluded
            old_cids_to_migrate: set[str] = set()
            creator_pins_map = state.get("creator_pins") or {}
            pub_lower = str(public_key or "").strip().lower()
            has_matching_old_pin = bool(
                creator_anchor
                and any(
                    old_cid != eff_creator_id
                    and isinstance(pin, dict)
                    and str(pin.get("creator_anchor") or "").strip() == creator_anchor
                    and (
                        not str(pin.get("public_key") or "").strip()
                        or str(pin.get("public_key") or "").strip().lower() == pub_lower
                        or tofu_status == "verified_key_rotated"
                    )
                    for old_cid, pin in creator_pins_map.items()
                )
            )
            orig_cid = str(staged_info.get("orig_creator_id") or "")
            cur_pin_entry = creator_pins_map.get(eff_creator_id)
            has_existing_aliases = bool(
                isinstance(cur_pin_entry, dict) and cur_pin_entry.get("aliases")
            )
            if (
                tofu_status == "verified_renamed"
                or has_matching_old_pin
                or (migrated_from and orig_cid and orig_cid != eff_creator_id)
                or has_existing_aliases
            ):
                for old_cid, pin in creator_pins_map.items():
                    if old_cid == eff_creator_id or not isinstance(pin, dict):
                        continue
                    pin_anchor = str(pin.get("creator_anchor") or "").strip()
                    pin_pub = str(pin.get("public_key") or "").strip().lower()
                    if (
                        creator_anchor
                        and pin_anchor == creator_anchor
                        and (
                            not pin_pub
                            or pin_pub == pub_lower
                            or tofu_status == "verified_key_rotated"
                        )
                    ):
                        old_cids_to_migrate.add(old_cid)
                if isinstance(cur_pin_entry, dict):
                    for alias_cid in cur_pin_entry.get("aliases") or []:
                        na = normalize_id(str(alias_cid or ""))
                        if na and na != eff_creator_id:
                            old_cids_to_migrate.add(na)
                if migrated_from and orig_cid and orig_cid != eff_creator_id:
                    old_cids_to_migrate.add(orig_cid)
                if creator_anchor:
                    for old_sub in (state.get("subscriptions") or {}).values():
                        sub_cid = normalize_id(str(old_sub.get("creator_id") or ""))
                        sub_anchor = str(old_sub.get("creator_anchor") or "").strip()
                        sub_pub = str(old_sub.get("public_key") or "").strip().lower()
                        if (
                            sub_cid
                            and sub_cid != eff_creator_id
                            and sub_anchor == creator_anchor
                            and (
                                not sub_pub
                                or sub_pub == pub_lower
                                or tofu_status == "verified_key_rotated"
                            )
                        ):
                            old_cids_to_migrate.add(sub_cid)

            old_sub_keys_to_migrate: list[str] = []
            for old_sub_key, old_sub in (state.get("subscriptions") or {}).items():
                if old_sub_key == key:
                    continue
                old_sub_cid = normalize_id(str(old_sub.get("creator_id") or ""))
                old_sub_pid = normalize_id(str(old_sub.get("pack_id") or ""))
                old_sub_anchor = str(old_sub.get("creator_anchor") or "").strip()
                if old_sub_pid == eff_pack_id and (
                    old_sub_cid in old_cids_to_migrate
                    or (creator_anchor and old_sub_anchor == creator_anchor)
                ):
                    old_sub_keys_to_migrate.append(old_sub_key)

            candidate_pack = {
                **inspected,
                "creator_id": eff_creator_id,
                "pack_id": eff_pack_id,
                "pack_key": key,
                "source_url": eff_source_url,
            }

            active_packs = [
                sub
                for k, sub in state.get("subscriptions", {}).items()
                if k != key and k not in old_sub_keys_to_migrate
            ]
            resolved_vendor = _resolve_vendor_dir(vendor_dir, no_vendor_check=no_vendor_check)
            eff_overrides = _select_manual_overrides(state, key, manual_overrides)

            remap_result = apply_conflict_policy(
                stage_dir,
                candidate_pack,
                active_packs,
                vendor_dir=resolved_vendor,
                policy=eff_policy,
                manual_overrides=eff_overrides,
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
                if not isinstance(stored_vault, dict):
                    for old_k in old_sub_keys_to_migrate:
                        cand_vault = (state.get("vault_credentials") or {}).get(old_k)
                        if isinstance(cand_vault, dict):
                            stored_vault = cand_vault
                            break
                if isinstance(stored_vault, dict):
                    eff_vault_cfg = stored_vault

            art_desc = dict(staged_info["pack_desc"] or updated_pack)
            art_desc.setdefault("creator_id", eff_creator_id)
            art_desc.setdefault("pack_id", eff_pack_id)
            if final_pic and not art_desc.get("pic_url_template"):
                art_desc["pic_url_template"] = final_pic

            existing_dest = safe_profile / PACKS_DIR_REL / pack_dir_name(eff_creator_id, eff_pack_id)
            seed_pack_dir: Path | None = existing_dest if existing_dest.is_dir() else None
            if seed_pack_dir is None:
                for old_k in old_sub_keys_to_migrate:
                    old_rp = str((state["subscriptions"][old_k]).get("repo_path") or "").lstrip("./")
                    if old_rp and (safe_profile / old_rp).is_dir():
                        seed_pack_dir = safe_profile / old_rp
                        break

            art_result = sync_pack_artwork(
                stage_dir,
                art_desc,
                profile=safe_profile,
                existing_pack_dir=seed_pack_dir,
                vault_cfg=eff_vault_cfg,
                http_fn=http_fn,
                pics_subpath=pics_path,
                data_subpath=data_path,
                evict_profile_pics=True,
                source_base_url=staged_info["source_base_url"],
            )

            stamped_rows = 0
            for cdb_file in sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb")):
                stamped_rows += build_cdb.stamp_cdb_attribution(
                    cdb_file, eff_creator_id, eff_pack_id, eff_source_url
                )

            if stamped_rows and not (stage_dir / "pack.json").is_file():
                updated_pack = inspect_pack_dir(stage_dir, data_subpath=data_path)

            _install_staged_pack(
                stage_dir,
                safe_profile,
                eff_creator_id,
                eff_pack_id,
                script_path=script_path,
                lflist_path=lflist_path,
                pics_path=pics_path,
            )

        repo_path = f"repositories/packs/{pack_dir_name(eff_creator_id, eff_pack_id)}"

        # Apply subscription, pin, and followed_creator migrations now that install succeeded
        migrated_aliases: set[str] = set()
        for old_sub_key in old_sub_keys_to_migrate:
            old_sub = state["subscriptions"].pop(old_sub_key, None)
            state["tofu_pins"].pop(old_sub_key, None)
            if old_sub_key in state["vault_credentials"]:
                old_vc = state["vault_credentials"].pop(old_sub_key)
                if key not in state["vault_credentials"]:
                    state["vault_credentials"][key] = old_vc
            if old_sub_key in state["manual_conflict_overrides"]:
                old_ov = state["manual_conflict_overrides"].pop(old_sub_key)
                if key not in state["manual_conflict_overrides"]:
                    state["manual_conflict_overrides"][key] = old_ov
            if isinstance(old_sub, dict):
                old_rp = str(old_sub.get("repo_path") or "")
                if old_rp and old_rp != repo_path:
                    _safe_remove_pack_dir(safe_profile, old_rp)
                old_sub_cid = normalize_id(str(old_sub.get("creator_id") or ""))
                if old_sub_cid and old_sub_cid != eff_creator_id:
                    migrated_aliases.add(old_sub_cid)

        for old_cid in old_cids_to_migrate:
            if old_cid != eff_creator_id:
                migrated_aliases.add(old_cid)
            old_pin = state["creator_pins"].pop(old_cid, None)
            if isinstance(old_pin, dict):
                for a in old_pin.get("aliases") or []:
                    na = normalize_id(str(a or ""))
                    if na and na != eff_creator_id:
                        migrated_aliases.add(na)
            if old_cid in state["followed_creators"]:
                old_follow = state["followed_creators"].pop(old_cid)
                if eff_creator_id not in state["followed_creators"]:
                    state["followed_creators"][eff_creator_id] = dict(old_follow)
                else:
                    cur_f = state["followed_creators"][eff_creator_id]
                    cur_f["auto_subscribe_new"] = bool(
                        cur_f.get("auto_subscribe_new") or old_follow.get("auto_subscribe_new")
                    )
                    cur_f["known_packs"] = sorted(
                        set(cur_f.get("known_packs") or [])
                        | set(old_follow.get("known_packs") or [])
                    )

        if migrated_aliases:
            state["settings"]["auto_subscribe_followed_creators"] = sorted(
                cid
                for cid, info in state["followed_creators"].items()
                if info.get("auto_subscribe_new")
            )

        if public_key is not None:
            state["tofu_pins"][key] = public_key
            existing_pin = state["creator_pins"].get(eff_creator_id)
            merged_aliases: list[str] = []
            seen_aliases: set[str] = set()
            if isinstance(existing_pin, dict):
                for a in existing_pin.get("aliases") or []:
                    na = normalize_id(str(a or ""))
                    if na and na != eff_creator_id and na not in seen_aliases:
                        seen_aliases.add(na)
                        merged_aliases.append(na)
            for a in sorted(migrated_aliases):
                na = normalize_id(a)
                if na and na != eff_creator_id and na not in seen_aliases:
                    seen_aliases.add(na)
                    merged_aliases.append(na)
            prev_anchor = (
                str(existing_pin.get("creator_anchor") or "").strip()
                if isinstance(existing_pin, dict)
                else ""
            )
            prev_handle = (
                str(existing_pin.get("creator_handle") or "").strip()
                if isinstance(existing_pin, dict)
                else ""
            )
            state["creator_pins"][eff_creator_id] = {
                "public_key": public_key,
                "creator_anchor": creator_anchor or prev_anchor,
                "creator_handle": creator_handle or prev_handle,
                "source_origin": source_origin,
                "aliases": merged_aliases,
            }

        subscription = {
            "creator_id": eff_creator_id,
            "pack_id": eff_pack_id,
            "display_name": str(updated_pack.get("display_name") or eff_pack_id),
            "pack_version": str(updated_pack.get("pack_version") or "0.0.0"),
            "source": saved_source,
            "canonical_source": staged_info["canonical_source"],
            "source_url": eff_source_url,
            "source_origin": source_origin,
            "creator_anchor": creator_anchor,
            "creator_handle": creator_handle,
            "mode": "managed",
            "repo_path": repo_path,
            "data_path": data_path,
            "script_path": script_path,
            "lflist_path": lflist_path,
            "pics_path": pics_path,
            "pic_url": final_pic,
            "compat_sha256": str(updated_pack["compat_sha256"]),
            "passcodes": list(updated_pack["passcodes"]),
            "setcodes": list(updated_pack["setcodes"]),
            "race_bits": list(updated_pack["race_bits"]),
            "system_ids": list(updated_pack["system_ids"]),
            "counters": list(updated_pack["counters"]),
            "tofu_status": tofu_status,
            "public_key": public_key,
            "art_revision": art_result.get("art_revision"),
            "art_sha256": art_result.get("art_sha256"),
            "art_substantive": art_result["art_substantive"],
            "art_change_note": art_result["art_change_note"],
            "synced_at": _utc_now_iso(),
        }

        state["subscriptions"][key] = subscription
        state["last_sync_summary"] = {
            "synced_at": subscription["synced_at"],
            "pack_key": key,
            "updated_pic_codes": art_result["updated_pic_codes"],
            "art_failed_cards": art_result["art_failed_cards"],
            "art_substantive": art_result["art_substantive"],
            "art_change_note": art_result["art_change_note"],
            "remaps_applied": remaps_applied,
        }
        sync_user_configs(safe_profile, state)
        save_state(safe_profile, state)

        result_payload: dict[str, Any] = {
            "ok": True,
            "pack_key": key,
            "creator_id": eff_creator_id,
            "pack_id": eff_pack_id,
            "tofu_status": tofu_status,
            "public_key": public_key,
            "remaps_applied": remaps_applied,
            "attributed_rows": stamped_rows,
            "updated_pic_codes": art_result["updated_pic_codes"],
            "art_download_count": art_result["download_count"],
            "art_skipped_files": art_result["skipped_files"],
            "art_failed_cards": art_result["art_failed_cards"],
            "art_substantive": art_result["art_substantive"],
            "art_change_note": art_result["art_change_note"],
            "evicted_profile_pics": art_result["evicted_profile_pics"],
            "subscription": subscription,
            "profile_compat_sha256": compute_profile_compat_sha256(
                list(state["subscriptions"].values())
            ),
        }
        if migrated_from:
            result_payload["migrated_from"] = migrated_from
        return result_payload


def _wrap_single_pack_as_catalog(
    pack_meta: dict[str, Any],
    pack_json_url: str,
    *,
    fallback_creator_id: str = "",
) -> dict[str, Any]:
    cid = normalize_id(str(pack_meta.get("creator_id") or fallback_creator_id or "unknown"))
    pid = normalize_id(str(pack_meta.get("pack_id") or "pack"))
    if validate_id(cid, "creator_id"):
        cid = "unknown"
    if validate_id(pid, "pack_id"):
        pid = "pack"
    compat_sha = str(pack_meta.get("compat_sha256") or "")
    if not _SHA256_RE.match(compat_sha):
        compat_sha = "0" * 64
    art_privacy = str(pack_meta.get("art_privacy") or "public")
    if art_privacy not in ART_PRIVACY_MODES:
        art_privacy = "public"
    catalog = {
        "schema_version": CREATOR_CATALOG_SCHEMA_VERSION,
        "creator_id": cid,
        "display_name": str(pack_meta.get("display_name") or cid),
        "updated_at": str(pack_meta.get("updated_at") or _utc_now_iso()),
        "packs": [
            {
                "pack_id": pid,
                "pack_key": pack_key(cid, pid),
                "pack_version": str(pack_meta.get("pack_version") or "1.0.0"),
                "title": str(pack_meta.get("title") or pack_meta.get("display_name") or pid),
                "description": str(pack_meta.get("description") or ""),
                "card_count": len(pack_meta.get("passcodes") or []),
                "pack_json_url": pack_json_url,
                "compat_sha256": compat_sha,
                "art_privacy": art_privacy,
            }
        ],
    }
    errs = validate_creator_catalog(catalog)
    if errs:
        raise ValueError(f"Invalid wrapped creator catalog: {'; '.join(errs)}")
    return catalog


def _verify_catalog_pin(
    catalog: dict[str, Any],
    sig_pub: str | None,
    creator_pins: dict[str, Any] | None,
    *,
    allow_key_rotation: bool = False,
) -> None:
    if not sig_pub or not isinstance(creator_pins, dict) or not creator_pins:
        return
    cid = normalize_id(str(catalog.get("creator_id") or ""))
    incoming_anchor = str(catalog.get("creator_anchor") or "").strip()

    if cid in creator_pins:
        entry = creator_pins[cid]
        pinned_key = (
            entry.strip().lower()
            if isinstance(entry, str)
            else str(entry.get("public_key") or "").strip().lower()
            if isinstance(entry, dict)
            else ""
        )
        pinned_anchor = (
            str(entry.get("creator_anchor") or "").strip()
            if isinstance(entry, dict)
            else ""
        )
        if pinned_key and not hmac.compare_digest(pinned_key, sig_pub):
            if pinned_anchor and incoming_anchor and pinned_anchor == incoming_anchor:
                if not allow_key_rotation:
                    raise SecurityError(
                        f"Creator {cid!r} catalog key rotated without allow_key_rotation=True",
                        reason="creator_key_rotation_required",
                        pack_key_str=cid,
                    )
            else:
                raise SecurityError(
                    f"Creator {cid!r} catalog signing key mismatch",
                    reason="creator_key_mismatch",
                    pack_key_str=cid,
                )
    elif incoming_anchor:
        for other_id, other_raw in creator_pins.items():
            if other_id == cid or not isinstance(other_raw, dict):
                continue
            other_anchor = str(other_raw.get("creator_anchor") or "").strip()
            other_key = str(other_raw.get("public_key") or "").strip().lower()
            if other_anchor and other_anchor == incoming_anchor:
                if other_key and not hmac.compare_digest(other_key, sig_pub):
                    if not allow_key_rotation:
                        raise SecurityError(
                            f"Creator {cid!r} catalog key rotated without allow_key_rotation=True",
                            reason="creator_key_rotation_required",
                            pack_key_str=cid,
                        )
                break


def _candidate_catalog_urls(target_url: str) -> list[str]:
    cleaned = target_url.strip().rstrip("/")
    if cleaned.endswith("/creator-index.json") or cleaned.endswith(".json"):
        return [cleaned]
    cands: list[str] = []
    if _looks_like_hosted_git_repo_url(cleaned):
        parsed = urllib.parse.urlsplit(cleaned)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.netloc.lower() == "github.com" and len(parts) == 2:
            owner, repo = parts
            cands.append(
                f"https://github.com/{owner}/{repo}/releases/latest/download/creator-index.json"
            )
    cands.append(f"{cleaned}/creator-index.json")
    return cands


def _fetch_catalog_at_target(
    target_url: str,
    *,
    http_fn: HttpFn | None = None,
) -> tuple[str, dict[str, Any]]:
    for cand_url in _candidate_catalog_urls(target_url):
        loaded = _try_fetch_pack_json(cand_url, http_fn=http_fn)
        if isinstance(loaded, dict) and "packs" in loaded:
            return cand_url, loaded
    raise FileNotFoundError(
        f"Migrated creator-index.json not found at {target_url!r}"
    )


def _follow_catalog_moved_to(
    catalog: dict[str, Any],
    catalog_url: str,
    orig_pub: str,
    *,
    http_fn: HttpFn | None = None,
) -> tuple[dict[str, Any], str, str | None]:
    """Follow up to 2 signed HTTP(S) moved_to catalog hops with cycle and key checks."""
    orig_url = catalog_url
    current_cat = catalog
    current_url = catalog_url
    visited: set[str] = {catalog_url.rstrip("/")}

    for _hop in range(2):
        moved_raw = str(current_cat.get("moved_to") or "").strip()
        if not moved_raw or not _is_http_url(moved_raw):
            break

        cur_cid = str(current_cat.get("creator_id") or "")
        if moved_raw.rstrip("/") in visited or any(
            cand.rstrip("/") in visited for cand in _candidate_catalog_urls(moved_raw)
        ):
            raise SecurityError(
                f"Catalog migration cycle detected at {moved_raw}",
                reason="migration_cycle",
                pack_key_str=cur_cid,
            )

        next_url, next_cat = _fetch_catalog_at_target(moved_raw, http_fn=http_fn)
        next_cid = str(next_cat.get("creator_id") or "")
        if next_url.rstrip("/") in visited:
            raise SecurityError(
                f"Catalog migration cycle detected at {next_url}",
                reason="migration_cycle",
                pack_key_str=next_cid,
            )
        visited.add(moved_raw.rstrip("/"))
        visited.add(next_url.rstrip("/"))

        errs = validate_creator_catalog(next_cat)
        if errs:
            raise ValueError(
                f"Invalid migrated creator-index.json from {next_url}: {'; '.join(errs)}"
            )

        ok_sig, sig_status, sig_pub = verify_creator_catalog_signature(next_cat)
        if not ok_sig or sig_status == "unsigned" or sig_pub is None:
            raise SecurityError(
                f"Migrated creator-index.json at {next_url} failed signature verification: {sig_status}",
                reason="migration_key_mismatch" if sig_status == "unsigned" else sig_status,
                pack_key_str=next_cid,
            )
        if not hmac.compare_digest(sig_pub, orig_pub):
            raise SecurityError(
                f"Migrated creator-index.json signing key mismatch at {next_url}",
                reason="migration_key_mismatch",
                pack_key_str=next_cid,
            )
        current_cat = next_cat
        current_url = next_url

    remaining = str(current_cat.get("moved_to") or "").strip()
    if remaining and _is_http_url(remaining):
        raise SecurityError(
            f"Catalog migration exceeded maximum of 2 hops from {orig_url}",
            reason="migration_too_many_hops",
            pack_key_str=str(current_cat.get("creator_id") or ""),
        )

    migrated_from = orig_url if current_url != orig_url else None
    return current_cat, current_url, migrated_from


def _validate_and_verify_catalog(
    cat_data: dict[str, Any],
    source_label: str,
    *,
    creator_pins: dict[str, Any] | None = None,
    allow_key_rotation: bool = False,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    errs = validate_creator_catalog(cat_data)
    if errs:
        raise ValueError(f"Invalid creator-index.json from {source_label}: {'; '.join(errs)}")

    ok_sig, sig_status, sig_pub = verify_creator_catalog_signature(cat_data)
    if not ok_sig:
        raise SecurityError(
            f"Catalog signature verification failed for {source_label}: {sig_status}",
            reason=sig_status,
            pack_key_str=str(cat_data.get("creator_id") or ""),
        )

    _verify_catalog_pin(
        cat_data,
        sig_pub,
        creator_pins,
        allow_key_rotation=allow_key_rotation,
    )

    final_cat = cat_data
    final_url = source_label
    migrated_from: str | None = None
    if (
        sig_status == "verified"
        and sig_pub is not None
        and isinstance(cat_data.get("moved_to"), str)
        and _is_http_url(cat_data["moved_to"].strip())
    ):
        final_cat, final_url, migrated_from = _follow_catalog_moved_to(
            cat_data, source_label, sig_pub, http_fn=http_fn
        )

    out = dict(final_cat)
    out["catalog_url"] = final_url
    out.setdefault("fallback_single_pack", False)
    if migrated_from:
        out["migrated_from"] = migrated_from
    return out


def fetch_creator_catalog(
    handle_or_url: str,
    http_fn: HttpFn | None = None,
    *,
    default_repo: str = DEFAULT_GITHUB_PACK_REPO,
    creator_pins: dict[str, Any] | None = None,
    profile: Path | str | None = None,
    allow_key_rotation: bool = False,
) -> dict[str, Any]:
    """Fetch creator-index.json for a handle/repo/URL/path, falling back to single pack.json."""
    raw = str(handle_or_url or "").strip()
    if not raw:
        raise ValueError("Creator handle or URL cannot be empty")

    if creator_pins is None and profile is not None:
        creator_pins = load_state(ensure_safe_profile(profile)).get("creator_pins")

    # 1. Local directory or JSON file
    local_path = Path(raw).expanduser()
    if local_path.is_file():
        loaded = json.loads(local_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in {local_path}")
        if "packs" in loaded:
            return _validate_and_verify_catalog(
                loaded,
                str(local_path.resolve()),
                creator_pins=creator_pins,
                allow_key_rotation=allow_key_rotation,
                http_fn=http_fn,
            )
        wrapped = _wrap_single_pack_as_catalog(loaded, str(local_path.resolve()))
        wrapped["catalog_url"] = str(local_path.resolve())
        wrapped["fallback_single_pack"] = True
        return wrapped

    if local_path.is_dir():
        idx_file = local_path / "creator-index.json"
        if idx_file.is_file():
            loaded = json.loads(idx_file.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError(f"Expected JSON object in {idx_file}")
            return _validate_and_verify_catalog(
                loaded,
                str(idx_file.resolve()),
                creator_pins=creator_pins,
                allow_key_rotation=allow_key_rotation,
                http_fn=http_fn,
            )
        pack_file = local_path / "pack.json"
        if pack_file.is_file():
            loaded_pack = json.loads(pack_file.read_text(encoding="utf-8"))
            if not isinstance(loaded_pack, dict):
                raise ValueError(f"Expected JSON object in {pack_file}")
            wrapped = _wrap_single_pack_as_catalog(loaded_pack, str(pack_file.resolve()))
            wrapped["catalog_url"] = str(pack_file.resolve())
            wrapped["fallback_single_pack"] = True
            return wrapped
        raise FileNotFoundError(
            f"Neither creator-index.json nor pack.json found in {local_path}"
        )

    # 2. Candidate HTTP URLs
    catalog_url: str | None = None
    pack_json_url: str | None = None
    fallback_creator_id = ""

    if _is_http_url(raw):
        base = raw.rstrip("/")
        if base.endswith("/creator-index.json"):
            catalog_url = base
        elif base.endswith("/pack.json") or _PACK_JSON_ASSET_RE.search(base):
            pack_json_url = base
        elif _looks_like_hosted_git_repo_url(base):
            parsed = urllib.parse.urlsplit(base)
            parts = [p for p in parsed.path.split("/") if p]
            if parsed.netloc.lower() == "github.com" and len(parts) == 2:
                owner, repo = parts
                fallback_creator_id = owner
                dl_base = f"https://github.com/{owner}/{repo}/releases/latest/download"
                catalog_url = f"{dl_base}/creator-index.json"
                pack_json_url = f"{dl_base}/pack.json"
            else:
                catalog_url = f"{base}/creator-index.json"
                pack_json_url = f"{base}/pack.json"
        else:
            catalog_url = f"{base}/creator-index.json"
            pack_json_url = f"{base}/pack.json"
    elif _GITHUB_SHORTHAND_RE.fullmatch(raw):
        owner, repo = raw.split("/", 1)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        fallback_creator_id = owner
        dl_base = f"https://github.com/{owner}/{repo_clean}/releases/latest/download"
        catalog_url = f"{dl_base}/creator-index.json"
        pack_json_url = f"{dl_base}/pack.json"
    elif _GITHUB_HANDLE_RE.fullmatch(raw):
        owner = raw
        fallback_creator_id = owner
        dl_base = f"https://github.com/{owner}/{default_repo}/releases/latest/download"
        catalog_url = f"{dl_base}/creator-index.json"
        pack_json_url = f"{dl_base}/pack.json"
    else:
        raise ValueError(f"Unsupported creator catalog source: {handle_or_url!r}")

    if catalog_url is not None:
        cat_data = _try_fetch_pack_json(catalog_url, http_fn=http_fn)
        if isinstance(cat_data, dict) and "packs" in cat_data:
            return _validate_and_verify_catalog(
                cat_data,
                catalog_url,
                creator_pins=creator_pins,
                allow_key_rotation=allow_key_rotation,
                http_fn=http_fn,
            )

    if pack_json_url is not None:
        pack_meta = _try_fetch_pack_json(pack_json_url, http_fn=http_fn)
        if isinstance(pack_meta, dict):
            wrapped = _wrap_single_pack_as_catalog(
                pack_meta,
                pack_json_url,
                fallback_creator_id=fallback_creator_id,
            )
            wrapped["catalog_url"] = catalog_url or pack_json_url
            wrapped["fallback_single_pack"] = True
            return wrapped

    raise FileNotFoundError(
        f"No creator-index.json or pack.json found for {handle_or_url!r}"
    )


def subscribe_creator_packs(
    profile: Path | str,
    handle_or_url: str,
    pack_ids: list[str] | None = None,
    follow_new_packs: bool = False,
    http_fn: HttpFn | None = None,
    *,
    policy: str | None = None,
    allow_unsigned: bool = True,
    allow_key_rotation: bool = False,
    vendor_dir: Path | str | None = None,
    no_vendor_check: bool = False,
) -> dict[str, Any]:
    """Subscribe to all or a selected subset of packs from a creator's catalog independently."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        catalog = fetch_creator_catalog(
            handle_or_url,
            http_fn=http_fn,
            profile=safe_profile,
            allow_key_rotation=allow_key_rotation,
        )
        creator_id = normalize_id(str(catalog["creator_id"]))
        catalog_packs = [p for p in (catalog.get("packs") or []) if isinstance(p, dict)]

        if pack_ids is None:
            selected = catalog_packs
        else:
            wanted = [
                normalize_id(str(p).split("/", 1)[1] if "/" in str(p) else str(p))
                for p in pack_ids
                if str(p).strip()
            ]
            if not wanted:
                raise ValueError("pack_ids list cannot be empty when explicitly provided")
            by_pid = {normalize_id(str(p.get("pack_id") or "")): p for p in catalog_packs}
            missing = [pid for pid in wanted if pid not in by_pid]
            if missing:
                raise KeyError(
                    f"Pack(s) not found in creator {creator_id} catalog: {', '.join(missing)}"
                )
            selected = [by_pid[pid] for pid in wanted]

        subscribed: list[str] = []
        results: dict[str, dict[str, Any]] = {}
        eff_creator_id = creator_id
        for item in selected:
            pid = normalize_id(str(item["pack_id"]))
            pack_url = str(item["pack_json_url"])
            res = sync_pack_from_source(
                safe_profile,
                pack_url,
                creator_id=creator_id,
                pack_id=pid,
                source_url=pack_url,
                policy=policy,
                allow_unsigned=allow_unsigned,
                allow_key_rotation=allow_key_rotation,
                vendor_dir=vendor_dir,
                no_vendor_check=no_vendor_check,
                http_fn=http_fn,
            )
            eff_creator_id = str(res.get("creator_id") or eff_creator_id)
            subscribed.append(res["pack_key"])
            results[res["pack_key"]] = res

        state = load_state(safe_profile)
        known_packs = sorted(
            {normalize_id(str(p.get("pack_id") or "")) for p in catalog_packs if p.get("pack_id")}
        )
        existing_follow = state["followed_creators"].get(eff_creator_id) or {}
        now_iso = _utc_now_iso()
        catalog_source = str(catalog.get("catalog_url") or handle_or_url)
        follow_entry = {
            "catalog_url": catalog_source,
            "source": str(handle_or_url).strip(),
            "display_name": str(catalog.get("display_name") or eff_creator_id),
            "auto_subscribe_new": bool(follow_new_packs),
            "known_packs": known_packs,
            "followed_at": str(existing_follow.get("followed_at") or now_iso),
            "last_checked_at": now_iso,
        }
        state["followed_creators"][eff_creator_id] = follow_entry
        state["settings"]["auto_subscribe_followed_creators"] = sorted(
            cid
            for cid, info in state["followed_creators"].items()
            if info.get("auto_subscribe_new")
        )
        save_state(safe_profile, state)

        return {
            "ok": True,
            "creator_id": eff_creator_id,
            "catalog_url": catalog_source,
            "follow_new_packs": bool(follow_new_packs),
            "subscribed": subscribed,
            "count": len(subscribed),
            "known_packs": known_packs,
            "followed_creator": follow_entry,
            "results": results,
            "profile_compat_sha256": compute_profile_compat_sha256(
                list(state["subscriptions"].values())
            ),
        }


def sync_all(
    profile: Path | str,
    *,
    vendor_dir: Path | str | None = None,
    no_vendor_check: bool = False,
    allow_unsigned: bool = True,
    allow_key_rotation: bool = False,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Re-sync all subscribed packs and pull new packs for auto-followed creators."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        keys = sorted(state.get("subscriptions", {}).keys())

        synced: list[str] = []
        auto_subscribed: list[str] = []
        results: dict[str, dict[str, Any]] = {}
        all_updated_pics: set[int] = set()
        all_art_failures: list[dict[str, Any]] = []
        substantive_changes: list[dict[str, Any]] = []

        for key in keys:
            cur_subs = load_state(safe_profile).get("subscriptions") or {}
            if key not in cur_subs:
                continue
            current = cur_subs[key]
            res = sync_pack_from_source(
                safe_profile,
                current["source"],
                creator_id=current["creator_id"],
                pack_id=current["pack_id"],
                source_url=current.get("source_url") or None,
                pic_url=current.get("pic_url") or None,
                allow_unsigned=allow_unsigned,
                allow_key_rotation=allow_key_rotation,
                native_git=current.get("mode") == "native_git",
                data_path=current.get("data_path", ""),
                script_path=current.get("script_path", "script"),
                lflist_path=current.get("lflist_path", "lflists"),
                pics_path=current.get("pics_path", "pics"),
                vendor_dir=vendor_dir,
                no_vendor_check=no_vendor_check,
                http_fn=http_fn,
            )
            res_key = str(res.get("pack_key") or key)
            synced.append(res_key)
            results[res_key] = res
            all_updated_pics.update(res.get("updated_pic_codes") or [])
            all_art_failures.extend(res.get("art_failed_cards") or [])
            if res.get("art_substantive"):
                substantive_changes.append(
                    {
                        "pack_key": res_key,
                        "art_change_note": res.get("art_change_note", ""),
                    }
                )

        # Auto-subscribe newly published packs ONLY for followed creators with auto_subscribe_new == True
        follow_snapshot = dict(
            sorted((load_state(safe_profile).get("followed_creators") or {}).items())
        )
        auto_list = set(
            load_state(safe_profile).get("settings", {}).get("auto_subscribe_followed_creators")
            or []
        )
        for creator_id, follow_info in follow_snapshot.items():
            if not (follow_info.get("auto_subscribe_new") or creator_id in auto_list):
                continue
            cat_source = str(
                follow_info.get("catalog_url") or follow_info.get("source") or creator_id
            )
            catalog = fetch_creator_catalog(
                cat_source,
                http_fn=http_fn,
                profile=safe_profile,
                allow_key_rotation=allow_key_rotation,
            )
            eff_cat_creator = normalize_id(str(catalog.get("creator_id") or creator_id)) or creator_id
            known_set = {
                normalize_id(str(p)) for p in (follow_info.get("known_packs") or []) if p
            }
            cur_state = load_state(safe_profile)
            cur_subs = cur_state.get("subscriptions") or {}

            for item in catalog.get("packs") or []:
                if not isinstance(item, dict):
                    continue
                pid = normalize_id(str(item.get("pack_id") or ""))
                if not pid:
                    continue
                pkey = pack_key(eff_cat_creator, pid)
                if pid not in known_set and pkey not in cur_subs:
                    pack_url = str(item["pack_json_url"])
                    res = sync_pack_from_source(
                        safe_profile,
                        pack_url,
                        creator_id=eff_cat_creator,
                        pack_id=pid,
                        source_url=pack_url,
                        allow_unsigned=allow_unsigned,
                        allow_key_rotation=allow_key_rotation,
                        vendor_dir=vendor_dir,
                        no_vendor_check=no_vendor_check,
                        http_fn=http_fn,
                    )
                    res_key = str(res.get("pack_key") or pkey)
                    synced.append(res_key)
                    auto_subscribed.append(res_key)
                    results[res_key] = res
                    all_updated_pics.update(res.get("updated_pic_codes") or [])
                    all_art_failures.extend(res.get("art_failed_cards") or [])
                    if res.get("art_substantive"):
                        substantive_changes.append(
                            {
                                "pack_key": res_key,
                                "art_change_note": res.get("art_change_note", ""),
                            }
                        )
                known_set.add(pid)

            post_follow_state = load_state(safe_profile)
            if eff_cat_creator != creator_id and creator_id in post_follow_state["followed_creators"]:
                migrated_follow = post_follow_state["followed_creators"].pop(creator_id)
                post_follow_state["followed_creators"].setdefault(
                    eff_cat_creator, migrated_follow
                )
            if eff_cat_creator in post_follow_state["followed_creators"]:
                post_follow_state["followed_creators"][eff_cat_creator]["known_packs"] = sorted(
                    known_set
                )
                post_follow_state["followed_creators"][eff_cat_creator][
                    "last_checked_at"
                ] = _utc_now_iso()
                if catalog.get("catalog_url"):
                    post_follow_state["followed_creators"][eff_cat_creator]["catalog_url"] = str(
                        catalog["catalog_url"]
                    )
                post_follow_state["settings"]["auto_subscribe_followed_creators"] = sorted(
                    cid
                    for cid, info in post_follow_state["followed_creators"].items()
                    if info.get("auto_subscribe_new")
                )
                save_state(safe_profile, post_follow_state)

        final_state = load_state(safe_profile)
        summary = {
            "synced_at": _utc_now_iso(),
            "synced": synced,
            "auto_subscribed": auto_subscribed,
            "count": len(synced),
            "updated_pic_codes": sorted(all_updated_pics),
            "art_failed_cards": all_art_failures,
            "substantive_art_changes": substantive_changes,
        }
        final_state["last_sync_summary"] = summary
        sync_user_configs(safe_profile, final_state)
        save_state(safe_profile, final_state)

        return {
            "ok": True,
            **summary,
            "results": results,
            "profile_compat_sha256": compute_profile_compat_sha256(
                list(final_state["subscriptions"].values())
            ),
        }


def _resolve_subscription_key(state: dict[str, Any], pack_key_str: str) -> str:
    subs = state.get("subscriptions", {})
    if pack_key_str in subs:
        return pack_key_str
    if "/" not in pack_key_str and "__" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("__", 1)
        candidate = pack_key(normalize_id(c_raw), normalize_id(p_raw))
        if candidate in subs:
            return candidate
    if "/" in pack_key_str:
        c_raw, p_raw = pack_key_str.split("/", 1)
        candidate = pack_key(normalize_id(c_raw), normalize_id(p_raw))
        if candidate in subs:
            return candidate
    raise KeyError(f"Subscription not found: {pack_key_str}")


def _safe_remove_pack_dir(profile: Path, repo_path: str) -> bool:
    packs_root = (profile / PACKS_DIR_REL).resolve()
    target = (profile / repo_path.lstrip("./")).resolve()
    if not target.is_relative_to(packs_root) or target == packs_root:
        return False
    if target.is_dir():
        shutil.rmtree(target)
        return True
    return False


def _prune_empty_pack_parents(profile: Path) -> None:
    for rel in (PACKS_DIR_REL, Path("repositories")):
        p = profile / rel
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()


def unsubscribe_pack(
    profile: Path | str, pack_key_str: str, *, remove_files: bool = True
) -> dict[str, Any]:
    """Unsubscribe from a pack and synchronize config/user_configs.json."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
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
            "profile_compat_sha256": compute_profile_compat_sha256(
                list(state["subscriptions"].values())
            ),
        }


def get_status(profile: Path | str) -> dict[str, Any]:
    """Return profile subscription status, friends, TOFU pins, trusted creators, and compat digest."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        subscriptions = dict(sorted(state.get("subscriptions", {}).items()))
        friends = dict(sorted(state.get("friends", {}).items()))
        trusted_creators = dict(sorted(state.get("trusted_creators", {}).items()))
        compat_sha = compute_profile_compat_sha256(list(subscriptions.values()))

        sub_details: dict[str, Any] = {}
        for key, sub in subscriptions.items():
            repo_dir = safe_profile / str(sub.get("repo_path", "")).lstrip("./")
            sub_details[key] = {
                **sub,
                "installed_on_disk": repo_dir.is_dir(),
            }

        backup_rel = state.get("user_configs_backup") or USER_CONFIGS_BACKUP_REL.as_posix()
        settings = dict(state.get("settings") or _default_settings())
        followed_creators = dict(sorted((state.get("followed_creators") or {}).items()))
        return {
            "ok": True,
            "profile": str(safe_profile),
            "schema_version": state.get("schema_version", STUDIO_STATE_SCHEMA_VERSION),
            "profile_compat_sha256": compat_sha,
            "conflict_policy": state.get("conflict_policy", "auto_remap"),
            "allow_vanilla_lan_override": bool(settings.get("allow_vanilla_lan_override", False)),
            "settings": settings,
            "followed_creators": followed_creators,
            "followed_creator_count": len(followed_creators),
            "subscription_count": len(sub_details),
            "friend_count": len(friends),
            "trusted_creator_count": len(trusted_creators),
            "subscriptions": sub_details,
            "friends": friends,
            "tofu_pins": dict(sorted(state.get("tofu_pins", {}).items())),
            "creator_pins": dict(sorted((state.get("creator_pins") or {}).items())),
            "local_draft_creator_id": str(state.get("local_draft_creator_id") or ""),
            "trusted_creators": trusted_creators,
            "vault_credentials_keys": sorted((state.get("vault_credentials") or {}).keys()),
            "last_sync_summary": state.get("last_sync_summary"),
            "user_configs_exists": (safe_profile / USER_CONFIGS_REL).is_file(),
            "user_configs_backup_exists": (safe_profile / backup_rel).is_file(),
        }


def get_settings(profile: Path | str) -> dict[str, Any]:
    """Return normalized Studio settings for profile."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        return {
            "ok": True,
            "profile": str(safe_profile),
            "settings": dict(state["settings"]),
            "followed_creators": dict(sorted((state.get("followed_creators") or {}).items())),
            "local_draft_creator_id": str(state.get("local_draft_creator_id") or ""),
        }


def update_settings(profile: Path | str, patch: dict[str, Any]) -> dict[str, Any]:
    """Validate and apply a settings patch to config/edopro_studio.json."""
    if not isinstance(patch, dict):
        raise ValueError("Settings patch must be a JSON object")
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        settings = dict(state["settings"])

        if "allow_vanilla_lan_override" in patch:
            val = patch["allow_vanilla_lan_override"]
            if not isinstance(val, bool):
                raise ValueError("allow_vanilla_lan_override must be a boolean")
            settings["allow_vanilla_lan_override"] = val

        if "debug_mode" in patch:
            val = patch["debug_mode"]
            if not isinstance(val, bool):
                raise ValueError("debug_mode must be a boolean")
            settings["debug_mode"] = val

        if "conflict_policy" in patch:
            pol = str(patch["conflict_policy"] or "").strip()
            if pol not in CONFLICT_POLICIES:
                raise ValueError(f"conflict_policy must be one of {CONFLICT_POLICIES}, got {pol!r}")
            settings["conflict_policy"] = pol
            state["conflict_policy"] = pol

        for key in ("github_oauth_client_id", "github_app_client_id"):
            if key in patch:
                raw_id = patch[key]
                if raw_id is None:
                    settings[key] = ""
                elif isinstance(raw_id, str):
                    settings[key] = raw_id.strip()
                else:
                    raise ValueError(f"{key} must be a string")

        if "p2p_tunnel_mode" in patch:
            mode = str(patch["p2p_tunnel_mode"] or "").strip().lower()
            if mode not in P2P_TUNNEL_MODES:
                raise ValueError(f"p2p_tunnel_mode must be one of {P2P_TUNNEL_MODES}, got {mode!r}")
            settings["p2p_tunnel_mode"] = mode

        if "p2p_relay_urls" in patch:
            settings["p2p_relay_urls"] = normalize_p2p_relay_urls(patch["p2p_relay_urls"], strict=True)

        if "local_draft_creator_id" in patch:
            raw_draft = patch["local_draft_creator_id"]
            if raw_draft is None:
                state["local_draft_creator_id"] = ""
            elif not isinstance(raw_draft, str):
                raise ValueError("local_draft_creator_id must be a string")
            elif not raw_draft.strip():
                state["local_draft_creator_id"] = ""
            else:
                norm_draft = normalize_id(raw_draft)
                draft_errs = validate_id(norm_draft, "local_draft_creator_id")
                if draft_errs:
                    raise ValueError("; ".join(draft_errs))
                state["local_draft_creator_id"] = norm_draft

        if "auto_subscribe_followed_creators" in patch:
            raw_list = patch["auto_subscribe_followed_creators"]
            if not isinstance(raw_list, list):
                raise ValueError("auto_subscribe_followed_creators must be a list of creator IDs")
            norm_list = sorted(
                {normalize_id(str(c)) for c in raw_list if normalize_id(str(c))}
            )
            for cid in norm_list:
                errs = validate_id(cid, "creator_id")
                if errs:
                    raise ValueError("; ".join(errs))
            settings["auto_subscribe_followed_creators"] = norm_list
            auto_set = set(norm_list)
            for cid, entry in state["followed_creators"].items():
                entry["auto_subscribe_new"] = cid in auto_set
            for cid in norm_list:
                if cid not in state["followed_creators"]:
                    state["followed_creators"][cid] = {
                        "catalog_url": "",
                        "source": cid,
                        "display_name": cid,
                        "auto_subscribe_new": True,
                        "known_packs": [],
                        "followed_at": _utc_now_iso(),
                        "last_checked_at": "",
                    }

        state["settings"] = settings
        save_state(safe_profile, state)
        return {
            "ok": True,
            "profile": str(safe_profile),
            "settings": dict(state["settings"]),
            "followed_creators": dict(sorted(state["followed_creators"].items())),
            "local_draft_creator_id": str(state.get("local_draft_creator_id") or ""),
        }


def set_conflict_policy(
    profile: Path | str,
    policy: str,
    manual_overrides: dict[str, Any] | None = None,
    *,
    pack_key_str: str | None = None,
) -> dict[str, Any]:
    """Set the profile's default conflict resolution policy and optional manual overrides."""
    if policy not in CONFLICT_POLICIES:
        raise ValueError(f"policy must be one of {CONFLICT_POLICIES}, got {policy!r}")
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        state["conflict_policy"] = policy
        state["settings"]["conflict_policy"] = policy
        if manual_overrides is not None:
            if pack_key_str:
                state["manual_conflict_overrides"][pack_key_str] = dict(manual_overrides)
            else:
                state["manual_conflict_overrides"] = dict(manual_overrides)
        save_state(safe_profile, state)
        return {
            "ok": True,
            "conflict_policy": state["conflict_policy"],
            "manual_conflict_overrides": state["manual_conflict_overrides"],
        }


def _validate_friend_id(friend_id: str) -> str:
    norm = normalize_id(friend_id)
    errors = validate_id(norm, "friend_id")
    if errors:
        raise ValueError("; ".join(errors))
    return norm


def add_friend(
    profile: Path | str,
    friend_id: str,
    source: str,
    pic_url: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Register or update a friend ID mapping in config/edopro_studio.json."""
    safe_profile = ensure_safe_profile(profile)
    fid = _validate_friend_id(friend_id)
    cleaned_source = source.strip()
    if not cleaned_source:
        raise ValueError("Friend source cannot be empty")
    normalized_pic = normalize_pic_url(pic_url)

    with _STATE_LOCK:
        state = load_state(safe_profile)
        state["friends"][fid] = {
            "source": cleaned_source,
            "pic_url": normalized_pic,
            "note": note,
        }
        save_state(safe_profile, state)
        return {"ok": True, "friend_id": fid, "friend": state["friends"][fid]}


def remove_friend(profile: Path | str, friend_id: str) -> dict[str, Any]:
    """Remove a friend ID from config/edopro_studio.json."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        friends = state["friends"]
        target_key = friend_id if friend_id in friends else normalize_id(friend_id)
        if target_key not in friends:
            raise KeyError(f"Friend ID not found: {friend_id}")
        removed = friends.pop(target_key)
        save_state(safe_profile, state)
        return {"ok": True, "removed_friend_id": target_key, "friend": removed}


def list_friends(profile: Path | str) -> dict[str, Any]:
    """List registered friend IDs for profile."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        friends = dict(sorted(state.get("friends", {}).items()))
        return {
            "ok": True,
            "profile": str(safe_profile),
            "count": len(friends),
            "friends": friends,
        }


def import_friends(
    profile: Path | str, path_or_url: str, *, http_fn: HttpFn | None = None
) -> dict[str, Any]:
    """Import friend definitions from a JSON file or HTTP/HTTPS URL."""
    safe_profile = ensure_safe_profile(profile)
    if _is_http_url(path_or_url):
        payload: Any = json.loads(
            _http_get_bytes(path_or_url, http_fn=http_fn).decode("utf-8")
        )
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

    with _STATE_LOCK:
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
        return {"ok": True, "imported": sorted(imported), "count": len(imported)}


def import_vault_invite(
    profile: Path | str,
    invite_code: str,
    *,
    pack_key_override: str | None = None,
) -> dict[str, Any]:
    """Decode and store an EDOPRO-VAULT-... invite credential for private artwork sync."""
    safe_profile = ensure_safe_profile(profile)
    decoded = decode_vault_invite(invite_code)
    target_key = (pack_key_override or decoded.get("pack_key") or "").strip()
    if not target_key:
        raise ValueError("Vault invite does not specify a pack_key; pass pack_key_override")

    with _STATE_LOCK:
        state = load_state(safe_profile)
        state["vault_credentials"][target_key] = {
            "invite_code": invite_code.strip(),
            "owner": decoded["owner"],
            "vault_repo": decoded["vault_repo"],
            "read_token": decoded["read_token"],
            "imported_at": _utc_now_iso(),
        }
        save_state(safe_profile, state)
        return {
            "ok": True,
            "pack_key": target_key,
            "owner": decoded["owner"],
            "vault_repo": decoded["vault_repo"],
            "has_token": bool(decoded["read_token"]),
        }


def add_trusted_creator(
    profile: Path | str,
    creator_id: str,
    *,
    display_name: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Add or update a creator in the profile's trusted creators list."""
    safe_profile = ensure_safe_profile(profile)
    norm_cid = normalize_id(creator_id)
    errors = validate_id(norm_cid, "creator_id")
    if errors:
        raise ValueError("; ".join(errors))

    with _STATE_LOCK:
        state = load_state(safe_profile)
        entry = {
            "display_name": display_name.strip() if display_name else norm_cid,
            "trusted_at": _utc_now_iso(),
            "note": note,
        }
        state["trusted_creators"][norm_cid] = entry
        save_state(safe_profile, state)
        return {"ok": True, "creator_id": norm_cid, "trusted_creator": entry}


def remove_trusted_creator(profile: Path | str, creator_id: str) -> dict[str, Any]:
    """Remove a creator from the profile's trusted creators list."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        trusted = state["trusted_creators"]
        target = creator_id if creator_id in trusted else normalize_id(creator_id)
        if target not in trusted:
            raise KeyError(f"Trusted creator not found: {creator_id}")
        removed = trusted.pop(target)
        save_state(safe_profile, state)
        return {"ok": True, "removed_creator_id": target, "trusted_creator": removed}


def list_trusted_creators(profile: Path | str) -> dict[str, Any]:
    """List trusted creators stored in config/edopro_studio.json."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state = load_state(safe_profile)
        trusted = dict(sorted((state.get("trusted_creators") or {}).items()))
        return {
            "ok": True,
            "profile": str(safe_profile),
            "count": len(trusted),
            "trusted_creators": trusted,
        }


def rollback_all(profile: Path | str) -> dict[str, Any]:
    """Remove all managed packs, restore pre-Studio user_configs.json, and remove Studio state."""
    safe_profile = ensure_safe_profile(profile)
    with _STATE_LOCK:
        state_path = safe_profile / STUDIO_STATE_REL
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
                managed_paths = {
                    str(p).lstrip("./")
                    for p in (set(state.get("managed_repo_paths", [])) | candidate_paths)
                }
                managed_pics = set(state.get("managed_pic_urls", []))
                if isinstance(cfg.get("repos"), list):
                    cfg["repos"] = [
                        r
                        for r in cfg["repos"]
                        if not (
                            isinstance(r, dict)
                            and str(r.get("repo_path", "")).lstrip("./") in managed_paths
                        )
                    ]
                    if not cfg["repos"]:
                        cfg.pop("repos", None)
                if isinstance(cfg.get("urls"), list):
                    cfg["urls"] = [
                        u
                        for u in cfg["urls"]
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


def _parse_workspace_ref(workspace_key: str) -> tuple[str, str, str]:
    raw = str(workspace_key or "").strip()
    if "/" in raw:
        c_raw, p_raw = raw.split("/", 1)
    elif "__" in raw:
        c_raw, p_raw = raw.split("__", 1)
    else:
        raise ValueError(
            f"Workspace key must be '<creator_id>/<pack_id>' or '<creator_id>__<pack_id>', got {workspace_key!r}"
        )
    cid = normalize_id(c_raw)
    pid = normalize_id(p_raw)
    errs = validate_id(cid, "creator_id") + validate_id(pid, "pack_id")
    if errs:
        raise ValueError("; ".join(errs))
    return cid, pid, pack_key(cid, pid)


def _resolve_workspace_dir(safe_profile: Path, workspace_key: str) -> tuple[Path, str, dict[str, Any]]:
    cid, pid, canonical_key = _parse_workspace_ref(workspace_key)
    ws_root = (safe_profile / LOCAL_WORKSPACE_REL / "packs").resolve()
    ws_dir = (ws_root / pack_dir_name(cid, pid)).resolve()
    if not ws_dir.is_relative_to(ws_root):
        raise ValueError(f"Unsafe workspace key: {workspace_key!r}")
    manifest_path = ws_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Workspace pack not found: {canonical_key}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Invalid manifest.json in {ws_dir}")
    return ws_dir, canonical_key, manifest


def _parse_semver(version: str) -> tuple[int, ...]:
    nums = [int(m) for m in re.findall(r"\d+", str(version or ""))]
    return tuple(nums) if nums else (0,)


def _compute_dep_block_sha256(block_desc: dict[str, Any], helper_lua: str | None = None) -> str:
    payload = {k: v for k, v in block_desc.items() if k != "sha256"}
    if helper_lua is not None and "helper_lua" not in payload:
        payload["helper_lua"] = helper_lua
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest().lower()


def _match_block_in_list(blocks: Any, target_block_id: str) -> dict[str, Any] | None:
    if not isinstance(blocks, list):
        return None
    norm_target = normalize_id(target_block_id.split(":", 1)[-1])
    for item in blocks:
        if not isinstance(item, dict):
            continue
        bid_raw = str(item.get("block_id") or "")
        bid_short = normalize_id(bid_raw.split(":", 1)[-1])
        if bid_short == norm_target:
            return dict(item)
    return None


def _read_block_from_pack_dir(pack_dir: Path, block_id: str) -> dict[str, Any] | None:
    if not pack_dir.is_dir():
        return None
    norm_target = normalize_id(block_id)
    pack_desc: dict[str, Any] = {}
    pack_json_path = pack_dir / "pack.json"
    if pack_json_path.is_file():
        try:
            loaded = json.loads(pack_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pack_desc = loaded
        except (OSError, json.JSONDecodeError):
            pass

    found_block: dict[str, Any] | None = None
    blocks_dir = pack_dir / "blocks"
    if blocks_dir.is_dir():
        exact = blocks_dir / f"{norm_target}.block.json"
        if exact.is_file():
            found_block = json.loads(exact.read_text(encoding="utf-8"))
        else:
            for bfile in sorted(blocks_dir.glob("*.block.json")):
                cand = json.loads(bfile.read_text(encoding="utf-8"))
                if isinstance(cand, dict) and normalize_id(str(cand.get("block_id") or "")) == norm_target:
                    found_block = cand
                    break

    if found_block is None and pack_desc:
        found_block = _match_block_in_list(pack_desc.get("blocks"), norm_target) or _match_block_in_list(
            pack_desc.get("derived_blocks"), norm_target
        )

    if found_block is None:
        return None

    helper_lua = found_block.get("helper_lua")
    helper_mod = found_block.get("helper_module")
    if helper_lua is None and isinstance(helper_mod, str) and helper_mod.strip():
        safe_mod = Path(helper_mod.strip()).name
        for sdir in (pack_dir / "script", pack_dir / "scripts"):
            hpath = sdir / safe_mod
            if hpath.is_file():
                helper_lua = hpath.read_text(encoding="utf-8")
                break
    if isinstance(helper_lua, str):
        found_block["helper_lua"] = helper_lua

    version = str(
        found_block.get("version") or pack_desc.get("pack_version") or "1.0.0"
    )
    sha256 = str(found_block.get("sha256") or "").strip().lower()
    if not _SHA256_RE.match(sha256):
        sha256 = _compute_dep_block_sha256(found_block, helper_lua if isinstance(helper_lua, str) else None)
    return {
        "block": found_block,
        "helper_lua": helper_lua if isinstance(helper_lua, str) else None,
        "version": version,
        "sha256": sha256,
        "release_notes": str(
            found_block.get("release_notes") or pack_desc.get("release_notes") or ""
        ),
        "pack_desc": pack_desc,
        "source_url": str(pack_desc.get("source_url") or str(pack_dir)),
    }


def _fetch_block_from_http_source(
    source_url: str,
    block_id: str,
    *,
    http_fn: HttpFn | None = None,
) -> dict[str, Any] | None:
    cleaned = str(source_url or "").strip()
    if not cleaned:
        return None

    # Local path or file://
    if cleaned.startswith("file://"):
        cleaned = urllib.parse.unquote(urllib.parse.urlsplit(cleaned).path)
    if not _is_http_url(cleaned):
        local_p = Path(cleaned).expanduser()
        if local_p.is_dir():
            return _read_block_from_pack_dir(local_p, block_id)
        if local_p.is_file():
            if local_p.name.endswith(".json"):
                pack_desc = json.loads(local_p.read_text(encoding="utf-8"))
                if not isinstance(pack_desc, dict):
                    return None
                norm_target = normalize_id(block_id)
                blk = _match_block_in_list(pack_desc.get("blocks"), norm_target) or _match_block_in_list(
                    pack_desc.get("derived_blocks"), norm_target
                )
                if blk is None:
                    sibling = _read_block_from_pack_dir(local_p.parent, norm_target)
                    return sibling
                helper_lua = blk.get("helper_lua")
                helper_mod = blk.get("helper_module")
                if helper_lua is None and isinstance(helper_mod, str) and helper_mod.strip():
                    safe_mod = Path(helper_mod.strip()).name
                    for sdir in (local_p.parent / "script", local_p.parent / "scripts"):
                        hpath = sdir / safe_mod
                        if hpath.is_file():
                            helper_lua = hpath.read_text(encoding="utf-8")
                            break
                if isinstance(helper_lua, str):
                    blk["helper_lua"] = helper_lua
                version = str(blk.get("version") or pack_desc.get("pack_version") or "1.0.0")
                sha256 = str(blk.get("sha256") or "").strip().lower()
                if not _SHA256_RE.match(sha256):
                    sha256 = _compute_dep_block_sha256(
                        blk, helper_lua if isinstance(helper_lua, str) else None
                    )
                return {
                    "block": blk,
                    "helper_lua": helper_lua if isinstance(helper_lua, str) else None,
                    "version": version,
                    "sha256": sha256,
                    "release_notes": str(
                        blk.get("release_notes") or pack_desc.get("release_notes") or ""
                    ),
                    "pack_desc": pack_desc,
                    "source_url": source_url,
                }
        return None

    base = cleaned.rstrip("/")
    if base.endswith(".json"):
        pack_json_url = base
        pack_base_url = base.rsplit("/", 1)[0]
    else:
        pack_json_url = f"{base}/pack.json"
        pack_base_url = base

    pack_desc = _try_fetch_pack_json(pack_json_url, http_fn=http_fn)
    if not isinstance(pack_desc, dict):
        return None

    norm_target = normalize_id(block_id)
    blk = _match_block_in_list(pack_desc.get("blocks"), norm_target) or _match_block_in_list(
        pack_desc.get("derived_blocks"), norm_target
    )
    if blk is None:
        blk_url = f"{pack_base_url}/blocks/{norm_target}.block.json"
        blk_fetched = _try_fetch_pack_json(blk_url, http_fn=http_fn)
        if isinstance(blk_fetched, dict):
            blk = blk_fetched
    if blk is None:
        return None

    helper_lua = blk.get("helper_lua")
    helper_mod = blk.get("helper_module")
    if helper_lua is None and isinstance(helper_mod, str) and helper_mod.strip():
        safe_mod = Path(helper_mod.strip()).name
        for rel_path in (f"script/{safe_mod}", f"scripts/{safe_mod}", safe_mod):
            st, _, raw = _http_get(f"{pack_base_url}/{rel_path}", http_fn=http_fn)
            if st < 400 and raw:
                helper_lua = raw.decode("utf-8", errors="replace")
                break
    if isinstance(helper_lua, str):
        blk["helper_lua"] = helper_lua

    version = str(blk.get("version") or pack_desc.get("pack_version") or "1.0.0")
    sha256 = str(blk.get("sha256") or "").strip().lower()
    if not _SHA256_RE.match(sha256):
        sha256 = _compute_dep_block_sha256(
            blk, helper_lua if isinstance(helper_lua, str) else None
        )
    return {
        "block": blk,
        "helper_lua": helper_lua if isinstance(helper_lua, str) else None,
        "version": version,
        "sha256": sha256,
        "release_notes": str(
            blk.get("release_notes") or pack_desc.get("release_notes") or ""
        ),
        "pack_desc": pack_desc,
        "source_url": pack_json_url,
    }


def _resolve_latest_dependency_candidate(
    safe_profile: Path,
    state: dict[str, Any],
    dep: dict[str, Any],
    *,
    http_fn: HttpFn | None = None,
) -> dict[str, Any] | None:
    dep_key = str(dep.get("pack_key") or "").strip()
    block_id = normalize_id(str(dep.get("block_id") or ""))
    candidates: list[dict[str, Any]] = []

    subs = state.get("subscriptions") or {}
    sub = subs.get(dep_key)
    if isinstance(sub, dict):
        repo_path = str(sub.get("repo_path") or "").lstrip("./")
        if repo_path:
            local_cand = _read_block_from_pack_dir(safe_profile / repo_path, block_id)
            if local_cand is not None:
                candidates.append(local_cand)

    src_url = str(dep.get("source_url") or (sub.get("source_url") if isinstance(sub, dict) else "") or "").strip()
    if src_url:
        try:
            remote_cand = _fetch_block_from_http_source(src_url, block_id, http_fn=http_fn)
            if remote_cand is not None:
                candidates.append(remote_cand)
        except (GitHubAuthError, urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
            pass

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    pinned_sha = str(dep.get("pinned_sha256") or "").strip().lower()
    return max(
        candidates,
        key=lambda c: (
            _parse_semver(str(c.get("version") or "0")),
            1 if (pinned_sha and str(c.get("sha256") or "").lower() != pinned_sha) else 0,
        ),
    )


def _detect_breaking_hint(
    local_block: dict[str, Any] | None,
    latest_block: dict[str, Any],
    pinned_version: str,
    latest_version: str,
) -> str:
    explicit = latest_block.get("breaking_hint")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    reasons: list[str] = []
    if latest_block.get("breaking") is True:
        reasons.append("Marked as breaking update by creator")

    pv_parts = _parse_semver(pinned_version)
    lv_parts = _parse_semver(latest_version)
    if lv_parts and pv_parts and lv_parts[0] > pv_parts[0]:
        reasons.append(f"Major version bump ({pinned_version} -> {latest_version})")

    if isinstance(local_block, dict):
        old_inputs = {
            str(inp.get("name")): inp
            for inp in (local_block.get("inputs") or [])
            if isinstance(inp, dict) and inp.get("name")
        }
        new_inputs = {
            str(inp.get("name")): inp
            for inp in (latest_block.get("inputs") or [])
            if isinstance(inp, dict) and inp.get("name")
        }
        removed_inputs = sorted(set(old_inputs.keys()) - set(new_inputs.keys()))
        if removed_inputs:
            reasons.append(f"Removed input(s): {', '.join(removed_inputs)}")
        added_required = sorted(
            name
            for name, spec in new_inputs.items()
            if name not in old_inputs and "default" not in spec
        )
        if added_required:
            reasons.append(f"New required input(s) without default: {', '.join(added_required)}")
        type_changes = sorted(
            name
            for name in set(old_inputs.keys()) & set(new_inputs.keys())
            if old_inputs[name].get("type") != new_inputs[name].get("type")
        )
        if type_changes:
            reasons.append(f"Changed input type(s): {', '.join(type_changes)}")

        old_branches = {
            str(b.get("name") if isinstance(b, dict) else b)
            for b in (local_block.get("branches") or [])
        }
        new_branches = {
            str(b.get("name") if isinstance(b, dict) else b)
            for b in (latest_block.get("branches") or [])
        }
        if old_branches != new_branches:
            reasons.append("Branch sockets changed")

    return "; ".join(reasons)


def check_dependency_updates(
    profile: Path | str,
    workspace_key: str,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Check pinned block dependencies for updates without ever mutating workspace pins."""
    safe_profile = ensure_safe_profile(profile)
    ws_dir, canonical_ws_key, manifest = _resolve_workspace_dir(safe_profile, workspace_key)
    state = load_state(safe_profile)

    pinned_deps = manifest.get("pinned_dependencies")
    if not isinstance(pinned_deps, list):
        pack_json_path = ws_dir / "pack.json"
        if pack_json_path.is_file():
            loaded_pj = json.loads(pack_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded_pj, dict) and isinstance(loaded_pj.get("pinned_dependencies"), list):
                pinned_deps = loaded_pj["pinned_dependencies"]
            else:
                pinned_deps = []
        else:
            pinned_deps = []

    updates: list[dict[str, Any]] = []
    for dep in pinned_deps:
        if not isinstance(dep, dict):
            continue
        dep_pack_key = str(dep.get("pack_key") or "").strip()
        block_id = normalize_id(str(dep.get("block_id") or ""))
        if not dep_pack_key or not block_id:
            continue
        pinned_version = str(dep.get("pinned_version") or "1.0.0")
        pinned_sha256 = str(dep.get("pinned_sha256") or "").strip().lower()

        cand = _resolve_latest_dependency_candidate(safe_profile, state, dep, http_fn=http_fn)
        if cand is None:
            continue

        latest_version = str(cand["version"])
        latest_sha256 = str(cand["sha256"]).lower()
        version_changed = latest_version != pinned_version
        sha_changed = bool(pinned_sha256 and latest_sha256 and latest_sha256 != pinned_sha256)
        if not (version_changed or sha_changed):
            continue

        local_block: dict[str, Any] | None = None
        local_block_path = ws_dir / "blocks" / f"{block_id}.block.json"
        if local_block_path.is_file():
            try:
                loaded_blk = json.loads(local_block_path.read_text(encoding="utf-8"))
                if isinstance(loaded_blk, dict):
                    local_block = loaded_blk
            except (OSError, json.JSONDecodeError):
                local_block = None

        breaking_hint = _detect_breaking_hint(
            local_block, cand["block"], pinned_version, latest_version
        )
        updates.append(
            {
                "pack_key": dep_pack_key,
                "block_id": block_id,
                "pinned_version": pinned_version,
                "latest_version": latest_version,
                "pinned_sha256": pinned_sha256,
                "latest_sha256": latest_sha256,
                "release_notes": cand.get("release_notes", ""),
                "breaking_hint": breaking_hint,
                "source_url": cand.get("source_url") or str(dep.get("source_url") or ""),
            }
        )

    return {
        "ok": True,
        "workspace_key": canonical_ws_key,
        "checked_count": len(pinned_deps),
        "has_updates": bool(updates),
        "updates": updates,
    }


def upgrade_dependency_pin(
    profile: Path | str,
    workspace_key: str,
    dep_pack_key: str,
    block_id: str,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Explicitly upgrade a workspace pinned dependency and vendor its updated block & helper Lua."""
    safe_profile = ensure_safe_profile(profile)
    ws_dir, canonical_ws_key, manifest = _resolve_workspace_dir(safe_profile, workspace_key)
    state = load_state(safe_profile)

    norm_dep_key = str(dep_pack_key or "").strip()
    if "/" not in norm_dep_key and "__" in norm_dep_key:
        c_raw, p_raw = norm_dep_key.split("__", 1)
        norm_dep_key = pack_key(normalize_id(c_raw), normalize_id(p_raw))
    elif "/" in norm_dep_key:
        c_raw, p_raw = norm_dep_key.split("/", 1)
        norm_dep_key = pack_key(normalize_id(c_raw), normalize_id(p_raw))

    norm_block_id = normalize_id(str(block_id or "").split(":", 1)[-1])
    pinned_deps = manifest.get("pinned_dependencies")
    if not isinstance(pinned_deps, list):
        raise KeyError(f"No pinned_dependencies registered in workspace {canonical_ws_key}")

    target_idx: int | None = None
    for idx, dep in enumerate(pinned_deps):
        if not isinstance(dep, dict):
            continue
        if (
            str(dep.get("pack_key") or "").strip() == norm_dep_key
            and normalize_id(str(dep.get("block_id") or "")) == norm_block_id
        ):
            target_idx = idx
            break
    if target_idx is None:
        raise KeyError(
            f"Pinned dependency {norm_dep_key}:{norm_block_id} not found in workspace {canonical_ws_key}"
        )

    dep_entry = dict(pinned_deps[target_idx])
    cand = _resolve_latest_dependency_candidate(safe_profile, state, dep_entry, http_fn=http_fn)
    if cand is None:
        raise FileNotFoundError(
            f"Unable to locate upstream or subscribed source for {norm_dep_key}:{norm_block_id}"
        )

    latest_block = dict(cand["block"])
    latest_version = str(cand["version"])
    latest_sha256 = str(cand["sha256"]).lower()
    helper_lua = cand.get("helper_lua")

    latest_block.setdefault("schema_version", 1)
    latest_block["block_id"] = norm_block_id
    latest_block["version"] = latest_version
    latest_block["sha256"] = latest_sha256
    latest_block["derived_from"] = {"pack_id": norm_dep_key, "block_id": norm_block_id}
    if isinstance(helper_lua, str):
        latest_block["helper_lua"] = helper_lua

    blocks_dir = ws_dir / "blocks"
    blocks_dir.mkdir(parents=True, exist_ok=True)
    block_path = blocks_dir / f"{norm_block_id}.block.json"
    _atomic_write_json(block_path, latest_block)

    helper_path: Path | None = None
    helper_mod = latest_block.get("helper_module")
    if isinstance(helper_mod, str) and helper_mod.strip() and isinstance(helper_lua, str):
        scripts_dir = ws_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        helper_path = scripts_dir / Path(helper_mod.strip()).name
        _atomic_write_text(helper_path, helper_lua)

    prev_version = str(dep_entry.get("pinned_version") or "")
    prev_sha256 = str(dep_entry.get("pinned_sha256") or "")
    updated_dep = {
        "pack_key": norm_dep_key,
        "block_id": norm_block_id,
        "pinned_version": latest_version,
        "pinned_sha256": latest_sha256,
        "bundled_fallback": True,
        "source_url": str(cand.get("source_url") or dep_entry.get("source_url") or ""),
    }
    pinned_deps[target_idx] = updated_dep
    manifest["pinned_dependencies"] = pinned_deps
    manifest["updated_at"] = _utc_now_iso()
    _atomic_write_json(ws_dir / "manifest.json", manifest)

    return {
        "ok": True,
        "workspace_key": canonical_ws_key,
        "pack_key": norm_dep_key,
        "block_id": norm_block_id,
        "previous_version": prev_version,
        "pinned_version": latest_version,
        "previous_sha256": prev_sha256,
        "pinned_sha256": latest_sha256,
        "block_path": str(block_path),
        "helper_path": str(helper_path) if helper_path else None,
        "pinned_dependency": updated_dep,
        "ready_for_engine_verify": True,
    }


__all__ = [
    "DEFAULT_VENDOR",
    "SecurityError",
    "add_friend",
    "add_trusted_creator",
    "check_dependency_updates",
    "fetch_creator_catalog",
    "get_settings",
    "get_status",
    "import_friends",
    "import_vault_invite",
    "list_friends",
    "list_trusted_creators",
    "load_state",
    "normalize_pic_url",
    "remove_friend",
    "remove_trusted_creator",
    "resolve_source",
    "rollback_all",
    "save_state",
    "set_conflict_policy",
    "stage_pack_source",
    "subscribe_creator_packs",
    "sync_all",
    "sync_pack_artwork",
    "sync_pack_from_source",
    "sync_user_configs",
    "unsubscribe_pack",
    "update_settings",
    "upgrade_dependency_pin",
]
