// Thin wrapper around the backend API. Calls send the JWT from login as a bearer token.
// Relative, because the backend serves this page, locally and on Cloud Run.
const API_BASE = "";
// sessionStorage, so the token is gone when the tab closes.
const TOKEN_KEY = "accessToken";
// No endpoint returns the current user, so the Account page shows the email used at login.
const EMAIL_KEY = "accountEmail";

function clearSession() {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(EMAIL_KEY);
}

function errorMessage(body, status) {
  const detail = body?.detail;
  // FastAPI's own 422 validation errors return a list. Every other error is a string.
  // A custom validator's message starts with "Value error, ".
  if (Array.isArray(detail)) return detail[0]?.msg?.replace(/^Value error, /, "") || `Request failed: ${status}`;
  return detail || `Request failed: ${status}`;
}

// The file name from a Content-Disposition header. filename* (RFC 6266)
// carries non-ASCII names, and filename is the plain fallback.
function downloadName(header) {
  if (!header) return null;
  const encoded = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1]);
    } catch {
      // Fall through to the plain name.
    }
  }
  return header.match(/filename="([^"]+)"/i)?.[1] || null;
}

async function apiRequest(path, options = {}, responseType = "json") {
  const token = sessionStorage.getItem(TOKEN_KEY);
  const headers = { ...options.headers };
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (resp.ok && responseType === "blob") {
    return { blob: await resp.blob(), filename: downloadName(resp.headers.get("content-disposition")) };
  }
  // 204 has no body even when the server labels it JSON.
  const body = resp.status !== 204 && resp.headers.get("content-type")?.includes("application/json")
    ? await resp.json()
    : null;
  if (!resp.ok) {
    if (resp.status === 401) clearSession();
    const error = new Error(errorMessage(body, resp.status));
    error.status = resp.status;
    error.detail = body?.detail;
    throw error;
  }
  return body;
}

const api = {
  health: () => apiRequest("/health"),
  register: (email, password, privacyAccepted) =>
    apiRequest("/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, privacy_accepted: privacyAccepted }),
    }),
  login: async (email, password) => {
    const body = await apiRequest("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    sessionStorage.setItem(TOKEN_KEY, body.access_token);
    sessionStorage.setItem(EMAIL_KEY, email);
    return body;
  },
  logout: async () => {
    try {
      await apiRequest("/auth/logout", { method: "POST" });
    } finally {
      clearSession();
    }
  },
  deleteAccount: async () => {
    await apiRequest("/account", { method: "DELETE" });
    clearSession();
  },
  isLoggedIn: () => sessionStorage.getItem(TOKEN_KEY) !== null,
  accountEmail: () => sessionStorage.getItem(EMAIL_KEY),
  uploadResume: (file) => {
    const form = new FormData();
    form.append("file", file);
    return apiRequest("/resumes", { method: "POST", body: form });
  },
  listResumes: () => apiRequest("/resumes"),
  getResume: (id) => apiRequest(`/resumes/${id}`),
  deleteResume: (id) => apiRequest(`/resumes/${id}`, { method: "DELETE" }),
  listAnalyses: (resumeId) => apiRequest(`/resumes/${resumeId}/analyses`),
  getAnalysis: (id) => apiRequest(`/analyses/${id}`),
  //send saved resume id and optional job description for analysis. Callers pass trimmed text.
  createAnalysis: (resumeId, jobDescription) => {
    const body = {resume_id: resumeId};
    if (jobDescription) { //add job description only when it contains text
      body.job_description = jobDescription;
    }
    return apiRequest("/analyses", {
      method: "POST",
      headers: {"Content-Type": "application/json"} ,
      body: JSON.stringify(body),
    });
  },
  createRevision: (analysisId) =>
    apiRequest(`/analyses/${analysisId}/revisions`, { method: "POST" }),
  updateRevision: (id, decisions) =>
    apiRequest(`/revisions/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decisions }),
    }),
  getRevision: (id) => apiRequest(`/revisions/${id}`),
  // POST, so contact details travel in the body and never in the URL.
  exportRevision: (id, format, contact = {}) =>
    apiRequest(`/revisions/${id}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fmt: format, ...contact }),
    }, "blob"),
};
