/**
 * EDOPro ROES Studio Edge Worker
 *
 * Zero-secret stateless Cloudflare Worker providing:
 * 1. GET /health
 * 2. GET|POST|OPTIONS /proxy?url=<encoded> (strict GitHub-only CORS proxy)
 * 3. GET /room/<roomId>/ws?role=host|guest and GET /room/<roomId>/status
 *    backed by the RoomRelayDO Durable Object.
 */

export const SERVICE_NAME = "edopro-studio-edge";
export const SERVICE_VERSION = 1;
export const MAX_PROXY_BODY_BYTES = 25 * 1024 * 1024; // 25 MiB
export const MAX_REDIRECT_HOPS = 3;
export const ROOM_IDLE_TTL_MS = 10 * 60 * 1000; // 10 minutes
export const MAX_ROOM_CONNECTIONS = 6;
export const ROOM_ID_PATTERN = /^[A-Za-z0-9_-]{4,64}$/;

const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const REDIRECT_ALLOWLIST_HOSTS = new Set([
  "objects.githubusercontent.com",
  "release-assets.githubusercontent.com",
]);
const GITHUB_SEGMENT_PATTERN = /^[A-Za-z0-9_.-]+$/;
const RELEASE_DOWNLOAD_PATH_PATTERN = /^\/([^/]+)\/([^/]+)\/releases\/download\/([^/]+)\/([^/]+)$/;
const UPLOAD_ASSETS_PATH_PATTERN = /^\/repos\/([^/]+)\/([^/]+)\/releases\/([0-9]+)\/assets(?:\/.*)?$/;

const ALLOWED_CORS_METHODS = "GET, POST, OPTIONS";
const ALLOWED_CORS_HEADERS = "Authorization, Accept, Content-Type, X-Requested-With";
const EXPOSED_CORS_HEADERS = "Content-Length, Content-Type, Content-Disposition, ETag";

/**
 * Check whether a hostname is an IP literal (IPv4/IPv6/numeric) or local address.
 * @param {string} hostname
 * @returns {boolean}
 */
export function isIpLiteralOrLocalhost(hostname) {
  if (!hostname) return true;
  const host = hostname.toLowerCase();
  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal")
  ) {
    return true;
  }
  // Bracketed or unbracketed IPv6
  if (host.startsWith("[") || host.includes(":")) {
    return true;
  }
  // Dotted IPv4 literal
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(host)) {
    return true;
  }
  // Single integer / hex / octal IP representations (e.g. 2130706433, 0x7f000001)
  if (/^(?:0x[0-9a-f]+|0[0-7]+|\d+)$/i.test(host)) {
    return true;
  }
  return false;
}

