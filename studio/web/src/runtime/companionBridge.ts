import {
  ApiError,
  getStudioTransport,
  type StudioTransport,
} from "../api/transport";

export const DEFAULT_COMPANION_PORTS = [7910, 8765, 17910] as const;

export interface CompanionDetectOptions {
  /** Explicit loopback base URL (e.g. "http://127.0.0.1:7910" or "http://localhost:7910") or port number. */
  target?: string | number;
  /** Candidate loopback ports to probe when target is omitted. */
  ports?: readonly number[];
  /** Per-probe timeout in milliseconds (default: 1200). */
  timeoutMs?: number;
  /** Whether to run an opaque no-cors probe to detect unpaired servers behind CORS blocks (default: true). */
  probeUnpairedReachability?: boolean;
}

export interface CompanionStatusResponse {
  ok: boolean;
  allow_companion: boolean;
  enabled: boolean;
  pairing_active: boolean;
  expires_at: number | null;
  paired_origins: string[];
  paired_count: number;
}

export interface CompanionDetectResult {
  detected: boolean;
  baseUrl: string | null;
  paired: boolean;
  pairingActive: boolean;
  status?: CompanionStatusResponse;
}

export interface CompanionPairResponse {
  ok: boolean;
  paired: boolean;
  origin: string;
  companion_token: string;
  expires_at: number;
  expires_in_seconds: number;
}

export interface CompanionProfileExportOptions {
  includeKeys?: boolean;
  includeWorkspaces?: boolean;
  includeDecks?: boolean;
  includeReplays?: boolean;
  passphrase?: string;
}

export interface CompanionProfileExportResponse {
  ok: boolean;
  filename: string;
  manifest: Record<string, unknown>;
  size_bytes: number;
  bundle_b64: string;
}

export interface CompanionProfileImportOptions {
  mode?: "merge" | "replace";
  passphrase?: string;
  overwriteExistingKeys?: boolean;
}

export interface CompanionProfileImportResponse {
  ok: boolean;
  mode?: string;
  [key: string]: unknown;
}

export interface CompanionSyncOptions
  extends CompanionProfileExportOptions,
    CompanionProfileImportOptions {
  /** Override local WebStudio transport (defaults to getStudioTransport()). */
  localTransport?: StudioTransport;
}

export interface CompanionSyncResult {
  ok: boolean;
  direction: "pull" | "push";
  baseUrl: string;
  exportResult: CompanionProfileExportResponse;
  importResult: CompanionProfileImportResponse;
}

export interface CompanionBridgeClientOptions {
  /** Optional initial loopback base URL or port number. */
  baseUrl?: string | number;
  /** Optional custom fetch implementation (useful in tests). */
  fetchFn?: typeof fetch;
  /** Optional default timeout in ms (default: 15000). */
  requestTimeoutMs?: number;
}

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

/**
 * Normalize and validate a loopback-only companion URL or port number.
 * Rejects any non-loopback or non-HTTP(S) URL so companion tokens never leave localhost.
 */
export function normalizeCompanionBaseUrl(urlOrPort: string | number): string {
  if (typeof urlOrPort === "number") {
    if (!Number.isInteger(urlOrPort) || urlOrPort < 1 || urlOrPort > 65535) {
      throw new Error(`Invalid companion port: ${String(urlOrPort)}`);
    }
    return `http://127.0.0.1:${urlOrPort}`;
  }

  const trimmed = String(urlOrPort || "").trim();
  if (!trimmed) {
    throw new Error("Companion URL or port is required");
  }
  if (/^\d{1,5}$/.test(trimmed)) {
    return normalizeCompanionBaseUrl(Number(trimmed));
  }

  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : `http://${trimmed}`;

  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    throw new Error(`Invalid companion URL: ${urlOrPort}`);
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`Unsupported companion protocol: ${parsed.protocol}`);
  }
  const hostname = parsed.hostname.toLowerCase();
  if (!LOOPBACK_HOSTS.has(hostname)) {
    throw new Error(
      `Companion bridge only connects to loopback addresses (got ${parsed.hostname})`
    );
  }
  if (parsed.username || parsed.password) {
    throw new Error("Companion URL must not contain credentials");
  }
  if (!parsed.port) {
    throw new Error("Companion URL must include an explicit loopback port");
  }
  return `${parsed.protocol}//${parsed.host}`;
}

