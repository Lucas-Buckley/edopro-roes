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
  KeyRound,
  Layers,
  Link2,
  Lock,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Settings,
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
  type P2PTunnelMode,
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
import { BrowserWorkerTransport } from "../api/workerTransport";
import type { ToastKind } from "../components/ToastBanner";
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

interface StoredWebSettings {
  edgeProxyUrl?: string;
  webRelayUrl?: string;
  officialArtCdnTemplate?: string;
}

const WEB_SETTINGS_STORAGE_KEY = "edopro_studio_web_settings_v1";

function loadStoredWebSettings(): StoredWebSettings {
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

function saveStoredWebSettings(patch: StoredWebSettings): void {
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

const POLICY_OPTIONS: Array<{ value: ConflictPolicy; label: string }> = [
  { value: "auto_remap", label: "Auto-Remap Custom Monster Types [Recommended]" },
  { value: "prefer_existing", label: "Prefer Existing" },
  { value: "prefer_incoming", label: "Prefer Incoming" },
  { value: "prompt", label: "Ask Every Time" },
];

function renderTofuBadge(sub: PackSubscription) {
  const status = (sub.tofu_status || "unsigned").toLowerCase();
  if (
    status === "verified" ||
    status === "pinned" ||
    status === "first_seen" ||
    status === "tofu_pinned_new"
  ) {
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
  if (status === "verified_renamed" || status === "verified_key_rotated") {
    return (
      <span
        className="badge badge-emerald"
        title={
          status === "verified_renamed"
            ? "Creator rename verified via signed anchor"
            : "Key rotation confirmed under verified creator anchor"
        }
      >
        <ShieldCheck size={12} />
        <span>
          {status === "verified_renamed" ? "Renamed & Verified" : "Key Rotated"}
        </span>
      </span>
    );
  }
  if (status === "native_git") {
    return (
      <span className="badge badge-emerald">
        <Shield size={12} />
        <span>Git Repo</span>
      </span>
    );
  }
  return (
    <span className="badge badge-amber" title="No Ed25519 pack signature">
      <ShieldAlert size={12} />
      <span>Unsigned</span>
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
  const [rollingBack, setRollingBack] = useState(false);
  const [updatingPolicy, setUpdatingPolicy] = useState(false);
  const [busyPackKey, setBusyPackKey] = useState<string | null>(null);

  const [previewData, setPreviewData] = useState<PackInfoResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewSearch, setPreviewSearch] = useState("");

  const [compatModalOpen, setCompatModalOpen] = useState(false);
  const [friendCompatInput, setFriendCompatInput] = useState("");
  const [copiedLocalHash, setCopiedLocalHash] = useState(false);

  const [rollbackModalOpen, setRollbackModalOpen] = useState(false);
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

  // Studio Settings card state
  const [settingsExpanded, setSettingsExpanded] = useState(false);
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);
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
  const [oauthClientIdDraft, setOauthClientIdDraft] = useState(
    status?.settings?.github_oauth_client_id || ""
  );
  const [appClientIdDraft, setAppClientIdDraft] = useState(
    status?.settings?.github_app_client_id || ""
  );
  const [p2pRelaysDraft, setP2pRelaysDraft] = useState(
    (status?.settings?.p2p_relay_urls || []).join(", ")
  );

  // Web Mode & Cross-Play Settings drafts
  const initialStoredWeb = useMemo(() => loadStoredWebSettings(), []);
  const [edgeProxyUrlDraft, setEdgeProxyUrlDraft] = useState(
    () =>
      status?.settings?.edgeProxyUrl ??
      initialStoredWeb.edgeProxyUrl ??
      workerTransport?.capabilities.defaultEdgeProxyUrl ??
      ""
  );
  const [webRelayUrlDraft, setWebRelayUrlDraft] = useState(
    () => status?.settings?.webRelayUrl ?? initialStoredWeb.webRelayUrl ?? ""
  );
  const [officialArtCdnDraft, setOfficialArtCdnDraft] = useState(
    () =>
      status?.settings?.officialArtCdnTemplate ??
      initialStoredWeb.officialArtCdnTemplate ??
      OFFICIAL_ART_CDN_TEMPLATE
  );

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
      setSettingsLoading(true);
      try {
        const res = await studioApi.getSettings();
        if (cancelled) return;
        if (res.settings.allow_vanilla_lan_override !== undefined) {
          // Loaded settings cleanly.
        }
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
        setOauthClientIdDraft(res.settings.github_oauth_client_id || "");
        setAppClientIdDraft(res.settings.github_app_client_id || "");
        setP2pRelaysDraft((res.settings.p2p_relay_urls || []).join(", "));
        setEdgeProxyUrlDraft(resolvedEdgeProxy);
        setWebRelayUrlDraft(resolvedWebRelay);
        setOfficialArtCdnDraft(resolvedArtTemplate);
        if (
          workerTransport &&
          (res.settings.edgeProxyUrl !== undefined ||
            stored.edgeProxyUrl !== undefined)
        ) {
          workerTransport.setEdgeProxyUrl(resolvedEdgeProxy);
        }
      } catch {
        // Fall back to status values if /api/settings is temporarily unreachable
      } finally {
        if (!cancelled) setSettingsLoading(false);
      }
    };
    loadSettings();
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
    if (webMode || !showMigrationPanel) return;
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
  }, [webMode, showMigrationPanel]);

  useEffect(() => {
    if (!status?.settings) return;
    setStudioSettings((prev) => ({
      ...prev,
      ...status.settings,
      conflict_policy: status.conflict_policy || status.settings!.conflict_policy,
      edgeProxyUrl:
        status.settings!.edgeProxyUrl ?? prev.edgeProxyUrl ?? edgeProxyUrlDraft,
      webRelayUrl:
        status.settings!.webRelayUrl ?? prev.webRelayUrl ?? webRelayUrlDraft,
      officialArtCdnTemplate:
        status.settings!.officialArtCdnTemplate ??
        prev.officialArtCdnTemplate ??
        officialArtCdnDraft,
    }));
    if (status.followed_creators) {
      setFollowedCreators(status.followed_creators);
    }
  }, [status, edgeProxyUrlDraft, webRelayUrlDraft, officialArtCdnDraft]);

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

  const handleUpdateSettings = async (
    patch: Partial<StudioSettings>,
    successTitle: string,
    successMsg?: string
  ) => {
    setSavingSettings(true);
    try {
      const res = await studioApi.updateSettings(patch);
      const nextWebSettings: StoredWebSettings = {
        edgeProxyUrl:
          patch.edgeProxyUrl ??
          res.settings.edgeProxyUrl ??
          edgeProxyUrlDraft,
        webRelayUrl:
          patch.webRelayUrl ?? res.settings.webRelayUrl ?? webRelayUrlDraft,
        officialArtCdnTemplate:
          patch.officialArtCdnTemplate ??
          res.settings.officialArtCdnTemplate ??
          officialArtCdnDraft,
      };
      if (
        patch.edgeProxyUrl !== undefined ||
        patch.webRelayUrl !== undefined ||
        patch.officialArtCdnTemplate !== undefined
      ) {
        saveStoredWebSettings(nextWebSettings);
      }
      if (patch.edgeProxyUrl !== undefined && workerTransport) {
        workerTransport.setEdgeProxyUrl(patch.edgeProxyUrl);
      }
      setStudioSettings({
        ...res.settings,
        ...nextWebSettings,
      });
      setFollowedCreators(res.followed_creators || {});
      setOauthClientIdDraft(res.settings.github_oauth_client_id || "");
      setAppClientIdDraft(res.settings.github_app_client_id || "");
      await onRefresh();
      notify("success", successTitle, successMsg);
    } catch (err) {
      notify(
        "error",
        "Settings update failed",
        err instanceof Error ? err.message : "Could not save Studio settings"
      );
    } finally {
      setSavingSettings(false);
    }
  };

  const handleEdgeProxyDraftChange = (value: string) => {
    setEdgeProxyUrlDraft(value);
    saveStoredWebSettings({ edgeProxyUrl: value.trim() });
    if (workerTransport) {
      workerTransport.setEdgeProxyUrl(value);
    }
  };

  const handleSaveWebSettings = async () => {
    const cleanedEdge = edgeProxyUrlDraft.trim().replace(/\/+$/, "");
    const cleanedRelay = webRelayUrlDraft.trim().replace(/\/+$/, "");
    const cleanedArt =
      officialArtCdnDraft.trim() || OFFICIAL_ART_CDN_TEMPLATE;
    setEdgeProxyUrlDraft(cleanedEdge);
    setWebRelayUrlDraft(cleanedRelay);
    setOfficialArtCdnDraft(cleanedArt);
    await handleUpdateSettings(
      {
        edgeProxyUrl: cleanedEdge,
        webRelayUrl: cleanedRelay,
        officialArtCdnTemplate: cleanedArt,
      },
      "Web Mode & Cross-Play settings saved",
      cleanedEdge
        ? `Edge proxy active: ${cleanedEdge}`
        : "Using direct browser requests / built-in defaults."
    );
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
          creator_id: creatorIdOverride.trim() || undefined,
          pack_id: packIdOverride.trim() || undefined,
          vault_invite: vaultInviteInput.trim() || undefined,
          pic_url: picUrlInput.trim() || undefined,
          policy: overridePolicy,
        };

    if (!req.source) {
      notify(
        "warning",
        "Enter a pack source",
        "Provide a GitHub handle, owner/repo, URL, or local pack folder."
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
      notify(
        failCount > 0 ? "warning" : "success",
        `Subscribed to ${res.pack_key || req.source}`,
        [
          `TOFU: ${res.tofu_status || "verified"}`,
          remapCount > 0 ? `${remapCount} ID(s) auto-remapped` : null,
          failCount > 0
            ? `${failCount} artwork file(s) failed (procedural fallback ready)`
            : null,
        ]
          .filter(Boolean)
          .join(" • ")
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
      notify(
        fails > 0 ? "warning" : "success",
        `Synced ${count} pack${count === 1 ? "" : "s"}`,
        [
          `Compat ${res.profile_compat_sha256.slice(0, 10)}`,
          substantive > 0 ? `${substantive} substantive art update(s)` : null,
          fails > 0 ? `${fails} art download failure(s)` : null,
        ]
          .filter(Boolean)
          .join(" • ")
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

  const handlePolicyChange = async (newPolicy: ConflictPolicy) => {
    setUpdatingPolicy(true);
    try {
      await studioApi.setConflictPolicy(newPolicy);
      setStudioSettings((prev) => ({ ...prev, conflict_policy: newPolicy }));
      await onRefresh();
      const label =
        POLICY_OPTIONS.find((p) => p.value === newPolicy)?.label || newPolicy;
      notify("info", "Conflict policy updated", label);
    } catch (err) {
      notify(
        "error",
        "Policy update failed",
        err instanceof Error ? err.message : "Could not save conflict policy"
      );
    } finally {
      setUpdatingPolicy(false);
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

  const handleConfirmRollback = async () => {
    setRollingBack(true);
    try {
      const res = await studioApi.rollbackAll();
      setRollbackModalOpen(false);
      await onRefresh();
      notify(
        "success",
        "Profile rolled back cleanly",
        `Removed ${res.removed_packs.length} managed pack(s)${
          res.restored_from_backup
            ? " and restored pre-Studio user_configs.json"
            : ""
        }.`
      );
    } catch (err) {
      notify(
        "error",
        "Rollback failed",
        err instanceof Error ? err.message : "Unable to roll back profile"
      );
    } finally {
      setRollingBack(false);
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
            Subscribe to creators by GitHub handle, repository, or local pack.
            Signatures, custom Monster Type remapping, and EDOPro profile sync are
            managed automatically.
          </p>
        </div>
        <div className="header-actions">
          {webMode ? (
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
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => setRollbackModalOpen(true)}
            disabled={rollingBack}
          >
            <RotateCcw size={15} />
            <span>Safe Rollback</span>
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
            <span>{showAdvanced ? "Hide Options" : "Advanced Options"}</span>
          </button>
        </div>

        <form onSubmit={(e) => handleSubscribe(e)}>
          <div className="inline-form">
            <div className="input-grow">
              <input
                type="text"
                className="input"
                value={sourceInput}
                onChange={(e) => setSourceInput(e.target.value)}
                placeholder="GitHub handle (Lucas-Buckley), owner/repo, release URL, or local path..."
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
              className="grid-2"
              style={{ marginTop: 12, paddingTop: 12, borderTop: "1px solid var(--border-subtle)" }}
            >
              <div className="field-group">
                <label className="field-label" htmlFor="sub-creator-id">
                  Creator ID Override (optional)
                </label>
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
                <label className="field-label" htmlFor="sub-pack-id">
                  Pack ID Override (optional)
                </label>
                <input
                  id="sub-pack-id"
                  type="text"
                  className="input"
                  value={packIdOverride}
                  onChange={(e) => setPackIdOverride(e.target.value)}
                  placeholder="e.g. roes"
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="sub-vault">
                  Private Art Vault Invite (optional)
                </label>
                <input
                  id="sub-vault"
                  type="text"
                  className="input mono"
                  value={vaultInviteInput}
                  onChange={(e) => setVaultInviteInput(e.target.value)}
                  placeholder="EDOPRO-VAULT-..."
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="sub-pic-url">
                  Custom Artwork Base URL (optional)
                </label>
                <input
                  id="sub-pic-url"
                  type="text"
                  className="input"
                  value={picUrlInput}
                  onChange={(e) => setPicUrlInput(e.target.value)}
                  placeholder="https://raw.githubusercontent.com/..."
                />
              </div>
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
              <strong>Creator Signing Key Rotated (Verified Anchor Match):</strong>{" "}
              <span>{rotationPrompt.message}</span>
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
              <span>Trust Rotated Key &amp; Retry</span>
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

      {/* Policy & Compat Hash Toolbar */}
      <div className="toolbar-strip">
        <div className="toolbar-group">
          <label
            htmlFor="conflict-policy-select"
            className="field-label"
            style={{ marginRight: 4 }}
          >
            Conflict Resolution:
          </label>
          <select
            id="conflict-policy-select"
            className="select"
            style={{ width: "auto", minWidth: 270 }}
            value={currentPolicy}
            disabled={updatingPolicy}
            onChange={(e) =>
              handlePolicyChange(e.target.value as ConflictPolicy)
            }
          >
            {POLICY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => handleCheckConflicts()}
          >
            <AlertTriangle size={14} />
            <span>Check Conflicts</span>
          </button>
        </div>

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
          <button
            type="button"
            className={`btn btn-sm ${settingsExpanded ? "btn-cyan" : "btn-ghost"}`}
            onClick={() => setSettingsExpanded((v) => !v)}
            aria-expanded={settingsExpanded}
          >
            <Settings size={14} />
            <span>Studio Settings</span>
            {settingsExpanded ? (
              <ChevronUp size={13} />
            ) : (
              <ChevronDown size={13} />
            )}
          </button>
        </div>
      </div>

      {/* Expandable Studio Settings Card */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div
          className="panel-header"
          style={{ marginBottom: settingsExpanded ? 14 : 0, cursor: "pointer" }}
          onClick={() => setSettingsExpanded((v) => !v)}
        >
          <h2 className="panel-title">
            <Settings size={16} color="var(--accent-cyan)" />
            <span>Studio Settings</span>
            {studioSettings.allow_vanilla_lan_override ? (
              <span className="badge badge-amber">LAN Override ON</span>
            ) : (
              <span className="badge badge-emerald">
                <ShieldCheck size={11} />
                <span>LAN Safeguard Active</span>
              </span>
            )}
          </h2>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={(e) => {
              e.stopPropagation();
              setSettingsExpanded((v) => !v);
            }}
          >
            <span>{settingsExpanded ? "Collapse" : "Configure"}</span>
            {settingsExpanded ? (
              <ChevronUp size={14} />
            ) : (
              <ChevronDown size={14} />
            )}
          </button>
        </div>

        {settingsExpanded ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="grid-2">
              {/* Conflict Policy */}
              <div className="field-group">
                <label className="field-label" htmlFor="settings-conflict-policy">
                  Conflict Policy
                </label>
                <select
                  id="settings-conflict-policy"
                  className="select"
                  value={currentPolicy}
                  disabled={savingSettings || updatingPolicy}
                  onChange={(e) =>
                    handleUpdateSettings(
                      { conflict_policy: e.target.value as ConflictPolicy },
                      "Conflict policy saved",
                      POLICY_OPTIONS.find((o) => o.value === e.target.value)
                        ?.label || e.target.value
                    )
                  }
                >
                  {POLICY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                  Controls how custom Monster Type bits, counters, and setcodes from
                  multiple creators are reconciled during sync.
                </span>
              </div>

              {/* LAN Vanilla Override Safeguard (Option 5A) */}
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
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <label className="checkbox-row" style={{ alignItems: "flex-start" }}>
                  <input
                    type="checkbox"
                    checked={Boolean(studioSettings.allow_vanilla_lan_override)}
                    disabled={savingSettings}
                    onChange={(e) =>
                      handleUpdateSettings(
                        { allow_vanilla_lan_override: e.target.checked },
                        e.target.checked
                          ? "LAN Vanilla Override enabled"
                          : "LAN Vanilla Safeguard restored",
                        e.target.checked
                          ? "Custom decks are now allowed in LAN rooms with vanilla clients."
                          : "Vanilla LAN rooms will guard against missing custom card files."
                      )
                    }
                    style={{ marginTop: 2 }}
                  />
                  <span style={{ fontSize: 12.5, lineHeight: 1.45 }}>
                    <strong style={{ color: "var(--text-primary)" }}>
                      Allow custom decks in LAN rooms with vanilla clients
                    </strong>{" "}
                    <span style={{ color: "var(--text-secondary)" }}>
                      (Advanced — off by default; keep off unless your friend
                      manually installed your card files)
                    </span>
                  </span>
                </label>
              </div>
            </div>

            {/* Optional GitHub Client IDs */}
            <div
              style={{
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: 10,
              }}
            >
              <div className="grid-2">
                <div className="field-group">
                  <label className="field-label" htmlFor="settings-oauth-client-id">
                    GitHub OAuth Client ID (optional)
                  </label>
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
                  <label className="field-label" htmlFor="settings-app-client-id">
                    GitHub App Client ID (optional, for per-repo scope)
                  </label>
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
                  Optional overrides saved locally in{" "}
                  <span className="mono">config/edopro_studio.json</span>.
                </span>
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  disabled={savingSettings || settingsLoading}
                  onClick={() =>
                    handleUpdateSettings(
                      {
                        github_oauth_client_id: oauthClientIdDraft.trim(),
                        github_app_client_id: appClientIdDraft.trim(),
                      },
                      "GitHub Client IDs saved"
                    )
                  }
                >
                  <Save size={13} />
                  <span>{savingSettings ? "Saving..." : "Save Client IDs"}</span>
                </button>
              </div>
            </div>

            {/* Built-in P2P Tunnel Settings */}
            <div
              style={{
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: 10,
              }}
            >
              <div className="grid-2">
                <div className="field-group">
                  <label className="field-label" htmlFor="settings-p2p-tunnel-mode">
                    Built-in P2P Tunnel Mode
                  </label>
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
                      Auto (Use P2P when router UPnP is unavailable)
                    </option>
                    <option value="always">
                      Always (Always embed P2P tunnel in invite codes)
                    </option>
                    <option value="off">
                      Off (UPnP, Tailscale, or LAN only)
                    </option>
                  </select>
                  <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    Direct QUIC hole-punching with encrypted relay fallback — no
                    account or port forwarding needed.
                  </span>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="settings-p2p-relay-urls">
                    Custom P2P Relay URLs (Optional)
                  </label>
                  <input
                    id="settings-p2p-relay-urls"
                    type="text"
                    className="input mono"
                    value={p2pRelaysDraft}
                    onChange={(e) => setP2pRelaysDraft(e.target.value)}
                    placeholder="https://relay.example.com (blank = n0 public relays)"
                  />
                  <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    Comma-separated URLs. Leave blank to use default free
                    multi-region public relays; custom URLs are shared inside
                    host invite codes.
                  </span>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end" }}>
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
                      "P2P relay settings saved"
                    )
                  }
                >
                  <Save size={13} />
                  <span>{savingSettings ? "Saving..." : "Save Relay Settings"}</span>
                </button>
              </div>
            </div>

            {/* Web Mode & Cross-Play Settings */}
            <div
              style={{
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: 10,
              }}
            >
              <div className="grid-2">
                <div className="field-group">
                  <label className="field-label" htmlFor="settings-edge-proxy-url">
                    Edge Proxy URL (Web Mode GitHub CORS Proxy)
                  </label>
                  <input
                    id="settings-edge-proxy-url"
                    type="text"
                    className="input mono"
                    value={edgeProxyUrlDraft}
                    onChange={(e) => handleEdgeProxyDraftChange(e.target.value)}
                    placeholder="https://proxy.example.com (for CORS-blocked GitHub OAuth/Releases)"
                  />
                  <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    Used in Browser Web Mode to proxy GitHub OAuth device flow
                    and release downloads.
                  </span>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="settings-web-relay-url">
                    Web Room Relay URL (Browser &lt;-&gt; Desktop Cross-Play)
                  </label>
                  <input
                    id="settings-web-relay-url"
                    type="text"
                    className="input mono"
                    value={webRelayUrlDraft}
                    onChange={(e) => setWebRelayUrlDraft(e.target.value)}
                    placeholder="wss://relay.example.com (blank = default relay)"
                  />
                  <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                    WebSocket room relay URL for Browser &lt;-&gt; Desktop
                    cross-play duels.
                  </span>
                </div>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="settings-official-art-cdn">
                  Official Card Art CDN Template
                </label>
                <input
                  id="settings-official-art-cdn"
                  type="text"
                  className="input mono"
                  value={officialArtCdnDraft}
                  onChange={(e) => setOfficialArtCdnDraft(e.target.value)}
                  placeholder={OFFICIAL_ART_CDN_TEMPLATE}
                />
                <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                  Template containing <span className="mono">{"{code}"}</span>{" "}
                  for official YGOPRODeck artwork previews in Web Mode.
                </span>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  disabled={savingSettings || settingsLoading}
                  onClick={() => void handleSaveWebSettings()}
                >
                  <Save size={13} />
                  <span>{savingSettings ? "Saving..." : "Save Web Settings"}</span>
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </section>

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
            {webMode && storageInfo ? (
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
                  Package your creator keys, workspaces, subscribed packs,
                  friends, decks, and replays into a portable{" "}
                  <span className="mono">.edopro-profile.zip</span> archive.
                </p>

                <div className="migration-checkbox-grid">
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={exportIncludeKeys}
                      onChange={(e) => setExportIncludeKeys(e.target.checked)}
                    />
                    <span style={{ fontSize: 12.5 }}>Include keys</span>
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
                  <label
                    className="field-label"
                    htmlFor="migration-export-passphrase"
                  >
                    Passphrase (optional, encrypts Creator Keypair)
                  </label>
                  <input
                    id="migration-export-passphrase"
                    type="password"
                    className="input"
                    value={exportPassphrase}
                    onChange={(e) => setExportPassphrase(e.target.value)}
                    placeholder="Optional passphrase to encrypt Ed25519 keys"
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

                  {directorySyncSupported ? (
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
                  Inspect a portable bundle before applying it as{" "}
                  <strong>Merge</strong> (recommended) or{" "}
                  <strong>Replace</strong>.
                </p>

                <div className="field-group">
                  <label className="field-label" htmlFor="migration-import-file">
                    Bundle Archive (.zip / .edopro-profile.zip)
                  </label>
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
                    <label
                      className="field-label"
                      htmlFor="migration-import-passphrase"
                    >
                      Passphrase (if keys are encrypted)
                    </label>
                    <input
                      id="migration-import-passphrase"
                      type="password"
                      className="input"
                      value={importPassphrase}
                      onChange={(e) => setImportPassphrase(e.target.value)}
                      placeholder="Optional decryption passphrase"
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
                      <strong>Manifest Summary</strong>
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
                      Creator ID:{" "}
                      <span className="mono">
                        {importPreview.creator_identity?.creator_id || "none"}
                      </span>{" "}
                      • Keys:{" "}
                      {importPreview.includes_keys
                        ? importPreview.keys_encrypted
                          ? importPreview.passphrase_valid
                            ? "Encrypted (passphrase unlocked)"
                            : "Encrypted (passphrase required)"
                          : `Included (${importPreview.key_creator_ids.join(", ") || "unencrypted"})`
                        : "Not included"}
                    </div>
                  </div>
                ) : null}

                <div className="grid-2" style={{ gap: 10 }}>
                  <div className="field-group">
                    <label
                      className="field-label"
                      htmlFor="migration-import-mode"
                    >
                      Import Mode
                    </label>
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
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={overwriteExistingKeys}
                        onChange={(e) =>
                          setOverwriteExistingKeys(e.target.checked)
                        }
                      />
                      <span style={{ fontSize: 12 }}>
                        Overwrite existing keys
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

            {/* Live Desktop Companion Sync */}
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
                      <label
                        className="field-label"
                        htmlFor="companion-port-input"
                      >
                        Desktop Companion Port or Localhost URL
                      </label>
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
                      <label
                        className="field-label"
                        htmlFor="companion-code-input"
                      >
                        6-Digit Pairing Code (from Desktop App)
                      </label>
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
                    {renderTofuBadge(sub)}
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
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    disabled={isBusy}
                    onClick={() => handleCheckConflicts(sub.pack_key)}
                  >
                    <AlertTriangle size={13} />
                    <span>Conflicts</span>
                  </button>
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
                    {previewData.pack_key} • Compat{" "}
                    {previewData.subscription?.compat_sha256?.slice(0, 12) ||
                      "—"}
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

                <div style={{ position: "relative", marginBottom: 14 }}>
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
                    type="text"
                    className="input"
                    style={{ paddingLeft: 34 }}
                    value={previewSearch}
                    onChange={(e) => setPreviewSearch(e.target.value)}
                    placeholder="Filter cards by name, passcode, or effect text..."
                  />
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
                          officialArtCdnTemplate={officialArtCdnDraft}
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

      {/* Profile Compat Hash Copy / Compare Modal */}
      {compatModalOpen ? (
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
              <label className="field-label" htmlFor="friend-compat-input">
                Paste Friend&apos;s Compat Hash to Compare
              </label>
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
                      (custom Monster Type bits, system IDs, setcodes, or counters).
                    </div>
                  </div>
                ) : null}
                {[
                  ...(conflictModal.report.fatal_conflicts || []),
                  ...(conflictModal.report.remappable_conflicts || []),
                ].map((c, idx) => (
                  <div key={idx} className="list-row">
                    <div>
                      <span className="badge badge-amber mono">{c.kind}</span>{" "}
                      <span className="mono" style={{ fontSize: 12 }}>
                        {String(c.value)}
                      </span>
                      {c.with_pack ? (
                        <span style={{ color: "var(--text-secondary)", fontSize: 12 }}>
                          {" "}
                          conflicts with <span className="mono">{c.with_pack}</span>
                        </span>
                      ) : null}
                      {c.reason ? (
                        <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 3 }}>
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
                This removes all Studio-managed packs from this profile,
                restores your pre-Studio{" "}
                <span className="mono">user_configs.json</span> backup (if
                present), and leaves official EDOPro files untouched.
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
                onClick={handleConfirmRollback}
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
                        catalogData.fallback_single_pack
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
