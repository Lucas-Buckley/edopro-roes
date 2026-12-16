/**
 * WASM Duel Host wrapping studio/web/public/runtime/ocgcore.mjs + ocgcore.wasm.
 *
 * Supports:
 * 1. Browser-hosted multiplayer rooms speaking native EDOPro CTOS_* / STOC_* packets.
 * 2. Local Solo / Dual-Seat sandbox duels via runDualSeatSandbox(deck0, deck1).
 * 3. In-memory card & Lua script registration including lua-core.zip extraction.
 */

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
  DERR_EXTRACOUNT,
  DERR_MAINCOUNT,
  DERR_SIDECOUNT,
  DUEL_STAGE_BEGIN,
  DUEL_STAGE_DUELING,
  DUEL_STAGE_END,
  DUEL_STAGE_FINGER,
  DUEL_STAGE_FIRSTGO,
  EDOPRO_CLIENT_VERSION,
  ERRMSG_DECKERROR,
  ERRMSG_JOINERROR,
  ERRMSG_VERERROR2,
  JERR_PASSWORD,
  JERR_UNABLE,
  NETPLAYER_TYPE_OBSERVER,
  PLAYERCHANGE_LEAVE,
  PLAYERCHANGE_NOTREADY,
  PLAYERCHANGE_OBSERVE,
  PLAYERCHANGE_READY,
  PacketStreamReader,
  SERVER_HANDSHAKE,
  STOC_CHAT2_PTYPE_DUELIST,
  STOC_CHAT2_PTYPE_OBS,
  STOC_GAME_MSG,
  createDefaultHostInfo,
  decodeCtosChat,
  decodeCtosCreateGame,
  decodeCtosHandResult,
  decodeCtosHsKick,
  decodeCtosJoinGame,
  decodeCtosPlayerInfo,
  decodeCtosTpResult,
  decodeCtosUpdateDeck,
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
  encodeStocTypeChange,
  versionsEqual,
  type HostInfo,
} from "./edoproProtocol.ts";
import {
  DUEL_MODE_MR5,
  DUEL_PSEUDO_SHUFFLE,
  HINT_CODE,
  HINT_EVENT,
  HINT_MESSAGE,
  HINT_NUMBER,
  HINT_OPSELECTED,
  HINT_RACE,
  HINT_ATTRIB,
  HINT_SELECTMSG,
  HINT_EFFECT,
  HINT_ZONE,
  LOCATION_DECK,
  LOCATION_EXTRA,
  LOCATION_GRAVE,
  LOCATION_HAND,
  LOCATION_MZONE,
  LOCATION_OVERLAY,
  LOCATION_SZONE,
  MSG_ANNOUNCE_ATTRIB,
  MSG_ANNOUNCE_CARD,
  MSG_ANNOUNCE_NUMBER,
  MSG_ANNOUNCE_RACE,
  MSG_CHAINED,
  MSG_CHAIN_END,
  MSG_CHAIN_SOLVED,
  MSG_CONFIRM_CARDS,
  MSG_DAMAGE_STEP_END,
  MSG_DAMAGE_STEP_START,
  MSG_DRAW,
  MSG_FLIPSUMMONED,
  MSG_FLIPSUMMONING,
  MSG_HINT,
  MSG_MISSED_EFFECT,
  MSG_MOVE,
  MSG_NEW_PHASE,
  MSG_NEW_TURN,
  MSG_POS_CHANGE,
  MSG_RETRY,
  MSG_ROCK_PAPER_SCISSORS,
  MSG_SELECT_BATTLECMD,
  MSG_SELECT_CARD,
  MSG_SELECT_CHAIN,
  MSG_SELECT_COUNTER,
  MSG_SELECT_DISFIELD,
  MSG_SELECT_EFFECTYN,
  MSG_SELECT_IDLECMD,
  MSG_SELECT_OPTION,
  MSG_SELECT_PLACE,
  MSG_SELECT_POSITION,
  MSG_SELECT_SUM,
  MSG_SELECT_TRIBUTE,
  MSG_SELECT_UNSELECT_CARD,
  MSG_SELECT_YESNO,
  MSG_SET,
  MSG_SHUFFLE_EXTRA,
  MSG_SHUFFLE_HAND,
  MSG_SORT_CARD,
  MSG_SORT_CHAIN,
  MSG_SPSUMMONED,
  MSG_SPSUMMONING,
  MSG_START,
  MSG_SUMMONED,
  MSG_SWAP,
  MSG_SWAP_GRAVE_DECK,
  MSG_TAG_SWAP,
  MSG_UPDATE_CARD,
  MSG_UPDATE_DATA,
  MSG_WAITING,
  MSG_WIN,
  POS_FACEDOWN,
  POS_FACEDOWN_DEFENSE,
  POS_FACEUP,
  QUERY_ALIAS,
  QUERY_ATTACK,
  QUERY_ATTRIBUTE,
  QUERY_BASE_ATTACK,
  QUERY_BASE_DEFENSE,
  QUERY_CODE,
  QUERY_DEFENSE,
  QUERY_END,
  QUERY_IS_HIDDEN,
  QUERY_IS_PUBLIC,
  QUERY_LEVEL,
  QUERY_LINK,
  QUERY_LSCALE,
  QUERY_POSITION,
  QUERY_RACE,
  QUERY_RANK,
  QUERY_REFRESH_DEFAULT,
  QUERY_REFRESH_FIELD_DEFAULT,
  QUERY_RSCALE,
  QUERY_STATUS,
  QUERY_TYPE,
  TYPE_EXTRA_DECK,
  createInitialDuelBoardState,
  parseOcgMessage,
  reduceDuelBoardState,
  type DuelBoardState,
} from "./ocgMessages.ts";

export const OCG_DUEL_CREATION_SUCCESS = 0;
export const OCG_DUEL_STATUS_END = 0;
export const OCG_DUEL_STATUS_AWAITING = 1;
export const OCG_DUEL_STATUS_CONTINUE = 2;

export interface OcgCoreWasmModule {
  HEAPU8: Uint8Array;
  HEAPU32: Uint32Array;
  _malloc(size: number): number;
  _free(ptr: number): void;
  UTF8ToString(ptr: number): string;
  cwrap(
    ident: string,
    returnType: string | null,
    argTypes: string[]
  ): (...args: number[]) => number;
}

export interface CardRegistrationInput {
  code?: number;
  passcode?: number;
  alias?: number;
  setcode?: bigint | number;
  type: number;
  atk?: number;
  attack?: number;
  def?: number;
  defense?: number;
  linkMarker?: number;
  level?: number;
  lscale?: number | null;
  rscale?: number | null;
  race?: bigint | number;
  attribute?: number;
}

export interface DeckList {
  main: number[];
  extra: number[];
  side?: number[];
}

export interface WasmLogEntry {
  type: number;
  text: string;
}

export interface EmittedStocPacket {
  target: string; // peerId
  proto: number;
  payload: Uint8Array;
  framed: Uint8Array;
}

export interface WasmDuelHostOptions {
  wasmModule?: OcgCoreWasmModule;
  wasmUrl?: string;
  hostInfo?: Partial<HostInfo>;
  strictVersionCheck?: boolean;
  seed?: bigint;
  onEmitPacket?: (packet: EmittedStocPacket) => void;
}

interface PeerState {
  peerId: string;
  name: string;
  type: number; // 0..5 for duelist seats, 7 for observer, 0xff unset
  ready: boolean;
  state: number; // expected next CTOS_* or 0xff
  deck: DeckList;
  reader: PacketStreamReader;
}

interface RawOcgApi {
  createContext: () => number;
  destroyContext: (ctx: number) => void;
  clearCards: (ctx: number) => void;
  clearScripts: (ctx: number) => void;
  registerCard: (
    ctx: number,
    code: number,
    alias: number,
    setcodeLo: number,
    setcodeHi: number,
    type: number,
    atk: number,
    defOrLink: number,
    level: number,
    lscale: number,
    rscale: number,
    raceLo: number,
    raceHi: number,
    attribute: number
  ) => void;
  registerScript: (ctx: number, namePtr: number, dataPtr: number, len: number) => void;
  loadScript: (ctx: number, namePtr: number, dataPtr: number, len: number) => number;
  createDuel: (
    ctx: number,
    seedLo: number,
    seedHi: number,
    flagsLo: number,
    flagsHi: number,
    t1Lp: number,
    t1StartHand: number,
    t1Draw: number,
    t2Lp: number,
    t2StartHand: number,
    t2Draw: number
  ) => number;
  addCard: (
    ctx: number,
    team: number,
    code: number,
    codeAlias: number,
    con: number,
    loc: number,
    seq: number,
    pos: number
  ) => void;
  startDuel: (ctx: number) => void;
  process: (ctx: number) => number;
  getMessage: (ctx: number, outLenPtr: number) => number;
  setResponse: (ctx: number, dataPtr: number, len: number) => void;
  queryCount: (ctx: number, team: number, loc: number) => number;
  queryFieldInfo: (ctx: number, outLenPtr: number) => number;
  queryLocation: (
    ctx: number,
    flags: number,
    con: number,
    loc: number,
    outLenPtr: number
  ) => number;
  queryCard: (
    ctx: number,
    flags: number,
    con: number,
    loc: number,
    seq: number,
    overlaySeq: number,
    outLenPtr: number
  ) => number;
  drainLogs: (ctx: number) => number;
}