function extractRawPath(rawUrl) {
  const schemeIdx = rawUrl.indexOf("://");
  if (schemeIdx === -1) return rawUrl;
  const afterScheme = rawUrl.slice(schemeIdx + 3);
  const pathStart = afterScheme.indexOf("/");
  if (pathStart === -1) return "/";
  const afterPathStart = afterScheme.slice(pathStart);
  const endIdx = afterPathStart.search(/[?#]/);
  return endIdx === -1 ? afterPathStart : afterPathStart.slice(0, endIdx);
}

function hasUnsafePathSegments(pathname) {
  if (!pathname || pathname.includes("\\") || pathname.includes("\0")) {
    return true;
  }
  const lower = pathname.toLowerCase();
  if (lower.includes("%00") || lower.includes("%5c")) {
    return true;
  }
  const segments = pathname.split("/").slice(1);
  for (const seg of segments) {
    let decoded;
    try {
      decoded = decodeURIComponent(seg);
    } catch {
      return true;
    }
    if (
      decoded === "." ||
      decoded === ".." ||
      decoded.includes("/") ||
      decoded.includes("\\") ||
      decoded.includes("\0")
    ) {
      return true;
    }
  }
  return false;
}

/**
 * Validate whether a proxy target URL and HTTP method match the strict allowlist.
 * @param {string} rawUrl
 * @param {string} method
 * @returns {{ ok: true, url: URL, rule: string } | { ok: false, reason: string }}
 */
export function validateAllowedTarget(rawUrl, method) {
  if (typeof rawUrl !== "string" || rawUrl.trim() === "") {
    return { ok: false, reason: "empty_url" };
  }

  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { ok: false, reason: "invalid_url" };
  }

  if (parsed.protocol !== "https:") {
    return { ok: false, reason: "non_https_scheme" };
  }
  if (parsed.username || parsed.password) {
    return { ok: false, reason: "userinfo_not_allowed" };
  }
  if (parsed.port !== "") {
    return { ok: false, reason: "explicit_port_not_allowed" };
  }

  const host = parsed.hostname.toLowerCase();
  if (isIpLiteralOrLocalhost(host)) {
    return { ok: false, reason: "ip_or_localhost_not_allowed" };
  }

  if (hasUnsafePathSegments(extractRawPath(rawUrl)) || hasUnsafePathSegments(parsed.pathname)) {
    return { ok: false, reason: "unsafe_path" };
  }

  const upperMethod = String(method || "").toUpperCase();
  const pathname = parsed.pathname;

  // 1 & 2: GitHub Device OAuth endpoints (POST only)
  if (host === "github.com" && upperMethod === "POST") {
    if (pathname === "/login/device/code") {
      return { ok: true, url: parsed, rule: "github_device_code" };
    }
    if (pathname === "/login/oauth/access_token") {
      return { ok: true, url: parsed, rule: "github_oauth_access_token" };
    }
    return { ok: false, reason: "disallowed_path_or_method" };
  }

  // 3: GitHub release asset download (GET only)
  if (host === "github.com" && upperMethod === "GET") {
    const match = pathname.match(RELEASE_DOWNLOAD_PATH_PATTERN);
    if (!match) {
      return { ok: false, reason: "disallowed_path_or_method" };
    }
    const [, owner, repo, tag, asset] = match;
    if (
      !GITHUB_SEGMENT_PATTERN.test(owner) ||
      !GITHUB_SEGMENT_PATTERN.test(repo) ||
      !tag ||
      !asset
    ) {
      return { ok: false, reason: "invalid_release_path" };
    }
    return { ok: true, url: parsed, rule: "github_release_download" };
  }

  // 4: GitHub release binary asset CDN hosts (GET only)
  if (REDIRECT_ALLOWLIST_HOSTS.has(host) && upperMethod === "GET") {
    if (pathname.length <= 1) {
      return { ok: false, reason: "empty_asset_path" };
    }
    return { ok: true, url: parsed, rule: "github_release_cdn" };
  }

  // 5: GitHub release asset upload API (POST only)
  if (host === "uploads.github.com" && upperMethod === "POST") {
    const match = pathname.match(UPLOAD_ASSETS_PATH_PATTERN);
    if (!match) {
      return { ok: false, reason: "disallowed_upload_path" };
    }
    const [, owner, repo] = match;
    if (!GITHUB_SEGMENT_PATTERN.test(owner) || !GITHUB_SEGMENT_PATTERN.test(repo)) {
      return { ok: false, reason: "invalid_upload_repo" };
    }
    return { ok: true, url: parsed, rule: "github_release_upload" };
  }

  return { ok: false, reason: "disallowed_target" };
}

/**
 * Validate a 3xx redirect Location for GET release downloads.
 * Only objects.githubusercontent.com and release-assets.githubusercontent.com over HTTPS are allowed.
 * @param {string} location
 * @param {URL} currentUrl
 * @returns {{ ok: true, url: URL } | { ok: false, reason: string }}
 */
export function validateRedirectTarget(location, currentUrl) {
  if (typeof location !== "string" || location.trim() === "") {
    return { ok: false, reason: "missing_redirect_location" };
  }

  let nextUrl;
  try {
    nextUrl = new URL(location, currentUrl);
  } catch {
    return { ok: false, reason: "invalid_redirect_url" };
  }

  if (nextUrl.protocol !== "https:") {
    return { ok: false, reason: "non_https_redirect" };
  }
  if (nextUrl.username || nextUrl.password || nextUrl.port !== "") {
    return { ok: false, reason: "unsafe_redirect_authority" };
  }
  const host = nextUrl.hostname.toLowerCase();
  if (isIpLiteralOrLocalhost(host) || !REDIRECT_ALLOWLIST_HOSTS.has(host)) {
    return { ok: false, reason: "disallowed_redirect_host" };
  }
  if (
    hasUnsafePathSegments(extractRawPath(location)) ||
    hasUnsafePathSegments(nextUrl.pathname) ||
    nextUrl.pathname.length <= 1
  ) {
    return { ok: false, reason: "unsafe_redirect_path" };
  }

  return { ok: true, url: nextUrl };
}

/**
 * Build CORS response headers honoring env.ALLOWED_ORIGINS if configured, else "*".
 * @param {Request} request
 * @param {Record<string, any>} env
 * @returns {Headers}
 */
export function buildCorsHeaders(request, env) {
  const headers = new Headers({
    "Access-Control-Allow-Methods": ALLOWED_CORS_METHODS,
    "Access-Control-Allow-Headers": ALLOWED_CORS_HEADERS,
    "Access-Control-Expose-Headers": EXPOSED_CORS_HEADERS,
    "Access-Control-Max-Age": "86400",
  });

  const configured = typeof env?.ALLOWED_ORIGINS === "string" ? env.ALLOWED_ORIGINS.trim() : "";
  if (!configured || configured === "*") {
    headers.set("Access-Control-Allow-Origin", "*");
    return headers;
  }

  const allowed = configured
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);

  const reqOrigin = request?.headers?.get("Origin")?.trim() || "";
  if (reqOrigin && allowed.includes(reqOrigin)) {
    headers.set("Access-Control-Allow-Origin", reqOrigin);
  } else if (!reqOrigin && allowed.length === 1) {
    headers.set("Access-Control-Allow-Origin", allowed[0]);
  }
  headers.set("Vary", "Origin");
  return headers;
}

