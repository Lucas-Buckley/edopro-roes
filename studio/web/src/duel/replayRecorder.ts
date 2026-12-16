/**
 * Browser Replay Recorder, Self-Contained Custom Card Snapshot Archive & Playback Engine.
 *
 * Captures deterministic EDOPro duels (seed, flags, decks, CTOS_RESPONSE stream, and
 * self-contained custom card metadata + Lua scripts + art/pack attribution) into a
 * portable JSON format (`RecordedDuelReplay`) that can be replayed forever via
 * `ReplayPlayer` + `WasmDuelHost` (`ocgcore.wasm`) even after custom packs are deleted.
 */

import { STOC_GAME_MSG, type HostInfo } from "./edoproProtocol.ts";
import {
  DUEL_MODE_MR5,
  DUEL_PSEUDO_SHUFFLE,
  createInitialDuelBoardState,
  parseOcgMessage,
  parseOcgMessages,
  reduceDuelBoardState,
  type DuelBoardState,
  type ParsedOcgMessage,
} from "./ocgMessages.ts";
import {
  WasmDuelHost,
  type CardRegistrationInput,
  type DeckList,
  type EmittedStocPacket,
  type OcgCoreWasmModule,
  type WasmLogEntry,
} from "./wasmDuelHost.ts";

export const REPLAY_FORMAT_VERSION = 1 as const;

export interface RecordedReplayPlayer {
  name: string;
  main: number[];
  extra: number[];
  side: number[];
}

export interface RecordedPackAttribution {
  packKey: string;
  creatorId?: string;
  packId?: string;
  displayName?: string;
  packVersion?: string;
  sourceUrl?: string;
  compatSha256?: string;
}

export interface RecordedArtAttribution {
  filename?: string;
  mimeType?: string;
  dataUrl?: string;
  bytesB64?: string;
  sha256?: string;
  sourceUrl?: string;
}

export interface RecordedCustomCardSnapshot {
  code: number;
  alias?: number;
  setcode?: number | string;
  type: number;
  atk: number;
  def: number;
  linkMarker?: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number | string;
  attribute: number;
  name?: string;
  setId?: string;
  effectText?: string;
  strings?: string[];
  scriptName?: string;
  script?: string;
  art?: RecordedArtAttribution;
  pack?: RecordedPackAttribution;
}

export interface RecordedSharedScript {
  name: string;
  content: string;
  packKey?: string;
}

export interface RecordedDuelResponse {
  seq: number;
  player: 0 | 1;
  bytesB64: string;
}

export interface RecordedDuelSurrender {
  afterSeq: number;
  player: 0 | 1;
}

export interface RecordedDuelSummary {
  turns: number;
  winner: 0 | 1 | null;
  winType?: number | null;
  reason: string;
  finalLp?: [number, number];
}

export interface RecordedDuelReplay {
  version: 1;
  recordedAt: string;
  seedLo: number;
  seedHi: number;
  flags: number;
  flagsHi?: number;
  startLp?: number;
  startHand?: number;
  drawCount?: number;
  noShuffleDeck?: boolean;
  firstPlayer: 0 | 1;
  players: [RecordedReplayPlayer, RecordedReplayPlayer];
  customCards: RecordedCustomCardSnapshot[];
  sharedScripts?: RecordedSharedScript[];
  responses: RecordedDuelResponse[];
  surrender?: RecordedDuelSurrender;
  summary: RecordedDuelSummary;
}

export type ReplayPlayerSetupInput =
  | {
      name: string;
      main: number[];
      extra?: number[];
      side?: number[];
    }
  | {
      name: string;
      deck: DeckList;
    };

export interface RecordedCustomCardInput {
  code?: number;
  passcode?: number;
  alias?: number;
  setcode?: bigint | number | string;
  type: number;
  atk?: number;
  attack?: number;
  def?: number;
  defense?: number;
  linkMarker?: number;
  level?: number;
  lscale?: number | null;
  rscale?: number | null;
  race?: bigint | number | string;
  attribute?: number;
  name?: string;
  setId?: string;
  set_id?: string;
  effectText?: string;
  effect_text?: string;
  strings?: string[];
  scriptName?: string;
  script?: string | Uint8Array;
  art?: RecordedArtAttribution;
  artFilename?: string;
  art_filename?: string;
  pack?: RecordedPackAttribution;
}

