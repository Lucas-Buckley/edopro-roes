import {
  ProfileVfsStore,
  type StorageQuotaInfo,
  hydratePyodideProfileDir,
  scanPyodideProfileDir,
} from "./vfsStorage.ts";
import {
  type EmscriptenOcgModule,
  type WasmVerifyPayload,
  type WasmVerifyResult,
  initWasmVerifierBridge,
  verifyCardWithOcgWasmSync,
} from "./wasmVerifierBridge.ts";

export const DEFAULT_PYODIDE_INDEX_URL =
  "https://cdn.jsdelivr.net/pyodide/v0.27.4/full/";
export const PROFILE_VFS_DIR = "/studio_profile";
export const OFFICIAL_CACHE_DIR = "/studio_cache/official";
export const OFFICIAL_CDB_PATH = `${OFFICIAL_CACHE_DIR}/cards-web.cdb`;
export const OFFICIAL_LUA_CORE_DIR = `${OFFICIAL_CACHE_DIR}/lua_core`;
const OFFICIAL_ASSETS_CACHE_NAME = "edopro-studio-official-assets-v1";

export type WorkerBootStage =
  | "idle"
  | "starting"
  | "pyodide"
  | "packages"
  | "runtime"
  | "vfs"
  | "assets"
  | "bridges"
  | "ready"
  | "error";

export interface WorkerInitConfig {
  pyodideIndexUrl?: string;
  runtimeBaseUrl?: string;
  assetsBaseUrl?: string;
  edgeProxyUrl?: string;
  profileDir?: string;
}

export type WorkerIncomingMessage =
  | {
      type: "init";
      id?: string;
      config?: WorkerInitConfig;
    }
  | {
      type: "rpc";
      id: string;
      method: string;
      path: string;
      query?: string;
      bodyJson?: unknown;
      bodyB64?: string;
    }
  | {
      type: "storage_info";
      id: string;
    }
  | {
      type: "flush_vfs";
      id: string;
    }
  | {
      type: "set_edge_proxy";
      id?: string;
      edgeProxyUrl: string;
    };

export interface WebAssetsStatus {
  cdbReady: boolean;
  luaCoreReady: boolean;
  wasmReady: boolean;
}

export type WorkerOutgoingMessage =
  | {
      type: "boot_progress";
      stage: WorkerBootStage;
      message: string;
      pct: number;
      error?: string;
      webAssets?: WebAssetsStatus;
    }
  | {
      type: "init_result";
      id?: string;
      ok: boolean;
      error?: string;
      storageInfo?: StorageQuotaInfo;
      webAssets?: WebAssetsStatus;
    }
  | {
      type: "rpc_result";
      id: string;
      ok: boolean;
      status: number;
      contentType: string;
      isBinary: boolean;
      json: unknown;
      bodyB64: string | null;
      error?: string;
    }
  | {
      type: "storage_info_result";
      id: string;
      ok: boolean;
      info?: StorageQuotaInfo;
      error?: string;
    }
  | {
      type: "flush_vfs_result";
      id: string;
      ok: boolean;
      written?: number;
      deleted?: number;
      error?: string;
    };

interface PyProxyLike {
  toJs?: (options?: { dict_converter?: (entries: Iterable<[unknown, unknown]>) => unknown }) => unknown;
  destroy?: () => void;
}

interface PyodideEmscriptenFs {
  mkdir(path: string, mode?: number): unknown;
  mkdirTree?(path: string, mode?: number): unknown;
  readdir(path: string): string[];
  stat(path: string): { mode: number; size?: number; mtime?: Date | number };
  readFile(path: string, opts?: { encoding?: "binary" }): Uint8Array;
  writeFile(path: string, data: Uint8Array, opts?: { encoding?: "binary" }): void;
  isDir?(mode: number): boolean;
  isFile?(mode: number): boolean;
  analyzePath?(path: string): { exists: boolean };
}

interface PyodideInstanceLike {
  FS: PyodideEmscriptenFs;
  globals: {
    get(name: string): unknown;
    set(name: string, value: unknown): void;
  };
  loadPackage(packages: string | string[]): Promise<void>;
  runPython(code: string): unknown;
  runPythonAsync?(code: string): Promise<unknown>;
}

