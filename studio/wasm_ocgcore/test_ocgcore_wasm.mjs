#!/usr/bin/env node
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../..");
const WASM_MJS_PATH = path.join(REPO_ROOT, "studio/web/public/runtime/ocgcore.mjs");

// Constants matching subprojects/ocgcore/ocgapi_constants.h & ocgapi_types.h
const LOCATION_DECK = 0x01;
const LOCATION_HAND = 0x02;
const LOCATION_MZONE = 0x04;
const LOCATION_EXTRA = 0x40;

const POS_FACEDOWN_DEFENSE = 0x8;

const DUEL_PSEUDO_SHUFFLE = 0x10;
const DUEL_PZONE = 0x800;
const DUEL_EMZONE = 0x2000;
const DUEL_FSX_MMZONE = 0x4000;
const DUEL_TRAP_MONSTERS_NOT_USE_ZONE = 0x8000;
const DUEL_TRIGGER_ONLY_IN_LOCATION = 0x20000;
const DUEL_MODE_MR5 =
  DUEL_PZONE |
  DUEL_EMZONE |
  DUEL_FSX_MMZONE |
  DUEL_TRAP_MONSTERS_NOT_USE_ZONE |
  DUEL_TRIGGER_ONLY_IN_LOCATION;

const OCG_DUEL_CREATION_SUCCESS = 0;
const OCG_DUEL_STATUS_END = 0;
const OCG_DUEL_STATUS_AWAITING = 1;
const OCG_DUEL_STATUS_CONTINUE = 2;

const OCG_LOG_TYPE_ERROR = 0;

const QUERY_CODE = 0x1;
const QUERY_POSITION = 0x2;
const QUERY_TYPE = 0x8;
const QUERY_ATTACK = 0x100;
const QUERY_DEFENSE = 0x200;

const MSG_START = 4;
const MSG_SELECT_IDLECMD = 11;
const MSG_SELECT_EFFECTYN = 12;
const MSG_SELECT_YESNO = 13;
const MSG_SELECT_OPTION = 14;
const MSG_SELECT_CARD = 15;
const MSG_SELECT_CHAIN = 16;
const MSG_SELECT_PLACE = 18;
const MSG_SELECT_POSITION = 19;
const MSG_NEW_TURN = 40;
const MSG_NEW_PHASE = 41;
const MSG_SUMMONING = 60;
const MSG_SUMMONED = 61;
const MSG_DRAW = 90;

class OcgWasmClient {
  constructor(mod) {
    this.mod = mod;
    this.encoder = new TextEncoder();
    this.api = {
      createContext: mod.cwrap("ocg_wasm_create_context", "number", []),
      destroyContext: mod.cwrap("ocg_wasm_destroy_context", null, ["number"]),
      clearCards: mod.cwrap("ocg_wasm_clear_cards", null, ["number"]),
      clearScripts: mod.cwrap("ocg_wasm_clear_scripts", null, ["number"]),
      registerCard: mod.cwrap("ocg_wasm_register_card", null, [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]),
      registerScript: mod.cwrap("ocg_wasm_register_script", null, [
        "number",
        "number",
        "number",
        "number",
      ]),
      loadScript: mod.cwrap("ocg_wasm_load_script", "number", [
        "number",
        "number",
        "number",
        "number",
      ]),
      createDuel: mod.cwrap("ocg_wasm_create_duel", "number", [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]),
      addCard: mod.cwrap("ocg_wasm_add_card", null, [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]),
      startDuel: mod.cwrap("ocg_wasm_start_duel", null, ["number"]),
      process: mod.cwrap("ocg_wasm_process", "number", ["number"]),
      getMessage: mod.cwrap("ocg_wasm_get_message", "number", ["number", "number"]),
      setResponse: mod.cwrap("ocg_wasm_set_response", null, [
        "number",
        "number",
        "number",
      ]),
      queryCount: mod.cwrap("ocg_wasm_query_count", "number", [
        "number",
        "number",
        "number",
      ]),
      queryFieldInfo: mod.cwrap("ocg_wasm_query_field_info", "number", [
        "number",
        "number",
      ]),
      queryLocation: mod.cwrap("ocg_wasm_query_location", "number", [
        "number",
        "number",
        "number",
        "number",
        "number",
      ]),
      queryCard: mod.cwrap("ocg_wasm_query", "number", [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]),
      drainLogs: mod.cwrap("ocg_wasm_drain_logs", "number", ["number"]),
    };
  }

