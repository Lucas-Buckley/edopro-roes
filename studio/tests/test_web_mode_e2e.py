"""Real headless-Chrome CDP E2E tests for Wave 4.1 Static Web Bundle, Deep Links, Profile Migration, Deck Builder, and Duel Arena."""

from __future__ import annotations

import functools
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

from studio.core.official_cards import find_official_cdb
from studio.core.paths import STUDIO_ROOT
from studio.net.room_host import encode_room_code
from studio.packaging.build_web_bundle import build_web_bundle
from studio.server import StudioHTTPServer, create_studio_server
from studio.tests.test_ui_e2e_browser import (
    _CDPClient,
    _HeadlessChromeSession,
    _find_button_by_text,
    _find_chrome_binary,
    _js_str,
)

_REQUIRED_DIST_WEB_FILES: tuple[str, ...] = (
    "index.html",
    "sw.js",
    "manifest.webmanifest",
    "runtime/studio_pkg.zip",
    "runtime/ocgcore.wasm",
    "runtime/ocgcore.mjs",
    "assets/official/cards-web.cdb.gz",
    "assets/official/lua-core.zip",
    "assets/official/web-assets-manifest.json",
)

_MOCK_PYODIDE_MJS = r"""
export async function loadPyodide({ indexURL }) {
  const dirs = new Set(["/", "/studio_pkg", "/studio_profile", "/studio_cache"]);
  const files = new Map();
  const globalsMap = new Map();

  const norm = (p) => {
    const s = String(p || "/").replace(/\\/g, "/").replace(/\/+/g, "/");
    return s.length > 1 && s.endsWith("/") ? s.slice(0, -1) : s;
  };
  const parentOf = (p) => {
    const n = norm(p);
    const idx = n.lastIndexOf("/");
    return idx <= 0 ? "/" : n.slice(0, idx);
  };
  const ensureDir = (p) => {
    const n = norm(p);
    if (!n || n === "/") {
      dirs.add("/");
      return;
    }
    const parts = n.split("/").filter(Boolean);
    let cur = "";
    for (const part of parts) {
      cur += "/" + part;
      dirs.add(cur);
    }
  };

  const FS = {
    mkdir(path) {
      ensureDir(path);
    },
    mkdirTree(path) {
      ensureDir(path);
    },
    isDir(mode) {
      return (mode & 0o170000) === 0o040000;
    },
    isFile(mode) {
      return (mode & 0o170000) === 0o100000;
    },
    stat(path) {
      const n = norm(path);
      if (dirs.has(n)) {
        return { mode: 0o040755, size: 0, mtime: new Date() };
      }
      if (files.has(n)) {
        return { mode: 0o100644, size: files.get(n).byteLength, mtime: new Date() };
      }
      const err = new Error("ENOENT: " + n);
      err.code = "ENOENT";
      throw err;
    },
    analyzePath(path) {
      const n = norm(path);
      return { exists: dirs.has(n) || files.has(n) };
    },
    readdir(path) {
      const base = norm(path);
      if (!dirs.has(base)) {
        throw new Error("ENOTDIR: " + base);
      }
      const prefix = base === "/" ? "/" : base + "/";
      const children = new Set([".", ".."]);
      for (const d of dirs) {
        if (d !== base && d.startsWith(prefix)) {
          const rest = d.slice(prefix.length);
          if (rest && !rest.includes("/")) children.add(rest);
        }
      }
      for (const f of files.keys()) {
        if (f.startsWith(prefix)) {
          const rest = f.slice(prefix.length);
          if (rest && !rest.includes("/")) children.add(rest);
        }
      }
      return Array.from(children);
    },
    writeFile(path, data) {
      const n = norm(path);
      ensureDir(parentOf(n));
      const bytes = data instanceof Uint8Array ? new Uint8Array(data) : new Uint8Array(data || []);
      files.set(n, bytes);
    },
    readFile(path) {
      const n = norm(path);
      if (!files.has(n)) {
        throw new Error("ENOENT: " + n);
      }
      return new Uint8Array(files.get(n));
    },
  };

  const mockSettings = {
    conflict_policy: "auto_remap",
    allow_vanilla_lan_override: false,
    debug_mode: false,
    auto_subscribe_followed_creators: [],
    github_oauth_client_id: "",
    github_app_client_id: "",
    p2p_tunnel_mode: "auto",
    p2p_relay_urls: [],
  };

  const mockDispatch = (method, path, query, body) => {
    let payload = { ok: true };
    if (path === "/api/bootstrap") {
      payload = {
        ok: true,
        version: "0.9.0-web-e2e",
        profile: "/studio_profile",
        runtime: "web",
      };
    } else if (path === "/api/status") {
      payload = {
        ok: true,
        profile: "/studio_profile",
        profile_compat_sha256: "0".repeat(64),
        subscription_count: 0,
        friend_count: 0,
        trusted_creator_count: 0,
        subscriptions: {},
        workspace_packs: [],
        followed_creators: {},
        settings: { ...mockSettings },
      };
    } else if (path === "/api/room/status") {
      payload = { ok: true, active: false };
    } else if (path === "/api/settings") {
      if (method === "POST" || method === "PATCH" || method === "PUT") {
        let parsed = {};
        try {
          parsed = typeof body === "string" ? JSON.parse(body) : (body || {});
        } catch {}
        const patch = parsed && typeof parsed.settings === "object" ? parsed.settings : parsed;
        if (patch && typeof patch === "object") {
          Object.assign(mockSettings, patch);
        }
      }
      payload = { ok: true, settings: { ...mockSettings }, followed_creators: {} };
    } else if (path === "/api/packs" || path === "/api/workspace" || path === "/api/decks") {
      payload = { ok: true, packs: [], decks: [] };
    } else if (path === "/api/friends") {
      payload = { ok: true, friends: [] };
    } else if (path === "/api/trust") {
      payload = { ok: true, creators: [] };
    } else if (path === "/api/companion/status") {
      payload = { ok: true, paired: false, pairing_active: false };
    }
    return JSON.stringify({
      status: 200,
      content_type: "application/json",
      is_binary: false,
      json: payload,
      body_b64: null,
    });
  };

  return {
    FS,
    globals: {
      get(name) {
        return globalsMap.get(name);
      },
      set(name, value) {
        globalsMap.set(name, value);
      },
    },
    async loadPackage(_pkgs) {
      return undefined;
    },
    runPython(code) {
      const src = String(code || "");
      if (src.includes("def _studio_worker_dispatch")) {
        globalsMap.set("_studio_worker_dispatch", mockDispatch);
      }
      return undefined;
    },
    indexURL,
  };
}
"""