export interface WasmVerifyBridgeHandle {
  available: boolean;
  ocgcoreUrl: string;
  luaCoreDir: string;
  ensureModule: () => Promise<EmscriptenOcgModule>;
  verifyCard?: (payload: WasmVerifyPayload) => WasmVerifyResult;
}

interface WorkerGlobalScopeLike {
  postMessage(message: WorkerOutgoingMessage, transfer?: Transferable[]): void;
  addEventListener(
    type: "message",
    listener: (event: MessageEvent<WorkerIncomingMessage>) => void
  ): void;
}

const workerSelf = globalThis as unknown as WorkerGlobalScopeLike;
const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder();

const FORBIDDEN_XHR_HEADERS = new Set([
  "accept-charset",
  "accept-encoding",
  "access-control-request-headers",
  "access-control-request-method",
  "connection",
  "content-length",
  "cookie",
  "cookie2",
  "date",
  "dnt",
  "expect",
  "host",
  "keep-alive",
  "origin",
  "referer",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "user-agent",
  "via",
]);

const MUTATING_HTTP_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

interface WorkerState {
  pyodide: PyodideInstanceLike | null;
  vfsStore: ProfileVfsStore;
  profileDir: string;
  edgeProxyUrl: string;
  bootPromise: Promise<InitResultSummary> | null;
  flushPromise: Promise<{ written: number; deleted: number }> | null;
  flushRequestedAgain: boolean;
  wasmBridge: WasmVerifyBridgeHandle | null;
}

interface InitResultSummary {
  storageInfo: StorageQuotaInfo;
  webAssets: WebAssetsStatus;
}

const state: WorkerState = {
  pyodide: null,
  vfsStore: new ProfileVfsStore(),
  profileDir: PROFILE_VFS_DIR,
  edgeProxyUrl: "",
  bootPromise: null,
  flushPromise: null,
  flushRequestedAgain: false,
  wasmBridge: null,
};

function emitProgress(
  stage: WorkerBootStage,
  message: string,
  pct: number,
  error?: string,
  webAssets?: WebAssetsStatus
): void {
  workerSelf.postMessage({
    type: "boot_progress",
    stage,
    message,
    pct: Math.max(0, Math.min(100, Math.round(pct))),
    error,
    webAssets,
  });
}

function ensureTrailingSlash(url: string): string {
  const trimmed = url.trim();
  if (!trimmed) return "/";
  return trimmed.endsWith("/") ? trimmed : `${trimmed}/`;
}

function normalizeBaseUrl(url: string | undefined, fallback: string): string {
  const candidate = (url ?? "").trim() || fallback;
  return ensureTrailingSlash(candidate);
}

function resolveAssetsBaseUrl(
  runtimeBaseUrl: string,
  explicitAssetsBaseUrl?: string
): string {
  if (explicitAssetsBaseUrl && explicitAssetsBaseUrl.trim()) {
    return ensureTrailingSlash(explicitAssetsBaseUrl);
  }
  const rel = runtimeBaseUrl.endsWith("/runtime/") ? "../assets/" : "assets/";
  return ensureTrailingSlash(new URL(rel, runtimeBaseUrl).href);
}

function toBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.byteLength; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

function fromBase64(b64: string): Uint8Array {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function errorToMessage(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === "string") return err;
  try {
    return JSON.stringify(err);
  } catch {
    return String(err);
  }
}

function isForbiddenXhrHeader(headerName: string): boolean {
  const lower = headerName.trim().toLowerCase();
  if (!lower) return true;
  if (FORBIDDEN_XHR_HEADERS.has(lower)) return true;
  return lower.startsWith("proxy-") || lower.startsWith("sec-");
}

function coerceJsHeaders(rawHeaders: unknown): Record<string, string> {
  if (!rawHeaders) return {};
  const result: Record<string, string> = {};
  const proxy = rawHeaders as PyProxyLike;
  if (typeof proxy.toJs === "function") {
    const converted = proxy.toJs({
      dict_converter: Object.fromEntries,
    });
    if (converted && typeof converted === "object") {
      for (const [k, v] of Object.entries(converted as Record<string, unknown>)) {
        result[String(k)] = String(v ?? "");
      }
      return result;
    }
  }
  if (rawHeaders instanceof Map) {
    for (const [k, v] of rawHeaders.entries()) {
      result[String(k)] = String(v ?? "");
    }
    return result;
  }
  if (typeof rawHeaders === "object") {
    for (const [k, v] of Object.entries(rawHeaders as Record<string, unknown>)) {
      result[String(k)] = String(v ?? "");
    }
  }
  return result;
}