function parseJsonObject(text: string): Record<string, unknown> {
  if (!text.trim()) {
    return {};
  }
  try {
    const parsed = JSON.parse(text) as unknown;
    return typeof parsed === "object" && parsed !== null
      ? (parsed as Record<string, unknown>)
      : { value: parsed };
  } catch {
    return { message: text };
  }
}

function toApiError(status: number, parsed: Record<string, unknown>): ApiError {
  const errCode =
    typeof parsed.error === "string" ? parsed.error : `http_${status}`;
  const errMsg =
    typeof parsed.message === "string"
      ? parsed.message
      : `Companion request failed with HTTP ${status}`;
  return new ApiError(status, errCode, errMsg, parsed);
}

/**
 * Browser-side client for pairing with and syncing against a local EDOPro Desktop Studio instance.
 */
export class CompanionBridgeClient {
  private baseUrl: string | null = null;
  private companionToken: string | null = null;
  private tokenExpiresAt: number | null = null;
  private readonly fetchImpl: typeof fetch;
  private readonly requestTimeoutMs: number;

  constructor(options: CompanionBridgeClientOptions = {}) {
    if (options.baseUrl !== undefined) {
      this.baseUrl = normalizeCompanionBaseUrl(options.baseUrl);
    }
    this.fetchImpl = options.fetchFn ?? fetch.bind(globalThis);
    this.requestTimeoutMs = options.requestTimeoutMs ?? 15000;
  }

  getBaseUrl(): string | null {
    return this.baseUrl;
  }

  setBaseUrl(urlOrPort: string | number): string {
    const normalized = normalizeCompanionBaseUrl(urlOrPort);
    if (this.baseUrl !== normalized) {
      this.clearPairing();
    }
    this.baseUrl = normalized;
    return normalized;
  }

  getToken(): string | null {
    if (
      this.companionToken &&
      this.tokenExpiresAt !== null &&
      Date.now() / 1000 >= this.tokenExpiresAt
    ) {
      this.clearPairing();
    }
    return this.companionToken;
  }

  isPaired(): boolean {
    return Boolean(this.baseUrl && this.getToken());
  }

  clearPairing(): void {
    this.companionToken = null;
    this.tokenExpiresAt = null;
  }

  private async fetchWithTimeout(
    url: string,
    init: RequestInit,
    timeoutMs: number
  ): Promise<Response> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await this.fetchImpl(url, {
        ...init,
        signal: controller.signal,
      });
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Probe localhost/127.0.0.1 for a running Desktop Studio instance.
   */
  async detect(
    options: CompanionDetectOptions = {}
  ): Promise<CompanionDetectResult> {
    const timeoutMs = options.timeoutMs ?? 1200;
    const probeUnpaired = options.probeUnpairedReachability ?? true;
    const candidates: string[] = [];

    if (options.target !== undefined) {
      candidates.push(normalizeCompanionBaseUrl(options.target));
    } else if (this.baseUrl) {
      candidates.push(this.baseUrl);
    } else {
      const ports = options.ports ?? DEFAULT_COMPANION_PORTS;
      for (const port of ports) {
        candidates.push(normalizeCompanionBaseUrl(port));
      }
    }

    for (const candidateUrl of candidates) {
      const activeToken =
        this.baseUrl === candidateUrl ? this.getToken() : null;
      if (activeToken) {
        try {
          const statusRes = await this.fetchWithTimeout(
            `${candidateUrl}/api/companion/status`,
            {
              method: "GET",
              headers: {
                Accept: "application/json",
                "X-Companion-Token": activeToken,
              },
            },
            timeoutMs
          );
          if (statusRes.ok) {
            const status = (await statusRes.json()) as CompanionStatusResponse;
            this.baseUrl = candidateUrl;
            return {
              detected: true,
              baseUrl: candidateUrl,
              paired: true,
              pairingActive: Boolean(status.pairing_active),
              status,
            };
          }
          if (statusRes.status === 403) {
            this.clearPairing();
          }
        } catch {
          // Fall through to unpaired preflight probe.
        }
      }

      try {
        const preflightRes = await this.fetchWithTimeout(
          `${candidateUrl}/api/companion/pair`,
          {
            method: "OPTIONS",
            headers: {
              Accept: "application/json",
            },
          },
          timeoutMs
        );
        if (preflightRes.ok || preflightRes.status === 204) {
          this.baseUrl = candidateUrl;
          return {
            detected: true,
            baseUrl: candidateUrl,
            paired: false,
            pairingActive: true,
          };
        }
        if (preflightRes.status === 403) {
          this.baseUrl = candidateUrl;
          return {
            detected: true,
            baseUrl: candidateUrl,
            paired: false,
            pairingActive: false,
          };
        }
      } catch {
        if (probeUnpaired) {
          try {
            const healthRes = await this.fetchWithTimeout(
              `${candidateUrl}/api/health`,
              {
                method: "GET",
                mode: "no-cors",
              },
              timeoutMs
            );
            if (healthRes.type === "opaque" || healthRes.ok) {
              this.baseUrl = candidateUrl;
              return {
                detected: true,
                baseUrl: candidateUrl,
                paired: false,
                pairingActive: false,
              };
            }
          } catch {
            // Port is unreachable.
          }
        }
      }
    }

    return {
      detected: false,
      baseUrl: null,
      paired: false,
      pairingActive: false,
    };
  }

