from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_DECK,
    LOCATION_HAND,
    first_divergence,
)
from tools import build_cdb, pack_manager, pack_publish, pack_registry

ID_SHIP = 990400004
ID_OMEN = 990400005
ALEXANDRITE_DRAGON = 43096270

ALICE_CREATOR_ID = "friend-alice"
ALICE_PACK_ID = "starlight"
ALICE_SOURCE_URL = "https://example.com/friend-alice/starlight"
ALICE_SETCODE = 0x0E50


def _create_synthetic_friend_pack(base_dir: Path) -> tuple[Path, int, int]:
    """Create a synthetic friend pack with unattributed CDB rows, Lua scripts, and configs."""
    ns = pack_registry.derive_creator_namespace(ALICE_CREATOR_ID)
    alice_spell_id = ns["start"] + 1
    alice_monster_id = ns["start"] + 2

    pack_dir = base_dir / pack_registry.pack_dir_name(ALICE_CREATOR_ID, ALICE_PACK_ID)
    script_dir = pack_dir / "script"
    lflist_dir = pack_dir / "lflists"
    script_dir.mkdir(parents=True, exist_ok=True)
    lflist_dir.mkdir(parents=True, exist_ok=True)

    cdb_path = pack_dir / f"{ALICE_PACK_ID}.cdb"
    conn = sqlite3.connect(cdb_path)
    try:
        conn.execute("PRAGMA journal_mode = DELETE;")
        conn.execute("PRAGMA page_size = 4096;")
        conn.executescript(build_cdb.SCHEMA_SQL)

        empty_strs = ("",) * 16
        # Intentionally omit [Creator: ...] footer so subscribe_pack stamps it automatically.
        conn.execute(
            "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (alice_spell_id, 3, 0, 0, 0x2, 0, 0, 0, 0, 0, 0x200),
        )
        conn.execute(
            "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
            "str9, str10, str11, str12, str13, str14, str15, str16) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                alice_spell_id,
                "Starlight Decree",
                'Add 1 "Starlight" monster from your Deck to your hand.',
                *empty_strs,
            ),
        )

        conn.execute(
            "INSERT INTO datas (id, ot, alias, setcode, type, atk, def, level, race, attribute, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (alice_monster_id, 3, 0, ALICE_SETCODE, 0x21, 1700, 1200, 4, 4, 16, 0),
        )
        conn.execute(
            "INSERT INTO texts (id, name, desc, str1, str2, str3, str4, str5, str6, str7, str8, "
            "str9, str10, str11, str12, str13, str14, str15, str16) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                alice_monster_id,
                "Starlight Herald",
                "A messenger of Starlight.",
                *empty_strs,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    (pack_dir / "strings.conf").write_text(
        f"!setname 0x{ALICE_SETCODE:04x} Starlight\n",
        encoding="utf-8",
    )
    (lflist_dir / f"{ALICE_PACK_ID}.lflist.conf").write_text(
        "\n".join(
            [
                "#[Starlight]",
                "!Starlight",
                f"{alice_spell_id} 3 --Starlight Decree",
                f"{alice_monster_id} 3 --Starlight Herald",
                "",
            ]
        ),
        encoding="utf-8",
    )

    (script_dir / f"c{alice_spell_id}.lua").write_text(
        "\n".join(
            [
                "-- Starlight Decree",
                "local s,id=GetID()",
                "function s.initial_effect(c)",
                "\tlocal e1=Effect.CreateEffect(c)",
                "\te1:SetCategory(CATEGORY_TOHAND+CATEGORY_SEARCH)",
                "\te1:SetType(EFFECT_TYPE_ACTIVATE)",
                "\te1:SetCode(EVENT_FREE_CHAIN)",
                "\te1:SetTarget(s.thtg)",
                "\te1:SetOperation(s.thop)",
                "\tc:RegisterEffect(e1)",
                "end",
                f"s.listed_series={{0x{ALICE_SETCODE:04x}}}",
                "function s.thfilter(c)",
                f"\treturn c:IsSetCard(0x{ALICE_SETCODE:04x}) and c:IsMonster() and c:IsAbleToHand()",
                "end",
                "function s.thtg(e,tp,eg,ep,ev,re,r,rp,chk)",
                "\tif chk==0 then return Duel.IsExistingMatchingCard(s.thfilter,tp,LOCATION_DECK,0,1,nil) end",
                "\tDuel.SetOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK)",
                "end",
                "function s.thop(e,tp,eg,ep,ev,re,r,rp)",
                "\tDuel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)",
                "\tlocal g=Duel.SelectMatchingCard(tp,s.thfilter,tp,LOCATION_DECK,0,1,1,nil)",
                "\tif #g>0 then",
                "\t\tDuel.SendtoHand(g,nil,REASON_EFFECT)",
                "\t\tDuel.ConfirmCards(1-tp,g)",
                "\tend",
                "end",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (script_dir / f"c{alice_monster_id}.lua").write_text(
        "local s,id=GetID()\nfunction s.initial_effect(c) end\n",
        encoding="utf-8",
    )

    return pack_dir, alice_spell_id, alice_monster_id


def _load_profile_paths_from_user_configs(
    profile_dir: Path, vendor_dir: Path
) -> tuple[dict[str, dict], list[Path], list[Path]]:
    """Mirror EDOPro startup loading order from <profile>/config/user_configs.json."""
    user_cfg_path = profile_dir / "config" / "user_configs.json"
    user_cfg = json.loads(user_cfg_path.read_text(encoding="utf-8"))

    repos_by_name: dict[str, dict] = {}
    cdb_paths: list[Path] = []
    script_dirs: list[Path] = []

    for repo in user_cfg.get("repos", []):
        if not isinstance(repo, dict) or not repo.get("should_read", True):
            continue
        repo_name = str(repo.get("repo_name", ""))
        repos_by_name[repo_name] = repo

        repo_root = profile_dir / str(repo["repo_path"])
        data_rel = str(repo.get("data_path") or "")
        data_dir = (repo_root / data_rel) if data_rel else repo_root
        cdb_paths.extend(sorted(data_dir.glob("*.cdb")))

        script_rel = str(repo.get("script_path") or "")
        script_dir = (repo_root / script_rel) if script_rel else repo_root
        if script_dir.is_dir():
            script_dirs.append(script_dir)

    babel_cdb = vendor_dir / "BabelCDB" / "cards.cdb"
    if babel_cdb.is_file():
        cdb_paths.append(babel_cdb)

    card_scripts = vendor_dir / "CardScripts"
    for cand in (card_scripts, card_scripts / "official", card_scripts / "unofficial"):
        if cand.is_dir():
            script_dirs.append(cand)

    return repos_by_name, cdb_paths, script_dirs


def _read_cdb_descs(cdb_path: Path) -> dict[int, str]:
    conn = sqlite3.connect(cdb_path)
    try:
        return dict(conn.execute("SELECT id, desc FROM texts ORDER BY id").fetchall())
    finally:
        conn.close()


def _make_stop_after_p1_turn():
    seen_p1_turn = False

    def _stop(_runner: DuelRunner, msg: dict) -> bool:
        nonlocal seen_p1_turn
        if msg["msg"] == "NEW_TURN" and msg["player"] == 1:
            seen_p1_turn = True
            return False
        return seen_p1_turn and msg["msg"] == "NEW_TURN" and msg["player"] == 0

    return _stop


class TestMultiPackDuel(unittest.TestCase):
    def test_two_creators_packs_coexist_and_resolve_in_real_duel_with_attribution(self) -> None:
        vendor_dir = ROOT / "vendor"

        with tempfile.TemporaryDirectory(prefix="roes-multi-pack-") as tmp_str:
            tmp_root = Path(tmp_str)
            roes_pub_dir = tmp_root / "roes-published"
            alice_src_parent = tmp_root / "alice-src"
            profile_dir = tmp_root / "edopro-profile"
            profile_dir.mkdir(parents=True, exist_ok=True)

            pub_info = pack_publish.publish_pack(ROOT, out_dir=roes_pub_dir)
            alice_pack_dir, alice_spell_id, alice_monster_id = _create_synthetic_friend_pack(
                alice_src_parent
            )

            roes_sub = pack_manager.subscribe_pack(
                profile_dir,
                pub_info["pack_dir"],
                vendor_dir=vendor_dir,
            )
            alice_sub = pack_manager.subscribe_pack(
                profile_dir,
                str(alice_pack_dir),
                creator_id=ALICE_CREATOR_ID,
                pack_id=ALICE_PACK_ID,
                source_url=ALICE_SOURCE_URL,
                vendor_dir=vendor_dir,
            )

            self.assertTrue(roes_sub["ok"])
            self.assertTrue(alice_sub["ok"])
            self.assertEqual(roes_sub["attributed_rows"], 0)
            self.assertEqual(alice_sub["attributed_rows"], 2)

            repos_by_name, cdb_paths, script_dirs = _load_profile_paths_from_user_configs(
                profile_dir, vendor_dir
            )
            self.assertEqual(
                set(repos_by_name.keys()),
                {"lucas-buckley/roes", f"{ALICE_CREATOR_ID}/{ALICE_PACK_ID}"},
            )

            roes_repo = profile_dir / repos_by_name["lucas-buckley/roes"]["repo_path"]
            alice_repo = profile_dir / repos_by_name[f"{ALICE_CREATOR_ID}/{ALICE_PACK_ID}"]["repo_path"]
            staged_roes_cdb = roes_repo / "roes.cdb"
            staged_alice_cdb = alice_repo / f"{ALICE_PACK_ID}.cdb"
            self.assertIn(staged_roes_cdb, cdb_paths)
            self.assertIn(staged_alice_cdb, cdb_paths)

            roes_descs = _read_cdb_descs(staged_roes_cdb)
            self.assertEqual(len(roes_descs), 9)
            for cid, desc in roes_descs.items():
                self.assertIn(
                    "[Creator: lucas-buckley | Pack: roes]",
                    desc,
                    f"Staged ROES card {cid} missing creator line",
                )
                self.assertIn(
                    "https://github.com/Lucas-Buckley/edopro-roes",
                    desc,
                    f"Staged ROES card {cid} missing source URL",
                )

            alice_descs = _read_cdb_descs(staged_alice_cdb)
            self.assertEqual(set(alice_descs.keys()), {alice_spell_id, alice_monster_id})
            for cid, desc in alice_descs.items():
                self.assertIn(
                    f"[Creator: {ALICE_CREATOR_ID} | Pack: {ALICE_PACK_ID}]",
                    desc,
                    f"Staged Starlight card {cid} missing creator line",
                )
                self.assertIn(
                    ALICE_SOURCE_URL,
                    desc,
                    f"Staged Starlight card {cid} missing source URL",
                )

            cfg = DuelConfig(
                seed=(101, 202, 303, 404),
                cdb_paths=cdb_paths,
                script_dirs=script_dirs,
                p0_deck=[ID_SHIP, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON],
                p0_hand=[ID_OMEN],
                p1_deck=[alice_monster_id, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON, ALEXANDRITE_DRAGON],
                p1_hand=[alice_spell_id],
                starting_draw=0,
                draw_per_turn=0,
                pseudo_shuffle=True,
            )

            p0_activated_omen = False
            p1_activated_decree = False
            p0_select_choices: list[list[int]] = []
            p1_select_choices: list[list[int]] = []

            def duel_policy(runner: DuelRunner, msg: dict) -> bytes | None:
                nonlocal p0_activated_omen, p1_activated_decree
                mtype = msg["msg"]
                if mtype == "SELECT_IDLECMD":
                    player = msg["player"]
                    if player == 0 and not p0_activated_omen:
                        for idx, act in enumerate(msg["activatable"]):
                            if act["code"] == ID_OMEN:
                                p0_activated_omen = True
                                return runner.encode_idle_activate(idx)
                    if player == 1 and not p1_activated_decree:
                        for idx, act in enumerate(msg["activatable"]):
                            if act["code"] == alice_spell_id:
                                p1_activated_decree = True
                                return runner.encode_idle_activate(idx)
                    return runner.encode_idle_to_ep()

                if mtype == "SELECT_CARD":
                    player = msg["player"]
                    codes = sorted(c["code"] for c in msg["cards"])
                    if player == 0:
                        p0_select_choices.append(codes)
                        self.assertEqual(codes, [ID_SHIP])
                        return runner.encode_select_cards([0])
                    if player == 1:
                        p1_select_choices.append(codes)
                        self.assertEqual(codes, [alice_monster_id])
                        return runner.encode_select_cards([0])
                return None

            runner = DuelRunner(cfg)
            try:
                trace = runner.run(
                    duel_policy,
                    max_steps=80,
                    stop_when=_make_stop_after_p1_turn(),
                )
                self.assertEqual(runner.logs_errors(), [])
                self.assertTrue(p0_activated_omen)
                self.assertTrue(p1_activated_decree)
                self.assertEqual(p0_select_choices, [[ID_SHIP]])
                self.assertEqual(p1_select_choices, [[alice_monster_id]])

                p0_hand = [c["code"] for c in runner.query_location(0, LOCATION_HAND)]
                p0_deck = [c["code"] for c in runner.query_location(0, LOCATION_DECK)]
                self.assertIn(ID_SHIP, p0_hand)
                self.assertNotIn(ID_SHIP, p0_deck)

                p1_hand = [c["code"] for c in runner.query_location(1, LOCATION_HAND)]
                p1_deck = [c["code"] for c in runner.query_location(1, LOCATION_DECK)]
                self.assertIn(alice_monster_id, p1_hand)
                self.assertNotIn(alice_monster_id, p1_deck)
            finally:
                runner.close()

            replay_runner = DuelRunner(cfg)
            try:
                replay_trace = replay_runner.replay(
                    trace["inputs"],
                    max_steps=80,
                    stop_when=_make_stop_after_p1_turn(),
                )
                self.assertEqual(replay_runner.logs_errors(), [])
                self.assertIsNone(first_divergence(trace["events"], replay_trace["events"]))
                self.assertEqual(replay_trace["events"], trace["events"])
            finally:
                replay_runner.close()


if __name__ == "__main__":
    unittest.main()
