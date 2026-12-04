// Saved resumes: list, reopen, and delete (FR-20, UC-5, NFR-14).
// Past analyses cannot be listed yet: the API has no endpoint for them.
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
    renderAccount("Your session has expired. Log in again to see your saved resumes.");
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

  row.append(details, actions);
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
