#!/usr/bin/env python3
"""
ats_scorer.py — role-agnostic ATS match scorer.

Generalized from the AI/ML-specific version used in the daily job-search
pipeline. That version scored resumes against a FIXED taxonomy of AI/ML/data
keywords, so it only produced meaningful scores for AI/ML/data roles. This
version extracts candidate keywords DYNAMICALLY from the job description
itself (plus a small supplementary technical-term list as a bonus check), so
it works for any resume against any role in any domain — sales, nursing,
marketing, whatever the user uploads.

Usage: python ats_scorer.py <resume.docx> "<jd_text>" "<Company>" "<Role>"
Output JSON: {"score": 82, "pct": "82%", "grade": "Good", "breakdown": {...},
              "matched_keywords": [...], "missing_keywords": [...]}

No network access, no API key, no LLM call — fully deterministic and local.
"""

import sys, json, re
from docx import Document

# ── Section headers that usually introduce a requirements/skills list ───────
REQUIREMENT_SECTION_MARKERS = [
    "requirements", "qualifications", "required qualifications",
    "preferred qualifications", "what you'll bring", "what you bring",
    "who you are", "skills", "required skills", "must have", "nice to have",
    "minimum qualifications", "basic qualifications", "you have",
    "what we're looking for", "about you",
]

RESUME_SECTION_HEADERS = ["experience", "work experience", "professional experience",
                           "skills", "technical skills", "education", "summary",
                           "professional summary", "core competencies"]

STOPWORDS = set("""
a an the of for and or to with in on at by is are be as you your our we
this that will who what which have has had do does did can could should
would may might must shall not no yes if then than into from about across
per each other than more most less least such etc including include includes
years year experience ability abilities strong excellent proven demonstrated highly
new work team teams role position job opportunity company client clients
required preferred plus bonus etc looking seeking join help build drive
familiarity knowledge understanding background proficiency proficient
expertise skilled certified skill skills degree qualifications qualification
""".split())

# Small supplementary technical/business terms — checked in ADDITION to the
# dynamic JD extraction below, never as a replacement for it. Harmless if
# irrelevant to a given JD (they simply won't match and won't be counted).
BONUS_TERMS = [
    "Python", "SQL", "Java", "JavaScript", "AWS", "Azure", "GCP", "Excel",
    "Salesforce", "SAP", "Tableau", "Power BI", "Project Management",
    "Six Sigma", "Agile", "Scrum", "PMP", "CPA", "HubSpot", "Google Analytics",
    "SEO", "Photoshop", "AutoCAD", "REST API", "Git", "Docker", "Kubernetes",
]


def kw_regex(kw):
    return re.compile(r'\b' + re.escape(kw.lower()) + r'\b')


def extract_text_docx(path):
    doc = Document(path)
    paras = [p.text for p in doc.paragraphs if p.text.strip()]
    # also pull table cell text (some resumes/JDs use tables for layout)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    paras.append(cell.text)
    return "\n".join(paras), doc


# ── Dynamic keyword extraction from the JD text ──────────────────────────────

def _clean_phrase(p):
    p = p.strip(" \t.,;:()[]{}\"'-•·–—")
    return p


