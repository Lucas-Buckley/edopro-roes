import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  DUEL_MODE_MR5,
  MSG_NEW_PHASE,
  MSG_SELECT_BATTLECMD,
  MSG_SELECT_CARD,
  MSG_SELECT_CHAIN,
  MSG_SELECT_EFFECTYN,
  MSG_SELECT_IDLECMD,
  MSG_SELECT_OPTION,
  MSG_SELECT_PLACE,
  MSG_SELECT_POSITION,
  MSG_WIN,
  PHASE_BATTLE_START,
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
  getAvailablePlaces,
} from "../ocgMessages.ts";
import { WasmDuelHost } from "../wasmDuelHost.ts";
import {
  REPLAY_FORMAT_VERSION,
  ReplayPlayer,
  ReplayRecorder,
  parseRecordedDuelReplay,
} from "../replayRecorder.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../../..");
const WASM_MJS_PATH = path.join(REPO_ROOT, "studio/web/public/runtime/ocgcore.mjs");
const LUA_CORE_ZIP_PATH = path.join(REPO_ROOT, "studio/web/public/assets/official/lua-core.zip");
const ROES_MANIFEST_PATH = path.join(REPO_ROOT, "roes/data/roes_manifest.json");
const ROES_SCRIPTS_DIR = path.join(REPO_ROOT, "roes/scripts");
const CARD_SCRIPTS_DIR = path.join(REPO_ROOT, "roes/vendor/CardScripts");

const OFFICIAL_CARDS = [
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
];

function loadOfficialScripts() {
  return ["official/c32807846.lua", "official/c2460565.lua"].map((rel) => {
    const full = path.join(CARD_SCRIPTS_DIR, rel);
    return {
      name: path.basename(full),
      content: fs.readFileSync(full, "utf8"),
    };
  });
}

function buildCustomCardSnapshotsFromManifest(passcodes) {
  const manifest = JSON.parse(fs.readFileSync(ROES_MANIFEST_PATH, "utf8"));
  const creator = manifest.creator ?? {};
  const packAttr = {
    packKey: `${creator.creator_id ?? "lucas-buckley"}/${creator.pack_id ?? "roes"}`,
    creatorId: creator.creator_id ?? "lucas-buckley",
    packId: creator.pack_id ?? "roes",
    displayName: manifest.set_title ?? "Rocks of the Eternal Shore",
    packVersion: creator.pack_version ?? "1.0.0",
    sourceUrl: creator.source_url ?? "",
  };

  const byCode = new Map(manifest.cards.map((c) => [c.passcode, c]));
  const snapshots = [];
  for (const code of passcodes) {
    const card = byCode.get(code);
    assert.ok(card, `Expected ROES manifest card ${code}`);
    const scriptName = `c${code}.lua`;
    const scriptPath = path.join(ROES_SCRIPTS_DIR, scriptName);
    const script = fs.readFileSync(scriptPath, "utf8");
    snapshots.push({
      ...card,
      code,
      scriptName,
      script,
      art: {
        filename: card.art_filename,
        mimeType: "image/png",
        dataUrl: `data:image/png;base64,${Buffer.from(`art:${code}`).toString("base64")}`,
      },
      pack: packAttr,
    });
  }

  const sharedScripts = ["roes_constants.lua", "roes_lib.lua", "roes_mantle.lua"].map((name) => ({
    name,
    content: fs.readFileSync(path.join(ROES_SCRIPTS_DIR, name), "utf8"),
    packKey: packAttr.packKey,
  }));

  return { manifest, snapshots, sharedScripts };
}

