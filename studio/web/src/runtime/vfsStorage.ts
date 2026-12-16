export const VFS_DB_NAME = "edopro_studio_vfs_v1";
export const VFS_DB_VERSION = 1;
export const VFS_STORE_NAME = "edopro_studio_vfs_v1";

export interface VfsEntry {
  path: string;
  bytes: Uint8Array;
  mtimeMs: number;
}

export interface StorageQuotaInfo {
  persisted: boolean;
  usageBytes: number;
  quotaBytes: number;
  backend: "indexeddb";
}

export interface SnapshotDiffResult {
  written: number;
  deleted: number;
}

export interface StorageManagerLike {
  persist?: () => Promise<boolean>;
  persisted?: () => Promise<boolean>;
  estimate?: () => Promise<{ usage?: number; quota?: number }>;
}

export interface ProfileVfsStoreOptions {
  dbName?: string;
  storeName?: string;
  indexedDB?: IDBFactory | null;
  storage?: StorageManagerLike | null;
}

interface StoredVfsRecord {
  path: string;
  bytes: Uint8Array | ArrayBuffer;
  mtimeMs: number;
  size?: number;
  fnv1a?: number;
}

export interface EmscriptenStatLike {
  mode: number;
  size?: number;
  mtime?: Date | number;
}

export interface EmscriptenFsLike {
  mkdir(path: string, mode?: number): unknown;
  mkdirTree?(path: string, mode?: number): unknown;
  readdir(path: string): string[];
  stat(path: string): EmscriptenStatLike;
  readFile(path: string, opts?: { encoding?: "binary" }): Uint8Array;
  writeFile(path: string, data: Uint8Array, opts?: { encoding?: "binary" }): void;
  isDir?(mode: number): boolean;
  isFile?(mode: number): boolean;
  analyzePath?(path: string): { exists: boolean };
}

export interface FileWritableLike {
  write(data: Uint8Array): Promise<void>;
  close(): Promise<void>;
}

export interface FileSyncHandle {
  readonly kind: "file";
  readonly name: string;
  getFile(): Promise<{ arrayBuffer(): Promise<ArrayBuffer>; size?: number }>;
  createWritable(): Promise<FileWritableLike>;
}

export interface DirectorySyncHandle {
  readonly kind: "directory";
  readonly name: string;
  entries?: () => AsyncIterable<[string, DirectorySyncHandle | FileSyncHandle]>;
  values?: () => AsyncIterable<DirectorySyncHandle | FileSyncHandle>;
  getDirectoryHandle(
    name: string,
    options?: { create?: boolean }
  ): Promise<DirectorySyncHandle>;
  getFileHandle(
    name: string,
    options?: { create?: boolean }
  ): Promise<FileSyncHandle>;
  removeEntry?(name: string, options?: { recursive?: boolean }): Promise<void>;
  queryPermission?(descriptor?: {
    mode?: "read" | "readwrite";
  }): Promise<PermissionState>;
  requestPermission?(descriptor?: {
    mode?: "read" | "readwrite";
  }): Promise<PermissionState>;
}

export interface SyncDirectoryToVfsOptions {
  ignoreNames?: ReadonlySet<string>;
}

export interface SyncDirectoryToVfsResult extends SnapshotDiffResult {
  entries: Map<string, Uint8Array>;
}

export interface SyncVfsToDirectoryOptions {
  pruneExtraneous?: boolean;
  skipUnchanged?: boolean;
  ignoreNames?: ReadonlySet<string>;
}

const DEFAULT_IGNORED_NAMES = new Set<string>([".", "..", ".DS_Store", "Thumbs.db"]);
const S_IFMT = 0o170000;
const S_IFDIR = 0o040000;
const S_IFREG = 0o100000;

/**
 * Normalize a relative VFS path inside `/studio_profile`.
 * Rejects parent-directory traversal (`..`).
 */
