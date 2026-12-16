/**
 * Native EDOPro CTOS/STOC binary protocol codec and packet stream framing.
 *
 * Byte offsets, alignment padding, and constants are derived directly from:
 * - gframe/network.h
 * - gframe/config.h & gframe/game.cpp
 * - subprojects/ocgcore/ocgapi_types.h
 * - gframe/generic_duel.cpp & gframe/duelclient.cpp
 */

export const PRO_VERSION = 0x1354;
export const EDOPRO_VERSION_MAJOR = 41;
export const EDOPRO_VERSION_MINOR = 0;
export const EDOPRO_VERSION_PATCH = 2;
export const OCG_VERSION_MAJOR = 11;
export const OCG_VERSION_MINOR = 0;

export const SERVER_HANDSHAKE = 4043399681; // 0xf101f401
export const NETWORK_SERVER_ID = 0x7428;
export const NETWORK_CLIENT_ID = 0xdef6;

export interface ClientVersion {
  client: { major: number; minor: number };
  core: { major: number; minor: number };
}

export const EDOPRO_CLIENT_VERSION: Readonly<ClientVersion> = {
  client: { major: EDOPRO_VERSION_MAJOR, minor: EDOPRO_VERSION_MINOR },
  core: { major: OCG_VERSION_MAJOR, minor: OCG_VERSION_MINOR },
};

export const CLIENT_VERSION_U32 =
  ((EDOPRO_VERSION_MAJOR & 0xff) |
    ((EDOPRO_VERSION_MINOR & 0xff) << 8) |
    ((OCG_VERSION_MAJOR & 0xff) << 16) |
    ((OCG_VERSION_MINOR & 0xff) << 24)) >>>
  0;

export function versionsEqual(a: ClientVersion, b: ClientVersion): boolean {
  return (
    a.client.major === b.client.major &&
    a.client.minor === b.client.minor &&
    a.core.major === b.core.major &&
    a.core.minor === b.core.minor
  );
}

export const NETPLAYER_TYPE_PLAYER1 = 0;
export const NETPLAYER_TYPE_PLAYER2 = 1;
export const NETPLAYER_TYPE_PLAYER3 = 2;
export const NETPLAYER_TYPE_PLAYER4 = 3;
export const NETPLAYER_TYPE_PLAYER5 = 4;
export const NETPLAYER_TYPE_PLAYER6 = 5;
export const NETPLAYER_TYPE_OBSERVER = 7;

export const CTOS_RESPONSE = 0x1;
export const CTOS_UPDATE_DECK = 0x2;
export const CTOS_HAND_RESULT = 0x3;
export const CTOS_TP_RESULT = 0x4;
export const CTOS_PLAYER_INFO = 0x10;
export const CTOS_CREATE_GAME = 0x11;
export const CTOS_JOIN_GAME = 0x12;
export const CTOS_LEAVE_GAME = 0x13;
export const CTOS_SURRENDER = 0x14;
export const CTOS_TIME_CONFIRM = 0x15;
export const CTOS_CHAT = 0x16;
export const CTOS_HS_TODUELIST = 0x20;
export const CTOS_HS_TOOBSERVER = 0x21;
export const CTOS_HS_READY = 0x22;
export const CTOS_HS_NOTREADY = 0x23;
export const CTOS_HS_KICK = 0x24;
export const CTOS_HS_START = 0x25;
export const CTOS_REMATCH_RESPONSE = 0xf0;

export const STOC_GAME_MSG = 0x1;
export const STOC_ERROR_MSG = 0x2;
export const STOC_SELECT_HAND = 0x3;
export const STOC_SELECT_TP = 0x4;
export const STOC_HAND_RESULT = 0x5;
export const STOC_TP_RESULT = 0x6;
export const STOC_CHANGE_SIDE = 0x7;
export const STOC_WAITING_SIDE = 0x8;
export const STOC_CREATE_GAME = 0x11;
export const STOC_JOIN_GAME = 0x12;
export const STOC_TYPE_CHANGE = 0x13;
export const STOC_LEAVE_GAME = 0x14;
export const STOC_DUEL_START = 0x15;
export const STOC_DUEL_END = 0x16;
export const STOC_REPLAY = 0x17;
export const STOC_TIME_LIMIT = 0x18;
export const STOC_CHAT = 0x19;
export const STOC_HS_PLAYER_ENTER = 0x20;
export const STOC_HS_PLAYER_CHANGE = 0x21;
export const STOC_HS_WATCH_CHANGE = 0x22;
export const STOC_NEW_REPLAY = 0x30;
export const STOC_CATCHUP = 0xf0;
export const STOC_REMATCH = 0xf1;
export const STOC_WAITING_REMATCH = 0xf2;
export const STOC_CHAT_2 = 0xf3;

export const PLAYERCHANGE_OBSERVE = 0x8;
export const PLAYERCHANGE_READY = 0x9;
export const PLAYERCHANGE_NOTREADY = 0xa;
export const PLAYERCHANGE_LEAVE = 0xb;

export const ERRMSG_JOINERROR = 0x1;
export const ERRMSG_DECKERROR = 0x2;
export const ERRMSG_SIDEERROR = 0x3;
export const ERRMSG_VERERROR = 0x4;
export const ERRMSG_VERERROR2 = 0x5;

export const JERR_UNABLE = 0;
export const JERR_PASSWORD = 1;
export const JERR_REFUSED = 2;

export const DERR_NONE = 0;
export const DERR_LFLIST = 1;
export const DERR_OCGONLY = 2;
export const DERR_TCGONLY = 3;
export const DERR_UNKNOWNCARD = 4;
export const DERR_CARDCOUNT = 5;
export const DERR_MAINCOUNT = 6;
export const DERR_EXTRACOUNT = 7;
export const DERR_SIDECOUNT = 8;
export const DERR_FORBTYPE = 9;
export const DERR_UNOFFICIALCARD = 10;
export const DERR_INVALIDSIZE = 11;
export const DERR_TOOMANYLEGENDS = 12;
export const DERR_TOOMANYSKILLS = 13;

