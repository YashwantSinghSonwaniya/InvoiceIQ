import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import {
  LayoutDashboard,
  PlayCircle,
  ClipboardCheck,
  FileText,
  Building2,
  BarChart3,
  History,
  Receipt,
  RotateCcw,
} from "lucide-react";
import { extractErrorMessage, getHealth, resetDemoData } from "./api/client";
import { ToastContainer } from "./components/Toast";
import { Dashboard } from "./pages/Dashboard";
import { ProcessInvoice } from "./pages/ProcessInvoice";
import { RunDetail } from "./pages/RunDetail";
import { ReviewQueue } from "./pages/ReviewQueue";
import { Invoices } from "./pages/Invoices";
import { ReferenceData } from "./pages/ReferenceData";
import { Analytics } from "./pages/Analytics";
import { AuditLog } from "./pages/AuditLog";

function Shell() {
  const [toasts, setToasts] = useState([]);
  const [health, setHealth] = useState(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [demoKeyInput, setDemoKeyInput] = useState("");
  const [resetting, setResetting] = useState(false);
  const navigate = useNavigate();

  const notify = useCallback((message, type = "info") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const dismissToast = useCallback((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  useEffect(() => {
    getHealth()
      .then(setHealth)
      .catch(() => setHealth({ status: "offline" }));
  }, []);

  const handleReset = async () => {
    const key = demoKeyInput.trim();
    if (!key) {
      notify("Enter the server DEMO_KEY to authorize a demo reset.", "warning");
      return;
    }
    setResetting(true);
    try {
      await resetDemoData(key);
      setDemoKeyInput("");
      setConfirmReset(false);
      notify("Demo database reset and reseeded cleanly.", "success");
      navigate("/");
      window.location.reload();
    } catch (e) {
      setDemoKeyInput("");
      notify(extractErrorMessage(e, "Reset failed"), "error");
    } finally {
      setResetting(false);
    }
  };

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">
            <Receipt size={20} />
          </div>
          <div>
            <div className="brand-name">InvoiceIQ</div>
            <div className="brand-sub">AP Automation · PS-1</div>
          </div>
        </div>

        <nav className="nav">
          <NavLink to="/" end className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <LayoutDashboard size={18} /> Dashboard
          </NavLink>
          <NavLink to="/process" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <PlayCircle size={18} /> Process Invoice
          </NavLink>
          <NavLink to="/review" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <ClipboardCheck size={18} /> Review Queue
          </NavLink>
          <NavLink to="/invoices" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <FileText size={18} /> Invoices
          </NavLink>
          <NavLink to="/reference" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <Building2 size={18} /> Vendors & POs
          </NavLink>
          <NavLink to="/analytics" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <BarChart3 size={18} /> Analytics
          </NavLink>
          <NavLink to="/audit" className={({ isActive }) => (isActive ? "nav-item active" : "nav-item")}>
            <History size={18} /> Audit Trail
          </NavLink>
        </nav>

        <div className="sidebar-foot">
          <div className="health-box">
            <div className="health-row">
              <span className={`dot ${health?.status === "ok" ? "dot-green" : "dot-red"}`} />
              <span>API: {health?.status === "ok" ? "Connected" : "Offline"}</span>
            </div>
            <div className="health-meta">
              <span>DB: {health?.db_dialect === "postgresql" ? "Neon PG" : "SQLite"}</span>
              <span>·</span>
              <span>AI: {health?.llm_configured ? "Gemini" : "Rules"}</span>
              <span>·</span>
              <span>OCR: {health?.ocr_available ? "Tesseract" : health?.llm_configured ? "Vision" : "Off"}</span>
            </div>
          </div>

          {health?.reset_enabled && (
            <div className="reset-box">
              {!confirmReset ? (
                <button
                  type="button"
                  className="btn-reset"
                  onClick={() => setConfirmReset(true)}
                >
                  <RotateCcw size={14} /> Reset Demo Data
                </button>
              ) : (
                <div className="reset-confirm">
                  <span>Enter DEMO_KEY to reset:</span>
                  <input
                    type="password"
                    autoComplete="off"
                    value={demoKeyInput}
                    onChange={(e) => setDemoKeyInput(e.target.value)}
                    placeholder="X-Demo-Key"
                    style={{
                      width: "100%",
                      padding: "5px 7px",
                      borderRadius: 5,
                      border: "1px solid rgba(255,255,255,0.25)",
                      background: "rgba(15,23,42,0.7)",
                      color: "#fff",
                      fontSize: 12,
                    }}
                  />
                  <div className="btn-row">
                    <button
                      type="button"
                      className="btn btn-red btn-xs"
                      disabled={resetting}
                      onClick={handleReset}
                    >
                      {resetting ? "Resetting…" : "Confirm"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost-dark btn-xs"
                      onClick={() => {
                        setDemoKeyInput("");
                        setConfirmReset(false);
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </aside>

      <main className="content">
        <Routes>
          <Route path="/" element={<Dashboard notify={notify} />} />
          <Route path="/process" element={<ProcessInvoice notify={notify} />} />
          <Route path="/runs/:id" element={<RunDetail notify={notify} />} />
          <Route path="/review" element={<ReviewQueue notify={notify} />} />
          <Route path="/invoices" element={<Invoices notify={notify} />} />
          <Route path="/reference" element={<ReferenceData notify={notify} />} />
          <Route path="/analytics" element={<Analytics notify={notify} />} />
          <Route path="/audit" element={<AuditLog notify={notify} />} />
        </Routes>
      </main>

      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Shell />
    </BrowserRouter>
  );
}
