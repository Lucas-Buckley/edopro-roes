import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { studioApi, type StudioStatus } from "./api/client";
import { NavSidebar, type StudioTab } from "./components/NavSidebar";
import {
  ToastBanner,
  type ToastKind,
  type ToastMessage,
} from "./components/ToastBanner";
import { CreatorPublishPage } from "./pages/CreatorPublishPage";
import { FriendsTrustPage } from "./pages/FriendsTrustPage";
import { PacksPage } from "./pages/PacksPage";
import { PlayRoomPage } from "./pages/PlayRoomPage";
import { VisualEditorPage } from "./pages/VisualEditorPage";

export function App() {
  const [activeTab, setActiveTab] = useState<StudioTab>("packs");
  const [status, setStatus] = useState<StudioStatus | null>(null);
  const [serverVersion, setServerVersion] = useState("");
  const [roomActive, setRoomActive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [visualTarget, setVisualTarget] = useState<{
    workspaceKey?: string;
    passcode?: number;
  }>({});

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback(
    (kind: ToastKind, title: string, message?: string) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setToasts((prev) => [...prev.slice(-4), { id, kind, title, message }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 5500);
    },
    []
  );

  const handleToast = useCallback(
    (kind: "success" | "error" | "info", msg: string) => {
      notify(kind, msg);
    },
    [notify]
  );

  const handleOpenVisualEditor = useCallback(
    (workspaceKey: string, passcode: number) => {
      setVisualTarget({ workspaceKey, passcode });
      setActiveTab("visual");
    },
    []
  );

  const refreshStatus = useCallback(async () => {
    try {
      const nextStatus = await studioApi.getStatus();
      setStatus(nextStatus);
    } catch (err) {
      notify(
        "error",
        "Failed to load Studio status",
        err instanceof Error ? err.message : "Backend unreachable"
      );
    }
  }, [notify]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const [boot, st, room] = await Promise.all([
          studioApi.getBootstrap(),
          studioApi.getStatus(),
          studioApi.getRoomStatus(),
        ]);
        if (cancelled) return;
        setServerVersion(boot.version || "");
        setStatus(st);
        setRoomActive(Boolean(room.active));
      } catch (err) {
        if (!cancelled) {
          notify(
            "error",
            "Could not connect to Studio backend",
            err instanceof Error
              ? err.message
              : "Verify the local Studio server is running."
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [notify]);

  return (
    <div className="studio-shell">
      <NavSidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        status={status}
        roomActive={roomActive}
        serverVersion={serverVersion}
      />

      <main className="main-content">
        {loading && !status ? (
          <div className="panel" style={{ textAlign: "center", padding: 48 }}>
            <RefreshCw size={24} className="spin" color="var(--accent-cyan)" />
            <p style={{ color: "var(--text-secondary)", marginTop: 12 }}>
              Connecting to EDOPro Custom Studio...
            </p>
          </div>
        ) : null}

        {activeTab === "packs" && (
          <PacksPage
            status={status}
            loading={loading}
            onRefresh={refreshStatus}
            notify={notify}
          />
        )}

        {activeTab === "friends" && (
          <FriendsTrustPage
            status={status}
            onRefresh={refreshStatus}
            notify={notify}
          />
        )}

        {activeTab === "play" && (
          <PlayRoomPage
            status={status}
            onRefreshStatus={refreshStatus}
            onRoomActiveChange={setRoomActive}
            notify={notify}
          />
        )}

        {activeTab === "visual" && (
          <VisualEditorPage
            onToast={handleToast}
            activeWorkspaceKey={visualTarget.workspaceKey}
            activePasscode={visualTarget.passcode}
          />
        )}
        {activeTab === "creator" && (
          <CreatorPublishPage
            onToast={handleToast}
            onOpenVisualEditor={handleOpenVisualEditor}
          />
        )}
      </main>

      <ToastBanner toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default App;
