export interface StoredWebSettings {
  edgeProxyUrl?: string;
  webRelayUrl?: string;
  officialArtCdnTemplate?: string;
}

export const WEB_SETTINGS_STORAGE_KEY = "edopro_studio_web_settings_v1";

export function loadStoredWebSettings(): StoredWebSettings {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return {};
    }
    const raw = window.localStorage.getItem(WEB_SETTINGS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return {};
    }
    const rec = parsed as Record<string, unknown>;
    return {
      edgeProxyUrl:
        typeof rec.edgeProxyUrl === "string" ? rec.edgeProxyUrl : undefined,
      webRelayUrl:
        typeof rec.webRelayUrl === "string" ? rec.webRelayUrl : undefined,
      officialArtCdnTemplate:
        typeof rec.officialArtCdnTemplate === "string"
          ? rec.officialArtCdnTemplate
          : undefined,
    };
  } catch {
    return {};
  }
}

export function saveStoredWebSettings(patch: StoredWebSettings): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return;
    }
    const current = loadStoredWebSettings();
    const next: StoredWebSettings = { ...current, ...patch };
    window.localStorage.setItem(WEB_SETTINGS_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota/security errors.
  }
}
