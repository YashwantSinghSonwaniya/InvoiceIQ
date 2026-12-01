import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Loader2,
  Circle,
  MinusCircle,
} from "lucide-react";

const LABELS = {
  AUTO_APPROVED: { text: "Auto-Approved", cls: "badge-green" },
  auto_approved: { text: "Auto-Approved", cls: "badge-green" },
  approved: { text: "Approved", cls: "badge-green" },
  NEEDS_REVIEW: { text: "Needs Review", cls: "badge-amber" },
  needs_review: { text: "Needs Review", cls: "badge-amber" },
  REJECTED: { text: "Rejected", cls: "badge-red" },
  rejected: { text: "Rejected", cls: "badge-red" },
  blocked: { text: "Blocked", cls: "badge-red" },
  open: { text: "Open", cls: "badge-blue" },
  partially_invoiced: { text: "Partially Invoiced", cls: "badge-amber" },
  fully_invoiced: { text: "Fully Invoiced", cls: "badge-green" },
  closed: { text: "Closed", cls: "badge-slate" },
  queued: { text: "Queued", cls: "badge-slate" },
  running: { text: "Running", cls: "badge-blue" },
  completed: { text: "Completed", cls: "badge-slate" },
  failed: { text: "Failed", cls: "badge-red" },
};

export function StatusBadge({ value }) {
  const cfg = LABELS[value] || { text: value || "—", cls: "badge-slate" };
  return <span className={`badge ${cfg.cls}`}>{cfg.text}</span>;
}

export function StepIcon({ status, size = 18 }) {
  switch (status) {
    case "passed":
      return <CheckCircle2 size={size} className="icon-green" />;
    case "warning":
      return <AlertTriangle size={size} className="icon-amber" />;
    case "failed":
      return <XCircle size={size} className="icon-red" />;
    case "running":
      return <Loader2 size={size} className="icon-blue spin" />;
    case "skipped":
      return <MinusCircle size={size} className="icon-muted" />;
    default:
      return <Circle size={size} className="icon-muted" />;
  }
}
