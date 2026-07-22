"""
main.py — FastAPI app for the Job Search Assistant.

This server is deliberately "dumb": it stores search requests and jobs (one
Excel workbook per user under data/), and serves a UI. It does NOT search
job boards and does NOT tailor resumes itself — those steps need a real
agent with web-search/browsing tools (see CLAUDE.md at the repo root for
exactly what to do). The UI queues a request; you (via Claude Code) fulfill
it and POST the results back.

Run: pip install -r requirements.txt && python run.py
Then open http://localhost:8000
"""
import os
import json
import shutil
from typing import Optional, List

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from server import db

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESUMES_DIR = os.path.join(BASE_DIR, "resumes")
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

app = FastAPI(title="Job Search Assistant")


@app.on_event("startup")
def _startup():
    os.makedirs(RESUMES_DIR, exist_ok=True)
    db.init_db()


# db.py stores rows with PascalCase keys (they double as the Excel column
# headers). The JSON API and CLAUDE.md's instructions use snake_case —
# convert at the boundary so nothing outside db.py needs to know Excel is
# the storage format.
_SEARCH_REQUEST_MAP = {
    "ID": "id", "RoleQuery": "role_query", "Keywords": "keywords",
    "Location": "location", "RecencyHours": "recency_hours",
    "ResumeFilename": "resume_filename", "Status": "status", "Notes": "notes",
    "CreatedAt": "created_at", "CompletedAt": "completed_at",
}
_JOB_MAP = {
    "ID": "id", "SearchRequestID": "search_request_id", "Source": "source",
    "Company": "company", "Role": "role", "URL": "url", "Location": "location",
    "EmploymentType": "employment_type", "PostedNote": "posted_note",
    "BaseScore": "base_score", "BaseScoreJSON": "base_score_json",
    "JDText": "jd_text", "TailorStatus": "tailor_status",
    "TailoredScore": "tailored_score", "TailoredScoreJSON": "tailored_score_json",
    "TailoredResumePath": "tailored_resume_path", "CreatedAt": "created_at",
    "SuggestionsJSON": "suggestions_json", "SelectedSuggestionIds": "selected_suggestion_ids",
}


def _conv(row, mapping):
    if row is None:
        return None
    return {mapping.get(k, k): v for k, v in row.items()}


def _conv_list(rows, mapping):
    return [_conv(r, mapping) for r in rows]


# ---------------- Resume upload ----------------

@app.post("/api/resume")
async def upload_resume(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".docx"):
        raise HTTPException(400, "Only .docx resumes are supported right now.")
    safe_name = "".join(c for c in file.filename if c.isalnum() or c in "._-") or "resume.docx"
    dest = os.path.join(RESUMES_DIR, safe_name)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"filename": safe_name}


class ResumePathIn(BaseModel):
    path: str  # absolute path to an existing .docx on this machine


@app.post("/api/resume/from-path")
def use_resume_from_path(payload: ResumePathIn):
    """Alternative to uploading: point at a resume that already exists
    somewhere on disk (e.g. one you already maintain for a different
    pipeline) instead of re-uploading it through the browser every time."""
    src = payload.path.strip().strip('"')
    if not src:
        raise HTTPException(400, "path is required")
    if not src.lower().endswith(".docx"):
        raise HTTPException(400, "Only .docx resumes are supported right now.")
    if not os.path.isfile(src):
        raise HTTPException(400, f"No file found at: {src}")
    basename = os.path.basename(src)
    safe_name = "".join(c for c in basename if c.isalnum() or c in "._-") or "resume.docx"
    dest = os.path.join(RESUMES_DIR, safe_name)
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copyfile(src, dest)
    return {"filename": safe_name, "source_path": src}


# ---------------- Search requests ----------------

class SearchRequestIn(BaseModel):
    role_query: str
    keywords: str = ""
    location: str = ""
    resume_filename: str
    recency_hours: int = 24  # 24, 48, or 72
    profile: str = "default"  # which user's Excel workbook this belongs to


@app.post("/api/search-requests")
def create_search_request(payload: SearchRequestIn):
    if not payload.role_query.strip():
        raise HTTPException(400, "role_query is required")
    if not os.path.exists(os.path.join(RESUMES_DIR, payload.resume_filename)):
        raise HTTPException(400, f"Resume '{payload.resume_filename}' was not found — upload it first.")
    if payload.recency_hours not in (24, 48, 72):
        raise HTTPException(400, "recency_hours must be 24, 48, or 72")
    req_id = db.create_search_request(
        payload.role_query.strip(), payload.keywords.strip(), payload.location.strip(),
        payload.resume_filename, payload.recency_hours, profile=payload.profile,
    )
    return {
        "id": req_id,
        "status": "pending",
        "profile": payload.profile,
        "next_step": f"Ask Claude Code: \"Process job search request #{req_id}\""
                      + (f" for profile '{payload.profile}'" if payload.profile != "default" else ""),
    }


