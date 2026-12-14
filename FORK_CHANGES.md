# Changes from Upstream `edo9300/edopro`

This fork extends upstream `edo9300/edopro` with **EDOPro Custom Studio** (`studio/` + `gframe/` client integrations) and keeps **Rocks of the Eternal Shore (`roes/`)** as the built-in flagship custom card pack.

## Summary of Differences from Upstream

1. **`studio/` — EDOPro Custom Studio Platform**
   - **`studio/core/`**: Pack Schema v2 & Mechanics/Block schemas (`schemas.py`), pure-Python RFC 8032 Ed25519 signing + Trust On First Use (TOFU) verification (`crypto_tofu.py`), deterministic creator namespace allocation (1,000-passcode blocks, setcode & counter blocks, `registry.py`), automatic custom race-bit/`!system`/Lua remapping with configurable conflict policy (`remapper.py`), unified pack + incremental artwork sync engine (`sync_engine.py`), match-scoped opponent pack sandbox (`match_cache.py`), and replay-local snapshot archiving (`replay_archive.py`).
   - **`studio/compiler/`**: Hybrid Scratch + Blender-Node bidirectional YGOPro Lua compiler (`graph_model.py`, `blocks_builtin.py`, `lua_codegen.py`, `lua_parser.py`) and 1-click headless `ygopro-core` verifier (`verifier.py`).
   - **`studio/publish/`**: Serverless GitHub OAuth Device Flow (`github_auth.py`), tag-less/release pack publishing (`github_release.py`), Friends-Only Private Art Vault (`art_vault.py`), and pure-stdlib `421x614` procedural card frame PNG renderer (`card_renderer.py`).
   - **`studio/net/`**: Zero-upkeep UPnP/NAT-PMP port forwarding (`upnp.py`) and layered Tailscale/Cloudflare Quick-Tunnel/LAN room discovery + `EDOPRO-ROOM-...` invite codes (`room_host.py`).
   - **`studio/cli.py` & `studio/server.py`**: Shared `StudioService`, loopback CSRF-guarded HTTP+JSON API, and comprehensive `--json`/human CLI.
   - **`studio/web/`**: React + TypeScript + Vite Studio frontend (Custom Packs, Friends & Trust, Host/Join Room, Hybrid Visual+Lua Effect Editor, Card/Pack Creator, Mechanics Workshop, and GitHub Publisher).
   - **`studio/tests/`**: End-to-end automated unit & integration tests covering namespaces, remapping, Ed25519 TOFU, visual<->Lua<->`ocgcore` verification, incremental artwork, match-temp/replays, server/CLI parity, and room codes.

2. **`gframe/` — Client Integrations**
   - `studio_bridge.h` / `studio_bridge.cpp`: Asynchronous startup auto-sync, pack/replay/match-temp helpers, and local Studio server process management.
   - `studio_webview.h` + `OSX/studio_webview_osx.mm` (`WKWebView`), `studio_webview_win.cpp`, `studio_webview_linux.cpp`: Native embedded Studio host opened via **Custom Card Studio** on the Main Menu.
   - `match_trust_ui.h` / `match_trust_ui.cpp`: In-lobby custom-pack handshake, plain-English opponent trust modal, match-temp DB/script/pic isolation & post-match purge, and replay-local `.custom_cards.tar.gz` card loading.
   - Minimal hooks in `game.{h,cpp}`, `menu_handler.{h,cpp}`, `event_handler.cpp`, `data_manager.{h,cpp}`, `image_manager.{h,cpp}`, `duelclient.cpp`, `replay_mode.cpp`, and `meson.build` adding live texture invalidation (`InvalidateCardTextures`), startup sync banners, and the clickable Card Info Creator/Subscribe row.

3. **`roes/` — Flagship Custom Expansion**
   - 9-card custom archetype (`ROES-EN001`–`ROES-EN009`) with deterministic CDB builder (`build_cdb.py`), Card Info creator attribution, Pack v2 publisher (`pack_publish.py`), declarative mechanics (`roes/mechanics.json`), 4 publishable custom effect blocks (`roes/blocks/`), private artwork HTTP helper (`serve_pack.py`), legacy compatibility tools, and 67 `ygopro-core` automated tests.

4. **CI & Release Workflows (`.github/workflows/`)**
   - `roes-ci.yml`: Linux verification & artifact build for the ROES expansion.
   - `studio-ci.yml`: Full Linux `roes/tests` + `studio/tests` + Vite frontend build + cross-platform C++ Meson build verification on both Ubuntu Linux and macOS.
   - `release-pack.yml`: Tag-triggered GitHub Release workflow publishing `pack.json`, tarballs, and SHA-256 checksums.
