import test from "node:test";
import assert from "node:assert/strict";

import worker, {
  MAX_PROXY_BODY_BYTES,
  ROOM_IDLE_TTL_MS,
  RoomRelayDO,
  handleCorsProxy,
  validateAllowedTarget,
  validateRedirectTarget,
  validateRoomId,
} from "../src/index.mjs";

class MockWebSocket {
  constructor() {
    this.accepted = false;
    this.closed = false;
    this.closeCode = null;
    this.closeReason = null;
    this.sent = [];
    this.listeners = new Map();
    this._peer = null;
  }

  accept() {
    this.accepted = true;
  }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, []);
    }
    this.listeners.get(type).push(fn);
  }

  _emit(type, event) {
    const handlers = this.listeners.get(type) || [];
    for (const fn of handlers) {
      fn(event);
    }
  }

  send(data) {
    if (this.closed) {
      throw new Error("Socket is closed");
    }
    if (!this._peer) {
      this.sent.push(data);
      return;
    }
    if (this._peer.accepted && !this._peer.closed) {
      this._peer._emit("message", { data });
    } else if (!this._peer.closed) {
      this._peer.sent.push(data);
    }
  }

  close(code = 1000, reason = "") {
    if (this.closed) return;
    this.closed = true;
    this.closeCode = code;
    this.closeReason = reason;
    this._emit("close", { code, reason });
    if (this._peer && !this._peer.closed) {
      this._peer.closed = true;
      this._peer.closeCode = code;
      this._peer.closeReason = reason;
      this._peer._emit("close", { code, reason });
    }
  }

  receivedJson() {
    return this.sent
      .filter((item) => typeof item === "string")
      .map((item) => JSON.parse(item));
  }

  receivedBinary() {
    return this.sent.filter((item) => typeof item !== "string");
  }
}

function createMockWebSocketPair() {
  const client = new MockWebSocket();
  const server = new MockWebSocket();
  client._peer = server;
  server._peer = client;
  // Client side records frames sent by the server until client listeners are attached.
  client.accepted = false;
  return [client, server];
}

function createMockDOState() {
  const store = new Map();
  let alarmAt = null;
  let deleteAllCalls = 0;

  return {
    store,
    getAlarm: () => alarmAt,
    getDeleteAllCalls: () => deleteAllCalls,
    storage: {
      async get(key) {
        return store.get(key);
      },
      async put(key, value) {
        store.set(key, value);
      },
      async setAlarm(ts) {
        alarmAt = ts;
      },
      async deleteAll() {
        deleteAllCalls++;
        store.clear();
        alarmAt = null;
      },
    },
  };
}

function createRoomEnv() {
  const state = createMockDOState();
  const instances = new Map();

  const env = {
    createWebSocketPair: createMockWebSocketPair,
    ROOM_RELAY: {
      idFromName(name) {
        return { name };
      },
      get(id) {
        if (!instances.has(id.name)) {
          instances.set(id.name, new RoomRelayDO(state, env));
        }
        return instances.get(id.name);
      },
    },
  };

  return { state, instances, env };
}

