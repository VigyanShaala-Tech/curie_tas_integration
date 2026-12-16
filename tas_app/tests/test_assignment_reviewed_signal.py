"""
Tests that ``tas_app.signals.assignment_reviewed`` fires exactly when an admin / instructor
finalizes a review as accepted or rejected, with the rubric score.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.models import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    Rubric,
    Submission,
)
from tas_app.signals import assignment_reviewed
from tas_app.tests.test_assignment_submitted_signal import (
    SubmissionFactory,
    UserFactory,
)
from tas_app.views import InstructorFeedbackAPIView

# Two criteria whose options add up to 10 each: rubric maximum 20.
CRITERIA = [
    {"criterion": "Relevance", "options": [{"name": "Good", "marks": 7}, {"name": "Poor", "marks": 3}]},
    {"criterion": "Clarity", "options": [{"name": "Good", "marks": 6}, {"name": "Poor", "marks": 4}]},
]
FEEDBACK_RUBRICS = [
    {"criterion": "Relevance", "selected_option": "Good", "marks": 7},
    {"criterion": "Clarity", "selected_option": "Poor", "marks": 4},
]


class AssignmentReviewedSignalTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.reviewer = UserFactory(is_staff=True)
        rubric = Rubric.objects.create(name="Lab rubric", criteria=CRITERIA)
        self.submission = SubmissionFactory(status=Submission.STATUS_SUBMITTED)
        self.submission.template_block.rubric = rubric
        self.submission.template_block.save()
        self.fired = []
        assignment_reviewed.connect(self._receiver, dispatch_uid="test-assignment-reviewed")
        self.addCleanup(assignment_reviewed.disconnect, dispatch_uid="test-assignment-reviewed")
        # The LMS grade push is a Celery task; not under test here.
        patcher = mock.patch("tas_app.views.push_grade_to_lms")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _receiver(self, sender, **kwargs):
        self.fired.append(kwargs)

    def _review(self, status_value, comment="<p>Well done</p>", *, execute=True):
        request = self.factory.post(
            f"/api/v1/submissions/{self.submission.pk}/feedback/",
            {"rubrics": FEEDBACK_RUBRICS, "comment": comment, "status": status_value},
            format="json",
        )
        force_authenticate(request, user=self.reviewer)
        # on_commit hooks never run inside TestCase's transaction unless captured.
        with self.captureOnCommitCallbacks(execute=execute):
            return InstructorFeedbackAPIView.as_view()(request, pk=self.submission.pk)

    def test_accepting_fires_with_the_rubric_score(self):
        response = self._review(STATUS_APPROVED)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.fired), 1)
        fired = self.fired[0]
        self.assertEqual(fired["submission"].pk, self.submission.pk)
        self.assertEqual(fired["feedback"].status, STATUS_APPROVED)
        self.assertEqual(fired["reviewer"], self.reviewer)
        self.assertEqual((fired["earned"], fired["max_possible"]), (11, 20))

    @mock.patch("tas_app.views._push_submission_grade")
    def test_grade_and_notification_wait_for_commit(self, push_grade):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self._review(STATUS_APPROVED, execute=False).status_code, 200)
            push_grade.assert_not_called()
            self.assertEqual(self.fired, [])
        push_grade.assert_called_once()
        self.assertEqual(len(self.fired), 1)

    def test_rejecting_fires_too(self):
        self._review(STATUS_REJECTED, comment="Please redo")

        self.assertEqual(len(self.fired), 1)
        self.assertEqual(self.fired[0]["feedback"].status, STATUS_REJECTED)
        self.assertEqual(self.fired[0]["feedback"].comment, "Please redo")

    def test_pending_feedback_does_not_fire(self):
        self._review(STATUS_PENDING)

        self.assertEqual(self.fired, [])

    def test_failing_receiver_does_not_break_the_review(self):
        def boom(sender, **kwargs):
            raise RuntimeError("receiver exploded")

        assignment_reviewed.connect(boom, dispatch_uid="test-reviewed-boom")
        self.addCleanup(assignment_reviewed.disconnect, dispatch_uid="test-reviewed-boom")

        with self.assertLogs("tas_app.notifications", level="ERROR") as logs:
            response = self._review(STATUS_APPROVED)

        self.assertEqual(response.status_code, 200)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.status, STATUS_APPROVED)
        self.assertTrue(any("receiver exploded" in line for line in logs.output))