const PRIVATE_QUERY_MASK =
  QUERY_CODE |
  QUERY_ALIAS |
  QUERY_TYPE |
  QUERY_LEVEL |
  QUERY_RANK |
  QUERY_ATTRIBUTE |
  QUERY_RACE |
  QUERY_ATTACK |
  QUERY_DEFENSE |
  QUERY_BASE_ATTACK |
  QUERY_BASE_DEFENSE |
  QUERY_STATUS |
  QUERY_LSCALE |
  QUERY_RSCALE |
  QUERY_LINK;

const utf8Encoder = new TextEncoder();

class OcgWasmBridge {
  private readonly mod: OcgCoreWasmModule;
  private readonly api: RawOcgApi;

  constructor(mod: OcgCoreWasmModule) {
    this.mod = mod;
    this.api = {
      createContext: mod.cwrap("ocg_wasm_create_context", "number", []) as () => number,
      destroyContext: mod.cwrap("ocg_wasm_destroy_context", null, ["number"]) as (
        ctx: number
      ) => void,
      clearCards: mod.cwrap("ocg_wasm_clear_cards", null, ["number"]) as (ctx: number) => void,
      clearScripts: mod.cwrap("ocg_wasm_clear_scripts", null, ["number"]) as (
        ctx: number
      ) => void,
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
      ]) as RawOcgApi["registerCard"],
      registerScript: mod.cwrap("ocg_wasm_register_script", null, [
        "number",
        "number",
        "number",
        "number",
      ]) as RawOcgApi["registerScript"],
      loadScript: mod.cwrap("ocg_wasm_load_script", "number", [
        "number",
        "number",
        "number",
        "number",
      ]) as RawOcgApi["loadScript"],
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
      ]) as RawOcgApi["createDuel"],
      addCard: mod.cwrap("ocg_wasm_add_card", null, [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]) as RawOcgApi["addCard"],
      startDuel: mod.cwrap("ocg_wasm_start_duel", null, ["number"]) as (ctx: number) => void,
      process: mod.cwrap("ocg_wasm_process", "number", ["number"]) as (ctx: number) => number,
      getMessage: mod.cwrap("ocg_wasm_get_message", "number", ["number", "number"]) as (
        ctx: number,
        outLenPtr: number
      ) => number,
      setResponse: mod.cwrap("ocg_wasm_set_response", null, ["number", "number", "number"]) as (
        ctx: number,
        dataPtr: number,
        len: number
      ) => void,
      queryCount: mod.cwrap("ocg_wasm_query_count", "number", ["number", "number", "number"]) as (
        ctx: number,
        team: number,
        loc: number
      ) => number,
      queryFieldInfo: mod.cwrap("ocg_wasm_query_field_info", "number", ["number", "number"]) as (
        ctx: number,
        outLenPtr: number
      ) => number,
      queryLocation: mod.cwrap("ocg_wasm_query_location", "number", [
        "number",
        "number",
        "number",
        "number",
        "number",
      ]) as RawOcgApi["queryLocation"],
      queryCard: mod.cwrap("ocg_wasm_query", "number", [
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
        "number",
      ]) as RawOcgApi["queryCard"],
      drainLogs: mod.cwrap("ocg_wasm_drain_logs", "number", ["number"]) as (ctx: number) => number,
    };
  }

  private withCString<T>(str: string, fn: (ptr: number, len: number) => T): T {
    const bytes = utf8Encoder.encode(str);
    const ptr = this.mod._malloc(bytes.length + 1);
    try {
      this.mod.HEAPU8.set(bytes, ptr);
      this.mod.HEAPU8[ptr + bytes.length] = 0;
      return fn(ptr, bytes.length);
    } finally {
      this.mod._free(ptr);
    }
  }

  private withBytes<T>(bytes: Uint8Array, fn: (ptr: number, len: number) => T): T {
    const ptr = this.mod._malloc(Math.max(1, bytes.byteLength));
    try {
      if (bytes.byteLength > 0) {
        this.mod.HEAPU8.set(bytes, ptr);
      }
      return fn(ptr, bytes.byteLength);
    } finally {
      this.mod._free(ptr);
    }
  }

  private readOutBytes(callFn: (lenPtr: number) => number): Uint8Array {
    const lenPtr = this.mod._malloc(4);
    try {
      this.mod.HEAPU32[lenPtr >> 2] = 0;
      const dataPtr = callFn(lenPtr);
      const len = this.mod.HEAPU32[lenPtr >> 2]!;
      if (!dataPtr || len === 0) {
        return new Uint8Array(0);
      }
      return this.mod.HEAPU8.slice(dataPtr, dataPtr + len);
    } finally {
      this.mod._free(lenPtr);
    }
  }

  createContext(): number {
    return this.api.createContext();
  }

  destroyContext(ctx: number): void {
    this.api.destroyContext(ctx);
  }

  clearCards(ctx: number): void {
    this.api.clearCards(ctx);
  }

  clearScripts(ctx: number): void {
    this.api.clearScripts(ctx);
  }

  registerCard(ctx: number, card: CardRegistrationInput): void {
    const code = (card.code ?? card.passcode ?? 0) >>> 0;
    const setcode = BigInt(card.setcode ?? 0);
    const setcodeLo = Number(setcode & 0xffffffffn) >>> 0;
    const setcodeHi = Number((setcode >> 32n) & 0xffffffffn) >>> 0;
    const race = BigInt(card.race ?? 0);
    const raceLo = Number(race & 0xffffffffn) >>> 0;
    const raceHi = Number((race >> 32n) & 0xffffffffn) >>> 0;
    const defOrLink = (card.def ?? card.defense ?? card.linkMarker ?? 0) | 0;

    this.api.registerCard(
      ctx,
      code,
      (card.alias ?? 0) >>> 0,
      setcodeLo,
      setcodeHi,
      card.type >>> 0,
      (card.atk ?? card.attack ?? 0) | 0,
      defOrLink,
      (card.level ?? 0) >>> 0,
      (card.lscale ?? 0) >>> 0,
      (card.rscale ?? 0) >>> 0,
      raceLo,
      raceHi,
      (card.attribute ?? 0) >>> 0
    );
  }

  registerScript(ctx: number, name: string, bytes: Uint8Array): void {
    this.withCString(name, (namePtr) => {
      this.withBytes(bytes, (dataPtr, dataLen) => {
        this.api.registerScript(ctx, namePtr, dataPtr, dataLen);
      });
    });
  }

  createDuel(
    ctx: number,
    seed: bigint,
    flags: bigint,
    team1Lp: number,
    team1Hand: number,
    team1Draw: number,
    team2Lp: number,
    team2Hand: number,
    team2Draw: number
  ): number {
    const seedLo = Number(seed & 0xffffffffn) >>> 0;
    const seedHi = Number((seed >> 32n) & 0xffffffffn) >>> 0;
    const flagsLo = Number(flags & 0xffffffffn) >>> 0;
    const flagsHi = Number((flags >> 32n) & 0xffffffffn) >>> 0;
    return this.api.createDuel(
      ctx,
      seedLo,
      seedHi,
      flagsLo,
      flagsHi,
      team1Lp >>> 0,
      team1Hand >>> 0,
      team1Draw >>> 0,
      team2Lp >>> 0,
      team2Hand >>> 0,
      team2Draw >>> 0
    );
  }

  addCard(
    ctx: number,
    team: number,
    code: number,
    con: number,
    loc: number,
    seq: number,
    pos: number
  ): void {
    this.api.addCard(ctx, team, code >>> 0, 0, con, loc, seq >>> 0, pos >>> 0);
  }

  startDuel(ctx: number): void {
    this.api.startDuel(ctx);
  }

  process(ctx: number): number {
    return this.api.process(ctx);
  }

  getMessageBytes(ctx: number): Uint8Array {
    return this.readOutBytes((lenPtr) => this.api.getMessage(ctx, lenPtr));
  }

  setResponse(ctx: number, bytes: Uint8Array): void {
    this.withBytes(bytes, (ptr, len) => {
      this.api.setResponse(ctx, ptr, len);
    });
  }

  queryCount(ctx: number, team: number, loc: number): number {
    return this.api.queryCount(ctx, team, loc) >>> 0;
  }

  queryLocation(ctx: number, flags: number, con: number, loc: number): Uint8Array {
    return this.readOutBytes((lenPtr) =>
      this.api.queryLocation(ctx, flags >>> 0, con, loc >>> 0, lenPtr)
    );
  }

  queryCard(ctx: number, flags: number, con: number, loc: number, seq: number): Uint8Array {
    return this.readOutBytes((lenPtr) =>
      this.api.queryCard(ctx, flags >>> 0, con, loc >>> 0, seq >>> 0, 0, lenPtr)
    );
  }

  drainLogs(ctx: number): WasmLogEntry[] {
    const ptr = this.api.drainLogs(ctx);
    const jsonText = this.mod.UTF8ToString(ptr);
    return JSON.parse(jsonText) as WasmLogEntry[];
  }
}

async function inflateRawBytes(compressed: Uint8Array): Promise<Uint8Array> {
  if (typeof DecompressionStream === "undefined") {
    throw new Error("DecompressionStream is unavailable in this runtime");
  }
  const copy = new Uint8Array(compressed.byteLength);
  copy.set(compressed);
  const stream = new Blob([copy.buffer]).stream().pipeThrough(
    new DecompressionStream("deflate-raw") as unknown as TransformStream<Uint8Array, Uint8Array>
  );
  const res = new Response(stream);
  return new Uint8Array(await res.arrayBuffer());
}

/**
 * Extract stored (method 0) and deflate (method 8) entries from a ZIP archive using Web Standards.
 */
