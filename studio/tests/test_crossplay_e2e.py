"""End-to-end Browser <-> Desktop cross-play protocol & live duel verification tests."""

from __future__ import annotations

import json
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from studio.net.room_host import RoomHostManager, encode_room_code, host_room, join_crossplay_room
from studio.net.ws_room_bridge import encode_edopro_frame, extract_edopro_frames
from studio.tests.test_crossplay_ws_bridge import _MockRelayTCPServer, _wait_until

# Native EDOPro protocol constants (gframe/network.h & ocgapi_constants.h)
PRO_VERSION = 0x1354
EDOPRO_CLIENT_VERSION = (41, 0, 11, 0)
SERVER_HANDSHAKE = 4043399681

CTOS_RESPONSE = 0x01
CTOS_UPDATE_DECK = 0x02
CTOS_HAND_RESULT = 0x03
CTOS_TP_RESULT = 0x04
CTOS_PLAYER_INFO = 0x10
CTOS_JOIN_GAME = 0x12
CTOS_SURRENDER = 0x14
CTOS_HS_READY = 0x22
CTOS_HS_START = 0x25

STOC_GAME_MSG = 0x01
STOC_ERROR_MSG = 0x02
STOC_SELECT_HAND = 0x03
STOC_SELECT_TP = 0x04
STOC_HAND_RESULT = 0x05
STOC_TP_RESULT = 0x06
STOC_JOIN_GAME = 0x12
STOC_TYPE_CHANGE = 0x13
STOC_DUEL_START = 0x15
STOC_DUEL_END = 0x16
STOC_HS_PLAYER_ENTER = 0x20
STOC_HS_PLAYER_CHANGE = 0x21

MSG_START = 4
MSG_WIN = 5
MSG_SELECT_IDLECMD = 11
MSG_NEW_TURN = 40
MSG_NEW_PHASE = 41
MSG_DRAW = 90

_HOST_INFO_STRUCT = struct.Struct("<IBBBBB3xIBBHII4BiiiII7H2x")
_CTOS_JOIN_GAME_STRUCT = struct.Struct("<H2sI40s4B")


def _encode_utf16_fixed(text: str, code_units: int = 20) -> bytes:
    buf = bytearray(code_units * 2)
    encoded = text[: max(0, code_units - 1)].encode("utf-16-le")
    buf[: len(encoded)] = encoded
    return bytes(buf)


def _decode_utf16_fixed(data: bytes) -> str:
    usable = len(data) - (len(data) % 2)
    text = data[:usable].decode("utf-16-le", errors="replace")
    nul = text.find("\x00")
    return text[:nul] if nul >= 0 else text


def _encode_ctos_player_info(name: str) -> bytes:
    return encode_edopro_frame(bytes([CTOS_PLAYER_INFO]) + _encode_utf16_fixed(name, 20))


def _encode_ctos_join_game(
    version: int = PRO_VERSION,
    game_id: int = 0,
    password: str = "",
    client_version: tuple[int, int, int, int] = EDOPRO_CLIENT_VERSION,
) -> bytes:
    payload = _CTOS_JOIN_GAME_STRUCT.pack(
        version & 0xFFFF,
        b"\x00\x00",
        game_id & 0xFFFFFFFF,
        _encode_utf16_fixed(password, 20),
        *(v & 0xFF for v in client_version),
    )
    return encode_edopro_frame(bytes([CTOS_JOIN_GAME]) + payload)


def _encode_ctos_update_deck(main: list[int], extra: list[int], side: list[int]) -> bytes:
    mainc = len(main) + len(extra)
    sidec = len(side)
    header = struct.pack("<II", mainc, sidec)
    cards = struct.pack(f"<{mainc + sidec}I", *main, *extra, *side) if (mainc + sidec) else b""
    return encode_edopro_frame(bytes([CTOS_UPDATE_DECK]) + header + cards)


def _encode_ctos_simple(proto: int, payload: bytes = b"") -> bytes:
    return encode_edopro_frame(bytes([proto]) + payload)


