import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownToLine,
  ArrowUpFromLine,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Database,
  Download,
  Eye,
  FolderSync,
  GitCompare,
  Globe,
  HelpCircle,
  KeyRound,
  Layers,
  Link2,
  Lock,
  Plug,
  Plus,
  RefreshCw,
  Search,
  Shield,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Unplug,
  Upload,
  X,
} from "lucide-react";
import {
  DEFAULT_WEB_STUDIO_URL,
} from "../api/transport";
import {
  ApiError,
  getStudioTransport,
  isWebMode,
  studioApi,
  type CatalogFetchResponse,
  type CatalogPackItem,
  type CompanionStatusResponse,
  type ConflictPolicy,
  type ConflictReport,
  type ConflictsResponse,
  type FollowedCreatorEntry,
  type PackInfoResponse,
  type PackSubscription,
  type PreviewProfileBundleResponse,
  type StudioSettings,
  type StudioStatus,
  type SubscribePackRequest,
} from "../api/client";
import {
  OFFICIAL_ART_CDN_TEMPLATE,
  createArtErrorHandler,
  useArtUrl,
} from "../api/useArtUrl";
import { loadStoredWebSettings } from "../api/webSettingsStorage";
import { BrowserWorkerTransport } from "../api/workerTransport";
import { FieldLabel } from "../components/FieldLabel";
import type { ToastKind } from "../components/ToastBanner";
import { useDebugMode } from "../context/DebugModeContext";
import {
  CompanionBridgeClient,
  DEFAULT_COMPANION_PORTS,
} from "../runtime/companionBridge";
import { fromBase64, toBase64 } from "../runtime/studioWorker";
import {
  ProfileVfsStore,
  isDirectorySyncSupported,
  syncVfsToDirectory,
  type StorageQuotaInfo,
} from "../runtime/vfsStorage";

function readInitialSubscribeQuery(): string {
  try {
    if (typeof window === "undefined") return "";
    return new URLSearchParams(window.location.search).get("subscribe")?.trim() || "";
  } catch {
    return "";
  }
}

function formatStorageBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

function PackPreviewCardArt({
  packKey,
  passcode,
  name,
  officialArtCdnTemplate,
}: {
  packKey: string;
  passcode: number;
  name: string;
  officialArtCdnTemplate?: string;
}) {
  const src = useArtUrl(packKey, passcode, {
    fallback: true,
    template: officialArtCdnTemplate,
  });
  const onError = createArtErrorHandler({
    packRef: packKey,
    officialCode: passcode,
  });
  return (
    <img
      className="preview-card-art"
      src={src}
      alt={name}
      loading="lazy"
      onError={onError}
    />
  );
}

interface PacksPageProps {
  status: StudioStatus | null;
  loading: boolean;
  onRefresh: () => Promise<void>;
  notify: (kind: ToastKind, title: string, message?: string) => void;
}

function renderTofuBadge(sub: PackSubscription, debugMode: boolean) {
  const status = (sub.tofu_status || "unsigned").toLowerCase();
  if (
    status === "verified" ||
    status === "pinned" ||
    status === "first_seen" ||
    status === "tofu_pinned_new"
  ) {
    if (!debugMode) return null;
    return (
      <span
        className="badge badge-cyan"
        title={
          sub.public_key
            ? `TOFU Ed25519 key: ${sub.public_key.slice(0, 16)}...`
            : "TOFU Verified Signature"
        }
      >
        <ShieldCheck size={12} />
        <span>TOFU Verified</span>
      </span>
    );
  }
  if (status === "verified_renamed") {
    if (!debugMode) return null;
    return (
      <span
        className="badge badge-emerald"
        title="Creator rename verified via signed anchor"
      >
        <ShieldCheck size={12} />
        <span>Renamed &amp; Verified</span>
      </span>
    );
  }
  if (status === "verified_key_rotated") {
    if (!debugMode) {
      return (
        <span
          className="badge badge-amber"
          title="The publisher's verification key changed on a recent update."
        >
          <ShieldAlert size={12} />
          <span>Publisher Key Changed</span>
        </span>
      );
    }
    return (
      <span
        className="badge badge-emerald"
        title="Key rotation confirmed under verified creator anchor"
      >
        <ShieldCheck size={12} />
        <span>Key Rotated</span>
      </span>
    );
  }
  if (status === "native_git") {
    if (!debugMode) return null;
    return (
      <span className="badge badge-emerald">
        <Shield size={12} />
        <span>Git Repo</span>
      </span>
    );
  }
  return (
    <span
      className="badge badge-amber"
      title={
        debugMode
          ? "No Ed25519 pack signature"
          : "This pack does not include a verified publisher signature."
      }
    >
      <ShieldAlert size={12} />
      <span>{debugMode ? "Unsigned" : "Unverified"}</span>
    </span>
  );
}

function renderArtBadge(
  sub: PackSubscription,
  failedCount: number
) {
  if (failedCount > 0) {
    return (
      <span
        className="badge badge-rose"
        title={`${failedCount} card(s) failed artwork download and will use procedural fallback.`}
      >
        <AlertTriangle size={12} />
        <span>Art Offline ({failedCount})</span>
      </span>
    );
  }
  if (sub.art_substantive) {
    return (
      <span
        className="badge badge-amber"
        title={sub.art_change_note || "Substantive artwork update detected"}
      >
        <AlertTriangle size={12} />
        <span>Substantive Art Change</span>
      </span>
    );
  }
  return (
    <span className="badge badge-emerald">
      <CheckCircle2 size={12} />
      <span>Artwork Synced</span>
    </span>
  );
}

