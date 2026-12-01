import { useEffect, useState } from "react";
import axios from "axios";
import {
  LayoutDashboard,
  FileText,
  Upload,
  TrendingUp,
  Trash2,
  RefreshCw,
  Receipt,
  IndianRupee,
  Calculator,
} from "lucide-react";

const API = "http://127.0.0.1:8000";

export default function App() {
  const [invoices, setInvoices] = useState([]);
  const [analytics, setAnalytics] = useState({});
  const [auditLogs, setAuditLogs] = useState([]);
  const [matchResults, setMatchResults] = useState({});
  const [loading, setLoading] = useState(false);
  const [activePage, setActivePage] = useState("Dashboard");

  const loadData = async () => {
    try {
      const [inv, stats, logs] = await Promise.all([
        axios.get(`${API}/api/invoices`),
        axios.get(`${API}/api/analytics`),
        axios.get(`${API}/api/audit-logs`),
      ]);

      setInvoices(inv.data);
      setAnalytics(stats.data);
      setAuditLogs(logs.data);
    } catch (e) {
  console.error("Refresh failed:", e);
  alert(
    e.response?.data?.detail ||
    "Unable to refresh data. Check backend connection."
  );
}
  };

  useEffect(() => {
    loadData();
  }, []);

  const upload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;

    setLoading(true);
    const data = new FormData();
    data.append("file", file);

    try {
      await axios.post(`${API}/api/invoices`, data);
      await loadData();
      alert("Invoice uploaded successfully!");
    } catch (err) {
      alert(err.response?.data?.detail || "Upload failed");
    }

    setLoading(false);
    e.target.value = "";
  };

  const remove = async (id) => {
    if (!confirm("Delete this invoice?")) return;

    try {
      await axios.delete(`${API}/api/invoices/${id}`);
      await loadData();
    } catch (err) {
      alert("Unable to delete invoice");
    }
  };

  const updateStatus = async (id, action) => {
    try {
      await axios.put(`${API}/api/invoices/${id}/${action}`);
      await loadData();
      const actionText =
  action === "approve" ? "approved" : "rejected";

alert(`Invoice ${actionText} successfully!`);
    } catch (err) {
      alert(err.response?.data?.detail || "Unable to update invoice");
    }
  };

  const matchPO = async (id) => {
    try {
      const res = await axios.get(`${API}/api/invoices/${id}/match-po`);

      setMatchResults((prev) => ({
        ...prev,
        [id]: res.data,
      }));
    } catch (err) {
      alert(err.response?.data?.detail || "PO matching failed");
    }
  };

  const money = (n) =>
    new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency: "INR",
    }).format(n || 0);

  const renderTable = (data) => (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Invoice</th>
            <th>Vendor</th>
            <th>Invoice No.</th>
            <th>Date</th>
            <th>Amount</th>
            <th>Discount</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {data.map((inv) => (
            <tr key={inv.id}>
              <td>{inv.filename}</td>
              <td>{inv.vendor}</td>
              <td>{inv.invoice_number}</td>
              <td>{inv.invoice_date}</td>
              <td>{money(inv.total)}</td>
              <td>{money(inv.discount)}</td>
              <td>
                <span className="status">{inv.status}</span>
              </td>
              <td>
                <button
                  className="action-btn match-btn"
                  onClick={() => matchPO(inv.id)}
                >
                  Match PO
                </button>
                {inv.status !== "Approved" && inv.status !== "Rejected" && (
                  <>
                    <button
                      className="action-btn approve-btn"
                      onClick={() => updateStatus(inv.id, "approve")}
                    >
                      Approve
                    </button>

                    <button
                      className="action-btn reject-btn"
                      onClick={() => updateStatus(inv.id, "reject")}
                    >
                      Reject
                    </button>
                  </>
                )}

                <button className="delete" onClick={() => remove(inv.id)}>
                  <Trash2 size={17} />
                </button>
                {matchResults[inv.id] && (
                  <div style={{ marginTop: "8px", fontSize: "12px" }}>
                    {matchResults[inv.id].match ? (
                      <span style={{ color: "green" }}>
                        ✓ Matched: {matchResults[inv.id].po_number}
                      </span>
                    ) : (
                      <span style={{ color: "orange" }}>
                        ⚠{" "}
                        {matchResults[inv.id].message ||
                          "Amount mismatch - manual review required"}
                      </span>
                    )}
                  </div>
                )}
              </td>
            </tr>
          ))}

          {data.length === 0 && (
            <tr>
              <td colSpan="8" className="empty">
                No invoices found. Upload your first PDF invoice!
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );

  const pageInfo = {
    Dashboard: "Welcome back! Here's your financial overview.",
    Invoices: "View and manage all your uploaded invoices.",
    Analytics: "Understand your business financial performance.",
    "Audit Logs": "Track invoice approvals and rejections.",
  };

  return (
    <div className="app">
      <aside className="sidebar">
        <h2>
          <Receipt /> InvoiceIQ
        </h2>

        <p
          className={activePage === "Dashboard" ? "nav-active" : ""}
          onClick={() => setActivePage("Dashboard")}
        >
          <LayoutDashboard /> Dashboard
        </p>

        <p
          className={activePage === "Invoices" ? "nav-active" : ""}
          onClick={() => setActivePage("Invoices")}
        >
          <FileText /> Invoices
        </p>

        <p
          className={activePage === "Analytics" ? "nav-active" : ""}
          onClick={() => setActivePage("Analytics")}
        >
          <TrendingUp /> Analytics
        </p>

        <p
          className={activePage === "Audit Logs" ? "nav-active" : ""}
          onClick={() => setActivePage("Audit Logs")}
        >
          <FileText /> Audit Logs
        </p>

        <div className="side-bottom">Smart Invoice Management</div>
      </aside>

      <main className="main">
        <header>
          <div>
            <h1>{activePage}</h1>
            <p>{pageInfo[activePage]}</p>
          </div>

          <label className="upload-btn">
            <Upload size={18} />
            {loading ? "Uploading..." : "Upload Invoice"}
            <input
              type="file"
              accept=".pdf"
              hidden
              onChange={upload}
              disabled={loading}
            />
          </label>
        </header>

        {activePage === "Dashboard" && (
          <>
            <section className="stats">
              <div className="stat-card">
                <span>Total Invoices</span>
                <h2>{analytics.total_invoices || 0}</h2>
                <FileText />
              </div>

              <div className="stat-card">
                <span>Total Amount</span>
                <h2>{money(analytics.total_amount)}</h2>
                <IndianRupee />
              </div>

              <div className="stat-card">
                <span>Total Tax</span>
                <h2>{money(analytics.total_tax)}</h2>
                <TrendingUp />
              </div>
            </section>

            <section className="invoice-section">
              <div className="section-heading">
                <div>
                  <h2>Recent Invoices</h2>
                  <p>Manage and track your uploaded invoices</p>
                </div>

                <button onClick={loadData}>
                  <RefreshCw size={16} /> Refresh
                </button>
              </div>

              {renderTable(invoices.slice(0, 5))}
            </section>
          </>
        )}

        {activePage === "Invoices" && (
          <section className="invoice-section">
            <div className="section-heading">
              <div>
                <h2>All Invoices</h2>
                <p>Total {invoices.length} invoices uploaded</p>
              </div>

              <button onClick={loadData}>
                <RefreshCw size={16} /> Refresh
              </button>
            </div>

            {renderTable(invoices)}
          </section>
        )}

        {activePage === "Audit Logs" && (
          <section className="invoice-section">
            <div className="section-heading">
              <div>
                <h2>Audit History</h2>
                <p>Record of invoice approvals and rejections</p>
              </div>
              <button onClick={loadData}>
                <RefreshCw size={16} /> Refresh
              </button>
            </div>

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Invoice ID</th>
                    <th>Action</th>
                    <th>Details</th>
                    <th>Timestamp</th>
                  </tr>
                </thead>
                <tbody>
                  {auditLogs.map((log) => (
                    <tr key={log.id}>
                      <td>{log.invoice_id}</td>
                      <td>{log.action}</td>
                      <td>{log.details}</td>
                      <td>
                        {new Date(log.timestamp + "Z").toLocaleString("en-IN", {
                          timeZone: "Asia/Kolkata",
                        })}
                      </td>
                    </tr>
                  ))}
                  {auditLogs.length === 0 && (
                    <tr>
                      <td colSpan="4" className="empty">
                        No audit records found.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activePage === "Analytics" && (
          <>
            <section className="stats">
              <div className="stat-card">
                <span>Total Invoices</span>
                <h2>{analytics.total_invoices || 0}</h2>
                <FileText />
              </div>

              <div className="stat-card">
                <span>Total Revenue</span>
                <h2>{money(analytics.total_amount)}</h2>
                <IndianRupee />
              </div>

              <div className="stat-card">
                <span>Total Tax</span>
                <h2>{money(analytics.total_tax)}</h2>
                <TrendingUp />
              </div>
            </section>

            <section className="invoice-section">
              <div className="section-heading">
                <div>
                  <h2>Financial Summary</h2>
                  <p>Key insights from your invoice records</p>
                </div>
              </div>

              <div className="stats">
                <div className="stat-card">
                  <span>Average Invoice Value</span>
                  <h2>
                    {money(
                      invoices.length
                        ? invoices.reduce(
                            (sum, inv) => sum + Number(inv.total || 0),
                            0,
                          ) / invoices.length
                        : 0,
                    )}
                  </h2>
                  <Calculator />
                </div>

                <div className="stat-card">
                  <span>Approved Invoices</span>
                  <h2>
                    {invoices.filter((inv) => inv.status === "Approved").length}
                  </h2>
                  <FileText />
                </div>

                <div className="stat-card">
                  <span>Pending Invoices</span>
                  <h2>
                    {
                      invoices.filter((inv) => inv.status === "Pending Review")
                        .length
                    }
                  </h2>
                  <TrendingUp />
                </div>
              </div>
            </section>

            <section className="invoice-section">
              <div className="section-heading">
                <div>
                  <h2>Invoice Overview</h2>
                  <p>Financial breakdown of uploaded invoices</p>
                </div>
              </div>

              {renderTable(invoices)}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
