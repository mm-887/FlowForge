import { useEffect, useState } from "react";
import { Link } from "react-router";
import { listRuns } from "../api/client";
import { messagesOf } from "../api/messages";
import type { RunSummary } from "../api/types";
import { durationText, formatTime, mergePages } from "./format";
import "./history.css";

const PAGE_SIZE = 20;

/*
 * The paginated list of every run, newest first.
 *
 * Paging uses a cursor: each response carries `next_before`, the id to send
 * back as `before` to get the next older page. null means "no more runs".
 */
export default function HistoryPage() {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    async function loadFirst() {
      try {
        const page = await listRuns({ limit: PAGE_SIZE });
        if (cancelled) return;
        setRuns(page.items);
        setNextBefore(page.next_before);
      } catch (err) {
        if (!cancelled)
          setErrors(messagesOf(err, "Could not load the history"));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    loadFirst();
    return () => {
      cancelled = true;
    };
  }, []);

  async function onLoadMore() {
    if (nextBefore === null || loadingMore) return;
    setLoadingMore(true);
    setErrors([]);
    try {
      const page = await listRuns({ limit: PAGE_SIZE, before: nextBefore });
      setRuns((current) => mergePages(current, page.items));
      setNextBefore(page.next_before);
    } catch (err) {
      setErrors(messagesOf(err, "Could not load more runs"));
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <div className="history">
      <header className="history-header">
        <h1>Run history</h1>
        <Link to="/" className="btn">
          ← Editor
        </Link>
      </header>

      {errors.length > 0 && (
        <ul className="problems" aria-label="Problems loading the history">
          {errors.map((message, i) => (
            <li key={i}>{message}</li>
          ))}
        </ul>
      )}

      {loading ? (
        <p className="history-note">Loading…</p>
      ) : runs.length === 0 && errors.length === 0 ? (
        <p className="history-note">
          No runs yet. Press “Run now” in the editor.
        </p>
      ) : (
        <table className="history-table">
          <thead>
            <tr>
              <th>Run</th>
              <th>Status</th>
              <th>Workflow</th>
              <th>Started</th>
              <th>Duration</th>
              <th>Error</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.id}>
                <td>
                  <Link to={`/history/${run.id}`}>#{run.id}</Link>
                </td>
                <td>
                  <span className={`badge badge--${run.status}`}>
                    {run.status}
                  </span>
                </td>
                <td>
                  {run.workflow_id === null ? "deleted" : `#${run.workflow_id}`}
                </td>
                <td>{formatTime(run.started_at ?? run.created_at)}</td>
                <td>{durationText(run.started_at, run.finished_at)}</td>
                <td className="history-error">{run.error ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {nextBefore !== null && (
        <button
          type="button"
          className="btn history-more"
          onClick={onLoadMore}
          disabled={loadingMore}
        >
          {loadingMore ? "Loading…" : "Load more"}
        </button>
      )}
    </div>
  );
}
