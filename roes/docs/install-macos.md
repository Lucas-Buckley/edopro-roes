# Installing the ROES Expansion on macOS

This guide explains how to build, package, install, verify, and roll back the **Rocks of the Eternal Shore (ROES)** EDOPro expansion inside an isolated EDOPro profile directory without modifying TCC-protected folders (`Desktop`, `Documents`, `Downloads`).

## Prerequisites

- macOS (`arm64` or Intel) with Python 3.12 (`python3.12`)
- Pinned upstream dependencies fetched via `python3.12 tools/setup_deps.py setup` (which stages `local/edopro-dev/EDOPro.app` on macOS, or point `--target` at your own EDOPro folder outside `Desktop`/`Documents`/`Downloads`)

Run all commands below from inside the `roes/` directory.

## 1. Build and Package the Expansion

```bash
python3.12 tools/build_cdb.py
python3.12 tools/package_expansion.py
```

This creates:

- `build/roes.cdb`
- `build/strings.conf`
- `build/lflist.conf`
- `build/dist/roes-expansion.tar.gz`
- `build/dist/roes-expansion.sha256`

## 2. Validate Decks

Validate the included sample decks (or any custom `.ydk` file):

```bash
python3.12 tools/validate_deck.py data/decks/roes_playtest_3omen.ydk data/decks/roes_opponent_benchmark.ydk
```

## 3. Install into an EDOPro Directory

```bash
python3.12 tools/install_expansion.py install --target local/edopro-dev
```

Installed layout under the target directory:

- `expansions/roes.cdb`
- `expansions/strings.conf`
- `expansions/script/roes_lib.lua`, `roes_mantle.lua`, `roes_constants.lua`, `c990400001.lua`–`c990400009.lua`
- `lflists/roes.lflist.conf`
- `deck/roes_playtest_3omen.ydk`, `roes_opponent_benchmark.ydk`
- `roes-bundle-manifest.json` (records `compat_sha256` and per-file SHA-256 digests)

Pre-existing files at those paths are backed up to `.roes_backup/` inside the target directory and recorded in `.roes_install_manifest.json`. The installer refuses targets inside `~/Desktop`, `~/Documents`, or `~/Downloads`.

### Optional: Import Card Artwork

Custom PNG artwork is kept out of Git. If you have local `Image (1).png`–`Image (9).png` files, or want deterministic placeholder frames:

```bash
python3.12 tools/import_art.py --source-dir /path/to/art --out-dir local/edopro-dev/expansions/pics
```

## 4. Check Compatibility Between Clients

Run on each player's profile directory:

```bash
python3.12 tools/install_expansion.py status --target /path/to/edopro-profile
```

Both clients must report `"installed": true` and identical `compat_sha256` digests before hosting or joining a private duel.

## 5. Roll Back / Uninstall

```bash
python3.12 tools/install_expansion.py rollback --target local/edopro-dev
```

This removes the installed ROES files, restores any backed-up pre-existing files, and cleans up installer metadata.
