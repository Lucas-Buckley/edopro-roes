import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ArrowUpCircle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  ExternalLink,
  FlaskConical,
  Github,
  Globe,
  KeyRound,
  Lock,
  LogOut,
  RefreshCw,
  Rocket,
  Shield,
  ShieldCheck,
  Terminal,
  XCircle,
} from "lucide-react";
import {
  getStudioCapabilities,
  getStudioTransport,
  isWebMode,
  studioApi,
  type CardRecord,
  type DependencyUpdateItem,
  type PublishAuthStatus,
} from "../../api/client";
import { FieldLabel } from "../../components/FieldLabel";
import { useDebugMode } from "../../context/DebugModeContext";

export interface CardVerifyResult {
  passcode: number;
  name?: string;
  ok: boolean;
  engine_tested: boolean;
  errors: string[];
  warnings: string[];
  trace_events: number;
}

export interface PublishPanelProps {
  packKey: string;
  creatorId: string;
  packId: string;
  packVersion: string;
  sourceUrl?: string;
  creatorAnchor?: string;
  identityLocked?: boolean;
  movedTo?: string;
  defaultArtPrivacy?: string;
  cards: CardRecord[];
  artSubstantive: boolean;
  artChangeNote: string;
  verifyResults: Record<number, CardVerifyResult>;
  onVerifyResultsUpdate: (
    next: Record<number, CardVerifyResult>
  ) => void;
  onPackUpdated?: (nextPackKey?: string) => void;
  onToast: (kind: "success" | "error" | "info", msg: string) => void;
}

interface DeviceFlowState {
  auth_mode: "oauth_app" | "github_app";
  client_id: string;
  device_code: string;
  user_code: string;
  verification_uri: string;
  verification_uri_complete?: string;
  expires_in: number;
  interval: number;
  statusText: string;
}

function formatAuthModeLabel(mode?: string | null): string {
  switch (mode) {
    case "oauth_app":
      return "OAuth App";
    case "github_app":
      return "GitHub App (Per-Repo)";
    case "pat":
      return "Personal Access Token";
    case "gh_cli":
      return "gh CLI";
    default:
      return "GitHub";
  }
}

