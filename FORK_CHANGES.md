# Changes from Upstream `edo9300/edopro`

This fork extends upstream `edo9300/edopro` with **EDOPro Custom Studio** (`studio/` + `gframe/` client integrations) and keeps **Rocks of the Eternal Shore (`roes/`)** as the built-in flagship custom card pack.

## Summary of Differences from Upstream

1. **`studio/` — EDOPro Custom Studio Platform**
   - **`studio/core/`**: Pack Schema v2 & Mechanics/Block schemas (`schemas.py`), pure-Python RFC 8032 Ed25519 signing + Trust On First Use (TOFU) verification (`crypto_tofu.py`), deterministic creator namespace allocation (1,000-passcode blocks, setcode & counter blocks, `registry.py`), automatic custom race-bit/`!system`/Lua remapping with configurable conflict policy (`remapper.py`), unified pack + incremental artwork sync engine (`sync_engine.py`), match-scoped opponent pack sandbox (`match_cache.py`), and replay-local snapshot archiving (`replay_archive.py`).
   - **`studio/compiler/`**: Hybrid Scratch + Blender-Node bidirectional YGOPro Lua compiler with 150 preset vanilla Yu-Gi-Oh! blocks & composable filter pipelines (`graph_model.py`, `blocks_builtin.py`, `lua_codegen.py`, `lua_parser.py`), 3-way bidirectional **PSCT ↔ Visual Blocks ↔ Lua** translator with in-place highlighted fallback placement (`psct_translator.py`), and 1-click headless `ygopro-core` verifier (`verifier.py`).
   - **`studio/publish/`**: Dual GitHub authentication (OAuth App Device Flow default + GitHub App fine-grained Device Flow + PAT/gh fallbacks, `github_auth.py`), multi-pack catalog & pinned dependency GitHub Release publishing (`github_release.py`), Friends-Only Private Art Vault (`art_vault.py`), and pure-stdlib `421x614` procedural card frame PNG renderer (`card_renderer.py`).
   - **`studio/packaging/`**: Zero-dependency cross-platform bundlers (`bundle_macos.py`, `bundle_windows.py`, `bundle_linux.py`) producing self-contained `.app`/`.zip`/`.tar.gz` archives bundling native libraries, embedded Python 3.12, `studio/`, built `studio/web/dist/`, and `ocg_bridge`.
   - **`studio/net/`**: Zero-upkeep UPnP/NAT-PMP port forwarding (`upnp.py`) and layered Tailscale/Cloudflare Quick-Tunnel/LAN room discovery + `EDOPRO-ROOM-...` invite codes (`room_host.py`).
   - **`studio/cli.py` & `studio/server.py`**: Shared `StudioService`, loopback CSRF-guarded HTTP+JSON API, and comprehensive `--json`/human CLI.
   - **`studio/web/`**: React + TypeScript + Vite Studio frontend (Multi-Pack Catalog Drawer, Settings, Friends & Trust, Host/Join Room, 3-Way PSCT↔Visual↔Lua Effect Editor, Card/Pack Creator, Mechanics Workshop, and Dual-Auth Pinned Dependency Publisher).
   - **`studio/tests/`**: End-to-end automated unit & integration tests covering namespaces, remapping, Ed25519 TOFU, official `CardScripts` & PSCT round-trip verification, multi-pack catalogs, pinned dependency update notices, Option 5A safeguards, incremental artwork, match-temp/replays, server/CLI parity, and room codes.

2. **`gframe/` — Client Integrations**
   - `studio_bridge.h` / `studio_bridge.cpp`: Asynchronous startup auto-sync, bundled zero-dependency runtime discovery, pack/replay/match-temp helpers, LAN override settings lookup, and local Studio server process management.
   - `studio_webview.h` + `OSX/studio_webview_osx.mm` (`WKWebView`), `studio_webview_win.cpp` (dynamic `WebView2` container), `studio_webview_linux.cpp` (isolated `WebKitGTK` `dlopen` child host): Cross-platform embedded Studio host opened via **Custom Card Studio** on the Main Menu.
   - `match_trust_ui.h` / `match_trust_ui.cpp`: In-lobby `[EDOPRO_STUDIO_CAP:v1]` & custom-pack handshake, Option 5A vanilla-player deck/server safeguards, plain-English opponent trust modal, match-temp DB/script/pic isolation & post-match purge, and replay-local `.custom_cards.tar.gz` card loading.
   - Minimal hooks in `game.{h,cpp}`, `menu_handler.{h,cpp}`, `event_handler.cpp`, `deck_con.cpp`, `data_manager.{h,cpp}`, `image_manager.{h,cpp}`, `duelclient.cpp`, `replay_mode.cpp`, and `meson.build` adding live texture invalidation (`InvalidateCardTextures`), startup sync banners, clickable Card Info Creator/Mechanics hints, Deck Editor custom-pack badges, and the pack-scoped **`Mechanics`** tab (`wInfos` tab index `5`).

3. **`roes/` — Flagship Custom Expansion**
   - 9-card custom archetype (`ROES-EN001`–`ROES-EN009`) with deterministic CDB builder (`build_cdb.py`), Card Info creator attribution, Pack v2 publisher (`pack_publish.py`), declarative mechanics (`roes/mechanics.json`), 4 publishable custom effect blocks (`roes/blocks/`), private artwork HTTP helper (`serve_pack.py`), legacy compatibility tools, and 67 `ygopro-core` automated tests.

4. **CI & Release Workflows (`.github/workflows/`)**
   - `roes-ci.yml`: Linux verification & artifact build for the ROES expansion.
   - `studio-ci.yml`: Full Linux `roes/tests` + `studio/tests` + Vite frontend build + cross-platform C++ Meson build verification on both Ubuntu Linux and macOS.
   - `release-pack.yml`: Tag-triggered GitHub Release workflow publishing `pack.json`, tarballs, and SHA-256 checksums.