export interface ReplayRecorderOptions {
  recordedAt?: string;
  seed?: bigint;
  seedLo?: number;
  seedHi?: number;
  flags?: number;
  flagsHi?: number;
  startLp?: number;
  startHand?: number;
  drawCount?: number;
  noShuffleDeck?: boolean;
  firstPlayer?: 0 | 1;
  players: [ReplayPlayerSetupInput, ReplayPlayerSetupInput];
  customCards?: Iterable<RecordedCustomCardInput>;
  sharedScripts?: Iterable<{ name: string; content: string | Uint8Array; packKey?: string }>;
  summary?: Partial<RecordedDuelSummary>;
}

const utf8Decoder = new TextDecoder();

export function uint8ArrayToBase64(bytes: Uint8Array): string {
  if (bytes.byteLength === 0) return "";
  const chunks: string[] = [];
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.byteLength; i += chunkSize) {
    const sub = bytes.subarray(i, Math.min(bytes.byteLength, i + chunkSize));
    chunks.push(String.fromCharCode(...sub));
  }
  return btoa(chunks.join(""));
}

export function base64ToUint8Array(b64: string): Uint8Array {
  if (!b64) return new Uint8Array(0);
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function serializeBigIntOrNumber(val: bigint | number | string | undefined): number | string | undefined {
  if (val === undefined) return undefined;
  if (typeof val === "number") return val;
  if (typeof val === "string") {
    const parsed = BigInt(val);
    if (parsed >= 0n && parsed <= BigInt(Number.MAX_SAFE_INTEGER)) {
      return Number(parsed);
    }
    return `0x${parsed.toString(16)}`;
  }
  if (val >= 0n && val <= BigInt(Number.MAX_SAFE_INTEGER)) {
    return Number(val);
  }
  return `0x${val.toString(16)}`;
}

function parseBigIntField(val: bigint | number | string | undefined | null): bigint {
  if (val === undefined || val === null || val === "") return 0n;
  if (typeof val === "bigint") return val;
  if (typeof val === "number") return BigInt(Math.trunc(val));
  return BigInt(val);
}

function splitSeed64(seed: bigint): { seedLo: number; seedHi: number } {
  return {
    seedLo: Number(seed & 0xffffffffn) >>> 0,
    seedHi: Number((seed >> 32n) & 0xffffffffn) >>> 0,
  };
}

function combineSeed64(seedLo: number, seedHi: number): bigint {
  return (BigInt(seedHi >>> 0) << 32n) | BigInt(seedLo >>> 0);
}

function normalizePlayerSetup(input: ReplayPlayerSetupInput): RecordedReplayPlayer {
  if ("deck" in input) {
    return {
      name: input.name,
      main: input.deck.main.slice(),
      extra: input.deck.extra.slice(),
      side: (input.deck.side ?? []).slice(),
    };
  }
  return {
    name: input.name,
    main: input.main.slice(),
    extra: (input.extra ?? []).slice(),
    side: (input.side ?? []).slice(),
  };
}

function normalizeCustomCard(input: RecordedCustomCardInput): RecordedCustomCardSnapshot {
  const code = (input.code ?? input.passcode ?? 0) >>> 0;
  if (!code) {
    throw new Error("Custom card snapshot requires a non-zero code/passcode");
  }
  const scriptText =
    input.script === undefined
      ? undefined
      : typeof input.script === "string"
        ? input.script
        : utf8Decoder.decode(input.script);

  const artFilename = input.art?.filename ?? input.artFilename ?? input.art_filename;
  const art: RecordedArtAttribution | undefined =
    input.art || artFilename
      ? {
          ...input.art,
          ...(artFilename ? { filename: artFilename } : {}),
        }
      : undefined;

  const snapshot: RecordedCustomCardSnapshot = {
    code,
    type: input.type >>> 0,
    atk: (input.atk ?? input.attack ?? 0) | 0,
    def: (input.def ?? input.defense ?? input.linkMarker ?? 0) | 0,
    level: (input.level ?? 0) >>> 0,
    race: serializeBigIntOrNumber(input.race ?? 0) ?? 0,
    attribute: (input.attribute ?? 0) >>> 0,
  };

  if (input.alias !== undefined && input.alias !== 0) snapshot.alias = input.alias >>> 0;
  if (input.setcode !== undefined && input.setcode !== 0 && input.setcode !== 0n) {
    snapshot.setcode = serializeBigIntOrNumber(input.setcode);
  }
  if (input.linkMarker !== undefined) snapshot.linkMarker = input.linkMarker >>> 0;
  if (input.lscale !== undefined) snapshot.lscale = input.lscale;
  if (input.rscale !== undefined) snapshot.rscale = input.rscale;
  if (input.name !== undefined) snapshot.name = input.name;
  const setId = input.setId ?? input.set_id;
  if (setId !== undefined) snapshot.setId = setId;
  const effectText = input.effectText ?? input.effect_text;
  if (effectText !== undefined) snapshot.effectText = effectText;
  if (input.strings !== undefined) snapshot.strings = input.strings.slice();
  if (input.scriptName !== undefined) snapshot.scriptName = input.scriptName;
  else if (scriptText !== undefined) snapshot.scriptName = `c${code}.lua`;
  if (scriptText !== undefined) snapshot.script = scriptText;
  if (art !== undefined) snapshot.art = art;
  if (input.pack !== undefined) snapshot.pack = { ...input.pack };

  return snapshot;
}

export function describeWinReason(winType: number | null | undefined, winner: 0 | 1 | null): string {
  if (winner === null) {
    return "Draw";
  }
  switch (winType) {
    case 0:
      return "Surrender";
    case 1:
      return "LP reached 0";
    case 2:
      return "Deck out";
    case 3:
      return "Time limit";
    case 4:
      return "Disconnect";
    default:
      if (typeof winType === "number" && winType >= 0x10) {
        return `Special victory (0x${winType.toString(16)})`;
      }
      return winType === null || winType === undefined ? "Unfinished" : `Victory (type ${winType})`;
  }
}

function mapOcgTeamToPlayerSeat(ocgTeam: number, firstPlayer: 0 | 1): 0 | 1 | null {
  if (ocgTeam !== 0 && ocgTeam !== 1) return null;
  if (firstPlayer === 1) {
    return ocgTeam === 0 ? 1 : 0;
  }
  return ocgTeam;
}

function mapPlayerSeatToOcgTeam(playerSeat: 0 | 1, firstPlayer: 0 | 1): 0 | 1 {
  if (firstPlayer === 1) {
    return playerSeat === 0 ? 1 : 0;
  }
  return playerSeat;
}

function frameOcgPayloads(payloads: Uint8Array[]): Uint8Array {
  let total = 0;
  for (const p of payloads) {
    total += 4 + p.byteLength;
  }
  const buf = new Uint8Array(total);
  const view = new DataView(buf.buffer);
  let offset = 0;
  for (const p of payloads) {
    view.setUint32(offset, p.byteLength >>> 0, true);
    offset += 4;
    buf.set(p, offset);
    offset += p.byteLength;
  }
  return buf;
}

function cloneSummary(summary: RecordedDuelSummary): RecordedDuelSummary {
  return {
    turns: summary.turns,
    winner: summary.winner,
    ...(summary.winType !== undefined ? { winType: summary.winType } : {}),
    reason: summary.reason,
    ...(summary.finalLp ? { finalLp: [summary.finalLp[0], summary.finalLp[1]] } : {}),
  };
}

function cloneReplay(replay: RecordedDuelReplay): RecordedDuelReplay {
  return {
    version: REPLAY_FORMAT_VERSION,
    recordedAt: replay.recordedAt,
    seedLo: replay.seedLo >>> 0,
    seedHi: replay.seedHi >>> 0,
    flags: replay.flags >>> 0,
    ...(replay.flagsHi ? { flagsHi: replay.flagsHi >>> 0 } : {}),
    ...(replay.startLp !== undefined ? { startLp: replay.startLp } : {}),
    ...(replay.startHand !== undefined ? { startHand: replay.startHand } : {}),
    ...(replay.drawCount !== undefined ? { drawCount: replay.drawCount } : {}),
    ...(replay.noShuffleDeck !== undefined ? { noShuffleDeck: replay.noShuffleDeck } : {}),
    firstPlayer: replay.firstPlayer,
    players: [
      {
        name: replay.players[0].name,
        main: replay.players[0].main.slice(),
        extra: replay.players[0].extra.slice(),
        side: replay.players[0].side.slice(),
      },
      {
        name: replay.players[1].name,
        main: replay.players[1].main.slice(),
        extra: replay.players[1].extra.slice(),
        side: replay.players[1].side.slice(),
      },
    ],
    customCards: replay.customCards.map((c) => ({
      ...c,
      ...(c.strings ? { strings: c.strings.slice() } : {}),
      ...(c.art ? { art: { ...c.art } } : {}),
      ...(c.pack ? { pack: { ...c.pack } } : {}),
    })),
    ...(replay.sharedScripts && replay.sharedScripts.length > 0
      ? { sharedScripts: replay.sharedScripts.map((s) => ({ ...s })) }
      : {}),
    responses: replay.responses.map((r) => ({ ...r })),
    ...(replay.surrender ? { surrender: { ...replay.surrender } } : {}),
    summary: cloneSummary(replay.summary),
  };
}

export function parseRecordedDuelReplay(input: string | unknown): RecordedDuelReplay {
  const raw = typeof input === "string" ? (JSON.parse(input) as unknown) : input;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("Invalid replay payload: expected JSON object");
  }
  const obj = raw as Record<string, unknown>;
  if (obj.version !== REPLAY_FORMAT_VERSION) {
    throw new Error(`Unsupported replay version: ${String(obj.version)}`);
  }
  if (typeof obj.recordedAt !== "string" || !obj.recordedAt) {
    throw new Error("Invalid replay: missing recordedAt timestamp");
  }
  if (typeof obj.seedLo !== "number" || typeof obj.seedHi !== "number") {
    throw new Error("Invalid replay: seedLo and seedHi must be numbers");
  }
  if (typeof obj.flags !== "number") {
    throw new Error("Invalid replay: flags must be a number");
  }
  if (obj.firstPlayer !== 0 && obj.firstPlayer !== 1) {
    throw new Error("Invalid replay: firstPlayer must be 0 or 1");
  }
  if (!Array.isArray(obj.players) || obj.players.length !== 2) {
    throw new Error("Invalid replay: players must be a 2-element array");
  }
  for (let i = 0; i < 2; i++) {
    const p = obj.players[i] as Record<string, unknown> | null;
    if (!p || typeof p !== "object" || typeof p.name !== "string" || !Array.isArray(p.main)) {
      throw new Error(`Invalid replay: players[${i}] is malformed`);
    }
  }
  if (!Array.isArray(obj.customCards)) {
    throw new Error("Invalid replay: customCards must be an array");
  }
  if (!Array.isArray(obj.responses)) {
    throw new Error("Invalid replay: responses must be an array");
  }
  if (!obj.summary || typeof obj.summary !== "object") {
    throw new Error("Invalid replay: summary object is required");
  }

  return cloneReplay(obj as unknown as RecordedDuelReplay);
}

