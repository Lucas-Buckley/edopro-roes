#!/usr/bin/env python3
"""Dual-client loopback TCP smoke verification for the ROES EDOPro expansion."""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_DECK,
    LOCATION_EXTRA,
    LOCATION_GRAVE,
    LOCATION_HAND,
    LOCATION_MZONE,
    LOCATION_REMOVED,
    LOCATION_SZONE,
    OCG_DUEL_STATUS_AWAITING,
    OCG_DUEL_STATUS_CONTINUE,
    OCG_DUEL_STATUS_END,
    POS_FACEDOWN,
    POS_FACEUP_ATTACK,
    PROMPT_MSGS,
    first_divergence,
)
from tools import install_expansion, validate_deck

ID_NUR = 990400001
ID_APOCALYPSE = 990400002
ID_ESON = 990400003
ID_SHIP = 990400004
ID_OMEN = 990400005

MARAUDING_CAPTAIN = 2460565
ALEXANDRITE = 43096270
BREAKER = 71413901
MST = 5318639
BOOK_OF_MOON = 14087893

TRACKED_LOCATIONS: tuple[tuple[str, int], ...] = (
    ("deck", LOCATION_DECK),
    ("hand", LOCATION_HAND),
    ("mzone", LOCATION_MZONE),
    ("szone", LOCATION_SZONE),
    ("grave", LOCATION_GRAVE),
    ("removed", LOCATION_REMOVED),
    ("extra", LOCATION_EXTRA),
)


class HiddenInfoLeakError(RuntimeError):
    """Raised when a projected client state reveals hidden card identity."""


class ManifestMismatchError(RuntimeError):
    """Raised when client compat_sha256 does not match the host expansion."""


def _is_hidden_to_viewer(loc_id: int, controller: int, position: int, viewer_player: int) -> bool:
    if loc_id == LOCATION_DECK:
        return True
    if controller == viewer_player:
        return False
    if loc_id in (LOCATION_HAND, LOCATION_EXTRA):
        return True
    if (position & POS_FACEDOWN) != 0:
        return True
    return False


def project_state_for_player(
    runner: DuelRunner,
    viewer_player: int,
    turn: int,
    phase: int,
) -> dict[str, Any]:
    """Project live core state strictly from viewer_player's visibility perspective."""
    players: dict[str, Any] = {}
    for controller in (0, 1):
        zones: dict[str, list[dict[str, Any]]] = {}
        for loc_name, loc_id in TRACKED_LOCATIONS:
            raw_cards = runner.query_location(controller, loc_id)
            projected_cards: list[dict[str, Any]] = []
            for seq, card in enumerate(raw_cards):
                pos = int(card.get("position", 0))
                hidden = _is_hidden_to_viewer(loc_id, controller, pos, viewer_player)
                if hidden:
                    projected_cards.append(
                        {
                            "sequence": card.get("sequence", seq),
                            "position": pos & POS_FACEDOWN if (pos & POS_FACEDOWN) else 0,
                            "code": 0,
                            "alias": 0,
                            "hidden": True,
                        }
                    )
                else:
                    projected_cards.append(
                        {
                            "sequence": card.get("sequence", seq),
                            "position": pos,
                            "code": int(card.get("code", 0)),
                            "alias": int(card.get("alias", 0)),
                            "hidden": False,
                            "counters": card.get("counters", {}),
                        }
                    )
            zones[loc_name] = projected_cards
        players[str(controller)] = zones

    return {
        "viewer": viewer_player,
        "turn": turn,
        "phase": phase,
        "players": players,
    }