function coerceJsBodyBytes(rawBody: unknown): Uint8Array | null {
  if (rawBody == null) return null;
  if (rawBody instanceof Uint8Array) {
    return new Uint8Array(rawBody);
  }
  if (rawBody instanceof ArrayBuffer) {
    return new Uint8Array(rawBody);
  }
  if (typeof rawBody === "string") {
    return textEncoder.encode(rawBody);
  }
  const proxy = rawBody as PyProxyLike;
  if (typeof proxy.toJs === "function") {
    const converted = proxy.toJs();
    if (converted instanceof Uint8Array) {
      return new Uint8Array(converted);
    }
    if (converted instanceof ArrayBuffer) {
      return new Uint8Array(converted);
    }
    if (ArrayBuffer.isView(converted)) {
      return new Uint8Array(
        converted.buffer,
        converted.byteOffset,
        converted.byteLength
      );
    }
    if (typeof converted === "string") {
      return textEncoder.encode(converted);
    }
  }
  if (ArrayBuffer.isView(rawBody)) {
    return new Uint8Array(rawBody.buffer, rawBody.byteOffset, rawBody.byteLength);
  }
  return null;
}

/**
 * Determine whether an outbound URL requires routing through the Cloudflare edge CORS proxy.
 */
export function shouldRouteViaEdgeProxy(rawUrl: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return false;
  }
  const host = parsed.hostname.toLowerCase();
  const path = parsed.pathname;

  if (host === "github.com") {
    if (path.startsWith("/login/device/")) return true;
    if (path.startsWith("/login/oauth/")) return true;
    if (/^\/[^/]+\/[^/]+\/releases\/download\//.test(path)) return true;
    return false;
  }

  return (
    host === "objects.githubusercontent.com" ||
    host === "release-assets.githubusercontent.com" ||
    host === "uploads.github.com"
  );
}

function parseXhrResponseHeaders(raw: string): Record<string, string> {
  const headers: Record<string, string> = {};
  if (!raw) return headers;
  for (const line of raw.split(/\r?\n/)) {
    if (!line) continue;
    const colon = line.indexOf(":");
    if (colon <= 0) continue;
    const name = line.slice(0, colon).trim().toLowerCase();
    const val = line.slice(colon + 1).trim();
    if (!name) continue;
    headers[name] = name in headers ? `${headers[name]}, ${val}` : val;
  }
  return headers;
}

function jsonErrorHttpResponse(
  status: number,
  error: string,
  message: string
): { status: number; headers: Record<string, string>; body: Uint8Array } {
  return {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
    body: textEncoder.encode(JSON.stringify({ ok: false, error, message })),
  };
}

function executeSyncWorkerXhr(
  rawUrl: string,
  method: string,
  rawHeaders: unknown,
  rawBody: unknown,
  timeoutSec: number
): { status: number; headers: Record<string, string>; body: Uint8Array } {
  let targetUrl = String(rawUrl || "");
  if (shouldRouteViaEdgeProxy(targetUrl)) {
    const proxyBase = state.edgeProxyUrl.trim().replace(/\/+$/, "");
    if (!proxyBase) {
      return jsonErrorHttpResponse(
        503,
        "edge_proxy_required",
        `Edge proxy URL is not configured for CORS-restricted URL: ${targetUrl}`
      );
    }
    targetUrl = `${proxyBase}/proxy?url=${encodeURIComponent(targetUrl)}`;
  }

  const upperMethod = String(method || "GET").toUpperCase();
  const headers = coerceJsHeaders(rawHeaders);
  const bodyBytes = coerceJsBodyBytes(rawBody);

  const xhr = new XMLHttpRequest();
  xhr.open(upperMethod, targetUrl, false);
  xhr.responseType = "arraybuffer";

  if (typeof timeoutSec === "number" && Number.isFinite(timeoutSec) && timeoutSec > 0) {
    try {
      xhr.timeout = Math.round(timeoutSec * 1000);
    } catch {
      // Ignore if environment forbids setting timeout on sync XHR.
    }
  }

  for (const [key, value] of Object.entries(headers)) {
    if (isForbiddenXhrHeader(key)) {
      continue;
    }
    try {
      xhr.setRequestHeader(key, value);
    } catch {
      // Ignore browser-rejected header names safely.
    }
  }

  try {
    const sendPayload =
      upperMethod === "GET" || upperMethod === "HEAD" || !bodyBytes
        ? null
        : new Uint8Array(bodyBytes);
    xhr.send(sendPayload);
  } catch (err) {
    return jsonErrorHttpResponse(
      502,
      "network_error",
      `Worker XHR failed for ${targetUrl}: ${errorToMessage(err)}`
    );
  }

  const respHeaders = parseXhrResponseHeaders(xhr.getAllResponseHeaders());
  const rawResp = xhr.response;
  let respBytes: Uint8Array;
  if (rawResp instanceof ArrayBuffer) {
    respBytes = new Uint8Array(rawResp);
  } else if (typeof rawResp === "string") {
    respBytes = textEncoder.encode(rawResp);
  } else {
    respBytes = new Uint8Array(0);
  }

  return {
    status: xhr.status || 200,
    headers: respHeaders,
    body: respBytes,
  };
}