export const STOC_CHAT2_PTYPE_DUELIST = 0;
export const STOC_CHAT2_PTYPE_OBS = 1;
export const STOC_CHAT2_PTYPE_SYSTEM = 2;
export const STOC_CHAT2_PTYPE_SYSTEM_ERROR = 3;
export const STOC_CHAT2_PTYPE_SYSTEM_SHOUT = 4;

export const MODE_SINGLE = 0x0;
export const MODE_MATCH = 0x1;
export const MODE_TAG = 0x2;
export const MODE_RELAY = 0x3;
export const MODE_ARBITRARY = 0x4;

export const DUEL_STAGE_BEGIN = 0;
export const DUEL_STAGE_FINGER = 1;
export const DUEL_STAGE_FIRSTGO = 2;
export const DUEL_STAGE_DUELING = 3;
export const DUEL_STAGE_SIDING = 4;
export const DUEL_STAGE_END = 5;

/**
 * Exact C++ sizeof() values from gframe/network.h on standard 32/64-bit ABI.
 */
export const STRUCT_SIZES = {
  ClientVersion: 4,
  DeckSizes: 12,
  HostInfo: 68,
  CTOS_HandResult: 1,
  CTOS_TPResult: 1,
  CTOS_PlayerInfo: 40,
  CTOS_CreateGame: 348,
  CTOS_JoinGame: 52,
  CTOS_Kick: 1,
  CTOS_RematchResponse: 1,
  DeckError: 24,
  JoinError: 8,
  VersionError: 8,
  STOC_ErrorMsg: 8,
  STOC_HandResult: 2,
  STOC_CreateGame: 4,
  STOC_JoinGame: 68,
  STOC_TypeChange: 1,
  STOC_ExitGame: 1,
  STOC_TimeLimit: 4,
  STOC_Chat: 514,
  STOC_Chat2: 554,
  STOC_HS_PlayerEnter: 42,
  STOC_HS_PlayerChange: 1,
  STOC_HS_WatchChange: 2,
} as const;

export interface DeckSizeLimit {
  min: number;
  max: number;
}

export interface DeckSizes {
  main: DeckSizeLimit;
  extra: DeckSizeLimit;
  side: DeckSizeLimit;
}

export interface HostInfo {
  lflist: number;
  rule: number;
  mode: number;
  duelRule: number;
  noCheckDeckContent: boolean;
  noShuffleDeck: boolean;
  startLp: number;
  startHand: number;
  drawCount: number;
  timeLimit: number;
  duelFlagHigh: number;
  handshake: number;
  version: ClientVersion;
  team1: number;
  team2: number;
  bestOf: number;
  duelFlagLow: number;
  forbiddentypes: number;
  extraRules: number;
  sizes: DeckSizes;
}

export interface CreateGameData {
  info: HostInfo;
  name: string;
  pass: string;
  notes: string;
}

export interface JoinGameData {
  version: number;
  gameId: number;
  pass: string;
  version2: ClientVersion;
}

export interface UpdateDeckData {
  main: number[];
  extra: number[];
  side: number[];
}

export interface DecodedUpdateDeckData {
  mainc: number;
  sidec: number;
  mainAndExtra: number[];
  side: number[];
}

export type StocErrorMsgData =
  | { type: typeof ERRMSG_JOINERROR; error: number }
  | {
      type: typeof ERRMSG_DECKERROR;
      errorType: number;
      current: number;
      minimum: number;
      maximum: number;
      code: number;
    }
  | { type: typeof ERRMSG_SIDEERROR; code: number }
  | { type: typeof ERRMSG_VERERROR; code: number }
  | { type: typeof ERRMSG_VERERROR2; version: ClientVersion };

export interface RawPacket {
  proto: number;
  payload: Uint8Array;
}

const utf8Encoder = new TextEncoder();
const utf8Decoder = new TextDecoder();

/**
 * Encode a JS string into a fixed-size UTF-16LE buffer (codeUnits * 2 bytes),
 * null-terminated (matching BufferIO::EncodeUTF16).
 */
export function encodeUtf16Fixed(str: string, codeUnits: number): Uint8Array {
  const out = new Uint8Array(codeUnits * 2);
  if (codeUnits <= 0) {
    return out;
  }
  const view = new DataView(out.buffer);
  const maxCopy = Math.min(str.length, codeUnits - 1);
  let writeIdx = 0;
  for (let i = 0; i < maxCopy; i++) {
    const code = str.charCodeAt(i);
    // Avoid splitting a surrogate pair at the truncation boundary.
    if (i === maxCopy - 1 && code >= 0xd800 && code <= 0xdbff) {
      break;
    }
    view.setUint16(writeIdx * 2, code, true);
    writeIdx++;
  }
  view.setUint16(writeIdx * 2, 0, true);
  return out;
}

/**
 * Decode a fixed-size or null-terminated UTF-16LE buffer (matching BufferIO::DecodeUTF16).
 */
export function decodeUtf16Fixed(
  bytes: Uint8Array,
  offset = 0,
  codeUnits = Math.floor((bytes.byteLength - offset) / 2)
): string {
  const availableUnits = Math.max(0, Math.floor((bytes.byteLength - offset) / 2));
  const limit = Math.min(codeUnits, availableUnits);
  if (limit <= 0) {
    return "";
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset + offset, limit * 2);
  const units: number[] = [];
  for (let i = 0; i < limit; i++) {
    const unit = view.getUint16(i * 2, true);
    if (unit === 0) {
      break;
    }
    units.push(unit);
  }
  return String.fromCharCode(...units);
}

/**
 * Encode a null-terminated variable-length UTF-16LE string (for chat packets).
 */
export function encodeUtf16NullTerminated(str: string, maxCodeUnits = 256): Uint8Array {
  const copyCount = Math.min(str.length, Math.max(0, maxCodeUnits - 1));
  let safeCount = copyCount;
  if (safeCount > 0) {
    const last = str.charCodeAt(safeCount - 1);
    if (last >= 0xd800 && last <= 0xdbff) {
      safeCount--;
    }
  }
  const out = new Uint8Array((safeCount + 1) * 2);
  const view = new DataView(out.buffer);
  for (let i = 0; i < safeCount; i++) {
    view.setUint16(i * 2, str.charCodeAt(i), true);
  }
  view.setUint16(safeCount * 2, 0, true);
  return out;
}

