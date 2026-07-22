"""
db.py — per-user Excel storage.

Originally this used SQLite, but that's a binary file the user can't casually
open, it failed outright on one sandbox's network-mounted filesystem, and it
doesn't match how the rest of this workflow already operates (the daily
job-search pipeline this app was generalized from already logs everything to
plain CSVs the user reviews directly). Excel is the better fit: each user
gets their own workbook under data/, openable in Excel/LibreOffice/Numbers
at any time, with two sheets — SearchRequests and Jobs.

Every write re-reads the whole workbook, mutates it, and re-saves under a
lock. That's plenty fast at this scale (a local, single-person tool with at
most a few hundred rows) and avoids any partial-write corruption from two
requests landing at once.
"""
import os
import re
import json
import threading
from datetime import datetime, timezone

from openpyxl import Workbook, load_workbook

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("JSA_DATA_DIR") or os.path.join(BASE_DIR, "data")

SEARCH_REQUEST_COLS = [
    "ID", "RoleQuery", "Keywords", "Location", "RecencyHours",
    "ResumeFilename", "Status", "Notes", "CreatedAt", "CompletedAt",
]
JOB_COLS = [
    "ID", "SearchRequestID", "Source", "Company", "Role", "URL", "Location",
    "EmploymentType", "PostedNote", "BaseScore", "BaseScoreJSON", "JDText",
    "TailorStatus", "TailoredScore", "TailoredScoreJSON", "TailoredResumePath",
    "CreatedAt",
    # TailorStatus values: none | suggestions_requested | suggestions_ready |
    # apply_requested | done. SuggestionsJSON holds the full proposal (see
    # main.py's suggestions endpoints); SelectedSuggestionIds holds what the
    # user actually approved before anything gets written to the resume.
    "SuggestionsJSON", "SelectedSuggestionIds",
]

_locks = {}
_locks_guard = threading.Lock()


def _lock_for(profile):
    with _locks_guard:
        if profile not in _locks:
            _locks[profile] = threading.Lock()
        return _locks[profile]


def _now():
    return datetime.now(timezone.utc).isoformat()


def _safe_profile(profile):
    profile = (profile or "default").strip() or "default"
    return re.sub(r'[^a-zA-Z0-9_\-]', '_', profile)[:60]


def workbook_path(profile="default"):
    os.makedirs(DATA_DIR, exist_ok=True)
    return os.path.join(DATA_DIR, f"{_safe_profile(profile)}_job_search.xlsx")


def _new_workbook():
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "SearchRequests"
    ws1.append(SEARCH_REQUEST_COLS)
    ws2 = wb.create_sheet("Jobs")
    ws2.append(JOB_COLS)
    return wb


def _load(profile):
    path = workbook_path(profile)
    if not os.path.exists(path):
        wb = _new_workbook()
        wb.save(path)
        return wb
    wb = load_workbook(path)
    # heal older/partial workbooks missing a sheet
    if "SearchRequests" not in wb.sheetnames:
        ws = wb.create_sheet("SearchRequests", 0)
        ws.append(SEARCH_REQUEST_COLS)
    if "Jobs" not in wb.sheetnames:
        ws = wb.create_sheet("Jobs")
        ws.append(JOB_COLS)
    return wb


def _save(wb, profile):
    wb.save(workbook_path(profile))


def _rows_as_dicts(ws, cols):
    """Robust to older workbooks saved before a column was added — missing
    trailing values just read back as None instead of raising IndexError."""
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0] is None:
            continue
        out.append({col: (row[i] if i < len(row) else None) for i, col in enumerate(cols)})
    return out


def _next_id(ws):
    max_id = 0
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=1, values_only=True):
        if row[0] is not None:
            max_id = max(max_id, int(row[0]))
    return max_id + 1


def init_db(profile="default"):
    """Kept as init_db() for parity with the old sqlite API — just ensures
    the workbook exists."""
    with _lock_for(profile):
        wb = _load(profile)
        _save(wb, profile)


# ---------- search_requests ----------

def create_search_request(role_query, keywords, location, resume_filename,
                           recency_hours=24, profile="default"):
    if recency_hours not in (24, 48, 72):
        recency_hours = 24
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["SearchRequests"]
        new_id = _next_id(ws)
        ws.append([new_id, role_query, keywords, location, recency_hours,
                   resume_filename, "pending", "", _now(), None])
        _save(wb, profile)
    return new_id


