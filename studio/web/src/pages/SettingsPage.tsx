import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Bug,
  RotateCcw,
  Save,
  Settings,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  ApiError,
  getStudioTransport,
  isWebMode,
  studioApi,
  type ConflictsResponse,
  type ConflictPolicy,
  type P2PTunnelMode,
  type StudioSettings,
} from "../api/client";
import { OFFICIAL_ART_CDN_TEMPLATE } from "../api/useArtUrl";
import {
  loadStoredWebSettings,
  saveStoredWebSettings,
} from "../api/webSettingsStorage";
import { BrowserWorkerTransport } from "../api/workerTransport";
import { FieldLabel } from "../components/FieldLabel";
import type { ToastKind } from "../components/ToastBanner";
import { useDebugMode } from "../context/DebugModeContext";

interface SettingsPageProps {
  onRefreshStatus: () => Promise<void>;
  notify: (kind: ToastKind, title: string, message?: string) => void;
}

const POLICY_OPTIONS: Array<{ value: ConflictPolicy; label: string }> = [
  {
    value: "auto_remap",
    label: "Automatic Adjustment [Recommended]",
  },
  { value: "prefer_existing", label: "Keep Already Installed Packs" },
  { value: "prefer_incoming", label: "Use Newly Added Pack IDs" },
  { value: "prompt", label: "Ask Every Time" },
];

const POLICY_OPTIONS_DEBUG: Array<{ value: ConflictPolicy; label: string }> = [
  {
    value: "auto_remap",
    label: "Auto-Remap Custom Monster Types [Recommended]",
  },
  { value: "prefer_existing", label: "Prefer Existing" },
  { value: "prefer_incoming", label: "Prefer Incoming" },
  { value: "prompt", label: "Ask Every Time" },
];

