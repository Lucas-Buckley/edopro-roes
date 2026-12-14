import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import build_cdb, pack_registry


def _write_minimal_cdb(
    cdb_path: Path,
    cards: list[tuple[int, int, int]],
) -> None:
    """Create a minimal CDB populated with (id, setcode, race) rows."""
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(build_cdb.SCHEMA_SQL)
        empty_strs = ("",) * 16
        for cid, setcode, race in cards:
            conn.execute(
                "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
                "VALUES (?, 3, 0, ?, 33, 1500, 1200, 4, ?, 1, 0)",
                (cid, setcode, race),
            )
            conn.execute(
                "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
                "str9, str10, str11, str12, str13, str14, str15, str16) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, f"Card {cid}", "Effect text.", *empty_strs),
            )
        conn.commit()
    finally:
        conn.close()


def _make_synthetic_pack(
    creator_id: str,
    pack_id: str,
    passcodes: list[int],
    setcodes: list[int],
    race_bits: list[int],
    system_ids: list[int],
    counters: list[int],
    compat_sha256: str = "a" * 64,
) -> dict:
    return {
        "schema_version": pack_registry.PACK_SCHEMA_VERSION,
        "creator_id": creator_id,
        "pack_id": pack_id,
        "pack_key": pack_registry.pack_key(creator_id, pack_id),
        "pack_version": "1.0.0",
        "source_url": f"https://example.com/{creator_id}/{pack_id}",
        "compat_sha256": compat_sha256,
        "passcodes": passcodes,
        "setcodes": setcodes,
        "race_bits": race_bits,
        "system_ids": system_ids,
        "counters": counters,
    }