def extract_keywords_dynamic(jd_text, max_keywords=40, role=""):
    """Pulls candidate skill/requirement phrases out of arbitrary JD text
    without relying on a fixed domain taxonomy. Heuristics, not true NLP —
    good enough to drive a "did the resume mention this" match check.

    `role` (optional): the job title being searched for, e.g. "Data
    Engineer". The JD text naturally contains its own title ("We need a
    Data Engineer with...") and the Title-Case extraction below would
    otherwise pick that up as a "missing skill" — which is nonsense, it's
    the job title, not something to add to a Skills section. Role-relevance
    is already scored separately (score_experience_relevance); this just
    keeps the title out of the keyword-gap list."""
    found = {}

    def add(phrase, weight=1):
        phrase = _clean_phrase(phrase)
        if not phrase:
            return
        low = phrase.lower()
        words = low.split()
        if not words or all(w in STOPWORDS for w in words):
            return
        if len(phrase) < 2 or len(phrase) > 60:
            return
        # skip pure sentence fragments (too many stopwords relative to length)
        stop_ratio = sum(1 for w in words if w in STOPWORDS) / len(words)
        if stop_ratio > 0.6 and len(words) > 1:
            return
        found[low] = max(found.get(low, 0), weight)

    text = jd_text

    # 1. Bulleted / newline-separated short lines under requirement-ish sections
    lines = re.split(r'[\r\n]+', text)
    in_req_section = False
    for line in lines:
        stripped = line.strip(" \t•·–—-*")
        low = stripped.lower().rstrip(":")
        if any(low == m or low.startswith(m) for m in REQUIREMENT_SECTION_MARKERS):
            in_req_section = True
            continue
        if stripped and stripped[-1:] in ".:" and len(stripped.split()) > 12:
            in_req_section = False
        if in_req_section and 2 <= len(stripped) <= 100:
            # comma-separated skill lists on one line
            for part in re.split(r',|;| and | or |/', stripped):
                add(part, weight=3)

    # 2. Phrases following common trigger verbs anywhere in the text
    triggers = [
        r'experience (?:with|in|using) ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'knowledge of ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'proficien(?:cy|t) (?:in|with) ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'familiarity with ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'skilled in ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'expertise (?:in|with) ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'background in ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
        r'certified?\s+(?:in\s+)?([A-Za-z0-9][\w\s/,\+\.#\-]{2,40}?)(?:[.,;\n]|$)',
        r'(?:proficiency|degree) in ([A-Za-z0-9][\w\s/,\+\.#\-]{2,50}?)(?:[.,;\n]|$)',
    ]
    for pattern in triggers:
        for m in re.finditer(pattern, text, flags=re.IGNORECASE):
            chunk = m.group(1)
            for part in re.split(r',| and | or |/', chunk):
                add(part, weight=4)

    # 3. Title-Case / ALLCAPS multi-word terms (proper nouns, product/tool names)
    # NOTE: no literal "." in the character class here on purpose — including
    # it let a sentence-ending period glue two unrelated capitalized words
    # together (e.g. "...with Docker. Tableau experience..." was extracted
    # as one bogus "Docker. Tableau" token that never matches anything,
    # instead of the two real keywords "Docker" and "Tableau"). Dropping the
    # period makes it a hard stop before the next \s[A-Z] continuation.
    for m in re.finditer(r'\b([A-Z][a-zA-Z0-9\+#]*(?:\s[A-Z][a-zA-Z0-9\+#]*){0,2})\b', text):
        term = m.group(1)
        if term.upper() == term and len(term) <= 2:
            continue  # skip stray single letters/acronym noise like "A"
        add(term, weight=2)

    # 4. Acronyms (2-6 uppercase letters), e.g. CRM, ETL, HIPAA, GAAP, CPA
    for m in re.finditer(r'\b([A-Z]{2,6})\b', text):
        add(m.group(1), weight=2)

    # drop the role title itself and its individual words — it's the job
    # being searched for, not a skill gap (e.g. role="Data Engineer" should
    # not surface "data engineer" as a missing keyword to add to Skills)
    if role.strip():
        role_words = set(w for w in role.lower().split() if w not in STOPWORDS)
        found = {
            k: v for k, v in found.items()
            if k != role.lower().strip() and not (set(k.split()) and set(k.split()) <= role_words)
        }

    # rank by weight desc, then keep original casing from first good match
    ranked = sorted(found.items(), key=lambda kv: -kv[1])[:max_keywords]
    # recover a display form (title-case) for lowercase-only matches
    return [k for k, _ in ranked]


def score_keyword_coverage(jd_kw, resume_text):
    """40 pts — dynamic JD keyword coverage (was 30 pts + separate tech
    bucket in the domain-specific version; merged since there's no fixed
    "technical subset" possible for an arbitrary role)."""
    if not jd_kw:
        return 40, [], []
    resume_lower = resume_text.lower()
    matched, missing = [], []
    for k in jd_kw:
        pattern = re.compile(r'\b' + re.escape(k) + r'\b')
        (matched if pattern.search(resume_lower) else missing).append(k)
    pts = round(len(matched) / len(jd_kw) * 40)
    return pts, matched, missing


def score_bonus_terms(resume_text, jd_text):
    """15 pts — supplementary common technical/business terms present in
    BOTH the JD and resume (a lightweight cross-check on top of the dynamic
    extraction, catches terms the heuristics above might have missed)."""
    jd_lower, resume_lower = jd_text.lower(), resume_text.lower()
    relevant = [t for t in BONUS_TERMS if kw_regex(t).search(jd_lower)]
    if not relevant:
        return 15  # neutral — JD didn't mention any of these, don't penalize
    matched = [t for t in relevant if kw_regex(t).search(resume_lower)]
    return round(len(matched) / len(relevant) * 15)