function ensureEmscriptenDir(fsModule: PyodideEmscriptenFs, dirPath: string): void {
  if (typeof fsModule.mkdirTree === "function") {
    try {
      fsModule.mkdirTree(dirPath);
      return;
    } catch {
      // Fallback to segment creation below.
    }
  }
  const segments = dirPath.split("/").filter(Boolean);
  let cur = "";
  for (const seg of segments) {
    cur += `/${seg}`;
    try {
      fsModule.stat(cur);
    } catch {
      try {
        fsModule.mkdir(cur);
      } catch {
        // Ignore if concurrently created.
      }
    }
  }
}

async function fetchBytesWithCache(url: string): Promise<Uint8Array | null> {
  const canCache = typeof caches !== "undefined";
  let cache: Cache | null = null;
  if (canCache) {
    try {
      cache = await caches.open(OFFICIAL_ASSETS_CACHE_NAME);
    } catch {
      cache = null;
    }
  }

  try {
    const resp = await fetch(url, { credentials: "same-origin" });
    if (resp.ok) {
      if (cache) {
        try {
          await cache.put(url, resp.clone());
        } catch {
          // Cache write failure is non-fatal.
        }
      }
      return new Uint8Array(await resp.arrayBuffer());
    }
  } catch {
    // Offline or network error; fall back to browser Cache API if present.
  }

  if (cache) {
    try {
      const cached = await cache.match(url);
      if (cached && cached.ok) {
        return new Uint8Array(await cached.arrayBuffer());
      }
    } catch {
      // Ignore cache read failures.
    }
  }

  return null;
}

async function gunzipBytes(
  compressed: Uint8Array,
  pyodide: PyodideInstanceLike
): Promise<Uint8Array> {
  if (typeof DecompressionStream !== "undefined") {
    const ds = new DecompressionStream("gzip");
    const stream = new Blob([new Uint8Array(compressed)])
      .stream()
      .pipeThrough(ds);
    const buffer = await new Response(stream).arrayBuffer();
    return new Uint8Array(buffer);
  }

  pyodide.globals.set("_studio_tmp_gz_bytes", new Uint8Array(compressed));
  const rawResult = pyodide.runPython(`
import gzip as _studio_gzip
_raw_gz = _studio_tmp_gz_bytes.to_py() if hasattr(_studio_tmp_gz_bytes, "to_py") else _studio_tmp_gz_bytes
_studio_gzip.decompress(bytes(_raw_gz))
`);
  pyodide.runPython("del _studio_tmp_gz_bytes, _raw_gz");
  const proxy = rawResult as PyProxyLike;
  try {
    const out = coerceJsBodyBytes(rawResult);
    return out ?? new Uint8Array(0);
  } finally {
    proxy?.destroy?.();
  }
}

interface OfficialAssetsManifest {
  cdb_gz?: { filename?: string };
  lua_core_zip?: { filename?: string };
}

