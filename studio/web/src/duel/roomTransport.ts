/**
 * Cross-platform Web Room Transport, Invite Parser, Optional WebRTC P2P Upgrade,
 * and Browser-Hosted WasmDuelHost Bridge (Wave 7.2).
 */

import {
  PacketStreamReader,
  framePacket,
  type RawPacket,
} from "./edoproProtocol.ts";
import type { EmittedStocPacket, WasmDuelHost } from "./wasmDuelHost.ts";

export const ROOM_CODE_PREFIX = "EDOPRO-ROOM-";
export const ROOM_ID_PATTERN = /^[A-Za-z0-9_-]{4,64}$/;
const B64URL_PATTERN = /^[A-Za-z0-9_-]+$/;
const MAX_DECOMPRESSED_BYTES = 1024 * 1024; // 1 MiB safety cap matching room_host.py

export const DEFAULT_ICE_SERVERS: ReadonlyArray<RTCIceServer> = [
  { urls: "stun:stun.l.google.com:19302" },
  { urls: "stun:stun1.l.google.com:19302" },
];

export type RoomPeerRole = "host" | "guest";
export type ActiveTransportKind = "ws" | "webrtc";

export type RoomTransportState =
  | "idle"
  | "connecting"
  | "connected"
  | "closing"
  | "closed"
  | "error";

export interface InviteRequiredPack {
  pack_key: string;
  source_url: string;
  compat_sha256: string;
  public_key: string;
}

export interface ParsedRoomInvite {
  roomId: string | null;
  relayUrl: string | null;
  webSocketUrl: string | null;
  p2pTicket: string | null;
  host: string | null;
  port: number | null;
  raw: string;
  roomName?: string;
  roomPassword?: string;
  hostCreatorId?: string;
  hostDisplayName?: string;
  transportHint?: string;
  requiredPacks?: InviteRequiredPack[];
  payload?: Record<string, unknown> | null;
}

export interface RoomControlMessage {
  type: string;
  fromRole?: string;
  peerId?: string;
  targetPeerId?: string;
  role?: RoomPeerRole;
  roomId?: string;
  hostConnected?: boolean;
  peers?: string[];
  [key: string]: unknown;
}

export interface WebSocketLike {
  readyState: number;
  binaryType?: string;
  send(data: string | ArrayBufferLike | ArrayBufferView | Blob): void;
  close(code?: number, reason?: string): void;
  addEventListener?(type: string, listener: (event: unknown) => void): void;
  removeEventListener?(type: string, listener: (event: unknown) => void): void;
  onopen?: ((event: unknown) => void) | null;
  onmessage?: ((event: unknown) => void) | null;
  onerror?: ((event: unknown) => void) | null;
  onclose?: ((event: unknown) => void) | null;
}

export interface RTCDataChannelLike {
  label?: string;
  readyState: string;
  binaryType?: string;
  send(data: string | ArrayBufferLike | ArrayBufferView): void;
  close(): void;
  addEventListener?(type: string, listener: (event: unknown) => void): void;
  onopen?: ((event: unknown) => void) | null;
  onmessage?: ((event: unknown) => void) | null;
  onclose?: ((event: unknown) => void) | null;
  onerror?: ((event: unknown) => void) | null;
}

export interface RTCPeerConnectionLike {
  connectionState?: string;
  iceConnectionState?: string;
  createDataChannel(label: string, options?: RTCDataChannelInit): RTCDataChannelLike;
  createOffer(options?: RTCOfferOptions): Promise<RTCSessionDescriptionInit>;
  createAnswer(options?: RTCAnswerOptions): Promise<RTCSessionDescriptionInit>;
  setLocalDescription(description?: RTCSessionDescriptionInit): Promise<void>;
  setRemoteDescription(description: RTCSessionDescriptionInit): Promise<void>;
  addIceCandidate(candidate?: RTCIceCandidateInit | null): Promise<void>;
  close(): void;
  addEventListener?(type: string, listener: (event: unknown) => void): void;
  onicecandidate?: ((event: { candidate?: RTCIceCandidateInit | null }) => void) | null;
  ondatachannel?: ((event: { channel: RTCDataChannelLike }) => void) | null;
  oniceconnectionstatechange?: ((event: unknown) => void) | null;
  onconnectionstatechange?: ((event: unknown) => void) | null;
}

export type WebSocketFactory = (url: string) => WebSocketLike;
export type RTCPeerConnectionFactory = (config: RTCConfiguration) => RTCPeerConnectionLike;

export interface CrossPlayRoomClientOptions {
  role: RoomPeerRole;
  relayUrl?: string;
  roomId?: string;
  webSocketUrl?: string;
  webSocketFactory?: WebSocketFactory;
  enableWebRtcUpgrade?: boolean;
  rtcPeerConnectionFactory?: RTCPeerConnectionFactory;
  iceServers?: ReadonlyArray<RTCIceServer>;
  rtcUpgradeTimeoutMs?: number;
  onPacket?: (packet: RawPacket, meta: { transport: ActiveTransportKind }) => void;
  onBinaryFrame?: (bytes: Uint8Array, meta: { transport: ActiveTransportKind }) => void;
  onControlMessage?: (message: RoomControlMessage) => void;
  onStateChange?: (state: RoomTransportState) => void;
  onTransportChange?: (transport: ActiveTransportKind) => void;
  onError?: (error: Error) => void;
  onClose?: (info: { code?: number; reason?: string }) => void;
}

export interface RoomTransportStats {
  role: RoomPeerRole;
  roomId: string | null;
  peerId: string | null;
  peers: string[];
  hostConnected: boolean;
  state: RoomTransportState;
  activeTransport: ActiveTransportKind;
  rtcState: "disabled" | "idle" | "negotiating" | "connected" | "fallback";
}

// ============================================================================
// Pure-TS RFC 1950 (zlib) / RFC 1951 (deflate) Synchronous Inflater
// ============================================================================

interface HuffmanNode {
  symbol: number;
  zero: HuffmanNode | null;
  one: HuffmanNode | null;
}

const CL_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15];
const LENGTH_BASE = [
  3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
  35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258,
];
const LENGTH_EXTRA = [
  0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
  3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0,
];
const DIST_BASE = [
  1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
  257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577,
];
const DIST_EXTRA = [
  0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
  7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13,
];

function buildHuffmanTree(lengths: number[]): HuffmanNode {
  const maxBits = Math.max(0, ...lengths);
  const blCount = new Array<number>(maxBits + 1).fill(0);
  for (const len of lengths) {
    if (len > 0) {
      blCount[len] = (blCount[len] ?? 0) + 1;
    }
  }
  const nextCode = new Array<number>(maxBits + 1).fill(0);
  let code = 0;
  for (let bits = 1; bits <= maxBits; bits++) {
    code = (code + (blCount[bits - 1] ?? 0)) << 1;
    nextCode[bits] = code;
  }

  const root: HuffmanNode = { symbol: -1, zero: null, one: null };
  for (let sym = 0; sym < lengths.length; sym++) {
    const len = lengths[sym] ?? 0;
    if (len === 0) continue;
    const symCode = nextCode[len]!;
    nextCode[len] = symCode + 1;
    let node = root;
    for (let bitIdx = len - 1; bitIdx >= 0; bitIdx--) {
      const bit = (symCode >>> bitIdx) & 1;
      if (bit === 0) {
        if (!node.zero) node.zero = { symbol: -1, zero: null, one: null };
        node = node.zero;
      } else {
        if (!node.one) node.one = { symbol: -1, zero: null, one: null };
        node = node.one;
      }
    }
    node.symbol = sym;
  }
  return root;
}

