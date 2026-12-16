import test from "node:test";
import assert from "node:assert/strict";

import {
  ProfileVfsStore,
  VFS_STORE_NAME,
  fnv1a32,
  hydratePyodideProfileDir,
  isDirectorySyncSupported,
  normalizeVfsPath,
  scanPyodideProfileDir,
  syncDirectoryToVfs,
  syncVfsToDirectory,
} from "../vfsStorage.ts";

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function encodeText(text) {
  return encoder.encode(text);
}

function createMockIndexedDB() {
  const databases = new Map();
  const stats = {
    openCalls: 0,
    transactions: [],
    putCalls: 0,
    deleteCalls: 0,
    clearCalls: 0,
  };

  function getOrCreateDb(name) {
    let dbState = databases.get(name);
    if (!dbState) {
      dbState = { stores: new Map() };
      databases.set(name, dbState);
    }
    return dbState;
  }

  function makeRequest() {
    return {
      result: undefined,
      error: null,
      onsuccess: null,
      onerror: null,
      onupgradeneeded: null,
    };
  }

  const factory = {
    open(name) {
      stats.openCalls += 1;
      const req = makeRequest();
      const dbState = getOrCreateDb(name);
      const needsUpgrade = dbState.stores.size === 0;

      const dbObj = {
        objectStoreNames: {
          contains(storeName) {
            return dbState.stores.has(storeName);
          },
        },
        createObjectStore(storeName) {
          if (!dbState.stores.has(storeName)) {
            dbState.stores.set(storeName, new Map());
          }
          return {};
        },
        close() {},
        onversionchange: null,
        onclose: null,
        transaction(storeName, mode = "readonly") {
          if (!dbState.stores.has(storeName)) {
            throw new Error(`Object store not found: ${storeName}`);
          }
          const txRecord = { storeName, mode, ops: 0 };
          stats.transactions.push(txRecord);

          const tx = {
            mode,
            error: null,
            oncomplete: null,
            onerror: null,
            onabort: null,
            objectStore(requestedName) {
              if (requestedName !== storeName) {
                throw new Error(`Unexpected store: ${requestedName}`);
              }
              const storeMap = dbState.stores.get(storeName);
              return {
                getAll() {
                  const opReq = makeRequest();
                  queueMicrotask(() => {
                    opReq.result = Array.from(storeMap.values()).map((rec) => ({
                      ...rec,
                      bytes: new Uint8Array(rec.bytes),
                    }));
                    opReq.onsuccess?.({ target: opReq });
                  });
                  return opReq;
                },
                put(record) {
                  if (mode !== "readwrite") {
                    throw new Error("Transaction is readonly");
                  }
                  stats.putCalls += 1;
                  txRecord.ops += 1;
                  const opReq = makeRequest();
                  const cloned = {
                    ...record,
                    bytes: new Uint8Array(record.bytes),
                  };
                  queueMicrotask(() => {
                    storeMap.set(record.path, cloned);
                    opReq.result = record.path;
                    opReq.onsuccess?.({ target: opReq });
                  });
                  return opReq;
                },
                delete(key) {
                  if (mode !== "readwrite") {
                    throw new Error("Transaction is readonly");
                  }
                  stats.deleteCalls += 1;
                  txRecord.ops += 1;
                  const opReq = makeRequest();
                  queueMicrotask(() => {
                    storeMap.delete(key);
                    opReq.result = undefined;
                    opReq.onsuccess?.({ target: opReq });
                  });
                  return opReq;
                },
                clear() {
                  if (mode !== "readwrite") {
                    throw new Error("Transaction is readonly");
                  }
                  stats.clearCalls += 1;
                  txRecord.ops += 1;
                  const opReq = makeRequest();
                  queueMicrotask(() => {
                    storeMap.clear();
                    opReq.result = undefined;
                    opReq.onsuccess?.({ target: opReq });
                  });
                  return opReq;
                },
              };
            },
          };

          // Complete transaction after two microtask turns so reads inside tx can queue writes.
          queueMicrotask(() => {
            queueMicrotask(() => {
              queueMicrotask(() => {
                tx.oncomplete?.({ target: tx });
              });
            });
          });

          return tx;
        },
      };

      queueMicrotask(() => {
        req.result = dbObj;
        if (needsUpgrade) {
          req.onupgradeneeded?.({ target: req });
        }
        req.onsuccess?.({ target: req });
      });

      return req;
    },
  };

  return { factory, stats, databases };
}