function encodeUtf8Fixed(str: string, byteLength: number): Uint8Array {
  const out = new Uint8Array(byteLength);
  if (byteLength <= 0) {
    return out;
  }
  const encoded = utf8Encoder.encode(str);
  const maxCopy = Math.min(encoded.byteLength, byteLength - 1);
  out.set(encoded.subarray(0, maxCopy), 0);
  out[maxCopy] = 0;
  return out;
}

function decodeUtf8Fixed(bytes: Uint8Array, offset: number, byteLength: number): string {
  const slice = bytes.subarray(offset, Math.min(bytes.byteLength, offset + byteLength));
  const nul = slice.indexOf(0);
  const used = nul >= 0 ? slice.subarray(0, nul) : slice;
  return utf8Decoder.decode(used);
}

/**
 * Frame a single EDOPro packet: [uint16_le (1 + payload.length)][uint8 proto][payload].
 */
export function framePacket(proto: number, payload: Uint8Array = new Uint8Array(0)): Uint8Array {
  const frameLen = 1 + payload.byteLength;
  if (frameLen > 0xffff) {
    throw new RangeError(`EDOPro packet too large: ${frameLen} bytes (max 65535)`);
  }
  const out = new Uint8Array(2 + frameLen);
  out[0] = frameLen & 0xff;
  out[1] = (frameLen >>> 8) & 0xff;
  out[2] = proto & 0xff;
  if (payload.byteLength > 0) {
    out.set(payload, 3);
  }
  return out;
}

/**
 * Streaming TCP/WebSocket frame reader handling arbitrary chunk splits and coalesced frames.
 */
export class PacketStreamReader {
  private buffer: Uint8Array = new Uint8Array(0);

  get pendingBytes(): number {
    return this.buffer.byteLength;
  }

  reset(): void {
    this.buffer = new Uint8Array(0);
  }

  push(chunk: Uint8Array): RawPacket[] {
    if (chunk.byteLength > 0) {
      const merged = new Uint8Array(this.buffer.byteLength + chunk.byteLength);
      merged.set(this.buffer, 0);
      merged.set(chunk, this.buffer.byteLength);
      this.buffer = merged;
    }
    return this.drain();
  }

  drain(): RawPacket[] {
    const packets: RawPacket[] = [];
    let offset = 0;
    while (offset + 2 <= this.buffer.byteLength) {
      const packetLen = this.buffer[offset]! | (this.buffer[offset + 1]! << 8);
      if (offset + 2 + packetLen > this.buffer.byteLength) {
        break;
      }
      offset += 2;
      if (packetLen > 0) {
        const proto = this.buffer[offset]!;
        const payload = this.buffer.slice(offset + 1, offset + packetLen);
        packets.push({ proto, payload });
      }
      offset += packetLen;
    }
    if (offset > 0) {
      this.buffer = offset >= this.buffer.byteLength ? new Uint8Array(0) : this.buffer.slice(offset);
    }
    return packets;
  }
}

export function createDefaultHostInfo(overrides: Partial<HostInfo> = {}): HostInfo {
  return {
    lflist: 0,
    rule: 2,
    mode: MODE_SINGLE,
    duelRule: 5,
    noCheckDeckContent: false,
    noShuffleDeck: false,
    startLp: 8000,
    startHand: 5,
    drawCount: 1,
    timeLimit: 0,
    duelFlagHigh: 0,
    handshake: SERVER_HANDSHAKE,
    team1: 1,
    team2: 1,
    bestOf: 1,
    duelFlagLow: 0x2e800, // DUEL_MODE_MR5
    forbiddentypes: 0,
    extraRules: 0,
    ...overrides,
    version: overrides.version
      ? {
          client: { ...overrides.version.client },
          core: { ...overrides.version.core },
        }
      : {
          client: { ...EDOPRO_CLIENT_VERSION.client },
          core: { ...EDOPRO_CLIENT_VERSION.core },
        },
    sizes: overrides.sizes
      ? {
          main: { ...overrides.sizes.main },
          extra: { ...overrides.sizes.extra },
          side: { ...overrides.sizes.side },
        }
      : {
          main: { min: 40, max: 60 },
          extra: { min: 0, max: 15 },
          side: { min: 0, max: 15 },
        },
  };
}

export function writeHostInfo(info: HostInfo, target?: Uint8Array, offset = 0): Uint8Array {
  const out = target ?? new Uint8Array(STRUCT_SIZES.HostInfo);
  const view = new DataView(out.buffer, out.byteOffset + offset, STRUCT_SIZES.HostInfo);
  view.setUint32(0, info.lflist >>> 0, true);
  view.setUint8(4, info.rule & 0xff);
  view.setUint8(5, info.mode & 0xff);
  view.setUint8(6, info.duelRule & 0xff);
  view.setUint8(7, info.noCheckDeckContent ? 1 : 0);
  view.setUint8(8, info.noShuffleDeck ? 1 : 0);
  // offsets 9..11: 3 bytes C++ alignment padding before uint32_t start_lp
  view.setUint32(12, info.startLp >>> 0, true);
  view.setUint8(16, info.startHand & 0xff);
  view.setUint8(17, info.drawCount & 0xff);
  view.setUint16(18, info.timeLimit & 0xffff, true);
  view.setUint32(20, info.duelFlagHigh >>> 0, true);
  view.setUint32(24, info.handshake >>> 0, true);
  view.setUint8(28, info.version.client.major & 0xff);
  view.setUint8(29, info.version.client.minor & 0xff);
  view.setUint8(30, info.version.core.major & 0xff);
  view.setUint8(31, info.version.core.minor & 0xff);
  view.setInt32(32, info.team1 | 0, true);
  view.setInt32(36, info.team2 | 0, true);
  view.setInt32(40, info.bestOf | 0, true);
  view.setUint32(44, info.duelFlagLow >>> 0, true);
  view.setUint32(48, info.forbiddentypes >>> 0, true);
  view.setUint16(52, info.extraRules & 0xffff, true);
  view.setUint16(54, info.sizes.main.min & 0xffff, true);
  view.setUint16(56, info.sizes.main.max & 0xffff, true);
  view.setUint16(58, info.sizes.extra.min & 0xffff, true);
  view.setUint16(60, info.sizes.extra.max & 0xffff, true);
  view.setUint16(62, info.sizes.side.min & 0xffff, true);
  view.setUint16(64, info.sizes.side.max & 0xffff, true);
  // offsets 66..67: 2 bytes C++ trailing alignment padding
  return out;
}

