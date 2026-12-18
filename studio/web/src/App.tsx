import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  getStudioTransport,
  isWebMode,
  studioApi,
  type StudioStatus,
} from "./api/client";
import {
  BrowserWorkerTransport,
  type WebBootStatus,
} from "./api/workerTransport";
import { NavSidebar, type StudioTab } from "./components/NavSidebar";
import {
  ToastBanner,
  type ToastKind,
  type ToastMessage,
} from "./components/ToastBanner";
import { WebBootBanner } from "./components/WebBootBanner";
import { DebugModeProvider } from "./context/DebugModeContext";
import { CreatorPublishPage } from "./pages/CreatorPublishPage";
import { DeckBuilderPage } from "./pages/DeckBuilderPage";
import {
  DuelPage,
  type ActiveMultiplayerDuelSession,
  type CustomCardInspectorSeed,
} from "./pages/DuelPage";
import { FriendsTrustPage } from "./pages/FriendsTrustPage";
import { PacksPage } from "./pages/PacksPage";
import {
  PlayRoomPage,
  type CrossPlayDuelSession,
} from "./pages/PlayRoomPage";
import { SettingsPage } from "./pages/SettingsPage";
import { VisualEditorPage } from "./pages/VisualEditorPage";

const VALID_TABS: ReadonlySet<StudioTab> = new Set([
  "packs",
  "friends",
  "play",
  "decks",
  "duel",
  "visual",
  "creator",
  "settings",
]);

function parseInitialDeepLink(): {
  tab: StudioTab;
  roomInput: string;
} {
  if (typeof window === "undefined") {
    return { tab: "packs", roomInput: "" };
  }
  const params = new URLSearchParams(window.location.search);
  const rawRoom = (params.get("room") || "").trim();
  const rawSubscribe = (params.get("subscribe") || "").trim();
  const rawTab = (params.get("tab") || "").trim() as StudioTab;
  if (VALID_TABS.has(rawTab)) {
    return { tab: rawTab, roomInput: rawRoom };
  }
  if (rawRoom) {
    return { tab: "play", roomInput: rawRoom };
  }
  if (rawSubscribe) {
    return { tab: "packs", roomInput: "" };
  }
  return { tab: "packs", roomInput: "" };
}

function adaptCrossPlaySessionToDuelSession(
  session: CrossPlayDuelSession,
  onLeave: () => void
): ActiveMultiplayerDuelSession {
  const customCardsMap: Record<number, CustomCardInspectorSeed> = {};
  for (const manifest of session.stagedManifests || []) {
    for (const card of manifest.cards || []) {
      customCardsMap[card.passcode] = {
        name: card.name,
        desc: card.effectText,
        artUrl: card.artUrl ?? undefined,
        packId: manifest.packId,
        packKey: manifest.packKey,
        creatorId: manifest.creatorId,
        creatorAnchor: manifest.creatorAnchor,
        sourceUrl: manifest.sourceUrl,
        type: card.type,
        atk: card.atk,
        def: card.def,
        level: card.level,
        lscale: card.lscale,
        rscale: card.rscale,
        race: card.race,
        attribute: card.attribute,
        strings: card.strings,
      };
    }
  }
  for (const card of session.stagedOpponentCards || []) {
    if (!customCardsMap[card.passcode]) {
      customCardsMap[card.passcode] = {
        name: card.name,
        desc: card.effectText,
        artUrl: card.artUrl ?? undefined,
        type: card.type,
        atk: card.atk,
        def: card.def,
        level: card.level,
        lscale: card.lscale,
        rscale: card.rscale,
        race: card.race,
        attribute: card.attribute,
        strings: card.strings,
      };
    }
  }
  const playerNames: [string, string] =
    session.selfSeat === 0
      ? [session.playerName, session.opponentName]
      : [session.opponentName, session.playerName];
  return {
    mode: "multiplayer",
    roomClient: session.roomClient,
    localPlayer: session.selfSeat,
    playerNames,
    wasmHost: session.bridge ?? null,
    initialBoardState: session.initialBoardState,
    customCardsMap,
    onLeaveDuel: onLeave,
  };
}

