/// <reference types="vite/client" />

import {
  DEFAULT_PYODIDE_INDEX_URL,
  type WebAssetsStatus,
  type WorkerBootStage as WebBootStage,
  type WorkerIncomingMessage,
  type WorkerInitConfig,
  type WorkerOutgoingMessage,
  fromBase64,
  toBase64,
} from "../runtime/studioWorker";
import type { StorageQuotaInfo } from "../runtime/vfsStorage";
import {
  ApiError,
  DEFAULT_EDGE_PROXY_URL,
  type StudioCapabilities,
  type StudioRuntimeMode,
  type StudioTransport,
} from "./transport";

export type { WebBootStage, WebAssetsStatus };

export interface WebBootStatus {
  stage: WebBootStage;
  message: string;
  pct: number;
  ready: boolean;
  error: string | null;
  webAssets?: WebAssetsStatus;
  storageInfo?: StorageQuotaInfo;
}

export interface BrowserWorkerTransportOptions {
  pyodideIndexUrl?: string;
  runtimeBaseUrl?: string;
  assetsBaseUrl?: string;
  edgeProxyUrl?: string;
  capabilities?: Partial<StudioCapabilities>;
  createWorker?: () => Worker;
}

export const ART_PLACEHOLDER_DATA_URL =
  "data:image/svg+xml;charset=utf-8," +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="92" viewBox="0 0 64 92">' +
      '<rect width="64" height="92" rx="4" fill="#121826"/>' +
      '<rect x="4" y="4" width="56" height="84" rx="3" fill="none" stroke="#222d44" stroke-width="1.5"/>' +
      "</svg>"
  );

function readInlineDesktopToken(): string | null {
  const globalToken = (
    globalThis as { __EDOPRO_STUDIO_TOKEN__?: unknown }
  ).__EDOPRO_STUDIO_TOKEN__;
  if (typeof globalToken === "string") {
    const trimmed = globalToken.trim();
    if (trimmed && !trimmed.startsWith("__")) {
      return trimmed;
    }
  }
  if (typeof document === "undefined") return null;
  const meta = document.querySelector('meta[name="studio-token"]');
  const content = meta?.getAttribute("content")?.trim();
  if (content && !content.startsWith("__")) {
    return content;
  }
  return null;
}

/**
 * Detect whether the app should boot in Browser/Pyodide Web Mode rather than Desktop HTTP Mode.
 */
export function detectWebMode(): boolean {
  if (
    import.meta.env.VITE_STUDIO_MODE === "web" ||
    import.meta.env.MODE === "web"
  ) {
    return true;
  }

  if (typeof window !== "undefined") {
    const params = new URLSearchParams(window.location.search);
    const modeParam = params.get("mode")?.trim().toLowerCase();
    if (modeParam === "web") {
      return true;
    }
    if (modeParam === "desktop") {
      return false;
    }
  }

  if (readInlineDesktopToken() !== null) {
    return false;
  }

  if (!import.meta.env.DEV) {
    return true;
  }

  if (typeof window !== "undefined") {
    const host = window.location.hostname.toLowerCase();
    if (host !== "127.0.0.1" && host !== "localhost") {
      return true;
    }
  }

  return false;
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

function resolveDefaultPyodideIndexUrl(): string {
  if (typeof window !== "undefined") {
    const param = new URLSearchParams(window.location.search).get("pyodide")?.trim();
    if (param) {
      return new URL(param, window.location.href).href;
    }
  }
  const envUrl = (import.meta.env.VITE_PYODIDE_INDEX_URL as string | undefined)?.trim();
  if (envUrl) {
    return envUrl;
  }
  return DEFAULT_PYODIDE_INDEX_URL;
}

function resolveDefaultEdgeProxyUrl(): string {
  if (typeof window !== "undefined") {
    const params = new URLSearchParams(window.location.search);
    const param = (
      params.get("edge_proxy") ??
      params.get("edgeProxy") ??
      ""
    ).trim();
    if (param) {
      return param.replace(/\/+$/, "");
    }
  }
  const envUrl = (import.meta.env.VITE_EDGE_PROXY_URL as string | undefined)?.trim();
  return envUrl ? envUrl.replace(/\/+$/, "") : DEFAULT_EDGE_PROXY_URL;
}

function splitPathAndQuery(path: string): { cleanPath: string; query: string } {
  const qIdx = path.indexOf("?");
  if (qIdx === -1) {
    return { cleanPath: path, query: "" };
  }
  return {
    cleanPath: path.slice(0, qIdx),
    query: path.slice(qIdx + 1),
  };
}

function parseErrorPayload(
  status: number,
  jsonPayload: unknown,
  bodyB64: string | null
): Record<string, unknown> {
  if (jsonPayload && typeof jsonPayload === "object" && !Array.isArray(jsonPayload)) {
    return jsonPayload as Record<string, unknown>;
  }
  if (bodyB64) {
    try {
      const text = new TextDecoder().decode(fromBase64(bodyB64));
      if (text.trim()) {
        try {
          const parsed = JSON.parse(text) as unknown;
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            return parsed as Record<string, unknown>;
          }
        } catch {
          return { message: text };
        }
      }
    } catch {
      // Ignore malformed base64.
    }
  }
  return { error: `http_${status}`, message: `Request failed with HTTP ${status}` };
}