function jsonResponse(payload, status, request, env) {
  const headers = buildCorsHeaders(request, env);
  headers.set("Content-Type", "application/json; charset=utf-8");
  headers.set("Cache-Control", "no-store");
  return new Response(JSON.stringify(payload), { status, headers });
}

function parseContentLength(headers) {
  const raw = headers?.get("Content-Length");
  if (!raw) return null;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed < 0) return null;
  return parsed;
}

async function readStreamWithLimit(body, maxBytes) {
  if (!body) {
    return { exceeded: false, buffer: new Uint8Array(0) };
  }

  const reader = body.getReader();
  const chunks = [];
  let total = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const chunk = value instanceof Uint8Array ? value : new Uint8Array(value);
      total += chunk.byteLength;
      if (total > maxBytes) {
        try {
          await reader.cancel();
        } catch {
          // Ignore cancellation errors on abort.
        }
        return { exceeded: true, buffer: null };
      }
      chunks.push(chunk);
    }
  } finally {
    reader.releaseLock();
  }

  const combined = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { exceeded: false, buffer: combined };
}

function buildUpstreamHeaders(clientHeaders, includeAuth) {
  const headers = new Headers();
  headers.set("User-Agent", `${SERVICE_NAME}/${SERVICE_VERSION}`);

  const forwardList = ["Accept", "Content-Type", "Range"];
  if (includeAuth) {
    forwardList.push("Authorization");
  }

  for (const name of forwardList) {
    const val = clientHeaders?.get(name);
    if (val) {
      headers.set(name, val);
    }
  }
  return headers;
}

/**
 * Handle /proxy?url=<encoded> requests with strict allowlist, redirect verification,
 * auth-header stripping on redirects, and 25 MB payload caps.
 * @param {Request} request
 * @param {Record<string, any>} env
 * @param {typeof fetch} [fetchImpl]
 * @returns {Promise<Response>}
 */
