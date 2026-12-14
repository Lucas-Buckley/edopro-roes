"""Unit and integration tests for creator namespace derivation, dynamic remapping, and Ed25519/TOFU trust."""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.core.crypto_tofu import (
    ed25519_keygen,
    ed25519_sign,
    ed25519_verify,
    generate_keypair,
    load_or_create_creator_keypair,
    sign_pack_descriptor,
    verify_pack_tofu,
)
from studio.core.registry import (
    COUNTER_RANGE_END,
    COUNTER_RANGE_START,
    CUSTOM_RACE_BIT_MIN,
    RESERVED_COUNTER_START,
    RESERVED_SETCODE_START,
    SETCODE_RANGE_END,
    SETCODE_RANGE_START,
    derive_creator_counter_block,
    derive_creator_passcode_block,
    derive_creator_setcode_block,
    detect_conflicts,
    inspect_pack_dir,
)
from studio.core.remapper import (
    ConflictError,
    ConflictPromptRequired,
    apply_conflict_policy,
    find_unused_race_bit,
    system_id_for_race_bit,
)
from studio.core.schemas import (
    CUSTOM_PASSCODE_MAX,
    CUSTOM_PASSCODE_MIN,
    PASSCODE_BLOCK_SIZE,
    RESERVED_PASSCODE_BLOCK,
    canonical_pack_signing_payload,
    validate_pack_descriptor,
)

