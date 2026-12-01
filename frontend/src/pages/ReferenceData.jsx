import { useEffect, useState, useCallback } from "react";
import { RefreshCw } from "lucide-react";
import {
  extractErrorMessage,
  getPurchaseOrders,
  getVendors,
} from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { formatMoney } from "../utils/format";

export function ReferenceData({ notify }) {
  const [vendors, setVendors] = useState([]);
  const [pos, setPos] = useState([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [v, p] = await Promise.all([getVendors(), getPurchaseOrders()]);
      setVendors(v);
      setPos(p);
    } catch (e) {
      notify(extractErrorMessage(e, "Failed to load procurement data"), "error");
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
          <h1>Vendors & Purchase Orders</h1>
          <p className="muted">
            Procurement master data used for vendor verification, PO matching, and split-billing balance checks.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={load} disabled={loading}>
          <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
        </button>
      </div>

      <section className="card">
        <div className="card-header">
          <div>
            <h3>Purchase Orders ({pos.length})</h3>
            <p className="muted-sm">Remaining balance updates automatically as invoices are approved</p>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>PO Number</th>
                <th>Vendor</th>
                <th>Description</th>
                <th className="r">PO Amount</th>
                <th className="r">Invoiced</th>
                <th className="r">Remaining</th>
                <th>Utilisation</th>
                <th>Tolerance</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {pos.map((po) => (
                <tr key={po.id}>
                  <td className="mono">
                    <strong>{po.po_number}</strong>
                  </td>
                  <td>{po.vendor_name}</td>
                  <td className="muted-sm">{po.description}</td>
                  <td className="r num">{formatMoney(po.amount)}</td>
                  <td className="r num">{formatMoney(po.invoiced_amount)}</td>
                  <td className="r num">
                    <strong>{formatMoney(po.remaining_amount)}</strong>
                  </td>
                  <td style={{ minWidth: 130 }}>
                    <div className="progress-track">
                      <div
                        className={`progress-fill ${
                          po.utilisation_pct >= 100 ? "fill-green" : "fill-blue"
                        }`}
                        style={{ width: `${Math.min(100, po.utilisation_pct)}%` }}
                      />
                    </div>
                    <span className="muted-xs num">
                      {po.utilisation_pct}%
                      {po.has_approved_overage && (
                        <> · +{formatMoney(po.overage_amount)} within tol.</>
                      )}
                    </span>
                  </td>
                  <td className="muted-sm">
                    {po.tolerance_pct}% (cap {formatMoney(po.tolerance_abs)})
                  </td>
                  <td>
                    <StatusBadge value={po.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="card-header">
          <div>
            <h3>Vendor Master ({vendors.length})</h3>
            <p className="muted-sm">Invoices from unlisted or blocked vendors are automatically rejected</p>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Vendor Name</th>
                <th>GSTIN</th>
                <th>Aliases</th>
                <th>POs</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {vendors.map((v) => (
                <tr key={v.id}>
                  <td>
                    <strong>{v.name}</strong>
                  </td>
                  <td className="mono">{v.gstin || "—"}</td>
                  <td className="muted-sm">{(v.aliases || []).join(", ") || "—"}</td>
                  <td className="num">{v.po_count}</td>
                  <td>
                    <StatusBadge value={v.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
