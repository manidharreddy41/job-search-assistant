#!/usr/bin/env python3
"""
tailor_resume.py — persistent, reusable resume tailoring script.

THE WHOLE POINT OF THIS FILE: it is written ONCE and lives in the repo
permanently (like ats_scorer.py). No Claude Code session should ever write
a fresh one-off tailoring script for a user's resume — not today, not
tomorrow, not for a different user next month. Every session just CALLS
this script with (resume path, JD text, output path). It takes ANY .docx
and ANY job description as arguments; nothing about a specific person's
resume is hardcoded here (unlike the old resume_tailor.js it replaces,
which had one person's entire resume content baked into the script itself
and had to be hand-edited to work for anyone else — exactly the trap this
file exists to avoid).

Usage:
    python3 tailor_resume.py <source.docx> "<jd_text>" <output.docx> [company] [role]

What it does, in order:
    1. Extracts JD keywords (same dynamic extractor as ats_scorer.py).
    2. Finds which of those keywords are ALREADY present in the resume
       (matched) vs not (missing).
    3. Within Skills-like sections, reorders comma-separated entries so
       JD-matched ones surface first.
    4. Bolds every matched-keyword occurrence throughout the resume (skills
       lines and bullets alike).
    5. Auto-adds up to MAX_AUTO_ADD_KEYWORDS missing keywords to the Skills
       section (creating one if the resume doesn't have one), bolded, so
       they're clearly visible as newly-added and easy to review or remove.
       This mirrors what the old resume_tailor.js already did (it injected
       up to 5 missing keywords into the Skills line) — generalized to any
       resume instead of one hardcoded one.

What it deliberately does NOT do, on purpose:
    - Does not invent a bullet point claiming specific work/accomplishments
      that aren't in the source resume. Adding "Snowflake" to a Skills list
      is a keyword; writing "Led a Snowflake migration serving 10M users" is
      a fabricated claim a script has no way to verify. That distinction is
      the line this script won't cross — anything past a bare keyword in
      Skills is left to a human/agent that can actually read the rest of
      the resume and judge truthfulness.
    - Does not touch job titles, employers, dates, or degrees.

Output JSON reports exactly what was added (`added_to_skills`) and what
still wasn't (`still_missing`, beyond the auto-add cap) so nothing here is
a silent, unreviewable edit.
"""
import sys
import os
import json
import re

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ats_scorer import extract_keywords_dynamic, kw_regex, RESUME_SECTION_HEADERS  # noqa: E402

from docx import Document

SKILLS_HEADER_MARKERS = ["skills", "technical skills", "core competencies", "key skills"]
EXPERIENCE_HEADER_MARKERS = ["experience", "work experience", "professional experience"]
ALL_HEADER_MARKERS = RESUME_SECTION_HEADERS
MAX_AUTO_ADD_KEYWORDS = 8


def _is_header_line(text):
    low = text.strip().lower().rstrip(":")
    return any(low == m for m in ALL_HEADER_MARKERS)


def _is_skills_header(text):
    low = text.strip().lower().rstrip(":")
    return any(low == m for m in SKILLS_HEADER_MARKERS)


def _is_experience_header(text):
    low = text.strip().lower().rstrip(":")
    return any(low == m for m in EXPERIENCE_HEADER_MARKERS)


def _paragraph_text(p):
    return "".join(r.text for r in p.runs) or p.text


def _rebuild_with_bold(paragraph, text, keywords):
    """Replace a paragraph's runs with new runs where every keyword match
    is bold, preserving basic formatting (font/size/color/italic) copied
    from whatever run existed before. Only rewrites if at least one
    keyword actually matches (or the text itself changed), so untouched
    paragraphs stay byte-identical."""
    if not keywords:
        return False

    spans = []
    for kw in sorted(set(keywords), key=len, reverse=True):
        for m in re.finditer(r'\b' + re.escape(kw) + r'\b', text, flags=re.IGNORECASE):
            if not any(s <= m.start() < e or s < m.end() <= e for s, e in spans):
                spans.append((m.start(), m.end()))
    if not spans:
        return False
    spans.sort()

    font_name, font_size, italic, color = None, None, None, None
    if paragraph.runs:
        r0 = paragraph.runs[0]
        font_name = r0.font.name
        font_size = r0.font.size
        italic = r0.italic
        color = r0.font.color.rgb if r0.font.color and r0.font.color.type else None

    while paragraph.runs:
        paragraph.runs[0]._element.getparent().remove(paragraph.runs[0]._element)

    def add_run(segment_text, bold):
        if not segment_text:
            return
        run = paragraph.add_run(segment_text)
        run.bold = bold
        if font_name:
            run.font.name = font_name
        if font_size:
            run.font.size = font_size
        if italic:
            run.italic = italic
        if color:
            run.font.color.rgb = color

    cursor = 0
    for start, end in spans:
        add_run(text[cursor:start], False)
        add_run(text[start:end], True)
        cursor = end
    add_run(text[cursor:], False)
    return True


