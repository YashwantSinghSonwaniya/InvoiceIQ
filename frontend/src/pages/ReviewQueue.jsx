import { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, XCircle, RefreshCw, ArrowRight } from "lucide-react";
import {
  extractErrorMessage,
  getInvoices,
  submitReview,
} from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { formatDate, formatMoney } from "../utils/format";

export function ReviewQueue({ notify }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [comments, setComments] = useState({});
  const [reviewer, setReviewer] = useState("AP Analyst");
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getInvoices({ status: "needs_review" });
      setItems(data);
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load review queue"), "error");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const act = async (inv, action) => {
    const comment = (comments[inv.id] || "").trim();
    if (comment.length < 3) {
      notify("Please enter a short review rationale (at least 3 characters).", "warning");
      return;
    }
    setBusyId(inv.id);
    try {
      await submitReview(inv.id, { action, comment, reviewer: reviewer.trim() || "AP Analyst" });
      notify(`Invoice ${inv.invoice_number || "#" + inv.id} ${action === "approve" ? "approved" : "rejected"}.`, "success");
      await load();
    } catch (e) {
      notify(extractErrorMessage(e, "Could not submit review"), "error");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Human Review Queue</h1>
          <p className="muted">
            Exceptions held by deterministic validation or tolerance rules. Every action requires a rationale and is logged.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={load} disabled={loading}>
          <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
        </button>
      </div>

      {items.length === 0 ? (
        <div className="card empty-box">
          <CheckCircle2 size={28} className="icon-green" />
          <h3>All caught up</h3>
          <p className="muted-sm">No invoices currently require manual review.</p>
        </div>
      ) : (
        <div className="review-list">
          {items.map((inv) => (
            <div key={inv.id} className="card review-card">
              <div className="review-card-top">
                <div>
                  <div className="decision-badges">
                    <StatusBadge value={inv.status} />
                    <span className="mono muted-sm">Invoice #{inv.id}</span>
                    {inv.filename_original && (
                      <span className="chip">{inv.filename_original}</span>
                    )}
                    {inv.po_number && <span className="chip">PO: {inv.po_number}</span>}
                  </div>
                  <h3>
                    {inv.vendor_name || "Unknown Vendor"} —{" "}
                    <span className="mono">{inv.invoice_number || "No Invoice #"}</span>
                  </h3>
                  <p className="muted-sm">
                    Date: {formatDate(inv.invoice_date)} · Total:{" "}
                    <strong className="num">{formatMoney(inv.total)}</strong>
                  </p>
                </div>
                <Link to={`/runs/${inv.run_id}`} className="btn btn-ghost btn-sm">
                  Inspect Run <ArrowRight size={14} />
                </Link>
              </div>

              <div className="review-form">
                <div className="form-row">
                  <label>
                    Reviewer
                    <input
                      type="text"
                      value={reviewer}
                      onChange={(e) => setReviewer(e.target.value)}
                    />
                  </label>
                  <label className="grow">
                    Review rationale (required)
                    <input
                      type="text"
                      value={comments[inv.id] || ""}
                      onChange={(e) =>
                        setComments((prev) => ({ ...prev, [inv.id]: e.target.value }))
                      }
                      placeholder="Explain why you are approving or rejecting this exception…"
                    />
                  </label>
                </div>
                <div className="btn-row">
                  <button
                    className="btn btn-green"
                    disabled={busyId === inv.id}
                    onClick={() => act(inv, "approve")}
                  >
                    <CheckCircle2 size={14} /> Approve
                  </button>
                  <button
                    className="btn btn-red"
                    disabled={busyId === inv.id}
                    onClick={() => act(inv, "reject")}
                  >
                    <XCircle size={14} /> Reject
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