def _ensure_dist_web(dist_web_dir: Path) -> None:
    """Verify `studio/web/dist-web/` exists with required assets, building cleanly if missing."""
    missing = [rel for rel in _REQUIRED_DIST_WEB_FILES if not (dist_web_dir / rel).is_file()]
    if not missing:
        return

    web_dir = STUDIO_ROOT / "web"
    if not (web_dir / "node_modules").is_dir():
        raise AssertionError(
            f"dist-web missing {missing} and node_modules unavailable at {web_dir / 'node_modules'}"
        )

    build_web_bundle(repo_root=STUDIO_ROOT.parent)
    subprocess.run(
        ["npm", "run", "build", "--", "--mode", "web"],
        cwd=str(web_dir),
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _pass_chain_prompts_until(
    cdp: _CDPClient,
    target_js: str,
    *,
    timeout: float = 12.0,
    desc: str = "target condition",
) -> None:
    """Pass any optional `MSG_SELECT_CHAIN` modals until `target_js` evaluates truthy."""
    pass_btn_js = _find_button_by_text(
        "Pass / Do Not Chain", root_js="document.querySelector('[role=\"dialog\"]')"
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cdp.eval_js(f"Boolean({target_js})"):
            return
        if cdp.eval_js(f"Boolean({pass_btn_js})"):
            cdp.click_element(pass_btn_js, desc=f"Pass / Do Not Chain before {desc}")
            time.sleep(0.15)
            continue
        time.sleep(0.1)
    cdp.wait_js(target_js, timeout=1.0, desc=desc)


class _TrackedStaticHTTPHandler(http.server.SimpleHTTPRequestHandler):
    """Static file handler with proper WASM/MJS/PWA MIME types and request recording."""

    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".wasm": "application/wasm",
        ".zip": "application/zip",
        ".gz": "application/gzip",
        ".svg": "image/svg+xml",
        ".png": "image/png",
    }

    def __init__(self, *args: Any, request_log: list[str], **kwargs: Any) -> None:
        self._request_log = request_log
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        self._request_log.append(urllib.parse.urlsplit(self.path).path)
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class _MockPyodideHandler(http.server.BaseHTTPRequestHandler):
    """CORS-enabled local HTTP server serving a stub `pyodide.mjs`."""

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if path.endswith("/pyodide.mjs") or path == "/pyodide.mjs":
            body = _MOCK_PYODIDE_MJS.encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self._send_cors_headers()
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class WebModeAndArenaBrowserE2ETests(unittest.TestCase):
    """Headless Chrome CDP E2E tests for static `dist-web/` PWA and new Wave 4/5 Studio features."""

    def _require_or_skip_chrome(self) -> str:
        chrome = _find_chrome_binary()
        if chrome:
            return chrome
        msg = "Chrome/Chromium binary not found for headless CDP E2E UI tests"
        if (
            os.environ.get("EDOPRO_REQUIRE_UI_E2E") == "1"
            or os.environ.get("CI") == "true"
        ):
            self.fail(msg)
        raise unittest.SkipTest(msg)

    def _start_studio_server(self, profile: Path) -> StudioHTTPServer:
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

    def _start_static_server(
        self, root_dir: Path
    ) -> tuple[http.server.ThreadingHTTPServer, int, list[str]]:
        request_log: list[str] = []
        handler = functools.partial(
            _TrackedStaticHTTPHandler,
            directory=str(root_dir),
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
        return httpd, int(httpd.server_address[1]), request_log

    def _start_mock_pyodide_server(self) -> int:
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockPyodideHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return int(httpd.server_address[1])

    def test_1_static_dist_web_artifact_and_pwa_boot_zero_backend(self) -> None:
        """Verify static `dist-web/` PWA completeness and Web Mode boot without `/api/` backend."""
        chrome_bin = self._require_or_skip_chrome()
        dist_web_dir = STUDIO_ROOT / "web" / "dist-web"
        _ensure_dist_web(dist_web_dir)

        for rel in _REQUIRED_DIST_WEB_FILES:
            fpath = dist_web_dir / rel
            self.assertTrue(fpath.is_file(), f"Missing required dist-web artifact: {fpath}")
            self.assertGreater(
                fpath.stat().st_size, 0, f"Required dist-web artifact is empty: {fpath}"
            )

        manifest = json.loads(
            (dist_web_dir / "manifest.webmanifest").read_text(encoding="utf-8")
        )
        self.assertIn("name", manifest)
        self.assertIn("start_url", manifest)
        sw_text = (dist_web_dir / "sw.js").read_text(encoding="utf-8")
        self.assertIn("PRECACHE_PATHS", sw_text)
        index_html = (dist_web_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn("manifest.webmanifest", index_html)

        _, static_port, request_log = self._start_static_server(dist_web_dir)
        pyodide_port = self._start_mock_pyodide_server()

        browser = _HeadlessChromeSession(chrome_bin)
        self.addCleanup(browser.close)
        cdp = browser.start()

        url = (
            f"http://127.0.0.1:{static_port}/"
            f"?pyodide=http://127.0.0.1:{pyodide_port}/"
        )
        cdp.navigate(url)

        # Wait for BrowserWorkerTransport + studioWorker + Web Mode boot readiness (clean UI hides .web-mode-bar until Debug Mode is ON)
        cdp.wait_js(
            "(() => {"
            " const main = document.querySelector('main.main-content');"
            " return Boolean(main && main.dataset.studioRuntime === 'web' && "
            "   main.dataset.studioBootReady === '1' && "
            "   main.dataset.studioOfficialDb === '1' && "
            "   main.dataset.studioOcgcoreWasm === '1');"
            "})()",
            timeout=20.0,
            desc="Web Mode boot ready with Official DB and ocgcore WASM",
        )
        self.assertIsNone(
            cdp.eval_js("document.querySelector('.web-mode-bar')"),
            "Normal Mode must hide the persistent Web Mode diagnostics bar after boot",
        )
        cdp.wait_js(
            "Boolean(document.querySelector('nav.nav-list button.nav-item')) && "
            "Boolean(document.querySelector('button[aria-label=\"Settings\"]')) && "
            "Boolean(document.querySelector('input[aria-label=\"Pack source\"]'))",
            timeout=15.0,
            desc="PacksPage and bottom Settings button mounted cleanly inside static Web Mode",
        )

        # Toggle Debug Mode ON in Settings -> verify .nav-debug-pill & .web-mode-bar appear -> toggle OFF
        cdp.click_element("document.querySelector('button[aria-label=\"Settings\"]')", desc="Sidebar Settings button")
        cdp.wait_js("Boolean(document.querySelector('#settings-debug-mode-toggle'))", desc="Debug Mode toggle")
        self.assertFalse(bool(cdp.eval_js("document.body.innerText.includes('Desktop Room Networking')")), "Web Mode Settings must omit Desktop Room Networking")
        cdp.click_element("document.querySelector('#settings-debug-mode-toggle')", desc="Enable Debug Mode")
        cdp.wait_js(
            "(() => {"
            " const bar = document.querySelector('.web-mode-bar');"
            " const txt = bar ? (bar.innerText || '') : '';"
            " return Boolean(document.querySelector('.nav-debug-pill')) && "
            "   txt.includes('Web Mode') && txt.includes('Official DB') && txt.includes('ocgcore WASM') && "
            "   Boolean(document.querySelector('#settings-edge-proxy-url'));"
            "})()",
            timeout=10.0,
            desc="Debug Mode shows WebBootBanner diagnostics, sidebar pill, and web developer overrides",
        )
        cdp.click_element("document.querySelector('#settings-debug-mode-toggle')", desc="Disable Debug Mode")
        cdp.wait_js(
            "!document.querySelector('.web-mode-bar') && !document.querySelector('.nav-debug-pill')",
            timeout=10.0,
            desc="Disabling Debug Mode hides WebBootBanner diagnostics and sidebar pill",
        )

        # Assert zero HTTP requests were ever made to /api/* (especially /api/bootstrap)
        api_requests = [p for p in request_log if p.startswith("/api/")]
        self.assertEqual(
            api_requests,
            [],
            f"Static dist-web Web Mode must never request HTTP /api/* endpoints; saw: {api_requests}",
        )
        self.assertEqual(
            cdp.api_history,
            [],
            f"Expected zero CDP HTTP /api/* calls in Web Mode; saw: {cdp.api_history}",
        )
        self.assertEqual(
            cdp.runtime_exceptions,
            [],
            f"Unexpected JS runtime exceptions in Web Mode: {cdp.runtime_exceptions}",
        )
        self.assertEqual(
            cdp.console_errors,
            [],
            f"Unexpected console errors in Web Mode: {cdp.console_errors}",
        )
        self.assertEqual(
            cdp.unexpected_api_errors,
            [],
            f"Unexpected HTTP errors in Web Mode: {cdp.unexpected_api_errors}",
        )

    def test_2_interactive_e2e_deep_links_migration_deck_builder_and_duel_arena(self) -> None:
        """Walk through deep links, Portable Profile Migration, Deck Builder, and Duel Arena playtest+replay."""
        chrome_bin = self._require_or_skip_chrome()
        dist_index = STUDIO_ROOT / "web" / "dist" / "index.html"
        self.assertTrue(dist_index.is_file(), f"Built frontend bundle required at {dist_index}")
        official_cdb = find_official_cdb()
        self.assertIsNotNone(
            official_cdb,
            "Official BabelCDB/cards.cdb required for Deck Builder official card search",
        )

        with tempfile.TemporaryDirectory(prefix="studio_web_e2e_") as tmp_dir:
            server = self._start_studio_server(Path(tmp_dir))

            # Seed workspace pack & saved custom Level 4 monster for Deck Builder + Duel Arena
            server.service.workspace_init(
                "e2e_creator",
                "e2e_pack",
                display_name="E2E Demo Pack",
            )
            server.service.create_card(
                "e2e_creator/e2e_pack",
                {
                    "name": "E2E Solar Knight",
                    "type": 0x11,  # Monster | Normal
                    "atk": 1800,
                    "def": 1200,
                    "level": 4,
                    "race": 1,  # Warrior
                    "attribute": 16,  # LIGHT
                    "effect_text": "A brave custom knight built for Duel Arena E2E verification.",
                },
            )

            browser = _HeadlessChromeSession(chrome_bin)
            self.addCleanup(browser.close)
            cdp = browser.start()

            # 2a. Deep links: ?subscribe=... and ?room=...
            cdp.navigate(f"{server.url}/?subscribe=test-creator/demo-pack")
            cdp.wait_js(
                "document.querySelector('input[aria-label=\"Pack source\"]')?.value === 'test-creator/demo-pack'",
                timeout=15.0,
                desc="PacksPage source input prefilled from ?subscribe= deep link",
            )

            demo_room_code = encode_room_code(
                {
                    "host": "127.0.0.1",
                    "port": 7911,
                    "room_name": "E2E Demo Room",
                    "required_packs": [],
                }
            )
            cdp.navigate(
                f"{server.url}/?room={urllib.parse.quote(demo_room_code, safe='')}"
            )
            cdp.wait_js(
                "document.body.innerText.includes('Play & Host Room') && "
                f"(document.querySelector('#join-room-code-input')?.value || '') === {_js_str(demo_room_code)} && "
                "document.body.innerText.includes('E2E Demo Room')",
                timeout=15.0,
                desc="Play & Host Room opened and decoded ?room= deep link cleanly",
            )

            # 2b. Portable Profile Migration UI in Custom Packs
            cdp.click_element(
                _find_button_by_text("Custom Packs", root_js="document.querySelector('nav.nav-list')"),
                desc="Custom Packs nav tab",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Portable Profile Migration')",
                desc="Portable Profile Migration section visible",
            )
            cdp.click_element(
                _find_button_by_text("Open Migration"),
                desc="Expand Portable Profile Migration card",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('#migration-export-passphrase')) && "
                "Boolean(" + _find_button_by_text("Export .edopro-profile.zip") + ")",
                desc="Portable Profile Migration expanded",
            )

            swept_migration = cdp.assert_all_visible_inputs_editable(
                "Custom Packs with Portable Profile Migration"
            )
            self.assertGreaterEqual(swept_migration, 2)

            prev_exports = sum(
                1
                for x in cdp.api_history
                if x.get("phase") == "resp" and x.get("path") == "/api/profile/export"
            )
            cdp.click_element(
                _find_button_by_text("Export .edopro-profile.zip"),
                desc="Export Profile Bundle button",
            )
            cdp.wait_until(
                lambda: sum(
                    1
                    for x in cdp.api_history
                    if x.get("phase") == "resp"
                    and x.get("path") == "/api/profile/export"
                    and x.get("status") == 200
                )
                > prev_exports,
                timeout=15.0,
                desc="POST /api/profile/export 200 response",
            )
            cdp.wait_js(
                "!document.body.innerText.includes('Exporting...')",
                desc="Profile bundle export finished cleanly",
            )

            # 2c. Deck Builder tab: create Smoke Deck (auto-derived smoke-deck ID in Normal Mode), add custom + official cards, save, Playtest Deck
            cdp.click_element(
                _find_button_by_text("Deck Builder", root_js="document.querySelector('nav.nav-list')"),
                desc="Deck Builder nav tab",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('input[aria-label=\"Search official and custom cards\"]')) && "
                "document.body.innerText.includes('Deck Builder') && "
                "!document.body.innerText.includes('Deck Builder & .ydk Editor') && "
                "Boolean(" + _find_button_by_text("+ New Deck") + ")",
                desc="Deck Builder page loaded without .ydk Editor suffix",
            )

            cdp.click_element(
                _find_button_by_text("+ New Deck"),
                desc="+ New Deck button",
            )
            modal_js = "document.querySelector('[aria-labelledby=\"new-deck-modal-title\"]')"
            cdp.wait_js(f"Boolean({modal_js})", desc="Create New Deck modal open")
            self.assertIsNone(
                cdp.eval_js(f"{modal_js}.querySelector('#new-deck-id-input')"),
                "Normal Mode Create New Deck modal should auto-derive Deck ID without exposing Safe Deck ID input",
            )
            cdp.type_into(
                f"{modal_js}.querySelector('#new-deck-name-input')",
                "Smoke Deck",
                desc="New deck display name",
            )
            cdp.assert_all_visible_inputs_editable("Create New Deck modal")
            cdp.click_element(
                _find_button_by_text("Create Deck", root_js=modal_js),
                desc="Create Deck submit button",
            )
            cdp.wait_js(
                f"!{modal_js} && document.body.innerText.includes('Smoke Deck')",
                desc="Smoke Deck created and active",
            )

            # Add 3x custom workspace card (E2E Solar Knight)
            search_input_js = "document.querySelector('input[aria-label=\"Search official and custom cards\"]')"
            cdp.type_into(search_input_js, "E2E Solar Knight", desc="Search custom card")
            add_custom_btn_js = "document.querySelector('button[aria-label=\"Add E2E Solar Knight to Main Deck\"]')"
            cdp.wait_js(f"Boolean({add_custom_btn_js}) && !document.body.innerText.includes('Searching...')", desc="E2E Solar Knight search result settled")
            time.sleep(0.35)
            for expected_count in (1, 2, 3):
                cdp.click_element(add_custom_btn_js, desc=f"Add E2E Solar Knight to Main Deck (#{expected_count})")
                cdp.wait_js(
                    f"document.body.innerText.includes('{expected_count} / 60')",
                    timeout=10.0,
                    desc=f"Main Deck count updated to {expected_count} / 60",
                )

            # Add 3x official Level 4 card (Alexandrite Dragon)
            cdp.type_into(search_input_js, "Alexandrite Dragon", desc="Search official card")
            add_official_btn_js = "document.querySelector('button[aria-label=\"Add Alexandrite Dragon to Main Deck\"]')"
            cdp.wait_js(f"Boolean({add_official_btn_js}) && !document.body.innerText.includes('Searching...')", desc="Alexandrite Dragon search result settled")
            time.sleep(0.35)
            for expected_count in (4, 5, 6):
                cdp.click_element(add_official_btn_js, desc=f"Add Alexandrite Dragon to Main Deck (#{expected_count})")
                cdp.wait_js(
                    f"document.body.innerText.includes('{expected_count} / 60')",
                    timeout=10.0,
                    desc=f"Main Deck count updated to {expected_count} / 60",
                )

            prev_save_decks = sum(
                1
                for x in cdp.api_history
                if x.get("phase") == "resp" and x.get("path") == "/api/decks"
            )
            cdp.click_element(
                _find_button_by_text("Save Deck"),
                desc="Save Deck button",
            )
            cdp.wait_until(
                lambda: sum(
                    1
                    for x in cdp.api_history
                    if x.get("phase") == "resp"
                    and x.get("path") == "/api/decks"
                    and x.get("status") == 200
                )
                > prev_save_decks,
                timeout=15.0,
                desc="POST /api/decks 200 response",
            )

            cdp.click_element(
                _find_button_by_text("Playtest Deck"),
                desc="Playtest Deck button",
            )
            cdp.wait_js(
                "document.body.innerText.includes('Interactive Duel Arena') && "
                "Boolean(document.querySelector('select[aria-label=\"Select Player 1 deck\"]'))",
                timeout=15.0,
                desc="Transitioned straight into Duel Arena",
            )

            # Ensure smoke-deck is selected in Player 1 and Player 2 deck dropdowns (pure Normal Monsters, zero hand-trap prompts)
            cdp.wait_js(
                "Array.from(document.querySelector('select[aria-label=\"Select Player 1 deck\"]')?.options || []).some(o => o.value === 'deck:smoke-deck')",
                desc="smoke-deck option loaded in Duel Arena deck selector",
            )
            cdp.eval_js(
                "(() => {"
                " for (const sel of [document.querySelector('select[aria-label=\"Select Player 1 deck\"]'), document.querySelector('select[aria-label=\"Select Player 2 deck\"]')]) {"
                "   if (sel && sel.value !== 'deck:smoke-deck') {"
                "     const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;"
                "     setter.call(sel, 'deck:smoke-deck');"
                "     sel.dispatchEvent(new Event('change', { bubbles: true }));"
                "   }"
                " }"
                "})()"
            )
            cdp.wait_js(
                "document.querySelector('select[aria-label=\"Select Player 1 deck\"]')?.value === 'deck:smoke-deck' && "
                "document.querySelector('select[aria-label=\"Select Player 2 deck\"]')?.value === 'deck:smoke-deck'",
                desc="Player 1 and Player 2 decks set to deck:smoke-deck",
            )

            # 2d. Start Dual-Seat Playtest (real ocgcore.wasm + lua-core.zip in Chrome)
            cdp.click_element(
                _find_button_by_text("Start Dual-Seat Playtest"),
                desc="Start Dual-Seat Playtest button",
            )
            cdp.wait_js(
                "(() => {"
                " const lps = Array.from(document.querySelectorAll('.duel-lp-readout')).map(e => (e.textContent || '').trim());"
                " const turn = (document.querySelector('.duel-turn-pill')?.textContent || '').trim();"
                " const activePhase = (document.querySelector('.duel-phase-chip.active')?.textContent || '').trim();"
                " const handCards = document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card.is-actionable').length;"
                " return lps.length === 2 && lps.every(t => t === '8000 LP') && "
                "   /Turn\\s*1/i.test(turn) && (activePhase === 'M1' || activePhase === 'DP') && handCards >= 1;"
                "})()",
                timeout=25.0,
                desc="DuelField rendered 8000 LP, Turn 1, active Phase, and actionable opening Hand cards",
            )

            # Perform Normal Summon on first actionable monster in Hand
            cdp.click_element(
                "document.querySelector('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card.is-actionable')",
                desc="First actionable monster in opening Hand",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.duel-action-menu')) && "
                "Boolean(" + _find_button_by_text("Normal Summon", root_js="document.querySelector('.duel-action-menu')") + ")",
                desc="Normal Summon action menu opened",
            )
            cdp.click_element(
                _find_button_by_text("Normal Summon", root_js="document.querySelector('.duel-action-menu')"),
                desc="Normal Summon action pill",
            )

            # Handle optional zone selection (MSG_SELECT_PLACE) or battle position modal if prompted
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                placed = cdp.eval_js(
                    "document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card').length === 4"
                )
                if placed:
                    break
                if cdp.eval_js("Boolean(document.querySelector('.duel-zone-slot.is-place-target'))"):
                    cdp.click_element(
                        "document.querySelector('.duel-zone-slot.is-place-target')",
                        desc="Monster Zone placement slot",
                    )
                    time.sleep(0.15)
                    continue
                if cdp.eval_js("Boolean(document.querySelector('[role=\"dialog\"]'))"):
                    btn_exists = cdp.eval_js(
                        "Boolean(" + _find_button_by_text("Attack", root_js="document.querySelector('[role=\"dialog\"]')") + ")"
                    )
                    if btn_exists:
                        cdp.click_element(
                            _find_button_by_text("Attack", root_js="document.querySelector('[role=\"dialog\"]')"),
                            desc="Confirm Attack position",
                        )
                        time.sleep(0.15)
                        continue
                time.sleep(0.1)

            cdp.wait_js(
                "document.querySelectorAll('.duel-hand-strip[aria-label=\"Your Hand\"] .duel-hand-card').length === 4",
                timeout=10.0,
                desc="Monster Normal Summoned onto field (4 cards left in hand)",
            )

            # Pass any optional summon-response chain window(s) (MSG_SELECT_CHAIN) so IdleCmd returns
            _pass_chain_prompts_until(
                cdp,
                _find_button_by_text("End Turn", root_js="document.querySelector('.duel-phase-actions')"),
                timeout=12.0,
                desc="End Turn button available",
            )

            # Advance Phase / End Turn -> Turn 2 (passing any End Phase chain prompts)
            cdp.click_element(
                _find_button_by_text("End Turn", root_js="document.querySelector('.duel-phase-actions')"),
                desc="End Turn button",
            )
            _pass_chain_prompts_until(
                cdp,
                "/Turn\\s*2/i.test(document.querySelector('.duel-turn-pill')?.textContent || '')",
                timeout=15.0,
                desc="Turn advanced to Turn 2",
            )

            # Clear any Turn 2 phase-start chain window modal before clicking Surrender
            _pass_chain_prompts_until(
                cdp,
                "!document.querySelector('[role=\"dialog\"]')",
                timeout=12.0,
                desc="Turn 2 chain modal cleared",
            )

            # Surrender -> Winner banner + Export Replay + Watch Replay
            cdp.click_element(
                _find_button_by_text("Surrender", root_js="document.querySelector('.duel-phase-actions')"),
                desc="Surrender button",
            )
            cdp.wait_js(
                "Boolean(document.querySelector('.duel-winner-banner')) && "
                "Boolean(" + _find_button_by_text("Export Replay") + ") && "
                "Boolean(" + _find_button_by_text("Watch Replay") + ")",
                timeout=15.0,
                desc="Duel ended via Surrender with Export Replay and Watch Replay actions",
            )

            cdp.click_element(
                _find_button_by_text("Export Replay"),
                desc="Export Replay button",
            )
            cdp.click_element(
                _find_button_by_text("Watch Replay"),
                desc="Watch Replay button",
            )
            cdp.wait_js(
                "document.querySelector('button[role=\"tab\"][aria-selected=\"true\"]')?.innerText.includes('Replay Playback') && "
                "Boolean(document.querySelector('.duel-replay-controls button[title=\"Step Forward\"]'))",
                timeout=20.0,
                desc="Replay Playback mode loaded recorded duel",
            )
            cdp.click_element(
                "document.querySelector('.duel-replay-controls button[title=\"Step Forward\"]')",
                desc="Replay Step Forward button",
            )
            cdp.wait_js(
                "(() => {"
                " const badge = Array.from(document.querySelectorAll('.duel-replay-controls .badge')).find(b => (b.innerText || '').includes('Step '));"
                " if (!badge) return false;"
                " const m = (badge.innerText || '').match(/Step\\s+(\\d+)\\s+\\/\\s+(\\d+)/);"
                " return Boolean(m && Number(m[1]) >= 1 && Number(m[2]) >= 1);"
                "})()",
                timeout=10.0,
                desc="Replay stepped forward cleanly",
            )

            # Zero errors across entire interactive walkthrough
            self.assertEqual(
                cdp.runtime_exceptions,
                [],
                f"Unexpected JS runtime exceptions: {cdp.runtime_exceptions}",
            )
            self.assertEqual(
                cdp.console_errors,
                [],
                f"Unexpected browser console/log errors: {cdp.console_errors}",
            )
            self.assertEqual(
                cdp.unexpected_api_errors,
                [],
                f"Unexpected /api/* >= 400 responses: {cdp.unexpected_api_errors}",
            )


if __name__ == "__main__":
    unittest.main()