  withCString(str, fn) {
    const bytes = this.encoder.encode(str);
    const ptr = this.mod._malloc(bytes.length + 1);
    try {
      this.mod.HEAPU8.set(bytes, ptr);
      this.mod.HEAPU8[ptr + bytes.length] = 0;
      return fn(ptr, bytes.length);
    } finally {
      this.mod._free(ptr);
    }
  }

  withBytes(bytes, fn) {
    const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    const ptr = this.mod._malloc(Math.max(1, u8.length));
    try {
      if (u8.length > 0) {
        this.mod.HEAPU8.set(u8, ptr);
      }
      return fn(ptr, u8.length);
    } finally {
      this.mod._free(ptr);
    }
  }

  readOutBytes(callFn) {
    const lenPtr = this.mod._malloc(4);
    try {
      this.mod.HEAPU32[lenPtr >> 2] = 0;
      const dataPtr = callFn(lenPtr);
      const len = this.mod.HEAPU32[lenPtr >> 2];
      if (!dataPtr || len === 0) {
        return new Uint8Array(0);
      }
      return this.mod.HEAPU8.slice(dataPtr, dataPtr + len);
    } finally {
      this.mod._free(lenPtr);
    }
  }

  createContext() {
    const ctx = this.api.createContext();
    assert.ok(ctx !== 0, "ocg_wasm_create_context must return non-null pointer");
    return ctx;
  }

  destroyContext(ctx) {
    this.api.destroyContext(ctx);
  }

  registerCard(ctx, card) {
    const setcode = BigInt(card.setcode ?? 0);
    const setcodeLo = Number(setcode & 0xffffffffn);
    const setcodeHi = Number((setcode >> 32n) & 0xffffffffn);
    const race = BigInt(card.race ?? 0);
    const raceLo = Number(race & 0xffffffffn);
    const raceHi = Number((race >> 32n) & 0xffffffffn);

    this.api.registerCard(
      ctx,
      card.code >>> 0,
      (card.alias ?? 0) >>> 0,
      setcodeLo >>> 0,
      setcodeHi >>> 0,
      card.type >>> 0,
      card.atk | 0,
      card.def | 0,
      (card.level ?? 0) >>> 0,
      (card.lscale ?? 0) >>> 0,
      (card.rscale ?? 0) >>> 0,
      raceLo >>> 0,
      raceHi >>> 0,
      (card.attribute ?? 0) >>> 0
    );
  }

  registerScript(ctx, name, contentBytes) {
    this.withCString(name, (namePtr) => {
      this.withBytes(contentBytes, (dataPtr, dataLen) => {
        this.api.registerScript(ctx, namePtr, dataPtr, dataLen);
      });
    });
  }

  createDuel(ctx, opts = {}) {
    const seed = BigInt(opts.seed ?? 0x123456789abcdef1n);
    const seedLo = Number(seed & 0xffffffffn);
    const seedHi = Number((seed >> 32n) & 0xffffffffn);
    const flags = BigInt(opts.flags ?? (DUEL_MODE_MR5 | DUEL_PSEUDO_SHUFFLE));
    const flagsLo = Number(flags & 0xffffffffn);
    const flagsHi = Number((flags >> 32n) & 0xffffffffn);

    return this.api.createDuel(
      ctx,
      seedLo >>> 0,
      seedHi >>> 0,
      flagsLo >>> 0,
      flagsHi >>> 0,
      opts.team1Lp ?? 8000,
      opts.team1StartHand ?? 5,
      opts.team1Draw ?? 1,
      opts.team2Lp ?? 8000,
      opts.team2StartHand ?? 5,
      opts.team2Draw ?? 1
    );
  }

  addCard(ctx, { team, code, codeAlias = 0, con = team, loc, seq = 0, pos }) {
    this.api.addCard(ctx, team, code >>> 0, codeAlias >>> 0, con, loc, seq >>> 0, pos >>> 0);
  }

  startDuel(ctx) {
    this.api.startDuel(ctx);
  }

  process(ctx) {
    return this.api.process(ctx);
  }

  getMessageBytes(ctx) {
    return this.readOutBytes((lenPtr) => this.api.getMessage(ctx, lenPtr));
  }

