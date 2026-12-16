"""Shared StudioService workspace/runtime layer and local HTTP/IPC server."""

from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import hmac
import http.server
import inspect
import json
import mimetypes
import os
import re
import secrets
import shutil
import socketserver
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
import weakref
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio import STUDIO_VERSION
from studio.compiler.blocks_builtin import BlockDefinition, BlockRegistry
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program, validate_lua_syntax
from studio.compiler.verifier import verify_card_in_engine
from studio.core.crypto_tofu import (
    export_creator_keypair,
    import_creator_keypair,
    load_or_create_creator_keypair,
    migrate_creator_keypair,
)
from studio.core.decks import DeckManager
from studio.core.match_cache import (
    TrustRequiredError,
    prepare_match_temp_pack,
    promote_match_pack_to_permanent,
    purge_match_temp,
)
from studio.core.official_cards import (
    clone_official_card_to_workspace as _clone_official_card_to_workspace,
    inspect_official_card as _inspect_official_card,
    search_official_cards as _search_official_cards,
)
from studio.core.paths import (
    DEFAULT_PROFILE,
    LOCAL_WORKSPACE_REL,
    PACKS_DIR_REL,
    REPO_ROOT,
    ROES_ROOT,
    STUDIO_ROOT,
    STUDIO_STATE_REL,
    ensure_safe_profile,
)
from studio.core.profile_bundle import (
    export_profile_bundle as _export_profile_bundle,
    import_profile_bundle as _import_profile_bundle,
    inspect_profile_bundle as _inspect_profile_bundle,
)
from studio.core.registry import (
    derive_creator_counter_block,
    derive_creator_passcode_block,
    derive_creator_setcode_block,
    detect_conflicts,
    inspect_pack_dir,
    pack_dir_name,
    pack_key,
)
from studio.core.remapper import ConflictError, ConflictPromptRequired
from studio.core.replay_archive import (
    archive_match_cards_for_replay,
    cleanup_replay_cards,
    extract_replay_cards,
    list_replay_archives,
)
from studio.core.schemas import (
    ART_FALLBACK_MODES,
    ART_PRIVACY_MODES,
    BLOCK_SCHEMA_VERSION,
    MECHANICS_SCHEMA_VERSION,
    normalize_id,
    validate_block_descriptor,
    validate_id,
    validate_mechanics_descriptor,
)
from studio.core.sync_engine import (
    DEFAULT_GITHUB_PACK_REPO,
    SecurityError,
    _atomic_write_bytes,
    _atomic_write_json,
    _atomic_write_text,
    _copy_regular_tree,
    _resolve_vendor_dir,
    add_friend,
    add_trusted_creator,
    check_dependency_updates,
    fetch_creator_catalog,
    get_settings,
    get_status,
    import_friends,
    import_vault_invite,
    list_friends,
    list_trusted_creators,
    load_state,
    remove_friend,
    remove_trusted_creator,
    rollback_all,
    save_state,
    set_conflict_policy,
    stage_pack_source,
    subscribe_creator_packs,
    sync_all,
    sync_pack_from_source,
    unsubscribe_pack,
    update_settings,
    upgrade_dependency_pin,
)
from studio.net import room_host
from studio.net.p2p_tunnel import P2PTunnelJoinManager
from studio.net.room_host import RoomHostManager, decode_room_code, discover_best_endpoints
from studio.net.ws_room_bridge import normalize_relay_base_url
from studio.publish.art_vault import (
    ArtVaultError,
    create_or_sync_private_vault,
    encode_vault_invite,
)
from studio.publish.card_renderer import render_procedural_card_png
from studio.publish.github_auth import (
    AUTH_MODE_OAUTH_APP,
    GitHubAuthError,
    clear_github_token,
    get_auth_capabilities,
    get_authenticated_user,
    poll_device_flow,
    resolve_github_auth,
    resolve_github_token,
    save_github_token,
    save_pat_token,
    start_device_flow,
)
from studio.publish.github_release import (
    GitHubReleaseError,
    build_publishable_bundle,
    publish_to_github_release,
)

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from roes.tools import build_cdb

_ART_SUFFIXES = (".png", ".jpg", ".jpeg")
_DEFAULT_WEB_DIST = STUDIO_ROOT / "web" / "dist"
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MIME_OVERRIDES = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".wasm": "application/wasm",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_COMPANION_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_COMPANION_BLOCKED_CROSS_ORIGIN_PATHS = frozenset(
    {
        "/api/bootstrap",
        "/api/companion/enable",
        "/api/companion/revoke",
    }
)
_COMPANION_BLOCKED_CROSS_ORIGIN_PREFIXES = (
    "/api/publish/auth",
    "/api/creator/key",
)


def _is_valid_companion_origin(origin: str) -> bool:
    """Return True only for exact non-empty HTTPS or loopback HTTP Origin headers."""
    if not isinstance(origin, str):
        return False
    cleaned = origin.strip()
    if not cleaned or cleaned.lower() == "null" or cleaned != origin:
        return False
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return False
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        return False
    if parsed.path or parsed.query or parsed.fragment:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False
    if scheme == "http" and hostname not in _COMPANION_LOOPBACK_HOSTS:
        return False
    return True


def _parse_int_or_hex(value: Any, default: int | None = None) -> int | None:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            if text.lower().startswith(("0x", "-0x")):
                return int(text, 16)
            return int(text, 10)
        except ValueError:
            return default
    return default


def _parse_pack_ref(pack_ref: str) -> tuple[str, str, str]:
    raw = str(pack_ref or "").strip()
    if not raw:
        raise ValueError("Pack reference cannot be empty")
    if "/" in raw:
        c_raw, p_raw = raw.split("/", 1)
    elif "__" in raw:
        c_raw, p_raw = raw.split("__", 1)
    else:
        raise ValueError(
            f"Pack reference must be '<creator_id>/<pack_id>' or '<creator_id>__<pack_id>', got {pack_ref!r}"
        )
    cid = normalize_id(c_raw)
    pid = normalize_id(p_raw)
    errs = validate_id(cid, "creator_id") + validate_id(pid, "pack_id")
    if errs:
        raise ValueError("; ".join(errs))
    return cid, pid, pack_key(cid, pid)


def _default_mechanics(creator_id: str, pack_id: str) -> dict[str, Any]:
    return {
        "schema_version": MECHANICS_SCHEMA_VERSION,
        "creator_id": creator_id,
        "pack_id": pack_id,
        "custom_types": [],
        "custom_races": [],
        "custom_counters": [],
        "custom_setcodes": [],
        "keywords": [],
    }


def _normalize_card_payload(
    raw_card: dict[str, Any],
    *,
    passcode: int,
    creator_id: str,
    pack_id: str,
    source_url: str = "",
) -> dict[str, Any]:
    if not isinstance(raw_card, dict):
        raise ValueError("Card payload must be a JSON object")

    name = str(raw_card.get("name") or f"Custom Card {passcode}").strip()
    if not name:
        raise ValueError("Card name cannot be empty")

    effect_text = str(
        raw_card.get("effect_text")
        if raw_card.get("effect_text") is not None
        else (raw_card.get("desc") or "")
    )
    raw_strings = raw_card.get("strings")
    if raw_strings is None:
        strings: list[str] = []
    elif isinstance(raw_strings, list):
        strings = [str(s) for s in raw_strings[:16]]
    else:
        raise ValueError("Card strings must be a list of strings")

    card: dict[str, Any] = {
        "passcode": int(passcode),
        "name": name,
        "ot": _parse_int_or_hex(raw_card.get("ot"), 3) or 3,
        "alias": _parse_int_or_hex(raw_card.get("alias"), 0) or 0,
        "setcode": _parse_int_or_hex(raw_card.get("setcode"), 0) or 0,
        "type": _parse_int_or_hex(raw_card.get("type"), 0x21) or 0x21,
        "atk": _parse_int_or_hex(raw_card.get("atk"), 0) or 0,
        "def": _parse_int_or_hex(raw_card.get("def"), 0) or 0,
        "level": _parse_int_or_hex(raw_card.get("level"), 4) or 0,
        "lscale": _parse_int_or_hex(raw_card.get("lscale"), None),
        "rscale": _parse_int_or_hex(raw_card.get("rscale"), None),
        "race": _parse_int_or_hex(raw_card.get("race"), 1) or 0,
        "attribute": _parse_int_or_hex(raw_card.get("attribute"), 1) or 0,
        "category": _parse_int_or_hex(raw_card.get("category"), 0) or 0,
        "limit": _parse_int_or_hex(raw_card.get("limit"), 3)
        if raw_card.get("limit") is not None
        else 3,
        "strings": strings,
        "effect_text": effect_text,
        "creator": {
            "creator_id": creator_id,
            "pack_id": pack_id,
            "source_url": source_url,
        },
    }

    for opt_key in (
        "set_id",
        "deck",
        "custom_type_label",
        "pendulum_effect",
        "monster_effect",
        "functional_classes",
        "visual_program",
    ):
        if opt_key in raw_card and raw_card[opt_key] is not None:
            card[opt_key] = raw_card[opt_key]

    return card


def _format_hex_const(value: Any) -> str:
    parsed = _parse_int_or_hex(value, 0)
    return f"0x{int(parsed or 0):04x}"


def _build_workspace_strings_text(mechanics: dict[str, Any] | None) -> str:
    if not isinstance(mechanics, dict):
        return ""
    lines: list[str] = ["# EDOPro Custom Studio generated strings"]
    for item in mechanics.get("custom_races") or []:
        if not isinstance(item, dict):
            continue
        sys_id = _parse_int_or_hex(item.get("system_id"))
        if sys_id is None:
            bit = _parse_int_or_hex(item.get("bit") or item.get("race_bit"))
            if bit is not None and bit >= 30:
                sys_id = 2500 + (bit - 30)
        name = str(item.get("name") or "").strip()
        if sys_id is not None and name:
            lines.append(f"!system {sys_id} {name}")

    for item in mechanics.get("custom_setcodes") or []:
        if not isinstance(item, dict):
            continue
        raw_sc = item.get("setcode") or item.get("value") or item.get("id") or item.get("code")
        parsed_sc = _parse_int_or_hex(raw_sc)
        name = str(item.get("name") or "").strip()
        if parsed_sc is not None and parsed_sc > 0 and name:
            lines.append(f"!setname {_format_hex_const(parsed_sc)} {name}")

    for item in mechanics.get("custom_counters") or []:
        if not isinstance(item, dict):
            continue
        raw_ctr = item.get("counter") or item.get("value") or item.get("id") or item.get("code")
        parsed_ctr = _parse_int_or_hex(raw_ctr)
        name = str(item.get("name") or "").strip()
        if parsed_ctr is not None and parsed_ctr >= 0 and name:
            lines.append(f"!counter {_format_hex_const(parsed_ctr)} {name}")

    if len(lines) == 1:
        return ""
    return "\n".join(lines) + "\n"


def _build_workspace_lflist_text(manifest: dict[str, Any]) -> str:
    title = str(manifest.get("display_name") or manifest.get("pack_id") or "Custom Pack")
    lines = [
        f"#[{title}]",
        f"!{title}",
    ]
    for card in sorted(manifest.get("cards", []), key=lambda c: int(c["passcode"])):
        limit = _parse_int_or_hex(card.get("limit"), 3)
        if limit is None:
            limit = 3
        lines.append(f"{int(card['passcode'])} {limit} --{card.get('name', '')}")
    lines.append("")
    return "\n".join(lines)


def _read_cdb_cards(pack_dir: Path, data_subpath: str = "") -> list[dict[str, Any]]:
    data_dir = pack_dir / data_subpath if data_subpath else pack_dir
    if not data_dir.is_dir():
        return []
    cdb_files = sorted(data_dir.glob("*.cdb")) or sorted(data_dir.rglob("*.cdb"))
    cards: list[dict[str, Any]] = []
    seen_codes: set[int] = set()
    for cdb_path in cdb_files:
        conn = sqlite3.connect(cdb_path)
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
                if code in seen_codes:
                    continue
                seen_codes.add(code)
                raw_level = int(row[7] or 0)
                cards.append(
                    {
                        "passcode": code,
                        "ot": int(row[1] or 0),
                        "alias": int(row[2] or 0),
                        "setcode": int(row[3] or 0),
                        "type": int(row[4] or 0),
                        "atk": int(row[5] or 0),
                        "def": int(row[6] or 0),
                        "level": raw_level & 0xFF,
                        "lscale": ((raw_level >> 24) & 0xFF) if (int(row[4] or 0) & 0x1000000) else None,
                        "rscale": ((raw_level >> 16) & 0xFF) if (int(row[4] or 0) & 0x1000000) else None,
                        "race": int(row[8] or 0),
                        "attribute": int(row[9] or 0),
                        "category": int(row[10] or 0),
                        "name": str(row[11] or f"Card {code}"),
                        "effect_text": str(row[12] or ""),
                    }
                )
        finally:
            conn.close()
    return cards


def _block_to_api_dict(blk: BlockDefinition) -> dict[str, Any]:
    out = blk.to_descriptor_dict()
    out["full_id"] = blk.block_id
    out["short_id"] = blk.short_id
    out["defaults"] = dict(blk.defaults)
    out["description"] = blk.description
    return out


