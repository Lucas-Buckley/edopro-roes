/**
 * Match-Temp Custom Pack Handshake, Ed25519 + Creator-Anchor TOFU Verification,
 * Trust Prompt Descriptors, and Post-Duel Temporary Card Purge (Wave 7.3).
 */

import type { CardRegistrationInput, DeckList, WasmDuelHost } from "./wasmDuelHost.ts";

export const CUSTOM_PASSCODE_MIN = 990000000;
export const CUSTOM_PASSCODE_MAX = 999999999;
export const HANDSHAKE_PROTOCOL_VERSION = 1 as const;

export interface CustomPackSignatureBlock {
  alg: "ed25519";
  public_key: string;
  sig: string;
  signed_payload_sha256?: string;
}

export interface CustomPackHandshakeCard {
  passcode: number;
  name: string;
  effectText?: string;
  alias?: number;
  setcode?: number | string;
  type: number;
  atk: number;
  def: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number | string;
  attribute: number;
  strings?: string[];
  luaSource?: string;
  scriptName?: string;
  artUrl?: string | null;
}

export interface CustomPackHandshakeManifest {
  protocol: 1;
  packId: string;
  packKey?: string;
  packName: string;
  packVersion?: string;
  creatorId: string;
  creatorAnchor: string;
  creatorHandle: string;
  sourceUrl: string;
  publicKey: string;
  signature: CustomPackSignatureBlock | string | null;
  compatSha256?: string;
  vaultInvite?: string;
  cards: CustomPackHandshakeCard[];
  scripts?: Record<string, string>;
}

export interface PackManifestControlMessage {
  type: "pack_manifest";
  matchId?: string;
  manifests: CustomPackHandshakeManifest[];
  [key: string]: unknown;
}

export interface PackTrustAckControlMessage {
  type: "pack_trust_ack";
  matchId?: string;
  accepted: boolean;
  trustedCreators?: string[];
  rejectedCreators?: string[];
  stagedPackKeys?: string[];
  reason?: string;
  [key: string]: unknown;
}

export interface WorkspaceOrPackCardInput {
  passcode?: number;
  code?: number;
  name?: string;
  effect_text?: string;
  effectText?: string;
  alias?: number;
  setcode?: number | string;
  type?: number;
  atk?: number;
  attack?: number;
  def?: number;
  defense?: number;
  level?: number;
  lscale?: number | null;
  rscale?: number | null;
  race?: number | string;
  attribute?: number;
  strings?: string[];
  lua_source?: string;
  luaSource?: string;
  script_name?: string;
  scriptName?: string;
  art_url?: string | null;
  artUrl?: string | null;
}

export interface WorkspaceOrPackDataEntry {
  packId?: string;
  pack_id?: string;
  packKey?: string;
  pack_key?: string;
  packName?: string;
  pack_name?: string;
  display_name?: string;
  packVersion?: string;
  pack_version?: string;
  creatorId?: string;
  creator_id?: string;
  creatorAnchor?: string;
  creator_anchor?: string;
  creatorHandle?: string;
  creator_handle?: string;
  sourceUrl?: string;
  source_url?: string;
  source?: string;
  publicKey?: string;
  public_key?: string;
  signature?: CustomPackSignatureBlock | string | null;
  compatSha256?: string;
  compat_sha256?: string;
  vaultInvite?: string;
  vault_invite?: string;
  cards?: WorkspaceOrPackCardInput[];
  scripts?: Record<string, string>;
  subscription?: WorkspaceOrPackDataEntry;
  metadata?: Record<string, unknown>;
}

export type WorkspaceOrPackDataInput =
  | WorkspaceOrPackDataEntry
  | WorkspaceOrPackDataEntry[]
  | { packs?: WorkspaceOrPackDataEntry[] | Record<string, WorkspaceOrPackDataEntry> }
  | Record<string, WorkspaceOrPackDataEntry>;

export interface BuildDeckManifestsOptions {
  creatorId?: string;
  creatorAnchor?: string;
  creatorHandle?: string;
  publicKey?: string;
  includeSideDeck?: boolean;
  signManifest?: (
    manifest: Omit<CustomPackHandshakeManifest, "signature">
  ) => Promise<CustomPackSignatureBlock | string | null> | CustomPackSignatureBlock | string | null;
}

export interface TrustedCreatorRecord {
  display_name?: string;
  trusted_at?: string;
  note?: string;
  creator_anchor?: string;
  public_key?: string;
}

export interface TrustedListApiResponse {
  ok?: boolean;
  count?: number;
  trusted_creators?: Record<string, TrustedCreatorRecord>;
  tofu_pins?: Record<string, string>;
  creator_pins?: Record<string, string | { public_key?: string; creator_anchor?: string }>;
}

export interface MatchTempStageRequest {
  source: string;
  match_id: string;
  allow_untrusted?: boolean;
  allow_unsigned?: boolean;
  creator_id?: string;
  pack_id?: string;
  vault_invite?: string;
  no_vendor_check?: boolean;
}

export interface MatchTempPurgeRequest {
  match_id?: string;
  max_age_seconds?: number;
}

export interface StudioMatchApiAdapter {
  listTrusted?: () => Promise<TrustedListApiResponse>;
  addTrusted?: (req: {
    creator_id: string;
    display_name?: string;
    note?: string;
  }) => Promise<Record<string, unknown>>;
  stageMatchTemp?: (req: MatchTempStageRequest) => Promise<Record<string, unknown>>;
  purgeMatchTemp?: (opts?: MatchTempPurgeRequest) => Promise<Record<string, unknown>>;
  request?: <T = Record<string, unknown>>(
    method: string,
    path: string,
    body?: unknown
  ) => Promise<T>;
}

export interface CreatorPinRecord {
  publicKey?: string | null;
  creatorAnchor?: string;
}

export interface VerifyAndStageOptions {
  matchId?: string;
  allowUntrusted?: boolean;
  allowUnsigned?: boolean;
  allowKeyRotation?: boolean;
  tofuPins?: Record<string, string>;
  creatorPins?: Record<string, string | CreatorPinRecord>;
  duelHost?: WasmDuelHost;
  alwaysCallStageApi?: boolean;
}