export function App() {
  const webMode = isWebMode();
  const initialLink = parseInitialDeepLink();
  const [activeTab, setActiveTab] = useState<StudioTab>(initialLink.tab);
  const [initialRoomInput, setInitialRoomInput] = useState<string>(
    initialLink.roomInput
  );
  const [selectedDeckId, setSelectedDeckId] = useState<string>("");
  const [activeDuelSession, setActiveDuelSession] =
    useState<ActiveMultiplayerDuelSession | null>(null);
  const [status, setStatus] = useState<StudioStatus | null>(null);
  const [serverVersion, setServerVersion] = useState("");
  const [roomActive, setRoomActive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [bootReady, setBootReady] = useState<boolean>(() => !webMode);
  const [bootAttempt, setBootAttempt] = useState(0);
  const [debugMode, setDebugModeState] = useState(false);
  const [savingDebugMode, setSavingDebugMode] = useState(false);
  const [webBootState, setWebBootState] = useState<WebBootStatus | null>(() => {
    const t = getStudioTransport();
    return t instanceof BrowserWorkerTransport ? t.getBootStatus() : null;
  });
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

  const handleDeckNotify = useCallback(
    (message: string, tone?: "success" | "error" | "info") => {
      notify(tone ?? "info", message);
    },
    [notify]
  );

  const handlePlaytestDeck = useCallback((deckId: string) => {
    setSelectedDeckId(deckId);
    setActiveDuelSession(null);
    setActiveTab("duel");
  }, []);

  const handleHostWithDeck = useCallback((deckId: string) => {
    setSelectedDeckId(deckId);
    setActiveTab("play");
  }, []);

  const handleEnterMultiplayerDuel = useCallback(
    (session: CrossPlayDuelSession) => {
      const cleanup = () => {
        void session.onCleanup?.();
        setActiveDuelSession(null);
        setActiveTab("play");
      };
      setActiveDuelSession(adaptCrossPlaySessionToDuelSession(session, cleanup));
      setActiveTab("duel");
    },
    []
  );

  const refreshStatus = useCallback(async () => {
    try {
      const nextStatus = await studioApi.getStatus();
      setStatus(nextStatus);
      if (nextStatus?.settings && typeof nextStatus.settings.debug_mode === "boolean") {
        setDebugModeState(Boolean(nextStatus.settings.debug_mode));
      }
    } catch (err) {
      notify(
        "error",
        "Failed to load Studio status",
        err instanceof Error ? err.message : "Backend unreachable"
      );
    }
  }, [notify]);

  const handleBootRetry = useCallback(() => {
    setBootAttempt((n) => n + 1);
  }, []);

  useEffect(() => {
    const t = getStudioTransport();
    if (!(t instanceof BrowserWorkerTransport)) {
      return;
    }
    return t.onBootStatus(setWebBootState);
  }, []);

  const setDebugMode = useCallback(async (next: boolean) => {
    setSavingDebugMode(true);
    try {
      const res = await studioApi.updateSettings({ debug_mode: next });
      setDebugModeState(Boolean(res?.settings?.debug_mode ?? next));
      const st = await studioApi.getStatus();
      setStatus(st);
    } finally {
      setSavingDebugMode(false);
    }
  }, []);

  const debugContextValue = useMemo(
    () => ({
      debugMode,
      setDebugMode,
      savingDebugMode,
    }),
    [debugMode, setDebugMode, savingDebugMode]
  );

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        await getStudioTransport().ready();
        if (cancelled) return;
        setBootReady(true);
        const [boot, st, room] = await Promise.all([
          studioApi.getBootstrap(),
          studioApi.getStatus(),
          studioApi.getRoomStatus(),
        ]);
        if (cancelled) return;
        setServerVersion(boot.version || "");
        setStatus(st);
        setDebugModeState(Boolean(st?.settings?.debug_mode));
        setRoomActive(Boolean(room.active));
      } catch (err) {
        if (!cancelled) {
          const fallbackMsg = webMode
            ? "Could not load Studio in your browser."
            : "Could not reach Studio.";
          notify(
            "error",
            webMode
              ? "Unable to start Studio"
              : "Could not connect to Studio",
            debugMode && err instanceof Error
              ? err.message
              : fallbackMsg
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [bootAttempt, debugMode, notify, webMode]);

  return (
    <DebugModeProvider value={debugContextValue}>
      <div className="studio-shell">
        <NavSidebar
          activeTab={activeTab}
          onSelectTab={setActiveTab}
          status={status}
          roomActive={roomActive}
          serverVersion={serverVersion}
        />

        <main
          className="main-content"
          data-studio-runtime={webMode ? "web" : "desktop"}
          data-studio-boot-ready={bootReady && !loading ? "1" : "0"}
          data-studio-compat-loaded={status?.profile_compat_sha256 ? "1" : "0"}
          data-studio-official-db={webBootState?.webAssets?.cdbReady ? "1" : "0"}
          data-studio-ocgcore-wasm={webBootState?.webAssets?.wasmReady ? "1" : "0"}
          data-studio-debug-mode={debugMode ? "1" : "0"}
        >
          {webMode ? <WebBootBanner onRetry={handleBootRetry} /> : null}

        {!webMode && loading && !status ? (
          <div className="panel" style={{ textAlign: "center", padding: 48 }}>
            <RefreshCw size={24} className="spin" color="var(--accent-cyan)" />
            <p style={{ color: "var(--text-secondary)", marginTop: 12 }}>
              Connecting to EDOPro Custom Studio...
            </p>
          </div>
        ) : null}

        {bootReady && activeTab === "packs" && (
          <PacksPage
            status={status}
            loading={loading}
            onRefresh={refreshStatus}
            notify={notify}
          />
        )}

        {bootReady && activeTab === "friends" && (
          <FriendsTrustPage
            status={status}
            onRefresh={refreshStatus}
            notify={notify}
          />
        )}

        {bootReady && activeTab === "play" && (
          <PlayRoomPage
            status={status}
            onRefreshStatus={refreshStatus}
            onRoomActiveChange={setRoomActive}
            notify={notify}
            initialRoomInput={initialRoomInput}
            initialDeckId={selectedDeckId}
            onEnterDuel={(session) => {
              setInitialRoomInput("");
              handleEnterMultiplayerDuel(session as CrossPlayDuelSession);
            }}
          />
        )}

        {bootReady && activeTab === "decks" && (
          <DeckBuilderPage
            onPlaytestDeck={handlePlaytestDeck}
            onHostWithDeck={handleHostWithDeck}
            onRefresh={refreshStatus}
            notify={handleDeckNotify}
          />
        )}

        {bootReady && activeTab === "duel" && (
          <DuelPage
            status={status}
            activeSession={activeDuelSession}
            initialDeckId={selectedDeckId}
            onRefreshStatus={refreshStatus}
            notify={notify}
          />
        )}

        {bootReady && activeTab === "visual" && (
          <VisualEditorPage
            onToast={handleToast}
            activeWorkspaceKey={visualTarget.workspaceKey}
            activePasscode={visualTarget.passcode}
          />
        )}
        {bootReady && activeTab === "creator" && (
          <CreatorPublishPage
            onToast={handleToast}
            onOpenVisualEditor={handleOpenVisualEditor}
          />
        )}

        {bootReady && activeTab === "settings" && (
          <SettingsPage
            onRefreshStatus={refreshStatus}
            notify={notify}
          />
        )}
      </main>

      <ToastBanner toasts={toasts} onDismiss={dismissToast} />
    </div>
    </DebugModeProvider>
  );
}

export default App;
