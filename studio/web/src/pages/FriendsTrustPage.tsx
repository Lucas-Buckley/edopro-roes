import { useMemo, useState } from "react";
import {
  Database,
  Download,
  KeyRound,
  Plus,
  ShieldCheck,
  ShieldOff,
  Trash2,
  Upload,
  UserCheck,
  UserPlus,
  Users,
} from "lucide-react";
import {
  getStudioCapabilities,
  isWebMode,
  studioApi,
  type PackSubscription,
  type StudioStatus,
  type VaultInviteResponse,
} from "../api/client";
import { createArtErrorHandler, useArtUrl } from "../api/useArtUrl";
import { FieldLabel } from "../components/FieldLabel";
import type { ToastKind } from "../components/ToastBanner";
import { useDebugMode } from "../context/DebugModeContext";

function FriendPackArtThumb({
  packKey,
  passcode,
  label,
}: {
  packKey: string;
  passcode: number;
  label: string;
}) {
  const src = useArtUrl(packKey, passcode, { fallback: true });
  const onError = createArtErrorHandler({
    packRef: packKey,
    officialCode: passcode,
  });
  return (
    <img
      src={src}
      alt={label}
      loading="lazy"
      onError={onError}
      style={{
        width: 34,
        height: 48,
        objectFit: "cover",
        borderRadius: 4,
        border: "1px solid var(--border-strong)",
        background: "var(--bg-input)",
        flexShrink: 0,
      }}
    />
  );
}

interface FriendsTrustPageProps {
  status: StudioStatus | null;
  onRefresh: () => Promise<void>;
  notify: (kind: ToastKind, title: string, message?: string) => void;
}