export interface OpponentTrustPromptDescriptor {
  creatorId: string;
  creatorAnchor: string;
  creatorHandle: string;
  packId: string;
  packKey: string;
  packName: string;
  sourceUrl: string;
  publicKey: string;
  tofuStatus: string;
  cardCount: number;
  cardNames: string[];
  warnings: string[];
  message: string;
  manifest: CustomPackHandshakeManifest;
}

export interface VerifyAndStageResult {
  ok: boolean;
  staged: boolean;
  trustRequired: boolean;
  rejected: boolean;
  matchId: string;
  prompts: OpponentTrustPromptDescriptor[];
  prompt: OpponentTrustPromptDescriptor | null;
  stagedPackKeys: string[];
  stagedCards: CustomPackHandshakeCard[];
  stagedScripts: Array<{ name: string; content: string }>;
  warnings: string[];
  errors: string[];
}

export interface PurgeOpponentCardsResult {
  ok: boolean;
  purgedMatches: string[];
  count: number;
  raw: Record<string, unknown>;
}

// ============================================================================
// Helpers: Hex, Base64, Canonical JSON, Ed25519 WebCrypto Sign & Verify
// ============================================================================

const utf8Encoder = new TextEncoder();
const ED25519_PKCS8_PREFIX = new Uint8Array([
  0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06,
  0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20,
]);

export function isCustomPasscode(code: number): boolean {
  return (
    Number.isInteger(code) &&
    code >= CUSTOM_PASSCODE_MIN &&
    code <= CUSTOM_PASSCODE_MAX
  );
}

function normalizeId(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[\s./\\]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[_-]+|[_-]+$/g, "");
}

function bytesToHex(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    out += bytes[i]!.toString(16).padStart(2, "0");
  }
  return out;
}

