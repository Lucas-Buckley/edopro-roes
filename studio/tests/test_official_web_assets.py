"""Tests for official cards web assets pipeline and CDN art/script manifest."""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from studio.core.official_cards import find_official_cdb
from studio.packaging.build_official_web_assets import (
    DEFAULT_OUTPUT_DIR,
    OFFICIAL_ART_CDN_TEMPLATE,
    OFFICIAL_ART_FULL_CDN_TEMPLATE,
    OFFICIAL_SCRIPT_RAW_BASE,
    build_official_web_assets,
    main as build_assets_main,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _create_sample_cdb(cdb_path: Path) -> None:
    conn = sqlite3.connect(str(cdb_path))
    try:
        conn.executescript(
            """
            CREATE TABLE datas (
                id INTEGER PRIMARY KEY,
                ot INTEGER,
                alias INTEGER,
                setcode INTEGER,
                type INTEGER,
                atk INTEGER,
                def INTEGER,
                level INTEGER,
                race INTEGER,
                attribute INTEGER,
                category INTEGER
            );
            CREATE TABLE texts (
                id INTEGER PRIMARY KEY,
                name TEXT,
                desc TEXT,
                str1 TEXT, str2 TEXT, str3 TEXT, str4 TEXT,
                str5 TEXT, str6 TEXT, str7 TEXT, str8 TEXT,
                str9 TEXT, str10 TEXT, str11 TEXT, str12 TEXT,
                str13 TEXT, str14 TEXT, str15 TEXT, str16 TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (46986414, 3, 0, 0x10A2, 17, 2500, 2100, 7, 2, 32, 0),
        )
        conn.execute(
            "INSERT INTO texts (id, name, desc) VALUES (?, ?, ?)",
            (46986414, "Dark Magician", "The ultimate wizard in terms of attack and defense."),
        )
        conn.execute(
            "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (89631139, 3, 0, 0xDD, 17, 3000, 2500, 8, 8192, 16, 0),
        )
        conn.execute(
            "INSERT INTO texts (id, name, desc) VALUES (?, ?, ?)",
            (89631139, "Blue-Eyes White Dragon", "This legendary dragon is a powerful engine of destruction."),
        )
        # Create and delete a dummy row with a large payload to exercise VACUUM compaction.
        conn.execute(
            "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
            "VALUES (99999999, 3, 0, 0, 17, 0, 0, 1, 1, 1, 0)"
        )
        conn.execute("INSERT INTO texts (id, name, desc) VALUES (99999999, 'Temp', ?)", ("X" * 8192,))
        conn.execute("DELETE FROM datas WHERE id = 99999999")
        conn.execute("DELETE FROM texts WHERE id = 99999999")
        conn.commit()
    finally:
        conn.close()


def _create_sample_scripts_dir(scripts_root: Path) -> None:
    scripts_root.mkdir(parents=True, exist_ok=True)
    (scripts_root / "unofficial").mkdir(parents=True, exist_ok=True)
    (scripts_root / "official").mkdir(parents=True, exist_ok=True)

    sample_files = {
        "constant.lua": "TYPE_MONSTER = 0x1\n",
        "utility.lua": "Auxiliary = {}\nDuel.LoadScript('proc_fusion.lua')\n",
        "proc_fusion.lua": "Fusion = {}\n",
        "proc_synchro.lua": "Synchro = {}\n",
        "cards_specific_functions.lua": "Auxiliary.Specific = {}\n",
        "archetype_setcode_constants.lua": "SET_DARK_MAGICIAN = 0x10a2\n",
        "utility_unofficial.lua": "Auxiliary.Unofficial = {}\n",
        "c_util_helpers.lua": "CUtil = {}\n",
        "unofficial/unofficial_proc_custom.lua": "UnofficialProc = {}\n",
        "unofficial/proc_unofficial.lua": "Auxiliary.EnableCheckRankUp = function() end\n",
        # Card scripts must NOT be packaged into lua-core.zip.
        "c46986414.lua": "-- Dark Magician placeholder\n",
        "official/c46986414.lua": "-- Official Dark Magician\n",
    }
    for rel, content in sample_files.items():
        (scripts_root / rel).write_text(content, encoding="utf-8")


class OfficialWebAssetsGeneratorTests(unittest.TestCase):
    """Tests covering synthetic and official cards web asset generation."""

    def _assert_valid_bundle(
        self,
        out_dir: Path,
        *,
        expected_min_cards: int,
        expected_lua_entries: set[str],
        forbidden_lua_entries: set[str] = frozenset(),
    ) -> dict:
        manifest_path = out_dir / "web-assets-manifest.json"
        cdb_gz_path = out_dir / "cards-web.cdb.gz"
        lua_zip_path = out_dir / "lua-core.zip"

        self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
        self.assertTrue(cdb_gz_path.is_file(), f"Missing {cdb_gz_path}")
        self.assertTrue(lua_zip_path.is_file(), f"Missing {lua_zip_path}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 1)
        self.assertTrue(str(manifest["generated_at"]).endswith("Z"))
        self.assertGreaterEqual(manifest["card_count"], expected_min_cards)
        self.assertEqual(manifest["official_art_cdn_template"], OFFICIAL_ART_CDN_TEMPLATE)
        self.assertEqual(
            manifest["official_art_full_cdn_template"], OFFICIAL_ART_FULL_CDN_TEMPLATE
        )
        self.assertEqual(manifest["official_script_raw_base"], OFFICIAL_SCRIPT_RAW_BASE)

        cdb_meta = manifest["cdb_gz"]
        self.assertEqual(cdb_meta["filename"], "cards-web.cdb.gz")
        gz_raw_bytes = cdb_gz_path.read_bytes()
        self.assertEqual(cdb_meta["bytes"], len(gz_raw_bytes))
        self.assertEqual(cdb_meta["sha256"], _sha256_bytes(gz_raw_bytes))

        decompressed_cdb = gzip.decompress(gz_raw_bytes)
        self.assertEqual(cdb_meta["raw_bytes"], len(decompressed_cdb))
        self.assertEqual(cdb_meta["raw_sha256"], _sha256_bytes(decompressed_cdb))

        with tempfile.TemporaryDirectory() as tmp_db_dir:
            extracted_cdb = Path(tmp_db_dir) / "extracted.cdb"
            extracted_cdb.write_bytes(decompressed_cdb)
            conn = sqlite3.connect(str(extracted_cdb))
            try:
                count_row = conn.execute("SELECT COUNT(*) FROM datas").fetchone()
                self.assertEqual(int(count_row[0]), manifest["card_count"])
                dm_row = conn.execute(
                    "SELECT d.id, t.name, d.atk, d.def FROM datas d "
                    "JOIN texts t ON d.id = t.id WHERE d.id = 46986414"
                ).fetchone()
                self.assertIsNotNone(dm_row, "Dark Magician (46986414) missing from decompressed CDB")
                self.assertEqual(dm_row[0], 46986414)
                self.assertEqual(dm_row[1], "Dark Magician")
            finally:
                conn.close()

        lua_meta = manifest["lua_core_zip"]
        self.assertEqual(lua_meta["filename"], "lua-core.zip")
        zip_bytes = lua_zip_path.read_bytes()
        self.assertEqual(lua_meta["bytes"], len(zip_bytes))
        self.assertEqual(lua_meta["sha256"], _sha256_bytes(zip_bytes))

        with zipfile.ZipFile(lua_zip_path, "r") as zf:
            names = zf.namelist()
            self.assertEqual(names, sorted(names), "lua-core.zip entries must be sorted")
            self.assertEqual(lua_meta["files"], names)
            self.assertEqual(lua_meta["file_count"], len(names))
            self.assertTrue(
                expected_lua_entries.issubset(set(names)),
                f"Missing expected Lua entries: {expected_lua_entries - set(names)}",
            )
            for forbidden in forbidden_lua_entries:
                self.assertNotIn(forbidden, names)
            self.assertTrue(
                any(name.startswith("proc_") and name.endswith(".lua") for name in names),
                "Expected at least one proc_*.lua script in lua-core.zip",
            )
            self.assertIn("TYPE_MONSTER", zf.read("constant.lua").decode("utf-8", errors="replace"))

        return manifest

    def test_synthetic_build_and_cli_vacuum_manifest_and_lua_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            cdb_path = root / "cards.cdb"
            scripts_dir = root / "CardScripts"
            out_dir = root / "out"

            _create_sample_cdb(cdb_path)
            raw_before_vacuum = cdb_path.stat().st_size
            _create_sample_scripts_dir(scripts_dir)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = build_assets_main(
                    [
                        "--cdb",
                        str(cdb_path),
                        "--scripts-dir",
                        str(scripts_dir),
                        "--output-dir",
                        str(out_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            cli_manifest = json.loads(buf.getvalue())

            verified_manifest = self._assert_valid_bundle(
                out_dir,
                expected_min_cards=2,
                expected_lua_entries={
                    "constant.lua",
                    "utility.lua",
                    "proc_fusion.lua",
                    "proc_synchro.lua",
                    "cards_specific_functions.lua",
                    "archetype_setcode_constants.lua",
                    "utility_unofficial.lua",
                    "c_util_helpers.lua",
                    "unofficial_proc_custom.lua",
                    "proc_unofficial.lua",
                },
                forbidden_lua_entries={"c46986414.lua"},
            )
            self.assertEqual(cli_manifest, verified_manifest)
            self.assertLess(verified_manifest["cdb_gz"]["raw_bytes"], raw_before_vacuum)

            # Re-running against identical inputs must yield byte-identical archives.
            first_gz = (out_dir / "cards-web.cdb.gz").read_bytes()
            first_zip = (out_dir / "lua-core.zip").read_bytes()
            build_official_web_assets(
                cdb_path=cdb_path,
                scripts_dir=scripts_dir,
                output_dir=out_dir,
            )
            self.assertEqual((out_dir / "cards-web.cdb.gz").read_bytes(), first_gz)
            self.assertEqual((out_dir / "lua-core.zip").read_bytes(), first_zip)

    @unittest.skipUnless(
        find_official_cdb() is not None,
        "Official BabelCDB/cards.cdb is not available in this checkout",
    )
    def test_auto_discovery_builds_official_cdb_and_core_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_dir = Path(tmp_dir)
            manifest = build_official_web_assets(output_dir=out_dir)
            self.assertGreater(manifest["card_count"], 10000)
            self._assert_valid_bundle(
                out_dir,
                expected_min_cards=10000,
                expected_lua_entries={
                    "constant.lua",
                    "utility.lua",
                    "cards_specific_functions.lua",
                    "archetype_setcode_constants.lua",
                    "card_counter_constants.lua",
                    "proc_fusion.lua",
                    "proc_ritual.lua",
                    "proc_synchro.lua",
                    "proc_xyz.lua",
                    "proc_pendulum.lua",
                    "proc_link.lua",
                    "proc_unofficial.lua",
                },
                forbidden_lua_entries={"c46986414.lua"},
            )

    @unittest.skipUnless(
        (DEFAULT_OUTPUT_DIR / "web-assets-manifest.json").is_file(),
        "Prebuilt studio/web/public/assets/official/web-assets-manifest.json not present",
    )
    def test_committed_or_local_public_official_assets_are_valid(self) -> None:
        self._assert_valid_bundle(
            DEFAULT_OUTPUT_DIR,
            expected_min_cards=10000,
            expected_lua_entries={
                "constant.lua",
                "utility.lua",
                "cards_specific_functions.lua",
                "archetype_setcode_constants.lua",
                "proc_fusion.lua",
                "proc_link.lua",
                "proc_unofficial.lua",
            },
            forbidden_lua_entries={"c46986414.lua"},
        )


if __name__ == "__main__":
    unittest.main()