function parseRepoFromSourceUrl(sourceUrl?: string): {
  owner?: string;
  repo?: string;
} {
  if (!sourceUrl) return {};
  const m = sourceUrl.match(/github\.com[/:]([^/]+)\/([^/.#?]+)/i);
  if (!m) return {};
  return { owner: m[1], repo: m[2] };
}

export function PublishPanel({
  packKey,
  creatorId,
  packId,
  packVersion,
  sourceUrl,
  creatorAnchor,
  identityLocked,
  movedTo,
  defaultArtPrivacy,
  cards,
  artSubstantive,
  artChangeNote,
  verifyResults,
  onVerifyResultsUpdate,
  onPackUpdated,
  onToast,
}: PublishPanelProps) {
  const { debugMode } = useDebugMode();
  // 1. Verify state
  const [verifyingAll, setVerifyingAll] = useState(false);

  // 2. Local EDOPro Refresh state
  const [refreshingLocal, setRefreshingLocal] = useState(false);
  const [localRefreshResult, setLocalRefreshResult] = useState<{
    cdb_sha256?: string;
    card_count?: number;
    public_key?: string;
    profile_compat_sha256?: string;
  } | null>(null);

  // 3. GitHub Auth state
  const [authStatus, setAuthStatus] = useState<PublishAuthStatus | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(false);
  const [selectedAuthMode, setSelectedAuthMode] = useState<
    "oauth_app" | "github_app"
  >("oauth_app");
  const [githubAppClientIdInput, setGithubAppClientIdInput] = useState("");
  const [startingDeviceFlow, setStartingDeviceFlow] = useState(false);
  const [deviceFlow, setDeviceFlow] = useState<DeviceFlowState | null>(null);
  const [copiedUserCode, setCopiedUserCode] = useState(false);
  const [showPatSection, setShowPatSection] = useState(false);
  const [patInput, setPatInput] = useState("");
  const [savingPat, setSavingPat] = useState(false);
  const pollTimerRef = useRef<number | null>(null);

  // 3b. Pinned Dependency Updates state
  const [depUpdates, setDepUpdates] = useState<DependencyUpdateItem[]>([]);
  const [dismissedDepKeys, setDismissedDepKeys] = useState<string[]>([]);
  const [upgradingDepKey, setUpgradingDepKey] = useState<string | null>(null);
  const [upgradedNotice, setUpgradedNotice] = useState<string | null>(null);

  // 4. Privacy & Release Settings
  const parsedRepo = useMemo(
    () => parseRepoFromSourceUrl(sourceUrl),
    [sourceUrl]
  );
  const [artPrivacy, setArtPrivacy] = useState<"public" | "private_vault">(
    defaultArtPrivacy === "private_vault" ? "private_vault" : "public"
  );
  const [ownerInput, setOwnerInput] = useState(parsedRepo.owner || "");
  const [repoNameInput, setRepoNameInput] = useState(
    parsedRepo.repo || "edopro-custom-packs"
  );
  const [versionInput, setVersionInput] = useState(packVersion || "1.0.0");
  const [tagInput, setTagInput] = useState(`v${packVersion || "1.0.0"}`);
  const [vaultRepoInput, setVaultRepoInput] = useState(
    `${packId || "custom"}-art-vault`
  );
  const [vaultReadToken, setVaultReadToken] = useState("");
  const [dryRun, setDryRun] = useState(false);

  const [generatingInvite, setGeneratingInvite] = useState(false);
  const [inviteCode, setInviteCode] = useState("");
  const [copiedInvite, setCopiedInvite] = useState(false);

  const [publishing, setPublishing] = useState(false);
  const [publishResult, setPublishResult] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [copiedSubscribeUrl, setCopiedSubscribeUrl] = useState(false);

  // 5. Verified identity, migration redirect (moved_to), & signing key backup
  const [movedToInput, setMovedToInput] = useState(movedTo || "");
  const [savingMovedTo, setSavingMovedTo] = useState(false);
  const [exportedKeyJson, setExportedKeyJson] = useState("");
  const [importKeyJson, setImportKeyJson] = useState("");
  const [managingKey, setManagingKey] = useState(false);
  const [showMigrationAndKeys, setShowMigrationAndKeys] = useState(false);

  // 6. Web Mode CORS Edge Proxy, session-only token notice, & .edopro-profile.zip backup
  const webMode = isWebMode();
  const [edgeProxyUrl, setEdgeProxyUrl] = useState<string>(
    () => getStudioCapabilities().defaultEdgeProxyUrl || ""
  );
  const [showEdgeProxyConfig, setShowEdgeProxyConfig] = useState(false);
  const [edgeProxyDraft, setEdgeProxyDraft] = useState("");
  const [savingEdgeProxy, setSavingEdgeProxy] = useState(false);
  const [downloadingBundle, setDownloadingBundle] = useState(false);
  const keyBackupSectionRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setMovedToInput(movedTo || "");
  }, [movedTo]);

  useEffect(() => {
    setVersionInput(packVersion || "1.0.0");
    setTagInput(`v${packVersion || "1.0.0"}`);
  }, [packVersion]);

  useEffect(() => {
    setVaultRepoInput(`${packId || "custom"}-art-vault`);
    if (parsedRepo.owner && !ownerInput) {
      setOwnerInput(parsedRepo.owner);
    }
    if (parsedRepo.repo) {
      setRepoNameInput(parsedRepo.repo);
    }
  }, [packId, parsedRepo, ownerInput]);

  useEffect(() => {
    setArtPrivacy(
      defaultArtPrivacy === "private_vault" ? "private_vault" : "public"
    );
  }, [defaultArtPrivacy]);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const refreshAuthStatus = useCallback(async () => {
    setCheckingAuth(true);
    try {
      const res = await studioApi.getPublishAuth(true);
      setAuthStatus(res);
      if (res.authenticated && res.user?.login && !ownerInput) {
        setOwnerInput(res.user.login);
      }
    } catch {
      // Ignore silent startup auth check failures
    } finally {
      setCheckingAuth(false);
    }
  }, [ownerInput]);

  useEffect(() => {
    refreshAuthStatus();
    return () => {
      clearPollTimer();
    };
  }, [refreshAuthStatus, clearPollTimer]);

  useEffect(() => {
    if (!webMode) return;
    let cancelled = false;
    studioApi
      .getSettings()
      .then((res) => {
        if (cancelled) return;
        const configured = (
          res.settings?.edgeProxyUrl ??
          getStudioCapabilities().defaultEdgeProxyUrl ??
          ""
        )
          .trim()
          .replace(/\/+$/, "");
        setEdgeProxyUrl(configured);
        setEdgeProxyDraft(configured);
      })
      .catch(() => {
        // Ignore non-fatal settings lookup failure
      });
    return () => {
      cancelled = true;
    };
  }, [webMode]);

  const checkPinnedDepUpdates = useCallback(async () => {
    if (!creatorId || !packId) {
      setDepUpdates([]);
      return;
    }
    try {
      const res = await studioApi.getDependencyUpdates(creatorId, packId);
      setDepUpdates(Array.isArray(res.updates) ? res.updates : []);
    } catch {
      // Non-blocking: ignore offline/unconfigured upstream check errors
      setDepUpdates([]);
    }
  }, [creatorId, packId]);

  useEffect(() => {
    setUpgradedNotice(null);
    checkPinnedDepUpdates();
  }, [checkPinnedDepUpdates]);

  const depNoticeKey = (dep: DependencyUpdateItem) =>
    `${dep.pack_key}:${dep.block_id}:${dep.latest_version}`;

  const visibleDepUpdates = useMemo(
    () => depUpdates.filter((d) => !dismissedDepKeys.includes(depNoticeKey(d))),
    [depUpdates, dismissedDepKeys]
  );

  const handleKeepCurrentPin = (dep: DependencyUpdateItem) => {
    const k = depNoticeKey(dep);
    setDismissedDepKeys((prev) => (prev.includes(k) ? prev : [...prev, k]));
  };

  const handleUpgradeDependencyPin = async (dep: DependencyUpdateItem) => {
    const k = depNoticeKey(dep);
    setUpgradingDepKey(k);
    try {
      const res = await studioApi.upgradeDependencyPin(
        creatorId,
        packId,
        dep.pack_key,
        dep.block_id
      );
      setDepUpdates((prev) =>
        prev.filter(
          (item) =>
            !(
              item.pack_key === dep.pack_key &&
              item.block_id === dep.block_id
            )
        )
      );
      setUpgradedNotice(
        `Upgraded ${dep.pack_key}:${dep.block_id} from v${res.previous_version || dep.pinned_version} to v${res.pinned_version}. Click "Verify All" below to test your cards in the ocgcore engine.`
      );
      onToast(
        "success",
        `Upgraded ${dep.block_id} to v${res.pinned_version}. Click Verify All to test in the duel engine!`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error
          ? err.message
          : "Failed to upgrade pinned dependency"
      );
    } finally {
      setUpgradingDepKey(null);
    }
  };

  const copyText = async (
    text: string,
    onFlag: (val: boolean) => void,
    label: string
  ) => {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      onFlag(true);
      window.setTimeout(() => onFlag(false), 1800);
      onToast("info", `Copied ${label} to clipboard.`);
    } catch {
      onToast("error", "Clipboard access unavailable in this context.");
    }
  };

  // --- 1. Verify Pack Cards ---
  const handleVerifyAll = async () => {
    if (cards.length === 0) {
      onToast("info", "Add at least one card to the pack before verifying.");
      return;
    }
    setVerifyingAll(true);
    const results: Record<number, CardVerifyResult> = { ...verifyResults };
    let passed = 0;
    let failed = 0;
    try {
      for (const card of cards) {
        try {
          const res = await studioApi.verifyCard({
            pack: packKey,
            passcode: card.passcode,
          });
          const ok = Boolean(res.ok);
          const item: CardVerifyResult = {
            passcode: card.passcode,
            name: card.name,
            ok,
            engine_tested: Boolean(res.engine_tested),
            errors: Array.isArray(res.errors)
              ? res.errors.map(String)
              : [],
            warnings: Array.isArray(res.warnings)
              ? res.warnings.map(String)
              : [],
            trace_events:
              typeof res.trace_events === "number" ? res.trace_events : 0,
          };
          results[card.passcode] = item;
          if (ok) passed += 1;
          else failed += 1;
        } catch (err) {
          results[card.passcode] = {
            passcode: card.passcode,
            name: card.name,
            ok: false,
            engine_tested: false,
            errors: [
              err instanceof Error ? err.message : "Verification request failed",
            ],
            warnings: [],
            trace_events: 0,
          };
          failed += 1;
        }
      }
      onVerifyResultsUpdate(results);
      if (failed === 0) {
        onToast(
          "success",
          debugMode
            ? `Verified all ${passed} card(s) cleanly in ocgcore.`
            : `Verified all ${passed} card(s) cleanly.`
        );
      } else {
        onToast(
          "error",
          `Verification finished: ${passed} passed, ${failed} failed.`
        );
      }
    } finally {
      setVerifyingAll(false);
    }
  };

  // --- 2. Refresh Local EDOPro Client ---
  const handleRefreshLocal = async () => {
    setRefreshingLocal(true);
    try {
      const res = await studioApi.refreshWorkspace(packKey);
      const build = (res.build ?? {}) as Record<string, unknown>;
      const sync = (res.sync ?? {}) as Record<string, unknown>;
      setLocalRefreshResult({
        cdb_sha256:
          typeof build.cdb_sha256 === "string" ? build.cdb_sha256 : undefined,
        card_count:
          typeof build.card_count === "number" ? build.card_count : undefined,
        public_key:
          typeof build.public_key === "string" ? build.public_key : undefined,
        profile_compat_sha256:
          typeof sync.profile_compat_sha256 === "string"
            ? sync.profile_compat_sha256
            : undefined,
      });
      onToast(
        "success",
        webMode
          ? debugMode
            ? `Rebuilt CDB/strings/lflists and synced ${packKey} into browser playtest storage!`
            : `Synced ${packKey} into your browser playtest profile!`
          : debugMode
          ? `Rebuilt CDB/strings/lflists and synced ${packKey} into local EDOPro!`
          : `Synced ${packKey} into your local EDOPro app!`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error
          ? err.message
          : "Failed to refresh local EDOPro client"
      );
    } finally {
      setRefreshingLocal(false);
    }
  };

  // --- 3. GitHub Device Flow & PAT ---
  const schedulePoll = useCallback(
    (flow: DeviceFlowState, delaySeconds: number) => {
      clearPollTimer();
      pollTimerRef.current = window.setTimeout(async () => {
        try {
          const pollRes = await studioApi.publishAuthPoll({
            device_code: flow.device_code,
            client_id: flow.client_id,
            auth_mode: flow.auth_mode,
          });
          const st = String(pollRes.status || "");
          if (st === "authorized") {
            setDeviceFlow(null);
            await refreshAuthStatus();
            const userObj = pollRes.user as { login?: string } | undefined;
            if (userObj?.login && !ownerInput) {
              setOwnerInput(userObj.login);
            }
            onToast(
              "success",
              `Signed in to GitHub (${formatAuthModeLabel(flow.auth_mode)})${
                userObj?.login ? ` as @${userObj.login}` : ""
              }!`
            );
            return;
          }
          if (st === "expired" || st === "error") {
            setDeviceFlow((prev) =>
              prev
                ? {
                    ...prev,
                    statusText:
                      String(
                        pollRes.error_description ||
                          pollRes.error ||
                          "Authorization expired or failed."
                      ),
                  }
                : null
            );
            onToast(
              "error",
              `GitHub sign-in stopped: ${String(
                pollRes.error_description || pollRes.error || st
              )}`
            );
            return;
          }
          const nextInterval =
            typeof pollRes.interval === "number"
              ? pollRes.interval
              : pollRes.slow_down
              ? delaySeconds + 5
              : delaySeconds;
          setDeviceFlow((prev) =>
            prev
              ? {
                  ...prev,
                  interval: nextInterval,
                  statusText: "Waiting for browser authorization...",
                }
              : null
          );
          schedulePoll(flow, nextInterval);
        } catch (err) {
          onToast(
            "error",
            err instanceof Error ? err.message : "Device flow polling error"
          );
        }
      }, Math.max(2, delaySeconds) * 1000);
    },
    [clearPollTimer, onToast, ownerInput, refreshAuthStatus]
  );

  const handleStartGithubAuth = async (
    modeOverride?: "oauth_app" | "github_app"
  ) => {
    const mode = modeOverride ?? selectedAuthMode;
    setSelectedAuthMode(mode);
    setStartingDeviceFlow(true);
    clearPollTimer();
    try {
      const explicitClientId =
        mode === "github_app" && githubAppClientIdInput.trim()
          ? githubAppClientIdInput.trim()
          : undefined;
      const res = await studioApi.publishAuthStart({
        auth_mode: mode,
        client_id: explicitClientId,
        scopes: mode === "oauth_app" ? "repo" : undefined,
      });
      const flow: DeviceFlowState = {
        auth_mode: mode,
        client_id: String(res.client_id || explicitClientId || ""),
        device_code: String(res.device_code || ""),
        user_code: String(res.user_code || ""),
        verification_uri: String(
          res.verification_uri || "https://github.com/login/device"
        ),
        verification_uri_complete:
          typeof res.verification_uri_complete === "string"
            ? res.verification_uri_complete
            : undefined,
        expires_in: Number(res.expires_in || 900),
        interval: Number(res.interval || 5),
        statusText: "Enter the code on GitHub — polling automatically...",
      };
      setDeviceFlow(flow);
      schedulePoll(flow, flow.interval);
      onToast(
        "info",
        `${formatAuthModeLabel(mode)} Device Code ready: ${flow.user_code}`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error
          ? err.message
          : "Failed to start GitHub Device Flow"
      );
    } finally {
      setStartingDeviceFlow(false);
    }
  };

  const handleSavePat = async (e: React.FormEvent) => {
    e.preventDefault();
    const tok = patInput.trim();
    if (!tok) {
      onToast("error", "Paste a GitHub Personal Access Token first.");
      return;
    }
    setSavingPat(true);
    try {
      const res = await studioApi.publishPat(tok, { validate: true });
      setPatInput("");
      setShowPatSection(false);
      await refreshAuthStatus();
      if (res.user?.login && !ownerInput) {
        setOwnerInput(res.user.login);
      }
      onToast(
        "success",
        `Saved validated GitHub PAT${
          res.user?.login ? ` for @${res.user.login}` : ""
        }.`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "GitHub PAT validation failed"
      );
    } finally {
      setSavingPat(false);
    }
  };

  const handleCancelDeviceFlow = () => {
    clearPollTimer();
    setDeviceFlow(null);
  };

  const handleLogout = async () => {
    try {
      await studioApi.publishAuthLogout();
      await refreshAuthStatus();
      onToast(
        "info",
        webMode
          ? "Signed out and cleared session-only GitHub token."
          : "Cleared stored Studio GitHub credentials."
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to sign out"
      );
    }
  };

  const handleSaveEdgeProxy = async (e: React.FormEvent) => {
    e.preventDefault();
    const normalized = edgeProxyDraft.trim().replace(/\/+$/, "");
    setSavingEdgeProxy(true);
    try {
      const res = await studioApi.updateSettings({ edgeProxyUrl: normalized });
      const nextUrl = (res.settings?.edgeProxyUrl ?? normalized)
        .trim()
        .replace(/\/+$/, "");
      setEdgeProxyUrl(nextUrl);
      const transport = getStudioTransport() as {
        setEdgeProxyUrl?: (url: string) => void;
      };
      transport.setEdgeProxyUrl?.(nextUrl);
      setShowEdgeProxyConfig(false);
      onToast(
        "success",
        nextUrl
          ? `Saved CORS Edge Proxy URL: ${nextUrl}`
          : "Cleared CORS Edge Proxy URL."
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to save Edge Proxy URL"
      );
    } finally {
      setSavingEdgeProxy(false);
    }
  };

  const handleDownloadProfileBackup = async () => {
    setDownloadingBundle(true);
    try {
      const res = await studioApi.exportProfileBundle({
        include_keys: true,
        include_workspaces: true,
        include_decks: true,
        include_replays: true,
      });
      if (!res.bundle_b64) {
        throw new Error("Profile bundle export did not return ZIP bytes.");
      }
      const raw = atob(res.bundle_b64);
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i += 1) {
        bytes[i] = raw.charCodeAt(i);
      }
      const blob = new Blob([bytes], { type: "application/zip" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = res.filename || "edopro-studio.edopro-profile.zip";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      onToast(
        "success",
        `Downloaded ${link.download} (${(res.size_bytes / 1024).toFixed(1)} KiB) with your Ed25519 signing keys!`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error
          ? err.message
          : "Failed to export .edopro-profile.zip backup"
      );
    } finally {
      setDownloadingBundle(false);
    }
  };

  const handleOpenKeyExportBackup = async () => {
    setShowMigrationAndKeys(true);
    setManagingKey(true);
    try {
      const res = await studioApi.exportCreatorKey(creatorId);
      setExportedKeyJson(JSON.stringify(res.keypair, null, 2));
      onToast("success", `Loaded Ed25519 key backup for ${creatorId}.`);
      window.setTimeout(() => {
        keyBackupSectionRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "nearest",
        });
      }, 60);
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to export signing key"
      );
    } finally {
      setManagingKey(false);
    }
  };

  // --- 4. Generate Vault Invite ---
  const handleGenerateVaultInvite = async () => {
    const owner =
      ownerInput.trim() || authStatus?.user?.login || creatorId.trim();
    const vrepo = vaultRepoInput.trim() || `${packId}-art-vault`;
    if (!owner) {
      onToast("error", "Enter your GitHub Owner / Username first.");
      return;
    }
    setGeneratingInvite(true);
    try {
      const res = await studioApi.publishVaultInvite({
        owner,
        vault_repo: vrepo,
        pack_key: packKey,
        read_token: vaultReadToken.trim() || undefined,
      });
      setInviteCode(res.invite_code);
      await copyText(res.invite_code, setCopiedInvite, "Friend Art Invite Code");
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to create vault invite"
      );
    } finally {
      setGeneratingInvite(false);
    }
  };

  // --- 5. Publish Release ---
  const handlePublishRelease = async () => {
    const effOwner = ownerInput.trim() || authStatus?.user?.login || undefined;
    const effRepo = repoNameInput.trim() || "edopro-custom-packs";
    const effVersion = versionInput.trim() || "1.0.0";
    const effTag = tagInput.trim() || `v${effVersion}`;
    const effDryRun = debugMode ? dryRun : false;

    setPublishing(true);
    try {
      const res = await studioApi.publishRelease({
        pack: packKey,
        owner: effOwner,
        repo_name: effRepo,
        tag: effTag,
        pack_version: effVersion,
        art_privacy: artPrivacy,
        vault_repo:
          artPrivacy === "private_vault"
            ? vaultRepoInput.trim() || `${packId}-art-vault`
            : undefined,
        dry_run: effDryRun,
      });
      setPublishResult(res);
      if (typeof res.vault_invite === "string" && res.vault_invite) {
        setInviteCode(res.vault_invite);
      }
      const nextKey =
        typeof res.pack_key === "string" ? res.pack_key : packKey;
      if (onPackUpdated) {
        onPackUpdated(nextKey);
      }
      onToast(
        "success",
        effDryRun
          ? "Dry-run bundle built & signed successfully!"
          : `Published ${nextKey} ${effTag} to GitHub Releases!`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to publish pack release"
      );
    } finally {
      setPublishing(false);
    }
  };

  const verifyList = useMemo(
    () =>
      cards.map((c) => ({
        card: c,
        result: verifyResults[c.passcode],
      })),
    [cards, verifyResults]
  );

  const releaseObj = (publishResult?.release ?? null) as Record<
    string,
    unknown
  > | null;
  const subscribeLink =
    (typeof releaseObj?.pack_json_url === "string" &&
      releaseObj.pack_json_url) ||
    (ownerInput.trim() && repoNameInput.trim()
      ? `https://github.com/${ownerInput.trim()}/${repoNameInput.trim()}/releases/latest/download/pack.json`
      : "");

  const oauthMethod = authStatus?.modes?.oauth_app;
  const githubAppMethod = authStatus?.modes?.github_app;
  const ghCliMethod = authStatus?.modes?.gh_cli;
  const activeAuthMode = authStatus?.active_auth?.auth_mode || null;
  const grantedRepos = authStatus?.active_auth?.granted_repos || null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Non-Intrusive Pinned Dependency Update Banner */}
      {upgradedNotice ? (
        <div className="callout callout-emerald" style={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
            <CheckCircle2 size={16} style={{ flexShrink: 0 }} />
            <span>{upgradedNotice}</span>
          </div>
          <button
            type="button"
            className="btn btn-cyan btn-sm"
            disabled={verifyingAll || cards.length === 0}
            onClick={handleVerifyAll}
          >
            <FlaskConical size={13} />
            <span>Verify in Engine</span>
          </button>
        </div>
      ) : null}

      {visibleDepUpdates.length > 0 ? (
        <section
          className="panel"
          style={{
            borderColor: "var(--accent-amber-border)",
            background: "rgba(245, 158, 11, 0.06)",
          }}
          aria-label="Pinned Dependency Updates"
        >
          <div className="panel-header" style={{ marginBottom: 10 }}>
            <h3 className="panel-title">
              <ArrowUpCircle size={16} color="var(--accent-amber)" />
              <span>
                Pinned Dependency Update{visibleDepUpdates.length === 1 ? "" : "s"} Available (
                {visibleDepUpdates.length})
              </span>
            </h3>
            <span className="badge badge-amber">Manual Upgrade Only</span>
          </div>

          <div className="list-stack" style={{ gap: 10 }}>
            {visibleDepUpdates.map((dep) => {
              const k = depNoticeKey(dep);
              const isUpgrading = upgradingDepKey === k;
              return (
                <div
                  key={k}
                  style={{
                    padding: 12,
                    borderRadius: "var(--radius-sm)",
                    background: "var(--bg-panel)",
                    border: "1px solid var(--border-subtle)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                    }}
                  >
                    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
                      <span className="mono" style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                        {dep.pack_key}
                      </span>
                      <span className="badge mono">{dep.block_id}</span>
                      <span className="badge badge-amber mono" style={{ gap: 4 }}>
                        <span>v{dep.pinned_version}</span>
                        <ArrowRight size={11} />
                        <span>v{dep.latest_version}</span>
                      </span>
                      {dep.breaking_hint ? (
                        <span className="badge badge-rose">
                          <AlertTriangle size={11} />
                          <span>{dep.breaking_hint}</span>
                        </span>
                      ) : null}
                    </div>

                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={Boolean(upgradingDepKey)}
                        onClick={() => handleUpgradeDependencyPin(dep)}
                      >
                        {isUpgrading ? (
                          <RefreshCw size={13} className="spin" />
                        ) : (
                          <ArrowUpCircle size={13} />
                        )}
                        <span>
                          {isUpgrading
                            ? "Upgrading Pin..."
                            : "Upgrade Pin to Latest & Test"}
                        </span>
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={isUpgrading}
                        onClick={() => handleKeepCurrentPin(dep)}
                      >
                        Keep Current Pin
                      </button>
                    </div>
                  </div>

                  {dep.release_notes ? (
                    <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      {dep.release_notes}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Top Grid: Verify & Local Refresh */}
      <div className="grid-2">
        {/* 1. Verify Pack Cards */}
        <section className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              <FlaskConical size={16} color="var(--accent-cyan)" />
              <span>
                {debugMode ? "Test Pack & Cards (ocgcore)" : "Test Pack & Cards"}
              </span>
            </h3>
            <button
              type="button"
              className="btn btn-cyan btn-sm"
              disabled={verifyingAll || cards.length === 0}
              onClick={handleVerifyAll}
            >
              {verifyingAll ? (
                <RefreshCw size={13} className="spin" />
              ) : (
                <FlaskConical size={13} />
              )}
              <span>
                {verifyingAll
                  ? "Verifying..."
                  : `Verify All (${cards.length})`}
              </span>
            </button>
          </div>

          <p style={{ marginTop: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
            {debugMode ? (
              <>
                Compiles temporary CDB/scripts and runs each card inside the
                headless <span className="mono">ygopro-core</span> duel engine
                to catch Lua syntax or registration errors before sharing.
              </>
            ) : (
              "Checks every card's metadata and effect script before publishing so you can catch issues early."
            )}
          </p>

          {cards.length === 0 ? (
            <div className="callout">No cards in this pack yet.</div>
          ) : (
            <div style={{ maxHeight: 250, overflowY: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    {debugMode ? <th>Passcode</th> : null}
                    <th>Card</th>
                    <th>Status</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {verifyList.map(({ card, result }) => (
                    <tr key={card.passcode}>
                      {debugMode ? (
                        <td className="mono" style={{ fontSize: 11.5 }}>
                          {card.passcode}
                        </td>
                      ) : null}
                      <td style={{ fontWeight: 500 }}>{card.name}</td>
                      <td>
                        {!result ? (
                          <span className="badge">Not Run</span>
                        ) : result.ok ? (
                          <span className="badge badge-emerald">
                            <CheckCircle2 size={11} />
                            <span>
                              {debugMode
                                ? result.engine_tested
                                  ? "Engine Pass"
                                  : "Syntax Pass"
                                : "Verified"}
                            </span>
                          </span>
                        ) : (
                          <span className="badge badge-rose">
                            <XCircle size={11} />
                            <span>{debugMode ? "Failed" : "Check Failed"}</span>
                          </span>
                        )}
                      </td>
                      <td style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                        {result?.errors.length ? (
                          <span style={{ color: "var(--accent-rose)" }}>
                            {result.errors[0]}
                          </span>
                        ) : result?.warnings.length ? (
                          <span style={{ color: "var(--accent-amber)" }}>
                            {result.warnings[0]}
                          </span>
                        ) : result ? (
                          debugMode ? (
                            <span>{result.trace_events} trace events</span>
                          ) : (
                            <span>Passed</span>
                          )
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* 2. Refresh Playtest Profile / Local EDOPro Client */}
        <section className="panel" style={{ marginTop: 0 }}>
          <div className="panel-header">
            <h3 className="panel-title">
              <RefreshCw size={16} color="var(--accent-emerald)" />
              <span>
                {webMode
                  ? "Refresh Browser Playtest Profile"
                  : "Refresh My Local EDOPro Client"}
              </span>
            </h3>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={refreshingLocal}
              onClick={handleRefreshLocal}
            >
              {refreshingLocal ? (
                <RefreshCw size={13} className="spin" />
              ) : (
                <RefreshCw size={13} />
              )}
              <span>
                {refreshingLocal
                  ? "Building & Syncing..."
                  : webMode
                  ? "Refresh Browser Profile"
                  : "Refresh Local EDOPro"}
              </span>
            </button>
          </div>

          <p style={{ marginTop: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
            {webMode ? (
              debugMode ? (
                <>
                  1-click builds <span className="mono">{packId}.cdb</span>,{" "}
                  <span className="mono">strings.conf</span>,{" "}
                  <span className="mono">lflists</span>, Lua scripts, and
                  artwork, signs your Ed25519 manifest, and syncs into your
                  browser playtest profile.
                </>
              ) : (
                "1-click builds your cards, custom mechanics, scripts, and artwork and syncs them into your browser playtest profile."
              )
            ) : debugMode ? (
              <>
                1-click builds <span className="mono">{packId}.cdb</span>,{" "}
                <span className="mono">strings.conf</span>,{" "}
                <span className="mono">lflists</span>, Lua scripts, and artwork,
                signs your Ed25519 manifest, and syncs straight into your local
                EDOPro profile (zero CLI).
              </>
            ) : (
              "1-click builds your cards, custom mechanics, scripts, and artwork and syncs them straight into your local EDOPro app."
            )}
          </p>

          {localRefreshResult ? (
            <div className="callout callout-emerald" style={{ flexDirection: "column", gap: 6 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 7, fontWeight: 600 }}>
                <CheckCircle2 size={15} />
                <span>
                  Synced {localRefreshResult.card_count ?? cards.length} card(s) to{" "}
                  {webMode ? "browser playtest profile" : "local EDOPro"}
                </span>
              </div>
              {debugMode && localRefreshResult.cdb_sha256 ? (
                <div className="mono" style={{ fontSize: 11 }}>
                  CDB SHA-256: {localRefreshResult.cdb_sha256.slice(0, 24)}...
                </div>
              ) : null}
              {debugMode && localRefreshResult.profile_compat_sha256 ? (
                <div className="mono" style={{ fontSize: 11 }}>
                  Profile Compat: {localRefreshResult.profile_compat_sha256.slice(0, 24)}...
                </div>
              ) : null}
            </div>
          ) : (
            <div className="callout">
              Click{" "}
              <strong>
                {webMode ? "Refresh Browser Profile" : "Refresh Local EDOPro"}
              </strong>{" "}
              whenever you edit cards or custom mechanics to playtest immediately
              {webMode ? "." : " in EDOPro."}
            </div>
          )}
        </section>
      </div>

      {/* 3. GitHub OAuth Device Flow + Artwork Privacy */}
      <div className="grid-2">
        {/* GitHub Account (Dual Auth Selector) */}
        <section className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              <Github size={16} color="var(--text-primary)" />
              <span>GitHub Publishing Account</span>
            </h3>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {!webMode && debugMode && ghCliMethod ? (
                <span
                  className={`badge ${
                    ghCliMethod.available ? "badge-cyan" : ""
                  }`}
                  title={
                    ghCliMethod.available
                      ? "gh CLI session detected as silent fallback"
                      : "gh CLI fallback status"
                  }
                >
                  <Terminal size={11} />
                  <span>
                    {ghCliMethod.available
                      ? "gh CLI ready"
                      : ghCliMethod.status === "not_signed_in"
                      ? "gh CLI (not signed in)"
                      : "gh CLI unavailable"}
                  </span>
                </span>
              ) : null}
              {authStatus?.authenticated ? (
                <span className="badge badge-emerald">
                  <CheckCircle2 size={11} />
                  <span>
                    Connected ({formatAuthModeLabel(activeAuthMode)})
                  </span>
                </span>
              ) : (
                <span className="badge badge-amber">Not Signed In</span>
              )}
            </div>
          </div>

          {webMode && debugMode ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 12 }}>
              <div
                className={`callout ${edgeProxyUrl ? "callout-cyan" : "callout-amber"}`}
                style={{
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                  fontSize: 12,
                }}
              >
                <div style={{ display: "flex", alignItems: "flex-start", gap: 8, flex: 1, minWidth: 220 }}>
                  {edgeProxyUrl ? (
                    <Globe size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                  ) : (
                    <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                  )}
                  <div>
                    {edgeProxyUrl ? (
                      <>
                        <strong>CORS Edge Proxy Active:</strong> Device Flow &amp;
                        GitHub Releases route through{" "}
                        <span className="mono">{edgeProxyUrl}</span>.
                      </>
                    ) : (
                      <>
                        <strong>CORS Edge Proxy Not Configured:</strong>{" "}
                        Browser Web Mode requires <span className="mono">settings.edgeProxyUrl</span>{" "}
                        to proxy GitHub Device Flow &amp; Release API requests.
                        Configure it in <strong>Custom Packs → Studio Settings</strong>{" "}
                        (or pass <span className="mono">?edge_proxy=https://...</span>),
                        or click Configure here.
                      </>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setEdgeProxyDraft(edgeProxyUrl);
                    setShowEdgeProxyConfig((v) => !v);
                  }}
                >
                  <span>
                    {showEdgeProxyConfig
                      ? "Hide Proxy"
                      : edgeProxyUrl
                      ? "Change Proxy"
                      : "Configure Edge Proxy"}
                  </span>
                </button>
              </div>

              {showEdgeProxyConfig ? (
                <form
                  onSubmit={handleSaveEdgeProxy}
                  className="inline-form"
                  style={{
                    padding: 10,
                    borderRadius: "var(--radius-sm)",
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border-subtle)",
                    alignItems: "flex-end",
                  }}
                >
                  <div className="field-group input-grow">
                    <FieldLabel
                      htmlFor="edge-proxy-url-input"
                      label="CORS Edge Proxy URL"
                      optional={true}
                      tooltip="Cloudflare Worker or proxy endpoint used in Browser Mode to forward GitHub OAuth and Release API requests."
                    />
                    <input
                      id="edge-proxy-url-input"
                      type="url"
                      className="input mono"
                      value={edgeProxyDraft}
                      onChange={(e) => setEdgeProxyDraft(e.target.value)}
                      placeholder="https://edopro-edge-proxy.your-worker.workers.dev"
                    />
                  </div>
                  <button
                    type="submit"
                    className="btn btn-cyan btn-sm"
                    disabled={savingEdgeProxy}
                  >
                    <span>{savingEdgeProxy ? "Saving..." : "Save Edge Proxy"}</span>
                  </button>
                </form>
              ) : null}
            </div>
          ) : null}

          {authStatus?.authenticated ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="list-row">
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <ShieldCheck size={18} color="var(--accent-emerald)" />
                  <div>
                    <div style={{ fontWeight: 600 }}>
                      {authStatus.user?.name ||
                        authStatus.user?.login ||
                        "GitHub Token Active"}
                    </div>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 8,
                        flexWrap: "wrap",
                      }}
                    >
                      {authStatus.user?.login ? (
                        <span
                          className="mono"
                          style={{ fontSize: 12, color: "var(--accent-cyan)" }}
                        >
                          @{authStatus.user.login}
                        </span>
                      ) : null}
                      {activeAuthMode ? (
                        <span className="badge" style={{ fontSize: 10.5 }}>
                          {formatAuthModeLabel(activeAuthMode)}
                        </span>
                      ) : null}
                      {webMode ? (
                        <span className="badge badge-amber" style={{ fontSize: 10.5 }}>
                          Session-only GitHub token
                        </span>
                      ) : null}
                    </div>
                  </div>
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={checkingAuth}
                    onClick={refreshAuthStatus}
                    title="Re-verify GitHub authentication"
                  >
                    <RefreshCw size={13} className={checkingAuth ? "spin" : ""} />
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={handleLogout}
                  >
                    <LogOut size={13} />
                    <span>{webMode ? "Sign Out & Clear Token" : "Sign Out"}</span>
                  </button>
                </div>
              </div>

              {webMode ? (
                <div className="callout callout-amber" style={{ fontSize: 12 }}>
                  <Lock size={14} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div>
                    <strong>Session-only GitHub token:</strong> Stored only for
                    this browser session and excluded from{" "}
                    <span className="mono">.edopro-profile.zip</span> backups. On
                    a shared or locked-down laptop, click{" "}
                    <strong>Sign Out &amp; Clear Token</strong> immediately after
                    publishing.
                  </div>
                </div>
              ) : null}

              {grantedRepos && grantedRepos.length > 0 ? (
                <div className="callout callout-cyan" style={{ fontSize: 12 }}>
                  <Shield size={14} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div>
                    <strong>Scoped Repo Access:</strong>{" "}
                    <span className="mono">{grantedRepos.join(", ")}</span>
                  </div>
                </div>
              ) : null}

              {authStatus.remote_error ? (
                <div className="callout callout-amber">
                  <AlertTriangle size={15} />
                  <span>{authStatus.remote_error}</span>
                </div>
              ) : null}
            </div>
          ) : deviceFlow ? (
            <div
              className="callout callout-cyan"
              style={{ flexDirection: "column", gap: 10 }}
            >
              <div style={{ fontWeight: 600 }}>
                Authorize EDOPro Custom Studio via{" "}
                {formatAuthModeLabel(deviceFlow.auth_mode)}
              </div>
              <div style={{ fontSize: 12 }}>
                1. Open{" "}
                <a
                  href={
                    deviceFlow.verification_uri_complete ||
                    deviceFlow.verification_uri
                  }
                  target="_blank"
                  rel="noreferrer"
                  style={{
                    color: "var(--accent-cyan)",
                    textDecoration: "underline",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                  }}
                >
                  <span>{deviceFlow.verification_uri}</span>
                  <ExternalLink size={12} />
                </a>
              </div>
              <div style={{ fontSize: 12 }}>2. Enter this 8-character code:</div>
              <div className="code-box" style={{ width: "100%" }}>
                <span style={{ fontSize: 18, fontWeight: 700, letterSpacing: "0.14em" }}>
                  {deviceFlow.user_code}
                </span>
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  onClick={() =>
                    copyText(deviceFlow.user_code, setCopiedUserCode, "GitHub code")
                  }
                >
                  {copiedUserCode ? <Check size={13} /> : <Copy size={13} />}
                  <span>{copiedUserCode ? "Copied" : "Copy Code"}</span>
                </button>
              </div>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  width: "100%",
                  fontSize: 12,
                }}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <RefreshCw size={12} className="spin" />
                  <span>{deviceFlow.statusText}</span>
                </span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={handleCancelDeviceFlow}
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {/* Side-by-Side Dual Auth Mode Selector */}
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
                  gap: 10,
                }}
              >
                {/* Option 1: 1-Click GitHub OAuth (Recommended Default) */}
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => setSelectedAuthMode("oauth_app")}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedAuthMode("oauth_app");
                    }
                  }}
                  style={{
                    padding: 12,
                    borderRadius: "var(--radius-sm)",
                    border: `1px solid ${
                      selectedAuthMode === "oauth_app"
                        ? "var(--accent-amber-border)"
                        : "var(--border-subtle)"
                    }`,
                    background:
                      selectedAuthMode === "oauth_app"
                        ? "var(--accent-amber-dim)"
                        : "var(--bg-elevated)",
                    cursor: "pointer",
                    display: "flex",
                    flexDirection: "column",
                    justifyContent: "space-between",
                    gap: 10,
                  }}
                >
                  <div>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        marginBottom: 5,
                      }}
                    >
                      <span style={{ fontWeight: 600, fontSize: 13 }}>
                        1-Click GitHub OAuth
                      </span>
                      <span className="badge badge-amber" style={{ fontSize: 10 }}>
                        Recommended
                      </span>
                    </div>
                    <p style={{ margin: 0, fontSize: 11.5, color: "var(--text-secondary)" }}>
                      {oauthMethod?.description ||
                        "Device Flow with automatic repo setup and GitHub Release publishing."}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={startingDeviceFlow}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleStartGithubAuth("oauth_app");
                    }}
                  >
                    {startingDeviceFlow && selectedAuthMode === "oauth_app" ? (
                      <RefreshCw size={13} className="spin" />
                    ) : (
                      <Github size={13} />
                    )}
                    <span>
                      {startingDeviceFlow && selectedAuthMode === "oauth_app"
                        ? "Starting..."
                        : "Sign in with OAuth"}
                    </span>
                  </button>
                </div>

                {/* Option 2: GitHub App (Per-Repo Fine-Grained Scope) */}
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => setSelectedAuthMode("github_app")}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedAuthMode("github_app");
                    }
                  }}
                  style={{
                    padding: 12,
                    borderRadius: "var(--radius-sm)",
                    border: `1px solid ${
                      selectedAuthMode === "github_app"
                        ? "var(--accent-cyan-border)"
                        : "var(--border-subtle)"
                    }`,
                    background:
                      selectedAuthMode === "github_app"
                        ? "var(--accent-cyan-dim)"
                        : "var(--bg-elevated)",
                    cursor: "pointer",
                    display: "flex",
                    flexDirection: "column",
                    justifyContent: "space-between",
                    gap: 10,
                  }}
                >
                  <div>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        marginBottom: 5,
                      }}
                    >
                      <span style={{ fontWeight: 600, fontSize: 13 }}>
                        GitHub App
                      </span>
                      <span className="badge badge-cyan" style={{ fontSize: 10 }}>
                        {debugMode ? "Per-Repo Scope" : "Single-Repo Access"}
                      </span>
                    </div>
                    <p style={{ margin: 0, fontSize: 11.5, color: "var(--text-secondary)" }}>
                      {debugMode
                        ? "Fine-grained per-repository access via Device Flow. Install the App on your target repo first (does not create new repos automatically)."
                        : "Limit access to only your chosen pack repository instead of your whole account. Install the App on your target repository first."}
                    </p>
                  </div>

                  {githubAppMethod?.needs_client_id &&
                  !githubAppClientIdInput.trim() ? (
                    debugMode ? (
                      <div
                        className="field-group"
                        onClick={(e) => e.stopPropagation()}
                        style={{ display: "flex", flexDirection: "column", gap: 4 }}
                      >
                        <FieldLabel
                          htmlFor="github-app-client-id-input"
                          label="GitHub App Client ID"
                          optional={false}
                          tooltip="Client ID of your custom GitHub App (can also be saved in Studio Settings)."
                        />
                        <input
                          id="github-app-client-id-input"
                          type="text"
                          className="input mono"
                          style={{ fontSize: 11.5, padding: "6px 8px" }}
                          value={githubAppClientIdInput}
                          onChange={(e) =>
                            setGithubAppClientIdInput(e.target.value)
                          }
                          placeholder="GitHub App Client ID (or set in Settings)"
                        />
                      </div>
                    ) : (
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        No custom GitHub App is configured yet — use 1-Click
                        GitHub OAuth on the left, or set one up in Settings.
                      </div>
                    )
                  ) : null}

                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 6,
                      flexWrap: "wrap",
                    }}
                  >
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={
                        startingDeviceFlow ||
                        Boolean(
                          githubAppMethod?.needs_client_id &&
                            !githubAppClientIdInput.trim()
                        )
                      }
                      onClick={(e) => {
                        e.stopPropagation();
                        handleStartGithubAuth("github_app");
                      }}
                    >
                      {startingDeviceFlow && selectedAuthMode === "github_app" ? (
                        <RefreshCw size={13} className="spin" />
                      ) : (
                        <Shield size={13} />
                      )}
                      <span>
                        {startingDeviceFlow && selectedAuthMode === "github_app"
                          ? "Starting..."
                          : "Sign in with GitHub App"}
                      </span>
                    </button>
                    {githubAppMethod?.install_url ? (
                      <a
                        href={githubAppMethod.install_url}
                        target="_blank"
                        rel="noreferrer"
                        className="btn btn-ghost btn-sm"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <span>Repo Permissions</span>
                        <ExternalLink size={11} />
                      </a>
                    ) : null}
                  </div>
                </div>
              </div>

              {/* Collapsible Manual Token (PAT) Paste Option (Debug Mode only) */}
              {debugMode ? (
                <div
                  style={{
                    borderTop: "1px solid var(--border-subtle)",
                    paddingTop: 8,
                  }}
                >
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setShowPatSection((v) => !v)}
                    style={{ paddingLeft: 4, paddingRight: 8 }}
                  >
                    <KeyRound size={13} />
                    <span>Manual Token (PAT)</span>
                    {showPatSection ? (
                      <ChevronUp size={13} />
                    ) : (
                      <ChevronDown size={13} />
                    )}
                  </button>

                  {showPatSection ? (
                    <form
                      onSubmit={handleSavePat}
                      style={{
                        marginTop: 8,
                        padding: 10,
                        borderRadius: "var(--radius-sm)",
                        background: "var(--bg-elevated)",
                        border: "1px solid var(--border-subtle)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 8,
                      }}
                    >
                      <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                        Paste a fine-grained (<span className="mono">github_pat_...</span>)
                        or classic (<span className="mono">ghp_...</span>) Personal
                        Access Token with release/repo permissions.
                      </div>
                      <div className="inline-form" style={{ alignItems: "flex-end" }}>
                        <div className="field-group input-grow">
                          <FieldLabel
                            htmlFor="github-pat-input"
                            label="Personal Access Token"
                            optional={false}
                            tooltip="Fine-grained or classic GitHub PAT with repository release permissions."
                          />
                          <input
                            id="github-pat-input"
                            type="password"
                            className="input mono"
                            value={patInput}
                            onChange={(e) => setPatInput(e.target.value)}
                            placeholder="github_pat_... or ghp_..."
                          />
                        </div>
                        <button
                          type="submit"
                          className="btn btn-cyan btn-sm"
                          disabled={savingPat}
                        >
                          {savingPat ? (
                            <RefreshCw size={13} className="spin" />
                          ) : (
                            <KeyRound size={13} />
                          )}
                          <span>{savingPat ? "Validating..." : "Save PAT"}</span>
                        </button>
                      </div>
                    </form>
                  ) : null}
                </div>
              ) : null}

              {webMode ? (
                <div className="callout" style={{ fontSize: 11.5 }}>
                  <Lock size={13} style={{ flexShrink: 0, marginTop: 1 }} />
                  <span>
                    <strong>Session-only GitHub token:</strong> In Browser Mode,
                    your GitHub token stays strictly in this browser session and
                    is never exported in{" "}
                    <span className="mono">.edopro-profile.zip</span> — sign out
                    anytime on shared or locked-down laptops.
                  </span>
                </div>
              ) : null}
            </div>
          )}
        </section>

        {/* Artwork Privacy Toggle */}
        <section className="panel" style={{ marginTop: 0 }}>
          <div className="panel-header">
            <h3 className="panel-title">
              {artPrivacy === "private_vault" ? (
                <Lock size={16} color="var(--accent-amber)" />
              ) : (
                <Globe size={16} color="var(--accent-emerald)" />
              )}
              <span>Artwork Privacy &amp; Vault Mode</span>
            </h3>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: 10,
                padding: 11,
                borderRadius: "var(--radius-sm)",
                border: `1px solid ${
                  artPrivacy === "public"
                    ? "var(--accent-emerald-border)"
                    : "var(--border-subtle)"
                }`,
                background:
                  artPrivacy === "public"
                    ? "var(--accent-emerald-dim)"
                    : "var(--bg-elevated)",
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="art-privacy-mode"
                checked={artPrivacy === "public"}
                onChange={() => setArtPrivacy("public")}
                style={{ marginTop: 3, accentColor: "var(--accent-emerald)" }}
              />
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>
                  Public GitHub Release Art
                </div>
                <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                  {debugMode ? (
                    <>
                      Zero setup — bundles artwork directly into 24/7 GitHub
                      Release assets alongside <span className="mono">pack.json</span>.
                    </>
                  ) : (
                    "Zero setup — bundles card artwork directly with your public pack release so anyone with the link gets it automatically."
                  )}
                </div>
              </div>
            </label>

            <label
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: 10,
                padding: 11,
                borderRadius: "var(--radius-sm)",
                border: `1px solid ${
                  artPrivacy === "private_vault"
                    ? "var(--accent-amber-border)"
                    : "var(--border-subtle)"
                }`,
                background:
                  artPrivacy === "private_vault"
                    ? "var(--accent-amber-dim)"
                    : "var(--bg-elevated)",
                cursor: "pointer",
              }}
            >
              <input
                type="radio"
                name="art-privacy-mode"
                checked={artPrivacy === "private_vault"}
                onChange={() => setArtPrivacy("private_vault")}
                style={{ marginTop: 3, accentColor: "var(--accent-amber)" }}
              />
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>
                  Friends-Only Private Art Vault
                </div>
                <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                  {debugMode
                    ? "Keeps code/CDB public while storing copyrighted PNGs in a private vault repo; strangers see copyright-safe procedural card frames."
                    : "Keeps your pack's cards playable publicly while storing custom artwork privately; only invited friends see your custom images."}
                </div>
              </div>
            </label>

            {artPrivacy === "private_vault" ? (
              <div
                style={{
                  padding: 12,
                  borderRadius: "var(--radius-sm)",
                  background: "var(--bg-elevated)",
                  border: "1px solid var(--border-subtle)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 9,
                }}
              >
                {debugMode ? (
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="vault-repo-name-input"
                        label="Private Vault Repo Name"
                        optional={false}
                        tooltip="Name of your private GitHub repository that stores friends-only card artwork."
                      />
                      <input
                        id="vault-repo-name-input"
                        type="text"
                        className="input mono"
                        value={vaultRepoInput}
                        onChange={(e) => setVaultRepoInput(e.target.value)}
                        placeholder={`${packId}-art-vault`}
                      />
                    </div>
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="vault-read-token-input"
                        label="Scoped Read Token"
                        optional={true}
                        tooltip="Optional read-only GitHub PAT embedded into friend invite codes so friends can download private artwork."
                      />
                      <input
                        id="vault-read-token-input"
                        type="password"
                        className="input mono"
                        value={vaultReadToken}
                        onChange={(e) => setVaultReadToken(e.target.value)}
                        placeholder="github_pat_..."
                      />
                    </div>
                  </div>
                ) : null}
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-cyan btn-sm"
                    disabled={generatingInvite}
                    onClick={handleGenerateVaultInvite}
                  >
                    {generatingInvite ? (
                      <RefreshCw size={13} className="spin" />
                    ) : (
                      <KeyRound size={13} />
                    )}
                    <span>Generate &amp; Copy Friend Art Invite Code</span>
                  </button>
                </div>
                {inviteCode ? (
                  <div className="code-box">
                    <span>{inviteCode}</span>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() =>
                        copyText(inviteCode, setCopiedInvite, "Vault Invite Code")
                      }
                    >
                      {copiedInvite ? <Check size={13} /> : <Copy size={13} />}
                    </button>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </section>
      </div>

      {/* 4. Publish Pack Release */}
      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">
            <Rocket size={16} color="var(--accent-amber)" />
            <span>Publish Pack Release to GitHub</span>
          </h3>
          {artSubstantive ? (
            <span className="badge badge-amber">
              <AlertTriangle size={11} />
              <span>
                Substantive Art Alert{artChangeNote ? `: ${artChangeNote}` : ""}
              </span>
            </span>
          ) : null}
        </div>

        {debugMode ? (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
              gap: 10,
              marginBottom: 14,
            }}
          >
            <div className="field-group">
              <FieldLabel
                htmlFor="publish-owner-input"
                label="GitHub Owner"
                optional={true}
                tooltip="GitHub username or organization that owns the release repository. Defaults to your signed-in GitHub handle."
              />
              <input
                id="publish-owner-input"
                type="text"
                className="input mono"
                value={ownerInput}
                onChange={(e) => setOwnerInput(e.target.value)}
                placeholder={authStatus?.user?.login || creatorId}
              />
            </div>
            <div className="field-group">
              <FieldLabel
                htmlFor="publish-repo-input"
                label="GitHub Release Repo"
                optional={false}
                tooltip="Target GitHub repository name where releases and pack assets are published."
              />
              <input
                id="publish-repo-input"
                type="text"
                className="input mono"
                value={repoNameInput}
                onChange={(e) => setRepoNameInput(e.target.value)}
                placeholder="edopro-custom-packs"
              />
            </div>
            <div className="field-group">
              <FieldLabel
                htmlFor="publish-version-input"
                label="Pack Version"
                optional={false}
                tooltip="Semantic version number for this release (e.g. 1.0.0)."
              />
              <input
                id="publish-version-input"
                type="text"
                className="input mono"
                value={versionInput}
                onChange={(e) => {
                  setVersionInput(e.target.value);
                  setTagInput(`v${e.target.value.replace(/^v/, "")}`);
                }}
                placeholder="1.0.0"
              />
            </div>
            <div className="field-group">
              <FieldLabel
                htmlFor="publish-tag-input"
                label="Release Tag"
                optional={false}
                tooltip="Git tag created on GitHub Releases for this version (typically v1.0.0)."
              />
              <input
                id="publish-tag-input"
                type="text"
                className="input mono"
                value={tagInput}
                onChange={(e) => setTagInput(e.target.value)}
                placeholder="v1.0.0"
              />
            </div>
          </div>
        ) : (
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "flex-end",
              gap: 14,
              marginBottom: 14,
            }}
          >
            <div className="field-group" style={{ minWidth: 180 }}>
              <FieldLabel
                htmlFor="publish-version-input"
                label="Pack Version"
                optional={false}
                tooltip="Version number for this release (for example, 1.0.0)."
              />
              <input
                id="publish-version-input"
                type="text"
                className="input mono"
                value={versionInput}
                onChange={(e) => {
                  setVersionInput(e.target.value);
                  setTagInput(`v${e.target.value.replace(/^v/, "")}`);
                }}
                placeholder="1.0.0"
              />
            </div>
            <div
              className="callout callout-cyan"
              style={{ flex: "1 1 260px", padding: "8px 12px", fontSize: 12.5 }}
            >
              <Globe size={14} style={{ flexShrink: 0 }} />
              <span>
                Will publish to{" "}
                <strong className="mono">
                  {ownerInput.trim() ||
                    authStatus?.user?.login ||
                    creatorId ||
                    "your-github"}
                  /{repoNameInput.trim() || "edopro-custom-packs"}
                </strong>{" "}
                (<span className="mono">v{(versionInput.trim() || "1.0.0").replace(/^v/, "")}</span>)
              </span>
            </div>
          </div>
        )}

        {webMode && debugMode && !dryRun ? (
          <div
            className={`callout ${edgeProxyUrl ? "callout-cyan" : "callout-amber"}`}
            style={{ fontSize: 12, marginBottom: 12 }}
          >
            {edgeProxyUrl ? (
              <Globe size={14} style={{ flexShrink: 0, marginTop: 1 }} />
            ) : (
              <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
            )}
            <span>
              {edgeProxyUrl ? (
                <>
                  GitHub Release API uploads will route through your CORS Edge
                  Proxy (<span className="mono">{edgeProxyUrl}</span>).
                </>
              ) : (
                <>
                  Live GitHub Release publishing in Browser Mode requires a
                  configured CORS Edge Proxy (<span className="mono">settings.edgeProxyUrl</span>).
                  Configure it above or in <strong>Custom Packs → Studio Settings</strong>,
                  or enable <strong>Dry Run</strong> to test bundle signing
                  offline.
                </>
              )}
            </span>
          </div>
        ) : null}

        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: debugMode ? "space-between" : "flex-end",
            gap: 12,
          }}
        >
          {debugMode ? (
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
              />
              <span style={{ fontSize: 13 }}>
                Dry Run (build &amp; sign local bundle without uploading to GitHub)
              </span>
            </label>
          ) : null}

          <button
            type="button"
            className="btn btn-primary"
            disabled={publishing}
            onClick={handlePublishRelease}
          >
            {publishing ? (
              <RefreshCw size={15} className="spin" />
            ) : (
              <Rocket size={15} />
            )}
            <span>
              {publishing
                ? debugMode && dryRun
                  ? "Building Bundle..."
                  : "Publishing to GitHub..."
                : debugMode && dryRun
                ? "Run Dry-Run Bundle"
                : "Publish Release to GitHub"}
            </span>
          </button>
        </div>

        {publishResult ? (
          <div
            style={{
              marginTop: 16,
              padding: 14,
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--accent-emerald-border)",
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600 }}>
                <CheckCircle2 size={16} color="var(--accent-emerald)" />
                <span>
                  {publishResult.dry_run
                    ? "Dry-Run Bundle Ready"
                    : "Published to GitHub Releases"}
                </span>
              </div>
              {typeof releaseObj?.html_url === "string" && releaseObj.html_url ? (
                <a
                  href={releaseObj.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-ghost btn-sm"
                >
                  <span>View Release</span>
                  <ExternalLink size={12} />
                </a>
              ) : null}
            </div>

            {subscribeLink && !publishResult.dry_run ? (
              <div className="field-group">
                <FieldLabel
                  label="1-Click Friend Subscribe Link"
                  optional={false}
                  tooltip="Share this link with friends so they can subscribe to your pack and receive automatic updates."
                />
                <div className="code-box">
                  <span>{subscribeLink}</span>
                  <button
                    type="button"
                    className="btn btn-cyan btn-sm"
                    onClick={() =>
                      copyText(
                        subscribeLink,
                        setCopiedSubscribeUrl,
                        "Subscribe URL"
                      )
                    }
                  >
                    {copiedSubscribeUrl ? (
                      <Check size={13} />
                    ) : (
                      <Copy size={13} />
                    )}
                    <span>{copiedSubscribeUrl ? "Copied" : "Copy Link"}</span>
                  </button>
                </div>
              </div>
            ) : null}

            {debugMode && typeof publishResult.public_key === "string" ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                Ed25519 TOFU Key: {publishResult.public_key}
              </div>
            ) : null}

            {webMode && !publishResult.dry_run ? (
              <div
                className="callout callout-amber"
                style={{
                  flexDirection: "column",
                  gap: 10,
                  marginTop: 4,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 8,
                    fontWeight: 600,
                  }}
                >
                  <KeyRound size={16} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div>
                    <div>
                      {debugMode
                        ? "Backup Your Creator Signing Key"
                        : "Back Up Your Creator Profile"}
                    </div>
                    <div
                      style={{
                        fontWeight: 400,
                        fontSize: 12,
                        marginTop: 3,
                        lineHeight: 1.45,
                      }}
                    >
                      {debugMode ? (
                        <>
                          In Browser Web Mode, your Ed25519 signing key for{" "}
                          <span className="mono">{creatorId}</span> is stored in
                          browser IndexedDB/OPFS. Download a{" "}
                          <span className="mono">.edopro-profile.zip</span>{" "}
                          backup or export your key JSON now so clearing browser
                          data never locks you out of updating{" "}
                          <span className="mono">{packKey}</span>.
                        </>
                      ) : (
                        <>
                          Your creator credentials and pack workspace are saved
                          in this browser. Download a{" "}
                          <span className="mono">.edopro-profile.zip</span>{" "}
                          backup so clearing browser data won&apos;t stop you from
                          publishing future updates.
                        </>
                      )}
                    </div>
                  </div>
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={downloadingBundle}
                    onClick={handleDownloadProfileBackup}
                  >
                    {downloadingBundle ? (
                      <RefreshCw size={13} className="spin" />
                    ) : (
                      <Download size={13} />
                    )}
                    <span>
                      {downloadingBundle
                        ? "Exporting Backup..."
                        : "Download .edopro-profile.zip Backup"}
                    </span>
                  </button>
                  {debugMode ? (
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={managingKey}
                      onClick={handleOpenKeyExportBackup}
                    >
                      <KeyRound size={13} />
                      <span>Export Ed25519 Key JSON</span>
                    </button>
                  ) : null}
                  {authStatus?.authenticated ? (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={handleLogout}
                    >
                      <LogOut size={13} />
                      <span>Sign Out Now (Shared Laptop)</span>
                    </button>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
      </section>

      {/* 5. Creator Identity Anchor, Migration Redirect & Key Backup */}
      {debugMode ? (
        <section className="panel" style={{ marginTop: 0 }} ref={keyBackupSectionRef}>
          <div className="panel-header">
            <h3 className="panel-title">
              <ShieldCheck size={16} color="var(--accent-emerald)" />
              <span>Verified Creator Identity &amp; Migration</span>
            </h3>
            {creatorAnchor ? (
              <span className="badge badge-emerald mono">{creatorAnchor}</span>
            ) : identityLocked ? (
              <span className="badge badge-cyan">Locked Identity</span>
            ) : (
              <span className="badge badge-amber">Local Draft — Binds on Publish</span>
            )}
          </div>

          <p style={{ margin: "0 0 12px", fontSize: 12.5, color: "var(--text-secondary)" }}>
            {creatorAnchor
              ? "Bound to your verified GitHub account anchor. Leaving Source Repo URL blank auto-fills your canonical repository URL on publish."
              : "This workspace uses a local draft Creator ID. Your card passcodes stay intact when your first GitHub publish binds it to your verified account."}
          </p>

          <div>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setShowMigrationAndKeys((v) => !v)}
              style={{ paddingLeft: 2, paddingRight: 8 }}
            >
              <KeyRound size={13} />
              <span>
                Migration Redirect (moved_to) &amp; Ed25519 Signing Key Backup
              </span>
              {showMigrationAndKeys ? (
                <ChevronUp size={13} />
              ) : (
                <ChevronDown size={13} />
              )}
            </button>

            {showMigrationAndKeys ? (
              <div
                style={{
                  marginTop: 12,
                  display: "flex",
                  flexDirection: "column",
                  gap: 12,
                }}
              >
                <div className="field-group">
                  <FieldLabel
                    htmlFor="publish-moved-to-url"
                    label="Signed Migration Redirect URL (moved_to)"
                    optional={true}
                    tooltip="Optional URL to a new pack.json location if you move this pack to another repository or host."
                  />
                  <div className="inline-form">
                    <div className="input-grow">
                      <input
                        id="publish-moved-to-url"
                        type="text"
                        className="input mono"
                        value={movedToInput}
                        onChange={(e) => setMovedToInput(e.target.value)}
                        placeholder="https://gitlab.com/you/edopro-custom-packs (leave blank to clear)"
                      />
                    </div>
                    <button
                      type="button"
                      className="btn btn-cyan btn-sm"
                      disabled={savingMovedTo}
                      onClick={async () => {
                        setSavingMovedTo(true);
                        try {
                          await studioApi.setWorkspaceMovedTo(
                            packKey,
                            movedToInput.trim()
                          );
                          if (onPackUpdated) onPackUpdated(packKey);
                          onToast(
                            "success",
                            movedToInput.trim()
                              ? "Saved signed migration redirect URL."
                              : "Cleared migration redirect URL."
                          );
                        } catch (err) {
                          onToast(
                            "error",
                            err instanceof Error
                              ? err.message
                              : "Failed to save moved_to URL"
                          );
                        } finally {
                          setSavingMovedTo(false);
                        }
                      }}
                    >
                      <span>{savingMovedTo ? "Saving..." : "Save Redirect"}</span>
                    </button>
                  </div>
                </div>

                <div className="grid-2">
                  <div className="field-group">
                    <FieldLabel
                      label={`Export Signing Key Backup (${creatorId})`}
                      optional={true}
                      tooltip="Export the raw Ed25519 keypair JSON used to sign releases for this creator ID."
                    />
                    <div style={{ display: "flex", gap: 8, marginBottom: 6 }}>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={managingKey}
                        onClick={async () => {
                          setManagingKey(true);
                          try {
                            const res = await studioApi.exportCreatorKey(creatorId);
                            setExportedKeyJson(
                              JSON.stringify(res.keypair, null, 2)
                            );
                            onToast("success", `Exported Ed25519 keypair for ${creatorId}.`);
                          } catch (err) {
                            onToast(
                              "error",
                              err instanceof Error
                                ? err.message
                                : "Failed to export signing key"
                            );
                          } finally {
                            setManagingKey(false);
                          }
                        }}
                      >
                        <KeyRound size={13} />
                        <span>Load Key Backup JSON</span>
                      </button>
                    </div>
                    {exportedKeyJson ? (
                      <textarea
                        className="textarea mono"
                        readOnly
                        rows={4}
                        value={exportedKeyJson}
                        style={{ fontSize: 11 }}
                      />
                    ) : null}
                  </div>

                  <div className="field-group">
                    <FieldLabel
                      htmlFor="import-signing-key-json"
                      label={`Import Signing Key Backup (${creatorId})`}
                      optional={true}
                      tooltip="Paste an exported Ed25519 keypair JSON to restore signing authority on this device."
                    />
                    <textarea
                      id="import-signing-key-json"
                      className="textarea mono"
                      rows={3}
                      value={importKeyJson}
                      onChange={(e) => setImportKeyJson(e.target.value)}
                      placeholder='{"creator_id":"...","public_key":"...","private_key":"..."}'
                      style={{ fontSize: 11, marginBottom: 6 }}
                    />
                    <button
                      type="button"
                      className="btn btn-amber btn-sm"
                      disabled={managingKey || !importKeyJson.trim()}
                      onClick={async () => {
                        setManagingKey(true);
                        try {
                          const parsed = JSON.parse(importKeyJson) as Record<
                            string,
                            unknown
                          >;
                          await studioApi.importCreatorKey(creatorId, parsed);
                          setImportKeyJson("");
                          onToast("success", `Imported Ed25519 signing key for ${creatorId}.`);
                        } catch (err) {
                          onToast(
                            "error",
                            err instanceof Error
                              ? err.message
                              : "Invalid signing key JSON"
                          );
                        } finally {
                          setManagingKey(false);
                        }
                      }}
                    >
                      <KeyRound size={13} />
                      <span>Import Key JSON</span>
                    </button>
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        </section>
      ) : (
        <section className="panel" style={{ marginTop: 0 }}>
          <div className="panel-header" style={{ marginBottom: 8 }}>
            <h3 className="panel-title">
              <ArrowRight size={16} color="var(--accent-cyan)" />
              <span>Pack Forwarding</span>
            </h3>
          </div>
          <div className="field-group">
            <FieldLabel
              htmlFor="publish-moved-to-url"
              label="Forward Subscribers to a New Pack URL"
              optional={true}
              tooltip="Use this if you move your pack to a different GitHub repository or host. Subscribers updating from this pack will automatically be redirected to the new pack URL."
            />
            <div className="inline-form">
              <div className="input-grow">
                <input
                  id="publish-moved-to-url"
                  type="text"
                  className="input mono"
                  value={movedToInput}
                  onChange={(e) => setMovedToInput(e.target.value)}
                  placeholder="https://github.com/you/new-repo/releases/latest/download/pack.json"
                />
              </div>
              <button
                type="button"
                className="btn btn-cyan btn-sm"
                disabled={savingMovedTo}
                onClick={async () => {
                  setSavingMovedTo(true);
                  try {
                    await studioApi.setWorkspaceMovedTo(
                      packKey,
                      movedToInput.trim()
                    );
                    if (onPackUpdated) onPackUpdated(packKey);
                    onToast(
                      "success",
                      movedToInput.trim()
                        ? "Saved pack forwarding URL."
                        : "Cleared pack forwarding URL."
                    );
                  } catch (err) {
                    onToast(
                      "error",
                      err instanceof Error
                        ? err.message
                        : "Failed to save pack forwarding URL"
                    );
                  } finally {
                    setSavingMovedTo(false);
                  }
                }}
              >
                <span>{savingMovedTo ? "Saving..." : "Save Forwarding URL"}</span>
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
