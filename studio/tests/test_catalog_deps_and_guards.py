"""Tests for multi-pack creator catalogs, pinned dependency update notices, dual GitHub auth,
pack-scoped mechanics vocabulary disambiguation, and Option 5A safeguard settings/server/CLI parity.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from typing import Any
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio import cli as studio_cli
from studio.compiler.blocks_builtin import BlockRegistry
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import validate_lua_syntax
from studio.compiler.verifier import TYPE_EFFECT, TYPE_MONSTER, _has_ocg_bridge, verify_card_in_engine
from studio.core.paths import PACKS_DIR_REL, REPO_ROOT, ROES_ROOT
from studio.core.registry import inspect_pack_dir
from studio.core.schemas import extract_mechanics_vocab
from studio.core.sync_engine import (
    check_dependency_updates,
    fetch_creator_catalog,
    get_settings,
    get_status,
    load_state,
    subscribe_creator_packs,
    sync_all,
    update_settings,
    upgrade_dependency_pin,
)
from studio.publish.github_auth import (
    AUTH_MODE_GH_CLI,
    AUTH_MODE_GITHUB_APP,
    AUTH_MODE_OAUTH_APP,
    AUTH_MODE_PAT,
    get_auth_capabilities,
    get_github_app_install_url,
    list_user_installations,
    load_github_token_record,
    poll_device_flow,
    resolve_github_auth,
    save_github_token,
    save_pat_token,
    start_device_flow,
    validate_pat,
)
from studio.publish.github_release import (
    build_publishable_bundle,
    publish_to_github_release,
)
from studio.server import StudioHTTPServer, StudioService, create_studio_server

_CDB_SCHEMA = """
CREATE TABLE datas (
    id INTEGER PRIMARY KEY,
    ot INTEGER,
    alias INTEGER,
    setcode INTEGER,
    type INTEGER,
    atk INTEGER,
    def INTEGER,
    level INTEGER,
    race INTEGER,
    attribute INTEGER,
    category INTEGER
);
CREATE TABLE texts (
    id INTEGER PRIMARY KEY,
    name TEXT,
    desc TEXT,
    str1 TEXT, str2 TEXT, str3 TEXT, str4 TEXT,
    str5 TEXT, str6 TEXT, str7 TEXT, str8 TEXT,
    str9 TEXT, str10 TEXT, str11 TEXT, str12 TEXT,
    str13 TEXT, str14 TEXT, str15 TEXT, str16 TEXT
);
"""


class _MockHttpResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> _MockHttpResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _make_fake_png(tag: bytes) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + tag


def _build_pack_source_dir(
    pack_dir: Path,
    *,
    passcodes: tuple[int, ...],
    card_prefix: str,
    setcode: int = 0x8310,
    setcode_name: str = "Catalog",
    extra_scripts: dict[str, str] | None = None,
    blocks: list[dict[str, Any]] | None = None,
    mechanics: dict[str, Any] | None = None,
) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    cdb_path = pack_dir / f"{setcode_name.lower()}.cdb"
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(_CDB_SCHEMA)
        for idx, code in enumerate(passcodes, start=1):
            conn.execute(
                "INSERT INTO datas VALUES (?, 3, 0, ?, ?, 1800, 1200, 4, 1, 16, 0)",
                (code, setcode, TYPE_MONSTER | TYPE_EFFECT),
            )
            conn.execute(
                "INSERT INTO texts VALUES (?, ?, ?, " + ", ".join("''" for _ in range(16)) + ")",
                (code, f"{card_prefix} {idx}", f"Effect of {card_prefix} {idx}."),
            )
        conn.commit()
    finally:
        conn.close()

    (pack_dir / "strings.conf").write_text(
        f"!setname 0x{setcode:04x} {setcode_name}\n", encoding="utf-8"
    )
    script_dir = pack_dir / "script"
    script_dir.mkdir(parents=True, exist_ok=True)
    for code in passcodes:
        (script_dir / f"c{code}.lua").write_text(
            f"-- {card_prefix} {code}\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n",
            encoding="utf-8",
        )
    if extra_scripts:
        for fname, content in extra_scripts.items():
            (script_dir / fname).write_text(content, encoding="utf-8")

    pics_dir = pack_dir / "pics"
    pics_dir.mkdir(parents=True, exist_ok=True)
    for idx, code in enumerate(passcodes, start=1):
        (pics_dir / f"{code}.png").write_bytes(_make_fake_png(f"{card_prefix}-{idx}".encode("ascii")))

    if blocks:
        blocks_dir = pack_dir / "blocks"
        blocks_dir.mkdir(parents=True, exist_ok=True)
        for blk in blocks:
            bid = str(blk["block_id"])
            (blocks_dir / f"{bid}.block.json").write_text(
                json.dumps(blk, indent=2) + "\n", encoding="utf-8"
            )

    if mechanics is not None:
        (pack_dir / "mechanics.json").write_text(
            json.dumps(mechanics, indent=2) + "\n", encoding="utf-8"
        )


class _MockGitHubReleaseServer:
    """In-memory mock GitHub Releases + raw download transport for multi-pack catalog tests."""

    def __init__(self) -> None:
        self.repos: set[tuple[str, str]] = set()
        self.releases: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.assets_by_id: dict[int, tuple[str, str, str, str, bytes]] = {}
        self.downloads: dict[str, bytes] = {}
        self._next_release_id = 100
        self._next_asset_id = 1000

    def register_download(self, url: str, payload: bytes) -> None:
        self.downloads[url] = payload

    def http_fn(self, req: Any, **_kwargs: Any) -> _MockHttpResponse:
        url = req.full_url
        method = req.get_method()

        if method == "GET" and url in self.downloads:
            return _MockHttpResponse(200, self.downloads[url])

        parsed = urllib.parse.urlsplit(url)
        path = parsed.path

        if parsed.netloc == "api.github.com":
            # /repos/{owner}/{repo}
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "repos" and method == "GET":
                owner, repo = parts[1], parts[2]
                if (owner, repo) in self.repos:
                    return _MockHttpResponse(200, json.dumps({"id": 1, "name": repo}).encode("utf-8"))
                return _MockHttpResponse(404, json.dumps({"message": "Not Found"}).encode("utf-8"))

            if parts == ["user", "repos"] and method == "POST":
                body = json.loads((req.data or b"{}").decode("utf-8"))
                repo_name = str(body.get("name") or "edopro-custom-packs")
                # Register under all known owners or generic; ensure_release_repo checks caller owner.
                return _MockHttpResponse(201, json.dumps({"id": 2, "name": repo_name}).encode("utf-8"))

            # /repos/{owner}/{repo}/releases/tags/{tag}
            if len(parts) == 6 and parts[0] == "repos" and parts[3] == "releases" and parts[4] == "tags" and method == "GET":
                owner, repo, tag = parts[1], parts[2], urllib.parse.unquote(parts[5])
                rel = self.releases.get((owner, repo, tag))
                if rel is None:
                    return _MockHttpResponse(404, json.dumps({"message": "Not Found"}).encode("utf-8"))
                return _MockHttpResponse(200, json.dumps(rel).encode("utf-8"))

            # /repos/{owner}/{repo}/releases
            if len(parts) == 4 and parts[0] == "repos" and parts[3] == "releases" and method == "POST":
                owner, repo = parts[1], parts[2]
                self.repos.add((owner, repo))
                body = json.loads((req.data or b"{}").decode("utf-8"))
                tag = str(body["tag_name"])
                rel_id = self._next_release_id
                self._next_release_id += 1
                rel = {
                    "id": rel_id,
                    "tag_name": tag,
                    "html_url": f"https://github.com/{owner}/{repo}/releases/tag/{tag}",
                    "upload_url": f"https://uploads.github.com/repos/{owner}/{repo}/releases/{rel_id}/assets{{?name,label}}",
                    "assets": [],
                }
                self.releases[(owner, repo, tag)] = rel
                return _MockHttpResponse(201, json.dumps(rel).encode("utf-8"))

            # DELETE /repos/{owner}/{repo}/releases/assets/{asset_id}
            if len(parts) == 6 and parts[0] == "repos" and parts[3] == "releases" and parts[4] == "assets" and method == "DELETE":
                asset_id = int(parts[5])
                info = self.assets_by_id.pop(asset_id, None)
                if info is not None:
                    owner, repo, tag, asset_name, _ = info
                    rel = self.releases.get((owner, repo, tag))
                    if rel is not None:
                        rel["assets"] = [a for a in rel["assets"] if a.get("id") != asset_id]
                    self.downloads.pop(f"https://github.com/{owner}/{repo}/releases/download/{tag}/{asset_name}", None)
                    if tag == "latest":
                        self.downloads.pop(f"https://github.com/{owner}/{repo}/releases/latest/download/{asset_name}", None)
                return _MockHttpResponse(204, b"")

        # POST https://uploads.github.com/repos/{owner}/{repo}/releases/{rel_id}/assets?name=...
        if parsed.netloc == "uploads.github.com" and method == "POST":
            parts = [p for p in path.split("/") if p]
            owner, repo, rel_id_str = parts[1], parts[2], parts[4]
            rel_id = int(rel_id_str)
            qs = urllib.parse.parse_qs(parsed.query)
            asset_name = urllib.parse.unquote(qs["name"][0])
            payload = bytes(req.data or b"")

            target_rel: dict[str, Any] | None = None
            target_tag = ""
            for (o, r, t), rel in self.releases.items():
                if o == owner and r == repo and rel["id"] == rel_id:
                    target_rel = rel
                    target_tag = t
                    break
            if target_rel is None:
                return _MockHttpResponse(404, b"{}")

            asset_id = self._next_asset_id
            self._next_asset_id += 1
            dl_url = (
                f"https://github.com/{owner}/{repo}/releases/latest/download/{asset_name}"
                if target_tag == "latest"
                else f"https://github.com/{owner}/{repo}/releases/download/{target_tag}/{asset_name}"
            )
            asset_meta = {
                "id": asset_id,
                "name": asset_name,
                "size": len(payload),
                "browser_download_url": dl_url,
            }
            target_rel["assets"].append(asset_meta)
            self.assets_by_id[asset_id] = (owner, repo, target_tag, asset_name, payload)
            self.downloads[f"https://github.com/{owner}/{repo}/releases/download/{target_tag}/{asset_name}"] = payload
            if target_tag == "latest":
                self.downloads[f"https://github.com/{owner}/{repo}/releases/latest/download/{asset_name}"] = payload
            return _MockHttpResponse(201, json.dumps(asset_meta).encode("utf-8"))

        return _MockHttpResponse(404, json.dumps({"message": "Not Found"}).encode("utf-8"))


def _json_request(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    req_headers: dict[str, str] = {"Connection": "close"}
    if token is not None:
        req_headers["X-Studio-Token"] = token
    body_bytes: bytes | None = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
        req_headers["Content-Length"] = str(len(body_bytes))

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body_bytes, headers=req_headers)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        payload = json.loads(resp.read().decode("utf-8"))
        return resp.status, resp_headers, payload
    finally:
        conn.close()


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = studio_cli.main(argv)
    stdout_text = out_buf.getvalue().strip()
    if not stdout_text:
        raise AssertionError(f"CLI produced empty stdout for {argv!r}; stderr={err_buf.getvalue()!r}")
    parsed = json.loads(stdout_text)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON object from CLI, got {type(parsed).__name__}")
    return rc, parsed


class TestCatalogDepsAuthVocabAndGuards(unittest.TestCase):
    """Comprehensive tests for multi-pack catalogs, pinned dependencies, dual auth, and guards."""

    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            server.service.room_host_stop()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return server

    def test_multi_pack_creator_catalog_select_one_or_all_and_follow_new(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_p2_14_cat_") as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir(parents=True, exist_ok=True)
            key_dir = root / "keys"

            gh = _MockGitHubReleaseServer()
            gh.repos.add(("friend-multi", "edopro-custom-packs"))
            gh.repos.add(("friend-static", "edopro-custom-packs"))

            # Publish pack-alpha and pack-beta for friend-multi.
            alpha_src = root / "alpha_src"
            _build_pack_source_dir(
                alpha_src,
                passcodes=(990110001,),
                card_prefix="Alpha Knight",
                setcode=0x8311,
                setcode_name="Alpha",
            )
            alpha_bundle = build_publishable_bundle(
                alpha_src,
                creator_id="friend-multi",
                pack_id="pack-alpha",
                out_dir=root / "dist_alpha",
                key_dir=key_dir,
                pack_version="1.0.0",
                display_name="Pack Alpha",
            )
            publish_to_github_release(
                "tok-multi",
                "friend-multi",
                "edopro-custom-packs",
                "pack-alpha-v1.0.0",
                alpha_bundle,
                http_fn=gh.http_fn,
                update_catalog=True,
                pack_description="First independent pack",
            )

            beta_src = root / "beta_src"
            _build_pack_source_dir(
                beta_src,
                passcodes=(990110002,),
                card_prefix="Beta Mage",
                setcode=0x8312,
                setcode_name="Beta",
            )
            beta_bundle = build_publishable_bundle(
                beta_src,
                creator_id="friend-multi",
                pack_id="pack-beta",
                out_dir=root / "dist_beta",
                key_dir=key_dir,
                pack_version="1.0.0",
                display_name="Pack Beta",
            )
            publish_to_github_release(
                "tok-multi",
                "friend-multi",
                "edopro-custom-packs",
                "pack-beta-v1.0.0",
                beta_bundle,
                http_fn=gh.http_fn,
                update_catalog=True,
                pack_description="Second independent pack",
            )

            # Second creator with follow_new_packs=False to prove auto-subscribe only runs when enabled.
            static_src_1 = root / "static_src_1"
            _build_pack_source_dir(
                static_src_1,
                passcodes=(990220001,),
                card_prefix="Static Golem",
                setcode=0x8321,
                setcode_name="StaticOne",
            )
            static_bundle_1 = build_publishable_bundle(
                static_src_1,
                creator_id="friend-static",
                pack_id="pack-static-one",
                out_dir=root / "dist_s1",
                key_dir=key_dir,
                pack_version="1.0.0",
            )
            publish_to_github_release(
                "tok-static",
                "friend-static",
                "edopro-custom-packs",
                "pack-static-one-v1.0.0",
                static_bundle_1,
                http_fn=gh.http_fn,
                update_catalog=True,
            )

            # Single pack.json fallback repo (no creator-index.json).
            solo_src = root / "solo_src"
            _build_pack_source_dir(
                solo_src,
                passcodes=(990330001,),
                card_prefix="Solo Dragon",
                setcode=0x8331,
                setcode_name="Solo",
            )
            solo_bundle = build_publishable_bundle(
                solo_src,
                creator_id="single-creator",
                pack_id="solo-pack",
                out_dir=root / "dist_solo",
                key_dir=key_dir,
                pack_version="1.0.0",
                display_name="Solo Pack",
            )
            gh.register_download(
                "https://github.com/single-creator/edopro-custom-packs/releases/latest/download/pack.json",
                Path(solo_bundle["pack_json_path"]).read_bytes(),
            )

            # 1. fetch_creator_catalog sees both packs AND wraps single pack.json fallback.
            cat_multi = fetch_creator_catalog("friend-multi", http_fn=gh.http_fn)
            self.assertEqual(cat_multi["creator_id"], "friend-multi")
            self.assertFalse(cat_multi["fallback_single_pack"])
            self.assertEqual(
                {p["pack_id"] for p in cat_multi["packs"]},
                {"pack-alpha", "pack-beta"},
            )

            cat_solo = fetch_creator_catalog("single-creator", http_fn=gh.http_fn)
            self.assertTrue(cat_solo["fallback_single_pack"])
            self.assertEqual(cat_solo["creator_id"], "single-creator")
            self.assertEqual(len(cat_solo["packs"]), 1)
            self.assertEqual(cat_solo["packs"][0]["pack_key"], "single-creator/solo-pack")

            # 2. Subscribe ONLY to ["pack-alpha"] with follow_new_packs=False.
            sub_one = subscribe_creator_packs(
                profile,
                "friend-multi",
                pack_ids=["pack-alpha"],
                follow_new_packs=False,
                http_fn=gh.http_fn,
                allow_unsigned=False,
                no_vendor_check=True,
            )
            self.assertEqual(sub_one["subscribed"], ["friend-multi/pack-alpha"])
            self.assertFalse(sub_one["follow_new_packs"])

            state_after_one = load_state(profile)
            self.assertIn("friend-multi/pack-alpha", state_after_one["subscriptions"])
            self.assertNotIn("friend-multi/pack-beta", state_after_one["subscriptions"])
            self.assertTrue((profile / PACKS_DIR_REL / "friend-multi__pack-alpha").is_dir())
            self.assertFalse((profile / PACKS_DIR_REL / "friend-multi__pack-beta").exists())
            self.assertFalse(state_after_one["followed_creators"]["friend-multi"]["auto_subscribe_new"])
            self.assertNotIn(
                "friend-multi",
                get_settings(profile)["settings"]["auto_subscribe_followed_creators"],
            )

            # Subscribe friend-static with follow_new_packs=False as control.
            subscribe_creator_packs(
                profile,
                "friend-static",
                pack_ids=["pack-static-one"],
                follow_new_packs=False,
                http_fn=gh.http_fn,
                allow_unsigned=False,
                no_vendor_check=True,
            )

            # 3. Subscribe all with follow_new_packs=True -> both friend-multi packs installed.
            sub_all = subscribe_creator_packs(
                profile,
                "friend-multi",
                pack_ids=None,
                follow_new_packs=True,
                http_fn=gh.http_fn,
                allow_unsigned=False,
                no_vendor_check=True,
            )
            self.assertEqual(
                set(sub_all["subscribed"]),
                {"friend-multi/pack-alpha", "friend-multi/pack-beta"},
            )
            self.assertTrue(sub_all["follow_new_packs"])

            state_after_all = load_state(profile)
            self.assertIn("friend-multi/pack-alpha", state_after_all["subscriptions"])
            self.assertIn("friend-multi/pack-beta", state_after_all["subscriptions"])
            self.assertTrue((profile / PACKS_DIR_REL / "friend-multi__pack-beta").is_dir())
            self.assertTrue(state_after_all["followed_creators"]["friend-multi"]["auto_subscribe_new"])
            self.assertIn(
                "friend-multi",
                get_settings(profile)["settings"]["auto_subscribe_followed_creators"],
            )

            # 4. Publish pack-gamma (friend-multi) AND pack-static-two (friend-static) -> sync_all.
            gamma_src = root / "gamma_src"
            _build_pack_source_dir(
                gamma_src,
                passcodes=(990110003,),
                card_prefix="Gamma Wyvern",
                setcode=0x8313,
                setcode_name="Gamma",
            )
            gamma_bundle = build_publishable_bundle(
                gamma_src,
                creator_id="friend-multi",
                pack_id="pack-gamma",
                out_dir=root / "dist_gamma",
                key_dir=key_dir,
                pack_version="1.0.0",
                display_name="Pack Gamma",
            )
            publish_to_github_release(
                "tok-multi",
                "friend-multi",
                "edopro-custom-packs",
                "pack-gamma-v1.0.0",
                gamma_bundle,
                http_fn=gh.http_fn,
                update_catalog=True,
                pack_description="Newly published third pack",
            )

            static_src_2 = root / "static_src_2"
            _build_pack_source_dir(
                static_src_2,
                passcodes=(990220002,),
                card_prefix="Static Sentinel",
                setcode=0x8322,
                setcode_name="StaticTwo",
            )
            static_bundle_2 = build_publishable_bundle(
                static_src_2,
                creator_id="friend-static",
                pack_id="pack-static-two",
                out_dir=root / "dist_s2",
                key_dir=key_dir,
                pack_version="1.0.0",
            )
            publish_to_github_release(
                "tok-static",
                "friend-static",
                "edopro-custom-packs",
                "pack-static-two-v1.0.0",
                static_bundle_2,
                http_fn=gh.http_fn,
                update_catalog=True,
            )

            sync_res = sync_all(
                profile,
                http_fn=gh.http_fn,
                allow_unsigned=False,
                no_vendor_check=True,
            )
            self.assertTrue(sync_res["ok"])
            self.assertEqual(sync_res["auto_subscribed"], ["friend-multi/pack-gamma"])

            final_state = load_state(profile)
            self.assertIn("friend-multi/pack-gamma", final_state["subscriptions"])
            self.assertTrue((profile / PACKS_DIR_REL / "friend-multi__pack-gamma").is_dir())
            self.assertNotIn("friend-static/pack-static-two", final_state["subscriptions"])
            self.assertFalse((profile / PACKS_DIR_REL / "friend-static__pack-static-two").exists())

    def test_pinned_dependency_vendored_fallback_and_non_breaking_update_notice(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_p2_14_deps_") as tmp:
            root = Path(tmp)
            profile_b = root / "profile_b"
            profile_b.mkdir(parents=True, exist_ok=True)
            key_dir = root / "keys"

            roes_undying_path = ROES_ROOT / "blocks" / "roes_undying.block.json"
            roes_undying_base = json.loads(roes_undying_path.read_text(encoding="utf-8"))
            roes_mantle_v1_lua = (ROES_ROOT / "scripts" / "roes_mantle.lua").read_text(
                encoding="utf-8"
            )
            roes_mantle_v1_lua = "-- Creator A roes_mantle v1.0.0\n" + roes_mantle_v1_lua

            def _make_undying_block(version: str, helper_lua: str, release_notes: str = "") -> dict[str, Any]:
                blk = {
                    "schema_version": 1,
                    "version": version,
                    "block_id": "undying",
                    "source_pack": "creator-a/roes",
                    "name": "Undying",
                    "category": "custom_mechanic",
                    "shape": "linear_block",
                    "description": roes_undying_base["description"],
                    "inputs": list(roes_undying_base["inputs"]),
                    "branches": [],
                    "lua_template": roes_undying_base["lua_template"],
                    "psct_template": roes_undying_base["psct_template"],
                    "psct_patterns": list(roes_undying_base["psct_patterns"]),
                    "helper_module": "roes_mantle.lua",
                    "helper_lua": helper_lua,
                    "reverse_patterns": list(roes_undying_base["reverse_patterns"]),
                    "derived_from": {"pack_id": "creator-a/roes", "block_id": "undying"},
                }
                if release_notes:
                    blk["release_notes"] = release_notes
                payload = json.dumps(blk, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                blk["sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                return blk

            undying_v1 = _make_undying_block("1.0.0", roes_mantle_v1_lua)
            v1_sha = undying_v1["sha256"]

            # Remote HTTP state for Creator A's pack (initially v1.0.0, later v2.0.0).
            creator_a_base_url = "https://example.invalid/creator-a/roes"
            creator_a_pack_url = f"{creator_a_base_url}/pack.json"

            creator_a_src_v1 = root / "creator_a_v1"
            _build_pack_source_dir(
                creator_a_src_v1,
                passcodes=(990410001,),
                card_prefix="Creator A Unrelated",
                setcode=0x8401,
                setcode_name="CreatorARoes",
                extra_scripts={"roes_mantle.lua": roes_mantle_v1_lua},
                blocks=[undying_v1],
            )
            bundle_a_v1 = build_publishable_bundle(
                creator_a_src_v1,
                creator_id="creator-a",
                pack_id="roes",
                out_dir=root / "dist_a_v1",
                key_dir=key_dir,
                pack_version="1.0.0",
                source_url=creator_a_pack_url,
                blocks=[undying_v1],
            )
            remote_blobs: dict[str, bytes] = {
                creator_a_pack_url: Path(bundle_a_v1["pack_json_path"]).read_bytes(),
                f"{creator_a_base_url}/script/roes_mantle.lua": roes_mantle_v1_lua.encode("utf-8"),
            }

            def mock_http(req: Any, **_kwargs: Any) -> _MockHttpResponse:
                url = req.full_url
                if url in remote_blobs:
                    return _MockHttpResponse(200, remote_blobs[url])
                return _MockHttpResponse(404, b"{}")

            # Creator B initializes a workspace pack pinned to creator-a/roes:undying@1.0.0 with vendored roes_mantle.lua.
            svc_b = StudioService(profile=profile_b)
            init_b = svc_b.workspace_init("creator-b", "pack-b", display_name="Pack B")
            ws_b = Path(init_b["workspace_dir"])

            (ws_b / "blocks" / "undying.block.json").write_text(
                json.dumps(undying_v1, indent=2) + "\n", encoding="utf-8"
            )
            (ws_b / "scripts" / "roes_mantle.lua").write_text(
                roes_mantle_v1_lua, encoding="utf-8"
            )

            manifest_b = json.loads((ws_b / "manifest.json").read_text(encoding="utf-8"))
            manifest_b["pinned_dependencies"] = [
                {
                    "pack_key": "creator-a/roes",
                    "block_id": "undying",
                    "pinned_version": "1.0.0",
                    "pinned_sha256": v1_sha,
                    "bundled_fallback": True,
                    "source_url": creator_a_pack_url,
                }
            ]
            (ws_b / "manifest.json").write_text(
                json.dumps(manifest_b, indent=2) + "\n", encoding="utf-8"
            )

            # Create Creator B's card using Creator A's pinned block.
            card_b_prog = {
                "version": 1,
                "name": "B's Eternal Phoenix",
                "effects": [
                    {
                        "effect_id": "e1",
                        "description_index": None,
                        "category": "custom",
                        "operations": [
                            {
                                "block_id": "creator-a/roes:undying",
                                "params": {"target": "c", "delay_turns": 2, "unnegatable": True},
                            }
                        ],
                    }
                ],
            }
            created_b = svc_b.create_card(
                "creator-b/pack-b",
                {
                    "name": "B's Eternal Phoenix",
                    "type": TYPE_MONSTER | TYPE_EFFECT,
                    "atk": 2000,
                    "def": 1500,
                    "level": 5,
                    "race": 512,
                    "attribute": 4,
                    "visual_program": card_b_prog,
                },
            )
            code_b = int(created_b["passcode"])

            # Verify isolated pinned fallback resolution works without subscribing to Creator A.
            isolated_reg = BlockRegistry(pack_dirs=[ws_b], include_defaults=False)
            resolved_blk = isolated_reg.resolve_with_pinned_fallbacks(
                "creator-a/roes:undying@1.0.0",
                pinned_blocks=[undying_v1],
            )
            self.assertIsNotNone(resolved_blk)
            assert resolved_blk is not None
            self.assertEqual(resolved_blk.helper_module, "roes_mantle.lua")
            self.assertIn("Creator A roes_mantle v1.0.0", resolved_blk.helper_lua or "")

            lua_b, _ = compile_program_to_lua(
                {**card_b_prog, "passcode": code_b}, block_registry=isolated_reg
            )
            self.assertEqual(validate_lua_syntax(lua_b), [])
            self.assertIn('Duel.LoadScript("roes_mantle.lua")', lua_b)
            self.assertIn("ROES.RegisterUndying(c,2,true)", lua_b)

            build_b = svc_b.build_workspace_pack("creator-b/pack-b")
            self.assertEqual(build_b["card_count"], 1)
            build_dir_b = Path(build_b["build_dir"])
            self.assertTrue((build_dir_b / "script" / "roes_mantle.lua").is_file())
            self.assertIn(
                "Creator A roes_mantle v1.0.0",
                (build_dir_b / "script" / "roes_mantle.lua").read_text(encoding="utf-8"),
            )

            # Verify Creator B's CDB does NOT contain Creator A's unrelated cards.
            conn = sqlite3.connect(build_b["cdb_path"])
            try:
                cdb_ids = {row[0] for row in conn.execute("SELECT id FROM datas").fetchall()}
            finally:
                conn.close()
            self.assertEqual(cdb_ids, {code_b})
            self.assertNotIn(990410001, cdb_ids)
            self.assertEqual(load_state(profile_b)["subscriptions"], {})

            if _has_ocg_bridge():
                verify_res = verify_card_in_engine(
                    {
                        "passcode": code_b,
                        "name": "B's Eternal Phoenix",
                        "type": TYPE_MONSTER | TYPE_EFFECT,
                        "atk": 2000,
                        "def": 1500,
                        "level": 5,
                        "race": 512,
                        "attribute": 4,
                    },
                    lua_b,
                )
                self.assertTrue(verify_res["ok"], verify_res["errors"])

            # Creator A publishes v2.0.0 with changed SHA-256, release notes, and another unrelated card.
            roes_mantle_v2_lua = roes_mantle_v1_lua.replace(
                "-- Creator A roes_mantle v1.0.0",
                "-- Creator A roes_mantle v2.0.0 (grave-lock safeguard)",
            )
            undying_v2 = _make_undying_block(
                "2.0.0",
                roes_mantle_v2_lua,
                release_notes="v2.0.0: Added grave-lock safeguard to Undying return.",
            )
            v2_sha = undying_v2["sha256"]
            self.assertNotEqual(v1_sha, v2_sha)

            creator_a_src_v2 = root / "creator_a_v2"
            _build_pack_source_dir(
                creator_a_src_v2,
                passcodes=(990410001, 990410002),
                card_prefix="Creator A Unrelated",
                setcode=0x8401,
                setcode_name="CreatorARoes",
                extra_scripts={"roes_mantle.lua": roes_mantle_v2_lua},
                blocks=[undying_v2],
            )
            bundle_a_v2 = build_publishable_bundle(
                creator_a_src_v2,
                creator_id="creator-a",
                pack_id="roes",
                out_dir=root / "dist_a_v2",
                key_dir=key_dir,
                pack_version="2.0.0",
                source_url=creator_a_pack_url,
                blocks=[undying_v2],
            )
            remote_blobs[creator_a_pack_url] = Path(bundle_a_v2["pack_json_path"]).read_bytes()
            remote_blobs[f"{creator_a_base_url}/script/roes_mantle.lua"] = roes_mantle_v2_lua.encode("utf-8")

            # check_dependency_updates detects 1.0.0 -> 2.0.0 WITHOUT mutating pinned_dependencies.
            notices = check_dependency_updates(profile_b, "creator-b/pack-b", http_fn=mock_http)
            self.assertTrue(notices["ok"])
            self.assertTrue(notices["has_updates"])
            self.assertEqual(notices["checked_count"], 1)
            self.assertEqual(len(notices["updates"]), 1)
            upd = notices["updates"][0]
            self.assertEqual(upd["pack_key"], "creator-a/roes")
            self.assertEqual(upd["block_id"], "undying")
            self.assertEqual(upd["pinned_version"], "1.0.0")
            self.assertEqual(upd["latest_version"], "2.0.0")
            self.assertEqual(upd["pinned_sha256"], v1_sha)
            self.assertEqual(upd["latest_sha256"], v2_sha)
            self.assertIn("grave-lock safeguard", upd["release_notes"])
            self.assertIn("1.0.0 -> 2.0.0", upd["breaking_hint"])

            # Verify non-mutation: manifest pin and vendored helper remain v1.0.0.
            manifest_after_check = json.loads((ws_b / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest_after_check["pinned_dependencies"][0]["pinned_version"], "1.0.0")
            self.assertEqual(manifest_after_check["pinned_dependencies"][0]["pinned_sha256"], v1_sha)
            self.assertIn(
                "Creator A roes_mantle v1.0.0",
                (ws_b / "scripts" / "roes_mantle.lua").read_text(encoding="utf-8"),
            )
            self.assertEqual(load_state(profile_b)["subscriptions"], {})

            # Explicit upgrade_dependency_pin updates pin + vendored helper and flags ready_for_engine_verify.
            up_res = upgrade_dependency_pin(
                profile_b,
                "creator-b/pack-b",
                "creator-a/roes",
                "undying",
                http_fn=mock_http,
            )
            self.assertTrue(up_res["ok"])
            self.assertTrue(up_res["ready_for_engine_verify"])
            self.assertEqual(up_res["previous_version"], "1.0.0")
            self.assertEqual(up_res["pinned_version"], "2.0.0")
            self.assertEqual(up_res["previous_sha256"], v1_sha)
            self.assertEqual(up_res["pinned_sha256"], v2_sha)

            manifest_after_up = json.loads((ws_b / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest_after_up["pinned_dependencies"][0]["pinned_version"], "2.0.0")
            self.assertEqual(manifest_after_up["pinned_dependencies"][0]["pinned_sha256"], v2_sha)
            self.assertIn(
                "Creator A roes_mantle v2.0.0",
                (ws_b / "scripts" / "roes_mantle.lua").read_text(encoding="utf-8"),
            )

            # Subsequent check shows no pending updates.
            post_notices = check_dependency_updates(profile_b, "creator-b/pack-b", http_fn=mock_http)
            self.assertFalse(post_notices["has_updates"])
            self.assertEqual(post_notices["updates"], [])

    def test_dual_github_auth_oauth_default_and_github_app_secondary(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_p2_14_auth_") as tmp:
            profile = Path(tmp) / "profile"
            profile.mkdir(parents=True, exist_ok=True)

            env_patch = {
                "GITHUB_TOKEN": "",
                "GH_TOKEN": "",
                "EDOPRO_STUDIO_GITHUB_CLIENT_ID": "",
                "GITHUB_OAUTH_CLIENT_ID": "",
                "EDOPRO_STUDIO_GITHUB_APP_CLIENT_ID": "",
                "GITHUB_APP_CLIENT_ID": "",
                "EDOPRO_STUDIO_GITHUB_APP_SLUG": "",
                "GITHUB_APP_SLUG": "",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                def _gh_cli_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not logged in")

                # 1. Capabilities expose oauth_app (default) AND github_app side-by-side plus pat and gh_cli.
                caps = get_auth_capabilities(
                    profile_dir=profile,
                    settings={
                        "github_app_client_id": "Iv1.mockapp123",
                        "github_app_slug": "studio-packs-app",
                    },
                    runner_fn=_gh_cli_runner,
                )
                self.assertEqual(caps["default_mode"], AUTH_MODE_OAUTH_APP)
                self.assertEqual(caps["recommended_mode"], AUTH_MODE_OAUTH_APP)
                method_modes = [m["mode"] for m in caps["methods"]]
                self.assertEqual(
                    method_modes,
                    [AUTH_MODE_OAUTH_APP, AUTH_MODE_GITHUB_APP, AUTH_MODE_PAT, AUTH_MODE_GH_CLI],
                )

                oauth_m = caps["modes"][AUTH_MODE_OAUTH_APP]
                app_m = caps["modes"][AUTH_MODE_GITHUB_APP]
                pat_m = caps["modes"][AUTH_MODE_PAT]
                gh_m = caps["modes"][AUTH_MODE_GH_CLI]

                self.assertTrue(oauth_m["default"])
                self.assertTrue(oauth_m["recommended"])
                self.assertEqual(oauth_m["status"], "ready")
                self.assertTrue(oauth_m["can_create_repos"])

                self.assertFalse(app_m["default"])
                self.assertFalse(app_m["recommended"])
                self.assertEqual(app_m["repo_scope"], "per_repo_installation")
                self.assertEqual(app_m["status"], "ready")
                self.assertEqual(
                    app_m["install_url"],
                    "https://github.com/apps/studio-packs-app/installations/new",
                )
                self.assertEqual(pat_m["flow"], "pat")
                self.assertEqual(gh_m["flow"], "gh_cli")

                # 2. GitHub App install URL helper.
                self.assertEqual(
                    get_github_app_install_url("studio-packs-app"),
                    "https://github.com/apps/studio-packs-app/installations/new",
                )
                self.assertEqual(
                    get_github_app_install_url("https://github.com/apps/studio-packs-app"),
                    "https://github.com/apps/studio-packs-app/installations/new",
                )

                # 3. Mocked github_app Device Flow start/poll + installations -> granted_repos + PAT validation.
                seen_device_bodies: list[str] = []
                poll_responses = [
                    {"error": "authorization_pending"},
                    {
                        "access_token": "ghu_app_user_tok_001",
                        "token_type": "bearer",
                        "expires_in": 28800,
                        "refresh_token": "ghr_app_refresh_001",
                    },
                ]

                def mock_github_http(req: Any, **_kwargs: Any) -> _MockHttpResponse:
                    url = req.full_url
                    method = req.get_method()
                    if method == "POST" and url.endswith("/login/device/code"):
                        seen_device_bodies.append((req.data or b"").decode("utf-8"))
                        return _MockHttpResponse(
                            200,
                            json.dumps(
                                {
                                    "device_code": "app_dev_code_99",
                                    "user_code": "APP9-8877",
                                    "verification_uri": "https://github.com/login/device",
                                    "expires_in": 900,
                                    "interval": 5,
                                }
                            ).encode("utf-8"),
                        )
                    if method == "POST" and url.endswith("/login/oauth/access_token"):
                        return _MockHttpResponse(
                            200, json.dumps(poll_responses.pop(0)).encode("utf-8")
                        )
                    if method == "GET" and url == "https://api.github.com/user":
                        auth_hdr = req.headers.get("Authorization", "")
                        if "ghu_app_user_tok_001" in auth_hdr:
                            return _MockHttpResponse(
                                200,
                                json.dumps({"login": "app-creator", "name": "App Creator", "id": 77}).encode("utf-8"),
                            )
                        return _MockHttpResponse(
                            200,
                            json.dumps({"login": "pat-creator", "name": "PAT Creator", "id": 88}).encode("utf-8"),
                            headers={"X-OAuth-Scopes": "repo, read:org"},
                        )
                    if method == "GET" and url == "https://api.github.com/user/installations":
                        return _MockHttpResponse(
                            200,
                            json.dumps(
                                {
                                    "total_count": 1,
                                    "installations": [
                                        {
                                            "id": 55501,
                                            "app_id": 12345,
                                            "app_slug": "studio-packs-app",
                                            "account": {"login": "app-creator", "id": 77, "type": "User"},
                                            "repository_selection": "selected",
                                            "permissions": {"contents": "write"},
                                            "html_url": "https://github.com/settings/installations/55501",
                                        }
                                    ],
                                }
                            ).encode("utf-8"),
                        )
                    if method == "GET" and url == "https://api.github.com/user/installations/55501/repositories":
                        return _MockHttpResponse(
                            200,
                            json.dumps(
                                {
                                    "total_count": 2,
                                    "repositories": [
                                        {
                                            "id": 1001,
                                            "name": "pack-alpha",
                                            "full_name": "app-creator/pack-alpha",
                                            "owner": {"login": "app-creator"},
                                            "private": False,
                                            "default_branch": "main",
                                        },
                                        {
                                            "id": 1002,
                                            "name": "pack-beta",
                                            "full_name": "app-creator/pack-beta",
                                            "owner": {"login": "app-creator"},
                                            "private": True,
                                            "default_branch": "main",
                                        },
                                    ],
                                }
                            ).encode("utf-8"),
                        )
                    return _MockHttpResponse(404, b"{}")

                started = start_device_flow(
                    client_id="Iv1.mockapp123",
                    auth_mode=AUTH_MODE_GITHUB_APP,
                    http_fn=mock_github_http,
                )
                self.assertEqual(started["auth_mode"], AUTH_MODE_GITHUB_APP)
                self.assertEqual(started["user_code"], "APP9-8877")
                self.assertIn("client_id=Iv1.mockapp123", seen_device_bodies[0])
                self.assertNotIn("scope=", seen_device_bodies[0])

                pending = poll_device_flow(
                    "Iv1.mockapp123",
                    started["device_code"],
                    auth_mode=AUTH_MODE_GITHUB_APP,
                    http_fn=mock_github_http,
                )
                self.assertEqual(pending["status"], "pending")

                authorized = poll_device_flow(
                    "Iv1.mockapp123",
                    started["device_code"],
                    auth_mode=AUTH_MODE_GITHUB_APP,
                    http_fn=mock_github_http,
                )
                self.assertEqual(authorized["status"], "authorized")
                self.assertEqual(authorized["auth_mode"], AUTH_MODE_GITHUB_APP)
                self.assertEqual(authorized["token"], "ghu_app_user_tok_001")
                self.assertEqual(authorized["user"]["login"], "app-creator")

                inst_res = list_user_installations(
                    authorized["token"], http_fn=mock_github_http
                )
                self.assertEqual(inst_res["total_count"], 1)
                self.assertEqual(
                    inst_res["granted_repos"],
                    ["app-creator/pack-alpha", "app-creator/pack-beta"],
                )

                save_github_token(
                    authorized["token"],
                    profile_dir=profile,
                    auth_mode=AUTH_MODE_GITHUB_APP,
                    granted_repos=inst_res["granted_repos"],
                    user=authorized["user"],
                    use_keychain=False,
                )
                rec = load_github_token_record(profile_dir=profile, use_keychain=False)
                self.assertIsNotNone(rec)
                assert rec is not None
                self.assertEqual(rec["auth_mode"], AUTH_MODE_GITHUB_APP)
                self.assertEqual(
                    rec["granted_repos"],
                    ["app-creator/pack-alpha", "app-creator/pack-beta"],
                )

                # 4. PAT validation and persistence.
                fg_pat = validate_pat("github_pat_mock_001", http_fn=mock_github_http)
                self.assertTrue(fg_pat["valid"])
                self.assertEqual(fg_pat["auth_mode"], AUTH_MODE_PAT)
                self.assertEqual(fg_pat["token_kind"], "fine_grained_pat")
                self.assertEqual(fg_pat["scopes"], ["repo", "read:org"])
                self.assertEqual(fg_pat["user"]["login"], "pat-creator")

                saved_pat = save_pat_token(
                    "ghp_classic_mock_002",
                    profile_dir=profile,
                    account="pat-account",
                    use_keychain=False,
                    http_fn=mock_github_http,
                )
                self.assertTrue(saved_pat["authenticated"])
                self.assertEqual(saved_pat["token_kind"], "classic_pat")
                resolved_pat = resolve_github_auth(
                    profile_dir=profile,
                    account="pat-account",
                    use_gh_cli=False,
                )
                self.assertTrue(resolved_pat["authenticated"])
                self.assertEqual(resolved_pat["auth_mode"], AUTH_MODE_PAT)

    def test_pack_scoped_mechanics_vocab_disambiguates_same_name_across_packs(self) -> None:
        roes_mech_path = REPO_ROOT / "roes" / "mechanics.json"
        roes_mech = json.loads(roes_mech_path.read_text(encoding="utf-8"))
        roes_vocab = extract_mechanics_vocab(roes_mech)

        expected_names = {
            "Seal",
            "Undying",
            "Transcendent",
            "Mantle",
        }
        excluded_names = {
            "Ascension",
            "Celestial",
            "Plague Counter",
            "Apocalyptic",
        }
        by_name: dict[str, list[dict[str, Any]]] = {}
        for entry in roes_vocab:
            by_name.setdefault(entry["name"], []).append(entry)

        for req_name in expected_names:
            self.assertIn(req_name, by_name, f"Missing {req_name!r} in roes/mechanics.json vocab")
            for item in by_name[req_name]:
                self.assertTrue(item["rule_text"], f"Empty rule_text for {req_name!r}")
                self.assertEqual(item["source_pack"], "lucas-buckley/roes")

        for banned_name in excluded_names:
            self.assertNotIn(
                banned_name,
                by_name,
                f"Non-mechanic/unreferenced entry {banned_name!r} should not be in extract_mechanics_vocab(roes)",
            )

        filtered_vocab = extract_mechanics_vocab(
            {
                "schema_version": 1,
                "creator_id": "tester",
                "pack_id": "semantics",
                "custom_types": [
                    {"name": "ValidAbility", "rule_text": "Off-card ability rule."},
                    {"name": "MissingRule"},
                ],
                "custom_races": [
                    {"name": "Celestial", "bit": 33, "rule_text": "Should still be ignored"},
                ],
                "custom_counters": [
                    {"name": "Plague Counter", "hex": "0x1e00", "rule_text": "Card self-contained"},
                ],
                "custom_setcodes": [
                    {"name": "Apocalyptic", "setcode": "0x0e00", "rule_text": "Archetype only"},
                ],
                "keywords": [
                    {"name": "Seal", "summary": "Banish face-down and lock."},
                    {"name": "BlankKeyword", "rule_text": "   "},
                ],
            }
        )
        self.assertEqual(
            {item["name"] for item in filtered_vocab},
            {"ValidAbility", "Seal"},
        )

        with tempfile.TemporaryDirectory(prefix="studio_p2_14_vocab_") as tmp:
            root = Path(tmp)
            pack_a_dir = root / "creator-a__pack-a"
            pack_b_dir = root / "creator-b__pack-b"

            rule_a = "Pack A Transcendent: Banish 1 monster from your GY when Summoned."
            rule_b = "Pack B Transcendent: Gains 500 ATK for each Spell in your GY."

            mech_a = {
                "schema_version": 1,
                "creator_id": "creator-a",
                "pack_id": "pack-a",
                "custom_types": [
                    {
                        "name": "Transcendent",
                        "rule_text": rule_a,
                        "match_terms": ["Transcendent"],
                    }
                ],
                "custom_races": [],
                "custom_counters": [],
                "custom_setcodes": [],
                "keywords": [],
            }
            mech_b = {
                "schema_version": 1,
                "creator_id": "creator-b",
                "pack_id": "pack-b",
                "custom_types": [
                    {
                        "name": "Transcendent",
                        "rule_text": rule_b,
                        "match_terms": ["Transcendent"],
                    }
                ],
                "custom_races": [],
                "custom_counters": [],
                "custom_setcodes": [],
                "keywords": [],
            }

            _build_pack_source_dir(
                pack_a_dir,
                passcodes=(990510001,),
                card_prefix="Pack A Card",
                setcode=0x8510,
                setcode_name="PackA",
                mechanics=mech_a,
            )
            _build_pack_source_dir(
                pack_b_dir,
                passcodes=(990520001,),
                card_prefix="Pack B Card",
                setcode=0x8520,
                setcode_name="PackB",
                mechanics=mech_b,
            )

            insp_a = inspect_pack_dir(pack_a_dir)
            insp_b = inspect_pack_dir(pack_b_dir)

            vocab_a = extract_mechanics_vocab(insp_a["mechanics"])
            vocab_b = extract_mechanics_vocab(insp_b["mechanics"])

            self.assertEqual(len(vocab_a), 1)
            self.assertEqual(len(vocab_b), 1)

            self.assertEqual(vocab_a[0]["name"], "Transcendent")
            self.assertEqual(vocab_a[0]["source_pack"], "creator-a/pack-a")
            self.assertEqual(vocab_a[0]["rule_text"], rule_a)

            self.assertEqual(vocab_b[0]["name"], "Transcendent")
            self.assertEqual(vocab_b[0]["source_pack"], "creator-b/pack-b")
            self.assertEqual(vocab_b[0]["rule_text"], rule_b)

            self.assertNotEqual(vocab_a[0]["source_pack"], vocab_b[0]["source_pack"])
            self.assertNotEqual(vocab_a[0]["rule_text"], vocab_b[0]["rule_text"])

    def test_option_5a_settings_and_server_cli_parity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_p2_14_5a_") as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir(parents=True, exist_ok=True)

            # 1. Core settings defaults and validation.
            initial = get_settings(profile)
            self.assertTrue(initial["ok"])
            self.assertFalse(initial["settings"]["allow_vanilla_lan_override"])
            self.assertFalse(get_status(profile)["allow_vanilla_lan_override"])

            with self.assertRaises(ValueError):
                update_settings(profile, {"allow_vanilla_lan_override": "yes"})  # type: ignore[dict-item]

            toggled = update_settings(profile, {"allow_vanilla_lan_override": True})
            self.assertTrue(toggled["settings"]["allow_vanilla_lan_override"])
            self.assertTrue(get_settings(profile)["settings"]["allow_vanilla_lan_override"])

            # Prepare local catalog fixture for /api/catalog and `catalog fetch`.
            catalog_dir = root / "local_catalog"
            catalog_dir.mkdir(parents=True, exist_ok=True)
            (catalog_dir / "creator-index.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "creator_id": "friend-multi",
                        "display_name": "Friend Multi",
                        "updated_at": "2026-12-14T00:00:00Z",
                        "packs": [
                            {
                                "pack_id": "pack-alpha",
                                "pack_key": "friend-multi/pack-alpha",
                                "pack_version": "1.0.0",
                                "title": "Pack Alpha",
                                "description": "Alpha",
                                "card_count": 1,
                                "pack_json_url": "https://example.invalid/alpha/pack.json",
                                "compat_sha256": "a" * 64,
                                "art_privacy": "public",
                            },
                            {
                                "pack_id": "pack-beta",
                                "pack_key": "friend-multi/pack-beta",
                                "pack_version": "1.0.0",
                                "title": "Pack Beta",
                                "description": "Beta",
                                "card_count": 2,
                                "pack_json_url": "https://example.invalid/beta/pack.json",
                                "compat_sha256": "b" * 64,
                                "art_privacy": "public",
                            },
                        ],
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            # Prepare Creator A local pack dir (v2.0.0) and Creator B workspace pinned to v1.0.0.
            upstream_a_dir = root / "upstream_a"
            helper_v2 = "-- helper v2\nROES = ROES or {}\nfunction ROES.RegisterUndying(c) end\n"
            blk_v2 = {
                "schema_version": 1,
                "version": "2.0.0",
                "block_id": "undying",
                "name": "Undying",
                "category": "custom_mechanic",
                "shape": "linear_block",
                "inputs": [],
                "branches": [],
                "lua_template": "ROES.RegisterUndying(c)",
                "helper_module": "roes_mantle.lua",
                "helper_lua": helper_v2,
                "release_notes": "v2.0.0 upstream notice",
            }
            _build_pack_source_dir(
                upstream_a_dir,
                passcodes=(990610001,),
                card_prefix="Upstream A",
                setcode=0x8610,
                setcode_name="UpstreamA",
                extra_scripts={"roes_mantle.lua": helper_v2},
                blocks=[blk_v2],
            )

            server = self._start_server(profile)
            svc = server.service
            ws_b_info = svc.workspace_init("creator-b", "pack-b")
            ws_b = Path(ws_b_info["workspace_dir"])
            man_b = json.loads((ws_b / "manifest.json").read_text(encoding="utf-8"))
            man_b["pinned_dependencies"] = [
                {
                    "pack_key": "creator-a/roes",
                    "block_id": "undying",
                    "pinned_version": "1.0.0",
                    "pinned_sha256": "1" * 64,
                    "bundled_fallback": True,
                    "source_url": str(upstream_a_dir),
                }
            ]
            (ws_b / "manifest.json").write_text(json.dumps(man_b, indent=2) + "\n", encoding="utf-8")

            # 2. REST endpoints parity.
            st, _, settings_get = _json_request(server.port, "GET", "/api/settings")
            self.assertEqual(st, 200)
            self.assertTrue(settings_get["settings"]["allow_vanilla_lan_override"])

            st, _, settings_post = _json_request(
                server.port,
                "POST",
                "/api/settings",
                token=server.session_token,
                json_body={"allow_vanilla_lan_override": False},
            )
            self.assertEqual(st, 200)
            self.assertFalse(settings_post["settings"]["allow_vanilla_lan_override"])

            cat_q = urllib.parse.quote(str(catalog_dir), safe="")
            st, _, cat_http = _json_request(server.port, "GET", f"/api/catalog?source={cat_q}")
            self.assertEqual(st, 200)
            self.assertEqual(cat_http["creator_id"], "friend-multi")
            self.assertEqual(cat_http["pack_count"], 2)

            st, _, dep_http = _json_request(
                server.port, "GET", "/api/workspace/creator-b/pack-b/dep-updates"
            )
            self.assertEqual(st, 200)
            self.assertTrue(dep_http["has_updates"])
            self.assertEqual(dep_http["updates"][0]["pinned_version"], "1.0.0")
            self.assertEqual(dep_http["updates"][0]["latest_version"], "2.0.0")

            st, _, psct_http = _json_request(
                server.port,
                "POST",
                "/api/visual/from-psct",
                token=server.session_token,
                json_body={
                    "psct": "Once per turn: You can draw 1 card.",
                    "name": "Server PSCT Card",
                },
            )
            self.assertEqual(st, 200)
            self.assertTrue(psct_http["ok"])
            self.assertGreaterEqual(len(psct_http["program"]["effects"]), 1)

            # 3. CLI --json parity.
            rc, cli_set_get = _run_cli_json(
                ["--profile", str(profile), "--json", "packs", "settings"]
            )
            self.assertEqual(rc, 0)
            self.assertFalse(cli_set_get["settings"]["allow_vanilla_lan_override"])

            rc, cli_set_on = _run_cli_json(
                [
                    "--profile",
                    str(profile),
                    "--json",
                    "packs",
                    "settings",
                    "--allow-vanilla-lan-override",
                    "true",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_set_on["settings"]["allow_vanilla_lan_override"])

            rc, cli_cat = _run_cli_json(
                ["--profile", str(profile), "--json", "catalog", "fetch", str(catalog_dir)]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(cli_cat["creator_id"], "friend-multi")
            self.assertEqual(cli_cat["pack_count"], 2)

            prog_out = root / "cli_psct_prog.json"
            rc, cli_from_psct = _run_cli_json(
                [
                    "--profile",
                    str(profile),
                    "--json",
                    "visual",
                    "from-psct",
                    "--text",
                    "Once per turn: You can draw 1 card.",
                    "--name",
                    "CLI PSCT Card",
                    "--out",
                    str(prog_out),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_from_psct["ok"])
            self.assertTrue(prog_out.is_file())

            rc, cli_to_psct = _run_cli_json(
                ["--profile", str(profile), "--json", "visual", "to-psct", str(prog_out)]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_to_psct["ok"])
            self.assertIn("draw 1 card", cli_to_psct["psct_text"].lower())


if __name__ == "__main__":
    unittest.main()
