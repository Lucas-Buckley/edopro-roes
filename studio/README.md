# EDOPro Custom Studio

**EDOPro Custom Studio** turns this EDOPro fork into a complete, zero-CLI, zero-dependency platform for creating, translating, verifying, sharing, and playing custom Yu-Gi-Oh! cards and mechanics across **macOS**, **Windows**, and **Linux**—with `ROES` ([Rocks of the Eternal Shore](../roes/README.md)) included as the flagship first-party pack.

## Architecture Overview

1. **In-Game EDOPro Client Integrations (`gframe/`)**
   - **Main Menu → Custom Card Studio:** Opens the modern React/TypeScript Studio UI directly inside EDOPro's own window on **all three desktop OSes** (`WKWebView` on macOS, dynamic `WebView2` container on Windows, isolated `WebKitGTK` host on Linux).
   - **Startup Auto-Sync & Live Texture Reload:** Checks subscribed packs and followed creator catalogs asynchronously on game launch, verifies Ed25519 TOFU signatures, auto-remaps colliding custom race/`!system` IDs, incrementally downloads updated artwork PNGs, and invalidates in-memory textures live via `ImageManager::InvalidateCardTextures()` without restarting.
   - **Clickable Card Info Attribution & Rules/Mechanics Tab:** Every custom card displays its Creator/Pack row + clickable `Custom Mechanics` hint inside `Card Info` and populates an adjacent **`Mechanics`** tab inside `wInfos` showing **only the pack-scoped rules & custom vocabulary** (e.g., *Seal*, *Ascension*, *Undying*, *Transcendent*, *Mantle*) belonging to that card's pack—keeping identically named mechanics from different creators cleanly separated.
   - **Match-Scoped Opponent Card Cache, Vanilla Safeguards & Replay Snapshots:**
     - Clients exchange `[EDOPRO_STUDIO_CAP:v1]` alongside compact lobby pack metadata so decks containing custom cards are dynamically prevented from starting against vanilla/public-server players unless an advanced LAN override (`allow_vanilla_lan_override`) is explicitly enabled in Studio Settings.
     - Untrusted opponent custom cards trigger a plain-English trust modal (*Allow for this match only*, *Always trust*, *Decline*), isolate approved cards inside `cache/match_temp/`, archive `.custom_cards.tar.gz` alongside saved replays, and purge temporary cards at match end.

2. **3-Way Synchronized Studio: PSCT ↔ Visual Blocks/Nodes ↔ YGOPro Lua (`studio/compiler/`)**
   - **150+ Composable Preset Blocks & Blender-Style Filter Pipelines:** Covers standard Yu-Gi-Oh! PSCT mechanics (Ritual/Fusion/Synchro/Xyz/Pendulum/Link summons, trigger/quick/flip/continuous/counter frames, costs, PSCT conjunctions *and if you do / then / also / also, after that*, floodgates, and composable card filters), keeping `Custom Lua` reserved strictly for novel custom mechanics.
   - **Bidirectional PSCT ↔ Visual Blocks (`psct_translator.py`):** Generates properly punctuated PSCT from visual graphs AND deterministically parses PSCT into visual blocks—placing any unrecognized novel clause into an **in-place highlighted `PSCT Fallback` block** right at its exact structural lane/position with suggested replacements.
   - **Pinned Dependencies + Vendored Fallbacks (`pinned_dependencies`):** When using another creator's publishable custom block, your pack pins that version with a standalone vendored fallback (never breaking on upstream updates) and surfaces non-intrusive update notices when newer block versions ship.
   - **1-Click `ocgcore` Verifier:** Compiles and loads the card directly in headless `ygopro-core` to validate syntax and runtime initialization before publishing.

3. **Multi-Pack Publishing, Dual GitHub Auth, Art Vault & Zero-Upkeep Rooms (`studio/publish/`, `studio/net/`)**
   - **Multi-Pack Creator Catalogs (`creator-index.json`):** Creators split packs independently (`roes-mechanics`, `roes`, etc.), while players enter a handle to browse all packs, subscribe to one or all, or follow future releases.
   - **Dual GitHub Auth:** Supports **1-Click OAuth App Device Flow** (default) alongside **GitHub App (Per-Repo Fine-Grained Device Flow)**, plus PAT and `gh` CLI fallbacks.
   - **Hybrid Artwork Privacy Vault + Procedural Renderer:** Choose between public release artwork or the **Friends-Only Private GitHub Art Vault** (`EDOPRO-VAULT-...`), with pure-stdlib `421x614` copyright-safe procedural card frames rendered automatically whenever private art isn't accessible.
   - **Zero-Upkeep Room Host:** Discovers Tailscale, Cloudflare Quick Tunnels (`cloudflared`), UPnP/NAT-PMP, and LAN endpoints automatically and outputs copyable `EDOPRO-ROOM-...` invite codes.

4. **Self-Contained Bundles & Agent CLI (`studio/packaging/`, `studio/cli.py`)**
   - `bundle_macos.py`, `bundle_windows.py`, and `bundle_linux.py` assemble zero-dependency downloadable bundles bundling native libraries, embedded Python 3.12, `studio/`, built `studio/web/dist/`, and `ocg_bridge`.
   - Every capability is also exposed via `python3 -m studio.cli --json` for automated workflows and LLM agents. See [Agent CLI Reference](docs/agent-cli.md).

## Running Tests & Packaging Locally

```bash
# Build Studio web frontend
cd studio/web && npm install && npm run build

# Run full platform test suite (from repository root)
python3.12 -m unittest discover -s studio/tests -p "test_*.py" -v

# Package self-contained macOS .app bundle
python3.12 -m studio.packaging.bundle_macos --binary build-macos/gframe/ygopro --out-app build-macos/EDOProCustomStudio.app
```
