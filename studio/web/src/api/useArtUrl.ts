import { useEffect, useState, type SyntheticEvent } from "react";
import { getArtPreviewUrl, getStudioTransport } from "./client";
import {
  ART_PLACEHOLDER_DATA_URL,
  type BrowserWorkerTransport,
} from "./workerTransport";

export const OFFICIAL_ART_CDN_TEMPLATE =
  "https://images.ygoprodeck.com/images/cards_small/{code}.jpg";

export const OFFICIAL_ART_FULL_CDN_TEMPLATE =
  "https://images.ygoprodeck.com/images/cards/{code}.jpg";

export interface UseArtUrlOptions {
  size?: "small" | "full";
  template?: string;
  fallback?: boolean;
}

export interface ArtErrorHandlerOptions {
  pathOrEndpoint?: string | null;
  officialCode?: number | null;
  packRef?: string | null;
}

type WorkerArtCapableTransport = Pick<
  BrowserWorkerTransport,
  "mode" | "getArtUrl" | "prefetchArtUrl" | "subscribeArtCache"
>;

function isWorkerArtTransport(
  transport: ReturnType<typeof getStudioTransport>
): transport is ReturnType<typeof getStudioTransport> & WorkerArtCapableTransport {
  if (transport.mode !== "web") {
    return false;
  }
  const candidate = transport as Partial<WorkerArtCapableTransport>;
  return (
    typeof candidate.prefetchArtUrl === "function" &&
    typeof candidate.subscribeArtCache === "function"
  );
}

function isDirectExternalOrBlobUrl(value: string): boolean {
  return /^(https?:|blob:|data:)/i.test(value);
}

function normalizePositiveCode(code?: number | null): number | null {
  if (typeof code !== "number" || !Number.isFinite(code)) {
    return null;
  }
  const truncated = Math.trunc(code);
  return truncated > 0 ? truncated : null;
}

function withFallbackQuery(endpoint: string, fallback: boolean): string {
  const val = fallback ? "1" : "0";
  if (/[?&]fallback=/.test(endpoint)) {
    return endpoint.replace(/([?&]fallback=)[^&]*/i, `$1${val}`);
  }
  const sep = endpoint.includes("?") ? "&" : "?";
  return `${endpoint}${sep}fallback=${val}`;
}

function buildArtEndpoint(
  pathOrEndpoint?: string | null,
  officialCode?: number | null,
  fallback?: boolean
): { kind: "direct"; url: string } | { kind: "endpoint"; endpoint: string } | { kind: "packRef"; packRef: string; code: number } {
  const raw = typeof pathOrEndpoint === "string" ? pathOrEndpoint.trim() : "";
  const safeCode = normalizePositiveCode(officialCode);

  if (raw) {
    if (isDirectExternalOrBlobUrl(raw)) {
      return { kind: "direct", url: raw };
    }
    const looksLikePackRef =
      !raw.startsWith("/") &&
      !raw.includes("/api/") &&
      !/\.(png|jpe?g|webp|gif|svg)(\?.*)?$/i.test(raw);
    if (looksLikePackRef && safeCode !== null) {
      return { kind: "packRef", packRef: raw, code: safeCode };
    }
    const endpoint =
      fallback !== undefined && raw.startsWith("/api/art/preview/")
        ? withFallbackQuery(raw, fallback)
        : raw;
    return { kind: "endpoint", endpoint };
  }

  return { kind: "direct", url: "" };
}

/**
 * Compute the official YGOPRODeck CDN image URL for a card passcode.
 */
export function resolveOfficialArtUrl(
  code: number,
  size: "small" | "full" = "small",
  template?: string
): string {
  const safeCode = normalizePositiveCode(code);
  if (safeCode === null) {
    return ART_PLACEHOLDER_DATA_URL;
  }
  const trimmedTemplate = template?.trim();
  const activeTemplate =
    trimmedTemplate ||
    (size === "full"
      ? OFFICIAL_ART_FULL_CDN_TEMPLATE
      : OFFICIAL_ART_CDN_TEMPLATE);
  return activeTemplate.replace(/\{code\}|\$\{code\}/g, String(safeCode));
}

/**
 * Compute a `/api/art/preview/...?fallback=1` endpoint when available for error fallback.
 */
export function resolveArtFallbackUrl(
  pathOrEndpoint?: string | null,
  officialCode?: number | null,
  packRef?: string | null
): string | null {
  const raw = typeof pathOrEndpoint === "string" ? pathOrEndpoint.trim() : "";
  if (raw.startsWith("/api/art/preview/")) {
    const withFb = withFallbackQuery(raw, true);
    return withFb !== raw ? withFb : null;
  }
  const safeCode = normalizePositiveCode(officialCode);
  const cleanPack = typeof packRef === "string" ? packRef.trim().replace(/^\/+|\/+$/g, "") : "";
  if (cleanPack && safeCode !== null) {
    return `/api/art/preview/${encodeURIComponent(cleanPack)}/${safeCode}.png?fallback=1`;
  }
  if (raw && !isDirectExternalOrBlobUrl(raw) && !raw.startsWith("/") && safeCode !== null) {
    return `/api/art/preview/${encodeURIComponent(raw.replace(/^\/+|\/+$/g, ""))}/${safeCode}.png?fallback=1`;
  }
  return null;
}

