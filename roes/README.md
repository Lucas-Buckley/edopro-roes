# Rocks of the Eternal Shore (ROES)

Custom 9-card EDOPro expansion (`ROES-EN001` through `ROES-EN009`) with deterministic CDB compilation, Lua card scripts, safe macOS installation helpers, and a real `ygopro-core` automated test suite.

## Included Cards

| Set ID | Passcode | Name | Card Type / Role | Limit |
| :--- | :--- | :--- | :--- | :---: |
| `ROES-EN001` | `990400001` | **En Sabah Nur** | Level 4 DARK Warrior Effect Monster | 3 |
| `ROES-EN002` | `990400002` | **Apocalypse** | Level 12 DIVINE Psychic Special Summon / Undying Effect Monster | 1 |
| `ROES-EN003` | `990400003` | **Eson the Searcher** | Level 12 DIVINE Celestial Scale-0 Pendulum / Transcendent Effect Monster | 1 |
| `ROES-EN004` | `990400004` | **SHIP** | Field Spell Card | 1 |
| `ROES-EN005` | `990400005` | **Omen of Apocalypse** | Normal Spell Card | 3 |
| `ROES-EN006` | `990400006` | **Apocalyptic Mantle of War** | Equip Spell Card (Mantle) | 1 |
| `ROES-EN007` | `990400007` | **Apocalyptic Mantle of Famine** | Equip Spell Card (Mantle) | 1 |
| `ROES-EN008` | `990400008` | **Apocalyptic Mantle of Pestilence** | Equip Spell Card (Mantle) | 1 |
| `ROES-EN009` | `990400009` | **Apocalyptic Mantle of Death** | Equip Spell Card (Mantle) | 1 |

## Documentation

- [Card Text Reference](docs/card-text.md)
- [Custom Rulings Guide](docs/rulings.md)
- [Custom Card Packs & Friend Sharing Guide](docs/custom-packs.md)
- [macOS Installation & Packaging Guide](docs/install-macos.md)

## Quick Start

Run commands from the `roes/` directory:

```bash
cd roes
make setup         # fetch pinned upstream ygopro-core, Lua, CardScripts, BabelCDB, and optional macOS client
make build         # compile libocgcore, ocg_bridge, roes.cdb, strings.conf, and roes.lflist.conf
make test          # run the full unit and real-engine duel test suite
make package       # build deterministic build/dist/roes-expansion.tar.gz + .sha256
make publish-pack  # build EDOPro-native build/pack/ descriptor, directory, and tarball
make install       # install the expansion into local/edopro-dev/
```