const FIXED_LIT_LENGTHS = (() => {
  const lens = new Array<number>(288);
  for (let i = 0; i <= 143; i++) lens[i] = 8;
  for (let i = 144; i <= 255; i++) lens[i] = 9;
  for (let i = 256; i <= 279; i++) lens[i] = 7;
  for (let i = 280; i <= 287; i++) lens[i] = 8;
  return lens;
})();
const FIXED_DIST_LENGTHS = new Array<number>(32).fill(5);
const FIXED_LIT_TREE = buildHuffmanTree(FIXED_LIT_LENGTHS);
const FIXED_DIST_TREE = buildHuffmanTree(FIXED_DIST_LENGTHS);

class BitReader {
  private readonly bytes: Uint8Array;
  private bytePos = 0;
  private bitBuf = 0;
  private bitCount = 0;

  constructor(bytes: Uint8Array, startOffset: number) {
    this.bytes = bytes;
    this.bytePos = startOffset;
  }

  readBits(n: number): number {
    while (this.bitCount < n) {
      if (this.bytePos >= this.bytes.byteLength) {
        throw new Error("Truncated zlib/deflate stream");
      }
      this.bitBuf |= this.bytes[this.bytePos++]! << this.bitCount;
      this.bitCount += 8;
    }
    const mask = (1 << n) - 1;
    const val = this.bitBuf & mask;
    this.bitBuf >>>= n;
    this.bitCount -= n;
    return val;
  }

  alignToByte(): void {
    const skip = this.bitCount & 7;
    if (skip > 0) {
      this.bitBuf >>>= skip;
      this.bitCount -= skip;
    }
  }

  readUint16LE(): number {
    this.alignToByte();
    const lo = this.readBits(8);
    const hi = this.readBits(8);
    return lo | (hi << 8);
  }

  readByteAligned(): number {
    return this.readBits(8);
  }

  decodeSymbol(tree: HuffmanNode): number {
    let node: HuffmanNode | null = tree;
    while (node) {
      if (node.symbol !== -1) {
        return node.symbol;
      }
      const bit = this.readBits(1);
      node = bit === 0 ? node.zero : node.one;
    }
    throw new Error("Invalid Huffman code in zlib stream");
  }
}

export function inflateZlibSync(
  compressed: Uint8Array,
  maxBytes = MAX_DECOMPRESSED_BYTES
): Uint8Array {
  if (compressed.byteLength < 6) {
    throw new Error("Truncated zlib stream");
  }
  const cmf = compressed[0]!;
  const flg = compressed[1]!;
  if ((cmf & 0x0f) !== 8 || ((cmf >>> 4) & 0x0f) > 7) {
    throw new Error("Unsupported zlib compression method");
  }
  if (((cmf << 8) | flg) % 31 !== 0) {
    throw new Error("Invalid zlib header checksum");
  }
  if ((flg & 0x20) !== 0) {
    throw new Error("Preset zlib dictionary is not supported");
  }

  const reader = new BitReader(compressed, 2);
  const out: number[] = [];

  let bfinal = 0;
  do {
    bfinal = reader.readBits(1);
    const btype = reader.readBits(2);

    if (btype === 0) {
      const len = reader.readUint16LE();
      const nlen = reader.readUint16LE();
      if ((len ^ 0xffff) !== nlen) {
        throw new Error("Corrupt stored deflate block length");
      }
      if (out.length + len > maxBytes) {
        throw new Error("Room code payload exceeds maximum allowed size");
      }
      for (let i = 0; i < len; i++) {
        out.push(reader.readByteAligned());
      }
    } else if (btype === 1 || btype === 2) {
      let litTree: HuffmanNode;
      let distTree: HuffmanNode;

      if (btype === 1) {
        litTree = FIXED_LIT_TREE;
        distTree = FIXED_DIST_TREE;
      } else {
        const hlit = reader.readBits(5) + 257;
        const hdist = reader.readBits(5) + 1;
        const hclen = reader.readBits(4) + 4;

        const clLengths = new Array<number>(19).fill(0);
        for (let i = 0; i < hclen; i++) {
          clLengths[CL_ORDER[i]!] = reader.readBits(3);
        }
        const clTree = buildHuffmanTree(clLengths);

        const totalCodes = hlit + hdist;
        const allLengths: number[] = [];
        while (allLengths.length < totalCodes) {
          const sym = reader.decodeSymbol(clTree);
          if (sym < 16) {
            allLengths.push(sym);
          } else if (sym === 16) {
            if (allLengths.length === 0) {
              throw new Error("Invalid repeat code in deflate header");
            }
            const prev = allLengths[allLengths.length - 1]!;
            const repeat = reader.readBits(2) + 3;
            for (let r = 0; r < repeat; r++) allLengths.push(prev);
          } else if (sym === 17) {
            const repeat = reader.readBits(3) + 3;
            for (let r = 0; r < repeat; r++) allLengths.push(0);
          } else if (sym === 18) {
            const repeat = reader.readBits(7) + 11;
            for (let r = 0; r < repeat; r++) allLengths.push(0);
          } else {
            throw new Error(`Invalid code length symbol ${sym}`);
          }
        }
        if (allLengths.length > totalCodes) {
          throw new Error("Overflow in deflate code lengths");
        }
        litTree = buildHuffmanTree(allLengths.slice(0, hlit));
        distTree = buildHuffmanTree(allLengths.slice(hlit, totalCodes));
      }

      while (true) {
        const sym = reader.decodeSymbol(litTree);
        if (sym < 256) {
          if (out.length >= maxBytes) {
            throw new Error("Room code payload exceeds maximum allowed size");
          }
          out.push(sym);
        } else if (sym === 256) {
          break;
        } else {
          const lenIdx = sym - 257;
          if (lenIdx < 0 || lenIdx >= LENGTH_BASE.length) {
            throw new Error(`Invalid deflate length symbol ${sym}`);
          }
          const length =
            LENGTH_BASE[lenIdx]! + reader.readBits(LENGTH_EXTRA[lenIdx]!);
          const distSym = reader.decodeSymbol(distTree);
          if (distSym >= DIST_BASE.length) {
            throw new Error(`Invalid deflate distance symbol ${distSym}`);
          }
          const distance =
            DIST_BASE[distSym]! + reader.readBits(DIST_EXTRA[distSym]!);
          if (distance <= 0 || distance > out.length) {
            throw new Error("Invalid deflate back-reference distance");
          }
          if (out.length + length > maxBytes) {
            throw new Error("Room code payload exceeds maximum allowed size");
          }
          for (let i = 0; i < length; i++) {
            out.push(out[out.length - distance]!);
          }
        }
      }
    } else {
      throw new Error("Reserved deflate block type 3");
    }
  } while (bfinal === 0);

  return Uint8Array.from(out);
}