export function readHostInfo(bytes: Uint8Array, offset = 0): HostInfo {
  if (bytes.byteLength - offset < STRUCT_SIZES.HostInfo) {
    throw new RangeError(`HostInfo requires ${STRUCT_SIZES.HostInfo} bytes, got ${bytes.byteLength - offset}`);
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset + offset, STRUCT_SIZES.HostInfo);
  return {
    lflist: view.getUint32(0, true),
    rule: view.getUint8(4),
    mode: view.getUint8(5),
    duelRule: view.getUint8(6),
    noCheckDeckContent: view.getUint8(7) !== 0,
    noShuffleDeck: view.getUint8(8) !== 0,
    startLp: view.getUint32(12, true),
    startHand: view.getUint8(16),
    drawCount: view.getUint8(17),
    timeLimit: view.getUint16(18, true),
    duelFlagHigh: view.getUint32(20, true),
    handshake: view.getUint32(24, true),
    version: {
      client: { major: view.getUint8(28), minor: view.getUint8(29) },
      core: { major: view.getUint8(30), minor: view.getUint8(31) },
    },
    team1: view.getInt32(32, true),
    team2: view.getInt32(36, true),
    bestOf: view.getInt32(40, true),
    duelFlagLow: view.getUint32(44, true),
    forbiddentypes: view.getUint32(48, true),
    extraRules: view.getUint16(52, true),
    sizes: {
      main: { min: view.getUint16(54, true), max: view.getUint16(56, true) },
      extra: { min: view.getUint16(58, true), max: view.getUint16(60, true) },
      side: { min: view.getUint16(62, true), max: view.getUint16(64, true) },
    },
  };
}

// ============================================================================
// CTOS Encoders & Decoders
// ============================================================================

export function encodeCtosPlayerInfo(name: string): Uint8Array {
  return framePacket(CTOS_PLAYER_INFO, encodeUtf16Fixed(name, 20));
}

export function decodeCtosPlayerInfo(payload: Uint8Array): { name: string } {
  const padded = new Uint8Array(STRUCT_SIZES.CTOS_PlayerInfo);
  padded.set(payload.subarray(0, Math.min(payload.byteLength, STRUCT_SIZES.CTOS_PlayerInfo)));
  return { name: decodeUtf16Fixed(padded, 0, 20) };
}

export function encodeCtosCreateGame(data: CreateGameData): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.CTOS_CreateGame);
  writeHostInfo(data.info, payload, 0);
  payload.set(encodeUtf16Fixed(data.name, 20), 68);
  payload.set(encodeUtf16Fixed(data.pass, 20), 108);
  payload.set(encodeUtf8Fixed(data.notes, 200), 148);
  return framePacket(CTOS_CREATE_GAME, payload);
}

export function decodeCtosCreateGame(payload: Uint8Array): CreateGameData {
  const padded = new Uint8Array(STRUCT_SIZES.CTOS_CreateGame);
  padded.set(payload.subarray(0, Math.min(payload.byteLength, STRUCT_SIZES.CTOS_CreateGame)));
  return {
    info: readHostInfo(padded, 0),
    name: decodeUtf16Fixed(padded, 68, 20),
    pass: decodeUtf16Fixed(padded, 108, 20),
    notes: decodeUtf8Fixed(padded, 148, 200),
  };
}

export function encodeCtosJoinGame(data: Partial<JoinGameData> = {}): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.CTOS_JoinGame);
  const view = new DataView(payload.buffer);
  const version = data.version ?? PRO_VERSION;
  const gameId = data.gameId ?? 0;
  const pass = data.pass ?? "";
  const v2 = data.version2 ?? EDOPRO_CLIENT_VERSION;
  view.setUint16(0, version & 0xffff, true);
  // offsets 2..3: 2 bytes C++ alignment padding before uint32_t gameid
  view.setUint32(4, gameId >>> 0, true);
  payload.set(encodeUtf16Fixed(pass, 20), 8);
  view.setUint8(48, v2.client.major & 0xff);
  view.setUint8(49, v2.client.minor & 0xff);
  view.setUint8(50, v2.core.major & 0xff);
  view.setUint8(51, v2.core.minor & 0xff);
  return framePacket(CTOS_JOIN_GAME, payload);
}

export function decodeCtosJoinGame(payload: Uint8Array): JoinGameData {
  if (payload.byteLength < STRUCT_SIZES.CTOS_JoinGame) {
    throw new RangeError(
      `CTOS_JoinGame requires ${STRUCT_SIZES.CTOS_JoinGame} bytes, got ${payload.byteLength}`
    );
  }
  const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  return {
    version: view.getUint16(0, true),
    gameId: view.getUint32(4, true),
    pass: decodeUtf16Fixed(payload, 8, 20),
    version2: {
      client: { major: view.getUint8(48), minor: view.getUint8(49) },
      core: { major: view.getUint8(50), minor: view.getUint8(51) },
    },
  };
}

export function encodeCtosUpdateDeck(deck: UpdateDeckData): Uint8Array {
  const mainc = deck.main.length + deck.extra.length;
  const sidec = deck.side.length;
  const payload = new Uint8Array(8 + (mainc + sidec) * 4);
  const view = new DataView(payload.buffer);
  view.setUint32(0, mainc >>> 0, true);
  view.setUint32(4, sidec >>> 0, true);
  let offset = 8;
  for (const code of deck.main) {
    view.setUint32(offset, code >>> 0, true);
    offset += 4;
  }
  for (const code of deck.extra) {
    view.setUint32(offset, code >>> 0, true);
    offset += 4;
  }
  for (const code of deck.side) {
    view.setUint32(offset, code >>> 0, true);
    offset += 4;
  }
  return framePacket(CTOS_UPDATE_DECK, payload);
}

