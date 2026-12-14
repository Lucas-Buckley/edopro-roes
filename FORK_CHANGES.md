# Changes from Upstream `edo9300/edopro`

This fork tracks upstream `edo9300/edopro` with the **Rocks of the Eternal Shore (ROES)** custom-card expansion, build/packaging tools, and an automated `ygopro-core` integration test suite added on top.

## Upstream Code Unmodified

- The upstream C++ EDOPro client (`gframe/`, `sfAudio/`, `meson.build`, `premake5.lua`, configs, textures, sounds, and launcher files) is untouched so upstream merges stay clean and binary compatibility with standard EDOPro clients is preserved.
- Card image `.png` assets and compiled binary databases (`roes.cdb`) are not committed to Git; `roes.cdb` is generated deterministically from `roes/data/roes_manifest.json` during build/CI, and card images can be imported locally via `roes/tools/import_art.py`.

## Additions in This Fork

- **`roes/` — Custom Card Expansion & Tooling**
  - `roes/scripts/` — Lua implementations for all 9 custom cards (`c990400001.lua`–`c990400009.lua`) and shared mechanics libraries (`roes_constants.lua`, `roes_lib.lua`, `roes_mantle.lua`), covering custom *Seal*, *Transcendent*, *Undying*, *Ascension*, *Apocalyptic Mantle*, and *Plague Counter* rules.
  - `roes/data/roes_manifest.json` & `roes/data/decks/` — Canonical card definitions, UI prompt strings, and validated sample `.ydk` playtest decks (`roes_playtest_3omen.ydk`, `roes_opponent_benchmark.ydk`).
  - `roes/tools/` — scripts to fetch pinned upstream dependencies (`setup_deps.py`), compile `roes.cdb` / `strings.conf` / `roes.lflist.conf` (`build_cdb.py`, `manifest_check.py`), package deterministic `.tar.gz` bundles (`package_expansion.py`), install/roll back safely on macOS (`install_expansion.py`), validate `.ydk` decks (`validate_deck.py`), import local artwork (`import_art.py`), and verify two isolated clients over loopback TCP (`dual_client_smoke.py`).
  - `roes/driver/` & `roes/tests/` — Lightweight C++ bridge (`ocg_bridge.cpp`), Python duel runner (`duel_runner.py`), and 15 `unittest` suites testing card mechanics, custom rulings, packaging, deck validity, and multi-client sync against real `ygopro-core`.
  - `roes/docs/` — Card text reference ([card-text.md](roes/docs/card-text.md)), custom rulings guide ([rulings.md](roes/docs/rulings.md)), and macOS setup instructions ([install-macos.md](roes/docs/install-macos.md)).
- **`.github/workflows/roes-ci.yml`** — Linux CI workflow building headless `ocgcore`, compiling `roes.cdb`, packaging `roes-expansion.tar.gz`, and running the full `roes/tests` suite on pushes and pull requests.
- **`.gitignore` & `README.md`** — Ignores generated `roes/build/`, `roes/vendor/`, and `roes/local/` outputs and adds a top-level fork notice linking here.