function buildApiError(status: number, parsed: Record<string, unknown>): ApiError {
  const errCode =
    typeof parsed.error === "string" ? parsed.error : `http_${status}`;
  const errMsg =
    typeof parsed.message === "string"
      ? parsed.message
      : `Request failed with HTTP ${status}`;
  return new ApiError(status, errCode, errMsg, parsed);
}

interface PendingRpc {
  method: string;
  path: string;
  resolve: (msg: Extract<WorkerOutgoingMessage, { type: "rpc_result" }>) => void;
  reject: (err: Error) => void;
}

const WORKER_RPC_LOG_LIMIT = 250;

function recordWorkerRpcTelemetry(entry: {
  method: string;
  path: string;
  status: number;
  ok: boolean;
  error: string | null;
  ts: number;
}): void {
  const g = globalThis as Record<string, unknown>;
  let log = g.__EDOPRO_WORKER_RPC_LOG__;
  if (!Array.isArray(log)) {
    log = [];
    g.__EDOPRO_WORKER_RPC_LOG__ = log;
  }
  (log as unknown[]).push(entry);
  if ((log as unknown[]).length > WORKER_RPC_LOG_LIMIT) {
    (log as unknown[]).splice(0, (log as unknown[]).length - WORKER_RPC_LOG_LIMIT);
  }
}

interface PendingStorageInfo {
  resolve: (info: StorageQuotaInfo) => void;
  reject: (err: Error) => void;
}

export class BrowserWorkerTransport implements StudioTransport {
  readonly mode: StudioRuntimeMode = "web";
  readonly capabilities: StudioCapabilities;

  private readonly initConfig: WorkerInitConfig;
  private readonly createWorkerFn: () => Worker;
  private worker: Worker | null = null;
  private bootPromise: Promise<void> | null = null;
  private bootStatus: WebBootStatus = {
    stage: "idle",
    message: "Preparing Browser Studio runtime...",
    pct: 0,
    ready: false,
    error: null,
  };

  private requestSeq = 0;
  private initResolve: (() => void) | null = null;
  private initReject: ((err: Error) => void) | null = null;
  private readonly pendingRpcs = new Map<string, PendingRpc>();
  private readonly pendingStorageInfo = new Map<string, PendingStorageInfo>();
  private readonly bootListeners = new Set<(status: WebBootStatus) => void>();

  private readonly artBlobCache = new Map<string, string>();
  private readonly artInFlight = new Map<string, Promise<string>>();
  private readonly artListeners = new Set<(endpoint: string, blobUrl: string) => void>();

  constructor(options: BrowserWorkerTransportOptions = {}) {
    const appBaseUrl = resolveAppBaseUrl();
    const runtimeBaseUrl =
      options.runtimeBaseUrl ?? new URL("runtime/", appBaseUrl).href;
    const assetsBaseUrl =
      options.assetsBaseUrl ?? new URL("assets/", appBaseUrl).href;
    const edgeProxyUrl = (
      options.edgeProxyUrl ?? resolveDefaultEdgeProxyUrl()
    ).replace(/\/+$/, "");

    this.initConfig = {
      pyodideIndexUrl: options.pyodideIndexUrl ?? resolveDefaultPyodideIndexUrl(),
      runtimeBaseUrl,
      assetsBaseUrl,
      edgeProxyUrl,
    };

    const baseCapabilities: StudioCapabilities = {
      mode: "web",
      canHostTcpRoom: false,
      canRunNativeTunnel: false,
      supportsWebDuels: true,
      supportsWebVerify: true,
      storageMode: "indexeddb",
      defaultEdgeProxyUrl: edgeProxyUrl,
    };

    this.capabilities = {
      ...baseCapabilities,
      ...options.capabilities,
      mode: "web",
    };

    this.createWorkerFn =
      options.createWorker ??
      (() =>
        new Worker(new URL("../runtime/studioWorker.ts", import.meta.url), {
          type: "module",
        }));
  }

