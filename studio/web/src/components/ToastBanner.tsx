import {
  AlertTriangle,
  CheckCircle2,
  Info,
  X,
  XCircle,
} from "lucide-react";

export type ToastKind = "success" | "info" | "warning" | "error";

export interface ToastMessage {
  id: string;
  kind: ToastKind;
  title: string;
  message?: string;
}

interface ToastBannerProps {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}

function ToastIcon({ kind }: { kind: ToastKind }) {
  switch (kind) {
    case "success":
      return <CheckCircle2 size={17} color="var(--accent-emerald)" />;
    case "warning":
      return <AlertTriangle size={17} color="var(--accent-amber)" />;
    case "error":
      return <XCircle size={17} color="var(--accent-rose)" />;
    default:
      return <Info size={17} color="var(--accent-cyan)" />;
  }
}

export function ToastBanner({ toasts, onDismiss }: ToastBannerProps) {
  if (toasts.length === 0) return null;

  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast-item toast-${toast.kind}`}>
          <div className="toast-body">
            <span style={{ flexShrink: 0, marginTop: 2 }}>
              <ToastIcon kind={toast.kind} />
            </span>
            <div>
              <div className="toast-title">{toast.title}</div>
              {toast.message ? (
                <div className="toast-message">{toast.message}</div>
              ) : null}
            </div>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => onDismiss(toast.id)}
            aria-label="Dismiss notification"
            style={{ padding: "3px 5px" }}
          >
            <X size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