export function SettingsPage({
  onRefreshStatus,
  notify,
}: SettingsPageProps) {
  const webMode = isWebMode();
  const transport = getStudioTransport();
  const workerTransport =
    transport instanceof BrowserWorkerTransport ? transport : null;
  const { debugMode, setDebugMode, savingDebugMode } = useDebugMode();

  const initialStoredWeb = useMemo(() => loadStoredWebSettings(), []);
  const [studioSettings, setStudioSettings] = useState<StudioSettings>(() => ({
    conflict_policy: "auto_remap",
    allow_vanilla_lan_override: false,
    debug_mode: debugMode,
    auto_subscribe_followed_creators: [],
    github_oauth_client_id: "",
    github_app_client_id: "",
    p2p_tunnel_mode: "auto",
    p2p_relay_urls: [],
    edgeProxyUrl:
      initialStoredWeb.edgeProxyUrl ??
      workerTransport?.capabilities.defaultEdgeProxyUrl ??
      "",
    webRelayUrl: initialStoredWeb.webRelayUrl ?? "",
    officialArtCdnTemplate:
      initialStoredWeb.officialArtCdnTemplate ?? OFFICIAL_ART_CDN_TEMPLATE,
  }));
  const [settingsLoading, setSettingsLoading] = useState(true);
  const [savingSettings, setSavingSettings] = useState(false);

  const [oauthClientIdDraft, setOauthClientIdDraft] = useState("");
  const [appClientIdDraft, setAppClientIdDraft] = useState("");
  const [p2pRelaysDraft, setP2pRelaysDraft] = useState("");
  const [edgeProxyUrlDraft, setEdgeProxyUrlDraft] = useState(
    () =>
      initialStoredWeb.edgeProxyUrl ??
      workerTransport?.capabilities.defaultEdgeProxyUrl ??
      ""
  );
  const [webRelayUrlDraft, setWebRelayUrlDraft] = useState(
    () => initialStoredWeb.webRelayUrl ?? ""
  );
  const [officialArtCdnDraft, setOfficialArtCdnDraft] = useState(
    () => initialStoredWeb.officialArtCdnTemplate ?? OFFICIAL_ART_CDN_TEMPLATE
  );

  const [checkingConflicts, setCheckingConflicts] = useState(false);
  const [conflictOverview, setConflictOverview] =
    useState<ConflictsResponse | null>(null);
  const [rollbackModalOpen, setRollbackModalOpen] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);

  const loadSettings = useCallback(async () => {
    setSettingsLoading(true);
    try {
      const res = await studioApi.getSettings();
      if (res?.settings) {
        const stored = loadStoredWebSettings();
        const resolvedEdgeProxy =
          res.settings.edgeProxyUrl ??
          stored.edgeProxyUrl ??
          workerTransport?.capabilities.defaultEdgeProxyUrl ??
          "";
        const resolvedWebRelay =
          res.settings.webRelayUrl ??
          (res.settings as { web_relay_url?: string }).web_relay_url ??
          stored.webRelayUrl ??
          "";
        const resolvedArtTemplate =
          res.settings.officialArtCdnTemplate ??
          stored.officialArtCdnTemplate ??
          OFFICIAL_ART_CDN_TEMPLATE;

        setStudioSettings({
          ...res.settings,
          edgeProxyUrl: resolvedEdgeProxy,
          webRelayUrl: resolvedWebRelay,
          officialArtCdnTemplate: resolvedArtTemplate,
        });
        setOauthClientIdDraft(res.settings.github_oauth_client_id || "");
        setAppClientIdDraft(res.settings.github_app_client_id || "");
        setP2pRelaysDraft((res.settings.p2p_relay_urls || []).join(", "));
        setEdgeProxyUrlDraft(resolvedEdgeProxy);
        setWebRelayUrlDraft(resolvedWebRelay);
        setOfficialArtCdnDraft(resolvedArtTemplate);
      }
    } catch (err) {
      notify(
        "error",
        "Failed to load settings",
        err instanceof ApiError ? err.message : undefined
      );
    } finally {
      setSettingsLoading(false);
    }
  }, [notify, workerTransport]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  const handleUpdateSettings = async (
    patch: Parameters<typeof studioApi.updateSettings>[0],
    successTitle: string,
    successMsg?: string
  ) => {
    setSavingSettings(true);
    try {
      const res = await studioApi.updateSettings(patch);
      if (res?.settings) {
        setStudioSettings((prev) => ({ ...prev, ...res.settings }));
        setOauthClientIdDraft(res.settings.github_oauth_client_id || "");
        setAppClientIdDraft(res.settings.github_app_client_id || "");
        setP2pRelaysDraft((res.settings.p2p_relay_urls || []).join(", "));
      }
      await onRefreshStatus();
      notify("success", successTitle, successMsg);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Failed to save settings";
      notify("error", "Settings update failed", msg);
    } finally {
      setSavingSettings(false);
    }
  };

  const handleCheckConflicts = async () => {
    setCheckingConflicts(true);
    try {
      const rep = await studioApi.getConflicts();
      const fatalCount = rep.fatal_conflicts?.length || 0;
      const remapCount = rep.remappable_conflicts?.length || 0;
      const anyPackConflict = Object.values(rep.packs || {}).some(
        (r) => r.has_conflicts
      );
      if (fatalCount === 0 && remapCount === 0 && !anyPackConflict) {
        notify(
          "success",
          "No pack conflicts found",
          "All installed custom packs are compatible."
        );
      } else {
        setConflictOverview(rep);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Failed to inspect pack compatibility";
      notify("error", "Compatibility check failed", msg);
    } finally {
      setCheckingConflicts(false);
    }
  };

  const handleConfirmRollback = async () => {
    setRollingBack(true);
    try {
      const res = await studioApi.rollbackAll();
      setRollbackModalOpen(false);
      await onRefreshStatus();
      notify(
        "info",
        "Profile rolled back",
        debugMode && res.restored_from_backup
          ? "Restored previous user_configs.json backup."
          : "Removed Studio-managed packs while leaving official game files intact."
      );
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Rollback failed";
      notify("error", "Rollback failed", msg);
    } finally {
      setRollingBack(false);
    }
  };

  const handleEdgeProxyDraftChange = (nextVal: string) => {
    setEdgeProxyUrlDraft(nextVal);
    if (workerTransport) {
      workerTransport.setEdgeProxyUrl(nextVal);
    }
  };

  const handleSaveDeveloperInfra = async () => {
    const cleanEdgeProxy = edgeProxyUrlDraft.trim().replace(/\/+$/, "");
    const cleanWebRelay = webRelayUrlDraft.trim().replace(/\/+$/, "");
    const cleanArtCdn =
      officialArtCdnDraft.trim() || OFFICIAL_ART_CDN_TEMPLATE;

    saveStoredWebSettings({
      ...(webMode
        ? {
            edgeProxyUrl: cleanEdgeProxy,
            officialArtCdnTemplate: cleanArtCdn,
          }
        : {}),
      webRelayUrl: cleanWebRelay,
    });

    if (webMode && workerTransport) {
      workerTransport.setEdgeProxyUrl(cleanEdgeProxy);
    }

    setStudioSettings((prev) => ({
      ...prev,
      ...(webMode
        ? {
            edgeProxyUrl: cleanEdgeProxy,
            officialArtCdnTemplate: cleanArtCdn,
          }
        : {}),
      webRelayUrl: cleanWebRelay,
    }));

    setSavingSettings(true);
    try {
      await studioApi.updateSettings({
        github_oauth_client_id: oauthClientIdDraft.trim(),
        github_app_client_id: appClientIdDraft.trim(),
        ...(cleanWebRelay ? { web_relay_url: cleanWebRelay } : { web_relay_url: "" }),
      });
      await onRefreshStatus();
      notify("success", "Developer settings saved");
    } catch (err) {
      notify(
        "error",
        "Failed to save developer settings",
        err instanceof ApiError ? err.message : undefined
      );
    } finally {
      setSavingSettings(false);
    }
  };

  const policyOptions = debugMode ? POLICY_OPTIONS_DEBUG : POLICY_OPTIONS;

  return (
    <div>
      <header className="page-header">
        <div>
          <h1 className="page-title">Settings</h1>
          <p className="page-subtitle">
            Manage pack compatibility, profile recovery
            {!webMode ? ", local networking," : ""} and optional developer
            tools.
          </p>
        </div>
      </header>

      {/* 1. Debug Mode */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div className="panel-header">
          <h2 className="panel-title">
            <Bug size={16} color="var(--accent-amber)" />
            <span>Developer &amp; Diagnostics</span>
          </h2>
          {debugMode ? (
            <span className="badge badge-amber">Debug Mode Active</span>
          ) : (
            <span className="badge">Standard Mode</span>
          )}
        </div>

        <div
          style={{
            padding: 12,
            borderRadius: "var(--radius-sm)",
            background: debugMode
              ? "var(--accent-amber-dim)"
              : "var(--bg-elevated)",
            border: `1px solid ${
              debugMode ? "var(--accent-amber-border)" : "var(--border-subtle)"
            }`,
          }}
        >
          <label
            htmlFor="settings-debug-mode-toggle"
            className="checkbox-row"
            style={{ alignItems: "flex-start", cursor: "pointer" }}
            title="Reveals developer telemetry, raw card IDs/hex bitmasks, Lua engine traces, and infrastructure URL overrides across all Studio tabs."
          >
            <input
              id="settings-debug-mode-toggle"
              type="checkbox"
              checked={debugMode}
              disabled={savingDebugMode || savingSettings}
              onChange={(e) => {
                const next = e.target.checked;
                void setDebugMode(next)
                  .then(() => {
                    notify(
                      next ? "info" : "success",
                      next ? "Debug Mode enabled" : "Debug Mode disabled",
                      next
                        ? "Developer IDs, hashes, raw constants, and infrastructure overrides are now visible."
                        : "Returned to clean player and creator interface."
                    );
                  })
                  .catch((err) => {
                    notify(
                      "error",
                      "Failed to toggle Debug Mode",
                      err instanceof Error ? err.message : undefined
                    );
                  });
              }}
              style={{ marginTop: 3 }}
            />
            <span style={{ fontSize: 13, lineHeight: 1.45 }}>
              <strong style={{ color: "var(--text-primary)" }}>
                Debug Mode
              </strong>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                Show developer diagnostics, internal IDs, raw hashes/hex values,
                engine traces, and custom infrastructure overrides across Studio.
              </div>
            </span>
          </label>
        </div>
      </section>

      {/* 2. Pack Compatibility & Safety (P11 + P12) */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div className="panel-header">
          <h2 className="panel-title">
            <Settings size={16} color="var(--accent-cyan)" />
            <span>Pack Compatibility &amp; Recovery</span>
          </h2>
        </div>

        <div className="grid-2" style={{ alignItems: "start" }}>
          <div className="field-group">
            <FieldLabel
              htmlFor="settings-conflict-policy"
              label="Pack Conflict Resolution"
              tooltip="Choose how Studio handles ID overlaps when multiple custom packs define custom card types, archetypes, or counters."
            />
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <select
                id="settings-conflict-policy"
                className="select"
                style={{ flex: "1 1 240px" }}
                value={studioSettings.conflict_policy || "auto_remap"}
                disabled={savingSettings || settingsLoading}
                onChange={(e) =>
                  handleUpdateSettings(
                    { conflict_policy: e.target.value as ConflictPolicy },
                    "Conflict policy saved",
                    policyOptions.find((o) => o.value === e.target.value)
                      ?.label || e.target.value
                  )
                }
              >
                {policyOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>

              <button
                type="button"
                className="btn"
                disabled={checkingConflicts}
                onClick={() => void handleCheckConflicts()}
                title="Scan your installed custom packs for any overlapping IDs."
              >
                <AlertTriangle size={14} />
                <span>
                  {checkingConflicts ? "Checking..." : "Check Conflicts"}
                </span>
              </button>
            </div>
            <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
              Automatically keeps multiple creators&apos; packs working together
              without overlapping IDs.
            </span>
          </div>

          <div
            style={{
              padding: 12,
              borderRadius: "var(--radius-sm)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-subtle)",
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                flexWrap: "wrap",
              }}
            >
              <strong style={{ fontSize: 13 }}>Safe Profile Rollback</strong>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setRollbackModalOpen(true)}
                title="Remove all Studio-managed custom packs and restore your baseline profile state."
              >
                <RotateCcw size={13} />
                <span>Safe Rollback</span>
              </button>
            </div>
            <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              Removes all installed Studio packs cleanly without touching official
              game files.
            </span>
          </div>
        </div>
      </section>

      {/* 3. Desktop-Only Networking Settings */}
      {!webMode ? (
        <section className="panel" style={{ marginBottom: 16 }}>
          <div className="panel-header">
            <h2 className="panel-title">
              <ShieldCheck size={16} color="var(--accent-emerald)" />
              <span>Desktop Room Networking</span>
              {debugMode ? (
                studioSettings.allow_vanilla_lan_override ? (
                  <span className="badge badge-amber">LAN Override ON</span>
                ) : (
                  <span className="badge badge-emerald">
                    <ShieldCheck size={11} />
                    <span>LAN Safeguard Active</span>
                  </span>
                )
              ) : null}
            </h2>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div
              style={{
                padding: 12,
                borderRadius: "var(--radius-sm)",
                background: studioSettings.allow_vanilla_lan_override
                  ? "var(--accent-amber-dim)"
                  : "var(--bg-elevated)",
                border: `1px solid ${
                  studioSettings.allow_vanilla_lan_override
                    ? "var(--accent-amber-border)"
                    : "var(--border-subtle)"
                }`,
              }}
            >
              <label
                className="checkbox-row"
                style={{ alignItems: "flex-start" }}
                title="Keeps custom decks blocked when joining standard EDOPro rooms whose host does not have your custom packs installed."
              >
                <input
                  type="checkbox"
                  checked={Boolean(studioSettings.allow_vanilla_lan_override)}
                  disabled={savingSettings}
                  onChange={(e) =>
                    handleUpdateSettings(
                      { allow_vanilla_lan_override: e.target.checked },
                      e.target.checked
                        ? "Standard-room safeguard disabled"
                        : "Standard-room safeguard enabled",
                      e.target.checked
                        ? "Custom decks are now allowed in standard LAN rooms."
                        : "LAN rooms will guard against missing custom card files."
                    )
                  }
                  style={{ marginTop: 2 }}
                />
                <span style={{ fontSize: 12.5, lineHeight: 1.45 }}>
                  <strong style={{ color: "var(--text-primary)" }}>
                    Allow custom decks in standard EDOPro LAN rooms
                  </strong>{" "}
                  <span style={{ color: "var(--text-secondary)" }}>
                    (Keep unchecked unless everyone in the room manually installed
                    your custom card files.)
                  </span>
                </span>
              </label>
            </div>

            <div className="grid-2">
              <div className="field-group">
                <FieldLabel
                  htmlFor="settings-p2p-tunnel-mode"
                  label="Direct Peer-to-Peer Hosting"
                  tooltip="Controls whether hosted Desktop rooms use built-in encrypted peer-to-peer tunneling so friends can join without router port forwarding."
                />
                <select
                  id="settings-p2p-tunnel-mode"
                  className="select"
                  value={studioSettings.p2p_tunnel_mode || "auto"}
                  disabled={savingSettings}
                  onChange={(e) =>
                    handleUpdateSettings(
                      { p2p_tunnel_mode: e.target.value as P2PTunnelMode },
                      "P2P tunnel mode saved"
                    )
                  }
                >
                  <option value="auto">
                    Automatic (Use direct tunnel when needed)
                  </option>
                  <option value="always">
                    Always (Include direct tunnel in invite codes)
                  </option>
                  <option value="off">Off (Direct network / relay only)</option>
                </select>
              </div>

              {debugMode ? (
                <div className="field-group">
                  <FieldLabel
                    htmlFor="settings-p2p-relay-urls"
                    label="Custom P2P Relay URLs"
                    optional
                    tooltip="Comma-separated custom iroh relay URLs. Leave blank to use default free public relays."
                  />
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      id="settings-p2p-relay-urls"
                      type="text"
                      className="input mono"
                      value={p2pRelaysDraft}
                      onChange={(e) => setP2pRelaysDraft(e.target.value)}
                      placeholder="https://relay.example.com (blank = public relays)"
                    />
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={savingSettings || settingsLoading}
                      onClick={() =>
                        handleUpdateSettings(
                          {
                            p2p_relay_urls: p2pRelaysDraft
                              .split(/[\s,;]+/)
                              .map((s) => s.trim())
                              .filter(Boolean),
                          },
                          "P2P relay URLs saved"
                        )
                      }
                    >
                      <Save size={13} />
                      <span>Save</span>
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      {/* 4. Developer Overrides (Only visible in Debug Mode) */}
      {debugMode ? (
        <section className="panel" style={{ marginBottom: 16 }}>
          <div className="panel-header">
            <h2 className="panel-title">
              <ShieldAlert size={16} color="var(--accent-amber)" />
              <span>Developer Infrastructure &amp; OAuth Overrides</span>
            </h2>
            <span className="badge badge-amber">Debug Only</span>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="grid-2">
              <div className="field-group">
                <FieldLabel
                  htmlFor="settings-oauth-client-id"
                  label="GitHub OAuth Client ID"
                  optional
                  tooltip="Override the built-in GitHub OAuth App Client ID used for Device Flow sign-in."
                />
                <input
                  id="settings-oauth-client-id"
                  type="text"
                  className="input mono"
                  value={oauthClientIdDraft}
                  onChange={(e) => setOauthClientIdDraft(e.target.value)}
                  placeholder="Ov23li... (leave blank for built-in default)"
                />
              </div>
              <div className="field-group">
                <FieldLabel
                  htmlFor="settings-app-client-id"
                  label="GitHub App Client ID"
                  optional
                  tooltip="Client ID for a fine-grained per-repository GitHub App."
                />
                <input
                  id="settings-app-client-id"
                  type="text"
                  className="input mono"
                  value={appClientIdDraft}
                  onChange={(e) => setAppClientIdDraft(e.target.value)}
                  placeholder="Iv23li... (for fine-grained GitHub App Device Flow)"
                />
              </div>
            </div>

            <div className="grid-2">
              <div className="field-group">
                <FieldLabel
                  htmlFor="settings-web-relay-url"
                  label="Web Room Relay URL"
                  optional
                  tooltip="Cloudflare Worker RoomRelayDO URL used for Desktop <-> Website cross-play rooms."
                />
                <input
                  id="settings-web-relay-url"
                  type="text"
                  className="input mono"
                  value={webRelayUrlDraft}
                  onChange={(e) => setWebRelayUrlDraft(e.target.value)}
                  placeholder="wss://relay.example.com (blank = default relay)"
                />
              </div>

              {webMode ? (
                <div className="field-group">
                  <FieldLabel
                    htmlFor="settings-edge-proxy-url"
                    label="Edge Proxy URL (Web CORS Proxy)"
                    optional
                    tooltip="Cloudflare Worker CORS proxy URL used in Browser Web Mode for GitHub Device Flow and Releases."
                  />
                  <input
                    id="settings-edge-proxy-url"
                    type="text"
                    className="input mono"
                    value={edgeProxyUrlDraft}
                    onChange={(e) => handleEdgeProxyDraftChange(e.target.value)}
                    placeholder="https://proxy.example.com"
                  />
                </div>
              ) : null}
            </div>

            {webMode ? (
              <div className="field-group">
                <FieldLabel
                  htmlFor="settings-official-art-cdn"
                  label="Official Card Art CDN Template"
                  optional
                  tooltip="URL template containing {code} used in Website Mode to load official Yu-Gi-Oh! card images."
                />
                <input
                  id="settings-official-art-cdn"
                  type="text"
                  className="input mono"
                  value={officialArtCdnDraft}
                  onChange={(e) => setOfficialArtCdnDraft(e.target.value)}
                  placeholder={OFFICIAL_ART_CDN_TEMPLATE}
                />
              </div>
            ) : null}

            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                flexWrap: "wrap",
                gap: 10,
              }}
            >
              <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                {!webMode ? (
                  <>
                    Saved in <span className="mono">config/edopro_studio.json</span>.
                  </>
                ) : (
                  "Saved in local browser profile storage."
                )}
              </span>
              <button
                type="button"
                className="btn btn-cyan btn-sm"
                disabled={savingSettings || settingsLoading}
                onClick={() => void handleSaveDeveloperInfra()}
              >
                <Save size={13} />
                <span>
                  {savingSettings ? "Saving..." : "Save Developer Overrides"}
                </span>
              </button>
            </div>
          </div>
        </section>
      ) : null}

      {/* Conflict Overview Modal */}
      {conflictOverview ? (
        <div
          className="modal-backdrop"
          onClick={() => setConflictOverview(null)}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Pack Compatibility Report"
          >
            <div className="modal-header">
              <h2 className="modal-title">Pack Compatibility Report</h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setConflictOverview(null)}
              >
                <X size={16} />
              </button>
            </div>

            <div className="list-stack">
              {Object.entries(conflictOverview.packs || {})
                .filter(([, rep]) => rep.has_conflicts)
                .map(([key, rep]) => (
                  <div key={key} className="panel" style={{ padding: 12 }}>
                    <div className="pack-key" style={{ marginBottom: 6 }}>
                      {key}
                    </div>
                    {debugMode ? (
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                        Fatal: {rep.fatal_conflicts.length} • Remappable:{" "}
                        {rep.remappable_conflicts.length}
                      </div>
                    ) : (
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                        {rep.fatal_conflicts.length > 0
                          ? `${rep.fatal_conflicts.length} blocking overlap(s). `
                          : ""}
                        {rep.remappable_conflicts.length > 0
                          ? `${rep.remappable_conflicts.length} automatically adjusted ID overlap(s).`
                          : ""}
                      </div>
                    )}
                  </div>
                ))}
              {(conflictOverview.fatal_conflicts?.length || 0) > 0 ||
              (conflictOverview.remappable_conflicts?.length || 0) > 0 ? (
                <div className="panel" style={{ padding: 12 }}>
                  <div style={{ fontSize: 12.5 }}>
                    {debugMode ? (
                      <>
                        Fatal: {conflictOverview.fatal_conflicts?.length || 0} •{" "}
                        Remappable:{" "}
                        {conflictOverview.remappable_conflicts?.length || 0}
                      </>
                    ) : (
                      <>
                        {conflictOverview.fatal_conflicts?.length || 0}{" "}
                        blocking conflict(s),{" "}
                        {conflictOverview.remappable_conflicts?.length || 0}{" "}
                        automatically handled overlap(s).
                      </>
                    )}
                  </div>
                </div>
              ) : null}
            </div>

            <div className="modal-footer">
              <button
                type="button"
                className="btn"
                onClick={() => setConflictOverview(null)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Safe Rollback Confirmation Modal */}
      {rollbackModalOpen ? (
        <div
          className="modal-backdrop"
          onClick={() => setRollbackModalOpen(false)}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Confirm Safe Rollback"
          >
            <div className="modal-header">
              <h2 className="modal-title">Safe Profile Rollback</h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setRollbackModalOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="callout callout-amber" style={{ marginBottom: 12 }}>
              <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <div>
                {debugMode ? (
                  <>
                    This removes all Studio-managed packs from this profile,
                    restores your pre-Studio{" "}
                    <span className="mono">user_configs.json</span> backup (if
                    present), and leaves official EDOPro files untouched.
                  </>
                ) : (
                  "This removes all Studio-managed custom packs from this profile, restores your previous game configuration backup if available, and leaves official game files untouched."
                )}
              </div>
            </div>
            <div className="modal-footer">
              <button
                type="button"
                className="btn"
                onClick={() => setRollbackModalOpen(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={() => void handleConfirmRollback()}
                disabled={rollingBack}
              >
                <RotateCcw size={14} />
                <span>
                  {rollingBack ? "Rolling Back..." : "Confirm Rollback"}
                </span>
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
