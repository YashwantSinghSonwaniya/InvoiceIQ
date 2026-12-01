import { useParams, Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useRunStream } from "../hooks/useRunStream";
import { RunTimeline } from "../components/RunTimeline";
import { RunInspector } from "../components/RunInspector";

export function RunDetail({ notify }) {
  const { id } = useParams();
  const { run, steps, streaming, error, refreshFull } = useRunStream(id);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Link to="/" className="back-link">
            <ArrowLeft size={14} /> Back to Dashboard
          </Link>
          <h1>Run {id?.slice(0, 8)} — {run?.filename_original || "Loading…"}</h1>
          <p className="muted">
            Complete persisted replay of every backend stage, extracted field, and decision rule.
          </p>
        </div>
      </div>

      {error ? (
        <div className="card empty-box">{error}</div>
      ) : (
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
