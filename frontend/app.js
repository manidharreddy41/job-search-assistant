const API = "";

let uploadedResumeFilename = null;
let selectedRequestId = null;

const $ = (id) => document.getElementById(id);

function currentProfile() {
  return ($("profile-name").value || "").trim() || "default";
}

async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }
  return res.status === 204 ? null : res.json();
}

// ---------------- Profile / workbook path ----------------

async function refreshWorkbookHint() {
  try {
    const data = await api(`/api/workbook-path?profile=${encodeURIComponent(currentProfile())}`);
    $("workbook-path-hint").textContent = `Your data lives in: ${data.path}`;
  } catch (err) {
    $("workbook-path-hint").textContent = "";
  }
}

$("profile-name").addEventListener("change", () => {
  refreshWorkbookHint();
  selectedRequestId = null;
  loadRequests();
});

// ---------------- Resume upload ----------------

$("resume-file").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  $("resume-status").textContent = "Uploading...";
  const form = new FormData();
  form.append("file", file);
  try {
    const res = await fetch("/api/resume", { method: "POST", body: form });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    uploadedResumeFilename = data.filename;
    $("resume-status").textContent = `Uploaded as ${data.filename}`;
  } catch (err) {
    $("resume-status").textContent = "Upload failed: " + err.message;
  }
});

$("use-resume-path-btn").addEventListener("click", async () => {
  const path = $("resume-path").value.trim();
  if (!path) {
    $("resume-status").textContent = "Enter a file path first.";
    return;
  }
  $("resume-status").textContent = "Loading...";
  try {
    const data = await api("/api/resume/from-path", {
      method: "POST",
      body: JSON.stringify({ path }),
    });
    uploadedResumeFilename = data.filename;
    $("resume-status").textContent = `Using ${data.filename} (from ${data.source_path})`;
  } catch (err) {
    $("resume-status").textContent = "Failed: " + err.message;
  }
});

// ---------------- Queue a search ----------------

$("start-search-btn").addEventListener("click", async () => {
  const role_query = $("role-query").value.trim();
  const keywords = $("keywords").value.trim();
  const location = $("location").value.trim();
  const recency_hours = parseInt($("recency").value, 10);
  const profile = currentProfile();

  if (!uploadedResumeFilename) {
    $("search-queue-status").textContent = "Upload a resume first.";
    return;
  }
  if (!role_query) {
    $("search-queue-status").textContent = "Enter a target role.";
    return;
  }

  $("search-queue-status").textContent = "Queuing...";
  try {
    const data = await api("/api/search-requests", {
      method: "POST",
      body: JSON.stringify({
        role_query, keywords, location, recency_hours, profile,
        resume_filename: uploadedResumeFilename,
      }),
    });
    $("search-queue-status").innerHTML =
      `Queued as request #${data.id}. <strong>${data.next_step}</strong>`;
    loadRequests();
  } catch (err) {
    $("search-queue-status").textContent = "Failed: " + err.message;
  }
});

// ---------------- Search requests list ----------------

async function loadRequests() {
  const requests = await api(`/api/search-requests?profile=${encodeURIComponent(currentProfile())}`);
  const list = $("requests-list");
  list.innerHTML = "";
  if (!requests.length) {
    list.innerHTML = '<div class="hint">No searches queued yet.</div>';
    return;
  }
  for (const r of requests) {
    const div = document.createElement("div");
    div.className = "req-row" + (r.id === selectedRequestId ? " selected" : "");
    div.innerHTML = `
      <span class="badge status-${r.status}">${r.status}</span>
      <span class="req-role">${escapeHtml(r.role_query)}</span>
      <span class="req-meta">${escapeHtml(r.location || "any location")} · last ${r.recency_hours}h · #${r.id}</span>
    `;
    div.addEventListener("click", () => {
      selectedRequestId = r.id;
      loadRequests();
      loadJobs(r.id);
    });
    list.appendChild(div);
  }
}

// ---------------- Jobs table ----------------

async function loadJobs(requestId) {
  const jobs = await api(`/api/jobs?search_request_id=${requestId}&profile=${encodeURIComponent(currentProfile())}`);
  const table = $("jobs-table");
  const empty = $("jobs-empty");
  const tbody = $("jobs-tbody");
  tbody.innerHTML = "";

  if (!jobs.length) {
    table.classList.add("hidden");
    empty.classList.remove("hidden");
    empty.textContent = "No jobs found for this request yet (or the search hasn't been processed — ask Claude Code to process it).";
    return;
  }

  empty.classList.add("hidden");
  table.classList.remove("hidden");

  for (const job of jobs) {
    const tr = document.createElement("tr");
    const scoreClass = scoreBucket(job.base_score);
    tr.innerHTML = `
      <td><span class="score-pill ${scoreClass}">${job.base_score != null ? job.base_score + "%" : "—"}</span></td>
      <td>${escapeHtml(job.company)}</td>
      <td>${escapeHtml(job.role)}</td>
      <td>${escapeHtml(job.source)}</td>
      <td>${escapeHtml(job.location || "—")}</td>
      <td><a href="${escapeAttr(job.url)}" target="_blank" rel="noopener">Apply →</a></td>
      <td class="tailor-cell" data-job-id="${job.id}"></td>
    `;
    tbody.appendChild(tr);
    renderTailorCell(tr.querySelector(".tailor-cell"), job);
  }
}

