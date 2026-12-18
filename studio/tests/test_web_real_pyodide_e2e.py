"""Real Pyodide v0.27.4 + ocgcore.wasm + IndexedDB headless-Chrome E2E parity suite.

Tests the built static ``dist-web/`` website bundle under a GitHub Pages-style
subpath (``/edopro-roes/``) against real Pyodide (or ``EDOPRO_PYODIDE_INDEX_URL``),
a local CORS Edge Proxy mock, real IndexedDB persistence across reload, and
real ``ocgcore.wasm`` verification + duel simulation — with zero ``_MOCK_PYODIDE_MJS`` stubs.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from studio.core.paths import STUDIO_ROOT
from studio.net.room_host import encode_room_code
from studio.tests.test_ui_e2e_browser import (
    _CDPClient,
    _HeadlessChromeSession,
    _find_button_by_text,
    _find_chrome_binary,
    _find_input_by_label,
    _js_str,
)
from studio.tests.test_web_mode_e2e import (
    _REQUIRED_DIST_WEB_FILES,
    _ensure_dist_web,
    _pass_chain_prompts_until,
)

DEFAULT_REAL_PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.4/full/"
SUBPATH_PREFIX = "/edopro-roes"


class _SubpathStaticHandler(http.server.BaseHTTPRequestHandler):
    """Serve ``dist-web/`` strictly under ``/edopro-roes/`` to catch root-relative bugs."""

    extensions_map: dict[str, str] = {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".wasm": "application/wasm",
        ".zip": "application/zip",
        ".gz": "application/gzip",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".ico": "image/x-icon",
    }

    def __init__(
        self,
        *args: Any,
        root_dir: Path,
        request_log: list[dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        self._root_dir = root_dir.resolve()
        self._request_log = request_log
        super().__init__(*args, **kwargs)

    def _record_and_send(self, method: str, send_body: bool) -> None:
        raw_path = urllib.parse.urlsplit(self.path).path
        prefix_slash = f"{SUBPATH_PREFIX}/"

        if raw_path == SUBPATH_PREFIX:
            self._request_log.append({"method": method, "path": raw_path, "status": 301})
            self.send_response(301)
            self.send_header("Location", prefix_slash)
            self.end_headers()
            return

        if not raw_path.startswith(prefix_slash):
            self._request_log.append({"method": method, "path": raw_path, "status": 404})
            self.send_error(404, f"Not under {prefix_slash}: {raw_path}")
            return

        rel = urllib.parse.unquote(raw_path[len(prefix_slash) :]).lstrip("/")
        if not rel:
            rel = "index.html"

        candidate = (self._root_dir / rel).resolve()
        if (
            candidate != self._root_dir
            and self._root_dir not in candidate.parents
        ):
            self._request_log.append({"method": method, "path": raw_path, "status": 403})
            self.send_error(403)
            return

        if candidate.is_dir():
            candidate = candidate / "index.html"

        if not candidate.is_file():
            self._request_log.append({"method": method, "path": raw_path, "status": 404})
            self.send_error(404, f"Missing static file: {rel}")
            return

        data = candidate.read_bytes()
        ctype = self.extensions_map.get(
            candidate.suffix.lower(), "application/octet-stream"
        )
        self._request_log.append({"method": method, "path": raw_path, "status": 200})
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if send_body:
            self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._record_and_send("GET", True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._record_and_send("HEAD", False)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class _MockEdgeProxyHandler(http.server.BaseHTTPRequestHandler):
    """Local CORS-enabled Edge Worker mock for testing Pyodide sync XHR -> /proxy."""

    def __init__(
        self,
        *args: Any,
        proxy_log: list[dict[str, Any]],
        **kwargs: Any,
    ) -> None:
        self._proxy_log = proxy_log
        super().__init__(*args, **kwargs)

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Authorization")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def _handle_proxy(self, method: str) -> None:
        split = urllib.parse.urlsplit(self.path)
        params = urllib.parse.parse_qs(split.query)
        target_url = (params.get("url") or [""])[0]
        length = int(self.headers.get("Content-Length") or "0")
        req_body = self.rfile.read(length) if length > 0 else b""
        self._proxy_log.append(
            {
                "method": method,
                "path": split.path,
                "target_url": target_url,
                "body": req_body.decode("utf-8", errors="replace"),
            }
        )

        if split.path == "/proxy" and target_url == "https://github.com/login/device/code":
            payload = json.dumps(
                {
                    "device_code": "dev_e2e_pyodide_123",
                    "user_code": "E2E9-WEB1",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                }
            ).encode("utf-8")
            status = 200
        elif split.path == "/proxy" and target_url == "https://github.com/login/oauth/access_token":
            payload = json.dumps({"error": "authorization_pending"}).encode("utf-8")
            status = 200
        else:
            payload = json.dumps(
                {"error": "unexpected_proxy_target", "target_url": target_url}
            ).encode("utf-8")
            status = 404

        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802
        self._handle_proxy("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle_proxy("POST")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _wait_for_real_web_mode_ready(
    cdp: _CDPClient,
    *,
    timeout: float = 90.0,
    expect_debug_bar: bool = False,
) -> None:
    """Wait until real Pyodide + IndexedDB + Official DB + ocgcore WASM + /api/status are all ready."""
    deadline = time.monotonic() + timeout
    last_body = ""
    while time.monotonic() < deadline:
        snapshot = cdp.eval_js(
            "(() => {"
            " const txt = document.body ? (document.body.innerText || '') : '';"
            " const main = document.querySelector('main.main-content');"
            " const bar = document.querySelector('.web-mode-bar');"
            " const barTxt = bar ? (bar.innerText || '') : '';"
            " return {"
            "   txt,"
            "   barTxt,"
            "   hasBar: Boolean(bar),"
            "   ready: Boolean(main && main.dataset.studioRuntime === 'web' && "
            "     main.dataset.studioBootReady === '1' && "
            "     main.dataset.studioCompatLoaded === '1' && "
            "     main.dataset.studioOfficialDb === '1' && "
            "     main.dataset.studioOcgcoreWasm === '1'),"
            " };"
            "})()"
        ) or {}
        txt = str(snapshot.get("txt") or "")
        bar_txt = str(snapshot.get("barTxt") or "")
        last_body = txt

        if "Browser Studio Failed to Boot" in txt or "Boot Error" in txt:
            raise AssertionError(f"Real Pyodide Website boot failed:\n{txt[:2500]}")

        if bool(snapshot.get("ready")):
            if expect_debug_bar:
                if (
                    bool(snapshot.get("hasBar"))
                    and "Web Mode" in bar_txt
                    and "Official DB" in bar_txt
                    and "ocgcore WASM" in bar_txt
                ):
                    return
            else:
                return
        time.sleep(0.4)

    raise AssertionError(
        f"Timed out after {timeout:.1f}s waiting for real Pyodide Web Mode boot.\n"
        f"Last body:\n{last_body[:2500]}"
    )


def _assert_zero_worker_rpc_errors(cdp: _CDPClient) -> None:
    """Assert Worker RPC telemetry recorded at least one call and zero >= 400 errors."""
    rpc_log = cdp.eval_js("window.__EDOPRO_WORKER_RPC_LOG__ || []") or []
    assert isinstance(rpc_log, list) and len(rpc_log) > 0, (
        "Expected __EDOPRO_WORKER_RPC_LOG__ to record Web Worker RPC calls"
    )
    bad = [entry for entry in rpc_log if not entry.get("ok") or int(entry.get("status", 500)) >= 400]
    assert not bad, f"Unexpected Worker RPC >= 400 / failed entries: {bad}"


class RealPyodideWebsiteE2ETests(unittest.TestCase):
    """End-to-end website tests using real Pyodide, IndexedDB, SW, and ocgcore.wasm."""

    def _require_chrome_and_pyodide_source(self) -> tuple[str, str | None]:
        require_strict = (
            os.environ.get("EDOPRO_REQUIRE_REAL_WEB_E2E") == "1"
            or os.environ.get("EDOPRO_REQUIRE_UI_E2E") == "1"
            or os.environ.get("CI") == "true"
        )
        chrome = _find_chrome_binary()
        if not chrome:
            msg = "Chrome/Chromium binary not found for real-Pyodide website E2E"
            if require_strict:
                self.fail(msg)
            raise unittest.SkipTest(msg)

        custom_pyodide = (os.environ.get("EDOPRO_PYODIDE_INDEX_URL") or "").strip() or None
        probe_url = (
            f"{custom_pyodide.rstrip('/')}/pyodide.mjs"
            if custom_pyodide
            else f"{DEFAULT_REAL_PYODIDE_URL}pyodide.mjs"
        )
        if not require_strict:
            try:
                req = urllib.request.Request(probe_url, method="HEAD")
                with urllib.request.urlopen(req, timeout=5.0):
                    pass
            except Exception as exc:
                raise unittest.SkipTest(
                    f"Real Pyodide CDN unavailable ({probe_url}: {exc}); set EDOPRO_REQUIRE_REAL_WEB_E2E=1 to require"
                )
        return chrome, custom_pyodide

    def _start_subpath_static_server(
        self, dist_web_dir: Path
    ) -> tuple[int, list[dict[str, Any]]]:
        request_log: list[dict[str, Any]] = []
        handler = functools.partial(
            _SubpathStaticHandler,
            root_dir=dist_web_dir,
            request_log=request_log,
        )
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return int(httpd.server_address[1]), request_log

    def _start_mock_edge_proxy(self) -> tuple[int, list[dict[str, Any]]]:
        proxy_log: list[dict[str, Any]] = []
        handler = functools.partial(_MockEdgeProxyHandler, proxy_log=proxy_log)
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return int(httpd.server_address[1]), proxy_log

    def test_real_pyodide_subpath_full_web_parity_walkthrough(self) -> None:
        chrome_bin, custom_pyodide = self._require_chrome_and_pyodide_source()
        dist_web_dir = STUDIO_ROOT / "web" / "dist-web"
        _ensure_dist_web(dist_web_dir)

        for rel in _REQUIRED_DIST_WEB_FILES:
            fpath = dist_web_dir / rel
            self.assertTrue(fpath.is_file(), f"Missing required dist-web artifact: {fpath}")
            self.assertGreater(fpath.stat().st_size, 0, f"Empty dist-web artifact: {fpath}")

        static_port, static_requests = self._start_subpath_static_server(dist_web_dir)
        edge_port, edge_proxy_log = self._start_mock_edge_proxy()
        edge_proxy_url = f"http://127.0.0.1:{edge_port}"

        def _web_url(extra_query: dict[str, str] | None = None) -> str:
            params: dict[str, str] = {"edge_proxy": edge_proxy_url}
            if custom_pyodide:
                params["pyodide"] = custom_pyodide
            if extra_query:
                params.update(extra_query)
            return (
                f"http://127.0.0.1:{static_port}{SUBPATH_PREFIX}/?"
                + urllib.parse.urlencode(params)
            )

        browser = _HeadlessChromeSession(chrome_bin)
        self.addCleanup(browser.close)
        cdp = browser.start()

        # 1. Boot real Pyodide v0.27.4 + Official DB + ocgcore WASM under /edopro-roes/ in clean Normal Mode
        cdp.navigate(_web_url())
        _wait_for_real_web_mode_ready(cdp, timeout=90.0)
        self.assertIsNone(
            cdp.eval_js("document.querySelector('.web-mode-bar')"),
            "Normal Mode must hide Web Mode runtime banner once booted",
        )
        self.assertIsNone(
            cdp.eval_js("document.querySelector('button[title=\"Copy full compatibility hash\"]')"),
            "Normal Mode must hide Profile Compat hash from sidebar",
        )

        # Verify Service Worker registration under /edopro-roes/
        sw_state = cdp.eval_js(
            "(async () => {"
            " if (!('serviceWorker' in navigator)) return { supported: false };"
            " try {"
            "   const regs = await navigator.serviceWorker.getRegistrations();"
            "   return { supported: true, count: regs.length, scopes: regs.map(r => r.scope) };"
            " } catch (e) {"
            "   return { supported: true, error: String(e) };"
            " }"
            "})()"
        )
        self.assertIsNone((sw_state or {}).get("error"), f"Service worker error: {sw_state}")

        # 1b. Friends & Trust: verify Friend explanation callout, add a friend, and verify Export Friends List
        cdp.click_element(
            _find_button_by_text("Friends & Trust", root_js="document.querySelector('nav.nav-list')"),
            desc="Friends & Trust nav tab",
        )
        cdp.wait_js(
            "document.body.innerText.includes('What adding a Friend does:') && "
            "Boolean(document.querySelector('#friend-id-input'))",
            desc="Friends & Trust explanation callout rendered",
        )
        cdp.type_into("document.querySelector('#friend-id-input')", "web-friend", desc="Friend Alias")
        cdp.type_into("document.querySelector('#friend-source-input')", "web-friend/demo", desc="Friend Source")
        cdp.click_element(_find_button_by_text("Add Friend Alias"), desc="Add Friend Alias")
        cdp.wait_js(
            "document.body.innerText.includes('1 saved') && "
            "Boolean(" + _find_button_by_text("Export Friends List") + ")",
            desc="Friend saved and Export Friends List enabled",
        )
        cdp.click_element(_find_button_by_text("Export Friends List"), desc="Export Friends List")

        # 2. Card Creator & Publish: clean Normal Mode (no reserved blocks / local draft banners), input editability, create pack + card, check preview art Blob/Data URL
        cdp.click_element(
            _find_button_by_text("Card Creator & Publish"),
            desc="Card Creator & Publish nav tab",
        )
        cdp.wait_js(
            "document.body.innerText.includes('Card Creator & Publish')",
            desc="Creator & Publish header rendered in Web Mode",
        )
        cdp.click_element(
            _find_button_by_text("+ New Custom Pack"),
            desc="+ New Custom Pack button",
        )
        modal_js = "document.querySelector('[aria-labelledby=\"new-pack-modal-title\"]')"
        cdp.wait_js(f"Boolean({modal_js})", desc="New Custom Pack modal open")
        self.assertFalse(
            bool(cdp.eval_js(f"({modal_js}?.innerText || '').includes('Automatically Reserved Creator Blocks')")),
            "Normal Mode must hide Automatically Reserved Creator Blocks in New Custom Pack modal",
        )
        self.assertFalse(
            bool(cdp.eval_js(f"({modal_js}?.innerText || '').includes('Binds on First Publish')")),
            "Normal Mode must hide Local Draft identity binding banner in New Custom Pack modal",
        )
        cdp.type_into(
            f"{modal_js}.querySelector('input[placeholder=\"e.g. astral-knights\"]')",
            "web_e2e_pack",
            desc="Pack ID",
        )
        cdp.type_into(
            f"{modal_js}.querySelector('input[placeholder=\"e.g. Astral Knights\"]')",
            "Web E2E Pack",
            desc="Set Title",
        )
        cdp.assert_all_visible_inputs_editable("Web Mode New Custom Pack modal")
        cdp.click_element(
            _find_button_by_text("Create Custom Pack", root_js=modal_js),
            desc="Create Custom Pack submit",
        )
        cdp.wait_js(
            f"!{modal_js} && Boolean(document.querySelector('input[placeholder=\"e.g. Astral Vanguard\"]'))",
            desc="Card Form loaded for Web E2E Pack",
        )

        cdp.type_into(
            "document.querySelector('input[placeholder=\"e.g. Astral Vanguard\"]')",
            "Web Pyodide Knight",
            desc="Card Name",
        )
        cdp.type_into(_find_input_by_label("Level"), "4", desc="Card Level")
        cdp.type_into(_find_input_by_label("ATK"), "1900", desc="Card ATK")
        cdp.type_into(_find_input_by_label("DEF"), "1400", desc="Card DEF")
        cdp.type_into(
            "document.querySelector('textarea[placeholder=\"Write PSCT card effect text...\"]')",
            "Pay 500 LP; draw 1 card.",
            desc="Card PSCT effect",
        )
        swept_creator = cdp.assert_all_visible_inputs_editable("Web Mode Card Creator form")
        self.assertGreaterEqual(swept_creator, 6)

        cdp.click_element(_find_button_by_text("Create Card"), desc="Create Card submit")
        cdp.wait_js(
            "document.body.innerText.includes('Cards & Art (1)') && "
            "Array.from(document.querySelectorAll('aside button')).some(b => (b.innerText || '').includes('Web Pyodide Knight'))",
            timeout=20.0,
            desc="Web Pyodide Knight created inside real Pyodide VFS",
        )

        # Verify card art preview renders cleanly via binary Worker RPC (blob: or data: URL)
        cdp.wait_js(
            "(() => {"
            " const img = document.querySelector('img[alt=\"Web Pyodide Knight\"]');"
            " return Boolean(img && img.complete && img.naturalWidth > 0 && "
            "   (img.src.startsWith('blob:') || img.src.startsWith('data:image/')));"
            "})()",
            timeout=15.0,
            desc="Web Pyodide Knight card preview art loaded via blob/data URL",
        )

        # 3. Sync XHR -> Edge CORS Proxy roundtrip via Publish Panel ("Sign in with OAuth")
        cdp.click_element(_find_button_by_text("Test & Publish"), desc="Test & Publish tab")
        cdp.wait_js(
            "document.body.innerText.includes('GitHub Publishing Account') && "
            "!document.body.innerText.includes('CORS Edge Proxy Active') && "
            "Boolean(" + _find_button_by_text("Sign in with OAuth") + ")",
            timeout=15.0,
            desc="Publish panel shows Sign in with OAuth and hides internal CORS Edge Proxy banner in Normal Mode",
        )
        cdp.click_element(
            _find_button_by_text("Sign in with OAuth"),
            desc="Sign in with OAuth Device Flow button",
        )
        cdp.wait_js(
            "document.body.innerText.includes('E2E9-WEB1')",
            timeout=25.0,
            desc="Edge CORS Proxy returned GitHub Device Flow user_code E2E9-WEB1",
        )
        self.assertTrue(
            any(
                e.get("target_url") == "https://github.com/login/device/code"
                for e in edge_proxy_log
            ),
            f"Expected mock Edge Proxy to receive GitHub Device Flow call; log={edge_proxy_log}",
        )
        # Cancel device flow polling cleanly before moving tabs
        cdp.click_element(
            _find_button_by_text("Cancel"),
            desc="Cancel GitHub Device Flow polling",
        )

        # 4. Visual Effect Studio + 3-way PSCT parse + real ocgcore.wasm Card Verifier + 2-Tab Custom Block Studio
        cdp.click_element(
            _find_button_by_text("Visual Effect Studio"),
            desc="Visual Effect Studio nav tab",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('textarea.ve-psct-textarea')) && "
            "Array.from(document.querySelectorAll('.ve-top-select')).some("
            "  s => s.selectedOptions[0] && s.selectedOptions[0].text.includes('Web Pyodide Knight')) && "
            "!document.body.innerText.includes('Translating...') && "
            "!document.body.innerText.includes('Compiling...')",
            timeout=20.0,
            desc="Visual Effect Studio loaded Web Pyodide Knight in real Pyodide",
        )
        cdp.type_into(
            "document.querySelector('textarea.ve-psct-textarea')",
            "Pay 500 LP; draw 2 cards.",
            desc="Visual Editor PSCT textarea",
        )
        cdp.click_element(
            _find_button_by_text("Parse PSCT → Visual Blocks"),
            desc="Parse PSCT -> Visual Blocks button",
        )
        cdp.wait_js(
            "document.querySelectorAll('.ve-scratch-block').length >= 1 && "
            "(document.querySelector('textarea.ve-lua-textarea')?.value || '').includes('Duel.Draw')",
            timeout=15.0,
            desc="Real Pyodide parsed PSCT to Visual Blocks + Lua",
        )
        cdp.click_element(
            "document.querySelector('button[aria-label=\"Verify in ocgcore\"]')",
            desc="Test Card / Verify in ocgcore button",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('.ve-verify-pill.is-pass')) && "
            "((document.querySelector('.ve-verify-pill')?.innerText || '').trim() === 'Verified')",
            timeout=25.0,
            desc="Real ocgcore.wasm Worker Verifier returned plain-English Verified pill in Normal Mode",
        )

        # Verify 2-Tab Custom Block Studio defaults to Visual Macro Block (No Lua Required)
        cdp.click_element(_find_button_by_text("New Custom Block"), desc="New Custom Block button")
        cbm_js = "document.querySelector('[aria-label=\"Create Custom Publishable Block\"]')"
        cdp.wait_js(
            f"Boolean({cbm_js}) && "
            f"Array.from({cbm_js}.querySelectorAll('[role=\"tab\"]')).find(t => t.getAttribute('aria-selected') === 'true')?.innerText.includes('Visual Macro Block')",
            desc="2-tab Custom Block Studio opened on Visual Macro Block tab",
        )
        cdp.click_element(_find_button_by_text("Cancel", root_js=cbm_js), desc="Close Custom Block Studio")
        cdp.wait_js(f"!{cbm_js}", desc="Custom Block Studio closed")

        # 5. IndexedDB VFS Persistence across full browser reload
        _assert_zero_worker_rpc_errors(cdp)
        cdp.reload(timeout=25.0)
        _wait_for_real_web_mode_ready(cdp, timeout=90.0)
        cdp.click_element(
            _find_button_by_text("Card Creator & Publish"),
            desc="Card Creator & Publish after full reload",
        )
        cdp.wait_js(
            "Array.from(document.querySelectorAll('aside button')).some("
            "  b => (b.innerText || '').includes('Web Pyodide Knight'))",
            timeout=20.0,
            desc="IndexedDB VFS restored Web Pyodide Knight across page reload",
        )

        # 6. Hybrid Deck Builder (Official cards-web.cdb + custom card) -> Dual-Seat WASM Duel -> Replay
        cdp.click_element(
            _find_button_by_text("Deck Builder", root_js="document.querySelector('nav.nav-list')"),
            desc="Deck Builder nav tab",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('input[aria-label=\"Search official and custom cards\"]')) && "
            "Boolean(" + _find_button_by_text("+ New Deck") + ")",
            desc="Deck Builder loaded in real Pyodide",
        )
        cdp.click_element(_find_button_by_text("+ New Deck"), desc="+ New Deck button")
        deck_modal_js = "document.querySelector('[aria-labelledby=\"new-deck-modal-title\"]')"
        cdp.wait_js(f"Boolean({deck_modal_js})", desc="Create New Deck modal open")
        self.assertIsNone(
            cdp.eval_js(f"{deck_modal_js}.querySelector('#new-deck-id-input')"),
            "Normal Mode should auto-derive Deck ID instead of showing Safe Deck ID input",
        )
        cdp.type_into(
            f"{deck_modal_js}.querySelector('#new-deck-name-input')",
            "Web Smoke Deck",
            desc="Deck display name",
        )
        cdp.click_element(
            _find_button_by_text("Create Deck", root_js=deck_modal_js),
            desc="Create Deck submit",
        )
        cdp.wait_js(
            f"!{deck_modal_js} && document.body.innerText.includes('Web Smoke Deck')",
            desc="Web Smoke Deck active in Deck Builder",
        )

        search_input_js = "document.querySelector('input[aria-label=\"Search official and custom cards\"]')"
        cdp.type_into(search_input_js, "Web Pyodide Knight", desc="Search custom card")
        add_custom_js = "document.querySelector('button[aria-label=\"Add Web Pyodide Knight to Main Deck\"]')"
        cdp.wait_js(f"Boolean({add_custom_js}) && !document.body.innerText.includes('Searching...')", desc="Web Pyodide Knight search result settled")
        time.sleep(0.35)
        for expected_count in (1, 2, 3):
            cdp.click_element(add_custom_js, desc=f"Add custom card #{expected_count}")
            cdp.wait_js(
                f"document.body.innerText.includes('{expected_count} / 60')",
                timeout=10.0,
                desc=f"Main Deck count {expected_count} / 60",
            )

        cdp.type_into(search_input_js, "Alexandrite Dragon", desc="Search official card in cards-web.cdb")
        add_official_js = "document.querySelector('button[aria-label=\"Add Alexandrite Dragon to Main Deck\"]')"
        cdp.wait_js(f"Boolean({add_official_js}) && !document.body.innerText.includes('Searching...')", desc="Alexandrite Dragon result settled")
        time.sleep(0.35)
        for expected_count in (4, 5, 6):
            cdp.click_element(add_official_js, desc=f"Add official card #{expected_count}")
            cdp.wait_js(
                f"document.body.innerText.includes('{expected_count} / 60')",
                timeout=10.0,
                desc=f"Main Deck count {expected_count} / 60",
            )

        cdp.click_element(_find_button_by_text("Save Deck"), desc="Save Deck button")
        cdp.wait_js(
            "!document.body.innerText.includes('Saving...')",
            timeout=15.0,
            desc="Deck saved to IndexedDB VFS",
        )

        cdp.click_element(_find_button_by_text("Playtest Deck"), desc="Playtest Deck button")
        cdp.wait_js(
            "document.body.innerText.includes('Interactive Duel Arena') && "
            "Boolean(document.querySelector('select[aria-label=\"Select Player 1 deck\"]'))",
            timeout=15.0,
            desc="Navigated to Duel Arena",
        )
        cdp.wait_js(
            "Array.from(document.querySelector('select[aria-label=\"Select Player 1 deck\"]')?.options || []).some(o => o.value === 'deck:web-smoke-deck')",
            desc="web-smoke-deck option loaded",
        )
        cdp.eval_js(
            "(() => {"
            " for (const sel of [document.querySelector('select[aria-label=\"Select Player 1 deck\"]'), document.querySelector('select[aria-label=\"Select Player 2 deck\"]')]) {"
            "   if (sel && sel.value !== 'deck:web-smoke-deck') {"
            "     const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;"
            "     setter.call(sel, 'deck:web-smoke-deck');"
            "     sel.dispatchEvent(new Event('change', { bubbles: true }));"
            "   }"
            " }"
            "})()"
        )
        cdp.click_element(
            _find_button_by_text("Start Dual-Seat Playtest"),
            desc="Start Dual-Seat Playtest",
        )
        cdp.wait_js(
            "(() => {"
            " const lps = Array.from(document.querySelectorAll('.duel-lp-readout')).map(e => (e.textContent || '').trim());"
            " const handCards = document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card.is-actionable').length;"
            " return lps.length === 2 && lps.every(t => t === '8000 LP') && handCards >= 1;"
            "})()",
            timeout=25.0,
            desc="Real ocgcore.wasm Duel Arena started cleanly (8000 LP + actionable Hand)",
        )

        # Normal Summon first actionable monster -> End Turn -> Surrender -> Watch Replay
        cdp.click_element(
            "document.querySelector('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card.is-actionable')",
            desc="Actionable Hand monster",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('.duel-action-menu')) && "
            "Boolean(" + _find_button_by_text("Normal Summon", root_js="document.querySelector('.duel-action-menu')") + ")",
            desc="Normal Summon action menu open",
        )
        cdp.click_element(
            _find_button_by_text("Normal Summon", root_js="document.querySelector('.duel-action-menu')"),
            desc="Normal Summon action",
        )
        summon_deadline = time.monotonic() + 10.0
        while time.monotonic() < summon_deadline:
            if cdp.eval_js("document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card').length === 4"):
                break
            if cdp.eval_js("Boolean(document.querySelector('.duel-zone-slot.is-place-target'))"):
                cdp.click_element("document.querySelector('.duel-zone-slot.is-place-target')", desc="Zone slot")
                time.sleep(0.15)
                continue
            if cdp.eval_js("Boolean(document.querySelector('[role=\"dialog\"]'))"):
                atk_btn = _find_button_by_text("Attack", root_js="document.querySelector('[role=\"dialog\"]')")
                if cdp.eval_js(f"Boolean({atk_btn})"):
                    cdp.click_element(atk_btn, desc="Attack position")
                    time.sleep(0.15)
                    continue
            time.sleep(0.1)

        cdp.wait_js(
            "document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card').length === 4",
            timeout=10.0,
            desc="Monster Normal Summoned onto field",
        )
        _pass_chain_prompts_until(
            cdp,
            _find_button_by_text("End Turn", root_js="document.querySelector('.duel-phase-actions')"),
            timeout=15.0,
            desc="End Turn available",
        )
        cdp.click_element(
            _find_button_by_text("End Turn", root_js="document.querySelector('.duel-phase-actions')"),
            desc="End Turn",
        )
        _pass_chain_prompts_until(
            cdp,
            "/Turn\\s*2/i.test(document.querySelector('.duel-turn-pill')?.textContent || '') && !document.querySelector('[role=\"dialog\"]')",
            timeout=15.0,
            desc="Turn 2 ready without blocking chain modal",
        )
        cdp.click_element(
            _find_button_by_text("Surrender", root_js="document.querySelector('.duel-phase-actions')"),
            desc="Surrender",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('.duel-winner-banner')) && "
            "Boolean(" + _find_button_by_text("Export Replay") + ") && "
            "Boolean(" + _find_button_by_text("Watch Replay") + ")",
            timeout=15.0,
            desc="Duel winner banner & Replay buttons shown",
        )
        cdp.click_element(_find_button_by_text("Export Replay"), desc="Export Replay")
        cdp.click_element(_find_button_by_text("Watch Replay"), desc="Watch Replay")
        cdp.wait_js(
            "document.querySelector('button[role=\"tab\"][aria-selected=\"true\"]')?.innerText.includes('Replay Playback') && "
            "Boolean(document.querySelector('.duel-replay-controls button[title=\"Step Forward\"]'))",
            timeout=20.0,
            desc="Replay Playback loaded",
        )
        cdp.click_element(
            "document.querySelector('.duel-replay-controls button[title=\"Step Forward\"]')",
            desc="Replay Step Forward",
        )
        cdp.wait_js(
            "(() => {"
            " const b = Array.from(document.querySelectorAll('.duel-replay-controls .badge')).find(el => (el.innerText || '').includes('Step '));"
            " const m = (b?.innerText || '').match(/Step\\s+(\\d+)\\s+\\/\\s+(\\d+)/);"
            " return Boolean(m && Number(m[1]) >= 1 && Number(m[2]) >= 1);"
            "})()",
            timeout=10.0,
            desc="Replay stepped forward cleanly",
        )

        # 7. Portable Profile Migration export in real Pyodide
        cdp.click_element(
            _find_button_by_text("Custom Packs", root_js="document.querySelector('nav.nav-list')"),
            desc="Custom Packs nav tab",
        )
        cdp.click_element(_find_button_by_text("Open Migration"), desc="Open Migration")
        cdp.wait_js(
            "Boolean(" + _find_button_by_text("Export .edopro-profile.zip") + ")",
            desc="Export .edopro-profile.zip button visible",
        )
        prev_exports = len(
            [
                e
                for e in (cdp.eval_js("window.__EDOPRO_WORKER_RPC_LOG__ || []") or [])
                if e.get("path") == "/api/profile/export"
            ]
        )
        cdp.click_element(
            _find_button_by_text("Export .edopro-profile.zip"),
            desc="Export Profile Bundle button",
        )
        cdp.wait_until(
            lambda: any(
                e.get("path") == "/api/profile/export" and e.get("status") == 200
                for e in (cdp.eval_js("window.__EDOPRO_WORKER_RPC_LOG__ || []") or [])[prev_exports:]
            ),
            timeout=20.0,
            desc="Worker RPC POST /api/profile/export 200 response",
        )
        _assert_zero_worker_rpc_errors(cdp)

        # 7b. Toggle Debug Mode ON in bottom-of-sidebar Settings -> verify Debug panels & Web-only separation -> toggle back OFF
        cdp.click_element("document.querySelector('button[aria-label=\"Settings\"]')", desc="Settings nav button")
        cdp.wait_js("Boolean(document.querySelector('#settings-debug-mode-toggle'))", desc="Settings page Debug Mode toggle")
        cdp.click_element("document.querySelector('#settings-debug-mode-toggle')", desc="Enable Debug Mode")
        cdp.wait_js(
            "Boolean(document.querySelector('.nav-debug-pill')) && "
            "Boolean(document.querySelector('.web-mode-bar')) && "
            "Boolean(document.querySelector('button[title=\"Copy full compatibility hash\"]')) && "
            "Boolean(document.querySelector('#settings-edge-proxy-url'))",
            timeout=15.0,
            desc="Debug Mode enabled sidebar indicator, Web Mode bar, Profile Compat, and Edge Proxy override",
        )
        cdp.click_element("document.querySelector('#settings-debug-mode-toggle')", desc="Disable Debug Mode")
        cdp.wait_js(
            "!document.querySelector('.nav-debug-pill') && !document.querySelector('.web-mode-bar')",
            timeout=10.0,
            desc="Debug Mode toggled back OFF cleanly",
        )

        # 8. Subpath deep links (?subscribe= and ?room=)
        cdp.navigate(_web_url({"subscribe": "test-creator/demo-pack"}))
        _wait_for_real_web_mode_ready(cdp, timeout=90.0)
        cdp.wait_js(
            "document.querySelector('input[aria-label=\"Pack source\"]')?.value === 'test-creator/demo-pack'",
            timeout=15.0,
            desc="PacksPage source prefilled from subpath ?subscribe= deep link",
        )
        _assert_zero_worker_rpc_errors(cdp)

        demo_room = encode_room_code(
            {
                "host": "127.0.0.1",
                "port": 7911,
                "room_name": "Web Subpath Room",
                "required_packs": [],
                "web_relay": {
                    "relay_url": edge_proxy_url,
                    "room_id": "subpath_e2e_room",
                },
            }
        )
        cdp.navigate(_web_url({"room": demo_room}))
        _wait_for_real_web_mode_ready(cdp, timeout=90.0)
        cdp.wait_js(
            "document.body.innerText.includes('Play & Host Room') && "
            f"(document.querySelector('#web-join-room-input')?.value || '') === {_js_str(demo_room)} && "
            "document.body.innerText.includes('Web Subpath Room') && "
            "document.body.innerText.includes('Browser Cross-Play Supported')",
            timeout=15.0,
            desc="Play & Host Room decoded subpath ?room= deep link cleanly",
        )
        _assert_zero_worker_rpc_errors(cdp)

        # 9. Final strict HTTP / Static / Runtime / Console assertions
        bad_static = [
            r
            for r in static_requests
            if int(r["status"]) >= 400 and r["path"] != "/favicon.ico"
        ]
        api_hits = [r for r in static_requests if "/api/" in str(r["path"])]
        self.assertEqual(bad_static, [], f"Subpath static server returned errors: {bad_static}")
        self.assertEqual(api_hits, [], f"Web Mode must never hit static /api/* paths: {api_hits}")
        self.assertEqual(cdp.runtime_exceptions, [], f"JS runtime exceptions: {cdp.runtime_exceptions}")
        self.assertEqual(cdp.console_errors, [], f"Console errors: {cdp.console_errors}")
        self.assertEqual(cdp.unexpected_api_errors, [], f"Unexpected HTTP errors: {cdp.unexpected_api_errors}")


if __name__ == "__main__":
    unittest.main()