test("GET /health returns expected JSON and CORS headers, OPTIONS honors ALLOWED_ORIGINS", async () => {
  const res = await worker.fetch(new Request("https://edge.example/health"), {});
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), "*");
  assert.equal(res.headers.get("Access-Control-Allow-Methods"), "GET, POST, OPTIONS");
  assert.equal(
    res.headers.get("Access-Control-Allow-Headers"),
    "Authorization, Accept, Content-Type, X-Requested-With"
  );
  assert.deepEqual(await res.json(), {
    ok: true,
    service: "edopro-studio-edge",
    version: 1,
  });

  const envScoped = { ALLOWED_ORIGINS: "https://studio.example, https://preview.example" };
  const preflightAllowed = await worker.fetch(
    new Request("https://edge.example/proxy", {
      method: "OPTIONS",
      headers: { Origin: "https://studio.example" },
    }),
    envScoped
  );
  assert.equal(preflightAllowed.status, 204);
  assert.equal(preflightAllowed.headers.get("Access-Control-Allow-Origin"), "https://studio.example");
  assert.equal(preflightAllowed.headers.get("Vary"), "Origin");

  const preflightDenied = await worker.fetch(
    new Request("https://edge.example/proxy", {
      method: "OPTIONS",
      headers: { Origin: "https://evil.example" },
    }),
    envScoped
  );
  assert.equal(preflightDenied.status, 204);
  assert.equal(preflightDenied.headers.get("Access-Control-Allow-Origin"), null);

  const badMethod = await worker.fetch(
    new Request("https://edge.example/health", { method: "POST" }),
    {}
  );
  assert.equal(badMethod.status, 405);
});

test("validateAllowedTarget accepts only exact allowlisted GitHub endpoints and methods", () => {
  const allowedCases = [
    ["POST", "https://github.com/login/device/code"],
    ["POST", "https://github.com/login/oauth/access_token"],
    ["GET", "https://github.com/edo-pro/roes-packs/releases/download/v1.2.3/core-pack.zip"],
    ["GET", "https://objects.githubusercontent.com/github-production-release-asset/1234/asset.zip?X-Amz-Signature=sig"],
    ["GET", "https://release-assets.githubusercontent.com/github-production-release-asset/5678/pack.ydk"],
    ["POST", "https://uploads.github.com/repos/edo-pro/roes-packs/releases/98765/assets?name=pack.zip"],
  ];

  for (const [method, target] of allowedCases) {
    const result = validateAllowedTarget(target, method);
    assert.equal(result.ok, true, `Expected allow for ${method} ${target}, got ${result.reason}`);
  }
});

test("validateAllowedTarget rejects SSRF, non-HTTPS, IP literals, localhost, wrong methods, and arbitrary hosts", () => {
  const disallowedCases = [
    // Wrong schemes
    ["POST", "http://github.com/login/device/code"],
    ["GET", "file:///etc/passwd"],
    ["GET", "ftp://objects.githubusercontent.com/file.zip"],
    // IP literals and localhost
    ["POST", "https://127.0.0.1/login/device/code"],
    ["GET", "https://169.254.169.254/latest/meta-data/"],
    ["GET", "https://10.0.0.1/internal"],
    ["GET", "https://[::1]/login/device/code"],
    ["GET", "https://2130706433/login/device/code"],
    ["GET", "https://0x7f000001/login/device/code"],
    ["POST", "https://localhost/login/device/code"],
    ["GET", "https://metadata.google.internal/computeMetadata/v1/"],
    // Arbitrary domains & lookalikes
    ["GET", "https://evil.com/owner/repo/releases/download/v1/a.zip"],
    ["POST", "https://github.com.evil.com/login/device/code"],
    ["GET", "https://api.github.com/user"],
    // Userinfo / explicit port
    ["POST", "https://github.com@evil.com/login/device/code"],
    ["POST", "https://github.com:8443/login/device/code"],
    // Path traversal / unsafe segments
    ["GET", "https://github.com/owner/repo/releases/download/%2e%2e/secret"],
    ["GET", "https://objects.githubusercontent.com/%2e%2e/secret"],
    // Disallowed HTTP methods for valid paths
    ["GET", "https://github.com/login/device/code"],
    ["GET", "https://github.com/login/oauth/access_token"],
    ["POST", "https://github.com/owner/repo/releases/download/v1.0/pack.zip"],
    ["POST", "https://objects.githubusercontent.com/asset.zip"],
    ["GET", "https://uploads.github.com/repos/owner/repo/releases/123/assets?name=a.zip"],
    ["DELETE", "https://github.com/owner/repo/releases/download/v1.0/pack.zip"],
    // Disallowed GitHub paths
    ["GET", "https://github.com/owner/repo/archive/refs/heads/main.zip"],
    ["POST", "https://uploads.github.com/repos/owner/repo/issues"],
  ];

  for (const [method, target] of disallowedCases) {
    const result = validateAllowedTarget(target, method);
    assert.equal(result.ok, false, `Expected reject for ${method} ${target}`);
  }
});

