import { useState } from "react";
import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  FileText,
  Scale,
  ShieldCheck,
  History,
  Send,
} from "lucide-react";
import { StatusBadge } from "./StatusBadge";
import { formatDate, formatDateTime, formatDuration, formatMoney } from "../utils/format";
import { extractErrorMessage, runFileUrl, submitReview } from "../api/client";

export function RunInspector({ run, steps = [], streaming, onReviewed, notify }) {
  const [tab, setTab] = useState("overview");
  const [comment, setComment] = useState("");
  const [reviewer, setReviewer] = useState("AP Analyst");
  const [submitting, setSubmitting] = useState(false);

  const stepMap = Object.fromEntries(steps.map((s) => [s.stage_key, s]));
  const normDetails = stepMap.normalize?.details || {};
  const valChecks = stepMap.validate?.details?.checks || [];
  const poDetails = stepMap.po_match?.details || stepMap.po_identify?.details || null;
  const extractDetails = stepMap.extract?.details || {};
  const invoice = run?.invoice || null;
  const sourceType = invoice?.source_type || stepMap.text_layer?.details?.source_type || "";
  const extractMethod = invoice?.extraction_method || extractDetails.method || "";

  const handleReview = async (action) => {
    if (!invoice) return;
    if (comment.trim().length < 3) {
      notify("Please enter a short review comment (at least 3 characters).", "warning");
      return;
    }
    setSubmitting(true);
    try {
      await submitReview(invoice.id, { action, comment: comment.trim(), reviewer: reviewer.trim() || "AP Analyst" });
      notify(`Invoice ${action === "approve" ? "approved" : "rejected"} and audit log updated.`, "success");
      setComment("");
      if (onReviewed) await onReviewed();
    } catch (e) {
      notify(extractErrorMessage(e, "Review submission failed"), "error");
    } finally {
      setSubmitting(false);
    }
  };

  const decisionTone =
    run?.decision === "AUTO_APPROVED"
      ? "decision-green"
      : run?.decision === "NEEDS_REVIEW"
      ? "decision-amber"
      : run?.decision === "REJECTED"
      ? "decision-red"
      : "decision-pending";

  return (
    <div className="inspector-col">
      {/* Decision banner */}
      <div className={`card decision-card ${decisionTone}`}>
        <div className="decision-top">
          <div className="decision-title-wrap">
            {run?.decision === "AUTO_APPROVED" && <CheckCircle2 size={24} className="icon-green" />}
            {run?.decision === "NEEDS_REVIEW" && <AlertTriangle size={24} className="icon-amber" />}
            {run?.decision === "REJECTED" && <XCircle size={24} className="icon-red" />}
            <div>
              <div className="decision-badges">
                <StatusBadge value={run?.decision || (streaming ? "running" : "queued")} />
                {invoice?.status && invoice.status !== run?.decision?.toLowerCase() && (
                  <span className="muted-sm">
                    Current status: <StatusBadge value={invoice.status} />
                  </span>
                )}
              </div>
              <h2>{run?.headline || (streaming ? "Processing invoice…" : "Awaiting decision")}</h2>
            </div>
          </div>
          {run?.duration_ms != null && (
            <span className="duration-pill">{formatDuration(run.duration_ms)}</span>
          )}
        </div>

        {run?.explanation && <p className="decision-explanation">{run.explanation}</p>}

        {run?.reasons && run.reasons.length > 0 && (
          <div className="rule-chips">
            {run.reasons.map((r, i) => (
              <span key={i} className={`rule-chip rule-${r.severity || "info"}`}>
                <strong>{r.rule_id}</strong> {r.code}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Inline Human Review Panel when in needs_review */}
      {invoice && invoice.status === "needs_review" && (
        <div className="card review-box">
          <div className="card-header">
            <div>
              <h3>Human Review Required</h3>
              <p className="muted-sm">
                This invoice was held by deterministic rules. Record your decision and rationale below.
              </p>
            </div>
          </div>
          <div className="review-form">
            <div className="form-row">
              <label>
                Reviewer
                <input
                  type="text"
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                  placeholder="AP Analyst"
                />
              </label>
              <label className="grow">
                Decision rationale (required)
                <input
                  type="text"
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  placeholder="e.g. Verified with procurement manager, approve partial overage…"
                />
              </label>
            </div>
            <div className="btn-row">
              <button
                className="btn btn-green"
                disabled={submitting}
                onClick={() => handleReview("approve")}
              >
                <Send size={14} /> Approve Invoice
              </button>
              <button
                className="btn btn-red"
                disabled={submitting}
                onClick={() => handleReview("reject")}
              >
                <XCircle size={14} /> Reject Invoice
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Inspector Tabs */}
      <div className="card">
        <div className="tabs">
          <button className={tab === "overview" ? "tab active" : "tab"} onClick={() => setTab("overview")}>
            <FileText size={15} /> Extracted & Matching
          </button>
          <button className={tab === "pdf" ? "tab active" : "tab"} onClick={() => setTab("pdf")}>
            <Scale size={15} /> Source PDF
          </button>
          <button className={tab === "audit" ? "tab active" : "tab"} onClick={() => setTab("audit")}>
            <History size={15} /> Audit Trail ({run?.audit_events?.length || 0})
          </button>
        </div>

        {tab === "overview" && (
          <div className="tab-body">
            {/* Extracted Invoice Data */}
            <section className="sub-section">
              <div className="sub-head">
                <h4>Extracted Invoice Data</h4>
                <div className="meta-chips">
                  {sourceType && (
                    <span className="chip">Source: {sourceType.toUpperCase()}</span>
                  )}
                  {extractMethod && (
                    <span className="chip">
                      Extractor:{" "}
                      {extractMethod === "llm"
                        ? "GEMINI AI"
                        : extractMethod === "none"
                        ? "NONE (FAILED)"
                        : "RULES"}
                    </span>
                  )}
                </div>
              </div>

              <div className="field-grid">
                <div className="field">
                  <span>Vendor</span>
                  <strong>{invoice?.vendor_name || normDetails.vendor_name || "—"}</strong>
                </div>
                <div className="field">
                  <span>GSTIN</span>
                  <strong className="mono">{invoice?.vendor_gstin || normDetails.vendor_gstin || "—"}</strong>
                </div>
                <div className="field">
                  <span>Invoice No.</span>
                  <strong className="mono">{invoice?.invoice_number || normDetails.invoice_number || "—"}</strong>
                </div>
                <div className="field">
                  <span>PO Reference</span>
                  <strong className="mono">
                    {invoice?.po_number || invoice?.po_number_raw || normDetails.po_number || "Not cited"}
                  </strong>
                </div>
                <div className="field">
                  <span>Invoice Date</span>
                  <strong>{formatDate(invoice?.invoice_date || normDetails.invoice_date)}</strong>
                </div>
                <div className="field">
                  <span>Due Date</span>
                  <strong>{formatDate(invoice?.due_date || normDetails.due_date)}</strong>
                </div>
                <div className="field">
                  <span>Subtotal</span>
                  <strong className="num">{formatMoney(invoice?.subtotal ?? normDetails.subtotal)}</strong>
                </div>
                {Number(invoice?.discount ?? normDetails.discount ?? 0) > 0 && (
                  <div className="field">
                    <span>Discount</span>
                    <strong className="num">
                      −{formatMoney(invoice?.discount ?? normDetails.discount)}
                    </strong>
                  </div>
                )}
                {Number(invoice?.discount ?? normDetails.discount ?? 0) > 0 && (
                  <div className="field">
                    <span>Taxable Amount</span>
                    <strong className="num">
                      {formatMoney(invoice?.taxable_amount ?? normDetails.taxable_amount)}
                    </strong>
                  </div>
                )}
                <div className="field">
                  <span>Tax {invoice?.tax_inclusive ? "(incl.)" : ""}</span>
                  <strong className="num">{formatMoney(invoice?.tax_total ?? normDetails.tax_total)}</strong>
                </div>
                <div className="field field-total">
                  <span>Grand Total</span>
                  <strong className="num">{formatMoney(invoice?.total ?? normDetails.total)}</strong>
                </div>
              </div>

              {invoice?.lines && invoice.lines.length > 0 && (
                <div className="mini-table-wrap">
                  <table className="mini-table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Description</th>
                        <th className="r">Qty</th>
                        <th className="r">Rate</th>
                        <th className="r">Amount</th>
                      </tr>
                    </thead>
                    <tbody>
                      {invoice.lines.map((li) => (
                        <tr key={li.line_no}>
                          <td>{li.line_no}</td>
                          <td>{li.description}</td>
                          <td className="r num">{li.quantity ?? "—"}</td>
                          <td className="r num">{formatMoney(li.unit_price)}</td>
                          <td className="r num">{formatMoney(li.amount)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* PO Match & Tolerance */}
            {poDetails && poDetails.po_number && (
              <section className="sub-section">
                <div className="sub-head">
                  <h4>Purchase Order Match</h4>
                  <span className="chip">{poDetails.match_type || "matched"}</span>
                </div>
                <div className="field-grid">
                  <div className="field">
                    <span>PO Number</span>
                    <strong className="mono">{poDetails.po_number}</strong>
                  </div>
                  <div className="field">
                    <span>PO Total</span>
                    <strong className="num">{formatMoney(poDetails.po_amount)}</strong>
                  </div>
                  <div className="field">
                    <span>Invoiced Before</span>
                    <strong className="num">{formatMoney(poDetails.invoiced_before)}</strong>
                  </div>
                  <div className="field">
                    <span>Remaining Balance</span>
                    <strong className="num">{formatMoney(poDetails.remaining_before)}</strong>
                  </div>
                  <div className="field">
                    <span>This Invoice</span>
                    <strong className="num">{formatMoney(poDetails.invoice_amount)}</strong>
                  </div>
                  <div className="field">
                    <span>Tolerance</span>
                    <strong>
                      {poDetails.tolerance_pct != null ? `≤ ${poDetails.tolerance_pct}%` : "—"}
                    </strong>
                  </div>
                </div>
                {poDetails.po_amount > 0 && (() => {
                  const poAmt = Number(poDetails.po_amount);
                  const prevAmt = Number(poDetails.invoiced_before || 0);
                  const curAmt = Number(poDetails.invoice_amount || 0);
                  const totalPct = Math.round(((prevAmt + curAmt) / poAmt) * 1000) / 10;
                  const prevBar = Math.min(100, (prevAmt / poAmt) * 100);
                  const curBar = Math.min(100 - prevBar, (curAmt / poAmt) * 100);
                  return (
                    <div className="po-bar-wrap">
                      <div className="po-bar-labels">
                        <span>PO Utilisation</span>
                        <span className="num">
                          {totalPct}% of {formatMoney(poAmt)}
                          {totalPct > 100 && poDetails.within_tolerance && (
                            <span className="chip-sm">within tolerance</span>
                          )}
                        </span>
                      </div>
                      <div className="progress-track">
                        <div className="progress-fill fill-blue" style={{ width: `${prevBar}%` }} />
                        <div
                          className={`progress-fill ${
                            poDetails.within_tolerance === false ? "fill-red" : "fill-green"
                          }`}
                          style={{ width: `${curBar}%` }}
                        />
                      </div>
                    </div>
                  );
                })()}
              </section>
            )}

            {/* Validation Checklist */}
            {valChecks.length > 0 && (
              <section className="sub-section">
                <div className="sub-head">
                  <h4>
                    <ShieldCheck size={15} /> Validation Checklist
                  </h4>
                </div>
                <ul className="checklist">
                  {valChecks.map((c, idx) => (
                    <li key={idx} className={`check-row check-${c.status}`}>
                      <span className="check-name">{c.check}</span>
                      <span className="check-detail">{c.detail}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}

        {tab === "pdf" && (
          <div className="tab-body">
            {run?.has_file ? (
              <iframe
                title="Invoice PDF"
                src={runFileUrl(run.id)}
                className="pdf-frame"
              />
            ) : (
              <p className="empty-note">Source PDF is not available for preview.</p>
            )}
          </div>
        )}

        {tab === "audit" && (
          <div className="tab-body">
            {run?.audit_events?.length ? (
              <table className="mini-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Actor</th>
                    <th>Action</th>
                    <th>Transition</th>
                  </tr>
                </thead>
                <tbody>
                  {run.audit_events.map((ev) => (
                    <tr key={ev.id}>
                      <td>{formatDateTime(ev.created_at)}</td>
                      <td>{ev.actor}</td>
                      <td className="mono">{ev.action}</td>
                      <td>
                        {ev.from_status || "—"} → <strong>{ev.to_status || "—"}</strong>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="empty-note">Audit events will appear once processing completes.</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
