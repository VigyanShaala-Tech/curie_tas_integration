"""Career Exploration worksheet mapping and callback weights."""

EXPLORATION_RUBRIC = {
    "ce-subject": ("Subject Area of Interest", 8),
    "ce-career1-name": ("Career 1 Name & Problem You Solve", 8),
    "ce-career1-job-examples": ("Career 1 Job Examples", 12),
    "ce-career2-name": ("Career 2 Name & Problem You Solve", 8),
    "ce-career2-job-examples": ("Career 2 Job Examples", 12),
    "ce-common-answer": ("Common Thread", 12),
    "ce-stage1-title": ("Stage 1 (0–2 years)", 10),
    "ce-stage2-title": ("Stage 2 (3–5 years)", 10),
    "ce-stage3-title": ("Stage 3 (6–8 years)", 10),
    "ce-progression-coherence": ("Overall Progression Logic & Coherence", 10),
}
EXPLORATION_WEIGHTS = {field_id: weight for field_id, (_, weight) in EXPLORATION_RUBRIC.items()}


def exploration_components(worksheet: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Group the worksheet into ten rows while retaining prompts for unanswered fields."""
    def lines(*field_ids):
        result = []
        for field_id in field_ids:
            entry = worksheet.get(field_id, {})
            label = entry.get("label", field_id).rstrip(":")
            result.append(f"{label}: {entry.get('answer', '')}")
        return "\n".join(result)

    answers = {"ce-subject": worksheet.get("ce-subject", {}).get("answer", "")}
    careers = []
    for career in (1, 2):
        name_id = f"ce-career{career}-name"
        answer = lines(name_id, f"ce-career{career}-impact")
        answers[name_id] = answer
        careers.append(answer)
        jobs = []
        for job in (1, 2, 3):
            fields = (f"ce-c{career}-r{job}-{field}" for field in ("title", "company", "responsibility", "salary"))
            jobs.append(f"Job {job}:\n{lines(*fields)}")
        answers[f"ce-career{career}-job-examples"] = "\n\n".join(jobs)
    answers["ce-common-answer"] = "\n\n".join([lines("ce-common-answer"), *careers])

    stages = []
    for stage in (1, 2, 3):
        fields = (f"ce-stage{stage}-{field}" for field in ("title", "responsibility", "contribution", "salary"))
        answer = lines(*fields)
        row = f"ce-stage{stage}-title"
        answers[row] = answer
        stages.append(f"{EXPLORATION_RUBRIC[row][0]}:\n{answer}")
    answers["ce-progression-coherence"] = "\n\n".join([*stages, lines("ce-notes-answer")])
    return {
        field_id: {"label": label, "answer": answers[field_id]}
        for field_id, (label, _) in EXPLORATION_RUBRIC.items()
    }