def _encode_stoc_join_game(
    *,
    start_lp: int = 8000,
    start_hand: int = 5,
    draw_count: int = 1,
    duel_rule: int = 5,
    duel_flag_low: int = 0x2E800,
) -> bytes:
    payload = _HOST_INFO_STRUCT.pack(
        0,  # lflist
        2,  # rule
        0,  # mode (MODE_SINGLE)
        duel_rule,
        0,  # no_check_deck_content
        0,  # no_shuffle_deck
        start_lp,
        start_hand,
        draw_count,
        0,  # time_limit
        0,  # duel_flag_high
        SERVER_HANDSHAKE,
        *EDOPRO_CLIENT_VERSION,
        1,  # team1
        1,  # team2
        1,  # best_of
        duel_flag_low,
        0,  # forbiddentypes
        0,  # extra_rules
        40,  # main min
        60,  # main max
        0,  # extra min
        15,  # extra max
        0,  # side min
        15,  # side max
    )
    return encode_edopro_frame(bytes([STOC_JOIN_GAME]) + payload)


def _encode_stoc_type_change(self_type: int, is_host: bool = False) -> bytes:
    raw = (self_type & 0x0F) | (0x10 if is_host else 0x00)
    return encode_edopro_frame(bytes([STOC_TYPE_CHANGE, raw]))


def _encode_stoc_hs_player_enter(name: str, pos: int) -> bytes:
    payload = _encode_utf16_fixed(name, 20) + bytes([pos & 0xFF, 0])
    return encode_edopro_frame(bytes([STOC_HS_PLAYER_ENTER]) + payload)


def _decode_host_info(payload: bytes) -> dict[str, Any]:
    fields = _HOST_INFO_STRUCT.unpack_from(payload, 0)
    return {
        "lflist": fields[0],
        "rule": fields[1],
        "mode": fields[2],
        "duel_rule": fields[3],
        "no_check_deck_content": bool(fields[4]),
        "no_shuffle_deck": bool(fields[5]),
        "start_lp": fields[6],
        "start_hand": fields[7],
        "draw_count": fields[8],
        "handshake": fields[11],
        "version": (fields[12], fields[13], fields[14], fields[15]),
        "duel_flag_low": fields[19],
    }


def _decode_ctos_join_game(payload: bytes) -> dict[str, Any]:
    ver, _pad, game_id, raw_pass, c_maj, c_min, o_maj, o_min = _CTOS_JOIN_GAME_STRUCT.unpack_from(
        payload, 0
    )
    return {
        "version": ver,
        "game_id": game_id,
        "pass": _decode_utf16_fixed(raw_pass),
        "version2": (c_maj, c_min, o_maj, o_min),
    }


def _decode_ctos_update_deck(payload: bytes) -> dict[str, Any]:
    mainc, sidec = struct.unpack_from("<II", payload, 0)
    codes = list(struct.unpack_from(f"<{mainc + sidec}I", payload, 8)) if (mainc + sidec) else []
    return {
        "mainc": mainc,
        "sidec": sidec,
        "main_and_extra": codes[:mainc],
        "side": codes[mainc:],
    }


class _TcpEdoproPacketReader:
    """Incremental TCP stream reader for framed EDOPro packets."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._buf = bytearray()
        self._queue: list[tuple[int, bytes]] = []

    def next_packet(self, timeout: float = 5.0) -> tuple[int, bytes]:
        deadline = time.monotonic() + timeout
        while not self._queue:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for EDOPro TCP packet")
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(16384)
            if not chunk:
                raise EOFError("EDOPro TCP socket closed")
            self._buf.extend(chunk)
            frames, rem = extract_edopro_frames(self._buf)
            self._buf = bytearray(rem)
            for frame in frames:
                if len(frame) >= 3:
                    self._queue.append((frame[2], frame[3:]))
        return self._queue.pop(0)

    def read_until(
        self,
        predicate: Any,
        *,
        timeout: float = 8.0,
    ) -> list[tuple[int, bytes]]:
        collected: list[tuple[int, bytes]] = []
        deadline = time.monotonic() + timeout
        while not predicate(collected):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                protos = [hex(p) for p, _ in collected]
                raise TimeoutError(f"Timed out waiting for expected packets; seen={protos}")
            collected.append(self.next_packet(timeout=remaining))
        return collected


class _MockDesktopDuelServer:
    """Simulated Desktop EDOPro NetServer handling lobby join, deck update, and duel start."""

    def __init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(4)
        self.port = int(self._listener.getsockname()[1])

        self.connected_event = threading.Event()
        self.client_sock: socket.socket | None = None
        self.received_packets: list[tuple[int, bytes]] = []
        self.player_names: list[str] = []
        self.join_requests: list[dict[str, Any]] = []
        self.deck_updates: list[dict[str, Any]] = []

        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._listener.accept()
            except OSError:
                break
            self.client_sock = conn
            self.connected_event.set()
            buf = bytearray()
            try:
                while not self._stop.is_set():
                    chunk = conn.recv(16384)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    frames, rem = extract_edopro_frames(buf)
                    buf = bytearray(rem)
                    for frame in frames:
                        if len(frame) < 3:
                            continue
                        proto = frame[2]
                        payload = frame[3:]
                        with self._lock:
                            self.received_packets.append((proto, payload))
                            if proto == CTOS_PLAYER_INFO:
                                self.player_names.append(_decode_utf16_fixed(payload[:40]))
                            elif proto == CTOS_JOIN_GAME:
                                self.join_requests.append(_decode_ctos_join_game(payload))
                            elif proto == CTOS_UPDATE_DECK:
                                self.deck_updates.append(_decode_ctos_update_deck(payload))

                        if proto == CTOS_JOIN_GAME:
                            guest_name = self.player_names[-1] if self.player_names else "Guest"
                            conn.sendall(
                                _encode_stoc_join_game(start_lp=8000, start_hand=5, draw_count=1)
                                + _encode_stoc_type_change(1, is_host=False)
                                + _encode_stoc_hs_player_enter("DesktopHost", 0)
                                + _encode_stoc_hs_player_enter(guest_name, 1)
                            )
                        elif proto == CTOS_UPDATE_DECK:
                            conn.sendall(encode_edopro_frame(bytes([STOC_DUEL_START])))
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def close(self) -> None:
        self._stop.set()
        for sock in (self._listener, self.client_sock):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)


_BROWSER_HOST_NODE_SCRIPT = r"""
import fs from "node:fs";
import path from "node:path";

