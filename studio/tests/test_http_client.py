"""Tests for runtime-agnostic HTTP client, transport hooks, and module integration."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.core.http_client import (
    HttpResponse,
    get_http_transport,
    http_get_bytes,
    http_get_json,
    http_get_text,
    http_post_json,
    http_request,
    is_web_runtime,
    set_http_transport,
)
from studio.core.paths import PACKS_DIR_REL
from studio.core.sync_engine import sync_pack_from_source
from studio.publish.github_auth import get_authenticated_user, start_device_flow
from studio.publish.github_release import build_publishable_bundle, publish_to_github_release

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


def _make_sample_pack(pack_dir: Path, passcode: int = 990800001) -> bytes:
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "pics").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(pack_dir / "cards.cdb")
    conn.executescript(_CDB_SCHEMA)
    conn.execute(
        "INSERT INTO datas VALUES (?, 3, 0, 0, 33, 1800, 1200, 4, 1, 1, 0)",
        (passcode,),
    )
    conn.execute(
        "INSERT INTO texts VALUES (?, ?, ?, '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '')",
        (passcode, "Transport Test Dragon", "Tests HTTP transport."),
    )
    conn.commit()
    conn.close()
    (pack_dir / "strings.conf").write_text("!setname 0x1a0 Transport\n", encoding="utf-8")
    png_bytes = b"\x89PNG\r\n\x1a\nMOCKTRANSPORTPNG"
    (pack_dir / "pics" / f"{passcode}.png").write_bytes(png_bytes)
    return png_bytes


class TestHttpClientCore(unittest.TestCase):
    """Unit tests for HttpResponse, runtime detection, transport switching, and helpers."""

    def setUp(self) -> None:
        self.addCleanup(set_http_transport, None)

    def test_is_web_runtime_env_toggle(self) -> None:
        prev = os.environ.get("STUDIO_RUNTIME")
        try:
            os.environ.pop("STUDIO_RUNTIME", None)
            self.assertFalse(is_web_runtime())
            os.environ["STUDIO_RUNTIME"] = "desktop"
            self.assertFalse(is_web_runtime())
            os.environ["STUDIO_RUNTIME"] = "web"
            self.assertTrue(is_web_runtime())
        finally:
            if prev is None:
                os.environ.pop("STUDIO_RUNTIME", None)
            else:
                os.environ["STUDIO_RUNTIME"] = prev

    def test_http_response_text_and_json(self) -> None:
        resp = HttpResponse(status=200, headers={"Content-Type": "application/json"}, body=b'{"ok": true}')
        self.assertEqual(resp.text, '{"ok": true}')
        self.assertEqual(resp.json(), {"ok": True})

        bad_utf8 = HttpResponse(status=200, body=b"abc\xffxyz")
        self.assertEqual(bad_utf8.text, "abc\ufffdxyz")

    def test_set_get_transport_and_convenience_helpers(self) -> None:
        default_transport = get_http_transport()
        calls: list[tuple[str, str, dict[str, str], bytes | None, float]] = []

        def fake_transport(
            url: str,
            method: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> HttpResponse:
            calls.append((url, method, headers, body, timeout))
            if url.endswith("/bytes"):
                return HttpResponse(200, {"X-Test": "1"}, b"\x00\x01\x02")
            if url.endswith("/text"):
                return HttpResponse(200, {}, "hello world".encode("utf-8"))
            if url.endswith("/json"):
                return HttpResponse(200, {}, json.dumps({"count": 3}).encode("utf-8"))
            if url.endswith("/post") and method == "POST":
                sent = json.loads((body or b"{}").decode("utf-8"))
                return HttpResponse(201, {}, json.dumps({"echo": sent}).encode("utf-8"))
            if url.endswith("/err"):
                return HttpResponse(422, {"X-Err": "bad"}, b'{"error": "validation_failed"}')
            return HttpResponse(404, {}, b"not found")

        set_http_transport(fake_transport)
        self.assertIs(get_http_transport(), fake_transport)

        self.assertEqual(http_get_bytes("https://example.invalid/bytes"), b"\x00\x01\x02")
        self.assertEqual(http_get_text("https://example.invalid/text"), "hello world")
        self.assertEqual(http_get_json("https://example.invalid/json"), {"count": 3})
        self.assertEqual(
            http_post_json("https://example.invalid/post", {"hello": "web"}),
            {"echo": {"hello": "web"}},
        )

        # http_request returns 4xx HttpResponse by default unless raise_for_status=True.
        raw_err_resp = http_request("https://example.invalid/err")
        self.assertEqual(raw_err_resp.status, 422)
        self.assertEqual(raw_err_resp.json(), {"error": "validation_failed"})

        for fn in (
            lambda: http_request("https://example.invalid/err", raise_for_status=True),
            lambda: http_get_bytes("https://example.invalid/err"),
            lambda: http_get_text("https://example.invalid/err"),
            lambda: http_get_json("https://example.invalid/err"),
            lambda: http_post_json("https://example.invalid/err", {"a": 1}),
        ):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                fn()
            try:
                self.assertEqual(ctx.exception.code, 422)
                self.assertEqual(ctx.exception.status, 422)
                self.assertEqual(ctx.exception.headers.get("X-Err"), "bad")
                self.assertEqual(ctx.exception.read(), b'{"error": "validation_failed"}')
            finally:
                ctx.exception.close()

        set_http_transport(None)
        self.assertIs(get_http_transport(), default_transport)
        self.assertGreaterEqual(len(calls), 9)

    def test_default_urllib_transport_against_local_server(self) -> None:
        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/ok.json":
                    payload = b'{"status":"ok"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                err = b'{"error":"missing"}'
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            self.assertEqual(http_get_json(f"{base}/ok.json"), {"status": "ok"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                http_get_json(f"{base}/nope")
            try:
                self.assertEqual(ctx.exception.code, 404)
                self.assertEqual(ctx.exception.read(), b'{"error":"missing"}')
            finally:
                ctx.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class TestHttpTransportIntegration(unittest.TestCase):
    """Verify github_auth, github_release, and sync_engine route default calls via http_client."""

    def setUp(self) -> None:
        self.addCleanup(set_http_transport, None)

    def test_github_auth_and_release_use_custom_transport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack_src"
            _make_sample_pack(src)
            bundle = build_publishable_bundle(
                src,
                creator_id="alice",
                pack_id="web-pack",
                out_dir=root / "dist",
                key_dir=root / "keys",
                art_privacy="public",
            )

            seen_urls: list[tuple[str, str]] = []
            uploaded_assets: list[str] = []

            def mock_transport(
                url: str,
                method: str,
                headers: dict[str, str],
                body: bytes | None,
                timeout: float,
            ) -> HttpResponse:
                seen_urls.append((method, url))
                if method == "POST" and url.endswith("/login/device/code"):
                    return HttpResponse(
                        200,
                        {},
                        json.dumps(
                            {
                                "device_code": "dev_123",
                                "user_code": "WXYZ-9876",
                                "verification_uri": "https://github.com/login/device",
                                "expires_in": 900,
                                "interval": 5,
                            }
                        ).encode("utf-8"),
                    )
                if method == "GET" and url.endswith("/user"):
                    return HttpResponse(
                        200,
                        {},
                        json.dumps({"login": "alice", "name": "Alice", "id": 7}).encode("utf-8"),
                    )
                if method == "GET" and url.endswith("/repos/alice/edopro-custom-packs"):
                    return HttpResponse(
                        200, {}, json.dumps({"id": 1, "name": "edopro-custom-packs"}).encode("utf-8")
                    )
                if method == "GET" and "/releases/tags/" in url:
                    return HttpResponse(404, {}, json.dumps({"message": "Not Found"}).encode("utf-8"))
                if method == "POST" and url.endswith("/releases"):
                    return HttpResponse(
                        201,
                        {},
                        json.dumps(
                            {
                                "id": 55,
                                "html_url": "https://github.com/alice/edopro-custom-packs/releases/tag/v1.0.0",
                                "upload_url": "https://uploads.github.com/repos/alice/edopro-custom-packs/releases/55/assets{?name,label}",
                                "assets": [],
                            }
                        ).encode("utf-8"),
                    )
                if method == "POST" and "uploads.github.com" in url:
                    name = url.split("name=")[-1]
                    uploaded_assets.append(name)
                    return HttpResponse(
                        201,
                        {},
                        json.dumps(
                            {
                                "id": len(uploaded_assets),
                                "name": name,
                                "size": len(body or b""),
                                "browser_download_url": f"https://github.com/alice/edopro-custom-packs/releases/download/v1.0.0/{name}",
                            }
                        ).encode("utf-8"),
                    )
                return HttpResponse(404, {}, b"{}")

            set_http_transport(mock_transport)

            flow = start_device_flow(client_id="cid-123", scopes="repo")
            self.assertEqual(flow["device_code"], "dev_123")

            user = get_authenticated_user("gho_test_token")
            self.assertEqual(user["login"], "alice")

            pub = publish_to_github_release(
                "gho_test_token",
                "alice",
                "edopro-custom-packs",
                "v1.0.0",
                bundle,
                include_public_art=True,
            )
            self.assertEqual(pub["release_id"], 55)
            self.assertIn("pack.json", uploaded_assets)
            self.assertIn("alice__web-pack-pack.tar.gz", uploaded_assets)
            self.assertIn("990800001.png", uploaded_assets)
            self.assertTrue(any(u.endswith("/login/device/code") for _, u in seen_urls))
            self.assertTrue(any(u.endswith("/user") for _, u in seen_urls))
            self.assertTrue(any("uploads.github.com" in u for _, u in seen_urls))

            # Explicit http_fn must still override the global transport.
            def explicit_http(req: Any, **_kw: Any) -> Any:
                class _Resp:
                    status = 200
                    headers = {}

                    def read(self) -> bytes:
                        return json.dumps({"login": "override-user", "id": 99}).encode("utf-8")

                return _Resp()

            override_user = get_authenticated_user("gho_test_token", http_fn=explicit_http)
            self.assertEqual(override_user["login"], "override-user")

    def test_sync_engine_uses_custom_transport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "profile"
            profile.mkdir(parents=True, exist_ok=True)
            src = root / "pack_src"
            png_bytes = _make_sample_pack(src, passcode=990800002)

            base_dl = "https://github.com/carol/edopro-custom-packs/releases/latest/download"
            bundle = build_publishable_bundle(
                src,
                creator_id="carol",
                pack_id="transport-sync",
                out_dir=root / "dist",
                key_dir=root / "keys",
                pack_version="1.0.0",
                art_privacy="public",
                art_base_url=base_dl,
            )

            routes: dict[str, bytes] = {
                f"{base_dl}/pack.json": Path(bundle["pack_json_path"]).read_bytes(),
                f"{base_dl}/carol__transport-sync-pack.tar.gz": Path(
                    bundle["archive_path"]
                ).read_bytes(),
                f"{base_dl}/990800002.png": png_bytes,
            }
            fetched_urls: list[str] = []

            def sync_transport(
                url: str,
                method: str,
                headers: dict[str, str],
                body: bytes | None,
                timeout: float,
            ) -> HttpResponse:
                fetched_urls.append(url)
                if url in routes:
                    return HttpResponse(200, {}, routes[url])
                return HttpResponse(404, {}, b"Not Found")

            set_http_transport(sync_transport)

            res = sync_pack_from_source(
                profile,
                "carol",
                no_vendor_check=True,
                allow_unsigned=False,
            )
            self.assertTrue(res["ok"])
            self.assertIn(f"{base_dl}/pack.json", fetched_urls)
            self.assertIn(f"{base_dl}/carol__transport-sync-pack.tar.gz", fetched_urls)
            self.assertIn(f"{base_dl}/990800002.png", fetched_urls)
            synced_png = profile / PACKS_DIR_REL / "carol__transport-sync" / "pics" / "990800002.png"
            self.assertTrue(synced_png.is_file())
            self.assertEqual(synced_png.read_bytes(), png_bytes)


if __name__ == "__main__":
    unittest.main()
