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
