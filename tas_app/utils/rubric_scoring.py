"""
Maximum marks of a rubric.

Each criterion's options are parts of that criterion's marks (Manage Rubrics makes
them add up to 10), and the grading screen scores every criterion out of that total,
so a criterion is worth the sum of its option marks and a rubric the sum over its
criteria (three criteria of 10 make 30).
"""

from __future__ import annotations


def criterion_max_marks(options) -> float:
    """Marks a criterion is worth: the sum of its options' marks."""
    return sum(option.get("marks", 0) or 0 for option in options or [])


def rubric_max_marks(criteria) -> float:
    """Marks a rubric is worth: the sum over its criteria."""
    return sum(criterion_max_marks(criterion.get("options", [])) for criterion in criteria or [])


def calculate_score(feedback_rubrics, rubric_criteria):
    """
    Re-calculate earned marks against the current rubric criteria.

    For each feedback entry the selected_option name is looked up in the
    current rubric to get the up-to-date mark.  Falls back to the stored
    mark when the option no longer exists (e.g. rubric was edited after
    grading).  Returns (earned, max_possible).
    """
    criteria_map = {}
    max_possible = 0
    for criterion in rubric_criteria or []:
        options = criterion.get("options", [])
        if options:
            # Criteria use "criterion" as the name key (matches the feedback format)
            crit_name = criterion.get("criterion") or criterion.get("name") or ""
            if crit_name:
                criteria_map[crit_name] = {opt.get("name", ""): opt.get("marks", 0) for opt in options}
            max_possible += criterion_max_marks(options)

    earned = 0
    for entry in feedback_rubrics or []:
        option_map = criteria_map.get(entry.get("criterion", ""), {})
        selected = entry.get("selected_option", "")
        earned += option_map[selected] if selected in option_map else entry.get("marks", 0)

    return earned, max_possible
