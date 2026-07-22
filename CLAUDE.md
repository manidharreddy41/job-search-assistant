# Job Search Assistant — instructions for Claude Code

This app finds jobs matching a resume + target role, shows them with an ATS
match score, and lets the user tailor their resume against a specific job on
demand. It works for ANY resume, ANY role, ANY person — nothing here is
hardcoded to one candidate.

## What this app deliberately does NOT do
- Does not open browser tabs automatically.
- Does not tailor every resume automatically — only when the user clicks "Tailor" on a specific job.
- Does not email, message, or contact anyone.
- Does not auto-apply to anything. It shows an "Apply →" link; the human clicks it and applies themselves.
- Is not a scheduled/background pipeline. It runs when the user is present and asks you to process a request.

If asked to add any of the above, don't silently build it in — that's a scope change, ask first.

## Architecture
- `server/main.py` — FastAPI app. Serves the frontend and the JSON API (which uses snake_case field names regardless of storage format).
- `server/db.py` — storage layer. Each user gets their OWN Excel workbook at `data/<profile>_job_search.xlsx` (two sheets: SearchRequests, Jobs) — not a shared database. The user can open this file directly in Excel at any time to see exactly what the app knows; it's the source of truth, not a cache. `profile` defaults to `"default"` if the user never entered a name in the UI.
- `server/ats_scorer.py` — role-agnostic ATS scorer. Deterministic, no network/API key needed.
  `python3 server/ats_scorer.py <resume.docx> "<jd_text>" "<Company>" "<Role>"` → JSON with score/breakdown/matched/missing keywords.