/**
 * Records duel setup, self-contained custom card snapshots, and step-by-step CTOS_RESPONSE inputs.
 */
export class ReplayRecorder {
  private readonly recordedAt: string;
  private readonly seedLo: number;
  private readonly seedHi: number;
  private readonly flags: number;
  private readonly flagsHi: number;
  private readonly startLp: number;
  private readonly startHand: number;
  private readonly drawCount: number;
  private readonly noShuffleDeck: boolean;
  private firstPlayer: 0 | 1;
  private players: [RecordedReplayPlayer, RecordedReplayPlayer];
  private readonly customCards = new Map<number, RecordedCustomCardSnapshot>();
  private readonly sharedScripts = new Map<string, RecordedSharedScript>();
  private readonly responses: RecordedDuelResponse[] = [];
  private surrenderInfo: RecordedDuelSurrender | undefined;
  private summary: RecordedDuelSummary;

  constructor(options: ReplayRecorderOptions) {
    this.recordedAt = options.recordedAt ?? new Date().toISOString();
    if (options.seed !== undefined) {
      const split = splitSeed64(options.seed);
      this.seedLo = split.seedLo;
      this.seedHi = split.seedHi;
    } else {
      this.seedLo = (options.seedLo ?? 0) >>> 0;
      this.seedHi = (options.seedHi ?? 0) >>> 0;
    }
    this.noShuffleDeck =
      options.noShuffleDeck ??
      (options.flags !== undefined ? (options.flags & DUEL_PSEUDO_SHUFFLE) !== 0 : false);
    const baseFlags = (options.flags ?? DUEL_MODE_MR5) >>> 0;
    this.flags = this.noShuffleDeck ? (baseFlags | DUEL_PSEUDO_SHUFFLE) >>> 0 : baseFlags;
    this.flagsHi = (options.flagsHi ?? 0) >>> 0;
    this.startLp = options.startLp ?? 8000;
    this.startHand = options.startHand ?? 5;
    this.drawCount = options.drawCount ?? 1;
    this.firstPlayer = options.firstPlayer ?? 0;
    this.players = [
      normalizePlayerSetup(options.players[0]),
      normalizePlayerSetup(options.players[1]),
    ];

    this.summary = {
      turns: options.summary?.turns ?? 0,
      winner: options.summary?.winner ?? null,
      winType: options.summary?.winType ?? null,
      reason: options.summary?.reason ?? "In progress",
      ...(options.summary?.finalLp ? { finalLp: options.summary.finalLp } : {}),
    };

    if (options.customCards) {
      this.addCustomCards(options.customCards);
    }
    if (options.sharedScripts) {
      for (const s of options.sharedScripts) {
        this.addSharedScript(s.name, s.content, s.packKey);
      }
    }
  }