  getBootStatus(): WebBootStatus {
    return { ...this.bootStatus };
  }

  onBootStatus(listener: (status: WebBootStatus) => void): () => void {
    this.bootListeners.add(listener);
    listener(this.getBootStatus());
    return () => {
      this.bootListeners.delete(listener);
    };
  }

  private updateBootStatus(patch: Partial<WebBootStatus>): void {
    this.bootStatus = {
      ...this.bootStatus,
      ...patch,
    };
    const snapshot = this.getBootStatus();
    for (const listener of this.bootListeners) {
      try {
        listener(snapshot);
      } catch {
        // Ignore subscriber errors.
      }
    }
  }

  private ensureWorker(): Worker {
    if (this.worker) {
      return this.worker;
    }
    const worker = this.createWorkerFn();
    worker.addEventListener("message", (event: MessageEvent<WorkerOutgoingMessage>) => {
      this.handleWorkerMessage(event.data);
    });
    worker.addEventListener("error", (event: ErrorEvent) => {
      const msg = event.message || "Studio Worker encountered an unexpected error";
      this.failPendingRequests(new Error(msg));
    });
    this.worker = worker;
    return worker;
  }

  private failPendingRequests(err: Error): void {
    if (this.initReject) {
      const reject = this.initReject;
      this.initResolve = null;
      this.initReject = null;
      reject(err);
    }
    this.updateBootStatus({
      stage: "error",
      ready: false,
      error: err.message,
      message: err.message,
    });
    for (const [id, pending] of this.pendingRpcs.entries()) {
      this.pendingRpcs.delete(id);
      recordWorkerRpcTelemetry({
        method: pending.method,
        path: pending.path,
        status: 500,
        ok: false,
        error: err.message,
        ts: Date.now(),
      });
      pending.reject(err);
    }
    for (const [id, pending] of this.pendingStorageInfo.entries()) {
      this.pendingStorageInfo.delete(id);
      pending.reject(err);
    }
  }

  private handleWorkerMessage(msg: WorkerOutgoingMessage): void {
    if (!msg || typeof msg !== "object") return;

    switch (msg.type) {
      case "boot_progress":
        this.updateBootStatus({
          stage: msg.stage,
          message: msg.message,
          pct: msg.pct,
          ready: msg.stage === "ready",
          error: msg.stage === "error" ? msg.error || msg.message : null,
        });
        break;

      case "init_result":
        if (msg.ok) {
          this.updateBootStatus({
            stage: "ready",
            message: "Browser Studio runtime ready",
            pct: 100,
            ready: true,
            error: null,
            webAssets: msg.webAssets,
            storageInfo: msg.storageInfo,
          });
          const resolve = this.initResolve;
          this.initResolve = null;
          this.initReject = null;
          resolve?.();
        } else {
          const errMsg = msg.error || "Failed to initialize Browser Studio Worker";
          this.updateBootStatus({
            stage: "error",
            message: errMsg,
            ready: false,
            error: errMsg,
          });
          const reject = this.initReject;
          this.initResolve = null;
          this.initReject = null;
          this.bootPromise = null;
          reject?.(new Error(errMsg));
        }
        break;

      case "rpc_result": {
        const pending = this.pendingRpcs.get(msg.id);
        if (!pending) return;
        this.pendingRpcs.delete(msg.id);
        recordWorkerRpcTelemetry({
          method: pending.method,
          path: pending.path,
          status: msg.status,
          ok: msg.ok,
          error: msg.error ?? null,
          ts: Date.now(),
        });
        pending.resolve(msg);
        break;
      }

      case "storage_info_result": {
        const pending = this.pendingStorageInfo.get(msg.id);
        if (!pending) return;
        this.pendingStorageInfo.delete(msg.id);
        if (msg.ok && msg.info) {
          this.updateBootStatus({ storageInfo: msg.info });
          pending.resolve(msg.info);
        } else {
          pending.reject(new Error(msg.error || "Failed to query storage info"));
        }
        break;
      }

      case "flush_vfs_result":
        break;
    }
  }

