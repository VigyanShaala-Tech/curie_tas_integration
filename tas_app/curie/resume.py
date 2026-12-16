"""Convert a structured Resume Builder snapshot to the resume rubric rows."""

from __future__ import annotations

import json

RESUME_FIELDS = {
    "file_format_length_font": "File format, length and font",
    "name": "Name",
    "phone": "Phone number",
    "email": "Professional email",
    "location": "Location",
    "linkedin": "LinkedIn URL",
    "summary": "Profile summary",
    "education": "Education entries",
    "experience": "Work experience entries",
    "certificates_awards": "Certificates and awards",
    "skills": "Skills listing",
    "proofreading": "Language and proofreading",
    "formatting": "Formatting and overall presentation",
}


def resume_components(snapshot):
    contact = snapshot.get("personalInfo", {})
    rows = {
        "file_format_length_font": "Assess the attached PDF.",
        "name": contact.get("fullName", ""),
        "phone": contact.get("phone", ""),
        "email": contact.get("email", ""),
        "location": contact.get("location", ""),
        "linkedin": contact.get("linkedin", ""),
        "summary": contact.get("summary", ""),
        "education": snapshot.get("education", []),
        "experience": {
            "experience": snapshot.get("experience", []),
            "projects": snapshot.get("projects", []),
        },
        "certificates_awards": {
            "certifications": snapshot.get("certifications", []),
            "awards": snapshot.get("awards", []),
        },
        "skills": snapshot.get("skills", []),
        "proofreading": "Review the text in the attached resume and the other rubric rows.",
        "formatting": "Assess the attached PDF.",
    }
    return {
        key: {"label": label, "answer": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}
        for key, label in RESUME_FIELDS.items()
        for value in (rows[key],)
    }