class StudioService:
    """Unified Studio service shared by the CLI and local HTTP/IPC server."""

    def __init__(
        self,
        profile: Path | str | None = None,
        vendor_dir: Path | str | None = None,
    ) -> None:
        self.profile: Path = ensure_safe_profile(profile if profile is not None else DEFAULT_PROFILE)
        self.vendor_dir: Path | None = (
            Path(vendor_dir).expanduser().resolve() if vendor_dir is not None else None
        )
        self.workspace_root: Path = (self.profile / LOCAL_WORKSPACE_REL / "packs").resolve()
        self.room_manager = RoomHostManager()
        self.p2p_join_manager = P2PTunnelJoinManager()
        self._crossplay_join_lock = threading.Lock()
        self._crossplay_join_bridge: Any = None
        self._crossplay_join_info: dict[str, Any] | None = None
        self._companion_lock = threading.Lock()
        self.allow_companion: bool = False
        self.companion_approved_origins: dict[str, dict[str, Any]] = {}
        self._companion_pairing_code: str | None = None
        self._companion_pairing_expires_at: float | None = None
        self._companion_pairing_attempts: int = 0
        weak_self = weakref.ref(self)

        def _cleanup_on_exit() -> None:
            inst = weak_self()
            if inst is not None:
                inst.close()

        atexit.register(_cleanup_on_exit)

    def close(self) -> None:
        """Stop any hosted room and client P2P/cross-play join child handles."""
        try:
            self.room_manager.stop()
        except Exception:
            pass
        try:
            self.p2p_join_manager.stop()
        except Exception:
            pass
        try:
            self.room_join_crossplay_stop()
        except Exception:
            pass
        try:
            self.companion_revoke()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Sync / Profile / Packs / Friends / Trust / Match-Temp / Replay
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        info = get_status(self.profile)
        ws = self.workspace_list()
        info["workspace_packs"] = ws["packs"]
        info["workspace_pack_count"] = ws["count"]
        return info

    def _key_dir(self) -> Path:
        return self.profile / "config" / "keys"

    @staticmethod
    def _filter_supported_kwargs(fn: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            return kwargs
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return kwargs
        out: dict[str, Any] = {}
        for k, v in kwargs.items():
            if k in params or (k == "allow_key_rotation" and bool(v)):
                out[k] = v
        return out

    def get_creator_identity(self) -> dict[str, Any]:
        """Return verified GitHub creator identity or persistent local draft identity (offline-safe)."""
        state = load_state(self.profile)
        saved_draft = str(state.get("local_draft_creator_id") or "").strip()
        tok = resolve_github_token(profile_dir=self.profile, use_gh_cli=True)
        gh_state = state.get("github_auth") if isinstance(state.get("github_auth"), dict) else {}
        cached_user = gh_state.get("user") if isinstance(gh_state.get("user"), dict) else None

        user: dict[str, Any] | None = None
        if tok:
            if cached_user and str(cached_user.get("login") or "").strip():
                user = cached_user
            else:
                try:
                    auth_rec = resolve_github_auth(profile_dir=self.profile, use_gh_cli=False)
                except Exception:
                    auth_rec = {}
                rec_user = auth_rec.get("user") if isinstance(auth_rec, dict) else None
                if (
                    isinstance(auth_rec, dict)
                    and auth_rec.get("token") == tok
                    and isinstance(rec_user, dict)
                    and str(rec_user.get("login") or "").strip()
                ):
                    user = rec_user
                else:
                    try:
                        user = get_authenticated_user(tok)
                    except (GitHubAuthError, OSError, ValueError, TypeError):
                        user = None

        if isinstance(user, dict) and str(user.get("login") or "").strip():
            cid = normalize_id(str(user["login"]))
            if cid and not validate_id(cid, "creator_id"):
                uid = user.get("id")
                creator_anchor = f"github-id:{uid}" if uid else f"github:{cid}"
                return {
                    "ok": True,
                    "verified": True,
                    "is_draft": False,
                    "creator_id": cid,
                    "creator_anchor": creator_anchor,
                    "creator_handle": cid,
                    "display_name": str(user.get("name") or user.get("login") or cid),
                    "default_repo": DEFAULT_GITHUB_PACK_REPO,
                    "local_draft_creator_id": saved_draft,
                }

        draft_cid = normalize_id(saved_draft)
        if not draft_cid or validate_id(draft_cid, "creator_id"):
            draft_cid = f"draft-{secrets.token_hex(4)}"
            state["local_draft_creator_id"] = draft_cid
            save_state(self.profile, state)
        return {
            "ok": True,
            "verified": False,
            "is_draft": True,
            "creator_id": draft_cid,
            "creator_anchor": "",
            "creator_handle": "",
            "display_name": "Local Draft",
            "default_repo": DEFAULT_GITHUB_PACK_REPO,
            "local_draft_creator_id": draft_cid,
        }

    def sync(
        self,
        source: str | None = None,
        *,
        creator_id: str | None = None,
        pack_id: str | None = None,
        source_url: str | None = None,
        pic_url: str | None = None,
        vault_invite: str | None = None,
        policy: str | None = None,
        manual_overrides: dict[str, Any] | None = None,
        allow_unsigned: bool = True,
        allow_key_rotation: bool = False,
        native_git: bool = False,
        no_vendor_check: bool = False,
    ) -> dict[str, Any]:
        if source:
            kwargs = self._filter_supported_kwargs(
                sync_pack_from_source,
                {
                    "creator_id": creator_id,
                    "pack_id": pack_id,
                    "source_url": source_url,
                    "pic_url": pic_url,
                    "vault_invite": vault_invite,
                    "policy": policy,
                    "manual_overrides": manual_overrides,
                    "allow_unsigned": allow_unsigned,
                    "allow_key_rotation": allow_key_rotation,
                    "native_git": native_git,
                    "vendor_dir": self.vendor_dir,
                    "no_vendor_check": no_vendor_check,
                },
            )
            return sync_pack_from_source(self.profile, source, **kwargs)
        all_kwargs = self._filter_supported_kwargs(
            sync_all,
            {
                "vendor_dir": self.vendor_dir,
                "no_vendor_check": no_vendor_check,
                "allow_unsigned": allow_unsigned,
                "allow_key_rotation": allow_key_rotation,
            },
        )
        return sync_all(self.profile, **all_kwargs)

    def rollback(self) -> dict[str, Any]:
        return rollback_all(self.profile)

    def packs_list(self) -> dict[str, Any]:
        st = get_status(self.profile)
        packs = []
        for key, sub in st["subscriptions"].items():
            packs.append(
                {
                    "pack_key": key,
                    **sub,
                    "pack_dir": str(
                        self.profile / str(sub.get("repo_path", "")).lstrip("./")
                    ),
                }
            )
        return {
            "ok": True,
            "profile": str(self.profile),
            "profile_compat_sha256": st["profile_compat_sha256"],
            "conflict_policy": st["conflict_policy"],
            "count": len(packs),
            "packs": packs,
        }

    def packs_subscribe(self, source: str, **kwargs: Any) -> dict[str, Any]:
        filtered = self._filter_supported_kwargs(sync_pack_from_source, kwargs)
        return sync_pack_from_source(
            self.profile,
            source,
            vendor_dir=self.vendor_dir,
            **filtered,
        )

    def packs_unsubscribe(self, pack_ref: str, *, remove_files: bool = True) -> dict[str, Any]:
        return unsubscribe_pack(self.profile, pack_ref, remove_files=remove_files)

    def packs_info(self, pack_ref: str) -> dict[str, Any]:
        _, _, canonical_key = _parse_pack_ref(pack_ref)
        state = load_state(self.profile)
        subs = state.get("subscriptions") or {}

        if canonical_key in subs:
            sub = subs[canonical_key]
            pack_dir = (self.profile / str(sub.get("repo_path", "")).lstrip("./")).resolve()
            data_subpath = str(sub.get("data_path") or "")
            inspected = inspect_pack_dir(pack_dir, data_subpath=data_subpath) if pack_dir.is_dir() else {}
            cards = _read_cdb_cards(pack_dir, data_subpath=data_subpath) if pack_dir.is_dir() else []
            remap_file = pack_dir / "remap_manifest.json"
            remaps = (
                json.loads(remap_file.read_text(encoding="utf-8")).get("remaps", [])
                if remap_file.is_file()
                else []
            )
            return {
                "ok": True,
                "origin": "subscribed",
                "pack_key": canonical_key,
                "subscription": sub,
                "pack_dir": str(pack_dir),
                "metadata": inspected,
                "remaps": remaps,
                "card_count": len(cards),
                "cards": cards,
            }

        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        ws_info = self.workspace_info(pack_ref)
        return {
            "ok": True,
            "origin": "workspace",
            "pack_key": canonical_key,
            "pack_dir": str(ws_dir),
            "metadata": ws_info["manifest"],
            "mechanics": ws_info["mechanics"],
            "blocks": ws_info["blocks"],
            "remaps": [],
            "card_count": len(ws_info["cards"]),
            "cards": ws_info["cards"],
        }

    def packs_conflicts(
        self,
        *,
        source: str | None = None,
        pack_ref: str | None = None,
        no_vendor_check: bool = False,
    ) -> dict[str, Any]:
        state = load_state(self.profile)
        resolved_vendor = _resolve_vendor_dir(self.vendor_dir, no_vendor_check=no_vendor_check)
        subs = state.get("subscriptions") or {}

        if source:
            with tempfile.TemporaryDirectory(prefix="studio-conflict-check-") as tmp_dir:
                stage_dir = Path(tmp_dir)
                stage_pack_source(source, stage_dir, state, allow_unsigned=True)
                candidate = inspect_pack_dir(stage_dir)
            report = detect_conflicts(
                candidate,
                [sub for k, sub in subs.items() if k != candidate.get("pack_key")],
                vendor_dir=resolved_vendor,
            )
            return {
                "ok": True,
                "target": source,
                "pack_key": candidate.get("pack_key"),
                "conflict_policy": state.get("conflict_policy", "auto_remap"),
                **report,
            }

        if pack_ref:
            _, _, canonical_key = _parse_pack_ref(pack_ref)
            if canonical_key in subs:
                sub = subs[canonical_key]
                pdir = self.profile / str(sub.get("repo_path", "")).lstrip("./")
                candidate = inspect_pack_dir(pdir, data_subpath=str(sub.get("data_path") or "")) if pdir.is_dir() else sub
            else:
                ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
                manifest = self._load_manifest(ws_dir)
                candidate = self._manifest_to_candidate(ws_dir, manifest)
            active = [sub for k, sub in subs.items() if k != canonical_key]
            report = detect_conflicts(candidate, active, vendor_dir=resolved_vendor)
            return {
                "ok": True,
                "target": canonical_key,
                "pack_key": canonical_key,
                "conflict_policy": state.get("conflict_policy", "auto_remap"),
                **report,
            }

        reports: dict[str, Any] = {}
        remaps_by_pack: dict[str, list[Any]] = {}
        has_any = False
        keys = sorted(subs.keys())
        for key in keys:
            sub = subs[key]
            pdir = self.profile / str(sub.get("repo_path", "")).lstrip("./")
            candidate = inspect_pack_dir(pdir, data_subpath=str(sub.get("data_path") or "")) if pdir.is_dir() else sub
            rep = detect_conflicts(
                candidate,
                [subs[other] for other in keys if other != key],
                vendor_dir=resolved_vendor,
            )
            reports[key] = rep
            if rep["has_conflicts"]:
                has_any = True
            remap_file = pdir / "remap_manifest.json"
            if remap_file.is_file():
                try:
                    remaps_by_pack[key] = json.loads(remap_file.read_text(encoding="utf-8")).get("remaps", [])
                except (OSError, json.JSONDecodeError):
                    remaps_by_pack[key] = []

        return {
            "ok": True,
            "conflict_policy": state.get("conflict_policy", "auto_remap"),
            "manual_conflict_overrides": state.get("manual_conflict_overrides", {}),
            "has_conflicts": has_any,
            "packs": reports,
            "remaps_by_pack": remaps_by_pack,
        }

    def packs_set_policy(
        self,
        policy: str,
        manual_overrides: dict[str, Any] | None = None,
        pack_key_str: str | None = None,
    ) -> dict[str, Any]:
        return set_conflict_policy(
            self.profile,
            policy,
            manual_overrides=manual_overrides,
            pack_key_str=pack_key_str,
        )

    def _crossplay_settings_path(self) -> Path:
        return self.profile / "config" / "studio_crossplay.json"

    def _resolve_persisted_web_relay_url(self) -> str:
        state_path = self.profile / STUDIO_STATE_REL
        if state_path.is_file():
            try:
                raw_state = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(raw_state, dict) and isinstance(raw_state.get("settings"), dict):
                    if "web_relay_url" in raw_state["settings"]:
                        raw_val = str(raw_state["settings"].get("web_relay_url") or "").strip()
                        return normalize_relay_base_url(raw_val) if raw_val else ""
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        cp_path = self._crossplay_settings_path()
        if cp_path.is_file():
            try:
                raw_cp = json.loads(cp_path.read_text(encoding="utf-8"))
                if isinstance(raw_cp, dict) and "web_relay_url" in raw_cp:
                    raw_val = str(raw_cp.get("web_relay_url") or "").strip()
                    return normalize_relay_base_url(raw_val) if raw_val else ""
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        env_val = str(os.environ.get("EDOPRO_WEB_RELAY_URL") or "").strip()
        if env_val:
            try:
                return normalize_relay_base_url(env_val)
            except ValueError:
                return env_val
        return ""

    def settings_get(self) -> dict[str, Any]:
        res = get_settings(self.profile)
        settings = dict(res.get("settings") or {})
        settings["web_relay_url"] = self._resolve_persisted_web_relay_url()
        res["settings"] = settings
        return res

    def settings_update(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("Settings patch must be a JSON object")
        clean_patch = dict(patch)
        has_web_relay = "web_relay_url" in clean_patch
        normalized_web_relay: str | None = None
        if has_web_relay:
            raw_url = clean_patch.pop("web_relay_url")
            if raw_url is None:
                normalized_web_relay = ""
            elif isinstance(raw_url, str):
                stripped = raw_url.strip()
                normalized_web_relay = normalize_relay_base_url(stripped) if stripped else ""
            else:
                raise ValueError("web_relay_url must be a string")

        res = update_settings(self.profile, clean_patch)
        if has_web_relay and normalized_web_relay is not None:
            _atomic_write_json(
                self._crossplay_settings_path(),
                {"web_relay_url": normalized_web_relay},
            )
            state_path = self.profile / STUDIO_STATE_REL
            if state_path.is_file():
                try:
                    raw_state = json.loads(state_path.read_text(encoding="utf-8"))
                    if isinstance(raw_state, dict):
                        raw_settings = raw_state.get("settings")
                        if not isinstance(raw_settings, dict):
                            raw_settings = {}
                            raw_state["settings"] = raw_settings
                        raw_settings["web_relay_url"] = normalized_web_relay
                        _atomic_write_json(state_path, raw_state)
                except (OSError, json.JSONDecodeError):
                    pass

        settings = dict(res.get("settings") or {})
        settings["web_relay_url"] = self._resolve_persisted_web_relay_url()
        res["settings"] = settings
        return res

    def catalog_fetch(self, source: str) -> dict[str, Any]:
        cat = fetch_creator_catalog(source)
        return {
            "ok": True,
            "source": source,
            "creator_id": cat["creator_id"],
            "display_name": cat["display_name"],
            "catalog_url": cat.get("catalog_url", ""),
            "fallback_single_pack": bool(cat.get("fallback_single_pack", False)),
            "pack_count": len(cat["packs"]),
            "packs": cat["packs"],
            "catalog": cat,
        }

    def catalog_subscribe(
        self,
        source: str,
        *,
        pack_ids: list[str] | None = None,
        follow_new_packs: bool = False,
        policy: str | None = None,
        allow_unsigned: bool = True,
        allow_key_rotation: bool = False,
        no_vendor_check: bool = False,
    ) -> dict[str, Any]:
        sub_kwargs: dict[str, Any] = {
            "pack_ids": pack_ids,
            "follow_new_packs": follow_new_packs,
            "policy": policy,
            "allow_unsigned": allow_unsigned,
            "vendor_dir": self.vendor_dir,
            "no_vendor_check": no_vendor_check,
        }
        try:
            params = inspect.signature(subscribe_creator_packs).parameters
        except (TypeError, ValueError):
            params = {}
        if "allow_key_rotation" in params:
            sub_kwargs["allow_key_rotation"] = allow_key_rotation
        return subscribe_creator_packs(
            self.profile,
            source,
            **sub_kwargs,
        )

    def workspace_dep_updates(self, pack_ref: str) -> dict[str, Any]:
        _, _, canonical_key = _parse_pack_ref(pack_ref)
        return check_dependency_updates(self.profile, canonical_key)

    def workspace_upgrade_dep(
        self, pack_ref: str, dep_pack_key: str, block_id: str
    ) -> dict[str, Any]:
        _, _, canonical_key = _parse_pack_ref(pack_ref)
        return upgrade_dependency_pin(self.profile, canonical_key, dep_pack_key, block_id)

    def friends_list(self) -> dict[str, Any]:
        return list_friends(self.profile)

    def friends_add(
        self,
        friend_id: str,
        source: str,
        pic_url: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        return add_friend(self.profile, friend_id, source, pic_url=pic_url, note=note)

    def friends_remove(self, friend_id: str) -> dict[str, Any]:
        return remove_friend(self.profile, friend_id)

    def friends_import(self, path_or_url: str) -> dict[str, Any]:
        return import_friends(self.profile, path_or_url)

    def friends_import_vault(
        self,
        invite_code: str,
        pack_key_override: str | None = None,
    ) -> dict[str, Any]:
        return import_vault_invite(
            self.profile, invite_code, pack_key_override=pack_key_override
        )

    def trust_list(self) -> dict[str, Any]:
        return list_trusted_creators(self.profile)

    def trust_add(
        self, creator_id: str, display_name: str = "", note: str = ""
    ) -> dict[str, Any]:
        return add_trusted_creator(
            self.profile, creator_id, display_name=display_name, note=note
        )

    def trust_remove(self, creator_id: str) -> dict[str, Any]:
        return remove_trusted_creator(self.profile, creator_id)

    def match_temp_stage(
        self,
        source_or_dir: str | Path,
        match_id: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return prepare_match_temp_pack(
            self.profile,
            source_or_dir,
            match_id,
            vendor_dir=self.vendor_dir,
            **kwargs,
        )

    def match_temp_promote(
        self,
        match_id: str,
        pack_key_str: str,
        *,
        no_vendor_check: bool = False,
    ) -> dict[str, Any]:
        return promote_match_pack_to_permanent(
            self.profile,
            match_id,
            pack_key_str,
            vendor_dir=self.vendor_dir,
            no_vendor_check=no_vendor_check,
        )

    def match_temp_purge(
        self,
        match_id: str | None = None,
        *,
        max_age_seconds: float | None = None,
    ) -> dict[str, Any]:
        return purge_match_temp(
            self.profile, match_id=match_id, max_age_seconds=max_age_seconds
        )

    def replay_list(self) -> dict[str, Any]:
        archives = list_replay_archives(self.profile)
        return {"ok": True, "count": len(archives), "archives": archives}

    def replay_archive(self, match_id: str, replay_path: str | Path) -> dict[str, Any]:
        return archive_match_cards_for_replay(self.profile, match_id, replay_path)

    def replay_extract(self, replay_path: str | Path) -> dict[str, Any]:
        return extract_replay_cards(self.profile, replay_path)

    def replay_cleanup(self, replay_path: str | Path | None = None) -> dict[str, Any]:
        return cleanup_replay_cards(self.profile, replay_path=replay_path)

    # ------------------------------------------------------------------
    # Portable Profile Bundle Export / Preview / Import
    # ------------------------------------------------------------------

    @staticmethod
    def _decode_bundle_input(
        *,
        bundle_bytes: bytes | None = None,
        bundle_b64: str | None = None,
        bundle_path: str | Path | None = None,
    ) -> bytes:
        if bundle_bytes is not None:
            return bytes(bundle_bytes)
        if bundle_b64 is not None:
            if not isinstance(bundle_b64, str) or not bundle_b64.strip():
                raise ValueError("bundle_b64 must be a non-empty base64 string")
            try:
                return base64.b64decode(bundle_b64.strip(), validate=True)
            except Exception as exc:
                raise ValueError(f"Invalid base64 bundle_b64 payload: {exc}") from exc
        if bundle_path is not None:
            path = Path(bundle_path).expanduser().resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Profile bundle file not found: {path}")
            return path.read_bytes()
        raise ValueError("Provide bundle_b64, bundle_bytes, or bundle_path")

    def export_profile_bundle(
        self,
        *,
        output_path: str | Path | None = None,
        include_keys: bool = True,
        include_workspaces: bool = True,
        include_decks: bool = True,
        include_replays: bool = True,
        include_auth_token: bool = False,
        passphrase: str | None = None,
        include_base64: bool | None = None,
    ) -> dict[str, Any]:
        """Export the profile as a portable .edopro-profile.zip bundle."""
        bundle_bytes, manifest = _export_profile_bundle(
            self.profile,
            include_keys=include_keys,
            include_workspaces=include_workspaces,
            include_decks=include_decks,
            include_replays=include_replays,
            passphrase=passphrase,
            include_auth_token=include_auth_token,
        )
        cid = str((manifest.get("creator_identity") or {}).get("creator_id") or "").strip()
        safe_cid = normalize_id(cid) or "edopro-profile"
        filename = f"{safe_cid}.edopro-profile.zip"

        out: dict[str, Any] = {
            "ok": True,
            "filename": filename,
            "manifest": manifest,
            "size_bytes": len(bundle_bytes),
        }
        if output_path is not None:
            dest = Path(output_path).expanduser().resolve()
            _atomic_write_bytes(dest, bundle_bytes)
            if manifest.get("includes_keys") and not manifest.get("keys_encrypted"):
                try:
                    os.chmod(dest, 0o600)
                except OSError:
                    pass
            out["output_path"] = str(dest)

        want_b64 = include_base64 if include_base64 is not None else (output_path is None)
        if want_b64:
            out["bundle_b64"] = base64.b64encode(bundle_bytes).decode("ascii")
        return out

    def preview_profile_bundle(
        self,
        bundle_bytes: bytes | None = None,
        *,
        bundle_b64: str | None = None,
        bundle_path: str | Path | None = None,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        """Inspect and verify a .edopro-profile.zip bundle without mutating the profile."""
        raw_bytes = self._decode_bundle_input(
            bundle_bytes=bundle_bytes, bundle_b64=bundle_b64, bundle_path=bundle_path
        )
        info = _inspect_profile_bundle(raw_bytes, passphrase=passphrase)
        return {"ok": True, **info}

    def import_profile_bundle(
        self,
        bundle_bytes: bytes | None = None,
        *,
        bundle_b64: str | None = None,
        bundle_path: str | Path | None = None,
        mode: str = "merge",
        passphrase: str | None = None,
        overwrite_existing_keys: bool = False,
    ) -> dict[str, Any]:
        """Verify and import a .edopro-profile.zip bundle into the profile."""
        raw_bytes = self._decode_bundle_input(
            bundle_bytes=bundle_bytes, bundle_b64=bundle_b64, bundle_path=bundle_path
        )
        res = _import_profile_bundle(
            self.profile,
            raw_bytes,
            mode=mode,
            passphrase=passphrase,
            overwrite_existing_keys=overwrite_existing_keys,
        )
        return {"ok": True, **res}

    # ------------------------------------------------------------------
    # Creator Workspace & Cards CRUD
    # ------------------------------------------------------------------

    def _workspace_dir_for(self, pack_ref: str, *, must_exist: bool = False) -> Path:
        cid, pid, _ = _parse_pack_ref(pack_ref)
        target = (self.workspace_root / pack_dir_name(cid, pid)).resolve()
        if not target.is_relative_to(self.workspace_root.resolve()):
            raise ValueError(f"Unsafe workspace pack path: {pack_ref!r}")
        if must_exist and not (target / "manifest.json").is_file():
            raise FileNotFoundError(f"Workspace pack not found: {pack_key(cid, pid)}")
        return target

    @staticmethod
    def _load_manifest(ws_dir: Path) -> dict[str, Any]:
        manifest_path = ws_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Workspace manifest.json not found in {ws_dir}")
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Invalid manifest.json in {ws_dir}")
        if not isinstance(loaded.get("cards"), list):
            loaded["cards"] = []
        return loaded

    @staticmethod
    def _save_manifest(ws_dir: Path, manifest: dict[str, Any]) -> Path:
        manifest["updated_at"] = _utc_now_iso()
        manifest_path = ws_dir / "manifest.json"
        _atomic_write_json(manifest_path, manifest)
        return manifest_path

    @staticmethod
    def _manifest_to_candidate(ws_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
        cid = str(manifest.get("creator_id") or "")
        pid = str(manifest.get("pack_id") or "")
        cards = manifest.get("cards") or []
        passcodes = sorted({int(c["passcode"]) for c in cards if "passcode" in c})
        setcodes: set[int] = set()
        race_bits: set[int] = set()
        for c in cards:
            sc = _parse_int_or_hex(c.get("setcode"), 0) or 0
            for shift in (0, 16, 32, 48):
                chunk = (sc >> shift) & 0xFFFF
                if chunk:
                    setcodes.add(chunk)
            race_val = _parse_int_or_hex(c.get("race"), 0) or 0
            for bit in range(30, 64):
                if (race_val >> bit) & 1:
                    race_bits.add(bit)

        mech_path = ws_dir / "mechanics.json"
        system_ids: set[int] = set()
        counters: set[int] = set()
        if mech_path.is_file():
            mech = json.loads(mech_path.read_text(encoding="utf-8"))
            if isinstance(mech, dict):
                for item in mech.get("custom_races") or []:
                    if isinstance(item, dict):
                        b = _parse_int_or_hex(item.get("bit") or item.get("race_bit"))
                        if b is not None and 0 <= b <= 63:
                            race_bits.add(b)
                        sid = _parse_int_or_hex(item.get("system_id"))
                        if sid is not None and sid >= 0:
                            system_ids.add(sid)
                for item in mech.get("custom_setcodes") or []:
                    if isinstance(item, dict):
                        v = _parse_int_or_hex(
                            item.get("setcode") or item.get("value") or item.get("id")
                        )
                        if v is not None and v > 0:
                            setcodes.add(v)
                for item in mech.get("custom_counters") or []:
                    if isinstance(item, dict):
                        v = _parse_int_or_hex(
                            item.get("counter") or item.get("value") or item.get("id")
                        )
                        if v is not None and v >= 0:
                            counters.add(v)

        return {
            "creator_id": cid,
            "pack_id": pid,
            "pack_key": pack_key(cid, pid),
            "passcodes": passcodes,
            "setcodes": sorted(setcodes),
            "race_bits": sorted(race_bits),
            "system_ids": sorted(system_ids),
            "counters": sorted(counters),
        }

    def _build_block_registry(self, extra_pack_dirs: list[Path] | None = None) -> BlockRegistry:
        pack_dirs: list[Path] = []
        subs_root = self.profile / PACKS_DIR_REL
        if subs_root.is_dir():
            for child in sorted(subs_root.iterdir()):
                if child.is_dir() and not child.name.startswith("."):
                    pack_dirs.append(child)
        if self.workspace_root.is_dir():
            for child in sorted(self.workspace_root.iterdir()):
                if child.is_dir() and not child.name.startswith("."):
                    pack_dirs.append(child)
        if extra_pack_dirs:
            for p in extra_pack_dirs:
                if p not in pack_dirs:
                    pack_dirs.append(p)
        return BlockRegistry(pack_dirs=pack_dirs, include_defaults=True)

    def _find_card_art_path(self, pics_dir: Path, passcode: int) -> Path | None:
        for ext in _ART_SUFFIXES:
            cand = pics_dir / f"{passcode}{ext}"
            if cand.is_file():
                return cand
        return None

    def _existing_workspace_creator_blocks(self, creator_id: str) -> set[int]:
        used: set[int] = set()
        if not self.workspace_root.is_dir():
            return used
        for child in self.workspace_root.iterdir():
            mpath = child / "manifest.json"
            if not mpath.is_file():
                continue
            try:
                loaded = json.loads(mpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(loaded, dict):
                continue
            if loaded.get("creator_id") == creator_id:
                continue
            pb = loaded.get("passcode_block")
            if isinstance(pb, dict) and isinstance(pb.get("block_index"), int):
                used.add(int(pb["block_index"]))
        return used

    def workspace_init(
        self,
        creator_id: str | None = None,
        pack_id: str = "",
        *,
        display_name: str | None = None,
        pack_version: str = "1.0.0",
        source_url: str = "",
        art_privacy: str = "public",
        art_fallback_mode: str = "procedural",
    ) -> dict[str, Any]:
        raw_creator = "" if creator_id is None else str(creator_id).strip()
        pid = normalize_id(pack_id)
        creator_anchor = ""
        creator_handle = ""
        identity_locked = False
        if not raw_creator:
            ident = self.get_creator_identity()
            cid = normalize_id(str(ident.get("creator_id") or ""))
            creator_anchor = str(ident.get("creator_anchor") or "")
            creator_handle = str(ident.get("creator_handle") or "")
            identity_locked = bool(ident.get("verified"))
        else:
            cid = normalize_id(raw_creator)
            pre_errs = validate_id(cid, "creator_id") + validate_id(pid, "pack_id")
            if pre_errs:
                raise ValueError("; ".join(pre_errs))
            if (
                "get_creator_identity" in self.__dict__
                or resolve_github_token(profile_dir=self.profile, use_gh_cli=True)
            ):
                ident = self.get_creator_identity()
                if ident.get("verified") and normalize_id(str(ident.get("creator_id") or "")) == cid:
                    creator_anchor = str(ident.get("creator_anchor") or "")
                    creator_handle = str(ident.get("creator_handle") or "")
                    identity_locked = True

        errs = validate_id(cid, "creator_id") + validate_id(pid, "pack_id")
        if errs:
            raise ValueError("; ".join(errs))
        if art_privacy not in ART_PRIVACY_MODES:
            raise ValueError(f"art_privacy must be one of {ART_PRIVACY_MODES}, got {art_privacy!r}")
        if art_fallback_mode not in ART_FALLBACK_MODES:
            raise ValueError(
                f"art_fallback_mode must be one of {ART_FALLBACK_MODES}, got {art_fallback_mode!r}"
            )

        ws_dir = (self.workspace_root / pack_dir_name(cid, pid)).resolve()
        if not ws_dir.is_relative_to(self.workspace_root.resolve()):
            raise ValueError("Unsafe workspace path")

        for sub in ("blocks", "scripts", "pics", "lflists"):
            (ws_dir / sub).mkdir(parents=True, exist_ok=True)

        existing_blocks = self._existing_workspace_creator_blocks(cid)
        passcode_block = derive_creator_passcode_block(cid, existing_blocks=existing_blocks)
        setcode_block = derive_creator_setcode_block(cid)
        counter_block = derive_creator_counter_block(cid)

        manifest_path = ws_dir / "manifest.json"
        if manifest_path.is_file():
            manifest = self._load_manifest(ws_dir)
            if display_name:
                manifest["display_name"] = display_name
            if pack_version:
                manifest["pack_version"] = pack_version
            if source_url:
                manifest["source_url"] = source_url
            manifest["art_privacy"] = art_privacy
            manifest["art_fallback_mode"] = art_fallback_mode
            if creator_anchor and not manifest.get("creator_anchor"):
                manifest["creator_anchor"] = creator_anchor
            else:
                manifest.setdefault("creator_anchor", creator_anchor)
            if creator_handle and not manifest.get("creator_handle"):
                manifest["creator_handle"] = creator_handle
            else:
                manifest.setdefault("creator_handle", creator_handle)
            if identity_locked:
                manifest["identity_locked"] = True
            else:
                manifest.setdefault("identity_locked", identity_locked)
            manifest.setdefault("moved_to", "")
            manifest.setdefault("passcode_block", passcode_block)
            manifest.setdefault("setcode_block", setcode_block)
            manifest.setdefault("counter_block", counter_block)
        else:
            now = _utc_now_iso()
            manifest = {
                "schema_version": 2,
                "creator_id": cid,
                "creator_anchor": creator_anchor,
                "creator_handle": creator_handle,
                "identity_locked": identity_locked,
                "moved_to": "",
                "pack_id": pid,
                "pack_key": pack_key(cid, pid),
                "display_name": display_name or pid,
                "pack_version": pack_version,
                "source_url": source_url,
                "art_privacy": art_privacy,
                "art_fallback_mode": art_fallback_mode,
                "creator": {
                    "creator_id": cid,
                    "display_name": display_name or cid,
                    "pack_id": pid,
                    "pack_version": pack_version,
                    "source_url": source_url,
                },
                "passcode_block": passcode_block,
                "setcode_block": setcode_block,
                "counter_block": counter_block,
                "cards": [],
                "created_at": now,
                "updated_at": now,
            }
        self._save_manifest(ws_dir, manifest)

        mech_path = ws_dir / "mechanics.json"
        if not mech_path.is_file():
            _atomic_write_json(mech_path, _default_mechanics(cid, pid))

        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "creator_id": cid,
            "creator_anchor": str(manifest.get("creator_anchor") or ""),
            "creator_handle": str(manifest.get("creator_handle") or ""),
            "identity_locked": bool(manifest.get("identity_locked", False)),
            "moved_to": str(manifest.get("moved_to") or ""),
            "pack_id": pid,
            "workspace_dir": str(ws_dir),
            "passcode_block": manifest["passcode_block"],
            "setcode_block": manifest["setcode_block"],
            "counter_block": manifest["counter_block"],
            "manifest": manifest,
        }

    def workspace_list(self) -> dict[str, Any]:
        packs: list[dict[str, Any]] = []
        if self.workspace_root.is_dir():
            for child in sorted(self.workspace_root.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                mpath = child / "manifest.json"
                if not mpath.is_file():
                    continue
                try:
                    manifest = self._load_manifest(child)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                cid = str(manifest.get("creator_id") or "")
                pid = str(manifest.get("pack_id") or "")
                packs.append(
                    {
                        "pack_key": pack_key(cid, pid),
                        "creator_id": cid,
                        "creator_anchor": str(manifest.get("creator_anchor") or ""),
                        "creator_handle": str(manifest.get("creator_handle") or ""),
                        "identity_locked": bool(manifest.get("identity_locked", False)),
                        "moved_to": str(manifest.get("moved_to") or ""),
                        "source_url": str(manifest.get("source_url") or ""),
                        "pack_id": pid,
                        "display_name": str(manifest.get("display_name") or pid),
                        "pack_version": str(manifest.get("pack_version") or "1.0.0"),
                        "card_count": len(manifest.get("cards") or []),
                        "passcode_block": manifest.get("passcode_block"),
                        "workspace_dir": str(child),
                        "updated_at": manifest.get("updated_at"),
                    }
                )
        return {
            "ok": True,
            "workspace_root": str(self.workspace_root),
            "count": len(packs),
            "packs": packs,
        }

    def workspace_info(self, pack_ref: str) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        mech_path = ws_dir / "mechanics.json"
        mechanics = (
            json.loads(mech_path.read_text(encoding="utf-8"))
            if mech_path.is_file()
            else _default_mechanics(manifest["creator_id"], manifest["pack_id"])
        )
        reg = self._build_block_registry([ws_dir])
        ws_blocks = [
            _block_to_api_dict(b)
            for b in reg.list_blocks(source_pack=manifest["pack_id"])
        ]
        cards_res = self.list_cards(pack_ref)
        return {
            "ok": True,
            "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
            "creator_id": str(manifest["creator_id"]),
            "creator_anchor": str(manifest.get("creator_anchor") or ""),
            "creator_handle": str(manifest.get("creator_handle") or ""),
            "identity_locked": bool(manifest.get("identity_locked", False)),
            "moved_to": str(manifest.get("moved_to") or ""),
            "workspace_dir": str(ws_dir),
            "manifest": manifest,
            "mechanics": mechanics,
            "blocks": ws_blocks,
            "cards": cards_res["cards"],
        }

    def workspace_set_moved_to(self, pack_ref: str, moved_to_url: str = "") -> dict[str, Any]:
        """Set or clear the moved_to migration URL in a workspace pack's manifest.json."""
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cleaned = str(moved_to_url or "").strip()
        if cleaned:
            parsed = urllib.parse.urlparse(cleaned)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
                raise ValueError(
                    f"moved_to must be a valid http:// or https:// URL (or empty to clear), got {moved_to_url!r}"
                )
        manifest["moved_to"] = cleaned
        self._save_manifest(ws_dir, manifest)
        return {
            "ok": True,
            "pack_key": pack_key(str(manifest["creator_id"]), str(manifest["pack_id"])),
            "moved_to": cleaned,
            "manifest": manifest,
        }

    def _next_free_passcode(self, manifest: dict[str, Any]) -> int:
        pb = manifest.get("passcode_block")
        if not isinstance(pb, dict) or "start" not in pb or "end" not in pb:
            pb = derive_creator_passcode_block(str(manifest["creator_id"]))
            manifest["passcode_block"] = pb
        start = int(pb["start"])
        end = int(pb["end"])
        used = {int(c["passcode"]) for c in manifest.get("cards", []) if "passcode" in c}
        for code in range(start, end + 1):
            if code not in used:
                return code
        raise RuntimeError(
            f"All 1,000 passcodes in block {start}..{end} are exhausted for {manifest.get('creator_id')}"
        )

    def _sync_card_script(
        self,
        ws_dir: Path,
        card: dict[str, Any],
        *,
        lua_source: str | None = None,
    ) -> dict[str, Any]:
        passcode = int(card["passcode"])
        script_path = ws_dir / "scripts" / f"c{passcode}.lua"
        derived_blocks: list[dict[str, Any]] = []
        reg = self._build_block_registry([ws_dir])

        if lua_source is not None:
            _atomic_write_text(script_path, lua_source)
        elif isinstance(card.get("visual_program"), dict):
            prog = dict(card["visual_program"])
            prog.setdefault("version", 1)
            prog["passcode"] = passcode
            prog.setdefault("name", card["name"])
            compiled_lua, derived_blocks = compile_program_to_lua(prog, block_registry=reg)
            card["visual_program"] = prog
            _atomic_write_text(script_path, compiled_lua)
        elif not script_path.is_file():
            stub = (
                f"-- {card['name']} ({passcode})\n"
                "local s,id=GetID()\n"
                "function s.initial_effect(c)\nend\n"
            )
            _atomic_write_text(script_path, stub)

        return {
            "script_path": str(script_path),
            "derived_blocks": derived_blocks,
        }

    def _enrich_card(self, ws_dir: Path, card: dict[str, Any]) -> dict[str, Any]:
        code = int(card["passcode"])
        script_path = ws_dir / "scripts" / f"c{code}.lua"
        art_path = self._find_card_art_path(ws_dir / "pics", code)
        out = dict(card)
        out["has_script"] = script_path.is_file()
        out["script_path"] = str(script_path) if script_path.is_file() else None
        out["has_art"] = art_path is not None
        out["art_path"] = str(art_path) if art_path is not None else None
        return out

    def list_cards(self, pack_ref: str) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cards = [
            self._enrich_card(ws_dir, c)
            for c in sorted(manifest.get("cards", []), key=lambda item: int(item["passcode"]))
        ]
        return {
            "ok": True,
            "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
            "count": len(cards),
            "cards": cards,
        }

    def get_card(self, pack_ref: str, passcode: int | str) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        code = _parse_int_or_hex(passcode)
        if code is None or code <= 0:
            raise ValueError(f"Invalid passcode: {passcode!r}")
        for card in manifest.get("cards", []):
            if int(card["passcode"]) == code:
                enriched = self._enrich_card(ws_dir, card)
                script_path = ws_dir / "scripts" / f"c{code}.lua"
                enriched["lua_source"] = (
                    script_path.read_text(encoding="utf-8") if script_path.is_file() else ""
                )
                return {
                    "ok": True,
                    "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
                    "card": enriched,
                }
        raise KeyError(f"Card {code} not found in workspace {pack_ref}")

    def create_card(
        self,
        pack_ref: str,
        card_data: dict[str, Any],
        *,
        lua_source: str | None = None,
    ) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])
        source_url = str(manifest.get("source_url") or "")

        raw_code = _parse_int_or_hex(
            card_data.get("passcode") if card_data.get("passcode") is not None else card_data.get("id")
        )
        if raw_code is None or raw_code <= 0:
            passcode = self._next_free_passcode(manifest)
        else:
            passcode = raw_code

        existing_codes = {int(c["passcode"]) for c in manifest.get("cards", [])}
        if passcode in existing_codes:
            raise ValueError(f"Card with passcode {passcode} already exists in {pack_key(cid, pid)}")

        card = _normalize_card_payload(
            card_data,
            passcode=passcode,
            creator_id=cid,
            pack_id=pid,
            source_url=source_url,
        )
        script_info = self._sync_card_script(ws_dir, card, lua_source=lua_source)
        manifest["cards"].append(card)
        manifest["cards"].sort(key=lambda c: int(c["passcode"]))
        self._save_manifest(ws_dir, manifest)

        enriched = self._enrich_card(ws_dir, card)
        enriched["lua_source"] = Path(script_info["script_path"]).read_text(encoding="utf-8")
        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "passcode": passcode,
            "card": enriched,
            "derived_blocks": script_info["derived_blocks"],
        }

    def update_card(
        self,
        pack_ref: str,
        passcode: int | str,
        updates: dict[str, Any],
        *,
        lua_source: str | None = None,
    ) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])
        source_url = str(manifest.get("source_url") or "")
        code = _parse_int_or_hex(passcode)
        if code is None or code <= 0:
            raise ValueError(f"Invalid passcode: {passcode!r}")

        cards = manifest.get("cards", [])
        target_idx = next(
            (i for i, c in enumerate(cards) if int(c["passcode"]) == code),
            None,
        )
        if target_idx is None:
            raise KeyError(f"Card {code} not found in workspace {pack_key(cid, pid)}")

        merged = dict(cards[target_idx])
        merged.update({k: v for k, v in updates.items() if k != "passcode"})
        card = _normalize_card_payload(
            merged,
            passcode=code,
            creator_id=cid,
            pack_id=pid,
            source_url=source_url,
        )

        eff_lua = lua_source
        if eff_lua is None and isinstance(updates.get("lua_source"), str):
            eff_lua = updates["lua_source"]

        script_info = self._sync_card_script(ws_dir, card, lua_source=eff_lua)
        cards[target_idx] = card
        self._save_manifest(ws_dir, manifest)

        enriched = self._enrich_card(ws_dir, card)
        enriched["lua_source"] = Path(script_info["script_path"]).read_text(encoding="utf-8")
        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "passcode": code,
            "card": enriched,
            "derived_blocks": script_info["derived_blocks"],
        }

    def delete_card(self, pack_ref: str, passcode: int | str) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        code = _parse_int_or_hex(passcode)
        if code is None or code <= 0:
            raise ValueError(f"Invalid passcode: {passcode!r}")

        cards = manifest.get("cards", [])
        remaining = [c for c in cards if int(c["passcode"]) != code]
        if len(remaining) == len(cards):
            raise KeyError(f"Card {code} not found in workspace {pack_ref}")

        manifest["cards"] = remaining
        self._save_manifest(ws_dir, manifest)

        removed_files: list[str] = []
        script_path = ws_dir / "scripts" / f"c{code}.lua"
        if script_path.is_file():
            script_path.unlink()
            removed_files.append(str(script_path))
        for ext in _ART_SUFFIXES:
            art_path = ws_dir / "pics" / f"{code}{ext}"
            if art_path.is_file():
                art_path.unlink()
                removed_files.append(str(art_path))

        return {
            "ok": True,
            "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
            "deleted_passcode": code,
            "removed_files": removed_files,
        }

    def import_art(
        self,
        pack_ref: str,
        passcode: int | str,
        *,
        src_path: str | Path | None = None,
        image_bytes: bytes | None = None,
        image_base64: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        code = _parse_int_or_hex(passcode)
        if code is None or code <= 0:
            raise ValueError(f"Invalid passcode: {passcode!r}")

        payload: bytes
        suffix = ".png"
        if src_path is not None:
            safe_src = ensure_safe_profile(src_path)
            if not safe_src.is_file():
                raise FileNotFoundError(f"Artwork source file not found: {safe_src}")
            ext = safe_src.suffix.lower()
            if ext not in _ART_SUFFIXES:
                raise ValueError(f"Artwork must be PNG or JPG, got {ext!r}")
            suffix = ".jpg" if ext == ".jpeg" else ext
            payload = safe_src.read_bytes()
        elif image_bytes is not None:
            payload = bytes(image_bytes)
            if filename:
                ext = Path(filename).suffix.lower()
                if ext in _ART_SUFFIXES:
                    suffix = ".jpg" if ext == ".jpeg" else ext
        elif image_base64 is not None:
            b64_text = image_base64.strip()
            if b64_text.startswith("data:") and "," in b64_text:
                header, _, b64_text = b64_text.partition(",")
                if "jpeg" in header or "jpg" in header:
                    suffix = ".jpg"
            payload = base64.b64decode(b64_text, validate=True)
            if filename:
                ext = Path(filename).suffix.lower()
                if ext in _ART_SUFFIXES:
                    suffix = ".jpg" if ext == ".jpeg" else ext
        else:
            raise ValueError("Provide src_path, image_bytes, or image_base64")

        if not payload:
            raise ValueError("Artwork payload is empty")
        if payload[:8] == b"\x89PNG\r\n\x1a\n":
            suffix = ".png"
        elif payload[:3] == b"\xff\xd8\xff":
            suffix = ".jpg"
        else:
            raise ValueError("Artwork payload is neither a valid PNG nor JPEG image")

        pics_dir = ws_dir / "pics"
        pics_dir.mkdir(parents=True, exist_ok=True)
        for ext in _ART_SUFFIXES:
            old = pics_dir / f"{code}{ext}"
            if old.is_file():
                old.unlink()

        dest = pics_dir / f"{code}{suffix}"
        _atomic_write_bytes(dest, payload)
        return {
            "ok": True,
            "pack_key": pack_ref,
            "passcode": code,
            "art_path": str(dest),
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }

    def render_fallback(self, pack_ref: str, passcode: int | str) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        card_info = self.get_card(pack_ref, passcode)
        card = dict(card_info["card"])
        code = int(card["passcode"])

        pics_dir = ws_dir / "pics"
        pics_dir.mkdir(parents=True, exist_ok=True)
        for ext in (".jpg", ".jpeg"):
            stale = pics_dir / f"{code}{ext}"
            if stale.is_file():
                stale.unlink()

        out_path = pics_dir / f"{code}.png"
        png_bytes = render_procedural_card_png(card, out_path=out_path)
        return {
            "ok": True,
            "pack_key": card_info["pack_key"],
            "passcode": code,
            "art_path": str(out_path),
            "size_bytes": len(png_bytes),
            "sha256": hashlib.sha256(png_bytes).hexdigest(),
        }

    def verify_card(
        self,
        pack_ref: str | None = None,
        passcode: int | str | None = None,
        *,
        card_data: dict[str, Any] | None = None,
        lua_source: str | None = None,
        visual_program: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        extra_scripts: dict[str, str] = {}
        extra_strings = ""
        ws_dir: Path | None = None

        if pack_ref:
            ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
            scripts_dir = ws_dir / "scripts"
            if scripts_dir.is_dir():
                for sfile in sorted(scripts_dir.glob("*.lua")):
                    if not re.fullmatch(r"c\d+\.lua", sfile.name):
                        extra_scripts[sfile.name] = sfile.read_text(encoding="utf-8")
            mech_path = ws_dir / "mechanics.json"
            if mech_path.is_file():
                extra_strings = _build_workspace_strings_text(
                    json.loads(mech_path.read_text(encoding="utf-8"))
                )

        resolved_card: dict[str, Any]
        if card_data is not None:
            resolved_card = dict(card_data)
            if passcode is not None and "passcode" not in resolved_card:
                resolved_card["passcode"] = _parse_int_or_hex(passcode, 990999001)
        elif pack_ref and passcode is not None:
            resolved_card = dict(self.get_card(pack_ref, passcode)["card"])
        else:
            raise ValueError("Provide either (pack_ref, passcode) or card_data")

        code = _parse_int_or_hex(
            resolved_card.get("passcode") or resolved_card.get("id") or passcode,
            990999001,
        )
        resolved_card["passcode"] = code

        eff_lua = lua_source
        prog_obj = visual_program if visual_program is not None else resolved_card.get("visual_program")
        if eff_lua is None and isinstance(prog_obj, dict):
            reg = self._build_block_registry([ws_dir] if ws_dir else None)
            prog_copy = dict(prog_obj)
            prog_copy.setdefault("version", 1)
            prog_copy["passcode"] = code
            prog_copy.setdefault("name", str(resolved_card.get("name") or f"Card {code}"))
            eff_lua, _ = compile_program_to_lua(prog_copy, block_registry=reg)
        if eff_lua is None and ws_dir is not None and code is not None:
            spath = ws_dir / "scripts" / f"c{code}.lua"
            if spath.is_file():
                eff_lua = spath.read_text(encoding="utf-8")
        if eff_lua is None:
            eff_lua = str(resolved_card.get("lua_source") or "")
        if not eff_lua.strip():
            eff_lua = (
                f"-- {resolved_card.get('name', 'Card')} ({code})\n"
                "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n"
            )

        res = verify_card_in_engine(
            resolved_card,
            eff_lua,
            vendor_dir=self.vendor_dir,
            extra_scripts=extra_scripts or None,
            extra_strings=extra_strings,
        )
        return {
            **res,
            "passcode": code,
            "pack_key": pack_ref,
            "lua_source": eff_lua,
        }

    def build_workspace_pack(
        self,
        pack_ref: str,
        *,
        out_dir: Path | str | None = None,
        stage_dir_out: Path | None = None,
        pack_version: str | None = None,
        art_privacy: str | None = None,
    ) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])
        eff_version = pack_version or str(manifest.get("pack_version") or "1.0.0")
        eff_privacy = art_privacy or str(manifest.get("art_privacy") or "public")
        eff_fallback = str(manifest.get("art_fallback_mode") or "procedural")

        # Ensure scripts & optional fallback artwork exist for all cards in workspace
        for card in manifest.get("cards", []):
            self._sync_card_script(ws_dir, card)
            code = int(card["passcode"])
            if eff_fallback == "procedural" and self._find_card_art_path(ws_dir / "pics", code) is None:
                render_procedural_card_png(card, out_path=ws_dir / "pics" / f"{code}.png")
        self._save_manifest(ws_dir, manifest)

        build_stage = (
            stage_dir_out
            if stage_dir_out is not None
            else (ws_dir / "build_pack")
        )
        if build_stage.exists():
            shutil.rmtree(build_stage)
        build_stage.mkdir(parents=True, exist_ok=True)

        cdb_path = build_stage / f"{pid}.cdb"
        cdb_sha = build_cdb.build_cdb(manifest, cdb_path)

        mech_path = ws_dir / "mechanics.json"
        mechanics = (
            json.loads(mech_path.read_text(encoding="utf-8"))
            if mech_path.is_file()
            else _default_mechanics(cid, pid)
        )
        _atomic_write_json(build_stage / "mechanics.json", mechanics)

        strings_text = _build_workspace_strings_text(mechanics)
        if strings_text:
            _atomic_write_text(build_stage / "strings.conf", strings_text)

        lflist_dir = build_stage / "lflists"
        lflist_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            lflist_dir / f"{pid}.lflist.conf",
            _build_workspace_lflist_text(manifest),
        )

        # Copy Lua scripts into standard EDOPro `script/` layout
        dst_script_dir = build_stage / "script"
        dst_script_dir.mkdir(parents=True, exist_ok=True)
        src_scripts_dir = ws_dir / "scripts"
        if src_scripts_dir.is_dir():
            for lua_file in sorted(src_scripts_dir.glob("*.lua")):
                shutil.copy2(lua_file, dst_script_dir / lua_file.name)

        # Copy any helper modules referenced by used blocks
        reg = self._build_block_registry([ws_dir])
        for card in manifest.get("cards", []):
            prog = card.get("visual_program")
            if isinstance(prog, dict):
                for hmod in prog.get("helpers") or []:
                    target_h = dst_script_dir / str(hmod)
                    if not target_h.is_file():
                        for search in (ROES_ROOT / "scripts", ws_dir / "scripts"):
                            cand = search / str(hmod)
                            if cand.is_file():
                                shutil.copy2(cand, target_h)
                                break

        # Copy blocks/*.block.json
        src_blocks_dir = ws_dir / "blocks"
        if src_blocks_dir.is_dir():
            blk_files = sorted(src_blocks_dir.glob("*.block.json"))
            if blk_files:
                dst_blocks = build_stage / "blocks"
                dst_blocks.mkdir(parents=True, exist_ok=True)
                for bf in blk_files:
                    shutil.copy2(bf, dst_blocks / bf.name)

        # Copy pics/*
        dst_pics = build_stage / "pics"
        dst_pics.mkdir(parents=True, exist_ok=True)
        src_pics = ws_dir / "pics"
        if src_pics.is_dir():
            for pf in sorted(src_pics.iterdir()):
                if pf.is_file() and pf.suffix.lower() in _ART_SUFFIXES:
                    shutil.copy2(pf, dst_pics / pf.name)

        dist_dir = Path(out_dir).resolve() if out_dir is not None else (ws_dir / "dist")
        key_dir = self._key_dir()
        raw_pinned_deps = manifest.get("pinned_dependencies")
        pinned_deps = raw_pinned_deps if isinstance(raw_pinned_deps, list) and raw_pinned_deps else None
        raw_desc = manifest.get("description")
        bundle = build_publishable_bundle(
            build_stage,
            creator_id=cid,
            pack_id=pid,
            out_dir=dist_dir,
            key_dir=key_dir,
            pack_version=eff_version,
            display_name=str(manifest.get("display_name") or pid),
            source_url=str(manifest.get("source_url") or "") or None,
            art_privacy=eff_privacy,
            art_fallback_mode=eff_fallback,
            mechanics=mechanics,
            pinned_dependencies=pinned_deps,
            description=str(raw_desc) if isinstance(raw_desc, str) and raw_desc else None,
            creator_anchor=str(manifest.get("creator_anchor") or "") or None,
            creator_handle=str(manifest.get("creator_handle") or "") or None,
            moved_to=str(manifest.get("moved_to") or "") or None,
        )
        # Write signed pack.json into build_stage so local sync_pack_from_source sees TOFU signature
        shutil.copy2(bundle["pack_json_path"], build_stage / "pack.json")

        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "workspace_dir": str(ws_dir),
            "build_dir": str(build_stage),
            "cdb_path": str(cdb_path),
            "cdb_sha256": cdb_sha,
            "card_count": len(manifest.get("cards", [])),
            "bundle": bundle,
        }

    def refresh_local(
        self, pack_ref: str, *, no_vendor_check: bool = False
    ) -> dict[str, Any]:
        build_res = self.build_workspace_pack(pack_ref)
        ws_dir = Path(build_res["workspace_dir"])
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])

        sync_res = sync_pack_from_source(
            self.profile,
            build_res["build_dir"],
            creator_id=cid,
            pack_id=pid,
            source_url=str(manifest.get("source_url") or "") or None,
            allow_unsigned=False,
            vendor_dir=self.vendor_dir,
            no_vendor_check=no_vendor_check,
        )
        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "build": {
                "build_dir": build_res["build_dir"],
                "cdb_path": build_res["cdb_path"],
                "cdb_sha256": build_res["cdb_sha256"],
                "card_count": build_res["card_count"],
                "public_key": build_res["bundle"]["public_key"],
            },
            "sync": sync_res,
        }

    # ------------------------------------------------------------------
    # Blocks, Visual Compiler / Parser, Mechanics
    # ------------------------------------------------------------------

    def blocks_list(
        self,
        *,
        category: str | None = None,
        source_pack: str | None = None,
        pack_ref: str | None = None,
    ) -> dict[str, Any]:
        extra_dirs: list[Path] = []
        if pack_ref:
            extra_dirs.append(self._workspace_dir_for(pack_ref, must_exist=True))
        reg = self._build_block_registry(extra_dirs or None)
        blocks = [_block_to_api_dict(b) for b in reg.list_blocks(category=category, source_pack=source_pack)]
        return {
            "ok": True,
            "count": len(blocks),
            "blocks": blocks,
        }

    def blocks_create(self, pack_ref: str, block_desc: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        desc = dict(block_desc)
        desc.setdefault("schema_version", BLOCK_SCHEMA_VERSION)
        desc.setdefault("inputs", [])
        desc.setdefault("branches", [])
        desc["source_pack"] = str(manifest["pack_id"])

        errors = validate_block_descriptor(desc)
        if errors:
            raise ValueError("; ".join(errors))

        block_id = str(desc["block_id"]).strip()
        blocks_dir = ws_dir / "blocks"
        blocks_dir.mkdir(parents=True, exist_ok=True)
        block_path = blocks_dir / f"{block_id}.block.json"
        _atomic_write_json(block_path, desc)

        helper_mod = desc.get("helper_module")
        helper_lua = desc.get("helper_lua")
        if isinstance(helper_mod, str) and helper_mod.strip() and isinstance(helper_lua, str):
            safe_mod = Path(helper_mod.strip()).name
            _atomic_write_text(ws_dir / "scripts" / safe_mod, helper_lua)

        reg = self._build_block_registry([ws_dir])
        blk = reg.register_descriptor(desc, source_pack=str(manifest["pack_id"]), helper_search_dirs=[ws_dir / "scripts"])
        return {
            "ok": True,
            "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
            "block_path": str(block_path),
            "block": _block_to_api_dict(blk),
        }

    def blocks_export(self, block_id: str, pack_ref: str | None = None) -> dict[str, Any]:
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        blk = reg.get(block_id)
        if blk is None:
            raise KeyError(f"Block not found: {block_id!r}")
        return {"ok": True, "block": _block_to_api_dict(blk)}

    def blocks_import(self, pack_ref: str, block_desc: dict[str, Any]) -> dict[str, Any]:
        return self.blocks_create(pack_ref, block_desc)

    def visual_to_lua(
        self,
        program: dict[str, Any],
        *,
        pack_ref: str | None = None,
    ) -> dict[str, Any]:
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        lua_source, derived_blocks = compile_program_to_lua(program, block_registry=reg)
        return {
            "ok": True,
            "lua": lua_source,
            "derived_blocks": derived_blocks,
            "syntax_errors": validate_lua_syntax(lua_source),
        }

    def visual_from_lua(
        self,
        lua_source: str,
        *,
        passcode: int = 0,
        name: str = "",
        pack_ref: str | None = None,
    ) -> dict[str, Any]:
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        program = parse_lua_to_program(
            lua_source,
            passcode=int(passcode or 0),
            name=name,
            block_registry=reg,
        )
        return {
            "ok": True,
            "program": program,
            "syntax_errors": validate_lua_syntax(lua_source),
        }

    def visual_roundtrip(
        self,
        *,
        program: dict[str, Any] | None = None,
        lua_source: str | None = None,
        passcode: int = 0,
        name: str = "",
        pack_ref: str | None = None,
    ) -> dict[str, Any]:
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        if program is not None:
            lua_out, derived_blocks = compile_program_to_lua(program, block_registry=reg)
            parsed = parse_lua_to_program(
                lua_out,
                passcode=int(program.get("passcode") or passcode or 0),
                name=str(program.get("name") or name),
                block_registry=reg,
            )
            return {
                "ok": True,
                "lua": lua_out,
                "program": parsed,
                "derived_blocks": derived_blocks,
                "syntax_errors": validate_lua_syntax(lua_out),
            }
        if lua_source is not None:
            parsed = parse_lua_to_program(
                lua_source, passcode=int(passcode or 0), name=name, block_registry=reg
            )
            lua_out, derived_blocks = compile_program_to_lua(parsed, block_registry=reg)
            return {
                "ok": True,
                "lua": lua_out,
                "program": parsed,
                "derived_blocks": derived_blocks,
                "syntax_errors": validate_lua_syntax(lua_out),
            }
        raise ValueError("Provide either program or lua_source")

    @staticmethod
    def _call_psct_fn(fn: Any, primary_arg: Any, candidate_kwargs: dict[str, Any]) -> Any:
        sig = inspect.signature(fn)
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        filtered = {
            k: v
            for k, v in candidate_kwargs.items()
            if v is not None and (accepts_var_kw or k in sig.parameters)
        }
        return fn(primary_arg, **filtered)

    def visual_to_psct(
        self,
        program: dict[str, Any],
        *,
        pack_ref: str | None = None,
        card: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            from studio.compiler import psct_translator
        except ImportError as exc:
            raise NotImplementedError(
                "PSCT translator (studio.compiler.psct_translator) is not installed yet"
            ) from exc
        fn = getattr(psct_translator, "blocks_to_psct", None)
        if not callable(fn):
            raise NotImplementedError("psct_translator.blocks_to_psct is not available yet")
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        result = self._call_psct_fn(
            fn,
            program,
            {"block_registry": reg, "registry": reg, "card": card, "card_data": card},
        )
        if isinstance(result, str):
            return {"ok": True, "psct": result, "psct_text": result, "text": result}
        if isinstance(result, dict):
            out = {"ok": True, **result}
            psct_val = out.get("psct") or out.get("psct_text") or out.get("text") or ""
            out.setdefault("psct", psct_val)
            out.setdefault("psct_text", psct_val)
            return out
        return {"ok": True, "psct": str(result), "psct_text": str(result)}

    def visual_from_psct(
        self,
        psct_text: str,
        *,
        passcode: int = 0,
        name: str = "",
        card_type_hint: str = "Monster",
        pack_ref: str | None = None,
        card: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            from studio.compiler import psct_translator
        except ImportError as exc:
            raise NotImplementedError(
                "PSCT translator (studio.compiler.psct_translator) is not installed yet"
            ) from exc
        fn = getattr(psct_translator, "psct_to_blocks", None)
        if not callable(fn):
            raise NotImplementedError("psct_translator.psct_to_blocks is not available yet")
        extra = [self._workspace_dir_for(pack_ref, must_exist=True)] if pack_ref else None
        reg = self._build_block_registry(extra)
        result = self._call_psct_fn(
            fn,
            psct_text,
            {
                "block_registry": reg,
                "registry": reg,
                "passcode": int(passcode or 0),
                "name": name,
                "card_type_hint": card_type_hint,
                "card": card,
                "card_data": card,
            },
        )
        if isinstance(result, dict):
            if "program" in result:
                return {"ok": True, **result}
            return {"ok": True, "program": result}
        raise ValueError(f"Unexpected psct_to_blocks return type: {type(result).__name__}")

    def mechanics_list(self, pack_ref: str | None = None) -> dict[str, Any]:
        if pack_ref:
            ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
            manifest = self._load_manifest(ws_dir)
            mech_path = ws_dir / "mechanics.json"
            mech = (
                json.loads(mech_path.read_text(encoding="utf-8"))
                if mech_path.is_file()
                else _default_mechanics(manifest["creator_id"], manifest["pack_id"])
            )
            return {
                "ok": True,
                "pack_key": pack_key(manifest["creator_id"], manifest["pack_id"]),
                "mechanics": mech,
            }

        items: dict[str, Any] = {}
        roes_mech = ROES_ROOT / "mechanics.json"
        if roes_mech.is_file():
            items["lucas-buckley/roes"] = json.loads(roes_mech.read_text(encoding="utf-8"))

        state = load_state(self.profile)
        for key, sub in (state.get("subscriptions") or {}).items():
            pdir = self.profile / str(sub.get("repo_path", "")).lstrip("./")
            mpath = pdir / "mechanics.json"
            if mpath.is_file():
                items[key] = json.loads(mpath.read_text(encoding="utf-8"))

        if self.workspace_root.is_dir():
            for child in sorted(self.workspace_root.iterdir()):
                mpath = child / "mechanics.json"
                man_path = child / "manifest.json"
                if mpath.is_file() and man_path.is_file():
                    man = json.loads(man_path.read_text(encoding="utf-8"))
                    key = pack_key(man["creator_id"], man["pack_id"])
                    items[f"workspace:{key}"] = json.loads(mpath.read_text(encoding="utf-8"))

        return {"ok": True, "count": len(items), "mechanics_by_pack": items}

    def mechanics_save(self, pack_ref: str, mechanics_data: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])

        if not isinstance(mechanics_data, dict):
            raise ValueError("mechanics_data must be a JSON object")

        payload = _default_mechanics(cid, pid)
        payload.update(mechanics_data)
        payload["schema_version"] = MECHANICS_SCHEMA_VERSION
        payload["creator_id"] = cid
        payload["pack_id"] = pid
        for field in (
            "custom_types",
            "custom_races",
            "custom_counters",
            "custom_setcodes",
            "keywords",
        ):
            if payload.get(field) is None:
                payload[field] = []

        errors = validate_mechanics_descriptor(payload)
        if errors:
            raise ValueError("; ".join(errors))

        mech_path = ws_dir / "mechanics.json"
        _atomic_write_json(mech_path, payload)
        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "mechanics_path": str(mech_path),
            "mechanics": payload,
        }

    # ------------------------------------------------------------------
    # Publishing & GitHub Device Flow Auth
    # ------------------------------------------------------------------

    def publish_auth_status(self, *, check_remote: bool = False) -> dict[str, Any]:
        settings = get_settings(self.profile)["settings"]
        caps = get_auth_capabilities(profile_dir=self.profile, settings=settings)
        tok = resolve_github_token(profile_dir=self.profile, use_gh_cli=True)
        user = caps.get("active_auth", {}).get("user")
        remote_error = None
        if tok and check_remote:
            try:
                user = get_authenticated_user(tok)
            except GitHubAuthError as exc:
                remote_error = str(exc)
        return {
            "ok": True,
            "authenticated": bool(tok),
            "user": user,
            "remote_error": remote_error,
            **caps,
        }

    def publish_auth_start(
        self,
        *,
        client_id: str | None = None,
        scopes: str = "repo",
        auth_mode: str = AUTH_MODE_OAUTH_APP,
    ) -> dict[str, Any]:
        settings = get_settings(self.profile)["settings"]
        flow = start_device_flow(
            client_id=client_id,
            scopes=scopes,
            auth_mode=auth_mode,
            settings=settings,
        )
        return {"ok": True, **flow}

    def publish_auth_poll(
        self,
        device_code: str,
        *,
        client_id: str | None = None,
        auth_mode: str = AUTH_MODE_OAUTH_APP,
    ) -> dict[str, Any]:
        settings = get_settings(self.profile)["settings"]
        res = poll_device_flow(
            client_id,
            device_code,
            auth_mode=auth_mode,
            settings=settings,
        )
        out = dict(res)
        if res.get("status") == "authorized" and res.get("token"):
            location = save_github_token(
                res["token"],
                profile_dir=self.profile,
                auth_mode=res.get("auth_mode") or auth_mode,
                user=res.get("user"),
            )
            out.pop("token", None)
            out["authenticated"] = True
            out["token_store"] = location
        return {"ok": True, **out}

    def publish_auth_pat(
        self,
        token: str,
        *,
        validate: bool = True,
        granted_repos: list[str] | None = None,
    ) -> dict[str, Any]:
        res = save_pat_token(
            token,
            profile_dir=self.profile,
            validate=validate,
            granted_repos=granted_repos,
        )
        return {"ok": True, **res}

    def publish_logout(self) -> dict[str, Any]:
        removed = clear_github_token(profile_dir=self.profile)
        return {"ok": True, "removed": removed}

    def creator_key_export(self, creator_id: str | None = None) -> dict[str, Any]:
        """Export an existing Ed25519 creator keypair from the profile key directory."""
        raw_cid = self.get_creator_identity()["creator_id"] if creator_id is None else creator_id
        cid = normalize_id(str(raw_cid or ""))
        record = export_creator_keypair(self._key_dir(), cid)
        return {"ok": True, **record, "keypair": record}

    def creator_key_import(
        self,
        creator_id: str | None = None,
        key_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and persist an imported Ed25519 creator keypair."""
        if not isinstance(key_data, dict):
            raise ValueError("key_data must be a JSON object")
        raw_cid = (
            key_data.get("creator_id") or self.get_creator_identity()["creator_id"]
            if creator_id is None
            else creator_id
        )
        cid = normalize_id(str(raw_cid or ""))
        record = import_creator_keypair(self._key_dir(), cid, key_data)
        return {
            "ok": True,
            "creator_id": record["creator_id"],
            "alg": record["alg"],
            "public_key": record["public_key"],
            "key_path": str(self._key_dir() / f"{record['creator_id']}.ed25519.json"),
        }

    def publish_pack(
        self,
        pack_ref: str,
        *,
        owner: str | None = None,
        repo_name: str | None = None,
        tag: str | None = None,
        pack_version: str | None = None,
        art_privacy: str | None = None,
        vault_repo: str | None = None,
        token: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        ws_dir = self._workspace_dir_for(pack_ref, must_exist=True)
        manifest = self._load_manifest(ws_dir)
        cid = str(manifest["creator_id"])
        pid = str(manifest["pack_id"])
        eff_version = pack_version or str(manifest.get("pack_version") or "1.0.0")
        eff_privacy = art_privacy or str(manifest.get("art_privacy") or "public")

        if dry_run:
            build_res = self.build_workspace_pack(
                pack_ref, pack_version=eff_version, art_privacy=eff_privacy
            )
            bundle = build_res["bundle"]
            return {
                "ok": True,
                "dry_run": True,
                "pack_key": pack_key(cid, pid),
                "public_key": bundle["public_key"],
                "bundle": bundle,
            }

        tok = resolve_github_token(profile_dir=self.profile, explicit_token=token, use_gh_cli=True)
        if not tok:
            raise GitHubAuthError(
                "No GitHub token available. Run publish auth-start / auth-poll or set GITHUB_TOKEN."
            )

        user: dict[str, Any] = {}
        eff_owner = owner
        if not eff_owner:
            user = get_authenticated_user(tok)
            eff_owner = str(user["login"])
        else:
            state = load_state(self.profile)
            gh_state = state.get("github_auth") if isinstance(state.get("github_auth"), dict) else {}
            cached_user = gh_state.get("user") if isinstance(gh_state.get("user"), dict) else None
            if cached_user and normalize_id(str(cached_user.get("login") or "")) == normalize_id(eff_owner):
                user = cached_user
            else:
                try:
                    cand_user = get_authenticated_user(tok)
                    if normalize_id(str(cand_user.get("login") or "")) == normalize_id(eff_owner):
                        user = cand_user
                except (GitHubAuthError, OSError, ValueError, TypeError):
                    user = {}

        verified_cid = normalize_id(eff_owner)
        uid = user.get("id")
        verified_anchor = f"github-id:{uid}" if uid else f"github:{verified_cid}"
        eff_repo = repo_name or DEFAULT_GITHUB_PACK_REPO
        canonical_repo_url = f"https://github.com/{eff_owner}/{eff_repo}"
        eff_tag = tag or f"pack-{pid}-v{eff_version}"

        key_dir = self._key_dir()
        manifest_dirty = False
        if cid.startswith("draft-") or (
            not manifest.get("identity_locked") and not manifest.get("creator_anchor")
        ):
            migrate_creator_keypair(key_dir, cid, verified_cid)
            manifest["creator_id"] = verified_cid
            manifest["pack_key"] = pack_key(verified_cid, pid)
            manifest["creator_anchor"] = verified_anchor
            manifest["creator_handle"] = verified_cid
            manifest["identity_locked"] = True
            eff_source_url = str(manifest.get("source_url") or "")
            if isinstance(manifest.get("creator"), dict):
                manifest["creator"]["creator_id"] = verified_cid
                manifest["creator"]["source_url"] = eff_source_url
            else:
                manifest["creator"] = {
                    "creator_id": verified_cid,
                    "display_name": str(manifest.get("display_name") or verified_cid),
                    "pack_id": pid,
                    "pack_version": eff_version,
                    "source_url": eff_source_url,
                }
            for card in manifest.get("cards") or []:
                if isinstance(card, dict):
                    if not isinstance(card.get("creator"), dict):
                        card["creator"] = {"pack_id": pid}
                    card["creator"]["creator_id"] = verified_cid
                    card["creator"]["source_url"] = eff_source_url or str(
                        card["creator"].get("source_url") or ""
                    )

            mech_path = ws_dir / "mechanics.json"
            if mech_path.is_file():
                try:
                    mech = json.loads(mech_path.read_text(encoding="utf-8"))
                    if isinstance(mech, dict) and mech.get("creator_id") != verified_cid:
                        mech["creator_id"] = verified_cid
                        _atomic_write_json(mech_path, mech)
                except (OSError, json.JSONDecodeError):
                    pass

            if cid != verified_cid:
                target_ws_dir = (self.workspace_root / pack_dir_name(verified_cid, pid)).resolve()
                if not target_ws_dir.is_relative_to(self.workspace_root.resolve()):
                    raise ValueError("Unsafe workspace path")
                if ws_dir != target_ws_dir and not target_ws_dir.exists():
                    ws_dir.rename(target_ws_dir)
                    ws_dir = target_ws_dir
                    pack_ref = pack_key(verified_cid, pid)
                cid = verified_cid
            manifest_dirty = True

        if not str(manifest.get("source_url") or "").strip():
            manifest["source_url"] = canonical_repo_url
            if isinstance(manifest.get("creator"), dict):
                manifest["creator"]["source_url"] = canonical_repo_url
            else:
                manifest["creator"] = {
                    "creator_id": cid,
                    "display_name": str(manifest.get("display_name") or cid),
                    "pack_id": pid,
                    "pack_version": eff_version,
                    "source_url": canonical_repo_url,
                }
            for card in manifest.get("cards") or []:
                if isinstance(card, dict):
                    if not isinstance(card.get("creator"), dict):
                        card["creator"] = {"creator_id": cid, "pack_id": pid}
                    card["creator"]["source_url"] = canonical_repo_url
            manifest_dirty = True

        if manifest_dirty:
            self._save_manifest(ws_dir, manifest)

        build_res = self.build_workspace_pack(
            pack_ref, pack_version=eff_version, art_privacy=eff_privacy
        )
        bundle = build_res["bundle"]

        vault_res = None
        vault_invite = None
        if eff_privacy == "private_vault":
            eff_vrepo = vault_repo or f"{pid}-art-vault"
            vault_res = create_or_sync_private_vault(
                tok, eff_owner, eff_vrepo, Path(build_res["build_dir"]) / "pics"
            )
            vault_invite = encode_vault_invite(
                eff_owner, eff_vrepo, pack_key=pack_key(cid, pid)
            )

        eff_anchor = str(manifest.get("creator_anchor") or "").strip() or None
        eff_handle = str(manifest.get("creator_handle") or "").strip() or None
        eff_moved_to = str(manifest.get("moved_to") or "").strip() or None
        keypair = load_or_create_creator_keypair(key_dir, cid)

        release_res = publish_to_github_release(
            tok,
            eff_owner,
            eff_repo,
            eff_tag,
            bundle,
            include_public_art=(eff_privacy == "public"),
            update_catalog=True,
            pack_description=str(manifest.get("description") or ""),
            creator_anchor=eff_anchor,
            creator_handle=eff_handle,
            moved_to=eff_moved_to,
            keypair=keypair,
        )
        return {
            "ok": True,
            "pack_key": pack_key(cid, pid),
            "creator_id": cid,
            "creator_anchor": eff_anchor or "",
            "creator_handle": eff_handle or "",
            "public_key": bundle["public_key"],
            "release": release_res,
            "vault": vault_res,
            "vault_invite": vault_invite,
            "bundle": bundle,
        }

    def publish_vault_invite(
        self,
        owner: str,
        vault_repo: str,
        *,
        pack_key_str: str = "",
        read_token: str | None = None,
    ) -> dict[str, Any]:
        invite = encode_vault_invite(
            owner, vault_repo, read_token=read_token, pack_key=pack_key_str
        )
        return {"ok": True, "invite_code": invite}

    # ------------------------------------------------------------------
    # Room Hosting & Invite Codes
    # ------------------------------------------------------------------

    def _subscribed_required_packs(self) -> list[dict[str, str]]:
        state = load_state(self.profile)
        packs: list[dict[str, str]] = []
        for key, sub in sorted((state.get("subscriptions") or {}).items()):
            packs.append(
                {
                    "pack_key": key,
                    "source_url": str(sub.get("source_url") or sub.get("source") or ""),
                    "compat_sha256": str(sub.get("compat_sha256") or ""),
                    "public_key": str(sub.get("public_key") or ""),
                }
            )
        return packs

    def room_host_start(
        self,
        *,
        port: int = 7911,
        room_name: str = "EDOPro Custom Room",
        room_password: str = "",
        host_creator_id: str = "",
        host_display_name: str = "",
        required_packs: list[dict[str, Any]] | None = None,
        include_subscribed_packs: bool = False,
        try_upnp: bool = True,
        host_override: str | None = None,
        transport_hint_override: str | None = None,
        edopro_binary: str | Path | None = None,
        edopro_args: list[str] | None = None,
        use_quick_tunnel: bool = False,
        use_p2p_tunnel: bool | None = None,
        p2p_no_default_relay: bool = False,
        web_relay_url: str | None = None,
        web_room_id: str | None = None,
        use_web_relay: bool | None = None,
    ) -> dict[str, Any]:
        req_packs = required_packs
        if req_packs is None and include_subscribed_packs:
            req_packs = self._subscribed_required_packs()

        settings = self.settings_get()["settings"]
        p2p_mode = str(settings.get("p2p_tunnel_mode") or "auto")
        p2p_relays = list(settings.get("p2p_relay_urls") or [])
        persisted_web_relay = str(settings.get("web_relay_url") or "").strip()

        if use_web_relay is False:
            resolved_web_relay_url: str | None = None
            resolved_use_web_relay = False
        else:
            req_relay = str(web_relay_url or "").strip() if web_relay_url is not None else ""
            resolved_web_relay_url = req_relay or persisted_web_relay or None
            resolved_use_web_relay = bool(use_web_relay) or bool(resolved_web_relay_url)

        resolved_web_room_id = str(web_room_id or "").strip() or None

        hosted = room_host.host_room(
            port=int(port),
            manager=self.room_manager,
            room_name=room_name,
            room_password=room_password,
            host_creator_id=host_creator_id,
            host_display_name=host_display_name,
            required_packs=req_packs,
            try_upnp=try_upnp,
            host_override=host_override,
            transport_hint_override=transport_hint_override,
            edopro_binary=edopro_binary,
            edopro_args=edopro_args,
            use_quick_tunnel=use_quick_tunnel,
            use_p2p_tunnel=use_p2p_tunnel,
            p2p_tunnel_mode=p2p_mode,
            p2p_relay_urls=p2p_relays,
            p2p_no_default_relay=p2p_no_default_relay,
            web_relay_url=resolved_web_relay_url,
            web_room_id=resolved_web_room_id,
            use_web_relay=resolved_use_web_relay,
        )
        status = {
            k: v
            for k, v in hosted.items()
            if k not in ("manager", "ws_host_bridge")
        }
        room_state_path = self.profile / "config" / "studio_room.json"
        _atomic_write_json(room_state_path, status)
        allow_lan = bool(settings.get("allow_vanilla_lan_override", False))
        return {"ok": True, "allow_vanilla_lan_override": allow_lan, **status}

    def room_host_stop(self) -> dict[str, Any]:
        res = self.room_manager.stop()
        room_state_path = self.profile / "config" / "studio_room.json"
        if room_state_path.is_file():
            room_state_path.unlink(missing_ok=True)
        return res

    def room_endpoints(self, *, port: int = 7911, try_upnp: bool = True) -> dict[str, Any]:
        settings = get_settings(self.profile)["settings"]
        discovery = discover_best_endpoints(
            port=int(port),
            try_upnp=try_upnp,
            p2p_tunnel_mode=str(settings.get("p2p_tunnel_mode") or "auto"),
            p2p_relay_urls=list(settings.get("p2p_relay_urls") or []),
        )
        return {"ok": True, **discovery}

    def room_status(self, *, probe_port: int | None = None, try_upnp: bool = False) -> dict[str, Any]:
        st = self.room_manager.status()
        if not st["active"]:
            room_state_path = self.profile / "config" / "studio_room.json"
            if room_state_path.is_file():
                try:
                    saved = json.loads(room_state_path.read_text(encoding="utf-8"))
                    if isinstance(saved, dict):
                        st["last_persisted"] = saved
                except (OSError, json.JSONDecodeError):
                    pass
        settings = get_settings(self.profile)["settings"]
        if probe_port is not None:
            st["discovery"] = discover_best_endpoints(
                port=int(probe_port),
                try_upnp=try_upnp,
                p2p_tunnel_mode=str(settings.get("p2p_tunnel_mode") or "auto"),
                p2p_relay_urls=list(settings.get("p2p_relay_urls") or []),
            )
        st["join_tunnel"] = self.p2p_join_manager.status()
        st["crossplay_join"] = self.room_join_crossplay_status()
        allow_lan = bool(settings.get("allow_vanilla_lan_override", False))
        return {"ok": True, "allow_vanilla_lan_override": allow_lan, **st}

    def room_decode(self, code: str) -> dict[str, Any]:
        return {"ok": True, "room": decode_room_code(code)}

    def room_join_crossplay(
        self,
        room_code: str | dict[str, Any],
        *,
        listen_host: str = "127.0.0.1",
        listen_port: int = 0,
        connect_timeout: float = 10.0,
    ) -> dict[str, Any]:
        if isinstance(room_code, str) and not room_code.strip():
            raise ValueError("room_code is required")
        with self._crossplay_join_lock:
            self._stop_crossplay_join_locked()
            joined = room_host.join_crossplay_room(
                room_code,
                listen_host=str(listen_host or "127.0.0.1"),
                listen_port=int(listen_port),
                connect_timeout=float(connect_timeout),
            )
            bridge = joined.pop("bridge", None)
            self._crossplay_join_bridge = bridge
            info = {
                "active": True,
                "transport": "web_relay",
                "host": joined.get("host", "127.0.0.1"),
                "port": int(joined.get("port") or 0),
                "listen": joined.get("listen", ""),
                "relay_url": joined.get("relay_url", ""),
                "room_id": joined.get("room_id", ""),
                "room_info": joined.get("room_info"),
            }
            self._crossplay_join_info = info
            return {"ok": True, **info}

    def _stop_crossplay_join_locked(self) -> bool:
        bridge = self._crossplay_join_bridge
        was_active = bridge is not None
        self._crossplay_join_bridge = None
        self._crossplay_join_info = None
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass
        return was_active

    def room_join_crossplay_stop(self) -> dict[str, Any]:
        with self._crossplay_join_lock:
            was_active = self._stop_crossplay_join_locked()
        return {"ok": True, "was_active": was_active, "stopped": was_active, "active": False}

    def room_join_crossplay_status(self) -> dict[str, Any]:
        with self._crossplay_join_lock:
            bridge = self._crossplay_join_bridge
            info = dict(self._crossplay_join_info or {})
            if bridge is None:
                return {"ok": True, "active": False}
            is_running = getattr(bridge, "is_running", None)
            active = bool(is_running() if callable(is_running) else getattr(bridge, "running", True))
            info["active"] = active
            if hasattr(bridge, "last_error") and bridge.last_error:
                info["error"] = bridge.last_error
            return {"ok": True, **info}

    def room_join_tunnel_start(
        self,
        *,
        ticket: str | None = None,
        code: str | None = None,
        listen: str = "127.0.0.1:0",
        no_default_relay: bool = False,
        connect_timeout_ms: int = 12000,
    ) -> dict[str, Any]:
        resolved_ticket = str(ticket or "").strip()
        decoded_room: dict[str, Any] | None = None
        if not resolved_ticket and code:
            decoded_room = decode_room_code(code)
            resolved_ticket = str(decoded_room.get("p2p_ticket") or "").strip()
            if not resolved_ticket:
                if isinstance(decoded_room.get("web_relay"), dict):
                    listen_host = "127.0.0.1"
                    listen_port = 0
                    if ":" in listen:
                        raw_host, _, raw_port = listen.rpartition(":")
                        if raw_host.strip():
                            listen_host = raw_host.strip()
                        if raw_port.strip().isdigit():
                            listen_port = int(raw_port.strip())
                    crossplay_res = self.room_join_crossplay(
                        code,
                        listen_host=listen_host,
                        listen_port=listen_port,
                        connect_timeout=max(1.0, float(connect_timeout_ms) / 1000.0),
                    )
                    return {
                        **crossplay_res,
                        "room": decoded_room,
                    }
                raise ValueError("Invite code does not contain a built-in P2P tunnel ticket")
        if not resolved_ticket:
            raise ValueError("Provide a P2P ticket or invite code with a P2P ticket")

        settings = get_settings(self.profile)["settings"]
        relay_override = list(settings.get("p2p_relay_urls") or [])
        status = self.p2p_join_manager.start(
            resolved_ticket,
            relay_urls=relay_override or None,
            no_default_relay=no_default_relay,
            listen=listen,
            connect_timeout_ms=int(connect_timeout_ms),
        )
        out: dict[str, Any] = {"ok": True, **status}
        if decoded_room is not None:
            out["room"] = decoded_room
        return out

    def room_join_tunnel_stop(self) -> dict[str, Any]:
        p2p_res = self.p2p_join_manager.stop()
        cp_res = self.room_join_crossplay_stop()
        was_active = bool(p2p_res.get("was_active")) or bool(cp_res.get("was_active"))
        stopped = bool(p2p_res.get("stopped")) or bool(cp_res.get("stopped"))
        return {
            **p2p_res,
            "was_active": was_active,
            "stopped": stopped,
            "crossplay_stopped": bool(cp_res.get("stopped")),
        }

    def room_join_tunnel_status(self) -> dict[str, Any]:
        p2p_stat = self.p2p_join_manager.status()
        if not p2p_stat.get("active"):
            cp_stat = self.room_join_crossplay_status()
            if cp_stat.get("active"):
                return cp_stat
        return {"ok": True, **p2p_stat}

    # ------------------------------------------------------------------
    # Opt-In Live Local Companion Pairing (In-Memory Only)
    # ------------------------------------------------------------------

    _COMPANION_PAIRING_TTL_SECONDS = 600.0
    _COMPANION_TOKEN_TTL_SECONDS = 14400.0
    _COMPANION_MAX_PAIR_ATTEMPTS = 5

    def _prune_companion_state_locked(self, now: float | None = None) -> None:
        current = time.time() if now is None else now
        if (
            self._companion_pairing_expires_at is not None
            and current >= self._companion_pairing_expires_at
        ):
            self._companion_pairing_code = None
            self._companion_pairing_expires_at = None
            self._companion_pairing_attempts = 0
        expired_origins = [
            orig
            for orig, rec in self.companion_approved_origins.items()
            if float(rec.get("expires_at") or 0.0) <= current
        ]
        for orig in expired_origins:
            self.companion_approved_origins.pop(orig, None)

    def is_companion_pairing_active(self) -> bool:
        with self._companion_lock:
            self._prune_companion_state_locked()
            return (
                bool(self.allow_companion)
                and self._companion_pairing_code is not None
                and self._companion_pairing_expires_at is not None
            )

    def is_companion_origin_approved(self, origin: str) -> bool:
        if not origin:
            return False
        with self._companion_lock:
            self._prune_companion_state_locked()
            return bool(self.allow_companion) and origin in self.companion_approved_origins

    def verify_companion_token(self, origin: str, token: str) -> bool:
        if not origin or not token:
            return False
        with self._companion_lock:
            self._prune_companion_state_locked()
            if not self.allow_companion:
                return False
            rec = self.companion_approved_origins.get(origin)
            if not isinstance(rec, dict):
                return False
            expected = str(rec.get("token") or "")
            if not expected:
                return False
            return hmac.compare_digest(token, expected)

    def companion_status(self) -> dict[str, Any]:
        with self._companion_lock:
            now = time.time()
            self._prune_companion_state_locked(now)
            pairing_active = (
                bool(self.allow_companion)
                and self._companion_pairing_code is not None
                and self._companion_pairing_expires_at is not None
            )
            paired_origins = (
                sorted(self.companion_approved_origins.keys()) if self.allow_companion else []
            )
            return {
                "ok": True,
                "allow_companion": bool(self.allow_companion),
                "enabled": bool(self.allow_companion),
                "pairing_active": pairing_active,
                "expires_at": self._companion_pairing_expires_at if pairing_active else None,
                "paired_origins": paired_origins,
                "paired_count": len(paired_origins),
            }

    def companion_enable(self) -> dict[str, Any]:
        with self._companion_lock:
            now = time.time()
            self._prune_companion_state_locked(now)
            code = f"{secrets.randbelow(1_000_000):06d}"
            expires_at = now + self._COMPANION_PAIRING_TTL_SECONDS
            self.allow_companion = True
            self._companion_pairing_code = code
            self._companion_pairing_expires_at = expires_at
            self._companion_pairing_attempts = 0
            return {
                "ok": True,
                "allow_companion": True,
                "pairing_code": code,
                "expires_at": expires_at,
                "expires_in_seconds": int(self._COMPANION_PAIRING_TTL_SECONDS),
                "paired_origins": sorted(self.companion_approved_origins.keys()),
            }

    def companion_pair(self, origin: str, pairing_code: str) -> dict[str, Any]:
        if not _is_valid_companion_origin(origin):
            raise PermissionError("Valid HTTPS or loopback Origin header is required")
        code_str = str(pairing_code).strip() if isinstance(pairing_code, str) else ""
        if not re.fullmatch(r"\d{6}", code_str):
            raise PermissionError("A 6-digit pairing_code is required")

        with self._companion_lock:
            now = time.time()
            self._prune_companion_state_locked(now)
            if not self.allow_companion or not self._companion_pairing_code:
                raise PermissionError("Companion pairing is not enabled or code has expired")
            if not hmac.compare_digest(code_str, self._companion_pairing_code):
                self._companion_pairing_attempts += 1
                if self._companion_pairing_attempts >= self._COMPANION_MAX_PAIR_ATTEMPTS:
                    self._companion_pairing_code = None
                    self._companion_pairing_expires_at = None
                    self._companion_pairing_attempts = 0
                raise PermissionError("Invalid companion pairing code")

            self._companion_pairing_code = None
            self._companion_pairing_expires_at = None
            self._companion_pairing_attempts = 0

            token = secrets.token_urlsafe(32)
            token_expires_at = now + self._COMPANION_TOKEN_TTL_SECONDS
            self.companion_approved_origins[origin] = {
                "token": token,
                "paired_at": now,
                "expires_at": token_expires_at,
            }
            return {
                "ok": True,
                "paired": True,
                "origin": origin,
                "companion_token": token,
                "expires_at": token_expires_at,
                "expires_in_seconds": int(self._COMPANION_TOKEN_TTL_SECONDS),
            }

    def companion_revoke(self) -> dict[str, Any]:
        with self._companion_lock:
            revoked = len(self.companion_approved_origins)
            self.companion_approved_origins.clear()
            self._companion_pairing_code = None
            self._companion_pairing_expires_at = None
            self._companion_pairing_attempts = 0
            self.allow_companion = False
            return {
                "ok": True,
                "allow_companion": False,
                "revoked_origins": revoked,
            }

    # ------------------------------------------------------------------
    # Official Card Explorer & Corpus Benchmark
    # ------------------------------------------------------------------

    def search_official_cards(
        self,
        query: str = "",
        card_type: str = "",
        attribute: int = 0,
        race: int = 0,
        limit: int = 30,
        offset: int = 0,
        staples_only: bool = False,
    ) -> dict[str, Any]:
        return _search_official_cards(
            query=query,
            card_type=card_type,
            attribute=attribute,
            race=race,
            limit=limit,
            offset=offset,
            staples_only=staples_only,
            profile_root=self.profile,
        )

    def inspect_official_card(self, passcode: int | str) -> dict[str, Any]:
        return _inspect_official_card(passcode, profile_root=self.profile)

    def clone_official_card(
        self,
        passcode: int | str,
        workspace_key: str,
        new_name: str | None = None,
    ) -> dict[str, Any]:
        return _clone_official_card_to_workspace(
            passcode,
            workspace_key,
            new_name=new_name,
            profile_root=self.profile,
        )

    def official_benchmark(
        self,
        limit: int = 0,
        staples_only: bool = False,
        verify_ocgcore: bool = False,
        *,
        scripts_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        try:
            from studio.compiler.corpus_benchmark import run_corpus_benchmark
        except ImportError as exc:
            raise NotImplementedError(
                "Corpus benchmark module (studio.compiler.corpus_benchmark) is not available"
            ) from exc
        return run_corpus_benchmark(
            scripts_dir=scripts_dir,
            limit=limit,
            staples_only=staples_only,
            verify_ocgcore=verify_ocgcore,
        )

    # ------------------------------------------------------------------
    # Safe Art Preview Lookup
    # ------------------------------------------------------------------

    def resolve_art_preview_bytes(
        self, pack_ref: str, filename: str, *, fallback: bool = False
    ) -> tuple[bytes, str] | None:
        raw_name = Path(filename).name
        if not _SAFE_FILENAME_RE.match(raw_name):
            raise ValueError(f"Unsafe art filename: {filename!r}")
        stem = Path(raw_name).stem
        cid, pid, canonical_key = _parse_pack_ref(pack_ref)
        dir_name = pack_dir_name(cid, pid)

        search_roots = [
            self.workspace_root / dir_name / "pics",
            self.profile / PACKS_DIR_REL / dir_name / "pics",
        ]
        candidates = [raw_name]
        if stem.isdigit():
            for ext in _ART_SUFFIXES:
                alt = f"{stem}{ext}"
                if alt not in candidates:
                    candidates.append(alt)

        for root in search_roots:
            resolved_root = root.resolve()
            if not resolved_root.is_dir():
                continue
            for cand_name in candidates:
                cand_path = (resolved_root / cand_name).resolve()
                if not cand_path.is_relative_to(resolved_root):
                    continue
                if cand_path.is_file() and cand_path.suffix.lower() in _ART_SUFFIXES:
                    ctype = "image/jpeg" if cand_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
                    return cand_path.read_bytes(), ctype

        if fallback and stem.isdigit():
            code = int(stem)
            ws_dir = self.workspace_root / dir_name
            if (ws_dir / "manifest.json").is_file():
                for c in self._load_manifest(ws_dir).get("cards", []):
                    if int(c["passcode"]) == code:
                        return render_procedural_card_png(c), "image/png"
            sub = (load_state(self.profile).get("subscriptions") or {}).get(canonical_key)
            if sub:
                pdir = self.profile / str(sub.get("repo_path", "")).lstrip("./")
                for c in _read_cdb_cards(pdir, data_subpath=str(sub.get("data_path") or "")):
                    if int(c["passcode"]) == code:
                        return render_procedural_card_png(c), "image/png"

        return None

    # ------------------------------------------------------------------
    # Unified Deck Manager (.ydk)
    # ------------------------------------------------------------------

    def _deck_manager(self) -> DeckManager:
        return DeckManager(self.profile)

    def decks_list(self) -> dict[str, Any]:
        decks = self._deck_manager().list_decks()
        return {"ok": True, "count": len(decks), "decks": decks}

    def decks_get(self, deck_id: str) -> dict[str, Any]:
        deck = self._deck_manager().get_deck(deck_id)
        return {"ok": True, "deck": deck}

    def decks_export_ydk(self, deck_id: str) -> dict[str, Any]:
        ydk_text = self._deck_manager().export_ydk(deck_id)
        return {"ok": True, "id": deck_id, "ydk": ydk_text}

    def decks_save(
        self,
        deck_id: str,
        main: list[int],
        extra: list[int] | None = None,
        side: list[int] | None = None,
        *,
        name: str | None = None,
    ) -> dict[str, Any]:
        deck = self._deck_manager().save_deck(
            deck_id,
            main,
            extra if extra is not None else [],
            side if side is not None else [],
            name=name,
        )
        return {"ok": True, "deck": deck}

    def decks_import_ydk(self, deck_id: str, ydk_text: str) -> dict[str, Any]:
        deck = self._deck_manager().import_ydk(deck_id, ydk_text)
        return {"ok": True, "deck": deck}

    def decks_delete(self, deck_id: str) -> dict[str, Any]:
        res = self._deck_manager().delete_deck(deck_id)
        return {"ok": True, **res}

    def decks_custom_packs(self, deck_id: str) -> dict[str, Any]:
        packs = self._deck_manager().resolve_deck_custom_packs(deck_id)
        return {"ok": True, "id": deck_id, "custom_packs": packs}


# ======================================================================
# Local ThreadingHTTPServer (127.0.0.1 only, X-Studio-Token CSRF guard)
# ======================================================================


_MAX_JSON_BODY_BYTES = 32 * 1024 * 1024


def _json_response_tuple(status: int, data: Any) -> tuple[int, str, bytes]:
    encoded = (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
    return status, "application/json; charset=utf-8", encoded


def _q1(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    vals = query.get(key)
    return vals[0] if vals else default


def _q_int(
    query: dict[str, list[str]],
    key: str,
    default: int,
    *,
    allow_hex: bool = False,
) -> int:
    raw = _q1(query, key)
    if raw is None or not raw.strip():
        return default
    text = raw.strip()
    try:
        if allow_hex and text.lower().startswith(("0x", "-0x")):
            return int(text, 16)
        return int(text, 10)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {key}: {raw!r}") from exc


def _parse_json_body_bytes(body_bytes: bytes) -> dict[str, Any]:
    if not body_bytes:
        return {}
    if len(body_bytes) > _MAX_JSON_BODY_BYTES:
        raise ValueError("Request body exceeds 32 MiB limit")
    if not body_bytes.strip():
        return {}
    loaded = json.loads(body_bytes.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("JSON request body must be an object")
    return loaded


def _exception_to_response(exc: Exception) -> tuple[int, str, bytes]:
    if isinstance(exc, TrustRequiredError):
        return _json_response_tuple(403, {"ok": False, **exc.to_dict()})
    if isinstance(exc, SecurityError):
        return _json_response_tuple(
            403,
            {
                "ok": False,
                "error": "security_error",
                "reason": exc.reason,
                "pack_key": exc.pack_key,
                "message": str(exc),
            },
        )
    if isinstance(exc, (ConflictError, ConflictPromptRequired)):
        return _json_response_tuple(
            409,
            {
                "ok": False,
                "error": "conflict_prompt_required"
                if isinstance(exc, ConflictPromptRequired)
                else "conflict",
                "message": str(exc),
                "report": exc.report,
            },
        )
    if isinstance(exc, NotImplementedError):
        return _json_response_tuple(501, {"ok": False, "error": "not_implemented", "message": str(exc)})
    if isinstance(exc, (KeyError, FileNotFoundError)):
        msg = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        return _json_response_tuple(404, {"ok": False, "error": "not_found", "message": str(msg)})
    if isinstance(exc, PermissionError):
        return _json_response_tuple(403, {"ok": False, "error": "permission_denied", "message": str(exc)})
    if isinstance(exc, (ValueError, TypeError, json.JSONDecodeError)):
        return _json_response_tuple(400, {"ok": False, "error": "bad_request", "message": str(exc)})
    if isinstance(exc, (GitHubAuthError, GitHubReleaseError, ArtVaultError)):
        status = getattr(exc, "status", 0)
        http_status = status if isinstance(status, int) and 400 <= status <= 599 else 502
        return _json_response_tuple(
            http_status,
            {"ok": False, "error": type(exc).__name__, "message": str(exc)},
        )
    return _json_response_tuple(
        500,
        {"ok": False, "error": type(exc).__name__, "message": str(exc)},
    )


def _dispatch_get_request(
    svc: StudioService,
    path: str,
    query: dict[str, list[str]],
    *,
    session_token: str = "",
    server_url: str = "",
    extra_headers_out: dict[str, str] | None = None,
) -> tuple[int, str, bytes]:
    if path == "/api/health":
        return _json_response_tuple(200, {"ok": True, "version": STUDIO_VERSION})

    if path == "/api/bootstrap":
        return _json_response_tuple(
            200,
            {
                "ok": True,
                "token": session_token,
                "profile": str(svc.profile),
                "version": STUDIO_VERSION,
                "url": server_url,
            },
        )

    if path == "/api/status":
        return _json_response_tuple(200, svc.status())

    if path == "/api/settings":
        return _json_response_tuple(200, svc.settings_get())

    if path == "/api/catalog":
        source = _q1(query, "source") or ""
        if not source.strip():
            raise ValueError("source query parameter is required")
        return _json_response_tuple(200, svc.catalog_fetch(source))

    if path == "/api/packs":
        return _json_response_tuple(200, svc.packs_list())

    if path == "/api/packs/conflicts":
        return _json_response_tuple(
            200,
            svc.packs_conflicts(
                source=_q1(query, "source"),
                pack_ref=_q1(query, "pack"),
                no_vendor_check=_q1(query, "no_vendor_check") in ("1", "true"),
            ),
        )

    if path == "/api/packs/info":
        pack_ref = _q1(query, "pack") or ""
        return _json_response_tuple(200, svc.packs_info(pack_ref))

    if path.startswith("/api/packs/") and path.endswith("/info"):
        pack_ref = urllib.parse.unquote(path[len("/api/packs/") : -len("/info")])
        return _json_response_tuple(200, svc.packs_info(pack_ref))

    if path == "/api/friends":
        return _json_response_tuple(200, svc.friends_list())

    if path == "/api/trust":
        return _json_response_tuple(200, svc.trust_list())

    if path == "/api/replay":
        return _json_response_tuple(200, svc.replay_list())

    if path == "/api/decks":
        return _json_response_tuple(200, svc.decks_list())

    if path.startswith("/api/decks/"):
        tail = urllib.parse.unquote(path[len("/api/decks/") :])
        if tail.endswith("/ydk"):
            deck_id = tail[: -len("/ydk")]
            ydk_res = svc.decks_export_ydk(deck_id)
            fmt = (_q1(query, "format") or "").strip().lower()
            if fmt == "json":
                return _json_response_tuple(
                    200,
                    {"ok": True, "id": ydk_res["id"], "ydk": ydk_res["ydk"]},
                )
            if extra_headers_out is not None:
                extra_headers_out["Content-Disposition"] = (
                    f'attachment; filename="{ydk_res["id"]}.ydk"'
                )
            return 200, "text/plain; charset=utf-8", ydk_res["ydk"].encode("utf-8")
        return _json_response_tuple(200, svc.decks_get(tail))

    if path == "/api/workspace":
        return _json_response_tuple(200, svc.workspace_list())

    # /api/workspace/<pack_ref>/cards or /api/workspace/<pack_ref>/mechanics or /api/workspace/<pack_ref>
    if path.startswith("/api/workspace/"):
        rest = urllib.parse.unquote(path[len("/api/workspace/") :])
        if rest.endswith("/cards"):
            pack_ref = rest[: -len("/cards")]
            return _json_response_tuple(200, svc.list_cards(pack_ref))
        m_card = re.fullmatch(r"(.+)/cards/(\d+)", rest)
        if m_card:
            return _json_response_tuple(200, svc.get_card(m_card.group(1), int(m_card.group(2))))
        if rest.endswith("/mechanics"):
            pack_ref = rest[: -len("/mechanics")]
            return _json_response_tuple(200, svc.mechanics_list(pack_ref))
        if rest.endswith("/dep-updates"):
            pack_ref = rest[: -len("/dep-updates")]
            return _json_response_tuple(200, svc.workspace_dep_updates(pack_ref))
        if rest and "/" not in rest or rest.count("/") == 1:
            return _json_response_tuple(200, svc.workspace_info(rest))

    if path == "/api/cards":
        pack_ref = _q1(query, "pack") or _q1(query, "pack_key") or ""
        return _json_response_tuple(200, svc.list_cards(pack_ref))

    if path.startswith("/api/cards/"):
        code_str = path[len("/api/cards/") :]
        pack_ref = _q1(query, "pack") or _q1(query, "pack_key") or ""
        return _json_response_tuple(200, svc.get_card(pack_ref, code_str))

    if path == "/api/blocks":
        return _json_response_tuple(
            200,
            svc.blocks_list(
                category=_q1(query, "category"),
                source_pack=_q1(query, "source_pack"),
                pack_ref=_q1(query, "pack"),
            ),
        )

    if path.startswith("/api/blocks/"):
        bid = urllib.parse.unquote(path[len("/api/blocks/") :])
        return _json_response_tuple(200, svc.blocks_export(bid, pack_ref=_q1(query, "pack")))

    if path == "/api/mechanics":
        return _json_response_tuple(200, svc.mechanics_list(_q1(query, "pack")))

    if path == "/api/official/search":
        q = _q1(query, "q")
        if q is None:
            q = _q1(query, "query") or ""
        card_type = _q1(query, "type")
        if card_type is None:
            card_type = _q1(query, "card_type") or ""
        attribute = _q_int(query, "attribute", 0, allow_hex=True)
        race = _q_int(query, "race", 0, allow_hex=True)
        limit = max(1, min(_q_int(query, "limit", 30), 100))
        offset = max(0, _q_int(query, "offset", 0))
        staples_only = (_q1(query, "staples_only") or "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        return _json_response_tuple(
            200,
            svc.search_official_cards(
                query=q,
                card_type=card_type,
                attribute=attribute,
                race=race,
                limit=limit,
                offset=offset,
                staples_only=staples_only,
            ),
        )

    if path.startswith("/api/official/card/"):
        code_str = urllib.parse.unquote(path[len("/api/official/card/") :]).strip()
        if not code_str or "/" in code_str:
            raise ValueError(f"Invalid official card passcode: {code_str!r}")
        try:
            passcode = int(code_str, 10)
        except ValueError as exc:
            raise ValueError(f"Invalid official card passcode: {code_str!r}") from exc
        if passcode <= 0:
            raise ValueError(f"Invalid official card passcode: {code_str!r}")
        res = svc.inspect_official_card(passcode)
        if not res.get("ok"):
            return _json_response_tuple(
                404,
                {
                    "ok": False,
                    "error": "not_found",
                    "message": str(res.get("message") or f"Official card {passcode} not found"),
                },
            )
        return _json_response_tuple(200, res)

    if path == "/api/official/benchmark":
        limit = max(0, _q_int(query, "limit", 0))
        raw_staples = _q1(query, "staples_only")
        if raw_staples is None or not raw_staples.strip():
            staples_only = limit == 0
        else:
            staples_only = raw_staples.strip().lower() in ("1", "true", "yes")
        verify_ocgcore = (_q1(query, "verify_ocgcore") or "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        return _json_response_tuple(
            200,
            svc.official_benchmark(
                limit=limit,
                staples_only=staples_only,
                verify_ocgcore=verify_ocgcore,
            ),
        )

    if path == "/api/publish/auth":
        check_remote = _q1(query, "check_remote") in ("1", "true")
        return _json_response_tuple(200, svc.publish_auth_status(check_remote=check_remote))

    if path == "/api/creator/identity":
        return _json_response_tuple(200, svc.get_creator_identity())

    if path == "/api/creator/key/export":
        creator_id = _q1(query, "creator_id")
        return _json_response_tuple(200, svc.creator_key_export(creator_id))

    if path == "/api/room/status":
        probe_port_raw = _q1(query, "port")
        probe_port = int(probe_port_raw) if probe_port_raw and probe_port_raw.isdigit() else None
        return _json_response_tuple(200, svc.room_status(probe_port=probe_port))

    if path == "/api/room/endpoints":
        port = int(_q1(query, "port") or "7911")
        try_upnp = _q1(query, "try_upnp") not in ("0", "false")
        return _json_response_tuple(200, svc.room_endpoints(port=port, try_upnp=try_upnp))

    if path == "/api/room/join-tunnel/status":
        return _json_response_tuple(200, svc.room_join_tunnel_status())

    if path == "/api/room/join-crossplay/status":
        return _json_response_tuple(200, svc.room_join_crossplay_status())

    if path == "/api/companion/status":
        return _json_response_tuple(200, svc.companion_status())

    if path.startswith("/api/art/preview/"):
        tail = urllib.parse.unquote(path[len("/api/art/preview/") :]).lstrip("/")
        if tail.startswith("workspace/"):
            tail = tail[len("workspace/") :]
        parts = [p for p in tail.split("/") if p]
        if len(parts) == 2:
            pack_ref, fname = parts[0], parts[1]
        elif len(parts) == 3:
            pack_ref, fname = f"{parts[0]}/{parts[1]}", parts[2]
        else:
            raise ValueError("Expected /api/art/preview/<pack>/<passcode>.png")
        fb = _q1(query, "fallback") in ("1", "true")
        art = svc.resolve_art_preview_bytes(pack_ref, fname, fallback=fb)
        if art is None:
            return _json_response_tuple(404, {"ok": False, "error": "not_found", "message": "Artwork not found"})
        payload, ctype = art
        return 200, ctype, payload

    return _json_response_tuple(404, {"ok": False, "error": "not_found", "message": f"Unknown GET endpoint: {path}"})


def _dispatch_mutation_request(
    svc: StudioService,
    method: str,
    path: str,
    query: dict[str, list[str]],
    body: dict[str, Any],
    *,
    extra_headers_out: dict[str, str] | None = None,
    request_origin: str = "",
) -> tuple[int, str, bytes]:
    if path == "/api/sync" and method == "POST":
        return _json_response_tuple(
            200,
            svc.sync(
                source=body.get("source"),
                creator_id=body.get("creator_id"),
                pack_id=body.get("pack_id"),
                source_url=body.get("source_url"),
                pic_url=body.get("pic_url"),
                vault_invite=body.get("vault_invite"),
                policy=body.get("policy"),
                manual_overrides=body.get("manual_overrides"),
                allow_unsigned=bool(body.get("allow_unsigned", True)),
                allow_key_rotation=bool(body.get("allow_key_rotation", False)),
                native_git=bool(body.get("native_git", False)),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/rollback" and method == "POST":
        return _json_response_tuple(200, svc.rollback())

    if path == "/api/packs/subscribe" and method == "POST":
        source = body.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("source is required")
        return _json_response_tuple(
            200,
            svc.packs_subscribe(
                source,
                creator_id=body.get("creator_id"),
                pack_id=body.get("pack_id"),
                source_url=body.get("source_url"),
                pic_url=body.get("pic_url"),
                vault_invite=body.get("vault_invite"),
                policy=body.get("policy"),
                manual_overrides=body.get("manual_overrides"),
                allow_unsigned=bool(body.get("allow_unsigned", True)),
                allow_key_rotation=bool(body.get("allow_key_rotation", False)),
                native_git=bool(body.get("native_git", False)),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/packs/unsubscribe" and method == "POST":
        pack_ref = str(body.get("pack_key") or body.get("pack") or "")
        return _json_response_tuple(
            200,
            svc.packs_unsubscribe(pack_ref, remove_files=bool(body.get("remove_files", True))),
        )

    if path.startswith("/api/packs/") and method == "DELETE":
        pack_ref = urllib.parse.unquote(path[len("/api/packs/") :])
        return _json_response_tuple(
            200,
            svc.packs_unsubscribe(pack_ref, remove_files=_q1(query, "keep_files") not in ("1", "true")),
        )

    if path == "/api/packs/conflicts" and method == "POST":
        return _json_response_tuple(
            200,
            svc.packs_conflicts(
                source=body.get("source"),
                pack_ref=body.get("pack_key") or body.get("pack"),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/packs/policy" and method in ("POST", "PUT"):
        return _json_response_tuple(
            200,
            svc.packs_set_policy(
                str(body.get("policy") or ""),
                manual_overrides=body.get("manual_overrides"),
                pack_key_str=body.get("pack_key"),
            ),
        )

    if path == "/api/settings" and method in ("POST", "PUT", "PATCH"):
        patch = body.get("settings") if isinstance(body.get("settings"), dict) else body
        return _json_response_tuple(200, svc.settings_update(patch))

    if path == "/api/catalog/subscribe" and method == "POST":
        source = str(body.get("source") or "").strip()
        if not source:
            raise ValueError("source is required")
        raw_packs = body.get("pack_ids") if "pack_ids" in body else body.get("packs")
        pack_ids: list[str] | None = None
        if not body.get("all") and raw_packs is not None:
            if isinstance(raw_packs, str):
                pack_ids = [p.strip() for p in raw_packs.split(",") if p.strip()]
            elif isinstance(raw_packs, list):
                pack_ids = [str(p).strip() for p in raw_packs if str(p).strip()]
            else:
                raise ValueError("pack_ids must be a list of pack IDs or comma-separated string")
        return _json_response_tuple(
            200,
            svc.catalog_subscribe(
                source,
                pack_ids=pack_ids,
                follow_new_packs=bool(
                    body.get("follow_new_packs", body.get("follow_new", False))
                ),
                policy=body.get("policy"),
                allow_unsigned=bool(body.get("allow_unsigned", True)),
                allow_key_rotation=bool(body.get("allow_key_rotation", False)),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/friends" and method == "POST":
        return _json_response_tuple(
            200,
            svc.friends_add(
                str(body.get("friend_id") or ""),
                str(body.get("source") or ""),
                pic_url=body.get("pic_url"),
                note=str(body.get("note") or ""),
            ),
        )

    if path.startswith("/api/friends/") and method == "DELETE":
        fid = urllib.parse.unquote(path[len("/api/friends/") :])
        return _json_response_tuple(200, svc.friends_remove(fid))

    if path == "/api/friends/import" and method == "POST":
        return _json_response_tuple(200, svc.friends_import(str(body.get("path_or_url") or "")))

    if path == "/api/friends/vault" and method == "POST":
        return _json_response_tuple(
            200,
            svc.friends_import_vault(
                str(body.get("invite_code") or ""),
                pack_key_override=body.get("pack_key"),
            ),
        )

    if path == "/api/trust" and method == "POST":
        return _json_response_tuple(
            200,
            svc.trust_add(
                str(body.get("creator_id") or ""),
                display_name=str(body.get("display_name") or ""),
                note=str(body.get("note") or ""),
            ),
        )

    if path.startswith("/api/trust/") and method == "DELETE":
        cid = urllib.parse.unquote(path[len("/api/trust/") :])
        return _json_response_tuple(200, svc.trust_remove(cid))

    if path == "/api/match-temp/stage" and method == "POST":
        source = str(body.get("source") or "")
        match_id = str(body.get("match_id") or "")
        return _json_response_tuple(
            200,
            svc.match_temp_stage(
                source,
                match_id,
                allow_untrusted=bool(body.get("allow_untrusted", False)),
                allow_unsigned=bool(body.get("allow_unsigned", True)),
                creator_id=body.get("creator_id"),
                pack_id=body.get("pack_id"),
                vault_invite=body.get("vault_invite"),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/match-temp/promote" and method == "POST":
        return _json_response_tuple(
            200,
            svc.match_temp_promote(
                str(body.get("match_id") or ""),
                str(body.get("pack_key") or ""),
                no_vendor_check=bool(body.get("no_vendor_check", False)),
            ),
        )

    if path == "/api/match-temp/purge" and method == "POST":
        return _json_response_tuple(
            200,
            svc.match_temp_purge(
                match_id=body.get("match_id"),
                max_age_seconds=body.get("max_age_seconds"),
            ),
        )

    if path == "/api/replay/archive" and method == "POST":
        return _json_response_tuple(
            200,
            svc.replay_archive(
                str(body.get("match_id") or ""),
                str(body.get("replay_path") or ""),
            ),
        )

    if path == "/api/replay/extract" and method == "POST":
        return _json_response_tuple(200, svc.replay_extract(str(body.get("replay_path") or "")))

    if path == "/api/replay/cleanup" and method == "POST":
        return _json_response_tuple(200, svc.replay_cleanup(body.get("replay_path")))

    if path == "/api/decks" and method == "POST":
        raw_id = body.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError("id is required")
        main_cards = body.get("main", [])
        extra_cards = body.get("extra", [])
        side_cards = body.get("side", [])
        raw_name = body.get("name")
        if raw_name is not None and not isinstance(raw_name, str):
            raise ValueError("name must be a string")
        return _json_response_tuple(
            200,
            svc.decks_save(
                raw_id,
                main_cards,
                extra_cards,
                side_cards,
                name=raw_name,
            ),
        )

    if path == "/api/decks/import-ydk" and method == "POST":
        raw_id = body.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError("id is required")
        if "ydk_text" in body:
            ydk_text = body.get("ydk_text")
        elif "ydk" in body:
            ydk_text = body.get("ydk")
        else:
            raise ValueError("ydk_text is required")
        if not isinstance(ydk_text, str):
            raise ValueError("ydk_text must be a string")
        return _json_response_tuple(200, svc.decks_import_ydk(raw_id, ydk_text))

    if path.startswith("/api/decks/") and method == "DELETE":
        deck_id = urllib.parse.unquote(path[len("/api/decks/") :])
        return _json_response_tuple(200, svc.decks_delete(deck_id))

    if path == "/api/profile/export" and method == "POST":
        fmt = (_q1(query, "format") or "").strip().lower()
        res = svc.export_profile_bundle(
            include_keys=bool(body.get("include_keys", True)),
            include_workspaces=bool(body.get("include_workspaces", True)),
            include_decks=bool(body.get("include_decks", True)),
            include_replays=bool(body.get("include_replays", True)),
            include_auth_token=bool(body.get("include_auth_token", False)),
            passphrase=body.get("passphrase"),
            include_base64=True,
        )
        if fmt == "raw":
            raw_zip = base64.b64decode(res["bundle_b64"])
            if extra_headers_out is not None:
                extra_headers_out["Content-Disposition"] = f'attachment; filename="{res["filename"]}"'
            return 200, "application/zip", raw_zip
        return _json_response_tuple(200, res)

    if path == "/api/profile/preview" and method == "POST":
        return _json_response_tuple(
            200,
            svc.preview_profile_bundle(
                bundle_b64=body.get("bundle_b64"),
                bundle_path=body.get("bundle_path"),
                passphrase=body.get("passphrase"),
            ),
        )

    if path == "/api/profile/import" and method == "POST":
        return _json_response_tuple(
            200,
            svc.import_profile_bundle(
                bundle_b64=body.get("bundle_b64"),
                bundle_path=body.get("bundle_path"),
                mode=str(body.get("mode") or "merge"),
                passphrase=body.get("passphrase"),
                overwrite_existing_keys=bool(body.get("overwrite_existing_keys", False)),
            ),
        )

    if path == "/api/workspace/init" and method == "POST":
        return _json_response_tuple(
            200,
            svc.workspace_init(
                str(body.get("creator_id") or ""),
                str(body.get("pack_id") or ""),
                display_name=body.get("display_name"),
                pack_version=str(body.get("pack_version") or "1.0.0"),
                source_url=str(body.get("source_url") or ""),
                art_privacy=str(body.get("art_privacy") or "public"),
                art_fallback_mode=str(body.get("art_fallback_mode") or "procedural"),
            ),
        )

    if path.startswith("/api/workspace/"):
        rest = urllib.parse.unquote(path[len("/api/workspace/") :])
        if rest.endswith("/build") and method == "POST":
            pack_ref = rest[: -len("/build")]
            return _json_response_tuple(200, svc.build_workspace_pack(pack_ref))
        if rest.endswith("/refresh") and method == "POST":
            pack_ref = rest[: -len("/refresh")]
            return _json_response_tuple(
                200,
                svc.refresh_local(
                    pack_ref,
                    no_vendor_check=bool(body.get("no_vendor_check", False)),
                ),
            )
        if rest.endswith("/cards") and method == "POST":
            pack_ref = rest[: -len("/cards")]
            card_payload = body.get("card") if isinstance(body.get("card"), dict) else body
            return _json_response_tuple(
                200,
                svc.create_card(pack_ref, card_payload, lua_source=body.get("lua_source")),
            )
        m_card = re.fullmatch(r"(.+)/cards/(\d+)", rest)
        if m_card:
            pack_ref, code_str = m_card.group(1), m_card.group(2)
            if method in ("PUT", "PATCH"):
                updates = body.get("card") if isinstance(body.get("card"), dict) else body
                return _json_response_tuple(
                    200,
                    svc.update_card(pack_ref, int(code_str), updates, lua_source=body.get("lua_source")),
                )
            if method == "DELETE":
                return _json_response_tuple(200, svc.delete_card(pack_ref, int(code_str)))
        if rest.endswith("/mechanics") and method in ("POST", "PUT"):
            pack_ref = rest[: -len("/mechanics")]
            mech = body.get("mechanics") if isinstance(body.get("mechanics"), dict) else body
            return _json_response_tuple(200, svc.mechanics_save(pack_ref, mech))
        if rest.endswith("/upgrade-dep") and method == "POST":
            pack_ref = rest[: -len("/upgrade-dep")]
            dep_pack_key = str(body.get("pack_key") or body.get("dep_pack_key") or "").strip()
            block_id = str(body.get("block_id") or "").strip()
            if not dep_pack_key or not block_id:
                raise ValueError("pack_key and block_id are required")
            return _json_response_tuple(
                200,
                svc.workspace_upgrade_dep(pack_ref, dep_pack_key, block_id),
            )
        if rest.endswith("/moved-to") and method in ("POST", "PUT", "PATCH"):
            pack_ref = rest[: -len("/moved-to")]
            raw_moved = (
                body.get("moved_to")
                if body.get("moved_to") is not None
                else (body.get("url") or "")
            )
            return _json_response_tuple(
                200,
                svc.workspace_set_moved_to(pack_ref, str(raw_moved)),
            )

    if path == "/api/cards" and method == "POST":
        pack_ref = str(body.get("pack") or body.get("pack_key") or _q1(query, "pack") or "")
        card_payload = body.get("card") if isinstance(body.get("card"), dict) else {
            k: v for k, v in body.items() if k not in ("pack", "pack_key", "lua_source")
        }
        return _json_response_tuple(
            200,
            svc.create_card(pack_ref, card_payload, lua_source=body.get("lua_source")),
        )

    if path == "/api/cards/import-art" and method == "POST":
        pack_ref = str(body.get("pack") or body.get("pack_key") or "")
        passcode = body.get("passcode")
        return _json_response_tuple(
            200,
            svc.import_art(
                pack_ref,
                passcode,
                src_path=body.get("src_path"),
                image_base64=body.get("image_base64"),
                filename=body.get("filename"),
            ),
        )

    if path == "/api/cards/render-fallback" and method == "POST":
        pack_ref = str(body.get("pack") or body.get("pack_key") or "")
        passcode = body.get("passcode")
        return _json_response_tuple(200, svc.render_fallback(pack_ref, passcode))

    if path == "/api/cards/verify" and method == "POST":
        return _json_response_tuple(
            200,
            svc.verify_card(
                pack_ref=body.get("pack") or body.get("pack_key"),
                passcode=body.get("passcode"),
                card_data=body.get("card"),
                lua_source=body.get("lua_source"),
                visual_program=body.get("visual_program"),
            ),
        )

    if path.startswith("/api/cards/"):
        code_str = path[len("/api/cards/") :]
        pack_ref = str(body.get("pack") or body.get("pack_key") or _q1(query, "pack") or "")
        if method in ("PUT", "PATCH"):
            updates = body.get("card") if isinstance(body.get("card"), dict) else {
                k: v for k, v in body.items() if k not in ("pack", "pack_key", "lua_source")
            }
            return _json_response_tuple(
                200,
                svc.update_card(pack_ref, code_str, updates, lua_source=body.get("lua_source")),
            )
        if method == "DELETE":
            return _json_response_tuple(200, svc.delete_card(pack_ref, code_str))

    if path == "/api/blocks" and method == "POST":
        pack_ref = str(body.get("pack") or body.get("pack_key") or _q1(query, "pack") or "")
        blk = body.get("block") if isinstance(body.get("block"), dict) else {
            k: v for k, v in body.items() if k not in ("pack", "pack_key")
        }
        return _json_response_tuple(200, svc.blocks_create(pack_ref, blk))

    if path == "/api/visual/compile" and method == "POST":
        prog = body.get("program") if isinstance(body.get("program"), dict) else body
        return _json_response_tuple(
            200,
            svc.visual_to_lua(
                prog,
                pack_ref=body.get("pack") or body.get("pack_key") or _q1(query, "pack"),
            ),
        )

    if path == "/api/visual/parse" and method == "POST":
        lua_src = str(body.get("lua") or body.get("lua_source") or "")
        return _json_response_tuple(
            200,
            svc.visual_from_lua(
                lua_src,
                passcode=int(body.get("passcode") or 0),
                name=str(body.get("name") or ""),
                pack_ref=body.get("pack") or body.get("pack_key") or _q1(query, "pack"),
            ),
        )

    if path == "/api/visual/roundtrip" and method == "POST":
        return _json_response_tuple(
            200,
            svc.visual_roundtrip(
                program=body.get("program"),
                lua_source=body.get("lua") or body.get("lua_source"),
                passcode=int(body.get("passcode") or 0),
                name=str(body.get("name") or ""),
                pack_ref=body.get("pack") or body.get("pack_key") or _q1(query, "pack"),
            ),
        )

    if path == "/api/visual/to-psct" and method == "POST":
        prog = body.get("program") if isinstance(body.get("program"), dict) else body
        return _json_response_tuple(
            200,
            svc.visual_to_psct(
                prog,
                pack_ref=body.get("pack") or body.get("pack_key") or _q1(query, "pack"),
                card=body.get("card") if isinstance(body.get("card"), dict) else None,
            ),
        )

    if path == "/api/visual/from-psct" and method == "POST":
        psct_text = str(
            body.get("psct")
            or body.get("psct_text")
            or body.get("effect_text")
            or body.get("text")
            or ""
        )
        return _json_response_tuple(
            200,
            svc.visual_from_psct(
                psct_text,
                passcode=int(body.get("passcode") or 0),
                name=str(body.get("name") or ""),
                card_type_hint=str(body.get("card_type_hint") or "Monster"),
                pack_ref=body.get("pack") or body.get("pack_key") or _q1(query, "pack"),
                card=body.get("card") if isinstance(body.get("card"), dict) else None,
            ),
        )

    if path == "/api/mechanics" and method in ("POST", "PUT"):
        pack_ref = str(body.get("pack") or body.get("pack_key") or _q1(query, "pack") or "")
        mech = body.get("mechanics") if isinstance(body.get("mechanics"), dict) else {
            k: v for k, v in body.items() if k not in ("pack", "pack_key")
        }
        return _json_response_tuple(200, svc.mechanics_save(pack_ref, mech))

    if path == "/api/official/clone" and method == "POST":
        raw_code = body.get("passcode")
        passcode = _parse_int_or_hex(raw_code)
        if passcode is None or passcode <= 0:
            raise ValueError(f"Invalid official card passcode: {raw_code!r}")
        workspace_key = str(
            body.get("workspace_key") or body.get("pack_key") or body.get("pack") or ""
        ).strip()
        if not workspace_key:
            raise ValueError("workspace_key is required")
        raw_new_name = body.get("new_name")
        new_name = None if raw_new_name is None else str(raw_new_name)
        return _json_response_tuple(
            200,
            svc.clone_official_card(passcode, workspace_key, new_name=new_name),
        )

    if path == "/api/publish/auth/start" and method == "POST":
        return _json_response_tuple(
            200,
            svc.publish_auth_start(
                client_id=body.get("client_id"),
                scopes=str(body.get("scopes") or "repo"),
                auth_mode=str(body.get("auth_mode") or AUTH_MODE_OAUTH_APP),
            ),
        )

    if path == "/api/publish/auth/poll" and method == "POST":
        return _json_response_tuple(
            200,
            svc.publish_auth_poll(
                str(body.get("device_code") or ""),
                client_id=body.get("client_id"),
                auth_mode=str(body.get("auth_mode") or AUTH_MODE_OAUTH_APP),
            ),
        )

    if path == "/api/publish/auth/pat" and method == "POST":
        raw_repos = body.get("granted_repos")
        granted_repos = (
            [str(r) for r in raw_repos]
            if isinstance(raw_repos, list)
            else None
        )
        return _json_response_tuple(
            200,
            svc.publish_auth_pat(
                str(body.get("token") or ""),
                validate=bool(body.get("validate", True)),
                granted_repos=granted_repos,
            ),
        )

    if path == "/api/publish/auth/logout" and method == "POST":
        return _json_response_tuple(200, svc.publish_logout())

    if path == "/api/creator/key/import" and method == "POST":
        raw_cid = body.get("creator_id")
        creator_id = str(raw_cid) if raw_cid is not None else None
        if isinstance(body.get("key_data"), dict):
            key_data = body["key_data"]
        elif isinstance(body.get("keypair"), dict):
            key_data = body["keypair"]
        else:
            key_data = body
        return _json_response_tuple(200, svc.creator_key_import(creator_id, key_data))

    if path == "/api/publish/release" and method == "POST":
        pack_ref = str(body.get("pack") or body.get("pack_key") or "")
        return _json_response_tuple(
            200,
            svc.publish_pack(
                pack_ref,
                owner=body.get("owner"),
                repo_name=body.get("repo_name"),
                tag=body.get("tag"),
                pack_version=body.get("pack_version"),
                art_privacy=body.get("art_privacy"),
                vault_repo=body.get("vault_repo"),
                token=body.get("token"),
                dry_run=bool(body.get("dry_run", False)),
            ),
        )

    if path == "/api/publish/vault-invite" and method == "POST":
        return _json_response_tuple(
            200,
            svc.publish_vault_invite(
                str(body.get("owner") or ""),
                str(body.get("vault_repo") or ""),
                pack_key_str=str(body.get("pack_key") or ""),
                read_token=body.get("read_token"),
            ),
        )

    if path == "/api/room/host" and method == "POST":
        raw_use_p2p = body.get("use_p2p_tunnel")
        use_p2p = None if raw_use_p2p is None else bool(raw_use_p2p)
        raw_use_web = body.get("use_web_relay")
        use_web = None if raw_use_web is None else bool(raw_use_web)
        return _json_response_tuple(
            200,
            svc.room_host_start(
                port=int(body.get("port") or 7911),
                room_name=str(body.get("room_name") or "EDOPro Custom Room"),
                room_password=str(body.get("room_password") or ""),
                host_creator_id=str(body.get("host_creator_id") or ""),
                host_display_name=str(body.get("host_display_name") or ""),
                required_packs=body.get("required_packs"),
                include_subscribed_packs=bool(body.get("include_subscribed_packs", False)),
                try_upnp=bool(body.get("try_upnp", True)),
                host_override=body.get("host_override"),
                transport_hint_override=body.get("transport_hint_override"),
                use_quick_tunnel=bool(body.get("use_quick_tunnel", False)),
                use_p2p_tunnel=use_p2p,
                p2p_no_default_relay=bool(body.get("p2p_no_default_relay", False)),
                web_relay_url=body.get("web_relay_url"),
                web_room_id=body.get("web_room_id"),
                use_web_relay=use_web,
            ),
        )

    if path == "/api/room/stop" and method == "POST":
        return _json_response_tuple(200, svc.room_host_stop())

    if path == "/api/room/decode" and method == "POST":
        return _json_response_tuple(200, svc.room_decode(str(body.get("code") or "")))

    if path == "/api/room/join-tunnel" and method == "POST":
        return _json_response_tuple(
            200,
            svc.room_join_tunnel_start(
                ticket=body.get("ticket"),
                code=body.get("code"),
                listen=str(body.get("listen") or "127.0.0.1:0"),
                no_default_relay=bool(body.get("no_default_relay", False)),
                connect_timeout_ms=int(body.get("connect_timeout_ms") or 12000),
            ),
        )

    if path == "/api/room/join-tunnel/stop" and method == "POST":
        return _json_response_tuple(200, svc.room_join_tunnel_stop())

    if path == "/api/room/join-crossplay" and method == "POST":
        raw_code = body.get("room_code")
        if raw_code is None:
            raw_code = body.get("code")
        if raw_code is None:
            raw_code = ""
        return _json_response_tuple(
            200,
            svc.room_join_crossplay(
                raw_code,
                listen_host=str(body.get("listen_host") or "127.0.0.1"),
                listen_port=int(body.get("listen_port") or 0),
                connect_timeout=float(body.get("connect_timeout") or 10.0),
            ),
        )

    if path == "/api/room/join-crossplay/stop" and method == "POST":
        return _json_response_tuple(200, svc.room_join_crossplay_stop())

    if path == "/api/companion/enable" and method == "POST":
        return _json_response_tuple(200, svc.companion_enable())

    if path == "/api/companion/pair" and method == "POST":
        raw_pair_code = body.get("pairing_code")
        if raw_pair_code is None:
            raw_pair_code = body.get("code")
        return _json_response_tuple(
            200,
            svc.companion_pair(request_origin, raw_pair_code if isinstance(raw_pair_code, str) else ""),
        )

    if path == "/api/companion/revoke" and method == "POST":
        return _json_response_tuple(200, svc.companion_revoke())

    return _json_response_tuple(404, {"ok": False, "error": "not_found", "message": f"Unknown {method} endpoint: {path}"})


def dispatch_service_request(
    service: StudioService,
    method: str,
    path: str,
    query_string: str = "",
    body_bytes: bytes = b"",
    *,
    session_token: str = "",
    server_url: str = "",
    extra_headers_out: dict[str, str] | None = None,
    request_origin: str = "",
) -> tuple[int, str, bytes]:
    """Socket-free API router shared by StudioHTTPServer and browser WebStudioRuntime."""
    norm_method = str(method or "GET").strip().upper()
    norm_path = str(path or "/")
    norm_qs = str(query_string or "")
    if "?" in norm_path:
        parsed_path, _, embedded_qs = norm_path.partition("?")
        norm_path = parsed_path
        if embedded_qs and not norm_qs:
            norm_qs = embedded_qs
        elif embedded_qs and norm_qs:
            norm_qs = f"{embedded_qs}&{norm_qs.lstrip('?')}"
    query = urllib.parse.parse_qs(norm_qs.lstrip("?"))

    if not norm_path.startswith("/api/"):
        if norm_method in ("GET", "HEAD"):
            return _json_response_tuple(
                404,
                {"ok": False, "error": "not_found", "message": f"Unknown GET endpoint: {norm_path}"},
            )
        return _json_response_tuple(405, {"ok": False, "error": "method_not_allowed"})

    try:
        if norm_method in ("GET", "HEAD"):
            return _dispatch_get_request(
                service,
                norm_path,
                query,
                session_token=session_token,
                server_url=server_url,
                extra_headers_out=extra_headers_out,
            )
        if norm_method in ("POST", "PUT", "PATCH", "DELETE"):
            body = _parse_json_body_bytes(body_bytes) if norm_method in ("POST", "PUT", "PATCH") else {}
            if request_origin and norm_path == "/api/profile/export" and body.get("include_auth_token"):
                body = dict(body)
                body["include_auth_token"] = False
            return _dispatch_mutation_request(
                service,
                norm_method,
                norm_path,
                query,
                body,
                extra_headers_out=extra_headers_out,
                request_origin=request_origin,
            )
        return _json_response_tuple(
            405,
            {"ok": False, "error": "method_not_allowed", "message": f"Unsupported method: {norm_method}"},
        )
    except Exception as exc:
        return _exception_to_response(exc)


class StudioHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """Loopback-only HTTP/IPC server for EDOPro Custom Studio WebView & tools."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[http.server.BaseHTTPRequestHandler],
        *,
        service: StudioService,
        session_token: str,
        disable_auth: bool = False,
        web_dist_dir: Path | None = None,
    ) -> None:
        host, port = server_address
        if host != "127.0.0.1":
            raise ValueError(f"StudioHTTPServer may bind ONLY to 127.0.0.1, got {host!r}")
        self.service = service
        self.session_token = session_token
        self.disable_auth = disable_auth
        self.web_dist_dir = (web_dist_dir or _DEFAULT_WEB_DIST).resolve()
        super().__init__(("127.0.0.1", port), RequestHandlerClass)

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def server_close(self) -> None:
        self.service.close()
        super().server_close()


class StudioRequestHandler(http.server.BaseHTTPRequestHandler):
    """REST + static asset request handler for StudioHTTPServer."""

    protocol_version = "HTTP/1.1"
    server: StudioHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_bytes(
        self,
        status: int,
        payload: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_json(
        self,
        status: int,
        data: Any,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        encoded = (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
        self._send_bytes(
            status,
            encoded,
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    @staticmethod
    def _companion_cors_headers(origin: str) -> dict[str, str]:
        return {
            "Access-Control-Allow-Origin": origin,
            "Vary": "Origin",
            "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Companion-Token",
            "Access-Control-Expose-Headers": "Content-Disposition",
            "Access-Control-Max-Age": "600",
        }

    def _is_cross_origin(self) -> tuple[bool, str]:
        origin_hdr = (self.headers.get("Origin") or "").strip()
        if not origin_hdr:
            return False, ""
        if origin_hdr == self.server.url:
            return False, origin_hdr
        return True, origin_hdr

    def _authorize_cross_origin(
        self,
        path: str,
        origin: str,
    ) -> tuple[bool, dict[str, str], str, str]:
        if not _is_valid_companion_origin(origin) or not self.server.service.is_companion_origin_approved(origin):
            return (
                False,
                {},
                "companion_origin_forbidden",
                "Origin is not paired with local Studio companion",
            )
        cors_headers = self._companion_cors_headers(origin)
        if path in _COMPANION_BLOCKED_CROSS_ORIGIN_PATHS or any(
            path.startswith(prefix) for prefix in _COMPANION_BLOCKED_CROSS_ORIGIN_PREFIXES
        ):
            return (
                False,
                cors_headers,
                "companion_endpoint_forbidden",
                f"Endpoint {path} is restricted to local Studio sessions",
            )
        supplied_token = (self.headers.get("X-Companion-Token") or "").strip()
        if not self.server.service.verify_companion_token(origin, supplied_token):
            return (
                False,
                cors_headers,
                "invalid_companion_token",
                "Valid X-Companion-Token header bound to this Origin is required",
            )
        return True, cors_headers, "", ""

    def _read_body_bytes(self) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return b""
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length <= 0:
            return b""
        if length > _MAX_JSON_BODY_BYTES:
            raise ValueError("Request body exceeds 32 MiB limit")
        return self.rfile.read(length)

    def _read_json_body(self) -> dict[str, Any]:
        return _parse_json_body_bytes(self._read_body_bytes())

    def _check_mutation_token(self, query: dict[str, list[str]]) -> bool:
        if self.server.disable_auth:
            return True
        supplied = self.headers.get("X-Studio-Token") or ""
        if not supplied and "token" in query and query["token"]:
            supplied = query["token"][0]
        if not supplied:
            return False
        return hmac.compare_digest(supplied, self.server.session_token)

    def _handle_exception(self, exc: Exception) -> None:
        status, ctype, payload = _exception_to_response(exc)
        self._send_bytes(status, payload, ctype)

    def _inject_token_meta(self, html_bytes: bytes) -> bytes:
        text = html_bytes.decode("utf-8", errors="replace")
        meta_tag = f'<meta name="studio-token" content="{self.server.session_token}">'
        if 'name="studio-token"' in text:
            return html_bytes
        if "<head>" in text:
            text = text.replace("<head>", f"<head>\n    {meta_tag}", 1)
        elif "</head>" in text:
            text = text.replace("</head>", f"    {meta_tag}\n  </head>", 1)
        else:
            text = f"{meta_tag}\n{text}"
        return text.encode("utf-8")

    def _serve_static(self, raw_path: str) -> None:
        dist_root = self.server.web_dist_dir
        rel = urllib.parse.unquote(raw_path.lstrip("/"))

        if dist_root.is_dir() and (dist_root / "index.html").is_file():
            candidate = (dist_root / (rel or "index.html")).resolve()
            if not candidate.is_relative_to(dist_root):
                self._send_json(403, {"ok": False, "error": "forbidden", "message": "Invalid path"})
                return
            if candidate.is_dir():
                candidate = (candidate / "index.html").resolve()
            if not candidate.is_file():
                # SPA fallback for routes without a file extension
                if "." not in Path(rel).name:
                    candidate = (dist_root / "index.html").resolve()
                else:
                    self._send_json(404, {"ok": False, "error": "not_found", "message": "Asset not found"})
                    return
            data = candidate.read_bytes()
            ext = candidate.suffix.lower()
            ctype = _MIME_OVERRIDES.get(ext) or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            if candidate.name == "index.html":
                data = self._inject_token_meta(data)
            self._send_bytes(200, data, ctype)
            return

        html = (
            "<!DOCTYPE html>\n"
            "<html>\n<head>\n  <meta charset=\"utf-8\">\n"
            f"  <meta name=\"studio-token\" content=\"{self.server.session_token}\">\n"
            "  <title>EDOPro Custom Studio API</title>\n"
            "</head>\n<body>\n"
            "  <h1>EDOPro Custom Studio Local Backend</h1>\n"
            f"  <p>Version {STUDIO_VERSION} running on {self.server.url}</p>\n"
            "  <p>Static UI bundle not built at <code>studio/web/dist/</code>; "
            "JSON API endpoints are active under <code>/api/*</code>.</p>\n"
            "</body>\n</html>\n"
        ).encode("utf-8")
        self._send_bytes(200, html, "text/html; charset=utf-8")

    def do_OPTIONS(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        origin_hdr = (self.headers.get("Origin") or "").strip()
        if not path.startswith("/api/") or not _is_valid_companion_origin(origin_hdr):
            self._send_json(
                403,
                {
                    "ok": False,
                    "error": "companion_origin_forbidden",
                    "message": "CORS preflight denied",
                },
            )
            return

        svc = self.server.service
        allow_pair_preflight = path == "/api/companion/pair" and svc.is_companion_pairing_active()
        allow_paired_origin = svc.is_companion_origin_approved(origin_hdr)
        if not (allow_pair_preflight or allow_paired_origin):
            self._send_json(
                403,
                {
                    "ok": False,
                    "error": "companion_origin_forbidden",
                    "message": "Origin is not paired with local Studio companion",
                },
            )
            return

        cors_headers = self._companion_cors_headers(origin_hdr)
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in cors_headers.items():
            self.send_header(k, v)
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        is_cross, origin_hdr = self._is_cross_origin()
        extra_headers: dict[str, str] = {}
        if is_cross:
            allowed, cors_headers, err_code, err_msg = self._authorize_cross_origin(path, origin_hdr)
            if not allowed:
                self._send_json(
                    403,
                    {"ok": False, "error": err_code, "message": err_msg},
                    extra_headers=cors_headers or None,
                )
                return
            extra_headers.update(cors_headers)

        status, ctype, payload = dispatch_service_request(
            self.server.service,
            "GET",
            path,
            parsed.query,
            b"",
            session_token=self.server.session_token,
            server_url=self.server.url,
            extra_headers_out=extra_headers,
            request_origin=origin_hdr if is_cross else "",
        )
        self._send_bytes(status, payload, ctype, extra_headers=extra_headers or None)

    def do_POST(self) -> None:  # noqa: N802
        self._handle_mutation("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle_mutation("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle_mutation("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle_mutation("DELETE")

    def _handle_mutation(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._send_json(405, {"ok": False, "error": "method_not_allowed"})
            return

        is_cross, origin_hdr = self._is_cross_origin()
        extra_headers: dict[str, str] = {}

        if path == "/api/companion/pair":
            if method != "POST":
                self._send_json(405, {"ok": False, "error": "method_not_allowed"})
                return
            if not _is_valid_companion_origin(origin_hdr):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "missing_or_invalid_companion_origin",
                        "message": "Valid non-empty HTTPS or loopback Origin header is required",
                    },
                )
                return
            if not self.server.service.is_companion_pairing_active():
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "companion_pairing_inactive",
                        "message": "Companion pairing is not enabled or code has expired",
                    },
                )
                return
            try:
                body_bytes = self._read_body_bytes()
            except Exception as exc:
                self._handle_exception(exc)
                return
            status, ctype, payload = dispatch_service_request(
                self.server.service,
                method,
                path,
                parsed.query,
                body_bytes,
                session_token=self.server.session_token,
                server_url=self.server.url,
                extra_headers_out=extra_headers,
                request_origin=origin_hdr,
            )
            if self.server.service.is_companion_origin_approved(origin_hdr):
                extra_headers.update(self._companion_cors_headers(origin_hdr))
            self._send_bytes(status, payload, ctype, extra_headers=extra_headers or None)
            return

        if is_cross:
            allowed, cors_headers, err_code, err_msg = self._authorize_cross_origin(path, origin_hdr)
            if not allowed:
                self._send_json(
                    403,
                    {"ok": False, "error": err_code, "message": err_msg},
                    extra_headers=cors_headers or None,
                )
                return
            extra_headers.update(cors_headers)
        else:
            if not self._check_mutation_token(query):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "missing_or_invalid_studio_token",
                        "message": "Valid X-Studio-Token header or token query parameter required",
                    },
                )
                return

        try:
            body_bytes = self._read_body_bytes() if method in ("POST", "PUT", "PATCH") else b""
        except Exception as exc:
            self._handle_exception(exc)
            return
        status, ctype, payload = dispatch_service_request(
            self.server.service,
            method,
            path,
            parsed.query,
            body_bytes,
            session_token=self.server.session_token,
            server_url=self.server.url,
            extra_headers_out=extra_headers,
            request_origin=origin_hdr if is_cross else "",
        )
        self._send_bytes(status, payload, ctype, extra_headers=extra_headers or None)

    @staticmethod
    def _q1(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
        return _q1(query, key, default)

    @classmethod
    def _q_int(
        cls,
        query: dict[str, list[str]],
        key: str,
        default: int,
        *,
        allow_hex: bool = False,
    ) -> int:
        return _q_int(query, key, default, allow_hex=allow_hex)


def create_studio_server(
    profile: Path | str | None = None,
    vendor_dir: Path | str | None = None,
    *,
    port: int = 0,
    session_token: str | None = None,
    disable_auth: bool = False,
    web_dist_dir: Path | str | None = None,
) -> StudioHTTPServer:
    """Create a loopback-only StudioHTTPServer ready to serve requests."""
    service = StudioService(profile=profile, vendor_dir=vendor_dir)
    token = session_token or secrets.token_urlsafe(24)
    dist_path = Path(web_dist_dir).expanduser() if web_dist_dir is not None else _DEFAULT_WEB_DIST
    return StudioHTTPServer(
        ("127.0.0.1", int(port)),
        StudioRequestHandler,
        service=service,
        session_token=token,
        disable_auth=disable_auth,
        web_dist_dir=dist_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EDOPro Custom Studio Local HTTP/IPC Server")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE), help="EDOPro profile directory")
    parser.add_argument("--vendor-dir", default=None, help="Optional ROES vendor directory")
    parser.add_argument("--port", type=int, default=0, help="Loopback TCP port (default: 0 ephemeral)")
    parser.add_argument("--token", default=None, help="Explicit session token (default: random)")
    parser.add_argument("--web-dist", default=None, help="Static web bundle directory")
    parser.add_argument(
        "--print-ready-json",
        action="store_true",
        help="Print ready JSON line with url/token/port to stdout when listening",
    )
    args = parser.parse_args(argv)

    server = create_studio_server(
        profile=args.profile,
        vendor_dir=args.vendor_dir,
        port=args.port,
        session_token=args.token,
        web_dist_dir=args.web_dist,
    )
    ready_payload = {
        "ok": True,
        "url": server.url,
        "token": server.session_token,
        "port": server.port,
        "profile": str(server.service.profile),
    }
    if args.print_ready_json:
        print(json.dumps(ready_payload), flush=True)
    else:
        print(f"EDOPro Custom Studio server listening on {server.url}", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.service.close()
        server.server_close()
    return 0


__all__ = [
    "StudioHTTPServer",
    "StudioRequestHandler",
    "StudioService",
    "create_studio_server",
    "dispatch_service_request",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
