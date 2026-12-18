import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  CheckCircle2,
  Cloud,
  Copy,
  Globe,
  Laptop,
  Link2,
  Lock,
  Network,
  Play,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Square,
  Swords,
  UserCheck,
  Users,
  Wifi,
  X,
} from "lucide-react";
import {
  DEFAULT_WEB_STUDIO_URL,
} from "../api/transport";
import {
  getStudioCapabilities,
  getStudioTransport,
  isWebMode,
  studioApi,
  type DeckDetail,
  type DeckSummary,
  type DecodedRoomPayload,
  type EndpointsDiscovery,
  type JoinCrossplayRoomResponse,
  type P2PJoinTunnelStatus,
  type RoomRequiredPack,
  type RoomStatusResponse,
  type StudioStatus,
} from "../api/client";
import type { ToastKind } from "../components/ToastBanner";
import { FieldLabel } from "../components/FieldLabel";
import { useDebugMode } from "../context/DebugModeContext";
import {
  ERRMSG_DECKERROR,
  ERRMSG_JOINERROR,
  JERR_PASSWORD,
  PLAYERCHANGE_LEAVE,
  PLAYERCHANGE_NOTREADY,
  PLAYERCHANGE_OBSERVE,
  PLAYERCHANGE_READY,
  STOC_DUEL_END,
  STOC_DUEL_START,
  STOC_ERROR_MSG,
  STOC_GAME_MSG,
  STOC_HAND_RESULT,
  STOC_HS_PLAYER_CHANGE,
  STOC_HS_PLAYER_ENTER,
  STOC_JOIN_GAME,
  STOC_SELECT_HAND,
  STOC_SELECT_TP,
  STOC_TYPE_CHANGE,
  createDefaultHostInfo,
  decodeStocPacket,
  encodeCtosCreateGame,
  encodeCtosHandResult,
  encodeCtosHsNotReady,
  encodeCtosHsReady,
  encodeCtosHsStart,
  encodeCtosJoinGame,
  encodeCtosLeaveGame,
  encodeCtosPlayerInfo,
  encodeCtosTpResult,
  encodeCtosUpdateDeck,
  type DecodedStocPacket,
} from "../duel/edoproProtocol";
import {
  DUEL_MODE_MR5,
  createInitialDuelBoardState,
  parseOcgMessage,
  reduceDuelBoardState,
  type DuelBoardState,
} from "../duel/ocgMessages";
import {
  ROOM_CODE_PREFIX,
  BridgeWasmRoomHost,
  CrossPlayRoomClient,
  normalizeRelayBaseUrl,
  parseRoomInviteInput,
  type ActiveTransportKind,
  type ParsedRoomInvite,
  type RoomControlMessage,
  type RoomTransportState,
} from "../duel/roomTransport";
import { WasmDuelHost, type CardRegistrationInput } from "../duel/wasmDuelHost";
import {
  approveOpponentTrustAndStage,
  buildLocalDeckManifests,
  createPackManifestMessage,
  createPackTrustAckMessage,
  isCustomPasscode,
  purgeTemporaryOpponentCards,
  stageManifestsIntoWasmDuelHost,
  verifyAndStageOpponentManifests,
  type CustomPackHandshakeCard,
  type CustomPackHandshakeManifest,
  type OpponentTrustPromptDescriptor,
  type WorkspaceOrPackDataEntry,
} from "../duel/matchPackHandshake";

export interface CrossPlayDuelSession {
  mode: "host" | "guest";
  matchId: string;
  roomId: string | null;
  relayUrl: string | null;
  roomCode: string | null;
  roomName: string;
  playerName: string;
  opponentName: string;
  selfSeat: 0 | 1;
  deck: DeckDetail;
  roomClient: CrossPlayRoomClient;
  duelHost?: WasmDuelHost | null;
  bridge?: BridgeWasmRoomHost | null;
  stagedOpponentCards: CustomPackHandshakeCard[];
  stagedManifests: CustomPackHandshakeManifest[];
  initialPackets: DecodedStocPacket[];
  initialBoardState: DuelBoardState;
  onCleanup?: () => Promise<void>;
}

export interface PlayRoomPageProps {
  status: StudioStatus | null;
  onRefreshStatus: () => Promise<void>;
  onRoomActiveChange: (active: boolean) => void;
  notify: (kind: ToastKind, title: string, message?: string) => void;
  initialRoomInput?: string;
  initialDeckId?: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onEnterDuel?: (session: any) => void;
}

interface JoinTransportGuidance {
  tone: "emerald" | "cyan" | "amber";
  title: string;
  detail: string;
  hostSideSummary: string;
}

interface LobbySeatInfo {
  pos: number;
  name: string;
  ready: boolean;
}

interface TrustPromptState {
  matchId: string;
  manifests: CustomPackHandshakeManifest[];
  prompts: OpponentTrustPromptDescriptor[];
}

const WEB_SETTINGS_STORAGE_KEY = "edopro_studio_web_settings_v1";
const OFFICIAL_SCRIPT_RAW_BASE =
  "https://raw.githubusercontent.com/ProjectIgnis/CardScripts/master/official/";

function readStoredWebSettings(): {
  edgeProxyUrl?: string;
  webRelayUrl?: string;
} {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return {};
    }
    const raw = window.localStorage.getItem(WEB_SETTINGS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return {};
    }
    const rec = parsed as Record<string, unknown>;
    return {
      edgeProxyUrl:
        typeof rec.edgeProxyUrl === "string" ? rec.edgeProxyUrl : undefined,
      webRelayUrl:
        typeof rec.webRelayUrl === "string" ? rec.webRelayUrl : undefined,
    };
  } catch {
    return {};
  }
}

function resolveDefaultWebRelayUrl(status: StudioStatus | null): string {
  const settingsRec = status?.settings as Record<string, unknown> | undefined;
  const stored = readStoredWebSettings();
  const caps = getStudioCapabilities();
  const candidates = [
    settingsRec?.webRelayUrl,
    settingsRec?.web_relay_url,
    stored.webRelayUrl,
    settingsRec?.edgeProxyUrl,
    settingsRec?.edge_proxy_url,
    caps.defaultEdgeProxyUrl,
    stored.edgeProxyUrl,
  ];
  for (const val of candidates) {
    if (typeof val === "string" && val.trim()) {
      return val.trim().replace(/\/+$/, "");
    }
  }
  return "";
}

function resolveAppBaseUrl(): string {
  if (typeof window === "undefined") {
    return "http://127.0.0.1/";
  }
  const baseHref =
    typeof document !== "undefined" && document.baseURI
      ? document.baseURI
      : window.location.href;
  const envBase = import.meta.env.BASE_URL || "./";
  const relBase = envBase === "/" ? "/" : "./";
  return new URL(relBase, baseHref).href;
}

function isLoopbackHostname(hostname: string): boolean {
  const clean = hostname.trim().toLowerCase();
  return clean === "127.0.0.1" || clean === "localhost" || clean === "::1";
}

function buildBrowserInviteLink(roomCode: string): string {
  const configuredWebUrl = (
    import.meta.env.VITE_WEB_STUDIO_URL as string | undefined
  )?.trim();
  let baseStr = configuredWebUrl || "";
  if (!baseStr && typeof window !== "undefined" && window.location?.origin) {
    baseStr = isLoopbackHostname(window.location.hostname)
      ? DEFAULT_WEB_STUDIO_URL
      : `${window.location.origin}${window.location.pathname || "/"}`;
  }
  if (!baseStr) {
    baseStr = DEFAULT_WEB_STUDIO_URL;
  }
  try {
    const url = new URL(baseStr);
    url.searchParams.set("room", roomCode);
    return url.toString();
  } catch {
    return `?room=${encodeURIComponent(roomCode)}`;
  }
}

function extractRoomCodeForDesktop(rawInput: string): string {
  const trimmed = rawInput.trim();
  if (!trimmed) return "";
  if (trimmed.startsWith(ROOM_CODE_PREFIX)) {
    return trimmed;
  }
  try {
    const parsed = parseRoomInviteInput(trimmed);
    if (parsed.payload && typeof parsed.raw === "string") {
      const url = new URL(trimmed, "https://placeholder.local");
      const roomParam = url.searchParams.get("room")?.trim();
      if (roomParam && roomParam.startsWith(ROOM_CODE_PREFIX)) {
        return roomParam;
      }
    }
  } catch {
    // Let backend decodeRoomCode report invalid room code.
  }
  return trimmed;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    bin += String.fromCharCode(bytes[i]!);
  }
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function generateBrowserRoomId(): string {
  const buf = new Uint8Array(12);
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(buf);
  } else {
    for (let i = 0; i < buf.length; i++) {
      buf[i] = Math.floor(Math.random() * 256);
    }
  }
  return bytesToBase64Url(buf);
}

function adler32(bytes: Uint8Array): number {
  let a = 1;
  let b = 0;
  for (let i = 0; i < bytes.byteLength; i++) {
    a = (a + bytes[i]!) % 65521;
    b = (b + a) % 65521;
  }
  return ((b << 16) | a) >>> 0;
}

function deflateStoredZlibSync(input: Uint8Array): Uint8Array {
  const maxChunk = 65535;
  const chunks: Uint8Array[] = [];
  let offset = 0;
  do {
    const end = Math.min(input.byteLength, offset + maxChunk);
    const len = end - offset;
    const isFinal = end >= input.byteLength ? 1 : 0;
    const block = new Uint8Array(5 + len);
    block[0] = isFinal;
    block[1] = len & 0xff;
    block[2] = (len >>> 8) & 0xff;
    const nlen = (~len) & 0xffff;
    block[3] = nlen & 0xff;
    block[4] = (nlen >>> 8) & 0xff;
    if (len > 0) {
      block.set(input.subarray(offset, end), 5);
    }
    chunks.push(block);
    offset = end;
  } while (offset < input.byteLength);

  const bodyLen = chunks.reduce((sum, c) => sum + c.byteLength, 0);
  const out = new Uint8Array(2 + bodyLen + 4);
  out[0] = 0x78;
  out[1] = 0x01;
  let pos = 2;
  for (const c of chunks) {
    out.set(c, pos);
    pos += c.byteLength;
  }
  const sum = adler32(input);
  out[pos] = (sum >>> 24) & 0xff;
  out[pos + 1] = (sum >>> 16) & 0xff;
  out[pos + 2] = (sum >>> 8) & 0xff;
  out[pos + 3] = sum & 0xff;
  return out;
}

async function compressZlib(input: Uint8Array): Promise<Uint8Array> {
  if (typeof CompressionStream !== "undefined") {
    try {
      const cs = new CompressionStream("deflate");
      const copy = new Uint8Array(input.byteLength);
      copy.set(input);
      const stream = new Blob([copy.buffer]).stream().pipeThrough(cs);
      const buf = await new Response(stream).arrayBuffer();
      const out = new Uint8Array(buf);
      if (out.byteLength >= 6 && (out[0]! & 0x0f) === 8) {
        return out;
      }
    } catch {
      // Fallback to synchronous stored zlib framing.
    }
  }
  return deflateStoredZlibSync(input);
}

async function encodeCompactWebRoomCode(opts: {
  relayUrl: string;
  roomId: string;
  roomName: string;
  roomPassword: string;
  hostCreatorId: string;
  hostDisplayName: string;
  requiredPacks: RoomRequiredPack[];
}): Promise<string> {
  const wire = {
    v: 1,
    h: "web-relay",
    p: 7911,
    n: opts.roomName,
    pw: opts.roomPassword,
    cid: opts.hostCreatorId,
    dn: opts.hostDisplayName,
    th: "web_relay",
    rp: opts.requiredPacks.map((pack) => [
      pack.pack_key,
      pack.source_url,
      pack.compat_sha256,
      pack.public_key,
    ]),
    wr: [opts.relayUrl, opts.roomId],
  };
  const jsonBytes = new TextEncoder().encode(JSON.stringify(wire));
  const compressed = await compressZlib(jsonBytes);
  return `${ROOM_CODE_PREFIX}${bytesToBase64Url(compressed)}`;
}

function getJoinTransportGuidance(
  transportHint: string | undefined,
  host: string,
  port: number,
  env: { tailscaleAvailable: boolean; cloudflaredAvailable: boolean }
): JoinTransportGuidance {
  const hint = (transportHint || "direct").toLowerCase();
  if (hint === "web_relay") {
    return {
      tone: "emerald",
      title: "Cross-Play Web Relay — Desktop & Browser compatible",
      detail:
        "Bridges traffic over encrypted WSS relay (with optional WebRTC upgrade). Works between Desktop EDOPro and Website players without port forwarding.",
      hostSideSummary: "Website browser or Desktop Studio Cross-Play bridge",
    };
  }
  if (hint === "p2p_iroh") {
    return {
      tone: "emerald",
      title: "Built-in Encrypted P2P — zero extra setup required",
      detail:
        "Automatic hole punching + encrypted relay fallback. Studio opens a local 127.0.0.1 proxy automatically when you click Sync & Prepare to Join.",
      hostSideSummary: "Zero setup (built-in encrypted P2P + automatic relay fallback)",
    };
  }
  if (hint === "upnp" || hint === "nat-pmp") {
    return {
      tone: "emerald",
      title: "No extra network setup required to join",
      detail:
        "Standard outbound internet works — you do not need UPnP, port forwarding, or Tailscale.",
      hostSideSummary: "No extra network setup (normal internet works)",
    };
  }
  if (hint === "tailscale") {
    return {
      tone: env.tailscaleAvailable ? "cyan" : "amber",
      title: env.tailscaleAvailable
        ? "Tailscale required (detected on your device)"
        : "Tailscale required to join this room",
      detail: env.tailscaleAvailable
        ? "Ensure your Tailscale client is signed into the host's Tailnet (or shared node) before joining."
        : "Both players must be on the same Tailscale Tailnet. Tailscale was not detected locally on this device.",
      hostSideSummary: "Must be connected to your Tailscale Tailnet",
    };
  }
  if (hint === "cloudflared") {
    return {
      tone: env.cloudflaredAvailable ? "cyan" : "amber",
      title: env.cloudflaredAvailable
        ? "Cloudflare TCP client required (cloudflared detected)"
        : "Cloudflare TCP client (cloudflared) required",
      detail: `EDOPro uses raw TCP: run \`cloudflared access tcp --hostname ${host} --url 127.0.0.1:${port}\`, then connect EDOPro to 127.0.0.1:${port}.`,
      hostSideSummary: `Need \`cloudflared access tcp\` for raw TCP (tunnel: ${host})`,
    };
  }
  if (hint === "lan") {
    return {
      tone: "amber",
      title: "Same local network (LAN) required",
      detail:
        "You must be on the same local Wi-Fi / router (or LAN VPN) as the host.",
      hostSideSummary: "Must be on the same local Wi-Fi / LAN",
    };
  }
  if (hint === "loopback") {
    return {
      tone: "amber",
      title: "Same machine only (localhost)",
      detail: "127.0.0.1 is only reachable from the host's own computer.",
      hostSideSummary: "This machine only (127.0.0.1)",
    };
  }
  return {
    tone: "cyan",
    title: "Direct host connection",
    detail:
      "Requires standard outbound internet access (no UPnP or port forwarding on your side) if the host is public, or shared LAN/VPN if private.",
    hostSideSummary: "Direct access to the listed host & port",
  };
}