  /**
   * Submit a user-entered 6-digit pairing code to `/api/companion/pair`.
   */
  async pair(
    pairingCode: string,
    target?: string | number
  ): Promise<CompanionPairResponse> {
    const code = String(pairingCode || "").trim();
    if (!/^\d{6}$/.test(code)) {
      throw new ApiError(
        400,
        "invalid_pairing_code_format",
        "Pairing code must be a 6-digit number"
      );
    }

    const resolvedUrl =
      target !== undefined ? normalizeCompanionBaseUrl(target) : this.baseUrl;
    if (!resolvedUrl) {
      throw new ApiError(
        400,
        "missing_companion_url",
        "No Desktop Studio companion URL configured or detected"
      );
    }

    const res = await this.fetchWithTimeout(
      `${resolvedUrl}/api/companion/pair`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ pairing_code: code }),
      },
      this.requestTimeoutMs
    );

    const parsed = parseJsonObject(await res.text());
    if (!res.ok) {
      throw toApiError(res.status, parsed);
    }

    const pairRes = parsed as unknown as CompanionPairResponse;
    if (!pairRes.companion_token) {
      throw new ApiError(
        500,
        "missing_companion_token",
        "Desktop Studio did not return a companion_token"
      );
    }

    this.baseUrl = resolvedUrl;
    this.companionToken = pairRes.companion_token;
    this.tokenExpiresAt =
      typeof pairRes.expires_at === "number" ? pairRes.expires_at : null;
    return pairRes;
  }

  /**
   * Perform an authenticated JSON request to the paired Desktop Studio instance.
   */
  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const token = this.getToken();
    if (!this.baseUrl || !token) {
      throw new ApiError(
        401,
        "companion_not_paired",
        "Desktop Studio companion is not paired"
      );
    }

    const upperMethod = method.toUpperCase();
    const normalizedPath = path.startsWith("/") ? path : `/${path}`;
    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-Companion-Token": token,
    };
    const isMutation = upperMethod !== "GET" && upperMethod !== "HEAD";
    if (isMutation && body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    const res = await this.fetchWithTimeout(
      `${this.baseUrl}${normalizedPath}`,
      {
        method: upperMethod,
        headers,
        body:
          isMutation && body !== undefined ? JSON.stringify(body) : undefined,
      },
      this.requestTimeoutMs
    );

    const parsed = parseJsonObject(await res.text());
    if (!res.ok) {
      if (
        res.status === 403 &&
        (parsed.error === "invalid_companion_token" ||
          parsed.error === "companion_origin_forbidden")
      ) {
        this.clearPairing();
      }
      throw toApiError(res.status, parsed);
    }

    return parsed as T;
  }

  async getStatus(): Promise<CompanionStatusResponse> {
    return this.request<CompanionStatusResponse>(
      "GET",
      "/api/companion/status"
    );
  }

  async exportDesktopProfile(
    options: CompanionProfileExportOptions = {}
  ): Promise<CompanionProfileExportResponse> {
    return this.request<CompanionProfileExportResponse>(
      "POST",
      "/api/profile/export",
      {
        include_keys: options.includeKeys ?? true,
        include_workspaces: options.includeWorkspaces ?? true,
        include_decks: options.includeDecks ?? true,
        include_replays: options.includeReplays ?? true,
        include_auth_token: false,
        ...(options.passphrase ? { passphrase: options.passphrase } : {}),
      }
    );
  }

  async importToDesktopProfile(
    bundleB64: string,
    options: CompanionProfileImportOptions = {}
  ): Promise<CompanionProfileImportResponse> {
    return this.request<CompanionProfileImportResponse>(
      "POST",
      "/api/profile/import",
      {
        bundle_b64: bundleB64,
        mode: options.mode ?? "merge",
        overwrite_existing_keys: options.overwriteExistingKeys ?? false,
        ...(options.passphrase ? { passphrase: options.passphrase } : {}),
      }
    );
  }

  /**
   * 1-click live pull: export profile/decks/workspace bundle from Desktop Studio
   * and import it into the browser Website's local WebStudio runtime.
   */
  async pullFromDesktop(
    options: CompanionSyncOptions = {}
  ): Promise<CompanionSyncResult> {
    const localTransport = options.localTransport ?? getStudioTransport();
    await localTransport.ready();

    const exportResult = await this.exportDesktopProfile({
      includeKeys: options.includeKeys,
      includeWorkspaces: options.includeWorkspaces,
      includeDecks: options.includeDecks,
      includeReplays: options.includeReplays,
      passphrase: options.passphrase,
    });

    const importResult =
      await localTransport.request<CompanionProfileImportResponse>(
        "POST",
        "/api/profile/import",
        {
          bundle_b64: exportResult.bundle_b64,
          mode: options.mode ?? "merge",
          overwrite_existing_keys: options.overwriteExistingKeys ?? false,
          ...(options.passphrase ? { passphrase: options.passphrase } : {}),
        }
      );

    return {
      ok: true,
      direction: "pull",
      baseUrl: this.baseUrl ?? "",
      exportResult,
      importResult,
    };
  }

  /**
   * 1-click live push: export profile/decks/workspace bundle from the browser
   * Website's local WebStudio runtime and import it into Desktop Studio.
   */
  async pushToDesktop(
    options: CompanionSyncOptions = {}
  ): Promise<CompanionSyncResult> {
    const localTransport = options.localTransport ?? getStudioTransport();
    await localTransport.ready();

    const exportResult =
      await localTransport.request<CompanionProfileExportResponse>(
        "POST",
        "/api/profile/export",
        {
          include_keys: options.includeKeys ?? true,
          include_workspaces: options.includeWorkspaces ?? true,
          include_decks: options.includeDecks ?? true,
          include_replays: options.includeReplays ?? true,
          include_auth_token: false,
          ...(options.passphrase ? { passphrase: options.passphrase } : {}),
        }
      );

    const importResult = await this.importToDesktopProfile(
      exportResult.bundle_b64,
      {
        mode: options.mode ?? "merge",
        passphrase: options.passphrase,
        overwriteExistingKeys: options.overwriteExistingKeys,
      }
    );

    return {
      ok: true,
      direction: "push",
      baseUrl: this.baseUrl ?? "",
      exportResult,
      importResult,
    };
  }

  async getDesktopRoomStatus(): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>("GET", "/api/room/status");
  }

  async hostDesktopRoom(
    req: Record<string, unknown> = {}
  ): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>("POST", "/api/room/host", req);
  }

  async joinDesktopCrossplay(
    roomCode: string
  ): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>(
      "POST",
      "/api/room/join-crossplay",
      { room_code: roomCode }
    );
  }
}
