// Says nothing while the server answers. Speaks up only when it cannot be reached.
api.health().catch(() => {
  const statusEl = document.getElementById("api-status");
  statusEl.textContent = "We can't reach the server right now. Check your connection and reload the page.";
});

// ---------- Account (FR-1 to FR-3) ----------
const authForm = document.getElementById("auth-form");
const emailInput = document.getElementById("auth-email");
const passwordInput = document.getElementById("auth-password");
const accountActions = document.getElementById("account-actions");
const accountStatus = document.getElementById("account-status");

const accountEmail = document.getElementById("account-email");

let wasLoggedIn = null;

// kind is "error", "success" or undefined for a neutral note.
function renderAccount(message, kind) {
  const loggedIn = api.isLoggedIn();
  document.body.classList.toggle("is-guest", !loggedIn);
  authForm.hidden = loggedIn;
  document.getElementById("account-intro").hidden = loggedIn;
  accountActions.hidden = !loggedIn;
  const email = api.accountEmail();
  accountEmail.textContent = loggedIn ? (email ? `Logged in as ${email}.` : "You are logged in.") : "";
  accountStatus.textContent = message ?? (loggedIn ? "" : "Not logged in.");
  accountStatus.className = kind ? `${kind}-message` : "muted";
  if (!loggedIn) clearParsedResume();
  updateUploadControls();
  // Logging in starts the user at step 1. Logging out leaves a member page,
  // and showRoute sends it to the account page.
  if (wasLoggedIn === false && loggedIn) goTo("upload");
  else showRoute();
  // The logout and delete buttons just hid, so give focus a visible home.
  if (wasLoggedIn && !loggedIn) document.getElementById("account-title").focus();
  wasLoggedIn = loggedIn;
}

// Plain text for the 422s a person can cause. The rules are Credentials and
// Registration in backend/app/schemas.py. Anything else keeps the API message.
function accountError(err) {
  if (err.status === 422 && Array.isArray(err.detail)) {
    const field = err.detail[0]?.loc?.at(-1);
    if (field === "email") return "Enter a valid email address.";
    if (field === "password") return "Password must be at least 8 characters.";
    if (field === "privacy_accepted") return "Check the Privacy Policy box to register.";
  }
  return err.message;
}