export function normalizeVfsPath(rawPath: string): string {
  const unified = rawPath.replace(/\\/g, "/");
  const segments: string[] = [];
  for (const part of unified.split("/")) {
    if (!part || part === ".") {
      continue;
    }
    if (part === "..") {
      throw new Error(`Invalid VFS path (parent traversal is not allowed): ${rawPath}`);
    }
    segments.push(part);
  }
  return segments.join("/");
}

/**
 * Compute unsigned 32-bit FNV-1a hash of a byte buffer for fast diffing.
 */
export function fnv1a32(bytes: Uint8Array): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < bytes.byteLength; i += 1) {
    hash ^= bytes[i]!;
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
}

function toUint8Array(value: unknown): Uint8Array {
  if (value instanceof Uint8Array) {
    return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  }
  if (value instanceof ArrayBuffer) {
    return new Uint8Array(value);
  }
  if (ArrayBuffer.isView(value)) {
    return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  }
  return new Uint8Array(0);
}

function cloneBytes(bytes: Uint8Array): Uint8Array {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy;
}

function bytesEqual(a: Uint8Array, b: Uint8Array): boolean {
  if (a.byteLength !== b.byteLength) {
    return false;
  }
  for (let i = 0; i < a.byteLength; i += 1) {
    if (a[i] !== b[i]) {
      return false;
    }
  }
  return true;
}

function readAllRecords(store: IDBObjectStore): Promise<StoredVfsRecord[]> {
  return new Promise((resolve, reject) => {
    if (typeof store.getAll === "function") {
      const req = store.getAll();
      req.onsuccess = () => {
        resolve(Array.isArray(req.result) ? (req.result as StoredVfsRecord[]) : []);
      };
      req.onerror = () => {
        reject(req.error ?? new Error("Failed to read records from IndexedDB store."));
      };
      return;
    }

    const records: StoredVfsRecord[] = [];
    const cursorReq = store.openCursor();
    cursorReq.onsuccess = () => {
      const cursor = cursorReq.result;
      if (!cursor) {
        resolve(records);
        return;
      }
      records.push(cursor.value as StoredVfsRecord);
      cursor.continue();
    };
    cursorReq.onerror = () => {
      reject(cursorReq.error ?? new Error("Failed to iterate IndexedDB store."));
    };
  });
}

function waitForTransaction(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => {
      reject(tx.error ?? new Error("IndexedDB transaction failed."));
    };
    tx.onabort = () => {
      reject(tx.error ?? new Error("IndexedDB transaction aborted."));
    };
  });
}

export class ProfileVfsStore {
  private readonly dbName: string;
  private readonly storeName: string;
  private readonly indexedDBFactory: IDBFactory | null;
  private readonly storageManager: StorageManagerLike | null;
  private dbPromise: Promise<IDBDatabase> | null = null;

  constructor(options: ProfileVfsStoreOptions = {}) {
    this.dbName = options.dbName ?? VFS_DB_NAME;
    this.storeName = options.storeName ?? VFS_STORE_NAME;
    this.indexedDBFactory =
      options.indexedDB !== undefined
        ? options.indexedDB
        : typeof globalThis !== "undefined" && "indexedDB" in globalThis
          ? (globalThis.indexedDB ?? null)
          : null;
    this.storageManager =
      options.storage !== undefined
        ? options.storage
        : typeof navigator !== "undefined" && navigator.storage
          ? navigator.storage
          : null;
  }

