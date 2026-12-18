"""Parity tests for dispatch_service_request, WebStudioRuntime, and build_web_bundle."""

from __future__ import annotations

import ast
import base64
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
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from studio.core.http_client import HttpResponse, http_get_json, set_http_transport
from studio.core.remapper import ConflictPromptRequired
from studio.core.sync_engine import SecurityError
from studio.packaging.build_web_bundle import build_web_bundle
from studio.server import StudioHTTPServer, create_studio_server
from studio.web_runtime import WebStudioRuntime


# Stdlib modules omitted or stub-less in Pyodide by default (unless explicitly loaded).
PYODIDE_UNVENDORED_STDLIB: tuple[str, ...] = (
    "ssl",
    "lzma",
    "_lzma",
    "bz2",
    "_bz2",
    "ctypes",
    "_ctypes",
    "curses",
    "dbm",
    "ensurepip",
    "fcntl",
    "grp",
    "idlelib",
    "multiprocessing",
    "nis",
    "ossaudiodev",
    "pwd",
    "readline",
    "resource",
    "spwd",
    "syslog",
    "termios",
    "tkinter",
    "turtle",
    "turtledemo",
    "venv",
)

_ALLOWED_INTERNAL_ROOTS = frozenset({"studio", "roes", "tools"})


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _handler_catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names: list[str] = []
    if isinstance(handler.type, ast.Name):
        names.append(handler.type.id)
    elif isinstance(handler.type, ast.Tuple):
        for elt in handler.type.elts:
            if isinstance(elt, ast.Name):
                names.append(elt.id)
    return any(
        n in ("ImportError", "ModuleNotFoundError", "Exception", "BaseException")
        for n in names
    )


def _collect_unguarded_module_imports(
    stmts: list[ast.stmt],
    *,
    filename: str,
) -> list[tuple[str, int, str]]:
    """Collect module-level imports (including control-flow blocks, excluding TYPE_CHECKING/ImportError tries)."""
    found: list[tuple[str, int, str]] = []
    for stmt in stmts:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                found.append((filename, stmt.lineno, alias.name.split(".")[0]))
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.level == 0 and stmt.module:
                found.append((filename, stmt.lineno, stmt.module.split(".")[0]))
        elif isinstance(stmt, ast.If):
            if not _is_type_checking_guard(stmt.test):
                found.extend(_collect_unguarded_module_imports(stmt.body, filename=filename))
            found.extend(_collect_unguarded_module_imports(stmt.orelse, filename=filename))
        elif isinstance(stmt, ast.With):
            found.extend(_collect_unguarded_module_imports(stmt.body, filename=filename))
        elif isinstance(stmt, ast.Try):
            has_import_guard = any(_handler_catches_import_error(h) for h in stmt.handlers)
            if not has_import_guard:
                found.extend(_collect_unguarded_module_imports(stmt.body, filename=filename))
            for h in stmt.handlers:
                found.extend(_collect_unguarded_module_imports(h.body, filename=filename))
            found.extend(_collect_unguarded_module_imports(stmt.orelse, filename=filename))
            found.extend(_collect_unguarded_module_imports(stmt.finalbody, filename=filename))
    return found


def _http_call(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers: dict[str, str] = {"Connection": "close"}
    if token is not None:
        headers["X-Studio-Token"] = token
    body_bytes: bytes | None = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body_bytes))

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, resp.read()
    finally:
        conn.close()