function createMockEmscriptenFs() {
  const S_IFDIR = 0o040000;
  const S_IFREG = 0o100000;
  const root = { kind: "dir", children: new Map() };

  function splitPath(p) {
    return p.split("/").filter(Boolean);
  }

  function resolveNode(p) {
    const parts = splitPath(p);
    let current = root;
    for (const part of parts) {
      if (current.kind !== "dir" || !current.children.has(part)) {
        return null;
      }
      current = current.children.get(part);
    }
    return current;
  }

  return {
    isDir(mode) {
      return (mode & 0o170000) === S_IFDIR;
    },
    isFile(mode) {
      return (mode & 0o170000) === S_IFREG;
    },
    stat(p) {
      const node = resolveNode(p);
      if (!node) {
        const err = new Error(`ENOENT: ${p}`);
        err.errno = 44;
        throw err;
      }
      return {
        mode: node.kind === "dir" ? S_IFDIR | 0o755 : S_IFREG | 0o644,
        size: node.kind === "file" ? node.bytes.byteLength : 0,
      };
    },
    mkdir(p) {
      const parts = splitPath(p);
      const name = parts.pop();
      const parent = resolveNode("/" + parts.join("/"));
      if (!parent || parent.kind !== "dir") {
        throw new Error(`ENOENT parent for ${p}`);
      }
      if (parent.children.has(name)) {
        const err = new Error(`EEXIST: ${p}`);
        err.code = "EEXIST";
        throw err;
      }
      parent.children.set(name, { kind: "dir", children: new Map() });
    },
    readdir(p) {
      const node = resolveNode(p);
      if (!node || node.kind !== "dir") {
        throw new Error(`ENOTDIR: ${p}`);
      }
      return [".", "..", ...node.children.keys()];
    },
    writeFile(p, data) {
      const parts = splitPath(p);
      const name = parts.pop();
      const parent = resolveNode("/" + parts.join("/"));
      if (!parent || parent.kind !== "dir") {
        throw new Error(`ENOENT parent for ${p}`);
      }
      parent.children.set(name, {
        kind: "file",
        bytes: new Uint8Array(data),
      });
    },
    readFile(p) {
      const node = resolveNode(p);
      if (!node || node.kind !== "file") {
        throw new Error(`ENOENT file: ${p}`);
      }
      return new Uint8Array(node.bytes);
    },
  };
}

function createMockDirectoryHandle(name = "studio_profile") {
  const entries = new Map();

  function makeFileHandle(fileName, initialBytes = new Uint8Array(0)) {
    let content = new Uint8Array(initialBytes);
    return {
      kind: "file",
      name: fileName,
      async getFile() {
        return {
          size: content.byteLength,
          async arrayBuffer() {
            return content.slice().buffer;
          },
        };
      },
      async createWritable() {
        let next = new Uint8Array(0);
        return {
          async write(data) {
            next = new Uint8Array(data);
          },
          async close() {
            content = next;
          },
        };
      },
    };
  }

  const dirHandle = {
    kind: "directory",
    name,
    async queryPermission() {
      return "granted";
    },
    async *entries() {
      for (const [k, v] of entries.entries()) {
        yield [k, v];
      }
    },
    async getDirectoryHandle(childName, options = {}) {
      const existing = entries.get(childName);
      if (existing) {
        if (existing.kind !== "directory") {
          throw new Error(`Not a directory: ${childName}`);
        }
        return existing;
      }
      if (!options.create) {
        throw new Error(`Directory not found: ${childName}`);
      }
      const created = createMockDirectoryHandle(childName);
      entries.set(childName, created);
      return created;
    },
    async getFileHandle(childName, options = {}) {
      const existing = entries.get(childName);
      if (existing) {
        if (existing.kind !== "file") {
          throw new Error(`Not a file: ${childName}`);
        }
        return existing;
      }
      if (!options.create) {
        throw new Error(`File not found: ${childName}`);
      }
      const created = makeFileHandle(childName);
      entries.set(childName, created);
      return created;
    },
    async removeEntry(childName) {
      entries.delete(childName);
    },
  };

  return dirHandle;
}

