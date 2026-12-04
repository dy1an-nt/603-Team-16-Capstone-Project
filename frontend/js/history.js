// Saved resumes and their analyses: list, reopen, and delete (FR-20, UC-5, NFR-14).
// Reopening an analysis also reopens its newest saved rewrite and decisions.
const historyPage = document.querySelector('[data-page="history"]');
const historyList = document.getElementById("history-list");
const historyEmpty = document.getElementById("history-empty");
const historyStatus = document.getElementById("history-status");
// Bumped on every load, so an older response is dropped instead of drawn.
let historyGeneration = 0;

function setHistoryStatus(text, className = "muted") {
  historyStatus.textContent = text;
  historyStatus.className = className;
}

function historyError(error, action) {
  if (error.status === 401) {
    // api.js already dropped the token. renderAccount sends the user to log in.
    // Each resume's analyses request can fail this way, so only the first one does.
    if (!document.body.classList.contains("is-guest")) {
      renderAccount("Your session has expired. Log in again to see your saved resumes.");
    }
    return null;
  }
  // fetch rejects with a TypeError and no status when the server can't be reached.
  if (error.status === undefined && error instanceof TypeError) {
    return `Could not ${action}. Check your connection and try again.`;
  }
  return `Could not ${action}. ${error.message}`;
}

