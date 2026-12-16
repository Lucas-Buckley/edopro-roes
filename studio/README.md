# EDOPro Custom Studio

**EDOPro Custom Studio** turns this EDOPro fork into a complete, zero-CLI, zero-dependency platform for creating, translating, verifying, sharing, and playing custom Yu-Gi-Oh! cards and mechanics across **macOS**, **Windows**, and **Linux**—with `ROES` ([Rocks of the Eternal Shore](../roes/README.md)) included as the flagship first-party pack.

## Architecture Overview

1. **In-Game EDOPro Client Integrations (`gframe/`)**
   - **Main Menu → Custom Card Studio:** Opens the modern React/TypeScript Studio UI directly inside EDOPro's own window on **all three desktop OSes** (`WKWebView` on macOS, dynamic `WebView2` container on Windows, isolated `WebKitGTK` host on Linux).
   - **Startup Auto-Sync & Live Texture Reload:** Checks subscribed packs and followed creator catalogs asynchronously on game launch, verifies Ed25519 TOFU signatures, auto-remaps colliding custom race/`!system` IDs, incrementally downloads updated artwork PNGs, and invalidates in-memory textures live via `ImageManager::InvalidateCardTextures()` without restarting.
   - **Clickable Card Info Attribution & Rules/Mechanics Tab:** Every custom card displays its Creator/Pack row + clickable `Custom Mechanics` hint inside `Card Info` and populates an adjacent **`Mechanics`** tab inside `wInfos` showing **only the pack-scoped rules & off-card custom mechanics** (e.g., *Seal*, *Undying*, *Transcendent*, *Mantle*) belonging to that card's pack—keeping identically named mechanics from different creators cleanly separated.
   - **Match-Scoped Opponent Card Cache, Vanilla Safeguards & Replay Snapshots:**
     - Clients exchange `[EDOPRO_STUDIO_CAP:v1]` alongside compact lobby pack metadata so decks containing custom cards are dynamically prevented from starting against vanilla/public-server players unless an advanced LAN override (`allow_vanilla_lan_override`) is explicitly enabled in Studio Settings.
     - Untrusted opponent custom cards trigger a plain-English trust modal (*Allow for this match only*, *Always trust*, *Decline*), isolate approved cards inside `cache/match_temp/`, archive `.custom_cards.tar.gz` alongside saved replays, and purge temporary cards at match end.

2. **3-Way Synchronized Studio: PSCT ↔ Visual Blocks/Nodes ↔ YGOPro Lua (`studio/compiler/`, `studio/core/official_cards.py`)**
   - **216 Built-In Preset Blocks (`220` Total in `BlockRegistry(include_defaults=True)`) & Blender-Style Filter Pipelines:** Covers standard Yu-Gi-Oh! PSCT mechanics, universal sub-effect builders (`act_apply_card_modifier`, `act_apply_field_modifier`, `act_clone_effect_modifier`), structured visual loops (`loop_for_each_card`, `loop_numeric` rendered as nested loop containers on the visual canvas), universal `Duel.*` / `Card:*` / `Group:*` actions, generalized target and cost blocks (`target_select_cards`, `target_check_requirement`, `target_operation_info`, `cost_check_and_pay`, `cost_activity_lock`), card setup procedures (`c:EnableReviveLimit` via `proc_revive_limit`, `proc_card_property`, `proc_helper_call`), official `CardScripts` procedure blocks (`Fusion.*`, `Ritual.*`, `Synchro.*`, `Xyz.*`, `Link.*`, `Pendulum.*`, `aux.AddEquipProcedure`, persistent tethers via `aux.AddPersistentProcedure` / `SetCardTarget`), `Cost.*` combinators, hand-trap/negation chains, trigger/quick/flip/continuous/counter frames, PSCT conjunctions (*and if you do / then / also / also, after that*), floodgates, and composable card filters—achieving near-complete visual lifting across the **13,575-card official `CardScripts` corpus** (`99.23%` zero-raw-Lua scripts, `99.92%` non-raw steps) while keeping `Custom Lua` reserved for novel custom mechanics.
   - **Official Card Explorer ("Learn by Example"):** Search official Yu-Gi-Oh! cards from `cards.cdb` + `CardScripts`, inspect any official card's 3-way **PSCT ↔ Visual Blocks ↔ Lua** representation with live visual block coverage badges (`100% Visual Blocks` / `%`), and 1-click **"Clone into My Pack"** directly into any custom workspace pack.
   - **Bidirectional PSCT ↔ Visual Blocks (`psct_translator.py`):** Generates properly punctuated PSCT from visual graphs AND deterministically parses PSCT into visual blocks—placing any unrecognized novel clause into an **in-place highlighted `PSCT Fallback` block** right at its exact structural lane/position with suggested replacements.
   - **Pinned Dependencies + Vendored Fallbacks (`pinned_dependencies`):** When using another creator's publishable custom block, your pack pins that version with a standalone vendored fallback (never breaking on upstream updates) and surfaces non-intrusive update notices when newer block versions ship.
   - **1-Click `ocgcore` Verifier & Corpus Benchmark (`verifier.py`, `corpus_benchmark.py`):** Compiles and loads cards directly in headless `ygopro-core` to validate syntax and runtime initialization, and benchmarks visual lifting coverage across the full 13,575-card official `CardScripts` corpus (`python3 -m studio.compiler.corpus_benchmark --verify-ocgcore --verify-sample 100`).