// ============================================================================
// URL & Invite Parsing
// ============================================================================

const utf8Decoder = new TextDecoder("utf-8", { fatal: true });

export function validateRoomId(roomId: unknown): roomId is string {
  return typeof roomId === "string" && ROOM_ID_PATTERN.test(roomId);
}

export function normalizeRelayBaseUrl(rawUrl: string): string {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    throw new Error("relayUrl must be a non-empty URL");
  }
  const cleaned = rawUrl.trim();
  if (/[\s\r\n]/.test(cleaned)) {
    throw new Error("relayUrl must not contain whitespace or control characters");
  }
  const parsed = new URL(cleaned);
  const scheme = parsed.protocol.toLowerCase();
  if (
    scheme !== "http:" &&
    scheme !== "https:" &&
    scheme !== "ws:" &&
    scheme !== "wss:"
  ) {
    throw new Error(`Unsupported relay URL scheme: ${parsed.protocol}`);
  }
  if (!parsed.hostname) {
    throw new Error(`relayUrl missing hostname: ${rawUrl}`);
  }
  const basePath = parsed.pathname.replace(/\/+$/, "");
  return `${scheme}//${parsed.host}${basePath}`;
}

export function buildRoomWsUrl(
  relayBaseUrl: string,
  roomId: string,
  role: RoomPeerRole
): string {
  if (role !== "host" && role !== "guest") {
    throw new Error(`role must be 'host' or 'guest', got ${String(role)}`);
  }
  if (!validateRoomId(roomId)) {
    throw new Error("roomId must match ^[A-Za-z0-9_-]{4,64}$");
  }
  const normalized = normalizeRelayBaseUrl(relayBaseUrl);
  const parsed = new URL(normalized);
  const wsScheme =
    parsed.protocol === "http:" || parsed.protocol === "ws:" ? "ws:" : "wss:";
  const basePath = parsed.pathname.replace(/\/+$/, "");
  return `${wsScheme}//${parsed.host}${basePath}/room/${roomId}/ws?role=${encodeURIComponent(role)}`;
}

function decodeBase64Url(body: string): Uint8Array {
  if (!body || !B64URL_PATTERN.test(body)) {
    throw new Error("Malformed base64url payload in room code");
  }
  const padded = body + "=".repeat((4 - (body.length % 4)) % 4);
  const std = padded.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(std);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function asOptionalString(val: unknown): string | null {
  return typeof val === "string" && val.trim() ? val.trim() : null;
}

function asOptionalPort(val: unknown): number | null {
  if (typeof val !== "number" || !Number.isInteger(val)) return null;
  if (val < 1 || val > 65535) return null;
  return val;
}

function parseRequiredPacksField(rawPacks: unknown): InviteRequiredPack[] | undefined {
  if (!Array.isArray(rawPacks)) return undefined;
  const result: InviteRequiredPack[] = [];
  for (const item of rawPacks) {
    if (Array.isArray(item) && item.length >= 4) {
      result.push({
        pack_key: String(item[0] ?? ""),
        source_url: String(item[1] ?? ""),
        compat_sha256: String(item[2] ?? ""),
        public_key: String(item[3] ?? ""),
      });
    } else if (item && typeof item === "object") {
      const rec = item as Record<string, unknown>;
      result.push({
        pack_key: String(rec.pack_key ?? rec.packKey ?? ""),
        source_url: String(rec.source_url ?? rec.sourceUrl ?? ""),
        compat_sha256: String(rec.compat_sha256 ?? rec.compatSha256 ?? ""),
        public_key: String(rec.public_key ?? rec.publicKey ?? ""),
      });
    }
  }
  return result;
}

function parseRoomCodePayload(cleanedCode: string): ParsedRoomInvite {
  const body = cleanedCode.slice(ROOM_CODE_PREFIX.length);
  const decodedBytes = decodeBase64Url(body);

  let jsonBytes: Uint8Array;
  // Support both uncompressed UTF-8 JSON and room_host.py zlib-compressed JSON.
  const firstByte = decodedBytes[0];
  if (firstByte === 0x7b /* '{' */ || firstByte === 0x20 || firstByte === 0x0a) {
    try {
      const text = utf8Decoder.decode(decodedBytes);
      if (text.trimStart().startsWith("{")) {
        jsonBytes = decodedBytes;
      } else {
        jsonBytes = inflateZlibSync(decodedBytes);
      }
    } catch {
      jsonBytes = inflateZlibSync(decodedBytes);
    }
  } else {
    jsonBytes = inflateZlibSync(decodedBytes);
  }

  const parsedRaw = JSON.parse(utf8Decoder.decode(jsonBytes)) as unknown;
  if (!parsedRaw || typeof parsedRaw !== "object" || Array.isArray(parsedRaw)) {
    throw new Error("Room invite payload must be a JSON object");
  }
  const obj = parsedRaw as Record<string, unknown>;

  const isCompactWire = "v" in obj || "h" in obj || "wr" in obj || "pt" in obj;
  if (isCompactWire && "v" in obj && obj.v !== 1) {
    throw new Error(`Unsupported room code schema version: ${String(obj.v)}`);
  }

  let relayUrl: string | null = null;
  let roomId: string | null = null;

  const wr = obj.wr ?? obj.web_relay ?? obj.webRelay;
  if (Array.isArray(wr) && wr.length >= 2) {
    relayUrl = asOptionalString(wr[0]);
    roomId = asOptionalString(wr[1]);
  } else if (wr && typeof wr === "object") {
    const wrObj = wr as Record<string, unknown>;
    relayUrl = asOptionalString(wrObj.relay_url ?? wrObj.relayUrl);
    roomId = asOptionalString(wrObj.room_id ?? wrObj.roomId);
  }

  if (!roomId) {
    roomId = asOptionalString(obj.roomId ?? obj.room_id);
  }
  if (!relayUrl) {
    relayUrl = asOptionalString(obj.relayUrl ?? obj.relay_url);
  }

  const normalizedRelay = relayUrl ? normalizeRelayBaseUrl(relayUrl) : null;
  if (roomId && !validateRoomId(roomId)) {
    throw new Error(`Invalid roomId in room code: ${roomId}`);
  }

  const webSocketUrl =
    normalizedRelay && roomId ? buildRoomWsUrl(normalizedRelay, roomId, "guest") : null;

  const host = asOptionalString(obj.h ?? obj.host);
  const port = asOptionalPort(obj.p ?? obj.port);
  const p2pTicket = asOptionalString(obj.pt ?? obj.p2p_ticket ?? obj.p2pTicket);

  return {
    roomId,
    relayUrl: normalizedRelay,
    webSocketUrl,
    p2pTicket,
    host,
    port,
    raw: cleanedCode,
    roomName: typeof (obj.n ?? obj.room_name ?? obj.roomName) === "string"
      ? String(obj.n ?? obj.room_name ?? obj.roomName)
      : undefined,
    roomPassword: typeof (obj.pw ?? obj.room_password ?? obj.roomPassword) === "string"
      ? String(obj.pw ?? obj.room_password ?? obj.roomPassword)
      : undefined,
    hostCreatorId: typeof (obj.cid ?? obj.host_creator_id ?? obj.hostCreatorId) === "string"
      ? String(obj.cid ?? obj.host_creator_id ?? obj.hostCreatorId)
      : undefined,
    hostDisplayName: typeof (obj.dn ?? obj.host_display_name ?? obj.hostDisplayName) === "string"
      ? String(obj.dn ?? obj.host_display_name ?? obj.hostDisplayName)
      : undefined,
    transportHint: typeof (obj.th ?? obj.transport_hint ?? obj.transportHint) === "string"
      ? String(obj.th ?? obj.transport_hint ?? obj.transportHint)
      : undefined,
    requiredPacks: parseRequiredPacksField(obj.rp ?? obj.required_packs ?? obj.requiredPacks),
    payload: obj,
  };
}

/**
 * Parse:
 * - Raw `EDOPRO-ROOM-...` invite code (uncompressed or zlib-compressed base64url JSON)
 * - URL with `?room=...` (carrying an invite code or room ID, with optional `&relay=...`)
 * - `<relayUrl>/room/<roomId>` (or `/ws` / `/status`) URL
 */
export function parseRoomInviteInput(input: string): ParsedRoomInvite {
  if (typeof input !== "string" || !input.trim()) {
    throw new Error("Room invite input must be a non-empty string");
  }
  const trimmed = input.trim();

  if (trimmed.startsWith(ROOM_CODE_PREFIX)) {
    return parseRoomCodePayload(trimmed);
  }

  let parsedUrl: URL | null = null;
  const hasScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed);
  const isRelativeQuery = trimmed.startsWith("?") || trimmed.startsWith("/?");
  if (hasScheme || isRelativeQuery) {
    try {
      parsedUrl = new URL(trimmed, "https://placeholder.local");
    } catch {
      parsedUrl = null;
    }
  }

  if (parsedUrl) {
    const roomParam = parsedUrl.searchParams.get("room")?.trim() ?? "";
    const relayParam = (
      parsedUrl.searchParams.get("relay") ??
      parsedUrl.searchParams.get("relayUrl") ??
      parsedUrl.searchParams.get("relay_url") ??
      ""
    ).trim();

    if (roomParam) {
      if (roomParam.startsWith(ROOM_CODE_PREFIX)) {
        const inner = parseRoomCodePayload(roomParam);
        const fallbackRelay = relayParam
          ? normalizeRelayBaseUrl(relayParam)
          : inner.relayUrl;
        const wsUrl =
          fallbackRelay && inner.roomId
            ? buildRoomWsUrl(fallbackRelay, inner.roomId, "guest")
            : inner.webSocketUrl;
        return {
          ...inner,
          relayUrl: fallbackRelay,
          webSocketUrl: wsUrl,
          raw: trimmed,
        };
      }

      if (!validateRoomId(roomParam)) {
        throw new Error(`Invalid room query parameter: ${roomParam}`);
      }
      const scheme = parsedUrl.protocol.toLowerCase();
      const canUseOrigin =
        hasScheme &&
        (scheme === "http:" || scheme === "https:" || scheme === "ws:" || scheme === "wss:");
      const relayUrl = relayParam
        ? normalizeRelayBaseUrl(relayParam)
        : canUseOrigin
          ? normalizeRelayBaseUrl(`${scheme}//${parsedUrl.host}`)
          : null;
      const webSocketUrl = relayUrl ? buildRoomWsUrl(relayUrl, roomParam, "guest") : null;
      return {
        roomId: roomParam,
        relayUrl,
        webSocketUrl,
        p2pTicket: asOptionalString(parsedUrl.searchParams.get("p2pTicket") ?? parsedUrl.searchParams.get("pt")),
        host: null,
        port: null,
        raw: trimmed,
      };
    }

    const pathMatch = parsedUrl.pathname.match(
      /^(.*)\/room\/([A-Za-z0-9_-]{4,64})(?:\/(?:ws|status))?\/?$/
    );
    if (pathMatch) {
      const basePath = (pathMatch[1] ?? "").replace(/\/+$/, "");
      const roomId = pathMatch[2]!;
      const scheme = parsedUrl.protocol.toLowerCase();
      if (
        scheme !== "http:" &&
        scheme !== "https:" &&
        scheme !== "ws:" &&
        scheme !== "wss:"
      ) {
        throw new Error(`Unsupported relay URL scheme: ${parsedUrl.protocol}`);
      }
      const relayUrl = normalizeRelayBaseUrl(`${scheme}//${parsedUrl.host}${basePath}`);
      const webSocketUrl = buildRoomWsUrl(relayUrl, roomId, "guest");
      return {
        roomId,
        relayUrl,
        webSocketUrl,
        p2pTicket: null,
        host: null,
        port: null,
        raw: trimmed,
      };
    }
  }

  throw new Error(`Unrecognized room invite or relay URL: ${trimmed}`);
}

