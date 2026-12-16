"""Validate text in new Resume Builder submissions."""

import re
from html import unescape

from tas_app.curie.resume_contacts import resume_contact_errors

PERSONAL = {
    "fullName": 80, "email": 80, "phone": 20, "location": 50,
    "linkedin": 150, "website": 150, "summary": 500,
}
SECTIONS = {
    "education": {"degree": 60, "field": 80, "school": 150, "location": 80, "gpa": 6},
    "experience": {"company": 80, "position": 80, "location": 80, "description": 800},
    "skills": {"name": 50},
    "projects": {"name": 80, "technologies": 30, "description": 600},
    "achievements": {"title": 100, "description": 300},
    "awards": {"title": 100, "issuer": 100, "description": 300},
    "certifications": {"name": 150, "issuer": 200, "credentialId": 50, "description": 200},
    "publications": {"title": 200, "journal": 120, "authors": 200, "link": 200},
}
OPTIONAL = {
    "personalInfo": {"linkedin", "website"},
    "education": {"gpa"},
    "experience": {"description"},
    "projects": {"technologies", "description"},
    "achievements": {"description"},
    "certifications": {"credentialId", "description"},
    "publications": {"link"},
}
BULLET_SECTIONS = {"experience", "projects", "achievements"}


def _rich_text_blocks(value):
    html = re.sub(r"<!--[\s\S]*?-->|<(script|style)\b[^>]*>[\s\S]*?</\1>", "", value, flags=re.IGNORECASE)
    blocks = re.split(r"</(?:li|p|div|h[1-6]|blockquote)>", html, flags=re.IGNORECASE)
    for block in blocks:
        block = re.sub(r"<br\s*/?>", " ", block, flags=re.IGNORECASE)
        text = " ".join(unescape(re.sub(r"<[^>]*>", "", block)).split())
        if text:
            yield text


def _field_values(section, field, value):
    if field == "summary" or field == "description":
        blocks = list(_rich_text_blocks(value))
        return blocks if section in BULLET_SECTIONS else [" ".join(blocks)]
    if field == "technologies":
        return [tool.strip() for tool in value.split(",")]
    if value and field in {"linkedin", "website", "link"} and not value.lower().startswith("https://"):
        return [f"https://{value}"]
    return [value]


def _field_error(section, field, value, limit):
    optional = field in OPTIONAL.get(section, ())
    if value is None and optional:
        return None
    if not isinstance(value, str):
        return "Enter text for this field." if value is not None else "This field is required."
    if section == "publications" and field == "authors" and value == "":
        return None  # Explicit sole-author answer in the Builder.
    values = _field_values(section, field, value.strip())
    if not optional and not any(values):
        return "This field is required."
    if any(len(text) > limit for text in values):
        return f"Use {limit} characters or fewer."
    return None


def _score_error(entry):
    score = entry.get("gpa")
    degree = entry.get("degree")
    school = isinstance(degree, str) and degree.strip().lower() in {"class 10", "class 12"}
    score_type = entry.get("scoreType")
    if score is None or isinstance(score, str) and not score.strip():
        if school or entry.get("current") is not True or score_type:
            return "Enter your marks."
        return None
    if not isinstance(score, str) or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", score.strip()):
        return "Score must be a number, like 8.4 or 82."
    if score_type not in ("gpa", "percentage"):
        return "Select Percentage or GPA (out of 10)."
    number = float(score)
    if score_type == "gpa" and not 0 < number <= 10:
        return "GPA must be greater than 0 and at most 10."
    if score_type == "percentage" and not 0 <= number <= 100:
        return "Percentage must be between 0 and 100."
    return None


def resume_field_errors(snapshot):
    errors = resume_contact_errors(snapshot)

    def check_fields(section, prefix, entry, fields):
        for field, limit in fields.items():
            issue = _field_error(section, field, entry.get(field), limit)
            if issue:
                errors.setdefault(f"{prefix}{field}", issue)

    check_fields("personalInfo", "", snapshot["personalInfo"], PERSONAL)
    for section, limits in SECTIONS.items():
        entries = snapshot.get(section, [])
        if not isinstance(entries, list):
            errors[section] = "Enter a list for this section."
            continue
        for i, entry in enumerate(entries):
            key = f"{section}.{i}"
            if not isinstance(entry, dict):
                errors[key] = "Enter an item for this section."
                continue
            check_fields(section, f"{key}.", entry, limits)
            if section == "education" and f"{key}.gpa" not in errors:
                issue = _score_error(entry)
                if issue:
                    errors[f"{key}.gpa"] = issue
        if section == "skills" and sum(
            isinstance(entry, dict) and isinstance(entry.get("name"), str) and bool(entry["name"].strip())
            for entry in entries
        ) < 2:
            errors["skills"] = "Add at least 2 skills."
    return errors