@app.get("/api/search-requests")
def api_list_search_requests(status: Optional[str] = None, profile: str = "default"):
    return _conv_list(db.list_search_requests(status, profile=profile), _SEARCH_REQUEST_MAP)


@app.get("/api/search-requests/{request_id}")
def api_get_search_request(request_id: int, profile: str = "default"):
    row = db.get_search_request(request_id, profile=profile)
    if not row:
        raise HTTPException(404, "search request not found")
    return _conv(row, _SEARCH_REQUEST_MAP)


class SearchRequestStatusIn(BaseModel):
    status: str
    notes: Optional[str] = None
    profile: str = "default"


@app.post("/api/search-requests/{request_id}/status")
def api_set_search_request_status(request_id: int, payload: SearchRequestStatusIn):
    if not db.get_search_request(request_id, profile=payload.profile):
        raise HTTPException(404, "search request not found")
    if payload.status not in ("pending", "in_progress", "completed", "failed"):
        raise HTTPException(400, "invalid status")
    db.update_search_request_status(request_id, payload.status, payload.notes, profile=payload.profile)
    return {"ok": True}


class JobIn(BaseModel):
    source: str
    company: str
    role: str
    url: str
    location: str = ""
    employment_type: str = ""
    posted_note: str = ""
    base_score: Optional[int] = None
    base_score_json: Optional[dict] = None
    jd_text: str = ""


class JobsBulkIn(BaseModel):
    jobs: List[JobIn]
    profile: str = "default"


@app.post("/api/search-requests/{request_id}/jobs")
def api_add_jobs(request_id: int, payload: JobsBulkIn):
    if not db.get_search_request(request_id, profile=payload.profile):
        raise HTTPException(404, "search request not found")
    jobs = [j.dict() for j in payload.jobs]
    inserted = db.bulk_insert_jobs(request_id, jobs, profile=payload.profile)
    return {"inserted": inserted, "skipped_duplicates": len(jobs) - inserted}


# ---------------- Jobs ----------------

@app.get("/api/jobs")
def api_list_jobs(search_request_id: Optional[int] = None, profile: str = "default"):
    return _conv_list(db.list_jobs(search_request_id, profile=profile), _JOB_MAP)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: int, profile: str = "default"):
    row = db.get_job(job_id, profile=profile)
    if not row:
        raise HTTPException(404, "job not found")
    return _conv(row, _JOB_MAP)


@app.get("/api/jobs/tailor-requests")
def api_list_tailor_requests(status: str = "suggestions_requested", profile: str = "default"):
    """Generic poll endpoint for Claude Code. Pass status=suggestions_requested
    to find jobs waiting on Phase A (propose suggestions), or
    status=apply_requested for jobs waiting on Phase B (apply the user's
    selected suggestions)."""
    return _conv_list(db.list_tailor_requests(status, profile=profile), _JOB_MAP)


class ProfileIn(BaseModel):
    profile: str = "default"


@app.post("/api/jobs/{job_id}/tailor-request")
def api_request_tailor(job_id: int, payload: ProfileIn = ProfileIn()):
    """Phase A kickoff: the user clicked 'Tailor' on a job. This does NOT
    write anything to the resume — it just asks Claude Code to propose
    suggestions for review."""
    job = db.get_job(job_id, profile=payload.profile)
    if not job:
        raise HTTPException(404, "job not found")
    if not job.get("JDText"):
        raise HTTPException(400, "This job has no saved JD text yet, so it can't be tailored against it.")
    db.set_tailor_status(job_id, "suggestions_requested", profile=payload.profile)
    return {"ok": True, "next_step": f"Ask Claude Code: \"Generate tailoring suggestions for job #{job_id}\""
                                      + (f" for profile '{payload.profile}'" if payload.profile != "default" else "")}


class TailorStatusIn(BaseModel):
    status: str
    profile: str = "default"


_TAILOR_STATUSES = (
    "none", "suggestions_requested", "suggestions_ready", "apply_requested",
    "in_progress", "done", "failed",
)


@app.post("/api/jobs/{job_id}/tailor-status")
def api_set_tailor_status(job_id: int, payload: TailorStatusIn):
    if not db.get_job(job_id, profile=payload.profile):
        raise HTTPException(404, "job not found")
    if payload.status not in _TAILOR_STATUSES:
        raise HTTPException(400, "invalid status")
    db.set_tailor_status(job_id, payload.status, profile=payload.profile)
    return {"ok": True}