  setFirstPlayer(firstPlayer: 0 | 1): void {
    this.firstPlayer = firstPlayer;
  }

  addCustomCard(card: RecordedCustomCardInput): RecordedCustomCardSnapshot {
    const normalized = normalizeCustomCard(card);
    this.customCards.set(normalized.code, normalized);
    return normalized;
  }

  addCustomCards(cards: Iterable<RecordedCustomCardInput>): number {
    let count = 0;
    for (const card of cards) {
      this.addCustomCard(card);
      count++;
    }
    return count;
  }

  addSharedScript(name: string, content: string | Uint8Array, packKey?: string): void {
    const text = typeof content === "string" ? content : utf8Decoder.decode(content);
    this.sharedScripts.set(name, {
      name,
      content: text,
      ...(packKey ? { packKey } : {}),
    });
  }

  /**
   * Capture a single CTOS_RESPONSE step (`player` is seat index 0 | 1 in `players`).
   */
  recordResponse(player: 0 | 1, responseBytes: Uint8Array): RecordedDuelResponse {
    const entry: RecordedDuelResponse = {
      seq: this.responses.length,
      player,
      bytesB64: uint8ArrayToBase64(responseBytes),
    };
    this.responses.push(entry);
    return { ...entry };
  }

  /**
   * Capture a CTOS_RESPONSE using the OCG core's awaiting player index (`0 | 1`),
   * automatically mapping to `players` seat index if `firstPlayer === 1`.
   */
  recordOcgResponse(ocgPlayer: 0 | 1, responseBytes: Uint8Array): RecordedDuelResponse {
    const seat = mapOcgTeamToPlayerSeat(ocgPlayer, this.firstPlayer) ?? ocgPlayer;
    return this.recordResponse(seat, responseBytes);
  }

