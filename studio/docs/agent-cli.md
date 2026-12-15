# EDOPro Custom Studio — Agent & CLI Reference

Human users do not need to touch the CLI; every feature below runs inside **Custom Card Studio** in EDOPro. The CLI is maintained alongside the HTTP API (`studio/server.py`) so LLM agents and scripts can automate every player, creator, compiler, and networking workflow reliably.

Invoke from the repository root:

```bash
python3.12 -m studio.cli [--profile <edopro_dir>] [--vendor-dir <vendor_dir>] [--json | --human] <command>
```

Flags (`--profile`, `--vendor-dir`, `--json`, `--human`) are accepted either before or after subcommands.

## Subscriptions, Sync, Catalogs & Conflicts

```bash
studio.cli status --json
studio.cli sync --json
studio.cli packs list --json
studio.cli packs subscribe <handle_or_url_or_path> [--pic-url <template>] --json
studio.cli packs unsubscribe <creator_id>/<pack_id> --json
studio.cli packs info <creator_id>/<pack_id> --json
studio.cli packs conflicts --json
studio.cli packs policy <auto_remap|prefer_existing|prefer_incoming|prompt> --json
studio.cli packs settings [--allow-vanilla-lan-override true|false] [--policy ...] [--oauth-client-id ...] [--github-app-client-id ...] --json
studio.cli catalog fetch <handle_or_url> --json
studio.cli catalog subscribe <handle_or_url> [--packs a,b | --all] [--follow-new] --json
studio.cli rollback --json
```

## Friends, Trusted Opponents, Match-Temp & Replays

```bash
studio.cli friends list --json
studio.cli friends add <alias> <source> [--pic-url <url>] [--note <text>] --json
studio.cli friends import <file_or_url> --json
studio.cli friends import-vault <EDOPRO-VAULT-...> <creator_id>/<pack_id> --json

studio.cli trust list --json
studio.cli trust add <creator_id> [--note <text>] --json
studio.cli trust remove <creator_id> --json

studio.cli match-temp stage <source> --match-id <id> [--allow-untrusted] --json
studio.cli match-temp promote <match_id> <creator_id>/<pack_id> --json
studio.cli match-temp purge [--match-id <id>] --json

studio.cli replay list --json
studio.cli replay archive <match_id> <replay_path> --json
studio.cli replay extract <replay_path> --json
studio.cli replay cleanup [--replay-path <path>] --json
```

## Workspaces, Cards, Visual Compiler & Engine Verification

```bash
studio.cli workspace init --creator-id <id> --pack-id <pack> [--set-code <code>] [--set-title <title>] --json
studio.cli workspace list --json
studio.cli workspace build <creator_id>/<pack_id> --json
studio.cli workspace refresh <creator_id>/<pack_id> --json
studio.cli workspace dep-updates <creator_id>/<pack_id> --json
studio.cli workspace upgrade-dep <creator_id>/<pack_id> <dep_pack_key> <block_id> --json

studio.cli cards list <creator_id>/<pack_id> --json
studio.cli cards create <creator_id>/<pack_id> --json-file <card.json> --json
studio.cli cards import-art <creator_id>/<pack_id> <passcode> <image_path> --json
studio.cli cards render-fallback <creator_id>/<pack_id> <passcode> --json
studio.cli cards verify <creator_id>/<pack_id> <passcode> --json

studio.cli blocks list --json
studio.cli blocks create <creator_id>/<pack_id> --json-file <block.json> --json

studio.cli visual to-lua --json-file <program.visual.json> [--out <script.lua>] --json
studio.cli visual from-lua --lua-file <script.lua> [--passcode <id>] --json
studio.cli visual to-psct --json-file <program.visual.json> --json
studio.cli visual from-psct --psct-file <effect.txt> [--passcode <id>] [--name <card_name>] --json

studio.cli mechanics list --json
studio.cli mechanics save <creator_id>/<pack_id> --json-file <mechanics.json> --json
```

## Official Card Explorer & Corpus Benchmark

Inspect official Yu-Gi-Oh! cards from `cards.cdb` + `CardScripts`, measure 3-way **PSCT ↔ Visual Blocks ↔ Lua** coverage, clone official cards into a custom workspace pack, or run the corpus benchmark directly:

```bash
studio.cli official search [--query <text_or_passcode>] [--type <monster|spell|trap|fusion|ritual|synchro|xyz|link|pendulum>] [--attribute <mask>] [--race <mask>] [--staples-only] [--limit 30] [--offset 0] --json
studio.cli official inspect <passcode> --json
studio.cli official clone <passcode> --workspace <creator_id>/<pack_id> [--name <new_name>] --json
studio.cli official benchmark [--limit <n>] [--staples-only] [--verify-ocgcore] --json

# Standalone corpus benchmark runner (scans all official CardScripts by default)
python3 -m studio.compiler.corpus_benchmark [--staples-only] [--verify-ocgcore] [--limit <n>] [--json]
```

Equivalent local HTTP API endpoints (`studio/server.py`):
- `GET /api/official/search?q=<query>&type=<type>&attribute=<mask>&race=<mask>&staples_only=<bool>&limit=<n>&offset=<n>`
- `GET /api/official/card/<passcode>`
- `GET /api/official/benchmark?limit=<n>&staples_only=<bool>&verify_ocgcore=<bool>`
- `POST /api/official/clone` (`{"passcode": <int>, "workspace_key": "<creator_id>/<pack_id>", "new_name": "<optional>"}`)

## Publishing & Zero-Upkeep Rooms

```bash
studio.cli publish auth-status --json
studio.cli publish auth-start --json
studio.cli publish auth-poll <device_code> --json
studio.cli publish release <creator_id>/<pack_id> [--tag v1.0.0] [--dry-run] --json

studio.cli room host [--port 7911] [--room-name <name>] [--include-packs] [--no-upnp] --json
studio.cli room status --json
studio.cli room decode <EDOPRO-ROOM-...> --json
studio.cli room stop --json
```