// ============================================================================
// CrossPlayRoomClient (Edge Worker WSS Relay + Optional WebRTC DataChannel)
// ============================================================================

const WS_READY_CONNECTING = 0;
const WS_READY_OPEN = 1;

function attachSocketHandlers(
  ws: WebSocketLike,
  handlers: {
    onOpen: () => void;
    onMessage: (data: unknown) => void;
    onError: (err: unknown) => void;
    onClose: (event: unknown) => void;
  }
): () => void {
  if (typeof ws.addEventListener === "function") {
    const openH = () => handlers.onOpen();
    const msgH = (ev: unknown) => {
      const data = ev && typeof ev === "object" && "data" in ev ? (ev as { data: unknown }).data : ev;
      handlers.onMessage(data);
    };
    const errH = (ev: unknown) => handlers.onError(ev);
    const closeH = (ev: unknown) => handlers.onClose(ev);
    ws.addEventListener("open", openH);
    ws.addEventListener("message", msgH);
    ws.addEventListener("error", errH);
    ws.addEventListener("close", closeH);
    return () => {
      if (typeof ws.removeEventListener === "function") {
        ws.removeEventListener("open", openH);
        ws.removeEventListener("message", msgH);
        ws.removeEventListener("error", errH);
        ws.removeEventListener("close", closeH);
      }
    };
  }

  ws.onopen = () => handlers.onOpen();
  ws.onmessage = (ev: unknown) => {
    const data = ev && typeof ev === "object" && "data" in ev ? (ev as { data: unknown }).data : ev;
    handlers.onMessage(data);
  };
  ws.onerror = (ev: unknown) => handlers.onError(ev);
  ws.onclose = (ev: unknown) => handlers.onClose(ev);
  return () => {
    ws.onopen = null;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
  };
}