  recordSurrender(player: 0 | 1): void {
    this.surrenderInfo = {
      afterSeq: this.responses.length - 1,
      player,
    };
    const winner: 0 | 1 = player === 0 ? 1 : 0;
    this.summary = {
      ...this.summary,
      winner,
      winType: 0,
      reason: "Surrender",
    };
  }

  observeMessages(messages: Iterable<ParsedOcgMessage>): void {
    for (const msg of messages) {
      if (msg.type === "MSG_NEW_TURN") {
        this.summary.turns += 1;
      } else if (msg.type === "MSG_WIN") {
        const winner = mapOcgTeamToPlayerSeat(msg.player, this.firstPlayer);
        this.summary.winner = winner;
        this.summary.winType = msg.winType;
        this.summary.reason = describeWinReason(msg.winType, winner);
      }
    }
  }

  observeStocPacket(packet: EmittedStocPacket): void {
    if (packet.proto === STOC_GAME_MSG && packet.payload.byteLength > 0) {
      this.observeMessages([parseOcgMessage(packet.payload)]);
    }
  }

  finalizeFromBoardState(boardState: DuelBoardState, reason?: string): void {
    const team0Seat = mapOcgTeamToPlayerSeat(0, this.firstPlayer) ?? 0;
    const team1Seat = mapOcgTeamToPlayerSeat(1, this.firstPlayer) ?? 1;
    const lp: [number, number] = [0, 0];
    lp[team0Seat] = boardState.players[0].lp;
    lp[team1Seat] = boardState.players[1].lp;

    const winner =
      boardState.winner !== null
        ? mapOcgTeamToPlayerSeat(boardState.winner.player, this.firstPlayer)
        : null;
    const winType = boardState.winner?.winType ?? null;

    this.summary = {
      turns: Math.max(this.summary.turns, boardState.turn),
      winner,
      winType,
      reason: reason ?? describeWinReason(winType, winner),
      finalLp: lp,
    };
  }