  setResponse(ctx, bytes) {
    this.withBytes(bytes, (ptr, len) => {
      this.api.setResponse(ctx, ptr, len);
    });
  }

  queryCount(ctx, team, loc) {
    return this.api.queryCount(ctx, team, loc) >>> 0;
  }

  queryFieldInfo(ctx) {
    return this.readOutBytes((lenPtr) => this.api.queryFieldInfo(ctx, lenPtr));
  }

  queryLocation(ctx, flags, con, loc) {
    return this.readOutBytes((lenPtr) =>
      this.api.queryLocation(ctx, flags >>> 0, con, loc >>> 0, lenPtr)
    );
  }

  queryCard(ctx, flags, con, loc, seq, overlaySeq = 0) {
    return this.readOutBytes((lenPtr) =>
      this.api.queryCard(ctx, flags >>> 0, con, loc >>> 0, seq >>> 0, overlaySeq >>> 0, lenPtr)
    );
  }

  drainLogs(ctx) {
    const ptr = this.api.drainLogs(ctx);
    const jsonText = this.mod.UTF8ToString(ptr);
    return JSON.parse(jsonText);
  }
}

class BinaryReader {
  constructor(bytes) {
    this.bytes = bytes;
    this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    this.pos = 0;
  }
  u8() {
    const v = this.view.getUint8(this.pos);
    this.pos += 1;
    return v;
  }
  u16() {
    const v = this.view.getUint16(this.pos, true);
    this.pos += 2;
    return v;
  }
  u32() {
    const v = this.view.getUint32(this.pos, true);
    this.pos += 4;
    return v;
  }
}

function splitFramedMessages(buf) {
  const frames = [];
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  let offset = 0;
  while (offset + 4 <= buf.byteLength) {
    const len = view.getUint32(offset, true);
    offset += 4;
    assert.ok(offset + len <= buf.byteLength, `Invalid message frame len=${len}`);
    const payload = buf.subarray(offset, offset + len);
    offset += len;
    frames.push({ msgId: payload[0], payload });
  }
  assert.equal(offset, buf.byteLength, "Trailing bytes in OCG_DuelGetMessage buffer");
  return frames;
}

function parseDrawMessage(payload) {
  const r = new BinaryReader(payload);
  const msgId = r.u8();
  assert.equal(msgId, MSG_DRAW);
  const player = r.u8();
  const count = r.u32();
  const cards = [];
  for (let i = 0; i < count; i++) {
    cards.push({ code: r.u32(), position: r.u32() });
  }
  return { player, cards };
}

function parseIdleCmdMessage(payload) {
  const r = new BinaryReader(payload);
  const msgId = r.u8();
  assert.equal(msgId, MSG_SELECT_IDLECMD);
  const player = r.u8();
  const readU32SeqCards = () => {
    const n = r.u32();
    const arr = [];
    for (let i = 0; i < n; i++) {
      arr.push({ code: r.u32(), con: r.u8(), loc: r.u8(), seq: r.u32() });
    }
    return arr;
  };
  const readU8SeqCards = () => {
    const n = r.u32();
    const arr = [];
    for (let i = 0; i < n; i++) {
      arr.push({ code: r.u32(), con: r.u8(), loc: r.u8(), seq: r.u8() });
    }
    return arr;
  };
  const summonable = readU32SeqCards();
  const spsummonable = readU32SeqCards();
  const repositionable = readU8SeqCards();
  const msetable = readU32SeqCards();
  const ssetable = readU32SeqCards();
  const actN = r.u32();
  const activatable = [];
  for (let i = 0; i < actN; i++) {
    const code = r.u32();
    const con = r.u8();
    const loc = r.u8();
    const seq = r.u32();
    r.u32(); // desc low
    r.u32(); // desc high
    const clientMode = r.u8();
    activatable.push({ code, con, loc, seq, clientMode });
  }
  const toBp = Boolean(r.u8());
  const toEp = Boolean(r.u8());
  const canShuffle = Boolean(r.u8());
  return {
    player,
    summonable,
    spsummonable,
    repositionable,
    msetable,
    ssetable,
    activatable,
    toBp,
    toEp,
    canShuffle,
  };
}

function packInt32(val) {
  const buf = new Uint8Array(4);
  new DataView(buf.buffer).setInt32(0, val, true);
  return buf;
}