async function extractZipEntries(zipBytes: Uint8Array): Promise<Map<string, Uint8Array>> {
  const view = new DataView(zipBytes.buffer, zipBytes.byteOffset, zipBytes.byteLength);
  // Locate End of Central Directory (0x06054b50)
  let eocdOffset = -1;
  const minOffset = Math.max(0, zipBytes.byteLength - 65557);
  for (let i = zipBytes.byteLength - 22; i >= minOffset; i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocdOffset = i;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error("Invalid ZIP archive: EOCD signature not found");
  }

  const totalEntries = view.getUint16(eocdOffset + 10, true);
  const cdOffset = view.getUint32(eocdOffset + 16, true);
  const decoder = new TextDecoder();
  const files = new Map<string, Uint8Array>();

  let pos = cdOffset;
  for (let i = 0; i < totalEntries; i++) {
    if (view.getUint32(pos, true) !== 0x02014b50) {
      throw new Error(`Invalid ZIP central directory header at offset ${pos}`);
    }
    const method = view.getUint16(pos + 10, true);
    const compressedSize = view.getUint32(pos + 20, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    const localHeaderOffset = view.getUint32(pos + 42, true);
    const name = decoder.decode(zipBytes.subarray(pos + 46, pos + 46 + nameLen));
    pos += 46 + nameLen + extraLen + commentLen;

    if (name.endsWith("/")) {
      continue;
    }
    if (view.getUint32(localHeaderOffset, true) !== 0x04034b50) {
      throw new Error(`Invalid ZIP local file header at offset ${localHeaderOffset}`);
    }
    const localNameLen = view.getUint16(localHeaderOffset + 26, true);
    const localExtraLen = view.getUint16(localHeaderOffset + 28, true);
    const dataStart = localHeaderOffset + 30 + localNameLen + localExtraLen;
    const rawData = zipBytes.subarray(dataStart, dataStart + compressedSize);

    if (method === 0) {
      files.set(name, rawData.slice());
    } else if (method === 8) {
      files.set(name, await inflateRawBytes(rawData));
    } else {
      throw new Error(`Unsupported ZIP compression method ${method} for ${name}`);
    }
  }
  return files;
}

function splitRawOcgFrames(buf: Uint8Array): Uint8Array[] {
  const frames: Uint8Array[] = [];
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  let offset = 0;
  while (offset + 4 <= buf.byteLength) {
    const len = view.getUint32(offset, true);
    offset += 4;
    if (offset + len > buf.byteLength) {
      throw new RangeError(`Invalid OCG message frame length=${len}`);
    }
    frames.push(buf.slice(offset, offset + len));
    offset += len;
  }
  return frames;
}

/**
 * Redact private fields from a single Query block for opponent/observers,
 * matching CoreUtils::Query::GenerateBuffer(..., is_for_public_buffer=true, check_hidden=true).
 */
function redactSingleQueryForPublic(
  bytes: Uint8Array,
  startOffset: number,
  checkHidden: boolean,
  forPublic: boolean
): { redacted: Uint8Array; nextOffset: number } {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (startOffset + 2 > bytes.byteLength) {
    return { redacted: new Uint8Array(0), nextOffset: bytes.byteLength };
  }
  const firstSize = view.getUint16(startOffset, true);
  if (firstSize === 0) {
    return { redacted: new Uint8Array([0, 0]), nextOffset: startOffset + 2 };
  }

  let cursor = startOffset;
  const blocks: Array<{ flag: number; raw: Uint8Array }> = [];
  let isPublic = false;
  let position = 0;
  let isHidden = false;

  while (cursor + 2 <= bytes.byteLength) {
    const blockSize = view.getUint16(cursor, true);
    if (blockSize === 0) {
      break;
    }
    if (cursor + 2 + blockSize > bytes.byteLength || blockSize < 4) {
      break;
    }
    const flag = view.getUint32(cursor + 2, true);
    const raw = bytes.subarray(cursor, cursor + 2 + blockSize);
    blocks.push({ flag, raw });
    if (flag === QUERY_POSITION && blockSize >= 8) {
      position = view.getUint32(cursor + 6, true);
    } else if (flag === QUERY_IS_PUBLIC && blockSize >= 5) {
      isPublic = view.getUint8(cursor + 6) !== 0;
    } else if (flag === QUERY_IS_HIDDEN && blockSize >= 5) {
      isHidden = view.getUint8(cursor + 6) !== 0;
    }
    cursor += 2 + blockSize;
    if (flag === QUERY_END) {
      break;
    }
  }

  const mustBePublic = forPublic || (checkHidden && isHidden);
  const revealed = isPublic || (position & POS_FACEUP) !== 0;
  const kept: Uint8Array[] = [];
  let totalLen = 0;

  for (const b of blocks) {
    if (mustBePublic && !revealed && (b.flag & PRIVATE_QUERY_MASK) !== 0) {
      continue;
    }
    kept.push(b.raw);
    totalLen += b.raw.byteLength;
  }

  const out = new Uint8Array(totalLen);
  let writePos = 0;
  for (const chunk of kept) {
    out.set(chunk, writePos);
    writePos += chunk.byteLength;
  }
  return { redacted: out, nextOffset: cursor };
}

function redactQueryStreamForPublic(queryStream: Uint8Array): Uint8Array {
  if (queryStream.byteLength < 4) {
    return queryStream.slice();
  }
  const view = new DataView(queryStream.buffer, queryStream.byteOffset, queryStream.byteLength);
  const bodyLen = view.getUint32(0, true);
  const limit = Math.min(queryStream.byteLength, 4 + bodyLen);
  const chunks: Uint8Array[] = [];
  let totalBody = 0;
  let offset = 4;
  while (offset < limit) {
    const { redacted, nextOffset } = redactSingleQueryForPublic(queryStream, offset, true, true);
    chunks.push(redacted);
    totalBody += redacted.byteLength;
    if (nextOffset <= offset) {
      break;
    }
    offset = nextOffset;
  }
  const out = new Uint8Array(4 + totalBody);
  new DataView(out.buffer).setUint32(0, totalBody >>> 0, true);
  let pos = 4;
  for (const c of chunks) {
    out.set(c, pos);
    pos += c.byteLength;
  }
  return out;
}

function readLocInfoFromPayload(bytes: Uint8Array, offset: number): {
  controler: number;
  location: number;
  sequence: number;
  position: number;
  nextOffset: number;
} {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {
    controler: view.getUint8(offset),
    location: view.getUint8(offset + 1),
    sequence: view.getUint32(offset + 2, true),
    position: view.getUint32(offset + 6, true),
    nextOffset: offset + 10,
  };
}

function shuffleWithSeed<T>(arr: T[], seed: bigint): T[] {
  const copy = arr.slice();
  let state = seed === 0n ? 0x9e3779b97f4a7c15n : seed;
  for (let i = copy.length - 1; i > 0; i--) {
    state = (state + 0x9e3779b97f4a7c15n) & 0xffffffffffffffffn;
    let z = state;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & 0xffffffffffffffffn;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & 0xffffffffffffffffn;
    z = z ^ (z >> 31n);
    const j = Number(z % BigInt(i + 1));
    const tmp = copy[i]!;
    copy[i] = copy[j]!;
    copy[j] = tmp;
  }
  return copy;
}

export class WasmDuelHost {
  private readonly bridge: OcgWasmBridge;
  private readonly ctx: number;
  private readonly cardTypes = new Map<number, number>();
  private readonly peers = new Map<string, PeerState>();
  private homeSeats: Array<PeerState | null> = [null];
  private opposingSeats: Array<PeerState | null> = [null];
  private readonly observers = new Set<PeerState>();
  private hostPeerId: string | null = null;

  private hostInfo: HostInfo;
  private roomName = "EDOPro WASM Room";
  private roomPass = "";
  private duelStage = DUEL_STAGE_BEGIN;
  private handResult: [number, number] = [0, 0];
  private swapped = false;
  private curPlayer: [PeerState | null, PeerState | null] = [null, null];
  private awaitingPlayer: number | null = null;
  private duelActive = false;
  private strictVersionCheck: boolean;
  private seed: bigint;
  private onEmitPacket?: (packet: EmittedStocPacket) => void;
  private emittedQueue: EmittedStocPacket[] = [];
  private boardStates: [DuelBoardState, DuelBoardState] = [
    createInitialDuelBoardState(0),
    createInitialDuelBoardState(1),
  ];

  private constructor(mod: OcgCoreWasmModule, options: WasmDuelHostOptions = {}) {
    this.bridge = new OcgWasmBridge(mod);
    this.ctx = this.bridge.createContext();
    if (!this.ctx) {
      throw new Error("ocg_wasm_create_context returned null pointer");
    }
    this.hostInfo = createDefaultHostInfo({
      duelFlagLow: DUEL_MODE_MR5,
      noCheckDeckContent: true,
      ...options.hostInfo,
    });
    this.homeSeats = new Array<PeerState | null>(Math.max(1, this.hostInfo.team1)).fill(null);
    this.opposingSeats = new Array<PeerState | null>(Math.max(1, this.hostInfo.team2)).fill(null);
    this.strictVersionCheck = options.strictVersionCheck ?? false;
    this.seed = options.seed ?? 0x1111112222223333n;
    this.onEmitPacket = options.onEmitPacket;
  }

  static async create(options: WasmDuelHostOptions = {}): Promise<WasmDuelHost> {
    if (options.wasmModule) {
      return new WasmDuelHost(options.wasmModule, options);
    }
    const wasmUrl = options.wasmUrl ?? new URL("../../public/runtime/ocgcore.mjs", import.meta.url).href;
    const modImport = (await import(wasmUrl)) as {
      default: () => Promise<OcgCoreWasmModule>;
    };
    const mod = await modImport.default();
    return new WasmDuelHost(mod, options);
  }

  dispose(): void {
    this.bridge.destroyContext(this.ctx);
  }

  getHostInfo(): HostInfo {
    return createDefaultHostInfo(this.hostInfo);
  }

  getRoomName(): string {
    return this.roomName;
  }

  getDuelStage(): number {
    return this.duelStage;
  }

  getAwaitingPlayer(): number | null {
    return this.awaitingPlayer;
  }

  isDuelActive(): boolean {
    return this.duelActive;
  }

  getBoardState(seat: 0 | 1 = 0): DuelBoardState {
    return this.boardStates[seat]!;
  }

  drainEmittedPackets(targetPeerId?: string): EmittedStocPacket[] {
    if (!targetPeerId) {
      const all = this.emittedQueue.slice();
      this.emittedQueue = [];
      return all;
    }
    const matched: EmittedStocPacket[] = [];
    const remaining: EmittedStocPacket[] = [];
    for (const pkt of this.emittedQueue) {
      if (pkt.target === targetPeerId) matched.push(pkt);
      else remaining.push(pkt);
    }
    this.emittedQueue = remaining;
    return matched;
  }

  drainLogs(): WasmLogEntry[] {
    return this.bridge.drainLogs(this.ctx);
  }

  queryCount(team: number, location: number): number {
    return this.bridge.queryCount(this.ctx, team, location);
  }

  clearCards(): void {
    this.cardTypes.clear();
    this.bridge.clearCards(this.ctx);
  }

  clearScripts(): void {
    this.bridge.clearScripts(this.ctx);
  }

  registerCard(card: CardRegistrationInput): void {
    const code = (card.code ?? card.passcode ?? 0) >>> 0;
    this.cardTypes.set(code, card.type >>> 0);
    this.bridge.registerCard(this.ctx, card);
  }

  registerCards(cards: Iterable<CardRegistrationInput>): number {
    let count = 0;
    for (const c of cards) {
      this.registerCard(c);
      count++;
    }
    return count;
  }

  registerScript(name: string, content: string | Uint8Array): void {
    const bytes = typeof content === "string" ? utf8Encoder.encode(content) : content;
    this.bridge.registerScript(this.ctx, name, bytes);
  }

  registerScripts(scripts: Iterable<{ name: string; content: string | Uint8Array }>): number {
    let count = 0;
    for (const s of scripts) {
      this.registerScript(s.name, s.content);
      count++;
    }
    return count;
  }

  async registerLuaCoreZip(zipBytes: Uint8Array): Promise<number> {
    const entries = await extractZipEntries(zipBytes);
    let count = 0;
    for (const [name, bytes] of entries) {
      if (name.endsWith(".lua")) {
        this.bridge.registerScript(this.ctx, name, bytes);
        count++;
      }
    }
    return count;
  }

  connectPeer(peerId: string, name = "Player"): void {
    if (!this.peers.has(peerId)) {
      this.peers.set(peerId, {
        peerId,
        name,
        type: 0xff,
        ready: false,
        state: 0,
        deck: { main: [], extra: [], side: [] },
        reader: new PacketStreamReader(),
      });
    }
  }

  disconnectPeer(peerId: string): void {
    const peer = this.peers.get(peerId);
    if (!peer) return;
    this.handleLeaveGame(peer);
    this.peers.delete(peerId);
  }

  /**
   * Feed raw bytes (supports chunked/batched framed packets) from a peer.
   */
  receiveBytes(peerId: string, chunk: Uint8Array): void {
    let peer = this.peers.get(peerId);
    if (!peer) {
      this.connectPeer(peerId);
      peer = this.peers.get(peerId)!;
    }
    const frames = peer.reader.push(chunk);
    for (const frame of frames) {
      this.handleCtosPacket(peerId, frame);
    }
  }

  /**
   * Handle a single CTOS packet (either framed Uint8Array or { proto, payload }).
   */
  handleCtosPacket(
    peerId: string,
    packet: Uint8Array | { proto: number; payload: Uint8Array }
  ): void {
    let peer = this.peers.get(peerId);
    if (!peer) {
      this.connectPeer(peerId);
      peer = this.peers.get(peerId)!;
    }

    let proto: number;
    let payload: Uint8Array;
    if (packet instanceof Uint8Array) {
      const reader = new PacketStreamReader();
      const frames = reader.push(packet);
      for (const frame of frames) {
        this.handleCtosPacket(peerId, frame);
      }
      return;
    } else {
      proto = packet.proto;
      payload = packet.payload;
    }

    if (
      proto !== CTOS_SURRENDER &&
      proto !== CTOS_CHAT &&
      (peer.state === 0xff || (peer.state !== 0 && peer.state !== proto))
    ) {
      return;
    }

    switch (proto) {
      case CTOS_PLAYER_INFO: {
        const decoded = decodeCtosPlayerInfo(payload);
        peer.name = decoded.name || "Player";
        break;
      }
      case CTOS_CREATE_GAME: {
        const decoded = decodeCtosCreateGame(payload);
        this.hostInfo = decoded.info;
        this.roomName = decoded.name;
        this.roomPass = decoded.pass;
        this.homeSeats = new Array<PeerState | null>(Math.max(1, this.hostInfo.team1)).fill(null);
        this.opposingSeats = new Array<PeerState | null>(Math.max(1, this.hostInfo.team2)).fill(null);
        this.observers.clear();
        this.duelStage = DUEL_STAGE_BEGIN;
        this.swapped = false;
        this.emitTo(peer, encodeStocCreateGame(1));
        this.joinPeerToLobby(peer, null, true);
        break;
      }
      case CTOS_JOIN_GAME: {
        const decoded = decodeCtosJoinGame(payload);
        this.joinPeerToLobby(peer, decoded, false);
        break;
      }
      case CTOS_UPDATE_DECK: {
        this.handleUpdateDeck(peer, payload);
        break;
      }
      case CTOS_HS_READY:
        this.handlePlayerReady(peer, true);
        break;
      case CTOS_HS_NOTREADY:
        this.handlePlayerReady(peer, false);
        break;
      case CTOS_HS_TODUELIST:
        this.handleToDuelist(peer);
        break;
      case CTOS_HS_TOOBSERVER:
        this.handleToObserver(peer);
        break;
      case CTOS_HS_KICK: {
        const { pos } = decodeCtosHsKick(payload);
        if (peer.peerId === this.hostPeerId) {
          const target = this.getAtPos(pos);
          if (target && target !== peer) {
            this.handleLeaveGame(target);
          }
        }
        break;
      }
      case CTOS_HS_START:
        this.handleStartDuel(peer);
        break;
      case CTOS_HAND_RESULT: {
        const { res } = decodeCtosHandResult(payload);
        this.handleHandResult(peer, res);
        break;
      }
      case CTOS_TP_RESULT: {
        const { res } = decodeCtosTpResult(payload);
        this.handleTpResult(peer, res);
        break;
      }
      case CTOS_RESPONSE:
        this.handleDuelResponse(peer, payload);
        break;
      case CTOS_SURRENDER:
        this.handleSurrender(peer);
        break;
      case CTOS_LEAVE_GAME:
        this.handleLeaveGame(peer);
        break;
      case CTOS_CHAT: {
        const { message } = decodeCtosChat(payload);
        this.handleChat(peer, message);
        break;
      }
      case CTOS_TIME_CONFIRM:
        break;
      default:
        break;
    }
  }

  /**
   * Direct dual-seat sandbox entry point: starts a live duel immediately without lobby/RPS/TP.
   */
  runDualSeatSandbox(
    deck0: DeckList,
    deck1: DeckList,
    options: {
      peer0Id?: string;
      peer1Id?: string;
      name0?: string;
      name1?: string;
      hostInfo?: Partial<HostInfo>;
      seed?: bigint;
    } = {}
  ): {
    peer0Id: string;
    peer1Id: string;
    getAwaitingPlayer: () => number | null;
    getBoardState: (seat?: 0 | 1) => DuelBoardState;
    submitResponse: (player: 0 | 1, responseBytes: Uint8Array) => void;
    surrender: (player: 0 | 1) => void;
    drainPackets: (peerId?: string) => EmittedStocPacket[];
    drainLogs: () => WasmLogEntry[];
  } {
    const peer0Id = options.peer0Id ?? "seat-0";
    const peer1Id = options.peer1Id ?? "seat-1";
    if (options.seed !== undefined) {
      this.seed = options.seed;
    }
    this.hostInfo = createDefaultHostInfo({
      duelFlagLow: DUEL_MODE_MR5,
      noCheckDeckContent: true,
      team1: 1,
      team2: 1,
      ...options.hostInfo,
    });
    this.homeSeats = [null];
    this.opposingSeats = [null];
    this.observers.clear();
    this.peers.clear();
    this.swapped = false;

    this.connectPeer(peer0Id, options.name0 ?? "Player 1");
    this.connectPeer(peer1Id, options.name1 ?? "Player 2");
    const p0 = this.peers.get(peer0Id)!;
    const p1 = this.peers.get(peer1Id)!;
    p0.type = 0;
    p0.ready = true;
    p0.deck = { main: deck0.main.slice(), extra: deck0.extra.slice(), side: (deck0.side ?? []).slice() };
    p1.type = 1;
    p1.ready = true;
    p1.deck = { main: deck1.main.slice(), extra: deck1.extra.slice(), side: (deck1.side ?? []).slice() };

    this.hostPeerId = peer0Id;
    this.homeSeats[0] = p0;
    this.opposingSeats[0] = p1;

    this.emitToAll(encodeStocDuelStart());
    this.startCoreDuel();

    return {
      peer0Id,
      peer1Id,
      getAwaitingPlayer: () => this.getAwaitingPlayer(),
      getBoardState: (seat: 0 | 1 = 0) => this.getBoardState(seat),
      submitResponse: (player: 0 | 1, responseBytes: Uint8Array) => {
        const peerId = this.curPlayer[player]?.peerId ?? (player === 0 ? peer0Id : peer1Id);
        this.handleCtosPacket(peerId, { proto: CTOS_RESPONSE, payload: responseBytes });
      },
      surrender: (player: 0 | 1) => {
        const peerId = this.curPlayer[player]?.peerId ?? (player === 0 ? peer0Id : peer1Id);
        this.handleCtosPacket(peerId, { proto: CTOS_SURRENDER, payload: new Uint8Array(0) });
      },
      drainPackets: (peerId?: string) => this.drainEmittedPackets(peerId),
      drainLogs: () => this.drainLogs(),
    };
  }

  private emitTo(peer: PeerState | null, framed: Uint8Array): void {
    if (!peer) return;
    const proto = framed[2]!;
    const payload = framed.subarray(3);
    const pkt: EmittedStocPacket = { target: peer.peerId, proto, payload, framed };
    this.emittedQueue.push(pkt);
    if (proto === STOC_GAME_MSG && payload.byteLength > 0) {
      const parsed = parseOcgMessage(payload);
      if (peer.type === 0) {
        this.boardStates[0] = reduceDuelBoardState(this.boardStates[0], parsed, 0);
      } else if (peer.type === 1) {
        this.boardStates[1] = reduceDuelBoardState(this.boardStates[1], parsed, 1);
      }
    }
    this.onEmitPacket?.(pkt);
  }

  private emitToTeam(team: 0 | 1, framed: Uint8Array): void {
    const seats = team === 0 ? this.homeSeats : this.opposingSeats;
    for (const p of seats) {
      this.emitTo(p, framed);
    }
  }

  private emitToObservers(framed: Uint8Array): void {
    for (const obs of this.observers) {
      this.emitTo(obs, framed);
    }
  }

  private emitToAll(framed: Uint8Array): void {
    this.emitToTeam(0, framed);
    this.emitToTeam(1, framed);
    this.emitToObservers(framed);
  }

  private getFirstFree(start = 0): number {
    const total = this.homeSeats.length + this.opposingSeats.length;
    for (let i = start, j = 0; j < total; i = (i + 1) % total, j++) {
      if (!this.getAtPos(i)) {
        return i;
      }
    }
    return -1;
  }

  private getAtPos(pos: number): PeerState | null {
    if (pos < 0) return null;
    if (pos < this.homeSeats.length) return this.homeSeats[pos] ?? null;
    const idx = pos - this.homeSeats.length;
    return idx < this.opposingSeats.length ? (this.opposingSeats[idx] ?? null) : null;
  }

  private setAtPos(pos: number, peer: PeerState | null): void {
    if (pos < this.homeSeats.length) {
      this.homeSeats[pos] = peer;
    } else {
      const idx = pos - this.homeSeats.length;
      if (idx >= 0 && idx < this.opposingSeats.length) {
        this.opposingSeats[idx] = peer;
      }
    }
  }

  private isDuelist(peer: PeerState): boolean {
    return peer.type < this.homeSeats.length + this.opposingSeats.length;
  }

  private checkReady(): boolean {
    const hReady = this.homeSeats.every((p) => p !== null && p.ready);
    const oReady = this.opposingSeats.every((p) => p !== null && p.ready);
    return hReady && oReady;
  }

  private joinPeerToLobby(
    peer: PeerState,
    joinData: { pass: string; version2: HostInfo["version"] } | null,
    isCreator: boolean
  ): void {
    if (!isCreator && joinData) {
      if (this.strictVersionCheck && !versionsEqual(joinData.version2, EDOPRO_CLIENT_VERSION)) {
        this.emitTo(peer, encodeStocErrorMsg({ type: ERRMSG_VERERROR2, version: EDOPRO_CLIENT_VERSION }));
        return;
      }
      if (joinData.pass !== this.roomPass) {
        this.emitTo(peer, encodeStocErrorMsg({ type: ERRMSG_JOINERROR, error: JERR_PASSWORD }));
        return;
      }
      if (this.duelStage !== DUEL_STAGE_BEGIN) {
        this.emitTo(peer, encodeStocErrorMsg({ type: ERRMSG_JOINERROR, error: JERR_UNABLE }));
        return;
      }
    }

    const totalPlayers =
      this.homeSeats.filter(Boolean).length + this.opposingSeats.filter(Boolean).length;
    if (totalPlayers === 0 && this.observers.size === 0) {
      this.hostPeerId = peer.peerId;
    }

    const isHostFlag = this.hostPeerId === peer.peerId ? 0x10 : 0;
    const freePos = this.getFirstFree();
    let typeByte = isHostFlag;

    if (freePos !== -1) {
      const enterPkt = encodeStocHsPlayerEnter(peer.name, freePos);
      this.emitToAll(enterPkt);
      this.setAtPos(freePos, peer);
      peer.type = freePos;
      typeByte |= freePos;
    } else {
      this.observers.add(peer);
      peer.type = NETPLAYER_TYPE_OBSERVER;
      typeByte |= NETPLAYER_TYPE_OBSERVER;
      this.emitToAll(encodeStocHsWatchChange(this.observers.size));
    }

    this.emitTo(peer, encodeStocJoinGame(this.hostInfo));
    this.emitTo(peer, encodeStocTypeChange(typeByte));

    const totalSeats = this.homeSeats.length + this.opposingSeats.length;
    for (let pos = 0; pos < totalSeats; pos++) {
      const occupant = this.getAtPos(pos);
      if (occupant) {
        this.emitTo(peer, encodeStocHsPlayerEnter(occupant.name, pos));
        if (occupant.ready) {
          this.emitTo(peer, encodeStocHsPlayerChange(pos, PLAYERCHANGE_READY));
        }
      }
    }
    if (this.observers.size > 0) {
      this.emitTo(peer, encodeStocHsWatchChange(this.observers.size));
    }
  }

  private handleUpdateDeck(peer: PeerState, payload: Uint8Array): void {
    if (!this.isDuelist(peer) || peer.ready) return;
    const decoded = decodeCtosUpdateDeck(payload);
    const main: number[] = [];
    const extra: number[] = [];
    for (const code of decoded.mainAndExtra) {
      const cardType = this.cardTypes.get(code) ?? 0;
      if ((cardType & TYPE_EXTRA_DECK) !== 0) {
        extra.push(code);
      } else {
        main.push(code);
      }
    }
    peer.deck = { main, extra, side: decoded.side };
  }

  private handlePlayerReady(peer: PeerState, isReady: boolean): void {
    if (!this.isDuelist(peer) || peer.ready === isReady) return;
    if (isReady && !this.hostInfo.noCheckDeckContent) {
      const { sizes } = this.hostInfo;
      if (peer.deck.main.length < sizes.main.min || peer.deck.main.length > sizes.main.max) {
        this.emitTo(peer, encodeStocHsPlayerChange(peer.type, PLAYERCHANGE_NOTREADY));
        this.emitTo(
          peer,
          encodeStocErrorMsg({
            type: ERRMSG_DECKERROR,
            errorType: DERR_MAINCOUNT,
            current: peer.deck.main.length,
            minimum: sizes.main.min,
            maximum: sizes.main.max,
            code: 0,
          })
        );
        return;
      }
      if (peer.deck.extra.length < sizes.extra.min || peer.deck.extra.length > sizes.extra.max) {
        this.emitTo(peer, encodeStocHsPlayerChange(peer.type, PLAYERCHANGE_NOTREADY));
        this.emitTo(
          peer,
          encodeStocErrorMsg({
            type: ERRMSG_DECKERROR,
            errorType: DERR_EXTRACOUNT,
            current: peer.deck.extra.length,
            minimum: sizes.extra.min,
            maximum: sizes.extra.max,
            code: 0,
          })
        );
        return;
      }
      if ((peer.deck.side?.length ?? 0) < sizes.side.min || (peer.deck.side?.length ?? 0) > sizes.side.max) {
        this.emitTo(peer, encodeStocHsPlayerChange(peer.type, PLAYERCHANGE_NOTREADY));
        this.emitTo(
          peer,
          encodeStocErrorMsg({
            type: ERRMSG_DECKERROR,
            errorType: DERR_SIDECOUNT,
            current: peer.deck.side?.length ?? 0,
            minimum: sizes.side.min,
            maximum: sizes.side.max,
            code: 0,
          })
        );
        return;
      }
    }
    peer.ready = isReady;
    this.emitToAll(
      encodeStocHsPlayerChange(peer.type, isReady ? PLAYERCHANGE_READY : PLAYERCHANGE_NOTREADY)
    );
  }

  private handleToDuelist(peer: PeerState): void {
    const freePos = this.getFirstFree(this.isDuelist(peer) ? peer.type : 0);
    if (freePos === -1) return;
    if (peer.type === NETPLAYER_TYPE_OBSERVER) {
      this.observers.delete(peer);
      peer.type = freePos;
      this.setAtPos(freePos, peer);
      this.emitToAll(encodeStocHsPlayerEnter(peer.name, freePos));
      this.emitToAll(encodeStocHsWatchChange(this.observers.size));
      this.emitTo(
        peer,
        encodeStocTypeChange((peer.peerId === this.hostPeerId ? 0x10 : 0) | freePos)
      );
    } else if (!peer.ready) {
      const oldPos = peer.type;
      this.setAtPos(oldPos, null);
      this.setAtPos(freePos, peer);
      peer.type = freePos;
      this.emitToAll(encodeStocHsPlayerChange(oldPos, freePos));
      this.emitTo(
        peer,
        encodeStocTypeChange((peer.peerId === this.hostPeerId ? 0x10 : 0) | freePos)
      );
    }
  }

  private handleToObserver(peer: PeerState): void {
    if (!this.isDuelist(peer)) return;
    const oldPos = peer.type;
    peer.ready = false;
    this.setAtPos(oldPos, null);
    peer.type = NETPLAYER_TYPE_OBSERVER;
    this.observers.add(peer);
    this.emitToAll(encodeStocHsPlayerChange(oldPos, PLAYERCHANGE_OBSERVE));
    this.emitTo(
      peer,
      encodeStocTypeChange((peer.peerId === this.hostPeerId ? 0x10 : 0) | NETPLAYER_TYPE_OBSERVER)
    );
  }

  private handleChat(peer: PeerState, message: string): void {
    if (!this.isDuelist(peer)) {
      this.emitToAll(
        encodeStocChat2({
          type: STOC_CHAT2_PTYPE_OBS,
          isTeam: false,
          clientName: peer.name,
          message,
        })
      );
      return;
    }
    const isHome = peer.type < this.homeSeats.length;
    this.emitToTeam(
      0,
      encodeStocChat2({
        type: STOC_CHAT2_PTYPE_DUELIST,
        isTeam: isHome,
        clientName: peer.name,
        message,
      })
    );
    this.emitToTeam(
      1,
      encodeStocChat2({
        type: STOC_CHAT2_PTYPE_DUELIST,
        isTeam: !isHome,
        clientName: peer.name,
        message,
      })
    );
    this.emitToObservers(
      encodeStocChat2({
        type: STOC_CHAT2_PTYPE_DUELIST,
        isTeam: !isHome,
        clientName: peer.name,
        message,
      })
    );
  }

  private handleStartDuel(peer: PeerState): void {
    if (peer.peerId !== this.hostPeerId || !this.checkReady()) return;
    this.emitToAll(encodeStocDuelStart());
    this.handResult = [0, 0];
    const p0 = this.homeSeats[0];
    const p1 = this.opposingSeats[0];
    if (p0) {
      p0.state = CTOS_HAND_RESULT;
      this.emitTo(p0, encodeStocSelectHand());
    }
    if (p1) {
      p1.state = CTOS_HAND_RESULT;
      this.emitTo(p1, encodeStocSelectHand());
    }
    this.duelStage = DUEL_STAGE_FINGER;
  }

  private handleHandResult(peer: PeerState, res: number): void {
    if (res < 1 || res > 3 || peer.state !== CTOS_HAND_RESULT) return;
    if (peer.type === 0) this.handResult[0] = res;
    else this.handResult[1] = res;

    if (this.handResult[0] && this.handResult[1]) {
      const r0 = this.handResult[0];
      const r1 = this.handResult[1];
      this.emitToTeam(0, encodeStocHandResult(r0, r1));
      this.emitToObservers(encodeStocHandResult(r0, r1));
      this.emitToTeam(1, encodeStocHandResult(r1, r0));

      const p0 = this.homeSeats[0]!;
      const p1 = this.opposingSeats[0]!;
      if (r0 === r1) {
        this.handResult = [0, 0];
        p0.state = CTOS_HAND_RESULT;
        p1.state = CTOS_HAND_RESULT;
        this.emitTo(p0, encodeStocSelectHand());
        this.emitTo(p1, encodeStocSelectHand());
      } else if ((r0 === 1 && r1 === 2) || (r0 === 2 && r1 === 3) || (r0 === 3 && r1 === 1)) {
        p0.state = 0xff;
        p1.state = CTOS_TP_RESULT;
        this.emitTo(p1, encodeStocSelectTp());
        this.duelStage = DUEL_STAGE_FIRSTGO;
      } else {
        p1.state = 0xff;
        p0.state = CTOS_TP_RESULT;
        this.emitTo(p0, encodeStocSelectTp());
        this.duelStage = DUEL_STAGE_FIRSTGO;
      }
    }
  }

  private handleTpResult(peer: PeerState, tp: number): void {
    if (peer.state !== CTOS_TP_RESULT) return;
    const effectiveTp = this.swapped ? 1 - tp : tp;
    const isHome = this.homeSeats[0] === peer;
    const isOppo = this.opposingSeats[0] === peer;
    const shouldSwap =
      (!this.swapped && ((effectiveTp === 1 && isOppo) || (effectiveTp === 0 && isHome))) ||
      (this.swapped && ((effectiveTp === 0 && isOppo) || (effectiveTp === 1 && isHome)));

    if (shouldSwap) {
      const tmp = this.homeSeats;
      this.homeSeats = this.opposingSeats;
      this.opposingSeats = tmp;
      for (let i = 0; i < this.homeSeats.length; i++) {
        const p = this.homeSeats[i];
        if (p) {
          p.type = i;
          this.emitTo(p, encodeStocTypeChange((p.peerId === this.hostPeerId ? 0x10 : 0) | p.type));
        }
      }
      for (let i = 0; i < this.opposingSeats.length; i++) {
        const p = this.opposingSeats[i];
        if (p) {
          p.type = i + this.homeSeats.length;
          this.emitTo(p, encodeStocTypeChange((p.peerId === this.hostPeerId ? 0x10 : 0) | p.type));
        }
      }
      this.swapped = !this.swapped;
    }

    this.startCoreDuel();
  }

  private startCoreDuel(): void {
    this.duelStage = DUEL_STAGE_DUELING;
    this.duelActive = true;
    this.awaitingPlayer = null;
    this.boardStates = [createInitialDuelBoardState(0), createInitialDuelBoardState(1)];

    this.curPlayer = [this.homeSeats[0] ?? null, this.opposingSeats[this.opposingSeats.length - 1] ?? null];
    if (this.curPlayer[0]) this.curPlayer[0].state = 0xff;
    if (this.curPlayer[1]) this.curPlayer[1].state = 0xff;

    let flags =
      (BigInt(this.hostInfo.duelFlagHigh >>> 0) << 32n) | BigInt(this.hostInfo.duelFlagLow >>> 0);
    if (this.hostInfo.noShuffleDeck) {
      flags |= BigInt(DUEL_PSEUDO_SHUFFLE);
    }

    const status = this.bridge.createDuel(
      this.ctx,
      this.seed,
      flags,
      this.hostInfo.startLp,
      this.hostInfo.startHand,
      this.hostInfo.drawCount,
      this.hostInfo.startLp,
      this.hostInfo.startHand,
      this.hostInfo.drawCount
    );
    if (status !== OCG_DUEL_CREATION_SUCCESS) {
      throw new Error(`OCG_CreateDuel failed with status ${status}`);
    }

    // Add team 0 cards in reverse order so deck[0] is on top of Deck.
    for (let j = 0; j < this.homeSeats.length; j++) {
      const p = this.homeSeats[j];
      if (!p) continue;
      const main = this.hostInfo.noShuffleDeck
        ? p.deck.main
        : shuffleWithSeed(p.deck.main, this.seed ^ BigInt(j + 1));
      for (let i = main.length - 1; i >= 0; i--) {
        this.bridge.addCard(this.ctx, 0, main[i]!, 0, LOCATION_DECK, 0, POS_FACEDOWN_DEFENSE);
      }
      for (let i = p.deck.extra.length - 1; i >= 0; i--) {
        this.bridge.addCard(
          this.ctx,
          0,
          p.deck.extra[i]!,
          0,
          LOCATION_EXTRA,
          0,
          POS_FACEDOWN_DEFENSE
        );
      }
    }

    // Add team 1 cards.
    for (let j = 0; j < this.opposingSeats.length; j++) {
      const p = this.opposingSeats[j];
      if (!p) continue;
      const main = this.hostInfo.noShuffleDeck
        ? p.deck.main
        : shuffleWithSeed(p.deck.main, this.seed ^ BigInt(j + 101));
      for (let i = main.length - 1; i >= 0; i--) {
        this.bridge.addCard(this.ctx, 1, main[i]!, 1, LOCATION_DECK, 0, POS_FACEDOWN_DEFENSE);
      }
      for (let i = p.deck.extra.length - 1; i >= 0; i--) {
        this.bridge.addCard(
          this.ctx,
          1,
          p.deck.extra[i]!,
          1,
          LOCATION_EXTRA,
          0,
          POS_FACEDOWN_DEFENSE
        );
      }
    }

    const deck0 = this.bridge.queryCount(this.ctx, 0, LOCATION_DECK);
    const extra0 = this.bridge.queryCount(this.ctx, 0, LOCATION_EXTRA);
    const deck1 = this.bridge.queryCount(this.ctx, 1, LOCATION_DECK);
    const extra1 = this.bridge.queryCount(this.ctx, 1, LOCATION_EXTRA);

    const startMsg = new Uint8Array(18);
    const view = new DataView(startMsg.buffer);
    view.setUint8(0, MSG_START);
    view.setUint8(1, 0);
    view.setUint32(2, this.hostInfo.startLp >>> 0, true);
    view.setUint32(6, this.hostInfo.startLp >>> 0, true);
    view.setUint16(10, deck0 & 0xffff, true);
    view.setUint16(12, extra0 & 0xffff, true);
    view.setUint16(14, deck1 & 0xffff, true);
    view.setUint16(16, extra1 & 0xffff, true);

    this.emitToTeam(0, encodeStocGameMsg(startMsg.slice()));
    startMsg[1] = 1;
    this.emitToTeam(1, encodeStocGameMsg(startMsg.slice()));
    startMsg[1] = this.swapped ? 0x11 : 0x10;
    this.emitToObservers(encodeStocGameMsg(startMsg.slice()));

    this.bridge.startDuel(this.ctx);
    this.processDuelLoop();
  }

  private handleDuelResponse(peer: PeerState, responseBytes: Uint8Array): void {
    if (!this.duelActive || this.awaitingPlayer === null) return;
    if (this.curPlayer[this.awaitingPlayer] !== peer) return;
    peer.state = 0xff;
    this.awaitingPlayer = null;
    this.bridge.setResponse(this.ctx, responseBytes);
    this.processDuelLoop();
  }

  private handleSurrender(peer: PeerState): void {
    if (!this.duelActive || !this.isDuelist(peer)) return;
    const player = peer.type < this.homeSeats.length ? 0 : 1;
    const winMsg = new Uint8Array([MSG_WIN, 1 - player, 0]);
    this.emitToAll(encodeStocGameMsg(winMsg));
    this.finishDuel();
  }

  private handleLeaveGame(peer: PeerState): void {
    if (this.duelActive && this.isDuelist(peer)) {
      const player = peer.type < this.homeSeats.length ? 0 : 1;
      const winMsg = new Uint8Array([MSG_WIN, 1 - player, 0x4]);
      this.emitToAll(encodeStocGameMsg(winMsg));
      this.finishDuel();
      return;
    }
    if (this.isDuelist(peer)) {
      const pos = peer.type;
      this.setAtPos(pos, null);
      this.emitToAll(encodeStocHsPlayerChange(pos, PLAYERCHANGE_LEAVE));
    } else if (this.observers.delete(peer)) {
      this.emitToAll(encodeStocHsWatchChange(this.observers.size));
    }
  }

  private processDuelLoop(): void {
    while (this.duelActive) {
      const engStatus = this.bridge.process(this.ctx);
      const rawBuf = this.bridge.getMessageBytes(this.ctx);
      const frames = splitRawOcgFrames(rawBuf);
      for (const frame of frames) {
        const stop = this.analyzeAndDispatchMessage(frame);
        if (stop === 1) {
          return;
        }
        if (stop === 2) {
          this.finishDuel();
          return;
        }
      }
      if (engStatus === OCG_DUEL_STATUS_END) {
        this.finishDuel();
        return;
      }
    }
  }

  private finishDuel(): void {
    if (!this.duelActive) return;
    this.duelActive = false;
    this.awaitingPlayer = null;
    this.duelStage = DUEL_STAGE_END;
    this.emitToAll(encodeStocDuelEnd());
  }

  /**
   * Mirrors GenericDuel::BeforeParsing / Sending / AfterParsing.
   * Returns 0 to continue, 1 to await player response, 2 to end duel.
   */
  private analyzeAndDispatchMessage(rawPayload: Uint8Array): 0 | 1 | 2 {
    if (rawPayload.byteLength === 0) return 0;
    const msgId = rawPayload[0]!;

    // BeforeParsing
    switch (msgId) {
      case MSG_SELECT_BATTLECMD:
      case MSG_SELECT_IDLECMD:
        this.refreshLocation(0, LOCATION_MZONE);
        this.refreshLocation(1, LOCATION_MZONE);
        this.refreshLocation(0, LOCATION_SZONE);
        this.refreshLocation(1, LOCATION_SZONE);
        this.refreshLocation(0, LOCATION_HAND);
        this.refreshLocation(1, LOCATION_HAND);
        break;
      case MSG_SELECT_CHAIN:
      case MSG_NEW_TURN:
        this.refreshLocation(0, LOCATION_MZONE);
        this.refreshLocation(1, LOCATION_MZONE);
        this.refreshLocation(0, LOCATION_SZONE);
        this.refreshLocation(1, LOCATION_SZONE);
        break;
      case MSG_FLIPSUMMONING: {
        const info = readLocInfoFromPayload(rawPayload, 5);
        this.refreshSingle(info.controler, info.location, info.sequence);
        break;
      }
      default:
        break;
    }

    // Sending
    let returnValue: 0 | 1 | 2 = 0;
    switch (msgId) {
      case MSG_RETRY:
        this.emitToAll(encodeStocGameMsg(rawPayload));
        returnValue = 2;
        break;
      case MSG_HINT: {
        const hintType = rawPayload[1]!;
        const player = rawPayload[2]!;
        if (
          hintType === HINT_EVENT ||
          hintType === HINT_MESSAGE ||
          hintType === HINT_SELECTMSG ||
          hintType === HINT_EFFECT
        ) {
          this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(rawPayload));
        } else if (
          hintType === HINT_OPSELECTED ||
          hintType === HINT_RACE ||
          hintType === HINT_ATTRIB ||
          hintType === HINT_CODE ||
          hintType === HINT_NUMBER ||
          hintType === HINT_ZONE
        ) {
          const sender = this.curPlayer[player];
          for (const seat of [...this.homeSeats, ...this.opposingSeats, ...this.observers]) {
            if (seat && seat !== sender) {
              this.emitTo(seat, encodeStocGameMsg(rawPayload));
            }
          }
        } else {
          this.emitToAll(encodeStocGameMsg(rawPayload));
        }
        break;
      }
      case MSG_WIN:
        this.emitToAll(encodeStocGameMsg(rawPayload));
        returnValue = 2;
        break;
      case MSG_SELECT_BATTLECMD:
      case MSG_SELECT_IDLECMD:
      case MSG_SELECT_EFFECTYN:
      case MSG_SELECT_YESNO:
      case MSG_SELECT_OPTION:
      case MSG_SELECT_CHAIN:
      case MSG_SELECT_PLACE:
      case MSG_SELECT_DISFIELD:
      case MSG_SELECT_POSITION:
      case MSG_SELECT_COUNTER:
      case MSG_SELECT_SUM:
      case MSG_SORT_CARD:
      case MSG_SORT_CHAIN:
      case MSG_ROCK_PAPER_SCISSORS:
      case MSG_ANNOUNCE_RACE:
      case MSG_ANNOUNCE_ATTRIB:
      case MSG_ANNOUNCE_CARD:
      case MSG_ANNOUNCE_NUMBER: {
        const player = rawPayload[1]!;
        this.waitForResponse(player);
        this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(rawPayload));
        returnValue = 1;
        break;
      }
      case MSG_SELECT_CARD: {
        const player = rawPayload[1]!;
        const copy = rawPayload.slice();
        const view = new DataView(copy.buffer);
        const count = view.getUint32(11, true);
        let pos = 15;
        for (let i = 0; i < count; i++) {
          const controler = copy[pos + 4]!;
          if (controler !== player) {
            view.setUint32(pos, 0, true);
          }
          pos += 14;
        }
        this.waitForResponse(player);
        this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(copy));
        returnValue = 1;
        break;
      }
      case MSG_SELECT_TRIBUTE: {
        const player = rawPayload[1]!;
        const copy = rawPayload.slice();
        const view = new DataView(copy.buffer);
        const count = view.getUint32(11, true);
        let pos = 15;
        for (let i = 0; i < count; i++) {
          const controler = copy[pos + 4]!;
          if (controler !== player) {
            view.setUint32(pos, 0, true);
          }
          pos += 11;
        }
        this.waitForResponse(player);
        this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(copy));
        returnValue = 1;
        break;
      }
      case MSG_SELECT_UNSELECT_CARD: {
        const player = rawPayload[1]!;
        const copy = rawPayload.slice();
        const view = new DataView(copy.buffer);
        let pos = 12;
        const count1 = view.getUint32(pos, true);
        pos += 4;
        for (let i = 0; i < count1; i++) {
          if (copy[pos + 4]! !== player) view.setUint32(pos, 0, true);
          pos += 14;
        }
        const count2 = view.getUint32(pos, true);
        pos += 4;
        for (let i = 0; i < count2; i++) {
          if (copy[pos + 4]! !== player) view.setUint32(pos, 0, true);
          pos += 14;
        }
        this.waitForResponse(player);
        this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(copy));
        returnValue = 1;
        break;
      }
      case MSG_CONFIRM_CARDS: {
        const player = rawPayload[1]!;
        const view = new DataView(rawPayload.buffer, rawPayload.byteOffset, rawPayload.byteLength);
        const total = view.getUint32(2, true);
        if (total > 0) {
          const location = rawPayload[11]!;
          if (location !== LOCATION_DECK && location !== LOCATION_EXTRA) {
            this.emitToAll(encodeStocGameMsg(rawPayload));
          } else {
            this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(rawPayload));
          }
        } else {
          this.emitToAll(encodeStocGameMsg(rawPayload));
        }
        break;
      }
      case MSG_SHUFFLE_HAND:
      case MSG_SHUFFLE_EXTRA: {
        const player = rawPayload[1]!;
        this.emitToTeam(player as 0 | 1, encodeStocGameMsg(rawPayload));
        const redacted = rawPayload.slice();
        const view = new DataView(redacted.buffer);
        const count = view.getUint32(2, true);
        for (let i = 0; i < count; i++) {
          view.setUint32(6 + i * 4, 0, true);
        }
        this.emitToTeam((1 - player) as 0 | 1, encodeStocGameMsg(redacted));
        this.emitToObservers(encodeStocGameMsg(redacted));
        break;
      }
      case MSG_MOVE: {
        const current = readLocInfoFromPayload(rawPayload, 15);
        const player = current.controler as 0 | 1;
        this.emitToTeam(player, encodeStocGameMsg(rawPayload));
        const redacted = rawPayload.slice();
        if (
          (current.location & (LOCATION_GRAVE | LOCATION_OVERLAY)) === 0 &&
          ((current.location & (LOCATION_DECK | LOCATION_HAND)) !== 0 ||
            (current.position & POS_FACEDOWN) !== 0)
        ) {
          new DataView(redacted.buffer).setUint32(1, 0, true);
        }
        this.emitToTeam((1 - player) as 0 | 1, encodeStocGameMsg(redacted));
        this.emitToObservers(encodeStocGameMsg(redacted));
        break;
      }
      case MSG_SET: {
        const redacted = rawPayload.slice();
        new DataView(redacted.buffer).setUint32(1, 0, true);
        this.emitToAll(encodeStocGameMsg(redacted));
        break;
      }
      case MSG_SPSUMMONING: {
        const current = readLocInfoFromPayload(rawPayload, 5);
        if ((current.position & POS_FACEDOWN) === 0) {
          this.emitToAll(encodeStocGameMsg(rawPayload));
        } else {
          const player = current.controler as 0 | 1;
          this.emitToTeam(player, encodeStocGameMsg(rawPayload));
          const redacted = rawPayload.slice();
          new DataView(redacted.buffer).setUint32(1, 0, true);
          this.emitToTeam((1 - player) as 0 | 1, encodeStocGameMsg(redacted));
          this.emitToObservers(encodeStocGameMsg(redacted));
        }
        break;
      }
      case MSG_DRAW: {
        const player = rawPayload[1]! as 0 | 1;
        this.emitToTeam(player, encodeStocGameMsg(rawPayload));
        const redacted = rawPayload.slice();
        const view = new DataView(redacted.buffer);
        const count = view.getUint32(2, true);
        for (let i = 0; i < count; i++) {
          const pos = view.getUint32(6 + i * 8 + 4, true);
          if ((pos & POS_FACEUP) === 0) {
            view.setUint32(6 + i * 8, 0, true);
          }
        }
        this.emitToTeam((1 - player) as 0 | 1, encodeStocGameMsg(redacted));
        this.emitToObservers(encodeStocGameMsg(redacted));
        break;
      }
      case MSG_MISSED_EFFECT: {
        const player = rawPayload[1]!;
        this.emitTo(this.curPlayer[player] ?? null, encodeStocGameMsg(rawPayload));
        break;
      }
      case MSG_TAG_SWAP: {
        const player = rawPayload[1]! as 0 | 1;
        this.emitToTeam(player, encodeStocGameMsg(rawPayload));
        const redacted = rawPayload.slice();
        const view = new DataView(redacted.buffer);
        const ecount = view.getUint32(6, true);
        const hcount = view.getUint32(14, true);
        let pos = 22;
        for (let i = 0; i < hcount + ecount; i++) {
          const cardPos = view.getUint32(pos + 4, true);
          if ((cardPos & POS_FACEUP) === 0) {
            view.setUint32(pos, 0, true);
          }
          pos += 8;
        }
        this.emitToTeam((1 - player) as 0 | 1, encodeStocGameMsg(redacted));
        this.emitToObservers(encodeStocGameMsg(redacted));
        break;
      }
      default:
        this.emitToAll(encodeStocGameMsg(rawPayload));
        break;
    }

    // AfterParsing
    switch (msgId) {
      case MSG_SHUFFLE_HAND:
      case MSG_DRAW:
        this.refreshLocation(rawPayload[1]!, LOCATION_HAND, QUERY_REFRESH_DEFAULT);
        break;
      case MSG_SHUFFLE_EXTRA:
        this.refreshLocation(rawPayload[1]!, LOCATION_EXTRA);
        break;
      case MSG_SWAP_GRAVE_DECK:
        this.refreshLocation(rawPayload[1]!, LOCATION_GRAVE);
        break;
      case MSG_DAMAGE_STEP_START:
      case MSG_DAMAGE_STEP_END:
      case MSG_SUMMONED:
      case MSG_SPSUMMONED:
      case MSG_FLIPSUMMONED:
      case MSG_NEW_PHASE:
      case MSG_CHAINED:
      case MSG_CHAIN_SOLVED:
      case MSG_CHAIN_END:
        this.refreshLocation(0, LOCATION_MZONE);
        this.refreshLocation(1, LOCATION_MZONE);
        if (msgId !== MSG_DAMAGE_STEP_START && msgId !== MSG_DAMAGE_STEP_END) {
          this.refreshLocation(0, LOCATION_SZONE);
          this.refreshLocation(1, LOCATION_SZONE);
        }
        if (msgId === MSG_NEW_PHASE || msgId === MSG_CHAINED || msgId === MSG_CHAIN_END) {
          this.refreshLocation(0, LOCATION_HAND);
          this.refreshLocation(1, LOCATION_HAND);
        }
        break;
      case MSG_MOVE: {
        const previous = readLocInfoFromPayload(rawPayload, 5);
        const current = readLocInfoFromPayload(rawPayload, 15);
        if (
          current.location !== 0 &&
          (current.location & LOCATION_OVERLAY) === 0 &&
          (current.location !== previous.location || previous.controler !== current.controler)
        ) {
          this.refreshSingle(current.controler, current.location, current.sequence);
        }
        break;
      }
      case MSG_POS_CHANGE: {
        const cc = rawPayload[5]!;
        const cl = rawPayload[6]!;
        const cs = rawPayload[7]!;
        const pp = rawPayload[8]!;
        const cp = rawPayload[9]!;
        if ((pp & POS_FACEDOWN) !== 0 && (cp & POS_FACEUP) !== 0) {
          this.refreshSingle(cc, cl, cs);
        }
        break;
      }
      case MSG_SWAP: {
        const loc1 = readLocInfoFromPayload(rawPayload, 5);
        const loc2 = readLocInfoFromPayload(rawPayload, 19);
        this.refreshSingle(loc1.controler, loc1.location, loc1.sequence);
        this.refreshSingle(loc2.controler, loc2.location, loc2.sequence);
        break;
      }
      default:
        break;
    }

    return returnValue;
  }

  private waitForResponse(player: number): void {
    this.awaitingPlayer = player;
    const targetPeer = this.curPlayer[player] ?? null;
    if (targetPeer) {
      targetPeer.state = CTOS_RESPONSE;
    }
    const waitFrame = encodeStocGameMsg(new Uint8Array([MSG_WAITING]));
    for (const seat of [...this.homeSeats, ...this.opposingSeats]) {
      if (seat && seat !== targetPeer) {
        this.emitTo(seat, waitFrame);
      }
    }
  }

  private refreshLocation(
    player: number,
    location: number,
    flags = QUERY_REFRESH_FIELD_DEFAULT
  ): void {
    const queryStream = this.bridge.queryLocation(this.ctx, flags, player, location);
    if (queryStream.byteLength === 0) return;

    const ownerMsg = new Uint8Array(3 + queryStream.byteLength);
    ownerMsg[0] = MSG_UPDATE_DATA;
    ownerMsg[1] = player & 0xff;
    ownerMsg[2] = location & 0xff;
    ownerMsg.set(queryStream, 3);
    this.emitToTeam(player as 0 | 1, encodeStocGameMsg(ownerMsg));

    const publicStream = redactQueryStreamForPublic(queryStream);
    const publicMsg = new Uint8Array(3 + publicStream.byteLength);
    publicMsg[0] = MSG_UPDATE_DATA;
    publicMsg[1] = player & 0xff;
    publicMsg[2] = location & 0xff;
    publicMsg.set(publicStream, 3);
    const framedPublic = encodeStocGameMsg(publicMsg);
    this.emitToTeam((1 - player) as 0 | 1, framedPublic);
    this.emitToObservers(framedPublic);
  }

  private refreshSingle(
    player: number,
    location: number,
    sequence: number,
    flags = QUERY_REFRESH_DEFAULT
  ): void {
    const queryBytes = this.bridge.queryCard(this.ctx, flags, player, location, sequence);
    if (queryBytes.byteLength === 0) return;

    const ownerMsg = new Uint8Array(4 + queryBytes.byteLength);
    ownerMsg[0] = MSG_UPDATE_CARD;
    ownerMsg[1] = player & 0xff;
    ownerMsg[2] = location & 0xff;
    ownerMsg[3] = sequence & 0xff;
    ownerMsg.set(queryBytes, 4);
    this.emitToTeam(player as 0 | 1, encodeStocGameMsg(ownerMsg));

    const { redacted } = redactSingleQueryForPublic(queryBytes, 0, true, true);
    const publicMsg = new Uint8Array(4 + redacted.byteLength);
    publicMsg[0] = MSG_UPDATE_CARD;
    publicMsg[1] = player & 0xff;
    publicMsg[2] = location & 0xff;
    publicMsg[3] = sequence & 0xff;
    publicMsg.set(redacted, 4);
    const framedPublic = encodeStocGameMsg(publicMsg);
    this.emitToTeam((1 - player) as 0 | 1, framedPublic);
    this.emitToObservers(framedPublic);
  }
}

export { SERVER_HANDSHAKE };
