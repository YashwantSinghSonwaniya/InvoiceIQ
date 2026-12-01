import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { StepIcon } from "./StatusBadge";
import { formatDuration } from "../utils/format";

export function RunTimeline({ steps = [], streaming }) {
  const [expanded, setExpanded] = useState({});

  const toggle = (seq) =>
    setExpanded((prev) => ({ ...prev, [seq]: !prev[seq] }));

  return (
    <div className="card timeline-card">
      <div className="card-header">
        <div>
          <h3>Live Processing Stages</h3>
          <p className="muted-sm">
            {streaming
              ? "Executing backend pipeline in real time…"
              : "Every stage persisted and verifiable — click any stage to inspect details"}
          </p>
        </div>
        {streaming && <span className="live-pill">LIVE</span>}
      </div>

      <ol className="timeline">
        {steps.map((step) => {
          const hasDetails =
            step.details && Object.keys(step.details).length > 0;
          const isOpen = !!expanded[step.seq];

          return (
            <li
              key={step.seq}
              className={`timeline-item step-${step.status}`}
            >
              <div
                className={`timeline-row ${hasDetails ? "clickable" : ""}`}
                onClick={() => hasDetails && toggle(step.seq)}
              >
                <div className="timeline-icon">
                  <StepIcon status={step.status} size={18} />
                </div>
                <div className="timeline-body">
                  <div className="timeline-top">
                    <span className="timeline-title">
                      <span className="step-num">{step.seq}.</span> {step.label}
                    </span>
                    <div className="timeline-meta">
                      {step.duration_ms !== null &&
                        step.duration_ms !== undefined && (
                          <span className="duration-tag">
                            {formatDuration(step.duration_ms)}
                          </span>
                        )}
                      {hasDetails &&
                        (isOpen ? (
                          <ChevronDown size={14} />
                        ) : (
                          <ChevronRight size={14} />
                        ))}
                    </div>
                  </div>
                  {step.summary && (
                    <p className="timeline-summary">{step.summary}</p>
                  )}
                </div>
              </div>

              {isOpen && hasDetails && (
                <div className="step-details">
                  <dl className="kv-grid">
                    {Object.entries(step.details).map(([k, v]) => (
                      <div key={k} className="kv-row">
                        <dt>{k.replace(/_/g, " ")}</dt>
                        <dd>
                          {typeof v === "object" && v !== null ? (
                            <pre className="json-mini">
                              {JSON.stringify(v, null, 2)}
                            </pre>
                          ) : (
                            String(v)
                          )}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