async function loadAndStageOfficialWebAssets(
  pyodide: PyodideInstanceLike,
  assetsBaseUrl: string
): Promise<{
  cdbReady: boolean;
  luaCoreReady: boolean;
  luaCoreZipBytes: Uint8Array | null;
}> {
  const officialBase = ensureTrailingSlash(
    new URL("official/", assetsBaseUrl).href
  );
  const manifestBytes = await fetchBytesWithCache(
    new URL("web-assets-manifest.json", officialBase).href
  );
  if (!manifestBytes) {
    return { cdbReady: false, luaCoreReady: false, luaCoreZipBytes: null };
  }

  let manifest: OfficialAssetsManifest = {};
  try {
    manifest = JSON.parse(textDecoder.decode(manifestBytes)) as OfficialAssetsManifest;
  } catch {
    return { cdbReady: false, luaCoreReady: false, luaCoreZipBytes: null };
  }

  ensureEmscriptenDir(pyodide.FS, OFFICIAL_CACHE_DIR);
  ensureEmscriptenDir(pyodide.FS, OFFICIAL_LUA_CORE_DIR);

  let cdbReady = false;
  const cdbFilename = manifest.cdb_gz?.filename || "cards-web.cdb.gz";
  const cdbGzBytes = await fetchBytesWithCache(
    new URL(cdbFilename, officialBase).href
  );
  if (cdbGzBytes && cdbGzBytes.byteLength > 0) {
    try {
      const cdbRaw = await gunzipBytes(cdbGzBytes, pyodide);
      pyodide.FS.writeFile(OFFICIAL_CDB_PATH, new Uint8Array(cdbRaw), {
        encoding: "binary",
      });
      cdbReady = true;
    } catch {
      cdbReady = false;
    }
  }

  let luaCoreReady = false;
  const luaZipFilename = manifest.lua_core_zip?.filename || "lua-core.zip";
  const luaZipBytes = await fetchBytesWithCache(
    new URL(luaZipFilename, officialBase).href
  );
  if (luaZipBytes && luaZipBytes.byteLength > 0) {
    try {
      pyodide.globals.set("_studio_tmp_lua_zip", new Uint8Array(luaZipBytes));
      pyodide.globals.set("_studio_tmp_lua_dir", OFFICIAL_LUA_CORE_DIR);
      pyodide.runPython(`
import io as _studio_io, os as _studio_os, zipfile as _studio_zipfile
_studio_os.makedirs(_studio_tmp_lua_dir, exist_ok=True)
_raw_lua_zip = _studio_tmp_lua_zip.to_py() if hasattr(_studio_tmp_lua_zip, "to_py") else _studio_tmp_lua_zip
with _studio_zipfile.ZipFile(_studio_io.BytesIO(bytes(_raw_lua_zip))) as _zf:
    _zf.extractall(_studio_tmp_lua_dir)
del _studio_tmp_lua_zip, _studio_tmp_lua_dir, _raw_lua_zip
`);
      luaCoreReady = true;
    } catch {
      luaCoreReady = false;
    }
  }

  return {
    cdbReady,
    luaCoreReady,
    luaCoreZipBytes: luaCoreReady ? luaZipBytes : null,
  };
}

/**
 * Initialize ocgcore.wasm + lua-core.zip verifier bridge and register the Python
 * `studio.compiler.verifier.set_wasm_verifier_hook(...)` callback when assets exist.
 */
