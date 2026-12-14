import { useMemo, useState } from "react";
import {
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
  studioApi,
  type StudioStatus,
  type VaultInviteResponse,
} from "../api/client";
import type { ToastKind } from "../components/ToastBanner";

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
        `TOFU: ${res.tofu_status || "verified"}`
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
    if (!importPathOrUrl.trim()) {
      notify("warning", "Enter a JSON path or URL");
      return;
    }
    setImportingFriends(true);
    try {
      const res = await studioApi.importFriends(importPathOrUrl.trim());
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
        vaultPackOverride.trim() || undefined
      );
      setLastVaultResult(res);
      setVaultCode("");
      setVaultPackOverride("");
      await onRefresh();
      notify(
        "success",
        `Vault unlocked for ${res.pack_key}`,
        `${res.owner}/${res.vault_repo}`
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
      </header>

      <div className="grid-2" style={{ alignItems: "start" }}>
        {/* Left Column: Friend Aliases Book */}
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <section className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <UserPlus size={16} color="var(--accent-amber)" />
                <span>Friend Aliases Book</span>
              </h2>
              <span className="badge">{friendsList.length} saved</span>
            </div>

            <form onSubmit={handleAddFriend} style={{ marginBottom: 16 }}>
              <div className="grid-2" style={{ gap: 10 }}>
                <div className="field-group">
                  <label className="field-label" htmlFor="friend-id-input">
                    Friend Alias
                  </label>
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
                  <label className="field-label" htmlFor="friend-source-input">
                    Pack Source (Handle / Repo / URL)
                  </label>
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
                  <label className="field-label" htmlFor="friend-pic-input">
                    Custom Art URL (optional)
                  </label>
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
                  <label className="field-label" htmlFor="friend-note-input">
                    Note (optional)
                  </label>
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
                {friendsList.map(([fid, entry]) => (
                  <div key={fid} className="list-row">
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
                ))}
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
              <label className="field-label" htmlFor="import-friends-input">
                Import Friends List (JSON file path or URL)
              </label>
              <div className="inline-form" style={{ marginTop: 6 }}>
                <div className="input-grow">
                  <input
                    id="import-friends-input"
                    type="text"
                    className="input"
                    value={importPathOrUrl}
                    onChange={(e) => setImportPathOrUrl(e.target.value)}
                    placeholder="https://.../friends.json or /path/to/friends.json"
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
                <label className="field-label" htmlFor="vault-invite-input">
                  Vault Invite Code
                </label>
                <input
                  id="vault-invite-input"
                  type="text"
                  className="input mono"
                  value={vaultCode}
                  onChange={(e) => setVaultCode(e.target.value)}
                  placeholder="EDOPRO-VAULT-..."
                />
              </div>
              <div className="inline-form">
                <div className="input-grow">
                  <input
                    type="text"
                    className="input"
                    value={vaultPackOverride}
                    onChange={(e) => setVaultPackOverride(e.target.value)}
                    placeholder="Pack key override (optional, e.g. creator/pack)"
                  />
                </div>
                <button
                  type="submit"
                  className="btn btn-primary btn-sm"
                  disabled={importingVault}
                >
                  <KeyRound size={14} />
                  <span>{importingVault ? "Importing..." : "Unlock Vault"}</span>
                </button>
              </div>
            </form>

            {lastVaultResult ? (
              <div className="callout callout-emerald" style={{ marginTop: 12 }}>
                <ShieldCheck size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  Unlocked{" "}
                  <strong className="mono">{lastVaultResult.pack_key}</strong> →{" "}
                  <span className="mono">
                    {lastVaultResult.owner}/{lastVaultResult.vault_repo}
                  </span>{" "}
                  ({lastVaultResult.has_token ? "read token included" : "public/CLI auth"})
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
                  <label className="field-label" htmlFor="trust-cid-input">
                    Opponent Creator ID
                  </label>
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
                  <label className="field-label" htmlFor="trust-name-input">
                    Display Name (optional)
                  </label>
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
                  <input
                    type="text"
                    className="input"
                    value={trustedNote}
                    onChange={(e) => setTrustedNote(e.target.value)}
                    placeholder="Optional note (e.g. Playtest partner)"
                  />
                </div>
                <button
                  type="submit"
                  className="btn btn-cyan btn-sm"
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
                        <span className="badge badge-emerald mono">{cid}</span>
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