// action may return a message that replaces successMessage.
async function runAccountAction(action, successMessage) {
  // Disabled while a request runs, so a double click cannot send it twice.
  const buttons = document.querySelectorAll("#account button");
  buttons.forEach((b) => { b.disabled = true; });
  accountStatus.className = "muted";
  accountStatus.textContent = "Working...";
  try {
    const message = await action();
    passwordInput.value = "";
    renderAccount(message || successMessage, "success");
  } catch (err) {
    renderAccount(accountError(err), "error");
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}

authForm.addEventListener("submit", (event) => {
  event.preventDefault();
  passwordInput.autocomplete = "current-password";
  // No status text: the email line already says who is logged in.
  runAccountAction(async () => {
    await api.login(emailInput.value, passwordInput.value);
  });
});

const privacyConsent = document.getElementById("privacy-consent");

// Checking the box means a new account, so password managers offer to save
// a new password instead of filling a saved one.
privacyConsent.addEventListener("change", () => {
  passwordInput.autocomplete = privacyConsent.checked ? "new-password" : "current-password";
});

document.getElementById("register-btn").addEventListener("click", () => {
  // Required only here, so logging in to an existing account never asks for it.
  privacyConsent.required = true;
  const valid = authForm.reportValidity();
  privacyConsent.required = false;
  if (!valid) return;
  passwordInput.autocomplete = "new-password";
  const email = emailInput.value;
  const password = passwordInput.value;
  runAccountAction(async () => {
    await api.register(email, password, privacyConsent.checked);
    try {
      await api.login(email, password);
    } catch {
      return "Account created. Log in to continue.";
    }
    return "Account created.";
  });
});

document.getElementById("logout-btn").addEventListener("click", () => {
  runAccountAction(() => api.logout(), "Logged out.");
});

document.getElementById("delete-account-btn").addEventListener("click", () => {
  const ok = confirm("Delete your account and all saved resumes and analyses? This cannot be undone.");
  if (!ok) return;
  runAccountAction(() => api.deleteAccount(), "Account deleted.");
});

// ---------- Upload and parsed sections (FR-4, FR-7, FR-8) ----------
const uploadForm = document.getElementById("upload-form");
const fileInput = document.getElementById("resume-file");
const uploadButton = document.getElementById("upload-btn");
const uploadStatus = document.getElementById("upload-status");
const parsedResume = document.getElementById("parsed-resume");
const parsedSections = document.getElementById("parsed-sections");
window.currentResumeId = null;
let uploading = false;
// Invalidate in-flight results when the account changes.
let uploadGeneration = 0;

function clearParsedResume() {
  window.currentResumeId = null;
  uploadGeneration += 1;
  parsedResume.hidden = true;
  parsedSections.replaceChildren();
  document.getElementById("resume-filename").textContent = "";
  fileInput.value = "";
}

function updateUploadControls() {
  const loggedIn = api.isLoggedIn();
  fileInput.disabled = uploading || !loggedIn;
  uploadButton.disabled = uploading || !loggedIn;
  uploadButton.textContent = uploading ? "Uploading and parsing..." : "Upload and view sections";
  uploadForm.setAttribute("aria-busy", String(uploading));
  // A resume on screen keeps its message, even when a dropped upload finishes behind it.
  if (!uploading && !Number.isInteger(window.currentResumeId)) {
    uploadStatus.textContent = loggedIn ? "Choose a resume to get started." : "Log in to upload a resume.";
    uploadStatus.className = "muted";
  }
}

// A line starting with one of these markers is shown as a list item.
const BULLET_LINE = /^\s*[\u2022\u25aa\u25cf\u25e6\u2013*-]\s+(\S.*)$/;

// Shows resume text with its line breaks, and bullet lines as a real list.
// textContent only: resume text is user data, never HTML.
function resumeTextElement(text) {
  const container = document.createElement("div");
  container.className = "resume-text";
  let list = null;
  for (const line of text.split("\n")) {
    const bullet = line.match(BULLET_LINE);
    if (bullet) {
      if (!list) {
        list = document.createElement("ul");
        container.append(list);
      }
      const item = document.createElement("li");
      item.textContent = bullet[1];
      list.append(item);
      continue;
    }
    list = null;
    const paragraph = document.createElement("p");
    paragraph.textContent = line;
    container.append(paragraph);
  }
  return container;
}

function renderSections(resume) {
  const labels = {
    contact: "Contact", summary: "Summary", education: "Education",
    experience: "Experience", projects: "Projects", skills: "Skills",
  };
  parsedSections.replaceChildren();
  document.getElementById("resume-filename").textContent = resume.filename || "Uploaded resume";
  for (const [key, label] of Object.entries(labels)) {
    const section = document.createElement("section");
    section.className = "parsed-section";
    const heading = document.createElement("h3");
    heading.textContent = label;
    const content = resume.sections?.[key];
    let text;
    if (typeof content === "string" && content.trim()) {
      text = resumeTextElement(content);
    } else {
      text = document.createElement("p");
      text.textContent = "No text detected for this section.";
      text.className = "muted";
    }
    section.append(heading, text);
    parsedSections.append(section);
  }
  parsedResume.hidden = false;
  document.getElementById("parsed-title").focus();
}

// Makes a saved resume the current one, the same as a fresh upload (FR-20).
function showSavedResume(resume) {
  clearParsedResume();
  updateUploadControls();
  window.currentResumeId = resume.id;
  renderSections(resume);
  uploadStatus.textContent = "Saved resume opened. Review the parsed sections below, then match a job.";
  uploadStatus.className = "success-message";
}

function uploadError(error) {
  switch (error.status) {
    case 413:
      // Keep the configured server limit as the source of truth.
      return `File too large. ${error.message} Choose a smaller PDF or DOCX and try again.`;
    case 415:
      return "Unsupported file type. Choose a PDF (.pdf) or Word document (.docx).";
    case 400:
      return "The resume could not be read. It may be empty, damaged, or an image-only scan. Export a text-based PDF or DOCX and try again.";
    case 401:
      return "Your session has expired. Log in again, then choose your resume to retry.";
    default:
      return "Upload failed. Check that the backend is running and try again.";
  }
}

fileInput.addEventListener("change", () => {
  window.currentResumeId = null;
  parsedResume.hidden = true;
  parsedSections.replaceChildren();
  uploadStatus.className = "muted";
  uploadStatus.textContent = fileInput.files[0]
    ? `Ready to upload: ${fileInput.files[0].name}`
    : "Choose a resume to get started.";
});

uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (uploading) return;
  if (!api.isLoggedIn()) {
    renderAccount();
    return;
  }
  const file = fileInput.files[0];
  if (!file) {
    uploadStatus.textContent = "Choose a resume file first.";
    return;
  }
  window.currentResumeId = null;
  const generation = ++uploadGeneration;
  parsedResume.hidden = true;
  parsedSections.replaceChildren();
  uploading = true;
  updateUploadControls();
  uploadStatus.className = "muted";
  uploadStatus.textContent = "Uploading and extracting resume sections...";
  let message;
  let failed = false;
  try {
    const resume = await api.uploadResume(file);
    if (generation !== uploadGeneration || !api.isLoggedIn()) return;
    window.currentResumeId = resume.id;
    renderSections(resume);
    message = "Resume uploaded and saved. Review the parsed sections below, then match a job.";
  } catch (error) {
    if (generation !== uploadGeneration) return;
    failed = true;
    message = uploadError(error);
    if (!api.isLoggedIn()) renderAccount();
  } finally {
    uploading = false;
    updateUploadControls();
    if (message) {
      uploadStatus.textContent = message;
      uploadStatus.className = failed ? "error-message" : "success-message";
    }
  }
});

renderAccount();