export async function registerWasmVerifyBridge(
  pyodide: PyodideInstanceLike,
  runtimeBaseUrl: string,
  luaCoreReady: boolean,
  assetsBaseUrl?: string,
  luaCoreZipBytes?: Uint8Array | null
): Promise<WasmVerifyBridgeHandle | null> {
  if (!luaCoreReady) {
    return null;
  }
  const resolvedAssetsBase = resolveAssetsBaseUrl(runtimeBaseUrl, assetsBaseUrl);
  const ocgcoreUrl = new URL("ocgcore.mjs", runtimeBaseUrl).href;
  const luaCoreZipUrl = new URL("official/lua-core.zip", resolvedAssetsBase).href;

  try {
    const { module } = await initWasmVerifierBridge({
      ocgcoreUrl,
      luaCoreZipUrl,
      luaCoreZipBytes: luaCoreZipBytes ?? undefined,
      locateFile: (path: string) => new URL(path, runtimeBaseUrl).href,
    });

    const handle: WasmVerifyBridgeHandle = {
      available: true,
      ocgcoreUrl,
      luaCoreDir: OFFICIAL_LUA_CORE_DIR,
      ensureModule: async () => module,
      verifyCard: verifyCardWithOcgWasmSync,
    };

    const wasmVerifyHook = (payloadJson: string): string => {
      const parsed = JSON.parse(payloadJson) as WasmVerifyPayload;
      const result = verifyCardWithOcgWasmSync(parsed);
      return JSON.stringify(result);
    };

    (globalThis as Record<string, unknown>).__EDOPRO_WASM_VERIFY_BRIDGE__ = handle;
    pyodide.globals.set("_studio_wasm_verify_bridge", handle);
    pyodide.globals.set("_studio_wasm_verify_json_fn", wasmVerifyHook);
    pyodide.runPython(`
import json as _studio_wasm_json
from studio.compiler.verifier import set_wasm_verifier_hook as _studio_set_wasm_verifier_hook

def _studio_wasm_verify_hook(payload):
    raw_res = _studio_wasm_verify_json_fn(_studio_wasm_json.dumps(payload, ensure_ascii=False))
    if isinstance(raw_res, str):
        return _studio_wasm_json.loads(raw_res)
    to_py = getattr(raw_res, "to_py", None)
    if callable(to_py):
        return to_py()
    return raw_res

_studio_set_wasm_verifier_hook(_studio_wasm_verify_hook)

_wasm_rt = globals().get("_studio_web_runtime")
if _wasm_rt is not None and hasattr(_wasm_rt, "set_wasm_verify_handler"):
    _wasm_rt.set_wasm_verify_handler(_studio_wasm_verify_bridge)
`);
    return handle;
  } catch {
    return null;
  }
}

async function flushVfsSnapshot(): Promise<{ written: number; deleted: number }> {
  if (state.flushPromise) {
    state.flushRequestedAgain = true;
    return state.flushPromise;
  }

  const runFlush = async (): Promise<{ written: number; deleted: number }> => {
    let lastDiff = { written: 0, deleted: 0 };
    do {
      state.flushRequestedAgain = false;
      if (!state.pyodide) break;
      const entries = scanPyodideProfileDir(state.pyodide.FS, state.profileDir);
      try {
        lastDiff = await state.vfsStore.saveSnapshot(entries);
      } catch {
        // Avoid crashing RPC responses if browser quota/IDB rejects transiently.
      }
    } while (state.flushRequestedAgain);
    return lastDiff;
  };

  state.flushPromise = runFlush().finally(() => {
    state.flushPromise = null;
  });
  return state.flushPromise;
}