export function PacksPage({
  status,
  loading,
  onRefresh,
  notify,
}: PacksPageProps) {
  const webMode = isWebMode();
  const { debugMode } = useDebugMode();
  const activeTransport = getStudioTransport();
  const workerTransport =
    activeTransport instanceof BrowserWorkerTransport ? activeTransport : null;
  const directorySyncSupported = webMode && isDirectorySyncSupported();

  const [sourceInput, setSourceInput] = useState(() =>
    readInitialSubscribeQuery()
  );
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [creatorIdOverride, setCreatorIdOverride] = useState("");
  const [packIdOverride, setPackIdOverride] = useState("");
  const [vaultInviteInput, setVaultInviteInput] = useState("");
  const [picUrlInput, setPicUrlInput] = useState("");
  const [copiedPackLinkKey, setCopiedPackLinkKey] = useState<string | null>(null);

  const [storageInfo, setStorageInfo] = useState<StorageQuotaInfo | null>(() =>
    workerTransport?.getBootStatus().storageInfo ?? null
  );

  const [subscribing, setSubscribing] = useState(false);
  const [syncingAll, setSyncingAll] = useState(false);
  const [busyPackKey, setBusyPackKey] = useState<string | null>(null);

  const [previewData, setPreviewData] = useState<PackInfoResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewSearch, setPreviewSearch] = useState("");

  const [compatModalOpen, setCompatModalOpen] = useState(false);
  const [friendCompatInput, setFriendCompatInput] = useState("");
  const [copiedLocalHash, setCopiedLocalHash] = useState(false);

  const [unsubscribeTarget, setUnsubscribeTarget] =
    useState<PackSubscription | null>(null);

  const [conflictModal, setConflictModal] = useState<{
    title: string;
    pendingSubscribeReq?: SubscribePackRequest;
    report?: ConflictReport;
    overview?: ConflictsResponse;
  } | null>(null);
  const [rotationPrompt, setRotationPrompt] = useState<{
    message: string;
    pendingReq?: SubscribePackRequest;
    isSyncAll?: boolean;
  } | null>(null);

  // Multi-Pack Creator Catalog Drawer state
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogData, setCatalogData] = useState<CatalogFetchResponse | null>(
    null
  );
  const [catalogSource, setCatalogSource] = useState("");
  const [selectedCatalogPackIds, setSelectedCatalogPackIds] = useState<
    string[]
  >([]);
  const [followNewPacks, setFollowNewPacks] = useState(false);
  const [subscribingCatalog, setSubscribingCatalog] = useState(false);
  const [subscribingCatalogPackId, setSubscribingCatalogPackId] = useState<
    string | null
  >(null);

  const [studioSettings, setStudioSettings] = useState<StudioSettings>({
    conflict_policy: status?.conflict_policy || "auto_remap",
    allow_vanilla_lan_override: Boolean(
      status?.settings?.allow_vanilla_lan_override ??
        status?.allow_vanilla_lan_override ??
        false
    ),
    auto_subscribe_followed_creators:
      status?.settings?.auto_subscribe_followed_creators || [],
    github_oauth_client_id: status?.settings?.github_oauth_client_id || "",
    github_app_client_id: status?.settings?.github_app_client_id || "",
    p2p_tunnel_mode: status?.settings?.p2p_tunnel_mode || "auto",
    p2p_relay_urls: status?.settings?.p2p_relay_urls || [],
  });
  const [followedCreators, setFollowedCreators] = useState<
    Record<string, FollowedCreatorEntry>
  >(status?.followed_creators || {});
  const initialStoredWeb = useMemo(() => loadStoredWebSettings(), []);
  const officialArtCdnTemplate =
    studioSettings.officialArtCdnTemplate ??
    status?.settings?.officialArtCdnTemplate ??
    initialStoredWeb.officialArtCdnTemplate ??
    OFFICIAL_ART_CDN_TEMPLATE;

  // Portable Profile Migration & Live Companion Sync state (conditional React toggle; never <details>)
  const [showMigrationPanel, setShowMigrationPanel] = useState(false);
  const [exportIncludeKeys, setExportIncludeKeys] = useState(true);
  const [exportIncludeWorkspaces, setExportIncludeWorkspaces] = useState(true);
  const [exportIncludeDecks, setExportIncludeDecks] = useState(true);
  const [exportIncludeReplays, setExportIncludeReplays] = useState(true);
  const [exportPassphrase, setExportPassphrase] = useState("");
  const [exportingBundle, setExportingBundle] = useState(false);

  const [importBundleB64, setImportBundleB64] = useState("");
  const [importFileName, setImportFileName] = useState("");
  const [importPassphrase, setImportPassphrase] = useState("");
  const [importPreview, setImportPreview] =
    useState<PreviewProfileBundleResponse | null>(null);
  const [previewingBundle, setPreviewingBundle] = useState(false);
  const [importMode, setImportMode] = useState<"merge" | "replace">("merge");
  const [overwriteExistingKeys, setOverwriteExistingKeys] = useState(false);
  const [importingBundle, setImportingBundle] = useState(false);

  // Desktop Companion host state
  const [companionStatus, setCompanionStatus] =
    useState<CompanionStatusResponse | null>(null);
  const [companionLoading, setCompanionLoading] = useState(false);
  const [companionBusy, setCompanionBusy] = useState(false);
  const [companionPairingCode, setCompanionPairingCode] = useState<string | null>(
    null
  );
  const [companionCodeExpiresAt, setCompanionCodeExpiresAt] = useState<
    number | null
  >(null);
  const [copiedCompanionCode, setCopiedCompanionCode] = useState(false);

  // Web Companion client state
  const companionBridgeRef = useRef<CompanionBridgeClient | null>(null);
  const [companionPortInput, setCompanionPortInput] = useState(
    String(DEFAULT_COMPANION_PORTS[0])
  );
  const [companionCodeInput, setCompanionCodeInput] = useState("");
  const [companionDetectedUrl, setCompanionDetectedUrl] = useState<string | null>(
    null
  );
  const [companionPaired, setCompanionPaired] = useState(false);
  const [companionDetecting, setCompanionDetecting] = useState(false);
  const [companionSyncing, setCompanionSyncing] = useState<
    "pair" | "push" | "pull" | null
  >(null);
  const [mirroringDirectory, setMirroringDirectory] = useState(false);

  const refreshStorageInfo = async () => {
    if (!workerTransport) return;
    try {
      const info = await workerTransport.getStorageInfo();
      setStorageInfo(info);
    } catch {
      // Ignore storage info errors when worker is still booting.
    }
  };

  useEffect(() => {
    let cancelled = false;
    const loadSettings = async () => {
      try {
        const res = await studioApi.getSettings();
        if (cancelled) return;
        const stored = loadStoredWebSettings();
        const resolvedEdgeProxy =
          res.settings.edgeProxyUrl ??
          stored.edgeProxyUrl ??
          workerTransport?.capabilities.defaultEdgeProxyUrl ??
          "";
        const resolvedWebRelay =
          res.settings.webRelayUrl ?? stored.webRelayUrl ?? "";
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
        setFollowedCreators(res.followed_creators || {});
        if (
          workerTransport &&
          (res.settings.edgeProxyUrl !== undefined ||
            stored.edgeProxyUrl !== undefined)
        ) {
          workerTransport.setEdgeProxyUrl(resolvedEdgeProxy);
        }
      } catch {
        // Fall back to status values if /api/settings is temporarily unreachable
      }
    };
    void loadSettings();
    return () => {
      cancelled = true;
    };
  }, [workerTransport]);

  useEffect(() => {
    if (!workerTransport) return;
    let cancelled = false;
    void workerTransport
      .getStorageInfo()
      .then((info) => {
        if (!cancelled) setStorageInfo(info);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [workerTransport]);

  useEffect(() => {
    if (webMode || !showMigrationPanel || !debugMode) return;
    let cancelled = false;
    setCompanionLoading(true);
    void studioApi
      .getCompanionStatus()
      .then((res) => {
        if (!cancelled) {
          setCompanionStatus(res);
          if (!res.pairing_active) {
            setCompanionPairingCode(null);
            setCompanionCodeExpiresAt(null);
          }
        }
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setCompanionLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [webMode, showMigrationPanel, debugMode]);

  useEffect(() => {
    if (!status?.settings) return;
    setStudioSettings((prev) => ({
      ...prev,
      ...status.settings,
      conflict_policy: status.conflict_policy || status.settings!.conflict_policy,
    }));
    if (status.followed_creators) {
      setFollowedCreators(status.followed_creators);
    }
  }, [status]);

  const packs = useMemo(() => {
    const subs = status?.subscriptions || {};
    return Object.entries(subs)
      .map(([key, sub]) => ({ ...sub, pack_key: sub.pack_key || key }))
      .sort((a, b) => a.pack_key.localeCompare(b.pack_key));
  }, [status]);

  const artFailuresByPack = useMemo(() => {
    const map: Record<string, number> = {};
    const summary = status?.last_sync_summary;
    if (!summary?.art_failed_cards?.length) return map;
    for (const item of summary.art_failed_cards) {
      const key = item.pack_key || summary.pack_key || "";
      if (key) {
        map[key] = (map[key] || 0) + 1;
      }
    }
    return map;
  }, [status]);

  const currentPolicy: ConflictPolicy =
    status?.conflict_policy || studioSettings.conflict_policy || "auto_remap";
  const compatHash = status?.profile_compat_sha256 || "";

  const isBareGithubHandle = (raw: string) =>
    /^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$/.test(raw.trim());

  const openCreatorCatalog = async (rawSource?: string): Promise<boolean> => {
    const src = (rawSource ?? sourceInput).trim();
    if (!src) {
      notify(
        "warning",
        "Enter a creator handle or source",
        "Provide a GitHub handle (e.g. Lucas-Buckley), owner/repo, or catalog URL to browse packs."
      );
      return false;
    }
    setCatalogOpen(true);
    setCatalogLoading(true);
    setCatalogError(null);
    setCatalogData(null);
    setCatalogSource(src);
    setSelectedCatalogPackIds([]);
    try {
      const res = await studioApi.fetchCreatorCatalog(src);
      setCatalogData(res);
      const existingFollow =
        followedCreators[res.creator_id]?.auto_subscribe_new ??
        status?.followed_creators?.[res.creator_id]?.auto_subscribe_new ??
        false;
      setFollowNewPacks(Boolean(existingFollow));
      return true;
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Failed to load creator catalog";
      setCatalogError(msg);
      return false;
    } finally {
      setCatalogLoading(false);
    }
  };

  const handleToggleCatalogPack = (packId: string) => {
    setSelectedCatalogPackIds((prev) =>
      prev.includes(packId)
        ? prev.filter((id) => id !== packId)
        : [...prev, packId]
    );
  };

  const handleSubscribeCatalog = async (
    packIds?: string[],
    singlePackId?: string
  ) => {
    if (!catalogData) return;
    const src = catalogSource || catalogData.source || sourceInput.trim();
    if (singlePackId) {
      setSubscribingCatalogPackId(singlePackId);
    } else {
      setSubscribingCatalog(true);
    }
    try {
      const res = await studioApi.subscribeCatalog({
        source: src,
        pack_ids: packIds,
        all: !packIds,
        follow_new_packs: followNewPacks,
        policy: currentPolicy,
      });
      await onRefresh();
      try {
        const refreshed = await studioApi.getSettings();
        setStudioSettings(refreshed.settings);
        setFollowedCreators(refreshed.followed_creators || {});
      } catch {
        // Ignore non-fatal refresh error
      }
      notify(
        "success",
        `Subscribed to ${res.count} pack${res.count === 1 ? "" : "s"} from ${
          catalogData.display_name || res.creator_id
        }`,
        [
          res.subscribed.join(", "),
          res.follow_new_packs ? "Auto-subscribe enabled for new packs" : null,
        ]
          .filter(Boolean)
          .join(" • ")
      );
      if (!singlePackId) {
        setCatalogOpen(false);
        setSourceInput("");
      } else {
        setSelectedCatalogPackIds((prev) =>
          prev.filter((id) => id !== singlePackId)
        );
      }
    } catch (err) {
      notify(
        "error",
        "Catalog subscribe failed",
        err instanceof Error ? err.message : "Unable to subscribe from catalog"
      );
    } finally {
      setSubscribingCatalog(false);
      setSubscribingCatalogPackId(null);
    }
  };

  const handleFollowNewToggle = async (nextFollow: boolean) => {
    setFollowNewPacks(nextFollow);
    if (!catalogData) return;
    const currentAuto = new Set(
      studioSettings.auto_subscribe_followed_creators || []
    );
    if (nextFollow) {
      currentAuto.add(catalogData.creator_id);
    } else {
      currentAuto.delete(catalogData.creator_id);
    }
    try {
      const res = await studioApi.updateSettings({
        auto_subscribe_followed_creators: Array.from(currentAuto).sort(),
      });
      setStudioSettings(res.settings);
      setFollowedCreators(res.followed_creators || {});
      await onRefresh();
    } catch (err) {
      notify(
        "error",
        "Could not update follow setting",
        err instanceof Error ? err.message : "Settings update failed"
      );
    }
  };

  const handleCopySubscribeLink = async (sub: PackSubscription) => {
    const source =
      sub.canonical_source || sub.source || sub.source_url || sub.pack_key;
    try {
      const host = window.location.hostname.trim().toLowerCase();
      const url =
        host === "127.0.0.1" || host === "localhost" || host === "::1"
          ? new URL(DEFAULT_WEB_STUDIO_URL)
          : new URL(window.location.href);
      url.searchParams.delete("token");
      url.searchParams.set("subscribe", source);
      await navigator.clipboard.writeText(url.toString());
      setCopiedPackLinkKey(sub.pack_key);
      window.setTimeout(() => {
        setCopiedPackLinkKey((prev) =>
          prev === sub.pack_key ? null : prev
        );
      }, 1800);
      notify(
        "info",
        "Subscribe link copied",
        `Share ?subscribe=${source} so friends can subscribe in one click.`
      );
    } catch {
      notify(
        "warning",
        "Clipboard unavailable",
        `Share source: ?subscribe=${encodeURIComponent(source)}`
      );
    }
  };

  const handleExportProfileBundle = async () => {
    setExportingBundle(true);
    try {
      const res = await studioApi.exportProfileBundle({
        include_keys: exportIncludeKeys,
        include_workspaces: exportIncludeWorkspaces,
        include_decks: exportIncludeDecks,
        include_replays: exportIncludeReplays,
        passphrase: exportPassphrase.trim() || undefined,
      });
      if (!res.bundle_b64) {
        throw new Error("Server did not return bundle bytes");
      }
      const bytes = fromBase64(res.bundle_b64);
      const blob = new Blob([new Uint8Array(bytes)], {
        type: "application/zip",
      });
      const blobUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = blobUrl;
      anchor.download = res.filename || "edopro-profile.edopro-profile.zip";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
      void refreshStorageInfo();
      notify(
        "success",
        `Exported ${anchor.download}`,
        `${formatStorageBytes(res.size_bytes)} • ${res.manifest.workspaces.length} workspace(s), ${res.manifest.decks_count} deck(s), ${res.manifest.replays_count} replay(s)`
      );
    } catch (err) {
      notify(
        "error",
        "Profile export failed",
        err instanceof Error ? err.message : "Could not export profile bundle"
      );
    } finally {
      setExportingBundle(false);
    }
  };

  const runBundlePreview = async (bundleB64: string, passphrase: string) => {
    if (!bundleB64) return;
    setPreviewingBundle(true);
    try {
      const preview = await studioApi.previewProfileBundle({
        bundle_b64: bundleB64,
        passphrase: passphrase.trim() || undefined,
      });
      setImportPreview(preview);
    } catch (err) {
      setImportPreview(null);
      notify(
        "error",
        "Invalid profile bundle",
        err instanceof Error ? err.message : "Could not inspect .edopro-profile.zip"
      );
    } finally {
      setPreviewingBundle(false);
    }
  };

  const handleImportFileChange = async (file: File | null) => {
    if (!file) {
      setImportBundleB64("");
      setImportFileName("");
      setImportPreview(null);
      return;
    }
    try {
      const buffer = await file.arrayBuffer();
      const b64 = toBase64(new Uint8Array(buffer));
      setImportBundleB64(b64);
      setImportFileName(file.name);
      await runBundlePreview(b64, importPassphrase);
    } catch (err) {
      notify(
        "error",
        "Could not read bundle file",
        err instanceof Error ? err.message : "Failed to read file"
      );
    }
  };

  const handleImportProfileBundle = async () => {
    if (!importBundleB64) {
      notify("warning", "Select a .edopro-profile.zip file first");
      return;
    }
    setImportingBundle(true);
    try {
      const res = await studioApi.importProfileBundle({
        bundle_b64: importBundleB64,
        mode: importMode,
        passphrase: importPassphrase.trim() || undefined,
        overwrite_existing_keys: overwriteExistingKeys,
      });
      await onRefresh();
      void refreshStorageInfo();
      setImportBundleB64("");
      setImportFileName("");
      setImportPreview(null);
      setImportPassphrase("");
      notify(
        "success",
        `Imported profile bundle (${res.mode})`,
        [
          `${res.workspaces_imported.length} workspace(s)`,
          `${res.decks_imported.length} deck(s)`,
          `${res.replays_imported.length} replay(s)`,
          `${res.keys_installed.length} key(s)`,
        ].join(" • ")
      );
    } catch (err) {
      notify(
        "error",
        "Profile import failed",
        err instanceof Error ? err.message : "Could not import profile bundle"
      );
    } finally {
      setImportingBundle(false);
    }
  };

  const handleEnableCompanionPairing = async () => {
    setCompanionBusy(true);
    try {
      const res = await studioApi.enableCompanionPairing();
      setCompanionPairingCode(res.pairing_code || null);
      setCompanionCodeExpiresAt(
        typeof res.expires_at === "number" ? res.expires_at : null
      );
      const statusRes = await studioApi.getCompanionStatus();
      setCompanionStatus(statusRes);
      notify(
        "success",
        "Website Companion Pairing Enabled",
        res.pairing_code
          ? `Enter port ${window.location.port || "local"} and code ${res.pairing_code} on the Website.`
          : undefined
      );
    } catch (err) {
      notify(
        "error",
        "Could not enable companion pairing",
        err instanceof Error ? err.message : "Companion pairing failed"
      );
    } finally {
      setCompanionBusy(false);
    }
  };

  const handleRevokeCompanionPairing = async () => {
    setCompanionBusy(true);
    try {
      await studioApi.revokeCompanionPairing();
      setCompanionPairingCode(null);
      setCompanionCodeExpiresAt(null);
      const statusRes = await studioApi.getCompanionStatus();
      setCompanionStatus(statusRes);
      notify("info", "Website Companion Pairing Revoked");
    } catch (err) {
      notify(
        "error",
        "Could not revoke companion pairing",
        err instanceof Error ? err.message : "Revoke failed"
      );
    } finally {
      setCompanionBusy(false);
    }
  };

  const handleCopyCompanionCode = async () => {
    if (!companionPairingCode) return;
    try {
      await navigator.clipboard.writeText(companionPairingCode);
      setCopiedCompanionCode(true);
      window.setTimeout(() => setCopiedCompanionCode(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable", "Copy the 6-digit code manually.");
    }
  };

  const getCompanionBridge = () => {
    if (!companionBridgeRef.current) {
      companionBridgeRef.current = new CompanionBridgeClient();
    }
    return companionBridgeRef.current;
  };

  const handleDetectCompanion = async () => {
    setCompanionDetecting(true);
    try {
      const bridge = getCompanionBridge();
      const trimmed = companionPortInput.trim();
      const res = await bridge.detect(
        trimmed ? { target: trimmed } : { ports: DEFAULT_COMPANION_PORTS }
      );
      if (res.detected && res.baseUrl) {
        setCompanionDetectedUrl(res.baseUrl);
        try {
          const parsedUrl = new URL(res.baseUrl);
          if (parsedUrl.port) {
            setCompanionPortInput(parsedUrl.port);
          }
        } catch {
          // Ignore URL parse issues.
        }
        setCompanionPaired(res.paired);
        notify(
          res.paired ? "success" : "info",
          res.paired
            ? `Connected to Desktop Studio (${res.baseUrl})`
            : `Detected Desktop Studio at ${res.baseUrl}`,
          res.paired
            ? "Ready for 1-click Push/Pull sync."
            : res.pairingActive
              ? "Pairing is active — enter the 6-digit code to sync."
              : "Enable Website Companion Pairing in Desktop Studio first."
        );
      } else {
        setCompanionDetectedUrl(null);
        setCompanionPaired(false);
        notify(
          "warning",
          "No Desktop Studio instance detected",
          "Start the Desktop App and enable Website Companion Pairing, then verify the port."
        );
      }
    } catch (err) {
      notify(
        "error",
        "Companion detection failed",
        err instanceof Error ? err.message : "Could not probe localhost"
      );
    } finally {
      setCompanionDetecting(false);
    }
  };

  const ensureCompanionPaired = async (): Promise<CompanionBridgeClient> => {
    const bridge = getCompanionBridge();
    const target = companionPortInput.trim() || companionDetectedUrl || "";
    if (target) {
      bridge.setBaseUrl(target);
    }
    if (!bridge.isPaired()) {
      const code = companionCodeInput.trim();
      if (!/^\d{6}$/.test(code)) {
        throw new Error(
          "Enter the Desktop App's localhost port and 6-digit pairing code."
        );
      }
      await bridge.pair(code, target || undefined);
      setCompanionPaired(true);
      setCompanionDetectedUrl(bridge.getBaseUrl());
    }
    return bridge;
  };

  const handleCompanionPairOnly = async () => {
    setCompanionSyncing("pair");
    try {
      const bridge = await ensureCompanionPaired();
      notify(
        "success",
        "Paired with Desktop Studio",
        bridge.getBaseUrl() || undefined
      );
    } catch (err) {
      setCompanionPaired(false);
      notify(
        "error",
        "Companion pairing failed",
        err instanceof Error ? err.message : "Could not pair with Desktop App"
      );
    } finally {
      setCompanionSyncing(null);
    }
  };

  const handleCompanionSync = async (direction: "push" | "pull") => {
    setCompanionSyncing(direction);
    try {
      const bridge = await ensureCompanionPaired();
      const syncOpts = {
        mode: importMode,
        passphrase: exportPassphrase.trim() || undefined,
      };
      const result =
        direction === "push"
          ? await bridge.pushToDesktop(syncOpts)
          : await bridge.pullFromDesktop(syncOpts);
      setCompanionPaired(bridge.isPaired());
      if (direction === "pull") {
        await onRefresh();
        void refreshStorageInfo();
      }
      notify(
        "success",
        direction === "push"
          ? "Pushed Browser Profile to Desktop"
          : "Pulled Desktop Profile to Browser",
        `${result.baseUrl} • ${formatStorageBytes(result.exportResult.size_bytes)}`
      );
    } catch (err) {
      const bridge = getCompanionBridge();
      setCompanionPaired(bridge.isPaired());
      notify(
        "error",
        direction === "push"
          ? "Push to Desktop failed"
          : "Pull from Desktop failed",
        err instanceof Error ? err.message : "Companion sync failed"
      );
    } finally {
      setCompanionSyncing(null);
    }
  };

  const handleMirrorToDirectory = async () => {
    setMirroringDirectory(true);
    try {
      const diff = await syncVfsToDirectory(new ProfileVfsStore());
      notify(
        "success",
        "Mirrored Browser Profile to Local Folder",
        `${diff.written} file(s) written cleanly.`
      );
    } catch (err) {
      if (
        err &&
        typeof err === "object" &&
        "name" in err &&
        (err as { name?: unknown }).name === "AbortError"
      ) {
        return;
      }
      notify(
        "error",
        "Folder mirror failed",
        err instanceof Error ? err.message : "Could not mirror profile to directory"
      );
    } finally {
      setMirroringDirectory(false);
    }
  };

  const handleSubscribe = async (
    e?: React.FormEvent,
    overridePolicy?: ConflictPolicy,
    savedRequest?: SubscribePackRequest
  ) => {
    e?.preventDefault();
    const req: SubscribePackRequest = savedRequest
      ? { ...savedRequest, policy: overridePolicy }
      : {
          source: sourceInput.trim(),
          creator_id: debugMode
            ? creatorIdOverride.trim() || undefined
            : undefined,
          pack_id: debugMode ? packIdOverride.trim() || undefined : undefined,
          vault_invite: vaultInviteInput.trim() || undefined,
          pic_url: debugMode ? picUrlInput.trim() || undefined : undefined,
          policy: overridePolicy,
        };

    if (!req.source) {
      notify(
        "warning",
        "Enter a pack source",
        webMode
          ? "Provide a GitHub handle, owner/repo, or pack URL."
          : "Provide a GitHub handle, owner/repo, URL, or local pack folder."
      );
      return;
    }

    const hasOverrides = Boolean(
      req.creator_id || req.pack_id || req.vault_invite || req.pic_url || savedRequest
    );
    if (!hasOverrides && isBareGithubHandle(req.source)) {
      setSubscribing(true);
      try {
        const cat = await studioApi.fetchCreatorCatalog(req.source);
        if (!cat.fallback_single_pack || cat.pack_count > 1) {
          setCatalogSource(req.source);
          setCatalogData(cat);
          setCatalogError(null);
          setSelectedCatalogPackIds([]);
          const existingFollow =
            followedCreators[cat.creator_id]?.auto_subscribe_new ??
            status?.followed_creators?.[cat.creator_id]?.auto_subscribe_new ??
            false;
          setFollowNewPacks(Boolean(existingFollow));
          setCatalogOpen(true);
          setSubscribing(false);
          return;
        }
      } catch {
        // Fall through to normal single-pack subscribe (e.g. friend alias)
      } finally {
        setSubscribing(false);
      }
    }

    setSubscribing(true);
    try {
      const res = await studioApi.subscribePack(req);
      setConflictModal(null);
      setRotationPrompt(null);
      setSourceInput("");
      setCreatorIdOverride("");
      setPackIdOverride("");
      setVaultInviteInput("");
      setPicUrlInput("");
      await onRefresh();
      const remapCount = res.remaps_applied?.length || 0;
      const failCount = res.art_failed_cards?.length || 0;
      const subscribeDetails = [
        debugMode ? `TOFU: ${res.tofu_status || "verified"}` : null,
        remapCount > 0
          ? debugMode
            ? `${remapCount} ID(s) auto-remapped`
            : `${remapCount} ID overlap(s) handled automatically`
          : null,
        failCount > 0
          ? `${failCount} artwork file(s) failed (procedural fallback ready)`
          : null,
      ]
        .filter(Boolean)
        .join(" • ");
      notify(
        failCount > 0 ? "warning" : "success",
        `Subscribed to ${res.pack_key || req.source}`,
        subscribeDetails || undefined
      );
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        (err.error === "conflict_prompt_required" || err.error === "conflict")
      ) {
        setConflictModal({
          title: `Resolve Pack Conflicts for "${req.source}"`,
          pendingSubscribeReq: req,
          report: err.details.report as ConflictReport | undefined,
        });
      } else if (
        err instanceof ApiError &&
        err.details?.reason === "creator_key_rotation_required"
      ) {
        setRotationPrompt({
          message: err.message,
          pendingReq: req,
          isSyncAll: false,
        });
      } else {
        const reason =
          err instanceof ApiError ? String(err.details?.reason || "") : "";
        const msg =
          err instanceof Error ? err.message : "Failed to subscribe pack";
        const securityPrefix =
          reason === "creator_key_mismatch" ||
          reason === "origin_mismatch" ||
          reason === "tofu_key_mismatch"
            ? "Security Verification Blocked"
            : "Subscribe failed";
        notify("error", securityPrefix, msg);
      }
    } finally {
      setSubscribing(false);
    }
  };

  const handleSyncAll = async (allowKeyRotation = false) => {
    setSyncingAll(true);
    try {
      const res = await studioApi.syncAll({
        allow_key_rotation: allowKeyRotation,
      });
      setRotationPrompt(null);
      await onRefresh();
      const count = res.count ?? res.synced?.length ?? 0;
      const fails = res.art_failed_cards?.length ?? 0;
      const substantive = res.substantive_art_changes?.length ?? 0;
      const syncDetails = [
        debugMode ? `Compat ${res.profile_compat_sha256.slice(0, 10)}` : null,
        substantive > 0 ? `${substantive} substantive art update(s)` : null,
        fails > 0 ? `${fails} art download failure(s)` : null,
      ]
        .filter(Boolean)
        .join(" • ");
      notify(
        fails > 0 ? "warning" : "success",
        `Synced ${count} pack${count === 1 ? "" : "s"}`,
        syncDetails || undefined
      );
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.details?.reason === "creator_key_rotation_required"
      ) {
        setRotationPrompt({
          message: err.message,
          isSyncAll: true,
        });
      } else {
        notify(
          "error",
          "Sync All failed",
          err instanceof Error ? err.message : "Unable to sync packs"
        );
      }
    } finally {
      setSyncingAll(false);
    }
  };

  const handleCheckConflicts = async (packKey?: string) => {
    if (packKey) setBusyPackKey(packKey);
    try {
      const res = await studioApi.getConflicts(
        packKey ? { pack: packKey } : undefined
      );
      if (!res.has_conflicts) {
        notify(
          "success",
          packKey ? `No conflicts in ${packKey}` : "No pack conflicts detected",
          "All custom Monster Types, setcodes, counters, and passcodes are clean."
        );
        return;
      }
      setConflictModal({
        title: packKey
          ? `Conflict Report: ${packKey}`
          : "All Installed Packs Conflict Report",
        overview: res,
      });
    } catch (err) {
      notify(
        "error",
        "Conflict check failed",
        err instanceof Error ? err.message : "Unable to inspect conflicts"
      );
    } finally {
      setBusyPackKey(null);
    }
  };

  const handlePreviewPack = async (packKey: string) => {
    setPreviewLoading(true);
    setPreviewSearch("");
    setPreviewData(null);
    setBusyPackKey(packKey);
    try {
      const info = await studioApi.getPackInfo(packKey);
      setPreviewData(info);
    } catch (err) {
      notify(
        "error",
        "Could not load pack cards",
        err instanceof Error ? err.message : "Failed to inspect pack"
      );
    } finally {
      setPreviewLoading(false);
      setBusyPackKey(null);
    }
  };

  const handleConfirmUnsubscribe = async () => {
    if (!unsubscribeTarget) return;
    const key = unsubscribeTarget.pack_key;
    setBusyPackKey(key);
    try {
      await studioApi.unsubscribePack(key, true);
      setUnsubscribeTarget(null);
      await onRefresh();
      notify("info", `Unsubscribed from ${key}`);
    } catch (err) {
      notify(
        "error",
        "Unsubscribe failed",
        err instanceof Error ? err.message : "Could not remove pack"
      );
    } finally {
      setBusyPackKey(null);
    }
  };

  const handleCopyLocalHash = async () => {
    if (!compatHash) return;
    try {
      await navigator.clipboard.writeText(compatHash);
      setCopiedLocalHash(true);
      setTimeout(() => setCopiedLocalHash(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable", "Copy the hash manually.");
    }
  };

  const filteredPreviewCards = useMemo(() => {
    if (!previewData) return [];
    const q = previewSearch.trim().toLowerCase();
    if (!q) return previewData.cards;
    return previewData.cards.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        String(c.passcode).includes(q) ||
        (c.effect_text || "").toLowerCase().includes(q)
    );
  }, [previewData, previewSearch]);

  const normalizedFriendHash = friendCompatInput.trim().toLowerCase();
  const normalizedLocalHash = compatHash.trim().toLowerCase();
  const hashComparisonResult =
    normalizedFriendHash.length === 0
      ? null
      : normalizedFriendHash === normalizedLocalHash
      ? "match"
      : "mismatch";

  return (
    <div>
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Layers size={22} color="var(--accent-amber)" />
            <span>Custom Packs</span>
          </h1>
          <p className="page-subtitle">
            {webMode
              ? "Subscribe to creators by GitHub handle, repository, or pack URL. Custom card compatibility and your browser profile sync are managed automatically."
              : "Subscribe to creators by GitHub handle, repository, or local pack. Custom card compatibility and EDOPro profile sync are managed automatically."}
          </p>
        </div>
        <div className="header-actions">
          {debugMode && webMode ? (
            <span
              className={`badge ${
                storageInfo?.persisted ? "badge-emerald" : "badge-cyan"
              }`}
              title={
                storageInfo
                  ? `IndexedDB storage: ${formatStorageBytes(
                      storageInfo.usageBytes
                    )} used${
                      storageInfo.quotaBytes > 0
                        ? ` of ${formatStorageBytes(storageInfo.quotaBytes)}`
                        : ""
                    }`
                  : "Browser IndexedDB profile storage"
              }
            >
              <Database size={13} />
              <span>
                {storageInfo?.persisted
                  ? "Persistent Browser Storage active"
                  : "Browser Storage (IndexedDB)"}
                {storageInfo && storageInfo.quotaBytes > 0
                  ? ` · ${formatStorageBytes(
                      storageInfo.usageBytes
                    )} / ${formatStorageBytes(storageInfo.quotaBytes)}`
                  : ""}
              </span>
            </span>
          ) : null}
          <button
            type="button"
            className="btn btn-cyan"
            onClick={() => void handleSyncAll(false)}
            disabled={syncingAll || loading}
          >
            <RefreshCw size={15} className={syncingAll ? "spin" : ""} />
            <span>{syncingAll ? "Syncing..." : "Sync All"}</span>
          </button>
        </div>
      </header>

      {/* Subscribe Bar */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div className="panel-header" style={{ marginBottom: 10 }}>
          <h2 className="panel-title">
            <Plus size={16} color="var(--accent-amber)" />
            <span>Subscribe to Custom Pack</span>
          </h2>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setShowAdvanced((v) => !v)}
          >
            <SlidersHorizontal size={13} />
            <span>
              {showAdvanced
                ? debugMode
                  ? "Hide Options"
                  : "Hide Vault Invite"
                : debugMode
                  ? "Advanced Options"
                  : "Private Art Vault"}
            </span>
          </button>
        </div>

        <form onSubmit={(e) => handleSubscribe(e)}>
          <div className="field-group" style={{ marginBottom: 6 }}>
            <FieldLabel
              htmlFor="sub-source-input"
              label="Creator or Pack Source"
              optional={false}
              tooltip={
                webMode
                  ? "Enter a creator's GitHub handle (e.g. Lucas-Buckley), owner/repo, or pack release URL."
                  : "Enter a creator's GitHub handle (e.g. Lucas-Buckley), owner/repo, release URL, or local pack folder."
              }
            />
          </div>
          <div className="inline-form">
            <div className="input-grow">
              <input
                id="sub-source-input"
                type="text"
                className="input"
                value={sourceInput}
                onChange={(e) => setSourceInput(e.target.value)}
                placeholder={
                  webMode
                    ? "GitHub handle (Lucas-Buckley), owner/repo, or release URL..."
                    : "GitHub handle (Lucas-Buckley), owner/repo, release URL, or local path..."
                }
                aria-label="Pack source"
              />
            </div>
            <button
              type="button"
              className="btn btn-cyan"
              disabled={subscribing || catalogLoading}
              onClick={() => openCreatorCatalog()}
              title="Inspect all packs published by a creator before subscribing"
            >
              <BookOpen size={15} />
              <span>
                {catalogLoading ? "Loading Catalog..." : "Browse Creator Packs"}
              </span>
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={subscribing}
            >
              <Plus size={15} />
              <span>{subscribing ? "Subscribing..." : "Subscribe & Sync"}</span>
            </button>
          </div>

          {showAdvanced ? (
            <div
              className={debugMode ? "grid-2" : undefined}
              style={{
                marginTop: 12,
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
              }}
            >
              {debugMode ? (
                <>
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="sub-creator-id"
                      label="Creator ID Override"
                      optional
                      tooltip="Optional override for the creator slug instead of using the pack's declared creator_id."
                    />
                    <input
                      id="sub-creator-id"
                      type="text"
                      className="input"
                      value={creatorIdOverride}
                      onChange={(e) => setCreatorIdOverride(e.target.value)}
                      placeholder="e.g. lucas-buckley"
                    />
                  </div>
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="sub-pack-id"
                      label="Pack ID Override"
                      optional
                      tooltip="Optional override for the pack slug stored in your profile."
                    />
                    <input
                      id="sub-pack-id"
                      type="text"
                      className="input"
                      value={packIdOverride}
                      onChange={(e) => setPackIdOverride(e.target.value)}
                      placeholder="e.g. roes"
                    />
                  </div>
                </>
              ) : null}
              <div className="field-group">
                <FieldLabel
                  htmlFor="sub-vault"
                  label="Private Art Vault Invite"
                  optional
                  tooltip="Paste an EDOPRO-VAULT-... invite code if the creator shares private card artwork separately."
                />
                <input
                  id="sub-vault"
                  type="text"
                  className="input mono"
                  value={vaultInviteInput}
                  onChange={(e) => setVaultInviteInput(e.target.value)}
                  placeholder="EDOPRO-VAULT-..."
                />
              </div>
              {debugMode ? (
                <div className="field-group">
                  <FieldLabel
                    htmlFor="sub-pic-url"
                    label="Custom Artwork Base URL"
                    optional
                    tooltip="Optional base URL override for downloading card artwork images."
                  />
                  <input
                    id="sub-pic-url"
                    type="text"
                    className="input"
                    value={picUrlInput}
                    onChange={(e) => setPicUrlInput(e.target.value)}
                    placeholder="https://raw.githubusercontent.com/..."
                  />
                </div>
              ) : null}
            </div>
          ) : null}
        </form>
      </section>

      {rotationPrompt ? (
        <div
          className="callout callout-amber"
          style={{
            marginBottom: 14,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
            <ShieldAlert size={16} style={{ flexShrink: 0, marginTop: 2 }} />
            <div style={{ fontSize: 12.5 }}>
              {debugMode ? (
                <>
                  <strong>
                    Creator Signing Key Rotated (Verified Anchor Match):
                  </strong>{" "}
                  <span>{rotationPrompt.message}</span>
                </>
              ) : (
                <>
                  <strong>Publisher Verification Key Changed</strong> — confirm
                  you trust this update to continue.
                </>
              )}
            </div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className="btn btn-amber btn-sm"
              disabled={subscribing || syncingAll}
              onClick={() => {
                if (rotationPrompt.isSyncAll) {
                  void handleSyncAll(true);
                } else if (rotationPrompt.pendingReq) {
                  void handleSubscribe(undefined, undefined, {
                    ...rotationPrompt.pendingReq,
                    allow_key_rotation: true,
                  });
                }
              }}
            >
              <ShieldCheck size={13} />
              <span>
                {debugMode
                  ? "Trust Rotated Key & Retry"
                  : "Trust Update & Continue"}
              </span>
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setRotationPrompt(null)}
            >
              Dismiss
            </button>
          </div>
        </div>
      ) : null}

      {/* Compat Hash Toolbar (Debug Mode only) */}
      {debugMode ? (
        <div className="toolbar-strip">
          <div className="toolbar-group">
            <span className="field-label">Compat Hash:</span>
            <span className="badge badge-cyan mono">
              {compatHash ? compatHash.slice(0, 12) : "—"}
            </span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setFriendCompatInput("");
                setCompatModalOpen(true);
              }}
            >
              <GitCompare size={14} />
              <span>Compare / Copy</span>
            </button>
          </div>
        </div>
      ) : null}

      {/* Portable Profile Migration (Website <-> Desktop App) */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div
          className="panel-header"
          style={{ marginBottom: showMigrationPanel ? 14 : 0, cursor: "pointer" }}
          onClick={() => setShowMigrationPanel((v) => !v)}
        >
          <h2 className="panel-title">
            <FolderSync size={16} color="var(--accent-amber)" />
            <span>Portable Profile Migration</span>
            <span className="badge badge-cyan">Website &lt;-&gt; Desktop App</span>
            {debugMode && webMode && storageInfo ? (
              <span
                className={`badge ${
                  storageInfo.persisted ? "badge-emerald" : "badge-amber"
                }`}
              >
                <Database size={11} />
                <span>
                  {storageInfo.persisted
                    ? "Persistent Browser Storage active"
                    : "Best-Effort Storage"}
                </span>
              </span>
            ) : null}
          </h2>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={(e) => {
              e.stopPropagation();
              setShowMigrationPanel((v) => !v);
            }}
            aria-expanded={showMigrationPanel}
          >
            <span>{showMigrationPanel ? "Collapse" : "Open Migration"}</span>
            {showMigrationPanel ? (
              <ChevronUp size={14} />
            ) : (
              <ChevronDown size={14} />
            )}
          </button>
        </div>

        {showMigrationPanel ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="grid-2">
              {/* Export Profile Bundle */}
              <div className="migration-subcard">
                <h3 className="migration-subcard-title">
                  <Download size={15} color="var(--accent-amber)" />
                  <span>Export Profile Bundle (.edopro-profile.zip)</span>
                </h3>
                <p
                  style={{
                    margin: 0,
                    fontSize: 12,
                    color: "var(--text-secondary)",
                  }}
                >
                  Save a backup copy of your custom packs, decks, friends,
                  replays, and creator identity into a portable{" "}
                  <span className="mono">.edopro-profile.zip</span> file.
                </p>

                <div className="migration-checkbox-grid">
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={exportIncludeKeys}
                      onChange={(e) => setExportIncludeKeys(e.target.checked)}
                    />
                    <span style={{ fontSize: 12.5 }}>Creator publishing keys</span>
                  </label>
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={exportIncludeWorkspaces}
                      onChange={(e) =>
                        setExportIncludeWorkspaces(e.target.checked)
                      }
                    />
                    <span style={{ fontSize: 12.5 }}>Workspaces</span>
                  </label>
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={exportIncludeDecks}
                      onChange={(e) => setExportIncludeDecks(e.target.checked)}
                    />
                    <span style={{ fontSize: 12.5 }}>Decks</span>
                  </label>
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={exportIncludeReplays}
                      onChange={(e) => setExportIncludeReplays(e.target.checked)}
                    />
                    <span style={{ fontSize: 12.5 }}>Replays</span>
                  </label>
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="migration-export-passphrase"
                    label="Backup Password"
                    optional
                    tooltip={
                      debugMode
                        ? "Optional password that encrypts your Ed25519 creator keypair inside the backup file."
                        : "Optional password that encrypts your creator publishing key inside the backup file."
                    }
                  />
                  <input
                    id="migration-export-passphrase"
                    type="password"
                    className="input"
                    value={exportPassphrase}
                    onChange={(e) => setExportPassphrase(e.target.value)}
                    placeholder="Optional password to protect your creator key"
                  />
                </div>

                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: 8,
                    alignItems: "center",
                  }}
                >
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={exportingBundle}
                    onClick={() => void handleExportProfileBundle()}
                  >
                    <Download size={14} />
                    <span>
                      {exportingBundle
                        ? "Exporting..."
                        : "Export .edopro-profile.zip"}
                    </span>
                  </button>

                  {debugMode && webMode && directorySyncSupported ? (
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={mirroringDirectory}
                      onClick={() => void handleMirrorToDirectory()}
                    >
                      <FolderSync size={14} />
                      <span>
                        {mirroringDirectory
                          ? "Mirroring..."
                          : "Mirror Profile to Local Folder"}
                      </span>
                    </button>
                  ) : null}
                </div>
              </div>

              {/* Import Profile Bundle */}
              <div className="migration-subcard">
                <h3 className="migration-subcard-title">
                  <Upload size={15} color="var(--accent-cyan)" />
                  <span>Import Profile Bundle (.edopro-profile.zip)</span>
                </h3>
                <p
                  style={{
                    margin: 0,
                    fontSize: 12,
                    color: "var(--text-secondary)",
                  }}
                >
                  Preview a backup file before applying it as{" "}
                  <strong>Merge</strong> (recommended) or{" "}
                  <strong>Replace</strong>.
                </p>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="migration-import-file"
                    label="Backup File (.edopro-profile.zip)"
                    optional={false}
                    tooltip="Select a .edopro-profile.zip backup file exported from EDOPro Studio."
                  />
                  <input
                    id="migration-import-file"
                    type="file"
                    accept=".zip,.edopro-profile.zip"
                    className="input"
                    onChange={(e) =>
                      void handleImportFileChange(e.target.files?.[0] ?? null)
                    }
                  />
                  {importFileName ? (
                    <span style={{ fontSize: 11.5, color: "var(--accent-cyan)" }}>
                      Selected: <span className="mono">{importFileName}</span>
                    </span>
                  ) : null}
                </div>

                <div className="inline-form">
                  <div className="input-grow">
                    <FieldLabel
                      htmlFor="migration-import-passphrase"
                      label="Backup Password"
                      optional
                      tooltip="Enter the password used when this backup was exported, if its creator keys were encrypted."
                    />
                    <input
                      id="migration-import-passphrase"
                      type="password"
                      className="input"
                      style={{ marginTop: 4 }}
                      value={importPassphrase}
                      onChange={(e) => setImportPassphrase(e.target.value)}
                      placeholder="Enter password if backup is protected"
                    />
                  </div>
                  {importBundleB64 ? (
                    <div style={{ display: "flex", alignItems: "flex-end" }}>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={previewingBundle}
                        onClick={() =>
                          void runBundlePreview(importBundleB64, importPassphrase)
                        }
                      >
                        <RefreshCw
                          size={13}
                          className={previewingBundle ? "spin" : ""}
                        />
                        <span>Preview</span>
                      </button>
                    </div>
                  ) : null}
                </div>

                {importPreview ? (
                  <div
                    className={`callout ${
                      importPreview.passphrase_required &&
                      !importPreview.passphrase_valid
                        ? "callout-amber"
                        : "callout-cyan"
                    }`}
                    style={{ flexDirection: "column", gap: 6 }}
                  >
                    <div
                      style={{
                        display: "flex",
                        flexWrap: "wrap",
                        gap: 6,
                        alignItems: "center",
                      }}
                    >
                      <strong>Backup Contents</strong>
                      <span className="badge mono">
                        {importPreview.workspaces.length} workspace(s)
                      </span>
                      <span className="badge mono">
                        {importPreview.subscribed_packs} pack(s)
                      </span>
                      <span className="badge mono">
                        {importPreview.friends_count} friend(s)
                      </span>
                      <span className="badge mono">
                        {importPreview.decks_count} deck(s)
                      </span>
                      <span className="badge mono">
                        {importPreview.replays_count} replay(s)
                      </span>
                    </div>
                    <div style={{ fontSize: 12 }}>
                      Creator:{" "}
                      <span className="mono">
                        {importPreview.creator_identity?.creator_id || "none"}
                      </span>{" "}
                      • Publishing Keys:{" "}
                      {importPreview.includes_keys
                        ? importPreview.keys_encrypted
                          ? importPreview.passphrase_valid
                            ? "Password protected (unlocked)"
                            : "Password protected (enter password above)"
                          : `Included (${importPreview.key_creator_ids.join(", ") || "ready"})`
                        : "Not included"}
                    </div>
                  </div>
                ) : null}

                <div className="grid-2" style={{ gap: 10 }}>
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="migration-import-mode"
                      label="Import Mode"
                      optional={false}
                      tooltip="Merge adds items from the backup without deleting existing data. Replace overwrites your current profile."
                    />
                    <select
                      id="migration-import-mode"
                      className="select"
                      value={importMode}
                      onChange={(e) =>
                        setImportMode(
                          e.target.value === "replace" ? "replace" : "merge"
                        )
                      }
                    >
                      <option value="merge">Merge (Recommended)</option>
                      <option value="replace">Replace Existing Profile</option>
                    </select>
                  </div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "flex-end",
                      paddingBottom: 6,
                    }}
                  >
                    <label
                      className="checkbox-row"
                      title="When checked, creator publishing keys in the backup replace matching keys already stored on this device."
                    >
                      <input
                        type="checkbox"
                        checked={overwriteExistingKeys}
                        onChange={(e) =>
                          setOverwriteExistingKeys(e.target.checked)
                        }
                      />
                      <span style={{ fontSize: 12 }}>
                        Replace existing creator keys on this device{" "}
                        <span className="field-optional-tag">(optional)</span>
                      </span>
                      <span
                        className="field-help-icon"
                        title="When checked, creator publishing keys in the backup replace matching keys already stored on this device."
                        aria-label="Replace existing creator keys help"
                      >
                        <HelpCircle size={12} />
                      </span>
                    </label>
                  </div>
                </div>

                <div>
                  <button
                    type="button"
                    className="btn btn-cyan btn-sm"
                    disabled={!importBundleB64 || importingBundle}
                    onClick={() => void handleImportProfileBundle()}
                  >
                    <Upload size={14} />
                    <span>
                      {importingBundle ? "Importing..." : "Import Bundle"}
                    </span>
                  </button>
                </div>
              </div>
            </div>

            {/* Live Desktop Companion Sync (Debug Mode only) */}
            {debugMode ? (
              <div className="migration-subcard">
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  flexWrap: "wrap",
                  gap: 10,
                }}
              >
                <h3 className="migration-subcard-title">
                  {webMode ? (
                    <Plug size={15} color="var(--accent-emerald)" />
                  ) : (
                    <KeyRound size={15} color="var(--accent-emerald)" />
                  )}
                  <span>
                    {webMode
                      ? "Live Desktop Companion Sync"
                      : "Website Companion Pairing"}
                  </span>
                </h3>
                {webMode ? (
                  <span
                    className={`badge ${
                      companionPaired ? "badge-emerald" : "badge-amber"
                    }`}
                  >
                    {companionPaired
                      ? `Paired (${companionDetectedUrl || companionPortInput})`
                      : companionDetectedUrl
                        ? `Detected (${companionDetectedUrl})`
                        : "Not paired"}
                  </span>
                ) : (
                  <span
                    className={`badge ${
                      companionStatus?.enabled ? "badge-emerald" : "badge-amber"
                    }`}
                  >
                    {companionLoading
                      ? "Checking..."
                      : companionStatus?.enabled
                        ? `Enabled (${companionStatus.paired_count ?? 0} paired)`
                        : "Disabled"}
                  </span>
                )}
              </div>

              {!webMode ? (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <p
                    style={{
                      margin: 0,
                      fontSize: 12,
                      color: "var(--text-secondary)",
                    }}
                  >
                    Allow the EDOPro Studio Website to securely push or pull
                    your profile over localhost (port{" "}
                    <span className="mono">
                      {window.location.port || "local"}
                    </span>
                    ). Pairing stays in memory only and expires automatically.
                  </p>

                  {companionPairingCode ? (
                    <div className="code-box">
                      <span>
                        Pairing Code:{" "}
                        <strong style={{ fontSize: 15, letterSpacing: "0.14em" }}>
                          {companionPairingCode}
                        </strong>
                        {companionCodeExpiresAt ? (
                          <span
                            style={{
                              marginLeft: 10,
                              fontSize: 11,
                              color: "var(--text-secondary)",
                            }}
                          >
                            (expires{" "}
                            {new Date(
                              companionCodeExpiresAt * 1000
                            ).toLocaleTimeString()}
                            )
                          </span>
                        ) : null}
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={() => void handleCopyCompanionCode()}
                      >
                        {copiedCompanionCode ? (
                          <Check size={13} />
                        ) : (
                          <Copy size={13} />
                        )}
                        <span>
                          {copiedCompanionCode ? "Copied" : "Copy Code"}
                        </span>
                      </button>
                    </div>
                  ) : null}

                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={companionBusy}
                      onClick={() => void handleEnableCompanionPairing()}
                    >
                      <KeyRound size={13} />
                      <span>
                        {companionBusy
                          ? "Updating..."
                          : companionPairingCode
                            ? "Generate New Code"
                            : "Enable Website Companion Pairing"}
                      </span>
                    </button>
                    {companionStatus?.enabled ? (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={companionBusy}
                        onClick={() => void handleRevokeCompanionPairing()}
                      >
                        <Unplug size={13} />
                        <span>Revoke Pairing</span>
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : (
                <div
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <p
                    style={{
                      margin: 0,
                      fontSize: 12,
                      color: "var(--text-secondary)",
                    }}
                  >
                    Connect directly to your running Desktop App over{" "}
                    <span className="mono">127.0.0.1</span> to push browser
                    decks/cards to Desktop or pull your Desktop profile into the
                    browser.
                  </p>

                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="companion-port-input"
                        label="Desktop Companion Port or Localhost URL"
                        optional={false}
                        tooltip="Port or localhost URL of the running Desktop EDOPro Studio app (e.g. 7910 or http://127.0.0.1:7910)."
                      />
                      <div className="inline-form">
                        <div className="input-grow">
                          <input
                            id="companion-port-input"
                            type="text"
                            className="input mono"
                            value={companionPortInput}
                            onChange={(e) => {
                              setCompanionPortInput(e.target.value);
                              setCompanionPaired(false);
                              companionBridgeRef.current?.clearPairing();
                            }}
                            placeholder="e.g. 7910 or http://127.0.0.1:7910"
                          />
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          disabled={companionDetecting}
                          onClick={() => void handleDetectCompanion()}
                        >
                          <Search size={13} />
                          <span>
                            {companionDetecting ? "Detecting..." : "Detect"}
                          </span>
                        </button>
                      </div>
                    </div>

                    <div className="field-group">
                      <FieldLabel
                        htmlFor="companion-code-input"
                        label="6-Digit Pairing Code"
                        optional={false}
                        tooltip="Enter the 6-digit pairing code shown in the Desktop App."
                      />
                      <input
                        id="companion-code-input"
                        type="text"
                        className="input mono"
                        value={companionCodeInput}
                        onChange={(e) => setCompanionCodeInput(e.target.value)}
                        placeholder="6-digit code"
                        maxLength={6}
                      />
                    </div>
                  </div>

                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                    {!companionPaired ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={companionSyncing !== null}
                        onClick={() => void handleCompanionPairOnly()}
                      >
                        <Plug size={13} />
                        <span>
                          {companionSyncing === "pair" ? "Pairing..." : "Pair"}
                        </span>
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={companionSyncing !== null}
                      onClick={() => void handleCompanionSync("push")}
                    >
                      <ArrowUpFromLine size={13} />
                      <span>
                        {companionSyncing === "push"
                          ? "Pushing..."
                          : "Push Profile to Desktop"}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={companionSyncing !== null}
                      onClick={() => void handleCompanionSync("pull")}
                    >
                      <ArrowDownToLine size={13} />
                      <span>
                        {companionSyncing === "pull"
                          ? "Pulling..."
                          : "Pull Profile from Desktop"}
                      </span>
                    </button>
                  </div>
                </div>
              )}
              </div>
            ) : null}
          </div>
        ) : null}
      </section>

      {/* Installed Packs Grid */}
      {packs.length === 0 ? (
        <div className="empty-state">
          <ShieldCheck size={34} color="var(--accent-cyan)" />
          <h3>No custom packs subscribed yet</h3>
          <p>
            Enter a creator&apos;s GitHub handle (like{" "}
            <span className="mono">Lucas-Buckley</span>) or repository above to
            download cards, scripts, and artwork into your isolated EDOPro
            profile.
          </p>
        </div>
      ) : (
        <div className="pack-grid">
          {packs.map((sub) => {
            const cardCount = sub.passcodes?.length ?? 0;
            const artFailCount = artFailuresByPack[sub.pack_key] ?? 0;
            const isBusy = busyPackKey === sub.pack_key;

            return (
              <article key={sub.pack_key} className="pack-card">
                <div>
                  <div className="pack-card-top">
                    <div>
                      <h3 className="pack-name">
                        {sub.display_name || sub.pack_id}
                      </h3>
                      <div className="pack-key">{sub.pack_key}</div>
                    </div>
                    <span className="badge mono">
                      v{sub.pack_version || "0.0.0"}
                    </span>
                  </div>

                  <div className="pack-meta-row" style={{ marginTop: 12 }}>
                    <span className="badge">
                      <span>{cardCount} card{cardCount === 1 ? "" : "s"}</span>
                    </span>
                    {renderTofuBadge(sub, debugMode)}
                    {renderArtBadge(sub, artFailCount)}
                  </div>

                  {sub.art_substantive && sub.art_change_note ? (
                    <div
                      className="callout callout-amber"
                      style={{ marginTop: 10, padding: "7px 10px" }}
                    >
                      <AlertTriangle
                        size={14}
                        style={{ flexShrink: 0, marginTop: 2 }}
                      />
                      <span>{sub.art_change_note}</span>
                    </div>
                  ) : null}

                  <div
                    style={{
                      marginTop: 10,
                      fontSize: 12,
                      color: "var(--text-muted)",
                    }}
                  >
                    {debugMode ? (
                      <>
                        <div>
                          Creator:{" "}
                          <span className="mono" style={{ color: "var(--text-secondary)" }}>
                            {sub.creator_id}
                          </span>
                          {sub.creator_anchor ? (
                            <span
                              className="mono"
                              style={{ marginLeft: 6, color: "var(--accent-emerald)" }}
                            >
                              ({sub.creator_anchor})
                            </span>
                          ) : null}
                        </div>
                        {sub.source_origin ? (
                          <div>
                            Origin:{" "}
                            <span className="mono" style={{ color: "var(--text-secondary)" }}>
                              {sub.source_origin}
                            </span>
                          </div>
                        ) : null}
                      </>
                    ) : (
                      <div>
                        Creator:{" "}
                        <span style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                          {sub.creator_handle || sub.creator_id}
                        </span>
                      </div>
                    )}
                    {sub.synced_at ? (
                      <div>
                        Synced:{" "}
                        <span className="mono">
                          {new Date(sub.synced_at).toLocaleString()}
                        </span>
                      </div>
                    ) : null}
                  </div>
                </div>

                <div className="pack-card-actions">
                  <button
                    type="button"
                    className="btn btn-sm btn-cyan"
                    disabled={isBusy}
                    onClick={() => handlePreviewPack(sub.pack_key)}
                  >
                    <Eye size={13} />
                    <span>Preview Cards</span>
                  </button>
                  {debugMode ? (
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      disabled={isBusy}
                      onClick={() => handleCheckConflicts(sub.pack_key)}
                    >
                      <AlertTriangle size={13} />
                      <span>Conflicts</span>
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    disabled={isBusy}
                    onClick={() => void handleCopySubscribeLink(sub)}
                    title="Copy shareable ?subscribe=... link"
                  >
                    {copiedPackLinkKey === sub.pack_key ? (
                      <Check size={13} />
                    ) : (
                      <Link2 size={13} />
                    )}
                    <span>
                      {copiedPackLinkKey === sub.pack_key
                        ? "Link Copied"
                        : "Copy Subscribe Link"}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    disabled={isBusy}
                    onClick={() => setUnsubscribeTarget(sub)}
                    style={{ marginLeft: "auto" }}
                  >
                    <Trash2 size={13} />
                    <span>Remove</span>
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Preview Cards Modal */}
      {(previewLoading || previewData) && (
        <div
          className="modal-backdrop"
          onClick={() => {
            if (!previewLoading) setPreviewData(null);
          }}
        >
          <div
            className="modal modal-lg"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Preview Pack Cards"
          >
            <div className="modal-header">
              <div>
                <h2 className="modal-title">
                  {previewData
                    ? `${String(
                        previewData.metadata?.display_name ||
                          previewData.pack_key
                      )} — ${previewData.card_count} Card${
                        previewData.card_count === 1 ? "" : "s"
                      }`
                    : "Loading pack cards..."}
                </h2>
                {previewData ? (
                  <div className="pack-key" style={{ marginTop: 4 }}>
                    {previewData.pack_key}
                    {debugMode
                      ? ` • Compat ${
                          previewData.subscription?.compat_sha256?.slice(0, 12) ||
                          "—"
                        }`
                      : ""}
                  </div>
                ) : null}
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setPreviewData(null)}
              >
                <X size={16} />
              </button>
            </div>

            {previewLoading ? (
              <div style={{ padding: 30, textAlign: "center", color: "var(--text-secondary)" }}>
                <RefreshCw size={22} className="spin" />
                <p>Reading card database &amp; artwork...</p>
              </div>
            ) : previewData ? (
              <div>
                {previewData.remaps.length > 0 ? (
                  <div className="callout callout-cyan" style={{ marginBottom: 14 }}>
                    <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                    <div>
                      <strong>
                        {previewData.remaps.length} automatic ID remap(s) active
                      </strong>{" "}
                      to keep this pack compatible with your other packs.
                    </div>
                  </div>
                ) : null}

                <div style={{ marginBottom: 14 }}>
                  <FieldLabel
                    htmlFor="preview-card-search"
                    label="Filter Cards"
                    optional
                    tooltip="Search cards in this pack by card name, passcode, or effect text."
                  />
                  <div style={{ position: "relative", marginTop: 4 }}>
                    <Search
                      size={15}
                      style={{
                        position: "absolute",
                        left: 11,
                        top: "50%",
                        transform: "translateY(-50%)",
                        color: "var(--text-muted)",
                      }}
                    />
                    <input
                      id="preview-card-search"
                      type="text"
                      className="input"
                      style={{ paddingLeft: 34 }}
                      value={previewSearch}
                      onChange={(e) => setPreviewSearch(e.target.value)}
                      placeholder="Filter cards by name, passcode, or effect text..."
                    />
                  </div>
                </div>

                {filteredPreviewCards.length === 0 ? (
                  <div className="empty-state">
                    <p>No matching cards in this pack.</p>
                  </div>
                ) : (
                  <div className="preview-card-list">
                    {filteredPreviewCards.map((card) => (
                      <div key={card.passcode} className="preview-card-item">
                        <PackPreviewCardArt
                          packKey={previewData.pack_key}
                          passcode={card.passcode}
                          name={card.name}
                          officialArtCdnTemplate={officialArtCdnTemplate}
                        />
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div
                            style={{
                              fontWeight: 600,
                              fontSize: 13.5,
                              color: "var(--text-primary)",
                            }}
                          >
                            {card.name}
                          </div>
                          <div
                            className="mono"
                            style={{
                              fontSize: 11,
                              color: "var(--accent-cyan)",
                              marginTop: 2,
                            }}
                          >
                            #{card.passcode}
                            {card.level ? ` • LV ${card.level}` : ""}
                            {typeof card.atk === "number"
                              ? ` • ${card.atk < 0 ? "?" : card.atk}/${
                                  card.def < 0 ? "?" : card.def
                                }`
                              : ""}
                          </div>
                          <p
                            style={{
                              margin: "6px 0 0",
                              fontSize: 11.5,
                              color: "var(--text-secondary)",
                              display: "-webkit-box",
                              WebkitLineClamp: 3,
                              WebkitBoxOrient: "vertical",
                              overflow: "hidden",
                            }}
                          >
                            {card.effect_text || "No effect text."}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
          </div>
        </div>
      )}

      {/* Profile Compat Hash Copy / Compare Modal (Debug Mode only) */}
      {debugMode && compatModalOpen ? (
        <div
          className="modal-backdrop"
          onClick={() => setCompatModalOpen(false)}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Compare Profile Compatibility Hash"
          >
            <div className="modal-header">
              <h2 className="modal-title">Profile Compatibility Hash</h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setCompatModalOpen(false)}
              >
                <X size={16} />
              </button>
            </div>

            <p style={{ margin: "0 0 10px", fontSize: 13, color: "var(--text-secondary)" }}>
              Share this SHA-256 digest with friends before a match. Identical
              hashes guarantee both players have the exact same custom card
              databases and scripts.
            </p>

            <div className="field-group" style={{ marginBottom: 14 }}>
              <span className="field-label">Your Profile Compat Hash</span>
              <div className="code-box">
                <span>{compatHash || "No packs installed"}</span>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={handleCopyLocalHash}
                  disabled={!compatHash}
                >
                  {copiedLocalHash ? <Check size={13} /> : <Copy size={13} />}
                  <span>{copiedLocalHash ? "Copied" : "Copy"}</span>
                </button>
              </div>
            </div>

            <div className="field-group">
              <FieldLabel
                htmlFor="friend-compat-input"
                label="Paste Friend's Compat Hash to Compare"
                optional
                tooltip="Paste your friend's SHA-256 compatibility hash to confirm both profiles match."
              />
              <input
                id="friend-compat-input"
                type="text"
                className="input mono"
                value={friendCompatInput}
                onChange={(e) => setFriendCompatInput(e.target.value)}
                placeholder="Paste friend's SHA-256 compat hash..."
              />
            </div>

            {hashComparisonResult === "match" ? (
              <div className="callout callout-emerald" style={{ marginTop: 12 }}>
                <CheckCircle2 size={16} style={{ flexShrink: 0, marginTop: 1 }} />
                <div>
                  <strong>Exact Match!</strong> Your custom pack state matches
                  your friend&apos;s profile 100%.
                </div>
              </div>
            ) : hashComparisonResult === "mismatch" ? (
              <div className="callout callout-rose" style={{ marginTop: 12 }}>
                <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 1 }} />
                <div>
                  <strong>Hash Mismatch.</strong> One of you has different or
                  outdated packs. Run <strong>Sync All</strong> or join via an{" "}
                  <span className="mono">EDOPRO-ROOM-</span> invite code.
                </div>
              </div>
            ) : null}

            <div className="modal-footer">
              <button
                type="button"
                className="btn"
                onClick={() => setCompatModalOpen(false)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Conflict Prompt / Inspector Modal */}
      {conflictModal ? (
        <div
          className="modal-backdrop"
          onClick={() => setConflictModal(null)}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Conflict Details"
          >
            <div className="modal-header">
              <h2 className="modal-title">{conflictModal.title}</h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setConflictModal(null)}
              >
                <X size={16} />
              </button>
            </div>

            {conflictModal.report ? (
              <div className="list-stack">
                {debugMode ? (
                  <>
                    {conflictModal.report.fatal_conflicts?.length > 0 ? (
                      <div className="callout callout-rose">
                        <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                        <div>
                          <strong>
                            {conflictModal.report.fatal_conflicts.length} fatal
                            conflict(s)
                          </strong>{" "}
                          found (e.g. overlapping passcodes).
                        </div>
                      </div>
                    ) : null}
                    {conflictModal.report.remappable_conflicts?.length > 0 ? (
                      <div className="callout callout-amber">
                        <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                        <div>
                          <strong>
                            {conflictModal.report.remappable_conflicts.length}{" "}
                            remappable ID conflict(s)
                          </strong>{" "}
                          (custom Monster Type bits, system IDs, setcodes, or
                          counters).
                        </div>
                      </div>
                    ) : null}
                    {[
                      ...(conflictModal.report.fatal_conflicts || []),
                      ...(conflictModal.report.remappable_conflicts || []),
                    ].map((c, idx) => (
                      <div key={idx} className="list-row">
                        <div>
                          <span className="badge badge-amber mono">
                            {c.kind}
                          </span>{" "}
                          <span className="mono" style={{ fontSize: 12 }}>
                            {String(c.value)}
                          </span>
                          {c.with_pack ? (
                            <span
                              style={{
                                color: "var(--text-secondary)",
                                fontSize: 12,
                              }}
                            >
                              {" "}
                              conflicts with{" "}
                              <span className="mono">{c.with_pack}</span>
                            </span>
                          ) : null}
                          {c.reason ? (
                            <div
                              style={{
                                fontSize: 12,
                                color: "var(--text-muted)",
                                marginTop: 3,
                              }}
                            >
                              {c.reason}
                            </div>
                          ) : null}
                        </div>
                        {c.suggested !== null && c.suggested !== undefined ? (
                          <span className="badge badge-cyan mono">
                            → {String(c.suggested)}
                          </span>
                        ) : null}
                      </div>
                    ))}
                  </>
                ) : (
                  <>
                    {conflictModal.report.fatal_conflicts?.length > 0 ? (
                      <div className="callout callout-rose">
                        <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                        <div>
                          <strong>
                            {conflictModal.report.fatal_conflicts.length} card
                            ID conflict(s)
                          </strong>{" "}
                          cannot be adjusted automatically because two packs use
                          the same card ID.
                        </div>
                      </div>
                    ) : null}
                    {conflictModal.report.remappable_conflicts?.length > 0 ? (
                      <div className="callout callout-cyan">
                        <CheckCircle2 size={16} style={{ flexShrink: 0 }} />
                        <div>
                          <strong>
                            {conflictModal.report.remappable_conflicts.length}{" "}
                            ID overlap(s) handled automatically
                          </strong>{" "}
                          so this pack works smoothly alongside your other
                          installed packs.
                        </div>
                      </div>
                    ) : null}
                  </>
                )}
              </div>
            ) : null}

            {conflictModal.overview ? (
              <div className="list-stack">
                {Object.entries(conflictModal.overview.packs || {})
                  .filter(([, rep]) => rep.has_conflicts)
                  .map(([key, rep]) => (
                    <div key={key} className="panel" style={{ padding: 12 }}>
                      <div className="pack-key" style={{ marginBottom: 6 }}>
                        {key}
                      </div>
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                        Fatal: {rep.fatal_conflicts.length} • Remappable:{" "}
                        {rep.remappable_conflicts.length}
                      </div>
                    </div>
                  ))}
                {(conflictModal.overview.fatal_conflicts?.length || 0) > 0 ||
                (conflictModal.overview.remappable_conflicts?.length || 0) >
                  0 ? (
                  <div className="panel" style={{ padding: 12 }}>
                    <div style={{ fontSize: 12.5 }}>
                      Fatal: {conflictModal.overview.fatal_conflicts?.length || 0}{" "}
                      • Remappable:{" "}
                      {conflictModal.overview.remappable_conflicts?.length || 0}
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}

            <div className="modal-footer">
              {conflictModal.pendingSubscribeReq ? (
                <>
                  <button
                    type="button"
                    className="btn"
                    onClick={() =>
                      handleSubscribe(
                        undefined,
                        "prefer_existing",
                        conflictModal.pendingSubscribeReq
                      )
                    }
                  >
                    Prefer Existing
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() =>
                      handleSubscribe(
                        undefined,
                        "prefer_incoming",
                        conflictModal.pendingSubscribeReq
                      )
                    }
                  >
                    Prefer Incoming
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() =>
                      handleSubscribe(
                        undefined,
                        "auto_remap",
                        conflictModal.pendingSubscribeReq
                      )
                    }
                  >
                    Auto-Remap &amp; Install
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn"
                  onClick={() => setConflictModal(null)}
                >
                  Close
                </button>
              )}
            </div>
          </div>
        </div>
      ) : null}

      {/* Unsubscribe Confirmation Modal */}
      {unsubscribeTarget ? (
        <div
          className="modal-backdrop"
          onClick={() => setUnsubscribeTarget(null)}
        >
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Remove Pack"
          >
            <div className="modal-header">
              <h2 className="modal-title">Remove Custom Pack?</h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setUnsubscribeTarget(null)}
              >
                <X size={16} />
              </button>
            </div>
            <p style={{ margin: 0, color: "var(--text-secondary)" }}>
              Remove{" "}
              <strong style={{ color: "var(--text-primary)" }}>
                {unsubscribeTarget.display_name || unsubscribeTarget.pack_key}
              </strong>{" "}
              (<span className="mono">{unsubscribeTarget.pack_key}</span>) from
              this EDOPro profile and delete its downloaded pack files?
            </p>
            <div className="modal-footer">
              <button
                type="button"
                className="btn"
                onClick={() => setUnsubscribeTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={handleConfirmUnsubscribe}
                disabled={busyPackKey === unsubscribeTarget.pack_key}
              >
                <Trash2 size={14} />
                <span>Remove Pack</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Multi-Pack Creator Catalog Drawer */}
      {catalogOpen ? (
        <div
          className="modal-backdrop"
          style={{
            display: "flex",
            justifyContent: "flex-end",
            alignItems: "stretch",
            padding: 0,
          }}
          onClick={() => {
            if (!subscribingCatalog && !subscribingCatalogPackId) {
              setCatalogOpen(false);
            }
          }}
        >
          <aside
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Creator Pack Catalog"
            style={{
              width: "min(620px, 100vw)",
              height: "100%",
              overflowY: "auto",
              background: "var(--bg-panel)",
              borderLeft: "1px solid var(--border-strong)",
              boxShadow: "var(--shadow-lg)",
              padding: 22,
              display: "flex",
              flexDirection: "column",
              gap: 16,
            }}
          >
            <div className="modal-header" style={{ marginBottom: 0 }}>
              <div>
                <h2 className="modal-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <BookOpen size={18} color="var(--accent-cyan)" />
                  <span>
                    {catalogData
                      ? `${catalogData.display_name || catalogData.creator_id} — Pack Catalog`
                      : "Creator Pack Catalog"}
                  </span>
                </h2>
                <div className="pack-key" style={{ marginTop: 4 }}>
                  {catalogData
                    ? `@${catalogData.creator_id} • ${catalogData.pack_count} pack${
                        catalogData.pack_count === 1 ? "" : "s"
                      }${
                        debugMode && catalogData.fallback_single_pack
                          ? " (single-pack fallback)"
                          : ""
                      }`
                    : catalogSource}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={subscribingCatalog || Boolean(subscribingCatalogPackId)}
                onClick={() => setCatalogOpen(false)}
                aria-label="Close catalog drawer"
              >
                <X size={16} />
              </button>
            </div>

            {catalogLoading ? (
              <div
                style={{
                  padding: 40,
                  textAlign: "center",
                  color: "var(--text-secondary)",
                }}
              >
                <RefreshCw size={22} className="spin" />
                <p style={{ marginTop: 10 }}>
                  Fetching creator catalog for <span className="mono">{catalogSource}</span>...
                </p>
              </div>
            ) : catalogError ? (
              <div className="callout callout-rose">
                <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  <strong>Could not load creator catalog</strong>
                  <div style={{ marginTop: 4 }}>{catalogError}</div>
                </div>
              </div>
            ) : catalogData ? (
              <>
                {/* Follow & Subscribe All Controls */}
                <div
                  style={{
                    padding: 13,
                    borderRadius: "var(--radius-md)",
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border-subtle)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 12,
                  }}
                >
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={followNewPacks}
                      disabled={subscribingCatalog}
                      onChange={(e) => handleFollowNewToggle(e.target.checked)}
                    />
                    <span style={{ fontSize: 13 }}>
                      <strong>Auto-subscribe to new packs from this creator</strong>
                      <span
                        style={{
                          display: "block",
                          fontSize: 11.5,
                          color: "var(--text-muted)",
                        }}
                      >
                        Future <span className="mono">Sync All</span> runs will
                        automatically pull newly published packs by{" "}
                        <span className="mono">{catalogData.creator_id}</span>.
                      </span>
                    </span>
                  </label>

                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 8,
                      alignItems: "center",
                    }}
                  >
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={
                        subscribingCatalog ||
                        Boolean(subscribingCatalogPackId) ||
                        catalogData.packs.length === 0
                      }
                      onClick={() => handleSubscribeCatalog(undefined)}
                    >
                      {subscribingCatalog ? (
                        <RefreshCw size={14} className="spin" />
                      ) : (
                        <Plus size={14} />
                      )}
                      <span>
                        {subscribingCatalog
                          ? "Subscribing..."
                          : `Subscribe to All Packs (${catalogData.packs.length})`}
                      </span>
                    </button>

                    {selectedCatalogPackIds.length > 0 ? (
                      <button
                        type="button"
                        className="btn btn-cyan"
                        disabled={
                          subscribingCatalog || Boolean(subscribingCatalogPackId)
                        }
                        onClick={() =>
                          handleSubscribeCatalog(selectedCatalogPackIds)
                        }
                      >
                        <Check size={14} />
                        <span>
                          Subscribe Selected ({selectedCatalogPackIds.length})
                        </span>
                      </button>
                    ) : null}
                  </div>
                </div>

                {/* Pack List */}
                {catalogData.packs.length === 0 ? (
                  <div className="empty-state">
                    <p>This creator catalog currently lists zero packs.</p>
                  </div>
                ) : (
                  <div className="list-stack" style={{ gap: 10 }}>
                    {catalogData.packs.map((item: CatalogPackItem) => {
                      const alreadySubscribed = Boolean(
                        status?.subscriptions?.[item.pack_key]
                      );
                      const isChecked = selectedCatalogPackIds.includes(
                        item.pack_id
                      );
                      const isPrivateArt =
                        item.art_privacy === "private_vault";
                      const isRowBusy =
                        subscribingCatalog ||
                        subscribingCatalogPackId === item.pack_id;

                      return (
                        <article
                          key={item.pack_key}
                          style={{
                            padding: 14,
                            borderRadius: "var(--radius-md)",
                            background: "var(--bg-elevated)",
                            border: `1px solid ${
                              isChecked
                                ? "var(--accent-cyan-border)"
                                : "var(--border-subtle)"
                            }`,
                            display: "flex",
                            flexDirection: "column",
                            gap: 10,
                          }}
                        >
                          <div
                            style={{
                              display: "flex",
                              alignItems: "flex-start",
                              justifyContent: "space-between",
                              gap: 10,
                            }}
                          >
                            <label
                              className="checkbox-row"
                              style={{ alignItems: "flex-start", flex: 1 }}
                            >
                              <input
                                type="checkbox"
                                checked={isChecked}
                                disabled={isRowBusy}
                                onChange={() =>
                                  handleToggleCatalogPack(item.pack_id)
                                }
                                style={{ marginTop: 3 }}
                              />
                              <div>
                                <div
                                  style={{
                                    fontWeight: 600,
                                    fontSize: 14.5,
                                    color: "var(--text-primary)",
                                  }}
                                >
                                  {item.title || item.pack_id}
                                </div>
                                <div className="pack-key">{item.pack_key}</div>
                              </div>
                            </label>

                            <button
                              type="button"
                              className={`btn btn-sm ${
                                alreadySubscribed ? "btn-ghost" : "btn-cyan"
                              }`}
                              disabled={isRowBusy}
                              onClick={() =>
                                handleSubscribeCatalog(
                                  [item.pack_id],
                                  item.pack_id
                                )
                              }
                            >
                              {subscribingCatalogPackId === item.pack_id ? (
                                <RefreshCw size={13} className="spin" />
                              ) : alreadySubscribed ? (
                                <RefreshCw size={13} />
                              ) : (
                                <Plus size={13} />
                              )}
                              <span>
                                {subscribingCatalogPackId === item.pack_id
                                  ? "Syncing..."
                                  : alreadySubscribed
                                  ? "Re-Sync"
                                  : "Subscribe"}
                              </span>
                            </button>
                          </div>

                          <div className="pack-meta-row">
                            <span className="badge mono">
                              v{item.pack_version || "1.0.0"}
                            </span>
                            <span className="badge">
                              {item.card_count} card
                              {item.card_count === 1 ? "" : "s"}
                            </span>
                            {isPrivateArt ? (
                              <span className="badge badge-amber">
                                <Lock size={11} />
                                <span>Private Art Vault</span>
                              </span>
                            ) : (
                              <span className="badge badge-emerald">
                                <Globe size={11} />
                                <span>Public Art</span>
                              </span>
                            )}
                            {alreadySubscribed ? (
                              <span className="badge badge-cyan">
                                <CheckCircle2 size={11} />
                                <span>Installed</span>
                              </span>
                            ) : null}
                          </div>

                          {item.description ? (
                            <p
                              style={{
                                margin: 0,
                                fontSize: 12.5,
                                color: "var(--text-secondary)",
                              }}
                            >
                              {item.description}
                            </p>
                          ) : null}
                        </article>
                      );
                    })}
                  </div>
                )}
              </>
            ) : null}
          </aside>
        </div>
      ) : null}
    </div>
  );
}
