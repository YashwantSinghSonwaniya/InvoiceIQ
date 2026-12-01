import { useEffect, useState, useRef } from "react";
import { Upload, Sparkles, Play, FileText } from "lucide-react";
import {
  extractErrorMessage,
  getSamples,
  startSampleRun,
  startUploadRun,
} from "../api/client";
import { useRunStream } from "../hooks/useRunStream";
import { RunTimeline } from "../components/RunTimeline";
import { RunInspector } from "../components/RunInspector";
import { StatusBadge } from "../components/StatusBadge";
import { formatMoney } from "../utils/format";

export function ProcessInvoice({ notify }) {
  const [samples, setSamples] = useState([]);
  const [activeRunId, setActiveRunId] = useState(null);
  const [launching, setLaunching] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef(null);

  const { run, steps, streaming, refreshFull } = useRunStream(activeRunId);

  useEffect(() => {
    getSamples()
      .then(setSamples)
      .catch(() => {});
  }, []);

  const handleFile = async (file) => {
    if (!file) return;
    setLaunching(true);
    try {
      const res = await startUploadRun(file);
      setActiveRunId(res.run_id);
      notify(`Started live processing for ${file.name}`, "info");
    } catch (e) {
      notify(extractErrorMessage(e, "Upload failed"), "error");
    } finally {
      setLaunching(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleSample = async (sample) => {
    setLaunching(true);
    try {
      const res = await startSampleRun(sample.id);
      setActiveRunId(res.run_id);
      notify(`Running scenario: ${sample.title}`, "info");
    } catch (e) {
      notify(extractErrorMessage(e, "Could not start sample run"), "error");
    } finally {
      setLaunching(false);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Process Invoice</h1>
          <p className="muted">
            Upload any PDF invoice or launch a curated demo scenario to watch every backend stage execute live.
          </p>
        </div>
      </div>

      {/* Input Zone: Dropzone + Demo Scenarios */}
      <section className="intake-grid">
        <div
          className={`card dropzone ${dragOver ? "dropzone-active" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            const f = e.dataTransfer.files?.[0];
            if (f) handleFile(f);
          }}
          onClick={() => fileInputRef.current?.click()}
        >
          <Upload size={28} className="icon-blue" />
          <h3>Upload Invoice PDF</h3>
          <p className="muted-sm">
            Drag & drop a machine-readable or scanned PDF here, or click to browse (max 10 MB).
          </p>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,application/pdf"
            hidden
            onChange={(e) => handleFile(e.target.files?.[0])}
            disabled={launching || streaming}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={launching || streaming}
          >
            <FileText size={15} /> {launching ? "Starting…" : "Choose PDF File"}
          </button>
        </div>

        <div className="card samples-card">
          <div className="card-header">
            <div>
              <h3>
                <Sparkles size={16} className="icon-blue" /> Ready-to-Run Demo Scenarios
              </h3>
              <p className="muted-sm">
                Generated invoices covering the happy path and 4 realistic AP edge cases
              </p>
            </div>
          </div>
          <div className="samples-grid">
            {samples.map((s) => (
              <button
                key={s.id}
                type="button"
                className="sample-btn"
                disabled={launching || streaming}
                onClick={() => handleSample(s)}
              >
                <div className="sample-top">
                  <span className="sample-title">{s.title}</span>
                  <span title="Expected automated system decision for this demo scenario">
                    <StatusBadge value={s.expected_decision} />
                  </span>
                </div>
                <p className="sample-desc">{s.scenario}</p>
                <div className="sample-foot">
                  <span className="num muted-sm">{formatMoney(s.total)}</span>
                  <span className="sample-run-cta">
                    <Play size={12} /> Run live
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* Live Execution Split View */}
      {activeRunId && (
        <section className="live-grid">
          <RunTimeline steps={steps} streaming={streaming} />
          <RunInspector
            run={run}
            steps={steps}
            streaming={streaming}
            onReviewed={refreshFull}
            notify={notify}
          />
        </section>
      )}
    </div>
  );
}