async function buildDeckManifestsForSelectedDeck(
  deck: DeckDetail
): Promise<{
  manifests: CustomPackHandshakeManifest[];
  requiredPacks: RoomRequiredPack[];
  creatorId: string;
  creatorDisplayName: string;
}> {
  const identity = await studioApi.getCreatorIdentity().catch(() => null);
  const packKeys = new Set<string>();
  for (const cp of deck.custom_packs ?? []) {
    if (cp.pack_key) packKeys.add(cp.pack_key);
  }
  for (const meta of Object.values(deck.cards ?? {})) {
    if (meta.is_custom && meta.pack_key) {
      packKeys.add(meta.pack_key);
    }
  }

  const usedPasscodes = new Set<number>([
    ...deck.main,
    ...deck.extra,
    ...deck.side,
  ]);

  const packEntries: WorkspaceOrPackDataEntry[] = [];
  const requiredPacks: RoomRequiredPack[] = [];

  for (const key of packKeys) {
    const cpMeta = deck.custom_packs?.find((c) => c.pack_key === key);
    const info = await studioApi.getPackInfo(key).catch(() => null);
    if (info) {
      const enrichedCards = await Promise.all(
        (info.cards ?? []).map(async (card) => {
          if (
            info.origin === "workspace" &&
            usedPasscodes.has(card.passcode) &&
            !card.lua_source
          ) {
            const detail = await studioApi
              .getCard(key, card.passcode)
              .catch(() => null);
            if (detail?.card?.lua_source) {
              return { ...card, lua_source: detail.card.lua_source };
            }
          }
          return card;
        })
      );

      const sub = info.subscription;
      const meta = info.metadata ?? {};
      const sourceUrl = String(
        sub?.source_url || sub?.source || cpMeta?.source_url || meta.source_url || ""
      );
      const publicKey = String(
        sub?.public_key || cpMeta?.public_key || meta.public_key || ""
      );
      const compatSha = String(
        sub?.compat_sha256 || cpMeta?.compat_sha256 || ""
      );

      requiredPacks.push({
        pack_key: key,
        source_url: sourceUrl,
        compat_sha256: compatSha,
        public_key: publicKey,
      });

      packEntries.push({
        pack_key: key,
        creator_id: String(
          sub?.creator_id || cpMeta?.creator_id || meta.creator_id || ""
        ),
        pack_id: String(sub?.pack_id || cpMeta?.pack_id || meta.pack_id || ""),
        display_name: String(
          sub?.display_name || meta.display_name || meta.pack_name || key
        ),
        pack_version: String(sub?.pack_version || meta.pack_version || "1.0.0"),
        creator_anchor: String(
          sub?.creator_anchor ||
            meta.creator_anchor ||
            identity?.creator_anchor ||
            ""
        ),
        creator_handle: String(
          sub?.creator_handle ||
            meta.creator_handle ||
            identity?.creator_handle ||
            ""
        ),
        source_url: sourceUrl,
        public_key: publicKey,
        compat_sha256: compatSha,
        cards: enrichedCards.map((c) => ({
          passcode: c.passcode,
          name: c.name,
          effect_text: c.effect_text,
          alias: c.alias,
          setcode: c.setcode,
          type: c.type,
          atk: c.atk,
          def: c.def,
          level: c.level,
          lscale: c.lscale,
          rscale: c.rscale,
          race: c.race,
          attribute: c.attribute,
          strings: c.strings,
          lua_source: c.lua_source,
        })),
      });
    } else {
      // Fallback from deck.cards metadata
      const fallbackCards = Object.values(deck.cards ?? {}).filter(
        (c) => c.is_custom && c.pack_key === key
      );
      if (fallbackCards.length > 0) {
        packEntries.push({
          pack_key: key,
          creator_id: cpMeta?.creator_id || identity?.creator_id || "local-draft",
          pack_id: cpMeta?.pack_id || key.split("/")[1] || key,
          source_url: cpMeta?.source_url || "",
          public_key: cpMeta?.public_key || "",
          compat_sha256: cpMeta?.compat_sha256 || "",
          cards: fallbackCards.map((c) => ({
            passcode: c.passcode,
            name: c.name,
            effect_text: c.effect_text,
            alias: c.alias,
            setcode: c.setcode,
            type: c.type,
            atk: c.atk,
            def: c.def,
            level: c.level,
            lscale: c.lscale,
            rscale: c.rscale,
            race: c.race,
            attribute: c.attribute,
            art_url: c.art_url,
          })),
        });
      }
    }
  }

  // Handle custom cards without pack_key if any
  const ungroupedCustom = Object.values(deck.cards ?? {}).filter(
    (c) => (c.is_custom || isCustomPasscode(c.passcode)) && !c.pack_key
  );
  if (ungroupedCustom.length > 0) {
    packEntries.push({
      pack_key: `${identity?.creator_id || "local-draft"}/deck-custom`,
      creator_id: identity?.creator_id || "local-draft",
      pack_id: "deck-custom",
      display_name: `${deck.name} Custom Cards`,
      creator_anchor: identity?.creator_anchor || "",
      creator_handle: identity?.creator_handle || "",
      cards: ungroupedCustom,
    });
  }

  const manifests = await buildLocalDeckManifests(deck, packEntries, {
    creatorId: identity?.creator_id || "local-draft",
    creatorAnchor: identity?.creator_anchor || "",
    creatorHandle: identity?.creator_handle || "",
  });

  return {
    manifests,
    requiredPacks,
    creatorId: identity?.creator_id || "",
    creatorDisplayName: identity?.display_name || identity?.creator_handle || "",
  };
}

const officialScriptCache = new Map<number, string>();

async function fetchOfficialCardScriptFallback(
  passcode: number
): Promise<string | null> {
  if (officialScriptCache.has(passcode)) {
    return officialScriptCache.get(passcode) || null;
  }
  try {
    const resp = await fetch(`${OFFICIAL_SCRIPT_RAW_BASE}c${passcode}.lua`);
    if (resp.ok) {
      const text = await resp.text();
      if (text.trim()) {
        officialScriptCache.set(passcode, text);
        return text;
      }
    }
  } catch {
    // Offline or non-scripted normal monster.
  }
  return null;
}

async function registerCardsInWasmHost(
  duelHost: WasmDuelHost,
  passcodes: Iterable<number>,
  deckCards: DeckDetail["cards"] | undefined,
  registeredCodes: Set<number>
): Promise<void> {
  const unique = Array.from(new Set(passcodes)).filter(
    (code) => Number.isInteger(code) && code > 0 && !registeredCodes.has(code)
  );
  for (const code of unique) {
    const fromDeck = deckCards?.[String(code)];
    if (fromDeck && !fromDeck.is_custom && !isCustomPasscode(code)) {
      const reg: CardRegistrationInput = {
        code,
        alias: fromDeck.alias,
        setcode: fromDeck.setcode,
        type: fromDeck.type,
        atk: fromDeck.atk,
        def: fromDeck.def,
        level: fromDeck.level,
        lscale: fromDeck.lscale,
        rscale: fromDeck.rscale,
        race: fromDeck.race,
        attribute: fromDeck.attribute,
      };
      duelHost.registerCard(reg);
      registeredCodes.add(code);
      const inspected = await studioApi.inspectOfficialCard(code).catch(() => null);
      const luaSrc =
        inspected?.has_script && inspected.lua_source
          ? inspected.lua_source
          : await fetchOfficialCardScriptFallback(code);
      if (luaSrc) {
        duelHost.registerScript(`c${code}.lua`, luaSrc);
      }
      continue;
    }

    if (!isCustomPasscode(code)) {
      const inspected = await studioApi.inspectOfficialCard(code).catch(() => null);
      if (inspected?.ok && inspected.card) {
        const c = inspected.card;
        duelHost.registerCard({
          code: c.passcode,
          alias: c.alias,
          setcode: c.setcode,
          type: c.type,
          atk: c.atk,
          def: c.def,
          level: c.level,
          lscale: c.lscale,
          rscale: c.rscale,
          race: c.race,
          attribute: c.attribute,
        });
        registeredCodes.add(code);
        const luaSrc =
          inspected.has_script && inspected.lua_source
            ? inspected.lua_source
            : await fetchOfficialCardScriptFallback(code);
        if (luaSrc) {
          duelHost.registerScript(`c${code}.lua`, luaSrc);
        }
      }
    }
  }
}

function summarizeStocError(err: Extract<DecodedStocPacket, { proto: typeof STOC_ERROR_MSG }>["error"]): string {
  if (err.type === ERRMSG_JOINERROR) {
    if (err.error === JERR_PASSWORD) return "Incorrect room password.";
    return "Unable to join room (room may be full or already dueling).";
  }
  if (err.type === ERRMSG_DECKERROR) {
    return `Deck error (type ${err.errorType}, card ${err.code}): count ${err.current} (allowed ${err.minimum}-${err.maximum}).`;
  }
  return `Server error (code ${err.type}).`;
}