  private openDatabase(): Promise<IDBDatabase> {
    if (this.dbPromise) {
      return this.dbPromise;
    }
    if (!this.indexedDBFactory) {
      return Promise.reject(
        new Error("IndexedDB is not available in this environment.")
      );
    }

    const factory = this.indexedDBFactory;
    this.dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
      const req = factory.open(this.dbName, VFS_DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(this.storeName)) {
          db.createObjectStore(this.storeName, { keyPath: "path" });
        }
      };
      req.onsuccess = () => {
        const db = req.result;
        db.onversionchange = () => {
          db.close();
          this.dbPromise = null;
        };
        db.onclose = () => {
          this.dbPromise = null;
        };
        resolve(db);
      };
      req.onerror = () => {
        this.dbPromise = null;
        reject(req.error ?? new Error(`Failed to open IndexedDB "${this.dbName}".`));
      };
    });

    return this.dbPromise;
  }

  async close(): Promise<void> {
    if (!this.dbPromise) {
      return;
    }
    const pending = this.dbPromise;
    this.dbPromise = null;
    try {
      const db = await pending;
      db.close();
    } catch {
      // Ignore failures if opening failed.
    }
  }

  async requestPersistence(): Promise<boolean> {
    const persistFn = this.storageManager?.persist;
    if (typeof persistFn !== "function") {
      return false;
    }
    try {
      return Boolean(await persistFn.call(this.storageManager));
    } catch {
      return false;
    }
  }

  async getStorageInfo(): Promise<StorageQuotaInfo> {
    let persisted = false;
    let usageBytes = 0;
    let quotaBytes = 0;

    const persistedFn = this.storageManager?.persisted;
    if (typeof persistedFn === "function") {
      try {
        persisted = Boolean(await persistedFn.call(this.storageManager));
      } catch {
        persisted = false;
      }
    }

    const estimateFn = this.storageManager?.estimate;
    if (typeof estimateFn === "function") {
      try {
        const estimate = await estimateFn.call(this.storageManager);
        if (typeof estimate?.usage === "number" && Number.isFinite(estimate.usage)) {
          usageBytes = Math.max(0, estimate.usage);
        }
        if (typeof estimate?.quota === "number" && Number.isFinite(estimate.quota)) {
          quotaBytes = Math.max(0, estimate.quota);
        }
      } catch {
        usageBytes = 0;
        quotaBytes = 0;
      }
    }

    return {
      persisted,
      usageBytes,
      quotaBytes,
      backend: "indexeddb",
    };
  }

  async loadAllEntries(): Promise<VfsEntry[]> {
    const db = await this.openDatabase();
    const tx = db.transaction(this.storeName, "readonly");
    const store = tx.objectStore(this.storeName);
    const recordsPromise = readAllRecords(store);
    const txDone = waitForTransaction(tx);
    const [records] = await Promise.all([recordsPromise, txDone]);

    const entries: VfsEntry[] = [];
    for (const record of records) {
      if (!record || typeof record.path !== "string") {
        continue;
      }
      const path = normalizeVfsPath(record.path);
      if (!path) {
        continue;
      }
      entries.push({
        path,
        bytes: cloneBytes(toUint8Array(record.bytes)),
        mtimeMs: typeof record.mtimeMs === "number" ? record.mtimeMs : 0,
      });
    }

    entries.sort((a, b) => a.path.localeCompare(b.path));
    return entries;
  }

  async saveSnapshot(entries: Map<string, Uint8Array>): Promise<SnapshotDiffResult> {
    const normalizedEntries = new Map<
      string,
      { bytes: Uint8Array; size: number; fnv1a: number }
    >();

    for (const [rawPath, rawBytes] of entries.entries()) {
      const path = normalizeVfsPath(rawPath);
      if (!path) {
        continue;
      }
      const bytes = cloneBytes(toUint8Array(rawBytes));
      normalizedEntries.set(path, {
        bytes,
        size: bytes.byteLength,
        fnv1a: fnv1a32(bytes),
      });
    }

    const db = await this.openDatabase();
    const tx = db.transaction(this.storeName, "readwrite");
    const store = tx.objectStore(this.storeName);
    const txDone = waitForTransaction(tx);

    const existingRecords = await readAllRecords(store);
    const existingByPath = new Map<string, StoredVfsRecord>();
    for (const record of existingRecords) {
      if (!record || typeof record.path !== "string") {
        continue;
      }
      const path = normalizeVfsPath(record.path);
      if (path) {
        existingByPath.set(path, record);
      }
    }

    let written = 0;
    let deleted = 0;

    for (const existingPath of existingByPath.keys()) {
      if (!normalizedEntries.has(existingPath)) {
        store.delete(existingPath);
        deleted += 1;
      }
    }

    const nowMs = Date.now();
    for (const [path, next] of normalizedEntries.entries()) {
      const prev = existingByPath.get(path);
      if (prev) {
        const prevBytes = toUint8Array(prev.bytes);
        const prevSize =
          typeof prev.size === "number" ? prev.size : prevBytes.byteLength;
        if (prevSize === next.size) {
          const prevHash =
            typeof prev.fnv1a === "number" ? prev.fnv1a : fnv1a32(prevBytes);
          if (prevHash === next.fnv1a && bytesEqual(prevBytes, next.bytes)) {
            continue;
          }
        }
      }

      const record: StoredVfsRecord = {
        path,
        bytes: next.bytes,
        mtimeMs: nowMs,
        size: next.size,
        fnv1a: next.fnv1a,
      };
      store.put(record);
      written += 1;
    }

    await txDone;
    return { written, deleted };
  }

  async clearAll(): Promise<void> {
    const db = await this.openDatabase();
    const tx = db.transaction(this.storeName, "readwrite");
    const store = tx.objectStore(this.storeName);
    const txDone = waitForTransaction(tx);
    store.clear();
    await txDone;
  }
}