def score_experience_relevance(role, resume_text):
    """20 pts — do the role's title words show up meaningfully in the resume?"""
    words = [w.strip(",.()").lower() for w in re.split(r'[\s/]+', role) if w.strip()]
    words = [w for w in words if w not in STOPWORDS and len(w) > 2]
    if not words:
        return 14
    resume_lower = resume_text.lower()
    matched = [w for w in words if re.search(r'\b' + re.escape(w) + r'\b', resume_lower)]
    return round(len(matched) / len(words) * 20)


def score_quantified_impact(resume_text):
    """15 pts — presence of metrics/numbers in bullets (signals impact)."""
    hits = re.findall(r'(\d+(\.\d+)?\s*%|\$\s*\d+|\b\d{2,}\s*(x|X)\b|\b\d+[kKmMbB]\+?\b)', resume_text)
    return min(15, round(len(hits) * 1.5))


def score_ats_formatting(doc, resume_text):
    """10 pts — structural ATS-friendliness."""
    pts = 0
    text_lower = resume_text.lower()
    headers_found = sum(1 for h in RESUME_SECTION_HEADERS if h in text_lower)
    pts += min(6, headers_found * 2)
    if len(doc.tables) == 0:
        pts += 2
    word_count = len(resume_text.split())
    if 250 <= word_count <= 1600:
        pts += 2
    return min(10, pts)


def build_suggestions(missing, resume_text, max_suggestions=10):
    """Concrete, actionable suggestions for missing JD keywords — role-agnostic
    (no fixed importance tiers like the old AI/ML-specific version, since
    there's no domain to rank against). Every suggestion names exactly where
    it would go, so tailor_resume.py (or a human) can act on it directly."""
    has_skills_section = any(h in resume_text.lower() for h in
                              ["skills", "technical skills", "core competencies", "key skills"])
    suggestions = []
    for i, kw in enumerate(missing[:max_suggestions]):
        suggestions.append({
            "id": f"kw-{i+1}",
            "keyword": kw,
            "action": "add_to_skills" if has_skills_section else "add_new_skills_section",
            "text": (
                f'Add "{kw}" to the Skills section if it genuinely reflects real experience.'
                if has_skills_section else
                f'No Skills section was found — consider adding one, including "{kw}" if it genuinely reflects real experience.'
            ),
            "reason": f'"{kw}" appears in the job description but was not found anywhere in the resume.',
        })
    return suggestions


def grade_for(score):
    if score >= 85:
        return "Excellent"
    if score >= 70:
        return "Good"
    if score >= 50:
        return "Fair"
    return "Needs Work"


def score_resume(docx_path, jd_text, company="", role=""):
    resume_text, doc = extract_text_docx(docx_path)

    jd_kw = extract_keywords_dynamic(jd_text, role=role) if jd_text.strip() else []

    kw_pts, matched, missing = score_keyword_coverage(jd_kw, resume_text)
    bonus_pts = score_bonus_terms(resume_text, jd_text)
    exp_pts = score_experience_relevance(role, resume_text)
    impact_pts = score_quantified_impact(resume_text)
    fmt_pts = score_ats_formatting(doc, resume_text)

    score = max(0, min(100, kw_pts + bonus_pts + exp_pts + impact_pts + fmt_pts))

    return {
        "score": score,
        "pct": f"{score}%",
        "grade": grade_for(score),
        "company": company,
        "role": role,
        "breakdown": {
            "keyword_coverage": kw_pts,
            "bonus_terms": bonus_pts,
            "experience_relevance": exp_pts,
            "quantified_impact": impact_pts,
            "ats_formatting": fmt_pts,
        },
        "matched_keywords": matched,
        "missing_keywords": missing,
        "suggestions": build_suggestions(missing, resume_text),
        "matched_count": len(matched),
        "missing_count": len(missing),
        "total_jd_keywords": len(jd_kw),
        "summary": (
            f"{grade_for(score)} match ({score}%) for {role or 'this role'}"
            f"{' at ' + company if company else ''}. "
            f"{len(matched)}/{len(jd_kw)} JD keywords/phrases found in the resume."
        ),
    }


def main():
    if len(sys.argv) < 3:
        print(json.dumps({"error": "Usage: python ats_scorer.py <resume.docx> <jd_text> [company] [role]"}))
        sys.exit(1)

    docx_path = sys.argv[1]
    jd_text = sys.argv[2]
    company = sys.argv[3] if len(sys.argv) > 3 else ""
    role = sys.argv[4] if len(sys.argv) > 4 else ""

    try:
        result = score_resume(docx_path, jd_text, company, role)
    except Exception as e:
        print(json.dumps({"error": f"Scoring failed: {e}"}))
        sys.exit(1)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
