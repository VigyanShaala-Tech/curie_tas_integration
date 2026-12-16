"""Career Planner worksheet mapping and callback weights."""

GOALS = ("A", "B")
GOAL_ROWS = {
    "role": ("Career Goal Statement", 15),
    "reflection-answer": ("Long-Run Priority Reflection", 15),
    "roles": ("Roles, Programs & Opportunities", 15),
    "organisations": ("Companies, Organisations, Universities & Programs", 15),
    "skills": ("Skills I Have vs. Need to Learn", 20),
    "mentors-answer": ("Alumni / Mentor", 10),
}
ALIGNMENT_ID = "cp-cross-goal-alignment"
COHERENCE_ID = "cp-overall-coherence"
PLANNER_WEIGHTS = {
    **{f"cp-{goal}-{row}": weight for goal in GOALS for row, (_, weight) in GOAL_ROWS.items()},
    ALIGNMENT_ID: 10,
    COHERENCE_ID: 10,
}


def planner_components(worksheet: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Build fourteen rubric rows from the two goals, retaining blank answer lines."""
    components = {}
    for goal in GOALS:
        prefix = f"cp-{goal}-"
        answers = {
            field.removeprefix(prefix): entry for field, entry in worksheet.items()
            if field.startswith(prefix)
        }
        grouped = {
            "role": ("subject", "role", "workplace", "impact"),
            "skills": ("hard-have", "hard-need", "soft-have", "soft-need"),
        }
        for row, (label, _) in GOAL_ROWS.items():
            if row in grouped:
                lines = []
                for field in grouped[row]:
                    entry = answers.get(field, {})
                    source_label = entry.get("label", field)
                    if row == "skills":
                        skill_type = "Technical" if field.startswith("hard-") else "Interpersonal"
                        source_label = f"{skill_type} skills — {source_label}"
                    lines.append(f"{source_label.rstrip(':')}: {entry.get('answer', '')}")
                answer = "\n".join(lines)
            else:
                answer = answers.get(row, {}).get("answer", "")
            components[prefix + row] = {"label": f"{label} (Goal {goal})", "answer": answer}

    for field_id, label, rows in (
        (ALIGNMENT_ID, "Cross-Goal Alignment", ("role", "roles", "skills")),
        (COHERENCE_ID, "Overall Coherence & Completeness", GOAL_ROWS),
    ):
        answers = [components[f"cp-{goal}-{row}"] for goal in GOALS for row in rows]
        components[field_id] = {
            "label": label,
            "answer": "\n\n".join(f"{entry['label']}:\n{entry['answer']}" for entry in answers),
        }
    return components
