import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  CTOS_CHAT,
  CTOS_CREATE_GAME,
  CTOS_HAND_RESULT,
  CTOS_HS_KICK,
  CTOS_HS_NOTREADY,
  CTOS_HS_READY,
  CTOS_HS_START,
  CTOS_HS_TODUELIST,
  CTOS_HS_TOOBSERVER,
  CTOS_JOIN_GAME,
  CTOS_LEAVE_GAME,
  CTOS_PLAYER_INFO,
  CTOS_RESPONSE,
  CTOS_SURRENDER,
  CTOS_TIME_CONFIRM,
  CTOS_TP_RESULT,
  CTOS_UPDATE_DECK,
  DERR_MAINCOUNT,
  DUEL_STAGE_DUELING,
  DUEL_STAGE_END,
  DUEL_STAGE_FINGER,
  DUEL_STAGE_FIRSTGO,
  EDOPRO_CLIENT_VERSION,
  ERRMSG_DECKERROR,
  ERRMSG_JOINERROR,
  ERRMSG_SIDEERROR,
  ERRMSG_VERERROR,
  ERRMSG_VERERROR2,
  JERR_PASSWORD,
  MODE_SINGLE,
  NETPLAYER_TYPE_OBSERVER,
  PLAYERCHANGE_READY,
  PRO_VERSION,
  PacketStreamReader,
  SERVER_HANDSHAKE,
  STOC_CATCHUP,
  STOC_CHAT,
  STOC_CHAT2_PTYPE_DUELIST,
  STOC_CHAT_2,
  STOC_CREATE_GAME,
  STOC_DUEL_END,
  STOC_DUEL_START,
  STOC_ERROR_MSG,
  STOC_GAME_MSG,
  STOC_HAND_RESULT,
  STOC_HS_PLAYER_CHANGE,
  STOC_HS_PLAYER_ENTER,
  STOC_HS_WATCH_CHANGE,
  STOC_JOIN_GAME,
  STOC_SELECT_HAND,
  STOC_SELECT_TP,
  STOC_TIME_LIMIT,
  STOC_TP_RESULT,
  STOC_TYPE_CHANGE,
  STRUCT_SIZES,
  createDefaultHostInfo,
  decodeCtosPacket,
  decodeStocPacket,
  decodeUtf16Fixed,
  encodeCtosChat,
  encodeCtosCreateGame,
  encodeCtosHandResult,
  encodeCtosHsKick,
  encodeCtosHsNotReady,
  encodeCtosHsReady,
  encodeCtosHsStart,
  encodeCtosHsToDuelist,
  encodeCtosHsToObserver,
  encodeCtosJoinGame,
  encodeCtosLeaveGame,
  encodeCtosPlayerInfo,
  encodeCtosResponse,
  encodeCtosSurrender,
  encodeCtosTimeConfirm,
  encodeCtosTpResult,
  encodeCtosUpdateDeck,
  encodeStocCatchup,
  encodeStocChat,
  encodeStocChat2,
  encodeStocCreateGame,
  encodeStocDuelEnd,
  encodeStocDuelStart,
  encodeStocErrorMsg,
  encodeStocGameMsg,
  encodeStocHandResult,
  encodeStocHsPlayerChange,
  encodeStocHsPlayerEnter,
  encodeStocHsWatchChange,
  encodeStocJoinGame,
  encodeStocSelectHand,
  encodeStocSelectTp,
  encodeStocTimeLimit,
  encodeStocTpResult,
  encodeStocTypeChange,
  encodeUtf16Fixed,
  framePacket,
} from "../edoproProtocol.ts";
import {
  DUEL_MODE_MR5,
  LOCATION_DECK,
  LOCATION_EXTRA,
  LOCATION_HAND,
  LOCATION_MZONE,
  MSG_DAMAGE,
  MSG_DRAW,
  MSG_NEW_PHASE,
  MSG_NEW_TURN,
  MSG_SELECT_BATTLECMD,
  MSG_SELECT_CARD,
  MSG_SELECT_CHAIN,
  MSG_SELECT_EFFECTYN,
  MSG_SELECT_IDLECMD,
  MSG_SELECT_OPTION,
  MSG_SELECT_PLACE,
  MSG_SELECT_POSITION,
  MSG_START,
  MSG_SUMMONED,
  MSG_WIN,
  PHASE_BATTLE_START,
  PHASE_MAIN1,
  POS_FACEUP_ATTACK,
  buildBattleCmdResponse,
  buildEffectYnResponse,
  buildIdleCmdResponse,
  buildOptionResponse,
  buildPositionResponse,
  buildSelectCardResponse,
  buildSelectChainResponse,
  buildSelectPlaceResponse,
  buildYesNoResponse,
  createInitialDuelBoardState,
  getAvailablePlaces,
  parseOcgMessage,
  parseOcgMessages,
  reduceDuelBoardState,
} from "../ocgMessages.ts";
import { WasmDuelHost } from "../wasmDuelHost.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../../..");
const WASM_MJS_PATH = path.join(REPO_ROOT, "studio/web/public/runtime/ocgcore.mjs");
const LUA_CORE_ZIP_PATH = path.join(REPO_ROOT, "studio/web/public/assets/official/lua-core.zip");
const ROES_MANIFEST_PATH = path.join(REPO_ROOT, "roes/data/roes_manifest.json");