# ---------------- Tailoring suggestions (propose -> review -> apply) ----------------
#
# Phase A: Claude Code reads the resume + JD, computes REAL suggestions (each
# with an actually-tested point_impact, not a guess), and POSTs them here.
# Phase B: the user reviews them in the UI, checks the ones they want, and
# POSTs the selected ids to /apply-suggestions. That flips the job to
# apply_requested. Claude Code then applies ONLY those items to the resume
# and posts the final result via /tailor-result as before. Nothing ever
# touches the resume file until the user has explicitly selected it.

class SuggestionItem(BaseModel):
    id: str
    section: str  # e.g. "Technical Skills", "Summary", "Experience"
    subsection: Optional[str] = None  # e.g. company name, for Experience bullets
    action: str  # add_skill | rewrite_summary | rewrite_bullet | add_bullet
    current_text: Optional[str] = None
    suggested_text: str
    rationale: str
    point_impact: int


class SuggestionsIn(BaseModel):
    items: List[SuggestionItem]
    profile: str = "default"


@app.post("/api/jobs/{job_id}/suggestions")
def api_post_suggestions(job_id: int, payload: SuggestionsIn):
    job = db.get_job(job_id, profile=payload.profile)
    if not job:
        raise HTTPException(404, "job not found")
    db.set_suggestions(job_id, [item.dict() for item in payload.items], profile=payload.profile)
    return {"ok": True, "count": len(payload.items)}


@app.get("/api/jobs/{job_id}/suggestions")
def api_get_suggestions(job_id: int, profile: str = "default"):
    job = db.get_job(job_id, profile=profile)
    if not job:
        raise HTTPException(404, "job not found")
    items = json.loads(job["SuggestionsJSON"]) if job.get("SuggestionsJSON") else []
    selected_ids = json.loads(job["SelectedSuggestionIds"]) if job.get("SelectedSuggestionIds") else None
    return {"tailor_status": job.get("TailorStatus"), "items": items, "selected_ids": selected_ids}


class ApplySuggestionsIn(BaseModel):
    selected_ids: List[str]
    profile: str = "default"


@app.post("/api/jobs/{job_id}/apply-suggestions")
def api_apply_suggestions(job_id: int, payload: ApplySuggestionsIn):
    job = db.get_job(job_id, profile=payload.profile)
    if not job:
        raise HTTPException(404, "job not found")
    if not job.get("SuggestionsJSON"):
        raise HTTPException(400, "No suggestions have been generated for this job yet.")
    db.set_selected_suggestions(job_id, payload.selected_ids, profile=payload.profile)
    return {"ok": True, "next_step": f"Ask Claude Code: \"Apply suggestions for job #{job_id}\""
                                      + (f" for profile '{payload.profile}'" if payload.profile != "default" else "")}


class TailorResultIn(BaseModel):
    tailored_score: int
    tailored_score_json: Optional[dict] = None
    tailored_resume_filename: str  # filename inside resumes/, not a full path
    profile: str = "default"


@app.post("/api/jobs/{job_id}/tailor-result")
def api_tailor_result(job_id: int, payload: TailorResultIn):
    if not db.get_job(job_id, profile=payload.profile):
        raise HTTPException(404, "job not found")
    resume_path = os.path.join(RESUMES_DIR, payload.tailored_resume_filename)
    if not os.path.exists(resume_path):
        raise HTTPException(400, f"Tailored resume file not found at {resume_path}")
    db.set_tailor_result(job_id, payload.tailored_score, payload.tailored_score_json,
                          payload.tailored_resume_filename, profile=payload.profile)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/tailored-resume")
def api_download_tailored_resume(job_id: int, profile: str = "default"):
    job = db.get_job(job_id, profile=profile)
    if not job or not job.get("TailoredResumePath"):
        raise HTTPException(404, "no tailored resume for this job yet")
    path = os.path.join(RESUMES_DIR, job["TailoredResumePath"])
    if not os.path.exists(path):
        raise HTTPException(404, "tailored resume file missing on disk")
    return FileResponse(path, filename=job["TailoredResumePath"])


@app.get("/api/resumes")
def api_list_resumes():
    if not os.path.isdir(RESUMES_DIR):
        return []
    return sorted(f for f in os.listdir(RESUMES_DIR) if f.lower().endswith(".docx"))


@app.get("/api/workbook-path")
def api_workbook_path(profile: str = "default"):
    """Lets the UI show the user exactly where their Excel file lives."""
    return {"path": db.workbook_path(profile)}


# ---------------- Frontend (static) ----------------

app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))