def list_search_requests(status=None, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        rows = _rows_as_dicts(wb["SearchRequests"], SEARCH_REQUEST_COLS)
    if status:
        rows = [r for r in rows if r["Status"] == status]
    return sorted(rows, key=lambda r: -r["ID"])


def get_search_request(request_id, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        rows = _rows_as_dicts(wb["SearchRequests"], SEARCH_REQUEST_COLS)
    for r in rows:
        if r["ID"] == request_id:
            return r
    return None


def update_search_request_status(request_id, status, notes=None, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["SearchRequests"]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == request_id:
                row[6].value = status  # Status
                if notes is not None:
                    row[7].value = notes  # Notes
                if status == "completed":
                    row[9].value = _now()  # CompletedAt
                break
        _save(wb, profile)


# ---------- jobs ----------

def bulk_insert_jobs(search_request_id, jobs, profile="default"):
    """jobs: list of dicts with keys source, company, role, url, location,
    employment_type, posted_note, base_score, base_score_json, jd_text.
    Skips duplicates (same search_request_id + url)."""
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["Jobs"]
        existing_urls = set()
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[0] is not None and row[1] == search_request_id:
                existing_urls.add(row[5])  # URL column

        inserted = 0
        for j in jobs:
            url = j.get("url", "")
            if url in existing_urls:
                continue
            new_id = _next_id(ws)
            ws.append([
                new_id, search_request_id,
                j.get("source", "Other"), j.get("company", ""), j.get("role", ""),
                url, j.get("location", ""), j.get("employment_type", ""),
                j.get("posted_note", ""), j.get("base_score"),
                json.dumps(j.get("base_score_json")) if j.get("base_score_json") else None,
                j.get("jd_text", ""), "none", None, None, None, _now(),
                None, None,  # SuggestionsJSON, SelectedSuggestionIds
            ])
            existing_urls.add(url)
            inserted += 1
        _save(wb, profile)
    return inserted


def list_jobs(search_request_id=None, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        rows = _rows_as_dicts(wb["Jobs"], JOB_COLS)
    if search_request_id is not None:
        rows = [r for r in rows if r["SearchRequestID"] == search_request_id]
    rows.sort(key=lambda r: (-(r["BaseScore"] or -1), -r["ID"]))
    return rows


def get_job(job_id, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        rows = _rows_as_dicts(wb["Jobs"], JOB_COLS)
    for r in rows:
        if r["ID"] == job_id:
            return r
    return None


def list_tailor_requests(status="requested", profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        rows = _rows_as_dicts(wb["Jobs"], JOB_COLS)
    rows = [r for r in rows if r["TailorStatus"] == status]
    return sorted(rows, key=lambda r: r["ID"])


def set_tailor_status(job_id, status, profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["Jobs"]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == job_id:
                row[12].value = status  # TailorStatus
                break
        _save(wb, profile)


def set_tailor_result(job_id, tailored_score, tailored_score_json, tailored_resume_path,
                       profile="default"):
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["Jobs"]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == job_id:
                row[12].value = "done"      # TailorStatus
                row[13].value = tailored_score
                row[14].value = json.dumps(tailored_score_json) if tailored_score_json else None
                row[15].value = tailored_resume_path
                break
        _save(wb, profile)


def set_suggestions(job_id, suggestions, profile="default"):
    """Claude Code posts the proposed suggestions (grouped, with rationale
    and a real computed point_impact per item) here. Nothing gets written
    to the actual resume yet — this is the review stage."""
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["Jobs"]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == job_id:
                row[12].value = "suggestions_ready"  # TailorStatus
                _ensure_row_width(row, ws, 19)
                row[17].value = json.dumps(suggestions)  # SuggestionsJSON
                break
        _save(wb, profile)


def set_selected_suggestions(job_id, selected_ids, profile="default"):
    """User picked which suggestions to actually apply. Queues the apply
    step for Claude Code — still nothing written to the resume until that
    runs."""
    with _lock_for(profile):
        wb = _load(profile)
        ws = wb["Jobs"]
        for row in ws.iter_rows(min_row=2):
            if row[0].value == job_id:
                row[12].value = "apply_requested"  # TailorStatus
                _ensure_row_width(row, ws, 19)
                row[18].value = json.dumps(selected_ids)  # SelectedSuggestionIds
                break
        _save(wb, profile)


def _ensure_row_width(row, ws, min_width):
    """Guards against writing to a column index that doesn't exist yet on
    an older row (shouldn't happen once _new_workbook always writes the
    full header, but cheap insurance)."""
    if len(row) < min_width:
        raise RuntimeError(
            f"Row only has {len(row)} cells, expected at least {min_width} — "
            "workbook may predate the Suggestions columns; delete the .xlsx "
            "under data/ to regenerate it with the current schema."
        )
