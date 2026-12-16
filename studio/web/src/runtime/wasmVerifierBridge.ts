/**
 * Pure TypeScript/JS bridge for running in-browser card verification using
 * `ocgcore.mjs` / `ocgcore.wasm` and `lua-core.zip`.
 *
 * Works in Web Workers (via fetch + DecompressionStream) and Node.js ESM tests.
 */

export const OCG_LOG_TYPE_ERROR = 0;
export const OCG_LOG_TYPE_FROM_SCRIPT = 1;
export const OCG_LOG_TYPE_FOR_DEBUG = 2;
export const OCG_LOG_TYPE_UNDEFINED = 3;

const TYPE_MONSTER = 0x1;
const TYPE_SPELL = 0x2;
const TYPE_TRAP = 0x4;
const TYPE_EFFECT = 0x20;
const TYPE_FUSION = 0x40;
const TYPE_SYNCHRO = 0x2000;
const TYPE_XYZ = 0x800000;
const TYPE_LINK = 0x4000000;
const TYPE_EXTRA = TYPE_FUSION | TYPE_SYNCHRO | TYPE_XYZ | TYPE_LINK;

const LOCATION_DECK = 0x01;
const LOCATION_HAND = 0x02;
const LOCATION_MZONE = 0x04;
const LOCATION_SZONE = 0x08;
const LOCATION_EXTRA = 0x40;

const POS_FACEUP_ATTACK = 0x1;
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

const MSG_RETRY = 1;
const MSG_SELECT_IDLECMD = 11;
const MSG_SELECT_EFFECTYN = 12;
const MSG_SELECT_YESNO = 13;
const MSG_SELECT_OPTION = 14;
const MSG_SELECT_CARD = 15;
const MSG_SELECT_CHAIN = 16;
const MSG_SELECT_PLACE = 18;
const MSG_SELECT_POSITION = 19;
const MSG_SELECT_TRIBUTE = 20;
const MSG_SELECT_DISFIELD = 24;
const MSG_SELECT_UNSELECT_CARD = 26;
const MSG_NEW_TURN = 40;
const MSG_ANNOUNCE_RACE = 140;
const MSG_ANNOUNCE_ATTRIB = 141;
const MSG_ANNOUNCE_CARD = 142;
const MSG_ANNOUNCE_NUMBER = 143;

const DUMMY_CARDS: ReadonlyArray<{
  code: number;
  type: number;
  atk: number;
  def: number;
  level: number;
  race: number;
  attribute: number;
}> = [
  {
    code: 990999901,
    type: TYPE_MONSTER | TYPE_EFFECT,
    atk: 1500,
    def: 1200,
    level: 4,
    race: 1,
    attribute: 1,
  },
  {
    code: 990999902,
    type: TYPE_MONSTER | TYPE_EFFECT,
    atk: 1800,
    def: 1000,
    level: 4,
    race: 2,
    attribute: 32,
  },
  {
    code: 990999903,
    type: TYPE_SPELL,
    atk: 0,
    def: 0,
    level: 0,
    race: 0,
    attribute: 0,
  },
];

const DUMMY_STUB_LUA = "local s,id=GetID()\nfunction s.initial_effect(c) end\n";

export interface WasmVerifierLogEntry {
  type: number;
  text: string;
}

export interface WasmVerifyPayload {
  card?: Record<string, unknown>;
  lua_code?: string;
  extra_scripts?: Record<string, string>;
  code?: number | string;
  dependency_cards?: Array<Record<string, unknown>>;
}

export interface WasmVerifyResult {
  ok: boolean;
  syntax_ok: boolean;
  engine_tested: boolean;
  ocgcore_checked: boolean;
  backend: "ocgcore-wasm";
  errors: string[];
  warnings: string[];
  logs: WasmVerifierLogEntry[];
  trace_events: number;
}

export interface WasmVerifierInitOptions {
  ocgcoreUrl?: string;
  luaCoreZipUrl?: string;
  luaCoreZipBytes?: Uint8Array;
  runtimeBaseUrl?: string;
  assetsBaseUrl?: string;
  locateFile?: (path: string, scriptDirectory?: string) => string;
}

export interface EmscriptenOcgModule {
  HEAPU8: Uint8Array;
  HEAPU32: Uint32Array;
  _malloc(size: number): number;
  _free(ptr: number): void;
  UTF8ToString(ptr: number): string;
  cwrap<T extends (...args: number[]) => unknown>(
    ident: string,
    returnType: string | null,
    argTypes: string[]
  ): T;
}

type OcgcoreFactory = (
  moduleArg?: Record<string, unknown>
) => Promise<EmscriptenOcgModule>;

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder();

let cachedOcgcoreUrl: string | null = null;
let cachedModulePromise: Promise<EmscriptenOcgModule> | null = null;
let cachedModule: EmscriptenOcgModule | null = null;

let cachedLuaCoreKey: string | null = null;
let cachedCoreScriptsPromise: Promise<Map<string, Uint8Array>> | null = null;
let cachedCoreScripts: Map<string, Uint8Array> | null = null;

