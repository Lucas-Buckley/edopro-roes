import {
  Blocks,
  Bug,
  Check,
  Copy,
  Layers,
  LayoutGrid,
  Package,
  Radio,
  Settings,
  Sparkles,
  Swords,
  Users,
} from "lucide-react";
import { useState } from "react";
import type { StudioStatus } from "../api/client";
import { useDebugMode } from "../context/DebugModeContext";

export type StudioTab =
  | "packs"
  | "friends"
  | "play"
  | "decks"
  | "duel"
  | "visual"
  | "creator"
  | "settings";

interface NavSidebarProps {
  activeTab: StudioTab;
  onSelectTab: (tab: StudioTab) => void;
  status: StudioStatus | null;
  roomActive: boolean;
  serverVersion: string;
}

export function NavSidebar({
  activeTab,
  onSelectTab,
  status,
  roomActive,
  serverVersion,
}: NavSidebarProps) {
  const { debugMode } = useDebugMode();
  const [copiedHash, setCopiedHash] = useState(false);

  const packCount = status?.subscription_count ?? 0;
  const friendsTrustCount =
    (status?.friend_count ?? 0) + (status?.trusted_creator_count ?? 0);
  const compatHash = status?.profile_compat_sha256 || "";

  const handleCopyHash = async () => {
    if (!compatHash) return;
    try {
      await navigator.clipboard.writeText(compatHash);
      setCopiedHash(true);
      setTimeout(() => setCopiedHash(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <aside className="sidebar">
      <div>
        <div className="brand-block">
          <div className="brand-icon">
            <Layers size={19} />
          </div>
          <div>
            <div className="brand-title">EDOPro Studio</div>
            <div className="brand-subtitle">
              <span>Custom Card Hub</span>
              {debugMode && serverVersion ? (
                <span className="mono" style={{ color: "var(--accent-cyan)" }}>
                  v{serverVersion}
                </span>
              ) : null}
            </div>
          </div>
        </div>

        <div className="nav-section-label">Player &amp; Multiplayer</div>
        <nav className="nav-list" aria-label="Player Navigation">
          <button
            type="button"
            className={`nav-item ${activeTab === "packs" ? "active" : ""}`}
            onClick={() => onSelectTab("packs")}
          >
            <span className="nav-item-left">
              <Package size={16} />
              <span className="nav-item-label">Custom Packs</span>
            </span>
            <span className="nav-pill">{packCount}</span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeTab === "friends" ? "active" : ""}`}
            onClick={() => onSelectTab("friends")}
          >
            <span className="nav-item-left">
              <Users size={16} />
              <span className="nav-item-label">Friends &amp; Trust</span>
            </span>
            <span className="nav-pill">{friendsTrustCount}</span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeTab === "play" ? "active" : ""}`}
            onClick={() => onSelectTab("play")}
          >
            <span className="nav-item-left">
              <Radio size={16} />
              <span className="nav-item-label">Play &amp; Host Room</span>
            </span>
            {roomActive ? (
              <span className="nav-pill nav-pill-live">LIVE</span>
            ) : null}
          </button>

          <button
            type="button"
            className={`nav-item ${activeTab === "decks" ? "active" : ""}`}
            onClick={() => onSelectTab("decks")}
          >
            <span className="nav-item-left">
              <LayoutGrid size={16} />
              <span className="nav-item-label">Deck Builder</span>
            </span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeTab === "duel" ? "active" : ""}`}
            onClick={() => onSelectTab("duel")}
          >
            <span className="nav-item-left">
              <Swords size={16} />
              <span className="nav-item-label">Duel Arena</span>
            </span>
          </button>
        </nav>

        <div className="nav-section-label" style={{ marginTop: 14 }}>
          Creator Tools
        </div>
        <nav className="nav-list" aria-label="Creator Navigation">
          <button
            type="button"
            className={`nav-item ${activeTab === "visual" ? "active" : ""}`}
            onClick={() => onSelectTab("visual")}
          >
            <span className="nav-item-left">
              <Blocks size={16} />
              <span className="nav-item-label">Visual Effect Studio</span>
            </span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeTab === "creator" ? "active" : ""}`}
            onClick={() => onSelectTab("creator")}
          >
            <span className="nav-item-left">
              <Sparkles size={16} />
              <span className="nav-item-label">Card Creator &amp; Publish</span>
            </span>
          </button>
        </nav>
      </div>

      <div className="sidebar-footer" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {debugMode ? (
          <button
            type="button"
            className="nav-debug-pill"
            onClick={() => onSelectTab("settings")}
            title="Debug Mode is enabled. Click to manage in Settings."
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <Bug size={13} />
              <span>Debug Mode</span>
            </span>
            <span style={{ fontSize: 10, opacity: 0.85 }}>ON</span>
          </button>
        ) : null}

        {debugMode ? (
          <div className="sidebar-meta-card">
            <div className="sidebar-meta-row">
              <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                Profile Compat
              </span>
              {compatHash ? (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={handleCopyHash}
                  title="Copy full compatibility hash"
                  style={{ padding: "2px 6px", fontSize: 11 }}
                >
                  {copiedHash ? <Check size={12} /> : <Copy size={12} />}
                  <span>{compatHash.slice(0, 10)}</span>
                </button>
              ) : (
                <span className="mono">--</span>
              )}
            </div>
            {status?.profile ? (
              <div className="sidebar-path" title={status.profile}>
                {status.profile}
              </div>
            ) : null}
          </div>
        ) : null}

        <button
          type="button"
          className={`nav-item ${activeTab === "settings" ? "active" : ""}`}
          onClick={() => onSelectTab("settings")}
          aria-label="Settings"
        >
          <span className="nav-item-left">
            <Settings size={16} />
            <span className="nav-item-label">Settings</span>
          </span>
        </button>
      </div>
    </aside>
  );
}