import {
  PLAYERCHANGE_READY,
  STOC_CREATE_GAME,
  STOC_DUEL_END,
  STOC_GAME_MSG,
  STOC_HS_PLAYER_CHANGE,
  STOC_SELECT_HAND,
  createDefaultHostInfo,
  decodeStocPacket,
  encodeCtosCreateGame,
  encodeCtosHandResult,
  encodeCtosHsReady,
  encodeCtosHsStart,
  encodeCtosPlayerInfo,
  encodeCtosUpdateDeck,
} from "./studio/web/src/duel/edoproProtocol.ts";
import { DUEL_MODE_MR5, MSG_WIN } from "./studio/web/src/duel/ocgMessages.ts";
import { BridgeWasmRoomHost, CrossPlayRoomClient } from "./studio/web/src/duel/roomTransport.ts";
import { WasmDuelHost } from "./studio/web/src/duel/wasmDuelHost.ts";

const wsUrl = process.env.HOST_WS_URL;
const repoRoot = process.env.REPO_ROOT;
if (!wsUrl || !repoRoot) {
  throw new Error("Missing HOST_WS_URL or REPO_ROOT");
}

const wasmMjsPath = path.join(repoRoot, "studio/web/public/runtime/ocgcore.mjs");
const luaZipPath = path.join(repoRoot, "studio/web/public/assets/official/lua-core.zip");

const wasmHost = await WasmDuelHost.create({
  wasmUrl: new URL(wasmMjsPath, "file:///").href,
  seed: 0x111111222222n,
  strictVersionCheck: false,
});

let hostClient = null;
let bridge = null;

