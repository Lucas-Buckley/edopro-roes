import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

import {
  CTOS_CREATE_GAME,
  CTOS_HAND_RESULT,
  CTOS_HS_READY,
  CTOS_HS_START,
  CTOS_JOIN_GAME,
  CTOS_PLAYER_INFO,
  CTOS_RESPONSE,
  CTOS_SURRENDER,
  CTOS_TP_RESULT,
  CTOS_UPDATE_DECK,
  DUEL_STAGE_DUELING,
  DUEL_STAGE_END,
  DUEL_STAGE_FINGER,
  DUEL_STAGE_FIRSTGO,
  PLAYERCHANGE_READY,
  STOC_CREATE_GAME,
  STOC_DUEL_END,
  STOC_DUEL_START,
  STOC_GAME_MSG,
  STOC_HS_PLAYER_CHANGE,
  STOC_HS_PLAYER_ENTER,
  STOC_JOIN_GAME,
  STOC_SELECT_HAND,
  STOC_SELECT_TP,
  STOC_TYPE_CHANGE,
  createDefaultHostInfo,
  encodeCtosCreateGame,
  encodeCtosHandResult,
  encodeCtosHsReady,
  encodeCtosHsStart,
  encodeCtosJoinGame,
  encodeCtosPlayerInfo,
  encodeCtosResponse,
  encodeCtosSurrender,
  encodeCtosTpResult,
  encodeCtosUpdateDeck,
  decodeStocPacket,
} from "../edoproProtocol.ts";
import {
  DUEL_MODE_MR5,
  MSG_SELECT_CARD,
  MSG_SELECT_CHAIN,
  MSG_SELECT_EFFECTYN,
  MSG_SELECT_IDLECMD,
  MSG_SELECT_OPTION,
  MSG_SELECT_PLACE,
  MSG_SELECT_POSITION,
  POS_FACEUP_ATTACK,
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
  reduceDuelBoardState,
} from "../ocgMessages.ts";
import { WasmDuelHost } from "../wasmDuelHost.ts";
import {
  BridgeWasmRoomHost,
  CrossPlayRoomClient,
  ROOM_CODE_PREFIX,
  parseRoomInviteInput,
} from "../roomTransport.ts";
import {
  approveOpponentTrustAndStage,
  buildLocalDeckManifests,
  createPackManifestMessage,
  createPackTrustAckMessage,
  purgeTemporaryOpponentCards,
  signCustomPackManifest,
  verifyAndStageOpponentManifests,
} from "../matchPackHandshake.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../../..");
const WASM_MJS_PATH = path.join(REPO_ROOT, "studio/web/public/runtime/ocgcore.mjs");
const LUA_CORE_ZIP_PATH = path.join(REPO_ROOT, "studio/web/public/assets/official/lua-core.zip");
const ROES_MANIFEST_PATH = path.join(REPO_ROOT, "roes/data/roes_manifest.json");
const ROES_SCRIPTS_DIR = path.join(REPO_ROOT, "roes/scripts");

