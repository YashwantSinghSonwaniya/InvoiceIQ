import { CheckCircle2, AlertTriangle, XCircle, X } from "lucide-react";

export function ToastContainer({ toasts, onDismiss }) {
  if (!toasts.length) return null;
  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast-${t.type || "info"}`}>
          {t.type === "success" && <CheckCircle2 size={16} />}
          {t.type === "error" && <XCircle size={16} />}
          {t.type === "warning" && <AlertTriangle size={16} />}
          <span>{t.message}</span>
          <button className="toast-close" onClick={() => onDismiss(t.id)} aria-label="Dismiss">
            <X size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