function normalizePosixRoot(rootDir: string): string {
  const trimmed = rootDir.replace(/\\/g, "/").replace(/\/+$/, "");
  return trimmed || "/";
}

function joinPosix(base: string, child: string): string {
  if (base === "/") {
    return `/${child}`;
  }
  return `${base}/${child}`;
}

function dirnamePosix(fullPath: string): string {
  const idx = fullPath.lastIndexOf("/");
  if (idx <= 0) {
    return fullPath.startsWith("/") ? "/" : "";
  }
  return fullPath.slice(0, idx);
}

function isDirectoryMode(fsModule: EmscriptenFsLike, mode: number): boolean {
  if (typeof fsModule.isDir === "function") {
    return fsModule.isDir(mode);
  }
  return (mode & S_IFMT) === S_IFDIR;
}

function isFileMode(fsModule: EmscriptenFsLike, mode: number): boolean {
  if (typeof fsModule.isFile === "function") {
    return fsModule.isFile(mode);
  }
  return (mode & S_IFMT) === S_IFREG;
}

function statSafe(
  fsModule: EmscriptenFsLike,
  targetPath: string
): EmscriptenStatLike | null {
  try {
    return fsModule.stat(targetPath);
  } catch {
    return null;
  }
}

function ensureEmscriptenDir(fsModule: EmscriptenFsLike, dirPath: string): void {
  const normalized = normalizePosixRoot(dirPath);
  if (!normalized || normalized === "/") {
    return;
  }

  const existing = statSafe(fsModule, normalized);
  if (existing) {
    if (!isDirectoryMode(fsModule, existing.mode)) {
      throw new Error(`Cannot create directory "${normalized}": a file exists at that path.`);
    }
    return;
  }

  if (typeof fsModule.mkdirTree === "function") {
    try {
      fsModule.mkdirTree(normalized);
      return;
    } catch {
      const check = statSafe(fsModule, normalized);
      if (check && isDirectoryMode(fsModule, check.mode)) {
        return;
      }
    }
  }

  const isAbsolute = normalized.startsWith("/");
  const segments = normalized.split("/").filter(Boolean);
  let current = isAbsolute ? "" : ".";
  for (const segment of segments) {
    current =
      current === ""
        ? `/${segment}`
        : current === "."
          ? segment
          : `${current}/${segment}`;
    const st = statSafe(fsModule, current);
    if (st) {
      if (!isDirectoryMode(fsModule, st.mode)) {
        throw new Error(`Cannot create directory "${current}": a file exists at that path.`);
      }
      continue;
    }
    try {
      fsModule.mkdir(current);
    } catch (err) {
      const recheck = statSafe(fsModule, current);
      if (!recheck || !isDirectoryMode(fsModule, recheck.mode)) {
        throw err;
      }
    }
  }
}

/**
 * Populate a Pyodide Emscripten FS directory (e.g. `/studio_profile`) from VFS entries.
 */