  setSummary(summary: Partial<RecordedDuelSummary>): void {
    this.summary = {
      ...this.summary,
      ...summary,
    };
  }

  get responseCount(): number {
    return this.responses.length;
  }

  toJSON(): RecordedDuelReplay {
    const customCards = Array.from(this.customCards.values()).sort((a, b) => a.code - b.code);
    const sharedScripts = Array.from(this.sharedScripts.values()).sort((a, b) =>
      a.name.localeCompare(b.name)
    );
    return {
      version: REPLAY_FORMAT_VERSION,
      recordedAt: this.recordedAt,
      seedLo: this.seedLo,
      seedHi: this.seedHi,
      flags: this.flags,
      ...(this.flagsHi ? { flagsHi: this.flagsHi } : {}),
      startLp: this.startLp,
      startHand: this.startHand,
      drawCount: this.drawCount,
      noShuffleDeck: this.noShuffleDeck,
      firstPlayer: this.firstPlayer,
      players: [
        {
          name: this.players[0].name,
          main: this.players[0].main.slice(),
          extra: this.players[0].extra.slice(),
          side: this.players[0].side.slice(),
        },
        {
          name: this.players[1].name,
          main: this.players[1].main.slice(),
          extra: this.players[1].extra.slice(),
          side: this.players[1].side.slice(),
        },
      ],
      customCards,
      ...(sharedScripts.length > 0 ? { sharedScripts } : {}),
      responses: this.responses.map((r) => ({ ...r })),
      ...(this.surrenderInfo ? { surrender: { ...this.surrenderInfo } } : {}),
      summary: cloneSummary(this.summary),
    };
  }

  exportPortableJson(pretty = true): string {
    return JSON.stringify(this.toJSON(), null, pretty ? 2 : undefined);
  }
}

export interface ReplayPlayerOptions {
  wasmModule?: OcgCoreWasmModule;
  wasmUrl?: string;
  luaCoreZip?: Uint8Array;
  officialCards?: Iterable<CardRegistrationInput>;
  officialScripts?: Iterable<{ name: string; content: string | Uint8Array }>;
  perspective?: 0 | 1;
}

export interface ReplayStepResult {
  step: number;
  response: RecordedDuelResponse;
  messages: ParsedOcgMessage[];
  boardState: DuelBoardState;
  isFinished: boolean;
}

type SandboxHandle = ReturnType<WasmDuelHost["runDualSeatSandbox"]>;

/**
 * Deterministic Replay Playback Engine wrapping `WasmDuelHost` (`ocgcore.wasm`).
 * Initializes from a self-contained `RecordedDuelReplay` with zero external custom pack
 * dependencies, applies recorded responses step-by-step, and reduces all `MSG_*` packets
 * through `parseOcgMessages` + `reduceDuelBoardState`.
 */
export class ReplayPlayer {
  private readonly replay: RecordedDuelReplay;
  private readonly host: WasmDuelHost;
  private readonly perspective: 0 | 1;
  private readonly customCardMap = new Map<number, RecordedCustomCardSnapshot>();

  private sandbox: SandboxHandle | null = null;
  private watchedPeerId = "seat-0";
  private stepIndex = 0;
  private state: DuelBoardState;
  private lastMessages: ParsedOcgMessage[] = [];
  private allMessages: ParsedOcgMessage[] = [];