function registerCoreAndRoesScripts(client, ctx) {
  const cardScriptsDir = path.join(REPO_ROOT, "roes/vendor/CardScripts");
  let count = 0;

  for (const entry of fs.readdirSync(cardScriptsDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".lua")) {
      const data = fs.readFileSync(path.join(cardScriptsDir, entry.name));
      client.registerScript(ctx, entry.name, data);
      count++;
    }
  }

  const extraScripts = [
    path.join(cardScriptsDir, "unofficial/proc_unofficial.lua"),
    path.join(cardScriptsDir, "official/c32807846.lua"), // Reinforcement of the Army
    path.join(cardScriptsDir, "official/c2460565.lua"), // Marauding Captain
  ];
  for (const scriptPath of extraScripts) {
    assert.ok(fs.existsSync(scriptPath), `Missing script: ${scriptPath}`);
    client.registerScript(ctx, path.basename(scriptPath), fs.readFileSync(scriptPath));
    count++;
  }

  const roesScriptsDir = path.join(REPO_ROOT, "roes/scripts");
  for (const entry of fs.readdirSync(roesScriptsDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".lua")) {
      const data = fs.readFileSync(path.join(roesScriptsDir, entry.name));
      client.registerScript(ctx, entry.name, data);
      count++;
    }
  }

  return count;
}