export async function handleCorsProxy(request, env, fetchImpl = globalThis.fetch) {
  const method = request.method.toUpperCase();

  if (method === "OPTIONS") {
    return new Response(null, { status: 204, headers: buildCorsHeaders(request, env) });
  }

  if (method !== "GET" && method !== "POST") {
    return jsonResponse({ error: "method_not_allowed" }, 403, request, env);
  }

  const requestUrl = new URL(request.url);
  const rawTarget = requestUrl.searchParams.get("url");
  if (!rawTarget) {
    return jsonResponse({ error: "missing_url_parameter" }, 400, request, env);
  }

  const check = validateAllowedTarget(rawTarget, method);
  if (!check.ok) {
    return jsonResponse({ error: "forbidden_target", reason: check.reason }, 403, request, env);
  }

  let requestBody = undefined;
  if (method === "POST") {
    const reqContentLength = parseContentLength(request.headers);
    if (reqContentLength !== null && reqContentLength > MAX_PROXY_BODY_BYTES) {
      return jsonResponse(
        { error: "payload_too_large", maxBytes: MAX_PROXY_BODY_BYTES },
        413,
        request,
        env
      );
    }
    const readResult = await readStreamWithLimit(request.body, MAX_PROXY_BODY_BYTES);
    if (readResult.exceeded) {
      return jsonResponse(
        { error: "payload_too_large", maxBytes: MAX_PROXY_BODY_BYTES },
        413,
        request,
        env
      );
    }
    requestBody = readResult.buffer;
  }

  let currentUrl = check.url;
  let upstreamHeaders = buildUpstreamHeaders(request.headers, true);
  let upstreamResponse;

  try {
    for (let hop = 0; hop <= MAX_REDIRECT_HOPS; hop++) {
      upstreamResponse = await fetchImpl(currentUrl.toString(), {
        method,
        headers: upstreamHeaders,
        body: method === "POST" ? requestBody : undefined,
        redirect: "manual",
      });

      if (!REDIRECT_STATUSES.has(upstreamResponse.status)) {
        break;
      }

      if (method !== "GET") {
        return jsonResponse({ error: "disallowed_redirect_for_method" }, 403, request, env);
      }

      if (hop === MAX_REDIRECT_HOPS) {
        return jsonResponse({ error: "too_many_redirects" }, 403, request, env);
      }

      const location = upstreamResponse.headers.get("Location");
      try {
        await upstreamResponse.body?.cancel();
      } catch {
        // Ignore body cancel failures on redirect responses.
      }

      const redirectCheck = validateRedirectTarget(location, currentUrl);
      if (!redirectCheck.ok) {
        return jsonResponse(
          { error: "forbidden_redirect_target", reason: redirectCheck.reason },
          403,
          request,
          env
        );
      }

      // Strip Authorization and Cookie headers before following CDN redirect.
      upstreamHeaders.delete("Authorization");
      upstreamHeaders.delete("Cookie");
      upstreamHeaders = buildUpstreamHeaders(upstreamHeaders, false);
      currentUrl = redirectCheck.url;
    }
  } catch {
    return jsonResponse({ error: "upstream_fetch_failed" }, 502, request, env);
  }

  const respContentLength = parseContentLength(upstreamResponse.headers);
  if (respContentLength !== null && respContentLength > MAX_PROXY_BODY_BYTES) {
    try {
      await upstreamResponse.body?.cancel();
    } catch {
      // Ignore cancel errors.
    }
    return jsonResponse(
      { error: "upstream_payload_too_large", maxBytes: MAX_PROXY_BODY_BYTES },
      413,
      request,
      env
    );
  }

  const respRead = await readStreamWithLimit(upstreamResponse.body, MAX_PROXY_BODY_BYTES);
  if (respRead.exceeded) {
    return jsonResponse(
      { error: "upstream_payload_too_large", maxBytes: MAX_PROXY_BODY_BYTES },
      413,
      request,
      env
    );
  }

  const outHeaders = buildCorsHeaders(request, env);
  const safeForwardHeaders = [
    "Content-Type",
    "Content-Disposition",
    "ETag",
    "Cache-Control",
    "Last-Modified",
  ];
  for (const name of safeForwardHeaders) {
    const val = upstreamResponse.headers.get(name);
    if (val) {
      outHeaders.set(name, val);
    }
  }
  outHeaders.set("Content-Length", String(respRead.buffer.byteLength));

  return new Response(respRead.buffer, {
    status: upstreamResponse.status,
    headers: outHeaders,
  });
}

/**
 * Validate a room ID against ^[A-Za-z0-9_-]{4,64}$.
 * @param {string} roomId
 * @returns {boolean}
 */
export function validateRoomId(roomId) {
  return typeof roomId === "string" && ROOM_ID_PATTERN.test(roomId);
}

function createWebSocketPair(env) {
  if (typeof env?.createWebSocketPair === "function") {
    return env.createWebSocketPair();
  }
  if (typeof WebSocketPair !== "undefined") {
    return new WebSocketPair();
  }
  throw new Error("WebSocketPair is not available in this runtime");
}

function createWebSocketUpgradeResponse(clientSocket, env) {
  if (typeof env?.createUpgradeResponse === "function") {
    return env.createUpgradeResponse(clientSocket);
  }
  try {
    return new Response(null, { status: 101, webSocket: clientSocket });
  } catch (err) {
    // Node's Undici Response rejects status 101; fall back to a Response-compatible descriptor in tests.
    if (err instanceof RangeError) {
      return {
        status: 101,
        ok: false,
        webSocket: clientSocket,
        headers: new Headers(),
      };
    }
    throw err;
  }
}

function toUint8Array(data) {
  if (data instanceof Uint8Array) return data;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  if (ArrayBuffer.isView(data)) {
    return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  }
  return null;
}

/**
 * Ephemeral Durable Object relaying EDOPro binary frames and JSON signaling/trust
 * control messages between one host and up to five guests (6 total connections).
 */