export function FriendsTrustPage({
  status,
  onRefresh,
  notify,
}: FriendsTrustPageProps) {
  const webMode = isWebMode();
  const capabilities = getStudioCapabilities();
  const { debugMode } = useDebugMode();

  // Friend form state
  const [friendId, setFriendId] = useState("");
  const [friendSource, setFriendSource] = useState("");
  const [friendPicUrl, setFriendPicUrl] = useState("");
  const [friendNote, setFriendNote] = useState("");
  const [addingFriend, setAddingFriend] = useState(false);

  // Bulk import friends
  const [importPathOrUrl, setImportPathOrUrl] = useState("");
  const [importingFriends, setImportingFriends] = useState(false);

  // Vault invite state
  const [vaultCode, setVaultCode] = useState("");
  const [vaultPackOverride, setVaultPackOverride] = useState("");
  const [importingVault, setImportingVault] = useState(false);
  const [lastVaultResult, setLastVaultResult] =
    useState<VaultInviteResponse | null>(null);

  // Trusted opponent form state
  const [trustedCreatorId, setTrustedCreatorId] = useState("");
  const [trustedDisplayName, setTrustedDisplayName] = useState("");
  const [trustedNote, setTrustedNote] = useState("");
  const [addingTrusted, setAddingTrusted] = useState(false);

  const [busyKey, setBusyKey] = useState<string | null>(null);

  const friendsList = useMemo(() => {
    const map = status?.friends || {};
    return Object.entries(map).sort(([a], [b]) => a.localeCompare(b));
  }, [status]);

  const trustedList = useMemo(() => {
    const map = status?.trusted_creators || {};
    return Object.entries(map).sort(([a], [b]) => a.localeCompare(b));
  }, [status]);

  const vaultKeys = status?.vault_credentials_keys || [];

  const subscriptionsBySource = useMemo(() => {
    const map = new Map<string, PackSubscription>();
    for (const sub of Object.values(status?.subscriptions || {})) {
      const candidates = [
        sub.pack_key,
        sub.source,
        sub.canonical_source,
        sub.source_url,
      ];
      for (const c of candidates) {
        if (typeof c === "string" && c.trim()) {
          map.set(c.trim().toLowerCase(), sub);
        }
      }
    }
    return map;
  }, [status]);

  const handleAddFriend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!friendId.trim() || !friendSource.trim()) {
      notify(
        "warning",
        "Friend ID & Source required",
        "Enter an alias (e.g. alex) and their GitHub handle, repo, or pack URL."
      );
      return;
    }
    setAddingFriend(true);
    try {
      const res = await studioApi.addFriend({
        friend_id: friendId.trim(),
        source: friendSource.trim(),
        pic_url: friendPicUrl.trim() || undefined,
        note: friendNote.trim(),
      });
      setFriendId("");
      setFriendSource("");
      setFriendPicUrl("");
      setFriendNote("");
      await onRefresh();
      notify("success", `Saved friend alias "${res.friend_id}"`);
    } catch (err) {
      notify(
        "error",
        "Could not save friend",
        err instanceof Error ? err.message : "Failed to add friend"
      );
    } finally {
      setAddingFriend(false);
    }
  };

  const handleRemoveFriend = async (fid: string) => {
    setBusyKey(`friend:${fid}`);
    try {
      await studioApi.removeFriend(fid);
      await onRefresh();
      notify("info", `Removed friend "${fid}"`);
    } catch (err) {
      notify(
        "error",
        "Remove failed",
        err instanceof Error ? err.message : "Unable to remove friend"
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleSubscribeFromFriend = async (fid: string, source: string, picUrl?: string | null) => {
    setBusyKey(`sub:${fid}`);
    try {
      const res = await studioApi.subscribePack({
        source,
        pic_url: picUrl || undefined,
      });
      await onRefresh();
      notify(
        "success",
        `Subscribed to ${res.pack_key || fid}`,
        debugMode
          ? `TOFU: ${res.tofu_status || "verified"}`
          : "Pack added to your profile."
      );
    } catch (err) {
      notify(
        "error",
        `Failed to subscribe from ${fid}`,
        err instanceof Error ? err.message : "Subscribe failed"
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleImportFriends = async (e: React.FormEvent) => {
    e.preventDefault();
    const target = importPathOrUrl.trim();
    if (!target) {
      notify(
        "warning",
        webMode ? "Enter an HTTPS URL" : "Enter a JSON path or URL"
      );
      return;
    }
    if (webMode && !/^https?:\/\//i.test(target)) {
      notify(
        "warning",
        "HTTPS URL or JSON file required in Web Mode",
        "Local filesystem paths are unavailable in browser storage. Paste an https:// URL or upload a .json file."
      );
      return;
    }
    setImportingFriends(true);
    try {
      const res = await studioApi.importFriends(target);
      setImportPathOrUrl("");
      await onRefresh();
      notify(
        "success",
        `Imported ${res.count} friend${res.count === 1 ? "" : "s"}`
      );
    } catch (err) {
      notify(
        "error",
        "Import failed",
        err instanceof Error ? err.message : "Could not import friends list"
      );
    } finally {
      setImportingFriends(false);
    }
  };

  const handleImportFriendsFile = async (file: File | null) => {
    if (!file) return;
    setImportingFriends(true);
    try {
      const rawText = await file.text();
      const parsed = JSON.parse(rawText) as unknown;
      const entries: Array<{
        friend_id: string;
        source: string;
        pic_url?: string;
        note?: string;
      }> = [];

      if (Array.isArray(parsed)) {
        for (const item of parsed) {
          if (
            item &&
            typeof item === "object" &&
            typeof (item as Record<string, unknown>).friend_id === "string" &&
            typeof (item as Record<string, unknown>).source === "string"
          ) {
            const rec = item as Record<string, unknown>;
            entries.push({
              friend_id: String(rec.friend_id).trim(),
              source: String(rec.source).trim(),
              pic_url:
                typeof rec.pic_url === "string" ? rec.pic_url.trim() : undefined,
              note: typeof rec.note === "string" ? rec.note.trim() : "",
            });
          }
        }
      } else if (parsed && typeof parsed === "object") {
        const obj = parsed as Record<string, unknown>;
        const mapping =
          obj.friends && typeof obj.friends === "object" && !Array.isArray(obj.friends)
            ? (obj.friends as Record<string, unknown>)
            : obj;
        for (const [fid, val] of Object.entries(mapping)) {
          if (typeof val === "string") {
            entries.push({ friend_id: fid.trim(), source: val.trim() });
          } else if (
            val &&
            typeof val === "object" &&
            typeof (val as Record<string, unknown>).source === "string"
          ) {
            const rec = val as Record<string, unknown>;
            entries.push({
              friend_id: fid.trim(),
              source: String(rec.source).trim(),
              pic_url:
                typeof rec.pic_url === "string" ? rec.pic_url.trim() : undefined,
              note: typeof rec.note === "string" ? rec.note.trim() : "",
            });
          }
        }
      }

      const validEntries = entries.filter((item) => item.friend_id && item.source);
      if (validEntries.length === 0) {
        throw new Error("No valid friend entries found in JSON file");
      }

      for (const item of validEntries) {
        await studioApi.addFriend(item);
      }
      await onRefresh();
      notify(
        "success",
        `Imported ${validEntries.length} friend${validEntries.length === 1 ? "" : "s"}`
      );
    } catch (err) {
      notify(
        "error",
        "Import failed",
        err instanceof Error ? err.message : "Could not parse friends JSON file"
      );
    } finally {
      setImportingFriends(false);
    }
  };

  const handleExportFriends = () => {
    const friendsMap = status?.friends || {};
    const count = Object.keys(friendsMap).length;
    if (count === 0) {
      notify(
        "info",
        "No friends to export",
        "Add at least one friend before exporting your friends list."
      );
      return;
    }
    try {
      const payload = JSON.stringify({ friends: friendsMap }, null, 2);
      const blob = new Blob([payload], { type: "application/json" });
      const blobUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = blobUrl;
      anchor.download = "friends.json";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
      notify(
        "success",
        "Exported friends list",
        `Downloaded ${count} friend${count === 1 ? "" : "s"} to friends.json.`
      );
    } catch (err) {
      notify(
        "error",
        "Export failed",
        err instanceof Error ? err.message : "Could not export friends list"
      );
    }
  };

  const handleImportVault = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!vaultCode.trim()) {
      notify(
        "warning",
        "Paste an invite code",
        "Private Art Vault codes start with EDOPRO-VAULT-."
      );
      return;
    }
    setImportingVault(true);
    try {
      const res = await studioApi.importVaultInvite(
        vaultCode.trim(),
        debugMode ? vaultPackOverride.trim() || undefined : undefined
      );
      setLastVaultResult(res);
      setVaultCode("");
      setVaultPackOverride("");
      await onRefresh();
      notify(
        "success",
        debugMode
          ? `Vault unlocked for ${res.pack_key}`
          : `Unlocked private card art for ${res.pack_key}`,
        debugMode ? `${res.owner}/${res.vault_repo}` : undefined
      );
    } catch (err) {
      notify(
        "error",
        "Invalid vault invite",
        err instanceof Error ? err.message : "Could not import vault code"
      );
    } finally {
      setImportingVault(false);
    }
  };

  const handleAddTrusted = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!trustedCreatorId.trim()) {
      notify("warning", "Enter a creator ID");
      return;
    }
    setAddingTrusted(true);
    try {
      const res = await studioApi.addTrusted({
        creator_id: trustedCreatorId.trim(),
        display_name: trustedDisplayName.trim(),
        note: trustedNote.trim(),
      });
      setTrustedCreatorId("");
      setTrustedDisplayName("");
      setTrustedNote("");
      await onRefresh();
      notify("success", `Trusted "${res.creator_id}"`);
    } catch (err) {
      notify(
        "error",
        "Could not trust opponent",
        err instanceof Error ? err.message : "Failed to add trusted creator"
      );
    } finally {
      setAddingTrusted(false);
    }
  };

  const handleRemoveTrusted = async (creatorId: string) => {
    setBusyKey(`trust:${creatorId}`);
    try {
      await studioApi.removeTrusted(creatorId);
      await onRefresh();
      notify("info", `Removed "${creatorId}" from trusted opponents`);
    } catch (err) {
      notify(
        "error",
        "Revoke failed",
        err instanceof Error ? err.message : "Unable to remove trust"
      );
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div>
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Users size={22} color="var(--accent-cyan)" />
            <span>Friends &amp; Trust</span>
          </h1>
          <p className="page-subtitle">
            Save friend pack shortcuts, unlock Private Art Vaults for shared
            card artwork, and manage which opponents can auto-load temporary
            custom cards in matches.
          </p>
        </div>
        {debugMode && webMode ? (
          <div className="header-actions">
            <span className="badge badge-cyan">
              <Database size={13} />
              <span>
                Web Mode ·{" "}
                {capabilities.storageMode === "indexeddb"
                  ? "IndexedDB Storage"
                  : "Browser Storage"}
              </span>
            </span>
          </div>
        ) : null}
      </header>

      <div className="callout callout-cyan" style={{ marginBottom: 16 }}>
        <Users size={16} style={{ flexShrink: 0, marginTop: 2 }} />
        <div>
          <strong>What adding a Friend does:</strong> Saving a friend bookmarks
          their GitHub handle or pack list so you can browse and subscribe to
          their custom packs in one click and share or back up your friends list.
          Adding someone as a friend does <em>not</em> automatically run their
          unknown cards in online rooms unless you also trust them as an
          opponent below or subscribe to their pack.
        </div>
      </div>

      <div className="grid-2" style={{ alignItems: "start" }}>
        {/* Left Column: Friend Aliases Book */}
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <UserPlus size={16} color="var(--accent-amber)" />
                <span>Friend Aliases Book</span>
              </h2>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span className="badge">{friendsList.length} saved</span>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={handleExportFriends}
                  disabled={friendsList.length === 0}
                  title="Download your saved friends list as friends.json"
                >
                  <Download size={13} />
                  <span>Export Friends List</span>
                </button>
              </div>
            </div>

            <form onSubmit={handleAddFriend} style={{ marginBottom: 16 }}>
              <div className="grid-2" style={{ gap: 10 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="friend-id-input"
                    label="Friend Alias"
                    optional={false}
                    tooltip="Short nickname you use to recognize this friend in your list (e.g. alex)."
                  />
                  <input
                    id="friend-id-input"
                    type="text"
                    className="input"
                    value={friendId}
                    onChange={(e) => setFriendId(e.target.value)}
                    placeholder="e.g. lucas"
                  />
                </div>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="friend-source-input"
                    label="Pack Source"
                    optional={false}
                    tooltip="Your friend's GitHub handle, owner/repo, or pack release URL."
                  />
                  <input
                    id="friend-source-input"
                    type="text"
                    className="input"
                    value={friendSource}
                    onChange={(e) => setFriendSource(e.target.value)}
                    placeholder="e.g. Lucas-Buckley or owner/repo"
                  />
                </div>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="friend-pic-input"
                    label="Custom Art URL"
                    optional
                    tooltip="Optional card artwork base URL if your friend hosts artwork separately from their pack repository."
                  />
                  <input
                    id="friend-pic-input"
                    type="text"
                    className="input"
                    value={friendPicUrl}
                    onChange={(e) => setFriendPicUrl(e.target.value)}
                    placeholder="https://..."
                  />
                </div>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="friend-note-input"
                    label="Note"
                    optional
                    tooltip="Personal note about this friend or playgroup."
                  />
                  <input
                    id="friend-note-input"
                    type="text"
                    className="input"
                    value={friendNote}
                    onChange={(e) => setFriendNote(e.target.value)}
                    placeholder="Friday night duel group"
                  />
                </div>
              </div>
              <div style={{ marginTop: 10, display: "flex", justifyContent: "flex-end" }}>
                <button
                  type="submit"
                  className="btn btn-primary btn-sm"
                  disabled={addingFriend}
                >
                  <Plus size={14} />
                  <span>{addingFriend ? "Saving..." : "Add Friend Alias"}</span>
                </button>
              </div>
            </form>

            {friendsList.length === 0 ? (
              <div className="empty-state" style={{ padding: "24px 16px" }}>
                <p>
                  No friend aliases saved yet. Add a friend&apos;s handle or
                  pack URL above so you can subscribe in one click.
                </p>
              </div>
            ) : (
              <div className="list-stack">
                {friendsList.map(([fid, entry]) => {
                  const matchedPack = subscriptionsBySource.get(
                    entry.source.trim().toLowerCase()
                  );
                  const previewCode = matchedPack?.passcodes?.[0];
                  return (
                    <div key={fid} className="list-row">
                      {matchedPack && typeof previewCode === "number" ? (
                        <FriendPackArtThumb
                          packKey={matchedPack.pack_key}
                          passcode={previewCode}
                          label={matchedPack.display_name || fid}
                        />
                      ) : null}
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontWeight: 600, fontSize: 13.5 }}>
                          {fid}
                        </div>
                        <div
                          className="mono"
                          style={{
                            fontSize: 11.5,
                            color: "var(--accent-cyan)",
                            wordBreak: "break-all",
                          }}
                        >
                          {entry.source}
                        </div>
                        {entry.note ? (
                          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 2 }}>
                            {entry.note}
                          </div>
                        ) : null}
                      </div>
                      <div style={{ display: "flex", gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-sm btn-cyan"
                          disabled={busyKey === `sub:${fid}`}
                          onClick={() =>
                            handleSubscribeFromFriend(
                              fid,
                              entry.source,
                              entry.pic_url
                            )
                          }
                        >
                          <Download size={13} />
                          <span>
                            {busyKey === `sub:${fid}` ? "Syncing..." : "Subscribe"}
                          </span>
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          disabled={busyKey === `friend:${fid}`}
                          onClick={() => handleRemoveFriend(fid)}
                          aria-label={`Remove ${fid}`}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <form
              onSubmit={handleImportFriends}
              style={{
                marginTop: 16,
                paddingTop: 14,
                borderTop: "1px solid var(--border-subtle)",
              }}
            >
              <FieldLabel
                htmlFor="import-friends-input"
                label={
                  webMode
                    ? "Import Friends List (HTTPS URL)"
                    : "Import Friends List (JSON file path or URL)"
                }
                optional
                tooltip={
                  webMode
                    ? "Paste an HTTPS URL to a shared friends.json file, or upload a file below."
                    : "Paste an HTTPS URL or local file path to a friends.json file to import multiple friends."
                }
              />
              <div className="inline-form" style={{ marginTop: 6 }}>
                <div className="input-grow">
                  <input
                    id="import-friends-input"
                    type="text"
                    className="input"
                    value={importPathOrUrl}
                    onChange={(e) => setImportPathOrUrl(e.target.value)}
                    placeholder={
                      webMode
                        ? "https://.../friends.json"
                        : "https://.../friends.json or /path/to/friends.json"
                    }
                  />
                </div>
                <button
                  type="submit"
                  className="btn btn-sm"
                  disabled={importingFriends}
                >
                  <Upload size={14} />
                  <span>{importingFriends ? "Importing..." : "Import"}</span>
                </button>
              </div>
              {webMode ? (
                <div style={{ marginTop: 10 }}>
                  <FieldLabel
                    htmlFor="import-friends-file-input"
                    label="Or upload local friends.json"
                    optional
                    tooltip="Select a friends.json file exported from Studio to merge into your friends list."
                  />
                  <input
                    id="import-friends-file-input"
                    type="file"
                    accept=".json,application/json"
                    className="input"
                    style={{ marginTop: 4 }}
                    disabled={importingFriends}
                    onChange={(e) => {
                      const file = e.target.files?.[0] ?? null;
                      void handleImportFriendsFile(file);
                      e.target.value = "";
                    }}
                  />
                </div>
              ) : null}
            </form>
          </section>
        </div>

        {/* Right Column: Private Art Vault & Trusted Opponents */}
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          {/* Private Art Vault Importer */}
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <KeyRound size={16} color="var(--accent-amber)" />
                <span>Private Art Vault Invite</span>
              </h2>
              <span className="badge badge-cyan">{vaultKeys.length} unlocked</span>
            </div>

            <p style={{ margin: "0 0 12px", fontSize: 12.5, color: "var(--text-secondary)" }}>
              Creators who keep artwork in a private GitHub vault share an
              invite code (<span className="mono">EDOPRO-VAULT-...</span>).
              Importing it lets Studio fetch private card art automatically on
              sync.
            </p>

            <form onSubmit={handleImportVault}>
              <div className="field-group" style={{ marginBottom: 10 }}>
                <FieldLabel
                  htmlFor="vault-invite-input"
                  label="Vault Invite Code"
                  optional={false}
                  tooltip="Paste an EDOPRO-VAULT-... invite code from a creator to unlock private card art."
                />
                <input
                  id="vault-invite-input"
                  type="text"
                  className="input mono"
                  value={vaultCode}
                  onChange={(e) => setVaultCode(e.target.value)}
                  placeholder="EDOPRO-VAULT-..."
                />
              </div>
              {debugMode ? (
                <div className="inline-form">
                  <div className="input-grow">
                    <FieldLabel
                      htmlFor="vault-pack-override-input"
                      label="Pack Key Override"
                      optional
                      tooltip="Optional creator/pack slug override if the vault invite targets a renamed pack."
                    />
                    <input
                      id="vault-pack-override-input"
                      type="text"
                      className="input"
                      style={{ marginTop: 4 }}
                      value={vaultPackOverride}
                      onChange={(e) => setVaultPackOverride(e.target.value)}
                      placeholder="e.g. creator/pack"
                    />
                  </div>
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    style={{ alignSelf: "flex-end" }}
                    disabled={importingVault}
                  >
                    <KeyRound size={14} />
                    <span>{importingVault ? "Importing..." : "Unlock Vault"}</span>
                  </button>
                </div>
              ) : (
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={importingVault}
                  >
                    <KeyRound size={14} />
                    <span>{importingVault ? "Importing..." : "Unlock Vault"}</span>
                  </button>
                </div>
              )}
            </form>

            {lastVaultResult ? (
              <div className="callout callout-emerald" style={{ marginTop: 12 }}>
                <ShieldCheck size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  {debugMode ? (
                    <>
                      Unlocked{" "}
                      <strong className="mono">{lastVaultResult.pack_key}</strong>{" "}
                      →{" "}
                      <span className="mono">
                        {lastVaultResult.owner}/{lastVaultResult.vault_repo}
                      </span>{" "}
                      (
                      {lastVaultResult.has_token
                        ? "read token included"
                        : "public/CLI auth"}
                      )
                    </>
                  ) : (
                    <>
                      Unlocked private card art for{" "}
                      <strong>{lastVaultResult.pack_key}</strong>
                    </>
                  )}
                </div>
              </div>
            ) : null}

            {vaultKeys.length > 0 ? (
              <div style={{ marginTop: 12 }}>
                <div className="field-label" style={{ marginBottom: 6 }}>
                  Unlocked Vault Packs
                </div>
                <div className="pack-meta-row">
                  {vaultKeys.map((k) => (
                    <span key={k} className="badge badge-cyan mono">
                      <KeyRound size={11} />
                      <span>{k}</span>
                    </span>
                  ))}
                </div>
              </div>
            ) : null}
          </section>

          {/* Trusted Opponents */}
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <UserCheck size={16} color="var(--accent-emerald)" />
                <span>Trusted Opponents</span>
              </h2>
              <span className="badge badge-emerald">
                {trustedList.length} trusted
              </span>
            </div>

            <div className="callout callout-cyan" style={{ marginBottom: 14 }}>
              <ShieldCheck size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <div>
                <strong>How Trusted Opponents work:</strong> When you join a
                friend&apos;s room, Studio temporarily loads their custom cards
                for that match without adding them to your permanent decks.
                Trusted opponents load cleanly without security prompts—and you
                can always promote a fun pack permanently later.
              </div>
            </div>

            <form onSubmit={handleAddTrusted} style={{ marginBottom: 14 }}>
              <div className="grid-2" style={{ gap: 10 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="trust-cid-input"
                    label="Opponent Creator ID"
                    optional={false}
                    tooltip="Creator ID of an opponent whose temporary custom cards can load automatically when joining their room."
                  />
                  <input
                    id="trust-cid-input"
                    type="text"
                    className="input"
                    value={trustedCreatorId}
                    onChange={(e) => setTrustedCreatorId(e.target.value)}
                    placeholder="e.g. lucas-buckley"
                  />
                </div>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="trust-name-input"
                    label="Display Name"
                    optional
                    tooltip="Friendly name displayed for this opponent in your trusted list."
                  />
                  <input
                    id="trust-name-input"
                    type="text"
                    className="input"
                    value={trustedDisplayName}
                    onChange={(e) => setTrustedDisplayName(e.target.value)}
                    placeholder="e.g. Lucas"
                  />
                </div>
              </div>
              <div className="inline-form" style={{ marginTop: 10 }}>
                <div className="input-grow">
                  <FieldLabel
                    htmlFor="trust-note-input"
                    label="Note"
                    optional
                    tooltip="Optional note reminding you why you trust this opponent (e.g. Playtest partner)."
                  />
                  <input
                    id="trust-note-input"
                    type="text"
                    className="input"
                    style={{ marginTop: 4 }}
                    value={trustedNote}
                    onChange={(e) => setTrustedNote(e.target.value)}
                    placeholder="e.g. Playtest partner"
                  />
                </div>
                <button
                  type="submit"
                  className="btn btn-cyan btn-sm"
                  style={{ alignSelf: "flex-end" }}
                  disabled={addingTrusted}
                >
                  <UserCheck size={14} />
                  <span>{addingTrusted ? "Trusting..." : "Trust Opponent"}</span>
                </button>
              </div>
            </form>

            {trustedList.length === 0 ? (
              <div className="empty-state" style={{ padding: "22px 16px" }}>
                <p>
                  No trusted opponents yet. Add a friend&apos;s creator ID above
                  or click <strong>Trust Host</strong> when inspecting a room
                  code.
                </p>
              </div>
            ) : (
              <div className="list-stack">
                {trustedList.map(([cid, entry]) => (
                  <div key={cid} className="list-row">
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span style={{ fontWeight: 600 }}>
                          {entry.display_name || cid}
                        </span>
                        {debugMode ? (
                          <span className="badge badge-emerald mono">{cid}</span>
                        ) : null}
                      </div>
                      {entry.note ? (
                        <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 3 }}>
                          {entry.note}
                        </div>
                      ) : null}
                      {entry.trusted_at ? (
                        <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                          Trusted since{" "}
                          {new Date(entry.trusted_at).toLocaleDateString()}
                        </div>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      disabled={busyKey === `trust:${cid}`}
                      onClick={() => handleRemoveTrusted(cid)}
                    >
                      <ShieldOff size={13} />
                      <span>Revoke</span>
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