function registerDuelAssets(host) {
  const manifest = JSON.parse(fs.readFileSync(ROES_MANIFEST_PATH, "utf8"));
  host.registerCards(manifest.cards);

  // Official cards (verified against BabelCDB/cards.cdb)
  host.registerCards([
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
      code: 32807846, // Reinforcement of the Army
      alias: 0,
      setcode: 0,
      type: 2,
      atk: 0,
      def: 0,
      level: 0,
      lscale: 0,
      rscale: 0,
      race: 0,
      attribute: 0,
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

  const cardScriptsDir = path.join(REPO_ROOT, "roes/vendor/CardScripts");
  for (const rel of ["official/c32807846.lua", "official/c2460565.lua"]) {
    const full = path.join(cardScriptsDir, rel);
    host.registerScript(path.basename(full), fs.readFileSync(full));
  }

  const roesScriptsDir = path.join(REPO_ROOT, "roes/scripts");
  for (const entry of fs.readdirSync(roesScriptsDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".lua")) {
      host.registerScript(entry.name, fs.readFileSync(path.join(roesScriptsDir, entry.name)));
    }
  }
}

test("CTOS/STOC binary protocol round-trip, C++ struct sizes/offsets, and chunked PacketStreamReader", () => {
  // 1. UTF-16LE fixed string codec
  const encodedName = encodeUtf16Fixed("Lucas★Buckley", 20);
  assert.equal(encodedName.byteLength, 40);
  assert.equal(decodeUtf16Fixed(encodedName, 0, 20), "Lucas★Buckley");
  const truncatedName = encodeUtf16Fixed("01234567890123456789EXTRA", 20);
  assert.equal(truncatedName.byteLength, 40);
  assert.equal(decodeUtf16Fixed(truncatedName, 0, 20), "0123456789012345678");

  // 2. Exact C++ struct payload sizes and padding offsets (verified against gframe/network.h)
  const hostInfo = createDefaultHostInfo({
    lflist: 0xdeadbeef,
    rule: 2,
    mode: MODE_SINGLE,
    duelRule: 5,
    noCheckDeckContent: true,
    noShuffleDeck: false,
    startLp: 8000,
    startHand: 5,
    drawCount: 1,
    timeLimit: 180,
    duelFlagHigh: 0x1,
    handshake: SERVER_HANDSHAKE,
    version: EDOPRO_CLIENT_VERSION,
    team1: 1,
    team2: 1,
    bestOf: 3,
    duelFlagLow: DUEL_MODE_MR5,
    forbiddentypes: 0,
    extraRules: 0x10,
    sizes: {
      main: { min: 40, max: 60 },
      extra: { min: 0, max: 15 },
      side: { min: 0, max: 15 },
    },
  });

  const ctosFrames = [
    encodeCtosPlayerInfo("Kaiba"),
    encodeCtosCreateGame({
      info: hostInfo,
      name: "ROES Room",
      pass: "secret",
      notes: "Custom studio room",
    }),
    encodeCtosJoinGame({
      version: PRO_VERSION,
      gameId: 0x12345678,
      pass: "secret",
      version2: EDOPRO_CLIENT_VERSION,
    }),
    encodeCtosUpdateDeck({
      main: [990400001, 990400002, 2460565],
      extra: [46986414],
      side: [32807846],
    }),
    encodeCtosHsToDuelist(),
    encodeCtosHsToObserver(),
    encodeCtosHsReady(),
    encodeCtosHsNotReady(),
    encodeCtosHsStart(),
    encodeCtosHsKick(1),
    encodeCtosHandResult(2),
    encodeCtosTpResult(1),
    encodeCtosResponse(new Uint8Array([1, 2, 3, 4])),
    encodeCtosChat("Hello EDOPro!"),
    encodeCtosSurrender(),
    encodeCtosLeaveGame(),
    encodeCtosTimeConfirm(),
  ];

  // Check exact payload sizes (frame byte length minus 3-byte [u16 len][u8 proto] header)
  assert.equal(ctosFrames[0].byteLength - 3, STRUCT_SIZES.CTOS_PlayerInfo); // 40
  assert.equal(ctosFrames[1].byteLength - 3, STRUCT_SIZES.CTOS_CreateGame); // 348
  assert.equal(ctosFrames[2].byteLength - 3, STRUCT_SIZES.CTOS_JoinGame); // 52
  assert.equal(ctosFrames[9].byteLength - 3, STRUCT_SIZES.CTOS_Kick); // 1
  assert.equal(ctosFrames[10].byteLength - 3, STRUCT_SIZES.CTOS_HandResult); // 1
  assert.equal(ctosFrames[11].byteLength - 3, STRUCT_SIZES.CTOS_TPResult); // 1

  // Verify C++ alignment padding offsets in CTOS_CreateGame (HostInfo) & CTOS_JoinGame
  const createPayload = ctosFrames[1].subarray(3);
  const createView = new DataView(createPayload.buffer, createPayload.byteOffset, createPayload.byteLength);
  assert.equal(createView.getUint32(12, true), 8000, "HostInfo.start_lp must be at offset 12");
  assert.equal(createView.getUint32(24, true), SERVER_HANDSHAKE, "HostInfo.handshake at offset 24");
  assert.equal(createView.getUint8(28), 41, "HostInfo.version.client.major at offset 28");
  assert.equal(createView.getUint8(30), 11, "HostInfo.version.core.major at offset 30");
  assert.equal(createView.getUint16(64, true), 15, "HostInfo.sizes.side.max at offset 64");

  const joinPayload = ctosFrames[2].subarray(3);
  const joinView = new DataView(joinPayload.buffer, joinPayload.byteOffset, joinPayload.byteLength);
  assert.equal(joinView.getUint16(0, true), PRO_VERSION, "CTOS_JoinGame.version at offset 0");
  assert.equal(joinView.getUint32(4, true), 0x12345678, "CTOS_JoinGame.gameid at offset 4");
  assert.equal(joinView.getUint8(48), 41, "CTOS_JoinGame.version2.client.major at offset 48");

  const stocFrames = [
    encodeStocCreateGame(42),
    encodeStocJoinGame(hostInfo),
    encodeStocTypeChange(0x10 | 0),
    encodeStocHsPlayerEnter("Yugi", 1),
    encodeStocHsPlayerChange(1, PLAYERCHANGE_READY),
    encodeStocHsWatchChange(3),
    encodeStocSelectHand(),
    encodeStocSelectTp(),
    encodeStocHandResult(1, 3),
    encodeStocTpResult(),
    encodeStocDuelStart(),
    encodeStocDuelEnd(),
    encodeStocGameMsg(new Uint8Array([MSG_WIN, 0, 0])),
    encodeStocErrorMsg({ type: ERRMSG_JOINERROR, error: JERR_PASSWORD }),
    encodeStocErrorMsg({
      type: ERRMSG_DECKERROR,
      errorType: DERR_MAINCOUNT,
      current: 10,
      minimum: 40,
      maximum: 60,
      code: 46986414,
    }),
    encodeStocErrorMsg({ type: ERRMSG_SIDEERROR, code: 0 }),
    encodeStocErrorMsg({ type: ERRMSG_VERERROR, code: PRO_VERSION }),
    encodeStocErrorMsg({ type: ERRMSG_VERERROR2, version: EDOPRO_CLIENT_VERSION }),
    encodeStocChat(0, "GG!"),
    encodeStocChat2({
      type: STOC_CHAT2_PTYPE_DUELIST,
      isTeam: true,
      clientName: "Yugi",
      message: "Draw!",
    }),
    encodeStocTimeLimit(0, 175),
    encodeStocCatchup(true),
  ];

  assert.equal(stocFrames[0].byteLength - 3, STRUCT_SIZES.STOC_CreateGame); // 4
  assert.equal(stocFrames[1].byteLength - 3, STRUCT_SIZES.STOC_JoinGame); // 68
  assert.equal(stocFrames[2].byteLength - 3, STRUCT_SIZES.STOC_TypeChange); // 1
  assert.equal(stocFrames[3].byteLength - 3, STRUCT_SIZES.STOC_HS_PlayerEnter); // 42
  assert.equal(stocFrames[4].byteLength - 3, STRUCT_SIZES.STOC_HS_PlayerChange); // 1
  assert.equal(stocFrames[5].byteLength - 3, STRUCT_SIZES.STOC_HS_WatchChange); // 2
  assert.equal(stocFrames[8].byteLength - 3, STRUCT_SIZES.STOC_HandResult); // 2
  assert.equal(stocFrames[13].byteLength - 3, STRUCT_SIZES.JoinError); // 8
  assert.equal(stocFrames[14].byteLength - 3, STRUCT_SIZES.DeckError); // 24
  assert.equal(stocFrames[15].byteLength - 3, STRUCT_SIZES.STOC_ErrorMsg); // 8
  assert.equal(stocFrames[16].byteLength - 3, STRUCT_SIZES.STOC_ErrorMsg); // 8
  assert.equal(stocFrames[17].byteLength - 3, STRUCT_SIZES.VersionError); // 8
  assert.equal(stocFrames[20].byteLength - 3, STRUCT_SIZES.STOC_TimeLimit); // 4

  // Verify STOC_HS_PlayerEnter.pos offset=40 & STOC_TimeLimit.left_time offset=2
  assert.equal(stocFrames[3][3 + 40], 1, "STOC_HS_PlayerEnter.pos at offset 40");
  assert.equal(
    new DataView(stocFrames[20].buffer, stocFrames[20].byteOffset + 3, 4).getUint16(2, true),
    175,
    "STOC_TimeLimit.left_time at offset 2"
  );

  // 3. Test PacketStreamReader against coalesced + 7-byte + 1-byte split chunks
  const allCombined = new Uint8Array(
    [...ctosFrames, ...stocFrames].reduce((acc, buf) => acc + buf.byteLength, 0)
  );
  let writeCursor = 0;
  for (const buf of [...ctosFrames, ...stocFrames]) {
    allCombined.set(buf, writeCursor);
    writeCursor += buf.byteLength;
  }

  const reader = new PacketStreamReader();
  const parsedRaw = [];
  for (let i = 0; i < allCombined.byteLength; ) {
    const step = i % 2 === 0 ? 7 : 1;
    const chunk = allCombined.subarray(i, Math.min(allCombined.byteLength, i + step));
    parsedRaw.push(...reader.push(chunk));
    i += step;
  }
  assert.equal(reader.pendingBytes, 0);
  assert.equal(parsedRaw.length, ctosFrames.length + stocFrames.length);

  // Decode and verify all CTOS frames
  const ctosDecoded = parsedRaw
    .slice(0, ctosFrames.length)
    .map((p) => decodeCtosPacket(p.proto, p.payload));
  assert.equal(ctosDecoded[0].proto, CTOS_PLAYER_INFO);
  assert.equal(ctosDecoded[0].name, "Kaiba");
  assert.equal(ctosDecoded[1].proto, CTOS_CREATE_GAME);
  assert.equal(ctosDecoded[1].name, "ROES Room");
  assert.equal(ctosDecoded[1].notes, "Custom studio room");
  assert.equal(ctosDecoded[1].info.startLp, 8000);
  assert.equal(ctosDecoded[2].proto, CTOS_JOIN_GAME);
  assert.equal(ctosDecoded[2].gameId, 0x12345678);
  assert.equal(ctosDecoded[3].proto, CTOS_UPDATE_DECK);
  assert.equal(ctosDecoded[3].mainc, 4);
  assert.equal(ctosDecoded[3].sidec, 1);
  assert.deepEqual(ctosDecoded[3].mainAndExtra, [990400001, 990400002, 2460565, 46986414]);
  assert.equal(ctosDecoded[4].proto, CTOS_HS_TODUELIST);
  assert.equal(ctosDecoded[5].proto, CTOS_HS_TOOBSERVER);
  assert.equal(ctosDecoded[6].proto, CTOS_HS_READY);
  assert.equal(ctosDecoded[7].proto, CTOS_HS_NOTREADY);
  assert.equal(ctosDecoded[8].proto, CTOS_HS_START);
  assert.equal(ctosDecoded[9].proto, CTOS_HS_KICK);
  assert.equal(ctosDecoded[9].pos, 1);
  assert.equal(ctosDecoded[10].proto, CTOS_HAND_RESULT);
  assert.equal(ctosDecoded[10].res, 2);
  assert.equal(ctosDecoded[11].proto, CTOS_TP_RESULT);
  assert.equal(ctosDecoded[11].res, 1);
  assert.equal(ctosDecoded[12].proto, CTOS_RESPONSE);
  assert.deepEqual(Array.from(ctosDecoded[12].data), [1, 2, 3, 4]);
  assert.equal(ctosDecoded[13].proto, CTOS_CHAT);
  assert.equal(ctosDecoded[13].message, "Hello EDOPro!");
  assert.equal(ctosDecoded[14].proto, CTOS_SURRENDER);
  assert.equal(ctosDecoded[15].proto, CTOS_LEAVE_GAME);
  assert.equal(ctosDecoded[16].proto, CTOS_TIME_CONFIRM);

  // Decode and verify all STOC frames
  const stocDecoded = parsedRaw
    .slice(ctosFrames.length)
    .map((p) => decodeStocPacket(p.proto, p.payload));
  assert.equal(stocDecoded[0].proto, STOC_CREATE_GAME);
  assert.equal(stocDecoded[0].gameId, 42);
  assert.equal(stocDecoded[1].proto, STOC_JOIN_GAME);
  assert.equal(stocDecoded[1].info.lflist, 0xdeadbeef);
  assert.equal(stocDecoded[2].proto, STOC_TYPE_CHANGE);
  assert.equal(stocDecoded[2].isHost, true);
  assert.equal(stocDecoded[2].selfType, 0);
  assert.equal(stocDecoded[3].proto, STOC_HS_PLAYER_ENTER);
  assert.equal(stocDecoded[3].name, "Yugi");
  assert.equal(stocDecoded[3].pos, 1);
  assert.equal(stocDecoded[4].proto, STOC_HS_PLAYER_CHANGE);
  assert.equal(stocDecoded[4].pos, 1);
  assert.equal(stocDecoded[4].state, PLAYERCHANGE_READY);
  assert.equal(stocDecoded[5].proto, STOC_HS_WATCH_CHANGE);
  assert.equal(stocDecoded[5].watchCount, 3);
  assert.equal(stocDecoded[6].proto, STOC_SELECT_HAND);
  assert.equal(stocDecoded[7].proto, STOC_SELECT_TP);
  assert.equal(stocDecoded[8].proto, STOC_HAND_RESULT);
  assert.equal(stocDecoded[8].res1, 1);
  assert.equal(stocDecoded[8].res2, 3);
  assert.equal(stocDecoded[9].proto, STOC_TP_RESULT);
  assert.equal(stocDecoded[10].proto, STOC_DUEL_START);
  assert.equal(stocDecoded[11].proto, STOC_DUEL_END);
  assert.equal(stocDecoded[12].proto, STOC_GAME_MSG);
  assert.equal(stocDecoded[13].proto, STOC_ERROR_MSG);
  assert.equal(stocDecoded[13].error.type, ERRMSG_JOINERROR);
  assert.equal(stocDecoded[14].error.type, ERRMSG_DECKERROR);
  assert.equal(stocDecoded[14].error.code, 46986414);
  assert.equal(stocDecoded[17].error.type, ERRMSG_VERERROR2);
  assert.deepEqual(stocDecoded[17].error.version, EDOPRO_CLIENT_VERSION);
  assert.equal(stocDecoded[18].proto, STOC_CHAT);
  assert.equal(stocDecoded[18].message, "GG!");
  assert.equal(stocDecoded[19].proto, STOC_CHAT_2);
  assert.equal(stocDecoded[19].clientName, "Yugi");
  assert.equal(stocDecoded[19].message, "Draw!");
  assert.equal(stocDecoded[20].proto, STOC_TIME_LIMIT);
  assert.equal(stocDecoded[20].leftTime, 175);
  assert.equal(stocDecoded[21].proto, STOC_CATCHUP);
  assert.equal(stocDecoded[21].isCatchingUp, true);

  // Zero-length frame is safely ignored like C++ ClientRead/ServerEchoRead
  const emptyReader = new PacketStreamReader();
  assert.deepEqual(emptyReader.push(new Uint8Array([0, 0])), []);
  assert.equal(framePacket(CTOS_SURRENDER).byteLength, 3);
});

test("Full multiplayer lobby + multi-turn duel via WasmDuelHost (CTOS/STOC + ocgcore.wasm + ROES + official cards)", async () => {
  assert.ok(fs.existsSync(WASM_MJS_PATH), `Missing ${WASM_MJS_PATH}`);
  assert.ok(fs.existsSync(LUA_CORE_ZIP_PATH), `Missing ${LUA_CORE_ZIP_PATH}`);

  const host = await WasmDuelHost.create({
    wasmUrl: new URL(WASM_MJS_PATH, "file:///").href,
    seed: 0x111111222222n,
    strictVersionCheck: true,
  });

  try {
    const coreLuaCount = await host.registerLuaCoreZip(fs.readFileSync(LUA_CORE_ZIP_PATH));
    assert.ok(coreLuaCount >= 25, `Expected lua-core.zip scripts, loaded ${coreLuaCount}`);
    registerDuelAssets(host);

    const peerStreams = {
      p0: new PacketStreamReader(),
      p1: new PacketStreamReader(),
    };
    const peerPackets = { p0: [], p1: [] };
    const clientStates = {
      0: createInitialDuelBoardState(0),
      1: createInitialDuelBoardState(1),
    };

    const flushHostPackets = () => {
      for (const pkt of host.drainEmittedPackets()) {
        const key = pkt.target;
        const frames = peerStreams[key].push(pkt.framed);
        for (const f of frames) {
          const decoded = decodeStocPacket(f.proto, f.payload);
          peerPackets[key].push(decoded);
          if (decoded.proto === STOC_GAME_MSG) {
            const parsedMsg = parseOcgMessage(decoded.data);
            const seatIdx = key === "p0" ? 0 : 1;
            clientStates[seatIdx] = reduceDuelBoardState(clientStates[seatIdx], parsedMsg, seatIdx);
          }
        }
      }
    };

    // 1. Lobby setup over framed CTOS_* bytes
    host.receiveBytes("p0", encodeCtosPlayerInfo("ApocPlayer"));
    host.receiveBytes(
      "p0",
      encodeCtosCreateGame({
        info: createDefaultHostInfo({
          noCheckDeckContent: true,
          noShuffleDeck: true,
          startLp: 8000,
          startHand: 4,
          drawCount: 1,
          duelFlagLow: DUEL_MODE_MR5,
        }),
        name: "ROES Duel",
        pass: "roes",
        notes: "Wave 5.1 test",
      })
    );
    host.receiveBytes("p1", encodeCtosPlayerInfo("CaptainPlayer"));

    // Bad password rejected with STOC_ERROR_MSG (JoinError)
    host.receiveBytes("p1", encodeCtosJoinGame({ gameId: 1, pass: "wrong" }));
    flushHostPackets();
    assert.ok(
      peerPackets.p1.some(
        (p) => p.proto === STOC_ERROR_MSG && p.error.type === ERRMSG_JOINERROR
      ),
      "Expected JoinError for wrong password"
    );

    // Valid join
    host.receiveBytes("p1", encodeCtosJoinGame({ gameId: 1, pass: "roes" }));
    flushHostPackets();
    assert.ok(peerPackets.p1.some((p) => p.proto === STOC_JOIN_GAME));
    assert.ok(peerPackets.p1.some((p) => p.proto === STOC_TYPE_CHANGE && p.selfType === 1));

    // Update decks (deterministic order because noShuffleDeck=true)
    // p0 top 4 cards drawn: En Sabah Nur (990400001), Marauding Captain (2460565), Dark Magician (46986414), Dark Magician
    // Remaining in deck: Apocalypse (990400002), Dark Magician, ...
    host.receiveBytes(
      "p0",
      encodeCtosUpdateDeck({
        main: [
          990400001, // En Sabah Nur
          2460565,   // Marauding Captain
          46986414,  // Dark Magician
          46986414,
          990400002, // Apocalypse (in deck for Nur search)
          46986414,
          46986414,
          46986414,
        ],
        extra: [],
        side: [],
      })
    );
    host.receiveBytes(
      "p1",
      encodeCtosUpdateDeck({
        main: [46986414, 46986414, 46986414, 46986414, 46986414, 46986414, 46986414, 46986414],
        extra: [],
        side: [],
      })
    );

    host.receiveBytes("p0", encodeCtosHsReady());
    host.receiveBytes("p1", encodeCtosHsReady());
    host.receiveBytes("p0", encodeCtosHsStart());
    flushHostPackets();
    assert.equal(host.getDuelStage(), DUEL_STAGE_FINGER);
    assert.ok(peerPackets.p0.some((p) => p.proto === STOC_DUEL_START));
    assert.ok(peerPackets.p0.some((p) => p.proto === STOC_SELECT_HAND));
    assert.ok(peerPackets.p1.some((p) => p.proto === STOC_SELECT_HAND));

    // RPS tie (1 vs 1) then p0 wins (3 Scissors vs 2 Paper)
    host.receiveBytes("p0", encodeCtosHandResult(1));
    host.receiveBytes("p1", encodeCtosHandResult(1));
    flushHostPackets();
    assert.equal(host.getDuelStage(), DUEL_STAGE_FINGER, "Tie must stay in RPS stage");

    host.receiveBytes("p0", encodeCtosHandResult(3));
    host.receiveBytes("p1", encodeCtosHandResult(2));
    flushHostPackets();
    assert.equal(host.getDuelStage(), DUEL_STAGE_FIRSTGO);
    // hand0=3 (Scissors) vs hand1=2 (Paper) -> P0 wins RPS and receives STOC_SELECT_TP
    assert.ok(peerPackets.p0.some((p) => p.proto === STOC_SELECT_TP));
    assert.equal(peerPackets.p1.some((p) => p.proto === STOC_SELECT_TP), false);

    // p0 chooses to go FIRST (res = 1)
    host.receiveBytes("p0", encodeCtosTpResult(1));
    flushHostPackets();
    assert.equal(host.getDuelStage(), DUEL_STAGE_DUELING);

    // Check opening state after MSG_START & opening MSG_DRAW
    assert.equal(clientStates[0].started, true);
    assert.equal(clientStates[0].turn, 1);
    assert.equal(clientStates[0].phase, PHASE_MAIN1);
    assert.equal(clientStates[0].players[0].hand.length, 4);
    assert.equal(clientStates[0].players[1].hand.length, 4);
    assert.equal(clientStates[0].players[0].lp, 8000);
    assert.equal(clientStates[0].players[1].lp, 8000);

    // Also verify opponent hand codes were redacted on wire for p1!
    assert.ok(
      clientStates[1].players[0].hand.every((c) => c.code === 0),
      "Opponent face-down hand codes must be redacted on wire for P1"
    );

    const p0Messages = peerPackets.p0
      .filter((p) => p.proto === STOC_GAME_MSG)
      .map((p) => parseOcgMessage(p.data));
    assert.ok(p0Messages.some((m) => m.type === "MSG_START"));
    assert.ok(p0Messages.some((m) => m.type === "MSG_DRAW"));
    assert.ok(p0Messages.some((m) => m.type === "MSG_NEW_TURN"));
    assert.ok(p0Messages.some((m) => m.type === "MSG_NEW_PHASE"));

    // --- Turn 1 (P0): Normal Summon En Sabah Nur (990400001) & search Apocalypse ---
    let summonedNur = false;
    let enteredBattlePhase = false;
    let directAttackDamaged = false;
    let turn1Ended = false;
    let turn2Ended = false;
    let surrendered = false;

    for (let step = 0; step < 64 && host.isDuelActive(); step++) {
      const awaiting = host.getAwaitingPlayer();
      assert.ok(awaiting === 0 || awaiting === 1, `Expected awaiting player, got ${awaiting}`);
      const peerKey = awaiting === 0 ? "p0" : "p1";
      const prompt = clientStates[awaiting].activePrompt;
      assert.ok(prompt, `Expected activePrompt for player ${awaiting}`);

      let response;
      if (prompt.msgId === MSG_SELECT_CHAIN) {
        response = buildSelectChainResponse(null);
      } else if (prompt.msgId === MSG_SELECT_EFFECTYN) {
        response = buildEffectYnResponse(true);
      } else if (prompt.msgId === MSG_SELECT_OPTION) {
        response = buildOptionResponse(0);
      } else if (prompt.msgId === MSG_SELECT_CARD) {
        response = buildSelectCardResponse([0]);
      } else if (prompt.msgId === MSG_SELECT_PLACE) {
        const places = getAvailablePlaces(prompt.player, prompt.flag);
        assert.ok(places.length >= prompt.count, "Expected available places");
        response = buildSelectPlaceResponse(places.slice(0, prompt.count));
      } else if (prompt.msgId === MSG_SELECT_POSITION) {
        response = buildPositionResponse(
          (prompt.positions & POS_FACEUP_ATTACK) !== 0 ? POS_FACEUP_ATTACK : prompt.positions & -prompt.positions
        );
      } else if (prompt.msgId === MSG_SELECT_IDLECMD) {
        if (awaiting === 0 && !turn1Ended) {
          const nurIdx = prompt.summonable.findIndex((c) => c.code === 990400001);
          if (!summonedNur && nurIdx >= 0) {
            summonedNur = true;
            response = buildIdleCmdResponse({ kind: "summon", index: nurIdx });
          } else {
            turn1Ended = true;
            response = buildIdleCmdResponse({ kind: "toEp" });
          }
        } else if (awaiting === 1 && !turn2Ended) {
          // Turn 2: P1 passes to End Phase leaving field open
          turn2Ended = true;
          response = buildIdleCmdResponse({ kind: "toEp" });
        } else if (awaiting === 0 && turn2Ended && !enteredBattlePhase) {
          // Turn 3: P0 enters Battle Phase
          assert.equal(prompt.toBp, true, "P0 must be able to enter Battle Phase on Turn 3");
          enteredBattlePhase = true;
          response = buildIdleCmdResponse({ kind: "toBp" });
        } else if (awaiting === 1 && directAttackDamaged && !surrendered) {
          // Turn 4: P1 surrenders
          surrendered = true;
          host.receiveBytes("p1", encodeCtosSurrender());
          flushHostPackets();
          break;
        } else {
          response = buildIdleCmdResponse({ kind: "toEp" });
        }
      } else if (prompt.msgId === MSG_SELECT_BATTLECMD) {
        if (prompt.attackable.length > 0 && !directAttackDamaged) {
          response = buildBattleCmdResponse({ kind: "attack", index: 0 });
        } else {
          response = buildBattleCmdResponse({ kind: "toEp" });
        }
      } else {
        response = buildYesNoResponse(false);
      }

      host.receiveBytes(peerKey, encodeCtosResponse(response));
      flushHostPackets();

      if (clientStates[0].players[1].lp < 8000) {
        directAttackDamaged = true;
      }
    }

    assert.equal(summonedNur, true, "En Sabah Nur must be Normal Summoned");
    assert.equal(enteredBattlePhase, true, "Must enter Battle Phase on Turn 3");
    assert.equal(directAttackDamaged, true, "Direct attack must deal battle damage");
    assert.equal(surrendered, true, "P1 must surrender on Turn 4");
    assert.equal(host.getDuelStage(), DUEL_STAGE_END);
    assert.equal(host.isDuelActive(), false);

    // Check final DuelBoardState assertions
    const finalP0 = clientStates[0];
    assert.equal(finalP0.players[1].lp, 6400, "P1 LP should drop 8000 -> 6400 after 1600 direct attack");
    assert.equal(finalP0.players[0].lp, 8000);
    assert.ok(finalP0.turn >= 4, `Expected at least 4 turns, got ${finalP0.turn}`);
    assert.ok(
      finalP0.players[0].mzone.some((c) => c !== null && c.code === 990400001),
      "En Sabah Nur must be present on P0 MZONE"
    );
    assert.ok(
      finalP0.players[0].hand.some((c) => c.code === 990400002),
      "Apocalypse (990400002) searched by En Sabah Nur must be in P0 hand"
    );
    assert.deepEqual(finalP0.winner, { player: 0, winType: 0 });

    const allP0GameMsgs = peerPackets.p0
      .filter((p) => p.proto === STOC_GAME_MSG)
      .map((p) => parseOcgMessage(p.data));
    assert.ok(allP0GameMsgs.some((m) => m.msgId === MSG_SUMMONED));
    assert.ok(allP0GameMsgs.some((m) => m.msgId === MSG_NEW_PHASE && m.phase === PHASE_BATTLE_START));
    assert.ok(allP0GameMsgs.some((m) => m.msgId === MSG_DAMAGE && m.amount === 1600));
    assert.ok(allP0GameMsgs.some((m) => m.msgId === MSG_WIN && m.player === 0));
    assert.ok(peerPackets.p0.some((p) => p.proto === STOC_DUEL_END));

    const errorLogs = host.drainLogs().filter((l) => l.type === 0);
    assert.deepEqual(errorLogs, [], `Expected zero WASM/Lua errors, got ${JSON.stringify(errorLogs)}`);
  } finally {
    host.dispose();
  }
});

test("runDualSeatSandbox plays Marauding Captain + Dark Magician to LP 0 victory", async () => {
  const host = await WasmDuelHost.create({
    wasmUrl: new URL(WASM_MJS_PATH, "file:///").href,
    seed: 0xabcdef123456n,
  });

  try {
    await host.registerLuaCoreZip(fs.readFileSync(LUA_CORE_ZIP_PATH));
    registerDuelAssets(host);

    const sandbox = host.runDualSeatSandbox(
      {
        main: [2460565, 2460565, 46986414, 46986414, 46986414, 46986414],
        extra: [],
      },
      {
        main: [46986414, 46986414, 46986414, 46986414, 46986414, 46986414],
        extra: [],
      },
      {
        hostInfo: {
          startLp: 2400, // Two Marauding Captain direct attacks = 2400 -> 0 LP!
          startHand: 2,
          drawCount: 1,
          noShuffleDeck: true,
        },
      }
    );

    let turnCountSeen = 0;
    for (let step = 0; step < 64 && host.isDuelActive(); step++) {
      const p = sandbox.getAwaitingPlayer();
      if (p === null) break;
      const state = sandbox.getBoardState(p);
      turnCountSeen = Math.max(turnCountSeen, state.turn);
      const prompt = state.activePrompt;
      assert.ok(prompt);

      let resp;
      if (prompt.msgId === MSG_SELECT_CHAIN) {
        resp = buildSelectChainResponse(null);
      } else if (prompt.msgId === MSG_SELECT_EFFECTYN) {
        // Special Summon 2nd Marauding Captain from hand on Turn 1!
        resp = buildEffectYnResponse(true);
      } else if (prompt.msgId === MSG_SELECT_CARD) {
        resp = buildSelectCardResponse([0]);
      } else if (prompt.msgId === MSG_SELECT_PLACE) {
        const places = getAvailablePlaces(prompt.player, prompt.flag);
        assert.ok(places.length >= prompt.count);
        resp = buildSelectPlaceResponse(places.slice(0, prompt.count));
      } else if (prompt.msgId === MSG_SELECT_POSITION) {
        resp = buildPositionResponse(
          (prompt.positions & POS_FACEUP_ATTACK) !== 0 ? POS_FACEUP_ATTACK : prompt.positions & -prompt.positions
        );
      } else if (prompt.msgId === MSG_SELECT_IDLECMD) {
        if (p === 0 && state.turn === 1 && prompt.summonable.length > 0) {
          resp = buildIdleCmdResponse({ kind: "summon", index: 0 });
        } else if (p === 0 && state.turn >= 3 && prompt.toBp) {
          resp = buildIdleCmdResponse({ kind: "toBp" });
        } else {
          resp = buildIdleCmdResponse({ kind: "toEp" });
        }
      } else if (prompt.msgId === MSG_SELECT_BATTLECMD) {
        if (prompt.attackable.length > 0) {
          resp = buildBattleCmdResponse({ kind: "attack", index: 0 });
        } else {
          resp = buildBattleCmdResponse({ kind: "toEp" });
        }
      } else {
        resp = buildYesNoResponse(false);
      }
      sandbox.submitResponse(p, resp);
    }

    const finalState = sandbox.getBoardState(0);
    assert.equal(host.isDuelActive(), false);
    assert.equal(finalState.players[1].lp, 0, "P1 LP must reach 0 via direct attacks");
    assert.deepEqual(finalState.winner, { player: 0, winType: 1 });
    assert.equal(
      finalState.players[0].mzone.filter((c) => c !== null && c.code === 2460565).length,
      2,
      "Both Marauding Captains should be on P0 MZONE"
    );

    // Also verify parseOcgMessages helper on raw length-prefixed frame format
    const samplePayload = new Uint8Array([MSG_NEW_TURN, 0]);
    const framed = new Uint8Array(4 + samplePayload.byteLength);
    new DataView(framed.buffer).setUint32(0, samplePayload.byteLength, true);
    framed.set(samplePayload, 4);
    const parsedBatch = parseOcgMessages(framed);
    assert.equal(parsedBatch.length, 1);
    assert.equal(parsedBatch[0].type, "MSG_NEW_TURN");

    assert.deepEqual(
      sandbox.drainLogs().filter((l) => l.type === 0),
      []
    );
  } finally {
    host.dispose();
  }
});