  ready(): Promise<void> {
    if (this.bootStatus.ready) {
      return Promise.resolve();
    }
    if (this.bootPromise) {
      return this.bootPromise;
    }

    this.updateBootStatus({
      stage: "starting",
      message: "Starting Browser Studio worker...",
      pct: 2,
      ready: false,
      error: null,
    });

    this.bootPromise = new Promise<void>((resolve, reject) => {
      this.initResolve = resolve;
      this.initReject = reject;
      try {
        const worker = this.ensureWorker();
        const initMsg: WorkerIncomingMessage = {
          type: "init",
          id: `init-${++this.requestSeq}`,
          config: this.initConfig,
        };
        worker.postMessage(initMsg);
      } catch (err) {
        const errorObj = err instanceof Error ? err : new Error(String(err));
        this.bootPromise = null;
        this.failPendingRequests(errorObj);
      }
    });

    return this.bootPromise;
  }

  async retryBoot(): Promise<void> {
    if (this.worker) {
      this.worker.terminate();
      this.worker = null;
    }
    this.bootPromise = null;
    this.initResolve = null;
    this.initReject = null;
    this.updateBootStatus({
      stage: "idle",
      message: "Retrying Browser Studio boot...",
      pct: 0,
      ready: false,
      error: null,
    });
    return this.ready();
  }

  private async dispatchRpc(
    method: string,
    path: string,
    bodyJson?: unknown,
    bodyB64?: string
  ): Promise<Extract<WorkerOutgoingMessage, { type: "rpc_result" }>> {
    await this.ready();
    const worker = this.ensureWorker();
    const { cleanPath, query } = splitPathAndQuery(path);
    const id = `rpc-${++this.requestSeq}`;
    const upperMethod = method.toUpperCase();

    const result = await new Promise<
      Extract<WorkerOutgoingMessage, { type: "rpc_result" }>
    >((resolve, reject) => {
      this.pendingRpcs.set(id, { method: upperMethod, path, resolve, reject });
      const msg: WorkerIncomingMessage = {
        type: "rpc",
        id,
        method: upperMethod,
        path: cleanPath,
        query,
        bodyJson,
        bodyB64,
      };
      worker.postMessage(msg);
    });

    if (
      upperMethod !== "GET" &&
      upperMethod !== "HEAD" &&
      result.status < 400 &&
      (cleanPath.startsWith("/api/creator/art") ||
        cleanPath.startsWith("/api/packs/") ||
        cleanPath === "/api/sync" ||
        cleanPath === "/api/rollback")
    ) {
      this.invalidateArtCache();
    }

    return result;
  }

  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const upperMethod = method.toUpperCase();
    const isMutation = upperMethod !== "GET" && upperMethod !== "HEAD";
    const result = await this.dispatchRpc(
      upperMethod,
      path,
      isMutation ? body : undefined,
      undefined
    );

    if (result.status >= 400) {
      const parsed = parseErrorPayload(result.status, result.json, result.bodyB64);
      throw buildApiError(result.status, parsed);
    }

    if (result.json !== null && result.json !== undefined) {
      return result.json as T;
    }

    if (result.bodyB64) {
      const text = new TextDecoder().decode(fromBase64(result.bodyB64));
      if (!text.trim()) {
        return {} as T;
      }
      try {
        return JSON.parse(text) as T;
      } catch {
        return { message: text } as T;
      }
    }

