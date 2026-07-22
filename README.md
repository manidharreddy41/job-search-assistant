# Job Search Assistant

Upload a resume, tell it what role you want, get back a list of matching
job postings with an ATS match score and an apply link — for any resume,
any role, any person. Tailor your resume against a specific job on demand
and see the before/after score.

## Quick start

```bash
pip install -r requirements.txt
python run.py
```

Open http://localhost:8000.

## How it actually finds jobs

This repo alone is just a UI + a local Excel file — it can't reach LinkedIn,
Dice, Indeed, etc. by itself. It's designed to be run **from inside Claude
Code**: you queue a search in the browser UI, then tell Claude Code (in the
same folder) to process it — e.g. "Process job search request #1". Claude
Code does the actual searching using its own tools (web search, connected
job-board integrations, browser automation for JS-heavy sites) and writes
the results back into the app. See `CLAUDE.md` for the exact instructions
Claude Code follows.

Tailoring works the same way but in two steps so you stay in control of every
edit. Click "Tailor" on a job, tell Claude Code "Generate tailoring
suggestions for job #N", and it proposes a grouped, reviewable list —
Technical Skills, Summary, Experience bullets per company — each with the
exact suggested wording, a rationale, and a real (actually tested, not
guessed) point-impact. Check the ones you want in the "Review suggestions"
panel, click "Apply Selected & Re-Score", then tell Claude Code "Apply
suggestions for job #N" — only your checked items get written to a new
tailored copy, and you get the real before/after ATS score.

## What it does NOT do automatically

No auto-opened browser tabs, no auto-tailoring, no auto-emailing recruiters,
no auto-applying. It finds and lists; you decide what to do next.

## Your data

Every user gets their own Excel workbook — `data/<your name>_job_search.xlsx`
— created the first time you use the app under that name (the UI has a
"Your name" field; leave it blank and it uses `default`). Nothing is shared
between profiles. Open the file directly in Excel any time to see exactly
what the app has found or done — it's the real data, not a cache or export.

## Project layout

```
server/main.py          FastAPI app + API routes
server/db.py            Excel-based storage (one workbook per user, under data/)
server/ats_scorer.py    Role-agnostic ATS match scorer (no API key needed)
server/tailor_resume.py Reusable resume tailoring script — written once, called for every user/session, never recreated
frontend/               Plain HTML/CSS/JS UI, no build step
resumes/                Uploaded + tailored resumes
data/<name>_job_search.xlsx   Your data (created on first search)
CLAUDE.md               Instructions Claude Code follows to fulfill requests
```
