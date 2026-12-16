export const DEFAULT_EDGE_PROXY_URL =
  "https://edopro-studio-edge.lucas-buckley.workers.dev";
export const DEFAULT_WEB_STUDIO_URL =
  "https://lucas-buckley.github.io/edopro-roes/";

export type StudioRuntimeMode = "desktop" | "web";

export interface StudioCapabilities {
  mode: StudioRuntimeMode;
  canHostTcpRoom: boolean;
  canRunNativeTunnel: boolean;
  supportsWebDuels: boolean;
  supportsWebVerify: boolean;
  storageMode: "filesystem" | "indexeddb";
  defaultEdgeProxyUrl: string;
}

export interface StudioTransport {
  readonly mode: StudioRuntimeMode;
  readonly capabilities: StudioCapabilities;
  ready(): Promise<void>;
  request<T>(method: string, path: string, body?: unknown): Promise<T>;
  requestBinary(
    method: string,
    path: string,
    body?: unknown
  ): Promise<{ bytes: Uint8Array; contentType: string }>;
  getArtUrl(pathOrEndpoint: string): string | Promise<string>;
}

export class ApiError extends Error {
  status: number;
  error: string;
  details: Record<string, unknown>;

  constructor(
    status: number,
    error: string,
    message: string,
    details: Record<string, unknown> = {}
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.error = error;
    this.details = details;
  }
}

export { ApiError as ApiRequestError };

export interface HttpTransportOptions {
  baseUrl?: string;
  capabilities?: Partial<StudioCapabilities>;
}

const DEFAULT_DESKTOP_CAPABILITIES: StudioCapabilities = {
  mode: "desktop",
  canHostTcpRoom: true,
  canRunNativeTunnel: true,
  supportsWebDuels: false,
  supportsWebVerify: false,
  storageMode: "filesystem",
  defaultEdgeProxyUrl: DEFAULT_EDGE_PROXY_URL,
};