function registerCards(client, ctx) {
  const manifestPath = path.join(REPO_ROOT, "roes/data/roes_manifest.json");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  for (const c of manifest.cards) {
    client.registerCard(ctx, {
      code: c.passcode,
      alias: c.alias ?? 0,
      setcode: c.setcode ?? 0,
      type: c.type,
      atk: c.atk ?? 0,
      def: c.def ?? 0,
      level: c.level ?? 0,
      lscale: c.lscale ?? 0,
      rscale: c.rscale ?? 0,
      race: c.race ?? 0,
      attribute: c.attribute ?? 0,
    });
  }

  // Official cards (values verified against BabelCDB/cards.cdb)
  const officialCards = [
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
  for (const card of officialCards) {
    client.registerCard(ctx, card);
  }
  return manifest.cards.length + officialCards.length;
}

async function main() {
  assert.ok(fs.existsSync(WASM_MJS_PATH), `Missing built WASM wrapper at ${WASM_MJS_PATH}`);
  const { default: createOcgCore } = await import(WASM_MJS_PATH);
  const mod = await createOcgCore();
  const client = new OcgWasmClient(mod);

  const ctx = client.createContext();
  try {
    const scriptCount = registerCoreAndRoesScripts(client, ctx);
    const cardCount = registerCards(client, ctx);
    console.log(`Registered ${scriptCount} scripts and ${cardCount} cards in-memory (zero sqlite3).`);

    // --- Test 1: Start a ROES + official duel, verify MSG_START / MSG_DRAW / MSG_SELECT_IDLECMD + summon ---
    const createStatus = client.createDuel(ctx, {
      seed: 0x111111222222n,
      flags: DUEL_MODE_MR5 | DUEL_PSEUDO_SHUFFLE,
      team1Lp: 8000,
      team1StartHand: 4,
      team1Draw: 1,
      team2Lp: 8000,
      team2StartHand: 5,
      team2Draw: 1,
    });
    assert.equal(
      createStatus,
      OCG_DUEL_CREATION_SUCCESS,
      `OCG_CreateDuel failed with status=${createStatus}`
    );

    // Put En Sabah Nur (990400001) directly in hand + Apocalypse (990400002), ROTA, Marauding Captain, Dark Magician in Deck
    client.addCard(ctx, {
      team: 0,
      code: 990400001, // En Sabah Nur
      loc: LOCATION_HAND,
      seq: 0,
      pos: POS_FACEDOWN_DEFENSE,
    });
    const p0Deck = [990400002, 32807846, 2460565, 46986414, 46986414, 46986414];
    for (let i = 0; i < p0Deck.length; i++) {
      client.addCard(ctx, {
        team: 0,
        code: p0Deck[i],
        loc: LOCATION_DECK,
        seq: i,
        pos: POS_FACEDOWN_DEFENSE,
      });
    }
    client.addCard(ctx, {
      team: 0,
      code: 990400003, // Eson the Searcher (tests >32-bit Celestial race_hi)
      loc: LOCATION_DECK,
      seq: p0Deck.length,
      pos: POS_FACEDOWN_DEFENSE,
    });

    for (let i = 0; i < 6; i++) {
      client.addCard(ctx, {
        team: 1,
        code: 46986414, // Dark Magician
        loc: LOCATION_DECK,
        seq: i,
        pos: POS_FACEDOWN_DEFENSE,
      });
    }

    client.startDuel(ctx);

    const allFrames = [];
    let idleMsg = null;
    for (let step = 0; step < 32; step++) {
      const status = client.process(ctx);
      const buf = client.getMessageBytes(ctx);
      const frames = splitFramedMessages(buf);
      allFrames.push(...frames);

      const lastPrompt = frames.find(
        (f) => f.msgId === MSG_SELECT_IDLECMD || f.msgId === MSG_SELECT_CHAIN
      );
      if (status === OCG_DUEL_STATUS_AWAITING && lastPrompt) {
        if (lastPrompt.msgId === MSG_SELECT_CHAIN) {
          client.setResponse(ctx, packInt32(-1));
          continue;
        }
        idleMsg = parseIdleCmdMessage(lastPrompt.payload);
        break;
      }
      assert.notEqual(status, OCG_DUEL_STATUS_END, "Duel ended unexpectedly before MSG_SELECT_IDLECMD");
    }

    const msgIds = allFrames.map((f) => f.msgId);
    assert.ok(msgIds.includes(MSG_DRAW), `Expected MSG_DRAW in ${JSON.stringify(msgIds)}`);
    assert.ok(msgIds.includes(MSG_NEW_TURN), `Expected MSG_NEW_TURN in ${JSON.stringify(msgIds)}`);
    assert.ok(msgIds.includes(MSG_NEW_PHASE), `Expected MSG_NEW_PHASE in ${JSON.stringify(msgIds)}`);
    assert.ok(
      msgIds.includes(MSG_SELECT_IDLECMD),
      `Expected MSG_SELECT_IDLECMD in ${JSON.stringify(msgIds)}`
    );
    assert.ok(idleMsg !== null, "Expected MSG_SELECT_IDLECMD prompt");

    const drawFrames = allFrames
      .filter((f) => f.msgId === MSG_DRAW)
      .map((f) => parseDrawMessage(f.payload));
    assert.equal(drawFrames.length, 2, "Expected opening MSG_DRAW for both players");
    assert.equal(drawFrames[0].cards.length, 4);
    assert.equal(drawFrames[1].cards.length, 5);

    // Verify query APIs
    assert.equal(client.queryCount(ctx, 0, LOCATION_HAND), 5);
    assert.equal(client.queryCount(ctx, 1, LOCATION_HAND), 5);
    assert.ok(client.queryFieldInfo(ctx).byteLength > 0, "queryFieldInfo should return bytes");
    const handQuery = client.queryLocation(
      ctx,
      QUERY_CODE | QUERY_POSITION | QUERY_TYPE | QUERY_ATTACK | QUERY_DEFENSE,
      0,
      LOCATION_HAND
    );
    assert.ok(handQuery.byteLength > 4, "queryLocation(LOCATION_HAND) should return card records");
    const cardQuery = client.queryCard(ctx, QUERY_CODE | QUERY_ATTACK, 0, LOCATION_HAND, 0);
    assert.ok(cardQuery.byteLength >= 8, "queryCard(0, HAND, 0) should return card data");

    // Normal Summon En Sabah Nur (990400001) to execute ROES Lua script (c990400001.lua -> roes_lib.lua -> roes_constants.lua)
    const nurIdx = idleMsg.summonable.findIndex((c) => c.code === 990400001);
    assert.ok(nurIdx >= 0, "En Sabah Nur (990400001) must be summonable from hand");
    client.setResponse(ctx, packInt32((nurIdx << 16) | 0));

    let summonedNur = false;
    const summonMsgIds = [];
    for (let step = 0; step < 32; step++) {
      const status = client.process(ctx);
      const buf = client.getMessageBytes(ctx);
      const frames = splitFramedMessages(buf);
      summonMsgIds.push(...frames.map((f) => f.msgId));
      if (frames.some((f) => f.msgId === MSG_SUMMONING || f.msgId === MSG_SUMMONED)) {
        summonedNur = true;
      }
      if (status === OCG_DUEL_STATUS_AWAITING) {
        const prompt = frames[frames.length - 1];
        if (prompt.msgId === MSG_SELECT_EFFECTYN || prompt.msgId === MSG_SELECT_YESNO) {
          client.setResponse(ctx, packInt32(1));
        } else if (prompt.msgId === MSG_SELECT_OPTION) {
          client.setResponse(ctx, packInt32(0));
        } else if (prompt.msgId === MSG_SELECT_CARD) {
          // Select first card: [type=0, count=1, idx=0]
          const resp = new Uint8Array(12);
          const dv = new DataView(resp.buffer);
          dv.setInt32(0, 0, true);
          dv.setUint32(4, 1, true);
          dv.setUint32(8, 0, true);
          client.setResponse(ctx, resp);
        } else if (prompt.msgId === MSG_SELECT_CHAIN) {
          client.setResponse(ctx, packInt32(-1));
        } else if (prompt.msgId === MSG_SELECT_IDLECMD) {
          break;
        } else if (prompt.msgId === MSG_SELECT_POSITION) {
          client.setResponse(ctx, packInt32(0x1));
        } else if (prompt.msgId === MSG_SELECT_PLACE) {
          // Select first available MZONE on player 0 (slot 0)
          client.setResponse(ctx, new Uint8Array([0, LOCATION_MZONE, 0]));
        } else {
          throw new Error(`Unhandled prompt msgId=${prompt.msgId}`);
        }
      }
      if (status === OCG_DUEL_STATUS_END) break;
    }
    assert.ok(
      summonedNur,
      `Expected MSG_SUMMONING/MSG_SUMMONED for En Sabah Nur; got msgIds=${JSON.stringify(summonMsgIds)}`
    );
    assert.equal(client.queryCount(ctx, 0, LOCATION_MZONE), 1, "En Sabah Nur should be on MZONE");

    const cleanLogs = client.drainLogs(ctx);
    const errorLogs = cleanLogs.filter((l) => l.type === OCG_LOG_TYPE_ERROR);
    assert.equal(
      errorLogs.length,
      0,
      `Expected zero Lua errors in normal duel, got: ${JSON.stringify(errorLogs)}`
    );
    assert.deepEqual(client.drainLogs(ctx), [], "Logs must be cleared after drainLogs");
    console.log(
      `Test 1 passed: MSG_DRAW/MSG_NEW_TURN/MSG_NEW_PHASE/MSG_SELECT_IDLECMD verified, En Sabah Nur summoned & searched with 0 Lua errors.`
    );

    // --- Test 2: Deliberately broken Lua script must produce a non-empty Lua error log ---
    const brokenCode = 99999999;
    client.registerCard(ctx, {
      code: brokenCode,
      type: 33,
      atk: 1000,
      def: 1000,
      level: 4,
      race: 1,
      attribute: 1,
    });
    client.registerScript(
      ctx,
      `c${brokenCode}.lua`,
      new TextEncoder().encode("function s.initial_effect(c\n  -- intentional syntax error\n")
    );

    const brokenStatus = client.createDuel(ctx, {
      seed: 0xdeadbeef1234n,
      flags: DUEL_MODE_MR5,
      team1Lp: 8000,
      team1StartHand: 0,
      team1Draw: 0,
      team2Lp: 8000,
      team2StartHand: 0,
      team2Draw: 0,
    });
    assert.equal(brokenStatus, OCG_DUEL_CREATION_SUCCESS);

    client.addCard(ctx, {
      team: 0,
      code: brokenCode,
      loc: LOCATION_HAND,
      seq: 0,
      pos: POS_FACEDOWN_DEFENSE,
    });
    client.startDuel(ctx);
    client.process(ctx);

    const brokenLogs = client.drainLogs(ctx);
    const brokenErrors = brokenLogs.filter((l) => l.type === OCG_LOG_TYPE_ERROR);
    assert.ok(
      brokenErrors.length > 0 && brokenErrors.some((l) => l.text.length > 0),
      `Expected non-empty Lua syntax error log, got: ${JSON.stringify(brokenLogs)}`
    );
    assert.deepEqual(client.drainLogs(ctx), [], "Broken duel logs must clear on drain");
    console.log(`Test 2 passed: Broken Lua script triggered error log: "${brokenErrors[0].text}"`);
  } finally {
    client.destroyContext(ctx);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