export function hydratePyodideProfileDir(
  fsModule: EmscriptenFsLike,
  rootDir: string,
  entries: Iterable<VfsEntry> | Map<string, Uint8Array> | ReadonlyArray<VfsEntry>
): number {
  const normalizedRoot = normalizePosixRoot(rootDir);
  ensureEmscriptenDir(fsModule, normalizedRoot);

  let written = 0;
  if (entries instanceof Map) {
    for (const [rawPath, rawBytes] of entries.entries()) {
      const relPath = normalizeVfsPath(rawPath);
      if (!relPath) {
        continue;
      }
      const fullPath = joinPosix(normalizedRoot, relPath);
      ensureEmscriptenDir(fsModule, dirnamePosix(fullPath));
      fsModule.writeFile(fullPath, cloneBytes(toUint8Array(rawBytes)), {
        encoding: "binary",
      });
      written += 1;
    }
    return written;
  }

  for (const entry of entries) {
    const relPath = normalizeVfsPath(entry.path);
    if (!relPath) {
      continue;
    }
    const fullPath = joinPosix(normalizedRoot, relPath);
    ensureEmscriptenDir(fsModule, dirnamePosix(fullPath));
    fsModule.writeFile(fullPath, cloneBytes(toUint8Array(entry.bytes)), {
      encoding: "binary",
    });
    written += 1;
  }
  return written;
}

/**
 * Recursively scan a Pyodide Emscripten FS directory (e.g. `/studio_profile`)
 * into a normalized `Map<string, Uint8Array>` without failing on `.`, `..`, or missing dirs.
 */
export function scanPyodideProfileDir(
  fsModule: EmscriptenFsLike | null | undefined,
  rootDir: string
): Map<string, Uint8Array> {
  const result = new Map<string, Uint8Array>();
  if (!fsModule || !rootDir) {
    return result;
  }

  const normalizedRoot = normalizePosixRoot(rootDir);
  const rootStat = statSafe(fsModule, normalizedRoot);
  if (!rootStat || !isDirectoryMode(fsModule, rootStat.mode)) {
    return result;
  }

  const walk = (absDir: string, relDir: string): void => {
    let names: string[];
    try {
      names = fsModule.readdir(absDir);
    } catch {
      return;
    }

    for (const name of names) {
      if (!name || name === "." || name === "..") {
        continue;
      }
      const childAbs = joinPosix(absDir, name);
      const childRel = relDir ? `${relDir}/${name}` : name;
      const st = statSafe(fsModule, childAbs);
      if (!st) {
        continue;
      }
      if (isDirectoryMode(fsModule, st.mode)) {
        walk(childAbs, childRel);
      } else if (isFileMode(fsModule, st.mode)) {
        try {
          const bytes = fsModule.readFile(childAbs, { encoding: "binary" });
          const normalizedRel = normalizeVfsPath(childRel);
          if (normalizedRel) {
            result.set(normalizedRel, cloneBytes(toUint8Array(bytes)));
          }
        } catch {
          // Skip unreadable transient entries.
        }
      }
    }
  };

  walk(normalizedRoot, "");
  return result;
}

type ShowDirectoryPickerFn = (options?: {
  mode?: "read" | "readwrite";
}) => Promise<DirectorySyncHandle>;

function getShowDirectoryPicker(): ShowDirectoryPickerFn | null {
  if (typeof window === "undefined") {
    return null;
  }
  const win = window as unknown as { showDirectoryPicker?: unknown };
  if (typeof win.showDirectoryPicker !== "function") {
    return null;
  }
  return win.showDirectoryPicker as ShowDirectoryPickerFn;
}

/**
 * Returns true when Chrome/Edge File System Access API (`window.showDirectoryPicker`) is available.
 */
export function isDirectorySyncSupported(): boolean {
  return getShowDirectoryPicker() !== null;
}

export async function pickSyncDirectory(
  mode: "read" | "readwrite" = "readwrite"
): Promise<DirectorySyncHandle | null> {
  const picker = getShowDirectoryPicker();
  if (!picker) {
    return null;
  }
  try {
    return await picker({ mode });
  } catch (err) {
    if (
      err &&
      typeof err === "object" &&
      "name" in err &&
      (err as { name?: unknown }).name === "AbortError"
    ) {
      return null;
    }
    throw err;
  }
}