try {
  await wasmHost.registerLuaCoreZip(fs.readFileSync(luaZipPath));
  wasmHost.registerCards([
    {
      code: 46986414, // Dark Magician
      alias: 0,
      setcode: 4258,
      type: 17,
      atk: 2500,
      def: 2100,
      level: 7,
      lscale: 0,
      rscale: 0,
      race: 2,
      attribute: 32,
    },
    {
      code: 2460565, // Marauding Captain
      alias: 0,
      setcode: 0,
      type: 33,
      atk: 1200,
      def: 400,
      level: 3,
      lscale: 0,
      rscale: 0,
      race: 1,
      attribute: 1,
    },
  ]);

  hostClient = new CrossPlayRoomClient({
    role: "host",
    webSocketUrl: wsUrl,
  });
  await hostClient.connect();
  await hostClient.waitForWelcome();

  let createdGame = false;
  let startedDuel = false;
  let sentRps = false;
  let sawWin = false;
  let resolveDuelEnd;
  const duelEndPromise = new Promise((resolve) => {
    resolveDuelEnd = resolve;
  });

  bridge = new BridgeWasmRoomHost({
    duelHost: wasmHost,
    roomClient: hostClient,
    localPeerId: "local-host",
    remotePeerId: "remote-guest",
    onLocalPacket: (pkt) => {
      const decoded = decodeStocPacket(pkt.proto, pkt.payload);
      if (decoded.proto === STOC_CREATE_GAME) {
        createdGame = true;
      } else if (
        decoded.proto === STOC_HS_PLAYER_CHANGE &&
        decoded.pos === 1 &&
        decoded.state === PLAYERCHANGE_READY &&
        !startedDuel
      ) {
        startedDuel = true;
        bridge.sendLocalPacket(encodeCtosHsStart());
      } else if (decoded.proto === STOC_SELECT_HAND && !sentRps) {
        sentRps = true;
        // Host chooses Paper (2); Desktop Guest chooses Scissors (3) to win RPS.
        bridge.sendLocalPacket(encodeCtosHandResult(2));
      } else if (decoded.proto === STOC_GAME_MSG && decoded.data[0] === MSG_WIN) {
        sawWin = true;
      } else if (decoded.proto === STOC_DUEL_END) {
        resolveDuelEnd();
      }
    },
  });

  const hostDeck = {
    main: Array.from({ length: 40 }, (_, i) => (i % 2 === 0 ? 46986414 : 2460565)),
    extra: [],
    side: [46986414, 2460565],
  };

  bridge.sendLocalPacket(encodeCtosPlayerInfo("BrowserHost"));
  bridge.sendLocalPacket(
    encodeCtosCreateGame({
      info: createDefaultHostInfo({
        noCheckDeckContent: false,
        noShuffleDeck: true,
        startLp: 8000,
        startHand: 5,
        drawCount: 1,
        duelFlagLow: DUEL_MODE_MR5,
      }),
      name: "Browser Host E2E",
      pass: "",
      notes: "",
    })
  );
  if (!createdGame) {
    throw new Error("Expected STOC_CREATE_GAME from WasmDuelHost");
  }
  bridge.sendLocalPacket(encodeCtosUpdateDeck(hostDeck));
  bridge.sendLocalPacket(encodeCtosHsReady());

  console.log(JSON.stringify({ event: "host_ready" }));

  const timeout = setTimeout(() => {
    console.error("Timed out waiting for Browser Host duel completion");
    process.exit(1);
  }, 15000);
  await duelEndPromise;
  clearTimeout(timeout);

  if (!sawWin) {
    throw new Error("Expected MSG_WIN before STOC_DUEL_END");
  }
  console.log(JSON.stringify({ event: "host_done", sawWin }));
} finally {
  if (bridge) {
    bridge.stop(true);
  } else if (hostClient) {
    hostClient.close();
  }
  wasmHost.dispose();
}
"""

_BROWSER_GUEST_NODE_SCRIPT = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  STOC_DUEL_START,
  STOC_HS_PLAYER_ENTER,
  STOC_JOIN_GAME,
  STOC_TYPE_CHANGE,
  decodeStocPacket,
  encodeCtosJoinGame,
  encodeCtosPlayerInfo,
  encodeCtosUpdateDeck,
} from "./studio/web/src/duel/edoproProtocol.ts";
import {
  buildLocalDeckManifests,
  createPackManifestMessage,
  signCustomPackManifest,
} from "./studio/web/src/duel/matchPackHandshake.ts";
import { CrossPlayRoomClient, parseRoomInviteInput } from "./studio/web/src/duel/roomTransport.ts";

const roomCode = process.env.ROOM_CODE;
const repoRoot = process.env.REPO_ROOT;
if (!roomCode || !repoRoot) {
  throw new Error("Missing ROOM_CODE or REPO_ROOT");
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function waitFor(predicate, timeoutMs = 8000, label = "condition") {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = predicate();
    if (val) return val;
    await sleep(10);
  }
  throw new Error(`Timed out waiting for ${label}`);
}

const invite = parseRoomInviteInput(roomCode);
assert.ok(invite.roomId, "invite.roomId should be set");
assert.ok(invite.webSocketUrl, "invite.webSocketUrl should be set");
assert.equal(invite.roomName, "Desktop Host E2E");

const packets = [];
const controls = [];
const client = new CrossPlayRoomClient({
  role: "guest",
  webSocketUrl: invite.webSocketUrl,
  onPacket: (pkt) => {
    packets.push(decodeStocPacket(pkt.proto, pkt.payload));
  },
  onControlMessage: (msg) => {
    controls.push(msg);
  },
});

try {
  await client.connect();
  const welcome = await client.waitForWelcome();
  assert.equal(welcome.role, "guest");
  assert.equal(welcome.hostConnected, true);

  // Build and send signed pack_manifest using matchPackHandshake.ts
  const roesManifest = JSON.parse(
    fs.readFileSync(path.join(repoRoot, "roes/data/roes_manifest.json"), "utf8")
  );
  const scriptsDir = path.join(repoRoot, "roes/scripts");
  const scripts = {};
  for (const entry of fs.readdirSync(scriptsDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".lua")) {
      scripts[entry.name] = fs.readFileSync(path.join(scriptsDir, entry.name), "utf8");
    }
  }
  const keyPair = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  const pubHex = Buffer.from(await crypto.subtle.exportKey("raw", keyPair.publicKey)).toString("hex");
  const packDeck = {
    main: [990400001, 46986414, 2460565],
    extra: [],
    side: [46986414],
  };
  const manifests = await buildLocalDeckManifests(
    packDeck,
    [
      {
        creator_id: "lucas-buckley",
        creator_anchor: "github:424242",
        creator_handle: "Lucas-Buckley",
        pack_id: "roes",
        display_name: "Rocks of the Eternal Shore",
        pack_version: "1.0.0",
        source_url: "https://github.com/Lucas-Buckley/edopro-roes/releases/download/v1.0.0/pack.json",
        public_key: pubHex,
        cards: roesManifest.cards,
        scripts,
      },
    ],
    {
      signManifest: async (unsigned) => {
        const signed = await signCustomPackManifest(unsigned, keyPair.privateKey, pubHex);
        return signed.signature;
      },
    }
  );
  assert.equal(manifests.length, 1);

  client.sendControl(createPackManifestMessage(manifests, "e2e_match_02"));
  const ack = await waitFor(
    () => controls.find((m) => m.type === "pack_trust_ack"),
    8000,
    "pack_trust_ack from DesktopWsHostBridge"
  );
  assert.equal(ack.accepted, true);
  assert.equal(ack.matchId, "e2e_match_02");

  // Send CTOS_PLAYER_INFO + CTOS_JOIN_GAME -> wait for STOC_JOIN_GAME + lobby packets
  client.sendBinary(encodeCtosPlayerInfo("BrowserGuestE2E"));
  client.sendBinary(encodeCtosJoinGame({ gameId: 0, pass: "" }));

  await waitFor(
    () =>
      packets.some((p) => p.proto === STOC_JOIN_GAME) &&
      packets.some((p) => p.proto === STOC_TYPE_CHANGE) &&
      packets.some((p) => p.proto === STOC_HS_PLAYER_ENTER && p.name === "BrowserGuestE2E"),
    8000,
    "STOC_JOIN_GAME + STOC_TYPE_CHANGE + STOC_HS_PLAYER_ENTER"
  );

  const joinPkt = packets.find((p) => p.proto === STOC_JOIN_GAME);
  assert.equal(joinPkt.info.startLp, 8000);
  assert.equal(joinPkt.info.duelRule, 5);

  // Send CTOS_UPDATE_DECK -> wait for STOC_DUEL_START from simulated Desktop TCP server
  client.sendBinary(encodeCtosUpdateDeck({ main: [46986414, 2460565], extra: [], side: [46986414] }));
  await waitFor(
    () => packets.some((p) => p.proto === STOC_DUEL_START),
    8000,
    "STOC_DUEL_START"
  );

  console.log(
    JSON.stringify({
      ok: true,
      roomId: invite.roomId,
      receivedProtos: packets.map((p) => p.proto),
      ackMatchId: ack.matchId,
    })
  );
} finally {
  client.close();
}
"""