function parseJsonPayload(text: string): Record<string, unknown> {
  if (!text.trim()) {
    return {};
  }
  try {
    return JSON.parse(text) as Record<string, unknown>;
  } catch {
    return { message: text };
  }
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

export class HttpTransport implements StudioTransport {
  readonly mode: StudioRuntimeMode = "desktop";
  readonly capabilities: StudioCapabilities;
  private readonly baseUrl: string;
  private cachedToken: string | null = null;
  private bootstrapPromise: Promise<string> | null = null;

  constructor(options: HttpTransportOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
    this.capabilities = {
      ...DEFAULT_DESKTOP_CAPABILITIES,
      ...options.capabilities,
      mode: "desktop",
    };
  }

  async ready(): Promise<void> {
    return;
  }

  private resolveUrl(pathOrEndpoint: string): string {
    if (
      !this.baseUrl ||
      /^(https?:|blob:|data:)/i.test(pathOrEndpoint)
    ) {
      return pathOrEndpoint;
    }
    const normalizedPath = pathOrEndpoint.startsWith("/")
      ? pathOrEndpoint
      : `/${pathOrEndpoint}`;
    return `${this.baseUrl}${normalizedPath}`;
  }

  private readInlineToken(): string | null {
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

  private async resolveStudioToken(forceRefresh = false): Promise<string> {
    if (!forceRefresh) {
      if (this.cachedToken) return this.cachedToken;
      const inline = this.readInlineToken();
      if (inline) {
        this.cachedToken = inline;
        return inline;
      }
    }

    if (!this.bootstrapPromise || forceRefresh) {
      this.bootstrapPromise = fetch(this.resolveUrl("/api/bootstrap"), {
        method: "GET",
        headers: { Accept: "application/json" },
      })
        .then(async (res) => {
          if (!res.ok) {
            throw new ApiError(
              res.status,
              "bootstrap_failed",
              `Failed to bootstrap Studio session (${res.status})`
            );
          }
          const data = (await res.json()) as { token?: string };
          if (!data.token) {
            throw new ApiError(
              500,
              "missing_token",
              "Server bootstrap did not return a session token"
            );
          }
          this.cachedToken = data.token;
          return data.token;
        })
        .finally(() => {
          this.bootstrapPromise = null;
        });
    }

    return this.bootstrapPromise;
  }

  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    return this.requestJsonInternal<T>(method, path, body, true);
  }

  private async requestJsonInternal<T>(
    method: string,
    path: string,
    body: unknown,
    retryAuth: boolean
  ): Promise<T> {
    const upperMethod = method.toUpperCase();
    const isMutation = upperMethod !== "GET" && upperMethod !== "HEAD";
    const headers: Record<string, string> = {
      Accept: "application/json",
    };

    if (isMutation) {
      const token = await this.resolveStudioToken(false);
      headers["X-Studio-Token"] = token;
      if (body !== undefined) {
        headers["Content-Type"] = "application/json";
      }
    }

    const res = await fetch(this.resolveUrl(path), {
      method: upperMethod,
      headers,
      body: body !== undefined && isMutation ? JSON.stringify(body) : undefined,
    });

    const text = await res.text();
    const parsed = parseJsonPayload(text);

    if (
      res.status === 403 &&
      isMutation &&
      retryAuth &&
      parsed.error === "missing_or_invalid_studio_token"
    ) {
      await this.resolveStudioToken(true);
      return this.requestJsonInternal<T>(upperMethod, path, body, false);
    }

    if (!res.ok) {
      throw buildApiError(res.status, parsed);
    }

    return parsed as T;
  }

  async requestBinary(
    method: string,
    path: string,
    body?: unknown
  ): Promise<{ bytes: Uint8Array; contentType: string }> {
    return this.requestBinaryInternal(method, path, body, true);
  }

  private async requestBinaryInternal(
    method: string,
    path: string,
    body: unknown,
    retryAuth: boolean
  ): Promise<{ bytes: Uint8Array; contentType: string }> {
    const upperMethod = method.toUpperCase();
    const isMutation = upperMethod !== "GET" && upperMethod !== "HEAD";
    const headers: Record<string, string> = {
      Accept: "*/*",
    };
    let serializedBody: BodyInit | undefined = undefined;

    if (isMutation) {
      const token = await this.resolveStudioToken(false);
      headers["X-Studio-Token"] = token;
      if (body !== undefined) {
        if (typeof body === "string") {
          serializedBody = body;
        } else if (body instanceof Uint8Array) {
          serializedBody = new Uint8Array(body);
        } else if (
          body instanceof ArrayBuffer ||
          body instanceof Blob ||
          body instanceof FormData
        ) {
          serializedBody = body;
        } else {
          headers["Content-Type"] = "application/json";
          serializedBody = JSON.stringify(body);
        }
      }
    }

    const res = await fetch(this.resolveUrl(path), {
      method: upperMethod,
      headers,
      body: serializedBody,
    });

    if (!res.ok) {
      const text = await res.text();
      const parsed = parseJsonPayload(text);
      if (
        res.status === 403 &&
        isMutation &&
        retryAuth &&
        parsed.error === "missing_or_invalid_studio_token"
      ) {
        await this.resolveStudioToken(true);
        return this.requestBinaryInternal(upperMethod, path, body, false);
      }
      throw buildApiError(res.status, parsed);
    }

    const buffer = await res.arrayBuffer();
    const contentType =
      res.headers.get("content-type") || "application/octet-stream";
    return {
      bytes: new Uint8Array(buffer),
      contentType,
    };
  }

  getArtUrl(pathOrEndpoint: string): string {
    return this.resolveUrl(pathOrEndpoint);
  }
}

let activeTransport: StudioTransport = new HttpTransport();

export function getStudioTransport(): StudioTransport {
  return activeTransport;
}

export function setStudioTransport(transport: StudioTransport): void {
  activeTransport = transport;
}

export function getStudioCapabilities(): StudioCapabilities {
  return activeTransport.capabilities;
}

export function isWebMode(): boolean {
  return activeTransport.mode === "web";
}
