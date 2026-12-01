import axios from "axios";

export const API_BASE =
  import.meta.env.VITE_API_URL ??
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "");

export const api = axios.create({
  baseURL: API_BASE,
  timeout: 60000,
});

export function extractErrorMessage(err, fallback = "Request failed") {
  const data = err?.response?.data;
  if (data?.error?.message) return data.error.message;
  if (typeof data?.detail === "string") return data.detail;
  if (Array.isArray(data?.detail)) {
    return data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
  }
  if (data?.detail?.message) return data.detail.message;
  return err?.message || fallback;
}

export const getHealth = () => api.get("/api/health").then((r) => r.data);
export const getSamples = () => api.get("/api/samples").then((r) => r.data);
export const getAnalytics = () => api.get("/api/analytics/summary").then((r) => r.data);
export const getRuns = (params) => api.get("/api/runs", { params }).then((r) => r.data);
export const getRun = (id) => api.get(`/api/runs/${id}`).then((r) => r.data);
export const getInvoices = (params) => api.get("/api/invoices", { params }).then((r) => r.data);
export const getVendors = () => api.get("/api/vendors").then((r) => r.data);
export const getPurchaseOrders = () => api.get("/api/purchase-orders").then((r) => r.data);
export const getAuditEvents = (params) => api.get("/api/audit-events", { params }).then((r) => r.data);

export const startUploadRun = (file) => {
  const form = new FormData();
  form.append("file", file);
  return api.post("/api/runs", form).then((r) => r.data);
};

export const startSampleRun = (sampleId) =>
  api.post(`/api/runs/sample/${sampleId}`).then((r) => r.data);

export const submitReview = (invoiceId, payload) =>
  api.post(`/api/invoices/${invoiceId}/review`, payload).then((r) => r.data);

export const archiveInvoice = (invoiceId) =>
  api.post(`/api/invoices/${invoiceId}/archive`).then((r) => r.data);

export const resetDemoData = (demoKey) =>
  api
    .post("/api/admin/reset-demo", null, {
      headers: demoKey ? { "X-Demo-Key": demoKey } : {},
    })
    .then((r) => r.data);

export const runFileUrl = (runId) => `${API_BASE}/api/runs/${runId}/file`;
export const runEventsUrl = (runId) => `${API_BASE}/api/runs/${runId}/events`;
