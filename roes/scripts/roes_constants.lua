-- Rocks of the Eternal Shore (ROES) shared constants
-- Generated / verified against data/roes_manifest.json

ROES_CONST = ROES_CONST or {}

-- Card Passcodes
ID_EN_SABAH_NUR = 990400001
ID_APOCALYPSE = 990400002
ID_ESON_THE_SEARCHER = 990400003
ID_SHIP = 990400004
ID_OMEN_OF_APOCALYPSE = 990400005
ID_MANTLE_OF_WAR = 990400006
ID_MANTLE_OF_FAMINE = 990400007
ID_MANTLE_OF_PESTILENCE = 990400008
ID_MANTLE_OF_DEATH = 990400009

-- Archetype Setcodes (collision-free against BabelCDB/CardScripts)
SETCODE_APOCALYPTIC = 0x0e00
SETCODE_MANTLE = 0x0e01

-- Distinct Custom Race (bit 33 -> !system 2503 Celestial)
RACE_CELESTIAL = 0x200000000

-- Global Plague Counter (> 0x1000, collision-free)
COUNTER_PLAGUE = 0x1e00

return ROES_CONST
