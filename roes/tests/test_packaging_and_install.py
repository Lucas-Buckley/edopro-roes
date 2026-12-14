"""Tests for expansion packaging, deck validation, and safe macOS install/rollback."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tools import install_expansion, package_expansion, validate_deck

ROOT = Path(__file__).resolve().parent.parent


class TestPackagingAndInstall(unittest.TestCase):
    def test_deterministic_package_and_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            r1 = package_expansion.package_expansion(ROOT, Path(td1))
            r2 = package_expansion.package_expansion(ROOT, Path(td2))
            self.assertEqual(r1["archive_sha256"], r2["archive_sha256"])
            self.assertEqual(r1["compat_sha256"], r2["compat_sha256"])

            arc1 = Path(r1["archive_path"]).read_bytes()
            self.assertEqual(hashlib.sha256(arc1).hexdigest(), r1["archive_sha256"])
            sha_line = Path(r1["sha256_path"]).read_text(encoding="utf-8").strip()
            self.assertTrue(sha_line.startswith(r1["archive_sha256"] + "  "))

    def test_install_status_and_rollback_preserves_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "edopro_client"
            existing_cfg = target / "expansions" / "strings.conf"
            existing_cfg.parent.mkdir(parents=True, exist_ok=True)
            existing_cfg.write_text("# pre-existing strings\n", encoding="utf-8")

            custom_deck = target / "deck" / "user_deck.ydk"
            custom_deck.parent.mkdir(parents=True, exist_ok=True)
            custom_deck.write_text("#main\n89631139\n", encoding="utf-8")

            state = install_expansion.install_expansion(target, ROOT)
            self.assertIn("expansions/strings.conf", state["backed_up_files"])
            self.assertIn("expansions/roes.cdb", state["installed_files"])

            status = install_expansion.check_status(target)
            self.assertTrue(status["installed"])
            self.assertEqual(status["compat_sha256"], state["compat_sha256"])
            self.assertTrue((target / "expansions" / "script" / "c990400001.lua").is_file())
            self.assertTrue((target / "deck" / "roes_playtest_3omen.ydk").is_file())

            rb = install_expansion.rollback_expansion(target)
            self.assertEqual(rb["status"], "rolled_back")
            self.assertEqual(existing_cfg.read_text(encoding="utf-8"), "# pre-existing strings\n")
            self.assertEqual(custom_deck.read_text(encoding="utf-8"), "#main\n89631139\n")
            self.assertFalse((target / "expansions" / "roes.cdb").exists())
            self.assertFalse(install_expansion.check_status(target)["installed"])

    def test_validate_sample_decks_positive_and_negative(self) -> None:
        for deck_name in ("roes_playtest_3omen.ydk", "roes_opponent_benchmark.ydk"):
            errs = validate_deck.validate_deck(ROOT / "data" / "decks" / deck_name, ROOT)
            self.assertEqual(errs, [], f"{deck_name} failed validation: {errs}")

        with tempfile.TemporaryDirectory() as td:
            bad_limit = Path(td) / "bad_limit.ydk"
            # 2 copies of Apocalypse (limit=1) + 38 Alex Dragons = 40 cards
            bad_limit.write_text(
                "#main\n990400002\n990400002\n" + "\n".join(["43096270"] * 38) + "\n",
                encoding="utf-8",
            )
            errs = validate_deck.validate_deck(bad_limit, ROOT)
            self.assertTrue(any("exceeds copy limit 1" in e for e in errs), errs)

            # Too few copies in Extra placed in Main + <40 cards
            bad_size = Path(td) / "bad_size.ydk"
            bad_size.write_text("#main\n84013237\n990400001\n", encoding="utf-8")
            errs2 = validate_deck.validate_deck(bad_size, ROOT)
            self.assertTrue(any("40-60 cards" in e for e in errs2), errs2)
            self.assertTrue(any("Extra Deck monster 84013237" in e for e in errs2), errs2)


if __name__ == "__main__":
    unittest.main()
