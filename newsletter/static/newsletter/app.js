"use strict";

// ---- theme toggle -------------------------------------------------------------------------
function currentTheme() {
  const set = document.documentElement.dataset.theme;
  if (set) return set;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function syncToggle(button) {
  const dark = currentTheme() === "dark";
  button.setAttribute("aria-pressed", String(dark));
  button.textContent = dark ? "☀ Light" : "☾ Dark";
  button.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
}

function initThemeToggle() {
  const button = document.querySelector("[data-theme-toggle]");
  if (!button) return;
  syncToggle(button);
  button.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) { /* ignore */ }
    syncToggle(button);
  });
}

// ---- polling helpers ----------------------------------------------------------------------
async function getJson(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" }, credentials: "same-origin" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function textCell(value) {
  const td = document.createElement("td");
  td.textContent = value;
  return td;
}

// Import progress: polls /staff/api/tasks/<id>/ until the job is ready.
function initImportProgress() {
  const root = document.querySelector("[data-import-task]");
  if (!root) return;
  const url = root.dataset.importTask;
  const bar = root.querySelector("progress");
  const label = root.querySelector("[data-progress-label]");
  const state = root.querySelector("[data-state]");
  const summary = document.querySelector("[data-import-summary]");
  const reportBody = document.querySelector("[data-report-body]");
  const reportSection = document.querySelector("[data-report]");

  async function tick() {
    let data;
    try {
      data = await getJson(url);
    } catch (e) {
      label.textContent = "Waiting for the server…";
      return setTimeout(tick, 2000);
    }
    const { processed, total } = data.progress;
    if (total > 0) {
      bar.max = total;
      bar.value = processed;
      label.textContent = `${processed} of ${total} valid rows processed`;
    } else {
      label.textContent = data.state === "PENDING" ? "Queued, waiting for the worker…" : "Reading the file…";
    }
    state.textContent = data.job.status;
    state.className = `badge badge-${data.job.status}`;
    if (!data.ready) return setTimeout(tick, 1000);

    root.dataset.done = "true";
    const job = data.job;
    if (job.status === "failed") {
      summary.textContent = `Import failed: ${job.error}`;
      summary.className = "alert alert-error";
      return;
    }
    bar.max = 1; bar.value = 1;
    label.textContent = "Complete";
    summary.textContent = `Import complete: ${job.created} added, ${job.updated} already on the list, ${job.skipped} skipped (of ${job.total_rows} rows).`;
    summary.className = "alert alert-success";
    reportBody.replaceChildren();
    for (const item of job.report) {
      const tr = document.createElement("tr");
      tr.append(textCell(item.row), textCell(item.email || "—"), textCell(item.reason));
      reportBody.append(tr);
    }
    reportSection.hidden = job.report.length === 0;
  }
  tick();
}

// Newsletter stats: refresh counts while a newsletter is sending.
function initNewsletterStats() {
  const root = document.querySelector("[data-stats-url]");
  if (!root) return;
  const url = root.dataset.statsUrl;
  let status = root.dataset.status;
  if (status !== "sending" && status !== "scheduled") return;

  async function tick() {
    try {
      const data = await getJson(url);
      for (const key of ["total", "queued", "sent", "failed"]) {
        const el = root.querySelector(`[data-stat="${key}"]`);
        if (el) el.textContent = data[key];
      }
      if (data.status !== status) {
        // Status changed (scheduled → sending → sent): reload to show delivery records.
        status = data.status;
        if (status === "sent" || status === "failed" || status === "sending") {
          window.location.reload();
          return;
        }
      }
    } catch (e) { /* keep polling */ }
    setTimeout(tick, 2000);
  }
  setTimeout(tick, 1500);
}

// Confirm buttons: <button data-confirm="Are you sure?">
function initConfirmations() {
  document.addEventListener("submit", (event) => {
    const button = event.submitter;
    const message = button && button.dataset.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();
  initImportProgress();
  initNewsletterStats();
  initConfirmations();
  document.body.dataset.ready = "true";
});