_CDB_SCHEMA = """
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


def _write_test_cdb(
    cdb_path: Path,
    passcode: int,
    name: str,
    *,
    setcode: int,
    race_bit: int,
) -> None:
    cdb_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cdb_path)
    try:
        conn.executescript(_CDB_SCHEMA)
        race_mask = 1 << race_bit
        conn.execute(
            "INSERT INTO datas VALUES (?, 3, 0, ?, 33, 2200, 1800, 6, ?, 16, 0)",
            (passcode, setcode, race_mask),
        )
        conn.execute(
            "INSERT INTO texts VALUES (?, ?, ?, " + ", ".join("''" for _ in range(16)) + ")",
            (passcode, name, f"{name} effect text"),
        )
        conn.commit()
    finally:
        conn.close()


def _create_conflict_pack(
    pack_dir: Path,
    *,
    creator_id: str,
    pack_id: str,
    passcode: int,
    race_bit: int,
    system_id: int,
    setcode: int,
    counter: int,
) -> dict[str, Any]:
    pack_dir.mkdir(parents=True, exist_ok=True)
    race_mask = 1 << race_bit
    cdb_path = pack_dir / f"{pack_id}.cdb"
    _write_test_cdb(
        cdb_path,
        passcode,
        "Starforge Seraph",
        setcode=setcode,
        race_bit=race_bit,
    )

    strings_path = pack_dir / "strings.conf"
    strings_path.write_text(
        "\n".join(
            [
                f"!system {system_id} Starborn",
                f"!setname 0x{setcode:04x} Starforge",
                f"!counter 0x{counter:04x} StarCounter",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    script_dir = pack_dir / "script"
    script_dir.mkdir(parents=True, exist_ok=True)
    lua_path = script_dir / f"c{passcode}.lua"
    lua_path.write_text(
        "\n".join(
            [
                f"-- Starforge Seraph ({passcode})",
                "local s,id=GetID()",
                f"local CUSTOM_RACE_HEX=0x{race_mask:x}",
                f"local CUSTOM_RACE_DEC={race_mask}",
                f"local CUSTOM_SETCODE=0x{setcode:04x}",
                f"local CUSTOM_COUNTER=0x{counter:04x}",
                "function s.initial_effect(c)",
                "end",
                "",
            ]
        ),
        encoding="utf-8",
    )

    mech_path = pack_dir / "mechanics.json"
    mech_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "custom_types": [],
                "custom_races": [
                    {"name": "Starborn", "bit": race_bit, "system_id": system_id}
                ],
                "custom_counters": [{"name": "StarCounter", "id": f"0x{counter:04x}"}],
                "custom_setcodes": [{"name": "Starforge", "setcode": f"0x{setcode:04x}"}],
                "keywords": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    tracked = [
        cdb_path,
        strings_path,
        lua_path,
        mech_path,
    ]
    files_map = {
        p.relative_to(pack_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in tracked
    }
    compat_sha = hashlib.sha256(
        json.dumps(files_map, sort_keys=True).encode("utf-8")
    ).hexdigest()

    pack_desc: dict[str, Any] = {
        "schema_version": 2,
        "creator_id": creator_id,
        "pack_id": pack_id,
        "display_name": "Starforge Pack",
        "pack_version": "1.0.0",
        "compat_sha256": compat_sha,
        "passcodes": [passcode],
        "setcodes": [f"0x{setcode:04x}"],
        "race_bits": [race_bit],
        "system_ids": [system_id],
        "counters": [f"0x{counter:04x}"],
        "files": files_map,
        "mechanics": json.loads(mech_path.read_text(encoding="utf-8")),
    }
    (pack_dir / "pack.json").write_text(
        json.dumps(pack_desc, indent=2) + "\n", encoding="utf-8"
    )
    return inspect_pack_dir(pack_dir)


class TestCreatorNamespaceBlocks(unittest.TestCase):
    """Verify deterministic creator passcode, setcode, and counter block allocation."""

    def test_reserved_lucas_buckley_passcode_block(self) -> None:
        blk = derive_creator_passcode_block("lucas-buckley")
        self.assertEqual(blk["block_index"], RESERVED_PASSCODE_BLOCK)
        self.assertEqual(blk["block_index"], 400)
        self.assertEqual(blk["start"], 990400000)
        self.assertEqual(blk["end"], 990400999)
        self.assertEqual(blk["size"], PASSCODE_BLOCK_SIZE)

        # Normalization preserves the reserved block.
        self.assertEqual(derive_creator_passcode_block("Lucas Buckley"), blk)

    def test_other_creator_passcode_blocks_deterministic_and_collision_probed(self) -> None:
        alice = derive_creator_passcode_block("alice")
        self.assertEqual(alice, derive_creator_passcode_block("Alice"))
        self.assertNotEqual(alice["block_index"], RESERVED_PASSCODE_BLOCK)
        self.assertGreaterEqual(alice["start"], CUSTOM_PASSCODE_MIN)
        self.assertLessEqual(alice["end"], CUSTOM_PASSCODE_MAX)
        self.assertEqual(alice["end"] - alice["start"] + 1, 1000)

        # Probing around an already-claimed block avoids collision and stays out of 400.
        probed = derive_creator_passcode_block("alice", existing_blocks={alice["block_index"]})
        self.assertNotEqual(probed["block_index"], alice["block_index"])
        self.assertNotEqual(probed["block_index"], RESERVED_PASSCODE_BLOCK)

        with self.assertRaises(ValueError):
            derive_creator_passcode_block("   ")

    def test_setcode_and_counter_blocks(self) -> None:
        reserved_sc = derive_creator_setcode_block("lucas-buckley", count=16)
        self.assertEqual(reserved_sc["block_index"], -1)
        self.assertEqual(reserved_sc["start"], RESERVED_SETCODE_START)
        self.assertEqual(reserved_sc["end"], 0x0E0F)
        self.assertEqual(len(reserved_sc["values"]), 16)

        alice_sc = derive_creator_setcode_block("alice", count=16)
        self.assertGreaterEqual(alice_sc["start"], SETCODE_RANGE_START)
        self.assertLessEqual(alice_sc["end"], SETCODE_RANGE_END)
        self.assertEqual(alice_sc, derive_creator_setcode_block("alice", count=16))

        reserved_ctr = derive_creator_counter_block("lucas-buckley", count=16)
        self.assertEqual(reserved_ctr["block_index"], -1)
        self.assertEqual(reserved_ctr["start"], RESERVED_COUNTER_START)
        self.assertEqual(reserved_ctr["end"], 0x1E0F)
        self.assertEqual(len(reserved_ctr["values"]), 16)

        alice_ctr = derive_creator_counter_block("alice", count=16)
        self.assertGreaterEqual(alice_ctr["start"], COUNTER_RANGE_START)
        self.assertLessEqual(alice_ctr["end"], COUNTER_RANGE_END)
        self.assertEqual(alice_ctr, derive_creator_counter_block("alice", count=16))


class TestDynamicConflictRemapper(unittest.TestCase):
    """Verify conflict detection and auto_remap / prefer_existing / prompt policies."""

    def test_auto_remap_rewrites_cdb_strings_lua_and_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active_pack = _create_conflict_pack(
                root / "active",
                creator_id="alice",
                pack_id="celestial-dawn",
                passcode=990100001,
                race_bit=33,
                system_id=2503,
                setcode=0x8100,
                counter=0x1E20,
            )
            stage_dir = root / "candidate"
            candidate = _create_conflict_pack(
                stage_dir,
                creator_id="bob",
                pack_id="starforge",
                passcode=990500001,
                race_bit=33,
                system_id=2503,
                setcode=0x8100,
                counter=0x1E20,
            )

            report = detect_conflicts(candidate, [active_pack], vendor_dir=None)
            self.assertTrue(report["has_conflicts"])
            self.assertEqual(report["fatal_conflicts"], [])
            conflict_kinds = {c["kind"] for c in report["remappable_conflicts"]}
            self.assertEqual(conflict_kinds, {"race_bit", "system_id", "setcode", "counter"})

            # policy="prompt" must raise ConflictPromptRequired with actionable report.
            with self.assertRaises(ConflictPromptRequired) as prompt_ctx:
                apply_conflict_policy(
                    stage_dir, candidate, [active_pack], vendor_dir=None, policy="prompt"
                )
            self.assertEqual(len(prompt_ctx.exception.report["remappable_conflicts"]), 4)

            # policy="prefer_existing" must reject the incoming conflicting pack.
            with self.assertRaises(ConflictError):
                apply_conflict_policy(
                    stage_dir, candidate, [active_pack], vendor_dir=None, policy="prefer_existing"
                )

            # policy="auto_remap" dynamically remaps CDB, strings.conf, Lua, mechanics.json, and pack.json.
            result = apply_conflict_policy(
                stage_dir, candidate, [active_pack], vendor_dir=None, policy="auto_remap"
            )
            self.assertEqual(result["remaining_conflicts"], [])
            remaps_by_kind = {r["kind"]: r for r in result["remaps_applied"]}
            self.assertEqual(set(remaps_by_kind.keys()), {"race_bit", "system_id", "setcode", "counter"})

            new_bit = remaps_by_kind["race_bit"]["new"]
            new_sys = remaps_by_kind["system_id"]["new"]
            new_sc = remaps_by_kind["setcode"]["new"]
            new_ctr = remaps_by_kind["counter"]["new"]

            self.assertGreaterEqual(new_bit, CUSTOM_RACE_BIT_MIN)
            self.assertNotEqual(new_bit, 33)
            self.assertEqual(new_sys, system_id_for_race_bit(new_bit))
            self.assertNotEqual(new_sc, 0x8100)
            self.assertNotEqual(new_ctr, 0x1E20)

            # Verify CDB datas row updated.
            conn = sqlite3.connect(stage_dir / "starforge.cdb")
            try:
                row = conn.execute(
                    "SELECT race, setcode FROM datas WHERE id = ?", (990500001,)
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], 1 << new_bit)
            self.assertEqual(row[1], new_sc)

            # Verify strings.conf updated.
            strings_text = (stage_dir / "strings.conf").read_text(encoding="utf-8")
            self.assertIn(f"!system {new_sys} Starborn", strings_text)
            self.assertIn(f"!setname 0x{new_sc:04x} Starforge", strings_text)
            self.assertIn(f"!counter 0x{new_ctr:04x} StarCounter", strings_text)
            self.assertNotIn("!system 2503 ", strings_text)

            # Verify Lua script updated both hex and decimal race masks, setcode, and counter.
            lua_text = (stage_dir / "script" / "c990500001.lua").read_text(encoding="utf-8")
            self.assertIn(f"CUSTOM_RACE_HEX=0x{(1 << new_bit):x}", lua_text)
            self.assertIn(f"CUSTOM_RACE_DEC={1 << new_bit}", lua_text)
            self.assertIn(f"CUSTOM_SETCODE=0x{new_sc:04x}", lua_text)
            self.assertIn(f"CUSTOM_COUNTER=0x{new_ctr:04x}", lua_text)
            self.assertNotIn("0x200000000", lua_text)
            self.assertNotIn("8589934592", lua_text)

            # Verify remap_manifest.json and updated pack.json are clean and conflict-free.
            manifest = json.loads((stage_dir / "remap_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["policy"], "auto_remap")
            self.assertEqual(len(manifest["remaps"]), 4)
            post_report = detect_conflicts(result["updated_pack"], [active_pack], vendor_dir=None)
            self.assertFalse(post_report["has_conflicts"])

    def test_manual_prompt_overrides_and_fatal_passcode_collision(self) -> None:
        self.assertEqual(find_unused_race_bit({30, 31}), 32)
        with self.assertRaises(RuntimeError):
            find_unused_race_bit(set(range(30, 63)))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active_pack = _create_conflict_pack(
                root / "active",
                creator_id="alice",
                pack_id="alpha",
                passcode=990100001,
                race_bit=34,
                system_id=2504,
                setcode=0x8200,
                counter=0x1E30,
            )
            stage_dir = root / "cand"
            candidate = _create_conflict_pack(
                stage_dir,
                creator_id="bob",
                pack_id="beta",
                passcode=990500002,
                race_bit=34,
                system_id=2504,
                setcode=0x8200,
                counter=0x1E30,
            )

            res = apply_conflict_policy(
                stage_dir,
                candidate,
                [active_pack],
                vendor_dir=None,
                policy="prompt",
                manual_overrides={
                    "race_bit": {34: 40},
                    "system_id": {2504: 2510},
                    "setcode": {0x8200: 0x8255},
                    "counter": {0x1E30: 0x1E35},
                },
            )
            self.assertEqual(res["remaining_conflicts"], [])
            self.assertEqual(res["updated_pack"]["race_bits"], [40])
            self.assertEqual(res["updated_pack"]["system_ids"], [2510])

            # Fatal passcode collision cannot be auto-remapped.
            fatal_dir = root / "fatal"
            fatal_cand = _create_conflict_pack(
                fatal_dir,
                creator_id="carol",
                pack_id="gamma",
                passcode=990100001,
                race_bit=35,
                system_id=2505,
                setcode=0x8300,
                counter=0x1E40,
            )
            with self.assertRaises(ConflictError) as err_ctx:
                apply_conflict_policy(
                    fatal_dir, fatal_cand, [active_pack], vendor_dir=None, policy="auto_remap"
                )
            self.assertEqual(err_ctx.exception.report["fatal_conflicts"][0]["kind"], "passcode")


class TestEd25519AndTofuTrust(unittest.TestCase):
    """Verify RFC 8032 Ed25519 signing, descriptor validation, and TOFU pinning."""

    def test_rfc8032_test_vector_1_and_tamper_rejection(self) -> None:
        # RFC 8032 Section 7.1 TEST 1 (empty message)
        seed = bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
        )
        expected_pub = bytes.fromhex(
            "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
        )
        expected_sig = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        )
        _, pub = ed25519_keygen(seed)
        self.assertEqual(pub, expected_pub)
        sig = ed25519_sign(seed, b"")
        self.assertEqual(sig, expected_sig)
        self.assertTrue(ed25519_verify(pub, b"", sig))
        self.assertFalse(ed25519_verify(pub, b"tampered", sig))
        bad_sig = bytes([sig[0] ^ 0xFF]) + sig[1:]
        self.assertFalse(ed25519_verify(pub, b"", bad_sig))

    def test_keypair_persistence_and_tofu_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            key_dir = Path(tmp) / "keys"
            kp = load_or_create_creator_keypair(key_dir, "alice")
            kp_again = load_or_create_creator_keypair(key_dir, "alice")
            self.assertEqual(kp, kp_again)

            base_desc: dict[str, Any] = {
                "schema_version": 2,
                "creator_id": "alice",
                "pack_id": "astral-deck",
                "pack_version": "1.0.0",
                "compat_sha256": "a" * 64,
                "passcodes": [990100001],
                "setcodes": ["0x8100"],
                "race_bits": [33],
                "system_ids": [2503],
                "counters": ["0x1e20"],
                "files": {"astral.cdb": "b" * 64},
            }
            signed = sign_pack_descriptor(base_desc, kp["private_key"], kp["public_key"])
            self.assertEqual(validate_pack_descriptor(signed), [])

            # Unsigned archive_url is excluded from canonical signing payload.
            signed_with_archive = copy.deepcopy(signed)
            signed_with_archive["archive_url"] = "https://example.invalid/pack.tar.gz"
            self.assertEqual(
                canonical_pack_signing_payload(signed),
                canonical_pack_signing_payload(signed_with_archive),
            )

            # 1. First subscribe pins key via TOFU.
            pins: dict[str, str] = {}
            ok, status, pinned_pub = verify_pack_tofu(signed_with_archive, pins, allow_unsigned=False)
            self.assertTrue(ok)
            self.assertEqual(status, "tofu_pinned_new")
            self.assertEqual(pinned_pub, kp["public_key"])
            pins["alice/astral-deck"] = pinned_pub  # type: ignore[assignment]

            # 2. Valid update signed by same creator key is accepted.
            v2_desc = copy.deepcopy(base_desc)
            v2_desc["pack_version"] = "1.1.0"
            v2_signed = sign_pack_descriptor(v2_desc, kp["private_key"], kp["public_key"])
            ok2, status2, pub2 = verify_pack_tofu(v2_signed, pins, allow_unsigned=False)
            self.assertTrue(ok2)
            self.assertEqual(status2, "verified")
            self.assertEqual(pub2, kp["public_key"])

            # 3. Tampered pack.json is rejected.
            tampered = copy.deepcopy(v2_signed)
            tampered["compat_sha256"] = "c" * 64
            ok_tamper, status_tamper, pub_tamper = verify_pack_tofu(
                tampered, pins, allow_unsigned=False
            )
            self.assertFalse(ok_tamper)
            self.assertEqual(status_tamper, "invalid_signature")
            self.assertIsNone(pub_tamper)

            # 4. Impostor public key claiming same creator/pack is rejected.
            impostor = generate_keypair()
            impostor_signed = sign_pack_descriptor(
                v2_desc, impostor["private_key"], impostor["public_key"]
            )
            ok_imp, status_imp, pub_imp = verify_pack_tofu(
                impostor_signed, pins, allow_unsigned=False
            )
            self.assertFalse(ok_imp)
            self.assertEqual(status_imp, "tofu_key_mismatch")
            self.assertIsNone(pub_imp)

            # 5. Unsigned pack after TOFU pin is rejected.
            ok_unsigned, status_unsigned, _ = verify_pack_tofu(
                v2_desc, pins, allow_unsigned=True
            )
            self.assertFalse(ok_unsigned)
            self.assertEqual(status_unsigned, "missing_signature_for_signed_pack")


if __name__ == "__main__":
    unittest.main()
