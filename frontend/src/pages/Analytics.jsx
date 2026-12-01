import { useEffect, useState, useCallback } from "react";
import { RefreshCw } from "lucide-react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import { extractErrorMessage, getAnalytics } from "../api/client";
import { formatMoney } from "../utils/format";

export function Analytics({ notify }) {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setStats(await getAnalytics());
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load analytics"), "error");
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
          <h1>AP Analytics</h1>
          <p className="muted">
            Operational throughput, exception drivers, and approved vendor spend.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={load} disabled={loading}>
          <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
        </button>
      </div>

      <section className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Completed Runs</span>
          </div>
          <div className="kpi-val num">{stats?.total_runs ?? 0}</div>
          <div className="kpi-sub">
            {stats?.auto_approved ?? 0} auto · {stats?.needs_review_historical_runs ?? 0} review ·{" "}
            {stats?.rejected_runs ?? 0} rejected (initial run decisions)
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Auto-Approval Rate</span>
          </div>
          <div className="kpi-val num">{stats?.auto_approval_rate ?? 0}%</div>
          <div className="kpi-sub">
            Auto-approved runs / completed runs ({stats?.open_exceptions ?? 0} open exceptions)
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Approved AP Spend</span>
          </div>
          <div className="kpi-val num">{formatMoney(stats?.total_spend_approved ?? 0)}</div>
          <div className="kpi-sub">Approved & auto-approved payables</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Approved Tax Total</span>
          </div>
          <div className="kpi-val num">{formatMoney(stats?.total_tax_approved ?? 0)}</div>
          <div className="kpi-sub">CGST + SGST + IGST</div>
        </div>
      </section>

      <section className="two-col">
        <div className="card">
          <div className="card-header">
            <div>
              <h3>Top Exception & Rejection Drivers</h3>
              <p className="muted-sm">Rules triggered most frequently</p>
            </div>
          </div>
          {stats?.top_exception_reasons?.length ? (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart
                data={stats.top_exception_reasons}
                layout="vertical"
                margin={{ left: 20, right: 20, top: 8, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis type="number" allowDecimals={false} />
                <YAxis type="category" dataKey="label" width={140} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" fill="#2563eb" radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div className="empty-box">No exceptions recorded yet.</div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3>Approved Spend by Vendor</h3>
              <p className="muted-sm">Total INR approved per supplier</p>
            </div>
          </div>
          {stats?.vendor_spend?.length ? (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart
                data={stats.vendor_spend}
                margin={{ left: 10, right: 20, top: 8, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="vendor" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip formatter={(v) => formatMoney(v)} />
                <Bar dataKey="amount" fill="#0f766e" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div className="empty-box">No approved spend yet.</div>
          )}
        </div>
      </section>
    </div>
  );
}