def canonical_public_digest(runner: DuelRunner, turn: int, phase: int) -> str:
    """Compute a deterministic SHA-256 digest of strictly public board state."""
    public_view = project_state_for_player(runner, viewer_player=-1, turn=turn, phase=phase)
    payload = json.dumps(public_view, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_client_projection(state: dict[str, Any], viewer_player: int) -> dict[str, int]:
    """Verify no hidden card identity leaked in a client-projected state."""
    counts = {
        "hidden_opponent_hand": 0,
        "hidden_facedown_field": 0,
        "hidden_facedown_removed": 0,
        "hidden_deck": 0,
    }
    players = state.get("players", {})
    for ctrl_str, zones in players.items():
        controller = int(ctrl_str)
        for loc_name, loc_id in TRACKED_LOCATIONS:
            for card in zones.get(loc_name, []):
                code = int(card.get("code", 0))
                pos = int(card.get("position", 0))
                must_be_hidden = _is_hidden_to_viewer(loc_id, controller, pos, viewer_player)
                if must_be_hidden:
                    if code != 0 or not card.get("hidden", False):
                        raise HiddenInfoLeakError(
                            f"Leaked hidden card for viewer={viewer_player} at "
                            f"p{controller}.{loc_name}: code={code}, hidden={card.get('hidden')}"
                        )
                    if loc_id == LOCATION_DECK:
                        counts["hidden_deck"] += 1
                    elif loc_id == LOCATION_HAND and controller != viewer_player:
                        counts["hidden_opponent_hand"] += 1
                    elif loc_id == LOCATION_REMOVED and controller != viewer_player:
                        counts["hidden_facedown_removed"] += 1
                    elif controller != viewer_player and (pos & POS_FACEDOWN):
                        counts["hidden_facedown_field"] += 1
    return counts


def _project_prompt_for_player(prompt: dict[str, Any], player: int) -> dict[str, Any]:
    """Send prompt verbatim only to its deciding player."""
    if prompt.get("player", player) != player:
        raise HiddenInfoLeakError("Prompt routed to non-deciding player")
    return prompt


def _order_deck_with_opening(cards: list[int], opening_draw_order: list[int]) -> list[int]:
    """Place desired opening draws on top of the deck using the exact deck multiset."""
    remaining = list(cards)
    for code in opening_draw_order:
        if code not in remaining:
            raise ValueError(f"Deck is missing required card {code}")
        remaining.remove(code)
    # ygopro-core pushes cards onto the top sequentially, so reverse makes index 0 draw first.
    return remaining + list(reversed(opening_draw_order))


def _send_json_line(sock: socket.socket, obj: dict[str, Any]) -> None:
    data = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
    sock.sendall(data)


def _recv_json_line(fobj: Any) -> dict[str, Any]:
    line = fobj.readline()
    if not line:
        raise EOFError("TCP peer closed connection unexpectedly")
    return json.loads(line.decode("utf-8"))


class _ScriptedClientPolicy:
    """Client-side decision logic driven purely by projected prompts over TCP."""

    def __init__(self, player: int) -> None:
        self.player = player
        self.turn = 0
        self.p0_stage = 0
        self.p1_stage = 0
        self.nur_prepared = False
        self.actions_taken: list[str] = []

    def on_state(self, state: dict[str, Any]) -> None:
        self.turn = int(state.get("turn", self.turn))

    def decide(self, prompt: dict[str, Any]) -> str:
        mtype = prompt["msg"]
        if self.player == 0:
            resp = self._decide_p0(mtype, prompt)
        else:
            resp = self._decide_p1(mtype, prompt)
        return resp.hex()

    def _decide_p0(self, mtype: str, msg: dict[str, Any]) -> bytes:
        if mtype == "SELECT_CHAIN":
            self.actions_taken.append("P0:SELECT_CHAIN:pass")
            return DuelRunner.encode_pass_chain()

        if mtype == "SELECT_PLACE":
            self.actions_taken.append("P0:SELECT_PLACE")
            return DuelRunner.encode_select_place_first(msg)

        if mtype == "SELECT_POSITION":
            raise AssertionError(f"Unexpected SELECT_POSITION prompt for P0 (Attack-Position-only lock regression): {msg}")

        if mtype == "SELECT_EFFECTYN":
            code = msg.get("code", 0)
            want = code in (MARAUDING_CAPTAIN, ID_NUR)
            self.actions_taken.append(f"P0:SELECT_EFFECTYN:{code}:{want}")
            return DuelRunner.encode_yesno(want)

        if mtype == "SELECT_YESNO":
            self.actions_taken.append("P0:SELECT_YESNO:False")
            return DuelRunner.encode_yesno(False)

        if mtype == "SELECT_OPTION":
            self.actions_taken.append("P0:SELECT_OPTION:0")
            return DuelRunner.encode_option(0)

        if mtype == "SELECT_CARD":
            cards = msg["cards"]
            if self.p0_stage == 1:
                idx = next(i for i, c in enumerate(cards) if c["code"] == ID_SHIP)
            elif self.p0_stage == 4:
                idx = next((i for i, c in enumerate(cards) if c["code"] == ID_NUR), 0)
            elif self.p0_stage == 5:
                idx = next((i for i, c in enumerate(cards) if c["code"] == MARAUDING_CAPTAIN), 0)
            else:
                idx = 0
            self.actions_taken.append(f"P0:SELECT_CARD:{cards[idx]['code']}")
            return DuelRunner.encode_select_cards([idx])

        if mtype == "SELECT_IDLECMD":
            if self.turn == 1:
                if self.p0_stage == 0:
                    idx = next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN)
                    self.p0_stage = 1
                    self.actions_taken.append("P0:activate_omen")
                    return DuelRunner.encode_idle_activate(idx)
                if self.p0_stage == 1:
                    idx = next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON)
                    self.p0_stage = 2
                    self.actions_taken.append("P0:activate_eson_scale")
                    return DuelRunner.encode_idle_activate(idx)
                if self.p0_stage == 2:
                    idx = next(
                        i
                        for i, a in enumerate(msg["activatable"])
                        if a["code"] == ID_ESON and a["location"] == LOCATION_SZONE
                    )
                    self.p0_stage = 3
                    self.actions_taken.append("P0:eson_to_extra")
                    return DuelRunner.encode_idle_activate(idx)
                if self.p0_stage == 3:
                    idx = next(i for i, s in enumerate(msg["summonable"]) if s["code"] == MARAUDING_CAPTAIN)
                    self.p0_stage = 4
                    self.actions_taken.append("P0:summon_marauding")
                    return DuelRunner.encode_idle_summon(idx)
                if self.p0_stage == 4:
                    idx = next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP)
                    self.p0_stage = 5
                    self.actions_taken.append("P0:activate_ship_seal_facedown")
                    return DuelRunner.encode_idle_activate(idx)
                self.actions_taken.append("P0:end_turn_1")
                return DuelRunner.encode_idle_to_ep()

            if self.turn == 3 and not self.nur_prepared:
                nur_idx = next((i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR), None)
                if nur_idx is not None:
                    self.nur_prepared = True
                    self.actions_taken.append("P0:nur_prepare_ascension")
                    return DuelRunner.encode_idle_activate(nur_idx)
            self.actions_taken.append(f"P0:end_turn_{self.turn}")
            return DuelRunner.encode_idle_to_ep()

        raise RuntimeError(f"Unhandled P0 prompt: {msg}")

    def _decide_p1(self, mtype: str, msg: dict[str, Any]) -> bytes:
        if mtype == "SELECT_CHAIN":
            self.actions_taken.append("P1:SELECT_CHAIN:pass")
            return DuelRunner.encode_pass_chain()

        if mtype == "SELECT_PLACE":
            self.actions_taken.append("P1:SELECT_PLACE")
            return DuelRunner.encode_select_place_first(msg)

        if mtype == "SELECT_YESNO" or mtype == "SELECT_EFFECTYN":
            self.actions_taken.append(f"P1:{mtype}:False")
            return DuelRunner.encode_yesno(False)

        if mtype == "SELECT_IDLECMD":
            if self.turn == 2:
                if self.p1_stage == 0:
                    idx = next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ALEXANDRITE)
                    self.p1_stage = 1
                    self.actions_taken.append("P1:summon_alexandrite")
                    return DuelRunner.encode_idle_summon(idx)
                if self.p1_stage == 1:
                    idx = next(i for i, s in enumerate(msg["ssetable"]) if s["code"] == BOOK_OF_MOON)
                    self.p1_stage = 2
                    self.actions_taken.append("P1:set_book_of_moon_facedown")
                    return DuelRunner.encode_idle_sset(idx)
            self.actions_taken.append(f"P1:end_turn_{self.turn}")
            return DuelRunner.encode_idle_to_ep()

        raise RuntimeError(f"Unhandled P1 prompt: {msg}")