function toBase64Url(buf) {
  return Buffer.from(buf)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

// ============================================================================
// In-Memory Mock RoomRelayDO (matching studio/web_edge/src/index.mjs)
// ============================================================================

class MockWebSocket {
  constructor(onSend, onClose) {
    this.readyState = 0; // CONNECTING
    this.binaryType = "arraybuffer";
    this._onSend = onSend;
    this._onClose = onClose;
    this._listeners = new Map();
  }

  addEventListener(type, fn) {
    if (!this._listeners.has(type)) {
      this._listeners.set(type, new Set());
    }
    this._listeners.get(type).add(fn);
  }

  removeEventListener(type, fn) {
    this._listeners.get(type)?.delete(fn);
  }

  _emit(type, event) {
    for (const fn of this._listeners.get(type) ?? []) {
      fn(event);
    }
    const prop = this[`on${type}`];
    if (typeof prop === "function") {
      prop(event);
    }
  }

  _open() {
    this.readyState = 1;
    this._emit("open", {});
  }

  _receive(data) {
    if (this.readyState !== 1) return;
    this._emit("message", { data });
  }

  send(data) {
    if (this.readyState !== 1) {
      throw new Error("MockWebSocket is not open");
    }
    this._onSend(data);
  }

  close(code = 1000, reason = "") {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this._onClose(code, reason);
    this._emit("close", { code, reason });
  }
}

class MockRoomRelay {
  constructor(options = {}) {
    this.rooms = new Map();
    this.nextGuestSeq = new Map();
    this.fragmentSize = options.fragmentSize ?? 0; // 0 = whole frames, >0 = split binary frames into N-byte chunks
    this.coalesceNext = false;
    this._pendingCoalesce = new Map();
  }

  createWebSocketFactory() {
    return (rawUrl) => {
      const url = new URL(rawUrl);
      const match = url.pathname.match(/\/room\/([^/]+)\/ws$/);
      assert.ok(match, `Invalid relay WS URL: ${rawUrl}`);
      const roomId = match[1];
      const role = url.searchParams.get("role");
      assert.ok(role === "host" || role === "guest", `Invalid role: ${role}`);

      if (!this.rooms.has(roomId)) {
        this.rooms.set(roomId, new Map());
      }
      const roomPeers = this.rooms.get(roomId);

      if (role === "host" && roomPeers.has("host")) {
        throw new Error("409 host_already_connected");
      }
      if (roomPeers.size >= 6) {
        throw new Error("409 room_full");
      }

      const peerId =
        role === "host"
          ? "host"
          : `guest-${(this.nextGuestSeq.get(roomId) ?? 0) + 1}`;
      if (role === "guest") {
        this.nextGuestSeq.set(roomId, (this.nextGuestSeq.get(roomId) ?? 0) + 1);
      }

      const peerRecord = { roomId, role, peerId, ws: null };
      const ws = new MockWebSocket(
        (data) => this._handlePeerSend(peerRecord, data),
        () => this._handlePeerDisconnect(peerRecord)
      );
      peerRecord.ws = ws;
      roomPeers.set(peerId, peerRecord);

      queueMicrotask(() => {
        ws._open();
        const peersList = Array.from(roomPeers.keys());
        const hostConnected = roomPeers.has("host");
        ws._receive(
          JSON.stringify({
            type: "room_welcome",
            role,
            peerId,
            roomId,
            hostConnected,
            peers: peersList,
          })
        );
        for (const other of roomPeers.values()) {
          if (other.peerId === peerId) continue;
          other.ws._receive(
            JSON.stringify({
              type: "peer_joined",
              fromRole: "server",
              role,
              peerId,
              hostConnected,
              peers: peersList,
            })
          );
        }
      });

      return ws;
    };
  }

  _deliverBinary(targetWs, bytes) {
    const buf = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    if (this.fragmentSize > 0 && buf.byteLength > this.fragmentSize) {
      for (let i = 0; i < buf.byteLength; i += this.fragmentSize) {
        const slice = buf.slice(i, Math.min(buf.byteLength, i + this.fragmentSize));
        targetWs._receive(slice.buffer);
      }
      return;
    }
    targetWs._receive(buf.slice().buffer);
  }

  _handlePeerSend(sender, data) {
    const roomPeers = this.rooms.get(sender.roomId);
    if (!roomPeers) return;

    if (typeof data !== "string") {
      if (sender.role === "guest") {
        const host = roomPeers.get("host");
        if (host) this._deliverBinary(host.ws, data);
      } else {
        for (const peer of roomPeers.values()) {
          if (peer.role === "guest") {
            this._deliverBinary(peer.ws, data);
          }
        }
      }
      return;
    }

    const msg = JSON.parse(data);
    if (msg.type === "ping") {
      sender.ws._receive(JSON.stringify({ type: "pong", ts: Date.now() }));
      return;
    }

    const stamped = {
      ...msg,
      fromRole: sender.role,
      peerId: sender.peerId,
    };

    if (typeof msg.targetPeerId === "string" && msg.targetPeerId) {
      const target = roomPeers.get(msg.targetPeerId);
      if (target && target.peerId !== sender.peerId) {
        target.ws._receive(JSON.stringify(stamped));
      }
      return;
    }

    if (sender.role === "guest") {
      const host = roomPeers.get("host");
      if (host) host.ws._receive(JSON.stringify(stamped));
    } else {
      for (const peer of roomPeers.values()) {
        if (peer.role === "guest") {
          peer.ws._receive(JSON.stringify(stamped));
        }
      }
    }
  }

  _handlePeerDisconnect(peer) {
    const roomPeers = this.rooms.get(peer.roomId);
    if (!roomPeers || !roomPeers.has(peer.peerId)) return;
    roomPeers.delete(peer.peerId);
    const peersList = Array.from(roomPeers.keys());
    const hostConnected = roomPeers.has("host");
    const notice = JSON.stringify({
      type: "peer_left",
      fromRole: "server",
      role: peer.role,
      peerId: peer.peerId,
      hostConnected,
      peers: peersList,
    });
    for (const other of roomPeers.values()) {
      other.ws._receive(notice);
    }
  }
}

// ============================================================================
// In-Memory Mock RTCPeerConnection + RTCDataChannel Pair
// ============================================================================

function createMockRtcHarness({ shouldFailIce = false } = {}) {
  const endpoints = new Map();
  let nextId = 1;

  class MockDataChannel {
    constructor(label) {
      this.label = label;
      this.readyState = "connecting";
      this.binaryType = "arraybuffer";
      this._peer = null;
      this._listeners = new Map();
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    _emit(type, ev = {}) {
      for (const fn of this._listeners.get(type) ?? []) fn(ev);
      const prop = this[`on${type}`];
      if (typeof prop === "function") prop(ev);
    }
    _openWith(peerChannel) {
      this._peer = peerChannel;
      this.readyState = "open";
      this._emit("open", {});
    }
    send(data) {
      if (this.readyState !== "open" || !this._peer || this._peer.readyState !== "open") {
        throw new Error("MockDataChannel is not open");
      }
      const bytes =
        data instanceof Uint8Array
          ? data.slice()
          : data instanceof ArrayBuffer
            ? new Uint8Array(data).slice()
            : data;
      queueMicrotask(() => {
        this._peer._emit("message", {
          data: bytes instanceof Uint8Array ? bytes.buffer : bytes,
        });
      });
    }
    close() {
      if (this.readyState === "closed") return;
      this.readyState = "closed";
      this._emit("close", {});
      if (this._peer && this._peer.readyState !== "closed") {
        const peer = this._peer;
        this._peer = null;
        queueMicrotask(() => peer.close());
      }
    }
  }

  class MockPeerConnection {
    constructor() {
      this.id = `pc-${nextId++}`;
      this.connectionState = "new";
      this.iceConnectionState = "new";
      this._listeners = new Map();
      this._localChannel = null;
      this._remoteId = null;
      endpoints.set(this.id, this);
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    _emit(type, ev = {}) {
      for (const fn of this._listeners.get(type) ?? []) fn(ev);
      const prop = this[`on${type}`];
      if (typeof prop === "function") prop(ev);
    }
    createDataChannel(label) {
      const dc = new MockDataChannel(label);
      this._localChannel = dc;
      return dc;
    }
    async createOffer() {
      return { type: "offer", sdp: `mock-offer:${this.id}` };
    }
    async createAnswer() {
      return { type: "answer", sdp: `mock-answer:${this.id}` };
    }
    async setLocalDescription(desc) {
      this.localDescription = desc;
      queueMicrotask(() => {
        if (shouldFailIce) {
          this.iceConnectionState = "failed";
          this.connectionState = "failed";
          this._emit("iceconnectionstatechange", {});
          return;
        }
        this._emit("icecandidate", {
          candidate: { candidate: `candidate:${this.id}`, sdpMid: "0", sdpMLineIndex: 0 },
        });
      });
    }
    async setRemoteDescription(desc) {
      this.remoteDescription = desc;
      const [, remoteId] = String(desc.sdp).split(":");
      this._remoteId = remoteId;
      if (desc.type === "answer" && !shouldFailIce) {
        const remotePc = endpoints.get(remoteId);
        if (remotePc && this._localChannel) {
          const guestDc = new MockDataChannel(this._localChannel.label);
          remotePc._localChannel = guestDc;
          queueMicrotask(() => {
            remotePc._emit("datachannel", { channel: guestDc });
            this._localChannel._openWith(guestDc);
            guestDc._openWith(this._localChannel);
          });
        }
      }
    }
    async addIceCandidate() {
      // Accepted cleanly
    }
    close() {
      this.connectionState = "closed";
      this.iceConnectionState = "closed";
      if (this._localChannel) {
        this._localChannel.close();
      }
    }
  }

  return () => new MockPeerConnection();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, timeoutMs = 4000, label = "condition") {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = predicate();
    if (val) return val;
    await sleep(5);
  }
  throw new Error(`Timed out waiting for ${label}`);
}

// ============================================================================
// Tests
// ============================================================================

test("parseRoomInviteInput parses uncompressed & zlib-compressed EDOPRO-ROOM- codes, ?room= URLs, and /room/<id> URLs", () => {
  // 1. Exact room_host.py compact wire format, zlib-compressed (long enough for dynamic Huffman too)
  const wirePayload = {
    v: 1,
    h: "203.0.113.42",
    p: 7911,
    n: "Lucas Custom Arena",
    pw: "roes-secret",
    cid: "lucas-buckley",
    dn: "Lucas",
    th: "p2p_iroh",
    rp: [
      [
        "lucas-buckley/roes",
        "https://github.com/Lucas-Buckley/edopro-roes/releases/download/v1.0.0/pack.json",
        "a".repeat(64),
        "b".repeat(64),
      ],
      [
        "alice/sky-pack",
        "https://github.com/alice/sky-pack/releases/download/v2.0.0/pack.json",
        "c".repeat(64),
        "d".repeat(64),
      ],
    ],
    pt: "iroh-ticket-xyz123",
    wr: ["https://relay.edopro.workers.dev/", "room_alpha_99"],
  };
  const compressedCode = `${ROOM_CODE_PREFIX}${toBase64Url(
    zlib.deflateSync(Buffer.from(JSON.stringify(wirePayload), "utf8"), { level: 9 })
  )}`;

  const parsedCompressed = parseRoomInviteInput(compressedCode);
  assert.equal(parsedCompressed.roomId, "room_alpha_99");
  assert.equal(parsedCompressed.relayUrl, "https://relay.edopro.workers.dev");
  assert.equal(
    parsedCompressed.webSocketUrl,
    "wss://relay.edopro.workers.dev/room/room_alpha_99/ws?role=guest"
  );
  assert.equal(parsedCompressed.p2pTicket, "iroh-ticket-xyz123");
  assert.equal(parsedCompressed.host, "203.0.113.42");
  assert.equal(parsedCompressed.port, 7911);
  assert.equal(parsedCompressed.raw, compressedCode);
  assert.equal(parsedCompressed.roomName, "Lucas Custom Arena");
  assert.equal(parsedCompressed.roomPassword, "roes-secret");
  assert.equal(parsedCompressed.requiredPacks.length, 2);

  // 2. Uncompressed EDOPRO-ROOM- base64url JSON
  const uncompressedJson = {
    roomId: "room_plain_1",
    relayUrl: "http://127.0.0.1:8787",
    host: "127.0.0.1",
    port: 7912,
    p2pTicket: "ticket-plain",
  };
  const uncompressedCode = `${ROOM_CODE_PREFIX}${toBase64Url(
    Buffer.from(JSON.stringify(uncompressedJson), "utf8")
  )}`;
  const parsedUncompressed = parseRoomInviteInput(uncompressedCode);
  assert.equal(parsedUncompressed.roomId, "room_plain_1");
  assert.equal(parsedUncompressed.relayUrl, "http://127.0.0.1:8787");
  assert.equal(
    parsedUncompressed.webSocketUrl,
    "ws://127.0.0.1:8787/room/room_plain_1/ws?role=guest"
  );
  assert.equal(parsedUncompressed.p2pTicket, "ticket-plain");
  assert.equal(parsedUncompressed.host, "127.0.0.1");
  assert.equal(parsedUncompressed.port, 7912);

  // 3. URL with ?room=EDOPRO-ROOM-...
  const inviteUrl = `https://studio.edopro.app/play?room=${encodeURIComponent(compressedCode)}`;
  const parsedInviteUrl = parseRoomInviteInput(inviteUrl);
  assert.equal(parsedInviteUrl.roomId, "room_alpha_99");
  assert.equal(parsedInviteUrl.relayUrl, "https://relay.edopro.workers.dev");
  assert.equal(parsedInviteUrl.p2pTicket, "iroh-ticket-xyz123");
  assert.equal(parsedInviteUrl.raw, inviteUrl);

  // 4. URL with ?room=<roomId>&relay=<relayUrl>
  const queryUrl = "https://studio.edopro.app/?room=test_room_42&relay=https%3A%2F%2Fedge.example.com%2Fbase";
  const parsedQueryUrl = parseRoomInviteInput(queryUrl);
  assert.equal(parsedQueryUrl.roomId, "test_room_42");
  assert.equal(parsedQueryUrl.relayUrl, "https://edge.example.com/base");
  assert.equal(
    parsedQueryUrl.webSocketUrl,
    "wss://edge.example.com/base/room/test_room_42/ws?role=guest"
  );

  // 5. <relayUrl>/room/<roomId> URL (and /ws variant)
  const relayRoomUrl = "https://edge.example.com/v1/room/duel_room_77";
  const parsedRelayUrl = parseRoomInviteInput(relayRoomUrl);
  assert.equal(parsedRelayUrl.roomId, "duel_room_77");
  assert.equal(parsedRelayUrl.relayUrl, "https://edge.example.com/v1");
  assert.equal(
    parsedRelayUrl.webSocketUrl,
    "wss://edge.example.com/v1/room/duel_room_77/ws?role=guest"
  );
  assert.equal(parsedRelayUrl.p2pTicket, null);

  const parsedWsUrl = parseRoomInviteInput("wss://edge.example.com/room/duel_room_77/ws?role=guest");
  assert.equal(parsedWsUrl.roomId, "duel_room_77");
  assert.equal(parsedWsUrl.relayUrl, "wss://edge.example.com");

  assert.throws(() => parseRoomInviteInput(""));
  assert.throws(() => parseRoomInviteInput("EDOPRO-ROOM-!!!invalid!!!"));
});

test("CrossPlayRoomClient handles fragmented binary packets, WebRTC DataChannel upgrade, and automatic WSS fallback", async () => {
  // Part A: Fragmented binary framing (5-byte chunk splits on relay) + WebRTC upgrade + close fallback
  const relay = new MockRoomRelay({ fragmentSize: 5 });
  const rtcFactory = createMockRtcHarness({ shouldFailIce: false });
  const wsFactory = relay.createWebSocketFactory();

  const hostPackets = [];
  const guestPackets = [];

  const hostClient = new CrossPlayRoomClient({
    role: "host",
    relayUrl: "https://relay.example.com",
    roomId: "rtc_room_1",
    webSocketFactory: wsFactory,
    enableWebRtcUpgrade: true,
    rtcPeerConnectionFactory: rtcFactory,
    rtcUpgradeTimeoutMs: 1000,
    onPacket: (pkt, meta) => hostPackets.push({ ...pkt, transport: meta.transport }),
  });

  const guestClient = new CrossPlayRoomClient({
    role: "guest",
    relayUrl: "https://relay.example.com",
    roomId: "rtc_room_1",
    webSocketFactory: wsFactory,
    enableWebRtcUpgrade: true,
    rtcPeerConnectionFactory: rtcFactory,
    rtcUpgradeTimeoutMs: 1000,
    onPacket: (pkt, meta) => guestPackets.push({ ...pkt, transport: meta.transport }),
  });

  await Promise.all([hostClient.connect(), guestClient.connect()]);
  await Promise.all([hostClient.waitForWelcome(), guestClient.waitForWelcome()]);

  // Send over fragmented WSS before or right as WebRTC completes
  guestClient.sendBinary(encodeCtosPlayerInfo("WebGuest"));
  await waitFor(() => hostPackets.length >= 1, 2000, "fragmented CTOS_PLAYER_INFO");
  assert.equal(hostPackets[0].proto, CTOS_PLAYER_INFO);
  assert.equal(hostPackets[0].payload.byteLength, 40);

  // Wait for both peers to upgrade to WebRTC DataChannel
  await waitFor(
    () =>
      hostClient.getActiveTransport() === "webrtc" &&
      guestClient.getActiveTransport() === "webrtc",
    2000,
    "WebRTC DataChannel upgrade"
  );

  // Packets now flow over WebRTC DataChannel
  guestClient.sendBinary(encodeCtosJoinGame({ gameId: 7, pass: "" }));
  await waitFor(() => hostPackets.length >= 2, 2000, "WebRTC CTOS_JOIN_GAME");
  assert.equal(hostPackets[1].proto, CTOS_JOIN_GAME);
  assert.equal(hostPackets[1].transport, "webrtc");

  // Simulate DataChannel dropping -> automatic fallback to WSS with zero lost packets
  hostClient.dc.close();
  await waitFor(
    () =>
      hostClient.getActiveTransport() === "ws" &&
      guestClient.getActiveTransport() === "ws",
    2000,
    "WSS fallback after DataChannel close"
  );

  guestClient.sendBinary(encodeCtosHsReady());
  await waitFor(() => hostPackets.length >= 3, 2000, "WSS CTOS_HS_READY after fallback");
  assert.equal(hostPackets[2].proto, CTOS_HS_READY);
  assert.equal(hostPackets[2].transport, "ws");

  hostClient.close();
  guestClient.close();

  // Part B: Blocked STUN/ICE failure automatically keeps WSS relay without dropping packets
  const relay2 = new MockRoomRelay({ fragmentSize: 3 });
  const failingRtcFactory = createMockRtcHarness({ shouldFailIce: true });
  const wsFactory2 = relay2.createWebSocketFactory();
  const host2Packets = [];

  const host2 = new CrossPlayRoomClient({
    role: "host",
    relayUrl: "https://relay.example.com",
    roomId: "rtc_room_blocked",
    webSocketFactory: wsFactory2,
    enableWebRtcUpgrade: true,
    rtcPeerConnectionFactory: failingRtcFactory,
    rtcUpgradeTimeoutMs: 100,
    onPacket: (pkt, meta) => host2Packets.push({ ...pkt, transport: meta.transport }),
  });
  const guest2 = new CrossPlayRoomClient({
    role: "guest",
    relayUrl: "https://relay.example.com",
    roomId: "rtc_room_blocked",
    webSocketFactory: wsFactory2,
    enableWebRtcUpgrade: true,
    rtcPeerConnectionFactory: failingRtcFactory,
    rtcUpgradeTimeoutMs: 100,
  });

  await Promise.all([host2.connect(), guest2.connect()]);
  await waitFor(
    () => host2.getStats().rtcState === "fallback",
    2000,
    "ICE failure fallback state"
  );
  assert.equal(host2.getActiveTransport(), "ws");
  guest2.sendBinary(encodeCtosPlayerInfo("FallbackPlayer"));
  await waitFor(() => host2Packets.length === 1, 2000, "WSS packet after ICE failure");
  assert.equal(host2Packets[0].transport, "ws");

  host2.close();
  guest2.close();
});

test("BridgeWasmRoomHost <-> CrossPlayRoomClient lobby, custom pack handshake (untrusted prompt + approve), live ocgcore.wasm duel, and post-duel purge", async () => {
  assert.ok(fs.existsSync(WASM_MJS_PATH), `Missing ${WASM_MJS_PATH}`);
  assert.ok(fs.existsSync(LUA_CORE_ZIP_PATH), `Missing ${LUA_CORE_ZIP_PATH}`);

  // 1. Boot WasmDuelHost with official cards ONLY (no custom ROES cards staged yet!)
  const wasmHost = await WasmDuelHost.create({
    wasmUrl: new URL(WASM_MJS_PATH, "file:///").href,
    seed: 0x111111222222n,
    strictVersionCheck: false,
  });

  const roesManifest = JSON.parse(fs.readFileSync(ROES_MANIFEST_PATH, "utf8"));
  const guestScripts = {};
  for (const entry of fs.readdirSync(ROES_SCRIPTS_DIR, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".lua")) {
      guestScripts[entry.name] = fs.readFileSync(
        path.join(ROES_SCRIPTS_DIR, entry.name),
        "utf8"
      );
    }
  }

  try {
    await wasmHost.registerLuaCoreZip(fs.readFileSync(LUA_CORE_ZIP_PATH));
    wasmHost.registerCards([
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

    // 2. Wire MockRoomRelay (with 7-byte transport fragmentation) + Host/Guest CrossPlayRoomClients
    const relay = new MockRoomRelay({ fragmentSize: 7 });
    const wsFactory = relay.createWebSocketFactory();

    const hostRoomClient = new CrossPlayRoomClient({
      role: "host",
      relayUrl: "https://relay.edopro.workers.dev",
      roomId: "crossplay_roes_01",
      webSocketFactory: wsFactory,
    });

    const guestPackets = [];
    const guestControls = [];
    let guestBoard = createInitialDuelBoardState(1);
    const guestClient = new CrossPlayRoomClient({
      role: "guest",
      relayUrl: "https://relay.edopro.workers.dev",
      roomId: "crossplay_roes_01",
      webSocketFactory: wsFactory,
      onPacket: (pkt) => {
        const decoded = decodeStocPacket(pkt.proto, pkt.payload);
        guestPackets.push(decoded);
        if (decoded.proto === STOC_GAME_MSG) {
          guestBoard = reduceDuelBoardState(guestBoard, parseOcgMessage(decoded.data), 1);
        }
      },
      onControlMessage: (msg) => {
        guestControls.push(msg);
      },
    });

    const hostPackets = [];
    const hostControls = [];
    let hostBoard = createInitialDuelBoardState(0);

    const bridge = new BridgeWasmRoomHost({
      duelHost: wasmHost,
      roomClient: hostRoomClient,
      localPeerId: "local-host",
      remotePeerId: "remote-guest",
      onLocalPacket: (pkt) => {
        const decoded = decodeStocPacket(pkt.proto, pkt.payload);
        hostPackets.push(decoded);
        if (decoded.proto === STOC_GAME_MSG) {
          hostBoard = reduceDuelBoardState(hostBoard, parseOcgMessage(decoded.data), 0);
        }
      },
      onControlMessage: (msg) => {
        hostControls.push(msg);
      },
    });

    await Promise.all([hostRoomClient.connect(), guestClient.connect()]);
    await Promise.all([hostRoomClient.waitForWelcome(), guestClient.waitForWelcome()]);

    // 3. Host creates lobby & Guest joins via CTOS_JOIN_GAME -> STOC_JOIN_GAME
    bridge.sendLocalPacket(encodeCtosPlayerInfo("BrowserHost"));
    bridge.sendLocalPacket(
      encodeCtosCreateGame({
        info: createDefaultHostInfo({
          noCheckDeckContent: true,
          noShuffleDeck: true,
          startLp: 8000,
          startHand: 4,
          drawCount: 1,
          duelFlagLow: DUEL_MODE_MR5,
        }),
        name: "CrossPlay ROES Room",
        pass: "secret",
        notes: "Wave 7.2+7.3 E2E",
      })
    );
    assert.ok(hostPackets.some((p) => p.proto === STOC_CREATE_GAME));

    guestClient.sendBinary(encodeCtosPlayerInfo("GuestDuelist"));
    guestClient.sendBinary(encodeCtosJoinGame({ gameId: 1, pass: "secret" }));

    await waitFor(
      () =>
        guestPackets.some((p) => p.proto === STOC_JOIN_GAME) &&
        guestPackets.some((p) => p.proto === STOC_TYPE_CHANGE && p.selfType === 1) &&
        guestPackets.some((p) => p.proto === STOC_HS_PLAYER_ENTER),
      2000,
      "guest STOC_JOIN_GAME + STOC_TYPE_CHANGE"
    );

    // 4. Custom Pack Manifest Handshake (Wave 7.3)
    const guestKeyPair = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
    const guestPubHex = Buffer.from(
      await crypto.subtle.exportKey("raw", guestKeyPair.publicKey)
    ).toString("hex");

    const guestDeck = {
      main: [
        990400001, // En Sabah Nur (custom ROES)
        46986414,  // Dark Magician (official)
        46986414,
        46986414,
        990400002, // Apocalypse (in deck for En Sabah Nur's search effect)
        46986414,
      ],
      extra: [],
      side: [],
    };
    const hostDeck = {
      main: [46986414, 46986414, 46986414, 46986414, 46986414, 46986414],
      extra: [],
      side: [],
    };

    const guestPackData = {
      creator_id: "lucas-buckley",
      creator_anchor: "github:424242",
      creator_handle: "Lucas-Buckley",
      pack_id: "roes",
      display_name: "Rocks of the Eternal Shore",
      pack_version: "1.0.0",
      source_url: "https://github.com/Lucas-Buckley/edopro-roes/releases/download/v1.0.0/pack.json",
      public_key: guestPubHex,
      cards: roesManifest.cards,
      scripts: guestScripts,
    };

    const builtManifests = await buildLocalDeckManifests(guestDeck, [guestPackData], {
      signManifest: async (unsigned) => {
        const signed = await signCustomPackManifest(
          unsigned,
          guestKeyPair.privateKey,
          guestPubHex
        );
        return signed.signature;
      },
    });
    assert.equal(builtManifests.length, 1);
    assert.equal(builtManifests[0].protocol, 1);
    assert.equal(builtManifests[0].packId, "roes");
    assert.equal(builtManifests[0].creatorId, "lucas-buckley");
    assert.equal(builtManifests[0].creatorAnchor, "github:424242");
    assert.deepEqual(
      builtManifests[0].cards.map((c) => c.passcode).sort((a, b) => a - b),
      [990400001, 990400002]
    );
    assert.ok(builtManifests[0].scripts["c990400001.lua"]);
    assert.ok(builtManifests[0].scripts["roes_lib.lua"]);

    // Guest sends pack_manifest over CrossPlayRoomClient
    const matchId = "match_roes_01";
    guestClient.sendControl(createPackManifestMessage(builtManifests, matchId));
    const manifestCtrl = await waitFor(
      () => hostControls.find((m) => m.type === "pack_manifest"),
      2000,
      "host receiving pack_manifest"
    );

    // Mock Studio API adapter mirroring /api/trust, /api/match-temp/stage, and /api/match-temp/purge
    const apiCalls = [];
    const trustedCreators = {};
    const stagedMatches = new Set();
    const mockStudioApi = {
      async request(method, reqPath, body) {
        apiCalls.push({ method, path: reqPath, body });
        if (method === "GET" && reqPath === "/api/trust") {
          return {
            ok: true,
            count: Object.keys(trustedCreators).length,
            trusted_creators: { ...trustedCreators },
          };
        }
        if (method === "POST" && reqPath === "/api/trust") {
          trustedCreators[body.creator_id] = {
            display_name: body.display_name || body.creator_id,
            note: body.note || "",
          };
          return { ok: true, creator_id: body.creator_id };
        }
        if (method === "POST" && reqPath === "/api/match-temp/stage") {
          const isTrusted = Boolean(trustedCreators[body.creator_id]);
          if (!isTrusted && !body.allow_untrusted) {
            const err = new Error(`Creator '${body.creator_id}' is not trusted`);
            err.status = 403;
            err.error = "trust_required";
            err.details = {
              ok: false,
              error: "trust_required",
              creator_id: body.creator_id,
              pack_id: body.pack_id,
              tofu_status: "tofu_pinned_new",
              public_key: guestPubHex,
            };
            throw err;
          }
          stagedMatches.add(body.match_id);
          return { ok: true, match_id: body.match_id, staged: true };
        }
        if (method === "POST" && reqPath === "/api/match-temp/purge") {
          const purged = Array.from(stagedMatches);
          stagedMatches.clear();
          return { ok: true, purged_matches: purged, count: purged.length };
        }
        throw new Error(`Unexpected API call: ${method} ${reqPath}`);
      },
    };

    // 4a. Verify tampered signature is rejected cleanly
    const tamperedManifest = {
      ...manifestCtrl.manifests[0],
      packName: "Tampered Pack Name",
    };
    const tamperedRes = await verifyAndStageOpponentManifests([tamperedManifest], mockStudioApi, {
      matchId,
      duelHost: wasmHost,
    });
    assert.equal(tamperedRes.rejected, true);
    assert.equal(tamperedRes.staged, false);

    // 4b. Verify untrusted creator triggers trustRequired=true with clear Trust Prompt descriptor BEFORE staging
    const untrustedRes = await verifyAndStageOpponentManifests(
      manifestCtrl.manifests,
      mockStudioApi,
      { matchId, duelHost: wasmHost }
    );
    assert.equal(untrustedRes.trustRequired, true);
    assert.equal(untrustedRes.staged, false);
    assert.ok(untrustedRes.prompt);
    assert.equal(untrustedRes.prompt.creatorId, "lucas-buckley");
    assert.equal(untrustedRes.prompt.creatorAnchor, "github:424242");
    assert.equal(untrustedRes.prompt.packId, "roes");
    assert.deepEqual(
      untrustedRes.prompt.cardNames.slice().sort(),
      ["Apocalypse", "En Sabah Nur"]
    );
    assert.ok(untrustedRes.prompt.warnings.length >= 1);
    assert.ok(apiCalls.some((c) => c.path === "/api/match-temp/stage"));

    // 4c. User approves creator trust -> verifyAndStageOpponentManifests stages into ocgcore.wasm!
    const approvedRes = await approveOpponentTrustAndStage(
      manifestCtrl.manifests,
      mockStudioApi,
      {
        matchId,
        rememberCreators: true,
        prompts: untrustedRes.prompts,
        duelHost: wasmHost,
      }
    );
    assert.equal(approvedRes.ok, true);
    assert.equal(approvedRes.staged, true);
    assert.equal(approvedRes.trustRequired, false);
    assert.deepEqual(approvedRes.stagedPackKeys, ["lucas-buckley/roes"]);

    // Host sends pack_trust_ack back to guest
    bridge.sendControl(
      createPackTrustAckMessage({
        matchId,
        accepted: true,
        trustedCreators: ["lucas-buckley"],
        stagedPackKeys: approvedRes.stagedPackKeys,
      })
    );
    const ackCtrl = await waitFor(
      () => guestControls.find((m) => m.type === "pack_trust_ack"),
      2000,
      "guest receiving pack_trust_ack"
    );
    assert.equal(ackCtrl.accepted, true);

    // 5. Update Decks & Ready Up -> Start Duel -> RPS -> TP -> Live Duel Packets!
    bridge.sendLocalPacket(encodeCtosUpdateDeck(hostDeck));
    guestClient.sendBinary(encodeCtosUpdateDeck(guestDeck));
    bridge.sendLocalPacket(encodeCtosHsReady());
    guestClient.sendBinary(encodeCtosHsReady());

    await waitFor(
      () =>
        hostPackets.filter(
          (p) => p.proto === STOC_HS_PLAYER_CHANGE && p.state === PLAYERCHANGE_READY
        ).length >= 2,
      2000,
      "both players ready in lobby"
    );

    bridge.sendLocalPacket(encodeCtosHsStart());

    await waitFor(
      () =>
        wasmHost.getDuelStage() === DUEL_STAGE_FINGER &&
        guestPackets.some((p) => p.proto === STOC_DUEL_START) &&
        guestPackets.some((p) => p.proto === STOC_SELECT_HAND),
      2000,
      "STOC_DUEL_START + STOC_SELECT_HAND"
    );

    // Guest wins RPS (Scissors=3 vs Paper=2) and chooses to go first (tp=1)
    bridge.sendLocalPacket(encodeCtosHandResult(2));
    guestClient.sendBinary(encodeCtosHandResult(3));
    await waitFor(
      () =>
        wasmHost.getDuelStage() === DUEL_STAGE_FIRSTGO &&
        guestPackets.some((p) => p.proto === STOC_SELECT_TP),
      2000,
      "STOC_SELECT_TP for guest"
    );

    guestClient.sendBinary(encodeCtosTpResult(1));
    await waitFor(
      () =>
        wasmHost.getDuelStage() === DUEL_STAGE_DUELING &&
        guestBoard.started &&
        guestBoard.activePrompt !== null,
      2000,
      "live duel start & guest activePrompt"
    );

    // Note: Guest chose to go first, so WasmDuelHost swapped seats: Guest is now player 0 in ocgcore!
    // Guest's opening hand has En Sabah Nur (990400001). Normal Summon it via live CTOS_RESPONSE!
    let nurSummonedAndSearched = false;
    for (let step = 0; step < 16 && wasmHost.isDuelActive(); step++) {
      await waitFor(
        () =>
          !wasmHost.isDuelActive() ||
          guestBoard.activePrompt !== null ||
          hostBoard.activePrompt !== null,
        2000,
        "next prompt or duel end"
      );
      if (!wasmHost.isDuelActive()) break;

      const awaiting = wasmHost.getAwaitingPlayer();
      // Guest went first (seat 0 after swap), Host is seat 1
      const isGuestTurn = awaiting === 0;
      const prompt = isGuestTurn ? guestBoard.activePrompt : hostBoard.activePrompt;
      assert.ok(prompt, `Expected activePrompt for awaiting player ${awaiting}`);

      let responseBytes;
      if (prompt.msgId === MSG_SELECT_IDLECMD) {
        const nurIdx = prompt.summonable.findIndex((c) => c.code === 990400001);
        if (!nurSummonedAndSearched && nurIdx >= 0) {
          responseBytes = buildIdleCmdResponse({ kind: "summon", index: nurIdx });
        } else {
          // After Nur's search resolves, end duel cleanly via surrender
          if (isGuestTurn) {
            guestClient.sendBinary(encodeCtosSurrender());
          } else {
            bridge.sendLocalPacket(encodeCtosSurrender());
          }
          break;
        }
      } else if (prompt.msgId === MSG_SELECT_CHAIN) {
        const nurChainIdx = prompt.chains.findIndex((c) => c.code === 990400001);
        responseBytes = buildSelectChainResponse(nurChainIdx >= 0 ? nurChainIdx : null);
      } else if (prompt.msgId === MSG_SELECT_EFFECTYN) {
        responseBytes = buildEffectYnResponse(true);
      } else if (prompt.msgId === MSG_SELECT_OPTION) {
        responseBytes = buildOptionResponse(0);
      } else if (prompt.msgId === MSG_SELECT_CARD) {
        nurSummonedAndSearched = true;
        responseBytes = buildSelectCardResponse([0]);
      } else if (prompt.msgId === MSG_SELECT_PLACE) {
        const places = getAvailablePlaces(prompt.player, prompt.flag);
        responseBytes = buildSelectPlaceResponse(places.slice(0, prompt.count));
      } else if (prompt.msgId === MSG_SELECT_POSITION) {
        responseBytes = buildPositionResponse(
          (prompt.positions & POS_FACEUP_ATTACK) !== 0
            ? POS_FACEUP_ATTACK
            : prompt.positions & -prompt.positions
        );
      } else {
        responseBytes = buildYesNoResponse(false);
      }

      // Clear activePrompt before sending response so next iteration waits for fresh prompt
      guestBoard = { ...guestBoard, activePrompt: null };
      hostBoard = { ...hostBoard, activePrompt: null };
      if (isGuestTurn) {
        guestClient.sendBinary(encodeCtosResponse(responseBytes));
      } else {
        bridge.sendLocalPacket(encodeCtosResponse(responseBytes));
      }
    }

    await waitFor(
      () =>
        wasmHost.getDuelStage() === DUEL_STAGE_END &&
        guestPackets.some((p) => p.proto === STOC_DUEL_END),
      2000,
      "STOC_DUEL_END"
    );
    assert.equal(
      nurSummonedAndSearched,
      true,
      "Expected staged custom card En Sabah Nur (990400001) to execute its Lua search effect inside ocgcore.wasm"
    );

    // 6. Post-duel purge of temporary opponent cards
    const purgeRes = await purgeTemporaryOpponentCards(mockStudioApi, { matchId });
    assert.equal(purgeRes.ok, true);
    assert.deepEqual(purgeRes.purgedMatches, [matchId]);
    assert.equal(purgeRes.count, 1);

    bridge.stop(true);
    guestClient.close();
  } finally {
    wasmHost.dispose();
  }
});
