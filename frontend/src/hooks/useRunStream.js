import { useEffect, useState, useCallback } from "react";
import { getRun, runEventsUrl } from "../api/client";

/**
 * Streams a live processing run via Server-Sent Events (/api/runs/:id/events)
 * and automatically falls back to polling (/api/runs/:id) if SSE disconnects.
 */
export function useRunStream(runId) {
  const [run, setRun] = useState(null);
  const [steps, setSteps] = useState([]);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState(null);

  const refreshFull = useCallback(async () => {
    if (!runId) return null;
    try {
      const data = await getRun(runId);
      setRun(data);
      setSteps(data.steps || []);
      return data;
    } catch (e) {
      setError(e?.message || "Failed to load run");
      return null;
    }
  }, [runId]);

  useEffect(() => {
    if (!runId) {
      setRun(null);
      setSteps([]);
      setStreaming(false);
      setError(null);
      return;
    }

    let closed = false;
    let pollTimer = null;
    let es = null;

    setError(null);
    setStreaming(true);

    // Fetch initial snapshot so pending steps render immediately
    refreshFull();

    const startPollingFallback = () => {
      if (closed || pollTimer) return;
      pollTimer = setInterval(async () => {
        const data = await refreshFull();
        if (data && (data.status === "completed" || data.status === "failed")) {
          clearInterval(pollTimer);
          pollTimer = null;
          setStreaming(false);
        }
      }, 600);
    };

    try {
      es = new EventSource(runEventsUrl(runId));

      es.addEventListener("step", (ev) => {
        if (closed) return;
        try {
          const step = JSON.parse(ev.data);
          setSteps((prev) => {
            const idx = prev.findIndex((s) => s.seq === step.seq);
            if (idx === -1) {
              return [...prev, step].sort((a, b) => a.seq - b.seq);
            }
            const next = [...prev];
            next[idx] = step;
            return next;
          });
        } catch {
          // ignore malformed event
        }
      });

      es.addEventListener("done", async () => {
        if (closed) return;
        if (es) es.close();
        await refreshFull();
        setStreaming(false);
      });

      es.onerror = () => {
        if (closed) return;
        if (es) {
          es.close();
          es = null;
        }
        startPollingFallback();
      };
    } catch {
      startPollingFallback();
    }

    return () => {
      closed = true;
      if (es) es.close();
      if (pollTimer) clearInterval(pollTimer);
    };
  }, [runId, refreshFull]);

  return { run, steps, streaming, error, refreshFull };
}