function hexToBytes(hex: string, expectedLen?: number): Uint8Array | null {
  const cleaned = hex.trim().toLowerCase();
  if (!/^[0-9a-f]+$/.test(cleaned) || cleaned.length % 2 !== 0) {
    return null;
  }
  if (expectedLen !== undefined && cleaned.length !== expectedLen * 2) {
    return null;
  }
  const out = new Uint8Array(cleaned.length / 2);
  for (let i = 0; i < out.byteLength; i++) {
    out[i] = parseInt(cleaned.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

function toArrayBufferCopy(bytes: Uint8Array): ArrayBuffer {
  const buf = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buf).set(bytes);
  return buf;
}

function sortValueCanonical(val: unknown): unknown {
  if (Array.isArray(val)) {
    return val.map(sortValueCanonical);
  }
  if (val && typeof val === "object") {
    const rec = val as Record<string, unknown>;
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(rec).sort()) {
      if (rec[key] !== undefined) {
        sorted[key] = sortValueCanonical(rec[key]);
      }
    }
    return sorted;
  }
  return val;
}

export function canonicalManifestSigningPayload(
  manifest: CustomPackHandshakeManifest | Omit<CustomPackHandshakeManifest, "signature">
): Uint8Array {
  const clone: Record<string, unknown> = {};
  for (const key of Object.keys(manifest as Record<string, unknown>).sort()) {
    if (key === "signature") continue;
    const val = (manifest as Record<string, unknown>)[key];
    if (val !== undefined) {
      clone[key] = sortValueCanonical(val);
    }
  }
  return utf8Encoder.encode(JSON.stringify(clone));
}

function getSubtleCrypto(): SubtleCrypto | null {
  const subtle = globalThis.crypto?.subtle;
  return subtle ?? null;
}

/**
 * Sign a CustomPackHandshakeManifest using a WebCrypto Ed25519 CryptoKey or 32-byte seed.
 */
export async function signCustomPackManifest(
  manifest: Omit<CustomPackHandshakeManifest, "signature"> | CustomPackHandshakeManifest,
  privateKey: CryptoKey | Uint8Array,
  publicKeyHex?: string
): Promise<CustomPackHandshakeManifest> {
  const subtle = getSubtleCrypto();
  if (!subtle) {
    throw new Error("WebCrypto SubtleCrypto is unavailable for Ed25519 signing");
  }

  let signingKey: CryptoKey;
  let resolvedPubHex = (publicKeyHex ?? manifest.publicKey ?? "").trim().toLowerCase();

  if (privateKey instanceof Uint8Array) {
    if (privateKey.byteLength !== 32) {
      throw new Error("Ed25519 private seed must be exactly 32 bytes");
    }
    const pkcs8 = new Uint8Array(ED25519_PKCS8_PREFIX.byteLength + 32);
    pkcs8.set(ED25519_PKCS8_PREFIX, 0);
    pkcs8.set(privateKey, ED25519_PKCS8_PREFIX.byteLength);
    signingKey = await subtle.importKey("pkcs8", pkcs8, "Ed25519", true, ["sign"]);
    if (!resolvedPubHex) {
      const jwk = (await subtle.exportKey("jwk", signingKey)) as { x?: string };
      if (jwk.x) {
        const padded = jwk.x + "=".repeat((4 - (jwk.x.length % 4)) % 4);
        const std = padded.replace(/-/g, "+").replace(/_/g, "/");
        const raw = atob(std);
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        resolvedPubHex = bytesToHex(bytes);
      }
    }
  } else {
    signingKey = privateKey;
  }

  const unsignedManifest: CustomPackHandshakeManifest = {
    protocol: 1,
    packId: manifest.packId,
    ...(manifest.packKey ? { packKey: manifest.packKey } : {}),
    packName: manifest.packName,
    ...(manifest.packVersion ? { packVersion: manifest.packVersion } : {}),
    creatorId: manifest.creatorId,
    creatorAnchor: manifest.creatorAnchor,
    creatorHandle: manifest.creatorHandle,
    sourceUrl: manifest.sourceUrl,
    publicKey: resolvedPubHex,
    signature: null,
    ...(manifest.compatSha256 ? { compatSha256: manifest.compatSha256 } : {}),
    ...(manifest.vaultInvite ? { vaultInvite: manifest.vaultInvite } : {}),
    cards: manifest.cards,
    ...(manifest.scripts ? { scripts: manifest.scripts } : {}),
  };

  const payload = canonicalManifestSigningPayload(unsignedManifest);
  const shaBuf = await subtle.digest("SHA-256", toArrayBufferCopy(payload));
  const sigBuf = await subtle.sign("Ed25519", signingKey, toArrayBufferCopy(payload));

  const sigBlock: CustomPackSignatureBlock = {
    alg: "ed25519",
    public_key: resolvedPubHex,
    sig: bytesToHex(new Uint8Array(sigBuf)),
    signed_payload_sha256: bytesToHex(new Uint8Array(shaBuf)),
  };

  return {
    ...unsignedManifest,
    signature: sigBlock,
  };
}

export interface SignatureVerificationResult {
  ok: boolean;
  status: "verified" | "unsigned" | "invalid_signature";
  publicKey: string | null;
  reason?: string;
}

export async function verifyManifestSignature(
  manifest: CustomPackHandshakeManifest
): Promise<SignatureVerificationResult> {
  const sig = manifest.signature;
  if (sig === null || sig === undefined) {
    return { ok: true, status: "unsigned", publicKey: null };
  }

  let pubHex = "";
  let sigHex = "";
  let declaredSha: string | undefined;

  if (typeof sig === "string") {
    pubHex = (manifest.publicKey ?? "").trim().toLowerCase();
    sigHex = sig.trim().toLowerCase();
  } else if (typeof sig === "object") {
    if (sig.alg !== "ed25519") {
      return {
        ok: false,
        status: "invalid_signature",
        publicKey: null,
        reason: `Unsupported signature algorithm: ${String(sig.alg)}`,
      };
    }
    pubHex = String(sig.public_key ?? manifest.publicKey ?? "")
      .trim()
      .toLowerCase();
    sigHex = String(sig.sig ?? "").trim().toLowerCase();
    declaredSha =
      typeof sig.signed_payload_sha256 === "string"
        ? sig.signed_payload_sha256.trim().toLowerCase()
        : undefined;
  } else {
    return {
      ok: false,
      status: "invalid_signature",
      publicKey: null,
      reason: "Malformed signature block",
    };
  }

  const declaredPub = (manifest.publicKey ?? "").trim().toLowerCase();
  if (declaredPub && pubHex && declaredPub !== pubHex) {
    return {
      ok: false,
      status: "invalid_signature",
      publicKey: null,
      reason: "Manifest publicKey does not match signature.public_key",
    };
  }

  const pubBytes = hexToBytes(pubHex, 32);
  const sigBytes = hexToBytes(sigHex, 64);
  if (!pubBytes || !sigBytes) {
    return {
      ok: false,
      status: "invalid_signature",
      publicKey: null,
      reason: "Invalid Ed25519 public key or signature hex length",
    };
  }

  const subtle = getSubtleCrypto();
  if (!subtle) {
    return {
      ok: false,
      status: "invalid_signature",
      publicKey: null,
      reason: "WebCrypto SubtleCrypto is unavailable to verify Ed25519 signature",
    };
  }

  const payload = canonicalManifestSigningPayload(manifest);
  if (declaredSha !== undefined) {
    const actualSha = bytesToHex(
      new Uint8Array(await subtle.digest("SHA-256", toArrayBufferCopy(payload)))
    );
    if (actualSha !== declaredSha) {
      return {
        ok: false,
        status: "invalid_signature",
        publicKey: null,
        reason: "Signed payload SHA-256 digest mismatch",
      };
    }
  }

  try {
    const cryptoKey = await subtle.importKey(
      "raw",
      toArrayBufferCopy(pubBytes),
      "Ed25519",
      false,
      ["verify"]
    );
    const valid = await subtle.verify(
      "Ed25519",
      cryptoKey,
      toArrayBufferCopy(sigBytes),
      toArrayBufferCopy(payload)
    );
    if (!valid) {
      return {
        ok: false,
        status: "invalid_signature",
        publicKey: null,
        reason: "Ed25519 signature verification failed",
      };
    }
    return { ok: true, status: "verified", publicKey: pubHex };
  } catch (err) {
    return {
      ok: false,
      status: "invalid_signature",
      publicKey: null,
      reason: err instanceof Error ? err.message : "Ed25519 verify error",
    };
  }
}

// ============================================================================
// Control Message Helpers
// ============================================================================

export function createPackManifestMessage(
  manifests: CustomPackHandshakeManifest[],
  matchId?: string
): PackManifestControlMessage {
  return {
    type: "pack_manifest",
    ...(matchId ? { matchId } : {}),
    manifests,
  };
}

export function createPackTrustAckMessage(opts: {
  accepted: boolean;
  matchId?: string;
  trustedCreators?: string[];
  rejectedCreators?: string[];
  stagedPackKeys?: string[];
  reason?: string;
}): PackTrustAckControlMessage {
  return {
    type: "pack_trust_ack",
    ...opts,
  };
}

// ============================================================================
// Build Local Deck Manifests
// ============================================================================

function normalizePackEntries(
  input: WorkspaceOrPackDataInput
): WorkspaceOrPackDataEntry[] {
  if (!input) return [];
  if (Array.isArray(input)) {
    return input.filter((x): x is WorkspaceOrPackDataEntry => Boolean(x && typeof x === "object"));
  }
  const obj = input as Record<string, unknown>;
  if ("packs" in obj && obj.packs && typeof obj.packs === "object") {
    return normalizePackEntries(obj.packs as WorkspaceOrPackDataInput);
  }
  const looksLikeSinglePack =
    "cards" in obj ||
    "packId" in obj ||
    "pack_id" in obj ||
    "pack_key" in obj ||
    "packKey" in obj ||
    "subscription" in obj;
  if (looksLikeSinglePack) {
    return [input as WorkspaceOrPackDataEntry];
  }
  const out: WorkspaceOrPackDataEntry[] = [];
  for (const val of Object.values(obj)) {
    if (val && typeof val === "object") {
      out.push(val as WorkspaceOrPackDataEntry);
    }
  }
  return out;
}

function toHandshakeCard(
  raw: WorkspaceOrPackCardInput,
  packScripts?: Record<string, string>
): CustomPackHandshakeCard | null {
  const passcode = Number(raw.passcode ?? raw.code ?? 0);
  if (!Number.isInteger(passcode) || passcode <= 0) return null;
  const scriptName =
    raw.scriptName ?? raw.script_name ?? `c${passcode}.lua`;
  const luaSource =
    raw.luaSource ??
    raw.lua_source ??
    packScripts?.[scriptName] ??
    packScripts?.[`script/${scriptName}`];

  return {
    passcode,
    name: String(raw.name ?? `Card ${passcode}`),
    ...(raw.effectText ?? raw.effect_text
      ? { effectText: String(raw.effectText ?? raw.effect_text) }
      : {}),
    ...(raw.alias !== undefined ? { alias: Number(raw.alias) } : {}),
    ...(raw.setcode !== undefined ? { setcode: raw.setcode } : {}),
    type: Number(raw.type ?? 0),
    atk: Number(raw.atk ?? raw.attack ?? 0),
    def: Number(raw.def ?? raw.defense ?? 0),
    level: Number(raw.level ?? 0),
    ...(raw.lscale !== undefined ? { lscale: raw.lscale } : {}),
    ...(raw.rscale !== undefined ? { rscale: raw.rscale } : {}),
    race: raw.race ?? 0,
    attribute: Number(raw.attribute ?? 0),
    ...(Array.isArray(raw.strings) ? { strings: raw.strings.map(String) } : {}),
    ...(luaSource !== undefined ? { luaSource, scriptName } : {}),
    ...(raw.artUrl ?? raw.art_url ? { artUrl: raw.artUrl ?? raw.art_url } : {}),
  };
}

/**
 * Inspect custom cards used in the player's deck and build attributed/signed
 * `CustomPackHandshakeManifest` objects to share with the opponent over `roomTransport`.
 */
export async function buildLocalDeckManifests(
  deck: Pick<DeckList, "main" | "extra" | "side">,
  workspaceOrPackData: WorkspaceOrPackDataInput,
  options: BuildDeckManifestsOptions = {}
): Promise<CustomPackHandshakeManifest[]> {
  const usedPasscodes = new Set<number>();
  for (const code of deck.main ?? []) usedPasscodes.add(code >>> 0);
  for (const code of deck.extra ?? []) usedPasscodes.add(code >>> 0);
  if (options.includeSideDeck !== false) {
    for (const code of deck.side ?? []) usedPasscodes.add(code >>> 0);
  }

  const entries = normalizePackEntries(workspaceOrPackData);
  const manifests: CustomPackHandshakeManifest[] = [];

  for (const entry of entries) {
    const sub = entry.subscription;
    const meta = entry.metadata;
    const rawCards = entry.cards ?? [];
    if (!Array.isArray(rawCards) || rawCards.length === 0) continue;

    const matchedCards: CustomPackHandshakeCard[] = [];
    const matchedPasscodes = new Set<number>();
    const scripts: Record<string, string> = {};

    for (const rawCard of rawCards) {
      const code = Number(rawCard.passcode ?? rawCard.code ?? 0);
      if (!usedPasscodes.has(code)) continue;
      // Include if in custom passcode range OR explicitly part of a custom pack.
      const card = toHandshakeCard(rawCard, entry.scripts);
      if (!card) continue;
      if (!matchedPasscodes.has(card.passcode)) {
        matchedPasscodes.add(card.passcode);
        matchedCards.push(card);
        if (card.luaSource && card.scriptName) {
          scripts[card.scriptName] = card.luaSource;
        }
      }
    }

    if (matchedCards.length === 0) continue;

    // Also include any shared helper scripts from the pack if provided.
    if (entry.scripts) {
      for (const [scriptKey, scriptContent] of Object.entries(entry.scripts)) {
        const baseName = scriptKey.split("/").pop() ?? scriptKey;
        const isCardLua = /^c\d+\.lua$/i.test(baseName);
        if (!isCardLua || matchedPasscodes.has(Number(baseName.slice(1, -4)))) {
          scripts[baseName] = scriptContent;
        }
      }
    }

    const packKeyRaw = String(
      entry.packKey ??
        entry.pack_key ??
        sub?.pack_key ??
        ""
    ).trim();
    const [keyCreator, keyPack] = packKeyRaw.includes("/")
      ? packKeyRaw.split("/", 2)
      : ["", ""];

    const creatorId = String(
      entry.creatorId ??
        entry.creator_id ??
        sub?.creator_id ??
        meta?.creator_id ??
        options.creatorId ??
        (keyCreator || "local-draft")
    ).trim();

    const packId = String(
      entry.packId ??
        entry.pack_id ??
        sub?.pack_id ??
        meta?.pack_id ??
        (keyPack || "custom-pack")
    ).trim();

    const packName = String(
      entry.packName ??
        entry.pack_name ??
        entry.display_name ??
        sub?.display_name ??
        meta?.display_name ??
        packId
    ).trim();

    const creatorAnchor = String(
      entry.creatorAnchor ??
        entry.creator_anchor ??
        sub?.creator_anchor ??
        meta?.creator_anchor ??
        options.creatorAnchor ??
        ""
    ).trim();

    const creatorHandle = String(
      entry.creatorHandle ??
        entry.creator_handle ??
        sub?.creator_handle ??
        meta?.creator_handle ??
        options.creatorHandle ??
        ""
    ).trim();

    const sourceUrl = String(
      entry.sourceUrl ??
        entry.source_url ??
        entry.source ??
        sub?.source_url ??
        sub?.source ??
        meta?.source_url ??
        ""
    ).trim();

    const publicKey = String(
      entry.publicKey ??
        entry.public_key ??
        sub?.public_key ??
        meta?.public_key ??
        options.publicKey ??
        ""
    )
      .trim()
      .toLowerCase();

    const baseManifest: CustomPackHandshakeManifest = {
      protocol: HANDSHAKE_PROTOCOL_VERSION,
      packId,
      packKey: packKeyRaw || `${creatorId}/${packId}`,
      packName,
      ...(entry.packVersion ?? entry.pack_version ?? sub?.pack_version
        ? {
            packVersion: String(
              entry.packVersion ?? entry.pack_version ?? sub?.pack_version
            ),
          }
        : {}),
      creatorId,
      creatorAnchor,
      creatorHandle,
      sourceUrl,
      publicKey,
      signature: entry.signature ?? null,
      ...(entry.compatSha256 ?? entry.compat_sha256 ?? sub?.compat_sha256
        ? {
            compatSha256: String(
              entry.compatSha256 ?? entry.compat_sha256 ?? sub?.compat_sha256
            ),
          }
        : {}),
      ...(entry.vaultInvite ?? entry.vault_invite
        ? { vaultInvite: String(entry.vaultInvite ?? entry.vault_invite) }
        : {}),
      cards: matchedCards,
      ...(Object.keys(scripts).length > 0 ? { scripts } : {}),
    };

    if (options.signManifest) {
      const signedSig = await options.signManifest(baseManifest);
      baseManifest.signature = signedSig;
      if (
        signedSig &&
        typeof signedSig === "object" &&
        signedSig.public_key &&
        !baseManifest.publicKey
      ) {
        baseManifest.publicKey = signedSig.public_key.toLowerCase();
      }
    }

    manifests.push(baseManifest);
  }

  return manifests;
}

// ============================================================================
// Verify & Stage Opponent Manifests (TOFU + Trust Gate + Match-Temp API)
// ============================================================================

async function callListTrusted(
  adapter: StudioMatchApiAdapter
): Promise<TrustedListApiResponse | null> {
  if (typeof adapter.listTrusted === "function") {
    return adapter.listTrusted();
  }
  if (typeof adapter.request === "function") {
    return adapter.request<TrustedListApiResponse>("GET", "/api/trust");
  }
  return null;
}

async function callStageMatchTemp(
  adapter: StudioMatchApiAdapter,
  req: MatchTempStageRequest
): Promise<Record<string, unknown>> {
  if (typeof adapter.stageMatchTemp === "function") {
    return adapter.stageMatchTemp(req);
  }
  if (typeof adapter.request === "function") {
    return adapter.request<Record<string, unknown>>(
      "POST",
      "/api/match-temp/stage",
      req
    );
  }
  throw new Error(
    "studioApiAdapter must implement stageMatchTemp or request('/api/match-temp/stage')"
  );
}

async function callPurgeMatchTemp(
  adapter: StudioMatchApiAdapter,
  opts?: MatchTempPurgeRequest
): Promise<Record<string, unknown>> {
  if (typeof adapter.purgeMatchTemp === "function") {
    return adapter.purgeMatchTemp(opts);
  }
  if (typeof adapter.request === "function") {
    return adapter.request<Record<string, unknown>>(
      "POST",
      "/api/match-temp/purge",
      opts ?? {}
    );
  }
  throw new Error(
    "studioApiAdapter must implement purgeMatchTemp or request('/api/match-temp/purge')"
  );
}

function extractTrustOrSecurityError(err: unknown): {
  isTrustRequired: boolean;
  isSecurityError: boolean;
  details: Record<string, unknown>;
  message: string;
} {
  if (!err || typeof err !== "object") {
    return {
      isTrustRequired: false,
      isSecurityError: false,
      details: {},
      message: String(err),
    };
  }
  const rec = err as Record<string, unknown>;
  const details =
    rec.details && typeof rec.details === "object"
      ? (rec.details as Record<string, unknown>)
      : rec;
  const errCode = String(rec.error ?? details.error ?? "");
  const isTrustRequired =
    errCode === "trust_required" ||
    details.trustRequired === true ||
    rec.trustRequired === true;
  const isSecurityError = errCode === "security_error";
  const message =
    typeof rec.message === "string"
      ? rec.message
      : typeof details.message === "string"
        ? details.message
        : "Stage request failed";
  return { isTrustRequired, isSecurityError, details, message };
}

function parseCreatorPin(
  raw: string | CreatorPinRecord | { public_key?: string; creator_anchor?: string } | undefined
): { publicKey: string | null; creatorAnchor: string } {
  if (!raw) return { publicKey: null, creatorAnchor: "" };
  if (typeof raw === "string") {
    const cleaned = raw.trim().toLowerCase();
    return { publicKey: cleaned || null, creatorAnchor: "" };
  }
  const rec = raw as Record<string, unknown>;
  const rawPub = rec.publicKey ?? rec.public_key;
  const rawAnchor = rec.creatorAnchor ?? rec.creator_anchor;
  return {
    publicKey:
      typeof rawPub === "string" && rawPub.trim()
        ? rawPub.trim().toLowerCase()
        : null,
    creatorAnchor:
      typeof rawAnchor === "string" && rawAnchor.trim()
        ? rawAnchor.trim()
        : "",
  };
}

function evaluateCreatorAnchorTofu(
  manifest: CustomPackHandshakeManifest,
  sigResult: SignatureVerificationResult,
  tofuPins: Record<string, string>,
  creatorPins: Record<string, string | CreatorPinRecord | { public_key?: string; creator_anchor?: string }>,
  allowKeyRotation: boolean
): { ok: boolean; tofuStatus: string; warning?: string; error?: string } {
  const packKey = manifest.packKey || `${manifest.creatorId}/${manifest.packId}`;
  const pinnedPackKey = tofuPins[packKey]?.trim().toLowerCase() || null;

  if (sigResult.status === "unsigned") {
    if (pinnedPackKey) {
      return {
        ok: false,
        tofuStatus: "missing_signature_for_signed_pack",
        error: `Pack ${packKey} was previously signed with key ${pinnedPackKey.slice(0, 12)}..., but incoming manifest is unsigned.`,
      };
    }
    return {
      ok: true,
      tofuStatus: "unsigned",
      warning: `Pack '${manifest.packName}' is unsigned (local draft). Verify you know '${manifest.creatorId}' before running its Lua scripts.`,
    };
  }

  const sigPub = sigResult.publicKey!;
  const incomingAnchor = (manifest.creatorAnchor || "").trim();

  if (pinnedPackKey && pinnedPackKey !== sigPub) {
    const creatorPin = parseCreatorPin(creatorPins[manifest.creatorId]);
    if (
      creatorPin.creatorAnchor &&
      incomingAnchor &&
      creatorPin.creatorAnchor === incomingAnchor
    ) {
      if (allowKeyRotation) {
        return {
          ok: true,
          tofuStatus: "verified_key_rotated",
          warning: `Creator '${manifest.creatorId}' (${incomingAnchor}) rotated their Ed25519 key.`,
        };
      }
      return {
        ok: false,
        tofuStatus: "creator_key_rotation_required",
        error: `Ed25519 key changed for '${manifest.creatorId}' (${incomingAnchor}). Explicit key-rotation approval is required.`,
      };
    }
    return {
      ok: false,
      tofuStatus: "tofu_key_mismatch",
      error: `TOFU key mismatch for pack ${packKey}: expected ${pinnedPackKey.slice(0, 12)}..., got ${sigPub.slice(0, 12)}...`,
    };
  }

  let creatorPinMatched = false;
  if (manifest.creatorId in creatorPins) {
    const pin = parseCreatorPin(creatorPins[manifest.creatorId]);
    if (pin.publicKey) {
      if (pin.publicKey !== sigPub) {
        if (
          pin.creatorAnchor &&
          incomingAnchor &&
          pin.creatorAnchor === incomingAnchor
        ) {
          if (allowKeyRotation) {
            return {
              ok: true,
              tofuStatus: "verified_key_rotated",
              warning: `Creator '${manifest.creatorId}' (${incomingAnchor}) rotated their Ed25519 key.`,
            };
          }
          return {
            ok: false,
            tofuStatus: "creator_key_rotation_required",
            error: `Creator '${manifest.creatorId}' (${incomingAnchor}) presented a rotated Ed25519 key.`,
          };
        }
        return {
          ok: false,
          tofuStatus: "creator_key_mismatch",
          error: `Creator '${manifest.creatorId}' Ed25519 key does not match pinned creator key.`,
        };
      }
      creatorPinMatched = true;
    }
  } else if (incomingAnchor) {
    for (const [otherId, otherRaw] of Object.entries(creatorPins)) {
      if (otherId === manifest.creatorId) continue;
      const otherPin = parseCreatorPin(otherRaw);
      if (otherPin.creatorAnchor && otherPin.creatorAnchor === incomingAnchor) {
        if (!otherPin.publicKey || otherPin.publicKey === sigPub) {
          return {
            ok: true,
            tofuStatus: "verified_renamed",
            warning: `Creator handle changed from '${otherId}' to '${manifest.creatorId}', verified via creator anchor '${incomingAnchor}'.`,
          };
        }
        if (allowKeyRotation) {
          return {
            ok: true,
            tofuStatus: "verified_key_rotated",
            warning: `Creator '${manifest.creatorId}' (${incomingAnchor}) rotated their Ed25519 key.`,
          };
        }
        return {
          ok: false,
          tofuStatus: "creator_key_rotation_required",
          error: `Creator anchor '${incomingAnchor}' presented a rotated Ed25519 key.`,
        };
      }
    }
  }

  if (pinnedPackKey || creatorPinMatched) {
    return { ok: true, tofuStatus: "verified" };
  }

  return {
    ok: true,
    tofuStatus: "tofu_pinned_new",
    warning: `First time seeing Ed25519 key ${sigPub.slice(0, 12)}... for '${manifest.creatorId}' (TOFU).`,
  };
}

function isCreatorTrustedInMap(
  creatorId: string,
  creatorAnchor: string,
  trustedCreators: Record<string, TrustedCreatorRecord>
): boolean {
  if (creatorId in trustedCreators) return true;
  const norm = normalizeId(creatorId);
  if (norm && norm in trustedCreators) return true;
  if (creatorAnchor) {
    for (const entry of Object.values(trustedCreators)) {
      if (entry && entry.creator_anchor === creatorAnchor) {
        return true;
      }
    }
  }
  return false;
}

function toCardRegistrationInput(card: CustomPackHandshakeCard): CardRegistrationInput {
  const setcode =
    typeof card.setcode === "string"
      ? BigInt(card.setcode.startsWith("0x") ? card.setcode : `0x${card.setcode}`)
      : card.setcode;
  const race =
    typeof card.race === "string"
      ? BigInt(card.race.startsWith("0x") ? card.race : `0x${card.race}`)
      : card.race;
  return {
    passcode: card.passcode,
    alias: card.alias,
    setcode,
    type: card.type,
    atk: card.atk,
    def: card.def,
    level: card.level,
    lscale: card.lscale,
    rscale: card.rscale,
    race,
    attribute: card.attribute,
  };
}

/**
 * Register verified/approved temporary opponent cards & Lua scripts into `WasmDuelHost`.
 */
export function stageManifestsIntoWasmDuelHost(
  duelHost: WasmDuelHost,
  manifestsOrResult:
    | CustomPackHandshakeManifest[]
    | Pick<VerifyAndStageResult, "stagedCards" | "stagedScripts" | "trustRequired" | "rejected">
): { cardsRegistered: number; scriptsRegistered: number } {
  if (Array.isArray(manifestsOrResult)) {
    let cardsRegistered = 0;
    let scriptsRegistered = 0;
    for (const m of manifestsOrResult) {
      cardsRegistered += duelHost.registerCards(m.cards.map(toCardRegistrationInput));
      const scriptMap = new Map<string, string>();
      if (m.scripts) {
        for (const [name, content] of Object.entries(m.scripts)) {
          scriptMap.set(name, content);
        }
      }
      for (const card of m.cards) {
        if (card.luaSource) {
          const name = card.scriptName || `c${card.passcode}.lua`;
          if (!scriptMap.has(name)) {
            scriptMap.set(name, card.luaSource);
          }
        }
      }
      for (const [name, content] of scriptMap.entries()) {
        duelHost.registerScript(name, content);
        scriptsRegistered++;
      }
    }
    return { cardsRegistered, scriptsRegistered };
  }

  if (manifestsOrResult.trustRequired || manifestsOrResult.rejected) {
    throw new Error(
      "Cannot stage opponent cards into WasmDuelHost while trustRequired or rejected is true"
    );
  }
  const cardsRegistered = duelHost.registerCards(
    manifestsOrResult.stagedCards.map(toCardRegistrationInput)
  );
  const scriptsRegistered = duelHost.registerScripts(manifestsOrResult.stagedScripts);
  return { cardsRegistered, scriptsRegistered };
}

/**
 * Verify Ed25519 + creator-anchor TOFU on opponent pack manifests, check `/api/trust`,
 * and stage via `/api/match-temp/stage` (returning plain-language Trust Prompt descriptors
 * when `trustRequired: true` BEFORE staging opponent cards into `ocgcore.wasm`).
 */
export async function verifyAndStageOpponentManifests(
  manifests: CustomPackHandshakeManifest[],
  studioApiAdapter: StudioMatchApiAdapter,
  options: VerifyAndStageOptions = {}
): Promise<VerifyAndStageResult> {
  const matchId = (options.matchId ?? `match-${Date.now()}`).trim();
  const allowUntrusted = options.allowUntrusted ?? false;
  const allowUnsigned = options.allowUnsigned ?? true;
  const allowKeyRotation = options.allowKeyRotation ?? false;

  const trustResp = await callListTrusted(studioApiAdapter).catch(() => null);
  const trustedCreators = trustResp?.trusted_creators ?? {};
  const mergedTofuPins: Record<string, string> = {
    ...(trustResp?.tofu_pins ?? {}),
    ...(options.tofuPins ?? {}),
  };
  const mergedCreatorPins: Record<
    string,
    string | CreatorPinRecord | { public_key?: string; creator_anchor?: string }
  > = {
    ...(trustResp?.creator_pins ?? {}),
    ...(options.creatorPins ?? {}),
  };

  const prompts: OpponentTrustPromptDescriptor[] = [];
  const stagedPackKeys: string[] = [];
  const stagedCards: CustomPackHandshakeCard[] = [];
  const stagedScripts: Array<{ name: string; content: string }> = [];
  const seenScriptNames = new Set<string>();
  const allWarnings: string[] = [];
  const allErrors: string[] = [];
  let rejected = false;

  for (const manifest of manifests) {
    if (!manifest || manifest.protocol !== HANDSHAKE_PROTOCOL_VERSION) {
      rejected = true;
      allErrors.push(`Unsupported manifest protocol version: ${String(manifest?.protocol)}`);
      continue;
    }

    const packKey = manifest.packKey || `${manifest.creatorId}/${manifest.packId}`;
    const cardNames = manifest.cards.map((c) => c.name || `Card #${c.passcode}`);
    const warnings: string[] = [];

    // 1. Ed25519 Signature check
    const sigCheck = await verifyManifestSignature(manifest);
    if (!sigCheck.ok) {
      rejected = true;
      allErrors.push(
        `Rejected pack '${manifest.packName}' (${packKey}): ${sigCheck.reason ?? "invalid signature"}`
      );
      continue;
    }
    if (sigCheck.status === "unsigned" && !allowUnsigned) {
      rejected = true;
      allErrors.push(
        `Rejected unsigned pack '${manifest.packName}' (${packKey}): unsigned packs are disallowed.`
      );
      continue;
    }

    // 2. Creator-Anchor TOFU check
    const tofuCheck = evaluateCreatorAnchorTofu(
      manifest,
      sigCheck,
      mergedTofuPins,
      mergedCreatorPins,
      allowKeyRotation
    );
    if (!tofuCheck.ok) {
      rejected = true;
      allErrors.push(
        `Rejected pack '${manifest.packName}' (${packKey}): ${tofuCheck.error ?? tofuCheck.tofuStatus}`
      );
      continue;
    }
    if (tofuCheck.warning) {
      warnings.push(tofuCheck.warning);
    }

    const hasRemoteSource =
      Boolean(manifest.sourceUrl) && !manifest.sourceUrl.startsWith("local-draft://");
    let stageNeedsTrust = false;
    let stageTofuStatus = tofuCheck.tofuStatus;
    let stagePublicKey = sigCheck.publicKey ?? manifest.publicKey ?? "";

    // 3. Call /api/match-temp/stage when backed by a pack source URL (or explicitly forced)
    if (hasRemoteSource || options.alwaysCallStageApi) {
      try {
        const stageResp = await callStageMatchTemp(studioApiAdapter, {
          source: manifest.sourceUrl || `local-draft://${packKey}`,
          match_id: matchId,
          allow_untrusted: allowUntrusted,
          allow_unsigned: allowUnsigned,
          creator_id: manifest.creatorId,
          pack_id: manifest.packId,
          ...(manifest.vaultInvite ? { vault_invite: manifest.vaultInvite } : {}),
        });

        if (
          stageResp.trustRequired === true ||
          stageResp.error === "trust_required"
        ) {
          stageNeedsTrust = true;
          if (typeof stageResp.tofu_status === "string") {
            stageTofuStatus = stageResp.tofu_status;
          }
          if (typeof stageResp.public_key === "string") {
            stagePublicKey = stageResp.public_key;
          }
        } else if (stageResp.ok === false) {
          rejected = true;
          allErrors.push(
            String(stageResp.message ?? stageResp.error ?? `Failed to stage ${packKey}`)
          );
          continue;
        }
      } catch (err) {
        const parsedErr = extractTrustOrSecurityError(err);
        if (parsedErr.isTrustRequired) {
          stageNeedsTrust = true;
          if (typeof parsedErr.details.tofu_status === "string") {
            stageTofuStatus = parsedErr.details.tofu_status;
          }
          if (typeof parsedErr.details.public_key === "string") {
            stagePublicKey = parsedErr.details.public_key;
          }
        } else if (parsedErr.isSecurityError) {
          rejected = true;
          allErrors.push(parsedErr.message);
          continue;
        } else {
          throw err;
        }
      }
    } else {
      // Inline draft manifest: enforce /api/trust allowlist locally when !allowUntrusted
      const trusted = isCreatorTrustedInMap(
        manifest.creatorId,
        manifest.creatorAnchor,
        trustedCreators
      );
      if (!trusted && !allowUntrusted) {
        stageNeedsTrust = true;
      }
    }

    if (stageNeedsTrust && !allowUntrusted) {
      const anchorText = manifest.creatorAnchor
        ? ` (${manifest.creatorAnchor})`
        : "";
      warnings.unshift(
        `Creator '${manifest.creatorId}'${anchorText} is not in your trusted creators list yet.`
      );
      const message =
        `Opponent wants to use custom pack '${manifest.packName}' (${manifest.packId}) ` +
        `by '${manifest.creatorId}'${anchorText} containing ${cardNames.length} card(s): ` +
        `${cardNames.join(", ")}. Approve temporary staging for this duel?`;
      prompts.push({
        creatorId: manifest.creatorId,
        creatorAnchor: manifest.creatorAnchor,
        creatorHandle: manifest.creatorHandle,
        packId: manifest.packId,
        packKey,
        packName: manifest.packName,
        sourceUrl: manifest.sourceUrl,
        publicKey: stagePublicKey,
        tofuStatus: stageTofuStatus,
        cardCount: manifest.cards.length,
        cardNames,
        warnings,
        message,
        manifest,
      });
      allWarnings.push(...warnings);
      continue;
    }

    // Approved & verified: collect cards + scripts for ocgcore.wasm staging
    allWarnings.push(...warnings);
    stagedPackKeys.push(packKey);
    for (const card of manifest.cards) {
      stagedCards.push(card);
      if (card.luaSource) {
        const scriptName = card.scriptName || `c${card.passcode}.lua`;
        if (!seenScriptNames.has(scriptName)) {
          seenScriptNames.add(scriptName);
          stagedScripts.push({ name: scriptName, content: card.luaSource });
        }
      }
    }
    if (manifest.scripts) {
      for (const [name, content] of Object.entries(manifest.scripts)) {
        if (!seenScriptNames.has(name)) {
          seenScriptNames.add(name);
          stagedScripts.push({ name, content });
        }
      }
    }
  }

  const trustRequired = prompts.length > 0;
  const staged = !trustRequired && !rejected;

  if (staged && options.duelHost) {
    stageManifestsIntoWasmDuelHost(options.duelHost, {
      stagedCards,
      stagedScripts,
      trustRequired,
      rejected,
    });
  }

  return {
    ok: staged,
    staged,
    trustRequired,
    rejected,
    matchId,
    prompts,
    prompt: prompts[0] ?? null,
    stagedPackKeys,
    stagedCards,
    stagedScripts,
    warnings: allWarnings,
    errors: allErrors,
  };
}

/**
 * Convenience helper after the user approves a Trust Prompt: optionally persists creator trust
 * via `POST /api/trust` and re-runs `verifyAndStageOpponentManifests` (staging into `duelHost`).
 */
export async function approveOpponentTrustAndStage(
  manifests: CustomPackHandshakeManifest[],
  studioApiAdapter: StudioMatchApiAdapter,
  options: VerifyAndStageOptions & {
    rememberCreators?: boolean;
    prompts?: OpponentTrustPromptDescriptor[];
  } = {}
): Promise<VerifyAndStageResult> {
  if (options.rememberCreators) {
    const targets = options.prompts ?? manifests.map((m) => ({
      creatorId: m.creatorId,
      creatorAnchor: m.creatorAnchor,
      creatorHandle: m.creatorHandle,
    }));
    const seen = new Set<string>();
    for (const target of targets) {
      if (!target.creatorId || seen.has(target.creatorId)) continue;
      seen.add(target.creatorId);
      const req = {
        creator_id: target.creatorId,
        display_name: target.creatorHandle || target.creatorId,
        note: target.creatorAnchor ? `Anchor: ${target.creatorAnchor}` : "Trusted in cross-play duel",
      };
      if (typeof studioApiAdapter.addTrusted === "function") {
        await studioApiAdapter.addTrusted(req);
      } else if (typeof studioApiAdapter.request === "function") {
        await studioApiAdapter.request("POST", "/api/trust", req);
      }
    }
  }

  return verifyAndStageOpponentManifests(manifests, studioApiAdapter, {
    ...options,
    allowUntrusted: options.rememberCreators ? options.allowUntrusted ?? false : true,
  });
}

/**
 * Post-duel cleanup: purge temporary match-staged opponent cards via `/api/match-temp/purge`.
 */
export async function purgeTemporaryOpponentCards(
  studioApiAdapter: StudioMatchApiAdapter,
  options: { matchId?: string; maxAgeSeconds?: number } = {}
): Promise<PurgeOpponentCardsResult> {
  const req: MatchTempPurgeRequest = {};
  if (options.matchId !== undefined) req.match_id = options.matchId;
  if (options.maxAgeSeconds !== undefined) req.max_age_seconds = options.maxAgeSeconds;

  const raw = await callPurgeMatchTemp(studioApiAdapter, req);
  const purgedMatches = Array.isArray(raw.purged_matches)
    ? raw.purged_matches.map(String)
    : [];
  const count =
    typeof raw.count === "number" ? raw.count : purgedMatches.length;

  return {
    ok: raw.ok !== false,
    purgedMatches,
    count,
    raw,
  };
}