test("normalizeVfsPath and fnv1a32 handle valid and invalid paths", () => {
  assert.equal(normalizeVfsPath("./workspaces\\roes//pack.json/"), "workspaces/roes/pack.json");
  assert.equal(normalizeVfsPath("/state.json"), "state.json");
  assert.throws(() => normalizeVfsPath("../keys/creator_key.json"));
  assert.throws(() => normalizeVfsPath("decks/../../etc/passwd"));
  assert.notEqual(fnv1a32(encodeText("abc")), fnv1a32(encodeText("abd")));
});

test("ProfileVfsStore persistence and quota metadata", async () => {
  const { factory } = createMockIndexedDB();
  let persistedFlag = false;
  const store = new ProfileVfsStore({
    indexedDB: factory,
    storage: {
      async persist() {
        persistedFlag = true;
        return true;
      },
      async persisted() {
        return persistedFlag;
      },
      async estimate() {
        return { usage: 4096, quota: 1024 * 1024 * 50 };
      },
    },
  });

  const before = await store.getStorageInfo();
  assert.deepEqual(before, {
    persisted: false,
    usageBytes: 4096,
    quotaBytes: 52428800,
    backend: "indexeddb",
  });

  const granted = await store.requestPersistence();
  assert.equal(granted, true);

  const after = await store.getStorageInfo();
  assert.equal(after.persisted, true);
  assert.equal(after.backend, "indexeddb");

  const fallbackStore = new ProfileVfsStore({ indexedDB: factory, storage: null });
  assert.equal(await fallbackStore.requestPersistence(), false);
  assert.deepEqual(await fallbackStore.getStorageInfo(), {
    persisted: false,
    usageBytes: 0,
    quotaBytes: 0,
    backend: "indexeddb",
  });
});

test("ProfileVfsStore saveSnapshot performs incremental diff in one readwrite transaction", async () => {
  const { factory, stats, databases } = createMockIndexedDB();
  const store = new ProfileVfsStore({ indexedDB: factory });

  const initial = new Map([
    ["state.json", encodeText('{"active":"roes"}')],
    ["workspaces/roes/pack.json", encodeText('{"name":"ROES","v":1}')],
    ["decks/main.ydk", encodeText("#main\n10000001\n")],
  ]);

  const res1 = await store.saveSnapshot(initial);
  assert.deepEqual(res1, { written: 3, deleted: 0 });
  assert.equal(stats.transactions.length, 1);
  assert.equal(stats.transactions[0].mode, "readwrite");
  assert.equal(stats.transactions[0].storeName, VFS_STORE_NAME);
  assert.equal(stats.putCalls, 3);
  assert.equal(stats.deleteCalls, 0);

  // Saving identical bytes should write 0 and delete 0.
  const res2 = await store.saveSnapshot(new Map(initial));
  assert.deepEqual(res2, { written: 0, deleted: 0 });
  assert.equal(stats.transactions.length, 2);
  assert.equal(stats.putCalls, 3);
  assert.equal(stats.deleteCalls, 0);

  // Modify 1 file with SAME byte length ('{"name":"ROES","v":2}'), add 1 file, delete 1 file.
  const updated = new Map([
    ["state.json", encodeText('{"active":"roes"}')],
    ["workspaces/roes/pack.json", encodeText('{"name":"ROES","v":2}')],
    ["keys/creator_key.json", encodeText('{"kid":"k1"}')],
  ]);

  const res3 = await store.saveSnapshot(updated);
  assert.deepEqual(res3, { written: 2, deleted: 1 });
  assert.equal(stats.transactions.length, 3);
  assert.equal(stats.transactions[2].mode, "readwrite");
  assert.equal(stats.putCalls, 5);
  assert.equal(stats.deleteCalls, 1);

  const loaded = await store.loadAllEntries();
  assert.deepEqual(
    loaded.map((e) => e.path),
    ["keys/creator_key.json", "state.json", "workspaces/roes/pack.json"]
  );
  assert.equal(
    decoder.decode(loaded.find((e) => e.path === "workspaces/roes/pack.json").bytes),
    '{"name":"ROES","v":2}'
  );
  assert.ok(loaded.every((e) => typeof e.mtimeMs === "number" && e.mtimeMs > 0));

  // Verify DB actually deleted decks/main.ydk
  const rawStore = databases.get("edopro_studio_vfs_v1").stores.get(VFS_STORE_NAME);
  assert.equal(rawStore.has("decks/main.ydk"), false);

  await store.clearAll();
  assert.equal(stats.clearCalls, 1);
  assert.deepEqual(await store.loadAllEntries(), []);
});