export function decodeCtosUpdateDeck(payload: Uint8Array): DecodedUpdateDeckData {
  if (payload.byteLength < 8) {
    throw new RangeError(`CTOS_UPDATE_DECK requires at least 8 bytes, got ${payload.byteLength}`);
  }
  const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  const mainc = view.getUint32(0, true);
  const sidec = view.getUint32(4, true);
  const maxEntries = Math.floor((payload.byteLength - 8) / 4);
  if (mainc + sidec > maxEntries) {
    throw new RangeError(
      `CTOS_UPDATE_DECK count mismatch: mainc=${mainc} + sidec=${sidec} exceeds ${maxEntries}`
    );
  }
  const mainAndExtra: number[] = [];
  let offset = 8;
  for (let i = 0; i < mainc; i++) {
    mainAndExtra.push(view.getUint32(offset, true));
    offset += 4;
  }
  const side: number[] = [];
  for (let i = 0; i < sidec; i++) {
    side.push(view.getUint32(offset, true));
    offset += 4;
  }
  return { mainc, sidec, mainAndExtra, side };
}

export function encodeCtosHsToDuelist(): Uint8Array {
  return framePacket(CTOS_HS_TODUELIST);
}

export function encodeCtosHsToObserver(): Uint8Array {
  return framePacket(CTOS_HS_TOOBSERVER);
}

export function encodeCtosHsReady(): Uint8Array {
  return framePacket(CTOS_HS_READY);
}

export function encodeCtosHsNotReady(): Uint8Array {
  return framePacket(CTOS_HS_NOTREADY);
}

export function encodeCtosHsStart(): Uint8Array {
  return framePacket(CTOS_HS_START);
}

export function encodeCtosHsKick(pos: number): Uint8Array {
  return framePacket(CTOS_HS_KICK, new Uint8Array([pos & 0xff]));
}

export function decodeCtosHsKick(payload: Uint8Array): { pos: number } {
  if (payload.byteLength < 1) {
    throw new RangeError("CTOS_HS_KICK requires 1 byte");
  }
  return { pos: payload[0]! };
}

export function encodeCtosHandResult(res: number): Uint8Array {
  return framePacket(CTOS_HAND_RESULT, new Uint8Array([res & 0xff]));
}

export function decodeCtosHandResult(payload: Uint8Array): { res: number } {
  if (payload.byteLength < 1) {
    throw new RangeError("CTOS_HAND_RESULT requires 1 byte");
  }
  return { res: payload[0]! };
}

export function encodeCtosTpResult(res: number): Uint8Array {
  return framePacket(CTOS_TP_RESULT, new Uint8Array([res & 0xff]));
}

export function decodeCtosTpResult(payload: Uint8Array): { res: number } {
  if (payload.byteLength < 1) {
    throw new RangeError("CTOS_TP_RESULT requires 1 byte");
  }
  return { res: payload[0]! };
}

export function encodeCtosResponse(responseBytes: Uint8Array): Uint8Array {
  return framePacket(CTOS_RESPONSE, responseBytes);
}

export function decodeCtosResponse(payload: Uint8Array): { data: Uint8Array } {
  return { data: payload.slice() };
}

export function encodeCtosChat(message: string): Uint8Array {
  return framePacket(CTOS_CHAT, encodeUtf16NullTerminated(message, 256));
}

export function decodeCtosChat(payload: Uint8Array): { message: string } {
  return { message: decodeUtf16Fixed(payload, 0, 256) };
}

export function encodeCtosSurrender(): Uint8Array {
  return framePacket(CTOS_SURRENDER);
}

export function encodeCtosLeaveGame(): Uint8Array {
  return framePacket(CTOS_LEAVE_GAME);
}

export function encodeCtosTimeConfirm(): Uint8Array {
  return framePacket(CTOS_TIME_CONFIRM);
}

export function encodeCtosRematchResponse(rematch: boolean): Uint8Array {
  return framePacket(CTOS_REMATCH_RESPONSE, new Uint8Array([rematch ? 1 : 0]));
}

// ============================================================================
// STOC Encoders & Decoders
// ============================================================================

export function encodeStocCreateGame(gameId: number): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.STOC_CreateGame);
  new DataView(payload.buffer).setUint32(0, gameId >>> 0, true);
  return framePacket(STOC_CREATE_GAME, payload);
}

export function decodeStocCreateGame(payload: Uint8Array): { gameId: number } {
  if (payload.byteLength < 4) {
    throw new RangeError(`STOC_CREATE_GAME requires 4 bytes, got ${payload.byteLength}`);
  }
  return { gameId: new DataView(payload.buffer, payload.byteOffset, 4).getUint32(0, true) };
}

export function encodeStocJoinGame(info: HostInfo): Uint8Array {
  return framePacket(STOC_JOIN_GAME, writeHostInfo(info));
}

export function decodeStocJoinGame(payload: Uint8Array): { info: HostInfo } {
  return { info: readHostInfo(payload, 0) };
}

export function encodeStocTypeChange(type: number): Uint8Array {
  return framePacket(STOC_TYPE_CHANGE, new Uint8Array([type & 0xff]));
}

export function decodeStocTypeChange(payload: Uint8Array): {
  rawType: number;
  selfType: number;
  isHost: boolean;
} {
  if (payload.byteLength < 1) {
    throw new RangeError("STOC_TYPE_CHANGE requires 1 byte");
  }
  const rawType = payload[0]!;
  return {
    rawType,
    selfType: rawType & 0x0f,
    isHost: ((rawType >> 4) & 0x0f) !== 0,
  };
}

export function encodeStocHsPlayerEnter(name: string, pos: number): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.STOC_HS_PlayerEnter);
  payload.set(encodeUtf16Fixed(name, 20), 0);
  payload[40] = pos & 0xff;
  // byte 41: 1 byte C++ trailing alignment padding
  return framePacket(STOC_HS_PLAYER_ENTER, payload);
}