  private constructor(
    replay: RecordedDuelReplay,
    host: WasmDuelHost,
    perspective: 0 | 1
  ) {
    this.replay = replay;
    this.host = host;
    this.perspective = perspective;
    this.state = createInitialDuelBoardState(perspective);
    for (const card of replay.customCards) {
      this.customCardMap.set(card.code >>> 0, card);
    }
  }

  static async create(
    replayOrJson: RecordedDuelReplay | string,
    options: ReplayPlayerOptions = {}
  ): Promise<ReplayPlayer> {
    const replay = parseRecordedDuelReplay(replayOrJson);
    const seed = combineSeed64(replay.seedLo, replay.seedHi);
    const noShuffleDeck =
      replay.noShuffleDeck ?? (replay.flags & DUEL_PSEUDO_SHUFFLE) !== 0;

    const hostInfo: Partial<HostInfo> = {
      duelFlagLow: replay.flags >>> 0,
      duelFlagHigh: (replay.flagsHi ?? 0) >>> 0,
      startLp: replay.startLp ?? 8000,
      startHand: replay.startHand ?? 5,
      drawCount: replay.drawCount ?? 1,
      noShuffleDeck,
      noCheckDeckContent: true,
    };

    const host = await WasmDuelHost.create({
      wasmModule: options.wasmModule,
      wasmUrl: options.wasmUrl,
      seed,
      hostInfo,
    });

    if (options.luaCoreZip) {
      await host.registerLuaCoreZip(options.luaCoreZip);
    }
    if (options.officialCards) {
      host.registerCards(options.officialCards);
    }
    if (options.officialScripts) {
      host.registerScripts(options.officialScripts);
    }

    // Register self-contained archived custom pack shared scripts + card metadata + card scripts.
    if (replay.sharedScripts) {
      for (const s of replay.sharedScripts) {
        host.registerScript(s.name, s.content);
      }
    }
    for (const card of replay.customCards) {
      host.registerCard({
        code: card.code,
        alias: card.alias,
        setcode: parseBigIntField(card.setcode),
        type: card.type,
        atk: card.atk,
        def: card.def,
        linkMarker: card.linkMarker,
        level: card.level,
        lscale: card.lscale,
        rscale: card.rscale,
        race: parseBigIntField(card.race),
        attribute: card.attribute,
      });
      if (card.script !== undefined) {
        host.registerScript(card.scriptName ?? `c${card.code}.lua`, card.script);
      }
    }

    const player = new ReplayPlayer(replay, host, options.perspective ?? 0);
    player.reset();
    return player;
  }

  get currentStep(): number {
    return this.stepIndex;
  }

  get totalSteps(): number {
    return this.replay.responses.length;
  }

  get isFinished(): boolean {
    return this.stepIndex >= this.replay.responses.length || !this.host.isDuelActive();
  }

  get boardState(): DuelBoardState {
    return this.state;
  }

  getBoardState(): DuelBoardState {
    return this.state;
  }

  getReplay(): RecordedDuelReplay {
    return cloneReplay(this.replay);
  }

  getCustomCard(code: number): RecordedCustomCardSnapshot | undefined {
    return this.customCardMap.get(code >>> 0);
  }

  getLastMessages(): ParsedOcgMessage[] {
    return this.lastMessages.slice();
  }

  getAllMessages(): ParsedOcgMessage[] {
    return this.allMessages.slice();
  }

  getHost(): WasmDuelHost {
    return this.host;
  }

  drainLogs(): WasmLogEntry[] {
    return this.host.drainLogs();
  }

  dispose(): void {
    this.host.dispose();
  }

