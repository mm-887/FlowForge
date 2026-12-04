import type { RunSummary } from "../api/types";

/*
 * Pure helpers for the history pages: no React, no API calls, so they are
 * easy to test.
 */

/** "29/11/2026, 13:23:46" in the user's locale. Unparseable text is returned as is. */
export function formatTime(iso: string | null): string {
  if (iso === null) return "—";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** "420 ms", "1.5 s", "2m 05s", or "—" when either end is missing or invalid. */
export function durationText(start: string | null, finish: string | null): string {
  if (start === null || finish === null) return "—";
  const ms = new Date(finish).getTime() - new Date(start).getTime();
  if (Number.isNaN(ms) || ms < 0) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.floor((ms % 60_000) / 1000);
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

/**
 * Appends a freshly loaded page to the runs already shown. A run that is
 * already in the list is skipped, so a double click on "Load more" (or a
 * repeated response) can never show the same run twice.
 */
export function mergePages(existing: RunSummary[], incoming: RunSummary[]): RunSummary[] {
  const seen = new Set(existing.map((run) => run.id));
  const fresh = incoming.filter((run) => !seen.has(run.id));
  return [...existing, ...fresh];
}

/** Pretty-printed JSON for the step inspector. Never throws. */
export function prettyJson(value: unknown): string {
  if (value === undefined) return "null";
  try {
    return JSON.stringify(value, null, 2) ?? "null";
  } catch {
    return String(value);
  }
}