async function ensureDirectoryPermission(
  handle: DirectorySyncHandle,
  mode: "read" | "readwrite"
): Promise<void> {
  if (typeof handle.queryPermission === "function") {
    const state = await handle.queryPermission({ mode });
    if (state === "granted") {
      return;
    }
  }
  if (typeof handle.requestPermission === "function") {
    const requested = await handle.requestPermission({ mode });
    if (requested !== "granted") {
      throw new Error(`Directory permission "${mode}" was denied.`);
    }
  }
}

async function iterateDirectoryChildren(
  dirHandle: DirectorySyncHandle
): Promise<Array<DirectorySyncHandle | FileSyncHandle>> {
  const items: Array<DirectorySyncHandle | FileSyncHandle> = [];
  if (typeof dirHandle.entries === "function") {
    for await (const [, entry] of dirHandle.entries()) {
      items.push(entry);
    }
    return items;
  }
  if (typeof dirHandle.values === "function") {
    for await (const entry of dirHandle.values()) {
      items.push(entry);
    }
    return items;
  }
  throw new Error("Directory handle does not support entries() or values() iteration.");
}

async function collectDirectoryFiles(
  dirHandle: DirectorySyncHandle,
  prefix: string,
  ignoreNames: ReadonlySet<string>,
  out: Map<string, Uint8Array>
): Promise<void> {
  const children = await iterateDirectoryChildren(dirHandle);
  for (const child of children) {
    if (!child.name || ignoreNames.has(child.name)) {
      continue;
    }
    const relPath = prefix ? `${prefix}/${child.name}` : child.name;
    if (child.kind === "directory") {
      await collectDirectoryFiles(child, relPath, ignoreNames, out);
    } else if (child.kind === "file") {
      const file = await child.getFile();
      const buffer = await file.arrayBuffer();
      const normalized = normalizeVfsPath(relPath);
      if (normalized) {
        out.set(normalized, new Uint8Array(buffer));
      }
    }
  }
}

/**
 * Mirror files from a Chrome/Edge File System Access API directory handle into the IndexedDB VFS store.
 */
export async function syncDirectoryToVfs(
  directoryHandle?: DirectorySyncHandle | null,
  store?: ProfileVfsStore,
  options: SyncDirectoryToVfsOptions = {}
): Promise<SyncDirectoryToVfsResult> {
  let targetHandle = directoryHandle ?? null;
  if (!targetHandle) {
    const picker = getShowDirectoryPicker();
    if (!picker) {
      throw new Error(
        "File System Access API directory sync is not supported in this browser."
      );
    }
    targetHandle = await picker({ mode: "read" });
  }

  await ensureDirectoryPermission(targetHandle, "read");
  const ignoreNames = options.ignoreNames ?? DEFAULT_IGNORED_NAMES;
  const entries = new Map<string, Uint8Array>();
  await collectDirectoryFiles(targetHandle, "", ignoreNames, entries);

  if (!store) {
    return { entries, written: 0, deleted: 0 };
  }
  const diff = await store.saveSnapshot(entries);
  return {
    entries,
    written: diff.written,
    deleted: diff.deleted,
  };
}

async function resolveEntriesMap(
  source: ProfileVfsStore | Map<string, Uint8Array> | ReadonlyArray<VfsEntry>
): Promise<Map<string, Uint8Array>> {
  const result = new Map<string, Uint8Array>();
  if (source instanceof ProfileVfsStore) {
    const loaded = await source.loadAllEntries();
    for (const entry of loaded) {
      const path = normalizeVfsPath(entry.path);
      if (path) {
        result.set(path, cloneBytes(entry.bytes));
      }
    }
    return result;
  }
  if (source instanceof Map) {
    for (const [rawPath, bytes] of source.entries()) {
      const path = normalizeVfsPath(rawPath);
      if (path) {
        result.set(path, cloneBytes(toUint8Array(bytes)));
      }
    }
    return result;
  }
  for (const entry of source) {
    const path = normalizeVfsPath(entry.path);
    if (path) {
      result.set(path, cloneBytes(toUint8Array(entry.bytes)));
    }
  }
  return result;
}