async function bootRuntime(config: WorkerInitConfig): Promise<InitResultSummary> {
  const pyodideIndexUrl = normalizeBaseUrl(
    config.pyodideIndexUrl,
    DEFAULT_PYODIDE_INDEX_URL
  );
  const runtimeBaseUrl = normalizeBaseUrl(config.runtimeBaseUrl, "/runtime/");
  const assetsBaseUrl = resolveAssetsBaseUrl(runtimeBaseUrl, config.assetsBaseUrl);
  state.edgeProxyUrl = (config.edgeProxyUrl ?? "").trim().replace(/\/+$/, "");
  state.profileDir = (config.profileDir ?? PROFILE_VFS_DIR).trim() || PROFILE_VFS_DIR;

  emitProgress("starting", "Initializing Browser Studio worker...", 5);

  emitProgress("pyodide", "Loading Pyodide WebAssembly Python runtime...", 18);
  const pyodideEntryUrl = new URL("pyodide.mjs", pyodideIndexUrl).href;
  const pyodideMod = (await import(/* @vite-ignore */ pyodideEntryUrl)) as {
    loadPyodide?: (opts: { indexURL: string }) => Promise<PyodideInstanceLike>;
    default?: {
      loadPyodide?: (opts: { indexURL: string }) => Promise<PyodideInstanceLike>;
    };
  };
  const loadPyodideFn = pyodideMod.loadPyodide ?? pyodideMod.default?.loadPyodide;
  if (typeof loadPyodideFn !== "function") {
    throw new Error(`loadPyodide not found at ${pyodideEntryUrl}`);
  }
  const pyodide = await loadPyodideFn({ indexURL: pyodideIndexUrl });
  state.pyodide = pyodide;

  emitProgress("packages", "Loading SQLite package...", 38);
  await pyodide.loadPackage("sqlite3");

  emitProgress("runtime", "Fetching and mounting Studio Python bundle...", 54);
  const pkgUrl = new URL("studio_pkg.zip", runtimeBaseUrl).href;
  const pkgResp = await fetch(pkgUrl, { credentials: "same-origin" });
  if (!pkgResp.ok) {
    throw new Error(`Failed to fetch studio_pkg.zip (${pkgResp.status}) from ${pkgUrl}`);
  }
  const pkgBytes = new Uint8Array(await pkgResp.arrayBuffer());
  pyodide.globals.set("_studio_pkg_zip_bytes", pkgBytes);
  pyodide.runPython(`
import io as _studio_io, os as _studio_os, sys as _studio_sys, zipfile as _studio_zipfile
_studio_os.makedirs("/studio_pkg", exist_ok=True)
_raw_pkg_zip = _studio_pkg_zip_bytes.to_py() if hasattr(_studio_pkg_zip_bytes, "to_py") else _studio_pkg_zip_bytes
with _studio_zipfile.ZipFile(_studio_io.BytesIO(bytes(_raw_pkg_zip))) as _zf:
    _zf.extractall("/studio_pkg")
if "/studio_pkg" not in _studio_sys.path:
    _studio_sys.path.insert(0, "/studio_pkg")
del _studio_pkg_zip_bytes, _raw_pkg_zip
`);

  emitProgress("vfs", "Hydrating local IndexedDB profile storage...", 68);
  await state.vfsStore.requestPersistence();
  let vfsEntries = [] as Awaited<ReturnType<ProfileVfsStore["loadAllEntries"]>>;
  try {
    vfsEntries = await state.vfsStore.loadAllEntries();
  } catch {
    vfsEntries = [];
  }
  hydratePyodideProfileDir(pyodide.FS, state.profileDir, vfsEntries);

  emitProgress("assets", "Staging official card database & Lua core...", 80);
  const { cdbReady, luaCoreReady, luaCoreZipBytes } =
    await loadAndStageOfficialWebAssets(pyodide, assetsBaseUrl);

  emitProgress("bridges", "Connecting HTTP & WebAssembly Studio bridges...", 92);
  pyodide.globals.set("_studio_profile_dir", state.profileDir);
  pyodide.globals.set("_studio_js_http_handler", executeSyncWorkerXhr);
  pyodide.globals.set("_studio_web_cdb_path", cdbReady ? OFFICIAL_CDB_PATH : null);
  pyodide.globals.set(
    "_studio_web_lua_core_dir",
    luaCoreReady ? OFFICIAL_LUA_CORE_DIR : null
  );

  pyodide.runPython(`
import json as _studio_json
import os as _studio_os
_studio_os.environ["STUDIO_RUNTIME"] = "web"

from studio.web_runtime import WebStudioRuntime as _WebStudioRuntime

_studio_web_runtime = _WebStudioRuntime(
    _studio_profile_dir,
    session_token="web-worker",
    server_url="",
)
_studio_web_runtime.set_js_http_handler(_studio_js_http_handler)
if _studio_web_cdb_path is not None or _studio_web_lua_core_dir is not None:
    _studio_web_runtime.configure_web_assets(
        cards_cdb_path=_studio_web_cdb_path,
        scripts_dir=_studio_web_lua_core_dir,
    )

def _studio_worker_dispatch(method, path, query_string, body_payload):
    res = _studio_web_runtime.dispatch_api_request(
        method,
        path,
        query_string or "",
        body_payload,
    )
    return _studio_json.dumps(res, ensure_ascii=False)
`);

  state.wasmBridge = await registerWasmVerifyBridge(
    pyodide,
    runtimeBaseUrl,
    luaCoreReady,
    assetsBaseUrl,
    luaCoreZipBytes
  );

  // Persist initial profile structure if brand-new profile created files on boot.
  await flushVfsSnapshot();

  const storageInfo = await state.vfsStore.getStorageInfo();
  const webAssets: WebAssetsStatus = {
    cdbReady,
    luaCoreReady,
    wasmReady: Boolean(state.wasmBridge?.available),
  };

  emitProgress("ready", "Browser Studio runtime ready", 100, undefined, webAssets);
  return { storageInfo, webAssets };
}