def _reorder_skills_line(text, matched_lower_set):
    """Comma/semicolon-separated skill line -> matched entries first,
    original relative order preserved within each group. Never drops an
    existing entry."""
    parts = re.split(r'(,|;)', text)
    tokens = [p for p in parts if p.strip() not in (",", ";")]
    if len(tokens) < 2:
        return text, False

    def is_matched(tok):
        low = tok.strip().lower()
        return any(kw in low for kw in matched_lower_set)

    matched_tokens = [t for t in tokens if is_matched(t)]
    other_tokens = [t for t in tokens if not is_matched(t)]
    if not matched_tokens or not other_tokens:
        return text, False

    rejoined = ", ".join(t.strip() for t in (matched_tokens + other_tokens))
    return rejoined, True


def tailor(source_path, jd_text, output_path, company="", role=""):
    doc = Document(source_path)
    full_text = "\n".join(_paragraph_text(p) for p in doc.paragraphs)

    jd_keywords = extract_keywords_dynamic(jd_text, role=role) if jd_text.strip() else []
    full_text_lower = full_text.lower()
    matched = [k for k in jd_keywords if kw_regex(k).search(full_text_lower)]
    missing = [k for k in jd_keywords if k not in matched]
    matched_lower_set = set(matched)

    in_skills_section = False
    reordered_count = 0
    bolded_count = 0
    last_skills_paragraph = None
    experience_header_paragraph = None

    for p in doc.paragraphs:
        text = _paragraph_text(p)
        stripped = text.strip()
        if not stripped:
            continue

        if _is_header_line(stripped):
            in_skills_section = _is_skills_header(stripped)
            if _is_experience_header(stripped) and experience_header_paragraph is None:
                experience_header_paragraph = p
            continue

        if in_skills_section:
            new_text, changed = _reorder_skills_line(text, matched_lower_set)
            if changed:
                text = new_text
                reordered_count += 1
            last_skills_paragraph = p

        if _rebuild_with_bold(p, text, matched):
            bolded_count += 1

    # ---- auto-add missing keywords to Skills (capped, bolded, reported) ----
    to_add = missing[:MAX_AUTO_ADD_KEYWORDS]
    still_missing = missing[MAX_AUTO_ADD_KEYWORDS:]
    created_skills_section = False

    if to_add:
        if last_skills_paragraph is not None:
            current_text = _paragraph_text(last_skills_paragraph)
            new_text = current_text.rstrip().rstrip(",") + ", " + ", ".join(to_add)
            _rebuild_with_bold(last_skills_paragraph, new_text, matched + to_add)
        else:
            created_skills_section = True
            skills_line_text = ", ".join(to_add)
            if experience_header_paragraph is not None:
                header_p = experience_header_paragraph.insert_paragraph_before("Skills")
                header_p.runs[0].bold = True
                line_p = experience_header_paragraph.insert_paragraph_before(skills_line_text)
                for r in line_p.runs:
                    r.bold = True
            else:
                header_p = doc.add_paragraph("Skills")
                header_p.runs[0].bold = True
                line_p = doc.add_paragraph(skills_line_text)
                for r in line_p.runs:
                    r.bold = True

    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    doc.save(output_path)

    return {
        "output": output_path,
        "company": company,
        "role": role,
        "total_jd_keywords": len(jd_keywords),
        "matched_keywords": matched,
        "added_to_skills": to_add,
        "still_missing": still_missing,
        "created_skills_section": created_skills_section,
        "skills_lines_reordered": reordered_count,
        "lines_emphasized": bolded_count,
        "note": (
            f"{len(to_add)} missing keyword(s) were added to the Skills section (bolded, "
            "clearly visible for review) — remove any that don't genuinely reflect real "
            "experience before submitting anywhere. `still_missing` lists anything beyond "
            f"the {MAX_AUTO_ADD_KEYWORDS}-keyword auto-add cap; add those by hand if "
            "truthfully supported, or leave them. Re-run ats_scorer.py after any manual "
            "edits to see the updated score."
        ),
    }


def main():
    if len(sys.argv) < 4:
        print(json.dumps({"error": "Usage: tailor_resume.py <source.docx> <jd_text> <output.docx> [company] [role]"}))
        sys.exit(1)

    source_path = sys.argv[1]
    jd_text = sys.argv[2]
    output_path = sys.argv[3]
    company = sys.argv[4] if len(sys.argv) > 4 else ""
    role = sys.argv[5] if len(sys.argv) > 5 else ""

    try:
        result = tailor(source_path, jd_text, output_path, company, role)
    except Exception as e:
        print(json.dumps({"error": f"Tailoring failed: {e}"}))
        sys.exit(1)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