export function decodeStocHsPlayerEnter(payload: Uint8Array): { name: string; pos: number } {
  if (payload.byteLength < 41) {
    throw new RangeError(`STOC_HS_PLAYER_ENTER requires at least 41 bytes, got ${payload.byteLength}`);
  }
  return {
    name: decodeUtf16Fixed(payload, 0, 20),
    pos: payload[40]!,
  };
}

export function encodeStocHsPlayerChange(pos: number, state: number): Uint8Array {
  return framePacket(STOC_HS_PLAYER_CHANGE, new Uint8Array([((pos & 0x0f) << 4) | (state & 0x0f)]));
}

export function decodeStocHsPlayerChange(payload: Uint8Array): {
  status: number;
  pos: number;
  state: number;
} {
  if (payload.byteLength < 1) {
    throw new RangeError("STOC_HS_PLAYER_CHANGE requires 1 byte");
  }
  const status = payload[0]!;
  return {
    status,
    pos: (status >> 4) & 0x0f,
    state: status & 0x0f,
  };
}

export function encodeStocHsWatchChange(watchCount: number): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.STOC_HS_WatchChange);
  new DataView(payload.buffer).setUint16(0, watchCount & 0xffff, true);
  return framePacket(STOC_HS_WATCH_CHANGE, payload);
}

export function decodeStocHsWatchChange(payload: Uint8Array): { watchCount: number } {
  if (payload.byteLength < 2) {
    throw new RangeError(`STOC_HS_WATCH_CHANGE requires 2 bytes, got ${payload.byteLength}`);
  }
  return {
    watchCount: new DataView(payload.buffer, payload.byteOffset, 2).getUint16(0, true),
  };
}

export function encodeStocSelectHand(): Uint8Array {
  return framePacket(STOC_SELECT_HAND);
}

export function encodeStocSelectTp(): Uint8Array {
  return framePacket(STOC_SELECT_TP);
}

export function encodeStocHandResult(res1: number, res2: number): Uint8Array {
  return framePacket(STOC_HAND_RESULT, new Uint8Array([res1 & 0xff, res2 & 0xff]));
}

export function decodeStocHandResult(payload: Uint8Array): { res1: number; res2: number } {
  if (payload.byteLength < 2) {
    throw new RangeError(`STOC_HAND_RESULT requires 2 bytes, got ${payload.byteLength}`);
  }
  return { res1: payload[0]!, res2: payload[1]! };
}

export function encodeStocTpResult(): Uint8Array {
  return framePacket(STOC_TP_RESULT);
}

export function encodeStocDuelStart(): Uint8Array {
  return framePacket(STOC_DUEL_START);
}

export function encodeStocDuelEnd(): Uint8Array {
  return framePacket(STOC_DUEL_END);
}

export function encodeStocGameMsg(msgPayload: Uint8Array): Uint8Array {
  return framePacket(STOC_GAME_MSG, msgPayload);
}

export function decodeStocGameMsg(payload: Uint8Array): { data: Uint8Array } {
  return { data: payload.slice() };
}

export function encodeStocErrorMsg(err: StocErrorMsgData): Uint8Array {
  if (err.type === ERRMSG_DECKERROR) {
    const payload = new Uint8Array(STRUCT_SIZES.DeckError);
    const view = new DataView(payload.buffer);
    view.setUint8(0, ERRMSG_DECKERROR);
    // offsets 1..3: 3 bytes C++ alignment padding
    view.setUint32(4, err.errorType >>> 0, true);
    view.setUint32(8, err.current >>> 0, true);
    view.setUint32(12, err.minimum >>> 0, true);
    view.setUint32(16, err.maximum >>> 0, true);
    view.setUint32(20, err.code >>> 0, true);
    return framePacket(STOC_ERROR_MSG, payload);
  }
  if (err.type === ERRMSG_JOINERROR) {
    const payload = new Uint8Array(STRUCT_SIZES.JoinError);
    const view = new DataView(payload.buffer);
    view.setUint8(0, ERRMSG_JOINERROR);
    view.setUint32(4, err.error >>> 0, true);
    return framePacket(STOC_ERROR_MSG, payload);
  }
  if (err.type === ERRMSG_VERERROR2) {
    const payload = new Uint8Array(STRUCT_SIZES.VersionError);
    const view = new DataView(payload.buffer);
    view.setUint8(0, ERRMSG_VERERROR2);
    view.setUint8(4, err.version.client.major & 0xff);
    view.setUint8(5, err.version.client.minor & 0xff);
    view.setUint8(6, err.version.core.major & 0xff);
    view.setUint8(7, err.version.core.minor & 0xff);
    return framePacket(STOC_ERROR_MSG, payload);
  }
  const payload = new Uint8Array(STRUCT_SIZES.STOC_ErrorMsg);
  const view = new DataView(payload.buffer);
  view.setUint8(0, err.type & 0xff);
  view.setUint32(4, err.code >>> 0, true);
  return framePacket(STOC_ERROR_MSG, payload);
}

export function decodeStocErrorMsg(payload: Uint8Array): StocErrorMsgData {
  if (payload.byteLength < STRUCT_SIZES.STOC_ErrorMsg) {
    throw new RangeError(`STOC_ERROR_MSG requires at least 8 bytes, got ${payload.byteLength}`);
  }
  const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  const type = view.getUint8(0);
  if (type === ERRMSG_JOINERROR) {
    return { type: ERRMSG_JOINERROR, error: view.getUint32(4, true) };
  }
  if (type === ERRMSG_DECKERROR) {
    if (payload.byteLength < STRUCT_SIZES.DeckError) {
      throw new RangeError(`DeckError requires 24 bytes, got ${payload.byteLength}`);
    }
    return {
      type: ERRMSG_DECKERROR,
      errorType: view.getUint32(4, true),
      current: view.getUint32(8, true),
      minimum: view.getUint32(12, true),
      maximum: view.getUint32(16, true),
      code: view.getUint32(20, true),
    };
  }
  if (type === ERRMSG_VERERROR2) {
    return {
      type: ERRMSG_VERERROR2,
      version: {
        client: { major: view.getUint8(4), minor: view.getUint8(5) },
        core: { major: view.getUint8(6), minor: view.getUint8(7) },
      },
    };
  }
  if (type === ERRMSG_SIDEERROR) {
    return { type: ERRMSG_SIDEERROR, code: view.getUint32(4, true) };
  }
  return { type: ERRMSG_VERERROR, code: view.getUint32(4, true) };
}

