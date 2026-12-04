import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { getRun } from "../api/client";
import { messagesOf } from "../api/messages";
import type { RunDetail } from "../api/types";
import { durationText, formatTime, prettyJson } from "./format";
import "./history.css";

export default function RunDetailPage() {
  const { runId } = useParams();
  const id = Number(runId);
  const valid = Number.isInteger(id) && id > 0;

  // key={id} gives every run a fresh RunDetailView, so state from the
  // previous run can never leak into the next one.
  return (
    <div className="history">
      <header className="history-header">
        <h1>Run {valid ? `#${id}` : ""}</h1>
        <Link to="/history" className="btn">
          ← History
        </Link>
      </header>
      {valid ? (
        <RunDetailView key={id} id={id} />
      ) : (
        <ul className="problems">
          <li>“{runId}” is not a valid run id</li>
        </ul>
      )}
    </div>
  );
}

function RunDetailView({ id }: { id: number }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const detail = await getRun(id);
        if (!cancelled) setRun(detail);
      } catch (err) {
        if (!cancelled) setErrors(messagesOf(err, "Could not load the run"));
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [id]);

  if (errors.length > 0) {
    return (
      <ul className="problems">
        {errors.map((message, i) => (
          <li key={i}>{message}</li>
        ))}
      </ul>
    );
  }
  if (run === null) return <p className="history-note">Loading…</p>;

  return (
    <>
      <dl className="run-facts">
        <dt>Status</dt>
        <dd>
          <span className={`badge badge--${run.status}`}>{run.status}</span>
        </dd>
        <dt>Workflow</dt>
        <dd>{run.workflow_id === null ? "deleted" : `#${run.workflow_id}`}</dd>
        <dt>Triggered by</dt>
        <dd>{run.triggered_by}</dd>
        <dt>Created</dt>
        <dd>{formatTime(run.created_at)}</dd>
        <dt>Duration</dt>
        <dd>{durationText(run.started_at, run.finished_at)}</dd>
      </dl>

      {run.error && <p className="run-error">{run.error}</p>}

      <h2>Steps</h2>
      {run.steps.length === 0 ? (
        <p className="history-note">No steps were recorded.</p>
      ) : (
        <ol className="steps">
          {run.steps.map((step, i) => (
            <li key={`${step.node_id}-${i}`} className="step">
              <div className="step-head">
                <strong>{step.node_id}</strong>
                <span className={`badge badge--${step.status}`}>{step.status}</span>
                <span className="step-meta">
                  {step.attempts} {step.attempts === 1 ? "attempt" : "attempts"} ·{" "}
                  {durationText(step.started_at, step.finished_at)}
                </span>
              </div>
              {step.error && <p className="run-error">{step.error}</p>}
              <details>
                <summary>Input</summary>
                <pre>{prettyJson(step.input)}</pre>
              </details>
              <details>
                <summary>Output</summary>
                <pre>{prettyJson(step.output)}</pre>
              </details>
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