function attachDataChannelHandlers(
  dc: RTCDataChannelLike,
  handlers: {
    onOpen: () => void;
    onMessage: (data: unknown) => void;
    onError: (err: unknown) => void;
    onClose: () => void;
  }
): void {
  if (typeof dc.addEventListener === "function") {
    dc.addEventListener("open", () => handlers.onOpen());
    dc.addEventListener("message", (ev: unknown) => {
      const data = ev && typeof ev === "object" && "data" in ev ? (ev as { data: unknown }).data : ev;
      handlers.onMessage(data);
    });
    dc.addEventListener("error", (ev: unknown) => handlers.onError(ev));
    dc.addEventListener("close", () => handlers.onClose());
    return;
  }
  dc.onopen = () => handlers.onOpen();
  dc.onmessage = (ev: unknown) => {
    const data = ev && typeof ev === "object" && "data" in ev ? (ev as { data: unknown }).data : ev;
    handlers.onMessage(data);
  };
  dc.onerror = (ev: unknown) => handlers.onError(ev);
  dc.onclose = () => handlers.onClose();
}

async function coerceBinaryBytes(data: unknown): Promise<Uint8Array | null> {
  if (data instanceof Uint8Array) return data;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  if (ArrayBuffer.isView(data)) {
    return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  }
  if (typeof Blob !== "undefined" && data instanceof Blob) {
    return new Uint8Array(await data.arrayBuffer());
  }
  return null;
}

export class CrossPlayRoomClient {
  readonly role: RoomPeerRole;
  readonly roomId: string | null;
  readonly relayUrl: string | null;
  readonly webSocketUrl: string;
  readonly enableWebRtcUpgrade: boolean;

  private readonly webSocketFactory: WebSocketFactory;
  private readonly rtcPeerConnectionFactory: RTCPeerConnectionFactory | null;
  private readonly iceServers: RTCIceServer[];
  private readonly rtcUpgradeTimeoutMs: number;

  private ws: WebSocketLike | null = null;
  private detachWsListeners: (() => void) | null = null;
  private state: RoomTransportState = "idle";
  private activeTransport: ActiveTransportKind = "ws";
  private rtcState: "disabled" | "idle" | "negotiating" | "connected" | "fallback";

  private peerId: string | null = null;
  private peers: string[] = [];
  private hostConnected = false;

  private readonly wsReader = new PacketStreamReader();
  private readonly rtcReader = new PacketStreamReader();
  private pendingOutbound: Array<{ kind: "binary"; data: Uint8Array } | { kind: "text"; data: string }> = [];
  private incomingChain: Promise<void> = Promise.resolve();

  private pc: RTCPeerConnectionLike | null = null;
  private dc: RTCDataChannelLike | null = null;
  private rtcTargetPeerId: string | null = null;
  private rtcTimeoutHandle: ReturnType<typeof setTimeout> | null = null;
  private pendingRemoteCandidates: RTCIceCandidateInit[] = [];
  private hasRemoteDescription = false;

  private readonly packetListeners = new Set<(pkt: RawPacket, meta: { transport: ActiveTransportKind }) => void>();
  private readonly binaryListeners = new Set<(bytes: Uint8Array, meta: { transport: ActiveTransportKind }) => void>();
  private readonly controlListeners = new Set<(msg: RoomControlMessage) => void>();
  private readonly stateListeners = new Set<(state: RoomTransportState) => void>();
  private readonly transportListeners = new Set<(transport: ActiveTransportKind) => void>();
  private readonly errorListeners = new Set<(err: Error) => void>();
  private readonly closeListeners = new Set<(info: { code?: number; reason?: string }) => void>();
  private welcomeWaiters: Array<(msg: RoomControlMessage) => void> = [];

  constructor(options: CrossPlayRoomClientOptions) {
    this.role = options.role;
    this.relayUrl = options.relayUrl ? normalizeRelayBaseUrl(options.relayUrl) : null;
    this.roomId = options.roomId ?? null;

    if (options.webSocketUrl) {
      this.webSocketUrl = options.webSocketUrl;
    } else if (this.relayUrl && this.roomId) {
      this.webSocketUrl = buildRoomWsUrl(this.relayUrl, this.roomId, this.role);
    } else {
      throw new Error("CrossPlayRoomClient requires webSocketUrl or both relayUrl and roomId");
    }

    this.webSocketFactory =
      options.webSocketFactory ??
      ((url: string) => {
        if (typeof globalThis.WebSocket !== "function") {
          throw new Error("Global WebSocket is unavailable; pass webSocketFactory");
        }
        return new globalThis.WebSocket(url) as unknown as WebSocketLike;
      });

    this.enableWebRtcUpgrade = Boolean(options.enableWebRtcUpgrade);
    this.rtcPeerConnectionFactory =
      options.rtcPeerConnectionFactory ??
      (typeof globalThis.RTCPeerConnection === "function"
        ? (cfg: RTCConfiguration) =>
            new globalThis.RTCPeerConnection(cfg) as unknown as RTCPeerConnectionLike
        : null);
    this.iceServers = options.iceServers
      ? options.iceServers.map((s) => ({ ...s }))
      : DEFAULT_ICE_SERVERS.map((s) => ({ ...s }));
    this.rtcUpgradeTimeoutMs = options.rtcUpgradeTimeoutMs ?? 5000;
    this.rtcState = this.enableWebRtcUpgrade ? "idle" : "disabled";

    if (options.onPacket) this.packetListeners.add(options.onPacket);
    if (options.onBinaryFrame) this.binaryListeners.add(options.onBinaryFrame);
    if (options.onControlMessage) this.controlListeners.add(options.onControlMessage);
    if (options.onStateChange) this.stateListeners.add(options.onStateChange);
    if (options.onTransportChange) this.transportListeners.add(options.onTransportChange);
    if (options.onError) this.errorListeners.add(options.onError);
    if (options.onClose) this.closeListeners.add(options.onClose);
  }

  getState(): RoomTransportState {
    return this.state;
  }

  getActiveTransport(): ActiveTransportKind {
    return this.activeTransport;
  }

  getStats(): RoomTransportStats {
    return {
      role: this.role,
      roomId: this.roomId,
      peerId: this.peerId,
      peers: this.peers.slice(),
      hostConnected: this.hostConnected,
      state: this.state,
      activeTransport: this.activeTransport,
      rtcState: this.rtcState,
    };
  }

  onPacket(listener: (pkt: RawPacket, meta: { transport: ActiveTransportKind }) => void): () => void {
    this.packetListeners.add(listener);
    return () => this.packetListeners.delete(listener);
  }

  onBinaryFrame(listener: (bytes: Uint8Array, meta: { transport: ActiveTransportKind }) => void): () => void {
    this.binaryListeners.add(listener);
    return () => this.binaryListeners.delete(listener);
  }

  onControlMessage(listener: (msg: RoomControlMessage) => void): () => void {
    this.controlListeners.add(listener);
    return () => this.controlListeners.delete(listener);
  }

  onStateChange(listener: (state: RoomTransportState) => void): () => void {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  }

  onTransportChange(listener: (transport: ActiveTransportKind) => void): () => void {
    this.transportListeners.add(listener);
    return () => this.transportListeners.delete(listener);
  }

  onError(listener: (err: Error) => void): () => void {
    this.errorListeners.add(listener);
    return () => this.errorListeners.delete(listener);
  }

  onClose(listener: (info: { code?: number; reason?: string }) => void): () => void {
    this.closeListeners.add(listener);
    return () => this.closeListeners.delete(listener);
  }