def run_client_process(client_dir: Path, host: str, port: int, player: int, deck_rel: str) -> dict[str, Any]:
    """Independent client process entrypoint over loopback TCP."""
    deck_path = client_dir / deck_rel
    manifest_path = client_dir / "roes-bundle-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    deck_errors = validate_deck.validate_deck(deck_path, ROOT)
    if deck_errors:
        raise ValueError(f"Client {player} deck invalid: {deck_errors}")

    policy = _ScriptedClientPolicy(player)
    state_hashes: list[str] = []
    max_hidden_counts = {
        "hidden_opponent_hand": 0,
        "hidden_facedown_field": 0,
        "hidden_facedown_removed": 0,
        "hidden_deck": 0,
    }

    with socket.create_connection((host, port), timeout=15.0) as sock, sock.makefile("rb") as fobj:
        _send_json_line(
            sock,
            {
                "type": "HELLO",
                "player": player,
                "compat_sha256": manifest["compat_sha256"],
                "deck_name": deck_path.name,
            },
        )
        hello_ack = _recv_json_line(fobj)
        if hello_ack.get("type") == "REJECT":
            return {"player": player, "rejected": True, "reason": hello_ack.get("reason", "")}
        if hello_ack.get("type") != "WELCOME":
            raise RuntimeError(f"Unexpected handshake reply: {hello_ack}")

        while True:
            msg = _recv_json_line(fobj)
            mtype = msg.get("type")
            if mtype == "STATE_UPDATE":
                counts = verify_client_projection(msg["state"], player)
                for k, v in counts.items():
                    max_hidden_counts[k] = max(max_hidden_counts[k], v)
                policy.on_state(msg["state"])
                state_hashes.append(msg["public_digest"])
            elif mtype == "PROMPT":
                resp_hex = policy.decide(msg["prompt"])
                _send_json_line(sock, {"type": "ACTION", "resp_hex": resp_hex})
            elif mtype == "BYE":
                break
            else:
                raise RuntimeError(f"Unexpected server message type: {mtype}")

    return {
        "player": player,
        "rejected": False,
        "state_hashes": state_hashes,
        "actions_taken": policy.actions_taken,
        "hidden_info_checks": max_hidden_counts,
    }