export class RoomRelayDO {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.peers = new Map(); // peerId -> { ws, role, peerId, joinedAt }
    this.nextGuestSeq = 0;
    this.roomId = null;
    this.lastActivityAt = Date.now();
  }

  hasHost() {
    return this.peers.has("host");
  }

  guestCount() {
    let count = 0;
    for (const peer of this.peers.values()) {
      if (peer.role === "guest") count++;
    }
    return count;
  }

  listPeerIds() {
    return Array.from(this.peers.keys());
  }

  async touchActivity() {
    this.lastActivityAt = Date.now();
    const storage = this.ctx?.storage;
    if (storage?.put) {
      await storage.put("lastActivityAt", this.lastActivityAt);
    }
    if (storage?.setAlarm) {
      await storage.setAlarm(this.lastActivityAt + ROOM_IDLE_TTL_MS);
    }
  }

  sendJson(ws, payload) {
    try {
      ws.send(JSON.stringify(payload));
    } catch {
      // Ignore send errors on closing sockets.
    }
  }

  sendBinary(ws, bytes) {
    try {
      ws.send(bytes);
    } catch {
      // Ignore send errors on closing sockets.
    }
  }

  broadcastJson(payload, excludePeerId = null) {
    const encoded = JSON.stringify(payload);
    for (const peer of this.peers.values()) {
      if (excludePeerId && peer.peerId === excludePeerId) continue;
      try {
        peer.ws.send(encoded);
      } catch {
        // Ignore send errors on closing sockets.
      }
    }
  }

  handlePeerMessage(sender, rawData) {
    void this.touchActivity();

    if (typeof rawData !== "string") {
      const bytes = toUint8Array(rawData);
      if (!bytes || bytes.byteLength > MAX_PROXY_BODY_BYTES) {
        return;
      }
      if (sender.role === "guest") {
        const hostPeer = this.peers.get("host");
        if (hostPeer) {
          this.sendBinary(hostPeer.ws, bytes);
        }
      } else if (sender.role === "host") {
        for (const peer of this.peers.values()) {
          if (peer.role === "guest") {
            this.sendBinary(peer.ws, bytes);
          }
        }
      }
      return;
    }

    let msg;
    try {
      msg = JSON.parse(rawData);
    } catch {
      this.sendJson(sender.ws, { type: "error", error: "invalid_json" });
      return;
    }

    if (!msg || typeof msg !== "object" || Array.isArray(msg) || typeof msg.type !== "string") {
      this.sendJson(sender.ws, { type: "error", error: "invalid_message" });
      return;
    }

    if (msg.type === "ping") {
      this.sendJson(sender.ws, { type: "pong", ts: Date.now() });
      return;
    }

    const stamped = {
      ...msg,
      fromRole: sender.role,
      peerId: sender.peerId,
    };

    const targetPeerId = typeof msg.targetPeerId === "string" ? msg.targetPeerId : null;
    if (targetPeerId) {
      const target = this.peers.get(targetPeerId);
      if (!target || target.peerId === sender.peerId) {
        this.sendJson(sender.ws, {
          type: "error",
          error: "target_peer_not_found",
          targetPeerId,
        });
        return;
      }
      this.sendJson(target.ws, stamped);
      return;
    }

    if (sender.role === "guest") {
      const hostPeer = this.peers.get("host");
      if (hostPeer) {
        this.sendJson(hostPeer.ws, stamped);
      }
    } else if (sender.role === "host") {
      for (const peer of this.peers.values()) {
        if (peer.role === "guest") {
          this.sendJson(peer.ws, stamped);
        }
      }
    }
  }

  handlePeerDisconnect(peer) {
    if (!this.peers.has(peer.peerId)) return;
    this.peers.delete(peer.peerId);
    this.broadcastJson({
      type: "peer_left",
      fromRole: "server",
      role: peer.role,
      peerId: peer.peerId,
      hostConnected: this.hasHost(),
      peers: this.listPeerIds(),
    });
    void this.touchActivity();
  }

  async fetch(request) {
    const url = new URL(request.url);
    const match = url.pathname.match(/^\/room\/([^/]+)\/(ws|status)$/);
    if (!match) {
      return jsonResponse({ error: "not_found" }, 404, request, this.env);
    }

    const [, roomId, action] = match;
    if (!validateRoomId(roomId)) {
      return jsonResponse({ error: "invalid_room_id" }, 400, request, this.env);
    }
    this.roomId = roomId;

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: buildCorsHeaders(request, this.env) });
    }

    if (action === "status") {
      if (request.method !== "GET") {
        return jsonResponse({ error: "method_not_allowed" }, 405, request, this.env);
      }
      return jsonResponse(
        {
          ok: true,
          roomId: this.roomId,
          hostConnected: this.hasHost(),
          guestCount: this.guestCount(),
          peers: this.listPeerIds(),
          lastActivityAt: this.lastActivityAt,
        },
        200,
        request,
        this.env
      );
    }

    // WebSocket upgrade path: GET /room/<roomId>/ws?role=host|guest
    if (request.method !== "GET") {
      return jsonResponse({ error: "method_not_allowed" }, 405, request, this.env);
    }

    const upgrade = request.headers.get("Upgrade")?.toLowerCase();
    if (upgrade !== "websocket") {
      return jsonResponse({ error: "websocket_upgrade_required" }, 426, request, this.env);
    }

    const role = url.searchParams.get("role");
    if (role !== "host" && role !== "guest") {
      return jsonResponse({ error: "invalid_role" }, 400, request, this.env);
    }

    if (role === "host" && this.hasHost()) {
      return jsonResponse({ error: "host_already_connected" }, 409, request, this.env);
    }

    if (this.peers.size >= MAX_ROOM_CONNECTIONS) {
      return jsonResponse({ error: "room_full" }, 409, request, this.env);
    }

    const peerId = role === "host" ? "host" : `guest-${++this.nextGuestSeq}`;
    const pair = createWebSocketPair(this.env);
    const [client, server] = Array.isArray(pair) ? pair : Object.values(pair);

    server.accept();

    const peer = {
      ws: server,
      role,
      peerId,
      joinedAt: Date.now(),
    };
    this.peers.set(peerId, peer);
    await this.touchActivity();

    server.addEventListener("message", (event) => {
      this.handlePeerMessage(peer, event.data);
    });
    server.addEventListener("close", () => {
      this.handlePeerDisconnect(peer);
    });
    server.addEventListener("error", () => {
      this.handlePeerDisconnect(peer);
    });

    this.sendJson(server, {
      type: "room_welcome",
      role,
      peerId,
      roomId: this.roomId,
      hostConnected: this.hasHost(),
      peers: this.listPeerIds(),
    });

    this.broadcastJson(
      {
        type: "peer_joined",
        fromRole: "server",
        role,
        peerId,
        hostConnected: this.hasHost(),
        peers: this.listPeerIds(),
      },
      peerId
    );

    return createWebSocketUpgradeResponse(client, this.env);
  }

  async alarm() {
    const storage = this.ctx?.storage;
    const storedLast = storage?.get ? await storage.get("lastActivityAt") : null;
    const lastActive = typeof storedLast === "number" ? storedLast : this.lastActivityAt;
    const elapsed = Date.now() - lastActive;

    if (elapsed < ROOM_IDLE_TTL_MS && this.peers.size > 0) {
      if (storage?.setAlarm) {
        await storage.setAlarm(lastActive + ROOM_IDLE_TTL_MS);
      }
      return;
    }

    for (const peer of this.peers.values()) {
      try {
        peer.ws.close(1000, "room_idle_timeout");
      } catch {
        // Ignore close errors during TTL cleanup.
      }
    }
    this.peers.clear();
    this.nextGuestSeq = 0;

    if (storage?.deleteAll) {
      await storage.deleteAll();
    }
  }
}

export default {
  async fetch(request, env, _ctx) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: buildCorsHeaders(request, env) });
    }

    if (url.pathname === "/health") {
      if (request.method !== "GET") {
        return jsonResponse({ error: "method_not_allowed" }, 405, request, env);
      }
      return jsonResponse(
        {
          ok: true,
          service: SERVICE_NAME,
          version: SERVICE_VERSION,
        },
        200,
        request,
        env
      );
    }

    if (url.pathname === "/proxy") {
      return handleCorsProxy(request, env);
    }

    const roomMatch = url.pathname.match(/^\/room\/([^/]+)\/(ws|status)$/);
    if (roomMatch) {
      const roomId = roomMatch[1];
      if (!validateRoomId(roomId)) {
        return jsonResponse({ error: "invalid_room_id" }, 400, request, env);
      }
      if (!env?.ROOM_RELAY) {
        return jsonResponse({ error: "room_relay_binding_missing" }, 500, request, env);
      }
      const id = env.ROOM_RELAY.idFromName(roomId);
      const stub = env.ROOM_RELAY.get(id);
      return stub.fetch(request);
    }

    return jsonResponse({ error: "not_found" }, 404, request, env);
  },
};