async function pruneDirectoryExtras(
  dirHandle: DirectorySyncHandle,
  prefix: string,
  expectedPaths: ReadonlySet<string>,
  ignoreNames: ReadonlySet<string>
): Promise<number> {
  if (typeof dirHandle.removeEntry !== "function") {
    return 0;
  }
  let deleted = 0;
  const children = await iterateDirectoryChildren(dirHandle);
  for (const child of children) {
    if (!child.name || ignoreNames.has(child.name)) {
      continue;
    }
    const relPath = prefix ? `${prefix}/${child.name}` : child.name;
    if (child.kind === "file") {
      const normalized = normalizeVfsPath(relPath);
      if (normalized && !expectedPaths.has(normalized)) {
        await dirHandle.removeEntry(child.name);
        deleted += 1;
      }
    } else if (child.kind === "directory") {
      deleted += await pruneDirectoryExtras(child, relPath, expectedPaths, ignoreNames);
      const remaining = await iterateDirectoryChildren(child);
      const hasVisibleChildren = remaining.some(
        (entry) => entry.name && !ignoreNames.has(entry.name)
      );
      if (!hasVisibleChildren) {
        await dirHandle.removeEntry(child.name, { recursive: true });
      }
    }
  }
  return deleted;
}

/**
 * Mirror files from the VFS store (or snapshot map/entries) out to a Chrome/Edge directory handle.
 */
export async function syncVfsToDirectory(
  source: ProfileVfsStore | Map<string, Uint8Array> | ReadonlyArray<VfsEntry>,
  directoryHandle?: DirectorySyncHandle | null,
  options: SyncVfsToDirectoryOptions = {}
): Promise<SnapshotDiffResult> {
  let targetHandle = directoryHandle ?? null;
  if (!targetHandle) {
    const picker = getShowDirectoryPicker();
    if (!picker) {
      throw new Error(
        "File System Access API directory sync is not supported in this browser."
      );
    }
    targetHandle = await picker({ mode: "readwrite" });
  }

  await ensureDirectoryPermission(targetHandle, "readwrite");
  const entries = await resolveEntriesMap(source);
  const skipUnchanged = options.skipUnchanged !== false;
  let written = 0;

  for (const [relPath, bytes] of entries.entries()) {
    const parts = relPath.split("/").filter(Boolean);
    if (parts.length === 0) {
      continue;
    }
    const fileName = parts[parts.length - 1]!;
    let currentDir = targetHandle;
    for (let i = 0; i < parts.length - 1; i += 1) {
      currentDir = await currentDir.getDirectoryHandle(parts[i]!, { create: true });
    }

    if (skipUnchanged) {
      try {
        const existingHandle = await currentDir.getFileHandle(fileName, {
          create: false,
        });
        const existingFile = await existingHandle.getFile();
        if (
          existingFile.size === undefined ||
          existingFile.size === bytes.byteLength
        ) {
          const existingBytes = new Uint8Array(await existingFile.arrayBuffer());
          if (bytesEqual(existingBytes, bytes)) {
            continue;
          }
        }
      } catch {
        // File does not exist yet; proceed to create and write.
      }
    }

    const fileHandle = await currentDir.getFileHandle(fileName, { create: true });
    const writable = await fileHandle.createWritable();
    try {
      await writable.write(cloneBytes(bytes));
    } finally {
      await writable.close();
    }
    written += 1;
  }

  let deleted = 0;
  if (options.pruneExtraneous) {
    const expected = new Set(entries.keys());
    const ignoreNames = options.ignoreNames ?? DEFAULT_IGNORED_NAMES;
    deleted = await pruneDirectoryExtras(targetHandle, "", expected, ignoreNames);
  }

  return { written, deleted };
}