export function PlayRoomPage({
  status,
  onRefreshStatus,
  onRoomActiveChange,
  notify,
  initialRoomInput,
  initialDeckId,
  onEnterDuel,
}: PlayRoomPageProps) {
  const webMode = isWebMode();
  const { debugMode } = useDebugMode();

  // ============================================================================
  // Desktop Mode State
  // ============================================================================
  const [roomStatus, setRoomStatus] = useState<RoomStatusResponse | null>(null);
  const [discovery, setDiscovery] = useState<EndpointsDiscovery | null>(null);
  const [probingNetwork, setProbingNetwork] = useState(false);

  const [roomName, setRoomName] = useState("EDOPro Custom Room");
  const [roomPassword, setRoomPassword] = useState("");
  const [portInput, setPortInput] = useState("7911");
  const [hostCreatorId, setHostCreatorId] = useState("");
  const [hostDisplayName, setHostDisplayName] = useState("");
  const [tryUpnp, setTryUpnp] = useState(true);
  const [useQuickTunnel, setUseQuickTunnel] = useState(false);
  const [useP2PTunnel, setUseP2PTunnel] = useState<boolean>(true);
  const [p2pPrefTouched, setP2pPrefTouched] = useState(false);

  // Desktop Cross-Play Relay toggle & override
  const [useWebRelay, setUseWebRelay] = useState<boolean>(() =>
    Boolean(resolveDefaultWebRelayUrl(status))
  );
  const [webRelayUrl, setWebRelayUrl] = useState<string>(() =>
    resolveDefaultWebRelayUrl(status)
  );
  const [webRelayTouched, setWebRelayTouched] = useState(false);

  const [selectedPackKeys, setSelectedPackKeys] = useState<string[] | null>(
    null
  );
  const [startingRoom, setStartingRoom] = useState(false);
  const [stoppingRoom, setStoppingRoom] = useState(false);
  const [copiedRoomCode, setCopiedRoomCode] = useState(false);
  const [copiedInviteLink, setCopiedInviteLink] = useState(false);

  // Desktop Join state
  const [joinCodeInput, setJoinCodeInput] = useState("");
  const [decoding, setDecoding] = useState(false);
  const [decodedRoom, setDecodedRoom] = useState<DecodedRoomPayload | null>(
    null
  );
  const [syncingJoinPacks, setSyncingJoinPacks] = useState(false);
  const [joinReady, setJoinReady] = useState(false);
  const [joinTunnel, setJoinTunnel] = useState<P2PJoinTunnelStatus | null>(null);
  const [stoppingJoinTunnel, setStoppingJoinTunnel] = useState(false);
  const [trustingHost, setTrustingHost] = useState(false);
  const [copiedHostAddr, setCopiedHostAddr] = useState(false);
  const [joiningCrossplay, setJoiningCrossplay] = useState(false);
  const [crossplayBridge, setCrossplayBridge] =
    useState<JoinCrossplayRoomResponse | null>(null);
  const [stoppingCrossplay, setStoppingCrossplay] = useState(false);

  // ============================================================================
  // Web Mode Cross-Play Lobby State
  // ============================================================================
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [loadingDecks, setLoadingDecks] = useState(false);

  // Web Host Form State
  const [webHostPlayerName, setWebHostPlayerName] = useState("Browser Duelist");
  const [webHostRoomName, setWebHostRoomName] = useState(
    "EDOPro Web Cross-Play Room"
  );
  const [webHostPassword, setWebHostPassword] = useState("");
  const [webHostDeckId, setWebHostDeckId] = useState("");
  const [webHostRelayUrl, setWebHostRelayUrl] = useState(() =>
    resolveDefaultWebRelayUrl(status)
  );
  const [webHostRelayTouched, setWebHostRelayTouched] = useState(false);

  // Web Join Form State
  const [webJoinPlayerName, setWebJoinPlayerName] =
    useState("Browser Challenger");
  const [webJoinInput, setWebJoinInput] = useState("");
  const [webJoinDeckId, setWebJoinDeckId] = useState("");
  const [webJoinPassword, setWebJoinPassword] = useState("");
  const [webParsedInvite, setWebParsedInvite] =
    useState<ParsedRoomInvite | null>(null);
  const [webParseError, setWebParseError] = useState<string | null>(null);

  // Active Web Session State (shared for active Host or Guest session)
  const [webSessionMode, setWebSessionMode] = useState<"host" | "guest" | null>(
    null
  );
  const [webConnecting, setWebConnecting] = useState(false);
  const [webTransportState, setWebTransportState] =
    useState<RoomTransportState>("idle");
  const [webActiveTransport, setWebActiveTransport] =
    useState<ActiveTransportKind>("ws");
  const [webRoomId, setWebRoomId] = useState<string | null>(null);
  const [webRoomCode, setWebRoomCode] = useState<string | null>(null);
  const [webInviteLink, setWebInviteLink] = useState<string | null>(null);
  const [webLobbySeats, setWebLobbySeats] = useState<
    Record<number, LobbySeatInfo>
  >({});
  const [webSelfSeat, setWebSelfSeat] = useState<0 | 1>(0);
  const [webSelfReady, setWebSelfReady] = useState(false);
  const [webJoinedLobby, setWebJoinedLobby] = useState(false);
  const [webDeckSubmitted, setWebDeckSubmitted] = useState(false);
  const [webDuelStarted, setWebDuelStarted] = useState(false);
  const [webSessionError, setWebSessionError] = useState<string | null>(null);
  const [copiedWebCode, setCopiedWebCode] = useState(false);
  const [copiedWebLink, setCopiedWebLink] = useState(false);

  // Modals: Trust Prompt, RPS, Turn Order
  const [trustPromptState, setTrustPromptState] =
    useState<TrustPromptState | null>(null);
  const [trustActionBusy, setTrustActionBusy] = useState(false);
  const [rpsPromptOpen, setRpsPromptOpen] = useState(false);
  const [rpsSubmitting, setRpsSubmitting] = useState(false);
  const [lastHandResult, setLastHandResult] = useState<{
    res1: number;
    res2: number;
  } | null>(null);
  const [tpPromptOpen, setTpPromptOpen] = useState(false);
  const [tpSubmitting, setTpSubmitting] = useState(false);

  // Mutable Refs for Live WebSocket/WASM Session & Handoff
  const roomClientRef = useRef<CrossPlayRoomClient | null>(null);
  const duelHostRef = useRef<WasmDuelHost | null>(null);
  const bridgeRef = useRef<BridgeWasmRoomHost | null>(null);
  const activeMatchIdRef = useRef<string>("");
  const activeDeckRef = useRef<DeckDetail | null>(null);
  const localManifestsRef = useRef<CustomPackHandshakeManifest[]>([]);
  const stagedOpponentCardsRef = useRef<CustomPackHandshakeCard[]>([]);
  const stagedManifestsRef = useRef<CustomPackHandshakeManifest[]>([]);
  const registeredCodesRef = useRef<Set<number>>(new Set());
  const packetsBufferRef = useRef<DecodedStocPacket[]>([]);
  const boardStateRef = useRef<DuelBoardState>(createInitialDuelBoardState(0));
  const selfSeatRef = useRef<0 | 1>(0);
  const duelStartSeenRef = useRef(false);
  const firstGameMsgSeenRef = useRef(false);
  const duelHandoffScheduledRef = useRef(false);
  const handedOffToDuelRef = useRef(false);
  const pendingAutoReadyRef = useRef(false);
  const trustPendingRef = useRef(false);
  const deckSubmittedRef = useRef(false);
  const sessionMetaRef = useRef<{
    mode: "host" | "guest";
    roomId: string | null;
    relayUrl: string | null;
    roomCode: string | null;
    roomName: string;
    playerName: string;
    opponentName: string;
  } | null>(null);
  const onEnterDuelRef = useRef(onEnterDuel);
  onEnterDuelRef.current = onEnterDuel;

  const subscribedPacks = useMemo(() => {
    const subs = status?.subscriptions || {};
    return Object.entries(subs)
      .map(([key, sub]) => ({ ...sub, pack_key: sub.pack_key || key }))
      .sort((a, b) => a.pack_key.localeCompare(b.pack_key));
  }, [status]);

  // Sync default relay URLs when status settings load
  useEffect(() => {
    const resolved = resolveDefaultWebRelayUrl(status);
    if (!webRelayTouched && resolved) {
      setWebRelayUrl(resolved);
      setUseWebRelay(true);
    }
    if (!webHostRelayTouched && resolved) {
      setWebHostRelayUrl(resolved);
    }
  }, [status, webRelayTouched, webHostRelayTouched]);

  // Initialize selected packs to all subscribed packs once loaded
  useEffect(() => {
    if (selectedPackKeys === null && subscribedPacks.length > 0) {
      setSelectedPackKeys(subscribedPacks.map((p) => p.pack_key));
    }
  }, [subscribedPacks, selectedPackKeys]);

  // Load decks (especially for Web Mode)
  const refreshDecks = useCallback(async () => {
    setLoadingDecks(true);
    try {
      const res = await studioApi.listDecks();
      setDecks(res.decks || []);
    } catch {
      // Non-fatal in desktop mode if decks endpoint fails transiently
    } finally {
      setLoadingDecks(false);
    }
  }, []);

  useEffect(() => {
    if (webMode) {
      void refreshDecks();
      void studioApi
        .getCreatorIdentity()
        .then((id) => {
          const bestName = (id.display_name || id.creator_handle || "").trim();
          if (bestName) {
            setWebHostPlayerName((prev) =>
              prev === "Browser Duelist" ? bestName : prev
            );
            setWebJoinPlayerName((prev) =>
              prev === "Browser Challenger" ? bestName : prev
            );
          }
        })
        .catch(() => null);
    }
  }, [webMode, refreshDecks]);

  // Preselect deck from initialDeckId or first available deck
  useEffect(() => {
    if (decks.length === 0) return;
    if (initialDeckId && decks.some((d) => d.id === initialDeckId)) {
      setWebHostDeckId(initialDeckId);
      setWebJoinDeckId(initialDeckId);
      return;
    }
    setWebHostDeckId((prev) => prev || decks[0]!.id);
    setWebJoinDeckId((prev) => prev || decks[0]!.id);
  }, [decks, initialDeckId]);

  // ============================================================================
  // Desktop Mode Network Probe & Room Actions
  // ============================================================================
  const loadRoomAndDiscovery = useCallback(
    async (probePort = 7911) => {
      if (webMode) return;
      setProbingNetwork(true);
      try {
        const [rStatus, endpoints] = await Promise.all([
          studioApi.getRoomStatus(),
          studioApi.getRoomEndpoints(probePort, tryUpnp),
        ]);
        setRoomStatus(rStatus);
        onRoomActiveChange(Boolean(rStatus.active));
        setDiscovery(endpoints);
        setJoinTunnel(rStatus.join_tunnel || null);
        const cpJoin = (
          rStatus as RoomStatusResponse & {
            crossplay_join?: JoinCrossplayRoomResponse & { active?: boolean };
          }
        ).crossplay_join;
        if (cpJoin && cpJoin.active) {
          setCrossplayBridge(cpJoin);
        } else {
          setCrossplayBridge(null);
        }
        if (!p2pPrefTouched && endpoints.p2p_tunnel) {
          setUseP2PTunnel(
            Boolean(
              endpoints.p2p_tunnel.available &&
                endpoints.p2p_tunnel.mode !== "off"
            )
          );
        }
      } catch (err) {
        notify(
          "warning",
          "Could not probe room endpoints",
          err instanceof Error ? err.message : "Network check failed"
        );
      } finally {
        setProbingNetwork(false);
      }
    },
    [onRoomActiveChange, notify, tryUpnp, webMode, p2pPrefTouched]
  );

  useEffect(() => {
    if (!webMode) {
      void loadRoomAndDiscovery(7911);
    }
    // Run initial probe once on mount in desktop mode.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webMode]);

  const togglePackSelection = (packKey: string) => {
    const current = selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);
    if (current.includes(packKey)) {
      setSelectedPackKeys(current.filter((k) => k !== packKey));
    } else {
      setSelectedPackKeys([...current, packKey]);
    }
  };

  const handleStartHosting = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedPort = Number.parseInt(portInput, 10);
    if (!Number.isFinite(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      notify("warning", "Invalid port", "Port must be between 1 and 65535.");
      return;
    }

    const activeKeys =
      selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);
    const requiredPacks: RoomRequiredPack[] = subscribedPacks
      .filter((p) => activeKeys.includes(p.pack_key))
      .map((p) => ({
        pack_key: p.pack_key,
        source_url: p.source_url || p.source || "",
        compat_sha256: p.compat_sha256 || "",
        public_key: p.public_key || "",
      }));

    const trimmedRelay = webRelayUrl.trim();
    if (useWebRelay && !trimmedRelay && !resolveDefaultWebRelayUrl(status)) {
      notify(
        "warning",
        "Web Relay URL required",
        "Enter your Edge Worker Relay URL to enable Website Cross-Play Relay."
      );
      return;
    }

    setStartingRoom(true);
    try {
      const res = await studioApi.hostRoom({
        port: parsedPort,
        room_name: roomName.trim() || "EDOPro Custom Room",
        room_password: roomPassword,
        host_creator_id: hostCreatorId.trim(),
        host_display_name: hostDisplayName.trim(),
        required_packs: requiredPacks,
        try_upnp: tryUpnp,
        use_quick_tunnel: useQuickTunnel,
        use_p2p_tunnel: p2pPrefTouched ? useP2PTunnel : null,
        use_web_relay: useWebRelay,
        web_relay_url: useWebRelay ? trimmedRelay || undefined : undefined,
      });
      setRoomStatus(res);
      onRoomActiveChange(Boolean(res.active));
      notify(
        "success",
        "Room is live!",
        res.web_crossplay?.enabled && res.web_crossplay.status === "connected"
          ? "Copy the EDOPRO-ROOM code or Browser Invite Link to invite Desktop and Website friends."
          : "Copy the EDOPRO-ROOM invite code and share it with your friends."
      );
    } catch (err) {
      notify(
        "error",
        "Could not start room",
        err instanceof Error ? err.message : "Failed to host room"
      );
    } finally {
      setStartingRoom(false);
    }
  };

  const handleStopHosting = async () => {
    setStoppingRoom(true);
    try {
      await studioApi.stopRoom();
      onRoomActiveChange(false);
      await loadRoomAndDiscovery(Number.parseInt(portInput, 10) || 7911);
      notify(
        "info",
        "Room stopped",
        debugMode
          ? "UPnP port mapping and tunnels closed."
          : "Your hosted room is now closed."
      );
    } catch (err) {
      notify(
        "error",
        "Stop failed",
        err instanceof Error ? err.message : "Unable to stop room"
      );
    } finally {
      setStoppingRoom(false);
    }
  };

  const handleCopyRoomCode = async () => {
    if (!roomStatus?.room_code) return;
    try {
      await navigator.clipboard.writeText(roomStatus.room_code);
      setCopiedRoomCode(true);
      setTimeout(() => setCopiedRoomCode(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  const handleCopyDesktopInviteLink = async () => {
    if (!roomStatus?.room_code) return;
    const link = buildBrowserInviteLink(roomStatus.room_code);
    try {
      await navigator.clipboard.writeText(link);
      setCopiedInviteLink(true);
      setTimeout(() => setCopiedInviteLink(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  const decodeCode = useCallback(
    async (raw: string) => {
      const code = extractRoomCodeForDesktop(raw);
      if (!code) {
        notify("warning", "Paste a room invite code first");
        return;
      }
      setDecoding(true);
      setJoinReady(false);
      try {
        const res = await studioApi.decodeRoomCode(code);
        setDecodedRoom(res.room);
      } catch (err) {
        setDecodedRoom(null);
        notify(
          "error",
          "Invalid room code",
          err instanceof Error
            ? err.message
            : "Could not decode EDOPRO-ROOM code"
        );
      } finally {
        setDecoding(false);
      }
    },
    [notify]
  );

  const handleJoinCodeChange = (val: string) => {
    setJoinCodeInput(val);
    if (!val.trim()) {
      setDecodedRoom(null);
      setJoinReady(false);
    }
  };

  const handleJoinCodePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const pasted = e.clipboardData.getData("text");
    const extracted = extractRoomCodeForDesktop(pasted);
    if (extracted.startsWith(ROOM_CODE_PREFIX) && extracted.length > 24) {
      void decodeCode(extracted);
    }
  };

  const handleTrustHost = async () => {
    if (!decodedRoom?.host_creator_id) return;
    setTrustingHost(true);
    try {
      await studioApi.addTrusted({
        creator_id: decodedRoom.host_creator_id,
        display_name:
          decodedRoom.host_display_name || decodedRoom.host_creator_id,
        note: `Trusted from room "${decodedRoom.room_name || "Custom Room"}"`,
      });
      await onRefreshStatus();
      notify(
        "success",
        `Trusted host ${decodedRoom.host_creator_id}`,
        "Match-temp cards from this creator will load cleanly."
      );
    } catch (err) {
      notify(
        "error",
        "Could not trust host",
        err instanceof Error ? err.message : "Failed to trust creator"
      );
    } finally {
      setTrustingHost(false);
    }
  };

  const evaluatedJoinPacks = useMemo(() => {
    if (!decodedRoom) return [];
    const subs = status?.subscriptions || {};
    const pins = status?.tofu_pins || {};

    return decodedRoom.required_packs.map((rp) => {
      const installed = subs[rp.pack_key];
      const pinnedKey = pins[rp.pack_key];
      let syncState: "ready" | "outdated" | "missing" = "missing";
      if (installed) {
        syncState =
          !rp.compat_sha256 || installed.compat_sha256 === rp.compat_sha256
            ? "ready"
            : "outdated";
      }

      let tofuBadge: "pinned" | "key_present" | "unsigned" | "key_mismatch" =
        "unsigned";
      if (rp.public_key) {
        if (pinnedKey && pinnedKey !== rp.public_key) {
          tofuBadge = "key_mismatch";
        } else if (pinnedKey && pinnedKey === rp.public_key) {
          tofuBadge = "pinned";
        } else {
          tofuBadge = "key_present";
        }
      }

      return {
        ...rp,
        syncState,
        tofuBadge,
      };
    });
  }, [decodedRoom, status]);

  const handleSyncAndPrepareJoin = async () => {
    if (!decodedRoom) return;
    const needed = evaluatedJoinPacks.filter((p) => p.syncState !== "ready");

    setSyncingJoinPacks(true);
    try {
      if (needed.length > 0) {
        for (const pack of needed) {
          const src = pack.source_url || pack.pack_key;
          const [cid, pid] = pack.pack_key.includes("/")
            ? pack.pack_key.split("/", 2)
            : [undefined, undefined];
          await studioApi.subscribePack({
            source: src,
            creator_id: cid,
            pack_id: pid,
          });
        }
        await onRefreshStatus();
      }

      let activeTunnel: P2PJoinTunnelStatus | null = null;
      if (decodedRoom.p2p_ticket) {
        activeTunnel = await studioApi.startRoomJoinTunnel({
          ticket: decodedRoom.p2p_ticket,
        });
        setJoinTunnel(activeTunnel);
      }

      setJoinReady(true);
      const targetAddr = activeTunnel?.listen
        ? activeTunnel.listen
        : crossplayBridge?.listen
          ? crossplayBridge.listen
          : `${decodedRoom.host}:${decodedRoom.port}`;
      notify(
        "success",
        needed.length === 0
          ? activeTunnel?.listen
            ? "Encrypted P2P tunnel connected!"
            : "All required packs are already synced!"
          : `Synced ${needed.length} required pack${needed.length === 1 ? "" : "s"}`,
        `Connect to ${targetAddr} in EDOPro.`
      );
    } catch (err) {
      notify(
        "error",
        "Prepare to join failed",
        err instanceof Error
          ? err.message
          : "Could not sync packs or start P2P tunnel"
      );
    } finally {
      setSyncingJoinPacks(false);
    }
  };

  const handleJoinCrossplayDesktop = async () => {
    const code = extractRoomCodeForDesktop(joinCodeInput);
    if (!code) {
      notify("warning", "Paste an EDOPRO-ROOM invite code first");
      return;
    }
    setJoiningCrossplay(true);
    try {
      const needed = evaluatedJoinPacks.filter((p) => p.syncState !== "ready");
      if (needed.length > 0) {
        for (const pack of needed) {
          const src = pack.source_url || pack.pack_key;
          const [cid, pid] = pack.pack_key.includes("/")
            ? pack.pack_key.split("/", 2)
            : [undefined, undefined];
          await studioApi.subscribePack({
            source: src,
            creator_id: cid,
            pack_id: pid,
          });
        }
        await onRefreshStatus();
      }

      const res = await studioApi.joinCrossplayRoom({ room_code: code });
      setCrossplayBridge(res);
      setJoinReady(true);
      notify(
        "success",
        "Cross-Play Bridge Connected!",
        debugMode
          ? `Launch EDOPro and connect to ${res.listen} (loopback TCP).`
          : `Launch EDOPro and connect to ${res.listen}.`
      );
    } catch (err) {
      notify(
        "error",
        "Cross-Play join failed",
        err instanceof Error ? err.message : "Could not connect cross-play bridge"
      );
    } finally {
      setJoiningCrossplay(false);
    }
  };

  const handleStopCrossplayDesktop = async () => {
    setStoppingCrossplay(true);
    try {
      await getStudioTransport().request(
        "POST",
        "/api/room/join-crossplay/stop",
        {}
      );
      setCrossplayBridge(null);
      setJoinReady(false);
      notify("info", "Cross-Play bridge disconnected");
    } catch (err) {
      notify(
        "error",
        "Could not stop cross-play bridge",
        err instanceof Error ? err.message : "Failed to disconnect bridge"
      );
    } finally {
      setStoppingCrossplay(false);
    }
  };

  const handleStopJoinTunnel = async () => {
    setStoppingJoinTunnel(true);
    try {
      await studioApi.stopRoomJoinTunnel();
      setJoinTunnel(null);
      setJoinReady(false);
      notify("info", "P2P join tunnel disconnected");
    } catch (err) {
      notify(
        "error",
        "Could not stop P2P tunnel",
        err instanceof Error ? err.message : "Failed to disconnect P2P tunnel"
      );
    } finally {
      setStoppingJoinTunnel(false);
    }
  };

  const handleCopyHostAddress = async () => {
    if (!decodedRoom) return;
    const addr =
      crossplayBridge?.listen
        ? crossplayBridge.listen
        : joinTunnel?.active && joinTunnel.listen
          ? joinTunnel.listen
          : `${decodedRoom.host}:${decodedRoom.port}`;
    try {
      await navigator.clipboard.writeText(addr);
      setCopiedHostAddr(true);
      setTimeout(() => setCopiedHostAddr(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  // ============================================================================
  // Web Mode Cross-Play Logic (Host + Guest + Handshake + RPS/TP + Duel Handoff)
  // ============================================================================

  const parseWebInvite = useCallback((raw: string) => {
    setWebJoinInput(raw);
    const trimmed = raw.trim();
    if (!trimmed) {
      setWebParsedInvite(null);
      setWebParseError(null);
      return;
    }
    try {
      const parsed = parseRoomInviteInput(trimmed);
      setWebParsedInvite(parsed);
      setWebParseError(null);
    } catch (err) {
      setWebParsedInvite(null);
      setWebParseError(
        err instanceof Error ? err.message : "Unrecognized room code or invite link"
      );
    }
  }, []);

  // Handle initialRoomInput deep link (?room=...)
  useEffect(() => {
    const raw = initialRoomInput?.trim();
    if (!raw) return;
    if (webMode) {
      parseWebInvite(raw);
    } else {
      setJoinCodeInput(raw);
      void decodeCode(raw);
    }
  }, [initialRoomInput, webMode, parseWebInvite, decodeCode]);

  const cleanupWebSession = useCallback(
    async (sendLeave = false) => {
      const matchId = activeMatchIdRef.current;
      const client = roomClientRef.current;
      const bridge = bridgeRef.current;
      const duelHost = duelHostRef.current;

      if (sendLeave && client && client.getState() === "connected") {
        try {
          if (bridge) {
            bridge.sendLocalPacket(encodeCtosLeaveGame());
          } else {
            client.sendBinary(encodeCtosLeaveGame());
          }
        } catch {
          // Ignore send errors on disconnect.
        }
      }

      bridgeRef.current = null;
      roomClientRef.current = null;
      duelHostRef.current = null;

      try {
        bridge?.stop(true);
      } catch {
        // Ignore.
      }
      try {
        client?.close();
      } catch {
        // Ignore.
      }
      try {
        duelHost?.dispose();
      } catch {
        // Ignore.
      }

      if (matchId) {
        await purgeTemporaryOpponentCards(studioApi, { matchId }).catch(
          () => null
        );
      }

      activeMatchIdRef.current = "";
      activeDeckRef.current = null;
      localManifestsRef.current = [];
      stagedOpponentCardsRef.current = [];
      stagedManifestsRef.current = [];
      registeredCodesRef.current = new Set();
      packetsBufferRef.current = [];
      boardStateRef.current = createInitialDuelBoardState(0);
      selfSeatRef.current = 0;
      duelStartSeenRef.current = false;
      firstGameMsgSeenRef.current = false;
      duelHandoffScheduledRef.current = false;
      pendingAutoReadyRef.current = false;
      trustPendingRef.current = false;
      deckSubmittedRef.current = false;
      sessionMetaRef.current = null;

      setWebSessionMode(null);
      setWebTransportState("idle");
      setWebActiveTransport("ws");
      setWebRoomId(null);
      setWebRoomCode(null);
      setWebInviteLink(null);
      setWebLobbySeats({});
      setWebSelfSeat(0);
      setWebSelfReady(false);
      setWebJoinedLobby(false);
      setWebDeckSubmitted(false);
      setWebDuelStarted(false);
      setTrustPromptState(null);
      setRpsPromptOpen(false);
      setLastHandResult(null);
      setTpPromptOpen(false);
      onRoomActiveChange(false);
    },
    [onRoomActiveChange]
  );

  // Clean up live web session ONLY if unmounting without handing off to DuelPage
  useEffect(() => {
    return () => {
      if (!handedOffToDuelRef.current) {
        void cleanupWebSession(true);
      }
    };
  }, [cleanupWebSession]);

  const triggerDuelHandoffIfReady = useCallback(() => {
    if (
      !duelStartSeenRef.current ||
      !firstGameMsgSeenRef.current ||
      duelHandoffScheduledRef.current
    ) {
      return;
    }
    const client = roomClientRef.current;
    const deck = activeDeckRef.current;
    const meta = sessionMetaRef.current;
    if (!client || !deck || !meta) return;

    duelHandoffScheduledRef.current = true;
    queueMicrotask(() => {
      if (!roomClientRef.current || handedOffToDuelRef.current) return;
      const session: CrossPlayDuelSession = {
        mode: meta.mode,
        matchId: activeMatchIdRef.current,
        roomId: meta.roomId,
        relayUrl: meta.relayUrl,
        roomCode: meta.roomCode,
        roomName: meta.roomName,
        playerName: meta.playerName,
        opponentName: meta.opponentName,
        selfSeat: selfSeatRef.current,
        deck,
        roomClient: client,
        duelHost: duelHostRef.current,
        bridge: bridgeRef.current,
        stagedOpponentCards: stagedOpponentCardsRef.current.slice(),
        stagedManifests: stagedManifestsRef.current.slice(),
        initialPackets: packetsBufferRef.current.slice(),
        initialBoardState: boardStateRef.current,
        onCleanup: async () => {
          await cleanupWebSession(true);
        },
      };
      if (onEnterDuelRef.current) {
        handedOffToDuelRef.current = true;
        onEnterDuelRef.current(session);
      }
    });
  }, [cleanupWebSession]);

  const sendLocalCtosPacket = useCallback((framed: Uint8Array) => {
    if (bridgeRef.current) {
      bridgeRef.current.sendLocalPacket(framed);
    } else if (roomClientRef.current) {
      roomClientRef.current.sendBinary(framed);
    }
  }, []);

  const handleIncomingStocPacket = useCallback(
    (proto: number, payload: Uint8Array) => {
      let decoded: DecodedStocPacket;
      try {
        decoded = decodeStocPacket(proto, payload);
      } catch {
        return;
      }
      if ("unknownPayload" in decoded) {
        return;
      }

      packetsBufferRef.current.push(decoded);

      switch (decoded.proto) {
        case STOC_JOIN_GAME: {
          setWebJoinedLobby(true);
          if (
            sessionMetaRef.current?.mode === "guest" &&
            activeDeckRef.current &&
            !deckSubmittedRef.current
          ) {
            const d = activeDeckRef.current;
            try {
              sendLocalCtosPacket(
                encodeCtosUpdateDeck({
                  main: d.main,
                  extra: d.extra,
                  side: d.side,
                })
              );
              deckSubmittedRef.current = true;
              setWebDeckSubmitted(true);
              if (!trustPendingRef.current) {
                sendLocalCtosPacket(encodeCtosHsReady());
                setWebSelfReady(true);
              } else {
                pendingAutoReadyRef.current = true;
              }
            } catch (err) {
              setWebSessionError(
                err instanceof Error ? err.message : "Failed to submit deck"
              );
            }
          }
          break;
        }
        case STOC_TYPE_CHANGE: {
          const seat = decoded.selfType === 1 ? 1 : 0;
          selfSeatRef.current = seat;
          setWebSelfSeat(seat);
          break;
        }
        case STOC_HS_PLAYER_ENTER: {
          setWebLobbySeats((prev) => ({
            ...prev,
            [decoded.pos]: {
              pos: decoded.pos,
              name: decoded.name || `Player ${decoded.pos + 1}`,
              ready: prev[decoded.pos]?.ready ?? false,
            },
          }));
          if (
            decoded.pos !== selfSeatRef.current &&
            sessionMetaRef.current &&
            decoded.name
          ) {
            sessionMetaRef.current.opponentName = decoded.name;
          }
          break;
        }
        case STOC_HS_PLAYER_CHANGE: {
          setWebLobbySeats((prev) => {
            const next = { ...prev };
            if (
              decoded.state === PLAYERCHANGE_LEAVE ||
              decoded.state === PLAYERCHANGE_OBSERVE
            ) {
              delete next[decoded.pos];
              return next;
            }
            if (
              decoded.state === PLAYERCHANGE_READY ||
              decoded.state === PLAYERCHANGE_NOTREADY
            ) {
              const existing = next[decoded.pos] ?? {
                pos: decoded.pos,
                name: `Player ${decoded.pos + 1}`,
                ready: false,
              };
              next[decoded.pos] = {
                ...existing,
                ready: decoded.state === PLAYERCHANGE_READY,
              };
              if (decoded.pos === selfSeatRef.current) {
                setWebSelfReady(decoded.state === PLAYERCHANGE_READY);
              }
              return next;
            }
            // Seat swap
            const targetSeat = decoded.state;
            if (targetSeat >= 0 && targetSeat <= 5 && next[decoded.pos]) {
              const moved = next[decoded.pos]!;
              delete next[decoded.pos];
              next[targetSeat] = { ...moved, pos: targetSeat };
            }
            return next;
          });
          break;
        }
        case STOC_DUEL_START: {
          duelStartSeenRef.current = true;
          setWebDuelStarted(true);
          break;
        }
        case STOC_SELECT_HAND: {
          setRpsSubmitting(false);
          setRpsPromptOpen(true);
          break;
        }
        case STOC_HAND_RESULT: {
          setLastHandResult({ res1: decoded.res1, res2: decoded.res2 });
          setRpsPromptOpen(false);
          break;
        }
        case STOC_SELECT_TP: {
          setRpsPromptOpen(false);
          setTpSubmitting(false);
          setTpPromptOpen(true);
          break;
        }
        case STOC_GAME_MSG: {
          setRpsPromptOpen(false);
          setTpPromptOpen(false);
          const parsedMsg = parseOcgMessage(decoded.data);
          boardStateRef.current = reduceDuelBoardState(
            boardStateRef.current,
            parsedMsg,
            selfSeatRef.current
          );
          if (!firstGameMsgSeenRef.current) {
            firstGameMsgSeenRef.current = true;
            triggerDuelHandoffIfReady();
          }
          break;
        }
        case STOC_ERROR_MSG: {
          const msg = summarizeStocError(decoded.error);
          setWebSessionError(msg);
          notify("error", "Room Error", msg);
          break;
        }
        case STOC_DUEL_END: {
          setWebDuelStarted(false);
          break;
        }
        default:
          break;
      }
    },
    [notify, sendLocalCtosPacket, triggerDuelHandoffIfReady]
  );

  const handleIncomingStocPacketRef = useRef(handleIncomingStocPacket);
  handleIncomingStocPacketRef.current = handleIncomingStocPacket;

  const handleIncomingPackManifests = useCallback(
    async (msg: RoomControlMessage) => {
      const manifests = Array.isArray(msg.manifests)
        ? (msg.manifests as CustomPackHandshakeManifest[])
        : [];
      if (manifests.length === 0) return;

      const matchId =
        typeof msg.matchId === "string" && msg.matchId.trim()
          ? msg.matchId.trim()
          : activeMatchIdRef.current || `match-${Date.now()}`;
      activeMatchIdRef.current = matchId;

      trustPendingRef.current = true;
      try {
        const res = await verifyAndStageOpponentManifests(manifests, studioApi, {
          matchId,
          duelHost: duelHostRef.current ?? undefined,
        });

        if (res.rejected) {
          trustPendingRef.current = false;
          const errText =
            res.errors.join(" ") ||
            "Opponent custom pack signature or TOFU verification failed.";
          setWebSessionError(errText);
          notify("error", "Custom Pack Rejected", errText);
          roomClientRef.current?.sendControl(
            createPackTrustAckMessage({
              matchId,
              accepted: false,
              reason: errText,
            })
          );
          return;
        }

        if (res.trustRequired) {
          setTrustPromptState({
            matchId,
            manifests,
            prompts: res.prompts,
          });
          return;
        }

        trustPendingRef.current = false;
        stagedOpponentCardsRef.current = [
          ...stagedOpponentCardsRef.current,
          ...res.stagedCards,
        ];
        stagedManifestsRef.current = [
          ...stagedManifestsRef.current,
          ...manifests,
        ];

        roomClientRef.current?.sendControl(
          createPackTrustAckMessage({
            matchId,
            accepted: true,
            stagedPackKeys: res.stagedPackKeys,
          })
        );

        if (pendingAutoReadyRef.current) {
          pendingAutoReadyRef.current = false;
          sendLocalCtosPacket(encodeCtosHsReady());
          setWebSelfReady(true);
        }
      } catch (err) {
        trustPendingRef.current = false;
        const message =
          err instanceof Error
            ? err.message
            : "Failed to verify opponent custom pack manifest";
        setWebSessionError(message);
        notify("error", "Pack Handshake Failed", message);
      }
    },
    [notify, sendLocalCtosPacket]
  );

  const handleIncomingPackManifestsRef = useRef(handleIncomingPackManifests);
  handleIncomingPackManifestsRef.current = handleIncomingPackManifests;

  const handleTrustPromptAction = async (
    action: "match_only" | "permanent_subscribe" | "decline"
  ) => {
    if (!trustPromptState) return;
    const { matchId, manifests, prompts } = trustPromptState;

    if (action === "decline") {
      try {
        roomClientRef.current?.sendControl(
          createPackTrustAckMessage({
            matchId,
            accepted: false,
            rejectedCreators: Array.from(
              new Set(prompts.map((p) => p.creatorId))
            ),
            reason: "Opponent declined untrusted custom cards",
          })
        );
      } catch {
        // Ignore if socket already closed.
      }
      setTrustPromptState(null);
      await cleanupWebSession(true);
      notify("info", "Declined & Left Room", "Temporary opponent cards cleared.");
      return;
    }

    setTrustActionBusy(true);
    try {
      const rememberCreators = action === "permanent_subscribe";
      const approved = await approveOpponentTrustAndStage(manifests, studioApi, {
        matchId,
        rememberCreators,
        prompts,
        duelHost: duelHostRef.current ?? undefined,
      });

      if (!approved.ok || approved.rejected) {
        throw new Error(
          approved.errors.join(" ") || "Failed to stage opponent custom cards"
        );
      }

      if (rememberCreators) {
        for (const p of prompts) {
          if (p.sourceUrl && !p.sourceUrl.startsWith("local-draft://")) {
            await studioApi
              .subscribePack({
                source: p.sourceUrl,
                creator_id: p.creatorId,
                pack_id: p.packId,
              })
              .catch(() => null);
          }
        }
        await onRefreshStatus();
      }

      stagedOpponentCardsRef.current = [
        ...stagedOpponentCardsRef.current,
        ...approved.stagedCards,
      ];
      stagedManifestsRef.current = [...stagedManifestsRef.current, ...manifests];
      trustPendingRef.current = false;
      setTrustPromptState(null);

      roomClientRef.current?.sendControl(
        createPackTrustAckMessage({
          matchId,
          accepted: true,
          trustedCreators: rememberCreators
            ? Array.from(new Set(prompts.map((p) => p.creatorId)))
            : [],
          stagedPackKeys: approved.stagedPackKeys,
        })
      );

      if (pendingAutoReadyRef.current) {
        pendingAutoReadyRef.current = false;
        sendLocalCtosPacket(encodeCtosHsReady());
        setWebSelfReady(true);
      }

      notify(
        "success",
        rememberCreators
          ? "Creator Trusted & Pack Subscribed"
          : "Trusted for This Match Only",
        `Staged ${approved.stagedCards.length} custom card(s) safely.`
      );
    } catch (err) {
      notify(
        "error",
        "Trust approval failed",
        err instanceof Error ? err.message : "Could not stage opponent cards"
      );
    } finally {
      setTrustActionBusy(false);
    }
  };

  const handleWebStartHosting = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!webHostDeckId) {
      notify("warning", "Select a deck first", "Create or import a deck before hosting.");
      return;
    }

    let normalizedRelay: string;
    try {
      normalizedRelay = normalizeRelayBaseUrl(webHostRelayUrl);
    } catch (err) {
      notify(
        "warning",
        "Valid Relay URL required",
        err instanceof Error
          ? err.message
          : "Configure your Edge Worker Relay URL in Custom Packs -> Studio Settings or here."
      );
      return;
    }

    setWebConnecting(true);
    setWebSessionError(null);
    await cleanupWebSession(false);

    try {
      const deckResp = await studioApi.getDeck(webHostDeckId);
      const deck = deckResp.deck;
      activeDeckRef.current = deck;

      const {
        manifests,
        requiredPacks,
        creatorId,
        creatorDisplayName,
      } = await buildDeckManifestsForSelectedDeck(deck);
      localManifestsRef.current = manifests;

      const appBase = resolveAppBaseUrl();
      const ocgcoreUrl = new URL("runtime/ocgcore.mjs", appBase).href;
      const luaCoreUrl = new URL("assets/official/lua-core.zip", appBase).href;

      const duelHost = await WasmDuelHost.create({
        wasmUrl: ocgcoreUrl,
        strictVersionCheck: false,
      });
      duelHostRef.current = duelHost;

      const luaResp = await fetch(luaCoreUrl, { credentials: "same-origin" });
      if (!luaResp.ok) {
        throw new Error(`Failed to fetch lua-core.zip (${luaResp.status})`);
      }
      await duelHost.registerLuaCoreZip(new Uint8Array(await luaResp.arrayBuffer()));

      if (manifests.length > 0) {
        stageManifestsIntoWasmDuelHost(duelHost, manifests);
        for (const m of manifests) {
          for (const c of m.cards) {
            registeredCodesRef.current.add(c.passcode);
          }
        }
      }

      const allLocalPasscodes = [...deck.main, ...deck.extra, ...deck.side];
      await registerCardsInWasmHost(
        duelHost,
        allLocalPasscodes,
        deck.cards,
        registeredCodesRef.current
      );

      // Best-effort preload official staples so incoming Desktop/Browser guests can use common staples seamlessly
      studioApi
        .searchOfficialCards({ staples_only: true, limit: 100 })
        .then((res) => {
          for (const item of res.items || []) {
            if (!registeredCodesRef.current.has(item.passcode)) {
              duelHost.registerCard({
                code: item.passcode,
                alias: item.alias,
                setcode: item.setcode,
                type: item.type,
                atk: item.atk,
                def: item.def,
                level: item.level,
                lscale: item.lscale,
                rscale: item.rscale,
                race: item.race,
                attribute: item.attribute,
              });
              registeredCodesRef.current.add(item.passcode);
            }
          }
        })
        .catch(() => null);

      const roomId = generateBrowserRoomId();
      const matchId = `match-${roomId}`;
      activeMatchIdRef.current = matchId;

      const playerName = webHostPlayerName.trim() || "Browser Duelist";
      const cleanedRoomName =
        webHostRoomName.trim() || "EDOPro Web Cross-Play Room";

      const roomCode = await encodeCompactWebRoomCode({
        relayUrl: normalizedRelay,
        roomId,
        roomName: cleanedRoomName,
        roomPassword: webHostPassword,
        hostCreatorId: creatorId,
        hostDisplayName: creatorDisplayName || playerName,
        requiredPacks,
      });
      const inviteLink = buildBrowserInviteLink(roomCode);

      sessionMetaRef.current = {
        mode: "host",
        roomId,
        relayUrl: normalizedRelay,
        roomCode,
        roomName: cleanedRoomName,
        playerName,
        opponentName: "Opponent",
      };

      const roomClient = new CrossPlayRoomClient({
        role: "host",
        relayUrl: normalizedRelay,
        roomId,
        enableWebRtcUpgrade: true,
        onStateChange: (st) => setWebTransportState(st),
        onTransportChange: (t) => setWebActiveTransport(t),
        onError: (err) => setWebSessionError(err.message),
      });
      roomClientRef.current = roomClient;

      // Register any official cards from incoming guest CTOS_UPDATE_DECK
      roomClient.onPacket((pkt) => {
        if (pkt.proto === 0x2 /* CTOS_UPDATE_DECK */ && pkt.payload.byteLength >= 8) {
          const view = new DataView(
            pkt.payload.buffer,
            pkt.payload.byteOffset,
            pkt.payload.byteLength
          );
          const mainc = view.getUint32(0, true);
          const sidec = view.getUint32(4, true);
          const total = Math.min(
            mainc + sidec,
            Math.floor((pkt.payload.byteLength - 8) / 4)
          );
          const codes: number[] = [];
          for (let i = 0; i < total; i++) {
            codes.push(view.getUint32(8 + i * 4, true));
          }
          void registerCardsInWasmHost(
            duelHost,
            codes,
            undefined,
            registeredCodesRef.current
          );
        }
      });

      const bridge = new BridgeWasmRoomHost({
        duelHost,
        roomClient,
        localPeerId: "local-host",
        remotePeerId: "remote-guest",
        onLocalPacket: (pkt) => {
          handleIncomingStocPacketRef.current(pkt.proto, pkt.payload);
        },
        onControlMessage: (ctrl) => {
          if (ctrl.type === "peer_joined" && ctrl.role === "guest") {
            if (localManifestsRef.current.length > 0) {
              bridge.sendControl(
                createPackManifestMessage(localManifestsRef.current, matchId)
              );
            }
          } else if (ctrl.type === "pack_manifest") {
            void handleIncomingPackManifestsRef.current(ctrl);
          } else if (ctrl.type === "pack_trust_ack" && ctrl.accepted === false) {
            const reason =
              typeof ctrl.reason === "string"
                ? ctrl.reason
                : "Guest declined custom cards.";
            notify("warning", "Guest Declined Custom Cards", reason);
          }
        },
      });
      bridgeRef.current = bridge;

      await roomClient.connect();
      await roomClient.waitForWelcome(8000);

      bridge.sendLocalPacket(encodeCtosPlayerInfo(playerName));
      bridge.sendLocalPacket(
        encodeCtosCreateGame({
          info: createDefaultHostInfo({
            noCheckDeckContent: true,
            duelFlagLow: DUEL_MODE_MR5,
          }),
          name: cleanedRoomName,
          pass: webHostPassword,
          notes: "Browser Cross-Play",
        })
      );
      bridge.sendLocalPacket(
        encodeCtosUpdateDeck({
          main: deck.main,
          extra: deck.extra,
          side: deck.side,
        })
      );

      setWebSessionMode("host");
      setWebRoomId(roomId);
      setWebRoomCode(roomCode);
      setWebInviteLink(inviteLink);
      deckSubmittedRef.current = true;
      setWebDeckSubmitted(true);
      onRoomActiveChange(true);

      notify(
        "success",
        "Browser Cross-Play Room Live!",
        "Share the Room Code or Invite Link with Desktop or Website friends."
      );
    } catch (err) {
      await cleanupWebSession(false);
      const msg =
        err instanceof Error ? err.message : "Failed to host cross-play room";
      setWebSessionError(msg);
      notify("error", "Could not start room", msg);
    } finally {
      setWebConnecting(false);
    }
  };

  const handleWebJoinRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!webJoinDeckId) {
      notify("warning", "Select a deck first", "Create or import a deck before joining.");
      return;
    }

    let parsed: ParsedRoomInvite;
    try {
      parsed = parseRoomInviteInput(webJoinInput);
    } catch (err) {
      notify(
        "error",
        "Invalid invite",
        err instanceof Error ? err.message : "Paste a valid EDOPRO-ROOM code or link"
      );
      return;
    }

    if (!parsed.webSocketUrl) {
      notify(
        "warning",
        debugMode ? "Room lacks Cross-Play Relay" : "Desktop App Required",
        debugMode
          ? "This room code only contains a Desktop LAN/P2P address. Ask the host to enable 'Website Cross-Play Relay' when hosting."
          : "This room only supports the Desktop app. Ask the host to enable browser cross-play when hosting."
      );
      return;
    }

    setWebConnecting(true);
    setWebSessionError(null);
    await cleanupWebSession(false);

    try {
      const deckResp = await studioApi.getDeck(webJoinDeckId);
      const deck = deckResp.deck;
      activeDeckRef.current = deck;

      const { manifests } = await buildDeckManifestsForSelectedDeck(deck);
      localManifestsRef.current = manifests;

      const matchId = `match-${parsed.roomId || Date.now()}`;
      activeMatchIdRef.current = matchId;
      const playerName = webJoinPlayerName.trim() || "Browser Challenger";

      sessionMetaRef.current = {
        mode: "guest",
        roomId: parsed.roomId,
        relayUrl: parsed.relayUrl,
        roomCode: parsed.raw.startsWith(ROOM_CODE_PREFIX) ? parsed.raw : null,
        roomName: parsed.roomName || "EDOPro Cross-Play Room",
        playerName,
        opponentName: parsed.hostDisplayName || parsed.hostCreatorId || "Host",
      };

      const roomClient = new CrossPlayRoomClient({
        role: "guest",
        webSocketUrl: parsed.webSocketUrl,
        relayUrl: parsed.relayUrl ?? undefined,
        roomId: parsed.roomId ?? undefined,
        enableWebRtcUpgrade: true,
        onStateChange: (st) => setWebTransportState(st),
        onTransportChange: (t) => setWebActiveTransport(t),
        onError: (err) => setWebSessionError(err.message),
        onPacket: (pkt) => {
          handleIncomingStocPacketRef.current(pkt.proto, pkt.payload);
        },
        onControlMessage: (ctrl) => {
          if (ctrl.type === "pack_manifest") {
            void handleIncomingPackManifestsRef.current(ctrl);
          } else if (ctrl.type === "pack_trust_ack" && ctrl.accepted === false) {
            const reason =
              typeof ctrl.reason === "string"
                ? ctrl.reason
                : "Host declined your custom pack.";
            setWebSessionError(reason);
            notify("error", "Host Declined Custom Cards", reason);
          }
        },
      });
      roomClientRef.current = roomClient;

      await roomClient.connect();
      await roomClient.waitForWelcome(8000);

      if (manifests.length > 0) {
        roomClient.sendControl(createPackManifestMessage(manifests, matchId));
      }

      roomClient.sendBinary(encodeCtosPlayerInfo(playerName));
      roomClient.sendBinary(
        encodeCtosJoinGame({
          gameId: 1,
          pass: parsed.roomPassword || webJoinPassword || "",
        })
      );

      setWebSessionMode("guest");
      setWebRoomId(parsed.roomId);
      setWebRoomCode(parsed.raw.startsWith(ROOM_CODE_PREFIX) ? parsed.raw : null);
      onRoomActiveChange(true);
      notify(
        "success",
        "Connected to Room Relay",
        "Exchanging deck & custom pack metadata..."
      );
    } catch (err) {
      await cleanupWebSession(false);
      const msg =
        err instanceof Error ? err.message : "Failed to join cross-play room";
      setWebSessionError(msg);
      notify("error", "Join failed", msg);
    } finally {
      setWebConnecting(false);
    }
  };

  const handleToggleReady = () => {
    try {
      if (webSelfReady) {
        sendLocalCtosPacket(encodeCtosHsNotReady());
        setWebSelfReady(false);
      } else {
        sendLocalCtosPacket(encodeCtosHsReady());
        setWebSelfReady(true);
      }
    } catch (err) {
      notify(
        "error",
        "Ready toggle failed",
        err instanceof Error ? err.message : "Unable to update ready status"
      );
    }
  };

  const handleStartDuelClick = () => {
    try {
      sendLocalCtosPacket(encodeCtosHsStart());
    } catch (err) {
      notify(
        "error",
        "Could not start duel",
        err instanceof Error ? err.message : "Unable to start duel"
      );
    }
  };

  const handleSubmitRps = (choice: 1 | 2 | 3) => {
    setRpsSubmitting(true);
    try {
      sendLocalCtosPacket(encodeCtosHandResult(choice));
      setRpsPromptOpen(false);
    } catch (err) {
      setRpsSubmitting(false);
      notify(
        "error",
        "Failed to send Rock-Paper-Scissors choice",
        err instanceof Error ? err.message : "Send failed"
      );
    }
  };

  const handleSubmitTurnOrder = (goFirst: boolean) => {
    setTpSubmitting(true);
    try {
      sendLocalCtosPacket(encodeCtosTpResult(goFirst ? 1 : 0));
      setTpPromptOpen(false);
    } catch (err) {
      setTpSubmitting(false);
      notify(
        "error",
        "Failed to send turn order choice",
        err instanceof Error ? err.message : "Send failed"
      );
    }
  };

  const handleCopyWebCode = async () => {
    if (!webRoomCode) return;
    try {
      await navigator.clipboard.writeText(webRoomCode);
      setCopiedWebCode(true);
      setTimeout(() => setCopiedWebCode(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  const handleCopyWebLink = async () => {
    if (!webInviteLink) return;
    try {
      await navigator.clipboard.writeText(webInviteLink);
      setCopiedWebLink(true);
      setTimeout(() => setCopiedWebLink(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  // ============================================================================
  // Computed Values
  // ============================================================================
  const hostIsTrusted = Boolean(
    decodedRoom?.host_creator_id &&
      status?.trusted_creators?.[decodedRoom.host_creator_id]
  );

  const p2pAvailable = Boolean(discovery?.p2p_tunnel?.available);
  const p2pEnabled = Boolean(
    p2pAvailable && discovery?.p2p_tunnel?.mode !== "off"
  );
  const cloudflaredAvailable = Boolean(discovery?.cloudflared?.available);
  const upnpMapped = Boolean(discovery?.upnp?.ok);
  const tailscaleAvailable = Boolean(discovery?.tailscale?.available);
  const activeKeys = selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);

  const liveHostJoinGuidance = roomStatus?.primary_endpoint
    ? getJoinTransportGuidance(
        roomStatus.primary_endpoint.transport_hint,
        roomStatus.primary_endpoint.host,
        roomStatus.primary_endpoint.port,
        { tailscaleAvailable, cloudflaredAvailable }
      )
    : null;
  const decodedJoinGuidance = decodedRoom
    ? getJoinTransportGuidance(
        decodedRoom.transport_hint,
        decodedRoom.host,
        decodedRoom.port,
        { tailscaleAvailable, cloudflaredAvailable }
      )
    : null;

  const sortedSeats = useMemo(
    () =>
      Object.values(webLobbySeats).sort((a, b) => a.pos - b.pos),
    [webLobbySeats]
  );
  const allLobbyPlayersReady =
    sortedSeats.length >= 2 && sortedSeats.every((s) => s.ready);

  const getPackDisplayName = useCallback(
    (packKey: string) =>
      status?.subscriptions?.[packKey]?.display_name ||
      packKey.split("/")[1] ||
      packKey,
    [status]
  );

  // ============================================================================
  // Render: Web Mode Cross-Play Lobby
  // ============================================================================
  if (webMode) {
    return (
      <div>
        <header className="page-header">
          <div>
            <h1 className="page-title">
              <Radio size={22} color="var(--accent-emerald)" />
              <span>Play &amp; Host Room</span>
            </h1>
            <p className="page-subtitle">
              {debugMode ? (
                <>
                  Host a live <span className="mono">ocgcore.wasm</span> room
                  directly in your browser or join a friend&apos;s Desktop
                  EDOPro or Website room over encrypted WebSocket / WebRTC
                  relay.
                </>
              ) : (
                "Host a duel room directly in your browser or join a friend's room with an invite code or link."
              )}
            </p>
          </div>
          <div className="header-actions">
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={loadingDecks}
              onClick={() => void refreshDecks()}
            >
              <RefreshCw size={13} className={loadingDecks ? "spin" : ""} />
              <span>Refresh Decks</span>
            </button>
          </div>
        </header>

        {/* Active Web Session Banner */}
        {webSessionMode ? (
          <section
            className="panel"
            style={{
              marginBottom: 16,
              borderColor: "var(--accent-emerald-border)",
              background:
                "linear-gradient(180deg, rgba(16, 185, 129, 0.08), var(--bg-panel))",
            }}
          >
            <div className="panel-header">
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <span className="badge badge-emerald">
                  {webSessionMode === "host" ? "HOSTING LIVE" : "CONNECTED"}
                </span>
                <strong style={{ fontSize: 15 }}>
                  {sessionMetaRef.current?.roomName || "Cross-Play Room"}
                </strong>
                {debugMode ? (
                  <>
                    <span className="badge badge-cyan mono">
                      {webActiveTransport === "webrtc" ? "WebRTC P2P" : "WSS Relay"}
                    </span>
                    <span className="badge mono">{webTransportState}</span>
                    {webRoomId ? (
                      <span className="badge mono">Room: {webRoomId}</span>
                    ) : null}
                  </>
                ) : null}
              </div>

              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={() => void cleanupWebSession(true)}
              >
                <Square size={12} />
                <span>
                  {webSessionMode === "host" ? "Stop Hosting" : "Leave Room"}
                </span>
              </button>
            </div>

            {webSessionError ? (
              <div className="callout callout-rose" style={{ marginBottom: 12 }}>
                <ShieldAlert size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                <span>{webSessionError}</span>
              </div>
            ) : null}

            {/* Room Code + Share Link when Hosting */}
            {webSessionMode === "host" && webRoomCode ? (
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
                  gap: 12,
                  marginBottom: 14,
                }}
              >
                <div className="field-group">
                  <span className="field-label">
                    EDOPRO-ROOM Invite Code (Desktop &amp; Web)
                  </span>
                  <div className="code-box">
                    <span style={{ fontSize: 11.5 }}>{webRoomCode}</span>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={handleCopyWebCode}
                    >
                      {copiedWebCode ? <Check size={13} /> : <Copy size={13} />}
                      <span>{copiedWebCode ? "Copied!" : "Copy Code"}</span>
                    </button>
                  </div>
                </div>

                {webInviteLink ? (
                  <div className="field-group">
                    <span className="field-label">
                      1-Click Browser Invite Link
                    </span>
                    <div className="code-box">
                      <span style={{ fontSize: 11.5 }}>{webInviteLink}</span>
                      <button
                        type="button"
                        className="btn btn-cyan btn-sm"
                        onClick={handleCopyWebLink}
                      >
                        {copiedWebLink ? <Check size={13} /> : <Link2 size={13} />}
                        <span>
                          {copiedWebLink
                            ? "Copied!"
                            : "Copy Browser Invite Link"}
                        </span>
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}

            {/* Connected Duelists & Ready/Start Controls */}
            <div
              style={{
                background: "var(--bg-input)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "var(--radius-md)",
                padding: 12,
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  flexWrap: "wrap",
                  gap: 10,
                  marginBottom: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <Users size={15} color="var(--accent-cyan)" />
                  <span style={{ fontWeight: 600, fontSize: 13 }}>
                    Connected Duelists ({sortedSeats.length}/2)
                  </span>
                  {webSessionMode === "guest" && (
                    <span className="badge">
                      {webJoinedLobby
                        ? webDeckSubmitted
                          ? "Deck Submitted"
                          : "In Lobby"
                        : "Joining Lobby..."}
                    </span>
                  )}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <button
                    type="button"
                    className={`btn btn-sm ${
                      webSelfReady ? "btn-ghost" : "btn-cyan"
                    }`}
                    disabled={webDuelStarted || !webJoinedLobby}
                    onClick={handleToggleReady}
                  >
                    <CheckCircle2 size={13} />
                    <span>{webSelfReady ? "Unready" : "Ready Up"}</span>
                  </button>

                  {webSessionMode === "host" ? (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={!allLobbyPlayersReady || webDuelStarted}
                      onClick={handleStartDuelClick}
                    >
                      <Swords size={13} />
                      <span>
                        {webDuelStarted ? "Duel Starting..." : "Start Duel"}
                      </span>
                    </button>
                  ) : null}
                </div>
              </div>

              {sortedSeats.length === 0 ? (
                <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                  Waiting for players to enter the duel lobby...
                </div>
              ) : (
                <div className="list-stack">
                  {sortedSeats.map((seat) => (
                    <div
                      key={seat.pos}
                      className="list-row"
                      style={{ padding: "8px 12px" }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="badge mono">Seat {seat.pos + 1}</span>
                        <strong>{seat.name}</strong>
                        {seat.pos === webSelfSeat ? (
                          <span className="badge badge-cyan">You</span>
                        ) : null}
                      </div>
                      <span
                        className={`badge ${
                          seat.ready ? "badge-emerald" : "badge-amber"
                        }`}
                      >
                        {seat.ready ? "Ready" : "Not Ready"}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {webDuelStarted && !onEnterDuel ? (
                <div className="callout callout-emerald" style={{ marginTop: 10 }}>
                  <Swords size={15} style={{ flexShrink: 0 }} />
                  <span>
                    Duel is active! Complete Rock-Paper-Scissors and Turn Order
                    prompts when shown.
                  </span>
                </div>
              ) : null}
            </div>
          </section>
        ) : null}

        <div className="grid-2" style={{ alignItems: "start" }}>
          {/* Web Mode: Host Cross-Play Room */}
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <Wifi size={16} color="var(--accent-amber)" />
                <span>Host Cross-Play Room</span>
              </h2>
              {debugMode ? (
                <span className="badge badge-emerald">WASM Engine</span>
              ) : null}
            </div>

            <form onSubmit={handleWebStartHosting}>
              <div className="grid-2" style={{ gap: 10 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-host-player-name"
                    label="Your Duel Name"
                    tooltip="Display name shown to your opponent in the duel lobby and on the field."
                  />
                  <input
                    id="web-host-player-name"
                    type="text"
                    className="input"
                    value={webHostPlayerName}
                    onChange={(e) => setWebHostPlayerName(e.target.value)}
                    placeholder="Browser Duelist"
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-host-room-name"
                    label="Room Name"
                    tooltip="Title shown when friends inspect your room invite."
                  />
                  <input
                    id="web-host-room-name"
                    type="text"
                    className="input"
                    value={webHostRoomName}
                    onChange={(e) => setWebHostRoomName(e.target.value)}
                    placeholder="EDOPro Web Cross-Play Room"
                  />
                </div>
              </div>

              <div className="grid-2" style={{ gap: 10, marginTop: 10 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-host-deck-select"
                    label="Your Deck"
                    tooltip="Deck you will bring into this room."
                  />
                  <select
                    id="web-host-deck-select"
                    className="select"
                    value={webHostDeckId}
                    onChange={(e) => setWebHostDeckId(e.target.value)}
                  >
                    {decks.length === 0 ? (
                      <option value="">No decks found — build one first</option>
                    ) : (
                      decks.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name} ({d.main_count}/{d.extra_count}/{d.side_count}
                          {d.has_custom_cards ? " • Custom" : ""})
                        </option>
                      ))
                    )}
                  </select>
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-host-password"
                    label="Room Password"
                    optional
                    tooltip="Optional password guests must enter unless using your direct invite link."
                  />
                  <input
                    id="web-host-password"
                    type="text"
                    className="input"
                    value={webHostPassword}
                    onChange={(e) => setWebHostPassword(e.target.value)}
                    placeholder="Leave blank for open room"
                  />
                </div>
              </div>

              {debugMode ? (
                <div className="field-group" style={{ marginTop: 10 }}>
                  <FieldLabel
                    htmlFor="web-host-relay-url"
                    label="Cross-Play Relay URL (Edge Worker)"
                    optional
                    tooltip="Override the Edge Worker relay URL used for browser cross-play."
                  />
                  <input
                    id="web-host-relay-url"
                    type="url"
                    className="input mono"
                    value={webHostRelayUrl}
                    onChange={(e) => {
                      setWebHostRelayTouched(true);
                      setWebHostRelayUrl(e.target.value);
                    }}
                    placeholder="https://edopro-studio-edge.<account>.workers.dev"
                  />
                </div>
              ) : null}

              <div
                style={{
                  marginTop: 14,
                  display: "flex",
                  justifyContent: "flex-end",
                  gap: 8,
                }}
              >
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={webConnecting || !webHostDeckId}
                >
                  <Play size={14} />
                  <span>
                    {webConnecting
                      ? debugMode
                        ? "Booting WASM Host..."
                        : "Starting Room..."
                      : webSessionMode === "host"
                        ? "Restart & New Invite"
                        : "Start Hosting Room"}
                  </span>
                </button>
              </div>
            </form>
          </section>

          {/* Web Mode: Join Any Room */}
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <ShieldCheck size={16} color="var(--accent-cyan)" />
                <span>Join Any Room (Desktop or Browser Host)</span>
              </h2>
            </div>

            <form onSubmit={handleWebJoinRoom}>
              <div className="grid-2" style={{ gap: 10, marginBottom: 10 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-join-player-name"
                    label="Your Duel Name"
                    tooltip="Display name shown to the host and in the duel HUD."
                  />
                  <input
                    id="web-join-player-name"
                    type="text"
                    className="input"
                    value={webJoinPlayerName}
                    onChange={(e) => setWebJoinPlayerName(e.target.value)}
                    placeholder="Browser Challenger"
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="web-join-deck-select"
                    label="Your Deck"
                    tooltip="Deck you will use in this match."
                  />
                  <select
                    id="web-join-deck-select"
                    className="select"
                    value={webJoinDeckId}
                    onChange={(e) => setWebJoinDeckId(e.target.value)}
                  >
                    {decks.length === 0 ? (
                      <option value="">No decks found — build one first</option>
                    ) : (
                      decks.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name} ({d.main_count}/{d.extra_count}/{d.side_count}
                          {d.has_custom_cards ? " • Custom" : ""})
                        </option>
                      ))
                    )}
                  </select>
                </div>
              </div>

              <div className="field-group">
                <FieldLabel
                  htmlFor="web-join-room-input"
                  label="Room Invite Code or Browser Invite Link"
                  tooltip="Paste an EDOPRO-ROOM invite code or browser link shared by the host."
                />
                <textarea
                  id="web-join-room-input"
                  className="textarea mono"
                  style={{ fontSize: 12, minHeight: 76 }}
                  value={webJoinInput}
                  onChange={(e) => parseWebInvite(e.target.value)}
                  placeholder="Paste EDOPRO-ROOM-... code or https://...?room=... link"
                />
              </div>

              {webParseError ? (
                <div className="callout callout-rose" style={{ marginTop: 10 }}>
                  <ShieldAlert size={15} style={{ flexShrink: 0 }} />
                  <span>{webParseError}</span>
                </div>
              ) : null}

              {webParsedInvite ? (
                <div
                  style={{
                    marginTop: 12,
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-md)",
                    padding: 12,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                      marginBottom: 6,
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 700, fontSize: 14 }}>
                        {webParsedInvite.roomName || "EDOPro Cross-Play Room"}
                      </div>
                      <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                        Host:{" "}
                        <strong>
                          {webParsedInvite.hostDisplayName ||
                            webParsedInvite.hostCreatorId ||
                            "Remote Host"}
                        </strong>
                      </div>
                    </div>
                    <div className="pack-meta-row">
                      {webParsedInvite.webSocketUrl ? (
                        <span className="badge badge-emerald">
                          {debugMode
                            ? "Web Relay Ready"
                            : "Browser Cross-Play Supported"}
                        </span>
                      ) : (
                        <span className="badge badge-amber">
                          {debugMode
                            ? "Desktop-Only (No Relay)"
                            : "Desktop App Required"}
                        </span>
                      )}
                      {webParsedInvite.roomPassword ? (
                        <span className="badge badge-amber">
                          <Lock size={11} />
                          <span>Password Embedded</span>
                        </span>
                      ) : null}
                    </div>
                  </div>

                  {debugMode && webParsedInvite.relayUrl ? (
                    <div
                      className="mono"
                      style={{ fontSize: 11.5, color: "var(--text-muted)" }}
                    >
                      Relay: {webParsedInvite.relayUrl} • Room:{" "}
                      {webParsedInvite.roomId}
                    </div>
                  ) : null}

                  {webParsedInvite.requiredPacks &&
                  webParsedInvite.requiredPacks.length > 0 ? (
                    <div style={{ marginTop: 8, fontSize: 12 }}>
                      <span style={{ color: "var(--text-secondary)" }}>
                        Host custom packs:{" "}
                      </span>
                      {webParsedInvite.requiredPacks.map((p) => (
                        <span
                          key={p.pack_key}
                          className={`badge badge-cyan${debugMode ? " mono" : ""}`}
                          style={{ marginRight: 6 }}
                        >
                          {debugMode ? p.pack_key : getPackDisplayName(p.pack_key)}
                        </span>
                      ))}
                    </div>
                  ) : null}

                  {webParsedInvite.webSocketUrl &&
                  !webParsedInvite.roomPassword ? (
                    <div className="field-group" style={{ marginTop: 10 }}>
                      <FieldLabel
                        htmlFor="web-join-password"
                        label="Room Password"
                        optional
                        tooltip="Enter the password if the host protected this room."
                      />
                      <input
                        id="web-join-password"
                        type="text"
                        className="input"
                        value={webJoinPassword}
                        onChange={(e) => setWebJoinPassword(e.target.value)}
                        placeholder="Optional"
                      />
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div
                style={{
                  marginTop: 14,
                  display: "flex",
                  justifyContent: "flex-end",
                }}
              >
                <button
                  type="submit"
                  className="btn btn-cyan"
                  disabled={
                    webConnecting ||
                    !webJoinDeckId ||
                    !webParsedInvite?.webSocketUrl
                  }
                >
                  <Swords size={14} />
                  <span>
                    {webConnecting
                      ? "Connecting..."
                      : "Connect & Join Room"}
                  </span>
                </button>
              </div>
            </form>
          </section>
        </div>

        {/* Plain-Language Untrusted Custom Card Trust Prompt Modal */}
        {trustPromptState ? (
          <div className="modal-backdrop" role="dialog" aria-modal="true">
            <div className="modal">
              <div className="modal-header">
                <div>
                  <h3 className="modal-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <ShieldAlert size={18} color="var(--accent-amber)" />
                    <span>Custom Cards from an Untrusted Creator</span>
                  </h3>
                  <p style={{ margin: "4px 0 0", fontSize: 12.5, color: "var(--text-secondary)" }}>
                    Your opponent&apos;s deck includes custom cards and Lua scripts.
                    Review who created them before allowing them into this duel.
                  </p>
                </div>
              </div>

              <div className="list-stack">
                {trustPromptState.prompts.map((prompt) => (
                  <div
                    key={prompt.packKey}
                    style={{
                      background: "var(--bg-elevated)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-md)",
                      padding: 13,
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "flex-start",
                        gap: 8,
                        flexWrap: "wrap",
                        marginBottom: 8,
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 700, fontSize: 14 }}>
                          {prompt.packName}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          Creator:{" "}
                          <strong>
                            {prompt.creatorHandle || prompt.creatorId}
                          </strong>
                          {debugMode ? (
                            <>
                              {" "}
                              <span className="mono" style={{ color: "var(--accent-cyan)" }}>
                                ({prompt.creatorId})
                              </span>
                              {prompt.creatorAnchor ? (
                                <span className="mono"> • {prompt.creatorAnchor}</span>
                              ) : null}
                            </>
                          ) : null}
                        </div>
                        {debugMode ? (
                          <div className="mono" style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 2 }}>
                            Pack ID: {prompt.packId} ({prompt.packKey})
                          </div>
                        ) : null}
                      </div>

                      {debugMode ? (
                        <span className="badge badge-amber mono">
                          {prompt.tofuStatus || "untrusted"}
                        </span>
                      ) : null}
                    </div>

                    {debugMode && prompt.sourceUrl ? (
                      <div
                        style={{
                          fontSize: 11.5,
                          color: "var(--text-secondary)",
                          wordBreak: "break-all",
                          marginBottom: 8,
                        }}
                      >
                        Source URL:{" "}
                        <span className="mono">{prompt.sourceUrl}</span>
                      </div>
                    ) : null}

                    {prompt.warnings.length > 0 ? (
                      <div className="callout callout-amber" style={{ marginBottom: 8 }}>
                        <ShieldAlert size={14} style={{ flexShrink: 0, marginTop: 2 }} />
                        <span>{prompt.warnings[0]}</span>
                      </div>
                    ) : null}

                    <div>
                      <div className="field-label" style={{ marginBottom: 4 }}>
                        Custom Cards ({prompt.cardCount})
                      </div>
                      <div className="pack-meta-row">
                        {prompt.cardNames.map((name, idx) => (
                          <span key={`${name}-${idx}`} className="badge">
                            {name}
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <div
                className="modal-footer"
                style={{ flexWrap: "wrap", justifyContent: "space-between" }}
              >
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={trustActionBusy}
                  onClick={() => void handleTrustPromptAction("decline")}
                >
                  <X size={14} />
                  <span>Decline &amp; Leave Room</span>
                </button>

                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-cyan"
                    disabled={trustActionBusy}
                    onClick={() => void handleTrustPromptAction("match_only")}
                  >
                    <ShieldCheck size={14} />
                    <span>Trust for This Match Only</span>
                  </button>

                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={trustActionBusy}
                    onClick={() =>
                      void handleTrustPromptAction("permanent_subscribe")
                    }
                  >
                    <UserCheck size={14} />
                    <span>Trust Permanently &amp; Subscribe</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {/* Rock-Paper-Scissors Modal (STOC_SELECT_HAND) */}
        {rpsPromptOpen ? (
          <div className="modal-backdrop" role="dialog" aria-modal="true">
            <div className="modal" style={{ maxWidth: 460 }}>
              <div className="modal-header">
                <div>
                  <h3 className="modal-title">Rock-Paper-Scissors</h3>
                  <p style={{ margin: "4px 0 0", fontSize: 12.5, color: "var(--text-secondary)" }}>
                    {lastHandResult && lastHandResult.res1 === lastHandResult.res2
                      ? "It was a tie! Pick again to decide who chooses turn order."
                      : "Winner chooses whether to go First or Second."}
                  </p>
                </div>
              </div>

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(3, 1fr)",
                  gap: 10,
                }}
              >
                <button
                  type="button"
                  className="btn btn-cyan"
                  disabled={rpsSubmitting}
                  onClick={() => handleSubmitRps(1)}
                >
                  Rock
                </button>
                <button
                  type="button"
                  className="btn btn-cyan"
                  disabled={rpsSubmitting}
                  onClick={() => handleSubmitRps(2)}
                >
                  Paper
                </button>
                <button
                  type="button"
                  className="btn btn-cyan"
                  disabled={rpsSubmitting}
                  onClick={() => handleSubmitRps(3)}
                >
                  Scissors
                </button>
              </div>
            </div>
          </div>
        ) : null}

        {/* Turn Order Modal (STOC_SELECT_TP) */}
        {tpPromptOpen ? (
          <div className="modal-backdrop" role="dialog" aria-modal="true">
            <div className="modal" style={{ maxWidth: 460 }}>
              <div className="modal-header">
                <div>
                  <h3 className="modal-title">You Won Rock-Paper-Scissors!</h3>
                  <p style={{ margin: "4px 0 0", fontSize: 12.5, color: "var(--text-secondary)" }}>
                    Choose whether you want to take Turn 1 or go Second.
                  </p>
                </div>
              </div>

              <div className="grid-2" style={{ gap: 10 }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={tpSubmitting}
                  onClick={() => handleSubmitTurnOrder(true)}
                >
                  Go First (Turn 1)
                </button>
                <button
                  type="button"
                  className="btn btn-cyan"
                  disabled={tpSubmitting}
                  onClick={() => handleSubmitTurnOrder(false)}
                >
                  Go Second (Turn 2)
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    );
  }

  // ============================================================================
  // Render: Desktop Mode (LAN / UPnP / Tailscale / P2P + Website Cross-Play Relay)
  // ============================================================================
  return (
    <div>
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Radio size={22} color="var(--accent-emerald)" />
            <span>Play &amp; Host Room</span>
          </h1>
          <p className="page-subtitle">
            {debugMode ? (
              <>
                Host a zero-upkeep room with automatic UPnP, Tailscale, Cloudflare
                Tunnel, or Website Cross-Play Relay, or paste a friend&apos;s{" "}
                <span className="mono">EDOPRO-ROOM-</span> invite code to verify and
                sync packs in one click.
              </>
            ) : (
              "Host a duel room for friends or paste an invite code to verify and sync custom cards in one click."
            )}
          </p>
        </div>
      </header>

      <div className="grid-2" style={{ alignItems: "start" }}>
        {/* Host Room Wizard */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <Wifi size={16} color="var(--accent-amber)" />
              <span>Host Room for Friends</span>
            </h2>
            {debugMode ? (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={probingNetwork}
                onClick={() =>
                  loadRoomAndDiscovery(Number.parseInt(portInput, 10) || 7911)
                }
              >
                <RefreshCw size={13} className={probingNetwork ? "spin" : ""} />
                <span>Re-probe Network</span>
              </button>
            ) : null}
          </div>

          {/* Live Network Reachability Status (Debug Mode only) */}
          {debugMode ? (
            <div
              style={{
                background: "var(--bg-input)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "var(--radius-md)",
                padding: 12,
                marginBottom: 14,
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  marginBottom: 8,
                }}
              >
                <span className="field-label" style={{ color: "var(--text-primary)" }}>
                  Reachability Discovery
                </span>
                {discovery?.status_badge ? (
                  <span
                    className={`badge ${
                      p2pEnabled || upnpMapped || tailscaleAvailable
                        ? "badge-emerald"
                        : "badge-amber"
                    }`}
                  >
                    {discovery.status_badge}
                  </span>
                ) : null}
              </div>

              <div className="pack-meta-row" style={{ marginBottom: 8 }}>
                <span
                  className={`badge ${
                    roomStatus?.p2p_tunnel?.active || p2pEnabled
                      ? "badge-emerald"
                      : p2pAvailable
                      ? "badge-cyan"
                      : ""
                  }`}
                  title={discovery?.p2p_tunnel?.relay_summary || "Built-in encrypted P2P TCP tunnel"}
                >
                  <ShieldCheck size={12} />
                  <span>
                    {roomStatus?.p2p_tunnel?.active
                      ? "Built-in P2P: Active"
                      : p2pEnabled
                      ? "Built-in P2P: Ready"
                      : p2pAvailable
                      ? "Built-in P2P: Off"
                      : "Built-in P2P: Unavailable"}
                  </span>
                </span>

                <span
                  className={`badge ${upnpMapped ? "badge-emerald" : ""}`}
                  title={discovery?.upnp?.error || "UPnP / NAT-PMP port mapping"}
                >
                  <Globe size={12} />
                  <span>
                    {upnpMapped
                      ? `UPnP: ${discovery?.upnp?.external_ip || "Mapped"}`
                      : "UPnP: Unavailable"}
                  </span>
                </span>

                <span
                  className={`badge ${tailscaleAvailable ? "badge-cyan" : ""}`}
                >
                  <Network size={12} />
                  <span>
                    {tailscaleAvailable
                      ? `Tailscale: ${discovery?.tailscale?.ip}`
                      : "Tailscale: Offline"}
                  </span>
                </span>

                {useQuickTunnel || Boolean(roomStatus?.tunnel_url) ? (
                  <span
                    className={`badge ${
                      roomStatus?.tunnel_url
                        ? "badge-emerald"
                        : cloudflaredAvailable
                        ? "badge-cyan"
                        : ""
                    }`}
                  >
                    <Cloud size={12} />
                    <span>
                      {roomStatus?.tunnel_url
                        ? "Quick Tunnel: Active"
                        : cloudflaredAvailable
                        ? "Cloudflare Tunnel: Ready"
                        : "Cloudflare Tunnel: Not Installed"}
                    </span>
                  </span>
                ) : null}

                {discovery?.lan_ip ? (
                  <span className="badge">
                    <Laptop size={12} />
                    <span>LAN: {discovery.lan_ip}</span>
                  </span>
                ) : null}
              </div>

              {discovery?.guidance?.length ? (
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  {discovery.guidance[0]}
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Active Hosted Room Banner */}
          {roomStatus?.active && roomStatus.room_code ? (
            <div
              style={{
                background: "rgba(16, 185, 129, 0.08)",
                border: "1px solid var(--accent-emerald-border)",
                borderRadius: "var(--radius-md)",
                padding: 14,
                marginBottom: 16,
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  marginBottom: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="badge badge-emerald">LIVE ROOM</span>
                  <strong style={{ fontSize: 14 }}>
                    {roomStatus.room_info?.room_name || "EDOPro Custom Room"}
                  </strong>
                </div>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={handleStopHosting}
                  disabled={stoppingRoom}
                >
                  <Square size={12} />
                  <span>{stoppingRoom ? "Stopping..." : "Stop Hosting"}</span>
                </button>
              </div>

              <div className="field-group" style={{ marginBottom: 10 }}>
                <span className="field-label">Shareable Room Invite Code</span>
                <div className="code-box">
                  <span style={{ fontSize: 11.5 }}>{roomStatus.room_code}</span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={handleCopyRoomCode}
                  >
                    {copiedRoomCode ? <Check size={13} /> : <Copy size={13} />}
                    <span>{copiedRoomCode ? "Copied!" : "Copy Code"}</span>
                  </button>
                </div>
              </div>

              {roomStatus.web_crossplay?.enabled ? (
                <div className="field-group" style={{ marginBottom: 10 }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 8,
                    }}
                  >
                    <span className="field-label">
                      Browser Invite Link (Website Cross-Play)
                    </span>
                    {debugMode ? (
                      <span
                        className={`badge ${
                          roomStatus.web_crossplay.status === "connected"
                            ? "badge-emerald"
                            : "badge-amber"
                        }`}
                      >
                        Relay: {roomStatus.web_crossplay.status}
                      </span>
                    ) : null}
                  </div>
                  <div className="code-box">
                    <span style={{ fontSize: 11.5 }}>
                      {buildBrowserInviteLink(roomStatus.room_code)}
                    </span>
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      onClick={handleCopyDesktopInviteLink}
                    >
                      {copiedInviteLink ? (
                        <Check size={13} />
                      ) : (
                        <Link2 size={13} />
                      )}
                      <span>
                        {copiedInviteLink
                          ? "Copied!"
                          : "Copy Browser Invite Link"}
                      </span>
                    </button>
                  </div>
                  {roomStatus.web_crossplay.error ? (
                    <div
                      style={{
                        fontSize: 11.5,
                        color: "var(--accent-rose)",
                      }}
                    >
                      {debugMode
                        ? `Cross-play relay error: ${roomStatus.web_crossplay.error}`
                        : "Browser invite link is currently unavailable."}
                    </div>
                  ) : null}
                </div>
              ) : null}

              {debugMode ? (
                <>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    Primary endpoint:{" "}
                    <span className="mono" style={{ color: "var(--text-primary)" }}>
                      {roomStatus.primary_endpoint?.host}:
                      {roomStatus.primary_endpoint?.port}
                    </span>{" "}
                    ({roomStatus.primary_endpoint?.label}) •{" "}
                    {roomStatus.required_packs.length} required pack(s)
                  </div>
                  {roomStatus.p2p_tunnel?.active ? (
                    <div
                      style={{
                        fontSize: 12,
                        color: "var(--accent-emerald)",
                        marginTop: 4,
                      }}
                    >
                      Built-in Encrypted P2P active{" "}
                      <span style={{ color: "var(--text-secondary)" }}>
                        ({roomStatus.p2p_tunnel.custom_relays?.length
                          ? `custom relays: ${roomStatus.p2p_tunnel.custom_relays.join(", ")}`
                          : "default multi-region relay fallback"})
                      </span>
                    </div>
                  ) : null}
                  {liveHostJoinGuidance &&
                  (roomStatus.primary_endpoint?.transport_hint !== "cloudflared" ||
                    useQuickTunnel ||
                    Boolean(roomStatus.tunnel_url)) ? (
                    <div
                      style={{
                        fontSize: 12,
                        color: "var(--text-secondary)",
                        marginTop: 4,
                      }}
                    >
                      Friends joining need:{" "}
                      <strong style={{ color: "var(--text-primary)" }}>
                        {liveHostJoinGuidance.hostSideSummary}
                      </strong>
                    </div>
                  ) : null}
                </>
              ) : null}
            </div>
          ) : null}

          {/* Host Configuration Form */}
          <form onSubmit={handleStartHosting}>
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field-group">
                <FieldLabel
                  htmlFor="host-room-name"
                  label="Room Name"
                  tooltip="Display title shown to friends inspecting your room invite."
                />
                <input
                  id="host-room-name"
                  type="text"
                  className="input"
                  value={roomName}
                  onChange={(e) => setRoomName(e.target.value)}
                  placeholder="Friday Night Custom Duels"
                />
              </div>

              <div className="field-group">
                <FieldLabel
                  htmlFor="host-room-port"
                  label="Room Port"
                  tooltip="Local port used by your EDOPro room server (default 7911)."
                />
                <input
                  id="host-room-port"
                  type="number"
                  min={1}
                  max={65535}
                  className="input mono"
                  value={portInput}
                  onChange={(e) => setPortInput(e.target.value)}
                />
              </div>

              <div className="field-group">
                <FieldLabel
                  htmlFor="host-room-password"
                  label="Room Password"
                  optional
                  tooltip="Leave blank for an open room, or set a password for friends."
                />
                <input
                  id="host-room-password"
                  type="text"
                  className="input"
                  value={roomPassword}
                  onChange={(e) => setRoomPassword(e.target.value)}
                  placeholder="Leave blank for open room"
                />
              </div>

              <div className="field-group">
                <FieldLabel
                  htmlFor="host-display-name"
                  label="Your Display Name"
                  optional
                  tooltip="Friendly name shown to players joining your room."
                />
                <input
                  id="host-display-name"
                  type="text"
                  className="input"
                  value={hostDisplayName}
                  onChange={(e) => setHostDisplayName(e.target.value)}
                  placeholder="e.g. Lucas"
                />
              </div>
            </div>

            {debugMode ? (
              <div className="field-group" style={{ marginTop: 10 }}>
                <FieldLabel
                  htmlFor="host-creator-id"
                  label="Your Creator ID"
                  optional
                  tooltip="Lets friends recognize and trust your creator identity in 1 click."
                />
                <input
                  id="host-creator-id"
                  type="text"
                  className="input"
                  value={hostCreatorId}
                  onChange={(e) => setHostCreatorId(e.target.value)}
                  placeholder="e.g. lucas-buckley"
                />
              </div>
            ) : null}

            <div style={{ marginTop: 14 }}>
              <div className="field-label" style={{ marginBottom: 6 }}>
                Required Custom Packs ({activeKeys.length} selected)
              </div>
              {subscribedPacks.length === 0 ? (
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--text-muted)",
                    padding: "8px 10px",
                    border: "1px dashed var(--border-subtle)",
                    borderRadius: "var(--radius-sm)",
                  }}
                >
                  No subscribed custom packs yet — room will be hosted with
                  vanilla EDOPro cards only.
                </div>
              ) : (
                <div className="list-stack" style={{ maxHeight: 165, overflowY: "auto" }}>
                  {subscribedPacks.map((p) => (
                    <label
                      key={p.pack_key}
                      className="list-row checkbox-row"
                      style={{ padding: "7px 10px" }}
                    >
                      <input
                        type="checkbox"
                        checked={activeKeys.includes(p.pack_key)}
                        onChange={() => togglePackSelection(p.pack_key)}
                      />
                      <span style={{ flex: 1, fontSize: 13 }}>
                        <strong>{p.display_name || p.pack_id}</strong>
                        {debugMode ? (
                          <>
                            {" "}
                            <span className="mono" style={{ fontSize: 11.5, color: "var(--accent-cyan)" }}>
                              ({p.pack_key})
                            </span>
                          </>
                        ) : null}
                      </span>
                      <span className="badge mono">
                        {p.passcodes?.length ?? 0} cards
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>

            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 16,
                marginTop: 14,
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
              }}
            >
              {debugMode ? (
                <>
                  <label
                    className="checkbox-row"
                    style={{
                      fontSize: 12.5,
                      opacity: p2pAvailable ? 1 : 0.6,
                    }}
                    title={
                      p2pAvailable
                        ? "Embed a zero-setup encrypted P2P tunnel ticket in the room code"
                        : discovery?.p2p_tunnel?.reason || "Bundled edopro-tunnel binary unavailable"
                    }
                  >
                    <input
                      type="checkbox"
                      checked={useP2PTunnel}
                      disabled={Boolean(discovery && !p2pAvailable)}
                      onChange={(e) => {
                        setP2pPrefTouched(true);
                        setUseP2PTunnel(e.target.checked);
                      }}
                    />
                    <span>Use Built-in P2P Tunnel (Zero-setup)</span>
                  </label>

                  <label className="checkbox-row" style={{ fontSize: 12.5 }}>
                    <input
                      type="checkbox"
                      checked={tryUpnp}
                      onChange={(e) => setTryUpnp(e.target.checked)}
                    />
                    <span>Auto-map router port via UPnP / NAT-PMP</span>
                  </label>

                  <label
                    className="checkbox-row"
                    style={{
                      fontSize: 12.5,
                      opacity: cloudflaredAvailable ? 1 : 0.6,
                    }}
                    title={
                      cloudflaredAvailable
                        ? "Creates a temporary *.trycloudflare.com TCP tunnel"
                        : "Install cloudflared CLI to enable Quick Tunnels"
                    }
                  >
                    <input
                      type="checkbox"
                      checked={useQuickTunnel}
                      disabled={!cloudflaredAvailable}
                      onChange={(e) => setUseQuickTunnel(e.target.checked)}
                    />
                    <span>Start Cloudflare Quick Tunnel</span>
                  </label>
                </>
              ) : null}

              <label
                className="checkbox-row"
                style={{ fontSize: 12.5 }}
                title={
                  debugMode
                    ? "Bridge your local EDOPro TCP server over WSS so Website friends can join your room"
                    : "Allow friends playing in a web browser to join your room"
                }
              >
                <input
                  id="host-use-web-relay"
                  type="checkbox"
                  checked={useWebRelay}
                  onChange={(e) => {
                    setWebRelayTouched(true);
                    setUseWebRelay(e.target.checked);
                  }}
                />
                <span>
                  {debugMode
                    ? "Enable Website Cross-Play Relay"
                    : "Allow Browser Cross-Play"}
                </span>
              </label>
            </div>

            {debugMode && useWebRelay ? (
              <div className="field-group" style={{ marginTop: 10 }}>
                <FieldLabel
                  htmlFor="host-web-relay-url"
                  label="Web Relay URL (Edge Worker override)"
                  optional
                  tooltip="Override the Cloudflare Edge Worker URL used for browser cross-play."
                />
                <input
                  id="host-web-relay-url"
                  type="text"
                  className="input mono"
                  value={webRelayUrl}
                  onChange={(e) => {
                    setWebRelayTouched(true);
                    setWebRelayUrl(e.target.value);
                  }}
                  placeholder="https://edopro-studio-edge.<account>.workers.dev"
                />
              </div>
            ) : null}

            <div style={{ marginTop: 14, display: "flex", justifyContent: "flex-end" }}>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={startingRoom}
              >
                <Play size={14} />
                <span>
                  {startingRoom
                    ? "Starting Room..."
                    : roomStatus?.active
                    ? "Restart & Update Invite Code"
                    : "Host Room & Generate Invite"}
                </span>
              </button>
            </div>
          </form>
        </section>

        {/* Join by Room Code */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <ShieldCheck size={16} color="var(--accent-cyan)" />
              <span>Join by Room Code</span>
            </h2>
          </div>

          <p style={{ margin: "0 0 10px", fontSize: 12.5, color: "var(--text-secondary)" }}>
            {debugMode ? (
              <>
                Paste your friend&apos;s <span className="mono">EDOPRO-ROOM-</span>{" "}
                invite code (or browser invite link) to inspect their endpoint,
                trust status, and required custom packs before syncing.
              </>
            ) : (
              "Paste your friend's invite code or browser link to review required custom cards and connect."
            )}
          </p>

          {debugMode ? (
            <div
              style={{
                background: "var(--bg-input)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "var(--radius-md)",
                padding: "10px 12px",
                marginBottom: 14,
                fontSize: 12,
                color: "var(--text-secondary)",
              }}
            >
              <div
                className="field-label"
                style={{ color: "var(--text-primary)", marginBottom: 4 }}
              >
                Joining Network Requirements
              </div>
              <div style={{ marginBottom: 4 }}>
                Joining is simpler than hosting — you{" "}
                <strong style={{ color: "var(--text-primary)" }}>
                  never need UPnP or router port forwarding
                </strong>
                . Requirements depend only on how the host exposes their room:
              </div>
              <ul style={{ margin: 0, paddingLeft: 16, lineHeight: 1.55 }}>
                <li>
                  <strong>Built-in P2P (Default):</strong> Zero extra setup — Studio
                  automatically opens a local encrypted bridge (
                  <span className="mono">127.0.0.1</span>).
                </li>
                <li>
                  <strong>Website Cross-Play Relay:</strong> Joins browser-hosted
                  or relayed rooms seamlessly via local{" "}
                  <span className="mono">127.0.0.1</span> TCP bridge.
                </li>
                <li>
                  <strong>UPnP / Public Host:</strong> Normal outbound internet
                  only (no extra setup).
                </li>
                <li>
                  <strong>Tailscale:</strong> Must be signed into the host&apos;s
                  Tailscale Tailnet.
                </li>
                <li>
                  <strong>LAN:</strong> Must be on the same local Wi-Fi / LAN.
                </li>
                {useQuickTunnel || decodedRoom?.transport_hint === "cloudflared" ? (
                  <li>
                    <strong>Cloudflare Tunnel:</strong> Requires{" "}
                    <span className="mono">cloudflared access tcp</span> for raw
                    EDOPro TCP.
                  </li>
                ) : null}
              </ul>
            </div>
          ) : null}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void decodeCode(joinCodeInput);
            }}
          >
            <div className="field-group">
              <FieldLabel
                htmlFor="join-room-code-input"
                label="Friend's Room Invite Code"
                tooltip="Paste an EDOPRO-ROOM invite code or browser link to inspect required cards and join."
              />
              <textarea
                id="join-room-code-input"
                className="textarea mono"
                style={{ fontSize: 12, minHeight: 74 }}
                value={joinCodeInput}
                onChange={(e) => handleJoinCodeChange(e.target.value)}
                onPaste={handleJoinCodePaste}
                placeholder="Paste EDOPRO-ROOM-... invite code here"
              />
            </div>
            <div style={{ marginTop: 10, display: "flex", justifyContent: "flex-end" }}>
              <button
                type="submit"
                className="btn btn-cyan btn-sm"
                disabled={decoding}
              >
                <RefreshCw size={13} className={decoding ? "spin" : ""} />
                <span>{decoding ? "Decoding..." : "Inspect Room Code"}</span>
              </button>
            </div>
          </form>

          {decodedRoom ? (
            <div
              style={{
                marginTop: 16,
                paddingTop: 16,
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: 12,
              }}
            >
              <div
                style={{
                  background: "var(--bg-elevated)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-md)",
                  padding: 13,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    marginBottom: 8,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 15 }}>
                      {decodedRoom.room_name || "EDOPro Custom Room"}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      Host:{" "}
                      <strong>
                        {decodedRoom.host_display_name ||
                          decodedRoom.host_creator_id ||
                          "Unknown Host"}
                      </strong>
                      {debugMode && decodedRoom.host_creator_id ? (
                        <span className="mono" style={{ color: "var(--accent-cyan)" }}>
                          {" "}
                          ({decodedRoom.host_creator_id})
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <div className="pack-meta-row">
                    {debugMode ? (
                      <span className="badge badge-cyan mono">
                        {decodedRoom.transport_hint || "direct"}
                      </span>
                    ) : null}
                    {decodedRoom.web_relay ? (
                      <span className="badge badge-emerald">
                        {debugMode ? "Cross-Play Relay" : "Browser Cross-Play"}
                      </span>
                    ) : null}
                    {decodedRoom.room_password ? (
                      <span className="badge badge-amber">
                        <Lock size={11} />
                        <span>Password</span>
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="code-box" style={{ marginBottom: 10 }}>
                  <span>
                    {crossplayBridge?.listen
                      ? crossplayBridge.listen
                      : joinTunnel?.active && joinTunnel.listen
                        ? joinTunnel.listen
                        : `${decodedRoom.host}:${decodedRoom.port}`}
                  </span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={handleCopyHostAddress}
                  >
                    {copiedHostAddr ? <Check size={12} /> : <Copy size={12} />}
                    <span>
                      {copiedHostAddr
                        ? "Copied"
                        : debugMode
                          ? crossplayBridge?.listen ||
                              (joinTunnel?.active && joinTunnel.listen)
                            ? "Copy Local Bridge"
                            : "Copy Address"
                          : "Copy Room Address"}
                    </span>
                  </button>
                </div>

                {debugMode ? (
                  <>
                    {crossplayBridge?.listen ? (
                      <div
                        style={{
                          fontSize: 11.5,
                          color: "var(--accent-emerald)",
                          marginBottom: 8,
                        }}
                      >
                        Website Cross-Play loopback TCP bridge active at{" "}
                        <span className="mono">{crossplayBridge.listen}</span> (relay:{" "}
                        {crossplayBridge.relay_url})
                      </div>
                    ) : null}

                    {joinTunnel?.active && joinTunnel.listen ? (
                      <div
                        style={{
                          fontSize: 11.5,
                          color: "var(--accent-emerald)",
                          marginBottom: 8,
                        }}
                      >
                        Encrypted P2P bridge active at{" "}
                        <span className="mono">{joinTunnel.listen}</span> (LAN direct
                        fallback: {decodedRoom.host}:{decodedRoom.port})
                      </div>
                    ) : null}

                    {decodedJoinGuidance ? (
                      <div
                        className={`callout callout-${decodedJoinGuidance.tone}`}
                        style={{ marginBottom: decodedRoom.host_creator_id ? 10 : 0 }}
                      >
                        <Network size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                        <div style={{ fontSize: 12 }}>
                          <div>
                            <strong>{decodedJoinGuidance.title}</strong>
                          </div>
                          <div style={{ marginTop: 2 }}>
                            {decodedJoinGuidance.detail}
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </>
                ) : crossplayBridge?.listen ||
                  (joinTunnel?.active && joinTunnel.listen) ||
                  joinReady ? (
                  <div
                    style={{
                      fontSize: 12,
                      color: "var(--accent-emerald)",
                      marginBottom: 8,
                      fontWeight: 600,
                    }}
                  >
                    Connected to friend&apos;s room
                  </div>
                ) : null}

                {decodedRoom.host_creator_id ? (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                    }}
                  >
                    {hostIsTrusted ? (
                      <span className="badge badge-emerald">
                        <ShieldCheck size={12} />
                        <span>Trusted Opponent</span>
                      </span>
                    ) : (
                      <span className="badge badge-amber">
                        <ShieldAlert size={12} />
                        <span>Not in Trusted Opponents</span>
                      </span>
                    )}
                    {!hostIsTrusted ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-cyan"
                        disabled={trustingHost}
                        onClick={handleTrustHost}
                      >
                        <UserCheck size={13} />
                        <span>
                          {trustingHost ? "Trusting..." : "Trust Host"}
                        </span>
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>

              {/* Required Packs Table */}
              <div>
                <div className="field-label" style={{ marginBottom: 6 }}>
                  Host&apos;s Required Custom Packs (
                  {evaluatedJoinPacks.length})
                </div>
                {evaluatedJoinPacks.length === 0 ? (
                  <div className="callout callout-emerald">
                    <CheckCircle2 size={15} style={{ flexShrink: 0 }} />
                    <span>
                      No custom packs required for this room—ready to join
                      immediately!
                    </span>
                  </div>
                ) : (
                  <div style={{ overflowX: "auto" }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Pack</th>
                          {debugMode ? <th>Signature</th> : null}
                          <th>{debugMode ? "Local Status" : "Status"}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {evaluatedJoinPacks.map((rp) => (
                          <tr key={rp.pack_key}>
                            <td>
                              {debugMode ? (
                                <>
                                  <div className="mono" style={{ color: "var(--accent-cyan)", fontSize: 12 }}>
                                    {rp.pack_key}
                                  </div>
                                  {rp.source_url ? (
                                    <div
                                      style={{
                                        fontSize: 11,
                                        color: "var(--text-muted)",
                                        maxWidth: 230,
                                        overflow: "hidden",
                                        textOverflow: "ellipsis",
                                        whiteSpace: "nowrap",
                                      }}
                                      title={rp.source_url}
                                    >
                                      {rp.source_url}
                                    </div>
                                  ) : null}
                                </>
                              ) : (
                                <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                                  {getPackDisplayName(rp.pack_key)}
                                </div>
                              )}
                            </td>
                            {debugMode ? (
                              <td>
                                {rp.tofuBadge === "pinned" ? (
                                  <span className="badge badge-emerald">
                                    <ShieldCheck size={11} />
                                    <span>Pinned</span>
                                  </span>
                                ) : rp.tofuBadge === "key_present" ? (
                                  <span className="badge badge-cyan">
                                    <ShieldCheck size={11} />
                                    <span>Signed</span>
                                  </span>
                                ) : rp.tofuBadge === "key_mismatch" ? (
                                  <span className="badge badge-rose">
                                    <ShieldAlert size={11} />
                                    <span>Key Changed!</span>
                                  </span>
                                ) : (
                                  <span className="badge badge-amber">
                                    <span>Unsigned</span>
                                  </span>
                                )}
                              </td>
                            ) : null}
                            <td>
                              {rp.syncState === "ready" ? (
                                <span className="badge badge-emerald">
                                  <CheckCircle2 size={11} />
                                  <span>{debugMode ? "Matched" : "Ready"}</span>
                                </span>
                              ) : rp.syncState === "outdated" ? (
                                <span className="badge badge-amber">
                                  <span>
                                    {debugMode ? "Update Needed" : "Needs Sync"}
                                  </span>
                                </span>
                              ) : (
                                <span className="badge badge-rose">
                                  <span>
                                    {debugMode ? "Not Installed" : "Needs Sync"}
                                  </span>
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {decodedRoom.web_relay ? (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={joiningCrossplay}
                    onClick={handleJoinCrossplayDesktop}
                  >
                    <Swords size={15} />
                    <span>
                      {joiningCrossplay
                        ? "Connecting Cross-Play Bridge..."
                        : "Join Cross-Play Room"}
                    </span>
                  </button>
                ) : null}

                <button
                  type="button"
                  className={
                    decodedRoom.web_relay ? "btn btn-cyan" : "btn btn-primary"
                  }
                  disabled={syncingJoinPacks}
                  onClick={handleSyncAndPrepareJoin}
                >
                  <RefreshCw
                    size={15}
                    className={syncingJoinPacks ? "spin" : ""}
                  />
                  <span>
                    {syncingJoinPacks
                      ? decodedRoom.p2p_ticket
                        ? "Syncing & Connecting P2P Tunnel..."
                        : "Syncing Required Packs..."
                      : decodedRoom.p2p_ticket
                      ? "Sync, Connect P2P & Prepare"
                      : "Sync & Prepare to Join"}
                  </span>
                </button>

                {crossplayBridge?.listen ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={stoppingCrossplay}
                    onClick={handleStopCrossplayDesktop}
                  >
                    <Square size={12} />
                    <span>
                      {stoppingCrossplay
                        ? "Disconnecting..."
                        : "Disconnect Cross-Play Bridge"}
                    </span>
                  </button>
                ) : null}

                {joinTunnel?.active ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={stoppingJoinTunnel}
                    onClick={handleStopJoinTunnel}
                  >
                    <Square size={12} />
                    <span>
                      {stoppingJoinTunnel ? "Disconnecting..." : "Disconnect P2P Tunnel"}
                    </span>
                  </button>
                ) : null}
              </div>

              {joinReady ? (
                <div className="callout callout-emerald">
                  <CheckCircle2 size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                  <div>
                    <strong>Ready to Duel!</strong> Launch EDOPro and join{" "}
                    <span className="mono">
                      {crossplayBridge?.listen
                        ? crossplayBridge.listen
                        : joinTunnel?.active && joinTunnel.listen
                          ? joinTunnel.listen
                          : `${decodedRoom.host}:${decodedRoom.port}`}
                    </span>
                    {decodedRoom.room_password ? (
                      <>
                        {" "}
                        with password{" "}
                        <span className="mono">{decodedRoom.room_password}</span>
                      </>
                    ) : null}
                    .
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