/**
 * Build an `onError` handler for `<img>` tags that falls back to
 * `/api/art/preview/...?fallback=1` (via Worker prefetch in web mode) and then
 * to the inline SVG placeholder without looping.
 */
export function createArtErrorHandler(
  options: ArtErrorHandlerOptions = {}
): (event: SyntheticEvent<HTMLImageElement>) => void {
  return (event: SyntheticEvent<HTMLImageElement>) => {
    const img = event.currentTarget;
    const step = img.dataset.artFallbackStep ?? "0";

    if (step === "0") {
      const fallbackEndpoint = resolveArtFallbackUrl(
        options.pathOrEndpoint,
        options.officialCode,
        options.packRef
      );
      if (fallbackEndpoint) {
        img.dataset.artFallbackStep = "1";
        const transport = getStudioTransport();
        if (isWorkerArtTransport(transport)) {
          void transport.prefetchArtUrl(fallbackEndpoint).then((blobUrl) => {
            img.src = blobUrl;
          });
        } else {
          const resolved = transport.getArtUrl(fallbackEndpoint);
          img.src = typeof resolved === "string" ? resolved : fallbackEndpoint;
        }
        return;
      }
    }

    if (step !== "done" && img.src !== ART_PLACEHOLDER_DATA_URL) {
      img.dataset.artFallbackStep = "done";
      img.src = ART_PLACEHOLDER_DATA_URL;
    }
  };
}

/**
 * Resolve card/pack art URL across Desktop HTTP mode and Browser Web/Pyodide mode.
 *
 * - In desktop mode, returns `getArtPreviewUrl(...)` / `transport.getArtUrl(...)`
 *   for custom art endpoints, or the official YGOPRODeck CDN URL when only
 *   `officialCode` is provided.
 * - In web mode, subscribes to `BrowserWorkerTransport` art cache and triggers
 *   `prefetchArtUrl` so custom PNGs stored in IndexedDB/OPFS render as `blob:`
 *   URLs once fetched from the Worker.
 */
export function useArtUrl(
  pathOrEndpoint?: string | null,
  officialCode?: number | null,
  options?: UseArtUrlOptions
): string {
  const safeCode = normalizePositiveCode(officialCode);
  const parsed = buildArtEndpoint(pathOrEndpoint, safeCode, options?.fallback);

  const workerEndpoint: string | null =
    parsed.kind === "endpoint"
      ? parsed.endpoint
      : parsed.kind === "packRef"
        ? `/api/art/preview/${encodeURIComponent(
            parsed.packRef.replace(/^\/+|\/+$/g, "")
          )}/${parsed.code}.png?fallback=${(options?.fallback ?? true) ? "1" : "0"}`
        : null;

  const [cachedWorkerUrl, setCachedWorkerUrl] = useState<{
    endpoint: string;
    url: string;
  } | null>(null);

  useEffect(() => {
    if (!workerEndpoint) {
      return;
    }
    const transport = getStudioTransport();
    if (!isWorkerArtTransport(transport)) {
      return;
    }

    let cancelled = false;
    const unsubscribe = transport.subscribeArtCache((changedEndpoint, blobUrl) => {
      if (!cancelled && changedEndpoint === workerEndpoint) {
        setCachedWorkerUrl({ endpoint: workerEndpoint, url: blobUrl });
      }
    });

    void transport.prefetchArtUrl(workerEndpoint).then((blobUrl) => {
      if (!cancelled) {
        setCachedWorkerUrl((prev) =>
          prev && prev.endpoint === workerEndpoint && prev.url === blobUrl
            ? prev
            : { endpoint: workerEndpoint, url: blobUrl }
        );
      }
    });

    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [workerEndpoint]);

  if (parsed.kind === "direct" && parsed.url) {
    return parsed.url;
  }

  if (workerEndpoint) {
    const transport = getStudioTransport();
    if (isWorkerArtTransport(transport)) {
      if (cachedWorkerUrl && cachedWorkerUrl.endpoint === workerEndpoint) {
        return cachedWorkerUrl.url;
      }
      const immediate = transport.getArtUrl(workerEndpoint);
      return typeof immediate === "string" ? immediate : ART_PLACEHOLDER_DATA_URL;
    }

    if (parsed.kind === "packRef") {
      return getArtPreviewUrl(
        parsed.packRef,
        parsed.code,
        options?.fallback ?? true
      );
    }
    const desktopResolved = transport.getArtUrl(workerEndpoint);
    return typeof desktopResolved === "string" ? desktopResolved : workerEndpoint;
  }

  if (safeCode !== null) {
    return resolveOfficialArtUrl(
      safeCode,
      options?.size ?? "small",
      options?.template
    );
  }

  return ART_PLACEHOLDER_DATA_URL;
}

export default useArtUrl;
