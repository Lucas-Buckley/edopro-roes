# Custom Card Packs & Friend Sharing Guide

This fork supports **friend-scoped custom card pack sharing** built directly on top of stock EDOPro's native `config/user_configs.json` extension hooks (`repos[]` and `urls[]`). Players can subscribe to friends' custom packs by Friend ID, Git repository, archive, or direct HTTP server URL, keep private card artwork separate from public Git repos, and see every custom card's creator ID and source URL right inside EDOPro's Card Info panel.

## How It Works

1. **Creator Attribution in Card Info (`build_cdb.py`)**
   When building `roes.cdb` (or subscribing to a friend's `.cdb`), each custom card's `texts.desc` ends with a structured attribution footer:
   ```text
   [Creator: lucas-buckley | Pack: roes]
   [Source: https://github.com/Lucas-Buckley/edopro-roes]
   ```
   Anyone who inspects or plays against the card in EDOPro immediately sees the creator ID, pack ID, and source URL needed to subscribe to it themselves.

2. **Native EDOPro Repo & Artwork Registration (`config/user_configs.json`)**
   Rather than modifying the C++ EDOPro client, `tools/pack_manager.py` configures EDOPro's existing mechanisms in `config/user_configs.json`:
   - `repos[]`: Registers each subscribed pack (either staged under `repositories/packs/<creator_id>__<pack_id>` with `not_git_repo: true`, or as an EDOPro-managed Git repository with `not_git_repo: false`). EDOPro loads the pack's `.cdb`, `strings.conf`, `script/*.lua`, `lflists/*.conf`, and `pics/`.
   - `urls[]`: Registers optional remote artwork templates (`{"url": "http://.../pics/{}.png", "type": "pic"}`) so EDOPro's built-in `ImageDownloader` fetches missing custom card images automatically as cards are viewed or drawn.

3. **Collision Protection & Compatibility Digests (`pack_registry.py`)**
   Before activating any subscribed pack, `pack_manager.py` validates:
   - Passcodes (deterministic 10,000-card creator blocks inside `990000000`–`999999999`),
   - Archetype setcodes (16-bit and 12-bit base values),
   - Custom race bits and `!system` IDs, and
   - Custom `!counter` IDs
   against both upstream `BabelCDB`/`CardScripts` and every other pack you currently have subscribed. If a collision is detected, subscription aborts without modifying your profile. Each profile also computes a deterministic `profile_compat_sha256` fingerprint so friends can confirm identical rules/scripts before dueling.

## Quick Commands

Run from `roes/`:

### Publish Your Own Pack
```bash
python3.12 tools/pack_publish.py
# Produces build/pack/pack.json, build/pack/<creator>__<pack>-pack.tar.gz, and build/pack/pack/
```

### Share Private Artwork Over LAN or Tailscale
Keep custom card `.png` files out of public Git repos by hosting your pack and local `pics/` folder over HTTP:
```bash
python3.12 tools/serve_pack.py \
  --pack-dir build/pack \
  --pics-dir local/edopro-dev/pics \
  --host 0.0.0.0 \
  --port 8765 \
  --advertise-host <your-lan-or-tailscale-ip>
```
Friends only need `http://<your-ip>:8765` — EDOPro pulls card images directly from `http://<your-ip>:8765/pics/{}.png`.

### Subscribe via Friend ID or Direct Source
```bash
# Save a Friend ID alias once
python3.12 tools/pack_manager.py friends add lucas http://<friend-ip>:8765 --note "ROES host"

# Subscribe by Friend ID, GitHub repo (owner/repo), tarball, or local directory
python3.12 tools/pack_manager.py subscribe lucas

# Inspect active packs and print your pre-duel profile_compat_sha256
python3.12 tools/pack_manager.py status --human

# Verify two friends have identical pack versions before starting a duel
python3.12 tools/pack_manager.py check-compat <friend_profile_compat_sha256>

# Refresh all subscribed packs, remove one pack, or roll back all managed changes
python3.12 tools/pack_manager.py sync
python3.12 tools/pack_manager.py unsubscribe lucas-buckley/roes
python3.12 tools/pack_manager.py rollback
```

### Native Git Auto-Update Mode
To let EDOPro's own `libgit2` updater clone and pull a friend's public Git pack repository directly:
```bash
python3.12 tools/pack_manager.py subscribe friend-user/custom-pack \
  --creator-id friend-user \
  --pack-id custom-pack \
  --native-git
```

### Derive a Non-Colliding Creator Passcode Block
```bash
python3.12 tools/pack_registry.py namespace your-creator-id
```