test("handleCorsProxy returns 403 for disallowed targets/methods and 400 when url missing", async () => {
  const missingRes = await handleCorsProxy(new Request("https://edge.example/proxy"), {});
  assert.equal(missingRes.status, 400);

  const ssrfReq = new Request(
    `https://edge.example/proxy?url=${encodeURIComponent("https://169.254.169.254/latest/meta-data")}`
  );
  const ssrfRes = await handleCorsProxy(ssrfReq, {});
  assert.equal(ssrfRes.status, 403);
  assert.equal(ssrfRes.headers.get("Access-Control-Allow-Origin"), "*");

  const wrongMethodReq = new Request(
    `https://edge.example/proxy?url=${encodeURIComponent("https://github.com/login/device/code")}`,
    { method: "GET" }
  );
  const wrongMethodRes = await handleCorsProxy(wrongMethodReq, {});
  assert.equal(wrongMethodRes.status, 403);

  const putReq = new Request(
    `https://edge.example/proxy?url=${encodeURIComponent("https://github.com/login/device/code")}`,
    { method: "PUT" }
  );
  const putRes = await handleCorsProxy(putReq, {});
  assert.equal(putRes.status, 403);
});

test("handleCorsProxy follows allowlisted CDN redirects and strips Authorization/Cookie headers", async () => {
  const observedCalls = [];
  const mockFetch = async (url, init) => {
    observedCalls.push({
      url,
      method: init.method,
      redirect: init.redirect,
      auth: init.headers.get("Authorization"),
      cookie: init.headers.get("Cookie"),
      accept: init.headers.get("Accept"),
    });

    if (url.startsWith("https://github.com/")) {
      return new Response(null, {
        status: 302,
        headers: {
          Location: "https://objects.githubusercontent.com/github-production-release-asset/1/pack.zip?sig=1",
        },
      });
    }

    return new Response(new Uint8Array([0x50, 0x4b, 0x03, 0x04]), {
      status: 200,
      headers: {
        "Content-Type": "application/zip",
        "Set-Cookie": "session=should-be-stripped",
      },
    });
  };

  const target = "https://github.com/edo-pro/roes/releases/download/v1.0/pack.zip";
  const req = new Request(`https://edge.example/proxy?url=${encodeURIComponent(target)}`, {
    method: "GET",
    headers: {
      Authorization: "Bearer secret-gh-token",
      Cookie: "sensitive=cookie",
      Accept: "application/octet-stream",
    },
  });

  const res = await handleCorsProxy(req, {}, mockFetch);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), "*");
  assert.equal(res.headers.get("Set-Cookie"), null);
  assert.deepEqual(new Uint8Array(await res.arrayBuffer()), new Uint8Array([0x50, 0x4b, 0x03, 0x04]));

  assert.equal(observedCalls.length, 2);
  assert.equal(observedCalls[0].redirect, "manual");
  assert.equal(observedCalls[0].auth, "Bearer secret-gh-token");
  assert.equal(observedCalls[0].cookie, null);
  assert.equal(
    observedCalls[1].url,
    "https://objects.githubusercontent.com/github-production-release-asset/1/pack.zip?sig=1"
  );
  assert.equal(observedCalls[1].redirect, "manual");
  assert.equal(observedCalls[1].auth, null);
  assert.equal(observedCalls[1].cookie, null);
  assert.equal(observedCalls[1].accept, "application/octet-stream");
});