class TestPackRegistry(unittest.TestCase):
    def test_derive_creator_namespace_is_deterministic_and_non_overlapping(self) -> None:
        lucas_ns = pack_registry.derive_creator_namespace("lucas-buckley")
        self.assertEqual(lucas_ns["block_index"], 40)
        self.assertEqual(lucas_ns["start"], 990400000)
        self.assertEqual(lucas_ns["end"], 990409999)
        self.assertEqual(lucas_ns["size"], 10000)

        friends = ["friend-alice", "friend-bob", "friend-carol"]
        blocks = {lucas_ns["block_index"]}
        for creator_id in friends:
            ns1 = pack_registry.derive_creator_namespace(creator_id)
            ns2 = pack_registry.derive_creator_namespace(creator_id)
            self.assertEqual(ns1, ns2, f"Namespace must be deterministic for {creator_id}")
            self.assertNotEqual(ns1["block_index"], 40)
            self.assertGreaterEqual(ns1["start"], pack_registry.CUSTOM_PASSCODE_MIN)
            self.assertLessEqual(ns1["end"], pack_registry.CUSTOM_PASSCODE_MAX)
            self.assertEqual(ns1["end"] - ns1["start"] + 1, 10000)
            self.assertNotIn(ns1["block_index"], blocks)
            blocks.add(ns1["block_index"])

        self.assertEqual(len(blocks), 4)

    def test_validate_pack_descriptor_positive_and_negative(self) -> None:
        valid = {
            "schema_version": 1,
            "creator_id": "friend-alice",
            "pack_id": "starlight",
            "pack_version": "1.0.0",
            "source_url": "https://example.com/friend-alice/starlight",
            "compat_sha256": "0123456789abcdef" * 4,
            "pic_url_template": "https://example.com/pics/{}.jpg",
            "passcodes": [992270001],
            "setcodes": ["0x0e50"],
            "race_bits": [35],
            "system_ids": [2505],
            "counters": ["0x1e50"],
            "files": {
                "starlight.cdb": "a" * 64,
                "strings.conf": "b" * 64,
            },
        }
        self.assertEqual(pack_registry.validate_pack_descriptor(valid), [])

        bad_path_id = {**valid, "creator_id": "../evil"}
        self.assertTrue(
            any("creator_id" in err for err in pack_registry.validate_pack_descriptor(bad_path_id))
        )

        bad_upper_id = {**valid, "pack_id": "StarLight"}
        self.assertTrue(
            any("pack_id" in err for err in pack_registry.validate_pack_descriptor(bad_upper_id))
        )

        bad_schema = {**valid, "schema_version": 2}
        self.assertTrue(
            any("schema_version" in err for err in pack_registry.validate_pack_descriptor(bad_schema))
        )

        bad_sha = {**valid, "compat_sha256": "deadbeef"}
        self.assertTrue(
            any("compat_sha256" in err for err in pack_registry.validate_pack_descriptor(bad_sha))
        )

        bad_pic_tpl = {**valid, "pic_url_template": "https://example.com/pics/card.jpg"}
        self.assertTrue(
            any("pic_url_template" in err for err in pack_registry.validate_pack_descriptor(bad_pic_tpl))
        )

    def test_inspect_pack_dir_reads_cdb_and_strings_conf(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)

            # Case 1: Pack directory with pack.json
            with_meta = tmp_root / "friend-alice__starlight"
            with_meta.mkdir()
            setcode_multi = (0x0E51 << 16) | 0x0E50
            race_val = (1 << 0) | (1 << 35)  # bit 0 (<30) ignored, bit 35 (>=30) kept
            _write_minimal_cdb(with_meta / "starlight.cdb", [(992270001, setcode_multi, race_val)])
            (with_meta / "strings.conf").write_text(
                "\n".join(
                    [
                        "!system 2505 Starborn",
                        "!setname 0x0e52 Starlight",
                        "!counter 0x1e50 Star Counter",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (with_meta / "pack.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "creator_id": "friend-alice",
                        "pack_id": "starlight",
                        "pack_version": "1.2.0",
                        "source_url": "https://example.com/starlight",
                        "compat_sha256": "f" * 64,
                        "pic_url_template": "https://example.com/pics/{}.png",
                    }
                ),
                encoding="utf-8",
            )

            summary_meta = pack_registry.inspect_pack_dir(with_meta)
            self.assertEqual(summary_meta["creator_id"], "friend-alice")
            self.assertEqual(summary_meta["pack_id"], "starlight")
            self.assertEqual(summary_meta["pack_key"], "friend-alice/starlight")
            self.assertEqual(summary_meta["pack_version"], "1.2.0")
            self.assertEqual(summary_meta["compat_sha256"], "f" * 64)
            self.assertEqual(summary_meta["passcodes"], [992270001])
            self.assertEqual(summary_meta["setcodes"], [0x0E50, 0x0E51, 0x0E52])
            self.assertEqual(summary_meta["race_bits"], [35])
            self.assertEqual(summary_meta["system_ids"], [2505])
            self.assertEqual(summary_meta["counters"], [0x1E50])

            # Case 2: Raw pack directory without pack.json
            without_meta = tmp_root / "friend-bob__nebula"
            without_meta.mkdir()
            _write_minimal_cdb(
                without_meta / "nebula.cdb",
                [(995000001, 0x0E60, (1 << 5) | (1 << 36))],
            )
            (without_meta / "strings.conf").write_text(
                "\n".join(
                    [
                        "!system 2506 Astral",
                        "!setname 0x0e61 Nebula",
                        "!counter 0x1e60 Void Counter",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            summary_raw = pack_registry.inspect_pack_dir(without_meta)
            self.assertEqual(summary_raw["creator_id"], "friend-bob")
            self.assertEqual(summary_raw["pack_id"], "nebula")
            self.assertEqual(summary_raw["pack_key"], "friend-bob/nebula")
            self.assertEqual(len(summary_raw["compat_sha256"]), 64)
            self.assertEqual(summary_raw["passcodes"], [995000001])
            self.assertEqual(summary_raw["setcodes"], [0x0E60, 0x0E61])
            self.assertEqual(summary_raw["race_bits"], [36])
            self.assertEqual(summary_raw["system_ids"], [2506])
            self.assertEqual(summary_raw["counters"], [0x1E60])

    def test_cross_pack_collision_detection_catches_all_five_classes(self) -> None:
        build_cdb.build_all(ROOT)
        roes_pack = pack_registry.inspect_pack_dir(ROOT, data_subpath="build")
        roes_pack["creator_id"] = "lucas-buckley"
        roes_pack["pack_key"] = pack_registry.pack_key("lucas-buckley", "roes")

        alice_ns = pack_registry.derive_creator_namespace("friend-alice")
        alice_pack = _make_synthetic_pack(
            creator_id="friend-alice",
            pack_id="starlight",
            passcodes=[alice_ns["start"] + 1],
            setcodes=[0x0E50],
            race_bits=[35],
            system_ids=[2505],
            counters=[0x1E50],
        )

        baseline_errors = pack_registry.check_cross_pack_collisions(
            [roes_pack, alice_pack],
            vendor_dir=ROOT / "vendor",
        )
        self.assertEqual(baseline_errors, [], f"Expected zero collisions, got: {baseline_errors}")

        base_a = _make_synthetic_pack(
            creator_id="friend-alice",
            pack_id="starlight",
            passcodes=[992270001],
            setcodes=[0x0E50],
            race_bits=[35],
            system_ids=[2505],
            counters=[0x1E50],
        )
        base_b = _make_synthetic_pack(
            creator_id="friend-bob",
            pack_id="nebula",
            passcodes=[995000001],
            setcodes=[0x0E60],
            race_bits=[36],
            system_ids=[2506],
            counters=[0x1E60],
        )

        # 1) Passcode collision
        dup_code = {**base_b, "passcodes": [992270001]}
        err_code = pack_registry.check_cross_pack_collisions([base_a, dup_code])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "992270001" in e for e in err_code),
            f"Expected passcode collision error, got: {err_code}",
        )

        # 2) Setcode collision (exact + 12-bit sub-archetype chunk overlap)
        exact_sc = {**base_b, "setcodes": [0x0E50]}
        err_sc_exact = pack_registry.check_cross_pack_collisions([base_a, exact_sc])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "0x0e50" in e for e in err_sc_exact),
            f"Expected exact setcode collision error, got: {err_sc_exact}",
        )

        sub_sc = {**base_b, "setcodes": [0x1E50]}
        err_sc_sub = pack_registry.check_cross_pack_collisions([base_a, sub_sc])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "0x0e50" in e for e in err_sc_sub),
            f"Expected 12-bit sub-archetype setcode collision error, got: {err_sc_sub}",
        )

        # 3) Custom race bit (>= 30) collision
        dup_race = {**base_b, "race_bits": [35]}
        err_race = pack_registry.check_cross_pack_collisions([base_a, dup_race])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "35" in e for e in err_race),
            f"Expected custom race bit collision error, got: {err_race}",
        )

        # 4) !system string ID collision
        dup_sys = {**base_b, "system_ids": [2505]}
        err_sys = pack_registry.check_cross_pack_collisions([base_a, dup_sys])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "2505" in e for e in err_sys),
            f"Expected system ID collision error, got: {err_sys}",
        )

        # 5) !counter ID collision
        dup_ctr = {**base_b, "counters": [0x1E50]}
        err_ctr = pack_registry.check_cross_pack_collisions([base_a, dup_ctr])
        self.assertTrue(
            any("friend-alice/starlight" in e and "friend-bob/nebula" in e and "0x1e50" in e for e in err_ctr),
            f"Expected counter collision error, got: {err_ctr}",
        )

    def test_profile_compat_sha256_is_order_independent_and_content_sensitive(self) -> None:
        pack_a = {
            "creator_id": "friend-alice",
            "pack_id": "starlight",
            "compat_sha256": "1" * 64,
        }
        pack_b = {
            "creator_id": "friend-bob",
            "pack_id": "nebula",
            "compat_sha256": "2" * 64,
        }

        digest_ab = pack_registry.compute_profile_compat_sha256([pack_a, pack_b])
        digest_ba = pack_registry.compute_profile_compat_sha256([pack_b, pack_a])
        self.assertEqual(digest_ab, digest_ba)

        pack_a_modified = {**pack_a, "compat_sha256": "3" * 64}
        pack_b_modified = {**pack_b, "compat_sha256": "4" * 64}
        self.assertNotEqual(
            digest_ab,
            pack_registry.compute_profile_compat_sha256([pack_a_modified, pack_b]),
        )
        self.assertNotEqual(
            digest_ab,
            pack_registry.compute_profile_compat_sha256([pack_a, pack_b_modified]),
        )


if __name__ == "__main__":
    unittest.main()