export function encodeStocChat(player: number, message: string): Uint8Array {
  const msgBytes = encodeUtf16NullTerminated(message, 256);
  const payload = new Uint8Array(2 + msgBytes.byteLength);
  new DataView(payload.buffer).setUint16(0, player & 0xffff, true);
  payload.set(msgBytes, 2);
  return framePacket(STOC_CHAT, payload);
}

export function decodeStocChat(payload: Uint8Array): { player: number; message: string } {
  if (payload.byteLength < 2) {
    throw new RangeError(`STOC_CHAT requires at least 2 bytes, got ${payload.byteLength}`);
  }
  const player = new DataView(payload.buffer, payload.byteOffset, 2).getUint16(0, true);
  return {
    player,
    message: decodeUtf16Fixed(payload, 2, 256),
  };
}

export function encodeStocChat2(data: {
  type: number;
  isTeam: boolean;
  clientName: string;
  message: string;
}): Uint8Array {
  const msgBytes = encodeUtf16NullTerminated(data.message, 256);
  const payload = new Uint8Array(42 + msgBytes.byteLength);
  payload[0] = data.type & 0xff;
  payload[1] = data.isTeam ? 1 : 0;
  payload.set(encodeUtf16Fixed(data.clientName, 20), 2);
  payload.set(msgBytes, 42);
  return framePacket(STOC_CHAT_2, payload);
}

export function decodeStocChat2(payload: Uint8Array): {
  type: number;
  isTeam: boolean;
  clientName: string;
  message: string;
} {
  if (payload.byteLength < 42) {
    throw new RangeError(`STOC_CHAT_2 requires at least 42 bytes, got ${payload.byteLength}`);
  }
  return {
    type: payload[0]!,
    isTeam: payload[1]! !== 0,
    clientName: decodeUtf16Fixed(payload, 2, 20),
    message: decodeUtf16Fixed(payload, 42, 256),
  };
}

export function encodeStocTimeLimit(player: number, leftTime: number): Uint8Array {
  const payload = new Uint8Array(STRUCT_SIZES.STOC_TimeLimit);
  const view = new DataView(payload.buffer);
  view.setUint8(0, player & 0xff);
  // offset 1: 1 byte C++ alignment padding before uint16_t left_time
  view.setUint16(2, leftTime & 0xffff, true);
  return framePacket(STOC_TIME_LIMIT, payload);
}

export function decodeStocTimeLimit(payload: Uint8Array): { player: number; leftTime: number } {
  if (payload.byteLength < STRUCT_SIZES.STOC_TimeLimit) {
    throw new RangeError(`STOC_TIME_LIMIT requires 4 bytes, got ${payload.byteLength}`);
  }
  const view = new DataView(payload.buffer, payload.byteOffset, 4);
  return {
    player: view.getUint8(0),
    leftTime: view.getUint16(2, true),
  };
}

export function encodeStocCatchup(isCatchingUp: boolean): Uint8Array {
  return framePacket(STOC_CATCHUP, new Uint8Array([isCatchingUp ? 1 : 0]));
}

export function decodeStocCatchup(payload: Uint8Array): { isCatchingUp: boolean } {
  if (payload.byteLength < 1) {
    throw new RangeError("STOC_CATCHUP requires 1 byte");
  }
  return { isCatchingUp: payload[0]! !== 0 };
}

export type DecodedCtosPacket =
  | { proto: typeof CTOS_PLAYER_INFO; name: string }
  | { proto: typeof CTOS_CREATE_GAME } & CreateGameData
  | { proto: typeof CTOS_JOIN_GAME } & JoinGameData
  | { proto: typeof CTOS_UPDATE_DECK } & DecodedUpdateDeckData
  | { proto: typeof CTOS_HS_TODUELIST }
  | { proto: typeof CTOS_HS_TOOBSERVER }
  | { proto: typeof CTOS_HS_READY }
  | { proto: typeof CTOS_HS_NOTREADY }
  | { proto: typeof CTOS_HS_START }
  | { proto: typeof CTOS_HS_KICK; pos: number }
  | { proto: typeof CTOS_HAND_RESULT; res: number }
  | { proto: typeof CTOS_TP_RESULT; res: number }
  | { proto: typeof CTOS_RESPONSE; data: Uint8Array }
  | { proto: typeof CTOS_CHAT; message: string }
  | { proto: typeof CTOS_SURRENDER }
  | { proto: typeof CTOS_LEAVE_GAME }
  | { proto: typeof CTOS_TIME_CONFIRM }
  | { proto: typeof CTOS_REMATCH_RESPONSE; rematch: boolean }
  | { proto: number; unknownPayload: Uint8Array };