function renderTailorCell(cell, job) {
  const profile = currentProfile();
  const status = job.tailor_status;
  cell.innerHTML = "";

  if (status === "done") {
    cell.innerHTML = `
      <span class="score-pill ${scoreBucket(job.tailored_score)}">${job.tailored_score}%</span>
      <a href="/api/jobs/${job.id}/tailored-resume?profile=${encodeURIComponent(profile)}" target="_blank">Download</a>
    `;
    const viewBtn = document.createElement("button");
    viewBtn.className = "small-btn ghost";
    viewBtn.textContent = "View";
    viewBtn.addEventListener("click", () => openSuggestionsModal(job.id));
    cell.appendChild(viewBtn);
  } else if (status === "suggestions_ready") {
    const btn = document.createElement("button");
    btn.className = "small-btn";
    btn.textContent = "Review suggestions";
    btn.addEventListener("click", () => openSuggestionsModal(job.id));
    cell.appendChild(btn);
  } else if (status === "suggestions_requested") {
    cell.innerHTML = `<span class="hint">Generating suggestions — ask Claude Code: "Generate tailoring suggestions for job #${job.id}"</span>`;
  } else if (status === "apply_requested") {
    cell.innerHTML = `<span class="hint">Applying selected changes — ask Claude Code: "Apply suggestions for job #${job.id}"</span>`;
  } else if (status === "in_progress") {
    cell.innerHTML = `<span class="hint">Working…</span>`;
  } else if (status === "failed") {
    cell.innerHTML = `<span class="hint">Tailoring failed. </span>`;
    const btn = document.createElement("button");
    btn.className = "small-btn";
    btn.textContent = "Retry";
    btn.addEventListener("click", () => requestTailor(job.id, cell));
    cell.appendChild(btn);
  } else {
    const btn = document.createElement("button");
    btn.className = "small-btn";
    btn.textContent = "Tailor";
    btn.addEventListener("click", () => requestTailor(job.id, cell));
    cell.appendChild(btn);
  }
}

async function requestTailor(jobId, cell) {
  try {
    const data = await api(`/api/jobs/${jobId}/tailor-request`, {
      method: "POST",
      body: JSON.stringify({ profile: currentProfile() }),
    });
    cell.innerHTML = `<span class="hint">${escapeHtml(data.next_step)}</span>`;
  } catch (err) {
    cell.innerHTML = `<span class="hint">Failed: ${escapeHtml(err.message)}</span>`;
  }
}

// ---------------- Suggestions review modal ----------------

let currentSuggestionsJobId = null;
let lastModalStatus = null;

async function openSuggestionsModal(jobId) {
  currentSuggestionsJobId = jobId;
  lastModalStatus = null;
  $("tailor-modal").classList.remove("hidden");
  $("tailor-modal-title").textContent = `Tailor job #${jobId}`;
  $("tailor-modal-status").textContent = "Loading...";
  $("tailor-modal-scores").textContent = "";
  $("suggestions-groups").innerHTML = "";
  $("tailor-modal-controls").classList.add("hidden");
  await refreshSuggestionsModal();
}

async function refreshSuggestionsModal() {
  if (!currentSuggestionsJobId) return;
  try {
    const [job, sugg] = await Promise.all([
      api(`/api/jobs/${currentSuggestionsJobId}?profile=${encodeURIComponent(currentProfile())}`),
      api(`/api/jobs/${currentSuggestionsJobId}/suggestions?profile=${encodeURIComponent(currentProfile())}`),
    ]);
    // Once suggestions are ready and rendered, stop re-rendering on every
    // poll tick — the user may have checkboxes selected and a re-render
    // would silently wipe their picks out from under them.
    if (sugg.tailor_status === lastModalStatus && lastModalStatus === "suggestions_ready") {
      return;
    }
    lastModalStatus = sugg.tailor_status;
    renderSuggestionsModal(job, sugg);
  } catch (err) {
    // ignore transient errors during background polling
  }
}

