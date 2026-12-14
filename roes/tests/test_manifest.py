import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "docs" / "card-text.md"
MANIFEST_PATH = ROOT / "data" / "roes_manifest.json"
LUA_CONST_PATH = ROOT / "scripts" / "roes_constants.lua"


def parse_spec_cards(spec_text: str) -> dict[str, dict]:
    """Parse card sections directly from spec/Apocalypse-Playtest-Card-Text.md."""
    sections = re.split(r"^## \d+\. ", spec_text, flags=re.M)[1:]
    parsed: dict[str, dict] = {}
    for sec in sections:
        lines = sec.splitlines()
        name = re.sub(r"\s*\(provisional design\)$", "", lines[0].strip())
        body = "\n".join(lines[1:]).strip()
        if name == "Eson the Searcher":
            m_p = re.search(
                r"### Pendulum Effect\n\n(.*?)\n\n### Monster Effect\n\n(.*)$",
                body,
                flags=re.S,
            )
            assert m_p, "Failed to parse Eson effects from spec"
            parsed[name] = {
                "pendulum_effect": m_p.group(1).strip(),
                "monster_effect": m_p.group(2).strip(),
                "full_text": f"[ Pendulum Effect ]\n{m_p.group(1).strip()}\n----------------------------------------\n[ Monster Effect ]\n{m_p.group(2).strip()}",
            }
        else:
            m_e = re.search(r"### Effect\n\n(.*)$", body, flags=re.S)
            assert m_e, f"Failed to parse effect from spec for {name}"
            parsed[name] = {
                "effect_text": m_e.group(1).strip(),
                "full_text": m_e.group(1).strip(),
            }
    return parsed


class TestManifestAndFixtures(unittest.TestCase):
    def test_manifest_exists_and_matches_spec_verbatim(self) -> None:
        self.assertTrue(MANIFEST_PATH.is_file(), "data/roes_manifest.json missing")
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        spec_cards = parse_spec_cards(SPEC_PATH.read_text(encoding="utf-8"))
        cards = manifest["cards"]
        self.assertEqual(len(cards), 9)

        expected_order = [
            ("ROES-EN001", "En Sabah Nur", "Image (1).png", 3, 1600, 0, 4),
            ("ROES-EN002", "Apocalypse", "Image (2).png", 1, 2800, 0, 12),
            ("ROES-EN003", "Eson the Searcher", "Image (3).png", 1, 10000, 0, 12),
            ("ROES-EN004", "SHIP", "Image (4).png", 1, 0, 0, 0),
            ("ROES-EN005", "Omen of Apocalypse", "Image (5).png", 3, 0, 0, 0),
            ("ROES-EN006", "Apocalyptic Mantle of War", "Image (6).png", 1, 0, 0, 0),
            ("ROES-EN007", "Apocalyptic Mantle of Famine", "Image (7).png", 1, 0, 0, 0),
            ("ROES-EN008", "Apocalyptic Mantle of Pestilence", "Image (8).png", 1, 0, 0, 0),
            ("ROES-EN009", "Apocalyptic Mantle of Death", "Image (9).png", 1, 0, 0, 0),
        ]

        seen_codes: set[int] = set()
        for card, (set_id, name, art, limit, atk, def_, level) in zip(cards, expected_order):
            self.assertEqual(card["set_id"], set_id)
            self.assertEqual(card["name"], name)
            self.assertEqual(card["art_filename"], art)
            self.assertEqual(card["limit"], limit)
            self.assertEqual(card["deck"], "main")
            self.assertEqual(card["atk"], atk)
            self.assertEqual(card["def"], def_)
            self.assertEqual(card["level"], level)
            self.assertNotIn(card["passcode"], seen_codes)
            seen_codes.add(card["passcode"])

            sp = spec_cards[name]
            if name == "Eson the Searcher":
                self.assertEqual(card["lscale"], 0)
                self.assertEqual(card["rscale"], 0)
                self.assertEqual(card["pendulum_effect"], sp["pendulum_effect"])
                self.assertEqual(card["monster_effect"], sp["monster_effect"])
            else:
                self.assertEqual(card["effect_text"], sp["effect_text"])

    def test_zero_collisions_against_babelcdb_and_cardscripts(self) -> None:
        from tools import manifest_check

        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        errors = manifest_check.check_collisions(manifest, ROOT / "vendor")
        self.assertEqual(errors, [], f"Unexpected collisions: {errors}")

        # Negative test: injected collision must be caught
        bad = json.loads(json.dumps(manifest))
        bad["cards"][0]["passcode"] = 32807846  # Reinforcement of the Army
        bad_errors = manifest_check.check_collisions(bad, ROOT / "vendor")
        self.assertTrue(any("32807846" in e for e in bad_errors))

    def test_lua_constants_match_manifest(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        lua = LUA_CONST_PATH.read_text(encoding="utf-8")
        for card in manifest["cards"]:
            const_name = card["lua_id_const"]
            self.assertIn(f"{const_name} = {card['passcode']}", lua)
        self.assertIn(f"SETCODE_APOCALYPTIC = {manifest['constants']['setcode_apocalyptic_hex']}", lua)
        self.assertIn(f"SETCODE_MANTLE = {manifest['constants']['setcode_mantle_hex']}", lua)
        self.assertIn(f"RACE_CELESTIAL = {manifest['constants']['race_celestial_hex']}", lua)
        self.assertIn(f"COUNTER_PLAGUE = {manifest['constants']['counter_plague_hex']}", lua)

    def test_art_importer_mapping_and_placeholders(self) -> None:
        from tools import import_art

        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        tmpdir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmpdir, ignore_errors=True))

        # Verify mapping explicitly: Image (7) -> Famine, Image (8) -> Pestilence
        mapping = import_art.build_art_mapping(manifest)
        famine_code = next(c["passcode"] for c in manifest["cards"] if c["name"] == "Apocalyptic Mantle of Famine")
        pest_code = next(c["passcode"] for c in manifest["cards"] if c["name"] == "Apocalyptic Mantle of Pestilence")
        self.assertEqual(mapping["Image (7).png"]["passcode"], famine_code)
        self.assertEqual(mapping["Image (8).png"]["passcode"], pest_code)

        # Placeholder generation when source art is absent
        out_dir = tmpdir / "pics"
        results = import_art.import_or_placeholder(manifest, source_dir=None, out_dir=out_dir, placeholders=True)
        self.assertEqual(len(results), 9)
        for card in manifest["cards"]:
            png = out_dir / f"{card['passcode']}.png"
            self.assertTrue(png.is_file())
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

        # Real file copy test when local directory has files
        src_dir = tmpdir / "src_art"
        src_dir.mkdir()
        fake_png = b"\x89PNG\r\n\x1a\n" + b"FAMINE_ART"
        (src_dir / "Image (7).png").write_bytes(fake_png)
        out_dir2 = tmpdir / "pics2"
        import_art.import_or_placeholder(manifest, source_dir=src_dir, out_dir=out_dir2, placeholders=True)
        self.assertEqual((out_dir2 / f"{famine_code}.png").read_bytes(), fake_png)
        self.assertNotEqual((out_dir2 / f"{pest_code}.png").read_bytes(), fake_png)


if __name__ == "__main__":
    unittest.main()
