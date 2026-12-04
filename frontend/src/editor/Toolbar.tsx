import { UserButton } from "@clerk/react";
import { Link } from "react-router";
import type { WorkflowSummary } from "../api/types";

/*
 * Purely presentational: it owns no state and calls no API. Everything
 * arrives through props, and every click is reported through a callback. The
 * logic (save, open, new, run) lives in EditorPage.
 */
type Props = {
  name: string;
  onNameChange: (name: string) => void;

  saved: WorkflowSummary[];
  currentId: number | null; // the workflow that is open (null = never saved)
  onOpen: (id: number) => void;

  onNew: () => void;
  onSave: () => void;
  saving: boolean;

  onRun: () => void;
  running: boolean;

  status: string;
  errors: string[];
};

export default function Toolbar(props: Props) {
  const { name, onNameChange, saved, currentId, onOpen, onNew, onSave, saving, onRun, running, status, errors } =
    props;

  return (
    <>
      <div className="toolbar">
        <input
          className="toolbar-name"
          value={name}
          onChange={(e) => onNameChange(e.target.value)}
          placeholder="Workflow name"
          aria-label="Workflow name"
        />

        <select
          className="toolbar-open"
          value={currentId ?? ""}
          onChange={(e) => {
            if (e.target.value !== "") {
              onOpen(Number(e.target.value));
            }
          }}
          aria-label="Open a saved workflow"
        >
          <option value="" disabled>
            Open saved…
          </option>
          {saved.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name} (#{w.id}){w.valid ? "" : " - has problems"}
            </option>
          ))}
        </select>

        <button type="button" className="btn" onClick={onNew}>
          New
        </button>
        <button type="button" className="btn btn--primary" onClick={onSave} disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </button>
        <button type="button" className="btn btn--run" onClick={onRun} disabled={saving || running}>
          {running ? "Running…" : "Run now"}
        </button>

        <Link to="/history" className="btn toolbar-link">
          History
        </Link>

        <span className="toolbar-status" role="status" title={status}>
          {status}
        </span>

        <UserButton />

      </div>

      {errors.length > 0 && (
        <ul className="problems" aria-label="Problems in this workflow">
          {errors.map((message, i) => (
            <li key={i}>{message}</li>
          ))}
        </ul>
      )}
    </>
  );
}
