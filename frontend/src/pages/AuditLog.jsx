import { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import { RefreshCw, ArrowRight } from "lucide-react";
import { extractErrorMessage, getAuditEvents } from "../api/client";
import { formatDateTime } from "../utils/format";

export function AuditLog({ notify }) {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setEvents(await getAuditEvents({ limit: 150 }));
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load audit events"), "error");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Audit Trail</h1>
          <p className="muted">
            Append-only log of every system decision, human review, and state transition.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={load} disabled={loading}>
          <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
        </button>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Time (IST)</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Invoice / Vendor</th>
                <th>Transition</th>
                <th>Details</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id}>
                  <td className="muted-sm">{formatDateTime(ev.created_at)}</td>
                  <td>
                    <span className="chip-sm">{ev.actor}</span>
                  </td>
                  <td className="mono">{ev.action}</td>
                  <td>
                    {ev.invoice_number || ev.invoice_id || ev.filename_original ? (
                      <>
                        <strong className="mono">
                          {ev.invoice_number ||
                            (ev.invoice_id ? `Invoice #${ev.invoice_id}` : ev.filename_original)}
                        </strong>
                        {ev.vendor_name && <div className="muted-xs">{ev.vendor_name}</div>}
                        {ev.filename_original &&
                          (ev.invoice_number || ev.invoice_id) && (
                            <div className="muted-xs">{ev.filename_original}</div>
                          )}
                      </>
                    ) : (
                      <span className="muted-sm">—</span>
                    )}
                  </td>
                  <td className="muted-sm">
                    {ev.from_status || "—"} → <strong>{ev.to_status || "—"}</strong>
                  </td>
                  <td className="truncate-cell muted-sm">
                    {ev.details?.comment || ev.details?.headline || JSON.stringify(ev.details)}
                  </td>
                  <td className="r">
                    {ev.run_id && (
                      <Link to={`/runs/${ev.run_id}`} className="btn btn-ghost btn-sm">
                        Run <ArrowRight size={13} />
                      </Link>
                    )}
                  </td>
                </tr>
              ))}
              {events.length === 0 && (
                <tr>
                  <td colSpan="7" className="empty-cell">
                    No audit events recorded yet.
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
