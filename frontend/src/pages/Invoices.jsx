import { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import { Archive, RefreshCw, ArrowRight } from "lucide-react";
import {
  archiveInvoice,
  extractErrorMessage,
  getInvoices,
} from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { formatDate, formatMoney } from "../utils/format";

export function Invoices({ notify }) {
  const [rows, setRows] = useState([]);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getInvoices(filter ? { status: filter } : undefined);
      setRows(data);
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load invoices"), "error");
    } finally {
      setLoading(false);
    }
  }, [filter, notify]);

  useEffect(() => {
    load();
  }, [load]);

  const onArchive = async (inv) => {
    try {
      await archiveInvoice(inv.id);
      notify(`Archived invoice ${inv.invoice_number || "#" + inv.id} (audit history preserved).`, "info");
      load();
    } catch (e) {
      notify(extractErrorMessage(e, "Archive failed"), "error");
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Invoices</h1>
          <p className="muted">All processed invoices with PO match status and soft-archive controls.</p>
        </div>
        <div className="btn-row">
          <select
            className="select-input"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="">All statuses</option>
            <option value="auto_approved">Auto-Approved</option>
            <option value="approved">Human Approved</option>
            <option value="needs_review">Needs Review</option>
            <option value="rejected">Rejected</option>
          </select>
          <button className="btn btn-secondary" onClick={load} disabled={loading}>
            <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
          </button>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Invoice No.</th>
                <th>Vendor</th>
                <th>Date</th>
                <th>PO Match</th>
                <th className="r">Tax</th>
                <th className="r">Total</th>
                <th>Source</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((inv) => (
                <tr key={inv.id}>
                  <td className="mono">
                    <strong>{inv.invoice_number || "—"}</strong>
                    {inv.filename_original && (
                      <div className="muted-xs">{inv.filename_original}</div>
                    )}
                  </td>
                  <td>{inv.vendor_name || "—"}</td>
                  <td>{formatDate(inv.invoice_date)}</td>
                  <td>
                    {inv.po_number ? (
                      <span className="mono">
                        {inv.po_number}{" "}
                        <span className="chip-sm">{inv.po_match_type}</span>
                      </span>
                    ) : (
                      <span className="muted-sm">None</span>
                    )}
                  </td>
                  <td className="r num">{formatMoney(inv.tax_total)}</td>
                  <td className="r num">
                    <strong>{formatMoney(inv.total)}</strong>
                  </td>
                  <td>
                    <span className="chip-sm">{inv.source_type || "text"}</span>
                    <span className="chip-sm">{inv.extraction_method || "rules"}</span>
                  </td>
                  <td>
                    <StatusBadge value={inv.status} />
                  </td>
                  <td className="r">
                    <div className="btn-row end">
                      <Link to={`/runs/${inv.run_id}`} className="btn btn-ghost btn-sm">
                        Run <ArrowRight size={13} />
                      </Link>
                      <button
                        className="btn btn-ghost btn-sm"
                        title="Archive invoice (preserves audit trail)"
                        onClick={() => onArchive(inv)}
                      >
                        <Archive size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {rows.length === 0 && (
                <tr>
                  <td colSpan="9" className="empty-cell">
                    No invoices match this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
