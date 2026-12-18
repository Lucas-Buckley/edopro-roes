import { AlertTriangle, Database, Globe, RefreshCw, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { getStudioTransport } from "../api/client";
import {
  BrowserWorkerTransport,
  type WebBootStage,
  type WebBootStatus,
} from "../api/workerTransport";
import { useDebugMode } from "../context/DebugModeContext";

const STAGE_LABELS: Record<WebBootStage, string> = {
  idle: "Idle",
  starting: "Initializing",
  pyodide: "Pyodide WASM",
  packages: "SQLite Runtime",
  runtime: "Studio Bundle",
  vfs: "IndexedDB VFS",
  assets: "Official Assets",
  bridges: "Worker Bridges",
  ready: "Ready",
  error: "Boot Error",
};

interface WebBootBannerProps {
  onRetry?: () => void;
}

export function WebBootBanner({ onRetry }: WebBootBannerProps) {
  const { debugMode } = useDebugMode();
  const transport = getStudioTransport();
  const workerTransport =
    transport instanceof BrowserWorkerTransport ? transport : null;

  const [bootStatus, setBootStatus] = useState<WebBootStatus | null>(() =>
    workerTransport ? workerTransport.getBootStatus() : null
  );

  useEffect(() => {
    if (!workerTransport) {
      setBootStatus(null);
      return;
    }
    return workerTransport.onBootStatus(setBootStatus);
  }, [workerTransport]);

  if (!workerTransport || !bootStatus) {
    return null;
  }

  const handleRetry = () => {
    void workerTransport.retryBoot().then(
      () => onRetry?.(),
      () => undefined
    );
  };

  if (bootStatus.error) {
    return (
      <section className="web-boot-panel is-error" role="alert">
        <div className="web-boot-header">
          <div className="web-boot-title-row">
            <AlertTriangle size={18} color="var(--accent-rose)" />
            <span>Browser Studio Failed to Boot</span>
          </div>
          <span className="web-boot-stage-badge is-error">
            {STAGE_LABELS[bootStatus.stage] || "Error"}
          </span>
        </div>
        <p className="web-boot-message">{bootStatus.error}</p>
        <div className="web-boot-actions">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={handleRetry}
          >
            <RefreshCw size={14} />
            <span>Retry Boot</span>
          </button>
        </div>
      </section>
    );
  }

  if (!bootStatus.ready) {
    const pct = Math.max(0, Math.min(100, bootStatus.pct));
    return (
      <section
        className="web-boot-panel"
        role="status"
        aria-live="polite"
        aria-label="Browser Studio boot progress"
      >
        <div className="web-boot-header">
          <div className="web-boot-title-row">
            <RefreshCw size={17} className="spin" color="var(--accent-cyan)" />
            <span>
              {debugMode
                ? "Booting Browser Studio Runtime"
                : "Starting EDOPro Studio..."}
            </span>
          </div>
          <div className="web-boot-meta">
            {debugMode ? (
              <span className="web-boot-stage-badge">
                {STAGE_LABELS[bootStatus.stage] || bootStatus.stage}
              </span>
            ) : null}
            <span className="mono web-boot-pct">{pct}%</span>
          </div>
        </div>
        <div className="web-boot-progress-track" aria-hidden="true">
          <div
            className="web-boot-progress-fill"
            style={{ width: `${pct}%` }}
          />
        </div>
        {debugMode ? (
          <p className="web-boot-message">{bootStatus.message}</p>
        ) : null}
      </section>
    );
  }

  if (!debugMode) {
    return null;
  }

  return (
    <div className="web-mode-bar" role="status" aria-label="Browser runtime status">
      <span className="web-mode-pill">
        <Globe size={13} />
        <span>Web Mode · Local Browser Storage</span>
      </span>
      <div className="web-mode-badges">
        <span className="web-mode-chip">
          <Database size={12} />
          <span>
            {bootStatus.storageInfo?.persisted ? "IndexedDB Persisted" : "IndexedDB"}
          </span>
        </span>
        {bootStatus.webAssets?.cdbReady ? (
          <span className="web-mode-chip is-emerald">
            <ShieldCheck size={12} />
            <span>Official DB</span>
          </span>
        ) : null}
        {bootStatus.webAssets?.wasmReady ? (
          <span className="web-mode-chip is-cyan">
            <span>ocgcore WASM</span>
          </span>
        ) : null}
      </div>
    </div>
  );
}