  private setState(next: RoomTransportState): void {
    if (this.state === next) return;
    this.state = next;
    for (const cb of this.stateListeners) {
      cb(next);
    }
  }

  private setActiveTransport(next: ActiveTransportKind): void {
    if (this.activeTransport === next) return;
    this.activeTransport = next;
    for (const cb of this.transportListeners) {
      cb(next);
    }
  }

  private emitError(err: Error): void {
    for (const cb of this.errorListeners) {
      cb(err);
    }
  }

  async connect(): Promise<void> {
    if (this.state === "connected" && this.ws && this.ws.readyState === WS_READY_OPEN) {
      return;
    }
    this.setState("connecting");
    const ws = this.webSocketFactory(this.webSocketUrl);
    try {
      ws.binaryType = "arraybuffer";
    } catch {
      // Ignore read-only binaryType on custom mocks.
    }
    this.ws = ws;

    return new Promise<void>((resolve, reject) => {
      let settled = false;

      this.detachWsListeners = attachSocketHandlers(ws, {
        onOpen: () => {
          this.setState("connected");
          this.flushPendingOutbound();
          if (this.enableWebRtcUpgrade && this.rtcPeerConnectionFactory) {
            this.sendControl({ type: "rtc_hello", webrtc: true, platform: "browser" });
          }
          if (!settled) {
            settled = true;
            resolve();
          }
        },
        onMessage: (data: unknown) => {
          this.incomingChain = this.incomingChain
            .then(() => this.handleTransportMessage(data, "ws"))
            .catch((err) => {
              this.emitError(err instanceof Error ? err : new Error(String(err)));
            });
        },
        onError: (ev: unknown) => {
          const err =
            ev instanceof Error
              ? ev
              : new Error(
                  ev && typeof ev === "object" && "message" in ev
                    ? String((ev as { message: unknown }).message)
                    : "WebSocket transport error"
                );
          if (!settled) {
            settled = true;
            this.setState("error");
            reject(err);
          }
          this.emitError(err);
        },
        onClose: (ev: unknown) => {
          this.teardownWebRtc("fallback");
          this.setState("closed");
          const info: { code?: number; reason?: string } = {};
          if (ev && typeof ev === "object") {
            const rec = ev as Record<string, unknown>;
            if (typeof rec.code === "number") info.code = rec.code;
            if (typeof rec.reason === "string") info.reason = rec.reason;
          }
          if (!settled) {
            settled = true;
            reject(new Error(`WebSocket closed before open (${info.code ?? 1006})`));
          }
          for (const cb of this.closeListeners) {
            cb(info);
          }
        },
      });

      if (ws.readyState === WS_READY_OPEN && !settled) {
        settled = true;
        this.setState("connected");
        this.flushPendingOutbound();
        resolve();
      }
    });
  }