test("Pyodide Emscripten FS hydrate and scan ignore dot entries and missing dirs", () => {
  const fs = createMockEmscriptenFs();

  // Scanning missing directory should not throw.
  const missing = scanPyodideProfileDir(fs, "/studio_profile");
  assert.equal(missing.size, 0);

  const inputEntries = [
    { path: "state.json", bytes: encodeText('{"ok":true}'), mtimeMs: 1 },
    {
      path: "workspaces/roes/pack.json",
      bytes: encodeText('{"cards":12}'),
      mtimeMs: 2,
    },
    { path: "decks/main.ydk", bytes: encodeText("#created\n12345\n"), mtimeMs: 3 },
  ];

  const count = hydratePyodideProfileDir(fs, "/studio_profile", inputEntries);
  assert.equal(count, 3);

  const scanned = scanPyodideProfileDir(fs, "/studio_profile");
  assert.equal(scanned.size, 3);
  assert.equal(decoder.decode(scanned.get("state.json")), '{"ok":true}');
  assert.equal(decoder.decode(scanned.get("workspaces/roes/pack.json")), '{"cards":12}');
  assert.equal(decoder.decode(scanned.get("decks/main.ydk")), "#created\n12345\n");
});

test("Directory sync helpers guard unavailable picker and mirror handles cleanly", async () => {
  // In headless Node without window.showDirectoryPicker:
  assert.equal(isDirectorySyncSupported(), false);
  const { factory } = createMockIndexedDB();
  const store = new ProfileVfsStore({ indexedDB: factory });

  await assert.rejects(() => syncDirectoryToVfs(null, store), /not supported/i);
  await assert.rejects(() => syncVfsToDirectory(store, null), /not supported/i);

  // Test with mock window.showDirectoryPicker detection:
  const prevWindow = globalThis.window;
  try {
    globalThis.window = { showDirectoryPicker: async () => createMockDirectoryHandle() };
    assert.equal(isDirectorySyncSupported(), true);
  } finally {
    if (prevWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = prevWindow;
    }
  }

  // Test round-trip mirror using mock DirectorySyncHandle:
  await store.saveSnapshot(
    new Map([
      ["state.json", encodeText('{"v":1}')],
      ["workspaces/roes/pack.json", encodeText('{"id":"roes"}')],
    ])
  );

  const dirHandle = createMockDirectoryHandle();
  // Seed an extraneous file that should be pruned when pruneExtraneous: true
  const stale = await dirHandle.getFileHandle("stale.txt", { create: true });
  const w = await stale.createWritable();
  await w.write(encodeText("old"));
  await w.close();

  const out1 = await syncVfsToDirectory(store, dirHandle, { pruneExtraneous: true });
  assert.deepEqual(out1, { written: 2, deleted: 1 });

  // Second mirror with no changes should skip writes
  const out2 = await syncVfsToDirectory(store, dirHandle, { pruneExtraneous: true });
  assert.deepEqual(out2, { written: 0, deleted: 0 });

  // Modify a file in directory handle and sync back to VFS
  const decksDir = await dirHandle.getDirectoryHandle("decks", { create: true });
  const ydkHandle = await decksDir.getFileHandle("main.ydk", { create: true });
  const ydkWriter = await ydkHandle.createWritable();
  await ydkWriter.write(encodeText("#main\n999\n"));
  await ydkWriter.close();

  const mirrored = await syncDirectoryToVfs(dirHandle, store);
  assert.equal(mirrored.entries.size, 3);
  assert.deepEqual({ written: mirrored.written, deleted: mirrored.deleted }, {
    written: 1,
    deleted: 0,
  });
  assert.equal(decoder.decode(mirrored.entries.get("decks/main.ydk")), "#main\n999\n");
});
