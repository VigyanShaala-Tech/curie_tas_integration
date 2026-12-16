"""
Re-send the LMS grade of every approved TAS submission, recalculated with the current
rubric scoring (for example after the rubric maximum changed from the highest option
per criterion to the sum of option marks).

    ./manage.py lms repush_tas_grades [--course <course id>] [--dry-run]
"""

from django.core.management.base import BaseCommand

from tas_app.models import STATUS_APPROVED, InstructorFeedback
from tas_app.views import _calculate_score, _push_submission_grade


class Command(BaseCommand):
    help = "Re-send the LMS grade of every approved TAS submission with the current rubric scoring."

    def add_arguments(self, parser):
        parser.add_argument("--course", help="Only this course (course id).")
        parser.add_argument("--dry-run", action="store_true", help="List the grades without sending them.")

    def handle(self, *args, **options):
        feedbacks = InstructorFeedback.objects.filter(status=STATUS_APPROVED).select_related(
            "submission__template_block__rubric"
        )
        if options["course"]:
            feedbacks = feedbacks.filter(submission__course_key=options["course"])

        sent = 0
        for feedback in feedbacks:
            submission = feedback.submission
            rubric = getattr(submission.template_block, "rubric", None) if submission.template_block else None
            if not rubric:
                continue
            earned, max_possible = _calculate_score(feedback.rubrics, rubric.criteria)
            self.stdout.write(f"{submission.course_key} {submission.usage_key} user {submission.student_id}: "
                              f"{earned} / {max_possible}")
            if options["dry_run"]:
                continue
            try:
                _push_submission_grade(submission, feedback.rubrics)
                sent += 1
            except Exception as exc:  # pylint: disable=broad-except
                # e.g. the block was deleted from the course; carry on with the rest.
                self.stderr.write(f"  not sent: {exc}")
        if options["dry_run"]:
            self.stdout.write("Dry run: nothing sent.")
        else:
            self.stdout.write(f"Sent {sent} grade(s).")