export function decodeCtosPacket(proto: number, payload: Uint8Array): DecodedCtosPacket {
  switch (proto) {
    case CTOS_PLAYER_INFO:
      return { proto: CTOS_PLAYER_INFO, ...decodeCtosPlayerInfo(payload) };
    case CTOS_CREATE_GAME:
      return { proto: CTOS_CREATE_GAME, ...decodeCtosCreateGame(payload) };
    case CTOS_JOIN_GAME:
      return { proto: CTOS_JOIN_GAME, ...decodeCtosJoinGame(payload) };
    case CTOS_UPDATE_DECK:
      return { proto: CTOS_UPDATE_DECK, ...decodeCtosUpdateDeck(payload) };
    case CTOS_HS_TODUELIST:
      return { proto: CTOS_HS_TODUELIST };
    case CTOS_HS_TOOBSERVER:
      return { proto: CTOS_HS_TOOBSERVER };
    case CTOS_HS_READY:
      return { proto: CTOS_HS_READY };
    case CTOS_HS_NOTREADY:
      return { proto: CTOS_HS_NOTREADY };
    case CTOS_HS_START:
      return { proto: CTOS_HS_START };
    case CTOS_HS_KICK:
      return { proto: CTOS_HS_KICK, ...decodeCtosHsKick(payload) };
    case CTOS_HAND_RESULT:
      return { proto: CTOS_HAND_RESULT, ...decodeCtosHandResult(payload) };
    case CTOS_TP_RESULT:
      return { proto: CTOS_TP_RESULT, ...decodeCtosTpResult(payload) };
    case CTOS_RESPONSE:
      return { proto: CTOS_RESPONSE, ...decodeCtosResponse(payload) };
    case CTOS_CHAT:
      return { proto: CTOS_CHAT, ...decodeCtosChat(payload) };
    case CTOS_SURRENDER:
      return { proto: CTOS_SURRENDER };
    case CTOS_LEAVE_GAME:
      return { proto: CTOS_LEAVE_GAME };
    case CTOS_TIME_CONFIRM:
      return { proto: CTOS_TIME_CONFIRM };
    case CTOS_REMATCH_RESPONSE:
      return { proto: CTOS_REMATCH_RESPONSE, rematch: (payload[0] ?? 0) !== 0 };
    default:
      return { proto, unknownPayload: payload.slice() };
  }
}

export type DecodedStocPacket =
  | { proto: typeof STOC_CREATE_GAME; gameId: number }
  | { proto: typeof STOC_JOIN_GAME; info: HostInfo }
  | { proto: typeof STOC_TYPE_CHANGE; rawType: number; selfType: number; isHost: boolean }
  | { proto: typeof STOC_HS_PLAYER_ENTER; name: string; pos: number }
  | { proto: typeof STOC_HS_PLAYER_CHANGE; status: number; pos: number; state: number }
  | { proto: typeof STOC_HS_WATCH_CHANGE; watchCount: number }
  | { proto: typeof STOC_SELECT_HAND }
  | { proto: typeof STOC_SELECT_TP }
  | { proto: typeof STOC_HAND_RESULT; res1: number; res2: number }
  | { proto: typeof STOC_TP_RESULT }
  | { proto: typeof STOC_CHANGE_SIDE }
  | { proto: typeof STOC_WAITING_SIDE }
  | { proto: typeof STOC_DUEL_START }
  | { proto: typeof STOC_DUEL_END }
  | { proto: typeof STOC_REPLAY }
  | { proto: typeof STOC_LEAVE_GAME }
  | { proto: typeof STOC_GAME_MSG; data: Uint8Array }
  | { proto: typeof STOC_ERROR_MSG; error: StocErrorMsgData }
  | { proto: typeof STOC_CHAT; player: number; message: string }
  | { proto: typeof STOC_CHAT_2; type: number; isTeam: boolean; clientName: string; message: string }
  | { proto: typeof STOC_TIME_LIMIT; player: number; leftTime: number }
  | { proto: typeof STOC_CATCHUP; isCatchingUp: boolean }
  | { proto: typeof STOC_REMATCH }
  | { proto: typeof STOC_WAITING_REMATCH }
  | { proto: number; unknownPayload: Uint8Array };

export function decodeStocPacket(proto: number, payload: Uint8Array): DecodedStocPacket {
  switch (proto) {
    case STOC_CREATE_GAME:
      return { proto: STOC_CREATE_GAME, ...decodeStocCreateGame(payload) };
    case STOC_JOIN_GAME:
      return { proto: STOC_JOIN_GAME, ...decodeStocJoinGame(payload) };
    case STOC_TYPE_CHANGE:
      return { proto: STOC_TYPE_CHANGE, ...decodeStocTypeChange(payload) };
    case STOC_HS_PLAYER_ENTER:
      return { proto: STOC_HS_PLAYER_ENTER, ...decodeStocHsPlayerEnter(payload) };
    case STOC_HS_PLAYER_CHANGE:
      return { proto: STOC_HS_PLAYER_CHANGE, ...decodeStocHsPlayerChange(payload) };
    case STOC_HS_WATCH_CHANGE:
      return { proto: STOC_HS_WATCH_CHANGE, ...decodeStocHsWatchChange(payload) };
    case STOC_SELECT_HAND:
      return { proto: STOC_SELECT_HAND };
    case STOC_SELECT_TP:
      return { proto: STOC_SELECT_TP };
    case STOC_HAND_RESULT:
      return { proto: STOC_HAND_RESULT, ...decodeStocHandResult(payload) };
    case STOC_TP_RESULT:
      return { proto: STOC_TP_RESULT };
    case STOC_CHANGE_SIDE:
      return { proto: STOC_CHANGE_SIDE };
    case STOC_WAITING_SIDE:
      return { proto: STOC_WAITING_SIDE };
    case STOC_DUEL_START:
      return { proto: STOC_DUEL_START };
    case STOC_DUEL_END:
      return { proto: STOC_DUEL_END };
    case STOC_REPLAY:
      return { proto: STOC_REPLAY };
    case STOC_LEAVE_GAME:
      return { proto: STOC_LEAVE_GAME };
    case STOC_GAME_MSG:
      return { proto: STOC_GAME_MSG, ...decodeStocGameMsg(payload) };
    case STOC_ERROR_MSG:
      return { proto: STOC_ERROR_MSG, error: decodeStocErrorMsg(payload) };
    case STOC_CHAT:
      return { proto: STOC_CHAT, ...decodeStocChat(payload) };
    case STOC_CHAT_2:
      return { proto: STOC_CHAT_2, ...decodeStocChat2(payload) };
    case STOC_TIME_LIMIT:
      return { proto: STOC_TIME_LIMIT, ...decodeStocTimeLimit(payload) };
    case STOC_CATCHUP:
      return { proto: STOC_CATCHUP, ...decodeStocCatchup(payload) };
    case STOC_REMATCH:
      return { proto: STOC_REMATCH };
    case STOC_WAITING_REMATCH:
      return { proto: STOC_WAITING_REMATCH };
    default:
      return { proto, unknownPayload: payload.slice() };
  }
}