  waitForWelcome(timeoutMs = 5000): Promise<RoomControlMessage> {
    if (this.peerId) {
      return Promise.resolve({
        type: "room_welcome",
        role: this.role,
        peerId: this.peerId,
        roomId: this.roomId ?? undefined,
        hostConnected: this.hostConnected,
        peers: this.peers.slice(),
      });
    }
    return new Promise<RoomControlMessage>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.welcomeWaiters = this.welcomeWaiters.filter((w) => w !== waiter);
        reject(new Error("Timed out waiting for room_welcome"));
      }, timeoutMs);
      const waiter = (msg: RoomControlMessage) => {
        clearTimeout(timer);
        resolve(msg);
      };
      this.welcomeWaiters.push(waiter);
    });
  }

  /**
   * Frame and send a single native EDOPro CTOS_* or STOC_* packet.
   */
  sendPacket(proto: number, payload: Uint8Array = new Uint8Array(0)): void {
    this.sendBinary(framePacket(proto, payload));
  }

  /**
   * Send raw framed binary bytes (prefers open WebRTC DataChannel, falls back seamlessly to WSS).
   */
  sendBinary(bytes: Uint8Array): void {
    const copy = bytes.slice();
    if (
      this.activeTransport === "webrtc" &&
      this.dc &&
      this.dc.readyState === "open"
    ) {
      try {
        this.dc.send(copy);
        return;
      } catch {
        // Fallback to WSS without dropping this packet.
        this.fallbackToWs("webrtc_send_failed");
      }
    }

    const ws = this.ws;
    if (!ws || this.state === "closed" || this.state === "closing") {
      throw new Error("Room client is not connected");
    }
    if (ws.readyState === WS_READY_CONNECTING) {
      this.pendingOutbound.push({ kind: "binary", data: copy });
      return;
    }
    if (ws.readyState !== WS_READY_OPEN) {
      throw new Error("Room WebSocket is not open");
    }
    ws.send(copy);
  }

  /**
   * Send a JSON control message (pack_manifest, pack_trust_ack, rtc_offer, rtc_answer, rtc_ice, etc.).
   */
  sendControl(payload: RoomControlMessage): void {
    const encoded = JSON.stringify(payload);
    const ws = this.ws;
    if (!ws || this.state === "closed" || this.state === "closing") {
      throw new Error("Room client is not connected");
    }
    if (ws.readyState === WS_READY_CONNECTING) {
      this.pendingOutbound.push({ kind: "text", data: encoded });
      return;
    }
    if (ws.readyState !== WS_READY_OPEN) {
      throw new Error("Room WebSocket is not open");
    }
    ws.send(encoded);
  }

  close(code = 1000, reason = ""): void {
    if (this.state === "closed" || this.state === "closing") return;
    this.setState("closing");
    this.pendingOutbound = [];
    this.teardownWebRtc("fallback");
    const ws = this.ws;
    this.ws = null;
    if (this.detachWsListeners) {
      this.detachWsListeners();
      this.detachWsListeners = null;
    }
    if (ws) {
      try {
        ws.close(code, reason);
      } catch {
        // Ignore close errors.
      }
    }
    this.setState("closed");
  }

  private flushPendingOutbound(): void {
    const ws = this.ws;
    if (!ws || ws.readyState !== WS_READY_OPEN) return;
    const queued = this.pendingOutbound;
    this.pendingOutbound = [];
    for (const item of queued) {
      ws.send(item.data);
    }
  }

  private async handleTransportMessage(
    data: unknown,
    transport: ActiveTransportKind
  ): Promise<void> {
    if (typeof data === "string") {
      let msg: RoomControlMessage;
      try {
        const parsed = JSON.parse(data) as unknown;
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          return;
        }
        msg = parsed as RoomControlMessage;
      } catch {
        return;
      }
      await this.handleControlMessage(msg);
      return;
    }

    const bytes = await coerceBinaryBytes(data);
    if (!bytes || bytes.byteLength === 0) return;

    for (const cb of this.binaryListeners) {
      cb(bytes, { transport });
    }

    const reader = transport === "webrtc" ? this.rtcReader : this.wsReader;
    const packets = reader.push(bytes);
    for (const pkt of packets) {
      for (const cb of this.packetListeners) {
        cb(pkt, { transport });
      }
    }
  }

  private async handleControlMessage(msg: RoomControlMessage): Promise<void> {
    if (Array.isArray(msg.peers)) {
      this.peers = msg.peers.map((p) => String(p));
    }
    if (typeof msg.hostConnected === "boolean") {
      this.hostConnected = msg.hostConnected;
    }

    if (msg.type === "room_welcome") {
      if (typeof msg.peerId === "string") {
        this.peerId = msg.peerId;
      }
      const waiters = this.welcomeWaiters.splice(0, this.welcomeWaiters.length);
      for (const waiter of waiters) {
        waiter(msg);
      }
      if (this.role === "host" && this.enableWebRtcUpgrade) {
        const existingGuests = this.peers.filter((p) => p !== "host");
        if (existingGuests.length === 1) {
          void this.maybeInitiateWebRtcUpgrade(existingGuests[0]!);
        }
      }
    } else if (msg.type === "peer_joined") {
      if (
        this.role === "host" &&
        this.enableWebRtcUpgrade &&
        msg.role === "guest" &&
        typeof msg.peerId === "string"
      ) {
        void this.maybeInitiateWebRtcUpgrade(msg.peerId);
      }
    } else if (msg.type === "peer_left") {
      if (typeof msg.peerId === "string" && msg.peerId === this.rtcTargetPeerId) {
        this.fallbackToWs("peer_left");
      }
    } else if (msg.type === "rtc_hello") {
      if (
        this.role === "host" &&
        this.enableWebRtcUpgrade &&
        msg.webrtc === true &&
        typeof msg.peerId === "string" &&
        msg.peerId !== this.peerId
      ) {
        void this.maybeInitiateWebRtcUpgrade(msg.peerId);
      }
    } else if (msg.type === "rtc_offer") {
      if (this.enableWebRtcUpgrade && this.rtcPeerConnectionFactory) {
        await this.handleRtcOffer(msg);
      }
    } else if (msg.type === "rtc_answer") {
      if (this.enableWebRtcUpgrade && this.pc) {
        await this.handleRtcAnswer(msg);
      }
    } else if (msg.type === "rtc_ice") {
      if (this.enableWebRtcUpgrade && this.pc) {
        await this.handleRtcIce(msg);
      }
    }

    for (const cb of this.controlListeners) {
      cb(msg);
    }
  }

  async maybeInitiateWebRtcUpgrade(targetPeerId?: string): Promise<boolean> {
    if (!this.enableWebRtcUpgrade || !this.rtcPeerConnectionFactory) {
      return false;
    }
    if (this.pc) {
      return false;
    }
    const resolvedTarget =
      targetPeerId ?? this.peers.find((p) => p !== this.peerId) ?? null;
    if (!resolvedTarget) {
      return false;
    }

    try {
      this.rtcTargetPeerId = resolvedTarget;
      this.rtcState = "negotiating";
      this.hasRemoteDescription = false;
      this.pendingRemoteCandidates = [];

      const pc = this.rtcPeerConnectionFactory({
        iceServers: this.iceServers,
      });
      this.pc = pc;
      this.wirePeerConnectionEvents(pc, resolvedTarget);

      const dc = pc.createDataChannel("edopro-duel", { ordered: true });
      this.wireDataChannel(dc);
      this.startRtcUpgradeTimer();

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      this.sendControl({
        type: "rtc_offer",
        targetPeerId: resolvedTarget,
        sdp: offer,
      });
      return true;
    } catch {
      this.fallbackToWs("rtc_offer_failed");
      return false;
    }
  }

  private async handleRtcOffer(msg: RoomControlMessage): Promise<void> {
    const factory = this.rtcPeerConnectionFactory;
    if (!factory) return;
    const sdp = msg.sdp as RTCSessionDescriptionInit | undefined;
    if (!sdp || typeof sdp !== "object") return;

    const fromPeer = typeof msg.peerId === "string" ? msg.peerId : "host";
    if (this.pc) {
      this.teardownWebRtc("fallback");
    }

    try {
      this.rtcTargetPeerId = fromPeer;
      this.rtcState = "negotiating";
      this.hasRemoteDescription = false;
      this.pendingRemoteCandidates = [];

      const pc = factory({ iceServers: this.iceServers });
      this.pc = pc;
      this.wirePeerConnectionEvents(pc, fromPeer);
      this.startRtcUpgradeTimer();

      await pc.setRemoteDescription(sdp);
      this.hasRemoteDescription = true;
      await this.flushRemoteCandidates();

      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      this.sendControl({
        type: "rtc_answer",
        targetPeerId: fromPeer,
        sdp: answer,
      });
    } catch {
      this.fallbackToWs("rtc_answer_failed");
    }
  }

  private async handleRtcAnswer(msg: RoomControlMessage): Promise<void> {
    if (!this.pc) return;
    const sdp = msg.sdp as RTCSessionDescriptionInit | undefined;
    if (!sdp || typeof sdp !== "object") return;
    try {
      await this.pc.setRemoteDescription(sdp);
      this.hasRemoteDescription = true;
      await this.flushRemoteCandidates();
    } catch {
      this.fallbackToWs("rtc_set_answer_failed");
    }
  }

  private async handleRtcIce(msg: RoomControlMessage): Promise<void> {
    if (!this.pc) return;
    const candidate = (msg.candidate ?? null) as RTCIceCandidateInit | null;
    if (!candidate) return;
    if (!this.hasRemoteDescription) {
      this.pendingRemoteCandidates.push(candidate);
      return;
    }
    try {
      await this.pc.addIceCandidate(candidate);
    } catch {
      // Ignore individual ICE candidate failures; timeout handles full failure.
    }
  }

  private async flushRemoteCandidates(): Promise<void> {
    if (!this.pc || !this.hasRemoteDescription) return;
    const queued = this.pendingRemoteCandidates.splice(0, this.pendingRemoteCandidates.length);
    for (const c of queued) {
      try {
        await this.pc.addIceCandidate(c);
      } catch {
        // Ignore candidate errors.
      }
    }
  }

  private wirePeerConnectionEvents(pc: RTCPeerConnectionLike, targetPeerId: string): void {
    const onIceCandidate = (ev: unknown) => {
      const rec = ev as { candidate?: RTCIceCandidateInit | null } | null;
      if (rec?.candidate && this.state === "connected") {
        try {
          this.sendControl({
            type: "rtc_ice",
            targetPeerId,
            candidate: rec.candidate,
          });
        } catch {
          // Ignore if WS already closed.
        }
      }
    };
    const onDataChannel = (ev: unknown) => {
      const rec = ev as { channel?: RTCDataChannelLike } | null;
      if (rec?.channel) {
        this.wireDataChannel(rec.channel);
      }
    };
    const onState = () => {
      const state = pc.iceConnectionState ?? pc.connectionState ?? "";
      if (state === "failed" || state === "closed") {
        this.fallbackToWs(`ice_${state}`);
      }
    };

    if (typeof pc.addEventListener === "function") {
      pc.addEventListener("icecandidate", onIceCandidate);
      pc.addEventListener("datachannel", onDataChannel);
      pc.addEventListener("iceconnectionstatechange", onState);
      pc.addEventListener("connectionstatechange", onState);
    } else {
      pc.onicecandidate = onIceCandidate;
      pc.ondatachannel = onDataChannel;
      pc.oniceconnectionstatechange = onState;
      pc.onconnectionstatechange = onState;
    }
  }

  private wireDataChannel(dc: RTCDataChannelLike): void {
    this.dc = dc;
    try {
      dc.binaryType = "arraybuffer";
    } catch {
      // Ignore read-only binaryType.
    }
    attachDataChannelHandlers(dc, {
      onOpen: () => {
        this.clearRtcUpgradeTimer();
        this.rtcState = "connected";
        this.setActiveTransport("webrtc");
      },
      onMessage: (data: unknown) => {
        this.incomingChain = this.incomingChain
          .then(() => this.handleTransportMessage(data, "webrtc"))
          .catch((err) => {
            this.emitError(err instanceof Error ? err : new Error(String(err)));
          });
      },
      onError: () => {
        this.fallbackToWs("datachannel_error");
      },
      onClose: () => {
        this.fallbackToWs("datachannel_closed");
      },
    });
    if (dc.readyState === "open") {
      this.clearRtcUpgradeTimer();
      this.rtcState = "connected";
      this.setActiveTransport("webrtc");
    }
  }

  private startRtcUpgradeTimer(): void {
    this.clearRtcUpgradeTimer();
    if (this.rtcUpgradeTimeoutMs <= 0) return;
    this.rtcTimeoutHandle = setTimeout(() => {
      if (this.activeTransport !== "webrtc") {
        this.fallbackToWs("rtc_upgrade_timeout");
      }
    }, this.rtcUpgradeTimeoutMs);
  }

  private clearRtcUpgradeTimer(): void {
    if (this.rtcTimeoutHandle !== null) {
      clearTimeout(this.rtcTimeoutHandle);
      this.rtcTimeoutHandle = null;
    }
  }

  private fallbackToWs(_reason: string): void {
    this.teardownWebRtc(this.enableWebRtcUpgrade ? "fallback" : "disabled");
  }

  private teardownWebRtc(
    nextRtcState: "disabled" | "idle" | "negotiating" | "connected" | "fallback"
  ): void {
    this.clearRtcUpgradeTimer();
    this.rtcState = nextRtcState;
    this.rtcTargetPeerId = null;
    this.hasRemoteDescription = false;
    this.pendingRemoteCandidates = [];
    this.setActiveTransport("ws");
    const dc = this.dc;
    this.dc = null;
    if (dc) {
      try {
        dc.close();
      } catch {
        // Ignore.
      }
    }
    const pc = this.pc;
    this.pc = null;
    if (pc) {
      try {
        pc.close();
      } catch {
        // Ignore.
      }
    }
  }
}