test("handleCorsProxy rejects disallowed redirect targets with 403 without following", async () => {
  const badRedirectTargets = [
    "https://evil.example/leak",
    "https://github.com/other/repo",
    "http://objects.githubusercontent.com/insecure.zip",
    "https://169.254.169.254/latest/meta-data",
  ];

  for (const location of badRedirectTargets) {
    let fetchCount = 0;
    const mockFetch = async () => {
      fetchCount++;
      return new Response(null, { status: 302, headers: { Location: location } });
    };

    const target = "https://github.com/edo-pro/roes/releases/download/v1.0/pack.zip";
    const req = new Request(`https://edge.example/proxy?url=${encodeURIComponent(target)}`);
    const res = await handleCorsProxy(req, {}, mockFetch);

    assert.equal(res.status, 403, `Expected 403 for redirect to ${location}`);
    assert.equal(fetchCount, 1);
  }

  // Also test validateRedirectTarget accepts release-assets.githubusercontent.com
  const validRedir = validateRedirectTarget(
    "https://release-assets.githubusercontent.com/asset/123.zip",
    new URL("https://github.com/a/b/releases/download/v1/123.zip")
  );
  assert.equal(validRedir.ok, true);
});

test("handleCorsProxy enforces 25 MB limit -> 413 on oversized request or upstream response", async () => {
  const oversized = new Uint8Array(MAX_PROXY_BODY_BYTES + 1);
  const postTarget = "https://uploads.github.com/repos/edo-pro/roes/releases/10/assets?name=big.zip";
  let upstreamCalled = false;

  const postReq = new Request(
    `https://edge.example/proxy?url=${encodeURIComponent(postTarget)}`,
    {
      method: "POST",
      body: oversized,
    }
  );
  const postRes = await handleCorsProxy(postReq, {}, async () => {
    upstreamCalled = true;
    return new Response("ok");
  });
  assert.equal(postRes.status, 413);
  assert.equal(upstreamCalled, false);

  // Oversized streaming upstream response without Content-Length
  const getTarget = "https://objects.githubusercontent.com/bucket/huge.zip";
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array(MAX_PROXY_BODY_BYTES));
      controller.enqueue(new Uint8Array([1]));
      controller.close();
    },
  });
  const getReq = new Request(`https://edge.example/proxy?url=${encodeURIComponent(getTarget)}`);
  const getRes = await handleCorsProxy(getReq, {}, async () => {
    return new Response(stream, { status: 200 });
  });
  assert.equal(getRes.status, 413);
});

test("validateRoomId and worker /room routing reject invalid room IDs", async () => {
  assert.equal(validateRoomId("ab"), false);
  assert.equal(validateRoomId("valid_Room-01"), true);
  assert.equal(validateRoomId("a".repeat(65)), false);
  assert.equal(validateRoomId("bad$id"), false);

  const { env } = createRoomEnv();
  const badRes = await worker.fetch(new Request("https://edge.example/room/ab/status"), env);
  assert.equal(badRes.status, 400);
});