async function handleInit(id: string | undefined, config: WorkerInitConfig): Promise<void> {
  try {
    if (!state.bootPromise) {
      state.bootPromise = bootRuntime(config).catch((err) => {
        state.bootPromise = null;
        throw err;
      });
    }
    const summary = await state.bootPromise;
    workerSelf.postMessage({
      type: "init_result",
      id,
      ok: true,
      storageInfo: summary.storageInfo,
      webAssets: summary.webAssets,
    });
  } catch (err) {
    const message = errorToMessage(err);
    emitProgress("error", `Browser runtime failed: ${message}`, 0, message);
    workerSelf.postMessage({
      type: "init_result",
      id,
      ok: false,
      error: message,
    });
  }
}

async function handleRpc(
  msg: Extract<WorkerIncomingMessage, { type: "rpc" }>
): Promise<void> {
  const { id, method, path, query = "", bodyJson, bodyB64 } = msg;
  try {
    if (!state.pyodide) {
      if (!state.bootPromise) {
        throw new Error("Studio Worker has not been initialized.");
      }
      await state.bootPromise;
    }
    const pyodide = state.pyodide;
    if (!pyodide) {
      throw new Error("Pyodide runtime is unavailable.");
    }

    const upperMethod = method.toUpperCase();
    let bodyArg: string | Uint8Array | null = null;
    if (typeof bodyB64 === "string" && bodyB64.length > 0) {
      bodyArg = fromBase64(bodyB64);
    } else if (bodyJson !== undefined) {
      bodyArg = JSON.stringify(bodyJson);
    }

    const dispatchFn = pyodide.globals.get("_studio_worker_dispatch") as
      | (((m: string, p: string, q: string, b: string | Uint8Array | null) => string) &
          PyProxyLike)
      | undefined;
    if (typeof dispatchFn !== "function") {
      throw new Error("_studio_worker_dispatch is not registered in Pyodide.");
    }

    let rawJsonStr: string;
    try {
      rawJsonStr = dispatchFn(upperMethod, path, query, bodyArg);
    } finally {
      dispatchFn.destroy?.();
    }
    const parsed = JSON.parse(rawJsonStr) as {
      status: number;
      content_type: string;
      is_binary: boolean;
      json: unknown;
      body_b64: string | null;
    };

    if (MUTATING_HTTP_METHODS.has(upperMethod)) {
      await flushVfsSnapshot();
    }

    workerSelf.postMessage({
      type: "rpc_result",
      id,
      ok: true,
      status: Number(parsed.status ?? 200),
      contentType: String(parsed.content_type ?? "application/json"),
      isBinary: Boolean(parsed.is_binary),
      json: parsed.json ?? null,
      bodyB64: parsed.body_b64 ?? null,
    });
  } catch (err) {
    workerSelf.postMessage({
      type: "rpc_result",
      id,
      ok: false,
      status: 500,
      contentType: "application/json",
      isBinary: false,
      json: {
        ok: false,
        error: "worker_rpc_error",
        message: errorToMessage(err),
      },
      bodyB64: null,
      error: errorToMessage(err),
    });
  }
}

if (typeof workerSelf.addEventListener === "function") {
  workerSelf.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object") return;

    switch (msg.type) {
      case "init":
        void handleInit(msg.id, msg.config ?? {});
        break;
      case "rpc":
        void handleRpc(msg);
        break;
      case "storage_info":
        void state.vfsStore
          .getStorageInfo()
          .then((info) => {
            workerSelf.postMessage({
              type: "storage_info_result",
              id: msg.id,
              ok: true,
              info,
            });
          })
          .catch((err) => {
            workerSelf.postMessage({
              type: "storage_info_result",
              id: msg.id,
              ok: false,
              error: errorToMessage(err),
            });
          });
        break;
      case "flush_vfs":
        void flushVfsSnapshot()
          .then((diff) => {
            workerSelf.postMessage({
              type: "flush_vfs_result",
              id: msg.id,
              ok: true,
              written: diff.written,
              deleted: diff.deleted,
            });
          })
          .catch((err) => {
            workerSelf.postMessage({
              type: "flush_vfs_result",
              id: msg.id,
              ok: false,
              error: errorToMessage(err),
            });
          });
        break;
      case "set_edge_proxy":
        state.edgeProxyUrl = (msg.edgeProxyUrl ?? "").trim().replace(/\/+$/, "");
        break;
    }
  });
}

export { toBase64, fromBase64 };