class TestCrossplayE2E(unittest.TestCase):
    """End-to-end Browser <-> Desktop cross-play tests driving real Node + WASM + Python bridges."""

    def _start_relay(self) -> _MockRelayTCPServer:
        relay = _MockRelayTCPServer(("127.0.0.1", 0))
        thread = threading.Thread(target=relay.serve_forever, daemon=True)
        thread.start()

        def _stop_relay() -> None:
            relay.shutdown()
            relay.server_close()
            thread.join(timeout=3.0)

        self.addCleanup(_stop_relay)
        return relay

    def _spawn_node(self, script: str, *, env_overrides: dict[str, str]) -> subprocess.Popen[str]:
        node_bin = shutil.which("node")
        if not node_bin:
            self.fail("node binary is required for cross-play E2E tests")
        env = os.environ.copy()
        env["REPO_ROOT"] = _REPO_ROOT
        env.update(env_overrides)
        proc = subprocess.Popen(
            [node_bin, "--input-type=module", "-e", script],
            cwd=_REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._cleanup_process, proc)
        return proc

    @staticmethod
    def _cleanup_process(proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    @staticmethod
    def _read_json_line(proc: subprocess.Popen[str], timeout: float = 15.0) -> dict[str, Any]:
        assert proc.stdout is not None
        result: list[str] = []
        err_holder: list[BaseException] = []

        def _reader() -> None:
            try:
                assert proc.stdout is not None
                line = proc.stdout.readline()
                result.append(line)
            except BaseException as exc:
                err_holder.append(exc)

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=timeout)
        if t.is_alive():
            raise TimeoutError("Timed out reading stdout JSON line from Node process")
        if err_holder:
            raise err_holder[0]
        raw = result[0].strip() if result else ""
        if not raw:
            stderr_out = proc.stderr.read() if proc.stderr else ""
            raise AssertionError(
                f"Node process exited early (rc={proc.poll()}) without stdout line. stderr={stderr_out!r}"
            )
        return json.loads(raw)

    def test_1_browser_host_wasm_to_desktop_guest_tcp_duel(self) -> None:
        relay = self._start_relay()
        room_id = "e2e_browser_host_01"
        relay_port = int(relay.server_address[1])
        host_ws_url = f"ws://127.0.0.1:{relay_port}/room/{room_id}/ws?role=host"

        room_code = encode_room_code(
            {
                "host": "127.0.0.1",
                "port": 7911,
                "room_name": "Browser Host E2E",
                "room_password": "",
                "host_creator_id": "browser-host",
                "host_display_name": "BrowserHost",
                "transport_hint": "web_relay",
                "required_packs": [],
                "web_relay": {
                    "relay_url": relay.base_url,
                    "room_id": room_id,
                },
            }
        )

        # Launch real Node Browser Host (BridgeWasmRoomHost + ocgcore.wasm + lua-core.zip)
        node_proc = self._spawn_node(
            _BROWSER_HOST_NODE_SCRIPT,
            env_overrides={"HOST_WS_URL": host_ws_url},
        )
        ready_msg = self._read_json_line(node_proc, timeout=15.0)
        self.assertEqual(ready_msg, {"event": "host_ready"})

        # Start Python DesktopWsGuestBridge via room_host.join_crossplay_room(room_code)
        joined = join_crossplay_room(room_code)
        guest_bridge = joined["bridge"]
        self.addCleanup(guest_bridge.stop)
        self.assertTrue(joined["ok"])
        self.assertGreater(joined["port"], 0)

        # Connect simulated Desktop EDOPro TCP client to 127.0.0.1:<local_port>
        with socket.create_connection(("127.0.0.1", joined["port"]), timeout=5.0) as tcp_sock:
            reader = _TcpEdoproPacketReader(tcp_sock)

            # 1) CTOS_PLAYER_INFO + CTOS_JOIN_GAME -> STOC_JOIN_GAME + STOC_TYPE_CHANGE + STOC_HS_PLAYER_ENTER
            tcp_sock.sendall(_encode_ctos_player_info("DesktopPlayer") + _encode_ctos_join_game())
            lobby_pkts = reader.read_until(
                lambda pkts: (
                    any(p == STOC_JOIN_GAME for p, _ in pkts)
                    and any(p == STOC_TYPE_CHANGE for p, _ in pkts)
                    and len([1 for p, _ in pkts if p == STOC_HS_PLAYER_ENTER]) >= 2
                ),
                timeout=8.0,
            )

            join_payload = next(pl for p, pl in lobby_pkts if p == STOC_JOIN_GAME)
            host_info = _decode_host_info(join_payload)
            self.assertEqual(host_info["start_lp"], 8000)
            self.assertEqual(host_info["start_hand"], 5)
            self.assertEqual(host_info["draw_count"], 1)
            self.assertEqual(host_info["duel_rule"], 5)
            self.assertEqual(host_info["handshake"], SERVER_HANDSHAKE)

            type_payload = next(pl for p, pl in lobby_pkts if p == STOC_TYPE_CHANGE)
            self.assertEqual(type_payload[0] & 0x0F, 1)
            self.assertEqual((type_payload[0] >> 4) & 0x0F, 0)

            entered = [
                (_decode_utf16_fixed(pl[:40]), pl[40])
                for p, pl in lobby_pkts
                if p == STOC_HS_PLAYER_ENTER
            ]
            self.assertIn(("BrowserHost", 0), entered)
            self.assertIn(("DesktopPlayer", 1), entered)

            # 2) CTOS_UPDATE_DECK (40 main + 2 side) + CTOS_HS_READY
            main_deck = [46986414 if i % 2 == 0 else 2460565 for i in range(40)]
            side_deck = [46986414, 2460565]
            tcp_sock.sendall(
                _encode_ctos_update_deck(main_deck, [], side_deck)
                + _encode_ctos_simple(CTOS_HS_READY)
            )

            # 3) Browser Host sends CTOS_HS_START -> verify STOC_DUEL_START + STOC_SELECT_HAND
            pre_rps_pkts = reader.read_until(
                lambda pkts: (
                    any(p == STOC_DUEL_START for p, _ in pkts)
                    and any(p == STOC_SELECT_HAND for p, _ in pkts)
                ),
                timeout=8.0,
            )
            self.assertTrue(any(p == STOC_DUEL_START for p, _ in pre_rps_pkts))
            self.assertTrue(any(p == STOC_SELECT_HAND for p, _ in pre_rps_pkts))

            # 4) Send CTOS_HAND_RESULT(3=Scissors vs Host Paper=2) -> STOC_SELECT_TP
            tcp_sock.sendall(_encode_ctos_simple(CTOS_HAND_RESULT, bytes([3])))
            tp_pkts = reader.read_until(
                lambda pkts: any(p == STOC_SELECT_TP for p, _ in pkts),
                timeout=8.0,
            )
            self.assertTrue(any(p == STOC_HAND_RESULT for p, _ in tp_pkts))
            self.assertTrue(any(p == STOC_SELECT_TP for p, _ in tp_pkts))

            # 5) Send CTOS_TP_RESULT(1=go first) -> STOC_GAME_MSG(MSG_DRAW, MSG_NEW_TURN, MSG_SELECT_IDLECMD)
            tcp_sock.sendall(_encode_ctos_simple(CTOS_TP_RESULT, bytes([1])))
            duel_pkts = reader.read_until(
                lambda pkts: (
                    any(p == STOC_GAME_MSG and len(pl) > 0 and pl[0] == MSG_DRAW for p, pl in pkts)
                    and any(
                        p == STOC_GAME_MSG and len(pl) > 0 and pl[0] == MSG_NEW_TURN
                        for p, pl in pkts
                    )
                    and any(
                        p == STOC_GAME_MSG and len(pl) > 0 and pl[0] == MSG_SELECT_IDLECMD
                        for p, pl in pkts
                    )
                ),
                timeout=8.0,
            )
            game_msg_ids = [pl[0] for p, pl in duel_pkts if p == STOC_GAME_MSG and len(pl) > 0]
            self.assertIn(MSG_START, game_msg_ids)
            self.assertIn(MSG_DRAW, game_msg_ids)
            self.assertIn(MSG_NEW_TURN, game_msg_ids)
            self.assertIn(MSG_SELECT_IDLECMD, game_msg_ids)

            # 6) Send CTOS_SURRENDER -> verify STOC_GAME_MSG(MSG_WIN) + STOC_DUEL_END
            tcp_sock.sendall(_encode_ctos_simple(CTOS_SURRENDER))
            end_pkts = reader.read_until(
                lambda pkts: (
                    any(p == STOC_GAME_MSG and len(pl) > 0 and pl[0] == MSG_WIN for p, pl in pkts)
                    and any(p == STOC_DUEL_END for p, _ in pkts)
                ),
                timeout=8.0,
            )
            win_payload = next(
                pl for p, pl in end_pkts if p == STOC_GAME_MSG and len(pl) > 0 and pl[0] == MSG_WIN
            )
            self.assertEqual(win_payload[1], 1)  # Desktop Guest (seat 0 after swap) surrendered -> Host (1) wins
            self.assertTrue(any(p == STOC_DUEL_END for p, _ in end_pkts))

        stdout_data, stderr_data = node_proc.communicate(timeout=10.0)
        self.assertEqual(
            node_proc.returncode,
            0,
            f"Browser Host Node process failed (rc={node_proc.returncode}): stderr={stderr_data}",
        )
        done_msg = json.loads(stdout_data.strip().splitlines()[-1])
        self.assertEqual(done_msg, {"event": "host_done", "sawWin": True})

    def test_2_desktop_host_tcp_mock_to_browser_guest_handshake_and_packets(self) -> None:
        relay = self._start_relay()
        net_server = _MockDesktopDuelServer()
        self.addCleanup(net_server.close)

        host_control_msgs: queue.Queue[dict[str, Any]] = queue.Queue()
        hosted = host_room(
            port=net_server.port,
            room_name="Desktop Host E2E",
            try_upnp=False,
            use_p2p_tunnel=False,
            use_web_relay=True,
            web_relay_url=relay.base_url,
            on_control_message=host_control_msgs.put,
        )
        mgr: RoomHostManager = hosted["manager"]
        self.addCleanup(mgr.stop)

        self.assertTrue(hosted["active"])
        self.assertEqual(hosted["web_crossplay"]["status"], "connected")
        ws_host_bridge = hosted["ws_host_bridge"]
        self.assertIsNotNone(ws_host_bridge)
        assert ws_host_bridge is not None

        # Wait for host room_welcome
        self.assertTrue(_wait_until(lambda: not host_control_msgs.empty(), timeout=5.0))
        welcome = host_control_msgs.get_nowait()
        self.assertEqual(welcome["type"], "room_welcome")

        room_code: str = hosted["room_code"]
        self.assertTrue(room_code.startswith("EDOPRO-ROOM-"))

        # Launch Node Browser Guest parsing room_code via parseRoomInviteInput + CrossPlayRoomClient
        node_proc = self._spawn_node(
            _BROWSER_GUEST_NODE_SCRIPT,
            env_overrides={"ROOM_CODE": room_code},
        )

        # Wait for pack_manifest arriving at DesktopWsHostBridge on_control_message
        manifest_msg: dict[str, Any] | None = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                candidate = host_control_msgs.get(timeout=0.1)
            except queue.Empty:
                if node_proc.poll() is not None:
                    break
                continue
            if candidate.get("type") == "pack_manifest":
                manifest_msg = candidate
                break

        self.assertIsNotNone(manifest_msg, "Expected pack_manifest control message on DesktopWsHostBridge")
        assert manifest_msg is not None
        self.assertEqual(manifest_msg["fromRole"], "guest")
        self.assertEqual(manifest_msg["matchId"], "e2e_match_02")
        self.assertEqual(len(manifest_msg["manifests"]), 1)
        self.assertEqual(manifest_msg["manifests"][0]["packId"], "roes")
        self.assertEqual(manifest_msg["manifests"][0]["signature"]["alg"], "ed25519")

        # Send pack_trust_ack back to Browser Guest over DesktopWsHostBridge
        ws_host_bridge.send_control(
            {
                "type": "pack_trust_ack",
                "matchId": "e2e_match_02",
                "accepted": True,
                "trustedCreators": ["lucas-buckley"],
                "stagedPackKeys": ["lucas-buckley/roes"],
            }
        )

        # Wait for Browser Guest to finish lobby + deck exchange + receive STOC_DUEL_START
        stdout_data, stderr_data = node_proc.communicate(timeout=15.0)
        self.assertEqual(
            node_proc.returncode,
            0,
            f"Browser Guest Node process failed (rc={node_proc.returncode}): stderr={stderr_data}",
        )
        guest_summary = json.loads(stdout_data.strip().splitlines()[-1])
        self.assertTrue(guest_summary["ok"])
        self.assertEqual(guest_summary["ackMatchId"], "e2e_match_02")
        self.assertIn(STOC_JOIN_GAME, guest_summary["receivedProtos"])
        self.assertIn(STOC_DUEL_START, guest_summary["receivedProtos"])

        # Verify simulated Desktop EDOPro TCP server received CTOS_PLAYER_INFO, CTOS_JOIN_GAME, CTOS_UPDATE_DECK
        self.assertTrue(net_server.connected_event.wait(timeout=3.0))
        self.assertEqual(net_server.player_names, ["BrowserGuestE2E"])
        self.assertEqual(len(net_server.join_requests), 1)
        self.assertEqual(net_server.join_requests[0]["version"], PRO_VERSION)
        self.assertEqual(len(net_server.deck_updates), 1)
        self.assertEqual(net_server.deck_updates[0]["main_and_extra"], [46986414, 2460565])
        self.assertEqual(net_server.deck_updates[0]["side"], [46986414])


if __name__ == "__main__":
    unittest.main()
