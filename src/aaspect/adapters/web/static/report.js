"use strict";

// While an analysis runs, the page asks the server whether a step has finished and
// reloads only then, so it stays still while being read. Every part the reader folded or
// unfolded is remembered for the tab, so a reload puts it back as it was.
const POLL_MILLISECONDS = 2000;

function foldedKey(report) {
  return `aaspect-folded:${report}`;
}

// Stored is the state of each part the reader turned away from how the page rendered it.
// The state, not the turn: a section's statistics render folded once it has findings, so a
// part the reader folded stays folded when its default changes between reloads.
function readFolds(storage, report) {
  try {
    const stored = JSON.parse(storage.getItem(foldedKey(report)) || "{}");
    if (stored === null || typeof stored !== "object" || Array.isArray(stored)) return new Map();
    return new Map(Object.entries(stored).filter(([, open]) => typeof open === "boolean"));
  } catch {
    return new Map();
  }
}

function rememberFolds(root, storage) {
  const report = root.dataset.key;
  const parts = Array.from(root.querySelectorAll("details[data-fold]"));
  const rendered = new Map(parts.map((d) => [d.dataset.fold, d.open]));
  const stored = readFolds(storage, report);
  for (const details of parts) {
    if (stored.has(details.dataset.fold)) details.open = stored.get(details.dataset.fold);
    details.addEventListener("toggle", () => {
      const now = Object.fromEntries(
        parts
          .filter((d) => d.open !== rendered.get(d.dataset.fold))
          .map((d) => [d.dataset.fold, d.open]),
      );
      try {
        storage.setItem(foldedKey(report), JSON.stringify(now));
      } catch {
        // Storage can be blocked or full; folding still works, it is just not kept.
      }
    });
  }
}

// `check` resolves to true when the page should reload, false to keep polling, and
// null to stop (report finished or gone).
async function check(fetchStatus, report, state) {
  const response = await fetchStatus(`/reports/${encodeURIComponent(report)}/status`);
  if (!response.ok) return null;
  const status = await response.json();
  if (status.state !== state) return true;
  return status.finished ? null : false;
}

function poll(root, fetchStatus, reload, schedule) {
  const step = () => {
    check(fetchStatus, root.dataset.key, root.dataset.state).then(
      (outcome) => {
        if (outcome === true) reload();
        else if (outcome === false) schedule(step, POLL_MILLISECONDS);
      },
      () => schedule(step, POLL_MILLISECONDS),
    );
  };
  schedule(step, POLL_MILLISECONDS);
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const root = document.getElementById("report");
    if (!root) return;
    try {
      rememberFolds(root, window.sessionStorage);
    } catch {
      // Without storage (blocked in some private modes) folds are not kept across reloads.
    }
    if (root.dataset.finished !== "true") {
      poll(
        root,
        (url) => fetch(url, { cache: "no-store" }),
        () => window.location.reload(),
        (step, delay) => window.setTimeout(step, delay),
      );
    }
  });
}
if (typeof module !== "undefined") {
  module.exports = { check, readFolds, rememberFolds };
}