def _build_duel_config(client_a: Path, client_b: Path) -> DuelConfig:
    p0_sections = validate_deck.parse_ydk(client_a / "deck" / "roes_playtest_3omen.ydk")
    p1_sections = validate_deck.parse_ydk(client_b / "deck" / "roes_opponent_benchmark.ydk")

    p0_deck = _order_deck_with_opening(
        p0_sections["main"],
        [ID_OMEN, ID_ESON, MARAUDING_CAPTAIN, ID_NUR, MST],
    )
    p1_deck = _order_deck_with_opening(
        p1_sections["main"],
        [ALEXANDRITE, BOOK_OF_MOON, MARAUDING_CAPTAIN, BREAKER, MST],
    )

    return DuelConfig(
        seed=(3101, 3102, 3103, 3104),
        cdb_paths=[client_a / "expansions" / "roes.cdb", ROOT / "vendor" / "BabelCDB" / "cards.cdb"],
        script_dirs=[
            client_a / "expansions" / "script",
            ROOT / "vendor" / "CardScripts",
            ROOT / "vendor" / "CardScripts" / "official",
            ROOT / "vendor" / "CardScripts" / "unofficial",
        ],
        starting_draw=5,
        draw_per_turn=1,
        pseudo_shuffle=True,
        p0_deck=p0_deck,
        p1_deck=p1_deck,
        p0_extra=p0_sections["extra"],
        p1_extra=p1_sections["extra"],
    )