test("RoomRelayDO relays binary EDOPro packets, JSON signaling, room_welcome, peer_joined/left, capacity, and 10m TTL alarm", async () => {
  const { state, instances, env } = createRoomEnv();
  const roomId = "duel-room_2025";

  // 1. Host connects
  const hostUpgrade = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/ws?role=host`, {
      headers: { Upgrade: "websocket" },
    }),
    env
  );
  assert.equal(hostUpgrade.status, 101);
  const hostClient = hostUpgrade.webSocket;
  assert.deepEqual(hostClient.receivedJson(), [
    {
      type: "room_welcome",
      role: "host",
      peerId: "host",
      roomId,
      hostConnected: true,
      peers: ["host"],
    },
  ]);

  // Duplicate host rejected
  const dupHost = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/ws?role=host`, {
      headers: { Upgrade: "websocket" },
    }),
    env
  );
  assert.equal(dupHost.status, 409);

  // 2. Guest 1 & Guest 2 connect
  const guest1Upgrade = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/ws?role=guest`, {
      headers: { Upgrade: "websocket" },
    }),
    env
  );
  assert.equal(guest1Upgrade.status, 101);
  const guest1Client = guest1Upgrade.webSocket;

  const guest2Upgrade = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/ws?role=guest`, {
      headers: { Upgrade: "websocket" },
    }),
    env
  );
  assert.equal(guest2Upgrade.status, 101);
  const guest2Client = guest2Upgrade.webSocket;

  assert.equal(guest1Client.receivedJson()[0].type, "room_welcome");
  assert.equal(guest1Client.receivedJson()[0].peerId, "guest-1");
  assert.equal(guest1Client.receivedJson()[0].hostConnected, true);

  assert.equal(guest2Client.receivedJson()[0].peerId, "guest-2");

  // Host saw peer_joined for guest-1 and guest-2
  const hostJoinMsgs = hostClient.receivedJson().slice(1);
  assert.equal(hostJoinMsgs.length, 2);
  assert.equal(hostJoinMsgs[0].type, "peer_joined");
  assert.equal(hostJoinMsgs[0].peerId, "guest-1");
  assert.equal(hostJoinMsgs[1].type, "peer_joined");
  assert.equal(hostJoinMsgs[1].peerId, "guest-2");

  // Status endpoint check
  const statusRes = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/status`),
    env
  );
  assert.equal(statusRes.status, 200);
  const statusJson = await statusRes.json();
  assert.equal(statusJson.roomId, roomId);
  assert.equal(statusJson.hostConnected, true);
  assert.equal(statusJson.guestCount, 2);
  assert.deepEqual(statusJson.peers, ["host", "guest-1", "guest-2"]);

  // 3. Binary EDOPro CTOS_* / STOC_* forwarding
  hostClient.sent.length = 0;
  guest1Client.sent.length = 0;
  guest2Client.sent.length = 0;

  // Enable client accept so MockWebSocket routes client.send -> server message event
  hostClient.accept();
  guest1Client.accept();
  guest2Client.accept();

  const hostReceivedBinary = [];
  const guest1ReceivedBinary = [];
  const guest2ReceivedBinary = [];
  const hostReceivedJson = [];
  const guest1ReceivedJson = [];
  const guest2ReceivedJson = [];

  hostClient.addEventListener("message", ({ data }) => {
    if (typeof data === "string") hostReceivedJson.push(JSON.parse(data));
    else hostReceivedBinary.push(new Uint8Array(data));
  });
  guest1Client.addEventListener("message", ({ data }) => {
    if (typeof data === "string") guest1ReceivedJson.push(JSON.parse(data));
    else guest1ReceivedBinary.push(new Uint8Array(data));
  });
  guest2Client.addEventListener("message", ({ data }) => {
    if (typeof data === "string") guest2ReceivedJson.push(JSON.parse(data));
    else guest2ReceivedBinary.push(new Uint8Array(data));
  });

  // Guest-1 sends CTOS binary packet -> Host receives it
  const ctosPacket = new Uint8Array([0x04, 0x00, 0x10, 0x22, 0x33]);
  guest1Client.send(ctosPacket);
  assert.equal(hostReceivedBinary.length, 1);
  assert.deepEqual(hostReceivedBinary[0], ctosPacket);
  assert.equal(guest2ReceivedBinary.length, 0);

  // Host sends STOC binary packet -> Guests receive it
  const stocPacket = new Uint8Array([0x06, 0x00, 0x81, 0xfe, 0x01]);
  hostClient.send(stocPacket);
  assert.equal(guest1ReceivedBinary.length, 1);
  assert.deepEqual(guest1ReceivedBinary[0], stocPacket);
  assert.equal(guest2ReceivedBinary.length, 1);
  assert.deepEqual(guest2ReceivedBinary[0], stocPacket);

  // 4. JSON handshake & signaling with server-stamped fromRole / peerId
  hostClient.send(
    JSON.stringify({
      type: "pack_manifest",
      packId: "roes-sample",
      fromRole: "spoofed",
      peerId: "spoofed",
    })
  );
  assert.equal(guest1ReceivedJson.length, 1);
  assert.equal(guest1ReceivedJson[0].type, "pack_manifest");
  assert.equal(guest1ReceivedJson[0].fromRole, "host");
  assert.equal(guest1ReceivedJson[0].peerId, "host");
  assert.equal(guest2ReceivedJson.length, 1);

  guest1Client.send(JSON.stringify({ type: "pack_trust_ack", accepted: true }));
  assert.equal(hostReceivedJson.length, 1);
  assert.equal(hostReceivedJson[0].type, "pack_trust_ack");
  assert.equal(hostReceivedJson[0].fromRole, "guest");
  assert.equal(hostReceivedJson[0].peerId, "guest-1");
  // guest-2 should NOT see guest-1's message
  assert.equal(guest2ReceivedJson.length, 1);

  // Targeted WebRTC signaling: host -> guest-2 only
  hostClient.send(
    JSON.stringify({ type: "rtc_offer", targetPeerId: "guest-2", sdp: "offer-sdp" })
  );
  assert.equal(guest2ReceivedJson.length, 2);
  assert.equal(guest2ReceivedJson[1].type, "rtc_offer");
  assert.equal(guest2ReceivedJson[1].fromRole, "host");
  assert.equal(guest1ReceivedJson.length, 1);

  guest2Client.send(
    JSON.stringify({ type: "rtc_answer", targetPeerId: "host", sdp: "answer-sdp" })
  );
  assert.equal(hostReceivedJson.length, 2);
  assert.equal(hostReceivedJson[1].type, "rtc_answer");
  assert.equal(hostReceivedJson[1].peerId, "guest-2");

  // 5. Peer disconnect notification
  guest1Client.close(1000, "client_leave");
  const hostLeave = hostReceivedJson.find((m) => m.type === "peer_left");
  const guest2Leave = guest2ReceivedJson.find((m) => m.type === "peer_left");
  assert.ok(hostLeave);
  assert.equal(hostLeave.fromRole, "server");
  assert.equal(hostLeave.peerId, "guest-1");
  assert.equal(hostLeave.hostConnected, true);
  assert.ok(guest2Leave);
  assert.equal(guest2Leave.peerId, "guest-1");

  // 6. Capacity limit up to 6 total connections (currently host + guest-2 = 2; add 4 more)
  for (let i = 0; i < 4; i++) {
    const res = await worker.fetch(
      new Request(`https://edge.example/room/${roomId}/ws?role=guest`, {
        headers: { Upgrade: "websocket" },
      }),
      env
    );
    assert.equal(res.status, 101);
  }
  const fullRes = await worker.fetch(
    new Request(`https://edge.example/room/${roomId}/ws?role=guest`, {
      headers: { Upgrade: "websocket" },
    }),
    env
  );
  assert.equal(fullRes.status, 409);

  // 7. 10-minute idle TTL alarm cleanup
  const alarmTs = state.getAlarm();
  const lastActivity = state.store.get("lastActivityAt");
  assert.equal(typeof alarmTs, "number");
  assert.equal(alarmTs - lastActivity, ROOM_IDLE_TTL_MS);

  // Simulate elapsed > 10 minutes
  await state.storage.put("lastActivityAt", Date.now() - ROOM_IDLE_TTL_MS - 1000);
  const roomDo = instances.get(roomId);
  await roomDo.alarm();

  assert.equal(hostClient.closed, true);
  assert.equal(hostClient.closeReason, "room_idle_timeout");
  assert.equal(guest2Client.closed, true);
  assert.equal(state.getDeleteAllCalls(), 1);
  assert.equal(roomDo.peers.size, 0);
});
