import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Eye,
  GitCompare,
  Layers,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Shield,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import {
  ApiError,
  getArtPreviewUrl,
  studioApi,
  type ConflictPolicy,
  type ConflictReport,
  type ConflictsResponse,
  type PackInfoResponse,
  type PackSubscription,
  type StudioStatus,
  type SubscribePackRequest,
} from "../api/client";
import type { ToastKind } from "../components/ToastBanner";

interface PacksPageProps {
  status: StudioStatus | null;
  loading: boolean;
  onRefresh: () => Promise<void>;
  notify: (kind: ToastKind, title: string, message?: string) => void;
}

const POLICY_OPTIONS: Array<{ value: ConflictPolicy; label: string }> = [
  { value: "auto_remap", label: "Auto-Remap Custom Races [Recommended]" },
  { value: "prefer_existing", label: "Prefer Existing" },
  { value: "prefer_incoming", label: "Prefer Incoming" },
  { value: "prompt", label: "Ask Every Time" },
];

function renderTofuBadge(sub: PackSubscription) {
  const status = (sub.tofu_status || "unsigned").toLowerCase();
  if (status === "verified" || status === "pinned" || status === "first_seen") {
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
  const [sourceInput, setSourceInput] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [creatorIdOverride, setCreatorIdOverride] = useState("");
  const [packIdOverride, setPackIdOverride] = useState("");
  const [vaultInviteInput, setVaultInviteInput] = useState("");
  const [picUrlInput, setPicUrlInput] = useState("");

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
    status?.conflict_policy || "auto_remap";
  const compatHash = status?.profile_compat_sha256 || "";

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

    setSubscribing(true);
    try {
      const res = await studioApi.subscribePack(req);
      setConflictModal(null);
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
      } else {
        const msg =
          err instanceof Error ? err.message : "Failed to subscribe pack";
        notify("error", "Subscribe failed", msg);
      }
    } finally {
      setSubscribing(false);
    }
  };

  const handleSyncAll = async () => {
    setSyncingAll(true);
    try {
      const res = await studioApi.syncAll();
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
      notify(
        "error",
        "Sync All failed",
        err instanceof Error ? err.message : "Unable to sync packs"
      );
    } finally {
      setSyncingAll(false);
    }
  };

  const handlePolicyChange = async (newPolicy: ConflictPolicy) => {
    setUpdatingPolicy(true);
    try {
      await studioApi.setConflictPolicy(newPolicy);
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
          "All custom races, setcodes, counters, and passcodes are clean."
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
            Signatures, custom race remapping, and EDOPro profile sync are
            managed automatically.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn btn-cyan"
            onClick={handleSyncAll}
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
        </div>
      </div>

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
                    </div>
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
                        <img
                          className="preview-card-art"
                          src={getArtPreviewUrl(
                            previewData.pack_key,
                            card.passcode,
                            true
                          )}
                          alt={card.name}
                          loading="lazy"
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
                      (custom race bits, system IDs, setcodes, or counters).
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
    </div>
  );
}