/**
 * Extract files from a standard PKZIP archive buffer using pure JS and
 * `DecompressionStream("deflate-raw")` with stored-entry (method 0) support.
 */
export async function extractZipEntries(
  zipBytes: Uint8Array
): Promise<Map<string, Uint8Array>> {
  const view = new DataView(
    zipBytes.buffer,
    zipBytes.byteOffset,
    zipBytes.byteLength
  );

  // Locate End of Central Directory (EOCD) signature 0x06054b50 from the tail.
  const minEocdOffset = Math.max(0, zipBytes.byteLength - 65557);
  let eocdOffset = -1;
  for (let pos = zipBytes.byteLength - 22; pos >= minEocdOffset; pos -= 1) {
    if (view.getUint32(pos, true) === 0x06054b50) {
      eocdOffset = pos;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error("Invalid ZIP archive: End of Central Directory not found");
  }

  const totalEntries = view.getUint16(eocdOffset + 10, true);
  const cdOffset = view.getUint32(eocdOffset + 16, true);
  if (cdOffset + totalEntries * 46 > zipBytes.byteLength) {
    throw new Error("Invalid ZIP archive: Central Directory out of bounds");
  }

  const entries = new Map<string, Uint8Array>();
  let cursor = cdOffset;

  for (let i = 0; i < totalEntries; i += 1) {
    if (cursor + 46 > zipBytes.byteLength) {
      throw new Error("Invalid ZIP archive: truncated Central Directory header");
    }
    if (view.getUint32(cursor, true) !== 0x02014b50) {
      throw new Error("Invalid ZIP archive: bad Central Directory signature");
    }

    const compressionMethod = view.getUint16(cursor + 10, true);
    const compressedSize = view.getUint32(cursor + 20, true);
    const nameLen = view.getUint16(cursor + 28, true);
    const extraLen = view.getUint16(cursor + 30, true);
    const commentLen = view.getUint16(cursor + 32, true);
    const localHeaderOffset = view.getUint32(cursor + 42, true);

    const rawName = textDecoder.decode(
      zipBytes.subarray(cursor + 46, cursor + 46 + nameLen)
    );
    cursor += 46 + nameLen + extraLen + commentLen;

    if (!rawName || rawName.endsWith("/")) {
      continue;
    }

    if (localHeaderOffset + 30 > zipBytes.byteLength) {
      throw new Error(`Invalid ZIP archive: bad local header offset for ${rawName}`);
    }
    if (view.getUint32(localHeaderOffset, true) !== 0x04034b50) {
      throw new Error(`Invalid ZIP archive: bad local header signature for ${rawName}`);
    }

    const lhNameLen = view.getUint16(localHeaderOffset + 26, true);
    const lhExtraLen = view.getUint16(localHeaderOffset + 28, true);
    const dataStart = localHeaderOffset + 30 + lhNameLen + lhExtraLen;
    const dataEnd = dataStart + compressedSize;
    if (dataEnd > zipBytes.byteLength) {
      throw new Error(`Invalid ZIP archive: truncated payload for ${rawName}`);
    }

    const compressedSlice = zipBytes.subarray(dataStart, dataEnd);
    let content: Uint8Array;

    if (compressionMethod === 0) {
      content = new Uint8Array(compressedSlice);
    } else if (compressionMethod === 8) {
      if (typeof DecompressionStream === "undefined") {
        throw new Error(
          "DecompressionStream('deflate-raw') is unavailable to extract lua-core.zip"
        );
      }
      const ds = new DecompressionStream("deflate-raw");
      const stream = new Blob([new Uint8Array(compressedSlice)])
        .stream()
        .pipeThrough(ds);
      const buf = await new Response(stream).arrayBuffer();
      content = new Uint8Array(buf);
    } else {
      throw new Error(
        `Unsupported ZIP compression method (${compressionMethod}) for ${rawName}`
      );
    }

    const normalizedName = rawName.replace(/^\.\//, "");
    entries.set(normalizedName, content);
  }

  return entries;
}

async function loadBinaryFromUrl(url: string): Promise<Uint8Array> {
  if (url.startsWith("file://")) {
    const proc = (
      globalThis as unknown as {
        process?: {
          getBuiltinModule?: (
            id: string
          ) => { readFileSync(path: URL): Uint8Array } | undefined;
        };
      }
    ).process;
    const nodeFs = proc?.getBuiltinModule?.("node:fs");
    if (!nodeFs) {
      throw new Error(`Cannot read file:// URL without Node fs: ${url}`);
    }
    const buf = nodeFs.readFileSync(new URL(url));
    return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  }
  const resp = await fetch(url, { credentials: "same-origin" });
  if (!resp.ok) {
    throw new Error(`Failed to fetch ${url} (${resp.status})`);
  }
  return new Uint8Array(await resp.arrayBuffer());
}

function resolveUrls(options: WasmVerifierInitOptions): {
  ocgcoreUrl: string;
  luaCoreZipUrl?: string;
} {
  let ocgcoreUrl = options.ocgcoreUrl?.trim() || "";
  if (!ocgcoreUrl && options.runtimeBaseUrl) {
    ocgcoreUrl = new URL("ocgcore.mjs", options.runtimeBaseUrl).href;
  }
  if (!ocgcoreUrl) {
    throw new Error(
      "ocgcoreUrl or runtimeBaseUrl is required to initialize ocgcore.wasm"
    );
  }

  let luaCoreZipUrl = options.luaCoreZipUrl?.trim() || undefined;
  if (!luaCoreZipUrl && !options.luaCoreZipBytes) {
    if (options.assetsBaseUrl) {
      luaCoreZipUrl = new URL("official/lua-core.zip", options.assetsBaseUrl).href;
    } else if (options.runtimeBaseUrl) {
      const assetsBase = options.runtimeBaseUrl.endsWith("/runtime/")
        ? new URL("../assets/", options.runtimeBaseUrl).href
        : new URL("assets/", options.runtimeBaseUrl).href;
      luaCoreZipUrl = new URL("official/lua-core.zip", assetsBase).href;
    }
  }

  return { ocgcoreUrl, luaCoreZipUrl };
}

/**
 * Load and cache the Emscripten `ocgcore` WASM module and extracted `lua-core.zip` script map.
 */
export async function initWasmVerifierBridge(
  options: WasmVerifierInitOptions = {}
): Promise<{
  module: EmscriptenOcgModule;
  coreScripts: Map<string, Uint8Array>;
}> {
  const { ocgcoreUrl, luaCoreZipUrl } = resolveUrls(options);

  if (cachedModulePromise === null || cachedOcgcoreUrl !== ocgcoreUrl) {
    cachedOcgcoreUrl = ocgcoreUrl;
    cachedModule = null;
    cachedModulePromise = (async () => {
      const imported = (await import(/* @vite-ignore */ ocgcoreUrl)) as {
        default?: OcgcoreFactory;
      };
      const factory = imported?.default;
      if (typeof factory !== "function") {
        throw new Error(`ocgcore factory default export missing at ${ocgcoreUrl}`);
      }
      const locateFile =
        options.locateFile ??
        ((path: string) => new URL(path, ocgcoreUrl).href);
      const mod = await factory({ locateFile });
      cachedModule = mod;
      return mod;
    })().catch((err) => {
      cachedModulePromise = null;
      cachedModule = null;
      throw err;
    });
  }

  const coreKey = options.luaCoreZipBytes
    ? `bytes:${options.luaCoreZipBytes.byteLength}`
    : luaCoreZipUrl ?? "";

  if (
    cachedCoreScriptsPromise === null ||
    (coreKey && cachedLuaCoreKey !== coreKey)
  ) {
    if (!options.luaCoreZipBytes && !luaCoreZipUrl) {
      throw new Error(
        "luaCoreZipBytes or luaCoreZipUrl is required to load core Lua scripts"
      );
    }
    cachedLuaCoreKey = coreKey;
    cachedCoreScripts = null;
    const providedBytes = options.luaCoreZipBytes;
    const zipUrl = luaCoreZipUrl;
    cachedCoreScriptsPromise = (async () => {
      const zipBytes = providedBytes ?? (await loadBinaryFromUrl(zipUrl!));
      const map = await extractZipEntries(zipBytes);
      cachedCoreScripts = map;
      return map;
    })().catch((err) => {
      cachedCoreScriptsPromise = null;
      cachedCoreScripts = null;
      throw err;
    });
  }

  const [module, coreScripts] = await Promise.all([
    cachedModulePromise,
    cachedCoreScriptsPromise,
  ]);
  return { module, coreScripts };
}

/** Return true once `ocgcore` WASM module and `lua-core.zip` scripts are cached in memory. */
export function isWasmVerifierReady(): boolean {
  return cachedModule !== null && cachedCoreScripts !== null;
}

/** Clear cached module & core script map (primarily for unit tests). */
export function resetWasmVerifierCache(): void {
  cachedOcgcoreUrl = null;
  cachedModulePromise = null;
  cachedModule = null;
  cachedLuaCoreKey = null;
  cachedCoreScriptsPromise = null;
  cachedCoreScripts = null;
}

class OcgWasmBindings {
  readonly mod: EmscriptenOcgModule;
  readonly createContext: () => number;
  readonly destroyContext: (ctx: number) => void;
  readonly registerCard: (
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
  readonly registerScript: (
    ctx: number,
    namePtr: number,
    dataPtr: number,
    dataLen: number
  ) => void;
  readonly loadScript: (
    ctx: number,
    namePtr: number,
    dataPtr: number,
    dataLen: number
  ) => number;
  readonly createDuel: (
    ctx: number,
    seedLo: number,
    seedHi: number,
    flagsLo: number,
    flagsHi: number,
    team1Lp: number,
    team1StartHand: number,
    team1Draw: number,
    team2Lp: number,
    team2StartHand: number,
    team2Draw: number
  ) => number;
  readonly addCard: (
    ctx: number,
    team: number,
    code: number,
    codeAlias: number,
    con: number,
    loc: number,
    seq: number,
    pos: number
  ) => void;
  readonly startDuel: (ctx: number) => void;
  readonly process: (ctx: number) => number;
  readonly getMessage: (ctx: number, outLenPtr: number) => number;
  readonly setResponse: (ctx: number, dataPtr: number, dataLen: number) => void;
  readonly drainLogs: (ctx: number) => number;

  constructor(mod: EmscriptenOcgModule) {
    this.mod = mod;
    this.createContext = mod.cwrap("ocg_wasm_create_context", "number", []);
    this.destroyContext = mod.cwrap("ocg_wasm_destroy_context", null, ["number"]);
    this.registerCard = mod.cwrap(
      "ocg_wasm_register_card",
      null,
      Array(14).fill("number")
    );
    this.registerScript = mod.cwrap(
      "ocg_wasm_register_script",
      null,
      Array(4).fill("number")
    );
    this.loadScript = mod.cwrap(
      "ocg_wasm_load_script",
      "number",
      Array(4).fill("number")
    );
    this.createDuel = mod.cwrap(
      "ocg_wasm_create_duel",
      "number",
      Array(11).fill("number")
    );
    this.addCard = mod.cwrap(
      "ocg_wasm_add_card",
      null,
      Array(8).fill("number")
    );
    this.startDuel = mod.cwrap("ocg_wasm_start_duel", null, ["number"]);
    this.process = mod.cwrap("ocg_wasm_process", "number", ["number"]);
    this.getMessage = mod.cwrap("ocg_wasm_get_message", "number", [
      "number",
      "number",
    ]);
    this.setResponse = mod.cwrap("ocg_wasm_set_response", null, [
      "number",
      "number",
      "number",
    ]);
    this.drainLogs = mod.cwrap("ocg_wasm_drain_logs", "number", ["number"]);
  }

  withCString<T>(str: string, fn: (ptr: number) => T): T {
    const bytes = textEncoder.encode(str);
    const ptr = this.mod._malloc(bytes.length + 1);
    try {
      if (bytes.length > 0) {
        this.mod.HEAPU8.set(bytes, ptr);
      }
      this.mod.HEAPU8[ptr + bytes.length] = 0;
      return fn(ptr);
    } finally {
      this.mod._free(ptr);
    }
  }

  withBytes<T>(bytes: Uint8Array, fn: (ptr: number, len: number) => T): T {
    const ptr = this.mod._malloc(Math.max(1, bytes.length));
    try {
      if (bytes.length > 0) {
        this.mod.HEAPU8.set(bytes, ptr);
      }
      return fn(ptr, bytes.length);
    } finally {
      this.mod._free(ptr);
    }
  }

  putScript(ctx: number, name: string, bytes: Uint8Array): void {
    this.withCString(name, (namePtr) => {
      this.withBytes(bytes, (dataPtr, dataLen) => {
        this.registerScript(ctx, namePtr, dataPtr, dataLen);
      });
    });
  }

  putCard(ctx: number, card: Record<string, unknown>, overrideCode?: number): void {
    const code = overrideCode ?? parseIntVal(card.passcode ?? card.id ?? card.code, 0);
    if (code <= 0) return;

    const alias = parseIntVal(card.alias, 0);
    const setcode = parseBigIntVal(card.setcode, 0n);
    const setcodeLo = Number(setcode & 0xffffffffn) >>> 0;
    const setcodeHi = Number((setcode >> 32n) & 0xffffffffn) >>> 0;
    const ctype = parseIntVal(card.type, TYPE_MONSTER | TYPE_EFFECT);
    const isSpellTrap = (ctype & (TYPE_SPELL | TYPE_TRAP)) !== 0;
    const atk = isSpellTrap ? 0 : parseIntVal(card.atk, 1500);
    const defOrLink = isSpellTrap
      ? 0
      : (ctype & TYPE_LINK) !== 0
        ? parseIntVal(card.link_marker ?? card.def, 0)
        : parseIntVal(card.def, 1200);
    const level = isSpellTrap ? 0 : parseIntVal(card.level, 4);
    const lscale = parseIntVal(card.lscale, 0);
    const rscale = parseIntVal(card.rscale, 0);
    const race = isSpellTrap ? 0n : parseBigIntVal(card.race, 1n);
    const raceLo = Number(race & 0xffffffffn) >>> 0;
    const raceHi = Number((race >> 32n) & 0xffffffffn) >>> 0;
    const attribute = isSpellTrap ? 0 : parseIntVal(card.attribute, 1);

    this.registerCard(
      ctx,
      code >>> 0,
      alias >>> 0,
      setcodeLo,
      setcodeHi,
      ctype >>> 0,
      atk | 0,
      defOrLink | 0,
      level >>> 0,
      lscale >>> 0,
      rscale >>> 0,
      raceLo,
      raceHi,
      attribute >>> 0
    );
  }

  readMessageBytes(ctx: number): Uint8Array {
    const lenPtr = this.mod._malloc(4);
    try {
      this.mod.HEAPU32[lenPtr >> 2] = 0;
      const dataPtr = this.getMessage(ctx, lenPtr);
      const len = this.mod.HEAPU32[lenPtr >> 2];
      if (!dataPtr || len === 0) {
        return new Uint8Array(0);
      }
      return this.mod.HEAPU8.slice(dataPtr, dataPtr + len);
    } finally {
      this.mod._free(lenPtr);
    }
  }

  sendResponse(ctx: number, bytes: Uint8Array): void {
    this.withBytes(bytes, (ptr, len) => {
      this.setResponse(ctx, ptr, len);
    });
  }

  readDrainedLogs(ctx: number): WasmVerifierLogEntry[] {
    const ptr = this.drainLogs(ctx);
    const jsonText = this.mod.UTF8ToString(ptr);
    if (!jsonText) return [];
    const parsed = JSON.parse(jsonText) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((entry): entry is Record<string, unknown> => Boolean(entry && typeof entry === "object"))
      .map((entry) => ({
        type: Number(entry.type ?? 0),
        text: String(entry.text ?? ""),
      }));
  }
}

let cachedBindingsMod: EmscriptenOcgModule | null = null;
let cachedBindings: OcgWasmBindings | null = null;

function getBindings(mod: EmscriptenOcgModule): OcgWasmBindings {
  if (cachedBindings && cachedBindingsMod === mod) {
    return cachedBindings;
  }
  cachedBindingsMod = mod;
  cachedBindings = new OcgWasmBindings(mod);
  return cachedBindings;
}

function parseIntVal(val: unknown, fallback = 0): number {
  if (typeof val === "boolean" || val == null) return fallback;
  if (typeof val === "number") {
    return Number.isFinite(val) ? Math.trunc(val) : fallback;
  }
  if (typeof val === "bigint") {
    return Number(val);
  }
  if (typeof val === "string") {
    const s = val.trim();
    if (!s) return fallback;
    const parsed =
      s.toLowerCase().startsWith("0x") || s.toLowerCase().startsWith("-0x")
        ? Number.parseInt(s, 16)
        : Number.parseInt(s, 10);
    return Number.isFinite(parsed) ? parsed : fallback;
  }
  return fallback;
}

function parseBigIntVal(val: unknown, fallback = 0n): bigint {
  if (typeof val === "boolean" || val == null) return fallback;
  if (typeof val === "bigint") return val;
  if (typeof val === "number") {
    return Number.isFinite(val) ? BigInt(Math.trunc(val)) : fallback;
  }
  if (typeof val === "string") {
    const s = val.trim();
    if (!s) return fallback;
    try {
      return BigInt(s);
    } catch {
      return fallback;
    }
  }
  return fallback;
}

class BinaryReader {
  private readonly view: DataView;
  private pos = 0;

  constructor(bytes: Uint8Array) {
    this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  }

  get remaining(): number {
    return this.view.byteLength - this.pos;
  }

  u8(): number {
    const v = this.view.getUint8(this.pos);
    this.pos += 1;
    return v;
  }

  u32(): number {
    const v = this.view.getUint32(this.pos, true);
    this.pos += 4;
    return v;
  }

  u64(): bigint {
    const lo = BigInt(this.u32());
    const hi = BigInt(this.u32());
    return (hi << 32n) | lo;
  }

  skip(bytes: number): void {
    this.pos += bytes;
  }
}

interface FramedMessage {
  msgId: number;
  payload: Uint8Array;
}

function splitFramedMessages(buf: Uint8Array): FramedMessage[] {
  const frames: FramedMessage[] = [];
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  let offset = 0;
  while (offset + 4 <= buf.byteLength) {
    const len = view.getUint32(offset, true);
    offset += 4;
    if (offset + len > buf.byteLength || len === 0) break;
    const payload = buf.subarray(offset, offset + len);
    offset += len;
    frames.push({ msgId: payload[0], payload });
  }
  return frames;
}

function packInt32(val: number): Uint8Array {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setInt32(0, val, true);
  return out;
}

function packUint32(val: number): Uint8Array {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, val >>> 0, true);
  return out;
}

function packUint64(val: bigint): Uint8Array {
  const out = new Uint8Array(8);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, Number(val & 0xffffffffn), true);
  dv.setUint32(4, Number((val >> 32n) & 0xffffffffn), true);
  return out;
}

function packSelectCards(indices: number[]): Uint8Array {
  const out = new Uint8Array(8 + indices.length * 4);
  const dv = new DataView(out.buffer);
  dv.setInt32(0, 0, true);
  dv.setUint32(4, indices.length, true);
  for (let i = 0; i < indices.length; i += 1) {
    dv.setUint32(8 + i * 4, indices[i] >>> 0, true);
  }
  return out;
}

function encodeVerificationResponse(
  frame: FramedMessage,
  targetCode: number,
  state: { activatedOnce: boolean; summonedOnce: boolean; yesnoCount: number }
): Uint8Array | null {
  const r = new BinaryReader(frame.payload);
  const msgId = r.u8();

  switch (msgId) {
    case MSG_SELECT_IDLECMD: {
      r.u8(); // player
      const readList = (seqBytes: number): number[] => {
        const count = r.u32();
        const codes: number[] = [];
        for (let i = 0; i < count; i += 1) {
          codes.push(r.u32());
          r.skip(2 + seqBytes); // con(1) + loc(1) + seq(1|4)
        }
        return codes;
      };
      const summonable = readList(4);
      readList(4); // spsummonable
      readList(1); // repositionable
      readList(4); // msetable
      readList(4); // ssetable
      const actCount = r.u32();
      const activatable: number[] = [];
      for (let i = 0; i < actCount; i += 1) {
        activatable.push(r.u32());
        r.skip(15); // con(1) + loc(1) + seq(4) + desc(8) + clientMode(1)
      }

      if (!state.activatedOnce) {
        const actIdx = activatable.indexOf(targetCode);
        if (actIdx >= 0) {
          state.activatedOnce = true;
          return packUint32((actIdx << 16) | 5);
        }
      }
      if (!state.summonedOnce) {
        const sumIdx = summonable.indexOf(targetCode);
        if (sumIdx >= 0) {
          state.summonedOnce = true;
          return packUint32((sumIdx << 16) | 0);
        }
      }
      return packUint32(7); // To End Phase
    }

    case MSG_SELECT_CHAIN:
      return packInt32(-1);

    case MSG_SELECT_EFFECTYN:
    case MSG_SELECT_YESNO:
      state.yesnoCount += 1;
      return packInt32(state.yesnoCount <= 1 ? 1 : 0);

    case MSG_SELECT_OPTION:
      return packInt32(0);

    case MSG_SELECT_CARD:
    case MSG_SELECT_TRIBUTE: {
      r.u8(); // player
      const cancelable = r.u8() !== 0;
      const minSel = r.u32();
      r.u32(); // maxSel
      const count = r.u32();
      if (minSel === 0 && cancelable) {
        return packInt32(-1);
      }
      const pickCount = Math.min(minSel, count);
      const picks: number[] = [];
      for (let i = 0; i < pickCount; i += 1) {
        picks.push(i);
      }
      return packSelectCards(picks);
    }

    case MSG_SELECT_UNSELECT_CARD: {
      r.u8(); // player
      const finishable = r.u8() !== 0;
      const cancelable = r.u8() !== 0;
      if (finishable || cancelable) {
        return packInt32(-1);
      }
      const out = new Uint8Array(8);
      const dv = new DataView(out.buffer);
      dv.setInt32(0, 1, true);
      dv.setInt32(4, 0, true);
      return out;
    }

    case MSG_SELECT_PLACE:
    case MSG_SELECT_DISFIELD: {
      const player = r.u8();
      const count = Math.max(1, r.u8());
      const flag = r.u32();
      const avail = (~flag) >>> 0;
      const zones: Array<[number, number, number, number]> = [
        [player, LOCATION_MZONE, 7, 0],
        [player, LOCATION_SZONE, 8, 8],
        [1 - player, LOCATION_MZONE, 7, 16],
        [1 - player, LOCATION_SZONE, 8, 24],
      ];
      const chosen: number[] = [];
      for (const [ctrl, loc, maxSeq, shift] of zones) {
        for (let seq = 0; seq < maxSeq; seq += 1) {
          if ((avail & (1 << (shift + seq))) !== 0) {
            chosen.push(ctrl, loc, seq);
            if (chosen.length / 3 >= count) {
              return new Uint8Array(chosen);
            }
          }
        }
      }
      return new Uint8Array([player, LOCATION_MZONE, 0]);
    }

    case MSG_SELECT_POSITION: {
      r.u8(); // player
      r.u32(); // code
      const positions = r.u8();
      for (const bit of [1, 4, 2, 8]) {
        if ((positions & bit) !== 0) {
          return packInt32(bit);
        }
      }
      return packInt32(1);
    }

    case MSG_ANNOUNCE_RACE: {
      r.u8(); // player
      const count = Math.max(1, r.u8());
      const avail = r.u64();
      let mask = 0n;
      let picked = 0;
      for (let bit = 0n; bit < 64n; bit += 1n) {
        if ((avail & (1n << bit)) !== 0n) {
          mask |= 1n << bit;
          picked += 1;
          if (picked >= count) break;
        }
      }
      return packUint64(mask === 0n ? 1n : mask);
    }

    case MSG_ANNOUNCE_ATTRIB: {
      r.u8(); // player
      const count = Math.max(1, r.u8());
      const avail = r.u32();
      let mask = 0;
      let picked = 0;
      for (let bit = 0; bit < 32; bit += 1) {
        if ((avail & (1 << bit)) !== 0) {
          mask |= 1 << bit;
          picked += 1;
          if (picked >= count) break;
        }
      }
      return packUint32(mask === 0 ? 1 : mask);
    }

    case MSG_ANNOUNCE_CARD:
      return packInt32(990999901);

    case MSG_ANNOUNCE_NUMBER:
      return packInt32(0);

    default:
      return null;
  }
}

function isLuaSyntaxErrorMessage(text: string): boolean {
  const lower = text.toLowerCase();
  return (
    lower.includes("expected near") ||
    lower.includes("unexpected symbol") ||
    lower.includes("syntax error") ||
    lower.includes("unfinished string") ||
    lower.includes("unfinished long") ||
    lower.includes("malformed number")
  );
}

/**
 * Synchronously verify a custom card against an already-initialized `ocgcore.wasm`
 * module and `lua-core.zip` script map.
 */
export function verifyCardWithOcgWasmSync(
  payload: WasmVerifyPayload
): WasmVerifyResult {
  if (!cachedModule || !cachedCoreScripts) {
    throw new Error(
      "WASM verifier bridge is not initialized; call initWasmVerifierBridge() first."
    );
  }

  const card = payload.card ?? {};
  const passcode = parseIntVal(
    payload.code ?? card.passcode ?? card.id ?? card.code,
    990999001
  );
  if (passcode <= 0) {
    return {
      ok: false,
      syntax_ok: false,
      engine_tested: false,
      ocgcore_checked: false,
      backend: "ocgcore-wasm",
      errors: [`Invalid passcode: ${passcode}`],
      warnings: [],
      logs: [],
      trace_events: 0,
    };
  }

  const bindings = getBindings(cachedModule);
  const errors: string[] = [];
  const warnings: string[] = [];
  const logs: WasmVerifierLogEntry[] = [];
  let traceEvents = 0;

  const ctx = bindings.createContext();
  if (!ctx) {
    return {
      ok: false,
      syntax_ok: true,
      engine_tested: true,
      ocgcore_checked: true,
      backend: "ocgcore-wasm",
      errors: ["ocg_wasm_create_context returned null"],
      warnings,
      logs,
      trace_events: 0,
    };
  }

  try {
    // 1. Register core Lua scripts extracted from lua-core.zip.
    for (const [name, contentBytes] of cachedCoreScripts.entries()) {
      bindings.putScript(ctx, name, contentBytes);
    }

    // 2. Register dummy cards & stub scripts so filler deck searches/draws never warn.
    const stubBytes = textEncoder.encode(DUMMY_STUB_LUA);
    for (const dummy of DUMMY_CARDS) {
      bindings.putCard(ctx, dummy, dummy.code);
      bindings.putScript(ctx, `c${dummy.code}.lua`, stubBytes);
    }

    // 3. Register dependency cards and their scripts (or stub if metadata-only).
    const registeredDeps: Array<{ code: number; isExtra: boolean }> = [];
    for (const dep of payload.dependency_cards ?? []) {
      if (!dep || typeof dep !== "object") continue;
      const depCode = parseIntVal(dep.passcode ?? dep.id ?? dep.code, 0);
      if (depCode <= 0 || depCode === passcode) continue;
      bindings.putCard(ctx, dep, depCode);
      const depType = parseIntVal(dep.type, TYPE_MONSTER | TYPE_EFFECT);
      registeredDeps.push({
        code: depCode,
        isExtra: (depType & TYPE_EXTRA) !== 0,
      });
      const depLua = dep.lua_source ?? dep.lua_code;
      const depScriptName = `c${depCode}.lua`;
      if (typeof depLua === "string" && depLua.trim()) {
        bindings.putScript(ctx, depScriptName, textEncoder.encode(depLua));
      } else if (
        !(payload.extra_scripts && depScriptName in payload.extra_scripts)
      ) {
        bindings.putScript(ctx, depScriptName, stubBytes);
      }
    }

    // 4. Register target card metadata (takes precedence over dummies/dependencies).
    bindings.putCard(ctx, card, passcode);

    // 5. Register pack/extra helper scripts, then target c<code>.lua script.
    for (const [scriptName, scriptSrc] of Object.entries(
      payload.extra_scripts ?? {}
    )) {
      if (typeof scriptSrc === "string") {
        bindings.putScript(ctx, scriptName, textEncoder.encode(scriptSrc));
      }
    }
    const targetLua =
      typeof payload.lua_code === "string" && payload.lua_code.length > 0
        ? payload.lua_code
        : DUMMY_STUB_LUA;
    bindings.putScript(
      ctx,
      `c${passcode}.lua`,
      textEncoder.encode(targetLua)
    );

    // 6. Create a minimal deterministic MR5 verification duel.
    const createStatus = bindings.createDuel(
      ctx,
      0x777888,
      0,
      (DUEL_MODE_MR5 | DUEL_PSEUDO_SHUFFLE) >>> 0,
      0,
      8000,
      0,
      0,
      8000,
      0,
      0
    );
    if (createStatus !== OCG_DUEL_CREATION_SUCCESS) {
      logs.push(...bindings.readDrainedLogs(ctx));
      errors.push(`ocg_wasm_create_duel failed with status=${createStatus}`);
      return {
        ok: false,
        syntax_ok: true,
        engine_tested: true,
        ocgcore_checked: true,
        backend: "ocgcore-wasm",
        errors,
        warnings,
        logs,
        trace_events: 0,
      };
    }

    // 7. Add cards cleanly; OCG_DuelNewCard loads c<code>.lua inside GetID() context.
    const ctype = parseIntVal(card.type, TYPE_MONSTER | TYPE_EFFECT);
    if ((ctype & TYPE_EXTRA) !== 0) {
      bindings.addCard(
        ctx,
        0,
        passcode,
        0,
        0,
        LOCATION_EXTRA,
        0,
        POS_FACEDOWN_DEFENSE
      );
      bindings.addCard(
        ctx,
        0,
        passcode,
        0,
        0,
        LOCATION_MZONE,
        0,
        POS_FACEUP_ATTACK
      );
    } else if ((ctype & (TYPE_SPELL | TYPE_TRAP)) !== 0) {
      bindings.addCard(
        ctx,
        0,
        passcode,
        0,
        0,
        LOCATION_HAND,
        0,
        POS_FACEDOWN_DEFENSE
      );
      if ((ctype & TYPE_TRAP) !== 0) {
        bindings.addCard(
          ctx,
          0,
          passcode,
          0,
          0,
          LOCATION_SZONE,
          0,
          POS_FACEDOWN_DEFENSE
        );
      }
    } else {
      bindings.addCard(
        ctx,
        0,
        passcode,
        0,
        0,
        LOCATION_HAND,
        0,
        POS_FACEDOWN_DEFENSE
      );
      bindings.addCard(
        ctx,
        0,
        passcode,
        0,
        0,
        LOCATION_MZONE,
        0,
        POS_FACEUP_ATTACK
      );
    }

    const p0Deck: number[] = [
      990999901,
      990999902,
      990999903,
      990999901,
      990999902,
      passcode,
    ];
    let p0ExtraSeq = (ctype & TYPE_EXTRA) !== 0 ? 1 : 0;
    for (const dep of registeredDeps) {
      if (dep.isExtra) {
        bindings.addCard(
          ctx,
          0,
          dep.code,
          0,
          0,
          LOCATION_EXTRA,
          p0ExtraSeq++,
          POS_FACEDOWN_DEFENSE
        );
      } else {
        p0Deck.push(dep.code);
      }
    }
    for (let i = 0; i < p0Deck.length; i += 1) {
      bindings.addCard(
        ctx,
        0,
        p0Deck[i],
        0,
        0,
        LOCATION_DECK,
        i,
        POS_FACEDOWN_DEFENSE
      );
    }
    for (let i = 0; i < 6; i += 1) {
      bindings.addCard(
        ctx,
        1,
        990999901,
        0,
        0,
        LOCATION_DECK,
        i,
        POS_FACEDOWN_DEFENSE
      );
    }

    // 8. Start duel & run bounded verification steps so initial_effect,
    //    conditions, targets, and primary effects execute in ocgcore.
    bindings.startDuel(ctx);
    const loopState = {
      activatedOnce: false,
      summonedOnce: false,
      yesnoCount: 0,
    };

    for (let step = 0; step < 32; step += 1) {
      const status = bindings.process(ctx);
      const msgBytes = bindings.readMessageBytes(ctx);
      const frames = splitFramedMessages(msgBytes);
      traceEvents += frames.length;

      const sawRetry = frames.some((f) => f.msgId === MSG_RETRY);
      if (sawRetry) {
        warnings.push("Verification duel hit MSG_RETRY; stopped stepping early");
        break;
      }

      const sawP1Turn = frames.some(
        (f) =>
          f.msgId === MSG_NEW_TURN &&
          f.payload.length >= 2 &&
          f.payload[1] === 1
      );
      if (sawP1Turn || status === OCG_DUEL_STATUS_END) {
        break;
      }

      if (status === OCG_DUEL_STATUS_AWAITING && frames.length > 0) {
        const prompt = frames[frames.length - 1];
        const response = encodeVerificationResponse(
          prompt,
          passcode,
          loopState
        );
        if (!response) {
          break;
        }
        bindings.sendResponse(ctx, response);
      }
    }

    // 9. Drain ocgcore logs & classify OCG_LOG_TYPE_ERROR (0).
    const drained = bindings.readDrainedLogs(ctx);
    logs.push(...drained);
    for (const entry of drained) {
      if (entry.type === OCG_LOG_TYPE_ERROR) {
        const txt = entry.text.trim();
        if (txt && !errors.includes(txt)) {
          errors.push(txt);
        }
      }
    }
  } finally {
    bindings.destroyContext(ctx);
  }

  const syntaxOk = !errors.some(isLuaSyntaxErrorMessage);
  return {
    ok: errors.length === 0,
    syntax_ok: syntaxOk,
    engine_tested: true,
    ocgcore_checked: true,
    backend: "ocgcore-wasm",
    errors,
    warnings,
    logs,
    trace_events: traceEvents,
  };
}

/**
 * Initialize `ocgcore.wasm` + `lua-core.zip` (cached in memory) if needed and
 * verify a custom card.
 */
export async function verifyCardWithOcgWasm(
  payload: WasmVerifyPayload,
  options?: WasmVerifierInitOptions
): Promise<WasmVerifyResult> {
  if (!isWasmVerifierReady() || options) {
    await initWasmVerifierBridge(options ?? {});
  }
  return verifyCardWithOcgWasmSync(payload);
}
