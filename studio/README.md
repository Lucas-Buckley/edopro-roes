# EDOPro Custom Studio

**EDOPro Custom Studio** turns this EDOPro fork into a complete, zero-CLI platform for creating, sharing, verifying, and playing custom Yu-Gi-Oh! cards and mechanics with friends—while keeping `ROES` ([Rocks of the Eternal Shore](../roes/README.md)) as the built-in flagship pack.

## Architecture Overview

1. **In-Game EDOPro Client Hooks (`gframe/`)**
   - **Main Menu → Custom Card Studio:** Opens the modern React/TypeScript Studio UI directly inside EDOPro's own window (`WKWebView` on macOS, app window host on Windows/Linux).
   - **Startup Auto-Sync:** Checks subscribed packs asynchronously on game launch, verifies Ed25519 TOFU signatures, auto-remaps colliding custom race/system IDs, incrementally updates changed artwork PNGs, and invalidates in-memory card textures live without requiring a client restart.
   - **Clickable Card Info Attribution:** Every custom card displays its Creator/Pack row in Card Info. Clicking it copies the pack's source URL, jumps to the pack in Studio, or promotes a temporary match card to a permanent subscription in one click.
   - **Match-Scoped Opponent Card Cache & Trust Prompt:** When an opponent joins with custom cards you haven't subscribed to, EDOPro displays a plain-English trust prompt (*Allow for this match only*, *Always trust*, or *Decline*), caches approved opponent cards strictly in `cache/match_temp/` during the duel, archives a replay-local `.custom_cards.tar.gz` snapshot when saving replays, and cleans up after the match ends.

2. **Visual + Text Effect Studio (`studio/compiler/`)**
   - Combines Scratch-style linear PSCT block stacks (`Trigger → Conditions → Costs → Targets → Operations`) with Blender-style branching and data-value wire nodes (`If/Else`, `Player Choice`, `For Each`, `ATK` wires).
   - Supports bidirectional **Visual Graph ↔ YGOPro Lua** compilation and reverse-parsing, plus a `Custom Lua` escape hatch and **publishable custom mechanic blocks** (such as ROES's `Undying`, `Seal`, `Transcendent`, and `Mantle` blocks in `roes/blocks/`).
   - Includes a 1-click headless **`ocgcore` verifier** that compiles and loads the card in the real duel engine before publishing.

3. **Zero-Upkeep Sharing & Networking (`studio/publish/`, `studio/net/`)**
   - **GitHub OAuth Device Flow + Direct Releases:** Publish packs directly from the GUI to GitHub Releases (`/releases/latest/download/pack.json`) with silent Ed25519 TOFU signatures.
   - **Hybrid Artwork Privacy Vault + Procedural Card Renderer:** Keep copyrighted central art out of public Git releases by toggling the Friends-Only Private GitHub Art Vault (with shareable `EDOPRO-VAULT-...` invite codes). When private art isn't shared or a player is offline, EDOPro renders clean copyright-safe `421x614` procedural card frames automatically.
   - **Zero-Upkeep Room Host:** Discovers Tailscale, Cloudflare Quick Tunnels (`cloudflared`), UPnP/NAT-PMP, and LAN endpoints automatically and outputs a single shareable `EDOPRO-ROOM-...` invite code.

4. **Agent & Automation CLI (`studio/cli.py`)**
   - Every capability in the Studio UI is also exposed through `python3 -m studio.cli` with structured `--json` output for automated workflows and LLM agents. See [Agent CLI Reference](docs/agent-cli.md).

## Running Tests & Developing

```bash
# Build web frontend
cd studio/web && npm install && npm run build

# Run full platform test suite (from repository root)
python3.12 -m unittest discover -s studio/tests -p "test_*.py" -v

# Start Studio backend standalone
python3.12 -m studio.server --profile roes/local/edopro-dev --port 8770
```