- `server/tailor_resume.py` — reusable, generalized tailoring script (see the tailor-request section below for how it's used). Written once, called forever — never recreated per user or per session.
- `frontend/` — plain HTML/CSS/JS, no build step.
- `resumes/` — uploaded + tailored resumes live here (flat directory, filenames are the identifiers used by the API). Shared across profiles since filenames are already unique per upload.

Every API call in this doc that reads or writes job-search data takes an optional `profile` (query param on GET, body field on POST, defaults to `"default"`). If the user told you their name, use it — that's what routes reads/writes to their own workbook instead of the shared default one.

## Running it
```
pip install -r requirements.txt
python run.py
```
Open http://localhost:8000. That's the whole setup — no database server, no npm, no API key required just to run it.

## YOUR JOB: fulfilling search requests

The UI lets the user upload a resume, type a role/keywords/location, pick a
recency window (24h / 48h / 72h — user-selectable, NOT fixed), and click
"Queue search". That creates a row in `search_requests` with status=`pending`
and prints the exact prompt for the user to give you, e.g.:
> "Process job search request #7"

When the user asks you to process a search request:

1. `GET /api/search-requests/{id}` to read `role_query`, `keywords`, `location`, `recency_hours`, `resume_filename`.
2. `POST /api/search-requests/{id}/status {"status": "in_progress"}`.
3. Search for real, currently-live postings matching the role, posted/updated within the LAST `recency_hours` HOURS ONLY (this is user-selected per request — 24, 48, or 72 — never default to a different window). Use whatever tools you actually have connected in this session:
   - Dice/Indeed/ZipRecruiter MCP connectors if connected (ToolSearch for "dice jobs", "ziprecruiter", "indeed jobs" if not already loaded).
   - Claude-in-Chrome extension for LinkedIn and Kforce's career site (linkedin.com/jobs/search, kforce.com) if connected — short 2-3 word keyword queries work better than long phrases on LinkedIn's search.
   - WebSearch as a general fallback for any source, and for boards with no connector (Glassdoor, company career pages, other staffing sites).
   - If a source isn't reachable, just skip it and say so when you report back — don't block on it.
4. For each candidate posting: fetch the REAL job description text (web_fetch for static pages; Chrome navigate + get_page_text for JS-heavy pages like LinkedIn/Dice; skip a listing rather than scoring it from a search snippet).
5. Score it: `python3 server/ats_scorer.py resumes/<resume_filename> "<jd_text>" "<Company>" "<Role>"` → use the `score` field as `base_score` and the full JSON as `base_score_json`.
6. Dedupe against what's already in the DB for this request (`GET /api/jobs?search_request_id={id}`, check URLs) before adding.
7. Aim for a reasonable, genuinely-matching set — don't pad with irrelevant results just to hit a number. Something in the 10-30 range per request is typical; fewer is fine if fewer genuinely match.
8. `POST /api/search-requests/{id}/jobs` with `{"jobs": [...]}`, each job having: `source`, `company`, `role`, `url`, `location`, `employment_type`, `posted_note` (e.g. "posted 6 hours ago" — the actual evidence of recency you saw), `base_score`, `base_score_json`, `jd_text`.
9. `POST /api/search-requests/{id}/status {"status": "completed"}` (or `"failed"` with `notes` explaining why, if a hard blocker stopped you — never silently leave it stuck on `in_progress`).

Never fabricate a job posting, a URL, or a score. If you can't verify a real posting exists at a URL, don't add it.

## YOUR JOB: fulfilling tailor requests

This is a **two-phase propose → review → apply flow**, not a one-shot edit. The UI shows the user grouped, checkbox-selectable suggestions (Technical Skills / Summary / Experience — per company) with a rationale and a REAL point-impact for each — the user picks which ones they want, then you apply only those. Nothing is ever written to the resume file during Phase A. `TailorStatus` moves through: `none → suggestions_requested → suggestions_ready → apply_requested → done`.

**Never write a fresh tailoring script for this.** `server/tailor_resume.py` and `server/ats_scorer.py` already exist, are fully generalized (any resume, any JD, any company/role — nothing hardcoded), and are checked into this repo permanently. Reuse their functions (`extract_keywords_dynamic`, `kw_regex`, `score_resume`, `tailor()`) — don't reimplement keyword extraction or scoring inline, and don't create a new one-off script per user or per session.

### Phase A — propose suggestions (triggered by `tailor_status = suggestions_requested`, prompt: "Generate tailoring suggestions for job #N")

1. `GET /api/jobs/{id}` to read `jd_text`, `company`, `role`, `base_score`. Find the ORIGINAL resume via the parent search request's `resume_filename` (`GET /api/search-requests/{search_request_id}`).
2. Extract matched/missing JD keywords using `ats_scorer.extract_keywords_dynamic(jd_text, role=role)` + `kw_regex` against the resume text — same functions `tailor_resume.py` uses internally.
3. Open the resume and read it alongside the real `jd_text`, using your own judgment to draft a candidate list of suggestions across three kinds:
   - **`add_skill`** (section: "Technical Skills") — a missing JD keyword that's either bare-truthful to add (a real tool/skill this person plausibly has evidence for) or, better, genuinely mentioned/implied elsewhere in the resume but not in the Skills list.
   - **`rewrite_summary`** (section: "Summary") — a reworded professional summary that leads with this JD's priorities, built ONLY from claims already true elsewhere in the resume.
   - **`rewrite_bullet`** / **`add_bullet`** (section: "Experience", subsection: the company name) — an existing bullet rewritten in the JD's own terminology for the SAME real work (not a new claim), or occasionally a new bullet if it's truthfully assembling scattered-but-real facts from elsewhere in the resume.
   - Never propose a suggestion claiming a project, tool, metric, or outcome that isn't truthfully grounded in what's already somewhere in this specific resume. If nothing supports a missing keyword, don't force it — leave it out.
4. **Compute a REAL `point_impact` for every suggestion — never guess a number.** For each candidate: make a temp copy of the ORIGINAL resume (`tempfile`), apply ONLY that one change to the copy (edit the skills line / replace the one bullet / replace the summary paragraph using `python-docx`), run `ats_scorer.score_resume()` on the temp copy against `jd_text`, and set `point_impact = round(new_score - base_score)`. Discard the temp file. Test each suggestion independently from the same original baseline (not cumulatively) — this is what makes the number honest instead of order-dependent.
5. Build the suggestion list (each item: `id` (short stable string, e.g. `"skill-snowflake"`, `"bullet-acme-1"`), `section`, `subsection` (null for Skills/Summary), `action`, `current_text` (null for additions), `suggested_text`, `rationale` (1 sentence — why this helps for THIS job), `point_impact`).
6. `POST /api/jobs/{id}/suggestions {"items": [...], "profile": "..."}` — this automatically flips `tailor_status` to `suggestions_ready`. Nothing has touched the resume file yet.
7. Tell the user suggestions are ready to review in the UI (open the job's "Review suggestions" button).

### Phase B — apply selected suggestions (triggered by `tailor_status = apply_requested`, prompt: "Apply suggestions for job #N")

1. `GET /api/jobs/{id}/suggestions` to get the full item list plus `selected_ids` (only these are approved — everything else the user left unchecked, leave out).
2. Open the ORIGINAL resume fresh (not a Phase-A temp copy) and apply ONLY the selected items for real, using the exact `suggested_text` already vetted in Phase A (don't improvise something different now):
   - `add_skill` → append to the Skills line, bolded, matching `tailor_resume.py`'s bolding style (reuse `_rebuild_with_bold` from `server/tailor_resume.py` if convenient).
   - `rewrite_summary` → replace the summary paragraph's text.
   - `rewrite_bullet` → replace that bullet's text; `add_bullet` → insert a new paragraph in the right place under that company.
3. Save as `resumes/Resume_<Company>_<Role>.docx` (sanitize company/role into a safe filename).
4. Score the final resume for real: `python3 server/ats_scorer.py resumes/Resume_<Company>_<Role>.docx "<jd_text>" "<Company>" "<Role>"` → this is the actual "after" score (it may differ slightly from the sum of individual `point_impact`s since keyword-coverage scoring isn't perfectly additive — that's expected and fine).
5. `POST /api/jobs/{id}/tailor-result {"tailored_score": <after score>, "tailored_score_json": <full json>, "tailored_resume_filename": "Resume_<Company>_<Role>.docx"}` — this automatically flips `tailor_status` to `done`.
6. Tell the user the final score and exactly which suggestions got applied.

## File-write note
Plain `pip install`-only environment — no special mount quirks here (unlike the
D:\claude daily-job-search pipeline this app was generalized from, where the
mounted drive silently truncated large Write/Edit-tool writes and SQLite
outright failed with a disk I/O error on that mount). Normal file writes are
fine, and this app never uses SQLite for exactly that reason — everything
goes through the Excel workbook helpers in `server/db.py`, which is just
regular file I/O.
