"""Unified Agent & Human CLI for EDOPro Custom Studio."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

from studio.core.match_cache import TrustRequiredError
from studio.core.paths import DEFAULT_PROFILE
from studio.core.remapper import ConflictError, ConflictPromptRequired
from studio.core.schemas import (
    ART_FALLBACK_MODES,
    ART_PRIVACY_MODES,
    CONFLICT_POLICIES,
    P2P_TUNNEL_MODES,
)
from studio.core.sync_engine import SecurityError
from studio.publish.art_vault import ArtVaultError
from studio.publish.github_auth import GitHubAuthError
from studio.publish.github_release import GitHubReleaseError
from studio.server import StudioService


def _extract_global_flags(argv: list[str]) -> tuple[dict[str, Any], list[str]]:
    """Extract --profile, --vendor-dir, --json, and --human from any position in argv."""
    opts: dict[str, Any] = {
        "profile": None,
        "vendor_dir": None,
        "json": None,
    }
    remaining: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            remaining.extend(argv[i:])
            break
        if arg == "--json":
            opts["json"] = True
            i += 1
            continue
        if arg == "--human":
            opts["json"] = False
            i += 1
            continue
        if arg == "--profile":
            if i + 1 >= len(argv):
                raise ValueError("--profile requires a directory argument")
            opts["profile"] = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--profile="):
            opts["profile"] = arg.split("=", 1)[1]
            i += 1
            continue
        if arg == "--vendor-dir":
            if i + 1 >= len(argv):
                raise ValueError("--vendor-dir requires a directory argument")
            opts["vendor_dir"] = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--vendor-dir="):
            opts["vendor_dir"] = arg.split("=", 1)[1]
            i += 1
            continue
        remaining.append(arg)
        i += 1
    return opts, remaining


def _parse_int_or_hex(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.lower().startswith(("0x", "-0x")):
        return int(text, 16)
    return int(text, 10)


def _parse_bool_str(value: str) -> bool:
    cleaned = str(value).strip().lower()
    if cleaned in ("1", "true", "yes", "on"):
        return True
    if cleaned in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Expected boolean value (true|false), got {value!r}")


def _read_json_arg(json_file: str | None, data_str: str | None) -> dict[str, Any]:
    if json_file:
        if json_file == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(json_file).expanduser().read_text(encoding="utf-8")
        loaded = json.loads(raw)
        if not isinstance(loaded, dict):
            raise ValueError("JSON input must be an object")
        return loaded
    if data_str:
        loaded = json.loads(data_str)
        if not isinstance(loaded, dict):
            raise ValueError("--data JSON must be an object")
        return loaded
    return {}


def _read_text_input(path_or_dash: str) -> str:
    if path_or_dash == "-":
        return sys.stdin.read()
    path = Path(path_or_dash).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    return path.read_text(encoding="utf-8")


def _format_human(result: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(result, dict):
        lines: list[str] = []
        for k, v in result.items():
            if isinstance(v, (dict, list)):
                if not v:
                    lines.append(f"{pad}{k}: {'{}' if isinstance(v, dict) else '[]'}")
                else:
                    lines.append(f"{pad}{k}:")
                    lines.append(_format_human(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {v}")
        return "\n".join(lines)
    if isinstance(result, list):
        lines = []
        for idx, item in enumerate(result):
            if isinstance(item, dict):
                label = (
                    item.get("pack_key")
                    or item.get("full_id")
                    or item.get("block_id")
                    or item.get("name")
                    or f"[{idx}]"
                )
                lines.append(f"{pad}- {label}")
                lines.append(_format_human(item, indent + 2))
            elif isinstance(item, list):
                lines.append(f"{pad}- {json.dumps(item, ensure_ascii=False)}")
            else:
                lines.append(f"{pad}- {item}")
        return "\n".join(lines)
    return f"{pad}{result}"


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", default=None, help=f"EDOPro profile dir (default: {DEFAULT_PROFILE})")
    common.add_argument("--vendor-dir", default=None, help="Optional ROES vendor directory")
    common.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    common.add_argument("--human", action="store_true", help="Emit human-legible text output")

    parser = argparse.ArgumentParser(
        prog="studio",
        description="EDOPro Custom Studio CLI",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # sync
    p_sync = sub.add_parser("sync", parents=[common], help="Sync all packs or a single pack source")
    p_sync.add_argument("source", nargs="?", default=None, help="Optional pack source to sync")
    p_sync.add_argument("--creator-id", default=None)
    p_sync.add_argument("--pack-id", default=None)
    p_sync.add_argument("--source-url", default=None)
    p_sync.add_argument("--pic-url", default=None)
    p_sync.add_argument("--vault-invite", default=None)
    p_sync.add_argument("--policy", choices=CONFLICT_POLICIES, default=None)
    p_sync.add_argument("--strict-sig", action="store_true", help="Reject unsigned packs")
    p_sync.add_argument(
        "--allow-key-rotation",
        action="store_true",
        help="Allow key rotation when verified creator_anchor matches",
    )
    p_sync.add_argument("--native-git", action="store_true", help="Register as native_git repo")
    p_sync.add_argument("--no-vendor-check", action="store_true")

    # status
    sub.add_parser("status", parents=[common], help="Show profile sync, packs, and workspace status")

    # rollback
    sub.add_parser("rollback", parents=[common], help="Roll back all Studio-managed packs and config")

    # packs
    p_packs = sub.add_parser("packs", parents=[common], help="Manage subscribed packs and conflicts")
    sp_packs = p_packs.add_subparsers(dest="packs_cmd", required=True)
    sp_packs.add_parser("list", parents=[common], help="List subscribed packs")

    p_psub = sp_packs.add_parser("subscribe", parents=[common], help="Subscribe to a pack source")
    p_psub.add_argument("source")
    p_psub.add_argument("--creator-id", default=None)
    p_psub.add_argument("--pack-id", default=None)
    p_psub.add_argument("--source-url", default=None)
    p_psub.add_argument("--pic-url", default=None)
    p_psub.add_argument("--vault-invite", default=None)
    p_psub.add_argument("--policy", choices=CONFLICT_POLICIES, default=None)
    p_psub.add_argument("--strict-sig", action="store_true")
    p_psub.add_argument(
        "--allow-key-rotation",
        action="store_true",
        help="Allow key rotation when verified creator_anchor matches",
    )
    p_psub.add_argument("--native-git", action="store_true")
    p_psub.add_argument("--no-vendor-check", action="store_true")

    p_punsub = sp_packs.add_parser("unsubscribe", parents=[common], help="Unsubscribe from a pack")
    p_punsub.add_argument("pack_key")
    p_punsub.add_argument("--keep-files", action="store_true")

    p_pinfo = sp_packs.add_parser("info", parents=[common], help="Show pack cards, metadata, and remaps")
    p_pinfo.add_argument("pack_key")

    p_pconf = sp_packs.add_parser("conflicts", parents=[common], help="Detect pack conflicts")
    p_pconf.add_argument("target", nargs="?", default=None, help="Optional source path/URL or pack_key")
    p_pconf.add_argument("--pack", default=None, help="Explicit pack_key to check")
    p_pconf.add_argument("--no-vendor-check", action="store_true")

    p_ppol = sp_packs.add_parser("policy", parents=[common], help="Set conflict resolution policy")
    p_ppol.add_argument("policy", choices=CONFLICT_POLICIES)
    p_ppol.add_argument("--overrides", default=None, help="JSON object or file path for manual overrides")
    p_ppol.add_argument("--pack", default=None, help="Scope overrides to a specific pack_key")

    p_pset = sp_packs.add_parser("settings", parents=[common], help="View or update Studio settings")
    p_pset.add_argument(
        "--allow-vanilla-lan-override",
        default=None,
        help="Enable/disable vanilla LAN override (true|false)",
    )
    p_pset.add_argument("--policy", choices=CONFLICT_POLICIES, default=None)
    p_pset.add_argument("--oauth-client-id", default=None)
    p_pset.add_argument("--github-app-client-id", default=None)
    p_pset.add_argument(
        "--p2p-tunnel-mode",
        choices=P2P_TUNNEL_MODES,
        default=None,
        help="Built-in P2P tunnel mode (auto|always|off)",
    )
    p_pset.add_argument(
        "--p2p-relay-urls",
        default=None,
        help="Comma-separated custom P2P relay URLs (empty string resets to default public relays)",
    )

    # catalog
    p_cat = sub.add_parser("catalog", parents=[common], help="Fetch or subscribe to multi-pack creator catalogs")
    sp_cat = p_cat.add_subparsers(dest="catalog_cmd", required=True)
    p_cat_fetch = sp_cat.add_parser("fetch", parents=[common], help="Fetch creator-index.json catalog")
    p_cat_fetch.add_argument("source", help="GitHub handle, owner/repo, URL, or local path")

    p_cat_sub = sp_cat.add_parser("subscribe", parents=[common], help="Subscribe to packs from a creator catalog")
    p_cat_sub.add_argument("source", help="GitHub handle, owner/repo, URL, or local path")
    cat_grp = p_cat_sub.add_mutually_exclusive_group()
    cat_grp.add_argument("--packs", default=None, help="Comma-separated pack IDs to subscribe")
    cat_grp.add_argument("--all", action="store_true", help="Subscribe to all packs in the catalog")
    p_cat_sub.add_argument("--follow-new", action="store_true", help="Auto-subscribe new packs on sync")
    p_cat_sub.add_argument("--policy", choices=CONFLICT_POLICIES, default=None)
    p_cat_sub.add_argument("--strict-sig", action="store_true")
    p_cat_sub.add_argument("--no-vendor-check", action="store_true")

    # friends
    p_friends = sub.add_parser("friends", parents=[common], help="Manage friend aliases and vault invites")
    sp_friends = p_friends.add_subparsers(dest="friends_cmd", required=True)
    sp_friends.add_parser("list", parents=[common], help="List registered friends")
    p_fadd = sp_friends.add_parser("add", parents=[common], help="Add or update a friend")
    p_fadd.add_argument("friend_id")
    p_fadd.add_argument("source")
    p_fadd.add_argument("--pic-url", default=None)
    p_fadd.add_argument("--note", default="")
    p_frem = sp_friends.add_parser("remove", parents=[common], help="Remove a friend")
    p_frem.add_argument("friend_id")
    p_fimp = sp_friends.add_parser("import", parents=[common], help="Import friends from JSON file/URL")
    p_fimp.add_argument("path_or_url")
    p_fvault = sp_friends.add_parser("import-vault", parents=[common], help="Import private art vault invite")
    p_fvault.add_argument("invite_code")
    p_fvault.add_argument("--pack", default=None, help="Override pack_key for invite")

    # trust
    p_trust = sub.add_parser("trust", parents=[common], help="Manage trusted creator IDs")
    sp_trust = p_trust.add_subparsers(dest="trust_cmd", required=True)
    sp_trust.add_parser("list", parents=[common], help="List trusted creators")
    p_tadd = sp_trust.add_parser("add", parents=[common], help="Trust a creator ID")
    p_tadd.add_argument("creator_id")
    p_tadd.add_argument("--display-name", default="")
    p_tadd.add_argument("--note", default="")
    p_trem = sp_trust.add_parser("remove", parents=[common], help="Untrust a creator ID")
    p_trem.add_argument("creator_id")

    # match-temp
    p_mt = sub.add_parser("match-temp", parents=[common], help="Stage, promote, or purge match-temp packs")
    sp_mt = p_mt.add_subparsers(dest="mt_cmd", required=True)
    p_mt_stage = sp_mt.add_parser("stage", parents=[common], help="Stage an opponent pack into match_temp")
    p_mt_stage.add_argument("source")
    p_mt_stage.add_argument("--match-id", required=True)
    p_mt_stage.add_argument("--allow-untrusted", action="store_true")
    p_mt_stage.add_argument("--strict-sig", action="store_true")
    p_mt_stage.add_argument("--creator-id", default=None)
    p_mt_stage.add_argument("--pack-id", default=None)
    p_mt_stage.add_argument("--vault-invite", default=None)
    p_mt_stage.add_argument("--no-vendor-check", action="store_true")

    p_mt_prom = sp_mt.add_parser("promote", parents=[common], help="Promote a match-temp pack permanently")
    p_mt_prom.add_argument("match_id")
    p_mt_prom.add_argument("pack_key")
    p_mt_prom.add_argument("--no-vendor-check", action="store_true")

    p_mt_purge = sp_mt.add_parser("purge", parents=[common], help="Purge match-temp caches")
    p_mt_purge.add_argument("match_id", nargs="?", default=None)
    p_mt_purge.add_argument("--max-age", type=float, default=None)

    # replay
    p_rep = sub.add_parser("replay", parents=[common], help="Archive, extract, and clean replay custom cards")
    sp_rep = p_rep.add_subparsers(dest="replay_cmd", required=True)
    sp_rep.add_parser("list", parents=[common], help="List replay custom-card archives")
    p_rep_arch = sp_rep.add_parser("archive", parents=[common], help="Archive match-temp packs alongside replay")
    p_rep_arch.add_argument("match_id")
    p_rep_arch.add_argument("replay_path")
    p_rep_ext = sp_rep.add_parser("extract", parents=[common], help="Extract replay custom cards")
    p_rep_ext.add_argument("replay_path")
    p_rep_cln = sp_rep.add_parser("cleanup", parents=[common], help="Clean extracted replay_temp directories")
    p_rep_cln.add_argument("replay_path", nargs="?", default=None)

    # workspace
    p_ws = sub.add_parser("workspace", parents=[common], help="Manage creator workspace packs")
    sp_ws = p_ws.add_subparsers(dest="ws_cmd", required=True)
    p_ws_init = sp_ws.add_parser("init", parents=[common], help="Initialize a creator pack workspace")
    p_ws_init.add_argument(
        "first",
        nargs="?",
        default=None,
        help="pack_id (or creator_id if pack_id is passed as second positional arg)",
    )
    p_ws_init.add_argument(
        "second",
        nargs="?",
        default=None,
        help="Optional pack_id when creator_id is passed positionally",
    )
    p_ws_init.add_argument(
        "--creator-id",
        dest="creator_id",
        default=None,
        help="Optional creator ID (defaults to active GitHub or local draft identity)",
    )
    p_ws_init.add_argument("--pack-id", dest="pack_id", default=None, help="Optional pack ID")
    p_ws_init.add_argument("--display-name", default=None)
    p_ws_init.add_argument("--version", default="1.0.0")
    p_ws_init.add_argument("--source-url", default="")
    p_ws_init.add_argument("--art-privacy", choices=ART_PRIVACY_MODES, default="public")
    p_ws_init.add_argument("--art-fallback-mode", choices=ART_FALLBACK_MODES, default="procedural")
    sp_ws.add_parser("list", parents=[common], help="List workspace packs")
    p_ws_moved = sp_ws.add_parser(
        "set-moved-to",
        parents=[common],
        help="Set or clear moved_to migration URL on a workspace pack",
    )
    p_ws_moved.add_argument("pack_key")
    p_ws_moved.add_argument(
        "url",
        nargs="?",
        default="",
        help="Target moved_to URL (or empty string to clear)",
    )
    p_ws_build = sp_ws.add_parser("build", parents=[common], help="Build CDB, configs, and signed bundle")
    p_ws_build.add_argument("pack_key")
    p_ws_build.add_argument("--out-dir", default=None)
    p_ws_ref = sp_ws.add_parser("refresh", parents=[common], help="Build and sync workspace pack into local profile")
    p_ws_ref.add_argument("pack_key")
    p_ws_ref.add_argument("--no-vendor-check", action="store_true")
    p_ws_du = sp_ws.add_parser("dep-updates", parents=[common], help="Check pinned dependency updates without mutating pins")
    p_ws_du.add_argument("pack_key")
    p_ws_up = sp_ws.add_parser("upgrade-dep", parents=[common], help="Upgrade a pinned dependency and vendor fallback")
    p_ws_up.add_argument("pack_key")
    p_ws_up.add_argument("dep_pack_key")
    p_ws_up.add_argument("block_id")

    # cards
    p_cards = sub.add_parser("cards", parents=[common], help="Create, edit, render, and verify workspace cards")
    sp_cards = p_cards.add_subparsers(dest="cards_cmd", required=True)
    p_clist = sp_cards.add_parser("list", parents=[common], help="List cards in a workspace pack")
    p_clist.add_argument("pack_key")

    p_ccreate = sp_cards.add_parser("create", parents=[common], help="Create a card in a workspace pack")
    p_ccreate.add_argument("pack_key")
    p_ccreate.add_argument("--json-file", default=None)
    p_ccreate.add_argument("--data", default=None)
    p_ccreate.add_argument("--passcode", default=None)
    p_ccreate.add_argument("--name", default=None)
    p_ccreate.add_argument("--type", dest="card_type", default=None)
    p_ccreate.add_argument("--atk", default=None)
    p_ccreate.add_argument("--def", dest="defense", default=None)
    p_ccreate.add_argument("--level", default=None)
    p_ccreate.add_argument("--race", default=None)
    p_ccreate.add_argument("--attribute", default=None)
    p_ccreate.add_argument("--setcode", default=None)
    p_ccreate.add_argument("--effect-text", default=None)
    p_ccreate.add_argument("--lua-file", default=None)
    p_ccreate.add_argument("--program-file", default=None)

    p_cupdate = sp_cards.add_parser("update", parents=[common], help="Update a card in a workspace pack")
    p_cupdate.add_argument("pack_key")
    p_cupdate.add_argument("passcode")
    p_cupdate.add_argument("--json-file", default=None)
    p_cupdate.add_argument("--data", default=None)
    p_cupdate.add_argument("--name", default=None)
    p_cupdate.add_argument("--type", dest="card_type", default=None)
    p_cupdate.add_argument("--atk", default=None)
    p_cupdate.add_argument("--def", dest="defense", default=None)
    p_cupdate.add_argument("--level", default=None)
    p_cupdate.add_argument("--race", default=None)
    p_cupdate.add_argument("--attribute", default=None)
    p_cupdate.add_argument("--setcode", default=None)
    p_cupdate.add_argument("--effect-text", default=None)
    p_cupdate.add_argument("--lua-file", default=None)
    p_cupdate.add_argument("--program-file", default=None)

    p_cdel = sp_cards.add_parser("delete", parents=[common], help="Delete a card from a workspace pack")
    p_cdel.add_argument("pack_key")
    p_cdel.add_argument("passcode")

    p_cart = sp_cards.add_parser("import-art", parents=[common], help="Import PNG/JPG artwork for a card")
    p_cart.add_argument("pack_key")
    p_cart.add_argument("passcode")
    p_cart.add_argument("image_path")

    p_cfb = sp_cards.add_parser("render-fallback", parents=[common], help="Render procedural 421x614 PNG fallback")
    p_cfb.add_argument("pack_key")
    p_cfb.add_argument("passcode")

    p_cver = sp_cards.add_parser("verify", parents=[common], help="Verify card in headless ygopro-core DuelRunner")
    p_cver.add_argument("pack_key")
    p_cver.add_argument("passcode")

    # blocks
    p_blk = sub.add_parser("blocks", parents=[common], help="List or create visual blocks")
    sp_blk = p_blk.add_subparsers(dest="blocks_cmd", required=True)
    p_blist = sp_blk.add_parser("list", parents=[common], help="List built-in, ROES, pack, and workspace blocks")
    p_blist.add_argument("--category", default=None)
    p_blist.add_argument("--source-pack", default=None)
    p_blist.add_argument("--pack", default=None)

    p_bcreate = sp_blk.add_parser("create", parents=[common], help="Create a custom block in a workspace pack")
    p_bcreate.add_argument("pack_key")
    p_bcreate.add_argument("--json-file", default=None)
    p_bcreate.add_argument("--data", default=None)
    p_bcreate.add_argument("--block-id", default=None)
    p_bcreate.add_argument("--name", default=None)
    p_bcreate.add_argument("--category", default=None)
    p_bcreate.add_argument("--shape", default=None)
    p_bcreate.add_argument("--lua-template", default=None)
    p_bcreate.add_argument("--helper-module", default=None)
    p_bcreate.add_argument("--helper-lua-file", default=None)

    # visual
    p_vis = sub.add_parser("visual", parents=[common], help="Compile VisualCardProgram <-> YGOPro Lua")
    sp_vis = p_vis.add_subparsers(dest="visual_cmd", required=True)
    p_v2l = sp_vis.add_parser("to-lua", parents=[common], help="Compile VisualCardProgram JSON to Lua")
    p_v2l.add_argument("program_file", help="Path to program JSON or '-' for stdin")
    p_v2l.add_argument("--pack", default=None)
    p_v2l.add_argument("--out", default=None)

    p_vf = sp_vis.add_parser("from-lua", parents=[common], help="Parse YGOPro Lua into VisualCardProgram JSON")
    p_vf.add_argument("lua_file", help="Path to .lua file or '-' for stdin")
    p_vf.add_argument("--passcode", type=int, default=0)
    p_vf.add_argument("--name", default="")
    p_vf.add_argument("--pack", default=None)
    p_vf.add_argument("--out", default=None)

    p_v2p = sp_vis.add_parser("to-psct", parents=[common], help="Translate VisualCardProgram JSON to PSCT text")
    p_v2p.add_argument("program_file", help="Path to program JSON or '-' for stdin")
    p_v2p.add_argument("--pack", default=None)
    p_v2p.add_argument("--out", default=None)

    p_vfp = sp_vis.add_parser("from-psct", parents=[common], help="Translate PSCT text to VisualCardProgram JSON")
    p_vfp.add_argument("psct_file", nargs="?", default=None, help="Path to PSCT text file or '-' for stdin")
    p_vfp.add_argument("--text", default=None, help="Inline PSCT effect text")
    p_vfp.add_argument("--passcode", type=int, default=0)
    p_vfp.add_argument("--name", default="")
    p_vfp.add_argument("--pack", default=None)
    p_vfp.add_argument("--out", default=None)

    # mechanics
    p_mech = sub.add_parser("mechanics", parents=[common], help="Inspect or save pack mechanics.json")
    sp_mech = p_mech.add_subparsers(dest="mech_cmd", required=True)
    p_mlist = sp_mech.add_parser("list", parents=[common], help="List mechanics descriptors")
    p_mlist.add_argument("--pack", default=None)
    p_msave = sp_mech.add_parser("save", parents=[common], help="Save mechanics.json for a workspace pack")
    p_msave.add_argument("pack_key")
    p_msave.add_argument("--json-file", default=None)
    p_msave.add_argument("--data", default=None)

    # publish
    p_pub = sub.add_parser("publish", parents=[common], help="GitHub auth, private art vault, and pack publishing")
    sp_pub = p_pub.add_subparsers(dest="pub_cmd", required=True)
    p_pas = sp_pub.add_parser("auth-status", parents=[common], help="Check GitHub auth status")
    p_pas.add_argument("--check-remote", action="store_true")
    p_past = sp_pub.add_parser("auth-start", parents=[common], help="Start GitHub Device Flow")
    p_past.add_argument("--client-id", default=None)
    p_past.add_argument("--scopes", default="repo")
    p_past.add_argument("--auth-mode", choices=("oauth_app", "github_app"), default="oauth_app")
    p_pap = sp_pub.add_parser("auth-poll", parents=[common], help="Poll GitHub Device Flow")
    p_pap.add_argument("device_code")
    p_pap.add_argument("--client-id", default=None)
    p_pap.add_argument("--auth-mode", choices=("oauth_app", "github_app"), default="oauth_app")
    p_papat = sp_pub.add_parser("auth-pat", parents=[common], help="Validate and store a GitHub Personal Access Token")
    p_papat.add_argument("token")
    p_papat.add_argument("--no-validate", action="store_true")
    p_prel = sp_pub.add_parser("release", parents=[common], help="Build, sign, and publish pack to GitHub Releases")
    p_prel.add_argument("pack_key")
    p_prel.add_argument("--owner", default=None)
    p_prel.add_argument("--repo", default=None)
    p_prel.add_argument("--tag", default=None)
    p_prel.add_argument("--version", default=None)
    p_prel.add_argument("--art-privacy", choices=ART_PRIVACY_MODES, default=None)
    p_prel.add_argument("--vault-repo", default=None)
    p_prel.add_argument("--dry-run", action="store_true")
    sp_pub.add_parser(
        "identity",
        parents=[common],
        help="Show active creator identity (verified GitHub or local draft)",
    )
    p_pkexp = sp_pub.add_parser(
        "key-export",
        parents=[common],
        help="Export a creator Ed25519 keypair",
    )
    p_pkexp.add_argument("creator_id")
    p_pkexp.add_argument("--out", default=None, help="Optional output file path for exported keypair JSON")
    p_pkimp = sp_pub.add_parser(
        "key-import",
        parents=[common],
        help="Import a creator Ed25519 keypair",
    )
    p_pkimp.add_argument("creator_id")
    p_pkimp.add_argument("--file", required=True, help="Path to keypair JSON file (or '-' for stdin)")

    # room
    p_room = sub.add_parser("room", parents=[common], help="Room hosting, endpoint discovery, and invite codes")
    sp_room = p_room.add_subparsers(dest="room_cmd", required=True)
    p_rhost = sp_room.add_parser("host", parents=[common], help="Discover endpoints and generate EDOPRO-ROOM- invite code")
    p_rhost.add_argument("--port", type=int, default=7911)
    p_rhost.add_argument("--name", default="EDOPro Custom Room")
    p_rhost.add_argument("--password", default="")
    p_rhost.add_argument("--creator-id", default="")
    p_rhost.add_argument("--display-name", default="")
    p_rhost.add_argument("--no-upnp", action="store_true")
    p_rhost.add_argument("--quick-tunnel", action="store_true")
    p_rhost.add_argument("--p2p", action="store_true", help="Force built-in encrypted P2P tunnel on")
    p_rhost.add_argument("--no-p2p", action="store_true", help="Disable built-in P2P tunnel for this room")
    p_rhost.add_argument("--no-default-relay", action="store_true", help="Disable public default relays")
    p_rhost.add_argument("--include-packs", action="store_true")
    sp_room.add_parser("stop", parents=[common], help="Stop active hosted room")
    p_rstat = sp_room.add_parser("status", parents=[common], help="Show hosted room status")
    p_rstat.add_argument("--probe-port", type=int, default=None)
    p_rdec = sp_room.add_parser("decode", parents=[common], help="Decode an EDOPRO-ROOM- invite code")
    p_rdec.add_argument("code")
    p_rj = sp_room.add_parser("join-tunnel", parents=[common], help="Connect a local join P2P tunnel to an invite code or ticket")
    p_rj.add_argument("--code", default=None)
    p_rj.add_argument("--ticket", default=None)
    p_rj.add_argument("--listen", default="127.0.0.1:0")
    p_rj.add_argument("--no-default-relay", action="store_true")
    sp_room.add_parser("join-stop", parents=[common], help="Stop active client P2P join tunnel")
    sp_room.add_parser("join-status", parents=[common], help="Show client P2P join tunnel status")

    # official
    p_off = sub.add_parser("official", parents=[common], help="Search, inspect, clone, and benchmark official EDOPro cards")
    sp_off = p_off.add_subparsers(dest="official_cmd", required=True)
    p_off_search = sp_off.add_parser("search", parents=[common], help="Search official cards.cdb")
    p_off_search.add_argument("--query", default="", help="Search query (name, text, or passcode)")
    p_off_search.add_argument("--type", dest="card_type", default="", help="Card type filter (e.g. monster, spell, trap)")
    p_off_search.add_argument("--attribute", type=int, default=0, help="Attribute bitmask filter")
    p_off_search.add_argument("--race", type=int, default=0, help="Race/Type bitmask filter")
    p_off_search.add_argument("--staples-only", action="store_true", help="Return curated staple showcase cards only")
    p_off_search.add_argument("--limit", type=int, default=30, help="Maximum results to return")
    p_off_search.add_argument("--offset", type=int, default=0, help="Result offset")

    p_off_insp = sp_off.add_parser("inspect", parents=[common], help="Inspect an official card and its visual coverage")
    p_off_insp.add_argument("passcode", help="Official card passcode")

    p_off_clone = sp_off.add_parser("clone", parents=[common], help="Clone an official card into a workspace pack")
    p_off_clone.add_argument("passcode", help="Official card passcode to clone")
    p_off_clone.add_argument("--workspace", required=True, help="Target workspace pack (<creator_id>/<pack_id>)")
    p_off_clone.add_argument("--name", default=None, help="Optional cloned card name")

    p_off_bench = sp_off.add_parser("benchmark", parents=[common], help="Run visual parser/compiler corpus benchmark")
    p_off_bench.add_argument("--limit", type=int, default=0, help="Limit number of scripts to benchmark (0 = all)")
    p_off_bench.add_argument("--staples-only", action="store_true", help="Benchmark curated staple showcase cards only")
    p_off_bench.add_argument("--verify-ocgcore", action="store_true", help="Verify round-tripped Lua in ygopro-core")

    # profile
    p_prof = sub.add_parser("profile", parents=[common], help="Export, preview, and import portable profile bundles")
    sp_prof = p_prof.add_subparsers(dest="profile_cmd", required=True)

    p_prof_exp = sp_prof.add_parser("export", parents=[common], help="Export profile as a portable .edopro-profile.zip bundle")
    p_prof_exp.add_argument("--output", "-o", default=None, help="Output bundle file path (.edopro-profile.zip)")
    p_prof_exp.add_argument("--no-keys", action="store_true", help="Exclude Ed25519 creator signing keys")
    p_prof_exp.add_argument("--no-workspaces", action="store_true", help="Exclude creator workspaces")
    p_prof_exp.add_argument("--no-decks", action="store_true", help="Exclude saved .ydk decks")
    p_prof_exp.add_argument("--no-replays", action="store_true", help="Exclude replay files and archives")
    p_prof_exp.add_argument("--include-auth-token", action="store_true", help="Include stored GitHub token (off by default)")
    p_prof_exp.add_argument("--passphrase", default=None, help="Passphrase to encrypt bundled creator keys")

    p_prof_prev = sp_prof.add_parser("preview", parents=[common], help="Verify and preview a .edopro-profile.zip bundle")
    p_prof_prev.add_argument("path", help="Path to .edopro-profile.zip bundle")
    p_prof_prev.add_argument("--passphrase", default=None, help="Optional passphrase to verify encrypted creator keys")

    p_prof_imp = sp_prof.add_parser("import", parents=[common], help="Import a .edopro-profile.zip bundle into the profile")
    p_prof_imp.add_argument("path", help="Path to .edopro-profile.zip bundle")
    p_prof_imp.add_argument("--mode", choices=("merge", "replace"), default="merge", help="Import mode (merge|replace)")
    p_prof_imp.add_argument("--passphrase", default=None, help="Passphrase to decrypt encrypted creator keys")
    p_prof_imp.add_argument("--overwrite-keys", action="store_true", help="Overwrite existing local creator keys in merge mode")

    # decks
    p_decks = sub.add_parser("decks", parents=[common], help="Manage .ydk decks and custom-card detection")
    sp_decks = p_decks.add_subparsers(dest="decks_cmd", required=True)
    sp_decks.add_parser("list", parents=[common], help="List .ydk decks in profile")
    p_dshow = sp_decks.add_parser("show", parents=[common], help="Show deck contents and card metadata")
    p_dshow.add_argument("deck_id", metavar="id", help="Deck ID")
    p_dimp = sp_decks.add_parser("import-ydk", parents=[common], help="Import a .ydk file into profile")
    p_dimp.add_argument("deck_id", metavar="id", help="Target deck ID")
    p_dimp.add_argument("file", help="Path to .ydk file (or '-' for stdin)")
    p_dexp = sp_decks.add_parser("export-ydk", parents=[common], help="Export a deck as .ydk")
    p_dexp.add_argument("deck_id", metavar="id", help="Deck ID")
    p_dexp.add_argument("--output", "-o", default=None, help="Optional output .ydk file path")
    p_ddel = sp_decks.add_parser("delete", parents=[common], help="Delete a deck")
    p_ddel.add_argument("deck_id", metavar="id", help="Deck ID")

    return parser


def _dispatch(service: StudioService, args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.command

    if cmd == "status":
        return service.status()

    if cmd == "rollback":
        return service.rollback()

    if cmd == "sync":
        return service.sync(
            source=args.source,
            creator_id=args.creator_id,
            pack_id=args.pack_id,
            source_url=args.source_url,
            pic_url=args.pic_url,
            vault_invite=args.vault_invite,
            policy=args.policy,
            allow_unsigned=not args.strict_sig,
            allow_key_rotation=args.allow_key_rotation,
            native_git=args.native_git,
            no_vendor_check=args.no_vendor_check,
        )

    if cmd == "packs":
        pc = args.packs_cmd
        if pc == "list":
            return service.packs_list()
        if pc == "subscribe":
            return service.packs_subscribe(
                args.source,
                creator_id=args.creator_id,
                pack_id=args.pack_id,
                source_url=args.source_url,
                pic_url=args.pic_url,
                vault_invite=args.vault_invite,
                policy=args.policy,
                allow_unsigned=not args.strict_sig,
                allow_key_rotation=args.allow_key_rotation,
                native_git=args.native_git,
                no_vendor_check=args.no_vendor_check,
            )
        if pc == "unsubscribe":
            return service.packs_unsubscribe(args.pack_key, remove_files=not args.keep_files)
        if pc == "info":
            return service.packs_info(args.pack_key)
        if pc == "conflicts":
            target = args.target
            if args.pack:
                return service.packs_conflicts(pack_ref=args.pack, no_vendor_check=args.no_vendor_check)
            if target and ("/" in target or "__" in target) and not Path(target).exists() and "://" not in target:
                return service.packs_conflicts(pack_ref=target, no_vendor_check=args.no_vendor_check)
            return service.packs_conflicts(source=target, no_vendor_check=args.no_vendor_check)
        if pc == "policy":
            overrides = None
            if args.overrides:
                ov_path = Path(args.overrides).expanduser()
                if ov_path.is_file():
                    overrides = json.loads(ov_path.read_text(encoding="utf-8"))
                else:
                    overrides = json.loads(args.overrides)
            return service.packs_set_policy(args.policy, manual_overrides=overrides, pack_key_str=args.pack)
        if pc == "settings":
            patch: dict[str, Any] = {}
            if args.allow_vanilla_lan_override is not None:
                patch["allow_vanilla_lan_override"] = _parse_bool_str(args.allow_vanilla_lan_override)
            if args.policy is not None:
                patch["conflict_policy"] = args.policy
            if args.oauth_client_id is not None:
                patch["github_oauth_client_id"] = args.oauth_client_id
            if args.github_app_client_id is not None:
                patch["github_app_client_id"] = args.github_app_client_id
            if args.p2p_tunnel_mode is not None:
                patch["p2p_tunnel_mode"] = args.p2p_tunnel_mode
            if args.p2p_relay_urls is not None:
                patch["p2p_relay_urls"] = args.p2p_relay_urls
            if not patch:
                return service.settings_get()
            return service.settings_update(patch)

    if cmd == "catalog":
        cc = args.catalog_cmd
        if cc == "fetch":
            return service.catalog_fetch(args.source)
        if cc == "subscribe":
            pack_ids = None
            if args.packs is not None and not args.all:
                pack_ids = [p.strip() for p in args.packs.split(",") if p.strip()]
            return service.catalog_subscribe(
                args.source,
                pack_ids=pack_ids,
                follow_new_packs=args.follow_new,
                policy=args.policy,
                allow_unsigned=not args.strict_sig,
                no_vendor_check=args.no_vendor_check,
            )

    if cmd == "friends":
        fc = args.friends_cmd
        if fc == "list":
            return service.friends_list()
        if fc == "add":
            return service.friends_add(args.friend_id, args.source, pic_url=args.pic_url, note=args.note)
        if fc == "remove":
            return service.friends_remove(args.friend_id)
        if fc == "import":
            return service.friends_import(args.path_or_url)
        if fc == "import-vault":
            return service.friends_import_vault(args.invite_code, pack_key_override=args.pack)

    if cmd == "trust":
        tc = args.trust_cmd
        if tc == "list":
            return service.trust_list()
        if tc == "add":
            return service.trust_add(args.creator_id, display_name=args.display_name, note=args.note)
        if tc == "remove":
            return service.trust_remove(args.creator_id)

    if cmd == "match-temp":
        mc = args.mt_cmd
        if mc == "stage":
            return service.match_temp_stage(
                args.source,
                args.match_id,
                allow_untrusted=args.allow_untrusted,
                allow_unsigned=not args.strict_sig,
                creator_id=args.creator_id,
                pack_id=args.pack_id,
                vault_invite=args.vault_invite,
                no_vendor_check=args.no_vendor_check,
            )
        if mc == "promote":
            return service.match_temp_promote(args.match_id, args.pack_key, no_vendor_check=args.no_vendor_check)
        if mc == "purge":
            return service.match_temp_purge(match_id=args.match_id, max_age_seconds=args.max_age)

    if cmd == "replay":
        rc = args.replay_cmd
        if rc == "list":
            return service.replay_list()
        if rc == "archive":
            return service.replay_archive(args.match_id, args.replay_path)
        if rc == "extract":
            return service.replay_extract(args.replay_path)
        if rc == "cleanup":
            return service.replay_cleanup(args.replay_path)

    if cmd == "workspace":
        wc = args.ws_cmd
        if wc == "init":
            if args.second is not None:
                eff_creator_id = args.creator_id or args.first
                eff_pack_id = args.pack_id or args.second
            else:
                eff_creator_id = args.creator_id or None
                eff_pack_id = args.pack_id or args.first
            if not eff_pack_id:
                raise ValueError("pack_id is required")
            return service.workspace_init(
                eff_creator_id,
                eff_pack_id,
                display_name=args.display_name,
                pack_version=args.version,
                source_url=args.source_url,
                art_privacy=args.art_privacy,
                art_fallback_mode=args.art_fallback_mode,
            )
        if wc == "list":
            return service.workspace_list()
        if wc == "set-moved-to":
            return service.workspace_set_moved_to(args.pack_key, args.url)
        if wc == "build":
            return service.build_workspace_pack(args.pack_key, out_dir=args.out_dir)
        if wc == "refresh":
            return service.refresh_local(args.pack_key, no_vendor_check=args.no_vendor_check)
        if wc == "dep-updates":
            return service.workspace_dep_updates(args.pack_key)
        if wc == "upgrade-dep":
            return service.workspace_upgrade_dep(args.pack_key, args.dep_pack_key, args.block_id)

    if cmd == "cards":
        cc = args.cards_cmd
        if cc == "list":
            return service.list_cards(args.pack_key)
        if cc in ("create", "update"):
            payload = _read_json_arg(args.json_file, args.data)
            if cc == "create" and args.passcode is not None:
                payload["passcode"] = _parse_int_or_hex(args.passcode)
            for attr_name, field_name, is_int in (
                ("name", "name", False),
                ("card_type", "type", True),
                ("atk", "atk", True),
                ("defense", "def", True),
                ("level", "level", True),
                ("race", "race", True),
                ("attribute", "attribute", True),
                ("setcode", "setcode", True),
                ("effect_text", "effect_text", False),
            ):
                val = getattr(args, attr_name, None)
                if val is not None:
                    payload[field_name] = _parse_int_or_hex(val) if is_int else val
            if args.program_file:
                payload["visual_program"] = json.loads(_read_text_input(args.program_file))
            lua_src = _read_text_input(args.lua_file) if args.lua_file else None
            if cc == "create":
                return service.create_card(args.pack_key, payload, lua_source=lua_src)
            return service.update_card(args.pack_key, args.passcode, payload, lua_source=lua_src)
        if cc == "delete":
            return service.delete_card(args.pack_key, args.passcode)
        if cc == "import-art":
            return service.import_art(args.pack_key, args.passcode, src_path=args.image_path)
        if cc == "render-fallback":
            return service.render_fallback(args.pack_key, args.passcode)
        if cc == "verify":
            return service.verify_card(args.pack_key, args.passcode)

    if cmd == "blocks":
        bc = args.blocks_cmd
        if bc == "list":
            return service.blocks_list(
                category=args.category,
                source_pack=args.source_pack,
                pack_ref=args.pack,
            )
        if bc == "create":
            payload = _read_json_arg(args.json_file, args.data)
            if args.block_id is not None:
                payload["block_id"] = args.block_id
            if args.name is not None:
                payload["name"] = args.name
            if args.category is not None:
                payload["category"] = args.category
            if args.shape is not None:
                payload["shape"] = args.shape
            if args.lua_template is not None:
                payload["lua_template"] = args.lua_template
            if args.helper_module is not None:
                payload["helper_module"] = args.helper_module
            if args.helper_lua_file is not None:
                payload["helper_lua"] = _read_text_input(args.helper_lua_file)
            return service.blocks_create(args.pack_key, payload)

    if cmd == "visual":
        vc = args.visual_cmd
        if vc == "to-lua":
            prog = json.loads(_read_text_input(args.program_file))
            res = service.visual_to_lua(prog, pack_ref=args.pack)
            if args.out:
                Path(args.out).expanduser().write_text(res["lua"], encoding="utf-8")
            return res
        if vc == "from-lua":
            lua_src = _read_text_input(args.lua_file)
            res = service.visual_from_lua(
                lua_src, passcode=args.passcode, name=args.name, pack_ref=args.pack
            )
            if args.out:
                Path(args.out).expanduser().write_text(
                    json.dumps(res["program"], indent=2) + "\n", encoding="utf-8"
                )
            return res
        if vc == "to-psct":
            prog = json.loads(_read_text_input(args.program_file))
            res = service.visual_to_psct(prog, pack_ref=args.pack)
            if args.out:
                Path(args.out).expanduser().write_text(str(res.get("psct", "")), encoding="utf-8")
            return res
        if vc == "from-psct":
            if args.text is not None:
                psct_src = args.text
            elif args.psct_file is not None:
                psct_src = _read_text_input(args.psct_file)
            else:
                raise ValueError("Provide either psct_file or --text")
            res = service.visual_from_psct(
                psct_src, passcode=args.passcode, name=args.name, pack_ref=args.pack
            )
            if args.out:
                Path(args.out).expanduser().write_text(
                    json.dumps(res["program"], indent=2) + "\n", encoding="utf-8"
                )
            return res

    if cmd == "mechanics":
        mc = args.mech_cmd
        if mc == "list":
            return service.mechanics_list(args.pack)
        if mc == "save":
            payload = _read_json_arg(args.json_file, args.data)
            return service.mechanics_save(args.pack_key, payload)

    if cmd == "publish":
        pc = args.pub_cmd
        if pc == "auth-status":
            return service.publish_auth_status(check_remote=args.check_remote)
        if pc == "auth-start":
            return service.publish_auth_start(
                client_id=args.client_id,
                scopes=args.scopes,
                auth_mode=args.auth_mode,
            )
        if pc == "auth-poll":
            return service.publish_auth_poll(
                args.device_code,
                client_id=args.client_id,
                auth_mode=args.auth_mode,
            )
        if pc == "auth-pat":
            return service.publish_auth_pat(
                args.token,
                validate=not args.no_validate,
            )
        if pc == "release":
            return service.publish_pack(
                args.pack_key,
                owner=args.owner,
                repo_name=args.repo,
                tag=args.tag,
                pack_version=args.version,
                art_privacy=args.art_privacy,
                vault_repo=args.vault_repo,
                dry_run=args.dry_run,
            )
        if pc == "identity":
            return service.get_creator_identity()
        if pc == "key-export":
            res = service.creator_key_export(args.creator_id)
            if args.out:
                out_path = Path(args.out).expanduser()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(
                    json.dumps(res["keypair"], indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                try:
                    os.chmod(out_path, 0o600)
                except OSError:
                    pass
                res = {**res, "out_file": str(out_path)}
            return res
        if pc == "key-import":
            raw_key = json.loads(_read_text_input(args.file))
            if not isinstance(raw_key, dict):
                raise ValueError("Imported keypair file must contain a JSON object")
            if isinstance(raw_key.get("keypair"), dict) and "private_key" not in raw_key:
                raw_key = raw_key["keypair"]
            return service.creator_key_import(args.creator_id, raw_key)

    if cmd == "room":
        rc = args.room_cmd
        if rc == "host":
            use_p2p: bool | None = None
            if args.p2p and not args.no_p2p:
                use_p2p = True
            elif args.no_p2p and not args.p2p:
                use_p2p = False
            elif args.p2p and args.no_p2p:
                raise ValueError("--p2p and --no-p2p cannot be combined")
            return service.room_host_start(
                port=args.port,
                room_name=args.name,
                room_password=args.password,
                host_creator_id=args.creator_id,
                host_display_name=args.display_name,
                include_subscribed_packs=args.include_packs,
                try_upnp=not args.no_upnp,
                use_quick_tunnel=args.quick_tunnel,
                use_p2p_tunnel=use_p2p,
                p2p_no_default_relay=args.no_default_relay,
            )
        if rc == "stop":
            return service.room_host_stop()
        if rc == "status":
            return service.room_status(probe_port=args.probe_port)
        if rc == "decode":
            return service.room_decode(args.code)
        if rc == "join-tunnel":
            return service.room_join_tunnel_start(
                ticket=args.ticket,
                code=args.code,
                listen=args.listen,
                no_default_relay=args.no_default_relay,
            )
        if rc == "join-stop":
            return service.room_join_tunnel_stop()
        if rc == "join-status":
            return service.room_join_tunnel_status()

    if cmd == "official":
        oc = args.official_cmd
        if oc == "search":
            return service.search_official_cards(
                query=args.query,
                card_type=args.card_type,
                attribute=args.attribute,
                race=args.race,
                limit=args.limit,
                offset=args.offset,
                staples_only=args.staples_only,
            )
        if oc == "inspect":
            code = _parse_int_or_hex(args.passcode)
            if code is None or code <= 0:
                raise ValueError(f"Invalid passcode: {args.passcode!r}")
            return service.inspect_official_card(code)
        if oc == "clone":
            code = _parse_int_or_hex(args.passcode)
            if code is None or code <= 0:
                raise ValueError(f"Invalid passcode: {args.passcode!r}")
            return service.clone_official_card(code, args.workspace, new_name=args.name)
        if oc == "benchmark":
            return service.official_benchmark(
                limit=args.limit,
                staples_only=args.staples_only,
                verify_ocgcore=args.verify_ocgcore,
            )

    if cmd == "profile":
        pc = args.profile_cmd
        if pc == "export":
            if args.output is not None:
                return service.export_profile_bundle(
                    output_path=args.output,
                    include_keys=not args.no_keys,
                    include_workspaces=not args.no_workspaces,
                    include_decks=not args.no_decks,
                    include_replays=not args.no_replays,
                    include_auth_token=args.include_auth_token,
                    passphrase=args.passphrase,
                    include_base64=False,
                )
            res = service.export_profile_bundle(
                include_keys=not args.no_keys,
                include_workspaces=not args.no_workspaces,
                include_decks=not args.no_decks,
                include_replays=not args.no_replays,
                include_auth_token=args.include_auth_token,
                passphrase=args.passphrase,
                include_base64=True,
            )
            raw_bytes = base64.b64decode(res.pop("bundle_b64"))
            dest = Path(res["filename"]).resolve()
            dest.write_bytes(raw_bytes)
            res["output_path"] = str(dest)
            return res
        if pc == "preview":
            return service.preview_profile_bundle(
                bundle_path=args.path,
                passphrase=args.passphrase,
            )
        if pc == "import":
            return service.import_profile_bundle(
                bundle_path=args.path,
                mode=args.mode,
                passphrase=args.passphrase,
                overwrite_existing_keys=args.overwrite_keys,
            )

    if cmd == "decks":
        dc = args.decks_cmd
        if dc == "list":
            return service.decks_list()
        if dc == "show":
            return service.decks_get(args.deck_id)
        if dc == "import-ydk":
            ydk_text = _read_text_input(args.file)
            return service.decks_import_ydk(args.deck_id, ydk_text)
        if dc == "export-ydk":
            res = service.decks_export_ydk(args.deck_id)
            if args.output is not None:
                dest = Path(args.output).expanduser().resolve()
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(res["ydk"], encoding="utf-8")
                res = {**res, "output_path": str(dest)}
            return res
        if dc == "delete":
            return service.decks_delete(args.deck_id)

    raise ValueError(f"Unsupported command: {cmd!r}")


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        global_opts, cleaned_argv = _extract_global_flags(raw_argv)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    parser = _build_parser()
    args = parser.parse_args(cleaned_argv)

    use_json = bool(global_opts["json"]) if global_opts["json"] is not None else False
    profile = global_opts["profile"] or DEFAULT_PROFILE
    vendor_dir = global_opts["vendor_dir"]

    try:
        service = StudioService(profile=profile, vendor_dir=vendor_dir)
        result = _dispatch(service, args)
    except TrustRequiredError as exc:
        err_payload = {"ok": False, **exc.to_dict()}
        if use_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"Trust required: {exc}", file=sys.stderr)
        return 3
    except SecurityError as exc:
        err_payload = {
            "ok": False,
            "error": exc.reason,
            "pack_key": exc.pack_key,
            "message": str(exc),
        }
        if use_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"Security error ({exc.reason}): {exc}", file=sys.stderr)
        return 4
    except (ConflictError, ConflictPromptRequired) as exc:
        err_payload = {
            "ok": False,
            "error": "conflict_prompt_required"
            if isinstance(exc, ConflictPromptRequired)
            else "conflict",
            "message": str(exc),
            "report": exc.report,
        }
        if use_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"Conflict error: {exc}", file=sys.stderr)
        return 5
    except (
        KeyError,
        FileNotFoundError,
        PermissionError,
        ValueError,
        TypeError,
        NotImplementedError,
        json.JSONDecodeError,
        GitHubAuthError,
        GitHubReleaseError,
        ArtVaultError,
        RuntimeError,
    ) as exc:
        err_payload = {
            "ok": False,
            "error": type(exc).__name__,
            "message": str(exc),
        }
        if use_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1

    if use_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(_format_human(result))
    return 0


__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