function formatUploadDate(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function updateHistoryEmpty() {
  historyEmpty.hidden = historyList.children.length > 0;
}

function setRowBusy(row, busy) {
  row.querySelectorAll("button").forEach((b) => { b.disabled = busy; });
}

function removeRow(row) {
  row.remove();
  updateHistoryEmpty();
  if (historyEmpty.hidden) historyTitleFocus();
  else historyEmpty.querySelector("a").focus();
}

// The deleted row's buttons are gone, so give focus a visible home.
function historyTitleFocus() {
  document.getElementById("history-title").focus();
}

async function openSavedResume(summary, row) {
  const generation = historyGeneration;
  setRowBusy(row, true);
  setHistoryStatus(`Opening ${summary.name}...`);
  try {
    const resume = await api.getResume(summary.id);
    if (generation !== historyGeneration || !api.isLoggedIn()) return;
    setHistoryStatus("");
    goTo("upload");
    showSavedResume(resume);
  } catch (error) {
    if (generation !== historyGeneration) return;
    if (error.status === 404) {
      removeRow(row);
      setHistoryStatus(`${summary.name} no longer exists. It may have been deleted in another tab.`, "error-message");
      return;
    }
    const message = historyError(error, `open ${summary.name}`);
    if (message) setHistoryStatus(message, "error-message");
  } finally {
    setRowBusy(row, false);
  }
}

async function deleteSavedResume(summary, row) {
  const ok = confirm(`Delete ${summary.name} and all of its analyses and rewrites? This cannot be undone.`);
  if (!ok) return;
  const generation = historyGeneration;
  setRowBusy(row, true);
  setHistoryStatus(`Deleting ${summary.name}...`);
  try {
    await api.deleteResume(summary.id);
  } catch (error) {
    if (generation !== historyGeneration) return;
    // Already gone counts as deleted.
    if (error.status !== 404) {
      setRowBusy(row, false);
      const message = historyError(error, `delete ${summary.name}`);
      if (message) setHistoryStatus(message, "error-message");
      return;
    }
  }
  if (window.currentResumeId === summary.id) {
    clearParsedResume();
    updateUploadControls();
  }
  if (generation !== historyGeneration) {
    // The list was reloaded while the request ran and may still show this resume.
    historyList.querySelector(`[data-id="${summary.id}"]`)?.remove();
    updateHistoryEmpty();
    return;
  }
  removeRow(row);
  setHistoryStatus(`Deleted ${summary.name}.`, "success-message");
}

async function openSavedAnalysis(summary, analysisSummary, row) {
  const generation = historyGeneration;
  setRowBusy(row, true);
  setHistoryStatus(`Opening the analysis of ${summary.name}...`);
  try {
    const revisionId = analysisSummary.latest_revision_id;
    const [resume, analysis, revision] = await Promise.all([
      api.getResume(summary.id),
      api.getAnalysis(analysisSummary.id),
      // The analysis still opens without its rewrite, so this one never rejects.
      revisionId == null ? null : api.getRevision(revisionId).catch(() => undefined),
    ]);
    if (generation !== historyGeneration || !api.isLoggedIn()) return;
    setHistoryStatus("");
    // results.js resets the results from a MutationObserver, which runs after
    // this function. Running its reset now, for the cleared and then the new
    // resume, leaves it nothing to clear once displayAnalysis has drawn.
    clearParsedResume();
    updateAnalysisControls();
    showSavedResume(resume);
    updateAnalysisControls();
    displayAnalysis(analysis, {
      revision,
      revisionNote: revision === undefined
        ? "Your saved rewrite suggestions could not be loaded. You can get new ones."
        : "",
    });
    goTo("results");
  } catch (error) {
    if (generation !== historyGeneration) return;
    if (error.status === 404) {
      setHistoryStatus("That analysis no longer exists. It may have been deleted in another tab.", "error-message");
      return;
    }
    const message = historyError(error, "open that analysis");
    if (message) setHistoryStatus(message, "error-message");
  } finally {
    setRowBusy(row, false);
  }
}

function analysisRow(summary, analysis, row) {
  const item = document.createElement("li");
  item.className = "history-analysis";

  const details = document.createElement("span");
  const when = document.createElement("time");
  when.dateTime = analysis.created_at;
  when.textContent = formatUploadDate(analysis.created_at) || "Analysis";
  const scores = [`ATS ${analysis.ats_score}/100`];
  scores.push(typeof analysis.match_score === "number" ? `Match ${analysis.match_score}/100` : "ATS only");
  if (analysis.job_title) scores.push(analysis.job_title);
  // textContent only: the job title comes from user-pasted text.
  details.append(when, ` \u00b7 ${scores.join(" \u00b7 ")}`);

  const view = document.createElement("button");
  view.type = "button";
  view.className = "secondary";
  view.textContent = "View results";
  view.setAttribute("aria-label", `View results from ${when.textContent} for ${summary.name}`);
  view.addEventListener("click", () => openSavedAnalysis(summary, analysis, row));

  item.append(details, view);
  return item;
}

async function loadAnalyses(summary, row, container, generation) {
  container.textContent = "Loading analyses...";
  try {
    const analyses = await api.listAnalyses(summary.id);
    if (generation !== historyGeneration || !api.isLoggedIn()) return;
    if (analyses.length === 0) {
      container.textContent = "No analyses yet.";
      return;
    }
    const list = document.createElement("ul");
    list.setAttribute("aria-label", `Analyses of ${summary.name}`);
    list.append(...analyses.map((analysis) => analysisRow(summary, analysis, row)));
    container.replaceChildren(list);
  } catch (error) {
    if (generation !== historyGeneration) return;
    // A 404 means the resume was deleted elsewhere. Opening it reports that.
    if (error.status === 401) historyError(error, "load analyses");
    else container.textContent = "Could not load analyses.";
  }
}

function historyRow(resume) {
  const summary = { id: resume.id, name: resume.filename || "Untitled resume" };
  const row = document.createElement("li");
  row.className = "history-item";
  row.dataset.id = resume.id;

  // textContent only: file names are user data, never HTML.
  const details = document.createElement("div");
  const name = document.createElement("span");
  name.className = "history-name";
  name.textContent = summary.name;
  const date = document.createElement("time");
  date.className = "history-date muted";
  date.dateTime = resume.created_at;
  const uploaded = formatUploadDate(resume.created_at);
  date.textContent = uploaded ? `Uploaded ${uploaded}` : "";
  details.append(name, date);

  const actions = document.createElement("div");
  actions.className = "history-actions";
  const openButton = document.createElement("button");
  openButton.type = "button";
  openButton.textContent = "Open";
  openButton.setAttribute("aria-label", `Open ${summary.name}`);
  openButton.addEventListener("click", () => openSavedResume(summary, row));
  const deleteButton = document.createElement("button");
  deleteButton.type = "button";
  deleteButton.className = "danger";
  deleteButton.textContent = "Delete";
  deleteButton.setAttribute("aria-label", `Delete ${summary.name}`);
  deleteButton.addEventListener("click", () => deleteSavedResume(summary, row));
  actions.append(openButton, deleteButton);

  const analyses = document.createElement("div");
  analyses.className = "history-analyses muted";

  row.append(details, actions, analyses);
  loadAnalyses(summary, row, analyses, historyGeneration);
  return row;
}

async function loadHistory() {
  const generation = ++historyGeneration;
  historyList.replaceChildren();
  historyEmpty.hidden = true;
  historyList.setAttribute("aria-busy", "true");
  setHistoryStatus("Loading saved resumes...");
  try {
    const resumes = await api.listResumes();
    if (generation !== historyGeneration || !api.isLoggedIn()) return;
    historyList.replaceChildren(...resumes.map(historyRow));
    updateHistoryEmpty();
    setHistoryStatus("");
  } catch (error) {
    if (generation !== historyGeneration) return;
    const message = historyError(error, "load your saved resumes");
    if (message) setHistoryStatus(message, "error-message");
  } finally {
    if (generation === historyGeneration) historyList.removeAttribute("aria-busy");
  }
}

// Reload each time the page is shown, so it reflects uploads and deletes made since.
new MutationObserver(() => {
  if (historyPage.hidden) historyGeneration += 1;
  else loadHistory();
}).observe(historyPage, { attributes: true, attributeFilter: ["hidden"] });

// app.js already showed the first page, so this page may be up before the observer.
if (!historyPage.hidden) loadHistory();