  reset(): void {
    this.host.drainEmittedPackets();
    this.stepIndex = 0;
    this.state = createInitialDuelBoardState(this.perspective);
    this.lastMessages = [];
    this.allMessages = [];

    const team0Idx: 0 | 1 = this.replay.firstPlayer === 1 ? 1 : 0;
    const team1Idx: 0 | 1 = team0Idx === 0 ? 1 : 0;
    const p0 = this.replay.players[team0Idx];
    const p1 = this.replay.players[team1Idx];

    const seed = combineSeed64(this.replay.seedLo, this.replay.seedHi);
    const noShuffleDeck =
      this.replay.noShuffleDeck ?? (this.replay.flags & DUEL_PSEUDO_SHUFFLE) !== 0;

    this.watchedPeerId = this.perspective === 0 ? "seat-0" : "seat-1";
    this.sandbox = this.host.runDualSeatSandbox(
      { main: p0.main, extra: p0.extra, side: p0.side },
      { main: p1.main, extra: p1.extra, side: p1.side },
      {
        peer0Id: "seat-0",
        peer1Id: "seat-1",
        name0: p0.name,
        name1: p1.name,
        seed,
        hostInfo: {
          duelFlagLow: this.replay.flags >>> 0,
          duelFlagHigh: (this.replay.flagsHi ?? 0) >>> 0,
          startLp: this.replay.startLp ?? 8000,
          startHand: this.replay.startHand ?? 5,
          drawCount: this.replay.drawCount ?? 1,
          noShuffleDeck,
          noCheckDeckContent: true,
        },
      }
    );

    const openingMsgs = this.consumeAndReduceMessages();
    this.lastMessages = openingMsgs;
    this.allMessages.push(...openingMsgs);

    if (
      this.replay.surrender &&
      this.replay.surrender.afterSeq < 0 &&
      this.host.isDuelActive()
    ) {
      const ocgPlayer = mapPlayerSeatToOcgTeam(
        this.replay.surrender.player,
        this.replay.firstPlayer
      );
      this.sandbox.surrender(ocgPlayer);
      const surrenderMsgs = this.consumeAndReduceMessages();
      this.lastMessages = [...this.lastMessages, ...surrenderMsgs];
      this.allMessages.push(...surrenderMsgs);
    }
  }

  step(): ReplayStepResult | null {
    if (!this.sandbox || this.isFinished) {
      return null;
    }

    const resp = this.replay.responses[this.stepIndex]!;
    const expectedOcgPlayer = mapPlayerSeatToOcgTeam(resp.player, this.replay.firstPlayer);
    const awaiting = this.sandbox.getAwaitingPlayer();
    if (awaiting !== expectedOcgPlayer) {
      throw new Error(
        `Replay desync at step ${resp.seq}: expected awaiting player ${expectedOcgPlayer}, got ${String(awaiting)}`
      );
    }

    const responseBytes = base64ToUint8Array(resp.bytesB64);
    this.sandbox.submitResponse(expectedOcgPlayer, responseBytes);

    const stepMsgs = this.consumeAndReduceMessages();

    if (
      this.replay.surrender &&
      this.replay.surrender.afterSeq === resp.seq &&
      this.host.isDuelActive()
    ) {
      const surrenderOcg = mapPlayerSeatToOcgTeam(
        this.replay.surrender.player,
        this.replay.firstPlayer
      );
      this.sandbox.surrender(surrenderOcg);
      stepMsgs.push(...this.consumeAndReduceMessages());
    }

    this.stepIndex += 1;
    this.lastMessages = stepMsgs;
    this.allMessages.push(...stepMsgs);

    return {
      step: this.stepIndex,
      response: { ...resp },
      messages: stepMsgs,
      boardState: this.state,
      isFinished: this.isFinished,
    };
  }

  playStep(): ReplayStepResult | null {
    return this.step();
  }

  playAll(): ReplayStepResult[] {
    const results: ReplayStepResult[] = [];
    while (!this.isFinished) {
      const res = this.step();
      if (!res) break;
      results.push(res);
    }
    return results;
  }

  stepTo(targetStep: number): void {
    const clamped = Math.max(0, Math.min(targetStep, this.totalSteps));
    if (clamped < this.stepIndex) {
      this.reset();
    }
    while (this.stepIndex < clamped && !this.isFinished) {
      if (!this.step()) break;
    }
  }

  private consumeAndReduceMessages(): ParsedOcgMessage[] {
    const packets = this.host.drainEmittedPackets();
    const payloads: Uint8Array[] = [];
    for (const pkt of packets) {
      if (pkt.target === this.watchedPeerId && pkt.proto === STOC_GAME_MSG && pkt.payload.byteLength > 0) {
        payloads.push(pkt.payload);
      }
    }
    if (payloads.length === 0) {
      return [];
    }
    const stream = frameOcgPayloads(payloads);
    const parsed = parseOcgMessages(stream);
    for (const msg of parsed) {
      this.state = reduceDuelBoardState(this.state, msg, this.perspective);
    }
    return parsed;
  }
}
