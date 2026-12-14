import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import build_cdb

ROES_CDB = ROOT / "build" / "roes.cdb"
ID_ESON = 990400003
EXPECTED_CREATOR_LINE = "[Creator: lucas-buckley | Pack: roes]"
EXPECTED_SOURCE_LINE = "[Source: https://github.com/Lucas-Buckley/edopro-roes]"
EXPECTED_FOOTER = f"{EXPECTED_CREATOR_LINE}\r\n{EXPECTED_SOURCE_LINE}"


class TestCardAttribution(unittest.TestCase):
    def test_roes_cdb_all_cards_include_creator_and_source_in_card_info(self) -> None:
        build_cdb.build_all(ROOT)
        self.assertTrue(ROES_CDB.is_file(), "build/roes.cdb must exist after build_all")

        conn = sqlite3.connect(ROES_CDB)
        try:
            rows = conn.execute("SELECT id, name, desc FROM texts ORDER BY id").fetchall()
        finally:
            conn.close()

        self.assertEqual(len(rows), 9)
        for cid, name, desc in rows:
            self.assertIn(
                EXPECTED_CREATOR_LINE,
                desc,
                f"Card {cid} ({name}) missing creator attribution",
            )
            self.assertIn(
                EXPECTED_SOURCE_LINE,
                desc,
                f"Card {cid} ({name}) missing source attribution",
            )

    def test_pendulum_card_retains_sections_and_attribution_footer(self) -> None:
        build_cdb.build_all(ROOT)

        conn = sqlite3.connect(ROES_CDB)
        try:
            row = conn.execute("SELECT desc FROM texts WHERE id = ?", (ID_ESON,)).fetchone()
        finally:
            conn.close()

        self.assertIsNotNone(row, f"Eson ({ID_ESON}) missing from texts table")
        desc = row[0]
        self.assertTrue(
            desc.startswith("[Celestial / Pendulum / Transcendent / Effect]\r\n"),
            "Eson must retain custom type label prefix",
        )
        self.assertIn("[ Pendulum Effect ]", desc)
        self.assertIn("----------------------------------------", desc)
        self.assertIn("[ Monster Effect ]", desc)
        self.assertTrue(
            desc.endswith(f"\r\n\r\n{EXPECTED_FOOTER}"),
            "Eson card info must end with standardized attribution footer",
        )

    def test_per_card_creator_override_and_no_creator_fallback(self) -> None:
        manifest_creator = {
            "creator_id": "lucas-buckley",
            "pack_id": "roes",
            "source_url": "https://github.com/Lucas-Buckley/edopro-roes",
        }
        base_card = {
            "name": "Test Card",
            "effect_text": "Draw 1 card.",
        }

        manifest_desc = build_cdb.format_desc(base_card, manifest_creator)
        self.assertEqual(
            manifest_desc,
            "Draw 1 card.\r\n\r\n"
            "[Creator: lucas-buckley | Pack: roes]\r\n"
            "[Source: https://github.com/Lucas-Buckley/edopro-roes]",
        )

        override_card = {
            **base_card,
            "creator": {
                "creator_id": "friend-alice",
                "pack_id": "starlight",
                "source_url": "https://example.com/starlight",
            },
        }
        override_desc = build_cdb.format_desc(override_card, manifest_creator)
        self.assertIn("[Creator: friend-alice | Pack: starlight]", override_desc)
        self.assertIn("[Source: https://example.com/starlight]", override_desc)
        self.assertNotIn("lucas-buckley", override_desc)
        self.assertNotIn("Lucas-Buckley/edopro-roes", override_desc)

        partial_override_card = {
            **base_card,
            "creator": {
                "creator_id": "guest-author",
                "pack_id": "",
            },
        }
        partial_desc = build_cdb.format_desc(partial_override_card, manifest_creator)
        self.assertIn("[Creator: guest-author | Pack: roes]", partial_desc)
        self.assertIn("[Source: https://github.com/Lucas-Buckley/edopro-roes]", partial_desc)

        no_creator_desc = build_cdb.format_desc(base_card, {})
        self.assertEqual(no_creator_desc, "Draw 1 card.")
        self.assertNotIn("[Creator:", no_creator_desc)
        self.assertNotIn("[Source:", no_creator_desc)

    def test_stamp_cdb_attribution_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cdb_path = Path(tmpdir) / "sample.cdb"
            conn = sqlite3.connect(cdb_path)
            try:
                conn.executescript(build_cdb.SCHEMA_SQL)
                empty_strs = ("",) * 16
                existing_desc = (
                    "Existing card text.\r\n\r\n"
                    "[Creator: original-author | Pack: original-pack]\r\n"
                    "[Source: https://example.com/original]"
                )
                rows = [
                    (991000001, "Card One", "First effect.", *empty_strs),
                    (991000002, "Card Two", "Second effect.", *empty_strs),
                    (991000003, "Card Three", existing_desc, *empty_strs),
                ]
                conn.executemany(
                    "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
                    "str9, str10, str11, str12, str13, str14, str15, str16) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                conn.commit()
            finally:
                conn.close()

            first_count = build_cdb.stamp_cdb_attribution(
                cdb_path,
                creator_id="friend-bob",
                pack_id="nebula",
                source_url="https://example.com/nebula",
            )
            self.assertEqual(first_count, 2)

            conn = sqlite3.connect(cdb_path)
            try:
                after_first = dict(conn.execute("SELECT id, desc FROM texts ORDER BY id").fetchall())
            finally:
                conn.close()

            self.assertEqual(
                after_first[991000001],
                "First effect.\r\n\r\n[Creator: friend-bob | Pack: nebula]\r\n[Source: https://example.com/nebula]",
            )
            self.assertEqual(
                after_first[991000002],
                "Second effect.\r\n\r\n[Creator: friend-bob | Pack: nebula]\r\n[Source: https://example.com/nebula]",
            )
            self.assertEqual(after_first[991000003], existing_desc)

            second_count = build_cdb.stamp_cdb_attribution(
                cdb_path,
                creator_id="friend-bob",
                pack_id="nebula",
                source_url="https://example.com/nebula",
            )
            self.assertEqual(second_count, 0)

            conn = sqlite3.connect(cdb_path)
            try:
                after_second = dict(conn.execute("SELECT id, desc FROM texts ORDER BY id").fetchall())
            finally:
                conn.close()

            self.assertEqual(after_first, after_second)
            for cid, desc in after_second.items():
                self.assertEqual(desc.count("[Creator:"), 1, f"Duplicate [Creator: on {cid}")
                self.assertEqual(desc.count("[Source:"), 1, f"Duplicate [Source: on {cid}")

    def test_deterministic_cdb_build_with_attribution(self) -> None:
        info1 = build_cdb.build_all(ROOT)
        bytes1 = ROES_CDB.read_bytes()
        info2 = build_cdb.build_all(ROOT)
        bytes2 = ROES_CDB.read_bytes()

        self.assertEqual(info1["cdb_sha256"], info2["cdb_sha256"])
        self.assertEqual(bytes1, bytes2)


if __name__ == "__main__":
    unittest.main()