    return {} as T;
  }

  async requestBinary(
    method: string,
    path: string,
    body?: unknown
  ): Promise<{ bytes: Uint8Array; contentType: string }> {
    const upperMethod = method.toUpperCase();
    const isMutation = upperMethod !== "GET" && upperMethod !== "HEAD";
    let bodyJson: unknown = undefined;
    let bodyB64: string | undefined = undefined;

    if (isMutation && body !== undefined) {
      if (body instanceof Uint8Array) {
        bodyB64 = toBase64(body);
      } else if (body instanceof ArrayBuffer) {
        bodyB64 = toBase64(new Uint8Array(body));
      } else if (body instanceof Blob) {
        bodyB64 = toBase64(new Uint8Array(await body.arrayBuffer()));
      } else if (typeof body === "string") {
        bodyB64 = toBase64(new TextEncoder().encode(body));
      } else {
        bodyJson = body;
      }
    }

    const result = await this.dispatchRpc(upperMethod, path, bodyJson, bodyB64);
    if (result.status >= 400) {
      const parsed = parseErrorPayload(result.status, result.json, result.bodyB64);
      throw buildApiError(result.status, parsed);
    }

    if (result.isBinary && result.bodyB64 !== null) {
      return {
        bytes: fromBase64(result.bodyB64),
        contentType: result.contentType || "application/octet-stream",
      };
    }

    const jsonBytes = new TextEncoder().encode(
      JSON.stringify(result.json ?? {})
    );
    return {
      bytes: jsonBytes,
      contentType: result.contentType || "application/json",
    };
  }

  getArtUrl(pathOrEndpoint: string): string {
    if (/^(https?:|blob:|data:)/i.test(pathOrEndpoint)) {
      return pathOrEndpoint;
    }
    const cached = this.artBlobCache.get(pathOrEndpoint);
    if (cached) {
      return cached;
    }
    void this.prefetchArtUrl(pathOrEndpoint);
    return ART_PLACEHOLDER_DATA_URL;
  }

  prefetchArtUrl(pathOrEndpoint: string): Promise<string> {
    if (/^(https?:|blob:|data:)/i.test(pathOrEndpoint)) {
      return Promise.resolve(pathOrEndpoint);
    }
    const cached = this.artBlobCache.get(pathOrEndpoint);
    if (cached) {
      return Promise.resolve(cached);
    }
    const existing = this.artInFlight.get(pathOrEndpoint);
    if (existing) {
      return existing;
    }

    const promise = (async () => {
      try {
        const { bytes, contentType } = await this.requestBinary(
          "GET",
          pathOrEndpoint
        );
        const blob = new Blob([new Uint8Array(bytes)], {
          type: contentType || "image/png",
        });
        const blobUrl = URL.createObjectURL(blob);
        const prev = this.artBlobCache.get(pathOrEndpoint);
        if (prev && prev !== blobUrl) {
          URL.revokeObjectURL(prev);
        }
        this.artBlobCache.set(pathOrEndpoint, blobUrl);
        for (const listener of this.artListeners) {
          try {
            listener(pathOrEndpoint, blobUrl);
          } catch {
            // Ignore listener errors.
          }
        }
        return blobUrl;
      } catch {
        return ART_PLACEHOLDER_DATA_URL;
      } finally {
        this.artInFlight.delete(pathOrEndpoint);
      }
    })();

    this.artInFlight.set(pathOrEndpoint, promise);
    return promise;
  }

  subscribeArtCache(
    listener: (endpoint: string, blobUrl: string) => void
  ): () => void {
    this.artListeners.add(listener);
    return () => {
      this.artListeners.delete(listener);
    };
  }

  invalidateArtCache(prefix?: string): void {
    for (const [endpoint, blobUrl] of this.artBlobCache.entries()) {
      if (!prefix || endpoint.startsWith(prefix)) {
        URL.revokeObjectURL(blobUrl);
        this.artBlobCache.delete(endpoint);
      }
    }
  }

  async getStorageInfo(): Promise<StorageQuotaInfo> {
    await this.ready();
    const worker = this.ensureWorker();
    const id = `storage-${++this.requestSeq}`;
    return new Promise<StorageQuotaInfo>((resolve, reject) => {
      this.pendingStorageInfo.set(id, { resolve, reject });
      worker.postMessage({ type: "storage_info", id } satisfies WorkerIncomingMessage);
    });
  }

  setEdgeProxyUrl(edgeProxyUrl: string): void {
    const normalized = edgeProxyUrl.trim().replace(/\/+$/, "");
    this.initConfig.edgeProxyUrl = normalized;
    this.capabilities.defaultEdgeProxyUrl = normalized;
    if (this.worker) {
      this.worker.postMessage({
        type: "set_edge_proxy",
        edgeProxyUrl: normalized,
      } satisfies WorkerIncomingMessage);
    }
  }

  dispose(): void {
    this.invalidateArtCache();
    this.artInFlight.clear();
    this.artListeners.clear();
    this.bootListeners.clear();
    if (this.worker) {
      this.worker.terminate();
      this.worker = null;
    }
    this.bootPromise = null;
  }
}
