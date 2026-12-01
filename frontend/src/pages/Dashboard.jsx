import { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  CheckCircle2,
  AlertTriangle,
  IndianRupee,
  Play,
  RefreshCw,
  ArrowRight,
} from "lucide-react";
import {
  PieChart,
  Pie,
  Cell,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { getAnalytics, getRuns, extractErrorMessage } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { formatDateTime, formatDuration, formatMoney } from "../utils/format";

const PIE_COLORS = {
  AUTO_APPROVED: "#16a34a",
  APPROVED: "#0f766e",
  NEEDS_REVIEW: "#d97706",
  REJECTED: "#dc2626",
};

export function Dashboard({ notify }) {
  const [stats, setStats] = useState(null);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, r] = await Promise.all([getAnalytics(), getRuns({ limit: 12 })]);
      setStats(s);
      setRuns(r);
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load dashboard"), "error");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const pieData = (stats?.by_status || stats?.by_decision || []).filter((d) => d.value > 0);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>AP Automation Dashboard</h1>
          <p className="muted">
            Live overview of automated invoice runs, exception queues, and PO utilisation.
          </p>
        </div>
        <div className="btn-row">
          <button className="btn btn-secondary" onClick={load} disabled={loading}>
            <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
          </button>
          <Link to="/process" className="btn btn-primary">
            <Play size={15} /> Process Invoice
          </Link>
        </div>
      </div>

      {/* KPI Cards */}
      <section className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Processed Runs</span>
            <Activity size={18} className="icon-blue" />
          </div>
          <div className="kpi-val num">{stats?.total_runs ?? 0}</div>
          <div className="kpi-sub">
            Avg runtime {formatDuration(stats?.avg_duration_ms ?? 0)}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Auto-Approval Rate</span>
            <CheckCircle2 size={18} className="icon-green" />
          </div>
          <div className="kpi-val num">{stats?.auto_approval_rate ?? 0}%</div>
          <div className="kpi-sub">
            {stats?.auto_approved ?? 0} auto · {stats?.needs_review_historical_runs ?? 0} review ·{" "}
            {stats?.rejected_runs ?? 0} rejected (runs)
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Open Exceptions</span>
            <AlertTriangle size={18} className="icon-amber" />
          </div>
          <div className="kpi-val num">{stats?.open_exceptions ?? 0}</div>
          <div className="kpi-sub">
            <Link to="/review" className="inline-link">
              Open Review Queue <ArrowRight size={12} />
            </Link>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Approved AP Spend</span>
            <IndianRupee size={18} className="icon-blue" />
          </div>
          <div className="kpi-val num">{formatMoney(stats?.total_spend_approved ?? 0)}</div>
          <div className="kpi-sub">
            Tax included/added: {formatMoney(stats?.total_tax_approved ?? 0)}
          </div>
        </div>
      </section>

      {/* Middle grid: Decision Breakdown + PO Utilisation */}
      <section className="two-col">
        <div className="card">
          <div className="card-header">
            <div>
              <h3>Active Invoice Statuses</h3>
              <p className="muted-sm">Current non-archived invoice outcomes (matches Review Queue)</p>
            </div>
          </div>
          {pieData.length > 0 ? (
            <div className="chart-wrap">
              <ResponsiveContainer width="100%" height={220}>
                <PieChart>
                  <Pie
                    data={pieData}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={56}
                    outerRadius={86}
                    paddingAngle={3}
                  >
                    {pieData.map((d) => (
                      <Cell key={d.key} fill={PIE_COLORS[d.key] || "#64748b"} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
              <div className="legend-row">
                {pieData.map((d) => (
                  <span key={d.key} className="legend-item">
                    <i style={{ background: PIE_COLORS[d.key] }} />
                    {d.name}: <strong>{d.value}</strong>
                  </span>
                ))}
              </div>
            </div>
          ) : (
            <div className="empty-box">
              No runs yet.{" "}
              <Link to="/process" className="inline-link">
                Run a sample invoice
              </Link>{" "}
              to see live metrics.
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3>Purchase Order Utilisation</h3>
              <p className="muted-sm">Live remaining balance across open POs</p>
            </div>
            <Link to="/reference" className="inline-link">
              All POs <ArrowRight size={13} />
            </Link>
          </div>
          <div className="po-list">
            {(stats?.po_utilisation || []).slice(0, 5).map((po) => (
              <div key={po.po_number} className="po-item">
                <div className="po-item-top">
                  <div>
                    <strong className="mono">{po.po_number}</strong>
                    <span className="muted-sm"> · {po.vendor}</span>
                  </div>
                  <span className="num muted-sm">
                    {formatMoney(po.invoiced)} / {formatMoney(po.amount)} ({po.utilisation_pct}%)
                    {po.has_approved_overage && (
                      <span className="chip-sm" title="Approved within configured PO tolerance">
                        +{formatMoney(po.overage_amount)} within tol.
                      </span>
                    )}
                  </span>
                </div>
                <div className="progress-track">
                  <div
                    className={`progress-fill ${
                      po.utilisation_pct >= 100
                        ? "fill-green"
                        : po.utilisation_pct > 0
                        ? "fill-blue"
                        : "fill-slate"
                    }`}
                    style={{ width: `${Math.min(100, po.utilisation_pct)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Recent Runs Table */}
      <section className="card">
        <div className="card-header">
          <div>
            <h3>Recent Processing Runs</h3>
            <p className="muted-sm">
              Every upload — including rejections and exceptions — is persisted step by step
            </p>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>File</th>
                <th>Decision</th>
                <th>Headline</th>
                <th>Duration</th>
                <th>Started</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.id.slice(0, 8)}</td>
                  <td>
                    <strong>{r.filename_original}</strong>
                    {r.source === "sample" && <span className="chip-sm">sample</span>}
                  </td>
                  <td>
                    <StatusBadge value={r.final_status || r.decision || r.status} />
                    {r.decision === "NEEDS_REVIEW" &&
                      (r.invoice_status === "approved" || r.invoice_status === "rejected") && (
                        <div className="muted-xs" style={{ marginTop: 2 }}>
                          System: Needs Review
                        </div>
                      )}
                  </td>
                  <td className="truncate-cell">{r.headline || "—"}</td>
                  <td className="num">{formatDuration(r.duration_ms)}</td>
                  <td className="muted-sm">{formatDateTime(r.created_at)}</td>
                  <td className="r">
                    <Link to={`/runs/${r.id}`} className="btn btn-ghost btn-sm">
                      Inspect <ArrowRight size={13} />
                    </Link>
                  </td>
                </tr>
              ))}
              {runs.length === 0 && (
                <tr>
                  <td colSpan="7" className="empty-cell">
                    No processing runs yet. Click <strong>Process Invoice</strong> to run your first invoice.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