function renderSuggestionsModal(job, sugg) {
  const profile = currentProfile();
  const status = sugg.tailor_status;

  $("tailor-modal-scores").innerHTML = job.base_score != null
    ? `Current match score: <strong>${job.base_score}%</strong>` +
      (job.tailored_score != null ? ` &nbsp;→&nbsp; Latest tailored score: <strong>${job.tailored_score}%</strong>` : "")
    : "";

  if (status === "suggestions_requested") {
    $("tailor-modal-status").innerHTML = `Claude Code is reading the resume and this job's description to propose suggestions — ask it: <strong>"Generate tailoring suggestions for job #${job.id}"</strong> if it hasn't started yet. This updates automatically.`;
    $("tailor-modal-controls").classList.add("hidden");
    $("suggestions-groups").innerHTML = "";
    return;
  }
  if (status === "apply_requested") {
    $("tailor-modal-status").innerHTML = `Applying your selected changes — ask Claude Code: <strong>"Apply suggestions for job #${job.id}"</strong> if it hasn't started yet. This updates automatically.`;
    $("tailor-modal-controls").classList.add("hidden");
    $("suggestions-groups").innerHTML = "";
    return;
  }
  if (status === "done") {
    $("tailor-modal-status").innerHTML = `Done. <a href="/api/jobs/${job.id}/tailored-resume?profile=${encodeURIComponent(profile)}" target="_blank">Download tailored resume</a>. You can ask Claude Code to tailor again against this same job if you want another pass.`;
    $("tailor-modal-controls").classList.add("hidden");
    $("suggestions-groups").innerHTML = "";
    return;
  }
  if (!sugg.items || !sugg.items.length) {
    $("tailor-modal-status").textContent = "No suggestions available yet.";
    $("tailor-modal-controls").classList.add("hidden");
    return;
  }

  $("tailor-modal-status").textContent = "Review each suggestion below. Check the ones you want applied, then click Apply Selected & Re-Score — nothing is written to your resume until you do.";
  $("tailor-modal-controls").classList.remove("hidden");
  $("select-all-suggestions").checked = false;

  const groups = {};
  const order = [];
  for (const item of sugg.items) {
    const key = item.section + (item.subsection ? " — " + item.subsection : "");
    if (!groups[key]) { groups[key] = []; order.push(key); }
    groups[key].push(item);
  }

  const container = $("suggestions-groups");
  container.innerHTML = "";
  for (const groupName of order) {
    const groupDiv = document.createElement("div");
    groupDiv.className = "suggestion-group";
    const h4 = document.createElement("h4");
    h4.textContent = groupName;
    groupDiv.appendChild(h4);

    for (const item of groups[groupName]) {
      const card = document.createElement("label");
      card.className = "suggestion-card";
      card.innerHTML = `
        <input type="checkbox" class="suggestion-checkbox" value="${escapeAttr(item.id)}" />
        <div class="suggestion-body">
          <div class="suggestion-top">
            <span class="suggestion-action">${escapeHtml((item.action || "").replace(/_/g, " "))}</span>
            <span class="point-impact">+${item.point_impact} pts</span>
          </div>
          ${item.current_text ? `<div class="suggestion-current">Current: ${escapeHtml(item.current_text)}</div>` : ""}
          <div class="suggestion-suggested">${escapeHtml(item.suggested_text)}</div>
          <div class="suggestion-rationale">${escapeHtml(item.rationale)}</div>
        </div>
      `;
      groupDiv.appendChild(card);
    }
    container.appendChild(groupDiv);
  }
}

$("select-all-suggestions").addEventListener("change", (e) => {
  document.querySelectorAll(".suggestion-checkbox").forEach((cb) => { cb.checked = e.target.checked; });
});

$("apply-suggestions-btn").addEventListener("click", async () => {
  const selected = Array.from(document.querySelectorAll(".suggestion-checkbox:checked")).map((cb) => cb.value);
  if (!selected.length) {
    $("tailor-modal-status").textContent = "Select at least one suggestion first.";
    return;
  }
  $("tailor-modal-status").textContent = "Queuing...";
  try {
    const data = await api(`/api/jobs/${currentSuggestionsJobId}/apply-suggestions`, {
      method: "POST",
      body: JSON.stringify({ selected_ids: selected, profile: currentProfile() }),
    });
    lastModalStatus = "apply_requested";
    $("tailor-modal-status").innerHTML = data.next_step;
    $("tailor-modal-controls").classList.add("hidden");
    $("suggestions-groups").innerHTML = "";
    if (selectedRequestId) loadJobs(selectedRequestId);
  } catch (err) {
    $("tailor-modal-status").textContent = "Failed: " + err.message;
  }
});

$("tailor-modal-close").addEventListener("click", () => {
  $("tailor-modal").classList.add("hidden");
  currentSuggestionsJobId = null;
  lastModalStatus = null;
});

function scoreBucket(score) {
  if (score == null) return "score-none";
  if (score >= 70) return "score-good";
  if (score >= 50) return "score-fair";
  return "score-low";
}

function escapeHtml(s) {
  return (s || "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}
function escapeAttr(s) { return escapeHtml(s); }

// ---------------- Polling ----------------

setInterval(() => {
  loadRequests();
  if (selectedRequestId) loadJobs(selectedRequestId);
  if (currentSuggestionsJobId) refreshSuggestionsModal();
}, 5000);

refreshWorkbookHint();
loadRequests();