class WebRuntimeParityTests(unittest.TestCase):
    """Verify WebStudioRuntime and StudioHTTPServer share identical routing and responses."""

    def setUp(self) -> None:
        prev_runtime = os.environ.get("STUDIO_RUNTIME")
        prev_cdb = os.environ.get("EDOPRO_OFFICIAL_CDB")
        prev_scripts = os.environ.get("EDOPRO_OFFICIAL_SCRIPTS")

        def _restore_env() -> None:
            set_http_transport(None)
            for key, prev in (
                ("STUDIO_RUNTIME", prev_runtime),
                ("EDOPRO_OFFICIAL_CDB", prev_cdb),
                ("EDOPRO_OFFICIAL_SCRIPTS", prev_scripts),
            ):
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev

        self.addCleanup(_restore_env)

    def _start_http_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _stop() -> None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_stop)
        return server

    def test_http_and_web_runtime_endpoint_parity(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="studio_http_prof_") as http_tmp,
            tempfile.TemporaryDirectory(prefix="studio_web_prof_") as web_tmp,
        ):
            server = self._start_http_server(Path(http_tmp))
            runtime = WebStudioRuntime(Path(web_tmp))
            self.addCleanup(runtime.close)
            self.assertEqual(os.environ.get("STUDIO_RUNTIME"), "web")

            # /api/health
            h_status, _, h_raw = _http_call(server.port, "GET", "/api/health")
            w_health = runtime.dispatch_api_request("GET", "/api/health")
            self.assertEqual(h_status, 200)
            self.assertEqual(w_health["status"], 200)
            self.assertFalse(w_health["is_binary"])
            self.assertIsNone(w_health["body_b64"])
            self.assertEqual(w_health["json"], json.loads(h_raw.decode("utf-8")))

            # /api/bootstrap
            b_status, _, b_raw = _http_call(server.port, "GET", "/api/bootstrap")
            w_boot = runtime.dispatch_api_request("GET", "/api/bootstrap")
            self.assertEqual(b_status, 200)
            self.assertEqual(w_boot["status"], 200)
            h_boot = json.loads(b_raw.decode("utf-8"))
            self.assertEqual(set(w_boot["json"].keys()), set(h_boot.keys()))
            self.assertTrue(w_boot["json"]["ok"])
            self.assertEqual(w_boot["json"]["version"], h_boot["version"])
            self.assertEqual(Path(w_boot["json"]["profile"]), Path(web_tmp).resolve())

            # /api/settings (GET + PATCH)
            s_status, _, s_raw = _http_call(server.port, "GET", "/api/settings")
            w_settings = runtime.dispatch_api_request("GET", "/api/settings")
            self.assertEqual(s_status, 200)
            self.assertEqual(w_settings["status"], 200)
            h_settings = json.loads(s_raw.decode("utf-8"))
            self.assertEqual(w_settings["json"]["settings"], h_settings["settings"])
            self.assertEqual(Path(w_settings["json"]["profile"]), Path(web_tmp).resolve())

            self.assertFalse(w_settings["json"]["settings"]["debug_mode"])
            patch_payload = {"allow_vanilla_lan_override": True, "debug_mode": True}
            ps_status, _, ps_raw = _http_call(
                server.port,
                "PATCH",
                "/api/settings",
                token=server.session_token,
                json_body=patch_payload,
            )
            w_patch = runtime.dispatch_api_request(
                "PATCH", "/api/settings", body=json.dumps(patch_payload)
            )
            self.assertEqual(ps_status, 200)
            self.assertEqual(w_patch["status"], 200)
            self.assertEqual(
                w_patch["json"]["settings"],
                json.loads(ps_raw.decode("utf-8"))["settings"],
            )
            self.assertTrue(w_patch["json"]["settings"]["allow_vanilla_lan_override"])
            self.assertTrue(w_patch["json"]["settings"]["debug_mode"])

            # Verify debug_mode persists on subsequent GET and resets cleanly
            self.assertTrue(runtime.dispatch_api_request("GET", "/api/settings")["json"]["settings"]["debug_mode"])
            w_off = runtime.dispatch_api_request(
                "PATCH", "/api/settings", body=json.dumps({"debug_mode": False})
            )
            self.assertFalse(w_off["json"]["settings"]["debug_mode"])

            # /api/packs
            pk_status, _, pk_raw = _http_call(server.port, "GET", "/api/packs")
            w_packs = runtime.dispatch_api_request("GET", "/api/packs")
            self.assertEqual(pk_status, 200)
            self.assertEqual(w_packs["status"], 200)
            self.assertEqual(w_packs["json"]["count"], json.loads(pk_raw.decode("utf-8"))["count"])
            self.assertEqual(w_packs["json"]["packs"], [])

            # /api/creator/identity (mock token resolution to stay offline-safe & deterministic)
            with patch("studio.server.resolve_github_token", return_value=None):
                ci_status, _, ci_raw = _http_call(server.port, "GET", "/api/creator/identity")
                w_ident = runtime.dispatch_api_request("GET", "/api/creator/identity")
            self.assertEqual(ci_status, 200)
            self.assertEqual(w_ident["status"], 200)
            h_ident = json.loads(ci_raw.decode("utf-8"))
            self.assertEqual(set(w_ident["json"].keys()), set(h_ident.keys()))
            self.assertTrue(w_ident["json"]["is_draft"])
            self.assertTrue(w_ident["json"]["creator_id"].startswith("draft-"))

            # /api/workspace/init
            init_payload = {
                "creator_id": "paritycreator",
                "pack_id": "paritypack",
                "display_name": "Parity Pack",
            }
            hi_status, _, hi_raw = _http_call(
                server.port,
                "POST",
                "/api/workspace/init",
                token=server.session_token,
                json_body=init_payload,
            )
            w_init = runtime.dispatch_api_request(
                "POST", "/api/workspace/init", body=json.dumps(init_payload)
            )
            self.assertEqual(hi_status, 200)
            self.assertEqual(w_init["status"], 200)
            h_init = json.loads(hi_raw.decode("utf-8"))
            self.assertEqual(w_init["json"]["pack_key"], h_init["pack_key"])
            self.assertEqual(w_init["json"]["passcode_block"], h_init["passcode_block"])

            # /api/cards (POST + GET)
            card_payload = {
                "pack": "paritycreator/paritypack",
                "card": {
                    "name": "Parity Dragon",
                    "type": 0x21,
                    "atk": 2400,
                    "def": 1800,
                    "level": 6,
                    "effect_text": "Parity check dragon.",
                },
            }
            hc_status, _, hc_raw = _http_call(
                server.port,
                "POST",
                "/api/cards",
                token=server.session_token,
                json_body=card_payload,
            )
            w_create = runtime.dispatch_api_request(
                "POST", "/api/cards", body=json.dumps(card_payload)
            )
            self.assertEqual(hc_status, 200)
            self.assertEqual(w_create["status"], 200)
            h_create = json.loads(hc_raw.decode("utf-8"))
            passcode = w_create["json"]["passcode"]
            self.assertEqual(passcode, h_create["passcode"])

            hl_status, _, hl_raw = _http_call(
                server.port, "GET", "/api/cards?pack=paritycreator/paritypack"
            )
            w_list = runtime.dispatch_api_request(
                "GET", "/api/cards", query_string="pack=paritycreator/paritypack"
            )
            self.assertEqual(hl_status, 200)
            self.assertEqual(w_list["status"], 200)
            self.assertEqual(w_list["json"]["count"], 1)
            self.assertEqual(
                w_list["json"]["cards"][0]["name"],
                json.loads(hl_raw.decode("utf-8"))["cards"][0]["name"],
            )

            # /api/art/preview/... (binary PNG fallback)
            art_path = f"/api/art/preview/paritycreator/paritypack/{passcode}.png"
            ha_status, ha_headers, ha_raw = _http_call(
                server.port, "GET", f"{art_path}?fallback=1"
            )
            w_art = runtime.dispatch_api_request("GET", art_path, query_string="fallback=1")
            self.assertEqual(ha_status, 200)
            self.assertEqual(ha_headers.get("content-type"), "image/png")
            self.assertEqual(w_art["status"], 200)
            self.assertEqual(w_art["content_type"], "image/png")
            self.assertTrue(w_art["is_binary"])
            self.assertIsNone(w_art["json"])
            self.assertIsInstance(w_art["body_b64"], str)
            w_art_bytes = base64.b64decode(w_art["body_b64"])
            self.assertTrue(w_art_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(w_art_bytes, ha_raw)

            # /api/profile/export (JSON & raw ZIP)
            he_status, _, he_raw = _http_call(
                server.port,
                "POST",
                "/api/profile/export",
                token=server.session_token,
                json_body={},
            )
            w_export = runtime.dispatch_api_request("POST", "/api/profile/export", body="{}")
            self.assertEqual(he_status, 200)
            self.assertEqual(w_export["status"], 200)
            self.assertFalse(w_export["is_binary"])
            self.assertTrue(w_export["json"]["ok"])
            self.assertIn("bundle_b64", w_export["json"])

            her_status, her_headers, her_raw = _http_call(
                server.port,
                "POST",
                "/api/profile/export?format=raw",
                token=server.session_token,
                json_body={},
            )
            w_export_raw = runtime.dispatch_api_request(
                "POST", "/api/profile/export", query_string="format=raw", body=b"{}"
            )
            self.assertEqual(her_status, 200)
            self.assertEqual(her_headers.get("content-type"), "application/zip")
            self.assertEqual(w_export_raw["status"], 200)
            self.assertEqual(w_export_raw["content_type"], "application/zip")
            self.assertTrue(w_export_raw["is_binary"])
            self.assertIsNone(w_export_raw["json"])
            raw_zip_bytes = base64.b64decode(w_export_raw["body_b64"])
            with zipfile.ZipFile(io.BytesIO(raw_zip_bytes), "r") as zf_web:
                with zipfile.ZipFile(io.BytesIO(her_raw), "r") as zf_http:
                    self.assertEqual(sorted(zf_web.namelist()), sorted(zf_http.namelist()))
                    self.assertIn("profile_bundle.json", zf_web.namelist())

    def test_error_handling_parity(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="studio_http_err_") as http_tmp,
            tempfile.TemporaryDirectory(prefix="studio_web_err_") as web_tmp,
        ):
            server = self._start_http_server(Path(http_tmp))
            runtime = WebStudioRuntime(Path(web_tmp))
            self.addCleanup(runtime.close)

            # 400 ValueError (invalid pack ref / missing required query)
            h400_status, _, h400_raw = _http_call(server.port, "GET", "/api/catalog")
            w400 = runtime.dispatch_api_request("GET", "/api/catalog")
            self.assertEqual(h400_status, 400)
            self.assertEqual(w400["status"], 400)
            self.assertEqual(w400["json"], json.loads(h400_raw.decode("utf-8")))
            self.assertEqual(w400["json"]["error"], "bad_request")

            # 404 Unknown route & missing workspace
            h404_status, _, h404_raw = _http_call(server.port, "GET", "/api/does-not-exist")
            w404 = runtime.dispatch_api_request("GET", "/api/does-not-exist")
            self.assertEqual(h404_status, 404)
            self.assertEqual(w404["status"], 404)
            self.assertEqual(w404["json"], json.loads(h404_raw.decode("utf-8")))

            h404_ws, _, h404_ws_raw = _http_call(
                server.port, "GET", "/api/workspace/nobody/missing"
            )
            w404_ws = runtime.dispatch_api_request("GET", "/api/workspace/nobody/missing")
            self.assertEqual(h404_ws, 404)
            self.assertEqual(w404_ws["status"], 404)
            self.assertEqual(w404_ws["json"]["error"], "not_found")
            self.assertEqual(
                w404_ws["json"]["error"],
                json.loads(h404_ws_raw.decode("utf-8"))["error"],
            )

            # 403 SecurityError with reason preserved
            sec_exc = SecurityError(
                "Unsigned pack rejected",
                reason="unsigned_pack",
                pack_key_str="evil/pack",
            )
            with patch.object(server.service, "packs_subscribe", side_effect=sec_exc):
                with patch.object(runtime.service, "packs_subscribe", side_effect=sec_exc):
                    h403_status, _, h403_raw = _http_call(
                        server.port,
                        "POST",
                        "/api/packs/subscribe",
                        token=server.session_token,
                        json_body={"source": "https://example.invalid/evil"},
                    )
                    w403 = runtime.dispatch_api_request(
                        "POST",
                        "/api/packs/subscribe",
                        body={"source": "https://example.invalid/evil"},
                    )
            self.assertEqual(h403_status, 403)
            self.assertEqual(w403["status"], 403)
            self.assertEqual(w403["json"], json.loads(h403_raw.decode("utf-8")))
            self.assertEqual(w403["json"]["error"], "security_error")
            self.assertEqual(w403["json"]["reason"], "unsigned_pack")
            self.assertEqual(w403["json"]["pack_key"], "evil/pack")

            # 409 ConflictPromptRequired preserved
            conflict_exc = ConflictPromptRequired(
                {"has_conflicts": True, "passcode_conflicts": [990000001]},
                "Passcode collision detected",
            )
            with patch.object(server.service, "packs_subscribe", side_effect=conflict_exc):
                with patch.object(runtime.service, "packs_subscribe", side_effect=conflict_exc):
                    h409_status, _, h409_raw = _http_call(
                        server.port,
                        "POST",
                        "/api/packs/subscribe",
                        token=server.session_token,
                        json_body={"source": "https://example.invalid/conflict"},
                    )
                    w409 = runtime.dispatch_api_request(
                        "POST",
                        "/api/packs/subscribe",
                        body={"source": "https://example.invalid/conflict"},
                    )
            self.assertEqual(h409_status, 409)
            self.assertEqual(w409["status"], 409)
            self.assertEqual(w409["json"], json.loads(h409_raw.decode("utf-8")))
            self.assertEqual(w409["json"]["error"], "conflict_prompt_required")

    def test_js_http_handler_and_web_assets_helpers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_web_helpers_") as tmp_dir:
            tmp = Path(tmp_dir)
            runtime = WebStudioRuntime(tmp / "profile")
            self.addCleanup(runtime.close)

            # Dict-style JS HTTP handler
            seen_calls: list[tuple[str, str]] = []

            def js_handler(
                url: str,
                method: str,
                headers: dict[str, str],
                body: bytes | None,
                timeout: float,
            ) -> dict[str, Any]:
                seen_calls.append((method, url))
                return {
                    "status": 200,
                    "headers": {"Content-Type": "application/json"},
                    "body": json.dumps({"ok": True, "via": "js_bridge"}),
                }

            runtime.set_js_http_handler(js_handler)
            res = http_get_json("https://example.invalid/catalog.json")
            self.assertEqual(res, {"ok": True, "via": "js_bridge"})
            self.assertEqual(seen_calls, [("GET", "https://example.invalid/catalog.json")])

            # HttpResponse-returning handler also works, and None resets
            runtime.set_js_http_handler(
                lambda u, m, h, b, t: HttpResponse(200, {}, b'{"ok": true, "mode": "direct"}')
            )
            self.assertEqual(
                http_get_json("https://example.invalid/direct.json"),
                {"ok": True, "mode": "direct"},
            )
            runtime.set_js_http_handler(None)

            # Configure web assets (synthetic cards.cdb + official script)
            cdb_path = tmp / "cards.cdb"
            scripts_dir = tmp / "scripts"
            scripts_dir.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(cdb_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE datas (
                        id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER,
                        type INTEGER, atk INTEGER, def INTEGER, level INTEGER,
                        race INTEGER, attribute INTEGER, category INTEGER
                    );
                    CREATE TABLE texts (
                        id INTEGER PRIMARY KEY, name TEXT, desc TEXT,
                        str1 TEXT, str2 TEXT, str3 TEXT, str4 TEXT,
                        str5 TEXT, str6 TEXT, str7 TEXT, str8 TEXT,
                        str9 TEXT, str10 TEXT, str11 TEXT, str12 TEXT,
                        str13 TEXT, str14 TEXT, str15 TEXT, str16 TEXT
                    );
                    """
                )
                conn.execute(
                    "INSERT INTO datas VALUES (55144522, 3, 0, 0, 2, 0, 0, 0, 0, 0, 256)"
                )
                conn.execute(
                    "INSERT INTO texts VALUES (55144522, 'Pot of Greed', 'Draw 2 cards.', "
                    "'','','','','','','','','','','','','','','','')"
                )
                conn.commit()
            finally:
                conn.close()
            (scripts_dir / "c55144522.lua").write_text(
                "-- Pot of Greed\nlocal s,id=GetID()\nfunction s.initial_effect(c)\nend\n",
                encoding="utf-8",
            )

            cfg = runtime.configure_web_assets(
                cards_cdb_path=cdb_path, scripts_dir=scripts_dir
            )
            self.assertTrue(cfg["ok"])
            search = runtime.dispatch_api_request(
                "GET", "/api/official/search", query_string="q=Pot+of+Greed"
            )
            self.assertEqual(search["status"], 200)
            self.assertEqual(search["json"]["items"][0]["passcode"], 55144522)

    def test_build_web_bundle_zip_self_contained(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_pkg_zip_test_") as tmp_dir:
            tmp = Path(tmp_dir)
            out_zip = tmp / "studio_pkg.zip"
            summary = build_web_bundle(output_zip=out_zip)
            self.assertTrue(summary["ok"])
            self.assertTrue(out_zip.is_file())

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())

            for required in (
                "studio/__init__.py",
                "studio/server.py",
                "studio/cli.py",
                "studio/web_runtime.py",
                "roes/__init__.py",
                "roes/tools/__init__.py",
                "roes/tools/build_cdb.py",
                "roes/tools/manifest_check.py",
                "roes/mechanics.json",
                "roes/blocks/roes_mantle.block.json",
            ):
                self.assertIn(required, names)

            for name in names:
                self.assertFalse(name.startswith("studio/tests/"), name)
                self.assertFalse(name.startswith("studio/web/"), name)
                self.assertFalse(name.startswith("studio/tunnel/"), name)
                self.assertFalse(name.startswith("studio/web_edge/"), name)
                self.assertFalse(name.startswith("studio/wasm_ocgcore/"), name)
                self.assertFalse(name.startswith("roes/vendor/"), name)
                self.assertFalse(name.startswith("roes/build/"), name)
                self.assertFalse(name.startswith("roes/tests/"), name)
                self.assertNotIn("__pycache__", name)
                self.assertFalse(name.endswith(".pyc"), name)
                self.assertFalse(name.endswith(".DS_Store"), name)

            isolated_cwd = tmp / "isolated_run"
            isolated_cwd.mkdir()
            script = """
import ast
import base64
import json
from studio.web_runtime import WebStudioRuntime

rt = WebStudioRuntime("profile")
assert rt.dispatch_api_request("GET", "/api/health")["status"] == 200
init_res = rt.dispatch_api_request(
    "POST",
    "/api/workspace/init",
    body=json.dumps({"creator_id": "zipuser", "pack_id": "zippack"}),
)
assert init_res["status"] == 200, init_res
card_res = rt.dispatch_api_request(
    "POST",
    "/api/cards",
    body=json.dumps({
        "pack": "zipuser/zippack",
        "card": {"name": "Bundle Wyvern", "atk": 2100, "def": 1700},
    }),
)
assert card_res["status"] == 200, card_res
code = card_res["json"]["passcode"]
build_res = rt.dispatch_api_request("POST", "/api/workspace/zipuser/zippack/build", body="{}")
assert build_res["status"] == 200, build_res
art_res = rt.dispatch_api_request(
    "GET", f"/api/art/preview/zipuser/zippack/{code}.png", query_string="fallback=1"
)
assert art_res["status"] == 200 and art_res["is_binary"], art_res
assert base64.b64decode(art_res["body_b64"]).startswith(b"\\x89PNG\\r\\n\\x1a\\n")
exp_res = rt.dispatch_api_request(
    "POST", "/api/profile/export", query_string="format=raw", body="{}"
)
assert exp_res["status"] == 200 and exp_res["content_type"] == "application/zip"
rt.close()
print("ZIP_RUNTIME_OK")
"""
            proc = subprocess.run(
                [sys.executable, "-c", script],
                cwd=isolated_cwd,
                env={"PYTHONPATH": str(out_zip)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"Isolated zip run failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("ZIP_RUNTIME_OK", proc.stdout)

    def test_bundle_ast_has_no_unguarded_pyodide_unvendored_imports(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_ast_audit_") as tmpdir:
            out_zip = Path(tmpdir) / "studio_pkg.zip"
            build_web_bundle(output_zip=out_zip)

            unvendored = set(PYODIDE_UNVENDORED_STDLIB)
            bad_imports: list[tuple[str, int, str, str]] = []

            with zipfile.ZipFile(out_zip, "r") as zf:
                for name in sorted(zf.namelist()):
                    if not name.endswith(".py"):
                        continue
                    tree = ast.parse(zf.read(name).decode("utf-8"), filename=name)
                    for fname, lineno, root in _collect_unguarded_module_imports(
                        tree.body, filename=name
                    ):
                        if root in unvendored:
                            bad_imports.append((fname, lineno, root, "pyodide-unvendored"))
                        elif (
                            root not in sys.stdlib_module_names
                            and root not in _ALLOWED_INTERNAL_ROOTS
                        ):
                            bad_imports.append((fname, lineno, root, "non-stdlib"))

            self.assertEqual(
                bad_imports,
                [],
                msg=f"Found unguarded Pyodide-incompatible or third-party top-level imports: {bad_imports}",
            )

    def test_bundle_imports_and_boots_without_pyodide_unvendored_modules(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_pyodide_guard_") as tmpdir:
            tmp = Path(tmpdir)
            out_zip = tmp / "studio_pkg.zip"
            build_web_bundle(output_zip=out_zip)

            extracted_pkg = tmp / "extracted_pkg"
            with zipfile.ZipFile(out_zip, "r") as zf:
                zf.extractall(extracted_pkg)
                studio_modules = sorted(
                    name[:-3].replace("/", ".")
                    for name in zf.namelist()
                    if name.startswith("studio/")
                    and name.endswith(".py")
                    and not name.endswith("/__init__.py")
                )

            isolated_cwd = tmp / "isolated_run"
            isolated_cwd.mkdir()
            temp_profile = isolated_cwd / "profile"
            script = f"""
import importlib
import json
import sys

for _mod in {list(PYODIDE_UNVENDORED_STDLIB)!r}:
    sys.modules[_mod] = None

sys.path = [{str(extracted_pkg)!r}] + [
    p for p in sys.path if p not in ("", {str(Path.cwd())!r})
]

for _mod_name in {studio_modules!r}:
    importlib.import_module(_mod_name)

from studio.web_runtime import WebStudioRuntime

rt = WebStudioRuntime({str(temp_profile)!r})
try:
    for endpoint in (
        "/api/health",
        "/api/bootstrap",
        "/api/status",
        "/api/settings",
        "/api/packs",
        "/api/room/status",
        "/api/decks",
    ):
        resp = rt.dispatch_api_request("GET", endpoint)
        assert resp["status"] == 200, (endpoint, resp)
        assert resp["json"] and resp["json"].get("ok") is True, (endpoint, resp)

    init_res = rt.dispatch_api_request(
        "POST",
        "/api/workspace/init",
        body=json.dumps({{"creator_id": "pyodide_tester", "pack_id": "guard_pack"}}),
    )
    assert init_res["status"] == 200 and init_res["json"]["ok"] is True, init_res

    card_res = rt.dispatch_api_request(
        "POST",
        "/api/cards",
        body=json.dumps({{
            "pack": "pyodide_tester/guard_pack",
            "card": {{
                "name": "Pyodide Guard Knight",
                "type": 0x11,
                "atk": 1900,
                "def": 1400,
                "level": 4,
                "race": 1,
                "attribute": 16,
            }},
        }}),
    )
    assert card_res["status"] == 200 and card_res["json"]["ok"] is True, card_res
    passcode = int(card_res["json"]["passcode"])

    build_res = rt.dispatch_api_request(
        "POST",
        "/api/workspace/pyodide_tester/guard_pack/build",
        body="{{}}",
    )
    assert build_res["status"] == 200 and build_res["json"]["ok"] is True, build_res

    deck_res = rt.dispatch_api_request(
        "POST",
        "/api/decks",
        body=json.dumps({{
            "id": "guard_deck",
            "name": "Guard Deck",
            "main": [passcode, passcode, passcode],
            "extra": [],
            "side": [],
        }}),
    )
    assert deck_res["status"] == 200 and deck_res["json"]["ok"] is True, deck_res

    exp_res = rt.dispatch_api_request(
        "POST",
        "/api/profile/export",
        query_string="format=raw",
        body="{{}}",
    )
    assert exp_res["status"] == 200 and exp_res["content_type"] == "application/zip", exp_res
finally:
    rt.close()
print("NO_UNVENDORED_STDLIB_OK")
"""
            proc = subprocess.run(
                [sys.executable, "-c", script],
                cwd=isolated_cwd,
                env={"PATH": os.environ.get("PATH", ""), "HOME": str(isolated_cwd)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"Extracted Pyodide-guard run failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("NO_UNVENDORED_STDLIB_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