def run_dual_client_smoke(
    root: Path = ROOT,
    write_trace_path: Path | None = None,
    incompatible_client_b: bool = False,
    tamper_replay_index: int | None = None,
) -> dict[str, Any]:
    """Run an end-to-end dual-client smoke duel across two isolated installed profiles."""
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        client_a = base / "client_a"
        client_b = base / "client_b"
        state_a = install_expansion.install_expansion(client_a, root)
        state_b = install_expansion.install_expansion(client_b, root)

        if state_a["compat_sha256"] != state_b["compat_sha256"]:
            raise ManifestMismatchError("Freshly installed clients do not match compat_sha256")
        host_compat = state_a["compat_sha256"]

        if incompatible_client_b:
            mpath = client_b / "roes-bundle-manifest.json"
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            mdata["compat_sha256"] = "0" * 64
            mpath.write_text(json.dumps(mdata, indent=2) + "\n", encoding="utf-8")

        report_a_path = base / "client_a_report.json"
        report_b_path = base / "client_b_report.json"

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        srv.settimeout(15.0)
        host, port = srv.getsockname()

        cmd_base = [sys.executable, str(Path(__file__).resolve()), "--client"]
        proc_a = subprocess.Popen(
            cmd_base
            + [
                "--client-dir",
                str(client_a),
                "--host",
                host,
                "--port",
                str(port),
                "--player",
                "0",
                "--deck",
                "deck/roes_playtest_3omen.ydk",
                "--report",
                str(report_a_path),
            ]
        )
        proc_b = subprocess.Popen(
            cmd_base
            + [
                "--client-dir",
                str(client_b),
                "--host",
                host,
                "--port",
                str(port),
                "--player",
                "1",
                "--deck",
                "deck/roes_opponent_benchmark.ydk",
                "--report",
                str(report_b_path),
            ]
        )

        peers: dict[int, tuple[socket.socket, Any]] = {}
        try:
            rejected_clients: list[dict[str, Any]] = []
            for _ in range(2):
                conn, _addr = srv.accept()
                conn.settimeout(15.0)
                fobj = conn.makefile("rb")
                hello = _recv_json_line(fobj)
                player = int(hello["player"])
                if hello.get("compat_sha256") != host_compat:
                    reason = (
                        f"compat_sha256 mismatch for player {player}: "
                        f"expected {host_compat[:12]}..., got {hello.get('compat_sha256', '')[:12]}..."
                    )
                    _send_json_line(conn, {"type": "REJECT", "reason": reason})
                    conn.close()
                    rejected_clients.append({"player": player, "reason": reason})
                else:
                    peers[player] = (conn, fobj)

            if rejected_clients:
                for p, (c, _) in peers.items():
                    _send_json_line(c, {"type": "REJECT", "reason": "peer handshake failed"})
                    c.close()
                proc_a.wait(timeout=10)
                proc_b.wait(timeout=10)
                raise ManifestMismatchError(rejected_clients[0]["reason"])

            for player in (0, 1):
                _send_json_line(peers[player][0], {"type": "WELCOME", "player": player})

            cfg = _build_duel_config(client_a, client_b)
            runner = DuelRunner(cfg)
            events: list[dict[str, Any]] = []
            inputs_hex: list[str] = []
            host_digests: list[str] = []
            turn = 0
            phase = 0
            saw_p0_t3_prep = False

            try:
                for _ in range(180):
                    status = runner.lib.roes_duel_process(runner.handle)
                    runner._collect_logs()
                    msgs = runner._read_messages()
                    events.extend(msgs)
                    for m in msgs:
                        if m["msg"] == "NEW_TURN":
                            turn += 1
                        elif m["msg"] == "NEW_PHASE":
                            phase = m["phase"]

                    if saw_p0_t3_prep and any(
                        m["msg"] == "SELECT_IDLECMD" and m["player"] == 0 and turn == 3 for m in msgs
                    ):
                        break

                    if status == OCG_DUEL_STATUS_END:
                        break
                    if status == OCG_DUEL_STATUS_CONTINUE:
                        continue
                    if status != OCG_DUEL_STATUS_AWAITING:
                        continue

                    prompt = next((m for m in reversed(msgs) if m["msg"] in PROMPT_MSGS or m["msg"] == "RETRY"), None)
                    if prompt is None or prompt["msg"] == "RETRY":
                        raise RuntimeError(f"Unexpected engine state during dual-client duel: {msgs}")

                    digest = canonical_public_digest(runner, turn, phase)
                    host_digests.append(digest)
                    for player in (0, 1):
                        proj = project_state_for_player(runner, player, turn, phase)
                        _send_json_line(
                            peers[player][0],
                            {"type": "STATE_UPDATE", "public_digest": digest, "state": proj},
                        )

                    decider = int(prompt["player"])
                    _send_json_line(
                        peers[decider][0],
                        {"type": "PROMPT", "prompt": _project_prompt_for_player(prompt, decider)},
                    )
                    reply = _recv_json_line(peers[decider][1])
                    resp_hex = reply["resp_hex"]
                    if decider == 0 and turn == 3 and prompt["msg"] == "SELECT_IDLECMD":
                        saw_p0_t3_prep = True
                    inputs_hex.append(resp_hex)
                    runner._send_response(bytes.fromhex(resp_hex))
                else:
                    raise TimeoutError("Dual-client smoke duel did not complete cleanly")

                final_digest = canonical_public_digest(runner, turn, phase)
                host_digests.append(final_digest)
                for player in (0, 1):
                    proj = project_state_for_player(runner, player, turn, phase)
                    _send_json_line(
                        peers[player][0],
                        {"type": "STATE_UPDATE", "public_digest": final_digest, "state": proj},
                    )
                    _send_json_line(peers[player][0], {"type": "BYE"})
                proc_a.wait(timeout=10)
                proc_b.wait(timeout=10)
            finally:
                runner.close()
        finally:
            for p, (c, f) in peers.items():
                try:
                    f.close()
                except OSError:
                    pass
                try:
                    c.close()
                except OSError:
                    pass
            srv.close()
            for proc in (proc_a, proc_b):
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

        rc_a = proc_a.returncode
        rc_b = proc_b.returncode
        if rc_a != 0 or rc_b != 0:
            raise RuntimeError(f"Client subprocess failed: rc_a={rc_a}, rc_b={rc_b}")

        rep_a = json.loads(report_a_path.read_text(encoding="utf-8"))
        rep_b = json.loads(report_b_path.read_text(encoding="utf-8"))

        if rep_a["state_hashes"] != host_digests or rep_b["state_hashes"] != host_digests:
            raise AssertionError("Client public state hashes diverged from host")

        # Deterministic replay check from scratch using identical installed assets & inputs_hex.
        replay_inputs = list(inputs_hex)
        if tamper_replay_index is not None:
            replay_inputs[tamper_replay_index] = DuelRunner.encode_idle_to_ep().hex()
        replay_runner = DuelRunner(_build_duel_config(client_a, client_b))
        try:
            # Replay exact replay_inputs step-for-step until inputs are exhausted.
            replay_events: list[dict[str, Any]] = []
            idx = 0
            r_turn = 0
            r_phase = 0
            for _ in range(180):
                st = replay_runner.lib.roes_duel_process(replay_runner.handle)
                replay_runner._collect_logs()
                rmsgs = replay_runner._read_messages()
                replay_events.extend(rmsgs)
                for rm in rmsgs:
                    if rm["msg"] == "NEW_TURN":
                        r_turn += 1
                    elif rm["msg"] == "NEW_PHASE":
                        r_phase = rm["phase"]
                if idx == len(replay_inputs) and r_turn == 3 and any(
                    rm["msg"] == "SELECT_IDLECMD" and rm["player"] == 0 for rm in rmsgs
                ):
                    break
                if st == OCG_DUEL_STATUS_END:
                    break
                if st == OCG_DUEL_STATUS_CONTINUE:
                    continue
                if st == OCG_DUEL_STATUS_AWAITING:
                    rprompt = next((m for m in reversed(rmsgs) if m["msg"] in PROMPT_MSGS or m["msg"] == "RETRY"), None)
                    if rprompt is None or rprompt["msg"] == "RETRY" or idx >= len(replay_inputs):
                        raise RuntimeError("Replay diverged or exhausted inputs")
                    replay_runner._send_response(bytes.fromhex(replay_inputs[idx]))
                    idx += 1

            div = first_divergence(events, replay_events)
            if div is not None:
                raise AssertionError(f"Replay event stream diverged at {div}")
            replay_final_digest = canonical_public_digest(replay_runner, r_turn, r_phase)
            if replay_final_digest != final_digest:
                raise AssertionError(f"Replay final digest {replay_final_digest} != live {final_digest}")
        finally:
            replay_runner.close()

        summary = {
            "compat_sha256": host_compat,
            "turns_executed": turn,
            "total_inputs": len(inputs_hex),
            "synchronized_hash_count": len(host_digests),
            "final_public_digest": final_digest,
            "replay_verified": True,
            "client_a": rep_a,
            "client_b": rep_b,
            "inputs_hex": inputs_hex,
        }
        if write_trace_path is not None:
            write_trace_path.parent.mkdir(parents=True, exist_ok=True)
            write_trace_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dual-client loopback smoke runner")
    parser.add_argument("--client", action="store_true")
    parser.add_argument("--client-dir", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--player", type=int)
    parser.add_argument("--deck", type=str)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--write-trace", type=Path)
    args = parser.parse_args(argv)

    if args.client:
        res = run_client_process(args.client_dir, args.host, args.port, args.player, args.deck)
        if args.report is not None:
            args.report.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        return 0

    summary = run_dual_client_smoke(ROOT, write_trace_path=args.write_trace)
    print(
        json.dumps(
            {
                "compat_sha256": summary["compat_sha256"],
                "turns_executed": summary["turns_executed"],
                "synchronized_hash_count": summary["synchronized_hash_count"],
                "replay_verified": summary["replay_verified"],
                "client_a_actions": summary["client_a"]["actions_taken"],
                "client_b_actions": summary["client_b"]["actions_taken"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