// ============================================================================
// BridgeWasmRoomHost: Connects WasmDuelHost (role="host") to CrossPlayRoomClient
// ============================================================================

export interface BridgeWasmRoomHostOptions {
  duelHost: WasmDuelHost;
  roomClient: CrossPlayRoomClient;
  localPeerId?: string;
  remotePeerId?: string;
  disconnectOnPeerLeft?: boolean;
  onLocalPacket?: (packet: EmittedStocPacket) => void;
  onControlMessage?: (message: RoomControlMessage) => void;
}

export class BridgeWasmRoomHost {
  readonly duelHost: WasmDuelHost;
  readonly roomClient: CrossPlayRoomClient;
  readonly localPeerId: string;
  readonly remotePeerId: string;
  private readonly disconnectOnPeerLeft: boolean;
  private readonly localPacketListeners = new Set<(pkt: EmittedStocPacket) => void>();
  private readonly controlListeners = new Set<(msg: RoomControlMessage) => void>();
  private readonly unsubscribers: Array<() => void> = [];
  private active = true;

  constructor(options: BridgeWasmRoomHostOptions) {
    if (options.roomClient.role !== "host") {
      throw new Error("BridgeWasmRoomHost requires a CrossPlayRoomClient with role='host'");
    }
    this.duelHost = options.duelHost;
    this.roomClient = options.roomClient;
    this.localPeerId = options.localPeerId ?? "local-host";
    this.remotePeerId = options.remotePeerId ?? "remote-guest";
    this.disconnectOnPeerLeft = options.disconnectOnPeerLeft ?? true;

    if (options.onLocalPacket) {
      this.localPacketListeners.add(options.onLocalPacket);
    }
    if (options.onControlMessage) {
      this.controlListeners.add(options.onControlMessage);
    }

    this.unsubscribers.push(
      this.roomClient.onPacket((pkt) => {
        if (!this.active) return;
        this.duelHost.handleCtosPacket(this.remotePeerId, pkt);
        this.flush();
      })
    );

    this.unsubscribers.push(
      this.roomClient.onControlMessage((msg) => {
        if (!this.active) return;
        if (msg.type === "peer_joined" && msg.role === "guest") {
          this.duelHost.connectPeer(this.remotePeerId);
        } else if (
          msg.type === "peer_left" &&
          msg.role === "guest" &&
          this.disconnectOnPeerLeft
        ) {
          this.duelHost.disconnectPeer(this.remotePeerId);
          this.flush();
        }
        for (const cb of this.controlListeners) {
          cb(msg);
        }
      })
    );
  }

  onLocalPacket(listener: (packet: EmittedStocPacket) => void): () => void {
    this.localPacketListeners.add(listener);
    return () => this.localPacketListeners.delete(listener);
  }

  onControlMessage(listener: (msg: RoomControlMessage) => void): () => void {
    this.controlListeners.add(listener);
    return () => this.controlListeners.delete(listener);
  }

  /**
   * Feed a local CTOS_* framed packet (or { proto, payload }) from the browser host player
   * into WasmDuelHost and route all resulting STOC_* packets locally or over the relay.
   */
  sendLocalPacket(packet: Uint8Array | RawPacket): void {
    if (!this.active) {
      throw new Error("BridgeWasmRoomHost has been stopped");
    }
    if (packet instanceof Uint8Array) {
      this.duelHost.receiveBytes(this.localPeerId, packet);
    } else {
      this.duelHost.handleCtosPacket(this.localPeerId, packet);
    }
    this.flush();
  }

  /**
   * Send a JSON control message (e.g. pack_manifest, pack_trust_ack) through the room client.
   */
  sendControl(message: RoomControlMessage): void {
    this.roomClient.sendControl(message);
  }

  /**
   * Drain queued STOC_* packets from WasmDuelHost, delivering local-host packets
   * to local listeners and forwarding guest packets across CrossPlayRoomClient.
   */
  flush(): EmittedStocPacket[] {
    const drained = this.duelHost.drainEmittedPackets();
    for (const pkt of drained) {
      if (pkt.target === this.localPeerId) {
        for (const cb of this.localPacketListeners) {
          cb(pkt);
        }
      } else {
        try {
          this.roomClient.sendBinary(pkt.framed);
        } catch {
          // Relay may be disconnected while local cleanup emits final packets.
        }
      }
    }
    return drained;
  }

  stop(closeClient = false): void {
    if (!this.active) return;
    this.active = false;
    for (const unsub of this.unsubscribers.splice(0, this.unsubscribers.length)) {
      unsub();
    }
    if (closeClient) {
      this.roomClient.close();
    }
  }
}