3. **Multi-Pack Publishing, Dual GitHub Auth, Art Vault & Zero-Upkeep Rooms (`studio/publish/`, `studio/net/`)**
   - **Multi-Pack Creator Catalogs (`creator-index.json`):** Creators split packs independently (`roes-mechanics`, `roes`, etc.), while players enter a handle to browse all packs, subscribe to one or all, or follow future releases.
   - **Dual GitHub Auth:** Supports **1-Click OAuth App Device Flow** (default) alongside **GitHub App (Per-Repo Fine-Grained Device Flow)**, plus PAT and `gh` CLI fallbacks.
   - **Hybrid Artwork Privacy Vault + Procedural Renderer:** Choose between public release artwork or the **Friends-Only Private GitHub Art Vault** (`EDOPRO-VAULT-...`), with pure-stdlib `421x614` copyright-safe procedural card frames rendered automatically whenever private art isn't accessible.
   - **Zero-Upkeep Room Host:** Discovers Tailscale, Cloudflare Quick Tunnels (`cloudflared`), UPnP/NAT-PMP, and LAN endpoints automatically and outputs copyable `EDOPRO-ROOM-...` invite codes.

4. **Self-Contained Bundles, HTTP API & Agent CLI (`studio/packaging/`, `studio/server.py`, `studio/cli.py`)**
   - `bundle_macos.py`, `bundle_windows.py`, and `bundle_linux.py` assemble zero-dependency downloadable bundles bundling native libraries, embedded Python 3.12, `studio/`, built `studio/web/dist/`, and `ocg_bridge`.
   - Every capability is exposed over the local HTTP+JSON API (`studio/server.py`, including `GET /api/official/{search,card/<passcode>,benchmark}` and `POST /api/official/clone`) and `python3 -m studio.cli --json` (`official {search,inspect,clone,benchmark}`) for automated workflows and LLM agents. See [Agent CLI Reference](docs/agent-cli.md).

## Running Tests, Web Builds & Packaging Locally

```bash
# 1. Build WebAssembly ocgcore, official web assets, and self-contained Pyodide runtime zip
bash studio/wasm_ocgcore/build_ocgcore_wasm.sh
python3 studio/packaging/build_official_web_assets.py
python3 studio/packaging/build_web_bundle.py

# 2. Build Desktop UI (dist/) and Static Website PWA (dist-web/)
cd studio/web && npm install && npm run build && VITE_STUDIO_MODE=web npm run build -- --outDir dist-web && cd ../..

# 3. Run full platform, Edge Worker, WASM Duel, and headless UI/Cross-Play suites
PATH="$HOME/.cargo/bin:$PATH" cargo test --manifest-path studio/tunnel/Cargo.toml
node --test studio/web_edge/test/worker.test.mjs
node studio/wasm_ocgcore/test_ocgcore_wasm.mjs
node --test studio/web/src/runtime/__tests__/*.test.mjs studio/web/src/duel/__tests__/*.test.mjs
EDOPRO_REQUIRE_UI_E2E=1 python3 -m unittest discover -s studio/tests -p "test_*.py" -v
```

## Website Deployment (Zero-Upkeep GitHub Pages + Cloudflare Edge Worker)

1. In GitHub repository **Settings → Pages**, set **Source** to **GitHub Actions** (`.github/workflows/deploy-web.yml` builds and publishes `studio/web/dist-web/` automatically on `master`).
2. Deploy `studio/web_edge/` once on Cloudflare Workers free tier (`npx wrangler deploy`) and optionally store `CLOUDFLARE_API_TOKEN` in repository secrets for automatic deploys.
3. Configure your GitHub OAuth App Client ID in **Studio Settings** (required for Device Flow publishing). No central database or persistent game server is needed.