test("ReplayRecorder + ReplayPlayer: custom + official card duel replays identically without external custom pack registry", async () => {
  assert.ok(fs.existsSync(WASM_MJS_PATH), `Missing ${WASM_MJS_PATH}`);
  assert.ok(fs.existsSync(LUA_CORE_ZIP_PATH), `Missing ${LUA_CORE_ZIP_PATH}`);

  const wasmUrl = new URL(WASM_MJS_PATH, "file:///").href;
  const luaCoreZip = fs.readFileSync(LUA_CORE_ZIP_PATH);
  const officialScripts = loadOfficialScripts();
  const { manifest, snapshots, sharedScripts } = buildCustomCardSnapshotsFromManifest([
    990400001, // En Sabah Nur (custom)
    990400002, // Apocalypse (custom)
  ]);

  const seed = 0x524f455300000001n;
  const startLp = 2800;
  const startHand = 4;
  const drawCount = 1;

  const deck0 = {
    main: [
      32807846, // Reinforcement of the Army (official) -> searches Marauding Captain
      990400001, // En Sabah Nur (custom, 1600 ATK) -> searches Apocalypse
      46986414, // Dark Magician (official)
      46986414,
      2460565, // Marauding Captain (official, 1200 ATK)
      990400002, // Apocalypse (custom)
      46986414,
      46986414,
    ],
    extra: [],
    side: [],
  };
  const deck1 = {
    main: [46986414, 46986414, 46986414, 46986414, 46986414, 46986414, 46986414, 46986414],
    extra: [],
    side: [],
  };

  // ---------------------------------------------------------------------------
  // 1. Live Duel with WasmDuelHost + ReplayRecorder
  // ---------------------------------------------------------------------------
  const liveHost = await WasmDuelHost.create({ wasmUrl, seed });
  let portableJson = "";
  let liveFinalState;

  try {
    await liveHost.registerLuaCoreZip(luaCoreZip);
    liveHost.registerCards(OFFICIAL_CARDS);
    liveHost.registerScripts(officialScripts);
    // Load full external custom pack for the live duel
    liveHost.registerCards(manifest.cards);
    for (const entry of fs.readdirSync(ROES_SCRIPTS_DIR, { withFileTypes: true })) {
      if (entry.isFile() && entry.name.endsWith(".lua")) {
        liveHost.registerScript(entry.name, fs.readFileSync(path.join(ROES_SCRIPTS_DIR, entry.name)));
      }
    }

    const recorder = new ReplayRecorder({
      seed,
      flags: DUEL_MODE_MR5,
      startLp,
      startHand,
      drawCount,
      noShuffleDeck: true,
      firstPlayer: 0,
      players: [
        { name: "ApocDuelist", ...deck0 },
        { name: "MagicianDuelist", ...deck1 },
      ],
      customCards: snapshots,
      sharedScripts,
    });

    const sandbox = liveHost.runDualSeatSandbox(deck0, deck1, {
      name0: "ApocDuelist",
      name1: "MagicianDuelist",
      seed,
      hostInfo: {
        duelFlagLow: DUEL_MODE_MR5,
        startLp,
        startHand,
        drawCount,
        noShuffleDeck: true,
      },
    });

    let activatedRota = false;
    let summonedNur = false;
    let summonedCaptain = false;

    for (let i = 0; i < 64 && liveHost.isDuelActive(); i++) {
      const p = sandbox.getAwaitingPlayer();
      if (p === null) break;
      const state = sandbox.getBoardState(p);
      const prompt = state.activePrompt;
      assert.ok(prompt, `Expected prompt for player ${p}`);

      let resp;
      if (prompt.msgId === MSG_SELECT_CHAIN) {
        resp = buildSelectChainResponse(null);
      } else if (prompt.msgId === MSG_SELECT_EFFECTYN) {
        // Trigger En Sabah Nur's search effect, decline Marauding Captain's optional SS
        resp = buildEffectYnResponse(prompt.code === 990400001);
      } else if (prompt.msgId === MSG_SELECT_OPTION) {
        resp = buildOptionResponse(0);
      } else if (prompt.msgId === MSG_SELECT_CARD) {
        resp = buildSelectCardResponse([0]);
      } else if (prompt.msgId === MSG_SELECT_PLACE) {
        const places = getAvailablePlaces(prompt.player, prompt.flag);
        resp = buildSelectPlaceResponse(places.slice(0, prompt.count));
      } else if (prompt.msgId === MSG_SELECT_POSITION) {
        resp = buildPositionResponse(
          (prompt.positions & POS_FACEUP_ATTACK) !== 0
            ? POS_FACEUP_ATTACK
            : prompt.positions & -prompt.positions
        );
      } else if (prompt.msgId === MSG_SELECT_IDLECMD) {
        if (p === 0 && state.turn === 1) {
          const rotaIdx = prompt.activatable.findIndex((c) => c.code === 32807846);
          const nurIdx = prompt.summonable.findIndex((c) => c.code === 990400001);
          if (!activatedRota && rotaIdx >= 0) {
            activatedRota = true;
            resp = buildIdleCmdResponse({ kind: "activate", index: rotaIdx });
          } else if (!summonedNur && nurIdx >= 0) {
            summonedNur = true;
            resp = buildIdleCmdResponse({ kind: "summon", index: nurIdx });
          } else {
            resp = buildIdleCmdResponse({ kind: "toEp" });
          }
        } else if (p === 0 && state.turn >= 3) {
          const capIdx = prompt.summonable.findIndex((c) => c.code === 2460565);
          if (!summonedCaptain && capIdx >= 0) {
            summonedCaptain = true;
            resp = buildIdleCmdResponse({ kind: "summon", index: capIdx });
          } else if (prompt.toBp) {
            resp = buildIdleCmdResponse({ kind: "toBp" });
          } else {
            resp = buildIdleCmdResponse({ kind: "toEp" });
          }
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

      recorder.recordResponse(p, resp);
      sandbox.submitResponse(p, resp);
      for (const pkt of sandbox.drainPackets("seat-0")) {
        recorder.observeStocPacket(pkt);
      }
    }

    liveFinalState = sandbox.getBoardState(0);
    recorder.finalizeFromBoardState(liveFinalState);

    assert.equal(liveHost.isDuelActive(), false, "Live duel must finish");
    assert.equal(activatedRota, true, "ROTA must activate");
    assert.equal(summonedNur, true, "En Sabah Nur must be Normal Summoned");
    assert.equal(summonedCaptain, true, "Marauding Captain must be Normal Summoned");
    assert.equal(liveFinalState.players[0].lp, 2800);
    assert.equal(liveFinalState.players[1].lp, 0);
    assert.equal(liveFinalState.turn, 3);
    assert.deepEqual(liveFinalState.winner, { player: 0, winType: 1 });
    assert.deepEqual(
      liveHost.drainLogs().filter((l) => l.type === 0),
      []
    );

    portableJson = recorder.exportPortableJson();
    const parsedExport = parseRecordedDuelReplay(portableJson);
    assert.equal(parsedExport.version, REPLAY_FORMAT_VERSION);
    assert.equal(parsedExport.seedLo, 1);
    assert.equal(parsedExport.seedHi, 0x524f4553);
    assert.equal(parsedExport.firstPlayer, 0);
    assert.equal(parsedExport.players[0].name, "ApocDuelist");
    assert.equal(parsedExport.players[1].name, "MagicianDuelist");
    assert.equal(parsedExport.customCards.length, 2);
    assert.equal(parsedExport.customCards[0].pack?.packKey, "lucas-buckley/roes");
    assert.ok(parsedExport.customCards[0].art?.dataUrl?.startsWith("data:image/png;base64,"));
    assert.ok(parsedExport.customCards[0].script?.includes("ROES.RegisterAttackPositionOnly"));
    assert.equal(parsedExport.summary.turns, 3);
    assert.equal(parsedExport.summary.winner, 0);
    assert.equal(parsedExport.summary.reason, "LP reached 0");
    assert.ok(parsedExport.responses.length > 0);
  } finally {
    liveHost.dispose();
  }

  // ---------------------------------------------------------------------------
  // 2. Brand-new ReplayPlayer with NO external custom card registry!
  //    (Simulates deleted/uninstalled custom packs — custom cards & scripts
  //     come 100% from the exported portable replay JSON.)
  // ---------------------------------------------------------------------------
  const player = await ReplayPlayer.create(portableJson, {
    wasmUrl,
    luaCoreZip,
    officialCards: OFFICIAL_CARDS,
    officialScripts,
    perspective: 0,
  });

  try {
    assert.equal(player.currentStep, 0);
    assert.ok(player.totalSteps > 0);
    assert.equal(player.isFinished, false);

    // Custom card metadata + art/pack attribution remain accessible without external packs
    const nurSnapshot = player.getCustomCard(990400001);
    assert.equal(nurSnapshot?.name, "En Sabah Nur");
    assert.equal(nurSnapshot?.pack?.creatorId, "lucas-buckley");
    assert.equal(nurSnapshot?.art?.filename, "Image (1).png");

    let sawBattlePhase = false;
    let sawWinMessage = false;

    while (!player.isFinished) {
      const res = player.step();
      assert.ok(res !== null);
      if (res.messages.some((m) => m.msgId === MSG_NEW_PHASE && m.phase === PHASE_BATTLE_START)) {
        sawBattlePhase = true;
      }
      if (res.messages.some((m) => m.msgId === MSG_WIN && m.player === 0 && m.winType === 1)) {
        sawWinMessage = true;
      }
    }

    assert.equal(player.currentStep, player.totalSteps);
    assert.equal(player.isFinished, true);
    assert.equal(player.step(), null, "Stepping past end must return null");
    assert.equal(sawBattlePhase, true, "Replay must pass through Battle Phase");
    assert.equal(sawWinMessage, true, "Replay must emit MSG_WIN via parseOcgMessages");

    const replayFinal = player.boardState;
    assert.equal(replayFinal.players[0].lp, liveFinalState.players[0].lp);
    assert.equal(replayFinal.players[1].lp, liveFinalState.players[1].lp);
    assert.equal(replayFinal.turn, liveFinalState.turn);
    assert.deepEqual(replayFinal.winner, liveFinalState.winner);

    const liveMzoneCodes = liveFinalState.players[0].mzone.map((c) => c?.code ?? null);
    const replayMzoneCodes = replayFinal.players[0].mzone.map((c) => c?.code ?? null);
    assert.deepEqual(replayMzoneCodes, liveMzoneCodes);
    assert.ok(replayMzoneCodes.includes(990400001), "En Sabah Nur must be in P0 monster zone");
    assert.ok(replayMzoneCodes.includes(2460565), "Marauding Captain must be in P0 monster zone");
    assert.ok(
      replayFinal.players[0].hand.some((c) => c.code === 990400002),
      "Apocalypse searched by En Sabah Nur must be in P0 hand"
    );

    assert.deepEqual(
      player.drainLogs().filter((l) => l.type === 0),
      [],
      "ReplayPlayer must produce zero WASM/Lua errors"
    );

    // Verify reset() + playStep() determinism
    player.reset();
    assert.equal(player.currentStep, 0);
    assert.equal(player.isFinished, false);
    assert.equal(player.getBoardState().players[1].lp, startLp);

    while (!player.isFinished) {
      player.playStep();
    }
    assert.equal(player.boardState.players[1].lp, 0);
    assert.equal(player.boardState.turn, liveFinalState.turn);
    assert.deepEqual(player.boardState.winner, { player: 0, winType: 1 });
    assert.deepEqual(
      player.boardState.players[0].mzone.map((c) => c?.code ?? null),
      liveMzoneCodes
    );
  } finally {
    player.dispose();
  }
});

test("ReplayRecorder + ReplayPlayer handles firstPlayer=1, stepTo(), and surrender replay cleanly", async () => {
  const wasmUrl = new URL(WASM_MJS_PATH, "file:///").href;
  const luaCoreZip = fs.readFileSync(LUA_CORE_ZIP_PATH);
  const { snapshots, sharedScripts } = buildCustomCardSnapshotsFromManifest([990400001, 990400002]);

  const deck0 = {
    main: [46986414, 46986414, 46986414, 46986414, 46986414, 46986414],
    extra: [],
    side: [],
  };
  const deck1 = {
    main: [990400001, 46986414, 46986414, 46986414, 990400002, 46986414],
    extra: [],
    side: [],
  };

  const recorder = new ReplayRecorder({
    seed: 0x1234n,
    flags: DUEL_MODE_MR5,
    startLp: 8000,
    startHand: 4,
    drawCount: 1,
    noShuffleDeck: true,
    firstPlayer: 1,
    players: [
      { name: "SeatZero", deck: deck0 },
      { name: "SeatOneFirst", deck: deck1 },
    ],
    customCards: snapshots,
    sharedScripts,
  });

  // Drive a live duel where SeatOneFirst is OCG team 0 (firstPlayer=1), Normal Summons En Sabah Nur,
  // searches Apocalypse, and then SeatZero surrenders.
  const liveHost = await WasmDuelHost.create({ wasmUrl, seed: 0x1234n });
  try {
    await liveHost.registerLuaCoreZip(luaCoreZip);
    liveHost.registerCard(OFFICIAL_CARDS[0]);
    for (const snap of snapshots) {
      liveHost.registerCard(snap);
      liveHost.registerScript(snap.scriptName, snap.script);
    }
    for (const s of sharedScripts) {
      liveHost.registerScript(s.name, s.content);
    }

    const sb = liveHost.runDualSeatSandbox(deck1, deck0, {
      name0: "SeatOneFirst",
      name1: "SeatZero",
      seed: 0x1234n,
      hostInfo: {
        duelFlagLow: DUEL_MODE_MR5,
        startLp: 8000,
        startHand: 4,
        drawCount: 1,
        noShuffleDeck: true,
      },
    });

    let summoned = false;
    for (let i = 0; i < 16 && liveHost.isDuelActive(); i++) {
      const ocgP = sb.getAwaitingPlayer();
      if (ocgP === null) break;
      const prompt = sb.getBoardState(ocgP).activePrompt;
      assert.ok(prompt);

      if (prompt.msgId === MSG_SELECT_IDLECMD && summoned) {
        recorder.recordSurrender(0); // SeatZero (OCG team 1) surrenders
        sb.surrender(1);
        break;
      }

      let resp;
      if (prompt.msgId === MSG_SELECT_IDLECMD) {
        summoned = true;
        resp = buildIdleCmdResponse({ kind: "summon", index: 0 });
      } else if (prompt.msgId === MSG_SELECT_PLACE) {
        const places = getAvailablePlaces(prompt.player, prompt.flag);
        resp = buildSelectPlaceResponse(places.slice(0, prompt.count));
      } else if (prompt.msgId === MSG_SELECT_EFFECTYN) {
        resp = buildEffectYnResponse(true);
      } else if (prompt.msgId === MSG_SELECT_OPTION) {
        resp = buildOptionResponse(0);
      } else if (prompt.msgId === MSG_SELECT_CARD) {
        resp = buildSelectCardResponse([0]);
      } else if (prompt.msgId === MSG_SELECT_CHAIN) {
        resp = buildSelectChainResponse(null);
      } else {
        resp = buildYesNoResponse(false);
      }
      recorder.recordOcgResponse(ocgP, resp);
      sb.submitResponse(ocgP, resp);
    }
  } finally {
    liveHost.dispose();
  }

  const player = await ReplayPlayer.create(recorder.exportPortableJson(), {
    wasmUrl,
    luaCoreZip,
    officialCards: [OFFICIAL_CARDS[0]],
    perspective: 0,
  });

  try {
    assert.ok(player.totalSteps >= 3);
    player.stepTo(2);
    assert.equal(player.currentStep, 2);
    assert.equal(player.isFinished, false);

    // Seek backward with stepTo(1) and then finish
    player.stepTo(1);
    assert.equal(player.currentStep, 1);
    const results = player.playAll();
    assert.equal(results.length, player.totalSteps - 1);
    assert.equal(player.isFinished, true);
    assert.deepEqual(player.boardState.winner, { player: 0, winType: 0 });
    assert.ok(
      player.boardState.players[0].mzone.some((c) => c !== null && c.code === 990400001),
      "SeatOneFirst (OCG team 0) must have En Sabah Nur on field"
    );
    assert.ok(
      player.boardState.players[0].hand.some((c) => c.code === 990400002),
      "SeatOneFirst (OCG team 0) must have searched Apocalypse in hand"
    );
  } finally {
    player.dispose();
  }
});
